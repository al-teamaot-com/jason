"""Fixed shared dependency refresh: real retained intent, file rollback and ready recovery."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace
import stat

import pytest

from test_owner_objective_current_install import refresh_fixture
from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_journal_admission import before_material, PrivateJournal
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools.pmv4_teams_objective_store import RootObjectiveStore

ROWS = [dict(component_id="ordinary-components",operation_type="coordinated-components"),
        dict(component_id="runtime-reader",operation_type="independent-component")]


def extended_args():
    args=refresh_fixture()
    cfg=json.loads(args["observed"][p.CONFIG])
    cfg.update(operations=list(p.MAINTENANCE_OPERATIONS),maintenance_contract_version="2.0.0",
               production_release_contract_version="2.0.0")
    args["grants"]=p.exact_grants(p.MAINTENANCE_OPERATIONS)
    cfg["required_grants_sha256"]={g["grant_id"]:p.hash_bytes(p.canonical(g)) for g in args["grants"]}
    args["observed"][p.CONFIG]=p.canonical(cfg)
    args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(cfg))
    for name in p.TRUSTED_REFRESH_EXTENSION_FILES:
        args["observed"][p.TRUSTED/name]=None
        args["source"][name]=("# fixed reviewed dependency: "+name+"\n").encode()
    args.update(created_directories=p.REFRESH_EXTENSION_DIRECTORIES,
                release_components_source=p.canonical(dict(release_components=ROWS)))
    consumers={name:dict(id=str(index+1)*64,image="sha256:"+str(index+1)*64,
        config_sha256="d"*64,source_sha="f"*40,running=True,
        started_at="2026-11-29T10:00:00+00:00",host_pid=100+index,application_pid=200+index)
        for index,name in enumerate(p.INITIAL_ANCHOR_CONSUMERS)}
    args["evidence"].update(consumer_states=consumers,journal_admission=before_material())
    args["evidence"]["native"]["effective"]=dict(schema_version="3.0",status="verified_component_release",
        release_id="release-"+"f"*16,manifest_sha256="1"*64,scope_sha256="2"*64,release_policy_sha256="3"*64,
        components={**{name:dict(revision=row["source_sha"],container_id=row["id"],image_id=row["image"])
                     for name,row in consumers.items()},
                    "jason-teams-gateway":dict(revision="f"*40,container_id="4"*64,image_id="sha256:"+"4"*64)})
    args["evidence"]["native"]["peers"]={name:dict(id=row["id"],image=row["image"],
        started_at=row["started_at"],running=True,configuration_sha256=row["config_sha256"])
        for name,row in consumers.items()}
    return args


def test_fixed_extension_and_exact_configuration_are_disclosed_without_new_grants():
    args=extended_args();plan=p.build_refresh_plan(**args)
    files={f.path:f for f in plan.files}
    assert set(files)==set(p.EXTENDED_REFRESH_TARGETS)
    assert all(files[p.TRUSTED/name].before is None for name in p.TRUSTED_REFRESH_EXTENSION_FILES)
    assert plan.files[-1].path==p.REGISTRATION and plan.grants==args["grants"]
    before=json.loads(files[p.CONFIG].before);after=json.loads(files[p.CONFIG].after)
    assert {k:v for k,v in before.items() if k not in ("source_sha","files_sha256")}=={
        k:v for k,v in after.items() if k not in ("source_sha","files_sha256","release_components")}
    assert after["release_components"]==ROWS
    assert json.loads(files[p.REGISTRATION].after)["release_components"]==ROWS
    assert plan.scope()["release_components_configuration"]==dict(
        source_path=p.RELEASE_COMPONENTS_SOURCE,source_sha256=p.hash_bytes(args["release_components_source"]),
        before=None,after=ROWS)
    assert plan.scope()["created_directories"]==[dict(path=str(p.TRUSTED/"implementation/kernel"),uid=0,mode="0o755")]
    assert plan.scope()["reload_same_containers"]==["jason-runtime","jason-mcp-pilot"]
    assert plan.scope()["production_image_or_configuration_changes_allowed"] is False
    assert plan.scope()["governed_admission"]["provider_replay"] is False
    profile=p.refresh_profile(plan)
    assert profile.steps[0]["capability_version"]=="2.0.0"
    assert profile.steps[0]["arguments"]["scope_sha256"]==plan.digest
    assert p.TRUSTED_FILES!=p.TRUSTED_REFRESH_FILES and len(p.TRUSTED_FILES)==10


def installed_args():
    original=p.build_refresh_plan(**extended_args())
    args=extended_args()
    args.update(source_sha="1"*40,reviewed_sha="2"*40,
                observed={f.path:f.after for f in original.files},created_directories=())
    args["evidence"]["predecessor_scope"]=original.digest
    return args


def test_configuration_only_change_uses_existing_refresh_and_absence_preserves_selection():
    args=installed_args()
    args["release_components_source"]=p.canonical(dict(release_components=ROWS[:1]))
    plan=p.build_refresh_plan(**args)
    assert {f.path for f in plan.files if f.before!=f.after}=={p.CONFIG,p.REGISTRATION}
    args["release_components_source"]=None
    args["source"][p.TRUSTED_FILES[0]]+=b"\n# another reviewed shared repair\n"
    preserved=p.build_refresh_plan(**args)
    assert json.loads(next(f.after for f in preserved.files if f.path==p.CONFIG))["release_components"]==ROWS
    assert "release_components_configuration" not in preserved.scope()


@pytest.mark.parametrize("fault",["foreign_file","present_unpinned","foreign_directory","legacy_authority",
                                 "unknown_operation","extra_configuration","no_production_v2","empty_selection","duplicate_configuration"])
def test_extension_rejects_undeclared_files_and_configuration(fault):
    args=extended_args();cfg=json.loads(args["observed"][p.CONFIG])
    if fault=="foreign_file":args["source"]["tools/arbitrary.py"]=b"# not a fixed dependency\n"
    elif fault=="present_unpinned":args["observed"][p.TRUSTED/p.TRUSTED_REFRESH_EXTENSION_FILES[0]]=b"foreign"
    elif fault=="foreign_directory":args["created_directories"]=(p.TRUSTED/"outside",)
    elif fault=="legacy_authority":cfg["maintenance_contract_version"]="1.0.0"
    elif fault=="unknown_operation":args["release_components_source"]=p.canonical(dict(release_components=[dict(component_id="anything",operation_type="shell")]))
    elif fault=="extra_configuration":args["release_components_source"]=p.canonical(dict(release_components=ROWS,operations=["new-authority"]))
    elif fault=="no_production_v2":cfg["production_release_contract_version"]="1.0.0"
    elif fault=="duplicate_configuration":args["release_components_source"]=b'{"release_components":[],"release_components":'+p.canonical(ROWS)+b'}'
    else:args["release_components_source"]=p.canonical(dict(release_components=[]))
    args["observed"][p.CONFIG]=p.canonical(cfg)
    args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(cfg))
    with pytest.raises(PermissionError):p.build_refresh_plan(**args)


def make_signed(case,root,plan):
    profile=p.refresh_profile(plan)
    enrolled,envelope,sign,verify=case
    material=deepcopy(enrolled["material"])
    material["requests"]=[{**material["requests"][0],**profile.expected_steps()[0],"principal_id":p.SERVICE}]
    material["scope"].update(policy_digest=profile.policy_digest,
        allowed_capabilities=[profile.steps[0]["capability_name"]],expires_at=(NOW+timedelta(minutes=10)).isoformat())
    ports={**verify.ports,"policy_digest":profile.policy_digest,
        "allowed_components":frozenset({profile.component_id}),"registered_profiles":(profile,)}
    registry={k:ports[k] for k in ("policy_digest","allowed_components","registered_profiles")}
    store=RootObjectiveStore(root=root,production=False);aid=enrolled["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(),profile=profile,at=NOW)
    staged=store.stage(approval_id=aid,material=material,at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}),native_preflight=lambda _:True,**registry)
    store.record_delivery(approval_id=aid,provider_message_id=enrolled["provider_message_id"],**registry)
    envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"];sign()
    store.claim(approval_id=aid,step_index=0,signed_envelope=envelope,at=NOW,
                verify_ports=ports,native_preflight=lambda *a:True)
    clock=[NOW]
    return p.SignedRefreshDecision(store=store,approval_id=aid,signed_envelope=envelope,
        verify_ports=ports,clock=lambda:clock[0]),clock


@pytest.fixture
def private_host(case,tmp_path,monkeypatch,request):
    """Actual native writer/recovery against a private filesystem; no Docker/systemd IO."""
    legacy=getattr(request,"param",False)
    args=refresh_fixture() if legacy else extended_args()
    old_trusted,old_config,old_registration=p.TRUSTED,p.CONFIG,p.REGISTRATION
    trusted=tmp_path/"trusted";config=tmp_path/"control/config.json";registration=tmp_path/"public/registration.json"
    monkeypatch.setattr(p,"TRUSTED",trusted);monkeypatch.setattr(p,"CONFIG",config)
    monkeypatch.setattr(p,"REGISTRATION",registration);monkeypatch.setattr(p,"PRIVATE",tmp_path/"objectives")
    monkeypatch.setattr(p,"LEDGER",tmp_path/"ledger")
    monkeypatch.setattr(p,"REFRESH_TARGETS",{**{trusted/n:(0,0o444) for n in p.TRUSTED_FILES},config:(0,0o600),registration:(0,0o444)})
    monkeypatch.setattr(p,"EXTENDED_REFRESH_TARGETS",{**{trusted/n:(0,0o444) for n in p.TRUSTED_REFRESH_FILES},config:(0,0o600),registration:(0,0o444)})
    monkeypatch.setattr(p,"REFRESH_EXTENSION_DIRECTORIES",(trusted/"implementation/kernel",))
    def mapped(path):
        if path==old_config:return config
        if path==old_registration:return registration
        return trusted/path.relative_to(old_trusted)
    args["observed"]={mapped(path):raw for path,raw in args["observed"].items()}
    cfg=json.loads(args["observed"][config]);cfg["activation_path"]=str(registration)
    args["observed"][config]=p.canonical(cfg);args["observed"][registration]=p.canonical(p.registration_for(cfg))
    args["created_directories"]=() if legacy else p.REFRESH_EXTENSION_DIRECTORIES
    from tools import owner_objective_journal_admission as journal
    disk=PrivateJournal(tmp_path/"journal")
    monkeypatch.setattr(journal,"_JournalHost",lambda:disk)
    if not legacy:
        args["evidence"]["journal_admission"]=journal.inspect_before()
        owner=disk.ticket_owner()
        expected_tc=args["evidence"]["journal_admission"]["producer_before"]["jason-pmv4-ticket-core"]["container_id"]
        disk.ticket_owner=lambda:dict(owner,container_id=expected_tc)
    plan=p.build_refresh_plan(**args)
    for f in plan.files:
        if f.before is not None:
            f.path.parent.mkdir(parents=True,exist_ok=True);f.path.write_bytes(f.before);f.path.chmod(f.mode)
            for parent in f.path.parents:
                if parent==tmp_path:break
                parent.chmod(0o755)
    for directory in (p.LEDGER,p.PRIVATE):directory.mkdir(mode=0o700)
    decision,clock=make_signed(case,p.PRIVATE,plan)
    def root_dir(path):
        assert path==tmp_path or tmp_path in path.parents
        assert path.is_dir() and not path.is_symlink() and not path.stat().st_mode&0o022
    def read(path,uid,mode,maximum=1_000_000,empty=False,**kwargs):
        root_dir(path.parent);meta=path.lstat()
        assert stat.S_ISREG(meta.st_mode) and not path.is_symlink() and meta.st_nlink==1
        assert stat.S_IMODE(meta.st_mode)==mode and (0 if empty else 1)<=meta.st_size<=maximum
        return path.read_bytes()
    monkeypatch.setattr(install,"root_dir",root_dir);monkeypatch.setattr(install,"read",read)
    from tools import scoped_backport_four_unit_drift_reconcile as guard
    monkeypatch.setattr(guard,"eval_guard",lambda path:dict(status="pass",problems=[]))
    states={p.UNITS[1]:"active",p.UNITS[0]:"inactive"};events=[];fault=[None]
    consumers=deepcopy(args["evidence"].get("consumer_states",{}))
    loaded={name:deepcopy(p.registration_for(cfg)) for name in consumers}
    if consumers:
        original_producers=disk.producers
        def producers(before,*,require_running=False):
            rows=original_producers(before,require_running=require_running)
            for name,current in consumers.items():
                rows[name].update(running=current["running"],started_at=current["started_at"],
                                  process_environment_verified=current["running"])
            return journal.validate_producers(rows,before,require_running=require_running)
        disk.producers=producers
    def event(name):
        events.append(name)
        if fault[0]==name:
            fault[0]=None
            raise RuntimeError("interrupted after "+name)
    monkeypatch.setattr(install,"state",lambda unit:states[unit])
    def systemctl(op,unit):
        assert unit==p.UNITS[1] and op in ("start","stop","is-enabled")
        if op=="is-enabled":return b"enabled\n"
        states[unit]="active" if op=="start" else "inactive";event(op)
        return b""
    monkeypatch.setattr(install,"systemctl",systemctl)
    def run(*argv,**kwargs):
        if argv[0]=="/usr/bin/docker":
            action=argv[1]
            if action in ("stop","start"):
                identity=argv[-1]
                name=next(name for name,row in consumers.items() if row["id"]==identity)
                assert action=="start" or argv[2:4]==("--time","30")
                consumers[name]["running"]=action=="start"
                if action=="start":
                    consumers[name]["host_pid"]+=1;consumers[name]["application_pid"]+=1
                    consumers[name]["started_at"]="2026-12-10T11:00:00+00:00"
                    loaded[name]=json.loads(p.REGISTRATION.read_bytes())
                event(action+":"+name)
                return b""
            assert action=="exec" and argv[-2]==install.INITIAL_NATIVE_HEALTH
            name=argv[-1];current=json.loads(p.REGISTRATION.read_bytes());reg=loaded[name]
            proof=dict(schema_version="1.0",status="ready",process_id=consumers[name]["application_pid"],
                       workflow_ready=True,registered_contracts=reg["contracts"])
            for prefix,value in (("loaded",reg),("current",current)):
                proof.update({prefix+"_"+key:value[key] for key in ("source_sha","policy_digest","requester_identity_id","contracts")})
                proof[prefix+"_approval_policy_digest"]=value["policy_digest"]
                proof[prefix+"_release_components"]=value.get("release_components",[])
            body=dict(status="ok",native_approval=proof)
            if name=="jason-mcp-pilot":body.update(service="jason-mcp",mode="read-only",write_tools_enabled=False,write_capabilities=[],mcp_path="/mcp")
            return p.canonical(dict(http_status=200,body=body))
        assert tuple(map(str,argv))==("/usr/bin/python3","-I","-B",str(trusted/"tools/owner_objective_root_worker.py"),"--verify-only")
        return p.canonical(dict(status="native_approval_worker_verified",source_sha=plan.source_sha,policy_digest=cfg["policy_digest"]))
    monkeypatch.setattr(install,"run",run)
    elapsed=[0]
    def monotonic():elapsed[0]+=1000;return elapsed[0]
    monkeypatch.setattr(install,"time",SimpleNamespace(monotonic=monotonic,sleep=lambda _:None))
    actual_write=install.write_root
    def write(path,before,after,mode):
        actual_write(path,before,after,mode);event("write:"+str(path.relative_to(tmp_path)))
    monkeypatch.setattr(install,"write_root",write)
    class PrivateHost(install.RefreshHost):
        @contextmanager
        def lock(self):
            try:yield
            finally:
                barrier=getattr(self,"_refresh_barrier",None)
                if barrier is not None:barrier.close();self._refresh_barrier=None
        def _container(self,name):
            row=consumers[name]
            return dict(Id=row["id"],Name="/"+name,State=dict(Running=row["running"],Health={"Status":"healthy"})),{
                key:value for key,value in row.items() if key!="application_pid"}
        def inspect_for_teams(self,plan,reference):
            self._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
            self._own_plan_records=dict(status="indeterminate",records={
                path.name:p.hash_bytes(path.read_bytes()) for path in sorted((p.PRIVATE/reference["approval_id"]).glob("*.json"))})
            return plan
        def preserved(self,config):return plan.evidence["unchanged_files"],plan.grants
        def native_observation(self):
            native=deepcopy(plan.evidence["native"])
            for name,row in consumers.items():
                native["peers"][name].update(started_at=row["started_at"],running=row["running"])
            return native
        def create_directory(self,path,uid,mode):
            assert path in p.REFRESH_EXTENSION_DIRECTORIES and not path.exists() and (uid,mode)==(0,0o755)
            root_dir(path.parent);path.mkdir(mode=mode);event("directory")
    host=PrivateHost(p,plan.source_sha,plan.reviewed_sha)
    host.private_consumers=consumers;host.private_loaded=loaded;host.private_journal=disk
    yield plan,decision,clock,host,events,fault,states,PrivateHost
    disk.close()


def test_native_refresh_creates_fixed_dependencies_and_projects_original_claim(private_host):
    plan,decision,clock,host,events,fault,states,_=private_host
    signed_before=(p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()
    result=p.transact_refresh(plan,host=host,decision=decision)
    assert result["status"]=="verified" and states[p.UNITS[1]]=="active"
    assert decision.store.status(approval_id=decision.approval_id)["state"]=="verified_complete"
    assert all(f.path.read_bytes()==f.after for f in plan.files)
    assert all(host.private_loaded[name]==json.loads(p.REGISTRATION.read_bytes()) for name in p.INITIAL_ANCHOR_CONSUMERS)
    assert all(host.private_consumers[name]["id"]==plan.evidence["consumer_states"][name]["id"] for name in p.INITIAL_ANCHOR_CONSUMERS)
    assert host.private_journal.state()["barriers"]==plan.evidence["journal_admission"]["barriers"]
    assert (p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()==signed_before
    count=len(events)
    assert decision.complete(plan,native_readback=lambda _:pytest.fail("duplicate effect"))==result
    assert len(events)==count


@pytest.mark.parametrize("stop",["directory","write:trusted/implementation/kernel/native_release_selection.py",
                                 "write:control/config.json","write:public/registration.json",
                                 "start:jason-runtime","start:jason-mcp-pilot"])
def test_actual_rollback_removes_only_new_fixed_files_and_directory(private_host,stop):
    plan,decision,clock,host,events,fault,states,_=private_host;fault[0]=stop
    with pytest.raises(RuntimeError,match="interrupted after"):
        p.transact_refresh(plan,host=host,decision=decision)
    assert all((not f.path.exists()) if f.before is None else f.path.read_bytes()==f.before for f in plan.files)
    assert not p.REFRESH_EXTENSION_DIRECTORIES[0].exists() and states[p.UNITS[1]]=="active"
    assert all(row["running"] for row in host.private_consumers.values())
    assert all(reg==json.loads(p.REGISTRATION.read_bytes()) for reg in host.private_loaded.values())
    assert host.private_journal.state()["barriers"]==plan.evidence["journal_admission"]["barriers"]
    assert decision.store.status(approval_id=decision.approval_id)["state"]=="indeterminate"
    assert json.loads((p.LEDGER/(plan.digest+".result.json")).read_bytes())["status"]=="refresh_rollback_verified"


def test_retained_nullable_intent_recovers_after_expiry_without_new_approval(private_host):
    plan,decision,clock,host,events,fault,states,Host=private_host
    fault[0]="start"
    with pytest.raises(RuntimeError,match="interrupted after start"):
        p.transact_refresh(plan,host=host,decision=decision)
    signed_before=(p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()
    clock[0]+=timedelta(days=1)
    restarted=Host(p,plan.source_sha,plan.reviewed_sha)
    restored=restarted.retained_refresh(plan.digest)
    assert restored==plan and restored.digest==plan.digest
    assert restarted.recover_refresh(restored)=="refresh_verified_recovered"
    result=decision.complete(restored,native_readback=lambda ref:restarted.readback_teams_refresh(restored,ref))
    assert result["status"]=="verified" and states[p.UNITS[1]]=="active"
    assert (p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()==signed_before
    assert all(f.path.read_bytes()==f.after for f in plan.files)
    with pytest.raises(PermissionError,match="ALREADY_RESOLVED"):
        p.transact_refresh(plan,host=restarted,decision=decision)


def test_interrupted_pre_ready_refresh_recovers_original_absent_preimages_after_expiry(private_host):
    plan,decision,clock,host,events,fault,states,Host=private_host
    fault[0]="write:trusted/implementation/kernel/native_release_selection.py"
    def lost_process(_):raise InterruptedError("lost process before rollback")
    host.rollback_refresh=lost_process
    with pytest.raises(InterruptedError,match="lost process"):
        p.transact_refresh(plan,host=host,decision=decision)
    assert (p.TRUSTED/p.TRUSTED_REFRESH_EXTENSION_FILES[0]).exists()
    assert not (p.LEDGER/(plan.digest+".ready.json")).exists()
    signed_before=(p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()
    clock[0]+=timedelta(days=1)
    restarted=Host(p,plan.source_sha,plan.reviewed_sha)
    restored=restarted.retained_refresh(plan.digest)
    assert restored==plan
    assert restarted.recover_refresh(restored)=="refresh_interrupted_rollback_verified"
    restarted.verify_refresh(restored,after=False)
    assert states[p.UNITS[1]]=="active"
    assert all((not f.path.exists()) if f.before is None else f.path.read_bytes()==f.before for f in plan.files)
    claim,outcome=decision.store.historical_native_claim(approval_id=decision.approval_id,step_index=0,
        signed_envelope=decision.signed_envelope,authenticator=decision.verify_ports["authenticator"],
        allowed_machine_identities=decision.verify_ports["allowed_machine_identities"])
    assert outcome is None
    digest=p.hash_bytes((p.LEDGER/(plan.digest+".result.json")).read_bytes())
    receipt=decision.store.complete_verified_rollback(approval_id=decision.approval_id,step_index=0,
        at=clock[0],native_proof=lambda original:digest if original==claim else None)
    assert receipt["status"]=="verified_rolled_back"
    assert (p.PRIVATE/decision.approval_id/"verified-decision.json").read_bytes()==signed_before
    with pytest.raises(PermissionError,match="ALREADY_RESOLVED"):
        p.transact_refresh(plan,host=restarted,decision=decision)


@pytest.mark.parametrize("private_host",[True],indirect=True)
def test_legacy_retained_refresh_scope_keeps_original_target_set_and_digest(private_host):
    plan,decision,clock,host,events,fault,states,Host=private_host
    original_scope=plan.scope();original_digest=plan.digest
    assert set(f.path for f in plan.files)==set(p.REFRESH_TARGETS)
    assert "created_directories" not in original_scope and "release_components_configuration" not in original_scope
    fault[0]="start"
    with pytest.raises(RuntimeError,match="interrupted after start"):
        p.transact_refresh(plan,host=host,decision=decision)
    clock[0]+=timedelta(days=1)
    restarted=Host(p,plan.source_sha,plan.reviewed_sha)
    restored=restarted.retained_refresh(plan.digest)
    assert restored.scope()==original_scope and restored.digest==original_digest
    assert restored.created_directories==() and restored.release_components_source is None
    assert set(f.path for f in restored.files)==set(p.REFRESH_TARGETS)
    assert restarted.recover_refresh(restored)=="refresh_verified_recovered"
    receipt=decision.complete(restored,native_readback=lambda ref:restarted.readback_teams_refresh(restored,ref))
    assert receipt["status"]=="verified" and states[p.UNITS[1]]=="active"


def test_optional_configuration_is_read_only_from_matching_reviewed_source(monkeypatch):
    host=install.RefreshHost(p,"a"*40,"b"*40)
    source=p.canonical(dict(release_components=ROWS));present=[False];changed=[False]
    def git(*argv):
        assert p.RELEASE_COMPONENTS_SOURCE in argv[-1]
        if argv[0]=="ls-tree":return (p.RELEASE_COMPONENTS_SOURCE+"\n").encode() if present[0] else b""
        assert argv[0]=="show"
        return source+b" " if changed[0] and argv[1].startswith("b"*40) else source
    monkeypatch.setattr(install,"git",git)
    assert host._reviewed_component_configuration() is None
    present[0]=True
    assert host._reviewed_component_configuration()==source
    changed[0]=True
    with pytest.raises(PermissionError,match="REVIEWED_CONFIGURATION_BYTES"):
        host._reviewed_component_configuration()


def test_independent_anchor_exact_before_proof_handles_only_fixed_absent_dependencies(private_host):
    from tools import owner_objective_maintenance_anchor as anchor
    plan,decision,clock,host,events,fault,states,_=private_host
    assert anchor.exact_before(p,plan.scope(),handoff_absent=False) is True
    path=p.TRUSTED/"tools/independent_component_normal_release.py"
    path.write_bytes(b"foreign appeared after review\n");path.chmod(0o444)
    assert anchor.exact_before(p,plan.scope(),handoff_absent=False) is False
    assert path.read_bytes()==b"foreign appeared after review\n"


def test_anchor_declares_shared_parser_within_existing_bound():
    from tools import owner_objective_maintenance_anchor as anchor
    actions,names=p.anchor_source_declarations(Path(anchor.__file__).read_bytes(),p.ANCHOR_FILES)
    assert "implementation/kernel/native_release_selection.py" in names
    # The protected parser was reviewed in #3169 after the original 32-file
    # assertion: its current unchanged ceilings are 13 actions / 33 extensions.
    assert len(actions)<=13 and len(anchor.ANCHOR_EXTENSION_FILES)<=33

    def declaration(action_rows, extension_rows):
        return ("MAINTENANCE_ACTION_SCOPES = " + repr(tuple(action_rows)) + "\n"
                + "ANCHOR_EXTENSION_FILES = " + repr(tuple(extension_rows)) + "\n").encode()
    bounded_actions = list(actions)
    while len(bounded_actions) < 13:
        i = len(bounded_actions)
        bounded_actions.append(dict(action_id=f"SYNTHETIC-BOUND-{i}",
                                    scope_schema_id=f"synthetic-bound-{i}",
                                    title="Synthetic bound fixture"))
    bounded_files = list(anchor.ANCHOR_EXTENSION_FILES)
    while len(bounded_files) < 33:
        bounded_files.append(f"tools/synthetic_boundary_{len(bounded_files)}.py")
    p.anchor_source_declarations(declaration(bounded_actions,bounded_files),p.ANCHOR_FILES)
    with pytest.raises(PermissionError,match="ACTION_CATALOGUE"):
        p.anchor_source_declarations(declaration(bounded_actions+[dict(
            action_id="SYNTHETIC-OVERFLOW",scope_schema_id="synthetic-overflow",
            title="Synthetic overflow")],bounded_files),p.ANCHOR_FILES)
    with pytest.raises(PermissionError,match="REQUIRED_RECOVERY_ACTIONS"):
        p.anchor_source_declarations(declaration(bounded_actions,bounded_files+[
            "tools/synthetic_overflow.py"]),p.ANCHOR_FILES)


@pytest.mark.parametrize("stale",["source_sha","release_components"])
def test_running_application_stale_registration_rolls_back_same_containers(private_host,monkeypatch,stale):
    plan,decision,clock,host,events,fault,states,_=private_host
    actual=install.run
    def old_loaded(*argv,**kwargs):
        result=actual(*argv,**kwargs)
        if (argv[:2]==("/usr/bin/docker","start")
                and json.loads(p.REGISTRATION.read_bytes())["source_sha"]==plan.source_sha):
            name=next(name for name,row in host.private_consumers.items() if row["id"]==argv[-1])
            host.private_loaded[name][stale]="0"*40 if stale=="source_sha" else []
        return result
    monkeypatch.setattr(install,"run",old_loaded)
    with pytest.raises(PermissionError,match="INITIAL_LOADED"):
        p.transact_refresh(plan,host=host,decision=decision)
    assert all(reg==json.loads(p.REGISTRATION.read_bytes()) for reg in host.private_loaded.values())
    assert all(row["running"] for row in host.private_consumers.values())
    assert all(row["id"]==plan.evidence["consumer_states"][name]["id"]
               and row["image"]==plan.evidence["consumer_states"][name]["image"]
               and row["config_sha256"]==plan.evidence["consumer_states"][name]["config_sha256"]
               for name,row in host.private_consumers.items())
    assert host.private_journal.state()["barriers"]==plan.evidence["journal_admission"]["barriers"]
    assert states[p.UNITS[1]]=="active"
    assert not (p.LEDGER/(plan.digest+".ready.json")).exists()


def test_recovery_restarts_original_consumers_when_root_files_never_changed(private_host):
    plan,decision,clock,host,events,fault,states,Host=private_host
    with host.lock():
        reference=decision.authorize(plan,native_preflight=lambda ref:host.inspect_for_teams(plan,ref)==plan)
        host.record_teams_refresh_intent(plan,reference)
        host.pause_refresh_consumers(plan)
    assert not any(row["running"] for row in host.private_consumers.values())
    assert all((not f.path.exists()) if f.before is None else f.path.read_bytes()==f.before for f in plan.files)
    clock[0]+=timedelta(days=1)
    restarted=Host(p,plan.source_sha,plan.reviewed_sha)
    restored=restarted.retained_refresh(plan.digest)
    with restarted.lock():
        assert restarted.recover_refresh(restored)=="refresh_interrupted_rollback_verified"
    assert all(row["running"] for row in host.private_consumers.values())
    assert all(reg==json.loads(p.REGISTRATION.read_bytes()) for reg in host.private_loaded.values())
    assert host.private_journal.state()["barriers"]==plan.evidence["journal_admission"]["barriers"]
    assert states[p.UNITS[1]]=="active"
    assert not p.REFRESH_EXTENSION_DIRECTORIES[0].exists()


@pytest.fixture
def authenticated_history_args(monkeypatch):
    """Synthetic exact historical receipt, not an additional release authority."""
    from tools import owner_objective_root_worker as worker
    args = extended_args()
    native = args["evidence"]["native"]
    native["staged_release"] = "release-" + "4"*16
    native["effective"]["release_id"] = "release-" + "5"*16
    native["administrator_history_sha256"] = p.MAINTENANCE_HISTORY_COMMITMENT
    pair = native["staged_release"] + ":" + native["effective"]["release_id"]
    monkeypatch.setattr(worker, "_HISTORY_PAIR", p.hash_bytes(pair.encode()))
    monkeypatch.setattr(worker, "_HISTORY_LIVE", p.hash_bytes(p.canonical(native["effective"])))
    return args


def test_exact_maintenance_history_binds_scope_and_ready_readback(authenticated_history_args, monkeypatch, tmp_path):
    args = authenticated_history_args
    evidence = args["evidence"]
    plan = p.build_refresh_plan(**args)
    assert plan.scope()["observed"]["native"] == evidence["native"]
    with pytest.raises(PermissionError, match="INITIAL_ANCHOR_LIVE_COORDINATED_RELEASE_ID"):
        p.validate_bound_consumer_states(evidence)  # initial admission stays strict
    monkeypatch.setattr(p, "LEDGER", tmp_path)
    host = install.RefreshHost(p, plan.source_sha, plan.reviewed_sha)
    host._refresh_loaded_readback = deepcopy(evidence["consumer_states"])
    def write(path, before, after, mode):
        assert before is None and mode == 0o400
        path.write_bytes(after)
    monkeypatch.setattr(install, "write_root", write)
    monkeypatch.setattr(install, "read", lambda path, *a, **kw: path.read_bytes())
    host.record_refresh_ready(plan)
    assert host.refresh_ready_retained(plan)
    path = tmp_path / (plan.digest + ".ready.json")
    saved = json.loads(path.read_bytes())
    saved["consumer_readbacks"]["jason-runtime"]["id"] = "9"*64
    path.write_bytes(p.canonical(saved))
    with pytest.raises(PermissionError, match="INITIAL_ANCHOR_COMPATIBLE_CONSUMER"):
        host.refresh_ready_retained(plan)


@pytest.mark.parametrize("fault", ["no_proof", "bad_proof", "wrong_pair", "changed_effective",
                                  "wrong_revision", "wrong_id", "wrong_image"])
def test_maintenance_history_does_not_admit_foreign_release_or_consumer(authenticated_history_args, fault):
    args = authenticated_history_args
    evidence = args["evidence"]
    native = evidence["native"]
    if fault == "no_proof":
        del native["administrator_history_sha256"]
    elif fault == "bad_proof":
        native["administrator_history_sha256"] = "9"*64
    elif fault == "wrong_pair":
        native["staged_release"] = "release-" + "6"*16
    elif fault == "changed_effective":
        native["effective"]["scope_sha256"] = "9"*64
    else:
        row = evidence["consumer_states"]["jason-runtime"]
        key = {"wrong_revision":"source_sha", "wrong_id":"id", "wrong_image":"image"}[fault]
        row[key] = {"source_sha":"9"*40, "id":"9"*64, "image":"sha256:"+"9"*64}[key]
    with pytest.raises(PermissionError):
        p.build_refresh_plan(**args)


@pytest.mark.parametrize("fault", [None, "active_intent", "missing_intent", "wrong_predecessor", "same_stage", "live_stage", "invalid_stage"])
def test_distinct_unsigned_stage_preserves_exact_historical_predecessor(authenticated_history_args, fault):
    args = authenticated_history_args
    native = args["evidence"]["native"]
    native["administrator_history_predecessor"] = native["staged_release"]
    native["staged_release"] = "release-" + "9"*16
    native["native_intent_present"] = False
    if fault == "active_intent":
        native["native_intent_present"] = True
    elif fault == "missing_intent":
        del native["native_intent_present"]
    elif fault == "wrong_predecessor":
        native["administrator_history_predecessor"] = "release-" + "6"*16
    elif fault == "same_stage":
        native["staged_release"] = native["administrator_history_predecessor"]
    elif fault == "live_stage":
        native["staged_release"] = native["effective"]["release_id"]
    elif fault == "invalid_stage":
        native["staged_release"] = "../not-a-release"
    if fault is not None:
        with pytest.raises(PermissionError, match="INITIAL_ANCHOR_LIVE_COORDINATED_RELEASE_ID"):
            p.build_refresh_plan(**args)
        return
    plan = p.build_refresh_plan(**args)
    assert plan.scope()["observed"]["native"] == native
    p.refresh_profile(plan)
    with pytest.raises(PermissionError, match="INITIAL_ANCHOR_LIVE_COORDINATED_RELEASE_ID"):
        p.validate_bound_consumer_states(args["evidence"])
