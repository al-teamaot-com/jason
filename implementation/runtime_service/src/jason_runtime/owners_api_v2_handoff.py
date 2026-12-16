"""Two-party Entra MFA handoff: browser proof to the existing ChatGPT OAuth identity.

The browser completes fresh Entra MFA; a separate Jason MCP bearer must prove
the exact SAME AOT human. No MFA proof, bearer or admin lease enters model
tool arguments/results. This is authentication, not an approval subsystem.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from threading import Lock
import secrets
import time
from typing import Any, Callable, Mapping, Protocol
from uuid import UUID

from .owners_api_v2 import AOT_TENANT


class SignedVerifier(Protocol):
    def verify_signed_claims(self, token: str) -> Mapping[str, Any] | None: ...


class BrowserMfaEvidence(Protocol):
    def consume(self, *, proof: str, tenant_id: str, user_oid: str,
                oauth_client_id: str, now: float) -> bool: ...


@dataclass(frozen=True)
class _Pending:
    marker: str
    expires_at: float


class OwnerV2MfaBrowserHandoff:
    """Short-lived, process-local one-time proof. Restart always fails closed."""

    def __init__(self, *, signed_tokens: SignedVerifier, fresh_mfa: BrowserMfaEvidence,
                 clock: Callable[[], float] = time.time,
                 maximum_age_seconds: int = 180) -> None:
        if (type(maximum_age_seconds) is not int
                or not 30 <= maximum_age_seconds <= 300):
            raise ValueError("OWNER_V2_HANDOFF_TTL_INVALID")
        self._signed_tokens = signed_tokens
        self._fresh_mfa = fresh_mfa
        self._clock = clock
        self._ttl = maximum_age_seconds
        self._pending: dict[tuple[str, str, str], _Pending] = {}
        self._claimed: dict[str, tuple[str, str, str, float]] = {}
        self._lock = Lock()

    @staticmethod
    def _valid_oid(oid: object) -> bool:
        try:
            return (isinstance(oid, str) and str(UUID(oid)) == oid
                    and UUID(oid).int != 0)
        except (ValueError, TypeError, AttributeError):
            return False

    def record_trusted_browser_callback(
        self, *, signed_access_token: str, browser_oauth_client_id: str,
    ) -> Mapping[str, str]:
        """Only the trusted OAuth callback supplies this signed Entra token."""
        try:
            claims = self._signed_tokens.verify_signed_claims(signed_access_token)
        except Exception as exc:
            raise PermissionError("OWNER_V2_BROWSER_IDENTITY_UNAVAILABLE") from exc
        if not isinstance(claims, Mapping):
            raise PermissionError("OWNER_V2_BROWSER_IDENTITY_INVALID")
        tenant, oid = claims.get("tid"), claims.get("oid")
        client = claims.get("azp") or claims.get("appid")
        if (tenant != AOT_TENANT or not self._valid_oid(oid)
                or not isinstance(browser_oauth_client_id, str)
                or client != browser_oauth_client_id
                or "Jason.Read" not in str(claims.get("scp") or "").split()):
            raise PermissionError("OWNER_V2_BROWSER_OAUTH_IDENTITY_DENIED")
        now = self._clock()
        try:
            accepted = self._fresh_mfa.consume(
                proof=signed_access_token, tenant_id=tenant, user_oid=oid,
                oauth_client_id=client, now=now,
            )
        except Exception as exc:
            raise PermissionError("OWNER_V2_BROWSER_MFA_UNAVAILABLE") from exc
        if accepted is not True:
            raise PermissionError("OWNER_V2_BROWSER_MFA_NOT_FRESH")
        key = (tenant, oid, client)
        with self._lock:
            self._pending[key] = _Pending(
                marker=secrets.token_urlsafe(32), expires_at=now + self._ttl,
            )
        return {"status": "identity_verified", "next": "activate_in_chat"}

    def claim_for_authenticated_mcp(
        self, *, tenant_id: str, user_oid: str, oauth_client_id: str,
    ) -> str:
        """Only the server bridge calls this for a separately signed MCP bearer."""
        if (tenant_id != AOT_TENANT or not self._valid_oid(user_oid)
                or not isinstance(oauth_client_id, str) or not oauth_client_id):
            raise PermissionError("OWNER_V2_HANDOFF_IDENTITY_INVALID")
        now = self._clock()
        with self._lock:
            pending = self._pending.pop((tenant_id, user_oid, oauth_client_id), None)
            if pending is None or now >= pending.expires_at:
                raise PermissionError("OWNER_V2_BROWSER_SIGNIN_REQUIRED")
            key = sha256(pending.marker.encode("ascii")).hexdigest()
            self._claimed[key] = (tenant_id, user_oid, oauth_client_id, pending.expires_at)
            return pending.marker

    def consume(self, *, proof: str, tenant_id: str, user_oid: str,
                oauth_client_id: str, now: float) -> bool:
        """Called by the gateway after fresh MCP token and live group checks."""
        if (not isinstance(proof, str) or not proof
                or not isinstance(oauth_client_id, str) or not oauth_client_id):
            return False
        key = sha256(proof.encode("utf-8")).hexdigest()
        with self._lock:
            claimed = self._claimed.pop(key, None)
        if claimed is None:
            return False
        bound_tenant, bound_oid, bound_client, expires = claimed
        return (compare_digest(bound_tenant, tenant_id)
                and compare_digest(bound_oid, user_oid)
                and bound_client == oauth_client_id
                and now < expires)
