"""Dormant governed IT Glue record creation and metadata/trait updates.

Source-only until a reviewed runtime composition registers it. No direct use of
this connector performs a write: J-102 prepare/bind/execute is mandatory.
Credential, requester ACL and client-to-organization identity are injected
through existing trusted interfaces; no read-only credential fallback exists.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorContext, ConnectorRequest,
    ConnectorResult, HttpTransport, SecretResolver, ConnectorTransportError,
)
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path

WRITE_SECRET = "it_glue.readwrite"
PROFILE_ENV = "JASON_IT_GLUE_RECORDS_RW_PROFILE"
PROFILE_VALUE = "governed-records-v1"
CONTENT_PROFILE_VALUE = "governed-records-content-v2"
ATTACHMENT_PROFILE_VALUE = "governed-records-attachments-v3"
NOTES_PROFILE_VALUE = "governed-records-notes-v4"
CRUD_PROFILE_VALUE = "governed-records-crud-v5"
CRUD_CAPABILITIES = frozenset({
    "it_glue.document.delete", "it_glue.flexible_asset.delete",
    "it_glue.flexible_asset.type.create", "it_glue.flexible_asset.type.update",
    "it_glue.flexible_asset.type.delete", "it_glue.flexible_asset.field.create",
    "it_glue.flexible_asset.field.update", "it_glue.flexible_asset.field.delete",
})
CAPABILITIES = frozenset({
    "it_glue.flexible_asset.create",
    "it_glue.flexible_asset.update",
    "it_glue.document.create",
    "it_glue.document.update",
    "it_glue.configuration.create",
})
_TYPES = {
    "it_glue.flexible_asset": ("flexible-assets", "flexible_assets"),
    "it_glue.document": ("documents", "documents"),
    "it_glue.configuration": ("configurations", "configurations"),
}
_BASE_URLS = frozenset({
    "https://api.itglue.com",
    "https://api.eu.itglue.com",
    "https://api.au.itglue.com",
})
_BAD_TRAIT_KEY = re.compile(
    r"password|secret|token|credential|api[-_]?key|private[-_]?key|"
    r"passphrase|recovery[-_]?key|mfa[-_]?seed", re.I,
)
_TRAIT_KEY = re.compile(r"^[a-z][a-z0-9-]{0,79}$")
_REQUEST_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{15,127}$")
_MAX_DOCUMENT_NAME = 200
_MAX_TRAIT_BYTES = 32000


class TrustedItGlueRecordWriteAuthority(Protocol):
    """Positive existing requester authorization and exact client mapping."""
    def require_authorized(self, context: ConnectorContext) -> None: ...
    def organization_id_for_client(self, *, client_id: str) -> int: ...
    def require_schema_authorized(self, context: ConnectorContext) -> None: ...


class DurableCreationClaim(Protocol):
    """Atomic durable no-retry claim; crashes/ambiguous results remain claimed."""
    def claim_once(self, *, key: str, payload_sha256: str) -> bool: ...


def _id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("IT_GLUE_" + label + "_INVALID")
    return int(value)


def _sha(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_DOCUMENT_NAME:
        raise ValueError("IT_GLUE_RECORD_NAME_INVALID")
    return value.strip()


def _traits(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not 1 <= len(value) <= 50:
        raise ValueError("IT_GLUE_TRAITS_INVALID")
    result: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not _TRAIT_KEY.fullmatch(key) or _BAD_TRAIT_KEY.search(key):
            raise ValueError("IT_GLUE_TRAIT_FIELD_DENIED")
        allowed_scalar = type(item) in (str, int, float, bool)
        allowed_list = (isinstance(item, list) and len(item) <= 100
                        and all(type(x) in (str, int, float, bool) for x in item))
        if not (allowed_scalar or allowed_list):
            raise ValueError("IT_GLUE_TRAIT_VALUE_INVALID")
        result[key] = item
    try:
        if len(json.dumps(result, allow_nan=False).encode("utf-8")) > _MAX_TRAIT_BYTES:
            raise ValueError("IT_GLUE_TRAITS_TOO_LARGE")
    except (TypeError, OverflowError) as exc:
        raise ValueError("IT_GLUE_TRAITS_INVALID") from exc
    return result


@dataclass(frozen=True, slots=True)
class _PreparedRecord:
    context: ConnectorContext
    capability: str
    method: str
    relative_path: str
    resource_type: str
    organization_id: int
    resource_id: int | None
    before_sha256: str | None
    before_revision: str | None
    desired_attributes: Mapping[str, Any] = field(repr=False)
    check_attributes: Mapping[str, Any] = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    request_key: str | None = field(default=None, repr=False)
    integrity: Mapping[str, Any] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class ItGlueGovernedRecordWriter:
    transport: HttpTransport
    credentials: SecretResolver
    authorization: TrustedItGlueRecordWriteAuthority
    audit: AuditSink
    creation_claims: DurableCreationClaim | None = None
    base_url: str = "https://api.itglue.com"

    provider_name = "it_glue"
    capabilities = CAPABILITIES | CRUD_CAPABILITIES | frozenset({
        'it_glue.document.section.create', 'it_glue.document.section.update',
        'it_glue.document.image.create',
        'it_glue.attachment.create', 'it_glue.attachment.update',
        'it_glue.configuration.update',
    })

    def __post_init__(self) -> None:
        if self.base_url not in _BASE_URLS:
            raise ValueError("IT_GLUE_PROVIDER_URL_NOT_ALLOWLISTED")

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        raise ConnectorAuthorizationError("IT_GLUE_J102_PLAN_REQUIRED")

    @staticmethod
    def _profile() -> str:
        profile = os.getenv(PROFILE_ENV, "").strip()
        if profile not in {PROFILE_VALUE, CONTENT_PROFILE_VALUE, ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE}:
            raise PermissionError("IT_GLUE_RECORD_WRITES_DISABLED")
        return profile

    def _scope(self, context: ConnectorContext, capability: str) -> int | None:
        profile = self._profile()
        if capability in CRUD_CAPABILITIES and profile != CRUD_PROFILE_VALUE:
            raise PermissionError("IT_GLUE_FULL_CRUD_PROFILE_REQUIRED")
        if (capability.startswith("it_glue.flexible_asset.type.")
                or capability.startswith("it_glue.flexible_asset.field.")):
            if (context.capability != capability or context.mode != "execute"
                    or context.organization_id != "aot" or context.client_id is not None
                    or not context.principal_id.strip()):
                raise ConnectorAuthorizationError("IT_GLUE_EXACT_ACCOUNT_SCOPE_REQUIRED")
            self.authorization.require_schema_authorized(context)
            return None
        if (capability.startswith("it_glue.document.section.")
                or capability.startswith("it_glue.document.image.")):
            if profile not in {CONTENT_PROFILE_VALUE, ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE}:
                raise PermissionError("IT_GLUE_DOCUMENT_CONTENT_PROFILE_REQUIRED")
        if capability.startswith("it_glue.attachment.") and profile not in {ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE}:
            raise PermissionError("IT_GLUE_ATTACHMENT_PROFILE_REQUIRED")
        if capability == "it_glue.configuration.update" and profile not in {NOTES_PROFILE_VALUE, CRUD_PROFILE_VALUE}:
            raise PermissionError("IT_GLUE_CONFIGURATION_NOTES_PROFILE_REQUIRED")
        if (context.capability != capability or context.mode != "execute"
                or context.organization_id != "aot"
                or not context.client_id or not context.principal_id.strip()):
            raise ConnectorAuthorizationError("IT_GLUE_EXACT_CLIENT_SCOPE_REQUIRED")
        self.authorization.require_authorized(context)
        return _id(
            self.authorization.organization_id_for_client(client_id=context.client_id),
            "ORGANIZATION",
        )

    def _headers(self, context: ConnectorContext) -> Mapping[str, str]:
        key = self.credentials.resolve(WRITE_SECRET, context).get("api_key")
        if not isinstance(key, str) or not key.strip():
            raise PermissionError("IT_GLUE_SEPARATE_WRITE_KEY_UNAVAILABLE")
        return {
            "x-api-key": key,
            "Accept": "application/vnd.api+json",
            "Content-Type": "application/vnd.api+json",
        }

    def _get(self, path: str, headers: Mapping[str, str]) -> Mapping[str, Any]:
        response = self.transport.request(
            method="GET", url=self.base_url + path, headers=headers,
            params=None, json=None, timeout_seconds=20.0,
        )
        data = response.get("data") if isinstance(response, Mapping) else None
        if not isinstance(data, Mapping):
            raise ConnectorAuthorizationError("IT_GLUE_PROVIDER_READ_INVALID")
        return data

    def _existing(self, path: str, kind: str, resource_id: int,
                  org_id: int, headers: Mapping[str, str]
                  ) -> tuple[Mapping[str, Any], str, str]:
        record = self._get(path, headers)
        attrs = record.get("attributes")
        if (record.get("type") != kind or str(record.get("id")) != str(resource_id)
                or not isinstance(attrs, Mapping)):
            raise ConnectorAuthorizationError("IT_GLUE_RECORD_IDENTITY_MISMATCH")
        try:
            observed_org = _id(attrs.get("organization-id", attrs.get("organization_id")),
                               "ORGANIZATION")
        except ValueError as exc:
            raise ConnectorAuthorizationError("IT_GLUE_ORGANIZATION_UNVERIFIED") from exc
        if observed_org != org_id:
            raise ConnectorAuthorizationError("IT_GLUE_CROSS_CLIENT_WRITE_DENIED")
        if attrs.get("restricted") is not False:
            raise ConnectorAuthorizationError("IT_GLUE_RESTRICTED_OR_UNKNOWN_RECORD")
        # These special-purpose records must not be silently rewritten by
        # an ordinary documentation plan, even if restricted is false.
        if (attrs.get("archived") is True or attrs.get("my-glue") is True
                or attrs.get("public") is True):
            raise ConnectorAuthorizationError("IT_GLUE_NONROUTINE_RECORD_DENIED")
        revision = attrs.get("updated-at")
        if not isinstance(revision, str) or not revision.strip():
            raise ConnectorAuthorizationError("IT_GLUE_REVISION_UNVERIFIED")
        return attrs, revision, _sha(attrs)

    def _validated_input(self, request: ConnectorRequest, org: int
                         ) -> tuple[str, str, str, int | None, dict[str, Any], str | None]:
        cap, a = request.context.capability, request.arguments
        v5 = self._profile() == CRUD_PROFILE_VALUE
        def traits(value):
            if v5:
                if not isinstance(value, Mapping) or not value:
                    raise ValueError("IT_GLUE_TRAITS_INVALID")
                # Schema validation and lossless merge follow the scoped read.
                return json.loads(json.dumps(dict(value), allow_nan=False))
            return _traits(value)
        if cap not in CAPABILITIES:
            raise ValueError("IT_GLUE_CAPABILITY_NOT_SUPPORTED")
        family, verb = cap.rsplit(".", 1)
        kind, route = _TYPES[family]
        if verb == "create":
            if cap == "it_glue.flexible_asset.create":
                required = {"flexible_asset_type_id", "traits", "request_id"}
                attrs = {"organization-id": org,
                         "flexible-asset-type-id": _id(a.get("flexible_asset_type_id"), "TYPE"),
                         "traits": traits(a.get("traits"))}
            elif cap == "it_glue.document.create":
                # A root-level native document needs no folder. A supplied
                # folder must still be independently checked for client scope.
                required = {"name", "request_id"}
                attrs = {"organization_id": org, "name": _name(a.get("name")),
                         "public": False, "is_uploaded": False}
                if "folder_id" in a:
                    required.add("folder_id")
                    attrs["document_folder_id"] = _id(a["folder_id"], "FOLDER")
            else:
                required = {"name", "configuration_type_id", "request_id"}
                attrs = {"name": _name(a.get("name")),
                         "configuration-type-id": _id(a.get("configuration_type_id"), "TYPE")}
            request_id = a.get("request_id")
            if not isinstance(request_id, str) or not _REQUEST_KEY.fullmatch(request_id):
                raise ValueError("IT_GLUE_CREATE_REQUEST_ID_INVALID")
            path = "/organizations/" + str(org) + "/relationships/" + route
            record_id = None
        else:
            required = {"resource_id", "traits"} if kind == "flexible-assets" else {"resource_id", "name"}
            record_id = _id(a.get("resource_id"), "RECORD")
            attrs = ({"traits": traits(a.get("traits"))} if kind == "flexible-assets"
                     else {"name": _name(a.get("name"))})
            request_id = None
            if v5:
                required.add("request_id")
                request_id = a.get("request_id")
                if not isinstance(request_id, str) or not _REQUEST_KEY.fullmatch(request_id):
                    raise ValueError("IT_GLUE_MUTATION_REQUEST_ID_INVALID")
            path = "/" + route + "/" + str(record_id)
        if set(a) != required:
            raise ValueError("IT_GLUE_RECORD_FIELDS_NOT_APPROVED")
        return verb.upper(), kind, path, record_id, attrs, request_id

    def _notes_adapter(self):
        # Reuse the existing exact-plan notes-only adapter, identity and
        # service credential. No direct API or alternate approval path.
        from connectors.it_glue.configuration_note_update import ItGlueConfigurationNoteUpdateConnector
        return ItGlueConfigurationNoteUpdateConnector(
            transport=self.transport, credentials=self.credentials,
            authorization=self.authorization, audit=self.audit,
            base_url=self.base_url,
        )

    def prepare_governed_execution(self, request: ConnectorRequest) -> ProviderPreparedExecution:
        cap = request.context.capability
        if cap in {"it_glue.document.delete", "it_glue.flexible_asset.delete"}:
            from connectors.it_glue.governed_record_delete import prepare_delete
            return prepare_delete(self, request)
        if cap in CRUD_CAPABILITIES:
            from connectors.it_glue.flexible_asset_schema_write import prepare_schema
            return prepare_schema(self, request)
        if cap in {'it_glue.document.section.create', 'it_glue.document.section.update'}:
            from connectors.it_glue.document_section_write import prepare_section
            return prepare_section(self, request)
        if cap == 'it_glue.document.image.create':
            from connectors.it_glue.document_image_write import prepare_image
            return prepare_image(self, request)
        if cap in {'it_glue.attachment.create', 'it_glue.attachment.update'}:
            from connectors.it_glue.governed_attachment_write import prepare_attachment
            return prepare_attachment(self, request)
        if cap == "it_glue.configuration.update":
            self._scope(request.context, cap)
            return self._notes_adapter().prepare_governed_execution(request)
        org = self._scope(request.context, cap)
        method, kind, path, resource_id, attrs, request_id = self._validated_input(request, org)
        headers = self._headers(request.context)
        v5 = self._profile() == CRUD_PROFILE_VALUE
        integrity: dict[str, Any] = {"profile": CRUD_PROFILE_VALUE} if v5 else {}
        previous_hash: str | None = None
        revision: str | None = None
        if method == "UPDATE":
            before, revision, previous_hash = self._existing(path, kind, resource_id, org, headers)
            if kind == "flexible-assets" and v5:
                from connectors.it_glue.record_integrity import prepare_traits
                attrs["traits"], integrity["schema"] = prepare_traits(
                    self, _id(before.get("flexible-asset-type-id"), "TYPE"),
                    attrs["traits"], before.get("traits"), org, headers)
            elif kind == "flexible-assets":
                prior_traits = before.get("traits")
                if not isinstance(prior_traits, Mapping):
                    raise ConnectorAuthorizationError("IT_GLUE_EXISTING_TRAITS_MISSING")
                # IT Glue PATCH replaces the entire traits object. Never send
                # unreviewed existing sensitive traits back in a merged write.
                if any(not isinstance(k, str) or _BAD_TRAIT_KEY.search(k)
                       for k in prior_traits):
                    raise ConnectorAuthorizationError("IT_GLUE_EXISTING_SENSITIVE_TRAITS_DENIED")
                # Provider returns complex Tag/Upload values as nested objects.
                # Never reserialize these resource links or secret-like fields.
                if any(not (type(v) in (str, int, float, bool) or
                            (isinstance(v, list) and all(
                                type(x) in (str, int, float, bool) for x in v)))
                       for v in prior_traits.values()):
                    raise ConnectorAuthorizationError("IT_GLUE_UNSAFE_EXISTING_TRAITS")
                attrs["traits"] = _traits({**prior_traits, **attrs["traits"]})
            http_method = "PATCH"
        else:
            # Confirm the path's organization exists; caller cannot choose an org ID.
            root = self._get("/organizations/" + str(org), headers)
            if root.get("type") != "organizations" or str(root.get("id")) != str(org):
                raise ConnectorAuthorizationError("IT_GLUE_CLIENT_ORGANIZATION_UNVERIFIED")
            if cap == "it_glue.document.create" and "document_folder_id" in attrs:
                # A named folder must belong to the same verified client.
                folder_id = attrs["document_folder_id"]
                folder = self._get("/organizations/" + str(org) +
                                   "/relationships/document_folders/" + str(folder_id),
                                   headers)
                folder_attrs = folder.get("attributes")
                if (str(folder.get("id")) != str(folder_id)
                        or folder.get("type") not in {"document-folders", "document_folders"}
                        or not isinstance(folder_attrs, Mapping)):
                    raise ConnectorAuthorizationError("IT_GLUE_DOCUMENT_FOLDER_UNVERIFIED")
                try:
                    folder_org = _id(folder_attrs.get("organization-id", folder_attrs.get("organization_id")), "FOLDER_ORGANIZATION")
                except ValueError as exc:
                    raise ConnectorAuthorizationError("IT_GLUE_FOLDER_ORGANIZATION_UNVERIFIED") from exc
                if folder_org != org:
                    raise ConnectorAuthorizationError("IT_GLUE_CROSS_CLIENT_DOCUMENT_FOLDER_DENIED")
                if folder_attrs.get("restricted") is not False or folder_attrs.get("my-glue") is True:
                    raise ConnectorAuthorizationError("IT_GLUE_DOCUMENT_FOLDER_RESTRICTED")
            http_method = "POST"
        if v5 and http_method == "POST":
            from connectors.it_glue.record_integrity import prepare_traits, ensure_no_duplicate
            if kind == "flexible-assets":
                attrs["traits"], integrity["schema"] = prepare_traits(
                    self, attrs["flexible-asset-type-id"], attrs["traits"], {}, org, headers)
            ensure_no_duplicate(self, kind, attrs, org, headers, integrity.get("schema"))
        public_plan = {
            "type": kind,
            "attributes_sha256": _sha(attrs),
            "attribute_names": sorted(attrs),
            "preimage_sha256": previous_hash,
            "preimage_updated_at": revision,
        }
        if integrity:
            public_plan["record_integrity_sha256"] = _sha(integrity)
        params = {"organization_id": org}
        if request_id is not None:
            params["request_id_sha256"] = _sha(request_id)
        prepared = _PreparedRecord(
            context=request.context, capability=cap, method=http_method,
            relative_path=path, resource_type=kind, organization_id=org,
            resource_id=resource_id, before_sha256=previous_hash,
            before_revision=revision, desired_attributes=attrs,
            check_attributes=dict(attrs), headers=headers, request_key=request_id,
            integrity=integrity,
        )
        return ProviderPreparedExecution(
            provider_capability=cap, action_method=http_method,
            resource_type=("documentation_" + kind.replace("-", "_").rstrip("s")),
            resource_identifier=str(resource_id) if resource_id is not None else None,
            normalized_path=path, payload=public_plan,
            parameters=params, opaque=prepared,
        )

    def execute_governed_execution(self, plan: ProviderPreparedExecution) -> ConnectorResult:
        try:
            if self._profile() == CRUD_PROFILE_VALUE:
                guard = getattr(self.creation_claims, "mutation_guard", None)
                if not callable(guard):
                    raise ConnectorAuthorizationError("IT_GLUE_PROCESS_SAFE_MUTATION_GUARD_REQUIRED")
                # The same existing DB inode is shared by Runtime and MCP.
                # Serialize final discovery/preimage checks, dispatch and
                # readback across Jason workers; no new lock service/store.
                with guard():
                    return self._execute_governed_execution(plan)
            return self._execute_governed_execution(plan)
        except Exception as exc:
            context = getattr(plan.opaque, "context", None)
            if isinstance(context, ConnectorContext):
                message = str(exc)
                code = (message if re.fullmatch(r"IT_GLUE_[A-Z0-9_]+", message)
                        else getattr(exc, "error_code", "IT_GLUE_MUTATION_FAILED"))
                self.audit.record("connector.mutation.failed", context, {
                    "provider": self.provider_name, "capability": plan.provider_capability,
                    "resource_id": plan.resource_identifier, "error_code": code,
                    "provider_status": getattr(exc, "status_code", None),
                    "success": False,
                })
            raise

    def _execute_governed_execution(self, plan: ProviderPreparedExecution) -> ConnectorResult:
        if plan.provider_capability in {"it_glue.document.delete", "it_glue.flexible_asset.delete"}:
            from connectors.it_glue.governed_record_delete import execute_delete
            return execute_delete(self, plan)
        if plan.provider_capability in CRUD_CAPABILITIES:
            from connectors.it_glue.flexible_asset_schema_write import execute_schema
            return execute_schema(self, plan)
        if plan.provider_capability in {'it_glue.document.section.create', 'it_glue.document.section.update'}:
            from connectors.it_glue.document_section_write import execute_section
            return execute_section(self, plan)
        if plan.provider_capability == 'it_glue.document.image.create':
            from connectors.it_glue.document_image_write import execute_image
            return execute_image(self, plan)
        if plan.provider_capability in {'it_glue.attachment.create', 'it_glue.attachment.update'}:
            from connectors.it_glue.governed_attachment_write import execute_attachment
            return execute_attachment(self, plan)
        if plan.provider_capability == "it_glue.configuration.update":
            from connectors.it_glue.configuration_note_update import _PreparedNote
            if not isinstance(plan.opaque, _PreparedNote):
                raise ConnectorAuthorizationError("IT_GLUE_NOTES_PREPARED_STATE_INVALID")
            self._scope(plan.opaque.context, plan.provider_capability)
            return self._notes_adapter().execute_governed_execution(plan)
        state = plan.opaque
        if not isinstance(state, _PreparedRecord):
            raise ConnectorAuthorizationError("IT_GLUE_INVALID_PREPARED_STATE")
        org = self._scope(state.context, state.capability)
        if org != state.organization_id:
            raise ConnectorAuthorizationError("IT_GLUE_CLIENT_ORGANIZATION_CHANGED")
        attrs = dict(state.desired_attributes)
        expected = {
            "type": state.resource_type,
            "attributes_sha256": _sha(attrs),
            "attribute_names": sorted(attrs),
            "preimage_sha256": state.before_sha256,
            "preimage_updated_at": state.before_revision,
        }
        if state.integrity:
            if self._profile() != state.integrity.get("profile"):
                raise ConnectorAuthorizationError("IT_GLUE_MUTATION_PROFILE_CHANGED")
            expected["record_integrity_sha256"] = _sha(state.integrity)
        params = {"organization_id": org}
        if state.request_key is not None:
            params["request_id_sha256"] = _sha(state.request_key)
        if (plan.provider_capability != state.capability
                or plan.action_method != state.method
                or plan.resource_type != "documentation_" + state.resource_type.replace("-", "_").rstrip("s")
                or plan.resource_identifier != (
                    str(state.resource_id) if state.resource_id is not None else None)
                or normalize_provider_relative_path(plan.normalized_path)
                    != normalize_provider_relative_path(state.relative_path)
                or dict(plan.payload) != expected
                or dict(plan.parameters) != params):
            raise ConnectorAuthorizationError("IT_GLUE_PREPARED_PLAN_TAMPERED")
        performed = False
        rid = state.resource_id
        claim_key = _sha([state.context.client_id, state.capability, org, state.request_key])
        if state.integrity:
            claim_key = _sha([state.context.organization_id, state.context.principal_id,
                              state.context.client_id, state.capability, org, state.request_key])
            from connectors.it_glue.record_integrity import verify_schema, ensure_no_duplicate
            if "schema" in state.integrity:
                verify_schema(self, state.integrity["schema"], state.headers)
                from connectors.it_glue.record_integrity import normalize_traits
                # Targets newly proposed by the plan also need a fresh scope
                # read before any effect; checking only existing links is late.
                normalize_traits(self, attrs["traits"], state.integrity["schema"],
                                 org, state.headers)
            if state.method == "POST":
                ensure_no_duplicate(self, state.resource_type, attrs, org,
                                    state.headers, state.integrity.get("schema"))
        if state.method == "PATCH":
            current, rev, digest = self._existing(
                state.relative_path, state.resource_type, rid, org, state.headers)
            if "schema" in state.integrity:
                from connectors.it_glue.record_integrity import normalize_traits
                current = {**current, "traits": normalize_traits(self, current.get("traits"),
                    state.integrity["schema"], org, state.headers)}
            if all(current.get(k) == v for k, v in attrs.items()):
                pass
            elif digest != state.before_sha256 or rev != state.before_revision:
                raise ConnectorAuthorizationError("IT_GLUE_STALE_RESOURCE_PREIMAGE")
            else:
                if state.integrity and (self.creation_claims is None
                        or self.creation_claims.claim_once(key=claim_key, payload_sha256=_sha(attrs)) is not True):
                    raise ConnectorAuthorizationError("IT_GLUE_MUTATION_ALREADY_CLAIMED_RECONCILE_REQUIRED")
                self.audit.record("connector.mutation.requested", state.context, {
                    "provider": self.provider_name, "resource_type": state.resource_type,
                    "resource_id": rid, "organization_id": org,
                })
                self.transport.request(
                    method="PATCH", url=self.base_url + state.relative_path,
                    headers=state.headers, params=None,
                    json={"data": {"type": state.resource_type, "attributes": attrs}},
                    timeout_seconds=20.0,
                )
                performed = True
        else:
            if self.creation_claims is None:
                raise ConnectorAuthorizationError("IT_GLUE_DURABLE_CREATE_CLAIM_MISSING")
            # Claim before POST; ambiguous provider outcomes must never be retried.
            if self.creation_claims.claim_once(
                    key=claim_key, payload_sha256=_sha(attrs)) is not True:
                raise ConnectorAuthorizationError("IT_GLUE_CREATE_ALREADY_CLAIMED")
            self.audit.record("connector.mutation.requested", state.context, {
                "provider": self.provider_name, "resource_type": state.resource_type,
                "organization_id": org, "request_id_sha256": _sha(state.request_key),
            })
            response = self.transport.request(
                method="POST", url=self.base_url + state.relative_path,
                headers=state.headers, params=None,
                json={"data": {"type": state.resource_type, "attributes": attrs}},
                timeout_seconds=20.0,
            )
            item = response.get("data") if isinstance(response, Mapping) else None
            if not isinstance(item, Mapping) or item.get("type") != state.resource_type:
                raise RuntimeError("IT_GLUE_CREATE_RESPONSE_INVALID")
            rid = _id(item.get("id"), "CREATED_ID")
            self.audit.record("connector.mutation.created", state.context, {
                "provider": self.provider_name, "resource_type": state.resource_type,
                "resource_id": rid, "organization_id": org,
                "request_id_sha256": _sha(state.request_key),
            })
            performed = True
        # Independent provider readback, never accept an unverified success.
        check_path = "/" + _TYPES[state.capability.rsplit(".", 1)[0]][1] + "/" + str(rid)
        observed, _, _ = self._existing(
            check_path, state.resource_type, rid, org, state.headers)
        if "schema" in state.integrity:
            from connectors.it_glue.record_integrity import normalize_traits
            observed = {**observed, "traits": normalize_traits(self, observed.get("traits"),
                state.integrity["schema"], org, state.headers)}
        checks = dict(state.check_attributes)
        if state.method == "POST":
            checks.pop("organization_id", None)
            checks.pop("organization-id", None)
            # Native documents must be independently observed as editable
            # before a successful create is reported. Never infer mode from
            # the request payload or silently accept an uploaded document.
            # Server uses dash-case response keys.
            checks = {k.replace("_", "-"): v for k, v in checks.items()}
        if any(observed.get(k) != v for k, v in checks.items()):
            self.audit.record("connector.mutation.verification_failed", state.context, {
                "provider": self.provider_name, "resource_type": state.resource_type,
                "resource_id": rid,
            })
            raise RuntimeError("IT_GLUE_RECORD_READBACK_MISMATCH")
        if (state.method == "POST" or (state.integrity and performed)) and self.creation_claims is not None:
            mark_verified = getattr(self.creation_claims, "mark_verified", None)
            if callable(mark_verified):
                mark_verified(key=claim_key,
                              payload_sha256=_sha(attrs))
        self.audit.record("connector.mutation.verified", state.context, {
            "provider": self.provider_name, "resource_type": state.resource_type,
            "resource_id": rid, "mutation_performed": performed,
        })
        return ConnectorResult(
            capability=state.capability, provider=self.provider_name,
            data={
                "resource_id": rid, "organization_id": org,
                "resource_url": observed.get("resource-url"),
                "mutation_performed": performed,
                "jasonVerification": {"readbackVerified": True,
                                      "verifiedFields": sorted(checks)},
            },
            evidence_ids=(f"it_glue:{state.resource_type}:{rid}",),
        )
