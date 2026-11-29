"""Exact preproduction ticket isolation through existing worker policy.

All provider responses and policy publishers in these tests are synthetic;
no production registry, state, authority or provider is accessed.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os

import pytest

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.targeted_recheck import (
    SQLiteTargetedWakeStore, TargetedWake, WakeKind, WakeState,
)
from jason_runtime.autonomy_targeted_wake_runtime import TargetedWakeMaintenance
from jason_runtime.autonomy_teams_notification_maintenance import TicketOwnerNotificationMaintenance
from jason_runtime.autonomy_worker_runtime import (
    OperationalAutonomyMaintenance, OperationalWork, SQLiteOperationalWorkStore,
)
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from implementation.runtime_service.tests.test_autonomy_worker_runtime import (
    Actions, Reads, PromotionStore, candidate,
)
from implementation.runtime_service.tests.test_autonomy_owner_attention_delivery import (
    TeamsStub, outbox,
)
from implementation.runtime_service.tests.test_autonomy_targeted_wake_runtime import (
    Reads as WakeReads, QueueAttention,
)
from implementation.runtime_service.tests.test_client_information_requests_engine import (
    workflow, request,
)


def policy_row(*, ticket="140933", client="507", playbook="offline_ticket_context_augmentation",
               enabled=False, selector=None):
    return {
        "playbook_id": playbook, "version": "0.1.0",
        "fingerprint": "a" * 64, "target_id": ticket, "client_id": client,
        "allowed_read_capabilities": ["service.ticket.search"], "enabled": enabled,
        "selector_context": ({"target_type": "ticket", "legacy_ticket_hold": "true"}
                             if selector is None else selector),
    }


def publish(path, rows):
    new = path.with_suffix(".new")
    new.write_text(json.dumps({"schema_version": "1.0", "organization_id": "aot",
                               "entries": rows}))
    new.chmod(0o444)
    new.replace(path)


@pytest.fixture
def policy(tmp_path):
    path = tmp_path / "reviewed.json"
    publish(path, [policy_row()])
    return ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid())


def test_reviewed_policy_reuses_existing_exact_scope_and_disabled_selection(policy):
    publish(policy.path, [
        policy_row(),
        policy_row(playbook="gpt_insights_tech_assist", enabled=True),
        policy_row(ticket="alert-1", client="site-a", playbook="windows_time_source",
                   selector={"site_name": "Site A", "hostname": "PC-1"}),
    ])
    assert policy.legacy_ticket_holds() == {140933: 507}
    publish(policy.path, [])
    assert policy.legacy_ticket_holds() == {}


@pytest.mark.parametrize("row", [
    policy_row(ticket="0"),
    policy_row(ticket="001"),
    policy_row(ticket="9223372036854775808"),
    policy_row(client="*"),
    policy_row(selector={"legacy_ticket_hold": "false", "target_type": "ticket"}),
    policy_row(selector={"legacy_ticket_hold": "true", "target_type": "alert"}),
])
def test_malformed_ticket_hold_fails_closed(policy, row):
    publish(policy.path, [row])
    with pytest.raises(JsonShadowBoundaryError, match="REGISTERED_SHADOW_TICKET_HOLD"):
        policy.legacy_ticket_holds()


def test_conflicting_company_scope_denied(policy):
    publish(policy.path, [policy_row(), policy_row(client="508", playbook="gpt_insights_tech_assist")])
    with pytest.raises(JsonShadowBoundaryError, match="CLIENT_CONFLICT"):
        policy.legacy_ticket_holds()


class Queue:
    def __init__(self, *items):
        self.items = items
        self.calls = 0

    def reconcile_candidates(self):
        self.calls += 1
        return self.items


def create_worker(tmp_path, policy, queue, *, promotion=None):
    store = SQLiteOperationalWorkStore(tmp_path / "operational.sqlite3")
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=queue, reads=Reads(), actions=actions, store=store,
        promotion_store=promotion or PromotionStore(), interval_seconds=30,
        monotonic=iter((0.0, 31.0, 62.0)).__next__,
        legacy_ticket_holds=policy.legacy_ticket_holds,
    )
    return worker, store, actions


@pytest.mark.parametrize("phase", [
    None, "health_wait", "waiting_device_access:health_wait",
    "waiting_recheck:health_wait", "blocked",
])
@pytest.mark.parametrize("company_id", [507, 508])
def test_ticket_hold_preserves_work_and_does_not_stop_unrelated_admission(
        tmp_path, policy, phase, company_id):
    held = candidate()
    held = replace(held, context={**held.context, "companyID": company_id,
                                  "configurationItemID": 999})
    other = replace(candidate(), resource_id="140934", context={
        **candidate().context, "id": 140934, "ticketNumber": "T-OTHER"})
    worker, store, actions = create_worker(tmp_path, policy, Queue(held, other))
    if phase is not None:
        store.put(OperationalWork(
            ticket_id=140933, ticket_number="T-HELD", title="Held legacy ticket",
            playbook_id="datto_edr_av", source_queue="Jason", company_id=507,
            configuration_item_id=999, device_uid="held-device", hostname="HELD",
            phase=phase,
            last_reason="autonomous completion Teams notification failed",
        ))
    before = store.get(140933)
    try:
        worker.tick()
        assert store.get(140933) == before
        assert store.get(140934) is not None
        assert actions.calls
        assert all(args.get("payload", {}).get("id") != 140933
                   for _, _, args in actions.calls)
        assert store.classification_disposition(140933) == (
            "not_actionable", "isolated_json_test_target_held" if company_id == 507
            else "isolated_json_test_target_company_conflict")
    finally:
        store.close()


def test_exact_hold_reloaded_and_reviewed_removal_resumes_existing_worker(tmp_path, policy):
    worker, store, actions = create_worker(tmp_path, policy, Queue(candidate()))
    try:
        worker.tick()
        assert store.get(140933) is None
        assert not actions.calls
        publish(policy.path, [])
        worker.tick()
        assert store.get(140933) is not None
        assert actions.calls
    finally:
        store.close()


def test_invalid_config_never_dispatches_legacy_work(tmp_path, policy):
    queue = Queue(candidate())
    worker, store, actions = create_worker(tmp_path, policy, queue)
    policy.path.chmod(0o644)
    try:
        worker.tick()
        assert queue.calls == 0
        assert store.get(140933) is None
        assert not actions.calls
    finally:
        store.close()


def test_targeted_wake_preserves_held_pending_state_without_starving_other_ticket(tmp_path, policy):
    now = datetime.now(timezone.utc)
    store = SQLiteTargetedWakeStore(tmp_path / "wakes.sqlite3")
    for ticket_id in ("140933", "140934"):
        store.schedule(TargetedWake(
            wake_id=ticket_id, resource_id=ticket_id, reason="poll ticket",
            kind=WakeKind.TARGETED_READ, due_at=now-timedelta(seconds=1),
            capability_name="service.ticket.read", arguments={"ticket_id": int(ticket_id)},
        ))
    reads, attention = WakeReads(), QueueAttention()
    worker = TargetedWakeMaintenance(
        store=store, reads=reads, queue_attention=attention, now=lambda: now,
        maximum_per_tick=1, legacy_ticket_holds=policy.legacy_ticket_holds)
    try:
        assert worker.tick()
        assert reads.calls == [("service.ticket.read", {"ticket_id": 140934})]
        assert store.state("140933") is WakeState.PENDING
        assert store.due(now=now)[0].attempt_count == 0
        assert store.state("140934") is WakeState.COMPLETE
        publish(policy.path, [])
        assert worker.tick()
        assert store.state("140933") is WakeState.COMPLETE
    finally:
        store.close()


def test_outbox_hold_filters_before_bounded_selection_and_preserves_pending(tmp_path, policy):
    store = SQLiteOperationalWorkStore(tmp_path / "outbox.sqlite3")
    notifier = TeamsStub()
    now = datetime.now(timezone.utc)
    try:
        for index, ticket_id in enumerate([140933]*5 + [140934]):
            store.queue_teams_notification(
                ticket_id=ticket_id, playbook_id="datto_edr_av",
                note_title="Teams - Ticket Activity - work_started",
                fingerprint=f"{index:064x}", event_type="work_started",
                arguments={"work_id": str(ticket_id), "work_title": "Test",
                           "summary": "Synthetic event"},
                now=now-timedelta(minutes=1),
            )
        worker = TicketOwnerNotificationMaintenance(
            store=store, notifier=notifier, monotonic=iter((0.0,16.0)).__next__,
            legacy_ticket_holds=policy.legacy_ticket_holds)
        worker.tick()
        assert [args["work_id"] for _, args in notifier.calls] == ["140934"]
        assert all(row["state"] == "pending" and row["attempts"] == 0
                   for row in outbox(store) if row["ticket_id"] == 140933)
        publish(policy.path, [])
        worker.tick()
        assert len(notifier.calls) == 5
    finally:
        store.close()


def test_client_question_reconciliation_preserves_held_ledger(tmp_path, monkeypatch):
    worker, reads, actions, ledger = workflow(tmp_path, monkeypatch)
    request(worker)
    before = ledger.waiting()
    assert before
    reads.calls.clear()
    actions.calls.clear()
    assert worker.reconcile(excluded_ticket_ids=frozenset({1001})) == ()
    assert ledger.waiting() == before
    assert not reads.calls and not actions.calls


def test_hold_published_during_discovery_is_observed_before_admission(tmp_path, policy):
    publish(policy.path, [])

    class PublishingQueue(Queue):
        def reconcile_candidates(self):
            publish(policy.path, [policy_row()])
            return super().reconcile_candidates()

    worker, store, actions = create_worker(tmp_path, policy, PublishingQueue(candidate()))
    try:
        worker.tick()
        assert store.get(140933) is None
        assert not actions.calls
        assert store.classification_disposition(140933) == (
            "not_actionable", "isolated_json_test_target_held")
    finally:
        store.close()


def test_existing_worker_composition_shares_reviewed_hold_loader(tmp_path, policy, monkeypatch):
    from jason_runtime import json_registered_shadow as registered
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance

    original = registered.ReviewedShadowPolicyFile
    monkeypatch.setattr(registered, "ReviewedShadowPolicyFile",
                        lambda path: original(path, trusted_uid=os.geteuid()))
    composite = build_autonomy_worker_maintenance(
        enabled=True, identity_authority=object(), capabilities=object(),
        approvals=object(), execution_ledger=object(), orchestrator=object(),
        work_db=tmp_path / "work.sqlite3", promotion_db=tmp_path / "promotions.sqlite3",
        targeted_wake_db=tmp_path / "wakes.sqlite3", registered_policy_path=policy.path,
    )
    targeted, worker = composite.services
    try:
        assert targeted.legacy_ticket_holds is worker.legacy_ticket_holds
        assert worker.legacy_ticket_holds() == {140933: 507}
        publish(policy.path, [])
        assert targeted.legacy_ticket_holds() == {}
    finally:
        targeted.store.close()
        worker.store.close()
