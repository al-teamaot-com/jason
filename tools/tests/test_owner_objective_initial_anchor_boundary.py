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
    host = install.InitialAnchorHost(p, "c"*40, "d"*40,
                                     native_teams_review=native_review)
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
    host = install.InitialAnchorHost(p, "c"*40, "d"*40,
                                     native_teams_review=True)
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
