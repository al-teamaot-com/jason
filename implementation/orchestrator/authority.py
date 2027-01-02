from __future__ import annotations

from dataclasses import dataclass

from kernel.identity_authority import (
    ContextValidationRequest,
    ExecutionContextValidator,
    PermissionMode,
)

from .contracts import OrchestrationRequest


@dataclass(frozen=True, slots=True)
class JKD001OrchestrationContextEnforcer:
    validator: ExecutionContextValidator

    def validate(self, request: OrchestrationRequest) -> str | None:
        if request.authority_context_id is None:
            return "AUTHORITY_CONTEXT_REQUIRED"
        try:
            mode = PermissionMode(request.permission_mode)
        except ValueError:
            return "AUTHORITY_CONTEXT_MODE_INVALID"
        result = self.validator.validate(
            ContextValidationRequest(
                context_id=request.authority_context_id,
                correlation_id=request.correlation_id,
                principal_id=request.principal_id,
                organization_id=request.organization_id,
                client_id=request.client_id,
                capability=request.capability_name,
                requested_mode=mode,
            )
        )
        return None if result.valid else result.reason_code


@dataclass(frozen=True, slots=True)
class JKD001MailboxPurposeEntitlement:
    """Apply the existing execution-context validator to the exact client read."""
    validator: ExecutionContextValidator

    def require_entitled(self, *, context, client_id: str) -> None:
        from connectors.core.contracts import ConnectorAuthorizationError

        if (not context.authority_context_id or context.client_id != client_id
                or context.requester_kind != "human" or context.mode != "observe"
                or context.capability != "microsoft_graph.mailbox.purpose.get"):
            raise ConnectorAuthorizationError("M365_MAILBOX_PURPOSE_AUTHORITY_DENIED")
        result = self.validator.validate(ContextValidationRequest(
            context_id=context.authority_context_id, correlation_id=context.correlation_id,
            principal_id=context.principal_id, organization_id=context.organization_id,
            client_id=client_id, capability="identity.mailbox.purpose.read",
            requested_mode=PermissionMode.OBSERVE,
        ))
        if not result.valid:
            raise ConnectorAuthorizationError("M365_MAILBOX_PURPOSE_AUTHORITY_DENIED")