from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import re
from typing import Any, Mapping, Protocol
from urllib.parse import urlsplit

from orchestrator.teams_conversation_flow import (
    ConversationClarificationRequiredError,
    ConversationGuidanceRequiredError,
    ConversationIntentUnresolvedError,
    TeamsConversationPrincipalEvidence,
    TeamsConversationRequest,
)


class ConversationTransportAuthenticator(Protocol):
    def authenticate(self, envelope: Mapping[str, Any]) -> str: ...


class ConversationReplayStore(Protocol):
    def claim(self, request_id: str) -> bool: ...


class ConversationAuditSink(Protocol):
    def append(self, event_type: str, payload: Mapping[str, Any]) -> None: ...


class GovernedConversationFlowResult(Protocol):
    transport_message_id: str


class GovernedConversationFlow(Protocol):
    def handle(self, request: TeamsConversationRequest) -> GovernedConversationFlowResult: ...


class GovernedProcurementInteractionFlow(Protocol):
    def handle_url(
        self,
        *,
        url: str,
        microsoft_tenant_id: str,
        microsoft_object_id: str,
        conversation_id: str,
        message_id: str,
        occurred_at: datetime,
        ticket_number_hint: str | None = None,
    ) -> Mapping[str, Any]: ...

    def handle_vendor_document_text(
        self,
        *,
        document: Mapping[str, Any],
        microsoft_tenant_id: str,
        microsoft_object_id: str,
        conversation_id: str,
        message_id: str,
        occurred_at: datetime,
    ) -> Mapping[str, Any]: ...

    def handle_submit(
        self,
        *,
        submission_id: str,
        selections: Mapping[str, str],
        microsoft_tenant_id: str,
        microsoft_object_id: str,
        conversation_id: str,
        channel_response_id: str,
        submitted_at: datetime,
    ) -> Mapping[str, Any]: ...


class GovernedBillingDispositionInteractionFlow(Protocol):
    def handle(
        self,
        *,
        case_key: str,
        disposition: str,
        microsoft_tenant_id: str,
        microsoft_object_id: str,
        conversation_id: str,
        channel_response_id: str,
        decided_at: datetime,
    ) -> Mapping[str, Any]: ...


class GovernedApprovalInteractionFlow(Protocol):
    def handle(
        self,
        *,
        approval_id: str,
        decision: str,
        selections: Mapping[str, str],
        microsoft_tenant_id: str,
        microsoft_object_id: str,
        conversation_id: str,
        channel_response_id: str,
        decided_at: datetime,
    ) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ApprovalSubmitEvidence:
    approval_id: str
    decision: str
    selections: Mapping[str, str]
    channel_response_id: str
    # Transport-side SDK replyToId observation, NOT cryptographic card proof.
    callback_reply_to_id: str | None = None


@dataclass(frozen=True, slots=True)
class ProcurementSubmitEvidence:
    submission_id: str
    selections: Mapping[str, str]
    channel_response_id: str


@dataclass(frozen=True, slots=True)
class HardwareBillingDispositionEvidence:
    case_key: str
    disposition: str
    channel_response_id: str


_TICKET_NUMBER_RE = re.compile(r"\bT\d{8}\.\d{4}\b", re.IGNORECASE)
_HTTPS_URL_RE = re.compile(r"https://[^\s<>]+", re.IGNORECASE)
# These are development or documentation destinations, not vendor product
# pages. A GitHub PR mentioning "invoice/part/PO" must not be intercepted
# by procurement; the authenticated conversation handler must see it.
_NON_PROCUREMENT_LINK_HOSTS = frozenset({
    "github.com", "gitlab.com", "bitbucket.org", "dev.azure.com",
    "learn.microsoft.com", "docs.microsoft.com", "teams.microsoft.com",
})
_PROCUREMENT_INTENT_RE = re.compile(
    r"\b(?:procurement|quote|invoice|purchase|order|product|part|buy|price|source)\b",
    re.IGNORECASE,
)


def _procurement_url_context(text: str) -> tuple[str | None, str | None]:
    value = str(text or "").strip()
    if not value:
        return None, None
    urls = [match.rstrip(".,;:!?)]}") for match in _HTTPS_URL_RE.findall(value)]
    if len(urls) != 1:
        return None, None
    url = urls[0]
    parsed = urlsplit(url)
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        return None, None
    host = parsed.hostname.casefold().rstrip(".")
    if any(host == excluded or host.endswith("." + excluded)
           for excluded in _NON_PROCUREMENT_LINK_HOSTS):
        # Never convert review, source-control or documentation links into
        # purchase/invoice operations, even when unrelated words are present.
        return None, None

    tickets = [match.upper() for match in _TICKET_NUMBER_RE.findall(value)]
    if len(set(tickets)) > 1:
        return None, None
    ticket = tickets[0] if tickets else None

    if value == url:
        # Retain the established paste-one-product-link workflow for any
        # vendor; supplier domains are NOT an invented new allowlist.
        return url, None
    before_url, _, after_url = value.partition(url)
    if (ticket or _PROCUREMENT_INTENT_RE.search(before_url)
            or _PROCUREMENT_INTENT_RE.search(after_url)):
        return url, ticket
    return None, None


def _validated_card_selections(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("approval selections must be an object")
    if len(value) > 32:
        raise ValueError("approval selections exceed bounded field count")

    normalized: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key).strip()
        if not key or len(key) > 64:
            raise ValueError("approval selection key is invalid")
        if not key[0].isalpha() or any(
            not (char.isalnum() or char in "_.-") for char in key
        ):
            raise ValueError("approval selection key is invalid")
        if not isinstance(raw_value, (str, int, float, bool)):
            raise ValueError("approval selection value is invalid")
        item = str(raw_value).strip()
        if len(item) > 512:
            raise ValueError("approval selection value exceeds bounded size")
        normalized[key] = item
    return normalized


def _conversation_failure_diagnostic(error: Exception) -> dict[str, object]:
    """Return bounded, already-sanitized diagnostic metadata for operator use."""

    fields = {
        "error_type": type(error).__name__,
        "status_code": getattr(error, "status_code", None),
        "retry_after_seconds": getattr(error, "retry_after_seconds", None),
        "service": getattr(error, "service", None),
        "provider_error_type": getattr(error, "provider_error_type", None),
        "provider_error_code": getattr(error, "provider_error_code", None),
        "provider_error_param": getattr(error, "provider_error_param", None),
        "provider_error_message": getattr(error, "provider_error_message", None),
        "provider_trace_id": getattr(error, "provider_trace_id", None),
    }

    return {
        key: value
        for key, value in fields.items()
        if value is not None and value != ""
    }


@dataclass(frozen=True, slots=True)
class OpenClawTeamsConversationEnvelope:
    request_id: str
    correlation_id: str
    issued_at: datetime
    expires_at: datetime
    nonce: str
    text: str
    microsoft_tenant_id: str
    microsoft_object_id: str
    authentication_assurance: str
    conversation_id: str
    message_id: str
    documents: tuple[Mapping[str, Any], ...] = ()
    approval_submit: ApprovalSubmitEvidence | None = None
    procurement_submit: ProcurementSubmitEvidence | None = None
    billing_disposition: HardwareBillingDispositionEvidence | None = None

    @classmethod
    def from_mapping(cls, envelope: Mapping[str, Any]) -> "OpenClawTeamsConversationEnvelope":
        if str(envelope.get("kind", "")).strip() != "conversation.turn":
            raise ValueError("conversation envelope kind is invalid")
        if str(envelope.get("channel", "")).strip() != "msteams":
            raise ValueError("conversation envelope channel is not supported")

        forbidden = {
            "principal",
            "principal_id",
            "organization_id",
            "client_id",
            "capability",
            "capability_name",
            "provider",
            "provider_id",
            "connector",
            "connector_id",
            "arguments",
            "shell",
            "shell_command",
            "target_agent",
            "agent_endpoint",
            "invoke_agent",
        }
        present = sorted(forbidden.intersection(envelope))
        if present:
            raise PermissionError(
                "conversation transport cannot assert Jason authority or execution routing: "
                + ", ".join(present)
            )

        transport_identity = envelope.get("transport_identity")
        if not isinstance(transport_identity, Mapping):
            raise ValueError("conversation transport_identity object is required")
        identity_forbidden = {
            "principal_id",
            "organization_id",
            "client_id",
            "capability",
            "provider",
            "connector",
            "target_agent",
        }
        identity_present = sorted(identity_forbidden.intersection(transport_identity))
        if identity_present:
            raise PermissionError(
                "transport identity cannot assert Jason scope or routing: "
                + ", ".join(identity_present)
            )

        values = {
            "request_id": str(envelope.get("request_id", "")).strip(),
            "correlation_id": str(envelope.get("correlation_id", "")).strip(),
            "nonce": str(envelope.get("nonce", "")).strip(),
            "text": str(envelope.get("text", "")).strip(),
            "microsoft_tenant_id": str(
                transport_identity.get("microsoft_tenant_id", "")
            ).strip(),
            "microsoft_object_id": str(
                transport_identity.get("microsoft_object_id", "")
            ).strip(),
            "authentication_assurance": str(
                transport_identity.get("authentication_assurance", "")
            ).strip(),
            "conversation_id": str(envelope.get("conversation_id", "")).strip(),
            "message_id": str(envelope.get("message_id", "")).strip(),
        }
        missing = sorted(name for name, value in values.items() if not value)
        if missing:
            raise ValueError(
                "conversation envelope fields are empty: " + ", ".join(missing)
            )
        if values["authentication_assurance"] != "botframework-authenticated":
            raise PermissionError(
                "Teams conversation requires Bot Framework authenticated identity evidence"
            )

        documents: tuple[Mapping[str, Any], ...] = ()
        raw_documents = envelope.get("documents")
        if raw_documents is not None:
            if not isinstance(raw_documents, list) or not 1 <= len(raw_documents) <= 3:
                raise ValueError("conversation documents are invalid")
            parsed_documents = []
            allowed_document_keys = {
                "name", "content_type", "size", "sha256", "extracted_text", "source_id"
            }
            for raw in raw_documents:
                if not isinstance(raw, Mapping) or set(raw) - allowed_document_keys:
                    raise ValueError("conversation document object is invalid")
                name = str(raw.get("name") or "").strip()
                content_type = str(raw.get("content_type") or "").strip().casefold()
                digest = str(raw.get("sha256") or "").strip().casefold()
                text = str(raw.get("extracted_text") or "").strip()
                source_id = str(raw.get("source_id") or "").strip()
                try:
                    size = int(raw.get("size"))
                except Exception as exc:
                    raise ValueError("conversation document size is invalid") from exc
                if not name or len(name) > 255 or content_type not in ("application/pdf", "application/octet-stream"):
                    raise ValueError("conversation document metadata is invalid")
                if not 1 <= size <= 6 * 1024 * 1024:
                    raise ValueError("conversation document size is invalid")
                if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                    raise ValueError("conversation document digest is invalid")
                if ((content_type == "application/octet-stream" and text)
                        or len(text) > 48_000 or len(source_id) > 256):
                    raise ValueError("conversation document evidence is invalid")
                parsed_documents.append({
                    "name": name, "content_type": content_type, "size": size,
                    "sha256": digest, "extracted_text": text, "source_id": source_id,
                })
            documents = tuple(parsed_documents)

        approval_submit = None
        procurement_submit = None
        billing_disposition = None
        interaction = envelope.get("interaction")
        if interaction is not None:
            if not isinstance(interaction, Mapping):
                raise ValueError("conversation interaction object is invalid")
            kind = str(interaction.get("kind") or "").strip()
            if kind != "approval.submit" and "callback_reply_to_id" in interaction:
                raise PermissionError("callback reply-to evidence belongs only to signed approval submit")
            allowed_interaction_keys = {
                "kind", "approval_id", "decision", "submission_id",
                "case_key", "disposition", "selections", "channel_response_id",
                "callback_reply_to_id",
            }
            if set(interaction) - allowed_interaction_keys:
                raise PermissionError(
                    "conversation interaction contains unsupported authority fields"
                )
            selections = _validated_card_selections(interaction.get("selections"))
            channel_response_id = str(
                interaction.get("channel_response_id") or ""
            ).strip()
            if not channel_response_id or channel_response_id != values["message_id"]:
                raise ValueError(
                    "interaction response id does not match Teams message"
                )

            if kind == "approval.submit":
                approval_id = str(interaction.get("approval_id") or "").strip()
                decision = str(interaction.get("decision") or "").strip().casefold()
                if not approval_id or len(approval_id) > 256:
                    raise ValueError("approval interaction id is invalid")
                if decision not in {"approve", "deny", "request_changes"}:
                    raise ValueError("approval interaction decision is invalid")
                reply_to = interaction.get("callback_reply_to_id")
                if reply_to is not None and (
                    not isinstance(reply_to, str)
                    or len(reply_to) > 256
                    or not re.fullmatch(r"[A-Za-z0-9:._/-]{1,256}", reply_to)
                ):
                    raise ValueError("approval callback reply-to ID is invalid")
                approval_submit = ApprovalSubmitEvidence(
                    approval_id=approval_id,
                    decision=decision,
                    selections=selections,
                    channel_response_id=channel_response_id,
                    callback_reply_to_id=reply_to,
                )
            elif kind == "procurement.submit":
                submission_id = str(
                    interaction.get("submission_id") or ""
                ).strip()
                if not submission_id or len(submission_id) > 256:
                    raise ValueError("procurement submission id is invalid")
                if interaction.get("approval_id") or interaction.get("decision"):
                    raise PermissionError(
                        "procurement submission cannot assert approval authority"
                    )
                procurement_submit = ProcurementSubmitEvidence(
                    submission_id=submission_id,
                    selections=selections,
                    channel_response_id=channel_response_id,
                )
            elif kind == "hardware.billing.disposition":
                case_key = str(interaction.get("case_key") or "").strip()
                disposition = str(
                    interaction.get("disposition") or ""
                ).strip().casefold()
                if not case_key or len(case_key) > 256:
                    raise ValueError("hardware billing case key is invalid")
                if disposition not in {
                    "charge_needed", "not_billable", "already_handled"
                }:
                    raise ValueError("hardware billing disposition is invalid")
                if selections:
                    raise PermissionError(
                        "hardware billing disposition does not accept mutable selections"
                    )
                if (
                    interaction.get("approval_id")
                    or interaction.get("decision")
                    or interaction.get("submission_id")
                ):
                    raise PermissionError(
                        "hardware billing disposition cannot assert other workflow authority"
                    )
                billing_disposition = HardwareBillingDispositionEvidence(
                    case_key=case_key,
                    disposition=disposition,
                    channel_response_id=channel_response_id,
                )
            else:
                raise ValueError("conversation interaction kind is invalid")

        issued_at = _parse_utc(str(envelope.get("issued_at", "")))
        expires_at = _parse_utc(str(envelope.get("expires_at", "")))
        return cls(
            request_id=values["request_id"],
            correlation_id=values["correlation_id"],
            issued_at=issued_at,
            expires_at=expires_at,
            nonce=values["nonce"],
            text=values["text"],
            microsoft_tenant_id=values["microsoft_tenant_id"],
            microsoft_object_id=values["microsoft_object_id"],
            authentication_assurance=values["authentication_assurance"],
            conversation_id=values["conversation_id"],
            message_id=values["message_id"],
            documents=documents,
            approval_submit=approval_submit,
            procurement_submit=procurement_submit,
            billing_disposition=billing_disposition,
        )


@dataclass(frozen=True, slots=True)
class GovernedOpenClawTeamsConversationIngress:
    """Authenticate an OpenClaw Teams turn and hand only identity evidence/text to Jason.

    OpenClaw may attest the Microsoft transport identity only after Bot Framework
    authentication. It may not assert a Jason principal, organization, client,
    capability, provider, shell command, or agent route. Jason derives those through
    its own identity, planning, authority, policy, and orchestration boundaries.
    """

    authenticator: ConversationTransportAuthenticator
    replay: ConversationReplayStore
    audit: ConversationAuditSink
    flow: GovernedConversationFlow
    allowed_machine_identities: frozenset[str]
    approval_flow: GovernedApprovalInteractionFlow | None = None
    procurement_flow: GovernedProcurementInteractionFlow | None = None
    billing_disposition_flow: GovernedBillingDispositionInteractionFlow | None = None
    document_duplicate_gate: Any | None = None
    document_duplicate_check_required: bool = False
    max_clock_skew_seconds: int = 60

    def handle(self, envelope: Mapping[str, Any]) -> dict[str, Any]:
        request_id = str(envelope.get("request_id", "unknown"))
        correlation_id = str(envelope.get("correlation_id", "unknown"))

        try:
            machine_identity = self.authenticator.authenticate(envelope)
        except Exception:
            return self._reject(
                request_id=request_id,
                correlation_id=correlation_id,
                reason="transport_authentication_failed",
            )
        if machine_identity not in self.allowed_machine_identities:
            return self._reject(
                request_id=request_id,
                correlation_id=correlation_id,
                reason="machine_identity_not_allowed",
                machine_identity=machine_identity,
            )

        try:
            parsed = OpenClawTeamsConversationEnvelope.from_mapping(envelope)
        except PermissionError:
            return self._reject(
                request_id=request_id,
                correlation_id=correlation_id,
                reason="transport_authority_assertion_forbidden",
                machine_identity=machine_identity,
            )
        except (TypeError, ValueError):
            return self._reject(
                request_id=request_id,
                correlation_id=correlation_id,
                reason="invalid_conversation_contract",
                machine_identity=machine_identity,
            )

        freshness_error = self._freshness_error(parsed)
        if freshness_error is not None:
            return self._reject(
                request_id=parsed.request_id,
                correlation_id=parsed.correlation_id,
                reason=freshness_error,
                machine_identity=machine_identity,
            )
        if not self.replay.claim(parsed.request_id):
            return self._reject(
                request_id=parsed.request_id,
                correlation_id=parsed.correlation_id,
                reason="replay_detected",
                machine_identity=machine_identity,
            )

        message_claim_key = _teams_message_claim_key(parsed)
        if not self.replay.claim(message_claim_key):
            self.audit.append(
                "openclaw.teams_conversation_duplicate_suppressed",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "microsoft_tenant_id": parsed.microsoft_tenant_id,
                    "microsoft_object_id": parsed.microsoft_object_id,
                    "conversation_id": parsed.conversation_id,
                    "message_id": parsed.message_id,
                },
            )
            return {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "status": "duplicate",
                "error_code": "duplicate_message",
                "message_id": parsed.message_id,
            }

        self.audit.append(
            "openclaw.teams_conversation_authenticated",
            {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "machine_identity": machine_identity,
                "microsoft_tenant_id": parsed.microsoft_tenant_id,
                "microsoft_object_id": parsed.microsoft_object_id,
                "conversation_id": parsed.conversation_id,
                "message_id": parsed.message_id,
            },
        )

        if parsed.approval_submit is not None:
            if self.approval_flow is None:
                return self._reject(
                    request_id=parsed.request_id,
                    correlation_id=parsed.correlation_id,
                    reason="approval_interaction_not_configured",
                    machine_identity=machine_identity,
                )
            try:
                approval_result = dict(
                    self.approval_flow.handle(
                        approval_id=parsed.approval_submit.approval_id,
                        decision=parsed.approval_submit.decision,
                        selections=parsed.approval_submit.selections,
                        microsoft_tenant_id=parsed.microsoft_tenant_id,
                        microsoft_object_id=parsed.microsoft_object_id,
                        conversation_id=parsed.conversation_id,
                        channel_response_id=parsed.approval_submit.channel_response_id,
                        decided_at=parsed.issued_at,
                        **({'signed_envelope': envelope}
                           if (parsed.approval_submit.approval_id.startswith((
                               'planapproval-', 'relapproval-', 'owneruatapproval-'
                           )) or (callable(getattr(self.approval_flow, 'requires_signed_envelope', None))
                                  and self.approval_flow.requires_signed_envelope(
                                      parsed.approval_submit.approval_id) is True)) else {}),
                    )
                )
            except PermissionError as error:
                return self._deny(
                    parsed=parsed,
                    machine_identity=machine_identity,
                    reason="approval_interaction_denied",
                    diagnostic={
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
            except Exception as error:
                self.audit.append(
                    "openclaw.teams_approval_interaction_failed",
                    {
                        "request_id": parsed.request_id,
                        "correlation_id": parsed.correlation_id,
                        "machine_identity": machine_identity,
                        "approval_id": parsed.approval_submit.approval_id,
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
                return {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "status": "failed",
                    "error_code": "approval_interaction_failed",
                }
            self.audit.append(
                "openclaw.teams_approval_interaction_completed",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "approval_id": parsed.approval_submit.approval_id,
                    "decision": parsed.approval_submit.decision,
                },
            )
            approval_result.setdefault("request_id", parsed.request_id)
            approval_result.setdefault("correlation_id", parsed.correlation_id)
            return approval_result

        if parsed.billing_disposition is not None:
            if self.billing_disposition_flow is None:
                return self._reject(
                    request_id=parsed.request_id,
                    correlation_id=parsed.correlation_id,
                    reason="billing_disposition_interaction_not_configured",
                    machine_identity=machine_identity,
                )
            try:
                billing_result = dict(
                    self.billing_disposition_flow.handle(
                        case_key=parsed.billing_disposition.case_key,
                        disposition=parsed.billing_disposition.disposition,
                        microsoft_tenant_id=parsed.microsoft_tenant_id,
                        microsoft_object_id=parsed.microsoft_object_id,
                        conversation_id=parsed.conversation_id,
                        channel_response_id=parsed.billing_disposition.channel_response_id,
                        decided_at=parsed.issued_at,
                    )
                )
            except PermissionError as error:
                return self._deny(
                    parsed=parsed,
                    machine_identity=machine_identity,
                    reason="billing_disposition_interaction_denied",
                    diagnostic={
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
            except Exception as error:
                self.audit.append(
                    "openclaw.teams_billing_disposition_interaction_failed",
                    {
                        "request_id": parsed.request_id,
                        "correlation_id": parsed.correlation_id,
                        "machine_identity": machine_identity,
                        "case_key": parsed.billing_disposition.case_key,
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
                return {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "status": "failed",
                    "error_code": "billing_disposition_interaction_failed",
                }
            self.audit.append(
                "openclaw.teams_billing_disposition_interaction_completed",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "case_key": parsed.billing_disposition.case_key,
                    "disposition": parsed.billing_disposition.disposition,
                },
            )
            billing_result.setdefault("request_id", parsed.request_id)
            billing_result.setdefault("correlation_id", parsed.correlation_id)
            return billing_result

        procurement_url, procurement_ticket = _procurement_url_context(parsed.text)
        if parsed.documents or parsed.procurement_submit is not None or (
            procurement_url is not None and self.procurement_flow is not None
        ):
            if self.procurement_flow is None and not parsed.documents:
                return self._reject(
                    request_id=parsed.request_id,
                    correlation_id=parsed.correlation_id,
                    reason="procurement_interaction_not_configured",
                    machine_identity=machine_identity,
                )
            try:
                if parsed.documents:
                    if parsed.procurement_submit is not None:
                        raise ValueError("document intake cannot be combined with procurement card submit")
                    if len(parsed.documents) != 1:
                        raise ProcurementFlowError(
                            "Send one invoice or quote PDF per Teams message for deterministic processing."
                        )
                    if self.document_duplicate_check_required:
                        if self.document_duplicate_gate is None:
                            raise PermissionError("governed document duplicate check unavailable")
                        checked = self.document_duplicate_gate.check(
                            microsoft_tenant_id=parsed.microsoft_tenant_id,
                            microsoft_object_id=parsed.microsoft_object_id,
                            conversation_id=parsed.conversation_id,
                            message_id=parsed.message_id,
                            document=parsed.documents[0],
                        )
                        if getattr(checked, "status", None) == "duplicate":
                            return {"request_id": parsed.request_id,
                                    "correlation_id": parsed.correlation_id,
                                    "status": "completed", "document_status": "duplicate",
                                    "reply": {"text": "This document is already in SharePoint. "
                                                       "No further processing is needed."}}
                        if getattr(checked, "status", None) != "not_found":
                            return {"request_id": parsed.request_id,
                                    "correlation_id": parsed.correlation_id,
                                    "status": "blocked", "error_code": "duplicate_check_incomplete",
                                    "reply": {"text": "I could not complete the SharePoint duplicate check. "
                                                       "The document has not been processed."}}
                    if parsed.documents[0]["content_type"] != "application/pdf":
                        if not self.document_duplicate_check_required:
                            raise PermissionError("governed document duplicate check unavailable")
                        return {"request_id": parsed.request_id,
                                "correlation_id": parsed.correlation_id,
                                "status": "completed", "document_status": "not_found",
                                "reply": {"text": "I did not find this document in SharePoint."}}
                    if not parsed.documents[0]["extracted_text"]:
                        return {"request_id": parsed.request_id,
                                "correlation_id": parsed.correlation_id,
                                "status": "blocked", "error_code": "document_text_unavailable",
                                "reply": {"text": "I could not read the document. "
                                                   "It has not been processed."}}
                    if self.procurement_flow is None:
                        raise PermissionError("procurement interaction unavailable")
                    procurement_result = dict(
                        self.procurement_flow.handle_vendor_document_text(
                            document=parsed.documents[0],
                            microsoft_tenant_id=parsed.microsoft_tenant_id,
                            microsoft_object_id=parsed.microsoft_object_id,
                            conversation_id=parsed.conversation_id,
                            message_id=parsed.message_id,
                            occurred_at=parsed.issued_at,
                        )
                    )
                elif parsed.procurement_submit is not None:
                    procurement_result = dict(
                        self.procurement_flow.handle_submit(
                            submission_id=parsed.procurement_submit.submission_id,
                            selections=parsed.procurement_submit.selections,
                            microsoft_tenant_id=parsed.microsoft_tenant_id,
                            microsoft_object_id=parsed.microsoft_object_id,
                            conversation_id=parsed.conversation_id,
                            channel_response_id=parsed.procurement_submit.channel_response_id,
                            submitted_at=parsed.issued_at,
                        )
                    )
                else:
                    procurement_result = dict(
                        self.procurement_flow.handle_url(
                            url=procurement_url or "",
                            microsoft_tenant_id=parsed.microsoft_tenant_id,
                            microsoft_object_id=parsed.microsoft_object_id,
                            conversation_id=parsed.conversation_id,
                            message_id=parsed.message_id,
                            occurred_at=parsed.issued_at,
                            ticket_number_hint=procurement_ticket,
                        )
                    )
            except PermissionError as error:
                return self._deny(
                    parsed=parsed,
                    machine_identity=machine_identity,
                    reason="procurement_interaction_denied",
                    diagnostic={
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
            except Exception as error:
                self.audit.append(
                    "openclaw.teams_procurement_interaction_failed",
                    {
                        "request_id": parsed.request_id,
                        "correlation_id": parsed.correlation_id,
                        "machine_identity": machine_identity,
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:500],
                    },
                )
                return {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "status": "failed",
                    "error_code": "procurement_interaction_failed",
                }
            procurement_result.setdefault("request_id", parsed.request_id)
            procurement_result.setdefault("correlation_id", parsed.correlation_id)
            return procurement_result

        request = TeamsConversationRequest(
            text=parsed.text,
            identity=TeamsConversationPrincipalEvidence(
                microsoft_tenant_id=parsed.microsoft_tenant_id,
                microsoft_object_id=parsed.microsoft_object_id,
                authentication_assurance=parsed.authentication_assurance,
                conversation_id=parsed.conversation_id,
                message_id=parsed.message_id,
            ),
        )
        try:
            result = self.flow.handle(request)
        except PermissionError as error:
            if getattr(error, "code", None) == "APPROVAL_REQUIRED":
                self.audit.append(
                    "openclaw.teams_conversation_approval_required",
                    {
                        "request_id": parsed.request_id,
                        "correlation_id": parsed.correlation_id,
                        "machine_identity": machine_identity,
                    },
                )
                return {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "status": "approval_required",
                    "error_code": "approval_required",
                }
            diagnostic_message = str(error).strip()
            if len(diagnostic_message) > 500:
                diagnostic_message = diagnostic_message[:500] + "..."

            return self._deny(
                parsed=parsed,
                machine_identity=machine_identity,
                reason="conversation_denied",
                diagnostic={
                    "error_type": type(error).__name__,
                    "error_message": diagnostic_message,
                },
            )
        except ConversationClarificationRequiredError as error:
            clarification_text = _clarification_text(error.candidate_facts)
            self.audit.append(
                "openclaw.teams_conversation_clarification_required",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "reason_code": error.reason_code,
                    "candidate_facts": list(error.candidate_facts),
                },
            )
            return {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "status": "clarification_required",
                "error_code": error.reason_code,
                "clarification": {
                    "text": clarification_text,
                    "candidate_facts": list(error.candidate_facts),
                    "requires_complete_request": True,
                },
            }
        except ConversationGuidanceRequiredError as error:
            if error.reason_code == "dynamic_conversation_response":
                self.audit.append(
                    "openclaw.teams_conversation_response_returned",
                    {
                        "request_id": parsed.request_id,
                        "correlation_id": parsed.correlation_id,
                        "machine_identity": machine_identity,
                        "reason_code": error.reason_code,
                    },
                )
                return {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "status": "conversation_response",
                    "reply": {"text": error.guidance_text},
                }
            self.audit.append(
                "openclaw.teams_conversation_guidance_returned",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "reason_code": error.reason_code,
                    "requested_facts": list(error.requested_facts),
                },
            )
            return {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "status": "clarification_required",
                "error_code": error.reason_code,
                "clarification": {
                    "text": error.guidance_text,
                    "candidate_facts": list(error.requested_facts),
                    "requires_complete_request": False,
                },
            }
        except ConversationIntentUnresolvedError:
            return self._reject(
                request_id=parsed.request_id,
                correlation_id=parsed.correlation_id,
                reason="conversation_unresolved",
                machine_identity=machine_identity,
            )
        except Exception as error:
            diagnostic_message = str(error).strip()
            if len(diagnostic_message) > 500:
                diagnostic_message = diagnostic_message[:500] + "..."

            diagnostic = _conversation_failure_diagnostic(error)

            self.audit.append(
                "openclaw.teams_conversation_failed",
                {
                    "request_id": parsed.request_id,
                    "correlation_id": parsed.correlation_id,
                    "machine_identity": machine_identity,
                    "error_type": type(error).__name__,
                    "error_message": diagnostic_message,
                    "diagnostic": diagnostic,
                },
            )

            result = {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "status": "failed",
                "error_code": "conversation_failed",
            }
            if diagnostic:
                result["diagnostic"] = diagnostic
            return result

        orchestration_status = _conversation_orchestration_status(result)
        self.audit.append(
            "openclaw.teams_conversation_completed",
            {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "machine_identity": machine_identity,
                "transport_message_id": result.transport_message_id,
                "orchestration_status": orchestration_status,
            },
        )
        return {
            "request_id": parsed.request_id,
            "correlation_id": parsed.correlation_id,
            "status": "completed",
            "transport_message_id": result.transport_message_id,
            "orchestration_status": orchestration_status,
        }

    def _freshness_error(
        self,
        parsed: OpenClawTeamsConversationEnvelope,
    ) -> str | None:
        now = datetime.now(timezone.utc)
        skew = self.max_clock_skew_seconds
        if parsed.issued_at.timestamp() > now.timestamp() + skew:
            return "request_not_yet_valid"
        if parsed.expires_at <= parsed.issued_at:
            return "request_expiry_invalid"
        if now.timestamp() > parsed.expires_at.timestamp() + skew:
            return "request_expired"
        return None

    def _reject(
        self,
        *,
        request_id: str,
        correlation_id: str,
        reason: str,
        machine_identity: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "request_id": request_id,
            "correlation_id": correlation_id,
            "reason": reason,
        }
        if machine_identity is not None:
            payload["machine_identity"] = machine_identity
        self.audit.append("openclaw.teams_conversation_rejected", payload)
        return {
            "request_id": request_id,
            "correlation_id": correlation_id,
            "status": "rejected",
            "error_code": reason,
        }

    def _deny(
        self,
        *,
        parsed: OpenClawTeamsConversationEnvelope,
        machine_identity: str,
        reason: str,
        diagnostic: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.audit.append(
            "openclaw.teams_conversation_denied",
            {
                "request_id": parsed.request_id,
                "correlation_id": parsed.correlation_id,
                "machine_identity": machine_identity,
                "reason": reason,
                **(dict(diagnostic) if diagnostic is not None else {}),
            },
        )
        return {
            "request_id": parsed.request_id,
            "correlation_id": parsed.correlation_id,
            "status": "denied",
            "error_code": reason,
        }


def _conversation_orchestration_status(result: GovernedConversationFlowResult) -> str:
    explicit = getattr(result, "orchestration_status", None)
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    orchestration = getattr(result, "orchestration", None)
    status = getattr(orchestration, "status", None)
    value = getattr(status, "value", None)
    if isinstance(value, str) and value.strip():
        return value.strip()

    raise RuntimeError(
        "governed conversation flow result did not declare orchestration status"
    )


def _clarification_text(candidate_facts: tuple[str, ...]) -> str:
    if len(candidate_facts) == 2:
        options = f"{candidate_facts[0]} or {candidate_facts[1]}"
    else:
        options = ", ".join(candidate_facts[:-1]) + f", or {candidate_facts[-1]}"

    return (
        "I need one detail before I can continue. "
        f"Do you mean {options}? "
        "Please send a complete request naming the one you want."
    )


def _teams_message_claim_key(parsed: OpenClawTeamsConversationEnvelope) -> str:
    canonical = "\x00".join(
        (
            parsed.microsoft_tenant_id,
            parsed.microsoft_object_id,
            parsed.conversation_id,
            parsed.message_id,
        )
    ).encode("utf-8")
    return "teams-message-v1:" + sha256(canonical).hexdigest()


def _parse_utc(value: str) -> datetime:
    if not value.strip():
        raise ValueError("timestamp is required")
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)
