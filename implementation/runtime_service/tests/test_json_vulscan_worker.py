"""Private actual-worker integration: real authority/factories/ports, synthetic provider."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import count
import json
import os
from types import SimpleNamespace

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from autonomous_remediation.test_autonomous_observe_principal import _capability as read_definition
from autonomous_remediation.test_autonomous_principal import capability as write_definition
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.identity_authority import AuthorityGrant, IdentityAuthorityService, IdentityRecord, PermissionMode
from kernel.identity_authority.repositories import (
    InMemoryApprovalRepository, InMemoryAuthorityGrantRepository, InMemoryIdentityRepository,
)
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from jason_runtime.autonomy_worker_runtime import OperationalAutonomyMaintenance, SQLiteOperationalWorkStore, PlaybookScope
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile, reviewed_ticket_hold_loader
from jason_runtime.json_vulscan_worker import RegisteredJsonVulscanSplit, READS, WRITES
from jason_runtime.json_vulscan_split_plan import JsonVulscanSplitBoundaryError
from jason_runtime.json_governed_mutation_bridge import JsonGovernedMutationBoundaryError
from jason_runtime.ticket_split_runtime import TicketSplitError
from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from test_json_activity_worker import Audit
from test_json_vulscan_split_plan import GovernedSplitFixture
from test_autonomy_worker_runtime import Actions, Reads, PromotionStore, candidate
from test_json_preprod_ticket_hold import Queue, publish


@pytest.fixture
def split_case(tmp_path, monkeypatch):
    import jason_runtime.json_registered_shadow as selection_module
    policy_type = ReviewedShadowPolicyFile
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path:policy_type(path, trusted_uid=os.geteuid()))
    cases = []

    def create(*, in_queue=True, active=True, enabled=True, approved=True, grant_client="208"):
        root = tmp_path / str(len(cases))
        root.mkdir(mode=0o700)
        c = GovernedSplitFixture(root)
        cases.append(c)
        c.root = root
        c.registry = SQLitePlaybookRegistry(root/"registry.sqlite3")
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if active:
            c.registry.activate(c.document.playbook_id, c.document.version,
                actor="synthetic-owner", expected_fingerprint=c.document.fingerprint)
        context = {"target_type":"ticket", "legacy_ticket_hold":"true",
                   "source_ticket_number":c.source["ticketNumber"]}
        for key in ("site_uids", "source_queue_ids", "allowed_assignees"):
            context[key] = json.dumps(getattr(c.review,key), separators=(",",":"))
        for key in ("jason_queue_id", "new_status_id", "in_progress_status_id",
                    "complete_status_id", "remote_support_billing_id", "jason_creator_id"):
            context[key] = str(getattr(c.review,key))
        c.row = {"playbook_id":c.document.playbook_id, "version":c.document.version,
            "fingerprint":c.document.fingerprint, "client_id":"208", "target_id":"123",
            "allowed_read_capabilities":sorted(READS), "enabled":enabled, "selector_context":context}
        c.policy = ReviewedShadowPolicyFile(root/"selection.json", trusted_uid=os.geteuid())
        publish(c.policy.path,[c.row])
        c.promotion = SQLitePlaybookAutonomyApprovalStore(root/"promotions.sqlite3")
        now = datetime.now(timezone.utc)
        versions = ["1.0.0"] + ([c.document.version] if approved else [])
        for version in versions:
            c.promotion.put(PlaybookAutonomyApproval(
                approval_id="synthetic-split-" + version, playbook_id=c.document.playbook_id,
                playbook_version=version, policy_id="playbook-autonomy:" + c.document.playbook_id,
                allowed_capabilities=tuple(sorted(WRITES)), approved_by="synthetic-owner",
                approved_at=now-timedelta(minutes=1), expires_at=now+timedelta(hours=1)))
        identities, grants, approvals = InMemoryIdentityRepository(), InMemoryAuthorityGrantRepository(), InMemoryApprovalRepository()
        identities.put(IdentityRecord("jason-autonomy-worker","service","aot"))
        capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        for name in sorted(READS | WRITES):
            writing = name in WRITES
            capabilities.register(replace(write_definition() if writing else read_definition(),
                                          capability_name=name, client_isolation_required=True))
            grants.put(AuthorityGrant("synthetic-" + name, "jason-autonomy-worker", name,
                "aot", grant_client, PermissionMode.EXECUTE if writing else PermissionMode.OBSERVE,
                approval_required=writing))
        authority = IdentityAuthorityService(identities=identities, grants=grants, approvals=approvals)
        ledger = SQLiteGovernedExecutionLedger(str(root/"governed.sqlite3"))
        ledger.initialize()
        c.factory = AutonomousRequestFactory(principal=AutonomousPrincipal(), authority=authority,
            capabilities=capabilities, approvals=approvals, execution_ledger=ledger,
            promotion_store=c.promotion)
        c.requests, c.after_read, c.wrong_correlation = [], None, False

        class ProviderTransport:
            def execute(self, request):
                assert request.principal_id == "jason-autonomy-worker"
                assert request.client_id == "208"
                c.requests.append(request)
                if request.permission_mode == "observe":
                    response = c.execute(request.capability_name,request.arguments)
                    result = SimpleNamespace(status=SimpleNamespace(value=response["status"]),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-provider",
                        execution_id=request.execution_id,
                        correlation_id="foreign" if c.wrong_correlation else request.correlation_id,
                        capability_name=request.capability_name, reason_codes=(), error_code=None,
                        output=response["evidence"])
                    callback,c.after_read = c.after_read,None
                    if callback:
                        callback()
                    return result
                assert request.permission_mode == "execute" and request.approval_present
                assert ledger.evidence(request.approval_id)["state"] == "reserved"
                scope = PlaybookScope(c.document.playbook_id,c.document.version,
                    "playbook-autonomy:" + c.document.playbook_id,tuple(sorted(WRITES)))
                output = c.execute(scope,request.capability_name,request.arguments)
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                                       output=output,error_code=None,reason_codes=())

        c.transport = ProviderTransport()
        c.new_adapter = lambda: RegisteredJsonVulscanSplit(
            policy=c.policy, registry_path=root/"registry.sqlite3", request_factory=c.factory,
            orchestrator=c.transport, promotion_store=c.promotion, split_store=c.store)
        c.adapter = c.new_adapter()
        c.holds = reviewed_ticket_hold_loader(c.policy.path, split_store_path=c.path,
            registry_path=root/"registry.sqlite3", request_factory=c.factory, orchestrator=c.transport)
        c.work_store = SQLiteOperationalWorkStore(root/"work.sqlite3")
        c.queue_item = replace(candidate(), resource_id="123", context={**candidate().context,**c.source})
        c.queue = Queue(c.queue_item) if in_queue else Queue()
        c.legacy_actions,c.audit = Actions(),Audit()
        def worker():
            ticks = count(0,31)
            return OperationalAutonomyMaintenance(queue_source=c.queue, reads=Reads(),
                actions=c.legacy_actions, store=c.work_store, promotion_store=c.promotion,
                interval_seconds=30, monotonic=lambda:next(ticks), audit=c.audit,
                legacy_ticket_holds=c.holds, registered_vulscan_split=c.adapter)
        c.new_worker = worker
        c.worker = worker()
        return c

    yield create
    for c in reversed(cases):
        c.close()
        c.work_store.close()
        c.promotion.close()
        c.registry.close()


def verified(c):
    return [p for kind,p in c.audit.events if kind == "vulscan_split.json.sync" and p["status"] == "verified"]


@pytest.mark.parametrize("in_queue",[True,False])
def test_actual_worker_runs_declared_split_once_without_legacy_duplicate(split_case,in_queue):
    c = split_case(in_queue=in_queue)
    c.worker.tick()
    assert verified(c) and len(c.writes) == 5
    assert c.source["status"] == 5 and len(c.children) == 2 and len(c.notes) == 1
    assert not c.legacy_actions.calls
    c.worker.tick()
    assert len(c.writes) == 5 and not c.legacy_actions.calls
    assert c.adapter.ticket_holds() == {123:208}
    assert all(request.client_id == "208" for request in c.requests)


@pytest.mark.parametrize("mode",["disabled","inactive","retired","fingerprint","malformed","legacy_promotion"])
def test_selected_invalid_scope_is_held_without_legacy_fallback(split_case,mode):
    c = split_case(enabled=mode!="disabled",active=mode!="inactive",approved=mode!="legacy_promotion")
    if mode == "retired":
        c.registry.retire(c.document.playbook_id,actor="synthetic-owner")
    if mode == "fingerprint":
        c.row["fingerprint"] = "a"*64
        publish(c.policy.path,[c.row])
    if mode == "malformed":
        c.row["selector_context"]["jason_queue_id"] = "0"
        publish(c.policy.path,[c.row])
    c.worker.tick()
    assert not c.writes and not c.legacy_actions.calls and not verified(c)


@pytest.mark.parametrize("damage",["policy","retirement","reactivation","company","ticket_number","correlation","client_grant"])
def test_current_policy_identity_and_activation_are_enforced_before_dispatch(split_case,damage):
    c = split_case(grant_client=None if damage=="client_grant" else "208")
    if damage == "company":
        c.source["companyID"] = 999
    elif damage == "ticket_number":
        c.source["ticketNumber"] = "OTHER"
    elif damage == "correlation":
        c.wrong_correlation = True
    elif damage == "policy":
        def changed():
            c.row["enabled"] = False
            publish(c.policy.path,[c.row])
        c.after_read = changed
    elif damage in {"retirement","reactivation"}:
        def changed():
            c.registry.retire(c.document.playbook_id,actor="synthetic-owner")
            if damage == "reactivation":
                c.registry.activate(c.document.playbook_id,c.document.version,
                    actor="synthetic-other-activation",expected_fingerprint=c.document.fingerprint)
        c.after_read = changed
    c.worker.tick()
    assert not c.writes and not c.legacy_actions.calls and not verified(c)


@pytest.mark.parametrize("committed",[True,False])
@pytest.mark.parametrize("operation",[2,5])
def test_restart_recovers_only_proven_effects_and_holds_incomplete_children(split_case,committed,operation):
    c = split_case(in_queue=False)
    c.fail_at,c.commit_failure = operation,committed
    c.worker.tick()
    assert len(c.writes) == operation and not verified(c)
    children = [replace(candidate(),resource_id=str(ident),
                        context={**candidate().context,**record}) for ident,record in c.children.items()]
    c.queue.items = tuple(children)
    # Include the child created before a lost response, even with no local child mapping.
    assert set(c.adapter.discovered_child_holds(children)) == set(c.children)
    c.restart()
    c.adapter,c.worker = c.new_adapter(),None
    c.worker = c.new_worker()
    c.worker.tick()
    assert not c.legacy_actions.calls
    if committed:
        assert verified(c) and len(c.writes) == 5 and c.source["status"] == 5
        assert c.adapter.discovered_child_holds(children) == {}
    else:
        assert not verified(c) and len(c.writes) == operation and c.source["status"] != 5
        c.worker.tick()
        assert len(c.writes) == operation


def test_changed_activation_cannot_resume_old_durable_split_plan(split_case):
    c = split_case(in_queue=False)
    c.fail_at,c.commit_failure = 2,True
    c.worker.tick()
    c.registry.retire(c.document.playbook_id,actor="synthetic-owner")
    c.registry.activate(c.document.playbook_id,c.document.version,
        actor="synthetic-new-activation",expected_fingerprint=c.document.fingerprint)
    c.worker.tick()
    assert len(c.writes) == 2 and not verified(c)


def test_worker_composition_reuses_existing_split_store_and_real_governed_ports(split_case,monkeypatch):
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    import jason_runtime.json_registered_shadow as selection_module
    c = split_case(in_queue=False)
    policy_type = ReviewedShadowPolicyFile
    monkeypatch.setattr(selection_module,"ReviewedShadowPolicyFile",
        lambda path:policy_type(path,trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True, identity_authority=c.factory.authority,
        capabilities=c.factory.capabilities, approvals=c.factory.approvals,
        execution_ledger=c.factory.execution_ledger, orchestrator=c.transport,
        work_db=c.work_store.path,promotion_db=c.promotion.path,targeted_wake_db=c.root/"wakes.sqlite3",
        registered_policy_path=c.policy.path,registered_registry_path=c.root/"registry.sqlite3",
        audit=c.audit,interval_seconds=30)
    targeted,worker = built.services
    try:
        adapter = worker.registered_vulscan_split
        assert isinstance(adapter.request_factory,AutonomousRequestFactory)
        assert adapter.split_store is worker.ticket_splitter.store
        worker.queue_source = c.queue
        worker.tick()
        assert verified(c) and len(c.writes) == 5
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


def test_unconfigured_worker_keeps_existing_legacy_path(tmp_path):
    store = SQLiteOperationalWorkStore(tmp_path/"legacy.sqlite3")
    actions = Actions()
    worker = OperationalAutonomyMaintenance(queue_source=Queue(candidate()),reads=Reads(),
        actions=actions,store=store,promotion_store=PromotionStore(),interval_seconds=30,monotonic=lambda:0)
    try:
        worker.tick()
        assert worker.registered_vulscan_split is None
        assert store.get(140933) is not None and actions.calls
    finally:
        store.close()


@pytest.mark.parametrize("drift",["activation","client","fingerprint","hash_only","material"])
def test_old_completion_cannot_release_children_under_changed_selection(split_case,drift):
    c = split_case(in_queue=False)
    c.worker.tick()
    assert verified(c) and c.adapter.ticket_holds() == {123:208}
    if drift == "activation":
        c.registry.retire(c.document.playbook_id,actor="synthetic-owner")
        c.registry.activate(c.document.playbook_id,c.document.version,
            actor="synthetic-new-activation",expected_fingerprint=c.document.fingerprint)
    elif drift in {"client","fingerprint"}:
        c.row["client_id" if drift=="client" else "fingerprint"] = "999" if drift=="client" else "f"*64
        publish(c.policy.path,[c.row])
    else:
        with c.store._connection:
            c.store._connection.execute(
                "UPDATE ticket_split_source_plans SET plan_json=? WHERE source_ticket_id=123",
                (None if drift=="hash_only" else "{}",))
    assert {1001,1002} <= set(c.adapter.ticket_holds())
    with pytest.raises((JsonShadowBoundaryError, TicketSplitError)):
        c.holds()
    assert len(c.writes) == 5


def test_shared_resolver_holds_unknown_committed_child_in_actual_wake_outbox_and_question_lanes(
        split_case,tmp_path,monkeypatch):
    from autonomous_remediation.targeted_recheck import SQLiteTargetedWakeStore, TargetedWake, WakeKind, WakeState
    from jason_runtime.autonomy_targeted_wake_runtime import TargetedWakeMaintenance
    from jason_runtime.autonomy_teams_notification_maintenance import TicketOwnerNotificationMaintenance
    from test_json_preprod_ticket_hold import WakeReads, QueueAttention, TeamsStub, outbox, workflow, request
    c = split_case(in_queue=False)
    c.fail_at,c.commit_failure = 2,True
    c.worker.tick()
    assert 1001 in c.children and not c.store.list_for_source(123)
    before_plan = c.store.source_plan(123)
    assert c.holds() == {123:208,1001:208}
    assert c.store.source_plan(123) == before_plan and len(c.writes) == 2
    now = datetime.now(timezone.utc)
    wakes = SQLiteTargetedWakeStore(c.root/"pending-wakes.sqlite3")
    try:
        for ident in (1001,2009):
            wakes.schedule(TargetedWake(wake_id=str(ident),resource_id=str(ident),
                reason="synthetic pending child",kind=WakeKind.TARGETED_READ,
                due_at=now-timedelta(seconds=1),capability_name="service.ticket.read",
                arguments={"ticket_id":ident}))
        wake_reads = WakeReads()
        wake = TargetedWakeMaintenance(store=wakes,reads=wake_reads,queue_attention=QueueAttention(),
            now=lambda:now,maximum_per_tick=1,legacy_ticket_holds=c.holds)
        assert wake.tick()
        assert wake_reads.calls == [("service.ticket.read",{"ticket_id":2009})]
        assert wakes.state("1001") is WakeState.PENDING
        notifier = TeamsStub()
        for ident in (1001,2009):
            c.work_store.queue_teams_notification(ticket_id=ident,playbook_id="datto_edr_av",
                note_title="Teams - Ticket Activity - work_started",fingerprint=str(ident),
                event_type="work_started",arguments={"work_id":str(ident),"work_title":"Synthetic","summary":"Test"},
                now=now-timedelta(minutes=1))
        notification = TicketOwnerNotificationMaintenance(store=c.work_store,notifier=notifier,
            monotonic=lambda:0,legacy_ticket_holds=c.holds)
        notification.tick()
        assert [args["work_id"] for _,args in notifier.calls] == ["2009"]
        assert all(row["state"]=="pending" and row["attempts"]==0
                   for row in outbox(c.work_store) if row["ticket_id"]==1001)
        question_dir = tmp_path/"questions"
        question_dir.mkdir(mode=0o700)
        questions,reads,actions,ledger = workflow(question_dir,monkeypatch)
        request(questions)
        before = ledger.waiting()
        reads.calls.clear()
        actions.calls.clear()
        assert questions.reconcile(excluded_ticket_ids=frozenset(c.holds())) == ()
        assert ledger.waiting() == before and not reads.calls and not actions.calls
    finally:
        wakes.close()


@pytest.mark.parametrize("damage",["grant","company","ci","page","absent"])
def test_unproven_child_resolution_never_releases_auxiliary_dispatch(split_case,damage):
    from jason_runtime.autonomy_teams_notification_maintenance import TicketOwnerNotificationMaintenance
    from test_json_preprod_ticket_hold import TeamsStub, outbox
    c = split_case(in_queue=False)
    c.fail_at,c.commit_failure = 2,True
    c.worker.tick()
    if damage == "grant":
        grants = c.factory.authority.grants
        grants.put(replace(grants.get("synthetic-service.ticket.search"),status="revoked"))
    elif damage == "company":
        c.children[1001]["companyID"] = 999
    elif damage == "ci":
        c.children[1001]["configurationItemID"] = 999
    elif damage == "absent":
        c.children.clear()
    else:
        original = c.collection
        def truncated(items,limit):
            result = original(items,limit)
            result["evidence"]["data"]["has_more"] = True
            return result
        c.collection = truncated
    c.work_store.queue_teams_notification(ticket_id=1001,playbook_id="datto_edr_av",
        note_title="Teams - Ticket Activity - work_started",fingerprint="unknown-child",
        event_type="work_started",arguments={"work_id":"1001","work_title":"Synthetic","summary":"Test"},
        now=datetime.now(timezone.utc)-timedelta(minutes=1))
    notifier = TeamsStub()
    lane = TicketOwnerNotificationMaintenance(store=c.work_store,notifier=notifier,
        monotonic=lambda:0,legacy_ticket_holds=c.holds)
    with pytest.raises((PermissionError, JsonShadowBoundaryError,
                        JsonVulscanSplitBoundaryError, JsonGovernedMutationBoundaryError)):
        lane.tick()
    assert not notifier.calls and len(c.writes) == 2
    assert all(row["state"]=="pending" and row["attempts"]==0 for row in outbox(c.work_store))
