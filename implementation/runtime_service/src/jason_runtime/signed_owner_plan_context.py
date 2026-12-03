"""Verify the original signed Owner plan for existing local administrative actions.

This is a shared verifier for the existing issuer, decision and child ledger.
It does not create approvals, grants, requests, reservations or effects.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import json
from typing import Any, Callable

from kernel.identity_authority import AuthorityRequest, AuthorityOutcome, PermissionMode


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass
class SignedOwnerPlanContext:
    handler: Callable[[], Any]
    execution_ledger: Any
    owner_loader: Callable[[], Any]
    authority: Any
    clock: Callable[[], datetime]

    def verify(self, request, *, historical=False):
        h = self.handler()
        evidence = self.execution_ledger.evidence(request.approval_id or "")
        if ((not historical and (not request.authority_allowed or not request.authority_context_id))
                or evidence is None or not evidence.get("parent_approval_id")
                or evidence.get("state") not in ({"consumed", "succeeded"} if historical else {"reserved", "consumed"})
                or evidence.get("request_id") != request.execution_id
                or evidence.get("idempotency_key") != request.idempotency_key):
            raise PermissionError("current authority and original exact child reservation required")
        parent = evidence["parent_approval_id"]
        proposal = h.proposals.require(parent)
        h.requests.verify_proposal(proposal)
        if (evidence.get("approved_plan_fingerprint") != proposal.plan_fingerprint
                or (not historical and self.clock() >= proposal.scope.expires_at)):
            raise PermissionError("approved plan scope changed or expired")
        originals = [s for s in h.requests.steps(parent) if s.execution_id == request.execution_id]
        if len(originals) != 1:
            raise PermissionError("request must be exactly one retained approved plan step")
        original = originals[0]
        fields = ("correlation_id", "capability_name", "capability_version", "principal_id",
                  "requester_kind", "organization_id", "client_id", "permission_mode", "risk",
                  "requested_mode", "orchestration_mode", "policy_ids", "data_handling", "budget")
        if any(getattr(request, f) != getattr(original, f) for f in fields) or dict(request.arguments) != dict(original.arguments):
            raise PermissionError("governed action differs from the retained approved request")
        accepted = h.service.teams_flow.approval_service.repository.accepted_decision(parent)
        owner = self.owner_loader()
        if (accepted is None or accepted.status != "approved" or accepted.channel != "microsoft_teams"
                or accepted.decided_by != owner.owner_principal or not owner.enabled
                or accepted.organization_id != owner.organization or accepted.client_id is not None
                or accepted.requested_by != request.principal_id
                or (not historical and self.clock() >= accepted.expires_at)):
            raise PermissionError("original current canonical Owner Teams decision required")
        receipt = h.service.ledger.decision_receipt(parent)
        if (receipt is None or receipt["revoked_at"] is not None
                or receipt["plan_fingerprint"] != proposal.plan_fingerprint
                or receipt["approver_identity_id"] != accepted.decided_by):
            raise PermissionError("original bounded plan decision is absent, revoked or changed")
        signed = h.requests.transport_evidence(accepted.authentication_evidence_hash)
        verifier = replace(h.evidence_verifier, clock=lambda: accepted.decided_at)
        token = _json(signed)
        _, parsed = verifier.parse(token)
        principal = verifier.verify(token)
        interaction = parsed.approval_submit
        if (principal.tenant_id != owner.tenant or principal.object_id != owner.owner_oid
                or principal.authentication_evidence_hash != accepted.authentication_evidence_hash
                or interaction.approval_id != parent or interaction.decision != "approve"
                or interaction.channel_response_id != accepted.channel_response_id):
            raise PermissionError("signed Teams evidence does not bind this exact Owner decision")
        actor = h.service.teams_flow.ingress.accept_verified_interaction(
            principal=principal, payload={"approval_id": parent, "decision": "approve",
                "organization_id": request.organization_id, "channel_response_id": accepted.channel_response_id},
            decided_at=accepted.decided_at)
        if actor.approver_identity_id != owner.owner_principal:
            raise PermissionError("Owner Microsoft binding changed")
        h.policy.assert_request_allowed(original, required=True, pinned=True)
        checker = h.service.teams_flow.approval_service.authority
        if not checker.can_approve(approver_identity_id=owner.owner_principal,
                organization_id=request.organization_id, client_id=None,
                capability=request.capability_name, requested_mode="execute"):
            raise PermissionError("Owner authority for this operation was revoked")
        if not historical:
            decision = self.authority.evaluate(AuthorityRequest(request_id=request.execution_id,
                correlation_id=request.correlation_id, principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=None, capability=request.capability_name,
                requested_mode=PermissionMode.EXECUTE, authentication_assurance="workload_identity",
                approval_id=request.approval_id))
            if decision.outcome is not AuthorityOutcome.ALLOWED:
                raise PermissionError("requester authority for this exact action is no longer valid")
        return parent, accepted
