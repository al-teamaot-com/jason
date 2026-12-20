"""Create-only provider mapping action using Jason's existing signed plan verifier.

The independently reviewed composition provides an exact admitted scope, a
live governed provider-proof port, and the existing boundary repository. This
module has no grant, policy writer, or deployment hook.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Callable

from kernel.capabilities import CapabilityApproval, CapabilityLifecycle, CapabilityRisk
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from kernel.client_boundaries.contracts import BoundaryStatus, TransactionStatus
from kernel.client_boundaries.enrollment import WholeOrganizationMapping, stage_verified_mapping
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.service import InvocationResult, ProviderOutcomeIndeterminate
from .signed_owner_plan_context import SignedOwnerPlanContext
from .autonomous_repair_deployment import _apply_capability, _provider


CAPABILITY = "client.boundary.create"
PROVIDER = "jason_client_boundary_store"


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def register_action(*, capabilities, providers, now, admitted_scope):
    """Register dormant source only after the independent composition admits it.

    Registration creates no grant, approval route or live provider proof.
    """
    if admitted_scope is None:
        return False
    if type(admitted_scope) is not WholeOrganizationMapping:
        raise PermissionError("exact independent mapping admission required")
    if (CAPABILITY in {c.capability_name for c in capabilities.list_all()}
            or PROVIDER in {p.provider_id for p in providers.list_all()}):
        raise PermissionError("boundary action registration overlaps existing registry")
    prototype = _apply_capability(now)
    capabilities.register(replace(prototype, capability_name=CAPABILITY, version="1.0.0",
        display_name="Create exact validated client boundary",
        lifecycle_status=CapabilityLifecycle.ACTIVE, risk_level=CapabilityRisk.CRITICAL,
        business_purpose="Create one independently verified whole-organization provider mapping.",
        approval=CapabilityApproval(required=True, approver_classes=("owner",)),
        timeout_seconds=60, maximum_attempts=1, idempotency_key_required=True,
        input_schema_reference="schema://jason/client-boundary/exact/1.0",
        output_schema_reference="schema://jason/client-boundary/readback/1.0",
        failure_behavior="Deny missing original signed Owner decision, changed proof or existing mapping.",
        evidence=replace(prototype.evidence,
            requirements=("original signed Owner Teams decision", "independent live provider proof", "consumed exact plan"),
            verification_requirements=("atomic create-only onboarding", "independent forward/reverse readback")),
        metadata={"provider_neutral": "true", "read_only": "false", "write_capability": "true",
                  "resource_types": "client_boundary", "operation": "create",
                  "mcp_action_enabled": "false", "boundary_enrollment": "true"}))
    prototype_provider = _provider(now)
    providers.register(replace(prototype_provider, provider_id=PROVIDER,
        display_name="Jason exact client boundary store", lifecycle_status=ProviderLifecycle.AVAILABLE,
        health_status=ProviderHealth.HEALTHY, approval_status=ProviderApproval.APPROVED,
        capabilities=frozenset({CAPABILITY}),
        limits=replace(prototype_provider.limits, maximum_execution_seconds=60)))
    return True


@dataclass(frozen=True)
class BoundaryEnrollmentInvoker:
    # These ports are supplied by reviewed service composition, never by request
    # arguments. No default policy, direct provider access, or writable store.
    handler: Callable
    authority: object
    execution_ledger: object
    owner_loader: Callable
    admitted_scope: Callable[[], WholeOrganizationMapping | None]
    verify_live_mapping: Callable[[WholeOrganizationMapping], WholeOrganizationMapping]
    open_reader: Callable
    open_writer: Callable
    admitted_policy_digest: Callable[[], str | None]
    clock: Callable = lambda: datetime.now(timezone.utc)

    def scope_arguments(self, scope):
        digest = self.admitted_policy_digest()
        if (type(digest) is not str or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)):
            raise PermissionError("independently admitted policy digest required")
        return {**asdict(scope), "enrollment_policy_sha256": digest}

    def _scope(self, request):
        scope = self.admitted_scope()
        owner = self.owner_loader()
        if (type(scope) is not WholeOrganizationMapping or not owner.enabled
                or request.organization_id != owner.organization
                or request.capability_name != CAPABILITY or request.capability_version != "1.0.0"
                or request.client_id is not None or request.requester_kind != "service"
                or request.permission_mode != "execute" or request.risk != "critical"
                or dict(request.arguments) != self.scope_arguments(scope)):
            raise PermissionError("exact independently admitted client boundary scope required")
        return scope

    def _context(self, request, *, historical=False):
        return SignedOwnerPlanContext(handler=self.handler, authority=self.authority,
            execution_ledger=self.execution_ledger, owner_loader=self.owner_loader,
            clock=self.clock).verify(request, historical=historical)

    def _plan(self, request, scope):
        material = dict(request.arguments)
        key = _digest(material)
        return ExecutionPlan(principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=None, canonical_capability=CAPABILITY, selected_provider_id=PROVIDER,
            provider_capability=CAPABILITY, action_method="LOCAL_BOUNDARY_STORE",
            resource_type="client_boundary", resource_identifier=key,
            normalized_path="/client-boundaries/" + key, normalized_payload=material)

    def _verify_provider(self, scope):
        if self.verify_live_mapping(scope) != scope:
            raise PermissionError("independent current provider/client proof does not match approved scope")

    def prepare_execution_plan(self, *, request, resolution):
        if resolution.selected_provider_id != PROVIDER:
            raise PermissionError("unregistered client boundary provider")
        scope = self._scope(request)
        self._context(request)
        self._verify_provider(scope)
        return PreparedExecutionPlan(self._plan(request, scope))

    @staticmethod
    def _correlation(request, parent, accepted):
        # This digest binds audit/readback to the *already verified* original
        # approved plan and child, never substitutes for signed authorization.
        return "boundary-enrollment-" + _digest({"parent": parent,
            "child": request.approval_id, "execution": request.execution_id,
            "authentication_evidence": accepted.authentication_evidence_hash})

    def _readback(self, scope, correlation, *, permit_absent=False):
        with self.open_reader() as (boundaries, transactions):
            history = boundaries.list_mapping_history(client_id=scope.client_id, provider=scope.provider,
                external_tenant_id=scope.external_tenant_id)
            boundary = boundaries.find_active_for_client(client_id=scope.client_id, provider=scope.provider)
            reverse = boundaries.find_active_for_external_tenant(provider=scope.provider,
                external_tenant_id=scope.external_tenant_id)
            if not history and boundary is None and reverse is None and permit_absent:
                return None
            if (boundary is None or history != (boundary,) or boundary != reverse or boundary.status is not BoundaryStatus.VALIDATED
                    or boundary.external_scope_ids or boundary.offboarded_at is not None
                    or boundary.last_error_code is not None or boundary.validated_at is None
                    or any(getattr(boundary, key) != value for key, value in asdict(scope).items())):
                raise ProviderOutcomeIndeterminate("exact forward/reverse boundary readback failed")
            transaction = transactions.get(boundary.consent_transaction_id)
            if (transaction is None or transaction.status is not TransactionStatus.COMPLETED
                    or transaction.correlation_id != correlation or transaction.completed_at is None
                    or any(getattr(transaction, key) != value for key, value in asdict(scope).items())):
                raise ProviderOutcomeIndeterminate("boundary is not bound to the original approved enrollment")
        return {"status": "verified", "boundary_id": boundary.id, "client_id": scope.client_id,
                "provider": scope.provider, "external_tenant_id": scope.external_tenant_id,
                "approval_correlation": correlation, "forward_reverse_match": True}

    def invoke_execution_plan(self, *, request, resolution, prepared):
        expected = self.prepare_execution_plan(request=request, resolution=resolution)
        if prepared.plan.fingerprint != expected.plan.fingerprint:
            raise PermissionError("prepared boundary enrollment changed")
        self.execution_ledger.verify_execution_plan(request, expected.plan)
        scope = self._scope(request)
        parent, accepted = self._context(request)
        correlation = self._correlation(request, parent, accepted)
        if (prior := self._readback(scope, correlation, permit_absent=True)) is not None:
            return InvocationResult(output={**prior, "idempotent": True}, attempts=1)
        # Current identity and policy are rechecked immediately before opening
        # the existing writer. Conflicts (including history) are checked again
        # atomically inside the repository; never overwrite or adopt old rows.
        self._verify_provider(scope)
        parent, accepted = self._context(request)
        if self._scope(request) != scope or self._correlation(request, parent, accepted) != correlation:
            raise PermissionError("approved enrollment context changed")
        staged = stage_verified_mapping(scope, correlation_id=correlation, now=self.clock())
        with self.open_writer() as boundaries:
            boundaries.commit_create_only(staged.boundary, staged.transaction)
        return InvocationResult(output={**self._readback(scope, correlation), "idempotent": False}, attempts=1)

    def readback(self, request):
        scope = self._scope(request)
        parent, accepted = self._context(request)
        self.execution_ledger.verify_execution_plan(request, self._plan(request, scope))
        return self._readback(scope, self._correlation(request, parent, accepted))

    def historical_receipt(self, request):
        from .universal_plan_continuation import HistoricalReadOnlyReceipt
        parent, accepted = self._context(request, historical=True)
        scope = self._scope(request)
        plan = self._plan(request, scope)
        evidence = self.execution_ledger.evidence(request.approval_id)
        proposal = self.handler().proposals.require(parent)
        if (evidence.get("execution_id") != request.execution_id
                or evidence.get("correlation_id") != request.correlation_id
                or evidence.get("execution_plan_fingerprint") != plan.fingerprint
                or json.loads(evidence.get("execution_plan_json") or "{}") != plan.canonical_material()):
            raise PermissionError("historical boundary receipt lacks exact consumed concrete plan")
        try:
            output = self._readback(scope, self._correlation(request, parent, accepted))
        except ProviderOutcomeIndeterminate:
            return None
        return HistoricalReadOnlyReceipt(parent_approval_id=parent, child_approval_id=request.approval_id,
            execution_id=request.execution_id, plan_fingerprint=proposal.plan_fingerprint,
            execution_plan_fingerprint=plan.fingerprint, output=output)

    def invoke(self, **kwargs):
        raise PermissionError("canonical prepared consumed execution plan required")


@dataclass(frozen=True)
class BoundaryEnrollmentWorkflow:
    """Submit only the independently admitted mapping to the existing issuer."""
    issuer: object
    invoker: BoundaryEnrollmentInvoker
    principal: object

    def submit(self):
        from decimal import Decimal
        from uuid import uuid4
        from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
        from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
        scope = self.invoker.admitted_scope()
        if type(scope) is not WholeOrganizationMapping:
            raise PermissionError("client boundary action is not enrolled")
        request_id = "boundary-enrollment-" + uuid4().hex
        request = OrchestrationRequest(execution_id=request_id, correlation_id=request_id,
            principal_id=self.principal.principal_id, organization_id=self.principal.organization_id,
            capability_name=CAPABILITY, capability_version="1.0.0", requested_mode="deterministic",
            orchestration_mode=OrchestrationMode.EXECUTE, authority_allowed=False, approval_present=False,
            risk="critical", data_handling=DataHandlingPolicy("internal", False, retention_allowed=True),
            budget=ExecutionBudget(Decimal("0"), maximum_attempts=1), arguments=self.invoker.scope_arguments(scope),
            client_id=None, requester_kind="service", permission_mode="execute", idempotency_key=request_id)
        self.invoker._scope(request)
        self.invoker._verify_provider(scope)
        summary = (f"Create only: client {scope.client_id}, provider {scope.provider}, organization "
                   f"{scope.external_tenant_id}, domain {scope.primary_domain}, profile {scope.profile}, "
                   f"application {scope.application_id}. No replacement, prior-history activation, grants or scans.")
        if len(summary) > 1200:
            raise PermissionError("exact mapping exceeds shared approval card review size")
        policy = self.issuer.policy.for_organization(self.principal.organization_id)
        result = self.issuer.submit_service_plan(requests=(request,), principal=self.principal,
            title="Review create-only provider client boundary", summary=summary, production=True,
            ttl_seconds=min(900, policy["max_ttl_seconds"]))
        return {**result, "boundary_changed": False, "mapping": asdict(scope)}
