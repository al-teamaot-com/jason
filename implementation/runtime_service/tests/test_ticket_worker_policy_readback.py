"""Actual composed worker evidence, with private stores and no live providers."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from test_json_registered_ticket_worker import handoff_case
from jason_runtime.autonomy_targeted_wake_runtime import CompositeAutonomyMaintenance
from jason_runtime.json_activity_worker import RegisteredJsonActivityProjection
from jason_runtime.json_vulscan_worker import RegisteredJsonVulscanSplit
from jason_runtime.ticket_split_runtime import SQLiteTicketSplitStore
from jason_runtime.ticket_worker_readback import TicketWorkerReadbackPublisher, read_loaded_worker, TABLE


@pytest.fixture
def loaded_worker(handoff_case, monkeypatch):
    from jason_runtime import json_playbook_admin
    c = handoff_case(enabled=False)
    monkeypatch.setattr(json_playbook_admin, "SELECTION_POLICY_PATH", c.policy.path)
    common = dict(policy=c.policy, registry_path=c.registry.path, request_factory=c.factory,
                  orchestrator=c.transport, promotion_store=c.promotion)
    split = SQLiteTicketSplitStore(c.root / "ticket-split.sqlite3")
    c.worker.registered_activity = RegisteredJsonActivityProjection(**common)
    c.worker.registered_vulscan_split = RegisteredJsonVulscanSplit(**common, split_store=split)
    settings = SimpleNamespace(autonomy_worker_db=c.work.path,
        autonomy_promotion_db=c.promotion.path, registered_json_shadow_registry=c.registry.path,
        registered_json_shadow_policy=c.policy.path, autonomy_worker_enabled=True,
        ticket_worker_hosting="external")
    c.maintenance = CompositeAutonomyMaintenance(c.worker)
    c.settings = settings
    c.publisher = TicketWorkerReadbackPublisher(maintenance=c.maintenance, settings=settings)
    yield c
    split.close()


def read(c, **kwargs):
    return read_loaded_worker(c.work.path, **kwargs)


def test_recent_old_scan_does_not_prove_new_worker_consumption(loaded_worker):
    c = loaded_worker
    c.work.mark_scan_started(started_at=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    c.work._connection.execute("UPDATE autonomy_ticket_worker_heartbeat SET last_completed_at=? WHERE singleton_id=1",
                              ((datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat(),))
    c.publisher.publish(force=True)
    with pytest.raises(ValueError, match="new worker"):
        read(c)
    c.worker.tick()
    c.publisher.publish(force=True)
    proof = read(c)
    assert proof["selection_status"] == "ready" and proof["selection_count"] == 1
    assert proof["held_ticket_count"] == 1
    assert proof["ticket_holds"] == sorted([ticket, client] for ticket, client in c.worker.legacy_ticket_holds().items())
    assert proof["binding_catalogue"][0]["playbook_id"] == "unsupported_triage_human_review"
    assert proof["work_db"] == str(c.work.path)
    assert proof["promotion_db"] == str(c.promotion.path)
    assert c.requests == []  # Disabled selection remains a hold, not a provider call.


@pytest.mark.parametrize("damage", ["missing_adapter", "wrong_registry", "wrong_promotion", "missing_hold", "policy_removed"])
def test_actual_composition_or_policy_drift_cannot_publish_readiness(loaded_worker, damage):
    c = loaded_worker
    c.worker.tick()
    if damage == "missing_adapter":
        c.worker.registered_activity = None
    elif damage == "wrong_registry":
        c.worker.registered_activity.registry_path = c.root / "other.sqlite3"
    elif damage == "wrong_promotion":
        c.worker.registered_activity.promotion_store = object()
    elif damage == "missing_hold":
        c.worker.legacy_ticket_holds = lambda: {}
    else:
        c.policy.path.unlink()
    c.publisher.publish(force=True)
    with pytest.raises(ValueError, match="not ready"):
        read(c)
    assert c.requests == []


@pytest.mark.parametrize("damage", ["pid", "start_ticks", "boot_id", "stale", "future", "no_scan"])
def test_stale_dead_or_other_process_evidence_is_rejected(loaded_worker, damage):
    c = loaded_worker
    c.worker.tick()
    c.publisher.publish(force=True)
    row = read(c)
    if damage in ("pid", "start_ticks"):
        row["process"][damage] += 100000
    elif damage == "boot_id":
        row["process"]["boot_id"] = "00000000-0000-0000-0000-000000000000"
    elif damage == "stale":
        row["published_at"] = (datetime.now(timezone.utc) - timedelta(seconds=31)).isoformat()
    elif damage == "future":
        row["published_at"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
    else:
        c.work._connection.execute("UPDATE autonomy_ticket_worker_heartbeat SET last_completed_at=NULL")
    c.work._connection.execute(f"UPDATE {TABLE} SET payload=?", (json.dumps(row),))
    with pytest.raises((ValueError, OSError)):
        read(c)


def test_existing_dispatch_child_loop_publishes_actual_maintenance(loaded_worker, monkeypatch):
    from jason_runtime import maintenance_process as process
    c = loaded_worker
    monkeypatch.setattr(process, "build_runtime_application",
        lambda settings, **kwargs: SimpleNamespace(maintenance=c.maintenance))
    def stop(_):
        raise SystemExit("one private actual cycle")
    monkeypatch.setattr(process.time, "sleep", stop)
    with pytest.raises(SystemExit):
        process.run_autonomy_maintenance_process(c.settings, maintenance_profile="ticket_worker")
    proof = read(c)
    assert proof["process"]["pid"] == __import__("os").getpid()
    assert proof["proof_kind"] == "executing_ticket_worker_policy_consumption"
    assert c.requests == []


def test_readback_reader_never_constructs_application_or_creates_a_store(tmp_path, monkeypatch):
    from jason_runtime import composition
    monkeypatch.setattr(composition, "build_runtime_application",
                        lambda *a, **k: pytest.fail("readback constructed an app"))
    path = tmp_path / "absent.sqlite3"
    with pytest.raises(__import__("sqlite3").OperationalError):
        read_loaded_worker(path)
    assert not path.exists()


@pytest.mark.parametrize("failure", ["outer_tick", "contained_service", "recorded_scan"])
def test_latest_failure_invalidates_ready_receipt_inside_publish_throttle(loaded_worker, monkeypatch, failure):
    c = loaded_worker
    c.maintenance.tick()
    c.publisher.monotonic = lambda: 10.0
    c.publisher.publish(force=True)
    assert read(c)["status"] == "ready"
    assert c.publisher.next_publish == 15.0
    original_tick = c.worker.tick
    if failure == "contained_service":
        def fail():
            raise RuntimeError("synthetic contained worker failure")
        monkeypatch.setattr(c.worker, "tick", fail)
        c.maintenance.tick()  # The existing composite contains the exception.
        assert c.maintenance.last_tick_failed is True
    elif failure == "recorded_scan":
        c.work.mark_scan_failed(finished_at=datetime.now(timezone.utc).isoformat())
    c.publisher.publish(tick_failed=failure == "outer_tick")
    row = c.work._connection.execute(f"SELECT payload FROM {TABLE} WHERE singleton_id=1").fetchone()
    material = json.loads(row[0])
    assert material["status"] == "degraded"
    assert material["reason"] == "maintenance_tick_failed"
    with pytest.raises(ValueError, match="not ready"):
        read(c)
    monkeypatch.setattr(c.worker, "tick", original_tick)
    c.worker._next_due = float("inf")
    c.maintenance.tick()  # Not due: this no-op cannot repair the latest failure.
    c.publisher.monotonic = lambda: 20.0
    c.publisher.publish(force=True)
    with pytest.raises(ValueError, match="not ready"):
        read(c)
    c.worker._next_due = 0.0
    c.maintenance.tick()
    c.publisher.publish(force=True)
    assert read(c)["status"] == "ready"
    assert c.requests == []


def test_reader_rejects_new_scan_failure_even_before_publisher_runs(loaded_worker):
    c = loaded_worker
    c.maintenance.tick()
    c.publisher.publish(force=True)
    assert read(c)["status"] == "ready"
    c.work.mark_scan_failed(finished_at=datetime.now(timezone.utc).isoformat())
    with pytest.raises(ValueError, match="latest scan is not ready"):
        read(c)
    c.worker._next_due = 0.0
    c.maintenance.tick()
    c.publisher.publish(force=True)
    assert read(c)["status"] == "ready"
    assert c.requests == []


def test_readback_includes_dynamic_child_holds_from_the_actual_worker(loaded_worker):
    from jason_runtime.ticket_worker_readback import digest
    c = loaded_worker
    c.worker.tick()
    original = c.worker.legacy_ticket_holds
    c.worker.legacy_ticket_holds = lambda: {**original(), 654321: 777}
    c.publisher.publish(force=True)
    proof = read(c)
    assert [654321, 777] in proof["ticket_holds"]
    assert proof["held_ticket_count"] == len(proof["ticket_holds"])
    assert proof["ticket_holds_sha256"] == digest(proof["ticket_holds"])
    assert c.requests == []


def test_dynamic_hold_readback_preserves_supported_large_set_with_finite_bound(loaded_worker):
    from jason_runtime.ticket_worker_readback import MAX_READBACK_BYTES
    c = loaded_worker
    c.worker.tick()
    original = c.worker.legacy_ticket_holds
    c.worker.legacy_ticket_holds = lambda: {**original(),
        **{900000000000000000+i: 800000000000000000 for i in range(4000)}}
    c.publisher.publish(force=True)
    proof = read(c)
    assert proof["held_ticket_count"] == 4001
    assert 65536 < len(json.dumps(proof).encode()) < MAX_READBACK_BYTES
