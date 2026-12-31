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


def signed_repair(case,tmp_path):
    plan=native.repair_build_plan(**repair_args());prof=native.repair_profile(plan)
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
