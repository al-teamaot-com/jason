"""Fixture-only local audit checks; no actual Teams login or Root execution."""
from dataclasses import replace
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_owner_objective_admin_admission_contract import sample_scope
from tools.owner_objective_admin_admission_contract import Denied, Intent
from tools.owner_objective_admin_teams_handoff import (
    AdministrativeReadback, TeamsScope, validate_authenticated_admin_readback,
    retained_readback_material, verify_retained_readback_material,
)
from tools.owner_objective_admin_local_transport import (
    ATTESTATION, _actual_session, validate_session_evidence,
)


class LocalTransportTests(unittest.TestCase):
    def setUp(self):
        packet = sample_scope()
        self.scope = TeamsScope(packet, packet.tenant, "fixture-chat", "fixture-admin", 1, 100)
        self.readback = AdministrativeReadback(packet.tenant, "fixture-chat", "fixture-admin",
            "fixture-message", packet.owner_oid, None, self.scope.decision_text,
            "1970-01-01T00:00:10Z", None, None, 20, 1000, 41, "/dev/tty", ATTESTATION)
        p = patch("tools.owner_objective_admin_local_transport.pwd.getpwnam",
                  return_value=SimpleNamespace(pw_name="fixture-admin", pw_uid=1000))
        p.start(); self.addCleanup(p.stop)

    def test_attested_fields_bound_to_exact_decision_and_retained(self):
        self.assertEqual(validate_session_evidence(self.scope, self.readback), self.readback)
        proof = validate_authenticated_admin_readback(self.scope, self.readback, now=25)
        intent = Intent(self.scope.packet.fingerprint, proof, 25)
        raw = retained_readback_material(self.scope, self.readback, intent)
        self.assertEqual(verify_retained_readback_material(self.scope, intent, raw), proof)
        changed = replace(self.readback, local_audit_session=42)
        self.assertNotEqual(validate_authenticated_admin_readback(self.scope, changed, now=25), proof)
        with self.assertRaises(Denied): retained_readback_material(self.scope, changed, intent)

    def test_denies_missing_wrong_or_unset_audit_identity(self):
        for change in ({"local_uid": None}, {"local_uid": 0}, {"local_uid": 2000},
                       {"local_audit_session": None}, {"local_audit_session": 4294967295},
                       {"local_terminal": "stdin"}, {"direct_readback_attestation": "Approved"}):
            with self.subTest(change=change), self.assertRaises(Denied):
                validate_session_evidence(self.scope, replace(self.readback, **change))

    def test_kernel_session_and_foreground_terminal_not_environment(self):
        prefix = "tools.owner_objective_admin_local_transport."
        with patch(prefix+"os.geteuid", return_value=0), \
             patch(prefix+"sys.flags", SimpleNamespace(isolated=True)), \
             patch(prefix+"sys.dont_write_bytecode", True), \
             patch(prefix+"_audit_number", side_effect=[1000, 41]), \
             patch(prefix+"os.fstat", return_value=SimpleNamespace(st_mode=stat.S_IFCHR)), \
             patch(prefix+"os.isatty", return_value=True), \
             patch(prefix+"os.tcgetpgrp", return_value=12), \
             patch(prefix+"os.getpgrp", return_value=12):
            self.assertEqual(_actual_session(self.scope, 9), (1000, 41))

    def test_nonroot_or_wrong_audit_session_denied(self):
        prefix = "tools.owner_objective_admin_local_transport."
        with patch(prefix+"os.geteuid", return_value=1000), self.assertRaises(Denied):
            _actual_session(self.scope, 9)
        with patch(prefix+"os.geteuid", return_value=0), \
             patch(prefix+"sys.flags", SimpleNamespace(isolated=True)), \
             patch(prefix+"sys.dont_write_bytecode", True), \
             patch(prefix+"_audit_number", side_effect=[2000, 41]), self.assertRaises(Denied):
            _actual_session(self.scope, 9)


if __name__ == "__main__":
    unittest.main()
