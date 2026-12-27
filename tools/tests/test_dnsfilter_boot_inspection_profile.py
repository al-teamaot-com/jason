"""Synthetic profile material; no root registration or production invocation."""
import hashlib
import json
import unittest

from tools.dnsfilter_boot_inspection_profile import (
    ACTION_ID, CAPABILITY, COMPONENT_ID, SCOPE_SCHEMA_ID, TARGET, build_profile,
    RECOVERY_ACTION_ID, RECOVERY_CAPABILITY, RECOVERY_COMPONENT_ID, build_recovery_profile,
)
from tools.pmv4_teams_objective_admission import (
    TeamsObjectiveDenied, resolve_registered_profile,
)


def build(**overrides):
    values = dict(candidate_sha="1" * 40, rollback_sha="2" * 40,
                  policy_digest="a" * 64, measurement_sha256="b" * 64)
    values.update(overrides)
    return build_profile(**values)


class FixedInspectionProfileTests(unittest.TestCase):
    def test_material_binds_fixed_scope_and_measurement(self):
        scope, profile = build()
        expected = hashlib.sha256(json.dumps(
            scope, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, allow_nan=False).encode()).hexdigest()
        self.assertEqual(scope["target"], TARGET)
        self.assertEqual(scope["action_id"], ACTION_ID)
        self.assertEqual(scope["scope_schema_id"], SCOPE_SCHEMA_ID)
        step = profile.material()["steps"][0]
        self.assertEqual(step["capability_name"], CAPABILITY)
        self.assertEqual(step["arguments"]["scope_sha256"], expected)
        self.assertEqual(step["arguments"]["measurement_sha256"], "b" * 64)

    def test_digest_changes_when_source_changes(self):
        first_scope, first = build()
        second_scope, second = build(measurement_sha256="c" * 64)
        self.assertNotEqual(first_scope, second_scope)
        self.assertNotEqual(first.sha256, second.sha256)

    def test_invalid_digest_or_revisions_fail_closed(self):
        for bad in ("", "g" * 64, "b" * 63, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    build(measurement_sha256=bad)
        with self.assertRaises(TeamsObjectiveDenied):
            build(rollback_sha="1" * 40)
        with self.assertRaises(TeamsObjectiveDenied):
            build(policy_digest="invalid")

    def test_unregistered_profile_fails_and_exact_fixture_can_resolve(self):
        _, profile = build()
        with self.assertRaises(TeamsObjectiveDenied):
            resolve_registered_profile(
                profile.expected_steps(), profiles=(profile,),
                policy_digest="a" * 64, allowed_components=frozenset(),
            )
        actual = resolve_registered_profile(
            profile.expected_steps(), profiles=(profile,),
            policy_digest="a" * 64,
            allowed_components=frozenset({COMPONENT_ID}),
        )
        self.assertIs(actual, profile)


class FixedRecoveryProfileTests(unittest.TestCase):
    def build(self, **overrides):
        values = dict(candidate_sha='1'*40, rollback_sha='2'*40, policy_digest='a'*64,
                      native_verifier_sha256='b'*64, source_evidence_sha256='c'*64,
                      runtime_container_id='d'*64, mcp_container_id='e'*64)
        values.update(overrides)
        return build_recovery_profile(**values)

    def test_recovery_binds_exact_evidence_verifier_and_components(self):
        scope, profile = self.build()
        step = profile.expected_steps()[0]
        self.assertEqual(profile.component_id,RECOVERY_COMPONENT_ID)
        self.assertEqual(step['capability_name'],RECOVERY_CAPABILITY)
        self.assertEqual(step['arguments']['action_id'],RECOVERY_ACTION_ID)
        self.assertEqual(step['arguments']['runtime_container_id'],'d'*64)
        self.assertEqual(step['arguments']['mcp_container_id'],'e'*64)
        self.assertEqual(step['arguments']['native_verifier_sha256'],'b'*64)
        self.assertEqual(step['arguments']['source_evidence_sha256'],'c'*64)
        expected=hashlib.sha256(json.dumps(scope,sort_keys=True,separators=(',',':'),
            ensure_ascii=True,allow_nan=False).encode()).hexdigest()
        self.assertEqual(step['arguments']['scope_sha256'],expected)
        self.assertEqual(step['arguments']['manifest_sha256'],expected)

    def test_changed_bindings_cannot_use_registered_profile(self):
        _, original=self.build()
        for key in ('source_evidence_sha256','native_verifier_sha256','runtime_container_id','mcp_container_id'):
            with self.subTest(key=key):
                _, other=self.build(**{key:'f'*64})
                with self.assertRaisesRegex(TeamsObjectiveDenied,'NATIVE_PROFILE_EXACT_MATCH'):
                    resolve_registered_profile(other.expected_steps(),profiles=(original,),
                        policy_digest='a'*64,allowed_components=frozenset({RECOVERY_COMPONENT_ID}))

    def test_malformed_and_same_revision_rejected(self):
        for key in ('source_evidence_sha256','native_verifier_sha256','runtime_container_id','mcp_container_id'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.build(**{key:'invalid'})
        with self.assertRaises(TeamsObjectiveDenied):
            self.build(rollback_sha='1'*40)


if __name__ == "__main__":
    unittest.main()
