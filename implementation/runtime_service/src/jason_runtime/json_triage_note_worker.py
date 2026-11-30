"""Unsupported triage on the existing registered worker and managed-note boundary.

The legacy classifier, evidence gatherer, renderer and durable due records are
reused. This binding grants no authority, runs no endpoint command and changes
no ticket lifecycle. A separate reviewed binding owns any human-review handoff.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
import re
from typing import Mapping

from autonomous_remediation.autonomous_queue_worker import QueueCandidate
from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from .autonomy_worker_runtime import UNSUPPORTED_TRIAGE_LOGIC_VERSION
from .json_governed_mutation_bridge import (
    _digest, _managed_note_source, _note_records, _note_read_ticket, _note_ticket_selector,
    build_projected_managed_note_plan, dispatch_projected_managed_note_once,
    reconcile_projected_managed_note, observe_current_managed_note, read_managed_note_observation,
)
from .json_internal_note_projection import append_note_baseline, plan_managed_internal_note
from .managed_ticket_notes import exact_named_note
from .unsupported_ticket_triage import TRIAGE_NOTE_TITLE, category_for, gather, render_triage_note

PLAYBOOK_ID = "unsupported_readonly_triage_note"
PILOT_IDS = frozenset({143305, 143272})
READS = frozenset({
    "service.ticket.search", "service.ticket.notes.search", "service.contact.read",
    "service.configuration.search", "service.configuration.read",
    "endpoint.device.read", "endpoint.audit.read",
})
WRITES = frozenset({"service.ticket.note.create", "service.ticket.note.update"})


def _need(condition, reason):
    if not condition:
        raise JsonShadowBoundaryError("JSON_TRIAGE_" + reason)


def _positive(value):
    _need(type(value) in {int, str} and re.fullmatch(r"[1-9][0-9]{0,18}", str(value))
          and int(value) <= 2**63-1, "IDENTITY_INVALID")
    return int(value)


def validate_triage_context(entry):
    scope = dict(entry.selector_context)
    _need(set(scope) == {"target_type", "legacy_ticket_hold", "creator_resource_id"}
          and scope["target_type"] == "ticket" and scope["legacy_ticket_hold"] == "true",
          "REVIEWED_CONTEXT_INVALID")
    _need(_positive(entry.selection.target_id) in PILOT_IDS, "PILOT_SCOPE_REQUIRED")
    _positive(entry.selection.client_id)
    _positive(scope["creator_resource_id"])
    _need(entry.selection.allowed_read_capabilities == READS, "REVIEWED_READ_SCOPE_CHANGED")


def verify_triage_read(context, capability, arguments):
    facts, selection = context.facts, context.entry.selection
    args = dict(arguments)
    if capability == "service.ticket.search":
        return args == {"resource_id": int(selection.target_id), "page_size": 2}
    if capability == "service.ticket.notes.search":
        return args in ({"ticket_id": selection.target_id}, {"ticket_id": int(selection.target_id)})
    if capability == "service.contact.read":
        return facts.get("contact_available") is True and args == {"resource_id": facts["contact_id"]}
    if capability == "service.configuration.search":
        return (facts.get("configuration_hint_available") is True and
                args == {"company_id": int(selection.client_id),
                         "name": facts["configuration_hint"], "page_size": 25})
    if capability == "service.configuration.read":
        return facts.get("configuration_available") is True and args == {"resource_id": facts["configuration_item_id"]}
    if capability == "endpoint.device.read":
        return facts.get("exact_active_ci_device") is True and args == {"resource_id": facts["device_uid"]}
    if capability == "endpoint.audit.read":
        return facts.get("exact_online_disk_device") is True and args == {"resource_id": facts["device_uid"]}
    return False


def _data(response):
    _need(isinstance(response, Mapping), "GOVERNED_READ_INVALID")
    if response.get("status") != "succeeded":
        raise RuntimeError("Governed evidence unavailable")
    evidence = response.get("evidence")
    _need(isinstance(evidence, Mapping), "GOVERNED_EVIDENCE_MISSING")
    data = evidence.get("data", evidence)
    _need(isinstance(data, Mapping), "GOVERNED_DATA_MISSING")
    return data


def _complete_collection(data, items, limit):
    _need(isinstance(items, list) and len(items) < limit, "COLLECTION_UNBOUNDED")
    for part in (data, data.get("pageDetails", {}), data.get("jasonPagination", {})):
        _need(isinstance(part, Mapping), "PAGINATION_INVALID")
        _need(not any(part.get(k) for k in ("nextPageUrl", "next_page_url", "next_cursor",
            "nextCursor", "has_more", "hasMore", "requestedLimitSatisfied")),
            "COLLECTION_INCOMPLETE")
        for key in ("total_count", "totalCount", "itemCount"):
            if key in part:
                _need(type(part[key]) is int and part[key] == len(items), "COLLECTION_INCOMPLETE")
    _need(all(isinstance(item, Mapping) for item in items), "COLLECTION_ITEM_INVALID")


def _notes(response, target):
    data = _data(response)
    notes = _note_records(response)
    _complete_collection(data, notes, 501)
    append_note_baseline(notes, ticket_id=int(target), title=TRIAGE_NOTE_TITLE)
    return notes


class _Reads:
    def __init__(self, delegate, target, require_source=lambda: None):
        self.delegate, self.target, self.client_id = delegate, target, delegate.client_id
        self.require_source = require_source

    def execute(self, capability, arguments):
        self.require_source()
        response = self.delegate.execute(capability, arguments)
        self.require_source()
        if capability == "service.ticket.notes.search":
            _notes(response, self.target)
        return response


def _one(data):
    if "items" in data:
        _complete_collection(data, data["items"], 2)
        _need(len(data["items"]) == 1, "RECORD_NOT_UNIQUE")
        return data["items"][0]
    value = data.get("item", data.get("record"))
    _need(isinstance(value, Mapping), "RECORD_MISSING")
    return value


def _source_version(ticket):
    value = ticket.get("lastTrackedModificationDateTime") or ticket.get("lastActivityDate")
    _need(isinstance(value, str) and 0 < len(value) <= 256, "SOURCE_VERSION_MISSING")
    return value


def _admission(context, ticket):
    candidate = context.candidate
    _need(isinstance(candidate, QueueCandidate)
          and candidate.resource_id == context.entry.selection.target_id
          and str(candidate.context.get("companyID")) == context.entry.selection.client_id
          and _managed_note_source(candidate.context) == _managed_note_source(ticket)
          and candidate.source_version == _source_version(ticket), "QUEUE_SOURCE_CHANGED")
    _need(callable(context.source_admission), "SOURCE_ADMISSION_UNAVAILABLE")
    reason = context.source_admission(candidate, ticket)
    _need(isinstance(reason, str) and bool(reason), "CURRENT_SOURCE_INELIGIBLE")
    return reason


def _due(value, now):
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return True
    return parsed.tzinfo is None or parsed <= now


def _producer(context):
    return {"run_id": context.run_id, "playbook_id": context.document.playbook_id,
            "version": context.document.version, "fingerprint": context.document.fingerprint,
            "client_id": context.entry.selection.client_id,
            "target_id": context.entry.selection.target_id}


def _prefix(run_id):
    return "triage:" + run_id.removeprefix("registered-ticket:") + ":"


def _run_id(context, prior, revised, previous_receipt):
    predecessor = previous_receipt["intent_fingerprint"] if previous_receipt else None
    return _prefix(context.run_id) + _digest({"before": prior, "after": revised,
                                             "predecessor": predecessor})[:32]


def _save(context, record):
    context.work_store.record_unsupported_triage(**{
        key: record.get(key) for key in ("ticket_id", "ticket_number", "source_version",
            "category", "state", "evidence", "next_step", "attempts",
            "checked_at", "next_due_at", "last_error")})


def _remember_verified(context, record, proof):
    receipt = proof["receipt"]
    body = record["evidence"].get("note_draft")
    _need(isinstance(body, str) and sha256(body.encode()).hexdigest() == receipt["body_sha256"]
          and proof["run_id"].startswith(_prefix(context.run_id))
          and record["evidence"].get("json_producer") == _producer(context)
          and record["evidence"].get("json_source_sha256") == receipt["source_identity_sha256"]
          and record["source_version"] == receipt["source_version"],
          "VERIFIED_PROVENANCE_CHANGED")
    evidence = dict(record["evidence"])
    evidence["json_note_publication"] = {"kind": "mutation", "run_id": proof["run_id"],
        "intent_fingerprint": proof["intent_fingerprint"],
        "body_sha256": receipt["body_sha256"], "source_version": record["source_version"]}
    record = {**record, "evidence": evidence}
    _save(context, record)
    context.work_store.remember_note_fingerprint(ticket_id=int(context.entry.selection.target_id),
        playbook_id=PLAYBOOK_ID, note_title=TRIAGE_NOTE_TITLE, fingerprint=receipt["body_sha256"])
    context.work_store.record_unsupported_note_delivery(
        ticket_id=int(context.entry.selection.target_id), fingerprint=receipt["body_sha256"],
        attempts=0, next_due_at=(context.now + timedelta(days=365)).isoformat(), last_error=None)


def _verify_owned_receipt(proof, notes, *, target, creator):
    receipt = proof["receipt"]
    note = exact_named_note(notes, title=TRIAGE_NOTE_TITLE)
    _need(note is not None and str(note.get("id")) == str(receipt["note_id"])
          and str(note.get("creatorResourceID")) == str(creator)
          and receipt["creator_resource_id"] == creator
          and str(note.get("ticketID")) == target and note.get("title") == TRIAGE_NOTE_TITLE
          and type(note.get("noteType")) is int and note["noteType"] == 3
          and type(note.get("publish")) is int and note["publish"] == 2
          and isinstance(note.get("description"), str)
          and sha256(note["description"].encode()).hexdigest() == receipt["body_sha256"],
          "VERIFIED_NOTE_CHANGED")
    return note


def _gather(context, ticket, reason, reads):
    facts = context.facts
    target, client = context.entry.selection.target_id, context.entry.selection.client_id
    category = category_for(str(ticket.get("title") or ""), reason,
                            str(ticket.get("description") or ""))
    contact, ci = ticket.get("contactID"), ticket.get("configurationItemID")
    contact_present, ci_present = contact not in (None, "", 0, "0"), ci not in (None, "", 0, "0")
    hint = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]{3,63})\s*[-:]\s*",
                    str(ticket.get("title") or ""))
    facts.update(verified_current_unsupported_source=True,
        contact_available=contact_present, contact_id=_positive(contact) if contact_present else None,
        configuration_available=ci_present, configuration_item_id=_positive(ci) if ci_present else None,
        device_category=category in {"windows_licensing", "rocketagent_service", "disk_capacity", "user_device_settings"},
        configuration_hint_available=category == "user_device_settings" and not ci_present and hint is not None,
        configuration_hint=hint.group(1) if hint else None,
        exact_active_ci_device=False, exact_online_disk_device=False)
    engine = JsonPlaybookInterpreter(context.document)
    cursor = engine.next_step("read_ticket")

    def read(capability, arguments):
        nonlocal cursor
        instruction = engine.instruction(step_id=cursor, facts=facts)
        expected = dict(arguments)
        if capability == "service.ticket.notes.search":
            expected = {"ticket_id": target}
        _need(instruction.step_type == "diagnostic" and instruction.capability == capability
              and instruction.arguments == expected and not instruction.approval_required,
              "DECLARED_READ_GRAPH_CHANGED")
        optional = capability in {"service.contact.read", "service.configuration.search"}
        _need((engine._steps[instruction.step_id].get("optional_evidence") is True) == optional,
              "OPTIONAL_EVIDENCE_CONTRACT_CHANGED")
        cursor = engine.next_step(instruction.step_id)
        response = reads.execute(capability, instruction.arguments)
        data = _data(response)
        if capability == "service.ticket.notes.search":
            return {"items": _notes(response, target)}
        if capability == "service.configuration.search":
            entries = data.get("items")
            _complete_collection(data, entries, 25)
            ids = [_positive(row.get("id")) for row in entries]
            _need(len(ids) == len(set(ids)) and all(str(row.get("companyID")) == client
                  for row in entries), "HINT_SEARCH_CLIENT_CHANGED")
        elif capability == "service.configuration.read":
            record = _one(data)
            if (str(record.get("id")) != str(facts["configuration_item_id"])
                    or str(record.get("companyID")) != client or record.get("isActive") is not True):
                raise ValueError("configuration_identity_unverified")
            uid = str(record.get("referenceNumber") or "").strip()
            if uid:
                _need(len(uid) <= 128 and not any(ch.isspace() or ord(ch) < 32 for ch in uid),
                      "DEVICE_UID_INVALID")
                facts.update(exact_active_ci_device=True, device_uid=uid,
                    device_hostname=str(record.get("rmmDeviceAuditHostname") or
                        record.get("dattoHostname") or record.get("referenceTitle") or "").strip())
        elif capability == "endpoint.device.read":
            record = _one(data)
            uid = str(record.get("resource_id") or record.get("uid") or record.get("deviceUid") or "")
            hostname = str(record.get("hostname") or record.get("hostName") or record.get("name") or "")
            if uid != facts["device_uid"] or (record.get("companyID") is not None
                    and str(record["companyID"]) != client):
                raise ValueError("endpoint_identity_mismatch")
            if facts["device_hostname"] and hostname.casefold() != facts["device_hostname"].casefold():
                raise ValueError("endpoint_hostname_mismatch")
            facts["exact_online_disk_device"] = category == "disk_capacity" and record.get("online") is True
        return data

    result = gather(ticket_id=int(target), company_id=int(client),
        configuration_item_id=facts["configuration_item_id"], ticket_snapshot=ticket,
        title=str(ticket.get("title") or ""), unsupported_reason=reason, read=read)
    terminal = engine.instruction(step_id=cursor,
        facts={**facts, "verified_managed_note_disposition": "current"})
    _need(terminal.step_id == "current" and terminal.step_type == "complete",
          "DIAGNOSTIC_GRAPH_INCOMPLETE")
    return result


def _investigate(context, ticket, reason, reads, previous):
    category = category_for(str(ticket.get("title") or ""), reason,
                            str(ticket.get("description") or ""))
    attempts, error = 0, None
    try:
        result = _gather(context, ticket, reason, reads)
        category, state, next_step = result.category, result.state, result.next_step
        evidence = {"triage_logic_version": UNSUPPORTED_TRIAGE_LOGIC_VERSION,
                    "read_only_investigation": True, "admission_reason": reason, **dict(result.evidence)}
        if reason == "playbook_not_promoted":
            evidence["remediation_promotion_required"] = True
            if state in {"needs_playbook_review", "read_only_assessed"}:
                state = "needs_playbook_promotion"
            next_step = ("A matching remediation playbook exists but is not owner-promoted for "
                "this exact scope. Read-only investigation may continue; do not execute or "
                "claim the ticket. " + next_step)
        delay = (timedelta(hours=24) if state == "read_only_assessed" else
                 timedelta(hours=4) if state in {"needs_playbook_promotion", "needs_device_identity",
                    "needs_company_identity"} else
                 timedelta(minutes=15) if state == "waiting_device_access" else timedelta(hours=1))
    except JsonShadowBoundaryError:
        raise
    except Exception as exc:
        context.require_current()
        attempts = int(previous.get("attempts") or 0) + 1 if previous else 1
        error = type(exc).__name__
        code = str(exc).upper()
        evidence = {"ticket_id": int(context.entry.selection.target_id),
                    "triage_logic_version": UNSUPPORTED_TRIAGE_LOGIC_VERSION, "admission_reason": reason}
        if code in {"TICKET_READBACK_MISMATCH", "TICKET_COMPANY_MISMATCH", "CONTACT_IDENTITY_UNVERIFIED"}:
            state, delay = "needs_company_identity", timedelta(hours=4)
        elif code in {"TICKET_CI_MISMATCH", "CONFIGURATION_IDENTITY_UNVERIFIED",
                      "ENDPOINT_IDENTITY_MISMATCH", "ENDPOINT_HOSTNAME_MISMATCH"}:
            state, delay = "needs_device_identity", timedelta(hours=4)
        elif "INFORMATION_RELEASE_DENIED" in code or "AUTHORIZATION" in code:
            state, delay = "governance_blocked", timedelta(hours=24)
        elif attempts >= 3:
            state, delay = "needs_human_review", timedelta(hours=4)
        else:
            state, delay = "read_failed_retry", timedelta(minutes=min(60, 5 * 2**min(attempts-1, 4)))
        next_step = "Governed evidence could not be verified. Preserve the ticket for bounded recheck or technician review."
    evidence["json_producer"] = _producer(context)
    evidence["json_source_sha256"] = _digest(_managed_note_source(ticket))
    evidence["note_draft"] = render_triage_note(ticket_number=str(ticket.get("ticketNumber") or ""),
        state=state, category=category, evidence=evidence, next_step=next_step)
    return {"ticket_id": int(context.entry.selection.target_id),
        "ticket_number": str(ticket.get("ticketNumber") or ""), "source_version": _source_version(ticket),
        "category": category, "state": state, "evidence": evidence, "next_step": next_step,
        "attempts": attempts, "checked_at": context.now.isoformat(),
        "next_due_at": (context.now + delay).isoformat(), "last_error": error}


def execute_triage_note(context):
    selection, document = context.entry.selection, context.document
    validate_triage_context(context.entry)
    _need(document.playbook_id == PLAYBOOK_ID
          and document.payload["trigger"].get("exact_ticket_ids") == [143305, 143272],
          "DOCUMENT_PILOT_CHANGED")
    target, client = selection.target_id, selection.client_id
    creator = _positive(dict(context.entry.selector_context)["creator_resource_id"])
    _need(not context.facts, "INITIAL_FACTS_NOT_EMPTY")
    context.facts.update(ticket_id=int(target), target_id=target, client_id=client, company_id=int(client))
    selector = _note_ticket_selector(document, client_id=client, target_id=target)
    proof = context.checkpoint.latest_managed_note_receipt(document=document, client_id=client, target_id=target)
    pending = context.checkpoint.pending_managed_note(document=document, client_id=client, target_id=target)
    recovered = 0
    if pending is not None:
        _need(pending.evidence_binding["creator_resource_id"] == creator
              and pending.run_id == _run_id(context, pending.evidence_binding["prior_sha256"],
                  pending.evidence_binding["revised_sha256"], proof), "PENDING_REVIEW_CHANGED")
        if not reconcile_projected_managed_note(plan=pending, document=document,
                checkpoint=context.checkpoint,
                read_port=_Reads(context.recovery_reads(pending), target)):
            return {"status": "indeterminate", "provider_call_attempted": False}
        proof = context.checkpoint.latest_managed_note_receipt(document=document, client_id=client, target_id=target)
        recovered = 1
    previous = context.work_store.unsupported_triage(int(target))
    if (proof is not None and previous is not None
            and previous["evidence"].get("json_producer") == _producer(context)
            and previous["source_version"] == proof["receipt"]["source_version"]
            and previous["evidence"].get("json_source_sha256") == proof["receipt"]["source_identity_sha256"]
            and isinstance(previous["evidence"].get("note_draft"), str)
            and sha256(previous["evidence"]["note_draft"].encode()).hexdigest() == proof["receipt"]["body_sha256"]):
        _remember_verified(context, previous, proof)
    if context.candidate is None:
        return {"status": "not_in_current_queue", "recovered_writes": recovered}
    reads = _Reads(context.reads, target)
    ticket = _note_read_ticket(reads, selector=selector, client_id=client, target_id=target)
    reason = _admission(context, ticket)
    def require_source():
        _need(_admission(context, ticket) == reason, "SOURCE_ADMISSION_CHANGED")
    reads.require_source = require_source
    previous = context.work_store.unsupported_triage(int(target))
    cached = (previous is not None and previous.get("source_version") == _source_version(ticket)
        and previous.get("ticket_number") == ticket.get("ticketNumber")
        and previous["evidence"].get("triage_logic_version") == UNSUPPORTED_TRIAGE_LOGIC_VERSION
        and previous["evidence"].get("json_producer") == _producer(context)
        and previous["evidence"].get("json_source_sha256") == _digest(_managed_note_source(ticket))
        and previous["evidence"].get("admission_reason") == reason
        and not _due(previous.get("next_due_at"), context.now))
    record = previous if cached else _investigate(context, ticket, reason, reads, previous)
    context.require_current()
    current = _note_read_ticket(reads, selector=selector, client_id=client, target_id=target)
    _need(current == ticket and _admission(context, current) == reason, "SOURCE_CHANGED_DURING_EVIDENCE")
    if not cached:
        _save(context, record)
    if (record["state"] in {"read_failed_retry", "governance_blocked"}
            or record["evidence"].get("company_verified") is not True):
        return {"status": record["state"], "provider_call_attempted": False, "recovered_writes": recovered}
    body = record["evidence"].get("note_draft")
    _need(isinstance(body, str) and body.startswith("JASON READ-ONLY INVESTIGATION"),
          "NOTE_DRAFT_INVALID")
    notes_response = reads.execute("service.ticket.notes.search", {"ticket_id": target})
    notes = _notes(notes_response, target)
    owned = context.work_store.last_note_fingerprint(int(target), PLAYBOOK_ID, TRIAGE_NOTE_TITLE)
    if proof is not None:
        _verify_owned_receipt(proof, notes, target=target, creator=creator)
        _need(proof["run_id"].startswith(_prefix(context.run_id)), "VERIFIED_REVIEW_CHANGED")
        owned = proof["receipt"]["body_sha256"]
        # Original effect verification may precede the cache write after a crash.
        if (owned == sha256(body.encode()).hexdigest()
                and record["source_version"] == proof["receipt"]["source_version"]
                and record["evidence"].get("json_source_sha256") == proof["receipt"]["source_identity_sha256"]):
            _remember_verified(context, record, proof)
    projection = plan_managed_internal_note(ticket_id=int(target), title=TRIAGE_NOTE_TITLE,
        body=body, notes_response=notes_response, creator_resource_id=creator, last_owned_sha256=owned)
    if projection.disposition == "current":
        if (proof is None or proof["receipt"]["source_version"] != record["source_version"]
                or proof["receipt"]["source_identity_sha256"] != record["evidence"]["json_source_sha256"]):
            publication = record["evidence"].get("json_note_publication", {})
            observed = None
            if publication.get("kind") == "observation":
                observed = read_managed_note_observation(checkpoint=context.checkpoint,
                    observation_id=publication["observation_id"], document=document,
                    producer_run_id=context.run_id, client_id=client, target_id=target)
                _need(observed["source_version"] == record["source_version"]
                      and observed["receipt"]["body_sha256"] == projection.revised_sha256,
                      "OBSERVED_SOURCE_CHANGED")
            if observed is None:
                observed = observe_current_managed_note(document=document, producer_run_id=context.run_id,
                    client_id=client, target_id=target, source_version=record["source_version"],
                    source_snapshot=ticket, body=body, creator_resource_id=creator,
                    last_owned_sha256=owned, read_port=reads, state_path=context.work_store.path)
                context.require_current()
                evidence = {**record["evidence"], "json_note_publication": {
                    "kind": "observation", "observation_id": observed["observation_id"],
                    "body_sha256": projection.revised_sha256, "source_version": record["source_version"]}}
                _save(context, {**record, "evidence": evidence})
        return {"status": "current", "provider_call_attempted": False, "recovered_writes": recovered}
    delivery = context.work_store.unsupported_note_delivery(int(target))
    if (delivery and delivery["fingerprint"] == projection.revised_sha256
            and not _due(delivery["next_due_at"], context.now)):
        return {"status": "waiting_note_recheck", "provider_call_attempted": False}
    if not context.can_start_action():
        return {"status": "waiting_action_budget", "provider_call_attempted": False}
    attempts = int(delivery["attempts"]) + 1 if delivery and delivery["fingerprint"] == projection.revised_sha256 else 1
    class SourceActions:
        client_id = client
        def _standing_policy(self, scope, capability):
            require_source()
            return context.actions._standing_policy(scope, capability)
        def execute(self, scope, capability, arguments):
            require_source()
            return context.actions.execute(scope, capability, arguments)
    actions = SourceActions()
    try:
        require_source()
        plan = build_projected_managed_note_plan(document=document, projection=projection,
            run_id=_run_id(context, projection.prior_sha256, projection.revised_sha256, proof),
            client_id=client, target_id=target, source_snapshot=ticket,
            creator_resource_id=creator, actions=actions)
        result = dispatch_projected_managed_note_once(plan=plan, document=document,
            checkpoint=context.checkpoint, actions=actions, read_port=reads)
        context.require_current()
        if result["state"] == "verified":
            proof = context.checkpoint.latest_managed_note_receipt(document=document, client_id=client, target_id=target)
            _remember_verified(context, record, proof)
            return {"status": "verified", "provider_call_attempted": result["provider_call_attempted"],
                    "recovered_writes": recovered}
        error = "UnverifiedProviderEffect"
    except Exception as exc:
        error = type(exc).__name__
        result = {"provider_call_attempted": False}
    context.work_store.record_unsupported_note_delivery(ticket_id=int(target),
        fingerprint=projection.revised_sha256, attempts=attempts,
        next_due_at=(context.now + timedelta(minutes=min(60, 5 * 2**min(attempts-1, 4)))).isoformat(),
        last_error=error)
    pending = context.checkpoint.pending_managed_note(document=document, client_id=client, target_id=target)
    return {"status": "indeterminate" if pending is not None else "waiting_note_recheck",
            "provider_call_attempted": result["provider_call_attempted"], "recovered_writes": recovered}


def triage_note_binding():
    from .json_registered_ticket_worker import RegisteredTicketBinding
    return RegisteredTicketBinding(playbook_id=PLAYBOOK_ID, read_capabilities=READS,
        action_capabilities=WRITES, validate_context=validate_triage_context,
        execute=execute_triage_note, verify_read=verify_triage_read, reads_require_action_promotion=False,
        read_policy_requirements=(("service.contact.read", "autonomous-ticket-contact-context-read-v1"),))


def triage_note_dependency(context):
    """Resolve an original mutation or read-only producer proof for handoff."""
    _need(callable(context.prerequisite), "PREREQUISITE_PORT_UNAVAILABLE")
    prerequisite = context.prerequisite(PLAYBOOK_ID)
    record = context.work_store.unsupported_triage(int(context.entry.selection.target_id))
    evidence = record.get("evidence", {}) if isinstance(record, Mapping) else {}
    has_json = "json_producer" in evidence or "json_note_publication" in evidence
    if prerequisite is None:
        _need(not has_json, "PRODUCER_SELECTION_REMOVED")
        return None, lambda: None
    _need(isinstance(record, Mapping) and isinstance(evidence, Mapping), "PRODUCER_RECEIPT_REQUIRED")
    expected = {"run_id": prerequisite.run_id, "playbook_id": PLAYBOOK_ID,
        "version": prerequisite.document.version, "fingerprint": prerequisite.document.fingerprint,
        "client_id": context.entry.selection.client_id, "target_id": context.entry.selection.target_id}
    _need(evidence.get("json_producer") == expected, "PRODUCER_REVIEW_CHANGED")
    publication = evidence.get("json_note_publication")
    _need(isinstance(publication, Mapping), "PRODUCER_RECEIPT_REQUIRED")

    def proof_now():
        if publication.get("kind") == "observation":
            return read_managed_note_observation(checkpoint=context.checkpoint,
                observation_id=publication["observation_id"], document=prerequisite.document,
                producer_run_id=prerequisite.run_id, client_id=expected["client_id"], target_id=expected["target_id"])
        _need(publication.get("kind") == "mutation", "PRODUCER_PROOF_KIND_INVALID")
        return context.checkpoint.latest_managed_note_receipt(document=prerequisite.document,
            client_id=expected["client_id"], target_id=expected["target_id"])

    proof = proof_now()
    _need(proof is not None, "PRODUCER_RECEIPT_REQUIRED")
    receipt, body = proof["receipt"], evidence.get("note_draft")
    if publication["kind"] == "mutation":
        _need(proof["run_id"].startswith(_prefix(prerequisite.run_id)) and publication == {
            "kind": "mutation", "run_id": proof["run_id"],
            "intent_fingerprint": proof["intent_fingerprint"], "body_sha256": receipt["body_sha256"],
            "source_version": record["source_version"]}, "PRODUCER_PROVENANCE_CHANGED")
        proof_id, proof_run = proof["intent_fingerprint"], proof["run_id"]
    else:
        _need(publication == {"kind": "observation", "observation_id": proof["observation_id"],
            "body_sha256": receipt["body_sha256"], "source_version": record["source_version"]},
            "PRODUCER_PROVENANCE_CHANGED")
        proof_id, proof_run = proof["observation_id"], proof["producer_run_id"]
    _need(isinstance(body, str) and sha256(body.encode()).hexdigest() == receipt["body_sha256"]
          and evidence.get("json_source_sha256") == receipt["source_identity_sha256"]
          and record["source_version"] == receipt["source_version"]
          and receipt["creator_resource_id"] == int(dict(prerequisite.entry.selector_context)["creator_resource_id"]),
          "PRODUCER_PROVENANCE_CHANGED")
    dependency = {"kind": "verified_managed_note_dependency_v1", **expected,
        "note_run_id": proof_run, "note_proof_kind": publication["kind"], "note_proof_id": proof_id,
        "note_proof_sha256": _digest(proof), "note_id": receipt["note_id"],
        "note_creator_id": receipt["creator_resource_id"], "body_sha256": receipt["body_sha256"],
        "source_version": record["source_version"], "source_identity_sha256": receipt["source_identity_sha256"],
        "stable_source_sha256": receipt["stable_source_sha256"]}

    def current():
        prerequisite.require_current()
        current_record = context.work_store.unsupported_triage(int(context.entry.selection.target_id))
        _need(proof_now() == proof and current_record == record, "PRODUCER_PROVENANCE_CHANGED")
    current()
    return dependency, current
