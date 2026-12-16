"""Re-use the existing signed Entra token verifier for fresh MFA step-up.

This consumes an Entra JWT ONLY from a trusted interactive callback, not a
model-facing tool or arbitrary chat input. It requires fresh signed auth_time
and amr=mfa; if Entra does not issue these claims, activation fails closed
until the supported identity-provider proof is verified (no weak fallback).
Replay markers use the existing append-only event-store unique event IDs.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping
from uuid import UUID, uuid5, NAMESPACE_OID

from orchestrator.event_store import OrchestrationEvent, OrchestrationEventStore


class FreshEntraMfaStepUp:
    """Proof of recent Entra MFA; not a new authorization/approval engine."""

    def __init__(self, *, mfa_context: str,
                 spent_proofs: OrchestrationEventStore,
                 maximum_age_seconds: int = 300) -> None:
        if (type(maximum_age_seconds) is not int
                or not 30 <= maximum_age_seconds <= 300):
            raise ValueError("OWNER_V2_MFA_MAX_AGE_INVALID")
        self._context = mfa_context
        self._spent_proofs = spent_proofs
        self._maximum_age = maximum_age_seconds

    def consume_verified(self, *, claims: Mapping[str, Any], tenant_id: str,
                         user_oid: str, oauth_client_id: str, now: float) -> float:
        """Internal only. Return the exclusive deadline for claiming this event."""
        amr = claims.get("amr")
        contexts = claims.get("acrs")
        auth_time = claims.get("auth_time")
        issued_at = claims.get("iat")
        expires = claims.get("exp")
        client = claims.get("aud")
        if (claims.get("tid") != tenant_id
                or claims.get("oid") != user_oid
                or not isinstance(oauth_client_id, str)
                or not oauth_client_id or client != oauth_client_id
                or claims.get("azp", client) != client
                or not isinstance(contexts, list) or self._context not in contexts
                or not isinstance(amr, (list, tuple)) or "mfa" not in amr
                or type(auth_time) is not int
                or type(issued_at) is not int or type(expires) is not int
                or auth_time > now or auth_time <= now - self._maximum_age
                or issued_at < auth_time or issued_at > now
                or expires <= now):
            return 0
        try:
            if str(UUID(user_oid)) != user_oid or UUID(user_oid).int == 0:
                return 0
        except (ValueError, TypeError, AttributeError):
            return 0
        # Reissuing a JWT for the same authentication must not reset the lease.
        digest = sha256(f"{tenant_id}:{user_oid}:{client}:{auth_time}".encode()).hexdigest()
        consumed_id = str(uuid5(NAMESPACE_OID, "owner-v2-mfa:" + digest))
        event = OrchestrationEvent(
            event_id=consumed_id,
            event_type="owner_v2.mfa.proof_consumed",
            execution_id="owners-api-v2:mfa:" + digest[:24],
            correlation_id=digest[:24],
            organization_id="aot",
            principal_id="person-entra-" + UUID(user_oid).hex,
            capability_name="owners-api-v2",
            stage="authentication",
            payload={
                "proof_sha256": digest,
                "authenticated_at": auth_time,
                "oauth_client": client,
                "method": "entra_signed_recent_mfa",
            },
        )
        # If audit/replay storage is unavailable, caller must fail closed.
        try:
            self._spent_proofs.append_event(event)
        except ValueError as exc:
            # Existing event ID is the expected one-time consumption denial.
            if self._spent_proofs.get(consumed_id) is not None:
                return 0
            raise PermissionError("OWNER_V2_MFA_STORE_UNAVAILABLE") from exc
        except Exception as exc:
            raise PermissionError("OWNER_V2_MFA_STORE_UNAVAILABLE") from exc
        return min(expires, auth_time + self._maximum_age)
