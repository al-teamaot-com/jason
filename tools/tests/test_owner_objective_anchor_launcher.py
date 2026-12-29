"""Private immutable launcher fixtures; no installed Root files or live process."""
import base64
import builtins
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import owner_objective_anchor_successor as s
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_maintenance_anchor as anchor
from tools import pmv4_teams_objective_store as store_module
from test_owner_objective_anchor_successor import plan_args,SUCCESSOR_SUFFIX
from test_owner_objective_authority_enrollment import reference,pins as v2_pins


@pytest.fixture
def closure(tmp_path,monkeypatch):
    bootstrap=tmp_path/"bootstrap";generations=tmp_path/"generations"
    bootstrap.mkdir();generations.mkdir()
    monkeypatch.setattr(s,"BOOTSTRAP_ROOT",bootstrap)
    monkeypatch.setattr(s,"GENERATIONS",generations)
    monkeypatch.setattr(s,"BOOTSTRAP_PINS",tmp_path/"bootstrap.json")
    monkeypatch.setattr(anchor,"BOOTSTRAP_ROOT",bootstrap)
    monkeypatch.setattr(anchor,"GENERATIONS",generations)
    monkeypatch.setattr(anchor,"BOOTSTRAP_PINS",s.BOOTSTRAP_PINS)
    monkeypatch.setattr(p,"ANCHOR_CONFIG",tmp_path/"active.json")
    monkeypatch.setattr(anchor,"PINS",p.ANCHOR_CONFIG)
    monkeypatch.setattr(p,"LEDGER",tmp_path/"ledger");p.LEDGER.mkdir()
    monkeypatch.setattr(p,"ANCHOR_HANDOFF",tmp_path/"handoff.json")
    args=plan_args()
    before=json.loads(args["before_pins"])
    before["generation_id"]=before["source_sha"]+"-"+"a"*24
    args["before_pins"]=p.canonical(before)
    plan=s.build_plan(**args)
    def put(path,raw,mode=0o444):
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary=path.with_name(path.name+".fixture-tmp")
        temporary.write_bytes(raw);temporary.chmod(mode);temporary.replace(path)
    for root in (bootstrap,s.generation_root(before),plan.target):
        for name,raw in plan.source.items():
            if root!=plan.target and name==s.ENTRY:raw=raw.removesuffix(SUCCESSOR_SUFFIX)
            put(root/name,raw)
    put(s.BOOTSTRAP_PINS,plan.bootstrap_pins,0o400)
    put(p.ANCHOR_CONFIG,plan.before_pins,0o400)
    aliases={
        Path("/var/lib/jason-owner-release/objectives/maintenance-handoff.json"):p.ANCHOR_HANDOFF,
        Path("/etc/jason-owner-release/native-objective-current-install-ledger")/(plan.digest+".intent.json"):
            p.LEDGER/(plan.digest+".intent.json"),
    }
    def read(path,mode=0o444,maximum=2_000_000):
        path=aliases.get(Path(path),Path(path))
        assert tmp_path in path.parents and not path.is_symlink()
        assert path.stat().st_mode&0o777==mode and path.stat().st_nlink==1
        raw=path.read_bytes();assert 0<len(raw)<=maximum
        return raw
    monkeypatch.setattr(anchor,"pinned_bytes",read)
    monkeypatch.setattr(anchor,"__file__",str(bootstrap/s.ENTRY))
    monkeypatch.setattr(anchor,"state_is_own_executor",lambda _:True)
    row=s.retained_intent(plan,reference())
    put(p.LEDGER/(plan.digest+".intent.json"),p.canonical(row),0o400)
    body=dict(scope_sha256=plan.digest,reference=reference())
    put(p.ANCHOR_HANDOFF,p.canonical(body),0o400)
    return dict(plan=plan,args=args,put=put,read=read,before=before,row=row,root=tmp_path)


def test_bootstrap_closure_verified_before_any_helper_import(closure,monkeypatch):
    x=closure;plan=x["plan"]
    monkeypatch.setattr(anchor.os,"geteuid",lambda:0)
    original_flags=anchor.sys.flags
    class Flags:
        isolated=1
        def __getattr__(self,name):return getattr(original_flags,name)
    monkeypatch.setattr(anchor.sys,"flags",Flags())
    monkeypatch.setattr(anchor.sys,"dont_write_bytecode",True)
    imported=[];original_import=builtins.__import__
    def observed(name,*args,**kwargs):
        if "owner_objective_anchor_successor" in name or "owner_objective_anchor_successor" in str(args):
            imported.append(name)
        return original_import(name,*args,**kwargs)
    monkeypatch.setattr(builtins,"__import__",observed)
    x["put"](s.BOOTSTRAP_ROOT/"tools/owner_objective_ci.py",b"raise RuntimeError('must never load')\n")
    with pytest.raises(PermissionError,match="BOOTSTRAP_PIN_CHANGED"):
        anchor.verify_anchor()
    assert imported==[]


@pytest.mark.parametrize("fault",["extra_python","bytecode","symlink","wrong_hash"])
def test_bootstrap_and_generation_inventory_fail_closed(closure,fault):
    x=closure;plan=x["plan"];root=plan.target
    if fault=="extra_python":x["put"](root/"tools/__init__.py",b"pass\n")
    elif fault=="bytecode":x["put"](root/"tools/__pycache__/hidden.pyc",b"opaque")
    elif fault=="symlink":(root/"tools/unlisted.py").symlink_to(root/s.ENTRY)
    else:x["put"](root/s.ENTRY,b"pass\n")
    with pytest.raises((PermissionError,AssertionError)):
        s.verified_bundle(root,json.loads(plan.after_pins),x["read"])


@pytest.mark.parametrize("active_after,ready",[(False,False),(True,False),(True,True)])
def test_cold_bootstrap_visits_original_generation_before_successor(closure,monkeypatch,active_after,ready):
    x=closure;plan=x["plan"]
    x["put"](p.ANCHOR_CONFIG,plan.after_pins if active_after else plan.before_pins,0o400)
    if ready:x["put"](p.LEDGER/(plan.digest+".ready.json"),p.canonical(dict(
        status="anchor_successor_ready_verified",scope_sha256=plan.digest,teams_claim=reference())),0o400)
    calls=[]
    monkeypatch.setattr(anchor,"exec_verified_generation",lambda value,args=():calls.append((value,args)))
    anchor.route_bootstrap(p,[])
    assert calls==[(x["before"],())]
    assert p.ANCHOR_HANDOFF.exists()


def test_cold_original_bootstrap_plan_recovers_without_successor_exec(closure,monkeypatch):
    x=closure;args=x["args"]
    before=dict(json.loads(args["before_pins"]),generation_id="bootstrap")
    plan=s.build_plan(**dict(args,before_pins=p.canonical(before)))
    x["put"](p.ANCHOR_CONFIG,plan.after_pins,0o400)
    x["put"](p.LEDGER/(plan.digest+".intent.json"),p.canonical(s.retained_intent(plan,reference())),0o400)
    x["put"](p.ANCHOR_HANDOFF,p.canonical(dict(scope_sha256=plan.digest,reference=reference())),0o400)
    monkeypatch.setattr(anchor,"exec_verified_generation",lambda *args:pytest.fail("successor before original recovery"))
    anchor.route_bootstrap(p,[])


def test_unrelated_active_generation_cannot_select_retained_old_code(closure):
    x=closure;foreign=dict(x["before"],generation_id=x["before"]["source_sha"]+"-"+"f"*24)
    x["put"](p.ANCHOR_CONFIG,p.canonical(foreign),0o400)
    with pytest.raises(PermissionError,match="RECOVERY_ACTIVE_GENERATION_DRIFT"):
        anchor.route_bootstrap(p,[])
    with pytest.raises(PermissionError,match="RECOVERY_ACTIVE_GENERATION_DRIFT"):
        s.select_verified_generation(entry_path=s.generation_root(x["before"])/s.ENTRY,
            active_raw=p.canonical(foreign),bootstrap_raw=x["plan"].bootstrap_pins,read_bytes=x["read"])


def test_readonly_bootstrap_routes_current_generation_without_recovery(closure,monkeypatch):
    x=closure;x["put"](p.ANCHOR_CONFIG,x["plan"].after_pins,0o400)
    monkeypatch.setattr(s,"retained_transition",lambda *args:pytest.fail("read-only must not recover"))
    calls=[]
    monkeypatch.setattr(anchor,"exec_verified_generation",lambda value,args=():calls.append((value,args)))
    anchor.route_bootstrap(p,["maintenance-catalogue"])
    assert calls==[(json.loads(x["plan"].after_pins),["maintenance-catalogue"])]


def test_exec_is_fixed_isolated_and_uses_selected_verified_generation(closure,monkeypatch):
    x=closure;plan=x["plan"];calls=[]
    monkeypatch.setattr(anchor.os,"execv",lambda program,args:calls.append((program,args)))
    anchor.exec_verified_generation(json.loads(plan.after_pins))
    assert calls==[("/usr/bin/python3",["/usr/bin/python3","-I","-B",str(plan.target/s.ENTRY)])]
    x["put"](plan.target/s.ENTRY,b"pass\n")
    with pytest.raises(PermissionError):anchor.exec_verified_generation(json.loads(plan.after_pins))
    assert len(calls)==1


def test_old_schema2_catalogue_cannot_prepare_generation_upgrade():
    with pytest.raises(PermissionError,match="ACTION_NOT_INDEPENDENTLY_ADMITTED"):
        anchor.review_action(p,v2_pins(),s.ACTION,s.SCHEMA,"1"*40,"2"*40,"3"*40)


def test_generation_store_path_requires_exact_independently_verified_root(monkeypatch):
    root=Path("/usr/local/lib/jason/owner-objective/anchor-generations")/("a"*40+"-"+"b"*24)
    monkeypatch.setattr(store_module,"__file__",str(root/"tools/pmv4_teams_objective_store.py"))
    monkeypatch.setattr(store_module.os,"geteuid",lambda:0)
    monkeypatch.setattr(anchor,"verify_anchor",lambda:({},SimpleNamespace(active_anchor=lambda:root)))
    store_module.require_installed_store(store_module.ROOT)
    monkeypatch.setattr(anchor,"verify_anchor",lambda:({},SimpleNamespace(active_anchor=lambda:root.parent/"other")))
    with pytest.raises(PermissionError,match="VERIFIED_GENERATION_STORE_REQUIRED"):
        store_module.require_installed_store(store_module.ROOT)


def test_worker_catalogue_comes_from_independent_anchor_and_binds_offer(monkeypatch):
    from tools import owner_objective_root_worker as worker
    plan=s.build_plan(**plan_args());pins=json.loads(plan.before_pins)
    calls=[]
    def reader(operation,*args):
        assert operation=="maintenance-catalogue" and not args
        calls.append(operation);return s.catalogue(pins)
    monkeypatch.setattr(worker,"anchor_call",reader)
    assert (s.ACTION,s.SCHEMA) in worker.admitted_maintenance_pairs()
    prof=s.profile(plan)
    offer=dict(scope=plan.scope(),profile=prof.material(),profile_sha256=prof.sha256)
    worker.ApprovalInfrastructureObjective(offer,json.loads(plan.native_config))
    assert len(calls)==2
    other=json.loads(json.dumps(offer));other["scope"]["action"]="SILENTLY-EXPANDED-ACTION"
    with pytest.raises(PermissionError):worker.ApprovalInfrastructureObjective(other,json.loads(plan.native_config))
    value=s.catalogue(pins);value["actions"].append(value["actions"][0])
    monkeypatch.setattr(worker,"anchor_call",lambda *args:value)
    with pytest.raises(PermissionError,match="CATALOGUE_CONTRACTS"):
        worker.admitted_maintenance_pairs()


def test_preliminary_current_and_retained_generation_require_entire_closure(closure,monkeypatch):
    x=closure;plan=x["plan"]
    active=json.loads(plan.after_pins)
    x["put"](p.ANCHOR_CONFIG,plan.after_pins,0o400)
    root,_=anchor._preliminary_generation(plan.target/s.ENTRY,active,plan.after_pins)
    assert root==plan.target
    prior_root=s.generation_root(x["before"])
    root,_=anchor._preliminary_generation(prior_root/s.ENTRY,active,plan.after_pins)
    assert root==prior_root
    x["put"](prior_root/"tools/foreign.py",b"pass\n")
    with pytest.raises(PermissionError,match="EXACT_CLOSURE"):
        anchor._preliminary_generation(prior_root/s.ENTRY,active,plan.after_pins)


def test_verified_generation_does_not_rebase_original_signed_targets(closure, monkeypatch):
    prior = s.generation_root(closure["before"])
    p.ANCHOR_HANDOFF.unlink()
    original = p.ANCHOR
    monkeypatch.setattr(anchor, "__file__", str(prior / s.ENTRY))
    monkeypatch.setattr(anchor, "ANCHOR", anchor.ANCHOR)
    monkeypatch.setattr(anchor, "RECOVERY_ONLY", False)
    monkeypatch.setattr(p, "_ACTIVE_ANCHOR", None)
    monkeypatch.setattr(anchor.os, "geteuid", lambda: 0)
    original_flags = anchor.sys.flags
    class Flags:
        isolated = 1
        def __getattr__(self, name): return getattr(original_flags, name)
    monkeypatch.setattr(anchor.sys, "flags", Flags())
    monkeypatch.setattr(anchor.sys, "dont_write_bytecode", True)
    monkeypatch.setattr(anchor.sys, "path", list(anchor.sys.path))
    pins, planner = anchor.verify_anchor()
    assert pins == closure["before"]
    assert planner is p and p.ANCHOR == original
    assert p.active_anchor() == prior and anchor.ANCHOR == prior
