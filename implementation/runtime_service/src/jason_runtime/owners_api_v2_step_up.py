"""Consume a signed Entra response once, using the existing event journal.

Entra decides how to authenticate. Freshness applies to the nonce-bound
response to an explicit Owner action, independently of the age of their SSO.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping
from uuid import UUID, uuid5, NAMESPACE_OID

from orchestrator.event_store import OrchestrationEvent, OrchestrationEventStore


class EntraSessionConfirmation:
    """Record a one-use browser confirmation for this existing session."""

    def __init__(self, *, spent_proofs: OrchestrationEventStore,
                 maximum_age_seconds: int = 300) -> None:
        if (type(maximum_age_seconds) is not int
                or not 30 <= maximum_age_seconds <= 300):
            raise ValueError("OWNER_V2_CONFIRMATION_MAX_AGE_INVALID")
        self._spent_proofs = spent_proofs
        self._maximum_age = maximum_age_seconds

    def consume_verified(self, *, claims: Mapping[str, Any], tenant_id: str,
                         user_oid: str, oauth_client_id: str, now: float) -> float:
        """Internal only. Return the exclusive deadline for claiming this event."""
        nonce = claims.get("nonce")
        issued_at = claims.get("iat")
        expires = claims.get("exp")
        client = claims.get("aud")
        if (claims.get("tid") != tenant_id
                or claims.get("oid") != user_oid
                or not isinstance(oauth_client_id, str)
                or not oauth_client_id or client != oauth_client_id
                or claims.get("azp", client) != client
                or not isinstance(nonce, str) or not 32 <= len(nonce) <= 128
                or type(issued_at) is not int or type(expires) is not int
                or not now - self._maximum_age < issued_at <= now
                or expires <= now):
            return 0
        try:
            if str(UUID(user_oid)) != user_oid or UUID(user_oid).int == 0:
                return 0
        except (ValueError, TypeError, AttributeError):
            return 0
        # Deduplicate the verified browser challenge, even across token reissuance.
        digest = sha256(f"{tenant_id}:{user_oid}:{client}:{nonce}".encode()).hexdigest()
        consumed_id = str(uuid5(NAMESPACE_OID, "owner-v2-confirmation:" + digest))
        event = OrchestrationEvent(
            event_id=consumed_id,
            event_type="owner_v2.confirmation.proof_consumed",
            execution_id="owners-api-v2:confirmation:" + digest[:24],
            correlation_id=digest[:24],
            organization_id="aot",
            principal_id="person-entra-" + UUID(user_oid).hex,
            capability_name="owners-api-v2",
            stage="authentication",
            payload={
                "proof_sha256": digest,
                "issued_at": issued_at,
                "oauth_client": client,
                "method": "entra_session_confirmation",
            },
        )
        # If audit/replay storage is unavailable, caller must fail closed.
        try:
            self._spent_proofs.append_event(event)
        except ValueError as exc:
            # Existing event ID is the expected one-time consumption denial.
            if self._spent_proofs.get(consumed_id) is not None:
                return 0
            raise PermissionError("OWNER_V2_CONFIRMATION_STORE_UNAVAILABLE") from exc
        except Exception as exc:
            raise PermissionError("OWNER_V2_CONFIRMATION_STORE_UNAVAILABLE") from exc
        return min(expires, issued_at + self._maximum_age)
