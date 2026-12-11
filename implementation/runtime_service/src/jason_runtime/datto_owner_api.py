"""Dormant source-only Datto RMM Owner OpenAPI adapter.

No registration or activation is performed here. Production introduction
requires independently verified Owner/Owner-group authorization, signed exact
Central Orchestrator plan and a dedicated appropriately scoped Datto identity.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorContext, ConnectorRequest,
    ConnectorResult, HttpTransport, SecretResolver,
)
from connectors.core.openapi_operation import OpenAPIOperation, compile_openapi_operation
from connectors.datto_rmm.auth import acquire_access_token, require_durable_credentials
from connectors.datto_rmm.execution_identity import (
    DATTO_RMM_EXECUTION_LOGICAL_SECRET,
)
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path

PROVIDER_CAPABILITY = "datto_rmm.owner.operation"
SWAGGER_PATH = "/api/v3/api-docs/Datto-RMM"


@dataclass(frozen=True, slots=True)
class _PrivatePrepared:
    request: ConnectorRequest
    operation: OpenAPIOperation
    credentials: Mapping[str, str]
    token: Any


class DattoRmmOwnerOpenAPIConnector:
    """One runtime executor for any OAS-declared operation, never a URL proxy.

    Callers must enter through Central Orchestrator's exact-plan, independent
    Owner authority and approval checks. It does not grant those permissions.
    """

    provider_name = "datto_rmm"
    capabilities = frozenset({PROVIDER_CAPABILITY})

    def __init__(
        self, *, secrets: SecretResolver, transport: HttpTransport, audit: AuditSink,
        owner_authority: Callable[[ConnectorContext], bool] | None = None,
        operation_authority: Callable[[ConnectorContext, OpenAPIOperation], bool] | None = None,
    ) -> None:
        self._secrets = secrets
        self._transport = transport
        self._audit = audit
        # This must be injected from Jason trusted identity and direct Owner-group
        # membership resolution, not from request attributes or email text.
        self._owner_authority = owner_authority
        # Existing exact-action hazard policy must independently authorize
        # high-risk operation identity, targets and effect; no implicit write
        # permission follows from Owner membership alone.
        self._operation_authority = operation_authority

    @staticmethod
    def _root_url(credentials: Mapping[str, str]) -> str:
        require_durable_credentials(credentials)
        url = credentials["api_url"].rstrip("/")
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname
            or not parts.hostname.endswith("-api.centrastage.net")
            or parts.path not in ("", "/api")
            or parts.username or parts.password or parts.port is not None
            or parts.query or parts.fragment):
            raise PermissionError("DATTO_OWNER_PROVIDER_ZONE_INVALID")
        return url[:-4] if url.endswith("/api") else url

    def _current_operation(
        self, request: ConnectorRequest, credentials: Mapping[str, str],
    ) -> OpenAPIOperation:
        base = self._root_url(credentials)
        # Never include bearer credentials on the public schema retrieval.
        spec = self._transport.request(
            method="GET", url=base + SWAGGER_PATH,
            headers={"Accept": "application/json"}, params=None, json=None,
            timeout_seconds=15.0,
        )
        if not isinstance(spec, Mapping):
            raise PermissionError("DATTO_OWNER_OPENAPI_SCHEMA_UNAVAILABLE")
        selected = compile_openapi_operation(
            spec=spec, api_url=base + "/api",
            arguments=request.arguments, expected_host_suffix="-api.centrastage.net",
        )
        # Binary/streaming response operations require an independently
        # authorized bytes transport; never pretend JSON transport covers them.
        if selected.method == "GET" and selected.response_media_type != "application/json":
            raise PermissionError("DATTO_OWNER_BINARY_RESPONSE_NOT_SUPPORTED")
        if selected.payload is not None and not isinstance(selected.payload, Mapping):
            raise PermissionError("DATTO_OWNER_JSON_OBJECT_REQUIRED")
        return selected

    def _preflight(self, request: ConnectorRequest) -> None:
        if request.context.capability != PROVIDER_CAPABILITY:
            raise ConnectorAuthorizationError("DATTO_OWNER_CAPABILITY_MISMATCH")
        if (request.context.mode != "execute"
            or request.context.requester_kind != "human"
            or request.context.organization_id != "aot"
            or request.context.client_id is not None):
            raise ConnectorAuthorizationError("DATTO_OWNER_UNSCOPED_HUMAN_REQUIRED")
        if (self._owner_authority is None
            or self._owner_authority(request.context) is not True):
            raise ConnectorAuthorizationError("DATTO_OWNER_VERIFIED_MEMBERSHIP_REQUIRED")

    def _require_operation_authority(
        self, context: ConnectorContext, selected: OpenAPIOperation,
    ) -> None:
        # The adapter is strictly fail-closed until the trusted central policy
        # is wired. A GET still needs Owner identity but no write approval.
        if selected.action and (
            self._operation_authority is None
            or self._operation_authority(context, selected) is not True
        ):
            raise ConnectorAuthorizationError(
                "DATTO_OWNER_OPERATION_RISK_POLICY_REQUIRED"
            )

    def prepare_governed_execution(self, request: ConnectorRequest) -> ProviderPreparedExecution:
        self._preflight(request)
        # All requests use the separate Jason execution identity, not a
        # technician's Datto credentials or the existing read-only secret.
        credentials = self._secrets.resolve(DATTO_RMM_EXECUTION_LOGICAL_SECRET, request.context)
        token = acquire_access_token(credentials=credentials)
        selected = self._current_operation(request, credentials)
        self._require_operation_authority(request.context, selected)
        material = {
            "operation_id": selected.operation_id,
            "template": selected.template,
            "path_arguments": selected.path_arguments,
            "query_arguments": selected.query_arguments,
            "schema_digest": selected.schema_digest,
            "execution_auth_mode": "jason_managed",
        }
        return ProviderPreparedExecution(
            provider_capability=PROVIDER_CAPABILITY,
            action_method=selected.method,
            resource_type="datto_rmm_openapi_operation",
            resource_identifier=next(iter(map(str, selected.path_arguments.values())), None),
            normalized_path="/api" + selected.path,
            payload=dict(selected.payload or {}),
            parameters=material, symbolic_resolutions={},
            opaque=_PrivatePrepared(request=request, operation=selected,
                                    credentials=credentials, token=token),
        )

    def execute_governed_execution(self, prepared: ProviderPreparedExecution) -> ConnectorResult:
        opaque = prepared.opaque
        if not isinstance(opaque, _PrivatePrepared):
            raise PermissionError("DATTO_OWNER_EXECUTION_ENVELOPE_INVALID")
        request = opaque.request
        self._preflight(request)
        selected = self._current_operation(request, opaque.credentials)
        self._require_operation_authority(request.context, selected)
        expected = {
            "operation_id": selected.operation_id,
            "template": selected.template,
            "path_arguments": selected.path_arguments,
            "query_arguments": selected.query_arguments,
            "schema_digest": selected.schema_digest,
            "execution_auth_mode": "jason_managed",
        }
        if (selected != opaque.operation or
            prepared.provider_capability != PROVIDER_CAPABILITY or
            prepared.action_method != selected.method or
            prepared.resource_type != "datto_rmm_openapi_operation" or
            prepared.normalized_path != normalize_provider_relative_path("/api" + selected.path) or
            prepared.resource_identifier != next(iter(map(str, selected.path_arguments.values())), None) or
            dict(prepared.parameters) != expected or
            dict(prepared.payload) != dict(selected.payload or {}) or
            dict(prepared.symbolic_resolutions)):
            raise PermissionError("DATTO_OWNER_EXECUTION_PLAN_DRIFT")
        root = self._root_url(opaque.credentials)
        headers = {
            "Authorization": f"{opaque.token.token_type} {opaque.token.access_token}",
            "Accept": "application/json",
        }
        self._audit.record("connector.requested", request.context, {
            "provider": self.provider_name, "operation": selected.operation_id,
            "method": selected.method, "schema_digest": selected.schema_digest,
        })
        # One provider attempt. No retries on unknown mutating outcomes.
        try:
            result = self._transport.request(
                method=selected.method, url=root + "/api" + selected.path,
                headers=headers, params=selected.query_arguments or None,
                json=selected.payload if selected.payload is not None else None,
                timeout_seconds=20.0,
            )
            if not isinstance(result, (Mapping, list)):
                raise ValueError("DATTO_OWNER_RESULT_TYPE_UNSUPPORTED")
        except Exception as exc:
            # Never capture provider bodies, authorization tokens or payload
            # values in failure audit. Unknown write outcome is not retried.
            self._audit.record("connector.failed", request.context, {
                "provider": self.provider_name, "operation": selected.operation_id,
                "method": selected.method, "error_type": type(exc).__name__,
                "provider_attempts": 1,
            })
            raise
        self._audit.record("connector.completed", request.context, {
            "provider": self.provider_name, "operation": selected.operation_id,
            "method": selected.method, "provider_attempts": 1,
        })
        return ConnectorResult(
            capability=PROVIDER_CAPABILITY, provider=self.provider_name,
            data={
                "providerResponse": result,
                "jasonVerification": {
                    "providerAccepted": True,
                    "readbackVerified": not selected.action,
                    "verificationKind": ("provider_read" if not selected.action
                                         else "provider_write_accepted_readback_pending"),
                    "operation": selected.operation_id,
                    "schemaDigest": selected.schema_digest,
                },
            },
            warnings=(() if not selected.action else
                      ("DATTO_OWNER_WRITE_REQUIRES_INDEPENDENT_READBACK",)),
        )

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        # A generic direct connector.execute must never bypass exact approval.
        raise ConnectorAuthorizationError("DATTO_OWNER_CENTRAL_EXECUTION_PLAN_REQUIRED")