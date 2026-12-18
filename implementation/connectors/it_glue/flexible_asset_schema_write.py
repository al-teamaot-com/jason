"""Account-scoped schema mutations through the existing governed IT Glue writer.

These helpers are not a connector or an alternate authorization path. The shared
writer supplies its V5 admission gate, current requester authority, credential,
audit sink, transport and durable dispatch claims. Provider reads establish the
exact preimage; J-102 binds it and execution independently checks it again.
"""
from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorRequest, ConnectorResult,
    ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import _REQUEST_KEY, _id, _name, _sha
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path


SCHEMA_CAPABILITIES = frozenset(
    "it_glue.flexible_asset." + family + "." + action
    for family in ("type", "field") for action in ("create", "update", "delete")
)
_TYPE_KIND = "flexible-asset-types"
_FIELD_KIND = "flexible-asset-fields"
_FIELD_KINDS = frozenset({
    "Checkbox", "Date", "Header", "Number", "Select", "Text", "Textbox",
    "Upload", "Tag", "Percent", "Password",
})
_TAG_KINDS = frozenset({
    "AccountsUsers", "Checklists", "ChecklistTemplates", "Contacts",
    "Configurations", "Documents", "Domains", "Passwords", "Locations",
    "Organizations", "SslCertificates", "Tickets",
})
_TYPE_ATTRIBUTES = frozenset({"name", "description", "icon", "enabled"})
_FIELD_ATTRIBUTES = frozenset({
    "name", "order", "kind", "hint", "decimals", "default-value", "tag-type",
    "required", "use-for-title", "expiration", "show-in-list",
})
_BOOL_ATTRIBUTES = frozenset({"required", "use-for-title", "expiration", "show-in-list", "enabled"})
_GUARDS = frozenset({"expected_revision", "expected_sha256"})
_PAGE_LIMIT_ENV = "JASON_IT_GLUE_SCHEMA_MAX_INVENTORY_PAGES"
_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class _PreparedSchema:
    context: Any
    capability: str
    method: str
    path: str
    resource_type: str
    resource_id: int | None
    flexible_asset_type_id: int | None
    request_key: str = field(repr=False)
    attributes: Mapping[str, Any] = field(repr=False)
    fields: tuple[Mapping[str, Any], ...] = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    evidence: Mapping[str, Any] = field(repr=False)
    inventory_page_limit: int


def _page_limit() -> int:
    value = os.getenv(_PAGE_LIMIT_ENV, "100")
    if not re.fullmatch(r"[1-9][0-9]{0,3}", value) or not 1 <= int(value) <= 1000:
        raise ValueError("IT_GLUE_SCHEMA_INVENTORY_LIMIT_INVALID")
    return int(value)


def _attributes(value: Any, *, kind: str, create: bool) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise ValueError("IT_GLUE_SCHEMA_ATTRIBUTES_REQUIRED")
    allowed = _TYPE_ATTRIBUTES if kind == _TYPE_KIND else _FIELD_ATTRIBUTES
    result = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError("IT_GLUE_SCHEMA_ATTRIBUTE_NOT_APPROVED")
        normalized = key.replace("_", "-")
        if normalized not in allowed or normalized in result:
            raise ValueError("IT_GLUE_SCHEMA_ATTRIBUTE_NOT_APPROVED")
        if normalized in _BOOL_ATTRIBUTES:
            if type(item) is not bool:
                raise ValueError("IT_GLUE_SCHEMA_BOOLEAN_INVALID")
        elif normalized == "name":
            item = _name(item)
        elif normalized in {"order", "decimals"}:
            if type(item) is not int or item < 0:
                raise ValueError("IT_GLUE_SCHEMA_NUMBER_INVALID")
        elif not isinstance(item, str) or len(item) > 16000:
            raise ValueError("IT_GLUE_SCHEMA_TEXT_INVALID")
        result[normalized] = item
    if create and "name" not in result:
        raise ValueError("IT_GLUE_SCHEMA_NAME_REQUIRED")
    if kind == _FIELD_KIND:
        if create and "kind" not in result:
            raise ValueError("IT_GLUE_SCHEMA_FIELD_KIND_REQUIRED")
        if "kind" in result and result["kind"] not in _FIELD_KINDS:
            raise ValueError("IT_GLUE_SCHEMA_FIELD_KIND_INVALID")
        if create:
            result.setdefault("required", False)
            result.setdefault("use-for-title", False)
            result.setdefault("show-in-list", False)
            result.setdefault("expiration", False)
    return result


def _valid_field(attrs: Mapping[str, Any]) -> None:
    kind = attrs.get("kind")
    if kind not in _FIELD_KINDS:
        raise ValueError("IT_GLUE_SCHEMA_FIELD_KIND_INVALID")
    if kind in {"Number", "Percent"} and (
            type(attrs.get("decimals")) is not int or attrs["decimals"] < 0):
        raise ValueError("IT_GLUE_SCHEMA_DECIMALS_REQUIRED")
    if kind == "Select" and not _options(attrs.get("default-value")):
        raise ValueError("IT_GLUE_SCHEMA_SELECT_OPTIONS_REQUIRED")
    if kind == "Tag":
        tag = attrs.get("tag-type")
        if tag not in _TAG_KINDS and not (
                isinstance(tag, str) and re.fullmatch(r"FlexibleAssetType:\s*[1-9][0-9]*", tag)):
            raise ValueError("IT_GLUE_SCHEMA_TAG_TYPE_INVALID")
    if kind == "Header" and attrs.get("required") is True:
        raise ValueError("IT_GLUE_SCHEMA_HEADER_CANNOT_BE_REQUIRED")
    if kind in {"Checkbox", "Header", "Number", "Password", "Percent", "Tag", "Textbox", "Upload"}:
        if attrs.get("use-for-title") is True:
            raise ValueError("IT_GLUE_SCHEMA_FIELD_CANNOT_BE_TITLE")


def _options(value: Any) -> set[str]:
    return {part.strip() for part in value.splitlines() if part.strip()} if isinstance(value, str) else set()


def _record(writer, path: str, kind: str, resource_id: int, headers) -> dict[str, Any]:
    record = writer._get(path, headers)
    attrs = record.get("attributes")
    if (str(record.get("id")) != str(resource_id)
            or str(record.get("type", "")).replace("_", "-") != kind
            or not isinstance(attrs, Mapping)):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_IDENTITY_MISMATCH")
    if not isinstance(attrs.get("updated-at"), str) or not attrs["updated-at"].strip():
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REVISION_UNVERIFIED")
    return copy.deepcopy(dict(record))


class _Inventory:
    """Bounded full enumeration; never follow provider-supplied URLs."""

    def __init__(self, writer, headers, limit):
        self.writer, self.headers, self.remaining = writer, headers, limit
        self.remote_field_states: dict[str, str] = {}
        self.remote_field_evidence: list[dict[str, Any]] = []

    def _capture_remote_fields(self, batch, response) -> None:
        """Keep requested include evidence; omission never establishes no link."""
        included = response.get("included")
        if "included" in response and not isinstance(included, list):
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REMOTE_FIELD_EVIDENCE_INVALID")
        if isinstance(included, list):
            for item in included:
                if (not isinstance(item, Mapping)
                        or str(item.get("type", "")).replace("_", "-") not in {
                            "remote-asset-field", "remote-asset-fields"}):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REMOTE_FIELD_EVIDENCE_INVALID")
                _id(item.get("id"), "REMOTE_ASSET_FIELD")
        states = {}
        for item in batch:
            relationships = item.get("relationships", {})
            if not isinstance(relationships, Mapping):
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REMOTE_FIELD_EVIDENCE_INVALID")
            names = [name for name in relationships
                     if isinstance(name, str) and name.replace("_", "-") == "remote-asset-field"]
            if len(names) > 1:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REMOTE_FIELD_EVIDENCE_INVALID")
            if names:
                relationship = relationships[names[0]]
                if not isinstance(relationship, Mapping) or "data" not in relationship:
                    state = "unknown"
                elif relationship["data"] is None or relationship["data"] == []:
                    state = "empty"
                elif isinstance(relationship["data"], (Mapping, list)) and relationship["data"]:
                    state = "linked"
                else:
                    state = "unknown"
            else:
                state = "empty" if isinstance(included, list) and not included else "unknown"
            states[str(item["id"])] = state
        self.remote_field_states.update(states)
        self.remote_field_evidence.append({
            "included_present": "included" in response,
            "included_sha256": _sha(included), "states": states,
        })

    def list(self, path: str, kind: str, params=None) -> list[dict[str, Any]]:
        records, ids, total_pages, total_count = [], set(), None, None
        page = 1
        while True:
            if self.remaining <= 0:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_INCOMPLETE")
            self.remaining -= 1
            query = dict(params or {})
            query.update({"page[number]": page, "page[size]": _PAGE_SIZE})
            response = self.writer.transport.request(
                method="GET", url=self.writer.base_url + path, headers=self.headers,
                params=query, json=None, timeout_seconds=20.0,
            )
            if not isinstance(response, Mapping) or not isinstance(response.get("data"), list):
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_INVALID")
            batch = response["data"]
            if len(batch) > _PAGE_SIZE:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_UNBOUNDED")
            for item in batch:
                if (not isinstance(item, Mapping) or not isinstance(item.get("attributes"), Mapping)
                        or str(item.get("type", "")).replace("_", "-") != kind):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_INVALID")
                rid = _id(item.get("id"), "SCHEMA_INVENTORY_ID")
                if rid in ids:
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_DUPLICATE_PAGE")
                ids.add(rid)
                records.append(copy.deepcopy(dict(item)))
            if query.get("include") == "remote_asset_field":
                self._capture_remote_fields(batch, response)
            meta = response.get("meta")
            links = response.get("links")
            if isinstance(meta, Mapping) and "total-pages" in meta:
                current, pages = meta.get("current-page"), meta["total-pages"]
                count = meta.get("total-count")
                if (type(current) is not int or current != page or type(pages) is not int
                        or pages < 0 or (pages == 0 and (page != 1 or batch))
                        or (pages > 0 and page > pages)
                        or (count is not None and (type(count) is not int or count < 0))):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_INVALID")
                if total_pages is not None and (total_pages != pages or total_count != count):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_CHANGED")
                total_pages, total_count = pages, count
                more = page < pages
                if "next-page" in meta and meta["next-page"] != (page + 1 if more else None):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_INVALID")
                if isinstance(links, Mapping) and "next" in links:
                    if (links["next"] is not None) != more:
                        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_INVALID")
            elif isinstance(links, Mapping) and "next" in links:
                if links["next"] is not None and not isinstance(links["next"], str):
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_INVALID")
                more = links["next"] is not None
            else:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_UNVERIFIED")
            if more and not batch:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PAGINATION_INVALID")
            if not more:
                if total_count is not None and len(records) != total_count:
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_INVENTORY_INCOMPLETE")
                return sorted(records, key=lambda item: int(item["id"]))
            page += 1


def list_collection(writer, path: str, headers, params=None) -> list[dict[str, Any]]:
    """Shared write preflight inventory for an existing provider collection.

    It does not alter existing read capabilities. Callers select documented
    collection paths and remain responsible for client/tenant authorization.
    """
    kind = path.rstrip("/").rsplit("/", 1)[-1].replace("_", "-")
    return _Inventory(writer, headers, _page_limit()).list(path, kind, params)


def _unmanaged(record: Mapping[str, Any]) -> None:
    for key, value in record.get("attributes", {}).items():
        if any(token in key for token in ("remote-asset", "adapter", "sync")) and value not in (None, False, "", [], {}):
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_MANAGED_RESOURCE_DENIED")
    relationships = record.get("relationships", {})
    if not isinstance(relationships, Mapping):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_RELATIONSHIPS_INVALID")
    for key, relationship in relationships.items():
        if any(token in key for token in ("remote", "adapter")):
            if not isinstance(relationship, Mapping) or relationship.get("data") not in (None, [], {}):
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_MANAGED_RESOURCE_DENIED")


def _unmanaged_field(record: Mapping[str, Any], inventory: _Inventory) -> None:
    _unmanaged(record)
    state = inventory.remote_field_states.get(str(record["id"]))
    if state == "linked":
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_MANAGED_RESOURCE_DENIED")
    if state != "empty":
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REMOTE_FIELD_RELATIONSHIP_UNVERIFIED")


def _referenced_type(attrs: Mapping[str, Any]) -> int | None:
    if attrs.get("kind") not in _FIELD_KINDS:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_REFERENCE_KIND_UNVERIFIED")
    if attrs["kind"] != "Tag":
        return None
    tag = attrs.get("tag-type")
    if isinstance(tag, str) and tag in _TAG_KINDS:
        return None
    match = re.fullmatch(r"FlexibleAssetType:\s*([1-9][0-9]*)", tag) if isinstance(tag, str) else None
    if match is None:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_TAG_REFERENCE_UNVERIFIED")
    return int(match.group(1))


def _guard(args: Mapping[str, Any], record: Mapping[str, Any]) -> None:
    attrs = record["attributes"]
    if "expected_revision" in args and args["expected_revision"] != attrs["updated-at"]:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_EXPECTED_REVISION_MISMATCH")
    if "expected_sha256" in args and args["expected_sha256"] != _sha(attrs):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_EXPECTED_HASH_MISMATCH")


def _unique_name(records, name, *, except_id=None):
    for item in records:
        existing = item["attributes"].get("name")
        if not isinstance(existing, str):
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_NAME_UNVERIFIED")
        if existing.strip().casefold() == name.strip().casefold() and str(item["id"]) != str(except_id):
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_DUPLICATE_NAME")


def _field_parent(item: Mapping[str, Any], type_id: int) -> None:
    if _id(item["attributes"].get("flexible-asset-type-id"), "FIELD_TYPE") != type_id:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_FIELD_TYPE_MISMATCH")


def _breaking(before, after) -> bool:
    if any(before.get(key) != after.get(key) for key in ("kind", "tag-type")):
        return True
    if before.get("required") is not True and after.get("required") is True:
        return True
    if before.get("kind") == "Select" and not _options(before.get("default-value")) <= _options(after.get("default-value")):
        return True
    if before.get("kind") in {"Number", "Percent"} and after.get("decimals", 0) < before.get("decimals", 0):
        return True
    return False


def _inspect(writer, *, kind, verb, rid, type_id, attrs, headers, page_limit):
    inventory = _Inventory(writer, headers, page_limit)
    evidence: dict[str, Any] = {}
    if kind == _TYPE_KIND:
        if verb != "create":
            evidence["target"] = _record(writer, "/flexible_asset_types/" + str(rid), kind, rid, headers)
            _unmanaged(evidence["target"])
        if verb == "create" or "name" in attrs:
            types = inventory.list("/flexible_asset_types", _TYPE_KIND)
            _unique_name(types, attrs["name"], except_id=rid)
            evidence["types"] = types
        if verb == "update":
            fields = inventory.list(
                "/flexible_asset_types/" + str(rid) + "/relationships/flexible_asset_fields", _FIELD_KIND)
            for item in fields:
                _field_parent(item, rid)
            evidence["fields"] = fields
        if verb == "delete":
            evidence["assets"] = inventory.list("/flexible_assets", "flexible-assets", {
                "filter[flexible-asset-type-id]": rid,
            })
            if evidence["assets"]:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_TYPE_IN_USE")
            fields = inventory.list("/flexible_asset_fields", _FIELD_KIND, {"include": "remote_asset_field"})
            for item in fields:
                field_type = _id(item["attributes"].get("flexible-asset-type-id"), "FIELD_TYPE")
                if field_type == rid:
                    _unmanaged_field(item, inventory)
                referenced_type = _referenced_type(item["attributes"])
                if field_type != rid and referenced_type == rid:
                    raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_TYPE_REFERENCED")
            evidence["fields"] = fields
    else:
        parent = _record(writer, "/flexible_asset_types/" + str(type_id), _TYPE_KIND, type_id, headers)
        _unmanaged(parent)
        evidence["parent"] = parent
        fields = inventory.list("/flexible_asset_types/" + str(type_id) + "/relationships/flexible_asset_fields",
                                _FIELD_KIND, {"include": "remote_asset_field"})
        for item in fields:
            _field_parent(item, type_id)
        evidence["fields"] = fields
        before = None
        if verb != "create":
            target = _record(writer, "/flexible_asset_types/" + str(type_id) + "/relationships/flexible_asset_fields/" + str(rid),
                             kind, rid, headers)
            _field_parent(target, type_id)
            _unmanaged(target)
            if not any(str(item["id"]) == str(rid) and item["attributes"] == target["attributes"] for item in fields):
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_FIELD_INVENTORY_MISMATCH")
            for item in fields:
                if str(item["id"]) == str(rid):
                    _unmanaged_field(item, inventory)
            evidence["target"] = target
            before = target["attributes"]
        if "name" in attrs:
            _unique_name(fields, attrs["name"], except_id=rid)
        effective = dict(before or {})
        effective.update(attrs)
        if verb != "delete":
            _valid_field(effective)
            if verb == "create" and "order" not in attrs:
                attrs["order"] = max((item["attributes"].get("order", 0) for item in fields), default=0) + 1
        projected = [item["attributes"] for item in fields if str(item["id"]) != str(rid)]
        if verb != "delete":
            projected.append(effective)
        if not projected or not any(item.get("show-in-list") is True for item in projected):
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_VISIBLE_FIELD_REQUIRED")
        risky = (verb == "delete" or (verb == "create" and attrs.get("required") is True)
                 or (verb == "update" and _breaking(before, effective)))
        if risky:
            evidence["assets"] = inventory.list("/flexible_assets", "flexible-assets", {
                "filter[flexible-asset-type-id]": type_id,
            })
            if evidence["assets"]:
                raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_BREAKING_CHANGE_IN_USE")
    if inventory.remote_field_evidence:
        evidence["remote_asset_field_evidence"] = inventory.remote_field_evidence
    return evidence


def _body(state: _PreparedSchema) -> dict[str, Any] | None:
    if state.method == "DELETE":
        return None
    # The type POST/PATCH examples and validation contract use underscore
    # identifiers; direct field endpoint examples use dash identifiers.
    wire_type = "flexible_asset_types" if state.resource_type == _TYPE_KIND else _FIELD_KIND
    data = {"type": wire_type, "attributes": dict(state.attributes)}
    if state.fields:
        data["relationships"] = {"flexible-asset-fields": {"data": [
            {"type": "flexible_asset_fields", "attributes": dict(attrs)} for attrs in state.fields
        ]}}
    return {"data": data}


def _details(state):
    before = state.evidence.get("target", state.evidence.get("parent"))
    return {
        "type": state.resource_type, "scope": "account",
        "attributes_sha256": _sha(state.attributes), "fields_sha256": _sha(state.fields),
        "preimage_sha256": _sha(before["attributes"]) if before else None,
        "preimage_revision": before["attributes"]["updated-at"] if before else None,
        "dependencies_sha256": _sha(state.evidence),
        "delete_requested": state.method == "DELETE",
        "confirm_resource_id": state.resource_id if state.method == "DELETE" else None,
    }


def _parameters(state):
    return {
        "scope": "account",
        "flexible_asset_type_id": state.flexible_asset_type_id,
        "request_id_sha256": _sha(state.request_key),
        "inventory_page_limit": state.inventory_page_limit,
    }


def prepare_schema(writer, request: ConnectorRequest) -> ProviderPreparedExecution:
    cap, args = request.context.capability, request.arguments
    if cap not in SCHEMA_CAPABILITIES:
        raise ValueError("IT_GLUE_SCHEMA_CAPABILITY_NOT_APPROVED")
    organization_id = writer._scope(request.context, cap)
    if organization_id is not None or request.context.client_id is not None:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_ACCOUNT_SCOPE_REQUIRED")
    require_schema = getattr(writer.authorization, "require_schema_authorized", None)
    if not callable(require_schema):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_ACCOUNT_AUTHORITY_REQUIRED")
    require_schema(request.context)
    family, verb = cap.rsplit(".", 2)[-2:]
    kind = _TYPE_KIND if family == "type" else _FIELD_KIND
    required = {"request_id"}
    rid = type_id = None
    if verb != "create":
        required.add("resource_id")
        rid = _id(args.get("resource_id"), "SCHEMA_RESOURCE_ID")
    if family == "field":
        required.add("flexible_asset_type_id")
        type_id = _id(args.get("flexible_asset_type_id"), "SCHEMA_TYPE_ID")
    elif rid:
        type_id = rid
    attributes, fields = {}, []
    if verb == "delete":
        required |= {"confirm_resource_id", "delete_requested"}
        if args.get("delete_requested") is not True or _id(args.get("confirm_resource_id"), "DELETE_CONFIRM_ID") != rid:
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_EXPLICIT_DELETE_REQUIRED")
    else:
        required.add("attributes")
        attributes = _attributes(args.get("attributes"), kind=kind, create=verb == "create")
    if family == "type" and verb == "create":
        required.add("fields")
        raw = args.get("fields")
        if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
            raise ValueError("IT_GLUE_SCHEMA_FIELDS_INVALID")
        names = set()
        for index, item in enumerate(raw, 1):
            attrs = _attributes(item, kind=_FIELD_KIND, create=True)
            attrs.setdefault("order", index)
            _valid_field(attrs)
            if attrs["name"].casefold() in names:
                raise ValueError("IT_GLUE_SCHEMA_DUPLICATE_FIELD_NAME")
            names.add(attrs["name"].casefold())
            fields.append(attrs)
        if not any(item["show-in-list"] for item in fields):
            raise ValueError("IT_GLUE_SCHEMA_VISIBLE_FIELD_REQUIRED")
    optional = _GUARDS if not (family == "type" and verb == "create") else frozenset()
    if not required <= set(args) or set(args) - required - optional:
        raise ValueError("IT_GLUE_SCHEMA_FIELDS_NOT_APPROVED")
    request_key = args.get("request_id")
    if not isinstance(request_key, str) or not _REQUEST_KEY.fullmatch(request_key):
        raise ValueError("IT_GLUE_SCHEMA_REQUEST_ID_INVALID")
    headers, limit = writer._headers(request.context), _page_limit()
    evidence = _inspect(writer, kind=kind, verb=verb, rid=rid, type_id=type_id,
                        attrs=attributes, headers=headers, page_limit=limit)
    if optional:
        _guard(args, evidence.get("target", evidence.get("parent")))
    path = ("/flexible_asset_types" if family == "type" else
            "/flexible_asset_types/" + str(type_id) + "/relationships/flexible_asset_fields")
    if rid:
        path += "/" + str(rid)
    state = _PreparedSchema(
        context=request.context, capability=cap, method={"create": "POST", "update": "PATCH", "delete": "DELETE"}[verb],
        path=path, resource_type=kind, resource_id=rid, flexible_asset_type_id=type_id,
        request_key=request_key, attributes=attributes, fields=tuple(fields),
        headers=headers, evidence=evidence, inventory_page_limit=limit,
    )
    return ProviderPreparedExecution(
        provider_capability=cap, action_method=state.method,
        resource_type="documentation_flexible_asset_" + family,
        resource_identifier=str(rid) if rid else None, normalized_path=path,
        payload=_details(state), parameters=_parameters(state), opaque=state,
    )


def _event(writer, state, event, **details):
    writer.audit.record(event, state.context, {
        "provider": writer.provider_name, "resource_type": state.resource_type,
        "scope": "account", "resource_id": state.resource_id,
        "flexible_asset_type_id": state.flexible_asset_type_id,
        "request_id_sha256": _sha(state.request_key), **details,
    })


def _assert_preserved(before, observed, changed):
    for key, value in before.items():
        if key in changed or key in {"updated-at", "resource-url"}:
            continue
        if key == "name-key" and "name" in changed:
            continue
        if key == "show-in-menu" and "enabled" in changed:
            continue
        if observed.get(key) != value:
            raise RuntimeError("IT_GLUE_SCHEMA_UNRELATED_ATTRIBUTE_CHANGED")


def _observed_value(attrs, key):
    if key == "enabled" and "enabled" in attrs and "show-in-menu" in attrs:
        if attrs["enabled"] != attrs["show-in-menu"]:
            raise RuntimeError("IT_GLUE_SCHEMA_ENABLED_READBACK_AMBIGUOUS")
    return attrs.get("enabled", attrs.get("show-in-menu")) if key == "enabled" else attrs.get(key)


def execute_schema(writer, plan: ProviderPreparedExecution) -> ConnectorResult:
    state = plan.opaque
    if not isinstance(state, _PreparedSchema) or state.capability not in SCHEMA_CAPABILITIES:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PREPARED_STATE_INVALID")
    org = writer._scope(state.context, state.capability)
    if org is not None or state.context.client_id is not None:
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_ACCOUNT_SCOPE_REQUIRED")
    require_schema = getattr(writer.authorization, "require_schema_authorized", None)
    if not callable(require_schema):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_ACCOUNT_AUTHORITY_REQUIRED")
    require_schema(state.context)
    family, verb = state.capability.rsplit(".", 2)[-2:]
    if (plan.provider_capability != state.capability or plan.action_method != state.method
            or plan.resource_type != "documentation_flexible_asset_" + family
            or plan.resource_identifier != (str(state.resource_id) if state.resource_id else None)
            or normalize_provider_relative_path(plan.normalized_path) != normalize_provider_relative_path(state.path)
            or dict(plan.payload) != _details(state) or dict(plan.parameters) != _parameters(state)
            or dict(plan.symbolic_resolutions) or _page_limit() != state.inventory_page_limit):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_PREPARED_PLAN_TAMPERED")
    current = _inspect(writer, kind=state.resource_type, verb=verb, rid=state.resource_id,
                       type_id=state.flexible_asset_type_id, attrs=dict(state.attributes),
                       headers=state.headers, page_limit=state.inventory_page_limit)
    if _sha(current) != _sha(state.evidence):
        raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_STALE_PREIMAGE")
    before = state.evidence.get("target")
    performed = not (state.method == "PATCH" and all(
        _observed_value(before["attributes"], key) == value for key, value in state.attributes.items()))
    rid = state.resource_id
    key = _sha([state.context.organization_id, state.context.client_id, state.context.principal_id,
                state.capability, state.flexible_asset_type_id, rid, state.request_key])
    if state.method == "DELETE":
        # A different request ID/requester cannot repeat an uncertain deletion.
        key = _sha([state.context.organization_id, state.capability,
                    state.flexible_asset_type_id, rid])
    payload_digest = _sha(_body(state))
    if performed:
        if writer.creation_claims is None:
            raise ConnectorAuthorizationError("IT_GLUE_DURABLE_CREATE_CLAIM_MISSING")
        if writer.creation_claims.claim_once(key=key, payload_sha256=payload_digest) is not True:
            raise ConnectorAuthorizationError("IT_GLUE_SCHEMA_MUTATION_ALREADY_CLAIMED")
        _event(writer, state, "connector.mutation.requested", preimage_sha256=_details(state)["preimage_sha256"])
        try:
            response = writer.transport.request(
                method=state.method, url=writer.base_url + state.path, headers=state.headers,
                params=None, json=_body(state), timeout_seconds=20.0,
            )
            if state.method == "POST":
                item = response.get("data") if isinstance(response, Mapping) else None
                if not isinstance(item, Mapping) or str(item.get("type", "")).replace("_", "-") != state.resource_type:
                    raise RuntimeError("IT_GLUE_SCHEMA_CREATE_RESPONSE_INVALID")
                rid = _id(item.get("id"), "CREATED_SCHEMA_ID")
                # Keep the exact created ID available even when later verification fails.
                _event(writer, state, "connector.mutation.created", resource_id=rid, verification_pending=True)
        except Exception as exc:
            _event(writer, state, "connector.mutation.failed", resource_id=rid,
                   error_code=getattr(exc, "error_code", type(exc).__name__),
                   status_code=getattr(exc, "status_code", None), reconciliation_required=True)
            raise
    try:
        if state.method == "DELETE":
            try:
                writer._get(state.path, state.headers)
            except ConnectorTransportError as exc:
                if exc.status_code != 404:
                    raise
            else:
                raise RuntimeError("IT_GLUE_SCHEMA_DELETE_READBACK_MISMATCH")
            if family == "type":
                accessible_types = list_collection(writer, "/flexible_asset_types", state.headers)
                if any(str(item["id"]) == str(rid) for item in accessible_types):
                    raise RuntimeError("IT_GLUE_SCHEMA_DELETE_READBACK_MISMATCH")
            else:
                _record(writer, "/flexible_asset_types/" + str(state.flexible_asset_type_id),
                        _TYPE_KIND, state.flexible_asset_type_id, state.headers)
            observed = None
        else:
            path = state.path + "/" + str(rid) if state.method == "POST" else state.path
            observed = _record(writer, path, state.resource_type, rid, state.headers)
            if state.resource_type == _FIELD_KIND:
                _field_parent(observed, state.flexible_asset_type_id)
            if any(_observed_value(observed["attributes"], attr) != value for attr, value in state.attributes.items()):
                raise RuntimeError("IT_GLUE_SCHEMA_READBACK_MISMATCH")
            if before:
                _assert_preserved(before["attributes"], observed["attributes"], state.attributes)
        # A schema field mutation must preserve all the other fields. A type
        # creation verifies the entire nested schema independently, not just ID.
        if family == "field" or (family == "type" and state.method != "DELETE"):
            type_id = state.flexible_asset_type_id if family == "field" else rid
            fields = _Inventory(writer, state.headers, state.inventory_page_limit).list(
                "/flexible_asset_types/" + str(type_id) + "/relationships/flexible_asset_fields", _FIELD_KIND)
            for item in fields:
                _field_parent(item, type_id)
            if family == "type" and state.method == "POST":
                if len(fields) != len(state.fields):
                    raise RuntimeError("IT_GLUE_SCHEMA_CREATED_FIELDS_MISMATCH")
                for expected in state.fields:
                    matches = [item for item in fields if item["attributes"].get("name") == expected["name"]]
                    if len(matches) != 1 or any(matches[0]["attributes"].get(k) != v for k, v in expected.items()):
                        raise RuntimeError("IT_GLUE_SCHEMA_CREATED_FIELDS_MISMATCH")
            elif family == "type":
                prior = {str(item["id"]): item["attributes"] for item in state.evidence["fields"]}
                after = {str(item["id"]): item["attributes"] for item in fields}
                if set(prior) != set(after):
                    raise RuntimeError("IT_GLUE_SCHEMA_UNRELATED_FIELD_CHANGED")
                for field_id, attributes in prior.items():
                    _assert_preserved(attributes, after[field_id], {})
            else:
                prior = {str(item["id"]): item["attributes"] for item in state.evidence["fields"]}
                after = {str(item["id"]): item["attributes"] for item in fields}
                expected_ids = set(prior)
                if state.method == "POST":
                    if str(rid) in prior:
                        raise RuntimeError("IT_GLUE_SCHEMA_CREATE_REUSED_ID")
                    expected_ids.add(str(rid))
                if state.method == "DELETE":
                    expected_ids.discard(str(rid))
                if set(after) != expected_ids or any(after.get(key) != value for key, value in prior.items() if key != str(rid)):
                    raise RuntimeError("IT_GLUE_SCHEMA_UNRELATED_FIELD_CHANGED")
    except Exception as exc:
        _event(writer, state, "connector.mutation.verification_failed", resource_id=rid,
               error_code=getattr(exc, "error_code", type(exc).__name__),
               status_code=getattr(exc, "status_code", None), reconciliation_required=performed)
        raise
    if performed:
        mark = getattr(writer.creation_claims, "mark_verified", None)
        if callable(mark):
            mark(key=key, payload_sha256=payload_digest)
    _event(writer, state, "connector.mutation.verified", resource_id=rid, mutation_performed=performed,
           deleted=state.method == "DELETE")
    resource_url = observed["attributes"].get("resource-url") if observed else before["attributes"].get("resource-url")
    return ConnectorResult(
        capability=state.capability, provider=writer.provider_name,
        data={
            "resource_id": rid, "organization_id": None, "scope": "account",
            "flexible_asset_type_id": rid if family == "type" else state.flexible_asset_type_id,
            "resource_url": resource_url, "mutation_performed": performed,
            "deleted": state.method == "DELETE",
            "jasonVerification": {"readbackVerified": True, "verifiedFields": sorted(state.attributes),
                                  "deletionState": "not_found" if state.method == "DELETE" else None},
        }, evidence_ids=(f"it_glue:{state.resource_type}:{rid}",),
    )
