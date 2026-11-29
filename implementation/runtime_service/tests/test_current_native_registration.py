"""Current native composition uses only existing canonical service and exact profiles."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from types import SimpleNamespace
from pathlib import Path

import pytest

from jason_runtime.native_approval_boundary import (
    CONTRACTS, NativeApprovalBoundary, parse_registration, read_registration,
)
from jason_runtime.native_objective_issuance import review
from jason_runtime.owner_objective_capabilities import register_native_objective_actions
from jason_runtime.registry_approval_policy import validate_document, resolve_route
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry
from tools.owner_objective_current_scope import desired_approval_policy, desired_host_policy, exact_grants, OWNER, SERVICE
from tools.owner_objective_root_worker import current_registration


def document():
    return dict(schema_version="2.0", ready=True, source_sha="a"*40,
                policy_digest="b"*64, requester_identity_id=SERVICE,
                contracts=[list(CONTRACTS["coordinated-release"])])


def test_exact_root_registration_roundtrip(tmp_path):
    f = tmp_path / "registration.json"
    assert read_registration(f, uid=os.getuid()) is None
    f.write_text(json.dumps(document()))
    f.chmod(0o444)
    assert read_registration(f, uid=os.getuid()) == document()
    f.chmod(0o644)
    with pytest.raises(PermissionError):
        read_registration(f, uid=os.getuid())


@pytest.mark.parametrize("field,value", [("ready",False),("contracts",[["shell.exec","1.0.0"]]),
    ("contracts",[]),("contracts",[list(CONTRACTS["coordinated-release"])]*2),
    ("requester_identity_id","user"),("source_sha","main"),("policy_digest","x")])
def test_registration_denies_changed_contract(field,value):
    d = document()
    d[field] = value
    with pytest.raises(PermissionError):
        parse_registration(json.dumps(d))


def test_root_registration_matches_runtime_schema():
    d = document()
    root = current_registration(dict(operations=["coordinated-release"],requester_identity_id=SERVICE,
        policy_path="/var/lib/jason/authority/universal-approval-policy.json",
        authority_db="/var/lib/jason/authority/authority.sqlite3",
        bindings_db="/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3",
        activation_path="/etc/jason-owner-release/coordinated-readback/owner-objective-registration.json",
        source_sha=d["source_sha"],policy_digest=d["policy_digest"]))
    assert parse_registration(json.dumps(root)) == d


def test_policy_delta_preserves_existing_routes_and_narrow_grants():
    before = json.loads((Path(__file__).resolve().parents[3] / "config/universal-approval-policy-v2.json").read_text())
    original = deepcopy(before)
    after = desired_approval_policy(before, ["coordinated-release"])
    validate_document(after)
    assert before == original
    org = after["organizations"]["aot"]
    old = before["organizations"]["aot"]
    assert org["routes"][:-1] == old["routes"]
    assert org["role_members"] == old["role_members"]
    caps = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_native_objective_actions(capabilities=caps,providers=providers,
        now=datetime.now(timezone.utc),contracts=tuple(CONTRACTS.values()))
    assert resolve_route(org,caps,CONTRACTS["coordinated-release"][0],"execute")[1]["id"] == "native-owner-objectives"
    with pytest.raises(PermissionError):
        resolve_route(org,caps,CONTRACTS["coordinated-controller"][0],"execute")
    assert {g["subject_id"] for g in exact_grants(["coordinated-release"])} == {OWNER,SERVICE}
    assert all(g["client_id"] is None and g["approval_required"] == (g["subject_id"] == SERVICE)
               for g in exact_grants(["coordinated-release"]))
    host = dict(schema_version="1.0",allowed_system_units=["existing.service"], allowed_running_containers=["runtime"])
    assert desired_host_policy(host)["allowed_running_containers"] == host["allowed_running_containers"]


def test_review_selects_only_exact_root_derived_scope():
    comp = "coordinated-release"
    name, version = CONTRACTS[comp]
    profile = dict(component_id=comp,policy_digest="b"*64,title="Reviewed",impact="Bounded",exclusions="Everything else",
        maximum_lifetime_seconds=900,steps=[dict(capability_name=name,capability_version=version,
            arguments=dict(component_id=comp,candidate_sha="a"*40,rollback_sha="b"*40,
                           scope_sha256="c"*64,manifest_sha256="d"*64))])
    digest = hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    result = dict(profile=profile,profile_sha256=digest,expected_steps=[dict(
        **{k:v for k,v in profile["steps"][0].items() if k!="arguments"},
        arguments={**profile["steps"][0]["arguments"],"native_profile_sha256":digest})])
    boundary = NativeApprovalBoundary(SimpleNamespace(call=lambda *a,**kw:result),
        lambda:datetime.now(timezone.utc), (CONTRACTS[comp],), SERVICE, "b"*64)
    assert review(boundary,comp,"c"*64)[1]==digest
    with pytest.raises(PermissionError):
        review(boundary,comp,"e"*64)
    result["expected_steps"][0]["arguments"]["scope_sha256"]="e"*64
    with pytest.raises(PermissionError):
        review(boundary,comp,"c"*64)


def test_prepare_review_rechecks_root_scope_without_issuing_card():
    from jason_runtime.native_objective_issuance import prepare_review
    comp="coordinated-controller"
    name,version=CONTRACTS[comp]
    profile=dict(component_id=comp,policy_digest="d"*64,title="Review",impact="Bounded",
        exclusions="No effects",maximum_lifetime_seconds=900,steps=[dict(capability_name=name,
        capability_version=version,arguments=dict(component_id=comp,candidate_sha="a"*40,
        rollback_sha="b"*40,scope_sha256="c"*64,manifest_sha256="c"*64))])
    digest=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    result=dict(profile=profile,profile_sha256=digest,expected_steps=[{
        **profile["steps"][0],"arguments":{**profile["steps"][0]["arguments"],"native_profile_sha256":digest}}])
    calls=[]
    def call(op,**kw):
        calls.append((op,kw))
        return deepcopy(result)
    boundary=NativeApprovalBoundary(SimpleNamespace(call=call),lambda:datetime.now(timezone.utc),
        (CONTRACTS[comp],),SERVICE,"d"*64)
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary)))
    args=dict(component=comp,candidate="a"*40,reviewed="e"*40,rollback="b"*40)
    assert prepare_review(app,**args)["status"]=="reviewed_not_approved"
    assert [x[0] for x in calls]==["prepare","review"]
    with pytest.raises(PermissionError,match="changed"):
        prepare_review(app,**{**args,"rollback":"f"*40})
    with pytest.raises(PermissionError):
        prepare_review(app,**{**args,"component":"coordinated-release"})


@pytest.mark.parametrize("version", ["1.0.0", "2.0.0"])
def test_registration_accepts_only_one_independently_admitted_maintenance_version(version):
    d = document()
    d["contracts"] = [["release.approval.maintenance.refresh", version]]
    assert parse_registration(json.dumps(d))["contracts"] == d["contracts"]
    d["contracts"].append(["release.approval.maintenance.refresh", "2.0.0" if version == "1.0.0" else "1.0.0"])
    with pytest.raises(PermissionError):
        parse_registration(json.dumps(d))


def v2_boundary(*, admitted_version="2.0.0", action="ENROLL-EXACT-FINITE-CLIENT-AUTHORITY",
                schema="authority-enrollment-v1", same_source=False):
    name = "release.approval.maintenance.refresh"
    component = "approval-infrastructure"
    args = dict(component_id=component, candidate_sha="a"*40, rollback_sha=("a" if same_source else "b")*40,
                scope_sha256="c"*64, manifest_sha256="d"*64, action_id=action, scope_schema_id=schema)
    profile = dict(component_id=component, policy_digest="e"*64, title="Exact enrollment",
        impact="Four local action grants and fixed policies", exclusions="No target client grants",
        maximum_lifetime_seconds=900,
        steps=[dict(capability_name=name,capability_version="2.0.0",arguments=args)])
    digest=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    result=dict(profile=profile,profile_sha256=digest,expected_steps=[{
        **profile["steps"][0], "arguments":{**args,"native_profile_sha256":digest}}])
    calls=[]
    def call(op,**kw):
        calls.append((op,kw))
        return deepcopy(result)
    boundary=NativeApprovalBoundary(SimpleNamespace(call=call),lambda:datetime.now(timezone.utc),
        ((name, admitted_version),),SERVICE,"e"*64)
    return boundary,calls


@pytest.mark.parametrize("action,schema", [
    ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
])
def test_review_and_prepare_use_only_root_admitted_v2_exact_scope(action,schema):
    from jason_runtime.native_objective_issuance import prepare_review
    boundary,calls=v2_boundary(action=action,schema=schema)
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary)))
    result=prepare_review(app,component="approval-infrastructure",candidate="a"*40,reviewed="f"*40,rollback="b"*40,
        action_id=action,scope_schema_id=schema)
    assert result["status"]=="reviewed_not_approved"
    assert result["profile"]["steps"][0]["capability_version"]=="2.0.0"
    assert result["profile"]["steps"][0]["arguments"]["action_id"]==action
    assert [x[0] for x in calls]==["prepare","review"]


@pytest.mark.parametrize("version,action,schema", [
    ("1.0.0","ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","authority-enrollment-v1"),
    ("2.0.0","REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE","authority-enrollment-v1"),
    ("2.0.0","ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","native-approval-closure-v2"),
    ("2.0.0","SHELL-EXEC","authority-enrollment-v1"),
])
def test_v2_cannot_be_selected_by_new_arguments_or_mixed_action_schema(version,action,schema):
    boundary,_=v2_boundary(admitted_version=version,action=action,schema=schema)
    with pytest.raises(PermissionError):
        review(boundary,"approval-infrastructure","c"*64)


def test_v2_omitted_selector_cannot_silently_review_authority_enrollment():
    from jason_runtime.native_objective_issuance import prepare_review
    boundary,_=v2_boundary()
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary)))
    with pytest.raises(PermissionError, match="changed"):
        prepare_review(app,component="approval-infrastructure",candidate="a"*40,reviewed="f"*40,rollback="b"*40)


@pytest.mark.parametrize("version,action,schema", [
    ("1.0.0","ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","authority-enrollment-v1"),
    ("2.0.0",None,"authority-enrollment-v1"),
    ("2.0.0","ENROLL-EXACT-FINITE-CLIENT-AUTHORITY",None),
    ("2.0.0","ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","native-approval-closure-v2"),
])
def test_prepare_rejects_missing_or_unadmitted_scope_selector_before_root_call(version,action,schema):
    from jason_runtime.native_objective_issuance import prepare_review
    boundary,calls=v2_boundary(admitted_version=version)
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary)))
    with pytest.raises(PermissionError):
        prepare_review(app,component="approval-infrastructure",candidate="a"*40,reviewed="f"*40,rollback="b"*40,
            action_id=action,scope_schema_id=schema)
    assert not calls


@pytest.mark.parametrize("same_source", [False, True])
def test_existing_native_issue_reaches_real_shared_plan_and_original_signed_teams_callback(tmp_path, same_source):
    from dataclasses import replace
    from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
    from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
    from jason_runtime.native_objective_issuance import issue
    from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
    from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime, UniversalApprovalPolicyFile
    from test_shared_native_approval_boundary import DisposableRoot
    from test_universal_plan_issuance import Delivery
    from test_universal_teams_approval_runtime import setup, NOW, signed, click

    env=setup(tmp_path)
    name="release.approval.maintenance.refresh"
    env.identities.put(IdentityRecord(SERVICE,"service","aot"))
    env.identities.put(IdentityRecord("approver-a","human","aot"))
    env.bindings.put(MicrosoftIdentityBinding("tenant","object-approver-a","approver-a",client_id=None))
    for actor in (SERVICE,"approver-a"):
        env.grants.put(AuthorityGrant("v2-"+actor,actor,name,"aot",None,PermissionMode.EXECUTE,
            approval_required=actor==SERVICE))
    document={"schema_version":"2.0","policy_version":"fixture-v2","enabled":True,"organizations":{"aot":{
        "role_members":{"owner":["approver-a"]},"class_roles":{"owner":["owner"]},
        "disabled_principals":[],"max_risk":3,"production_allowed":True,
        "request_retention_allowed":True,"max_ttl_seconds":1800,
        "routes":[{"id":"native-owner-objectives","approval_classes":["owner"],"risk_levels":["critical"],
            "data_classifications":["internal"],"permission_modes":["execute"],
            "registry_metadata":{"native_objective":["true"],"operation":["refresh"]},"requester_kinds":["service"]}],
        "service_requesters":{SERVICE:{"microsoft_tenant_id":"tenant","maximum_plan_steps":2,
            "route_ids":["native-owner-objectives"],"client_ids":[None]}}}}}
    env.policy.write_text(json.dumps(document));env.policy.chmod(0o600)
    caps=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers=ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_native_objective_actions(capabilities=caps,providers=providers,now=NOW,contracts=((name,"2.0.0"),))
    policy=UniversalApprovalPolicyFile(env.policy,capabilities=caps)
    base,_=v2_boundary(same_source=same_source)
    review_result=base.client.call("review",component_id="approval-infrastructure")
    profile=review_result["profile"];profile["policy_digest"]=policy.digest()
    digest=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    review_result["profile_sha256"]=digest
    review_result["expected_steps"][0]["arguments"]["native_profile_sha256"]=digest
    class Root(DisposableRoot):
        def stage(self,*,proposal,requests,pending):
            assert pending.authorized_approver_ids==("approver-a",)
            assert [(v.capability_name,v.capability_version) for v in requests]==[(name,"2.0.0")]
            assert dict(requests[0].arguments)==review_result["expected_steps"][0]["arguments"]
            self.staged[proposal.approval_id]=proposal.plan_fingerprint
            return {"approval_id":proposal.approval_id,"plan_fingerprint":proposal.plan_fingerprint,
                "card_instance_challenge":"b"*48}
        def call(self,operation,**kwargs):
            if operation=="review":
                assert kwargs=={"component_id":"approval-infrastructure"}
                return deepcopy(review_result)
            return super().call(operation,**kwargs)
    root=Root()
    boundary=NativeApprovalBoundary(root,lambda:NOW,((name,"2.0.0"),),SERVICE,policy.digest())
    authority=env.handler.service.teams_flow.resume_bridge.authority
    h=build_universal_teams_approval_runtime(mode="enforced",database_path=tmp_path/"plans.db",
        policy_path=env.policy,bindings=env.bindings,identities=env.identities,grants=env.grants,
        formal_approvals=env.approvals,authority=authority,authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({"registered-gateway"}),orchestrator=env.provider,
        governed_execution_ledger=env.execution_ledger,clock=lambda:NOW,capabilities=caps)
    h=replace(h,native_boundary=boundary)
    ordinary=Delivery()
    issuer=UniversalPlanIssuer(h,h.policy,authority,caps,env.bindings,ordinary,clock=lambda:NOW,native_boundary=boundary)
    env.handler=replace(h,issuer=issuer)
    app=SimpleNamespace(universal_approval_handler=env.handler)
    result=issue(app,component="approval-infrastructure",scope="c"*64,request_id="a"*32)
    identifier=result["approval_id"]
    assert result["status"]=="awaiting_approval" and not ordinary.requests and not env.provider.calls
    retained=env.handler.requests.steps(identifier)[0]
    assert retained.principal_id==SERVICE and retained.arguments["action_id"]=="ENROLL-EXACT-FINITE-CLIENT-AUTHORITY"
    proposal=env.handler.proposals.require(identifier)
    envelope=signed(env,proposal)
    assert click(env,envelope)["plan_status"]=="queued"
    assert root.admitted[identifier]==envelope
    accepted=env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier)
    assert env.handler.requests.transport_evidence(accepted.authentication_evidence_hash)==envelope
    assert not env.provider.calls
    repeat=issue(app,component="approval-infrastructure",scope="c"*64,request_id="a"*32)
    assert repeat["reissued"] is False and len(root.delivered)==1
