"""Server-side bridge for Jason MCP to a separately activated Owner V2 session.

Inert until registered by a later exact authorized release. An independent,
trusted browser/OAuth callback must invoke activate() after verified MFA. Do
NOT expose that callback, the MFA proof or lease secret as a model-facing tool.
Subsequent MCP tools use the existing signed Entra bearer; no opaque Admin Mode
lease ever appears in chat/tool input/output.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Mapping

from .owners_api_v2 import OwnerAdminModeGateway, _Subject


@dataclass
class OwnerV2SessionBridge:
    """Keep the Admin Mode lease on the server, bound to exact Entra identity."""

    gateway: OwnerAdminModeGateway
    _sessions: dict[_Subject, str] = field(default_factory=dict, init=False, repr=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def activate_from_trusted_interactive_callback(
        self, *, bearer_token: str, activation_proof: str,
    ) -> Mapping[str, Any]:
        """Never register this method as a chat/model-facing MCP tool."""
        # The Gateway verifies the token independently, step-up, membership
        # and Root-backed authorization. This method cannot enable authority.
        subject = self.gateway._subject(bearer_token)
        with self._lock:
            previous = self._sessions.pop(subject, None)
            if previous is not None:
                # Revoke the old session before trying to issue a new lease.
                # A failed new step-up must not leave hidden elevated access.
                self.gateway.deactivate(
                    bearer_token=bearer_token, lease_secret=previous,
                )
            lease = self.gateway.activate(
                bearer_token=bearer_token, activation_proof=activation_proof,
            )
            self._sessions[subject] = lease
        return {
            "adminMode": "active",
            "expiresInSeconds": self.gateway._duration,
        }

    def activate_after_browser_signin(
        self, *, bearer_token: str, handoff,
    ) -> Mapping[str, Any]:
        """Model-facing API takes NO MFA proof or lease from user input.

        The browser proof is stored only inside the server and can be claimed
        once for the same freshly signed Entra human from the MCP request.
        """
        subject = self.gateway._subject(bearer_token)
        proof = handoff.claim_for_authenticated_mcp(
            tenant_id=subject.tenant, user_oid=subject.oid,
            oauth_client_id=subject.client,
        )
        return self.activate_from_trusted_interactive_callback(
            bearer_token=bearer_token, activation_proof=proof,
        )

    def _session(self, *, bearer_token: str) -> str:
        subject = self.gateway._subject(bearer_token)
        with self._lock:
            lease = self._sessions.get(subject)
        if not lease:
            raise PermissionError("OWNER_V2_INTERACTIVE_ACTIVATION_REQUIRED")
        return lease

    def discover(self, *, bearer_token: str, provider_name: str) -> Any:
        return self.gateway.discover(
            bearer_token=bearer_token,
            lease_secret=self._session(bearer_token=bearer_token),
            provider_name=provider_name,
        )

    def execute(
        self, *, bearer_token: str, provider_name: str,
        operation_id: str, arguments: Mapping[str, Any],
    ) -> Any:
        return self.gateway.execute(
            bearer_token=bearer_token,
            lease_secret=self._session(bearer_token=bearer_token),
            provider_name=provider_name,
            operation_id=operation_id,
            arguments=arguments,
        )

    def deactivate(self, *, bearer_token: str) -> Mapping[str, str]:
        subject = self.gateway._subject(bearer_token)
        with self._lock:
            lease = self._sessions.pop(subject, None)
        if lease:
            self.gateway.deactivate(bearer_token=bearer_token, lease_secret=lease)
        return {"adminMode": "inactive"}
