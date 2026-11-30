"""One original Owner plan can recover a mixed grant and JSON administrative flow."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json
from types import SimpleNamespace

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from kernel.identity_authority import AuthorityGrant, PermissionMode
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest, OrchestrationResult, OrchestrationStatus, ExecutionStage
from orchestrator.service import ProviderOutcomeIndeterminate
from jason_runtime.authority_grant_actions import (
    CREATE, REVOKE, PROVIDER as GRANT_PROVIDER, AuthorityGrantInvoker,
    register_actions as register_grants, validate_policy as validate_grants)
from jason_runtime.json_playbook_admin import CAPABILITY, PROVIDER as JSON_PROVIDER
from jason_runtime.registry_approval_policy import contract_token
from jason_runtime.composition import _bind_local_action_recovery
from test_authority_grant_actions import grant_policy, Providers
from test_json_playbook_admin import environment, approve, PLAYBOOK, VERSION, NOW


def test_mixed_original_signed_plan_and_both_historical_handlers_preserve_exact_claims(tmp_path):
    env = environment(tmp_path)
    grant_enrollment = validate_grants(grant_policy())
    register_grants(capabilities=env.capabilities, providers=Providers(), now=NOW, policy=grant_enrollment)
    for action in (CREATE, REVOKE):
        for actor in ("worker", "approver-a"):
            env.grants.put(AuthorityGrant(action + ":" + actor, actor, action, "org", None,
                PermissionMode.EXECUTE, approval_required=actor == "worker"))
    policy = json.loads(env.policy.read_text())
    org = policy["organizations"]["org"]
    org["routes"].append({"id": "finite-authority", "approval_classes": ["owner"], "risk_levels": ["critical"],
        "data_classifications": ["internal"], "permission_modes": ["execute"], "requester_kinds": ["service"],
        "registry_metadata": {"resource_types": ["authority_grant"], "operation": ["create", "revoke"],
                              "authority_enrollment": ["true"]}})
    org["service_requesters"]["worker"]["route_ids"].append("finite-authority")
    env.policy.write_text(json.dumps(policy))
    grant_invoker = AuthorityGrantInvoker(lambda: env.handler, env.authority, env.capabilities,
        env.execution_ledger, policy_loader=lambda: grant_enrollment,
        owner_loader=lambda: env.owner, clock=lambda: env.now)
    routed = {CREATE: grant_invoker, REVOKE: grant_invoker, CAPABILITY: env.invoker}
    _bind_local_action_recovery(env.handler.plan_runner, routed)
    grant_args = {"subject_id": "worker", "capability": "service.ticket.search", "client_id": "10",
        "permission": "observe", "approval_required": False, "effective_from": NOW.isoformat(),
        "effective_until": (NOW + timedelta(minutes=30)).isoformat(),
        "target_contract": contract_token(env.capabilities.get_current(
            capability_name="service.ticket.search", allow_pilot=False)),
        "enrollment_policy_sha256": grant_enrollment.digest}
    json_args = env.workflow._material("promote", PLAYBOOK, VERSION)
    requests = []
    for index, (capability, arguments) in enumerate(((CREATE, grant_args), (CAPABILITY, json_args))):
        identifier = "private-mixed-step-" + str(index)
        request = OrchestrationRequest(execution_id=identifier, correlation_id=identifier,
            principal_id="worker", organization_id="org", capability_name=capability, capability_version="1.0.0",
            requested_mode="deterministic", orchestration_mode=OrchestrationMode.EXECUTE,
            authority_allowed=False, approval_present=False, risk="critical",
            data_handling=DataHandlingPolicy("internal", False, retention_allowed=True),
            budget=ExecutionBudget(Decimal("0"), maximum_attempts=1), arguments=arguments,
            client_id=None, requester_kind="service", permission_mode="execute", idempotency_key=identifier)
        routed[capability]._candidate(request)
        requests.append(request)
    assert env.handler.plan_runner.readonly_recovery_selector(tuple(requests))
    issued = env.handler.issuer.submit_service_plan(requests=tuple(requests),
        principal=AutonomousPrincipal("worker", "org"), title="Review exact mixed test plan",
        summary="Finite client read grant and exact version-wide JSON promotion; all parameters are displayed.",
        production=True, ttl_seconds=1800)
    calls = []
    def execute(request):
        calls.append(request)
        invoker = routed[request.capability_name]
        provider = GRANT_PROVIDER if request.capability_name == CREATE else JSON_PROVIDER
        resolution = SimpleNamespace(selected_provider_id=provider)
        prepared = invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        result = invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        if request.capability_name == CAPABILITY:
            raise ProviderOutcomeIndeterminate("private interruption after second committed effect")
        returned = OrchestrationResult(request.execution_id, request.correlation_id, request.capability_name,
            OrchestrationStatus.SUCCEEDED, ExecutionStage.COMPLETED, ("VERIFIED",), None,
            output=result.output, attempts=1, provider_id=provider)
        env.execution_ledger.complete(request, returned)
        return returned
    env.executor.execute = execute
    approve(env, issued)
    progress = env.handler.requests.progress(issued["approval_id"])
    assert progress["state"] == "indeterminate" and progress["completed_steps"] == 1, progress
    env.now = NOW + timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("expired mixed plan redispatched"))
    restarted = replace(env.handler.plan_runner)
    restarted._next_due = restarted._next_native_receipt_due = restarted._next_readonly_receipt_due = None
    assert restarted.tick()
    progress = env.handler.requests.progress(issued["approval_id"])
    assert progress["state"] == "completed" and progress["completed_steps"] == 2, progress
    assert len(calls) == 2 and len(env.delivery.requests) == 1
    receipts = [restarted.historical_readonly_receipt(request) for request in calls]
    assert {receipt.parent_approval_id for receipt in receipts} == {issued["approval_id"]}
    assert {receipt.child_approval_id for receipt in receipts} == {request.approval_id for request in calls}
    assert len({receipt.execution_plan_fingerprint for receipt in receipts}) == 2
    promotion, = env.promotions.list_all()
    assert promotion.expires_at == NOW + timedelta(minutes=30)
    assert env.json_registry.active(PLAYBOOK) is None
