"""Full offline-ticket augmentation on the existing registered worker cadence.

The JSON graph declares every read, bounded peer refresh and note action. Pure
legacy evidence/classification/rendering remains shared; current reviewed scope,
governed ports and the existing durable note claim are independent controls.
"""
from __future__ import annotations

from hashlib import sha256
import re
from typing import Mapping

from autonomous_remediation.autonomous_queue_worker import QueueCandidate
from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.offline_ticket_augmentation import is_offline_ticket
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from autonomous_remediation.playbook_ticket_evidence import exact_ticket_search_record
from .autonomy_worker_runtime import (
    OperationalAutonomyMaintenance, OFFLINE_AUGMENTATION_RECHECK_SECONDS,
    OFFLINE_AUGMENTATION_WITNESS_COMMAND,
)
from .json_governed_mutation_bridge import (
    _digest, _note_lifecycle, _note_read_ticket, _note_records, _note_ticket_selector,
    build_projected_managed_note_plan, dispatch_projected_managed_note_once,
    reconcile_projected_managed_note,
)
from .json_internal_note_projection import append_note_baseline, plan_append_internal_note
from .json_offline_context_facts import (
    _provider_data, offline_assessment_facts, offline_site_id,
    offline_site_witnesses, reduce_offline_context_shadow,
)
from .technical_notes import TechnicalNote, canonical_title, render_technical_note

PLAYBOOK_ID = "offline_ticket_context_augmentation"
READS = frozenset({
    "service.ticket.search", "service.ticket.notes.search", "service.configuration.read",
    "endpoint.device.read", "backup.endpoint.asset.search", "endpoint.device.search",
    "endpoint.powershell.read",
})
WRITES = frozenset({"service.ticket.note.create"})


def _need(condition, reason):
    if not condition:
        raise JsonShadowBoundaryError("JSON_OFFLINE_" + reason)


def _positive(value):
    _need(type(value) in {int, str} and re.fullmatch(r"[1-9][0-9]{0,18}", str(value))
          and int(value) <= 2**63-1, "IDENTITY_INVALID")
    return int(value)


def validate_offline_context(entry):
    selector = dict(entry.selector_context)
    _need(set(selector) == {"target_type", "legacy_ticket_hold", "creator_resource_id"}
          and selector["target_type"] == "ticket" and selector["legacy_ticket_hold"] == "true",
          "REVIEWED_CONTEXT_INVALID")
    for value in (entry.selection.target_id, entry.selection.client_id, selector["creator_resource_id"]):
        _positive(value)
    _need(entry.selection.allowed_read_capabilities == READS, "READ_SCOPE_CHANGED")


def verify_offline_read(context, capability, arguments):
    selection, facts = context.entry.selection, context.facts
    args = dict(arguments)
    if capability == "service.ticket.search":
        return args == {"resource_id":int(selection.target_id), "page_size":2}
    if capability == "service.ticket.notes.search":
        return args in ({"ticket_id":selection.target_id}, {"ticket_id":int(selection.target_id)})
    if capability == "service.configuration.read":
        return (facts.get("configuration_item_available") is True and
                args == {"resource_id":facts.get("configuration_item_id")})
    if capability == "endpoint.device.read":
        permitted = set(facts.get("peer_candidate_ids", ()))
        if facts.get("exact_active_same_company_ci") is True:
            permitted.add(facts.get("device_uid"))
        return set(args) == {"resource_id"} and args["resource_id"] in permitted
    if capability == "backup.endpoint.asset.search":
        return (facts.get("exact_target_device_identity") is True and
                args == {"company_id":int(selection.client_id),
                         "name":facts.get("device_hostname"), "page_size":100})
    if capability == "endpoint.device.search":
        return (facts.get("exact_site_identity") is True and
                args == {"site":facts.get("site_name")})
    if capability == "endpoint.powershell.read":
        return (facts.get("active_witness_required") is True and
                args == {"device_uid":facts.get("witness_uid"),
                         "command":OFFLINE_AUGMENTATION_WITNESS_COMMAND, "timeout_seconds":30})
    return False


def _source_version(ticket):
    return str(ticket.get("lastTrackedModificationDateTime") or
               ticket.get("lastActivityDate") or "").strip() or None


def _candidate(context):
    item, selected = context.candidate, context.entry.selection
    if item is None:
        return None
    _need(isinstance(item, QueueCandidate) and str(item.resource_id) == selected.target_id
          and str(item.context.get("id")) == selected.target_id
          and str(item.context.get("companyID")) == selected.client_id,
          "QUEUE_SCOPE_CHANGED")
    label = str(item.context.get("_jason_source_status_label") or "").strip().casefold()
    if (not label or label in {"complete", "completed", "closed", "resolved", "cancelled", "canceled"}
            or str(item.context.get("status") or "").casefold() in {"complete", "5"}
            or not str(item.source_queue).strip()):
        return None
    try:
        ci = int(item.context.get("configurationItemID") or 0)
    except (TypeError, ValueError):
        ci = 0
    if not is_offline_ticket(title=str(item.context.get("title") or ""),
            description=str(item.context.get("description") or ""), has_device_context=ci > 0):
        return None
    _need((str(item.source_version or "").strip() or None) == _source_version(item.context),
          "QUEUE_SOURCE_VERSION_CHANGED")
    return item


def _due(context, candidate, cadence):
    state = context.work_store.augmentation_state(int(context.entry.selection.target_id), PLAYBOOK_ID)
    if state is None or (str(state.get("source_version") or "").strip() or None) != candidate.source_version:
        return True
    checked = OperationalAutonomyMaintenance._parse_iso_timestamp(state.get("checked_at"))
    return checked is None or checked > context.now or (context.now-checked).total_seconds() >= cadence


def _remember(context, *, source_version, classification, fingerprint):
    context.require_current()
    context.work_store.remember_augmentation_state(ticket_id=int(context.entry.selection.target_id),
        augmentation_id=PLAYBOOK_ID, source_version=source_version,
        classification=classification, evidence_fingerprint=fingerprint)


def _remember_verified(context, state):
    context.require_current()
    context.work_store.remember_note_fingerprint(int(context.entry.selection.target_id), PLAYBOOK_ID,
        canonical_title("technical_review"), state["material_fingerprint"])
    _remember(context, source_version=state["source_version"],
        classification=state["classification"], fingerprint=state["material_fingerprint"])


def _plan_run_id(context, baseline, state, revised):
    return "offline:" + _digest({"review":context.run_id, "document":context.document.fingerprint,
        "client":context.entry.selection.client_id, "target":context.entry.selection.target_id,
        "baseline":list(baseline), "state":dict(state), "body":revised})


def _read(context, instruction, expected_id, capability, arguments, *, optional=False):
    _need(instruction.step_id == expected_id and instruction.step_type == "diagnostic"
          and instruction.capability == capability and instruction.arguments == arguments
          and not instruction.approval_required, "DECLARED_READ_GRAPH_CHANGED")
    raw = next(row for row in context.document.payload["steps"] if row["id"] == expected_id)
    _need((raw.get("optional_evidence") is True) == optional, "OPTIONAL_READ_CONTRACT_CHANGED")
    try:
        response = context.reads.execute(capability, arguments)
    except JsonShadowBoundaryError:
        raise
    except Exception:
        context.require_current()
        if not optional:
            raise
        return None
    context.require_current()
    if optional and (not isinstance(response, Mapping) or response.get("status") != "succeeded"):
        return None
    _need(isinstance(response, Mapping) and response.get("status") == "succeeded", "GOVERNED_READ_FAILED")
    return response


def _backup_collection_complete(data, item_count):
    """Raw provider paging must not hide a second matching DEB asset."""
    pending = [data]
    for _ in range(16):
        if not pending:
            return True
        part = pending.pop()
        if not isinstance(part, Mapping):
            return False
        for key in ("nextPageUrl", "next_page_url", "next_cursor", "nextCursor",
                    "next_page", "nextPage", "next"):
            if key in part and part[key] is not None and part[key] != "":
                return False
        for key in ("has_more", "hasMore", "has_next", "hasNext", "requestedLimitSatisfied"):
            if key in part and part[key] is not False:
                return False
        for key in ("total_count", "totalCount", "total_records", "totalRecords",
                    "total", "itemCount", "count"):
            if key in part and (type(part[key]) is not int or part[key] != item_count):
                return False
        for key in ("page_number", "pageNumber", "current_page", "currentPage",
                    "total_pages", "totalPages", "page_count", "pageCount"):
            if key in part and (type(part[key]) is not int or part[key] != 1):
                return False
        for key in ("pageDetails", "page_details", "pagination", "jasonPagination",
                    "paging", "meta", "links"):
            if key in part:
                pending.append(part[key])
    return False


def _inventory(response, facts, *, limit, inventory_limit):
    if response is None:
        return []
    data = _provider_data(response)
    peers = data.get("resource_matches")
    _need(isinstance(peers, list) and len(peers) <= inventory_limit, "PEER_INVENTORY_UNBOUNDED")
    # Do not treat a partial provider list as a complete negative site witness.
    for part in (data, data.get("provider_data", {})):
        _need(isinstance(part, Mapping), "PEER_PAGINATION_INVALID")
        _need(not any(part.get(key) for key in (
            "nextPageUrl", "next_page_url", "next_cursor", "nextCursor", "has_more", "hasMore")),
            "PEER_INVENTORY_INCOMPLETE")
        page = part.get("pageDetails", {})
        _need(isinstance(page, Mapping) and not page.get("nextPageUrl"),
              "PEER_INVENTORY_INCOMPLETE")
    seen = set()
    for row in peers:
        _need(isinstance(row, Mapping), "PEER_RECORD_INVALID")
        uid = str(row.get("resource_id") or row.get("uid") or row.get("deviceUid") or "").strip()
        _need(uid and uid not in seen and offline_site_id(row) == facts["site_uid"],
              "PEER_INVENTORY_IDENTITY_CHANGED")
        seen.add(uid)
        for key in ("companyID", "company_id"):
            _need(row.get(key) is None or str(row[key]) == facts["client_id"], "PEER_CLIENT_CHANGED")
    # Match the legacy bounded witness sample; unused records cannot authorize
    # additional reads, and every returned identity is still client/site checked.
    selected = peers[:limit]
    offline_site_witnesses(selected, facts)
    return [dict(peer) for peer in selected if str(
        peer.get("resource_id") or peer.get("uid") or peer.get("deviceUid")) != facts["device_uid"]]


def _prepare_witness(facts, peers):
    facts["active_witness_required"] = False
    facts.pop("witness_uid", None)
    for witness in offline_site_witnesses([peer for peer in peers if peer is not None], facts):
        if witness.role == "server" and witness.fixed and not witness.mobile and witness.online is True:
            facts.update(active_witness_required=True, witness_uid=witness.device_uid)
            return


def _verified_receipt_note(receipt, notes, *, creator, ticket_id):
    if receipt is None:
        return
    exact = [note for note in notes if str(note.get("id")) == str(receipt["note_id"])]
    _need(len(exact) == 1, "VERIFIED_NOTE_ID_CHANGED")
    note = exact[0]
    _need(str(note.get("ticketID")) == str(ticket_id)
          and str(note.get("creatorResourceID")) == str(creator)
          and receipt["creator_resource_id"] == creator
          and note.get("title") == receipt["title"]
          and type(note.get("noteType")) is int and note["noteType"] == 3
          and type(note.get("publish")) is int and note["publish"] == 2
          and isinstance(note.get("description"), str)
          and sha256(note["description"].encode()).hexdigest() == receipt["body_sha256"],
          "VERIFIED_NOTE_CHANGED")


def _note_body(ticket, facts):
    return render_technical_note(TechnicalNote(
        kind="technical_review", status="Offline Context Assessed",
        issue=str(ticket.get("title") or "Offline endpoint availability"),
        scope=[f"Ticket={ticket.get('ticketNumber') or ticket['id']}",
               f"CompanyID={ticket['companyID']}", f"Device={facts['device_hostname']}",
               f"Site={facts.get('site_name') or 'not resolved'}"],
        findings=[facts["legacy_readonly_note_preview"]],
        evidence=[f"Classification={facts['classification']}",
                  f"DRMMOnline={facts.get('target_drmm_online')}",
                  f"DEBOnline={facts.get('target_deb_online')}",
                  f"SiteWitnessCount={facts['witness_count']}"],
        actions_taken=["No endpoint remediation performed; this note records read-only availability correlation."],
        verification=["Provider availability evidence was classified and fingerprinted."],
        next_action="Continue according to the ticket playbook; this augmentation does not broaden execution authority.",
        jason_state=[f"Playbook={PLAYBOOK_ID}", "Phase=offline_context_augmentation",
                     f"Classification={facts['classification']}"]))


def execute_offline_context(context):
    validate_offline_context(context.entry)
    context.require_current()
    document, selected, facts = context.document, context.entry.selection, context.facts
    _need(document.playbook_id == PLAYBOOK_ID and not facts, "DOCUMENT_OR_INITIAL_FACTS_CHANGED")
    expected = document.payload["expected_state"]
    state_model = document.payload["state_model"]
    cadence = state_model.get("cadence_seconds")
    limit = expected.get("max_peer_records")
    inventory_limit = expected.get("max_peer_inventory_records")
    _need(type(cadence) is int and OFFLINE_AUGMENTATION_RECHECK_SECONDS <= cadence <= 86400
          and type(limit) is int and 1 <= limit <= 20
          and type(inventory_limit) is int and limit <= inventory_limit <= 1000
          and state_model.get("max_peer_refresh_reads") == 20
          and expected.get("max_active_witness_reads") == 1
          and expected.get("note_mode") == "append_history"
          and expected.get("append_note_title") == canonical_title("technical_review"),
          "REVIEWED_LIMITS_OR_NOTE_CHANGED")
    creator = _positive(dict(context.entry.selector_context)["creator_resource_id"])
    target, client = selected.target_id, selected.client_id
    facts.update(client_id=client, target_id=target, ticket_id=int(target), company_id=int(client),
        witness_command=OFFLINE_AUGMENTATION_WITNESS_COMMAND, peer_candidate_ids=(),
        exact_site_identity=False, active_witness_required=False, target_deb_online=None)
    for i in range(1, 21):
        facts[f"peer_{i}_refresh_required"] = False
    selector = _note_ticket_selector(document, client_id=client, target_id=target)
    pending = context.checkpoint.pending_managed_note(document=document, client_id=client, target_id=target)
    if pending is not None:
        binding = pending.evidence_binding
        _need("append_baseline" in binding and binding["creator_resource_id"] == creator
              and pending.run_id == _plan_run_id(context, binding["append_baseline"],
                    binding["append_state"], binding["revised_sha256"]), "PENDING_REVIEW_CHANGED")
        if not reconcile_projected_managed_note(plan=pending, document=document,
                checkpoint=context.checkpoint, read_port=context.recovery_reads(pending)):
            return {"status":"indeterminate", "provider_call_attempted":False}
        receipt = context.checkpoint.latest_append_note_receipt(
            document=document, client_id=client, target_id=target)
        _need(receipt is not None, "RECOVERY_RECEIPT_MISSING")
        _remember_verified(context, receipt["append_state"])
        return {"status":"verified", "provider_call_attempted":False, "recovered_writes":1}
    candidate = _candidate(context)
    if candidate is None:
        return {"status":"not_in_current_queue", "provider_call_attempted":False}
    if not _due(context, candidate, cadence):
        return {"status":"not_due", "provider_call_attempted":False}

    engine, cursor, seen = JsonPlaybookInterpreter(document), document.entry_step, set()
    ticket, peers, live_uid, active_attempted = None, [], None, False
    classification, fingerprint, persist = "identity_unavailable", "", True
    try:
        for _ in range(len(document.payload["steps"])+1):
            if facts.get("exact_site_identity"):
                _prepare_witness(facts, peers)
            instruction = engine.instruction(step_id=cursor, facts=facts)
            if instruction.terminal:
                _need(instruction.step_id in {"unrelated_ticket", "inconclusive"},
                      "EARLY_TERMINAL_CHANGED")
                return {"status":instruction.step_id, "provider_call_attempted":False}
            step = instruction.step_id
            _need(step not in seen, "READ_REPEATED")
            seen.add(step)
            if step == "read_ticket":
                response = _read(context, instruction, step, "service.ticket.search",
                    {"resource_id":int(target), "page_size":2})
                ticket = exact_ticket_search_record(response, ticket_id=target, client_id=client)
                _need(_note_lifecycle(ticket) == _note_lifecycle(candidate.context)
                      and _source_version(ticket) == candidate.source_version, "QUEUE_SNAPSHOT_CHANGED")
                facts.update(reduce_offline_context_shadow("service.ticket.search", response, facts, at=context.now))
                facts["company_id"] = int(client)
                facts["configuration_item_available"] = facts["configuration_item_id"] > 0
                facts["offline_trigger_matched"] = is_offline_ticket(
                    title=str(ticket.get("title") or ""), description=str(ticket.get("description") or ""),
                    has_device_context=facts["configuration_item_available"])
            elif step == "read_ci":
                response = _read(context, instruction, step, "service.configuration.read",
                    {"resource_id":facts["configuration_item_id"]})
                facts.update(reduce_offline_context_shadow("service.configuration.read", response, facts, at=context.now))
            elif step == "read_target":
                response = _read(context, instruction, step, "endpoint.device.read",
                    {"resource_id":facts["device_uid"]})
                facts.update(reduce_offline_context_shadow("endpoint.device.read", response, facts,
                    at=context.now, require_site_identity=False))
                facts["exact_site_identity"] = bool(facts.get("site_name") and facts.get("site_uid"))
            elif step == "read_backup":
                response = _read(context, instruction, step, "backup.endpoint.asset.search",
                    {"company_id":int(client), "name":facts["device_hostname"], "page_size":100}, optional=True)
                if response is not None:
                    data = _provider_data(response)
                    items = data.get("items")
                    # A full requested page cannot prove that an unseen second
                    # asset would not make the hostname selection ambiguous.
                    if isinstance(items, list) and len(items) < 100:
                        for item in items:
                            _need(isinstance(item, Mapping), "DEB_ITEM_INVALID")
                            for key in ("companyID", "company_id"):
                                _need(item.get(key) is None or str(item[key]) == client, "DEB_CLIENT_CHANGED")
                        if _backup_collection_complete(data, len(items)):
                            facts.update(reduce_offline_context_shadow(
                                "backup.endpoint.asset.search", response, facts, at=context.now))
            elif step == "read_peers":
                response = _read(context, instruction, step, "endpoint.device.search",
                    {"site":facts["site_name"]}, optional=True)
                peers = _inventory(response, facts, limit=limit, inventory_limit=inventory_limit)
                witnesses = offline_site_witnesses(peers, facts)
                facts["peer_candidate_ids"] = tuple(w.device_uid for w in witnesses)
                for i, witness in enumerate(witnesses, 1):
                    facts[f"peer_{i}_uid"] = witness.device_uid
                    facts[f"peer_{i}_refresh_required"] = witness.role == "unknown" or witness.online is None
            elif re.fullmatch(r"read_peer_(?:[1-9]|1[0-9]|20)", step):
                index = int(step.rsplit("_", 1)[1])-1
                _need(index < len(peers) and peers[index] is not None
                      and facts.get(f"peer_{index+1}_refresh_required") is True, "PEER_SLOT_CHANGED")
                before = offline_site_witnesses([peers[index]], facts)[0]
                response = _read(context, instruction, step, "endpoint.device.read",
                    {"resource_id":before.device_uid}, optional=True)
                if response is None:
                    peers[index] = None
                else:
                    evidence = response.get("evidence")
                    record = evidence.get("record") if isinstance(evidence, Mapping) else None
                    _need(isinstance(record, Mapping), "PEER_READ_RECORD_MISSING")
                    refreshed = offline_site_witnesses([record], facts)
                    _need(len(refreshed) == 1 and refreshed[0].device_uid == before.device_uid
                          and refreshed[0].hostname.casefold() == before.hostname.casefold(),
                          "PEER_REFRESH_IDENTITY_CHANGED")
                    peers[index] = dict(record)
            elif step == "read_witness":
                _need(not active_attempted and facts.get("active_witness_required") is True,
                      "ACTIVE_WITNESS_REPEATED")
                active_attempted = True
                response = _read(context, instruction, step, "endpoint.powershell.read",
                    {"device_uid":facts["witness_uid"], "command":OFFLINE_AUGMENTATION_WITNESS_COMMAND,
                     "timeout_seconds":30}, optional=True)
                if response is not None:
                    data = _provider_data(response)
                    exit_code = data.get("exit_code", data.get("exitCode"))
                    if (exit_code is None or type(exit_code) is int and exit_code == 0) and str(
                            data.get("stdout") or data.get("text") or "").strip():
                        live_uid = facts["witness_uid"]
            elif step == "read_notes":
                _need(ticket is not None and facts.get("exact_target_device_identity") is True,
                      "CLASSIFICATION_IDENTITY_MISSING")
                _need(all(not facts.get(f"peer_{i}_refresh_required") or f"read_peer_{i}" in seen
                          for i in range(1, 21)), "PEER_REFRESH_GRAPH_INCOMPLETE")
                _need(not facts.get("active_witness_required") or active_attempted,
                      "ACTIVE_WITNESS_GRAPH_INCOMPLETE")
                witnesses = offline_site_witnesses([peer for peer in peers if peer is not None],
                                                   facts, live_uid=live_uid)
                facts.update(offline_assessment_facts(facts, witnesses, active_attempted=active_attempted))
                classification, fingerprint = facts["classification"], facts["assessment_fingerprint"]
                notes_response = _read(context, instruction, step, "service.ticket.notes.search",
                                       {"ticket_id":target})
                notes = _note_records(notes_response)
                append_note_baseline(notes, ticket_id=int(target), title=canonical_title("technical_review"))
                receipt = context.checkpoint.latest_append_note_receipt(
                    document=document, client_id=client, target_id=target)
                _verified_receipt_note(receipt, notes, creator=creator, ticket_id=target)
                if receipt is not None:
                    context.work_store.remember_note_fingerprint(int(target), PLAYBOOK_ID,
                        canonical_title("technical_review"), receipt["append_state"]["material_fingerprint"])
                prior = context.work_store.last_note_fingerprint(int(target), PLAYBOOK_ID,
                                                               canonical_title("technical_review"))
                current = _note_read_ticket(context.reads, selector=selector, client_id=client, target_id=target)
                _need(_digest(current) == _digest(ticket), "SOURCE_CHANGED_DURING_EVIDENCE")
                _need(engine.next_step(step) == "append_gate", "PROJECTION_GRAPH_CHANGED")
                if prior == fingerprint:
                    if receipt is None:
                        body = _note_body(ticket, facts)
                        _need(any(note.get("description") == body and note.get("title") == canonical_title("technical_review")
                                  and str(note.get("creatorResourceID")) == str(creator)
                                  and type(note.get("noteType")) is int and note["noteType"] == 3
                                  and type(note.get("publish")) is int and note["publish"] == 2 for note in notes),
                              "LEGACY_CURRENT_NOTE_UNVERIFIED")
                    terminal = engine.instruction(step_id="append_gate",
                        facts={**facts, "verified_append_disposition":"current"})
                    _need(terminal.step_type == "complete" and terminal.step_id == "current",
                          "CURRENT_TERMINAL_CHANGED")
                    return {"status":"current", "classification":classification,
                            "evidence_fingerprint":fingerprint, "provider_call_attempted":False}
                if not context.can_start_action():
                    persist = False
                    return {"status":"waiting_action_budget", "provider_call_attempted":False}
                projection = plan_append_internal_note(ticket_id=int(target),
                    title=canonical_title("technical_review"), body=_note_body(ticket, facts),
                    notes_response=notes_response, classification=classification,
                    material_fingerprint=fingerprint, source_version=candidate.source_version)
                plan = build_projected_managed_note_plan(document=document, projection=projection,
                    run_id=_plan_run_id(context, projection.baseline, projection.state_binding, projection.revised_sha256),
                    client_id=client, target_id=target, source_snapshot=ticket,
                    creator_resource_id=creator, actions=context.actions)
                outcome = dispatch_projected_managed_note_once(plan=plan, document=document,
                    checkpoint=context.checkpoint, actions=context.actions, read_port=context.reads)
                context.require_current()
                if outcome["state"] == "verified":
                    _remember_verified(context, projection.state_binding)
                return {"status":outcome["state"], "classification":classification,
                        "evidence_fingerprint":fingerprint, "provider_call_attempted":outcome["provider_call_attempted"]}
            else:
                raise JsonShadowBoundaryError("JSON_OFFLINE_UNDECLARED_DIAGNOSTIC")
            cursor = engine.next_step(step, facts=facts)
        raise JsonShadowBoundaryError("JSON_OFFLINE_GRAPH_BUDGET_EXCEEDED")
    finally:
        if persist:
            _remember(context, source_version=candidate.source_version,
                      classification=classification, fingerprint=fingerprint)


def offline_context_binding():
    from .json_registered_ticket_worker import RegisteredTicketBinding
    return RegisteredTicketBinding(playbook_id=PLAYBOOK_ID, read_capabilities=READS,
        action_capabilities=WRITES, validate_context=validate_offline_context,
        execute=execute_offline_context, verify_read=verify_offline_read)
