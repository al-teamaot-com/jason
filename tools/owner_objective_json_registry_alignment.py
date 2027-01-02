"""Exact preserved JSON-registry alignment under the existing Root release claim.

This production@2 action is dormant until independently admitted. It moves no
provider authority, creates no registry records, and does not establish JSON
worker policy readiness. SQLite snapshots preserve the complete committed
database; rollback carries later destination writes back to the original file.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import subprocess
import time
import tempfile
from urllib.parse import quote

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as a
from tools import owner_objective_ticket_core_release as ticket

ACTION = "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS"
SCHEMA = "json-registry-consumer-alignment-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_json_registry_alignment.py"
SOURCE = Path("/var/lib/jason/openclaw/json-playbooks.sqlite3")
DESTINATION = Path("/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3")
REGISTRY_ENV = "JASON_JSON_PLAYBOOK_DB"
CONSUMERS = ("jason-runtime", "jason-mcp-pilot", "jason-pmv4-ticket-core")
PEERS = ("jason-teams-gateway", "jason-pmv4-shadow-gateway", "openbao")
DATA_UID = 1000
MAX_DATABASE_BYTES = 256 * 1024 * 1024
FAMILY = ("", "-wal", "-shm", "-journal")
# Exact reviewed legacy settings contracts, verified against installed bytes.
# The independently deployed four-file Core repair leaves composition.py unchanged.
# Neither pin grants execution or establishes registry consumer readiness.
LEGACY_TICKET_SOURCE = "13917410bb0ea1d5d37a314b3a3f131d416bf154"
LEGACY_REPAIRED_TICKET_SOURCE = "1ac4868799804c0f42183832768742141899a6cc"
LEGACY_REPAIRED_TICKET_REVIEW = "f51bb72799fdc0a7162a62e696689eed85ad2aca"
LEGACY_REPAIRED_TICKET_REVIEW_PATH = "config/ticket-core-code-repair-v2-review.json"
LEGACY_REPAIRED_TICKET_REVIEW_SHA256 = "45d2e9230dd98b9677334cd90c0494b8aaa9ee54649fcfafbf803ee5a4a2bbe0"
LEGACY_TICKET_SOURCES = frozenset((LEGACY_TICKET_SOURCE, LEGACY_REPAIRED_TICKET_SOURCE))
LEGACY_TICKET_MODULE = "implementation/runtime_service/src/jason_runtime/composition.py"
LEGACY_TICKET_MODULE_SHA256 = "12f837359df38d17788dea195efbb1790a6727abd40e8e4d22a6c240cbf2d5ff"
LEGACY_TICKET_MODE = "legacy-ticket-core-registry-nonconsumer"


def need(value, code):
    if not value:
        raise PermissionError("JSON_REGISTRY_ALIGNMENT_" + code)


def _legacy_ticket_contract(revision=LEGACY_TICKET_SOURCE):
    need(revision in LEGACY_TICKET_SOURCES, "EXACT_REVIEWED_LEGACY_SOURCE")
    return dict(registry_setting=REGISTRY_ENV, configured_fixed_destination=str(DESTINATION),
        parsed_fixed_destination=None, consumer_mode=LEGACY_TICKET_MODE,
        source_revision=revision, module_path="/app/" + LEGACY_TICKET_MODULE,
        module_sha256=LEGACY_TICKET_MODULE_SHA256, has_registry_field=False,
        references_registry_setting=False, application_composed=False,
        establishes_registry_consumption=False)


def _configuration_contract_valid(name, row):
    normal = dict(registry_setting=REGISTRY_ENV, parsed_fixed_destination=str(DESTINATION),
                  application_composed=False)
    contract = row["configuration_contract"]
    if name == ticket.CONTAINER and row["source_revision"] in LEGACY_TICKET_SOURCES:
        return contract == _legacy_ticket_contract(row["source_revision"])
    return contract == normal


def _verify_legacy_ticket_source(git, revision, candidate):
    """Verify only immutable legacy and reviewed repair settings sources."""
    need(revision in LEGACY_TICKET_SOURCES, "EXACT_REVIEWED_LEGACY_SOURCE")
    # Preserve the original trusted lineage to the admitted protected candidate.
    git("merge-base", "--is-ancestor", LEGACY_TICKET_SOURCE, candidate)
    if revision == LEGACY_REPAIRED_TICKET_SOURCE:
        # The exact repair projection was intentionally not merged. Bind it
        # to its immutable protected review, not a generic equivalent tree.
        git("merge-base", "--is-ancestor", LEGACY_REPAIRED_TICKET_REVIEW, candidate)
        review = git("show", LEGACY_REPAIRED_TICKET_REVIEW + ":" +
                     LEGACY_REPAIRED_TICKET_REVIEW_PATH)
        need(sha256(review).hexdigest() == LEGACY_REPAIRED_TICKET_REVIEW_SHA256,
             "EXACT_PROTECTED_LEGACY_REPAIR_REVIEW")
        reviewed = json.loads(review)
        need(reviewed["candidate_sha"] == revision
             and reviewed["rollback_sha"] == LEGACY_TICKET_SOURCE
             and reviewed["production_authority"] is False,
             "EXACT_PROTECTED_LEGACY_REPAIR_REVIEW")
        git("merge-base", "--is-ancestor", LEGACY_TICKET_SOURCE, revision)
    source = git("show", revision + ":" + LEGACY_TICKET_MODULE)
    need(sha256(source).hexdigest() == LEGACY_TICKET_MODULE_SHA256,
         "EXACT_REVIEWED_LEGACY_SETTINGS_SOURCE")


def _hash(value):
    return sha256(p.canonical(value)).hexdigest()


def _hex(value, length=64):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(length) + "}", value)


def _file(path, *, mode=0o600):
    path = Path(path)
    need(".." not in path.parts and not path.is_symlink()
         and (path.is_absolute() or len(path.parts) == 1), "EXACT_DATABASE_PATH")
    if path.is_absolute():
        need(path.resolve() == path, "DATABASE_PATH_ALIAS")
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
         and info.st_uid == info.st_gid == DATA_UID
         and stat.S_IMODE(info.st_mode) == mode
         and 0 <= info.st_size <= MAX_DATABASE_BYTES, "DATABASE_CUSTODY_OR_BOUND")
    return info


def _identity(info):
    return dict(device=info.st_dev, inode=info.st_ino, uid=info.st_uid,
                gid=info.st_gid, mode=stat.S_IMODE(info.st_mode))


@contextmanager
def _data_input(path):
    path = Path(path)
    before = _file(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(stream.fileno())
        need((_identity(actual), actual.st_size, actual.st_mtime_ns) ==
             (_identity(before), before.st_size, before.st_mtime_ns), "OPENED_DATA_FILE_CHANGED")
        yield stream
        after = os.fstat(stream.fileno())
        current = _file(path)
        need((_identity(after), after.st_size, after.st_mtime_ns) ==
             (_identity(current), current.st_size, current.st_mtime_ns) ==
             (_identity(before), before.st_size, before.st_mtime_ns), "DATA_FILE_CHANGED_WHILE_READ")


def _bytes_hash(path):
    result = sha256()
    with _data_input(path) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def database_family(path):
    """Identity plus stable bytes for the complete SQLite family.

    Shared-memory bytes are coordination data, not database content. Retain
    their identity/custody but do not treat ordinary reader lock changes as a
    different committed registry.
    """
    path = Path(path)
    result = {}
    for suffix in FAMILY:
        item = Path(str(path) + suffix)
        if not os.path.lexists(item):
            result[suffix] = None
            continue
        before = _file(item)
        value = _identity(before)
        if suffix != "-shm":
            value.update(size=before.st_size, mtime_ns=before.st_mtime_ns,
                         sha256=_bytes_hash(item))
        after = _file(item)
        need(_identity(before) == _identity(after)
             and (suffix == "-shm" or (before.st_size, before.st_mtime_ns) ==
                  (after.st_size, after.st_mtime_ns)), "DATABASE_CHANGED_DURING_READ")
        result[suffix] = value
    need(result[""] is not None, "DATABASE_MISSING")
    need(result["-journal"] is None or result["-journal"]["size"] == 0,
         "UNRESOLVED_ROLLBACK_JOURNAL")
    need(result["-wal"] is None or result["-wal"]["size"] == 0
         or result["-shm"] is not None, "READONLY_WAL_INDEX_REQUIRED")
    return result


def _identifier(value):
    need(isinstance(value, str) and "\x00" not in value, "SCHEMA_IDENTIFIER")
    return '"' + value.replace('"', '""') + '"'


def _cell(value):
    if value is None:
        return ["null"]
    if type(value) is int:
        return ["integer", str(value)]
    if type(value) is float:
        return ["real", value.hex()]
    if isinstance(value, str):
        return ["text", value]
    if isinstance(value, bytes):
        return ["blob", value.hex()]
    raise PermissionError("JSON_REGISTRY_ALIGNMENT_UNSUPPORTED_SQLITE_VALUE")


def logical_contents(connection):
    """Complete ordinary-table content and schema, without application writes."""
    need(connection.execute("PRAGMA quick_check").fetchall() == [("ok",)],
         "SQLITE_INTEGRITY")
    connection.execute("BEGIN")
    try:
        schema = connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
        need(schema and any(row[0:2] == ("table", "json_playbooks") for row in schema),
             "EXISTING_PLAYBOOK_REGISTRY_REQUIRED")
        table_list = {row[1]: row for row in connection.execute("PRAGMA table_list")
                      if row[0] == "main"}
        tables = {}
        for kind, name, _, sql in schema:
            if kind != "table":
                continue
            need(not re.match(r"\s*CREATE\s+VIRTUAL\s+TABLE\b", sql or "", re.I),
                 "UNSUPPORTED_VIRTUAL_REGISTRY_TABLE")
            columns = connection.execute("PRAGMA table_xinfo(" + _identifier(name) + ")").fetchall()
            need(name in table_list and len(table_list[name]) >= 5, "SQLITE_TABLE_METADATA")
            without_rowid = bool(table_list[name][4])
            names = {str(column[1]).casefold() for column in columns}
            rowid = next((item for item in ("rowid", "_rowid_", "oid") if item not in names), None)
            need(without_rowid or rowid is not None, "UNVERIFIABLE_HIDDEN_ROWID")
            select = "*" if without_rowid else _identifier(rowid) + ",*"
            hashes = [sha256(p.canonical([_cell(value) for value in row])).hexdigest()
                      for row in connection.execute("SELECT " + select + " FROM " + _identifier(name))]
            tables[name] = dict(columns_sha256=_hash(columns), row_count=len(hashes),
                                rows_sha256=_hash(sorted(hashes)), without_rowid=without_rowid)
        properties = {key: connection.execute("PRAGMA " + key).fetchone()[0]
                      for key in ("application_id", "user_version", "encoding")}
        material = dict(schema_sha256=_hash(schema), tables=tables, properties=properties)
        return dict(material, logical_sha256=_hash(material))
    finally:
        connection.execute("ROLLBACK")


def _readonly(path):
    connection = sqlite3.connect("file:" + quote(str(path), safe="/") + "?mode=ro",
                                 uri=True, timeout=5, isolation_level=None)
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA trusted_schema=OFF")
    return connection


@contextmanager
def _database_reader(path, before):
    # mode=ro still creates -wal/-shm when a WAL-mode database has no
    # sidecars. Never let a read-only review create them in canonical storage.
    # With no WAL bytes, copy only the exact main image to private scratch,
    # checking the complete family before and after. This branch is forbidden
    # whenever any WAL bytes may contain committed state. Such a database uses
    # SQLite's WAL-aware read-only connection with its existing sidecars.
    wal = before["-wal"]
    if wal is None or wal["size"] == 0:
        with tempfile.TemporaryDirectory(prefix="jason-registry-read-", dir="/tmp") as temporary:
            private = Path(temporary) / "read.sqlite3"
            copied = sha256(); size = 0
            with _data_input(path) as source:
                fd = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as target:
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        size += len(block)
                        need(size <= MAX_DATABASE_BYTES, "PRIVATE_READ_SNAPSHOT_BOUND")
                        copied.update(block); target.write(block)
            need(size == before[""]["size"] and copied.hexdigest() == before[""]["sha256"]
                 and database_family(path) == before, "COMPLETE_NO_WAL_IMAGE_CHANGED")
            db = _readonly(private)
            try:
                yield db
            finally:
                db.close()
    else:
        need(before["-shm"] is not None, "EXISTING_WAL_INDEX_REQUIRED")
        db = _readonly(path)
        try:
            yield db
        finally:
            db.close()
    need(database_family(path) == before, "COMPLETE_FAMILY_CHANGED_DURING_READ")


def database_evidence(path):
    before = database_family(path)
    with _database_reader(path, before) as connection:
        logical = logical_contents(connection)
    after = database_family(path)
    need(before == after, "DATABASE_CHANGED_DURING_SNAPSHOT")
    return dict(family=after, logical=logical)


def _backup_progress(status, remaining, total):
    """Existing SQLite backup progress hook; tests interrupt actual page copies."""


def _copy_database(source, destination):
    started = time.monotonic()
    def progress(status, remaining, total):
        need(time.monotonic() - started <= 60, "SQLITE_BACKUP_TIME_BOUND")
        _backup_progress(status, remaining, total)
    source.backup(destination, pages=64, progress=progress, sleep=0.01)


def _sync_file(path):
    with Path(path).open("rb") as stream:
        os.fsync(stream.fileno())
    fd = os.open(Path(path).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def capture_snapshot(source, snapshot, *, expected_source):
    """Data-owner backup to a new closed snapshot; never a main-file WAL copy."""
    need(os.geteuid() == DATA_UID, "EXISTING_DATA_OWNER_REQUIRED")
    source, snapshot = Path(source), Path(snapshot)
    need(database_evidence(source) == expected_source, "SOURCE_BEFORE_CHANGED")
    need(not any(os.path.lexists(Path(str(snapshot) + suffix)) for suffix in FAMILY),
         "SNAPSHOT_SLOT_OCCUPIED")
    fd = os.open(snapshot, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    # SQLite canonicalizes relative filenames before opening them. A data-owner
    # process inherits this private cwd but cannot traverse its Root-only parents.
    # Build a closed SQLite backup in private scratch, then copy only that complete
    # image through relative file descriptors into the retained working directory.
    with tempfile.TemporaryDirectory(prefix="jason-registry-backup-", dir="/tmp") as temporary:
        complete = Path(temporary) / "complete.sqlite3"
        private_fd = os.open(complete, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(private_fd)
        with _database_reader(source, expected_source["family"]) as read:
            write = sqlite3.connect(str(complete), timeout=5, isolation_level=None)
            try:
                write.execute("PRAGMA synchronous=FULL")
                _copy_database(read, write)
                need(write.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete",
                     "CLOSED_SNAPSHOT_JOURNAL")
            finally:
                write.close()
        saved = database_evidence(complete)
        need(saved["logical"] == expected_source["logical"]
             and all(saved["family"][suffix] is None for suffix in FAMILY[1:]),
             "COMPLETE_PRIVATE_SQLITE_BACKUP")
        destination = _file(snapshot)
        need(destination.st_size == 0, "NEW_WORKING_SNAPSHOT_CHANGED")
        out = os.open(snapshot, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(out, "wb") as target, _data_input(complete) as input_stream:
            need(_identity(os.fstat(target.fileno())) == _identity(destination)
                 and os.fstat(target.fileno()).st_size == 0, "WORKING_SNAPSHOT_IDENTITY_CHANGED")
            size = 0
            for block in iter(lambda: input_stream.read(1024 * 1024), b""):
                size += len(block)
                need(size <= MAX_DATABASE_BYTES, "WORKING_SNAPSHOT_COPY_BOUND")
                target.write(block)
            target.flush(); os.fsync(target.fileno())
        need(_identity(_file(snapshot)) == _identity(destination)
             and _bytes_hash(snapshot) == saved["family"][""]["sha256"], "CLOSED_WORKING_IMAGE_COPY")
    _sync_file(snapshot)
    actual = database_evidence(snapshot)
    need(actual["logical"] == expected_source["logical"]
         and all(actual["family"][suffix] is None for suffix in FAMILY[1:]),
         "COMPLETE_CLOSED_SNAPSHOT")
    need(database_evidence(source) == expected_source, "SOURCE_CHANGED_DURING_BACKUP")
    return dict(actual, image_sha256=_bytes_hash(snapshot))


def _rename_absent(source, destination):
    """Linux atomic no-replace publication of a closed, verified SQLite image."""
    library = ctypes.CDLL(None, use_errno=True)
    function = getattr(library, "renameat2", None)
    need(function is not None, "ATOMIC_NOREPLACE_UNAVAILABLE")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    result = function(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def publish_snapshot(snapshot, destination, *, expected_snapshot):
    need(os.geteuid() == DATA_UID, "EXISTING_DATA_OWNER_REQUIRED")
    snapshot, destination = Path(snapshot), Path(destination)
    need(database_evidence(snapshot) == {key: expected_snapshot[key] for key in ("family", "logical")}
         and _bytes_hash(snapshot) == expected_snapshot["image_sha256"], "PREPARED_SNAPSHOT_CHANGED")
    need(all(expected_snapshot["family"][suffix] is None for suffix in FAMILY[1:]),
         "SNAPSHOT_MUST_BE_CLOSED")
    need(not any(os.path.lexists(Path(str(destination) + suffix)) for suffix in FAMILY),
         "DESTINATION_ALREADY_PRESENT")
    _rename_absent(snapshot, destination)
    _sync_file(destination)
    actual = database_evidence(destination)
    need(actual["logical"] == expected_snapshot["logical"]
         and actual["family"][""] == expected_snapshot["family"][""],
         "EXACT_DESTINATION_PUBLICATION")
    return actual


def restore_latest_snapshot(snapshot, target, *, expected_target, snapshot_logical, snapshot_sha256):
    """Restore all latest canonical writes into the original file atomically.

    The caller must have retained the original restore intent before invoking
    this function, drained producers and stopped every affected writer. An
    already committed backup is recognized from the exact desired logical
    image; an unrelated third state is never overwritten.
    """
    need(os.geteuid() == DATA_UID, "EXISTING_DATA_OWNER_REQUIRED")
    snapshot, target = Path(snapshot), Path(target)
    source = database_evidence(snapshot)
    need(source["logical"] == snapshot_logical and _bytes_hash(snapshot) == snapshot_sha256
         and all(source["family"][suffix] is None for suffix in FAMILY[1:]),
         "LATEST_IMMUTABLE_SNAPSHOT_CHANGED")
    original_identity = {key: expected_target["family"][""][key]
                         for key in ("device", "inode", "uid", "gid", "mode")}
    need(_identity(_file(target)) == original_identity, "ORIGINAL_FILE_REPLACED")
    # Opening the already-owned original as its data owner lets SQLite recover
    # only its own interrupted backup journal. No schema/application constructor
    # is run and no replacement inode is introduced.
    write = sqlite3.connect(str(target), timeout=5, isolation_level=None)
    try:
        with _database_reader(snapshot, source["family"]) as read:
            actual = logical_contents(write)
            need(actual in (expected_target["logical"], snapshot_logical),
                 "UNRELATED_ORIGINAL_CONTENTS")
            if actual != snapshot_logical:
                write.execute("PRAGMA synchronous=FULL")
                _copy_database(read, write)
    finally:
        write.close()
    _sync_file(target)
    after = database_evidence(target)
    need(after["logical"] == snapshot_logical
         and {key: after["family"][""][key] for key in original_identity} == original_identity,
         "LATEST_STATE_RESTORE_UNVERIFIED")
    return after


def _database_shape(value):
    need(isinstance(value, dict) and set(value) == {"family", "logical"}, "EXACT_DATABASE_EVIDENCE")
    family, logical = value["family"], value["logical"]
    need(isinstance(family, dict) and set(family) == set(FAMILY) and family[""] is not None,
         "EXACT_DATABASE_FAMILY")
    for suffix, item in family.items():
        if item is None:
            continue
        fields = {"device", "inode", "uid", "gid", "mode"}
        if suffix != "-shm":
            fields |= {"size", "mtime_ns", "sha256"}
        need(isinstance(item, dict) and set(item) == fields
             and type(item["device"]) is int and item["device"] >= 0
             and type(item["inode"]) is int and item["inode"] > 0
             and item["uid"] == item["gid"] == DATA_UID and item["mode"] == 0o600,
             "EXACT_DATABASE_IDENTITY")
        if suffix != "-shm":
            need(type(item["size"]) is int and 0 <= item["size"] <= MAX_DATABASE_BYTES
                 and type(item["mtime_ns"]) is int and item["mtime_ns"] > 0
                 and _hex(item["sha256"]), "EXACT_DATABASE_BYTES")
    need(isinstance(logical, dict) and set(logical) ==
         {"schema_sha256", "tables", "properties", "logical_sha256"}
         and _hex(logical["schema_sha256"]) and isinstance(logical["tables"], dict)
         and "json_playbooks" in logical["tables"], "COMPLETE_LOGICAL_EVIDENCE")
    for name, table in logical["tables"].items():
        need(isinstance(name, str) and name and isinstance(table, dict)
             and set(table) == {"columns_sha256", "row_count", "rows_sha256", "without_rowid"}
             and _hex(table["columns_sha256"]) and _hex(table["rows_sha256"])
             and type(table["row_count"]) is int and table["row_count"] >= 0
             and type(table["without_rowid"]) is bool, "EVERY_TABLE_BOUND")
    need(set(logical["properties"]) == {"application_id", "user_version", "encoding"}
         and logical["logical_sha256"] == _hash({key: logical[key] for key in
             ("schema_sha256", "tables", "properties")}), "COMPLETE_LOGICAL_DIGEST")


def admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    required = {IMPLEMENTATION, "tools/owner_objective_journal_admission.py",
                "implementation/orchestrator/journal_sql.py", "tools/deploy_live_container.py",
                "tools/pmv4_host_release_guard.py"}
    need(required.issubset(pins.get("files_sha256", {})), "PINNED_SHARED_RELEASE_CLOSURE")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT, component_id=COMPONENT)


@dataclass(frozen=True)
class RegistryAlignmentPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    evidence: dict

    def scope(self):
        from tools.owner_objective_journal_admission import scope_effect
        return dict(action=ACTION, scope_schema_id=SCHEMA, component_id=COMPONENT,
            capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha, rollback_sha=self.rollback_sha,
            owner_policy_sha256=sha256(self.owner_policy).hexdigest(),
            native_config_sha256=sha256(self.native_config).hexdigest(),
            source_registry=str(SOURCE), destination_registry=str(DESTINATION),
            observed=self.evidence, journal_effect=scope_effect(self.evidence["journal_admission"]),
            affected_consumers=list(CONSUMERS),
            registry_nonconsumers=[name for name, row in self.evidence["consumers"].items()
                if row["configuration_contract"].get("consumer_mode") == LEGACY_TICKET_MODE],
            environment_delta={REGISTRY_ENV: str(DESTINATION)},
            unchanged_images=True, unchanged_work_database=str(ticket.WORK_DB),
            unchanged_promotion_database=str(ticket.PROMOTION_DB),
            permitted_effects=["pause-exact-three-consumers-after-producer-drain",
                "sqlite-backup-complete-registry-as-existing-data-owner",
                "retain-immutable-before-and-latest-rollback-images",
                "publish-fixed-shared-registry-without-replacing-foreign-files",
                "clone-same-images-with-only-registry-setting-and-audit-label-change",
                "restore-owned-admission-before-config-storage-readback",
                "rollback-preserving-latest-canonical-writes-and-original-file-inode",
                "remove-only-owned-created-destination-after-verified-restoration"],
            rollback="latest-canonical-destination-to-original-never-stale-before-image",
            global_freeze=ticket.release_boundary_scope(self.evidence),
            changes_policy_contents=False, changes_authority=False,
            changes_provider_credentials=False, establishes_worker_policy_readiness=False)

    @property
    def digest(self):
        return _hash(self.scope())


def build_plan(*, source_sha, reviewed_sha, rollback_sha, owner_policy, native_config, evidence):
    need(all(_hex(item, 40) for item in (source_sha, reviewed_sha, rollback_sha)),
         "EXACT_REVIEWED_SOURCE")
    owner, cfg = a.owner_from(owner_policy), a.document(native_config)
    need(cfg.get("production_release_contract_version") == "2.0.0"
         and COMPONENT in cfg.get("operations", [])
         and cfg.get("source_sha") == rollback_sha
         and cfg.get("tenant_id") == owner.tenant and cfg.get("owner_oid") == owner.owner_oid
         and cfg.get("owner_identity_id") == owner.owner_principal, "INDEPENDENT_PRODUCTION_V2_REGISTRATION")
    required = {"source_registry", "destination_directory", "destination_absent", "consumers",
                "canonical_files", "protected_peers", "protected_files", "freeze_sha256",
                "owner_lock_inode", "journal_admission", "boundary_sha256", "root_ledger_device"}
    need(ticket.release_boundary_valid(evidence, required), "EXACT_ALIGNMENT_EVIDENCE")
    _database_shape(evidence["source_registry"])
    directory = evidence["destination_directory"]
    need(isinstance(directory, dict) and set(directory) == {"device", "inode", "uid", "gid", "mode"}
         and directory["uid"] in (0, DATA_UID) and directory["gid"] in (0, DATA_UID)
         and type(directory["device"]) is int and directory["device"] >= 0
         and type(directory["inode"]) is int and directory["inode"] > 0
         and type(directory["mode"]) is int and directory["mode"] & 0o002 == 0
         and evidence["destination_absent"] is True
         and evidence["root_ledger_device"] == directory["device"], "FIXED_SHARED_DESTINATION_CUSTODY")
    need(isinstance(evidence["consumers"], dict) and set(evidence["consumers"]) == set(CONSUMERS),
         "EXACT_THREE_CONSUMERS")
    for name, row in evidence["consumers"].items():
        need(isinstance(row, dict) and set(row) == {
            "container_id", "image_id", "source_revision", "before_config_sha256",
            "after_config_sha256", "labels_sha256", "original_registry_setting",
            "configuration_contract"} and _hex(row["container_id"])
            and re.fullmatch(r"sha256:[0-9a-f]{64}", row["image_id"])
            and _hex(row["source_revision"], 40)
            and all(_hex(row[key]) for key in ("before_config_sha256", "after_config_sha256", "labels_sha256"))
            and row["before_config_sha256"] != row["after_config_sha256"]
            and row["original_registry_setting"] in (None, str(SOURCE))
            and _configuration_contract_valid(name, row),
            "UNCHANGED_IMAGE_EXACT_CONFIG_DELTA")
    need(set(evidence["canonical_files"]) == {str(ticket.WORK_DB), str(ticket.PROMOTION_DB)},
         "UNCHANGED_WORK_PROMOTION_STORES")
    for item in evidence["canonical_files"].values():
        need(set(item) == {"device", "inode", "uid", "gid"}
             and item["uid"] == item["gid"] == DATA_UID
             and type(item["device"]) is int and item["device"] >= 0
             and type(item["inode"]) is int and item["inode"] > 0, "CANONICAL_FILE_IDENTITY")
    need(set(evidence["protected_peers"]) == set(PEERS), "PROTECTED_PEERS")
    for name, item in evidence["protected_peers"].items():
        need((name == "jason-pmv4-shadow-gateway" or item.get("running") is True) and set(item) == {"container_id", "image_id", "config_sha256", "running"}
             and type(item["running"]) is bool
             and _hex(item["container_id"]) and _hex(item["config_sha256"])
             and re.fullmatch(r"sha256:[0-9a-f]{64}", item["image_id"]), "PROTECTED_PEER_IDENTITY")
    need(evidence["protected_files"] and all(_hex(value) for value in evidence["protected_files"].values())
         and _hex(evidence["boundary_sha256"])
         and type(evidence["owner_lock_inode"]) is int and evidence["owner_lock_inode"] > 0,
         "CURRENT_INDEPENDENT_BOUNDARY")
    from tools.owner_objective_journal_admission import scope_effect
    scope_effect(evidence["journal_admission"])
    result = RegistryAlignmentPlan(source_sha, reviewed_sha, rollback_sha, bytes(owner_policy),
                                   bytes(native_config), json.loads(p.canonical(evidence)))
    need(len(p.canonical(result.scope())) <= 1_000_000, "REVIEW_SCOPE_BOUND")
    return result


def validate_plan(plan):
    need(type(plan) is RegistryAlignmentPlan and plan == build_plan(
        source_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha, rollback_sha=plan.rollback_sha,
        owner_policy=plan.owner_policy, native_config=plan.native_config, evidence=plan.evidence),
        "EXACT_IMMUTABLE_PLAN")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    logical = plan.evidence["source_registry"]["logical"]
    count = logical["tables"]["json_playbooks"]["row_count"]
    legacy = plan.scope()["registry_nonconsumers"]
    compatibility = ("Ticket Core " + plan.evidence["consumers"][ticket.CONTAINER]["source_revision"]
        + " stays a registry nonconsumer until its separate reviewed image release. "
        if legacy else "Verify the Ticket Core settings parser. ")
    impact = ("Preserve all " + str(count) + " versions, " + str(len(logical["tables"]))
        + " tables, schema/audits: " + str(SOURCE) + " to " + str(DESTINATION)
        + ". UID1000 SQLite backup; immutable before/latest snapshots. Pause/drain admission; fence Ticket Core; "
        "stop all three consumers. Clone same images; change only JASON_JSON_PLAYBOOK_DB and audit labels. "
        "Resume admission; verify actual env/mount/inode/data and Runtime/MCP parsers. " + compatibility
        + "Rollback carries every later canonical write to the original inode before restoring originals and removing "
        "the owned destination. " + ("Normal release policy stays unchanged." if "release_policy_sha256" in plan.evidence
                                     else "Global freeze stays active."))
    return ReviewedNativeProfile(COMPONENT, a.document(plan.native_config)["policy_digest"],
        "Preserve and align the shared JSON playbook registry", impact,
        "No empty replacement registry, provider effect, new grant, policy publication, image upgrade, broad mount, "
        "or JSON execution activation. New Ticket Core policy consumption still requires its separately reviewed release.",
        ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1], "arguments": dict(
            component_id=COMPONENT, candidate_sha=plan.source_sha, rollback_sha=plan.rollback_sha,
            scope_sha256=plan.digest, manifest_sha256=plan.digest, action_id=ACTION, scope_schema_id=SCHEMA)},),
        maximum_lifetime_seconds=900)


class SignedRegistryAlignmentDecision(a.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def retained_intent(plan, reference):
    validate_plan(plan); a.reference_fields(reference)
    return dict(schema_version="1.0", authority_kind="verified_original_teams_plan",
        scope_sha256=plan.digest, scope=plan.scope(), teams_claim=reference,
        owner_policy=plan.owner_policy.decode(), native_config=plan.native_config.decode())


def restore_intent(row):
    need(isinstance(row, dict) and set(row) == {"schema_version", "authority_kind", "scope_sha256",
        "scope", "teams_claim", "owner_policy", "native_config"}
        and row["schema_version"] == "1.0" and row["authority_kind"] == "verified_original_teams_plan",
        "RETAINED_ORIGINAL_INTENT")
    scope = row["scope"]
    plan = build_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        rollback_sha=scope["rollback_sha"], owner_policy=row["owner_policy"].encode(),
        native_config=row["native_config"].encode(), evidence=scope["observed"])
    need(plan.scope() == scope and plan.digest == row["scope_sha256"], "RETAINED_SCOPE_CHANGED")
    return plan, a.reference_fields(row["teams_claim"])


def transact(plan, *, host, decision):
    validate_plan(plan)
    need(type(decision) is SignedRegistryAlignmentDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        host._decision = decision
        reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host._own_reference = reference
        host.retain_intent(retained_intent(plan, reference))
        try:
            host.align(plan, reference)
            host.verify_aligned(plan, reference)
            host.record_result(plan, reference, "json_registry_alignment_verified")
        except BaseException:
            host.rollback(plan, reference)
            host.verify_original(plan, reference)
            host.record_result(plan, reference, "json_registry_alignment_rollback_verified")
            raise
        return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))


def recover(row, *, host, decision):
    plan, reference = restore_intent(row)
    need(type(decision) is SignedRegistryAlignmentDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        host._decision = decision
        host._own_reference = reference
        actual, outcome = decision.retained(plan)
        need(actual == reference, "RECOVERY_ORIGINAL_SIGNED_CLAIM")
        if outcome is not None:
            return outcome
        terminal = host.terminal_result(plan, reference)
        if terminal == "json_registry_alignment_verified":
            return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))
        if terminal == "json_registry_alignment_rollback_verified":
            host.verify_original(plan, reference)
            return dict(status=terminal, scope_sha256=plan.digest)
        # No new cutover is dispatched after interruption. A current complete
        # cutover may be proved read-only; otherwise reverse this exact attempt,
        # carrying the latest committed canonical data through rollback.
        try:
            host.verify_aligned(plan, reference)
        except (PermissionError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError):
            host.rollback(plan, reference)
            host.verify_original(plan, reference)
            host.record_result(plan, reference, "json_registry_alignment_rollback_verified")
            return dict(status="json_registry_alignment_rollback_verified", scope_sha256=plan.digest)
        host.record_result(plan, reference, "json_registry_alignment_verified")
        return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))


# This fixed UID1000 helper has no path, SQL, executable or consumer argument.
# Root selects its independently verified immutable closure before invocation.
_DATA_PROGRAM = """import json,sys
sys.path[:0]=[__PINNED_ROOT_CLOSURE__]
from tools.owner_objective_json_registry_alignment import owner_data_port
value=json.loads(sys.stdin.read(2_000_001))
print(json.dumps(owner_data_port(value),sort_keys=True,separators=(',',':')))
"""
_SETTINGS_PROGRAM = """import json,os,sys
name=sys.argv[1]
assert name in ('jason-runtime','jason-mcp-pilot','jason-pmv4-ticket-core')
assert os.environ['JASON_JSON_PLAYBOOK_DB']=='/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3'
if name=='jason-mcp-pilot':
 from jason_mcp.json_playbook_admin import registry_path
 value=str(registry_path())
else:
 from jason_runtime.composition import RuntimeSettings
 value=str(RuntimeSettings.from_env().registered_json_shadow_registry)
print(json.dumps({'registry_setting':'JASON_JSON_PLAYBOOK_DB',
 'parsed_fixed_destination':value,'application_composed':False},sort_keys=True))
"""


# Standard-library source observation only: never import the old composition,
# instantiate settings, open a registry, or infer consumption from an env value.
_LEGACY_TICKET_SETTINGS_PROGRAM = """import ast,hashlib,json,os,sys
from pathlib import Path
assert sys.argv[1]=='jason-pmv4-ticket-core'
path=Path('/app/implementation/runtime_service/src/jason_runtime/composition.py')
assert path.resolve(strict=True)==path and path.is_file() and not path.is_symlink()
raw=path.read_bytes();assert 0<len(raw)<=2000000
nodes=[node for node in ast.parse(raw).body if isinstance(node,ast.ClassDef) and node.name=='RuntimeSettings']
assert len(nodes)==1
fields=[node.target.id for node in nodes[0].body if isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name)]
print(json.dumps({'registry_setting':'JASON_JSON_PLAYBOOK_DB',
 'configured_fixed_destination':os.environ['JASON_JSON_PLAYBOOK_DB'],
 'parsed_fixed_destination':None,'consumer_mode':'legacy-ticket-core-registry-nonconsumer',
 'source_revision':os.environ['JASON_SOURCE_REVISION'],'module_path':str(path),
 'module_sha256':hashlib.sha256(raw).hexdigest(),
 'has_registry_field':'registered_json_shadow_registry' in fields,
 'references_registry_setting':b'JASON_JSON_PLAYBOOK_DB' in raw,
 'application_composed':False,'establishes_registry_consumption':False},sort_keys=True))
"""


def _closed_snapshot(path):
    value = database_evidence(path)
    need(all(value["family"][suffix] is None for suffix in FAMILY[1:]), "CLOSED_SNAPSHOT_REQUIRED")
    return dict(value, image_sha256=_bytes_hash(path))


def _remove_owned_family(path, expected):
    # The current canonical data was already backed up and restored under the
    # original retained claim. Missing members permit an interrupted cleanup;
    # every remaining member must still be the exact observed owned file.
    for suffix in FAMILY:
        member = Path(str(path) + suffix)
        saved = expected[suffix]
        if not os.path.lexists(member):
            continue
        need(saved is not None, "FOREIGN_DESTINATION_FAMILY")
        info = _file(member)
        need(_identity(info) == {key: saved[key] for key in _identity(info)}, "OWNED_DESTINATION_IDENTITY")
        if suffix != "-shm":
            need(info.st_size == saved["size"] and info.st_mtime_ns == saved["mtime_ns"]
                 and _bytes_hash(member) == saved["sha256"], "OWNED_DESTINATION_CONTENT")
    for suffix in ("-journal", "-wal", "-shm", ""):
        member = Path(str(path) + suffix)
        if os.path.lexists(member):
            member.unlink()
            install.sync(member.parent)


def owner_data_port(request):
    need(os.geteuid() == DATA_UID and isinstance(request, dict)
         and set(request) == {"operation", "value"}, "FIXED_DATA_OWNER_PORT")
    operation, value = request["operation"], request["value"]
    need(operation in ("source-evidence", "destination-evidence", "capture-before",
        "capture-latest", "publish", "restore", "remove-destination", "discard-latest"), "FIXED_DATA_OPERATION")
    if operation == "source-evidence":
        need(value is None, "READONLY_DATA_ARGUMENTS")
        return database_evidence(SOURCE)
    if operation == "destination-evidence":
        need(value is None, "READONLY_DATA_ARGUMENTS")
        return database_evidence(DESTINATION)
    work = Path.cwd()
    info = Path(".").lstat()
    need(work.name.endswith(".registry") and _hex(work.name[:-9])
         and stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == DATA_UID
         and stat.S_IMODE(info.st_mode) == 0o700, "RETAINED_PRIVATE_WORKING_DIRECTORY")
    if operation == "discard-latest":
        need(value is None, "FIXED_PRIVATE_DISCARD_ARGUMENTS")
        for suffix in FAMILY:
            member = Path("latest.sqlite3" + suffix)
            if os.path.lexists(member):
                _file(member)
        for suffix in ("-journal", "-wal", "-shm", ""):
            member = Path("latest.sqlite3" + suffix)
            if os.path.lexists(member):
                member.unlink()
        install.sync(Path("."))
        return {"private_latest_absent": True}
    if operation in ("capture-before", "capture-latest"):
        source = SOURCE if operation == "capture-before" else DESTINATION
        target = Path("before.sqlite3" if operation == "capture-before" else "latest.sqlite3")
        _database_shape(value)
        return capture_snapshot(source, target, expected_source=value)
    if operation == "publish":
        return publish_snapshot(Path("before.sqlite3"), DESTINATION, expected_snapshot=value)
    if operation == "restore":
        need(isinstance(value, dict) and set(value) == {"expected_target", "logical", "image_sha256"},
             "EXACT_RESTORE_ARGUMENTS")
        return restore_latest_snapshot(Path("latest.sqlite3"), SOURCE,
            expected_target=value["expected_target"], snapshot_logical=value["logical"],
            snapshot_sha256=value["image_sha256"])
    need(isinstance(value, dict) and set(value) == set(FAMILY), "EXACT_CREATED_FAMILY")
    _remove_owned_family(DESTINATION, value)
    return {"destination_absent": all(not os.path.lexists(Path(str(DESTINATION) + suffix))
                                    for suffix in FAMILY)}


def _directory(path):
    need(path.is_absolute() and path.resolve(strict=True) == path, "FIXED_DIRECTORY_PATH")
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid in (0, DATA_UID)
         and info.st_gid in (0, DATA_UID) and not info.st_mode & 0o002, "FIXED_DIRECTORY_CUSTODY")
    return _identity(info)


def _mounts_path(row, path):
    matching = [item for item in ticket.mounts(row) if item[0] == "bind" and item[3] is True
        and Path(item[2]) in path.parents
        and Path(item[1]) / path.relative_to(item[2]) == path]
    need(len(matching) == 1 and not any(Path(item[2]) == path
         or (matching[0][2] != item[2] and Path(item[2]) in path.parents)
         for item in ticket.mounts(row)), "EXACT_SHARED_DIRECTORY_MOUNT")


def _source_revision(row):
    env = ticket.environment(row)
    revision = env.get("JASON_SOURCE_REVISION")
    need(_hex(revision, 40), "PRESERVED_IMAGE_SOURCE_REVISION")
    labels = row["Config"].get("Labels") or {}
    for key in ("org.opencontainers.image.revision", "com.teamaot.jason.source_revision"):
        need(labels.get(key) in (None, revision), "CONFLICTING_IMAGE_SOURCE_LABEL")
    return revision


def _consumer_process_identity(name, row):
    state = row.get("State", {}) if isinstance(row, dict) else {}
    need(name in CONSUMERS and isinstance(row, dict) and row.get("Name") == "/" + name
         and _hex(row.get("Id")) and re.fullmatch(r"sha256:[0-9a-f]{64}", row.get("Image", ""))
         and state.get("Running") is True and type(state.get("Pid")) is int and state["Pid"] > 1
         and isinstance(state.get("StartedAt"), str) and state["StartedAt"],
         "ACTUAL_SETTINGS_PROCESS_REQUIRED")
    return dict(container_id=row["Id"], image_id=row["Image"],
        config_sha256=ticket.config_fingerprint(row), source_revision=_source_revision(row),
        pid=state["Pid"], started_at=state["StartedAt"])


def _after_labels(original, revision, digest):
    return dict(original, **{"org.opencontainers.image.revision": revision,
        "com.teamaot.jason.source_revision": revision,
        "com.teamaot.jason.deployment-purpose": "production",
        "com.teamaot.jason.release-scope": digest})


class RegistryAlignmentHost(ticket.TicketCoreReleaseHost):
    """Fixed three-consumer storage cutover using the existing release transaction."""

    def __init__(self, candidate, reviewed):
        super().__init__(candidate, reviewed)
        self._barrier = None
        self._decision = None

    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins, _ = anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY, "SELECTED_INDEPENDENT_GENERATION")
        if execution:
            need(anchor.state_is_own_executor(p), "EXISTING_FIXED_EXECUTOR_REQUIRED")
        return pins

    @contextmanager
    def lock(self):
        self.boundary_pins(execution=True)
        need(not self._held, "NON_NESTED_TRANSACTION")
        with self.guard.host_release_transaction():
            self._held = True
            try:
                yield
            finally:
                if self._barrier is not None:
                    self._barrier.close()
                    self._barrier = None
                self._held = False

    def _peers(self):
        values = {}
        for name in PEERS:
            row = self._container(name)
            # The protected shadow gateway may intentionally remain stopped;
            # its exact running state still belongs to the approved before-image.
            need(type(row["State"]["Running"]) is bool
                 and (name == "jason-pmv4-shadow-gateway" or row["State"]["Running"]),
                 "REQUIRED_PROTECTED_PEER_RUNNING")
            values[name] = dict(container_id=row["Id"], image_id=row["Image"],
                                config_sha256=ticket.config_fingerprint(row), running=row["State"]["Running"])
        return values

    def _protected(self):
        return a.AuthorityEnrollmentHost(self.candidate, self.reviewed)._protected()

    def _canonical(self):
        result = {}
        for path in (ticket.WORK_DB, ticket.PROMOTION_DB):
            info = path.lstat()
            need(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
                 and info.st_nlink == 1 and info.st_uid == info.st_gid == DATA_UID
                 and stat.S_IMODE(info.st_mode) == 0o600, "UNCHANGED_CANONICAL_STORE_CUSTODY")
            result[str(path)] = {key: _identity(info)[key] for key in ("device", "inode", "uid", "gid")}
        return result

    def _data(self, operation, value=None, *, working=False):
        from tools.owner_objective_journal_admission import _writer_parent_death
        mutation = operation not in ("source-evidence", "destination-evidence")
        need(not mutation or self._held, "HELD_DATA_EFFECT")
        inherited = ()
        if mutation:
            self._retained(self.plan, self._own_reference)
            journal = self._barrier_for(self.plan, self._own_reference).host
            # Recovery cleanup may be the first data operation in this process.
            # Reacquire only the existing serialization lock; never arm or resume
            # admission here. The original retained transaction owns those effects.
            journal.acquire()
            need(type(journal.lock_fd) is int and journal.lock_fd >= 0, "HELD_JOURNAL_SERIALIZATION")
            inherited = (journal.lock_fd,)
        closure = str(Path(__file__).resolve().parents[1])
        code = _DATA_PROGRAM.replace("__PINNED_ROOT_CLOSURE__", repr(closure))
        parent_pid = os.getpid()
        # No runuser wrapper: the actual writer is the fenced direct child.
        child = subprocess.Popen(["/usr/bin/python3", "-I", "-B", "-c", code],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            user=DATA_UID, group=DATA_UID, extra_groups=(), start_new_session=True,
            preexec_fn=lambda: _writer_parent_death(parent_pid), pass_fds=inherited,
            cwd=self._workdir(self.plan) if working else "/",
            env={"PATH": "/usr/bin:/bin", "HOME": "/home/al", "USER": "al",
                 "LOGNAME": "al", "LANG": "C.UTF-8"})
        try:
            out, err = child.communicate(p.canonical(dict(operation=operation, value=value)), timeout=90)
        except BaseException:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            raise
        need(child.returncode == 0 and len(out) <= 2_000_000, "FIXED_DATA_OWNER_OPERATION")
        return json.loads(out)

    def _configuration_contract(self, name, *, row=None):
        row = self._container(name) if row is None else row
        before = _consumer_process_identity(name, row)
        legacy = name == ticket.CONTAINER and before["source_revision"] in LEGACY_TICKET_SOURCES
        if legacy:
            # The candidate has already passed the existing protected-source
            # admission. Exact source and review proof precede the stdlib
            # observation of the installed bytes.
            _verify_legacy_ticket_source(install.git, before["source_revision"], self.candidate)
        program = _LEGACY_TICKET_SETTINGS_PROGRAM if legacy else _SETTINGS_PROGRAM
        raw = self._docker("exec", "--user", "1000:1000", "-e", REGISTRY_ENV + "=" + str(DESTINATION),
            before["container_id"], "python", "-B", "-c", program, name, timeout=20)
        need(len(raw) < 4096, "PURE_SETTINGS_PROBE_BOUND")
        contract = json.loads(raw)
        need(_configuration_contract_valid(name, dict(source_revision=before["source_revision"],
            configuration_contract=contract)), "EXACT_SETTINGS_CONTRACT")
        need(_consumer_process_identity(name, self._container(name)) == before,
             "CONSUMER_CHANGED_DURING_SETTINGS_PROOF")
        return contract

    def _owner(self):
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        return owner_lock.inspect()

    def inspect(self):
        from tools import owner_objective_maintenance_anchor as anchor
        from tools.owner_objective_journal_admission import inspect_before
        pins = self.boundary_pins()
        cfg, _, _ = anchor.context(p, pins)
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        consumers = {}
        for name in CONSUMERS:
            row = self._consumer_ready(name, self._container(name))
            env = ticket.environment(row)
            if name == ticket.CONTAINER:
                ticket.exact_baseline(row)
            _mounts_path(row, DESTINATION)
            for path in (ticket.WORK_DB, ticket.PROMOTION_DB):
                _mounts_path(row, path)
            if name != ticket.CONTAINER:
                _mounts_path(row, SOURCE)
            need(env.get(REGISTRY_ENV) in (None, str(SOURCE)), "ORIGINAL_REGISTRY_SETTING_CONFLICT")
            need(env.get("JASON_AUTONOMY_PROMOTION_DB") == str(ticket.PROMOTION_DB)
                 and env.get("JASON_AUTONOMY_WORKER_DB") == str(ticket.WORK_DB),
                 "EXISTING_SHARED_WORK_PROMOTION_SETTINGS")
            consumers[name] = dict(container_id=row["Id"], image_id=row["Image"],
                source_revision=_source_revision(row),
                before_config_sha256=ticket.config_fingerprint(row),
                after_config_sha256=ticket.config_fingerprint(row, env_delta={REGISTRY_ENV: str(DESTINATION)}),
                labels_sha256=_hash(row["Config"].get("Labels") or {}),
                original_registry_setting=env.get(REGISTRY_ENV),
                configuration_contract=self._configuration_contract(name, row=row))
        owner = self._owner()
        need(owner["container_id"] == consumers[ticket.CONTAINER]["container_id"], "EXACT_CURRENT_TICKET_OWNER")
        evidence = dict(source_registry=self._data("source-evidence"),
            destination_directory=_directory(DESTINATION.parent),
            destination_absent=all(not os.path.lexists(Path(str(DESTINATION) + suffix)) for suffix in FAMILY),
            consumers=consumers, canonical_files=self._canonical(), protected_peers=self._peers(),
            protected_files=self._protected(), **ticket.observe_release_boundary(self),
            owner_lock_inode=owner["lock_inode"], journal_admission=inspect_before(),
            boundary_sha256=_hash(pins), root_ledger_device=p.LEDGER.stat().st_dev)
        plan = build_plan(source_sha=self.candidate, reviewed_sha=self.reviewed,
            rollback_sha=cfg["source_sha"], owner_policy=install.read(p.OWNER_POLICY, 0, 0o444),
            native_config=install.read(p.CONFIG, 0, 0o600), evidence=evidence)
        self.plan = plan
        return plan

    @staticmethod
    def rollback_name(plan, name):
        need(name in CONSUMERS, "FIXED_ROLLBACK_TARGET")
        return name + "-rollback-registry-" + plan.digest[:16]

    def inspect_for_teams(self, plan, reference):
        a.reference_fields(reference)
        self._own_reference = reference
        need(self.inspect() == plan, "CURRENT_REVIEW_CHANGED")
        need(all(self._optional_container(self.rollback_name(plan, name)) is None for name in CONSUMERS),
             "ROLLBACK_SLOT_OCCUPIED")
        return plan

    def retain_intent(self, row):
        plan, reference = restore_intent(row)
        need(plan == self.plan and reference == self._own_reference, "EXACT_ORIGINAL_INTENT")
        self._record(plan, "intent", row)

    def _retained(self, plan, reference):
        pins = self.boundary_pins(execution=True)
        need(self._held and self.plan == plan, "EXACT_HELD_RELEASE_TRANSACTION")
        actual = a.document(install.read(self._path(plan, "intent"), 0, 0o400, maximum=2_000_000), 2_000_000)
        need(restore_intent(actual) == (plan, reference), "EXACT_RETAINED_CLAIM")
        need(type(self._decision) is SignedRegistryAlignmentDecision
             and self._decision.retained(plan)[0] == reference, "ORIGINAL_SIGNED_CLAIM_REVALIDATION")
        need(_hash(pins) == plan.evidence["boundary_sha256"], "INDEPENDENT_ADMISSION_CHANGED")
        need(ticket.verify_release_boundary(self, plan.evidence)
             and self._canonical() == plan.evidence["canonical_files"]
             and self._peers() == plan.evidence["protected_peers"]
             and self._protected() == plan.evidence["protected_files"], "PROTECTED_STATE_CHANGED")
        need(install.read(p.CONFIG, 0, 0o600) == plan.native_config
             and install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy,
             "NATIVE_OWNER_REGISTRATION_CHANGED")
        need(_directory(DESTINATION.parent) == plan.evidence["destination_directory"]
             and p.LEDGER.stat().st_dev == plan.evidence["root_ledger_device"], "CANONICAL_DIRECTORY_CHANGED")
        for name in CONSUMERS:
            self._current(plan, name)

    def _read_record(self, plan, suffix):
        path = self._path(plan, suffix)
        if not os.path.lexists(path):
            return None
        value = a.document(install.read(path, 0, 0o400, maximum=2_000_000), 2_000_000)
        need(value.get("scope_sha256") == plan.digest and value.get("teams_claim") == self._own_reference,
             "RETAINED_PHASE_BINDING")
        return value

    def _phase(self, plan, reference, suffix, **value):
        self._retained(plan, reference)
        self._record(plan, suffix, dict(scope_sha256=plan.digest, teams_claim=reference, **value))

    def _workdir(self, plan, *, create=False):
        path = p.LEDGER / (plan.digest + ".registry")
        install.root_dir(p.LEDGER)
        if not os.path.lexists(path):
            need(create and self._held, "RETAINED_WORKING_DIRECTORY_ABSENT")
            self._retained(plan, self._own_reference)
            path.mkdir(mode=0o700)
            os.chown(path, DATA_UID, DATA_UID)
            install.sync(path.parent)
        info = path.lstat()
        need(path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode)
             and info.st_uid == info.st_gid == DATA_UID and stat.S_IMODE(info.st_mode) == 0o700
             and info.st_dev == plan.evidence["root_ledger_device"], "PRIVATE_WORKING_DIRECTORY")
        return path

    def _snapshot_path(self, plan, kind):
        need(kind in ("before", "latest"), "FIXED_SNAPSHOT_KIND")
        return p.LEDGER / (plan.digest + ".registry-" + kind + ".sqlite3")

    def _retain_snapshot(self, plan, reference, kind, evidence):
        self._retained(plan, reference)
        path = self._workdir(plan) / (kind + ".sqlite3")
        need(_closed_snapshot(path) == evidence, "EXACT_CLOSED_WORKING_SNAPSHOT")
        with _data_input(path) as stream:
            raw = stream.read(MAX_DATABASE_BYTES + 1)
        need(len(raw) <= MAX_DATABASE_BYTES and sha256(raw).hexdigest() == evidence["image_sha256"],
             "EXACT_SNAPSHOT_IMAGE")
        target = self._snapshot_path(plan, kind)
        if os.path.lexists(target):
            need(install.read(target, 0, 0o400, maximum=MAX_DATABASE_BYTES) == raw, "IMMUTABLE_SNAPSHOT_CONFLICT")
        else:
            install.write_root(target, None, raw, 0o400)
        return dict(image_sha256=evidence["image_sha256"], logical=evidence["logical"])

    def _restore_working_snapshot(self, plan, reference, kind, saved):
        self._retained(plan, reference)
        raw = install.read(self._snapshot_path(plan, kind), 0, 0o400, maximum=MAX_DATABASE_BYTES)
        need(sha256(raw).hexdigest() == saved["image_sha256"], "RETAINED_SNAPSHOT_CHANGED")
        path = self._workdir(plan) / (kind + ".sqlite3")
        if not os.path.lexists(path):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                os.fchown(stream.fileno(), DATA_UID, DATA_UID)
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            install.sync(path.parent)
        value = _closed_snapshot(path)
        need(value["image_sha256"] == saved["image_sha256"] and value["logical"] == saved["logical"],
             "WORKING_SNAPSHOT_CHANGED")


    def _barrier_for(self, plan, reference):
        if self._barrier is None:
            from tools.owner_objective_journal_admission import RetainedJournalAdmission
            self._barrier = RetainedJournalAdmission(scope_sha256=plan.digest, reference=reference,
                before=plan.evidence["journal_admission"],
                require_original_claim=lambda: self._retained(plan, reference))
        return self._barrier

    def _original(self, plan, name, row):
        saved = plan.evidence["consumers"][name]
        need(row["Id"] == saved["container_id"] and row["Image"] == saved["image_id"]
             and ticket.config_fingerprint(row) == saved["before_config_sha256"]
             and _hash(row["Config"].get("Labels") or {}) == saved["labels_sha256"]
             and _source_revision(row) == saved["source_revision"], "EXACT_ORIGINAL_CONSUMER")
        return row

    def _candidate(self, plan, name, row):
        saved = plan.evidence["consumers"][name]
        retained = self._read_record(plan, "consumer-labels")
        need(retained is not None and set(retained["labels"]) == set(CONSUMERS), "RETAINED_ORIGINAL_LABELS")
        labels = retained["labels"][name]
        need(_hash(labels) == saved["labels_sha256"]
             and row["Id"] != saved["container_id"] and row["Image"] == saved["image_id"]
             and ticket.config_fingerprint(row) == saved["after_config_sha256"]
             and row["Config"].get("Labels") == _after_labels(labels, saved["source_revision"], plan.digest)
             and _source_revision(row) == saved["source_revision"], "EXACT_SAME_IMAGE_REPLACEMENT")
        return row

    def _current(self, plan, name):
        current = self._optional_container(name)
        old = self._optional_container(self.rollback_name(plan, name))
        if current is not None and current["Id"] == plan.evidence["consumers"][name]["container_id"]:
            need(old is None, "ORIGINAL_NAME_CONFLICT")
            return self._original(plan, name, current)
        need(old is not None, "RETAINED_ORIGINAL_MISSING")
        self._original(plan, name, old)
        need(not old["State"]["Running"], "RETAINED_ORIGINAL_MUST_STAY_STOPPED")
        if current is not None:
            return self._candidate(plan, name, current)
        return None

    def _all_stopped(self, plan):
        for name in CONSUMERS:
            current = self._current(plan, name)
            need(current is None or not current["State"]["Running"], "ALL_REGISTRY_WRITERS_PAUSED")

    @staticmethod
    def _stop_receipt_suffix(row):
        return "worker-stop-" + _hash(dict(container_id=row["Id"], started_at=row["State"]["StartedAt"]))[:32]

    def _predecessor_fence(self, plan, worker):
        saved = plan.evidence["consumers"][ticket.CONTAINER]
        if worker["Id"] == saved["container_id"]:
            return None
        self._candidate(plan, ticket.CONTAINER, worker)
        original = self._original(plan, ticket.CONTAINER,
            self._container(self.rollback_name(plan, ticket.CONTAINER)))
        old = self._read_record(plan, self._stop_receipt_suffix(original))
        intent = self._read_record(plan, "clone-intent-" + ticket.CONTAINER)
        need(old is not None and intent is not None and old["container_id"] == original["Id"]
             and old["started_at"] == original["State"]["StartedAt"]
             and intent["original_id"] == original["Id"] and intent["image_id"] == worker["Image"]
             and intent["configuration_sha256"] == saved["after_config_sha256"], "EXACT_REPLACEMENT_START_INTENT")
        return old["fence"]

    def _drain_and_stop(self, plan, reference, *, forward=False):
        self._retained(plan, reference)
        if forward:
            ticket.require_forward_release_boundary(self, plan)
        self._phase(plan, reference, "pause-intent", consumers=list(CONSUMERS))
        barrier = self._barrier_for(plan, reference)
        barrier.arm_and_drain()
        worker = self._current(plan, ticket.CONTAINER)
        if worker is not None:
            suffix = self._stop_receipt_suffix(worker)
            if worker["State"]["Running"]:
                # This original-image fence proves a full local scan attempted
                # only after admission was blocked and existing requests drained.
                predecessor = self._predecessor_fence(plan, worker)
                options = {"original_fence": predecessor} if predecessor is not None else {}
                fence = barrier.fence_ticket_core(container_id=worker["Id"],
                    owner_lock_inode=plan.evidence["owner_lock_inode"], **options)
                self._phase(plan, reference, suffix, container_id=worker["Id"],
                    started_at=worker["State"]["StartedAt"], fence=fence)
            else:
                receipt = self._read_record(plan, suffix)
                if receipt is None and worker["Id"] != plan.evidence["consumers"][ticket.CONTAINER]["container_id"]:
                    # A clone that never ran with admission open cannot have
                    # admitted a new provider operation. This narrow retained
                    # proof permits restoring its already-fenced predecessor;
                    # it never waives a worker that ran after any resume.
                    old_fence = self._predecessor_fence(plan, worker)
                    proof = barrier.continuously_blocked_since(old_fence)
                    self._phase(plan, reference, suffix, container_id=worker["Id"],
                        started_at=worker["State"]["StartedAt"], fence=proof)
                    receipt = self._read_record(plan, suffix)
                need(receipt is not None and receipt["container_id"] == worker["Id"]
                     and receipt["started_at"] == worker["State"]["StartedAt"],
                     "STOPPED_WORKER_REQUIRES_ORIGINAL_DRAIN_FENCE")
        # Stop the actual owner first; no second worker may begin between the
        # fence and its exact stop. The shared barrier remains owned throughout.
        for name in (ticket.CONTAINER, "jason-runtime", "jason-mcp-pilot"):
            self._retained(plan, reference)
            if forward:
                ticket.require_forward_release_boundary(self, plan)
            row = self._current(plan, name)
            if row is not None and row["State"]["Running"]:
                self._docker("stop", "--time", "30", row["Id"], timeout=90)
                need(not self._container(name)["State"]["Running"], "CONSUMER_NOT_STOPPED")
        self._all_stopped(plan)

    def _prepare_database(self, plan, reference):
        self._retained(plan, reference)
        ticket.require_forward_release_boundary(self, plan)
        self._all_stopped(plan)
        current = self._data("source-evidence")
        expected = plan.evidence["source_registry"]
        need(current["logical"] == expected["logical"]
             and all(current["family"][""][key] == expected["family"][""][key]
                     for key in ("device", "inode", "uid", "gid", "mode")),
             "PAUSED_SOURCE_CHANGED_SINCE_EXACT_REVIEW")
        self._phase(plan, reference, "source-paused", evidence=current)
        self._workdir(plan, create=True)
        snapshot = self._data("capture-before", current, working=True)
        self._retain_snapshot(plan, reference, "before", snapshot)
        self._phase(plan, reference, "database-prepared", source=current, snapshot=snapshot)
        self._retained(plan, reference)
        self._all_stopped(plan)
        ticket.require_forward_release_boundary(self, plan)
        published = self._data("publish", snapshot, working=True)
        need(published["logical"] == current["logical"], "PUBLICATION_LOST_DATA")
        self._phase(plan, reference, "database-published", evidence=published)

    def _owned_destination(self, plan):
        prepared = self._read_record(plan, "database-prepared")
        need(prepared is not None, "PREPARED_DATABASE_REQUIRED")
        current = self._data("destination-evidence")
        expected = prepared["snapshot"]["family"][""]
        need(all(current["family"][""][key] == expected[key]
                 for key in ("device", "inode", "uid", "gid", "mode")), "CREATED_DESTINATION_CHANGED")
        return current

    def _clone_one(self, plan, reference, name):
        self._retained(plan, reference)
        ticket.require_forward_release_boundary(self, plan)
        row = self._current(plan, name)
        need(row is not None and not row["State"]["Running"], "EXACT_PAUSED_SOURCE_FOR_CLONE")
        self._original(plan, name, row)
        from tools import deploy_live_container as clone
        import io
        from contextlib import redirect_stdout
        saved = plan.evidence["consumers"][name]
        self._phase(plan, reference, "clone-intent-" + name, original_id=saved["container_id"],
                    image_id=saved["image_id"], configuration_sha256=saved["after_config_sha256"])

        def before_stop():
            self._retained(plan, reference)
            ticket.require_forward_release_boundary(self, plan)
            self._original(plan, name, self._container(name))
            need(not self._container(name)["State"]["Running"], "PRESERVE_PAUSED_SOURCE")

        def after_start():
            self._retained(plan, reference)
            ticket.require_forward_release_boundary(self, plan)
            self._candidate(plan, name, self._container(name))
            original = self._original(plan, name, self._container(self.rollback_name(plan, name)))
            need(not original["State"]["Running"], "ORIGINAL_RESTARTED_DURING_GROUP_CUTOVER")

        lifecycle = clone.DeploymentLifecycle(before_original_stop=before_stop,
            after_candidate_start=after_start, before_rollback_stop=lambda: self._retained(plan, reference),
            after_original_restore=lambda: self._retained(plan, reference),
            caller_owns_rollback=True, caller_owns_readiness=True)
        args = ["--live", name, "--image", saved["image_id"], "--rollback", self.rollback_name(plan, name),
            "--source-revision", saved["source_revision"], "--health-url", "docker-health://configured",
            "--health-runtime", "docker", "--preserve-exact-process",
            "--release-scope-sha256", plan.digest, "--set-env", REGISTRY_ENV + "=" + str(DESTINATION)]
        output = io.StringIO()
        with redirect_stdout(output):
            status = clone.main(args, lifecycle=lifecycle)
        need(status == 0 and "DEPLOYMENT=STARTED_AWAITING_CALLER_READBACK" in output.getvalue(),
             "EXISTING_GROUP_DEPLOYER_NOT_STARTED")
        after_start()

    def align(self, plan, reference):
        self._retained(plan, reference)
        ticket.require_forward_release_boundary(self, plan)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        self._phase(plan, reference, "consumer-labels",
            labels={name: self._original(plan, name, self._container(name))["Config"].get("Labels") or {}
                    for name in CONSUMERS})
        self._drain_and_stop(plan, reference, forward=True)
        self._prepare_database(plan, reference)
        for name in CONSUMERS:
            self._clone_one(plan, reference, name)
        self._retained(plan, reference)
        for name in CONSUMERS:
            self._candidate(plan, name, self._container(name))
        ticket.require_forward_release_boundary(self, plan)
        self._barrier_for(plan, reference).resume()

    def _process_proof(self, name, row, path, *, original=False):
        # These are the actual existing application/lock-owner processes, never
        # a second composition or a child claiming that it loaded application state.
        owner = self._owner() if name == ticket.CONTAINER else None
        pid = owner["lock_owner_pid"] if owner is not None else row["State"]["Pid"]
        need(type(pid) is int and pid > 1, "ACTUAL_CONSUMER_PROCESS")
        if owner is not None:
            need(owner["container_id"] == row["Id"]
                 and owner["lock_inode"] == self.plan.evidence["owner_lock_inode"], "ACTUAL_EXCLUSIVE_OWNER")
        proc = Path("/proc") / str(pid)
        before = (proc / "stat").read_text()
        tail = before[before.rfind(")") + 2:].split()
        start_ticks = int(tail[19])
        selected = []
        for item in (proc / "environ").read_bytes().split(b"\0"):
            key, sep, value = item.partition(b"=")
            if key == REGISTRY_ENV.encode():
                need(sep == b"=", "PROCESS_REGISTRY_SETTING")
                selected.append(value.decode())
        need(len(selected) <= 1, "DUPLICATE_PROCESS_REGISTRY_SETTING")
        expected = self.plan.evidence["consumers"][name]["original_registry_setting"] if original else str(DESTINATION)
        need(selected == ([] if expected is None else [expected]), "ACTUAL_PROCESS_REGISTRY_SETTING")
        identity = None
        # The old Ticket Core image intentionally had no OpenClaw registry mount.
        # Rollback restores that exact prior limitation; it is not new readiness.
        if not (original and name == ticket.CONTAINER):
            actual = (proc / "root" / str(path).lstrip("/")).stat()
            canonical = _file(path)
            need((actual.st_dev, actual.st_ino, actual.st_uid, actual.st_gid) ==
                 (canonical.st_dev, canonical.st_ino, canonical.st_uid, canonical.st_gid),
                 "ACTUAL_PROCESS_CANONICAL_REGISTRY_INODE")
            identity = _identity(canonical)
        contract = self._configuration_contract(name, row=row)
        need(contract == self.plan.evidence["consumers"][name]["configuration_contract"],
             "RETAINED_SETTINGS_CONTRACT_CHANGED")
        after = (proc / "stat").read_text()
        need(after[after.rfind(")") + 2:].split()[19] == str(start_ticks), "CONSUMER_PROCESS_RESTARTED")
        if owner is not None:
            need(self._owner() == owner, "EXCLUSIVE_OWNER_CHANGED_DURING_PROOF")
        need(self._container(name)["Id"] == row["Id"]
             and self._container(name)["State"]["Pid"] == row["State"]["Pid"], "CONSUMER_CHANGED_DURING_PROOF")
        return dict(container_id=row["Id"], image_id=row["Image"], process_id=pid, start_ticks=start_ticks,
            boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            registry_setting=expected, registry_file=identity, exclusive_owner=owner,
            configuration_contract=contract, establishes_registry_consumption=False,
            proves_configuration_and_storage_only=True)

    def _consumer_ready(self, name, row):
        need(name in CONSUMERS, "FIXED_HEALTH_TARGET")
        if name == "jason-mcp-pilot":
            return a.mcp_readiness(row, docker=self._docker,
                                  read_container=lambda: self._container("jason-mcp-pilot"))
        need(row["State"]["Running"] is True
             and row["State"].get("Health", {}).get("Status") == "healthy", "EXISTING_CONSUMER_HEALTH")
        return row

    def _healthy(self, name):
        from tools import deploy_live_container as clone
        need(name in CONSUMERS, "FIXED_HEALTH_TARGET")
        if name == "jason-mcp-pilot":
            row = self._container(name)
            a.mcp_process_identity(row)
            clone._health(row["Id"], "http://127.0.0.1:" + str(a._HEALTH_PORTS[name]) + "/healthz",
                          60, 2.0, "python")
            return self._consumer_ready(name, row)
        clone._health(name, "docker-health://configured", 60, 2.0, "docker")
        return self._consumer_ready(name, self._container(name))

    def verify_aligned(self, plan, reference):
        self._retained(plan, reference)
        self._barrier_for(plan, reference).assert_restored()
        need(self._read_record(plan, "restore-intent") is None
             and self._read_record(plan, "data-restored") is None, "ROLLBACK_ALREADY_STARTED")
        prepared = self._read_record(plan, "database-prepared")
        need(prepared is not None, "RETAINED_COMPLETE_INITIAL_IMAGE")
        raw = install.read(self._snapshot_path(plan, "before"), 0, 0o400, maximum=MAX_DATABASE_BYTES)
        need(sha256(raw).hexdigest() == prepared["snapshot"]["image_sha256"], "IMMUTABLE_BEFORE_IMAGE_CHANGED")
        need(self._data("source-evidence") == prepared["source"], "INACTIVE_ORIGINAL_REGISTRY_DRIFT")
        current = self._owned_destination(plan)
        proofs = {}
        for name in CONSUMERS:
            row = self._candidate(plan, name, self._healthy(name))
            old = self._original(plan, name, self._container(self.rollback_name(plan, name)))
            need(not old["State"]["Running"], "ORIGINAL_WRITER_RESTARTED")
            proofs[name] = self._process_proof(name, row, DESTINATION)
        self._retained(plan, reference)
        self._barrier_for(plan, reference).assert_restored()
        self._verified = dict(consumers=proofs, registry=current,
            original_snapshot_sha256=prepared["snapshot"]["image_sha256"],
            establishes_worker_policy_readiness=False)


    def _latest_snapshot(self, plan, reference, current):
        retained = self._read_record(plan, "latest-snapshot")
        if retained is not None:
            need(retained["destination"] == current, "LATEST_CANONICAL_DATA_CHANGED_WHILE_PAUSED")
            self._restore_working_snapshot(plan, reference, "latest", retained["snapshot"])
            return retained
        root_image = self._snapshot_path(plan, "latest")
        working = self._workdir(plan) / "latest.sqlite3"
        if os.path.lexists(root_image):
            raw = install.read(root_image, 0, 0o400, maximum=MAX_DATABASE_BYTES)
            db = _readonly(root_image)
            try:
                logical = logical_contents(db)
            finally:
                db.close()
            need(logical == current["logical"], "RETAINED_LATEST_IMAGE_LOST_CANONICAL_WRITES")
            saved = dict(image_sha256=sha256(raw).hexdigest(), logical=logical)
            # An interrupted private staging copy is disposable only because the
            # complete exact Root image and current canonical data both exist.
            if os.path.lexists(working):
                try:
                    equal = _closed_snapshot(working)["image_sha256"] == saved["image_sha256"]
                except (PermissionError, OSError, sqlite3.Error):
                    equal = False
                if not equal:
                    self._discard_latest_working(plan, reference)
            self._restore_working_snapshot(plan, reference, "latest", saved)
            snapshot = _closed_snapshot(working)
        else:
            snapshot = None
            if os.path.lexists(working):
                try:
                    snapshot = _closed_snapshot(working)
                    need(snapshot["logical"] == current["logical"], "INCOMPLETE_LATEST_COPY")
                except (PermissionError, OSError, sqlite3.Error):
                    self._discard_latest_working(plan, reference)
                    snapshot = None
            if snapshot is None:
                snapshot = self._data("capture-latest", current, working=True)
            saved = self._retain_snapshot(plan, reference, "latest", snapshot)
        self._phase(plan, reference, "latest-snapshot", destination=current, snapshot=saved)
        return self._read_record(plan, "latest-snapshot")

    def _discard_latest_working(self, plan, reference):
        self._retained(plan, reference)
        self._all_stopped(plan)
        # Only the private, unpublished working copy may be discarded. Neither
        # canonical database nor any Root immutable snapshot is removed here.
        need(self._read_record(plan, "restore-intent") is None, "DO_NOT_DISCARD_RETAINED_RESTORE_INPUT")
        self._data("discard-latest", None, working=True)

    def _rollback_data(self, plan, reference):
        restored = self._read_record(plan, "data-restored")
        if restored is not None:
            need(restored["kind"] in ("unmoved", "latest-restored"), "EXACT_RESTORE_STATUS")
            self._cleanup_destination(plan, reference)
            return
        prepared = self._read_record(plan, "database-prepared")
        restore = self._read_record(plan, "restore-intent")
        present = os.path.lexists(DESTINATION)
        if not present and restore is None:
            need(all(not os.path.lexists(Path(str(DESTINATION) + suffix)) for suffix in FAMILY),
                 "FOREIGN_OR_INCOMPLETE_DESTINATION")
            if prepared is not None:
                before = self._workdir(plan) / "before.sqlite3"
                need(os.path.lexists(before) and _closed_snapshot(before) == prepared["snapshot"],
                     "PUBLISHED_DATABASE_DISAPPEARED")
            current = self._data("source-evidence")
            expected = plan.evidence["source_registry"]["family"][""]
            need(all(current["family"][""][key] == expected[key]
                     for key in ("device", "inode", "uid", "gid", "mode")), "ORIGINAL_SOURCE_FILE_CHANGED")
            self._phase(plan, reference, "data-restored", kind="unmoved", source=current, snapshot=None)
            return
        need(prepared is not None, "UNOWNED_DESTINATION_CANNOT_BE_ROLLED_BACK")
        if restore is None:
            need(self._data("source-evidence") == prepared["source"], "INACTIVE_SOURCE_DRIFT_BLOCKS_ROLLBACK")
            current = self._owned_destination(plan)
            latest = self._latest_snapshot(plan, reference, current)
            self._phase(plan, reference, "restore-intent",
                expected_source=prepared["source"], destination=current, snapshot=latest["snapshot"])
            restore = self._read_record(plan, "restore-intent")
        else:
            need(restore["expected_source"] == prepared["source"], "ORIGINAL_RESTORE_TARGET_CHANGED")
            need(self._owned_destination(plan) == restore["destination"], "CANONICAL_DATA_CHANGED_AFTER_RESTORE_INTENT")
            self._restore_working_snapshot(plan, reference, "latest", restore["snapshot"])
        self._retained(plan, reference)
        self._all_stopped(plan)
        current = self._data("restore", dict(expected_target=restore["expected_source"],
            logical=restore["snapshot"]["logical"], image_sha256=restore["snapshot"]["image_sha256"]), working=True)
        need(current["logical"] == restore["snapshot"]["logical"], "RESTORE_DID_NOT_PRESERVE_LATEST_WRITES")
        self._phase(plan, reference, "data-restored", kind="latest-restored", source=current,
                    snapshot=restore["snapshot"])
        self._cleanup_destination(plan, reference)

    def _cleanup_destination(self, plan, reference):
        restored = self._read_record(plan, "data-restored")
        need(restored is not None, "DATA_RESTORATION_MUST_PRECEDE_CLEANUP")
        if restored["kind"] == "unmoved":
            need(all(not os.path.lexists(Path(str(DESTINATION) + suffix)) for suffix in FAMILY),
                 "UNMOVED_DESTINATION_MUST_REMAIN_ABSENT")
            return
        restore = self._read_record(plan, "restore-intent")
        need(restore is not None and restored["snapshot"] == restore["snapshot"], "EXACT_LATEST_RESTORE_RECEIPT")
        raw = install.read(self._snapshot_path(plan, "latest"), 0, 0o400, maximum=MAX_DATABASE_BYTES)
        need(sha256(raw).hexdigest() == restored["snapshot"]["image_sha256"], "LATEST_DATA_BACKUP_REQUIRED")
        cleanup = self._read_record(plan, "destination-cleanup")
        if cleanup is None:
            self._all_stopped(plan)
            current = self._data("source-evidence")
            need(current["logical"] == restore["snapshot"]["logical"]
                 and all(current["family"][""][key] == restore["expected_source"]["family"][""][key]
                     for key in ("device", "inode", "uid", "gid", "mode")),
                 "LATEST_DATA_NOT_RESTORED_BEFORE_CLEANUP")
            self._phase(plan, reference, "cleanup-intent", family=restore["destination"]["family"])
            result = self._data("remove-destination", restore["destination"]["family"], working=True)
            need(result == {"destination_absent": True}, "OWNED_DESTINATION_CLEANUP")
            self._phase(plan, reference, "destination-cleanup", destination_absent=True)
        need(all(not os.path.lexists(Path(str(DESTINATION) + suffix)) for suffix in FAMILY),
             "DESTINATION_REAPPEARED")

    def _restore_containers(self, plan, reference):
        self._retained(plan, reference)
        self._all_stopped(plan)
        for name in CONSUMERS:
            self._retained(plan, reference)
            current = self._current(plan, name)
            if current is not None and current["Id"] == plan.evidence["consumers"][name]["container_id"]:
                continue
            original = self._original(plan, name, self._container(self.rollback_name(plan, name)))
            need(not original["State"]["Running"], "ORIGINAL_NOT_PAUSED")
            if current is not None:
                self._candidate(plan, name, current)
                need(not current["State"]["Running"], "REPLACEMENT_NOT_PAUSED")
                self._docker("rm", current["Id"], timeout=30)
            self._docker("rename", self.rollback_name(plan, name), name, timeout=30)
            self._original(plan, name, self._container(name))
        for name in CONSUMERS:
            self._retained(plan, reference)
            row = self._original(plan, name, self._container(name))
            if not row["State"]["Running"]:
                self._docker("start", row["Id"], timeout=90)

    def rollback(self, plan, reference):
        self._retained(plan, reference)
        # A durable verified forward result belongs to historical completion;
        # failure delivering that result never authorizes a new reversal.
        need(self.terminal_result(plan, reference) != "json_registry_alignment_verified",
             "VERIFIED_CUTOVER_MUST_NOT_BE_REVERSED")
        if self._read_record(plan, "data-restored") is not None:
            # A previous restore may already have resumed original writers.
            # Re-copying its snapshot would erase their later legitimate writes.
            originals = [self._current(plan, name) for name in CONSUMERS]
            if all(row is not None and row["Id"] == plan.evidence["consumers"][name]["container_id"]
                   for name, row in zip(CONSUMERS, originals)):
                self._cleanup_destination(plan, reference)
                for name, row in zip(CONSUMERS, originals):
                    if not row["State"]["Running"]:
                        self._retained(plan, reference)
                        self._docker("start", row["Id"], timeout=90)
                self._barrier_for(plan, reference).resume()
                return
        self._drain_and_stop(plan, reference)
        self._rollback_data(plan, reference)
        self._restore_containers(plan, reference)
        self._retained(plan, reference)
        self._barrier_for(plan, reference).resume()

    def verify_original(self, plan, reference):
        self._retained(plan, reference)
        self._barrier_for(plan, reference).assert_restored()
        restored = self._read_record(plan, "data-restored")
        need(restored is not None, "RETAINED_DATA_RESTORATION")
        need(all(not os.path.lexists(Path(str(DESTINATION) + suffix)) for suffix in FAMILY),
             "EXACT_INITIAL_DESTINATION_ABSENCE")
        current = self._data("source-evidence")
        expected = plan.evidence["source_registry"]["family"][""]
        need(all(current["family"][""][key] == expected[key] for key in ("device", "inode", "uid", "gid", "mode")),
             "SAME_ORIGINAL_REGISTRY_FILE")
        if restored["kind"] == "latest-restored":
            raw = install.read(self._snapshot_path(plan, "latest"), 0, 0o400, maximum=MAX_DATABASE_BYTES)
            need(sha256(raw).hexdigest() == restored["snapshot"]["image_sha256"]
                 and self._read_record(plan, "destination-cleanup") is not None, "LATEST_RESTORE_AUDIT_PROOF")
        else:
            need(restored["kind"] == "unmoved", "EXACT_RESTORE_KIND")
        proofs = {}
        for name in CONSUMERS:
            row = self._original(plan, name, self._healthy(name))
            need(self._optional_container(self.rollback_name(plan, name)) is None, "ROLLBACK_SLOT_NOT_RESTORED")
            proofs[name] = self._process_proof(name, row, SOURCE, original=True)
        self._verified = dict(consumers=proofs, registry=current, restoration=restored,
                              establishes_worker_policy_readiness=False)

    def terminal_result(self, plan, reference):
        result = self._read_record(plan, "result")
        if result is None:
            return None
        need(set(result) == {"scope_sha256", "teams_claim", "status", "readback"}
             and result["teams_claim"] == reference, "EXACT_TERMINAL_RECEIPT")
        status = result["status"]
        need(status in ("json_registry_alignment_verified", "json_registry_alignment_rollback_verified"),
             "EXACT_TERMINAL_STATUS")
        proof = result["readback"]
        need(isinstance(proof, dict) and set(proof["consumers"]) == set(CONSUMERS)
             and proof["establishes_worker_policy_readiness"] is False, "ACTUAL_STORAGE_ONLY_READBACK")
        _database_shape(proof["registry"])
        for name, value in proof["consumers"].items():
            saved = plan.evidence["consumers"][name]
            need(value["image_id"] == saved["image_id"] and value["proves_configuration_and_storage_only"] is True,
                 "UNCHANGED_IMAGE_RECEIPT")
            if saved["configuration_contract"].get("consumer_mode") == LEGACY_TICKET_MODE:
                need(value.get("configuration_contract") == saved["configuration_contract"]
                     and value.get("establishes_registry_consumption") is False,
                     "RETAINED_LEGACY_NONCONSUMER_RECEIPT")
            if status == "json_registry_alignment_verified":
                need(_hex(value["container_id"]) and value["container_id"] != saved["container_id"]
                     and value["registry_setting"] == str(DESTINATION)
                     and value["registry_file"] == {key: proof["registry"]["family"][""][key]
                         for key in ("device", "inode", "uid", "gid", "mode")}, "ALIGNED_PROCESS_RECEIPT")
            else:
                need(value["container_id"] == saved["container_id"]
                     and value["registry_setting"] == saved["original_registry_setting"], "ORIGINAL_PROCESS_RECEIPT")
        return status

    def record_result(self, plan, reference, status):
        self._retained(plan, reference)
        prior = self.terminal_result(plan, reference)
        if prior is not None:
            need(prior == status, "TERMINAL_RESULT_CONFLICT")
            return
        need(status in ("json_registry_alignment_verified", "json_registry_alignment_rollback_verified")
             and getattr(self, "_verified", None) is not None, "VERIFIED_NATIVE_READBACK_REQUIRED")
        self._phase(plan, reference, "result", status=status, readback=self._verified)
        need(self.terminal_result(plan, reference) == status, "DURABLE_RESULT_VERIFICATION")

    def native_readback(self, plan, reference):
        need(self.terminal_result(plan, reference) == "json_registry_alignment_verified", "DURABLE_NATIVE_SUCCESS")
        return a.native_receipt(plan, reference)


def review_alignment(candidate, reviewed, rollback):
    host = RegistryAlignmentHost(candidate, reviewed)
    plan = host.inspect()
    need(plan.rollback_sha == rollback, "EXACT_CURRENT_NATIVE_SOURCE")
    value = profile(plan)
    return dict(scope=plan.scope(), profile=value.material(), profile_sha256=value.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    need(isinstance(scope, dict) and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA, "EXACT_ALIGNMENT_SCOPE")
    digest = _hash(scope)
    if os.path.lexists(p.LEDGER / (digest + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = RegistryAlignmentHost(scope["source_sha"], scope["reviewed_sha"])
    current = host.inspect()
    return current.scope() == scope and all(host._optional_container(host.rollback_name(current, name)) is None
                                           for name in CONSUMERS)


def _historical_context(plan, pins):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg = a.document(plan.native_config)
    need(install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy, "ORIGINAL_OWNER_POLICY_CHANGED")
    worker.TRUSTED = Path(__file__).parents[1]
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    verify_installed_policy()
    ports = dict(authenticator=authenticator, allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"], registered_profiles=(profile(plan),),
        allowed_components=frozenset({COMPONENT}),
        current_owner_identity=lambda tenant, oid: worker.active_owner(cfg, tenant, oid,
            capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))
    return RootObjectiveStore(), ports


def dispatch_alignment_handoff(pins, body, *, host_factory=None, context_factory=None):
    """Same retained offer, signed Owner claim, service handoff and terminal ledger."""
    admission(pins)
    need(set(body) == {"scope_sha256", "reference"} and _hex(body["scope_sha256"]), "HANDOFF_SCHEMA")
    a.reference_fields(body["reference"])
    host_factory = RegistryAlignmentHost if host_factory is None else host_factory
    context_factory = _historical_context if context_factory is None else context_factory
    intent_path = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    row = None
    if os.path.lexists(intent_path):
        row = a.document(install.read(intent_path, 0, 0o400, maximum=2_000_000), 2_000_000)
        plan, reference = restore_intent(row)
        need(reference == body["reference"] and plan.digest == body["scope_sha256"], "EXACT_RETAINED_HANDOFF")
        host = host_factory(plan.source_sha, plan.reviewed_sha)
        host.plan = plan
        host._own_reference = reference
        store, ports = context_factory(plan, pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None and offer["scope"].get("action") == ACTION
             and _hash(offer["scope"]) == body["scope_sha256"], "EXACT_REVIEWED_PRODUCTION_OFFER")
        host = host_factory(offer["scope"]["source_sha"], offer["scope"]["reviewed_sha"])
        host._own_reference = body["reference"]
        plan = host.inspect()
        need(plan.scope() == offer["scope"] and profile(plan).material() == offer["profile"]
             and profile(plan).sha256 == offer["profile_sha256"], "CURRENT_REVIEW_CHANGED")
        store, ports = context_factory(plan, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"] == plan.scope()
         and offer["profile_sha256"] == profile(plan).sha256, "ORIGINAL_REVIEW_RETAINED")
    envelope = store._read(store._plan(body["reference"]["approval_id"]) / "verified-decision.json")["signed_envelope"]
    decision = SignedRegistryAlignmentDecision(store=store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    reference, outcome = decision.retained(plan)
    need(reference == body["reference"], "ORIGINAL_SIGNED_OWNER_CLAIM")
    if outcome is None:
        if row is None:
            with host.lock():
                outcome = store.complete_expired_unattempted(approval_id=reference["approval_id"],
                    step_index=0, at=datetime.now(timezone.utc),
                    native_proof=lambda claim: exact_before_scope(plan.scope(), handoff_absent=False))
            if outcome is None:
                try:
                    outcome = transact(plan, host=host, decision=decision)
                except BaseException:
                    if host.terminal_result(plan, reference) != "json_registry_alignment_rollback_verified":
                        raise
                    outcome = {"status": "json_registry_alignment_rollback_verified", "scope_sha256": plan.digest}
        else:
            outcome = recover(row, host=host, decision=decision)
        if outcome["status"] == "json_registry_alignment_rollback_verified":
            with host.lock():
                host.verify_original(plan, reference)
                raw = install.read(host._path(plan, "result"), 0, 0o400)
                need(host.terminal_result(plan, reference) == "json_registry_alignment_rollback_verified", "EXACT_ROLLBACK_RECEIPT")
                outcome = store.complete_verified_rollback(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc), native_proof=lambda claim:
                    sha256(raw).hexdigest() if claim["claim_id"] == reference["claim_id"] else None)
    need(outcome["status"] in ("verified", "verified_not_started", "verified_rolled_back"), "CANONICAL_TERMINAL_RECEIPT")
    host.boundary_pins(execution=True)
    need(a.document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body, "HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
