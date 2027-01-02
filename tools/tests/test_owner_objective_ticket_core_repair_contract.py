from copy import deepcopy
from io import BytesIO
import tarfile

import pytest

from tools.owner_objective_ticket_core_release import repair_artifact as c


BASE = {path: ("old:" + path).encode() for path in c.PATHS}
NEW = {path: ("new:" + path).encode() for path in c.PATHS}
FILES = {path: dict(before_sha256=c.digest(BASE[path]), after_sha256=c.digest(NEW[path]),
                    uid=0, gid=1000, mode=0o644) for path in c.PATHS}
DIRS = {"app": dict(uid=0,gid=0,mode=0o755),
        "app/implementation": dict(uid=0,gid=1000,mode=0o755),
        "app/implementation/autonomous_remediation": dict(uid=0,gid=1000,mode=0o2755)}
SRC = "c" * 40
OID = "sha256:" + "a"*64
L1 = "sha256:" + "1"*64
CID = "sha256:" + "b"*64


def layer(*,extra=None, missing=False, mode=None, change_directory=False):
    out = BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for name, row in DIRS.items():
            info=tarfile.TarInfo(name); info.type=tarfile.DIRTYPE
            info.uid,info.gid,info.mode=row["uid"],row["gid"],row["mode"]
            if change_directory and name=="app":
                info.mode=0o777
            t.addfile(info)
        for idx,(path,raw) in enumerate(NEW.items()):
            if missing and idx==1: continue
            member=tarfile.TarInfo("app/"+path)
            member.uid,member.gid,member.mode=0,1000,mode or 0o644
            member.size=len(raw); t.addfile(member,BytesIO(raw))
        if extra is not None:
            name, typ = extra
            info=tarfile.TarInfo(name); info.type=typ
            if typ in (tarfile.SYMTYPE,tarfile.LNKTYPE):
                info.linkname="/etc/passwd"
                t.addfile(info)
            else:
                info.size=1; t.addfile(info,BytesIO(b"x"))
    return out.getvalue()


def image_pair(raw):
    original={"Id":OID,"Architecture":"amd64","Os":"linux","RootFS":{"Type":"layers","Layers":[L1]},
              "Config":{"Cmd":["python","-m","jason_runtime.ticket_worker_service"],"User":"1000:1000",
                        "Env":["WORKER=external"],"Labels":{"com.aot.jason.source_revision":"d"*40,
                        "com.teamaot.jason.audit-journal-source":"e"*40}}}
    candidate=deepcopy(original)
    candidate["Id"]=CID
    candidate["RootFS"]["Layers"].append("sha256:"+c.digest(raw))
    candidate["Config"]["Labels"].update({key:SRC for key in c.LABELS})
    return original,candidate


def test_exact_projection_artifact():
    source = c.check_source_files(BASE,NEW,FILES)
    raw = layer()
    before,after=image_pair(raw)
    diff=c.verify_image_configuration(before,after,candidate_sha=SRC)
    assert c.verify_layer(raw,layer_diff_id=diff,files=source,original_directories=DIRS)=={
        path:c.digest(content) for path,content in NEW.items()}


@pytest.mark.parametrize("change",["old","new","extra","metadata","identical"])
def test_protected_source_hash_and_scope(change):
    before,after,expected=deepcopy(BASE),deepcopy(NEW),deepcopy(FILES)
    if change=="old": before[c.SOURCE]=b"wrong"
    if change=="new": after[c.SOURCE]=b"wrong"
    if change=="extra":
        before["config/privilege.json"]=after["config/privilege.json"]=b"{}"
        expected["config/privilege.json"]=deepcopy(expected[c.TEST])
    if change=="metadata": expected[c.TEST]["mode"]=0o777
    if change=="identical": expected[c.SOURCE]["after_sha256"]=expected[c.SOURCE]["before_sha256"]
    with pytest.raises(PermissionError): c.check_source_files(before,after,expected)


@pytest.mark.parametrize("change",["base","more_layers","entrypoint","env","labels","platform","same_image"])
def test_image_is_exactly_derived_and_config_unchanged(change):
    before,after=image_pair(layer())
    if change=="base":after["RootFS"]["Layers"][0]="sha256:"+"2"*64
    if change=="more_layers":after["RootFS"]["Layers"].append("sha256:"+"3"*64)
    if change=="entrypoint":after["Config"]["Cmd"]=["bash"]
    if change=="env":after["Config"]["Env"].append("EXTRA_PERMISSION=true")
    if change=="labels":after["Config"]["Labels"]["com.aot.jason.source_revision"]="f"*40
    if change=="platform":after["Architecture"]="arm64"
    if change=="same_image":after["Id"]=before["Id"]
    with pytest.raises(PermissionError):c.verify_image_configuration(before,after,candidate_sha=SRC)


@pytest.mark.parametrize("extra",[
    ("app/config/grant.json",tarfile.REGTYPE),("app/.wh..wh..opq",tarfile.REGTYPE),
    ("../escape",tarfile.REGTYPE),("/etc/shadow",tarfile.REGTYPE),
    ("app/"+c.SOURCE,tarfile.REGTYPE),("app/"+c.TEST,tarfile.SYMTYPE),
    ("app/unrelated",tarfile.LNKTYPE),
])
def test_layer_rejects_unrelated_whiteout_traversal_link_duplicate(extra):
    raw=layer(extra=extra)
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id="sha256:"+c.digest(raw),files=FILES,original_directories=DIRS)


@pytest.mark.parametrize("bad_layer", [dict(missing=True),dict(mode=0o777),dict(change_directory=True)])
def test_layer_rejects_missing_file_metadata_and_parent_changes(bad_layer):
    raw=layer(**bad_layer)
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id="sha256:"+c.digest(raw),files=FILES,original_directories=DIRS)


def test_layer_digest_and_parent_proof_are_mandatory():
    raw=layer()
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id="sha256:"+"f"*64,files=FILES,original_directories=DIRS)
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id="sha256:"+c.digest(raw),files=FILES)


def scan_args():
    owner=dict(container_id="e"*64,lock_inode=123,unique_owner=True,exclusive_owner_count=1,lock_owner_pid=1234)
    return dict(started_at="2026-12-31T13:00:00+00:00",observed_at="2026-12-31T13:05:00+00:00",
        scans=[dict(scanned_at="2026-12-31T13:01:00+00:00",pages_traversed=3,evaluated=3,eligible=1,selected=1),
               dict(scanned_at="2026-12-31T13:02:00+00:00",pages_traversed=4,evaluated=4,eligible=0,selected=0)],
        before_owner=deepcopy(owner),after_owner=deepcopy(owner),candidate_container_id="e"*64,owner_lock_inode=123)


def test_fresh_scans_require_actual_exclusive_owner():
    result=c.verify_live_scans(**scan_args())
    assert result["selected_work_observed"] is True and result["quiet_queue"] is False


@pytest.mark.parametrize("bad",["old","duplicate","future","owner","inode","second_owner","malformed","incomplete","only_one"])
def test_stale_or_partial_scans_do_not_verify(bad):
    kwargs=scan_args()
    if bad=="old":kwargs["scans"][0]["scanned_at"]=kwargs["started_at"]
    if bad=="duplicate":kwargs["scans"][1]["scanned_at"]=kwargs["scans"][0]["scanned_at"]
    if bad=="future":kwargs["scans"][1]["scanned_at"]="2026-12-31T13:06:00+00:00"
    if bad=="owner":kwargs["after_owner"]["lock_owner_pid"]=2345
    if bad=="inode":kwargs["owner_lock_inode"]=321
    if bad=="second_owner":kwargs["before_owner"]["exclusive_owner_count"]=kwargs["after_owner"]["exclusive_owner_count"]=2
    if bad=="malformed":kwargs["scans"][1]["eligible"]=True
    if bad=="incomplete":kwargs["scans"][1]["pages_traversed"]=0
    if bad=="only_one":kwargs["scans"].pop()
    with pytest.raises(PermissionError):c.verify_live_scans(**kwargs)


def offer():
    raw=layer()
    return dict(schema_version="1.0",profile=c.PROFILE,target=c.TARGET,
        candidate_sha="1"*40,rollback_sha="3"*40,reviewed_feature_sha="2"*40,
        projection_ref="refs/heads/prep/ticket-core-code-repair",
        patch_sha256="4"*64,feature_patch_sha256="5"*64,base_image="sha256:"+"5"*64,
        candidate_image="sha256:"+"6"*64,layer_diff_id="sha256:"+c.digest(raw),
        files=deepcopy(FILES),original_directories=deepcopy(DIRS),production_authority=False)


@pytest.mark.parametrize("field,value",[
    ("target","jason-runtime"),("profile","universal-reader-runtime-v1"),("production_authority",True),
    ("candidate_sha","3"*40),("projection_ref","refs/heads/main"),("layer_diff_id","mutable"),
    ("files",{"config/new.json":{}}),
])
def test_offer_rejects_scope_or_authority_substitution(field,value):
    v=offer();v[field]=value
    with pytest.raises(PermissionError):c.validate_offer(v)


def test_patch_edits_ignore_line_offsets_but_not_changed_text_or_paths():
    def patch(offset):
        return b"".join(b"diff --git a/"+x.encode()+b" b/"+x.encode()+b"\nindex a..b 100644\n--- a/"+x.encode()+b"\n+++ b/"+x.encode()+b"\n@@ -"+str(offset).encode()+b" +"+str(offset).encode()+b" @@\n-old\n+new\n" for x in c.PATHS)
    assert c.patch_edits(patch(1))==c.patch_edits(patch(10))
    assert c.patch_edits(patch(1))!=c.patch_edits(patch(1).replace(b"+new",b"+changed"))
    with pytest.raises(PermissionError):c.patch_edits(patch(1).replace(c.TEST.encode(),b"config/permissions.json"))


from tools import owner_objective_ticket_core_release as native
from test_owner_objective_ticket_core_release import plan_args as legacy_args, pins, PrivateHost
from test_pmv4_teams_objective_admission import case, NOW
from tools.pmv4_teams_objective_store import RootObjectiveStore
from datetime import timedelta
from types import SimpleNamespace


def repair_args():
    args=legacy_args();e=args["evidence"];v=offer()
    args["evidence"]={key:e[key] for key in ("original_id","original_image","candidate_image",
                "original_config_sha256","protected_peers","owner_lock_inode","journal_admission")}
    args["evidence"].update(candidate_config_sha256=e["original_config_sha256"],
        canonical_files={k:v for k,v in e["canonical_files"].items() if k in (str(native.WORK_DB),str(native.PROMOTION_DB))},
        release_policy_sha256="a"*64,offer=v,offer_sha256=native._hash(v))
    return args


def test_normal_mode_is_narrower_than_legacy_core_policy_scope():
    plan=native.repair_build_plan(**repair_args())
    signed=native.repair_profile(plan)
    scope=plan.scope()
    assert scope["action"]==native.ACTION and scope["scope_schema_id"]==native.SCHEMA
    assert scope["release_kind"]==c.PROFILE and scope["target"]==native.CONTAINER
    assert "normal_release_policy" in scope and "global_freeze" not in scope
    assert all(scope[k] is False for k in ("changes_authority","changes_policy_contents",
        "changes_provider_credentials","changes_json_registry","changes_container_configuration"))
    assert signed.expected_steps()[0]["arguments"]["scope_sha256"]==plan.digest
    assert "No Runtime/MCP/gateway" in signed.exclusions
    assert len(signed.impact)<=800
    legacy=native.build_plan(**legacy_args())
    assert "release_kind" not in legacy.scope() and native.profile(legacy).sha256!=signed.sha256
    assert native.repair_admission(pins())["action_id"]==native.ACTION


@pytest.mark.parametrize("change", ["config","database","peer","policy","offer","extra_json"])
def test_repair_plan_fails_closed(change):
    args=repair_args();e=args["evidence"]
    if change=="config":e["candidate_config_sha256"]="0"*64
    if change=="database":e["canonical_files"][str(native.WORK_DB)]["inode"]=0
    if change=="peer":e["protected_peers"].pop("jason-runtime")
    if change=="policy":e["release_policy_sha256"]="active"
    if change=="offer":e["offer"]["candidate_sha"]="8"*40
    if change=="extra_json":e["registry_path"]="/caller.json"
    with pytest.raises(PermissionError):native.repair_build_plan(**args)


def signed_repair(case,tmp_path,plan=None):
    plan=plan or native.repair_build_plan(**repair_args());prof=native.repair_profile(plan)
    original,envelope,sign,verifier=case; material=deepcopy(original["material"])
    material["requests"]=[{**material["requests"][0],**prof.expected_steps()[0],"principal_id":native.p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest,allowed_capabilities=[native.CONTRACT[0]],
                             expires_at=(NOW+timedelta(minutes=10)).isoformat())
    ports={**verifier.ports,"policy_digest":prof.policy_digest,
           "allowed_components":frozenset({native.COMPONENT}),"registered_profiles":(prof,)}
    registry={k:ports[k] for k in ("policy_digest","allowed_components","registered_profiles")}
    root=tmp_path/"root";root.mkdir(mode=0o700)
    store=RootObjectiveStore(root=root,production=False);aid=original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(),profile=prof,at=NOW-timedelta(seconds=20))
    staged=store.stage(approval_id=aid,material=material,at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({native.p.SERVICE}),native_preflight=lambda _:True,**registry)
    store.record_delivery(approval_id=aid,provider_message_id=original["provider_message_id"],**registry)
    envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"];sign()
    store.claim(approval_id=aid,step_index=0,signed_envelope=envelope,at=NOW,verify_ports=ports,native_preflight=lambda *args:True)
    clock=[NOW];decision=native.SignedCoreRepairDecision(store=store,approval_id=aid,
        signed_envelope=envelope,verify_ports=ports,clock=lambda:clock[0])
    return plan,decision,clock


class RepairPrivateHost(PrivateHost):
    def deploy(self,plan,ref):
        assert self.locked and native.repair_restore_intent(self.row)==(plan,ref)
        self.effects.append("replace");self.state="candidate"


def test_signed_repair_reuses_one_use_transaction(case,tmp_path):
    plan,decision,clock=signed_repair(case,tmp_path)
    host=RepairPrivateHost(tmp_path,plan)
    result=native.repair_transact(plan,host=host,decision=decision)
    assert result["status"]=="verified"
    assert host.effects.count("replace")==1
    assert "actual_child_readback" in host.effects


def test_failed_repair_restores_exact_old_worker_under_original_claim(case,tmp_path):
    plan,decision,clock=signed_repair(case,tmp_path)
    host=RepairPrivateHost(tmp_path,plan);host.broken_readback=True
    with pytest.raises(PermissionError):native.repair_transact(plan,host=host,decision=decision)
    assert host.state=="original" and host.result=="ticket_core_rollback_verified"
    assert host.effects.count("replace")==host.effects.count("restore_original")==1


def test_expired_recovery_only_verifies_existing_candidate(case,tmp_path):
    plan,decision,clock=signed_repair(case,tmp_path)
    host=RepairPrivateHost(tmp_path,plan)
    with host.lock():
        ref=decision.authorize(plan,boundary_pins=host.boundary_pins(),native_preflight=lambda _:True)
        host.retain_intent(native.repair_retained_intent(plan,ref))
        host.deploy(plan,ref)
    clock[0]=NOW+timedelta(minutes=20)
    assert native.repair_recover(host.row,host=host,decision=decision)["status"]=="verified"
    assert host.effects.count("replace")==1


def test_old_decision_cannot_execute_repair(case,tmp_path):
    plan,decision,clock=signed_repair(case,tmp_path)
    host=RepairPrivateHost(tmp_path,plan)
    wrong=object.__new__(native.SignedTicketCoreReleaseDecision)
    with pytest.raises(PermissionError):native.repair_transact(plan,host=host,decision=wrong)
    assert not host.effects


def test_repair_clone_has_no_json_mount_or_environment_changes(monkeypatch,tmp_path):
    from tools import deploy_live_container as clone
    from test_deploy_live_container_extensions import _live
    args=repair_args();original=_live(tmp_path/"private-state")
    original.update(Id=args["evidence"]["original_id"],Image=args["evidence"]["original_image"],Name="/"+native.CONTAINER)
    original["Config"].update(Cmd=native.PROCESS,Entrypoint=None)
    e=args["evidence"];e["original_config_sha256"]=e["candidate_config_sha256"]=native.config_fingerprint(original)
    plan=native.repair_build_plan(**args);host=object.__new__(native.CoreRepairHost)
    host.plan=plan;host.guard=SimpleNamespace(host_mutation_quiescent=lambda:True)
    host._retained=lambda *_:None;host._container=lambda *_:original
    host._artifact=lambda *_:plan.evidence["offer"]
    host._journal=lambda *_:None
    seen=[]
    def main(argv,*,lifecycle):
        assert callable(lifecycle.before_original_stop) and callable(lifecycle.before_rollback_stop)
        seen.extend(argv);print("DEPLOYMENT=PASS");return 0
    monkeypatch.setattr(clone,"main",main)
    host.deploy(plan,{})
    assert seen[seen.index("--live")+1]==native.CONTAINER
    assert seen[seen.index("--image")+1]==e["candidate_image"]
    assert "--preserve-exact-process" in seen and "--set-env" not in seen and "--add-readonly-bind" not in seen


def test_review_selects_mode_from_root_policy_not_caller(monkeypatch):
    from implementation.kernel import signed_owner_release_v2 as policy
    monkeypatch.setattr(policy,"read_retired_release_policy",lambda:"a"*64)
    monkeypatch.setattr(native,"repair_review_release",lambda *args:("repair",args))
    assert native.review_release("a","b","c")==("repair",("a","b","c"))
    monkeypatch.setattr(policy,"read_retired_release_policy",lambda:None)
    legacy=native.build_plan(**legacy_args())
    monkeypatch.setattr(native,"TicketCoreReleaseHost",lambda *_:SimpleNamespace(inspect=lambda:legacy))
    result=native.review_release(legacy.source_sha,legacy.reviewed_sha,legacy.rollback_sha)
    assert "release_kind" not in result["scope"]


def test_repair_review_returns_existing_typed_transport_shape(monkeypatch):
    plan=native.repair_build_plan(**repair_args())
    monkeypatch.setattr(native,"CoreRepairHost",lambda *_:SimpleNamespace(inspect=lambda:plan))
    row=native.repair_review_release(plan.source_sha,plan.reviewed_sha,plan.rollback_sha)
    assert set(row)=={"scope","profile","profile_sha256"}
    assert row["scope"]==plan.scope()
    assert row["profile_sha256"]==native.repair_profile(plan).sha256


def test_layer_rejects_hidden_trailing_tar_data():
    raw=layer()+b"hidden-data"
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id="sha256:"+c.digest(raw),files=FILES,original_directories=DIRS)


def test_same_existing_action_selects_only_hash_bound_repair_scope(monkeypatch):
    from tools import owner_objective_maintenance_anchor as anchor
    plan=native.repair_build_plan(**repair_args())
    assert plan.scope()["release_kind"]==c.PROFILE
    # No new action or dependency closure is required: old caps remain
    # exactly 13/33. Transport cannot select an unreviewed alternate action.
    assert len(anchor.MAINTENANCE_ACTION_SCOPES)==13
    assert len(anchor.ANCHOR_EXTENSION_FILES)==33
    assert native.repair_admission(pins())==native.admission(pins())
    monkeypatch.setattr(native,"repair_exact_before_scope",lambda scope,**_:scope==plan.scope())
    assert native.exact_before_scope(plan.scope()) is True
    bad=dict(plan.scope(),release_kind="unknown")
    with pytest.raises(PermissionError):native.exact_before_scope(bad)


def test_two_scans_with_stuck_eligible_work_cannot_be_certified():
    kwargs=scan_args()
    kwargs["scans"][0]["selected"]=0
    kwargs["scans"][1]["eligible"]=1
    with pytest.raises(PermissionError, match="ELIGIBLE_WORK_NOT_SELECTED"):
        c.verify_live_scans(**kwargs)


def test_two_fresh_quiet_scans_can_be_certified_without_invented_work():
    kwargs=scan_args()
    kwargs["scans"][0]["eligible"]=kwargs["scans"][0]["selected"]=0
    result=c.verify_live_scans(**kwargs)
    assert result["quiet_queue"] and not result["selected_work_observed"]


def test_core_recovery_ledger_failure_restores_exact_original(case,tmp_path,monkeypatch):
    import sqlite3
    from tools import pmv4_e_ticket_owner_readback as ownership
    plan,decision,clock=signed_repair(case,tmp_path)
    host=RepairPrivateHost(tmp_path,plan)
    with host.lock():
        ref=decision.authorize(plan,boundary_pins=host.boundary_pins(),native_preflight=lambda _:True)
        host.retain_intent(native.repair_retained_intent(plan,ref))
        host.deploy(plan,ref)
    monkeypatch.setattr(ownership,"inspect",lambda:{"container_id":"f"*64,"lock_inode":500})
    original_connect=sqlite3.connect
    def failed_read(path,*args,**kwargs):
        if str(path)=="file:"+str(native.WORK_DB)+"?mode=ro":
            raise sqlite3.OperationalError("disposable ledger read failure")
        return original_connect(path,*args,**kwargs)
    monkeypatch.setattr(native.sqlite3,"connect",failed_read)
    # The real candidate-scan read adapter converts SQLite errors only for
    # the bounded evidence path. Recovery is the actual existing signed
    # transaction engine, not a test-only retry or forced success.
    core_host=object.__new__(native.CoreRepairHost)
    host.verify_candidate=lambda *_:core_host._fresh_scans(plan,{"Id":"f"*64,
        "State":{"StartedAt":NOW.isoformat()}})
    # Limit monkeypatch to the evidence SQLite call; signed store uses other
    # existing file-backed paths and must still verify the original claim.
    clock[0]=NOW+timedelta(minutes=20)
    result=native.repair_recover(host.row,host=host,decision=decision)
    assert result["status"]=="ticket_core_rollback_verified"
    assert host.state=="original" and host.effects.count("replace")==1
    assert host.effects.count("restore_original")==1


def v2_offer():
    value = offer()
    paths = native.REPAIR_ARTIFACT_V2_PATHS
    before = {path: ("old:" + path).encode() for path in paths}
    after = {path: ("new:" + path).encode() for path in paths}
    value.update(schema_version="2.0", profile=native.REPAIR_ARTIFACT_V2_PROFILE,
        queue_projection_sha="4"*40, bounded_feature_sha="5"*40,
        queue_projection_patch_sha256="6"*64, bounded_feature_patch_sha256="7"*64,
        bounded_projection_patch_sha256="8"*64,
        files={path:dict(before_sha256=c.digest(before[path]),after_sha256=c.digest(after[path]),
                         uid=0,gid=1000,mode=0o644) for path in paths},
        original_directories={path:dict(uid=0,gid=1000,mode=0o755)
                              for path in native.repair_artifact_parent_paths(paths)})
    return value, before, after


def test_v2_layer_contains_exact_four_reviewed_files():
    v, before, after = v2_offer()
    profile=v["profile"]
    verified=c.check_source_files(before,after,v["files"],profile=profile)
    out=BytesIO()
    with tarfile.open(fileobj=out,mode="w",format=tarfile.USTAR_FORMAT) as tar:
        for name, row in v["original_directories"].items():
            info=tarfile.TarInfo(name);info.type=tarfile.DIRTYPE
            info.uid,info.gid,info.mode=row["uid"],row["gid"],row["mode"];tar.addfile(info)
        for name,raw in after.items():
            info=tarfile.TarInfo("app/"+name);info.uid=0;info.gid=1000;info.mode=0o644
            info.size=len(raw);tar.addfile(info,BytesIO(raw))
    raw=out.getvalue()
    v["layer_diff_id"]="sha256:"+c.digest(raw)
    assert c.validate_offer(v)==v
    assert c.verify_layer(raw,layer_diff_id=v["layer_diff_id"],files=verified,
                          original_directories=v["original_directories"],profile=profile)=={
        name:c.digest(blob) for name,blob in after.items()}
    with pytest.raises(PermissionError):
        c.check_source_files(before,after,v["files"])  # V1 is still the two-file contract.
    with pytest.raises(PermissionError):
        c.verify_layer(raw,layer_diff_id=v["layer_diff_id"],files=verified,
                       original_directories=v["original_directories"])
    bad=deepcopy(v);bad["files"].pop(native.REPAIR_ARTIFACT_WORKER_PATHS[0])
    with pytest.raises(PermissionError):c.validate_offer(bad)
    bad=deepcopy(v);bad["original_directories"]["app/config"]={"uid":0,"gid":0,"mode":0o755}
    with pytest.raises(PermissionError):c.validate_offer(bad)


@pytest.mark.parametrize("fault",["profile","missing_stage","same_stage","extra_file","old_scope"])
def test_v2_rejects_wrong_profile_or_stage(fault):
    v,_,_=v2_offer()
    if fault=="profile":v["profile"]="caller-defined"
    if fault=="missing_stage":v.pop("queue_projection_patch_sha256")
    if fault=="same_stage":v["queue_projection_sha"]=v["rollback_sha"]
    if fault=="extra_file":v["files"]["config/permissions.json"]=deepcopy(v["files"][c.SOURCE])
    if fault=="old_scope":v["schema_version"]="1.0"
    with pytest.raises(PermissionError):c.validate_offer(v)


def v2_git_case(tmp_path):
    """Real disposable commit ancestry/patch proof, never a live host or provider."""
    import subprocess, json
    repo=tmp_path/"repo";repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args],stderr=subprocess.PIPE)
    git("init","-q")
    git("config","user.name","Synthetic Test")
    git("config","user.email","test@example.invalid")
    def write(path, text):
        file=repo/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(text)
    def commit(message):
        git("add",".");git("commit","-q","-m",message)
        return git("rev-parse","HEAD").decode().strip()
    def digest(old,new):
        return c.digest(git("diff","--binary","--full-index",old,new))
    for path in native.REPAIR_ARTIFACT_V2_PATHS:
        write(path,"old\n")
    for path in native.REPAIR_V2_FEATURE_PATHS[2:]:write(path,"old guard\n")
    rollback=commit("legacy")
    git("checkout","-qb","prep/v2-test")
    for path in c.PATHS:write(path,"signed source\n")
    queue=commit("project exact queue patch")
    for path in native.REPAIR_ARTIFACT_WORKER_PATHS:write(path,"bounded legacy wait\n")
    candidate=commit("reviewed legacy projection")
    git("checkout","-qb","main",rollback)
    for path in native.REPAIR_ARTIFACT_WORKER_PATHS:write(path,"old\nnewer held logic\n")
    commit("newer mainline")
    for path in c.PATHS:write(path,"signed source\n")
    first=commit("reviewed queue feature")
    for path in native.REPAIR_ARTIFACT_WORKER_PATHS:write(path,"bounded held wait\nnewer held logic\n")
    for path in native.REPAIR_V2_FEATURE_PATHS[2:]:write(path,"reviewed fingerprint\n")
    second=commit("reviewed bounded mainline and fingerprint")
    value,_,_=v2_offer()
    value.update(candidate_sha=candidate,rollback_sha=rollback,reviewed_feature_sha=first,
        queue_projection_sha=queue,bounded_feature_sha=second,
        feature_patch_sha256=digest(first+"^1",first),patch_sha256=digest(rollback,candidate),
        queue_projection_patch_sha256=digest(rollback,queue),
        bounded_projection_patch_sha256=digest(queue,candidate),
        bounded_feature_patch_sha256=digest(second+"^1",second),
        projection_ref="refs/heads/prep/v2-test")
    for path,row in value["files"].items():
        row.update(before_sha256=c.digest(git("show",rollback+":"+path)),
                   after_sha256=c.digest(git("show",candidate+":"+path)))
    def review(v):
        write(native.REPAIR_V2_REVIEW,json.dumps(native.repair_v2_fingerprint(v),sort_keys=True)+"\n")
        return commit("protected fingerprint")
    reviewed=review(value)
    git("remote","add","origin",str(repo))
    return value,reviewed,git,review


def test_v2_proof_exact_chain_and_independent_protected_review(tmp_path):
    value,reviewed,git,_=v2_git_case(tmp_path)
    assert native.repair_v2_source_proof(git,value,reviewed)==value["files"]
    # V2 protects the exact legacy-specific worker patch despite mainline held logic.
    assert native.repair_v2_fingerprint(value)["reviewed_files"].keys()==set(native.REPAIR_ARTIFACT_V2_PATHS)


@pytest.mark.parametrize("fault",["unreviewed_offer","bad_parent","wrong_worker_digest","moved_ref","wrong_blob","feature_not_ancestor","wrong_feature_scope"])
def test_v2_proof_rejects_substitution(tmp_path,fault):
    import subprocess
    value,reviewed,git,review=v2_git_case(tmp_path)
    if fault=="unreviewed_offer":
        value["bounded_projection_patch_sha256"]="a"*64
    elif fault=="bad_parent":
        value["queue_projection_sha"]=git("rev-parse",value["reviewed_feature_sha"]+"^1").decode().strip()
        reviewed=review(value)
    elif fault=="wrong_worker_digest":
        value["bounded_projection_patch_sha256"]="a"*64;reviewed=review(value)
    elif fault=="moved_ref":
        git("branch","-f","prep/v2-test",value["queue_projection_sha"])
    elif fault=="wrong_blob":
        value["files"][c.SOURCE]["after_sha256"]="a"*64;reviewed=review(value)
    elif fault=="feature_not_ancestor":
        # A distinct commit outside protected ancestry cannot supply a feature.
        tree=git("rev-parse",value["candidate_sha"]+"^{tree}").decode().strip()
        value["bounded_feature_sha"]=git("commit-tree",tree,"-p",value["candidate_sha"],
                                         "-m","unreviewed orphan").decode().strip()
        reviewed=review(value)
    elif fault=="wrong_feature_scope":
        # An ancestor with the wrong full-file scope is not the bounded feature.
        value["bounded_feature_sha"]=git("rev-parse",value["reviewed_feature_sha"]+"^1").decode().strip()
        value["bounded_feature_patch_sha256"]=c.digest(git("diff","--binary","--full-index",value["bounded_feature_sha"]+"^1",value["bounded_feature_sha"]))
        reviewed=review(value)
    with pytest.raises((PermissionError,subprocess.CalledProcessError)):
        native.repair_v2_source_proof(git,value,reviewed)


def test_v2_scope_preserves_native_action_and_v1_recovery():
    v,_,_=v2_offer()
    args=repair_args();args["evidence"].update(offer=v,offer_sha256=native._hash(v))
    plan=native.repair_build_plan(**args)
    assert plan.scope()["release_kind"]==native.REPAIR_ARTIFACT_V2_PROFILE
    profile=native.repair_profile(plan)
    assert profile.expected_steps()[0]["arguments"]["scope_sha256"]==plan.digest
    assert "bounded waiting-device rechecks" in profile.impact
    assert len(profile.impact)<=800
    old=native.repair_build_plan(**repair_args())
    assert old.scope()["release_kind"]==c.PROFILE
    assert native.repair_profile(old).sha256!=profile.sha256


def lowdisk_offer():
    value=offer()
    paths=native.REPAIR_LOWDISK_PATHS
    before={path:("old:"+path).encode() for path in paths}
    after={path:("new:"+path).encode() for path in paths}
    value.update(profile=native.REPAIR_LOWDISK_PROFILE,rollback_sha=native.REPAIR_LOWDISK_ROLLBACK,
        reviewed_feature_sha=native.REPAIR_LOWDISK_FEATURE,
        patch_sha256=native.REPAIR_LOWDISK_PATCH,feature_patch_sha256=native.REPAIR_LOWDISK_FEATURE_PATCH,
        files={path:dict(before_sha256=c.digest(before[path]),after_sha256=c.digest(after[path]),
                         uid=0,gid=1000,mode=0o644) for path in paths},
        original_directories={path:dict(uid=0,gid=1000,mode=0o755)
                              for path in native.repair_artifact_parent_paths(paths)})
    return value,before,after


def test_lowdisk_scope_exact_five_files_single_layer_and_old_profiles_unchanged():
    v,before,after=lowdisk_offer()
    profile=v["profile"]
    assert native.repair_artifact_paths(profile)==(
        c.SOURCE,c.TEST,native.REPAIR_ARTIFACT_WORKER_PATHS[0],
        "implementation/runtime_service/src/jason_runtime/low_disk_analysis.py",
        native.REPAIR_ARTIFACT_WORKER_PATHS[1])
    verified=c.check_source_files(before,after,v["files"],profile=profile)
    out=BytesIO()
    with tarfile.open(fileobj=out,mode="w",format=tarfile.USTAR_FORMAT) as tar:
        for name,row in v["original_directories"].items():
            info=tarfile.TarInfo(name);info.type=tarfile.DIRTYPE
            info.uid,info.gid,info.mode=row["uid"],row["gid"],row["mode"];tar.addfile(info)
        for name,raw in after.items():
            info=tarfile.TarInfo("app/"+name);info.uid=0;info.gid=1000;info.mode=0o644
            info.size=len(raw);tar.addfile(info,BytesIO(raw))
    raw=out.getvalue();v["layer_diff_id"]="sha256:"+c.digest(raw)
    assert c.validate_offer(v)==v
    assert c.verify_layer(raw,layer_diff_id=v["layer_diff_id"],files=verified,
                          original_directories=v["original_directories"],profile=profile)=={
        name:c.digest(blob) for name,blob in after.items()}
    for old in (c.PROFILE,native.REPAIR_ARTIFACT_V2_PROFILE):
        with pytest.raises(PermissionError):
            c.check_source_files(before,after,v["files"],profile=old)
        with pytest.raises(PermissionError):
            c.verify_layer(raw,layer_diff_id=v["layer_diff_id"],files=verified,
                           original_directories=v["original_directories"],profile=old)
    assert c.validate_offer(offer())==offer()
    assert c.validate_offer(v2_offer()[0])==v2_offer()[0]


@pytest.mark.parametrize("fault",["profile","rollback","feature","patch","feature_patch","missing","extra","v2_field","mode"])
def test_lowdisk_offer_rejects_other_or_broader_historical_projection(fault):
    v,_,_=lowdisk_offer()
    if fault=="profile":v["profile"]="caller-defined"
    elif fault=="rollback":v["rollback_sha"]="a"*40
    elif fault=="feature":v["reviewed_feature_sha"]="a"*40
    elif fault=="patch":v["patch_sha256"]="a"*64
    elif fault=="feature_patch":v["feature_patch_sha256"]="a"*64
    elif fault=="missing":v["files"].pop(native.REPAIR_LOWDISK_PATHS[3])
    elif fault=="extra":v["files"]["config/authority.json"]=deepcopy(v["files"][c.SOURCE])
    elif fault=="v2_field":v["queue_projection_sha"]="a"*40
    elif fault=="mode":v["files"][native.REPAIR_LOWDISK_PATHS[3]]["mode"]=0o777
    with pytest.raises(PermissionError):
        c.validate_offer(v)


def lowdisk_git_case(tmp_path,monkeypatch):
    """Real disposable Git parent/patch/tree validation, exact pins replaced only in fixture."""
    import subprocess,json
    repo=tmp_path/"repo";repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args],stderr=subprocess.PIPE)
    git("init","-q");git("config","user.name","Synthetic Test");git("config","user.email","test@example.invalid")
    def write(path,text):
        file=repo/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(text)
    def commit(message):
        git("add",".");git("commit","-q","-m",message)
        return git("rev-parse","HEAD").decode().strip()
    def digest(old,new):
        return c.digest(git("diff","--binary","--full-index",old,new))
    for path in native.REPAIR_LOWDISK_PATHS:write(path,"legacy\n")
    rollback=commit("legacy exact Core")
    git("checkout","-qb","prep/lowdisk-test")
    for path in native.REPAIR_LOWDISK_PATHS:write(path,"fixed\n")
    candidate=commit("exact projected legacy repair")
    candidate_tree=git("rev-parse",candidate+"^{tree}").decode().strip()
    git("checkout","-qb","feature",rollback)
    for path in native.REPAIR_LOWDISK_PATHS:write(path,"fixed\n")
    parent1=commit("reviewed source feature")
    git("checkout","-qb","protected-baseline",rollback)
    write("new-protected-only.txt","unrelated protected state\n")
    parent2=commit("newer protected source")
    git("checkout","-q","feature");git("merge","--no-ff","-m","merge protected baseline",parent2)
    feature=git("rev-parse","HEAD").decode().strip()
    for key,value in (
        ("REPAIR_LOWDISK_ROLLBACK",rollback),("REPAIR_LOWDISK_FEATURE",feature),
        ("REPAIR_LOWDISK_FEATURE_PARENT1",parent1),("REPAIR_LOWDISK_FEATURE_PARENT2",parent2),
        ("REPAIR_LOWDISK_TREE",candidate_tree),("REPAIR_LOWDISK_PATCH",digest(rollback,candidate)),
        ("REPAIR_LOWDISK_FEATURE_PATCH",digest(parent2,feature))):
        monkeypatch.setattr(native,key,value)
    value,_,_=lowdisk_offer()
    value.update(candidate_sha=candidate,projection_ref="refs/heads/prep/lowdisk-test")
    for path,row in value["files"].items():
        row.update(before_sha256=c.digest(git("show",rollback+":"+path)),
                   after_sha256=c.digest(git("show",candidate+":"+path)))
    git("checkout","-qb","main",feature)
    def review(v):
        write(native.REPAIR_LOWDISK_REVIEW,json.dumps(native.repair_lowdisk_fingerprint(v),sort_keys=True)+"\n")
        return commit("protected exact review")
    reviewed=review(value);git("remote","add","origin",str(repo))
    return value,reviewed,git,review


def test_lowdisk_proof_uses_exact_second_parent_and_projected_tree(tmp_path,monkeypatch):
    v,reviewed,git,_=lowdisk_git_case(tmp_path,monkeypatch)
    assert native.repair_lowdisk_source_proof(git,v,reviewed)==v["files"]
    assert native.repair_lowdisk_fingerprint(v)["candidate_tree"]==native.REPAIR_LOWDISK_TREE
    assert git("diff","--name-only",native.REPAIR_LOWDISK_FEATURE_PARENT1,native.REPAIR_LOWDISK_FEATURE).decode().splitlines()==["new-protected-only.txt"]


@pytest.mark.parametrize("fault",["unreviewed_offer","wrong_parent","wrong_tree","wrong_feature_parents","moved_ref",
                                  "wrong_blob","feature_not_ancestor","wrong_patch_digest","wrong_changed_lines"])
def test_lowdisk_proof_rejects_substituted_exact_material(tmp_path,monkeypatch,fault):
    import subprocess
    v,reviewed,git,review=lowdisk_git_case(tmp_path,monkeypatch)
    if fault=="unreviewed_offer":
        v["candidate_image"]="sha256:"+"d"*64
    elif fault=="wrong_parent":
        tree=git("rev-parse",v["candidate_sha"]+"^{tree}").decode().strip()
        v["candidate_sha"]=git("commit-tree",tree,"-p",native.REPAIR_LOWDISK_FEATURE_PARENT2,
                               "-m","wrong parent same tree").decode().strip()
        git("branch","-f","prep/lowdisk-test",v["candidate_sha"]);reviewed=review(v)
    elif fault=="wrong_tree":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_TREE","a"*40);reviewed=review(v)
    elif fault=="wrong_feature_parents":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_FEATURE_PARENT2",native.REPAIR_LOWDISK_FEATURE_PARENT1);reviewed=review(v)
    elif fault=="moved_ref":
        git("branch","-f","prep/lowdisk-test",v["rollback_sha"])
    elif fault=="wrong_blob":
        v["files"][c.SOURCE]["after_sha256"]="a"*64;reviewed=review(v)
    elif fault=="feature_not_ancestor":
        git("checkout","-qb","not-merged",native.REPAIR_LOWDISK_FEATURE_PARENT2)
        reviewed=review(v)
    elif fault=="wrong_patch_digest":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_PATCH","a"*64);v["patch_sha256"]="a"*64;reviewed=review(v)
    else:
        # Simulate a different patch review of the same exact feature parent.
        # Keep hashed inputs and all identities coherent except edit parity.
        old=git
        def git(*args):
            raw=old(*args)
            if args==("diff","--binary","--full-index",native.REPAIR_LOWDISK_FEATURE_PARENT2,native.REPAIR_LOWDISK_FEATURE):
                return raw.replace(b"+fixed",b"+evil!")
            return raw
        changed=git("diff","--binary","--full-index",native.REPAIR_LOWDISK_FEATURE_PARENT2,native.REPAIR_LOWDISK_FEATURE)
        digest=c.digest(changed)
        monkeypatch.setattr(native,"REPAIR_LOWDISK_FEATURE_PATCH",digest);v["feature_patch_sha256"]=digest
        reviewed=review(v)
    with pytest.raises((PermissionError,subprocess.CalledProcessError)):
        native.repair_lowdisk_source_proof(git,v,reviewed)


def test_lowdisk_signed_scope_reuses_existing_action_and_preserves_configuration():
    v,_,_=lowdisk_offer()
    args=repair_args()
    args["source_sha"]=v["candidate_sha"];args["rollback_sha"]=v["rollback_sha"]
    args["evidence"].update(offer=v,offer_sha256=native._hash(v))
    plan=native.repair_build_plan(**args)
    scope=plan.scope();profile=native.repair_profile(plan)
    assert scope["action"]==native.ACTION and scope["scope_schema_id"]==native.SCHEMA
    assert scope["release_kind"]==native.REPAIR_LOWDISK_PROFILE and scope["target"]==native.CONTAINER
    assert all(scope[k] is False for k in ("changes_authority","changes_policy_contents",
        "changes_provider_credentials","changes_json_registry","changes_container_configuration"))
    assert "structured Datto disk-alert and BackupIQ" in profile.impact and len(profile.impact)<=800
    assert profile.expected_steps()[0]["arguments"]["scope_sha256"]==plan.digest
    assert native.repair_admission(pins())==native.admission(pins())


@pytest.mark.parametrize("outcome",["verified","rollback","expired_recovery"])
def test_lowdisk_original_signed_claim_single_replace_and_exact_recovery(case,tmp_path,outcome):
    v,_,_=lowdisk_offer()
    args=repair_args();args["source_sha"]=v["candidate_sha"];args["rollback_sha"]=v["rollback_sha"]
    args["evidence"].update(offer=v,offer_sha256=native._hash(v))
    plan,decision,clock=signed_repair(case,tmp_path,native.repair_build_plan(**args))
    host=RepairPrivateHost(tmp_path,plan)
    if outcome=="rollback":
        host.broken_readback=True
        with pytest.raises(PermissionError):native.repair_transact(plan,host=host,decision=decision)
        assert host.state=="original" and host.result=="ticket_core_rollback_verified"
        assert host.effects.count("restore_original")==1
    elif outcome=="expired_recovery":
        with host.lock():
            ref=decision.authorize(plan,boundary_pins=host.boundary_pins(),native_preflight=lambda _:True)
            host.retain_intent(native.repair_retained_intent(plan,ref))
            host.deploy(plan,ref)
        clock[0]=NOW+timedelta(minutes=20)
        assert native.repair_recover(host.row,host=host,decision=decision)["status"]=="verified"
    else:
        assert native.repair_transact(plan,host=host,decision=decision)["status"]=="verified"
    assert host.effects.count("replace")==1


def corrected_lowdisk_offer():
    v, before, after=lowdisk_offer()
    v.update(profile=native.REPAIR_LOWDISK_CORRECTED_PROFILE,schema_version="2.0",
        patch_sha256=native.REPAIR_LOWDISK_CORRECTED_PATCH,
        historical_projection_sha="8"*40,
        historical_projection_ref="refs/heads/prep/lowdisk-historical-proof")
    return v,before,after


def test_corrected_lowdisk_offer_preserves_old_exact_profile():
    old=lowdisk_offer()[0]
    historical_fingerprint=native.repair_lowdisk_fingerprint(old)
    assert c.validate_offer(old)==old
    assert historical_fingerprint["schema_version"]=="1.0"
    assert "historical_projection_sha" not in historical_fingerprint["reviewed_projection"]
    v,_,_=corrected_lowdisk_offer()
    assert c.validate_offer(v)==v
    assert native.repair_artifact_paths(v["profile"])==native.REPAIR_LOWDISK_PATHS
    with pytest.raises(PermissionError):
        c.validate_offer({**v,"profile":native.REPAIR_LOWDISK_PROFILE})
    fp=native.repair_lowdisk_corrected_fingerprint(v)
    assert fp["candidate_tree"]==native.REPAIR_LOWDISK_CORRECTED_TREE
    assert fp["reviewed_projection"]["historical_projection_tree"]==native.REPAIR_LOWDISK_TREE
    assert fp["reviewed_projection"]["correction_accepted_sha"]==native.REPAIR_LOWDISK_CORRECTION_ACCEPTED
    assert fp["production_authority"] is False


def corrected_lowdisk_git_case(tmp_path,monkeypatch):
    """Real synthetic Git history: historical source-only and corrected direct-parent refs."""
    import subprocess,json
    repo=tmp_path/"corrected-repo";repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args],stderr=subprocess.PIPE)
    git("init","-q");git("config","user.name","Synthetic Test");git("config","user.email","test@example.invalid")
    def write(path,text):
        file=repo/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(text)
    def commit(message):
        git("add",".");git("commit","-q","-m",message)
        return git("rev-parse","HEAD").decode().strip()
    def digest(old,new):
        return c.digest(git("diff","--binary","--full-index",old,new))
    paths=native.REPAIR_LOWDISK_PATHS
    for path in paths:write(path,"legacy\n")
    rollback=commit("legacy exact Core")
    git("checkout","-qb","prep/lowdisk-historical-proof")
    for path in paths:write(path,"fixed first\n")
    prior=commit("historical proof only")
    git("checkout","-qb","prep/lowdisk-corrected-test",rollback)
    for path in paths:write(path,"fixed first\n")
    for path in native.REPAIR_ARTIFACT_WORKER_PATHS:write(path,"corrected volume\n")
    candidate=commit("one corrected projection")
    git("checkout","-qb","feature",prior)
    parent1=prior
    git("checkout","-qb","protected-baseline",rollback)
    write("new-protected-only.txt","unrelated protected state\n")
    parent2=commit("newer protected source")
    git("checkout","-q","feature");git("merge","--no-ff","-m","merge protected baseline",parent2)
    feature=git("rev-parse","HEAD").decode().strip()
    git("checkout","-qb","main",feature)
    write("new-recovery-only.txt","another accepted source\n")
    correction_parent=commit("protected prior to correction")
    git("checkout","-qb","correction",correction_parent)
    for path in native.REPAIR_ARTIFACT_WORKER_PATHS:write(path,"corrected volume\n")
    correction=commit("reviewed volume correction")
    git("checkout","-q","main");git("merge","--no-ff","-m","accept correction",correction)
    accepted=git("rev-parse","HEAD").decode().strip()
    for key,value in (
        ("REPAIR_LOWDISK_ROLLBACK",rollback),("REPAIR_LOWDISK_FEATURE",feature),
        ("REPAIR_LOWDISK_FEATURE_PARENT1",parent1),("REPAIR_LOWDISK_FEATURE_PARENT2",parent2),
        ("REPAIR_LOWDISK_TREE",git("rev-parse",prior+"^{tree}").decode().strip()),
        ("REPAIR_LOWDISK_PATCH",digest(rollback,prior)),("REPAIR_LOWDISK_FEATURE_PATCH",digest(parent2,feature)),
        ("REPAIR_LOWDISK_CORRECTED_TREE",git("rev-parse",candidate+"^{tree}").decode().strip()),
        ("REPAIR_LOWDISK_CORRECTED_PATCH",digest(rollback,candidate)),
        ("REPAIR_LOWDISK_CORRECTION",correction),("REPAIR_LOWDISK_CORRECTION_PARENT",correction_parent),
        ("REPAIR_LOWDISK_CORRECTION_ACCEPTED",accepted),
        ("REPAIR_LOWDISK_CORRECTION_FEATURE_PATCH",digest(correction_parent,correction)),
        ("REPAIR_LOWDISK_CORRECTION_PROJECTION_PATCH",digest(prior,candidate))):
        monkeypatch.setattr(native,key,value)
    v,_,_=corrected_lowdisk_offer()
    v.update(candidate_sha=candidate,projection_ref="refs/heads/prep/lowdisk-corrected-test",
             historical_projection_sha=prior,historical_projection_ref="refs/heads/prep/lowdisk-historical-proof")
    for path,row in v["files"].items():row.update(
        before_sha256=c.digest(git("show",rollback+":"+path)),after_sha256=c.digest(git("show",candidate+":"+path)))
    def review(value):
        write(native.REPAIR_LOWDISK_CORRECTED_REVIEW,json.dumps(native.repair_lowdisk_corrected_fingerprint(value),sort_keys=True)+"\n")
        return commit("protected exact corrected review")
    reviewed=review(v);git("remote","add","origin",str(repo))
    return v,reviewed,git,review


def test_corrected_lowdisk_real_git_proves_both_reviewed_deltas(tmp_path,monkeypatch):
    v,reviewed,git,_=corrected_lowdisk_git_case(tmp_path,monkeypatch)
    assert native.repair_lowdisk_corrected_source_proof(git,v,reviewed)==v["files"]


@pytest.mark.parametrize("fault",["historical_ref_moved","candidate_ref_moved","historical_wrong_parent",
    "correction_wrong_parent","accepted_wrong_merge","correction_not_ancestor","wrong_final_patch",
    "wrong_correction_changed_lines","wrong_before_blob","unreviewed_offer","wrong_historical_tree",
    "wrong_corrected_tree"])
def test_corrected_lowdisk_exact_proof_denials(tmp_path,monkeypatch,fault):
    import subprocess
    v,reviewed,git,review=corrected_lowdisk_git_case(tmp_path,monkeypatch)
    if fault=="historical_ref_moved":
        git("branch","-f","prep/lowdisk-historical-proof",v["rollback_sha"])
    elif fault=="candidate_ref_moved":
        git("branch","-f","prep/lowdisk-corrected-test",v["rollback_sha"])
    elif fault=="historical_wrong_parent":
        rev=git("commit-tree",native.REPAIR_LOWDISK_TREE,"-p",native.REPAIR_LOWDISK_FEATURE_PARENT2,
                "-m","wrong historical parent").decode().strip()
        v["historical_projection_sha"]=rev;git("branch","-f","prep/lowdisk-historical-proof",rev)
        reviewed=review(v)
    elif fault=="correction_wrong_parent":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_CORRECTION_PARENT",native.REPAIR_LOWDISK_FEATURE_PARENT2)
        reviewed=review(v)
    elif fault=="accepted_wrong_merge":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_CORRECTION_ACCEPTED",native.REPAIR_LOWDISK_FEATURE)
        reviewed=review(v)
    elif fault=="correction_not_ancestor":
        git("checkout","-qb","not-accepted",native.REPAIR_LOWDISK_CORRECTION_PARENT)
        reviewed=review(v)
    elif fault=="wrong_final_patch":
        v["patch_sha256"]="a"*64;monkeypatch.setattr(native,"REPAIR_LOWDISK_CORRECTED_PATCH",v["patch_sha256"])
        reviewed=review(v)
    elif fault=="wrong_correction_changed_lines":
        prior_git=git
        def git(*args):
            out=prior_git(*args)
            if args==("diff","--binary","--full-index",native.REPAIR_LOWDISK_CORRECTION_PARENT,native.REPAIR_LOWDISK_CORRECTION):
                return out.replace(b"+corrected volume",b"+wrong changed line")
            return out
        modified=git("diff","--binary","--full-index",native.REPAIR_LOWDISK_CORRECTION_PARENT,native.REPAIR_LOWDISK_CORRECTION)
        monkeypatch.setattr(native,"REPAIR_LOWDISK_CORRECTION_FEATURE_PATCH",c.digest(modified))
        reviewed=review(v)
    elif fault=="wrong_before_blob":
        v["files"][c.SOURCE]["before_sha256"]="a"*64;reviewed=review(v)
    elif fault=="unreviewed_offer":
        v["candidate_image"]="sha256:"+"d"*64
    elif fault=="wrong_historical_tree":
        monkeypatch.setattr(native,"REPAIR_LOWDISK_TREE","a"*40);reviewed=review(v)
    else:
        monkeypatch.setattr(native,"REPAIR_LOWDISK_CORRECTED_TREE","a"*40);reviewed=review(v)
    with pytest.raises((PermissionError,subprocess.CalledProcessError)):
        native.repair_lowdisk_corrected_source_proof(git,v,reviewed)


@pytest.mark.parametrize("outcome",["verified","rollback","expired_recovery"])
def test_corrected_lowdisk_original_signed_action_single_replace_and_recovery(case,tmp_path,outcome):
    v,_,_=corrected_lowdisk_offer()
    args=repair_args();args["source_sha"]=v["candidate_sha"];args["rollback_sha"]=v["rollback_sha"]
    args["evidence"].update(offer=v,offer_sha256=native._hash(v))
    plan,decision,clock=signed_repair(case,tmp_path,native.repair_build_plan(**args))
    assert plan.scope()["action"]==native.ACTION and plan.scope()["scope_schema_id"]==native.SCHEMA
    assert plan.scope()["release_kind"]==native.REPAIR_LOWDISK_CORRECTED_PROFILE
    assert native.repair_admission(pins())==native.admission(pins())
    assert "affected volume" in native.repair_profile(plan).impact
    host=RepairPrivateHost(tmp_path,plan)
    if outcome=="rollback":
        host.broken_readback=True
        with pytest.raises(PermissionError):native.repair_transact(plan,host=host,decision=decision)
        assert host.state=="original" and host.result=="ticket_core_rollback_verified"
        assert host.effects.count("restore_original")==1
    elif outcome=="expired_recovery":
        with host.lock():
            ref=decision.authorize(plan,boundary_pins=host.boundary_pins(),native_preflight=lambda _:True)
            host.retain_intent(native.repair_retained_intent(plan,ref))
            host.deploy(plan,ref)
        clock[0]=NOW+timedelta(minutes=20)
        assert native.repair_recover(host.row,host=host,decision=decision)["status"]=="verified"
    else:
        assert native.repair_transact(plan,host=host,decision=decision)["status"]=="verified"
    assert host.effects.count("replace")==1
