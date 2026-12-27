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
_HEX64 = re.compile(r"[0-9a-f]{64}")

RECOVERY_COMPONENT_ID = "dnsfilter-identity-recovery"
RECOVERY_CAPABILITY = "identity.dnsfilter.recover"
RECOVERY_ACTION_ID = "RECOVER-EXACT-DNSFILTER-IDENTITY"
RECOVERY_SCOPE_SCHEMA_ID = "dnsfilter-identity-recovery-v1"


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


def build_recovery_profile(*, candidate_sha, rollback_sha, policy_digest,
                           native_verifier_sha256, source_evidence_sha256,
                           runtime_container_id, mcp_container_id):
    """Construct one exact recovery profile; it grants no registration or authority."""
    bindings = {"native_verifier_sha256": native_verifier_sha256,
                "source_evidence_sha256": source_evidence_sha256,
                "runtime_container_id": runtime_container_id,
                "mcp_container_id": mcp_container_id}
    if any(type(value) is not str or not _HEX64.fullmatch(value) for value in bindings.values()):
        raise ValueError("recovery evidence or component identity invalid")
    scope = {"action_id": RECOVERY_ACTION_ID, "scope_schema_id": RECOVERY_SCOPE_SCHEMA_ID,
             "provider": "dnsfilter.readonly", "candidate_sha": candidate_sha,
             "rollback_sha": rollback_sha, **bindings,
             "effects": "one-identity-two-component-refresh-conditional-rollback",
             "old_revocation": "only-after-independent-verification"}
    encoded = json.dumps(scope, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode()
    digest = sha256(encoded).hexdigest()
    profile = ReviewedNativeProfile(
        component_id=RECOVERY_COMPONENT_ID, policy_digest=policy_digest,
        title="Recover the exact DNSFilter identity",
        impact="Create one replacement and refresh the two specified components; conditionally restore on failure.",
        exclusions="No provider API key rotation, unrelated targets, or early prior-identity revocation.",
        steps=({"capability_name": RECOVERY_CAPABILITY, "capability_version": "1.0.0",
                "arguments": {"component_id": RECOVERY_COMPONENT_ID, "candidate_sha": candidate_sha,
                    "rollback_sha": rollback_sha, "scope_sha256": digest, "manifest_sha256": digest,
                    "action_id": RECOVERY_ACTION_ID, "scope_schema_id": RECOVERY_SCOPE_SCHEMA_ID,
                    **bindings}},), maximum_lifetime_seconds=900)
    profile.material()
    return scope, profile
