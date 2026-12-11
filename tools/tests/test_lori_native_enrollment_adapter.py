"""Source-only checks for the *existing* native Root closure-refresh planner.

No fixture can write Root; the adapter is not an authority issuer or executor.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tools import owner_objective_current_install_plan as p
from test_owner_objective_current_install import refresh_fixture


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
