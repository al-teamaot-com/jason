"""Create and deliver exactly reviewed universal plans through existing trust ports.

Issuance is not approval. Live requester grants are required before a card exists;
recipient policy is intersected with live approver grants for every bounded step.
Only server-owned immutable request material is retained, under explicit policy.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import secrets
import sqlite3
from typing import Any, Callable
from uuid import uuid4

from connectors.src.jason_connectors.approval_requests import ApprovalRequest, ApprovalPresentation
from kernel.capabilities import CapabilityLifecycle
from kernel.identity_authority import AuthorityOutcome, AuthorityRequest, PermissionMode
from orchestrator.approval_delivery import ApprovalDeliveryReceipt, ApprovalRequestDeliveryCoordinator
from orchestrator.approval_plan_scope import ApprovedPlanScope
from orchestrator.approvals import REQUESTER_ORIGIN_PREFIX
from orchestrator.contracts import OrchestrationRequest
from orchestrator.teams_plan_grant_bridge import ServerOwnedPlanProposal
from orchestrator.teams_plan_request_repository import plan_fingerprint, request_material, scope_material

_RISK={'low':0,'medium':1,'high':2,'critical':3}


def _step_review_facts(request, index):
    """Render the existing typed ticket effect without dropping retained evidence."""
    from .ticket_work_closeout import ticket_work_review_facts
    typed=ticket_work_review_facts(request)
    label=f'Step {index}'
    contract=request.capability_name+'@'+request.capability_version
    if typed is not None:
        if (not isinstance(typed,tuple) or not 1 <= len(typed) <= 16
                or any(not isinstance(fact,tuple) or len(fact)!=2
                    or type(fact[0]) is not str or not 1 <= len(fact[0]) <= 80
                    or type(fact[1]) is not str or not 1 <= len(fact[1]) <= 600 for fact in typed)
                or sum(len((key+value).encode('utf-8')) for key,value in typed)>8192):
            raise ValueError('typed ticket review exceeds bounded complete presentation')
        return ((label,contract),)+tuple((label+': '+key,value) for key,value in typed)
    detail=json.dumps(request.arguments,sort_keys=True,separators=(',',':'),ensure_ascii=False)
    chunks = [detail[offset:offset + 600] for offset in range(0, len(detail), 600)]
    return tuple((
        label if len(chunks) == 1 else f'{label} part {part}/{len(chunks)}',
        (contract + ' ' if part == 1 else '') + chunk,
    ) for part, chunk in enumerate(chunks, 1))


@dataclass(frozen=True,slots=True)
class ExistingTeamsApprovalDelivery:
    """Reuse the existing configured gateway sender, never a second Teams client."""
    gateway_url: str
    token_file: Any
    bindings: Any
    sender_factory: Any = None
    clock: Callable[[],datetime] = lambda:datetime.now(timezone.utc)
    workflow_configuration: Any = None

    def deliver(self, request: ApprovalRequest) -> ApprovalDeliveryReceipt:
        from .playbook_autonomy_review import TeamsGatewayPlaybookApprovalSender
        factory=self.sender_factory or TeamsGatewayPlaybookApprovalSender
        configuration = ({"workflow_configuration": self.workflow_configuration}
                         if self.workflow_configuration is not None else {})
        sender=factory(gateway_url=self.gateway_url,token_file=self.token_file,
            bindings=self.bindings,owner_identity_ids=request.authorized_approver_ids,
            **configuration)
        message_ids=sender.send(request)
        if not message_ids or len(message_ids)!=len(request.authorized_approver_ids):
            raise RuntimeError('approval delivery did not confirm every selected recipient')
        # Bot Framework can accept a card send without returning a provider
        # message ID: accepted:<uuid> is synthetic, not a delivery witness.
        if (any(type(v) is not str or not v.strip() or v.startswith('accepted:')
                for v in message_ids) or len(set(message_ids))!=len(message_ids)):
            raise RuntimeError('approval provider message ID is unverified; delivery outcome unknown')
        return ApprovalDeliveryReceipt('microsoft_teams',','.join(message_ids),self.clock())


@dataclass(frozen=True,slots=True)
class UniversalPlanIssuer:
    handler: Any
    policy: Any
    authority: Any
    capabilities: Any
    bindings: Any
    delivery: Any
    clock: Callable[[],datetime] = lambda:datetime.now(timezone.utc)
    approval_id_factory: Callable[[],str] = lambda:'planapproval-'+uuid4().hex
    objective_enrollment: Any = None
    native_boundary: Any = None

    def submit_plan(self, *, requests: tuple[OrchestrationRequest,...], identity,
                    title: str, summary: str, production: bool,
                    ttl_seconds: int = 1800, reuse_intent: bool = False,
                    request_key: str | None = None) -> dict:
        """Issue a Teams approval for a request from a trusted human ingress.

        Request authentication is distinct from decision authentication. The
        Teams gateway and the MCP Entra verifier may supply requester evidence
        in-process. Neither this method nor a bearer-authenticated request can
        accept a decision, create a grant or resume execution. The original
        signed Teams card response remains mandatory in the callback handler.
        """
        if not 1 <= len(requests) <= 32:
            raise ValueError('approval plan requires one to 32 explicit steps')
        first = requests[0]
        assurance = getattr(identity, 'authentication_assurance', None)
        if assurance not in {'botframework-authenticated', 'entra-oauth-bearer'}:
            raise PermissionError('authenticated Microsoft requester required')
        tenant_id = getattr(identity, 'microsoft_tenant_id', None)
        object_id = getattr(identity, 'microsoft_object_id', None)
        if (type(tenant_id) is not str or not tenant_id.strip()
                or type(object_id) is not str or not object_id.strip()):
            raise PermissionError('authenticated Microsoft requester binding required')
        binding=self.bindings.find(microsoft_tenant_id=tenant_id,
                                   microsoft_object_id=object_id)
        if binding is None or binding.status!='active' or binding.jason_identity_id!=first.principal_id:
            raise PermissionError('requester does not match active Microsoft identity binding')
        if self.policy.is_registry_policy() or assurance == 'entra-oauth-bearer':
            record = self.authority.identities.get(first.principal_id)
            if (record is None or record.status != 'active' or record.identity_type != 'human'
                    or record.organization_id != first.organization_id
                    or any(r.requester_kind != 'human' or not self._client_binding_covers(binding,r)
                           for r in requests)):
                raise PermissionError('requester identity or client binding does not cover the reviewed plan')
        return self._submit_plan(
            requests=requests, title=title, summary=summary, production=production,
            ttl_seconds=ttl_seconds, tenant_id=tenant_id,
            authentication_assurance=assurance, reuse_intent=reuse_intent,
            request_key=request_key)

    def _client_binding_covers(self, binding, request) -> bool:
        if request.client_id == binding.client_id:
            return True
        # An unscoped human may select a client only where the trusted registry
        # explicitly supports that context. Selection never changes the binding
        # or grants authority: _submit_plan rechecks the exact client for each
        # step, and callback/continuation require fresh authority for that client.
        if (binding.client_id is not None or type(request.client_id) is not str
                or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}',request.client_id) is None):
            return False
        capability=self.capabilities.get_current(
            capability_name=request.capability_name,allow_pilot=True)
        return (getattr(capability,'client_isolation_required',False) is True
                and capability.metadata.get('client_context_selector') == 'jason_client_id')

    def submit_service_plan(self, *, requests: tuple[OrchestrationRequest,...],
                            principal, title: str, summary: str, production: bool,
                            ttl_seconds: int = 1800) -> dict:
        """Internal workload entry point; never impersonate a human requester.

        The existing AutonomousPrincipal identifies this trusted in-process
        caller, not business authority. Live JKD identity/grants and a versioned
        exact-request allowlist are independently required. This method is not
        exposed as an unauthenticated HTTP/MCP route and never approves a plan.
        """
        from autonomous_remediation.autonomous_principal import AutonomousPrincipal
        if (not isinstance(principal, AutonomousPrincipal)
                or principal.authentication_assurance != 'workload_identity'
                or not 1 <= len(requests) <= 32):
            raise PermissionError('registered workload identity required')
        record = self.authority.identities.get(principal.principal_id)
        if (record is None or record.identity_type != 'service'
                or record.status != 'active'
                or record.organization_id != principal.organization_id):
            raise PermissionError('workload identity is not active in this organization')
        policy = self.policy.for_organization(principal.organization_id)
        entry = self.policy.service_requester(principal.organization_id, principal.principal_id)
        if (not isinstance(entry, dict)
                or set(entry) != {'microsoft_tenant_id', 'maximum_plan_steps'}
                or type(entry['microsoft_tenant_id']) is not str
                or not 1 <= len(entry['microsoft_tenant_id']) <= 128
                or any(c.isspace() for c in entry['microsoft_tenant_id'])
                or type(entry['maximum_plan_steps']) is not int
                or not 1 <= entry['maximum_plan_steps'] <= 32
                or len(requests) > entry['maximum_plan_steps']
                or principal.principal_id in policy.get('disabled_principals', [])):
            raise PermissionError('workload is outside explicit service approval policy')
        for request in requests:
            if (request.requester_kind != 'service'
                    or request.principal_id != principal.principal_id
                    or request.organization_id != principal.organization_id
                    or request.permission_mode not in {'observe', 'execute'}):
                raise PermissionError('workload plan requester or permission mismatch')
            self.policy.assert_request_allowed(request, required=True)
        return self._submit_plan(
            requests=requests, title=title, summary=summary, production=production,
            ttl_seconds=ttl_seconds, tenant_id=entry['microsoft_tenant_id'],
            authentication_assurance=principal.authentication_assurance)

    def _submit_plan(self, *, requests: tuple[OrchestrationRequest,...],
                     tenant_id: str, authentication_assurance: str,
                     title: str, summary: str, production: bool,
                     ttl_seconds: int, reuse_intent: bool = False,
                     request_key: str | None = None) -> dict:
        if type(reuse_intent) is not bool or (request_key is not None and not reuse_intent):
            raise ValueError('request keys require retained request intake')
        if not 1<=len(requests)<=32:
            raise ValueError('approval plan requires one to 32 explicit steps')
        now=self.clock()
        if now.tzinfo is None or type(production) is not bool:
            raise ValueError('approval plan requires explicit production classification and aware time')
        if (not isinstance(title,str) or not 1<=len(title)<=180
                or not isinstance(summary,str) or not 1<=len(summary)<=1200):
            raise ValueError('bounded approval title and summary required')
        first=requests[0]
        policy=self.policy.for_organization(first.organization_id)
        policy_digest=self.policy.digest()
        if not policy['request_retention_allowed']:
            raise PermissionError('approval policy has not authorized request-material retention')
        if production and not policy['production_allowed']:
            raise PermissionError('production work is outside configured approval policy')
        if type(ttl_seconds) is not int or not 60<=ttl_seconds<=policy['max_ttl_seconds']:
            raise PermissionError('approval lifetime exceeds configured policy')
        pinned=[]
        eligible=None
        for request in requests:
            if request.principal_id!=first.principal_id or request.organization_id!=first.organization_id:
                raise PermissionError('approval plan cannot mix requesters or organizations')
            self.policy.assert_request_allowed(request)
            binding_token = self.policy.contract_binding(request)
            if binding_token is not None and request.permission_mode == 'execute' and not production:
                raise PermissionError('registered mutation cannot be classified as nonproduction')
            cap=self.capabilities.get_current(capability_name=request.capability_name,allow_pilot=True)
            if cap.lifecycle_status not in {CapabilityLifecycle.ACTIVE,CapabilityLifecycle.PILOT}:
                raise PermissionError('approval plan capability is not executable')
            if request.capability_version is not None and request.capability_version!=cap.version:
                raise PermissionError('approval proposal uses stale capability version')
            if request.requested_mode not in cap.permitted_execution_modes:
                raise PermissionError('execution strategy is outside registered capability contract')
            risk=cap.risk_level.value
            if risk not in _RISK or _RISK[risk]>policy['max_risk']:
                raise PermissionError('registered capability risk exceeds approval policy')
            decision=self.authority.evaluate(AuthorityRequest(
                request_id=request.execution_id,correlation_id=request.correlation_id,
                principal_id=request.principal_id,organization_id=request.organization_id,
                client_id=request.client_id,capability=request.capability_name,
                requested_mode=PermissionMode(request.permission_mode),
                authentication_assurance=authentication_assurance))
            if decision.outcome not in {AuthorityOutcome.ALLOWED,AuthorityOutcome.APPROVAL_REQUIRED}:
                raise PermissionError('requester lacks authority for reviewed plan step')
            # Explicit versioned retention policy allows the minimum reviewed material;
            # request_material rejects embedded credentials rather than retaining them.
            if any(p.startswith(REQUESTER_ORIGIN_PREFIX) for p in request.policy_ids):
                raise PermissionError('request cannot supply its own approval requester origin')
            policy_ids = (*request.policy_ids, binding_token) if binding_token else request.policy_ids
            if authentication_assurance == 'entra-oauth-bearer':
                policy_ids += (REQUESTER_ORIGIN_PREFIX + authentication_assurance,)
            normalized=replace(request,capability_version=cap.version,risk=risk,
                authority_allowed=False,approval_present=False,authority_context_id=None,approval_id=None,
                allow_pilot_capability=cap.lifecycle_status is CapabilityLifecycle.PILOT,
                allow_pilot_provider=cap.lifecycle_status is CapabilityLifecycle.PILOT,
                data_handling=replace(request.data_handling,retention_allowed=True),
                policy_ids=policy_ids,
                idempotency_key=(request.idempotency_key or ('plan-'+request.execution_id)
                                 if cap.idempotency_key_required else request.idempotency_key))
            request_material(normalized)
            pinned.append(normalized)
            candidates=set(self.policy.candidates(organization_id=request.organization_id,
                capability=request.capability_name,requester_id=request.principal_id,
                requested_mode=request.permission_mode))
            candidates={actor for actor in candidates if self.handler.service.teams_flow.approval_service.authority.can_approve(
                approver_identity_id=actor,organization_id=request.organization_id,client_id=request.client_id,
                capability=request.capability_name,requested_mode=request.permission_mode)}
            eligible=candidates if eligible is None else eligible & candidates
        if not eligible:
            raise PermissionError('no configured approver has current authority for every plan step')
        # Resolve every recipient before creating/sending anything: no cross-tenant
        # routing based on an email string or a client-editable card field.
        for actor in eligible:
            recipient=self.bindings.find_active_by_jason_identity(jason_identity_id=actor)
            if recipient is None or recipient.status!='active' or recipient.microsoft_tenant_id!=tenant_id:
                raise PermissionError('approver delivery binding is unavailable or outside request tenant')
            if self.policy.is_registry_policy() and recipient.client_id is not None and any(
                    r.client_id != recipient.client_id for r in pinned):
                raise PermissionError('approver delivery binding is outside reviewed client scope')
        pinned=tuple(pinned)
        from .native_approval_boundary import requires_native_enrollment
        native = requires_native_enrollment(pinned, self.capabilities)
        if native and (self.native_boundary is None or self.objective_enrollment is not None):
            raise PermissionError("native approval enrollment is not installed")
        enrollment = self.native_boundary if native else self.objective_enrollment
        delivery = self.native_boundary if native else self.delivery
        first=pinned[0]
        review_facts=tuple(fact for index,request in enumerate(pinned,1)
                           for fact in _step_review_facts(request,index))
        if (len(review_facts) > 32 or
                sum(len((label+value).encode('utf-8')) for label,value in review_facts) > 32 * 600):
            raise ValueError('reviewed step parameters exceed total card review bound; attach an approved immutable evidence artifact')
        if self.policy.digest()!=policy_digest:
            raise PermissionError('approval policy changed during plan issuance')
        if reuse_intent:
            if native or self.objective_enrollment is not None or len(pinned) != 1 or first.requester_kind != 'human':
                raise PermissionError('retained ordinary intake requires one human action')
            # All retained/card material was validated before claiming the first send.
            from orchestrator.governed_execution_ledger import intent_fingerprint
            intent = intent_fingerprint(principal_id=first.principal_id,
                organization_id=first.organization_id,client_id=first.client_id,
                capability_name=first.capability_name,arguments=first.arguments)
            intent = hashlib.sha256((first.permission_mode+'|'+intent).encode()).hexdigest()
            material=request_material(first)
            for transient in ('execution_id','correlation_id','idempotency_key'):
                material.pop(transient)
            review=hashlib.sha256(json.dumps(dict(request=material,policy_digest=policy_digest,
                title=title,summary=summary,production=production,ttl_seconds=ttl_seconds),
                sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            namespace=hashlib.sha256(json.dumps([first.principal_id,first.organization_id,first.client_id],
                separators=(',',':')).encode()).hexdigest()
            approval_id,issued,created=self.handler.requests.reserve_request_intent(
                intent_fingerprint=intent,review_fingerprint=review,requester_namespace=namespace,
                request_key=request_key,now=now,prior_request=first,ttl_seconds=ttl_seconds,
                no_execution_claims=lambda prior:not self.handler.plan_runner.execution_ledger.has_plan_claims(prior),
                retained_review_matches=lambda prior:self._retained_review_matches(prior,review),
                terminal_check=lambda prior:self._request_terminal_proof(prior,now=now),
                new_request_check=lambda:self.handler.plan_runner.execution_ledger.assert_legacy_intent_settled(
                    first,explicit_new_operation=request_key is not None))
            if not created:
                return self._retained_request_result(approval_id,now=now)
            now=issued
            first=replace(first,execution_id=approval_id+'-0',correlation_id=approval_id,
                idempotency_key='plan-'+approval_id+'-0' if first.idempotency_key else None)
            pinned=(first,)
        else:
            approval_id=self.approval_id_factory()
        if not approval_id.startswith('planapproval-') or len(approval_id)>256:
            raise ValueError('bounded universal approval identifier required')
        scope=ApprovedPlanScope('plan-'+approval_id,first.organization_id,policy_digest,
            frozenset(r.capability_name for r in pinned),
            frozenset(r.client_id for r in pinned if r.client_id is not None),
            max(_RISK[r.risk] for r in pinned),production,now+timedelta(seconds=ttl_seconds))
        fingerprint=plan_fingerprint(pinned,scope)
        proposal=ServerOwnedPlanProposal(approval_id,first.organization_id,first.client_id,
            first.principal_id,first.capability_name,fingerprint,scope)
        # Evidence on the card describes exact reviewed parameters, bounded/redacted
        # before retention. No capability selection or target parameters come back in
        # the approval response; the original server-owned manifest is authoritative.
        facts=[('Plan fingerprint',fingerprint),('Steps',str(len(pinned))),
               ('Highest risk',max(pinned,key=lambda r:_RISK[r.risk]).risk),
               ('Production','Yes' if production else 'No')]
        facts.extend(review_facts)
        # Match the reviewed protected-release V2 lane: every universal plan
        # approval binds its Teams click to an unguessable, one-use issued card.
        # Callback verification is independently enforced before any grant.
        card_challenge = secrets.token_hex(24)
        pending=ApprovalRequest(approval_id,first.execution_id,first.correlation_id,
            first.organization_id,first.client_id,first.principal_id,first.capability_name,
            first.permission_mode,now,scope.expires_at,tuple(sorted(eligible)),
            presentation=ApprovalPresentation(title,summary,tuple(facts)),
            metadata={
                'plan_fingerprint':fingerprint,'plan_id':scope.plan_id,
                'policy_digest':scope.policy_digest,
                'requester_authentication_assurance':authentication_assurance,
                'card_instance_challenge':card_challenge,
                'card_instance_challenge_sha256':hashlib.sha256(
                    card_challenge.encode('ascii')).hexdigest(),
            })
        if enrollment is not None:
            # The installed privileged consumer seals exact candidate material
            # before a human is asked to approve. It supplies only its card nonce;
            # no decision or execution authority is returned by staging.
            enrolled = enrollment.stage(
                proposal=proposal, requests=pinned, pending=pending)
            challenge = enrolled.get("card_instance_challenge")
            if (enrolled.get("approval_id") != approval_id
                    or enrolled.get("plan_fingerprint") != fingerprint
                    or type(challenge) is not str
                    or len(challenge) != 48
                    or any(c not in "0123456789abcdef" for c in challenge)):
                raise PermissionError("Root enrollment changed the reviewed objective")
            pending = replace(pending, metadata=dict(pending.metadata,
                card_instance_challenge=challenge,
                card_instance_challenge_sha256=hashlib.sha256(challenge.encode("ascii")).hexdigest()))
        if reuse_intent and self.clock() >= scope.expires_at:
            self.handler.requests.record_progress(approval_id,state='blocked',now=self.clock(),
                reason_code='request_expired_before_delivery')
            return self._retained_request_result(approval_id,now=self.clock())
        # Competing issuers can both finish staging. Only an exact immutable
        # duplicate is recoverable. Other database errors must still propagate.
        try:
            self.handler.requests.store(proposal,pinned,now=now)
        except sqlite3.IntegrityError as exc:
            if enrollment is None or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            self.handler.requests.verify_proposal(proposal)
        try:
            self.handler.proposals.store(proposal)
        except sqlite3.IntegrityError as exc:
            if enrollment is None or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            if self.handler.proposals.require(approval_id) != proposal:
                raise PermissionError("retained objective proposal changed during recovery") from exc
        existing = self.handler.service.teams_flow.approval_service.repository.get(approval_id)
        if enrollment is not None and existing is not None:
            # A pending row exists before any delivery call. Its presence means
            # a send may already have happened; never resend after restart.
            return {"approval_id": approval_id, "status": existing.status.value,
                    "reissued": False, "plan_fingerprint": fingerprint}
        if native:
            if not self.handler.requests.record_progress(
                    approval_id,state='awaiting_approval',now=now,only_if_absent=True):
                return self._retained_request_result(approval_id,now=enrollment.clock())
        else:
            self.handler.requests.record_progress(approval_id,state='awaiting_approval',now=now)
        coordinator=ApprovalRequestDeliveryCoordinator(self.handler.service.teams_flow.approval_service,
            self.handler.service.teams_flow.audit,delivery)
        try:
            if reuse_intent and self.clock() >= scope.expires_at:
                self.handler.requests.record_progress(approval_id,state='blocked',now=self.clock(),
                    reason_code='request_expired_before_delivery')
                return self._retained_request_result(approval_id,now=self.clock())
            # An original issuance timestamp pins the deadline, never the delivery clock.
            receipt=coordinator.create_and_deliver(pending,now=enrollment.clock() if native else now)
            if enrollment is not None:
                enrollment.record_delivery(
                    approval_id=approval_id, receipt=receipt)
        except Exception as exc:
            # A partial/unknown delivery is observable and not automatically resent.
            # A valid delivered card can still be decided safely; callback revalidates.
            self.handler.requests.record_progress(approval_id,state='blocked',now=self.clock(),
                reason_code='approval_delivery_'+type(exc).__name__)
            if reuse_intent:
                return self._retained_request_result(approval_id,now=self.clock())
            raise
        return {'approval_id':approval_id,'status':'awaiting_approval','delivered':True,
                'delivery_reference':receipt.channel_reference_id,'plan_fingerprint':fingerprint}

    def _retained_request_result(self, approval_id, *, now):
        progress=self.handler.requests.progress(approval_id)
        pending=self.handler.service.teams_flow.approval_service.repository.get(approval_id)
        state=progress['state'] if progress else 'blocked'
        reason=progress.get('reason_code') if progress else 'request_submission_incomplete'
        if reason == 'request_expired_before_delivery':
            state='expired'
        if pending is not None:
            if pending.status.value in {'denied','expired','cancelled','changes_requested'}:
                state=pending.status.value
            elif state in {'awaiting_approval','blocked'} and pending.status.value == 'pending' and now >= pending.expires_at:
                state='expired'
        return dict(approval_id=approval_id,status=state,retained=True,reissued=False,
                    reason_code=reason,executed=False)

    def _retained_review_matches(self, approval_id, review_fingerprint):
        """Adopt only the exact previously presented review, never a stale version."""
        try:
            payload=self.handler.requests._payload(approval_id)
            proposal=self.handler.proposals.require(approval_id)
            pending=self.handler.service.teams_flow.approval_service.repository.get(approval_id)
            digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            if (pending is None or pending.presentation is None or len(payload['requests'])!=1
                    or digest!=proposal.plan_fingerprint or payload['scope']!=scope_material(proposal.scope)
                    or pending.metadata.get('plan_fingerprint')!=digest
                    or pending.expires_at!=proposal.scope.expires_at):
                return False
            material=dict(payload['requests'][0])
            for transient in ('execution_id','correlation_id','idempotency_key'):
                material.pop(transient)
            seconds=(pending.expires_at-pending.requested_at).total_seconds()
            if seconds!=int(seconds):
                return False
            retained=hashlib.sha256(json.dumps(dict(request=material,
                policy_digest=proposal.scope.policy_digest,title=pending.presentation.title,
                summary=pending.presentation.summary,production=proposal.scope.production_allowed,
                ttl_seconds=int(seconds)),sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            return retained==review_fingerprint
        except (KeyError,LookupError,PermissionError,TypeError,ValueError):
            return False

    def _request_terminal_proof(self, approval_id, *, now):
        """Historical evidence admits a new request, never approves its action.

        This runs under the canonical intake lock. Old policy/expiry is retained
        for proof only; the new request has already passed current live gates.
        """
        try:
            repository=self.handler.service.teams_flow.approval_service.repository
            pending=repository.get(approval_id)
            proposal=self.handler.proposals.require(approval_id)
            payload=self.handler.requests._payload(approval_id)
            digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),
                allow_nan=False).encode()).hexdigest()
            steps=payload['requests']
            if (pending is None or not steps or digest != proposal.plan_fingerprint
                    or payload['scope'] != scope_material(proposal.scope)
                    or pending.metadata.get('plan_fingerprint') != digest
                    or pending.expires_at != proposal.scope.expires_at):
                return False
            progress=self.handler.requests.progress(approval_id) or {}
            accepted=repository.accepted_decision(approval_id)
            results=[self.handler.requests.step_result(approval_id,s['execution_id']) for s in steps]
            if accepted is not None:
                if not accepted.authentication_evidence_hash:
                    return False
                from orchestrator.approval_audit import ApprovalAuditEventType, ApprovalAuditRecorder
                events=self.handler.service.teams_flow.audit.sink.list_for_approval(
                    approval_id=approval_id,organization_id=proposal.organization_id)
                if (accepted.channel != 'microsoft_teams' or not ApprovalAuditRecorder.verify_chain(events)
                        or not any(e.event_type is ApprovalAuditEventType.RESPONSE_AUTHENTICATED
                            and e.request_id == accepted.request_id
                            and e.metadata.get('authentication_evidence_hash') == accepted.authentication_evidence_hash
                            for e in events)
                        or not any(e.event_type is ApprovalAuditEventType.RESPONSE_ACTOR_BOUND
                            and e.request_id == accepted.request_id and e.actor_identity_id == accepted.decided_by
                            and e.channel_reference_id == accepted.channel_response_id
                            and e.metadata.get('authentication_evidence_hash') == accepted.authentication_evidence_hash
                            for e in events)):
                    return False
                signed=self.handler.requests.transport_evidence(accepted.authentication_evidence_hash)
                verifier=replace(self.handler.service.teams_flow.token_verifier,clock=lambda:accepted.decided_at)
                token=json.dumps(signed,sort_keys=True,separators=(',',':'))
                _,parsed=verifier.parse(token)
                principal=verifier.verify(token)
                interaction=parsed.approval_submit
                expected_decision={'approved':'approve','denied':'deny'}.get(accepted.status)
                if (principal.authentication_evidence_hash != accepted.authentication_evidence_hash
                        or interaction.approval_id != approval_id or interaction.decision != expected_decision
                        or interaction.channel_response_id != accepted.channel_response_id):
                    return False
                if accepted.status == 'denied':
                    return (progress.get('state') not in {'running','approved','indeterminate','completed'}
                            and not any(results) and not self.handler.plan_runner.execution_ledger.has_plan_claims(approval_id))
                if (accepted.status != 'approved' or progress.get('state') != 'completed'
                        or not all(r is not None and r.get('execution_id') == step['execution_id']
                            and r.get('status') == 'succeeded' and r.get('stage') == 'completed'
                            for r,step in zip(results,steps))):
                    return False
                # The compact plan receipt alone cannot prove a provider outcome.
                # Read the exact durable child result without executing or extending it.
                from orchestrator.teams_plan_request_repository import _restore
                for material in steps:
                    original=_restore(material)
                    child='planstep-'+hashlib.sha256((approval_id+'|'+original.execution_id+'|'+digest).encode()).hexdigest()
                    ledger=self.handler.plan_runner.execution_ledger
                    evidence=ledger.evidence(child)
                    if evidence is None:
                        return False
                    completed=replace(original,approval_id=child,idempotency_key=evidence['idempotency_key'])
                    ledger.completed_plan_result(completed,parent_approval_id=approval_id,plan_fingerprint=digest)
                return True
            unstarted=(progress.get('state') in {None,'awaiting_approval'} or
                (progress.get('state') == 'blocked' and
                 str(progress.get('reason_code','')).startswith('approval_delivery_')))
            return (pending.status.value in {'pending','expired'} and now >= pending.expires_at
                    and unstarted and not any(results)
                    and not self.handler.plan_runner.execution_ledger.has_plan_claims(approval_id))
        except (KeyError,LookupError,PermissionError,TypeError,ValueError):
            return False
