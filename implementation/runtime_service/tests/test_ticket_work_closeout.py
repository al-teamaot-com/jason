"""Real signed approvals and canonical provider ledger, with isolated local stores.

Only external Autotask transport is substituted. No runtime composition, network,
production state, or live identity/approval is used.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import sqlite3

import pytest

from connectors.src.jason_connectors.approval_requests import ApprovalRequest
from decision_memory.resolution_memory import ResolutionCaseStatus
from decision_memory.resolution_service import ResolutionMemoryService
from decision_memory.resolution_sqlite import SQLiteResolutionMemoryStore
from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_policy import CostEstimator, DataHandlingPolicy, ExecutionBudget, ExecutionPolicyEngine, InMemoryPricingRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
    ProviderApproval, ProviderHealth, ProviderLifecycle,
)
from kernel.identity_authority import (
    AuthorityGrant, ExecutionContextValidator, PermissionMode, SQLiteIdentityAuthorityStore,
)
from kernel.resolution import GovernedCapabilityResolutionEngine
from orchestrator.approval_plan_scope import ApprovedPlanScope
from orchestrator.authority import JKD001OrchestrationContextEnforcer
from orchestrator.contracts import OrchestrationRequest, OrchestrationMode
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.provider_read_capability_catalog import (
    AUTOTASK_PROVIDER, SERVICE_TICKET_SEARCH, register_provider_read_foundation,
)
from orchestrator.service import CentralOrchestrator, InvocationResult
from orchestrator.teams_plan_grant_bridge import ServerOwnedPlanProposal
from orchestrator.teams_plan_request_repository import plan_fingerprint
from orchestrator.ticket_work_claim_store import TicketWorkClaimStore
from jason_runtime.ticket_work_closeout import TicketWorkCloseout, child_approval_id
from test_universal_plan_central_orchestrator import Audit
from test_universal_teams_approval_runtime import setup, rebuild, signed, click, NOW


CAPABILITY = "service.ticket.update"


class TicketProvider:
    def __init__(self):
        self.calls = []
        self.interrupt = False

    def prepare_execution_plan(self, *, request, resolution):
        return PreparedExecutionPlan(ExecutionPlan(
            principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=request.client_id, canonical_capability=request.capability_name,
            selected_provider_id=resolution.selected_provider_id, provider_capability=CAPABILITY,
            action_method="PATCH", resource_type="ticket",
            resource_identifier=str(request.arguments["payload"]["id"]),
            normalized_path="/Tickets", normalized_payload=request.arguments["payload"]))

    def invoke_execution_plan(self, *, request, resolution, prepared):
        self.calls.append(request)
        if self.interrupt:
            raise SystemExit("synthetic interruption with unknown provider outcome")
        return InvocationResult(output={"data": {"id": request.arguments["payload"]["id"], "status": "Complete",
            "jasonVerification": {"readbackVerified": True, "ticketId": 123, "companyId": 99,
                                  "verifiedFields": ["status"]}}}, attempts=1)

    def invoke(self, **kwargs):
        raise AssertionError("concrete provider plan is required")


def attach_closeout(env, tmp_path):
    handler = rebuild(env, tmp_path)
    service = ResolutionMemoryService(store=SQLiteResolutionMemoryStore(str(tmp_path / "resolutions.db")))
    service.initialize()
    handler.plan_runner.clock = lambda: env.now
    handler.plan_runner.ticket_closeout = TicketWorkCloseout(
        claims=TicketWorkClaimStore(tmp_path / "claims.json"), resolutions=service,
        requests=handler.requests, execution_ledger=env.execution_ledger, clock=lambda: env.now)
    env.handler = handler
    return handler


def completion_env(tmp_path, *, client_id="99"):
    env = setup(tmp_path)
    env.now = NOW
    env.client_id = client_id
    env.execution_ledger = replace(env.execution_ledger, clock=lambda: env.now)
    policy = json.loads(env.policy.read_text())
    policy["organizations"]["org"]["capability_roles"][CAPABILITY] = ["reviewer"]
    env.policy.write_text(json.dumps(policy))
    from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
    for name in ("requester-a", "approver-a", "approver-b"):
        env.bindings.put(MicrosoftIdentityBinding("tenant", "object-" + name, name, client_id=client_id))
        env.grants.put(AuthorityGrant("ticket-" + name, name, CAPABILITY, "org", client_id,
            PermissionMode.EXECUTE, approval_required=name.startswith("requester")))
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_provider_read_foundation(capabilities=capabilities, providers=providers, now=NOW)
    prototype = capabilities.get_current(capability_name=SERVICE_TICKET_SEARCH, allow_pilot=True)
    capabilities.register(replace(prototype, capability_name=CAPABILITY, lifecycle_status=CapabilityLifecycle.ACTIVE,
                                  client_isolation_required=False))
    providers.register(replace(providers.get(AUTOTASK_PROVIDER), provider_id="synthetic-ticket-provider",
        display_name="Synthetic ticket transport", capabilities=frozenset({CAPABILITY}),
        health_status=ProviderHealth.HEALTHY, approval_status=ProviderApproval.APPROVED,
        lifecycle_status=ProviderLifecycle.AVAILABLE))
    transport = TicketProvider()
    env.transport = transport
    env.provider = CentralOrchestrator(
        resolution=GovernedCapabilityResolutionEngine(capabilities=capabilities, providers=providers,
            policy=ExecutionPolicyEngine(cost_estimator=CostEstimator(InMemoryPricingRegistry()))),
        invoker=transport, audit=Audit(),
        authority_context=JKD001OrchestrationContextEnforcer(ExecutionContextValidator(
            SQLiteIdentityAuthorityStore(tmp_path / "authority.db"), clock=lambda: env.now)),
        require_authority_context=True, governed_execution_ledger=env.execution_ledger)
    attach_closeout(env, tmp_path)
    claims = env.handler.plan_runner.ticket_closeout.claims
    claims.stage({"id": 123, "queueID": 8, "status": 1})
    claims.mark_claimed(123)
    return env


def completion_plan(env, *, suffix="one", transition="ticket_work_complete", case_id=None):
    # Distinct exact plans use the same immutable repositories and signed ingress.
    request = OrchestrationRequest("ticket-" + suffix, "ticket-correlation-" + suffix,
        "requester-a", "org", CAPABILITY, None, "deterministic", OrchestrationMode.EXECUTE,
        False, False, "low", DataHandlingPolicy("internal", False, retention_allowed=True),
        ExecutionBudget(Decimal("0")), arguments={}, client_id=env.client_id, permission_mode="execute")
    claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    package = {
        "case_id": case_id or "autotask-ticket-123-resolution-v1", "ticket_id": "123", "company_id": "99",
        "signature": {"category": "network", "product": "dns", "device_role": "workstation",
            "platform": "windows", "product_version": "", "symptoms": ["lookup failed"], "attributes": {}},
        "root_cause": "Incorrect resolver", "final_resolution": "Restored expected resolver",
        "outcome": "resolved", "technician_confirmed": True, "terminal_verification_confirmed": True,
        "steps": [{"step_id": "autotask-123-step-1", "ordinal": 1, "kind": "verification",
            "action_key": "verify.dns", "action_summary": "Verify resolver", "outcome": "resolved",
            "evidence_summary": "Authoritative lookup succeeded", "read_only": True,
            "approval_required": False, "disruptive": False}],
    }
    request = replace(request, execution_id="ticket-" + suffix, correlation_id="ticket-correlation-" + suffix,
        principal_id="requester-a", capability_name=CAPABILITY, permission_mode="execute",
        arguments={"payload": {"id": 123, "status": "Complete"}, "expected_before": {"id": 123, "companyID": 99},
            "jason_policy_class": "ticket_work_complete",
            "jason_work_claim_sha256": claim.fingerprint if claim else "", "jason_resolution_package": package})
    if transition == "ticket_work_start":
        request = replace(request, arguments={"payload": {"id": 123, "queueID": "Jason", "status": "In Progress"},
            "jason_policy_class": transition, "jason_original_queue_id": 8, "jason_original_status_id": 1,
            "jason_blocker_fingerprint": "", "jason_work_kind": "diagnostic"})
    elif transition == "ticket_work_handoff":
        request = replace(request, arguments={"payload": {"id": 123, "queueID": 8, "status": 1},
            "jason_policy_class": transition, "jason_handoff_reason_class": "provider_blocked",
            "jason_blocker_fingerprint": "provider-403", "jason_work_claim_sha256": claim.fingerprint})
    scope = ApprovedPlanScope("ticket-plan-" + suffix, "org", env.handler.requests.current_policy_digest,
        frozenset({CAPABILITY}), frozenset({env.client_id}) if env.client_id is not None else frozenset(), 1, False, NOW + timedelta(minutes=20))
    proposal = ServerOwnedPlanProposal("planapproval-ticket-" + suffix, "org", env.client_id, "requester-a",
        CAPABILITY, plan_fingerprint((request,), scope), scope)
    env.handler.requests.store(proposal, (request,), now=NOW)
    env.handler.proposals.store(proposal)
    challenge = hashlib.sha256(proposal.approval_id.encode()).hexdigest()[:48]
    env.handler.service.teams_flow.approval_service.create(ApprovalRequest(
        proposal.approval_id, request.execution_id, request.correlation_id, "org", env.client_id,
        "requester-a", CAPABILITY, "execute", NOW - timedelta(seconds=1), NOW + timedelta(minutes=5),
        ("approver-a", "approver-b"), metadata={"card_instance_challenge": challenge,
            "card_instance_challenge_sha256": hashlib.sha256(challenge.encode()).hexdigest()}), now=NOW)
    return proposal


def approve(env, plan):
    assert click(env, signed(env, plan))["executed"] is False


def child_evidence(env, plan):
    request = env.handler.requests.require(plan.approval_id)
    return env.execution_ledger.evidence(child_approval_id(
        plan.approval_id, request.execution_id, plan.plan_fingerprint))


def assert_closed(env, plan):
    runner = env.handler.plan_runner
    assert env.handler.requests.progress(plan.approval_id)["state"] == "completed"
    claim = runner.ticket_closeout.claims.get(123)
    assert claim.state == "completed"
    case = runner.ticket_closeout.resolutions.store.get_case(
        case_id=claim.resolution_case_id, organization_id="org", client_id="99")
    assert case.status is ResolutionCaseStatus.VERIFIED and case.owner == "requester-a"
    receipt = env.handler.requests.closeout(plan.approval_id, "ticket-" + plan.approval_id.rsplit("-", 1)[-1])
    assert receipt["state"] == "completed"
    assert receipt["binding"]["claim_sha256"] == claim.fingerprint
    assert len(receipt["binding"]["completion_intent_sha256"]) == 64
    assert claim.completion_intent_sha256 == ""
    assert "token" not in json.dumps(receipt)
    assert len(env.transport.calls) == 1


def test_verified_provider_result_closes_resolution_and_exact_claim_once(tmp_path):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    env.handler.plan_runner.process(plan.approval_id)
    assert_closed(env, plan)
    before = env.handler.plan_runner.ticket_closeout.claims.get(123)
    attach_closeout(env, tmp_path).plan_runner.process(plan.approval_id)
    assert_closed(env, plan)
    assert env.handler.plan_runner.ticket_closeout.claims.get(123) == before


@pytest.mark.parametrize("cut", ["provider", "memory", "claim", "receipt"])
def test_interruption_recovers_local_closeout_after_expiry_without_provider_replay(tmp_path, monkeypatch, cut):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    hook = env.handler.plan_runner.ticket_closeout

    def stop(*args, **kwargs):
        raise SystemExit("synthetic interruption at " + cut)

    if cut == "provider":
        monkeypatch.setattr(hook, "finish", stop)
    elif cut == "memory":
        monkeypatch.setattr(hook.claims, "mark_completed", stop)
    elif cut == "claim":
        original = hook.requests.record_closeout
        def stop_after_claim(*args, **kwargs):
            if kwargs["state"] == "completed":
                stop()
            return original(*args, **kwargs)
        monkeypatch.setattr(hook.requests, "record_closeout", stop_after_claim)
    else:
        monkeypatch.setattr(hook.requests, "record_step_result", stop)
    with pytest.raises(SystemExit):
        env.handler.plan_runner.process(plan.approval_id)
    assert child_evidence(env, plan)["state"] == "succeeded"
    env.now = NOW + timedelta(minutes=6)
    resumed = attach_closeout(env, tmp_path)
    assert resumed.plan_runner.tick()
    assert_closed(env, plan)


@pytest.mark.parametrize("decision", ["deny", "expired"])
def test_denied_or_expired_plan_never_reserves_claim_or_executes(tmp_path, decision):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    click(env, signed(env, plan, decision="deny" if decision == "deny" else "approve"))
    if decision == "expired":
        env.now = NOW + timedelta(minutes=6)
    env.handler.plan_runner.process(plan.approval_id)
    assert not env.transport.calls
    assert not env.handler.plan_runner.ticket_closeout.claims.get(123).completion_intent_sha256
    assert env.handler.requests.closeout(plan.approval_id, "ticket-one") is None


def test_expiry_after_reservation_cancels_only_unstarted_child_and_releases_claim(tmp_path, monkeypatch):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    hook = env.handler.plan_runner.ticket_closeout
    prepare = hook.prepare
    def reserve_then_stop(*args, **kwargs):
        prepare(*args, **kwargs)
        raise SystemExit("synthetic stop before provider entry")
    monkeypatch.setattr(hook, "prepare", reserve_then_stop)
    with pytest.raises(SystemExit):
        env.handler.plan_runner.process(plan.approval_id)
    assert child_evidence(env, plan)["state"] == "reserved"
    assert hook.claims.get(123).completion_intent_sha256
    env.now = NOW + timedelta(minutes=6)
    attach_closeout(env, tmp_path).plan_runner.process(plan.approval_id)
    evidence = child_evidence(env, plan)
    assert evidence["state"] == "failed" and evidence["failure_reason"] == "ticket_closeout_not_started"
    assert not env.handler.plan_runner.ticket_closeout.claims.get(123).completion_intent_sha256
    assert not env.transport.calls


def test_unknown_provider_effect_retains_claim_and_blocks_distinct_approved_plan(tmp_path):
    env = completion_env(tmp_path)
    first, second = completion_plan(env), completion_plan(env, suffix="two")
    approve(env, first)
    approve(env, second)
    env.transport.interrupt = True
    with pytest.raises(SystemExit):
        env.handler.plan_runner.process(first.approval_id)
    assert child_evidence(env, first)["state"] == "consumed"
    original_claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    env.transport.interrupt = False
    runner = attach_closeout(env, tmp_path).plan_runner
    runner.process(first.approval_id)
    runner.process(second.approval_id)
    assert len(env.transport.calls) == 1
    assert runner.ticket_closeout.claims.get(123) == original_claim
    assert env.handler.requests.progress(second.approval_id)["state"] == "blocked"
    assert env.handler.requests.closeout(first.approval_id, "ticket-one") is None


def test_concurrent_distinct_approved_plans_can_complete_work_only_once(tmp_path):
    env = completion_env(tmp_path)
    plans = (completion_plan(env), completion_plan(env, suffix="two"))
    for plan in plans:
        approve(env, plan)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda plan: worker_runner(env, tmp_path).process(plan.approval_id), plans))
    states = [env.handler.requests.progress(plan.approval_id)["state"] for plan in plans]
    assert sorted(states) == ["blocked", "completed"], [
        env.handler.requests.progress(plan.approval_id) for plan in plans]
    assert len(env.transport.calls) == 1
    assert env.handler.plan_runner.ticket_closeout.claims.get(123).state == "completed"


def test_reclaimed_ticket_epoch_invalidates_old_completion_before_provider(tmp_path):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    claims = env.handler.plan_runner.ticket_closeout.claims
    claims.mark_returned(123, reason_class="human_review", blocker_fingerprint="old")
    claims.stage({"id": 123, "queueID": 9, "status": 2}, blocker_fingerprint="changed")
    claims.mark_claimed(123)
    env.handler.plan_runner.process(plan.approval_id)
    assert not env.transport.calls
    assert not claims.get(123).completion_intent_sha256


@pytest.mark.parametrize("field", ["principal_id", "client_id", "arguments"])
def test_changed_reviewed_closeout_scope_never_reaches_provider(tmp_path, field):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    with sqlite3.connect(env.handler.requests.path) as db:
        row = db.execute("SELECT material_json FROM universal_plan_requests WHERE approval_id=?",
                         (plan.approval_id,)).fetchone()
        material = json.loads(row[0])
        if field == "arguments":
            material["requests"][0][field]["jason_resolution_package"]["final_resolution"] = "Changed after review"
        else:
            material["requests"][0][field] = "changed"
        db.execute("UPDATE universal_plan_requests SET material_json=? WHERE approval_id=?",
                   (json.dumps(material), plan.approval_id))
    env.handler.plan_runner.process(plan.approval_id)
    assert not env.transport.calls
    assert not env.handler.plan_runner.ticket_closeout.claims.get(123).completion_intent_sha256



def worker_runner(env, tmp_path):
    from types import SimpleNamespace
    local = SimpleNamespace(**vars(env))
    local.provider = CentralOrchestrator(resolution=env.provider._resolution, invoker=env.transport,
        audit=Audit(), authority_context=JKD001OrchestrationContextEnforcer(ExecutionContextValidator(
            SQLiteIdentityAuthorityStore(tmp_path / "authority.db"), clock=lambda: env.now)),
        require_authority_context=True, governed_execution_ledger=env.execution_ledger)
    return attach_closeout(local, tmp_path).plan_runner


def test_same_plan_worker_cannot_cancel_winner_paused_before_provider_consumption(tmp_path, monkeypatch):
    from threading import Event
    from orchestrator.approval_continuation_guard import SQLiteApprovalContinuationGuard
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    entered, release = Event(), Event()
    real_claim = SQLiteApprovalContinuationGuard.claim
    def pause_after_claim(guard, claim):
        real_claim(guard, claim)
        entered.set()
        assert release.wait(10)
    monkeypatch.setattr(SQLiteApprovalContinuationGuard, "claim", pause_after_claim)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(lambda: worker_runner(env, tmp_path).process(plan.approval_id))
        assert entered.wait(10)
        second = pool.submit(lambda: worker_runner(env, tmp_path).process(plan.approval_id))
        try:
            assert child_evidence(env, plan)["state"] == "reserved"
            assert env.handler.plan_runner.ticket_closeout.claims.get(123).completion_intent_sha256
        finally:
            release.set()
        first.result(timeout=10)
        second.result(timeout=10)
    assert_closed(env, plan)


@pytest.mark.parametrize("transition", ["ticket_work_start", "ticket_work_handoff"])
@pytest.mark.parametrize("cut", ["provider", "local_effect"])
def test_other_ticket_transitions_recover_exact_local_closeout_without_provider_replay(
        tmp_path, monkeypatch, transition, cut):
    env = completion_env(tmp_path)
    if transition == "ticket_work_start":
        (tmp_path / "claims.json").unlink()
    plan = completion_plan(env, transition=transition)
    approve(env, plan)
    hook = env.handler.plan_runner.ticket_closeout
    def stop(*args, **kwargs):
        raise SystemExit("synthetic transition interruption")
    if cut == "provider":
        monkeypatch.setattr(hook, "finish", stop)
    else:
        record = hook.requests.record_closeout
        def stop_after_local_effect(*args, **kwargs):
            if kwargs["state"] == "completed":
                stop()
            return record(*args, **kwargs)
        monkeypatch.setattr(hook.requests, "record_closeout", stop_after_local_effect)
    with pytest.raises(SystemExit):
        env.handler.plan_runner.process(plan.approval_id)
    assert child_evidence(env, plan)["state"] == "succeeded"
    env.now = NOW + timedelta(minutes=6)
    attach_closeout(env, tmp_path).plan_runner.process(plan.approval_id)
    assert env.handler.requests.progress(plan.approval_id)["state"] == "completed"
    claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    assert claim.state == ("claimed" if transition == "ticket_work_start" else "returned")
    assert not claim.transition_intent_sha256
    assert len(env.transport.calls) == 1


def test_actual_issuer_reviews_complete_resolution_then_signed_callback_closes_ticket(tmp_path):
    from test_universal_plan_issuance import with_issuer, RegisteredCapabilities, identity
    from orchestrator.teams_conversation_flow import BoundConversationPrincipal, ConversationIntent, ConversationGuidanceRequiredError
    from orchestrator.teams_request_factory import GovernedTeamsOrchestrationRequestFactory
    from connectors.microsoft_graph.teams_approval_channel import render_approval_card
    env = completion_env(tmp_path, client_id=None)
    policy = json.loads(env.policy.read_text())
    policy["organizations"]["org"]["production_allowed"] = True
    env.policy.write_text(json.dumps(policy))
    template = completion_plan(env, suffix="template")
    arguments = env.handler.requests.require(template.approval_id).arguments
    assert len(json.dumps(arguments, sort_keys=True, separators=(",", ":"))) > 600
    delivery, issuer = with_issuer(env)
    factory = GovernedTeamsOrchestrationRequestFactory(authority=issuer.authority,
        capabilities=RegisteredCapabilities(), approval_requester=env.handler,
        execution_id_factory=lambda: "issued-ticket", clock=lambda: NOW)
    with pytest.raises(ConversationGuidanceRequiredError, match="universal_approval_requested"):
        factory.build(principal=BoundConversationPrincipal("requester-a", "org", None),
            intent=ConversationIntent(CAPABILITY, arguments, permission_mode="execute"), identity=identity(), correlation_id="issued-ticket-correlation")
    assert len(delivery.requests) == 1 and not env.transport.calls
    pending = delivery.requests[0]
    rendered = render_approval_card(pending)
    visible = str(rendered)
    for text in ("123", "99", "Incorrect resolver", "Restored expected resolver", "Resolution memory"):
        assert text in visible
    plan = env.handler.proposals.require(pending.approval_id)
    assert env.handler.requests.require(plan.approval_id).arguments == arguments
    assert env.handler.requests.require(plan.approval_id).client_id is None
    assert env.handler.requests.require(plan.approval_id).permission_mode == "execute"
    assert plan.scope.production_allowed is True
    approve(env, plan)
    env.handler.plan_runner.process(plan.approval_id)
    assert env.handler.requests.progress(plan.approval_id)["state"] == "completed"
    assert env.handler.plan_runner.ticket_closeout.claims.get(123).state == "completed"
    assert env.handler.requests.closeout(plan.approval_id, "issued-ticket")["state"] == "completed"
    assert len(env.transport.calls) == 1


def test_ticket_review_rejects_unshown_material_and_missing_client(tmp_path):
    from jason_runtime.ticket_work_closeout import ticket_work_review_facts
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    request = env.handler.requests.require(plan.approval_id)
    package = dict(request.arguments["jason_resolution_package"], final_resolution="x" * 601)
    with pytest.raises(ValueError, match="visible review bound"):
        ticket_work_review_facts(replace(request, arguments={**request.arguments, "jason_resolution_package": package}))
    package = dict(request.arguments["jason_resolution_package"], company_id=None)
    with pytest.raises(PermissionError):
        ticket_work_review_facts(replace(request, client_id=None,
            arguments={**request.arguments, "jason_resolution_package": package}))



def test_only_durable_completed_receipt_releases_terminal_epoch_for_new_start(tmp_path, monkeypatch):
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    hook = env.handler.plan_runner.ticket_closeout
    def stop_after_receipt(*args, **kwargs):
        raise SystemExit("synthetic interruption after immutable closeout receipt")
    monkeypatch.setattr(hook.claims, "release_completed_completion", stop_after_receipt)
    with pytest.raises(SystemExit):
        env.handler.plan_runner.process(plan.approval_id)
    assert env.handler.requests.closeout(plan.approval_id, "ticket-one")["state"] == "completed"
    assert hook.claims.get(123).completion_intent_sha256
    attach_closeout(env, tmp_path).plan_runner.process(plan.approval_id)
    assert_closed(env, plan)
    old_claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    duplicate = completion_plan(env, suffix="duplicate")
    approve(env, duplicate)
    env.handler.plan_runner.process(duplicate.approval_id)
    assert len(env.transport.calls) == 1
    start = completion_plan(env, suffix="restart", transition="ticket_work_start")
    approve(env, start)
    env.handler.plan_runner.process(start.approval_id)
    assert env.handler.requests.progress(start.approval_id)["state"] == "completed"
    new_claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    assert new_claim.state == "claimed" and new_claim.fingerprint != old_claim.fingerprint
    assert len(env.transport.calls) == 2
    env.handler.plan_runner.process(plan.approval_id)
    assert env.handler.plan_runner.ticket_closeout.claims.get(123) == new_claim
    assert len(env.transport.calls) == 2
    fresh = completion_plan(env, suffix="fresh",
        case_id="autotask-ticket-123-resolution-" + new_claim.fingerprint)
    approve(env, fresh)
    env.handler.plan_runner.process(fresh.approval_id)
    assert env.handler.requests.progress(fresh.approval_id)["state"] == "completed"
    assert len(env.transport.calls) == 3
    assert env.handler.plan_runner.ticket_closeout.claims.get(123).resolution_case_id != old_claim.resolution_case_id


def test_late_same_plan_error_cannot_downgrade_verified_ticket_completion(tmp_path, monkeypatch):
    from threading import Event
    env = completion_env(tmp_path)
    plan = completion_plan(env)
    approve(env, plan)
    provider_entered, finish_provider = Event(), Event()
    loser_at_progress, finish_loser = Event(), Event()
    invoke = env.transport.invoke_execution_plan

    def paused_provider(**kwargs):
        provider_entered.set()
        assert finish_provider.wait(10)
        return invoke(**kwargs)

    monkeypatch.setattr(env.transport, "invoke_execution_plan", paused_provider)

    def loser():
        runner = worker_runner(env, tmp_path)
        progress = runner._progress
        def delayed_progress(approval_id, state, **kwargs):
            if state == "indeterminate":
                loser_at_progress.set()
                assert finish_loser.wait(10)
            return progress(approval_id, state, **kwargs)
        runner._progress = delayed_progress
        runner.process(plan.approval_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(lambda: worker_runner(env, tmp_path).process(plan.approval_id))
        try:
            assert provider_entered.wait(10)
            second = pool.submit(loser)
            assert loser_at_progress.wait(10)
            assert child_evidence(env, plan)["state"] == "consumed"
            finish_provider.set()
            first.result(timeout=10)
            assert_closed(env, plan)
            finish_loser.set()
            second.result(timeout=10)
        finally:
            finish_provider.set()
            finish_loser.set()
    assert_closed(env, plan)


@pytest.mark.parametrize("change", ["missing", "company", "ticket", "status", "unverified"])
def test_company_proof_is_required_even_after_a_successful_provider_ledger_result(tmp_path, monkeypatch, change):
    env = completion_env(tmp_path, client_id=None)
    plan = completion_plan(env)
    approve(env, plan)
    invoke = env.transport.invoke_execution_plan

    def unproven_result(**kwargs):
        result = invoke(**kwargs)
        output = {"data": dict(result.output["data"])}
        proof = dict(output["data"]["jasonVerification"])
        if change == "missing":
            proof.pop("companyId")
        elif change == "company":
            proof["companyId"] = 100
        elif change == "ticket":
            proof["ticketId"] = 124
        elif change == "status":
            proof["verifiedFields"] = ["title"]
        else:
            proof["readbackVerified"] = False
        output["data"]["jasonVerification"] = proof
        return replace(result, output=output)

    monkeypatch.setattr(env.transport, "invoke_execution_plan", unproven_result)
    env.handler.plan_runner.process(plan.approval_id)
    assert child_evidence(env, plan)["state"] == "succeeded"
    hook = env.handler.plan_runner.ticket_closeout
    assert hook.claims.get(123).state == "claimed"
    assert hook.claims.get(123).completion_intent_sha256
    assert hook.resolutions.store.get_case(case_id="autotask-ticket-123-resolution-v1",
        organization_id="org", client_id="99") is None
    attach_closeout(env, tmp_path).plan_runner.process(plan.approval_id)
    assert len(env.transport.calls) == 1
    assert env.handler.requests.progress(plan.approval_id)["state"] == "indeterminate"



def test_entra_mcp_issuance_deduplicates_full_completion_package_and_closes_once(tmp_path):
    from test_universal_plan_issuance import with_issuer, identity
    env = completion_env(tmp_path, client_id=None)
    policy = json.loads(env.policy.read_text())
    policy["organizations"]["org"]["production_allowed"] = True
    env.policy.write_text(json.dumps(policy))
    template = completion_plan(env, suffix="template")
    original = env.handler.requests.require(template.approval_id)
    package = {**original.arguments["jason_resolution_package"], "case_id": "autotask-ticket-123-issued-completion"}
    request = replace(original, execution_id="issued-mcp-ticket", correlation_id="issued-mcp-correlation",
        arguments={**original.arguments, "jason_resolution_package": package})
    delivery, _ = with_issuer(env)
    evidence = replace(identity(), authentication_assurance="entra-oauth-bearer")
    issued = env.handler.request_approval(request=request, identity=evidence,
        reuse_intent=True, request_key="completion-operation")
    assert issued["delivered"] is True and len(delivery.requests) == 1
    assert issued["approval_id"] != template.approval_id
    retry = env.handler.request_approval(request=replace(request, execution_id="retry-mcp-ticket"),
        identity=evidence, reuse_intent=True, request_key="completion-operation")
    assert retry["approval_id"] == issued["approval_id"] and len(delivery.requests) == 1
    assert not env.transport.calls
    plan = env.handler.proposals.require(issued["approval_id"])
    retained = env.handler.requests.require(plan.approval_id)
    assert retained.client_id is None and retained.permission_mode == "execute"
    assert retained.arguments == request.arguments
    approve(env, plan)
    env.handler.plan_runner.process(plan.approval_id)
    assert env.handler.requests.progress(plan.approval_id)["state"] == "completed"
    claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    assert claim.state == "completed" and claim.resolution_case_id == package["case_id"]
    assert len(env.transport.calls) == 1


def test_current_sole_owner_role_cannot_self_approve_new_ticket_plan(tmp_path):
    from test_universal_plan_issuance import with_issuer, identity
    env = completion_env(tmp_path, client_id=None)
    policy = json.loads(env.policy.read_text())
    policy["organizations"]["org"]["production_allowed"] = True
    policy["organizations"]["org"]["role_members"]["reviewer"] = ["requester-a"]
    env.policy.write_text(json.dumps(policy))
    template = completion_plan(env)
    request = env.handler.requests.require(template.approval_id)
    delivery, _ = with_issuer(env)
    evidence = replace(identity(), authentication_assurance="entra-oauth-bearer")
    with pytest.raises(PermissionError):
        env.handler.request_approval(request=request, identity=evidence,
            reuse_intent=True, request_key="sole-owner-operation")
    assert not delivery.requests and not env.transport.calls
    assert not env.handler.plan_runner.ticket_closeout.claims.get(123).completion_intent_sha256
