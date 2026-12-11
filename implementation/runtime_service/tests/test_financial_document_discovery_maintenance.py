"""Phase 1 reuses the current auxiliary runner, governed read port and audit."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jason_runtime.financial_document_discovery_maintenance import (
    FinancialDocumentDiscoveryMaintenance,
    explicit_message_document_facts, reviewed_mapping_evidence,
    verified_canonical_invoice_destination,
)
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


AOT = "Atlantic Office Machines Inc"
MAILBOX = "lori@teamaot.com"
ACCOUNT_REF = "qbo:account:437+sharepoint:AOTAccountingDocuments/AtlanticUnionBank-3049-102026.pdf"


def policy(enabled=True):
    return {
        "schema_version": 1, "enabled": enabled,
        "approved_mailboxes": [MAILBOX],
        "service_identity": {"subject_id": "jason-financial-mail-intake",
                            "microsoft_tenant_id": "tenant-reviewed",
                            "microsoft_object_id": "app-reviewed",
                            "client_id": "client-aot-internal", "mailbox": MAILBOX},
        "daily_scan": {"timezone": "America/New_York", "hour": 17,
                       "max_pages": 3, "page_size": 10},
        "detection_rules": {"subject_keywords": ["statement", "invoice"],
                            "allowed_extensions": [".pdf"],
                            "document_types": ["bank_statement", "invoice"],
                            "max_attachment_hash_bytes": 1048576},
        "account_mappings": [{"issuer": "Atlantic Union Bank", "account_type": "checking",
                              "last4": "3049", "legal_owner": AOT,
                              "ledger_account_id": "437", "evidence_ref": ACCOUNT_REF,
                              "verification_status": "verified"}],
        "vendor_mappings": [{"vendor_name": "Dell", "vendor_id": "V12",
                             "legal_owner": AOT,
                             "evidence_ref": "qbo:vendor:V12+autotask:vendor:V12",
                             "verification_status": "verified"}],
        "canonical_invoice": {"site_url": "https://absolnet.sharepoint.com/sites/AOTAccountingDocuments",
                              "library": "Documents", "invoice_root": "Invoices",
                              "year_folder_strategy": "invoice_issue_year",
                              "filename_template": "Vendor_YYYY-MM-DD_INV-InvoiceNumber.ext",
                              "provider_readback_ref": "sharepoint:drive:verified123456789:folder:invoice-root-2026"},
    }


class FakeReads:
    client_id = "client-aot-internal"

    def __init__(self):
        self.calls = []
        self.request_factory = SimpleNamespace(principal=SimpleNamespace(principal_id="jason-financial-mail-intake"))

    def execute(self, capability, args):
        self.calls.append((capability, dict(args)))
        if capability == "communication.mail.message.search":
            data = {"mailbox": MAILBOX, "coverage_complete": True,
                    "items": [
                        {"id": "business", "subject": "Statement", "has_attachments": True,
                         "internet_message_id": "aot-business-1"},
                        {"id": "personal", "subject": "Statement", "has_attachments": True,
                         "internet_message_id": "personal-1"},
                        {"id": "ambiguous", "subject": "Statement", "has_attachments": True,
                         "internet_message_id": "ambiguous-1"},
                        {"id": "invoice", "subject": "Invoice", "has_attachments": True,
                         "internet_message_id": "aot-invoice-1"},
                    ]}
        elif capability == "communication.mail.message.read":
            mid = args["message_id"]
            contents = {
                "business": "Atlantic Union Bank\nAccount Holder: Atlantic Office Machines Inc\nAccount Type: Checking\nAccount ending in 3049\nStatement Period: 10/01/2026 - 10/31/2026",
                "personal": "Atlantic Union Bank\nAccount Holder: Private Individual\nAccount Type: Checking\nAccount ending in 3049\nStatement Period: 10/01/2026 - 10/31/2026\nPRIVATE BALANCE 987654",
                "ambiguous": "Atlantic Union Bank\nAccount Type: Checking\nStatement Period: 10/01/2026 - 10/31/2026",
                "invoice": "Vendor: Dell\nBill To: Atlantic Office Machines Inc\nInvoice Number: ABC-123\nInvoice Date: 2026-12-01",
            }
            data = {"mailbox": MAILBOX, "item": {"id": mid, "body": {"content": contents[mid]}}}
        elif capability == "communication.mail.attachment.search":
            data = {"mailbox": MAILBOX, "items": [
                {"id": "attachment-1", "name": "verified.pdf", "is_inline": False, "size": 256}]}
        elif capability == "communication.mail.attachment.hash.read":
            data = {"mailbox": MAILBOX, "message_id": args["message_id"],
                    "attachment_id": args["attachment_id"], "sha256": "a" * 64,
                    "content_exposed": False}
        else:
            raise AssertionError("unexpected capability: " + capability)
        return {"status": "succeeded", "evidence": {"data": data}}


def worker(tmp_path, enabled=True):
    cfg = tmp_path / "policy.json"
    cfg.write_text(json.dumps(policy(enabled=enabled)))
    reads = FakeReads()
    state = SQLiteFinancialStatementState(tmp_path / "existing-financial-audit.sqlite3")
    maintenance = FinancialDocumentDiscoveryMaintenance(
        reads=reads, policy_path=cfg, state=state,
        verify_mapping_evidence=reviewed_mapping_evidence,
        verify_canonical_destination=verified_canonical_invoice_destination,
        now=lambda: datetime(2026, 12, 9, 22, 30, tzinfo=timezone.utc),
    )
    return maintenance, reads, state, cfg


def test_no_read_or_report_when_disabled(tmp_path):
    m, reads, state, _ = worker(tmp_path, enabled=False)
    assert m.tick() is False
    with pytest.raises(PermissionError, match="disabled"):
        m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert reads.calls == []
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 0


def test_positive_private_same_issuer_ambiguous_and_invoice_deduplicate(tmp_path):
    m, reads, state, _ = worker(tmp_path)
    start, end = "2026-12-08T05:00:00Z", "2026-12-09T05:00:00Z"
    first = m.run_once(start=start, end=end)
    second = m.run_once(start=start, end=end)
    assert first == second == {"coverage_complete": True, "scanned": 4,
                               "verified_business": 2, "audit_chain_verified": True,
                               "complete_window_summaries": 1}
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 3
    assert state.verify_event_chain() is True
    names = [r[0] for r in state.db.execute("SELECT metadata_json FROM financial_statement_events")]
    assert all("PRIVATE BALANCE" not in n and "Private Individual" not in n
               and "personal-1" not in n and "ambiguous-1" not in n for n in names)
    hashed = [a[1]["message_id"] for a in reads.calls
              if a[0] == "communication.mail.attachment.hash.read"]
    assert hashed == ["business", "invoice", "business", "invoice"]


def test_existing_auxiliary_daily_hour_and_rerun(tmp_path):
    m, reads, state, _ = worker(tmp_path)
    assert m.tick() is True  # 17:30 America/New_York, prior *complete* local day
    assert m.tick() is False  # no additional call on same day
    assert [x for x in reads.calls if x[0] == "communication.mail.message.search"][0][1]["received_after"] == "2026-12-08T05:00:00+00:00"
    assert state.verify_event_chain() is True


def test_wrong_client_or_service_principal_fails_before_provider(tmp_path):
    m, reads, _, _ = worker(tmp_path)
    reads.client_id = "unapproved-client"
    with pytest.raises(PermissionError, match="scope"):
        m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    reads.client_id = "client-aot-internal"
    reads.request_factory.principal.principal_id = "jason-autonomy-worker"
    with pytest.raises(PermissionError, match="scope"):
        m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert reads.calls == []


def test_missing_legal_owner_or_unreviewed_mapping_never_eligible():
    assert explicit_message_document_facts({"body": "Invoice No: 123\nVendor: Dell"}, []) == {}
    assert explicit_message_document_facts({"body": "Account ending in 3049"}, []) == {}
    mapping = policy()["account_mappings"][0]
    assert reviewed_mapping_evidence(mapping) is True
    assert reviewed_mapping_evidence({**mapping, "verification_status": "candidate"}) is False
    assert reviewed_mapping_evidence({**mapping, "evidence_ref": "statement-folder-label"}) is False
    destination = policy()["canonical_invoice"]
    assert verified_canonical_invoice_destination(destination) is True
    assert verified_canonical_invoice_destination({**destination, "provider_readback_ref": ""}) is False


def test_transient_read_failure_has_bounded_retry_not_busy_loop(tmp_path):
    from datetime import timedelta
    m, reads, state, _ = worker(tmp_path)
    clock = [datetime(2026, 12, 9, 22, 30, tzinfo=timezone.utc)]
    m.now = lambda: clock[0]
    original = reads.execute
    failures = [True]

    def flaky(capability, args):
        if capability == "communication.mail.message.search" and failures[0]:
            failures[0] = False
            raise ConnectionError("temporary read error")
        return original(capability, args)

    reads.execute = flaky
    with pytest.raises(ConnectionError):
        m.tick()
    assert m.tick() is False  # immediate loop is suppressed
    clock[0] += timedelta(minutes=14)
    assert m.tick() is False
    clock[0] += timedelta(minutes=1)
    assert m.tick() is True
    assert m.tick() is False
    assert state.verify_event_chain() is True
