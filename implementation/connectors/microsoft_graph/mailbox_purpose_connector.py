"""Customer-scoped mailbox purpose read for central governed orchestration.

This connector is not registered or activated by this module. The orchestrator
must separately authorize the requesting principal for the selected client.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID
from typing import Protocol

from kernel.client_boundaries import BoundaryStatus, ClientBoundaryRepository
from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorResult,
    require_capability,
)
from .user_directory import MicrosoftGraphUserDirectoryReader
from .tenant_tokens import GovernedTenantApplicationTokenProvider


class MailboxPurposeEntitlement(Protocol):
    def require_entitled(self, *, context: ConnectorContext, client_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class MicrosoftGraphMailboxPurposeConnector:
    directory: MicrosoftGraphUserDirectoryReader
    boundaries: ClientBoundaryRepository
    audit: AuditSink
    entitlement: MailboxPurposeEntitlement

    provider_name = "microsoft_graph_group_read"
    profile_name = "group-read"
    capabilities = frozenset({"microsoft_graph.mailbox.purpose.get"})

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        require_capability(request, self.capabilities)
        client_id = request.context.client_id
        if not isinstance(client_id, str) or not client_id.strip() or client_id != client_id.strip():
            raise ConnectorAuthorizationError("M365_CLIENT_REQUIRED")
        self.entitlement.require_entitled(context=request.context, client_id=client_id)
        if set(request.arguments) != {"resource_id"}:
            raise ConnectorAuthorizationError("M365_MAILBOX_PURPOSE_ARGUMENTS_INVALID")
        try:
            resource_id = str(UUID(str(request.arguments["resource_id"])))
        except (ValueError, TypeError, AttributeError) as error:
            raise ConnectorAuthorizationError("M365_MAILBOX_OBJECT_INVALID") from error

        boundary = self.boundaries.find_active_for_client(
            client_id=client_id, provider=self.provider_name
        )
        if (boundary is None or boundary.client_id != client_id
                or boundary.provider != self.provider_name
                or boundary.status != BoundaryStatus.VALIDATED
                or boundary.profile != self.profile_name
                or not boundary.consented_at or not boundary.validated_at):
            raise ConnectorAuthorizationError("M365_CLIENT_BOUNDARY_NOT_VALIDATED")
        try:
            tenant_id = str(UUID(str(boundary.external_tenant_id)))
            UUID(str(boundary.application_id))
        except (ValueError, TypeError, AttributeError) as error:
            raise ConnectorAuthorizationError("M365_CLIENT_BOUNDARY_INVALID") from error
        mirror = self.boundaries.find_active_for_external_tenant(
            provider=self.provider_name, external_tenant_id=tenant_id
        )
        if mirror is None or mirror.id != boundary.id or mirror.client_id != client_id:
            raise ConnectorAuthorizationError("M365_TENANT_BOUNDARY_CONFLICT")

        tokens = self.directory.tokens
        if (not isinstance(tokens, GovernedTenantApplicationTokenProvider)
                or tokens.boundaries is not self.boundaries
                or tokens.provider_name != self.provider_name
                or tokens.profile_name != self.profile_name):
            raise ConnectorAuthorizationError("M365_MAILBOX_TOKEN_PROVIDER_MISMATCH")

        self.audit.record("connector.requested", request.context, {"provider": self.provider_name})
        purpose = self.directory.read_mailbox_purpose(
            microsoft_tenant_id=tenant_id, microsoft_object_id=resource_id
        )
        self.audit.record("connector.completed", request.context, {"provider": self.provider_name})
        return ConnectorResult(
            capability=request.context.capability,
            provider=self.provider_name,
            data={"resource_id": resource_id, "user_purpose": purpose},
        )