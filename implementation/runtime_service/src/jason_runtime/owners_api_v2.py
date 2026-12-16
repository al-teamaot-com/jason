"""Owners API V2: independent Admin Mode gateway (source-only).

The authority predicate MUST be wired to independently adopted
policy/release evidence; it defaults to disabled and cannot be set from a request.
Entra claims and activation challenges are verified by trusted injected services.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import secrets
import time
from typing import Any, Callable, Mapping, Protocol
from uuid import UUID, uuid4

AOT_TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
AOT_OWNERS_GROUP = "214d9ad6-848c-46e4-8e9e-4e2e0a625f02"
AOT_OWNERS_NAME = "AOT_Jason_Owners"
DEFAULT_DURATION_SECONDS = 3600


class SignedClaimsVerifier(Protocol):
    """Reuse the existing Entra JWKS verifier with fixed issuer and audience."""

    def verify_signed_claims(self, bearer_token: str) -> Mapping[str, Any] | None: ...


class InteractiveActivationVerifier(Protocol):
    """Consume a server-verified, Entra-backed one-time activation challenge."""

    def consume(self, *, proof: str, tenant_id: str, user_oid: str,
                oauth_client_id: str, now: float) -> bool: ...


class OwnerDirectoryReader(Protocol):
    def read_group(self, *, tenant_id: str, group_id: str) -> Mapping[str, Any]: ...
    def read_user(self, *, tenant_id: str, user_id: str) -> Mapping[str, Any]: ...
    def is_member(self, *, tenant_id: str, group_id: str, user_id: str) -> bool: ...


class OwnerV2Provider(Protocol):
    def discover(self, *, user_oid: str) -> Any: ...
    def execute(self, *, user_oid: str, operation_id: str,
                arguments: Mapping[str, Any]) -> Any: ...


class OwnerV2Audit(Protocol):
    def record(self, event_type: str, details: Mapping[str, Any]) -> None: ...


@dataclass(frozen=True, slots=True)
class _Subject:
    tenant: str
    oid: str
    client: str
    session: str


@dataclass(frozen=True, slots=True)
class _Lease:
    subject: _Subject
    expires_at: float


class OwnerAdminModeGateway:
    """Short-lived Owner-only API boundary, separate from Jason governance.

    A trusted Entra verifier and confirmation service are necessary dependencies.
    No Owner sessions survive a process restart. A future trusted web/MCP
    boundary must keep opaque lease secrets out of model-visible tool results,
    e.g. in a protected HttpOnly session cookie.
    """

    def __init__(
        self, *, signed_tokens: SignedClaimsVerifier,
        step_up: InteractiveActivationVerifier,
        directory: OwnerDirectoryReader, providers: Mapping[str, OwnerV2Provider],
        audit: OwnerV2Audit,
        authority_enabled: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.time,
        duration_seconds: int = DEFAULT_DURATION_SECONDS,
        required_scope: str = "Jason.Read",
    ) -> None:
        if (type(duration_seconds) is not int or duration_seconds <= 0
                or duration_seconds > DEFAULT_DURATION_SECONDS):
            raise ValueError("OWNER_V2_DURATION_INVALID")
        if not required_scope or not isinstance(required_scope, str):
            raise ValueError("OWNER_V2_SCOPE_INVALID")
        self._signed_tokens = signed_tokens
        self._step_up = step_up
        self._directory = directory
        self._providers = dict(providers)
        self._audit = audit
        self._authority_enabled = authority_enabled or (lambda: False)
        self._clock = clock
        self._duration = duration_seconds
        self._scope = required_scope
        self._leases: dict[str, _Lease] = {}

    def _require_authority(self) -> None:
        try:
            enabled = self._authority_enabled()
        except Exception as exc:
            self._leases.clear()
            raise PermissionError("OWNER_V2_AUTHORITY_UNAVAILABLE") from exc
        if enabled is not True:
            self._leases.clear()
            raise PermissionError("OWNER_V2_AUTHORITY_NOT_ADOPTED")

    def _subject(self, bearer_token: str) -> _Subject:
        if not isinstance(bearer_token, str) or not bearer_token:
            raise PermissionError("OWNER_V2_SIGNED_IDENTITY_REQUIRED")
        try:
            claims = self._signed_tokens.verify_signed_claims(bearer_token)
        except Exception as exc:
            raise PermissionError("OWNER_V2_SIGNED_IDENTITY_UNAVAILABLE") from exc
        if not isinstance(claims, Mapping):
            raise PermissionError("OWNER_V2_SIGNED_IDENTITY_INVALID")
        tenant, oid = claims.get("tid"), claims.get("oid")
        client = claims.get("azp") or claims.get("appid")
        scopes = claims.get("scp")
        if (tenant != AOT_TENANT or not isinstance(oid, str)
                or not isinstance(client, str) or not client
                or not isinstance(scopes, str)
                or self._scope not in scopes.split()):
            raise PermissionError("OWNER_V2_SIGNED_IDENTITY_UNAUTHORIZED")
        try:
            if str(UUID(oid)) != oid or UUID(oid).int == 0:
                raise ValueError("noncanonical")
        except (ValueError, TypeError, AttributeError) as exc:
            raise PermissionError("OWNER_V2_SIGNED_IDENTITY_UNAUTHORIZED") from exc
        # Only a signed session identifier may survive a token refresh.
        sid = claims.get("sid")
        if (not isinstance(sid, str) or not sid.strip() or len(sid) > 256
                or type(claims.get("exp")) is not int or claims["exp"] <= self._clock()):
            raise PermissionError("OWNER_V2_SIGNED_SESSION_REQUIRED")
        return _Subject(tenant=tenant, oid=oid, client=client, session=sid)

    def _require_current_membership(self, subject: _Subject) -> None:
        try:
            group = self._directory.read_group(
                tenant_id=AOT_TENANT, group_id=AOT_OWNERS_GROUP)
            user = self._directory.read_user(
                tenant_id=AOT_TENANT, user_id=subject.oid)
            member = self._directory.is_member(
                tenant_id=AOT_TENANT, group_id=AOT_OWNERS_GROUP,
                user_id=subject.oid)
        except Exception as exc:
            raise PermissionError("OWNER_V2_MEMBERSHIP_UNAVAILABLE") from exc
        if (not isinstance(group, Mapping)
                or group.get("id") != AOT_OWNERS_GROUP
                or group.get("displayName") != AOT_OWNERS_NAME
                or group.get("securityEnabled") is not True
                or group.get("mailEnabled") is not False
                or group.get("isAssignableToRole") is not False
                or group.get("onPremisesSyncEnabled") is True
                or group.get("groupTypes") != []
                or not isinstance(user, Mapping)
                or user.get("id") != subject.oid
                or user.get("accountEnabled") is not True
                or member is not True):
            raise PermissionError("OWNER_V2_OWNER_GROUP_DENIED")

    def activate(self, *, bearer_token: str, activation_proof: str) -> str:
        """Issue an opaque lease only after an independently verified step-up.

        The activation_proof is consumed by a trusted interactive Entra service,
        never evaluated as a literal chat passphrase or self-issued access code.
        """
        self._require_authority()
        subject = self._subject(bearer_token)
        self._require_current_membership(subject)
        if not isinstance(activation_proof, str) or not activation_proof:
            raise PermissionError("OWNER_V2_INTERACTIVE_PROOF_REQUIRED")
        now = self._clock()
        try:
            proof_ok = self._step_up.consume(
                proof=activation_proof, tenant_id=subject.tenant,
                user_oid=subject.oid, oauth_client_id=subject.client, now=now)
        except Exception as exc:
            raise PermissionError("OWNER_V2_INTERACTIVE_PROOF_UNAVAILABLE") from exc
        if proof_ok is not True:
            raise PermissionError("OWNER_V2_INTERACTIVE_PROOF_DENIED")
        # One-time proof validation can cross a membership change; recheck
        # current group/authority before a lease can be issued.
        self._require_authority()
        self._require_current_membership(subject)
        token = secrets.token_urlsafe(32)
        digest = sha256(token.encode("ascii")).hexdigest()
        self._audit.record("owner_v2.session.activated", {
            "request_id": uuid4().hex,
            "tenant_id": subject.tenant, "user_oid": subject.oid,
            "oauth_client": subject.client, "expires_at": now + self._duration})
        self._leases[digest] = _Lease(
            subject=subject, expires_at=now + self._duration)
        return token

    def _current(self, *, bearer_token: str, lease_secret: str) -> _Subject:
        self._require_authority()
        subject = self._subject(bearer_token)
        if not isinstance(lease_secret, str) or not lease_secret:
            raise PermissionError("OWNER_V2_SESSION_REQUIRED")
        digest = sha256(lease_secret.encode("utf-8")).hexdigest()
        lease = self._leases.get(digest)
        if lease is None:
            raise PermissionError("OWNER_V2_SESSION_NOT_ACTIVE")
        if self._clock() >= lease.expires_at:
            self._leases.pop(digest, None)
            raise PermissionError("OWNER_V2_SESSION_EXPIRED")
        if lease.subject != subject:
            raise PermissionError("OWNER_V2_SESSION_IDENTITY_MISMATCH")
        try:
            self._require_current_membership(subject)
        except PermissionError:
            # A revoked/disabled member (or unavailable membership proof) must
            # reactivate interactively; restoring Graph cannot revive a lease.
            self._leases.pop(digest, None)
            raise
        return subject

    def deactivate(self, *, bearer_token: str, lease_secret: str) -> None:
        """Allow valid signed session holder to end a session even after group removal."""
        subject = self._subject(bearer_token)
        digest = sha256(lease_secret.encode("utf-8")).hexdigest()
        lease = self._leases.get(digest)
        if lease is not None and lease.subject == subject:
            # Revocation must take effect even if external audit is unavailable.
            self._leases.pop(digest, None)
            self._audit.record("owner_v2.session.deactivated", {
                "request_id": uuid4().hex,
                "tenant_id": subject.tenant, "user_oid": subject.oid})

    def _provider(self, name: str) -> OwnerV2Provider:
        # This is the list of configured provider integrations, NOT an
        # operation/endpoint allowlist. Providers are never user-supplied URLs.
        provider = self._providers.get(name)
        if provider is None:
            raise PermissionError("OWNER_V2_PROVIDER_NOT_CONFIGURED")
        return provider

    def discover(self, *, bearer_token: str, lease_secret: str,
                 provider_name: str) -> Any:
        subject = self._current(bearer_token=bearer_token, lease_secret=lease_secret)
        provider = self._provider(provider_name)
        request_id = uuid4().hex
        self._audit.record("owner_v2.discovery.requested", {
            "provider": provider_name, "user_oid": subject.oid,
            "tenant_id": subject.tenant, "request_id": request_id})
        result = provider.discover(user_oid=subject.oid)
        self._audit.record("owner_v2.discovery.completed", {
            "provider": provider_name, "user_oid": subject.oid,
            "tenant_id": subject.tenant, "request_id": request_id})
        return result

    def execute(self, *, bearer_token: str, lease_secret: str,
                provider_name: str, operation_id: str,
                arguments: Mapping[str, Any]) -> Any:
        subject = self._current(bearer_token=bearer_token, lease_secret=lease_secret)
        provider = self._provider(provider_name)
        if not isinstance(operation_id, str) or not operation_id:
            raise ValueError("OWNER_V2_OPERATION_REQUIRED")
        if not isinstance(arguments, Mapping):
            raise ValueError("OWNER_V2_ARGUMENTS_INVALID")
        # Audit must be recorded *before* any provider mutation. No raw
        # credentials, bearer, session, proof, headers or request payload.
        request_id = uuid4().hex
        self._audit.record("owner_v2.operation.requested", {
            "provider": provider_name, "operation_id": operation_id,
            "user_oid": subject.oid, "tenant_id": subject.tenant,
            "request_id": request_id})
        try:
            result = provider.execute(
                user_oid=subject.oid, operation_id=operation_id,
                arguments=dict(arguments))
        except Exception as exc:
            self._audit.record("owner_v2.operation.failed", {
                "provider": provider_name, "operation_id": operation_id,
                "user_oid": subject.oid, "error_type": type(exc).__name__,
                "tenant_id": subject.tenant, "request_id": request_id})
            raise
        self._audit.record("owner_v2.operation.response_received", {
            # Provider acknowledgement is not independently verified readback.
            "provider": provider_name, "operation_id": operation_id,
            "user_oid": subject.oid, "tenant_id": subject.tenant,
            "request_id": request_id})
        return result
