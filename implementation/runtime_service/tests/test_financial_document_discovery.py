import json
from datetime import datetime, timezone

import pytest

from jason_runtime.financial_document_discovery import (
    discover, validate_policy, verified_business_account,
)
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


def policy():
    return {
        "schema_version": 1, "enabled": True,
        "approved_mailboxes": ["lori@teamaot.com"],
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
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 0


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
