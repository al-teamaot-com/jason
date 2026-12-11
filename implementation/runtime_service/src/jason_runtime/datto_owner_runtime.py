"""Source-only Datto generic Owner API capability registration.

No activation without an exact Root-installed policy and existing dedicated
Datto execution identity. One canonical operation capability, not per-entity
actions. Central Orchestrator owns the signed plan, replay and approval gates.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from connectors.core.contracts import AuditSink, HttpTransport
from connectors.core.openbao_secrets import (
    DEFAULT_FIELDS, DEFAULT_MAPPINGS, OpenBaoSecretResolver,
)
from kernel.capabilities import (
    CapabilityApproval, CapabilityDefinition, CapabilityEvidence,
    CapabilityLifecycle, CapabilityRegistryService, CapabilityRisk,
    CapabilityStewardship, IdempotencyBehavior,
)
from kernel.execution_providers import (
    ExecutionProvider, ExecutionProviderRegistryService, ProviderApproval,
    ProviderFeatures, ProviderHealth, ProviderLifecycle, ProviderLimits,
    ProviderStewardship, ProviderType,
)
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker
from orchestrator.invokers import CapabilityInvokerRegistry

from .datto_owner_authority import CAPABILITY, DattoOwnerGroupVerifier, read_datto_policy
from .datto_owner_api import (
    DATTO_OWNER_LOGICAL_SECRET, DattoRmmOwnerOpenAPIConnector, PROVIDER_CAPABILITY,
)
from .datto_alert_resolution import (
    DATTO_EXECUTION_ROLE_ID_PATH_ENV, DATTO_EXECUTION_SECRET_ID_PATH_ENV,
    DEFAULT_ROLE_ID_PATH, DEFAULT_SECRET_ID_PATH,
)

PROVIDER_ID = "datto_rmm_owner_api"
PROFILE_ENV = "JASON_DATTO_OWNER_API_PROFILE"
PROFILE = "owner-openapi-v1"
# Reuse the existing Datto RW execution secret and its deployed AppRole.
# The API user's provider permissions remain solely under Datto's control.
DATTO_OWNER_KV_PATH = DEFAULT_MAPPINGS[DATTO_OWNER_LOGICAL_SECRET]
DATTO_OWNER_ROLE_ENV = DATTO_EXECUTION_ROLE_ID_PATH_ENV
DATTO_OWNER_SECRET_ENV = DATTO_EXECUTION_SECRET_ID_PATH_ENV
DATTO_OWNER_ROLE_PATH = DEFAULT_ROLE_ID_PATH
DATTO_OWNER_SECRET_PATH = DEFAULT_SECRET_ID_PATH


@dataclass(frozen=True, slots=True)
class DattoOwnerActivation:
    profile: str
    enabled: bool


def owner_api_enabled() -> bool:
    raw = os.getenv(PROFILE_ENV, "").strip()
    if not raw:
        return False
    if raw != PROFILE:
        raise PermissionError("DATTO_OWNER_ACTIVATION_PROFILE_INVALID")
    # The untrusted environment selects a candidate, but it never grants
    # authority. Only installed immutable Root policy allows activation.
    read_datto_policy()
    return True


def _capability(*, now: datetime) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_name=CAPABILITY, version="1.0",
        display_name="Governed MSP Provider OpenAPI Operation",
        lifecycle_status=CapabilityLifecycle.BUILDING,
        business_purpose="Execute an exact documented Datto RMM API operation under the AOT Owner group.",
        owner_service="Jason Governed Actions",
        architectural_capability_ids=frozenset({"JAC-005", "JAC-006", "JAC-013"}),
        risk_level=CapabilityRisk.CRITICAL,
        data_classifications=frozenset({"internal"}),
        permitted_execution_modes=frozenset({"deterministic"}),
        input_schema_reference="schema://jason/platform-api-operation/1.0",
        output_schema_reference="schema://jason/platform-api-operation-result/1.0",
        invoking_roles=frozenset({"orchestrator"}),
        approval=CapabilityApproval(required=True, approver_classes=("owner",)),
        evidence=CapabilityEvidence(
            required=True,
            requirements=(
                "verified Entra Owner or direct AOT Owner-group membership",
                "exact operation and current vendor OpenAPI schema digest",
                "exact canonical target, payload and signed bounded approval",
                "Datto dedicated service identity and provider response",
                "independent post-mutation readback",
            ),
            verification_requirements=(
                "same approved Owner at initial and resume",
                "no client-scoped technician escalation or unauthorized site transfer",
                "current Datto provider permissions accept the exact operation",
                "write not successful until provider state is independently verified",
            ),
        ),
        dependencies=frozenset({"identity.authorization.resolve", "governance.action.evaluate"}),
        idempotency_behavior=IdempotencyBehavior.NON_IDEMPOTENT,
        idempotency_key_required=True, timeout_seconds=60,
        maximum_attempts=1,
        failure_behavior="Fail closed; no retry on unknown writes. Exact Owner approval is required; provider permissions are enforced by Datto.",
        tenant_isolation_required=True, client_isolation_required=False,
        stewardship=CapabilityStewardship(
            steward="technology-steward",
            business_justification="One governed data/schema-driven Datto API surface for approved AOT Owner operations.",
            review_interval_days=30,
            retirement_criteria=("Provider permissions or signed Owner authorization can no longer be proven.",),
            authoritative_change_sources=("Datto RMM API v2 OpenAPI",),
            last_reviewed_at=now, operational_owner="AOT IT Operations",
            approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "provider_neutral": "true", "resource_types": "provider_api_operation",
            "operation": "execute", "mcp_action_enabled": "true",
            "mcp_tool_name": "execute_governed_capability",
            "read_only": "false", "write_capability": "true",
            "provider_native_execution_identity_required": "true",
            "pilot_scope": "verified_aot_owner_or_direct_owner_group",
            "activation_state": "source_only_not_activated",
        },
    )


def _provider(*, now: datetime) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=PROVIDER_ID, display_name="Datto RMM Owner OpenAPI",
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=frozenset({CAPABILITY}),
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(
            maximum_concurrent_executions=1, maximum_requests_per_minute=10,
            maximum_execution_seconds=60,
        ),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification="Reuse AOT's existing Datto RMM RW API identity; Datto permissions govern operation availability.",
            review_interval_days=30,
            last_reviewed_at=now,
            retirement_criteria=("Provider privileges cannot be verified.",),
            vendor_change_sources=("Datto RMM API v2 OpenAPI",),
            operational_owner="AOT IT Operations", approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "connector_id": "datto_rmm", "write_capability": "true",
            "logical_secret": DATTO_OWNER_LOGICAL_SECRET,
            "activation_state": "source_only_not_activated",
        },
    )


def register_foundation(
    *, capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService, now: datetime,
) -> DattoOwnerActivation:
    capabilities.register(_capability(now=now))
    providers.register(_provider(now=now))
    active = owner_api_enabled()
    if active:
        role = Path(os.getenv(DATTO_OWNER_ROLE_ENV, str(DATTO_OWNER_ROLE_PATH)))
        secret = Path(os.getenv(DATTO_OWNER_SECRET_ENV, str(DATTO_OWNER_SECRET_PATH)))
        if not (role.is_file() and secret.is_file()):
            raise PermissionError("DATTO_OWNER_EXISTING_RW_IDENTITY_NOT_MOUNTED")
        capabilities.set_lifecycle(
            capability_name=CAPABILITY, version="1.0",
            lifecycle_status=CapabilityLifecycle.ACTIVE,
        )
        providers.set_approval(provider_id=PROVIDER_ID, approval_status=ProviderApproval.APPROVED)
        providers.set_health(provider_id=PROVIDER_ID, health_status=ProviderHealth.HEALTHY)
        providers.set_lifecycle(provider_id=PROVIDER_ID, lifecycle_status=ProviderLifecycle.AVAILABLE)
    return DattoOwnerActivation(PROFILE if active else "", active)


def build_invoker(
    *, openbao_url: str, transport: HttpTransport, audit: AuditSink,
    verifier: DattoOwnerGroupVerifier,
):
    secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=Path(os.getenv(DATTO_OWNER_ROLE_ENV, str(DATTO_OWNER_ROLE_PATH))),
        secret_id_path=Path(os.getenv(DATTO_OWNER_SECRET_ENV, str(DATTO_OWNER_SECRET_PATH))),
        # Use the already deployed read/write execution AppRole and its
        # existing single-secret allowlist; no new key or credential path.
        mappings={DATTO_OWNER_LOGICAL_SECRET: DATTO_OWNER_KV_PATH},
        allowed_fields={DATTO_OWNER_LOGICAL_SECRET: DEFAULT_FIELDS[DATTO_OWNER_LOGICAL_SECRET]},
    )
    connector = DattoRmmOwnerOpenAPIConnector(
        secrets=secrets, transport=transport, audit=audit,
        owner_authority=verifier.connector_authority,
        operation_authority=verifier.operation_authority,
    )
    return GovernedConnectorCapabilityInvoker(
        connectors={PROVIDER_ID: connector},
        provider_capability_map={(PROVIDER_ID, CAPABILITY): PROVIDER_CAPABILITY},
        default_maximum_execution_seconds=60.0,
    )


def register_invoker(*, invokers: CapabilityInvokerRegistry, invoker: Any) -> None:
    invokers.register(CAPABILITY, invoker)
