"""Real signed Teams -> durable plan/claim -> exact grant/audit; no live systems."""
from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from kernel.capabilities import CapabilityLifecycle, CapabilityRisk, CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from kernel.owner_authorization_policy import OwnerPolicy
from orchestrator.contracts import OrchestrationResult, OrchestrationStatus, ExecutionStage
from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
from jason_runtime.authority_grant_actions import (
    ACTIONS, CREATE, REVOKE, PROVIDER, AuthorityGrantInvoker, AuthorityGrantWorkflow,
    register_actions, validate_policy,
)
from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
from test_registry_approval_policy import cap
from test_universal_plan_issuance import Delivery
from test_universal_teams_approval_runtime import NOW, setup, signed, click

TARGET = "service.ticket.search"
WRITE = "service.ticket.update"


def grant_policy():
    return {"schema_version": "1.0", "policy_version": "test-finite-v1", "enabled": True,
        "maximum_grant_seconds": 1800, "subject_kinds": ["service"], "target_routes": [
            {"permission": "observe", "risk_levels": ["low"],
             "registry_metadata": {"read_only": ["true"], "resource_types": ["service_ticket,ticket"]}},
            {"permission": "execute", "risk_levels": ["high"],
             "registry_metadata": {"write_capability": ["true"], "resource_types": ["service_ticket,ticket"]}}]}


class Providers:
    def __init__(self): self.items = []
    def register(self, value): self.items.append(value)
    def list_all(self): return self.items


class Executor:
    """Substitute only the central provider invocation, retain real claim and store."""
    def __init__(self, ledger):
        self.ledger = ledger
        self.invoker = None
        self.calls = []
        self.pause_before_invoke = None
    def execute(self, request):
        self.calls.append(request)
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = self.invoker.prepare_execution_plan(request=request, resolution=resolution)
        self.ledger.authorize_execution_plan(request, prepared.plan)
        if self.pause_before_invoke:
            self.pause_before_invoke(request)
        result = self.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        returned = OrchestrationResult(request.execution_id, request.correlation_id, request.capability_name,
            OrchestrationStatus.SUCCEEDED, ExecutionStage.COMPLETED, ("VERIFIED",), None,
            output=result.output, attempts=1, provider_id=PROVIDER)
        self.ledger.complete(request, returned)
        return returned


def environment(tmp_path):
    env = setup(tmp_path)
    authority = env.handler.service.teams_flow.resume_bridge.authority
    env.authority = authority
    env.now = NOW
    authority.clock = lambda: env.now
    env.execution_ledger = replace(env.execution_ledger, clock=lambda: env.now)
    env.owner = OwnerPolicy(True, "org", "tenant", "object-approver-a", "approver-a", "object-other-admin")
    env.enrollment = validate_policy(grant_policy())
    env.identities.put(IdentityRecord("worker", "service", "org"))
    env.identities.put(IdentityRecord("target-service", "service", "org"))
    env.bindings.put(MicrosoftIdentityBinding("tenant", "object-approver-a", "approver-a", client_id=None))
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    registry.register(cap(TARGET, risk_level=CapabilityRisk.LOW,
        metadata={"read_only": "true", "resource_types": "service_ticket,ticket", "operation": "search"}))
    registry.register(cap(WRITE, risk_level=CapabilityRisk.HIGH,
        metadata={"read_only": "false", "write_capability": "true", "resource_types": "service_ticket,ticket", "operation": "update"}))
    register_actions(capabilities=registry, providers=Providers(), now=NOW, policy=env.enrollment)
    for action in ACTIONS:
        for actor in ("worker", "approver-a"):
            env.grants.put(AuthorityGrant(action + ":" + actor, actor, action, "org", None,
                PermissionMode.EXECUTE, approval_required=actor == "worker"))
    doc = {"schema_version": "2.0", "policy_version": "signed-authority-v1", "enabled": True,
        "organizations": {"org": {"role_members": {"owner": ["approver-a"]},
            "class_roles": {"owner": ["owner"]}, "disabled_principals": [], "max_risk": 3,
            "production_allowed": True, "request_retention_allowed": True, "max_ttl_seconds": 1800,
            "routes": [{"id": "finite-authority", "approval_classes": ["owner"], "risk_levels": ["critical"],
                "data_classifications": ["internal"], "permission_modes": ["execute"],
                "registry_metadata": {"resource_types": ["authority_grant"], "operation": ["create", "revoke"],
                    "authority_enrollment": ["true"]}, "requester_kinds": ["service"]}],
            "service_requesters": {"worker": {"microsoft_tenant_id": "tenant", "maximum_plan_steps": 4,
                "route_ids": ["finite-authority"], "client_ids": [None]}}}}}
    env.policy.write_text(json.dumps(doc))
    env.policy.chmod(0o600)
    executor = Executor(env.execution_ledger)
    h = build_universal_teams_approval_runtime(mode="enforced", database_path=tmp_path / "plans.db",
        policy_path=env.policy, bindings=env.bindings, identities=env.identities, grants=env.grants,
        formal_approvals=env.approvals, authority=authority, authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({"registered-gateway"}), orchestrator=executor,
        governed_execution_ledger=env.execution_ledger, clock=lambda: env.now, capabilities=registry)
    delivery = Delivery()
    issuer = UniversalPlanIssuer(h, h.policy, authority, registry, env.bindings, delivery,
        clock=lambda: env.now, approval_id_factory=lambda: "planapproval-" + uuid4().hex)
    env.handler = replace(h, issuer=issuer)
    invoker = AuthorityGrantInvoker(lambda: env.handler, authority, registry, env.execution_ledger,
        policy_loader=lambda: env.enrollment, owner_loader=lambda: env.owner, clock=lambda: env.now)
    executor.invoker = invoker
    env.handler.plan_runner.readonly_recovery_selector = (
        lambda steps: bool(steps) and all(step.capability_name in ACTIONS for step in steps))
    env.handler.plan_runner.historical_readonly_receipt = invoker.historical_receipt
    env.workflow = AuthorityGrantWorkflow(issuer, invoker, AutonomousPrincipal("worker", "org"), clock=lambda: env.now)
    env.executor, env.invoker, env.registry, env.delivery = executor, invoker, registry, delivery
    return env


def create(env, **changes):
    return env.workflow.create(**{"subject_id": "target-service", "capability": TARGET,
        "permission": "observe", "approval_required": False, "client_id": "client-test", **changes})


def approve(env, result, *, decision="approve"):
    plan = env.handler.proposals.require(result["approval_id"])
    response = click(env, signed(env, plan, decision=decision, issued_at=env.now.isoformat(),
        expires_at=(env.now + timedelta(seconds=90)).isoformat()))
    env.now += timedelta(seconds=5)
    env.handler.plan_runner.tick()
    return response


def test_real_signed_owner_decision_creates_exact_finite_observe_grant_and_audit(tmp_path):
    env = environment(tmp_path)
    result = create(env)
    assert result["status"] == "awaiting_approval" and result["authority_changed"] is False
    assert not env.grants.list_for_subject("target-service")
    assert not env.executor.calls
    approve(env, result)
    progress = env.handler.requests.progress(result["approval_id"])
    assert progress["state"] == "completed", progress
    grant = env.grants.get(result["grant_id"])
    assert grant.client_id == "client-test" and grant.permission is PermissionMode.OBSERVE
    assert grant.effective_until == NOW + timedelta(minutes=30)
    assert grant.approval_required is False
    rows = env.grants.store.connection.execute("SELECT event_type,reason_codes FROM authority_audit").fetchall()
    events = [row for row in rows if row[0] == "authority.grant.created"]
    assert len(events) == 1 and result["approval_id"] in events[0][1]
    assert "AUTHENTICATION_EVIDENCE:" in events[0][1]
    evidence = env.execution_ledger.evidence(env.executor.calls[0].approval_id)
    assert json.loads(evidence["result_json"])["output"]["status"] == "verified"


def test_execute_grant_preserves_per_action_approval_and_signed_revoke_lifecycle(tmp_path):
    env = environment(tmp_path)
    result = create(env, capability=WRITE, permission="execute", approval_required=True)
    approve(env, result)
    grant = env.grants.get(result["grant_id"])
    assert grant is not None and grant.approval_required
    revoked = env.workflow.revoke(grant_id=grant.grant_id)
    assert env.grants.get(grant.grant_id).status == "active"
    approve(env, revoked)
    progress = env.handler.requests.progress(revoked["approval_id"])
    assert progress["state"] == "completed", progress
    assert env.grants.get(grant.grant_id).status == "revoked"


def test_deny_and_replayed_vote_never_change_authority(tmp_path):
    env = environment(tmp_path)
    result = create(env)
    plan = env.handler.proposals.require(result["approval_id"])
    envelope = signed(env, plan, decision="deny")
    click(env, envelope)
    env.handler.plan_runner.tick()
    assert env.grants.get(result["grant_id"]) is None
    with pytest.raises((PermissionError, ValueError)):
        click(env, envelope)


@pytest.mark.parametrize("changes", [
    {"client_id": None}, {"client_id": "*"}, {"subject_id": "approver-a"},
    {"permission": "administer"}, {"permission": "execute", "approval_required": False},
    {"duration_seconds": 0}, {"duration_seconds": 1801}, {"duration_seconds": True},
    {"capability": CREATE}, {"capability": WRITE, "permission": "observe"},
])
def test_unreviewed_or_expanded_scope_denied_before_card(tmp_path, changes):
    env = environment(tmp_path)
    with pytest.raises((PermissionError, ValueError)):
        create(env, **changes)
    assert not env.delivery.requests and not env.grants.list_for_subject("target-service")


@pytest.mark.parametrize("drift", ["owner", "tenant", "subject", "target_contract", "policy", "requester_grant", "owner_grant", "expiry"])
def test_current_identity_authority_contract_and_policy_rechecked_after_click(tmp_path, drift):
    env = environment(tmp_path)
    result = create(env)
    plan = env.handler.proposals.require(result["approval_id"])
    click(env, signed(env, plan))
    if drift == "owner": env.owner = replace(env.owner, owner_principal="approver-b")
    elif drift == "tenant": env.owner = replace(env.owner, tenant="foreign-tenant")
    elif drift == "subject": env.identities.put(IdentityRecord("target-service", "service", "foreign-org"))
    elif drift == "target_contract":
        env.registry.register(replace(env.registry.get_current(capability_name=TARGET, allow_pilot=False), version="2.0"))
    elif drift == "policy": env.enrollment = validate_policy({**grant_policy(), "policy_version": "changed"})
    elif drift == "requester_grant": env.grants.revoke(CREATE + ":worker")
    elif drift == "owner_grant": env.grants.revoke(CREATE + ":approver-a")
    elif drift == "expiry": env.now = NOW + timedelta(hours=1)
    env.handler.plan_runner.tick()
    assert env.grants.get(result["grant_id"]) is None
    assert env.handler.requests.progress(result["approval_id"])["state"] != "completed"


def test_changed_arguments_after_consumption_fail_before_mutation(tmp_path):
    env = environment(tmp_path)
    result = create(env)
    def tamper(request):
        changed = replace(request, arguments={**request.arguments, "client_id": "foreign-client"})
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        with pytest.raises(PermissionError):
            env.invoker.prepare_execution_plan(request=changed, resolution=resolution)
    env.executor.pause_before_invoke = tamper
    approve(env, result)
    assert env.grants.get(result["grant_id"]).client_id == "client-test"


def test_missing_consumed_plan_cannot_write_even_after_signed_approval(tmp_path):
    env = environment(tmp_path)
    result = create(env)
    def no_consume(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        with pytest.raises(PermissionError, match="consumed"):
            env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        raise PermissionError("test stopped without consumption")
    env.executor.execute = no_consume
    approve(env, result)
    assert env.grants.get(result["grant_id"]) is None


def test_atomic_store_never_overwrites_revocation_and_is_read_only_safe(tmp_path):
    from kernel.identity_authority import SQLiteIdentityAuthorityStore, SQLiteAuthorityGrantRepository
    env = environment(tmp_path)
    result = create(env)
    approve(env, result)
    current = env.grants.get(result["grant_id"])
    audit = {"event_type": "authority.grant.revoked", "correlation_id": "test", "principal_id": "approver-a",
        "organization_id": "org", "capability": TARGET, "outcome": "succeeded", "reason_codes": ("TEST",)}
    assert env.grants.compare_and_set(expected=current, record=replace(current, status="revoked"), audit_event=audit)
    with pytest.raises(PermissionError):
        env.grants.compare_and_set(expected=None, record=current, audit_event=audit)
    ro = SQLiteIdentityAuthorityStore(env.grants.store.path, read_only=True)
    with pytest.raises(PermissionError, match="read-only"):
        SQLiteAuthorityGrantRepository(ro).compare_and_set(expected=None, record=current, audit_event=audit)
    ro.close()


def test_no_requester_enrollment_means_no_card_and_no_self_grant(tmp_path):
    env = environment(tmp_path)
    env.grants.revoke(CREATE + ":worker")
    with pytest.raises(PermissionError, match="authority"):
        create(env)
    assert not env.delivery.requests and not env.grants.list_for_subject("target-service")


def test_disabled_registration_is_inert_and_registration_creates_no_grants(tmp_path):
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    assert not register_actions(capabilities=registry, providers=Providers(), now=NOW,
        policy=validate_policy({**grant_policy(), "enabled": False}))
    assert not registry.list_all()


@pytest.mark.parametrize("drift", ["disabled_subject", "retired_capability", "tighter_routes", "shorter_duration", "expired_grant"])
def test_exact_revoke_remains_possible_after_create_eligibility_changes(tmp_path, drift):
    env = environment(tmp_path)
    created = create(env)
    approve(env, created)
    if drift == "disabled_subject":
        env.identities.put(IdentityRecord("target-service", "service", "org", status="disabled"))
    elif drift == "retired_capability":
        env.registry.register(replace(env.registry.get_current(capability_name=TARGET, allow_pilot=False),
            version="2.0", lifecycle_status=CapabilityLifecycle.RETIRED))
    elif drift in {"tighter_routes", "shorter_duration"}:
        document = grant_policy()
        document["policy_version"] = "tightened-create-policy"
        if drift == "tighter_routes":
            document["target_routes"][0]["registry_metadata"]["resource_types"] = ["another_read_resource"]
        else:
            document["maximum_grant_seconds"] = 600
        env.enrollment = validate_policy(document)
    else:
        env.now += timedelta(hours=1)
    requested = env.workflow.revoke(grant_id=created["grant_id"])
    assert env.grants.get(created["grant_id"]).status == "active"
    approve(env, requested)
    progress = env.handler.requests.progress(requested["approval_id"])
    assert progress["state"] == "completed", progress
    assert env.grants.get(created["grant_id"]).status == "revoked"


@pytest.mark.parametrize("lost_at", ["before_execution_receipt", "before_plan_receipt"])
def test_actual_worker_recovers_committed_grant_after_restart_and_expiry_without_dispatch(tmp_path, lost_at):
    from orchestrator.service import ProviderOutcomeIndeterminate
    env = environment(tmp_path)
    created = create(env)
    original_execute = env.executor.execute
    def crash(request):
        if lost_at == "before_execution_receipt":
            resolution = SimpleNamespace(selected_provider_id=PROVIDER)
            prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
            env.execution_ledger.authorize_execution_plan(request, prepared.plan)
            env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        else:
            original_execute(request)
        raise ProviderOutcomeIndeterminate("synthetic process interruption after committed grant")
    env.executor.execute = crash
    approve(env, created)
    assert env.grants.get(created["grant_id"]) is not None
    progress = env.handler.requests.progress(created["approval_id"])
    assert progress["state"] == "indeterminate", progress
    # Rebuild the same existing runner from its durable repositories. No mutation
    # callback can run after restart, and the original decision is now expired.
    env.now = NOW + timedelta(hours=1)
    old = env.handler.plan_runner
    restarted = replace(old)
    restarted._next_due = None
    restarted._next_native_receipt_due = None
    restarted._next_readonly_receipt_due = None
    def forbidden(_):
        raise AssertionError("historical recovery must never redispatch the grant action")
    env.executor.execute = forbidden
    assert restarted.tick()
    progress = env.handler.requests.progress(created["approval_id"])
    assert progress["state"] == "completed", progress
    audit = env.grants.store.connection.execute(
        "SELECT count(*) FROM authority_audit WHERE event_type='authority.grant.created'").fetchone()[0]
    assert audit == 1


def test_consumed_but_uncommitted_grant_never_reexecutes_during_historical_recovery(tmp_path):
    from orchestrator.service import ProviderOutcomeIndeterminate
    env = environment(tmp_path)
    created = create(env)
    def crash(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        raise ProviderOutcomeIndeterminate("synthetic interruption before any grant change")
    env.executor.execute = crash
    approve(env, created)
    assert env.grants.get(created["grant_id"]) is None
    env.now += timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("no redispatch"))
    env.handler.plan_runner.tick()
    assert env.grants.get(created["grant_id"]) is None
    assert env.handler.requests.progress(created["approval_id"])["state"] == "indeterminate"


def test_existing_mcp_request_uses_same_workflow_without_direct_mutation(tmp_path, monkeypatch):
    from jason_mcp import server
    env = environment(tmp_path)
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(authority_grant_workflow=env.workflow))
    monkeypatch.setattr(server, "_authority_admin_owner", lambda: ("approver-a", "org"))
    requested = server.grant_exact_authority(subject_id="target-service", capability=TARGET,
        permission="observe", approval_required=False, client_id="client-test", duration_seconds=600)
    assert requested["status"] == "awaiting_approval"
    assert env.grants.get(requested["grant_id"]) is None
    approve(env, requested)
    assert env.grants.get(requested["grant_id"]).effective_until == NOW + timedelta(minutes=10)
    revocation = server.revoke_exact_authority_grant(requested["grant_id"])
    assert env.grants.get(requested["grant_id"]).status == "active"
    approve(env, revocation)
    assert env.grants.get(requested["grant_id"]).status == "revoked"


def test_mcp_has_no_direct_or_catalog_fallback_without_enrollment(tmp_path, monkeypatch):
    from jason_mcp import server
    env = environment(tmp_path)
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(identity_authority=env.authority))
    monkeypatch.setattr(server, "_authority_admin_owner", lambda: ("approver-a", "org"))
    result = server.grant_exact_authority(subject_id="target-service", capability=TARGET, client_id="client-test")
    assert result["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert server.revoke_exact_authority_grant("legacy-grant")["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    def reject(): raise PermissionError("AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED")
    monkeypatch.setattr(server, "_authority_admin_owner", reject)
    assert server.grant_exact_authority(subject_id="target-service", capability=TARGET)["error_code"] == "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"
    assert not env.grants.list_for_subject("target-service")


@pytest.mark.parametrize("invalid", [False, True])
def test_batch_has_one_card_unique_child_claims_and_no_partial_invalid_issuance(tmp_path, invalid):
    env = environment(tmp_path)
    extra = {"subject_id": "target-service", "capability": WRITE, "client_id": "client-test",
             "permission": "execute", "approval_required": not invalid}
    if invalid:
        with pytest.raises(PermissionError):
            create(env, additional_grants=[extra])
        assert not env.delivery.requests and not env.grants.list_for_subject("target-service")
    else:
        result = create(env, additional_grants=[extra])
        assert len(env.delivery.requests) == 1 and len(result["grant_ids"]) == 2
        assert not env.grants.list_for_subject("target-service")
        summary = env.delivery.requests[0].presentation.summary
        assert TARGET in summary and WRITE in summary and "client-test" in summary
        approve(env, result)
        assert len(env.grants.list_for_subject("target-service")) == 2
        assert len({r.approval_id for r in env.executor.calls}) == 2
        assert env.handler.requests.progress(result["approval_id"])["state"] == "completed"


def test_batch_rejects_duplicate_scope_before_any_delivery(tmp_path):
    env = environment(tmp_path)
    with pytest.raises(PermissionError, match="duplicate"):
        create(env, additional_grants=[{"subject_id": "target-service", "capability": TARGET,
            "client_id": "client-test", "permission": "observe", "approval_required": False}])
    assert not env.delivery.requests and not env.grants.list_for_subject("target-service")


@pytest.mark.parametrize("damage", ["missing", "wrong_child", "wrong_auth_hash"])
def test_grant_row_without_exact_atomic_audit_never_completes_historical_plan(tmp_path, damage):
    from orchestrator.service import ProviderOutcomeIndeterminate
    env = environment(tmp_path)
    requested = create(env)
    def crash(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        raise ProviderOutcomeIndeterminate("lost result after atomic commit")
    env.executor.execute = crash
    approve(env, requested)
    db = env.grants.store.connection
    with db:
        if damage == "missing":
            db.execute("DELETE FROM authority_audit WHERE event_type='authority.grant.created'")
        else:
            row = db.execute("SELECT event_id,reason_codes FROM authority_audit WHERE event_type='authority.grant.created'").fetchone()
            reasons = json.loads(row[1])
            prefix = "CHILD_APPROVAL:" if damage == "wrong_child" else "AUTHENTICATION_EVIDENCE:"
            reasons = [prefix + "incorrect" if r.startswith(prefix) else r for r in reasons]
            db.execute("UPDATE authority_audit SET reason_codes=? WHERE event_id=?", (json.dumps(reasons), row[0]))
    env.now += timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("no redispatch"))
    env.handler.plan_runner.tick()
    assert env.grants.get(requested["grant_id"]) is not None
    assert env.handler.requests.progress(requested["approval_id"])["state"] == "indeterminate"


@pytest.mark.parametrize("field", ["parent_approval_id", "child_approval_id", "execution_id", "plan_fingerprint", "execution_plan_fingerprint"])
def test_typed_historical_receipt_cannot_rebind_to_another_claim(tmp_path, field):
    from orchestrator.service import ProviderOutcomeIndeterminate
    env = environment(tmp_path)
    requested = create(env)
    def crash(request):
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = env.invoker.prepare_execution_plan(request=request, resolution=resolution)
        env.execution_ledger.authorize_execution_plan(request, prepared.plan)
        env.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        raise ProviderOutcomeIndeterminate("lost committed result")
    env.executor.execute = crash
    approve(env, requested)
    real = env.invoker.historical_receipt
    env.handler.plan_runner.historical_readonly_receipt = lambda r: replace(real(r), **{field: "incorrect"})
    env.now += timedelta(hours=1)
    env.executor.execute = lambda _: (_ for _ in ()).throw(AssertionError("no redispatch"))
    env.handler.plan_runner.tick()
    assert env.handler.requests.progress(requested["approval_id"])["state"] != "completed"



def test_missing_atomic_authority_audit_rolls_back_grant_creation(tmp_path):
    env = environment(tmp_path)
    requested = create(env)
    # Only the private disposable DB is damaged; INSERT and audit share a transaction.
    env.grants.store.connection.execute("DROP TABLE authority_audit")
    env.grants.store.connection.commit()
    approve(env, requested)
    assert env.grants.get(requested["grant_id"]) is None
    assert env.handler.requests.progress(requested["approval_id"])["state"] != "completed"


def test_unknown_target_never_delivers_card_or_creates_grant(tmp_path):
    env = environment(tmp_path)
    with pytest.raises((PermissionError, ValueError, LookupError)):
        create(env, capability="unregistered.resource.read")
    assert not env.delivery.requests and not env.grants.list_for_subject("target-service")


def test_disabled_owner_identity_cannot_authorize_pending_enrollment(tmp_path):
    env = environment(tmp_path)
    requested = create(env)
    env.identities.put(IdentityRecord("approver-a", "human", "org", status="disabled"))
    with pytest.raises(PermissionError):
        approve(env, requested)
    assert env.grants.get(requested["grant_id"]) is None



def test_disabled_example_covers_all_four_existing_activity_grant_contracts():
    from pathlib import Path
    from orchestrator.provider_read_capability_catalog import _capability_definitions
    from orchestrator.provider_mutation_capability_catalog import autotask_mutation_capability_definitions
    document = json.loads((Path(__file__).resolve().parents[3] / "config/authority-grant-actions.example.json").read_text())
    assert document["enabled"] is False
    reviewed = validate_policy({**document, "enabled": True})
    catalog = {c.capability_name: c for c in (*_capability_definitions(NOW),
               *autotask_mutation_capability_definitions(now=NOW))}
    for name, permission in (("service.ticket.search", "observe"), ("service.ticket.notes.search", "observe"),
            ("service.ticket.note.create", "execute"), ("service.ticket.note.update", "execute")):
        assert name in catalog
        definition = replace(catalog[name], lifecycle_status=CapabilityLifecycle.ACTIVE)
        assert reviewed.allows(definition, permission, "service"), (name, definition.metadata)
