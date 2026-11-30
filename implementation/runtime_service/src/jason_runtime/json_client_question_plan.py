"""Source-only exact client question intent derived from the deployed catalog.

Pure proposal only: no external notification, no new sender, no approval,
no ledger reservation, and no second runbook engine. Persisted delivery/reply
state remains the existing client_information_requests.ClientQuestionWorkflow.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any, Mapping, Sequence

from autonomous_remediation.playbook_document import PlaybookDocument

from .client_information_requests import (
    CLIENT_QUESTION_WORKFLOW_ID, ClientQuestionError,
    ClientQuestionCatalog, load_round1_catalog,
    render_question, select_question_from_diagnostic, TICKET_NUMBER_PATTERN,
    client_question_catalog_digest,
)
from .client_question_binding import ClientQuestionJsonBinding, JsonQuestionRunIdentity, digest
from .json_registered_shadow import ReviewedShadowEntry


class JsonClientQuestionBoundaryError(RuntimeError):
    pass


def bind_client_question_run(*, document, entry, activation_identity, run_id,
                            catalog=None, origin=None, origin_resume_step=None):
    """Bind existing lifecycle storage to exact reviewed JSON; grants no authority.

    A caller must still supply the real current selection/activation guard and
    exact promoted action scope to ClientQuestionWorkflow. No normal-worker
    continuation is registered here, and a known origin identity alone cannot
    mark the originating JSON diagnostic resumed.
    """
    if type(document) is not PlaybookDocument or type(entry) is not ReviewedShadowEntry:
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_TYPED_JSON_RUN_REQUIRED")
    selection = entry.selection
    reads = frozenset({"service.ticket.read", "service.contact.read", "service.ticket.notes.search",
                       "service.notification.history.search"})
    writes = frozenset({"service.ticket.client.notification.create"})
    declared_reads = frozenset(step["capability"] for step in document.payload["steps"]
        if step.get("type") in {"diagnostic", "verification"} and step.get("capability"))
    declared_writes = frozenset(step["capability"] for step in document.payload["steps"]
        if step.get("type") in {"remediation", "document"} and step.get("capability"))
    sending = [step for step in document.payload["steps"] if step.get("id") == "send_question"]
    if (document.playbook_id != CLIENT_QUESTION_WORKFLOW_ID or document.target_type != "ticket"
            or document.autonomy_activation != "shadow"
            or document.payload.get("scope", {}).get("direct_provider_access") is not False
            or declared_reads != reads or declared_writes != writes
            or set(document.capabilities) != reads | writes
            or (selection.playbook_id, selection.version, selection.fingerprint)
                != (document.playbook_id, document.version, document.fingerprint)
            or entry.enabled is not True or selection.allowed_read_capabilities != reads
            or dict(entry.selector_context) != {"target_type": "ticket", "legacy_ticket_hold": "true"}
            or not isinstance(activation_identity, tuple) or len(activation_identity) != 2):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_EXACT_JSON_RUN_REQUIRED")
    if (len(sending) != 1 or sending[0].get("type") != "remediation"
            or sending[0].get("capability") != "service.ticket.client.notification.create"
            or sending[0].get("arguments") != {"$fact": "trusted_exact_catalog_notification_arguments"}
            or sending[0].get("approval_required") is not True
            or sending[0].get("approval_classification") != "modifying"
            or sending[0].get("retry") != {"max_attempts": 1}
            or sending[0].get("verification_step") != "verify_outbound"):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_EXACT_JSON_SEND_STEP_REQUIRED")
    days = document.payload.get("state_model", {}).get("aging_review_days")
    if type(days) is not int or not 1 <= days <= 30:
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_JSON_AGING_POLICY_REQUIRED")
    if any(not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", value)
           for value in (selection.client_id, selection.target_id)):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_EXACT_JSON_TARGET_REQUIRED")
    material = dict(playbook_id=selection.playbook_id, version=selection.version,
        fingerprint=selection.fingerprint, client_id=selection.client_id, target_id=selection.target_id,
        allowed_read_capabilities=sorted(selection.allowed_read_capabilities), enabled=True,
        selector_context=dict(entry.selector_context))
    return ClientQuestionJsonBinding(
        run=JsonQuestionRunIdentity(playbook_id=document.playbook_id, version=document.version,
            fingerprint=document.fingerprint, activation_actor=activation_identity[0],
            activation_at=activation_identity[1], run_id=run_id, step_id="send_question"),
        client_id=int(selection.client_id), ticket_id=int(selection.target_id),
        selection_sha256=digest(material), catalog_sha256=client_question_catalog_digest(catalog or load_round1_catalog()),
        aging_review_seconds=days * 24 * 60 * 60, origin=origin, origin_resume_step=origin_resume_step)


@dataclass(frozen=True)
class JsonClientQuestionIntent:
    disposition: str
    ticket_id: int
    question_id: str
    template_id: str
    body_sha256: str
    evidence_sha256: str
    baseline_notification_id: int
    capability: str | None
    arguments: Mapping[str, Any] | None


def _items(response: Mapping[str, Any], *, name: str) -> list[Mapping[str, Any]]:
    if not isinstance(response, Mapping) or response.get("status") != "succeeded":
        raise JsonClientQuestionBoundaryError(name + "_GOVERNED_READ_FAILED")
    evidence = response.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    if not isinstance(data, Mapping):
        raise JsonClientQuestionBoundaryError(name + "_EVIDENCE_MISSING")
    items = data.get("items")
    if not isinstance(items, list) or any(not isinstance(item, Mapping) for item in items):
        raise JsonClientQuestionBoundaryError(name + "_LIST_INCOMPLETE")
    if any(data.get(key) for key in ("has_more", "next_cursor", "nextCursor")):
        raise JsonClientQuestionBoundaryError(name + "_LIST_INCOMPLETE")
    if data.get("total_count") is not None:
        try:
            if int(data["total_count"]) > len(items):
                raise JsonClientQuestionBoundaryError(name + "_LIST_INCOMPLETE")
        except (ValueError, TypeError) as exc:
            raise JsonClientQuestionBoundaryError(name + "_LIST_COUNT_INVALID") from exc
    return items


def plan_client_question(
    *,
    ticket_id: int,
    exact_ticket: Mapping[str, Any],
    exact_contact: Mapping[str, Any],
    question_id: str | None,
    missing_fact_code: str,
    missing_fact_corroborated: bool,
    evidence_sha256: str,
    note_read: Mapping[str, Any],
    notification_history_read: Mapping[str, Any],
    catalog: ClientQuestionCatalog | None = None,
) -> JsonClientQuestionIntent:
    source = catalog or load_round1_catalog()
    try:
        question = select_question_from_diagnostic(
            question_id=question_id,
            missing_fact_code=missing_fact_code,
            corroborated=missing_fact_corroborated,
            catalog=source,
        )
    except ClientQuestionError as exc:
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_DIAGNOSTIC_SELECTION_INVALID") from exc
    if question.review_class != "routine":
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_EXACT_TECHNICIAN_REVIEW_REQUIRED")
    if (not isinstance(ticket_id, int) or ticket_id < 1 or
        str(exact_ticket.get("id")) != str(ticket_id)):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_TICKET_ID_CHANGED")
    company_id = str(exact_ticket.get("companyID") or "")
    contact_id = str(exact_ticket.get("contactID") or "")
    ticket_number = str(exact_ticket.get("ticketNumber") or "")
    if (not company_id or company_id == "0" or
        not contact_id or contact_id == "0" or
        not TICKET_NUMBER_PATTERN.fullmatch(ticket_number)):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_TICKET_IDENTITY_INCOMPLETE")
    if str(exact_ticket.get("status") or "").casefold() in {"complete", "closed"}:
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_TICKET_CLOSED")
    if (str(exact_contact.get("id")) != contact_id or
        str(exact_contact.get("companyID")) != company_id or
        exact_contact.get("receivesEmailNotifications") is not True):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_CONTACT_COMPANY_OR_NOTIFY_CHANGED")
    email = str(exact_contact.get("emailAddress") or "").strip().casefold()
    if email.count("@") != 1 or not all(email.split("@")):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_CONTACT_EMAIL_INVALID")
    if (not isinstance(evidence_sha256, str) or
        len(evidence_sha256) != 64 or
        any(ch not in "0123456789abcdef" for ch in evidence_sha256)):
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_EVIDENCE_HASH_INVALID")
    notes = _items(note_read, name="TICKET_NOTES")
    history = _items(notification_history_read, name="NOTIFICATION_HISTORY")
    try:
        body = render_question(question, ticket_number, catalog=source)
    except ClientQuestionError as exc:
        raise JsonClientQuestionBoundaryError("CLIENT_QUESTION_CATALOG_TEXT_INVALID") from exc
    digest = sha256(body.encode("utf-8")).hexdigest()
    baseline = max((int(item["id"]) for item in history
                    if str(item.get("id") or "").isdigit()), default=0)
    if question.question_id == "JQ-001":
        if str(exact_ticket.get("description") or "").strip():
            disposition = "information_already_available"
        elif any(
            str(note.get("createdByContactID") or "") == contact_id and
            str(note.get("description") or "").strip()
            for note in notes
        ):
            disposition = "information_already_available"
        else:
            disposition = ""
    else:
        disposition = ""
    if not disposition and any(
        str(note.get("title") or "") == question.title and
        str(note.get("description") or "") == body
        for note in notes
    ):
        disposition = "already_present"
    if disposition:
        return JsonClientQuestionIntent(
            disposition, ticket_id, question.question_id,
            question.template_id, digest, evidence_sha256, baseline, None, None,
        )
    return JsonClientQuestionIntent(
        "proposed_not_authorized", ticket_id, question.question_id,
        question.template_id, digest, evidence_sha256, baseline,
        "service.ticket.client.notification.create",
        {
            "workflow_id": CLIENT_QUESTION_WORKFLOW_ID,
            "template_id": question.template_id,
            "ticket_number": ticket_number,
            "payload": {"ticketID": ticket_id},
        },
    )
