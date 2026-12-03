"""Source-only contract tests for governed IT Glue document section writes."""
from dataclasses import replace
from typing import Any

import pytest

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import (
    PROFILE_ENV, CONTENT_PROFILE_VALUE, ItGlueGovernedRecordWriter,
)
from connectors.it_glue.document_section_write import SECTION_CAPABILITIES
from jason_runtime.it_glue_record_management import CANONICAL_CAPABILITIES


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, payload):
        self.events.append((event, payload))


class Secrets:
    def __init__(self):
        self.accesses = []

    def resolve(self, logical_name, context):
        self.accesses.append(logical_name)
        return {"api_key": "private-test-key"}


class Scope:
    org = 81

    def require_authorized(self, context):
        if context.principal_id != "technician":
            raise ConnectorAuthorizationError("REQUESTER_DENIED")

    def organization_id_for_client(self, *, client_id):
        if client_id != "client-17":
            raise ConnectorAuthorizationError("CLIENT_DENIED")
        return self.org


class Claims:
    def __init__(self):
        self.claimed = set()
        self.verified = set()

    def claim_once(self, *, key, payload_sha256):
        if key in self.claimed:
            return False
        self.claimed.add(key)
        return True

    def mark_verified(self, *, key, payload_sha256):
        self.verified.add(key)


class Transport:
    def __init__(self):
        self.calls = []
        self.post_count = 0
        self.patch_count = 0
        self.parent = {
            "id": "61", "type": "documents",
            "attributes": {
                "organization-id": 81, "restricted": False,
                "my-glue": False, "public": False, "archived": False,
                "is-uploaded": False,
                "updated-at": "2026-11-11T01:01:01Z",
            },
        }
        self.section = {
            "id": "42", "type": "document-sections",
            "attributes": {
                "resource-type": "Document::Text",
                "content": "<p>Existing text</p>",
                "updated-at": "2026-11-11T01:01:02Z",
            },
        }
        self.readback_corrupt = False
        self.fail_after_write = False

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        assert headers["x-api-key"] == "private-test-key"
        self.calls.append((method, url, json))
        if method == "GET":
            if url.endswith("/documents/61"):
                return {"data": {
                    "id": self.parent["id"], "type": self.parent["type"],
                    "attributes": dict(self.parent["attributes"]),
                }}
            if "/relationships/sections/" in url:
                section = {
                    "id": self.section["id"], "type": self.section["type"],
                    "attributes": dict(self.section["attributes"]),
                }
                if self.readback_corrupt and (self.patch_count or self.post_count):
                    section["attributes"]["content"] = "corrupt"
                return {"data": section}
            raise AssertionError("Unexpected GET " + url)
        assert "/documents/61/relationships/sections" in url
        assert json["data"]["type"] == "document-sections"
        if method == "POST":
            self.post_count += 1
            self.section["id"] = "120"
        elif method == "PATCH":
            self.patch_count += 1
        else:
            raise AssertionError("Unsupported mutation method")
        self.section["attributes"].update(json["data"]["attributes"])
        self.section["attributes"]["updated-at"] = "2026-11-11T01:01:03Z"
        if self.fail_after_write:
            raise ConnectorTransportError("ambiguous write result")
        return {"data": {"id": self.section["id"], "type": "document-sections"}}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, CONTENT_PROFILE_VALUE)


def harness():
    transport, secrets, scope, audit, claims = Transport(), Secrets(), Scope(), Audit(), Claims()
    writer = ItGlueGovernedRecordWriter(
        transport=transport, credentials=secrets,
        authorization=scope, audit=audit, creation_claims=claims,
    )
    return writer, transport, secrets, scope, audit, claims


def request(capability="it_glue.document.section.create", **args):
    return ConnectorRequest(
        ConnectorContext(correlation_id="corr-test", principal_id="technician",
                         organization_id="aot", client_id="client-17",
                         capability=capability, mode="execute"),
        args,
    )


def test_section_operations_registered_but_not_implicitly_active():
    assert SECTION_CAPABILITIES == {
        "it_glue.document.section.create", "it_glue.document.section.update",
    }
    assert CANONICAL_CAPABILITIES["documentation.document.section.create"] == "it_glue.document.section.create"
    assert CANONICAL_CAPABILITIES["documentation.document.section.update"] == "it_glue.document.section.update"


@pytest.mark.parametrize("kind,more,expected", [
    ("text", {}, {"resource-type": "Document::Text", "content": "<p>&lt;script&gt;no&lt;/script&gt;</p>"}),
    ("heading", {"level": 2}, {"resource-type": "Document::Heading", "content": "A &amp; B", "level": 2}),
    ("step", {}, {"resource-type": "Document::Step", "content": "<p>One</p><p>Two</p>"}),
])
def test_create_sections_with_safe_text_and_independent_readback(env, kind, more, expected):
    writer, t, secrets, scope, audit, claims = harness()
    text = {"text": "<script>no</script>", "heading": "A & B", "step": "One\nTwo"}[kind]
    plan = writer.prepare_governed_execution(request(
        document_id=61, section_type=kind, text=text,
        request_id="approved-section-20261203-001", **more,
    ))
    assert t.post_count == 0
    assert plan.action_method == "POST"
    assert plan.resource_type == "documentation_document_section"
    assert "private-test-key" not in repr(plan)
    assert text not in repr(plan)
    result = writer.execute_governed_execution(plan)
    assert result.data["resource_id"] == 120
    assert result.data["jasonVerification"]["readbackVerified"]
    assert result.data["mutation_performed"]
    assert t.post_count == 1
    assert {k: t.section["attributes"].get(k) for k in expected} == expected
    assert len(claims.verified) == 1
    assert "private-test-key" not in str(audit.events)
    assert text not in str(audit.events)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


def test_section_update_is_preimage_bound_and_readback_verified(env):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        "it_glue.document.section.update", document_id=61,
        section_id=42, text="New <b>text</b>",
    ))
    assert plan.action_method == "PATCH"
    result = writer.execute_governed_execution(plan)
    assert t.patch_count == 1
    assert t.section["attributes"]["content"] == "<p>New &lt;b&gt;text&lt;/b&gt;</p>"
    assert result.data["jasonVerification"]["readbackVerified"]
    assert "New <b>text</b>" not in repr(plan)


def test_section_update_noop(env):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        "it_glue.document.section.update", document_id=61,
        section_id=42, text="Existing text",
    ))
    result = writer.execute_governed_execution(plan)
    assert not result.data["mutation_performed"]
    assert t.patch_count == 0


@pytest.mark.parametrize("changed,error", [
    ("parent_changed", "PARENT_CHANGED"),
    ("parent_cross_client", "CROSS_CLIENT_WRITE_DENIED"),
    ("parent_restricted", "RESTRICTED_OR_UNKNOWN_RECORD"),
    ("section_changed", "STALE_PREIMAGE"),
    ("section_kind_changed", "KIND_NOT_APPROVED"),
])
def test_changed_evidence_fails_closed_without_writes(env, changed, error):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        "it_glue.document.section.update", document_id=61,
        section_id=42, text="Updated",
    ))
    if changed == "parent_changed":
        t.parent["attributes"]["updated-at"] = "other"
    elif changed == "parent_cross_client":
        t.parent["attributes"]["organization-id"] = 82
    elif changed == "parent_restricted":
        t.parent["attributes"]["restricted"] = True
    elif changed == "section_changed":
        t.section["attributes"]["content"] = "<p>Concurrent writer</p>"
    else:
        t.section["attributes"]["resource-type"] = "Document::Gallery"
    with pytest.raises(ConnectorAuthorizationError, match=error):
        writer.execute_governed_execution(plan)
    assert not t.patch_count


@pytest.mark.parametrize("content", [
    "<p>Original with <img src='/1/docs/61/developer/images/2'></p>",
    "<p>Click <a href='https://elsewhere'>link</a></p>",
    "<div>Custom rich text</div>",
    "<script>alert('x')</script>",
])
def test_existing_rich_content_must_not_be_replaced(env, content):
    writer, t, *_ = harness()
    t.section["attributes"]["content"] = content
    with pytest.raises(ConnectorAuthorizationError, match="RICH_CONTENT_REQUIRES_REVIEW"):
        writer.prepare_governed_execution(request(
            "it_glue.document.section.update", document_id=61,
            section_id=42, text="Replacement",
        ))
    assert not t.patch_count


@pytest.mark.parametrize("overrides", [
    {"document_id": 0}, {"section_type": "gallery"},
    {"text": ""}, {"text": "<" * 16001}, {"request_id": "short"},
    {"level": 9}, {"unapproved": "field"},
])
def test_invalid_create_fields_never_write(env, overrides):
    writer, t, *_ = harness()
    arguments = dict(document_id=61, section_type="heading", text="Good",
                     level=1, request_id="approved-section-20261203-002")
    arguments.update(overrides)
    with pytest.raises((ValueError, ConnectorAuthorizationError)):
        writer.prepare_governed_execution(request(**arguments))
    assert t.post_count == 0


def test_plan_tampering_denied(env):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        document_id=61, section_type="text", text="Safe",
        request_id="approved-section-20261203-003",
    ))
    with pytest.raises(ConnectorAuthorizationError, match="PLAN_TAMPERED"):
        writer.execute_governed_execution(replace(plan, normalized_path="/documents/62/relationships/sections"))
    assert not t.post_count


def test_document_scope_must_remain_unrestricted(env):
    writer, t, *_ = harness()
    t.parent["attributes"]["restricted"] = True
    with pytest.raises(ConnectorAuthorizationError, match="RESTRICTED_OR_UNKNOWN_RECORD"):
        writer.prepare_governed_execution(request(
            document_id=61, section_type="text", text="Test",
            request_id="approved-section-20261203-004",
        ))
    assert not t.post_count


def test_ambiguous_create_never_retry(env):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        document_id=61, section_type="text", text="Safe",
        request_id="approved-section-20261203-005",
    ))
    t.fail_after_write = True
    with pytest.raises(ConnectorTransportError):
        writer.execute_governed_execution(plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.post_count == 1


def test_readback_mismatch_is_not_reported_as_success(env):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(request(
        "it_glue.document.section.update", document_id=61,
        section_id=42, text="Replacement",
    ))
    t.readback_corrupt = True
    with pytest.raises(RuntimeError, match="READBACK_MISMATCH"):
        writer.execute_governed_execution(plan)
    assert t.patch_count == 1


def test_section_write_default_disabled(monkeypatch):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    writer, t, *_ = harness()
    with pytest.raises(PermissionError, match="WRITES_DISABLED"):
        writer.prepare_governed_execution(request(
            document_id=61, section_type="text", text="No",
            request_id="approved-section-20261203-006",
        ))
    assert not t.calls




def test_original_v1_profile_cannot_activate_new_content_operations(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, "governed-records-v1")
    writer, transport, *_ = harness()
    with pytest.raises(PermissionError, match="CONTENT_PROFILE_REQUIRED"):
        writer.prepare_governed_execution(request(
            document_id=61, section_type="text", text="Not authorized by v1",
            request_id="approved-section-20261203-v1guard",
        ))
    assert not transport.calls



@pytest.mark.parametrize("mode", [True, None, "unknown"])
def test_uploaded_or_unknown_document_is_not_eligible_for_section_writes(env, mode):
    writer, t, *_ = harness()
    t.parent["attributes"]["is-uploaded"] = mode
    with pytest.raises(ConnectorAuthorizationError, match="PARENT_NOT_EDITABLE"):
        writer.prepare_governed_execution(request(
            "it_glue.document.section.create", document_id=61,
            section_type="text", text="New section",
            request_id="approved-section-editable-guard-0001",
        ))
    assert not t.post_count
