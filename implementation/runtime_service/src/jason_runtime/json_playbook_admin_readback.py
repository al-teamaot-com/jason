"""Actual consumer proof for the existing signed JSON administration workflow."""
from __future__ import annotations

import hashlib
import json

from .authority_grant_readback import build_enrollment_readback
from .json_playbook_admin import CAPABILITY, SELECTION_POLICY_PATH, load_installed_policy


def build_json_admin_readback(*, policy, workflow, capabilities, handler,
                             selection_path, selection_loader,
                             registry_path=None, promotion_db=None,
                             policy_loader=load_installed_policy):
    enrollment = build_enrollment_readback(policy=policy, workflow=workflow,
        capabilities=capabilities, handler=handler, policy_loader=policy_loader,
        actions=(CAPABILITY,))
    enabled = policy is not None and policy.enabled
    effective_path = str(selection_path) if selection_path is not None else None
    # Capture the configured instances at composition time. A probe cannot
    # substitute environment variables or construct a different application.
    if workflow is not None:
        registry_path = workflow.invoker.registry.path if registry_path is None else registry_path
        promotion_db = workflow.invoker.autonomy_store.path if promotion_db is None else promotion_db
    actual_registry = str(registry_path) if registry_path is not None else None
    actual_promotions = str(promotion_db) if promotion_db is not None else None
    if workflow is not None:
        if (str(workflow.invoker.registry.path) != actual_registry
                or str(workflow.invoker.autonomy_store.path) != actual_promotions):
            raise ValueError("JSON administration store settings and instances differ")

    def readback():
        result = dict(enrollment())
        result.update(effective_selection_path=effective_path,
            required_selection_path=str(SELECTION_POLICY_PATH),
            selection_status="unavailable",
            selection_bindings_sha256=None,
            registry_path=actual_registry, promotion_db=actual_promotions)
        try:
            if workflow is not None and (str(workflow.invoker.registry.path) != actual_registry
                    or str(workflow.invoker.autonomy_store.path) != actual_promotions):
                raise PermissionError("the actual JSON administration stores changed")
            if effective_path != str(SELECTION_POLICY_PATH):
                result["selection_status"] = "not_loaded"
                raise PermissionError("the fixed Root selection is not loaded by this consumer")
            entries = selection_loader()
            bindings = [{"playbook_id": row.selection.playbook_id,
                "version": row.selection.version, "fingerprint": row.selection.fingerprint,
                "client_id": row.selection.client_id, "target_id": row.selection.target_id,
                "allowed_read_capabilities": sorted(row.selection.allowed_read_capabilities),
                "enabled": row.enabled, "selector_context": dict(row.selector_context)}
                for row in entries]
            bindings.sort(key=lambda row: (row["playbook_id"], row["client_id"], row["target_id"]))
            raw = json.dumps(bindings, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            result["selection_bindings_sha256"] = hashlib.sha256(raw).hexdigest()
            result["selection_status"] = "ready"
        except (PermissionError, ValueError, TypeError, LookupError, AttributeError, OSError, RuntimeError):
            if enabled:
                result["status"] = "drifted"
                result["workflow_ready"] = False
        return result

    return readback
