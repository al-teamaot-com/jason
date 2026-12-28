"""Disposable fixture checks of the exact host adapter; no Root/Teams claim."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from test_owner_objective_admin_admission_contract import sample_scope
from tools.owner_objective_admin_admission_contract import Denied, Intent
from tools.owner_objective_admin_teams_handoff import (
    AdministrativeReadback, TeamsScope, validate_authenticated_admin_readback,
)
from tools.owner_objective_admin_native_host import ExactAdministrativeHost, administrative_record_paths
from tools.owner_objective_admin_local_transport import ATTESTATION


class FixtureInstall:
    def __init__(self):
        self.writes = []
        self.actions = []
        self.listener = "active"

    def read(self, path, *args, **kwargs):
        return path.read_bytes()

    def write_root(self, path, before, after, mode):
        assert (path.read_bytes() if path.exists() else None) == before
        self.writes.append(path)
        path.write_bytes(after)

    def state(self, unit):
        return self.listener

    def systemctl(self, action, unit):
        self.actions.append((action, unit))
        self.listener = "inactive" if action == "stop" else "active"


class NativeHostFixtureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.scope = sample_scope()
        self.teams = TeamsScope(self.scope, self.scope.tenant, "fixture-conversation",
                                "fixture-admin", 1, 100)
        self.msg = AdministrativeReadback(self.scope.tenant, self.teams.conversation_id,
            self.teams.designated_local_admin, "fixture-message", self.scope.owner_oid,
            None, self.teams.decision_text, "1970-01-01T00:00:10Z", None, None, 20,
            1000, 100, "/dev/tty", ATTESTATION)
        account = patch("tools.owner_objective_admin_local_transport.pwd.getpwnam",
                        return_value=SimpleNamespace(pw_name="fixture-admin", pw_uid=1000))
        account.start()
        self.addCleanup(account.stop)
        self.proof = validate_authenticated_admin_readback(self.teams, self.msg, now=25)
        self.intent = Intent(self.scope.fingerprint, self.proof, 25)
        # Bypass real-host construction only in this disposable fixture. No
        # real paths, Root interpreter, credentials, or transport are exercised.
        host = ExactAdministrativeHost.__new__(ExactAdministrativeHost)
        host.teams, host.scope = self.teams, self.scope
        host.install = FixtureInstall()
        host.p = SimpleNamespace(UNITS=("fixture-executor", "fixture-listener"))
        host.intent_path, host.result_path = root / "intent", root / "terminal"
        host._fresh_readback = self.msg
        host._fence = lambda: None
        host.now = lambda: 25
        host._verify_observation = lambda scope: None
        host.verify_staged = lambda scope: None
        self.selected = root / "selector"
        self.selected.write_bytes(self.scope.before_pins)
        host.selector = self.selected.read_bytes
        self.host = host
        self.selector_patch = patch("tools.owner_objective_admin_native_host.review.SELECTOR", self.selected)
        self.selector_patch.start()
        self.addCleanup(self.selector_patch.stop)

    def test_effect_before_durable_intent_denied(self):
        with self.assertRaises(Denied):
            self.host.quiesce(self.scope)
        self.assertEqual(self.host.install.actions, [])

    def test_administrative_records_do_not_enter_native_ledger(self):
        intent, terminal = administrative_record_paths()
        self.assertEqual(intent.parent, Path("/etc/jason-owner-release"))
        self.assertEqual(terminal.parent, intent.parent)
        self.assertFalse(intent.name.endswith(".intent.json"))
        self.assertFalse(terminal.name.endswith(".result.json"))

    def test_intent_durable_readback_and_replay_denied(self):
        self.host.retain_intent_once(self.intent)
        self.assertEqual(self.host.read_intent(), self.intent)
        self.assertEqual(self.host.authenticate(self.scope, retained=self.intent), self.proof)
        with self.assertRaises(Denied): self.host.retain_intent_once(self.intent)
        self.assertEqual(self.host.install.writes, [self.host.intent_path])

    def test_intent_wrong_message_denied_before_write(self):
        self.host._fresh_readback = replace(self.msg, exact_text="Approved")
        with self.assertRaises(Denied): self.host.retain_intent_once(self.intent)
        self.assertEqual(self.host.install.writes, [])

    def test_unattested_local_session_denied_before_write(self):
        self.host._fresh_readback = replace(self.msg, local_audit_session=None)
        with self.assertRaises(Denied): self.host.retain_intent_once(self.intent)
        self.assertEqual(self.host.install.writes, [])

    def test_foreign_selector_is_never_overwritten(self):
        self.host.retain_intent_once(self.intent)
        self.host.quiesce(self.scope)
        self.selected.write_bytes(b"foreign")
        with self.assertRaises(Denied):
            self.host.compare_and_select(self.scope.before_pins, self.scope.after_pins)
        self.assertEqual(self.selected.read_bytes(), b"foreign")

    def test_forward_expiry_fails_before_selector_write(self):
        self.host.retain_intent_once(self.intent)
        self.host.quiesce(self.scope)
        self.host.now = lambda: 101
        with self.assertRaises(Denied):
            self.host.compare_and_select(self.scope.before_pins, self.scope.after_pins)
        self.assertEqual(self.selected.read_bytes(), self.scope.before_pins)

    def test_expired_original_intent_may_restore_exact_before_only(self):
        self.host.retain_intent_once(self.intent)
        self.host.quiesce(self.scope)
        self.host.compare_and_select(self.scope.before_pins, self.scope.after_pins)
        self.host.now = lambda: 101
        self.host.compare_and_select(self.scope.after_pins, self.scope.before_pins)
        self.host.retain_terminal_once("rolled_back")
        self.host.restore_listener(self.scope)
        self.assertEqual(self.host.terminal(), "rolled_back")
        self.assertEqual(self.host.install.actions, [("stop", "fixture-listener"),
                                                    ("start", "fixture-listener")])

    def test_terminal_requires_matching_selector_and_intent(self):
        self.host.retain_intent_once(self.intent)
        with self.assertRaises(Denied): self.host.retain_terminal_once("verified")
        self.host.retain_terminal_once("rolled_back")
        self.host.result_path.write_bytes(b'{"intent_sha256":"foreign","status":"rolled_back"}')
        with self.assertRaises(Denied): self.host.terminal()

    def test_listener_not_restored_without_terminal(self):
        self.host.retain_intent_once(self.intent)
        self.host.quiesce(self.scope)
        with self.assertRaises(Denied): self.host.restore_listener(self.scope)
        self.assertEqual(self.host.install.actions, [("stop", "fixture-listener")])


if __name__ == "__main__":
    unittest.main()


class NativeLocalAuthorityTest(NativeHostFixtureTest):
    def setUp(self):
        super().setUp()
        from tools.owner_objective_admin_local_transport import (
            LocalAdminScope, VerifiedLocalDecision, LOCAL_AUTHORITY_KIND)
        from tools.owner_objective_admin_admission_contract import canonical, digest
        from tools.owner_objective_admin_native_host import ExactLocalAdministrativeHost
        self.local = LocalAdminScope(self.scope, "fixture-admin", 1, 100)
        material = dict(scope_sha256=self.scope.fingerprint, administrator="fixture-admin", local_uid=1000,
                        local_audit_session=100, issued=10, expires=100, authority_kind=LOCAL_AUTHORITY_KIND)
        self.proof = VerifiedLocalDecision(**material, evidence_sha256=digest(canonical(material)))
        self.intent = Intent(self.scope.fingerprint, self.proof, 25)
        original = self.host
        host = ExactLocalAdministrativeHost.__new__(ExactLocalAdministrativeHost)
        host.__dict__.update(original.__dict__)
        host.local = self.local
        host._fresh_readback = self.proof
        self.host = host

    def test_intent_wrong_message_denied_before_write(self):
        # The inherited Teams fixture is not valid local evidence.
        self.host._fresh_readback = self.msg
        with self.assertRaises(Denied):
            self.host.retain_intent_once(self.intent)
        self.assertEqual(self.host.install.writes, [])

    def test_local_record_cannot_authenticate_as_teams(self):
        self.host.retain_intent_once(self.intent)
        team = ExactAdministrativeHost.__new__(ExactAdministrativeHost)
        team.__dict__.update(self.host.__dict__)
        with self.assertRaises((Denied, KeyError, TypeError)):
            team.read_intent()
