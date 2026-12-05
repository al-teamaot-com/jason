"""Read-only verification of an *existing* Teams/JKD-001 exact plan approval.

This adapter grants nothing. It reuses durable signed decision receipts,
server-owned immutable plan requests and the canonical revoked-grant ledger.
Only the existing governed MSA confirmation may persist a mapping, and only
after this adapter verifies one exact client/org/hash action.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Protocol

from orchestrator.approval_plan_grants import PlanGrantLedger
from orchestrator.approval_plan_scope import ProposedPlanStep
from orchestrator.teams_plan_grant_bridge import ServerOwnedPlanProposal
from orchestrator.teams_plan_request_repository import PlanRequestRepository
from connectors.src.jason_connectors.approval_requests import AcceptedApproval
from orchestrator.contracts import OrchestrationMode


_MAPPING_CAPABILITY = "documentation.organization.mapping.create"
_RISK = {"high": 2, "critical": 3}
_SHA = re.compile(r"[a-f0-9]{64}\Z")
_APPROVAL_ID = re.compile(r"planapproval-[A-Za-z0-9][A-Za-z0-9._:-]{7,114}\Z")


class ExistingSignedApprovalReceipts(Protocol):
    def accepted_decision(self, approval_id: str) -> AcceptedApproval | None: ...


@dataclass(frozen=True)
class CanonicalMsaTeamsPlanApproval:
    """Existing signed Teams plan: not a browser approval or second engine.

    `owner_identity_id` approves using Microsoft Teams and never becomes
    the provider-write requester. `requester_service_identity_id` is Jason's
    separate enrolled workload executing the exact client-scoped action.
    This preserves the Owner's existing Microsoft identity client boundary,
    which must never be expanded to customer IDs. `owner_grafana_login` is
    server-verified Grafana login (not the user's POST body). This does not
    establish that Grafana currently forwards trusted identity in production.
    """

    approvals: ExistingSignedApprovalReceipts
    requests: PlanRequestRepository
    grants: PlanGrantLedger
    owner_identity_id: str
    requester_service_identity_id: str
    owner_grafana_login: str
    organization_id: str = "aot"
    now: Callable[[], datetime] = field(
        default=lambda: datetime.now(timezone.utc),
        compare=False, repr=False,
    )

    def __post_init__(self):
        if (not self.owner_identity_id.strip()
                or not self.requester_service_identity_id.strip()
                or self.owner_identity_id == self.requester_service_identity_id
                or not self.organization_id.strip()
                or not self.owner_grafana_login.strip()
                or self.owner_grafana_login != self.owner_grafana_login.casefold()):
            raise ValueError("MSA_TRUSTED_IDENTITY_CONFIG_REQUIRED")

    def approved(self, *, actor: str, scope_sha256: str,
                 approval_reference: str, company_id: int, itglue_org_id: int) -> bool:
        # A browser may nominate an approval ID, never supply the approval
        # decision or its contents. The authorized reference is looked up in
        # durable, independently populated, canonical stores.
        if (actor != self.owner_grafana_login
                or not isinstance(scope_sha256, str)
                or _SHA.fullmatch(scope_sha256) is None
                or not isinstance(approval_reference, str)
                or _APPROVAL_ID.fullmatch(approval_reference) is None
                or type(company_id) is not int or company_id < 1
                or type(itglue_org_id) is not int or itglue_org_id < 1):
            return False
        now = self.now()
        if now.tzinfo is None:
            return False
        now = now.astimezone(timezone.utc)
        try:
            accepted = self.approvals.accepted_decision(approval_reference)
            decision = self.grants.decision_receipt(approval_reference)
            if accepted is None or decision is None:
                return False
            if (accepted.status != "approved"
                    or accepted.channel != "microsoft_teams"
                    or accepted.approval_id != approval_reference
                    or accepted.organization_id != self.organization_id
                    or accepted.client_id != str(company_id)
                    or accepted.requested_by != self.requester_service_identity_id
                    or accepted.decided_by != self.owner_identity_id
                    or accepted.decided_by != decision["approver_identity_id"]
                    or accepted.authentication_evidence_hash is None
                    or _SHA.fullmatch(accepted.authentication_evidence_hash) is None
                    or not accepted.channel_response_id
                    or accepted.decided_at.tzinfo is None
                    or accepted.expires_at.tzinfo is None
                    or not accepted.decided_at <= now < accepted.expires_at
                    or decision["revoked_at"] is not None
                    or decision["decided_at"] != accepted.decided_at.isoformat()
                    or not decision["plan_id"]
                    or not decision["plan_fingerprint"]):
                return False
            steps = self.requests.steps(approval_reference)
            if len(steps) != 1:
                return False
            step = steps[0]
            expected_arguments = {
                "company_id": company_id,
                "itglue_org_id": itglue_org_id,
                "scope_sha256": scope_sha256,
            }
            if (step.arguments != expected_arguments
                    or step.execution_id != accepted.request_id
                    or step.principal_id != self.requester_service_identity_id
                    or step.organization_id != self.organization_id
                    or step.client_id != str(company_id)
                    or step.capability_name != _MAPPING_CAPABILITY
                    or accepted.capability != _MAPPING_CAPABILITY
                    or step.orchestration_mode is not OrchestrationMode.EXECUTE
                    or step.requested_mode != "deterministic"
                    or step.permission_mode != "execute"
                    or step.requester_kind != "service"
                    or step.risk not in _RISK):
                return False
            scope = self.requests.require_scope(approval_reference)
            if (scope.plan_id != decision["plan_id"]
                    or scope.organization_id != self.organization_id
                    or scope.allowed_capabilities != frozenset({_MAPPING_CAPABILITY})
                    or scope.allowed_clients != frozenset({str(company_id)})
                    or scope.production_allowed is not True
                    or scope.max_risk != _RISK[step.risk]
                    or scope.expires_at > accepted.expires_at):
                return False
            proposal = ServerOwnedPlanProposal(
                approval_id=approval_reference,
                organization_id=self.organization_id,
                client_id=str(company_id),
                requester_id=self.requester_service_identity_id,
                capability=_MAPPING_CAPABILITY,
                plan_fingerprint=decision["plan_fingerprint"],
                scope=scope,
            )
            self.requests.verify_proposal(proposal)
            self.grants.require_grant(
                ProposedPlanStep(
                    plan_id=scope.plan_id,
                    organization_id=self.organization_id,
                    policy_digest=scope.policy_digest,
                    capability=_MAPPING_CAPABILITY,
                    client_id=str(company_id),
                    risk=_RISK[step.risk],
                    production=True,
                ),
                plan_fingerprint=decision["plan_fingerprint"],
                now=now,
            )
            return True
        except (LookupError, KeyError, TypeError, ValueError, PermissionError,
                OverflowError, AttributeError):
            # Missing, drifted or unavailable canonical approvals deny rather
            # than treating a browser reference as proof. No exception text
            # leaks identity or plan material to the browser.
            return False
