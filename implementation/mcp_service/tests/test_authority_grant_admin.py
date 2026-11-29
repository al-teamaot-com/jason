from types import SimpleNamespace

import pytest

from jason_mcp import server
from kernel.identity_authority import (
    AuthorityGrant,
    IdentityRecord,
    InMemoryAuthorityGrantRepository,
    InMemoryIdentityRepository,
    PermissionMode,
)


class Audit:
    def __init__(self): self.events=[]
    def append_authority_audit(self, **kwargs): self.events.append(kwargs)


class CapabilityRegistry:
    def __init__(self):
        self.items=[
            SimpleNamespace(capability_name="service.ticket.attachment.create", lifecycle_status=SimpleNamespace(value="active")),
            SimpleNamespace(capability_name="service.ticket.update", lifecycle_status=SimpleNamespace(value="active")),
            SimpleNamespace(capability_name="service.ticket.client.notification.create", lifecycle_status=SimpleNamespace(value="active")),
        ]
    def list_all(self): return tuple(self.items)


def app():
    identities=InMemoryIdentityRepository()
    identities.put(IdentityRecord(identity_id="person-al",identity_type="human",organization_id="aot"))
    identities.put(IdentityRecord(identity_id="person-tech",identity_type="human",organization_id="aot"))
    identities.put(IdentityRecord(identity_id="person-other",identity_type="human",organization_id="other"))
    authority=SimpleNamespace(
        identities=identities,
        grants=InMemoryAuthorityGrantRepository(),
        audit=Audit(),
    )
    return SimpleNamespace(identity_authority=authority, capabilities=CapabilityRegistry())


@pytest.fixture
def owner(monkeypatch):
    runtime=app()
    monkeypatch.setattr(server,"_runtime",lambda:runtime)
    monkeypatch.setattr(server,"_authenticated_write_identity",lambda:("person-al","aot","entra",None))
    monkeypatch.setattr(server,"approval_owner_identities",lambda:frozenset({"person-al"}))
    return runtime


def test_owner_cannot_directly_grant_without_signed_teams_enrollment(owner):
    result = server.grant_exact_authority(subject_id="person-al", capability="service.ticket.attachment.create",
        permission="execute", approval_required=True)
    assert result == {"status": "rejected", "error_code": "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"}
    assert not owner.identity_authority.grants.list_for_subject("person-al")
    assert not owner.identity_authority.audit.events


def test_repeating_unenrolled_request_never_creates_grants_or_audits(owner):
    for _ in range(2):
        result = server.grant_exact_authority(subject_id="person-al", capability="service.ticket.attachment.create",
            permission="execute", approval_required=True)
        assert result["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert not owner.identity_authority.grants.list_for_subject("person-al")
    assert not owner.identity_authority.audit.events


@pytest.mark.parametrize("capability",["service.*","service.ticket.?","[service.ticket.update]"])
def test_wildcard_capabilities_are_rejected(owner, capability):
    # Shared helper remains in use by the other legacy paths under migration.
    with pytest.raises(ValueError, match="AUTHORITY_GRANT_EXACT_CAPABILITY_REQUIRED"):
        server._exact_authority_capability(owner, capability)


def test_non_active_or_unknown_capability_is_rejected(owner):
    with pytest.raises(ValueError, match="AUTHORITY_GRANT_ACTIVE_CAPABILITY_REQUIRED"):
        server._exact_authority_capability(owner, "service.ticket.missing")


def test_execute_without_approval_is_rejected(owner):
    with pytest.raises(PermissionError, match="AUTHORITY_GRANT_EXECUTE_REQUIRES_APPROVAL"):
        server._authority_permission("execute", False)


def test_administer_grant_is_rejected(owner):
    with pytest.raises(PermissionError, match="AUTHORITY_GRANT_ADMINISTER_NOT_ALLOWED"):
        server._authority_permission("administer", True)


def test_cross_org_subject_is_rejected(owner):
    with pytest.raises(PermissionError, match="AUTHORITY_GRANT_SUBJECT_ORGANIZATION_MISMATCH"):
        server._authority_grant_subject(owner, "person-other", "aot")


def test_non_owner_is_rejected(monkeypatch):
    runtime=app()
    monkeypatch.setattr(server,"_runtime",lambda:runtime)
    monkeypatch.setattr(server,"_authenticated_write_identity",lambda:("person-tech","aot","entra",None))
    monkeypatch.setattr(server,"approval_owner_identities",lambda:frozenset({"person-al"}))
    result=server.grant_exact_authority(
        subject_id="person-tech",capability="service.ticket.attachment.create",
        permission="execute",approval_required=True,
    )
    assert result["error_code"] == "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"


def test_revoke_without_signed_enrollment_preserves_existing_grant(owner):
    grant = AuthorityGrant("existing", "person-al", "service.ticket.attachment.create", "aot", None,
        PermissionMode.EXECUTE, approval_required=True)
    owner.identity_authority.grants.put(grant)
    result = server.revoke_exact_authority_grant(grant.grant_id)
    assert result["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert owner.identity_authority.grants.get(grant.grant_id) == grant
    assert not owner.identity_authority.audit.events


def test_list_exact_grants_defaults_to_owner_subject(owner):
    # Read-only listing needs an existing fixture, not a human-decision bypass.
    owner.identity_authority.grants.put(AuthorityGrant("existing", "person-al", "service.ticket.attachment.create",
        "aot", None, PermissionMode.EXECUTE, approval_required=True))
    result = server.list_exact_authority_grants()
    assert result["status"] == "succeeded" and result["subject_id"] == "person-al"
    assert len(result["grants"]) == 1
    assert result["grants"][0]["capability"] == "service.ticket.attachment.create"


# Privileged role is a separate, explicitly sourced V4 policy, not a
# migration of the admin login to the ordinary technician/Owner binding.
ADMIN_TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
ADMIN_OID = "c848022d-e13b-4457-84b0-e2f5c00dcaf6"
NORMAL_OID = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
ADMIN_PRINCIPAL = "person-entra-c848022de13b445784b0e2f5c00dcaf6"
NORMAL_PRINCIPAL = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"


def v4_admin_fixture(monkeypatch, tmp_path, *, tenant=ADMIN_TENANT,
                     oid=ADMIN_OID, principal=ADMIN_PRINCIPAL,
                     client_id=None, enable=True, schema_version="4.0"):
    import json
    from pathlib import Path
    p=tmp_path / "root-owned-equivalent-v4.json"
    assert schema_version in {"4.0", "4.1"}
    # V4 is retired from the immutable deployed source, but remains
    # supported for verified rollback and negative security regressions.
    # Construct the historical contract only in the isolated test fixture.
    policy = {
        "schema_version": schema_version,
        "organization_id": "aot",
        "policy_mode": "admin_approver_separated",
        "owner_identity_ids": ["person-al"],
        "allowed_risk_profiles": ["normal", "production_control_core"],
        "ttl_seconds": 900,
        "capability": "release.production.approve",
        "high_impact_review": {
            "owner_exact_sha_required": True,
            "signed_teams_identity_required": True,
            "independent_ccc_required": True,
            "protected_release_gates_unchanged": True,
        },
        "admin_approver_binding": {
            "microsoft_tenant_id": ADMIN_TENANT,
            "microsoft_object_id": ADMIN_OID,
        },
        "regular_requester_binding": {
            "microsoft_tenant_id": ADMIN_TENANT,
            "microsoft_object_id": NORMAL_OID,
        },
    }
    p.write_text(json.dumps(policy))
    p.chmod(0o600)
    runtime=app()
    runtime.identity_authority.identities.put(IdentityRecord(
        identity_id=ADMIN_PRINCIPAL, identity_type="human", organization_id="aot",
    ))
    runtime.identity_authority.identities.put(IdentityRecord(
        identity_id=NORMAL_PRINCIPAL, identity_type="human", organization_id="aot",
    ))
    monkeypatch.setattr(server,"_runtime",lambda:runtime)
    monkeypatch.setattr(
        server,"_authenticated_write_identity",
        lambda:(principal,"aot","entra-oauth-bearer",client_id),
    )
    monkeypatch.setattr(
        server,"get_access_token",
        lambda:SimpleNamespace(claims={"tid":tenant,"oid":oid}),
    )
    monkeypatch.setattr(server,"approval_owner_identities",lambda:frozenset({"person-al"}))
    monkeypatch.setenv("JASON_RELEASE_MOBILE_APPROVAL_POLICY",str(p))
    if enable:
        monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE","admin-separated-v1")
    else:
        monkeypatch.delenv("JASON_AOT_ADMIN_APPROVER_PROFILE",raising=False)
    return runtime,p


def test_v4_authenticated_admin_cannot_bypass_missing_signed_teams_enrollment(monkeypatch, tmp_path):
    runtime, _ = v4_admin_fixture(monkeypatch, tmp_path)
    action = server.grant_exact_authority(subject_id=NORMAL_PRINCIPAL,
        capability="service.ticket.client.notification.create", permission="execute", approval_required=True, client_id="1158")
    assert action["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)
    assert not runtime.identity_authority.audit.events


@pytest.mark.parametrize("tenant,oid,principal,client",[
    (ADMIN_TENANT,NORMAL_OID,NORMAL_PRINCIPAL,None),
    (ADMIN_TENANT,NORMAL_OID,ADMIN_PRINCIPAL,None),
    (ADMIN_TENANT,ADMIN_OID,NORMAL_PRINCIPAL,None),
    ("00000000-0000-4000-8000-000000000000",ADMIN_OID,ADMIN_PRINCIPAL,None),
    (ADMIN_TENANT,ADMIN_OID,ADMIN_PRINCIPAL,"1158"),
    (ADMIN_TENANT,"00000000-0000-4000-8000-000000000000",ADMIN_PRINCIPAL,None),
])
def test_v4_regular_wrong_tenant_wrong_id_and_client_scope_never_administer(
        monkeypatch,tmp_path,tenant,oid,principal,client):
    runtime,_=v4_admin_fixture(
        monkeypatch,tmp_path,tenant=tenant,oid=oid,principal=principal,
        client_id=client,
    )
    result=server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,capability="service.ticket.update",
        permission="execute",approval_required=True,client_id="1158",
    )
    assert result=={"status":"rejected","error_code":"AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
    assert server.list_exact_authority_grants(
        subject_id=NORMAL_PRINCIPAL
    )=={"status":"rejected","error_code":"AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)


def test_v4_mode_not_active_on_legacy_source_or_off_profile(monkeypatch,tmp_path):
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        reviewed_policy_file,
    )
    runtime,p=v4_admin_fixture(monkeypatch,tmp_path)
    policy=reviewed_policy_file(tmp_path)
    monkeypatch.setenv("JASON_RELEASE_MOBILE_APPROVAL_POLICY",str(policy))
    result=server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,capability="service.ticket.update",
        permission="execute",approval_required=True,
    )
    assert result=={"status":"rejected","error_code":"AUTHORITY_GRANT_ADMIN_ROLE_POLICY_REQUIRED"}
    monkeypatch.setenv("JASON_RELEASE_MOBILE_APPROVAL_POLICY",str(p))
    monkeypatch.delenv("JASON_AOT_ADMIN_APPROVER_PROFILE",raising=False)
    assert server.list_exact_authority_grants(
        subject_id=NORMAL_PRINCIPAL
    )=={"status":"rejected","error_code":"AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)


@pytest.mark.parametrize("permission,approve,client,capability",[
    ("execute",False,"1158","service.ticket.update"),
    ("administer",True,"1158","service.ticket.update"),
    ("execute",True,"*","service.ticket.update"),
    ("execute",True,"1158","service.*"),
])
def test_v4_privileged_admin_cannot_issue_unsafe_exact_grant(
        monkeypatch,tmp_path,permission,approve,client,capability):
    runtime,_=v4_admin_fixture(monkeypatch,tmp_path)
    result=server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,capability=capability,
        permission=permission,approval_required=approve,client_id=client,
    )
    assert result["status"]=="rejected"
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)



def test_v41_release_recipient_never_inherits_privileged_grant_authority(monkeypatch, tmp_path):
    runtime, _ = v4_admin_fixture(monkeypatch, tmp_path, schema_version="4.1")
    result = server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,
        capability="service.ticket.client.notification.create",
        permission="execute", approval_required=True, client_id="1158",
    )
    assert result["error_code"] == "AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)
    # The same approved Teams recipient (normal Entra account) must NOT administer.
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: (NORMAL_PRINCIPAL, "aot", "entra-oauth-bearer", None),
    )
    monkeypatch.setattr(
        server, "get_access_token",
        lambda: SimpleNamespace(claims={"tid": ADMIN_TENANT, "oid": NORMAL_OID}),
    )
    result = server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,
        capability="service.ticket.update",
        permission="execute", approval_required=True, client_id="1158",
    )
    assert result == {"status": "rejected", "error_code": "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
    grants = runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)
    assert len(grants) == 0


@pytest.mark.parametrize("tenant,oid,principal,client", [
    (ADMIN_TENANT, NORMAL_OID, NORMAL_PRINCIPAL, None),
    ("00000000-0000-4000-8000-000000000000", ADMIN_OID, ADMIN_PRINCIPAL, None),
    (ADMIN_TENANT, ADMIN_OID, NORMAL_PRINCIPAL, None),
    (ADMIN_TENANT, ADMIN_OID, ADMIN_PRINCIPAL, "1158"),
])
def test_v41_privileged_grant_wrong_claims_fail_closed(
    monkeypatch, tmp_path, tenant, oid, principal, client,
):
    runtime, _ = v4_admin_fixture(
        monkeypatch, tmp_path, schema_version="4.1",
        tenant=tenant, oid=oid, principal=principal, client_id=client,
    )
    result = server.grant_exact_authority(
        subject_id=NORMAL_PRINCIPAL,
        capability="service.ticket.update",
        permission="execute", approval_required=True, client_id="1158",
    )
    assert result == {"status": "rejected", "error_code": "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
    assert not runtime.identity_authority.grants.list_for_subject(NORMAL_PRINCIPAL)
