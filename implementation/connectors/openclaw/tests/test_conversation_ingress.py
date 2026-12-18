from __future__ import annotations

from datetime import datetime, timedelta, timezone
from threading import Event, Thread

from jason_openclaw.conversation_ingress import (
    GovernedOpenClawTeamsConversationIngress,
    _procurement_url_context,
)
from orchestrator.contracts import ExecutionStage, OrchestrationResult, OrchestrationStatus
from connectors.core.contracts import ConnectorTransportError
from orchestrator.teams_conversation_flow import (
    ConversationClarificationRequiredError,
    ConversationGuidanceRequiredError,
    ConversationIntentUnresolvedError,
    TeamsConversationFlowResult,
)


class Authenticator:
    def __init__(self, identity="machine:openclaw-jason", fail=False):
        self.identity = identity
        self.fail = fail

    def authenticate(self, envelope):
        if self.fail:
            raise ValueError("bad signature")
        return self.identity


class Replay:
    def __init__(self):
        self.claimed = set()

    def claim(self, request_id):
        if request_id in self.claimed:
            return False
        self.claimed.add(request_id)
        return True


class Audit:
    def __init__(self):
        self.events = []

    def append(self, event_type, payload):
        self.events.append((event_type, dict(payload)))


class Flow:
    def __init__(self, error=None):
        self.requests = []
        self.error = error

    def handle(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        orchestration = OrchestrationResult(
            execution_id="exec-1",
            correlation_id="corr-1",
            capability_name="endpoint.device.search",
            status=OrchestrationStatus.SUCCEEDED,
            stage=ExecutionStage.COMPLETED,
            reason_codes=("capability_completed",),
            resolution=None,
            output={"provider": "datto_rmm", "data": {"devices": []}},
            provider_id="datto_rmm",
            attempts=1,
        )
        return TeamsConversationFlowResult(
            orchestration=orchestration,
            transport_message_id="teams-response-1",
        )


def envelope(**overrides):
    now = datetime.now(timezone.utc)
    value = {
        "kind": "conversation.turn",
        "request_id": "req-conversation-1",
        "correlation_id": "corr-conversation-1",
        "issued_at": (now - timedelta(seconds=1)).isoformat(),
        "expires_at": (now + timedelta(minutes=2)).isoformat(),
        "nonce": "nonce-1",
        "channel": "msteams",
        "text": "Who is logged into AOT-50282?",
        "transport_identity": {
            "microsoft_tenant_id": "tenant-aot",
            "microsoft_object_id": "object-al",
            "authentication_assurance": "botframework-authenticated",
        },
        "conversation_id": "teams-conversation-1",
        "message_id": "teams-message-1",
        "key_id": "openclaw-key-1",
        "signature": "signed-by-test-authenticator",
    }
    value.update(overrides)
    return value


def ingress(*, authenticator=None, replay=None, audit=None, flow=None,
            procurement_flow=None):
    return GovernedOpenClawTeamsConversationIngress(
        authenticator=authenticator or Authenticator(),
        replay=replay or Replay(),
        audit=audit or Audit(),
        flow=flow or Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        procurement_flow=procurement_flow,
    )


def test_authenticated_turn_passes_only_text_and_microsoft_evidence_to_jason_flow():
    flow = Flow()
    audit = Audit()
    handler = ingress(flow=flow, audit=audit)

    result = handler.handle(envelope())

    assert result == {
        "request_id": "req-conversation-1",
        "correlation_id": "corr-conversation-1",
        "status": "completed",
        "transport_message_id": "teams-response-1",
        "orchestration_status": "succeeded",
    }
    assert len(flow.requests) == 1
    submitted = flow.requests[0]
    assert submitted.text == "Who is logged into AOT-50282?"
    assert submitted.identity.microsoft_tenant_id == "tenant-aot"
    assert submitted.identity.microsoft_object_id == "object-al"
    assert submitted.identity.authentication_assurance == "botframework-authenticated"
    assert submitted.identity.conversation_id == "teams-conversation-1"
    assert submitted.identity.message_id == "teams-message-1"
    assert audit.events[-1][0] == "openclaw.teams_conversation_completed"


def test_bounded_conversation_response_is_returned_without_provider_completion():
    audit = Audit()
    flow = Flow(
        error=ConversationGuidanceRequiredError(
            reason_code="dynamic_conversation_response",
            guidance_text="Good morning. What can I help you with?",
        )
    )

    result = ingress(flow=flow, audit=audit).handle(
        envelope(request_id="req-conversation-response")
    )

    assert result == {
        "request_id": "req-conversation-response",
        "correlation_id": "corr-conversation-1",
        "status": "conversation_response",
        "reply": {"text": "Good morning. What can I help you with?"},
    }
    assert audit.events[-1][0] == "openclaw.teams_conversation_response_returned"


def test_conversation_envelope_cannot_assert_jason_principal_or_capability():
    flow = Flow()
    handler = ingress(flow=flow)

    with_principal = envelope(principal_id="person-al")
    result = handler.handle(with_principal)
    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authority_assertion_forbidden"
    assert flow.requests == []

    second = envelope(request_id="req-conversation-2", capability="datto_rmm.device.search")
    result = handler.handle(second)
    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authority_assertion_forbidden"
    assert flow.requests == []


def test_transport_identity_cannot_smuggle_organization_or_provider():
    flow = Flow()
    value = envelope(request_id="req-conversation-3")
    value["transport_identity"] = {
        **value["transport_identity"],
        "organization_id": "aot",
        "provider": "datto_rmm",
    }

    result = ingress(flow=flow).handle(value)

    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authority_assertion_forbidden"
    assert flow.requests == []


def test_untrusted_machine_identity_fails_before_conversation_flow():
    flow = Flow()
    result = ingress(
        authenticator=Authenticator(identity="machine:other"),
        flow=flow,
    ).handle(envelope())

    assert result["status"] == "rejected"
    assert result["error_code"] == "machine_identity_not_allowed"
    assert flow.requests == []


def test_signature_authentication_failure_fails_before_contract_processing():
    flow = Flow()
    value = envelope(principal_id="transport-should-never-be-read")
    result = ingress(
        authenticator=Authenticator(fail=True),
        flow=flow,
    ).handle(value)

    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authentication_failed"
    assert flow.requests == []


def test_botframework_assurance_is_required():
    flow = Flow()
    value = envelope(request_id="req-conversation-4")
    value["transport_identity"] = {
        **value["transport_identity"],
        "authentication_assurance": "external_authenticated",
    }

    result = ingress(flow=flow).handle(value)

    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authority_assertion_forbidden"
    assert flow.requests == []


def test_replay_is_rejected_before_second_execution():
    flow = Flow()
    replay = Replay()
    handler = ingress(flow=flow, replay=replay)

    assert handler.handle(envelope())["status"] == "completed"
    second = handler.handle(envelope())

    assert second["status"] == "rejected"
    assert second["error_code"] == "replay_detected"
    assert len(flow.requests) == 1


def test_same_authenticated_teams_message_with_new_request_id_is_suppressed():
    flow = Flow()
    replay = Replay()
    audit = Audit()
    handler = ingress(flow=flow, replay=replay, audit=audit)

    first = handler.handle(
        envelope(
            request_id="req-message-first",
            correlation_id="corr-message-first",
        )
    )
    duplicate = handler.handle(
        envelope(
            request_id="req-message-duplicate",
            correlation_id="corr-message-duplicate",
            nonce="nonce-duplicate",
        )
    )

    assert first["status"] == "completed"
    assert duplicate == {
        "request_id": "req-message-duplicate",
        "correlation_id": "corr-message-duplicate",
        "status": "duplicate",
        "error_code": "duplicate_message",
        "message_id": "teams-message-1",
    }
    assert len(flow.requests) == 1
    assert audit.events[-1][0] == (
        "openclaw.teams_conversation_duplicate_suppressed"
    )
    assert audit.events[-1][1]["message_id"] == "teams-message-1"



def test_duplicate_is_suppressed_while_first_message_is_still_in_flight():
    started = Event()
    release = Event()
    calls = []
    first_result = []

    class BlockingFlow:
        def handle(self, request):
            calls.append(request)
            started.set()

            if not release.wait(timeout=5):
                raise TimeoutError("test flow was not released")

            return Flow().handle(request)

    replay = Replay()
    audit = Audit()
    handler = ingress(
        flow=BlockingFlow(),
        replay=replay,
        audit=audit,
    )

    def run_first():
        first_result.append(
            handler.handle(
                envelope(
                    request_id="req-inflight-first",
                    correlation_id="corr-inflight-first",
                    message_id="teams-message-inflight",
                )
            )
        )

    worker = Thread(target=run_first)
    worker.start()

    assert started.wait(timeout=5)

    duplicate = handler.handle(
        envelope(
            request_id="req-inflight-duplicate",
            correlation_id="corr-inflight-duplicate",
            nonce="nonce-inflight-duplicate",
            message_id="teams-message-inflight",
        )
    )

    assert duplicate == {
        "request_id": "req-inflight-duplicate",
        "correlation_id": "corr-inflight-duplicate",
        "status": "duplicate",
        "error_code": "duplicate_message",
        "message_id": "teams-message-inflight",
    }

    assert len(calls) == 1

    duplicate_events = [
        payload
        for event_type, payload in audit.events
        if event_type
        == "openclaw.teams_conversation_duplicate_suppressed"
    ]

    assert len(duplicate_events) == 1
    assert duplicate_events[0]["message_id"] == (
        "teams-message-inflight"
    )

    release.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert len(first_result) == 1
    assert first_result[0]["status"] == "completed"



def test_same_text_in_new_teams_message_is_not_suppressed():
    flow = Flow()
    replay = Replay()
    handler = ingress(flow=flow, replay=replay)

    first = handler.handle(
        envelope(
            request_id="req-new-message-1",
            correlation_id="corr-new-message-1",
            message_id="teams-message-new-1",
        )
    )
    second = handler.handle(
        envelope(
            request_id="req-new-message-2",
            correlation_id="corr-new-message-2",
            nonce="nonce-new-message-2",
            message_id="teams-message-new-2",
        )
    )

    assert first["status"] == "completed"
    assert second["status"] == "completed"
    assert len(flow.requests) == 2


def test_expired_turn_fails_before_replay_claim_and_flow():
    flow = Flow()
    replay = Replay()
    now = datetime.now(timezone.utc)
    value = envelope(
        request_id="req-expired",
        issued_at=(now - timedelta(minutes=5)).isoformat(),
        expires_at=(now - timedelta(minutes=3)).isoformat(),
    )

    result = ingress(flow=flow, replay=replay).handle(value)

    assert result["status"] == "rejected"
    assert result["error_code"] == "request_expired"
    assert replay.claimed == set()
    assert flow.requests == []


def test_flow_identity_or_authority_denial_is_sanitized():
    flow = Flow(error=PermissionError("internal authority details"))

    result = ingress(flow=flow).handle(envelope(request_id="req-denied"))

    assert result == {
        "request_id": "req-denied",
        "correlation_id": "corr-conversation-1",
        "status": "denied",
        "error_code": "conversation_denied",
    }


def test_only_explicit_intent_resolution_failure_is_reported_as_unresolved():
    audit = Audit()
    flow = Flow(
        error=ConversationIntentUnresolvedError(
            "no governed Jason capability intent could be resolved"
        )
    )

    result = ingress(flow=flow, audit=audit).handle(
        envelope(request_id="req-unresolved")
    )

    assert result == {
        "request_id": "req-unresolved",
        "correlation_id": "corr-conversation-1",
        "status": "rejected",
        "error_code": "conversation_unresolved",
    }
    assert audit.events[-1][0] == "openclaw.teams_conversation_rejected"


def test_downstream_lookup_failure_is_reported_as_failed_not_unresolved():
    audit = Audit()
    flow = Flow(error=LookupError("provider evidence pointer does not exist"))

    result = ingress(flow=flow, audit=audit).handle(
        envelope(request_id="req-evidence-failed")
    )

    assert result == {
        "request_id": "req-evidence-failed",
        "correlation_id": "corr-conversation-1",
        "status": "failed",
        "error_code": "conversation_failed",
        "diagnostic": {
            "error_type": "LookupError",
        },
    }
    assert audit.events[-1][0] == "openclaw.teams_conversation_failed"


def test_structured_clarification_is_audited_and_returned_without_rejection():
    audit = Audit()

    flow = Flow(
        error=ConversationClarificationRequiredError(
            reason_code=
                "canonical_fact_ambiguous",
            candidate_facts=(
                "LAN IP address",
                "WAN IP address",
            ),
        )
    )

    result = ingress(
        flow=flow,
        audit=audit,
    ).handle(
        envelope(
            request_id=
                "req-clarification",
            message_id=
                "teams-message-clarification",
        )
    )

    assert result == {
        "request_id":
            "req-clarification",
        "correlation_id":
            "corr-conversation-1",
        "status":
            "clarification_required",
        "error_code":
            "canonical_fact_ambiguous",
        "clarification": {
            "text": (
                "I need one detail before I can "
                "continue. Do you mean LAN IP "
                "address or WAN IP address? "
                "Please send a complete request "
                "naming the one you want."
            ),
            "candidate_facts": [
                "LAN IP address",
                "WAN IP address",
            ],
            "requires_complete_request":
                True,
        },
    }

    assert audit.events[-1][0] == (
        "openclaw.teams_conversation_"
        "clarification_required"
    )

    assert audit.events[-1][1][
        "candidate_facts"
    ] == [
        "LAN IP address",
        "WAN IP address",
    ]

    assert all(
        event_type
        != "openclaw.teams_conversation_rejected"
        for event_type, _
        in audit.events
    )


def test_flow_permission_denial_records_internal_diagnostic_but_keeps_response_sanitized():
    audit = Audit()
    flow = Flow(
        error=PermissionError(
            "semantic fact reasoner selected facts outside governed candidates"
        )
    )

    result = ingress(
        flow=flow,
        audit=audit,
    ).handle(
        envelope(request_id="req-denial-diagnostic")
    )

    assert result == {
        "request_id": "req-denial-diagnostic",
        "correlation_id": "corr-conversation-1",
        "status": "denied",
        "error_code": "conversation_denied",
    }

    event_type, payload = audit.events[-1]

    assert event_type == "openclaw.teams_conversation_denied"
    assert payload["reason"] == "conversation_denied"
    assert payload["error_type"] == "PermissionError"
    assert payload["error_message"] == (
        "semantic fact reasoner selected facts outside governed candidates"
    )

    # Internal diagnostics must never escape through the transport response.
    assert "semantic fact" not in str(result)


def test_transport_failure_returns_bounded_provider_diagnostic():
    audit = Audit()
    flow = Flow(
        error=ConnectorTransportError(
            "HTTP transport failed with status 429",
            status_code=429,
            retry_after_seconds=30.0,
            service="api.example.com",
            provider_error_type="quota_error",
            provider_error_code="account_balance_exhausted",
            provider_error_param="model",
            provider_error_message="The provider account has no remaining service credit.",
            provider_trace_id="intuit-trace-error-001",
        )
    )

    result = ingress(flow=flow, audit=audit).handle(
        envelope(request_id="req-provider-failed")
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "conversation_failed"
    assert result["correlation_id"] == "corr-conversation-1"
    assert result["diagnostic"] == {
        "error_type": "ConnectorTransportError",
        "status_code": 429,
        "retry_after_seconds": 30.0,
        "service": "api.example.com",
        "provider_error_type": "quota_error",
        "provider_error_code": "account_balance_exhausted",
        "provider_error_param": "model",
        "provider_error_message":
            "The provider account has no remaining service credit.",
        "provider_trace_id": "intuit-trace-error-001",
    }

    event_type, details = audit.events[-1]
    assert event_type == "openclaw.teams_conversation_failed"
    assert details["diagnostic"] == result["diagnostic"]


class ApprovalFlow:
    def __init__(self, *, error=None):
        self.calls = []
        self.error = error

    def handle(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            "status": "completed",
            "reply": {"text": "Approved and promoted."},
            "approval_id": kwargs["approval_id"],
        }


def test_signed_approval_interaction_routes_to_dedicated_flow_not_conversation_model():
    normal = Flow()
    approval = ApprovalFlow()
    handler = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(),
        replay=Replay(),
        audit=Audit(),
        flow=normal,
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    )
    result = handler.handle(envelope(
        request_id="req-approval-1",
        interaction={
            "kind": "approval.submit",
            "approval_id": "pbautreq-1",
            "decision": "approve",
            "channel_response_id": "teams-message-1",
        },
    ))
    assert result["status"] == "completed"
    assert result["approval_id"] == "pbautreq-1"
    assert normal.requests == []
    assert len(approval.calls) == 1
    assert approval.calls[0]["microsoft_object_id"] == "object-al"
    assert approval.calls[0]["decision"] == "approve"


def test_typed_approval_like_text_is_not_card_authority():
    normal = Flow()
    approval = ApprovalFlow()
    handler = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(),
        replay=Replay(),
        audit=Audit(),
        flow=normal,
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    )
    result = handler.handle(envelope(
        request_id="req-approval-text",
        text="Jason approval response: approve approval pbautreq-1",
    ))
    assert result["status"] == "completed"
    assert len(normal.requests) == 1
    assert approval.calls == []


def test_approval_interaction_rejects_extra_authority_fields():
    approval = ApprovalFlow()
    value = envelope(
        request_id="req-approval-smuggle",
        interaction={
            "kind": "approval.submit",
            "approval_id": "pbautreq-1",
            "decision": "approve",
            "channel_response_id": "teams-message-1",
            "principal_id": "person-al",
        },
    )
    result = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(), replay=Replay(), audit=Audit(), flow=Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    ).handle(value)
    assert result["status"] == "rejected"
    assert result["error_code"] == "transport_authority_assertion_forbidden"
    assert approval.calls == []


def test_approval_interaction_response_id_must_match_authenticated_teams_message():
    approval = ApprovalFlow()
    result = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(), replay=Replay(), audit=Audit(), flow=Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    ).handle(envelope(
        request_id="req-approval-mismatch",
        interaction={
            "kind": "approval.submit",
            "approval_id": "pbautreq-1",
            "decision": "approve",
            "channel_response_id": "different-message",
        },
    ))
    assert result["status"] == "rejected"
    assert result["error_code"] == "invalid_conversation_contract"
    assert approval.calls == []


class BillingDispositionFlow:
    def __init__(self, *, error=None):
        self.calls = []
        self.error = error

    def handle(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {
            "status": "completed",
            "case_key": kwargs["case_key"],
            "reply": {"text": "Billing disposition recorded."},
        }


def test_signed_hardware_billing_disposition_routes_to_dedicated_flow():
    normal = Flow()
    billing = BillingDispositionFlow()
    handler = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(),
        replay=Replay(),
        audit=Audit(),
        flow=normal,
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        billing_disposition_flow=billing,
    )
    result = handler.handle(
        envelope(
            request_id="req-billing-1",
            interaction={
                "kind": "hardware.billing.disposition",
                "case_key": "ticket:123:product:456",
                "disposition": "charge_needed",
                "channel_response_id": "teams-message-1",
            },
        )
    )
    assert result["status"] == "completed"
    assert result["case_key"] == "ticket:123:product:456"
    assert normal.requests == []
    assert len(billing.calls) == 1
    assert billing.calls[0]["microsoft_object_id"] == "object-al"
    assert billing.calls[0]["disposition"] == "charge_needed"


def test_hardware_billing_disposition_rejects_unsupported_disposition():
    billing = BillingDispositionFlow()
    handler = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(),
        replay=Replay(),
        audit=Audit(),
        flow=Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        billing_disposition_flow=billing,
    )
    result = handler.handle(
        envelope(
            request_id="req-billing-invalid",
            interaction={
                "kind": "hardware.billing.disposition",
                "case_key": "case-1",
                "disposition": "just_bill_it",
                "channel_response_id": "teams-message-1",
            },
        )
    )
    assert result["status"] == "rejected"
    assert result["error_code"] == "invalid_conversation_contract"
    assert billing.calls == []


def test_hardware_billing_disposition_response_id_must_match_authenticated_message():
    billing = BillingDispositionFlow()
    handler = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(),
        replay=Replay(),
        audit=Audit(),
        flow=Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        billing_disposition_flow=billing,
    )
    result = handler.handle(
        envelope(
            request_id="req-billing-mismatch",
            interaction={
                "kind": "hardware.billing.disposition",
                "case_key": "case-1",
                "disposition": "not_billable",
                "channel_response_id": "different-message",
            },
        )
    )
    assert result["status"] == "rejected"
    assert result["error_code"] == "invalid_conversation_contract"
    assert billing.calls == []


def test_procurement_url_context_accepts_url_with_single_ticket():
    url, ticket = _procurement_url_context(
        "XYZ procurement test https://www.newegg.com/p/2VF-0046-00012 for ticket T20191013.0001"
    )
    assert url == "https://www.newegg.com/p/2VF-0046-00012"
    assert ticket == "T20191013.0001"


def test_procurement_url_context_preserves_standalone_url_behavior():
    url, ticket = _procurement_url_context("https://www.newegg.com/p/2VF-0046-00012")
    assert url == "https://www.newegg.com/p/2VF-0046-00012"
    assert ticket is None


def test_procurement_url_context_does_not_hijack_unrelated_link_message():
    url, ticket = _procurement_url_context(
        "Please review https://example.com/status when you have a chance"
    )
    assert url is None
    assert ticket is None


def test_teams_code_review_github_link_never_enters_procurement():
    message = (
        "@Jason review existing PR #1549 "
        "(https://github.com/al-teamaot-com/jason/pull/1549), "
        "exact SHA 9add202c. Confirm invoice/part/PO workflows, "
        "review approvals, and production boundary without any mutation."
    )
    assert _procurement_url_context(message) == (None, None)


def test_standalone_source_control_and_document_urls_do_not_purchase():
    for url in (
        "https://github.com/al-teamaot-com/jason/pull/1549",
        "https://gist.github.com/employee/abc",
        "https://gitlab.com/company/project/merge_requests/7",
        "https://bitbucket.org/company/project/pull-requests/22",
        "https://dev.azure.com/company/project/_git/example/pullrequest/22",
        "https://learn.microsoft.com/en-us/microsoftteams/platform/",
    ):
        assert _procurement_url_context(url) == (None, None)
        assert _procurement_url_context(
            "Review this invoice/part design: " + url
        ) == (None, None)


def test_embedded_procurement_substrings_do_not_hijack_unrelated_link():
    text = "Please check department status https://example.com/status"
    assert _procurement_url_context(text) == (None, None)


def test_explicit_procurement_context_still_routes_vendor_product_links():
    url = "https://supplier.example/products/part-42"
    for message, ticket in (
        ("Procurement request: " + url, None),
        ("Please quote this part " + url, None),
        (url + " and create a quote for a customer", None),
        ("Order " + url + " for ticket T20261017.0123", "T20261017.0123"),
    ):
        assert _procurement_url_context(message) == (url, ticket)
    assert _procurement_url_context(url) == (url, None)


def test_unrelated_vendor_link_in_general_message_stays_conversation():
    assert _procurement_url_context(
        "Please review this policy: https://example.com/status"
    ) == (None, None)



def test_actual_signed_ingress_routes_github_pr_to_conversation_not_procurement():
    class Procurement:
        def __init__(self):
            self.urls = []

        def handle_url(self, **kwargs):
            self.urls.append(kwargs)
            raise AssertionError("a GitHub PR is not a vendor product")

    flow = Flow()
    procurement = Procurement()
    handler = ingress(flow=flow, procurement_flow=procurement)
    result = handler.handle(envelope(
        text=("Review PR #1549 https://github.com/al-teamaot-com/jason/pull/1549 "
              "and check our invoice, part, quote and PO flows."),
    ))
    assert result["status"] == "completed"
    assert procurement.urls == []
    assert len(flow.requests) == 1
    assert "PR #1549" in flow.requests[0].text


def test_actual_signed_ingress_keeps_explicit_vendor_procurement_routing():
    class Procurement:
        def __init__(self):
            self.urls = []

        def handle_url(self, **kwargs):
            self.urls.append(kwargs)
            return {"status": "completed", "route": "procurement"}

    flow = Flow()
    procurement = Procurement()
    handler = ingress(flow=flow, procurement_flow=procurement)
    result = handler.handle(envelope(
        text="Procurement request https://www.newegg.com/p/2VF-0046-00012",
    ))
    assert result["status"] == "completed"
    assert result["route"] == "procurement"
    assert len(procurement.urls) == 1
    assert procurement.urls[0]["url"] == "https://www.newegg.com/p/2VF-0046-00012"
    assert flow.requests == []


def test_nonexecuting_owner_uat_receives_existing_signed_gateway_evidence():
    """Only explicit owner-UAT callback receives signed evidence, not general flow."""
    approval = ApprovalFlow()
    normal = Flow()
    original = envelope(
        request_id="req-owner-uat-signed",
        interaction={
            "kind": "approval.submit",
            "approval_id": "owneruatapproval-exact-1",
            "decision": "deny",
            "channel_response_id": "teams-message-1",
            "selections": {},
        },
    )
    flow = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(), replay=Replay(), audit=Audit(),
        flow=normal, allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    )
    result = flow.handle(original)
    assert result["status"] == "completed"
    assert not normal.requests
    assert len(approval.calls) == 1
    assert approval.calls[0]["signed_envelope"] == original
    assert approval.calls[0]["approval_id"] == "owneruatapproval-exact-1"
    assert approval.calls[0]["decision"] == "deny"


def test_ordinary_workflow_does_not_receive_signed_envelope_by_default():
    approval = ApprovalFlow()
    flow = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(), replay=Replay(), audit=Audit(),
        flow=Flow(), allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
        approval_flow=approval,
    )
    result = flow.handle(envelope(
        request_id="req-unprivileged-test",
        interaction={
            "kind": "approval.submit",
            "approval_id": "supportapproval-test-1",
            "decision": "deny",
            "channel_response_id": "teams-message-1",
        },
    ))
    assert result["status"] == "completed"
    assert "signed_envelope" not in approval.calls[0]


def test_registered_approval_route_may_require_authenticated_original_envelope():
    class SignedRoute(ApprovalFlow):
        def requires_signed_envelope(self, approval_id):
            return approval_id.startswith("vendorapproval-")

    approval = SignedRoute()
    flow = GovernedOpenClawTeamsConversationIngress(
        authenticator=Authenticator(), replay=Replay(), audit=Audit(), flow=Flow(),
        allowed_machine_identities=frozenset({"machine:openclaw-jason"}), approval_flow=approval,
    )
    original = envelope(interaction={
        "kind": "approval.submit", "approval_id": "vendorapproval-test-1",
        "decision": "approve", "channel_response_id": "teams-message-1",
    })
    assert flow.handle(original)["status"] == "completed"
    assert approval.calls[0]["signed_envelope"] == original


def test_signed_teams_document_stops_before_processing_for_duplicate_or_uncertain_search():
    from types import SimpleNamespace
    class Procurement:
        def __init__(self): self.calls = []
        def handle_vendor_document_text(self, **kwargs):
            self.calls.append(kwargs)
            return {"status": "completed", "document_status": "processed"}

    document = {"name": "synthetic.pdf", "content_type": "application/pdf",
                "size": 8, "sha256": "a" * 64, "extracted_text": "synthetic invoice",
                "source_id": "test-file"}
    for status, expected, calls in (("duplicate", "completed", 0),
                                    ("incomplete", "blocked", 0),
                                    ("not_found", "completed", 1)):
        procurement = Procurement()
        gate = SimpleNamespace(check=lambda **kw: SimpleNamespace(status=status))
        flow = GovernedOpenClawTeamsConversationIngress(
            authenticator=Authenticator(), replay=Replay(), audit=Audit(), flow=Flow(),
            allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
            procurement_flow=procurement, document_duplicate_gate=gate,
            document_duplicate_check_required=True,
        )
        result = flow.handle(envelope(documents=[document]))
        assert result["status"] == expected
        assert len(procurement.calls) == calls
        if status == "duplicate":
            assert result["document_status"] == "duplicate"


def test_generic_or_scanned_teams_attachment_is_checked_before_any_processing():
    from types import SimpleNamespace
    for content_type, extracted_text in (("application/octet-stream", ""), ("application/pdf", "")):
        document = {"name": "synthetic.file", "content_type": content_type,
                    "size": 8, "sha256": "a" * 64, "extracted_text": extracted_text,
                    "source_id": "test-file"}
        for status in ("duplicate", "not_found", "incomplete"):
            gate = SimpleNamespace(check=lambda **kw: SimpleNamespace(status=status))
            flow = GovernedOpenClawTeamsConversationIngress(
                authenticator=Authenticator(), replay=Replay(), audit=Audit(), flow=Flow(),
                allowed_machine_identities=frozenset({"machine:openclaw-jason"}),
                document_duplicate_gate=gate, document_duplicate_check_required=True)
            result = flow.handle(envelope(documents=[document]))
            if status == "duplicate":
                assert result["document_status"] == "duplicate"
            elif status == "incomplete":
                assert result["status"] == "blocked"
            elif content_type == "application/octet-stream":
                assert result["document_status"] == "not_found"
            else:
                assert result["error_code"] == "document_text_unavailable"
