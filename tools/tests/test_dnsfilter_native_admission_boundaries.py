"""Synthetic integration boundaries; no Root or production enrollment."""
import unittest
from copy import deepcopy

from tools.dnsfilter_boot_inspection_profile import (
    LIFECYCLE_COMPONENT, build_lifecycle_metadata_profile,
)

from tools.pmv4_teams_objective_admission import (
    ReviewedNativeProfile,
    TeamsObjectiveDenied,
    resolve_registered_profile,
)


def profile(capability, candidate="1" * 40, rollback="2" * 40):
    return ReviewedNativeProfile(
        component_id="coordinated-release",
        policy_digest="a" * 64,
        title="Synthetic fixture",
        impact="No effects",
        exclusions="No production",
        steps=({
            "capability_name": capability,
            "capability_version": "1.0.0",
            "arguments": {
                "component_id": "coordinated-release",
                "candidate_sha": candidate,
                "rollback_sha": rollback,
                "scope_sha256": "b" * 64,
                "manifest_sha256": "c" * 64,
            },
        },),
    )


class InspectionAdmissionBoundaries(unittest.TestCase):
    def test_same_revision_inspection_is_not_a_current_exception(self):
        with self.assertRaisesRegex(TeamsObjectiveDenied, "NATIVE_PROFILE_ARTIFACTS"):
            profile("host.inspection.boot.read", rollback="1" * 40).material()

    def test_unregistered_inspection_cannot_select_release_profile(self):
        registered = profile("release.production.native.promote")
        inspection = profile("host.inspection.boot.read")
        with self.assertRaisesRegex(TeamsObjectiveDenied, "NATIVE_PROFILE_EXACT_MATCH"):
            resolve_registered_profile(
                inspection.expected_steps(),
                profiles=(registered,),
                policy_digest="a" * 64,
                allowed_components=frozenset({"coordinated-release"}),
            )

    def test_existing_exact_registered_profile_still_resolves(self):
        registered = profile("release.production.native.promote")
        result = resolve_registered_profile(
            registered.expected_steps(),
            profiles=(registered,),
            policy_digest="a" * 64,
            allowed_components=frozenset({"coordinated-release"}),
        )
        self.assertIs(result, registered)

    def test_registered_inspection_cannot_authorize_identity_recovery(self):
        inspection = profile("host.inspection.boot.read")
        recovery = profile("provider.identity.rotate")  # Synthetic contract only.
        with self.assertRaisesRegex(TeamsObjectiveDenied, "NATIVE_PROFILE_EXACT_MATCH"):
            resolve_registered_profile(
                recovery.expected_steps(), profiles=(inspection,),
                policy_digest="a" * 64,
                allowed_components=frozenset({"coordinated-release"}),
            )

    def test_registered_inspection_rejects_changed_artifact_or_scope(self):
        inspection = profile("host.inspection.boot.read")
        for key in ("candidate_sha", "rollback_sha", "scope_sha256", "manifest_sha256"):
            with self.subTest(key=key):
                steps = deepcopy(inspection.expected_steps())
                steps[0]["arguments"][key] = "f" * len(steps[0]["arguments"][key])
                with self.assertRaisesRegex(TeamsObjectiveDenied, "NATIVE_PROFILE_EXACT_MATCH"):
                    resolve_registered_profile(
                        steps, profiles=(inspection,), policy_digest="a" * 64,
                        allowed_components=frozenset({"coordinated-release"}),
                    )

    def test_lifecycle_scope_rejects_altered_inspector_or_operation(self):
        _, inspection = build_lifecycle_metadata_profile(
            candidate_sha="1" * 40, rollback_sha="2" * 40,
            policy_digest="a" * 64, measurement_sha256="b" * 64,
        )
        for key, replacement in (("measurement_sha256", "c" * 64),
                                 ("action_id", "ROTATE-IDENTITY"),
                                 ("scope_schema_id", "other")):
            with self.subTest(key=key):
                steps = deepcopy(inspection.expected_steps())
                steps[0]["arguments"][key] = replacement
                with self.assertRaises(TeamsObjectiveDenied):
                    resolve_registered_profile(steps, profiles=(inspection,),
                        policy_digest="a" * 64, allowed_components=frozenset({LIFECYCLE_COMPONENT}))

    def test_lifecycle_inspection_does_not_authorize_rotation(self):
        _, inspection = build_lifecycle_metadata_profile(
            candidate_sha="1" * 40, rollback_sha="2" * 40,
            policy_digest="a" * 64, measurement_sha256="b" * 64,
        )
        steps = deepcopy(inspection.expected_steps())
        steps[0]["capability_name"] = "provider.identity.rotate"
        with self.assertRaises(TeamsObjectiveDenied):
            resolve_registered_profile(steps, profiles=(inspection,),
                policy_digest="a" * 64, allowed_components=frozenset({LIFECYCLE_COMPONENT}))


if __name__ == "__main__":
    unittest.main()
