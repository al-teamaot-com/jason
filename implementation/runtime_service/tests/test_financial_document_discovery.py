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

def _synthetic_pdf(lines):
    # A valid one-page text PDF; no third-party generator or production data.
    cmds = ["BT /F1 12 Tf 30 740 Td"]
    for i, line in enumerate(lines):
        if i:
            cmds.append("0 -20 Td")
        cmds.append("(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj")
    stream = ("\n".join([*cmds, "ET"]) + "\n").encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream"]
    pdf, offsets = b"%PDF-1.7\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n"
    pdf += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    return pdf + f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def _attachment_fixture(lines=None):
    from dataclasses import replace
    from hashlib import sha256
    from types import SimpleNamespace as NS
    from connectors.core.contracts import ConnectorContext, ConnectorRequest
    from connectors.microsoft_graph.mailbox_reader import MicrosoftGraphMailboxReader
    from connectors.microsoft_graph.mailbox_connector import MicrosoftGraphMailboxConnector
    from jason_runtime.financial_document_discovery import finance_service_scope
    from jason_runtime.financial_document_discovery_maintenance import attachment_document_facts

    p = policy()
    box = p["approved_mailboxes"][0]
    sender, owner = "billing@example.invalid", "Sample Company"
    p["service_identity"] = dict(subject_id="service-test", mailbox=box, client_id="internal",
                                 microsoft_tenant_id="tenant", microsoft_object_id="object")
    p["invoice_filing"] = {"enabled": True, "business_owners": [owner], "excluded_vendors": ["Excluded"]}
    p["attachment_identification"] = {"enabled": True, "mailboxes": [box], "invoice_keywords": ["invoice"]}
    p["vendor_review"] = {"enabled": True}
    p["vendor_mappings"] = [dict(vendor_name="Sample Vendor", vendor_id="vendor-1",
        legal_owner=owner, evidence_ref="qbo:vendor:vendor-1+autotask:vendor-1",
        verification_status="verified", billing_senders=[sender])]
    default = ["Vendor: Sample Vendor", "Bill To: Sample Company", "Invoice Number: EX-42",
               "Invoice Date: 2026-12-08", "PRIVATE LINE ITEM AND PAYMENT DATA"]
    pdf = _synthetic_pdf(lines or default)
    edge = "edge.mail.protection.outlook.com"
    message = {"id": "message-1", "subject": "Invoice attached", "hasAttachments": True,
        "from": {"emailAddress": {"address": sender}}, "sender": {"emailAddress": {"address": sender}},
        "toRecipients": [{"emailAddress": {"address": box}}], "ccRecipients": [],
        "isDraft": False, "receivedDateTime": "2026-12-08T12:00:00Z",
        "body": {"contentType": "text", "content": "Please see attached."},
        "internetMessageHeaders": [{"name": k, "value": v} for k, v in [
            ("Authentication-Results", "dkim=pass header.d=example.invalid; dmarc=pass header.from=example.invalid; compauth=pass"),
            ("Received", "from example.invalid by " + edge + " with SMTP"),
            ("X-MS-Exchange-Organization-AuthSource", edge),
            ("X-MS-Exchange-Organization-AuthAs", "Anonymous"),
            ("X-MS-Exchange-Organization-MessageDirectionality", "Incoming")]]}
    row = {"id": "file-1", "name": "invoice.pdf", "isInline": False, "contentType": "application/pdf",
           "size": len(pdf), "@odata.type": "#microsoft.graph.fileAttachment"}
    class Graph:
        def __init__(self):
            self.calls, self.rows, self.more, self.raw = [], [row], False, pdf
        def request(self, *, method, url, params, **kw):
            assert method == "GET"
            self.calls.append(url)
            if url.endswith("/attachments"):
                return {"value": self.rows, **({"@odata.nextLink": "unfollowed"} if self.more else {})}
            return {"value": [message]} if url.endswith("/messages") else message
        def request_bytes(self, *, method, url, max_bytes, **kw):
            assert method == "GET" and url.endswith("/attachments/file-1/$value")
            assert max_bytes >= len(self.raw)
            self.calls.append(url)
            return self.raw
    graph = Graph()
    binding = NS(status="active", client_id="internal", microsoft_tenant_id="tenant", microsoft_object_id="object")
    connector = MicrosoftGraphMailboxConnector(
        reader=MicrosoftGraphMailboxReader(tokens=NS(access_token_for_tenant=lambda **_: "synthetic"),transport=graph),
        bindings=NS(find_active_by_jason_identity=lambda **_: binding), approved_mailboxes=frozenset({box}),
        audit=NS(record=lambda *_: None), service_scopes=lambda: {"service-test": finance_service_scope(p)},
        document_facts=attachment_document_facts)
    ctx = ConnectorContext(correlation_id="corr-test", principal_id="service-test", organization_id="aot",
        client_id="internal", capability="microsoft_graph.mail.attachment.document.facts.read",
        mode="observe", requester_kind="service")
    selectors = {"mailbox": box, "message_id": "message-1", "attachment_id": "file-1"}
    def execute(capability, arguments):
        provider_capability = "microsoft_graph." + capability.removeprefix("communication.")
        data = connector.execute(ConnectorRequest(replace(ctx, capability=provider_capability), arguments)).data
        return {"status": "succeeded", "stage": "completed", "capability": capability, "provider": "microsoft_graph",
            "evidence": {"provider": "microsoft_graph", "provider_capability": provider_capability, "data": data}}
    return NS(p=p, box=box, sender=sender, graph=graph, message=message, row=row, pdf=pdf,
              digest=sha256(pdf).hexdigest(), connector=connector, ctx=ctx, selectors=selectors,
              reads=NS(execute=execute))


def _scan_attachment_fixture(f, **kw):
    from jason_runtime.financial_document_discovery_maintenance import explicit_message_document_facts
    return discover_via_governed_reads(reads=f.reads, policy=f.p, mailbox=f.box,
        start="2026-12-08T00:00:00Z", end="2026-12-09T00:00:00Z",
        extract_identity=explicit_message_document_facts, verify_mapping_evidence=lambda _: True,
        verify_canonical_destination=lambda _: True, **kw)


def test_attachment_only_invoice_identified_using_actual_pdf_reader_and_graph_transport():
    pytest.importorskip("pypdf")
    f = _attachment_fixture()
    result = _scan_attachment_fixture(f)
    assert result["verified_business"] == 1
    record, = result["business_documents"]
    assert record["invoice_number"] == "EX-42"
    assert record["vendor"] == "Sample Vendor"
    assert record["attachment_metadata"][0]["sha256"] == f.digest
    assert record["document_date"] == "2026-12-08"
    assert sum(url.endswith("/$value") for url in f.graph.calls) == 2
    assert "PRIVATE LINE ITEM" not in json.dumps(result)


@pytest.mark.parametrize("lines", [
    ["Vendor: Sample Vendor", "Bill To: Private Individual", "Invoice Number: EX-42", "Invoice Date: 2026-12-08"],
    ["Vendor: Sample Vendor", "Bill To: Sample Company", "Bill To: Private Individual", "Invoice Number: EX-42", "Invoice Date: 2026-12-08"],
    ["Vendor: Excluded", "Bill To: Sample Company", "Invoice Number: EX-42", "Invoice Date: 2026-12-08"],
    ["Vendor: Sample Vendor", "Bill To: Sample Company", "Invoice Number: EX-42", "Invoice Date: 2026-12-08", "Credit memo"],
    ["Vendor: Sample Vendor", "Bill To: Sample Company", "Invoice Number: EX-42", "Invoice Date: 2026-12-08", "Invoice Number: EX-43"],
])
def test_attachment_nonbusiness_or_ambiguous_pdf_returns_no_facts_or_hash(lines):
    pytest.importorskip("pypdf")
    from connectors.core.contracts import ConnectorRequest
    f = _attachment_fixture(lines)
    projection = f.connector.execute(ConnectorRequest(f.ctx, f.selectors)).data
    assert projection == {**f.selectors, "content_exposed": False}
    candidates = []
    result = _scan_attachment_fixture(f, vendor_review_candidates=candidates)
    assert result["verified_business"] == 0 and not candidates
    assert "Private Individual" not in json.dumps(result)


@pytest.mark.parametrize("change", ["unverified", "wrong_recipient", "no_hint", "extra_file", "paged", "too_large", "mime"])
def test_attachment_privacy_preconditions_stop_before_binary_fetch(change):
    from connectors.core.contracts import ConnectorRequest
    f = _attachment_fixture()
    if change == "unverified":
        f.message["isDraft"] = True
    elif change == "wrong_recipient":
        f.message["toRecipients"] = [{"emailAddress": {"address": "else@example.invalid"}}]
    elif change == "no_hint":
        f.message["subject"], f.row["name"] = "Other", "other.pdf"
    elif change == "extra_file":
        f.graph.rows.append(dict(f.row, id="file-2"))
    elif change == "paged":
        f.graph.more = True
    elif change == "too_large":
        f.row["size"] = 8388609
    else:
        f.row["contentType"] = "application/octet-stream"
    assert f.connector.execute(ConnectorRequest(f.ctx, f.selectors)).data == {**f.selectors, "content_exposed": False}
    assert not any(url.endswith("/$value") for url in f.graph.calls)


def test_attachment_identification_default_disabled_and_exact_scope():
    from dataclasses import replace
    from connectors.core.contracts import ConnectorRequest, ConnectorAuthorizationError
    f = _attachment_fixture()
    for ctx in [replace(f.ctx, requester_kind="human"), replace(f.ctx, client_id="other")]:
        with pytest.raises(ConnectorAuthorizationError):
            f.connector.execute(ConnectorRequest(ctx, f.selectors))
    f.p["attachment_identification"]["enabled"] = False
    with pytest.raises(ConnectorAuthorizationError):
        f.connector.execute(ConnectorRequest(f.ctx, f.selectors))
    assert not f.graph.calls
    assert _scan_attachment_fixture(f)["verified_business"] == 0
    assert not any(url.endswith("/$value") for url in f.graph.calls)
    f.p["attachment_identification"]["mailboxes"] = ["other@example.invalid"]
    with pytest.raises(ValueError, match="intake selectors"):
        validate_policy(f.p)


def test_attachment_only_unknown_vendor_revalidation_binds_exact_pdf():
    pytest.importorskip("pypdf")
    from jason_runtime.financial_vendor_review import revalidate_vendor_source
    from jason_runtime.autonomy_shadow_runtime import GovernedMailboxAttachmentVerifier
    f = _attachment_fixture()
    f.p["vendor_mappings"] = []
    candidates = []
    result = _scan_attachment_fixture(f, vendor_review_candidates=candidates)
    assert result["verified_business"] == 0
    candidate, = candidates
    assert candidate["attachment_sha256"] == f.digest and candidate["invoice_number"] == "EX-42"
    assert "PRIVATE LINE ITEM" not in json.dumps(candidate)
    verifier = GovernedMailboxAttachmentVerifier(f.reads)
    assert revalidate_vendor_source(f.reads, candidate, f.p, verifier)
    f.graph.raw = _synthetic_pdf(["Vendor: Sample Vendor", "Bill To: Sample Company",
                                  "Invoice Number: EX-42", "Invoice Date: 2026-12-08", "CHANGED"])
    f.row["size"] = len(f.graph.raw)
    assert not revalidate_vendor_source(f.reads, candidate, f.p, verifier)


def test_incomplete_or_conflicting_body_does_not_fall_back_to_attachment():
    f = _attachment_fixture()
    f.message["body"]["content"] = "Bill To: Another Business"
    assert _scan_attachment_fixture(f)["verified_business"] == 0
    assert not any(url.endswith("/$value") for url in f.graph.calls)

def test_attachment_identification_reuses_configured_account_evidence_without_releasing_account():
    pytest.importorskip("pypdf")
    from hashlib import sha256
    from connectors.core.contracts import ConnectorRequest
    account = "SYN-ACCOUNT-001"
    f = _attachment_fixture(["Sample Vendor", "Sold To: Sample Company", "Customer #: " + account,
                             "Invoice #: EX-42", "Invoice Date: 08-Dec-2026"])
    f.p["vendor_mappings"][0].update(billing_account_sha256=sha256(account.encode()).hexdigest(),
                                     billing_name="Sample Vendor")
    projection = f.connector.execute(ConnectorRequest(f.ctx, f.selectors)).data
    assert projection["document_facts"]["invoice_number"] == "EX-42"
    assert account not in json.dumps(projection)
    assert _scan_attachment_fixture(f)["verified_business"] == 1
    # A labeled PDF cannot bypass the independently required account proof.
    f.graph.raw = _synthetic_pdf(["Vendor: Sample Vendor", "Bill To: Sample Company", "Invoice Number: EX-42",
                                  "Invoice Date: 2026-12-08", "Customer #: WRONG"])
    f.row["size"] = len(f.graph.raw)
    assert f.connector.execute(ConnectorRequest(f.ctx, f.selectors)).data == {**f.selectors, "content_exposed": False}



def test_missing_attachment_pdf_reader_is_unavailable_not_unclassified(monkeypatch):
    from jason_runtime import financial_statement_maintenance
    from jason_runtime.financial_document_discovery_maintenance import attachment_document_facts
    def missing(*_args, **_kw):
        raise ImportError("private parser diagnostic")
    monkeypatch.setattr(financial_statement_maintenance, "extract_pdf_text", missing)
    with pytest.raises(RuntimeError, match="PDF reader not installed") as error:
        attachment_document_facts(b"%PDF-1.7\n%%EOF", {})
    assert "private parser diagnostic" not in str(error.value)
