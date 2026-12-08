"""Only the existing financial scheduler and Teams transport are used."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from jason_runtime.accounting_missing_documents import (
    MissingAccountingDocumentNotice, MissingDocumentSettings, RequiredStatement, SourceReview,
)
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState
from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration

ROOT = Path(__file__).resolve().parents[3]
WHEN = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)


def policy():
    data = json.loads((ROOT / "config/communications/teams-workflow-policy-v1.json").read_text())
    data["enabled"] = True  # fixture only; source policy remains disabled
    return TeamsWorkflowConfiguration.parse(data)


def accounts():
    return (
        RequiredStatement("PNC Bank", "Checking 5842", "5842", "2026-11"),
        RequiredStatement("Fulton Bank", "Checking 7313", "7313", "2026-11"),
        RequiredStatement("American Express", "Business Gold 41003", "1003", "2026-11"),
    )


def make(tmp_path, sent, verify=lambda *_: True, recipients=("lori@teamaot.com", "arnold@teamaot.com", "al@teamaot.com")):
    state = SQLiteFinancialStatementState(tmp_path / "financial-events.db")
    def send(recipient, body, ref):
        sent.append((recipient, body, ref))
        return {"message_id": str(len(sent))}
    from dataclasses import replace
    settings = replace(MissingDocumentSettings.from_file(
        ROOT / "config/communications/accounting-missing-documents-v1.json"),
        enabled=True, recipients=recipients)
    flow = MissingAccountingDocumentNotice(
        state=state, send_via_existing_teams=send,
        verify_teams_readback=verify, event_policy=policy(), settings=settings)
    return flow, state


def test_registered_event_is_configuration_only():
    config = json.loads((ROOT / "config/communications/teams-workflow-policy-v1.json").read_text())
    assert config["enabled"] is False
    assert config["events"]["accounting.missing_documents"]["title"] == "Missing accounting documents"
    with pytest.raises(Exception, match="enabled"):
        TeamsWorkflowConfiguration.parse(config).event("accounting.missing_documents")


def test_only_missing_account_after_sharepoint_and_mail_review(tmp_path):
    sent = []
    flow, state = make(tmp_path, sent)
    a, b, c = accounts()
    outcome = flow.request(
        expected=accounts(), sharepoint=SourceReview(True, frozenset({a.key})),
        approved_mail_search=lambda: SourceReview(True, frozenset({c.key})), now=WHEN)
    assert outcome["sent"] == 3 and outcome["missing"] == 1
    assert len(sent) == 3
    assert all(b.label in body and a.label not in body and c.label not in body
               for _, body, _ in sent)
    assert all("Checked approved email" in body for _, body, _ in sent)
    assert len(set(ref for _, _, ref in sent)) == 3
    assert state.verify_event_chain()
    # A second daily run makes no duplicate request for the same missing document.
    second = flow.request(expected=accounts(),
        sharepoint=SourceReview(True, frozenset({a.key, c.key})),
        approved_mail_search=lambda: SourceReview(True, frozenset()), now=WHEN)
    assert second["sent"] == 0 and len(sent) == 3


def test_newly_missing_document_does_not_repeat_previous_requests(tmp_path):
    sent = []
    flow, _ = make(tmp_path, sent)
    a, b, c = accounts()
    flow.request(expected=accounts(), sharepoint=SourceReview(True, frozenset({a.key, c.key})),
                 approved_mail_search=lambda: SourceReview(True, frozenset()), now=WHEN)
    later = flow.request(expected=accounts(), sharepoint=SourceReview(True, frozenset({c.key})),
                 approved_mail_search=lambda: SourceReview(True, frozenset()), now=WHEN)
    assert later["sent"] == 3
    assert len(sent) == 6
    assert all(a.label in body and b.label not in body for _, body, _ in sent[3:])


def test_incomplete_sharepoint_scan_never_sends(tmp_path):
    sent = []
    flow, _ = make(tmp_path, sent)
    count = []
    outcome = flow.request(expected=accounts(), sharepoint=SourceReview(False, frozenset()),
        approved_mail_search=lambda: count.append("called"), now=WHEN)
    assert outcome["status"] == "blocked_source_incomplete"
    assert not sent and not count


def test_unavailable_mail_does_not_claim_it_was_checked(tmp_path):
    sent = []
    flow, _ = make(tmp_path, sent, recipients=("lori@teamaot.com",))
    def blocked():
        raise PermissionError("not authorized")
    outcome = flow.request(expected=accounts(), sharepoint=SourceReview(True, frozenset()),
                           approved_mail_search=blocked, now=WHEN)
    assert outcome["email_checked"] is False
    assert outcome["status"] == "blocked_email_incomplete"
    assert not sent


def test_unknown_delivery_is_not_blindly_retried(tmp_path):
    sent = []
    flow, state = make(tmp_path, sent, verify=lambda *_: False,
                       recipients=("arnold@teamaot.com",))
    first = flow.request(expected=accounts(), sharepoint=SourceReview(True, frozenset()),
                         approved_mail_search=lambda: SourceReview(True, frozenset()), now=WHEN)
    assert first["sent"] == 0
    assert first["outcomes"][0]["status"] == "delivery_unverified"
    again = flow.request(expected=accounts(), sharepoint=SourceReview(True, frozenset()),
                         approved_mail_search=lambda: SourceReview(True, frozenset()), now=WHEN)
    assert again["sent"] == 0 and len(sent) == 1 and state.verify_event_chain()


def test_rejects_invalid_account_or_recipient(tmp_path):
    with pytest.raises(ValueError):
        RequiredStatement("Bank", "Card", "unknown", "2026-11")
    with pytest.raises(ValueError):
        make(tmp_path, [], recipients=("lori@teamaot.com", "lori@teamaot.com"))


def test_existing_daily_scan_supplies_only_verified_statements_to_notice(tmp_path, monkeypatch):
    import jason_runtime.financial_statement_maintenance as mod
    from test_financial_statement_maintenance import FakeSharePoint, FakeAudit
    from jason_runtime.financial_statement_maintenance import FinancialStatementMaintenance
    client = FakeSharePoint()
    client.data["file1"] = (
        b"Atlantic Union Bank\nAccount ending in 3049\nStatement Period 11/01/2026\n"
    )
    monkeypatch.setattr(mod, "extract_pdf_text", lambda data: data.decode())
    sent = []
    notice, state = make(tmp_path, sent, recipients=("lori@teamaot.com",))
    required = (
        RequiredStatement("Atlantic Union Bank", "Checking 3049", "3049", "2026-11"),
        RequiredStatement("PNC Bank", "Checking 5842", "5842", "2026-11"),
    )
    clock = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
    worker = FinancialStatementMaintenance(
        client=client, state=state, tenant_id="tenant", drive_id="drive",
        now=lambda: clock, audit=FakeAudit(),
        missing_documents_notice=notice,
        approved_mail_search=lambda: SourceReview(True, frozenset()),
        required_statements=required)
    result = worker.run_once(now=clock)
    assert result["success"]
    assert result["missing_document_notification"]["missing"] == 1
    assert len(sent) == 1
    assert "PNC Bank" in sent[0][1]
    assert "Atlantic Union Bank" not in sent[0][1]
    assert state.verify_event_chain()


def test_account_list_and_recipients_are_configuration_not_code():
    from jason_runtime.accounting_missing_documents import MissingDocumentSettings
    p = ROOT / "config/communications/accounting-missing-documents-v1.json"
    cfg = MissingDocumentSettings.from_file(p)
    assert cfg.enabled is False
    assert len(cfg.requirements("2026-11")) == 7
    assert cfg.requirements("2026-11")[0].period == "2026-11"
    assert cfg.recipients == ("lori@teamaot.com", "arnold@teamaot.com", "al@teamaot.com")
    assert cfg.approved_mailboxes == ("lori@teamaot.com", "arnold@teamaot.com")


def test_disabled_accounting_settings_block_send_and_email_lookup(tmp_path):
    from dataclasses import replace
    sent = []
    flow, _ = make(tmp_path, sent)
    flow.settings = replace(flow.settings, enabled=False)
    looked_up = []
    result = flow.request(expected=accounts(),
                          sharepoint=SourceReview(True, frozenset()),
                          approved_mail_search=lambda: looked_up.append(True), now=WHEN)
    assert result["status"] == "disabled" and result["sent"] == 0
    assert not sent and not looked_up


def test_unapproved_account_rejected_before_email_lookup(tmp_path):
    sent = []
    flow, _ = make(tmp_path, sent)
    unknown = RequiredStatement("Unmapped Bank", "Checking", "9999", "2026-11")
    looked_up = []
    with pytest.raises(PermissionError, match="unapproved account"):
        flow.request(expected=(unknown,), sharepoint=SourceReview(True, frozenset()),
                     approved_mail_search=lambda: looked_up.append(True), now=WHEN)
    assert not sent and not looked_up


def test_partial_mail_search_does_not_trigger_missing_document_request(tmp_path):
    sent = []
    flow, _ = make(tmp_path, sent)
    outcome = flow.request(expected=accounts(),
        sharepoint=SourceReview(True, frozenset()),
        approved_mail_search=lambda: SourceReview(False, frozenset()),
        now=WHEN)
    assert outcome["status"] == "blocked_email_incomplete"
    assert outcome["sent"] == 0
    assert not sent
