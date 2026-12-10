"""Pure exact activation delta for current shared native Teams approval.

This module does not install, grant, approve or execute anything.
"""
from copy import deepcopy
from hashlib import sha256
import re
import ast
from pathlib import PurePosixPath

OWNER = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
SERVICE = "jason-autonomy-worker"
TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
CAPABILITIES = {
    "coordinated-release": "release.production.native.promote",
    "coordinated-controller": "release.controller.maintenance.upgrade",
    "approval-infrastructure": "release.approval.maintenance.refresh",
}
ROUTE = "native-owner-objectives"
UNITS = ("jason-owner-objective-executor.service", "jason-owner-objective-executor.path")


def selected(operations):
    if (not isinstance(operations, (tuple, list)) or not operations
            or len(set(operations)) != len(operations)
            or not set(operations) <= CAPABILITIES.keys()):
        raise PermissionError("exact supported native operations required")
    return tuple(CAPABILITIES[name] for name in sorted(operations))


def desired_approval_policy(before, operations):
    capabilities = selected(operations)
    after = deepcopy(before)
    if before["schema_version"] != "2.0" or before["enabled"] is not True:
        raise PermissionError("current registry approval policy required")
    org = after["organizations"]["aot"]
    service = org["service_requesters"][SERVICE]
    if (org["class_roles"]["owner"] != ["owner"] or org["role_members"]["owner"] != [OWNER]
            or org["max_risk"] != 2 or org["production_allowed"] is not True
            or org["request_retention_allowed"] is not True
            or service["microsoft_tenant_id"] != TENANT or service["client_ids"] != [None]
            or ROUTE in service["route_ids"] or OWNER in org["disabled_principals"]
            or SERVICE in org["disabled_principals"]
            or any(r["id"] == ROUTE or "critical" in r["risk_levels"] for r in org["routes"])):
        raise PermissionError("existing Owner/workload/risk boundary changed")
    org["max_risk"] = 3
    org["routes"].append({
        "id": ROUTE, "approval_classes": ["owner"], "risk_levels": ["critical"],
        "data_classifications": ["internal"], "permission_modes": ["execute"],
        "requester_kinds": ["service"], "registry_metadata": {
            "native_objective": ["true"], "resource_types": ["native_objective"],
            "read_only": ["false"], "write_capability": ["true"],
            "operation": sorted({name.rsplit(".", 1)[1] for name in capabilities})}})
    service["route_ids"].append(ROUTE)
    after["policy_version"] = before["policy_version"] + "+native-owner-v1"
    return after


def exact_grants(operations, prior_rollback_scope=None):
    """Fresh IDs only for a new reviewed enrollment after a verified rollback.

    The original grant IDs remain unchanged for historical initial installs.
    A successor binds its IDs to the exact preceding terminal rollback scope;
    the host independently verifies that lineage before presenting the plan.
    """
    if prior_rollback_scope is not None and (
            not isinstance(prior_rollback_scope, str)
            or not re.fullmatch(r"[0-9a-f]{64}", prior_rollback_scope)):
        raise PermissionError("exact prior rollback scope required")
    suffix = "" if prior_rollback_scope is None else "|rollback|" + prior_rollback_scope
    return tuple({
        "grant_id": "native-objective-v1-" + sha256((subject+"|"+cap+suffix).encode()).hexdigest()[:32],
        "subject_id": subject, "capability": cap, "organization_id": "aot",
        "client_id": None, "permission": "execute", "approval_required": subject == SERVICE,
        "effective_from": None, "effective_until": None, "status": "active",
    } for cap in selected(operations) for subject in (OWNER, SERVICE))


def desired_host_policy(before):
    after = deepcopy(before)
    if (before["schema_version"] != "1.0"
            or set(UNITS) & set(before["allowed_system_units"])):
        raise PermissionError("exact new Root transport units required")
    after["allowed_system_units"] = sorted(before["allowed_system_units"] + list(UNITS))
    return after


TRUSTED_FILES = (
    "tools/owner_objective_root_worker.py",
    "tools/owner_objective_teams_delivery.py",
    "tools/pmv4_teams_objective_admission.py",
    "tools/pmv4_teams_objective_store.py",
    "tools/pmv4_objective_coordinated_release.py",
    "tools/pmv4_objective_controller_upgrade.py",
    "tools/scoped_backport_controller_upgrade_root.py",
    "tools/scoped_backport_controller_upgrade.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
    "implementation/connectors/openclaw/src/jason_openclaw/signed_transport.py",
)

# Keep the historical ten-file inventory unchanged: old signed installs and
# refreshes reconstruct their original target set. The independently admitted
# maintenance generation may add only this fixed shared dependency closure.
TRUSTED_REFRESH_EXTENSION_FILES = (
    "implementation/kernel/native_release_selection.py",
    "tools/independent_component_control_install_root.py",
    "tools/independent_component_normal_release.py",
)
TRUSTED_REFRESH_FILES = tuple(sorted((*TRUSTED_FILES, *TRUSTED_REFRESH_EXTENSION_FILES)))

ANCHOR_ENTRY = "tools/owner_objective_maintenance_anchor.py"

ANCHOR_FILES = tuple(sorted({
    ANCHOR_ENTRY,
    "tools/owner_objective_current_install.py",
    "tools/owner_objective_current_install_plan.py",
    "tools/owner_objective_current_scope.py",
    "tools/owner_objective_ci.py",
    "tools/manual_release_scope.py",
    "tools/pmv4_e_ci_refresh.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
    "tools/release_breaker_recovery_manager.py",
    "tools/owner_objective_manual_revalidation.py",
    "tools/owner_objective_root_worker.py",
    "tools/pmv4_teams_objective_admission.py",
    "tools/pmv4_teams_objective_store.py",
    "implementation/connectors/openclaw/src/jason_openclaw/signed_transport.py",
}))


# One unchanged stdlib declaration parser serves review and initial preparation.
ANCHOR_DECLARATION_MAX_FILES = 64
ANCHOR_SUCCESSOR_IMPLEMENTATION = "tools/owner_objective_anchor_successor.py"
ANCHOR_REQUIRED_ACTIONS = {
    ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
    ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    ("UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR", "maintenance-anchor-successor-v1"),
}


def _anchor_declaration_need(value, code):
    if not value:
        raise PermissionError("ANCHOR_SUCCESSOR_" + code)


def _anchor_source_file_name(name):
    _anchor_declaration_need(isinstance(name, str) and len(name) <= 240, "FILE_NAME")
    path = PurePosixPath(name)
    _anchor_declaration_need(str(path) == name and not path.is_absolute() and ".." not in path.parts
         and path.suffix == ".py" and 2 <= len(path.parts) <= 8
         and path.parts[0] in ("tools", "implementation")
         and all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in path.parts), "FILE_NAME")
    return name


def anchor_source_declarations(entry_bytes, base_files):
    """Read only literal declarations; candidate source is never executed at review."""
    tree = ast.parse(entry_bytes)
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES"):
                _anchor_declaration_need(name not in found, "DUPLICATE_SOURCE_DECLARATION")
                try: found[name] = ast.literal_eval(node.value)
                except (ValueError, TypeError) as exc:
                    raise PermissionError("ANCHOR_SUCCESSOR_LITERAL_DECLARATION_REQUIRED") from exc
    _anchor_declaration_need(set(found) == {"MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES"}, "SOURCE_DECLARATIONS")
    actions = found["MAINTENANCE_ACTION_SCOPES"]
    extensions = found["ANCHOR_EXTENSION_FILES"]
    _anchor_declaration_need(isinstance(actions, tuple) and 3 <= len(actions) <= 12, "ACTION_CATALOGUE")
    pairs = set()
    for row in actions:
        _anchor_declaration_need(isinstance(row, dict) and set(row) in (
                 {"action_id", "scope_schema_id", "title"},
                 {"action_id", "scope_schema_id", "title", "component_id", "capability_name", "capability_version"})
             and re.fullmatch(r"[A-Z][A-Z0-9-]{2,95}", row["action_id"])
             and re.fullmatch(r"[a-z][a-z0-9-]{2,95}", row["scope_schema_id"])
             and isinstance(row["title"], str) and row["title"].strip() == row["title"]
             and 1 <= len(row["title"]) <= 64, "ACTION_DECLARATION")
        if "component_id" in row:
            _anchor_declaration_need(isinstance(row["component_id"], str) and re.fullmatch(r"[a-z][a-z0-9-]{0,79}", row["component_id"])
                 and isinstance(row["capability_name"], str)
                 and re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,10}", row["capability_name"])
                 and isinstance(row["capability_version"], str)
                 and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", row["capability_version"]), "ACTION_CONTRACT")
        pair = row["action_id"], row["scope_schema_id"]
        _anchor_declaration_need(pair not in pairs, "DUPLICATE_ACTION")
        pairs.add(pair)
    _anchor_declaration_need(ANCHOR_REQUIRED_ACTIONS <= pairs and isinstance(extensions, tuple) and len(set(extensions)) == len(extensions)
         and ANCHOR_SUCCESSOR_IMPLEMENTATION in extensions and len(extensions) <= 32, "REQUIRED_RECOVERY_ACTIONS")
    names = tuple(sorted(set(base_files) | {_anchor_source_file_name(name) for name in extensions}))
    _anchor_declaration_need(len(names) <= ANCHOR_DECLARATION_MAX_FILES, "CLOSURE_BOUND")
    return tuple(dict(row) for row in actions), names
