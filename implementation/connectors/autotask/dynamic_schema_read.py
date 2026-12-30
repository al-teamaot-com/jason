"""Source-bound dynamic Autotask GET query gate with live API schema proof.

An Autotask REST entity name is data, not a new capability. The sole governed
service.entity.search/read capability compiles all selectors. Query access and
filter/selection fields must be proven by this exact API account *immediately*
before the provider GET; no public index or stale cached grant can authorize it.
This v13 path is dormant until its immutable activation profile is selected.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import json
import os
import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from connectors.core.connector_base import PreparedRequest

DYNAMIC_READ_PROFILE = "itglue-autotask-entra-dynamic-schema-read-catalog-v13"
_ENTITY_NAME = re.compile(r"[A-Z][A-Za-z0-9]{1,79}\Z")
_FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")

# These existing specialist contracts must not be bypassed with a generic
# service-account query (attachments can carry binary content; labor must
# bind an exact ticket/company). Other entities need no per-entity functions.
_SPECIALIZED_GENERIC_EXCLUSIONS = frozenset({
    "TimeEntries", "TicketCharges",
    "TicketNotes",
})


def dynamic_read_enabled(entity: object) -> bool:
    return bool(
        isinstance(entity, str)
        and _ENTITY_NAME.fullmatch(entity)
        and os.getenv("JASON_PROVIDER_READ_ACTIVATION_PROFILE", "").strip()
            == DYNAMIC_READ_PROFILE
    )


def dynamic_generic_entity_eligible(entity: object) -> bool:
    return bool(
        dynamic_read_enabled(entity)
        and entity not in _SPECIALIZED_GENERIC_EXCLUSIONS
        and not entity.endswith(("Attachment", "Attachments"))
    )


# Conditional API access is NOT general permission. Only these child entities
# may enter the exact-parent proof path. Other Restricted entities stay denied.
_CONTRACT_SCOPED_ENTITIES = frozenset({
    "ContractServices", "ContractServiceUnits",
    "ContractServiceBundles", "ContractServiceBundleUnits",
})

_CONTRACT_SCOPED_READ_FIELDS = {
    "ContractServices": frozenset({"id", "contractID", "serviceID"}),
    "ContractServiceUnits": frozenset({"id", "contractID", "contractServiceID", "serviceID", "units", "startDate", "endDate"}),
    "ContractServiceBundles": frozenset({"id", "contractID", "serviceBundleID"}),
    "ContractServiceBundleUnits": frozenset({"id", "contractID", "contractServiceBundleID", "serviceBundleID", "units", "startDate", "endDate"}),
}


def restricted_contract_visible_fields(entity: str) -> frozenset[str]:
    return _CONTRACT_SCOPED_READ_FIELDS.get(entity, frozenset())


def restricted_contract_id(*, entity: str, info: Mapping[str, Any],
                           query: Mapping[str, Any]) -> int | None:
    """Require one exact contract parent; never allow broad Restricted reads."""
    if entity not in _CONTRACT_SCOPED_ENTITIES or (
        info.get("canQuery") is not True
        or info.get("userAccessForQuery") != "Restricted"
    ):
        return None
    selected = query.get("IncludeFields")
    if selected is not None and (
        not isinstance(selected, list) or "contractID" not in selected
        or any(not isinstance(k, str) or k not in restricted_contract_visible_fields(entity)
               for k in selected)
    ):
        return None
    clauses = query.get("filter")
    allowed = restricted_contract_visible_fields(entity)
    if not isinstance(clauses, list) or any(
        not isinstance(c, Mapping) or not isinstance(c.get("field"), str)
        or c["field"] not in allowed for c in clauses
    ):
        return None  # Hidden fields must not be usable as filter oracles.
    matches = [c for c in clauses if c["field"] == "contractID"]
    if len(matches) != 1 or matches[0].get("op") != "eq":
        return None
    value = matches[0].get("value")
    return value if type(value) is int and value > 0 else None


_OPTIONAL_LINKS = frozenset({"contractServiceID", "contractServiceBundleID"})


def _valid_contract_value(field: str, value: object) -> bool:
    if value is None:
        return field in _OPTIONAL_LINKS
    if field in {"startDate", "endDate"}:
        if not isinstance(value, str) or not 10 <= len(value) <= 40:
            return False
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
        return True
    if field == "units":
        return type(value) is int
    return type(value) is int and value > 0


@dataclass(frozen=True, kw_only=True)
class RestrictedContractQuery(PreparedRequest):
    """Carry the actual live parent proof on this request only."""

    entity: str
    contract_id: int

    def project_page(self, payload: Mapping[str, Any], *, previous_id: int = 0) -> dict[str, Any]:
        rows = payload.get("items") if isinstance(payload, Mapping) else None
        search = json.loads(self.params["search"])
        if not isinstance(rows, list) or len(rows) > search["MaxRecords"]:
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_ROW_SCOPE_MISMATCH")
        allowed = restricted_contract_visible_fields(self.entity)
        required = allowed.intersection(search.get("IncludeFields", allowed)) - _OPTIONAL_LINKS
        for clause in search["filter"]:
            if clause["field"] == "id" and clause["op"] == "gt":
                if type(clause.get("value")) is not int:
                    raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_CURSOR_INVALID")
                previous_id = max(previous_id, clause["value"])
        projected = []
        for row in rows:
            if (not isinstance(row, Mapping) or not required.issubset(row)
                    or row.get("contractID") != self.contract_id
                    or any(not _valid_contract_value(k, v) for k, v in row.items() if k in allowed)):
                raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_ROW_SCOPE_MISMATCH")
            if row["id"] <= previous_id:
                raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_CURSOR_INVALID")
            previous_id = row["id"]
            projected.append({k: v for k, v in row.items() if k in allowed})

        # Rebuild the envelope. Never forward provider extensions or caller-like
        # jasonPagination data. The bounded search generates its own telemetry.
        details = payload.get("pageDetails")
        if not isinstance(details, Mapping) or "nextPageUrl" not in details:
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_PAGE_INVALID")
        safe = {}
        for k in ("count", "requestCount"):
            if k in details:
                if type(details[k]) is not int or details[k] < 0:
                    raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_PAGE_INVALID")
                safe[k] = details[k]
        if safe.get("count") != len(rows):
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_PAGE_INVALID")
        nxt = details["nextPageUrl"]
        if nxt is not None:
            if not rows or not isinstance(nxt, str):
                raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_CONTINUATION_INVALID")
            safe["nextPageUrl"] = self._continuation(nxt)  # Internal only.
        return {"items": projected, "pageDetails": safe}

    def _continuation(self, url: str) -> str:
        # Existing origin/root validation also runs immediately before the GET.
        try:
            start = urlsplit(self.url)
            target = urlsplit(urljoin(self.url, url.strip()))
            args = parse_qs(target.query, strict_parsing=True, keep_blank_values=True,
                            max_num_fields=2)
            if (target.scheme != start.scheme or target.netloc != start.netloc
                    or target.path.lower() != start.path.lower() + "/next"
                    or target.fragment or not self.params
                    or set(args) not in ({"paging"}, {"paging", "search"})
                    or any(len(values) != 1 for values in args.values())
                    or not args["paging"][0]):
                raise ValueError
            # Reuse only the paging parameter. Send the original verified search.
            original = self.params["search"]
            if "search" in args and json.dumps(json.loads(args["search"][0]), sort_keys=True) != json.dumps(
                    json.loads(original), sort_keys=True):
                raise ValueError
            return self.url + "/next?" + urlencode({"paging": args["paging"][0], "search": original})
        except (KeyError, TypeError, ValueError, RecursionError):
            raise PermissionError("AUTOTASK_RESTRICTED_CONTRACT_CONTINUATION_INVALID") from None


def proven_queryable_fields(
    *,
    entity: str,
    entity_metadata: Mapping[str, Any],
    field_metadata: Mapping[str, Any],
    query: Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    """Validate v13 GET requests from live metadata, returning field descriptions.

    A queryable field is not necessarily a safe *disclosure*. The distinct
    Jason/JKD-001 source and response authorizers still decide that question.
    """
    if not dynamic_generic_entity_eligible(entity):
        raise PermissionError("AUTOTASK_DYNAMIC_ENTITY_NOT_ACTIVATED_OR_SPECIALIZED")
    info = entity_metadata.get("info", entity_metadata)
    if not isinstance(info, Mapping):
        raise PermissionError("AUTOTASK_DYNAMIC_SCHEMA_UNVERIFIED")
    # Datto REST metadata returns singular entity names (for example
    # ActionType from GET /ActionTypes/entityInformation). The trustworthy
    # route identifier is the strict entity path already sent to the API, not
    # this human/catalog display name. Require a bounded valid metadata name,
    # never falsely demand equal singular/plural spelling.
    metadata_name = info.get("name")
    if (not isinstance(metadata_name, str)
            or not _ENTITY_NAME.fullmatch(metadata_name)
            or info.get("canQuery") is not True
            or (info.get("userAccessForQuery") != "All"
                and restricted_contract_id(entity=entity, info=info, query=query) is None)):
        raise PermissionError("AUTOTASK_DYNAMIC_PROVIDER_QUERY_NOT_AUTHORIZED")
    raw_fields = field_metadata.get("fields")
    if (not isinstance(raw_fields, list) or not 1 <= len(raw_fields) <= 500
            or not all(isinstance(f, Mapping) for f in raw_fields)):
        raise PermissionError("AUTOTASK_DYNAMIC_FIELD_SCHEMA_UNVERIFIED")
    fields: dict[str, Mapping[str, Any]] = {}
    for field in raw_fields:
        name = field.get("name")
        if not isinstance(name, str) or not _FIELD_NAME.fullmatch(name):
            raise PermissionError("AUTOTASK_DYNAMIC_FIELD_SCHEMA_INVALID")
        if name in fields:
            raise PermissionError("AUTOTASK_DYNAMIC_FIELD_SCHEMA_AMBIGUOUS")
        fields[name] = field
    if "id" not in fields or fields["id"].get("isQueryable") is not True:
        raise PermissionError("AUTOTASK_DYNAMIC_ID_NOT_QUERYABLE")
    if set(query) - {"MaxRecords", "filter", "IncludeFields"}:
        raise PermissionError("AUTOTASK_DYNAMIC_QUERY_UNRECOGNIZED_KEYS")
    limit = query.get("MaxRecords")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise PermissionError("AUTOTASK_DYNAMIC_QUERY_LIMIT_INVALID")
    clauses = query.get("filter")
    if not isinstance(clauses, list) or not 1 <= len(clauses) <= 14:
        raise PermissionError("AUTOTASK_DYNAMIC_FILTER_INVALID")
    allowed_ops = frozenset({
        "eq", "noteq", "gt", "gte", "lt", "lte",
        "contains", "beginsWith", "endsWith",
        "exist", "notExist", "in", "notIn",
    })
    def scalar(v: object) -> bool:
        return type(v) in (int, float, bool) or (
            isinstance(v, str) and 0 < len(v.strip()) <= 512
        )
    for clause in clauses:
        if not isinstance(clause, Mapping) or set(clause) - {"field", "op", "value"}:
            raise PermissionError("AUTOTASK_DYNAMIC_FILTER_INVALID")
        field = clause.get("field")
        op = clause.get("op")
        if not isinstance(field, str) or field not in fields or fields[field].get("isQueryable") is not True:
            raise PermissionError("AUTOTASK_DYNAMIC_FILTER_FIELD_NOT_QUERYABLE")
        if op not in allowed_ops:
            raise PermissionError("AUTOTASK_DYNAMIC_FILTER_OPERATOR_NOT_APPROVED")
        value = clause.get("value")
        if op in {"exist", "notExist"}:
            if "value" in clause:
                raise PermissionError("AUTOTASK_DYNAMIC_FILTER_VALUE_INVALID")
        elif op in {"in", "notIn"}:
            if (not isinstance(value, list) or not 1 <= len(value) <= 30
                    or not all(scalar(x) for x in value)):
                raise PermissionError("AUTOTASK_DYNAMIC_FILTER_VALUE_INVALID")
        elif not scalar(value):
            raise PermissionError("AUTOTASK_DYNAMIC_FILTER_VALUE_INVALID")
    selected = query.get("IncludeFields")
    if selected is not None:
        if (not isinstance(selected, list) or not 1 <= len(selected) <= 32
                or "id" not in selected or len(set(map(str, selected))) != len(selected)
                or any(not isinstance(x, str) or x not in fields for x in selected)):
            raise PermissionError("AUTOTASK_DYNAMIC_SELECTED_FIELDS_INVALID")
    return fields
