"""Source-only validation of the separate administrator-observed Teams decision.

This is NOT an authenticator, issuer, Root seal or production entrypoint.
A separately admitted, independently reviewed administrative host MUST establish
the provenance and custody of the actual direct Microsoft readback in the
designated administrator's trusted session before calling this validator.
Untrusted connector bytes, stdin or a caller-supplied declaration of trust must
never be treated as that admission. The fixture tests do not prove this transport.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from .owner_objective_admin_admission_contract import (
    Scope, VerifiedDecision, canonical, digest, require,
)


@dataclass(frozen=True)
class TeamsScope:
    packet: Scope
    actual_tenant: str
    conversation_id: str
    designated_local_admin: str
    decision_opened_at: int
    decision_expires_at: int

    @property
    def decision_fingerprint(self):
        # The Owner's message binds the original immutable window and the
        # approved channel/administrator, not merely the underlying packet.
        self.validate()
        return digest(canonical({
            "kind": "administrative_teams_handoff_v1",
            "scope_sha256": self.packet.fingerprint,
            "tenant": self.actual_tenant,
            "conversation_id": self.conversation_id,
            "designated_local_admin": self.designated_local_admin,
            "decision_opened_at": self.decision_opened_at,
            "decision_expires_at": self.decision_expires_at,
        }))

    @property
    def decision_text(self):
        return ("APPROVE EXACT ONE-USE ADMINISTRATIVE ADMISSION "
                + self.packet.fingerprint + " HANDOFF " + self.decision_fingerprint)

    def validate(self):
        self.packet.validate()
        require(self.actual_tenant == self.packet.tenant
                and self.conversation_id and self.designated_local_admin
                and type(self.decision_opened_at) is int
                and type(self.decision_expires_at) is int
                and self.decision_opened_at < self.decision_expires_at,
                "HANDOFF_REVIEWED_CHANNEL")
        return self


@dataclass(frozen=True)
class AdministrativeReadback:
    # These observations are meaningful ONLY when produced and sealed by the
    # separately admitted trusted administrator transport. No provenance is
    # created by instantiating this class or receiving a JSON object.
    tenant: str
    conversation_id: str
    observed_by_local_admin: str
    message_id: str
    author_oid: str
    author_application_id: str | None
    exact_text: str
    created_at: str
    edited_at: str | None
    deleted_at: str | None
    observed_at: int


def _epoch(raw: str) -> int:
    when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    require(when.tzinfo is not None, "HANDOFF_TIMEZONE")
    return int(when.astimezone(timezone.utc).timestamp())


def validate_authenticated_admin_readback(
        scope: TeamsScope, evidence: AdministrativeReadback, *, now: int
) -> VerifiedDecision:
    """Validate fields after independent trusted transport, not its trust.

    This must not be wired to arbitrary JSON, an unverified connector result
    or an unauthenticated caller. The exact administrative custody, original
    direct readback and current Owner binding are external required gates.
    """
    scope.validate()
    require(evidence.tenant == scope.actual_tenant
            and evidence.conversation_id == scope.conversation_id
            and evidence.observed_by_local_admin == scope.designated_local_admin
            and evidence.author_oid == scope.packet.owner_oid
            and evidence.author_application_id is None
            and bool(evidence.message_id)
            and evidence.exact_text == scope.decision_text
            and evidence.edited_at is None and evidence.deleted_at is None,
            "EXACT_UNEDITED_OWNER_MESSAGE")
    created = _epoch(evidence.created_at)
    require(type(now) is int and type(evidence.observed_at) is int
            and scope.decision_opened_at <= created <= evidence.observed_at <= now
            and now < scope.decision_expires_at, "HANDOFF_FRESHNESS")
    # This digest is an administrative audit binding, never a native claim.
    fingerprint = digest(canonical({
        "authority_kind": "independent_administrative_teams_readback",
        "scope_sha256": scope.packet.fingerprint,
        "handoff_sha256": scope.decision_fingerprint,
        "tenant": evidence.tenant,
        "conversation_id": evidence.conversation_id,
        "administrator": evidence.observed_by_local_admin,
        "message_id": evidence.message_id,
        "owner_oid": evidence.author_oid,
        "exact_text": evidence.exact_text,
        "created_at": evidence.created_at,
        "observed_at": evidence.observed_at,
        "decision_opened_at": scope.decision_opened_at,
        "decision_expires_at": scope.decision_expires_at,
    }))
    proof = VerifiedDecision(scope.packet.fingerprint, scope.actual_tenant,
        scope.packet.owner_oid, evidence.message_id, fingerprint, created,
        scope.decision_expires_at, "approve")
    proof.require_exact(scope.packet, now)
    return proof
