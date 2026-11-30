"""Source-only contract checks for exact signed Root JSON policy activation."""
import base64
from hashlib import sha256
import json
from pathlib import Path

import pytest

from tools import owner_objective_root_json_policy as domain
from tools.owner_objective_current_scope import ANCHOR_FILES, anchor_source_declarations

BASE = Path(__file__).resolve().parents[1]
DEST = "/etc/jason-owner-release/coordinated-readback/teams-workflow-policy-v1.json"


def encoded(raw):
    return base64.b64encode(raw).decode()


def fixture():
    disabled, enabled = b'{"enabled":false}', b'{"enabled":true}'
    meta = dict(
        schema_version="jason-universal-teams-policy-activation-review-v1",
        execution_approval_required=True,
        independent_exact_signed_owner_evidence_required=True,
        standing_authority=False,
        provider_writes_prior_to_approval_allowed=False,
        allowed_running_service_to_restart_only_if_approved="jason-runtime",
        policy=dict(destination=DEST, required_uid=0, required_gid=0,
                    required_mode="0444", internal_canary_only=True,
                    approval_authority_is_not_modified=True,
                    disabled_sha256=sha256(disabled).hexdigest(),
                    enabled_pilot_sha256=sha256(enabled).hexdigest()))
    registry = dict(schema_version="1.0", policies=[
        dict(policy_id="teams.workflow", target=DEST, consumer="jason-runtime",
             validator="teams.workflow.v1", maximum_bytes=131072,
             protected_services=["jason-mcp-pilot", "jason-teams-gateway",
                                 "jason-pmv4-ticket-core", "openbao"])])
    bundle = dict(policy_id="teams.workflow",
                  manifest_b64=encoded(json.dumps(meta).encode()),
                  disabled_b64=encoded(disabled), enabled_b64=encoded(enabled))
    return registry, bundle


def test_root_registration_is_bounded_and_independently_selected():
    registry, bundle = fixture()
    selection = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    assert selection["target"] == DEST
    assert domain.reviewed_bundle(selection, bundle).registration.consumer == "jason-runtime"
    with pytest.raises(PermissionError, match="UNREGISTERED"):
        domain.exact_registry(json.dumps(registry).encode(), "forged.policy")


@pytest.mark.parametrize("field,value", [
    ("standing_authority", True),
    ("provider_writes_prior_to_approval_allowed", True),
    ("independent_exact_signed_owner_evidence_required", False),
    ("allowed_running_service_to_restart_only_if_approved", "jason-teams-gateway"),
])
def test_reviewed_manifest_rejects_authority_or_scope_weakening(field, value):
    registry, bundle = fixture()
    entry = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    manifest = json.loads(base64.b64decode(bundle["manifest_b64"]))
    manifest[field] = value
    bundle["manifest_b64"] = encoded(json.dumps(manifest).encode())
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.reviewed_bundle(entry, bundle)


def test_manifest_exact_bytes_must_match_disabled_and_enabled():
    registry, bundle = fixture()
    entry = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    bundle["enabled_b64"] = encoded(b'{"enabled":false}')
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.reviewed_bundle(entry, bundle)


def test_unknown_keys_and_foreign_path_denied():
    registry, bundle = fixture()
    registry["policies"][0]["target"] = "policy.json"
    with pytest.raises(PermissionError, match="FIXED_ROOT_POLICY_DIRECTORY"):
        domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    registry, bundle = fixture()
    bundle["root_command"] = "id"
    with pytest.raises(PermissionError, match="EXACT_BUNDLE"):
        domain.reviewed_bundle(registry["policies"][0], bundle)


def test_source_declarations_pin_new_action_and_implementation():
    entry = (BASE / "tools/owner_objective_maintenance_anchor.py").read_bytes()
    actions, files = anchor_source_declarations(entry, ANCHOR_FILES)
    pair = (domain.ACTION, domain.SCHEMA)
    assert pair in {(x["action_id"], x["scope_schema_id"]) for x in actions}
    assert domain.IMPLEMENTATION in files
    assert domain.PRIMITIVE in files
    assert len(files) <= 64
    assert len(actions) <= 12


def test_reviewed_plan_binds_the_entire_bundle_to_unchangeable_scope():
    reg, bundle = fixture()
    row = reg["policies"][0]
    cfg = json.dumps({"policy_digest": "d" * 64}).encode()
    plan = domain.RootJsonPolicyPlan(
        source_sha="a"*40, reviewed_sha="b"*40, rollback_sha="c"*40,
        registry=row, bundle=bundle, owner_policy=b'{"owner":true}',
        native_config=cfg, observed={"services": {"jason-runtime": {"healthy": True}}})
    profile = domain.profile(plan)
    assert profile.steps[0]["arguments"]["scope_sha256"] == plan.digest
    assert profile.steps[0]["arguments"]["selection_policy_sha256"] == sha256(
        json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    bad = json.loads(json.dumps(bundle))
    bad["enabled_b64"] = encoded(b'{"enabled":false}')
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.RootJsonPolicyPlan(
            source_sha="a"*40, reviewed_sha="b"*40, rollback_sha="c"*40,
            registry=row, bundle=bad, owner_policy=b'{"owner":true}',
            native_config=cfg, observed={}).scope()
