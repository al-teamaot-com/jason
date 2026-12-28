"""Tests use fictional organizations, synthetic account IDs, and reserved email domains."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from jason_runtime.financial_document_discovery_maintenance import (
    FinancialDocumentDiscoveryMaintenance,
    explicit_message_document_facts, reviewed_mapping_evidence,
    verified_canonical_invoice_destination,
)
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


AOT = "Sample Organization LLC"
MAILBOX = "recipient@example.invalid"
ACCOUNT_REF = "qbo:account:fixture+sharepoint:AOTAccountingDocuments/example-statement.pdf"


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
        "account_mappings": [{"issuer": "Example Bank", "account_type": "checking",
                              "last4": "0000", "legal_owner": AOT,
                              "ledger_account_id": "fixture", "evidence_ref": ACCOUNT_REF,
                              "verification_status": "verified"}],
        "vendor_mappings": [{"vendor_name": "Dell", "vendor_id": "V12",
                             "legal_owner": AOT,
                             "evidence_ref": "qbo:vendor:V12+autotask:vendor:V12",
                             "verification_status": "verified"}],
        "canonical_invoice": {"site_url": "https://example.invalid/sites/ExampleAccounting",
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
                "business": "Example Bank\nAccount Holder: Sample Organization LLC\nAccount Type: Checking\nAccount ending in 0000\nStatement Period: 10/01/2026 - 10/31/2026",
                "personal": "Example Bank\nAccount Holder: Private Individual\nAccount Type: Checking\nAccount ending in 0000\nStatement Period: 10/01/2026 - 10/31/2026\nPRIVATE_DETAIL",
                "ambiguous": "Example Bank\nAccount Type: Checking\nStatement Period: 10/01/2026 - 10/31/2026",
                "invoice": "Vendor: Dell\nBill To: Sample Organization LLC\nInvoice Number: ABC-123\nInvoice Date: 2026-12-01",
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
    # The classifier's production institution list uses real bank names;
    # keep this orchestration test's account facts entirely fictional.
    statement = SimpleNamespace(institution="Example Bank", last4="0000", year=2026, month=10)
    with patch("jason_runtime.financial_document_discovery_maintenance.classify_statement", return_value=statement):
        first = m.run_once(start=start, end=end)
        second = m.run_once(start=start, end=end)
    assert first == second == {"coverage_complete": True, "scanned": 4,
                               "verified_business": 2, "audit_chain_verified": True,
                               "complete_window_summaries": 1}
    assert state.db.execute("SELECT count(*) FROM financial_statement_events").fetchone()[0] == 3
    assert state.verify_event_chain() is True
    names = [r[0] for r in state.db.execute("SELECT metadata_json FROM financial_statement_events")]
    assert all("PRIVATE_DETAIL" not in n and "Private Individual" not in n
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
    assert explicit_message_document_facts({"body": "Account ending in 0000"}, []) == {}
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


def test_unknown_business_vendor_is_proposed_only_after_complete_scan(tmp_path):
    m, reads, state, path = worker(tmp_path)
    cfg = policy()
    cfg["vendor_mappings"] = []
    cfg["vendor_review"] = {"enabled": True}
    cfg["invoice_filing"] = {"enabled": False, "business_owners": [AOT]}
    path.write_text(json.dumps(cfg))
    collected = []
    m.vendor_review = SimpleNamespace(issue_candidates=lambda **kw: collected.extend(kw["candidates"]) or {"requested": 1})
    old = reads.execute

    def with_recipient(capability, args):
        result = old(capability, args)
        value = result["evidence"]["data"]
        if capability.endswith("message.search"):
            for row in value["items"]:
                if row["id"] == "invoice":
                    row["sender"] = "billing@example.invalid"
        elif capability.endswith("message.read") and args["message_id"] == "invoice":
            value["item"].update(sender="billing@example.invalid", sender_verified=True,
                                 to_recipients=[MAILBOX], cc_recipients=[])
        return result

    reads.execute = with_recipient
    result = m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert result["vendor_review"] == {"requested": 1}
    assert len(collected) == 1
    assert collected[0]["mailbox"] == MAILBOX
    assert collected[0]["vendor_name"] == "Dell"
    assert collected[0]["invoice_number"] == "ABC-123"
    # A candidate is neither an approved vendor nor a business audit record.
    rows = " ".join(row[0] for row in state.db.execute(
        "SELECT metadata_json FROM financial_statement_events"))
    assert "ABC-123" not in rows and "Private Individual" not in rows
    assert not any(cap.endswith("attachment.hash.read") and args["message_id"] == "invoice"
                   for cap, args in reads.calls)


def test_review_is_not_dispatched_when_any_mailbox_scan_is_incomplete(tmp_path):
    m, reads, _, path = worker(tmp_path)
    cfg = policy()
    cfg["vendor_review"] = {"enabled": True}
    path.write_text(json.dumps(cfg))
    issued = []
    m.vendor_review = SimpleNamespace(issue_candidates=lambda **kw: issued.append(kw))
    old = reads.execute

    def incomplete(capability, args):
        result = old(capability, args)
        if capability.endswith("message.search"):
            result["evidence"]["data"]["coverage_complete"] = False
        return result

    reads.execute = incomplete
    with pytest.raises(RuntimeError, match="incomplete"):
        m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert issued == []


@pytest.mark.parametrize("changed", ["unverified_sender", "different_recipient", "personal_owner"])
def test_unknown_vendor_review_requires_verified_business_and_original_recipient(tmp_path, changed):
    m, reads, state, path = worker(tmp_path)
    cfg = policy()
    cfg["vendor_mappings"] = []
    cfg["vendor_review"] = {"enabled": True}
    cfg["invoice_filing"] = {"enabled": False, "business_owners": [AOT]}
    path.write_text(json.dumps(cfg))
    issued = []
    m.vendor_review = SimpleNamespace(issue_candidates=lambda **kw: issued.extend(kw["candidates"]) or {})
    original = reads.execute

    def changed_message(capability, args):
        result = original(capability, args)
        value = result["evidence"]["data"]
        if capability.endswith("message.search"):
            for row in value["items"]:
                if row["id"] == "invoice":
                    row["sender"] = "billing@example.invalid"
        elif capability.endswith("message.read") and args["message_id"] == "invoice":
            item = value["item"]
            item.update(sender="billing@example.invalid", sender_verified=changed != "unverified_sender",
                        to_recipients=["other@example.invalid"] if changed == "different_recipient" else [MAILBOX],
                        cc_recipients=[])
            if changed == "personal_owner":
                item["body"]["content"] = item["body"]["content"].replace(AOT, "Private Individual")
        return result

    reads.execute = changed_message
    m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert issued == []
    rows = " ".join(row[0] for row in state.db.execute(
        "SELECT metadata_json FROM financial_statement_events"))
    assert "Private Individual" not in rows


def test_enabled_review_without_existing_confirmation_service_fails_before_reads(tmp_path):
    m, reads, _, path = worker(tmp_path)
    cfg = policy()
    cfg["vendor_review"] = {"enabled": True}
    path.write_text(json.dumps(cfg))
    with pytest.raises(PermissionError, match="confirmation is unavailable"):
        m.run_once(start="2026-12-08T05:00:00Z", end="2026-12-09T05:00:00Z")
    assert reads.calls == []


def test_approved_recipient_vendor_is_recognized_on_recheck(tmp_path):
    from connectors.src.jason_connectors.approval_requests import (
        ApprovalDecision, ApprovalRequestService, ApprovalResponse, InMemoryApprovalRequestRepository,
    )
    from jason_runtime.financial_vendor_review import RecipientApprovalAuthority, RecipientVendorReview
    from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration

    m, reads, state, path = worker(tmp_path)
    cfg = policy()
    cfg["vendor_mappings"] = []
    cfg["vendor_review"] = {"enabled": True}
    cfg["invoice_filing"] = {"enabled": False, "business_owners": [AOT], "excluded_vendors": []}
    path.write_text(json.dumps(cfg))
    original = reads.execute
    def source(capability, args):
        result = original(capability, args)
        data = result["evidence"]["data"]
        if capability.endswith("message.search"):
            for row in data["items"]:
                if row["id"] == "invoice": row["sender"] = "billing@example.invalid"
        if capability.endswith("message.read") and args["message_id"] == "invoice":
            data["item"].update(sender="billing@example.invalid", sender_verified=True,
                                to_recipients=[MAILBOX], cc_recipients=[])
        return result
    reads.execute = source
    binding = SimpleNamespace(status="active", client_id=None, microsoft_tenant_id="tenant-reviewed",
                              microsoft_object_id="object-test", email_address=MAILBOX,
                              jason_identity_id="person-recipient")
    bindings = SimpleNamespace(find_active_by_email=lambda **kw: binding, find=lambda **kw: binding)
    identities = SimpleNamespace(get=lambda key: SimpleNamespace(
        identity_id=key, organization_id="aot", identity_type="human", status="active"))
    approvals = ApprovalRequestService(InMemoryApprovalRequestRepository(), RecipientApprovalAuthority(identities))
    raw = json.loads((Path(__file__).resolve().parents[3] / "config/communications/teams-workflow-policy-v1.json").read_text())
    raw["enabled"] = True
    now = datetime.now(timezone.utc)
    sent = []
    m.vendor_review = RecipientVendorReview(
        approvals, SimpleNamespace(dispatch=lambda spec: sent.append(spec)), bindings, identities,
        SimpleNamespace(load=lambda: TeamsWorkflowConfiguration.parse(raw)), lambda *_: True,
        clock=lambda: now)
    start, end = "2026-12-08T05:00:00Z", "2026-12-09T05:00:00Z"
    first = m.run_once(start=start, end=end)
    assert first["vendor_review"]["requested"] == 1 and len(sent) == 1
    request, = approvals.repository.list_all()
    approvals.accept_response(ApprovalResponse(
        approval_id=request.approval_id, organization_id="aot", approver_identity_id="person-recipient",
        decision=ApprovalDecision.APPROVE, decided_at=now, channel="microsoft_teams",
        channel_response_id="synthetic-response", authentication_evidence_hash="f" * 64), now=now)
    second = m.run_once(start=start, end=end)
    assert second["verified_business"] == 1
    row = state.db.execute("SELECT metadata_json FROM financial_statement_events "
                           "WHERE event_type='business_document_discovered'").fetchone()
    assert json.loads(row[0])["mapping_evidence"].startswith("teams:vendor-confirmation:")


def test_approved_window_resumes_once_only_after_verified_invoice_receipt(tmp_path):
    m, _, state, path = worker(tmp_path)
    cfg = policy()
    cfg["invoice_filing"] = {"enabled": True}
    path.write_text(json.dumps(cfg))
    window = {"approval_id": "vendorapproval-synthetic", "source_key": "invoice-source",
              "window_start": "2026-12-08T05:00:00Z", "window_end": "2026-12-09T05:00:00Z"}
    m.vendor_review = SimpleNamespace(approved_windows=lambda **kw: (window,))
    m.invoice_filing = SimpleNamespace(policy_sha256="a" * 64)
    calls = []
    def run_once(**kwargs):
        calls.append(kwargs)
        state.event("2026-12-09", m.now(), "invoice_verified",
                    {"source_key": "invoice-source", "policy_sha256": "a" * 64})
    m.run_once = run_once
    assert m.tick() is True
    assert calls == [{"start": window["window_start"], "end": window["window_end"]}]
    assert state.db.execute("SELECT count(*) FROM financial_statement_events "
                            "WHERE event_type='vendor_review_resumed'").fetchone()[0] == 1
    m._completed_day = "2026-12-09"
    assert m.tick() is False
    assert len(calls) == 1


def test_approved_window_without_receipt_retries_without_marking_complete(tmp_path):
    m, _, state, path = worker(tmp_path)
    cfg = policy()
    cfg["invoice_filing"] = {"enabled": True}
    path.write_text(json.dumps(cfg))
    m.vendor_review = SimpleNamespace(approved_windows=lambda **kw: ({
        "approval_id": "vendorapproval-synthetic", "source_key": "invoice-source",
        "window_start": "2026-12-08T05:00:00Z", "window_end": "2026-12-09T05:00:00Z"},))
    m.invoice_filing = SimpleNamespace(policy_sha256="a" * 64)
    calls = []
    m.run_once = lambda **kwargs: calls.append(kwargs)
    assert m.tick() is True
    m._completed_day = "2026-12-09"
    assert m.tick() is False
    assert len(calls) == 1
    assert state.db.execute("SELECT count(*) FROM financial_statement_events "
                            "WHERE event_type='vendor_review_resumed'").fetchone()[0] == 0


def test_recipient_approval_poll_is_bounded_in_shared_auxiliary_loop(tmp_path):
    m, _, _, path = worker(tmp_path)
    cfg = policy()
    cfg["invoice_filing"] = {"enabled": True}
    path.write_text(json.dumps(cfg))
    polls = []
    m.vendor_review = SimpleNamespace(approved_windows=lambda **kw: polls.append(kw) or ())
    m.invoice_filing = SimpleNamespace(policy_sha256="a" * 64)
    m._completed_day = "2026-12-09"
    assert m.tick() is False
    assert m.tick() is False
    assert len(polls) == 1


def test_immediate_scan_uses_same_window_and_no_second_daily_scan(tmp_path):
    m, reads, state, _ = worker(tmp_path)
    clock = [datetime(2026, 12, 9, 19, 30, tzinfo=timezone.utc)]
    m.now = lambda: clock[0]
    assert m.tick() is False
    assert m.run_now()["coverage_complete"] is True
    queries = [args for cap, args in reads.calls if cap == "communication.mail.message.search"]
    assert len(queries) == 1
    assert queries[0]["received_after"] == "2026-12-08T05:00:00+00:00"
    assert state.verify_event_chain() is True
    clock[0] = datetime(2026, 12, 9, 22, 30, tzinfo=timezone.utc)
    assert m.tick() is False
    assert m.run_now() is None
    assert len([args for cap, args in reads.calls if cap == "communication.mail.message.search"]) == 1


def test_immediate_scan_disabled_stays_denied(tmp_path):
    m, reads, _, _ = worker(tmp_path, enabled=False)
    with pytest.raises(PermissionError, match="disabled"):
        m.run_now()
    assert reads.calls == []


def test_immediate_scan_preserves_retry_throttle(tmp_path):
    m, _, _, _ = worker(tmp_path)
    clock = [datetime(2026, 12, 9, 19, 30, tzinfo=timezone.utc)]
    m.now = lambda: clock[0]
    with patch.object(m, "run_once", side_effect=RuntimeError("controlled failure")) as run:
        with pytest.raises(RuntimeError, match="controlled failure"):
            m.run_now()
        assert m.run_now() is None
        assert run.call_count == 1
