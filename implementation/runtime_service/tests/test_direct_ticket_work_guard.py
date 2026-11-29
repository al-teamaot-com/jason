"""Direct transition exclusion and recovery with real durable claims/ledger.

The direct guard does not authorize an action. These tests exercise its provider
edge after admission; the canonical signed-approval fixture verifies that an
unknown direct effect also excludes a later independently approved completion.
"""
from dataclasses import replace
from datetime import timedelta

import pytest

from jason_runtime.ticket_work_closeout import direct_ticket_work_guard
from orchestrator.contracts import ExecutionStage, OrchestrationResult, OrchestrationStatus
from orchestrator.execution_plan import ExecutionPlan
from test_ticket_work_closeout import completion_env, completion_plan, approve


def direct_request(env, policy):
    proposal = completion_plan(env, suffix="direct-template")
    request = env.handler.requests.require(proposal.approval_id)
    claim = env.handler.plan_runner.ticket_closeout.claims.get(123)
    if policy == "ticket_work_complete":
        arguments = request.arguments
    elif policy == "ticket_work_handoff":
        arguments = {"jason_policy_class": policy,
            "payload": {"id": 123, "queueID": "Help Desk I", "status": "Human Review"},
            "jason_handoff_reason_class": "human_review", "jason_blocker_fingerprint": "needs-human",
            "jason_work_claim_sha256": claim.fingerprint}
    else:
        arguments = {"jason_policy_class": policy,
            "payload": {"id": 123, "queueID": 29682833, "status": 8},
            "jason_original_queue_id": 8, "jason_original_status_id": 1,
            "jason_blocker_fingerprint": ""}
    request = replace(request, execution_id="direct-action", arguments=arguments)
    reservation = env.execution_ledger.reserve_approval(
        principal_id=request.principal_id, organization_id=request.organization_id,
        client_id=request.client_id, capability_name=request.capability_name,
        arguments=request.arguments, request_id=request.execution_id)
    return replace(request, approval_id=reservation.approval_id,
                   idempotency_key=reservation.idempotency_key)


def provider_effect(env, request, *, known_success):
    """The normal ledger transitions surround one substituted provider call."""
    plan = ExecutionPlan(principal_id=request.principal_id, organization_id=request.organization_id,
        client_id=request.client_id, canonical_capability=request.capability_name,
        selected_provider_id="synthetic-ticket-provider", provider_capability=request.capability_name,
        action_method="PATCH", resource_type="ticket", resource_identifier="123",
        normalized_path="/Tickets", normalized_payload=request.arguments["payload"])
    env.execution_ledger.authorize_execution_plan(request, plan)
    env.execution_ledger.verify_execution_plan(request, plan)
    env.transport.calls.append(request)
    data = dict(request.arguments["payload"])
    if request.arguments["jason_policy_class"] == "ticket_work_complete":
        data["jasonVerification"] = {"readbackVerified": True, "ticketId": 123,
            "companyId": 99, "verifiedFields": ["status"]}
    result = OrchestrationResult(execution_id=request.execution_id, correlation_id=request.correlation_id,
        capability_name=request.capability_name, status=OrchestrationStatus.SUCCEEDED,
        stage=ExecutionStage.COMPLETED, reason_codes=("PROVIDER_SUCCEEDED",), resolution=None,
        output={"data": data}, attempts=1, provider_id="synthetic-ticket-provider")
    if known_success:
        env.execution_ledger.complete(request, result)
    return result


def apply_local_effect(claims, request, intent):
    policy = request.arguments["jason_policy_class"]
    if policy == "ticket_work_start":
        claims.mark_claimed(123, transition_intent_sha256=intent)
    elif policy == "ticket_work_handoff":
        claims.mark_returned(123, reason_class=request.arguments["jason_handoff_reason_class"],
            blocker_fingerprint=request.arguments["jason_blocker_fingerprint"],
            transition_intent_sha256=intent)
    else:
        claims.mark_completed(123, resolution_case_id=request.arguments["jason_resolution_package"]["case_id"],
                              transition_intent_sha256=intent)


@pytest.mark.parametrize("policy", ["ticket_work_start", "ticket_work_handoff", "ticket_work_complete"])
def test_reserved_canonical_completion_excludes_every_direct_transition(tmp_path, policy):
    env = completion_env(tmp_path)
    request = direct_request(env, policy)
    claims = env.handler.plan_runner.ticket_closeout.claims
    claims.reserve_completion(123, claim_sha256=claims.get(123).fingerprint,
                              completion_intent_sha256="c" * 64)
    before = claims.get(123)
    with pytest.raises((PermissionError, ValueError), match="COMPLETION_RESERVED"):
        with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger):
            pytest.fail("reserved work reached the provider edge")
    assert claims.get(123) == before
    assert not env.transport.calls
    assert env.execution_ledger.evidence(request.approval_id)["state"] == "reserved"


@pytest.mark.parametrize("policy", ["ticket_work_handoff", "ticket_work_complete"])
def test_unknown_direct_effect_excludes_a_later_approved_canonical_completion(tmp_path, policy):
    env = completion_env(tmp_path)
    request = direct_request(env, policy)
    claims = env.handler.plan_runner.ticket_closeout.claims
    with pytest.raises(SystemExit, match="unknown provider effect"):
        with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger) as (_, replay):
            assert replay is None
            provider_effect(env, request, known_success=False)
            raise SystemExit("unknown provider effect")
    held = claims.get(123)
    assert held.transition_intent_sha256 and held.transition_approval_id == request.approval_id
    with pytest.raises(PermissionError):
        with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger):
            pytest.fail("unknown direct effect was replayed")
    later = completion_plan(env, suffix="after-direct")
    approve(env, later)
    env.handler.plan_runner.process(later.approval_id)
    assert env.handler.requests.progress(later.approval_id)["state"] == "blocked"
    assert claims.get(123) == held
    assert len(env.transport.calls) == 1
    assert env.execution_ledger.evidence(request.approval_id)["state"] == "consumed"


@pytest.mark.parametrize("policy", ["ticket_work_start", "ticket_work_handoff", "ticket_work_complete"])
def test_known_direct_success_recovers_local_effect_without_provider_replay(tmp_path, policy):
    env = completion_env(tmp_path)
    request = direct_request(env, policy)
    claims = env.handler.plan_runner.ticket_closeout.claims
    with pytest.raises(SystemExit, match="before local effect"):
        with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger) as (intent, replay):
            assert replay is None
            result = provider_effect(env, request, known_success=True)
            raise SystemExit("before local effect")
    held = claims.get(123)
    assert held.transition_intent_sha256 == intent
    with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger) as (recovered, replay):
        assert recovered == intent and replay == result
        apply_local_effect(claims, request, recovered)
    claim = claims.get(123)
    assert claim.state == {"ticket_work_start": "claimed", "ticket_work_handoff": "returned",
                           "ticket_work_complete": "completed"}[policy]
    assert not claim.transition_intent_sha256 and not claim.transition_approval_id
    assert len(env.transport.calls) == 1


@pytest.mark.parametrize("changed", ["principal_id", "client_id", "arguments"])
def test_held_success_rejects_changed_actor_client_or_payload(tmp_path, changed):
    env = completion_env(tmp_path)
    request = direct_request(env, "ticket_work_complete")
    claims = env.handler.plan_runner.ticket_closeout.claims
    with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger):
        provider_effect(env, request, known_success=True)
    value = (dict(request.arguments, payload={"id": 123, "status": "Human Review"})
             if changed == "arguments" else "different")
    altered = replace(request, **{changed: value})
    held = claims.get(123)
    with pytest.raises(PermissionError):
        with direct_ticket_work_guard(claims=claims, request=altered, execution_ledger=env.execution_ledger):
            pytest.fail("changed direct scope was accepted")
    assert claims.get(123) == held
    assert len(env.transport.calls) == 1


def test_handoff_rechecks_claim_state_after_another_direct_completion(tmp_path):
    env = completion_env(tmp_path)
    request = direct_request(env, "ticket_work_handoff")
    claims = env.handler.plan_runner.ticket_closeout.claims
    # Admission read a claimed epoch; another authorized action completed before
    # this caller obtained the provider-edge lock.
    claims.mark_completed(123, resolution_case_id="already-completed")
    with pytest.raises((PermissionError, ValueError)):
        with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger):
            pytest.fail("a handoff reached the provider after the work completed")
    assert not env.transport.calls
    assert claims.get(123).state == "completed"


def test_verified_direct_success_recovers_local_effect_after_approval_expiry(tmp_path):
    env = completion_env(tmp_path)
    request = direct_request(env, "ticket_work_complete")
    claims = env.handler.plan_runner.ticket_closeout.claims
    with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger):
        result = provider_effect(env, request, known_success=True)
    env.now += timedelta(minutes=6)
    # Historical result readback must not grant a second provider execution.
    with direct_ticket_work_guard(claims=claims, request=request, execution_ledger=env.execution_ledger) as (intent, replay):
        assert replay == result
        apply_local_effect(claims, request, intent)
    assert claims.get(123).state == "completed"
    assert not claims.get(123).transition_intent_sha256
    assert len(env.transport.calls) == 1


def test_mcp_recovers_expired_held_success_before_new_approval_or_provider(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from jason_mcp import server

    env = completion_env(tmp_path)
    request = direct_request(env, "ticket_work_complete")
    hook = env.handler.plan_runner.ticket_closeout
    with direct_ticket_work_guard(claims=hook.claims, request=request, execution_ledger=env.execution_ledger):
        provider_effect(env, request, known_success=True)
    env.now += timedelta(minutes=6)
    before = env.execution_ledger.evidence(request.approval_id)
    authority = env.handler.service.teams_flow.resume_bridge.authority

    def forbidden(*args, **kwargs):
        pytest.fail("historical closeout attempted a new approval or provider action")

    app = SimpleNamespace(identity_authority=authority, universal_approval_handler=env.handler,
        capabilities=SimpleNamespace(get_current=lambda **_: SimpleNamespace(
            metadata={"mcp_action_enabled": "true"}, risk_level=SimpleNamespace(value="low"))),
        governed_orchestrator=SimpleNamespace(execute=forbidden))
    monkeypatch.setattr(server, "_runtime", lambda: app)
    monkeypatch.setattr(server, "_authenticated_write_identity", lambda: (
        request.principal_id, request.organization_id, "entra-oauth-bearer", request.client_id))
    monkeypatch.setattr(server, "_canonicalize_governed_action_arguments", lambda *_: request.arguments)
    monkeypatch.setattr(server, "_ticket_work_claim_store", lambda: hook.claims)
    monkeypatch.setattr(server, "_governed_execution_ledger", lambda: env.execution_ledger)
    monkeypatch.setattr(server, "_resolution_memory_ingestion_service", lambda: hook.resolutions)
    monkeypatch.setattr(type(env.execution_ledger), "reserve_approval", forbidden)
    monkeypatch.setattr(type(authority.approvals), "put", forbidden)
    monkeypatch.setattr(server, "_request_shared_teams_approval", forbidden)
    result = server._governed_execute(capability_name=request.capability_name,
                                     arguments=request.arguments)
    assert result["status"] == "succeeded" and result["executed"] is False
    assert result["historical_execution_id"] == request.execution_id
    assert result["resolution_memory"]["status"] == "succeeded"
    claim = hook.claims.get(123)
    assert claim.state == "completed" and not claim.transition_intent_sha256
    assert hook.resolutions.store.get_case(case_id=claim.resolution_case_id,
        organization_id=request.organization_id, client_id=request.client_id).owner == request.principal_id
    assert env.execution_ledger.evidence(request.approval_id) == before
    assert len(env.transport.calls) == 1
