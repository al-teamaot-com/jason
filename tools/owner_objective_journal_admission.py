"""Retained, exact-scope pause/drain/restore of the existing governed journal.

This is a host port, not an approval ingress. Every operation requires its
domain's original signed claim, independent boundary and shared release lock.
Only the existing segmented journal and fixed writer UID are supported. A
foreign/already-active maintenance barrier is never borrowed or removed.
"""
from __future__ import annotations

import ast
import ctypes
from hashlib import sha256
from datetime import datetime, timezone, timedelta
import fcntl
import importlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import types

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as a
from tools import audit_journal_container_release as consumers

JOURNAL = Path("/var/lib/jason/governed-ticket-shared/orchestration-events.sqlite3")
PROFILE = Path("/run/jason/audit-journal/profile.json")
CONTROL = Path("/var/lib/jason-audit-journal/control")
PRIVATE = Path("/var/lib/jason-audit-journal/private")
POLICY = Path("/etc/jason-owner-release/audit-journal-v1.json")
ROOT = Path(__file__).resolve().parents[1]
BARRIERS = ("audit_journal_maintenance_admission", "audit_journal_maintenance_invoking")
DRAIN_SECONDS = 300
RETAINED_QUIET_SECONDS = 1800  # older than a bounded provider operation; evidence remains unknown
SOURCE_FILES = (
    "tools/owner_objective_journal_admission.py",
    "implementation/orchestrator/journal_sql.py",
    "implementation/orchestrator/segmented_journal.py",
    "implementation/orchestrator/journal_outcomes.py",
    "implementation/orchestrator/event_store.py",
    "tools/pmv4_e_ticket_owner_readback.py",
    "tools/audit_journal_container_release.py",
)


def need(value, code):
    if not value:
        raise PermissionError("OWNER_JOURNAL_" + code)


def _hash(value):
    return sha256(p.canonical(value)).hexdigest()


def _stamp(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        need(result.tzinfo is not None, "AWARE_LOCAL_FENCE_TIMESTAMP")
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise PermissionError("OWNER_JOURNAL_LOCAL_FENCE_TIMESTAMP") from exc


def _journal():
    # Load only the independently pinned sibling closure, including when the
    # installed closure intentionally has no empty __init__.py files.
    name = "_jason_owner_retained_journal"
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / "implementation/orchestrator")]
        sys.modules[name] = package
    return importlib.import_module(name + ".journal_sql")


# Exact reviewed synchronous failure-loop contracts. The first was read from
# deployed image a949be28 and matched protected source 13917410 byte-for-byte;
# the second is the reviewed policy-consumer successor. The third adds only
# the existing synchronous local source-admission callback to that dispatcher
# (c984d42f); initial-read failure and local completion ordering are unchanged.
# Unknown semantics deny.
LOOP_CONTRACTS = frozenset({
    "f3f7f29617f23df951dcab6fe353c9dd807f1b8d87377b65f97c6708a10a5a19",
    "21ceaddae1bd8a648c071b76453e77e4d321c6aa6f27fcfe7cf9e3482128e6a5",
    "0f736b062a10c72ceda687f799985062ceb1ecaac7b48ab088822f54a13d597a",
})
# Adopted and source-successor journal bundles have identical reservation/terminal
# semantics; their only difference is sealed archive cursor/connection lifetime.
JOURNAL_MODULE_BUNDLES = frozenset(['e5f6768d657b85e7f6e30e0b438f29eed3283eef738e44dc2e8fa636769fae1c', '60aa182dc461b0f862d343aece0633a0a0995cd459fe14405359ee810bdda73b'])
LOOP_FUNCTIONS = {
    "autonomy_worker_runtime.py": ("OperationalAutonomyMaintenance.tick", "SQLiteOperationalWorkStore.mark_scan_failed"),
    "maintenance_process.py": ("run_autonomy_maintenance_process",),
    "autonomy_targeted_wake_runtime.py": ("CompositeAutonomyMaintenance.tick",),
}
_LOOP_CODE = """
from pathlib import Path
import ast,hashlib,json
base=Path('/app/implementation/runtime_service/src/jason_runtime')
wanted={
'autonomy_worker_runtime.py':('OperationalAutonomyMaintenance.tick','SQLiteOperationalWorkStore.mark_scan_failed'),
'maintenance_process.py':('run_autonomy_maintenance_process',),
'autonomy_targeted_wake_runtime.py':('CompositeAutonomyMaintenance.tick',)}
result={}
for file,keys in wanted.items():
    raw=(base/file).read_bytes()
    if len(raw)>2000000:raise ValueError('loop source bound')
    tree=ast.parse(raw);found={}
    for node in tree.body:
        pairs=[(node.name,node)] if isinstance(node,ast.FunctionDef) else ([(node.name+'.'+child.name,child) for child in node.body if isinstance(child,ast.FunctionDef)] if isinstance(node,ast.ClassDef) else [])
        for key,child in pairs:
            if key in keys:
                if key in found:raise ValueError('duplicate loop source')
                found[key]=ast.get_source_segment(raw.decode(),child)
    if set(found)!=set(keys):raise ValueError('missing loop source')
    result[file]={'sha256':hashlib.sha256(raw).hexdigest(),'functions':found}
print(json.dumps(result,sort_keys=True,separators=(',',':')))
"""


def validate_ticket_loop(source):
    need(isinstance(source, dict) and set(source) == set(LOOP_FUNCTIONS), "EXACT_LOOP_FILES")
    nodes = {}
    for file, wanted in LOOP_FUNCTIONS.items():
        row = source[file]
        need(isinstance(row, dict) and set(row) == {"sha256", "functions"}
             and isinstance(row["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
             and isinstance(row["functions"], dict) and set(row["functions"]) == set(wanted),
             "EXACT_LOOP_SOURCE")
        for name, text in row["functions"].items():
            need(isinstance(text, str) and len(text) <= 150000, "BOUNDED_LOOP_FUNCTION")
            parsed = ast.parse(text).body
            need(len(parsed) == 1 and type(parsed[0]) is ast.FunctionDef, "SYNCHRONOUS_LOOP_FUNCTION")
            nodes[file + ":" + name] = ast.dump(parsed[0], include_attributes=False)
    digest = _hash(nodes)
    need(digest in LOOP_CONTRACTS, "UNREVIEWED_TICKET_LOOP_SEMANTICS")
    return dict(contract_sha256=digest, files_sha256={name: row["sha256"] for name,row in source.items()})


def inspect_ticket_core_loop(container_id):
    need(isinstance(container_id, str) and re.fullmatch(r"[0-9a-f]{64}", container_id), "EXACT_LOOP_CONTAINER")
    # Fixed read-only source probe, no Runtime application import or provider call.
    raw = install.run("/usr/bin/docker", "exec", "--user", "1000:1000", container_id,
                      "python", "-B", "-c", _LOOP_CODE, timeout=30)
    need(len(raw) <= 500000, "LOOP_READBACK_BOUND")
    return validate_ticket_loop(json.loads(raw))


def validate_before(before):
    need(isinstance(before, dict) and set(before) == {
        "schema_version", "profile_sha256", "catalog_sha256", "pin", "barriers", "producer_before"},
        "EXACT_BEFORE")
    need(before["schema_version"] == "1.0" and
         all(isinstance(before[key], str) and re.fullmatch(r"[0-9a-f]{64}", before[key])
             for key in ("profile_sha256", "catalog_sha256")), "CONTROL_DIGESTS")
    pin = before["pin"]
    need(isinstance(pin, dict) and set(pin) == {"file", "epoch", "schema_sha256"}
         and isinstance(pin["epoch"], str) and 0 < len(pin["epoch"]) <= 256
         and isinstance(pin["schema_sha256"], str)
         and re.fullmatch(r"[0-9a-f]{64}", pin["schema_sha256"]), "EXACT_JOURNAL_PIN")
    file = pin["file"]
    need(isinstance(file, dict) and set(file) == {"device", "inode", "uid", "gid", "mode"}
         and type(file["device"]) is int and file["device"] >= 0
         and type(file["inode"]) is int and file["inode"] > 0
         and file["uid"] == file["gid"] == 1000 and file["mode"] == 0o600,
         "CANONICAL_WRITER_CUSTODY")
    need(before["barriers"] == {name: None for name in BARRIERS},
         "EXISTING_MAINTENANCE_MUST_FINISH_FIRST")
    validate_producers(before["producer_before"], before, require_running=True)
    return before


def scope_effect(before):
    validate_before(before)
    return dict(kind="temporary-global-governed-admission-pause",
                journal=str(JOURNAL), exact_before=before,
                admitted_work="reconcile-durable-outcomes-and-retain-unchanged-original-30m-quiet-unknowns",
                deadline_seconds=DRAIN_SECONDS,
                local_projection_fence="new-failed-scan-after-owned-pause-same-exclusive-child",
                local_projection_deadline_seconds=DRAIN_SECONDS,
                cutover="pause-drain-replace-restore-admission-verify-actual-consumers",
                rollback="pause-drain-restore-originals-restore-exact-prior-admission",
                provider_replay=False, changes_authority=False)


def validate_producers(rows, before, *, require_running):
    need(isinstance(rows, dict) and set(rows) == set(consumers.ROLES), "EXACT_JOURNAL_PRODUCERS")
    fields = {"container_id", "image_id", "started_at", "configuration_sha256", "running",
              "modules_sha256", "canonical_file", "profile_sha256", "factory", "process_environment_verified"}
    for role, row in rows.items():
        if row == {"running": False, "absent": True}:
            need(not require_running, "REVIEWED_PRODUCER_ABSENT")
            continue
        need(isinstance(row, dict) and set(row) == fields
             and isinstance(row["container_id"], str) and re.fullmatch(r"[0-9a-f]{64}", row["container_id"])
             and isinstance(row["image_id"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", row["image_id"])
             and isinstance(row["configuration_sha256"], str)
             and re.fullmatch(r"[0-9a-f]{64}", row["configuration_sha256"])
             and type(row["running"]) is bool and (row["running"] or not require_running),
             "PRODUCER_IDENTITY_AND_CONFIGURATION")
        _stamp(row["started_at"])
        need(row["canonical_file"] == before["pin"]["file"]
             and row["profile_sha256"] == before["profile_sha256"]
             and row["factory"] == "orchestrator.segmented_journal.SegmentedOrchestrationEventStore"
             and row["process_environment_verified"] is row["running"]
             and isinstance(row["modules_sha256"], dict) and set(row["modules_sha256"]) == set(consumers.FILES)
             and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                     for value in row["modules_sha256"].values())
             and _hash(row["modules_sha256"]) in JOURNAL_MODULE_BUNDLES, "SEGMENTED_PRODUCER_CONTRACT")
    return rows


def producer_configuration(row, role):
    """Reuse the adopted journal's finite mount/environment projection."""
    need(role in consumers.ROLES and row.get("Name") == "/" + role, "FIXED_PRODUCER_ROLE")
    cfg, host = row["Config"], row["HostConfig"]
    env = {}
    for item in cfg.get("Env") or []:
        key, sep, value = item.partition("=")
        need(sep and key not in env, "UNIQUE_PRODUCER_ENVIRONMENT")
        env[key] = value
    need(env.get("JASON_ORCHESTRATION_EVENTS_DB") == str(JOURNAL)
         and env.get("JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE") == str(PROFILE)
         and cfg.get("User") == "1000:1000" and host.get("ReadonlyRootfs") is True
         and host.get("Privileged") is False, "CANONICAL_PRODUCER_ENVIRONMENT")
    mounts = {item["Destination"]: item for item in row.get("Mounts", [])}
    need(len(mounts) == len(row.get("Mounts", [])), "UNIQUE_PRODUCER_MOUNTS")
    for required in consumers.readonly_binds(role):
        actual = mounts.get(required["Target"], {})
        need(actual.get("Type") == "bind" and actual.get("Source") == required["Source"]
             and actual.get("RW") is False, "ADOPTED_PRODUCER_READONLY_CLOSURE")
    data = mounts.get(str(JOURNAL.parent), {})
    need(data.get("Type") == "bind" and data.get("Source") == str(JOURNAL.parent)
         and data.get("RW") is True and str(JOURNAL) not in mounts, "CANONICAL_PRODUCER_DATABASE_MOUNT")
    # Docker inspect may return the same mount set in different list orders.
    # Preserve every mount field while canonicalizing by unique Destination:
    # a real source, permission, option, or target change still changes the
    # exact producer fingerprint and fails the reviewed before-image check.
    return _hash(dict(config=cfg, host=host,
                      mounts=[mounts[target] for target in sorted(mounts)]))


_PRODUCER_CODE = r"""
import hashlib,json,os,stat,sys
from pathlib import Path
import orchestrator.event_store as e,orchestrator.segmented_journal as s,orchestrator.journal_outcomes as o
wanted=json.load(sys.stdin); base=Path(sys.argv[1]); modules={}
for module in (e,s,o):
    path=Path(module.__file__)
    assert path==base/path.name
    modules[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
assert modules==wanted
active=Path('/var/lib/jason/governed-ticket-shared/orchestration-events.sqlite3')
profile=Path('/run/jason/audit-journal/profile.json')
assert os.environ['JASON_ORCHESTRATION_EVENTS_DB']==str(active)
assert os.environ['JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE']==str(profile)
# Inspect the actual running Python producers' selected environment without
# returning any unrelated credential values. The probe itself is excluded.
count=0
for path in Path('/proc').iterdir():
    if not path.name.isdecimal() or int(path.name)==os.getpid():continue
    try:
        args=(path/'cmdline').read_bytes().split(b'\0')
        if not args or b'python' not in args[0]:continue
        selected={}
        for value in (path/'environ').read_bytes().split(b'\0'):
            key,sep,body=value.partition(b'=')
            if key in (b'JASON_ORCHESTRATION_EVENTS_DB',b'JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE'):
                selected[key.decode()]=body.decode()
        assert selected=={'JASON_ORCHESTRATION_EVENTS_DB':str(active),'JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE':str(profile)}
        count+=1
    except FileNotFoundError:continue
assert count>=1
# The already verified adopted __new__ selects Segmented, so this does not
# enter the legacy SQLite schema constructor and does not write an event.
store=e.SQLiteOrchestrationEventStore(active)
try:
    assert type(store) is s.SegmentedOrchestrationEventStore
    assert store.profile.catalog()['mode']=='segmented'
    store.profile.active_identity()
    meta=active.lstat()
    result={'modules_sha256':modules,'canonical_file':{'device':meta.st_dev,'inode':meta.st_ino,'uid':meta.st_uid,'gid':meta.st_gid,'mode':stat.S_IMODE(meta.st_mode)},'profile_sha256':hashlib.sha256(profile.read_bytes()).hexdigest(),'factory':type(store).__module__+'.'+type(store).__name__,'process_environment_verified':True}
finally:store.close()
print(json.dumps(result,sort_keys=True,separators=(',',':')))
"""


# A finite internal operation port. The executable, closure, UID, paths and
# operations are all selected by this pinned host module, never a request.
_SQL_CODE = """
import importlib,json,sys,types
from pathlib import Path
pkg=types.ModuleType('_jason_owner_retained_journal')
pkg.__path__=[str(Path(sys.argv[1])/'implementation/orchestrator')]
sys.modules[pkg.__name__]=pkg
sql=importlib.import_module(pkg.__name__+'.journal_sql')
op=sys.argv[2]
if op not in ('scoped_admission_state','scoped_admission_cas','reconcile_outcomes'):
    raise PermissionError('OWNER_JOURNAL_OPERATION')
result=sql.dispatch(op,json.load(sys.stdin))
print(json.dumps(result,sort_keys=True,separators=(',',':'),allow_nan=False))
"""


def _writer_parent_death(parent_pid):
    """Linux child fence: no queued SQL writer survives its exact Root parent."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        raise OSError(ctypes.get_errno(), "journal writer parent-death fence")
    if os.getppid() != parent_pid:
        os.kill(os.getpid(), signal.SIGKILL)


class _JournalHost:
    """Fixed production ports; tests substitute private ports, not live paths."""
    def __init__(self):
        self.lock_fd = None
        self.profile = None
        self.policy = None
        self.producer_cache = {}

    def controls(self):
        sj = importlib.import_module(_journal().__package__ + ".segmented_journal")
        profile_raw = install.read(PROFILE, 0, 0o444)
        policy = a.document(install.read(POLICY, 0, 0o600))
        adoption = a.document(install.read(PRIVATE / "adoption.json", 0, 0o400))
        need(adoption.get("independently_verified_entra_owner") is True
             and adoption.get("maintenance_policy_adopted") is True
             and adoption.get("policy_sha256") == _hash(policy), "EXISTING_JOURNAL_ADOPTION")
        need(policy.get("schema_version") == "1.0" and policy.get("enabled") is True
             and policy.get("profile_sha256") == sha256(profile_raw).hexdigest()
             and install.read(CONTROL / "profile.json", 0, 0o444) == profile_raw,
             "ADOPTED_PUBLIC_PROFILE")
        profile = sj.JournalProfile.load()
        need(profile.active == JOURNAL and profile.control == CONTROL
             and profile.pending == Path("/var/lib/jason-audit-journal/pending")
             and profile.archives == Path("/srv/jason/archive/governed-audit/orchestration")
             and profile.custody_uid == 0 and profile.writer_uid == 1000
             and not profile.fixture, "FIXED_SEGMENTED_PROFILE")
        profile.active_identity()
        catalog = profile.catalog()
        need(catalog["mode"] == "segmented", "STABLE_SEGMENTED_JOURNAL_REQUIRED")
        self.profile = profile
        self.policy = policy
        return sha256(profile_raw).hexdigest(), _hash(catalog), catalog["epoch"]

    def acquire(self):
        need(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
             "ISOLATED_PINNED_ROOT_REQUIRED")
        if self.lock_fd is not None:
            return
        install.root_dir(PRIVATE)
        # Existing maintenance creates this file. A read-only descriptor still
        # takes the same exclusive flock, including under Root's read-only
        # service sandbox; never require write access just to inspect state.
        fd = os.open(PRIVATE / "maintenance.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            meta = os.fstat(fd)
            need(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
                 and meta.st_uid == meta.st_gid == 0 and not meta.st_mode & 0o022,
                 "EXISTING_MAINTENANCE_LOCK_CUSTODY")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
        self.lock_fd = fd

    def close(self):
        if self.lock_fd is not None:
            fd, self.lock_fd = self.lock_fd, None
            os.close(fd)

    def sql(self, operation, arguments):
        need(self.lock_fd is not None, "SERIALIZED_JOURNAL_REQUIRED")
        # Run as the existing writer, preserving DB/WAL ownership. A timed-out
        # writer is killed and joined before the original scope can recover.
        parent_pid = os.getpid()
        child = subprocess.Popen(
            ["/usr/bin/python3", "-I", "-B", "-c", _SQL_CODE, str(ROOT), operation],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            user=1000, group=1000, extra_groups=(), start_new_session=True,
            preexec_fn=lambda: _writer_parent_death(parent_pid), pass_fds=(self.lock_fd,),
            cwd="/", env={"PATH": "/usr/bin:/bin", "HOME": "/home/al", "USER": "al",
                          "LOGNAME": "al", "LANG": "C.UTF-8"})
        try:
            out, err = child.communicate(p.canonical(arguments), timeout=30)
        except BaseException:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            raise
        need(child.returncode == 0 and len(out) <= 262144, "FIXED_WRITER_OPERATION_FAILED")
        return json.loads(out)

    def producers(self, before, *, require_running=False):
        need(self.policy is not None, "ADOPTED_POLICY_REQUIRED")
        wanted = {}
        for file in consumers.FILES:
            name = "implementation/orchestrator/" + file
            digest = self.policy["trusted_source_sha256"].get(name)
            need(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "ADOPTED_SOURCE_HASH")
            need(sha256(install.read(Path(consumers.TRUST)/file, 0, 0o444)).hexdigest() == digest,
                 "ADOPTED_PRODUCER_SOURCE_CHANGED")
            wanted[file] = digest
        need(_hash(wanted) in JOURNAL_MODULE_BUNDLES, "KNOWN_RESERVATION_SEMANTICS")
        result = {}
        for role in consumers.ROLES:
            process = subprocess.run(["/usr/bin/docker", "inspect", role], capture_output=True, timeout=20)
            if process.returncode:
                need(not require_running and b"No such" in process.stderr, "PRODUCER_INSPECTION_FAILED")
                result[role] = {"running": False, "absent": True}
                continue
            rows = json.loads(process.stdout)
            need(isinstance(rows, list) and len(rows) == 1, "EXACT_PRODUCER_INSPECTION")
            row = rows[0]
            fingerprint = producer_configuration(row, role)
            running = row["State"]["Running"]
            identity = dict(container_id=row["Id"], image_id=row["Image"], started_at=row["State"]["StartedAt"],
                            configuration_sha256=fingerprint, running=running)
            key = _hash(identity)
            if running:
                if key not in self.producer_cache:
                    raw = install.run("/usr/bin/docker", "exec", "-i", "--user", "1000:1000", row["Id"],
                        "python", "-B", "-c", _PRODUCER_CODE, consumers.ROLES[role],
                        input=p.canonical(wanted), timeout=30)
                    need(len(raw) <= 16384, "BOUNDED_PRODUCER_READBACK")
                    self.producer_cache[key] = json.loads(raw)
                proof = self.producer_cache[key]
                need(proof.get("modules_sha256") == wanted, "ADOPTED_FACTORY_SOURCE_PARITY")
            else:
                # A stopped exact producer cannot admit work. Its immutable
                # configured factory/mounts are still checked; the domain's
                # retained claim owns any replacement or original rollback.
                proof = dict(modules_sha256=wanted, canonical_file=before["pin"]["file"],
                    profile_sha256=before["profile_sha256"],
                    factory="orchestrator.segmented_journal.SegmentedOrchestrationEventStore",
                    process_environment_verified=False)
            result[role] = {**identity, **proof}
        return validate_producers(result, before, require_running=require_running)

    def state(self):
        return self.sql("scoped_admission_state", {"path": str(JOURNAL)})

    def historical_reservations(self, reservations):
        """Read original archived event times, never reinterpret unknown outcomes."""
        need(self.profile is not None and len(reservations) <= 128, "BOUNDED_RETAINED_HISTORY")
        sj = importlib.import_module(_journal().__package__ + ".segmented_journal")
        store = sj.SegmentedOrchestrationEventStore(self.profile)
        cutoff = self.utcnow() - timedelta(seconds=RETAINED_QUIET_SECONDS)
        old = []
        try:
            for entry in reservations:
                events = store.list_by_execution(entry[0])
                if not events:
                    continue  # no independently verified archived source
                newest = max(event.occurred_at for event in events)
                need(newest.tzinfo is not None, "RETAINED_EVENT_AWARE_TIMESTAMP")
                if newest <= cutoff:
                    old.append(entry)
            return old
        finally:
            store.close()

    def cas(self, before, scope, enabled):
        return self.sql("scoped_admission_cas", dict(
            path=str(JOURNAL), pin=before["pin"], scope=scope, enabled=enabled))

    def reconcile(self):
        profile = self.profile
        need(profile is not None, "CURRENT_PROFILE_REQUIRED")
        values = {key: getattr(profile, key) for key in (
            "active", "control", "archives", "pending", "custody_uid", "writer_uid",
            "target_bytes", "ceiling_bytes", "maximum_event_bytes",
            "execution_reserve_bytes", "maximum_inflight", "cached_archives", "fixture")}
        values = {key: str(value) if isinstance(value, Path) else value for key, value in values.items()}
        return self.sql("reconcile_outcomes", {"profile": values, "maximum": 100})

    def load(self, scope):
        path = p.LEDGER / (scope + ".journal-admission.json")
        if not os.path.lexists(path):
            return None
        return a.document(install.read(path, 0, 0o400, maximum=262144), 262144)

    def save(self, scope, before, after):
        path = p.LEDGER / (scope + ".journal-admission.json")
        install.write_root(path, None if before is None else p.canonical(before),
                           p.canonical(after), 0o400)

    @staticmethod
    def utcnow():
        return datetime.now(timezone.utc)

    @staticmethod
    def ticket_contract(container_id):
        return inspect_ticket_core_loop(container_id)

    @staticmethod
    def ticket_owner():
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        # A deliberate admission pause can make configured health unhealthy.
        # This read-only proof still requires the actual running exclusive child.
        before = owner_lock.inspect(require_healthy=False)
        pid = before["lock_owner_pid"]
        raw = (Path("/proc") / str(pid) / "stat").read_text()
        start = int(raw[raw.rfind(")") + 2:].split()[19])
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        need(owner_lock.inspect(require_healthy=False) == before, "LOCAL_FENCE_OWNER_RACE")
        return dict(container_id=before["container_id"], lock_owner_pid=pid,
                    container_init_pid=before["container_init_pid"], lock_inode=before["lock_inode"],
                    start_ticks=start, boot_id=boot,
                    container_started_at=json.loads(install.run("/usr/bin/docker", "inspect",
                        "--format", "{{json .State.StartedAt}}", before["container_id"], timeout=15)))

    @staticmethod
    def ticket_scan():
        path = Path("/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3")
        meta = path.lstat()
        need(not path.is_symlink() and stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
             and meta.st_uid == meta.st_gid == 1000 and stat.S_IMODE(meta.st_mode) == 0o600,
             "LOCAL_FENCE_WORK_STORE_CUSTODY")
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
        try:
            db.execute("PRAGMA query_only=ON")
            row = db.execute("SELECT last_started_at,last_completed_at,state "
                             "FROM autonomy_ticket_worker_heartbeat WHERE singleton_id=1").fetchone()
            need(row is not None, "LOCAL_FENCE_SCAN_MISSING")
            return dict(last_started_at=row[0], last_completed_at=row[1], state=row[2])
        finally:
            db.close()

    @staticmethod
    def monotonic():
        return time.monotonic()

    @staticmethod
    def wait():
        time.sleep(1)


def inspect_before():
    host = _JournalHost()
    try:
        host.acquire()
        profile, catalog, epoch = host.controls()
        state = host.state()
        need(state["pin"]["epoch"] == epoch, "CURRENT_CATALOG_EPOCH")
        before = dict(schema_version="1.0", profile_sha256=profile, catalog_sha256=catalog,
                      pin=state["pin"], barriers=state["barriers"])
        before["producer_before"] = host.producers(before, require_running=True)
        return validate_before(before)
    finally:
        host.close()


class RetainedJournalAdmission:
    """One original release scope, including crash recovery and rollback cycles.

    Keep the instance open until all actual-consumer readbacks finish. Closing
    releases only the existing maintenance lock; it never changes admission.
    """
    def __init__(self, *, scope_sha256, reference, before, require_original_claim):
        need(isinstance(scope_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", scope_sha256),
             "EXACT_SCOPE")
        if isinstance(reference, dict) and reference.get("authority_kind") == "authenticated_owner_exact_release":
            # The initial sealed installer uses the existing independent Owner
            # signer. Retain its own typed proof, never synthesize a Teams claim.
            p.initial_anchor_reference(reference)
            need(reference["scope_sha256"] == scope_sha256, "EXACT_INITIAL_OWNER_SCOPE")
        else:
            a.reference_fields(reference)
        validate_before(before)
        need(callable(require_original_claim), "TRUSTED_RETAINED_CLAIM_CALLBACK")
        self.scope = scope_sha256
        self.reference = json.loads(p.canonical(reference))
        self.reference_key = "owner_release_claim" if reference.get("authority_kind") == "authenticated_owner_exact_release" else "teams_claim"
        self.before = json.loads(p.canonical(before))
        self.require_original_claim = require_original_claim
        self.host = _JournalHost()

    def close(self):
        self.host.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _token(self, row=None):
        if row is None:
            row = self._load()
        return _hash({"scope_sha256": self.scope, self.reference_key: self.reference,
                      "cycle": 1 if row is None else row["cycle"]})

    def _check(self):
        self.require_original_claim()
        self.host.acquire()
        profile, catalog, epoch = self.host.controls()
        need((profile, catalog, epoch) == (self.before["profile_sha256"],
             self.before["catalog_sha256"], self.before["pin"]["epoch"]), "CONTROL_OR_EPOCH_DRIFT")
        state = self.host.state()
        need(state["pin"] == self.before["pin"], "CANONICAL_JOURNAL_CHANGED")
        owned = {BARRIERS[0]: _journal().scoped_admission_sql(self._token()), BARRIERS[1]: None}
        need(state["barriers"] in (self.before["barriers"], owned), "FOREIGN_BARRIER")
        state["producers"] = self.host.producers(self.before)
        return state, owned

    def _historical_only(self, state, row):
        """Allow unchanged, aged original unknowns, never new/admitted work."""
        need(state["pending_outcomes"] == 0, "UNRECONCILED_DURABLE_OUTCOME")
        snapshots = [event["observed"]["reservations"] for event in row["history"]
                     if event["cycle"] == row["cycle"] and event["phase"] == "arming"]
        need(len(snapshots) == 1, "ORIGINAL_ADMISSION_SNAPSHOT")
        # Remaining bytes and provider-start state are part of the reservation.
        # A completed row may disappear. A surviving row must match exactly.
        original = {tuple(entry) for entry in snapshots[0]}
        current = state["reservations"]
        need(len(current) == state["reservation_count"] <= 128, "EXACT_RESERVATION_READBACK")
        return (all(tuple(entry) in original for entry in current)
                and len(self.host.historical_reservations(current)) == len(current))

    def _load(self):
        row = self.host.load(self.scope)
        if row is not None:
            need(isinstance(row, dict) and set(row) == {
                "schema_version", "scope_sha256", self.reference_key, "before", "phase", "cycle", "history"},
                "RETAINED_STATE_SCHEMA")
            need(row["schema_version"] == "1.0" and row["scope_sha256"] == self.scope
                 and row[self.reference_key] == self.reference and row["before"] == self.before,
                 "ORIGINAL_RETAINED_STATE")
            need(row["phase"] in ("arming", "armed", "drained", "fencing", "fenced", "resuming", "resumed")
                 and type(row["cycle"]) is int and 1 <= row["cycle"] <= 8
                 and isinstance(row["history"], list) and 1 <= len(row["history"]) <= 64
                 and row["history"][-1]["phase"] == row["phase"]
                 and row["history"][-1]["cycle"] == row["cycle"], "RETAINED_PHASE")
        return row

    def _save(self, row, phase, state, *, cycle=None):
        # Reverify the original retained domain claim immediately before every
        # durable effect, not just once when constructing the adapter.
        self.require_original_claim()
        next_cycle = cycle if cycle is not None else row["cycle"]
        history = [] if row is None else row["history"]
        event = dict(phase=phase, cycle=next_cycle, observed=state,
                     confirmed_at=self.host.utcnow().isoformat())
        value = {"schema_version": "1.0", "scope_sha256": self.scope, self.reference_key: self.reference,
                 "before": self.before, "phase": phase, "cycle": next_cycle, "history": history + [event]}
        need(next_cycle <= 8 and len(value["history"]) <= 64, "BOUNDED_RECOVERY_CYCLES")
        self.host.save(self.scope, row, value)
        return value

    def arm_and_drain(self):
        state, owned = self._check()
        row = self._load()
        if row is not None and row["phase"] == "resuming" and state["barriers"] != owned:
            # A committed drop with a lost receipt must finish that exact resume
            # before a new cycle. A still-owned cycle token proves the drop did
            # not commit; the inherited maintenance lock excludes a late writer.
            self.resume()
            state, owned = self._check()
            row = self._load()
        if row is None:
            need(state["producers"] == self.before["producer_before"], "REVIEWED_PRODUCER_BEFORE_CHANGED")
        if row is None or row["phase"] == "resumed":
            need(state["barriers"] == self.before["barriers"], "BEFORE_BARRIER_CHANGED")
            row = self._save(row, "arming", state, cycle=1 if row is None else row["cycle"] + 1)
        if row["phase"] == "arming":
            self._check()
            state = self.host.cas(self.before, self._token(row), True)
            row = self._save(row, "armed", state)
        state, owned = self._check()
        need(state["barriers"] == owned and row["phase"] in ("armed", "drained", "fencing", "fenced", "resuming"),
             "OWNED_PAUSE_REQUIRED")
        deadline = self.host.monotonic() + DRAIN_SECONDS
        while True:
            state, owned = self._check()
            need(state["barriers"] == owned, "OWNED_PAUSE_LOST")
            if state["pending_outcomes"] == 0 and self._historical_only(state, row):
                if row["phase"] == "armed":
                    row = self._save(row, "drained", state)
                return dict(status="admitted_work_drained", scope_sha256=self.scope,
                            cycle=row["cycle"], state=state)
            need(self.host.monotonic() < deadline, "ADMITTED_WORK_DRAIN_NOT_COMPLETE")
            if state["pending_outcomes"]:
                self.require_original_claim()
                self.host.reconcile()  # promotes original durable outcomes only
            self.host.wait()

    def fence_ticket_core(self, *, container_id, owner_lock_inode, original_fence=None):
        """Prove the old synchronous loop returned after all provider results.

        A zero journal reservation count precedes some local projection writes.
        A later failed scan can occur only at the initial holds/queue-read gate:
        its preceding tick (including targeted reads and local projection) has
        returned. The owned global barrier prevents a later provider admission.
        No heartbeat is written or synthesized by this host.
        """
        need(isinstance(container_id, str) and re.fullmatch(r"[0-9a-f]{64}", container_id)
             and type(owner_lock_inode) is int and owner_lock_inode > 0, "EXACT_LOCAL_FENCE_TARGET")
        state, owned = self._check()
        row = self._load()
        need(row is not None and row["phase"] in ("drained", "fencing", "fenced", "resuming")
             and state["barriers"] == owned
             and self._historical_only(state, row),
             "LOCAL_FENCE_REQUIRES_DRAIN")
        armed = [event for event in row["history"]
                 if event["cycle"] == row["cycle"] and event["phase"] == "armed"]
        need(len(armed) == 1, "LOCAL_FENCE_CONFIRMED_ARM")
        arm_time = _stamp(armed[0]["confirmed_at"])
        owner = self.host.ticket_owner()
        need(owner["container_id"] == container_id and owner["lock_inode"] == owner_lock_inode,
             "LOCAL_FENCE_EXACT_OWNER")
        contract = self.host.ticket_contract(container_id)
        intents = [event for event in row["history"]
                   if event["cycle"] == row["cycle"] and event["phase"] == "fencing"]
        if row["phase"] == "drained":
            need(not intents, "LOCAL_FENCE_INITIAL_INTENT")
            row = self._save(row, "fencing", dict(journal=state, ticket_owner=owner, loop_contract=contract))
        elif intents and owner != intents[-1]["observed"]["ticket_owner"]:
            # Only a domain-owned startup under the still-continuous original
            # pause may replace a fenced owner. The domain separately proves
            # its exact retained clone/restart intent, image and configuration.
            need(original_fence is not None, "LOCAL_FENCE_ORIGINAL_CHILD_CHANGED")
            continuity = self.continuously_blocked_since(original_fence)
            row = self._save(row, "fencing", dict(journal=state, ticket_owner=owner,
                loop_contract=contract, original_fence_sha256=_hash(original_fence),
                continuous_pause=continuity))
        elif original_fence is not None and intents and "original_fence_sha256" in intents[-1]["observed"]:
            self.continuously_blocked_since(original_fence)
            need(intents[-1]["observed"]["original_fence_sha256"] == _hash(original_fence),
                 "LOCAL_FENCE_REPLACEMENT_INTENT_CHANGED")
        intents = [event for event in row["history"]
                   if event["cycle"] == row["cycle"] and event["phase"] == "fencing"]
        need(intents and owner == intents[-1]["observed"]["ticket_owner"], "LOCAL_FENCE_ORIGINAL_CHILD_CHANGED")
        need(intents[-1]["observed"]["loop_contract"] == contract, "LOCAL_FENCE_LOOP_SOURCE_CHANGED")
        # A previous child can leave a failed heartbeat in the shared work DB.
        # Every newly retained child must itself reach a later initial-read gate.
        fence_time = _stamp(intents[-1]["confirmed_at"])
        deadline = self.host.monotonic() + DRAIN_SECONDS
        while True:
            self._check()
            need(self.host.ticket_owner() == owner, "LOCAL_FENCE_CHILD_CHANGED")
            scan = self.host.ticket_scan()
            if scan.get("state") == "failed":
                started, completed = _stamp(scan.get("last_started_at")), _stamp(scan.get("last_completed_at"))
                need(completed <= self.host.utcnow(), "LOCAL_FENCE_FUTURE_HEARTBEAT")
                if max(arm_time, fence_time) < started <= completed:
                    final, current_owned = self._check()
                    need(final["barriers"] == current_owned
                         and self._historical_only(final, row)
                         and self.host.ticket_owner() == owner
                         and self.host.ticket_contract(container_id) == contract, "LOCAL_FENCE_FINAL_DRIFT")
                    proof = dict(status="ticket_core_local_projection_drained", scope_sha256=self.scope,
                                 cycle=row["cycle"], ticket_owner=owner, scan=scan, loop_contract=contract,
                                 confirmed_arm_at=arm_time.isoformat(),
                                 confirmed_fence_at=fence_time.isoformat(), journal=final)
                    self._save(row, "fenced", proof)
                    return proof
            need(self.host.monotonic() < deadline, "LOCAL_PROJECTION_NOT_PROVEN_COMPLETE")
            self.host.wait()

    def continuously_blocked_since(self, original_fence):
        """Read-only proof for a separately retained startup/restart intent.

        The domain must bind the exact new process/container/start to that
        intent. This proof alone is never permission to stop an arbitrary child.
        """
        state, owned = self._check()
        row = self._load()
        need(row is not None and row["phase"] in ("fencing", "fenced", "resuming")
             and isinstance(original_fence, dict)
             and original_fence.get("status") == "ticket_core_local_projection_drained"
             and original_fence.get("scope_sha256") == self.scope
             and original_fence.get("cycle") == row["cycle"], "CONTINUOUS_PAUSE_REQUIRED")
        matches = [i for i,event in enumerate(row["history"])
                   if event["phase"] == "fenced" and event["observed"] == original_fence]
        need(matches and not any(event["phase"] in ("resumed", "arming")
             for event in row["history"][matches[-1]+1:]), "ADMISSION_RESUME_PRECLUDES_STARTUP_EXEMPTION")
        need(state["barriers"] == owned
             and self._historical_only(state, row),
             "CONTINUOUS_PAUSE_CURRENT_PROOF")
        return dict(status="admission_continuously_blocked_after_original_fence",
                    scope_sha256=self.scope, cycle=row["cycle"],
                    original_fence_sha256=_hash(original_fence), journal=state)

    def fenced_container_start(self, *, container_id, container_started_at):
        """Historical proof of this exact start's successful local fence."""
        self._check()
        row = self._load()
        need(row is not None, "ORIGINAL_START_FENCE_REQUIRED")
        _stamp(container_started_at)
        for event in reversed(row["history"]):
            proof = event["observed"]
            if (event["phase"] == "fenced" and proof.get("status") == "ticket_core_local_projection_drained"
                    and proof.get("scope_sha256") == self.scope
                    and proof.get("ticket_owner", {}).get("container_id") == container_id
                    and proof["ticket_owner"].get("container_started_at") == container_started_at):
                return proof
        raise PermissionError("OWNER_JOURNAL_ORIGINAL_START_FENCE_REQUIRED")

    def resume(self):
        state, owned = self._check()
        row = self._load()
        if row is None:
            need(state["barriers"] == self.before["barriers"], "UNRETAINED_BARRIER")
            return self.assert_restored()
        if row["phase"] == "resumed":
            return self.assert_restored()
        # Failed startup must not record a resume intent when a required
        # producer has not started. Recheck again immediately before SQL.
        self.host.producers(self.before, require_running=True)
        if row["phase"] != "resuming":
            row = self._save(row, "resuming", state)
        self._check()
        self.host.producers(self.before, require_running=True)
        state = self.host.cas(self.before, self._token(row), False)
        self._save(row, "resumed", state)
        return self.assert_restored()

    def assert_restored(self):
        state, _ = self._check()
        row = self._load()
        need(state["barriers"] == self.before["barriers"]
             and (row is None or row["phase"] == "resumed"), "EXACT_PRIOR_ADMISSION_NOT_RESTORED")
        return dict(status="original_admission_restored", scope_sha256=self.scope,
                    cycle=0 if row is None else row["cycle"],
                    pin=state["pin"], barriers=state["barriers"])
