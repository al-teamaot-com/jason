"""Pure exact activation delta for current shared native Teams approval.

This module does not install, grant, approve or execute anything.
"""
from copy import deepcopy
from hashlib import sha256
import re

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
