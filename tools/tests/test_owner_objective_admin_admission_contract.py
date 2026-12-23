"""Disposable local fault fixtures only; no real authentication, Root or provider I/O."""
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
import json
import os
import tempfile
import unittest

from tools.owner_objective_admin_admission_contract import (
    Denied, Intent, Scope, VerifiedDecision, canonical, digest, execute_trial,
    recover_trial, require,
)


class Crash(BaseException):
    pass


def sample_scope():
    old, new = "1" * 40, "2" * 40
    before_files = {f"tools/sample_{i}.py": "a" * 64 for i in range(45)}
    after_files = {**before_files, "tools/reviewed_change.py": "b" * 64}
    def pins(source, gid, files):
        return canonical({"schema_version": "3.0", "source_sha": source,
            "files_sha256": files, "admitted_actions": ["retained"],
            "generation_id": gid, "bootstrap_sha256": "c" * 64})
    return Scope(new, "3" * 40, "c" * 64, "d" * 64,
                 digest(canonical(after_files)), "e" * 64,
                 pins(old, "bootstrap", before_files),
                 pins(new, new+"-000000000000000000000000", after_files),
                 "fixture-tenant", "fixture-owner", "f" * 64, "active")


class Fixture:
    """A cold-reopenable, filesystem-backed fixture. Never an enrolled adapter."""
    def __init__(self, folder, scope, *, initialize=False):
        self.p = Path(folder)
        self.scope = scope
        self.proof = VerifiedDecision(scope.fingerprint, scope.tenant, scope.owner_oid,
                                      "test-message", "9" * 64, 10, 100, "approve")
        self.clock = 20
        self.fault = None
        self.good_source = self.good_gates = self.good_history = True
        self.good_baseline = self.good_stage = self.good_readback = True
        self.locked = False
        if initialize:
            self._atomic("selector", scope.before_pins)
            self._atomic("listener", scope.listener_before.encode())

    def _atomic(self, name, raw):
        tmp = self.p / (name+".tmp")
        with tmp.open("wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, self.p/name)
        self._sync()

    def _sync(self):
        fd = os.open(self.p, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)

    def _once(self, name, raw):
        fd = os.open(self.p/name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        self._sync()

    def _point(self, label):
        if self.fault == label: raise Crash(label)

    @contextmanager
    def exclusive(self):
        require(not self.locked, "FIXTURE_LOCK")
        self.locked = True
        try: yield
        finally: self.locked = False

    def now(self): return self.clock

    def verify_source_and_observer(self, scope):
        require(self.good_source and scope == self.scope, "SOURCE_OR_OBSERVER")

    def verify_gates_and_history(self, scope, *, recovery):
        require(self.good_gates and self.good_history, "SAFETY_HISTORY")

    def authenticate(self, scope, *, retained):
        return self.proof  # Explicitly synthetic. No live adapter supplied.

    def selector(self): return (self.p/"selector").read_bytes()

    def verify_baseline(self, scope):
        require(self.good_baseline, "ORIGINAL_CLOSURE")

    def read_intent(self):
        path = self.p/"intent"
        if not path.exists(): return None
        d = json.loads(path.read_bytes())
        return Intent(d["scope_sha256"], VerifiedDecision(**d["decision"]), d["consumed_at"])

    def retain_intent_once(self, intent):
        require(self.locked, "LOCK")
        self._once("intent", canonical(asdict(intent)))
        self._point("after_intent")

    def terminal(self):
        p = self.p/"terminal"
        return p.read_text() if p.exists() else None

    def quiesce(self, scope):
        self._atomic("listener", b"inactive")
        self._point("after_quiesce")

    def stage_exact_final(self, scope):
        self._once("stage", scope.final_map_sha256.encode())
        self._point("after_stage")

    def verify_staged(self, scope):
        require(self.good_stage and (self.p/"stage").read_bytes() == scope.final_map_sha256.encode(),
                "STAGED_CLOSURE")

    def verify_rollback_staging(self, scope):
        path = self.p/"stage"
        if os.path.lexists(path):
            require(path.is_file() and not path.is_symlink(), "FOREIGN_STAGE")
            self.verify_staged(scope)

    def compare_and_select(self, before, after):
        require(self.locked and self.selector() == before
                and (self.p/"listener").read_bytes() == b"inactive", "FOREIGN_SELECTOR")
        self._atomic("selector", after)
        self._point("after_selection")

    def verify_selected_cold(self, scope):
        if not self.good_readback: raise Denied("COLD_READBACK")
        self.verify_staged(scope)
        require(self.selector() == scope.after_pins, "AFTER_SELECTOR")
        self._point("after_readback")

    def retain_terminal_once(self, status):
        self._once("terminal", status.encode())
        self._point("after_terminal")

    def restore_listener(self, scope):
        self._atomic("listener", scope.listener_before.encode())


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scope = sample_scope()
        self.host = Fixture(self.tmp.name, self.scope, initialize=True)

    def cold(self):
        return Fixture(self.tmp.name, self.scope)

    def assert_before_unmodified(self):
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertIsNone(self.host.read_intent())

    def test_success_and_replay(self):
        self.assertEqual(execute_trial(self.host, self.scope), "verified")
        self.assertEqual(self.host.selector(), self.scope.after_pins)
        self.assertEqual(self.host.terminal(), "verified")
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")
        with self.assertRaises(Denied): execute_trial(self.cold(), self.scope)
        self.assertEqual(recover_trial(self.cold(), self.scope), "verified")

    def test_wrong_identity(self):
        self.host.proof = replace(self.host.proof, owner_oid="foreign")
        with self.assertRaises(Denied): execute_trial(self.host, self.scope)
        self.assert_before_unmodified()

    def test_wrong_tenant_scope_and_denial(self):
        good = self.host.proof
        for altered in (replace(good, tenant="foreign"), replace(good, scope_sha256="8"*64),
                        replace(good, decision="deny"), replace(good, evidence_sha256="invalid")):
            self.host.proof = altered
            with self.assertRaises(Denied): execute_trial(self.host, self.scope)
            self.assert_before_unmodified()

    def test_expired_decision(self):
        self.host.clock = 101
        with self.assertRaises(Denied): execute_trial(self.host, self.scope)
        self.assert_before_unmodified()

    def test_false_writer_success_does_not_stage_or_pause(self):
        # Reproduces the contract's missing durable readback: the writer
        # could return normally even though the retained original was wrong.
        def damaged(intent):
            wrong = replace(intent, decision=replace(intent.decision, evidence_sha256="4"*64))
            self.host._once("intent", canonical(asdict(wrong)))
        self.host.retain_intent_once = damaged
        with self.assertRaisesRegex(Denied, "DURABLE_ORIGINAL_INTENT_CHANGED"):
            execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")
        self.assertFalse((self.host.p/"stage").exists())
        self.assertIsNone(self.host.terminal())

    def test_retained_proof_must_reauthenticate_before_effects(self):
        original = self.host.proof
        self.host.authenticate = lambda scope, retained: (
            original if retained is None else replace(original, evidence_sha256="4"*64))
        with self.assertRaisesRegex(Denied, "RETAINED_DECISION_CHANGED"):
            execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")
        self.assertFalse((self.host.p/"stage").exists())

    def test_intent_drift_during_staging_blocks_selection_and_rollback(self):
        stage = self.host.stage_exact_final
        def changed(scope):
            stage(scope)
            original = self.host.read_intent()
            self.host._atomic("intent", canonical(asdict(replace(original, consumed_at=21))))
        self.host.stage_exact_final = changed
        with self.assertRaisesRegex(Denied, "DURABLE_ORIGINAL_INTENT_CHANGED"):
            execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")
        self.assertIsNone(self.host.terminal())

    def test_missing_terminal_readback_refuses_listener_restore(self):
        self.host.retain_terminal_once = lambda status: None
        with self.assertRaisesRegex(Denied, "DURABLE_TERMINAL_READBACK"):
            execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.after_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")
        self.assertIsNone(self.host.terminal())
        # No committed terminal: original cold rollback remains available.
        self.assertEqual(recover_trial(self.cold(), self.scope), "rolled_back")
        self.assertEqual(self.host.selector(), self.scope.before_pins)

    def test_rollback_terminal_readback_refuses_listener_restore(self):
        self.host.good_readback = False
        self.host.retain_terminal_once = lambda status: None
        with self.assertRaisesRegex(Denied, "DURABLE_TERMINAL_READBACK"):
            execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")
        self.assertIsNone(self.host.terminal())

    def test_tampered_source_and_history_and_open_gate(self):
        for attr in ("good_source", "good_history", "good_gates", "good_baseline"):
            setattr(self.host, attr, False)
            with self.assertRaises(Denied): execute_trial(self.host, self.scope)
            self.assert_before_unmodified()
            setattr(self.host, attr, True)

    def test_wrong_pin_inventory(self):
        bad = replace(self.scope, final_map_sha256="7"*64)
        with self.assertRaises(Denied): execute_trial(self.host, bad)
        self.assert_before_unmodified()

    def test_admission_must_not_expand_or_change_action_catalogue(self):
        for actions in (["retained", "extra"], ["extra"], [], "retained"):
            with self.subTest(actions=actions):
                pins = json.loads(self.scope.after_pins)
                pins["admitted_actions"] = actions
                bad = replace(self.scope, after_pins=canonical(pins))
                with self.assertRaisesRegex(Denied, "EXACT_UNCHANGED_ACTIONS"):
                    bad.validate()
                self.assert_before_unmodified()

    def test_cold_recovery_before_selection(self):
        self.host.fault = "after_stage"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.assertEqual(recover_trial(self.cold(), self.scope), "rolled_back")
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")

    def test_cold_recovery_after_selection(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.assertEqual(self.host.selector(), self.scope.after_pins)
        self.assertEqual(recover_trial(self.cold(), self.scope), "rolled_back")
        self.assertEqual(self.host.selector(), self.scope.before_pins)

    def test_cold_recovery_after_terminal(self):
        self.host.fault = "after_terminal"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.assertEqual(recover_trial(self.cold(), self.scope), "verified")
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")

    def test_failed_readback_rolls_back(self):
        self.host.good_readback = False
        self.assertEqual(execute_trial(self.host, self.scope), "rolled_back")
        self.assertEqual(self.host.selector(), self.scope.before_pins)

    def test_foreign_selector_never_overwritten(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.host._atomic("selector", b"FOREIGN")
        with self.assertRaises(Denied): recover_trial(self.cold(), self.scope)
        self.assertEqual(self.host.selector(), b"FOREIGN")
        self.assertIsNone(self.host.terminal())
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")

    def test_wrong_retained_decision_never_overwrites(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        cold = self.cold()
        cold.proof = replace(cold.proof, evidence_sha256="4"*64)
        with self.assertRaises(Denied): recover_trial(cold, self.scope)
        self.assertEqual(self.host.selector(), self.scope.after_pins)
        self.assertIsNone(self.host.terminal())

    def test_rollback_intent_drift_before_selection_never_changes_selector(self):
        # Independent review P2: loss of the original durable intent during
        # quiescing/staging verification must deny the rollback effect itself.
        for point in ("quiesce", "verify_staged"):
            with self.subTest(point=point), tempfile.TemporaryDirectory() as directory:
                original = Fixture(directory, self.scope, initialize=True)
                original.fault = "after_selection"
                with self.assertRaises(Crash):
                    execute_trial(original, self.scope)
                cold = Fixture(directory, self.scope)
                method = getattr(cold, point)
                def changed(scope):
                    method(scope)
                    retained = cold.read_intent()
                    cold._atomic("intent", canonical(asdict(replace(retained, consumed_at=21))))
                setattr(cold, point, changed)
                with self.assertRaisesRegex(Denied, "DURABLE_ORIGINAL_INTENT_CHANGED"):
                    recover_trial(cold, self.scope)
                self.assertEqual(cold.selector(), self.scope.after_pins)
                self.assertEqual((cold.p/"listener").read_bytes(), b"inactive")
                self.assertIsNone(cold.terminal())

    def test_foreign_stage_never_rolled_back(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.host._atomic("stage", b"FOREIGN")
        with self.assertRaises(Denied): recover_trial(self.cold(), self.scope)
        self.assertEqual(self.host.selector(), self.scope.after_pins)
        self.assertIsNone(self.host.terminal())

    def test_foreign_stage_before_selection_keeps_incident_quiesced(self):
        self.host.fault = "after_stage"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.host._atomic("stage", b"FOREIGN")
        with self.assertRaises(Denied): recover_trial(self.cold(), self.scope)
        self.assertEqual(self.host.selector(), self.scope.before_pins)
        self.assertEqual((self.host.p/"stage").read_bytes(), b"FOREIGN")
        self.assertIsNone(self.host.terminal())
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")

    def test_rolled_back_terminal_does_not_restore_listener_on_stage_drift(self):
        self.host.fault = "after_stage"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        cold = self.cold()
        cold.fault = "after_terminal"
        with self.assertRaises(Crash): recover_trial(cold, self.scope)
        self.assertEqual(cold.terminal(), "rolled_back")
        self.host._atomic("stage", b"FOREIGN")
        with self.assertRaises(Denied): recover_trial(self.cold(), self.scope)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")

    def test_cold_recovery_after_durable_intent(self):
        self.host.fault = "after_intent"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        self.assertEqual((self.host.p/"listener").read_bytes(), b"active")
        self.assertEqual(recover_trial(self.cold(), self.scope), "rolled_back")
        self.assertEqual(self.host.selector(), self.scope.before_pins)

    def test_rollback_safety_or_history_denial_keeps_quiesced(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        for attr in ("good_gates", "good_history", "good_source", "good_baseline"):
            cold = self.cold()
            setattr(cold, attr, False)
            with self.assertRaises(Denied): recover_trial(cold, self.scope)
            self.assertEqual(self.host.selector(), self.scope.after_pins)
            self.assertIsNone(self.host.terminal())
            self.assertEqual((self.host.p/"listener").read_bytes(), b"inactive")

    def test_recovery_does_not_renew_or_reissue_original_decision(self):
        self.host.fault = "after_selection"
        with self.assertRaises(Crash): execute_trial(self.host, self.scope)
        cold = self.cold()
        cold.clock = 1000  # expiry does not authorize new work; exact retained rollback only.
        self.assertEqual(recover_trial(cold, self.scope), "rolled_back")
        with self.assertRaises(Denied): execute_trial(self.cold(), self.scope)

    def test_no_original_intent(self):
        with self.assertRaises(Denied): recover_trial(self.host, self.scope)
        self.assert_before_unmodified()


if __name__ == "__main__":
    unittest.main()
