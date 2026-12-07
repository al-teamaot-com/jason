"""Cold sealed-source admission and durable immutable record boundaries."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p


def test_unlisted_package_initializer_cannot_execute_before_bundle_inventory(tmp_path):
    if os.geteuid() != 0:
        pytest.skip("cold Root bundle custody case runs in the isolated UID0 gate")
    source = Path(__file__).resolve().parents[2]
    bundle = tmp_path / "sealed"
    bundle.mkdir(mode=0o755)
    for ancestor in (tmp_path, *tmp_path.parents):
        if ancestor == Path("/tmp"): break
        ancestor.chmod(ancestor.stat().st_mode | 0o111)
    _, anchor_names = p.anchor_source_declarations((source / p.ANCHOR_ENTRY).read_bytes(), p.ANCHOR_FILES)
    names = set(install.BOOTSTRAP_FILES) | set(anchor_names) | set(p.TRUSTED_FILES)
    for name in names:
        target = bundle / name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        target.write_bytes((source / name).read_bytes())
        target.chmod(0o444)
    marker = tmp_path / "unreviewed-code-ran"
    (bundle / "tools/__init__.py").write_text("from pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('executed')\n")
    (bundle / "tools/__init__.py").chmod(0o444)
    code = """import importlib.util,json,sys
from pathlib import Path
source,bundle,marker=map(Path,sys.argv[1:])
spec=importlib.util.spec_from_file_location('_sealed_installer_test',source/'tools/owner_objective_current_install.py')
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
module.BUNDLE=bundle;module.REPO=bundle
def root_dir(path):
 assert path==bundle or bundle in path.parents
 assert path.is_dir() and not path.is_symlink() and path.stat().st_uid==0 and not path.stat().st_mode&0o022
module.root_dir=root_dir
def git(*args):
 if args==('remote','get-url','origin'):return b'https://github.com/al-teamaot-com/jason.git\\n'
 if args[0]=='rev-parse':return b'exact-tree\\n'
 if args[0]=='show':return (source/args[1].split(':',1)[1]).read_bytes()
 raise AssertionError(args)
module.git=git
try:module.verify_bundle('f'*40,'9'*40,initial_anchor=True)
except PermissionError as error:
 assert str(error)=='NATIVE_OBJECTIVE_INSTALL_BOOTSTRAP_CLOSURE',str(error)
else:raise AssertionError('unlisted package initializer was accepted')
assert not marker.exists()
print('unlisted_initializer_rejected_before_execution')
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(source), str(bundle), str(marker)],
        text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "unlisted_initializer_rejected_before_execution"
    assert not marker.exists()


def test_container_configuration_normalizes_mount_order_and_preserves_real_delta(monkeypatch):
    row = dict(Name="/jason-runtime", Id="a"*64, Image="sha256:"+"b"*64,
        Config=dict(Env=["JASON_SOURCE_REVISION="+"c"*40,"UNCHANGED=value"],
                    User="1000:1000",Cmd=["python","-m","jason_runtime"],Entrypoint=None),
        HostConfig=dict(ReadonlyRootfs=True,Privileged=False,NetworkMode="jason"),
        NetworkSettings=dict(Networks={"jason":{}}),
        Mounts=[dict(Type="bind",Source="/a",Destination="/a",RW=False),
                dict(Type="bind",Source="/b",Destination="/b",RW=True)],
        State=dict(Running=True,Pid=101,StartedAt="2026-11-30T00:00:00Z"))
    monkeypatch.setattr(install,"run",lambda *args,**kw:p.canonical([row]))
    host=install.InitialAnchorHost(p,"c"*40,"d"*40)
    first=host._container("jason-runtime")[1]
    row["Mounts"].reverse()
    row["Config"]["Entrypoint"]=[]
    assert host._container("jason-runtime")[1] == first
    row["Mounts"][0]["RW"]=not row["Mounts"][0]["RW"]
    assert host._container("jason-runtime")[1]["config_sha256"] != first["config_sha256"]


def test_atomic_new_record_survives_publication_loss_with_one_link(tmp_path,monkeypatch):
    if os.geteuid()!=0:
        pytest.skip("private Root custody case runs in the isolated UID0 gate")
    def root_dir(path):
        assert path==tmp_path
        assert path.stat().st_uid==0 and not path.stat().st_mode&0o022
    monkeypatch.setattr(install,"root_dir",root_dir)
    target=tmp_path/"original-consumption.json"
    original=install._publish_absent
    def lost(source,destination):
        original(source,destination)
        assert Path(destination).stat().st_nlink==1 and not Path(source).exists()
        raise RuntimeError("response lost after atomic publication")
    monkeypatch.setattr(install,"_publish_absent",lost)
    with pytest.raises(RuntimeError,match="response lost"):
        install.write_root(target,None,b'{"original":true}',0o400)
    assert install.read(target,0,0o400)==b'{"original":true}'
    assert target.stat().st_nlink==1
    assert list(tmp_path.iterdir())==[target]
    monkeypatch.setattr(install,"_publish_absent",original)
    with pytest.raises(PermissionError,match="NEW_FILE_PRESENT"):
        install.write_root(target,None,b'{"original":false}',0o400)
    assert install.read(target,0,0o400)==b'{"original":true}'


def test_shared_declaration_invalid_literal_keeps_original_error():
    source=Path(__file__).resolve().parents[2]
    raw=(source/p.ANCHOR_ENTRY).read_bytes()
    assert b"MAINTENANCE_ACTION_SCOPES = (" in raw
    raw=raw.replace(b"MAINTENANCE_ACTION_SCOPES = (",b"MAINTENANCE_ACTION_SCOPES = unreviewed(",1)
    with pytest.raises(PermissionError,match="^ANCHOR_SUCCESSOR_LITERAL_DECLARATION_REQUIRED$"):
        p.anchor_source_declarations(raw,p.ANCHOR_FILES)


def test_old_native_progress_can_survive_rollback_without_accepting_foreign_peer(monkeypatch):
    from types import SimpleNamespace
    base = dict(effective={"release_id":"release-original"},staged_release="release-original",
        staged_scope="a"*64,native_intent_present=True,peers={name:{"image":"original","started_at":"old"}
            for name in p.INITIAL_ANCHOR_CONSUMERS})
    observed = deepcopy(base)
    for peer in observed["peers"].values():peer["started_at"]="new"
    native = dict(deepcopy(base),retained_plans={"old-original":{"status":"verified_complete"}})
    plan = SimpleNamespace(evidence={"native":native,"gates":{"breaker_state":"closed"}})
    host = install.InitialAnchorHost(p,"c"*40,"d"*40)
    def run(*args,**kwargs):
        assert args==("/usr/bin/python3","-I","-B","-c",install.INITIAL_PROTECTED_NATIVE_PROBE)
        return p.canonical(observed)
    monkeypatch.setattr(install,"run",run)
    monkeypatch.setattr(host,"native_observation",lambda:(_ for _ in ()).throw(AssertionError("must not require old plan records to disappear")))
    monkeypatch.setattr(host,"gates",lambda:{"breaker_state":"closed"})
    host.verify_native(plan,restoring=True)
    observed["peers"]["jason-runtime"]["image"]="foreign"
    with pytest.raises(PermissionError,match="INITIAL_PROTECTED_NATIVE_CHANGED"):
        host.verify_native(plan,restoring=True)


def test_initial_native_observation_uses_existing_readonly_lock_without_creating_state(tmp_path,monkeypatch):
    import fcntl
    import stat
    from contextlib import contextmanager
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    namespace=dict(RootObjectiveStore=RootObjectiveStore,os=os,fcntl=fcntl,stat=stat,contextmanager=contextmanager)
    exec(compile(install.INITIAL_READONLY_ROOT_STORE_CLASS,"initial-readonly-root-store","exec"),namespace)
    private=tmp_path/"root-plans"
    private.mkdir(mode=0o700)
    store=namespace["ReadOnlyStore"](root=private,production=False)
    plan_id="planapproval-"+"a"*32
    directory=private/plan_id
    directory.mkdir(mode=0o700)
    before=list(private.rglob("*"))
    with pytest.raises(FileNotFoundError):
        store.status(approval_id=plan_id)
    assert list(private.rglob("*"))==before and not (directory/"root-plan.lock").exists()
    observed={"effective":{"release_id":"release-original"},"staged_release":"release-original",
              "staged_scope":"a"*64,"native_intent_present":True,"peers":{},"retained_plans":{},
              "own_plan_records":None}
    def run(*args,**kwargs):
        assert args==("/usr/bin/python3","-I","-B","-c",install.INITIAL_READONLY_NATIVE_PROBE,"null")
        assert install.INITIAL_READONLY_ROOT_STORE_CLASS in args[-2]
        assert "store=RootObjectiveStore()" not in args[-2] and "store=ReadOnlyStore()" in args[-2]
        return p.canonical(observed)
    monkeypatch.setattr(install,"run",run)
    result=install.InitialAnchorHost(p,"c"*40,"d"*40).native_observation()
    assert result=={key:value for key,value in observed.items() if key!="own_plan_records"}


def test_settled_native_probe_resolves_original_coordinated_claim_verifier():
    # Historical claim readback imports scoped_backport_coordinated from its
    # existing root-installed namespace, not from owner-objective/trusted.
    assert (
        "sys.path[:0]=['/usr/local/lib/jason/scoped-backport',"
        "'/usr/local/lib/jason/owner-objective/trusted']"
    ) in install.INITIAL_SETTLED_NATIVE_PROBE
    assert "store.historical_native_claim(" in install.INITIAL_SETTLED_NATIVE_PROBE


def test_initial_retired_freeze_binds_root_attested_normal_release_policy(tmp_path, monkeypatch):
    from tools import scoped_backport_component_readback as reader
    monkeypatch.setattr(install, "INITIAL_FREEZE", tmp_path / "retired-marker")
    monkeypatch.setattr(install, "NATIVE", Path(reader.__file__).parent.parent)
    monkeypatch.setattr(install, "root_dir", lambda _: None)
    monkeypatch.setattr(reader, "root_attested_reader_install", lambda: install.NATIVE)
    monkeypatch.setattr(reader, "accepted_retirement_proof", lambda: {
        "status": "verified_system_manager", "engineering_retired": True,
        "operational_ready": True})
    current = {"schema_version": "3.0", "release_policy_sha256": "a" * 64}
    monkeypatch.setattr(reader, "verify_live", lambda: current)
    host = install.InitialAnchorHost(p, "c" * 40, "d" * 40)
    assert host._freeze() == "a" * 64
    # A retired marker alone cannot authorize admission without the live
    # signed-manager proof, and schema-2 legacy readback cannot replace it.
    monkeypatch.setattr(reader, "accepted_retirement_proof", lambda: {
        "status": "not_verified", "engineering_retired": True, "operational_ready": True})
    with pytest.raises(PermissionError, match="INITIAL_RETIRED_MANAGER_PROOF"):
        host._freeze()
    monkeypatch.setattr(reader, "accepted_retirement_proof", lambda: {
        "status": "verified_system_manager", "engineering_retired": True,
        "operational_ready": True})
    current["schema_version"] = "2.0"
    with pytest.raises(PermissionError, match="INITIAL_RETIRED_NORMAL_POLICY"):
        host._freeze()
    current["schema_version"] = "3.0"
    current["release_policy_sha256"] = "invalid"
    with pytest.raises(PermissionError, match="INITIAL_RETIRED_NORMAL_POLICY"):
        host._freeze()


@pytest.mark.parametrize(
    ("native_review", "executor_state", "listener_state", "self_cgroup", "locked", "uid", "allowed"),
    [
        (False, "inactive", "active", False, False, 1000, True),
        (False, "activating", "active", True, True, 0, False),
        (True, "activating", "active", True, True, 0, True),
        (True, "active", "active", True, True, 0, True),
        (True, "activating", "active", False, True, 0, False),
        (True, "activating", "active", True, False, 0, False),
        (True, "activating", "active", True, True, 1000, False),
        (True, "failed", "active", True, True, 0, False),
        (True, "activating", "inactive", True, True, 0, False),
    ],
)
def test_initial_executor_self_review_only_allows_its_own_root_service(
    monkeypatch, native_review, executor_state, listener_state,
    self_cgroup, locked, uid, allowed,
):
    host = install.InitialAnchorHost(p, "c"*40, "d"*40)
    host._native_teams_review = native_review
    if locked:
        host._initial_lock = object()
    states = {p.UNITS[0]: executor_state, p.UNITS[1]: listener_state}
    monkeypatch.setattr(install, "state", states.__getitem__)
    monkeypatch.setattr(install.os, "geteuid", lambda: uid)
    original = Path.read_text
    text = ("0::/system.slice/" + p.UNITS[0] + "\n") if self_cgroup else (
        "0::/user.slice/user-1000.slice/session-1.scope\n")
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *args, **kwargs: text if str(self) == "/proc/self/cgroup"
                        else original(self, *args, **kwargs))
    assert host._review_executor_ready() is allowed


def test_initial_executor_self_review_unreadable_kernel_cgroup_denies(monkeypatch):
    host = install.InitialAnchorHost(p, "c"*40, "d"*40)
    host._native_teams_review = True
    host._initial_lock = object()
    monkeypatch.setattr(install, "state",
                        lambda unit: "active" if unit == p.UNITS[1] else "activating")
    monkeypatch.setattr(install.os, "geteuid", lambda: 0)
    original = Path.read_text
    def read_text(self, *args, **kwargs):
        if str(self) == "/proc/self/cgroup":
            raise PermissionError("unavailable")
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", read_text)
    assert host._review_executor_ready() is False


@pytest.mark.parametrize(
    ("hours_from_now", "extra_record", "store_state", "accepted"),
    [
        (-3, None, "awaiting_step", True),
        (+3, None, "awaiting_step", False),
        (-3, "verified-decision.json", "awaiting_step", False),
        (-3, "claim-0.json", "indeterminate", False),
        (-3, "not-started-0.json", "verified_not_started", True),
    ],
)
def test_first_trust_settled_probe_expired_unsigned_admission(
    tmp_path, monkeypatch, capsys, hours_from_now, extra_record, store_state, accepted
):
    """Execute the actual sealed read-only probe; no Root authority is simulated."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import types
    import tools

    directory = tmp_path / ("planapproval-" + "a" * 32)
    directory.mkdir()
    expiry = (datetime.now(timezone.utc) + timedelta(hours=hours_from_now)).isoformat()
    (directory / "enrollment.json").write_text(json.dumps({
        "material": {"scope": {"expires_at": expiry}, "requests": []}
    }))
    for name in ("delivery-claim.json", "delivery.json", "root-plan.lock"):
        (directory / name).write_text("{}")
    if extra_record is not None:
        (directory / extra_record).write_text("{}")
    class RootStoreFake:
        def __init__(self):
            self.root = tmp_path
        def _plan(self, approval_id):
            assert approval_id == directory.name
            return directory
        def _enrollment(self, path):
            return json.loads((path / "enrollment.json").read_text())
        def _read(self, path):
            return json.loads(path.read_text())
        def status(self, *, approval_id):
            return {"state": store_state}
    worker = SimpleNamespace(
        CONFIG=tmp_path / "config.json",
        root_read=lambda f, *a, **k: b'{}' if f == tmp_path / "config.json" else f.read_bytes(),
        verify_code_closure=lambda cfg: {},
        gateway_verifier=lambda cfg, files: (None, None),
    )
    monkeypatch.setattr(tools, "owner_objective_root_worker", worker, raising=False)
    monkeypatch.setitem(sys.modules, "tools.owner_objective_root_worker", worker)
    store_module = types.ModuleType("tools.pmv4_teams_objective_store")
    store_module.RootObjectiveStore = RootStoreFake
    monkeypatch.setitem(sys.modules, store_module.__name__, store_module)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    compile(install.INITIAL_SETTLED_NATIVE_PROBE, "<root-readonly-probe>", "exec")
    if not accepted:
        with pytest.raises((AssertionError, KeyError, FileNotFoundError)):
            exec(compile(install.INITIAL_SETTLED_NATIVE_PROBE, "<root-readonly-probe>", "exec"), {})
        return
    exec(compile(install.INITIAL_SETTLED_NATIVE_PROBE, "<root-readonly-probe>", "exec"), {})
    out = json.loads(capsys.readouterr().out)
    assert out[directory.name]["status"] == store_state
    assert set(out[directory.name]["records"]) >= {"enrollment.json", "delivery.json"}


@pytest.mark.parametrize(
    ("hours_from_now", "receipt_table", "phase", "proposal_drift", "accepted"),
    [
        (-3, False, "awaiting_approval", False, True),
        (+3, False, "awaiting_approval", False, False),
        (-3, "approval_decision_receipts", "awaiting_approval", False, False),
        (-3, "plan_grants", "awaiting_approval", False, False),
        (-3, "approval_continuation_claims", "awaiting_approval", False, False),
        (-3, "universal_plan_step_results", "awaiting_approval", False, False),
        (-3, None, "approved", False, False),
        (-3, None, "completed", False, False),
        (-3, None, "awaiting_approval", True, False),
    ],
)
def test_first_trust_settled_canonical_unsigned_plan(
    tmp_path, monkeypatch, hours_from_now, receipt_table, phase, proposal_drift, accepted
):
    """Old unsigned delivery cannot be interpreted as an approved plan."""
    from datetime import datetime, timedelta, timezone

    approval_id = "planapproval-" + "b" * 32
    expires = (datetime.now(timezone.utc) + timedelta(hours=hours_from_now)).isoformat()
    root = tmp_path / "objectives"
    plan_dir = root / approval_id
    plan_dir.mkdir(parents=True)
    (plan_dir / "enrollment.json").write_text(json.dumps({
        "material": {"scope": {"expires_at": expires}}
    }))
    spool = tmp_path / "spool"
    for sub in ("requests", "staging"):
        (spool / sub).mkdir(parents=True, exist_ok=True)
    approval_db = tmp_path / "approvals.sqlite3"
    with __import__("sqlite3").connect(approval_db) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT);
            CREATE TABLE plan_grants(approval_id TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        steps = [{"capability_name": "release.production.native.promote", "arguments": {}}]
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (approval_id, json.dumps({"requests": steps})))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (approval_id, phase, "{}"))
        proposal_expiry = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat() if proposal_drift else expires
        db.execute("INSERT INTO plan_proposals VALUES(?,?)", (approval_id, json.dumps({
            "approval_id": approval_id, "scope": {
                "allowed_capabilities": ["release.production.native.promote"],
                "expires_at": proposal_expiry,
            },
        })))
        if receipt_table:
            db.execute("INSERT INTO " + receipt_table + " VALUES(?)", (approval_id,))
    monkeypatch.setattr(p, "SPOOL", spool)
    monkeypatch.setattr(p, "PRIVATE", root)
    monkeypatch.setattr(p, "APPROVAL_DB", approval_db)
    monkeypatch.setattr(p, "CAPABILITIES", {"release": "release.production.native.promote"})
    monkeypatch.setattr(install, "read", lambda path, *a, **kw: Path(path).read_bytes())
    records = {approval_id: {
        "status": "awaiting_step",
        "records": {
            "enrollment.json": "0" * 64,
            "delivery-claim.json": "1" * 64,
            "delivery.json": "2" * 64,
        },
    }}
    def run(*args, **kwargs):
        assert args[-1] == install.INITIAL_SETTLED_NATIVE_PROBE
        return json.dumps(records).encode()
    monkeypatch.setattr(install, "run", run)
    host = install.InitialAnchorHost(p, "c" * 40, "c" * 40)
    if accepted:
        assert host._settled(records) == records
    else:
        with pytest.raises(PermissionError, match="INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE"):
            host._settled(records)


def test_original_undelivered_probe_requires_only_exact_first_trust_enrollment(tmp_path):
    """Never manufacture delivery, approval, or a Root claim for an unsigned plan."""
    import hashlib
    import stat
    from types import SimpleNamespace

    ns = {
        "hashlib": hashlib, "stat": stat, "os": os,
        "w": SimpleNamespace(root_read=lambda file, mode, maximum:
                             file.read_bytes()),
    }
    exec(compile(install.INITIAL_UNDELIVERED_PLAN_PROBE,
                 "<undelivered-first-trust-read-only>", "exec"), ns)
    probe = ns["initial_undelivered_plan"]
    plan = tmp_path / ("planapproval-objective-" + "b" * 32)
    plan.mkdir()
    entry = plan / "enrollment.json"
    record = {
        "approval_id": plan.name,
        "provider_message_id": None,
        "material": {
            "scope": {"allowed_capabilities": ["release.approval.maintenance.refresh"]},
            "requests": [{"capability_name": "release.approval.maintenance.refresh",
                          "arguments": {
                              "action_id": "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                              "scope_schema_id": "initial-independent-anchor-admission-v1",
                              "component_id": "approval-infrastructure"}}],
        },
    }
    store = SimpleNamespace(_read=lambda file: json.loads(file.read_bytes()))
    entry.write_text(json.dumps(record))
    expected = {
        "status": "awaiting_step",
        "records": {"enrollment.json": hashlib.sha256(entry.read_bytes()).hexdigest()}}
    assert probe(store, plan) == expected
    lock = plan / "root-plan.lock"
    lock.touch(mode=0o600)
    lock.chmod(0o600)
    assert probe(store, plan) == expected
    lock.chmod(0o644)
    with pytest.raises(AssertionError):
        probe(store, plan)
    lock.unlink()
    for update in (
        {"provider_message_id": "already-delivered"},
        {"material": {**record["material"], "requests": [
            {**record["material"]["requests"][0], "arguments": {
                **record["material"]["requests"][0]["arguments"], "action_id": "FOREIGN"}}]}},
    ):
        entry.write_text(json.dumps({**record, **update}))
        with pytest.raises(AssertionError):
            probe(store, plan)
    entry.write_text(json.dumps(record))
    (plan / "claim-0.json").write_text("{}")
    assert probe(store, plan) is None
    for code in (install.INITIAL_READONLY_NATIVE_PROBE,
                 install.INITIAL_SETTLED_NATIVE_PROBE):
        compile(code, "<original-read-only-root-probe>", "exec")
        assert code.count("undelivered=initial_undelivered_plan(store,directory)") == 1


@pytest.mark.parametrize(("expiry_hours", "reason", "receipt", "allowed"), [
    (-3, "approval_delivery_ObjectiveRootRequestDenied", False, True),
    (+3, "approval_delivery_ObjectiveRootRequestDenied", False, False),
    (-3, "unrelated_error", False, False),
    (-3, "approval_delivery_ObjectiveRootRequestDenied", True, False),
])
def test_expired_undelivered_original_plan_only_unblocks_without_a_claim(
    tmp_path, monkeypatch, expiry_hours, reason, receipt, allowed
):
    """Retain a failed first delivery byte-identically; never infer Owner consent."""
    import sqlite3
    from datetime import datetime, timedelta, timezone

    approval_id = "planapproval-objective-" + "c" * 32
    expiry = (datetime.now(timezone.utc) +
              timedelta(hours=expiry_hours)).isoformat()
    root = tmp_path / "objectives"
    folder = root / approval_id
    folder.mkdir(parents=True)
    (folder / "enrollment.json").write_text(json.dumps({
        "approval_id": approval_id,
        "material": {"scope": {"expires_at": expiry}}}))
    inbox = tmp_path / "inbox"
    for sub in ("requests", "staging"):
        (inbox / sub).mkdir(parents=True, exist_ok=True)
    database = tmp_path / "approvals.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT);
            CREATE TABLE plan_grants(approval_id TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        steps = [{"capability_name": "release.approval.maintenance.refresh",
                  "arguments": {"native_profile_sha256": "a" * 64}}]
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (approval_id, json.dumps({"requests": steps})))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (approval_id, "blocked", json.dumps({"reason_code": reason})))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (approval_id, json.dumps({
                       "approval_id": approval_id, "scope": {
                           "allowed_capabilities": ["release.approval.maintenance.refresh"],
                           "expires_at": expiry}})))
        if receipt:
            db.execute("INSERT INTO approval_decision_receipts VALUES(?)",
                       (approval_id,))
    monkeypatch.setattr(p, "SPOOL", inbox)
    monkeypatch.setattr(p, "PRIVATE", root)
    monkeypatch.setattr(p, "APPROVAL_DB", database)
    monkeypatch.setattr(p, "CAPABILITIES", {
        "maintenance": "release.approval.maintenance.refresh"})
    monkeypatch.setattr(install, "read",
                        lambda file, *a, **kw: Path(file).read_bytes())
    records = {approval_id: {
        "status": "awaiting_step",
        "records": {"enrollment.json": "0" * 64}}}
    monkeypatch.setattr(install, "run",
                        lambda *a, **kw: json.dumps(records).encode())
    host = install.InitialAnchorHost(p, "d" * 40, "d" * 40)
    if allowed:
        assert host._settled(records) == records
    else:
        with pytest.raises(PermissionError,
                           match="INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE"):
            host._settled(records)


@pytest.mark.parametrize("change,accepted", [
    ("valid", True), ("unexpired", False), ("native_claim", False),
    ("wrong_signature", False), ("wrong_owner", False),
    ("wrong_challenge", False), ("wrong_evidence", False),
])
def test_original_signed_unclaimed_expiry_requires_verified_gateway_and_no_claim(
    tmp_path, monkeypatch, capsys, change, accepted
):
    """The actual isolated probe treats only an expired signed, unclaimed card as history."""
    import hashlib
    import types
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import tools
    from tools.pmv4_teams_objective_admission import canonical

    approval_id = "planapproval-objective-" + "b" * 32
    folder = tmp_path / approval_id
    folder.mkdir()
    now = datetime.now(timezone.utc)
    expiry = now + timedelta(minutes=5) if change == "unexpired" else now - timedelta(minutes=5)
    issued = expiry - timedelta(minutes=6)
    verified = issued + timedelta(seconds=10)
    enrolled = {
        "approval_id": approval_id, "plan_fingerprint": "a" * 64,
        "staged_at": (issued - timedelta(minutes=1)).isoformat(),
        "card_instance_challenge": "challenge", "provider_message_id": "provider-msg",
        "material": {"scope": {"expires_at": expiry.isoformat()}, "requests": []},
    }
    signed = {
        "kind": "conversation.turn", "channel": "msteams",
        "issued_at": issued.isoformat(), "expires_at": (issued + timedelta(minutes=2)).isoformat(),
        "message_id": "response-msg", "signature": "sig",
        "transport_identity": {"microsoft_tenant_id": "tenant",
                               "microsoft_object_id": "owner" if change != "wrong_owner" else "foreign",
                               "authentication_assurance": "botframework-authenticated"},
        "interaction": {"kind": "approval.submit", "decision": "approve",
                        "approval_id": approval_id, "channel_response_id": "response-msg",
                        "callback_reply_to_id": "provider-msg",
                        "selections": {"card_challenge": "challenge" if change != "wrong_challenge" else "wrong"}},
    }
    if change == "wrong_signature":
        signed["signature"] = "tampered"
    evidence = hashlib.sha256(canonical({k: v for k, v in signed.items()
                                          if k != "signature"})).hexdigest()
    if change == "wrong_evidence":
        evidence = "0" * 64
    for name, obj in {
        "enrollment.json": enrolled, "delivery.json": {},
        "delivery-claim.json": {}, "verified-decision.json": {
            "signed_envelope": signed, "plan_fingerprint": enrolled["plan_fingerprint"],
            "evidence_sha256": evidence, "verified_at": verified.isoformat()},
    }.items():
        (folder / name).write_text(json.dumps(obj))
    (folder / "root-plan.lock").write_text("")
    if change == "native_claim":
        (folder / "claim-0.json").write_text("{}")

    class FakeStore:
        def __init__(self):
            self.root = tmp_path
        def _plan(self, value):
            assert value == approval_id
            return folder
        def _enrollment(self, path):
            return json.loads((path / "enrollment.json").read_text())
        def _read(self, path):
            return json.loads(path.read_text())
        def status(self, *, approval_id):
            return {"state": "awaiting_step"}
    def authenticate(envelope):
        if envelope.get("signature") != "sig":
            raise ValueError("invalid signed gateway")
        return "original-gateway"
    config = {"tenant_id": "tenant", "owner_oid": "owner"}
    worker = SimpleNamespace(
        CONFIG=tmp_path / "worker-config.json",
        root_read=lambda path, *args, **kwargs: (
            json.dumps(config).encode() if path == tmp_path / "worker-config.json"
            else Path(path).read_bytes()),
        verify_code_closure=lambda cfg: {},
        gateway_verifier=lambda cfg, files: (
            SimpleNamespace(authenticate=authenticate), frozenset({"original-gateway"})),
    )
    monkeypatch.setattr(tools, "owner_objective_root_worker", worker, raising=False)
    monkeypatch.setitem(sys.modules, "tools.owner_objective_root_worker", worker)
    store_module = types.ModuleType("tools.pmv4_teams_objective_store")
    store_module.RootObjectiveStore = FakeStore
    monkeypatch.setitem(sys.modules, store_module.__name__, store_module)
    probe = compile(install.INITIAL_SETTLED_NATIVE_PROBE, "<signed-root-probe>", "exec")
    if accepted:
        exec(probe, {})
        got = json.loads(capsys.readouterr().out)
        assert got[approval_id]["status"] == "awaiting_step"
        assert "verified-decision.json" in got[approval_id]["records"]
        return
    with pytest.raises((AssertionError, ValueError)):
        exec(probe, {})


@pytest.mark.parametrize("change,accepted", [
    ("valid", True), ("missing_receipt", False), ("wrong_receipt_hash", False),
    ("wrong_grant_scope", False), ("missing_grant", False),
    ("native_claim", False), ("native_result", False),
    ("unexpired", False), ("wrong_phase", False), ("wrong_reason", False),
    ("blocked_signed_validation_error", True),
    ("blocked_wrong_validation_reason", False),
    ("blocked_missing_receipt", False), ("blocked_native_claim", False),
    ("valid_receipt", True), ("receipt_wrong_envelope", False),
    ("receipt_foreign_id", False), ("receipt_extra_field", False),
    ("receipt_wrong_step", False), ("receipt_third_packet", False),
    ("receipt_unexpired", False), ("receipt_native_claim", False),
    ("valid_prepare_receipt", True), ("prepare_wrong_rollback", False),
    ("prepare_third_packet", False),
    ("own_signed_execute", True), ("own_signed_wrong_envelope", False),
    ("own_signed_wrong_scope", False), ("own_signed_extra_field", False),
    ("own_signed_missing_receipt", False), ("own_signed_native_claim", False),
    ("own_signed_wrong_phase", False), ("own_signed_expired", False),
    ("own_signed_no_packet", False),
])
def test_expired_signed_unclaimed_plan_matches_original_canonical_decision_only(
    tmp_path, monkeypatch, change, accepted
):
    """A stale signed vote is preserved but never converted to authority or a native result."""
    import sqlite3
    from datetime import datetime, timedelta, timezone

    aid = "planapproval-objective-" + "c" * 32
    now = datetime.now(timezone.utc)
    own_signed = change.startswith("own_signed_")
    cutoff = (now + timedelta(minutes=8) if change in ("unexpired", "receipt_unexpired")
              or own_signed and change != "own_signed_expired"
              else now - timedelta(minutes=8))
    signed_at = cutoff - timedelta(minutes=3)
    scope = {"expires_at": cutoff.isoformat(),
             "allowed_capabilities": ["release.approval.maintenance.refresh"]}
    signed_proof = {"evidence_sha256": "e" * 64, "plan_fingerprint": "f" * 64,
                    "signed_envelope": {"message_id": "signed-original"}}
    arguments = ({"action_id": p.INITIAL_ANCHOR_ACTION,
                  "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
                  "component_id": "approval-infrastructure",
                  "candidate_sha": "d" * 40, "rollback_sha": "b" * 40,
                  "scope_sha256": ("0" if change == "own_signed_wrong_scope" else "a") * 64,
                  "manifest_sha256": "e" * 64} if own_signed else {})
    material = {"requests": [{"capability_name": "release.approval.maintenance.refresh",
                              "capability_version": "1.0.0", "arguments": arguments}]}
    root = tmp_path / "root"
    folder = root / aid
    folder.mkdir(parents=True)
    (folder / "enrollment.json").write_text(json.dumps({
        "approval_id": aid, "plan_fingerprint": "f" * 64,
        "material": {**material, "scope": scope}}))
    (folder / "verified-decision.json").write_text(json.dumps(signed_proof))
    for name in ("delivery.json", "delivery-claim.json"):
        (folder / name).write_text("{}")

    spool = tmp_path / "spool"
    for sub in ("requests", "staging"):
        (spool / sub).mkdir(parents=True)
    database = tmp_path / "approvals.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT);
            CREATE TABLE plan_grants(plan_id TEXT,approval_id TEXT,approver TEXT,
                                     fingerprint TEXT,scope_json TEXT,decided_at TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (aid, json.dumps(material)))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (aid, "running" if own_signed and change != "own_signed_wrong_phase"
                         else "blocked" if change == "wrong_phase" or
                         change.startswith("blocked_") else "indeterminate",
                    json.dumps({"reason_code":
                        None if own_signed else
                        "decision_validation_OperationalError"
                        if change in ("blocked_signed_validation_error",
                                      "blocked_missing_receipt",
                                      "blocked_native_claim")
                        else "foreign" if change in ("wrong_reason",
                                                      "blocked_wrong_validation_reason")
                        else "native_verified_receipt_pending"})))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (aid, json.dumps({"approval_id": aid, "scope": scope})))
        receipt = {"approval_id": aid, "decision": "approve", "channel": "microsoft_teams",
                   "authentication_evidence_hash": (
                       "0" * 64 if change == "wrong_receipt_hash" else "e" * 64),
                   "channel_response_id": "signed-original", "approver_identity_id": "owner",
                   "decided_at": signed_at.isoformat()}
        if change not in ("missing_receipt", "blocked_missing_receipt",
                          "own_signed_missing_receipt"):
            db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                       (aid, json.dumps(receipt)))
        if change != "missing_grant":
            chosen = {**scope, "expires_at": (cutoff + timedelta(days=1)).isoformat()
                      } if change == "wrong_grant_scope" else scope
            db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
                       ("plan-" + aid, aid, "owner", "f" * 64,
                        json.dumps(chosen), signed_at.isoformat()))
        if change in ("native_claim", "receipt_native_claim", "blocked_native_claim",
                      "own_signed_native_claim"):
            db.execute("INSERT INTO approval_continuation_claims VALUES(?)", (aid,))
        if change == "native_result":
            db.execute("INSERT INTO universal_plan_step_results VALUES(?)", (aid,))
    monkeypatch.setattr(p, "SPOOL", spool)
    monkeypatch.setattr(p, "PRIVATE", root)
    monkeypatch.setattr(p, "APPROVAL_DB", database)
    monkeypatch.setattr(p, "CAPABILITIES", {
        "maintenance": "release.approval.maintenance.refresh"})
    monkeypatch.setattr(install, "read",
                        lambda path, *args, **kwargs: Path(path).read_bytes())
    recorded = {aid: {"status": "awaiting_step",
                      "records": {name: "a" * 64 for name in (
                          "enrollment.json", "delivery-claim.json",
                          "delivery.json", "verified-decision.json")}}}
    monkeypatch.setattr(install, "run", lambda *a, **kw: json.dumps(recorded).encode())
    host = install.InitialAnchorHost(p, "d" * 40, "d" * 40)
    if own_signed:
        review_offer = tmp_path / "initial-offer.json"
        review_offer.write_text(json.dumps({
            "action_id": p.INITIAL_ANCHOR_ACTION,
            "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
            "candidate_sha": "d" * 40, "reviewed_sha": "d" * 40,
            "rollback_sha": "b" * 40, "scope_sha256": "a" * 64,
            "manifest_sha256": "e" * 64}))
        monkeypatch.setattr(p, "INITIAL_ANCHOR_OFFER", review_offer)
        host._native_teams_review = True
        host._initial_lock = object()
        if change != "own_signed_no_packet":
            import hashlib
            packet = {"schema_version": "1.0", "operation": "execute",
                      "approval_id": aid, "step_index": 0,
                      "signed_envelope": ({"message_id": "altered"}
                          if change == "own_signed_wrong_envelope"
                          else signed_proof["signed_envelope"]),
                      "observation_id": "e" * 32}
            if change == "own_signed_extra_field":
                packet["foreign"] = True
            raw = json.dumps(packet, sort_keys=True).encode()
            (spool / "requests" / (hashlib.sha256(raw).hexdigest() + ".json")).write_bytes(raw)
    if change in ("valid_receipt", "valid_prepare_receipt",
                  "prepare_wrong_rollback", "prepare_third_packet") or change.startswith("receipt_"):
        import hashlib
        host._native_teams_review = True
        preparing = change in ("valid_prepare_receipt", "prepare_wrong_rollback",
                               "prepare_third_packet")
        host._initial_review_rollback = "b" * 40 if preparing else None
        def queued(msg):
            raw = json.dumps(msg, sort_keys=True).encode()
            path = spool / "requests" / (hashlib.sha256(raw).hexdigest() + ".json")
            path.write_bytes(raw)
        if preparing:
            queued({"schema_version": "1.0", "operation": "prepare",
                    "component_id": "approval-infrastructure",
                    "candidate_sha": "d" * 40, "reviewed_sha": "d" * 40,
                    "rollback_sha": "a" * 40 if change == "prepare_wrong_rollback" else "b" * 40,
                    "action_id": p.INITIAL_ANCHOR_ACTION,
                    "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
                    "observation_id": "a" * 32})
        else:
            queued({"schema_version": "1.0", "operation": "review",
                    "component_id": "approval-infrastructure",
                    "observation_id": "a" * 32})
        older = {"schema_version": "1.0", "operation": "receipt",
                 "approval_id": aid, "step_index": 0,
                 "signed_envelope": signed_proof["signed_envelope"],
                 "observation_id": "b" * 32}
        if change == "receipt_wrong_envelope":
            older["signed_envelope"] = {"message_id": "foreign"}
        if change == "receipt_foreign_id":
            older["approval_id"] = "planapproval-objective-" + "d" * 32
        if change == "receipt_extra_field":
            older["unauthorized"] = True
        if change == "receipt_wrong_step":
            older["step_index"] = 1
        queued(older)
        if change in ("receipt_third_packet", "prepare_third_packet"):
            queued({"schema_version": "1.0", "operation": "review",
                    "component_id": "approval-infrastructure",
                    "observation_id": "c" * 32})
    if accepted:
        assert host._settled(recorded) == recorded
        if own_signed:
            other = {"status": "verified", "records": {"original.json": "a" * 64}}
            result = host._native_before_own_delivery({
                "retained_plans": {**recorded, "independent": other}})
            assert result["retained_plans"] == {"independent": other}
            assert host._initial_own_signed_id == aid
        return
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY|INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE|INITIAL_EXPIRED_SIGNED_UNCLAIMED_PROOF"):
        host._settled(recorded)


@pytest.mark.parametrize("change,allowed", [
    ("valid", True), ("missing_receipt", False), ("wrong_receipt_hash", False),
    ("wrong_grant", False), ("already_completed", False),
    ("wrong_state", False), ("foreign_queue", False),
])
def test_bootstrap_original_claim_requires_exact_signed_canonical_counterpart(
    tmp_path, monkeypatch, change, allowed
):
    """Even after Root claim, only the already signed and uncompleted original is isolated."""
    import sqlite3
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    expiration = (now + timedelta(minutes=5)).isoformat()
    approved = (now - timedelta(minutes=1)).isoformat()
    aid = "planapproval-objective-" + "7" * 32
    scope_digest = "a" * 64
    manifest_digest = "b" * 64
    req = {"capability_name": "release.approval.maintenance.refresh",
           "arguments": {"scope_sha256": scope_digest,
                         "manifest_sha256": manifest_digest}}
    root = tmp_path / "root"
    folder = root / aid
    folder.mkdir(parents=True)
    retained = {"evidence_sha256": "e" * 64,
                "plan_fingerprint": "f" * 64,
                "signed_envelope": {"message_id": "signed"}}
    (folder / "verified-decision.json").write_text(json.dumps(retained))
    spool = tmp_path / "spool"
    for part in ("requests", "staging"):
        (spool / part).mkdir(parents=True)
    if change == "foreign_queue":
        (spool / "requests" / "foreign.json").write_text("{}")
    dbpath = tmp_path / "canonical.sqlite3"
    policy_scope = {"expires_at": expiration,
                    "allowed_capabilities": ["release.approval.maintenance.refresh"]}
    with sqlite3.connect(dbpath) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT);
            CREATE TABLE plan_grants(plan_id TEXT,approval_id TEXT,approver TEXT,
                                     fingerprint TEXT,scope_json TEXT,decided_at TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (aid,json.dumps({"requests": [req]})))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (aid, "blocked" if change == "wrong_state" else "indeterminate",
                    json.dumps({"reason_code": "native_readback_required"})))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (aid,json.dumps({"approval_id":aid,"scope":policy_scope})))
        receipt = {"approval_id":aid,"decision":"approve","channel":"microsoft_teams",
                   "authentication_evidence_hash":
                       ("0" * 64 if change == "wrong_receipt_hash" else "e" * 64),
                   "channel_response_id":"signed","approver_identity_id":"owner",
                   "decided_at":approved}
        if change != "missing_receipt":
            db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                       (aid,json.dumps(receipt)))
        db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
                   ("plan-"+aid,aid,"owner","f"*64,
                    json.dumps({**policy_scope,
                                "expires_at": (now + timedelta(days=1)).isoformat()}
                               if change == "wrong_grant" else policy_scope),
                    approved))
        if change == "already_completed":
            db.execute("INSERT INTO universal_plan_step_results VALUES(?)",(aid,))
    monkeypatch.setattr(p,"PRIVATE",root)
    monkeypatch.setattr(p,"APPROVAL_DB",dbpath)
    monkeypatch.setattr(p,"SPOOL",spool)
    monkeypatch.setattr(p,"CAPABILITIES",{
        "maintenance":"release.approval.maintenance.refresh"})
    monkeypatch.setattr(install,"read",
                        lambda path,*args,**kwargs:Path(path).read_bytes())
    monkeypatch.setattr(install,"run",lambda *args,**kwargs:b"{}")
    host=install.InitialAnchorHost(p,"d"*40,"d"*40)
    host._initial_root_claim={
        "reference":{"approval_id":aid},
        "scope_sha256":scope_digest,"manifest_sha256":manifest_digest}
    host._initial_root_claim_record={
        "status":"indeterminate",
        "records":{key:"f"*64 for key in
                   ("enrollment.json","delivery-claim.json","delivery.json",
                    "verified-decision.json","claim-0.json")}}
    if allowed:
        assert host._settled({}) == {}
    else:
        with pytest.raises((PermissionError,FileNotFoundError)):
            host._settled({})


@pytest.mark.parametrize("change,allowed", [
    ("valid",True),("wrong_manifest",False),
    ("wrong_ref",False),("terminal",False),("no_claim",False),
    ("wrong_phase",False),
])
def test_bootstrap_readonly_probe_excludes_only_authenticated_original_claim(
    tmp_path, monkeypatch, capsys, change, allowed
):
    """The independently pinned claim verifier runs before excluding one original Root plan."""
    import types
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    import tools

    aid="planapproval-objective-"+"8"*32
    scope="a"*64
    manifest="b"*64
    ref={"approval_id":aid,"claim_id":"c"*64}
    original={"reference":ref,"scope_sha256":scope,"manifest_sha256":manifest}
    folder=tmp_path/aid
    folder.mkdir()
    enrollment={"material":{"requests":[{"capability_name":"release.approval.maintenance.refresh",
        "capability_version":"1.0.0","arguments":{
            "scope_sha256":scope,"manifest_sha256":manifest,
            "action_id":"ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
            "scope_schema_id":"initial-independent-anchor-admission-v1"}}]}}
    (folder/"enrollment.json").write_text(json.dumps(enrollment))
    (folder/"verified-decision.json").write_text(
        json.dumps({"signed_envelope":{"message_id":"signed"}}))
    for name in ("delivery.json","delivery-claim.json","claim-0.json"):
        (folder/name).write_text("{}")
    (folder/"root-plan.lock").write_text("")
    class FakeStore:
        def __init__(self):
            self.root=tmp_path
        def _plan(self,name):
            assert name==aid
            return folder
        def _enrollment(self,path):
            return enrollment
        def status(self,*,approval_id):
            assert approval_id==aid
            return {"state":"blocked" if change=="wrong_phase" else "indeterminate"}
        def _read(self,path):
            return json.loads(path.read_text())
        def historical_native_claim(self,**kw):
            assert kw["approval_id"]==aid
            if change=="no_claim":
                raise FileNotFoundError("Root claim absent")
            args=dict(enrollment["material"]["requests"][0]["arguments"])
            if change=="wrong_manifest":
                args["manifest_sha256"]="0"*64
            claim={"step_material":{
                "capability_name":"release.approval.maintenance.refresh",
                "capability_version":"1.0.0","arguments":args}}
            return claim, ({"status":"verified"} if change=="terminal" else None)
    worker=SimpleNamespace(
        CONFIG=tmp_path/"cfg.json",
        root_read=lambda path,*args,**kwargs:(
            json.dumps({"scope":"fixed"}).encode() if path==tmp_path/"cfg.json"
            else Path(path).read_bytes()),
        verify_code_closure=lambda cfg:{},
        gateway_verifier=lambda cfg,files:(object(),frozenset({"root-signer"})))
    monkeypatch.setattr(tools,"owner_objective_root_worker",worker,raising=False)
    monkeypatch.setitem(sys.modules,"tools.owner_objective_root_worker",worker)
    store_module=types.ModuleType("tools.pmv4_teams_objective_store")
    store_module.RootObjectiveStore=FakeStore
    monkeypatch.setitem(sys.modules,store_module.__name__,store_module)
    from tools import scoped_backport_coordinated as co
    monkeypatch.setattr(co,"teams_reference",
                        lambda *a,**kw:(
                            dict(ref,claim_id="foreign") if change=="wrong_ref" else ref))
    monkeypatch.setattr(sys,"argv",["probe",json.dumps(original)])
    code=compile(install.INITIAL_SETTLED_NATIVE_PROBE,"<signed-root-probe>","exec")
    if allowed:
        exec(code,{})
        assert json.loads(capsys.readouterr().out)=={}
    else:
        with pytest.raises((AssertionError,FileNotFoundError)):
            exec(code,{})
