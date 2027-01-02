from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol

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
    MICROSOFT_GRAPH_CAPABILITIES,
    COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
    MICROSOFT_GRAPH_MAIL_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER,
)
from .service import CapabilityInvoker, InvocationResult


class TrustedPrincipalBindingResolver(Protocol):
    def find_active_by_jason_identity(self, *, jason_identity_id: str): ...


def _trusted_requester_proven(
    *,
    request: OrchestrationRequest,
    bindings: TrustedPrincipalBindingResolver | None,
) -> bool:
    if bindings is None:
        return False
    binding = bindings.find_active_by_jason_identity(
        jason_identity_id=request.principal_id
    )
    return bool(
        binding is not None
        and request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "human"
        and request.orchestration_mode is OrchestrationMode.EXECUTE
    )


def _trusted_scoped_service_mail_request(
    *, request: OrchestrationRequest, bindings: TrustedPrincipalBindingResolver | None,
    scopes: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Require independently authorized service + exact mailbox + binding.

    This does not grant mail authority or override existing human Graph scope.
    Service credentials alone never suffice to release data.
    """
    if (request.requester_kind != "service"
            or request.capability_name not in MICROSOFT_GRAPH_MAIL_CAPABILITIES
            or request.organization_id != "aot"
            or not request.authority_allowed
            or not request.authority_context_id
            or request.permission_mode != "observe"
            or request.orchestration_mode is not OrchestrationMode.EXECUTE
            or bindings is None):
        return False
    scope = scopes.get(request.principal_id)
    if not isinstance(scope, Mapping) or scope.get("enabled") is not True:
        return False
    if (scope.get("facts_only") is True
            and request.capability_name != COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ):
        return False
    requested_mailbox = request.arguments.get("mailbox")
    if not isinstance(requested_mailbox, str):
        return False
    mailbox = requested_mailbox.strip().casefold()
    matches = mailbox == scope.get("mailbox") or (
        isinstance(scope.get("mailboxes"), tuple) and mailbox in scope["mailboxes"])
    if request.capability_name == COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ:
        matches = matches and mailbox in scope.get("attachment_identification", {}).get("mailboxes", ())
    if not matches or request.client_id != scope.get("client_id"):
        return False
    binding = bindings.find_active_by_jason_identity(
        jason_identity_id=request.principal_id
    )
    return bool(
        binding is not None
        and getattr(binding, "status", "") == "active"
        and getattr(binding, "jason_identity_id", "") == request.principal_id
        and getattr(binding, "microsoft_tenant_id", "") == scope.get("microsoft_tenant_id")
        and getattr(binding, "microsoft_object_id", "") == scope.get("microsoft_object_id")
        and getattr(binding, "client_id", None) == scope.get("client_id")
    )


def _authorized_envelope(
    *,
    capability_name: str,
    sensitive: bool,
) -> InformationAuthorizationEnvelope:
    handling = (
        InformationHandlingClass.DERIVED_OUTPUT_ONLY
        if sensitive
        else InformationHandlingClass.RELEASABLE
    )
    authority_basis = (
        "microsoft_graph_mail_read"
        if capability_name in MICROSOFT_GRAPH_MAIL_CAPABILITIES
        else "microsoft_graph_directory_read"
    )
    basis = (
        "jkd001_authority_context",
        "trusted_microsoft_identity_binding",
        "validated_microsoft_tenant_boundary",
        "central_orchestrator_governed_read",
        authority_basis,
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
        source_provider=MICROSOFT_GRAPH_PROVIDER,
        source_resource_type=capability_name,
    )


def _canary_authorized_envelope(
    *,
    capability_name: str,
) -> InformationAuthorizationEnvelope:
    handling = InformationHandlingClass.RELEASABLE
    basis = (
        "provider_health_canary_v1",
        "jkd001_authority_context",
        "validated_microsoft_tenant_boundary",
        "central_orchestrator_governed_read",
        "synthetic_empty_result_only",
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
        source_provider=MICROSOFT_GRAPH_PROVIDER,
        source_resource_type=capability_name,
    )


@dataclass(frozen=True, slots=True)
class MicrosoftGraphInformationAuthorizer:
    """Release Microsoft Entra user evidence only to the governed requester.

    Provider application credentials establish fetch authority only. Release additionally
    requires the already-authenticated human to have a unique trusted Microsoft/Jason
    binding, an allowed JKD-001 authority context, and observe-only execution. The
    connector separately derives the target tenant from that binding and a validated
    Microsoft client boundary.
    """

    delegate: CapabilityInvoker
    bindings: TrustedPrincipalBindingResolver | None = None
    # Service principals have no user directory email; use the existing raw,
    # unique Microsoft/Jason binding store, never the human email enricher.
    service_bindings: TrustedPrincipalBindingResolver | None = None
    service_scopes: Callable[[], Mapping[str, Mapping[str, Any]]] | None = None

    def invoke(
        self,
        *,
        request: OrchestrationRequest,
        resolution: CapabilityResolutionResult,
    ) -> InvocationResult:
        facts_read = resolution.capability_name == COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ
        def trusted_service():
            return _trusted_scoped_service_mail_request(
                request=request, bindings=self.service_bindings,
                scopes=(self.service_scopes() if self.service_scopes else {}),
            )
        if facts_read and (request.capability_name != resolution.capability_name
                or resolution.selected_provider_id != MICROSOFT_GRAPH_PROVIDER or not trusted_service()):
            raise PermissionError("attachment document identity requires approved business intake")
        invocation = self.delegate.invoke(request=request, resolution=resolution)
        if facts_read and not trusted_service():
            raise PermissionError("attachment document identity intake scope changed")
        provider_id = (resolution.selected_provider_id or "").strip()
        if provider_id != MICROSOFT_GRAPH_PROVIDER:
            return invocation
        if resolution.capability_name not in MICROSOFT_GRAPH_CAPABILITIES:
            return invocation

        if (
            is_provider_health_canary_request(
                request=request,
                capability_name=resolution.capability_name,
            )
            and provider_health_canary_output_is_empty(
                output=invocation.output,
            )
        ):
            authorization = _canary_authorized_envelope(
                capability_name=resolution.capability_name,
            )
        elif (request.requester_kind == "service"
                and _trusted_scoped_service_mail_request(
                    request=request,
                    bindings=self.service_bindings,
                    scopes=(self.service_scopes() if self.service_scopes else {}),
                )):
            sensitivity = assess_sensitive_evidence(invocation.output)
            authorization = _authorized_envelope(
                capability_name=resolution.capability_name,
                sensitive=sensitivity.sensitive,
            )
        elif _trusted_requester_proven(
            request=request,
            bindings=self.bindings,
        ):
            sensitivity = assess_sensitive_evidence(invocation.output)
            authorization = _authorized_envelope(
                capability_name=resolution.capability_name,
                sensitive=sensitivity.sensitive,
            )
        else:
            return invocation

        return InvocationResult(
            output=invocation.output,
            artifact_references=invocation.artifact_references,
            attempts=invocation.attempts,
            telemetry=invocation.telemetry,
            information_authorization=authorization,
        )


@dataclass(frozen=True, slots=True)
class MicrosoftMailboxPurposeInformationAuthorizer:
    """Require the existing exact client authority before fetching or releasing data.

    This is a dormant source component. Runtime registration must supply the
    existing execution-context enforcer and an independent connector entitlement.
    """
    delegate: CapabilityInvoker
    bindings: TrustedPrincipalBindingResolver
    authority_context: Any

    def _authorized(self, request: OrchestrationRequest, resolution: CapabilityResolutionResult) -> bool:
        if (request.capability_name != "identity.mailbox.purpose.read"
                or resolution.capability_name != request.capability_name
                or resolution.selected_provider_id != "microsoft_graph_group_read"
                or request.organization_id != "aot"
                or request.requester_kind != "human"
                or request.orchestration_mode is not OrchestrationMode.EXECUTE
                or request.permission_mode != "observe"
                or not request.authority_allowed or not request.authority_context_id
                or not isinstance(request.client_id, str) or not request.client_id.strip()
                or self.bindings is None or self.authority_context is None):
            return False
        binding = self.bindings.find_active_by_jason_identity(jason_identity_id=request.principal_id)
        if (binding is None or getattr(binding, "status", None) != "active"
                or getattr(binding, "jason_identity_id", None) != request.principal_id
                or getattr(binding, "client_id", None) not in (None, request.client_id)):
            return False
        return self.authority_context.validate(request) is None

    def invoke(self, *, request: OrchestrationRequest,
               resolution: CapabilityResolutionResult) -> InvocationResult:
        if not self._authorized(request, resolution):
            raise PermissionError("M365_MAILBOX_PURPOSE_REQUESTER_DENIED")
        invocation = self.delegate.invoke(request=request, resolution=resolution)
        if not self._authorized(request, resolution):
            raise PermissionError("M365_MAILBOX_PURPOSE_REQUESTER_REVOKED")
        sensitivity = assess_sensitive_evidence(invocation.output)
        base = _authorized_envelope(capability_name=resolution.capability_name,
                                    sensitive=sensitivity.sensitive)
        authorization = InformationAuthorizationEnvelope(
            handling_class=base.handling_class, decisions=base.decisions,
            source_provider="microsoft_graph_group_read",
            source_resource_type=resolution.capability_name,
            source_scope=request.client_id,
        )
        return InvocationResult(
            output=invocation.output, artifact_references=invocation.artifact_references,
            attempts=invocation.attempts, telemetry=invocation.telemetry,
            information_authorization=authorization,
        )