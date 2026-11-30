"""Conservative hardware diagnosis on the existing registered ticket worker.

Both installed legacy branches share exact scoped reads, an internal append
receipt and the fixed Human Review transition. No component job, hardware
mutation, alert resolution, ticket closure or new execution authority exists.
"""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from typing import Mapping

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from .autonomy_worker_runtime import PlaybookScope
from .json_governed_mutation_bridge import (
    _bounded_ticket_read, _digest, _managed_note_source, _managed_note_stable_source,
    _note_read_ticket, _note_records, _note_ticket_selector,
    build_json_mutation_plan, build_projected_managed_note_plan,
    dispatch_json_mutation_once, dispatch_projected_managed_note_once,
    managed_note_dependency, observe_current_managed_note, read_managed_note_observation,
    read_declared_note_dependency, reconcile_indeterminate_json_mutation,
    reconcile_projected_managed_note, verify_note_receipt_present, verified_note_source_version,
)
from .json_hardware_triage import classify_hardware_triage
from .json_internal_note_projection import append_note_baseline, plan_append_internal_note
from .json_registered_ticket_worker import RegisteredTicketBinding
from .json_triage_note_worker import _complete_collection, _data, _one, _positive, _source_version

POST = "post_error_investigation"
DISK = "disk_bad_block_event_7"
WRITES = frozenset({"service.ticket.note.create", "service.ticket.update"})
COMMON_READS = frozenset({"service.ticket.search", "service.ticket.notes.search",
    "service.configuration.read", "endpoint.device.read", "endpoint.alert.history.search"})
READS = {POST: COMMON_READS, DISK: COMMON_READS | {"endpoint.audit.read"}}
TITLES = {POST: "Jason - Autonomous POST Diagnostic", DISK: "Jason - Autonomous Disk Event ID 7 Diagnostic"}


def _need(condition, reason):
    if not condition:
        raise JsonShadowBoundaryError("JSON_HARDWARE_" + reason)


def _validate_context(entry):
    scope = dict(entry.selector_context)
    _need(set(scope) == {"target_type", "legacy_ticket_hold", "creator_resource_id"}
        and scope["target_type"] == "ticket" and scope["legacy_ticket_hold"] == "true",
        "REVIEWED_CONTEXT_INVALID")
    for value in (entry.selection.target_id, entry.selection.client_id, scope["creator_resource_id"]):
        _positive(value)
    _need(entry.selection.allowed_read_capabilities == READS[entry.selection.playbook_id],
          "READ_SCOPE_CHANGED")


def _verify_read(context, capability, arguments):
    selection, facts = context.entry.selection, context.facts
    args = dict(arguments)
    if capability == "service.ticket.search":
        return args == {"resource_id": int(selection.target_id), "page_size": 2}
    if capability == "service.ticket.notes.search":
        return args in ({"ticket_id": selection.target_id}, {"ticket_id": int(selection.target_id)})
    if capability == "service.configuration.read":
        return facts.get("configuration_available") is True and args == {"resource_id": facts["configuration_item_id"]}
    if capability in {"endpoint.device.read", "endpoint.alert.history.search", "endpoint.audit.read"}:
        return (facts.get("exact_active_ci_device") is True
            and args == {"resource_id": facts["device_uid"]}
            and (capability == "endpoint.device.read" or facts.get("exact_online_device") is True))
    return False


def _ticket(context, reads):
    return _note_read_ticket(reads, selector=_note_ticket_selector(context.document,
        client_id=context.entry.selection.client_id, target_id=context.entry.selection.target_id),
        client_id=context.entry.selection.client_id, target_id=context.entry.selection.target_id)


def _admit(context, ticket, *, note_receipt=None):
    candidate = context.candidate
    revision = _source_version(ticket)
    same_revision = candidate is not None and candidate.source_version == revision
    # Only a separately validated immutable original-note proof permits this
    # tick's pre-note candidate to advance to its retained verified revision.
    own_note_revision = (candidate is not None and isinstance(note_receipt, Mapping)
        and candidate.source_version == note_receipt["source_version"]
        and revision == verified_note_source_version(note_receipt)
        and _digest(_managed_note_source(ticket)) == note_receipt["source_identity_sha256"])
    _need(candidate is not None and candidate.resource_id == context.entry.selection.target_id
        and candidate.owned_by_jason is True and str(candidate.source_queue).casefold() == "jason"
        and candidate.context.get("_jason_assigned_elsewhere") is not True
        and _managed_note_source(candidate.context) == _managed_note_source(ticket)
        and (same_revision or own_note_revision), "CURRENT_OWNED_SOURCE_REQUIRED")
    _need(callable(context.source_admission) and context.source_admission(
        candidate, ticket, expected_playbook_id=context.document.playbook_id) == context.document.playbook_id,
        "SOURCE_CLASSIFIER_CHANGED")


def _notes(response, target, title):
    notes = _note_records(response)
    _complete_collection(_data(response), notes, 501)
    append_note_baseline(notes, ticket_id=int(target), title=title)
    return notes


class _CompleteReads:
    def __init__(self, delegate, target, title):
        self.delegate, self.target, self.title = delegate, target, title
        self.client_id = delegate.client_id

    def execute(self, capability, arguments):
        response = self.delegate.execute(capability, arguments)
        if capability == "service.ticket.notes.search":
            _notes(response, self.target, self.title)
        return response


def _matching(alert, playbook):
    material = json.dumps(alert, sort_keys=True, ensure_ascii=False, allow_nan=False).casefold()
    context = alert.get("alertContext")
    return (("power-on-self-test" in material or "post errors occurred" in material)
        if playbook == POST else (isinstance(context, Mapping) and str(context.get("code")) == "7"
                                 or "bad block" in material))


def _history(data, device_uid, client_id):
    payload = data.get("data", data)
    _need(isinstance(payload, Mapping), "HISTORY_INVALID")
    alerts = payload.get("alerts")
    _complete_collection(payload, alerts, 1000)
    if payload is not data:
        _complete_collection(data, alerts, 1000)
    # DRMM history is a direct bounded collection. Unlike an aggregated PSA
    # search, no last-page count can stand in for proof of this whole history.
    for part in (data, payload, data.get("pageDetails", {}), payload.get("pageDetails", {})):
        _need(isinstance(part, Mapping), "HISTORY_PAGINATION_INVALID")
        for key in ("count", "total", "totalRecords", "total_count", "totalCount"):
            if key in part:
                _need(type(part[key]) is int and part[key] == len(alerts), "HISTORY_INCOMPLETE")
    seen = set()
    for alert in alerts:
        ident = alert.get("alertUid")
        _need(isinstance(ident, str) and 0 < len(ident) <= 256 and ident not in seen,
              "ALERT_ID_INVALID")
        seen.add(ident)
        _need("companyID" not in alert or str(alert["companyID"]) == client_id,
              "ALERT_CLIENT_CHANGED")
        info = alert.get("alertSourceInfo")
        _need(info is None or isinstance(info, Mapping) and str(info.get("deviceUid")) == device_uid,
              "ALERT_DEVICE_CHANGED")
        if alert.get("timestamp") is not None:
            _need(type(alert["timestamp"]) is int and alert["timestamp"] >= 0, "ALERT_TIMESTAMP_INVALID")
    return alerts


def _render(playbook, ticket, endpoint, alerts, audit, assessment):
    hostname = endpoint["hostname"]
    matching = [a for a in alerts if _matching(a, playbook)]
    if playbook == POST:
        os_name = str(endpoint.get("operating_system") or endpoint.get("operatingSystem") or "").strip()
        role = json.dumps([os_name, endpoint.get("device_type"), ticket.get("title")], default=str).casefold()
        protected = any(token in role for token in ("server", "hyper-v", "hyperv", "domain controller", "physical host"))
        recurring = assessment.recurring
        numbers = {str(a.get("ticketNumber") or "").strip() for a in matching} - {""}
        note = ("Jason autonomous POST diagnostic completed using read-only provider evidence. "
            f"Device={hostname}; Online=True; OS={os_name or 'unknown'}; "
            f"ProtectedRole={'Yes' if protected else 'No'}; HistoricalPOSTAlerts={len(matching)}; "
            f"HistoricalPOSTTickets={len(numbers)}; Recurring={'Yes' if recurring else 'No'}; "
            f"RebootRequired={'Yes' if endpoint.get('reboot_required') else 'No'}. "
            "No reboot, firmware change, hardware mutation, service change, or generic PowerShell was attempted. ")
        if protected:
            note += "Protected server/hypervisor evidence requires technician review; automatic remediation and closure are not authorized."
        elif recurring:
            note += "Recurring POST evidence requires technician review; automatic closure is not authorized."
        else:
            note += "The baseline autonomous branch is diagnostic-only; closure remains gated until isolated-workstation acceptance is separately proven."
        return note
    if assessment.source_alert_uid is None:
        return ("No authoritative Event ID 7/bad-block alert was found in governed history. "
                "Jason cannot establish a physical-disk diagnosis from this evidence. "
                "Technician review is required; no hardware change, alert resolution or ticket completion was attempted.")
    selected = next(a for a in matching if a["alertUid"] == assessment.source_alert_uid)
    import re
    description = str((selected.get("alertContext") or {}).get("description") or "")
    disk = re.search(r"\\Device\\Harddisk(\d+)\\DR(\d+)", description, re.IGNORECASE)
    payload = audit.get("audit", audit)
    return ("Jason autonomous Disk Event ID 7 diagnostic completed using governed read-only alert-history and endpoint-audit evidence. "
        f"Device={hostname}; AlertUid={assessment.source_alert_uid[:90]}; "
        f"HarddiskX={disk.group(1) if disk else 'unknown'}; DRX={disk.group(2) if disk else 'unknown'}; "
        f"LogicalDiskCount={len(payload['logicalDisks'])}; AttachedDeviceCount={len(payload['attachedDevices'])}; "
        f"RemovableDeviceHints={assessment.removable_hint_count}. "
        "Current provider audit does not authoritatively map Windows HarddiskX/DRX to a physical disk model/serial/bus. "
        "The preferred comprehensive storage diagnostic remains standing-safe blocked by Component Control, so Jason did "
        "not guess whether the affected disk is internal or removable. No disk repair, CHKDSK repair, formatting, "
        "firmware/driver change, alert resolution, ticket completion, reboot, or other modifying action was attempted.")


def _gather(context, reads):
    selection, facts = context.entry.selection, context.facts
    facts.update(ticket_id=int(selection.target_id), target_id=selection.target_id, client_id=selection.client_id)
    engine = JsonPlaybookInterpreter(context.document)
    cursor = context.document.entry_step

    def read(step, capability, arguments):
        nonlocal cursor
        instruction = engine.instruction(step_id=cursor, facts=facts)
        _need(instruction.step_id == step and instruction.step_type == "diagnostic"
            and instruction.capability == capability and instruction.arguments == arguments
            and not instruction.approval_required, "DECLARED_READ_GRAPH_CHANGED")
        cursor = engine.next_step(step)
        return reads.execute(capability, arguments)

    ticket = _ticket(context, reads)
    _admit(context, ticket)
    # The actual initial read above used the document's exact selector.
    first = engine.instruction(step_id=cursor, facts=facts)
    _need(first.step_id == "read_ticket" and first.capability == "service.ticket.search"
          and first.arguments == {"resource_id": int(selection.target_id), "page_size": 2},
          "DECLARED_ENTRY_CHANGED")
    cursor = engine.next_step("read_ticket")
    ci = ticket.get("configurationItemID")
    facts.update(verified_current_hardware_ticket=True, configuration_available=ci not in (None, "", 0, "0"))
    if not facts["configuration_available"]:
        _need(engine.instruction(step_id=cursor, facts=facts).step_id == "waiting_evidence", "MISSING_CI_GRAPH_CHANGED")
        return {"status": "waiting_evidence"}
    facts["configuration_item_id"] = _positive(ci)
    configuration = _one(_data(read("read_configuration", "service.configuration.read", {"resource_id": facts["configuration_item_id"]})))
    _need(str(configuration.get("id")) == str(ci) and str(configuration.get("companyID")) == selection.client_id
        and configuration.get("isActive") is True, "CONFIGURATION_SCOPE_CHANGED")
    uid = configuration.get("referenceNumber")
    # Match the original worker admission: referenceTitle is a display label,
    # while the optional RMM audit hostname corroborates the durable CI UID.
    ci_hostname = configuration.get("rmmDeviceAuditHostname") or configuration.get("dattoHostname") or ""
    _need(isinstance(uid, str) and 0 < len(uid.strip()) <= 256
        and not any(ch.isspace() or ord(ch) < 32 for ch in uid)
        and isinstance(ci_hostname, str) and len(ci_hostname) <= 256, "DEVICE_IDENTITY_MISSING")
    ci_hostname = ci_hostname.strip()
    facts.update(exact_active_ci_device=True, device_uid=uid.strip())
    endpoint = _one(_data(read("read_endpoint", "endpoint.device.read", {"resource_id": facts["device_uid"]})))
    endpoint = dict(endpoint)
    actual_uid = endpoint.get("resource_id") or endpoint.get("uid") or endpoint.get("deviceUid")
    actual_host = endpoint.get("hostname") or endpoint.get("hostName") or endpoint.get("name")
    _need(actual_uid == facts["device_uid"] and isinstance(actual_host, str)
        and 0 < len(actual_host.strip()) <= 256
        and (not ci_hostname or actual_host.strip().casefold() == ci_hostname.casefold())
        and type(endpoint.get("online")) is bool, "ENDPOINT_SCOPE_CHANGED")
    actual_host = actual_host.strip()
    for key in ("companyID", "company_id"):
        _need(endpoint.get(key) is None or str(endpoint[key]) == selection.client_id,
              "ENDPOINT_CLIENT_CHANGED")
    endpoint.update(resource_id=actual_uid, hostname=actual_host)
    facts["exact_online_device"] = endpoint["online"]
    if not endpoint["online"]:
        _need(engine.instruction(step_id=cursor, facts=facts).step_id == "waiting_device_access", "OFFLINE_GRAPH_CHANGED")
        return {"status": "waiting_device_access"}
    alerts = _history(_data(read("read_history", "endpoint.alert.history.search", {"resource_id": actual_uid})), actual_uid, selection.client_id)
    facts["matching_alert_found"] = any(_matching(a, context.document.playbook_id) for a in alerts)
    audit = None
    if context.document.playbook_id == DISK and facts["matching_alert_found"]:
        audit = _data(read("read_audit", "endpoint.audit.read", {"resource_id": actual_uid}))
        payload = audit.get("audit", audit)
        _need(isinstance(payload, Mapping), "AUDIT_INVALID")
        for key in ("attachedDevices", "logicalDisks"):
            _complete_collection(payload, payload.get(key), 1000)
        if payload is not audit:
            for key in ("attachedDevices", "logicalDisks"):
                _complete_collection(audit, payload[key], 1000)
    assessment = classify_hardware_triage(playbook=context.document.playbook_id,
        client_id=selection.client_id, device_uid=actual_uid, device_hostname=actual_host,
        ticket_number=str(ticket.get("ticketNumber") or ""), ticket_title=str(ticket.get("title") or ""),
        # DRMM does not expose a mandatory PSA company field. This association
        # is proved by the exact active same-company CI and matched UID/hostname;
        # any contradictory provider-supplied company was rejected above.
        endpoint={**endpoint, "companyID": selection.client_id}, alerts=alerts, audit=audit)
    _need(assessment.disposition in context.document.payload["expected_state"]["classification_states"],
          "CLASSIFICATION_NOT_DECLARED")
    body = _render(context.document.playbook_id, ticket, endpoint, alerts, audit, assessment)
    _need(len(body) <= 16000, "NOTE_UNBOUNDED")
    facts.update(diagnostic_material_verified=True, classification=assessment.disposition)
    notes_response = read("read_notes", "service.ticket.notes.search", {"ticket_id": selection.target_id})
    _notes(notes_response, selection.target_id, TITLES[context.document.playbook_id])
    _need(_managed_note_source(_ticket(context, reads)) == _managed_note_source(ticket), "SOURCE_CHANGED_DURING_DIAGNOSIS")
    return {"ticket": ticket, "body": body, "notes_response": notes_response,
            "assessment": assessment, "material_fingerprint": _digest({
                "assessment": asdict(assessment), "body": body, "source": _managed_note_source(ticket)})}


def _retained_proof(context):
    selection, doc = context.entry.selection, context.document
    proof = context.checkpoint.latest_managed_note_receipt(document=doc,
        client_id=selection.client_id, target_id=selection.target_id)
    if proof is not None:
        _need(proof["run_id"] == context.run_id, "NOTE_ACTIVATION_CHANGED")
        return proof
    tables = {r[0] for r in context.checkpoint.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "json_shadow_runs" not in tables:
        return None
    rows = context.checkpoint.db.execute(
        "SELECT run_id FROM json_shadow_runs WHERE playbook_id=? AND fingerprint=? AND client_id=? "
        "AND target_id=? AND status='observation_complete' AND json_extract(facts_json,'$.producer_run_id')=? LIMIT 2",
        (doc.playbook_id, doc.fingerprint, selection.client_id, selection.target_id, context.run_id)).fetchall()
    _need(len(rows) <= 1, "NOTE_OBSERVATION_AMBIGUOUS")
    if not rows:
        return None
    return read_managed_note_observation(checkpoint=context.checkpoint, observation_id=rows[0]["run_id"],
        document=doc, producer_run_id=context.run_id, client_id=selection.client_id, target_id=selection.target_id)


def _handoff_plan(context, proof):
    selection = context.entry.selection
    return build_json_mutation_plan(document=context.document, run_id=context.run_id,
        client_id=selection.client_id, target_id=selection.target_id, step_id="handoff_update",
        trusted_facts={"ticket_id": int(selection.target_id), "target_id": selection.target_id, "client_id": selection.client_id},
        expected_verified_fields=frozenset({"queueID", "status"}),
        evidence_binding=managed_note_dependency(document=context.document, producer_run_id=context.run_id,
            proof=proof, client_id=selection.client_id, target_id=selection.target_id))


def _execute(context):
    selection, doc = context.entry.selection, context.document
    expected = doc.payload["expected_state"]
    _need(expected.get("note_mode") == "append_history"
        and expected.get("append_note_title") == TITLES[doc.playbook_id]
        and expected.get("ticket_transition") == "verified_note_to_human_review_v1"
        and doc.payload["trigger"].get("source_queue") == "Jason"
        and expected.get("queue_id") == 29682833 and expected.get("status_id") == 37,
        "DOCUMENT_EFFECT_CHANGED")
    creator = _positive(dict(context.entry.selector_context)["creator_resource_id"])
    context.require_current()
    pending = context.checkpoint.pending_handoff(document=doc, client_id=selection.client_id, target_id=selection.target_id)
    if pending is not None:
        _need(pending.run_id == context.run_id, "HANDOFF_ACTIVATION_CHANGED")
        read_declared_note_dependency(checkpoint=context.checkpoint, document=doc, plan=pending)
        recovered = reconcile_indeterminate_json_mutation(plan=pending, document=doc, checkpoint=context.checkpoint,
            read_port=_CompleteReads(context.recovery_reads(pending), selection.target_id, TITLES[doc.playbook_id]))
        return {"status": "verified" if recovered else "indeterminate", "provider_call_attempted": False, "recovered": recovered}
    pending = context.checkpoint.pending_managed_note(document=doc, client_id=selection.client_id, target_id=selection.target_id)
    if pending is not None:
        _need(pending.run_id == context.run_id, "NOTE_ACTIVATION_CHANGED")
        recovered = reconcile_projected_managed_note(plan=pending, document=doc, checkpoint=context.checkpoint,
            read_port=_CompleteReads(context.recovery_reads(pending), selection.target_id, TITLES[doc.playbook_id]))
        if not recovered:
            return {"status": "indeterminate", "provider_call_attempted": False}
    proof = _retained_proof(context)
    if proof is not None:
        plan = _handoff_plan(context, proof)
        if context.checkpoint.read(plan) is not None:
            row = context.checkpoint.existing_claim(plan, document=doc)
            _need(row["state"] == "verified", "HANDOFF_RECEIPT_INCOMPLETE")
            _bounded_ticket_read(_CompleteReads(context.recovery_reads(plan), selection.target_id, TITLES[doc.playbook_id]),
                plan=plan, document=doc, checkpoint=context.checkpoint)
            return {"status": "verified", "provider_call_attempted": False, "recovered": True}
    if context.candidate is None:
        return {"status": "not_in_current_queue", "provider_call_attempted": False}
    if not context.can_start_action():
        return {"status": "waiting_action_budget", "provider_call_attempted": False}
    reads = _CompleteReads(context.reads, selection.target_id, TITLES[doc.playbook_id])
    gathered = _gather(context, reads)
    if "status" in gathered:
        return {**gathered, "provider_call_attempted": False}
    ticket, body = gathered["ticket"], gathered["body"]
    source_version = _source_version(ticket)
    digest = sha256(body.encode()).hexdigest()
    if proof is None:
        prior = context.work_store.last_note_fingerprint(int(selection.target_id), doc.playbook_id, TITLES[doc.playbook_id])
        notes = _notes(gathered["notes_response"], selection.target_id, TITLES[doc.playbook_id])
        matching = [n for n in notes if n.get("title") == TITLES[doc.playbook_id] and n.get("description") == body]
        if matching:
            _need(prior == digest, "LEGACY_NOTE_PROVENANCE_MISSING")
            proof = observe_current_managed_note(document=doc, producer_run_id=context.run_id,
                client_id=selection.client_id, target_id=selection.target_id, source_version=source_version,
                source_snapshot=ticket, body=body, creator_resource_id=creator, last_owned_sha256=prior,
                read_port=reads, state_path=context.work_store.path)
        else:
            projection = plan_append_internal_note(ticket_id=int(selection.target_id), title=TITLES[doc.playbook_id],
                body=body, notes_response=gathered["notes_response"], classification=gathered["assessment"].disposition,
                material_fingerprint=gathered["material_fingerprint"], source_version=source_version)
            plan = build_projected_managed_note_plan(document=doc, projection=projection, run_id=context.run_id,
                client_id=selection.client_id, target_id=selection.target_id, source_snapshot=ticket,
                creator_resource_id=creator, actions=context.actions)
            result = dispatch_projected_managed_note_once(plan=plan, document=doc, checkpoint=context.checkpoint,
                actions=context.actions, read_port=reads)
            if result["state"] != "verified":
                return {"status": result["state"], **result}
            proof = _retained_proof(context)
            _need(proof is not None, "NOTE_COMPLETION_MISSING")
        context.work_store.remember_note_fingerprint(int(selection.target_id), doc.playbook_id, TITLES[doc.playbook_id], digest)
    receipt = proof["receipt"]
    ticket = _ticket(context, reads)
    _admit(context, ticket, note_receipt=receipt)
    _need(receipt["body_sha256"] == digest
        and verified_note_source_version(receipt) == _source_version(ticket)
        and receipt["source_identity_sha256"] == _digest(_managed_note_source(ticket))
        and receipt["creator_resource_id"] == creator, "NOTE_DIAGNOSIS_OR_SOURCE_CHANGED")
    verify_note_receipt_present(receipt, _notes(reads.execute("service.ticket.notes.search",
        {"ticket_id": selection.target_id}), selection.target_id, TITLES[doc.playbook_id]))
    if not context.can_start_action():
        return {"status": "waiting_action_budget", "note_verified": True, "provider_call_attempted": False}
    scope = PlaybookScope(doc.playbook_id, doc.version, "playbook-autonomy:" + doc.playbook_id, ("service.ticket.update",))
    context.actions._standing_policy(scope, "service.ticket.update")
    instruction = JsonPlaybookInterpreter(doc).instruction(step_id="operation_gate",
        facts={"verified_original_note_available": True, "exact_verified_note_and_handoff_promotion": True,
               "ticket_id": int(selection.target_id)})
    _need(instruction.step_id == "handoff_update" and instruction.capability == "service.ticket.update",
          "HANDOFF_GRAPH_CHANGED")
    plan = _handoff_plan(context, proof)

    class FreshActions:
        client_id = selection.client_id
        def execute(self, scope, capability, arguments):
            current = _ticket(context, reads)
            retained = read_declared_note_dependency(checkpoint=context.checkpoint, document=doc, plan=plan)
            _admit(context, current, note_receipt=retained)
            _need(_digest(_managed_note_source(current)) == retained["source_identity_sha256"]
                and _source_version(current) == verified_note_source_version(retained),
                "SOURCE_CHANGED_BEFORE_HANDOFF")
            verify_note_receipt_present(receipt, _notes(reads.execute("service.ticket.notes.search",
                {"ticket_id": selection.target_id}), selection.target_id, TITLES[doc.playbook_id]))
            return context.actions.execute(scope, capability, arguments)

    result = dispatch_json_mutation_once(plan=plan, document=doc, checkpoint=context.checkpoint,
        actions=FreshActions(), read_port=reads, source_snapshot=ticket, expected_note_body=body,
        source_status_label=str(context.candidate.context.get("_jason_source_status_label") or ""),
        review_reason=gathered["assessment"].disposition, owned_by_jason=context.candidate.owned_by_jason)
    return {"status": result["state"], **result}


def hardware_ticket_bindings():
    return tuple(RegisteredTicketBinding(playbook_id=playbook, read_capabilities=READS[playbook],
        action_capabilities=WRITES, validate_context=_validate_context, execute=_execute, verify_read=_verify_read)
        for playbook in (POST, DISK))
