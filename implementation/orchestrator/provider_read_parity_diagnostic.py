"""Compare two separately authenticated, governed exact-scope reads.

The injected read ports must be created by the existing authentication and
Central Orchestrator boundary. This helper cannot authenticate callers, invoke
providers directly, grant authority, or activate a capability. Its observations
are not proof of source-native permissions or a release authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping


class ReadParityDiagnosticError(ValueError):
    """A bounded, non-sensitive diagnostic failure."""


@dataclass(frozen=True, slots=True)
class BoundReadPort:
    """Read port supplied by trusted composition, not by an external caller."""

    principal_id: str
    read: Callable[[str, Mapping[str, Any]], Mapping[str, Any]]


def compare_governed_read_visibility(
    *,
    authorized: BoundReadPort,
    restricted: BoundReadPort,
    capability_name: str,
    provider_id: str,
    arguments: Mapping[str, Any],
    expected_record_id: int,
    capability_registry: Any,
) -> Mapping[str, str]:
    """Compare read outcomes; never return records or grant permissions.

    An empty result is *not* treated as an authorization denial. The caller
    must independently validate both authenticated bindings, provider-side
    restrictions, source scope, and evidence before treating any comparison as
    acceptance proof. This function is not a production activation gate.
    """
    if (not isinstance(authorized, BoundReadPort)
            or not isinstance(restricted, BoundReadPort)
            or not callable(authorized.read) or not callable(restricted.read)
            or not isinstance(authorized.principal_id, str)
            or not isinstance(restricted.principal_id, str)
            or not authorized.principal_id.strip()
            or not restricted.principal_id.strip()
            or authorized.principal_id.strip() == restricted.principal_id.strip()):
        raise ReadParityDiagnosticError("distinct_bound_requesters_required")
    if (not isinstance(capability_name, str) or not capability_name.strip()
            or not isinstance(provider_id, str) or not provider_id.strip()
            or type(expected_record_id) is not int or expected_record_id < 1
            or not isinstance(arguments, Mapping)):
        raise ReadParityDiagnosticError("invalid_diagnostic_scope")
    args = dict(arguments)
    allowed = {"resource_id", "ticket_id", "company_id", "page_size"}
    if not args or set(args) - allowed:
        raise ReadParityDiagnosticError("invalid_diagnostic_scope")
    targets = [key for key in ("resource_id", "ticket_id") if key in args]
    if len(targets) != 1:
        raise ReadParityDiagnosticError("exact_target_required")
    if any(type(v) is not int or v < 1 for v in args.values()):
        raise ReadParityDiagnosticError("invalid_diagnostic_scope")
    if "resource_id" in args and args["resource_id"] != expected_record_id:
        raise ReadParityDiagnosticError("expected_record_scope_mismatch")
    if "ticket_id" in args and "company_id" not in args:
        raise ReadParityDiagnosticError("company_scope_required")
    if args.get("page_size", 1) > 20:
        raise ReadParityDiagnosticError("page_limit_exceeded")
    try:
        capability = capability_registry.get_current(capability_name=capability_name)
        metadata = capability.metadata
        lifecycle = capability.lifecycle_status.value
    except Exception:
        raise ReadParityDiagnosticError("read_capability_not_verified") from None
    if (lifecycle != "active" or not isinstance(metadata, Mapping)
            or metadata.get("read_only") != "true"
            or metadata.get("provider_neutral") != "true"):
        raise ReadParityDiagnosticError("read_capability_not_verified")

    def call(port: BoundReadPort) -> Mapping[str, Any]:
        try:
            result = port.read(capability_name, dict(args))
        except Exception:
            raise ReadParityDiagnosticError("governed_read_exception") from None
        if not isinstance(result, Mapping):
            raise ReadParityDiagnosticError("invalid_governed_response")
        if result.get("provider") != provider_id or result.get("capability") != capability_name:
            raise ReadParityDiagnosticError("response_provenance_mismatch")
        return result

    positive = call(authorized)
    if positive.get("status") != "succeeded" or positive.get("error_code") is not None:
        raise ReadParityDiagnosticError("authorized_read_not_successful")
    evidence = positive.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    if not isinstance(data, Mapping):
        raise ReadParityDiagnosticError("authorized_evidence_missing")
    items = data.get("items")
    if items is None and isinstance(data.get("item"), Mapping):
        items = [data["item"]]
    if (not isinstance(items, list) or len(items) > args.get("page_size", 1)
            or any(not isinstance(item, Mapping) for item in items)
            or not any(type(item.get("id")) is int and item["id"] == expected_record_id for item in items)):
        raise ReadParityDiagnosticError("authorized_record_not_observed")

    negative = call(restricted)
    status = negative.get("status")
    evidence = negative.get("evidence")
    if status == "denied":
        if evidence not in (None, {}):
            raise ReadParityDiagnosticError("denial_contains_evidence")
        observation = "denied"
    elif status == "succeeded" and negative.get("error_code") is None:
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        if not isinstance(data, Mapping):
            raise ReadParityDiagnosticError("restricted_evidence_missing")
        items = data.get("items")
        if items is None and "item" in data:
            items = [] if data["item"] is None else [data["item"]]
        if (not isinstance(items, list) or len(items) > args.get("page_size", 1)
                or any(not isinstance(item, Mapping) for item in items)):
            raise ReadParityDiagnosticError("restricted_evidence_invalid")
        observation = ("record_visible" if any(
            type(item.get("id")) is int and item["id"] == expected_record_id
            for item in items
        ) else "not_observed_in_bounded_result")
    else:
        observation = "inconclusive"
    return {"authorized_observation": "record_observed", "restricted_observation": observation,
            "permission_parity": "not_proven"}
