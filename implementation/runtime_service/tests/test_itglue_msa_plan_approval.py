"""Canonical Teams-signed, exact-plan MSA mapping approval readback.

Synthetic Teams ingress is exercised through existing ApprovalRequestService;
this does not impersonate or enqueue an actual Owner approval.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from connectors.src.jason_connectors.approval_requests import (
    ApprovalRequest, ApprovalRequestService, ApprovalResponse,
    ApprovalDecision, InMemoryApprovalRequestRepository,
)
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from orchestrator.approval_plan_scope import ApprovedPlanScope
from orchestrator.approval_plan_grants import PlanGrantLedger, VerifiedPlanDecision
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.teams_plan_grant_bridge import ServerOwnedPlanProposal
from orchestrator.teams_plan_request_repository import (
    PlanRequestRepository, plan_fingerprint,
)
from jason_runtime.itglue_msa_plan_approval import CanonicalMsaTeamsPlanApproval
from jason_runtime.itglue_msa_mapping import GovernedMsaMapping
from kernel.client_boundaries.repositories import InMemoryClientBoundaryRepository
from test_itglue_msa_mapping import FakeCatalog, POLICY, Audit

NOW = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
OWNER = "person-entra-exact-owner-test"
CAP = "documentation.organization.mapping.create"
HASH = "a" * 64
APPROVAL_ID = "planapproval-msa-client-101"
EXECUTION_ID = "execution-mapping-101"


class TrustAuthority:
    def can_approve(self, *, approver_identity_id, organization_id,
                    client_id, capability, requested_mode):
        return (approver_identity_id == OWNER and organization_id == "aot"
                and client_id == "101" and capability == CAP
                and requested_mode == "execute")


class SyntheticSignedReceipts:
    def __init__(self, canonical):
        self.canonical = canonical
        self.transform = lambda value: value

    def accepted_decision(self, approval_id):
        value = self.canonical.accepted_decision(approval_id)
        return self.transform(value) if value is not None else None


def fixture(tmp_path, *, company_id=101, org_id=202, scope_hash=HASH, risk="high"):
    approval_store = InMemoryApprovalRequestRepository()
    approval_service = ApprovalRequestService(approval_store, TrustAuthority())
    request = OrchestrationRequest(
        execution_id=EXECUTION_ID, correlation_id="synthetic-correlation",
        principal_id=OWNER, organization_id="aot", capability_name=CAP,
        capability_version=None, requested_mode="execute",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=False, approval_present=False,
        risk=risk, data_handling=DataHandlingPolicy(
            "internal", False, retention_allowed=True),
        budget=ExecutionBudget(Decimal("0")),
        arguments={"company_id": company_id, "itglue_org_id": org_id,
                   "scope_sha256": scope_hash},
        client_id=str(company_id), requester_kind="human",
        permission_mode="administer",
    )
    policy = "policy-exact-synthetic-v1"
    scope = ApprovedPlanScope(
        plan_id="plan-msa-client-101",
        organization_id="aot", policy_digest=policy,
        allowed_capabilities=frozenset({CAP}),
        allowed_clients=frozenset({str(company_id)}),
        max_risk=2, production_allowed=True,
        expires_at=NOW + timedelta(hours=2),
    )
    fingerprint = plan_fingerprint((request,), scope)
    proposal = ServerOwnedPlanProposal(
        approval_id=APPROVAL_ID, organization_id="aot",
        client_id=str(company_id), requester_id=OWNER,
        capability=CAP, plan_fingerprint=fingerprint, scope=scope,
    )
    requests = PlanRequestRepository(
        tmp_path / "plan-requests.sqlite3", current_policy_digest=policy)
    requests.store(proposal, (request,), now=NOW)
    approval_service.create(ApprovalRequest(
        approval_id=APPROVAL_ID, request_id=EXECUTION_ID,
        correlation_id=request.correlation_id,
        organization_id="aot", client_id=str(company_id),
        requested_by=OWNER, capability=CAP, requested_mode="execute",
        requested_at=NOW - timedelta(minutes=1),
        expires_at=scope.expires_at, authorized_approver_ids=(OWNER,),
        metadata={"scope_sha256": scope_hash},
    ), now=NOW - timedelta(minutes=1))
    signed = ApprovalResponse(
        approval_id=APPROVAL_ID, organization_id="aot",
        approver_identity_id=OWNER, decision=ApprovalDecision.APPROVE,
        decided_at=NOW, channel="microsoft_teams",
        channel_response_id="synthetic-teams-message-and-receipt",
        authentication_evidence_hash="b"*64,
    )
    approval_service.accept_response(signed, now=NOW)
    grants = PlanGrantLedger(tmp_path/"plan-grants.sqlite3")
    grants.record(scope, VerifiedPlanDecision(
        approval_id=APPROVAL_ID, approver_identity_id=OWNER,
        authenticated=True, authorized=True, approved=True,
        plan_fingerprint=fingerprint, decided_at=NOW,
    ))
    receipts = SyntheticSignedReceipts(approval_store)
    verifier = CanonicalMsaTeamsPlanApproval(
        approvals=receipts, requests=requests, grants=grants,
        owner_identity_id=OWNER, owner_grafana_login="admin",
        now=lambda: NOW + timedelta(minutes=1),
    )
    return verifier, receipts, requests, grants, scope


def verify(verifier, **kwargs):
    return verifier.approved(actor="admin", scope_sha256=HASH,
        approval_reference=APPROVAL_ID,
        company_id=101, itglue_org_id=202, **kwargs)


def test_existing_authenticated_teams_canonical_plan_authorizes_only_exact_match(tmp_path):
    verifier, _, requests, grants, scope = fixture(tmp_path)
    assert verify(verifier)
    assert requests.require_scope(APPROVAL_ID) == scope
    assert not verifier.approved(
        actor="other-user", scope_sha256=HASH,
        approval_reference=APPROVAL_ID, company_id=101, itglue_org_id=202)
    for different in (
        {"scope_sha256": "c"*64, "company_id": 101, "itglue_org_id": 202},
        {"scope_sha256": HASH, "company_id": 102, "itglue_org_id": 202},
        {"scope_sha256": HASH, "company_id": 101, "itglue_org_id": 203},
    ):
        assert not verifier.approved(
            actor="admin", approval_reference=APPROVAL_ID, **different)
    assert not verifier.approved(
        actor="admin", scope_sha256=HASH,
        approval_reference="approval-not-authorized",
        company_id=101, itglue_org_id=202)


def test_receipt_replay_after_revocation_rejected(tmp_path):
    verifier, _, _, grants, scope = fixture(tmp_path)
    assert verify(verifier)
    grants.revoke(scope.plan_id, at=NOW, reason="synthetic owner revoked")
    assert not verify(verifier)


def test_signed_receipt_cannot_outlive_original_approval(tmp_path):
    verifier, *_ = fixture(tmp_path)
    verifier = replace(verifier, now=lambda: NOW + timedelta(hours=3))
    assert not verify(verifier)


@pytest.mark.parametrize("field,value", [
    ("status", "denied"),
    ("channel", "chat"),
    ("channel", "teams"),
    ("authentication_evidence_hash", None),
    ("channel_response_id", ""),
    ("decided_by", "other-principal"),
    ("requested_by", "other-principal"),
    ("request_id", "different-execution"),
    ("organization_id", "other-tenant"),
    ("client_id", "other-client"),
    ("capability", "it_glue.document.update"),
])
def test_modified_or_unsigned_decision_never_authorizes(tmp_path, field, value):
    verifier, receipts, *_ = fixture(tmp_path)
    receipts.transform = lambda row: replace(row, **{field: value})
    assert not verify(verifier)


def test_modified_server_owned_plan_arguments_after_approval_denied(tmp_path):
    verifier, _, requests, *_ = fixture(tmp_path)
    assert verify(verifier)
    with sqlite3.connect(requests.path) as db:
        row = db.execute(
            "SELECT material_json FROM universal_plan_requests WHERE approval_id=?",
            (APPROVAL_ID,)).fetchone()
        record = json.loads(row[0])
        record["requests"][0]["arguments"]["itglue_org_id"] = 999
        db.execute("UPDATE universal_plan_requests SET material_json=? "
                   "WHERE approval_id=?", (json.dumps(record), APPROVAL_ID))
    assert not verify(verifier)


def test_changed_policy_digest_after_approval_denied(tmp_path):
    verifier, receipts, requests, grants, _ = fixture(tmp_path)
    changed = PlanRequestRepository(
        requests.path, current_policy_digest="changed-policy")
    assert not verify(replace(verifier, requests=changed))


def test_missing_canonical_grant_rejected(tmp_path):
    verifier, receipts, requests, _, _ = fixture(tmp_path)
    ungranted = PlanGrantLedger(tmp_path/"no-grants.sqlite3")
    assert not verify(replace(verifier, grants=ungranted))


@pytest.mark.parametrize("raw", [
    "not-a-reference", "approval/../../../etc", "approval-msa-client-101",
    "approval\nwith-newline", "", "a"*130,
])
def test_bad_reference_never_looks_up_canonical_receipts(tmp_path, raw):
    verifier, *_ = fixture(tmp_path)
    assert not verifier.approved(
        actor="admin", scope_sha256=HASH, approval_reference=raw,
        company_id=101, itglue_org_id=202)


def test_real_canonical_mapping_confirmation_uses_only_signed_exact_plan(tmp_path):
    catalog = FakeCatalog()
    catalog.company_row["creditHold"] = None
    boundaries, audit = InMemoryClientBoundaryRepository(), Audit()
    # Preview is derived independently from current provider facts, not
    # from an approval card submitted by the browser.
    verifier_fixture = fixture(tmp_path)
    initial = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries,
        audit=audit, approval=verifier_fixture[0],
        policy=POLICY, now=lambda: NOW,
    )
    candidate = initial.preview(actor="admin", company_id=101, itglue_org_id=202)
    assert candidate["scope_sha256"] != HASH
    # Approved plan was for a different scope; source-change protection wins.
    with pytest.raises(PermissionError, match="EXACT_GOVERNED_APPROVAL_REQUIRED"):
        initial.confirm(
            actor="admin", review_token=candidate["review_token"],
            scope_sha256=candidate["scope_sha256"],
            confirmation=candidate["required_confirmation"],
            approval_reference=APPROVAL_ID,
        )
    assert boundaries.find_active_for_client(
        client_id="101", provider="it_glue") is None



def test_real_canonical_plan_exact_preview_mints_one_validated_mapping(tmp_path):
    catalog = FakeCatalog()
    catalog.company_row["creditHold"] = None
    boundaries, audit = InMemoryClientBoundaryRepository(), Audit()
    class Unapproved:
        def approved(self, **_):
            return False
    control = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries,
        audit=audit, approval=Unapproved(),
        policy=POLICY, now=lambda: NOW,
    )
    candidate = control.preview(actor="admin", company_id=101, itglue_org_id=202)
    verifier, receipts, requests, grants, scope = fixture(
        tmp_path, scope_hash=candidate["scope_sha256"])
    control.approval = verifier
    result = control.confirm(
        actor="admin", review_token=candidate["review_token"],
        scope_sha256=candidate["scope_sha256"],
        confirmation=candidate["required_confirmation"],
        approval_reference=APPROVAL_ID,
    )
    assert result["status"] == "verified"
    assert boundaries.find_active_for_client(
        client_id="101", provider="it_glue").external_tenant_id == "202"
    assert boundaries.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202").id == result["boundary_id"]
    assert [name for name, *_ in audit.events] == [
        "client_boundary.mapping.requested", "client_boundary.mapping.verified"]
    # No replay, even while the signed one-time plan remains valid.
    with pytest.raises(ValueError, match="MAPPING_ALREADY_EXISTS"):
        control.preview(actor="admin", company_id=101, itglue_org_id=202)
    assert boundaries.get(result["boundary_id"]) is not None


def test_current_policy_scope_tampering_is_not_equivalent_to_signed_grant(tmp_path):
    verifier, receipts, requests, grants, scope = fixture(tmp_path)
    with sqlite3.connect(requests.path) as db:
        row = db.execute(
            "SELECT material_json FROM universal_plan_requests WHERE approval_id=?",
            (APPROVAL_ID,)).fetchone()
        record = json.loads(row[0])
        record["scope"]["allowed_clients"] = ["102"]
        db.execute("UPDATE universal_plan_requests SET material_json=? "
                   "WHERE approval_id=?", (json.dumps(record), APPROVAL_ID))
    assert not verify(verifier)


def test_canonical_scope_expiration_must_not_exceed_signed_receipt(tmp_path):
    verifier, receipts, requests, grants, scope = fixture(tmp_path)
    receipts.transform = lambda signed: replace(
        signed, expires_at=NOW + timedelta(minutes=30))
    assert not verify(verifier)
