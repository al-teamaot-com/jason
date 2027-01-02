"""Source-only validation of the separate administrator-observed Teams decision.

This is NOT an authenticator, issuer, Root seal or production entrypoint.
A separately admitted, independently reviewed administrative host MUST establish
the provenance and custody of the actual direct Microsoft readback in the
designated administrator's trusted session before calling this validator.
Untrusted connector bytes, stdin or a caller-supplied declaration of trust must
never be treated as that admission. The fixture tests do not prove this transport.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from .owner_objective_admin_admission_contract import (
    Intent, Scope, VerifiedDecision, canonical, digest, require,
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
    # Populated by the independently admitted local administrator transport.
    # Older isolated contract fixtures can omit the audit observation, but a
    # live administrative Host must reject that absence.
    local_uid: int | None = None
    local_audit_session: int | None = None
    local_terminal: str | None = None
    direct_readback_attestation: str | None = None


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
        "local_uid": evidence.local_uid,
        "local_audit_session": evidence.local_audit_session,
        "local_terminal": evidence.local_terminal,
        "direct_readback_attestation": evidence.direct_readback_attestation,
    }))
    proof = VerifiedDecision(scope.packet.fingerprint, scope.actual_tenant,
        scope.packet.owner_oid, evidence.message_id, fingerprint, created,
        scope.decision_expires_at, "approve")
    proof.require_exact(scope.packet, now)
    return proof


def retained_readback_material(scope: TeamsScope, evidence: AdministrativeReadback,
                               intent: Intent) -> bytes:
    """Canonical original material for the future atomic administrative intent.

    Not a seal, signature, issuer or trusted storage operation. The independently
    admitted Host must authenticate the real provider observation and preserve
    this entire record together with its original intent atomically, under both
    locks, before any effect. The caller cannot establish that trust by providing
    this byte representation.
    """
    require(type(intent.consumed_at) is int
            and intent.scope_sha256 == scope.packet.fingerprint,
            "RETAINED_HANDOFF_SCOPE")
    proof = validate_authenticated_admin_readback(scope, evidence, now=intent.consumed_at)
    require(proof == intent.decision, "RETAINED_HANDOFF_DECISION")
    packet = asdict(scope.packet)
    # Preserve the selectors verbatim as UTF-8 text. Scope.validate already
    # requires their canonical exact byte representations.
    for name in ("before_pins", "after_pins"):
        packet[name] = packet[name].decode("utf-8")
    return canonical({
        "authority_kind": "independent_administrative_teams_readback",
        "record_version": 1,
        "packet": packet,
        "handoff": {
            "actual_tenant": scope.actual_tenant,
            "conversation_id": scope.conversation_id,
            "designated_local_admin": scope.designated_local_admin,
            "decision_opened_at": scope.decision_opened_at,
            "decision_expires_at": scope.decision_expires_at,
            "handoff_sha256": scope.decision_fingerprint,
        },
        "original_readback": asdict(evidence),
        "original_intent": asdict(intent),
    })


def verify_retained_readback_material(scope: TeamsScope, intent: Intent,
                                      raw: bytes) -> VerifiedDecision:
    """Check original material AFTER independently verified Root custody.

    Scope and intent must come from the independently retained original
    administrative transaction, not the parsed record or a new approval.
    This is a consistency check only; it neither authenticates the transport
    nor grants permission to load a record from an arbitrary path. A recovery
    Host must independently verify original custody and current authority,
    then rederive the exact original decision at its original consumption time.
    No current-time renewal or replacement Microsoft message is accepted.
    """
    require(type(raw) is bytes and 0 < len(raw) <= 1_000_000,
            "RETAINED_HANDOFF_SIZE")
    try:
        row = json.loads(raw)
        require(isinstance(row, dict), "RETAINED_HANDOFF_RECORD")
        values = row.get("original_readback")
        require(isinstance(values, dict), "RETAINED_HANDOFF_RECORD")
        evidence = AdministrativeReadback(**values)
        rebuilt = retained_readback_material(scope, evidence, intent)
    except (TypeError, ValueError, KeyError, AttributeError):
        require(False, "RETAINED_HANDOFF_RECORD")
    require(raw == rebuilt, "RETAINED_HANDOFF_MATERIAL_CHANGED")
    return intent.decision

