from __future__ import annotations

import json

from jason_runtime.http import RuntimeHttpApplication


class Ingress:
    def __init__(self, result=None):
        self.requests = []
        self.result = result or {
            "request_id": "req-1",
            "correlation_id": "corr-1",
            "status": "completed",
            "transport_message_id": "msg-1",
            "orchestration_status": "succeeded",
        }

    def handle(self, envelope):
        self.requests.append(dict(envelope))
        return dict(self.result)


def request_body():
    return json.dumps(
        {
            "kind": "conversation.turn",
            "request_id": "req-1",
            "correlation_id": "corr-1",
            "text": "",
            "message_id": "teams-message-1",
            "interaction": {
                "kind": "approval.submit",
                "approval_id": "planapproval-test-1",
                "decision": "approve",
                "selections": {},
                "channel_response_id": "teams-message-1",
            },
            "signature": "opaque",
        }
    ).encode()


def test_health_does_not_execute_ingress():
    ingress = Ingress()
    response = RuntimeHttpApplication(ingress).dispatch(
        method="GET",
        path="/healthz",
        headers={},
        body=b"",
    )
    assert response.status_code == 200
    assert response.body["status"] == "ok"
    assert response.body["authority"] == "central-orchestrator"
    assert ingress.requests == []


def test_structured_card_is_passed_unchanged_to_governed_ingress():
    ingress = Ingress()
    body = request_body()
    response = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json; charset=utf-8"},
        body=body,
    )
    assert response.status_code == 200
    assert response.body["status"] == "completed"
    assert ingress.requests == [json.loads(body)]


def test_http_layer_cannot_turn_rejection_into_success():
    ingress = Ingress(
        {
            "request_id": "req-1",
            "correlation_id": "corr-1",
            "status": "rejected",
            "error_code": "transport_authentication_failed",
        }
    )
    response = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=request_body(),
    )
    assert response.status_code == 401
    assert response.body["status"] == "rejected"


def test_duplicate_authenticated_message_is_successful_idempotent_transport():
    ingress = Ingress(
        {
            "request_id": "req-duplicate",
            "correlation_id": "corr-duplicate",
            "status": "duplicate",
            "error_code": "duplicate_message",
            "message_id": "teams-message-1",
        }
    )
    response = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=request_body(),
    )

    assert response.status_code == 200
    assert response.body["status"] == "duplicate"
    assert response.body["error_code"] == "duplicate_message"


def test_replay_rejection_is_conflict_not_success():
    ingress = Ingress(
        {
            "request_id": "req-1",
            "correlation_id": "corr-1",
            "status": "rejected",
            "error_code": "replay_detected",
        }
    )
    response = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=request_body(),
    )
    assert response.status_code == 409


def test_non_json_and_oversized_requests_fail_before_ingress():
    ingress = Ingress()
    app = RuntimeHttpApplication(ingress, max_body_bytes=8)

    oversized = app.dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=b"123456789",
    )
    assert oversized.status_code == 413

    wrong_type = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "text/plain"},
        body=b"{}",
    )
    assert wrong_type.status_code == 415
    assert ingress.requests == []


def test_unknown_ingress_status_fails_closed():
    ingress = Ingress({"status": "mystery"})
    response = RuntimeHttpApplication(ingress).dispatch(
        method="POST",
        path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=request_body(),
    )
    assert response.status_code == 500


def test_clarification_required_is_successful_conversation_transport():
    ingress = Ingress(
        {
            "request_id":
                "req-clarification",
            "correlation_id":
                "corr-clarification",
            "status":
                "clarification_required",
            "error_code":
                "canonical_fact_ambiguous",
            "clarification": {
                "text":
                    "Do you mean LAN or WAN?",
                "candidate_facts": [
                    "LAN IP address",
                    "WAN IP address",
                ],
                "requires_complete_request":
                    True,
            },
        }
    )

    response = RuntimeHttpApplication(
        ingress
    ).dispatch(
        method="POST",
        path=(
            "/v1/openclaw/teams/"
            "conversation"
        ),
        headers={
            "Content-Type":
                "application/json"
        },
        body=request_body(),
    )

    assert response.status_code == 200

    assert (
        response.body["status"]
        == "clarification_required"
    )


def test_healthz_degrades_when_ticket_supervisor_is_stale():
    from jason_runtime.http import RuntimeHttpApplication
    class Ingress:
        def handle(self, envelope):
            return {}
    app = RuntimeHttpApplication(
        ingress=Ingress(),
        health_probe=lambda: {"status": "degraded", "ticket_worker": "heartbeat_stale"},
    )
    response = app.dispatch(method="GET", path="/healthz", headers={}, body=b"")
    assert response.status_code == 503
    assert response.body["ticket_worker"]["ticket_worker"] == "heartbeat_stale"


def test_freeform_teams_chat_and_document_intake_rejected_before_ingress():
    ingress = Ingress()
    app = RuntimeHttpApplication(ingress)
    for extra in ({}, {"documents": [{"name": "invoice.pdf"}]}, {"text": "buy this item"}):
        payload = json.loads(request_body())
        payload.pop("interaction")
        payload.update(extra)
        result = app.dispatch(
            method="POST",
            path="/v1/openclaw/teams/conversation",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode(),
        )
        assert result.status_code == 400
        assert result.body == {
            "status": "rejected", "error_code": "teams_structured_interaction_only"
        }
    assert ingress.requests == []


def test_unknown_structured_kind_is_rejected_by_existing_governed_ingress():
    ingress = Ingress({"status": "rejected", "error_code": "invalid_conversation_contract"})
    payload = json.loads(request_body())
    payload["interaction"]["kind"] = "unreviewed.chat"
    result = RuntimeHttpApplication(ingress).dispatch(
        method="POST", path="/v1/openclaw/teams/conversation",
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload).encode(),
    )
    assert result.status_code == 400
    assert ingress.requests == [payload]


def test_malformed_interaction_is_never_forwarded_to_ingress():
    ingress = Ingress()
    for malformed in (None, "approval.submit", {}, {"kind": ""}):
        payload = json.loads(request_body())
        payload["interaction"] = malformed
        result = RuntimeHttpApplication(ingress).dispatch(
            method="POST", path="/v1/openclaw/teams/conversation",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode(),
        )
        assert result.status_code == 400
        assert result.body["error_code"] == "teams_structured_interaction_only"
    assert ingress.requests == []


def test_all_supported_signed_card_kinds_reach_existing_ingress_unchanged():
    for kind in ("approval.submit", "procurement.submit", "hardware.billing.disposition"):
        ingress = Ingress()
        payload = json.loads(request_body())
        payload["interaction"]["kind"] = kind
        result = RuntimeHttpApplication(ingress).dispatch(
            method="POST", path="/v1/openclaw/teams/conversation",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode(),
        )
        assert result.status_code == 200
        assert ingress.requests == [payload]
