"""Provider-neutral OpenAPI 3 operation compilation; never an arbitrary HTTP proxy.

Caller supplies a documented operation identity and typed parameters. A separate
governed executor must enforce human authority, client scope, provider identity,
signed exact-plan approval, audit and safe provider readback before any write.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

_METHODS = frozenset({"get", "post", "put", "patch", "delete"})
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}\Z")
_ROUTE = re.compile(r"/[A-Za-z0-9_/{.}-]+\Z")
_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")
_MAX_JSON_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class OpenAPIOperation:
    operation_id: str
    method: str
    template: str
    path: str
    path_arguments: dict[str, Any]
    query_arguments: dict[str, Any]
    payload: Any
    schema_digest: str
    response_media_type: str | None
    action: bool


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping) or not all(isinstance(k, str) and _FIELD.fullmatch(k) for k in value):
        raise ValueError(f"OPENAPI_{label}_INVALID")
    return dict(value)


def _resolve_reference(schema: Mapping[str, Any], components: Mapping[str, Any]) -> Mapping[str, Any]:
    ref = schema.get("$ref")
    if ref is None:
        return schema
    if not isinstance(ref, str) or not ref.startswith("#/components/schemas/"):
        raise PermissionError("OPENAPI_EXTERNAL_REFERENCE_DENIED")
    name = ref[len("#/components/schemas/"):]
    definitions = components.get("schemas")
    if not isinstance(definitions, Mapping) or name not in definitions:
        raise PermissionError("OPENAPI_UNKNOWN_REFERENCE")
    result = definitions[name]
    if not isinstance(result, Mapping):
        raise PermissionError("OPENAPI_INVALID_REFERENCE")
    return result


def _validate(value: Any, schema: Mapping[str, Any], components: Mapping[str, Any], depth: int = 0) -> None:
    if depth > 20:
        raise ValueError("OPENAPI_SCHEMA_DEPTH")
    if not isinstance(schema, Mapping):
        raise PermissionError("OPENAPI_SCHEMA_INVALID")
    schema = _resolve_reference(schema, components)
    if "$ref" in schema:
        return _validate(value, schema, components, depth + 1)
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("OPENAPI_ENUM_INVALID")
    if value is None:
        if schema.get("nullable") is True or schema.get("type") in (None, "null"):
            return
        raise ValueError("OPENAPI_NULL_DENIED")
    for constraint in ("allOf", "oneOf", "anyOf"):
        if constraint in schema:
            variants = schema[constraint]
            if not isinstance(variants, list) or not variants:
                raise PermissionError("OPENAPI_COMPOSITION_INVALID")
            if constraint == "allOf":
                for item in variants:
                    _validate(value, item, components, depth + 1)
            else:
                accepted = 0
                for item in variants:
                    try:
                        _validate(value, item, components, depth + 1)
                        accepted += 1
                    except (ValueError, PermissionError, TypeError):
                        pass
                if accepted == 0 or (constraint == "oneOf" and accepted != 1):
                    raise ValueError("OPENAPI_VARIANT_INVALID")
    kind = schema.get("type")
    if isinstance(kind, list):
        if "null" in kind and value is None:
            return
        kind = next((item for item in kind if item != "null"), None)
    if kind == "object" or (kind is None and ("properties" in schema or "additionalProperties" in schema)):
        if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
            raise ValueError("OPENAPI_OBJECT_REQUIRED")
        props = schema.get("properties", {})
        if not isinstance(props, Mapping):
            raise PermissionError("OPENAPI_PROPERTIES_INVALID")
        for name in schema.get("required", []):
            if name not in value:
                raise ValueError("OPENAPI_REQUIRED_FIELD_MISSING")
        for name, item in value.items():
            child = props.get(name)
            if child is None:
                child = schema.get("additionalProperties", True)
                if child is False:
                    raise ValueError("OPENAPI_UNDECLARED_FIELD")
                if child is True:
                    continue
            _validate(item, child, components, depth + 1)
    elif kind == "array":
        if not isinstance(value, list):
            raise ValueError("OPENAPI_ARRAY_REQUIRED")
        child = schema.get("items")
        if not isinstance(child, Mapping):
            raise PermissionError("OPENAPI_ARRAY_SCHEMA_INVALID")
        for item in value:
            _validate(item, child, components, depth + 1)
    elif kind == "integer" and type(value) is not int:
        raise ValueError("OPENAPI_INTEGER_REQUIRED")
    elif kind == "number" and type(value) not in (float, int):
        raise ValueError("OPENAPI_NUMBER_REQUIRED")
    elif kind == "boolean" and type(value) is not bool:
        raise ValueError("OPENAPI_BOOLEAN_REQUIRED")
    elif kind == "string" and not isinstance(value, str):
        raise ValueError("OPENAPI_STRING_REQUIRED")
    elif kind not in (None, "object", "array", "integer", "number", "boolean", "string"):
        raise PermissionError("OPENAPI_TYPE_UNSUPPORTED")
    if isinstance(value, str) and len(value) > 65536:
        raise ValueError("OPENAPI_STRING_TOO_LONG")
    if isinstance(value, (int, float)) and type(value) is not bool:
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError("OPENAPI_MINIMUM")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError("OPENAPI_MAXIMUM")


def compile_openapi_operation(
    *, spec: Mapping[str, Any], api_url: str, arguments: Mapping[str, Any],
    expected_host_suffix: str,
) -> OpenAPIOperation:
    """Compile a declared operation against the exact trusted provider server."""
    if not isinstance(arguments, Mapping) or set(arguments) - {
        "operation_id", "path_arguments", "query_arguments", "payload", "template"
    }:
        raise ValueError("OPENAPI_UNRECOGNIZED_ARGUMENT")
    operation_id = arguments.get("operation_id")
    if not isinstance(operation_id, str) or not _FIELD.fullmatch(operation_id):
        raise ValueError("OPENAPI_OPERATION_ID_INVALID")
    base = urlsplit(api_url)
    if (base.scheme != "https" or not base.hostname or base.username or base.password
        or base.port is not None or base.query or base.fragment
        or not base.hostname.endswith(expected_host_suffix)
        or not base.path.rstrip("/").endswith("/api")):
        raise PermissionError("OPENAPI_PROVIDER_URL_INVALID")
    servers = spec.get("servers")
    if (not isinstance(spec.get("openapi"), str)
        or not spec["openapi"].startswith("3.")
        or not isinstance(servers, list) or len(servers) == 0
        or not any(isinstance(item, Mapping) and item.get("url") == api_url.rstrip("/") for item in servers)):
        raise PermissionError("OPENAPI_SERVER_MISMATCH")
    paths = spec.get("paths")
    components = spec.get("components")
    if not isinstance(paths, Mapping) or not isinstance(components, Mapping):
        raise PermissionError("OPENAPI_DOCUMENT_INVALID")
    matches = []
    for route, verbs in paths.items():
        if not isinstance(route, str) or not isinstance(verbs, Mapping):
            raise PermissionError("OPENAPI_PATHS_INVALID")
        for method, declaration in verbs.items():
            if (method in _METHODS and isinstance(declaration, Mapping)
                and declaration.get("operationId") == operation_id):
                matches.append((route, method, declaration, verbs))
    template = arguments.get("template")
    if template is not None:
        if not isinstance(template, str):
            raise ValueError("OPENAPI_TEMPLATE_INVALID")
        matches = [entry for entry in matches if entry[0] == template]
    if len(matches) != 1:
        raise PermissionError("OPENAPI_OPERATION_NOT_UNIQUE_OR_UNKNOWN")
    route, method, declaration, path_item = matches[0]
    if (not _ROUTE.fullmatch(route) or not route.startswith("/v2/")
        or "//" in route or ".." in route or "%" in route):
        raise PermissionError("OPENAPI_OPERATION_PATH_DENIED")
    parameters = list(path_item.get("parameters") or []) + list(declaration.get("parameters") or [])
    if not all(isinstance(item, Mapping) for item in parameters):
        raise PermissionError("OPENAPI_PARAMETERS_INVALID")
    path_fields, query_fields = {}, {}
    for item in parameters:
        where, name = item.get("in"), item.get("name")
        if not isinstance(name, str) or not _FIELD.fullmatch(name):
            raise PermissionError("OPENAPI_PARAMETER_INVALID")
        if where == "path":
            path_fields[name] = item
        elif where == "query":
            query_fields[name] = item
        else:
            # Header and cookie inputs are never controlled by requesters.
            if item.get("required"):
                raise PermissionError("OPENAPI_REQUIRED_HEADER_UNSUPPORTED")
    path_args = _mapping(arguments.get("path_arguments"), "PATH_ARGUMENTS")
    query_args = _mapping(arguments.get("query_arguments"), "QUERY_ARGUMENTS")
    if set(path_args) != set(_TOKEN.findall(route)) or set(path_args) != set(path_fields):
        raise ValueError("OPENAPI_PATH_ARGUMENT_MISMATCH")
    if set(query_args) - set(query_fields):
        raise ValueError("OPENAPI_UNDECLARED_QUERY")
    if any(item.get("required") and name not in query_args for name, item in query_fields.items()):
        raise ValueError("OPENAPI_REQUIRED_QUERY_MISSING")
    result_path = route
    for name, value in path_args.items():
        _validate(value, path_fields[name].get("schema", {}), components)
        if (type(value) not in (str, int) or value in ("", ".", "..")
            or (isinstance(value, int) and value < 0)
            or any(item in str(value) for item in ("/", "\\", "%", "?", "#"))
            or ".." in str(value) or len(str(value)) > 512):
            raise ValueError("OPENAPI_PATH_VALUE_DENIED")
        result_path = result_path.replace("{" + name + "}", quote(str(value), safe=""))
    for name, value in query_args.items():
        item = query_fields[name]
        if item.get("style", "form") != "form" or item.get("explode", True) is not True:
            raise PermissionError("OPENAPI_QUERY_SERIALIZATION_UNSUPPORTED")
        _validate(value, item.get("schema", {}), components)
        if isinstance(value, (dict, list)):
            raise PermissionError("OPENAPI_COMPLEX_QUERY_UNSUPPORTED")
    body_decl = declaration.get("requestBody")
    payload = arguments.get("payload")
    if body_decl is None:
        if "payload" in arguments:
            raise ValueError("OPENAPI_UNDECLARED_PAYLOAD")
    else:
        if not isinstance(body_decl, Mapping):
            raise PermissionError("OPENAPI_REQUEST_BODY_INVALID")
        content = body_decl.get("content", {})
        if (not isinstance(content, Mapping) or "application/json" not in content
            or not isinstance(content["application/json"], Mapping)):
            raise PermissionError("OPENAPI_NON_JSON_PAYLOAD_UNSUPPORTED")
        if body_decl.get("required") is True and "payload" not in arguments:
            raise ValueError("OPENAPI_REQUIRED_PAYLOAD_MISSING")
        if "payload" in arguments:
            _validate(payload, content["application/json"].get("schema", {}), components)
    if payload is not None and len(json.dumps(payload, separators=(",", ":")).encode()) > _MAX_JSON_BYTES:
        raise ValueError("OPENAPI_PAYLOAD_TOO_LARGE")
    # Pin whole provider document. This errs on the safe side for drift in any
    # operation and prevents approval of a request under changed metadata.
    digest = sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    response = declaration.get("responses", {})
    success_content = next((v.get("content") for k, v in response.items()
                            if str(k).startswith("2") and isinstance(v, Mapping)), None)
    response_kind = ("application/json" if isinstance(success_content, Mapping)
                     and "application/json" in success_content else None)
    return OpenAPIOperation(
        operation_id=operation_id, method=method.upper(), template=route,
        path=result_path, path_arguments=path_args, query_arguments=query_args,
        payload=payload, schema_digest=digest, response_media_type=response_kind,
        action=method != "get",
    )