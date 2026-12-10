"""Source-only checks for the *existing* native Root closure-refresh planner.

No fixture can write Root; the adapter is not an authority issuer or executor.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tools import owner_objective_current_install_plan as p
from test_owner_objective_current_install import refresh_fixture
from datetime import timedelta
import ast
import hashlib
import subprocess
from types import SimpleNamespace

from test_owner_objective_initial_anchor import initial_args
from test_pmv4_teams_objective_admission import case, NOW
from test_pmv4_objective_controller_upgrade import controller
from tools import owner_objective_current_install as installer
from tools import pmv4_objective_controller_upgrade as controller_binding
from tools.pmv4_teams_objective_store import RootObjectiveStore

_REAL_CONTROLLER_VERIFY_FILES = controller_binding.native.verify_files


def enrollment_case(monkeypatch):
    args = refresh_fixture()
    before = json.loads(args["observed"][p.CONFIG])
    monkeypatch.setattr(p,"FINANCE_LORI_ROOT_SOURCE_BEFORE",before["source_sha"])
    # Synthetic already independently enrolled maintenance-v2 predecessor.
    # The live Root still has v1, so this does not create live authority.
    before["operations"] = list(p.MAINTENANCE_OPERATIONS)
    before["maintenance_contract_version"] = "2.0.0"
    maintenance = p.exact_grants((p.MAINTENANCE_COMPONENT,))
    args["grants"] += maintenance
    before["required_grants_sha256"] = {
        grant["grant_id"]:p.hash_bytes(p.canonical(grant)) for grant in args["grants"]}
    args["observed"][p.CONFIG] = p.canonical(before)
    args["observed"][p.REGISTRATION] = p.canonical(p.registration_for(before))
    original = {name:args["observed"][p.TRUSTED/name] for name in p.TRUSTED_FILES}
    args["source"] = dict(original)
    for name,key in ((p.FINANCE_LORI_WORKER,"FINANCE_LORI_WORKER_SHA256"),
                     (p.FINANCE_LORI_HANDLER,"FINANCE_LORI_HANDLER_SHA256")):
        args["source"][name] += b"\n# exact reviewed Lori-only native v2 example\n"
        monkeypatch.setattr(p,key,p.hash_bytes(args["source"][name]))
    return args, original


def test_lori_enrollment_reuses_native_signed_refresh_exact_targets(monkeypatch):
    args, old = enrollment_case(monkeypatch)
    plan = p.build_refresh_plan(**args)
    changed = {f.path for f in plan.files if f.before != f.after}
    assert changed == {p.CONFIG,p.REGISTRATION,
                       p.TRUSTED/p.FINANCE_LORI_WORKER,p.TRUSTED/p.FINANCE_LORI_HANDLER}
    before = json.loads(args["observed"][p.CONFIG])
    after = json.loads(next(f.after for f in plan.files if f.path == p.CONFIG))
    assert {k:after[k] for k in before.keys() if k not in ("source_sha","files_sha256")} == {
        k:before[k] for k in before.keys() if k not in ("source_sha","files_sha256")}
    assert after["controller_contract_version"] == "2.0.0"
    assert after["controller_contract_action"] == p.FINANCE_LORI_ACTION
    assert after["controller_contract_scope_schema"] == p.FINANCE_LORI_SCOPE_SCHEMA
    assert json.loads(next(f.after for f in plan.files if f.path==p.REGISTRATION)) == p.registration_for(after)
    assert ["release.controller.maintenance.upgrade","2.0.0"] in p.registration_for(after)["contracts"]
    assert ["release.production.native.promote","1.0.0"] in p.registration_for(after)["contracts"]
    assert ["release.approval.maintenance.refresh","2.0.0"] in p.registration_for(after)["contracts"]
    before_contracts=p.registration_for(before)["contracts"]
    after_contracts=p.registration_for(after)["contracts"]
    assert [row for row in before_contracts if row[0]!="release.controller.maintenance.upgrade"]==[
        row for row in after_contracts if row[0]!="release.controller.maintenance.upgrade"]
    assert plan.files[-1].path == p.REGISTRATION
    assert plan.grants == args["grants"]
    assert p.APPROVAL_DB not in changed and p.APPROVAL_POLICY not in changed
    assert p.NATIVE_POLICY not in changed and p.HOST_POLICY not in changed
    assert "Lori-only" in p.refresh_profile(plan).title
    assert "policy expansion" in p.refresh_profile(plan).exclusions
    assert p.refresh_profile(plan).steps[0]["capability_version"]=="2.0.0"
    assert not plan.scope()["production_container_replacement_allowed"]
    assert not plan.scope()["provider_mutations_allowed"]


@pytest.mark.parametrize("case",[
    "extra_trusted_file","wrong_worker","wrong_handler","wrong_rollback_source",
    "original_v2_without_independent_admission","original_action_foreign",
])
def test_lori_exact_transition_denies_unreviewed_code_and_config(monkeypatch,case):
    args,_=enrollment_case(monkeypatch)
    if case=="extra_trusted_file":
        other="tools/pmv4_teams_objective_store.py"
        args["source"][other] += b"\n# extra\n"
    if case=="wrong_worker":args["source"][p.FINANCE_LORI_WORKER]+=b"\n# unreviewed\n"
    if case=="wrong_handler":args["source"][p.FINANCE_LORI_HANDLER]+=b"\n# unreviewed\n"
    if case=="wrong_rollback_source":
        monkeypatch.setattr(p,"FINANCE_LORI_ROOT_SOURCE_BEFORE","f"*40)
    if case in ("original_v2_without_independent_admission","original_action_foreign"):
        current=json.loads(args["observed"][p.CONFIG])
        current.update(controller_contract_version="2.0.0",
                       controller_contract_action=p.FINANCE_LORI_ACTION,
                       controller_contract_scope_schema=p.FINANCE_LORI_SCOPE_SCHEMA)
        if case=="original_action_foreign":current["controller_contract_action"]="OTHER-ACTION"
        args["observed"][p.CONFIG]=p.canonical(current)
        args["observed"][p.REGISTRATION]=p.canonical({
            "schema_version":"2.0","ready":True,"source_sha":current["source_sha"],
            "policy_digest":current["policy_digest"],
            "requester_identity_id":p.SERVICE,
            "contracts":[[p.CAPABILITIES[op],"1.0.0"]
                         for op in sorted(current["operations"])]
        })
    if case=="wrong_rollback_source":
        # A non-case refresh must not turn on V2; both code bytes changed but
        # the newly returned configuration stays the existing V1.
        plan=p.build_refresh_plan(**args)
        after=json.loads(next(f.after for f in plan.files if f.path==p.CONFIG))
        assert after.get("controller_contract_version") is None
        assert ["release.controller.maintenance.upgrade","1.0.0"] in p.registration_for(after)["contracts"]
    else:
        with pytest.raises(PermissionError):
            p.build_refresh_plan(**args)


def test_v1_repair_is_not_permission_to_enroll_lori(monkeypatch):
    args,_=enrollment_case(monkeypatch)
    before=json.loads(args["observed"][p.CONFIG])
    before.pop("maintenance_contract_version")
    before["operations"]=list(p.SUCCESSOR_OPERATIONS)
    args["grants"]=tuple(grant for grant in args["grants"] if
                         grant["capability"]!=p.CAPABILITIES[p.MAINTENANCE_COMPONENT])
    before["required_grants_sha256"]={
        grant["grant_id"]:p.hash_bytes(p.canonical(grant)) for grant in args["grants"]}
    args["observed"][p.CONFIG]=p.canonical(before)
    args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(before))
    with pytest.raises(PermissionError,match="REFRESH_LORI_INDEPENDENT_MAINTENANCE_V2_REQUIRED"):
        p.build_refresh_plan(**args)


def test_v1_refresh_remains_v1_and_disclaims_policy_expansion():
    args=refresh_fixture()
    plan=p.build_refresh_plan(**args)
    assert json.loads(next(f.after for f in plan.files if f.path==p.CONFIG)).get("controller_contract_version") is None
    profile=p.refresh_profile(plan)
    assert profile.title=="Repair the existing Jason approval infrastructure"
    assert profile.steps[0]["capability_version"]=="1.0.0"
    assert "policy expansion" in profile.exclusions


@pytest.mark.parametrize("name,value",[
    ("controller_contract_version","3.0.0"),
    ("controller_contract_action","FOREIGN-APPROVAL"),
    ("controller_contract_scope_schema","other-schema"),
])
def test_registration_denies_unreviewed_root_contract(name,value):
    cfg=json.loads(refresh_fixture()["observed"][p.CONFIG])
    cfg["files_sha256"]=dict(cfg["files_sha256"])
    cfg.update(controller_contract_version="2.0.0",
               controller_contract_action=p.FINANCE_LORI_ACTION,
               controller_contract_scope_schema=p.FINANCE_LORI_SCOPE_SCHEMA)
    cfg["files_sha256"][p.FINANCE_LORI_WORKER]=p.FINANCE_LORI_WORKER_SHA256
    cfg["files_sha256"][p.FINANCE_LORI_HANDLER]=p.FINANCE_LORI_HANDLER_SHA256
    cfg[name]=value
    with pytest.raises(PermissionError):
        p.registration_for(cfg)


def test_registration_denies_valid_names_with_incorrect_file_pins():
    cfg=json.loads(refresh_fixture()["observed"][p.CONFIG])
    cfg.update(controller_contract_version="2.0.0",
               controller_contract_action=p.FINANCE_LORI_ACTION,
               controller_contract_scope_schema=p.FINANCE_LORI_SCOPE_SCHEMA)
    with pytest.raises(PermissionError):
        p.registration_for(cfg)


def post_first_trust_case(monkeypatch):
    """Fixture for a *completed* signed first trust with both reviewed bytes loaded.

    The original PR fixture modeled maintenance V2 with the old worker bytes.
    A real first-trust transaction loads the new worker/handler before V2 is
    available, so the follow-on enrollment must be an exact config-only delta.
    """
    args = refresh_fixture()
    before = json.loads(args["observed"][p.CONFIG])
    before["source_sha"] = args["source_sha"]
    before["operations"] = list(p.MAINTENANCE_OPERATIONS)
    before["maintenance_contract_version"] = "2.0.0"
    before["production_release_contract_version"] = "2.0.0"
    args["grants"] += p.exact_grants((p.MAINTENANCE_COMPONENT,))
    before["required_grants_sha256"] = {
        grant["grant_id"]:p.hash_bytes(p.canonical(grant)) for grant in args["grants"]}
    args["source"] = {name:args["observed"][p.TRUSTED/name]
                      for name in p.TRUSTED_FILES}
    for name,key in ((p.FINANCE_LORI_WORKER,"FINANCE_LORI_WORKER_SHA256"),
                     (p.FINANCE_LORI_HANDLER,"FINANCE_LORI_HANDLER_SHA256")):
        monkeypatch.setattr(p,key,p.hash_bytes(args["source"][name]))
    before["files_sha256"] = {name:p.hash_bytes(args["source"][name])
                               for name in p.TRUSTED_FILES}
    args["observed"][p.CONFIG] = p.canonical(before)
    args["observed"][p.REGISTRATION] = p.canonical(p.registration_for(before))
    return args


def test_post_first_trust_lori_v2_is_exact_config_only(monkeypatch):
    args=post_first_trust_case(monkeypatch)
    # A new protected source revision (e.g., governed finance config follow-up)
    # supplies a distinct candidate SHA; trusted Root worker bytes are unchanged.
    args["source_sha"]="c"*40
    plan=p.build_refresh_plan(**args)
    changed={f.path for f in plan.files if f.before!=f.after}
    assert changed=={p.CONFIG,p.REGISTRATION}
    before=json.loads(args["observed"][p.CONFIG])
    after=json.loads(next(f.after for f in plan.files if f.path==p.CONFIG))
    assert after["source_sha"]==args["source_sha"]!=before["source_sha"]
    assert after["files_sha256"]==before["files_sha256"]
    assert {key:after[key] for key in before if key!="source_sha"}=={
        key:before[key] for key in before if key!="source_sha"}
    assert after["controller_contract_version"]=="2.0.0"
    assert after["controller_contract_action"]==p.FINANCE_LORI_ACTION
    assert after["controller_contract_scope_schema"]==p.FINANCE_LORI_SCOPE_SCHEMA
    assert p.registration_for(after)["contracts"]==[
        ["release.approval.maintenance.refresh","2.0.0"],
        ["release.controller.maintenance.upgrade","2.0.0"],
        ["release.production.native.promote","2.0.0"]]
    profile=p.refresh_profile(plan)
    assert "Lori-only" in profile.title
    assert "remain identical" in profile.impact
    assert profile.steps[0]["capability_version"]=="2.0.0"
    assert "policy expansion" in profile.exclusions
    assert plan.files[-1].path==p.REGISTRATION
    assert not plan.scope()["provider_mutations_allowed"]
    assert not plan.scope()["production_container_replacement_allowed"]


def test_post_first_trust_lori_only_same_bytes_new_main_sha(monkeypatch):
    args=post_first_trust_case(monkeypatch)
    args["source_sha"]="c"*40
    plan=p.build_refresh_plan(**args)
    after=json.loads(next(f.after for f in plan.files if f.path==p.CONFIG))
    assert after["source_sha"]==args["source_sha"]
    assert after["controller_contract_version"]=="2.0.0"
    assert {f.path for f in plan.files if f.before!=f.after}=={p.CONFIG,p.REGISTRATION}


@pytest.mark.parametrize("fault",[
    "maintenance_v1","production_v1","foreign_action","wrong_handler_pin",
    "wrong_worker_pin","already_enrolled","foreign_grants",
])
def test_post_first_trust_enrollment_fails_closed(monkeypatch,fault):
    args=post_first_trust_case(monkeypatch)
    args["source_sha"]="c"*40
    before=json.loads(args["observed"][p.CONFIG])
    if fault=="maintenance_v1":
        before["maintenance_contract_version"]="1.0.0"
    elif fault=="production_v1":
        before["production_release_contract_version"]="1.0.0"
    elif fault=="foreign_action":
        before["controller_contract_action"]="OTHER-ACTION"
    elif fault=="wrong_handler_pin":
        before["files_sha256"][p.FINANCE_LORI_HANDLER]="0"*64
    elif fault=="wrong_worker_pin":
        before["files_sha256"][p.FINANCE_LORI_WORKER]="0"*64
    elif fault=="already_enrolled":
        before.update(controller_contract_version="2.0.0",
                      controller_contract_action=p.FINANCE_LORI_ACTION,
                      controller_contract_scope_schema=p.FINANCE_LORI_SCOPE_SCHEMA)
    elif fault=="foreign_grants":
        args["grants"]=tuple(dict(g,status="revoked") for g in args["grants"])
    args["observed"][p.CONFIG]=p.canonical(before)
    if fault not in ("foreign_action","wrong_handler_pin","wrong_worker_pin",
                     "foreign_grants"):
        args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(before))
    with pytest.raises(PermissionError):
        p.build_refresh_plan(**args)


@pytest.mark.parametrize("target",[
    "tools/pmv4_objective_controller_upgrade.py",
    "tools/pmv4_teams_objective_store.py",
])
def test_other_reviewed_source_refresh_never_silently_enrolls_lori(monkeypatch,target):
    # A separately signed ordinary source refresh remains a legitimate
    # maintenance operation. It must NOT enroll the Lori policy implicitly.
    args=post_first_trust_case(monkeypatch)
    args["source_sha"]="c"*40
    args["source"][target]+=b"\n# changed source from separate review\n"
    plan=p.build_refresh_plan(**args)
    after=json.loads(next(f.after for f in plan.files if f.path==p.CONFIG))
    assert after.get("controller_contract_version") is None
    assert after.get("controller_contract_action") is None
    assert ["release.controller.maintenance.upgrade","1.0.0"] in p.registration_for(after)["contracts"]
    assert p.refresh_profile(plan).title=="Repair the existing Jason approval infrastructure"


def test_no_code_delta_does_not_open_any_v1_refresh(monkeypatch):
    args=post_first_trust_case(monkeypatch)
    before=json.loads(args["observed"][p.CONFIG])
    before["maintenance_contract_version"]="1.0.0"
    before["production_release_contract_version"]="1.0.0"
    args["observed"][p.CONFIG]=p.canonical(before)
    args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(before))
    with pytest.raises(PermissionError):
        p.build_refresh_plan(**args)


def test_same_sha_lori_refresh_remains_forbidden_to_native_contract(monkeypatch):
    from jason_runtime.native_approval_boundary import (
        MAINTENANCE_V2, validate_reviewed_contract_arguments)
    args=post_first_trust_case(monkeypatch)
    # No new revision: source and rollback would be equal, which native
    # maintenance REFRESH explicitly forbids. Fail before signed card creation.
    with pytest.raises(PermissionError,match="REFRESH_EXISTING_REGISTRATION"):
        p.build_refresh_plan(**args)
    args["source_sha"]="c"*40
    profile=p.refresh_profile(p.build_refresh_plan(**args))
    assert profile.steps[0]["arguments"]["candidate_sha"]!=profile.steps[0]["arguments"]["rollback_sha"]
    assert validate_reviewed_contract_arguments(MAINTENANCE_V2,
        profile.steps[0]["arguments"]) is None
    args["source_sha"]=json.loads(args["observed"][p.CONFIG])["source_sha"]
    same_args=dict(profile.steps[0]["arguments"],
                   candidate_sha=args["source_sha"])
    with pytest.raises(PermissionError,match="exact reviewed v2"):
        validate_reviewed_contract_arguments(MAINTENANCE_V2,same_args)


# Exercise the real constructors and canonical Ed25519 retained-history verifier.
# Immutable Git blobs are fixture data; all identities/state are disposable and
# native metadata/Git/systemd ports below never touch the live host.


def actual_finance_enrollment():
    repo=Path(__file__).resolve().parents[2]
    # Protected #3057 includes original v2 recovery and the shared receipt queue;
    # this is an immutable byte fixture, not an import or an execution authority.
    finance_source="d5ea1e972d1eb52cf6c5df5d61170af439430f3c"
    before_source={name:subprocess.check_output(
        ["git","-C",str(repo),"show",finance_source+":"+name]) for name in p.TRUSTED_FILES}
    assert {name:p.hash_bytes(before_source[name]) for name in p.IT_GLUE_TRUSTED_BEFORE}==p.IT_GLUE_TRUSTED_BEFORE
    initial=initial_args()
    initial["source"]=before_source
    initial["anchor_source"]={name:subprocess.check_output(
        ["git","-C",str(repo),"show",finance_source+":"+name]) for name in initial["anchor_source"]}
    admitted=p.build_initial_anchor_plan(**initial)
    observed={file.path:file.after for file in admitted.files if file.path in p.REFRESH_TARGETS}
    config=json.loads(observed[p.CONFIG])
    enrolled=p.build_refresh_plan(source_sha="e"*40,reviewed_sha="d"*40,
        observed=observed,source=before_source,grants=admitted.grants,
        evidence=dict(predecessor_scope=admitted.digest,policy_digest=config["policy_digest"],
                      unchanged_files={},native={},gates={}))
    observed={file.path:file.after for file in enrolled.files}
    config=json.loads(observed[p.CONFIG])
    assert config["controller_contract_version"]=="2.0.0"
    assert config["files_sha256"]=={name:p.hash_bytes(raw) for name,raw in before_source.items()}
    source={name:(repo/name).read_bytes() for name in p.TRUSTED_FILES}
    assert {name:p.hash_bytes(source[name]) for name in p.IT_GLUE_TRUSTED_AFTER}==p.IT_GLUE_TRUSTED_AFTER
    return dict(source_sha="a"*40,reviewed_sha="b"*40,observed=observed,source=source,
        grants=enrolled.grants,evidence=dict(predecessor_scope=enrolled.digest,
            policy_digest=config["policy_digest"],unchanged_files={},native={},gates={}))


@pytest.fixture
def completed_finance_case(controller,case,monkeypatch,tmp_path):
    c=controller
    args=actual_finance_enrollment()
    config=json.loads(args["observed"][p.CONFIG])
    original,envelope,sign,verify=case
    c.handler=controller_binding.ControllerUpgradeObjective(c.scope,config["policy_digest"],
        contract_version="2.0.0")
    monkeypatch.setattr(c.handler,"_verify_source",lambda **kw:None)
    profile=c.handler.profile
    material=deepcopy(original["material"])
    material["requests"]=[{**material["requests"][0],**profile.expected_steps()[0],"principal_id":p.SERVICE}]
    material["scope"].update(policy_digest=config["policy_digest"],
        allowed_capabilities=[controller_binding.CAPABILITY],
        expires_at=(NOW+timedelta(minutes=10)).isoformat())
    ports={**verify.ports,"policy_digest":config["policy_digest"],
        "allowed_components":frozenset({profile.component_id}),"registered_profiles":(profile,)}
    registry={key:ports[key] for key in ("policy_digest","allowed_components","registered_profiles")}
    root=tmp_path/"finance-history";root.mkdir(mode=0o700)
    store=RootObjectiveStore(root=root,production=False)
    store.retain_reviewed_offer(scope=c.scope,profile=profile,at=NOW-timedelta(seconds=20))
    aid=original["approval_id"]
    staged=store.stage(approval_id=aid,material=material,at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}),native_preflight=lambda _:True,**registry)
    store.record_delivery(approval_id=aid,provider_message_id=original["provider_message_id"],**registry)
    envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"]
    sign()
    claim=store.claim(approval_id=aid,step_index=0,signed_envelope=envelope,at=NOW,
                     verify_ports=ports,native_preflight=lambda *a:True)
    c.claim.clear();c.claim.update(claim)
    c.handler.execute(c.claim,reauthorize=c.reauthorize)
    store.complete_from_native_readback(approval_id=aid,step_index=0,native_readback=c.handler.readback)
    assert store.status(approval_id=aid)["state"]=="verified_complete"
    native=controller_binding.native
    old_git=native.git
    def git(*command):
        if command==("merge-base","--is-ancestor",c.scope["installer_sha"],config["source_sha"]):
            return b""
        return old_git(*command)
    monkeypatch.setattr(native,"git",git)
    def source(installer_sha,reviewed,candidate,rollback,*,historical):
        assert (installer_sha,reviewed,candidate,rollback,historical)==(
            config["source_sha"],c.scope["reviewed_sha"],c.scope["candidate_sha"],c.scope["rollback_sha"],True)
    monkeypatch.setattr(native,"verified_teams_source",source)
    monkeypatch.setattr(native,"verify_files",_REAL_CONTROLLER_VERIFY_FILES)
    monkeypatch.setattr(native.live,"exact_file",lambda path,**kw:c.contents[path])
    monkeypatch.setattr(native.live,"verify_installed_policy",
        lambda:json.loads(c.contents[controller_binding.upgrade.POLICY]))
    definition=next(node for node in ast.parse(installer.REFRESH_PROBE).body
                    if isinstance(node,ast.FunctionDef) and node.name=="completed_finance_predecessor")
    namespace=dict(store=store,cfg=config,auth=ports["authenticator"],
        machines=ports["allowed_machine_identities"],l=native.live,host=c.host,m=c.manifest,
        hashlib=hashlib)
    exec(compile(ast.Module(body=[definition],type_ignores=[]),"existing-refresh-probe","exec"),namespace)
    def observe():
        directory=store._plan(aid)
        records={aid:{"status":store.status(approval_id=aid)["state"],"records":{
            path.name:p.hash_bytes(path.read_bytes()) for path in directory.glob("*.json")}}}
        namespace["records"]=records
        with c.host.release_lock(c.manifest):
            proof=namespace["completed_finance_predecessor"]()
        args["evidence"]["native"]={"retained_plans":records,"completed_finance_controller":proof}
        args["evidence"]["unchanged_files"]={
            str(p.NATIVE/p.NATIVE_FILES["host"]):p.hash_bytes(c.contents[controller_binding.upgrade.INSTALLED]),
            str(p.NATIVE_POLICY):p.hash_bytes(c.contents[controller_binding.upgrade.POLICY])}
        return proof
    observe()
    return SimpleNamespace(args=args,store=store,aid=aid,profile=profile,controller=c,observe=observe,
                           namespace=namespace,config=config)


@pytest.mark.parametrize("controller",["finance_v2"],indirect=True)
def test_real_finance_completion_enrolls_only_exact_it_glue_contract(completed_finance_case):
    c=completed_finance_case
    plan=p.build_refresh_plan(**c.args)
    profile=p.refresh_profile(plan)
    before=json.loads(c.args["observed"][p.CONFIG])
    after=json.loads(next(file.after for file in plan.files if file.path==p.CONFIG))
    changed={file.path for file in plan.files if file.before!=file.after}
    assert changed=={p.CONFIG,p.REGISTRATION,*[p.TRUSTED/name for name in p.IT_GLUE_TRUSTED_AFTER]}
    assert after["controller_contract_version"]=="1.0.0"
    assert "controller_contract_action" not in after and "controller_contract_scope_schema" not in after
    excluded={"source_sha","files_sha256","controller_contract_version",
              "controller_contract_action","controller_contract_scope_schema"}
    assert {k:v for k,v in before.items() if k not in excluded}=={
        k:v for k,v in after.items() if k not in excluded}
    assert plan.grants==c.args["grants"]
    assert ["release.controller.maintenance.upgrade","1.0.0"] in p.registration_for(after)["contracts"]
    assert profile.steps[0]["capability_version"]=="2.0.0"
    assert "IT Glue" in profile.title and "four reviewed" in profile.impact
    assert "completed finance" in profile.impact and "own exact signed decision" in profile.exclusions
    assert not plan.scope()["provider_mutations_allowed"] and not plan.scope()["production_container_replacement_allowed"]
    assert c.store.reviewed_offer("coordinated-controller")["profile_sha256"]==c.profile.sha256
    assert c.store.status(approval_id=c.aid)["state"]=="verified_complete"
    # Revalidation after the exact trust change retains the same original proof.
    original=deepcopy(c.args["evidence"]["native"])
    c.config.update(after)
    assert c.observe()==original["completed_finance_controller"]
    assert c.args["evidence"]["native"]==original


@pytest.mark.parametrize("controller",["finance_v2"],indirect=True)
@pytest.mark.parametrize("fault",[
    "pre_finance","no_completion","unresolved","foreign_claim","wrong_scope",
    "wrong_host","wrong_policy","extra_trusted","wrong_worker","wrong_helper",
    "wrong_before_helper","wrong_action","wrong_schema","maintenance_v1","production_v1",
])
def test_it_glue_refresh_rejects_uncompleted_or_other_transition(completed_finance_case,fault):
    c=completed_finance_case;args=c.args
    before=json.loads(args["observed"][p.CONFIG])
    if fault=="pre_finance":
        before["controller_contract_version"]="1.0.0"
        del before["controller_contract_action"];del before["controller_contract_scope_schema"]
    elif fault=="no_completion":args["evidence"]["native"].pop("completed_finance_controller")
    elif fault=="unresolved":args["evidence"]["native"]["retained_plans"][c.aid]["status"]="indeterminate"
    elif fault=="foreign_claim":args["evidence"]["native"]["completed_finance_controller"]["teams_claim"]["approval_id"]="planapproval-"+"f"*32
    elif fault=="wrong_scope":args["evidence"]["native"]["completed_finance_controller"]["scope_sha256"]="not-a-scope"
    elif fault=="wrong_host":args["evidence"]["native"]["completed_finance_controller"]["host_sha256"]=controller_binding.FINANCE_HOST_BEFORE
    elif fault=="wrong_policy":args["evidence"]["unchanged_files"][str(p.NATIVE_POLICY)]="f"*64
    elif fault in ("extra_trusted","wrong_worker","wrong_helper"):
        name={"extra_trusted":"tools/pmv4_teams_objective_store.py",
              "wrong_worker":p.FINANCE_LORI_WORKER,
              "wrong_helper":"tools/scoped_backport_controller_upgrade.py"}[fault]
        args["source"][name]+=b"\n# unreviewed bytes\n"
    elif fault=="wrong_before_helper":
        name="tools/scoped_backport_controller_upgrade_root.py"
        args["observed"][p.TRUSTED/name]+=b"\n# unreviewed predecessor\n"
        before["files_sha256"][name]=p.hash_bytes(args["observed"][p.TRUSTED/name])
    elif fault=="wrong_action":before["controller_contract_action"]="OTHER-ACTION"
    elif fault=="wrong_schema":before["controller_contract_scope_schema"]="other-schema"
    elif fault=="maintenance_v1":before["maintenance_contract_version"]="1.0.0"
    elif fault=="production_v1":before["production_release_contract_version"]="1.0.0"
    args["observed"][p.CONFIG]=p.canonical(before)
    if fault not in ("wrong_action","wrong_schema"):
        args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(before))
    with pytest.raises(PermissionError):p.build_refresh_plan(**args)


@pytest.mark.parametrize("controller",["finance_v2"],indirect=True)
@pytest.mark.parametrize("fault",[
    "missing_outcome","changed_claim_scope","missing_claim_selector","changed_claim_version","foreign_signature",
    "foreign_intent","cross_scope_intent","changed_native_result","changed_before_image","changed_live_host","changed_live_policy",
])
def test_refresh_probe_requires_original_signed_and_native_finance_success(completed_finance_case,fault):
    c=completed_finance_case
    directory=c.store._plan(c.aid)
    native=controller_binding.native
    intent,result=native.attempt_paths(p.hash_bytes(p.canonical(c.controller.scope)))
    if fault=="missing_outcome":
        (directory/"outcome-0.json").unlink()
        assert c.observe() is None
        with pytest.raises(PermissionError,match="COMPLETED_FINANCE_REQUIRED"):p.build_refresh_plan(**c.args)
        return
    if fault in ("changed_claim_scope","missing_claim_selector","changed_claim_version"):
        path=directory/"claim-0.json";row=json.loads(path.read_bytes())
        if fault=="changed_claim_scope":row["step_material"]["arguments"]["action_id"]="OTHER-ACTION"
        elif fault=="missing_claim_selector":row["step_material"]["arguments"].pop("scope_schema_id")
        else:row["step_material"]["capability_version"]="1.0.0"
    elif fault=="foreign_signature":
        path=directory/"verified-decision.json";row=json.loads(path.read_bytes())
        row["signed_envelope"]["signature"]="forged"
    elif fault in ("foreign_intent","cross_scope_intent","changed_before_image"):
        path=intent;row=json.loads(path.read_bytes())
        if fault=="foreign_intent":row["teams_claim"]["claim_id"]="f"*64
        elif fault=="cross_scope_intent":row["scope_sha256"]="f"*64
        else:row["before_images"][0]="Zm9yZWlnbg=="
    elif fault=="changed_native_result":
        path=result;row=json.loads(path.read_bytes());row["status"]="controller_interrupted_rollback_verified"
    else:
        path=(controller_binding.upgrade.INSTALLED if fault=="changed_live_host"
              else controller_binding.upgrade.POLICY)
        c.controller.contents[path]+=b"\n# foreign\n"
        path=None
    if path is not None:path.write_bytes(p.canonical(row))
    with pytest.raises((PermissionError,AssertionError,ValueError)):c.observe()


@pytest.mark.parametrize("controller",["finance_v2"],indirect=True)
def test_separately_reviewed_ordinary_finance_repair_preserves_v2(completed_finance_case):
    c=completed_finance_case
    c.args["source"]={name:c.args["observed"][p.TRUSTED/name] for name in p.TRUSTED_FILES}
    c.args["source"]["tools/pmv4_teams_objective_store.py"]+=b"\n# separately reviewed repair\n"
    plan=p.build_refresh_plan(**c.args)
    after=json.loads(next(file.after for file in plan.files if file.path==p.CONFIG))
    assert after["controller_contract_version"]=="2.0.0"
    assert after["controller_contract_action"]==p.FINANCE_LORI_ACTION
    assert after["controller_contract_scope_schema"]==p.FINANCE_LORI_SCOPE_SCHEMA
    assert p.refresh_profile(plan).title=="Repair the existing Jason approval infrastructure"
    assert {file.path for file in plan.files if file.before!=file.after}=={
        p.CONFIG,p.REGISTRATION,p.TRUSTED/"tools/pmv4_teams_objective_store.py"}
