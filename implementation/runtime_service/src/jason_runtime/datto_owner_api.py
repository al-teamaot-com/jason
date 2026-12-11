"""Dormant source-only Datto RMM Owner OpenAPI adapter.

No registration or activation is performed here. Production introduction
requires independently verified Owner/Owner-group authorization, signed exact
Central Orchestrator plan and a dedicated appropriately scoped Datto identity.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit

from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorContext, ConnectorRequest,
    ConnectorResult, ConnectorTransportError, HttpTransport, SecretResolver,
)
from connectors.core.openapi_operation import OpenAPIOperation, compile_openapi_operation
from connectors.datto_rmm.auth import acquire_access_token, require_durable_credentials
from connectors.datto_rmm.execution_identity import DATTO_RMM_EXECUTION_LOGICAL_SECRET
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.evidence_sanitization import sanitize_evidence_tree
from orchestrator.execution_plan import normalize_provider_relative_path
from orchestrator.service import ProviderOutcomeIndeterminate

PROVIDER_CAPABILITY = "datto_rmm.owner.operation"
# Reuse AOT's existing Datto RMM RW execution API identity. Datto's API
# Security Level, not a Jason per-endpoint denylist, determines each operation.
DATTO_OWNER_LOGICAL_SECRET = DATTO_RMM_EXECUTION_LOGICAL_SECRET
SWAGGER_PATH = "/api/v3/api-docs/Datto-RMM"


class DattoOwnerUnverifiedMutation(ProviderOutcomeIndeterminate):
    """Provider write attempted, but independently confirmed outcome is unknown.

    Never retry automatically: repeating a create or update can duplicate
    effects. Separate audited recovery can reconcile the exact target.
    """
    error_code = "DATTO_OWNER_WRITE_UNVERIFIED"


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
    ) -> tuple[OpenAPIOperation, Mapping[str, Any]]:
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
        return selected, spec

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

    @staticmethod
    def _plan_payload(selected: OpenAPIOperation) -> dict[str, Any]:
        """Bind the complete payload without persisting passwords/variable values.

        The approved plan contains a cryptographic digest and field names, while
        the actual JSON survives only in the private connector envelope.
        """
        if selected.payload is None:
            return {}
        canonical = json.dumps(
            selected.payload, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
        return {
            "payload_sha256": sha256(canonical).hexdigest(),
            "payload_fields": sorted(selected.payload),
        }

    def prepare_governed_execution(self, request: ConnectorRequest) -> ProviderPreparedExecution:
        self._preflight(request)
        # All requests use the separate Jason execution identity, not a
        # technician's Datto credentials or the existing read-only secret.
        credentials = self._secrets.resolve(DATTO_OWNER_LOGICAL_SECRET, request.context)
        token = acquire_access_token(credentials=credentials)
        selected, _ = self._current_operation(request, credentials)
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
            payload=self._plan_payload(selected),
            parameters=material, symbolic_resolutions={},
            opaque=_PrivatePrepared(request=request, operation=selected,
                                    credentials=credentials, token=token),
        )

    def _collection_write_readback(
        self, *, spec: Mapping[str, Any], selected: OpenAPIOperation,
        root: str, headers: Mapping[str, str],
    ) -> dict[str, Any] | None:
        """Verify a declared singular mutation against its paginated collection.

        The route, collection field, and required pagination must all be in
        current vendor metadata. Never follow arbitrary nextPageUrl links or
        equate a partial page with absence (especially for DELETE).
        """
        template = selected.template
        parts = template.rstrip("/").split("/")
        item_field = None
        if parts[-1].startswith("{") and parts[-1].endswith("}") and len(parts) > 2:
            item_field = parts[-1][1:-1]
            singular = parts[-2]
            collection_template = "/".join(parts[:-2] + [singular + "s"])
            collection_path = "/".join(selected.path.split("/")[:-2] + [singular + "s"])
        else:
            singular = parts[-1]
            collection_template = template + "s"
            collection_path = selected.path + "s"
        if (not singular or "{" in singular or "}" in singular
            or not isinstance(spec.get("paths", {}).get(collection_template), Mapping)
            or "get" not in spec["paths"][collection_template]):
            return None
        get = spec["paths"][collection_template]["get"]
        query_fields = {
            p.get("name") for p in get.get("parameters", [])
            if isinstance(p, Mapping) and p.get("in") == "query"
        }
        if not {"page", "max"}.issubset(query_fields):
            return {"readbackVerified": False, "reason": "collection_pagination_not_declared"}
        collection_field = singular + "s"
        item_id = selected.path_arguments.get(item_field) if item_field else None
        expected = selected.payload if isinstance(selected.payload, Mapping) else {}
        expected_name = expected.get("name") if isinstance(expected.get("name"), str) else None
        if item_id is None and (selected.method != "PUT" or not expected_name):
            return {"readbackVerified": False, "reason": "collection_target_not_unique"}
        if item_id is not None and selected.method not in {"POST", "PUT", "DELETE"}:
            return {"readbackVerified": False, "reason": "collection_method_not_verified"}
        matched = []
        total = None
        seen = 0
        for page in range(30):  # bounded; never request unbounded provider pages
            try:
                observed = self._transport.request(
                    method="GET", url=root + "/api" + collection_path,
                    headers=headers, params={"page": page, "max": 100},
                    json=None, timeout_seconds=12.0,
                )
            except (ConnectorTransportError, TimeoutError, OSError, ValueError):
                return {"readbackVerified": False, "reason": "collection_readback_unavailable"}
            if not isinstance(observed, Mapping):
                return {"readbackVerified": False, "reason": "collection_page_invalid"}
            entries = observed.get(collection_field)
            details = observed.get("pageDetails")
            if (not isinstance(entries, list) or not isinstance(details, Mapping)
                or any(not isinstance(x, Mapping) for x in entries)
                or type(details.get("count")) is not int
                or type(details.get("totalCount")) is not int
                or details["count"] != len(entries) or details["totalCount"] < 0):
                return {"readbackVerified": False, "reason": "collection_page_invalid"}
            if total is None:
                total = details["totalCount"]
            if details["totalCount"] != total or seen + len(entries) > total:
                return {"readbackVerified": False, "reason": "collection_page_drift"}
            seen += len(entries)
            for row in entries:
                if (item_id is not None and str(row.get("id")) == str(item_id)
                    or item_id is None and row.get("name") == expected_name):
                    matched.append(row)
            if seen == total:
                break
            if not entries:
                return {"readbackVerified": False, "reason": "collection_pagination_incomplete"}
        if total is None or seen != total:
            return {"readbackVerified": False, "reason": "collection_pagination_incomplete"}
        if selected.method == "DELETE":
            return {
                "readbackVerified": not matched,
                "reason": ("collection_exact_item_absent" if not matched
                           else "collection_item_still_present"),
            }
        if len(matched) != 1:
            return {"readbackVerified": False, "reason": "collection_identity_not_unique"}
        missing = sorted(name for name, value in expected.items()
                         if name not in matched[0] or matched[0][name] != value)
        return {
            "readbackVerified": not missing,
            "reason": ("collection_expected_fields_confirmed" if not missing
                       else "collection_expected_fields_not_verified"),
            "fieldsNotVerified": missing,
        }

    def _write_readback(
        self, *, spec: Mapping[str, Any], selected: OpenAPIOperation,
        result: Any, root: str, headers: Mapping[str, str],
    ) -> dict[str, Any]:
        """One exact vendor-documented GET; no arbitrary URL or guessed success.

        Complex child relationships, jobs and deletes without an exact GET
        remain PENDING for independent provider verification. Never retry a
        mutating operation merely because its readback is unavailable.
        """
        paths = spec.get("paths", {})
        if not isinstance(paths, Mapping):
            return {"readbackVerified": False, "reason": "vendor_schema_unavailable"}
        read_path = selected.path
        template = selected.template
        item_target = None
        declared = paths.get(template)
        direct_get = isinstance(declared, Mapping) and "get" in declared
        if not direct_get:
            collection = self._collection_write_readback(
                spec=spec, selected=selected, root=root, headers=headers,
            )
            if collection is not None:
                return collection
            prefix = template.rstrip("/") + "/{"
            # Creation may return a durable UID and the vendor may declare an
            # item GET. Require exactly one direct child; never infer cross-site
            # relationships, non-idempotent components or arbitrary URL hops.
            options = [
                route for route, operations in paths.items()
                if (isinstance(route, str) and route.startswith(prefix)
                    and route.endswith("}") and route.count("/") == template.count("/") + 1
                    and isinstance(operations, Mapping) and "get" in operations)
            ]
            if selected.method not in {"PUT", "POST"} or len(options) != 1:
                return {"readbackVerified": False, "reason": "no_exact_provider_read_route"}
            if not isinstance(result, Mapping):
                return {"readbackVerified": False, "reason": "provider_identity_missing"}
            direct = options[0]
            parameter = direct[len(prefix):-1]
            item_target = result.get(parameter) or result.get("uid") or result.get("id")
            if not isinstance(item_target, (str, int)) or not str(item_target).strip():
                return {"readbackVerified": False, "reason": "provider_identity_missing"}
            if (str(item_target) in {".", ".."} or "/" in str(item_target)
                or "%" in str(item_target) or len(str(item_target)) > 512):
                return {"readbackVerified": False, "reason": "provider_identity_invalid"}
            read_path = selected.path.rstrip("/") + "/" + quote(str(item_target), safe="")
        elif selected.path_arguments:
            item_target = next(iter(selected.path_arguments.values()))
        try:
            observed = self._transport.request(
                method="GET", url=root + "/api" + read_path,
                headers=headers, params=None, json=None, timeout_seconds=12.0,
            )
        except ConnectorTransportError as error:
            if error.status_code == 404 and selected.method == "DELETE" and direct_get:
                return {"readbackVerified": True, "reason": "exact_provider_item_absent"}
            return {"readbackVerified": False, "reason": "provider_readback_http_error"}
        except (TimeoutError, OSError, ValueError):
            return {"readbackVerified": False, "reason": "provider_readback_unavailable"}
        if selected.method == "DELETE":
            return {"readbackVerified": False, "reason": "target_still_readable"}
        if not isinstance(observed, Mapping):
            return {"readbackVerified": False, "reason": "provider_readback_not_object"}
        item = observed.get("item", observed)
        if not isinstance(item, Mapping):
            return {"readbackVerified": False, "reason": "provider_readback_missing_item"}
        if item_target is not None and not any(
            str(item.get(field)) == str(item_target)
            for field in ("uid", "id", *selected.path_arguments.keys())
        ):
            return {"readbackVerified": False, "reason": "provider_readback_identity_mismatch"}
        body = selected.payload or {}
        if not isinstance(body, Mapping) or not body:
            return {"readbackVerified": False, "reason": "provider_readback_no_expected_fields"}
        not_verified = sorted(field for field, value in body.items()
                              if field not in item or item[field] != value)
        return {
            "readbackVerified": not not_verified,
            "reason": "provider_fields_confirmed" if not not_verified
                      else "provider_fields_mismatch_or_hidden",
            "fieldsNotVerified": not_verified,
        }

    def execute_governed_execution(self, prepared: ProviderPreparedExecution) -> ConnectorResult:
        opaque = prepared.opaque
        if not isinstance(opaque, _PrivatePrepared):
            raise PermissionError("DATTO_OWNER_EXECUTION_ENVELOPE_INVALID")
        request = opaque.request
        self._preflight(request)
        selected, spec = self._current_operation(request, opaque.credentials)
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
            dict(prepared.payload) != self._plan_payload(selected) or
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
            # A completed HTTP 401/403 is a definitive Datto rejection of
            # this request. It may reflect API Security Level, expired keys or
            # provider throttling; it is not a missing Jason operation.
            if (isinstance(exc, ConnectorTransportError)
                and exc.status_code in (401, 403)):
                self._audit.record("connector.provider_denied", request.context, {
                    "provider": self.provider_name, "operation": selected.operation_id,
                    "method": selected.method, "http_status": exc.status_code,
                    "provider_attempts": 1, "automatic_retry": False,
                })
                raise ConnectorAuthorizationError(
                    f"DATTO_PROVIDER_HTTP_{exc.status_code}"
                ) from exc
            # For other failed writes, the provider may have changed state.
            # Preserve the consumed signed approval and never retry the write.
            # Never capture provider bodies, credentials or JSON values.
            self._audit.record(
                "connector.indeterminate" if selected.action else "connector.failed",
                request.context, {
                    "provider": self.provider_name, "operation": selected.operation_id,
                    "method": selected.method, "error_type": type(exc).__name__,
                    "provider_attempts": 1, "automatic_retry": False,
                },
            )
            if selected.action:
                raise DattoOwnerUnverifiedMutation(
                    "Datto write was attempted, but the provider outcome is unknown."
                ) from exc
            raise
        verification = (
            {"readbackVerified": True, "reason": "provider_read"}
            if not selected.action else
            self._write_readback(
                spec=spec, selected=selected, result=result, root=root, headers=headers,
            )
        )
        if selected.action and verification["readbackVerified"] is not True:
            self._audit.record("connector.indeterminate", request.context, {
                "provider": self.provider_name, "operation": selected.operation_id,
                "method": selected.method, "reason": verification.get("reason"),
                "provider_attempts": 1, "automatic_retry": False,
            })
            raise DattoOwnerUnverifiedMutation(
                "Datto accepted a mutating request but its final state was not verified."
            )
        self._audit.record("connector.completed", request.context, {
            "provider": self.provider_name, "operation": selected.operation_id,
            "method": selected.method, "provider_attempts": 1,
            "readback_verified": verification["readbackVerified"],
        })
        # Sanitize BEFORE the result reaches the orchestration ledger,
        # evidence cache, approval transport, or MCP projection. Existing
        # provider-neutral sanitizer covers credential keys and secret
        # name/value records without per-vendor response schemas.
        safe_response = sanitize_evidence_tree(result)
        return ConnectorResult(
            capability=PROVIDER_CAPABILITY, provider=self.provider_name,
            data={
                "providerResponse": safe_response,
                "jasonVerification": {
                    "providerResponseProtected": safe_response != result,
                    "providerAccepted": True,
                    "verificationKind": ("provider_read" if not selected.action
                                         else "provider_write"),
                    "operation": selected.operation_id,
                    "schemaDigest": selected.schema_digest,
                    **verification,
                },
            },
            warnings=(() if verification["readbackVerified"] else
                      ("DATTO_OWNER_WRITE_REQUIRES_INDEPENDENT_READBACK",)),
        )

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        # A generic direct connector.execute must never bypass exact approval.
        raise ConnectorAuthorizationError("DATTO_OWNER_CENTRAL_EXECUTION_PLAN_REQUIRED")