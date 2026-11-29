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
