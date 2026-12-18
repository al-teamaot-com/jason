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


def observe_governed_read(
    *, port: BoundReadPort, capability_name: str, provider_id: str,
    arguments: Mapping[str, Any], expected_record_id: int, capability_registry: Any,
    restricted: bool, billable_control_id: int | None = None,
    restricted_resource_id: int | None = None,
) -> str:
    """Observe a single request in its own authentication context. Never return a row."""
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

    if billable_control_id is not None and (
        "ticket_id" not in args or type(billable_control_id) is not int
        or billable_control_id < 1 or billable_control_id == expected_record_id
        or type(restricted_resource_id) is not int or restricted_resource_id < 1
    ):
        raise ReadParityDiagnosticError("invalid_control")
    try:
        result = port.read(capability_name, dict(args))
    except Exception:
        raise ReadParityDiagnosticError("governed_read_exception") from None
    if not isinstance(result, Mapping) or result.get("capability") != capability_name:
        raise ReadParityDiagnosticError("response_provenance_mismatch")
    evidence = result.get("evidence")
    if result.get("status") == "denied" and restricted:
        if evidence not in (None, {}):
            raise ReadParityDiagnosticError("denial_contains_evidence")
        if result.get("provider") is None:
            return "local_denial"
        if result["provider"] == provider_id:
            return "denied"
    if result.get("provider") != provider_id:
        raise ReadParityDiagnosticError("response_provenance_mismatch")
    if result.get("status") != "succeeded" or result.get("error_code") is not None:
        return "inconclusive"
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    if not isinstance(data, Mapping) or ("items" in data) == ("item" in data):
        raise ReadParityDiagnosticError("invalid_evidence")
    items = data.get("items")
    if "item" in data:
        items = [] if data["item"] is None else [data["item"]]
    if not isinstance(items, list) or len(items) > args.get("page_size", 1):
        raise ReadParityDiagnosticError("invalid_page")
    rows = {}
    for item in items:
        if (not isinstance(item, Mapping) or type(item.get("id")) is not int
                or item["id"] <= 0 or item["id"] in rows
                or ("resource_id" in args and item["id"] != args["resource_id"])
                or ("company_id" in args and "resource_id" in args and "companyID" not in item)
                or ("ticket_id" in args and
                    (type(item.get("ticketID")) is not int or item["ticketID"] != args["ticket_id"]))
                or ("companyID" in item and "company_id" in args and
                    (type(item["companyID"]) is not int or item["companyID"] != args["company_id"]))):
            raise ReadParityDiagnosticError("invalid_row_scope")
        rows[item["id"]] = item

    if restricted and expected_record_id in rows:
        return "record_visible"
    if billable_control_id is not None:
        # Without a matching billable control, an empty, failed or partial
        # page is not evidence of selective filtering. Own time is exempt.
        if any(type(row.get("isNonBillable")) is not bool
               or type(row.get("resourceID")) is not int or row["resourceID"] < 1
               for row in items):
            return "inconclusive"
        if restricted and any(row["isNonBillable"] and row["resourceID"] != restricted_resource_id
                              for row in items):
            return "unexpected_visibility"
        page = data.get("pageDetails")
        control = rows.get(billable_control_id)
        pagination = data.get("jasonPagination")
        if (not isinstance(page, Mapping) or page.get("nextPageUrl") is not None
                or page.get("prevPageUrl") is not None
                or type(page.get("count")) is not int or page["count"] != len(items)
                or len(items) >= args.get("page_size", 1)
                or not isinstance(pagination, Mapping)
                or type(pagination.get("pagesFetched")) is not int or pagination["pagesFetched"] != 1
                or type(pagination.get("itemCount")) is not int or pagination["itemCount"] != len(items)
                or type(pagination.get("requestedMaxRecords")) is not int
                or pagination["requestedMaxRecords"] != args["page_size"]
                or pagination.get("requestedLimitSatisfied") is not False or data.get("_bounded")
                or not control or control["isNonBillable"]
                or control["resourceID"] == restricted_resource_id):
            return "inconclusive"
        if restricted:
            return "control_visible_target_absent"
        target = rows.get(expected_record_id)
        if not target or not target["isNonBillable"] or target["resourceID"] == restricted_resource_id:
            return "inconclusive"
    if not restricted and expected_record_id in rows:
        return "record_observed"
    if restricted and rows and restricted_resource_id is not None:
        return "unexpected_visibility"
    return "not_observed_in_bounded_result"


def compare_observations(positive: str, negative: str) -> Mapping[str, str]:
    if positive != "record_observed":
        raise ReadParityDiagnosticError("authorized_record_not_observed")
    if negative not in RESTRICTED_OUTCOMES:
        raise ReadParityDiagnosticError("invalid_observation")
    return {"authorized_observation": positive, "restricted_observation": negative,
            "permission_parity": "not_proven"}


RESTRICTED_OUTCOMES = (
    "denied", "local_denial", "record_visible", "not_observed_in_bounded_result",
    "control_visible_target_absent", "unexpected_visibility", "inconclusive",
)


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
    options = dict(capability_name=capability_name, provider_id=provider_id,
                   arguments=arguments, expected_record_id=expected_record_id,
                   capability_registry=capability_registry)
    positive = observe_governed_read(port=authorized, restricted=False, **options)
    if positive != "record_observed":
        raise ReadParityDiagnosticError("authorized_record_not_observed")
    negative = observe_governed_read(port=restricted, restricted=True, **options)
    return compare_observations(positive, negative)
