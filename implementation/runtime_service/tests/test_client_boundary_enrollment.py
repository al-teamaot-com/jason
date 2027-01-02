"""Existing signed Teams issuance and execution-ledger fixtures; disposable store only."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.client_boundaries import (
    SQLiteClientBoundaryRepository, SQLiteClientBoundaryStore, SQLiteOnboardingTransactionRepository,
)
from kernel.client_boundaries.enrollment import WholeOrganizationMapping
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from kernel.owner_authorization_policy import OwnerPolicy
from orchestrator.contracts import OrchestrationResult, OrchestrationStatus, ExecutionStage
from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
from jason_runtime.client_boundary_enrollment import (
    CAPABILITY, PROVIDER, BoundaryEnrollmentInvoker, BoundaryEnrollmentWorkflow, register_action,
)
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime
from test_authority_grant_actions import Providers, approve
from test_universal_plan_issuance import Delivery
from test_universal_teams_approval_runtime import NOW, setup, signed, click


class Executor:
    def __init__(self, ledger):
        self.ledger = ledger
        self.invoker = None
        self.calls = []
        self.consume = True

    def execute(self, request):
        self.calls.append(request)
        resolution = SimpleNamespace(selected_provider_id=PROVIDER)
        prepared = self.invoker.prepare_execution_plan(request=request, resolution=resolution)
        if self.consume:
            self.ledger.authorize_execution_plan(request, prepared.plan)
        result = self.invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=prepared)
        returned = OrchestrationResult(request.execution_id, request.correlation_id, request.capability_name,
            OrchestrationStatus.SUCCEEDED, ExecutionStage.COMPLETED, ("VERIFIED",), None,
            output=result.output, attempts=1, provider_id=PROVIDER)
        self.ledger.complete(request, returned)
        return returned


def environment(tmp_path):
    env = setup(tmp_path)
    authority = env.handler.service.teams_flow.resume_bridge.authority
    env.now = NOW
    authority.clock = lambda: env.now
    env.execution_ledger = replace(env.execution_ledger, clock=lambda: env.now)
    env.owner = OwnerPolicy(True, "org", "tenant", "object-approver-a", "approver-a", "object-other-admin")
    env.mapping = WholeOrganizationMapping("client-fixture", "provider-fixture", "org-exact",
        "example.test", "whole-org-read", "existing-app")
    env.live = env.mapping
    env.policy_digest = "a" * 64
    env.writer_opens = 0
    env.identities.put(IdentityRecord("worker", "service", "org"))
    env.bindings.put(MicrosoftIdentityBinding("tenant", "object-approver-a", "approver-a", client_id=None))
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = Providers()
    assert not register_action(capabilities=registry, providers=providers, now=NOW, admitted_scope=None)
    assert register_action(capabilities=registry, providers=providers, now=NOW, admitted_scope=env.mapping)
    assert registry.get_current(capability_name=CAPABILITY, allow_pilot=False).metadata["mcp_action_enabled"] == "false"
    for actor in ("worker", "approver-a"):
        env.grants.put(AuthorityGrant(CAPABILITY + ":" + actor, actor, CAPABILITY, "org", None,
            PermissionMode.EXECUTE, approval_required=actor == "worker"))
    doc = {"schema_version": "2.0", "policy_version": "signed-boundary-fixture", "enabled": True,
        "organizations": {"org": {"role_members": {"owner": ["approver-a"]},
            "class_roles": {"owner": ["owner"]}, "disabled_principals": [], "max_risk": 3,
            "production_allowed": True, "request_retention_allowed": True, "max_ttl_seconds": 1800,
            "routes": [{"id": "boundary-create", "approval_classes": ["owner"], "risk_levels": ["critical"],
                "data_classifications": ["internal"], "permission_modes": ["execute"],
                "registry_metadata": {"resource_types": ["client_boundary"], "operation": ["create"],
                    "boundary_enrollment": ["true"]}, "requester_kinds": ["service"]}],
            "service_requesters": {"worker": {"microsoft_tenant_id": "tenant", "maximum_plan_steps": 1,
                "route_ids": ["boundary-create"], "client_ids": [None]}}}}}
    env.policy.write_text(json.dumps(doc))
    env.policy.chmod(0o600)
    executor = Executor(env.execution_ledger)
    handler = build_universal_teams_approval_runtime(mode="enforced", database_path=tmp_path / "plans.db",
        policy_path=env.policy, bindings=env.bindings, identities=env.identities, grants=env.grants,
        formal_approvals=env.approvals, authority=authority, authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({"registered-gateway"}), orchestrator=executor,
        governed_execution_ledger=env.execution_ledger, clock=lambda: env.now, capabilities=registry)
    issuer = UniversalPlanIssuer(handler, handler.policy, authority, registry, env.bindings, Delivery(),
        clock=lambda: env.now, approval_id_factory=lambda: "planapproval-" + uuid4().hex)
    env.handler = replace(handler, issuer=issuer)
    path = tmp_path / "client-boundaries.sqlite3"
    SQLiteClientBoundaryStore(path).close()

    @contextmanager
    def reader():
        store = SQLiteClientBoundaryStore(path, read_only=True)
        try:
            yield SQLiteClientBoundaryRepository(store), SQLiteOnboardingTransactionRepository(store)
        finally:
            store.close()

    @contextmanager
    def writer():
        env.writer_opens += 1
        store = SQLiteClientBoundaryStore(path)
        try:
            yield SQLiteClientBoundaryRepository(store)
        finally:
            store.close()

    invoker = BoundaryEnrollmentInvoker(lambda: env.handler, authority, env.execution_ledger,
        lambda: env.owner, lambda: env.mapping, lambda scope: env.live,
        reader, writer, lambda: env.policy_digest, clock=lambda: env.now)
    executor.invoker = invoker
    env.invoker, env.executor, env.reader = invoker, executor, reader
    env.handler.plan_runner.readonly_recovery_selector = (
        lambda steps: bool(steps) and all(step.capability_name == CAPABILITY for step in steps))
    env.handler.plan_runner.historical_readonly_receipt = invoker.historical_receipt
    env.workflow = BoundaryEnrollmentWorkflow(issuer, invoker, AutonomousPrincipal("worker", "org"))
    return env


def current(env):
    with env.reader() as (repo, _):
        return repo.find_active_for_client(client_id="client-fixture", provider="provider-fixture")


def test_existing_signed_plan_creates_one_exact_boundary(tmp_path):
    env = environment(tmp_path)
    result = env.workflow.submit()
    assert result["status"] == "awaiting_approval" and not result["boundary_changed"]
    assert current(env) is None and env.writer_opens == 0
    approve(env, result)
    progress = env.handler.requests.progress(result["approval_id"])
    assert progress["state"] == "completed", progress
    assert current(env).external_tenant_id == env.mapping.external_tenant_id
    assert env.writer_opens == 1
    with env.reader() as (repo, transactions):
        boundary = current(env)
        assert repo.find_active_for_external_tenant(provider=env.mapping.provider,
            external_tenant_id=env.mapping.external_tenant_id) == boundary
        assert transactions.get(boundary.consent_transaction_id).correlation_id.startswith("boundary-enrollment-")


@pytest.mark.parametrize("failure", ["denied", "scope", "policy", "provider", "owner", "unconsumed"])
def test_missing_or_changed_authority_and_proof_cannot_open_writer(tmp_path, failure):
    env = environment(tmp_path)
    result = env.workflow.submit()
    plan = env.handler.proposals.require(result["approval_id"])
    click(env, signed(env, plan, decision="deny" if failure == "denied" else "approve"))
    if failure == "scope":
        env.mapping = replace(env.mapping, external_tenant_id="changed")
    elif failure == "policy":
        env.policy_digest = "b" * 64
    elif failure == "provider":
        env.live = replace(env.live, external_tenant_id="changed")
    elif failure == "owner":
        env.owner = replace(env.owner, owner_principal="other")
    elif failure == "unconsumed":
        env.executor.consume = False
    env.now += timedelta(seconds=5)
    env.handler.plan_runner.tick()
    assert current(env) is None and env.writer_opens == 0


def test_unadmitted_scope_is_inert(tmp_path):
    env = environment(tmp_path)
    env.mapping = None
    with pytest.raises(PermissionError, match="not enrolled"):
        env.workflow.submit()
    assert current(env) is None and env.writer_opens == 0


@pytest.mark.parametrize("seconds, writes", [(1, 0), (900, 1)])
def test_separately_admitted_mapping_authority_must_remain_current(tmp_path, seconds, writes):
    env = environment(tmp_path)
    original = env.grants.get(CAPABILITY + ":worker")
    env.grants.revoke(original.grant_id)
    env.grants.put(replace(original, grant_id="independently-approved-fixture",
                           effective_from=env.now, effective_until=env.now + timedelta(seconds=seconds)))
    approve(env, env.workflow.submit())
    assert env.grants.get(original.grant_id).status == "revoked"
    assert env.writer_opens == writes
    assert bool(current(env)) == bool(writes)
