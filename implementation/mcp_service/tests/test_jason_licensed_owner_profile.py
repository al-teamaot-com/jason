"""Jason Owner sign-in is independent of Entra/M365 administrative identity.

Source-level tests only; never write to production or modify Microsoft identity.
"""
from types import SimpleNamespace
from pathlib import Path
import json

import pytest
from jason_mcp import server, owner_policy

TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
LICENSED_OID = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
LICENSED_PRINCIPAL = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
M365_ADMIN_OID = "c848022d-e13b-4457-84b0-e2f5c00dcaf6"
M365_ADMIN_PRINCIPAL = "person-al"  # Live legacy binding; NOT a Jason Owner grant


def authenticated(monkeypatch, *, principal=LICENSED_PRINCIPAL,
                  oid=LICENSED_OID, tenant=TENANT, organization="aot",
                  assurance="entra-oauth-bearer", client_id=None,
                  profile="jason-owner-v1", token_present=True, runtime=None,
                  installed=True):
    # The canonical gate consumes verified bearer context and an existing
    # identity binding. Tests exercise that boundary, not the old JIT resolver.
    doc = json.loads((Path(__file__).resolve().parents[3] /
                      "config/jason-owner-authorization-profile.json").read_text())
    if installed:
        monkeypatch.setattr(owner_policy, "read_policy", lambda: owner_policy.validate_policy(doc))
    else:
        def absent():
            raise owner_policy.OwnerPolicyError("JASON_OWNER_POLICY_NOT_INSTALLED")
        monkeypatch.setattr(owner_policy, "read_policy", absent)
    monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE", profile)
    monkeypatch.setattr(server, "JASON_ENTRA_TENANT_ID", TENANT)
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: (principal, organization, assurance, client_id))
    monkeypatch.setattr(server, "get_access_token",
                        lambda: (SimpleNamespace(claims={"tid": tenant, "oid": oid})
                                 if token_present and assurance == "entra-oauth-bearer" else None))
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))
    binding = SimpleNamespace(status="active", client_id=client_id, jason_identity_id=principal)
    if runtime is None:
        identity = SimpleNamespace(status="active", identity_type="human", organization_id=organization,
                                   identity_id=principal)
        runtime = SimpleNamespace(identity_authority=SimpleNamespace(
            identities=SimpleNamespace(get=lambda _: identity)))
    runtime.microsoft_identity_bindings = SimpleNamespace(find=lambda **_: binding)
    monkeypatch.setattr(server, "_runtime", lambda: runtime)


def test_exact_licensed_owner_can_administer_jason_through_new_profile(monkeypatch):
    authenticated(monkeypatch)
    assert server._authority_admin_owner() == (LICENSED_PRINCIPAL, "aot")
    assert server._component_approval_owner() == (LICENSED_PRINCIPAL, "aot")
    assert server._release_approval_owner() == (LICENSED_PRINCIPAL, "aot")


@pytest.mark.parametrize("changes", [
    {"principal": M365_ADMIN_PRINCIPAL, "oid": M365_ADMIN_OID},
    {"principal": "person-entra-c848022de13b445784b0e2f5c00dcaf6", "oid": M365_ADMIN_OID},
    {"principal": "person-al", "oid": LICENSED_OID},
    {"principal": "person-other"},
    {"oid": M365_ADMIN_OID},
    {"tenant": "00000000-0000-4000-8000-000000000000"},
    {"organization": "not-aot"},
    {"assurance": "entra"},
    {"client_id": "1158"},
    {"token_present": False},
])
def test_wrong_user_m365_admin_or_client_scoped_cannot_approve_jason(monkeypatch, changes):
    authenticated(monkeypatch, **changes)
    bad_claims = any(k in changes for k in ("oid", "tenant", "assurance", "token_present"))
    # A matching signed owner claim with a bad persisted binding is a
    # binding fault, not an account or authentication fault.
    if changes.get("oid") == LICENSED_OID and "principal" in changes:
        bad_claims = False
    expected = "JASON_LICENSED_OWNER_REQUIRED" if bad_claims else "JASON_OWNER_BINDING_NOT_VERIFIED"
    for gate in (server._authority_admin_owner, server._component_approval_owner,
                 server._release_approval_owner):
        with pytest.raises(PermissionError, match=expected):
            gate()


def test_unknown_profile_denied(monkeypatch):
    authenticated(monkeypatch, profile="unknown")
    with pytest.raises(PermissionError, match="JASON_OWNER_POLICY_CONFLICT"):
        server._authority_admin_owner()


@pytest.mark.usefixtures("legacy_owner_installation")
def test_legacy_profile_not_silently_switched_to_licensed_owner(monkeypatch):
    authenticated(monkeypatch, profile="", installed=False)
    with pytest.raises(PermissionError, match="AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"):
        server._authority_admin_owner()


def test_new_profile_never_changes_microsoft_admin_identity(monkeypatch):
    authenticated(monkeypatch)
    assert server._licensed_jason_owner() == (LICENSED_PRINCIPAL, "aot")
    authenticated(monkeypatch, principal=M365_ADMIN_PRINCIPAL, oid=M365_ADMIN_OID)
    with pytest.raises(PermissionError, match="JASON_LICENSED_OWNER_REQUIRED"):
        server._licensed_jason_owner()


def test_licensed_owner_can_request_signed_teams_grant_but_microsoft_admin_cannot(monkeypatch):
    from kernel.identity_authority import (
        IdentityRecord, InMemoryIdentityRepository,
        InMemoryAuthorityGrantRepository,
    )
    identities = InMemoryIdentityRepository()
    identities.put(IdentityRecord(LICENSED_PRINCIPAL, "human", "aot"))
    identities.put(IdentityRecord("test-recipient", "service", "aot"))
    grants = InMemoryAuthorityGrantRepository()
    events = []
    runtime = SimpleNamespace(
        identity_authority=SimpleNamespace(
            identities=identities, grants=grants,
            audit=SimpleNamespace(append_authority_audit=lambda **kw: events.append(kw)),
        ),
        capabilities=SimpleNamespace(list_all=lambda: (
            SimpleNamespace(
                capability_name="service.ticket.note.create",
                lifecycle_status=SimpleNamespace(value="active"),
            ),
        )),
    )
    requested = []
    runtime.authority_grant_workflow = SimpleNamespace(create=lambda **kwargs: (
        requested.append(kwargs) or {"status": "awaiting_approval", "approval_id": "planapproval-test"}))
    authenticated(monkeypatch, runtime=runtime)
    action = dict(
        subject_id="test-recipient", capability="service.ticket.note.create",
        permission="execute", approval_required=True, client_id="1158",
    )
    result = server.grant_exact_authority(**action)
    assert result["status"] == "awaiting_approval"
    assert requested == [{**action, "duration_seconds": None, "additional_grants": None}]
    assert not events and not grants.list_for_subject("test-recipient")
    # Entra administrative sign-in is not a Jason Owner authorization source.
    authenticated(monkeypatch, principal=M365_ADMIN_PRINCIPAL, oid=M365_ADMIN_OID, runtime=runtime)
    denied = server.grant_exact_authority(**{**action, "client_id": "1160"})
    assert denied["status"] == "rejected"
    assert denied["error_code"] == "JASON_LICENSED_OWNER_REQUIRED"
    assert not grants.list_for_subject("test-recipient")
    assert not events and len(requested) == 1
