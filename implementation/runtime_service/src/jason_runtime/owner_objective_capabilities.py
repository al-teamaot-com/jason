"""Registered privileged actions, still subject to canonical and native gates."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import json
from typing import Callable
import re

from kernel.capabilities import CapabilityApproval, CapabilityLifecycle, CapabilityRisk
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.governed_execution_ledger import NATIVE_NO_EFFECT_REASONS
from orchestrator.service import InvocationResult, ProviderOutcomeIndeterminate
from .owner_objective_root_client import ObjectiveRootRequestDenied
from .native_approval_boundary import requires_native_enrollment
from .autonomous_repair_deployment import _apply_capability, _provider

RESTORE = "release.documentation.publisher.restore"
VERIFY = "release.documentation.publisher.verify"
CAPABILITIES = (RESTORE, VERIFY)
PROVIDER = "jason_owner_objective_root"


class NativeIndependentHandoffPending(ProviderOutcomeIndeterminate):
    """An original Root claim awaits its separately authenticated executor."""
    error_code = "NATIVE_INDEPENDENT_HANDOFF_PENDING"


def register_objective_actions(*, capabilities, providers, now):
    prototype = _apply_capability(now)
    for name in CAPABILITIES:
        capabilities.register(replace(prototype,
            capability_name=name, version="1.0.0",
            display_name=("Restore reviewed documentation publisher" if name == RESTORE
                          else "Verify scheduled documentation publisher"),
            lifecycle_status=CapabilityLifecycle.ACTIVE,
            business_purpose="Complete an exact signed Owner objective through the installed bounded Root executor.",
            risk_level=CapabilityRisk.CRITICAL,
            approval=CapabilityApproval(required=True, approver_classes=("owner",)),
            timeout_seconds=300, maximum_attempts=1,
            metadata={"provider_neutral": "true", "read_only": "false",
                      "write_capability": "true", "resource_types": "documentation_publisher",
                      "operation": name.rsplit(".", 1)[1], "mcp_action_enabled": "false"}))
    provider = _provider(now)
    providers.register(replace(provider, provider_id=PROVIDER,
        display_name="Jason governed objective Root executor",
        lifecycle_status=ProviderLifecycle.AVAILABLE,
        health_status=ProviderHealth.HEALTHY, approval_status=ProviderApproval.APPROVED,
        capabilities=frozenset(CAPABILITIES),
        limits=replace(provider.limits, maximum_execution_seconds=300)))


def register_native_objective_actions(*, capabilities, providers, now, contracts):
    """Register only reviewed native contracts supplied by installed composition.

    Root still validates the entire exact operation profile and original signed
    decision. This creates neither grants nor an approval; the canonical policy
    and identity authority must independently authorize every operation.
    """
    if not isinstance(contracts, tuple) or not 1 <= len(contracts) <= 32:
        raise PermissionError("reviewed native contracts required")
    names = {}
    for item in contracts:
        if (not isinstance(item, tuple) or len(item) != 2
                or not all(type(value) is str for value in item)):
            raise PermissionError("invalid native capability contract")
        name, version = item
        if (not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,10}", name)
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
                or name in names or name in (TEST_CAPABILITY, *CAPABILITIES)):
            raise PermissionError("invalid or overlapping native capability contract")
        names[name] = version
    if ({cap.capability_name for cap in capabilities.list_all()} & names.keys()
            or PROVIDER in {provider.provider_id for provider in providers.list_all()}):
        raise PermissionError("native registration overlaps existing capability or provider")
    prototype = _apply_capability(now)
    for name, version in names.items():
        capabilities.register(replace(prototype, capability_name=name, version=version,
            display_name=name, lifecycle_status=CapabilityLifecycle.ACTIVE,
            business_purpose="Execute a reviewed native operation through the existing Owner approval lifecycle.",
            risk_level=CapabilityRisk.CRITICAL,
            approval=CapabilityApproval(required=True, approver_classes=("owner",)),
            timeout_seconds=300, maximum_attempts=1, idempotency_key_required=True,
            input_schema_reference="schema://jason/native-objective/exact-profile/1.0",
            output_schema_reference="schema://jason/native-objective/verified-receipt/1.0",
            failure_behavior="Deny changed or unauthorized native material; require independent readback before retry.",
            evidence=replace(prototype.evidence, requirements=("exact reviewed native profile",
                "original authenticated Teams decision", "independent Root execution claim"),
                verification_requirements=("exact plan fingerprint", "native scope and manifest readback")),
            metadata={"native_objective": "true", "provider_neutral": "true",
                "read_only": "false", "write_capability": "true",
                "resource_types": "native_objective", "operation": name.rsplit(".", 1)[1],
                "mcp_action_enabled": "false"}))
    provider = _provider(now)
    providers.register(replace(provider, provider_id=PROVIDER,
        display_name="Jason governed objective Root executor",
        lifecycle_status=ProviderLifecycle.AVAILABLE, health_status=ProviderHealth.HEALTHY,
        approval_status=ProviderApproval.APPROVED, capabilities=frozenset(names),
        limits=replace(provider.limits, maximum_execution_seconds=300)))


@dataclass(frozen=True)
class ObjectiveRootInvoker:
    handler: Callable
    root_client: object
    execution_ledger: object
    native_registry: object | None = None

    def _context(self, request, *, historical_receipt=False):
        h = self.handler()
        evidence = self.execution_ledger.evidence(request.approval_id or "")
        if evidence is None or not evidence.get("parent_approval_id"):
            raise PermissionError("original plan reservation is required")
        if historical_receipt:
            if (self.native_registry is None or (evidence.get("state") not in ("consumed","succeeded") and
                         not (evidence.get("state")=="failed" and
                              evidence.get("failure_reason") in NATIVE_NO_EFFECT_REASONS))
                    or evidence.get("request_id") != request.execution_id
                    or evidence.get("execution_id") != request.execution_id
                    or evidence.get("idempotency_key") != request.idempotency_key):
                raise PermissionError("historical native receipt requires an existing consumed exact step")
        elif not request.authority_context_id or not request.authority_allowed:
            raise PermissionError("current JKD authority is required")
        parent_id = evidence["parent_approval_id"]
        proposal = h.proposals.require(parent_id)
        h.requests.verify_proposal(proposal)
        if evidence.get("approved_plan_fingerprint") != proposal.plan_fingerprint:
            raise PermissionError("execution reservation does not bind the original reviewed plan")
        steps = h.requests.steps(parent_id)
        indices = [i for i, step in enumerate(steps) if step.execution_id == request.execution_id]
        if len(indices) != 1:
            raise PermissionError("execution is not exactly one retained plan step")
        index = indices[0]
        original = steps[index]
        if self.native_registry is None:
            if request.capability_name not in CAPABILITIES or "native_profile_sha256" in request.arguments:
                raise PermissionError("unregistered legacy Root action")
        elif not requires_native_enrollment(steps, self.native_registry):
            raise PermissionError("unregistered native Root plan")
        if (request.capability_name != original.capability_name
                or request.capability_version != original.capability_version
                or request.requester_kind != original.requester_kind
                or request.permission_mode != original.permission_mode
                or request.risk != original.risk
                or request.principal_id != original.principal_id
                or request.organization_id != original.organization_id
                or request.client_id != original.client_id
                or dict(request.arguments) != dict(original.arguments)):
            raise PermissionError("Root invocation changed the reviewed request")
        accepted = h.service.teams_flow.approval_service.repository.accepted_decision(parent_id)
        if accepted is None or accepted.status != "approved":
            raise PermissionError("no canonical authenticated parent decision")
        signed = h.requests.transport_evidence(accepted.authentication_evidence_hash)
        if historical_receipt:
            plan=self._execution_plan(request,parent_id,index)
            if (evidence.get("execution_plan_fingerprint")!=plan.fingerprint
                    or json.loads(evidence.get("execution_plan_json") or "{}")!=plan.canonical_material()):
                raise PermissionError("historical native concrete plan changed")
        return parent_id, index, signed

    def prepare_execution_plan(self, *, request, resolution):
        parent, index, _ = self._context(request)
        if resolution.selected_provider_id != PROVIDER:
            raise PermissionError("Root step resolved to an unregistered provider")
        return PreparedExecutionPlan(self._execution_plan(request,parent,index))

    def _execution_plan(self,request,parent,index):
        return ExecutionPlan(
            principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=request.client_id, canonical_capability=request.capability_name,
            selected_provider_id=PROVIDER, provider_capability=request.capability_name,
            action_method="LOCAL_ROOT_QUEUE",
            resource_type=("native_objective" if self.native_registry is not None else "documentation_publisher"),
            resource_identifier=request.arguments["component_id"],
            normalized_path="/owner-objectives/" + parent + "/steps/" + str(index),
            normalized_payload=dict(request.arguments))

    def historical_receipt(self, request):
        """Read an existing verified result; this path never calls execute."""
        parent,index,signed=self._context(request,historical_receipt=True)
        try:
            result=self.root_client.call("receipt",approval_id=parent,
                                         step_index=index,signed_envelope=signed)
        except (ObjectiveRootRequestDenied,TimeoutError):
            return None
        self._verify_outcome(request,parent,index,result,historical=True)
        return result

    def invoke_execution_plan(self, *, request, resolution, prepared):
        expected = self.prepare_execution_plan(request=request, resolution=resolution)
        if prepared.plan.fingerprint != expected.plan.fingerprint:
            raise PermissionError("prepared Root execution material changed")
        parent, index, signed = self._context(request)
        try:
            result = self.root_client.call("execute", approval_id=parent,
                                         step_index=index, signed_envelope=signed)
        except (TimeoutError, PermissionError, OSError, ValueError) as exc:
            if isinstance(exc, ObjectiveRootRequestDenied) and exc.execution_state == "not_started":
                if exc.reason_code == "OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING":
                    raise NativeIndependentHandoffPending("independently authenticated Root handoff pending") from exc
                raise ProviderOutcomeIndeterminate("independent Root proof confirms no native action started") from exc
            try:
                result = self.root_client.call("readback", approval_id=parent,
                                             step_index=index, signed_envelope=signed)
            except (TimeoutError, PermissionError, OSError) as readback_error:
                raise ProviderOutcomeIndeterminate("native Root readback is required") from readback_error
        self._verify_outcome(request, parent, index, result)
        return InvocationResult(output=result, attempts=1)

    def readback(self, request):
        parent, index, signed = self._context(request)
        try:
            result = self.root_client.call("readback", approval_id=parent,
                                         step_index=index, signed_envelope=signed)
        except ObjectiveRootRequestDenied as exc:
            if exc.reason_code == "OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING":
                raise NativeIndependentHandoffPending("independently authenticated Root handoff pending") from exc
            if exc.execution_state != "not_started":
                raise ProviderOutcomeIndeterminate("native effect remains uncertain") from exc
            # A fresh Root-owned denial proves there is no native claim and no
            # effect was possible. Perform the first native execution under the
            # SAME canonical consumed claim and original human decision.
            try:
                result = self.root_client.call("execute", approval_id=parent,
                                             step_index=index, signed_envelope=signed)
            except ObjectiveRootRequestDenied as denied:
                if denied.reason_code == "OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING":
                    raise NativeIndependentHandoffPending("independently authenticated Root handoff pending") from denied
                raise
        self._verify_outcome(request, parent, index, result)
        return result

    def _verify_outcome(self, request, parent, index, result, *, historical=False):
        proposal = self.handler().proposals.require(parent)
        args = request.arguments
        no_effect = historical and result.get("status") == "verified_not_started"
        if no_effect:
            try:
                expires = datetime.fromisoformat(result["scope_expires_at"])
                observed = datetime.fromisoformat(result["verified_at"])
                native_terminal = "native_result_sha256" in result
                valid = (expires == proposal.scope.expires_at
                         and observed.tzinfo is not None
                         and (re.fullmatch(r"[0-9a-f]{64}", result["native_result_sha256"]) is not None
                              if native_terminal else observed >= expires)
                         and re.fullmatch(r"[0-9a-f]{64}",result["claim_id"]) is not None)
            except (ValueError, TypeError, KeyError, AttributeError):
                valid = False
            if not valid:
                raise ProviderOutcomeIndeterminate("exact native no-effect receipt is unavailable")
        rollback=historical and result.get("status")=="verified_rolled_back"
        if rollback:
            try:
                valid=(datetime.fromisoformat(result["verified_at"]).tzinfo is not None
                       and re.fullmatch(r"[0-9a-f]{64}",result["claim_id"]) is not None
                       and re.fullmatch(r"[0-9a-f]{64}",result["native_result_sha256"]) is not None)
            except (ValueError,TypeError,KeyError,AttributeError):
                valid=False
            if not valid:
                raise ProviderOutcomeIndeterminate("exact native rollback receipt is unavailable")
        if ((result.get("status") != "verified" and not no_effect and not rollback) or result.get("approval_id") != parent
                or result.get("plan_fingerprint") != proposal.plan_fingerprint
                or result.get("step_index") != index
                or any(result.get(key) != args[key] for key in
                       ("candidate_sha", "scope_sha256", "manifest_sha256"))):
            raise ProviderOutcomeIndeterminate("exact native Root readback is unavailable")

    def invoke(self, **kwargs):
        raise PermissionError("a prepared canonical execution plan is required")


TEST_CAPABILITY = "interaction.owner.acceptance.record"
TEST_PROVIDER = "jason_owner_objective_nonexecuting_test"


def register_nonexecuting_acceptance(*, capabilities, providers, now):
    prototype = _apply_capability(now)
    capabilities.register(replace(prototype,
        capability_name=TEST_CAPABILITY, version="1.0.0",
        display_name="Record nonexecuting Owner acceptance test",
        lifecycle_status=CapabilityLifecycle.ACTIVE,
        business_purpose="Verify a real Owner Deny decision without any possible production action.",
        risk_level=CapabilityRisk.LOW, approval=CapabilityApproval(required=True, approver_classes=("owner",)),
        timeout_seconds=5, maximum_attempts=1,
        metadata={"provider_neutral": "true", "read_only": "false",
                  "write_capability": "true", "resource_types": "owner_acceptance_test",
                  "operation": "record", "test_only": "true", "execution_permitted": "false"}))
    provider = _provider(now)
    providers.register(replace(provider, provider_id=TEST_PROVIDER,
        display_name="Jason nonexecuting acceptance recorder",
        lifecycle_status=ProviderLifecycle.AVAILABLE, health_status=ProviderHealth.HEALTHY,
        approval_status=ProviderApproval.APPROVED, capabilities=frozenset({TEST_CAPABILITY})))


class NonexecutingAcceptanceInvoker:
    def prepare_execution_plan(self, *, request, resolution):
        if (request.capability_name != TEST_CAPABILITY
                or resolution.selected_provider_id != TEST_PROVIDER
                or dict(request.arguments) != {"test_only": True, "execution_permitted": False}):
            raise PermissionError("only the exact nonexecuting acceptance case is permitted")
        return PreparedExecutionPlan(ExecutionPlan(
            principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=request.client_id, canonical_capability=TEST_CAPABILITY,
            selected_provider_id=TEST_PROVIDER, provider_capability=TEST_CAPABILITY,
            action_method="RECORD_TEST_ONLY", resource_type="owner_acceptance_test",
            resource_identifier="nonexecuting", normalized_path="/acceptance/nonexecuting",
            normalized_payload=dict(request.arguments)))

    def invoke_execution_plan(self, *, request, resolution, prepared):
        if prepared.plan.fingerprint != self.prepare_execution_plan(
                request=request, resolution=resolution).plan.fingerprint:
            raise PermissionError("nonexecuting test material changed")
        return InvocationResult(output={"test_only": True, "execution_permitted": False,
                                        "production_mutations": False}, attempts=1)

    def invoke(self, **kwargs):
        raise PermissionError("canonical execution preparation is required")
