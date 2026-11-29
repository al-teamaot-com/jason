"""Current native composition uses only existing canonical service and exact profiles."""
from copy import deepcopy
from dataclasses import replace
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
from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry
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


def test_request_reviewed_binds_exact_candidate_and_reuses_existing_issuer(monkeypatch):
    from jason_runtime import native_objective_issuance as issuance
    comp="coordinated-release"
    name,version=CONTRACTS[comp]
    profile=dict(component_id=comp,policy_digest="b"*64,title="Review",impact="Bounded",
        exclusions="No other effects",maximum_lifetime_seconds=900,steps=[dict(
            capability_name=name,capability_version=version,arguments=dict(
                component_id=comp,candidate_sha="a"*40,rollback_sha="b"*40,
                scope_sha256="c"*64,manifest_sha256="d"*64))])
    digest=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    result=dict(profile=profile,profile_sha256=digest,expected_steps=[{
        **profile["steps"][0],"arguments":{**profile["steps"][0]["arguments"],"native_profile_sha256":digest}}])
    boundary=NativeApprovalBoundary(SimpleNamespace(call=lambda *a,**kw:deepcopy(result)),
        lambda:datetime.now(timezone.utc),(CONTRACTS[comp],),SERVICE,"b"*64)
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary)))
    calls=[]
    def issue(actual,**kw):
        assert actual is app
        calls.append(kw)
        return {"status":"awaiting_approval"}
    monkeypatch.setattr(issuance,"issue",issue)
    assert issuance.request_reviewed(app,component=comp,candidate="a"*40)["status"]=="awaiting_approval"
    assert calls==[dict(component=comp,scope="c"*64,request_id="c"*32)]
    for candidate in ("e"*40,"main"):
        with pytest.raises(PermissionError):
            issuance.request_reviewed(app,component=comp,candidate=candidate)
    result["expected_steps"][0]["arguments"]["scope_sha256"]="e"*64
    with pytest.raises(PermissionError):
        issuance.request_reviewed(app,component=comp,candidate="a"*40)
    assert len(calls)==1

def native_release_app(contracts=None):
    """In-memory installed composition; never reads host policy or registration."""
    contracts = contracts or (CONTRACTS["coordinated-release"],)
    registration = {**document(), "contracts": [list(item) for item in contracts]}
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    register_native_objective_actions(capabilities=capabilities, providers=providers,
        now=datetime.now(timezone.utc), contracts=contracts)
    policy = SimpleNamespace(digest=lambda: registration["policy_digest"])
    boundary = NativeApprovalBoundary(SimpleNamespace(), lambda: datetime.now(timezone.utc),
        contracts, SERVICE, registration["policy_digest"])
    issuer_handler = SimpleNamespace(native_boundary=boundary, policy=policy)
    issuer = SimpleNamespace(handler=issuer_handler, native_boundary=boundary,
                             capabilities=capabilities, policy=policy)
    handler = SimpleNamespace(issuer=issuer, native_boundary=boundary, policy=policy)
    return SimpleNamespace(universal_approval_handler=handler, capabilities=capabilities), registration


def test_release_route_preserves_owner_path_without_native_enrollment(monkeypatch):
    from jason_runtime import native_objective_issuance as issuance
    monkeypatch.setattr(issuance, "read_registration", lambda: None)
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    for handler in (None, SimpleNamespace(issuer=None), SimpleNamespace(
            issuer=SimpleNamespace(capabilities=registry))):
        app = SimpleNamespace(universal_approval_handler=handler, capabilities=registry)
        assert issuance.requires_native_release_approval(app) is False


@pytest.mark.parametrize("composed", [False, True])
def test_release_route_ignores_other_registered_native_contract(monkeypatch, composed):
    from jason_runtime import native_objective_issuance as issuance
    app, registration = native_release_app((CONTRACTS["coordinated-controller"],))
    monkeypatch.setattr(issuance, "read_registration", lambda: registration)
    if not composed:
        app = SimpleNamespace(universal_approval_handler=None)
    assert issuance.requires_native_release_approval(app) is False


@pytest.mark.parametrize("contracts", [(CONTRACTS["coordinated-release"],), tuple(CONTRACTS.values())])
def test_release_route_requires_exact_active_registered_composition(monkeypatch, contracts):
    from jason_runtime import native_objective_issuance as issuance
    app, registration = native_release_app(contracts)
    monkeypatch.setattr(issuance, "read_registration", lambda: registration)
    assert issuance.requires_native_release_approval(app) is True
    # A current policy change cannot reuse the previously composed digest.
    app.universal_approval_handler.policy.digest = lambda: "c" * 64
    with pytest.raises(PermissionError, match="policy changed"):
        issuance.requires_native_release_approval(app)


@pytest.mark.parametrize("drift", ["handler", "issuer", "issuer_handler", "all_boundaries",
    "handler_boundary", "issuer_boundary", "issuer_handler_boundary", "registry",
    "different_registry", "handler_policy", "issuer_policy", "issuer_handler_policy",
    "boundary_contracts", "boundary_policy", "boundary_requester"])
def test_release_route_denies_registered_but_missing_or_drifted_composition(monkeypatch, drift):
    from jason_runtime import native_objective_issuance as issuance
    app, registration = native_release_app()
    monkeypatch.setattr(issuance, "read_registration", lambda: registration)
    handler = app.universal_approval_handler
    issuer = handler.issuer
    if drift == "handler":
        app.universal_approval_handler = None
    elif drift == "issuer":
        handler.issuer = None
    elif drift == "issuer_handler":
        issuer.handler = None
    elif drift == "all_boundaries":
        handler.native_boundary = issuer.native_boundary = issuer.handler.native_boundary = None
    elif drift in ("handler_boundary", "issuer_boundary", "issuer_handler_boundary"):
        target = {"handler_boundary": handler, "issuer_boundary": issuer,
                  "issuer_handler_boundary": issuer.handler}[drift]
        target.native_boundary = None
    elif drift == "registry":
        app.capabilities = None
    elif drift == "different_registry":
        issuer.capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    elif drift in ("handler_policy", "issuer_policy", "issuer_handler_policy"):
        target = {"handler_policy": handler, "issuer_policy": issuer,
                  "issuer_handler_policy": issuer.handler}[drift]
        target.policy = None
    else:
        changes = {"boundary_contracts": {"contracts": (CONTRACTS["coordinated-controller"],)},
                   "boundary_policy": {"policy_digest": "c" * 64},
                   "boundary_requester": {"requester_identity_id": "another-service"}}[drift]
        boundary = replace(issuer.native_boundary, **changes)
        handler.native_boundary = issuer.native_boundary = issuer.handler.native_boundary = boundary
    with pytest.raises(PermissionError):
        issuance.requires_native_release_approval(app)


@pytest.mark.parametrize("drift", ["missing", "pilot", "suspended", "version", "ordinary"])
def test_release_route_denies_inexact_or_inactive_capability(monkeypatch, drift):
    from jason_runtime import native_objective_issuance as issuance
    app, registration = native_release_app()
    monkeypatch.setattr(issuance, "read_registration", lambda: registration)
    capability = app.capabilities.list_all()[0]
    registry = InMemoryCapabilityRegistry()
    changes = {"pilot": {"lifecycle_status": CapabilityLifecycle.PILOT},
               "suspended": {"lifecycle_status": CapabilityLifecycle.SUSPENDED},
               "version": {"version": "2.0.0"}, "ordinary": {"metadata": {}}}
    if drift != "missing":
        registry.register(replace(capability, **changes[drift]))
    app.capabilities = app.universal_approval_handler.issuer.capabilities = CapabilityRegistryService(registry=registry)
    with pytest.raises(PermissionError):
        issuance.requires_native_release_approval(app)


@pytest.mark.parametrize("evidence", ["boundary", "capability", "issuer_registry", "other_contract"])
def test_release_route_denies_native_evidence_without_trusted_registration(monkeypatch, evidence):
    from jason_runtime import native_objective_issuance as issuance
    contracts = ((CONTRACTS["coordinated-controller"],) if evidence == "other_contract" else None)
    app, registration = native_release_app(contracts)
    monkeypatch.setattr(issuance, "read_registration", lambda: None)
    if evidence == "boundary":
        app.capabilities = app.universal_approval_handler.issuer.capabilities = None
    elif evidence in ("capability", "other_contract"):
        app.universal_approval_handler = None
    else:
        app.capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        handler = app.universal_approval_handler
        handler.native_boundary = handler.issuer.native_boundary = handler.issuer.handler.native_boundary = None
    with pytest.raises(PermissionError, match="no trusted registration"):
        issuance.requires_native_release_approval(app)


def test_release_route_denies_release_evidence_with_only_other_registration(monkeypatch):
    from jason_runtime import native_objective_issuance as issuance
    app, registration = native_release_app()
    registration["contracts"] = [list(CONTRACTS["coordinated-controller"])]
    monkeypatch.setattr(issuance, "read_registration", lambda: registration)
    with pytest.raises(PermissionError):
        issuance.requires_native_release_approval(app)


@pytest.mark.parametrize("error", [PermissionError("untrusted registration"),
    OSError("unsafe registration path"), ValueError("malformed registration")])
def test_release_route_never_treats_bad_registration_as_absent(monkeypatch, error):
    from jason_runtime import native_objective_issuance as issuance
    def fail():
        raise error
    monkeypatch.setattr(issuance, "read_registration", fail)
    with pytest.raises(type(error)):
        issuance.requires_native_release_approval(SimpleNamespace(universal_approval_handler=None))
