"""Signed Teams -> existing issuer -> consumed plan -> exact JSON state, no providers."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore)
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from kernel.capabilities import CapabilityRisk, CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from kernel.owner_authorization_policy import OwnerPolicy
from orchestrator.contracts import OrchestrationResult, OrchestrationStatus, ExecutionStage
from orchestrator.service import ProviderOutcomeIndeterminate
from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
from jason_runtime.json_playbook_admin import (
    CAPABILITY, PROVIDER, JsonPlaybookAdminInvoker, JsonPlaybookAdminWorkflow,
    register_actions, validate_policy)
from jason_runtime.json_registered_shadow import ReviewedShadowEntry, ReviewedShadowSelection
from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
from test_authority_grant_actions import Providers
from test_registry_approval_policy import cap
from test_universal_plan_issuance import Delivery
from test_universal_teams_approval_runtime import NOW, setup, signed, click

PLAYBOOK = "jason_activity_log"
VERSION = "1.0.0-migration.3"


def policy():
    return {"schema_version": "1.0", "policy_version": "test-json-admin-v1", "enabled": True,
        "organization_id": "org", "maximum_promotion_seconds": 1800,
        "allowed_lifecycles": ["pilot", "production"]}


class LocalExecutor:
    def __init__(self, ledger):
        self.ledger = ledger
        self.invoker = None
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = self.invoker.prepare_execution_plan(request=request, resolution=resolution)
        self.ledger.authorize_execution_plan(request, prepared.plan)
        invoked = self.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        result = OrchestrationResult(request.execution_id, request.correlation_id, request.capability_name,
            OrchestrationStatus.SUCCEEDED, ExecutionStage.COMPLETED, ("VERIFIED",), None,
            output=invoked.output, attempts=1, provider_id=PROVIDER)
        self.ledger.complete(request, result)
        return result


def environment(tmp_path):
    env = setup(tmp_path)
    env.now = NOW
    authority = env.handler.service.teams_flow.resume_bridge.authority
    authority.clock = lambda: env.now
    env.authority = authority
    env.execution_ledger = replace(env.execution_ledger, clock=lambda: env.now)
    env.owner = OwnerPolicy(True, "org", "tenant", "object-approver-a", "approver-a", "object-other-admin")
    env.enrollment = validate_policy(policy())
    env.identities.put(IdentityRecord("worker", "service", "org"))
    env.bindings.put(MicrosoftIdentityBinding("tenant", "object-approver-a", "approver-a", client_id=None))
    env.json_registry = SQLitePlaybookRegistry(tmp_path / "json.db")
    payload = json.loads((Path(__file__).resolve().parents[3] /
        "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_text())
    staged = env.json_registry.stage(payload, actor="private-test-fixture")
    env.document = staged.document
    env.promotions = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotions.db")
    env.selections = (ReviewedShadowEntry(ReviewedShadowSelection(PLAYBOOK, VERSION,
        env.document.fingerprint, "10", "99",
        frozenset({"service.ticket.search", "service.ticket.notes.search"})), False,
        (("target_type", "ticket"), ("legacy_ticket_hold", "true"),
         ("creator_resource_id", "123"), ("max_actions", "8"))),)
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    for name in env.document.capabilities:
        write = name.endswith((".create", ".update"))
        registry.register(cap(name, risk_level=CapabilityRisk.HIGH if write else CapabilityRisk.LOW,
            metadata={"read_only": "false" if write else "true",
                "write_capability": "true" if write else "false", "resource_types": "service_ticket,ticket"}))
    register_actions(capabilities=registry, providers=Providers(), now=NOW, policy=env.enrollment)
    for actor in ("worker", "approver-a"):
        env.grants.put(AuthorityGrant(CAPABILITY + ":" + actor, actor, CAPABILITY, "org", None,
            PermissionMode.EXECUTE, approval_required=actor == "worker"))
    doc = {"schema_version": "2.0", "policy_version": "signed-json-v1", "enabled": True,
        "organizations": {"org": {"role_members": {"owner": ["approver-a"]},
            "class_roles": {"owner": ["owner"]}, "disabled_principals": [], "max_risk": 3,
            "production_allowed": True, "request_retention_allowed": True, "max_ttl_seconds": 1800,
            "routes": [{"id": "json-admin", "approval_classes": ["owner"], "risk_levels": ["critical"],
                "data_classifications": ["internal"], "permission_modes": ["execute"],
                "registry_metadata": {"resource_types": ["json_playbook"], "operation": ["manage"],
                    "json_playbook_admin": ["true"]}, "requester_kinds": ["service"]}],
            "service_requesters": {"worker": {"microsoft_tenant_id": "tenant", "maximum_plan_steps": 4,
                "route_ids": ["json-admin"], "client_ids": [None]}}}}}
    env.policy.write_text(json.dumps(doc))
    env.policy.chmod(0o600)
    executor = LocalExecutor(env.execution_ledger)
    handler = build_universal_teams_approval_runtime(mode="enforced", database_path=tmp_path / "plans.db",
        policy_path=env.policy, bindings=env.bindings, identities=env.identities, grants=env.grants,
        formal_approvals=env.approvals, authority=authority, authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({"registered-gateway"}), orchestrator=executor,
        governed_execution_ledger=env.execution_ledger, clock=lambda: env.now, capabilities=registry)
    delivery = Delivery()
    issuer = UniversalPlanIssuer(handler, handler.policy, authority, registry, env.bindings, delivery,
        clock=lambda: env.now, approval_id_factory=lambda: "planapproval-" + uuid4().hex)
    env.handler = replace(handler, issuer=issuer)
    invoker = JsonPlaybookAdminInvoker(lambda: env.handler, authority, env.json_registry,
        env.promotions, env.execution_ledger, registry, policy_loader=lambda: env.enrollment,
        owner_loader=lambda: env.owner, selection_loader=lambda: env.selections, clock=lambda: env.now)
    executor.invoker = invoker
    env.handler.plan_runner.readonly_recovery_selector = (
        lambda steps: bool(steps) and all(step.capability_name == CAPABILITY for step in steps))
    env.handler.plan_runner.historical_readonly_receipt = invoker.historical_receipt
    env.handler.plan_runner.indeterminate_readback = invoker.readback
    env.workflow = JsonPlaybookAdminWorkflow(issuer, invoker, AutonomousPrincipal("worker", "org"),
        clock=lambda: env.now)
    env.executor, env.invoker, env.capabilities, env.delivery = executor, invoker, registry, delivery
    return env


def approve(env, result, *, decision="approve", run=True):
    plan = env.handler.proposals.require(result["approval_id"])
    response = click(env, signed(env, plan, decision=decision, issued_at=env.now.isoformat(),
        expires_at=(env.now + timedelta(seconds=90)).isoformat()))
    env.now += timedelta(seconds=5)
    if run:
        env.handler.plan_runner.tick()
    return response


def request_operation(env, operation):
    if operation == "activate":
        return env.workflow.activate(playbook_id=PLAYBOOK, version=VERSION)
    if operation == "promote":
        return env.workflow.promote(playbook_id=PLAYBOOK, version=VERSION)
    if operation == "retire":
        env.json_registry.activate(PLAYBOOK, VERSION, actor="private-test-fixture")
        return env.workflow.retire(playbook_id=PLAYBOOK)
    record = PlaybookAutonomyApproval("private-existing-approval", PLAYBOOK, VERSION,
        "playbook-autonomy:" + PLAYBOOK, ("service.ticket.note.create", "service.ticket.note.update"),
        "approver-a", NOW - timedelta(minutes=1), NOW + timedelta(minutes=30))
    env.promotions.put(record)
    return env.workflow.revoke_promotion(approval_id=record.approval_id)


def assert_effect(env, operation):
    row = env.json_registry.get(PLAYBOOK, VERSION)
    if operation in {"activate", "retire"}:
        assert row.state == ("active" if operation == "activate" else "retired")
    else:
        records = env.promotions.list_all()
        assert len(records) == 1
        assert records[0].status == ("approved" if operation == "promote" else "revoked")


def test_one_signed_card_promotes_finite_exact_version_then_activates_without_provider_authority(tmp_path):
    env = environment(tmp_path)
    original_grants = tuple(env.grants.list_for_subject("worker"))
    result = env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    assert result["status"] == "awaiting_approval"
    assert result["registry_changed"] is result["promotion_changed"] is False
    assert env.json_registry.active(PLAYBOOK) is None and not env.promotions.list_all()
    assert len(env.delivery.requests) == 1 and not env.executor.calls
    summary = env.delivery.requests[0].presentation.summary
    assert env.document.fingerprint in summary and "10/99" in summary
    assert "service.ticket.note.create" in summary and "service.ticket.note.update" in summary
    approve(env, result)
    progress = env.handler.requests.progress(result["approval_id"])
    assert progress["state"] == "completed", progress
    assert [r.arguments["operation"] for r in env.executor.calls] == ["promote", "activate"]
    assert len({r.approval_id for r in env.executor.calls}) == 2
    assert env.json_registry.active(PLAYBOOK).document.fingerprint == env.document.fingerprint
    promotion, = env.promotions.list_all()
    assert promotion.playbook_version == VERSION and promotion.expires_at == NOW + timedelta(minutes=30)
    assert promotion.approved_by == "approver-a" and promotion.approved_at == NOW
    assert tuple(env.grants.list_for_subject("worker")) == original_grants
    assert env.document.payload["migration"]["accepted_for_execution"] is False
    for request in env.executor.calls:
        evidence = env.execution_ledger.evidence(request.approval_id)
        assert json.loads(evidence["result_json"])["output"]["operational_acceptance_changed"] is False


@pytest.mark.parametrize("operation", ["activate", "promote", "retire", "revoke_promotion"])
def test_each_exact_signed_operation_reaches_real_existing_store(tmp_path, operation):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    approve(env, result)
    progress = env.handler.requests.progress(result["approval_id"])
    assert progress["state"] == "completed", progress
    assert_effect(env, operation)
    assert env.invoker.historical_receipt(env.executor.calls[0]) is not None


@pytest.mark.parametrize("decision", ["deny", "tampered_signature", "other_owner"])
def test_unapproved_or_forged_decision_changes_neither_store(tmp_path, decision):
    env = environment(tmp_path)
    result = env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    plan = env.handler.proposals.require(result["approval_id"])
    if decision == "deny":
        approve(env, result, decision="deny")
    else:
        envelope = signed(env, plan, approver="approver-b" if decision == "other_owner" else "approver-a")
        if decision == "tampered_signature":
            envelope["interaction"]["decision"] = "deny"
        with pytest.raises(PermissionError):
            click(env, envelope)
        env.handler.plan_runner.tick()
    assert env.json_registry.active(PLAYBOOK) is None and not env.promotions.list_all()
    assert not env.executor.calls


@pytest.mark.parametrize("drift", ["selection_target", "selection_enabled", "contract", "registry", "policy", "owner", "expiry"])
def test_change_after_signed_approval_cannot_apply_reviewed_old_scope(tmp_path, drift):
    env = environment(tmp_path)
    result = env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    approve(env, result, run=False)
    if drift == "selection_target":
        env.selections = (replace(env.selections[0], selection=replace(env.selections[0].selection, target_id="100")),)
    elif drift == "selection_enabled":
        env.selections = (replace(env.selections[0], enabled=True),)
    elif drift == "contract":
        old = env.capabilities.get_current(capability_name="service.ticket.note.create", allow_pilot=False)
        env.capabilities.register(replace(old, version="2.0"))
    elif drift == "registry":
        env.json_registry.activate(PLAYBOOK, VERSION, actor="competing-fixture")
    elif drift == "policy":
        env.enrollment = validate_policy({**policy(), "enabled": False})
    elif drift == "owner":
        env.owner = replace(env.owner, owner_oid="another-owner")
    else:
        env.now = NOW + timedelta(hours=1)
    env.handler.plan_runner.tick()
    assert not env.promotions.list_all()
    assert env.handler.requests.progress(result["approval_id"])["state"] != "completed"
    if drift != "registry":
        assert env.json_registry.active(PLAYBOOK) is None


def test_signed_approval_without_consumed_concrete_plan_cannot_write(tmp_path):
    env = environment(tmp_path)
    result = env.workflow.activate(playbook_id=PLAYBOOK, version=VERSION)
    def no_consume(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        with pytest.raises(PermissionError, match="consumed"):
            env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        raise PermissionError("private test stops without consumption")
    env.executor.execute = no_consume
    approve(env, result)
    assert env.json_registry.active(PLAYBOOK) is None


@pytest.mark.parametrize("operation", ["activate", "promote", "retire", "revoke_promotion"])
@pytest.mark.parametrize("lost_at", ["before_execution_receipt", "after_execution_receipt"])
def test_restart_and_expiry_recover_only_atomic_committed_effect_without_redispatch(tmp_path, operation, lost_at):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    original = env.executor.execute
    def crash(request):
        if lost_at == "before_execution_receipt":
            env.executor.calls.append(request)
            resolution = SimpleNamespace(selected_provider_id=PROVIDER)
            prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
            env.execution_ledger.authorize_execution_plan(request, prepared.plan)
            env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        else:
            original(request)
        raise ProviderOutcomeIndeterminate("private process interruption after atomic domain commit")
    env.executor.execute = crash
    approve(env, result)
    assert_effect(env, operation)
    assert env.handler.requests.progress(result["approval_id"])["state"] == "indeterminate"
    env.now = NOW + timedelta(hours=1)
    env.json_registry.close()
    env.promotions.close()
    env.json_registry = SQLitePlaybookRegistry(tmp_path / "json.db")
    env.promotions = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotions.db")
    env.invoker = replace(env.invoker, registry=env.json_registry, autonomy_store=env.promotions)
    runner = replace(env.handler.plan_runner, historical_readonly_receipt=env.invoker.historical_receipt)
    runner._next_due = runner._next_native_receipt_due = runner._next_readonly_receipt_due = None
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("historical recovery redispatched"))
    assert runner.tick()
    progress = env.handler.requests.progress(result["approval_id"])
    assert progress["state"] == "completed", progress
    assert len(env.executor.calls) == 1
    assert_effect(env, operation)


@pytest.mark.parametrize("operation", ["activate", "promote"])
def test_consumed_but_uncommitted_change_remains_unresolved_without_reexecution(tmp_path, operation):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    def crash(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        raise ProviderOutcomeIndeterminate("private interruption before domain commit")
    env.executor.execute = crash
    approve(env, result)
    env.now = NOW + timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("consumed change redispatched"))
    env.handler.plan_runner.tick()
    assert env.handler.requests.progress(result["approval_id"])["state"] == "indeterminate"
    assert not env.promotions.list_all() and env.json_registry.active(PLAYBOOK) is None


@pytest.mark.parametrize("operation", ["activate", "promote"])
@pytest.mark.parametrize("damage", ["missing", "child", "authentication", "before"])
def test_matching_row_without_original_atomic_proof_cannot_close_historical_plan(tmp_path, operation, damage):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    def crash(request):
        # Leave the original concrete plan consumed, with only the domain
        # receipt committed. A separately completed execution-ledger receipt
        # is already independent evidence and legitimately closes its step.
        env.executor.calls.append(request)
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        raise ProviderOutcomeIndeterminate("private result lost before execution receipt")
    env.executor.execute = crash
    approve(env, result)
    if operation == "activate":
        connection = env.json_registry._connection
        table, column, key = "json_playbook_lifecycle_events", "governed_context_json", "governed_execution_id"
    else:
        connection = env.promotions._connection
        table, column, key = "playbook_autonomy_action_receipts", "context_json", "execution_id"
    execution_id = env.executor.calls[0].execution_id
    if damage == "missing":
        # Remove just the domain receipt, without modifying the independently
        # retained original signed decision or concrete execution ledger.
        if operation == "activate":
            connection.execute(f"UPDATE {table} SET {column}=NULL WHERE {key}=?", (execution_id,))
        else:
            connection.execute(f"DELETE FROM {table} WHERE {key}=?", (execution_id,))
    else:
        receipt = json.loads(connection.execute(f"SELECT {column} FROM {table} WHERE {key}=?", (execution_id,)).fetchone()[0])
        if damage == "before":
            receipt["before"] = {}
        else:
            receipt["proof"]["child_approval_id" if damage == "child" else "authentication_evidence_hash"] = "changed"
        connection.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?", (json.dumps(receipt), execution_id))
    env.now = NOW + timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("damaged receipt redispatched"))
    env.handler.plan_runner.tick()
    assert env.handler.requests.progress(result["approval_id"])["state"] == "indeterminate"


def test_revocation_and_retirement_remain_possible_after_selection_and_write_contract_withdrawal(tmp_path):
    env = environment(tmp_path)
    initial = env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    approve(env, initial)
    record, = env.promotions.list_all()
    env.selections = ()
    old = env.capabilities.get_current(capability_name="service.ticket.note.create", allow_pilot=False)
    env.capabilities.register(replace(old, version="2.0", lifecycle_status=CapabilityLifecycle.RETIRED))
    env.now += timedelta(hours=1)
    revoked = env.workflow.revoke_promotion(approval_id=record.approval_id, reason="acceptance_window_closed")
    approve(env, revoked)
    assert env.promotions.get(record.approval_id).status == "revoked"
    retired = env.workflow.retire(playbook_id=PLAYBOOK)
    approve(env, retired)
    assert env.json_registry.active(PLAYBOOK) is None


@pytest.mark.parametrize("missing", ["admin_policy", "selection", "requester_grant"])
def test_absent_enrollment_or_reviewed_target_creates_no_request_or_effect(tmp_path, missing):
    env = environment(tmp_path)
    if missing == "admin_policy":
        env.enrollment = None
    elif missing == "selection":
        env.selections = ()
    else:
        env.grants.revoke(CAPABILITY + ":worker")
    with pytest.raises(PermissionError):
        env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    assert not env.delivery.requests and not env.executor.calls
    assert not env.promotions.list_all() and env.json_registry.active(PLAYBOOK) is None


def test_noop_activation_is_rejected_before_issuing_or_consuming_a_plan(tmp_path):
    env = environment(tmp_path)
    env.json_registry.activate(PLAYBOOK, VERSION, actor="private-test-fixture")
    with pytest.raises(PermissionError, match="already active"):
        env.workflow.activate(playbook_id=PLAYBOOK, version=VERSION)
    assert not env.delivery.requests and not env.executor.calls


def test_registration_disabled_is_inert_and_does_not_create_authority():
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = Providers()
    assert register_actions(capabilities=registry, providers=providers, now=NOW, policy=None) is False
    assert register_actions(capabilities=registry, providers=providers, now=NOW,
        policy=validate_policy({**policy(), "enabled": False})) is False
    assert not registry.list_all() and not providers.list_all()
