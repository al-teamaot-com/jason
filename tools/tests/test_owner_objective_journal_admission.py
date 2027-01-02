"""Private SQLite and retained phase tests; no production paths or authority."""
from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone, timedelta
import fcntl
import json
import os
from pathlib import Path
import sqlite3

import pytest

from tools import owner_objective_journal_admission as j
from tools import owner_objective_current_install_plan as p

sql = j._journal()
sj = __import__(sql.__package__ + ".segmented_journal", fromlist=["JournalProfile"])
es = __import__(sql.__package__ + ".event_store", fromlist=["OrchestrationEvent"])
REAL_JOURNAL_HOST = j._JournalHost


def producer_material(before):
    return {name: dict(container_id=str(i+1)*64, image_id="sha256:"+str(i+1)*64,
        started_at="2026-11-29T10:00:00+00:00", configuration_sha256="d"*64, running=True,
        modules_sha256={file:__import__("hashlib").sha256((j.ROOT/"implementation/orchestrator"/file).read_bytes()).hexdigest()
                        for file in j.consumers.FILES},
        canonical_file=deepcopy(before["pin"]["file"]), profile_sha256=before["profile_sha256"],
        factory="orchestrator.segmented_journal.SegmentedOrchestrationEventStore",
        process_environment_verified=True) for i,name in enumerate(j.consumers.ROLES)}


def before_material():
    before = dict(schema_version="1.0", profile_sha256="a"*64, catalog_sha256="b"*64,
        pin=dict(file=dict(device=7, inode=5000, uid=1000, gid=1000, mode=0o600),
                 epoch="journal-epoch", schema_sha256="c"*64), barriers={name:None for name in j.BARRIERS})
    before["producer_before"] = producer_material(before)
    return j.validate_before(before)


def test_fixed_root_journal_lock_needs_no_write_access(monkeypatch, tmp_path):
    """Retain exact exclusive serialization inside a read-only Root service."""
    import stat
    from types import SimpleNamespace
    existing = tmp_path / "maintenance.lock"
    existing.write_bytes(b"fixed existing lock")
    monkeypatch.setattr(j, "PRIVATE", tmp_path)
    monkeypatch.setattr(j.install, "root_dir", lambda path: None)
    monkeypatch.setattr(j, "sys", SimpleNamespace(
        flags=SimpleNamespace(isolated=True), dont_write_bytecode=True))
    opens = []
    def read_only_open(path, flags):
        assert path == existing
        # Model ProtectSystem=strict: any attempt to open for writing fails.
        assert flags & os.O_ACCMODE == os.O_RDONLY
        opens.append(flags)
        return os.open(path, flags)
    def metadata(fd):
        original = os.fstat(fd)
        return SimpleNamespace(st_mode=stat.S_IFREG | 0o400,
                               st_nlink=original.st_nlink, st_uid=0, st_gid=0)
    monkeypatch.setattr(j, "os", SimpleNamespace(
        geteuid=lambda: 0, open=read_only_open, fstat=metadata, close=os.close,
        O_RDONLY=os.O_RDONLY, O_NOFOLLOW=os.O_NOFOLLOW, O_NONBLOCK=os.O_NONBLOCK))
    host = j._JournalHost()
    host.acquire()
    try:
        assert opens and host.lock_fd is not None
        probe = os.open(existing, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(probe)
    finally:
        host.close()
    verifier = os.open(existing, os.O_RDONLY)
    try:
        fcntl.flock(verifier, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(verifier, fcntl.LOCK_UN)
    finally:
        os.close(verifier)


class PrivateJournal:
    """Real journal/state/serialization, private filesystem instead of Root ports."""
    def __init__(self, root):
        self.root = root
        self.path = root / "active.sqlite3"
        root.mkdir()
        for name in ("control", "archives", "pending"):
            (root / name).mkdir()
        sql.create_active(self.path, "fixture-epoch")
        if os.geteuid() == 0:
            os.chown(self.path, 1000, 1000)
        self.profile = sj.JournalProfile(active=self.path, control=root / "control",
            archives=root / "archives", pending=root / "pending", custody_uid=os.geteuid(),
            writer_uid=1000, fixture=True)
        catalog = dict(schema_version="1.0", mode="segmented", generation=1,
                       epoch="fixture-epoch", segments=[])
        (self.profile.control / "catalog.json").write_bytes(p.canonical(catalog))
        (self.profile.control / "catalog.json").chmod(0o444)
        (self.profile.control / "handoff.lock").touch(mode=0o644)
        (root / "maintenance.lock").touch(mode=0o600)
        self.profile_hash, self.catalog_hash = "1" * 64, j._hash(catalog)
        self.fd = None
        self.saved = None
        self.events = []
        self.clock = 0
        self.on_wait = None
        self.fail_save = None
        self.aged = set()

    def historical_reservations(self, reservations):
        return [entry for entry in reservations if entry[0] in self.aged]

    def acquire(self):
        if self.fd is None:
            fd = os.open(self.root / "maintenance.lock", os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                os.close(fd)
                raise
            self.fd = fd

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def controls(self):
        return self.profile_hash, self.catalog_hash, "fixture-epoch"

    def producers(self, before, *, require_running=False):
        return producer_material(before)

    def state(self):
        return sql.scoped_admission_state(self.path)

    def cas(self, before, scope, enabled):
        assert self.fd is not None
        result = sql.scoped_admission_cas(self.path, pin=before["pin"], scope=scope, enabled=enabled)
        self.events.append("pause" if enabled else "resume")
        return result

    def reconcile(self):
        self.events.append("reconcile_original_outcomes")
        store = sj.SegmentedOrchestrationEventStore(self.profile)
        try:
            return store.reconcile_outcomes(100)
        finally:
            store.close()

    def load(self, scope):
        path = self.root / "state.json"
        return json.loads(path.read_bytes()) if path.exists() else None

    def save(self, scope, before, after):
        assert self.fd is not None
        assert self.load(scope) == before
        if self.fail_save == after["phase"]:
            self.fail_save = None
            raise RuntimeError("crash before retained phase receipt")
        path = self.root / "state.json"
        temporary = self.root / "pending-state.json"
        temporary.write_bytes(p.canonical(after))
        temporary.replace(path)
        self.saved = deepcopy(after)

    def utcnow(self):
        return datetime(2026, 11, 29, 12, tzinfo=timezone.utc) + timedelta(seconds=self.clock)

    def ticket_owner(self):
        return dict(container_id="f"*64, lock_owner_pid=400, container_init_pid=300,
                    lock_inode=500, start_ticks=2000, boot_id="fixture-boot",
                    container_started_at="2026-11-29T10:00:00+00:00")

    def ticket_contract(self, container_id):
        return dict(contract_sha256=sorted(j.LOOP_CONTRACTS)[0], files_sha256={"fixture": "a"*64})

    def ticket_scan(self):
        self.clock += 1
        return dict(state="failed", last_started_at=self.utcnow().isoformat(),
                    last_completed_at=self.utcnow().isoformat())

    def monotonic(self):
        return self.clock

    def wait(self):
        self.clock += 100
        if self.on_wait:
            self.on_wait()

    def event(self, event_type, *, execution_id="original-admitted", event_id=None):
        args = dict(event_type=event_type, execution_id=execution_id, correlation_id="correlation",
                    organization_id="aot", principal_id="service:test", capability_name="fixture.read",
                    stage="completed" if event_type.endswith("completed") else "received",
                    payload={"fixture": True}, occurred_at=datetime.now(timezone.utc))
        if event_id:
            args["event_id"] = event_id
        return es.OrchestrationEvent(**args)

    def append(self, event):
        store = sj.SegmentedOrchestrationEventStore(self.profile)
        try:
            store.append_event(event)
        finally:
            store.close()

    def admitted(self):
        self.append(self.event("orchestration.request.received"))
        self.append(self.event("orchestration.capability.invoking"))


@pytest.fixture
def private(tmp_path, monkeypatch):
    host = PrivateJournal(tmp_path / "journal")
    monkeypatch.setattr(j, "_JournalHost", lambda: host)
    before = j.inspect_before()
    ref = dict(approval_id="planapproval-" + "a" * 32, plan_fingerprint="b" * 64,
               step_index=0, claim_id="c" * 64, owner_evidence_sha256="d" * 64)
    calls = []
    def require_claim():
        calls.append("original_claim_and_lock")
    adapter = j.RetainedJournalAdmission(scope_sha256="e" * 64, reference=ref,
        before=before, require_original_claim=require_claim)
    yield host, adapter, before, calls
    adapter.close()


def reopen(adapter):
    adapter.close()
    return j.RetainedJournalAdmission(scope_sha256=adapter.scope, reference=adapter.reference,
        before=adapter.before, require_original_claim=adapter.require_original_claim)


def test_actual_sql_barrier_blocks_new_request_but_allows_original_terminal(private):
    host, adapter, before, calls = private
    host.admitted()
    assert host.state()["reservation_count"] == 1
    completed = host.event("orchestration.capability.completed", event_id="original-result")
    host.on_wait = lambda: (host.append(completed), setattr(host, "on_wait", None))
    proof = adapter.arm_and_drain()
    assert proof["state"]["reservation_count"] == proof["state"]["pending_outcomes"] == 0
    assert calls and host.events == ["pause"]
    with pytest.raises(sj.JournalUnavailable, match="MAINTENANCE"):
        host.append(host.event("orchestration.request.received", execution_id="new-request"))
    assert host.state()["reservation_count"] == 0
    assert adapter.resume()["barriers"] == before["barriers"]
    host.append(host.event("orchestration.request.received", execution_id="new-request"))
    assert host.state()["reservation_count"] == 1


def test_pending_original_outcome_is_reconciled_without_provider_replay(private, monkeypatch):
    host, adapter, _, _ = private
    host.admitted()
    original = host.event("orchestration.capability.completed", event_id="lost-provider-result")
    store = sj.SegmentedOrchestrationEventStore(host.profile)
    monkeypatch.setattr(store, "_refresh", lambda *_: (_ for _ in ()).throw(OSError("archive temporarily unavailable")))
    store.append_event(original)
    store.close()
    assert host.state()["pending_outcomes"] == host.state()["reservation_count"] == 1
    adapter.arm_and_drain()
    assert host.events == ["pause", "reconcile_original_outcomes"]
    with closing(sqlite3.connect(host.path)) as db:
        assert db.execute("SELECT count(*) FROM orchestration_events WHERE event_id=?",
                          (original.event_id,)).fetchone()[0] == 1
    adapter.resume()
    assert host.state()["pending_outcomes"] == host.state()["reservation_count"] == 0


@pytest.mark.parametrize("phase", ["armed", "resumed"])
def test_crash_after_sql_effect_recovers_exact_original_scope(private, phase):
    host, adapter, before, _ = private
    host.fail_save = phase
    if phase == "armed":
        with pytest.raises(RuntimeError, match="crash"):
            adapter.arm_and_drain()
        assert host.load(adapter.scope)["phase"] == "arming"
        recovered = reopen(adapter)
        assert recovered.arm_and_drain()["status"] == "admitted_work_drained"
    else:
        adapter.arm_and_drain()
        with pytest.raises(RuntimeError, match="crash"):
            adapter.resume()
        assert host.load(adapter.scope)["phase"] == "resuming"
        assert host.state()["barriers"] == before["barriers"]
        recovered = reopen(adapter)
    assert recovered.resume()["status"] == "original_admission_restored"
    recovered.close()


def test_rollback_rearms_and_drains_new_admitted_work_before_stop(private):
    host, adapter, _, _ = private
    assert adapter.arm_and_drain()["cycle"] == 1
    adapter.resume()
    host.admitted()  # replacement admitted work after its successful start
    host.on_wait = lambda: (host.append(host.event("orchestration.capability.completed")),
                            setattr(host, "on_wait", None))
    assert adapter.arm_and_drain()["cycle"] == 2
    assert host.state()["reservation_count"] == 0
    adapter.resume()
    assert host.events == ["pause", "resume", "pause", "resume"]


def test_retained_history_requires_actual_old_archived_event(private):
    from types import SimpleNamespace
    host, _, _, _ = private
    host.admitted()
    row = host.state()["reservations"][0]
    recent = SimpleNamespace(profile=host.profile, utcnow=lambda: datetime.now(timezone.utc))
    aged = SimpleNamespace(profile=host.profile,
        utcnow=lambda: datetime.now(timezone.utc) + timedelta(seconds=j.RETAINED_QUIET_SECONDS + 60))
    assert REAL_JOURNAL_HOST.historical_reservations(recent, [row]) == []
    assert REAL_JOURNAL_HOST.historical_reservations(aged, [row]) == [row]
    assert REAL_JOURNAL_HOST.historical_reservations(aged, [["unknown", 1, 0]]) == []


def test_aged_original_reservation_is_preserved_through_local_fence(private):
    host, adapter, before, _ = private
    host.admitted()
    host.aged.add("original-admitted")
    result = adapter.arm_and_drain()
    assert result["status"] == "admitted_work_drained"
    assert result["state"]["reservation_count"] == 1
    proof = adapter.fence_ticket_core(container_id="f" * 64, owner_lock_inode=500)
    assert proof["status"] == "ticket_core_local_projection_drained"
    assert proof["journal"]["reservation_count"] == 1
    assert adapter.resume()["barriers"] == before["barriers"]
    assert host.state()["reservation_count"] == 1  # unknown outcome is not deleted
    assert host.state()["pending_outcomes"] == 0


@pytest.mark.parametrize("remaining,started,expected", [
    (32768, 0, True), (32767, 0, False), (32768, 1, False),
])
def test_aged_survivor_must_match_entire_reservation(private, remaining, started, expected):
    host, adapter, _, _ = private
    host.aged.add("retained")
    before = [["retained", 32768, 0], ["completed", 100, 1]]
    row = dict(cycle=1, history=[dict(phase="arming", cycle=1,
                                      observed=dict(reservations=before))])
    state = dict(pending_outcomes=0, reservation_count=1,
                 reservations=[["retained", remaining, started]])
    assert adapter._historical_only(state, row) is expected


def test_unobserved_new_reservation_during_pause_cannot_be_carried(private):
    host, adapter, before, _ = private
    host.admitted()
    host.aged.update({"original-admitted", "new-after-snapshot"})
    original_cas = host.cas

    def changed_after_pause(before_state, scope, enabled):
        result = original_cas(before_state, scope, enabled)
        if enabled:
            with sql.connection(host.path, write=True) as db:
                db.execute("INSERT INTO audit_journal_inflight VALUES (?,?,?)",
                           ("new-after-snapshot", 32768, 1))
        return result

    host.cas = changed_after_pause
    with pytest.raises(PermissionError, match="DRAIN_NOT_COMPLETE"):
        adapter.arm_and_drain()
    assert host.state()["reservation_count"] == 2
    assert adapter.resume()["barriers"] == before["barriers"]
    assert host.state()["reservation_count"] == 2


def test_timeout_never_claims_drained_and_retains_owned_pause(private):
    host, adapter, _, _ = private
    host.admitted()
    with pytest.raises(PermissionError, match="DRAIN_NOT_COMPLETE"):
        adapter.arm_and_drain()
    assert host.saved["phase"] == "armed"
    assert host.state()["reservation_count"] == 1
    assert host.state()["barriers"][j.BARRIERS[0]] == sql.scoped_admission_sql(adapter._token())
    # Restoring admission is a separate retained original-host operation.
    adapter.resume()
    assert host.state()["reservation_count"] == 1


@pytest.mark.parametrize("when", ["before", "after"])
def test_foreign_barrier_is_never_borrowed_or_removed(private, when):
    host, adapter, _, _ = private
    if when == "after":
        adapter.arm_and_drain()
        sql.admission_barrier(host.path, False)
    sql.admission_barrier(host.path, True, block_invoking=True)
    foreign = host.state()["barriers"]
    with pytest.raises(PermissionError):
        if when == "before":
            j.inspect_before()
        else:
            adapter.resume()
    assert host.state()["barriers"] == foreign


@pytest.mark.parametrize("damage", ["epoch", "inode", "catalog", "schema"])
def test_original_journal_and_control_drift_is_denied(private, damage):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    if damage == "epoch":
        with sql.connection(host.path, write=True) as db:
            db.execute("UPDATE audit_journal_meta SET epoch='different'")
    elif damage == "inode":
        replacement = host.root / "replacement.sqlite3"
        sql.create_active(replacement, "fixture-epoch")
        if os.geteuid() == 0:
            os.chown(replacement, 1000, 1000)
        replacement.replace(host.path)
    elif damage == "catalog":
        host.catalog_hash = "9" * 64
    else:
        with sql.connection(host.path, write=True) as db:
            db.execute("ALTER TABLE audit_journal_inflight ADD COLUMN unknown TEXT")
    with pytest.raises(PermissionError):
        adapter.resume()
    assert host.events == ["pause"]


def test_missing_segmented_tables_never_means_no_admitted_work(private):
    host, adapter, _, _ = private
    with sql.connection(host.path, write=True) as db:
        db.execute("DROP TABLE audit_journal_pending_outcomes")
    with pytest.raises(Exception, match="SEGMENTED_ADMISSION_REQUIRED"):
        adapter.arm_and_drain()
    assert host.events == []


def test_exact_original_claim_is_required_before_every_effect(private):
    host, adapter, _, calls = private
    adapter.arm_and_drain()
    observed = len(calls)
    adapter.require_original_claim = lambda: (_ for _ in ()).throw(PermissionError("claim changed"))
    with pytest.raises(PermissionError, match="claim changed"):
        adapter.resume()
    assert len(calls) == observed and host.events == ["pause"]


@pytest.mark.parametrize("field", ["teams_claim", "scope_sha256", "before"])
def test_retained_state_cannot_be_rebound(private, field):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    row = host.load(adapter.scope)
    row[field] = {} if field != "scope_sha256" else "0" * 64
    (host.root / "state.json").write_bytes(p.canonical(row))
    with pytest.raises(PermissionError, match="ORIGINAL_RETAINED_STATE"):
        adapter.resume()
    assert host.events == ["pause"]


def test_lock_is_held_until_consumer_readbacks_and_close(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    adapter.resume()
    adapter.assert_restored()
    fd = os.open(host.root / "maintenance.lock", os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        adapter.close()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def test_read_only_restoration_without_intent_cannot_remove_an_owned_trigger(private):
    host, adapter, before, _ = private
    assert adapter.assert_restored()["cycle"] == 0
    sql.scoped_admission_cas(host.path, pin=before["pin"], scope=adapter._token(), enabled=True)
    with pytest.raises(PermissionError, match="UNRETAINED"):
        adapter.resume()
    assert host.state()["barriers"][j.BARRIERS[0]] is not None


def test_provider_terminal_alone_does_not_fence_unfinished_local_projection(private, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from jason_runtime import autonomy_worker_runtime as worker_module
    host, adapter, _, _ = private
    host.admitted()
    host.append(host.event("orchestration.capability.completed"))
    assert host.state()["reservation_count"] == 0
    store = worker_module.SQLiteOperationalWorkStore(tmp_path / "work.sqlite3")
    store.mark_scan_started(started_at=(host.utcnow() - timedelta(seconds=1)).isoformat())
    worker = object.__new__(worker_module.OperationalAutonomyMaintenance)
    worker.store, worker._next_due, worker.interval_seconds = store, 0, 1
    worker.monotonic = lambda: host.clock
    worker._current_ticket_holds = lambda: {}
    def blocked_queue():
        host.append(host.event("orchestration.request.received", execution_id="next-scan"))
        pytest.fail("paused journal admitted the next scan")
    worker.queue_source = SimpleNamespace(reconcile_candidates=blocked_queue)
    monkeypatch.setattr(worker_module, "datetime", SimpleNamespace(now=lambda _: host.utcnow()))
    def scan():
        row = store._connection.execute("SELECT last_started_at,last_completed_at,state "
                                        "FROM autonomy_ticket_worker_heartbeat WHERE singleton_id=1").fetchone()
        return dict(row)
    host.ticket_scan = scan
    adapter.arm_and_drain()
    # The old provider finished, but its synchronous local projection has not
    # returned. There is no authority to stop the child on zero reservations.
    with pytest.raises(PermissionError, match="LOCAL_PROJECTION_NOT_PROVEN"):
        adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    assert host.saved["phase"] == "fencing"
    store._connection.execute("CREATE TABLE private_post_result(receipt TEXT)")
    def finish_prior_then_next_tick():
        store._connection.execute("INSERT INTO private_post_result VALUES ('original-result')")
        host.on_wait = None
        worker.tick()  # actual production early-read failure/heartbeat path
    host.on_wait = finish_prior_then_next_tick
    proof = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    assert proof["status"] == "ticket_core_local_projection_drained"
    assert proof["scan"]["state"] == "failed"
    assert store._connection.execute("SELECT receipt FROM private_post_result").fetchone()[0] == "original-result"
    assert host.state()["reservation_count"] == 0
    adapter.resume()
    store._connection.close()


@pytest.mark.parametrize("damage", ["old_failed_scan", "completed_scan", "pid", "start_ticks", "boot_id", "loop_source"])
def test_fence_rejects_stale_scan_or_changed_original_child(private, damage):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    original = host.ticket_owner()
    if damage in ("old_failed_scan", "completed_scan"):
        host.ticket_scan = lambda: dict(state="failed" if damage == "old_failed_scan" else "completed",
            last_started_at=(host.utcnow()-timedelta(days=1)).isoformat(),
            last_completed_at=(host.utcnow()-timedelta(days=1)).isoformat())
    else:
        calls = [0]
        def owner():
            calls[0] += 1
            current = deepcopy(original)
            if calls[0] >= 2 and damage != "loop_source":
                key = "lock_owner_pid" if damage == "pid" else damage
                current[key] = "different-boot" if key == "boot_id" else current[key] + 1
            return current
        host.ticket_owner = owner
        if damage == "loop_source":
            read = [0]
            def contract(_):
                read[0] += 1
                return {"contract_sha256": "1"*64 if read[0] == 1 else "2"*64}
            host.ticket_contract = contract
    with pytest.raises(PermissionError):
        adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    assert host.saved["phase"] == "fencing"


def test_fence_recovers_only_same_durably_recorded_original_child(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    host.ticket_scan = lambda: dict(state="running", last_started_at=None, last_completed_at=None)
    with pytest.raises(PermissionError, match="NOT_PROVEN"):
        adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    recovered = reopen(adapter)
    original = host.ticket_owner()
    host.ticket_owner = lambda: dict(original, start_ticks=original["start_ticks"]+1)
    with pytest.raises(PermissionError, match="ORIGINAL_CHILD_CHANGED"):
        recovered.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    recovered.close()


def current_loop_source():
    import ast
    from hashlib import sha256
    result = {}
    root = Path(__file__).resolve().parents[2] / "implementation/runtime_service/src/jason_runtime"
    for file, keys in j.LOOP_FUNCTIONS.items():
        raw = (root/file).read_bytes()
        tree = ast.parse(raw)
        found = {}
        for node in tree.body:
            pairs = [(node.name,node)] if isinstance(node,ast.FunctionDef) else (
                [(node.name+"."+child.name,child) for child in node.body if isinstance(child,ast.FunctionDef)]
                if isinstance(node,ast.ClassDef) else [])
            for key,child in pairs:
                if key in keys:
                    found[key] = ast.get_source_segment(raw.decode(),child)
        result[file] = dict(sha256=sha256(raw).hexdigest(), functions=found)
    return result


def test_source_fence_contract_matches_the_actual_successor_loop_and_denies_drift():
    source = current_loop_source()
    assert j.validate_ticket_loop(source)["contract_sha256"] in j.LOOP_CONTRACTS
    changed = deepcopy(source)
    text = changed["autonomy_worker_runtime.py"]["functions"]["SQLiteOperationalWorkStore.mark_scan_failed"]
    changed["autonomy_worker_runtime.py"]["functions"]["SQLiteOperationalWorkStore.mark_scan_failed"] = text.replace(
        "state='failed'", "state='completed'")
    with pytest.raises(PermissionError, match="UNREVIEWED_TICKET_LOOP"):
        j.validate_ticket_loop(changed)


def test_failure_isolation_successor_preserves_exact_reviewed_predecessor_contracts():
    source = current_loop_source()
    assert j.validate_ticket_loop(source)["contract_sha256"] == (
        "e8834c747ec81b2f691b2a449d2c87cb23941ab9acf0a9352c367c18fe216f6b")
    assert j.LOOP_CONTRACTS == frozenset({
        "f3f7f29617f23df951dcab6fe353c9dd807f1b8d87377b65f97c6708a10a5a19",
        "21ceaddae1bd8a648c071b76453e77e4d321c6aa6f27fcfe7cf9e3482128e6a5",
        "0f736b062a10c72ceda687f799985062ceb1ecaac7b48ab088822f54a13d597a",
        "cafa39baefdbafd4ab957e3eaf6ae7fa4804c394343db8b43ab38b0078ec12c7",
        "1a5700deb9bc0b6a4680f851677c879a5af13f68171fccc8b2a1c7c9f761c786",
        "e8834c747ec81b2f691b2a449d2c87cb23941ab9acf0a9352c367c18fe216f6b",
        "2f4ca9b26a50dee945b3429be1970dc00b562c57cd42c845da3b6c5dd0036884",
    })
    # A missing local callback is no longer the exact earlier dispatcher:
    # the new wait scheduler must not be admitted in an unreviewed hybrid.
    previous = deepcopy(source)
    row = previous["autonomy_worker_runtime.py"]["functions"]
    line = '                        "source_admission": self._registered_source_admission,\n'
    assert row["OperationalAutonomyMaintenance.tick"].count(line) == 1
    row["OperationalAutonomyMaintenance.tick"] = row["OperationalAutonomyMaintenance.tick"].replace(line, "", 1)
    with pytest.raises(PermissionError, match="UNREVIEWED_TICKET_LOOP"):
        j.validate_ticket_loop(previous)


@pytest.mark.parametrize("fault", ["foreign_callback", "asynchronous_tick", "successful_failure", "unbounded_waiting_rechecks", "unisolated_denial"])
def test_local_source_admission_successor_keeps_unknown_loop_semantics_denied(fault):
    source = current_loop_source()
    functions = source["autonomy_worker_runtime.py"]["functions"]
    key = "OperationalAutonomyMaintenance.tick"
    if fault == "foreign_callback":
        before, after = "self._registered_source_admission", "self._unreviewed_source_admission"
    elif fault == "asynchronous_tick":
        before, after = "def tick(", "async def tick("
    elif fault == "unbounded_waiting_rechecks":
        before, after = ":min(8, self.max_candidate_evaluations_per_scan)", ":200"
    elif fault == "unisolated_denial":
        before, after = "except (OperationalAutonomyError, PermissionError, TimeoutError, ConnectionError) as exc:", "except TimeoutError as exc:"
    else:
        key = "SQLiteOperationalWorkStore.mark_scan_failed"
        before, after = "state='failed'", "state='completed'"
    assert before in functions[key]
    functions[key] = functions[key].replace(before, after, 1)
    with pytest.raises(PermissionError, match="UNREVIEWED_TICKET_LOOP|SYNCHRONOUS_LOOP_FUNCTION"):
        j.validate_ticket_loop(source)


def test_continuous_blocked_start_proof_cannot_survive_any_admission_resume(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    fence = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    assert adapter.continuously_blocked_since(fence)["original_fence_sha256"] == j._hash(fence)
    assert adapter.fenced_container_start(container_id="f"*64,
        container_started_at="2026-11-29T10:00:00+00:00") == fence
    adapter.resume()
    with pytest.raises(PermissionError, match="CONTINUOUS_PAUSE"):
        adapter.continuously_blocked_since(fence)
    adapter.arm_and_drain()
    with pytest.raises(PermissionError, match="CONTINUOUS_PAUSE"):
        adapter.continuously_blocked_since(fence)


def test_unexecuted_resume_intent_retains_continuity_only_while_exact_cycle_trigger_remains(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    fence = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    old = host.cas
    def interrupted(before, scope, enabled):
        if not enabled:
            raise RuntimeError("lost resume SQL outcome")
        return old(before, scope, enabled)
    host.cas = interrupted
    with pytest.raises(RuntimeError):
        adapter.resume()
    assert adapter.continuously_blocked_since(fence)["status"].startswith("admission_continuously")
    # A lost result AFTER the SQL effect has no continuously owned trigger.
    old(adapter.before, adapter._token(), False)
    with pytest.raises(PermissionError, match="CONTINUOUS_PAUSE"):
        adapter.continuously_blocked_since(fence)


def test_previous_cycle_resume_cannot_remove_a_later_rollback_pause(private):
    host, adapter, before, _ = private
    adapter.arm_and_drain()
    previous_token = adapter._token()
    adapter.resume()
    adapter.arm_and_drain()
    current = host.state()["barriers"]
    assert previous_token != adapter._token()
    with pytest.raises(Exception, match="FOREIGN_BARRIER"):
        sql.scoped_admission_cas(host.path, pin=before["pin"], scope=previous_token, enabled=False)
    assert host.state()["barriers"] == current


@pytest.mark.parametrize("missing", ["stopped", "absent"])
def test_admission_cannot_resume_until_every_exact_producer_is_running_and_reprobed(private, missing):
    host, adapter, before, _ = private
    adapter.arm_and_drain()
    original = host.producers
    def failed_producer(material, *, require_running=False):
        rows = original(material)
        if missing == "absent":
            rows["jason-mcp-pilot"] = {"running":False, "absent":True}
        else:
            rows["jason-mcp-pilot"].update(running=False, process_environment_verified=False)
        return j.validate_producers(rows, material, require_running=require_running)
    host.producers = failed_producer
    with pytest.raises(PermissionError):
        adapter.resume()
    assert host.state()["barriers"][j.BARRIERS[0]] is not None
    host.producers = original
    adapter.resume()
    assert host.state()["barriers"] == before["barriers"]


def test_domain_owned_replacement_refence_requires_a_new_scan_and_recovers_its_intent(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    original = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    old_scan = deepcopy(original["scan"])
    owner = host.ticket_owner()
    host.ticket_owner = lambda: dict(owner, container_id="e"*64, lock_owner_pid=401,
        start_ticks=2001, container_started_at=host.utcnow().isoformat())
    # Pin the actual new start; it may not change while the fence waits.
    replacement = host.ticket_owner()
    host.ticket_owner = lambda: deepcopy(replacement)
    host.ticket_scan = lambda: deepcopy(old_scan)
    with pytest.raises(PermissionError, match="ORIGINAL_CHILD_CHANGED"):
        adapter.fence_ticket_core(container_id="e"*64, owner_lock_inode=500)
    with pytest.raises(PermissionError, match="NOT_PROVEN"):
        adapter.fence_ticket_core(container_id="e"*64, owner_lock_inode=500, original_fence=original)
    assert host.saved["phase"] == "fencing"
    assert host.saved["history"][-1]["observed"]["original_fence_sha256"] == j._hash(original)
    recovered = reopen(adapter)
    host.ticket_scan = lambda: PrivateJournal.ticket_scan(host)
    proof = recovered.fence_ticket_core(container_id="e"*64, owner_lock_inode=500, original_fence=original)
    assert proof["ticket_owner"] == replacement
    assert j._stamp(proof["scan"]["last_started_at"]) > j._stamp(proof["confirmed_fence_at"])
    recovered.resume()
    recovered.close()


def test_new_rollback_cycle_fences_current_child_without_borrowing_old_startup_proof(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    original = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    adapter.resume()
    adapter.arm_and_drain()
    owner = host.ticket_owner()
    host.ticket_owner = lambda: dict(owner, container_id="e"*64, lock_owner_pid=401, start_ticks=2001)
    proof = adapter.fence_ticket_core(container_id="e"*64, owner_lock_inode=500, original_fence=original)
    assert proof["cycle"] == original["cycle"] + 1
    with pytest.raises(PermissionError, match="CONTINUOUS_PAUSE"):
        adapter.continuously_blocked_since(original)
    adapter.resume()


def test_uncommitted_resume_intent_can_drain_for_rollback_without_resuming_failed_producer(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    fence = adapter.fence_ticket_core(container_id="f"*64, owner_lock_inode=500)
    original_cas = host.cas
    def fail_drop(before, scope, enabled):
        if not enabled:
            raise RuntimeError("SQL not dispatched")
        return original_cas(before, scope, enabled)
    host.cas = fail_drop
    with pytest.raises(RuntimeError):
        adapter.resume()
    host.cas = original_cas
    def producer_during_failed_start(before, *, require_running=False):
        rows = producer_material(before)
        rows["jason-pmv4-ticket-core"].update(running=False, process_environment_verified=False)
        return j.validate_producers(rows, before, require_running=require_running)
    host.producers = producer_during_failed_start
    assert adapter.arm_and_drain()["cycle"] == fence["cycle"]
    assert adapter.continuously_blocked_since(fence)["cycle"] == fence["cycle"]
    assert host.events.count("resume") == 0


def test_fixed_writer_inherits_serialization_and_dies_with_original_parent(tmp_path):
    """Real Linux process/lock test of the actual sql port, on private files."""
    import signal
    import subprocess
    import sys
    import time
    root = tmp_path / "writer"
    root.mkdir()
    lock_path = root / "maintenance.lock"
    lock_path.touch(mode=0o600)
    if os.geteuid() == 0:
        # The real writer becomes UID/GID1000. Expose only this disposable test
        # directory, preserving the production writer's credential parameters.
        import tempfile
        boundary = Path(tempfile.gettempdir()).resolve()
        ancestor = root.parent.resolve()
        assert boundary in ancestor.parents or ancestor == boundary
        while ancestor != boundary:
            ancestor.chmod(ancestor.stat().st_mode | 0o111)
            ancestor = ancestor.parent
        os.chown(root, 1000, 1000)
    launcher = r'''
import fcntl,json,os,subprocess,sys
from pathlib import Path
from tools import owner_objective_journal_admission as j
root=Path(sys.argv[1])
j.ROOT=root
j._SQL_CODE=r"""
import json,os,sys,time
from pathlib import Path
root=Path(sys.argv[1])
json.load(sys.stdin)
(root/'ready.json').write_text(json.dumps({'pid':os.getpid(),'ppid':os.getppid(), 'uid':os.getuid(),'euid':os.geteuid(),'gid':os.getgid(),'egid':os.getegid(),'groups':os.getgroups()}))
while not (root/'permit').exists():
    time.sleep(.01)
(root/'late-effect').write_text('must not happen')
print('{}')
"""
host=j._JournalHost()
host.lock_fd=os.open(root/'maintenance.lock',os.O_RDWR)
fcntl.flock(host.lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
real_popen=subprocess.Popen
def private_popen(args,**kwargs):
    assert kwargs['user']==kwargs['group']==1000 and kwargs['extra_groups']==()
    assert kwargs['pass_fds']==(host.lock_fd,)
    # UID0 CI exercises the unmodified production 0-to-1000 transition. An
    # unprivileged local run uses its own identity for this private kernel test.
    if os.geteuid() != 0:
        for key in ('user','group','extra_groups'):
            kwargs.pop(key)
    child=real_popen(args,**kwargs)
    os.close(host.lock_fd)
    host.lock_fd=None
    return child
j.subprocess.Popen=private_popen
host.sql('scoped_admission_state',{'fixture':True})
'''
    process = subprocess.Popen([sys.executable, "-c", launcher, str(root)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=os.environ.copy())
    verifier = os.open(lock_path, os.O_RDWR)
    child_pid = None
    try:
        deadline = time.monotonic() + 5
        while not (root / "ready.json").exists():
            if process.poll() is not None:
                pytest.fail(process.communicate()[1].decode())
            assert time.monotonic() < deadline
            time.sleep(.01)
        ready = json.loads((root / "ready.json").read_text())
        child_pid = ready["pid"]
        assert ready["ppid"] == process.pid
        expected_uid, expected_gid = (1000, 1000) if os.geteuid() == 0 else (os.getuid(), os.getgid())
        assert ready["uid"] == ready["euid"] == expected_uid
        assert ready["gid"] == ready["egid"] == expected_gid
        if os.geteuid() == 0:
            assert ready["groups"] == []
        # Parent has already closed its fd: only the real child owns the lock.
        with pytest.raises(BlockingIOError):
            fcntl.flock(verifier, fcntl.LOCK_EX | fcntl.LOCK_NB)
        process.kill()
        process.wait(timeout=5)
        deadline = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(verifier, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() < deadline
                time.sleep(.01)
        child = Path('/proc') / str(child_pid) / 'stat'
        if child.exists():
            raw = child.read_text()
            assert raw[raw.rfind(')')+2:].split()[0] == 'Z'
        (root / "permit").write_text("parent is gone")
        time.sleep(.02)
        assert not (root / "late-effect").exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        os.close(verifier)


def rollover_private(host):
    """Private real SQLite successor with the native transition/seal receipt shape."""
    import shutil
    before = host.profile.catalog()
    old_pin = host.state()["pin"]
    ident = f"{before['generation']:032x}"
    archive = host.profile.archives / (ident + ".sqlite3")
    pending = host.profile.pending / archive.name
    sql.checkpoint(host.path)
    host.path.rename(pending)
    old_fingerprint = sj.fingerprint(pending.stat())
    shutil.copyfile(pending, archive)
    if os.geteuid() == 0:
        os.chown(archive, 0, 1000)
    archive.chmod(0o440)
    proof = sql.proof(archive)
    stamp = host.utcnow() + timedelta(seconds=1)
    host.clock += 2
    pending_row = dict(id=ident, file=archive.name, state="pending",
                       fingerprint=old_fingerprint, proof=None, closed_at=stamp.isoformat())
    sealed = {**pending_row, "state": "sealed", "fingerprint": sj.fingerprint(archive.stat()),
              "filters": {}, "proof": {**proof, "restore_verified": True,
              "restore_basis": "identical_bytes_to_full_verified_source",
              "source_before_image": archive.name, "source_before_fingerprint": old_fingerprint}}
    epoch = "fixture-epoch-" + ident
    sql.create_active(host.path, epoch)
    pending.unlink()
    if os.geteuid() == 0:
        os.chown(host.path, 1000, 1000)
    after = {**before, "epoch": epoch, "opened_at": stamp.isoformat(),
             "generation": before["generation"] + 1,
             "segments": [*before["segments"], pending_row]}
    catalog = {**after, "generation": after["generation"] + 1,
               "segments": [*before["segments"], sealed]}
    file = host.profile.control / "catalog.json"
    file.chmod(0o644)
    file.write_bytes(p.canonical(catalog))
    file.chmod(0o444)
    host.catalog_hash = j._hash(catalog)
    host.controls = lambda: (host.profile_hash, j._hash(host.profile.catalog()), host.profile.catalog()["epoch"])
    identity = lambda pin: {k: pin["file"][k] for k in ("device", "inode")}
    receipt = dict(status="verified", operation="transition", before=before, after=after,
                   source_identity=identity(old_pin), target_identity=identity(host.state()["pin"]),
                   identifier=ident, pending=archive.name)
    if not hasattr(host, "rotation_receipts"):
        host.rotation_receipts = []
    host.rotation_receipts.append(receipt)

    def archive_proof(record, original_epoch, schema, barriers):
        artifact = host.profile.artifact(record)
        assert sql.file_hash(artifact) == record["proof"]["file_sha256"]
        state = sql.scoped_admission_state(artifact)
        assert state["pin"]["epoch"] == original_epoch
        assert state["pin"]["schema_sha256"] == schema
        assert state["barriers"] == barriers
        assert state["pending_outcomes"] == 0

    def verify(original, controls, state, resumed_at):
        j.verify_resumed_rollover_lineage(original, host.profile.catalog(), state["pin"],
            resumed_at, host.rotation_receipts, archive_proof, host.utcnow())
    host.verify_resumed_rollover = verify
    return receipt


def exact_owner_rollback_adapter(host, before, calls):
    ref = dict(authority_kind="authenticated_owner_exact_release",
        approval_id="owner-mcp-"+"a"*32, action_id=p.INITIAL_ANCHOR_ACTION,
        scope_schema_id=p.INITIAL_ANCHOR_SCHEMA, scope_sha256="e"*64,
        manifest_sha256="b"*64, owner_evidence_sha256="c"*64)
    return j.RetainedJournalAdmission(scope_sha256="e"*64, reference=ref, before=before,
        require_original_claim=lambda:calls.append("original_claim_and_lock"))


@pytest.mark.parametrize("rotations", [1, 2])
def test_verified_rollover_closes_only_previously_restored_owner_rollback(private, rotations):
    host, _, before, calls = private
    adapter = exact_owner_rollback_adapter(host, before, calls)
    adapter.arm_and_drain()
    adapter.resume()
    original = deepcopy(host.saved)
    effects = list(host.events)
    for _ in range(rotations):
        rollover_private(host)
    with pytest.raises(PermissionError, match="CONTROL_OR_EPOCH_DRIFT"):
        adapter.resume()
    with pytest.raises(PermissionError, match="CONTROL_OR_EPOCH_DRIFT"):
        adapter.arm_and_drain()
    assert adapter.restored_rollback(resume=True)["status"] == "original_admission_restored_after_verified_rollover"
    assert adapter.restored_rollback()["pin"] == host.state()["pin"]
    assert host.events == effects
    assert host.saved == original
    adapter.close()


@pytest.mark.parametrize("fault", ["missing_receipt", "duplicate_receipt", "foreign_source",
    "wrong_catalog", "wrong_target", "unverified_seal", "late_resume", "foreign_barrier",
    "unresumed", "profile_drift", "producer_changed", "archive_bytes"])
def test_rollover_rejects_unproven_successor_without_effects(private, fault):
    host, _, before, calls = private
    adapter = exact_owner_rollback_adapter(host, before, calls)
    adapter.arm_and_drain()
    adapter.resume()
    receipt = rollover_private(host)
    if fault == "missing_receipt":
        host.rotation_receipts.clear()
    elif fault == "duplicate_receipt":
        host.rotation_receipts.append(deepcopy(receipt))
    elif fault == "foreign_source":
        receipt["source_identity"]["inode"] += 1
    elif fault == "wrong_catalog":
        receipt["before"]["generation"] += 1
    elif fault == "wrong_target":
        receipt["target_identity"]["inode"] += 1
    elif fault == "unverified_seal":
        catalog = host.profile.catalog()
        catalog["segments"][-1]["proof"]["restore_verified"] = False
        file = host.profile.control / "catalog.json"
        file.chmod(0o644);file.write_bytes(p.canonical(catalog));file.chmod(0o444)
    elif fault in ("unresumed", "late_resume"):
        row = host.load(adapter.scope)
        if fault == "unresumed":
            row["history"].pop()
            row["phase"] = row["history"][-1]["phase"]
        else:
            row["history"][-1]["confirmed_at"] = (host.utcnow() + timedelta(days=1)).isoformat()
        (host.root/"state.json").write_bytes(p.canonical(row))
    elif fault == "foreign_barrier":
        with sqlite3.connect(host.path) as db:
            db.execute(sql.scoped_admission_sql("a"*64))
    elif fault == "profile_drift":
        host.profile_hash = "9"*64
    elif fault == "producer_changed":
        def changed(current, *, require_running=False):
            rows = producer_material(current)
            rows["jason-pmv4-ticket-core"]["configuration_sha256"] = "9"*64
            return rows
        host.producers = changed
    elif fault == "archive_bytes":
        archive = host.profile.archives / receipt["pending"]
        archive.chmod(0o640)
        with archive.open("ab") as out:out.write(b"foreign")
    before_effects = list(host.events)
    retained = deepcopy(host.load(adapter.scope))
    with pytest.raises((PermissionError, AssertionError, sj.JournalUnavailable)):
        adapter.restored_rollback(resume=True)
    assert host.events == before_effects
    assert host.load(adapter.scope) == retained
    adapter.close()


def test_rollover_never_relaxes_teams_retained_journal(private):
    host, adapter, _, _ = private
    adapter.arm_and_drain()
    adapter.resume()
    rollover_private(host)
    with pytest.raises(PermissionError, match="CONTROL_OR_EPOCH_DRIFT"):
        adapter.restored_rollback(resume=True)


@pytest.mark.parametrize("stderr,expected", [
    (b"error: no such object: jason-pmv4-ticket-core\n", True),
    (b"Error: No such object: jason-pmv4-ticket-core\n", True),
    (b"Error response from daemon: No such container: jason-pmv4-ticket-core\n", True),
    (b"error: no such object: unrelated-container\n", False),
    (b"permission denied connecting to Docker socket\n", False),
    (b"error: no such object: jason-pmv4-ticket-core-other\n", False),
    (b"error: no such object: jason-pmv4-ticket-core\nother failure", False),
])
def test_exact_container_absence(stderr, expected):
    assert j.exact_container_absent(stderr, "jason-pmv4-ticket-core") is expected
