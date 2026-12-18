"""Route vendor confirmation through Jason's existing approvals and Teams.

The recipient confirms classification only. The filing workflow independently
checks its source, the approved destination, and its own execution authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import secrets
from typing import Any, Mapping

from communication.audience.models import AudienceType, MessagePurpose
from connectors.src.jason_connectors.approval_requests import (
    ApprovalEvidenceReference, ApprovalPresentation, ApprovalRequest, ApprovalRequestStatus,
)
from .universal_interaction.owner_requests import interaction_from_owner_approval
from .universal_interaction.contracts import InteractionKind
from .universal_interaction.service import AuthorizedRoute

CAPABILITY = "finance.vendor.confirm"
MODE = "vendor:confirm-for-filing"
PREFIX = "vendorapproval-"
WORKFLOW = "finance_vendor_review"
FIELDS = ("mailbox", "message_id", "attachment_id", "sender", "vendor_name",
          "bill_to_legal_owner", "invoice_number", "invoice_date", "window_start", "window_end")


def _digest(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def _scope(policy: Mapping[str, Any]) -> str:
    review, service = policy.get("vendor_review"), policy.get("service_identity")
    filing, dest = policy.get("invoice_filing"), policy.get("canonical_invoice")
    if (policy.get("enabled") is not True or not isinstance(review, Mapping)
            or review.get("enabled") is not True or not isinstance(service, Mapping)
            or not isinstance(filing, Mapping) or not isinstance(dest, Mapping)):
        raise PermissionError("vendor confirmation is not enabled")
    return _digest({"service": dict(service), "mailboxes": policy.get("approved_mailboxes"),
                    "business_owners": filing.get("business_owners"),
                    "excluded_vendors": filing.get("excluded_vendors"),
                    "destination": dest.get("provider_readback_ref")})


def _candidate(value: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) not in (set(FIELDS), set(FIELDS) | {"attachment_sha256"}):
        raise ValueError("complete source evidence required")
    if any(not isinstance(value[k], str) or not value[k].strip() or value[k] != value[k].strip()
           or len(value[k]) > 1024 for k in FIELDS):
        raise ValueError("invalid source evidence")
    data = {key: value[key] for key in FIELDS}
    if "attachment_sha256" in value:
        from .financial_document_discovery import attachment_identification_scope
        if (not isinstance(value["attachment_sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", value["attachment_sha256"])
                or data["mailbox"] not in attachment_identification_scope(policy).get("mailboxes", ())):
            raise PermissionError("attachment identity scope or fingerprint is invalid")
        data["attachment_sha256"] = value["attachment_sha256"]
    owners = policy.get("invoice_filing", {}).get("business_owners", [])
    excluded = policy.get("invoice_filing", {}).get("excluded_vendors", [])
    if (data["mailbox"] not in policy.get("approved_mailboxes", [])
            or not re.fullmatch(r"[^@\s]+@[^@\s]+", data["sender"])
            or data["sender"] != data["sender"].casefold()
            or not isinstance(owners, list) or not isinstance(excluded, list)
            or sum(isinstance(v, str) and v.strip().casefold() == data["bill_to_legal_owner"].casefold()
                   for v in owners) != 1
            or any(isinstance(v, str) and v.strip() and v.casefold() in data["vendor_name"].casefold()
                   for v in excluded)):
        raise PermissionError("vendor candidate is outside the approved business scope")
    try:
        start = datetime.fromisoformat(data["window_start"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(data["window_end"].replace("Z", "+00:00"))
        datetime.strptime(data["invoice_date"], "%Y-%m-%d")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError
    except ValueError:
        raise ValueError("invalid invoice or source window") from None
    return data


def _presentation(data: Mapping[str, str]) -> ApprovalPresentation:
    return ApprovalPresentation(
        title="Confirm a new vendor",
        summary=("Is this an AOT vendor? Approving allows Jason to file this invoice "
                 "and future verified invoices from this sender."),
        facts=(("Vendor", data["vendor_name"]), ("Invoice", data["invoice_number"]),
               ("Invoice date", data["invoice_date"]), ("Sender", data["sender"]),
               ("Billed to", data["bill_to_legal_owner"]), ("Received by", data["mailbox"])),
    )


def revalidate_vendor_source(reads: Any, candidate: Mapping[str, Any], policy: Mapping[str, Any],
                             attachment_verifier: Any | None = None) -> bool:
    """Repeat exact governed mail reads before creating an actionable card."""
    from .financial_document_discovery_maintenance import explicit_message_document_facts
    try:
        data = _candidate(candidate, policy)
        def read(capability, arguments):
            result = reads.execute(capability, arguments)
            if (not isinstance(result, Mapping) or result.get("status") != "succeeded"
                    or not isinstance(result.get("evidence"), Mapping)
                    or not isinstance(result["evidence"].get("data"), Mapping)):
                raise PermissionError("governed source read failed")
            if capability == "communication.mail.attachment.document.facts.read" and (
                    result.get("stage") != "completed" or result.get("capability") != capability
                    or result.get("provider") != "microsoft_graph"
                    or result["evidence"].get("provider") != "microsoft_graph"
                    or result["evidence"].get("provider_capability") != "microsoft_graph.mail.attachment.document.facts.read"):
                raise PermissionError("attachment identification did not return governed Graph evidence")
            return result["evidence"]["data"]
        args = {"mailbox": data["mailbox"], "message_id": data["message_id"]}
        message = read("communication.mail.message.read", args)
        attachments = read("communication.mail.attachment.search", {**args, "page_size": 25})
        item = message.get("item")
        files = attachments.get("items")
        if (message.get("mailbox") != data["mailbox"] or not isinstance(item, Mapping)
                or item.get("id") != data["message_id"] or item.get("sender_verified") is not True
                or str(item.get("sender") or "").casefold() != data["sender"]
                or not isinstance(item.get("to_recipients"), list)
                or not isinstance(item.get("cc_recipients"), list)
                or data["mailbox"].casefold() not in {
                    str(v).strip().casefold() for v in [*item["to_recipients"], *item["cc_recipients"]]}
                or attachments.get("mailbox") != data["mailbox"]
                or attachments.get("message_id") != data["message_id"]
                or not isinstance(files, list) or len(files) >= 25 or attachments.get("has_more")):
            return False
        eligible = [f for f in files if isinstance(f, Mapping) and not f.get("is_inline")
                    and str(f.get("name") or "").casefold().endswith(".pdf")]
        facts = explicit_message_document_facts(item, eligible)
        if "attachment_sha256" in data:
            from .financial_document_discovery import read_attachment_identity
            if facts or any(not isinstance(f, Mapping) or type(f.get("is_inline")) is not bool for f in files):
                return False
            if len([f for f in files if f["is_inline"] is False]) != 1:
                return False
            derived = read_attachment_identity(
                invoke=lambda capability, **kw: read(capability, kw), policy=policy,
                mailbox=data["mailbox"], message=item, files=eligible)
            if derived is None or derived[1] != data["attachment_sha256"]:
                return False
            facts = derived[0]
        if not callable(getattr(attachment_verifier, "verify", None)):
            return False
        return (len(eligible) == 1 and eligible[0].get("id") == data["attachment_id"]
                and facts.get("document_type") == "invoice"
                and all(facts.get(k) == data[k] for k in
                        ("vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date"))
                and attachment_verifier.verify(mailbox=data["mailbox"], message_id=data["message_id"],
                    attachment_id=data["attachment_id"], expected_sha256=data.get("attachment_sha256"),
                    max_bytes=policy.get("detection_rules", {}).get("max_attachment_hash_bytes", 4 * 1024 * 1024)) is True)
    except (PermissionError, LookupError, OSError, ValueError, RuntimeError):
        return False


@dataclass(frozen=True)
class RecipientApprovalAuthority:
    identities: Any

    def can_approve(self, *, approver_identity_id, organization_id, client_id, capability, requested_mode):
        identity = self.identities.get(approver_identity_id)
        return (organization_id == "aot" and client_id is None and capability == CAPABILITY
                and requested_mode == MODE and identity is not None
                and identity.identity_id == approver_identity_id
                and identity.organization_id == "aot" and identity.status == "active"
                and getattr(identity, "identity_type", None) == "human")


@dataclass
class RecipientVendorReview:
    approvals: Any
    interactions: Any
    bindings: Any
    identities: Any
    configuration: Any
    revalidate_source: Any
    clock: Any = lambda: datetime.now(timezone.utc)

    def _recipient(self, email: str, tenant: str):
        binding = self.bindings.find_active_by_email(email_address=email)
        if (binding is None or binding.status != "active" or binding.client_id is not None
                or binding.microsoft_tenant_id != tenant
                or str(binding.email_address or "").casefold() != email.casefold()):
            raise PermissionError("no unique active recipient binding")
        reverse = self.bindings.find(microsoft_tenant_id=tenant, microsoft_object_id=binding.microsoft_object_id)
        if reverse != binding:
            raise PermissionError("recipient identity binding changed")
        identity = self.identities.get(binding.jason_identity_id)
        if (identity is None or identity.status != "active" or identity.organization_id != "aot"
                or identity.identity_id != binding.jason_identity_id
                or getattr(identity, "identity_type", None) != "human"):
            raise PermissionError("recipient is not an active AOT person")
        return binding

    def issue_candidates(self, *, policy: Mapping[str, Any], candidates: tuple) -> dict[str, int]:
        scope = _scope(policy)
        config = self.configuration.load()
        if not config.enabled:
            raise PermissionError("existing Teams workflow is disabled")
        counts = {"requested": 0, "already_requested": 0, "needs_review": 0}
        for raw in candidates:
            try:
                data = _candidate(raw, policy)
                binding = self._recipient(data["mailbox"], policy["service_identity"]["microsoft_tenant_id"])
                if self.revalidate_source(data, policy) is not True:
                    raise PermissionError("source evidence changed")
                material = {**data, "scope": scope, "recipient_id": binding.jason_identity_id}
                fingerprint = _digest(material)
                approval_id = PREFIX + fingerprint[:32]
                if self.approvals.repository.get(approval_id) is not None:
                    counts["already_requested"] += 1
                    continue
                now = self.clock()
                if now.tzinfo is None:
                    raise ValueError("aware clock required")
                expires = config.calendar.add_minutes(now, config.raw["escalation_business_minutes"])
                challenge = secrets.token_hex(24)
                request = ApprovalRequest(
                    approval_id=approval_id, request_id="vendor-review:" + fingerprint,
                    correlation_id="vendor-review:" + fingerprint,
                    organization_id="aot", client_id=None,
                    requested_by=policy["service_identity"]["subject_id"],
                    capability=CAPABILITY, requested_mode=MODE, requested_at=now, expires_at=expires,
                    authorized_approver_ids=(binding.jason_identity_id,),
                    evidence_references=(ApprovalEvidenceReference(
                        artifact_id="mail:" + fingerprint, organization_id="aot", content_sha256=fingerprint),),
                    presentation=_presentation(data),
                    metadata={**data, "scope_sha256": scope, "candidate_sha256": fingerprint,
                              "card_instance_challenge": challenge,
                              "card_instance_challenge_sha256": sha256(challenge.encode()).hexdigest()},
                )
                self.approvals.create(request, now=now)
                self.interactions.dispatch(interaction_from_owner_approval(
                    request, interaction_id="vendor-review." + fingerprint, workflow=WORKFLOW))
                counts["requested"] += 1
            except (PermissionError, ValueError, LookupError, OSError, RuntimeError):
                # Never blindly resend after an ambiguous Teams outcome.
                counts["needs_review"] += 1
        return counts

    def approved_mapping(self, *, facts: Mapping[str, Any], sender: str,
                         policy: Mapping[str, Any]) -> Mapping[str, Any] | None:
        scope = _scope(policy)
        matches = []
        for request in self.approvals.repository.list_all():
            if (request.status is not ApprovalRequestStatus.APPROVED or request.capability != CAPABILITY
                    or request.requested_mode != MODE or request.organization_id != "aot"
                    or request.client_id is not None or request.requested_by != policy["service_identity"]["subject_id"]
                    or request.metadata.get("scope_sha256") != scope):
                continue
            try:
                data = _candidate({key: request.metadata[key] for key in (*FIELDS, "attachment_sha256") if key in request.metadata}, policy)
                binding = self._recipient(data["mailbox"], policy["service_identity"]["microsoft_tenant_id"])
                material = {**data, "scope": scope, "recipient_id": binding.jason_identity_id}
                fingerprint = _digest(material)
                receipt = self.approvals.repository.accepted_decision(request.approval_id)
                if (request.approval_id != PREFIX + fingerprint[:32]
                        or request.metadata.get("candidate_sha256") != fingerprint
                        or request.request_id != "vendor-review:" + fingerprint
                        or request.correlation_id != "vendor-review:" + fingerprint
                        or request.authorized_approver_ids != (binding.jason_identity_id,)
                        or request.presentation != _presentation(data)
                        or set(request.metadata) != set(data) | {"scope_sha256", "candidate_sha256",
                            "card_instance_challenge", "card_instance_challenge_sha256"}
                        or len(request.evidence_references) != 1
                        or request.evidence_references[0].content_sha256 != fingerprint
                        or request.evidence_references[0].artifact_id != "mail:" + fingerprint
                        or request.evidence_references[0].organization_id != "aot"
                        or receipt is None or receipt.status != "approved" or receipt.channel != "microsoft_teams"
                        or receipt.decided_by != binding.jason_identity_id
                        or not re.fullmatch(r"[0-9a-f]{64}", receipt.authentication_evidence_hash or "")
                        or not request.requested_at <= receipt.decided_at < request.expires_at):
                    continue
            except (PermissionError, KeyError, ValueError, TypeError):
                continue
            if (data["sender"].casefold() != str(sender).casefold()
                    or data["vendor_name"].casefold() != str(facts.get("vendor_name", "")).casefold()
                    or data["bill_to_legal_owner"].casefold() != str(facts.get("bill_to_legal_owner", "")).casefold()):
                continue
            key = _digest([data["vendor_name"].casefold(), data["bill_to_legal_owner"].casefold(),
                           data["sender"].casefold()])
            matches.append({"vendor_name": data["vendor_name"], "vendor_id": "confirmed-" + key[:24],
                            "legal_owner": data["bill_to_legal_owner"], "verification_status": "verified",
                            "billing_senders": [data["sender"]],
                            "evidence_ref": "teams:vendor-confirmation:" + request.approval_id})
        return matches[0] if matches and len({row["vendor_id"] for row in matches}) == 1 else None

    def verify_mapping(self, mapping: Mapping[str, Any], policy: Mapping[str, Any]) -> bool:
        senders = mapping.get("billing_senders") if isinstance(mapping, Mapping) else None
        if not isinstance(senders, list) or len(senders) != 1:
            return False
        facts = {"vendor_name": mapping.get("vendor_name"),
                 "bill_to_legal_owner": mapping.get("legal_owner")}
        return self.approved_mapping(facts=facts, sender=senders[0], policy=policy) == mapping

    def approved_windows(self, *, policy: Mapping[str, Any]) -> tuple[Mapping[str, str], ...]:
        """Find original invoice windows whose signed recipient decision is still valid."""
        from .financial_document_discovery import _digest as source_digest
        windows = []
        for request in self.approvals.repository.list_all():
            if request.status is not ApprovalRequestStatus.APPROVED or request.capability != CAPABILITY:
                continue
            try:
                data = _candidate({key: request.metadata[key] for key in (*FIELDS, "attachment_sha256") if key in request.metadata}, policy)
                mapping = self.approved_mapping(facts=data, sender=data["sender"], policy=policy)
                if mapping is None:
                    continue
                windows.append({"approval_id": request.approval_id,
                                "window_start": data["window_start"], "window_end": data["window_end"],
                                "source_key": source_digest(data["mailbox"], data["message_id"],
                                                            mapping["vendor_id"])})
            except (PermissionError, KeyError, ValueError, TypeError):
                continue
        return tuple(windows)


@dataclass(frozen=True)
class RecipientVendorRouteAuthority:
    approvals: Any
    policy: Any

    def authorize(self, spec):
        current = self.policy()
        request = self.approvals.repository.get(spec.approval_id)
        if (request is None or request.status is not ApprovalRequestStatus.PENDING
                or request.capability != CAPABILITY or request.requested_mode != MODE
                or not request.approval_id.startswith(PREFIX)
                or request.requested_by != current["service_identity"]["subject_id"]
                or request.metadata.get("scope_sha256") != _scope(current)
                or request.organization_id != "aot" or request.client_id is not None
                or len(request.authorized_approver_ids) != 1
                or spec.workflow != WORKFLOW or spec.kind is not InteractionKind.APPROVAL):
            raise PermissionError("vendor confirmation route is not authorized")
        data = _candidate({key: request.metadata[key] for key in (*FIELDS, "attachment_sha256") if key in request.metadata}, current)
        fingerprint = _digest({**data, "scope": _scope(current),
                               "recipient_id": request.authorized_approver_ids[0]})
        if (request.approval_id != PREFIX + fingerprint[:32]
                or request.metadata.get("candidate_sha256") != fingerprint
                or request.presentation != _presentation(data)):
            raise PermissionError("vendor confirmation evidence changed")
        return AuthorizedRoute(
            recipient_identity_id=request.authorized_approver_ids[0], organization_id="aot", client_id=None,
            audience_type=AudienceType.INTERNAL_TECHNICIAN, purpose=MessagePurpose.APPROVAL_REQUEST,
            channels=("teams",), authorization_ref="vendor-review:" + fingerprint, allowed=True)


@dataclass(frozen=True)
class RecipientVendorSendAuthority:
    policy: Any

    def can_communicate(self, *, workflow, sender_identity_id, recipient_identity_id,
                        organization_id, client_id, kind, purpose):
        current = self.policy()
        _scope(current)
        return (workflow == WORKFLOW and sender_identity_id == current["service_identity"]["subject_id"]
                and bool(recipient_identity_id) and organization_id == "aot" and client_id is None
                and kind == "approval" and purpose is MessagePurpose.APPROVAL_REQUEST)
