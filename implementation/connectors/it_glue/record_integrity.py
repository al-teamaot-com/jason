"""V5 record discovery and lossless, schema-aware Flexible Asset traits.

Shared by the existing record writer. No provider proxy, credential path,
approval engine or persistent store is introduced here.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any, Mapping

from connectors.core.contracts import ConnectorAuthorizationError
from connectors.it_glue.governed_record_write import _BAD_TRAIT_KEY, _id, _sha


def collection(writer, path, headers, params=None):
    from connectors.it_glue.flexible_asset_schema_write import list_collection
    return list_collection(writer, path, headers, params=params)


def schema(writer, type_id: int, headers) -> dict[str, Any]:
    record = writer._get(f"/flexible_asset_types/{type_id}", headers)
    attrs = record.get("attributes")
    if (record.get("type") != "flexible-asset-types" or str(record.get("id")) != str(type_id)
            or not isinstance(attrs, Mapping)
            or attrs.get("enabled", attrs.get("show-in-menu")) is not True):
        raise ConnectorAuthorizationError("IT_GLUE_ASSET_TYPE_NOT_ENABLED_OR_UNVERIFIED")
    records = collection(writer,
        f"/flexible_asset_types/{type_id}/relationships/flexible_asset_fields", headers)
    fields = {}
    for field in records:
        spec = field.get("attributes")
        if not isinstance(spec, Mapping):
            raise ConnectorAuthorizationError("IT_GLUE_FIELD_SCHEMA_INVALID")
        if _id(spec.get("flexible-asset-type-id"), "FIELD_TYPE") != type_id:
            raise ConnectorAuthorizationError("IT_GLUE_FIELD_SCHEMA_PARENT_MISMATCH")
        key = spec.get("name-key")
        if not isinstance(key, str) or not key or key in fields:
            raise ConnectorAuthorizationError("IT_GLUE_FIELD_SCHEMA_AMBIGUOUS")
        fields[key] = dict(spec)
    if not fields:
        raise ConnectorAuthorizationError("IT_GLUE_ASSET_TYPE_FIELDS_UNVERIFIED")
    return {"type_id": type_id, "fields": fields,
            "schema_sha256": _sha({"type": record, "fields": sorted(records, key=lambda f: str(f["id"]))})}


_TAG_ROUTES = {
    "Configurations": ("configurations", "configurations"),
    "Contacts": ("contacts", "contacts"),
    "Documents": ("documents", "documents"),
    "Domains": ("domains", "domains"),
    "Locations": ("locations", "locations"),
}


def _tag_ids(value: Any) -> list[int]:
    if isinstance(value, Mapping):
        values = value.get("values")
        if not isinstance(values, list) or any(not isinstance(x, Mapping) for x in values):
            raise ConnectorAuthorizationError("IT_GLUE_TAG_READ_SHAPE_UNSUPPORTED")
        value = [x.get("id") for x in values]
    if value is None:
        return []
    values = value if isinstance(value, list) else [value]
    if len(values) > 100:
        raise ValueError("IT_GLUE_TAG_COUNT_EXCEEDED")
    return sorted({_id(x, "TAG_RECORD") for x in values})


def _tag_scope(writer, spec, ids, org, headers):
    tag_type = str(spec.get("tag-type", ""))
    flexible_match = re.fullmatch(r"FlexibleAssetType:\s*([1-9][0-9]*)", tag_type)
    flexible_type = int(flexible_match.group(1)) if flexible_match else None
    route = ("flexible_assets", "flexible-assets") if flexible_type else _TAG_ROUTES.get(tag_type)
    if route is None:
        raise ConnectorAuthorizationError("IT_GLUE_TAG_TYPE_REQUIRES_SUPPORTED_SCOPE_CHECK")
    for identifier in ids:
        target = writer._get(f"/{route[0]}/{identifier}", headers)
        attrs = target.get("attributes")
        if (target.get("type") != route[1] or str(target.get("id")) != str(identifier)
                or not isinstance(attrs, Mapping)
                or str(attrs.get("organization-id")) != str(org)
                or attrs.get("restricted") is not False
                or attrs.get("archived") is True or attrs.get("my-glue") is True):
            raise ConnectorAuthorizationError("IT_GLUE_TAG_TARGET_OUTSIDE_AUTHORIZED_SCOPE")
        if flexible_type and str(attrs.get("flexible-asset-type-id")) != str(flexible_type):
            raise ConnectorAuthorizationError("IT_GLUE_TAG_TARGET_TYPE_MISMATCH")


def normalize_traits(writer, value, snapshot, org, headers, *, validate_links=True,
                     require_required=True):
    if not isinstance(value, Mapping) or len(value) > 100:
        raise ValueError("IT_GLUE_TRAITS_INVALID")
    fields, result = snapshot["fields"], {}
    for key, item in value.items():
        if not isinstance(key, str) or key not in fields or _BAD_TRAIT_KEY.search(key):
            raise ConnectorAuthorizationError("IT_GLUE_TRAIT_FIELD_NOT_AUTHORIZED_BY_SCHEMA")
        spec = fields[key]
        kind = spec.get("kind")
        if kind in {"Password", "Upload"}:
            if item is not None:
                raise ConnectorAuthorizationError("IT_GLUE_SENSITIVE_OR_UPLOAD_TRAIT_REQUIRES_SEPARATE_WORKFLOW")
        elif kind == "Tag":
            if isinstance(item, Mapping) and item.get("type") != spec.get("tag-type"):
                raise ConnectorAuthorizationError("IT_GLUE_TAG_READ_TYPE_MISMATCH")
            item = _tag_ids(item)
            if validate_links:
                _tag_scope(writer, spec, item, org, headers)
        elif item is not None:
            valid = ((kind in {"Text", "Textbox", "Select", "Date"} and isinstance(item, str))
                     or (kind in {"Number", "Percent"} and type(item) in {int, float} and math.isfinite(item))
                     or (kind == "Checkbox" and type(item) is bool))
            if not valid:
                raise ValueError("IT_GLUE_TRAIT_VALUE_DOES_NOT_MATCH_SCHEMA")
            if kind == "Date" and item:
                try:
                    if date.fromisoformat(item).isoformat() != item:
                        raise ValueError
                except ValueError as exc:
                    raise ValueError("IT_GLUE_DATE_TRAIT_INVALID") from exc
            if kind == "Select" and item:
                options = str(spec.get("default-value") or "").splitlines()
                if item not in options:
                    raise ValueError("IT_GLUE_SELECT_TRAIT_NOT_IN_CURRENT_SCHEMA")
        result[key] = item
    if require_required:
        for key, spec in fields.items():
            if spec.get("required") is True and (key not in result or result[key] in (None, "", [])):
                raise ValueError("IT_GLUE_REQUIRED_TRAIT_MISSING:" + key)
    if len(json.dumps(result, allow_nan=False).encode()) > 32000:
        raise ValueError("IT_GLUE_TRAITS_TOO_LARGE")
    return result


def prepare_traits(writer, type_id, requested, prior, org, headers):
    snapshot = schema(writer, type_id, headers)
    if not isinstance(requested, Mapping) or not requested:
        raise ValueError("IT_GLUE_TRAITS_INVALID")
    old = normalize_traits(writer, prior, snapshot, org, headers, require_required=False)
    merged = normalize_traits(writer, {**old, **requested}, snapshot, org, headers)
    return merged, snapshot


def ensure_no_duplicate(writer, kind, attributes, org, headers, snapshot=None):
    if kind == "documents":
        records = collection(writer, f"/organizations/{org}/relationships/documents", headers,
                             {"filter[name]": attributes["name"]})
        for record in records:
            attrs = record.get("attributes", {})
            if str(attrs.get("organization-id")) != str(org):
                raise ConnectorAuthorizationError("IT_GLUE_DUPLICATE_DISCOVERY_SCOPE_MISMATCH")
            if (str(attrs.get("name", "")).strip().casefold() == attributes["name"].casefold()
                    and attrs.get("document-folder-id") == attributes.get("document_folder_id")):
                raise ConnectorAuthorizationError("IT_GLUE_DOCUMENT_ALREADY_EXISTS_USE_EXACT_ID")
    elif kind == "flexible-assets":
        records = collection(writer, "/flexible_assets", headers,
            {"filter[organization-id]": org, "filter[flexible-asset-type-id]": snapshot["type_id"]})
        title_keys = [k for k, spec in snapshot["fields"].items() if spec.get("use-for-title") is True]
        desired = attributes["traits"]
        for record in records:
            attrs = record.get("attributes", {})
            if (str(attrs.get("organization-id")) != str(org)
                    or str(attrs.get("flexible-asset-type-id")) != str(snapshot["type_id"])):
                raise ConnectorAuthorizationError("IT_GLUE_DUPLICATE_DISCOVERY_SCOPE_MISMATCH")
            existing = attrs.get("traits")
            if not isinstance(existing, Mapping):
                raise ConnectorAuthorizationError("IT_GLUE_DUPLICATE_DISCOVERY_TRAITS_UNVERIFIED")
            keys = title_keys or list(desired)
            if all(k in existing and k in desired and existing[k] == desired[k] for k in keys):
                raise ConnectorAuthorizationError("IT_GLUE_FLEXIBLE_ASSET_ALREADY_EXISTS_USE_EXACT_ID")


def verify_schema(writer, snapshot, headers):
    current = schema(writer, snapshot["type_id"], headers)
    if current["schema_sha256"] != snapshot["schema_sha256"]:
        raise ConnectorAuthorizationError("IT_GLUE_ASSET_SCHEMA_CHANGED_REPLAN_REQUIRED")
