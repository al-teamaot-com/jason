"""Owners API V2 events in Jason's existing append-only durable journal format.

This is a storage adapter, not a Jason policy, approval or capability dependency.
Production composition must select independently authorized storage and confirm
its retention/tamper-evidence controls before any elevated activation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping
from uuid import UUID, uuid4

from orchestrator.event_store import OrchestrationEvent, OrchestrationEventStore


_AUDIT_KEYS = frozenset({
    "tenant_id", "user_oid", "oauth_client", "expires_at", "provider",
    "operation_id", "error_type", "request_id",
})


@dataclass(frozen=True, slots=True)
class OwnerV2DurableAudit:
    """Append only sanitized Owner V2 metadata; never persist credentials/results."""

    events: OrchestrationEventStore

    def record(self, event_type: str, details: Mapping[str, Any]) -> None:
        if (not isinstance(event_type, str)
                or not event_type.startswith("owner_v2.")
                or not isinstance(details, Mapping)
                or set(details) - _AUDIT_KEYS):
            raise ValueError("OWNER_V2_AUDIT_EVENT_INVALID")
        user = details.get("user_oid")
        if not isinstance(user, str) or not user:
            raise ValueError("OWNER_V2_AUDIT_SUBJECT_REQUIRED")
        try:
            if str(UUID(user)) != user or not UUID(user).int:
                raise ValueError("noncanonical")
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("OWNER_V2_AUDIT_SUBJECT_INVALID") from exc
        if details.get("tenant_id", "f7054323-d52b-4863-8c2f-1898f0b6077c") != (
            "f7054323-d52b-4863-8c2f-1898f0b6077c"
        ):
            raise ValueError("OWNER_V2_AUDIT_TENANT_INVALID")
        for key in ("operation_id", "provider", "oauth_client", "error_type"):
            if key in details and (
                not isinstance(details[key], str)
                or len(details[key]) > 200
                or not details[key].isprintable()
            ):
                raise ValueError("OWNER_V2_AUDIT_FIELD_INVALID")
        for key in ("request_id",):
            if key in details and (
                not isinstance(details[key], str)
                or not details[key]
                or len(details[key]) > 128
                or not details[key].isascii()
            ):
                raise ValueError("OWNER_V2_AUDIT_CORRELATION_INVALID")
        if "expires_at" in details and type(details["expires_at"]) not in (int, float):
            raise ValueError("OWNER_V2_AUDIT_TIME_INVALID")
        request_id = details.get("request_id") or str(uuid4())
        self.events.append_event(OrchestrationEvent(
            event_type=event_type,
            execution_id="owners-api-v2:" + request_id,
            correlation_id=request_id,
            organization_id="aot",
            principal_id="person-entra-" + UUID(user).hex,
            # This is event indexing metadata, not a registered Jason capability.
            capability_name="owners-api-v2",
            stage="audit",
            payload={
                "authority": "independent_owner_v2",
                **{key: value for key, value in details.items()
                   if key in _AUDIT_KEYS},
            },
        ))
