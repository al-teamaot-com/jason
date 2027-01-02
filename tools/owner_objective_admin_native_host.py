"""Fixed host-side custody adapter for the exact #3188 administrative transaction.

Review source only. This module is not an enrolled interpreter, installer, or
approval issuer. It deliberately has no command-line entrypoint. An independently
admitted administrative transport and fixed executor must supply the exact scope
and authenticate the explicitly selected authority in the designated admin session.
No generic path, command, JSON approval input, or native receipt is accepted.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sys
import time

from . import owner_objective_admin_live_review as review
from .owner_objective_admin_admission_contract import (
    Intent, Scope, VerifiedDecision, canonical, digest, require,
)
from .owner_objective_admin_teams_handoff import (
    AdministrativeReadback, TeamsScope, retained_readback_material,
    validate_authenticated_admin_readback, verify_retained_readback_material,
)
from .owner_objective_admin_local_transport import (
    LocalAdministratorTransport, validate_session_evidence,
    ExactLocalAdministratorInvocation, LocalAdminScope, VerifiedLocalDecision,
    validate_local_decision, retained_local_material, verify_retained_local_material,
)


def administrative_record_paths():
    """Separate fixed custody; native ledger readers never parse these records."""
    prefix = "owner-objective-administrative-final-" + review.SOURCE
    return (review.CONTROL / (prefix + "-intent.json"),
            review.CONTROL / (prefix + "-terminal.json"))


class ExactAdministrativeHost:
    """Reuse the existing Root verifier, locks, ledger and immutable write port.

    A separately admitted caller is required. All paths and source identities
    are derived from the previously reviewed exact observer, not from a caller
    path/command. Never instantiate against an untrusted approval transport.
    """

    def __init__(self, teams: TeamsScope):
        require(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
                "EXACT_ISOLATED_ROOT_SESSION")
        teams.validate()
        self.teams = teams
        self.transport = LocalAdministratorTransport()
        self._initialize_native(teams.packet)

    def _initialize_native(self, scope: Scope, *, local_current=False):
        require(type(local_current) is bool, "EXACT_REVIEW_MODE")
        source = scope.source_sha if local_current else review.SOURCE
        reviewed = source if local_current else review.REVIEW
        review.exact_selector_pair(scope.before_pins, scope.after_pins, source=source)
        require((scope.source_sha, scope.reviewed_sha, scope.bootstrap_sha256,
                 scope.observer_map_sha256, scope.final_map_sha256) ==
                (source, reviewed, review.BOOT_HASH,
                 review.OBSERVER_MAP, review.FINAL_MAP), "EXACT_REVIEWED_SCOPE")
        self.scope = scope
        # The caller must be an independently admitted fixed entrypoint.
        # No arbitrary decision or transport is accepted from its arguments.
        self._locked = False
        self._fresh_readback = None
        self._source = None
        # Independently verify every original immutable byte before importing it.
        self._boot = review.read_root(review.BOOTSTRAP, 0o400)
        review.verify_original_inventory(self._boot, scope.before_pins)
        review.observe_retained_generation(scope.before_pins, scope.after_pins, source=scope.source_sha)
        # The independently admitted executor must retain these original modules;
        # never import a proposed/selected generation to authorize this change.
        sys.path[:0] = [str(review.ROOT), str(review.NATIVE)]
        from tools import owner_objective_current_install as install
        from tools import owner_objective_current_install_plan as p
        from tools import owner_objective_maintenance_anchor as anchor
        from tools import owner_objective_anchor_successor as successor
        self.install, self.p, self.anchor, self.successor = install, p, anchor, successor
        self.native = install.Host(p, source, reviewed)
        self.pins = json.loads(scope.before_pins)
        # Distinct root-custody records in the existing control directory, NOT
        # the native ledger. Some historical native readers glob *.intent.json
        # and assume native schemas. Never introduce a foreign native record.
        # A fixed per-source name prevents alternate-scope replay.
        self.intent_path, self.result_path = administrative_record_paths()

    @contextmanager
    def exclusive(self):
        require(not self._locked, "ADMIN_LOCK_REENTRANT")
        with self.anchor.exclusive(self.p), self.native.lock():
            self._locked = True
            try:
                yield
            finally:
                self._locked = False

    def _fence(self):
        require(self._locked and os.geteuid() == 0, "ADMIN_SHARED_LOCKS")
        review.root_directory(review.CONTROL)
        require(not os.path.lexists(self.p.ANCHOR_HANDOFF)
                and self.install.state(self.p.UNITS[0]) == "inactive",
                "ADMIN_FOREIGN_HANDOFF_OR_EXECUTOR")
        review.verify_original_inventory(
            review.read_root(review.BOOTSTRAP, 0o400), self.scope.before_pins)

    def now(self):
        return int(time.time())

    def _same(self, scope):
        require(scope == self.scope, "ADMIN_SCOPE_CHANGED")
        self._fence()

    def verify_source_and_observer(self, scope: Scope):
        self._same(scope)
        self.anchor.verify_review_source(self.p, scope.source_sha, scope.reviewed_sha)
        self.install.git("merge-base", "--is-ancestor", review.BASE, scope.source_sha)
        _, names = self.successor.source_declarations(
            self.install.git("show", scope.source_sha + ":" + review.ENTRY))
        source = {name: self.install.git("show", scope.source_sha + ":" + name)
                  for name in names}
        review.require_map(source, review.FINAL_MAP, 46)
        require(review.file_map(source) == json.loads(scope.after_pins)["files_sha256"]
                and all(raw == self.install.git("show", review.CLOSURE_REVIEW + ":" + name)
                        for name, raw in source.items()), "ADMIN_EXACT_FINAL_CLOSURE")
        self._source = source
        self._verify_observation(scope)

    def _verify_observation(self, scope):
        # Check current registered regular Owner and all preserved native state,
        # via the original trusted context and independently projected observer.
        cfg, _, _ = self.anchor.context(self.p, self.pins)
        owner_raw = self.install.read(self.p.OWNER_POLICY, 0, 0o444)
        native_raw = self.install.read(self.p.CONFIG, 0, 0o600)
        require(json.loads(native_raw) == cfg and cfg["tenant_id"] == scope.tenant
                and cfg["owner_oid"] == scope.owner_oid
                and digest(owner_raw) == scope.owner_policy_sha256,
                "ADMIN_CURRENT_OWNER_OR_POLICY_CHANGED")
        executor_pin = review.verify_executor_custody(self.p, self.successor, self.install)
        evidence = review.observe(self.install, source=scope.source_sha, reviewed=scope.reviewed_sha)
        require(evidence["gates"] == self.native.gates()
                and evidence["protected_files"].get(str(self.p.EXECUTOR_UNIT)) == executor_pin
                and digest(canonical(evidence)) == scope.protected_observation_sha256,
                "ADMIN_NATIVE_HISTORY_OR_GATE_CHANGED")
        if self._source is not None:
            plan = self.successor.build_plan(
                source_sha=scope.source_sha, reviewed_sha=scope.reviewed_sha,
                before_pins=scope.before_pins, bootstrap_pins=self._boot,
                owner_policy=owner_raw, native_config=native_raw, source=self._source,
                staged_before={name: None for name in self._source}, evidence=evidence)
            require(plan.after_pins == scope.after_pins, "ADMIN_RECONSTRUCTED_PLAN_CHANGED")

    def verify_gates_and_history(self, scope: Scope, *, recovery: bool):
        self._same(scope)
        self._verify_observation(scope)

    def authenticate(self, scope: Scope, *, retained: Intent | None):
        self._same(scope)
        if retained is not None:
            require(self.read_intent() == retained, "ADMIN_RETAINED_INTENT_CHANGED")
            raw = self._read_record(self.intent_path)
            return verify_retained_readback_material(self.teams, retained, raw)
        require(self.read_intent() is None and self.terminal() is None,
                "ADMIN_ALREADY_CONSUMED")
        # Only the separately admitted transport may establish direct readback.
        # This method does not authenticate an arbitrary Python object by itself.
        self._fresh_readback = self.transport.observe_direct(self.teams)
        validate_session_evidence(self.teams, self._fresh_readback)
        return validate_authenticated_admin_readback(
            self.teams, self._fresh_readback, now=self.now())

    def selector(self):
        self._fence()
        return review.read_root(review.SELECTOR, 0o400)

    def verify_baseline(self, scope: Scope):
        self._same(scope)
        observed = review.observe_retained_generation(scope.before_pins, scope.after_pins, source=scope.source_sha)
        if self.read_intent() is None:
            require(observed["selector"] == "before" and observed["staging"] == "absent"
                    and self.install.state(self.p.UNITS[1]) == scope.listener_before,
                    "ADMIN_FRESH_BASELINE")

    def _read_record(self, path):
        self._fence()
        return self.install.read(path, 0, 0o400, maximum=1_000_000)

    def read_intent(self):
        self._fence()
        if not os.path.lexists(self.intent_path):
            return None
        raw = self._read_record(self.intent_path)
        record = json.loads(raw)
        validate_session_evidence(self.teams, AdministrativeReadback(**record["original_readback"]))
        row = record["original_intent"]
        intent = Intent(row["scope_sha256"], VerifiedDecision(**row["decision"]), row["consumed_at"])
        verify_retained_readback_material(self.teams, intent, raw)
        return intent

    def retain_intent_once(self, intent: Intent):
        self._fence()
        require(self._fresh_readback is not None and self.read_intent() is None
                and self.terminal() is None, "ADMIN_ONE_USE_INTENT")
        validate_session_evidence(self.teams, self._fresh_readback)
        raw = retained_readback_material(self.teams, self._fresh_readback, intent)
        require(len(raw) <= 1_000_000, "ADMIN_INTENT_SIZE")
        self.install.write_root(self.intent_path, None, raw, 0o400)
        require(self.read_intent() == intent, "ADMIN_INTENT_READBACK")

    def terminal(self):
        self._fence()
        if not os.path.lexists(self.result_path):
            return None
        raw = self._read_record(self.result_path)
        row = json.loads(raw)
        require(set(row) == {"status", "intent_sha256"} and canonical(row) == raw
                and row["status"] in ("verified", "rolled_back")
                and self.read_intent() is not None
                and digest(self._read_record(self.intent_path)) == row["intent_sha256"],
                "ADMIN_TERMINAL_RECORD_CHANGED")
        return row["status"]

    def _authorized_effect(self):
        self._fence()
        intent = self.read_intent()
        require(intent is not None and self.terminal() is None, "ADMIN_EFFECT_INTENT_REQUIRED")
        self.authenticate(self.scope, retained=intent)

    def quiesce(self, scope: Scope):
        self._same(scope)
        self._authorized_effect()
        listener = self.p.UNITS[1]
        require(self.install.state(listener) in ("active", "inactive"), "ADMIN_LISTENER_STATE")
        if self.install.state(listener) == "active":
            self.install.systemctl("stop", listener)
        require(self.install.state(listener) == "inactive", "ADMIN_LISTENER_NOT_PAUSED")

    def stage_exact_final(self, scope: Scope):
        self._same(scope)
        self._authorized_effect()
        require(self._source is not None and self.selector() == scope.before_pins
                and self.install.state(self.p.UNITS[1]) == "inactive", "ADMIN_STAGE_FENCE")
        observed = review.observe_retained_generation(scope.before_pins, scope.after_pins, source=scope.source_sha)
        require(observed["staging"] == "absent", "ADMIN_STAGE_ALREADY_PRESENT")
        target = review.GENERATIONS / observed["generation_id"]
        # Existing, pinned native writer publishes each exact file without
        # overwrite. A crash leaving a partial generation is deliberately not
        # adopted/deleted; recovery fails closed on foreign or incomplete bytes.
        parents = {parent for name in self._source for parent in
                   (target / review.relative_path(name)).parents
                   if parent == target or target in parent.parents}
        for path in sorted(parents, key=lambda item: (len(item.parts), str(item))):
            path.mkdir(mode=0o755)
            os.chmod(path, 0o755)
            self.install.sync(path.parent)
            review.root_directory(path)
        for name, raw in sorted(self._source.items()):
            self.install.write_root(target / review.relative_path(name), None, raw, 0o444)
        self.verify_staged(scope)

    def verify_staged(self, scope: Scope):
        self._same(scope)
        require(review.observe_retained_generation(scope.before_pins, scope.after_pins, source=scope.source_sha)["staging"]
                == "exact", "ADMIN_EXACT_STAGE_REQUIRED")

    def verify_rollback_staging(self, scope: Scope):
        self._same(scope)
        require(review.observe_retained_generation(scope.before_pins, scope.after_pins, source=scope.source_sha)["staging"]
                in ("absent", "exact"), "ADMIN_FOREIGN_ROLLBACK_STAGE")

    def compare_and_select(self, before: bytes, after: bytes):
        self._authorized_effect()
        require((before, after) in ((self.scope.before_pins, self.scope.after_pins),
                                   (self.scope.after_pins, self.scope.before_pins))
                and self.install.state(self.p.UNITS[1]) == "inactive"
                and self.selector() == before, "ADMIN_EXACT_SELECTOR_CAS")
        self.verify_staged(self.scope)
        self._verify_observation(self.scope)
        # A forward transition must still be fresh at the actual mutation.
        # Rollback retains the original authenticated consumption time.
        if after == self.scope.after_pins:
            self.read_intent().decision.require_exact(self.scope, self.now())
        self.install.write_root(review.SELECTOR, before, after, 0o400)
        require(self.selector() == after, "ADMIN_SELECTOR_READBACK")

    def verify_selected_cold(self, scope: Scope):
        self._same(scope)
        self.verify_staged(scope)
        require(self.selector() == scope.after_pins, "ADMIN_SELECTED_SELECTOR")
        # Cold start through the immutable ORIGINAL launcher, not a candidate
        # supplied command or module. The original must independently select it.
        raw = self.install.run("/usr/bin/python3", "-I", "-B",
                               str(review.ROOT / review.ENTRY), "generation-proof", timeout=180)
        require(json.loads(raw) == self.successor.generation_proof(json.loads(scope.after_pins)),
                "ADMIN_COLD_GENERATION_PROOF")
        self._verify_observation(scope)

    def retain_terminal_once(self, status: str):
        self._authorized_effect()
        require(status in ("verified", "rolled_back"), "ADMIN_TERMINAL_STATUS")
        require(self.selector() == (self.scope.after_pins if status == "verified"
                                    else self.scope.before_pins), "ADMIN_TERMINAL_SELECTOR")
        raw = canonical({"status": status, "intent_sha256": digest(self._read_record(self.intent_path))})
        self.install.write_root(self.result_path, None, raw, 0o400)
        require(self.terminal() == status, "ADMIN_TERMINAL_READBACK")

    def restore_listener(self, scope: Scope):
        self._same(scope)
        intent = self.read_intent()
        require(intent is not None and self.terminal() in ("verified", "rolled_back"),
                "ADMIN_TERMINAL_BEFORE_LISTENER")
        self.authenticate(scope, retained=intent)
        require(scope.listener_before == "active", "ADMIN_ORIGINAL_LISTENER")
        if self.install.state(self.p.UNITS[1]) != "active":
            self.install.systemctl("start", self.p.UNITS[1])
        require(self.install.state(self.p.UNITS[1]) == "active", "ADMIN_LISTENER_RESTORED")


class ExactLocalAdministrativeHost(ExactAdministrativeHost):
    """Same Root transaction and records, distinct local authority material."""

    def __init__(self, local: LocalAdminScope):
        require(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
                "EXACT_ISOLATED_ROOT_SESSION")
        require(type(local) is LocalAdminScope, "EXACT_LOCAL_ADMIN_SCOPE")
        self.local = local.validate()
        self.transport = ExactLocalAdministratorInvocation()
        self._initialize_native(local.packet, local_current=True)

    def authenticate(self, scope: Scope, *, retained: Intent | None):
        self._same(scope)
        if retained is not None:
            require(self.read_intent() == retained, "LOCAL_RETAINED_INTENT_CHANGED")
            return verify_retained_local_material(self.local, retained, self._read_record(self.intent_path))
        require(self.read_intent() is None and self.terminal() is None, "ADMIN_ALREADY_CONSUMED")
        self._fresh_readback = self.transport.observe(self.local)
        return validate_local_decision(self.local, self._fresh_readback, now=self.now())

    def read_intent(self):
        self._fence()
        if not os.path.lexists(self.intent_path):
            return None
        raw = self._read_record(self.intent_path)
        try:
            row = json.loads(raw)["original_intent"]
            intent = Intent(row["scope_sha256"], VerifiedLocalDecision(**row["decision"]), row["consumed_at"])
        except (TypeError, ValueError, KeyError):
            require(False, "LOCAL_ORIGINAL_RECORD_KIND")
        verify_retained_local_material(self.local, intent, raw)
        return intent

    def retain_intent_once(self, intent: Intent):
        self._fence()
        require(self._fresh_readback == intent.decision and self.read_intent() is None
                and self.terminal() is None, "LOCAL_ONE_USE_INTENT")
        raw = retained_local_material(self.local, intent)
        require(len(raw) <= 1_000_000, "ADMIN_INTENT_SIZE")
        self.install.write_root(self.intent_path, None, raw, 0o400)
        require(self.read_intent() == intent, "ADMIN_INTENT_READBACK")
