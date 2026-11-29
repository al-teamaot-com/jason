"""Source-only deterministic JSON Activity projection plan.

Reuses the currently deployed pure managed-ticket-note formatting logic.
No action is executed, no provider read is initiated, and no approval is
granted. Provider evidence must come from the existing governed read port.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Mapping, Sequence

from .managed_ticket_notes import (
    JASON_ACTIVITY_TITLE, exact_named_note, render_activity_chunks,
    managed_note_mutation, ManagedTicketNoteError,
)


class JsonActivityProjectionBoundaryError(RuntimeError):
    pass


@dataclass(frozen=True)
class ActivityProjectionIntent:
    title: str
    disposition: str
    capability: str | None
    arguments: Mapping[str, Any] | None
    prior_sha256: str | None
    revised_sha256: str | None
    source_rows: int


def _notes(response: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    if response.get("status") != "succeeded":
        raise JsonActivityProjectionBoundaryError("ACTIVITY_GOVERNED_NOTE_READ_NOT_SUCCEEDED")
    evidence = response.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    if not isinstance(data, Mapping) or not isinstance(data.get("items"), list):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_LIST_NOT_AUTHORITATIVE")
    if any(not isinstance(x, Mapping) for x in data["items"]):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_RESULT_INVALID")
    if any(data.get(k) for k in ("has_more", "next_cursor", "nextCursor")):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_LIST_TRUNCATED")
    try:
        if (data.get("total_count") is not None and
            int(data["total_count"]) > len(data["items"])):
            raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_LIST_TRUNCATED")
    except (ValueError, TypeError) as exc:
        raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_COUNT_INVALID") from exc
    return data["items"]


def plan_activity_projection(
    *,
    ticket_id: int,
    client_id: str,
    exact_current_ticket: Mapping[str, Any],
    local_ticket_id: int,
    local_activity_rows: Sequence[Mapping[str, Any]],
    governed_note_search: Mapping[str, Any],
    jason_creator_resource_id: int,
    max_body_chars: int = 7000,
) -> tuple[ActivityProjectionIntent, ...]:
    if (not isinstance(ticket_id, int) or ticket_id < 1 or
        not client_id or local_ticket_id != ticket_id or
        str(exact_current_ticket.get("id")) != str(ticket_id) or
        str(exact_current_ticket.get("companyID")) != str(client_id) or
        not isinstance(jason_creator_resource_id, int) or
        jason_creator_resource_id < 1):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_EXACT_TICKET_SCOPE_MISSING")
    notes = _notes(governed_note_search)
    chunks = render_activity_chunks(local_activity_rows, max_body_chars=max_body_chars)
    if not chunks:
        return ()
    output = []
    for title, body in chunks:
        try:
            existing = exact_named_note(notes, title=title)
        except ManagedTicketNoteError as exc:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_DUPLICATE_MANAGED_TITLE") from exc
        if existing is not None:
            creator = existing.get("creatorResourceID")
            note_id = existing.get("id")
            if (str(existing.get("ticketID")) != str(ticket_id) or
                str(creator) != str(jason_creator_resource_id) or
                existing.get("title") != title or
                type(note_id) not in (int, str) or not str(note_id).isdigit() or
                int(note_id) < 1 or
                type(existing.get("noteType")) is not int or existing["noteType"] != 3 or
                type(existing.get("publish")) is not int or existing["publish"] != 2 or
                not isinstance(existing.get("description"), str)):
                raise JsonActivityProjectionBoundaryError("ACTIVITY_NOTE_NOT_JASON_OWNED_INTERNAL")
            old = str(existing.get("description") or "")
            if old == body:
                output.append(ActivityProjectionIntent(
                    title, "current", None, None, sha256(old.encode()).hexdigest(),
                    sha256(body.encode()).hexdigest(), len(local_activity_rows),
                ))
                continue
            # Activity chunks are append-only. A changing historical chunk is
            # a source discrepancy, NOT permission to overwrite past history.
            if not body.startswith(old) or not old:
                raise JsonActivityProjectionBoundaryError("ACTIVITY_NON_APPEND_UPDATE_FORBIDDEN")
        else:
            old = None
        try:
            mutation = managed_note_mutation(
                ticket_id=ticket_id, title=title, body=body, notes=notes,
            )
        except ManagedTicketNoteError as exc:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_MUTATION_PLAN_INVALID") from exc
        output.append(ActivityProjectionIntent(
            title, "create" if existing is None else "update",
            mutation.capability, {"payload": dict(mutation.payload)},
            sha256(old.encode()).hexdigest() if old is not None else None,
            sha256(body.encode()).hexdigest(), len(local_activity_rows),
        ))
    # Defensive: the original worker currently lacks a strict ownership/readback
    # per individual note; this source-only planner is intentionally stricter.
    return tuple(output)


@dataclass(frozen=True)
class ActivityBatchResult:
    status: str
    source_fingerprint: str
    chunk_count: int
    verified_writes: int
    recovered_writes: int


def execute_activity_projection_batch(
    *, document, client_id: str, ticket_id: int, work_store,
    read_port, actions, checkpoint, jason_creator_resource_id: int,
    max_actions: int = 8,
) -> ActivityBatchResult:
    """Bounded isolated execution of the existing persisted Activity history.

    This is the existing JSON interpreter plus the existing action checkpoint,
    not another worker or authority source. The caller must supply the actual
    isolated operational work store and client-bound governed ports. Each
    chunk is a separate exact approved JSON instruction, and the next chunk
    is planned only after the previous one has authoritative readback.
    """
    import re
    from autonomous_remediation.playbook_document import validate_playbook_document
    from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
    from .autonomy_worker_runtime import SQLiteOperationalWorkStore
    from .json_governed_mutation_bridge import (
        _note_records, _note_lifecycle, _digest,
        build_projected_managed_note_plan, dispatch_projected_managed_note_once,
        reconcile_projected_managed_note,
    )

    if (document.playbook_id != "jason_activity_log"
            or document.autonomy_activation != "shadow"
            or validate_playbook_document(document.payload).fingerprint != document.fingerprint
            or document.payload.get("scope", {}).get("direct_provider_access") is not False
            or not isinstance(work_store, SQLiteOperationalWorkStore)
            or type(ticket_id) is not int or ticket_id < 1
            or type(jason_creator_resource_id) is not int or jason_creator_resource_id < 1
            or not isinstance(client_id, str) or not client_id
            or getattr(read_port, "client_id", None) != client_id
            or getattr(actions, "client_id", None) != client_id
            or type(max_actions) is not int or not 1 <= max_actions <= 20):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_EXACT_SCOPE_REQUIRED")
    target_id = str(ticket_id)
    engine = JsonPlaybookInterpreter(document)
    facts = {"client_id": client_id, "target_id": target_id, "ticket_id": ticket_id}
    first = engine.instruction(facts=facts)
    if (first.step_type != "diagnostic" or first.capability != "service.ticket.read"
            or first.arguments != {"ticket_id": target_id} or first.approval_required):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_TICKET_SELECTOR_CHANGED")
    notes = engine.instruction(
        step_id=engine.next_step(first.step_id),
        facts={**facts, "exact_company_ticket_and_activity_proven": True})
    if (notes.step_type != "diagnostic" or notes.capability != "service.ticket.notes.search"
            or notes.arguments != {"ticket_id": target_id} or notes.approval_required):
        raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_NOTE_SELECTOR_CHANGED")
    gate = engine.next_step(notes.step_id)
    if gate != "projection_gate":
        raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_PROJECTION_GATE_CHANGED")

    def source():
        work = work_store.get(ticket_id)
        if work is None or work.ticket_id != ticket_id or str(work.company_id) != client_id:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_LOCAL_WORK_SCOPE_CHANGED")
        rows = work_store.activity_projection_source(ticket_id, company_id=work.company_id)
        ids = [row.get("activity_id") for row in rows]
        if any(type(i) is not int or i < 1 for i in ids) or ids != sorted(set(ids)):
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_SOURCE_ORDER_INVALID")
        return work, rows, _digest(rows)

    work, rows, fingerprint = source()
    recovered = writes = 0
    chunk_count = len(render_activity_chunks(rows))
    # Resolve the original exact pending action first, even when the source
    # has appended new rows. A changed run ID or projection cannot replay it.
    pending = checkpoint.pending_managed_note(
        document=document, client_id=client_id, target_id=target_id)
    if pending is not None:
        if pending.evidence_binding["creator_resource_id"] != jason_creator_resource_id:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_PENDING_CREATOR_CHANGED")
        if not reconcile_projected_managed_note(plan=pending, document=document,
                                               checkpoint=checkpoint, read_port=read_port):
            return ActivityBatchResult("indeterminate", fingerprint, chunk_count, 0, 0)
        recovered = 1

    def ensure_source_current():
        observed_work, observed_rows, observed_fingerprint = source()
        return (observed_work == work and observed_fingerprint == fingerprint
                and observed_rows == rows)

    def current_projection():
        if not ensure_source_current():
            return None, None
        ticket_items = _note_records(read_port.execute(first.capability, first.arguments))
        if (len(ticket_items) != 1 or str(ticket_items[0].get("id")) != target_id
                or str(ticket_items[0].get("companyID")) != client_id):
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_PROVIDER_TICKET_SCOPE_CHANGED")
        ticket = ticket_items[0]
        _note_lifecycle(ticket)
        if str(ticket.get("ticketNumber")) != work.ticket_number:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_TICKET_NUMBER_CHANGED")
        response = read_port.execute(notes.capability, notes.arguments)
        existing = _note_records(response)
        # Legacy rows predate company attribution. They can be carried forward
        # only as an unchanged prefix already present in the exact same
        # ticket's independently verified Jason-owned internal notes. Never
        # create a new note containing unknown historical material.
        historical = tuple(row for row in rows if row["company_id"] is None)
        for title, body in render_activity_chunks(historical):
            try:
                prior = exact_named_note(existing, title=title)
            except ManagedTicketNoteError as exc:
                raise JsonActivityProjectionBoundaryError(
                    "ACTIVITY_HISTORICAL_CLIENT_SCOPE_UNVERIFIED") from exc
            if (prior is None or prior.get("title") != title
                    or str(prior.get("ticketID")) != target_id
                    or str(prior.get("creatorResourceID")) != str(jason_creator_resource_id)
                    or type(prior.get("noteType")) is not int or prior["noteType"] != 3
                    or type(prior.get("publish")) is not int or prior["publish"] != 2
                    or not isinstance(prior.get("description"), str)
                    or not prior["description"].startswith(body)):
                raise JsonActivityProjectionBoundaryError(
                    "ACTIVITY_HISTORICAL_CLIENT_SCOPE_UNVERIFIED")
        for title, receipt in checkpoint.latest_activity_note_receipts(
                client_id=client_id, target_id=target_id).items():
            try:
                prior = exact_named_note(existing, title=title)
            except ManagedTicketNoteError as exc:
                raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_VERIFIED_NOTE_AMBIGUOUS") from exc
            if (prior is None or prior.get("title") != title
                    or str(prior.get("id")) != str(receipt["note_id"])
                    or str(prior.get("ticketID")) != target_id
                    or str(prior.get("creatorResourceID")) != str(jason_creator_resource_id)
                    or receipt["creator_resource_id"] != jason_creator_resource_id
                    or type(prior.get("noteType")) is not int or prior["noteType"] != 3
                    or type(prior.get("publish")) is not int or prior["publish"] != 2
                    or not isinstance(prior.get("description"), str)
                    or sha256(prior["description"].encode()).hexdigest() != receipt["body_sha256"]):
                raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_VERIFIED_NOTE_CHANGED")
        expected_titles = {title.casefold() for title, _ in render_activity_chunks(rows)}
        # A shortened or divergent local history cannot silently ignore
        # existing rollover notes, even if all remaining chunks match.
        for note in existing:
            name = str(note.get("title") or "").strip().casefold()
            if (re.fullmatch(r"jason activity(?: [0-9]+)?", name)
                    and name not in expected_titles):
                raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_HISTORICAL_CHUNK_UNACCOUNTED")
        intents = plan_activity_projection(ticket_id=ticket_id, client_id=client_id,
            exact_current_ticket=ticket, local_ticket_id=work.ticket_id,
            local_activity_rows=rows, governed_note_search=response,
            jason_creator_resource_id=jason_creator_resource_id)
        if not ensure_source_current():
            return None, None
        return ticket, intents

    # At most max_actions writes, plus one final full readback projection.
    for _ in range(max_actions + 1):
        ticket, intents = current_projection()
        if intents is None:
            return ActivityBatchResult("source_changed", fingerprint, chunk_count, writes, recovered)
        if len(intents) != chunk_count:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_CHUNK_COUNT_CHANGED")
        mutation = next((intent for intent in intents if intent.disposition != "current"), None)
        if mutation is None:
            disposition = "current" if intents else "none"
            terminal = engine.instruction(step_id=gate, facts={
                **facts, "verified_projection_disposition": disposition})
            if terminal.step_type != "complete" or terminal.step_id != (
                    "already_current" if intents else "no_activity"):
                raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_TERMINAL_CHANGED")
            return ActivityBatchResult("verified", fingerprint, chunk_count, writes, recovered)
        if writes >= max_actions:
            return ActivityBatchResult("more_chunks_due", fingerprint, chunk_count, writes, recovered)
        # Stable per-note material identity across retries and process restarts.
        # An existing verified receipt with a now-divergent note is a conflict,
        # never permission to issue the same provider write again.
        run_id = "activity:" + _digest({
            "document": document.fingerprint, "client": client_id, "target": target_id,
            "title": mutation.title, "prior": mutation.prior_sha256,
            "revised": mutation.revised_sha256})
        plan = build_projected_managed_note_plan(
            document=document, projection=mutation, run_id=run_id, client_id=client_id,
            target_id=target_id, source_snapshot=ticket,
            creator_resource_id=jason_creator_resource_id, actions=actions)
        if not ensure_source_current():
            return ActivityBatchResult("source_changed", fingerprint, chunk_count, writes, recovered)
        result = dispatch_projected_managed_note_once(plan=plan, document=document,
            checkpoint=checkpoint, actions=actions, read_port=read_port)
        if result["state"] != "verified":
            return ActivityBatchResult("indeterminate", fingerprint, chunk_count, writes, recovered)
        if result["provider_call_attempted"] is not True:
            raise JsonActivityProjectionBoundaryError("ACTIVITY_BATCH_VERIFIED_RECEIPT_CONFLICT")
        writes += 1
    raise AssertionError("unreachable bounded activity loop")
