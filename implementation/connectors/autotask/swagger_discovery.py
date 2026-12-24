"""Passive Owner API V2 operation inventory; existing Swagger resolver still compiles calls.

This module has no provider transport, credential access, Owner session or mutation
path. It imports the already-tested Autotask operation grammar rather than
creating another per-endpoint capability registry. Source-only until authorized.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .swagger_operation import _OP, _TEMPLATE, _VERBS


def _verified_swagger_document(
    *, spec: Mapping[str, Any], api_url: str,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Validate the vendor-zone binding for passive metadata discovery."""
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
    return paths, definitions


@dataclass(frozen=True, slots=True)
class SwaggerOperationDescriptor:
    """One vendor-declared operation. Not an Owner session or execution grant."""

    operation_id: str
    method: str
    template: str
    tag: str
    summary: str
    parameters: tuple[Mapping[str, Any], ...]


def discover_swagger_operations(
    *, spec: Mapping[str, Any], api_url: str,
) -> tuple[SwaggerOperationDescriptor, ...]:
    """Enumerate vendor operations without a Jason capability/operation allowlist.

    This is a passive schema inventory for Owners API V2. It does not execute
    requests, resolve credentials, authenticate humans or activate Admin Mode.
    Future operations appear on the next trusted Swagger document refresh.
    """
    paths, _ = _verified_swagger_document(spec=spec, api_url=api_url)
    seen: set[str] = set()
    operations: list[SwaggerOperationDescriptor] = []
    for template, methods in paths.items():
        if not isinstance(template, str) or not isinstance(methods, Mapping):
            raise PermissionError("AUTOTASK_SWAGGER_PATHS_INVALID")
        if not _TEMPLATE.fullmatch(template) or ".." in template or "//" in template:
            raise PermissionError("AUTOTASK_SWAGGER_PATH_INVALID")
        for method, definition in methods.items():
            if method == "parameters":
                continue  # Swagger may declare common path parameters.
            if method not in _VERBS:
                raise PermissionError("AUTOTASK_SWAGGER_METHOD_UNSUPPORTED")
            if not isinstance(definition, Mapping):
                raise PermissionError("AUTOTASK_SWAGGER_OPERATION_INVALID")
            operation_id = definition.get("operationId")
            if not isinstance(operation_id, str) or not _OP.fullmatch(operation_id):
                raise PermissionError("AUTOTASK_SWAGGER_OPERATION_ID_INVALID")
            if operation_id in seen:
                raise PermissionError("AUTOTASK_SWAGGER_OPERATION_AMBIGUOUS")
            seen.add(operation_id)
            params = definition.get("parameters") or []
            if not isinstance(params, list) or any(not isinstance(p, Mapping) for p in params):
                raise PermissionError("AUTOTASK_SWAGGER_PARAMETERS_INVALID")
            tags = definition.get("tags") or []
            if not isinstance(tags, list):
                raise PermissionError("AUTOTASK_SWAGGER_TAGS_INVALID")
            operations.append(SwaggerOperationDescriptor(
                operation_id=operation_id,
                method=method.upper(),
                template=template,
                tag=str(tags[0]) if tags else "",
                summary=str(definition.get("summary") or ""),
                parameters=tuple(dict(p) for p in params),
            ))
    return tuple(sorted(operations, key=lambda operation: operation.operation_id))
