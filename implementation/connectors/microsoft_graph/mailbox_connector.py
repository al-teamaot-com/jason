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

    provider_name = "microsoft_graph"
    capabilities = frozenset(
        {
            "microsoft_graph.mail.message.search",
            "microsoft_graph.mail.message.read",
            "microsoft_graph.mail.attachment.search",
            "microsoft_graph.mail.attachment.hash.read",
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
                or not scope or context.requester_kind != "service" or context.mode != "observe"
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
