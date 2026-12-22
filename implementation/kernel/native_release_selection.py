"""Shared validation for already enrolled native release operation selection.

This is data validation, not enrollment or authority. Only the existing Root
configuration may select these installed typed primitives. Requests cannot add
components, paths, commands, credentials, grants or executable implementations.
"""
from __future__ import annotations

import re

PRODUCTION_CONTRACT = ("release.production.native.promote", "2.0.0")
RELEASE_OPERATIONS = {
    "coordinated-components": (
        "RELEASE-EXACT-COORDINATED-COMPONENTS", "coordinated-component-release-v3"),
    "independent-component": (
        "RELEASE-EXACT-INDEPENDENT-COMPONENT", "independent-component-release-v2"),
}
RESERVED_COMPONENTS = frozenset({
    "coordinated-release", "coordinated-controller", "approval-infrastructure"})


def release_components(value):
    """Validate the exact Root configuration/public projection, never mutate it."""
    if not isinstance(value, list) or not 1 <= len(value) <= 16:
        raise PermissionError("NATIVE_RELEASE_COMPONENT_REGISTRATION_REQUIRED")
    result = []
    for row in value:
        if (not isinstance(row, dict) or set(row) != {"component_id", "operation_type"}
                or not isinstance(row["component_id"], str)
                or not re.fullmatch(r"[a-z][a-z0-9-]{2,63}", row["component_id"])
                or row["component_id"] in RESERVED_COMPONENTS
                or not isinstance(row["operation_type"], str)
                or row["operation_type"] not in RELEASE_OPERATIONS):
            raise PermissionError("NATIVE_RELEASE_COMPONENT_REGISTRATION_INVALID")
        result.append((row["component_id"], row["operation_type"]))
    if result != sorted(set(result)) or len({r[0] for r in result}) != len(result):
        raise PermissionError("NATIVE_RELEASE_COMPONENT_REGISTRATION_AMBIGUOUS")
    return tuple(result)


def release_selector(components, component):
    """Return only a registered fixed operation type; no fallback or discovery."""
    selected = tuple(kind for name, kind in components if name == component)
    if len(selected) != 1 or selected[0] not in RELEASE_OPERATIONS:
        raise PermissionError("NATIVE_RELEASE_COMPONENT_NOT_ENROLLED")
    return RELEASE_OPERATIONS[selected[0]]


def component_rows(components):
    return [{"component_id": name, "operation_type": kind} for name, kind in components]
