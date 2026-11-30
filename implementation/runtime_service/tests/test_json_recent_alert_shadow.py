"""DRMM JSON source-only exact read/legacy-verifier/approval-denial evidence."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from jason_runtime.json_recent_alert_shadow import (
    JsonRecentAlertBoundaryError, classify_recent_alert_json_shadow,
)

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
DEVICE = "device-1"
CLIENT = "777"


def alert(**changes):
    record = {
        "alertUid": "a-123",
        "timestamp": int((NOW - timedelta(hours=1)).timestamp() * 1000),
        "ticketNumber": "T-42",
        "alertContext": {"@class": "endpoint_security_threat_ctx"},
        "alertSourceInfo": {"deviceUid": DEVICE},
    }
    record.update(changes)
    return record


class ReadPort:
    """Synthetic read-only port; it has no action execution credentials."""
    def __init__(self, *, online=True, av_enabled=True, detections=None):
        self.responses = {
            "endpoint.device.read": {"status": "succeeded", "evidence": {
                "record": {"resource_id": DEVICE, "companyID": CLIENT, "online": online}}},
            "endpoint.security.status.read": {"status": "succeeded", "evidence": {
                "data": {"resource_matches": [{"agent_id": "edr-1", "resource_id": DEVICE,
                    "companyID": CLIENT, "datto_av": {
                        "enabled": av_enabled, "connected": True,
                        "engine_ready": True}}]}}},
            "endpoint.security.detection.search": {"status": "succeeded", "evidence": {
                "data": {"alerts": detections or [],
                    "total_count": len(detections or [])}}},
        }
        self.calls = []

    def execute(self, capability, arguments):
        self.calls.append((capability, dict(arguments)))
        if capability not in self.responses:
            raise AssertionError("Source-only verifier requested an unauthorized action")
        return self.responses[capability]


def classify(reads=None, **changes):
    port = reads if reads is not None else ReadPort()
    args = {"alert": alert(), "expected_client_id": CLIENT,
            "observed_at": NOW, "reads": port}
    args.update(changes)
    return classify_recent_alert_json_shadow(**args), port


def test_verified_healthy_evidence_is_never_an_execution_grant():
    result, port = classify()
    assert result.disposition == "healthy_evidence_requires_exact_promotion"
    assert result.verifier_outcome == "healthy"
    assert result.provider_execution_authorized is False
    assert result.alert_uid == "a-123" and result.device_uid == DEVICE
    assert result.read_capabilities == (
        "endpoint.device.read", "endpoint.security.status.read",
        "endpoint.security.detection.search")
    assert port.calls[-1] == ("endpoint.security.detection.search", {
        "agent_id": "edr-1", "archived": False, "limit": 50})


@pytest.mark.parametrize("state,expected,reads", [
    ("offline", "waiting_device_no_mutation", {"online": False}),
    ("active", "unhealthy_no_mutation", {"detections": [{"id": "active-1"}]}),
    ("av_unhealthy", "unhealthy_no_mutation", {"av_enabled": False}),
])
def test_existing_legacy_verifier_safe_negative_decisions(state, expected, reads):
    result, port = classify(reads=ReadPort(**reads))
    assert result.disposition == expected
    assert not result.provider_execution_authorized
    assert len(port.calls) <= 3


def test_unsupported_and_old_alerts_do_not_call_providers():
    for record, expected in (
        (alert(alertContext={"@class": "not_registered"}), "unsupported_alert_no_mutation"),
        (alert(timestamp=int((NOW - timedelta(hours=25)).timestamp()*1000)),
         "outside_window_no_mutation"),
        (alert(timestamp=int((NOW + timedelta(minutes=1)).timestamp()*1000)),
         "outside_window_no_mutation"),
    ):
        result, reads = classify(alert=record)
        assert result.disposition == expected
        assert reads.calls == []


@pytest.mark.parametrize("change", [
    {"expected_client_id": ""},
    {"observed_at": NOW.replace(tzinfo=None)},
    {"lookback_hours": True},
    {"alert": alert(alertUid="")},
    {"alert": alert(timestamp=True)},
    {"alert": alert(companyID="different")},
    {"alert": alert(alertSourceInfo={"deviceUid": ""})},
    {"alert": alert(ticketNumber=123)},
])
def test_invalid_scope_and_time_are_denied_before_provider_read(change):
    reads = ReadPort()
    with pytest.raises(JsonRecentAlertBoundaryError):
        classify(reads=reads, **change)
    assert reads.calls == []


@pytest.mark.parametrize("mutate", [
    lambda p: p.responses["endpoint.device.read"]["evidence"]["record"].update(companyID="foreign"),
    lambda p: p.responses["endpoint.device.read"]["evidence"]["record"].update(online="true"),
    lambda p: p.responses["endpoint.security.status.read"]["evidence"]["data"]["resource_matches"][0].pop("resource_id"),
    lambda p: p.responses["endpoint.security.status.read"]["evidence"]["data"]["resource_matches"][0].pop("companyID"),
    lambda p: p.responses["endpoint.security.status.read"]["evidence"]["data"]["resource_matches"].append(
        {"agent_id": "different", "datto_av": {"enabled": True, "connected": True, "engine_ready": True}}),
    lambda p: p.responses["endpoint.security.status.read"]["evidence"]["data"]["resource_matches"][0]["datto_av"].update(enabled="true"),
    lambda p: p.responses["endpoint.security.detection.search"]["evidence"]["data"].pop("total_count"),
    lambda p: p.responses["endpoint.security.detection.search"]["evidence"]["data"].update(next_page="cursor"),
    lambda p: p.responses["endpoint.security.detection.search"]["evidence"]["data"].update(alerts=["invalid"]),
])
def test_no_healthy_inference_from_malformed_or_truncated_provider_records(mutate):
    reads = ReadPort()
    mutate(reads)
    with pytest.raises(JsonRecentAlertBoundaryError):
        classify(reads=reads)
    assert len(reads.calls) <= 3


def test_canonical_json_graph_still_blocks_unapproved_mutations():
    from autonomous_remediation.playbook_document import validate_playbook_document
    from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
    candidate = (Path(__file__).resolve().parents[3] /
        "docs/playbooks/json/migration/candidates/drmm_recent_alert_reconciliation.v1.json")
    doc = validate_playbook_document(json.loads(candidate.read_text()))
    interpreter = JsonPlaybookInterpreter(doc)
    assert interpreter.instruction(step_id="approval_gate", facts={}).step_id == "skip_no_mutation"
    assert interpreter.instruction(step_id="approval_gate", facts={
        "current_nonarchived_detection_count": 0,
        "exact_agent_and_av_engine_healthy": True,
    }).step_id == "skip_no_mutation"


def test_missing_governed_read_port_is_explicitly_denied():
    with pytest.raises(JsonRecentAlertBoundaryError,
                       match="READ_PORT_REQUIRED"):
        classify(reads=object())


def test_failed_authoritative_read_cannot_claim_healthy():
    port = ReadPort()
    port.responses["endpoint.security.status.read"] = {"status": "unavailable"}
    outcome, observed = classify(reads=port)
    assert outcome.disposition == "inconclusive_no_mutation"
    assert outcome.provider_execution_authorized is False
    assert len(observed.calls) == 2


class TicketReadPort:
    def __init__(self, records=(), *, complete=True):
        self.records = list(records)
        self.complete = complete
        self.calls = []

    def execute(self, capability, arguments):
        self.calls.append((capability, dict(arguments)))
        assert capability == "service.ticket.search"
        return {"status": "succeeded", "evidence": {"data": {
            "items": self.records,
            "pageDetails": {"totalCount": len(self.records)
                            + (0 if self.complete else 1),
                            "hasNextPage": False}}}}


def ticket_record(**change):
    record = {"id": 101, "ticketNumber": "T-42", "companyID": CLIENT,
              "status": 1}
    record.update(change)
    return record


def test_exact_ticket_link_reader_never_creates_mutation_authority():
    from jason_runtime.json_recent_alert_shadow import verify_recent_alert_ticket_link_readonly
    port = TicketReadPort([ticket_record()])
    result = verify_recent_alert_ticket_link_readonly(
        alert=alert(), expected_client_id=CLIENT, reads=port)
    assert result.disposition == "unique_open_requires_exact_action_grant"
    assert result.ticket_id == 101 and not result.provider_execution_authorized
    assert port.calls == [("service.ticket.search", {
        "ticket_number": "T-42", "page_size": 5})]
    completed = verify_recent_alert_ticket_link_readonly(
        alert=alert(), expected_client_id=CLIENT,
        reads=TicketReadPort([ticket_record(status=5)]))
    assert completed.disposition == "already_complete_no_mutation"
    absent = verify_recent_alert_ticket_link_readonly(
        alert=alert(), expected_client_id=CLIENT, reads=TicketReadPort())
    assert absent.disposition == "exact_ticket_not_found_human_review"


@pytest.mark.parametrize("records,complete", [
    ([ticket_record(companyID="foreign")], True),
    ([ticket_record(ticketNumber="unrelated")], True),
    ([ticket_record(id=0)], True),
    ([ticket_record(status="unknown")], True),
    ([ticket_record(), ticket_record(id=102)], True),
    ([ticket_record()], False),
    (["not an Autotask ticket"], True),
])
def test_foreign_ambiguous_or_incomplete_ticket_search_denied(records, complete):
    from jason_runtime.json_recent_alert_shadow import (
        verify_recent_alert_ticket_link_readonly,
    )
    with pytest.raises(JsonRecentAlertBoundaryError):
        verify_recent_alert_ticket_link_readonly(
            alert=alert(), expected_client_id=CLIENT,
            reads=TicketReadPort(records, complete=complete))


def test_ticket_search_boolean_like_pagination_is_not_complete():
    from jason_runtime.json_recent_alert_shadow import (
        verify_recent_alert_ticket_link_readonly,
    )
    class WrongPagination(TicketReadPort):
        def execute(self, capability, arguments):
            result = super().execute(capability, arguments)
            result["evidence"]["data"]["pageDetails"]["hasNextPage"] = 0
            return result
    with pytest.raises(JsonRecentAlertBoundaryError,
                       match="TICKET_SEARCH_INCOMPLETE"):
        verify_recent_alert_ticket_link_readonly(
            alert=alert(), expected_client_id=CLIENT,
            reads=WrongPagination([ticket_record()]))


@pytest.mark.parametrize("state,port_options", [
    ("healthy", {}),
    ("offline", {"online": False}),
    ("engine_unhealthy", {"av_enabled": False}),
    ("active_detection", {"detections": [{"id": "active-1"}]}),
])
def test_same_fixture_legacy_verifier_and_json_shadow_agree(state, port_options):
    """Explicit same-evidence decision parity; no provider actions in either lane."""
    from jason_runtime.daily_drmm_alert_reconciliation import RecentAlertVerifierRegistry
    original_port = ReadPort(**port_options)
    shadow_port = ReadPort(**port_options)
    legacy = RecentAlertVerifierRegistry(original_port).verify(alert())
    shadow, _ = classify(reads=shadow_port)
    assert shadow.verifier_outcome == legacy.outcome, state
    assert shadow.provider_execution_authorized is False
    assert [(capability, arguments) for capability, arguments in original_port.calls] == [
        (capability, arguments) for capability, arguments in shadow_port.calls], state
    if legacy.outcome == "healthy":
        assert shadow.disposition == "healthy_evidence_requires_exact_promotion"
    else:
        assert shadow.disposition.endswith("_no_mutation")


@pytest.mark.parametrize("state,options,expected", [
    ("healthy", {}, "healthy_evidence_requires_exact_promotion"),
    ("offline", {"online": False}, "waiting_device_no_mutation"),
    ("engine_unhealthy", {"av_enabled": False}, "unhealthy_no_mutation"),
    ("active_detection", {"detections": [{"id": "active-1"}]}, "unhealthy_no_mutation"),
])
def test_only_verified_non_authorizing_facts_reach_json_decisions(state, options, expected):
    """The existing JSON interpreter may inspect evidence, never derive approval."""
    from autonomous_remediation.playbook_document import validate_playbook_document
    from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
    candidate = (Path(__file__).resolve().parents[3] /
        "docs/playbooks/json/migration/candidates/drmm_recent_alert_reconciliation.v1.json")
    interpreter = JsonPlaybookInterpreter(
        validate_playbook_document(json.loads(candidate.read_text())))
    result, _ = classify(reads=ReadPort(**options))
    facts = dict(result.diagnostic_facts)
    assert result.disposition == expected
    assert result.provider_execution_authorized is False
    assert "exact_reconciliation_owner_promotion_verified" not in facts
    assert interpreter.instruction(step_id="recent_gate", facts=facts).step_id == "read_device"
    if state == "healthy":
        assert facts["current_nonarchived_detection_count"] == 0
        assert interpreter.instruction(step_id="online_gate", facts=facts).step_id == "read_security_status"
        assert interpreter.instruction(step_id="engine_gate", facts=facts).step_id == "read_active_detections"
        assert interpreter.instruction(step_id="detections_gate", facts=facts).step_id == "skip_no_mutation"
    elif state == "offline":
        assert facts["exact_endpoint_online"] is False
        assert interpreter.instruction(step_id="online_gate", facts=facts).step_id == "skip_no_mutation"
        assert "exact_agent_and_av_engine_healthy" not in facts
    elif state == "engine_unhealthy":
        assert facts["exact_agent_and_av_engine_healthy"] is False
        assert interpreter.instruction(step_id="engine_gate", facts=facts).step_id == "skip_no_mutation"
        assert "current_nonarchived_detection_count" not in facts
    else:
        assert facts["current_nonarchived_detection_count"] == 1
        assert interpreter.instruction(step_id="detections_gate", facts=facts).step_id == "skip_no_mutation"
    assert interpreter.instruction(step_id="approval_gate", facts=facts).step_id == "skip_no_mutation"


def test_old_or_unsupported_alert_does_not_claim_current_healthy_facts():
    old, _ = classify(alert=alert(timestamp=int((NOW - timedelta(days=2)).timestamp() * 1000)))
    assert dict(old.diagnostic_facts) == {"alert_in_24_hour_window": False}
    unsupported, _ = classify(alert=alert(alertContext={"@class": "eventlog_ctx"}))
    assert dict(unsupported.diagnostic_facts) == {
        "alert_in_24_hour_window": True, "registered_alert_class": "unsupported"}
    assert "exact_reconciliation_owner_promotion_verified" not in dict(unsupported.diagnostic_facts)
