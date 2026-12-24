"""Isolated transaction contract for the separately reviewed one-use admission.

NO live host adapter, registration, root entrypoint, decision issuer or production
authorization is supplied by this module. In particular, an implementation of
Host is NOT sufficient to establish trust: the real adapter and its independently
authenticated decision/observation sources require separate admission and review.
This contract is only exercised with disposable fixture state.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Protocol


class Denied(RuntimeError):
    """Fail closed; an unresolved intent remains available for exact recovery."""


def require(ok: bool, code: str) -> None:
    if not ok:
        raise Denied(code)


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def hex_digest(value: str, size: int = 64) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % size, value) is not None


@dataclass(frozen=True)
class Scope:
    # These are exact evidence digests, not authorization or Git identity for the observer.
    source_sha: str
    reviewed_sha: str
    bootstrap_sha256: str
    observer_map_sha256: str
    final_map_sha256: str
    protected_observation_sha256: str
    before_pins: bytes
    after_pins: bytes
    tenant: str
    owner_oid: str
    owner_policy_sha256: str
    listener_before: str

    def validate(self):
        require(all(hex_digest(x, 40) for x in (self.source_sha, self.reviewed_sha))
                and all(hex_digest(x) for x in (self.bootstrap_sha256,
                    self.observer_map_sha256, self.final_map_sha256,
                    self.protected_observation_sha256, self.owner_policy_sha256)),
                "SCOPE_DIGEST")
        require(self.tenant and self.owner_oid and self.listener_before in ("active", "inactive"),
                "SCOPE_IDENTITY_OR_LISTENER")
        before, after = json.loads(self.before_pins), json.loads(self.after_pins)
        fields = {"schema_version", "source_sha", "files_sha256", "admitted_actions",
                  "generation_id", "bootstrap_sha256"}
        require(set(before) == set(after) == fields and before["schema_version"] == after["schema_version"] == "3.0"
                and before["generation_id"] == "bootstrap"
                and hex_digest(before["source_sha"], 40)
                and after["source_sha"] == self.source_sha
                and before["source_sha"] != after["source_sha"]
                and re.fullmatch(re.escape(self.source_sha) + r"-[0-9a-f]{24}", after["generation_id"])
                and before["bootstrap_sha256"] == after["bootstrap_sha256"] == self.bootstrap_sha256,
                "EXACT_FINAL_GENERATION")
        require(len(before["files_sha256"]) == 45 and len(after["files_sha256"]) == 46
                and all(hex_digest(v) for files in (before["files_sha256"], after["files_sha256"])
                        for v in files.values())
                and self.final_map_sha256 == digest(canonical(after["files_sha256"]))
                and self.observer_map_sha256 not in (digest(canonical(before["files_sha256"])), self.final_map_sha256),
                "EXACT_CLOSURES")
        require(isinstance(before["admitted_actions"], list)
                and after["admitted_actions"] == before["admitted_actions"],
                "EXACT_UNCHANGED_ACTIONS")
        require(self.before_pins == canonical(before) and self.after_pins == canonical(after),
                "CANONICAL_SELECTORS")
        return self

    @property
    def fingerprint(self):
        self.validate()
        return digest(canonical({
            "kind": "administrative_final_generation_admission_v1",
            "source_sha": self.source_sha, "reviewed_sha": self.reviewed_sha,
            "bootstrap_sha256": self.bootstrap_sha256,
            "observer_map_sha256": self.observer_map_sha256,
            "final_map_sha256": self.final_map_sha256,
            "protected_observation_sha256": self.protected_observation_sha256,
            "before_pins_sha256": digest(self.before_pins),
            "after_pins_sha256": digest(self.after_pins),
            "owner_policy_sha256": self.owner_policy_sha256,
            "tenant": self.tenant, "owner_oid": self.owner_oid,
            "listener_before": self.listener_before,
            "observer_selected": False, "provider_writes": False,
        }))


@dataclass(frozen=True)
class VerifiedDecision:
    # Only a separately trusted authority adapter may construct this after actual
    # identity/decision/claim verification; the value itself proves nothing.
    scope_sha256: str
    tenant: str
    owner_oid: str
    message_id: str
    evidence_sha256: str
    issued: int
    expires: int
    decision: str

    def require_exact(self, scope: Scope, consumed_at: int):
        require(self.scope_sha256 == scope.fingerprint and self.tenant == scope.tenant
                and self.owner_oid == scope.owner_oid and bool(self.message_id)
                and hex_digest(self.evidence_sha256) and self.decision == "approve"
                and type(self.issued) is int and type(self.expires) is int
                and type(consumed_at) is int
                and self.issued <= consumed_at < self.expires, "EXACT_AUTHENTICATED_DECISION")


@dataclass(frozen=True)
class Intent:
    scope_sha256: str
    decision: VerifiedDecision
    consumed_at: int


class Host(Protocol):
    """Fixed adapter requirements; NOT a registered or trusted production port.

    The future independent review must verify real Root custody, source provenance,
    actual safety/identity observations, authentication, locking, atomic durability,
    foreign-state denial and independent cold-start readback. No in-memory or
    arbitrary caller-provided approval can satisfy those requirements.
    """
    def exclusive(self): ...
    def now(self) -> int: ...
    def verify_source_and_observer(self, scope: Scope) -> None: ...
    def verify_gates_and_history(self, scope: Scope, *, recovery: bool) -> None: ...
    def authenticate(self, scope: Scope, *, retained: Intent | None) -> VerifiedDecision: ...
    def selector(self) -> bytes: ...
    def verify_baseline(self, scope: Scope) -> None: ...
    def read_intent(self) -> Intent | None:
        """Read the actual durable original record under custody, never a cache."""
        ...
    def retain_intent_once(self, intent: Intent) -> None: ...
    def terminal(self) -> str | None:
        """Independently read the actual durable terminal bound to the original intent."""
        ...
    def quiesce(self, scope: Scope) -> None: ...
    def stage_exact_final(self, scope: Scope) -> None: ...
    def verify_staged(self, scope: Scope) -> None: ...
    def verify_rollback_staging(self, scope: Scope) -> None:
        """Read-only check: absent or fully verified exact staging in original custody.

        A foreign, partial, unaccounted-for, or unverifiable target must deny
        recovery even before selector selection. Never remove or adopt foreign
        bytes or mark an incident resolved merely because the selector is old.
        """
        ...
    def compare_and_select(self, before: bytes, after: bytes) -> None: ...
    def verify_selected_cold(self, scope: Scope) -> None: ...
    def retain_terminal_once(self, status: str) -> None: ...
    def restore_listener(self, scope: Scope) -> None: ...


def _verify_original_intent(host: Host, scope: Scope, intent: Intent) -> None:
    require(host.read_intent() == intent, "DURABLE_ORIGINAL_INTENT_CHANGED")
    require(intent.scope_sha256 == scope.fingerprint, "RETAINED_SCOPE_CHANGED")
    # Reauthenticate the same original durable decision, never a new approval.
    actual = host.authenticate(scope, retained=intent)
    require(actual == intent.decision, "RETAINED_DECISION_CHANGED")
    actual.require_exact(scope, intent.consumed_at)


def _verify_retained(host: Host, scope: Scope, intent: Intent) -> None:
    _verify_original_intent(host, scope, intent)
    host.verify_source_and_observer(scope)
    host.verify_gates_and_history(scope, recovery=True)


def _restore_after_terminal(host: Host, scope: Scope, intent: Intent, status: str) -> None:
    # Never restart the listener after a claimed write until the actual
    # original intent and terminal record are independently reread.
    _verify_original_intent(host, scope, intent)
    require(host.terminal() == status, "DURABLE_TERMINAL_READBACK")
    host.restore_listener(scope)


def _rollback(host: Host, scope: Scope, intent: Intent) -> str:
    _verify_retained(host, scope, intent)
    current = host.selector()
    require(current in (scope.before_pins, scope.after_pins), "FOREIGN_SELECTOR")
    host.quiesce(scope)
    host.verify_baseline(scope)
    host.verify_rollback_staging(scope)
    if current == scope.after_pins:
        host.verify_staged(scope)
        # Recovery must preserve the same original authorization through
        # quiescing and staging verification, not merely detect its loss
        # after the selector changes. Original consumption, not new expiry.
        _verify_original_intent(host, scope, intent)
        host.compare_and_select(scope.after_pins, scope.before_pins)
    require(host.selector() == scope.before_pins, "ROLLBACK_SELECTOR")
    host.verify_baseline(scope)
    host.verify_gates_and_history(scope, recovery=True)
    _verify_original_intent(host, scope, intent)
    host.retain_terminal_once("rolled_back")
    _restore_after_terminal(host, scope, intent, "rolled_back")
    return "rolled_back"


def execute_trial(host: Host, scope: Scope) -> str:
    """Transaction algorithm for isolated tests, not an operational entrypoint."""
    scope.validate()
    with host.exclusive():
        require(host.read_intent() is None and host.terminal() is None, "REPLAY_OR_UNRESOLVED")
        require(host.selector() == scope.before_pins, "BEFORE_SELECTOR_CHANGED")
        host.verify_source_and_observer(scope)
        host.verify_baseline(scope)
        host.verify_gates_and_history(scope, recovery=False)
        decision = host.authenticate(scope, retained=None)
        consumed_at = host.now()
        decision.require_exact(scope, consumed_at)
        intent = Intent(scope.fingerprint, decision, consumed_at)
        # Atomic, durable one-use record before any staging, selection or pause.
        host.retain_intent_once(intent)
        # A return from the writer is not evidence that the original decision
        # was durably retained. Fail before effects if readback/auth disagrees.
        _verify_original_intent(host, scope, intent)
        decision.require_exact(scope, host.now())
        # If interrupted (BaseException/process death), a cold invocation uses
        # recover_trial and never attempts a second forward admission.
        try:
            host.quiesce(scope)
            host.stage_exact_final(scope)
            host.verify_staged(scope)
            host.verify_source_and_observer(scope)
            host.verify_gates_and_history(scope, recovery=False)
            _verify_original_intent(host, scope, intent)
            decision.require_exact(scope, host.now())
            host.compare_and_select(scope.before_pins, scope.after_pins)
            host.verify_selected_cold(scope)
            host.verify_gates_and_history(scope, recovery=False)
            _verify_original_intent(host, scope, intent)
        except Exception:
            return _rollback(host, scope, intent)
        host.retain_terminal_once("verified")
        _restore_after_terminal(host, scope, intent, "verified")
        return "verified"


def recover_trial(host: Host, scope: Scope) -> str:
    """Cold recovery of the retained exact intent; recovery never starts forward."""
    scope.validate()
    with host.exclusive():
        intent = host.read_intent()
        require(intent is not None, "NO_ORIGINAL_INTENT")
        _verify_retained(host, scope, intent)
        status = host.terminal()
        if status == "verified":
            require(host.selector() == scope.after_pins, "VERIFIED_SELECTOR_CHANGED")
            host.verify_staged(scope)
            host.verify_selected_cold(scope)
            _restore_after_terminal(host, scope, intent, status)
            return status
        if status == "rolled_back":
            require(host.selector() == scope.before_pins, "ROLLBACK_SELECTOR_CHANGED")
            host.verify_baseline(scope)
            host.verify_rollback_staging(scope)
            _restore_after_terminal(host, scope, intent, status)
            return status
        require(status is None, "UNKNOWN_TERMINAL")
        return _rollback(host, scope, intent)
