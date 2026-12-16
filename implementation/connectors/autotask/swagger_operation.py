"""Resolve any vendor-declared Autotask Swagger operation into an exact request.

The user selects an immutable vendor operationId, NOT an HTTP method, URL,
host, header or path. The provider zone is discovered by the existing connector.
This contract is source-only and requires independent Owner authority, Central
Orchestrator exact-plan approval and service-account permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

_OP = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,159}\Z")
_PARAM = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}\Z")
_TEMPLATE = re.compile(r"/(?:V[1-9][0-9]*\.[0-9]+/(?:[A-Za-z0-9_./{}-])+|VersionInformation)\Z")
_PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
_VERBS = {"get", "post", "put", "patch", "delete"}


@dataclass(frozen=True, slots=True)
class SwaggerOperation:
    operation_id: str
    method: str
    template: str
    path: str
    path_args: dict[str, Any]
    query: dict[str, Any]
    body: dict[str, Any] | None
    signature: str
    tag: str
    read_only_fields: frozenset[str]
    singleton: bool
    is_read: bool
    member_field: str | None


def is_query(method: str, definition: Mapping[str, Any]) -> bool:
    """Autotask also declares command operations under GET."""
    name = definition.get("operationId", "").rsplit("_", 1)[-1]
    schema = definition.get("responses", {}).get("200", {}).get("schema", {})
    if schema.get("$ref") == "#/definitions/OperationResultModel":
        return False
    if method == "post":
        return name in {"Query", "QueryCount"}
    return method == "get" and (name.startswith(("Query", "UrlParameterQuery"))
                                or name in {"Read", "Get", "ApiVersionInformation"})


def _object(value: object, code: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping) or not all(
        isinstance(k, str) and _PARAM.fullmatch(k) for k in value
    ):
        raise ValueError(code)
    return dict(value)


def _value(value: Any, schema: Mapping[str, Any], defs: Mapping[str, Any], depth: int = 0):
    """Constrain arguments with the vendor schema, not a hand-written field list."""
    if depth > 16:
        raise ValueError("AUTOTASK_SWAGGER_SCHEMA_RECURSION")
    ref = schema.get("$ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref.startswith("#/definitions/"):
            raise ValueError("AUTOTASK_SWAGGER_SCHEMA_REF_INVALID")
        name = ref[len("#/definitions/"):]
        sub = defs.get(name)
        if not isinstance(sub, Mapping):
            raise ValueError("AUTOTASK_SWAGGER_SCHEMA_REF_UNKNOWN")
        return _value(value, sub, defs, depth + 1)
    if value is None:
        return
    kind = schema.get("type")
    if kind == "object" or (kind is None and "properties" in schema):
        props = schema.get("properties", {})
        if not props and "additionalProperties" not in schema:
            # OpenAPI v2 sometimes describes polymorphic JSON scalars as an
            # untyped object; vendor validation remains authoritative.
            if isinstance(value, (dict, list, str, int, float, bool)):
                return
        if not isinstance(value, Mapping):
            raise ValueError("AUTOTASK_SWAGGER_BODY_OBJECT_REQUIRED")
        if not isinstance(props, Mapping):
            raise ValueError("AUTOTASK_SWAGGER_PROPERTIES_INVALID")
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if not isinstance(name, str):
                raise ValueError("AUTOTASK_SWAGGER_FIELD_NAME_INVALID")
            desc = props.get(name)
            if desc is None:
                if extra is False:
                    raise ValueError("AUTOTASK_SWAGGER_FIELD_NOT_IN_SCHEMA")
                desc = extra if isinstance(extra, Mapping) else {}
            if not isinstance(desc, Mapping):
                raise ValueError("AUTOTASK_SWAGGER_FIELD_SCHEMA_INVALID")
            _value(item, desc, defs, depth + 1)
    elif kind == "array":
        if not isinstance(value, list):
            raise ValueError("AUTOTASK_SWAGGER_ARRAY_REQUIRED")
        item_schema = schema.get("items", {})
        if not isinstance(item_schema, Mapping):
            raise ValueError("AUTOTASK_SWAGGER_ITEMS_INVALID")
        for child in value:
            _value(child, item_schema, defs, depth + 1)
    elif kind in {"integer", "number"}:
        if type(value) not in ((int,) if kind == "integer" else (int, float)):
            raise ValueError("AUTOTASK_SWAGGER_NUMBER_INVALID")
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError("AUTOTASK_SWAGGER_BOOLEAN_INVALID")
    elif kind == "string":
        if not isinstance(value, str):
            raise ValueError("AUTOTASK_SWAGGER_STRING_INVALID")
    elif kind not in (None, "file"):
        raise ValueError("AUTOTASK_SWAGGER_TYPE_UNSUPPORTED")
    possible = schema.get("enum")
    if possible is not None and value not in possible:
        raise ValueError("AUTOTASK_SWAGGER_ENUM_INVALID")


def resolve_swagger_operation(
    *, spec: Mapping[str, Any], api_url: str, arguments: Mapping[str, Any],
) -> SwaggerOperation:
    """Resolve one exact operationId and its parameter types from live Swagger."""
    if not isinstance(arguments, Mapping) or set(arguments) - {
        "operation_id", "path_arguments", "query_arguments", "payload", "next_page"
    }:
        raise ValueError("AUTOTASK_SWAGGER_UNRECOGNIZED_ARGUMENT")
    requested = arguments.get("operation_id")
    if not isinstance(requested, str) or not _OP.fullmatch(requested):
        raise ValueError("AUTOTASK_SWAGGER_OPERATION_ID_INVALID")
    parts = urlsplit(api_url)
    if (parts.scheme != "https" or not parts.hostname or parts.username or
            parts.password or parts.port is not None or parts.query or parts.fragment):
        raise PermissionError("AUTOTASK_SWAGGER_DISCOVERED_ZONE_INVALID")
    if (spec.get("swagger") != "2.0" or
            str(spec.get("host", "")).casefold() != parts.hostname.casefold() or
            str(spec.get("basePath", "")).casefold() != parts.path.rstrip("/").casefold()):
        raise PermissionError("AUTOTASK_SWAGGER_ZONE_MISMATCH")
    paths = spec.get("paths")
    definitions = spec.get("definitions")
    if not isinstance(paths, Mapping) or not isinstance(definitions, Mapping):
        raise PermissionError("AUTOTASK_SWAGGER_DOCUMENT_INVALID")
    matches: list[tuple[str, str, Mapping[str, Any]]] = []
    for route, methods in paths.items():
        if not isinstance(route, str) or not isinstance(methods, Mapping):
            raise PermissionError("AUTOTASK_SWAGGER_PATHS_INVALID")
        for method, definition in methods.items():
            if method in _VERBS and isinstance(definition, Mapping) and (
                definition.get("operationId") == requested
            ):
                matches.append((route, method, definition))
    if len(matches) != 1:
        raise PermissionError("AUTOTASK_SWAGGER_OPERATION_MISSING_OR_AMBIGUOUS")
    template, method, definition = matches[0]
    if not _TEMPLATE.fullmatch(template) or ".." in template or "//" in template:
        raise PermissionError("AUTOTASK_SWAGGER_PATH_INVALID")
    parameters = definition.get("parameters") or []
    if not isinstance(parameters, list):
        raise PermissionError("AUTOTASK_SWAGGER_PARAMETERS_INVALID")
    pfields, qfields, body = {}, {}, None
    for entry in parameters:
        if not isinstance(entry, Mapping):
            raise PermissionError("AUTOTASK_SWAGGER_PARAMETER_INVALID")
        where, name = entry.get("in"), entry.get("name")
        if where == "path":
            pfields[name] = entry
        elif where == "query":
            qfields[name] = entry
        elif where == "body":
            if body is not None:
                raise PermissionError("AUTOTASK_SWAGGER_MULTIPLE_BODIES")
            body = entry
        elif where not in {"header"}:
            raise PermissionError("AUTOTASK_SWAGGER_PARAMETER_LOCATION_INVALID")
    supplied_path = _object(arguments.get("path_arguments"), "AUTOTASK_SWAGGER_PATH_ARGUMENTS_INVALID")
    supplied_query = _object(arguments.get("query_arguments"), "AUTOTASK_SWAGGER_QUERY_ARGUMENTS_INVALID")
    if set(supplied_path) != set(_PLACEHOLDER.findall(template)) or set(supplied_path) != set(pfields):
        raise ValueError("AUTOTASK_SWAGGER_PATH_PARAMETERS_MISMATCH")
    if set(supplied_query) - set(qfields):
        raise ValueError("AUTOTASK_SWAGGER_QUERY_PARAMETERS_UNDECLARED")
    if any(x.get("required") is True and name not in supplied_query for name, x in qfields.items()):
        raise ValueError("AUTOTASK_SWAGGER_REQUIRED_QUERY_MISSING")
    path = template
    for name, value in supplied_path.items():
        param = pfields[name]
        _value(value, param, definitions)
        if value is None or (type(value) is int and value <= 0) or (
            isinstance(value, str) and (
                not value or "/" in value or "\\" in value or
                value in {".", ".."} or ".." in value or len(value) > 512
            )
        ):
            raise ValueError("AUTOTASK_SWAGGER_PATH_VALUE_INVALID")
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    for name, value in supplied_query.items():
        _value(value, qfields[name], definitions)
    # Autotask documents /query/next separately from Swagger. Rebuild that
    # suffix on this exact request. Never follow or accept a supplied URL.
    if "next_page" in arguments:
        cursor = arguments["next_page"]
        if (not template.endswith("/query") or not is_query(method, definition)
                or not isinstance(cursor, str) or not cursor.strip().startswith("{")
                or not isinstance(json.loads(cursor), dict)):
            raise ValueError("AUTOTASK_QUERY_CURSOR_INVALID")
        path += "/next"
        supplied_query["paging"] = cursor
    requested_body = arguments.get("payload")
    if body is None:
        if requested_body is not None:
            raise ValueError("AUTOTASK_SWAGGER_BODY_NOT_DECLARED")
        actual_body = None
    else:
        if requested_body is None and body.get("required") is True:
            raise ValueError("AUTOTASK_SWAGGER_BODY_REQUIRED")
        if requested_body is not None and not isinstance(requested_body, Mapping):
            # Existing Jason HttpTransport sends JSON Mapping documents.
            raise ValueError("AUTOTASK_SWAGGER_BODY_OBJECT_REQUIRED")
        if requested_body is not None:
            _value(requested_body, body.get("schema", {}), definitions)
        actual_body = dict(requested_body) if requested_body is not None else None
    # Bind precisely this action's declared input and transitive schemas.
    # Hashing every unrelated provider model would be slow and would make
    # harmless changes to other operations invalidate a reviewed action.
    related: dict[str, Any] = {}
    def collect(value):
        if isinstance(value, Mapping):
            ref = value.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/definitions/"):
                key = ref[len("#/definitions/"):]
                if key not in related and key in definitions:
                    related[key] = definitions[key]
                    collect(definitions[key])
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
    collect(definition)
    # A singleton's GET and PUT may describe different models. Only exclude
    # fields the provider explicitly defines on the read side alone.
    reader = paths[template].get("get", {}) if method == "put" else {}
    # Some relationship routes expose member IDs as an array on the parent
    # instead of documenting a separate item GET.
    member_field = None
    if method in {"post", "delete"} and "get" not in paths[template]:
        collection = template.rsplit("/", 1)[0] if method == "delete" else template
        parent, field = collection.rsplit("/", 1)
        candidate = paths.get(parent, {}).get("get", {})
        schema = candidate.get("responses", {}).get("200", {}).get("schema", {})
        parent_model = definitions.get(schema.get("$ref", "").removeprefix("#/definitions/"), schema)
        prop = parent_model.get("properties", {}).get(field, {})
        if (is_query("get", candidate) and prop.get("type") == "array"
                and prop.get("items", {}).get("type") == "integer"):
            reader, member_field = candidate, field
    collect(reader)
    signature = sha256(json.dumps(
        {"route": template, "method": method, "definition": definition,
         "definitions": related, **({"reader": reader} if reader else {})},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode()).hexdigest()
    tags = definition.get("tags") or []
    model = (body or {}).get("schema") or {}
    ref = model.get("$ref", "")
    if ref.startswith("#/definitions/"):
        model = definitions[ref.removeprefix("#/definitions/")]
    writable_model = model.get("properties", {})
    read_only = {k for k, field in writable_model.items()
                 if isinstance(field, Mapping) and field.get("readOnly") is True}
    read_schema = reader.get("responses", {}).get("200", {}).get("schema", {})
    reader_model = definitions.get(read_schema.get("$ref", "").removeprefix("#/definitions/"), read_schema)
    returned = reader_model.get("properties", {})
    singleton = ("id" in supplied_path and bool(returned) and "id" not in returned
                 and bool(writable_model) and set(writable_model) <= set(returned))
    if singleton:
        read_only.update(set(returned) - set(writable_model))
    return SwaggerOperation(
        operation_id=requested, method=method.upper(), template=template,
        path=path, path_args=supplied_path, query=supplied_query,
        body=actual_body, signature=signature,
        tag=str(tags[0]) if tags else "", read_only_fields=frozenset(read_only),
        singleton=singleton, is_read=is_query(method, definition), member_field=member_field,
    )
