"""Re-use the existing signed Entra token verifier for fresh MFA step-up.

This consumes an Entra JWT ONLY from a trusted interactive callback, not a
model-facing tool or arbitrary chat input. It requires fresh signed auth_time
and amr=mfa; if Entra does not issue these claims, activation fails closed
until the supported identity-provider proof is verified (no weak fallback).
Replay markers use the existing append-only event-store unique event IDs.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping, Protocol
from uuid import UUID, uuid5, NAMESPACE_OID

from orchestrator.event_store import OrchestrationEvent, OrchestrationEventStore


class SignedEntraClaimsVerifier(Protocol):
    def verify_signed_claims(self, token: str) -> Mapping[str, Any] | None: ...


class FreshEntraMfaStepUp:
    """Proof of recent Entra MFA; not a new authorization/approval engine."""

    def __init__(self, *, signed_tokens: SignedEntraClaimsVerifier,
                 spent_proofs: OrchestrationEventStore,
                 maximum_age_seconds: int = 300) -> None:
        if (type(maximum_age_seconds) is not int
                or not 30 <= maximum_age_seconds <= 300):
            raise ValueError("OWNER_V2_MFA_MAX_AGE_INVALID")
        self._signed_tokens = signed_tokens
        self._spent_proofs = spent_proofs
        self._maximum_age = maximum_age_seconds

    def consume(self, *, proof: str, tenant_id: str, user_oid: str,
                oauth_client_id: str, now: float) -> bool:
        if not isinstance(proof, str) or not proof or len(proof) > 16384:
            return False
        try:
            claims = self._signed_tokens.verify_signed_claims(proof)
        except Exception:
            return False
        if not isinstance(claims, Mapping):
            return False
        amr = claims.get("amr")
        auth_time = claims.get("auth_time")
        issued_at = claims.get("iat")
        expires = claims.get("exp")
        client = claims.get("azp") or claims.get("appid")
        if (claims.get("tid") != tenant_id
                or claims.get("oid") != user_oid
                or not isinstance(oauth_client_id, str)
                or not oauth_client_id or client != oauth_client_id
                or not isinstance(amr, (list, tuple)) or "mfa" not in amr
                or type(auth_time) is not int
                or type(issued_at) is not int or type(expires) is not int
                or auth_time > now + 30 or auth_time < now - self._maximum_age
                or issued_at < auth_time or issued_at > now + 30
                or expires <= now):
            return False
        try:
            if str(UUID(user_oid)) != user_oid or UUID(user_oid).int == 0:
                return False
        except (ValueError, TypeError, AttributeError):
            return False
        # A fixed deterministic event ID uses SHA-256 of the token, not the
        # token or its jti. SQLite's existing UNIQUE(event_id) blocks replay
        # even when the serving process restarts.
        digest = sha256(proof.encode("utf-8")).hexdigest()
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
                return False
            raise PermissionError("OWNER_V2_MFA_STORE_UNAVAILABLE") from exc
        except Exception as exc:
            raise PermissionError("OWNER_V2_MFA_STORE_UNAVAILABLE") from exc
        return True
