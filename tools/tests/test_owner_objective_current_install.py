"""Initial current-mode activation: exact deltas and recovery with disposable ports."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json

import pytest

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
