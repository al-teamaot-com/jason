"""Existing worker/registry integration with private authority and fake providers.

The real request factory, client-bound governed ports, promotion checks, JSON
interpreter and SQLite checkpoints are exercised. All identities, approvals,
provider responses and policy publications are isolated synthetic fixtures.
"""
from dataclasses import replace
from datetime import timedelta
from itertools import count
import json
import os
from types import SimpleNamespace

import pytest

from autonomous_remediation.autonomous_principal import (
    AutonomousPrincipal, AutonomousRequestFactory,
)
from autonomous_remediation.playbook_autonomy_approval import PlaybookAutonomyApproval
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from autonomous_remediation.test_autonomous_observe_principal import _capability as read_definition
from autonomous_remediation.test_autonomous_principal import capability as write_definition
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.identity_authority import (
    AuthorityGrant, IdentityAuthorityService, IdentityRecord, PermissionMode,
)
from kernel.identity_authority.repositories import (
    InMemoryApprovalRepository, InMemoryAuthorityGrantRepository, InMemoryIdentityRepository,
)
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from jason_runtime.autonomy_worker_runtime import OperationalAutonomyMaintenance, SQLiteOperationalWorkStore
from jason_runtime.json_activity_worker import RegisteredJsonActivityProjection
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from jason_runtime.managed_ticket_notes import render_activity_chunks
from implementation.runtime_service.tests.test_autonomy_worker_runtime import (
    Actions, Reads, PromotionStore, candidate,
)
from implementation.runtime_service.tests.test_json_governed_mutation_bridge import (
    NOW, activity_batch_case, close_activity_batch,
)
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import Queue, publish


class Audit:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append((kind, payload))


def isolated_factory(path, promotion, *, grant_client="777"):
    identities = InMemoryIdentityRepository()
    grants = InMemoryAuthorityGrantRepository()
    approvals = InMemoryApprovalRepository()
    identities.put(IdentityRecord("jason-autonomy-worker", "service", "aot"))
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    for name in ("service.ticket.search", "service.ticket.notes.search",
                 "service.ticket.note.create", "service.ticket.note.update"):
        writing = name in {"service.ticket.note.create", "service.ticket.note.update"}
        definition = write_definition() if writing else read_definition()
        capabilities.register(replace(definition, capability_name=name,
                                      client_isolation_required=True))
        grants.put(AuthorityGrant(
            grant_id="synthetic-" + name, subject_id="jason-autonomy-worker",
            capability=name, organization_id="aot", client_id=grant_client,
            permission=PermissionMode.EXECUTE if writing else PermissionMode.OBSERVE,
            approval_required=writing))
    authority = IdentityAuthorityService(identities=identities, grants=grants, approvals=approvals)
    ledger = SQLiteGovernedExecutionLedger(str(path/"isolated-governed.sqlite3"))
    ledger.initialize()
    return AutonomousRequestFactory(principal=AutonomousPrincipal(), authority=authority,
        capabilities=capabilities, approvals=approvals, execution_ledger=ledger,
        promotion_store=promotion)


@pytest.fixture
def activity_case(tmp_path):
    cases = []

    def create(*, rows=1, in_queue=True, active=True, enabled=True, grant_client="777"):
        directory = tmp_path/str(len(cases))
        directory.mkdir(mode=0o700)
        c = activity_batch_case(directory, rows=rows)
        cases.append(c)
        c.root = directory
        c.registry = SQLitePlaybookRegistry(directory/"registry.sqlite3")
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if active:
            c.registry.activate(c.document.playbook_id, c.document.version,
                actor="synthetic-owner", expected_fingerprint=c.document.fingerprint)
        c.row = {"playbook_id":c.document.playbook_id, "version":c.document.version,
            "fingerprint":c.document.fingerprint, "client_id":"777", "target_id":"321",
            "allowed_read_capabilities":["service.ticket.search", "service.ticket.notes.search"],
            "enabled":enabled, "selector_context":{"target_type":"ticket",
                "legacy_ticket_hold":"true", "creator_resource_id":"950", "max_actions":"8"}}
        c.policy = ReviewedShadowPolicyFile(directory/"selection.json", trusted_uid=os.geteuid())
        publish(c.policy.path, [c.row])
        # Both routes are promoted so selection must actually suppress legacy.
        c.promotion.put(PlaybookAutonomyApproval(approval_id="synthetic-legacy-activity",
            playbook_id="jason_activity_log", playbook_version="1.0.0",
            policy_id="playbook-autonomy:jason_activity_log",
            allowed_capabilities=("service.ticket.note.create", "service.ticket.note.update"),
            approved_by="synthetic-owner", approved_at=NOW-timedelta(minutes=1),
            expires_at=NOW+timedelta(hours=1)))
        c.factory = isolated_factory(directory, c.promotion, grant_client=grant_client)
        c.requests = []
        c.after_read = None
        c.wrong_correlation = False

        class ProviderTransport:
            def execute(self, request):
                assert request.principal_id == "jason-autonomy-worker"
                assert request.client_id == "777"
                c.requests.append(request)
                if request.permission_mode == "observe":
                    evidence = c.reads.execute(request.capability_name, request.arguments)
                    result = SimpleNamespace(status=SimpleNamespace(value=evidence["status"]),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-autotask",
                        execution_id=request.execution_id,
                        correlation_id="foreign" if c.wrong_correlation else request.correlation_id,
                        capability_name=request.capability_name, reason_codes=(), error_code=None,
                        output=evidence["evidence"])
                    callback, c.after_read = c.after_read, None
                    if callback is not None:
                        callback()
                    return result
                assert request.permission_mode == "execute" and request.approval_present
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                return c.provider.execute(request)

        c.transport = ProviderTransport()
        c.new_adapter = lambda: RegisteredJsonActivityProjection(
            policy=c.policy, registry_path=directory/"registry.sqlite3",
            request_factory=c.factory, orchestrator=c.transport, promotion_store=c.promotion)
        c.adapter = c.new_adapter()
        item = replace(candidate(), resource_id="321", context={
            **candidate().context, **c.reads.ticket})
        c.queue = Queue(item) if in_queue else Queue()
        c.legacy_actions = Actions()
        c.audit = Audit()

        def worker():
            ticks = count(0, 31)
            return OperationalAutonomyMaintenance(queue_source=c.queue, reads=Reads(),
                actions=c.legacy_actions, store=c.work_store, promotion_store=c.promotion,
                interval_seconds=30, monotonic=lambda:next(ticks), audit=c.audit,
                legacy_ticket_holds=c.policy.legacy_ticket_holds, registered_activity=c.adapter)
        c.new_worker = worker
        c.worker = worker()
        return c

    yield create
    for c in reversed(cases):
        c.registry.close()
        close_activity_batch(c)


def projected(c):
    return {note["title"]:note["description"] for note in c.reads.notes}


def expected(c):
    return dict(render_activity_chunks(c.work_store.ticket_activity(321)))


def sync_events(c):
    return [data for kind,data in c.audit.events if kind == "jason_activity.json.sync"]


def test_existing_worker_creates_current_appends_rolls_over_without_legacy_duplicate(activity_case):
    c = activity_case()
    c.worker.tick()
    assert projected(c) == expected(c) and len(c.provider.calls) == 1
    assert c.provider.calls[0].capability_name == "service.ticket.note.create"
    before = projected(c)
    c.worker.tick()
    assert projected(c) == before and len(c.provider.calls) == 1
    c.append(10, chars=20)
    c.worker.tick()
    assert projected(c) == expected(c) and len(c.provider.calls) == 2
    assert c.provider.calls[-1].capability_name == "service.ticket.note.update"
    assert projected(c)["Jason Activity"].startswith(before["Jason Activity"])
    for i in range(11, 16):
        c.append(i)
    c.worker.tick()
    assert projected(c) == expected(c) and "Jason Activity 2" in projected(c)
    sealed = projected(c)["Jason Activity"]
    c.append(16)
    c.worker.tick()
    assert projected(c) == expected(c) and projected(c)["Jason Activity"] == sealed
    assert c.legacy_actions.calls == []
    assert all(event["status"] == "verified" for event in sync_events(c))
    assert c.work_store._connection.execute(
        "SELECT count(*) FROM json_mutation_checkpoints WHERE state='verified'").fetchone()[0] == len(c.provider.calls)
    assert all(request.client_id == "777" for request in c.requests)


def test_selected_held_ticket_absent_from_queue_still_uses_existing_worker(activity_case):
    c = activity_case(in_queue=False)
    before = c.work_store.get(321)
    c.worker.tick()
    assert c.queue.calls == 1 and projected(c) == expected(c)
    assert c.work_store.get(321) == before
    assert len(c.provider.calls) == 1 and c.legacy_actions.calls == []
    assert c.adapter.ticket_holds() == {321:777}


def test_legacy_promotion_does_not_authorize_json_version(activity_case):
    c = activity_case()
    c.promotion.revoke("synthetic-batch-only", revoked_by="synthetic-owner")
    c.worker.tick()
    assert c.requests == [] and c.provider.calls == [] and c.legacy_actions.calls == []
    assert any(kind == "jason_activity.json.sync.failed" for kind,_ in c.audit.events)


@pytest.mark.parametrize("state", ["disabled", "inactive", "retired", "fingerprint", "malformed"])
def test_non_executable_selection_never_falls_back_to_legacy(activity_case, state):
    c = activity_case(active=state != "inactive", enabled=state != "disabled")
    if state == "retired":
        c.registry.retire(c.document.playbook_id, actor="synthetic-owner")
    elif state == "fingerprint":
        c.row["fingerprint"] = "f"*64
        publish(c.policy.path, [c.row])
    elif state == "malformed":
        c.row["selector_context"]["max_actions"] = "999"
        publish(c.policy.path, [c.row])
    before = c.work_store.get(321)
    c.worker.tick()
    assert c.work_store.get(321) == before
    assert c.requests == [] and c.provider.calls == [] and c.legacy_actions.calls == []


@pytest.mark.parametrize("change", ["policy", "retirement", "reactivation"])
def test_selection_changes_during_read_discard_result_and_deny_write(activity_case, change):
    c = activity_case()
    def changed():
        if change == "policy":
            c.row["enabled"] = False
            publish(c.policy.path, [c.row])
        else:
            c.registry.retire(c.document.playbook_id, actor="synthetic-owner")
            if change == "reactivation":
                c.registry.activate(c.document.playbook_id, c.document.version,
                    actor="synthetic-owner-again", expected_fingerprint=c.document.fingerprint)
    c.after_read = changed
    c.worker.tick()
    assert len(c.requests) == 1
    assert c.provider.calls == [] and c.legacy_actions.calls == []
    assert any(kind == "jason_activity.json.sync.failed" for kind,_ in c.audit.events)


@pytest.mark.parametrize("scope", ["local_company", "provider_company", "result_correlation", "authority"])
def test_company_and_governed_result_identity_must_remain_exact(activity_case, scope):
    c = activity_case(grant_client=None if scope == "authority" else "777")
    if scope == "local_company":
        c.work_store.put(replace(c.work, company_id=888))
    elif scope == "provider_company":
        c.reads.ticket["companyID"] = 888
    elif scope == "result_correlation":
        c.wrong_correlation = True
    c.worker.tick()
    assert c.provider.calls == [] and c.legacy_actions.calls == []
    assert any(kind == "jason_activity.json.sync.failed" for kind,_ in c.audit.events)
    if scope in {"local_company", "authority"}:
        assert c.requests == []


@pytest.mark.parametrize("committed", [True, False])
def test_worker_restart_reconciles_unknown_effect_before_new_history_without_replay(activity_case, committed):
    c = activity_case()
    c.provider.commit = committed
    c.provider.lose_response = True
    c.worker.tick()
    assert len(c.provider.calls) == 1 and sync_events(c)[-1]["status"] == "indeterminate"
    path = c.work_store.path
    c.work_store.close()
    c.work_store = SQLiteOperationalWorkStore(path)
    c.adapter = c.new_adapter()
    c.worker = c.new_worker()
    c.append(10, chars=20)
    c.provider.commit = True
    c.provider.lose_response = False
    c.worker.tick()
    assert sync_events(c)[-1]["status"] == ("verified" if committed else "indeterminate")
    assert len(c.provider.calls) == (2 if committed else 1)
    assert len([r for r in c.provider.calls if r.capability_name == "service.ticket.note.create"]) == 1
    assert c.legacy_actions.calls == []
    if committed:
        assert projected(c) == expected(c) and sync_events(c)[-1]["recovered_writes"] == 1
    else:
        assert projected(c) == {}


def test_unconfigured_worker_preserves_existing_legacy_admission(tmp_path):
    store = SQLiteOperationalWorkStore(tmp_path/"legacy.sqlite3")
    actions = Actions()
    worker = OperationalAutonomyMaintenance(queue_source=Queue(candidate()), reads=Reads(),
        actions=actions, store=store, promotion_store=PromotionStore(), interval_seconds=30,
        monotonic=lambda:0)
    try:
        worker.tick()
        assert store.get(140933) is not None and actions.calls
        assert worker.registered_activity is None
        assert store._connection.execute("SELECT name FROM sqlite_master WHERE name='json_mutation_checkpoints'").fetchone() is None
    finally:
        store.close()


def test_actual_worker_composition_uses_existing_factory_and_private_state(activity_case, monkeypatch):
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    import jason_runtime.json_registered_shadow as selection_module
    c = activity_case(in_queue=False)
    policy_type = ReviewedShadowPolicyFile
    # Test publications are owned by the isolated test account, never root files.
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path:policy_type(path, trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.factory.authority, capabilities=c.factory.capabilities,
        approvals=c.factory.approvals, execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport, work_db=c.work_store.path, promotion_db=c.promotion.path,
        targeted_wake_db=c.root/"wakes.sqlite3", registered_policy_path=c.policy.path,
        registered_registry_path=c.root/"registry.sqlite3", audit=c.audit,
        interval_seconds=30)
    targeted, worker = built.services
    try:
        assert isinstance(worker.registered_activity.request_factory, AutonomousRequestFactory)
        worker.queue_source = c.queue
        worker.tick()
        assert projected(c) == expected(c) and len(c.provider.calls) == 1
        assert all(request.client_id == "777" for request in c.requests)
        assert worker.registered_activity.registry_path == c.root/"registry.sqlite3"
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()
