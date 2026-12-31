"""Initial current-mode activation: exact deltas and recovery with disposable ports."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json

import pytest
from datetime import timedelta
from test_pmv4_teams_objective_admission import case, NOW
from tools.pmv4_teams_objective_store import RootObjectiveStore

from tools import owner_objective_current_install_plan as p


def fixture():
    repo=Path(__file__).resolve().parents[2]
    policy=json.loads((repo/"config/universal-approval-policy-v2.json").read_bytes())
    observed={path:(b"old "+str(path).encode()) for path in p.EXISTING}
    observed[p.HOST_POLICY]=p.canonical(dict(schema_version="1.0",
        allowed_system_units=["existing.service"],allowed_running_containers=["runtime"],
        max_stopped_rollback_containers=10))
    observed[p.APPROVAL_POLICY]=p.canonical(policy)
    hashes={key:p.hash_bytes(observed[p.NATIVE/name]) for key,name in p.NATIVE_FILES.items()}
    hashes.update(desired_state=p.hash_bytes(observed[p.HOST_POLICY]),unrelated="f"*64)
    observed[p.NATIVE_POLICY]=p.canonical(dict(schema_version="3.0",source_sha="d"*40,
         per_release_review_required=True,file_sha256=hashes,reader_migration="preserve"))
    source={name:(repo/name).read_bytes() for name in p.SOURCE_FILES}
    gateway=dict(key_id="fixture-gateway",pem="fixture-public-key",
                 fingerprint="c"*64,machine_identity="fixture-machine")
    evidence=dict(native={"release_id":"release-fixture","peers":{"runtime":"exact-before"}},
                  gates={"breaker_state":"closed"},mounts={"canonical":True})
    args=dict(source_sha="a"*40,reviewed_sha="b"*40,observed=observed,source=source,
              gateway=gateway,token_digest="e"*64,evidence=evidence)
    return args


def test_reviewed_files_reuse_only_identical_pinned_inputs(monkeypatch):
    from tools import owner_objective_current_install as installer

    candidate, other = "a" * 40, "b" * 40
    reads = []
    def show(command, spec):
        assert command == "show"
        reads.append(spec)
        return spec.encode()

    monkeypatch.setattr(installer, "git", show)
    host = installer.Host(p, candidate, candidate)
    for _ in range(2):
        assert host._reviewed_files(("x", "y", "x"), "SOURCE_BYTES") == {
            name: (candidate + ":" + name).encode() for name in ("x", "y")}
    assert reads == [candidate + ":x", candidate + ":y"] * 2

    with pytest.raises(PermissionError, match="SOURCE_BYTES"):
        installer.Host(p, candidate, other)._reviewed_files(("x",), "SOURCE_BYTES")
    assert reads[-2:] == [candidate + ":x", other + ":x"]
    with pytest.raises(PermissionError, match="SOURCE_BYTES"):
        installer.Host(p, "main", "main")._reviewed_files(("x",), "SOURCE_BYTES")
    assert len(reads) == 6


def test_exact_activation_scope_and_source_pins():
    args=fixture();old=deepcopy(args["observed"])
    plan=p.build_plan(**args)
    assert plan.files[-1].path==p.REGISTRATION
    assert {f.path for f in plan.files}==set(p.EXISTING)|set(p.NEW)
    assert p.APPROVAL_DB not in {f.path for f in plan.files}
    assert args["observed"]==old
    after={f.path:f.after for f in plan.files}
    native=json.loads(after[p.NATIVE_POLICY])
    assert native["source_sha"]=="d"*40 and native["reader_migration"]=="preserve"
    assert native["file_sha256"]["unrelated"]=="f"*64
    for name,rel in p.NATIVE_FILES.items():
        assert native["file_sha256"][name]==p.hash_bytes(after[p.NATIVE/rel])
    assert native["file_sha256"]["desired_state"]==p.hash_bytes(after[p.HOST_POLICY])
    org=json.loads(after[p.APPROVAL_POLICY])["organizations"]["aot"]
    assert org["routes"][-1]["registry_metadata"]["operation"]==["promote"]
    config=json.loads(after[p.CONFIG])
    registration=json.loads(after[p.REGISTRATION])
    assert config["policy_digest"]==registration["policy_digest"]==p.hash_bytes(after[p.APPROVAL_POLICY])
    assert config["operations"]==["coordinated-release"]
    assert after[p.OWNER_POLICY] == args["source"][p.OWNER_POLICY_SOURCE]
    owner_file = next(f for f in plan.files if f.path == p.OWNER_POLICY)
    assert owner_file.before is None and owner_file.uid == 0 and owner_file.mode == 0o444
    assert json.loads(after[p.OWNER_POLICY])["jason_owner_identity"] == config["owner_identity_id"]
    assert set(config["files_sha256"])==set(p.TRUSTED_FILES)
    assert len(plan.grants)==2 and all(g["capability"]=="release.production.native.promote" for g in plan.grants)
    assert plan.scope()["production_container_replacement_allowed"] is False
    assert plan.scope()["standing_authority"] is False
    assert replace(plan,evidence={"other":"drift"}).digest!=plan.digest


@pytest.mark.parametrize("fault",["native_pin","host_pin","unknown_file","missing_source","grant_scope"])
def test_reject_changed_baseline_or_unreviewed_file(fault):
    args=fixture()
    if fault=="native_pin":args["observed"][p.NATIVE/p.NATIVE_FILES["host"]]=b"foreign"
    elif fault=="host_pin":args["observed"][p.HOST_POLICY]=p.canonical(dict(schema_version="1.0",
        allowed_system_units=["foreign"],allowed_running_containers=["runtime"]))
    elif fault=="unknown_file":args["source"]["tools/arbitrary.py"]=b"bad"
    elif fault=="missing_source":args["source"].pop(p.TRUSTED_FILES[0])
    else:
        policy=json.loads(args["observed"][p.APPROVAL_POLICY])
        policy["organizations"]["aot"]["max_risk"]=3
        args["observed"][p.APPROVAL_POLICY]=p.canonical(policy)
    with pytest.raises(PermissionError):
        p.build_plan(**args)


class Host:
    def __init__(self,plan,fault=None):
        self.plan=plan;self.fault=fault;self.locked=False;self.intent=False;self.log=[]
        self.files={f.path:f.before for f in plan.files if f.before is not None}
        self.before=deepcopy(self.files);self.dirs=set();self.grants=[]
        self.listeners=True;self.ready=False;self.outcome=None;self.effects=0
    def event(self,name):
        assert self.locked and self.intent
        self.log.append(name);self.effects+=1
        if self.effects==self.fault:raise RuntimeError("fault:"+name)
    @contextmanager
    def lock(self):
        assert not self.locked;self.locked=True
        try:yield
        finally:self.locked=False
    def inspect(self):
        assert self.locked
        return self.plan
    def record_intent(self,plan,actor):
        assert self.locked and not self.intent and plan==self.plan and actor==p.OWNER_OID
        self.intent=True;self.log.append("intent")
    def pause_existing(self):
        self.listeners=False;self.event("pause")
    def create_directory(self,path,uid,mode):
        assert path not in self.dirs;self.dirs.add(path);self.event("directory")
    def apply_file(self,file):
        assert self.files.get(file.path)==file.before
        self.files[file.path]=file.after
        if file.path==p.REGISTRATION:
            assert self.listeners and len(self.grants)==2
            self.ready=True
        self.event("file")
    def install_grants(self,grants):
        self.grants=list(grants);self.event("grants")
    def reload_units(self):self.event("reload")
    def resume_existing(self):self.listeners=True;self.event("resume")
    def verify_and_enable(self,plan):
        assert self.ready and self.listeners
        assert self.files=={f.path:f.after for f in plan.files}
        self.event("verify")
    def rollback(self,plan):
        assert self.intent and self.locked
        self.ready=False;self.listeners=True;self.files=deepcopy(self.before);self.grants=[];self.dirs.clear()
        self.log.append("rollback")
    def record_result(self,plan,status):
        assert self.intent and self.locked;self.outcome=status


def test_one_decision_verified_only_after_readback():
    plan=p.build_plan(**fixture());host=Host(plan)
    p.transact(plan,p.OWNER_OID,host=host)
    assert host.outcome=="activation_verified"
    assert host.log[0]=="intent" and host.log[-1]=="verify"
    assert host.ready and host.listeners and len(host.grants)==2
    assert not host.locked


def test_every_effect_boundary_recovers_exact_before_image():
    plan=p.build_plan(**fixture());good=Host(plan)
    p.transact(plan,p.OWNER_OID,host=good)
    for n in range(1,good.effects+1):
        host=Host(plan,n)
        with pytest.raises(RuntimeError,match="fault:"):
            p.transact(plan,p.OWNER_OID,host=host)
        assert host.outcome=="rollback_verified" and host.log[-1]=="rollback"
        assert host.files==host.before and host.listeners and not host.ready
        assert not host.grants and not host.dirs


def test_foreign_owner_and_scope_have_no_effect():
    plan=p.build_plan(**fixture());host=Host(plan)
    with pytest.raises(PermissionError,match="OWNER"):
        p.transact(plan,"foreign",host=host)
    with pytest.raises(PermissionError,match="LIVE_SCOPE_CHANGED"):
        p.transact(replace(plan,reviewed_sha="c"*40),p.OWNER_OID,host=host)
    assert not host.intent and not host.log and host.files==host.before


def test_root_created_directory_exact_mode_under_restrictive_umask(tmp_path,monkeypatch):
    import os
    import stat
    from tools import owner_objective_current_install as installer
    if os.geteuid()!=0:
        pytest.skip("Disposable UID0 directory test runs in existing CI root job")
    monkeypatch.setattr(installer,"root_dir",lambda path: (
        path==tmp_path or (_ for _ in ()).throw(PermissionError("outside fixture"))))
    path=tmp_path/"kernel"
    previous=os.umask(0o077)
    try:
        installer.Host.create_directory(None,path,0,0o755)
        assert stat.S_IMODE(path.stat().st_mode)==0o755
        assert os.umask(0o077)==0o077
        path.rmdir()
        def fail(*args,**kwargs):
            raise OSError("injected mkdir failure")
        monkeypatch.setattr(Path,"mkdir",fail)
        with pytest.raises(OSError,match="injected mkdir failure"):
            installer.Host.create_directory(None,path,0,0o755)
        assert os.umask(0o077)==0o077
        assert not path.exists()
    finally:os.umask(previous)


def test_root_file_compare_replace_and_exact_restore(tmp_path,monkeypatch):
    import os
    from tools import owner_objective_current_install as installer
    if os.geteuid()!=0:
        pytest.skip("Disposable UID0 file test runs in existing CI root job")
    monkeypatch.setattr(installer,"root_dir",lambda path: (
        path==tmp_path or (_ for _ in ()).throw(PermissionError("outside fixture"))))
    path=tmp_path/"file"
    installer.write_root(path,None,b"before",0o600)
    installer.write_root(path,b"before",b"after",0o600)
    with pytest.raises(PermissionError,match="BEFORE_IMAGE_CHANGED"):
        installer.write_root(path,b"before",b"foreign",0o600)
    assert installer.read(path,0,0o600)==b"after"
    installer.write_root(path,b"after",b"before",0o600)
    assert installer.read(path,0,0o600)==b"before"
    link=tmp_path/"link"
    link.symlink_to(path)
    with pytest.raises(PermissionError):
        installer.read(link,0,0o600)
    assert path.read_bytes()==b"before"

@pytest.mark.parametrize("change", [
    {"jason_owner_identity":"person-al"},
    {"microsoft_admin_jason_owner_authority":True},
    {"enabled":False},
    {"approval_per_exact_action":False},
])
def test_initial_install_rejects_owner_configuration_conflict(change):
    args=fixture()
    doc=json.loads(args["source"][p.OWNER_POLICY_SOURCE])
    args["source"][p.OWNER_POLICY_SOURCE]=p.canonical({**doc,**change})
    with pytest.raises(PermissionError,match="OWNER_POLICY_BINDING"):
        p.build_plan(**args)


def test_root_executor_retains_sandbox_and_fixed_uid_drop():
    repo = Path(__file__).resolve().parents[2]
    source = (repo / p.UNIT_SOURCES[Path("/etc/systemd/system") / p.UNITS[0]]).read_text()
    settings = dict(line.split("=", 1) for line in source.splitlines()
                    if "=" in line and not line.startswith("#"))
    assert settings["AmbientCapabilities"] == "CAP_SETUID"
    assert settings["NoNewPrivileges"] == "yes"
    assert settings["RestrictAddressFamilies"] == "AF_UNIX AF_INET AF_INET6"
    assert settings["ProtectSystem"] == "strict"
    assert settings["ProtectHome"] == "read-only"
    assert settings["PrivateTmp"] == "yes"
    assert settings["User"] == settings["Group"] == "root"


@pytest.fixture
def rollback_lineage(tmp_path, monkeypatch):
    import sqlite3
    from tools import owner_objective_current_install as installer
    ledger = tmp_path / "ledger"
    ledger.mkdir(mode=0o700)
    authority = tmp_path / "authority.sqlite3"
    with sqlite3.connect(authority) as db:
        db.execute("CREATE TABLE authority_grants(grant_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
    monkeypatch.setattr(p, "LEDGER", ledger)
    monkeypatch.setattr(p, "AUTHORITY", authority)
    monkeypatch.setattr(installer, "root_dir", lambda path: (
        path == ledger or (_ for _ in ()).throw(PermissionError("outside fixture"))))
    def read(path, uid, mode, **kwargs):
        assert path.parent == ledger and uid == 0 and mode == 0o400
        return path.read_bytes()
    monkeypatch.setattr(installer, "read", read)
    host = installer.Host(p, "a"*40, "b"*40)

    def record(parent=None, status="rollback_verified", grant_status="revoked",
               actor=p.OWNER_OID, seed="a"):
        args = fixture()
        args["source_sha"] = seed*40
        if parent is not None:
            args["evidence"]["prior_rollback_scope_sha256"] = parent
        plan = p.build_plan(**args)
        intent = {"scope":plan.scope(),"scope_sha256":plan.digest,"owner_oid":actor}
        (ledger / (plan.digest+".intent.json")).write_bytes(p.canonical(intent))
        if status is not None:
            result = {"scope_sha256":plan.digest,"status":status}
            (ledger / (plan.digest+".result.json")).write_bytes(p.canonical(result))
        if grant_status is not None:
            with sqlite3.connect(authority) as db:
                for g in plan.grants:
                    db.execute("INSERT OR REPLACE INTO authority_grants VALUES (?,?)",
                               (g["grant_id"],json.dumps(dict(g,status=grant_status))))
        return plan
    return host,record,ledger,authority


def test_verified_rollback_allows_fresh_exact_enrollment_not_grant_revival(rollback_lineage):
    host,record,_,_ = rollback_lineage
    assert host.prior_rollback_scope() is None
    first = record()
    assert host.prior_rollback_scope() == first.digest
    successor = record(first.digest, status="interrupted_rollback_verified")
    assert host.prior_rollback_scope() == successor.digest
    assert set(g["grant_id"] for g in first.grants).isdisjoint(
        g["grant_id"] for g in successor.grants)
    for old, new in zip(first.grants, successor.grants):
        assert {k:v for k,v in old.items() if k!="grant_id"} == {
            k:v for k,v in new.items() if k!="grant_id"}
    assert len(p.exact_grants(p.OPERATIONS,successor.digest)) == len(first.grants)
    assert set(g["grant_id"] for g in successor.grants).isdisjoint(
        g["grant_id"] for g in p.exact_grants(p.OPERATIONS,successor.digest))


@pytest.mark.parametrize("status,grant_status,actor,error", [
    (None,"revoked",p.OWNER_OID,"HISTORICAL_ENROLLMENT_UNRESOLVED"),
    ("activation_verified","active",p.OWNER_OID,"HISTORICAL_ENROLLMENT_NOT_ROLLED_BACK"),
    ("rollback_verified","active",p.OWNER_OID,"HISTORICAL_GRANT_NOT_REVOKED"),
    ("rollback_verified","revoked","foreign","HISTORICAL_ENROLLMENT_INTENT"),
])
def test_historical_enrollment_must_be_exact_terminal_rollback(
        rollback_lineage,status,grant_status,actor,error):
    host,record,_,_ = rollback_lineage
    record(status=status,grant_status=grant_status,actor=actor)
    with pytest.raises(PermissionError,match=error):
        host.prior_rollback_scope()


def test_historical_enrollment_fork_fails_closed(rollback_lineage):
    host,record,_,_ = rollback_lineage
    first=record()
    record(first.digest,seed="b")
    record(first.digest,seed="c")
    with pytest.raises(PermissionError,match="HISTORICAL_LINEAGE_FORK"):
        host.prior_rollback_scope()


def test_historical_grants_allow_absent_after_early_failure(rollback_lineage):
    host,record,_,_ = rollback_lineage
    first=record(grant_status=None)
    assert host.prior_rollback_scope() == first.digest


def test_rollback_clears_only_exact_failed_executor(monkeypatch):
    from tools import owner_objective_current_install as installer
    host = installer.Host(p,"a"*40,"b"*40)
    calls=[]
    states=iter(("failed","inactive"))
    monkeypatch.setattr(installer,"state",lambda unit: next(states))
    monkeypatch.setattr(installer,"systemctl",lambda *args: calls.append(args))
    host.stop_verified_executor_for_rollback()
    assert calls == [("stop",p.UNITS[0]),("reset-failed",p.UNITS[0])]


def test_interrupted_rollback_clears_only_removed_executor(monkeypatch):
    from tools import owner_objective_current_install as installer
    host=installer.Host(p,"a"*40,"b"*40)
    calls=[]
    states=iter(("failed","inactive"))
    monkeypatch.setattr(installer,"state",lambda unit: next(states))
    def ctl(*args):
        calls.append(args)
        if args[0]=="show":
            return b"LoadState=not-found\nFragmentPath=\nDropInPaths=\n"
        return b""
    monkeypatch.setattr(installer,"systemctl",ctl)
    host.clear_removed_executor_failure()
    assert calls[-1]==("reset-failed",p.UNITS[0])
    monkeypatch.setattr(installer,"state",lambda unit:"failed")
    calls.clear()
    def foreign(*args):
        calls.append(args)
        return b"LoadState=loaded\nFragmentPath=/etc/systemd/system/foreign.service\nDropInPaths=\n"
    monkeypatch.setattr(installer,"systemctl",foreign)
    with pytest.raises(PermissionError,match="FOREIGN_REMOVED_EXECUTOR"):
        host.clear_removed_executor_failure()
    assert len(calls)==1 and calls[0][0]=="show"


def test_successor_enrollment_rejects_conflicting_active_grants(tmp_path,monkeypatch):
    import sqlite3
    from tools import owner_objective_current_install as installer
    authority=tmp_path/"authority.sqlite3"
    bindings=tmp_path/"bindings.sqlite3"
    approvals=tmp_path/"approvals.sqlite3"
    monkeypatch.setattr(p,"AUTHORITY",authority)
    monkeypatch.setattr(p,"BINDINGS",bindings)
    monkeypatch.setattr(p,"APPROVAL_DB",approvals)
    with sqlite3.connect(bindings) as db:
        db.execute("CREATE TABLE microsoft_identity_bindings(microsoft_tenant_id TEXT,microsoft_object_id TEXT,jason_identity_id TEXT,client_id TEXT,status TEXT)")
        db.execute("INSERT INTO microsoft_identity_bindings VALUES (?,?,?,?,?)",
                   (p.TENANT,p.OWNER_OID,p.OWNER,None,"active"))
    with sqlite3.connect(authority) as db:
        db.execute("CREATE TABLE identities(identity_id TEXT PRIMARY KEY,payload TEXT)")
        db.execute("CREATE TABLE authority_grants(grant_id TEXT PRIMARY KEY,payload TEXT)")
        for subject,kind in ((p.OWNER,"human"),(p.SERVICE,"service")):
            db.execute("INSERT INTO identities VALUES (?,?)",(subject,json.dumps(
                dict(identity_id=subject,identity_type=kind,organization_id="aot",status="active"))))
    with sqlite3.connect(approvals) as db:
        db.execute("CREATE TABLE universal_plan_progress(state TEXT)")
    host=installer.Host(p,"a"*40,"b"*40)
    grants=p.exact_grants(p.OPERATIONS,"c"*64)
    host.identity(grants)
    foreign=dict(grants[0],grant_id="foreign")
    with sqlite3.connect(authority) as db:
        db.execute("INSERT INTO authority_grants VALUES (?,?)",("foreign",json.dumps(foreign)))
    with pytest.raises(PermissionError,match="CONFLICTING_ACTIVE_NATIVE_GRANT"):
        host.identity(grants)
    with sqlite3.connect(authority) as db:
        db.execute("UPDATE authority_grants SET payload=? WHERE grant_id=?",
                   (json.dumps(dict(foreign,status="revoked")),"foreign"))
    host.identity(grants)
    with sqlite3.connect(authority) as db:
        for grant in grants:
            db.execute("INSERT INTO authority_grants VALUES (?,?)",(grant["grant_id"],json.dumps(grant)))
    host.identity(grants,installed=True)
    with sqlite3.connect(authority) as db:
        db.execute("UPDATE authority_grants SET payload=? WHERE grant_id=?",
                   (json.dumps(foreign),"foreign"))
    with pytest.raises(PermissionError,match="CONFLICTING_ACTIVE_NATIVE_GRANT"):
        host.identity(grants,installed=True)


def test_real_systemd_executor_identity_drop_in_disposable_ci():
    """Exercise the reviewed unit settings on a real disposable systemd host."""
    import os
    import pwd
    import subprocess
    import uuid
    if os.environ.get("JASON_TEST_REAL_SYSTEMD_SANDBOX")!="1":
        pytest.skip("Only the existing disposable root CI job may run this transient unit")
    assert os.geteuid()==0
    account=pwd.getpwnam("nobody")
    assert account.pw_uid!=0 and account.pw_gid!=0
    repo=Path(__file__).resolve().parents[2]
    source=(repo/p.UNIT_SOURCES[Path("/etc/systemd/system")/p.UNITS[0]]).read_text()
    settings=dict(line.split("=",1) for line in source.splitlines()
                  if "=" in line and not line.startswith("#"))
    props=("User","Group","UMask","NoNewPrivileges","PrivateTmp","ProtectSystem",
           "ProtectHome","RestrictAddressFamilies","AmbientCapabilities")
    script="""import json,os,pwd,subprocess
probe = '''
import json,os
data = {k.strip():v.strip() for k,v in
        (line.split(":",1) for line in open("/proc/self/status")
         if line.startswith(("CapEff:","CapPrm:","CapAmb:","NoNewPrivs:")))}
print(json.dumps(dict(uid=os.geteuid(),gid=os.getegid(),status=data)))
'''
child=subprocess.run(["/usr/sbin/runuser","-u","nobody","--","/usr/bin/python3","-I","-B","-c",probe],
                     capture_output=True,text=True,timeout=15)
assert child.returncode==0,child.stderr
result=json.loads(child.stdout)
account=pwd.getpwnam("nobody")
assert result["uid"]==account.pw_uid and result["gid"]==account.pw_gid
assert result["uid"]!=0 and result["gid"]!=0
assert result["status"]["NoNewPrivs"]=="1"
assert all(int(result["status"][k],16)==0 for k in ("CapEff","CapPrm","CapAmb"))
print("FIXED_UID_DROP_WITHOUT_CAPABILITIES_VERIFIED")
"""
    cmd=["/usr/bin/systemd-run","--wait","--pipe","--collect",
         "--unit=jason-disposable-owner-identity-"+uuid.uuid4().hex,"-p","Type=oneshot"]
    for key in props:
        cmd.extend(("-p",key+"="+settings[key]))
    cmd.extend(("/usr/bin/python3","-I","-B","-c",script))
    result=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
    assert "FIXED_UID_DROP_WITHOUT_CAPABILITIES_VERIFIED" in result.stdout


def successor_fixture():
    original=p.build_plan(**fixture())
    observed={f.path:f.after for f in original.files if f.path in p.SUCCESSOR_TARGETS}
    source={name:observed[p.TRUSTED/name] for name in p.TRUSTED_FILES}
    source["tools/owner_objective_root_worker.py"]+=b"\n# reviewed successor\n"
    return dict(source_sha="c"*40,reviewed_sha="d"*40,observed=observed,
                source=source,prior_grants=original.grants,
                evidence={"prior_activation_scope":original.digest,
                          "native":original.evidence["native"],"unchanged_files":{}})


def test_successor_preserves_existing_policy_and_authority():
    args=successor_fixture()
    original=deepcopy(args["observed"])
    plan=p.build_successor_plan(**args)
    files={f.path:f for f in plan.files}
    before=json.loads(files[p.APPROVAL_POLICY].before)
    after=json.loads(files[p.APPROVAL_POLICY].after)
    expected=deepcopy(before)
    expected["policy_version"]+="+controller-maintenance-v1"
    route=expected["organizations"]["aot"]["routes"][-1]
    route["registry_metadata"]["operation"]=["promote","upgrade"]
    assert after==expected
    config=json.loads(files[p.CONFIG].after)
    registration=json.loads(files[p.REGISTRATION].after)
    assert config["operations"]==list(p.SUCCESSOR_OPERATIONS)
    assert config["controller_reviewed_offers"] is True
    assert registration==p.registration_for(config)
    assert len(config["required_grants_sha256"])==4
    assert plan.prior_grants==args["prior_grants"]
    assert plan.grants==p.exact_grants(("coordinated-controller",))
    assert config["policy_digest"]==p.hash_bytes(files[p.APPROVAL_POLICY].after)
    assert files[p.EXECUTOR_UNIT].after==p.maintenance_unit(files[p.EXECUTOR_UNIT].before)
    assert files[p.EXECUTOR_UNIT].before.count(b"NoNewPrivileges=yes")==1
    assert files[p.EXECUTOR_UNIT].after.count(b"NoNewPrivileges=yes")==1
    assert p.APPROVAL_DB not in files and p.NATIVE_POLICY not in files and p.HOST_POLICY not in files
    assert plan.files[-1].path==p.REGISTRATION
    assert plan.scope()["reload_same_containers"]==list(p.CONSUMERS)
    assert not plan.scope()["production_container_replacement_allowed"]
    assert not plan.scope()["provider_mutations_allowed"] and not plan.scope()["standing_authority"]
    assert args["observed"]==original
    assert replace(plan,evidence={**plan.evidence,"prior_activation_scope":"e"*64}).digest!=plan.digest


@pytest.mark.parametrize("fault",["registration","policy","trusted","grant","unit","predecessor","foreign_file"])
def test_successor_rejects_changed_or_unreviewed_baseline(fault):
    args=successor_fixture(); observed=args["observed"]
    if fault=="registration":
        row=json.loads(observed[p.REGISTRATION]);row["ready"]=False
        observed[p.REGISTRATION]=p.canonical(row)
    elif fault=="policy":
        row=json.loads(observed[p.APPROVAL_POLICY])
        row["organizations"]["aot"]["routes"][-1]["registry_metadata"]["operation"]=["promote","upgrade","other"]
        observed[p.APPROVAL_POLICY]=p.canonical(row)
        cfg=json.loads(observed[p.CONFIG]);cfg["policy_digest"]=p.hash_bytes(observed[p.APPROVAL_POLICY])
        observed[p.CONFIG]=p.canonical(cfg)
        observed[p.REGISTRATION]=p.canonical(p.registration_for(cfg))
    elif fault=="trusted": observed[p.TRUSTED/p.TRUSTED_FILES[0]]=b"foreign"
    elif fault=="grant":
        args["prior_grants"]=tuple(dict(g,approval_required=False) for g in args["prior_grants"])
    elif fault=="unit": observed[p.EXECUTOR_UNIT]=b"foreign"
    elif fault=="predecessor": args["evidence"]["prior_activation_scope"]="invalid"
    else: observed[Path("/etc/foreign")]=b"foreign"
    with pytest.raises(PermissionError):
        p.build_successor_plan(**args)


class SuccessorPort(Host):
    def __init__(self,plan,fault=None):
        super().__init__(plan,fault)
        self.grants=list(plan.prior_grants)
        self.consumers=True
        self.ready=True
        self.root_path=True
    def pause_successor(self):
        self.root_path=False
        self.pause_existing()
    def install_successor_grants(self,plan):
        self.grants.extend(plan.grants);self.event("successor-grants")
    def stop_consumers(self,plan):
        self.consumers=False;self.event("stop-consumers")
    def apply_file(self,file):
        assert self.files.get(file.path)==file.before and not self.consumers and not self.root_path
        self.files[file.path]=file.after
        if file.path==p.REGISTRATION:
            assert self.listeners and len(self.grants)==4
        self.event("file")
    def verify_successor(self,plan):
        assert not self.root_path and self.listeners
        assert self.files=={f.path:f.after for f in plan.files}
        self.consumers=True;self.root_path=True
        self.event("verify")
    def rollback_successor(self,plan):
        self.rollback(plan)
        self.consumers=self.root_path=self.ready=True
        self.grants=list(plan.prior_grants)


def test_successor_transaction_all_effect_boundaries_restore_original():
    plan=p.build_successor_plan(**successor_fixture())
    good=SuccessorPort(plan)
    p.transact_successor(plan,p.OWNER_OID,host=good)
    assert good.outcome=="successor_activation_verified"
    assert good.log[0]=="intent" and good.log[-1]=="verify"
    assert good.grants==list(plan.prior_grants+plan.grants)
    assert good.consumers and good.root_path and good.listeners
    for n in range(1,good.effects+1):
        host=SuccessorPort(plan,n)
        with pytest.raises(RuntimeError,match="fault:"):
            p.transact_successor(plan,p.OWNER_OID,host=host)
        assert host.outcome=="successor_rollback_verified" and host.files==host.before
        assert host.grants==list(plan.prior_grants)
        assert host.consumers and host.root_path and host.listeners
    host=SuccessorPort(plan)
    with pytest.raises(PermissionError,match="SUCCESSOR_OWNER"):
        p.transact_successor(plan,"foreign",host=host)
    with pytest.raises(PermissionError,match="SUCCESSOR_LIVE_SCOPE_CHANGED"):
        p.transact_successor(replace(plan,reviewed_sha="e"*40),p.OWNER_OID,host=host)
    assert not host.intent and not host.log


def test_successor_host_requires_verified_exact_predecessor(tmp_path,monkeypatch):
    import sqlite3
    from tools import owner_objective_current_install as installer
    ledger=tmp_path/"ledger";ledger.mkdir()
    authority=tmp_path/"authority.db"
    with sqlite3.connect(authority) as db:
        db.execute("CREATE TABLE authority_grants(grant_id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
    monkeypatch.setattr(p,"LEDGER",ledger)
    monkeypatch.setattr(p,"AUTHORITY",authority)
    monkeypatch.setattr(installer,"root_dir",lambda path: None if path==ledger else pytest.fail("foreign directory"))
    monkeypatch.setattr(installer,"read",lambda path,*a,**kw:path.read_bytes())
    original=p.build_plan(**fixture())
    observed={f.path:f.after for f in original.files if f.path in p.SUCCESSOR_TARGETS}
    args=successor_fixture()
    args["observed"]=observed
    args["evidence"]["prior_activation_scope"]=original.digest
    successor=p.build_successor_plan(**args)
    def retain(plan,status):
        (ledger/(plan.digest+".intent.json")).write_bytes(p.canonical(
            dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=p.OWNER_OID)))
        (ledger/(plan.digest+".result.json")).write_bytes(p.canonical(
            dict(scope_sha256=plan.digest,status=status)))
    retain(original,"activation_verified")
    host=installer.SuccessorHost(p,"c"*40,"d"*40)
    assert host.history(observed)==(original.digest,original.grants,None)
    retain(successor,"successor_rollback_verified")
    assert host.history(observed)==(original.digest,original.grants,successor.digest)
    with sqlite3.connect(authority) as db:
        g=successor.grants[0]
        db.execute("INSERT INTO authority_grants VALUES (?,?)",(g["grant_id"],json.dumps(g)))
    with pytest.raises(PermissionError,match="HISTORICAL_GRANT_ACTIVE"):
        host.history(observed)
    with sqlite3.connect(authority) as db:
        db.execute("UPDATE authority_grants SET payload=?",(json.dumps(dict(g,status="revoked")),))
    assert host.history(observed)[2]==successor.digest
    with pytest.raises(PermissionError,match="PREDECESSOR_BYTES"):
        host.history({**observed,p.EXECUTOR_UNIT:b"foreign"})
    (ledger/(successor.digest+".result.json")).unlink()
    with pytest.raises(OSError):
        host.history(observed)


def test_successor_recovery_reconstructs_only_exact_retained_scope(tmp_path,monkeypatch):
    from tools import owner_objective_current_install as installer
    import base64
    plan=p.build_successor_plan(**successor_fixture())
    ledger=tmp_path/"ledger";ledger.mkdir()
    monkeypatch.setattr(p,"LEDGER",ledger)
    monkeypatch.setattr(installer,"read",lambda path,*a,**kw:path.read_bytes())
    host=installer.SuccessorHost(p,plan.source_sha,plan.reviewed_sha)
    row=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=p.OWNER_OID,
        images=[dict(path=str(f.path),before=base64.b64encode(f.before).decode(),
                     after=base64.b64encode(f.after).decode()) for f in plan.files])
    path=ledger/(plan.digest+".intent.json")
    path.write_bytes(p.canonical(row))
    assert host.retained_successor(plan.digest)==plan
    bad=deepcopy(row);bad["images"][0]["before"]=base64.b64encode(b"foreign").decode()
    path.write_bytes(p.canonical(bad))
    with pytest.raises(PermissionError,match="RECOVERY_MATERIAL"):
        host.retained_successor(plan.digest)
    path.write_bytes(p.canonical(row))
    (ledger/(plan.digest+".result.json")).touch()
    with pytest.raises(PermissionError,match="RECOVERY_SCOPE"):
        host.retained_successor(plan.digest)


def refresh_fixture():
    prior=p.build_successor_plan(**successor_fixture())
    observed={f.path:f.after for f in prior.files if f.path in p.REFRESH_TARGETS}
    source={name:observed[p.TRUSTED/name] for name in p.TRUSTED_FILES}
    source["tools/pmv4_teams_objective_store.py"]+=b"\n# reviewed retained-claim repair\n"
    cfg=json.loads(observed[p.CONFIG])
    return dict(source_sha="e"*40,reviewed_sha="f"*40,observed=observed,source=source,
        grants=prior.prior_grants+prior.grants,evidence=dict(predecessor_scope=prior.digest,
            policy_digest=cfg["policy_digest"],native={"native_intent_present":False,"peers":{"runtime":"exact"}},
            unchanged_files={},gates={"breaker_state":"closed"}))


def test_closure_refresh_changes_only_existing_pins_and_reviewed_code():
    args=refresh_fixture()
    plan=p.build_refresh_plan(**args)
    changed={f.path for f in plan.files if f.before!=f.after}
    assert changed=={p.CONFIG,p.REGISTRATION,p.TRUSTED/"tools/pmv4_teams_objective_store.py"}
    files={f.path:f for f in plan.files}
    before=json.loads(files[p.CONFIG].before)
    after=json.loads(files[p.CONFIG].after)
    assert {k:v for k,v in before.items() if k not in ("source_sha","files_sha256")}=={
        k:v for k,v in after.items() if k not in ("source_sha","files_sha256")}
    assert plan.grants==args["grants"]
    assert p.APPROVAL_DB not in files and p.APPROVAL_POLICY not in files
    assert p.EXECUTOR_UNIT not in files and p.NATIVE_POLICY not in files
    assert plan.files[-1].path==p.REGISTRATION
    assert plan.scope()["temporarily_paused_listeners"]==[p.UNITS[1]]
    assert not plan.scope()["production_container_replacement_allowed"]
    assert not plan.scope()["provider_mutations_allowed"] and not plan.scope()["standing_authority"]


@pytest.mark.parametrize("fault",["wrong_pin","foreign_file","wrong_grant","policy_drift","wrong_registration","no_delta"])
def test_closure_refresh_rejects_unreviewed_baseline(fault):
    args=refresh_fixture();obs=args["observed"]
    if fault=="wrong_pin":obs[p.TRUSTED/p.TRUSTED_FILES[0]]=b"foreign"
    elif fault=="foreign_file":args["source"]["tools/arbitrary.py"]=b"foreign"
    elif fault=="wrong_grant":args["grants"]=tuple(dict(g,approval_required=False) for g in args["grants"])
    elif fault=="policy_drift":args["evidence"]["policy_digest"]="0"*64
    elif fault=="wrong_registration":
        reg=json.loads(obs[p.REGISTRATION]);reg["contracts"]=[]
        obs[p.REGISTRATION]=p.canonical(reg)
    else:args["source"]={n:obs[p.TRUSTED/n] for n in p.TRUSTED_FILES}
    with pytest.raises(PermissionError):p.build_refresh_plan(**args)


@pytest.mark.parametrize("ready,fault", [
    (ready, fault) for ready in (False, True) for fault in (None, "native", "drift", "authority")
] + [(True, "worker"), (True, "receipt"), (True, "missing")])
def test_refresh_recovery_checks_live_state_before_recording(tmp_path, monkeypatch, ready, fault):
    from tools import owner_objective_current_install as installer
    from tools import scoped_backport_four_unit_drift_reconcile as guard

    plan = p.build_refresh_plan(**refresh_fixture())
    host = installer.RefreshHost(p, plan.source_sha, plan.reviewed_sha)
    monkeypatch.setattr(p, "LEDGER", tmp_path)
    images = {f.path: f.after if ready else f.before for f in plan.files}
    if ready:
        receipt = tmp_path / (plan.digest + ".ready.json")
        images[receipt] = p.canonical(dict(scope_sha256="0"*64 if fault == "receipt" else plan.digest,
                                            status="refresh_ready_verified"))
        receipt.write_bytes(images[receipt])
    if fault == "missing":
        del images[p.CONFIG]
    events = []
    monkeypatch.setattr(installer.os.path, "lexists", images.__contains__)
    monkeypatch.setattr(installer, "read", lambda path, *a, **kw: images[path])
    monkeypatch.setattr(host, "preserved", lambda cfg: ({}, () if fault == "authority" else plan.grants))
    monkeypatch.setattr(host, "native_observation", lambda: {} if fault == "native" else plan.evidence["native"])
    monkeypatch.setattr(guard, "eval_guard", lambda _: dict(status="pass", problems=["drift"] if fault == "drift" else []))
    monkeypatch.setattr(host, "pause_refresh", lambda: pytest.fail("unnecessary pause"))
    monkeypatch.setattr(host, "apply_file", lambda _: pytest.fail("unexpected file replacement"))
    monkeypatch.setattr(host, "resume_refresh", lambda: events.append("resumed"))
    monkeypatch.setattr(host, "record_result", lambda plan, status: events.append(status))

    def worker(*argv, **kwargs):
        assert argv[-1] == "--verify-only" and ready
        events.append("worker")
        if fault == "worker":
            return b'{"status":"unverified"}'
        return p.canonical(dict(status="native_approval_worker_verified", source_sha=plan.source_sha,
                                policy_digest=plan.evidence["policy_digest"]))

    monkeypatch.setattr(installer, "run", worker)
    if fault:
        code = {"native": "NATIVE_OR_PLAN_CHANGED", "drift": "INDEPENDENT_DRIFT",
                "authority": "AUTHORITY_CHANGED", "worker": "ROOT_WORKER_READBACK",
                "receipt": "READY_SCOPE", "missing": "REFRESH_REQUIRED_FILE_MISSING"}[fault]
        with pytest.raises(PermissionError, match=code):
            host.recover_refresh(plan)
        expected = ["worker"] if fault == "worker" else []
        assert events == expected
        return
    outcome = "refresh_verified_recovered" if ready else "refresh_interrupted_rollback_verified"
    assert host.recover_refresh(plan) == outcome
    assert events == (["worker"] if ready else []) + ["resumed", outcome]


def test_refresh_recovery_resumes_partial_rollback_without_rewriting_files(tmp_path, monkeypatch):
    from tools import owner_objective_current_install as installer

    plan = p.build_refresh_plan(**refresh_fixture())
    host = installer.RefreshHost(p, plan.source_sha, plan.reviewed_sha)
    monkeypatch.setattr(p, "LEDGER", tmp_path)
    images = {f.path: f.after for f in plan.files}
    changes = [f.path for f in reversed(plan.files) if f.before != f.after]
    writes, results = [], []

    def restore(file):
        assert images[file.path] == file.before
        images[file.path] = file.after
        writes.append(file.path)
        if len(writes) == 1:
            raise RuntimeError("interrupted after restore")

    def verify(plan, *, after):
        assert not after and images == {f.path: f.before for f in plan.files}
        results.append("verified")

    monkeypatch.setattr(installer.os.path, "lexists", images.__contains__)
    monkeypatch.setattr(installer, "read", lambda path, *a: images[path])
    monkeypatch.setattr(host, "apply_file", restore)
    monkeypatch.setattr(host, "pause_refresh", lambda: None)
    monkeypatch.setattr(host, "verify_refresh", verify)
    monkeypatch.setattr(host, "resume_refresh", lambda: results.append("resumed"))
    monkeypatch.setattr(host, "record_result", lambda plan, status: results.append(status))
    with pytest.raises(RuntimeError, match="interrupted after restore"):
        host.recover_refresh(plan)
    assert not results
    host.recover_refresh(plan)
    assert writes == changes
    assert results == ["verified", "resumed", "refresh_interrupted_rollback_verified"]


class RefreshPort(Host):
    def __init__(self,plan,fault=None):
        super().__init__(plan,fault)
        self.grants=list(plan.grants)
    def inspect_for_teams(self,plan,reference):
        assert self.locked and reference["claim_id"]
        return self.inspect()
    def record_teams_refresh_intent(self,plan,reference):
        assert self.locked and not self.intent and plan==self.plan
        assert reference["step_index"]==0 and reference["claim_id"]
        self.reference=reference
        self.intent=True;self.log.append("intent")
    def readback_teams_refresh(self,plan,reference):
        assert self.locked and self.reference==reference
        assert self.listeners and self.ready and self.outcome=="refresh_verified"
        assert self.files=={f.path:f.after for f in plan.files}
        return dict(status="verified",
            **{k:reference[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
            candidate_sha=plan.source_sha,scope_sha256=plan.digest,manifest_sha256=plan.digest)
    def pause_refresh(self):
        self.listeners=False;self.event("pause")
    def apply_file(self,file):
        assert not self.listeners and self.files[file.path]==file.before
        self.files[file.path]=file.after;self.event("file")
    def verify_refresh(self,plan,*,after):
        assert self.files=={f.path:f.after if after else f.before for f in plan.files}
        assert not self.listeners and self.grants==list(plan.grants)
        self.event("verify")
    def record_refresh_ready(self,plan):
        self.event("ready");self.ready=True
    def refresh_ready_retained(self,plan):return self.ready
    def resume_refresh(self):
        assert self.ready
        self.event("resume");self.listeners=True
    def rollback_refresh(self,plan):
        assert not self.ready
        self.files=deepcopy(self.before);self.listeners=True
        self.log.append("rollback")


@pytest.fixture
def signed_refresh_factory(case,tmp_path):
    def make():
        plan=p.build_refresh_plan(**refresh_fixture())
        profile=p.refresh_profile(plan)
        enrolled,envelope,sign,verify=case
        material=deepcopy(enrolled["material"])
        material["requests"]=[{**material["requests"][0],**profile.expected_steps()[0],
                               "principal_id":p.SERVICE}]
        material["scope"].update(policy_digest=profile.policy_digest,
            allowed_capabilities=[profile.steps[0]["capability_name"]],
            expires_at=(NOW+timedelta(minutes=10)).isoformat())
        ports={**verify.ports,"policy_digest":profile.policy_digest,
               "allowed_components":frozenset({profile.component_id}),
               "registered_profiles":(profile,)}
        registry={k:ports[k] for k in ("policy_digest","allowed_components","registered_profiles")}
        path=tmp_path/("root-"+str(len(list(tmp_path.iterdir()))));path.mkdir(mode=0o700)
        store=RootObjectiveStore(root=path,production=False)
        aid=enrolled["approval_id"]
        staged=store.stage(approval_id=aid,material=material,at=NOW-timedelta(seconds=10),
            allowed_requesters=frozenset({p.SERVICE}),native_preflight=lambda _:True,**registry)
        store.record_delivery(approval_id=aid,provider_message_id=enrolled["provider_message_id"],**registry)
        envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"]
        sign()
        args=dict(approval_id=aid,step_index=0,signed_envelope=envelope,
                  at=NOW,verify_ports=ports,native_preflight=lambda *a:True)
        claim=store.claim(**args)
        clock=[NOW]
        decision=p.SignedRefreshDecision(store=store,approval_id=aid,signed_envelope=envelope,
            verify_ports=ports,clock=lambda:clock[0])
        return plan,decision,claim,clock,ports
    return make


@pytest.fixture
def signed_refresh(signed_refresh_factory):
    return signed_refresh_factory()


def test_closure_refresh_rolls_back_before_ready_and_never_after_ready(signed_refresh_factory):
    plan,decision,claim,_,_=signed_refresh_factory()
    good=RefreshPort(plan)
    result=p.transact_refresh(plan,host=good,decision=decision)
    assert result["status"]=="verified"
    assert good.outcome=="refresh_verified" and good.ready and good.listeners
    assert good.reference["claim_id"]==claim["claim_id"]
    assert decision.store.status(approval_id=decision.approval_id)["state"]=="verified_complete"
    with pytest.raises(PermissionError,match="REFRESH_CLAIM_ALREADY_RESOLVED"):
        p.transact_refresh(plan,host=good,decision=decision)
    for n in range(1,good.effects+1):
        plan,decision,claim,_,_=signed_refresh_factory()
        host=RefreshPort(plan,n)
        with pytest.raises(RuntimeError,match="fault:"):
            p.transact_refresh(plan,host=host,decision=decision)
        if host.ready:
            assert host.outcome is None and host.files=={f.path:f.after for f in plan.files}
        else:
            assert host.outcome=="refresh_rollback_verified" and host.files==host.before
            assert host.listeners
        assert host.grants==list(plan.grants)
    plan,decision,claim,_,_=signed_refresh_factory()
    host=RefreshPort(plan)
    with pytest.raises(PermissionError,match="REFRESH_SIGNED_TEAMS_REQUIRED"):
        p.transact_refresh(plan,host=host,decision=p.OWNER_OID)
    with pytest.raises(PermissionError,match="REFRESH_LIVE_SCOPE_CHANGED"):
        p.transact_refresh(plan,host=RefreshPort(replace(plan,reviewed_sha="0"*40)),decision=decision)
    assert not host.intent and not host.log


@pytest.mark.parametrize("fault",["unregistered","wrong_policy","owner_revoked","expired",
                                   "changed_envelope","wrong_claim","revoked_plan","changed_plan"])
def test_refresh_requires_exact_current_signed_teams_claim(signed_refresh,fault):
    plan,decision,claim,clock,ports=signed_refresh
    host=RefreshPort(plan)
    if fault=="unregistered":ports["registered_profiles"]=()
    elif fault=="wrong_policy":ports["policy_digest"]="0"*64
    elif fault=="owner_revoked":ports["current_owner_identity"]=lambda *a:None
    elif fault=="expired":clock[0]+=timedelta(days=1)
    elif fault=="changed_envelope":
        decision.signed_envelope=deepcopy(decision.signed_envelope)
        decision.signed_envelope["interaction"]["decision"]="deny"
    elif fault=="wrong_claim":decision.approval_id="planapproval-"+"b"*32
    elif fault=="revoked_plan":
        decision.store.revoke_from_root(approval_id=decision.approval_id,verified_revocation_sha256="0"*64)
    else:plan=replace(plan,reviewed_sha="0"*40)
    with pytest.raises((PermissionError,FileNotFoundError)):
        p.transact_refresh(plan,host=host,decision=decision)
    assert not host.intent and not host.log and host.files==host.before


def test_refresh_review_does_not_allow_an_alternative_human_approval(monkeypatch,capsys):
    import sys
    from types import SimpleNamespace
    from tools import owner_objective_current_install as installer
    candidate="a"*40
    plan=SimpleNamespace(digest="b"*64,scope=lambda:{"action":"reviewed"})
    modes=[]
    def verified(*args,**kwargs):
        modes.append(kwargs)
        return object()
    monkeypatch.setattr(installer,"verify_bundle",verified)
    monkeypatch.setattr(installer,"RefreshHost",lambda *args:SimpleNamespace(inspect=lambda:plan))
    monkeypatch.setattr(sys,"argv",["installer","--candidate",candidate,"--reviewed",candidate,"--inspect-refresh"])
    installer.main()
    assert json.loads(capsys.readouterr().out)["status"]=="reviewed_exact_refresh_not_applied"
    monkeypatch.setattr(sys,"argv",["installer","--candidate",candidate,"--reviewed",candidate,
                                   "--apply-refresh","--scope",plan.digest])
    with pytest.raises(PermissionError,match="SIGNED_TEAMS_MAINTENANCE_REQUIRED"):
        installer.main()
    assert all(x["refresh_review"] is True for x in modes)


def test_refresh_readback_loss_reconciles_original_decision_after_expiry(signed_refresh):
    plan,decision,claim,clock,_=signed_refresh
    host=RefreshPort(plan)
    actual=host.readback_teams_refresh
    def lost(*args):
        raise TimeoutError("readback transport lost")
    host.readback_teams_refresh=lost
    with pytest.raises(TimeoutError,match="readback transport lost"):
        p.transact_refresh(plan,host=host,decision=decision)
    assert host.outcome=="refresh_verified"
    assert decision.store.status(approval_id=decision.approval_id)["state"]=="indeterminate"
    clock[0]+=timedelta(days=1)
    with pytest.raises(PermissionError,match="REFRESH_NATIVE_READBACK_REQUIRED"):
        decision.complete(plan,native_readback=lambda _:{"status":"verified"})
    host.readback_teams_refresh=actual
    with host.lock():
        receipt=decision.complete(plan,native_readback=lambda ref:host.readback_teams_refresh(plan,ref))
    assert receipt["claim_id"]==claim["claim_id"]
    assert decision.store.status(approval_id=decision.approval_id)["state"]=="verified_complete"
    assert decision.complete(plan,native_readback=lambda _:pytest.fail("repeat effect"))==receipt


def enrollment_fixture():
    args=refresh_fixture()
    args["evidence"]["native"]["peers"]={"jason-runtime":{"id":"a"*64,"image":"sha256:"+"b"*64}}
    refresh=p.build_refresh_plan(**args)
    prior=p.build_successor_plan(**successor_fixture())
    unit=next(f.after for f in prior.files if f.path==p.EXECUTOR_UNIT)
    policy=next(f.after for f in prior.files if f.path==p.APPROVAL_POLICY)
    repo=Path(__file__).resolve().parents[2]
    anchor={name:(repo/name).read_bytes() for name in p.ANCHOR_FILES}
    for name in set(anchor)&set(p.TRUSTED_FILES):
        anchor[name]=next(f.after for f in refresh.files if f.path==p.TRUSTED/name)
    release=dict(release_id="release-"+"d"*16,candidate_sha="d"*40,rollback_sha="c"*40,
        scope_sha256="e"*64,manifest_sha256="f"*64,candidate_image="sha256:"+"c"*64,
        original_image="sha256:"+"b"*64,original_container_id="a"*64,review_source_sha="e"*40)
    return dict(refresh=refresh,anchor_source=anchor,unit_before=unit,policy_before=policy,runtime_release=release)


def test_enrollment_is_exact_two_phases_and_does_not_authorize_release():
    args=enrollment_fixture()
    plan=p.build_enrollment_plan(**args)
    after={f.path:f.after for f in plan.files}
    cfg=json.loads(after[p.CONFIG])
    assert cfg["operations"]==list(p.SUCCESSOR_OPERATIONS)
    assert p.APPROVAL_POLICY not in after
    assert plan.files[-1].path==p.REGISTRATION
    assert p.ANCHOR_CONFIG in after
    assert json.loads(after[p.ANCHOR_CONFIG])["files_sha256"]=={
        n:p.hash_bytes(args["anchor_source"][n]) for n in p.ANCHOR_FILES}
    unit=after[p.EXECUTOR_UNIT]
    assert unit.count(b"ExecStart=")==1 and str(p.ANCHOR/p.ANCHOR_ENTRY).encode() in unit
    assert b"ProtectSystem=strict" in unit and b"NoNewPrivileges=yes" in unit
    assert b"Restart=on-failure" in unit and str(p.TRUSTED).encode() in unit
    assert {f.path for f in plan.activation_files}=={p.CONFIG,p.REGISTRATION,p.APPROVAL_POLICY}
    active={f.path:f.after for f in plan.activation_files}
    assert json.loads(active[p.CONFIG])["operations"]==list(p.MAINTENANCE_OPERATIONS)
    assert json.loads(active[p.REGISTRATION])["contracts"]==p.registration_for(json.loads(active[p.CONFIG]))["contracts"]
    assert len(plan.new_grants)==2 and all(g["capability"]=="release.approval.maintenance.refresh" for g in plan.new_grants)
    assert all(g["approval_required"]==(g["subject_id"]==p.SERVICE) for g in plan.new_grants)
    assert plan.scope()["production_container_replacement_allowed"] is False
    assert plan.scope()["subsequent_human_decisions"]=="signed-teams-only"
    before=json.loads(args["policy_before"]);updated=json.loads(active[p.APPROVAL_POLICY])
    updated["policy_version"]=before["policy_version"]
    updated["organizations"]["aot"]["routes"][-1]["registry_metadata"]["operation"].remove("refresh")
    assert updated==before


@pytest.mark.parametrize("fault",["foreign_anchor","wrong_image","wrong_id","changed_policy","split_source","bad_unit"])
def test_enrollment_rejects_changed_exact_scope(fault):
    args=enrollment_fixture()
    if fault=="foreign_anchor":args["anchor_source"]["tools/shell.py"]=b"foreign"
    elif fault=="wrong_image":args["runtime_release"]["original_image"]="sha256:"+"0"*64
    elif fault=="wrong_id":args["runtime_release"]["original_container_id"]="0"*64
    elif fault=="changed_policy":args["policy_before"]+=b" "
    elif fault=="split_source":args["anchor_source"]["tools/owner_objective_root_worker.py"]=b"foreign"
    else:args["unit_before"]+=b"Restart=always\n"
    with pytest.raises(PermissionError):
        p.build_enrollment_plan(**args)


class EnrollmentPort(Host):
    def __init__(self,plan,fault=None):
        super().__init__(plan,fault)
        self.markers={}
    def record_enrollment_intent(self,plan,actor):
        self.record_intent(plan,actor)
    def pause_refresh(self):
        self.listeners=False;self.event("pause")
    def resume_refresh(self):
        assert self.markers["phase1-ready"]=="maintenance_anchor_ready_verified"
        self.event("resume");self.listeners=True
    def apply_file(self,file):
        assert not self.listeners and self.files.get(file.path)==file.before
        self.files[file.path]=file.after;self.event("file")
    def verify_enrollment_phase1(self,plan):
        assert self.files=={f.path:f.after for f in plan.files}
        assert not self.listeners and not self.grants
        self.event("verify")
    def enrollment_marker(self,plan,name,status):
        return self.markers.get(name)==status
    def record_enrollment_marker(self,plan,name,status):
        self.event(name);self.markers[name]=status
    def rollback_enrollment_phase1(self,plan):
        assert "phase1-ready" not in self.markers
        self.files=deepcopy(self.before);self.dirs.clear();self.listeners=True
        self.log.append("rollback")


def test_enrollment_phase1_faults_preserve_verified_ready_and_exact_rollback():
    plan=p.build_enrollment_plan(**enrollment_fixture())
    good=EnrollmentPort(plan)
    p.transact_enrollment_phase1(plan,p.OWNER_OID,host=good)
    assert good.listeners and good.markers["phase1-result"]=="maintenance_anchor_installed_waiting_for_teams_runtime"
    for n in range(1,good.effects+1):
        host=EnrollmentPort(plan,n)
        with pytest.raises(RuntimeError,match="fault:"):
            p.transact_enrollment_phase1(plan,p.OWNER_OID,host=host)
        if "phase1-ready" in host.markers:
            assert host.outcome is None and host.files=={f.path:f.after for f in plan.files}
        else:
            assert host.outcome=="maintenance_enrollment_rollback_verified"
            assert host.files==host.before and host.listeners and not host.dirs
    host=EnrollmentPort(plan)
    with pytest.raises(PermissionError,match="ENROLLMENT_OWNER"):
        p.transact_enrollment_phase1(plan,"foreign",host=host)
    assert not host.intent


def test_enrollment_phase2_rejects_unverified_runtime_before_any_effect(monkeypatch):
    from tools import owner_objective_current_install as install
    plan=p.build_enrollment_plan(**enrollment_fixture())
    host=install.EnrollmentHost(p,plan.source_sha,plan.reviewed_sha)
    monkeypatch.setattr(host,"enrollment_marker",lambda *a:True)
    files={f.path:f.after for f in plan.files}
    monkeypatch.setattr(install,"read",lambda path,*a,**k:files[path])
    monkeypatch.setattr(install.os.path,"lexists",lambda path:False)
    monkeypatch.setattr(host,"phase2_gate",lambda *_:(_ for _ in ()).throw(PermissionError("NOT_VERIFIED")))
    monkeypatch.setattr(host,"pause_refresh",lambda:pytest.fail("paused before Teams readback"))
    monkeypatch.setattr(install,"grant_operation",lambda *a:pytest.fail("grant before Teams readback"))
    monkeypatch.setattr(install,"write_root",lambda *a:pytest.fail("wrote before Teams readback"))
    with pytest.raises(PermissionError,match="NOT_VERIFIED"):host.activate(plan)


def test_enrollment_phase2_gate_rejects_unresolved_or_changed_peers(monkeypatch):
    from tools import owner_objective_current_install as install
    plan=p.build_enrollment_plan(**enrollment_fixture())
    host=install.EnrollmentHost(p,plan.source_sha,plan.reviewed_sha)
    proof={"approval_id":"exact-teams","container_id":"b"*64}
    plan.refresh.evidence["native"]["peers"]["jason-mcp"]={"id":"c"*64}
    observed={"peers":{"jason-runtime":{"id":"b"*64},"jason-mcp":{"id":"c"*64}},
              "retained_plans":{"exact-teams":{"status":"verified_complete"}}}
    monkeypatch.setattr(install,"run",lambda *a,**k:p.canonical(proof))
    monkeypatch.setattr(host,"native_observation",lambda:observed)
    monkeypatch.setattr(host,"gates",lambda:True)
    calls=[]
    monkeypatch.setattr(host,"canonical_terminal",lambda approval_id,records:calls.append((approval_id,records)))
    assert host.phase2_gate(plan)==proof
    assert calls==[("exact-teams",observed["retained_plans"])]
    observed["peers"]["jason-mcp"]["id"]="d"*64
    with pytest.raises(PermissionError,match="PROTECTED_PEER_CHANGED"):host.phase2_gate(plan)


def test_maintenance_retry_requires_new_scope_and_grant_ids():
    args=enrollment_fixture()
    first=p.build_enrollment_plan(**args)
    refresh=args["refresh"]
    args["refresh"]=replace(refresh,evidence={**refresh.evidence,
        "prior_maintenance_rollback_scope":first.digest})
    second=p.build_enrollment_plan(**args)
    assert second.digest!=first.digest
    assert {g["grant_id"] for g in first.new_grants}.isdisjoint(
        g["grant_id"] for g in second.new_grants)
    assert second.scope()["refresh_scope"]["observed"]["prior_maintenance_rollback_scope"]==first.digest
