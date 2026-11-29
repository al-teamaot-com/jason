"""Private real-SQLite preservation; no host action or provider invocation."""
from copy import deepcopy
from pathlib import Path
import json
import os
import sqlite3

import pytest

from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from tools import owner_objective_json_registry_alignment as m

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "DATA_UID", os.geteuid())
    previous_umask = os.umask(0o077)
    source = tmp_path / "original.sqlite3"
    store = SQLitePlaybookRegistry(source)
    payload = json.loads((ROOT / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_text())
    payload["playbook"]["version"] = "1.0.0-private.1"
    first = store.stage(payload, actor="private-owner")
    store.activate(first.document.playbook_id, first.document.version, actor="private-owner")
    second_payload = deepcopy(payload); second_payload["playbook"]["version"] = "1.0.0-private.2"
    second = store.stage(second_payload, actor="private-owner")
    store.activate(second.document.playbook_id, second.document.version, actor="private-owner")
    db = store._connection
    db.executescript("""
        CREATE TABLE retained_extra(id INTEGER PRIMARY KEY AUTOINCREMENT, text_value TEXT, bytes_value BLOB, real_value REAL);
        CREATE INDEX extra_text ON retained_extra(text_value);
        CREATE TABLE extra_audit(value TEXT NOT NULL);
        CREATE TRIGGER extra_insert AFTER INSERT ON retained_extra BEGIN INSERT INTO extra_audit(value) VALUES('inserted'); END;
        CREATE VIEW extra_view AS SELECT id,text_value FROM retained_extra;
        INSERT INTO retained_extra(id,text_value,bytes_value,real_value) VALUES(5,'private Unicode Ω',X'0001FEFF',0.125);
        PRAGMA application_id=42;
        PRAGMA user_version=17;
    """)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    # This committed row is in WAL, not merely the on-disk main-file baseline.
    db.execute("INSERT INTO retained_extra(text_value,bytes_value,real_value) VALUES(?,?,?)",
               ("committed-in-wal", b"new-wal", -1.5))
    yield source, store, tmp_path
    store.close()
    os.umask(previous_umask)


def test_complete_registry_schema_rows_audits_and_committed_wal_are_preserved(registry):
    source, store, tmp = registry
    before = m.database_evidence(source)
    assert before["family"]["-wal"]["size"] > 0
    snapshot = tmp / "before.sqlite3"
    prepared = m.capture_snapshot(source, snapshot, expected_source=before)
    assert prepared["logical"] == before["logical"]
    assert all(prepared["family"][suffix] is None for suffix in m.FAMILY[1:])
    assert set(prepared["logical"]["tables"]) >= {
        "json_playbooks", "json_playbook_registry_meta", "json_playbook_lifecycle_events",
        "retained_extra", "extra_audit", "sqlite_sequence"}
    assert prepared["logical"]["tables"]["json_playbooks"]["row_count"] == 2
    assert prepared["logical"]["tables"]["retained_extra"]["row_count"] == 2
    assert prepared["logical"]["tables"]["extra_audit"]["row_count"] == 2
    assert m.database_evidence(source) == before
    destination = tmp / "canonical.sqlite3"
    result = m.publish_snapshot(snapshot, destination, expected_snapshot=prepared)
    assert not snapshot.exists() and result["logical"] == before["logical"]
    assert result["family"][""]["inode"] == prepared["family"][""]["inode"]


def test_post_cutover_authorized_write_survives_rollback_to_original_inode(registry):
    source, store, tmp = registry
    before = m.database_evidence(source)
    snapshot = tmp / "before.sqlite3"
    prepared = m.capture_snapshot(source, snapshot, expected_source=before)
    destination = tmp / "canonical.sqlite3"
    m.publish_snapshot(snapshot, destination, expected_snapshot=prepared)
    with sqlite3.connect(destination) as current:
        current.execute("PRAGMA journal_mode=WAL")
        current.execute("INSERT INTO retained_extra(text_value,bytes_value,real_value) VALUES(?,?,?)",
                        ("authorized-after-cutover", b"must-survive", 2.5))
        current.commit()
        latest = m.database_evidence(destination)
        latest_file = tmp / "latest.sqlite3"
        image = m.capture_snapshot(destination, latest_file, expected_source=latest)
    result = m.restore_latest_snapshot(latest_file, source, expected_target=before,
        snapshot_logical=image["logical"], snapshot_sha256=image["image_sha256"])
    assert result["family"][""]["inode"] == before["family"][""]["inode"]
    assert result["logical"] == latest["logical"]
    assert store._connection.execute("SELECT text_value FROM retained_extra ORDER BY id").fetchall()[-1][0] == (
        "authorized-after-cutover")


def test_foreign_destination_and_sidecars_are_never_overwritten(registry):
    source, _, tmp = registry
    before = m.database_evidence(source)
    snapshot = tmp / "before.sqlite3"
    prepared = m.capture_snapshot(source, snapshot, expected_source=before)
    destination = tmp / "canonical.sqlite3"
    sidecar = Path(str(destination) + "-wal"); sidecar.write_bytes(b"foreign")
    with pytest.raises(PermissionError, match="DESTINATION_ALREADY_PRESENT"):
        m.publish_snapshot(snapshot, destination, expected_snapshot=prepared)
    assert sidecar.read_bytes() == b"foreign" and not destination.exists()
    sidecar.unlink(); destination.write_bytes(b"foreign registry")
    with pytest.raises(PermissionError, match="DESTINATION_ALREADY_PRESENT"):
        m.publish_snapshot(snapshot, destination, expected_snapshot=prepared)
    assert destination.read_bytes() == b"foreign registry" and snapshot.exists()


def test_inactive_original_drift_prevents_rollback_overwrite(registry):
    source, store, tmp = registry
    before = m.database_evidence(source)
    image_path = tmp / "latest.sqlite3"
    image = m.capture_snapshot(source, image_path, expected_source=before)
    store._connection.execute("INSERT INTO extra_audit(value) VALUES('unattributed-original-write')")
    changed = m.database_evidence(source)
    with pytest.raises(PermissionError, match="UNRELATED_ORIGINAL_CONTENTS"):
        m.restore_latest_snapshot(image_path, source, expected_target=before,
            snapshot_logical=image["logical"], snapshot_sha256=image["image_sha256"])
    assert m.database_evidence(source)["logical"] == changed["logical"]


def test_changed_source_or_snapshot_is_not_copy_authority(registry):
    source, store, tmp = registry
    before = m.database_evidence(source)
    store._connection.execute("INSERT INTO extra_audit(value) VALUES('changed-before-backup')")
    with pytest.raises(PermissionError, match="SOURCE_BEFORE_CHANGED"):
        m.capture_snapshot(source, tmp / "not-created.sqlite3", expected_source=before)
    assert not (tmp / "not-created.sqlite3").exists()
    before = m.database_evidence(source)
    snapshot = tmp / "prepared.sqlite3"
    image = m.capture_snapshot(source, snapshot, expected_source=before)
    with sqlite3.connect(snapshot) as changed:
        changed.execute("INSERT INTO extra_audit(value) VALUES('changed-private-image')")
    with pytest.raises(PermissionError, match="PREPARED_SNAPSHOT_CHANGED"):
        m.publish_snapshot(snapshot, tmp / "canonical.sqlite3", expected_snapshot=image)


def test_interrupted_actual_backup_does_not_change_source_or_publish_partial_database(registry, monkeypatch):
    source, store, tmp = registry
    store._connection.execute("CREATE TABLE large_extra(id INTEGER PRIMARY KEY, data BLOB)")
    store._connection.executemany("INSERT INTO large_extra(data) VALUES(?)", [(b"x" * 8192,)] * 200)
    before = m.database_evidence(source)
    observed = []
    def interrupt(status, remaining, total):
        observed.append((remaining, total))
        if remaining > 0:
            raise RuntimeError("private interruption during page copy")
    monkeypatch.setattr(m, "_backup_progress", interrupt)
    with pytest.raises(RuntimeError, match="private interruption"):
        m.capture_snapshot(source, tmp / "incomplete.sqlite3", expected_source=before)
    assert observed and observed[0][0] > 0
    assert m.database_evidence(source) == before
    assert not (tmp / "canonical.sqlite3").exists()


def test_lost_restore_response_is_reconciled_without_copying_again(registry, monkeypatch):
    source, store, tmp = registry
    before = m.database_evidence(source)
    latest_file = tmp / "latest.sqlite3"
    image = m.capture_snapshot(source, latest_file, expected_source=before)
    with sqlite3.connect(latest_file) as latest:
        latest.execute("INSERT INTO extra_audit(value) VALUES('later canonical write')")
    image = dict(m.database_evidence(latest_file), image_sha256=m._bytes_hash(latest_file))
    original = m._copy_database
    def lose_response(read, write):
        original(read, write)
        raise TimeoutError("private response loss after commit")
    monkeypatch.setattr(m, "_copy_database", lose_response)
    with pytest.raises(TimeoutError):
        m.restore_latest_snapshot(latest_file, source, expected_target=before,
            snapshot_logical=image["logical"], snapshot_sha256=image["image_sha256"])
    monkeypatch.setattr(m, "_copy_database", lambda *_: pytest.fail("restore replayed"))
    result = m.restore_latest_snapshot(latest_file, source, expected_target=before,
        snapshot_logical=image["logical"], snapshot_sha256=image["image_sha256"])
    assert result["logical"] == image["logical"]
    assert store._connection.execute("SELECT value FROM extra_audit ORDER BY rowid").fetchall()[-1][0] == (
        "later canonical write")


def test_closed_wal_readonly_evidence_never_creates_canonical_sidecars(registry,monkeypatch):
    source,store,tmp = registry
    store.close()
    before = m.database_family(source)
    assert all(before[suffix] is None for suffix in m.FAMILY[1:])
    assert source.read_bytes()[18:20] == b"\x02\x02"
    created = []
    original = m.tempfile.TemporaryDirectory
    def private_directory(*args,**kwargs):
        result = original(*args,**kwargs)
        created.append(Path(result.name))
        return result
    monkeypatch.setattr(m.tempfile,"TemporaryDirectory",private_directory)
    for _ in range(3):
        result = m.database_evidence(source)
        assert result["family"] == before
        assert result["logical"]["tables"]["json_playbooks"]["row_count"] == 2
    assert created and all(not path.exists() for path in created)
    assert m.database_family(source) == before


def test_closed_wal_capture_and_rollback_preserve_absent_sidecars_and_original_inode(registry):
    source,store,tmp = registry
    store.close()
    family = m.database_family(source)
    assert all(family[suffix] is None for suffix in m.FAMILY[1:])
    before = m.database_evidence(source)
    first = tmp/"closed-before.sqlite3"
    image = m.capture_snapshot(source,first,expected_source=before)
    assert m.database_family(source) == family
    destination = tmp/"closed-canonical.sqlite3"
    m.publish_snapshot(first,destination,expected_snapshot=image)
    with sqlite3.connect(destination) as db:
        db.execute("INSERT INTO retained_extra(text_value) VALUES('latest-closed-data')")
        db.commit()
    latest = m.database_evidence(destination)
    snapshot = tmp/"closed-latest.sqlite3"
    saved = m.capture_snapshot(destination,snapshot,expected_source=latest)
    result = m.restore_latest_snapshot(snapshot,source,expected_target=before,
        snapshot_logical=saved["logical"],snapshot_sha256=saved["image_sha256"])
    assert result["logical"] == latest["logical"]
    assert result["family"][""]["inode"] == family[""]["inode"]
    assert all(result["family"][suffix] is None for suffix in m.FAMILY[1:])


def test_new_wal_commit_during_private_read_is_not_ignored(registry,monkeypatch):
    source,store,tmp = registry
    store.close()
    original = m._readonly
    changed = []
    def raced(path):
        if not changed and Path(path).parent.name.startswith("jason-registry-read-"):
            changed.append(True)
            with sqlite3.connect(source) as db:
                db.execute("INSERT INTO retained_extra(text_value) VALUES('new-canonical-commit')")
                db.commit()
        return original(path)
    monkeypatch.setattr(m,"_readonly",raced)
    with pytest.raises(PermissionError,match="CHANGED"):
        m.database_evidence(source)
    assert changed


@pytest.fixture
def actual_uid_registry(tmp_path, monkeypatch):
    """Real credential boundary, private files, and the unchanged fixed data port."""
    if os.geteuid() != 0:
        pytest.skip("Actual UID0 to UID1000 boundary requires the existing disposable Root gate")
    import fcntl
    import tempfile
    from types import SimpleNamespace

    assert m.DATA_UID == 1000
    previous_umask = os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="registry-actual-uid-", dir="/tmp") as private:
        data = Path(private)
        os.chown(data, 1000, 1000)
        source = data / "original.sqlite3"
        destination = data / "canonical.sqlite3"
        store = SQLitePlaybookRegistry(source)
        payload = json.loads((ROOT / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_text())
        payload["playbook"]["version"] = "1.0.0-private.uid"
        staged = store.stage(payload, actor="private-owner")
        store.activate(staged.document.playbook_id, staged.document.version, actor="private-owner")
        store._connection.executescript(
            "CREATE TABLE retained_uid_extra(value TEXT NOT NULL);"
            "INSERT INTO retained_uid_extra(value) VALUES('original');")
        store.close()
        for suffix in m.FAMILY:
            member = Path(str(source) + suffix)
            if member.exists():
                os.chown(member, 1000, 1000)
                member.chmod(0o600)
        ledger = tmp_path / "root-ledger"
        ledger.mkdir(mode=0o700)
        work = ledger / ("a" * 64 + ".registry")
        work.mkdir(mode=0o700)
        os.chown(work, 1000, 1000)
        lock = ledger / "maintenance.lock"
        lock.touch(mode=0o600)
        lock_fd = os.open(lock, os.O_RDWR)
        journal = SimpleNamespace(lock_fd=lock_fd,
            acquire=lambda: fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB))
        host = object.__new__(m.RegistryAlignmentHost)
        host._held = True
        host.plan = object()
        host._own_reference = {"fixture": "original-retained-claim"}
        claims = []
        host._retained = lambda plan, ref: claims.append((plan, ref))
        host._barrier_for = lambda plan, ref: SimpleNamespace(host=journal)
        host._workdir = lambda plan: work
        original_program = m._DATA_PROGRAM
        replacements = (
            "from pathlib import Path\n"
            "from tools import owner_objective_json_registry_alignment as registry\n"
            f"registry.SOURCE=Path({str(source)!r})\n"
            f"registry.DESTINATION=Path({str(destination)!r})\n"
            "owner_data_port=registry.owner_data_port")
        child_program = original_program.replace(
            "from tools.owner_objective_json_registry_alignment import owner_data_port", replacements)
        monkeypatch.setattr(m, "_DATA_PROGRAM", child_program)
        try:
            yield SimpleNamespace(data=data, source=source, destination=destination, ledger=ledger,
                work=work, lock=lock, lock_fd=lock_fd, host=host, claims=claims, program=child_program)
        finally:
            os.close(lock_fd)
            os.umask(previous_umask)


def test_actual_uid1000_port_preserves_closed_images_under_root_only_ancestors(actual_uid_registry):
    import stat
    case = actual_uid_registry
    host = case.host
    before = host._data("source-evidence")
    assert all(before["family"][suffix] is None for suffix in m.FAMILY[1:])
    image = host._data("capture-before", before, working=True)
    assert image["logical"] == before["logical"]
    assert host._data("source-evidence") == before
    assert all(image["family"][suffix] is None for suffix in m.FAMILY[1:])
    published = host._data("publish", image, working=True)
    assert published["logical"] == before["logical"]
    with sqlite3.connect(case.destination) as current:
        current.execute("INSERT INTO retained_uid_extra(value) VALUES('later-authorized-write')")
        current.commit()
    # The original same-image consumers own all legitimate post-cutover files.
    for suffix in m.FAMILY:
        member = Path(str(case.destination) + suffix)
        if member.exists():
            os.chown(member, 1000, 1000)
    latest = host._data("destination-evidence")
    saved = host._data("capture-latest", latest, working=True)
    restored = host._data("restore", dict(expected_target=before, logical=saved["logical"],
        image_sha256=saved["image_sha256"]), working=True)
    assert restored["logical"] == latest["logical"]
    assert restored["family"][""]["inode"] == before["family"][""]["inode"]
    assert host._data("remove-destination", latest["family"], working=True) == {"destination_absent": True}
    assert host._data("discard-latest", working=True) == {"private_latest_absent": True}
    assert not case.destination.exists() and not (case.work / "latest.sqlite3").exists()
    assert case.ledger.stat().st_uid == 0 and stat.S_IMODE(case.ledger.stat().st_mode) == 0o700
    assert case.work.stat().st_uid == case.work.stat().st_gid == 1000
    assert stat.S_IMODE(case.work.stat().st_mode) == 0o700
    assert len(case.claims) == 6


def _delayed_uid_program(case):
    hook = f"""
import os,time
_fixture_data=Path({str(case.data)!r})
_fixture_copy=registry._copy_database
def _delayed_copy(read,write):
    scratch=[str(Path(db.execute('PRAGMA database_list').fetchone()[2]).parent) for db in (read,write)]
    (_fixture_data/'ready.json').write_text(json.dumps({{
        'pid':os.getpid(),'ppid':os.getppid(),'uid':os.getuid(),'gid':os.getgid(),
        'groups':os.getgroups(),'scratch':scratch}}))
    while not (_fixture_data/'permit').exists():
        time.sleep(.01)
    (_fixture_data/'late-effect').write_text('must not happen')
    return _fixture_copy(read,write)
registry._copy_database=_delayed_copy
"""
    return case.program.replace("owner_data_port=registry.owner_data_port",
        "owner_data_port=registry.owner_data_port\n" + hook)


def _wait_uid_ready(case, process=None):
    import time
    deadline = time.monotonic() + 8
    while not (case.data / "ready.json").exists():
        if process is not None and process.poll() is not None:
            pytest.fail(process.communicate()[1].decode())
        assert time.monotonic() < deadline, "Actual writer did not reach the controlled copy boundary"
        time.sleep(.01)
    row = json.loads((case.data / "ready.json").read_text())
    assert row["uid"] == row["gid"] == 1000 and row["groups"] == []
    return row


def _cleanup_uid_scratch(ready):
    import shutil
    for value in ready["scratch"]:
        path = Path(value)
        assert path.parent == Path("/tmp")
        assert path.name.startswith(("jason-registry-read-", "jason-registry-backup-"))
        shutil.rmtree(path, ignore_errors=True)


def test_actual_uid1000_mutating_writer_keeps_lock_and_dies_with_root_parent(actual_uid_registry):
    import fcntl
    import signal
    import subprocess
    import sys
    import time
    case = actual_uid_registry
    before = case.host._data("source-evidence")
    launcher = r"""
import fcntl,json,os,subprocess,sys
from pathlib import Path
from types import SimpleNamespace
root,work,lock,program,source_before=json.load(sys.stdin)
sys.path.insert(0,root)
from tools import owner_objective_json_registry_alignment as m
m._DATA_PROGRAM=program
fd=os.open(lock,os.O_RDWR)
journal=SimpleNamespace(lock_fd=fd,acquire=lambda:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB))
host=object.__new__(m.RegistryAlignmentHost)
host._held=True;host.plan=object();host._own_reference={'fixture':'original-retained-claim'}
host._retained=lambda *args:None
host._barrier_for=lambda *args:SimpleNamespace(host=journal)
host._workdir=lambda plan:Path(work)
real_popen=subprocess.Popen
def inherited_child(args,**kwargs):
    assert kwargs['user']==kwargs['group']==1000 and kwargs['extra_groups']==()
    assert kwargs['pass_fds']==(fd,) and kwargs['start_new_session'] is True
    child=real_popen(args,**kwargs)
    os.close(fd)
    journal.lock_fd=None
    return child
m.subprocess.Popen=inherited_child
host._data('capture-before',source_before,working=True)
"""
    process = subprocess.Popen([sys.executable, "-I", "-B", "-c", launcher],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    process.stdin.write(json.dumps([str(ROOT), str(case.work), str(case.lock),
                                   _delayed_uid_program(case), before]).encode())
    process.stdin.close()
    process.stdin = None
    verifier = os.open(case.lock, os.O_RDWR)
    ready = None
    try:
        ready = _wait_uid_ready(case, process)
        assert ready["ppid"] == process.pid
        # The Root parent closed its descriptor: only its actual writer owns it.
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
        child = Path("/proc") / str(ready["pid"]) / "stat"
        if child.exists():
            raw = child.read_text()
            assert raw[raw.rfind(")") + 2:].split()[0] == "Z"
        (case.data / "permit").write_text("parent is gone")
        time.sleep(.02)
        assert not (case.data / "late-effect").exists()
        assert case.host._data("source-evidence") == before
        assert not case.destination.exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)
        if ready is not None:
            try:
                os.kill(ready["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
            _cleanup_uid_scratch(ready)
        os.close(verifier)


def test_actual_uid1000_mutating_timeout_kills_group_and_joins_before_return(actual_uid_registry, monkeypatch):
    import fcntl
    import subprocess
    case = actual_uid_registry
    before = case.host._data("source-evidence")
    monkeypatch.setattr(m, "_DATA_PROGRAM", _delayed_uid_program(case))
    real_popen = subprocess.Popen
    children = []
    def bounded_child(args, **kwargs):
        assert kwargs["user"] == kwargs["group"] == 1000 and kwargs["extra_groups"] == ()
        assert kwargs["pass_fds"] == (case.lock_fd,)
        child = real_popen(args, **kwargs)
        children.append(child)
        communicate = child.communicate
        child.communicate = lambda input, timeout: communicate(input, timeout=2)
        return child
    monkeypatch.setattr(m.subprocess, "Popen", bounded_child)
    ready = None
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            case.host._data("capture-before", before, working=True)
        ready = _wait_uid_ready(case)
        assert len(children) == 1 and children[0].poll() is not None
        with pytest.raises(ChildProcessError):
            os.waitpid(children[0].pid, os.WNOHANG)
        fcntl.flock(case.lock_fd, fcntl.LOCK_UN)
        verifier = os.open(case.lock, os.O_RDWR)
        try:
            fcntl.flock(verifier, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(verifier)
        (case.data / "permit").write_text("timeout already joined the writer")
        assert not (case.data / "late-effect").exists() and not case.destination.exists()
    finally:
        if ready is not None:
            _cleanup_uid_scratch(ready)
