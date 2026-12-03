"""Bounded cross-resource IT Glue attachments via the existing J-102 writer.

The adapter deliberately limits itself to non-credential documentation,
configuration and flexible-asset parents with verified organization scope.
The caller never chooses an API path. Source-only: a new activation profile,
exact requester authority, validated client mapping and separate OpenBao
writer identity remain mandatory before any provider write.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorRequest, ConnectorResult,
)
from connectors.it_glue.governed_record_write import _REQUEST_KEY, _id, _name, _sha
from orchestrator.connector_invoker import ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path


CAPABILITIES = frozenset({"it_glue.attachment.create", "it_glue.attachment.update"})
_ALLOWED_PARENTS = {
    "document": ("documents", "documents"),
    "configuration": ("configurations", "configurations"),
    "flexible_asset": ("flexible-assets", "flexible_assets"),
}
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(?:pdf|png|jpg|jpeg|txt)$", re.I)
_MAX_FILE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _PreparedAttachment:
    context: Any
    capability: str
    action: str
    resource_family: str
    api_parent_route: str
    parent_kind: str
    parent_id: int
    organization_id: int
    parent_digest: str
    parent_revision: str
    attachment_id: int | None
    before_digest: str | None
    before_revision: str | None
    path: str
    name: str
    content_sha256: str | None = None
    content_size: int | None = None
    content_base64: str | None = field(default=None, repr=False)
    request_key: str | None = field(default=None, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)


def _file_content(encoded: Any, name: str) -> tuple[str, str, int]:
    if not isinstance(encoded, str) or len(encoded) > ((_MAX_FILE_BYTES * 4 + 2) // 3 + 8):
        raise ValueError("IT_GLUE_ATTACHMENT_CONTENT_SIZE_INVALID")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("IT_GLUE_ATTACHMENT_BASE64_INVALID") from exc
    if not 1 <= len(raw) <= _MAX_FILE_BYTES:
        raise ValueError("IT_GLUE_ATTACHMENT_CONTENT_SIZE_INVALID")
    ext = name.rsplit(".", 1)[1].lower()
    if ext == "pdf":
        if not (raw.startswith(b"%PDF-") and b"%%EOF" in raw[-1024:]):
            raise ValueError("IT_GLUE_ATTACHMENT_TYPE_MISMATCH")
    elif ext == "png":
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("IT_GLUE_ATTACHMENT_TYPE_MISMATCH")
    elif ext in {"jpg", "jpeg"}:
        if not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
            raise ValueError("IT_GLUE_ATTACHMENT_TYPE_MISMATCH")
    else:
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("IT_GLUE_ATTACHMENT_TEXT_ENCODING_INVALID") from exc
        if "\x00" in decoded:
            raise ValueError("IT_GLUE_ATTACHMENT_TEXT_CONTENT_INVALID")
    return base64.b64encode(raw).decode("ascii"), hashlib.sha256(raw).hexdigest(), len(raw)


def _check_name(value: Any) -> str:
    if not isinstance(value, str) or not _FILE.fullmatch(value):
        raise ValueError("IT_GLUE_ATTACHMENT_FILENAME_INVALID")
    return value


def _read_attachment(writer, state: _PreparedAttachment, attachment_id: int):
    record = writer._get(
        "/" + state.api_parent_route + "/" + str(state.parent_id)
        + "/relationships/attachments/" + str(attachment_id), state.headers,
    )
    attrs = record.get("attributes")
    if (record.get("type") != "attachments" or str(record.get("id")) != str(attachment_id)
            or not isinstance(attrs, Mapping)):
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_IDENTITY_MISMATCH")
    name = attrs.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_NAME_UNVERIFIED")
    return attrs


def _read_parent(writer, state: _PreparedAttachment):
    return writer._existing(
        "/" + state.api_parent_route + "/" + str(state.parent_id),
        state.parent_kind, state.parent_id, state.organization_id, state.headers,
    )


def _payload(state: _PreparedAttachment) -> dict[str, Any]:
    result = {
        "type": "attachments",
        "resource_family": state.resource_family,
        "attachment_name": state.name,
        "parent_sha256": state.parent_digest,
        "parent_revision": state.parent_revision,
        "preimage_sha256": state.before_digest,
        "preimage_revision": state.before_revision,
    }
    if state.action == "POST":
        result["content_sha256"] = state.content_sha256
        result["content_size"] = state.content_size
    return result


def _parameters(state: _PreparedAttachment) -> dict[str, Any]:
    out = {"organization_id": state.organization_id, "parent_id": state.parent_id}
    if state.request_key is not None:
        out["request_id_sha256"] = _sha(state.request_key)
    return out


def prepare_attachment(writer, request: ConnectorRequest) -> ProviderPreparedExecution:
    cap = request.context.capability
    if cap not in CAPABILITIES:
        raise ValueError("IT_GLUE_ATTACHMENT_CAPABILITY_NOT_APPROVED")
    org = writer._scope(request.context, cap)
    args = request.arguments
    family = args.get("resource_family")
    if not isinstance(family, str) or family not in _ALLOWED_PARENTS:
        raise ValueError("IT_GLUE_ATTACHMENT_PARENT_FAMILY_DENIED")
    parent_kind, route = _ALLOWED_PARENTS[family]
    parent_id = _id(args.get("parent_id"), "ATTACHMENT_PARENT")
    action = "POST" if cap.endswith(".create") else "PATCH"
    required = {"resource_family", "parent_id", "file_name", "content_base64", "request_id"} if action == "POST" else {
        "resource_family", "parent_id", "attachment_id", "name",
    }
    if set(args) != required:
        raise ValueError("IT_GLUE_ATTACHMENT_FIELDS_NOT_APPROVED")
    attachment_id = None
    request_key = content = digest = before_digest = before_revision = None
    content_size = None
    if action == "POST":
        name = _check_name(args.get("file_name"))
        content, digest, content_size = _file_content(args.get("content_base64"), name)
        request_key = args.get("request_id")
        if not isinstance(request_key, str) or not _REQUEST_KEY.fullmatch(request_key):
            raise ValueError("IT_GLUE_ATTACHMENT_REQUEST_ID_INVALID")
    else:
        attachment_id = _id(args.get("attachment_id"), "ATTACHMENT_ID")
        name = _name(args.get("name"))
    headers = writer._headers(request.context)
    parent_attrs, parent_revision, parent_digest = writer._existing(
        "/" + route + "/" + str(parent_id), parent_kind, parent_id, org, headers,
    )
    if parent_attrs.get("archived") is True or parent_attrs.get("my-glue") is True or parent_attrs.get("public") is True:
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_PARENT_UNSAFE")
    path = "/" + route + "/" + str(parent_id) + "/relationships/attachments"
    if attachment_id is not None:
        path += "/" + str(attachment_id)
    draft = _PreparedAttachment(
        context=request.context, capability=cap, action=action, resource_family=family,
        api_parent_route=route, parent_kind=parent_kind, parent_id=parent_id,
        organization_id=org, parent_digest=parent_digest, parent_revision=parent_revision,
        attachment_id=attachment_id, before_digest=None, before_revision=None,
        path=path, name=name, content_base64=content,
        content_sha256=digest, content_size=content_size,
        request_key=request_key, headers=headers,
    )
    if action == "PATCH":
        existing = _read_attachment(writer, draft, attachment_id)
        before_revision = existing.get("updated-at")
        if not isinstance(before_revision, str) or not before_revision.strip():
            raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_REVISION_UNVERIFIED")
        before_digest = _sha(existing)
        draft = _PreparedAttachment(
            context=draft.context, capability=draft.capability, action=draft.action,
            resource_family=draft.resource_family, api_parent_route=draft.api_parent_route,
            parent_kind=draft.parent_kind, parent_id=draft.parent_id,
            organization_id=draft.organization_id, parent_digest=draft.parent_digest,
            parent_revision=draft.parent_revision, attachment_id=draft.attachment_id,
            before_digest=before_digest, before_revision=before_revision,
            path=draft.path, name=draft.name, headers=draft.headers,
        )
    return ProviderPreparedExecution(
        provider_capability=cap, action_method=action,
        resource_type="documentation_attachment",
        resource_identifier=str(attachment_id) if attachment_id is not None else None,
        normalized_path=path, payload=_payload(draft),
        parameters=_parameters(draft), opaque=draft,
    )


def execute_attachment(writer, plan: ProviderPreparedExecution) -> ConnectorResult:
    state = plan.opaque
    if not isinstance(state, _PreparedAttachment) or state.capability not in CAPABILITIES:
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_PREPARED_STATE_INVALID")
    org = writer._scope(state.context, state.capability)
    if org != state.organization_id:
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_CLIENT_CHANGED")
    if (plan.provider_capability != state.capability
            or plan.action_method != state.action
            or plan.resource_type != "documentation_attachment"
            or plan.resource_identifier != (str(state.attachment_id) if state.attachment_id is not None else None)
            or normalize_provider_relative_path(plan.normalized_path) != normalize_provider_relative_path(state.path)
            or dict(plan.payload) != _payload(state)
            or dict(plan.parameters) != _parameters(state)):
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_PLAN_TAMPERED")
    attrs, rev, digest = _read_parent(writer, state)
    if (rev, digest) != (state.parent_revision, state.parent_digest):
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_PARENT_CHANGED")
    if attrs.get("archived") is True or attrs.get("my-glue") is True or attrs.get("public") is True:
        raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_PARENT_UNSAFE")
    attachment_id = state.attachment_id
    changed = False
    if state.action == "PATCH":
        existing = _read_attachment(writer, state, attachment_id)
        revision = existing.get("updated-at")
        if existing["name"] == state.name:
            pass
        elif revision != state.before_revision or _sha(existing) != state.before_digest:
            raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_STALE_PREIMAGE")
        else:
            writer.audit.record("connector.mutation.requested", state.context, {
                "provider": writer.provider_name, "resource_type": "attachment",
                "parent_family": state.resource_family, "parent_id": state.parent_id,
                "resource_id": attachment_id,
            })
            writer.transport.request(
                method="PATCH", url=writer.base_url + state.path,
                headers=state.headers, params=None,
                # IT Glue requires attributes.id even on the nested PATCH route.
                json={"data": {"type": "attachments", "attributes": {
                    "id": attachment_id, "name": state.name,
                }}},
                timeout_seconds=20.0,
            )
            changed = True
    else:
        if writer.creation_claims is None:
            raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_DURABLE_CLAIM_REQUIRED")
        claim_key = _sha([state.context.client_id, state.capability, org,
                          state.resource_family, state.parent_id, state.request_key])
        if writer.creation_claims.claim_once(key=claim_key, payload_sha256=state.content_sha256) is not True:
            raise ConnectorAuthorizationError("IT_GLUE_ATTACHMENT_CREATE_ALREADY_CLAIMED")
        writer.audit.record("connector.mutation.requested", state.context, {
            "provider": writer.provider_name, "resource_type": "attachment",
            "parent_family": state.resource_family, "parent_id": state.parent_id,
            "request_id_sha256": _sha(state.request_key),
            "content_sha256": state.content_sha256, "content_bytes": state.content_size,
        })
        response = writer.transport.request(
            method="POST", url=writer.base_url + state.path, headers=state.headers,
            params=None, json={"data": {"type": "attachments", "attributes": {
                "attachment": {"content": state.content_base64, "file_name": state.name},
            }}}, timeout_seconds=20.0,
        )
        created = response.get("data") if isinstance(response, Mapping) else None
        if not isinstance(created, Mapping) or created.get("type") != "attachments":
            raise RuntimeError("IT_GLUE_ATTACHMENT_RESPONSE_INVALID")
        attachment_id = _id(created.get("id"), "NEW_ATTACHMENT_ID")
        changed = True
    observed = _read_attachment(writer, state, attachment_id)
    if observed["name"] != state.name:
        writer.audit.record("connector.mutation.verification_failed", state.context, {
            "provider": writer.provider_name, "resource_type": "attachment",
            "parent_family": state.resource_family, "parent_id": state.parent_id,
            "resource_id": attachment_id,
        })
        raise RuntimeError("IT_GLUE_ATTACHMENT_READBACK_MISMATCH")
    if state.action == "POST":
        mark = getattr(writer.creation_claims, "mark_verified", None)
        if callable(mark):
            mark(key=_sha([state.context.client_id, state.capability, org,
                           state.resource_family, state.parent_id, state.request_key]),
                 payload_sha256=state.content_sha256)
    writer.audit.record("connector.mutation.verified", state.context, {
        "provider": writer.provider_name, "resource_type": "attachment",
        "parent_family": state.resource_family, "parent_id": state.parent_id,
        "resource_id": attachment_id, "mutation_performed": changed,
    })
    return ConnectorResult(
        capability=state.capability, provider=writer.provider_name,
        data={
            "resource_id": attachment_id,
            "parent_id": state.parent_id,
            "resource_family": state.resource_family,
            "organization_id": org,
            "mutation_performed": changed,
            "jasonVerification": {
                "metadataReadbackVerified": True,
                "contentDigestVerified": False,
                "readbackVerified": True,
                "verifiedFields": ["id", "name", "parent_relationship"],
            },
        },
        evidence_ids=(f"it_glue:attachment:{attachment_id}",),
    )
