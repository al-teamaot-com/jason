import json
from datetime import datetime, timezone

import pytest

from jason_runtime.financial_document_discovery import (
    discover, validate_policy, verified_business_account,
    read_daily_business_discovery_report,
    discover_via_governed_reads,
)
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


def policy():
    return {
        "schema_version": 1, "enabled": True,
        "approved_mailboxes": ["lori@teamaot.com"],
        "vendor_mappings": [],
        "canonical_invoice": {
            "site_url": "https://absolnet.sharepoint.com/sites/AOTAccountingDocuments",
            "library": "Documents", "invoice_root": "Invoices",
            "year_folder_strategy": "invoice_issue_year",
            "filename_template": "Vendor_YYYY-MM-DD_INV-InvoiceNumber.ext",
        },
        "detection_rules": {
            "subject_keywords": ["invoice", "statement"],
            "allowed_extensions": [".pdf", ".xlsx"],
            "document_types": ["invoice", "bank_statement"],
        },
        "account_mappings": [
            dict(issuer="Bank Q", account_type="credit_card", last4="1111",
                 legal_owner="Atlantic Office Technologies",
                 ledger_account_id="qbo-account-15", evidence_ref="verified-agreement-1",
                 verification_status="verified"),
            dict(issuer="Bank Q", account_type="credit_card", last4="2222",
                 legal_owner="Individual", ledger_account_id="", evidence_ref="",
                 verification_status="rejected"),
        ],
    }


def test_same_issuer_personal_and_business_and_ambiguous_fail_closed():
    p = validate_policy(policy())
    business = dict(issuer="Bank Q", account_type="credit_card", last4="1111",
                    legal_owner="Atlantic Office Technologies")
    assert verified_business_account(business, p)["ledger_account_id"] == "qbo-account-15"
    assert verified_business_account({**business, "last4": "2222", "legal_owner": "Individual"}, p) is None
    assert verified_business_account({**business, "last4": ""}, p) is None
    assert verified_business_account({**business, "legal_owner": ""}, p) is None


def test_collisions_and_unverified_mapping_rejected_or_ineligible():
    p = policy()
    p["account_mappings"].append(dict(p["account_mappings"][0]))
    with pytest.raises(ValueError, match="colliding"):
        validate_policy(p)
    p = policy()
    p["account_mappings"][0]["verification_status"] = "candidate"
    assert verified_business_account(dict(issuer="Bank Q", account_type="credit_card",
        last4="1111", legal_owner="Atlantic Office Technologies"), validate_policy(p)) is None


def test_two_page_scan_idempotent_and_personal_absent_from_audit(tmp_path):
    p = policy()
    inbox = [
        dict(id="business", internet_message_id="internet-1", has_attachments=True,
             received_at="2026-12-08T12:00:00Z", sender="issuer@example.org"),
        dict(id="personal", internet_message_id="internet-2", has_attachments=True),
        dict(id="ambiguous", internet_message_id="internet-3", subject="Statement"),
    ]
    calls = []
    def search(**kw):
        calls.append(kw)
        if kw.get("page_cursor"):
            return dict(mailbox=kw["mailbox"], items=inbox[1:],
                        coverage_complete=True, next_page_cursor=None)
        return dict(mailbox=kw["mailbox"], items=inbox[:1],
                    coverage_complete=False, next_page_cursor="next-page")
    def read(**kw):
        return dict(mailbox=kw["mailbox"], item={"id": kw["message_id"], "body": "PRIVATE CONTENT"})
    def attach(**kw):
        return dict(mailbox=kw["mailbox"], items=[dict(name="doc.pdf", is_inline=False, size=100)])
    identities = {
        "business": dict(document_type="bank_statement", issuer="Bank Q", account_type="credit_card",
                         last4="1111", legal_owner="Atlantic Office Technologies"),
        "personal": dict(document_type="bank_statement", issuer="Bank Q", account_type="credit_card",
                         last4="2222", legal_owner="Individual", contents="secret balance"),
        "ambiguous": dict(document_type="bank_statement", issuer="Bank Q", last4=""),
    }
    def extract(item, files):
        return identities[item["id"]]
    state = SQLiteFinancialStatementState(tmp_path / "same-existing-audit.sqlite")
    for _ in range(2):
        report = discover(policy=p, mailbox="lori@teamaot.com",
                          start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
                          search=search, read=read, attachments=attach,
                          extract_identity=extract, state=state, page_size=1,
                          verify_mapping_evidence=lambda m: m["evidence_ref"] == "verified-agreement-1")
        assert report["coverage_complete"] is True
        assert report["verified_business"] == 1
        assert report["unclassified_suppressed"] == 2
        assert len(report["business_documents"]) == 1
        assert "personal" not in json.dumps(report)
        assert "secret" not in json.dumps(report)
    assert len(calls) == 4
    assert state.db.execute("SELECT count(*) FROM financial_statement_events "
                            "WHERE event_type='business_document_discovered'").fetchone()[0] == 1
    summary = read_daily_business_discovery_report(
        state=state, run_date="2026-12-08", mailbox="lori@teamaot.com"
    )
    assert summary["business_document_count"] == 1
    assert summary["unclassified_candidate_count"] == 2
    assert len(summary["complete_window_summaries"]) == 1
    assert "secret balance" not in json.dumps(summary)
    assert state.verify_event_chain()


def test_legacy_page_incomplete_and_unauthorized_mailbox(tmp_path):
    p = policy()
    with pytest.raises(ValueError, match="not approved"):
        discover(policy=p, mailbox="personal@example.org",
                 start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
                 search=lambda **kw: {}, read=lambda **kw: {},
                 attachments=lambda **kw: {}, extract_identity=lambda *a: {})
    report = discover(policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox":kw["mailbox"],"items":[]},
        read=lambda **kw: {}, attachments=lambda **kw: {},
        extract_identity=lambda *a: {})
    assert report["coverage_complete"] is False


def test_no_authoritative_ownership_proof_means_zero_persisted_business(tmp_path):
    p = policy()
    state = SQLiteFinancialStatementState(tmp_path / "audit.sqlite")
    scan = discover(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox": kw["mailbox"],
                 "items": [{"id": "potential", "has_attachments": True}],
                 "coverage_complete": True},
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"], "items": []},
        extract_identity=lambda *_: dict(document_type="bank_statement", issuer="Bank Q", account_type="credit_card",
                     last4="1111", legal_owner="Atlantic Office Technologies"),
        state=state,
    )
    assert scan["verified_business"] == 0
    assert scan["business_documents"] == []
    assert state.db.execute("SELECT count(*) FROM financial_statement_events WHERE event_type='business_document_discovered'").fetchone()[0] == 0


def test_incomplete_scan_never_persists_a_partial_daily_report(tmp_path):
    p = policy()
    state = SQLiteFinancialStatementState(tmp_path / "audit.sqlite")
    scan = discover(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox": kw["mailbox"],
                 "items": [{"id": "eligible", "has_attachments": True}],
                 "coverage_complete": False},
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"], "items": []},
        extract_identity=lambda *_: dict(document_type="bank_statement", issuer="Bank Q", account_type="credit_card",
                     last4="1111", legal_owner="Atlantic Office Technologies"),
        verify_mapping_evidence=lambda *_: True, state=state,
    )
    assert scan["coverage_complete"] is False
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 0


def test_disabled_configuration_never_enters_provider_or_audit():
    p = policy()
    p["enabled"] = False
    with pytest.raises(ValueError, match="disabled"):
        discover(policy=p, mailbox="lori@teamaot.com",
            start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
            search=lambda **kw: (_ for _ in ()).throw(AssertionError("provider called")),
            read=lambda **kw: {}, attachments=lambda **kw: {},
            extract_identity=lambda *a: {})

def test_invoice_discovery_uses_vendor_business_evidence_and_canonical_handoff(tmp_path):
    p = policy()
    p["vendor_mappings"] = [
        dict(vendor_name="Example Supplier", vendor_id="verified-vendor-1",
             legal_owner="Atlantic Office Technologies",
             evidence_ref="verified-business-contract",
             verification_status="verified")
    ]
    state = SQLiteFinancialStatementState(tmp_path / "audit.sqlite")
    kwargs = dict(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox": kw["mailbox"],
            "items": [{"id": "vendor-invoice", "has_attachments": True}],
            "coverage_complete": True},
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"], "items": [
            {"name": "invoice.pdf", "size": 1024, "is_inline": False}]},
        extract_identity=lambda *_: dict(document_type="invoice",
            vendor_name="Example Supplier", bill_to_legal_owner="Atlantic Office Technologies",
            invoice_number="INV-A1", invoice_date="2026-12-08", amount="100.00"),
        verify_mapping_evidence=lambda m: m["evidence_ref"] == "verified-business-contract",
        verify_canonical_destination=lambda d: d["invoice_root"] == "Invoices",
        state=state,
    )
    for _ in range(2):
        result = discover(**kwargs)
        assert result["verified_business"] == 1
        handoff = result["business_documents"][0]["canonical_invoice_handoff"]
        assert handoff["filing_status"] == "not_filed_phase1"
        assert handoff["source_message_id"] == "vendor-invoice"
        assert handoff["destination"]["filename_template"] == "Vendor_YYYY-MM-DD_INV-InvoiceNumber.ext"
    assert state.db.execute("SELECT count(*) FROM financial_statement_events WHERE event_type='business_document_discovered'").fetchone()[0] == 1
    assert state.db.execute("SELECT count(*) FROM financial_statement_events WHERE event_type='financial_discovery_summary'").fetchone()[0] == 1


def test_invoice_never_accepted_without_verified_destination_or_billing_entity(tmp_path):
    p = policy()
    p["vendor_mappings"] = [
        dict(vendor_name="Example Supplier", vendor_id="verified-vendor-1",
             legal_owner="Atlantic Office Technologies",
             evidence_ref="verified-business-contract", verification_status="verified")
    ]
    args = dict(policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox": kw["mailbox"],
            "items": [{"id": "doc", "has_attachments": True}], "coverage_complete": True},
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"], "items": []},
        extract_identity=lambda *_: dict(document_type="invoice", vendor_name="Example Supplier",
            bill_to_legal_owner="Atlantic Office Technologies", invoice_number="INV-A1",
            invoice_date="2026-12-08"),
        verify_mapping_evidence=lambda *_: True)
    assert discover(**args)["verified_business"] == 0
    args["verify_canonical_destination"] = lambda *_: True
    args["extract_identity"] = lambda *_: dict(document_type="invoice",
         vendor_name="Example Supplier", bill_to_legal_owner="Individual",
         invoice_number="INV-A1", invoice_date="2026-12-08")
    assert discover(**args)["verified_business"] == 0


def test_read_daily_business_report_uses_existing_audit_only(tmp_path):
    from datetime import datetime, timezone
    state = SQLiteFinancialStatementState(tmp_path / "existing.sqlite")
    when = datetime(2026, 12, 9, tzinfo=timezone.utc)
    state.event("2026-12-09", when, "business_document_discovered",
                {"source_key": "business-1", "mailbox": "lori@teamaot.com",
                 "invoice_number": "INV-1"})
    state.event("2026-12-09", when, "business_document_discovered",
                {"source_key": "business-1", "mailbox": "lori@teamaot.com",
                 "invoice_number": "INV-1"})
    state.event("2026-12-09", when, "run_finished",
                {"success": True, "summary": {"incomplete": 0}})
    report = read_daily_business_discovery_report(
        state=state, run_date="2026-12-09", mailbox="lori@teamaot.com")
    assert report["business_document_count"] == 1
    assert report["business_documents"][0]["source_key"] == "business-1"
    assert report["audit_chain_verified"] is True
    assert read_daily_business_discovery_report(
        state=state, run_date="2026-12-09", mailbox="other@teamaot.com"
    )["business_document_count"] == 0


def test_unverified_finance_audit_chain_cannot_be_reported(tmp_path):
    state = SQLiteFinancialStatementState(tmp_path / "existing.sqlite")
    state.db.execute(
        "INSERT INTO financial_statement_events "
        "(recorded_at,run_date,event_type,metadata_json,previous_sha256,event_sha256)"
        "VALUES(?,?,?,?,?,?)",
        ("2026-12-09T00:00:00+00:00", "2026-12-09", "business_document_discovered",
         json.dumps({'source_key': 'x'}), "0" * 64, "a" * 64))
    with pytest.raises(ValueError, match="integrity"):
        read_daily_business_discovery_report(state=state, run_date="2026-12-09")


def test_business_attachment_hash_called_only_after_verified_ownership(tmp_path):
    p = policy()
    seen = []
    inbox = [
        {"id": "business", "has_attachments": True, "internet_message_id": "bus"},
        {"id": "personal", "has_attachments": True, "internet_message_id": "personal"},
    ]
    mappings = {
        "business": dict(document_type="bank_statement", issuer="Bank Q",
                         account_type="credit_card", last4="1111",
                         legal_owner="Atlantic Office Technologies"),
        "personal": dict(document_type="bank_statement", issuer="Bank Q",
                         account_type="credit_card", last4="2222",
                         legal_owner="Individual"),
    }
    def hashing(**kw):
        seen.append(kw["message_id"])
        return {"mailbox": kw["mailbox"], "message_id": kw["message_id"],
                "attachment_id": kw["attachment_id"], "sha256": "a" * 64,
                "content_exposed": False}
    report = discover(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {"mailbox": kw["mailbox"],
                 "items": inbox, "coverage_complete": True},
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"],
                 "items": [{"id": "att-1", "name": "statement.pdf",
                            "is_inline": False, "size": 22}]},
        extract_identity=lambda msg, files: mappings[msg["id"]],
        verify_mapping_evidence=lambda m: m["evidence_ref"] == "verified-agreement-1",
        hash_attachment=hashing,
    )
    assert seen == ["business"]
    assert report["attachment_hashes_verified"] is True
    assert report["business_documents"][0]["attachment_metadata"][0]["sha256"] == "a" * 64
    assert report["unclassified_suppressed"] == 1


def test_attachment_hash_limit_configuration_fails_closed():
    p = policy()
    p["detection_rules"]["max_attachment_hash_bytes"] = 999999999
    with pytest.raises(ValueError, match="hash limit"):
        validate_policy(p)
    p["detection_rules"]["max_attachment_hash_bytes"] = 1048576
    assert validate_policy(p)["detection_rules"]["max_attachment_hash_bytes"] == 1048576



def test_complete_empty_window_records_only_aggregate_summary(tmp_path):
    p = policy()
    state = SQLiteFinancialStatementState(tmp_path / "audit.sqlite")
    args = dict(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {
            "mailbox": kw["mailbox"], "items": [], "coverage_complete": True,
        },
        read=lambda **kw: {}, attachments=lambda **kw: {},
        extract_identity=lambda *args: {}, state=state,
    )
    for _ in range(2):
        result = discover(**args)
        assert result["coverage_complete"] is True
    report = read_daily_business_discovery_report(
        state=state, run_date="2026-12-08"
    )
    assert report["business_document_count"] == 0
    assert len(report["complete_window_summaries"]) == 1
    assert report["unclassified_candidate_count"] == 0



def test_governed_discovery_adapter_uses_registered_reads_only():
    p = policy()
    p["account_mappings"] = []
    class Reads:
        def __init__(self):
            self.calls = []
        def execute(self, capability, arguments):
            self.calls.append((capability, arguments))
            assert capability == "communication.mail.message.search"
            return {"status": "succeeded", "evidence": {"data": {
                "mailbox": arguments["mailbox"], "items": [],
                "coverage_complete": True,
            }}}
    reads = Reads()
    report = discover_via_governed_reads(
        reads=reads, policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        extract_identity=lambda *_: {},
        verify_mapping_evidence=lambda *_: False,
        verify_canonical_destination=lambda *_: False,
    )
    assert report["coverage_complete"] is True
    assert [c[0] for c in reads.calls] == ["communication.mail.message.search"]


def test_governed_discovery_adapter_denied_read_fails_closed():
    p = policy()
    class Deny:
        def execute(self, capability, arguments):
            return {"status": "denied", "evidence": {}}
    with pytest.raises(PermissionError, match="not authorized"):
        discover_via_governed_reads(
            reads=Deny(), policy=p, mailbox="lori@teamaot.com",
            start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
            extract_identity=lambda *_: {},
            verify_mapping_evidence=lambda *_: False,
            verify_canonical_destination=lambda *_: False,
        )



def test_incomplete_discovery_does_not_return_accepted_business_records(tmp_path):
    p = policy()
    state = SQLiteFinancialStatementState(tmp_path / "audit.sqlite")
    report = discover(
        policy=p, mailbox="lori@teamaot.com",
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        search=lambda **kw: {
            "mailbox": kw["mailbox"],
            "items": [{"id": "potential", "has_attachments": True}],
            "coverage_complete": False,
        },
        read=lambda **kw: {"mailbox": kw["mailbox"], "item": {"id": kw["message_id"]}},
        attachments=lambda **kw: {"mailbox": kw["mailbox"], "items": []},
        extract_identity=lambda *_: dict(document_type="bank_statement",
            issuer="Bank Q", account_type="credit_card", last4="1111",
            legal_owner="Atlantic Office Technologies"),
        verify_mapping_evidence=lambda *_: True, state=state,
    )
    assert report["report_status"] == "incomplete"
    assert report["business_documents"] == []
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 0


def test_cross_connection_audit_dedup_is_atomic_with_existing_sqlite(tmp_path):
    file = tmp_path / "existing.sqlite"
    one = SQLiteFinancialStatementState(file)
    two = SQLiteFinancialStatementState(file)
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    args = ("2026-12-08", now, "business_document_discovered", {
        "source_key": "source-1", "document_type": "invoice",
    })
    first, inserted_first = one.event_once(*args)
    second, inserted_second = two.event_once(*args)
    assert first == second
    assert inserted_first is True
    assert inserted_second is False
    assert one.db.execute(
        "SELECT count(*) FROM financial_statement_events"
    ).fetchone()[0] == 1
    assert two.verify_event_chain()
