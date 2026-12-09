"""Pure narrow v2 native plan review; does not install Root, grant or deploy."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import subprocess
import pytest

from tools import pmv4_objective_controller_upgrade as c
from tools import owner_objective_root_worker as worker
from tools import owner_objective_current_install_plan as p
from tools.scoped_backport_controller_upgrade import ACTION, INSTALLED, POLICY


def scope():
    root=Path(__file__).parents[2]
    old=subprocess.check_output(["git","-C",str(root),"show",c.FINANCE_ROLLBACK+":tools/scoped_backport_coordinated_host.py"])
    new=subprocess.check_output(["git","-C",str(root),"show",c.FINANCE_CANDIDATE+":tools/scoped_backport_coordinated_host.py"])
    assert sha256(old).hexdigest()==c.FINANCE_HOST_BEFORE
    assert sha256(new).hexdigest()==c.FINANCE_HOST_AFTER
    return dict(action=ACTION,candidate_sha=c.FINANCE_CANDIDATE,
        rollback_sha=c.FINANCE_ROLLBACK,installer_sha="c"*40,
        reviewed_sha=c.FINANCE_REVIEWED,prior_release_id=c.FINANCE_PRIOR_RELEASE,
        release_policy_sha256="e"*64,
        files=[
            dict(path=str(INSTALLED),mode="0444",before_sha256=sha256(old).hexdigest(),
                 after_sha256=sha256(new).hexdigest()),
            dict(path=str(POLICY),mode="0600",before_sha256="a"*64,
                 after_sha256="b"*64)])


def config():
    return dict(operations=["coordinated-release","coordinated-controller","approval-infrastructure"],
        requester_identity_id="jason-autonomy-worker",
        policy_path=str(worker.CURRENT_POLICY),authority_db=str(worker.CURRENT_AUTHORITY),
        bindings_db=str(worker.CURRENT_BINDINGS),activation_path=str(worker.CURRENT_REGISTRATION),
        source_sha="c"*40,policy_digest="d"*64,controller_reviewed_offers=True)


def test_lori_v2_exact_profile_and_original_v1_are_separate():
    value=scope()
    v2=c.profile_for(value,"1"*64,contract_version=c.FINANCE_VERSION)
    row=v2.material()
    assert v2.sha256 and row["title"].startswith("Install the reviewed Lori")
    assert "expands Root's permitted release profiles" in row["exclusions"]
    assert row["steps"][0]["capability_version"]=="2.0.0"
    assert row["steps"][0]["arguments"]["action_id"]==c.FINANCE_ACTION
    assert row["steps"][0]["arguments"]["scope_schema_id"]==c.FINANCE_SCOPE_SCHEMA
    v1=c.profile_for(value,"1"*64)
    assert v1.steps[0]["capability_version"]=="1.0.0"
    assert "policy expansion" in v1.exclusions
    assert "action_id" not in v1.steps[0]["arguments"]


@pytest.mark.parametrize("change", [
    ("candidate_sha","f"*40),("rollback_sha","f"*40),("reviewed_sha","f"*40),
    ("prior_release_id","foreign"),("prior_release_id","release-cf1d171d3b639416"),("installer_sha",None),
    ("release_policy_sha256","not-hash")])
def test_v2_fails_closed_on_wrong_immutable_scope(change):
    bad=scope()
    bad[change[0]]=change[1]
    with pytest.raises((PermissionError,ValueError)):
        c.profile_for(bad,"1"*64,contract_version=c.FINANCE_VERSION)


@pytest.mark.parametrize("change",[
    "path","mode","before_hash","after_hash","policy_unchanged","extra_file","extra_key"])
def test_v2_rejects_other_root_mutations(change):
    bad=scope()
    if change=="path":bad["files"][0]["path"]="/tmp/foreign"
    if change=="mode":bad["files"][0]["mode"]="0600"
    if change=="before_hash":bad["files"][0]["before_sha256"]="f"*64
    if change=="after_hash":bad["files"][0]["after_sha256"]="f"*64
    if change=="policy_unchanged":bad["files"][1]["after_sha256"]="a"*64
    if change=="extra_file":bad["files"].append(deepcopy(bad["files"][0]))
    if change=="extra_key":bad["provider_writes_allowed"]=True
    with pytest.raises(PermissionError):
        c.profile_for(bad,"1"*64,contract_version=c.FINANCE_VERSION)


def test_root_registration_remains_v1_without_explicit_root_contract():
    cfg=config()
    assert ["release.controller.maintenance.upgrade","1.0.0"] in worker.current_registration(cfg)["contracts"]
    assert ["release.controller.maintenance.upgrade","1.0.0"] in p.registration_for(cfg)["contracts"]


def test_exact_v2_config_would_register_only_one_controller_contract():
    cfg=config()
    cfg.update(controller_contract_version="2.0.0",controller_contract_action=c.FINANCE_ACTION,
               controller_contract_scope_schema=c.FINANCE_SCOPE_SCHEMA)
    w=worker.current_registration(cfg)
    assert ["release.controller.maintenance.upgrade","2.0.0"] in w["contracts"]
    # The native installer now supports only an exact source-pinned v2
    # registration. An unpinned config must still be denied; neither the
    # source proposal nor this test enrolls the independent maintenance v2.
    with pytest.raises(PermissionError,match="CONTROLLER_V2_EXACT_LORI_SOURCE"):
        p.registration_for(cfg)
    assert ["release.production.native.promote","1.0.0"] in w["contracts"]
    assert ["release.approval.maintenance.refresh","1.0.0"] in w["contracts"]
    assert ["release.controller.maintenance.upgrade","1.0.0"] not in w["contracts"]


@pytest.mark.parametrize("fault",["wrong_action","wrong_schema","not_reviewed","missing_v2","foreign_version"])
def test_v2_config_requires_exact_action_and_root_review(fault):
    cfg=config()
    cfg.update(controller_contract_version="2.0.0",controller_contract_action=c.FINANCE_ACTION,
               controller_contract_scope_schema=c.FINANCE_SCOPE_SCHEMA)
    if fault=="wrong_action":cfg["controller_contract_action"]="OTHER-ACTION"
    if fault=="wrong_schema":cfg["controller_contract_scope_schema"]="foreign-schema"
    if fault=="not_reviewed":cfg["controller_reviewed_offers"]=False
    if fault=="missing_v2":cfg.pop("controller_contract_version")
    if fault=="foreign_version":cfg["controller_contract_version"]="3.0.0"
    with pytest.raises(PermissionError):
        worker.current_registration(cfg)


def test_v2_existing_pinned_source_is_not_currently_registered():
    # Source preparation does not grant a Root capability.
    pth=Path("/etc/jason-owner-release/coordinated-readback/owner-objective-registration.json")
    import json
    live=json.loads(pth.read_text())
    assert ["release.controller.maintenance.upgrade","2.0.0"] not in live["contracts"]


def test_v2_native_prepare_requires_exact_action_and_keeps_v1_unaltered(tmp_path,monkeypatch):
    """Real Root worker request dispatch, fake store/native input, no Root I/O."""
    import json
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.pmv4_teams_objective_admission import canonical
    from tools import pmv4_objective_controller_upgrade as approved

    cfg=config()
    cfg.update(controller_contract_version="2.0.0",
               controller_contract_action=c.FINANCE_ACTION,
               controller_contract_scope_schema=c.FINANCE_SCOPE_SCHEMA,
               source_sha="a"*40,tenant_id="tenant",owner_oid="oid",
               owner_identity_id="owner")
    policy="d"*64
    profile=c.profile_for(scope(),policy,contract_version=c.FINANCE_VERSION)
    monkeypatch.setattr(worker,"root_read",lambda *a:b'{"ready":true,"source_sha":"'+b"a"*40+b'"}')
    calls=[]
    def reviewed(**kw):
        calls.append(kw)
        return scope(),profile
    monkeypatch.setattr(approved,"prepare_reviewed_scope",reviewed)
    store=RootObjectiveStore(root=tmp_path,production=False)
    ports=dict(registered_profiles=(),policy_digest=policy,
               current_owner_identity=lambda *args:"owner",allowed_components=frozenset())
    context=(store,worker.RegisteredNativeOperations((),allow_empty=True),ports,None,canonical)
    packet=dict(schema_version="1.0",operation="prepare",observation_id="1"*32,
                component_id="coordinated-controller",candidate_sha=c.FINANCE_CANDIDATE,
                reviewed_sha=c.FINANCE_REVIEWED,rollback_sha=c.FINANCE_ROLLBACK,
                action_id=c.FINANCE_ACTION,scope_schema_id=c.FINANCE_SCOPE_SCHEMA)
    for changed in ({"action_id":"OTHER-ACTION"},{"scope_schema_id":"wrong"},
                    {"action_id":None},{"scope_schema_id":None}):
        malformed=dict(packet,**changed)
        with pytest.raises(PermissionError,match="NOT_REGISTERED"):
            worker.process(malformed,cfg,context)
    for field in ("action_id","scope_schema_id"):
        malformed=dict(packet)
        malformed.pop(field)
        with pytest.raises(PermissionError,match="UNREGISTERED_ROOT_OPERATION|NOT_REGISTERED"):
            worker.process(malformed,cfg,context)
    assert not calls
    result=worker.process(packet,cfg,context)
    assert result["profile_sha256"]==profile.sha256
    assert store.reviewed_offer("coordinated-controller")["profile_sha256"]==profile.sha256
    assert len(calls)==1
    assert calls[0]["contract_version"]=="2.0.0"
    assert calls[0]["candidate_sha"]==c.FINANCE_CANDIDATE
    assert calls[0]["rollback_sha"]==c.FINANCE_ROLLBACK


def test_exact_new_verified_root_predecessor_is_required():
    assert c.FINANCE_PRIOR_RELEASE == "release-5117cf9c61035df7"
    reviewed = scope()
    assert c.profile_for(reviewed,"1"*64,contract_version=c.FINANCE_VERSION)
    reviewed["prior_release_id"] = "release-cf1d171d3b639416"
    with pytest.raises(PermissionError,match="LORI_CONTROLLER_CASE_SPECIFIC_SOURCE"):
        c.profile_for(reviewed,"1"*64,contract_version=c.FINANCE_VERSION)
