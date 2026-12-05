"""Only the exact initial signed-Teams upgrade under original V1 native worker."""
from copy import deepcopy
from types import SimpleNamespace
import pytest

from tools import owner_objective_root_worker as worker
from tools import owner_objective_initial_anchor_teams as domain
from tools import owner_objective_initial_anchor_teams_host as host
from tools import owner_objective_current_install_plan as p
from test_owner_objective_initial_anchor_signed_teams_review import case as existing_case


def offer(case):
    plan,profile,store,claim,events,options=case
    return plan,profile,{
        "profile":profile.material(),
        "profile_sha256":profile.sha256,
        "scope":plan.scope(),
    },{"policy_digest":profile.policy_digest,
       "maintenance_contract_version":"1.0.0"}


def test_existing_v1_native_worker_only_selects_exact_initial_bootstrap(
    existing_case,monkeypatch
):
    plan,profile,row,cfg=offer(existing_case)
    typed=worker.ApprovalInfrastructureObjective(row,cfg)
    assert typed._initial_teams_first_root is True
    calls=[]
    monkeypatch.setattr(worker,"anchor_call",lambda operation,*args:
        calls.append((operation,args)) or {"ready":True})
    assert typed.preflight(step_index=0,after_attempt=False) is True
    assert typed.prove_unattempted({"claim_id":"e"*64}) is True
    assert calls==[
        ("preflight-initial-teams",(plan.digest,)),
        ("preflight-initial-teams",(plan.digest,)),
    ]


@pytest.mark.parametrize("mutation",[
    "other_action","other_schema","extra_privilege","other_contract",
    "source_retarget","unscoped_v1","other_component",
])
def test_old_v1_native_worker_denies_scope_or_authority_expansion(
    existing_case,mutation
):
    plan,profile,row,cfg=offer(existing_case)
    row=deepcopy(row)
    args=row["profile"]["steps"][0]["arguments"]
    if mutation=="other_action":args["action_id"]="ENABLE-ROOT-SHELL"
    elif mutation=="other_schema":args["scope_schema_id"]="unknown-v1"
    elif mutation=="extra_privilege":args["sudo"]=True
    elif mutation=="other_contract":row["profile"]["steps"][0][
        "capability_version"]="2.0.0"
    elif mutation=="source_retarget":args["candidate_sha"]="a"*40
    elif mutation=="unscoped_v1":args.pop("scope_sha256")
    elif mutation=="other_component":args["component_id"]="coordinated-controller"
    with pytest.raises((PermissionError,ValueError)):
        worker.ApprovalInfrastructureObjective(row,cfg)


def test_root_initial_anchor_catalogue_literal_and_fixed_dispatch():
    from tools import owner_objective_current_scope as control
    from tools import owner_objective_maintenance_anchor as anchor
    from pathlib import Path
    actions,names=control.anchor_source_declarations(
        Path(anchor.__file__).read_bytes(),control.ANCHOR_FILES)
    exact=[a for a in actions
           if (a["action_id"],a["scope_schema_id"])==
              (p.INITIAL_ANCHOR_ACTION,p.INITIAL_ANCHOR_SCHEMA)]
    assert len(exact)==1
    assert exact[0]["component_id"]=="approval-infrastructure"
    assert exact[0]["capability_version"]=="1.0.0"
    assert {"tools/owner_objective_initial_anchor_teams_host.py",
            "tools/owner_objective_initial_anchor_teams.py"}<=set(names)
    assert "review-initial-teams" in (
        __import__("inspect").getsource(worker.anchor_call))
    assert "preflight-initial-teams" in (
        __import__("inspect").getsource(worker.anchor_call))


def test_schema3_bootstrap_never_admits_new_initial_install_without_old_intent(
    monkeypatch
):
    from tools import owner_objective_maintenance_anchor as anchor
    import inspect
    source=inspect.getsource(anchor.handle_handoff)
    assert "SCHEMA3_ORIGINAL_FIRST_TRUST_RECOVERY_ONLY" in source
    assert "dispatch_initial_teams_handoff" in source
    assert "initial-teams-consumed.json" in source


def test_original_v1_native_worker_prepares_only_sealed_initial_teams_source(
    existing_case, tmp_path, monkeypatch
):
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    import json
    plan,profile,source_offer,config=offer(existing_case)
    config=dict(config,source_sha="c"*40,
        activation_path="/unused",requester_identity_id="jason-autonomy-worker",
        operations=["approval-infrastructure"],
        tenant_id="tenant",owner_oid="owner",owner_identity_id="regular-owner")
    store=RootObjectiveStore(root=tmp_path,production=False)
    registered=worker.RegisteredNativeOperations((),allow_empty=True)
    ports=dict(registered_profiles=registered.profiles,
        policy_digest=profile.policy_digest,
        current_owner_identity=lambda tenant,oid:
            "regular-owner" if (tenant,oid)==("tenant","owner") else None)
    monkeypatch.setattr(worker,"root_read",lambda path:
        json.dumps({"ready":True,"source_sha":"c"*40}).encode())
    calls=[]
    def root_anchor(operation,*args,**kwargs):
        calls.append((operation,args,kwargs))
        return source_offer
    monkeypatch.setattr(worker,"anchor_call",root_anchor)
    message=dict(schema_version="1.0",operation="prepare",
        observation_id="1"*32,component_id="approval-infrastructure",
        action_id=p.INITIAL_ANCHOR_ACTION,
        scope_schema_id=p.INITIAL_ANCHOR_SCHEMA,
        candidate_sha=plan.source_sha,
        reviewed_sha=plan.reviewed_sha,
        rollback_sha="a"*40)
    result=worker.process(message,config,
        (store,registered,ports,None,p.canonical))
    assert result["profile_sha256"]==profile.sha256
    assert store.reviewed_offer("approval-infrastructure")["scope"]==plan.scope()
    assert calls==[("review-initial-teams",
                    (plan.source_sha,plan.reviewed_sha,"a"*40),{})]
    assert not list(tmp_path.glob("planapproval-*"))
    altered=dict(message,action_id="ENABLE-FOREIGN-ROOT")
    with pytest.raises(PermissionError,match="EXPLICIT_TYPED_ACTION_REQUIRED"):
        worker.process(altered,config,(store,registered,ports,None,p.canonical))
    assert len(calls)==1
