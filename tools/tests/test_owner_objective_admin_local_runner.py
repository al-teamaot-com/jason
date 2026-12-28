"""Pure fixture checks only; never invoke the actual Root entrypoint."""
from dataclasses import asdict, replace
import json
import unittest
from unittest.mock import patch

from test_owner_objective_admin_admission_contract import sample_scope
from tools.owner_objective_admin_admission_contract import Denied, Intent
from tools.owner_objective_admin_teams_handoff import (
    AdministrativeReadback, retained_readback_material, validate_authenticated_admin_readback,
)
from tools.owner_objective_admin_local_runner import (
    build_fresh_scope, restore_original_scope, OWNER_CHAT, LOCAL_ADMIN, MAX_WINDOW,
)


class LocalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.packet = sample_scope()
        self.summary = {"status": "read_only_live_review", "authority_created": False,
                        "execution_eligible": False, "administrative_scope_sha256": self.packet.fingerprint}
        p = patch("tools.owner_objective_admin_local_runner.EXPECTED_SCOPE", self.packet.fingerprint)
        p.start(); self.addCleanup(p.stop)

    def test_fresh_packet_only_exact_observed_scope(self):
        scope = build_fresh_scope(self.summary, asdict(self.packet), 10)
        self.assertEqual((scope.conversation_id, scope.designated_local_admin), (OWNER_CHAT, LOCAL_ADMIN))
        self.assertEqual(scope.decision_expires_at - scope.decision_opened_at, MAX_WINDOW)
        with self.assertRaises(Denied):
            build_fresh_scope(dict(self.summary, administrative_scope_sha256="0"*64), asdict(self.packet), 10)
        with self.assertRaises(Denied):
            build_fresh_scope(dict(self.summary, authority_created=True), asdict(self.packet), 10)

    def test_original_recovery_scope_does_not_reissue_approval(self):
        teams = build_fresh_scope(self.summary, asdict(self.packet), 1)
        msg = AdministrativeReadback(self.packet.tenant, OWNER_CHAT, LOCAL_ADMIN, "fixture-message",
            self.packet.owner_oid, None, teams.decision_text, "1970-01-01T00:00:10Z", None, None, 20)
        decision = validate_authenticated_admin_readback(teams, msg, now=25)
        intent = Intent(self.packet.fingerprint, decision, 25)
        raw = retained_readback_material(teams, msg, intent)
        row = json.loads(raw)
        self.assertEqual(restore_original_scope(row), teams)
        for field, change in (("conversation_id", "wrong"), ("designated_local_admin", "wrong"),
                              ("decision_expires_at", 99999), ("handoff_sha256", "0"*64)):
            changed = json.loads(raw); changed["handoff"][field] = change
            with self.subTest(field=field), self.assertRaises(Denied): restore_original_scope(changed)


if __name__ == "__main__":
    unittest.main()


class LocalScopeRunnerTests(LocalRunnerTests):
    def setUp(self):
        super().setUp()
        from dataclasses import replace
        from tools import owner_objective_admin_live_review as review
        self.packet = replace(self.packet, reviewed_sha=self.packet.source_sha)
        self.summary.update(administrative_scope_sha256=self.packet.fingerprint,
                            source_sha=self.packet.source_sha, reviewed_sha=self.packet.reviewed_sha)
        p = patch.multiple(review, BASE=json.loads(self.packet.before_pins)["source_sha"],
                           BEFORE_HASH=review.digest(self.packet.before_pins),
                           BOOT_HASH=self.packet.bootstrap_sha256,
                           OBSERVER_MAP=self.packet.observer_map_sha256,
                           FINAL_MAP=self.packet.final_map_sha256)
        p.start(); self.addCleanup(p.stop)
        p = patch("tools.owner_objective_admin_local_runner.EXPECTED_SCOPE", self.packet.fingerprint)
        p.start(); self.addCleanup(p.stop)

    def test_local_scope_binds_exact_observation_without_a_teams_message(self):
        from dataclasses import asdict
        from tools.owner_objective_admin_local_runner import build_fresh_local_scope
        local = build_fresh_local_scope(self.summary, asdict(self.packet), 10)
        self.assertEqual(local.designated_local_admin, LOCAL_ADMIN)
        self.assertEqual(local.packet.fingerprint, self.packet.fingerprint)
        self.assertFalse(hasattr(local, "conversation_id"))
        self.assertEqual(local.decision_expires_at - local.decision_opened_at, MAX_WINDOW)
        with self.assertRaises(Denied):
            build_fresh_local_scope(dict(self.summary, source_sha="a"*40), asdict(self.packet), 10)
        with self.assertRaises(Denied):
            build_fresh_local_scope(dict(self.summary, administrative_scope_sha256="0"*64),
                                    asdict(self.packet), 10)
        with self.assertRaises(Denied):
            build_fresh_local_scope(dict(self.summary, authority_created=True), asdict(self.packet), 10)

    def test_local_recovery_refuses_teams_or_changed_scope(self):
        from tools.owner_objective_admin_local_runner import build_fresh_local_scope, restore_local_scope
        from tools.owner_objective_admin_local_transport import LOCAL_AUTHORITY_KIND
        local = build_fresh_local_scope(self.summary, asdict(self.packet), 10)
        packet = asdict(local.packet)
        for name in ("before_pins", "after_pins"): packet[name] = packet[name].decode("utf-8")
        row = {"authority_kind": LOCAL_AUTHORITY_KIND, "record_version": 1, "packet": packet,
               "local_scope": {"designated_local_admin": LOCAL_ADMIN, "decision_opened_at": 10,
                               "decision_expires_at": 10 + MAX_WINDOW}}
        self.assertEqual(restore_local_scope(row), local)
        with self.assertRaises(Denied):
            restore_local_scope(dict(row, authority_kind="independent_administrative_teams_readback"))
        with self.assertRaises(Denied):
            restore_local_scope(dict(row, local_scope=dict(row["local_scope"], designated_local_admin="other")))
