"""Cold sealed-source admission and durable immutable record boundaries."""
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p
from test_owner_objective_initial_anchor_host import initial_host  # noqa: F401
from test_pmv4_teams_objective_admission import case as gateway_case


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
    # In the actual first delivery, stage() has written enrollment.json but
    # status() has not created root-plan.lock. The early legacy assumption
    # must never reject this exact, unsigned single-file state first.
    first = install.INITIAL_READONLY_NATIVE_PROBE
    single_file = first.index("    if names == {'enrollment.json'}:\n")
    first_check = first.index("        undelivered=initial_undelivered_plan(store,directory)\n")
    legacy_check = first.index("    if 'delivery.json' not in names:\n")
    assert single_file < first_check < legacy_check
    assert first.count("    if names == {'enrollment.json'}:\n") == 1
    assert first.count("    if 'delivery.json' not in names:\n") == 1
    assert install.REFRESH_PROBE.index("    if 'delivery.json' not in names:\n") < (
        install.REFRESH_PROBE.index("    enrollment=store._enrollment(directory)\n"))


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
    ("delivery_reply_changed", False), ("delivery_fingerprint_changed", False),
    ("own_active", True), ("own_active_wrong_marker", False),
    ("own_active_bad_signature", False), ("own_active_claim", False),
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
    expiry = now + timedelta(minutes=5) if change == "unexpired" or change.startswith("own_active") else now - timedelta(minutes=5)
    issued = expiry - timedelta(minutes=6)
    verified = issued + timedelta(seconds=10)
    enrolled = {
        "approval_id": approval_id, "plan_fingerprint": "a" * 64,
        "staged_at": (issued - timedelta(minutes=1)).isoformat(),
        "card_instance_challenge": "challenge", "provider_message_id": None,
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
    if change in ("wrong_signature","own_active_bad_signature"):
        signed["signature"] = "tampered"
    evidence = hashlib.sha256(canonical({k: v for k, v in signed.items()
                                          if k != "signature"})).hexdigest()
    if change == "wrong_evidence":
        evidence = "0" * 64
    originals = {
        "enrollment.json": enrolled,
        "delivery.json": {"plan_fingerprint": enrolled["plan_fingerprint"],
                          "provider_message_id": "provider-msg"},
        "delivery-claim.json": {"plan_fingerprint": enrolled["plan_fingerprint"]},
        "verified-decision.json": {
            "signed_envelope": signed, "plan_fingerprint": enrolled["plan_fingerprint"],
            "evidence_sha256": evidence, "verified_at": verified.isoformat()},
    }
    if change == "delivery_reply_changed":
        originals["delivery.json"]["provider_message_id"] = "foreign-delivery"
    elif change == "delivery_fingerprint_changed":
        originals["delivery.json"]["plan_fingerprint"] = "foreign-plan"
    for name, obj in originals.items():
        (folder / name).write_text(json.dumps(obj))
    (folder / "root-plan.lock").write_text("")
    if change in ("native_claim","own_active_claim"):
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
    if change.startswith("own_active"):
        monkeypatch.setattr(sys,"argv",["firsttrust-probe",
            "native-own:"+(approval_id if change!="own_active_wrong_marker"
                else "planapproval-objective-"+"c"*32)])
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
    ("own_active", True), ("own_active_no_marker", False),
    ("own_active_bad_scope", False), ("own_active_wrong_envelope", False),
    ("own_active_extra_field", False),
    ("own_active_claim", False), ("own_active_missing_grant", False),
    ("own_active_foreign_packet", False), ("own_active_expired", False),
    ("own_active_wrong_state", False),
    ("own_active_retry", True), ("own_active_retry_readback", True),
    ("own_active_retry_wrong_reason", False), ("own_active_retry_missing_reason", False),
    ("own_active_retry_wrong_execution", False), ("own_active_retry_completed", False),
    ("own_active_retry_expired", False), ("own_active_retry_foreign_packet", False),
    ("own_active_retry_no_marker", False), ("own_active_retry_bad_scope", False),
    ("own_active_retry_claim", False), ("own_active_retry_missing_grant", False),
    ("own_active_retry_result", False), ("own_active_retry_root_claim", False),
    ("valid_prepare_receipt", True), ("prepare_wrong_rollback", False),
    ("prepare_third_packet", False),
])
def test_expired_signed_unclaimed_plan_matches_original_canonical_decision_only(
    tmp_path, monkeypatch, change, accepted
):
    """A stale signed vote is preserved but never converted to authority or a native result."""
    import sqlite3
    from datetime import datetime, timedelta, timezone

    aid = "planapproval-objective-" + "c" * 32
    now = datetime.now(timezone.utc)
    own_case = change.startswith("own_active")
    retry_case = change.startswith("own_active_retry")
    cutoff = now + timedelta(minutes=8) if change in ("unexpired", "receipt_unexpired") or (
        own_case and not change.endswith("_expired")) else now - timedelta(minutes=8)
    signed_at = min(now-timedelta(minutes=1),cutoff-timedelta(minutes=3))
    scope = {"expires_at": cutoff.isoformat(),
             "allowed_capabilities": ["release.approval.maintenance.refresh"]}
    signed_proof = {"evidence_sha256": "e" * 64, "plan_fingerprint": "f" * 64,
                    "signed_envelope": {"message_id": "signed-original"}}
    root = tmp_path / "root"
    folder = root / aid
    folder.mkdir(parents=True)
    args = ({"scope_sha256":"s"*64,"action_id":p.INITIAL_ANCHOR_ACTION,
             "scope_schema_id":p.INITIAL_ANCHOR_SCHEMA} if own_case else {})
    steps = [{"capability_name":"release.approval.maintenance.refresh",
              "arguments":args}]
    (folder / "enrollment.json").write_text(json.dumps({
        "approval_id": aid, "plan_fingerprint": "f" * 64,
        "material": {"scope": scope,"requests":steps}}))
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
        material = {"requests": steps}
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (aid, json.dumps(material)))
        phase = ("running" if own_case and change != "own_active_wrong_state"
                 else "blocked" if change == "wrong_phase" or
                 change.startswith("blocked_") else "indeterminate")
        detail = {**({"completed_steps":0,"current_execution_id":aid+"-0"}
                     if own_case else {}), "reason_code":
            "decision_validation_OperationalError"
            if change in ("blocked_signed_validation_error",
                          "blocked_missing_receipt", "blocked_native_claim")
            else "foreign" if change in ("wrong_reason", "blocked_wrong_validation_reason")
            else "native_verified_receipt_pending"}
        if retry_case:
            phase = "indeterminate"
            detail["reason_code"] = "native_readback_ObjectiveRootRequestDenied"
            if change == "own_active_retry_wrong_reason":
                detail["reason_code"] = "native_readback_ProviderOutcomeIndeterminate"
            if change == "own_active_retry_missing_reason":
                del detail["reason_code"]
            if change == "own_active_retry_wrong_execution":
                detail["current_execution_id"] = aid + "-1"
            if change == "own_active_retry_completed":
                detail["completed_steps"] = 1
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (aid, phase, json.dumps(detail)))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (aid, json.dumps({"approval_id": aid, "scope": scope})))
        receipt = {"approval_id": aid, "decision": "approve", "channel": "microsoft_teams",
                   "authentication_evidence_hash": (
                       "0" * 64 if change == "wrong_receipt_hash" else "e" * 64),
                   "channel_response_id": "signed-original", "approver_identity_id": "owner",
                   "decided_at": signed_at.isoformat()}
        if change not in ("missing_receipt", "blocked_missing_receipt"):
            db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                       (aid, json.dumps(receipt)))
        if change not in ("missing_grant","own_active_missing_grant", "own_active_retry_missing_grant"):
            chosen = {**scope, "expires_at": (cutoff + timedelta(days=1)).isoformat()
                      } if change == "wrong_grant_scope" else scope
            db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
                       ("plan-" + aid, aid, "owner", "f" * 64,
                        json.dumps(chosen), signed_at.isoformat()))
        if change in ("native_claim", "receipt_native_claim", "blocked_native_claim",
                      "own_active_claim", "own_active_retry_claim"):
            db.execute("INSERT INTO approval_continuation_claims VALUES(?)", (aid,))
        if change in ("native_result", "own_active_retry_result"):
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
    if change == "own_active_retry_root_claim":
        (folder / "claim-0.json").write_text("{}")
        recorded[aid]["records"]["claim-0.json"] = "a" * 64
    original_files = {file.name: file.read_bytes() for file in folder.iterdir()}
    monkeypatch.setattr(install, "run", lambda *a, **kw: json.dumps(recorded).encode())
    host = install.InitialAnchorHost(p, "d" * 40, "d" * 40)
    if own_case:
        import hashlib
        host._native_teams_review=True
        host._initial_lock=object()
        host._initial_preflight_own_id=(None if change in ("own_active_no_marker", "own_active_retry_no_marker") else aid)
        host._initial_preflight_scope=("wrong" if change in ("own_active_bad_scope", "own_active_retry_bad_scope") else "s"*64)
        packet={"schema_version":"1.0","operation":"execute","approval_id":aid,
                "step_index":0,"signed_envelope":signed_proof["signed_envelope"],
                "observation_id":"a"*32}
        if change == "own_active_retry_readback":
            packet["operation"] = "readback"
        if change=="own_active_wrong_envelope":
            packet["signed_envelope"]={"message_id":"forged"}
        if change in ("own_active_foreign_packet", "own_active_retry_foreign_packet"):
            packet["approval_id"]="planapproval-objective-"+"d"*32
        if change=="own_active_extra_field":
            packet["unreviewed_argument"]="not_authorized"
        raw=json.dumps(packet,sort_keys=True).encode()
        (spool/"requests"/(hashlib.sha256(raw).hexdigest()+".json")).write_bytes(raw)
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
        if own_case:
            assert host._native_before_own_delivery(
                {"retained_plans":recorded})["retained_plans"] == {}
        assert {file.name: file.read_bytes() for file in folder.iterdir()} == original_files
        return
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY|INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE|INITIAL_EXPIRED_SIGNED_UNCLAIMED_PROOF|INITIAL_OWN_SIGNED_EXACT_SCOPE"):
        host._settled(recorded)
    assert {file.name: file.read_bytes() for file in folder.iterdir()} == original_files


@pytest.mark.parametrize(
    "own,cgroup,expected",
    [
        (True, True, True),
        (False, True, False),
        (True, False, False),
    ],
)
def test_original_signed_self_readonly_lock_never_bypasses_foreign_or_outside_service(
    tmp_path, monkeypatch, own, cgroup, expected
):
    """Only the exact own plan under the original systemd Root executor may
    read signed metadata when the parent already holds its exclusive lock.
    No file is created or modified."""
    import fcntl
    import stat
    import types
    import sys
    from pathlib import Path
    from contextlib import contextmanager
    from tools.pmv4_teams_objective_store import RootObjectiveStore

    own_id = "planapproval-objective-" + "a" * 32
    other_id = "planapproval-objective-" + "b" * 32
    selected = own_id if own else other_id
    directory = tmp_path / selected
    directory.mkdir()
    lock = directory / "root-plan.lock"
    lock.touch(mode=0o600)
    before = lock.stat()
    real_open = os.open
    real_fstat = os.fstat

    def pinned_fstat(fd):
        info = real_fstat(fd)
        return types.SimpleNamespace(st_mode=info.st_mode, st_uid=0,
                                     st_gid=0, st_nlink=1)

    def busy_lock(fd, flags):
        assert flags == fcntl.LOCK_SH | fcntl.LOCK_NB
        raise BlockingIOError("parent retains original plan lock")

    fake_os = types.SimpleNamespace(
        open=real_open, close=os.close, fdopen=os.fdopen, fstat=pinned_fstat,
        O_RDONLY=os.O_RDONLY, O_NOFOLLOW=os.O_NOFOLLOW,
        O_NONBLOCK=os.O_NONBLOCK, geteuid=lambda: 0)
    fake_fcntl = types.SimpleNamespace(
        flock=busy_lock, LOCK_SH=fcntl.LOCK_SH, LOCK_NB=fcntl.LOCK_NB)
    cls_source = install.INITIAL_READONLY_ROOT_STORE_CLASS

    class FakePath:
        def __init__(self, value):
            assert value == "/proc/self/cgroup"
        def read_text(self):
            return ("0::/system.slice/jason-owner-objective-executor.service"
                    if cgroup else "0::/system.slice/unrelated.service")

    name = "native-own:" + own_id
    monkeypatch.setattr(sys, "argv", ["-c", name])
    namespace = dict(RootObjectiveStore=RootObjectiveStore,
                     os=fake_os, fcntl=fake_fcntl, stat=stat,
                     Path=FakePath, contextmanager=contextmanager)
    exec(compile(cls_source, "root-readonly-locked-self", "exec"), namespace)
    store = object.__new__(namespace["ReadOnlyStore"])
    if expected:
        with store._locked(directory):
            assert lock.exists()
    else:
        with pytest.raises((BlockingIOError, AssertionError)):
            with store._locked(directory):
                pass
    after = lock.stat()
    assert (before.st_size, before.st_mtime_ns, before.st_ino) == (
        after.st_size, after.st_mtime_ns, after.st_ino)


def _read_fixed_bootstrap_teams_fixture(path, *args, **kwargs):
    if path == Path("/etc/jason-owner-release/normal-release-policy/deployment.json"):
        assert args == (0, 0o644) and kwargs == {"maximum": 4096}
        return b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}'
    return Path(path).read_bytes()


@pytest.mark.parametrize("policy,permitted", [
    ({"schema_version":"1.0", "production_freeze":False,
      "release_approval_channel":"legacy_oauth_owner"}, True),
    ({"schema_version":"1.0", "production_freeze":True,
      "release_approval_channel":"legacy_oauth_owner"}, False),
    ({"schema_version":"1.0", "production_freeze":False,
      "release_approval_channel":"unknown"}, False),
    ({"schema_version":"1.0", "production_freeze":False,
      "release_approval_channel":"legacy_oauth_owner", "extra":True}, False),
])
def test_fixed_bootstrap_oauth_review_preserves_all_original_claims(
    tmp_path, monkeypatch, policy, permitted
):
    """The selected OAuth channel must not demand or exclude a new Teams claim."""
    import importlib.util
    from types import SimpleNamespace

    source = "d" * 40
    offer_path = tmp_path / "offer.json"
    offer_path.write_text(json.dumps({
        "action_id": p.INITIAL_ANCHOR_ACTION,
        "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
        "candidate_sha": source, "reviewed_sha": source,
    }))
    policy_path = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")

    def read(path, uid, mode, maximum=None):
        if path == policy_path:
            assert (uid, mode, maximum) == (0, 0o644, 4096)
            return json.dumps(policy).encode()
        assert path == offer_path and (uid, mode) == (0, 0o444)
        return path.read_bytes()

    monkeypatch.setattr(install, "read", read)
    monkeypatch.setattr(sys, "argv", [
        "/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py"])
    monkeypatch.setattr(install.os, "geteuid", lambda: 0)
    monkeypatch.setattr(importlib.util, "spec_from_file_location",
                        lambda *a, **kw: pytest.fail("OAuth attempted Teams-only review"))
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(
        INITIAL_ANCHOR_OFFER=offer_path,
        INITIAL_ANCHOR_OFFER_MAX_BYTES=10000,
        INITIAL_ANCHOR_ACTION=p.INITIAL_ANCHOR_ACTION,
        INITIAL_ANCHOR_SCHEMA=p.INITIAL_ANCHOR_SCHEMA,
        ANCHOR=tmp_path / "pinned-original-anchor",
    )
    host.candidate = host.reviewed = source
    if not permitted:
        with pytest.raises(PermissionError, match="INITIAL_FIXED_BOOTSTRAP_CHANNEL"):
            host._detect_fixed_bootstrap_claim({})
        return
    host._detect_fixed_bootstrap_claim({})
    assert getattr(host, "_initial_root_claim", None) is None
    retained = {"retained_plans": {"historical": {"status": "indeterminate"}}}
    assert host._native_before_own_delivery(retained) == retained


@pytest.mark.parametrize(
    "case,expected",
    [
        ("original_signed_claim", True),
        ("native_readback_indeterminate", True),
        ("native_readback_root_executor_pending", True),
        ("independent_handoff_pending", True),
        ("canonical_missing", False),
        ("canonical_scope_changed", False),
        ("canonical_step_changed", False),
        ("native_readback_other_denial", "guard"),
        ("pending_reason_missing_claim", False),
        ("pending_reason_foreign_scope", False),
        ("pending_reason_wrong_state", False),
        ("pending_reason_wrong_execution", "guard"),
        ("missing_claim", False),
        ("foreign_scope", False),
        ("not_indeterminate", False),
        ("rejected_signed_claim", None),
    ],
)
def test_existing_immutable_bootstrap_discovers_only_original_root_claim(
    tmp_path, monkeypatch, case, expected
):
    """The unmodified pinned bootstrap needs no new entrypoint. It may only
    discover a signed, already-claimed exact first-trust plan for readback."""
    import importlib.util
    import sqlite3
    import sys
    from types import SimpleNamespace
    from tools import scoped_backport_coordinated as coordinated
    from tools import owner_objective_authority_enrollment as authority
    from datetime import datetime, timedelta, timezone
    from orchestrator.approval_plan_scope import ApprovedPlanScope
    from orchestrator.teams_plan_request_repository import scope_material

    aid = "planapproval-objective-" + "a" * 32
    source = "d" * 40
    scope_sha = "s" * 64
    offer = {
        "action_id": p.INITIAL_ANCHOR_ACTION,
        "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
        "candidate_sha": source, "reviewed_sha": source,
        "scope_sha256": scope_sha,
        "manifest_sha256": "m" * 64,
        "rollback_sha": "b" * 40,
        "profile_sha256": "f" * 64,
        "scope": {"source_sha": source, "reviewed_sha": source},
    }
    offer_path = tmp_path / "offer.json"
    offer_path.write_text(json.dumps(offer))
    root = tmp_path / "root"
    directory = root / aid
    directory.mkdir(parents=True)
    arguments = {
        "scope_sha256": ("x" * 64 if case in ("foreign_scope", "pending_reason_foreign_scope")
                          else scope_sha),
        "manifest_sha256": offer["manifest_sha256"],
        "candidate_sha": source,
        "rollback_sha": offer["rollback_sha"],
        "native_profile_sha256": offer["profile_sha256"],
        "action_id": p.INITIAL_ANCHOR_ACTION,
        "scope_schema_id": p.INITIAL_ANCHOR_SCHEMA,
        "component_id": "approval-infrastructure",
    }
    step = {"capability_name": "release.approval.maintenance.refresh",
            "capability_version": "1.0.0", "arguments": arguments}
    # The retained canonical plan scope is NOT the native installation scope.
    plan_scope = scope_material(ApprovedPlanScope(
        "plan-" + aid, "aot", "e" * 64,
        frozenset({"release.approval.maintenance.refresh"}), frozenset(),
        3, True, datetime.now(timezone.utc) + timedelta(minutes=5)))
    material = {"scope": plan_scope, "requests": [step]}
    assert plan_scope != offer["scope"]
    (directory / "enrollment.json").write_text(json.dumps({
        "approval_id": aid, "material": material,
    }))
    (directory / "verified-decision.json").write_text(json.dumps({
        "signed_envelope": {"message_id": "signed-original"},
    }))
    if case not in ("missing_claim", "pending_reason_missing_claim"):
        (directory / "claim-0.json").write_text('{"signed":true}')

    dbfile = tmp_path / "approval.sqlite3"
    with sqlite3.connect(dbfile) as db:
        db.execute("CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT)")
        canonical_material = deepcopy(material)
        if case == "canonical_scope_changed":
            canonical_material["scope"]["allowed_clients"] = ["foreign-client"]
        if case == "canonical_step_changed":
            canonical_material["requests"][0]["capability_version"] = "9.0.0"
        if case != "canonical_missing":
            db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                       (aid, json.dumps(canonical_material)))
        db.execute("CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT)")
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)", (
            aid, "running" if case in ("not_indeterminate", "pending_reason_wrong_state")
                 else "indeterminate",
            json.dumps({"reason_code": ("native_readback_ObjectiveRootRequestDenied"
                                         if case == "native_readback_root_executor_pending" else
                                         "native_readback_UnknownDenied"
                                         if case == "native_readback_other_denial" else
                                         "native_independent_handoff_pending"
                                         if case == "independent_handoff_pending" else
                                         "native_readback_ProviderOutcomeIndeterminate"
                                         if case.startswith("pending_reason_")
                                         or case == "native_readback_indeterminate"
                                         else "native_verified_receipt_pending"),
                        "completed_steps": 0,
                        "current_execution_id": (aid + "-other"
                                                 if case == "pending_reason_wrong_execution"
                                                 else aid + "-0")})))

    calls = []
    trusted_auth = object()

    class FakeStore:
        def __init__(self):
            self.root = root
        def reviewed_offer(self, component):
            assert component == "approval-infrastructure"
            return {"scope": offer["scope"], "profile_sha256": offer["profile_sha256"]}
        def _read(self, path):
            return json.loads(path.read_text())
        def historical_native_claim(self, **kwargs):
            calls.append("verified-pinned-root-claim")
            assert kwargs["signed_envelope"] == {"message_id": "signed-original"}
            assert kwargs["authenticator"] is trusted_auth
            assert kwargs["allowed_machine_identities"] == frozenset({"original"})
            if case == "rejected_signed_claim":
                raise PermissionError("ORIGINAL_GATEWAY_DENIED")
            return ({"approval_id": aid, "step_index": 0,
                     "step_material": step}, None)

    fake_store = FakeStore()
    fake_p = SimpleNamespace(
        INITIAL_ANCHOR_OFFER=offer_path,
        INITIAL_ANCHOR_OFFER_MAX_BYTES=10000,
        INITIAL_ANCHOR_ACTION=p.INITIAL_ANCHOR_ACTION,
        INITIAL_ANCHOR_SCHEMA=p.INITIAL_ANCHOR_SCHEMA,
        ANCHOR=tmp_path / "pinned-original-anchor",
        APPROVAL_DB=dbfile,
    )
    verified_pins = {"source_sha": "z" * 40}
    anchor = SimpleNamespace(
        verify_anchor=lambda: (verified_pins, SimpleNamespace(ANCHOR=fake_p.ANCHOR)),
        context=lambda actual, pins:
            (None, fake_store, {"authenticator": trusted_auth,
                               "allowed_machine_identities": frozenset({"original"})}),
    )
    importlib_spec = SimpleNamespace(loader=SimpleNamespace(
        exec_module=lambda module: module.__dict__.update(anchor.__dict__)))
    monkeypatch.setattr(importlib.util, "spec_from_file_location",
                        lambda *a, **kw: importlib_spec)
    monkeypatch.setattr(importlib.util, "module_from_spec",
                        lambda spec: SimpleNamespace())
    monkeypatch.setattr(sys, "argv", [
        "/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py"])
    monkeypatch.setattr(install.os, "geteuid", lambda: 0)
    monkeypatch.setattr(install, "read", _read_fixed_bootstrap_teams_fixture)
    monkeypatch.setattr(coordinated, "teams_reference", lambda *a, **kw:
                        {"approval_id": aid, "claim_id": "c" * 64})
    monkeypatch.setattr(authority, "reference_fields", lambda data: data)

    host = object.__new__(install.InitialAnchorHost)
    host.p = fake_p
    host.candidate = source
    host.reviewed = source
    if expected == "guard":
        with pytest.raises(PermissionError, match="INITIAL_FIXED_BOOTSTRAP_CANONICAL"):
            host._detect_fixed_bootstrap_claim(verified_pins)
        return
    if expected is None:
        with pytest.raises(PermissionError, match="ORIGINAL_GATEWAY_DENIED"):
            host._detect_fixed_bootstrap_claim(verified_pins)
        return
    host._detect_fixed_bootstrap_claim(verified_pins)
    discovered = getattr(host, "_initial_root_claim", None)
    assert bool(discovered) is expected
    if expected:
        assert discovered == {
            "reference": {"approval_id": aid, "claim_id": "c" * 64},
            "scope_sha256": scope_sha,
            "manifest_sha256": offer["manifest_sha256"],
        }
        assert calls == ["verified-pinned-root-claim"]
    else:
        assert calls == []


@pytest.mark.parametrize("change", (
    "pending", "readback_denied", "independent_handoff_pending",
    "forged_gateway_signature", "changed_native_claim", "terminal_native_outcome",
    "changed_settled_reason", "changed_canonical_receipt",
))
def test_fixed_bootstrap_recognizes_real_signed_canonical_plan(
    tmp_path, monkeypatch, gateway_case, change
):
    """Actual PlanScope, native profile, Ed25519 and retained Root claim."""
    import base64
    import importlib.util
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from orchestrator.approval_plan_scope import ApprovedPlanScope
    from orchestrator.teams_plan_request_repository import scope_material
    from tools import owner_objective_initial_anchor_teams as signed
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from test_owner_objective_initial_anchor import initial_args

    plan = p.build_initial_anchor_plan(**initial_args())
    profile = signed.reviewed_profile(plan)
    offer = p.initial_anchor_offer(plan)
    aid = "planapproval-objective-" + plan.digest[:32]
    now = datetime.now(timezone.utc)
    original, envelope, sign, verify = gateway_case
    step = {**deepcopy(original["material"]["requests"][0]),
            **profile.expected_steps()[0], "execution_id": aid + "-0"}
    canonical_scope = scope_material(ApprovedPlanScope(
        "plan-" + aid, "aot", profile.policy_digest,
        frozenset({signed.CONTRACT[0]}), frozenset(), 3, True,
        now + timedelta(minutes=5)))
    material = {"scope": canonical_scope, "requests": [step]}
    assert canonical_scope != offer["scope"]
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    store.retain_reviewed_offer(profile=profile, scope=plan.scope(), at=now)
    staged = store.stage(approval_id=aid, material=material,
        at=now-timedelta(seconds=10), policy_digest=profile.policy_digest,
        allowed_components=frozenset({signed.COMPONENT}),
        allowed_requesters=frozenset({step["principal_id"]}),
        registered_profiles=(profile,), native_preflight=lambda _: True)
    store.record_delivery(approval_id=aid,
        provider_message_id=original["provider_message_id"],
        policy_digest=profile.policy_digest,
        allowed_components=frozenset({signed.COMPONENT}),
        registered_profiles=(profile,))
    envelope["issued_at"] = now.isoformat()
    envelope["expires_at"] = (now+timedelta(seconds=90)).isoformat()
    envelope["interaction"]["approval_id"] = aid
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    ports = dict(verify.ports, policy_digest=profile.policy_digest,
        allowed_components=frozenset({signed.COMPONENT}),
        registered_profiles=(profile,))
    claimed = store.claim(approval_id=aid, step_index=0,
        signed_envelope=envelope, at=now, verify_ports=ports,
        native_preflight=lambda *_: True)
    assert claimed["already_verified"] is False
    folder = root / aid
    assert store._read(folder/"enrollment.json")["material"] == material
    if change == "forged_gateway_signature":
        entry = folder/"verified-decision.json"
        row = store._read(entry)
        row["signed_envelope"]["signature"] = base64.b64encode(b"x"*64).decode()
        entry.write_text(json.dumps(row))
    elif change == "changed_native_claim":
        entry = folder/"claim-0.json"
        row = store._read(entry)
        row["step_material"]["arguments"]["scope_sha256"] = "0"*64
        entry.write_text(json.dumps(row))
    elif change == "terminal_native_outcome":
        args = step["arguments"]
        store.complete_from_native_readback(approval_id=aid, step_index=0,
            native_readback=lambda claim: dict(
                status="verified", approval_id=aid,
                plan_fingerprint=claim["plan_fingerprint"], step_index=0,
                claim_id=claim["claim_id"], candidate_sha=args["candidate_sha"],
                scope_sha256=args["scope_sha256"], manifest_sha256=args["manifest_sha256"]))

    database = tmp_path/"canonical.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT)")
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)", (aid, json.dumps(material)))
        db.execute("CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT)")
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)", (
            aid, "indeterminate", json.dumps({
                "reason_code": ("native_readback_ObjectiveRootRequestDenied"
                                if change == "readback_denied" else
                                "native_independent_handoff_pending"
                                if change == "independent_handoff_pending" else
                                "native_verified_receipt_pending"),
                "completed_steps": 0, "current_execution_id": aid+"-0"})))
        db.execute("CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT)")
        db.execute("INSERT INTO plan_proposals VALUES(?,?)", (aid, json.dumps({
            "approval_id": aid, "scope": canonical_scope})))
        db.execute("CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT)")
        retained = store._read(folder/"verified-decision.json")
        owner = ports["current_owner_identity"](
            envelope["transport_identity"]["microsoft_tenant_id"],
            envelope["transport_identity"]["microsoft_object_id"])
        response = dict(approval_id=aid, decision="approve", channel="microsoft_teams",
            authentication_evidence_hash=retained["evidence_sha256"],
            channel_response_id=envelope["message_id"], approver_identity_id=owner,
            decided_at=now.isoformat())
        db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                   (aid, json.dumps(response)))
        db.execute("CREATE TABLE plan_grants(approval_id TEXT,plan_id TEXT,approver TEXT,"
                   "fingerprint TEXT,scope_json TEXT,decided_at TEXT)")
        db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)", (
            aid, "plan-"+aid, owner, retained["plan_fingerprint"],
            json.dumps(canonical_scope), now.isoformat()))
        db.execute("CREATE TABLE universal_plan_step_results(approval_id TEXT)")
    offer_path = tmp_path/"offer.json"
    offer_path.write_text(json.dumps(offer))
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(
        INITIAL_ANCHOR_OFFER=offer_path, INITIAL_ANCHOR_OFFER_MAX_BYTES=1_000_000,
        INITIAL_ANCHOR_ACTION=p.INITIAL_ANCHOR_ACTION,
        INITIAL_ANCHOR_SCHEMA=p.INITIAL_ANCHOR_SCHEMA,
        ANCHOR=tmp_path/"pinned-anchor", APPROVAL_DB=database,
        PRIVATE=root, SPOOL=tmp_path/"spool",
        CAPABILITIES={"maintenance": signed.CONTRACT[0]})
    for name in ("requests", "staging"):
        (host.p.SPOOL/name).mkdir(parents=True)
    host.candidate, host.reviewed = plan.source_sha, plan.reviewed_sha
    pins = {"source_sha": "c"*40}
    anchor = SimpleNamespace(
        verify_anchor=lambda: (pins, SimpleNamespace(ANCHOR=host.p.ANCHOR)),
        context=lambda *_: (None, store, ports))
    spec = SimpleNamespace(loader=SimpleNamespace(
        exec_module=lambda module: module.__dict__.update(anchor.__dict__)))
    monkeypatch.setattr(importlib.util, "spec_from_file_location", lambda *_: spec)
    monkeypatch.setattr(importlib.util, "module_from_spec", lambda _: SimpleNamespace())
    monkeypatch.setattr(sys, "argv", [
        "/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py"])
    # Stub only the fixed entrypoint boundary; real store ownership checks
    # still run against the actual disposable unprivileged UID.
    monkeypatch.setattr(install, "os", SimpleNamespace(geteuid=lambda: 0, path=os.path))
    monkeypatch.setattr(install, "read", _read_fixed_bootstrap_teams_fixture)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    if change in ("forged_gateway_signature", "changed_native_claim"):
        with pytest.raises(PermissionError):
            host._detect_fixed_bootstrap_claim(pins)
    else:
        host._detect_fixed_bootstrap_claim(pins)
        found = getattr(host, "_initial_root_claim", None)
        if change == "terminal_native_outcome":
            assert found is None
        else:
            assert found == {
                "reference": {key: claimed[key] for key in (
                    "approval_id", "plan_fingerprint", "step_index",
                    "claim_id", "owner_evidence_sha256")},
                "scope_sha256": plan.digest,
                "manifest_sha256": offer["manifest_sha256"]}
            # Continue through the separate existing canonical own-claim
            # guard; its read-only native subprocess is the boundary stub.
            host._initial_root_claim_record = {"status": "indeterminate"}
            monkeypatch.setattr(install, "run", lambda *args, **kwargs: b"{}")
            with sqlite3.connect(database) as db:
                if change == "changed_settled_reason":
                    db.execute("UPDATE universal_plan_progress SET progress_json=? WHERE approval_id=?",
                        (json.dumps({"reason_code": "native_readback_UnknownDenied",
                                     "completed_steps": 0, "current_execution_id": aid+"-0"}), aid))
                if change == "changed_canonical_receipt":
                    db.execute("UPDATE approval_decision_receipts SET response_json=? WHERE approval_id=?",
                        (json.dumps({**response, "authentication_evidence_hash": "0"*64}), aid))
            if change in ("changed_settled_reason", "changed_canonical_receipt"):
                with pytest.raises(PermissionError, match="INITIAL_EXACT_SIGNED_ROOT_CLAIM"):
                    host._settled({})
            else:
                assert host._settled({}) == {}
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("change,allowed", (
    ("expired_unsigned", True),
    ("unreviewed_bytes", False),
    ("missing_transition", False),
    ("wrong_live_policy", False),
    ("not_expired", False),
    ("wrong_original_service", False),
    ("wrong_delivery_fingerprint", False),
    ("missing_delivery_message", False),
    ("signed_claim_present", False),
    ("canonical_decision_present", False),
    ("canonical_proposal_present", False),
    ("wrong_original_policy", False),
))
@pytest.mark.parametrize("historical", (False, True))
def test_expired_root_delivery_without_canonical_record_is_inert_only(
    tmp_path, monkeypatch, change, allowed, historical
):
    """No Root/canonical record is deleted or inferred as Owner authorization."""
    import hashlib
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from tools.pmv4_teams_objective_admission import plan_digest

    approval_id = "planapproval-objective-" + "d" * 32
    folder = tmp_path / "root" / approval_id
    folder.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    staged = now - timedelta(minutes=15)
    expiry = now + timedelta(minutes=5) if change == "not_expired" else now - timedelta(minutes=5)
    digest = "f" * 64
    scope = dict(plan_id="plan-" + approval_id, organization_id="aot",
                 allowed_clients=[], production_allowed=True,
                 policy_digest=digest, expires_at=expiry.isoformat(),
                 allowed_capabilities=["release.production.native.promote"])
    step = dict(capability_name="release.production.native.promote",
                principal_id=p.SERVICE, organization_id="aot",
                requester_kind="service", client_id=None,
                approval_present=False, authority_allowed=False, arguments={})
    if change == "wrong_original_service":
        step["principal_id"] = "unauthorized-service"
    if change == "wrong_original_policy":
        scope["policy_digest"] = "0" * 64
    material = dict(scope=scope, requests=[step])
    enrollment = dict(schema_version="1.0", approval_id=approval_id,
                      plan_fingerprint=plan_digest(material),
                      card_instance_challenge="a" * 48,
                      provider_message_id=None, staged_at=staged.isoformat(),
                      material=material)
    claim = dict(plan_fingerprint=enrollment["plan_fingerprint"],
                 claimed_at=(staged + timedelta(minutes=1)).isoformat())
    delivery = dict(plan_fingerprint=enrollment["plan_fingerprint"],
                    provider_message_id="original-teams-delivery")
    if change == "wrong_delivery_fingerprint":
        delivery["plan_fingerprint"] = "0" * 64
    if change == "missing_delivery_message":
        delivery["provider_message_id"] = ""
    original = {
        "enrollment.json": enrollment,
        "delivery-claim.json": claim,
        "delivery.json": delivery,
    }
    for name, value in original.items():
        (folder / name).write_text(json.dumps(value, sort_keys=True))
    (folder / "root-plan.lock").write_text("")
    if change == "signed_claim_present":
        (folder / "claim-0.json").write_text("{}")
    snapshot = {approval_id: dict(status="awaiting_step", records={
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in original})}

    dbpath = tmp_path / "canonical.sqlite3"
    with sqlite3.connect(dbpath) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT, material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT, state TEXT, progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT, proposal_json TEXT);
            CREATE TABLE approval_audit_events(approval_id TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT);
            CREATE TABLE approval_requests(approval_id TEXT);
            CREATE TABLE plan_grants(approval_id TEXT);
            CREATE TABLE universal_objective_decision_handoffs(approval_id TEXT);
            CREATE TABLE universal_objective_submissions(approval_id TEXT);
            CREATE TABLE universal_plan_status_deliveries(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        if change == "canonical_decision_present":
            db.execute("INSERT INTO approval_decision_receipts VALUES (?)", (approval_id,))
        if change == "canonical_proposal_present":
            db.execute("INSERT INTO plan_proposals VALUES (?,?)", (approval_id, "{}"))

    spool = tmp_path / "spool"
    (spool / "requests").mkdir(parents=True)
    (spool / "staging").mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"policy_digest": digest}))
    monkeypatch.setattr(p, "SPOOL", spool)
    monkeypatch.setattr(p, "PRIVATE", folder.parent)
    monkeypatch.setattr(p, "APPROVAL_DB", dbpath)
    monkeypatch.setattr(p, "CONFIG", config)
    monkeypatch.setattr(install, "read",
                        lambda path, *a, **kw: Path(path).read_bytes())
    monkeypatch.setattr(install, "run",
                        lambda *a, **kw: json.dumps(snapshot).encode())
    before = {file.name: file.read_bytes() for file in folder.iterdir()}
    host = install.InitialAnchorHost(p, "e" * 40, "e" * 40)
    unchanged = {}
    if historical:
        current = "a" * 64
        config.write_text(json.dumps({"policy_digest": current}))
        audit = dict(original_policy_hashes={"policy": digest},
                     replacement_policy_hashes={"policy": current if change != "wrong_live_policy" else "b"*64})
        monkeypatch.setattr(install, "_read_policy_audit", lambda: json.dumps(audit).encode())
        if change != "unreviewed_bytes":
            monkeypatch.setattr(install, "_PRIOR_ENROLLMENTS",
                                {snapshot[approval_id]["records"]["enrollment.json"]})
        if change != "missing_transition":
            unchanged[str(install.ADMIN_AUDIT)] = install.ADMIN_AUDIT_SHA256
    elif change in ("unreviewed_bytes", "missing_transition", "wrong_live_policy"):
        allowed = True  # Current policy requires no historical proof.
    if allowed:
        assert host._settled(snapshot, unchanged=unchanged) == snapshot
    else:
        with pytest.raises(PermissionError):
            host._settled(snapshot, unchanged=unchanged)
    assert {file.name: file.read_bytes() for file in folder.iterdir()} == before


@pytest.mark.parametrize(("mutation", "expected"), [
    ("valid", "selected"),
    ("empty", "none"),
    ("readback", "selected"),
    ("readback_extra_field", "deny"),
    ("readback_foreign_step", "deny"),
    ("execute_and_readback", "deny"),
    ("receipt", "none"),
    ("extra_field", "deny"),
    ("foreign_step", "deny"),
    ("invalid_id", "deny"),
    ("bad_filename", "deny"),
    ("double_execute", "deny"),
    ("symlink", "deny"),
])
def test_original_inflight_signed_root_packet_selector_is_narrow_and_readonly(
    tmp_path, monkeypatch, mutation, expected
):
    """The fixed original executor supplies its own signed packet identity only."""
    import hashlib

    spool = tmp_path / "native"
    requests = spool / "requests"
    requests.mkdir(parents=True)
    monkeypatch.setattr(p, "SPOOL", spool)
    aid = "planapproval-objective-" + "c" * 32

    def write_packet(value, *, bad_name=False):
        data = json.dumps(value, sort_keys=True).encode()
        filename = ("0" * 64 if bad_name else hashlib.sha256(data).hexdigest()) + ".json"
        path = requests / filename
        path.write_bytes(data)
        path.chmod(0o600)
        if os.geteuid() == 0:
            os.chown(path, 1000, 1000)
        return path

    if mutation == "empty":
        assert install.original_inflight_initial_signed_id(p) is None
        return
    record = {
        "schema_version": "1.0", "operation": "execute",
        "approval_id": aid, "step_index": 0,
        "signed_envelope": {"message_id": "original-signed-gateway-message"},
        "observation_id": "a" * 32,
    }
    if mutation.startswith("readback"):
        record["operation"] = "readback"
    if mutation == "receipt":
        record["operation"] = "receipt"
    if mutation in ("extra_field", "readback_extra_field"):
        record["unreviewed_argument"] = True
    if mutation in ("foreign_step", "readback_foreign_step"):
        record["step_index"] = 1
    if mutation == "invalid_id":
        record["approval_id"] = "untrusted-id"
    original = write_packet(record, bad_name=mutation == "bad_filename")
    if mutation == "double_execute":
        write_packet({**record, "observation_id": "b" * 32})
    if mutation == "execute_and_readback":
        write_packet({**record, "operation": "readback", "observation_id": "b" * 32})
    if mutation == "symlink":
        original.unlink()
        original.symlink_to(requests / "nonexistent")
    original_bytes = {
        x.name: (x.read_bytes() if not x.is_symlink() else None)
        for x in requests.iterdir()
    }
    if expected == "deny":
        with pytest.raises((PermissionError, OSError)):
            install.original_inflight_initial_signed_id(p)
    else:
        assert install.original_inflight_initial_signed_id(p) == (
            aid if expected == "selected" else None)
    assert {
        x.name: (x.read_bytes() if not x.is_symlink() else None)
        for x in requests.iterdir()
    } == original_bytes


def test_original_signed_native_cli_wires_exact_root_packet_identity():
    import inspect
    source = inspect.getsource(install.main)
    assert "host._initial_preflight_own_id = original_inflight_initial_signed_id(p)" in source
    assert "host._initial_preflight_scope = args.scope" in source


@pytest.mark.parametrize(("mutation", "error"), [
    (None, None),
    ("peer_stopped", "INITIAL_NORMAL_PEER_HEALTH"),
    ("different_image", "INITIAL_NORMAL_CONSUMER_IDENTITY"),
    ("different_source_env", "INITIAL_NORMAL_CONSUMER_IDENTITY"),
    ("different_config", "INITIAL_NORMAL_CONSUMER_IDENTITY"),
    ("positive_health_failure", "INITIAL_NORMAL_CONSUMER_STATE"),
    ("executor_active", "INITIAL_NORMAL_READBACK_REQUIRES_PAUSE"),
])
def test_retained_normal_release_checks_exact_components_during_pause(
    monkeypatch, tmp_path, mutation, error,
):
    from types import SimpleNamespace
    from tools import scoped_backport_component_readback as reader
    from tools.owner_objective_ticket_core_release import config_fingerprint

    revision = "a" * 40
    image = "sha256:" + "b" * 64
    host_pointer = SimpleNamespace(
        is_symlink=lambda: True,
        resolve=lambda **kwargs: Path("/opt/jason/releases") / revision,
    )
    monkeypatch.setattr(reader, "HOST_CURRENT", host_pointer)
    monkeypatch.setattr(reader, "FREEZE", tmp_path / "freeze")
    monkeypatch.setattr(reader, "_root_read", lambda path: b"normal policy")
    monkeypatch.setattr(install, "state", lambda unit: "active" if (
        mutation == "executor_active" and unit == p.UNITS[1]) else "inactive")
    host = install.InitialAnchorHost(p, revision, revision)
    host._initial_lock = SimpleNamespace(poll=lambda: None)
    host._initial_row = {"retained": True}
    rows = []
    before = {}
    approved = {}
    for i, name in enumerate(reader.COMPONENTS, 1):
        running = name != "jason-mcp-pilot"
        row = dict(Name="/" + name, Id=str(i) * 64, Image=image,
                   Config=dict(Env=["JASON_SOURCE_REVISION=" + revision],
                               Labels={"com.teamaot.jason.source_revision": revision}),
                   HostConfig={}, Mounts=[], NetworkSettings={},
                   State=dict(Running=running, Status="running" if running else "exited"))
        rows.append(row)
        if name == "jason-runtime":
            row["State"]["Health"] = {"Status": "starting"}
        approved[name] = dict(revision=revision, image_id=image, container_id=row["Id"])
        if name in p.INITIAL_ANCHOR_CONSUMERS:
            before[name] = dict(source_sha=revision, image=image, id=row["Id"],
                                config_sha256=config_fingerprint(row))
    policy = p.hash_bytes(b"normal policy")
    readback = dict(schema_version="3.0", status="verified_component_release",
                    host_revision=revision, release_id="release-" + revision[:16],
                    manifest_sha256="c" * 64, scope_sha256="d" * 64,
                    release_policy_sha256=policy, components=approved)
    monkeypatch.setattr(reader, "read", lambda: readback)
    by_name = {row["Name"][1:]: row for row in rows}
    runtime = by_name["jason-runtime"]
    if mutation == "peer_stopped":
        by_name["jason-teams-gateway"]["State"] = dict(Running=False, Status="exited")
    elif mutation == "different_image":
        runtime["Image"] = "sha256:" + "e" * 64
    elif mutation == "different_source_env":
        runtime["Config"]["Env"] = ["JASON_SOURCE_REVISION=" + "e" * 40]
    elif mutation == "different_config":
        runtime["Config"]["User"] = "root"
    elif mutation == "positive_health_failure":
        runtime["State"]["Health"]["Status"] = "unhealthy"
    monkeypatch.setattr(install, "run", lambda *args, **kwargs: p.canonical(rows))
    retained_plan = SimpleNamespace(evidence={"consumer_states": before})
    if error:
        with pytest.raises(PermissionError, match=error):
            host._retained_normal_release(reader, retained_plan)
    else:
        assert host._retained_normal_release(reader, retained_plan) == readback


@pytest.mark.parametrize("later_stop",["jason-runtime","jason-mcp-pilot","listener"])
def test_completed_success_cannot_restart_later_stopped_process_or_listener(initial_host,later_stop):
    case=initial_host;aid,_=case.issue();case.host.apply_initial(case.plan,aid)
    if later_stop=="listener":case.units[p.UNITS[1]]="inactive"
    else:case.states[later_stop]["running"]=False
    case.now[0]+=timedelta(hours=1);effects=list(case.effects);history=deepcopy(case.disk.saved)
    with pytest.raises(PermissionError,match="INITIAL_TERMINAL_CURRENT_STATE_DRIFT"):
        install.InitialAnchorHost(p,case.plan.source_sha,case.plan.reviewed_sha).recover_initial(aid)
    assert case.effects==effects and case.disk.saved==history


def test_expiry_before_forward_start_restores_old_source_without_starting_new_contracts(initial_host,monkeypatch):
    case=initial_host
    aid,_=case.issue()
    original_verify=case.host.verify_files
    original_run=install.run
    starts=[]
    advanced=[False]
    before_contracts=json.loads(next(file.before for file in case.plan.files if file.path==p.REGISTRATION))["contracts"]
    def verify(plan,*,after):
        original_verify(plan,after=after)
        if after and not advanced[0]:
            advanced[0]=True
            case.now[0]+=timedelta(minutes=16)
    def run(*args,**kwargs):
        if args[:2]==("/usr/bin/docker","start"):
            starts.append(json.loads(p.REGISTRATION.read_bytes())["contracts"])
        return original_run(*args,**kwargs)
    monkeypatch.setattr(case.host,"verify_files",verify)
    monkeypatch.setattr(install,"run",run)
    with pytest.raises(PermissionError,match="OWNER_RELEASE_EXPIRED_OR_FUTURE"):
        case.host.apply_initial(case.plan,aid)
    assert advanced[0] and len(starts)==2 and all(contracts==before_contracts for contracts in starts)
    assert all((file.path.read_bytes() if file.path.exists() else None)==file.before for file in case.plan.files)
    assert all(item["running"] for item in case.states.values())
    assert case.units[p.UNITS[1]]=="active" and case.disk.saved["phase"]=="resumed"
    assert json.loads(case.host._path(case.plan,"result").read_bytes())["status"]=="initial_anchor_admission_rollback_verified"
