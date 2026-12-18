"""Exact single-record deletion helpers for the existing governed IT Glue writer.

J-102 approval and the writer's effective profile/identity/client checks remain
mandatory. A caller's explicit deletion intent is not an approval. Linked or
unknown child resources fail closed; no cascade, bulk or recovery API is used.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest,
    ConnectorResult, ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import _BAD_TRAIT_KEY, _REQUEST_KEY, _id, _sha
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path


DELETE_CAPABILITIES = frozenset({
    "it_glue.document.delete", "it_glue.flexible_asset.delete",
})
_KINDS = {
    "it_glue.document.delete": ("documents", "documents", "documentation_document"),
    "it_glue.flexible_asset.delete": (
        "flexible-assets", "flexible_assets", "documentation_flexible_asset",
    ),
}
_INCLUDES = {
    "documents": ("attachments", "related_items"),
    "flexible-assets": (
        "attachments", "passwords", "related_items", "adapters_resources",
        "distinct_remote_assets",
    ),
}
# These describe the record's parent or permissions, not children to delete.
_NON_CHILD_RELATIONSHIPS = frozenset({
    "organization", "organizations", "flexible-asset-type", "flexible-asset-types",
    "user-resource-accesses", "group-resource-accesses", "authorized-users",
    "recent-versions",
})


@dataclass(frozen=True, slots=True)
class _PreparedDelete:
    context: ConnectorContext
    capability: str
    resource_type: str
    canonical_type: str
    resource_id: int
    organization_id: int
    path: str
    read_path: str
    before_revision: str
    before_sha256: str
    relationships_sha256: str
    record_url: str | None
    request_key: str = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)


def _deny_unknown() -> None:
    raise ConnectorAuthorizationError("IT_GLUE_DELETE_RELATIONSHIPS_UNVERIFIED")


def _empty_relationships(response: Mapping[str, Any], kind: str) -> str:
    """Require explicit empty include/linkage evidence, never infer from omission."""
    included = response.get("included")
    explicit_empty = "included" in response and isinstance(included, list) and not included
    if "included" in response:
        if not isinstance(included, list):
            _deny_unknown()
        if included:
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_LINKED_RECORDS_DENIED")
    record = response["data"]
    relationships = record.get("relationships", {})
    if not isinstance(relationships, Mapping):
        _deny_unknown()
    normalized = {}
    for key, relationship in relationships.items():
        if not isinstance(key, str) or key.replace("_", "-") in normalized:
            _deny_unknown()
        normalized[key.replace("_", "-")] = relationship
    guarded = {key.replace("_", "-") for key in _INCLUDES[kind]}
    for key in guarded:
        relationship = normalized.get(key)
        if relationship is None:
            if not explicit_empty:
                _deny_unknown()
            continue
        if not isinstance(relationship, Mapping) or "data" not in relationship:
            _deny_unknown()
        linkage = relationship["data"]
        if linkage is not None and linkage != []:
            if isinstance(linkage, (Mapping, list)):
                raise ConnectorAuthorizationError("IT_GLUE_DELETE_LINKED_RECORDS_DENIED")
            _deny_unknown()
    for key, relationship in normalized.items():
        if key in guarded or key in _NON_CHILD_RELATIONSHIPS:
            continue
        if not isinstance(relationship, Mapping) or "data" not in relationship:
            _deny_unknown()
        if relationship["data"] is not None and relationship["data"] != []:
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_LINKED_RECORDS_DENIED")
    return _sha({"relationships": relationships, "included": included})


def _document_children(writer, resource_id: int, org: int, headers) -> None:
    response = writer.transport.request(
        method="GET", url=writer.base_url + f"/organizations/{org}/relationships/documents",
        headers=headers,
        params={"filter[document_id]": resource_id, "page[number]": 1, "page[size]": 1},
        json=None, timeout_seconds=20.0,
    )
    if not isinstance(response, Mapping) or not isinstance(response.get("data"), list):
        _deny_unknown()
    if response["data"]:
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_CHILD_DOCUMENTS_DENIED")
    # An empty page with a continuation/count cannot prove an empty collection.
    links, meta = response.get("links", {}), response.get("meta", {})
    if not isinstance(links, Mapping) or not isinstance(meta, Mapping):
        _deny_unknown()
    if links.get("next"):
        _deny_unknown()
    for key in ("total-count", "total_count", "total"):
        if key in meta and (type(meta[key]) is not int or meta[key] != 0):
            _deny_unknown()


def _document_content(attrs: Mapping[str, Any]) -> None:
    # Uploaded files and unknown native modes need a separately reviewed plan.
    if attrs.get("is-uploaded") is not False or not isinstance(attrs.get("sections"), list):
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_CONTENT_UNVERIFIED")
    for section in attrs["sections"]:
        if not isinstance(section, Mapping) or section.get("type") != "document-sections":
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_CONTENT_UNVERIFIED")
        details = section.get("attributes")
        if not isinstance(details, Mapping):
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_CONTENT_UNVERIFIED")
        section_kind = details.get("resource-type")
        if section_kind not in {"Document::Text", "Document::Heading", "Document::Step", "Document::Gallery"}:
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_CONTENT_UNVERIFIED")
        images = details.get("document-images")
        if (("document-images" in details or section_kind in {"Document::Step", "Document::Gallery"})
                and not isinstance(images, list)):
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_CONTENT_UNVERIFIED")
        if images:
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_IMAGES_DENIED")
        content = details.get("content", "")
        if not isinstance(content, str) or "<img" in content.lower():
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_DOCUMENT_IMAGES_DENIED")


def _asset_traits(attrs: Mapping[str, Any]) -> None:
    traits = attrs.get("traits")
    if not isinstance(traits, Mapping):
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_TRAITS_UNVERIFIED")
    for key, value in traits.items():
        if not isinstance(key, str) or _BAD_TRAIT_KEY.search(key):
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_SENSITIVE_TRAITS_DENIED")
        if isinstance(value, Mapping):
            # Tag and Upload traits carry provider links, not ordinary scalars.
            if value.get("type") not in {"Tag", "Upload"} or value.get("values") != []:
                raise ConnectorAuthorizationError("IT_GLUE_DELETE_LINKED_TRAITS_DENIED")
        elif value is not None and not (
            type(value) in (str, int, float, bool)
            or isinstance(value, list) and all(type(item) in (str, int, float, bool) for item in value)
        ):
            raise ConnectorAuthorizationError("IT_GLUE_DELETE_TRAITS_UNVERIFIED")


def _snapshot(writer, *, read_path: str, kind: str, resource_id: int, org: int, headers):
    attrs, revision, digest = writer._existing(read_path, kind, resource_id, org, headers)
    response = writer.transport.request(
        method="GET", url=writer.base_url + read_path, headers=headers,
        params={"include": ",".join(_INCLUDES[kind])}, json=None, timeout_seconds=20.0,
    )
    record = response.get("data") if isinstance(response, Mapping) else None
    if (not isinstance(record, Mapping) or record.get("type") != kind
            or str(record.get("id")) != str(resource_id)
            or not isinstance(record.get("attributes"), Mapping)
            or _sha(record["attributes"]) != digest):
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_PREIMAGE_CHANGED_DURING_READ")
    relationship_digest = _empty_relationships(response, kind)
    if kind == "documents":
        _document_content(attrs)
        _document_children(writer, resource_id, org, headers)
    else:
        _asset_traits(attrs)
    url = attrs.get("resource-url")
    return revision, digest, relationship_digest, url if isinstance(url, str) else None


def _details(state: _PreparedDelete) -> dict[str, Any]:
    return {
        "type": state.resource_type, "delete_requested": True,
        "confirm_resource_id": state.resource_id,
        "preimage_sha256": state.before_sha256,
        "preimage_updated_at": state.before_revision,
        "relationships_sha256": state.relationships_sha256,
        "linked_record_policy": "reject",
    }


def _parameters(state: _PreparedDelete) -> dict[str, Any]:
    return {"organization_id": state.organization_id, "request_id_sha256": _sha(state.request_key)}


def prepare_delete(writer, request: ConnectorRequest) -> ProviderPreparedExecution:
    cap, args = request.context.capability, request.arguments
    if cap not in DELETE_CAPABILITIES:
        raise ValueError("IT_GLUE_DELETE_CAPABILITY_NOT_APPROVED")
    org = writer._scope(request.context, cap)
    if set(args) != {"resource_id", "confirm_resource_id", "delete_requested", "request_id"}:
        raise ValueError("IT_GLUE_DELETE_FIELDS_NOT_APPROVED")
    resource_id = _id(args.get("resource_id"), "DELETE_RESOURCE_ID")
    if args.get("delete_requested") is not True:
        raise ConnectorAuthorizationError("IT_GLUE_EXPLICIT_DELETE_REQUEST_REQUIRED")
    if _id(args.get("confirm_resource_id"), "DELETE_CONFIRM_RESOURCE_ID") != resource_id:
        raise ConnectorAuthorizationError("IT_GLUE_EXACT_DELETE_CONFIRMATION_REQUIRED")
    request_key = args.get("request_id")
    if not isinstance(request_key, str) or not _REQUEST_KEY.fullmatch(request_key):
        raise ValueError("IT_GLUE_DELETE_REQUEST_ID_INVALID")
    kind, route, canonical = _KINDS[cap]
    read_path = f"/{route}/{resource_id}"
    path = f"/organizations/{org}/relationships/documents" if kind == "documents" else read_path
    headers = writer._headers(request.context)
    revision, digest, relationship_digest, url = _snapshot(
        writer, read_path=read_path, kind=kind, resource_id=resource_id, org=org, headers=headers,
    )
    state = _PreparedDelete(
        context=request.context, capability=cap, resource_type=kind, canonical_type=canonical,
        resource_id=resource_id, organization_id=org, path=path, read_path=read_path,
        before_revision=revision, before_sha256=digest, relationships_sha256=relationship_digest,
        record_url=url, request_key=request_key, headers=headers,
    )
    return ProviderPreparedExecution(
        provider_capability=cap, action_method="DELETE", resource_type=canonical,
        resource_identifier=str(resource_id), normalized_path=path,
        payload=_details(state), parameters=_parameters(state), opaque=state,
    )


def _verify_absence(writer, state: _PreparedDelete) -> None:
    try:
        writer._get(state.read_path, state.headers)
    except ConnectorTransportError as exc:
        if exc.status_code != 404:
            raise
    else:
        raise RuntimeError("IT_GLUE_DELETE_RESOURCE_STILL_PRESENT")
    # A missing target is not sufficient if the credential/client became unreadable.
    org = writer._get(f"/organizations/{state.organization_id}", state.headers)
    if org.get("type") != "organizations" or str(org.get("id")) != str(state.organization_id):
        raise RuntimeError("IT_GLUE_DELETE_ORGANIZATION_READBACK_UNVERIFIED")


def execute_delete(writer, plan: ProviderPreparedExecution) -> ConnectorResult:
    state = plan.opaque
    if not isinstance(state, _PreparedDelete) or state.capability not in DELETE_CAPABILITIES:
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_PREPARED_STATE_INVALID")
    org = writer._scope(state.context, state.capability)
    if org != state.organization_id:
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_CLIENT_SCOPE_CHANGED")
    if (plan.provider_capability != state.capability or plan.action_method != "DELETE"
            or plan.resource_type != state.canonical_type or plan.resource_identifier != str(state.resource_id)
            or normalize_provider_relative_path(plan.normalized_path) != normalize_provider_relative_path(state.path)
            or dict(plan.payload) != _details(state) or dict(plan.parameters) != _parameters(state)):
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_PREPARED_PLAN_TAMPERED")
    revision, digest, relationships_digest, _ = _snapshot(
        writer, read_path=state.read_path, kind=state.resource_type,
        resource_id=state.resource_id, org=org, headers=state.headers,
    )
    if (revision, digest, relationships_digest) != (
        state.before_revision, state.before_sha256, state.relationships_sha256,
    ):
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_STALE_PREIMAGE")
    if writer.creation_claims is None:
        raise ConnectorAuthorizationError("IT_GLUE_DURABLE_DELETE_CLAIM_MISSING")
    # The exact target, not a changeable request ID, consumes the one dispatch.
    # Unknown outcomes (and restored targets) require governed reconciliation.
    key = _sha([state.context.organization_id, state.context.client_id,
                state.capability, org, state.resource_id])
    payload_hash = _sha(_details(state))
    if writer.creation_claims.claim_once(key=key, payload_sha256=payload_hash) is not True:
        raise ConnectorAuthorizationError("IT_GLUE_DELETE_ALREADY_CLAIMED_RECONCILE_REQUIRED")
    evidence = {
        "provider": writer.provider_name, "resource_type": state.resource_type,
        "resource_id": state.resource_id, "organization_id": org,
        "request_id_sha256": _sha(state.request_key),
    }
    writer.audit.record("connector.mutation.requested", state.context, evidence)
    body = ({"data": [{"type": "documents", "attributes": {"id": state.resource_id}}]}
            if state.resource_type == "documents" else None)
    sent = False
    try:
        writer.transport.request(
            method="DELETE", url=writer.base_url + state.path, headers=state.headers,
            params=None, json=body, timeout_seconds=20.0,
        )
        sent = True
        _verify_absence(writer, state)
        mark = getattr(writer.creation_claims, "mark_verified", None)
        if callable(mark):
            mark(key=key, payload_sha256=payload_hash)
    except Exception as exc:
        status = exc.status_code if isinstance(exc, ConnectorTransportError) else None
        rejected = not sent and status in {400, 401, 403, 404, 409, 422, 423, 429}
        writer.audit.record("connector.mutation.failed", state.context, {
            **evidence, "outcome": "rejected" if rejected else "unknown",
            "provider_status": status, "reconciliation_required": True,
        })
        if sent:
            writer.audit.record("connector.mutation.verification_failed", state.context, evidence)
        code = (f"IT_GLUE_DELETE_PROVIDER_REJECTED_HTTP_{status}" if rejected
                else "IT_GLUE_DELETE_OUTCOME_UNKNOWN_RECONCILE_REQUIRED")
        raise RuntimeError(code) from None
    writer.audit.record("connector.mutation.verified", state.context, {
        **evidence, "mutation_performed": True, "deletion_state": "absent",
    })
    return ConnectorResult(
        capability=state.capability, provider=writer.provider_name,
        data={
            "resource_id": state.resource_id, "organization_id": org,
            "record_url": state.record_url, "mutation_performed": True,
            "deletion_state": "absent",
            "jasonVerification": {
                "readbackVerified": True, "resourceAbsent": True,
                "organizationReadable": True, "httpStatus": 404,
            },
        },
        evidence_ids=(f"it_glue:{state.resource_type}:{state.resource_id}",),
    )
