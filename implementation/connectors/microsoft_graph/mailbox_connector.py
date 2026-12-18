from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, FrozenSet, Mapping

from connectors.core.contracts import (
    AuditSink,
    ConnectorAuthorizationError,
    ConnectorContext,
    ConnectorRequest,
    ConnectorResult,
    require_capability,
)

from .mailbox_reader import MicrosoftGraphMailboxReader


@dataclass(frozen=True, slots=True)
class MicrosoftGraphMailboxConnector:
    reader: MicrosoftGraphMailboxReader
    bindings: object
    approved_mailboxes: FrozenSet[str]
    audit: AuditSink
    service_scopes: Callable[[], Mapping[str, Mapping[str, Any]]] | None = None
    document_facts: Callable[[bytes, Mapping[str, Any]], Mapping[str, Any]] | None = None

    provider_name = "microsoft_graph"
    capabilities = frozenset(
        {
            "microsoft_graph.mail.message.search",
            "microsoft_graph.mail.message.read",
            "microsoft_graph.mail.attachment.search",
            "microsoft_graph.mail.attachment.hash.read",
            "microsoft_graph.mail.attachment.document.facts.read",
        }
    )

    def _tenant(self, context: ConnectorContext, service_scope: Mapping[str, Any] | None = None) -> str:
        binding = self.bindings.find_active_by_jason_identity(
            jason_identity_id=context.principal_id
        )
        if (
            binding is None
            or str(getattr(binding, "status", "") or "").strip() != "active"
        ):
            raise ConnectorAuthorizationError(
                "A unique active Microsoft identity binding is required."
            )
        tenant = str(
            getattr(binding, "microsoft_tenant_id", "") or ""
        ).strip()
        if not tenant:
            raise ConnectorAuthorizationError(
                "The Microsoft identity binding does not identify a tenant."
            )
        if service_scope is not None:
            if (service_scope.get("enabled") is not True
                    or context.mode != "observe"
                    or context.organization_id != "aot"
                    or context.client_id != service_scope.get("client_id")
                    or getattr(binding, "client_id", None) != service_scope.get("client_id")
                    or tenant != service_scope.get("microsoft_tenant_id")
                    or str(getattr(binding, "microsoft_object_id", "")) != service_scope.get("microsoft_object_id")):
                raise ConnectorAuthorizationError(
                    "Financial service identity binding or scope is not verified."
                )
        return tenant

    def _mailbox(self, request: ConnectorRequest, service_scope: Mapping[str, Any] | None = None) -> str:
        mailbox = str(request.arguments.get("mailbox") or "").strip().casefold()
        if not mailbox or "@" not in mailbox:
            raise ValueError("an exact mailbox address is required")
        approved = {value.strip().casefold() for value in self.approved_mailboxes}
        if mailbox not in approved:
            raise ConnectorAuthorizationError(
                "The requested mailbox is not approved for governed mail read."
            )
        if service_scope is not None and mailbox != service_scope.get("mailbox") and not (
                isinstance(service_scope.get("mailboxes"), tuple) and mailbox in service_scope["mailboxes"]):
            raise ConnectorAuthorizationError(
                "Financial service mailbox outside exact approved identity scope."
            )
        return mailbox

    def verified_file_for_transfer(self, request: ConnectorRequest, *,
                                   action: ConnectorRequest, tenant_id: str,
                                   expected_sha256: str) -> bytes:
        """Internal transfer only, called inside a separately governed action.

        Never register this as a read operation or expose bytes via execute().
        Require the original service's live mail boundary as well.
        """
        import hashlib
        import re
        context = request.context
        scope = (self.service_scopes() if self.service_scopes else {}).get(context.principal_id)
        execution = action.context
        if (execution.mode != "execute" or execution.requester_kind != "service"
                or execution.capability != "documentation.invoice.file"
                or execution.principal_id != context.principal_id
                or execution.client_id != context.client_id
                or execution.organization_id != context.organization_id
                or action.arguments.get("sha256") != expected_sha256
                or action.arguments.get("tenant_id") != tenant_id
                or any(action.arguments.get(k) != request.arguments.get(k)
                       for k in ("mailbox", "message_id", "attachment_id", "max_bytes"))
                or not scope or scope.get("facts_only") is True
                or context.requester_kind != "service" or context.mode != "observe"
                or context.capability != "microsoft_graph.mail.attachment.hash.read"
                or self._tenant(context, scope) != tenant_id
                or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)):
            raise ConnectorAuthorizationError("exact financial service mail binding required")
        mailbox = self._mailbox(request, scope)
        args = request.arguments
        data = self.reader._embedded_file(
            microsoft_tenant_id=tenant_id, mailbox=mailbox, message_id=args["message_id"],
            attachment_id=args["attachment_id"], max_bytes=args["max_bytes"],
        )
        if hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ConnectorAuthorizationError("source attachment changed")
        return data

    def _document_identity(self, request, tenant, mailbox, scope):
        """Inspect only an explicitly configured business intake document, in memory."""
        import hashlib
        cfg = scope.get("attachment_identification", {}) if scope else {}
        args = request.arguments
        if (request.context.requester_kind != "service" or mailbox not in cfg.get("mailboxes", ())
                or not callable(self.document_facts) or set(args) != {"mailbox", "message_id", "attachment_id"}
                or any(not isinstance(v, str) or not v.strip() for v in args.values())):
            raise ConnectorAuthorizationError("exact business attachment intake scope required")
        mid, aid = args["message_id"], args["attachment_id"]
        result = {"mailbox": mailbox, "message_id": mid, "attachment_id": aid,
                  "content_exposed": False}
        message = self.reader.read_message(microsoft_tenant_id=tenant, mailbox=mailbox,
                    message_id=mid, verify_sender=True, microsoft_arc=scope.get("microsoft_arc"))
        item = message.get("item", {})
        if (message.get("mailbox") != mailbox or item.get("id") != mid
                or item.get("sender_verified") is not True or not item.get("sender")
                or not isinstance(item.get("to_recipients"), list) or not isinstance(item.get("cc_recipients"), list)
                or mailbox not in {str(v).strip().casefold() for v in
                                   [*item["to_recipients"], *item["cc_recipients"]]}):
            return result
        page = self.reader.attachment_metadata(microsoft_tenant_id=tenant, mailbox=mailbox,
                    message_id=mid, maximum_records=25)
        rows = page.get("items")
        if (page.get("mailbox") != mailbox or page.get("message_id") != mid
                or page.get("has_more") or not isinstance(rows, list) or len(rows) >= 25
                or any(not isinstance(row, Mapping) or type(row.get("is_inline")) is not bool for row in rows)):
            return result
        files = [row for row in rows if row["is_inline"] is False]
        if len(files) != 1:
            return result
        file = files[0]
        name = str(file.get("name") or "").casefold()
        if (file.get("id") != aid or not name.endswith(".pdf")
                or str(file.get("content_type") or "").casefold() != "application/pdf"
                or type(file.get("size")) is not int or not 0 < file["size"] <= cfg["max_bytes"]
                or not any(k in str(item.get("subject") or "").casefold() or k in name
                           for k in cfg["invoice_keywords"])):
            return result
        data = self.reader._embedded_file(microsoft_tenant_id=tenant, mailbox=mailbox,
                    message_id=mid, attachment_id=aid, max_bytes=cfg["max_bytes"])
        facts = self.document_facts(data, dict(cfg, verified_sender=str(item["sender"]).casefold()))
        # This remains a projection, not a general-purpose content read.
        keys = {"document_type", "vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date"}
        if (not isinstance(facts, Mapping) or set(facts) != keys or facts["document_type"] != "invoice"
                or any(not isinstance(v, str) or not v or len(v) > 120 for v in facts.values())
                or sum(o.strip().casefold() == facts["bill_to_legal_owner"].casefold()
                       for o in cfg["business_owners"]) != 1
                or any(v.strip().casefold() in facts["vendor_name"].casefold()
                       for v in cfg["excluded_vendors"])):
            return result
        if self.service_scopes is None or self.service_scopes().get(request.context.principal_id) != scope:
            raise ConnectorAuthorizationError("attachment document intake scope changed")
        return dict(result, document_facts=dict(facts), sha256=hashlib.sha256(data).hexdigest(),
                    size_bytes=len(data))

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        require_capability(request, self.capabilities)
        scopes = self.service_scopes() if self.service_scopes is not None else {}
        scope = scopes.get(request.context.principal_id)
        # A service-bound principal may never be projected as human or agent.
        # Fail before any Graph request even when the mailbox itself matches.
        if scope is not None and request.context.requester_kind != "service":
            raise ConnectorAuthorizationError(
                "Financial mail service scope requires exact service requester kind."
            )
        # The authenticated requester-kind is projected from OrchestrationRequest.
        # Service and agent reads without an exact, enabled service policy must
        # not even reach Microsoft Graph; an information-release denial alone
        # would occur too late (after provider GET).
        if request.context.requester_kind != "human" and scope is None:
            raise ConnectorAuthorizationError(
                "Nonhuman mail read requires exact approved service mailbox scope."
            )
        if (scope is not None and scope.get("facts_only") is True
                and request.context.capability != "microsoft_graph.mail.attachment.document.facts.read"):
            raise ConnectorAuthorizationError("manual validation allows derived attachment facts only")
        tenant = self._tenant(request.context, scope)
        mailbox = self._mailbox(request, scope)

        self.audit.record(
            "connector.requested",
            request.context,
            {
                "provider": self.provider_name,
                "operation": request.context.capability,
                "mailbox": mailbox,
            },
        )

        capability = request.context.capability
        if capability == "microsoft_graph.mail.message.search":
            data = self.reader.search_messages(
                microsoft_tenant_id=tenant,
                mailbox=mailbox,
                maximum_records=int(request.arguments.get("page_size", 25)),
                sender=(
                    str(request.arguments["sender"])
                    if request.arguments.get("sender") is not None
                    else None
                ),
                received_after=(
                    str(request.arguments["received_after"])
                    if request.arguments.get("received_after") is not None
                    else None
                ),
                received_before=(
                    str(request.arguments["received_before"])
                    if request.arguments.get("received_before") is not None
                    else None
                ),
                search_text=(
                    str(request.arguments["search_text"])
                    if request.arguments.get("search_text") is not None
                    else None
                ),
                page_cursor=(
                    str(request.arguments["page_cursor"])
                    if request.arguments.get("page_cursor") is not None
                    else None
                ),
                **({"exclusive_end": True} if scope is not None else {}),
            )
        elif capability == "microsoft_graph.mail.message.read":
            data = self.reader.read_message(
                microsoft_tenant_id=tenant,
                mailbox=mailbox,
                message_id=str(request.arguments.get("message_id") or ""),
                **({"verify_sender": True, "microsoft_arc": scope.get("microsoft_arc")}
                   if scope is not None else {}),
            )
        elif capability == "microsoft_graph.mail.attachment.document.facts.read":
            data = self._document_identity(request, tenant, mailbox, scope)
        elif capability == "microsoft_graph.mail.attachment.hash.read":
            data = self.reader.attachment_hash(
                microsoft_tenant_id=tenant,
                mailbox=mailbox,
                message_id=str(request.arguments.get("message_id") or ""),
                attachment_id=str(request.arguments.get("attachment_id") or ""),
                max_bytes=int(request.arguments.get("max_bytes", 4 * 1024 * 1024)),
            )
        else:
            data = self.reader.attachment_metadata(
                microsoft_tenant_id=tenant,
                mailbox=mailbox,
                message_id=str(request.arguments.get("message_id") or ""),
                maximum_records=int(request.arguments.get("page_size", 25)),
            )

        self.audit.record(
            "connector.completed",
            request.context,
            {
                "provider": self.provider_name,
                "operation": capability,
                "mailbox": mailbox,
            },
        )
        return ConnectorResult(
            capability=capability,
            provider=self.provider_name,
            data=data,
        )
