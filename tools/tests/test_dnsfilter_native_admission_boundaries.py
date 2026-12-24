"""Synthetic integration boundaries; no Root or production enrollment."""
import unittest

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


if __name__ == "__main__":
    unittest.main()
