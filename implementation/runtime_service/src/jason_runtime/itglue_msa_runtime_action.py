"""Dormant canonical J-102 MSA client-mapping action.

The existing Central Orchestrator owns authority, immutable plans and one-shot
mutation claims. This internal boundary action reuses the existing signed Teams
receipt and client-boundary repository; it cannot open a generic provider-write
route or run in the separate read-only Grafana sidecar.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from kernel.capabilities import (
    CapabilityLifecycle, CapabilityRegistryService, IdempotencyBehavior,
)
from kernel.execution_providers import (
    ExecutionProvider, ExecutionProviderRegistryService,
    ProviderApproval, ProviderFeatures, ProviderHealth, ProviderLifecycle,
    ProviderLimits, ProviderStewardship, ProviderType,
)
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.provider_mutation_capability_catalog import _mutation_capability
from orchestrator.service import InvocationResult

from .itglue_msa_mapping import GovernedMsaMapping, MsaPolicy
from .itglue_msa_catalog import build_existing_itglue_msa_catalog
from .itglue_msa_audit import CanonicalMsaAudit
from .itglue_msa_plan_approval import CanonicalMsaTeamsPlanApproval

CAPABILITY = "documentation.organization.mapping.create"
PROVIDER = "jason_itglue_msa_boundary"
PROFILE_ENV = "JASON_ITGLUE_MSA_MAPPING_RUNTIME_PROFILE"
PROFILE = "teams-exact-boundary-v1"
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def mapping_runtime_enabled() -> bool:
    profile = os.getenv(PROFILE_ENV, "").strip()
    if not profile:
        return False
    if profile != PROFILE:
        raise PermissionError("MSA_MAPPING_EXACT_RUNTIME_PROFILE_REQUIRED")
    return True


def register_msa_mapping_foundation(*, capabilities: CapabilityRegistryService,
                                    providers: ExecutionProviderRegistryService,
                                    now: datetime) -> bool:
    """Register source metadata; promote only under the exact separate profile.

    Registering a dormant create capability cannot authorize a mapping or
    implicit client access. Production Release Manager must approve activation.
    """
    enabled = mapping_runtime_enabled()
    original = _mutation_capability(
        now=now, capability_name=CAPABILITY,
        display_name="Jason: exact MSA client to IT Glue organization mapping",
        business_purpose="Apply an exact approved MSA-only one-to-one IT Glue boundary.",
        resource_types="documentation_organization_mapping",
        operation="create",
        idempotency_behavior=IdempotencyBehavior.NON_IDEMPOTENT,
    )
    metadata = dict(original.metadata)
    metadata.update({
        "provider_neutral": "true",
        "pilot_provider": "it_glue",
        "resource_types": "documentation_organization_mapping",
        "operation": "create",
        "mcp_action_enabled": "true",
        "mcp_tool_name": "execute_governed_capability",
        "activation_state": "source_only_disabled_by_default",
        "requires_canonical_signed_teams_plan": "true",
        "single_client_exact_scope": "true",
        "pilot_provider": PROVIDER,
        "provider_native_impersonation_required": "false",
        "requester_provider_profile_is_maximum_authority": "false",
    })
    definition = replace(original, metadata=metadata)
    capabilities.register(definition)
    provider = ExecutionProvider(
        provider_id=PROVIDER,
        display_name="Canonical Jason IT Glue Client Boundary Writer",
        provider_type=ProviderType.DETERMINISTIC,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=frozenset({CAPABILITY}),
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(maximum_concurrent_executions=1,
            maximum_requests_per_minute=5, maximum_execution_seconds=60),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification="Governed exact MSA mapping without changing IT Glue data.",
            review_interval_days=30, last_reviewed_at=now,
            retirement_criteria=(
                "Canonical Teams approval or current native MSA/PSA link unavailable.",
                "Current protected production release authorization revoked.",
            ),
            operational_owner="AOT IT Operations", approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "resource_authority": "documentation",
            "client_isolation_required": "true",
            "write_capability": "true",
            "provider_neutral": "true",
            "activation_state": "source_only_disabled_by_default",
        },
    )
    providers.register(provider)
    if not enabled:
        return False
    registered = capabilities.get(capability_name=CAPABILITY, version="1.0")
    if (registered.lifecycle_status is not CapabilityLifecycle.BUILDING
            or not registered.approval.required
            or not registered.client_isolation_required
            or registered.maximum_attempts != 1):
        raise PermissionError("MSA_MAPPING_J102_AUTHORITY_CONTRACT_CHANGED")
    capabilities.set_lifecycle(
        capability_name=CAPABILITY, version="1.0",
        lifecycle_status=CapabilityLifecycle.ACTIVE,
    )
    providers.set_approval(
        provider_id=PROVIDER, approval_status=ProviderApproval.APPROVED)
    providers.set_health(provider_id=PROVIDER, health_status=ProviderHealth.HEALTHY)
    providers.set_lifecycle(
        provider_id=PROVIDER, lifecycle_status=ProviderLifecycle.AVAILABLE)
    return True


@dataclass(frozen=True)
class GovernedMsaBoundaryInvoker:
    """One consumed JKD step, two source reads, one canonical boundary insert."""

    mapping: GovernedMsaMapping
    signed_plan: CanonicalMsaTeamsPlanApproval
    execution_ledger: SQLiteGovernedExecutionLedger

    def _snapshot(self, request, resolution) -> tuple[dict, str, str]:
        if (not mapping_runtime_enabled()
                or request.capability_name != CAPABILITY
                or resolution.capability_name != CAPABILITY
                or resolution.selected_provider_id != PROVIDER
                or request.organization_id != self.signed_plan.organization_id
                or request.principal_id != self.signed_plan.requester_service_identity_id
                or request.client_id is None
                or request.requester_kind != "service"
                or request.orchestration_mode is not OrchestrationMode.EXECUTE
                or request.requested_mode != "deterministic"
                or request.permission_mode != "execute"
                or request.authority_allowed is not True
                or request.approval_present is not True
                or not request.authority_context_id
                or set(request.arguments) != {
                    "company_id", "itglue_org_id", "scope_sha256",
                }):
            raise PermissionError("MSA_MAPPING_CANONICAL_J102_REQUEST_REQUIRED")
        fields = request.arguments
        company_id, itglue_id = fields["company_id"], fields["itglue_org_id"]
        digest = fields["scope_sha256"]
        if (type(company_id) is not int or company_id < 1
                or type(itglue_id) is not int or itglue_id < 1
                or str(company_id) != request.client_id
                or not isinstance(digest, str)
                or _DIGEST.fullmatch(digest) is None):
            raise PermissionError("MSA_MAPPING_CLIENT_OR_SCOPE_INVALID")
        parent, fingerprint = self.execution_ledger.require_original_approved_plan(request)
        decision = self.signed_plan.grants.decision_receipt(parent)
        if decision is None or decision["plan_fingerprint"] != fingerprint:
            raise PermissionError("MSA_MAPPING_REVIEWED_PARENT_FINGERPRINT_CHANGED")
        source, fresh_digest = self.mapping.exact_source_scope(
            actor=self.signed_plan.owner_grafana_login,
            company_id=company_id, itglue_org_id=itglue_id,
        )
        if fresh_digest != digest:
            raise PermissionError("MSA_MAPPING_PROVIDER_EVIDENCE_CHANGED")
        if self.signed_plan.approved(
                actor=self.signed_plan.owner_grafana_login,
                approval_reference=parent, scope_sha256=digest,
                company_id=company_id, itglue_org_id=itglue_id) is not True:
            raise PermissionError("MSA_MAPPING_SIGNED_EXACT_TEAMS_PLAN_REQUIRED")
        return source, fresh_digest, parent

    def _plan(self, request, resolution):
        company_id = request.arguments["company_id"]
        org_id = request.arguments["itglue_org_id"]
        return ExecutionPlan(
            principal_id=request.principal_id,
            organization_id=request.organization_id,
            client_id=request.client_id,
            canonical_capability=CAPABILITY,
            selected_provider_id=resolution.selected_provider_id,
            provider_capability="jason.client_boundary.it_glue.create",
            action_method="LOCAL_CANONICAL_BOUNDARY",
            resource_type="documentation_organization_mapping",
            resource_identifier=f"client:{company_id}:it_glue:{org_id}",
            normalized_path=f"/client-boundaries/it_glue/{company_id}/{org_id}",
            normalized_payload={
                "company_id": company_id, "itglue_org_id": org_id,
                "scope_sha256": request.arguments["scope_sha256"],
            },
        )

    def prepare_execution_plan(self, *, request, resolution):
        self._snapshot(request, resolution)
        return PreparedExecutionPlan(plan=self._plan(request, resolution))

    def invoke_execution_plan(self, *, request, resolution, prepared):
        if not isinstance(prepared, PreparedExecutionPlan):
            raise PermissionError("MSA_MAPPING_PREPARED_PLAN_REQUIRED")
        self._snapshot(request, resolution)
        expected = self._plan(request, resolution)
        if expected.fingerprint != prepared.plan.fingerprint:
            raise PermissionError("MSA_MAPPING_EXECUTION_PLAN_CHANGED")
        self.execution_ledger.verify_execution_plan(request, expected)
        source, digest, parent = self._snapshot(request, resolution)
        reviewed = self.mapping.preview(
            actor=self.signed_plan.owner_grafana_login,
            company_id=source["company_id"],
            itglue_org_id=source["itglue_org_id"],
        )
        if reviewed["scope_sha256"] != digest:
            raise PermissionError("MSA_MAPPING_PROVIDER_REVIEW_DRIFT")
        result = self.mapping.confirm(
            actor=self.signed_plan.owner_grafana_login,
            review_token=reviewed["review_token"],
            scope_sha256=digest,
            confirmation=reviewed["required_confirmation"],
            approval_reference=parent,
        )
        return InvocationResult(output={
            "status": result["status"],
            "boundary_id": result["boundary_id"],
            "company_id": source["company_id"],
            "itglue_org_id": source["itglue_org_id"],
            "approval_id": parent,
            "provider_readback": "forward_and_reverse_validated",
        }, attempts=1)

    def invoke(self, *, request, resolution):
        # Even an accidentally direct call to the invoker cannot bypass
        # J-102 consumption, double preparation or exact signed plan.
        raise PermissionError("MSA_MAPPING_GOVERNED_J102_EXECUTION_PLAN_REQUIRED")


def build_msa_mapping_runtime_invoker(
    *, handler, identities, boundaries, execution_ledger,
    openbao_url: str, transport, connector_audit,
    orchestration_events_db: Path, now=None,
) -> GovernedMsaBoundaryInvoker | None:
    """Source-only optional activation via already composed Teams and J-102.

    Neither the Grafana sidecar nor a service token has access to this
    privileged builder. A root-reviewed runtime release alone can opt in;
    it reuses the existing signed Teams approval repository and plan ledger.
    """
    if not mapping_runtime_enabled():
        return None
    if handler is None or not getattr(handler, "service", None):
        raise PermissionError("MSA_MAPPING_CANONICAL_TEAMS_RUNTIME_REQUIRED")
    if (getattr(handler, "requests", None) is None
            or getattr(handler.service, "ledger", None) is None
            or getattr(handler.service, "teams_flow", None) is None):
        raise PermissionError("MSA_MAPPING_SIGNED_PLAN_STORES_REQUIRED")
    from .universal_teams_approval import UniversalTeamsApprovalInteractionFlow
    if not isinstance(handler, UniversalTeamsApprovalInteractionFlow):
        raise PermissionError("MSA_MAPPING_EXISTING_VERIFIED_TEAMS_HANDLER_REQUIRED")
    principal_id = os.getenv("JASON_ITGLUE_MSA_OWNER_IDENTITY_ID", "").strip()
    requester_id = os.getenv("JASON_ITGLUE_MSA_REQUESTER_SERVICE_IDENTITY_ID", "").strip()
    login = os.getenv("JASON_ITGLUE_MSA_OWNER_GRAFANA_LOGIN", "").strip()
    reader_identity = os.getenv("JASON_ITGLUE_MSA_READER_PRINCIPAL_ID", "").strip()
    policy_file = os.getenv("JASON_ITGLUE_MSA_POLICY_FILE", "").strip()
    if not all((principal_id, requester_id, login, reader_identity, policy_file)):
        raise PermissionError("MSA_MAPPING_EXACT_RELEASE_IDENTITY_CONFIG_REQUIRED")
    owner = identities.get(principal_id)
    if (owner is None or getattr(owner, "status", None) != "active"
            or getattr(owner, "identity_type", None) != "human"
            or getattr(owner, "organization_id", None) != "aot"):
        raise PermissionError("MSA_MAPPING_CURRENT_OWNER_IDENTITY_UNVERIFIED")
    workload = identities.get(requester_id)
    if (workload is None or getattr(workload, "status", None) != "active"
            or getattr(workload, "identity_type", None) != "service"
            or getattr(workload, "organization_id", None) != "aot"
            or requester_id == principal_id):
        raise PermissionError("MSA_MAPPING_SEPARATE_SERVICE_IDENTITY_UNVERIFIED")
    path = Path(policy_file)
    if (not path.is_absolute() or path.is_symlink() or not path.is_file()
            or path.stat().st_size > 16384):
        raise PermissionError("MSA_MAPPING_APPROVED_POLICY_FILE_REQUIRED")
    try:
        doc = json.loads(path.read_text())
        if (not isinstance(doc, dict)
                or doc.get("mapping_profile") != "manual-msa-reviewed-v1"
                or doc.get("default_write_enabled") is not False
                or doc.get("schema_version") != "1.0"
                or not isinstance(doc.get("eligible_contract_policy"), dict)):
            raise ValueError("unreviewed MSA mapping policy")
        policy = MsaPolicy.from_mapping(doc["eligible_contract_policy"])
    except (OSError, ValueError) as exc:
        raise PermissionError("MSA_MAPPING_POLICY_UNVERIFIED") from exc
    catalog = build_existing_itglue_msa_catalog(
        openbao_url=openbao_url, transport=transport,
        audit=connector_audit, policy=policy,
        reader_identity=reader_identity,
    )
    receipts = handler.service.teams_flow.approval_service.repository
    signed_plan = CanonicalMsaTeamsPlanApproval(
        approvals=receipts, requests=handler.requests,
        grants=handler.service.ledger,
        owner_identity_id=principal_id,
        requester_service_identity_id=requester_id,
        owner_grafana_login=login,
        now=now if now is not None else lambda: datetime.now(timezone.utc),
    )
    mapping_audit = CanonicalMsaAudit(orchestration_events_db)
    mapping = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries, audit=mapping_audit,
        approval=signed_plan, policy=policy,
        now=now,
    )
    return GovernedMsaBoundaryInvoker(
        mapping=mapping, signed_plan=signed_plan,
        execution_ledger=execution_ledger,
    )


@dataclass(frozen=True)
class GovernedMsaPlanRequester:
    """Submit one provider-reviewed exact action to Jason's existing Teams issuer.

    Only a trusted in-process Jason service actor may hold this object. It is
    not a Grafana/HTTP handler or a new approval engine. The universal issuer
    independently verifies active service identity, JKD grants, one-client
    exact request allowlist, approved capability/risk and Teams approvers.
    """

    mapping: GovernedMsaMapping
    signed_plan: CanonicalMsaTeamsPlanApproval
    issuer: object

    def request_exact_match(self, *, company_id: int,
                            itglue_org_id: int) -> dict:
        if not mapping_runtime_enabled():
            raise PermissionError("MSA_MAPPING_APPROVAL_ISSUANCE_NOT_ACTIVE")
        scope, digest = self.mapping.exact_source_scope(
            actor=self.signed_plan.owner_grafana_login,
            company_id=company_id, itglue_org_id=itglue_org_id,
        )
        if scope.get("credit_hold_independently_verified") is not True:
            raise PermissionError("MSA_MAPPING_LIVE_ACCOUNT_STATUS_NOT_VERIFIED")
        principal_id = self.signed_plan.requester_service_identity_id
        organization_id = self.signed_plan.organization_id
        request = OrchestrationRequest(
            execution_id="msa-boundary-" + uuid4().hex,
            correlation_id="msa-plan-" + uuid4().hex,
            principal_id=principal_id,
            organization_id=organization_id,
            capability_name=CAPABILITY,
            capability_version=None,
            requested_mode="deterministic",
            orchestration_mode=OrchestrationMode.EXECUTE,
            authority_allowed=False,
            approval_present=False,
            risk="high",
            data_handling=DataHandlingPolicy(
                "internal", False, retention_allowed=True),
            budget=ExecutionBudget(Decimal("0"), maximum_attempts=1),
            arguments={
                "company_id": scope["company_id"],
                "itglue_org_id": scope["itglue_org_id"],
                "scope_sha256": digest,
            },
            client_id=str(scope["company_id"]),
            requester_kind="service",
            permission_mode="execute",
        )
        result = self.issuer.submit_service_plan(
            requests=(request,),
            principal=AutonomousPrincipal(
                principal_id, organization_id),
            title="IT Glue MSA organization mapping — exact Owner review",
            summary=(
                "Authorize Jason service identity to link Autotask company "
                + str(scope["company_id"]) + " to IT Glue organization "
                + str(scope["itglue_org_id"]) + " only if source status, "
                "MSA contract and native PSA association still match "
                + digest + ". One local client-boundary write; no vendor "
                "record modification or user account privilege change."
            ),
            production=True,
            ttl_seconds=1800,
        )
        if not isinstance(result, dict) or result.get("status") != "awaiting_approval":
            raise RuntimeError("MSA_MAPPING_CANONICAL_TEAMS_APPROVAL_NOT_QUEUED")
        return {
            "status": "awaiting_approval",
            "approval_id": result.get("approval_id"),
            "company_id": scope["company_id"],
            "itglue_org_id": scope["itglue_org_id"],
            "scope_sha256": digest,
            "teams_delivery": result.get("delivered") is True,
        }


def register_msa_mapping_invoker(*, invokers: CapabilityInvokerRegistry,
                                 invoker: GovernedMsaBoundaryInvoker):
    if not mapping_runtime_enabled():
        raise PermissionError("MSA_MAPPING_RUNTIME_NOT_ENABLED")
    invokers.register(CAPABILITY, invoker)
