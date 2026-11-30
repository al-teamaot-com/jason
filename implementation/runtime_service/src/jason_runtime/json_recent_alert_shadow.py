"""Read-only JSON migration adapter for the existing DRMM recent-alert verifier.

Preserves the legacy domain verifier without creating another scheduler,
action path, promotion, ticket update, provider credential or execution grant.
Only a caller's independently governed Observe port may supply live facts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from .daily_drmm_alert_reconciliation import RecentAlertVerifierRegistry
from .json_readonly_evidence import bounded_record_shape


class JsonRecentAlertBoundaryError(RuntimeError):
    pass


@dataclass(frozen=True)
class JsonRecentAlertShadowResult:
    disposition: str
    alert_uid: str
    device_uid: str
    ticket_number: str | None
    verifier_outcome: str | None
    read_capabilities: tuple[str, ...]
    provider_execution_authorized: bool = False
    # Source-only instruction facts. Never include an Owner approval, grant or action authority.
    diagnostic_facts: tuple[tuple[str, Any], ...] = ()


class _GuardedSecurityReads:
    """Constrain legacy verifier reads to one exact endpoint and a complete result."""

    EXPECTED = ("endpoint.device.read", "endpoint.security.status.read",
                "endpoint.security.detection.search")

    def __init__(self, delegate, *, client_id: str, device_uid: str):
        self.delegate = delegate
        self.client_id = client_id
        self.device_uid = device_uid
        self.agent_id = None
        self.calls: list[str] = []
        self.verified_facts: dict[str, Any] = {}

    def execute(self, capability: str, arguments: Mapping[str, Any]):
        index = len(self.calls)
        if index >= len(self.EXPECTED) or capability != self.EXPECTED[index]:
            raise JsonRecentAlertBoundaryError("RECENT_ALERT_READ_SEQUENCE_CHANGED")
        if capability in self.EXPECTED[:2]:
            expected = {"resource_id": self.device_uid}
        else:
            expected = {"agent_id": self.agent_id, "archived": False, "limit": 50}
        if not isinstance(arguments, Mapping) or dict(arguments) != expected:
            raise JsonRecentAlertBoundaryError("RECENT_ALERT_READ_SELECTOR_CHANGED")
        result = self.delegate.execute(capability, dict(expected))
        self.calls.append(capability)
        if not isinstance(result, Mapping):
            raise JsonRecentAlertBoundaryError("RECENT_ALERT_READ_RESULT_INVALID")
        if result.get("status") != "succeeded":
            return result  # The existing verifier returns an inconclusive decision.
        evidence = result.get("evidence")
        if not isinstance(evidence, Mapping):
            raise JsonRecentAlertBoundaryError("RECENT_ALERT_READ_EVIDENCE_MISSING")
        if capability == "endpoint.device.read":
            record = evidence.get("record")
            if (not isinstance(record, Mapping) or
                str(record.get("resource_id") or "") != self.device_uid or
                str(record.get("companyID") or "") != self.client_id or
                type(record.get("online")) is not bool):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_DEVICE_SCOPE_UNVERIFIED")
            self.verified_facts.update(
                exact_alert_device_identity=True, exact_endpoint_online=record["online"])
        elif capability == "endpoint.security.status.read":
            data = evidence.get("data")
            matches = data.get("resource_matches") if isinstance(data, Mapping) else None
            if not bounded_record_shape(matches, maximum=1, nonempty=True):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_SECURITY_IDENTITY_AMBIGUOUS")
            security = matches[0]
            if (str(security.get("resource_id") or "") != self.device_uid or
                str(security.get("companyID") or "") != self.client_id):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_SECURITY_SCOPE_CHANGED")
            av = security.get("datto_av")
            if (not isinstance(av, Mapping) or
                any(type(av.get(key)) is not bool for key in
                    ("enabled", "connected", "engine_ready"))):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_AV_EVIDENCE_UNVERIFIED")
            agent_id = security.get("agent_id")
            if not isinstance(agent_id, str) or not agent_id.strip():
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_AGENT_ID_UNVERIFIED")
            self.agent_id = agent_id
            self.verified_facts.update(
                agent_id=agent_id,
                exact_agent_and_av_engine_healthy=(
                    av["enabled"] and av["connected"] and av["engine_ready"]))
        else:
            data = evidence.get("data")
            alerts = data.get("alerts") if isinstance(data, Mapping) else None
            if not bounded_record_shape(alerts, maximum=50):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_DETECTIONS_UNVERIFIED")
            counts = [data[name] for name in
                      ("total", "totalCount", "total_count", "count")
                      if name in data]
            if (not counts or any(type(count) is not int or count != len(alerts)
                                  for count in counts) or
                any(data.get(key) not in (None, False, "") for key in
                    ("nextPage", "next_page", "next", "has_more"))):
                raise JsonRecentAlertBoundaryError("RECENT_ALERT_DETECTIONS_INCOMPLETE")
            self.verified_facts["current_nonarchived_detection_count"] = len(alerts)
        return result


def classify_recent_alert_json_shadow(
    *,
    alert: Mapping[str, Any],
    expected_client_id: str,
    observed_at: datetime,
    reads,
    lookback_hours: int = 24,
) -> JsonRecentAlertShadowResult:
    """Reduce one alert to inert facts, never to an alert-resolution grant."""
    if (not isinstance(alert, Mapping) or
        not isinstance(expected_client_id, str) or not expected_client_id.strip() or
        not isinstance(observed_at, datetime) or observed_at.tzinfo is None or
        type(lookback_hours) is not int or not 1 <= lookback_hours <= 168):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_INPUT_INVALID")
    uid = alert.get("alertUid")
    source = alert.get("alertSourceInfo")
    device_uid = source.get("deviceUid") if isinstance(source, Mapping) else None
    stamp = alert.get("timestamp")
    if (not isinstance(uid, str) or not uid.strip() or
        not isinstance(device_uid, str) or not device_uid.strip() or
        type(stamp) is not int or stamp <= 0):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_EXACT_ALERT_DEVICE_REQUIRED")
    if (alert.get("companyID") is not None and
        str(alert["companyID"]) != expected_client_id):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_CROSS_CLIENT_SCOPE")
    ticket = alert.get("ticketNumber")
    if ticket is not None and (not isinstance(ticket, str) or not ticket.strip()):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_IDENTITY_INVALID")
    try:
        created = datetime.fromtimestamp(stamp / 1000.0, tz=timezone.utc)
    except (ValueError, OverflowError, OSError) as exc:
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_PROVIDER_TIMESTAMP_INVALID") from exc
    if created > observed_at or created < observed_at - timedelta(hours=lookback_hours):
        return JsonRecentAlertShadowResult(
            "outside_window_no_mutation", uid, device_uid, ticket, None, (),
            diagnostic_facts=(("alert_in_24_hour_window", False),))
    context = alert.get("alertContext")
    source_class = context.get("@class") if isinstance(context, Mapping) else None
    if source_class != "endpoint_security_threat_ctx":
        return JsonRecentAlertShadowResult(
            "unsupported_alert_no_mutation", uid, device_uid, ticket,
            "unsupported", (), diagnostic_facts=(
                ("alert_in_24_hour_window", True),
                ("registered_alert_class", "unsupported")))
    if not callable(getattr(reads, "execute", None)):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_GOVERNED_READ_PORT_REQUIRED")
    guarded = _GuardedSecurityReads(reads, client_id=expected_client_id,
                                    device_uid=device_uid)
    decision = RecentAlertVerifierRegistry(guarded).verify(alert)
    disposition = ({
        "healthy": "healthy_evidence_requires_exact_promotion",
        "unhealthy": "unhealthy_no_mutation",
        "waiting": "waiting_device_no_mutation",
        "inconclusive": "inconclusive_no_mutation",
    }).get(decision.outcome, "unsupported_alert_no_mutation")
    safe_facts = {
        "alert_uid": uid, "device_uid": device_uid,
        "alert_in_24_hour_window": True,
        "registered_alert_class": "endpoint_security_threat_ctx",
        **guarded.verified_facts,
    }
    return JsonRecentAlertShadowResult(
        disposition, uid, device_uid, ticket, decision.outcome,
        tuple(guarded.calls), diagnostic_facts=tuple(sorted(safe_facts.items())))


@dataclass(frozen=True)
class JsonRecentAlertTicketLink:
    disposition: str
    ticket_number: str
    ticket_id: int | None
    provider_execution_authorized: bool = False


def verify_recent_alert_ticket_link_readonly(
    *, alert: Mapping[str, Any], expected_client_id: str, reads,
) -> JsonRecentAlertTicketLink:
    """Reuse a governed exact PSA search; no note, closure, or write authority."""
    if (not isinstance(alert, Mapping) or
        not isinstance(expected_client_id, str) or not expected_client_id.strip() or
        not isinstance(alert.get("alertUid"), str) or not alert["alertUid"].strip()):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_LINK_SCOPE_INVALID")
    source = alert.get("alertSourceInfo")
    if (not isinstance(source, Mapping) or
        not isinstance(source.get("deviceUid"), str) or
        not source["deviceUid"].strip()):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_LINK_DEVICE_UNVERIFIED")
    if (alert.get("companyID") is not None and
        str(alert["companyID"]) != expected_client_id):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_LINK_CROSS_CLIENT")
    ticket_number = alert.get("ticketNumber")
    if not isinstance(ticket_number, str) or not ticket_number.strip():
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_NUMBER_REQUIRED")
    if not callable(getattr(reads, "execute", None)):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_GOVERNED_READ_PORT_REQUIRED")
    result = reads.execute("service.ticket.search", {
        "ticket_number": ticket_number, "page_size": 5})
    if not isinstance(result, Mapping) or result.get("status") != "succeeded":
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_READ_FAILED")
    evidence = result.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    items = data.get("items") if isinstance(data, Mapping) else None
    if not bounded_record_shape(items, maximum=5):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_RESULTS_UNVERIFIED")
    details = data.get("pageDetails")
    if (not isinstance(details, Mapping) or
        type(details.get("totalCount")) is not int or
        details["totalCount"] != len(items) or
        (details.get("hasNextPage") is not None and
         details.get("hasNextPage") is not False)):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_SEARCH_INCOMPLETE")
    if not items:
        return JsonRecentAlertTicketLink(
            "exact_ticket_not_found_human_review", ticket_number, None)
    if len(items) != 1:
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_AMBIGUOUS")
    ticket = items[0]
    raw_id, raw_status = ticket.get("id"), ticket.get("status")
    if (str(ticket.get("ticketNumber") or "") != ticket_number or
        str(ticket.get("companyID") or "") != expected_client_id or
        type(raw_id) not in (int, str) or not str(raw_id).isdigit() or
        int(raw_id) <= 0 or
        type(raw_status) not in (int, str) or not str(raw_status).isdigit()):
        raise JsonRecentAlertBoundaryError("RECENT_ALERT_TICKET_IDENTITY_UNVERIFIED")
    return JsonRecentAlertTicketLink(
        "already_complete_no_mutation" if int(raw_status) == 5 else
        "unique_open_requires_exact_action_grant", ticket_number, int(raw_id))
