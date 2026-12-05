"""Synthetic end-to-end IT Glue governed document lifecycle (NO network/production).

Tests one shared connector, one identity and client boundary, and a continuous
provider-shaped state store across document, section, inline image and
attachment mutations. No external provider endpoints or runtime credentials.
"""
from __future__ import annotations

import base64
from copy import deepcopy

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext, ConnectorRequest
from connectors.it_glue.governed_record_write import (
    ATTACHMENT_PROFILE_VALUE, PROFILE_ENV, ItGlueGovernedRecordWriter,
)


class BoundedAuthority:
    def require_authorized(self, context):
        if context.principal_id != "tech-mapped-to-aot":
            raise ConnectorAuthorizationError("REQUESTER_NOT_AUTHORIZED")

    def organization_id_for_client(self, *, client_id):
        if client_id != "client-aot-synthetic":
            raise ConnectorAuthorizationError("CLIENT_BOUNDARY_NOT_VALIDATED")
        return 81


class FakeSecrets:
    def resolve(self, logical_name, context):
        assert logical_name == "it_glue.readwrite"
        return {"api_key": "synthetic-testing-only"}


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, payload):
        self.events.append((event, deepcopy(payload)))


class DurableClaims:
    def __init__(self):
        self.used = set()
        self.verified = set()

    def claim_once(self, *, key, payload_sha256):
        if key in self.used:
            return False
        self.used.add(key)
        return True

    def mark_verified(self, *, key, payload_sha256):
        self.verified.add(key)


class SyntheticProvider:
    def __init__(self):
        self.document = None
        self.sections = {}
        self.images = {}
        self.attachments = {}
        self.mutations = []
        self.next_section = 501
        self.next_attachment = 601
        self.next_image = 701

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        assert url.startswith("https://api.itglue.com/")
        assert headers.get("x-api-key") == "synthetic-testing-only"
        path = url.removeprefix("https://api.itglue.com")
        if method == "GET":
            if path == "/organizations/81":
                return {"data": {"id": "81", "type": "organizations"}}
            if path == "/documents/201":
                assert self.document is not None
                return {"data": deepcopy(self.document)}
            if path.startswith("/documents/201/relationships/sections/"):
                section_id = int(path.rsplit("/", 1)[1])
                return {"data": deepcopy(self.sections[section_id])}
            if path.startswith("/documents/201/relationships/attachments/"):
                attachment_id = int(path.rsplit("/", 1)[1])
                return {"data": deepcopy(self.attachments[attachment_id])}
            if path.startswith("/document_images/"):
                image_id = int(path.rsplit("/", 1)[1])
                return {"data": deepcopy(self.images[image_id])}
            raise AssertionError("Unexpected synthetic provider GET " + path)

        assert method in {"POST", "PATCH"}
        assert json["data"]["type"] in {"documents", "document-sections", "document-images", "attachments"}
        self.mutations.append((method, path, deepcopy(json["data"])))
        attrs = json["data"]["attributes"]
        if method == "POST" and path == "/organizations/81/relationships/documents":
            assert attrs.get("organization_id") == 81
            assert attrs.get("is_uploaded") is False
            self.document = {
                "id": "201", "type": "documents",
                "attributes": {
                    "organization-id": 81,
                    "restricted": False, "archived": False,
                    "public": False, "my-glue": False,
                    "name": attrs["name"], "is-uploaded": False,
                    "updated-at": "doc-v1",
                },
            }
            return {"data": {"id": "201", "type": "documents"}}
        if method == "POST" and path == "/documents/201/relationships/sections":
            identifier = self.next_section
            self.next_section += 1
            self.sections[identifier] = {
                "id": str(identifier), "type": "document-sections",
                "attributes": {**deepcopy(attrs), "updated-at": "section-v1"},
            }
            return {"data": {"id": str(identifier), "type": "document-sections"}}
        if method == "PATCH" and path.startswith("/documents/201/relationships/sections/"):
            identifier = int(path.rsplit("/", 1)[1])
            self.sections[identifier]["attributes"].update(deepcopy(attrs))
            self.sections[identifier]["attributes"]["updated-at"] = "section-v2"
            return {"data": {"id": str(identifier), "type": "document-sections"}}
        if method == "POST" and path == "/document_images":
            identifier = self.next_image
            self.next_image += 1
            assert attrs["target"] == {"type": "document", "id": 201}
            image = attrs["image"]
            self.images[identifier] = {
                "id": str(identifier), "type": "document-images",
                "attributes": {
                    "name": image["file-name"],
                    "size": len(base64.b64decode(image["content"])),
                    "document-id": 201, "target": deepcopy(attrs["target"]),
                    "inline-resource-url": f"/81/docs/201/developer/images/{identifier}",
                    "updated-at": "image-v1",
                },
            }
            return {"data": {"id": str(identifier), "type": "document-images"}}
        if method == "POST" and path == "/documents/201/relationships/attachments":
            identifier = self.next_attachment
            self.next_attachment += 1
            attachment = attrs["attachment"]
            self.attachments[identifier] = {
                "id": str(identifier), "type": "attachments",
                "attributes": {"name": attachment["file_name"], "updated-at": "attachment-v1"},
            }
            return {"data": {"id": str(identifier), "type": "attachments"}}
        if method == "PATCH" and path.startswith("/documents/201/relationships/attachments/"):
            identifier = int(path.rsplit("/", 1)[1])
            assert attrs["id"] == identifier
            self.attachments[identifier]["attributes"].update({"name": attrs["name"], "updated-at": "attachment-v2"})
            return {"data": {"id": str(identifier), "type": "attachments"}}
        raise AssertionError("Unexpected synthetic provider mutation " + method + " " + path)


def request(capability, **arguments):
    return ConnectorRequest(
        ConnectorContext(
            correlation_id="itg-composite-synthetic-20261203",
            principal_id="tech-mapped-to-aot", organization_id="aot",
            client_id="client-aot-synthetic",
            capability=capability, mode="execute",
        ), arguments,
    )


def test_continuous_document_section_image_attachment_lifecycle(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, ATTACHMENT_PROFILE_VALUE)
    provider, audit, claims = SyntheticProvider(), Audit(), DurableClaims()
    writer = ItGlueGovernedRecordWriter(
        transport=provider, credentials=FakeSecrets(),
        authorization=BoundedAuthority(), audit=audit, creation_claims=claims,
    )
    def act(capability, **kwargs):
        plan = writer.prepare_governed_execution(request(capability, **kwargs))
        result = writer.execute_governed_execution(plan)
        assert result.data["jasonVerification"]["readbackVerified"]
        return result, plan

    doc, doc_plan = act(
        "it_glue.document.create",
        name="AOT Synthetic Network SOP",
        request_id="itglue-composite-document-20261203",
    )
    assert doc.data["resource_id"] == 201
    assert provider.document["attributes"]["is-uploaded"] is False

    section, section_plan = act(
        "it_glue.document.section.create", document_id=201,
        section_type="text", text="AOT backup <script>safe</script>",
        request_id="itglue-composite-section-20261203",
    )
    assert section.data["resource_id"] == 501
    assert provider.sections[501]["attributes"]["content"] == (
        "<p>AOT backup &lt;script&gt;safe&lt;/script&gt;</p>"
    )

    updated, _ = act(
        "it_glue.document.section.update", document_id=201,
        section_id=501, text="AOT backup verification complete",
    )
    assert updated.data["mutation_performed"]
    assert provider.sections[501]["attributes"]["content"] == (
        "<p>AOT backup verification complete</p>"
    )

    png = b"\x89PNG\r\n\x1a\n" + b"synthetic-image"
    image, _ = act(
        "it_glue.document.image.create", document_id=201,
        file_name="diagram.png",
        content_base64=base64.b64encode(png).decode(),
        request_id="itglue-composite-image-20261203",
    )
    assert image.data["resource_id"] == 701

    with_image, _ = act(
        "it_glue.document.section.create", document_id=201,
        section_type="step", text="Inspect the diagram",
        image_id=701, request_id="itglue-composite-photo-section-20261203",
    )
    assert with_image.data["resource_id"] == 502
    assert '/81/docs/201/developer/images/701' in provider.sections[502]["attributes"]["content"]

    pdf = b"%PDF-1.7\n%synthetic\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
    attached, attach_plan = act(
        "it_glue.attachment.create", resource_family="document",
        parent_id=201, file_name="evidence.pdf",
        content_base64=base64.b64encode(pdf).decode(),
        request_id="itglue-composite-attachment-20261203",
    )
    assert attached.data["resource_id"] == 601
    assert attached.data["jasonVerification"]["contentDigestVerified"] is False
    renamed, _ = act(
        "it_glue.attachment.update", resource_family="document",
        parent_id=201, attachment_id=601, name="verified-evidence.pdf",
    )
    assert renamed.data["mutation_performed"]

    # Conflicting duplicate attempt cannot create more than one document/attachment.
    count = len(provider.mutations)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(doc_plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(section_plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(attach_plan)
    assert len(provider.mutations) == count

    provider.document["attributes"]["restricted"] = True
    with pytest.raises(ConnectorAuthorizationError, match="RESTRICTED"):
        writer.prepare_governed_execution(request(
            "it_glue.document.section.create", document_id=201,
            section_type="text", text="Forbidden",
            request_id="itglue-composite-restricted-20261203",
        ))
    with pytest.raises(ConnectorAuthorizationError, match="RESTRICTED"):
        writer.prepare_governed_execution(request(
            "it_glue.attachment.update", resource_family="document",
            parent_id=201, attachment_id=601, name="forbidden.txt",
        ))
    assert len(provider.mutations) == count

    audit_text = str(audit.events)
    assert "synthetic-testing-only" not in audit_text
    assert base64.b64encode(pdf).decode() not in audit_text
    assert base64.b64encode(png).decode() not in audit_text
    assert len(claims.verified) == 5
