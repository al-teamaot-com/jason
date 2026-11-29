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
