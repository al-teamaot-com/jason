"""Additive Root publisher selection for Datto, preserving existing targets."""
from __future__ import annotations

import ast
import base64
import hashlib
import json
from pathlib import Path
from unittest import TestCase

from tools import owner_objective_root_json_policy as publisher
from kernel.owner_authorization_policy import validate_policy as validate_owner
from jason_runtime.datto_owner_authority import validate_policy as validate_datto

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = json.loads((ROOT / publisher.REGISTRY).read_text())
SOURCE = json.loads((ROOT / "config/datto-owner-api-policy.json").read_text())
OWNER = validate_owner(json.loads((ROOT / "config/jason-owner-authorization-profile.json").read_text()))
ID = "aot-jason-datto-owner-api-v1"


def selected():
    return publisher.exact_registry(json.dumps(REGISTRY), ID)


def bundle(before=None, after=None):
    reg = selected()
    disabled = dict(SOURCE, enabled=False) if before is None else before
    enabled = dict(SOURCE, enabled=True) if after is None else after
    raw_disabled = json.dumps(disabled, sort_keys=True).encode()
    raw_enabled = json.dumps(enabled, sort_keys=True).encode()
    manifest = {
        "schema_version": "jason-datto-owner-api-activation-review-v1",
        "execution_approval_required": True,
        "independent_exact_signed_owner_evidence_required": True,
        "standing_authority": False,
        "provider_writes_prior_to_approval_allowed": False,
        "allowed_running_service_to_restart_only_if_approved": "jason-runtime",
        "policy": {
            "destination": reg["target"],
            "required_uid": 0, "required_gid": 0, "required_mode": "0444",
            "internal_canary_only": False,
            "approval_authority_is_not_modified": True,
            "disabled_sha256": hashlib.sha256(raw_disabled).hexdigest(),
            "enabled_sha256": hashlib.sha256(raw_enabled).hexdigest(),
        },
    }
    return {
        "policy_id": ID,
        "manifest_b64": base64.b64encode(json.dumps(manifest).encode()).decode(),
        "disabled_b64": base64.b64encode(raw_disabled).decode(),
        "enabled_b64": base64.b64encode(raw_enabled).decode(),
    }


class DattoRootPublicationTests(TestCase):
    def test_exact_target_and_existing_target_integrity(self):
        item = selected()
        self.assertEqual(item["target"],
            "/etc/jason-owner-release/coordinated-readback/datto-owner-api-policy.json")
        self.assertEqual(item["validator"], "datto.owner.api.v1")
        self.assertIn("jason-mcp-pilot", item["protected_services"])
        self.assertEqual(
            publisher.exact_registry(json.dumps(REGISTRY), "teams.workflow")["validator"],
            "teams.workflow.v1",
        )
        self.assertEqual(
            publisher.exact_registry(json.dumps(REGISTRY), "aot-jason-autotask-owner-group-v1")["validator"],
            "autotask.owner.group.v1",
        )

    def test_reviewed_disabled_enabled_pair_and_live_parser(self):
        published = publisher.reviewed_bundle(selected(), bundle())
        published.validate(schema_validator=publisher._publication_schema_validator(selected()))
        self.assertEqual(validate_datto(json.loads(published.enabled), OWNER).enabled, True)
        self.assertEqual(validate_datto(json.loads(published.disabled), OWNER).enabled, False)
        ast.parse(publisher._policy_probe_script(selected()))

    def test_denies_identity_or_policy_expansion_under_same_review(self):
        changed = dict(SOURCE, enabled=False,
                       owner_group_object_id="11111111-1111-4111-8111-111111111111")
        with self.assertRaises(PermissionError):
            publisher.reviewed_bundle(selected(), bundle(before=changed))
        changed = dict(SOURCE, enabled=True,
                       owner_group_object_id="11111111-1111-4111-8111-111111111111")
        with self.assertRaises(PermissionError):
            publisher.reviewed_bundle(selected(), bundle(after=changed)).validate(
                schema_validator=publisher._publication_schema_validator(selected())
            )

    def test_registry_cannot_redirect_new_root_policy(self):
        altered = json.loads(json.dumps(REGISTRY))
        altered["policies"][-1]["target"] = (
            "/etc/jason-owner-release/coordinated-readback/other.json"
        )
        with self.assertRaises(PermissionError):
            publisher.exact_registry(json.dumps(altered), ID)


if __name__ == "__main__":
    import unittest
    unittest.main()
