"""Owner V2 browser sign-in on existing Jason MCP host using MSAL auth code.

MSAL provides PKCE, state and OIDC nonce verification. Nothing here is mounted
or enabled in production until Root authorizes the independent Owner V2 mode
and Microsoft Entra has an exact registered HTTPS redirect and credential.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
import secrets
import time
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from .owners_api_v2 import AOT_TENANT
from .owners_api_v2_handoff import OwnerV2MfaBrowserHandoff, SignedVerifier


class MsalAuthorizationCodeClient(Protocol):
    def initiate_auth_code_flow(self, scopes: list[str], *,
                                redirect_uri: str, **kwargs) -> Mapping[str, Any]: ...
    def acquire_token_by_auth_code_flow(self, flow: Mapping[str, Any],
                                         auth_response: Mapping[str, Any],
                                         **kwargs) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class _Started:
    flow: Mapping[str, Any]
    expires_at: float


class OwnerV2BrowserOAuth:
    """One-use, HTTPS Entra sign-in handoff; all credentials stay in MSAL."""

    def __init__(
        self, *, client: MsalAuthorizationCodeClient,
        client_id: str, scopes: tuple[str, ...], redirect_uri: str,
        verifier: SignedVerifier, handoff: OwnerV2MfaBrowserHandoff,
        authority_enabled: Callable[[], bool],
        clock: Callable[[], float] = time.time,
        state_ttl_seconds: int = 300,
    ) -> None:
        try:
            if str(UUID(client_id)) != client_id:
                raise ValueError("not canonical")
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("OWNER_V2_BROWSER_CLIENT_ID_INVALID") from exc
        uri = urlsplit(redirect_uri)
        if (uri.scheme != "https" or uri.hostname != "mcp-jason.teamaot.com"
                or uri.path != "/owner-api-v2/callback"
                or uri.port is not None or uri.query or uri.fragment
                or uri.username or uri.password):
            raise ValueError("OWNER_V2_BROWSER_REDIRECT_URI_INVALID")
        if (not scopes or not all(isinstance(x, str) and x for x in scopes)
                or not any(x.endswith("/Jason.Read") for x in scopes)):
            raise ValueError("OWNER_V2_BROWSER_SCOPE_INVALID")
        if (type(state_ttl_seconds) is not int
                or not 60 <= state_ttl_seconds <= 300):
            raise ValueError("OWNER_V2_BROWSER_STATE_TTL_INVALID")
        self._client = client
        self._client_id = client_id
        self._scopes = list(scopes)
        self._redirect = redirect_uri
        self._verifier = verifier
        self._handoff = handoff
        self._authority = authority_enabled
        self._clock = clock
        self._ttl = state_ttl_seconds
        self._flows: dict[str, _Started] = {}
        self._lock = Lock()

    def _require_adopted(self) -> None:
        try:
            enabled = self._authority()
        except Exception as exc:
            raise PermissionError("OWNER_V2_BROWSER_AUTHORITY_UNAVAILABLE") from exc
        if enabled is not True:
            raise PermissionError("OWNER_V2_BROWSER_NOT_ENABLED")

    def start(self) -> tuple[str, str]:
        """Return the Entra redirect and an opaque secure HttpOnly cookie value."""
        self._require_adopted()
        flow = self._client.initiate_auth_code_flow(
            self._scopes, redirect_uri=self._redirect, prompt="login",
        )
        if not isinstance(flow, Mapping):
            raise PermissionError("OWNER_V2_BROWSER_OAUTH_FLOW_INVALID")
        uri = flow.get("auth_uri")
        state = flow.get("state")
        nonce = flow.get("nonce")
        if (not isinstance(uri, str) or not isinstance(state, str)
                or len(state) < 20
                or (nonce is not None
                    and (not isinstance(nonce, str) or len(nonce) < 16))):
            raise PermissionError("OWNER_V2_BROWSER_OAUTH_FLOW_INVALID")
        parts = urlsplit(uri)
        query = parse_qs(parts.query, keep_blank_values=True)
        expected_path = f"/{AOT_TENANT}/oauth2/v2.0/authorize"
        if (parts.scheme != "https" or parts.hostname != "login.microsoftonline.com"
                or parts.path != expected_path
                or parts.port is not None or parts.username or parts.password
                or parts.fragment
                or query.get("state") != [state]
                or query.get("client_id") != [self._client_id]
                or query.get("redirect_uri") != [self._redirect]
                or query.get("prompt") != ["login"]
                or query.get("code_challenge_method") != ["S256"]
                or not query.get("code_challenge")):
            raise PermissionError("OWNER_V2_BROWSER_OAUTH_REDIRECT_INVALID")
        cookie = secrets.token_urlsafe(32)
        key = sha256(cookie.encode("ascii")).hexdigest()
        with self._lock:
            now = self._clock()
            # Browser start is intentionally public before Entra sign-in;
            # bound server memory and remove timed-out flow state.
            for stale, started in tuple(self._flows.items()):
                if now >= started.expires_at:
                    self._flows.pop(stale, None)
            if len(self._flows) >= 100:
                raise PermissionError("OWNER_V2_BROWSER_SIGNIN_CAPACITY")
            self._flows[key] = _Started(
                flow=dict(flow), expires_at=now + self._ttl,
            )
        return uri, cookie

    def complete(self, *, callback: Mapping[str, str],
                 csrf_cookie: str) -> Mapping[str, str]:
        """Called only by existing Starlette OAuth GET callback, never a tool."""
        self._require_adopted()
        if (not isinstance(callback, Mapping)
                or not isinstance(csrf_cookie, str) or not csrf_cookie
                or len(csrf_cookie) > 150):
            raise PermissionError("OWNER_V2_BROWSER_CSRF_INVALID")
        key = sha256(csrf_cookie.encode("utf-8")).hexdigest()
        with self._lock:
            started = self._flows.pop(key, None)
        if (started is None or self._clock() >= started.expires_at
                or callback.get("state") != started.flow.get("state")
                or not isinstance(callback.get("code"), str)
                or not callback.get("code") or callback.get("error")):
            raise PermissionError("OWNER_V2_BROWSER_STATE_OR_CODE_INVALID")
        try:
            tokens = self._client.acquire_token_by_auth_code_flow(
                started.flow, dict(callback), scopes=self._scopes,
            )
        except Exception as exc:
            raise PermissionError("OWNER_V2_BROWSER_TOKEN_EXCHANGE_FAILED") from exc
        if not isinstance(tokens, Mapping):
            raise PermissionError("OWNER_V2_BROWSER_TOKEN_RESULT_INVALID")
        access_token = tokens.get("access_token")
        id_claims = tokens.get("id_token_claims")
        if not isinstance(access_token, str) or not isinstance(id_claims, Mapping):
            raise PermissionError("OWNER_V2_BROWSER_SIGNED_TOKEN_MISSING")
        try:
            access_claims = self._verifier.verify_signed_claims(access_token)
        except Exception as exc:
            raise PermissionError("OWNER_V2_BROWSER_SIGNED_TOKEN_UNAVAILABLE") from exc
        if (not isinstance(access_claims, Mapping)
                or id_claims.get("tid") != access_claims.get("tid")
                or id_claims.get("oid") != access_claims.get("oid")
                # MSAL handles the OAuth nonce internally even if the flow
                # dictionary does not expose that reserved implementation field.
                or (started.flow.get("nonce") is not None
                    and id_claims.get("nonce") != started.flow["nonce"])):
            raise PermissionError("OWNER_V2_BROWSER_OIDC_BINDING_INVALID")
        # MSAL verified code/PKCE/state/nonce; the existing Entra JWKS
        # verifier independently verified the resource access token.
        return self._handoff.record_trusted_browser_callback(
            signed_access_token=access_token,
            browser_oauth_client_id=self._client_id,
        )
