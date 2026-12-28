"""Synthetic profile material; no root registration or production invocation."""
import hashlib
import json
import unittest

from tools.dnsfilter_boot_inspection_profile import (
    ACTION_ID, CAPABILITY, COMPONENT_ID, SCOPE_SCHEMA_ID, TARGET, build_profile,
    LIFECYCLE_ACTION, LIFECYCLE_CAPABILITY, LIFECYCLE_COMPONENT,
    LIFECYCLE_SCHEMA, LIFECYCLE_TARGET, build_lifecycle_metadata_profile,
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

    def test_lifecycle_profile_binds_fixed_metadata_scope(self):
        scope, profile = build_lifecycle_metadata_profile(
            candidate_sha="1" * 40, rollback_sha="2" * 40,
            policy_digest="a" * 64, measurement_sha256="b" * 64,
        )
        self.assertEqual(scope["target"], LIFECYCLE_TARGET)
        self.assertEqual(scope["action_id"], LIFECYCLE_ACTION)
        self.assertEqual(scope["scope_schema_id"], LIFECYCLE_SCHEMA)
        expected = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()).hexdigest()
        step = profile.material()["steps"][0]
        self.assertEqual(step["capability_name"], LIFECYCLE_CAPABILITY)
        self.assertEqual(step["arguments"]["scope_sha256"], expected)
        with self.assertRaises(TeamsObjectiveDenied):
            resolve_registered_profile(profile.expected_steps(), profiles=(profile,), policy_digest="a" * 64, allowed_components=frozenset())
        actual = resolve_registered_profile(profile.expected_steps(), profiles=(profile,), policy_digest="a" * 64, allowed_components=frozenset({LIFECYCLE_COMPONENT}))
        self.assertIs(actual, profile)

    def test_lifecycle_profile_rejects_invalid_inputs(self):
        for bad in ("", "z" * 64, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_lifecycle_metadata_profile(candidate_sha="1" * 40, rollback_sha="2" * 40, policy_digest="a" * 64, measurement_sha256=bad)
        with self.assertRaises(TeamsObjectiveDenied):
            build_lifecycle_metadata_profile(candidate_sha="1" * 40, rollback_sha="1" * 40, policy_digest="a" * 64, measurement_sha256="b" * 64)

    def test_lifecycle_profile_cannot_reuse_boot_authority(self):
        _, boot = build()
        _, lifecycle = build_lifecycle_metadata_profile(
            candidate_sha="1" * 40, rollback_sha="2" * 40,
            policy_digest="a" * 64, measurement_sha256="b" * 64,
        )
        with self.assertRaises(TeamsObjectiveDenied):
            resolve_registered_profile(lifecycle.expected_steps(), profiles=(boot,),
                policy_digest="a" * 64, allowed_components=frozenset({COMPONENT_ID}))


if __name__ == "__main__":
    unittest.main()
