"""Current config-based Owner gate and non-mutating caller diagnosis."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from jason_mcp import owner_policy, server

REPO = Path(__file__).resolve().parents[3]


def raw_policy():
    return json.loads((REPO / "config/jason-owner-authorization-profile.json").read_text())


@pytest.fixture
def current(monkeypatch):
    doc = raw_policy()
    p = owner_policy.validate_policy(doc)
    holder = {"policy": p}
    binding = SimpleNamespace(status="active", client_id=None, jason_identity_id=p.owner_principal)
    identity = SimpleNamespace(status="active", identity_type="human", organization_id=p.organization,
                               identity_id=p.owner_principal)
    token = SimpleNamespace(claims={"tid":p.tenant,"oid":p.owner_oid})
    def find(**kw):
        assert kw == {"microsoft_tenant_id":holder["policy"].tenant,
                      "microsoft_object_id":holder["policy"].owner_oid}
        return binding
    app = SimpleNamespace(
        microsoft_identity_bindings=SimpleNamespace(find=find),
        identity_authority=SimpleNamespace(identities=SimpleNamespace(get=lambda principal:identity)),
    )
    monkeypatch.setattr(owner_policy,"read_policy",lambda:holder["policy"])
    monkeypatch.setattr(server,"get_access_token",lambda:token)
    monkeypatch.setattr(server,"_runtime",lambda:app)
    monkeypatch.setattr(server,"_authenticated_write_identity",
                        lambda:pytest.fail("legacy/JIT identity path used"))
    monkeypatch.setattr(server,"approval_owner_identities",
                        lambda:pytest.fail("legacy Owner allowlist used"))
    monkeypatch.setattr(server,"JASON_ENTRA_TENANT_ID",p.tenant)
    monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE","")
    return SimpleNamespace(doc=doc,p=p,holder=holder,token=token,binding=binding,identity=identity)


def gates():
    return (server._authority_admin_owner,server._release_approval_owner,server._component_approval_owner)


def test_current_policy_accepts_only_the_configured_normal_account(current):
    for gate in gates():
        assert gate()==(current.p.owner_principal,current.p.organization)
    assert server._owner_identity_policy_readback()["caller_status"]=="verified_licensed_jason_owner"
    current.token.claims["oid"]=current.p.microsoft_admin_oid
    for gate in gates():
        with pytest.raises(PermissionError,match="JASON_LICENSED_OWNER_REQUIRED"):
            gate()
    assert server._owner_identity_policy_readback()["caller_status"]=="microsoft_admin_not_jason_owner"


@pytest.mark.parametrize("field,value",[
    ("status","revoked"),("client_id","foreign"),("jason_identity_id","person-al")])
def test_existing_binding_required(current,field,value):
    setattr(current.binding,field,value)
    for gate in gates():
        with pytest.raises(PermissionError,match="JASON_OWNER_BINDING_NOT_VERIFIED"):
            gate()
    assert server._owner_identity_policy_readback()["caller_status"]=="licensed_owner_binding_not_verified"


@pytest.mark.parametrize("field,value",[
    ("status","disabled"),("identity_type","service"),("organization_id","foreign"),
    ("identity_id","person-al")])
def test_active_human_identity_required(current,field,value):
    setattr(current.identity,field,value)
    for gate in gates():
        with pytest.raises(PermissionError,match="JASON_OWNER_BINDING_NOT_VERIFIED"):
            gate()


def test_config_reload_disables_gate_without_rebuild(current):
    current.holder["policy"]=owner_policy.validate_policy({**current.doc,"enabled":False})
    for gate in gates():
        with pytest.raises(owner_policy.OwnerPolicyError,match="JASON_OWNER_POLICY_DISABLED"):
            gate()
    assert server._owner_identity_policy_readback()["policy_status"]=="JASON_OWNER_POLICY_DISABLED"
    current.holder["policy"]=current.p
    assert server._authority_admin_owner()==(current.p.owner_principal,current.p.organization)


def test_current_policy_cannot_be_overridden_by_legacy_environment(current,monkeypatch):
    monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE","admin-separated-v1")
    for gate in gates():
        with pytest.raises(owner_policy.OwnerPolicyError,match="JASON_OWNER_POLICY_CONFLICT"):
            gate()


def test_installed_current_mode_missing_policy_denies_not_legacy(current,monkeypatch,tmp_path):
    marker=tmp_path/"registration.json"
    marker.write_text("{}")
    monkeypatch.setattr(owner_policy,"CURRENT_ACTIVATION",marker)
    def absent():
        raise owner_policy.OwnerPolicyError("JASON_OWNER_POLICY_NOT_INSTALLED")
    monkeypatch.setattr(owner_policy,"read_policy",absent)
    for gate in gates():
        with pytest.raises(owner_policy.OwnerPolicyError,match="JASON_OWNER_POLICY_NOT_INSTALLED"):
            gate()
    assert server._owner_identity_policy_readback()["policy_status"]=="JASON_OWNER_POLICY_NOT_INSTALLED"


@pytest.mark.parametrize("change",[
    {"microsoft_admin_jason_owner_authority":True},
    {"jason_owner_identity":"person-al"},
    {"enabled":"true"},
    {"preserve_production_freeze":False},
    {"approval_per_exact_action":False},
    {"provider_execution_uses_jason_service_identity":False},
    {"unexpected":"*"},
])
def test_invalid_config_denied(change):
    with pytest.raises(owner_policy.OwnerPolicyError):
        owner_policy.validate_policy({**raw_policy(),**change})


def test_admin_object_must_differ_from_owner():
    doc=raw_policy()
    with pytest.raises(owner_policy.OwnerPolicyError,match="BINDING_CONFLICT"):
        owner_policy.validate_policy({**doc,"microsoft_admin_object_id":doc["jason_owner_object_id"]})

@pytest.mark.skipif(os.geteuid()!=0, reason="Requires isolated root-custodied disposable fixture")
def test_root_file_is_reloaded_and_untrusted_or_duplicate_config_denied(tmp_path):
    # This test operates on a disposable fixture, never on the actual policy.
    path = tmp_path / "owner.json"
    doc = raw_policy()
    path.write_text(json.dumps(doc))
    path.chmod(0o444)
    assert owner_policy.read_policy(path).enabled
    # Authorized file replacement is observed immediately by the same reader.
    replacement = tmp_path / "replacement.json"
    replacement.write_text(json.dumps({**doc,"enabled":False}))
    replacement.chmod(0o444)
    replacement.replace(path)
    assert not owner_policy.read_policy(path).enabled
    path.chmod(0o644)
    with pytest.raises(owner_policy.OwnerPolicyError,match="UNTRUSTED"):
        owner_policy.read_policy(path)
    path.chmod(0o444)
    path.unlink()
    path.symlink_to(tmp_path / "absent.json")
    with pytest.raises(owner_policy.OwnerPolicyError):
        owner_policy.read_policy(path)
    path.unlink()
    path.write_text(json.dumps(doc)[:-1]+',"enabled":false}')
    path.chmod(0o444)
    with pytest.raises(owner_policy.OwnerPolicyError,match="DUPLICATE_KEY"):
        owner_policy.read_policy(path)
