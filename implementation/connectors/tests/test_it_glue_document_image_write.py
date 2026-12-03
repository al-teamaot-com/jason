"""J-102 governed IT Glue inline-image upload tests; no live provider calls."""
import base64
from dataclasses import replace

import pytest

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import (
    ItGlueGovernedRecordWriter, PROFILE_ENV, CONTENT_PROFILE_VALUE,
)


PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"example-png-body").decode("ascii")


class Audit:
    def __init__(self):
        self.events = []

    def record(self, name, context, payload):
        self.events.append((name, payload))


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "it_glue.readwrite"
        return {"api_key": "private-test-key"}


class Authority:
    def require_authorized(self, context):
        if context.principal_id != "technician":
            raise ConnectorAuthorizationError("DENIED")

    def organization_id_for_client(self, *, client_id):
        if client_id != "client-17":
            raise ConnectorAuthorizationError("WRONG_CLIENT")
        return 81


class Claims:
    def __init__(self):
        self.pending = set()
        self.done = set()

    def claim_once(self, *, key, payload_sha256):
        if key in self.pending:
            return False
        self.pending.add(key)
        return True

    def mark_verified(self, *, key, payload_sha256):
        self.done.add(key)


class Transport:
    def __init__(self):
        self.calls = []
        self.post_count = 0
        self.restrict = False
        self.fail_after_post = False
        self.fail_readback = False
        self.other_doc = False
        self.parent_revision = "v1"
        self.image = {
            "id": "77", "type": "document-images",
            "attributes": {
                "name": "screen.png", "size": len(base64.b64decode(PNG)),
                "document-id": 61,
                "target": {"type": "document", "id": 61},
                "inline-resource-url": "/81/docs/61/developer/images/77",
            },
        }
        self.section = None

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        self.calls.append((method, url, json))
        assert headers["x-api-key"] == "private-test-key"
        if method == "GET":
            if url.endswith("/documents/61"):
                return {"data": {"type": "documents", "id": "61",
                                 "attributes": {
                                     "restricted": self.restrict, "organization-id": 81,
                                     "updated-at": self.parent_revision, "archived": False,
                                     "my-glue": False, "public": False,
                                     "is-uploaded": False,
                                 }}}
            if url.endswith("/document_images/77"):
                attrs = dict(self.image["attributes"])
                if self.other_doc:
                    attrs["document-id"] = 99
                if self.fail_readback and self.post_count:
                    attrs["size"] = -1
                return {"data": {"id": "77", "type": "document-images", "attributes": attrs}}
            if "/relationships/sections/" in url:
                return {"data": self.section}
            raise AssertionError(url)
        assert method == "POST"
        if url.endswith("/document_images"):
            assert json["data"]["type"] == "document-images"
            self.post_count += 1
            if self.fail_after_post:
                raise ConnectorTransportError("ambiguous upload")
            return {"data": {"type": "document-images", "id": "77"}}
        if "/relationships/sections" in url:
            self.section = {
                "type": "document-sections", "id": "112",
                "attributes": {
                    **json["data"]["attributes"],
                    "updated-at": "v2",
                },
            }
            return {"data": {"type": "document-sections", "id": "112"}}
        raise AssertionError(url)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, CONTENT_PROFILE_VALUE)


def harness():
    t, audit, claims = Transport(), Audit(), Claims()
    writer = ItGlueGovernedRecordWriter(
        transport=t, credentials=Secrets(), authorization=Authority(),
        audit=audit, creation_claims=claims,
    )
    return writer, t, audit, claims


def req(capability="it_glue.document.image.create", **args):
    return ConnectorRequest(
        ConnectorContext(
            correlation_id="corr-image", principal_id="technician", organization_id="aot",
            client_id="client-17", capability=capability, mode="execute",
        ),
        args,
    )


def upload_args():
    return {
        "document_id": 61, "file_name": "screen.png", "content_base64": PNG,
        "request_id": "approved-image-20261203-001",
    }


def test_inline_image_upload_readback_and_claim(enabled):
    writer, t, audit, claims = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    assert plan.resource_type == "documentation_document_image"
    assert plan.normalized_path == "/document_images"
    assert PNG not in repr(plan)
    assert "private-test-key" not in repr(plan)
    assert not t.post_count
    result = writer.execute_governed_execution(plan)
    assert t.post_count == 1
    assert result.data["resource_id"] == 77
    assert result.data["inline_resource_url"] == "/81/docs/61/developer/images/77"
    assert result.data["jasonVerification"]["readbackVerified"]
    assert len(claims.done) == 1
    assert PNG not in str(audit.events)
    assert "private-test-key" not in str(audit.events)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


@pytest.mark.parametrize("args", [
    {"file_name": "../other.png"},
    {"file_name": "evil.svg"},
    {"file_name": "wrong.jpg"},
    {"content_base64": "not-base64"},
    {"content_base64": ""},
    {"content_base64": base64.b64encode(b"a" * (4*1024*1024+1)).decode("ascii")},
    {"request_id": "short"},
    {"unexpected": "field"},
])
def test_invalid_image_requests_do_not_call_provider(enabled, args):
    writer, t, audit, claims = harness()
    data = upload_args()
    data.update(args)
    with pytest.raises((ValueError, ConnectorAuthorizationError)):
        writer.prepare_governed_execution(req(**data))
    assert not t.calls or all(call[0] == "GET" for call in t.calls)


def test_failed_restriction_denies_before_upload(enabled):
    writer, t, *_ = harness()
    t.restrict = True
    with pytest.raises(ConnectorAuthorizationError, match="RESTRICTED"):
        writer.prepare_governed_execution(req(**upload_args()))
    assert t.post_count == 0


def test_changed_parent_denies_before_upload(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    t.parent_revision = "v2"
    with pytest.raises(ConnectorAuthorizationError, match="PARENT_CHANGED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 0


def test_provider_image_scope_mismatch_fails_closed(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    t.other_doc = True
    with pytest.raises(ConnectorAuthorizationError, match="CROSS_DOCUMENT_DENIED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


def test_image_payload_mismatch_fails_closed(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    t.fail_readback = True
    with pytest.raises(RuntimeError, match="READBACK_MISMATCH"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


def test_ambiguous_post_never_retried(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    t.fail_after_post = True
    with pytest.raises(ConnectorTransportError):
        writer.execute_governed_execution(plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


def test_image_plan_mutation_denied(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**upload_args()))
    with pytest.raises(ConnectorAuthorizationError, match="PLAN_TAMPERED"):
        writer.execute_governed_execution(replace(plan, normalized_path="/document_images/another"))
    assert t.post_count == 0


def test_inline_image_referenced_only_by_verified_document_section(enabled):
    writer, t, audit, claims = harness()
    upload = writer.prepare_governed_execution(req(**upload_args()))
    image = writer.execute_governed_execution(upload)
    assert image.data["inline_resource_url"] == "/81/docs/61/developer/images/77"
    section = writer.prepare_governed_execution(req(
        "it_glue.document.section.create", document_id=61, section_type="text",
        text="Screen & example", image_id=77,
        request_id="approved-section-20261203-photo",
    ))
    result = writer.execute_governed_execution(section)
    assert result.data["resource_id"] == 112
    assert t.section["attributes"]["content"] == (
        '<p>Screen &amp; example</p>'
        '<p><img src="/81/docs/61/developer/images/77" alt=""></p>'
    )


def test_inline_image_untrusted_document_ref_is_denied(enabled):
    writer, t, *_ = harness()
    t.other_doc = True
    with pytest.raises(ConnectorAuthorizationError, match="CROSS_DOCUMENT_DENIED"):
        writer.prepare_governed_execution(req(
            "it_glue.document.section.create", document_id=61, section_type="text",
            text="Bad", image_id=77,
            request_id="approved-section-20261203-photo2",
        ))
    assert t.post_count == 0


def test_images_disabled_by_default(monkeypatch):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    writer, t, *_ = harness()
    with pytest.raises(PermissionError, match="WRITES_DISABLED"):
        writer.prepare_governed_execution(req(**upload_args()))
    assert not t.calls




def test_original_v1_profile_cannot_upload_images(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, "governed-records-v1")
    writer, transport, *_ = harness()
    with pytest.raises(PermissionError, match="CONTENT_PROFILE_REQUIRED"):
        writer.prepare_governed_execution(req(**upload_args()))
    assert not transport.calls



def test_image_moved_after_section_prepare_denies_before_post(enabled):
    writer, transport, audit, claims = harness()
    plan = writer.prepare_governed_execution(req(
        "it_glue.document.section.create", document_id=61, section_type="text",
        text="Hello", image_id=77,
        request_id="approved-section-20261203-imagemoved",
    ))
    transport.other_doc = True
    with pytest.raises(ConnectorAuthorizationError, match="CROSS_DOCUMENT_DENIED"):
        writer.execute_governed_execution(plan)
    assert transport.post_count == 0
    assert transport.section is None
