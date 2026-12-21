from __future__ import annotations

from decimal import Decimal

import pytest

from connectors.autotask.impersonating_connector import (
    AUTOTASK_AUTH_MODE_IMPERSONATED,
    AUTOTASK_AUTH_MODE_JASON_MANAGED,
    AUTOTASK_REQUESTER_AUTH_MODE_ENV,
)
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from kernel.resolution import CapabilityResolutionResult, CapabilityResolutionStatus, ResolutionOutcome
from orchestrator.autotask_information_authorizer import AutotaskImpersonationInformationAuthorizer
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.information_authorization import (
    InformationAction,
    InformationAuthorizationDecision,
    InformationAuthorizationEnvelope,
    InformationHandlingClass,
    InformationRemediation,
)
from orchestrator.provider_read_capability_catalog import (
    SERVICE_COMPANY_READ,
    SERVICE_CONFIGURATION_SEARCH,
    SERVICE_CONTACT_READ,
    SERVICE_CONTACT_SEARCH,
    SERVICE_NOTIFICATION_HISTORY_SEARCH,
    SERVICE_ENTITY_FIELDS_DESCRIBE,
    SERVICE_RESOURCE_READ,
    SERVICE_TICKET_NOTES_SEARCH,
    SERVICE_TICKET_READ,
    SERVICE_TICKET_SEARCH,
)
from orchestrator.service import InvocationResult


class _Delegate:
    def __init__(self, output):
        self.output = output

    def invoke(self, *, request, resolution):
        return InvocationResult(
            output=self.output,
            information_authorization=InformationAuthorizationEnvelope(
                handling_class=InformationHandlingClass.EXECUTION_ONLY,
                decisions={
                    InformationAction.FETCH: InformationAuthorizationDecision(
                        action=InformationAction.FETCH,
                        allowed=True,
                        reason_code="SERVICE_IDENTITY_FETCH_ALLOWED",
                        handling_class=InformationHandlingClass.EXECUTION_ONLY,
                        authorization_basis=("service_only",),
                    ),
                    **{
                        action: InformationAuthorizationDecision(
                            action=action,
                            allowed=False,
                            reason_code="SOURCE_REQUESTER_AUTHORIZATION_UNVERIFIED",
                            handling_class=InformationHandlingClass.EXECUTION_ONLY,
                            remediation=InformationRemediation.REQUEST_ACCESS,
                            authorization_basis=("service_only",),
                        )
                        for action in (
                            InformationAction.USE,
                            InformationAction.PROCESS,
                            InformationAction.RELEASE,
                        )
                    },
                },
                source_provider="autotask",
                source_resource_type=resolution.capability_name,
            ),
        )


class _Binding:
    email_address = "al@example.com"


class _Bindings:
    def __init__(self, value=_Binding()):
        self.value = value

    def find_active_by_jason_identity(self, *, jason_identity_id: str):
        return self.value if jason_identity_id == "person-al" else None


@pytest.fixture(autouse=True)
def _jason_managed_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )


def _request(
    capability: str,
    *,
    authority_allowed: bool = True,
    authority_context_id: str | None = "ctx-autotask-info",
    permission_mode: str = "observe",
    requester_kind: str = "human",
    principal_id: str = "person-al",
    policy_ids: tuple[str, ...] = (),
) -> OrchestrationRequest:
    return OrchestrationRequest(
        execution_id="exec-autotask-info",
        correlation_id="corr-autotask-info",
        principal_id=principal_id,
        organization_id="aot",
        client_id=None,
        capability_name=capability,
        capability_version="1.0",
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=authority_allowed,
        approval_present=False,
        risk="low",
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
        ),
        budget=ExecutionBudget(
            maximum_estimated_cost=Decimal("0"),
            maximum_attempts=1,
        ),
        requester_kind=requester_kind,
        permission_mode=permission_mode,
        authority_context_id=authority_context_id,
        policy_ids=policy_ids,
    )


def _resolution(capability: str, provider: str = "autotask") -> CapabilityResolutionResult:
    return CapabilityResolutionResult(
        execution_id="exec-autotask-info",
        correlation_id="corr-autotask-info",
        capability_name=capability,
        capability_version="1.0",
        outcome=ResolutionOutcome.RESOLVED,
        capability_status=CapabilityResolutionStatus.RESOLVED_EXACT,
        reason_codes=("resolved",),
        eligible_provider_ids=(provider,),
        selected_provider_id=provider,
    )


def test_jason_managed_autotask_read_is_releasable_after_trusted_authority_context() -> None:
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 2}}}),
        bindings=_Bindings(),
    ).invoke(
        request=_request(SERVICE_COMPANY_READ),
        resolution=_resolution(SERVICE_COMPANY_READ),
    )

    envelope = invocation.information_authorization
    assert envelope is not None
    assert envelope.handling_class is InformationHandlingClass.RELEASABLE
    assert all(envelope.require_allowed(action).allowed for action in InformationAction)
    release = envelope.require_allowed(InformationAction.RELEASE)
    assert "jason_managed" in release.authorization_basis
    assert "jkd001_authority_context" in release.authorization_basis
    assert "central_orchestrator_governed_read" in release.authorization_basis
    assert "provider_enforced_resource_security" not in release.authorization_basis


def test_jason_managed_mode_uses_registered_autotask_catalog_not_resource_allowlist() -> None:
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(),
    ).invoke(
        request=_request(SERVICE_CONTACT_READ),
        resolution=_resolution(SERVICE_CONTACT_READ),
    )

    release = invocation.information_authorization.require_allowed(InformationAction.RELEASE)
    assert release.allowed is True
    assert "jason_managed" in release.authorization_basis


def test_missing_trusted_binding_preserves_service_only_denial() -> None:
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=_request(SERVICE_TICKET_SEARCH),
        resolution=_resolution(SERVICE_TICKET_SEARCH),
    )

    release = invocation.information_authorization.require_allowed(InformationAction.RELEASE)
    assert release.allowed is False
    assert release.remediation is InformationRemediation.REQUEST_ACCESS


@pytest.mark.parametrize(
    "orchestration_request",
    [
        _request(SERVICE_TICKET_SEARCH, authority_allowed=False),
        _request(SERVICE_TICKET_SEARCH, authority_context_id=None),
        _request(SERVICE_TICKET_SEARCH, permission_mode="execute"),
        _request(SERVICE_TICKET_SEARCH, requester_kind="service"),
    ],
)
def test_jason_managed_mode_fails_closed_without_positive_requester_authority(
    orchestration_request: OrchestrationRequest,
) -> None:
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(),
    ).invoke(
        request=orchestration_request,
        resolution=_resolution(SERVICE_TICKET_SEARCH),
    )

    assert invocation.information_authorization.require_allowed(InformationAction.RELEASE).allowed is False


def test_sensitive_jason_managed_output_is_derived_only() -> None:
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate(
            {
                "provider": "autotask",
                "data": {"items": [{"title": "Credential", "password": "example-secret"}]},
            }
        ),
        bindings=_Bindings(),
    ).invoke(
        request=_request(SERVICE_TICKET_SEARCH),
        resolution=_resolution(SERVICE_TICKET_SEARCH),
    )

    assert invocation.information_authorization.handling_class is InformationHandlingClass.DERIVED_OUTPUT_ONLY


def test_explicit_impersonated_mode_preserves_provider_enforced_release_basis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_IMPERSONATED,
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 2}}}),
        bindings=_Bindings(),
    ).invoke(
        request=_request(SERVICE_COMPANY_READ),
        resolution=_resolution(SERVICE_COMPANY_READ),
    )

    release = invocation.information_authorization.require_allowed(InformationAction.RELEASE)
    assert release.allowed is True
    assert "impersonated" in release.authorization_basis
    assert "provider_enforced_resource_security" in release.authorization_basis


def test_explicit_impersonated_mode_keeps_other_autotask_reads_service_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_IMPERSONATED,
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(),
    ).invoke(
        request=_request(SERVICE_CONTACT_READ),
        resolution=_resolution(SERVICE_CONTACT_READ),
    )

    assert invocation.information_authorization.require_allowed(InformationAction.RELEASE).allowed is False


@pytest.mark.parametrize(
    "capability",
    [
        SERVICE_TICKET_SEARCH,
        SERVICE_ENTITY_FIELDS_DESCRIBE,
        SERVICE_RESOURCE_READ,
    ],
)
def test_autonomy_shadow_service_read_has_narrow_internal_release_basis(capability) -> None:
    request = _request(
        capability,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-shadow-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(capability),
    )

    release = invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert release.allowed is True
    assert "internal_autonomy_shadow_workload" in release.authorization_basis
    assert "autonomous-shadow-read-v1" in release.authorization_basis
    assert "trusted_microsoft_identity_binding" not in release.authorization_basis


def test_autonomy_shadow_service_read_fails_without_exact_policy() -> None:
    request = _request(
        SERVICE_TICKET_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=(),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_SEARCH),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_shadow_service_read_cannot_expand_to_general_autotask_catalog() -> None:
    request = _request(
        SERVICE_CONTACT_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-shadow-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_CONTACT_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_shadow_policy_cannot_be_reused_by_another_service_principal() -> None:
    request = _request(
        SERVICE_TICKET_SEARCH,
        requester_kind="service",
        principal_id="some-other-service",
        policy_ids=("autonomous-shadow-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_SEARCH),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_targeted_ticket_read_has_separate_narrow_release_basis() -> None:
    request = _request(
        SERVICE_TICKET_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-targeted-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": [{"id": 140629}]}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_READ),
    )
    release = invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert release.allowed is True
    assert "internal_autonomy_targeted_read_workload" in release.authorization_basis
    assert "autonomous-targeted-read-v1" in release.authorization_basis
    assert "autonomous-shadow-read-v1" not in release.authorization_basis


def test_autonomy_targeted_policy_cannot_expand_to_contact_read() -> None:
    request = _request(
        SERVICE_CONTACT_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-targeted-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_CONTACT_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_targeted_policy_cannot_be_reused_by_another_service_principal() -> None:
    request = _request(
        SERVICE_TICKET_READ,
        requester_kind="service",
        principal_id="some-other-service",
        policy_ids=("autonomous-targeted-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_shadow_policy_still_cannot_release_ticket_read() -> None:
    request = _request(
        SERVICE_TICKET_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-shadow-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


@pytest.mark.parametrize(
    "capability",
    [
        SERVICE_TICKET_READ,
        SERVICE_COMPANY_READ,
        SERVICE_TICKET_NOTES_SEARCH,
    ],
)
def test_autonomy_acceptance_policy_allows_only_exact_acceptance_reads(capability) -> None:
    request = _request(
        capability,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-execution-acceptance-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(capability),
    )
    release = invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert release.allowed is True
    assert "internal_autonomy_acceptance_workload" in release.authorization_basis
    assert "autonomous-execution-acceptance-read-v1" in release.authorization_basis


def test_autonomy_acceptance_policy_cannot_expand_to_contact_read() -> None:
    request = _request(
        SERVICE_CONTACT_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-execution-acceptance-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_CONTACT_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_acceptance_policy_cannot_be_reused_by_another_service_principal() -> None:
    request = _request(
        SERVICE_TICKET_READ,
        requester_kind="service",
        principal_id="some-other-service",
        policy_ids=("autonomous-execution-acceptance-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )


def test_autonomy_worker_policy_allows_ticket_note_search() -> None:
    request = _request(
        SERVICE_TICKET_NOTES_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-worker-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_TICKET_NOTES_SEARCH),
    )
    release = invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert release.allowed is True
    assert "internal_autonomy_production_worker" in release.authorization_basis
    assert "autonomous-worker-read-v1" in release.authorization_basis


def test_autonomy_worker_policy_still_cannot_expand_to_contact_read() -> None:
    request = _request(
        SERVICE_CONTACT_READ,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-worker-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 3}}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_CONTACT_READ),
    )
    assert (
        invocation.information_authorization
        .require_allowed(InformationAction.RELEASE)
        .allowed
        is False
    )




def test_autonomy_worker_policy_allows_configuration_search() -> None:
    request = _request(
        SERVICE_CONFIGURATION_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-worker-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request,
        resolution=_resolution(SERVICE_CONFIGURATION_SEARCH),
    )
    release = invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert release.allowed is True
    assert "internal_autonomy_production_worker" in release.authorization_basis
    assert "autonomous-worker-read-v1" in release.authorization_basis


@pytest.mark.parametrize("capability", (
    SERVICE_TICKET_READ,
    SERVICE_CONTACT_READ,
    SERVICE_TICKET_NOTES_SEARCH,
    SERVICE_NOTIFICATION_HISTORY_SEARCH,
))
def test_client_question_read_policy_requires_exact_activation_and_service_identity(
    monkeypatch, capability,
):
    from orchestrator.autotask_information_authorizer import (
        _AUTONOMOUS_CLIENT_QUESTION_POLICY,
    )
    request = _request(
        capability,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=(_AUTONOMOUS_CLIENT_QUESTION_POLICY,),
    )
    delegate = _Delegate({"provider": "autotask", "data": {"items": []}})
    authorizer = AutotaskImpersonationInformationAuthorizer(
        delegate=delegate, bindings=_Bindings(None)
    )
    monkeypatch.delenv("JASON_CLIENT_INFORMATION_REQUEST_PROFILE", raising=False)
    no_profile = authorizer.invoke(
        request=request, resolution=_resolution(capability)
    )
    assert no_profile.information_authorization.require_allowed(
        InformationAction.RELEASE
    ).allowed is False

    monkeypatch.setenv("JASON_CLIENT_INFORMATION_REQUEST_PROFILE", "approved-round1-v1")
    authorized = authorizer.invoke(
        request=request, resolution=_resolution(capability)
    )
    decision = authorized.information_authorization.require_allowed(
        InformationAction.RELEASE
    )
    assert decision.allowed is True
    assert "internal_client_question_evidence" in decision.authorization_basis

    wrong_principal = _request(
        capability,
        requester_kind="service",
        principal_id="some-other-service",
        policy_ids=(_AUTONOMOUS_CLIENT_QUESTION_POLICY,),
    )
    denied = authorizer.invoke(
        request=wrong_principal, resolution=_resolution(capability)
    )
    assert denied.information_authorization.require_allowed(
        InformationAction.RELEASE
    ).allowed is False


def test_client_question_read_policy_does_not_authorize_unrelated_ticket_search(
    monkeypatch,
):
    monkeypatch.setenv("JASON_CLIENT_INFORMATION_REQUEST_PROFILE", "approved-round1-v1")
    request = _request(
        SERVICE_TICKET_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-client-question-read-v1",),
    )
    invocation = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(request=request, resolution=_resolution(SERVICE_TICKET_SEARCH))
    assert invocation.information_authorization.require_allowed(
        InformationAction.RELEASE
    ).allowed is False



@pytest.mark.parametrize("profile,policy,principal,allow", (
    ("", "autonomous-ticket-contact-context-read-v1", "jason-autonomy-worker", False),
    ("approved-v1", "autonomous-worker-read-v1", "jason-autonomy-worker", False),
    ("approved-v1", "autonomous-ticket-contact-context-read-v1", "other-service", False),
    ("approved-v1", "autonomous-ticket-contact-context-read-v1", "jason-autonomy-worker", True),
))
def test_ticket_contact_context_requires_explicit_profile_policy_and_principal(
        monkeypatch, profile, policy, principal, allow):
    monkeypatch.setenv("JASON_TICKET_CONTACT_CONTEXT_PROFILE", profile)
    request = _request(
        SERVICE_CONTACT_READ, requester_kind="service",
        principal_id=principal, policy_ids=(policy,),
    )
    result = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"item": {"id": 42}}}),
        bindings=_Bindings(None),
    ).invoke(request=request, resolution=_resolution(SERVICE_CONTACT_READ))
    release = result.information_authorization.require_allowed(InformationAction.RELEASE)
    assert release.allowed is allow
    if allow:
        assert "internal_autonomy_ticket_contact_context" in release.authorization_basis


def test_ticket_contact_profile_does_not_authorize_contact_enumeration(monkeypatch):
    monkeypatch.setenv("JASON_TICKET_CONTACT_CONTEXT_PROFILE", "approved-v1")
    request = _request(
        SERVICE_CONTACT_SEARCH, requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-ticket-contact-context-read-v1",),
    )
    result = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(request=request, resolution=_resolution(SERVICE_CONTACT_SEARCH))
    assert result.information_authorization.require_allowed(InformationAction.RELEASE).allowed is False


def test_vulscan_notification_read_is_ticket_scoped_and_owner_policy_only() -> None:
    from dataclasses import replace

    base = _request(
        SERVICE_NOTIFICATION_HISTORY_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-vulscan-notification-read-v1",),
    )
    args = {"company_id": 597, "ticket_id": 143479, "page_size": 100}
    request = replace(base, arguments=args)
    output = {"provider": "autotask", "data": {"items": [
        {"id": 11, "ticketID": 143479, "recipientEmailAddress": "authorized@example.com"},
    ]}}
    authorizer = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate(output), bindings=_Bindings(None),
    )
    decision = authorizer.invoke(
        request=request, resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
    ).information_authorization.require_allowed(InformationAction.RELEASE)
    assert decision.allowed is True
    assert "autonomous-vulscan-notification-read-v1" in decision.authorization_basis

    for restricted_request in (
        replace(request, policy_ids=("autonomous-worker-read-v1",)),
        replace(request, principal_id="other-service"),
        replace(request, requester_kind="human"),
        replace(request, authority_allowed=False),
        replace(request, authority_context_id=None),
        replace(request, permission_mode="execute"),
        replace(request, arguments={**args, "company_id": 208}),
        replace(request, arguments={**args, "ticket_id": 0}),
        replace(request, arguments={**args, "page_size": 101}),
        replace(request, arguments={**args, "page_size": True}),
        replace(request, arguments={"company_id": 597, "page_size": 100}),
        replace(request, arguments={**args, "template_name": "any"}),
    ):
        denial = authorizer.invoke(
            request=restricted_request,
            resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
        ).information_authorization.require_allowed(InformationAction.RELEASE)
        assert denial.allowed is False

    unrelated = replace(request, capability_name=SERVICE_TICKET_SEARCH)
    denied_other_capability = authorizer.invoke(
        request=unrelated, resolution=_resolution(SERVICE_TICKET_SEARCH),
    ).information_authorization.require_allowed(InformationAction.RELEASE)
    assert denied_other_capability.allowed is False


def test_vulscan_notification_policy_rejects_cross_ticket_provider_evidence() -> None:
    from dataclasses import replace

    request = replace(
        _request(
            SERVICE_NOTIFICATION_HISTORY_SEARCH,
            requester_kind="service",
            principal_id="jason-autonomy-worker",
            policy_ids=("autonomous-vulscan-notification-read-v1",),
        ),
        arguments={"company_id": 597, "ticket_id": 143479, "page_size": 100},
    )
    for row in (
        {"ticketID": 143480},
        {"ticketID": 143479, "companyID": 208},
        {"id": 1},
    ):
        decision = AutotaskImpersonationInformationAuthorizer(
            delegate=_Delegate({"provider": "autotask", "data": {"items": [row]}}),
            bindings=_Bindings(None),
        ).invoke(
            request=request, resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
        ).information_authorization.require_allowed(InformationAction.RELEASE)
        assert decision.allowed is False

def test_vulscan_notification_empty_history_requires_exact_bounded_ticket_query() -> None:
    """Empty receipt evidence is not an authorization to enumerate a company."""
    from dataclasses import replace

    base = _request(
        SERVICE_NOTIFICATION_HISTORY_SEARCH,
        requester_kind="service",
        principal_id="jason-autonomy-worker",
        policy_ids=("autonomous-vulscan-notification-read-v1",),
    )
    args = {"company_id": 597, "ticket_id": 143479, "page_size": 100}
    request = replace(base, arguments=args)
    allowed = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
        bindings=_Bindings(None),
    ).invoke(
        request=request, resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
    ).information_authorization.require_allowed(InformationAction.RELEASE)
    assert allowed.allowed is True

    for bad_args in (
        {"company_id": 597, "page_size": 100},
        {"company_id": 597, "ticket_id": 143479},
        {"company_id": 597, "ticket_id": 143479, "page_size": 0},
        {"company_id": 597, "ticket_id": 143479, "page_size": 1000},
        {"company_id": 208, "ticket_id": 143479, "page_size": 100},
    ):
        decision = AutotaskImpersonationInformationAuthorizer(
            delegate=_Delegate({"provider": "autotask", "data": {"items": []}}),
            bindings=_Bindings(None),
        ).invoke(
            request=replace(request, arguments=bad_args),
            resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
        ).information_authorization.require_allowed(InformationAction.RELEASE)
        assert decision.allowed is False

    for malformed in (
        {"items": "not-an-array"},
        {"items": {}},
        {"items": [None]},
        {"items": [{}]},
    ):
        decision = AutotaskImpersonationInformationAuthorizer(
            delegate=_Delegate({"provider": "autotask", "data": malformed}),
            bindings=_Bindings(None),
        ).invoke(
            request=request, resolution=_resolution(SERVICE_NOTIFICATION_HISTORY_SEARCH),
        ).information_authorization.require_allowed(InformationAction.RELEASE)
        assert decision.allowed is False


def test_enrollment_releases_only_one_configured_active_company(monkeypatch):
    from dataclasses import replace
    from orchestrator.provider_read_capability_catalog import SERVICE_COMPANY_SEARCH as cap

    monkeypatch.setenv(AUTOTASK_REQUESTER_AUTH_MODE_ENV, AUTOTASK_AUTH_MODE_JASON_MANAGED)
    request = replace(_request(cap, principal_id="jason-autonomy-worker", requester_kind="service",
                      policy_ids=("client-boundary-enrollment-proof-v1",)),
                      client_id="fixture", arguments={"name": "Fixture", "page_size": 2})
    row = {"id": 0, "companyName": "Fixture", "isActive": True}
    raw = {"provider": "autotask", "provider_capability": "autotask.company.search",
           "data": {"items": [dict(row, address1="private")], "pageDetails": {"count": 1}}}

    def invoke(req=request, output=raw):
        return AutotaskImpersonationInformationAuthorizer(
            delegate=_Delegate(output),
            enrollment_company=lambda client: (0, "Fixture") if client == "fixture" else None,
        ).invoke(request=req, resolution=_resolution(cap))

    result = invoke()
    assert result.information_authorization.require_allowed(InformationAction.RELEASE).allowed
    assert result.output == dict(raw, data={"items": [row]})
    for changes in ({"principal_id": "other"}, {"client_id": "foreign"}, {"organization_id": "other"},
                    {"policy_ids": ()}, {"permission_mode": "execute"}, {"authority_allowed": False},
                    {"authority_context_id": None}, {"requester_kind": "human"},
                    {"arguments": {"name": "Other", "page_size": 2}},
                    {"arguments": dict(request.arguments, extra=True)}):
        denied = invoke(replace(request, **changes))
        assert not denied.information_authorization.require_allowed(InformationAction.RELEASE).allowed
    for changes in ({"items": [dict(row, id=False)]}, {"items": [dict(row, id=1)]},
                    {"items": [dict(row, companyName="Other")]}, {"items": [dict(row, isActive=False)]},
                    {"items": [row, row]}, {"items": []}, {"pageDetails": {"count": 1, "nextPageUrl": "more"}},
                    {"pageDetails": None}):
        denied = invoke(output=dict(raw, data=dict(raw["data"], **changes)))
        assert not denied.information_authorization.require_allowed(InformationAction.RELEASE).allowed
    for changes in ({"provider": "other"}, {"provider_capability": "autotask.company.read"}):
        denied = invoke(output=dict(raw, **changes))
        assert not denied.information_authorization.require_allowed(InformationAction.RELEASE).allowed
    unconfigured = AutotaskImpersonationInformationAuthorizer(delegate=_Delegate(raw))
    denied = unconfigured.invoke(request=request, resolution=_resolution(cap))
    assert not denied.information_authorization.require_allowed(InformationAction.RELEASE).allowed
