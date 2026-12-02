"""Bounded source-only acceptance for an inert regular-Owner Teams release profile.

This file intentionally does not install, issue, approve or promote anything.
The selected source policy stays v3.1 until a separately signed exact release.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# The installed manager is a source module, not a published Python package.
# Load it through the repository's existing tool module path, without touching
# any native Root state or invoking its command-line entrypoint.
sys.path.insert(0, str(ROOT / "tools"))
import release_manager_host_runner as manager  # noqa: E402
from jason_runtime.mobile_release_approval import read_mobile_release_policy  # noqa: E402
ACTIVE = ROOT / "config/mobile-release-approval-policy.json"
CANDIDATE = ROOT / "config/mobile-release-approval-policy-v4.1-candidate.json"


def candidate() -> dict:
    return json.loads(CANDIDATE.read_text(encoding="utf-8"))


def private_copy(tmp_path, payload: dict) -> Path:
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    path.chmod(0o600)
    return path


def test_release_policy_candidate_does_not_activate_itself(tmp_path):
    selected = json.loads(ACTIVE.read_text(encoding="utf-8"))
    assert selected["schema_version"] == "3.1"
    assert selected["policy_mode"] == "owner_reviewed"

    proposal = candidate()
    assert proposal["schema_version"] == "4.1"
    assert proposal["capability"] == "release.production.approve"
    assert proposal["owner_identity_ids"] == ["person-al"]
    assert set(proposal["allowed_risk_profiles"]) == {
        "normal", "production_control_core"
    }
    assert proposal["high_impact_review"] == {
        "owner_exact_sha_required": True,
        "signed_teams_identity_required": True,
        "independent_ccc_required": True,
        "protected_release_gates_unchanged": True,
    }
    assert (
        proposal["admin_approver_binding"]["microsoft_tenant_id"]
        == proposal["regular_requester_binding"]["microsoft_tenant_id"]
    )
    assert (
        proposal["admin_approver_binding"]["microsoft_object_id"]
        != proposal["regular_requester_binding"]["microsoft_object_id"]
    )

    native = manager._validated_mobile_release_policy(
        CANDIDATE, source_v2_required=True
    )
    runtime = read_mobile_release_policy(private_copy(tmp_path, proposal))
    assert native["schema_version"] == "4.1"
    assert native["mode"] == "admin_approver_separated"
    assert runtime.schema_version == "4.1"
    assert runtime.regular_requester_binding is not None
    assert runtime.admin_approver_binding != runtime.regular_requester_binding


@pytest.mark.parametrize("change", [
    lambda p: p.update(
        regular_requester_binding=p["admin_approver_binding"]
    ),
    lambda p: p["high_impact_review"].update(
        signed_teams_identity_required=False
    ),
    lambda p: p.update(unreviewed_owner_grant="execute"),
    lambda p: p["regular_requester_binding"].update(
        microsoft_tenant_id="00000000-0000-4000-8000-000000000000"
    ),
    lambda p: p.update(owner_identity_ids=["person-unknown"]),
])
def test_native_and_runtime_reject_unsafe_regular_owner_policy(tmp_path, change):
    proposal = candidate()
    change(proposal)
    path = private_copy(tmp_path, proposal)
    with pytest.raises((manager.ReleaseManagerError, ValueError, TypeError)):
        manager._validated_mobile_release_policy(path, source_v2_required=True)
    with pytest.raises((PermissionError, ValueError, TypeError)):
        read_mobile_release_policy(path)
