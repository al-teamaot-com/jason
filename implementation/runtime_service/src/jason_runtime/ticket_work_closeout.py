"""Exact local closeout of a canonically completed ticket action.

The existing execution ledger alone proves the provider outcome. Local receipts
cannot authorize provider execution, and unknown effects retain the work claim.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Callable, Mapping

from decision_memory.resolution_ingestion import ConfirmedResolutionIngestion, ResolutionIngestionError
from decision_memory.resolution_memory import (
    ResolutionOutcome, ResolutionSignature, ResolutionSourceReference, ResolutionStep, ResolutionStepKind,
)
from orchestrator.governed_execution_ledger import intent_fingerprint


def is_ticket_completion(request) -> bool:
    return (request.capability_name == "service.ticket.update"
            and request.arguments.get("jason_policy_class") == "ticket_work_complete")


def is_ticket_work_mutation(request) -> bool:
    return (request.capability_name == "service.ticket.update" and request.arguments.get("jason_policy_class")
            in ("ticket_work_start", "ticket_work_handoff", "ticket_work_complete"))


def ticket_id_for_work(request):
    payload = request.arguments.get("payload")
    if not isinstance(payload, Mapping) or type(payload.get("id")) is not int or payload["id"] <= 0:
        raise PermissionError("ticket work requires an exact ticket identifier")
    return payload["id"]


def child_approval_id(parent_approval_id, execution_id, plan_fingerprint):
    return "planstep-" + hashlib.sha256(
        (parent_approval_id + "|" + execution_id + "|" + plan_fingerprint).encode()).hexdigest()


def resolution_candidate(*, package, principal, organization, correlation_id, now):
    """Use the same verified resolution package for direct and deferred closeout."""
    signature = package.get("signature")
    raw_steps = package.get("steps")
    if (not isinstance(signature, Mapping) or not isinstance(raw_steps, list)
            or package.get("technician_confirmed") is not True
            or package.get("terminal_verification_confirmed") is not True
            or package.get("outcome") != "resolved"):
        raise ResolutionIngestionError("invalid canonical resolution ingestion package")
    steps = []
    for item in raw_steps:
        if (not isinstance(item, Mapping)
                or any(type(item.get(key)) is not bool for key in
                       ("read_only", "approval_required", "disruptive"))):
            raise ResolutionIngestionError("invalid canonical resolution step")
        steps.append(ResolutionStep(
            step_id=str(item["step_id"]), ordinal=int(item["ordinal"]),
            kind=ResolutionStepKind(str(item["kind"])), action_key=str(item["action_key"]),
            action_summary=str(item["action_summary"]), outcome=ResolutionOutcome(str(item["outcome"])),
            evidence_summary=str(item["evidence_summary"]), read_only=item["read_only"],
            approval_required=item["approval_required"], disruptive=item["disruptive"]))
    if not any(step.kind is ResolutionStepKind.VERIFICATION and
               step.outcome in (ResolutionOutcome.RESOLVED, ResolutionOutcome.IMPROVED) for step in steps):
        raise ResolutionIngestionError("terminal verification evidence is required")
    company_id = str(package["company_id"])
    candidate = ConfirmedResolutionIngestion(
        case_id=str(package["case_id"]), organization_id=organization, client_id=company_id,
        ticket_id=str(package["ticket_id"]), ticket_company_id=company_id, current_company_id=company_id,
        signature=ResolutionSignature(
            category=str(signature["category"]), product=str(signature["product"]),
            device_role=str(signature["device_role"]), platform=str(signature["platform"]),
            product_version=str(signature.get("product_version") or ""),
            symptoms=tuple(signature.get("symptoms") or ()), attributes=dict(signature.get("attributes") or {})),
        source_references=(ResolutionSourceReference(
            source_type="autotask_ticket", source_id=str(package["ticket_id"]), correlation_id=correlation_id),),
        steps=tuple(steps), root_cause=str(package["root_cause"]), final_resolution=str(package["final_resolution"]),
        outcome=ResolutionOutcome.RESOLVED, technician_confirmed=True, terminal_verification_confirmed=True,
        recorded_at=now, resolved_at=now, owner=principal)
    candidate.to_case()  # All evidence and step validation precede provider dispatch.
    return candidate


def ticket_completion_candidate(request, *, now):
    if not is_ticket_completion(request):
        raise ValueError("ticket closeout requires the exact completion action")
    arguments = request.arguments
    package = arguments.get("jason_resolution_package")
    payload = arguments.get("payload")
    claim_sha = arguments.get("jason_work_claim_sha256")
    if (not isinstance(package, Mapping) or not isinstance(payload, Mapping)
            or type(payload.get("id")) is not int or payload["id"] <= 0
            or dict(payload) != {"id": payload["id"], "status": "Complete"}
            or str(payload["id"]) != package.get("ticket_id")
            or not isinstance(package.get("company_id"), str) or not package["company_id"].strip()
            or (request.client_id is not None and package["company_id"] != request.client_id)
            or not isinstance(arguments.get("expected_before"), Mapping)
            or dict(arguments["expected_before"]) != {"id": payload["id"], "companyID": int(package["company_id"])}
            or type(arguments["expected_before"].get("companyID")) is not int
            or arguments["expected_before"]["companyID"] <= 0
            or not isinstance(request.principal_id, str) or not request.principal_id.strip()
            or not isinstance(request.organization_id, str) or not request.organization_id.strip()
            or not isinstance(claim_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", claim_sha)):
        raise PermissionError("ticket closeout scope or work claim changed")
    return resolution_candidate(package=package, principal=request.principal_id,
        organization=request.organization_id, correlation_id=request.correlation_id, now=now)


@dataclass
class TicketWorkCloseout:
    claims: Any
    resolutions: Any
    requests: Any
    execution_ledger: Any
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    @staticmethod
    def handles(request):
        return is_ticket_work_mutation(request)

    def _binding(self, request, *, parent_approval_id, plan_fingerprint):
        candidate = ticket_completion_candidate(request, now=self.clock())
        package = request.arguments["jason_resolution_package"]
        payload = request.arguments["payload"]
        claim_sha = request.arguments["jason_work_claim_sha256"]
        expected_child = child_approval_id(parent_approval_id, request.execution_id, plan_fingerprint)
        if request.approval_id != expected_child:
            raise PermissionError("ticket closeout child approval changed")
        binding = {
            "schema_version": 1, "kind": "ticket_work_complete",
            "parent_approval_id": parent_approval_id, "child_approval_id": expected_child,
            "plan_fingerprint": plan_fingerprint, "execution_id": request.execution_id,
            "principal_id": request.principal_id, "organization_id": request.organization_id,
            "client_id": request.client_id, "ticket_company_id": candidate.client_id,
            "ticket_id": payload["id"], "case_id": candidate.case_id,
            "claim_sha256": claim_sha,
            "resolution_sha256": hashlib.sha256(json.dumps(dict(package), sort_keys=True,
                separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
            "action_fingerprint": intent_fingerprint(principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=request.client_id,
                capability_name=request.capability_name, arguments=request.arguments),
        }
        binding["completion_intent_sha256"] = hashlib.sha256(json.dumps(
            binding, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        return binding, candidate

    @contextmanager
    def execution_guard(self, request, *, parent_approval_id, plan_fingerprint):
        with self.claims.operation_lock(ticket_id_for_work(request)):
            # Recheck inside the per-ticket lock: another process may have
            # completed/consumed this exact child while this worker waited.
            replay = self.execution_ledger.check_intent(request).replay_result
            if replay is not None:
                yield replay
                return
            self.prepare(request, parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint)
            yield None

    def prepare(self, request, *, parent_approval_id, plan_fingerprint):
        if not is_ticket_completion(request):
            claim = self.claims.get(ticket_id_for_work(request))
            if claim is None or not claim.transition_intent_sha256:
                claim = prepare_ticket_claim(self.claims, request)
            binding = self._transition_binding(request, claim, parent_approval_id, plan_fingerprint)
            self.claims.reserve_transition(claim.ticket_id, intent_sha256=binding["transition_intent_sha256"],
                                           approval_id=request.approval_id)
            self.requests.record_closeout(parent_approval_id, request.execution_id,
                binding=binding, state="pending", now=self.clock())
            return claim
        binding, candidate = self._binding(request, parent_approval_id=parent_approval_id,
                                           plan_fingerprint=plan_fingerprint)
        if self.resolutions.store.get_case(case_id=candidate.case_id,
                organization_id=request.organization_id, client_id=candidate.client_id) is not None:
            raise PermissionError("resolution case exists before verified provider completion")
        return self.claims.reserve_completion(binding["ticket_id"],
            claim_sha256=binding["claim_sha256"],
            completion_intent_sha256=binding["completion_intent_sha256"])

    def completed_request(self, original, *, parent_approval_id, plan_fingerprint):
        child = child_approval_id(parent_approval_id, original.execution_id, plan_fingerprint)
        evidence = self.execution_ledger.evidence(child)
        if evidence is None or evidence.get("state") != "succeeded":
            return None
        request = replace(original, approval_id=child, idempotency_key=evidence["idempotency_key"])
        self.execution_ledger.completed_plan_result(request,
            parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint)
        return request

    def finish(self, request, *, parent_approval_id, plan_fingerprint):
        with self.claims.operation_lock(ticket_id_for_work(request)):
            return self._finish(request, parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint)

    def _finish(self, request, *, parent_approval_id, plan_fingerprint):
        if not is_ticket_completion(request):
            return self._finish_transition(request, parent_approval_id, plan_fingerprint)
        result = self.execution_ledger.completed_plan_result(request,
            parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint)
        binding, candidate = self._binding(request, parent_approval_id=parent_approval_id,
                                           plan_fingerprint=plan_fingerprint)
        require_ticket_company_proof(request, result, candidate=candidate)
        prior = self.requests.closeout(parent_approval_id, request.execution_id)
        if prior is not None and prior["state"] == "completed":
            claim = self.claims.get(binding["ticket_id"])
            if (prior["binding"] != binding or claim is None
                    or self.resolutions.store.get_case(case_id=candidate.case_id,
                        organization_id=request.organization_id, client_id=candidate.client_id) is None):
                raise PermissionError("completed ticket closeout effects changed")
            case = self.resolutions.ingest_confirmed_resolution(candidate)
            if case.owner != request.principal_id:
                raise PermissionError("resolution case owner changed")
            if claim.fingerprint == binding["claim_sha256"]:
                if claim.state != "completed" or claim.resolution_case_id != candidate.case_id:
                    raise PermissionError("completed ticket work epoch changed")
                self.claims.release_completed_completion(binding["ticket_id"],
                    claim_sha256=binding["claim_sha256"],
                    completion_intent_sha256=binding["completion_intent_sha256"])
            # A new start may legitimately create a different work epoch after
            # this immutable receipt. Reading the old result must not touch it.
            return result
        claim = self.claims.require_completion(binding["ticket_id"],
            claim_sha256=binding["claim_sha256"],
            completion_intent_sha256=binding["completion_intent_sha256"])
        self.requests.record_closeout(parent_approval_id, request.execution_id,
            binding=binding, state="pending", now=self.clock())
        # Existing ingestion compares semantic content and returns the prior case
        # on a same-action retry; conflicting evidence is never overwritten.
        case = self.resolutions.ingest_confirmed_resolution(candidate)
        if case.owner != request.principal_id:
            raise PermissionError("resolution case owner changed")
        self.claims.mark_completed(binding["ticket_id"], resolution_case_id=case.case_id,
            claim_sha256=binding["claim_sha256"],
            completion_intent_sha256=binding["completion_intent_sha256"])
        self.requests.record_closeout(parent_approval_id, request.execution_id,
            binding=binding, state="completed", now=self.clock())
        self.claims.release_completed_completion(binding["ticket_id"],
            claim_sha256=binding["claim_sha256"],
            completion_intent_sha256=binding["completion_intent_sha256"])
        return result

    def release_unstarted(self, original, *, parent_approval_id, plan_fingerprint):
        """Wait for an active same-ticket dispatch before considering cancellation."""
        with self.claims.operation_lock(ticket_id_for_work(original)):
            return self._release_unstarted(original, parent_approval_id=parent_approval_id,
                                           plan_fingerprint=plan_fingerprint)

    def _release_unstarted(self, original, *, parent_approval_id, plan_fingerprint):
        if not is_ticket_completion(original):
            child = child_approval_id(parent_approval_id, original.execution_id, plan_fingerprint)
            evidence = self.execution_ledger.evidence(child)
            claim = self.claims.get(ticket_id_for_work(original))
            if evidence is None or claim is None:
                return
            request = replace(original, approval_id=child, idempotency_key=evidence["idempotency_key"])
            binding = self._transition_binding(request, claim, parent_approval_id, plan_fingerprint)
            if claim.transition_intent_sha256 != binding["transition_intent_sha256"]:
                return
            if self.execution_ledger.cancel_unconsumed_plan_step(request,
                    parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint):
                self.claims.release_unstarted_transition(claim.ticket_id,
                    intent_sha256=binding["transition_intent_sha256"])
            return
        child = child_approval_id(parent_approval_id, original.execution_id, plan_fingerprint)
        evidence = self.execution_ledger.evidence(child)
        if evidence is None:
            return
        request = replace(original, approval_id=child, idempotency_key=evidence["idempotency_key"])
        binding, _ = self._binding(request, parent_approval_id=parent_approval_id,
                                   plan_fingerprint=plan_fingerprint)
        claim = self.claims.get(binding["ticket_id"])
        if (claim is None or claim.fingerprint != binding["claim_sha256"]
                or claim.completion_intent_sha256 != binding["completion_intent_sha256"]):
            return
        # Cancellation must win the ledger CAS before the claim can be released:
        # another worker can no longer consume this child after that point.
        if self.execution_ledger.cancel_unconsumed_plan_step(request,
                parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint):
            self.claims.release_unstarted_completion(binding["ticket_id"],
                claim_sha256=binding["claim_sha256"],
                completion_intent_sha256=binding["completion_intent_sha256"])


    def _transition_binding(self, request, claim, parent_approval_id, plan_fingerprint):
        child = child_approval_id(parent_approval_id, request.execution_id, plan_fingerprint)
        if request.approval_id != child or not is_ticket_work_mutation(request):
            raise PermissionError("ticket transition child changed")
        binding = {"schema_version": 1, "kind": request.arguments["jason_policy_class"],
            "parent_approval_id": parent_approval_id, "child_approval_id": child,
            "plan_fingerprint": plan_fingerprint, "execution_id": request.execution_id,
            "principal_id": request.principal_id, "organization_id": request.organization_id,
            "client_id": request.client_id, "ticket_id": claim.ticket_id,
            "captured_at": claim.captured_at, "original_queue_id": claim.original_queue_id,
            "original_status_id": claim.original_status_id,
            "action_fingerprint": intent_fingerprint(principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=request.client_id,
                capability_name=request.capability_name, arguments=request.arguments)}
        binding["transition_intent_sha256"] = hashlib.sha256(json.dumps(
            binding, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        return binding

    def _finish_transition(self, request, parent_approval_id, plan_fingerprint):
        result = self.execution_ledger.completed_plan_result(request,
            parent_approval_id=parent_approval_id, plan_fingerprint=plan_fingerprint)
        claim = self.claims.get(ticket_id_for_work(request))
        if claim is None:
            raise PermissionError("ticket transition claim disappeared")
        expected_epoch = request.arguments.get("jason_work_claim_sha256")
        if expected_epoch is not None and claim.fingerprint != expected_epoch:
            raise PermissionError("ticket transition work epoch changed")
        binding = self._transition_binding(request, claim, parent_approval_id, plan_fingerprint)
        prior = self.requests.closeout(parent_approval_id, request.execution_id)
        if prior is None or prior["binding"] != binding:
            raise PermissionError("ticket transition closeout binding changed")
        expected = binding["transition_intent_sha256"]
        if claim.completion_intent_sha256 or claim.transition_intent_sha256 not in ("", expected):
            raise PermissionError("ticket transition is held by another action")
        policy = request.arguments["jason_policy_class"]
        if claim.transition_intent_sha256 == expected:
            if policy == "ticket_work_start":
                self.claims.mark_claimed(claim.ticket_id, transition_intent_sha256=expected)
            elif policy == "ticket_work_handoff":
                self.claims.mark_returned(claim.ticket_id,
                    reason_class=request.arguments["jason_handoff_reason_class"],
                    blocker_fingerprint=request.arguments["jason_blocker_fingerprint"],
                    transition_intent_sha256=expected)
            else:
                raise PermissionError("unsupported ticket transition")
        actual = self.claims.get(claim.ticket_id)
        if policy == "ticket_work_start":
            valid = actual.state == "claimed"
        else:
            valid = (actual.state == "returned"
                and actual.handoff_reason_class == request.arguments["jason_handoff_reason_class"]
                and actual.blocker_fingerprint == request.arguments["jason_blocker_fingerprint"])
        if not valid or actual.captured_at != binding["captured_at"] or actual.transition_intent_sha256:
            raise PermissionError("ticket transition local effects changed")
        self.requests.record_closeout(parent_approval_id, request.execution_id,
            binding=binding, state="completed", now=self.clock())
        return result



def prepare_ticket_claim(claims, request):
    ticket_id = ticket_id_for_work(request)
    claim = claims.get(ticket_id)
    if claim is not None and (claim.completion_intent_sha256 or claim.transition_intent_sha256):
        raise PermissionError("ticket work has a retained transition")
    policy = request.arguments["jason_policy_class"]
    if policy == "ticket_work_start":
        queue_id = request.arguments["jason_original_queue_id"]
        status_id = request.arguments["jason_original_status_id"]
        if claim is None or claim.state not in ("pending", "claimed"):
            claim = claims.stage({"id": ticket_id, "queueID": queue_id, "status": status_id},
                blocker_fingerprint=str(request.arguments.get("jason_blocker_fingerprint", "")))
        elif claim.original_queue_id != queue_id or claim.original_status_id != status_id:
            raise PermissionError("ticket work original state changed")
    elif (claim is None or claim.state not in ("claimed", "completed")
            or (policy == "ticket_work_handoff" and claim.state != "claimed")):
        raise PermissionError("ticket work is not claimed")
    expected = request.arguments.get("jason_work_claim_sha256")
    if expected is not None and claim.fingerprint != expected:
        raise PermissionError("ticket work claim epoch changed")
    return claim


@contextmanager
def direct_ticket_work_guard(*, claims, request, execution_ledger):
    """Serialize and retain direct-mode effects without granting any authority.

    A held direct action may only return its exact successful canonical result;
    an unknown outcome never creates a new provider attempt, even for standing work.
    """
    with claims.operation_lock(ticket_id_for_work(request)):
        claim = claims.get(ticket_id_for_work(request))
        if claim is not None and claim.completion_intent_sha256:
            raise PermissionError("AUTOTASK_TICKET_WORK_COMPLETION_RESERVED")
        if claim is None or not claim.transition_intent_sha256:
            claim = prepare_ticket_claim(claims, request)
        material = {"kind": "direct_ticket_work", "claim_sha256": claim.fingerprint,
            "action_fingerprint": intent_fingerprint(principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=request.client_id,
                capability_name=request.capability_name, arguments=request.arguments)}
        intent = hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        replay = None
        if claim.transition_intent_sha256:
            if (claim.transition_intent_sha256 != intent or not request.approval_id
                    or claim.transition_approval_id != request.approval_id or execution_ledger is None):
                raise PermissionError("AUTOTASK_TICKET_WORK_TRANSITION_RESERVED")
            replay = execution_ledger.completed_legacy_result(request, approval_id=claim.transition_approval_id)
        else:
            claims.reserve_transition(claim.ticket_id, intent_sha256=intent,
                                      approval_id=request.approval_id or "")
        yield intent, replay



def ticket_work_review_facts(request):
    """Typed review of forward effects; complete evidence stays in the pinned plan.

    Material effects/root cause/final resolution are shown in full or rejected.
    Historical steps are summarized as prior evidence, never as new work to run.
    The caller's existing renderer enforces the same bounded fact presentation.
    """
    if not is_ticket_work_mutation(request):
        return None
    ticket_id = ticket_id_for_work(request)
    policy = request.arguments["jason_policy_class"]
    if policy != "ticket_work_complete" and request.client_id is not None and not str(request.client_id).strip():
        raise PermissionError("ticket review client scope is invalid")
    facts = [("Ticket", str(ticket_id))]
    if policy == "ticket_work_complete":
        candidate = ticket_completion_candidate(request, now=datetime.now(timezone.utc))
        package = request.arguments["jason_resolution_package"]
        verified = sum(step.kind is ResolutionStepKind.VERIFICATION for step in candidate.steps)
        facts.extend((
            ("Client", candidate.client_id),
            ("Action", "Set the ticket status to Complete"),
            ("Root cause", candidate.root_cause),
            ("Final resolution", candidate.final_resolution),
            ("Confirmation", "Technician confirmed the resolution and successful terminal verification"),
            ("Historical evidence", f"{len(candidate.steps)} recorded prior steps, including {verified} verification steps"),
            ("Resolution memory", f"Save verified case {candidate.case_id} for this client, including the reported root cause, final resolution and prior evidence"),
            ("Evidence digest", hashlib.sha256(json.dumps(dict(package), sort_keys=True,
                separators=(",", ":"), allow_nan=False).encode()).hexdigest()),
        ))
    else:
        facts.extend((
            ("Authority scope", request.client_id or "Existing organization-wide ticket authority"),
            ("Action", "Start ticket work" if policy == "ticket_work_start" else "Hand off ticket work"),
            ("Ticket changes", json.dumps(dict(request.arguments["payload"]), sort_keys=True, separators=(",", ":"))),
            ("Work claim", "Record the original queue and status and mark this work claimed" if policy == "ticket_work_start"
                else "Record the exact handoff reason and blocker and mark this work returned"),
        ))
        if policy == "ticket_work_handoff":
            facts.extend((("Handoff reason", request.arguments["jason_handoff_reason_class"]),
                          ("Blocker", request.arguments["jason_blocker_fingerprint"])))
    if any(not isinstance(value, str) or not value.strip() or len(value) > 600 for _, value in facts):
        raise ValueError("ticket work review facts exceed the complete visible review bound")
    return tuple(facts)



def require_ticket_company_proof(request, result, *, candidate=None):
    candidate = candidate or ticket_completion_candidate(request, now=datetime.now(timezone.utc))
    data = result.output.get("data") if isinstance(result.output, Mapping) else None
    proof = data.get("jasonVerification") if isinstance(data, Mapping) else None
    if (result.status.value != "succeeded" or not isinstance(proof, Mapping)
            or proof.get("readbackVerified") is not True
            or type(proof.get("ticketId")) is not int or str(proof["ticketId"]) != candidate.ticket_id
            or type(proof.get("companyId")) is not int or str(proof["companyId"]) != candidate.client_id
            or not isinstance(proof.get("verifiedFields"), list) or "status" not in proof["verifiedFields"]):
        raise PermissionError("ticket completion lacks independent company readback proof")
    return candidate
