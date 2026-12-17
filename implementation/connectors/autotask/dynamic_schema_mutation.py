"""One schema-driven Autotask mutation route; source-only until governed activation.

The provider's own authenticated entityInformation and field metadata controls
which entity, operation and fields can be used. This is NOT an HTTP proxy:
requesters cannot supply URLs, hosts, headers, credential identities or methods.
Central Orchestrator still binds the exact action and its Owner approval.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

_ENTITY = re.compile(r"[A-Z][A-Za-z0-9]{1,79}\Z")
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_METHOD = {"create": "POST", "update": "PATCH", "replace": "PUT", "delete": "DELETE"}
_PERMISSION = {
    "create": ("canCreate", "userAccessForCreate"),
    "update": ("canUpdate", "userAccessForUpdate"),
    "replace": ("canUpdate", "userAccessForUpdate"),
    "delete": ("canDelete", "userAccessForDelete"),
}


def _udf_date(value: object) -> date | None:
    """Accept ISO or unambiguous calendar dates; never guess a user locale."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?(?:Z|\+00:00)?", value):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None
    candidates = set()
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
        for pattern in ("%m/%d/%Y", "%d/%m/%Y"):
            try:
                candidates.add(datetime.strptime(value, pattern).date())
            except ValueError:
                pass
    return next(iter(candidates)) if len(candidates) == 1 else None


def udf_values_match(actual: object, expected: object, definition: Mapping[str, Any]) -> bool:
    """Verify provider-normalized values using the tenant's live UDF type.

    No rounding or float arithmetic: fractional per-unit rates retain their
    complete precision. Unknown/text types and blank/null values stay exact.
    """
    if actual is None or expected is None or isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if actual == "" or expected == "":
        return type(actual) is type(expected) and actual == expected
    kind = definition.get("type", definition.get("dataType"))
    if isinstance(kind, str):
        kind = kind.casefold()
    if kind in (4, "double", "decimal", "integer", "numeric"):
        def number(value):
            if not isinstance(value, (str, int, float, Decimal)):
                return None
            text = str(value)
            if len(text) > 128 or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,6})?", text):
                return None
            try:
                parsed = Decimal(text)
                return parsed if parsed.is_finite() else None
            except InvalidOperation:
                return None
        left, right = number(actual), number(expected)
        return left is not None and right is not None and left == right
    if kind in (2, "date", "datetime"):
        left, right = _udf_date(actual), _udf_date(expected)
        return left is not None and right is not None and left == right
    return type(actual) is type(expected) and actual == expected


def _positive_id(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("AUTOTASK_GENERIC_POSITIVE_ID_REQUIRED")
    return value


def require_complete_replacement(
    before: Mapping[str, Any], payload: Mapping[str, Any],
    *, read_only: set[str] | frozenset[str],
) -> None:
    """An omitted writable PUT field can be cleared. Require an explicit value
    (including an intentional null) instead of copying unapproved old values.
    """
    if not before or not payload:
        raise PermissionError("AUTOTASK_REPLACEMENT_STATE_REQUIRED")
    for name, value in before.items():
        if name == "id" or name in read_only or value is None:
            continue
        if name == "userDefinedFields":
            proposed = payload.get(name, [])
            if not isinstance(value, list) or not isinstance(proposed, list):
                raise PermissionError("AUTOTASK_REPLACEMENT_UDF_STATE_REQUIRED")
            supplied = {row["name"] for row in proposed
                        if isinstance(row, Mapping) and isinstance(row.get("name"), str)
                        and "value" in row}
            if any(not isinstance(row, Mapping) or
                   (row.get("value") is not None and row.get("name") not in supplied)
                   for row in value):
                raise PermissionError("AUTOTASK_REPLACEMENT_WOULD_CLEAR_UDF")
        elif name not in payload:
            raise PermissionError("AUTOTASK_REPLACEMENT_INCOMPLETE_USE_PATCH")


def compile_generic_mutation(arguments: Mapping[str, Any]) -> tuple[str, str, None, dict[str, Any] | None]:
    """Compile a REST entity operation without accepting an arbitrary URL."""
    if not isinstance(arguments, Mapping) or set(arguments) - {"entity", "operation", "payload", "resource_id"}:
        raise ValueError("AUTOTASK_GENERIC_UNRECOGNIZED_ARGUMENTS")
    entity = arguments.get("entity")
    operation = arguments.get("operation")
    if not isinstance(entity, str) or not _ENTITY.fullmatch(entity):
        raise ValueError("AUTOTASK_GENERIC_INVALID_ENTITY")
    if not isinstance(operation, str) or operation not in _METHOD:
        raise ValueError("AUTOTASK_GENERIC_INVALID_OPERATION")
    body = arguments.get("payload")
    if operation == "delete":
        if body is not None:
            raise ValueError("AUTOTASK_GENERIC_DELETE_HAS_BODY")
        resource_id = _positive_id(arguments.get("resource_id"))
        return "DELETE", f"/V1.0/{entity}/{resource_id}", None, None
    if "resource_id" in arguments:
        raise ValueError("AUTOTASK_GENERIC_RESOURCE_SELECTOR_IN_BODY")
    if not isinstance(body, Mapping) or not body:
        raise ValueError("AUTOTASK_GENERIC_INVALID_PAYLOAD")
    payload = dict(body)
    if not all(isinstance(k, str) and _FIELD.fullmatch(k) for k in payload):
        raise ValueError("AUTOTASK_GENERIC_INVALID_FIELD_NAME")
    if operation == "create":
        if "id" in payload:
            raise ValueError("AUTOTASK_GENERIC_CREATE_MUST_NOT_SUPPLY_ID")
    else:
        _positive_id(payload.get("id"))
    return _METHOD[operation], f"/V1.0/{entity}", None, payload


def validate_live_generic_mutation(
    *,
    entity: str,
    operation: str,
    payload: Mapping[str, Any] | None,
    entity_metadata: Mapping[str, Any],
    field_metadata: Mapping[str, Any],
    udf_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Mapping[str, Any]]:
    """Require current API-account permissions and the live field schema."""
    if not isinstance(entity, str) or not _ENTITY.fullmatch(entity):
        raise PermissionError("AUTOTASK_GENERIC_ENTITY_INVALID")
    if operation not in _PERMISSION:
        raise PermissionError("AUTOTASK_GENERIC_OPERATION_INVALID")
    info = entity_metadata.get("info", entity_metadata)
    if not isinstance(info, Mapping) or not isinstance(info.get("name"), str):
        raise PermissionError("AUTOTASK_GENERIC_ENTITY_SCHEMA_INVALID")
    can_flag, access_flag = _PERMISSION[operation]
    if info.get(can_flag) is not True:
        raise PermissionError("AUTOTASK_GENERIC_PROVIDER_OPERATION_UNSUPPORTED")
    access = info.get(access_flag)
    # Provider may encode All/Restricted either as integer or textual label.
    if type(access) is int:
        permitted = access in {1, 2}
    elif isinstance(access, str):
        permitted = access.strip().casefold() in {"all", "restricted"}
    else:
        permitted = False
    if not permitted:
        raise PermissionError("AUTOTASK_GENERIC_PROVIDER_ACCESS_DENIED")

    items = field_metadata.get("fields")
    if not isinstance(items, list) or not items:
        raise PermissionError("AUTOTASK_GENERIC_FIELD_SCHEMA_INVALID")
    fields: dict[str, Mapping[str, Any]] = {}
    for item in items:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            raise PermissionError("AUTOTASK_GENERIC_FIELD_SCHEMA_INVALID")
        name = item["name"]
        if not _FIELD.fullmatch(name) or name in fields:
            raise PermissionError("AUTOTASK_GENERIC_FIELD_SCHEMA_INVALID")
        fields[name] = item
    if "id" not in fields:
        raise PermissionError("AUTOTASK_GENERIC_FIELD_SCHEMA_MISSING_ID")
    if operation == "delete":
        if payload is not None:
            raise PermissionError("AUTOTASK_GENERIC_DELETE_PAYLOAD_DENIED")
        return fields
    if not isinstance(payload, Mapping):
        raise PermissionError("AUTOTASK_GENERIC_PAYLOAD_REQUIRED")
    requested_udfs = payload.get("userDefinedFields")
    if requested_udfs is not None:
        if info.get("hasUserDefinedFields") is not True:
            raise PermissionError("AUTOTASK_GENERIC_UDF_NOT_SUPPORTED")
        definitions = (udf_metadata or {}).get("fields")
        if not isinstance(definitions, list):
            raise PermissionError("AUTOTASK_GENERIC_UDF_SCHEMA_UNVERIFIED")
        existing = {
            field["name"]: field for field in definitions
            if isinstance(field, Mapping) and isinstance(field.get("name"), str)
        }
        if len(existing) != len(definitions):
            raise PermissionError("AUTOTASK_GENERIC_UDF_SCHEMA_AMBIGUOUS")
        if not isinstance(requested_udfs, list) or not requested_udfs:
            raise PermissionError("AUTOTASK_GENERIC_UDF_PAYLOAD_INVALID")
        seen = set()
        for field in requested_udfs:
            if (not isinstance(field, Mapping) or set(field) != {"name", "value"}
                    or not isinstance(field.get("name"), str)
                    or field["name"] not in existing or field["name"] in seen
                    or existing[field["name"]].get("isReadOnly") is True):
                raise PermissionError("AUTOTASK_GENERIC_UDF_PAYLOAD_INVALID")
            seen.add(field["name"])
    for name in payload:
        if name == "userDefinedFields" and requested_udfs is not None:
            continue
        field = fields.get(name)
        if field is None:
            raise PermissionError("AUTOTASK_GENERIC_FIELD_NOT_IN_LIVE_SCHEMA")
        # Autotask explicitly allows Required AND Read-only fields on POST:
        # only updates/replacements may not modify read-only fields.
        if operation in {"update", "replace"} and name != "id" and field.get("isReadOnly") is True:
            raise PermissionError("AUTOTASK_GENERIC_READONLY_FIELD_UPDATE")
    if operation == "create" and "id" in payload:
        raise PermissionError("AUTOTASK_GENERIC_CREATE_ID_DENIED")
    if operation in {"update", "replace"}:
        _positive_id(payload.get("id"))
    return fields
