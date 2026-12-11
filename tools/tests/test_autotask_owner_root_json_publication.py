"""Exact Root-policy publisher tests; source-only, no Root, Graph or provider changes."""
import ast
import base64
import hashlib
import json
from pathlib import Path

import pytest

from tools import owner_objective_root_json_policy as publish
from jason_runtime.autotask_owner_group_policy import (
    validate_group_policy, require_group_policy,
)

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = json.loads((ROOT / publish.REGISTRY).read_text())
CONFIG = json.loads(
    (ROOT / "config/autotask-owner-group-authority.json").read_text()
)
POLICY_ID = "aot-jason-autotask-owner-group-v1"


def selected():
    return publish.exact_registry(json.dumps(REGISTRY), POLICY_ID)


def pack(*, before=None, after=None, edits=None):
    entry = selected()
    disabled = dict(CONFIG, enabled=False) if before is None else before
    enabled = dict(CONFIG, enabled=True) if after is None else after
    raw_before = json.dumps(disabled, sort_keys=True).encode()
    raw_after = json.dumps(enabled, sort_keys=True).encode()
    manifest = {
        "schema_version": "jason-autotask-owner-group-activation-review-v1",
        "execution_approval_required": True,
        "independent_exact_signed_owner_evidence_required": True,
        "standing_authority": False,
        "provider_writes_prior_to_approval_allowed": False,
        "allowed_running_service_to_restart_only_if_approved": "jason-runtime",
        "policy": {
            "destination": entry["target"],
            "required_uid": 0, "required_gid": 0, "required_mode": "0444",
            "internal_canary_only": False,
            "approval_authority_is_not_modified": True,
            "disabled_sha256": hashlib.sha256(raw_before).hexdigest(),
            "enabled_sha256": hashlib.sha256(raw_after).hexdigest(),
        },
    }
    if edits:
        for path, value in edits.items():
            container = manifest
            *prefix, last = path.split(".")
            for key in prefix:
                container = container[key]
            container[last] = value
    return {
        "policy_id": POLICY_ID,
        "manifest_b64": base64.b64encode(
            json.dumps(manifest, sort_keys=True).encode()
        ).decode(),
        "disabled_b64": base64.b64encode(raw_before).decode(),
        "enabled_b64": base64.b64encode(raw_after).decode(),
    }


def test_registration_reuses_exact_existing_root_publication():
    entry = selected()
    assert entry["consumer"] == "jason-runtime"
    assert entry["validator"] == "autotask.owner.group.v1"
    assert entry["target"].endswith("/autotask-owner-group-authority.json")
    assert "jason-mcp-pilot" in entry["protected_services"]
    assert publish.exact_registry(
        json.dumps(REGISTRY), "teams.workflow"
    )["validator"] == "teams.workflow.v1"
    assert CONFIG["owner_group_object_id"] == "214d9ad6-848c-46e4-8e9e-4e2e0a625f02"


def test_exact_signed_bundle_disabled_then_enabled_and_readback_parser():
    plan = publish.reviewed_bundle(selected(), pack())
    assert plan.disabled_sha256 != plan.enabled_sha256
    plan.validate(schema_validator=publish._publication_schema_validator(selected()))
    assert validate_group_policy(json.loads(plan.disabled)).enabled is False
    assert validate_group_policy(json.loads(plan.enabled)).enabled is True
    ast.parse(publish._policy_probe_script(selected()))


@pytest.mark.parametrize("change", [
    {"policy.approval_authority_is_not_modified": False},
    {"policy.internal_canary_only": True},
    {"policy.enabled_sha256": "0" * 64},
    {"execution_approval_required": False},
    {"standing_authority": True},
    {"allowed_running_service_to_restart_only_if_approved": "jason-mcp-pilot"},
    {"schema_version": "jason-universal-teams-policy-activation-review-v1"},
])
def test_unreviewed_release_manifest_denied(change):
    with pytest.raises(PermissionError):
        publish.reviewed_bundle(selected(), pack(edits=change))


def test_group_identity_cannot_change_between_disabled_and_enabled():
    mutated = dict(CONFIG, enabled=False, owner_group_object_id=
                   "11111111-1111-4111-8111-111111111111")
    with pytest.raises(PermissionError, match="EXACT_DISABLED_ENABLED_PAIR"):
        publish.reviewed_bundle(selected(), pack(before=mutated))


@pytest.mark.parametrize("update", [
    {"approval_required": False},
    {"provider_execution_uses_jason_service_identity": False},
    {"owner_group_name": "../unsafe"},
    {"owner_group_object_id": "not-uuid"},
    {"microsoft_tenant_id": "not-uuid"},
])
def test_invalid_group_schema_fails_closed(update):
    doc = dict(CONFIG, **update)
    with pytest.raises(PermissionError):
        publish._publication_schema_validator(selected())(doc)


def test_disabled_policy_never_grants_authority(monkeypatch):
    from jason_runtime import autotask_owner_group_policy as gp
    from kernel.owner_authorization_policy import validate_policy
    owner = validate_policy(json.loads(
        (ROOT / "config/jason-owner-authorization-profile.json").read_text()
    ))
    monkeypatch.setattr(gp, "read_group_policy", lambda: validate_group_policy(
        dict(CONFIG, enabled=False)
    ))
    with pytest.raises(PermissionError, match="OWNER_MISMATCH"):
        require_group_policy(owner)


def test_registry_tampering_does_not_create_new_root_target():
    altered = json.loads(json.dumps(REGISTRY))
    altered["policies"][1]["target"] = (
        "/etc/jason-owner-release/coordinated-readback/unreviewed.json"
    )
    with pytest.raises(PermissionError, match="EXACT_TARGET"):
        publish.exact_registry(json.dumps(altered), POLICY_ID)


def test_both_policy_probe_script_variants_are_valid_python():
    for entry in REGISTRY["policies"]:
        ast.parse(publish._policy_probe_script(entry))


def test_existing_teams_root_json_manifest_contract_preserved():
    entry = publish.exact_registry(json.dumps(REGISTRY), "teams.workflow")
    before = {"schema_version": "1.0", "enabled": False}
    after = dict(before, enabled=True)
    raw_before = json.dumps(before).encode()
    raw_after = json.dumps(after).encode()
    manifest = {
        "schema_version": "jason-universal-teams-policy-activation-review-v1",
        "execution_approval_required": True,
        "independent_exact_signed_owner_evidence_required": True,
        "standing_authority": False,
        "provider_writes_prior_to_approval_allowed": False,
        "allowed_running_service_to_restart_only_if_approved": "jason-runtime",
        "policy": {
            "destination": entry["target"], "required_uid": 0,
            "required_gid": 0, "required_mode": "0444",
            "internal_canary_only": True,
            "approval_authority_is_not_modified": True,
            "disabled_sha256": hashlib.sha256(raw_before).hexdigest(),
            "enabled_pilot_sha256": hashlib.sha256(raw_after).hexdigest(),
        },
    }
    review = publish.reviewed_bundle(entry, {
        "policy_id": "teams.workflow",
        "manifest_b64": base64.b64encode(json.dumps(manifest).encode()).decode(),
        "disabled_b64": base64.b64encode(raw_before).decode(),
        "enabled_b64": base64.b64encode(raw_after).decode(),
    })
    assert review.registration.policy_id == "teams.workflow"
    from jason_runtime.native_objective_issuance import _root_policy_material
    selected, digest = _root_policy_material({
        "policy_id": "teams.workflow",
        "manifest_b64": base64.b64encode(json.dumps(manifest).encode()).decode(),
        "disabled_b64": base64.b64encode(raw_before).decode(),
        "enabled_b64": base64.b64encode(raw_after).decode(),
    })
    assert selected["policy_id"] == "teams.workflow"
    assert len(digest) == 64


def test_existing_native_issuer_accepts_exact_group_review_bundle():
    from jason_runtime.native_objective_issuance import _root_policy_material
    bundle = pack()
    selected, digest = _root_policy_material(bundle)
    assert selected == bundle
    assert len(digest) == 64
    with pytest.raises(PermissionError, match="bounded reviewed manifest"):
        _root_policy_material(pack(edits={"policy.enabled_sha256": "0" * 64}))


def test_native_issuer_rejects_wrong_checksum_profile():
    from jason_runtime.native_objective_issuance import _root_policy_material
    malformed = pack(edits={"schema_version": "unreviewed-v1"})
    with pytest.raises(PermissionError, match="bounded reviewed manifest"):
        _root_policy_material(malformed)
