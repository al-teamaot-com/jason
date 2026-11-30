"""Bounded registered JSON handoff using the existing governed mutation bridge.

Fresh work requires the real queue candidate and persisted verified investigation
note. Original uncertain claims recover through authoritative readback before any
new planning; neither changed source evidence nor a restart permits redispatch.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Mapping

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from autonomous_remediation.playbook_ticket_evidence import (
    HANDOFF_STATES, MANAGED_NOTE_TITLE, exact_ticket_search_record,
    handoff_identity_facts,
)
from .autonomy_worker_runtime import PlaybookScope
from .json_governed_mutation_bridge import (
    build_json_mutation_plan, dispatch_json_mutation_once,
    reconcile_indeterminate_json_mutation,
)
from .json_registered_ticket_worker import RegisteredTicketBinding

PLAYBOOK_ID = "unsupported_triage_human_review"
READS = frozenset({"service.ticket.search", "service.ticket.notes.search"})
WRITES = frozenset({"service.ticket.update"})


def _validate_context(entry):
    if (dict(entry.selector_context) != {
            "target_type": "ticket", "legacy_ticket_hold": "true"}):
        raise JsonShadowBoundaryError("JSON_HANDOFF_REVIEWED_CONTEXT_INVALID")


def _verify_read(context, capability, arguments):
    ticket_id = int(context.entry.selection.target_id)
    if capability == "service.ticket.search":
        return (set(arguments) == {"resource_id", "page_size"}
                and type(arguments["resource_id"]) is int
                and arguments["resource_id"] == ticket_id
                and type(arguments["page_size"]) is int and arguments["page_size"] == 2)
    return (capability == "service.ticket.notes.search"
            and set(arguments) == {"ticket_id"}
            and type(arguments["ticket_id"]) is int and arguments["ticket_id"] == ticket_id)


def _plan(context, dependency=None):
    selection = context.entry.selection
    return build_json_mutation_plan(
        document=context.document, run_id=context.run_id,
        client_id=selection.client_id, target_id=selection.target_id,
        step_id="handoff_update",
        trusted_facts={"client_id": selection.client_id, "target_id": selection.target_id,
                       "ticket_id": int(selection.target_id)},
        expected_verified_fields=frozenset({"queueID", "status"}),
        evidence_binding=dependency)


def _execute(context):
    selection = context.entry.selection
    document = context.document
    ticket_id = int(selection.target_id)
    context.require_current()
    from .json_triage_note_worker import triage_note_dependency
    dependency, require_producer = triage_note_dependency(context)

    def verify_note_dependency(response):
        if dependency is None:
            return
        from .json_triage_note_worker import _notes
        from .managed_ticket_notes import exact_named_note
        notes = _notes(response, selection.target_id)
        note = exact_named_note(notes, title=MANAGED_NOTE_TITLE)
        if (note is None or str(note.get("id")) != str(dependency["note_id"])
                or str(note.get("creatorResourceID")) != str(dependency["note_creator_id"])
                or type(note.get("noteType")) is not int or note["noteType"] != 3
                or type(note.get("publish")) is not int or note["publish"] != 2
                or not isinstance(note.get("description"), str)
                or sha256(note["description"].encode()).hexdigest() != dependency["body_sha256"]):
            raise JsonShadowBoundaryError("JSON_HANDOFF_PRODUCER_NOTE_CHANGED")

    def verify_source_dependency(ticket):
        if dependency is not None:
            from .json_governed_mutation_bridge import _digest, _managed_note_source
            from .json_triage_note_worker import _source_version
            if (dependency["source_version"] != _source_version(ticket)
                    or dependency["source_identity_sha256"] != _digest(_managed_note_source(ticket))):
                raise JsonShadowBoundaryError("JSON_HANDOFF_PRODUCER_SOURCE_CHANGED")

    original = context.checkpoint.pending_handoff(document=document,
        client_id=selection.client_id, target_id=selection.target_id)
    if original is not None:
        if original.run_id != context.run_id or original.evidence_binding != dependency:
            raise JsonShadowBoundaryError("JSON_HANDOFF_ORIGINAL_REVIEW_CHANGED")
        recovery = context.recovery_reads(original)
        class RecoveryReads:
            client_id = selection.client_id
            def execute(self, capability, arguments):
                require_producer()
                response = recovery.execute(capability, arguments)
                if dependency is not None:
                    from .json_governed_mutation_bridge import _digest, _managed_note_stable_source
                    current = exact_ticket_search_record(response, ticket_id=ticket_id, client_id=selection.client_id)
                    if _digest(_managed_note_stable_source(current)) != dependency["stable_source_sha256"]:
                        raise JsonShadowBoundaryError("JSON_HANDOFF_RECOVERY_SOURCE_CHANGED")
                    verify_note_dependency(recovery.execute("service.ticket.notes.search", {"ticket_id": ticket_id}))
                require_producer()
                return response
        verified = reconcile_indeterminate_json_mutation(
            plan=original, document=document, checkpoint=context.checkpoint,
            read_port=RecoveryReads())
        return {"status": "verified" if verified else "indeterminate",
                "provider_call_attempted": False, "recovered": verified}
    # Recover completion after a process interruption between the canonical
    # checkpoint transaction and this worker's ordinary audit/cache projection.
    expected = _plan(context, dependency)
    previous = context.checkpoint.read(expected)
    if previous is not None:
        receipt = context.checkpoint.existing_claim(expected, document=document)
        if receipt["state"] != "verified":
            raise JsonShadowBoundaryError("JSON_HANDOFF_COMPLETION_RECEIPT_INVALID")
        return {"status": "verified", "provider_call_attempted": False, "recovered": True}

    if not context.can_start_action():
        return {"status": "waiting_action_budget", "provider_call_attempted": False}
    candidate = context.candidate
    if candidate is None:
        return {"status": "not_in_current_queue", "provider_call_attempted": False}
    snapshot = dict(candidate.context)
    if (str(candidate.resource_id) != selection.target_id
            or str(snapshot.get("id")) != selection.target_id
            or str(snapshot.get("companyID")) != selection.client_id
            or candidate.owned_by_jason is not True
            or str(candidate.source_queue).casefold() != "jason"
            or snapshot.get("_jason_assigned_elsewhere") is True):
        raise JsonShadowBoundaryError("JSON_HANDOFF_QUEUE_SCOPE_UNVERIFIED")
    source_version = str(candidate.source_version or "").strip()
    triage = context.work_store.unsupported_triage(ticket_id)
    if (not source_version or not isinstance(triage, Mapping)
            or triage.get("source_version") != source_version
            or triage.get("ticket_number") != snapshot.get("ticketNumber")
            or triage.get("state") not in HANDOFF_STATES):
        raise JsonShadowBoundaryError("JSON_HANDOFF_CURRENT_TRIAGE_REQUIRED")
    evidence = triage.get("evidence")
    body = evidence.get("note_draft") if isinstance(evidence, Mapping) else None
    if (not isinstance(evidence, Mapping) or evidence.get("company_verified") is not True
            or not isinstance(body, str) or not 0 < len(body) <= 50000
            or not body.startswith("JASON READ-ONLY INVESTIGATION")):
        raise JsonShadowBoundaryError("JSON_HANDOFF_VERIFIED_NOTE_DRAFT_REQUIRED")
    if dependency is not None:
        from .json_governed_mutation_bridge import _digest, _managed_note_source
        if (dependency["source_version"] != source_version or
                dependency["source_identity_sha256"] != _digest(_managed_note_source(snapshot))):
            raise JsonShadowBoundaryError("JSON_HANDOFF_PRODUCER_SOURCE_CHANGED")
    digest = sha256(body.encode()).hexdigest()
    if context.work_store.last_note_fingerprint(
            ticket_id, "unsupported_readonly_triage_note", MANAGED_NOTE_TITLE) != digest:
        raise JsonShadowBoundaryError("JSON_HANDOFF_NOTE_PROVENANCE_REQUIRED")
    legacy = context.work_store.unsupported_handoff_delivery(ticket_id)
    if legacy is not None:
        # Unknown legacy provider effects cannot be superseded by a fresh JSON
        # claim. An already delivered handoff needs no repeated queue mutation.
        return {"status": "legacy_handoff_requires_review", "provider_call_attempted": False}
    status_label = str(snapshot.get("_jason_source_status_label") or "")
    if status_label.casefold() not in {"new", "in progress"}:
        raise JsonShadowBoundaryError("JSON_HANDOFF_SOURCE_STATUS_UNVERIFIED")
    permitted = frozenset(document.payload.get("trigger", {}).get("exact_ticket_ids", ()))
    if ticket_id not in permitted or document.payload["trigger"].get("source_queue") != "Jason":
        raise JsonShadowBoundaryError("JSON_HANDOFF_SOURCE_PILOT_SCOPE_CHANGED")

    facts = {"client_id": selection.client_id, "target_id": selection.target_id,
             "ticket_id": ticket_id}
    engine = JsonPlaybookInterpreter(document)
    step_id = document.entry_step
    observed = {}
    for _ in range(3):
        instruction = engine.instruction(step_id=step_id, facts=facts)
        if instruction.step_type == "diagnostic":
            if instruction.capability not in READS or instruction.capability in observed:
                raise JsonShadowBoundaryError("JSON_HANDOFF_READ_GRAPH_CHANGED")
            require_producer()
            result = context.reads.execute(instruction.capability, instruction.arguments)
            require_producer()
            observed[instruction.capability] = result
            if instruction.capability == "service.ticket.search":
                current = exact_ticket_search_record(result, ticket_id=ticket_id,
                                                     client_id=selection.client_id)
                verify_source_dependency(current)
                # The fresh exact provider record must still describe the
                # actual queue snapshot whose triage/note was independently
                # persisted. Current raw lifecycle fields corroborate labels.
                for name in ("id", "companyID", "queueID", "status", "assignedResourceID",
                             "ticketNumber", "title", "description",
                             "configurationItemID", "source"):
                    if name not in snapshot or name not in current or snapshot[name] != current[name]:
                        raise JsonShadowBoundaryError("JSON_HANDOFF_FRESH_SNAPSHOT_CHANGED")
            if instruction.capability == "service.ticket.notes.search":
                verify_note_dependency(result)
            if set(observed) == READS:
                facts.update(handoff_identity_facts(
                    source_snapshot=snapshot, source_queue=candidate.source_queue,
                    owned_by_jason=candidate.owned_by_jason,
                    source_status_label=status_label, review_reason=triage["state"],
                    ticket_search_result=observed["service.ticket.search"],
                    notes_search_result=observed["service.ticket.notes.search"],
                    expected_note_body=body, permitted_ticket_ids=permitted))
                authorization = context.actions._standing_policy(
                    PlaybookScope(PLAYBOOK_ID, document.version,
                        "playbook-autonomy:" + PLAYBOOK_ID, ("service.ticket.update",)),
                    "service.ticket.update")
                facts["exact_handoff_promotion_verified"] = bool(authorization.promotion_approval_id)
            step_id = engine.next_step(instruction.step_id, facts=facts)
            continue
        if instruction.terminal:
            return {"status": "needs_human_review", "provider_call_attempted": False}
        if (instruction.step_type != "remediation" or instruction.step_id != expected.step_id
                or instruction.capability != expected.capability
                or instruction.arguments != expected.arguments or set(observed) != READS):
            raise JsonShadowBoundaryError("JSON_HANDOFF_APPROVED_GRAPH_CHANGED")
        context.facts.update(facts)

        class SnapshotReads:
            client_id = selection.client_id

            def execute(self, capability, arguments):
                require_producer()
                result = context.reads.execute(capability, arguments)
                require_producer()
                if capability == "service.ticket.search":
                    current = exact_ticket_search_record(
                        result, ticket_id=ticket_id, client_id=selection.client_id)
                    fields = {"id", "companyID", "assignedResourceID", "ticketNumber",
                              "title", "description", "configurationItemID", "source"}
                    if context.checkpoint.read(expected) is None:
                        verify_source_dependency(current)
                        fields.update({"queueID", "status"})
                    if any(name not in current or current[name] != snapshot[name] for name in fields):
                        raise JsonShadowBoundaryError("JSON_HANDOFF_PREFLIGHT_SNAPSHOT_CHANGED")
                if capability == "service.ticket.notes.search":
                    verify_note_dependency(result)
                return result

        class DependentActions:
            client_id = selection.client_id
            def _standing_policy(self, scope, capability):
                require_producer()
                return context.actions._standing_policy(scope, capability)
            def execute(self, scope, capability, arguments):
                require_producer()
                return context.actions.execute(scope, capability, arguments)
        require_producer()
        result = dispatch_json_mutation_once(
            plan=expected, document=document, checkpoint=context.checkpoint,
            actions=DependentActions(), read_port=SnapshotReads(),
            source_snapshot=snapshot, expected_note_body=body,
            source_status_label=status_label, review_reason=triage["state"],
            owned_by_jason=candidate.owned_by_jason)
        return {"status": result["state"], **result}
    raise JsonShadowBoundaryError("JSON_HANDOFF_READ_GRAPH_BUDGET_EXCEEDED")


def unsupported_handoff_binding():
    return RegisteredTicketBinding(
        playbook_id=PLAYBOOK_ID, read_capabilities=READS, action_capabilities=WRITES,
        validate_context=_validate_context, execute=_execute, verify_read=_verify_read)
