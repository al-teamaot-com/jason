"""Review-only profile material for one fixed boot-controller observation.

No root caller, registration, receipt, installation or operational authority is
provided here. All inputs must eventually come from independently verified
Root-custodied release state, never directly from a requester.
"""

from hashlib import sha256
import json
import re

from tools.pmv4_teams_objective_admission import ReviewedNativeProfile

COMPONENT_ID = "boot-integrity-inspection"
CAPABILITY = "host.inspection.boot.read"
ACTION_ID = "INSPECT-EXACT-BOOT-CONTROLLER"
SCOPE_SCHEMA_ID = "boot-controller-inspection-v1"
TARGET = "/usr/local/sbin/jason-boot-recovery"
_HEX64 = re.compile(r"[0-9a-f]{64}\\Z")


def build_profile(*, candidate_sha, rollback_sha, policy_digest, measurement_sha256):
    """Prepare material only; the existing registry must independently admit it."""
    if type(measurement_sha256) is not str or not _HEX64.fullmatch(measurement_sha256):
        raise ValueError("measurement source digest invalid")

    scope = {
        "action_id": ACTION_ID,
        "scope_schema_id": SCOPE_SCHEMA_ID,
        "target": TARGET,
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "measurement_sha256": measurement_sha256,
    }
    encoded = json.dumps(scope, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode()
    digest = sha256(encoded).hexdigest()
    profile = ReviewedNativeProfile(
        component_id=COMPONENT_ID,
        policy_digest=policy_digest,
        title="Inspect exact boot controller",
        impact="Read fixed controller metadata and digest only.",
        exclusions="No credential reads, changes, restarts, or release authority.",
        steps=({
            "capability_name": CAPABILITY,
            "capability_version": "1.0.0",
            "arguments": {
                "component_id": COMPONENT_ID,
                "candidate_sha": candidate_sha,
                "rollback_sha": rollback_sha,
                "scope_sha256": digest,
                "manifest_sha256": digest,
                "action_id": ACTION_ID,
                "scope_schema_id": SCOPE_SCHEMA_ID,
                "measurement_sha256": measurement_sha256,
            },
        },),
    )
    profile.material()  # Existing schema, hash and distinct revision checks.
    return scope, profile
