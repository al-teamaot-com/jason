"""Governed document-section create/update through the existing IT Glue write provider.

This adapter is deliberately not a second connector or direct API escape hatch.
It shares the validated client boundary, dedicated write identity, durable
creation claims and J-102 exact plan path of ItGlueGovernedRecordWriter.
Only bounded plain-text content is accepted. Rich HTML and image operations
remain a separately reviewed capability.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from typing import Any, Mapping

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorRequest, ConnectorResult,
)
from connectors.it_glue.governed_record_write import _REQUEST_KEY, _id, _sha
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path


SECTION_CAPABILITIES = frozenset({
    "it_glue.document.section.create",
    "it_glue.document.section.update",
})
_MAX_TEXT_LENGTH = 16000
_SECTION_KIND = {"text": "Document::Text", "heading": "Document::Heading", "step": "Document::Step"}


@dataclass(frozen=True, slots=True)
class _PreparedSection:
    context: Any
    capability: str
    method: str
    path: str
    organization_id: int
    document_id: int
    section_id: int | None
    inline_image_id: int | None
    parent_digest: str
    parent_revision: str
    before_digest: str | None
    before_revision: str | None
    section_kind: str
    attributes: Mapping[str, Any] = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    request_key: str | None = field(default=None, repr=False)


def _section_text(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TEXT_LENGTH:
        raise ValueError("IT_GLUE_SECTION_TEXT_INVALID")
    value = value.strip()
    # No caller-controlled HTML/attributes/remote image URLs reach the vendor.
    safe = escape(value, quote=True)
    if kind == "Document::Heading":
        return safe
    return "<p>" + safe.replace("\n", "</p><p>") + "</p>"


def _safe_existing_content(attrs: Mapping[str, Any], kind: str) -> None:
    content = attrs.get("content")
    if not isinstance(content, str):
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_EXISTING_CONTENT_UNKNOWN")
    # A replacement can otherwise silently delete embedded photos, links,
    # rich text, or HTML-based procedures. Preserve these until a separately
    # accepted rich-content editing contract is available.
    import re
    if kind == "Document::Heading":
        if "<" in content or ">" in content:
            raise ConnectorAuthorizationError("IT_GLUE_SECTION_RICH_CONTENT_REQUIRES_REVIEW")
    elif not re.fullmatch(r"(?:<p>[^<>]*</p>)+", content):
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_RICH_CONTENT_REQUIRES_REVIEW")


def _section(writer, document_id: int, section_id: int, headers):
    record = writer._get(
        "/documents/" + str(document_id) + "/relationships/sections/" + str(section_id),
        headers,
    )
    attrs = record.get("attributes")
    if (record.get("type") != "document-sections" or str(record.get("id")) != str(section_id)
            or not isinstance(attrs, Mapping)):
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_IDENTITY_MISMATCH")
    kind = attrs.get("resource-type")
    if kind not in _SECTION_KIND.values():
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_KIND_NOT_APPROVED")
    revision = attrs.get("updated-at")
    if not isinstance(revision, str) or not revision.strip():
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_REVISION_UNVERIFIED")
    return attrs, kind, revision, _sha(attrs)


def _parent(writer, document_id: int, organization_id: int, headers):
    attrs, revision, digest = writer._existing(
        "/documents/" + str(document_id), "documents", document_id, organization_id, headers
    )
    if attrs.get("archived") is True or attrs.get("my-glue") is True or attrs.get("public") is True:
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_PARENT_UNSAFE")
    # Section APIs operate on editable native documents, not uploaded files.
    # Unknown document mode fails closed rather than corrupting an uploaded file.
    if attrs.get("is-uploaded") is not False:
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_PARENT_NOT_EDITABLE")
    return revision, digest


def _details(plan: _PreparedSection) -> dict[str, Any]:
    return {
        "type": "document-sections",
        "section_kind": plan.section_kind,
        "attributes_sha256": _sha(plan.attributes),
        "inline_image_id": plan.inline_image_id,
        "parent_sha256": plan.parent_digest,
        "parent_revision": plan.parent_revision,
        "preimage_sha256": plan.before_digest,
        "preimage_revision": plan.before_revision,
    }


def _parameters(plan: _PreparedSection) -> dict[str, Any]:
    parameters = {
        "organization_id": plan.organization_id,
        "document_id": plan.document_id,
    }
    if plan.request_key:
        parameters["request_id_sha256"] = _sha(plan.request_key)
    return parameters


def prepare_section(writer, request: ConnectorRequest) -> ProviderPreparedExecution:
    cap = request.context.capability
    if cap not in SECTION_CAPABILITIES:
        raise ValueError("IT_GLUE_SECTION_CAPABILITY_NOT_APPROVED")
    organization_id = writer._scope(request.context, cap)
    args = request.arguments
    document_id = _id(args.get("document_id"), "DOCUMENT_ID")
    headers = writer._headers(request.context)
    parent_revision, parent_digest = _parent(writer, document_id, organization_id, headers)
    method = "POST" if cap.endswith(".create") else "PATCH"
    kind: str
    sid = None
    before_digest = before_revision = request_key = inline_image_id = None

    if method == "POST":
        section_type = args.get("section_type")
        if section_type not in _SECTION_KIND:
            raise ValueError("IT_GLUE_SECTION_KIND_NOT_APPROVED")
        kind = _SECTION_KIND[section_type]
        required = {"document_id", "section_type", "text", "request_id"}
        attrs = {"resource-type": kind, "content": _section_text(args.get("text"), kind)}
        if "image_id" in args:
            if kind == "Document::Heading":
                raise ValueError("IT_GLUE_SECTION_HEADING_IMAGE_DENIED")
            from connectors.it_glue.document_image_write import _image
            image_id = _id(args.get("image_id"), "INLINE_IMAGE_ID")
            inline_image_id = image_id
            _, image_path = _image(
                writer, organization_id=organization_id, document_id=document_id,
                image_id=image_id, headers=headers,
            )
            # The image path comes only from independently verified provider
            # metadata. Raw caller-supplied HTML or an external URL is never used.
            attrs["content"] += '<p><img src="' + image_path + '" alt=""></p>'
            required.add("image_id")
        if kind == "Document::Heading":
            required.add("level")
            level = args.get("level")
            if type(level) is not int or not 1 <= level <= 6:
                raise ValueError("IT_GLUE_SECTION_HEADING_LEVEL_INVALID")
            attrs["level"] = level
        request_key = args.get("request_id")
        if not isinstance(request_key, str) or not _REQUEST_KEY.fullmatch(request_key):
            raise ValueError("IT_GLUE_SECTION_REQUEST_ID_INVALID")
        path = "/documents/" + str(document_id) + "/relationships/sections"
    else:
        required = {"document_id", "section_id", "text"}
        sid = _id(args.get("section_id"), "SECTION_ID")
        path = "/documents/" + str(document_id) + "/relationships/sections/" + str(sid)
        before, kind, before_revision, before_digest = _section(writer, document_id, sid, headers)
        _safe_existing_content(before, kind)
        attrs = {"content": _section_text(args.get("text"), kind)}
    if set(args) != required:
        raise ValueError("IT_GLUE_SECTION_FIELDS_NOT_APPROVED")

    prepared = _PreparedSection(
        context=request.context, capability=cap, method=method, path=path,
        organization_id=organization_id, document_id=document_id, section_id=sid,
        inline_image_id=inline_image_id,
        parent_digest=parent_digest, parent_revision=parent_revision,
        before_digest=before_digest, before_revision=before_revision,
        section_kind=kind, attributes=attrs, headers=headers, request_key=request_key,
    )
    return ProviderPreparedExecution(
        provider_capability=cap, action_method=method,
        resource_type="documentation_document_section",
        resource_identifier=None if sid is None else str(sid),
        normalized_path=path, payload=_details(prepared),
        parameters=_parameters(prepared), opaque=prepared,
    )


def execute_section(writer, plan: ProviderPreparedExecution) -> ConnectorResult:
    state = plan.opaque
    if not isinstance(state, _PreparedSection) or state.capability not in SECTION_CAPABILITIES:
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_PREPARED_STATE_INVALID")
    organization_id = writer._scope(state.context, state.capability)
    if organization_id != state.organization_id:
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_CLIENT_SCOPE_CHANGED")
    if (plan.provider_capability != state.capability
            or plan.action_method != state.method
            or plan.resource_type != "documentation_document_section"
            or plan.resource_identifier != (str(state.section_id) if state.section_id else None)
            or normalize_provider_relative_path(plan.normalized_path) != normalize_provider_relative_path(state.path)
            or dict(plan.payload) != _details(state)
            or dict(plan.parameters) != _parameters(state)):
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_PREPARED_PLAN_TAMPERED")
    parent_revision, parent_digest = _parent(writer, state.document_id, organization_id, state.headers)
    if (parent_revision, parent_digest) != (state.parent_revision, state.parent_digest):
        raise ConnectorAuthorizationError("IT_GLUE_SECTION_PARENT_CHANGED")
    if state.inline_image_id is not None:
        from connectors.it_glue.document_image_write import _image
        _, verified_path = _image(
            writer, organization_id=organization_id,
            document_id=state.document_id, image_id=state.inline_image_id,
            headers=state.headers,
        )
        if verified_path not in state.attributes.get("content", ""):
            raise ConnectorAuthorizationError("IT_GLUE_SECTION_IMAGE_PLAN_MISMATCH")

    changed = False
    section_id = state.section_id
    if state.method == "PATCH":
        current, kind, revision, digest = _section(writer, state.document_id, section_id, state.headers)
        if kind != state.section_kind:
            raise ConnectorAuthorizationError("IT_GLUE_SECTION_KIND_CHANGED")
        _safe_existing_content(current, kind)
        if all(current.get(k) == v for k, v in state.attributes.items()):
            pass
        elif (revision, digest) != (state.before_revision, state.before_digest):
            raise ConnectorAuthorizationError("IT_GLUE_SECTION_STALE_PREIMAGE")
        else:
            writer.audit.record("connector.mutation.requested", state.context, {
                "provider": writer.provider_name, "resource_type": "document-section",
                "document_id": state.document_id, "section_id": section_id,
            })
            writer.transport.request(
                method="PATCH", url=writer.base_url + state.path,
                headers=state.headers, params=None,
                json={"data": {"type": "document-sections", "attributes": dict(state.attributes)}},
                timeout_seconds=20.0,
            )
            changed = True
    else:
        if writer.creation_claims is None:
            raise ConnectorAuthorizationError("IT_GLUE_DURABLE_CREATE_CLAIM_MISSING")
        key = _sha([state.context.client_id, state.capability, organization_id,
                    state.document_id, state.request_key])
        if writer.creation_claims.claim_once(key=key, payload_sha256=_sha(state.attributes)) is not True:
            raise ConnectorAuthorizationError("IT_GLUE_SECTION_CREATE_ALREADY_CLAIMED")
        writer.audit.record("connector.mutation.requested", state.context, {
            "provider": writer.provider_name, "resource_type": "document-section",
            "document_id": state.document_id, "request_id_sha256": _sha(state.request_key),
        })
        response = writer.transport.request(
            method="POST", url=writer.base_url + state.path,
            headers=state.headers, params=None,
            json={"data": {"type": "document-sections", "attributes": dict(state.attributes)}},
            timeout_seconds=20.0,
        )
        resource = response.get("data") if isinstance(response, Mapping) else None
        if not isinstance(resource, Mapping) or resource.get("type") != "document-sections":
            raise RuntimeError("IT_GLUE_SECTION_CREATE_RESPONSE_INVALID")
        section_id = _id(resource.get("id"), "CREATED_SECTION_ID")
        changed = True

    observed, kind, _, _ = _section(writer, state.document_id, section_id, state.headers)
    if kind != state.section_kind or any(observed.get(k) != v for k, v in state.attributes.items()):
        writer.audit.record("connector.mutation.verification_failed", state.context, {
            "provider": writer.provider_name, "resource_type": "document-section",
            "document_id": state.document_id, "section_id": section_id,
        })
        raise RuntimeError("IT_GLUE_SECTION_READBACK_MISMATCH")
    if state.method == "POST":
        mark = getattr(writer.creation_claims, "mark_verified", None)
        if callable(mark):
            mark(key=_sha([state.context.client_id, state.capability, organization_id,
                           state.document_id, state.request_key]),
                 payload_sha256=_sha(state.attributes))
    writer.audit.record("connector.mutation.verified", state.context, {
        "provider": writer.provider_name, "resource_type": "document-section",
        "document_id": state.document_id, "section_id": section_id,
        "mutation_performed": changed,
    })
    return ConnectorResult(
        capability=state.capability, provider=writer.provider_name,
        data={
            "resource_id": section_id, "document_id": state.document_id,
            "organization_id": organization_id, "mutation_performed": changed,
            "jasonVerification": {
                "readbackVerified": True,
                "verifiedFields": sorted(state.attributes),
            },
        },
        evidence_ids=(f"it_glue:document-section:{section_id}",),
    )
