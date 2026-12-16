"""Interactive OIDC step-up bound to an existing signed MCP session.

No access token, code redemption, app credential, or Graph write. An ID token
is proof for this one browser challenge only. It cannot authorize an API call.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import secrets
from threading import Lock
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

from .owners_api_v2 import AOT_TENANT, _Subject
from .owners_api_v2_step_up import FreshEntraMfaStepUp

ORIGIN = "https://mcp-jason.teamaot.com"
CALLBACK = ORIGIN + "/owner-api-v2/callback"


@dataclass(frozen=True)
class _Challenge:
    subject: _Subject
    expires: float
    state: str = ""
    nonce: str = ""


class OwnerV2BrowserOAuth:
    """Keep only bounded, short-lived, single-use state in this MCP process."""

    def __init__(self, *, client_id: str, mfa_context: str,
                 verify_id_token: Callable[[str], Mapping[str, Any] | None],
                 authority_enabled: Callable[[], bool], events,
                 clock: Callable[[], float] = time.time):
        self._client = client_id
        self._context = mfa_context
        self._verify = verify_id_token
        self._authority = authority_enabled
        self._mfa = FreshEntraMfaStepUp(mfa_context=mfa_context, spent_proofs=events)
        self._clock = clock
        self._lock = Lock()
        self._links: dict[str, _Challenge] = {}
        self._flows: dict[str, _Challenge] = {}
        self._verifying: dict[str, _Challenge] = {}
        self._pending: dict[_Subject, _Challenge] = {}
        self._claimed: dict[str, _Challenge] = {}

    def _require_authority(self):
        if self._authority() is not True:
            raise PermissionError("OWNER_V2_SIGNIN_DISABLED")

    def offer(self, subject: _Subject) -> str:
        self._require_authority()
        if subject.tenant != AOT_TENANT or subject.client != self._client:
            raise PermissionError("OWNER_V2_CLIENT_DENIED")
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            for entries in (self._links, self._flows, self._verifying, self._pending, self._claimed):
                for key, item in tuple(entries.items()):
                    if now >= item.expires:
                        del entries[key]
            if sum(map(len, (self._links, self._flows, self._verifying, self._pending, self._claimed))) >= 100:
                raise PermissionError("OWNER_V2_SIGNIN_CAPACITY")
            self._links[ticket] = _Challenge(subject, now + 300)
        return ORIGIN + "/owner-api-v2/start?ticket=" + ticket

    def start(self, ticket: str) -> tuple[str, str]:
        self._require_authority()
        cookie, state, nonce = (secrets.token_urlsafe(32) for _ in range(3))
        with self._lock:
            link = self._links.pop(ticket, None)
            if not link or self._clock() >= link.expires:
                raise PermissionError("OWNER_V2_LINK_INVALID")
            self._flows[cookie] = _Challenge(link.subject, link.expires, state, nonce)
        claims = {"id_token": {
            "acrs": {"essential": True, "value": self._context},
            "auth_time": {"essential": True}, "amr": {"essential": True},
            "sid": {"essential": True},
        }}
        query = urlencode({
            "client_id": self._client, "response_type": "id_token",
            "response_mode": "form_post", "scope": "openid profile",
            "redirect_uri": CALLBACK, "state": state, "nonce": nonce,
            "max_age": "300", "claims": json.dumps(claims),
        })
        return f"https://login.microsoftonline.com/{AOT_TENANT}/oauth2/v2.0/authorize?{query}", cookie

    def complete(self, *, callback: Mapping[str, str], csrf_cookie: str) -> Mapping[str, str]:
        self._require_authority()
        with self._lock:
            flow = self._flows.pop(csrf_cookie, None)
            if flow:
                self._verifying[csrf_cookie] = flow
        token = callback.get("id_token")
        if (not flow or self._clock() >= flow.expires
                or callback.get("state") != flow.state
                or set(callback) - {"state", "id_token", "session_state"}
                or not isinstance(token, str) or not 0 < len(token) <= 16384):
            raise PermissionError("OWNER_V2_CHALLENGE_INVALID")
        claims = self._verify(token)
        subject = flow.subject
        now = self._clock()
        if (not isinstance(claims, Mapping) or claims.get("nonce") != flow.nonce
                or claims.get("sid") != subject.session
                or not isinstance(claims.get("sub"), str) or not claims["sub"]
                or "scp" in claims or claims.get("ver") != "2.0"
                or type(claims.get("nbf")) is not int or claims["nbf"] > now
                or now >= flow.expires):
            raise PermissionError("OWNER_V2_BROWSER_IDENTITY_INVALID")
        deadline = self._mfa.consume_verified(
            claims=claims, tenant_id=subject.tenant, user_oid=subject.oid,
            oauth_client_id=subject.client, now=now,
        )
        if not deadline:
            raise PermissionError("OWNER_V2_FRESH_MFA_REQUIRED")
        self._require_authority()
        with self._lock:
            if self._verifying.pop(csrf_cookie, None) is not flow:
                raise PermissionError("OWNER_V2_VERIFICATION_CANCELLED")
            self._pending[subject] = _Challenge(subject, min(deadline, now + 180))
        return {"status": "identity_verified", "next": "activate_in_chat"}

    def cancel(self, subject: _Subject) -> None:
        """A manual exit also invalidates outstanding sign-in links and proofs."""
        with self._lock:
            for entries in (self._links, self._flows, self._verifying, self._pending, self._claimed):
                for key, item in tuple(entries.items()):
                    if item.subject == subject:
                        del entries[key]

    def claim_for_authenticated_mcp(self, subject: _Subject) -> str:
        self._require_authority()
        with self._lock:
            pending = self._pending.pop(subject, None)
            if not pending or self._clock() >= pending.expires:
                raise PermissionError("OWNER_V2_BROWSER_SIGNIN_REQUIRED")
            marker = secrets.token_urlsafe(32)
            self._claimed[marker] = pending
            return marker

    def consume(self, *, proof: str, tenant_id: str, user_oid: str,
                oauth_client_id: str, now: float) -> bool:
        with self._lock:
            held = self._claimed.pop(proof, None)
        return (held is not None and now < held.expires
                and held.subject.tenant == tenant_id and held.subject.oid == user_oid
                and held.subject.client == oauth_client_id)
