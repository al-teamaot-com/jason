"""Registered GPT Insights through the shared ticket worker and existing ports.

The canonical interpreter selects the reviewed reads and note branches. Existing
pure evidence functions and the one-shot managed-note bridge retain provider
semantics. No scheduler, grant, approval issuer or provider transport lives here.
"""
from __future__ import annotations

from hashlib import sha256
import re
from typing import Mapping

from autonomous_remediation.autonomous_queue_worker import QueueCandidate
from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from .gpt_insights import (
    AUGMENTATION_ID, BASE_TITLE, NETWORK_COMMAND, InsightEvidence, classify_ticket,
    connection_summary, material_fingerprint, render_insight,
)
from .json_gpt_insights_projection import plan_gpt_insights
from .json_governed_mutation_bridge import (
    _digest, _note_lifecycle, _note_read_ticket, _note_records, _note_ticket_selector,
    build_projected_managed_note_plan, dispatch_projected_managed_note_once,
    reconcile_projected_managed_note,
)
from .low_disk_analysis import parse_json_records
from .managed_ticket_notes import exact_named_note


PLAYBOOK_ID = "gpt_insights_tech_assist"
READS = frozenset({
    "service.ticket.search", "service.ticket.notes.search", "service.configuration.read",
    "endpoint.device.read", "endpoint.powershell.read",
})
WRITES = frozenset({"service.ticket.note.create", "service.ticket.note.update"})
_STOP_WORDS = frozenset({"with", "from", "this", "that", "have", "user", "computer"})


def _need(condition, reason):
    if not condition:
        raise JsonShadowBoundaryError("JSON_GPT_" + reason)


def _positive(value):
    _need(type(value) in {int, str} and re.fullmatch(r"[1-9][0-9]{0,18}", str(value))
          and int(value) <= 2**63 - 1, "IDENTITY_INVALID")
    return int(value)


def validate_gpt_context(entry):
    context = dict(entry.selector_context)
    _need(set(context) == {"target_type", "legacy_ticket_hold", "creator_resource_id"}
          and context["target_type"] == "ticket"
          and context["legacy_ticket_hold"] == "true", "REVIEWED_CONTEXT_INVALID")
    _positive(entry.selection.target_id)
    _positive(entry.selection.client_id)
    _positive(context["creator_resource_id"])
    _need(entry.selection.allowed_read_capabilities == READS, "REVIEWED_READ_SCOPE_INVALID")


def verify_gpt_read(context, capability, arguments):
    """Permit only reviewed ticket selectors and previously verified CI/device IDs."""
    selection = context.entry.selection
    facts = context.facts
    target, client = int(selection.target_id), int(selection.client_id)
    args = dict(arguments)
    if capability == "service.ticket.search":
        return args in ({"resource_id": target, "page_size": 2},
                        {"company_id": client, "page_size": 100})
    if capability == "service.ticket.notes.search":
        return args in ({"ticket_id": str(target)}, {"ticket_id": target})
    if capability == "service.configuration.read":
        return (facts.get("configuration_item_id") is not None
                and args == {"resource_id": facts["configuration_item_id"]})
    if capability == "endpoint.device.read":
        return (facts.get("exact_active_same_company_ci") is True
                and args == {"resource_id": facts.get("device_uid")})
    if capability == "endpoint.powershell.read":
        return (facts.get("exact_device_identity") is True
                and facts.get("network_read_eligible") is True
                and args == {"device_uid": facts.get("device_uid"),
                             "command": NETWORK_COMMAND, "timeout_seconds": 45})
    return False


def _data(response):
    _need(isinstance(response, Mapping) and response.get("status") == "succeeded",
          "GOVERNED_READ_FAILED")
    evidence = response.get("evidence")
    _need(isinstance(evidence, Mapping) and isinstance(evidence.get("data"), Mapping),
          "PROVIDER_DATA_MISSING")
    return evidence["data"]


def _one(response):
    data = _data(response)
    if "items" in data:
        items = data["items"]
        _need(isinstance(items, list) and len(items) == 1
              and isinstance(items[0], Mapping), "PROVIDER_RECORD_NOT_UNIQUE")
        return items[0]
    record = data.get("item", data.get("record"))
    _need(isinstance(record, Mapping), "PROVIDER_RECORD_MISSING")
    return record


def _related(response, ticket, client_id):
    data = _data(response)
    items = data.get("items")
    _need(isinstance(items, list) and len(items) <= 100
          and all(isinstance(item, Mapping) for item in items), "RELATED_ITEMS_INVALID")
    ids = [_positive(item.get("id")) for item in items]
    _need(len(ids) == len(set(ids)) and all(str(item.get("companyID")) == client_id
              for item in items), "RELATED_CLIENT_OR_IDENTITY_CHANGED")
    pagination = data.get("jasonPagination", {})
    _need(isinstance(pagination, Mapping), "RELATED_PAGINATION_INVALID")
    for name, expected in (("itemCount", len(items)), ("requestedMaxRecords", 100)):
        if name in pagination:
            _need(type(pagination[name]) is int and pagination[name] == expected,
                  "RELATED_PAGINATION_CHANGED")
    if "pagesFetched" in pagination:
        _need(type(pagination["pagesFetched"]) is int
              and 1 <= pagination["pagesFetched"] <= 100, "RELATED_PAGINATION_CHANGED")
    if "requestedLimitSatisfied" in pagination:
        _need(type(pagination["requestedLimitSatisfied"]) is bool,
              "RELATED_PAGINATION_CHANGED")
    if len(items) == 100 or pagination.get("requestedLimitSatisfied") is True:
        return (), "Related ticket evidence is incomplete; no site-wide conclusion is established."
    for part in (data, data.get("pageDetails", {}), pagination):
        _need(isinstance(part, Mapping), "RELATED_PAGINATION_INVALID")
        if any(part.get(key) for key in ("nextPageUrl", "next_page_url", "next_cursor",
                                         "nextCursor", "has_more", "hasMore")):
            return (), "Related ticket evidence is incomplete; no site-wide conclusion is established."
        for name in ("total_count", "totalCount"):
            if name in part:
                _need(type(part[name]) is int and part[name] >= len(items),
                      "RELATED_COUNT_INVALID")
                if part[name] > len(items):
                    return (), "Related ticket evidence is incomplete; no site-wide conclusion is established."
    tokens = set(re.findall(r"[a-z0-9]{4,}",
        (str(ticket.get("title") or "") + " " + str(ticket.get("description") or "")).casefold())) - _STOP_WORDS
    titles = []
    for item in items:
        if str(item["id"]) == str(ticket["id"]):
            continue
        title = str(item.get("title") or "").strip()
        if tokens & set(re.findall(r"[a-z0-9]{4,}", title.casefold())):
            titles.append(title)
    return tuple(titles), None


def _read_instruction(context, engine, step_id, expected_id, capability, arguments,
                      *, optional=False):
    instruction = engine.instruction(step_id=step_id, facts=context.facts)
    _need(instruction.step_id == expected_id and instruction.step_type == "diagnostic"
          and instruction.capability == capability and instruction.arguments == arguments
          and not instruction.approval_required, "DECLARED_READ_GRAPH_CHANGED")
    step = engine._steps[expected_id]
    _need((step.get("optional_evidence") is True) == optional,
          "OPTIONAL_EVIDENCE_CONTRACT_CHANGED")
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
    _need(isinstance(response, Mapping) and response.get("status") == "succeeded",
          "GOVERNED_READ_FAILED")
    return response


def _current_candidate(context):
    candidate = context.candidate
    if candidate is None:
        return None
    selection = context.entry.selection
    _need(isinstance(candidate, QueueCandidate)
          and candidate.resource_id == selection.target_id
          and str(candidate.context.get("companyID")) == selection.client_id,
          "CURRENT_QUEUE_SCOPE_CHANGED")
    # These labels are produced by the normal Autotask queue source from its
    # independently obtained provider metadata, never from reviewed policy.
    status = str(candidate.context.get("_jason_source_status_label") or "").strip()
    source = str(candidate.context.get("_jason_source_label") or "").strip()
    if (candidate.source_queue.strip().casefold() != "help desk i"
            or status.casefold() != "new" or not source or source.casefold() == "recurring"):
        return None
    return candidate


def _plan_run_id(context, before, after):
    selection = context.entry.selection
    return "gpt:" + _digest({"activation": context.run_id,
        "document": context.document.fingerprint, "client": selection.client_id,
        "target": selection.target_id, "before": before, "after": after})


def execute_gpt_insights(context):
    selection = context.entry.selection
    document = context.document
    validate_gpt_context(context.entry)
    context.require_current()
    _need(document.playbook_id == PLAYBOOK_ID, "DOCUMENT_ID_CHANGED")
    creator = _positive(dict(context.entry.selector_context)["creator_resource_id"])
    target, client = selection.target_id, selection.client_id
    engine = JsonPlaybookInterpreter(document)
    facts = context.facts
    _need(not facts, "INITIAL_FACTS_NOT_EMPTY")
    facts.update(client_id=client, target_id=target, ticket_id=int(target), company_id=int(client),
                 network_read_command=NETWORK_COMMAND)
    selector = _note_ticket_selector(document, client_id=client, target_id=target)

    # Settle the original exact provider effect before any new projection,
    # even when queue membership or evidence has subsequently changed.
    pending = context.checkpoint.pending_managed_note(document=document, client_id=client, target_id=target)
    recovered = 0
    if pending is not None:
        _need(pending.evidence_binding["creator_resource_id"] == creator,
              "PENDING_CREATOR_CHANGED")
        _need(pending.run_id == _plan_run_id(context,
                  pending.evidence_binding["prior_sha256"],
                  pending.evidence_binding["revised_sha256"]), "PENDING_REVIEW_CHANGED")
        if not reconcile_projected_managed_note(plan=pending, document=document,
                checkpoint=context.checkpoint, read_port=context.recovery_reads(pending)):
            return {"status": "indeterminate", "provider_call_attempted": False}
        recovered = 1

    candidate = _current_candidate(context)
    if candidate is None:
        return {"status": "not_in_current_queue", "recovered_writes": recovered}
    ticket = _note_read_ticket(context.reads, selector=selector, client_id=client, target_id=target)
    _need(_note_lifecycle(ticket) == _note_lifecycle(candidate.context), "QUEUE_SNAPSHOT_CHANGED")
    facts["exact_nonrecurring_helpdesk_new_ticket"] = True
    notes_response = _read_instruction(context, engine, engine.next_step("read_ticket"),
        "read_notes", "service.ticket.notes.search", {"ticket_id": target})
    notes = _note_records(notes_response)
    ticket_version = str(ticket.get("lastTrackedModificationDateTime") or
                         ticket.get("lastActivityDate") or "") or None
    category = classify_ticket(str(ticket.get("title") or ""), str(ticket.get("description") or ""))
    facts["category"] = category
    device_name = online = last_seen = operating_system = connection = None
    limitations = []
    ci = ticket.get("configurationItemID")
    ci_present = ci not in (None, "", 0, "0")
    if ci_present:
        facts["configuration_item_id"] = _positive(ci)
    facts["configuration_item_available"] = ci_present
    facts["exact_active_same_company_ci"] = False
    facts["exact_device_identity"] = False
    facts["network_read_eligible"] = False
    step = engine.next_step("read_notes")
    if ci_present:
        result = _read_instruction(context, engine, step, "read_configuration",
            "service.configuration.read", {"resource_id": facts["configuration_item_id"]}, optional=True)
        step = engine.next_step("read_configuration")
        if result is None:
            limitations.append("Device evidence could not be safely resolved from the ticket association.")
        else:
            record = _one(result)
            _need(str(record.get("id")) == str(ci) and str(record.get("companyID")) == client,
                  "CONFIGURATION_IDENTITY_CHANGED")
            if record.get("isActive") is not True:
                limitations.append("The associated configuration item could not be verified as one active same-company device.")
            else:
                uid = str(record.get("referenceNumber") or "").strip()
                name = str(record.get("referenceTitle") or "").strip()
                _need(uid and name and not any(ch.isspace() or ord(ch) < 32 for ch in uid),
                      "CONFIGURATION_DEVICE_IDENTITY_MISSING")
                facts.update(exact_active_same_company_ci=True, device_uid=uid,
                             device_hostname=name)
    else:
        limitations.append("No configuration item is associated and Jason could not safely infer a device from authoritative ticket fields.")
    if facts["exact_active_same_company_ci"]:
        result = _read_instruction(context, engine, step, "read_endpoint",
            "endpoint.device.read", {"resource_id": facts["device_uid"]}, optional=True)
        step = engine.next_step("read_endpoint")
        if result is None:
            limitations.append("Device evidence could not be safely resolved from the ticket association.")
        else:
            evidence = result.get("evidence")
            record = evidence.get("record") if isinstance(evidence, Mapping) else None
            _need(isinstance(record, Mapping), "ENDPOINT_RECORD_MISSING")
            uid = str(record.get("resource_id") or record.get("uid") or record.get("deviceUid") or "")
            name = str(record.get("hostname") or record.get("hostName") or record.get("name") or "")
            _need(uid == facts["device_uid"] and name.casefold() == facts["device_hostname"].casefold(),
                  "ENDPOINT_IDENTITY_CHANGED")
            if record.get("companyID") is not None:
                _need(str(record["companyID"]) == client, "ENDPOINT_CLIENT_CHANGED")
            facts["exact_device_identity"] = True
            device_name = facts["device_hostname"]
            online = record.get("online") if type(record.get("online")) is bool else None
            operating_system = str(record.get("operatingSystem") or record.get("operating_system") or "").strip() or None
            last_seen = str(record.get("lastSeen") or record.get("last_seen") or
                            record.get("lastAuditDate") or record.get("last_audit_date") or "").strip() or None
            facts["network_read_eligible"] = category == "network" and online is True
    if facts["network_read_eligible"]:
        result = _read_instruction(context, engine, step, "read_network",
            "endpoint.powershell.read", {"device_uid": facts["device_uid"],
                "command": NETWORK_COMMAND, "timeout_seconds": 45}, optional=True)
        step = engine.next_step("read_network")
        if result is not None:
            data = _data(result)
            records = parse_json_records(data.get("stdout") or data.get("text") or "")
            _need(len(records) <= 100, "NETWORK_EVIDENCE_UNBOUNDED")
            connection = connection_summary(records)
        if not connection:
            limitations.append("Current network adapter evidence is unavailable.")
    related_result = _read_instruction(context, engine, step, "read_related",
        "service.ticket.search", {"company_id": int(client), "page_size": 100}, optional=True)
    _need(engine.next_step("read_related") == "classify", "PROJECTION_GRAPH_CHANGED")
    related = ()
    if related_result is not None:
        related, limitation = _related(related_result, ticket, client)
        if limitation:
            limitations.append(limitation)
    else:
        limitations.append("Related ticket evidence is unavailable; no site-wide conclusion is established.")
    site = None
    if category == "network":
        site = ("Multiple potentially related same-company tickets are visible; confirm site/peer-device correlation before treating this as endpoint-only."
                if len(related) >= 2 else
                "No site-wide conclusion is established from the currently available correlated ticket evidence.")
    evidence = InsightEvidence(category=category,
        ticket_number=str(ticket.get("ticketNumber") or target),
        ticket_title=str(ticket.get("title") or "").strip(), device_name=device_name,
        device_online=online, last_seen=last_seen, operating_system=operating_system,
        connection_summary=connection, related_ticket_count=len(related),
        related_ticket_titles=tuple(related[:3]), site_correlation=site,
        unresolved_reason=" ".join(dict.fromkeys(limitations)) or None)
    fingerprint = material_fingerprint(evidence)
    prior = context.work_store.augmentation_state(int(target), AUGMENTATION_ID)
    prior_fingerprint = str(prior.get("evidence_fingerprint") or "") if prior else None
    existing = exact_named_note(notes, title=BASE_TITLE)
    receipt = context.checkpoint.latest_gpt_note_receipt(client_id=client, target_id=target)
    if receipt is not None:
        _need(existing is not None and str(existing.get("id")) == str(receipt["note_id"])
              and str(existing.get("ticketID")) == target
              and str(existing.get("creatorResourceID")) == str(creator)
              and receipt["creator_resource_id"] == creator
              and type(existing.get("noteType")) is int and existing["noteType"] == 3
              and type(existing.get("publish")) is int and existing["publish"] == 2
              and isinstance(existing.get("description"), str)
              and sha256(existing["description"].encode()).hexdigest() == receipt["body_sha256"],
              "VERIFIED_NOTE_CHANGED")
        # A committed effect may outlive a crash before the local augmentation
        # cache update. Reconcile the exact verified body; never replay it.
        if existing["description"] == render_insight(evidence):
            prior_fingerprint = fingerprint
    projection = plan_gpt_insights(ticket=ticket, ticket_id=int(target), client_id=client,
        source_queue=candidate.source_queue,
        source_status=candidate.context["_jason_source_status_label"],
        source_label=candidate.context["_jason_source_label"],
        device_identity_verified=facts["exact_device_identity"], evidence=evidence,
        notes_response=notes_response, prior_fingerprint=prior_fingerprint,
        jason_creator_id=creator)
    context.require_current()
    # Detect any source change during optional diagnostics before constructing
    # the action or persisting a conclusion.
    current = _note_read_ticket(context.reads, selector=selector, client_id=client, target_id=target)
    _need(_note_lifecycle(current) == _note_lifecycle(ticket), "SOURCE_CHANGED_DURING_EVIDENCE")
    if projection.disposition in {"current", "seed_existing"}:
        terminal = engine.instruction(step_id="classify", facts={
            **facts, "verified_material_disposition": projection.disposition})
        _need(terminal.step_type == "complete" and terminal.step_id == "current", "CURRENT_TERMINAL_CHANGED")
        context.work_store.remember_augmentation_state(ticket_id=int(target), augmentation_id=AUGMENTATION_ID,
            source_version=ticket_version, classification=projection.category,
            evidence_fingerprint=projection.fingerprint)
        return {"status": projection.disposition, "evidence_fingerprint": fingerprint,
                "provider_call_attempted": False, "recovered_writes": recovered}
    _need(projection.disposition in {"create", "update"}, "PROJECTION_INELIGIBLE")
    if not context.can_start_action():
        return {"status": "waiting_action_budget", "provider_call_attempted": False,
                "recovered_writes": recovered}
    run_id = _plan_run_id(context, projection.previous_sha256, projection.revised_sha256)
    plan = build_projected_managed_note_plan(document=document, projection=projection,
        run_id=run_id, client_id=client, target_id=target, source_snapshot=ticket,
        creator_resource_id=creator, actions=context.actions)
    result = dispatch_projected_managed_note_once(plan=plan, document=document,
        checkpoint=context.checkpoint, actions=context.actions, read_port=context.reads)
    context.require_current()
    if result["state"] != "verified":
        return {"status": "indeterminate", "provider_call_attempted": result["provider_call_attempted"],
                "recovered_writes": recovered}
    _need(result["provider_call_attempted"] is True, "VERIFIED_RECEIPT_CONFLICT")
    context.work_store.remember_augmentation_state(ticket_id=int(target), augmentation_id=AUGMENTATION_ID,
        source_version=ticket_version, classification=projection.category,
        evidence_fingerprint=projection.fingerprint)
    return {"status": "verified", "evidence_fingerprint": fingerprint,
            "provider_call_attempted": True, "recovered_writes": recovered}


def gpt_insights_binding():
    from .json_registered_ticket_worker import RegisteredTicketBinding
    return RegisteredTicketBinding(playbook_id=PLAYBOOK_ID, read_capabilities=READS,
        action_capabilities=WRITES, validate_context=validate_gpt_context,
        execute=execute_gpt_insights, verify_read=verify_gpt_read)
