from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Callable, Mapping, Protocol

from connectors.autotask.impersonating_connector import (
    AUTOTASK_AUTH_MODE_IMPERSONATED,
    AUTOTASK_AUTH_MODE_JASON_MANAGED,
    autotask_requester_authorization_mode,
)
from connectors.core.contracts import RequesterAuthorizationUnproven
from kernel.resolution import CapabilityResolutionResult

from .contracts import OrchestrationMode, OrchestrationRequest
from .information_authorization import (
    InformationAction,
    InformationAuthorizationDecision,
    InformationAuthorizationEnvelope,
    InformationHandlingClass,
)
from .information_sensitivity import assess_sensitive_evidence
from .provider_health_canary_policy import (
    is_provider_health_canary_request,
    provider_health_canary_output_is_empty,
)
from .provider_read_capability_catalog import (
    AUTOTASK_CAPABILITIES,
    AUTOTASK_PROVIDER,
    SERVICE_COMPANY_READ,
    SERVICE_COMPANY_SEARCH,
    SERVICE_CONTACT_READ,
    SERVICE_NOTIFICATION_HISTORY_SEARCH,
    SERVICE_CONFIGURATION_READ,
    SERVICE_CONFIGURATION_SEARCH,
    SERVICE_ENTITY_SEARCH,
    SERVICE_ENTITY_READ,
    SERVICE_ENTITY_FIELDS_DESCRIBE,
    SERVICE_RESOURCE_READ,
    SERVICE_RESOURCE_SEARCH,
    SERVICE_TICKET_COUNT,
    SERVICE_TICKET_NOTES_SEARCH,
    SERVICE_TICKET_TIME_ENTRY_SEARCH,
    SERVICE_TICKET_READ,
    SERVICE_TICKET_SEARCH,
)
from .service import CapabilityInvoker, InvocationResult


class TrustedPrincipalBindingResolver(Protocol):
    def find_active_by_jason_identity(self, *, jason_identity_id: str): ...



_AUTONOMOUS_SHADOW_READS = frozenset(
    {
        SERVICE_TICKET_SEARCH,
        SERVICE_ENTITY_FIELDS_DESCRIBE,
        SERVICE_RESOURCE_SEARCH,
        SERVICE_RESOURCE_READ,
    }
)
_AUTONOMOUS_SHADOW_PRINCIPAL = "jason-autonomy-worker"
_AUTONOMOUS_SHADOW_POLICY = "autonomous-shadow-read-v1"
_AUTONOMOUS_TARGETED_READS = frozenset({SERVICE_TICKET_READ})
_AUTONOMOUS_TARGETED_POLICY = "autonomous-targeted-read-v1"
_AUTONOMOUS_ACCEPTANCE_READS = frozenset(
    {
        SERVICE_TICKET_READ,
        SERVICE_COMPANY_READ,
        SERVICE_TICKET_NOTES_SEARCH,
    }
)
_AUTONOMOUS_ACCEPTANCE_POLICY = "autonomous-execution-acceptance-read-v1"
_AUTONOMOUS_WORKER_READS = frozenset(
    {
        SERVICE_TICKET_SEARCH,
        SERVICE_ENTITY_FIELDS_DESCRIBE,
        SERVICE_RESOURCE_SEARCH,
        SERVICE_RESOURCE_READ,
        SERVICE_TICKET_NOTES_SEARCH,
        SERVICE_CONFIGURATION_READ,
        SERVICE_CONFIGURATION_SEARCH,
    }
)
_AUTONOMOUS_WORKER_POLICY = "autonomous-worker-read-v1"
# Contact details are a distinct, opt-in evidence surface. Never widen the
# general worker policy by implication or use the client-question profile.
_AUTONOMOUS_TICKET_CONTACT_READS = frozenset({SERVICE_CONTACT_READ})
_AUTONOMOUS_TICKET_CONTACT_POLICY = "autonomous-ticket-contact-context-read-v1"
_AUTONOMOUS_TICKET_CONTACT_PROFILE_ENV = "JASON_TICKET_CONTACT_CONTEXT_PROFILE"
# Separate read-only evidence boundary for the client-question lifecycle.
# Do NOT expand the general autonomous-worker allowlist. This profile is
# disabled by default and cannot be reused by other service principals.
_AUTONOMOUS_CLIENT_QUESTION_READS = frozenset({
    SERVICE_TICKET_READ,
    SERVICE_CONTACT_READ,
    SERVICE_TICKET_NOTES_SEARCH,
    SERVICE_NOTIFICATION_HISTORY_SEARCH,
})
_AUTONOMOUS_CLIENT_QUESTION_POLICY = "autonomous-client-question-read-v1"
_AUTONOMOUS_CLIENT_QUESTION_PROFILE_ENV = "JASON_CLIENT_INFORMATION_REQUEST_PROFILE"
# A distinct, purpose-bound read for the existing Owner-promoted Gromelski
# VulScan client-disposition workflow. Never add notification history to the
# general autonomous-worker or client-question read allowlists.
_AUTONOMOUS_VULSCAN_NOTIFICATION_POLICY = "autonomous-vulscan-notification-read-v1"
_AUTONOMOUS_VULSCAN_NOTIFICATION_COMPANY_ID = 597  # Existing client policy.


# Retained only for the provider-native impersonation compatibility path. The
# temporary Jason-managed path derives its eligible reads from the registered
# Autotask provider catalog rather than from another per-resource allowlist.
_IMPERSONATED_CANONICAL_READS = frozenset(
    {
        SERVICE_COMPANY_READ,
        SERVICE_COMPANY_SEARCH,
        SERVICE_TICKET_READ,
        SERVICE_TICKET_SEARCH,
        SERVICE_TICKET_COUNT,
        SERVICE_TICKET_TIME_ENTRY_SEARCH,
    }
)


def _authorized_autotask_envelope(
    *,
    capability_name: str,
    sensitive: bool,
    basis: tuple[str, ...],
) -> InformationAuthorizationEnvelope:
    handling = (
        InformationHandlingClass.DERIVED_OUTPUT_ONLY
        if sensitive
        else InformationHandlingClass.RELEASABLE
    )
    return InformationAuthorizationEnvelope(
        handling_class=handling,
        decisions={
            action: InformationAuthorizationDecision(
                action=action,
                allowed=True,
                reason_code=f"INFORMATION_{action.value.upper()}_ALLOWED",
                handling_class=handling,
                policy_ids=("provider-information-authorization-v1",),
                authorization_basis=basis,
            )
            for action in InformationAction
        },
        source_provider=AUTOTASK_PROVIDER,
        source_resource_type=capability_name,
    )


def _active_trusted_binding(
    *,
    request: OrchestrationRequest,
    bindings: TrustedPrincipalBindingResolver | None,
):
    if bindings is None:
        return None
    return bindings.find_active_by_jason_identity(
        jason_identity_id=request.principal_id
    )


def _jason_managed_requester_authorization_proven(
    *,
    request: OrchestrationRequest,
    bindings: TrustedPrincipalBindingResolver | None,
) -> bool:
    """Require the same positive identity/authority facts used before execution.

    This authorizer is called only after Central Orchestrator has validated the
    authority context and resolved an eligible provider. These checks deliberately
    duplicate the minimum release-critical facts so a service-account fetch never
    becomes requester release authority by implication.
    """

    return bool(
        request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "human"
        and request.orchestration_mode is OrchestrationMode.EXECUTE
        and _active_trusted_binding(request=request, bindings=bindings) is not None
    )



def _autonomous_targeted_requester_authorization_proven(
    *,
    request: OrchestrationRequest,
    capability_name: str,
) -> bool:
    """Authorize only the exact internal targeted-read workload surface."""

    return bool(
        capability_name in _AUTONOMOUS_TARGETED_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_TARGETED_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _autonomous_acceptance_requester_authorization_proven(
    *,
    request: OrchestrationRequest,
    capability_name: str,
) -> bool:
    """Authorize only the exact internal first autonomous-write acceptance reads."""

    return bool(
        capability_name in _AUTONOMOUS_ACCEPTANCE_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_ACCEPTANCE_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _autonomous_worker_requester_authorization_proven(
    *,
    request: OrchestrationRequest,
    capability_name: str,
) -> bool:
    """Authorize only the exact production autonomy worker Autotask reads."""

    return bool(
        capability_name in _AUTONOMOUS_WORKER_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_WORKER_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _autonomous_vulscan_notification_read_authorized(
    *, request: OrchestrationRequest, capability_name: str,
    output: Mapping[str, Any],
) -> bool:
    """Permit only ticket-scoped receipt evidence for the promoted client policy.

    The internal request must carry a dedicated policy, an exact positive ticket,
    Gromelski's existing approved company scope and a bounded page. A service
    account cannot use this policy to enumerate notification history by company,
    search other clients, or read through the general worker grant.
    """
    arguments = request.arguments
    if (
        capability_name != SERVICE_NOTIFICATION_HISTORY_SEARCH
        or not request.authority_allowed
        or not request.authority_context_id
        or request.organization_id != "aot"
        or request.permission_mode != "observe"
        or request.requester_kind != "service"
        or request.principal_id != _AUTONOMOUS_SHADOW_PRINCIPAL
        or _AUTONOMOUS_VULSCAN_NOTIFICATION_POLICY not in request.policy_ids
        or request.orchestration_mode is not OrchestrationMode.EXECUTE
        or request.client_id is not None
        or set(arguments) != {"company_id", "ticket_id", "page_size"}
        or type(arguments.get("company_id")) is not int
        or arguments["company_id"] != _AUTONOMOUS_VULSCAN_NOTIFICATION_COMPANY_ID
        or type(arguments.get("ticket_id")) is not int
        or arguments["ticket_id"] <= 0
        or type(arguments.get("page_size")) is not int
        or not 1 <= arguments["page_size"] <= 100
    ):
        return False
    payload = output.get("data")
    if not isinstance(payload, Mapping):
        return False
    items = payload.get("items")
    if not isinstance(items, list) or len(items) > arguments["page_size"]:
        return False
    for item in items:
        if not isinstance(item, Mapping):
            return False
        ticket_id = item.get("ticketID")
        if isinstance(ticket_id, bool):
            return False
        try:
            if int(ticket_id) != arguments["ticket_id"]:
                return False
        except (TypeError, ValueError):
            return False
        company_id = item.get("companyID")
        if company_id is not None:
            if isinstance(company_id, bool):
                return False
            try:
                if int(company_id) != arguments["company_id"]:
                    return False
            except (TypeError, ValueError):
                return False
    return True


def _autonomous_ticket_contact_read_authorized(
    *, request: OrchestrationRequest, capability_name: str,
) -> bool:
    return bool(
        os.getenv(_AUTONOMOUS_TICKET_CONTACT_PROFILE_ENV, "").strip() == "approved-v1"
        and capability_name in _AUTONOMOUS_TICKET_CONTACT_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_TICKET_CONTACT_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _autonomous_client_question_read_authorized(
    *, request: OrchestrationRequest, capability_name: str,
) -> bool:
    return bool(
        os.getenv(_AUTONOMOUS_CLIENT_QUESTION_PROFILE_ENV, "").strip()
        == "approved-round1-v1"
        and capability_name in _AUTONOMOUS_CLIENT_QUESTION_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_CLIENT_QUESTION_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _autonomous_shadow_requester_authorization_proven(
    *,
    request: OrchestrationRequest,
    capability_name: str,
) -> bool:
    """Authorize only the exact internal shadow workload read surface."""

    return bool(
        capability_name in _AUTONOMOUS_SHADOW_READS
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "service"
        and request.principal_id == _AUTONOMOUS_SHADOW_PRINCIPAL
        and _AUTONOMOUS_SHADOW_POLICY in request.policy_ids
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


@dataclass(frozen=True, slots=True)
class AutotaskImpersonationInformationAuthorizer:
    """Authorize Autotask information release using the configured requester mode.

    ``impersonated`` retains the provider-enforced compatibility path: only the
    canonical Company/Ticket operations whose connector requests carry Autotask's
    requester impersonation header may be upgraded from service-only release.

    ``jason_managed`` mode does not treat service-account fetch authority as requester
    authority. It upgrades only a capability from the registered
    Autotask read catalog after the authenticated human has an active trusted
    Microsoft/Jason binding, an allowed JKD-001 decision, an authority context that
    Central Orchestrator has validated, and observe-only execution. All other cases
    preserve the delegate's service-only fail-closed envelope.
    """

    delegate: CapabilityInvoker
    bindings: TrustedPrincipalBindingResolver | None = None
    enrollment_company: Callable[[str], tuple[int, str] | None] | None = None

    def invoke(
        self,
        *,
        request: OrchestrationRequest,
        resolution: CapabilityResolutionResult,
    ) -> InvocationResult:
        provider_id = (resolution.selected_provider_id or "").strip()
        mode = (
            autotask_requester_authorization_mode()
            if provider_id == AUTOTASK_PROVIDER
            else None
        )

        if (provider_id == AUTOTASK_PROVIDER
                and resolution.capability_name == SERVICE_TICKET_TIME_ENTRY_SEARCH
                and (mode != AUTOTASK_AUTH_MODE_IMPERSONATED
                     or os.getenv("JASON_AUTOTASK_TIME_ENTRY_NATIVE_READ_PROVEN", "") != "verified")):
            raise RequesterAuthorizationUnproven("AUTOTASK_TIME_ENTRY_REQUESTER_PERMISSION_NOT_PROVEN")

        invocation = self.delegate.invoke(request=request, resolution=resolution)

        if provider_id != AUTOTASK_PROVIDER:
            return invocation

        if mode == AUTOTASK_AUTH_MODE_JASON_MANAGED:
            if resolution.capability_name == SERVICE_TICKET_TIME_ENTRY_SEARCH:
                raise RequesterAuthorizationUnproven("AUTOTASK_TIME_ENTRY_REQUESTER_PERMISSION_NOT_PROVEN")
            if resolution.capability_name not in AUTOTASK_CAPABILITIES:
                return invocation
            if resolution.capability_name in {SERVICE_ENTITY_SEARCH, SERVICE_ENTITY_READ}:
                # Internal provider reads may correlate across AOT's customers,
                # but a customer-bound identity must NEVER receive the generic
                # cross-customer query result. Existing customer-scoped routes
                # continue to own client-specific disclosures.
                binding = _active_trusted_binding(request=request, bindings=self.bindings)
                if (
                    binding is None
                    or getattr(binding, "client_id", None) is not None
                    or request.client_id is not None
                    or request.organization_id != "aot"
                ):
                    return invocation
            if (resolution.capability_name == SERVICE_COMPANY_SEARCH
                    and request.policy_ids == ("client-boundary-enrollment-proof-v1",)):
                if (self.enrollment_company is None or not request.client_id
                        or request.capability_name != SERVICE_COMPANY_SEARCH
                        or request.organization_id != "aot" or request.requester_kind != "service"
                        or request.principal_id != _AUTONOMOUS_SHADOW_PRINCIPAL
                        or request.orchestration_mode is not OrchestrationMode.EXECUTE
                        or request.permission_mode != "observe" or not request.authority_allowed
                        or not request.authority_context_id):
                    return invocation
                scope = self.enrollment_company(request.client_id)
                if scope is None:
                    return invocation
                company_id, name = scope
                if (request.arguments != {"name": name, "page_size": 2}
                        or type(request.arguments["page_size"]) is not int):
                    return invocation
                output = invocation.output
                data = output.get("data") if isinstance(output, Mapping) else None
                rows = data.get("items") if isinstance(data, Mapping) else None
                page = data.get("pageDetails") if isinstance(data, Mapping) else None
                if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping)
                        or output.get("provider") != AUTOTASK_PROVIDER
                        or output.get("provider_capability") != "autotask.company.search"
                        or not isinstance(page, Mapping) or page.get("nextPageUrl")
                        or type(page.get("count")) is not int or page["count"] != 1
                        or type(rows[0].get("id")) is not int or rows[0]["id"] != company_id
                        or rows[0].get("companyName") != name or rows[0].get("isActive") is not True):
                    return invocation
                # No raw address, billing, metadata or attachment fields leave this proof.
                return InvocationResult(
                    output={"provider": AUTOTASK_PROVIDER, "provider_capability": "autotask.company.search",
                            "data": {"items": [{"id": company_id, "companyName": name, "isActive": True}]}},
                    attempts=invocation.attempts, telemetry=invocation.telemetry,
                    information_authorization=_authorized_autotask_envelope(
                        capability_name=SERVICE_COMPANY_SEARCH, sensitive=False,
                        basis=("jason_managed", "jkd001_authority_context",
                               "central_orchestrator_governed_read", "client-boundary-enrollment-proof-v1")),
                )
            if (
                is_provider_health_canary_request(
                    request=request,
                    capability_name=resolution.capability_name,
                )
                and provider_health_canary_output_is_empty(
                    output=invocation.output,
                )
            ):
                basis = (
                    "jason_managed",
                    "provider_health_canary_v1",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    "synthetic_empty_result_only",
                )
            elif _jason_managed_requester_authorization_proven(
                request=request,
                bindings=self.bindings,
            ):
                basis = (
                    "jason_managed",
                    "jkd001_authority_context",
                    "trusted_microsoft_identity_binding",
                    "central_orchestrator_governed_read",
                )
            elif _autonomous_worker_requester_authorization_proven(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_autonomy_production_worker",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_WORKER_POLICY,
                )
            elif _autonomous_vulscan_notification_read_authorized(
                request=request,
                capability_name=resolution.capability_name,
                output=invocation.output,
            ):
                basis = (
                    "jason_managed",
                    "internal_owner_promoted_vulscan_client_disposition",
                    "gromelski_ticket_scoped_notification_evidence",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_VULSCAN_NOTIFICATION_POLICY,
                )
            elif _autonomous_ticket_contact_read_authorized(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_autonomy_ticket_contact_context",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_TICKET_CONTACT_POLICY,
                )
            elif _autonomous_client_question_read_authorized(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_client_question_evidence",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_CLIENT_QUESTION_POLICY,
                )
            elif _autonomous_shadow_requester_authorization_proven(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_autonomy_shadow_workload",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_SHADOW_POLICY,
                )
            elif _autonomous_targeted_requester_authorization_proven(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_autonomy_targeted_read_workload",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_TARGETED_POLICY,
                )
            elif _autonomous_acceptance_requester_authorization_proven(
                request=request,
                capability_name=resolution.capability_name,
            ):
                basis = (
                    "jason_managed",
                    "internal_autonomy_acceptance_workload",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    _AUTONOMOUS_ACCEPTANCE_POLICY,
                )
            else:
                return invocation
        elif mode == AUTOTASK_AUTH_MODE_IMPERSONATED:
            if (
                resolution.capability_name not in _IMPERSONATED_CANONICAL_READS
                or _active_trusted_binding(request=request, bindings=self.bindings)
                is None
            ):
                return invocation
            basis = (
                "impersonated",
                "autotask_impersonation_resource_id",
                "trusted_microsoft_identity_binding",
                "provider_enforced_resource_security",
            )
        else:  # pragma: no cover - validated by the shared mode resolver.
            return invocation

        sensitivity = assess_sensitive_evidence(invocation.output)
        authorization = _authorized_autotask_envelope(
            capability_name=resolution.capability_name,
            sensitive=sensitivity.sensitive,
            basis=basis,
        )
        return InvocationResult(
            output=invocation.output,
            artifact_references=invocation.artifact_references,
            attempts=invocation.attempts,
            telemetry=invocation.telemetry,
            information_authorization=authorization,
        )
