"""Persisted plan continuation using existing JKD and Central Orchestrator gates.

No free-running agent or parallel release manager is introduced. This maintenance
port runs in Jason's existing isolated maintenance process. Scheduling state is
not authority: the atomic human decision, immutable manifest, live grants, and
plan ledger are independently checked before each exact step.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import json
import sqlite3
from typing import Any, Callable, Mapping

from orchestrator.approval_audit import ApprovalAuditEventType, ApprovalAuditRecorder
from orchestrator.approval_plan_scope import ProposedPlanStep
from orchestrator.teams_approval_flow import TeamsApprovalFlowResult
from orchestrator.teams_plan_grant_bridge import record_verified_teams_plan_grant
from .ticket_work_closeout import is_ticket_work_mutation

logger = logging.getLogger(__name__)
_RISK = {'low':0,'medium':1,'high':2,'critical':3}


@dataclass(frozen=True, slots=True)
class HistoricalReadOnlyReceipt:
    """A typed action verifier's proof for an original consumed plan step.

    The verifier must independently establish the original signed decision,
    exact operation audit and result. This object cannot authorize execution.
    """
    parent_approval_id: str
    child_approval_id: str
    execution_id: str
    plan_fingerprint: str
    execution_plan_fingerprint: str
    output: Mapping[str, Any]


@dataclass
class UniversalPlanContinuationMaintenance:
    service: Any
    proposals: Any
    requests: Any
    continuation: Any
    policy: Any
    execution_ledger: Any
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    interval_seconds: int = 5
    indeterminate_readback: Callable | None = None
    native_handoff_recovery: Callable | None = None
    native_plan_selector: Callable | None = None
    historical_native_receipt: Callable | None = None
    readonly_recovery_selector: Callable | None = None
    historical_readonly_receipt: Callable | None = None

    ticket_closeout: Any | None = None
    _next_due: datetime | None = field(default=None,init=False)

    def tick(self) -> bool:
        now=self.clock()
        if self._next_due is not None and now < self._next_due:
            return False
        self._next_due=now+timedelta(seconds=self.interval_seconds)
        if self.native_handoff_recovery is not None:
            self.native_handoff_recovery()
        for approval_id in self.requests.candidate_ids(limit=32):
            self.process(approval_id)
            return True  # One bounded plan per maintenance iteration.
        if self.ticket_closeout is not None:
            for approval_id in self.requests.candidate_ids(limit=32, include_indeterminate=True):
                progress = self.requests.progress(approval_id)
                if (progress and progress["state"] == "indeterminate"
                        and str(progress.get("reason_code") or "").startswith("ticket_closeout_")
                        and now >= datetime.fromisoformat(progress["updated_at"]) + timedelta(seconds=15)):
                    # The historical path below requires a successful canonical
                    # provider result. This retry cannot dispatch another action.
                    try:
                        proposal = self.proposals.require(approval_id)
                        ready = any(is_ticket_work_mutation(step) and self.ticket_closeout.completed_request(step,
                            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint) is not None
                            for step in self.requests.steps(approval_id))
                    except (PermissionError, LookupError, ValueError):
                        continue
                    if ready:
                        self.process(approval_id)
                        return True
        native_reader = self.native_plan_selector is not None and self.historical_native_receipt is not None
        readonly_reader = self.readonly_recovery_selector is not None and self.historical_readonly_receipt is not None
        if native_reader or readonly_reader:
            # Only explicitly registered typed receipt readers may revisit an
            # uncertain step. No ordinary provider retry is enabled here.
            for approval_id in self.requests.candidate_ids(limit=32,include_indeterminate=True):
                progress=self.requests.progress(approval_id)
                if (not progress or progress["state"]!="indeterminate"
                        or now<datetime.fromisoformat(progress["updated_at"])+timedelta(seconds=15)):
                    continue
                # Root's separately authenticated first-trust installer owns
                # an already claimed independent handoff. Do not wake its
                # watched executor with repeated receipt/readback/execute
                # packets while that signed, bounded handoff may still run.
                # Once expired, the historical receipt path may reconcile a
                # verified result; it cannot renew or execute the expired plan.
                if progress.get("reason_code") == "native_independent_handoff_pending":
                    try:
                        if now < self.proposals.require(approval_id).scope.expires_at:
                            continue
                    except (PermissionError, LookupError, ValueError):
                        continue
                try:
                    steps=self.requests.steps(approval_id)
                    recoverable=(native_reader and self.native_plan_selector(steps) is True
                                 or readonly_reader and self.readonly_recovery_selector(steps) is True)
                except (PermissionError,LookupError,ValueError): continue
                if recoverable:
                    self.process(approval_id)
                    return True
        return False

    def _progress(self, approval_id, state, *, completed=0, execution_id=None, reason=None):
        ticket_error = False
        if state in ("blocked", "indeterminate") and execution_id and self.ticket_closeout is not None:
            try:
                ticket_error = any(step.execution_id == execution_id and is_ticket_work_mutation(step)
                                   for step in self.requests.steps(approval_id))
            except (PermissionError, LookupError, ValueError):
                pass
        if ticket_error and state == "indeterminate" and not str(reason or "").startswith("ticket_closeout_"):
            reason = "ticket_closeout_" + str(reason or "pending")
        # A losing same-ticket worker may finish its error path after another
        # worker's verified closeout. Only this local race preserves completion.
        self.requests.record_progress(approval_id,state=state,now=self.clock(),
            completed_steps=completed,current_execution_id=execution_id,reason_code=reason,
            preserve_completed=ticket_error)
        logger.info('UNIVERSAL_PLAN state=%s approval_id=%s completed_steps=%s execution_id=%s reason=%s',
                    state,approval_id,completed,execution_id,reason)

    def _require_policy(self, proposal, accepted, steps):
        policy=self.policy.for_organization(proposal.organization_id)
        if (not policy['request_retention_allowed'] or proposal.scope.max_risk > policy['max_risk']
                or (proposal.scope.production_allowed and not policy['production_allowed'])):
            raise PermissionError('reviewed plan exceeds configured approval policy')
        pending=self.service.teams_flow.approval_service.repository.get(proposal.approval_id)
        if (pending is None or proposal.scope.expires_at > pending.requested_at+timedelta(seconds=policy['max_ttl_seconds'])
                or self.clock() >= accepted.expires_at or self.clock() >= proposal.scope.expires_at):
            raise PermissionError('plan approval expired or exceeds configured lifetime')
        if accepted.decided_by == proposal.requester_id:
            # Recheck the explicitly configured, human Owner-only exception
            # on every continuation and recovery. Signed Teams evidence and
            # the exact registered capability remain mandatory.
            if (not self.policy.is_registry_policy() or len(steps) != 1
                    or steps[0].requester_kind != 'human'
                    or steps[0].permission_mode != 'execute'
                    or accepted.decided_by not in self.policy.candidates(
                        organization_id=steps[0].organization_id,
                        capability=steps[0].capability_name,
                        requester_id=steps[0].principal_id,
                        requested_mode=steps[0].permission_mode)):
                raise PermissionError('requester cannot approve their own plan')
        checker=self.service.teams_flow.approval_service.authority
        for step in steps:
            self.policy.assert_request_allowed(step, required=step.requester_kind == 'service', pinned=True)
            if not checker.can_approve(approver_identity_id=accepted.decided_by,
                    organization_id=step.organization_id,client_id=step.client_id,
                    capability=step.capability_name,requested_mode=step.permission_mode):
                raise PermissionError('plan approver authority was revoked or does not cover every step')

    def _require_or_recover_grant(self, proposal, accepted, first):
        ledger=self.service.ledger
        receipt=ledger.decision_receipt(proposal.approval_id)
        if receipt is None:
            # Crash recovery consumes a persisted, validated atomic decision, not a
            # new synthetic approval. Every live authority check still runs.
            resumed=self.service.teams_flow.resume_bridge.resume(
                original_request=first,accepted=accepted,
                authentication_assurance='botframework-authenticated')
            self.service.teams_flow._record(
                event_type=ApprovalAuditEventType.JKD_REAUTHORIZED,
                approval_id=accepted.approval_id,original_request=first,occurred_at=self.clock(),
                actor_identity_id=accepted.decided_by,channel=accepted.channel,
                channel_reference_id=accepted.channel_response_id,
                authority_context_id=resumed.authority_context_id,
                metadata={'recovery_source':'atomic_decision_receipt'})
            try:
                record_verified_teams_plan_grant(result=TeamsApprovalFlowResult(accepted,resumed),
                    proposal=proposal,ledger=ledger,decided_at=accepted.decided_at)
            except sqlite3.IntegrityError:
                pass  # A concurrent identical recovery must still pass the comparison below.
            receipt=ledger.decision_receipt(proposal.approval_id)
        if (receipt is None or receipt['revoked_at'] is not None
                or receipt['plan_id'] != proposal.scope.plan_id
                or receipt['approver_identity_id'] != accepted.decided_by
                or receipt['plan_fingerprint'] != proposal.plan_fingerprint
                or datetime.fromisoformat(receipt['decided_at']) != accepted.decided_at):
            raise PermissionError('plan decision ledger does not match the persisted human decision')

    def process(self, approval_id: str) -> None:
        stage='decision_validation'
        completed=0
        current_execution_id=None
        steps=()
        proposal=None
        try:
            accepted=self.service.teams_flow.approval_service.repository.accepted_decision(approval_id)
            if accepted is None:
                raise PermissionError('no atomic approval decision receipt')
            if accepted.status != 'approved':
                self._progress(approval_id,'denied',reason=accepted.status)
                return
            proposal=self.proposals.require(approval_id)
            # Recovery must retain the original authenticated evidence chain; a
            # terminal status or a forged scheduling row is never authorization.
            events=self.service.teams_flow.audit.sink.list_for_approval(
                approval_id=approval_id,organization_id=proposal.organization_id)
            if (accepted.channel != 'microsoft_teams' or not accepted.authentication_evidence_hash
                    or not ApprovalAuditRecorder.verify_chain(events)
                    or not any(e.event_type is ApprovalAuditEventType.RESPONSE_AUTHENTICATED
                        and e.request_id==accepted.request_id
                        and e.metadata.get('authentication_evidence_hash')==accepted.authentication_evidence_hash
                        and e.metadata.get('authentication_assurance')=='botframework-authenticated'
                        for e in events)
                    or not any(e.event_type is ApprovalAuditEventType.RESPONSE_ACTOR_BOUND
                        and e.request_id==accepted.request_id and e.actor_identity_id==accepted.decided_by
                        and e.channel_reference_id==accepted.channel_response_id
                        and e.metadata.get('authentication_evidence_hash')==accepted.authentication_evidence_hash
                        for e in events)):
                raise PermissionError('atomic decision lacks matching verified Teams audit evidence')
            signed=self.requests.transport_evidence(accepted.authentication_evidence_hash)
            # Evaluate original transport freshness at the persisted decision time,
            # while current plan expiry/revocation/identity are separately rechecked.
            verifier=replace(self.service.teams_flow.token_verifier,clock=lambda:accepted.decided_at)
            token=json.dumps(signed,sort_keys=True,separators=(',',':'))
            _,parsed=verifier.parse(token)
            principal=verifier.verify(token)
            interaction=parsed.approval_submit
            if (principal.authentication_evidence_hash!=accepted.authentication_evidence_hash
                    or interaction.approval_id!=approval_id or interaction.decision!='approve'
                    or interaction.channel_response_id!=accepted.channel_response_id):
                raise PermissionError('persisted signature does not prove this human approval')
            actor=self.service.teams_flow.ingress.accept_verified_interaction(
                principal=principal,payload={'approval_id':approval_id,'decision':'approve',
                    'organization_id':proposal.organization_id,'channel_response_id':accepted.channel_response_id},
                decided_at=accepted.decided_at)
            if actor.approver_identity_id!=accepted.decided_by:
                raise PermissionError('persisted Teams approver binding changed')
            self.requests.verify_proposal(proposal)
            steps=self.requests.steps(approval_id)
            if (self.native_plan_selector is not None and self.historical_native_receipt is not None
                    and self.native_plan_selector(steps)):
                # Recover already consumed effects even if their original
                # execution deadline passed while Runtime was replaced. This
                # port cannot execute, reserve, extend or reissue an approval.
                stage="native_readback"
                for original in steps:
                    current_execution_id=original.execution_id
                    prior=self.requests.step_result(approval_id,current_execution_id)
                    if prior is not None and prior["status"]=="succeeded":
                        completed+=1
                        continue
                    if prior is not None and prior["status"]!="failed":
                        break
                    child_id="planstep-"+hashlib.sha256(
                        (approval_id+"|"+original.execution_id+"|"+proposal.plan_fingerprint).encode()).hexdigest()
                    evidence=self.execution_ledger.evidence(child_id)
                    if not evidence or (evidence.get("state") not in ("consumed","succeeded")
                            and not (evidence.get("state")=="failed" and
                                     evidence.get("failure_reason") in ("native_expired_verified_not_started","native_verified_rolled_back"))):
                        break
                    historical=replace(original,approval_id=child_id,idempotency_key=evidence["idempotency_key"])
                    output=self.historical_native_receipt(historical)
                    if output is not None and output.get("status") in ("verified_not_started","verified_rolled_back"):
                        result=self.execution_ledger.reconcile_consumed_no_effect(historical,output=output,
                            parent_approval_id=approval_id,plan_fingerprint=proposal.plan_fingerprint)
                        if prior is None:
                            self.requests.record_step_result(approval_id,result,now=self.clock())
                        self._progress(approval_id,"blocked",completed=completed,
                            execution_id=current_execution_id,reason=("native_verified_rolled_back" if output["status"]=="verified_rolled_back" else "native_expired_verified_not_started"))
                        return
                    if prior is not None:
                        break
                    if output is None:
                        if self.clock()>=min(accepted.expires_at,proposal.scope.expires_at):
                            self._progress(approval_id,"indeterminate",completed=completed,
                                execution_id=current_execution_id,reason="native_verified_receipt_pending")
                            return
                        break
                    self.execution_ledger.reconcile_consumed_success(historical,output=output)
                    result=self.execution_ledger.completed_plan_result(historical,
                        parent_approval_id=approval_id,plan_fingerprint=proposal.plan_fingerprint)
                    if dict(result.output)!=dict(output):
                        raise PermissionError("native verified receipt disagrees with canonical completion")
                    self.requests.record_step_result(approval_id,result,now=self.clock())
                    completed+=1
                if completed==len(steps):
                    self._progress(approval_id,"completed",completed=completed)
                    return
                completed=0
                stage="decision_validation"
            if (self.readonly_recovery_selector is not None and self.historical_readonly_receipt is not None
                    and self.readonly_recovery_selector(steps) is True):
                # This port may settle an original effect after expiry, but
                # cannot reserve, execute, renew or manufacture a decision.
                stage="historical_readback"
                for original in steps:
                    current_execution_id=original.execution_id
                    prior=self.requests.step_result(approval_id,current_execution_id)
                    if prior is not None:
                        if prior["status"] != "succeeded":
                            break
                        completed+=1
                        continue
                    child_id="planstep-"+hashlib.sha256(
                        (approval_id+"|"+original.execution_id+"|"+proposal.plan_fingerprint).encode()).hexdigest()
                    evidence=self.execution_ledger.evidence(child_id)
                    if not evidence or evidence.get("state") not in ("consumed","succeeded"):
                        break
                    if (evidence.get("parent_approval_id") != approval_id
                            or evidence.get("approved_plan_fingerprint") != proposal.plan_fingerprint
                            or evidence.get("request_id") != original.execution_id
                            or evidence.get("execution_id") != original.execution_id
                            or not evidence.get("execution_plan_fingerprint")
                            or not evidence.get("idempotency_key")):
                        raise PermissionError("historical read-only claim does not bind this exact plan step")
                    historical=replace(original,approval_id=child_id,idempotency_key=evidence["idempotency_key"])
                    if evidence["state"] == "consumed":
                        receipt=self.historical_readonly_receipt(historical)
                        if receipt is None:
                            self._progress(approval_id,"indeterminate",completed=completed,
                                execution_id=current_execution_id,reason="historical_verified_receipt_pending")
                            return
                        if (type(receipt) is not HistoricalReadOnlyReceipt
                                or receipt.parent_approval_id != approval_id
                                or receipt.child_approval_id != child_id
                                or receipt.execution_id != original.execution_id
                                or receipt.plan_fingerprint != proposal.plan_fingerprint
                                or receipt.execution_plan_fingerprint != evidence["execution_plan_fingerprint"]
                                or not isinstance(receipt.output,Mapping)
                                or receipt.output.get("status") != "verified"
                                or receipt.output.get("approval_id") != approval_id
                                or receipt.output.get("execution_id") != original.execution_id):
                            raise PermissionError("historical read-only receipt changed its exact execution binding")
                        output=dict(receipt.output)
                        self.execution_ledger.reconcile_consumed_success(historical,output=output)
                    result=self.execution_ledger.completed_plan_result(historical,
                        parent_approval_id=approval_id,plan_fingerprint=proposal.plan_fingerprint)
                    if evidence["state"] == "consumed" and dict(result.output) != output:
                        raise PermissionError("historical read-only receipt disagrees with canonical completion")
                    self.requests.record_step_result(approval_id,result,now=self.clock())
                    completed+=1
                if completed==len(steps):
                    self._progress(approval_id,"completed",completed=completed)
                    return
                completed=0
                stage="decision_validation"

            if self.ticket_closeout is not None and any(is_ticket_work_mutation(r) for r in steps):
                # Finishing already verified local effects is historical recovery,
                # not authority to dispatch an expired or unknown provider action.
                stage = "ticket_closeout"
                for original in steps:
                    current_execution_id = original.execution_id
                    prior = self.requests.step_result(approval_id, current_execution_id)
                    if not is_ticket_work_mutation(original):
                        if prior is None or prior["status"] != "succeeded":
                            break
                    else:
                        historical = self.ticket_closeout.completed_request(original,
                            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
                        if historical is None:
                            break
                        if prior is not None and prior["status"] != "succeeded":
                            raise PermissionError("ticket closeout conflicts with prior failed step")
                        result = self.ticket_closeout.finish(historical,
                            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
                        self.requests.record_step_result(approval_id, result, now=self.clock())
                    completed += 1
                if completed == len(steps):
                    self._progress(approval_id, "completed", completed=completed)
                    return
                completed = 0
                stage = "decision_validation"
            self._require_policy(proposal,accepted,steps)
            self._require_or_recover_grant(proposal,accepted,steps[0])
            for original in steps:
                current_execution_id=original.execution_id
                prior=self.requests.step_result(approval_id,current_execution_id)
                if prior is not None:
                    if prior['status'] != 'succeeded':
                        self._progress(approval_id,'blocked',completed=completed,
                            execution_id=current_execution_id,reason='prior_step_not_successful')
                        return
                    if is_ticket_work_mutation(original):
                        stage = "ticket_closeout"
                        self._finish_ticket(original, approval_id, proposal)
                    completed+=1
                    continue
                stage='step_reauthorization'
                # Current policy and actor authority are rechecked between steps.
                self.requests.verify_proposal(proposal)
                self._require_policy(proposal,accepted,(original,))
                scope=proposal.scope
                self.service.ledger.require_grant(
                    ProposedPlanStep(scope.plan_id,original.organization_id,scope.policy_digest,
                        original.capability_name,original.client_id,_RISK[original.risk],scope.production_allowed),
                    plan_fingerprint=proposal.plan_fingerprint,now=self.clock())
                child_id='planstep-'+hashlib.sha256(
                    (approval_id+'|'+original.execution_id+'|'+proposal.plan_fingerprint).encode()).hexdigest()
                reservation=self.execution_ledger.reserve_approved_plan_step(
                    approval_id=child_id,parent_approval_id=approval_id,
                    plan_fingerprint=proposal.plan_fingerprint,request=original,
                    expires_at=min(accepted.expires_at,proposal.scope.expires_at))
                original=replace(original,idempotency_key=reservation.idempotency_key)
                child=replace(accepted,approval_id=child_id,request_id=original.execution_id,
                    capability=original.capability_name,client_id=original.client_id,
                    organization_id=original.organization_id,requested_by=original.principal_id)
                resumed=self.service.teams_flow.resume_bridge.resume(original_request=original,
                    accepted=child,authentication_assurance='botframework-authenticated')
                self.service.teams_flow._record(event_type=ApprovalAuditEventType.JKD_REAUTHORIZED,
                    approval_id=child_id,original_request=original,occurred_at=self.clock(),
                    actor_identity_id=accepted.decided_by,channel=accepted.channel,
                    channel_reference_id=accepted.channel_response_id,authority_context_id=resumed.authority_context_id,
                    metadata={'parent_approval_id':approval_id,'plan_fingerprint':proposal.plan_fingerprint})
                # A post-provider crash may have lost the plan's small receipt,
                # while the canonical execution ledger still proves completion.
                # Recover that exact result without invoking the provider again.
                evidence = self.execution_ledger.evidence(child_id)
                if evidence is not None and evidence.get("state") == "consumed":
                    if self.indeterminate_readback is None:
                        self._progress(approval_id, "indeterminate", completed=completed,
                            execution_id=current_execution_id, reason="native_readback_required")
                        return
                    # The installed port reads native state first. It may do a
                    # FIRST native execution only after independent Root proof
                    # that no native claim/effect ever existed. Unknown effects
                    # are never repeated and the consumed claim is never reset.
                    # All original decision/live role/scope/expiry gates apply.
                    stage = "native_readback"
                    output = self.indeterminate_readback(resumed)
                    self.execution_ledger.reconcile_consumed_success(resumed, output=output)
                replay=self.execution_ledger.check_intent(resumed).replay_result
                if replay is not None:
                    if replay.status.value != 'succeeded':
                        raise PermissionError('canonical prior execution was not successful')
                    if is_ticket_work_mutation(resumed):
                        stage = "ticket_closeout"
                        replay = self._finish_ticket(resumed, approval_id, proposal)
                    self.requests.record_step_result(approval_id,replay,now=self.clock())
                    completed+=1
                    continue
                guard = nullcontext(None)
                if is_ticket_work_mutation(resumed):
                    stage = "ticket_closeout_prepare"
                    if self.ticket_closeout is None:
                        raise PermissionError("ticket work closeout is not configured")
                    guard = self.ticket_closeout.execution_guard(resumed, parent_approval_id=approval_id,
                        plan_fingerprint=proposal.plan_fingerprint)
                with guard as guarded_replay:
                    if guarded_replay is not None:
                        result = guarded_replay
                    else:
                        self._progress(approval_id,'running',completed=completed,execution_id=current_execution_id)
                        stage='step_execution'
                        result=self.continuation.execute(approval_id=child_id,approved_by=child.decided_by,
                            request=resumed,channel=child.channel,channel_reference_id=child.channel_response_id)
                if "provider_outcome_indeterminate" in getattr(result, "reason_codes", ()):
                    # Preserve the original canonical consumed claim. A native
                    # readback can reconcile it; no second vote or blind retry.
                    # An independently claimed Root handoff must first be
                    # allowed to complete without the polling worker waking
                    # the same watched executor again.
                    reason = ("native_independent_handoff_pending"
                        if getattr(result, "error_code", None) == "NATIVE_INDEPENDENT_HANDOFF_PENDING"
                        else "native_readback_required")
                    self._progress(approval_id, "indeterminate", completed=completed,
                        execution_id=current_execution_id, reason=reason)
                    return
                if result.status.value == "succeeded" and is_ticket_work_mutation(resumed):
                    stage = "ticket_closeout"
                    result = self._finish_ticket(resumed, approval_id, proposal)
                self.requests.record_step_result(approval_id,result,now=self.clock())
                if result.status.value != 'succeeded':
                    if is_ticket_work_mutation(resumed) and self.ticket_closeout is not None:
                        self.ticket_closeout.release_unstarted(resumed,
                            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
                    self._progress(approval_id,'blocked',completed=completed,
                        execution_id=current_execution_id,reason='governed_execution_'+result.status.value)
                    return
                completed+=1
            self._progress(approval_id,'completed',completed=completed)
        except Exception as exc:
            # Never restart a claimed provider step blindly after a crash or an
            # uncertain outcome. Keep its existing claim and report indeterminate.
            if self.ticket_closeout is not None and proposal is not None:
                for original in steps:
                    if is_ticket_work_mutation(original):
                        try:
                            self.ticket_closeout.release_unstarted(original,
                                parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
                        except Exception:
                            logger.warning("Ticket completion claim remains held after failed cleanup", exc_info=True)
            pending = getattr(exc, "error_code", None) == "NATIVE_INDEPENDENT_HANDOFF_PENDING"
            state='indeterminate' if pending or stage in ('step_execution', 'native_readback', 'historical_readback', 'ticket_closeout') else 'blocked'
            self._progress(approval_id,state,completed=completed,execution_id=current_execution_id,
                           reason=("native_independent_handoff_pending" if pending
                                   else stage+'_'+type(exc).__name__))


    def _finish_ticket(self, original, approval_id, proposal):
        if self.ticket_closeout is None:
            raise PermissionError("ticket completion closeout is not configured")
        historical = self.ticket_closeout.completed_request(original,
            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
        if historical is None:
            raise PermissionError("ticket completion lacks a verified provider result")
        return self.ticket_closeout.finish(historical,
            parent_approval_id=approval_id, plan_fingerprint=proposal.plan_fingerprint)
