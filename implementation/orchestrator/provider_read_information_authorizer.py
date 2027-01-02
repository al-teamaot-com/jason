from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Protocol

from kernel.resolution import CapabilityResolutionResult

from .contracts import OrchestrationMode, OrchestrationRequest
from .information_authorization import (
    InformationAction,
    InformationAuthorizationDecision,
    InformationAuthorizationEnvelope,
    InformationHandlingClass,
    InformationRemediation,
)
from .information_sensitivity import assess_sensitive_evidence
from .provider_health_canary_policy import (
    is_provider_health_canary_request,
    provider_health_canary_output_is_empty,
)
from .provider_read_capability_catalog import (
    DOCUMENTATION_DOCUMENT_READ,
    DOCUMENTATION_ATTACHMENT_SEARCH,
    DOCUMENTATION_ATTACHMENT_READ,
    DOCUMENTATION_ATTACHMENT_CONTENT_READ,
    DOCUMENTATION_DOCUMENT_SEARCH,
    DOCUMENTATION_FLEXIBLE_ASSET_READ,
    DOCUMENTATION_FLEXIBLE_ASSET_SEARCH,
    DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ,
    DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH,
    DOCUMENTATION_ORGANIZATION_READ,
    DOCUMENTATION_ORGANIZATION_SEARCH,
    IT_GLUE_CAPABILITIES,
    IT_GLUE_PROVIDER,
)
from .service import CapabilityInvoker, InvocationResult


class SourceAuthorizationMode(str, Enum):
    DELEGATED = "delegated"
    IMPERSONATED = "impersonated"
    ACL_MIRRORED = "acl_mirrored"
    JASON_MANAGED = "jason_managed"
    SERVICE_ONLY = "service_only"


class TrustedPrincipalBindingResolver(Protocol):
    def find_active_by_jason_identity(self, *, jason_identity_id: str): ...


_SENSITIVE_DOCUMENT_SEARCH_ATTRIBUTE_KEYS = frozenset(
    {
        "content",
        "rendered-content",
        "rendered_content",
        "sections",
    }
)
_DOCUMENT_AUTHORIZATION_RELATIONSHIPS = frozenset(
    {
        "authorized_users",
        "authorized-users",
        "user_resource_accesses",
        "user-resource-accesses",
        "group_resource_accesses",
        "group-resource-accesses",
    }
)
def _decision(
    action: InformationAction,
    *,
    allowed: bool,
    reason_code: str,
    handling_class: InformationHandlingClass,
    remediation: InformationRemediation = InformationRemediation.NONE,
    basis: tuple[str, ...] = (),
) -> InformationAuthorizationDecision:
    return InformationAuthorizationDecision(
        action=action,
        allowed=allowed,
        reason_code=reason_code,
        handling_class=handling_class,
        remediation=remediation,
        policy_ids=("provider-information-authorization-v1",),
        authorization_basis=basis,
    )


def _service_only_envelope(
    *,
    provider_id: str,
    resource_type: str,
    reason_code: str = "SOURCE_REQUESTER_AUTHORIZATION_UNVERIFIED",
) -> InformationAuthorizationEnvelope:
    handling = InformationHandlingClass.EXECUTION_ONLY
    return InformationAuthorizationEnvelope(
        handling_class=handling,
        decisions={
            InformationAction.FETCH: _decision(
                InformationAction.FETCH,
                allowed=True,
                reason_code="SERVICE_IDENTITY_FETCH_ALLOWED",
                handling_class=handling,
                basis=(SourceAuthorizationMode.SERVICE_ONLY.value,),
            ),
            InformationAction.USE: _decision(
                InformationAction.USE,
                allowed=False,
                reason_code=reason_code,
                handling_class=handling,
                remediation=InformationRemediation.REQUEST_ACCESS,
                basis=(SourceAuthorizationMode.SERVICE_ONLY.value,),
            ),
            InformationAction.PROCESS: _decision(
                InformationAction.PROCESS,
                allowed=False,
                reason_code=reason_code,
                handling_class=handling,
                remediation=InformationRemediation.REQUEST_ACCESS,
                basis=(SourceAuthorizationMode.SERVICE_ONLY.value,),
            ),
            InformationAction.RELEASE: _decision(
                InformationAction.RELEASE,
                allowed=False,
                reason_code=reason_code,
                handling_class=handling,
                remediation=InformationRemediation.REQUEST_ACCESS,
                basis=(SourceAuthorizationMode.SERVICE_ONLY.value,),
            ),
        },
        source_provider=provider_id,
        source_resource_type=resource_type,
    )


def _authorized_envelope(
    *,
    provider_id: str,
    resource_type: str,
    handling_class: InformationHandlingClass,
    basis: tuple[str, ...],
) -> InformationAuthorizationEnvelope:
    return InformationAuthorizationEnvelope(
        handling_class=handling_class,
        decisions={
            action: _decision(
                action,
                allowed=True,
                reason_code=f"INFORMATION_{action.value.upper()}_ALLOWED",
                handling_class=handling_class,
                basis=basis,
            )
            for action in InformationAction
        },
        source_provider=provider_id,
        source_resource_type=resource_type,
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
    """Require positive identity/authority facts before requester release.

    Jason-managed requester authorization is a governed provider-read mode, not a
    provider-access shortcut. Service-account fetch authority never becomes requester
    release authority by implication: authenticated human identity, an active trusted
    Microsoft/Jason binding, allowed JKD-001 authority, a validated authority context,
    observe-only permission, and Central Orchestrator EXECUTE mode are all required.
    """

    return bool(
        request.authority_allowed
        and request.authority_context_id
        and request.permission_mode == "observe"
        and request.requester_kind == "human"
        and request.orchestration_mode is OrchestrationMode.EXECUTE
        and _active_trusted_binding(request=request, bindings=bindings) is not None
    )


def _jason_managed_it_glue_envelope(
    *,
    capability_name: str,
    output: Mapping[str, Any],
) -> InformationAuthorizationEnvelope:
    sensitivity = assess_sensitive_evidence(output)
    handling = (
        InformationHandlingClass.DERIVED_OUTPUT_ONLY
        if sensitivity.sensitive
        else InformationHandlingClass.RELEASABLE
    )
    sensitivity_basis = tuple(
        sorted({f"sensitivity:{finding.kind.value}" for finding in sensitivity.findings})
    )
    return _authorized_envelope(
        provider_id=IT_GLUE_PROVIDER,
        resource_type=capability_name,
        handling_class=handling,
        basis=(
            SourceAuthorizationMode.JASON_MANAGED.value,
            "jkd001_authority_context",
            "trusted_microsoft_identity_binding",
            "central_orchestrator_governed_read",
        )
        + sensitivity_basis,
    )


def _relationship_data(resource: Mapping[str, Any], *names: str) -> list[Mapping[str, Any]] | None:
    relationships = resource.get("relationships")
    if not isinstance(relationships, Mapping):
        return None
    for name in names:
        relationship = relationships.get(name)
        if not isinstance(relationship, Mapping):
            continue
        data = relationship.get("data")
        if data is None:
            return []
        if isinstance(data, Mapping):
            return [data]
        if isinstance(data, list) and all(isinstance(item, Mapping) for item in data):
            return list(data)
    return None


def _trusted_principal_email(
    *,
    request: OrchestrationRequest,
    bindings: TrustedPrincipalBindingResolver | None,
) -> tuple[str, str] | None:
    """Return a normalized email and its trust basis for source ACL evaluation.

    Runtime source authorization prefers the durable Microsoft->Jason binding keyed
    by the already-authenticated Jason principal. Request attributes are only a
    compatibility seam for tests/non-runtime callers that do not provide a binding
    resolver. This prevents a caller-supplied email from overriding trusted identity.
    """

    if bindings is not None:
        binding = bindings.find_active_by_jason_identity(
            jason_identity_id=request.principal_id
        )
        if binding is None:
            return None
        email = str(getattr(binding, "email_address", "") or "").strip().casefold()
        if not email:
            return None
        return email, "trusted_microsoft_identity_binding"

    email = request.principal_attributes.get("email", "").strip().casefold()
    if not email:
        return None
    return email, "trusted_request_principal_attribute"


def _it_glue_document_acl_envelope(
    *,
    request: OrchestrationRequest,
    payload: Mapping[str, Any],
    bindings: TrustedPrincipalBindingResolver | None,
    requester_access=None,
) -> InformationAuthorizationEnvelope:
    resolved_principal = _trusted_principal_email(request=request, bindings=bindings)
    if resolved_principal is None:
        return _service_only_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            reason_code="SOURCE_PRINCIPAL_EMAIL_REQUIRED",
        )
    email, principal_basis = resolved_principal

    resource = payload.get("data")
    if not isinstance(resource, Mapping):
        return _service_only_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            reason_code="IT_GLUE_DOCUMENT_AUTHORIZATION_PAYLOAD_INVALID",
        )

    attributes = resource.get("attributes")
    if not isinstance(attributes, Mapping) or not isinstance(attributes.get("restricted"), bool):
        return _service_only_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            reason_code="IT_GLUE_DOCUMENT_RESTRICTION_STATE_UNKNOWN",
        )

    if attributes.get("restricted") is False:
        sensitivity = assess_sensitive_evidence(attributes)
        handling_class = (
            InformationHandlingClass.DERIVED_OUTPUT_ONLY
            if sensitivity.sensitive
            else InformationHandlingClass.RELEASABLE
        )
        sensitivity_basis = tuple(
            sorted({f"sensitivity:{finding.kind.value}" for finding in sensitivity.findings})
        )
        return _authorized_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            handling_class=handling_class,
            basis=(
                SourceAuthorizationMode.JASON_MANAGED.value,
                "it_glue_unrestricted_document",
                principal_basis,
                "jkd001_authority_context",
                "central_orchestrator_governed_read",
            ) + sensitivity_basis,
        )

    authorized_refs = _relationship_data(resource, "authorized_users", "authorized-users")
    # Until the provider organization can be reconciled against a client's
    # validated boundary, this fallback is restricted to unscoped requesters.
    binding = (
        _active_trusted_binding(request=request, bindings=bindings)
        if authorized_refs is None and bindings is not None else None
    )
    requested_id = request.arguments.get(
        "document_id" if request.capability_name == DOCUMENTATION_ATTACHMENT_CONTENT_READ else "resource_id"
    )
    if (
        authorized_refs is None
        and resource.get("type") == "documents"
        and str(resource.get("id", "")).isdigit()
        and int(resource["id"]) > 0
        and str(requested_id) == str(resource["id"])
        and str(attributes.get("organization-id", "")).isdigit()
        and int(attributes["organization-id"]) > 0
        and binding is not None
        and getattr(binding, "client_id", "unknown") is None
        and request.client_id is None
        and str(getattr(binding, "email_address", "") or "").strip().casefold() == email
        and requester_access is not None
        and _jason_managed_requester_authorization_proven(request=request, bindings=bindings)
        and requester_access.permits_admin_document(
            request=request, email=email, attributes=attributes,
        )
    ):
        sensitivity = assess_sensitive_evidence(attributes)
        handling_class = (
            InformationHandlingClass.DERIVED_OUTPUT_ONLY
            if sensitivity.sensitive else InformationHandlingClass.RELEASABLE
        )
        sensitivity_basis = tuple(
            sorted({f"sensitivity:{finding.kind.value}" for finding in sensitivity.findings})
        )
        return _authorized_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            handling_class=handling_class,
            basis=(
                SourceAuthorizationMode.ACL_MIRRORED.value,
                "it_glue_active_administrator",
                principal_basis,
                "provider_document_type_authorization",
            ) + sensitivity_basis,
        )
    if authorized_refs is None:
        return _service_only_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            reason_code="IT_GLUE_AUTHORIZED_USERS_RELATIONSHIP_REQUIRED",
        )

    authorized_ids = {
        str(item.get("id"))
        for item in authorized_refs
        if item.get("id") is not None
    }
    included = payload.get("included")
    if not isinstance(included, list):
        included = []

    matching_authorized_user = False
    for item in included:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("id")) not in authorized_ids:
            continue
        item_type = str(item.get("type", "")).casefold()
        if item_type not in {"user", "users", "authorized-user", "authorized-users"}:
            continue
        user_attributes = item.get("attributes")
        if not isinstance(user_attributes, Mapping):
            continue
        candidate = str(user_attributes.get("email", "")).strip().casefold()
        if candidate and candidate == email:
            matching_authorized_user = True
            break

    if not matching_authorized_user:
        return _service_only_envelope(
            provider_id=IT_GLUE_PROVIDER,
            resource_type="document",
            reason_code="IT_GLUE_DOCUMENT_ACCESS_NOT_ESTABLISHED",
        )

    sensitivity = assess_sensitive_evidence(attributes)
    handling_class = (
        InformationHandlingClass.DERIVED_OUTPUT_ONLY
        if sensitivity.sensitive
        else InformationHandlingClass.RELEASABLE
    )
    sensitivity_basis = tuple(
        sorted({f"sensitivity:{finding.kind.value}" for finding in sensitivity.findings})
    )
    return _authorized_envelope(
        provider_id=IT_GLUE_PROVIDER,
        resource_type="document",
        handling_class=handling_class,
        basis=(
            SourceAuthorizationMode.ACL_MIRRORED.value,
            "it_glue_authorized_users",
            principal_basis,
            "authenticated_principal_email_match",
        ) + sensitivity_basis,
    )


def _sanitize_it_glue_document_read_output(output: Mapping[str, Any]) -> dict[str, Any]:
    """Remove source ACL material after it has served the authorization decision."""

    result = dict(output)
    payload = result.get("data")
    if not isinstance(payload, Mapping):
        return result

    sanitized_payload = dict(payload)
    sanitized_payload.pop("included", None)
    resource = payload.get("data")
    if isinstance(resource, Mapping):
        sanitized_resource = dict(resource)
        relationships = resource.get("relationships")
        if isinstance(relationships, Mapping):
            sanitized_relationships = {
                str(key): value
                for key, value in relationships.items()
                if str(key) not in _DOCUMENT_AUTHORIZATION_RELATIONSHIPS
            }
            if sanitized_relationships:
                sanitized_resource["relationships"] = sanitized_relationships
            else:
                sanitized_resource.pop("relationships", None)
        sanitized_payload["data"] = sanitized_resource
    result["data"] = sanitized_payload
    return result


def _sanitize_it_glue_attachment_output(output: Mapping[str, Any]) -> dict[str, Any]:
    """Remove provider download URLs and internal parent authorization material."""
    def walk(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                str(key): walk(child)
                for key, child in value.items()
                if str(key) not in {"download-url", "parent_document"}
            }
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, tuple):
            return tuple(walk(item) for item in value)
        return value
    return walk(dict(output))


def _sanitize_it_glue_document_search_output(output: Mapping[str, Any]) -> dict[str, Any]:
    """Release only explicitly unrestricted document metadata and never body content."""

    result = dict(output)
    payload = result.get("data")
    if not isinstance(payload, Mapping):
        return result

    sanitized_payload = dict(payload)
    records = payload.get("data")
    if isinstance(records, list):
        sanitized_records: list[Any] = []
        for record in records:
            if not isinstance(record, Mapping):
                sanitized_records.append(record)
                continue
            sanitized_record = dict(record)
            attributes = record.get("attributes")
            if not isinstance(attributes, Mapping) or attributes.get("restricted") is not False:
                continue
            sanitized_record["attributes"] = {
                str(key): value
                for key, value in attributes.items()
                if str(key) not in _SENSITIVE_DOCUMENT_SEARCH_ATTRIBUTE_KEYS
            }
            sanitized_record.pop("included", None)
            sanitized_records.append(sanitized_record)
        sanitized_payload["data"] = sanitized_records

    sanitized_payload.pop("included", None)
    result["data"] = sanitized_payload
    return result



_IT_GLUE_REDACTED_KEY_TOKENS = (
    "password", "passwd", "passphrase", "secret", "api_key", "apikey",
    "access_token", "refresh_token", "private_key", "client_secret", "credential",
)


def _sanitize_it_glue_credential_key_fields(value: Any) -> Any:
    """Redact credential-like fields before requester release."""
    if isinstance(value, Mapping):
        result = {}
        for raw_key, child in value.items():
            normalized = str(raw_key).strip().casefold().replace("-", "_").replace(" ", "_")
            if any(token in normalized for token in _IT_GLUE_REDACTED_KEY_TOKENS):
                continue
            result[raw_key] = _sanitize_it_glue_credential_key_fields(child)
        return result
    if isinstance(value, list):
        return [_sanitize_it_glue_credential_key_fields(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_it_glue_credential_key_fields(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class ProviderReadInformationAuthorizingInvoker:
    """Attach source-aware information authorization to every provider read.

    Unknown provider/resource authorization intentionally becomes service-only. This
    lets Jason retrieve evidence for an authorized execution when needed while
    preventing the service identity's privilege from becoming requester disclosure
    authority.

    IT Glue document reads retain provider restriction evidence as an authoritative
    narrowing control. Jason-managed requester authorization is the accepted governed
    read mode for provider-neutral IT Glue capabilities, but protected document content
    is released only when provider ACL evidence positively establishes requester access.
    Explicit denial, missing ACL evidence, or unknown restriction state fails closed.
    """

    delegate: CapabilityInvoker
    bindings: TrustedPrincipalBindingResolver | None = None
    requester_access: Any = None

    def invoke(
        self,
        *,
        request: OrchestrationRequest,
        resolution: CapabilityResolutionResult,
    ) -> InvocationResult:
        invocation = self.delegate.invoke(request=request, resolution=resolution)
        provider_id = (resolution.selected_provider_id or "").strip()

        if provider_id == IT_GLUE_PROVIDER and resolution.capability_name == DOCUMENTATION_ATTACHMENT_CONTENT_READ:
            payload = invocation.output.get("data")
            parent_document = payload.get("parent_document") if isinstance(payload, Mapping) else None
            authorization = (
                _it_glue_document_acl_envelope(
                    request=request,
                    payload=parent_document,
                    bindings=self.bindings,
                    requester_access=self.requester_access,
                )
                if isinstance(parent_document, Mapping)
                else _service_only_envelope(
                    provider_id=provider_id,
                    resource_type="document-attachment",
                    reason_code="IT_GLUE_DOCUMENT_AUTHORIZATION_PAYLOAD_INVALID",
                )
            )
            output = _sanitize_it_glue_attachment_output(invocation.output)
        elif provider_id == IT_GLUE_PROVIDER and resolution.capability_name == DOCUMENTATION_DOCUMENT_READ:
            payload = invocation.output.get("data")
            authorization = (
                _it_glue_document_acl_envelope(
                    request=request,
                    payload=payload,
                    bindings=self.bindings,
                    requester_access=self.requester_access,
                )
                if isinstance(payload, Mapping)
                else _service_only_envelope(
                    provider_id=provider_id,
                    resource_type="document",
                    reason_code="IT_GLUE_DOCUMENT_AUTHORIZATION_PAYLOAD_INVALID",
                )
            )
            output = _sanitize_it_glue_document_read_output(invocation.output)
        elif provider_id == IT_GLUE_PROVIDER and resolution.capability_name == DOCUMENTATION_DOCUMENT_SEARCH:
            output = _sanitize_it_glue_document_search_output(invocation.output)
            if (
                resolution.capability_name in IT_GLUE_CAPABILITIES
                and _jason_managed_requester_authorization_proven(
                    request=request,
                    bindings=self.bindings,
                )
            ):
                authorization = _jason_managed_it_glue_envelope(
                    capability_name=resolution.capability_name,
                    output=output,
                )
            else:
                authorization = _service_only_envelope(
                    provider_id=provider_id,
                    resource_type="document-search",
                    reason_code="IT_GLUE_DOCUMENT_SEARCH_SOURCE_AUTHORIZATION_UNVERIFIED",
                )
        elif (
            provider_id == IT_GLUE_PROVIDER
            and resolution.capability_name == DOCUMENTATION_ORGANIZATION_SEARCH
            and is_provider_health_canary_request(
                request=request,
                capability_name=resolution.capability_name,
            )
            and provider_health_canary_output_is_empty(
                output=invocation.output,
            )
        ):
            raw_output = dict(invocation.output)
            authorization = _authorized_envelope(
                provider_id=IT_GLUE_PROVIDER,
                resource_type=resolution.capability_name,
                handling_class=InformationHandlingClass.RELEASABLE,
                basis=(
                    SourceAuthorizationMode.JASON_MANAGED.value,
                    "provider_health_canary_v1",
                    "jkd001_authority_context",
                    "central_orchestrator_governed_read",
                    "synthetic_empty_result_only",
                ),
            )
            output = raw_output
        elif (
            provider_id == IT_GLUE_PROVIDER
            and resolution.capability_name in IT_GLUE_CAPABILITIES
            and _jason_managed_requester_authorization_proven(
                request=request,
                bindings=self.bindings,
            )
        ):
            # Classify the *actual sanitized output* intended for the technician,
            # not the raw service-account result. Credential-bearing attributes
            # that have already been removed must not permanently block an
            # otherwise authorized organization/configuration lookup. Inline
            # secrets remaining after redaction still fail closed as derived-only.
            output = dict(invocation.output)
            if resolution.capability_name in {
                DOCUMENTATION_ATTACHMENT_SEARCH,
                DOCUMENTATION_ATTACHMENT_READ,
            }:
                output = _sanitize_it_glue_attachment_output(output)
            if resolution.capability_name in {
                DOCUMENTATION_ORGANIZATION_SEARCH,
                DOCUMENTATION_ORGANIZATION_READ,
                DOCUMENTATION_FLEXIBLE_ASSET_SEARCH,
                DOCUMENTATION_FLEXIBLE_ASSET_READ,
                DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH,
                DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ,
            }:
                output = _sanitize_it_glue_credential_key_fields(output)
            authorization = _jason_managed_it_glue_envelope(
                capability_name=resolution.capability_name,
                output=output,
            )
        else:
            authorization = _service_only_envelope(
                provider_id=provider_id or "unknown",
                resource_type=resolution.capability_name,
            )
            output = dict(invocation.output)

        return InvocationResult(
            output=output,
            artifact_references=invocation.artifact_references,
            attempts=invocation.attempts,
            telemetry=invocation.telemetry,
            information_authorization=authorization,
        )
