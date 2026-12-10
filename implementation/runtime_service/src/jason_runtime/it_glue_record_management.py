"""Dormant, separately activatable IT Glue records write integration.

This is not a general provider API proxy. The existing Central Orchestrator
J-102 action boundary is the only execution path, and a validated exact client
mapping plus trusted Entra/Jason identity are mandatory. Default OFF.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorContext, HttpTransport,
)
from connectors.core.openbao_secrets import (
    OpenBaoSecretResolver, IT_GLUE_WRITE_SHARED_MAPPINGS, IT_GLUE_WRITE_SHARED_FIELDS,
)
from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore
from connectors.it_glue.governed_record_write import (
    CAPABILITIES as PROVIDER_CAPABILITIES,
    PROFILE_ENV, PROFILE_VALUE, CONTENT_PROFILE_VALUE,
    ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE,
    ItGlueGovernedRecordWriter,
)
from kernel.capabilities import (
    CapabilityLifecycle, CapabilityRegistryService, CapabilityRisk, IdempotencyBehavior,
)
from kernel.client_boundaries import ClientBoundaryRepository, BoundaryStatus
from kernel.execution_providers import (
    ExecutionProvider, ExecutionProviderRegistryService, ProviderApproval,
    ProviderFeatures, ProviderHealth, ProviderLifecycle, ProviderLimits,
    ProviderStewardship, ProviderType,
)
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.provider_mutation_capability_catalog import _mutation_capability
from orchestrator.provider_read_information_authorizer import TrustedPrincipalBindingResolver
from orchestrator.service import CapabilityInvoker

PROVIDER_ID = "it_glue_record_management"
IT_GLUE_BOUNDARY_PROVIDER = "it_glue"
WRITE_ROLE_PATH = Path("/run/jason-secrets/openbao/it-glue-write/role_id")
WRITE_SECRET_PATH = Path("/run/jason-secrets/openbao/it-glue-write/secret_id")
WRITE_CLAIMS_PATH = Path("/var/lib/jason/authority/itglue-create-claims.sqlite3")
MAP_DB_PATH = Path("/var/lib/jason/authority/client-boundaries.sqlite3")
MSA_AUTOTASK_READ_ROLE = Path("/run/jason-secrets/openbao/autotask/role_id")
MSA_AUTOTASK_READ_SECRET = Path("/run/jason-secrets/openbao/autotask/secret_id")
MSA_ITGLUE_READ_ROLE = Path("/run/jason-secrets/openbao/it-glue/role_id")
MSA_ITGLUE_READ_SECRET = Path("/run/jason-secrets/openbao/it-glue/secret_id")
MSA_GATE_PROFILE_ENV = "JASON_ITGLUE_MSA_GATE_PROFILE"
MSA_GATE_PROFILE = "active-contract-psa-v1"
MSA_POLICY_PATH_ENV = "JASON_ITGLUE_MSA_POLICY_FILE"
MSA_READER_ID_ENV = "JASON_ITGLUE_MSA_READER_PRINCIPAL_ID"

LEGACY_CANONICAL_CAPABILITIES = {
    "documentation.flexible.asset.create": "it_glue.flexible_asset.create",
    "documentation.flexible.asset.update": "it_glue.flexible_asset.update",
    "documentation.document.create": "it_glue.document.create",
    "documentation.document.update": "it_glue.document.update",
    "documentation.document.section.create": "it_glue.document.section.create",
    "documentation.document.section.update": "it_glue.document.section.update",
    "documentation.document.image.create": "it_glue.document.image.create",
    "documentation.attachment.create": "it_glue.attachment.create",
    "documentation.attachment.update": "it_glue.attachment.update",
    "documentation.configuration.create": "it_glue.configuration.create",
    "documentation.configuration.update": "it_glue.configuration.update",
}
CRUD_CANONICAL_CAPABILITIES = {
    "documentation.document.delete": "it_glue.document.delete",
    "documentation.flexible.asset.delete": "it_glue.flexible_asset.delete",
    "documentation.flexible.asset.type.create": "it_glue.flexible_asset.type.create",
    "documentation.flexible.asset.type.update": "it_glue.flexible_asset.type.update",
    "documentation.flexible.asset.type.delete": "it_glue.flexible_asset.type.delete",
    "documentation.flexible.asset.field.create": "it_glue.flexible_asset.field.create",
    "documentation.flexible.asset.field.update": "it_glue.flexible_asset.field.update",
    "documentation.flexible.asset.field.delete": "it_glue.flexible_asset.field.delete",
}
CANONICAL_CAPABILITIES = {**LEGACY_CANONICAL_CAPABILITIES, **CRUD_CANONICAL_CAPABILITIES}
NOTES_CANONICAL_CAPABILITIES = frozenset(LEGACY_CANONICAL_CAPABILITIES)
BASE_CANONICAL_CAPABILITIES = frozenset({
    "documentation.flexible.asset.create", "documentation.flexible.asset.update",
    "documentation.document.create", "documentation.document.update",
    "documentation.configuration.create",
})
ATTACHMENT_CANONICAL_CAPABILITIES = NOTES_CANONICAL_CAPABILITIES.difference({
    "documentation.configuration.update",
})
CONTENT_CANONICAL_CAPABILITIES = ATTACHMENT_CANONICAL_CAPABILITIES.difference({
    "documentation.attachment.create", "documentation.attachment.update",
})


def _enabled_capabilities(profile: str) -> frozenset[str]:
    if profile == PROFILE_VALUE:
        return BASE_CANONICAL_CAPABILITIES
    if profile == CONTENT_PROFILE_VALUE:
        return CONTENT_CANONICAL_CAPABILITIES
    if profile == ATTACHMENT_PROFILE_VALUE:
        return ATTACHMENT_CANONICAL_CAPABILITIES
    if profile == NOTES_PROFILE_VALUE:
        return NOTES_CANONICAL_CAPABILITIES
    if profile == CRUD_PROFILE_VALUE:
        return frozenset(CANONICAL_CAPABILITIES)
    raise ItGlueWriteActivationError("IT_GLUE_WRITE_PROFILE_NOT_APPROVED")


_ID = re.compile(r"^[1-9][0-9]*$")


class ItGlueWriteActivationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ItGlueWriteActivation:
    enabled: bool
    profile: str
    capability_names: tuple[str, ...]


class CurrentMsaClientVerifier(Protocol):
    """Independently re-check an MSA and native provider PSA identity.

    The implementation is the approved provider-backed MSA gate, not a caller
    flag or a second mapping database. No verifier => no managed-client write.
    """

    def verified_msa_client(self, *, client_id: str,
                            itglue_org_id: int) -> bool: ...


@dataclass(frozen=True, slots=True)
class ValidatedClientItGlueWriteAuthority:
    """Reuse native Jason binding and client boundary; never trust caller org IDs."""

    bindings: TrustedPrincipalBindingResolver
    boundaries: ClientBoundaryRepository
    msa_verifier: CurrentMsaClientVerifier | None = None

    def require_schema_authorized(self, context: ConnectorContext) -> None:
        """Account-wide templates require an unscoped AOT human binding.

        This is an additional scope guard, never a permission grant. The central
        authority service still requires the exact schema capability and an
        Owner-approved J-102 plan. A client-scoped grant cannot authorize an
        account-wide template through a convenient organization selector.
        """
        binding = self.bindings.find_active_by_jason_identity(
            jason_identity_id=context.principal_id)
        # The trusted binding comes from the existing verified Microsoft issuer;
        # JKD-001 enforces exact organization/capability/client=None authority.
        # Schema management does not depend on a second Owner-policy mount.
        if (context.organization_id != "aot"
                or context.client_id is not None or context.mode != "execute"
                or context.requester_kind != "human"
                or context.capability not in {
                    native for canonical, native in CRUD_CANONICAL_CAPABILITIES.items()
                    if ".type." in canonical or ".field." in canonical}
                or context.principal_id.startswith("jason-autonomy")
                or getattr(binding, "client_id", "missing") is not None
                or getattr(binding, "status", None) != "active"
                or getattr(binding, "jason_identity_id", None) != context.principal_id
                or not getattr(binding, "microsoft_tenant_id", None)
                or not getattr(binding, "microsoft_object_id", None)):
            raise ConnectorAuthorizationError("IT_GLUE_ACCOUNT_SCHEMA_AUTHORITY_REQUIRED")

    def require_authorized(self, context: ConnectorContext) -> None:
        if not context.principal_id or not context.client_id:
            raise ConnectorAuthorizationError("IT_GLUE_REQUESTER_AND_CLIENT_REQUIRED")
        if context.principal_id.startswith("jason-autonomy"):
            raise ConnectorAuthorizationError("IT_GLUE_AUTONOMY_SCOPE_NOT_AUTHORIZED")
        binding = self.bindings.find_active_by_jason_identity(
            jason_identity_id=context.principal_id,
        )
        email = getattr(binding, "email_address", None)
        if not isinstance(email, str) or "@" not in email or not email.strip():
            raise ConnectorAuthorizationError("IT_GLUE_TRUSTED_IDENTITY_MISSING")
        self.organization_id_for_client(client_id=context.client_id)

    def organization_id_for_client(self, *, client_id: str) -> int:
        if not client_id or not isinstance(client_id, str):
            raise ConnectorAuthorizationError("IT_GLUE_CLIENT_ID_INVALID")
        b = self.boundaries.find_active_for_client(
            client_id=client_id, provider=IT_GLUE_BOUNDARY_PROVIDER)
        if (b is None or b.status != BoundaryStatus.VALIDATED
                or b.provider != IT_GLUE_BOUNDARY_PROVIDER
                or b.client_id != client_id
                or b.validated_at is None
                or not _ID.fullmatch(str(b.external_tenant_id))):
            raise ConnectorAuthorizationError("IT_GLUE_VALIDATED_CLIENT_ORGANIZATION_MAPPING_REQUIRED")
        reverse = self.boundaries.find_active_for_external_tenant(
            provider=IT_GLUE_BOUNDARY_PROVIDER,
            external_tenant_id=b.external_tenant_id,
        )
        if (reverse is None or reverse.client_id != client_id
                or reverse.id != b.id or reverse.status != BoundaryStatus.VALIDATED):
            raise ConnectorAuthorizationError("IT_GLUE_CLIENT_ORGANIZATION_MAPPING_CONFLICT")
        org_id = int(b.external_tenant_id)
        if _ID.fullmatch(client_id):
            # Autotask customer IDs are numeric. Do not grant a mapped customer
            # a general IT Glue write after their MSA or provider sync expires.
            try:
                verified = (self.msa_verifier is not None
                    and self.msa_verifier.verified_msa_client(
                        client_id=client_id, itglue_org_id=org_id) is True)
            except Exception as exc:
                raise ConnectorAuthorizationError(
                    "IT_GLUE_ACTIVE_MSA_AND_PSA_LINK_REQUIRED") from exc
            if not verified:
                raise ConnectorAuthorizationError("IT_GLUE_ACTIVE_MSA_AND_PSA_LINK_REQUIRED")
        elif client_id != "client-aot-internal":
            raise ConnectorAuthorizationError("IT_GLUE_NON_MSA_CLIENT_DENIED")
        return org_id


def build_current_it_glue_msa_verifier(
    *, openbao_url: str, transport: HttpTransport, audit: AuditSink,
    boundaries: ClientBoundaryRepository, policy_path: Path, reader_identity: str,
    autotask_role: Path = MSA_AUTOTASK_READ_ROLE,
    autotask_secret: Path = MSA_AUTOTASK_READ_SECRET,
    itglue_role: Path = MSA_ITGLUE_READ_ROLE,
    itglue_secret: Path = MSA_ITGLUE_READ_SECRET,
) -> CurrentMsaClientVerifier:
    """Opt-in read-backed MSA gate over existing two provider read AppRoles.

    Never reuse the write AppRole, accept an unauthenticated actor selector or
    silently replace a missing MSA policy with an unconditional allow.
    The provider reader reads minimal company/contract/organization metadata;
    the existing J-102 authority checks requester and client before invoking.
    """
    if (not isinstance(reader_identity, str) or not reader_identity.strip()
            or reader_identity.startswith("jason-autonomy")
            or reader_identity == "anonymous"):
        raise ItGlueWriteActivationError("IT_GLUE_MSA_READER_IDENTITY_REQUIRED")
    sources = (autotask_role, autotask_secret, itglue_role, itglue_secret)
    if (any(p.is_symlink() or not p.is_file() for p in sources)
            or len({str(p.resolve()) for p in sources}) != 4):
        raise ItGlueWriteActivationError("IT_GLUE_MSA_EXISTING_SEPARATE_READ_APPROLE_REQUIRED")
    if (policy_path.is_symlink() or not policy_path.is_file()
            or policy_path.stat().st_size > 16384):
        raise ItGlueWriteActivationError("IT_GLUE_MSA_APPROVED_POLICY_REQUIRED")
    try:
        payload = json.loads(policy_path.read_text())
    except (ValueError, OSError) as exc:
        raise ItGlueWriteActivationError("IT_GLUE_MSA_POLICY_INVALID") from exc
    if (not isinstance(payload, dict)
            or payload.get("mapping_profile") != "manual-msa-reviewed-v1"
            or payload.get("default_write_enabled") is not False
            or payload.get("schema_version") != "1.0"
            or not isinstance(payload.get("eligible_contract_policy"), dict)):
        raise ItGlueWriteActivationError("IT_GLUE_MSA_POLICY_NOT_GOVERNED")
    # Lazily import the tested MSA reader, provided by the separately reviewed
    # Grafana mapping source. Missing source in a partial release fails closed.
    from jason_runtime.itglue_msa_catalog import build_existing_itglue_msa_catalog
    from jason_runtime.itglue_msa_mapping import (
        GovernedMsaMapping, MsaEligibleBoundaryReader, MsaPolicy,
    )
    policy = MsaPolicy.from_mapping(payload["eligible_contract_policy"])
    catalog = build_existing_itglue_msa_catalog(
        openbao_url=openbao_url, transport=transport, audit=audit,
        policy=policy, reader_identity=reader_identity,
        autotask_role=autotask_role, autotask_secret=autotask_secret,
        itglue_role=itglue_role, itglue_secret=itglue_secret,
    )

    class _NoUnapprovedMappingWrites:
        @staticmethod
        def approved(**_):
            return False

    eligibility = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries, audit=audit,
        approval=_NoUnapprovedMappingWrites(), policy=policy,
    )
    return MsaEligibleBoundaryReader(boundaries=boundaries, eligibility=eligibility)


def current_msa_write_gate_from_environment(
    *, openbao_url: str, transport: HttpTransport, audit: AuditSink,
    boundaries: ClientBoundaryRepository,
) -> CurrentMsaClientVerifier | None:
    """None keeps only the existing narrowly approved AOT internal pilot.

    A managed customer is still categorically denied unless a separately
    configured, pinned MSA gate profile and provider readers are present.
    """
    profile = os.getenv(MSA_GATE_PROFILE_ENV, "").strip()
    if not profile:
        return None
    if profile != MSA_GATE_PROFILE:
        raise ItGlueWriteActivationError("IT_GLUE_MSA_GATE_PROFILE_INVALID")
    path = os.getenv(MSA_POLICY_PATH_ENV, "").strip()
    actor = os.getenv(MSA_READER_ID_ENV, "").strip()
    if not path or not actor:
        raise ItGlueWriteActivationError("IT_GLUE_MSA_GATE_EXACT_CONFIG_REQUIRED")
    return build_current_it_glue_msa_verifier(
        openbao_url=openbao_url, transport=transport, audit=audit,
        boundaries=boundaries, policy_path=Path(path), reader_identity=actor,
    )


def _definition(*, now: datetime, name: str):
    create = name.endswith(".create")
    schema = ".flexible.asset.type." in name or ".flexible.asset.field." in name
    delete = name.endswith(".delete")
    original = _mutation_capability(
        now=now,
        capability_name=name,
        display_name="IT Glue: " + name.split(".", 1)[1].replace(".", " ").title(),
        business_purpose=("Maintain one explicitly authorized account-wide IT Glue schema."
                          if schema else "Mutate one explicitly authorized client IT Glue record."),
        resource_types=(
            "documentation_flexible_asset_type" if ".flexible.asset.type." in name else
            "documentation_flexible_asset_field" if ".flexible.asset.field." in name else
            "documentation_document_section" if ".document.section." in name else
            "documentation_document_image" if ".document.image." in name else
            "documentation_attachment" if ".attachment." in name else
            "documentation_flexible_asset" if ".flexible.asset." in name else
            "documentation_document" if ".document." in name else
            "documentation_configuration"
        ),
        operation="create" if create else "delete" if delete else "update",
        idempotency_behavior=(
            IdempotencyBehavior.NON_IDEMPOTENT
            if create else IdempotencyBehavior.CONDITIONALLY_IDEMPOTENT
        ),
    )
    metadata = dict(original.metadata)
    metadata.update({
        "pilot_provider": "it_glue",
        "provider_native_impersonation_required": "false",
        "provider_identity_type": "shared_it_glue_service_key_separate_write_approle",
        "mcp_action_enabled": "true",
        "mcp_tool_name": "execute_governed_capability",
        "activation_state": "source_only_disabled_by_default",
        "pilot_scope": "account_schema_exact_authority" if schema else "exact_client_validated_boundary_only",
        "mutation_scope": "account_schema" if schema else "client_record",
        "mutation_impact": "destructive" if delete else "schema_change" if schema else "routine_documentation",
    })
    # Preserve all existing approval requirements. The new profile distinguishes
    # bounded routine record edits from deletion and account-wide schema impact.
    risk = original.risk_level
    if os.getenv(PROFILE_ENV, "").strip() == CRUD_PROFILE_VALUE:
        risk = CapabilityRisk.HIGH if schema or delete else CapabilityRisk.MEDIUM
        if not schema:
            metadata["client_context_selector"] = "jason_client_id"
            metadata["selector_keys"] = "jason_client_id,resource_id,request_id"
            if delete:
                metadata["selector_keys"] += ",confirm_resource_id,delete_requested"
    return replace(original, metadata=metadata, risk_level=risk,
        client_isolation_required=not schema,
        evidence=replace(original.evidence, verification_requirements=(
            "authenticated active requester and exact write capability grant",
            "Jason service identity through the separate writer AppRole",
            "exact approved J-102 plan and current client or account scope",
            "independent provider readback of the intended durable state",
        )),
        stewardship=replace(original.stewardship,
            authoritative_change_sources=("IT Glue API developer specification",)))


def _provider(*, now: datetime) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=PROVIDER_ID,
        display_name="IT Glue Governed Records Write",
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=frozenset(CANONICAL_CAPABILITIES),
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(
            maximum_concurrent_executions=1,
            maximum_requests_per_minute=10,
            maximum_execution_seconds=60,
        ),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification="Create and update authorized client IT Glue records with exact approved plans.",
            review_interval_days=30, last_reviewed_at=now,
            retirement_criteria=(
                "Exact client identity or source authorization cannot be proven.",
                "Write credential becomes unavailable.",
            ),
            vendor_change_sources=("IT Glue API developer specification",),
            operational_owner="AOT IT Operations",
            approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "connector_id": IT_GLUE_BOUNDARY_PROVIDER,
            "resource_authority": "documentation",
            "write_capability": "true",
            "provider_api_key_service_identity": "true",
            "client_isolation_required": "true",
            "activation_state": "source_only_disabled_by_default",
        },
    )


def register_it_glue_write_foundation(*, capabilities: CapabilityRegistryService,
                                      providers: ExecutionProviderRegistryService,
                                      now: datetime) -> ItGlueWriteActivation:
    """Register BUILDING metadata; only exact release-controlled env activates."""
    for name in CANONICAL_CAPABILITIES:
        capabilities.register(_definition(now=now, name=name))
    providers.register(_provider(now=now))
    profile = os.getenv(PROFILE_ENV, "").strip()
    if not profile:
        return ItGlueWriteActivation(False, "", ())
    enabled_names = _enabled_capabilities(profile)
    provider = providers.get(PROVIDER_ID)
    if (provider.lifecycle_status != ProviderLifecycle.PLANNED
            or provider.approval_status != ProviderApproval.PILOT
            or provider.capabilities != frozenset(CANONICAL_CAPABILITIES)):
        raise ItGlueWriteActivationError("IT_GLUE_WRITE_PROVIDER_CONTRACT_DRIFT")
    for name in enabled_names:
        current = capabilities.get(capability_name=name, version="1.0")
        if (current.lifecycle_status != CapabilityLifecycle.BUILDING
                or current.maximum_attempts != 1
                or not current.approval.required
                or current.client_isolation_required != (
                    ".flexible.asset.type." not in name and ".flexible.asset.field." not in name)
                or current.metadata.get("mcp_action_enabled") != "true"):
            raise ItGlueWriteActivationError("IT_GLUE_WRITE_AUTHORITY_CONTRACT_DRIFT")
    # Exact-release profile is necessary but not sufficient: credentials,
    # validated mapping and exact J-102 approval are checked at invocation.
    for name in enabled_names:
        capabilities.set_lifecycle(
            capability_name=name, version="1.0",
            lifecycle_status=CapabilityLifecycle.ACTIVE)
    providers.set_approval(provider_id=PROVIDER_ID,
                           approval_status=ProviderApproval.APPROVED)
    providers.set_health(provider_id=PROVIDER_ID,
                         health_status=ProviderHealth.HEALTHY)
    providers.set_lifecycle(provider_id=PROVIDER_ID,
                            lifecycle_status=ProviderLifecycle.AVAILABLE)
    return ItGlueWriteActivation(True, profile, tuple(sorted(enabled_names)))



def build_it_glue_write_operation_manifest(*, capabilities: CapabilityRegistryService,
                                           activation: ItGlueWriteActivation):
    """Project already-registered governed actions into the existing broker.

    The broker is descriptive only. This does not register new capabilities,
    expand a provider permission, or bypass the J-102 mutation path.
    """
    from orchestrator.integration_broker import (
        IntegrationManifest, IntegrationOperation, OperationKind,
        ResourceDefinition, SelectorDefinition,
    )
    if not activation.enabled:
        raise ItGlueWriteActivationError("IT_GLUE_WRITE_DISCOVERY_REQUIRES_ACTIVATION")
    grouped = {}
    for name in activation.capability_names:
        definition = capabilities.get_current(capability_name=name, allow_pilot=True)
        metadata = definition.metadata
        if (definition.lifecycle_status != CapabilityLifecycle.ACTIVE
                or metadata.get("write_capability") != "true"
                or metadata.get("pilot_provider") != "it_glue"):
            raise ItGlueWriteActivationError("IT_GLUE_WRITE_DISCOVERY_CONTRACT_DRIFT")
        resource = metadata.get("resource_types")
        operation = metadata.get("operation")
        if (not isinstance(resource, str) or not resource.startswith("documentation_")
                or operation not in ("create", "update", "delete")):
            raise ItGlueWriteActivationError("IT_GLUE_WRITE_DISCOVERY_METADATA_INVALID")
        kind = {"create": OperationKind.CREATE, "update": OperationKind.UPDATE,
                "delete": OperationKind.EXECUTE}[operation]
        grouped.setdefault(resource, []).append(IntegrationOperation(
            operation_id=name,
            kind=kind,
            capability_name=name,
            description=("Governed IT Glue " + operation + " for " + resource +
                         "; requires exact requester authority and approved J-102 plan."),
            read_only=False,
            selector_names=() if operation == "create" else ("resource_id",),
        ))
    return IntegrationManifest(
        integration_id="it_glue_governed_write",
        display_name="IT Glue Governed Actions",
        manifest_version="1.0",
        provider_id=PROVIDER_ID,
        resources=tuple(ResourceDefinition(
            resource_type=resource,
            description="Authorized IT Glue resource operations, not arbitrary API access.",
            operations=tuple(sorted(operations, key=lambda item: item.operation_id)),
            selectors=(SelectorDefinition(
                name="resource_id", description="Verified exact provider record identifier.",
                verified_identity_required=True),),
        ) for resource, operations in sorted(grouped.items())),
        metadata={"mode": "governed_write", "authority": "kernel_J102_exact_plan"},
    )

def build_it_glue_write_invoker(*, openbao_url: str,
                                transport: HttpTransport, audit: AuditSink,
                                bindings: TrustedPrincipalBindingResolver,
                                boundaries: ClientBoundaryRepository,
                                msa_verifier: CurrentMsaClientVerifier | None = None,
                                role_id_path: Path = WRITE_ROLE_PATH,
                                secret_id_path: Path = WRITE_SECRET_PATH,
                                claims_path: Path = WRITE_CLAIMS_PATH,
                                base_url: str = "https://api.itglue.com") -> CapabilityInvoker:
    profile = os.getenv(PROFILE_ENV, "").strip()
    if profile not in {PROFILE_VALUE, CONTENT_PROFILE_VALUE, ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE}:
        raise ItGlueWriteActivationError("IT_GLUE_WRITE_PROFILE_DISABLED")
    if bindings is None or boundaries is None:
        raise ItGlueWriteActivationError("IT_GLUE_TRUSTED_IDENTITY_AND_MAPPING_REQUIRED")
    if not role_id_path.is_file() or not secret_id_path.is_file():
        raise ItGlueWriteActivationError("IT_GLUE_WRITE_APPROLE_UNPROVISIONED")
    secret_resolver = OpenBaoSecretResolver(
        base_url=openbao_url, role_id_path=role_id_path,
        secret_id_path=secret_id_path,
        mappings=IT_GLUE_WRITE_SHARED_MAPPINGS,
        allowed_fields=IT_GLUE_WRITE_SHARED_FIELDS)
    connector = ItGlueGovernedRecordWriter(
        transport=transport, credentials=secret_resolver,
        authorization=ValidatedClientItGlueWriteAuthority(
            bindings=bindings, boundaries=boundaries,
            msa_verifier=msa_verifier),
        audit=audit,
        creation_claims=SQLiteItGlueCreationClaimStore(claims_path),
        base_url=base_url,
    )
    return GovernedConnectorCapabilityInvoker(
        connectors={PROVIDER_ID: connector},
        provider_capability_map={
            (PROVIDER_ID, canonical): native
            for canonical, native in CANONICAL_CAPABILITIES.items()
            if canonical in _enabled_capabilities(profile)
        },
    )


def register_it_glue_write_invoker(*, invokers: CapabilityInvokerRegistry,
                                   invoker: CapabilityInvoker) -> None:
    for name in _enabled_capabilities(os.getenv(PROFILE_ENV, "").strip()):
        invokers.register(name, invoker)
