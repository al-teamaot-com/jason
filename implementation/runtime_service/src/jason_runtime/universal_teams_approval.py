"""Universal plan callback over Jason's authenticated Teams gateway (ADR-009).

A signed gateway envelope is transport evidence, not a Microsoft OAuth token and
not execution authority. It is independently reverified here, then rebound to
active Jason identity/authority records. Card fields never supply stored scope.
"""
from __future__ import annotations

import json
import hashlib
import hmac
import re
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from connectors.microsoft_graph.teams_approval_ingress import VerifiedMicrosoftPrincipal
from connectors.src.jason_connectors.approval_requests import ApprovalDecision, ApprovalRequestStatus, ApprovalResponse
from jason_openclaw.conversation_ingress import OpenClawTeamsConversationEnvelope
from orchestrator.teams_plan_approval_service import UniversalTeamsPlanApprovalService


@dataclass(frozen=True, slots=True)
class SignedTeamsApprovalEvidenceVerifier:
    authenticator: Any
    allowed_machine_identities: frozenset[str]
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    max_age_seconds: int = 120
    max_clock_skew_seconds: int = 60
    allowed_approval_prefixes: tuple[str, ...] = ("planapproval-",)
    allowed_selection_keys: frozenset[str] = frozenset()

    def parse(self, token: str) -> tuple[str, OpenClawTeamsConversationEnvelope]:
        if not isinstance(token, str) or len(token.encode('utf-8')) > 65536:
            raise PermissionError('bounded signed Teams approval evidence required')
        try:
            raw = json.loads(token)
            if not isinstance(raw, dict):
                raise ValueError('envelope must be an object')
            machine = self.authenticator.authenticate(raw)
            if machine not in self.allowed_machine_identities:
                raise PermissionError('unregistered Teams approval gateway')
            parsed = OpenClawTeamsConversationEnvelope.from_mapping(raw)
        except Exception as exc:
            raise PermissionError('Teams approval signature or envelope is invalid') from exc
        self.require_fresh(parsed)
        if (parsed.approval_submit is None or not any(
                parsed.approval_submit.approval_id.startswith(prefix)
                for prefix in self.allowed_approval_prefixes
        )):
            raise PermissionError('signed approval interaction is outside the configured route')
        if (set(parsed.approval_submit.selections) - self.allowed_selection_keys
                or parsed.documents):
            raise PermissionError('signed approval response contains unreviewed card data')
        return machine, parsed

    def require_fresh(self, parsed: OpenClawTeamsConversationEnvelope) -> None:
        now = self.clock()
        if now.tzinfo is None:
            raise ValueError('approval evidence clock must be timezone-aware')
        age = (now - parsed.issued_at).total_seconds()
        if (age < -self.max_clock_skew_seconds or age > self.max_age_seconds
                or parsed.expires_at <= parsed.issued_at or now >= parsed.expires_at):
            raise PermissionError('Teams approval evidence expired or not yet valid')

    def verify(self, token: str) -> VerifiedMicrosoftPrincipal:
        import hashlib
        from jason_openclaw.signed_transport import canonical_signed_payload
        machine, parsed = self.parse(token)
        evidence_hash=hashlib.sha256(canonical_signed_payload(json.loads(token))).hexdigest()
        return VerifiedMicrosoftPrincipal(
            tenant_id=parsed.microsoft_tenant_id, object_id=parsed.microsoft_object_id,
            subject=parsed.microsoft_object_id, audience='jason-runtime:teams-approval',
            issuer='jason-registered-teams-gateway:' + machine,
            # Preserve the exact verified gateway assurance. Never invent MFA/JWT claims.
            authentication_assurance=parsed.authentication_assurance,
            authentication_evidence_hash=evidence_hash,
        )


@dataclass(frozen=True, slots=True)
class RuntimeTeamsApprovalIngress:
    """Rebind cryptographically verified gateway identity to live Jason records."""
    bindings: Any
    identities: Any

    def accept_verified_interaction(self, *, principal: VerifiedMicrosoftPrincipal,
            payload: Mapping[str, str], decided_at: datetime) -> ApprovalResponse:
        principal.validate()
        binding = self.bindings.find(microsoft_tenant_id=principal.tenant_id,
                                     microsoft_object_id=principal.object_id)
        if binding is None or binding.status != 'active':
            raise PermissionError('Teams approver has no active Jason binding')
        identity = self.identities.get(binding.jason_identity_id)
        if identity is None or identity.status != 'active':
            raise PermissionError('Teams approver identity is inactive or absent')
        if identity.organization_id != payload.get('organization_id'):
            raise PermissionError('Teams approver organization mismatch')
        return ApprovalResponse(
            approval_id=payload['approval_id'], organization_id=identity.organization_id,
            approver_identity_id=identity.identity_id,
            decision=ApprovalDecision(payload['decision']), decided_at=decided_at,
            channel='microsoft_teams', channel_response_id=payload['channel_response_id'],
            authentication_evidence_hash=principal.authentication_evidence_hash,
        )


@dataclass(frozen=True, slots=True)
class UniversalTeamsApprovalInteractionFlow:
    """Runtime mapping response contract, not a raw dataclass or arbitrary callback."""
    service: UniversalTeamsPlanApprovalService
    evidence_verifier: SignedTeamsApprovalEvidenceVerifier
    proposals: Any
    requests: Any
    continuation: Any | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    plan_runner: Any | None = None
    issuer: Any | None = None
    policy: Any | None = None
    native_boundary: Any | None = None

    @staticmethod
    def _native_handoff_pending(approval_id):
        return {"status": "blocked", "approval_id": approval_id, "executed": False,
                "plan_status": "decision_handoff_pending",
                "reply": {"text": "Your signed decision is retained for independent verification. "
                          "Do not submit a second approval for this plan."}}

    def _recover_native_recorded_decision(self, approval_id, evidence_hash):
        accepted = self.service.teams_flow.approval_service.repository.accepted_decision(approval_id)
        if accepted is None:
            return None
        if (accepted.status != "approved" or accepted.channel != "microsoft_teams"
                or accepted.authentication_evidence_hash != evidence_hash):
            raise PermissionError("different or nonaffirmative canonical decision")
        self.requests.finish_objective_handoff(approval_id, evidence_hash,
                                               state="recorded", now=self.clock())
        # The existing continuation worker independently verifies the
        # accepted decision, policy and every execution claim.
        return {"status": "completed", "approval_id": approval_id,
                "approval_status": "approved", "executed": False,
                "reply": {"text": "The original decision was recorded. Jason will verify continuation."}}

    def recover_native_handoffs(self):
        """One bounded recovery pass from the existing maintenance worker."""
        if self.native_boundary is None:
            return False
        from .native_approval_boundary import requires_native_enrollment
        for approval_id, evidence_hash in self.requests.pending_objective_handoffs(
                prefix="planapproval-", limit=8):
            if self.requests.objective_handoff_active(approval_id):
                continue
            steps = self.requests.steps(approval_id)
            # Legacy isolated objective records are not adopted here.
            if not any("native_profile_sha256" in step.arguments for step in steps):
                continue
            try:
                if not requires_native_enrollment(steps, getattr(self.policy, "capabilities", None)):
                    raise PermissionError("native registration changed")
                proposal = self.proposals.require(approval_id)
                self.requests.verify_proposal(proposal)
                if self._recover_native_recorded_decision(approval_id, evidence_hash) is not None:
                    return True
                envelope = self.requests.transport_evidence(evidence_hash)
                token = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
                _, parsed = self.evidence_verifier.parse(token)
                principal = self.evidence_verifier.verify(token)
                submit = parsed.approval_submit
                if (principal.authentication_evidence_hash != evidence_hash
                        or submit.approval_id != approval_id or submit.decision != "approve"):
                    raise PermissionError("retained native evidence changed")
                self.handle(approval_id=approval_id, decision=submit.decision,
                    microsoft_tenant_id=parsed.microsoft_tenant_id,
                    microsoft_object_id=parsed.microsoft_object_id,
                    conversation_id=parsed.conversation_id,
                    channel_response_id=submit.channel_response_id,
                    decided_at=parsed.issued_at, selections=submit.selections,
                    signed_envelope=envelope)
            except PermissionError:
                # Do not revive an expired/denied callback or overwrite a
                # terminal outcome already written by handle().
                pending = self.requests.pending_objective_handoffs(prefix=approval_id, limit=1)
                if (approval_id, evidence_hash) in pending:
                    self.requests.finish_objective_handoff(approval_id, evidence_hash,
                        state="rejected", now=self.clock())
            except (OSError, TimeoutError, sqlite3.OperationalError):
                # A transient error retains the immutable pointer; never
                # extend signature freshness or synthesize an approval.
                pass
            return True
        return False

    def request_approval(self, *, request, identity, reuse_intent=False, request_key=None):
        if self.issuer is None:
            raise RuntimeError('universal approval issuance is not composed')
        title = request.capability_name
        if self.policy is not None and self.policy.is_registry_policy():
            cap = self.policy.capabilities.get_current(capability_name=request.capability_name,
                                                        allow_pilot=False)
            title = cap.display_name
        summary = 'Review the exact action and target below. One decision covers this bounded plan only.'
        impacts = tuple(p.removeprefix('reviewed-remediation-impact:') for p in request.policy_ids
                        if p.startswith('reviewed-remediation-impact:'))
        if impacts:
            if len(impacts) != 1 or impacts[0] not in {'targeted','service_interruption','host_disruption'}:
                raise PermissionError('invalid reviewed remediation impact')
            if impacts[0] == 'service_interruption':
                summary += ' This action may interrupt an affected service.'
            elif impacts[0] == 'host_disruption':
                summary += ' This action may disrupt the affected device or user session.'
        return self.issuer.submit_plan(requests=(request,),identity=identity,
            title=('Approval required: '+title)[:180], summary=summary,
            production=request.permission_mode not in {'observe','recommend'},ttl_seconds=1800,
            **({'reuse_intent':True,'request_key':request_key} if reuse_intent else {}))

    def handle(self, *, approval_id: str, decision: str,
            microsoft_tenant_id: str, microsoft_object_id: str,
            conversation_id: str, channel_response_id: str, decided_at: datetime,
            selections: Mapping[str, str] | None = None,
            signed_envelope: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        if signed_envelope is None:
            raise PermissionError('original signed approval evidence required')
        token = json.dumps(dict(signed_envelope), ensure_ascii=False, separators=(',', ':'))
        _, parsed = self.evidence_verifier.parse(token)
        interaction = parsed.approval_submit
        if (interaction.approval_id != approval_id or interaction.decision != decision
                or parsed.microsoft_tenant_id != microsoft_tenant_id
                or parsed.microsoft_object_id != microsoft_object_id
                or parsed.conversation_id != conversation_id
                or interaction.channel_response_id != channel_response_id
                or parsed.issued_at != decided_at):
            raise PermissionError('approval callback does not match signed Teams evidence')
        # Reject callbacks without the original issued-card challenge before
        # consuming any approval or retaining an executable grant. The gateway
        # signature authenticates the transport, not arbitrary client values.
        signed_selections = dict(interaction.selections)
        approvals = self.service.teams_flow.approval_service.repository
        pending = approvals.get(approval_id)
        if pending is None or not approval_id.startswith('planapproval-'):
            raise PermissionError('universal plan has no original issued approval card')
        challenge = pending.metadata.get('card_instance_challenge')
        recorded_digest = pending.metadata.get('card_instance_challenge_sha256')
        if (type(challenge) is not str
                or re.fullmatch(r'[0-9a-f]{48}', challenge) is None
                or type(recorded_digest) is not str
                or not hmac.compare_digest(hashlib.sha256(
                    challenge.encode('ascii')).hexdigest(), recorded_digest)
                or signed_selections != {'card_challenge': challenge}
                or dict(selections or {}) != signed_selections):
            raise PermissionError('signed Teams plan decision is not bound to the issued card instance')
        # A signed callback is insufficient when the issuing workflow already
        # recorded an unknown/partial provider delivery outcome. Never turn
        # this unverified card into an execution grant without reconciliation.
        progress = self.requests.progress(approval_id)
        if (progress is not None and progress.get('state') == 'blocked'
                and isinstance(progress.get('reason_code'), str)
                and progress['reason_code'].startswith('approval_delivery_')):
            raise PermissionError('Teams card delivery remains unverified; plan authorization blocked')
        proposal = self.proposals.require(approval_id)
        if proposal.approval_id != approval_id:
            raise PermissionError('stored proposal does not match the issued card')
        now = self.clock()
        # Use exactly the steps covered by the verified fingerprint.
        steps = self.requests.verify_proposal(proposal)
        original = steps[0]
        principal = self.evidence_verifier.verify(token)
        response = self.service.teams_flow.ingress.accept_verified_interaction(
            principal=principal, payload={'approval_id': approval_id, 'decision': decision,
                'organization_id': original.organization_id, 'channel_response_id': channel_response_id},
            decided_at=now)
        if response.approver_identity_id == original.principal_id:
            # The sole licensed Owner may explicitly request and separately
            # sign an exact, single-step plan only on an Owner-only route
            # whose policy expressly permits it. Generic self approval, service
            # requests, multi-step plans, and all unsigned votes remain denied.
            if (self.policy is None or not self.policy.is_registry_policy()
                    or original.requester_kind != 'human'
                    or original.permission_mode != 'execute'
                    or len(steps) != 1
                    or response.approver_identity_id not in self.policy.candidates(
                        organization_id=original.organization_id,
                        capability=original.capability_name,
                        requester_id=original.principal_id,
                        requested_mode=original.permission_mode)):
                raise PermissionError('requester cannot approve their own universal plan')
        # The human must be authorized for every reviewed step, not just the first.
        for step in steps:
            if self.policy is not None:
                self.policy.assert_request_allowed(step, required=step.requester_kind == 'service', pinned=True)
            elif step.requester_kind == 'service':
                raise PermissionError('workload approval has no exact request containment policy')
            if not self.service.teams_flow.approval_service.authority.can_approve(
                    approver_identity_id=response.approver_identity_id,
                    organization_id=step.organization_id, client_id=step.client_id,
                    capability=step.capability_name, requested_mode=step.permission_mode):
                raise PermissionError('approver lacks current authority for a reviewed plan step')
        # Check the same immutable policy and request again after the live
        # checks. An atomic config replacement cannot silently authorize a vote.
        checked_steps = self.requests.verify_proposal(proposal)
        from .native_approval_boundary import requires_native_enrollment
        native = requires_native_enrollment(checked_steps, getattr(self.policy, "capabilities", None))
        if native and self.native_boundary is None:
            raise PermissionError("native approval enrollment is not installed")
        handoff = native and decision == "approve"
        if handoff and pending.status is not ApprovalRequestStatus.PENDING:
            raise PermissionError("native approval is no longer pending")
        digest = principal.authentication_evidence_hash
        # Keep the original signed snapshot separate from mutable callback data.
        evidence = json.loads(token)
        with (self.requests.objective_handoff(approval_id, digest, evidence, now=now)
              if handoff else nullcontext(True)) as claimed:
            if not claimed:
                return self._native_handoff_pending(approval_id)
            if handoff:
                try:
                    if approvals.get(approval_id) != pending:
                        raise PermissionError("native approval changed before admission")
                    self.evidence_verifier.require_fresh(parsed)
                    if self.clock() >= min(pending.expires_at, proposal.scope.expires_at):
                        raise PermissionError("native approval scope expired")
                    self.native_boundary.admit(proposal=proposal, signed_envelope=json.loads(token))
                    if self.requests.transport_evidence(digest) != evidence:
                        raise PermissionError("retained native evidence changed during admission")
                    if self.clock() >= proposal.scope.expires_at:
                        raise PermissionError("native approval scope expired")
                except PermissionError:
                    self.requests.finish_objective_handoff(approval_id, digest, state="rejected", now=self.clock())
                    raise
                except (OSError, TimeoutError, sqlite3.OperationalError):
                    return self._native_handoff_pending(approval_id)
            else:
                self.requests.store_transport_evidence(digest, evidence)
            try:
                result = self.service.handle_response(
                    token=token, payload={'approval_id': approval_id, 'decision': decision,
                        'organization_id': original.organization_id,
                        'channel_response_id': channel_response_id},
                    original_request=original, proposal=proposal, decided_at=now, now=self.clock(),
                )
            except ValueError:
                # A concurrent denial or expiry may win the canonical compare-and-set.
                # Close only this scheduling pointer. Never infer success from an error.
                current = approvals.get(approval_id) if handoff else None
                if current is not None and current.status in (
                        ApprovalRequestStatus.DENIED, ApprovalRequestStatus.CHANGES_REQUESTED,
                        ApprovalRequestStatus.CANCELLED, ApprovalRequestStatus.EXPIRED):
                    self.requests.finish_objective_handoff(approval_id, digest, state="rejected", now=self.clock())
                raise
            except (PermissionError, OSError, TimeoutError, sqlite3.OperationalError) as exc:
                if not handoff:
                    raise
                recovered = self._recover_native_recorded_decision(approval_id, digest)
                if recovered is not None:
                    return recovered
                if isinstance(exc, PermissionError):
                    self.requests.finish_objective_handoff(approval_id,
                        digest, state="rejected", now=self.clock())
                    raise
                return self._native_handoff_pending(approval_id)
            accepted = result.accepted_approval
            if handoff:
                if accepted.status != "approved":
                    self.requests.finish_objective_handoff(approval_id,
                        digest, state="rejected", now=self.clock())
                    raise PermissionError("native canonical approval was not accepted")
                self.requests.finish_objective_handoff(approval_id,
                    digest, state="recorded", now=self.clock())
        if accepted.status != 'approved':
            text = ('Changes requested. The plan was not executed.'
                    if accepted.status == 'changes_requested' else 'Denied. The plan was not executed.')
            return {'status': 'completed', 'approval_id': approval_id,
                    'approval_status': accepted.status, 'executed': False, 'reply': {'text': text}}
        if self.plan_runner is not None:
            self.requests.record_progress(approval_id,state='approved',now=now)
            # 'completed' is the existing interaction envelope contract, not
            # provider completion. Keep a distinct queued plan state so deployed
            # gateways finalize the decision without a coupled gateway rollout.
            progress = self.requests.progress(approval_id)
            plan_status = progress['state']
            messages = {
                'approved': 'Approval recorded. Jason has queued the reviewed plan for execution.',
                'running': 'Approval recorded. Jason is executing the reviewed plan.',
                'completed': 'Approval recorded. The reviewed plan has completed successfully.',
                'blocked': 'Approval recorded. The reviewed plan is blocked; Jason recorded the reason.',
                'indeterminate': 'Approval recorded. An execution outcome needs review; Jason will not repeat it without verification.',
                'denied': 'Approval recorded. Current execution controls denied the reviewed plan.',
            }
            if plan_status not in messages:
                raise RuntimeError('approved plan execution state is not recognized')
            # A worker may finish before this callback acknowledges the vote.
            # Report its observed durable state, not a fabricated queued status.
            return {'status': 'completed', 'approval_id': approval_id,
                    'approval_status': 'approved',
                    'plan_status': 'queued' if plan_status == 'approved' else plan_status,
                    'executed': plan_status == 'completed',
                    'reply': {'text': messages[plan_status]}}
        if self.continuation is None:
            return {'status': 'approved', 'approval_id': approval_id, 'executed': False,
                    'reply': {'text': 'Approval recorded. Execution has not started.'}}
        execution = self.continuation.execute(
            approval_id=approval_id, approved_by=accepted.decided_by,
            request=replace(result.resumed_request, approval_id=approval_id),
            channel=accepted.channel, channel_reference_id=accepted.channel_response_id,
        )
        status = execution.status.value
        return {'status': 'completed' if status == 'succeeded' else 'blocked',
                'approval_id': approval_id, 'approval_status': 'approved',
                'executed': status == 'succeeded', 'execution_id': execution.execution_id,
                'reply': {'text': 'Approved action completed.' if status == 'succeeded'
                          else 'Approval recorded. Execution did not complete; Jason recorded the blocker.'}}


@dataclass(frozen=True, slots=True)
class UniversalApprovalPolicyFile:
    """Versioned routing constraints, always subordinate to live JKD-001 grants."""
    path: Any
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    capabilities: Any = None

    def document(self) -> dict:
        import os
        import stat
        # Atomic replacements are supported; a dangling symlink, missing file,
        # unsafe mode or malformed replacement must never restore stale authority.
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('approval policy must be a regular file')
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError('approval policy exceeds bounded configuration size')
        def unique_keys(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('duplicate approval policy field')
                result[key] = value
            return result
        data = json.loads(raw, object_pairs_hook=unique_keys)
        if (not isinstance(data, dict) or data.get('schema_version') not in {'1.0','2.0'}
                or not isinstance(data.get('organizations'), dict)):
            raise ValueError('invalid universal approval policy')
        if data['schema_version'] == '2.0':
            if info.st_mode & 0o022:
                raise ValueError('registry approval policy must not be writable by others')
            from .registry_approval_policy import validate_document
            validate_document(data)
        return data

    def is_registry_policy(self) -> bool:
        return self.document()['schema_version'] == '2.0'

    def service_requester(self, organization_id, principal_id):
        policy = self.for_organization(organization_id)
        entries = policy.get('service_requesters', {})
        entry = entries.get(principal_id) if isinstance(entries, dict) else None
        # Keep the existing v1 shape/validation in the issuer. The v2
        # document additionally constrains permitted routes and exact clients.
        if self.is_registry_policy() and entry is not None:
            return {k:entry[k] for k in ('microsoft_tenant_id','maximum_plan_steps')}
        return entry

    def contract_binding(self, request):
        if not self.is_registry_policy():
            return None
        from .registry_approval_policy import validate_request
        return validate_request(self.for_organization(request.organization_id),
                                self.capabilities, request)

    def digest(self) -> str:
        import hashlib
        return hashlib.sha256(json.dumps(self.document(), sort_keys=True, separators=(',', ':'),
                                          allow_nan=False).encode()).hexdigest()

    def for_organization(self, organization_id: str) -> dict:
        doc = self.document()
        value = doc['organizations'].get(organization_id)
        if not isinstance(value, dict):
            raise PermissionError('no approval policy for organization')
        if doc['schema_version'] == '2.0':
            if not doc['enabled']:
                raise PermissionError('registry approval policy is disabled')
            if 'valid_until' in value:
                expiration = datetime.fromisoformat(value['valid_until'].replace('Z', '+00:00'))
                if expiration.tzinfo is None or self.clock() >= expiration:
                    raise PermissionError('registry approval policy has expired')
            return value
        if (not isinstance(value.get('role_members'), dict)
                or not isinstance(value.get('capability_roles'), dict)
                or type(value.get('max_risk')) is not int
                or value['max_risk'] not in range(4)
                or type(value.get('production_allowed')) is not bool
                or type(value.get('request_retention_allowed')) is not bool
                or type(value.get('max_ttl_seconds')) is not int
                or not 60 <= value['max_ttl_seconds'] <= 86400):
            raise ValueError('approval policy must explicitly constrain roles, risk, retention and lifetime')
        for mapping in ('role_members', 'capability_roles'):
            for key, members in value[mapping].items():
                if not isinstance(key, str) or not key or not isinstance(members, list) or not members:
                    raise ValueError('approval roles must contain explicit nonempty identities')
                if any(not isinstance(m, str) or not m for m in members):
                    raise ValueError('invalid approval role member')
        disabled = value.get('disabled_principals', [])
        if not isinstance(disabled, list) or any(not isinstance(p,str) for p in disabled):
            raise ValueError('invalid disabled approval principal list')
        if 'valid_until' in value:
            expiration = datetime.fromisoformat(value['valid_until'].replace('Z', '+00:00'))
            if expiration.tzinfo is None or self.clock() >= expiration:
                raise PermissionError('source-reviewed approval pilot has expired')
        return value

    def assert_request_allowed(self, request, *, required: bool = False, pinned: bool = False) -> None:
        """Optional exact-intent containment; mandatory for workload issuance.

        This narrows existing JKD authority. It never adds a grant, actor, tenant
        or capability. The entire original arguments hash is pinned, including
        internal-only visibility and the target test ticket in the initial pilot.
        """
        policy = self.for_organization(request.organization_id)
        if self.is_registry_policy():
            from .registry_approval_policy import validate_request
            validate_request(policy, self.capabilities, request, pinned=pinned)
            return
        rules = policy.get('request_allowlist')
        if rules is None:
            if required:
                raise PermissionError('service approval requires an exact request allowlist')
            return
        if not isinstance(rules, list) or not 1 <= len(rules) <= 64:
            raise ValueError('invalid exact approval request allowlist')
        expected_keys = {'principal_id', 'capability', 'permission_mode',
                         'client_id', 'arguments_sha256'}
        digest = hashlib.sha256(json.dumps(dict(request.arguments), sort_keys=True,
            separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
        matched = False
        for rule in rules:
            if (not isinstance(rule, dict) or set(rule) != expected_keys
                    or any(type(rule[k]) is not str or not rule[k]
                           for k in ('principal_id', 'capability', 'permission_mode', 'arguments_sha256'))
                    or rule['permission_mode'] not in {'observe', 'execute'}
                    or (rule['client_id'] is not None and
                        (type(rule['client_id']) is not str or not rule['client_id']))
                    or re.fullmatch(r'[0-9a-f]{64}', rule['arguments_sha256']) is None):
                raise ValueError('invalid exact approval request rule')
            matched = matched or (
                rule['principal_id'] == request.principal_id
                and rule['capability'] == request.capability_name
                and rule['permission_mode'] == request.permission_mode
                and rule['client_id'] == request.client_id
                and hmac.compare_digest(rule['arguments_sha256'], digest))
        if not matched:
            raise PermissionError('request is outside the exact approval pilot allowlist')

    def candidates(self, *, organization_id: str, capability: str, requester_id: str,
                   requested_mode: str = 'observe') -> tuple[str, ...]:
        from orchestrator.approval_role_routing import TenantApprovalPolicy, route_approval_candidates
        value = self.for_organization(organization_id)
        if self.is_registry_policy():
            from .registry_approval_policy import resolve_route, route_candidates
            _, route = resolve_route(value, self.capabilities, capability, requested_mode)
            return route_candidates(value, route, requester_id)
        policy = TenantApprovalPolicy(organization_id,
            {k:frozenset(v) for k,v in value['role_members'].items()},
            {k:frozenset(v) for k,v in value['capability_roles'].items()},
            frozenset(value.get('disabled_principals',[])))
        return route_approval_candidates(policy=policy, organization_id=organization_id,
                                         capability=capability, requester_identity_id=requester_id)


@dataclass(frozen=True, slots=True)
class ConfiguredPlanApprovalAuthority:
    policy: UniversalApprovalPolicyFile
    kernel_checker: Any

    def can_approve(self, *, approver_identity_id: str, organization_id: str,
            client_id: str | None, capability: str, requested_mode: str) -> bool:
        try:
            candidates = self.policy.candidates(organization_id=organization_id,
                                               capability=capability, requester_id='__role_lookup_only__',
                                               requested_mode=requested_mode)
            if approver_identity_id not in candidates:
                return False
            if self.policy.is_registry_policy():
                identity = self.kernel_checker.identities.get(approver_identity_id)
                if identity is None or identity.identity_type != 'human':
                    return False
        except (ValueError, PermissionError):
            return False
        return self.kernel_checker.can_approve(approver_identity_id=approver_identity_id,
            organization_id=organization_id, client_id=client_id,
            capability=capability, requested_mode=requested_mode)


def build_universal_teams_approval_runtime(*, mode: str, database_path, policy_path,
        bindings, identities, grants, formal_approvals, authority,
        authenticator, allowed_machine_identities, orchestrator, governed_execution_ledger,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc), capabilities=None):
    """Compose real durable ports; no monkey-patching, fake token source or grants."""
    if mode == 'off':
        return None
    if mode != 'enforced':
        raise ValueError('universal approval mode must be off or enforced')
    from pathlib import Path
    from connectors.src.jason_connectors.approval_requests import ApprovalRequestService
    from .universal_approval_repository import OperationBoundApprovalRequestRepository
    from orchestrator.approval_audit import ApprovalAuditRecorder
    from orchestrator.approval_audit_sqlite import SQLiteApprovalAuditSink
    from orchestrator.approval_continuation import ApprovalExecutionContinuation
    from orchestrator.approval_continuation_guard import SQLiteApprovalContinuationGuard
    from orchestrator.approval_plan_grants import PlanGrantLedger
    from orchestrator.approvals import ApprovalResumeBridge, JKD001ApprovalAuthorityChecker
    from orchestrator.teams_approval_flow import TeamsApprovalFlow
    from orchestrator.teams_plan_proposal_repository import PlanProposalRepository
    from orchestrator.teams_plan_request_repository import PlanRequestRepository
    path = Path(database_path)
    policy = UniversalApprovalPolicyFile(Path(policy_path), clock=clock, capabilities=capabilities)
    policy.digest()  # Fail startup closed on missing or invalid activation configuration.
    if policy.is_registry_policy() and capabilities is None:
        raise PermissionError('registry approval policy requires live capability registry')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    requests = PlanRequestRepository(path, current_policy_digest=policy.digest)
    proposals = PlanProposalRepository(path)
    ledger = PlanGrantLedger(path)
    pending = OperationBoundApprovalRequestRepository(path)
    checker = ConfiguredPlanApprovalAuthority(policy, JKD001ApprovalAuthorityChecker(identities, grants, clock))
    approval_service = ApprovalRequestService(pending, checker)
    verifier = SignedTeamsApprovalEvidenceVerifier(
        authenticator, frozenset(allowed_machine_identities), clock,
        allowed_selection_keys=frozenset({'card_challenge'}))
    audit_sink = SQLiteApprovalAuditSink(str(path))
    audit_sink.initialize()
    audit = ApprovalAuditRecorder(audit_sink)
    flow = TeamsApprovalFlow(verifier, RuntimeTeamsApprovalIngress(bindings,identities),
        approval_service, ApprovalResumeBridge(formal_approvals,authority),audit)
    continuation_guard = SQLiteApprovalContinuationGuard(str(path))
    continuation_guard.initialize()
    continuation = ApprovalExecutionContinuation(orchestrator,audit,continuation_guard,clock=clock)
    from .universal_plan_continuation import UniversalPlanContinuationMaintenance
    service=UniversalTeamsPlanApprovalService(flow,ledger)
    runner=UniversalPlanContinuationMaintenance(service,proposals,requests,continuation,policy,governed_execution_ledger,clock)
    handler = UniversalTeamsApprovalInteractionFlow(service,verifier,proposals,requests,continuation,clock,runner,policy=policy)
    return handler
