"""Synthetic message binding tests, never actual Microsoft or Root authentication."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from test_owner_objective_admin_admission_contract import sample_scope
from tools.owner_objective_admin_admission_contract import Denied, Intent, canonical
from tools.owner_objective_admin_teams_handoff import (
    AdministrativeReadback, TeamsScope, validate_authenticated_admin_readback,
    retained_readback_material, verify_retained_readback_material,
)


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.packet = sample_scope()
        self.scope = TeamsScope(self.packet, self.packet.tenant,
                                "fixture-review-conversation", "fixture-admin", 1, 100)
        self.msg = AdministrativeReadback(self.packet.tenant,
            self.scope.conversation_id, self.scope.designated_local_admin,
            "fixture-message", self.packet.owner_oid, None,
            self.scope.decision_text, "1970-01-01T00:00:10Z", None, None, 20)

    def verify(self, msg=None, scope=None, now=25):
        return validate_authenticated_admin_readback(scope or self.scope,
                                                     msg or self.msg, now=now)

    def test_exact_message(self):
        proof = self.verify()
        self.assertEqual(proof.scope_sha256, self.packet.fingerprint)
        self.assertEqual(proof.message_id, self.msg.message_id)
        self.assertEqual(proof.owner_oid, self.packet.owner_oid)
        self.assertEqual(proof.issued, 10)
        self.assertEqual(proof.expires, 100)

    def test_wrong_owner_including_historical_admin_rejected(self):
        with self.assertRaises(Denied): self.verify(replace(self.msg, author_oid="fixture-legacy-admin"))

    def test_wrong_tenant_conversation_or_administrator(self):
        for msg in (replace(self.msg, tenant="foreign"),
                    replace(self.msg, conversation_id="foreign"),
                    replace(self.msg, observed_by_local_admin="foreign")):
            with self.assertRaises(Denied): self.verify(msg)

    def test_wrong_packet_generic_approval_and_bot_rejected(self):
        for msg in (replace(self.msg, exact_text="Approved"),
                    replace(self.msg, exact_text="APPROVE EXACT ONE-USE ADMINISTRATIVE ADMISSION "+"0"*64),
                    replace(self.msg, author_application_id="fixture-bot")):
            with self.assertRaises(Denied): self.verify(msg)

    def test_no_message_id_or_edited_or_deleted(self):
        for msg in (replace(self.msg, message_id=""), replace(self.msg, edited_at="1970-01-01T00:00:11Z"),
                    replace(self.msg, deleted_at="1970-01-01T00:00:12Z")):
            with self.assertRaises(Denied): self.verify(msg)

    def test_freshness_expiry_order_and_future_observation(self):
        for msg, scope, now in ((self.msg, self.scope, 100),
                (replace(self.msg, observed_at=26), self.scope, 25),
                (replace(self.msg, observed_at=9), self.scope, 25),
                (self.msg, replace(self.scope, decision_opened_at=11), 25)):
            with self.assertRaises(Denied): self.verify(msg, scope, now)

    def test_original_message_cannot_extend_expired_handoff(self):
        self.assertEqual(self.verify(now=25).expires, 100)
        extended = replace(self.scope, decision_expires_at=1000)
        self.assertNotEqual(extended.decision_fingerprint, self.scope.decision_fingerprint)
        with self.assertRaises(Denied): self.verify(self.msg, extended, now=200)

    def test_original_message_cannot_change_opening_or_channel_or_operator(self):
        for changed in (replace(self.scope, decision_opened_at=2),
                        replace(self.scope, conversation_id="other"),
                        replace(self.scope, designated_local_admin="other")):
            self.assertNotEqual(changed.decision_fingerprint, self.scope.decision_fingerprint)
            evidence = replace(self.msg, conversation_id=changed.conversation_id,
                               observed_by_local_admin=changed.designated_local_admin)
            with self.assertRaises(Denied): self.verify(evidence, changed)

    def test_exact_provider_message_identity_changes_audit_binding(self):
        self.assertNotEqual(self.verify().evidence_sha256,
                            self.verify(replace(self.msg, message_id="other-fixture-message")).evidence_sha256)

    def original_material(self):
        intent = Intent(self.packet.fingerprint, self.verify(), 25)
        return intent, retained_readback_material(self.scope, self.msg, intent)

    def test_cold_recovery_retains_original_message_and_scope_not_new_approval(self):
        intent, raw = self.original_material()
        # Disposable bytes only; this is not an authenticated Root ledger.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture-original"
            path.write_bytes(raw)
            self.assertEqual(verify_retained_readback_material(self.scope, intent, path.read_bytes()),
                             intent.decision)
        # Recovery uses the original consumption time, not a renewed decision.
        with self.assertRaises(Denied): self.verify(now=1000)
        body = json.loads(raw)
        self.assertEqual(body["packet"]["before_pins"].encode(), self.packet.before_pins)
        self.assertEqual(body["packet"]["after_pins"].encode(), self.packet.after_pins)
        self.assertEqual(body["original_readback"]["message_id"], self.msg.message_id)
        self.assertEqual(body["authority_kind"], "independent_administrative_teams_readback")

    def test_retained_material_rejects_replacement_and_edit(self):
        intent, raw = self.original_material()
        for field, value in (("message_id", "other-message"),
                             ("edited_at", "1970-01-01T00:00:11Z"),
                             ("exact_text", "Approved"),
                             ("observed_at", 21)):
            with self.subTest(field=field):
                body = json.loads(raw)
                body["original_readback"][field] = value
                with self.assertRaises(Denied):
                    verify_retained_readback_material(self.scope, intent, canonical(body))

    def test_retained_material_rejects_scope_handoff_and_consumption_changes(self):
        intent, raw = self.original_material()
        for field, key, value in (
            ("packet", "after_pins", "{}"),
            ("handoff", "decision_expires_at", 1000),
            ("handoff", "designated_local_admin", "different"),
            ("original_intent", "consumed_at", 26),
            ("original_intent", "scope_sha256", "0"*64),
        ):
            with self.subTest(field=field, key=key):
                body = json.loads(raw)
                body[field][key] = value
                with self.assertRaises(Denied):
                    verify_retained_readback_material(self.scope, intent, canonical(body))
        with self.assertRaises(Denied):
            verify_retained_readback_material(
                replace(self.scope, decision_expires_at=1000), intent, raw)
        with self.assertRaises(Denied):
            verify_retained_readback_material(self.scope, replace(intent, consumed_at=100), raw)
        with self.assertRaises(Denied):
            retained_readback_material(self.scope, self.msg, replace(intent, consumed_at=True))

    def test_retained_material_rejects_noncanonical_unknown_and_native_record(self):
        intent, raw = self.original_material()
        for altered in (raw + b"\n", b"[]", b"{}", b'{"original_readback":[]}',
                        b'{"original_readback":{"unrecognized_field":true}}',
                        b"x"*1_000_001):
            with self.assertRaises(Denied):
                verify_retained_readback_material(self.scope, intent, altered)
        body = json.loads(raw)
        body["authority_kind"] = "verified_original_teams_plan"
        with self.assertRaises(Denied):
            verify_retained_readback_material(self.scope, intent, canonical(body))
        body = json.loads(raw)
        body["approval_override"] = True
        with self.assertRaises(Denied):
            verify_retained_readback_material(self.scope, intent, canonical(body))


if __name__ == "__main__":
    unittest.main()
