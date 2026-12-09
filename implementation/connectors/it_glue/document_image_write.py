"""Bounded inline image upload using the existing J-102 IT Glue write path.

One API POST maximum per durable creation claim. An independently fetched image
record must match the exact target, filename and byte count before success.
All bytes and credentials remain provider-private and out of plans/audit.
"""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorRequest, ConnectorResult,
)
from connectors.it_glue.document_section_write import _parent
from connectors.it_glue.governed_record_write import _REQUEST_KEY, _id, _sha
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path


IMAGE_CREATE_CAPABILITY = "it_glue.document.image.create"
_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(png|jpg|jpeg)$", re.I)


@dataclass(frozen=True, slots=True)
class _PreparedImage:
    context: Any
    organization_id: int
    document_id: int
    file_name: str
    byte_size: int
    image_sha256: str
    parent_digest: str
    parent_revision: str
    request_key: str = field(repr=False)
    content_base64: str = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)


def _attributes(plan: _PreparedImage):
    return {
        "target": {"type": "document", "id": plan.document_id},
        "image": {
            "content": plan.content_base64,
            "file-name": plan.file_name,
        },
    }


def _details(plan: _PreparedImage):
    return {
        "type": "document-images", "file_name": plan.file_name,
        "image_sha256": plan.image_sha256,
        "image_bytes": plan.byte_size,
        "document_id": plan.document_id,
        "parent_sha256": plan.parent_digest,
        "parent_revision": plan.parent_revision,
    }


def _parameters(plan: _PreparedImage):
    return {
        "organization_id": plan.organization_id,
        "document_id": plan.document_id,
        "request_id_sha256": _sha(plan.request_key),
    }


def _checked_image(value: Any, filename: str) -> tuple[str, str, int]:
    if not isinstance(value, str) or len(value) > ((_MAX_IMAGE_BYTES * 4 + 2) // 3 + 8):
        raise ValueError("IT_GLUE_IMAGE_CONTENT_INVALID")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("IT_GLUE_IMAGE_ENCODING_INVALID") from exc
    if not 8 <= len(raw) <= _MAX_IMAGE_BYTES:
        raise ValueError("IT_GLUE_IMAGE_SIZE_INVALID")
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext == "png":
        if raw[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("IT_GLUE_IMAGE_TYPE_MISMATCH")
    elif ext in {"jpg", "jpeg"}:
        if not (raw[:3] == b"\xff\xd8\xff" and raw[-2:] == b"\xff\xd9"):
            raise ValueError("IT_GLUE_IMAGE_TYPE_MISMATCH")
    else:
        raise ValueError("IT_GLUE_IMAGE_TYPE_NOT_SUPPORTED")
    import hashlib
    digest = hashlib.sha256(raw).hexdigest()
    return base64.b64encode(raw).decode("ascii"), digest, len(raw)


def _image(writer, *, organization_id: int, document_id: int,
           image_id: int, headers):
    image = writer._get("/document_images/" + str(image_id), headers)
    attrs = image.get("attributes")
    if (image.get("type") != "document-images" or str(image.get("id")) != str(image_id)
            or not isinstance(attrs, Mapping)):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_IDENTITY_MISMATCH")
    if str(attrs.get("document-id")) != str(document_id):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_CROSS_DOCUMENT_DENIED")
    target = attrs.get("target")
    if not isinstance(target, Mapping) or (target.get("type"), str(target.get("id"))) != ("document", str(document_id)):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_TARGET_MISMATCH")
    expected = f"/{organization_id}/docs/{document_id}/developer/images/{image_id}"
    if attrs.get("inline-resource-url") != expected:
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_INLINE_URL_MISMATCH")
    return attrs, expected


def prepare_image(writer, request: ConnectorRequest) -> ProviderPreparedExecution:
    if request.context.capability != IMAGE_CREATE_CAPABILITY:
        raise ValueError("IT_GLUE_IMAGE_CAPABILITY_NOT_APPROVED")
    organization_id = writer._scope(request.context, IMAGE_CREATE_CAPABILITY)
    args = request.arguments
    if set(args) != {"document_id", "file_name", "content_base64", "request_id"}:
        raise ValueError("IT_GLUE_IMAGE_FIELDS_NOT_APPROVED")
    document_id = _id(args.get("document_id"), "DOCUMENT_ID")
    filename = args.get("file_name")
    if not isinstance(filename, str) or not _SAFE_FILE.fullmatch(filename):
        raise ValueError("IT_GLUE_IMAGE_FILENAME_INVALID")
    request_key = args.get("request_id")
    if not isinstance(request_key, str) or not _REQUEST_KEY.fullmatch(request_key):
        raise ValueError("IT_GLUE_IMAGE_REQUEST_ID_INVALID")
    content, digest, byte_size = _checked_image(args.get("content_base64"), filename)
    headers = writer._headers(request.context)
    parent_revision, parent_digest = _parent(writer, document_id, organization_id, headers)
    state = _PreparedImage(
        context=request.context,
        organization_id=organization_id, document_id=document_id,
        file_name=filename, byte_size=byte_size, image_sha256=digest,
        parent_digest=parent_digest, parent_revision=parent_revision,
        request_key=request_key, content_base64=content, headers=headers,
    )
    return ProviderPreparedExecution(
        provider_capability=IMAGE_CREATE_CAPABILITY, action_method="POST",
        resource_type="documentation_document_image", resource_identifier=None,
        normalized_path="/document_images", payload=_details(state),
        parameters=_parameters(state), opaque=state,
    )


def execute_image(writer, plan: ProviderPreparedExecution) -> ConnectorResult:
    state = plan.opaque
    if not isinstance(state, _PreparedImage):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_PREPARED_STATE_INVALID")
    org = writer._scope(state.context, IMAGE_CREATE_CAPABILITY)
    if org != state.organization_id:
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_CLIENT_SCOPE_CHANGED")
    if (plan.provider_capability != IMAGE_CREATE_CAPABILITY or plan.action_method != "POST"
            or plan.resource_type != "documentation_document_image"
            or plan.resource_identifier is not None
            or normalize_provider_relative_path(plan.normalized_path) != "/document_images"
            or dict(plan.payload) != _details(state)
            or dict(plan.parameters) != _parameters(state)):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_PLAN_TAMPERED")
    parent_revision, parent_digest = _parent(writer, state.document_id, org, state.headers)
    if (parent_revision, parent_digest) != (state.parent_revision, state.parent_digest):
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_PARENT_CHANGED")
    if writer.creation_claims is None:
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_CLAIM_STORE_MISSING")
    claim_key = _sha([state.context.client_id, state.document_id, state.request_key, IMAGE_CREATE_CAPABILITY])
    if writer.creation_claims.claim_once(key=claim_key, payload_sha256=state.image_sha256) is not True:
        raise ConnectorAuthorizationError("IT_GLUE_IMAGE_ALREADY_CLAIMED")
    writer.audit.record("connector.mutation.requested", state.context, {
        "provider": writer.provider_name, "resource_type": "document-image",
        "document_id": state.document_id, "request_id_sha256": _sha(state.request_key),
        "content_sha256": state.image_sha256, "content_bytes": state.byte_size,
    })
    response = writer.transport.request(
        method="POST", url=writer.base_url + "/document_images",
        headers=state.headers, params=None,
        json={"data": {"type": "document-images", "attributes": _attributes(state)}},
        timeout_seconds=20.0,
    )
    data = response.get("data") if isinstance(response, Mapping) else None
    if not isinstance(data, Mapping) or data.get("type") != "document-images":
        raise RuntimeError("IT_GLUE_IMAGE_CREATE_RESPONSE_INVALID")
    image_id = _id(data.get("id"), "CREATED_IMAGE_ID")
    observed, inline = _image(writer, organization_id=org,
                              document_id=state.document_id, image_id=image_id,
                              headers=state.headers)
    if (observed.get("name") != state.file_name
            or type(observed.get("size")) is not int
            or observed["size"] != state.byte_size):
        raise RuntimeError("IT_GLUE_IMAGE_READBACK_MISMATCH")
    mark = getattr(writer.creation_claims, "mark_verified", None)
    if callable(mark):
        mark(key=claim_key, payload_sha256=state.image_sha256)
    writer.audit.record("connector.mutation.verified", state.context, {
        "provider": writer.provider_name, "resource_type": "document-image",
        "document_id": state.document_id, "resource_id": image_id,
        "mutation_performed": True,
    })
    return ConnectorResult(
        capability=IMAGE_CREATE_CAPABILITY, provider=writer.provider_name,
        data={
            "resource_id": image_id, "document_id": state.document_id,
            "organization_id": org, "inline_resource_url": inline,
            "mutation_performed": True,
            "jasonVerification": {
                "readbackVerified": True,
                "metadataReadbackVerified": True,
                "contentDigestVerified": False,
                "verifiedFields": ["name", "size", "document-id", "target", "inline-resource-url"],
            },
        },
        evidence_ids=(f"it_glue:document-image:{image_id}",),
    )
