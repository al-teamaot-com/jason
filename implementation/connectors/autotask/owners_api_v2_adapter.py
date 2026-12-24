"""Autotask provider adapter for Owners API V2 (unregistered, source-only).

Reuses AOT's existing RW secret resolver, Autotask zone discovery, trusted
transport, vendor Swagger operation compiler and V2 passive metadata inventory.
It intentionally does not call any Jason governed mutation entry point.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from connectors.autotask.connector import AutotaskConnector
from connectors.core.connector_base import PreparedRequest
from connectors.autotask.impersonating_connector import AutotaskImpersonatingConnector
from connectors.autotask.swagger_discovery import discover_swagger_operations
from connectors.autotask.swagger_operation import resolve_swagger_operation
from connectors.core.contracts import (
    AuditSink, ConnectorContext, ConnectorRequest, HttpTransport, SecretResolver,
)

_PROVIDER_NAME = "autotask"
_RW_SECRET = "autotask.write"


class AutotaskOwnersApiV2:
    """Provider integration, not an endpoint-by-endpoint or capability registry."""

    def __init__(self, *, secrets: SecretResolver,
                 transport: HttpTransport, audit: AuditSink,
                 readback: Callable[..., dict[str, Any]] | None = None,
                 preflight: Callable[..., None] | None = None) -> None:
        self._secrets = secrets
        self._transport = transport
        self._readback = readback
        self._preflight = preflight
        self._connector = AutotaskConnector(
            secrets=secrets, transport=transport, audit=audit)

    def _trusted_contract(self, *, user_oid: str):
        try:
            if str(UUID(user_oid)) != user_oid or not UUID(user_oid).int:
                raise ValueError("noncanonical")
        except (TypeError, ValueError, AttributeError) as exc:
            raise PermissionError("OWNER_V2_AUTOTASK_SUBJECT_INVALID") from exc
        context = ConnectorContext(
            correlation_id="owner-v2-" + uuid4().hex,
            principal_id="person-entra-" + UUID(user_oid).hex,
            organization_id="aot", client_id=None,
            capability="autotask.entity.describe", mode="observe",
        )
        credentials = self._secrets.resolve(_RW_SECRET, context)
        base = self._connector.prepare_request(
            ConnectorRequest(context=context, arguments={"entity": "Tickets"}),
            credentials=credentials,
        )
        root = AutotaskImpersonatingConnector._api_root(base)
        parts = urlsplit(root)
        if (parts.scheme != "https" or not parts.hostname
                or not parts.hostname.casefold().endswith(".autotask.net")
                or parts.username or parts.password or parts.port is not None
                or parts.query or parts.fragment
                or parts.path.casefold().rstrip("/") != "/atservicesrest"):
            raise PermissionError("OWNER_V2_AUTOTASK_DISCOVERED_ZONE_INVALID")
        spec = self._transport.request(
            method="GET", url=root + "/swagger/docs/v1",
            headers={"Accept": "application/json"},
            params=None, json=None, timeout_seconds=base.timeout_seconds,
        )
        if not isinstance(spec, Mapping):
            raise PermissionError("OWNER_V2_AUTOTASK_SCHEMA_UNAVAILABLE")
        # Bind trust to the provider-discovered origin before any operation
        # is dispatched. Only vendor-declared paths can be used.
        discover_swagger_operations(spec=spec, api_url=root)
        return root, base, spec

    def discover(self, *, user_oid: str) -> tuple[dict[str, Any], ...]:
        root, _, spec = self._trusted_contract(user_oid=user_oid)
        operations = discover_swagger_operations(spec=spec, api_url=root)
        return tuple({
            "operationId": op.operation_id, "method": op.method,
            "template": op.template, "tag": op.tag, "summary": op.summary,
            "parameters": [dict(p) for p in op.parameters],
        } for op in operations)

    def execute(self, *, user_oid: str, operation_id: str,
                arguments: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(arguments, Mapping):
            raise ValueError("OWNER_V2_AUTOTASK_ARGUMENTS_INVALID")
        if "operation_id" in arguments:
            raise ValueError("OWNER_V2_AUTOTASK_OPERATION_ID_IN_PAYLOAD")
        root, base, spec = self._trusted_contract(user_oid=user_oid)
        selected = resolve_swagger_operation(
            spec=spec, api_url=root,
            arguments={"operation_id": operation_id, **dict(arguments)},
        )
        # Autotask declares some state-changing commands as GET. They cannot
        # inherit the normal read path or an unreviewed approval exemption.
        if selected.method == "GET" and not selected.is_read:
            raise PermissionError("OWNER_V2_GET_COMMAND_REQUIRES_RESTRICTED_REVIEW")
        prepared = PreparedRequest(
            method=selected.method, url=root + selected.path,
            headers=base.headers, params=selected.query or None,
            json=selected.body, timeout_seconds=base.timeout_seconds,
            audit_operation=selected.path,
        )
        if selected.method in {"PUT", "DELETE"}:
            if self._preflight is None:
                raise PermissionError("OWNER_V2_REQUIRED_PREFLIGHT_UNAVAILABLE")
            self._preflight(
                contract=spec, prepared=prepared, selected=selected)
        provider_response = self._transport.request(
            method=prepared.method, url=prepared.url,
            headers=prepared.headers, params=prepared.params,
            json=prepared.json, timeout_seconds=prepared.timeout_seconds,
        )
        # A successful HTTP write response is acceptance, never durable
        # verification. Reuse the already-tested runtime readback mechanics,
        # but NOT its governed mutation execution, approval or registry gate.
        is_read = selected.is_read
        evidence: dict[str, Any] = {
            "readbackVerified": False,
            "reason": "provider_read" if is_read else "readback_unavailable",
        }
        if not is_read and self._readback is not None:
            try:
                outcome = self._readback(
                    contract=spec, prepared=prepared,
                    selected=selected,
                    response=(provider_response
                              if isinstance(provider_response, Mapping) else {}),
                )
                if isinstance(outcome, Mapping):
                    evidence = dict(outcome)
            except Exception:
                # Never retry the accepted mutation after uncertain readback.
                evidence = {"readbackVerified": False,
                            "reason": "provider_readback_unavailable"}
        # Preserve the entire vendor result and pagination/relationship fields;
        # evidence is a separate namespace, never overwrites vendor content.
        return {
            "provider": _PROVIDER_NAME,
            "operationId": selected.operation_id,
            "method": selected.method,
            "schemaSignature": selected.signature,
            "providerResponse": provider_response,
            "providerResponded": True,
            "readbackVerified": evidence.get("readbackVerified") is True,
            "verificationStatus": (
                "provider_read" if is_read
                else "provider_write_readback_verified" if
                     evidence.get("readbackVerified") is True
                else "provider_write_readback_pending"
            ),
            "readback": evidence,
        }
