"""Source-only tests for AOT_Jason_Owners; never contact Entra or Autotask."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kernel.owner_authorization_policy import validate_policy
from kernel.identity_authority import (
    AuthorityGrant, AuthorityRequest, AuthorityOutcome, PermissionMode,
    IdentityAuthorityService, IdentityRecord,
    InMemoryIdentityRepository, InMemoryAuthorityGrantRepository,
    InMemoryApprovalRepository,
)
from jason_runtime import autotask_procurement
from jason_runtime import autotask_owner_group_policy as group_policy_module

ROOT = Path(__file__).resolve().parents[3]
GROUP = "214d9ad6-848c-46e4-8e9e-4e2e0a625f02"
MEMBER = "person-entra-994f50a3e4134131a8fbfe89a6a76801"
CAPABILITY = "service.entity.mutate"


def policy_data():
    return json.loads((ROOT / "config/autotask-owner-group-authority.json").read_text())


def installed_policy():
    return group_policy_module.validate_group_policy(policy_data())


def canonical_owner():
    return validate_policy(json.loads(
        (ROOT / "config/jason-owner-authorization-profile.json").read_text()
    ))


@pytest.fixture(autouse=True)
def source_only_owner_group_policy(monkeypatch):
    # Production remains anchored to the immutable v1.0 Owner policy.
    monkeypatch.setattr(autotask_procurement, "read_owner_policy", canonical_owner)
    monkeypatch.setattr(group_policy_module, "read_group_policy", installed_policy)


def test_exact_group_id_and_canonical_owner():
    p = installed_policy()
    assert p.owner_group_oid == GROUP
    assert p.owner_group_name == "AOT_Jason_Owners"
    owner = canonical_owner()
    assert owner.owner_principal == "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
    assert owner.microsoft_admin_oid != p.owner_group_oid
    assert owner.matches_claims({"tid": p.tenant, "oid": owner.owner_oid})
    assert not owner.matches_claims({"tid": p.tenant, "oid": GROUP})
    assert group_policy_module.require_group_policy(owner) == p


def test_old_root_policy_remains_individual_only():
    doc = json.loads(
        (ROOT / "config/jason-owner-authorization-profile.json").read_text()
    )
    assert doc["schema_version"] == "1.0"
    assert "owner_group_object_id" not in doc
    assert "owner_group_name" not in doc
    owner = validate_policy(doc)
    assert owner.matches_claims({"tid": owner.tenant, "oid": owner.owner_oid})


@pytest.mark.parametrize("field,value", [
    ("owner_group_object_id", "not-a-uuid"),
    ("owner_group_object_id", "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"),
    ("owner_group_object_id", "c848022d-e13b-4457-84b0-e2f5c00dcaf6"),
    ("owner_group_name", "../Owners"),
    ("owner_group_name", "AOT_Owners*"),
    ("approval_required", False),
])
def test_tampered_policy_denied(monkeypatch, field, value):
    doc = policy_data()
    doc[field] = value
    try:
        group = group_policy_module.validate_group_policy(doc)
    except PermissionError:
        return
    monkeypatch.setattr(group_policy_module, "read_group_policy", lambda: group)
    with pytest.raises(PermissionError, match="OWNER_MISMATCH"):
        group_policy_module.require_group_policy(canonical_owner())


def test_activation_disabled_creates_no_grants(monkeypatch):
    store = InMemoryAuthorityGrantRepository()
    monkeypatch.setattr(autotask_procurement, "read_owner_policy",
                        lambda: pytest.fail("must not read policy while off"))
    authority = SimpleNamespace(grants=store)
    assert autotask_procurement.ensure_owner_group_autotask_authority(
        authority, enabled=False,
    ) is False
    assert store.records == {}


def test_approved_group_grants_require_individual_approval(monkeypatch):
    store = InMemoryAuthorityGrantRepository()
    monkeypatch.setattr(autotask_procurement, "read_owner_policy", canonical_owner)
    authority = SimpleNamespace(grants=store)
    assert autotask_procurement.ensure_owner_group_autotask_authority(
        authority, enabled=True,
    ) is True
    assert autotask_procurement.ensure_owner_group_autotask_authority(
        authority, enabled=True,
    ) is False
    assert len(store.records) == 2
    assert {item.subject_id for item in store.records.values()} == {
        "group:entra:" + GROUP,
        canonical_owner().owner_principal,
    }
    assert all(item.capability == CAPABILITY and item.client_id is None and
               item.permission == PermissionMode.EXECUTE and item.approval_required
               for item in store.records.values())


def test_grant_drift_denied_without_partial_registration(monkeypatch):
    store = InMemoryAuthorityGrantRepository()
    monkeypatch.setattr(autotask_procurement, "read_owner_policy", canonical_owner)
    store.put(AuthorityGrant(
        grant_id="grant-autotask-generic-owner-v1-group",
        subject_id="group:entra:" + GROUP,
        capability=CAPABILITY, organization_id="aot", client_id=None,
        permission=PermissionMode.EXECUTE, approval_required=False,
    ))
    with pytest.raises(PermissionError, match="GRANT_DRIFT"):
        autotask_procurement.ensure_owner_group_autotask_authority(
            SimpleNamespace(grants=store), enabled=True,
        )
    assert len(store.records) == 1


class FakeGroups:
    def __init__(self, *, member=True, enabled=True, group_name="AOT_Jason_Owners"):
        self.member = member
        self.enabled = enabled
        self.group_name = group_name
        self.calls = 0

    def read_group(self, *, tenant_id, group_id):
        self.calls += 1
        assert tenant_id == installed_policy().tenant
        assert group_id == GROUP
        return {
            "id": GROUP, "displayName": self.group_name,
            "securityEnabled": True, "mailEnabled": False,
            "isAssignableToRole": False, "onPremisesSyncEnabled": False,
            "groupTypes": [],
        }

    def read_user(self, *, tenant_id, user_id):
        assert tenant_id == installed_policy().tenant
        assert user_id == "994f50a3-e413-4131-a8fb-fe89a6a76801"
        return {"id": user_id, "accountEnabled": self.enabled}

    def is_member(self, *, tenant_id, group_id, user_id):
        self.calls += 1
        assert group_id == GROUP
        return self.member


class FakeBindings:
    def find(self, *, microsoft_tenant_id, microsoft_object_id):
        assert microsoft_tenant_id == installed_policy().tenant
        assert microsoft_object_id == "994f50a3-e413-4131-a8fb-fe89a6a76801"
        return SimpleNamespace(
            status="active", client_id=None, jason_identity_id=MEMBER,
        )


def authority_case(*, identity_type="human", approval_required=True, groups=None,
                   with_resolver=True):
    identities = InMemoryIdentityRepository()
    identities.put(IdentityRecord(MEMBER, identity_type, "aot"))
    store = InMemoryAuthorityGrantRepository()
    store.put(AuthorityGrant(
        grant_id="test-group-grant", subject_id="group:entra:" + GROUP,
        capability=CAPABILITY, organization_id="aot", client_id=None,
        permission=PermissionMode.EXECUTE, approval_required=approval_required,
    ))
    reader = groups or FakeGroups()
    resolver = autotask_procurement.AutotaskOwnerGroupSubjectResolver(
        reader=reader, bindings=FakeBindings(),
    ) if with_resolver else None
    return IdentityAuthorityService(
        identities=identities, grants=store,
        approvals=InMemoryApprovalRepository(),
        group_subject_resolver=resolver,
    )


def request(*, assurance="entra-oauth-bearer", client_id=None):
    return AuthorityRequest(
        request_id="test-request", correlation_id="test-correlation",
        principal_id=MEMBER, organization_id="aot", client_id=client_id,
        capability=CAPABILITY, requested_mode=PermissionMode.EXECUTE,
        authentication_assurance=assurance,
    )


def test_group_without_live_resolver_does_not_inherit_access():
    assert authority_case(with_resolver=False).evaluate(
        request()).outcome == AuthorityOutcome.DENIED


def test_live_member_gets_approval_required_not_standing_access():
    groups = FakeGroups()
    a = authority_case(groups=groups)
    result = a.evaluate(request())
    assert result.outcome == AuthorityOutcome.APPROVAL_REQUIRED
    assert result.matched_grants == ("test-group-grant",)
    assert groups.calls == 2


@pytest.mark.parametrize("kwargs", [
    {"assurance": "client-credentials"},
    {"client_id": "customer-7"},
])
def test_invalid_requester_context_denied(kwargs):
    assert authority_case().evaluate(request(**kwargs)).outcome == AuthorityOutcome.DENIED


@pytest.mark.parametrize("group_properties", [
    {"member": False},
    {"enabled": False},
    {"group_name": "DifferentOwners"},
])
def test_missing_or_revoked_membership_is_denied(group_properties):
    a = authority_case(groups=FakeGroups(**group_properties))
    assert a.evaluate(request()).outcome == AuthorityOutcome.DENIED


def test_nonhuman_and_unapproved_group_grant_cannot_use_group_authority():
    assert authority_case(identity_type="service").evaluate(
        request()).outcome == AuthorityOutcome.DENIED
    assert authority_case(approval_required=False).evaluate(
        request()).outcome == AuthorityOutcome.DENIED


def test_group_membership_is_evaluated_again_for_later_authority_request():
    reader = FakeGroups()
    a = authority_case(groups=reader)
    assert a.evaluate(request()).outcome == AuthorityOutcome.APPROVAL_REQUIRED
    reader.member = False
    denied = a.evaluate(request())
    assert denied.outcome == AuthorityOutcome.DENIED
    assert "GROUP_MEMBERSHIP_UNVERIFIED" in denied.reason_codes


def test_signed_approval_resume_rechecks_live_group_and_fails_on_revocation():
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from connectors.src.jason_connectors.approval_requests import AcceptedApproval
    from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
    from orchestrator.approvals import ApprovalResumeBridge, REQUESTER_ORIGIN_PREFIX
    from orchestrator.contracts import OrchestrationRequest, OrchestrationMode

    groups = FakeGroups()
    a = authority_case(groups=groups)
    now = datetime.now(timezone.utc)
    request = OrchestrationRequest(
        execution_id="req-owner-group", correlation_id="corr-owner-group",
        principal_id=MEMBER, organization_id="aot", client_id=None,
        capability_name=CAPABILITY, capability_version=None,
        requested_mode="deterministic", orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=False, approval_present=False,
        permission_mode="execute", requester_kind="human",
        risk="high",
        policy_ids=(REQUESTER_ORIGIN_PREFIX + "entra-oauth-bearer",),
        data_handling=DataHandlingPolicy(
            classification="internal", hosted_processing_allowed=False,
            retention_allowed=False,
        ),
        budget=ExecutionBudget(maximum_estimated_cost=Decimal("0"), maximum_attempts=1),
    )
    accepted = AcceptedApproval(
        approval_id="approval-group-1",
        request_id="req-owner-group", capability=CAPABILITY,
        organization_id="aot", client_id=None,
        requested_by=MEMBER, status="approved", decided_by="different-approver",
        decided_at=now, expires_at=now + timedelta(minutes=10),
        channel="microsoft_teams", channel_response_id="teams-group-1",
        evidence_references=(), authentication_evidence_hash="signed-test-evidence",
    )
    bridge = ApprovalResumeBridge(a.approvals, a)
    resumed = bridge.resume(
        original_request=request, accepted=accepted,
        authentication_assurance="botframework-authenticated",
    )
    assert resumed.authority_allowed and resumed.approval_present
    assert groups.calls >= 2
    groups.member = False
    with pytest.raises(PermissionError, match="JKD-001"):
        bridge.resume(
            original_request=replace(request, execution_id="req-owner-group-2"),
            accepted=replace(accepted, approval_id="approval-group-2",
                             request_id="req-owner-group-2"),
            authentication_assurance="botframework-authenticated",
        )


@pytest.mark.parametrize("operation", ["endpoint.security.scan.start", "fixture.second.action"])
def test_client_group_needs_live_identity_exact_grant_and_isolated_capability(monkeypatch, operation):
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone
    from kernel.capabilities import CapabilityLifecycle
    from kernel.identity_authority import ApprovalRecord

    a = authority_case(with_resolver=False)
    group = group_policy_module.TechnicianGroup(installed_policy().tenant, "aot", GROUP, "Technicians")
    monkeypatch.setattr(group_policy_module, "read_technician_group", lambda owner: group)
    reader = FakeGroups(group_name="Technicians")
    cap = SimpleNamespace(capability_name=operation, lifecycle_status=CapabilityLifecycle.ACTIVE,
        client_isolation_required=True, tenant_isolation_required=True, approval=SimpleNamespace(required=True),
        metadata={"write_capability": "true", "mcp_action_enabled": "true", "client_context_selector": "jason_client_id"})
    a.client_group_subject_resolver = autotask_procurement.ClientTechnicianGroupResolver(
        reader=reader, bindings=FakeBindings(), grants=a.grants,
        capabilities=SimpleNamespace(get_current=lambda **kwargs: cap))
    req = replace(request(client_id="client-one"), capability=operation)
    grant = AuthorityGrant("exact-client", "group:entra:" + GROUP, operation, "aot", "client-one",
                           PermissionMode.EXECUTE, approval_required=True)
    assert a.evaluate(req).outcome == AuthorityOutcome.DENIED
    for changes in ({"client_id": None}, {"client_id": "client-two"}, {"capability": "other"},
                    {"approval_required": False}, {"status": "revoked"},
                    {"effective_until": datetime.now(timezone.utc) - timedelta(seconds=1)}):
        a.grants.put(replace(grant, **changes))
        assert a.evaluate(req).outcome == AuthorityOutcome.DENIED
    a.grants.put(grant)
    assert a.evaluate(replace(req, client_id="client-two")).outcome == AuthorityOutcome.DENIED
    assert a.evaluate(replace(req, authentication_assurance="service")).outcome == AuthorityOutcome.DENIED
    cap.client_isolation_required = False
    assert a.evaluate(req).outcome == AuthorityOutcome.DENIED
    cap.client_isolation_required = True
    assert a.evaluate(req).outcome == AuthorityOutcome.APPROVAL_REQUIRED
    now = datetime.now(timezone.utc)
    a.approvals.put(ApprovalRecord("approved", req.request_id, operation, "aot", "client-one", MEMBER,
                                   "approved", "reviewer", now, now + timedelta(minutes=1)))
    approved = replace(req, approval_id="approved")
    assert a.evaluate(approved).outcome == AuthorityOutcome.ALLOWED
    reader.member = False
    assert a.evaluate(approved).outcome == AuthorityOutcome.DENIED
    reader.member = True
    reader.enabled = False
    assert a.evaluate(approved).outcome == AuthorityOutcome.DENIED


def test_technician_group_absent_or_wrong_tenant_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(group_policy_module, "POLICY_PATH", tmp_path / "profile.json")
    def missing(path):
        try:
            raise FileNotFoundError(2, "not installed", str(path))
        except FileNotFoundError as exc:
            raise PermissionError from exc
    monkeypatch.setattr(group_policy_module, "_read_trusted_policy", missing)
    assert group_policy_module.read_technician_group(canonical_owner()) is None
    monkeypatch.setattr(group_policy_module, "_read_trusted_policy", lambda path: {
        "schema_version": "1.0", "organization_id": "aot", "microsoft_tenant_id": "other",
        "group_id": GROUP, "group_name": "Technicians"})
    with pytest.raises(PermissionError):
        group_policy_module.read_technician_group(canonical_owner())
