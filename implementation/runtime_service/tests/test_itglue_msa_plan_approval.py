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
SERVICE = "svc-jason-msa-mapping-exact-test"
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
        principal_id=SERVICE, organization_id="aot", capability_name=CAP,
        capability_version=None, requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=False, approval_present=False,
        risk=risk, data_handling=DataHandlingPolicy(
            "internal", False, retention_allowed=True),
        budget=ExecutionBudget(Decimal("0")),
        arguments={"company_id": company_id, "itglue_org_id": org_id,
                   "scope_sha256": scope_hash},
        client_id=str(company_id), requester_kind="service",
        permission_mode="execute",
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
        client_id=str(company_id), requester_id=SERVICE,
        capability=CAP, plan_fingerprint=fingerprint, scope=scope,
    )
    requests = PlanRequestRepository(
        tmp_path / "plan-requests.sqlite3", current_policy_digest=policy)
    requests.store(proposal, (request,), now=NOW)
    approval_service.create(ApprovalRequest(
        approval_id=APPROVAL_ID, request_id=EXECUTION_ID,
        correlation_id=request.correlation_id,
        organization_id="aot", client_id=str(company_id),
        requested_by=SERVICE, capability=CAP, requested_mode="execute",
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
        owner_identity_id=OWNER, requester_service_identity_id=SERVICE,
        owner_grafana_login="admin",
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


def test_owner_must_not_become_service_provider_writer(tmp_path):
    verifier, receipts, requests, grants, scope = fixture(tmp_path)
    from dataclasses import replace as dataclass_replace
    with pytest.raises(ValueError, match="TRUSTED_IDENTITY_CONFIG_REQUIRED"):
        dataclass_replace(verifier, requester_service_identity_id=OWNER)
    receipts.transform = lambda signed: dataclass_replace(signed,requested_by=OWNER)
    assert not verify(verifier)


def test_exact_mapping_plan_denies_human_cross_client_sender(tmp_path):
    verifier, receipts, requests, *_ = fixture(tmp_path)
    with sqlite3.connect(requests.path) as db:
        row = db.execute(
            "SELECT material_json FROM universal_plan_requests WHERE approval_id=?",
            (APPROVAL_ID,)).fetchone()
        document = json.loads(row[0])
        document["requests"][0]["requester_kind"] = "human"
        db.execute("UPDATE universal_plan_requests SET material_json=? "
                   "WHERE approval_id=?", (json.dumps(document), APPROVAL_ID))
    assert not verify(verifier)


def test_real_universal_issuer_requires_service_for_cross_client_mapping(tmp_path):
    # This is a request-issuance contract test, not a fabricated signed plan:
    # a current Owner's own Microsoft binding is not a customer 101 binding.
    from types import SimpleNamespace
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal
    from kernel.identity_authority import AuthorityGrant, PermissionMode
    from test_universal_service_plan_issuance import service_env

    env, delivery, issuer, original = service_env(tmp_path)
    request = replace(original, client_id="101")
    env.grants.put(AuthorityGrant(
        "service-customer-101-synthetic", "worker",
        request.capability_name, "org", "101",
        PermissionMode.EXECUTE, approval_required=True,
    ))
    env.grants.put(AuthorityGrant(
        "owner-review-customer-101-synthetic", "approver-a",
        request.capability_name, "org", "101",
        PermissionMode.EXECUTE, approval_required=False,
    ))
    approval_policy = json.loads(env.policy.read_text())
    approval_policy["organizations"]["org"]["request_allowlist"][0]["client_id"] = "101"
    env.policy.write_text(json.dumps(approval_policy))

    human = replace(request, principal_id="requester-a", requester_kind="human")
    identity = SimpleNamespace(
        microsoft_tenant_id="tenant",
        microsoft_object_id="object-requester-a",
        authentication_assurance="entra-oauth-bearer",
    )
    with pytest.raises(PermissionError, match="identity or client binding"):
        issuer.submit_plan(
            requests=(human,), identity=identity,
            title="Unapproved customer operation",
            summary="Owner binding cannot be broadened to another customer.",
            production=False,
        )
    assert not delivery.requests

    issued = issuer.submit_service_plan(
        requests=(request,), principal=AutonomousPrincipal("worker", "org"),
        title="One bounded customer mapping review",
        summary="Existing service identity requests a client-specific Teams approval.",
        production=False,
    )
    assert issued["status"] == "awaiting_approval"
    assert len(delivery.requests) == 1
    assert delivery.requests[0].requested_by == "worker"
    assert delivery.requests[0].client_id == "101"
    assert all(z != "requester-a" for z in [delivery.requests[0].requested_by])


def test_real_signed_teams_issuer_service_requester_and_owner_approval_end_to_end(
        tmp_path, monkeypatch):
    # This exercises the existing *actual* universal plan issuer, signed
    # Ed25519 Teams callback, receipt/plan grant and mapping approval reader.
    # No fake Teams vote, production provider or customer write is involved.
    from kernel.capabilities import (
        CapabilityRegistryService, InMemoryCapabilityRegistry,
    )
    from kernel.execution_providers import (
        ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
    )
    from kernel.identity_authority import AuthorityGrant, PermissionMode
    from jason_runtime.itglue_msa_runtime_action import (
        CAPABILITY as MSA_CAP, PROFILE_ENV as MSA_PROFILE_ENV,
        PROFILE as MSA_PROFILE, register_msa_mapping_foundation,
    )
    from test_universal_service_plan_issuance import service_env
    from test_universal_teams_approval_runtime import click, signed, NOW as ISSUER_NOW

    monkeypatch.setenv(MSA_PROFILE_ENV, MSA_PROFILE)
    env, delivery, previous_issuer, _ = service_env(tmp_path)
    registry = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    assert register_msa_mapping_foundation(
        capabilities=registry, providers=providers, now=NOW)
    payload = {"company_id":101, "itglue_org_id":202, "scope_sha256":HASH}
    env.grants.put(AuthorityGrant(
        "synthetic-mapping-worker-client-101", "worker", MSA_CAP,
        "org", "101", PermissionMode.EXECUTE, approval_required=True))
    env.grants.put(AuthorityGrant(
        "synthetic-mapping-reviewer-client-101", "approver-a", MSA_CAP,
        "org", "101", PermissionMode.EXECUTE))
    doc=json.loads(env.policy.read_text())
    org=doc["organizations"]["org"]
    org["capability_roles"][MSA_CAP]=["reviewer"]
    org["max_risk"]=2
    org["production_allowed"]=True
    org["request_allowlist"]=[{
        "principal_id":"worker", "capability":MSA_CAP,
        "permission_mode":"execute", "client_id":"101",
        "arguments_sha256":__import__("hashlib").sha256(
            json.dumps(payload,sort_keys=True,separators=(",",":")).encode()
        ).hexdigest(),
    }]
    env.policy.write_text(json.dumps(doc))
    issuer=replace(previous_issuer,capabilities=registry,
        approval_id_factory=lambda:"planapproval-msa-approved-synthetic-101")
    env.handler=replace(env.handler,issuer=issuer)
    assert env.provider.calls == []
    from jason_runtime.itglue_msa_runtime_action import GovernedMsaPlanRequester
    adapter=CanonicalMsaTeamsPlanApproval(
        approvals=env.handler.service.teams_flow.approval_service.repository,
        requests=env.handler.requests,
        grants=env.handler.service.ledger,
        owner_identity_id="approver-a",
        requester_service_identity_id="worker",
        owner_grafana_login="admin", organization_id="org",
        now=lambda:ISSUER_NOW+timedelta(seconds=1),
    )
    class IndependentlyVerifiedSource:
        def exact_source_scope(self, *, actor, company_id, itglue_org_id):
            assert actor=="admin" and company_id==101 and itglue_org_id==202
            return {
                "company_id":101, "itglue_org_id":202,
                "credit_hold_independently_verified":True,
            }, HASH
    issued=GovernedMsaPlanRequester(
        IndependentlyVerifiedSource(), adapter, issuer).request_exact_match(
            company_id=101, itglue_org_id=202)
    assert issued["status"]=="awaiting_approval"
    assert issued["scope_sha256"]==HASH
    assert issued["teams_delivery"] is True
    pending=delivery.requests[0]
    assert pending.requested_by=="worker" and pending.client_id=="101"
    assert pending.authorized_approver_ids==("approver-a",)
    assert env.provider.calls == []
    proposal=env.handler.proposals.require(issued["approval_id"])
    assert click(env,signed(env,proposal,approver="approver-a"))["plan_status"]=="queued"
    assert env.provider.calls == []
    assert adapter.approved(
        actor="admin", approval_reference=issued["approval_id"],
        scope_sha256=HASH, company_id=101, itglue_org_id=202) is True
    assert not adapter.approved(
        actor="other", approval_reference=issued["approval_id"],
        scope_sha256=HASH, company_id=101, itglue_org_id=202)
    assert not adapter.approved(
        actor="admin", approval_reference=issued["approval_id"],
        scope_sha256=HASH, company_id=101, itglue_org_id=203)
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls)==1
    assert env.handler.requests.progress(issued["approval_id"])["state"]=="completed"
