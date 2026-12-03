"""Governed IT Glue cross-resource attachment source and denial tests."""
import base64
from dataclasses import replace

import pytest

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import (
    ATTACHMENT_PROFILE_VALUE, CONTENT_PROFILE_VALUE, PROFILE_ENV,
    ItGlueGovernedRecordWriter,
)


PDF_BYTES = b"%PDF-1.7\n%test-only\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
PDF_CONTENT = base64.b64encode(PDF_BYTES).decode("ascii")
TEXT_CONTENT = base64.b64encode(b"Procedure 1: check backup.\n").decode("ascii")
PNG_CONTENT = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"test-png-data").decode("ascii")


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, payload):
        self.events.append((event, payload))


class Secrets:
    def __init__(self):
        self.calls = []

    def resolve(self, key, context):
        self.calls.append(key)
        return {"api_key": "local-synthetic-api-key"}


class Authority:
    def require_authorized(self, context):
        if context.principal_id != "technician":
            raise ConnectorAuthorizationError("UNBOUND_REQUESTER")

    def organization_id_for_client(self, *, client_id):
        if client_id != "client-17":
            raise ConnectorAuthorizationError("UNAUTHORIZED_CLIENT")
        return 81


class Claims:
    def __init__(self):
        self.seen = set()
        self.verified = set()

    def claim_once(self, *, key, payload_sha256):
        if key in self.seen:
            return False
        self.seen.add(key)
        return True

    def mark_verified(self, *, key, payload_sha256):
        self.verified.add(key)


class Transport:
    def __init__(self):
        self.calls = []
        self.parent_family = "documents"
        self.parent_id = 61
        self.writes = 0
        self.parent_restrict = False
        self.parent_org = 81
        self.parent_version = "v1"
        self.attachment = {
            "id": "45", "type": "attachments",
            "attributes": {"name": "previous.pdf", "updated-at": "v1"},
        }
        self.ambiguous = False
        self.corrupt = False

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        assert headers["x-api-key"] == "local-synthetic-api-key"
        self.calls.append((method, url, json))
        if method == "GET":
            if url.endswith(f"/{self.parent_family}/{self.parent_id}"):
                kind = "flexible-assets" if self.parent_family == "flexible_assets" else self.parent_family
                return {"data": {
                    "type": kind, "id": str(self.parent_id),
                    "attributes": {
                        "organization-id": self.parent_org,
                        "restricted": self.parent_restrict,
                        "my-glue": False, "public": False, "archived": False,
                        "updated-at": self.parent_version,
                    },
                }}
            if url.endswith("/relationships/attachments/45"):
                attrs = dict(self.attachment["attributes"])
                if self.corrupt and self.writes:
                    attrs["name"] = "unexpected.txt"
                return {"data": {"type": "attachments", "id": "45", "attributes": attrs}}
            raise AssertionError("Unrecognized GET " + url)
        assert method in {"POST", "PATCH"}
        assert url.endswith("/relationships/attachments") or url.endswith("/relationships/attachments/45")
        assert json["data"]["type"] == "attachments"
        self.writes += 1
        if method == "POST":
            self.attachment["attributes"]["name"] = json["data"]["attributes"]["attachment"]["file_name"]
        else:
            # Vendor API documents data[attributes][id] as required for PATCH.
            assert json["data"]["attributes"] == {
                "id": 45, "name": json["data"]["attributes"]["name"],
            }
            self.attachment["attributes"]["name"] = json["data"]["attributes"]["name"]
        self.attachment["attributes"]["updated-at"] = "v2"
        if self.ambiguous:
            raise ConnectorTransportError("ambiguous provider result")
        return {"data": {"type": "attachments", "id": "45"}}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, ATTACHMENT_PROFILE_VALUE)


def harness(family="document"):
    t, secrets, audit, claims = Transport(), Secrets(), Audit(), Claims()
    t.parent_family = {
        "document": "documents", "configuration": "configurations",
        "flexible_asset": "flexible_assets",
    }[family]
    writer = ItGlueGovernedRecordWriter(
        transport=t, credentials=secrets,
        authorization=Authority(), audit=audit, creation_claims=claims,
    )
    return writer, t, secrets, audit, claims


def req(capability="it_glue.attachment.create", client="client-17", principal="technician", **kwargs):
    return ConnectorRequest(
        ConnectorContext(
            correlation_id="test", principal_id=principal,
            organization_id="aot", client_id=client,
            capability=capability, mode="execute",
        ), kwargs,
    )


def create_args(family="document"):
    return {
        "resource_family": family, "parent_id": 61,
        "file_name": "procedure.pdf", "content_base64": PDF_CONTENT,
        "request_id": "approved-document-attachment-20261203-001",
    }


@pytest.mark.parametrize("family", ["document", "configuration", "flexible_asset"])
def test_creates_bounded_attachment_with_provider_readback(enabled, family):
    writer, t, secrets, audit, claims = harness(family)
    plan = writer.prepare_governed_execution(req(**create_args(family)))
    assert not t.writes
    assert plan.resource_type == "documentation_attachment"
    assert plan.parameters["parent_id"] == 61
    assert plan.payload["content_size"] == len(PDF_BYTES)
    assert PDF_CONTENT not in repr(plan)
    assert "local-synthetic-api-key" not in repr(plan)
    result = writer.execute_governed_execution(plan)
    assert t.writes == 1
    assert result.data["resource_id"] == 45
    assert result.data["jasonVerification"]["readbackVerified"]
    assert result.data["jasonVerification"]["metadataReadbackVerified"]
    assert result.data["jasonVerification"]["contentDigestVerified"] is False
    assert claims.verified
    assert secrets.calls == ["it_glue.readwrite"]
    assert PDF_CONTENT not in str(audit.events)
    assert "local-synthetic-api-key" not in str(audit.events)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.writes == 1


@pytest.mark.parametrize("name,content", [
    ("note.txt", TEXT_CONTENT),
    ("figure.png", PNG_CONTENT),
])
def test_accepts_only_validated_content(enabled, name, content):
    writer, t, *_ = harness()
    args = create_args()
    args.update(file_name=name, content_base64=content)
    result = writer.execute_governed_execution(writer.prepare_governed_execution(req(**args)))
    assert result.data["resource_id"] == 45
    assert t.writes == 1


def test_attachment_rename_is_revision_bound_and_verified(enabled):
    writer, t, secrets, audit, claims = harness()
    plan = writer.prepare_governed_execution(req(
        "it_glue.attachment.update", resource_family="document",
        parent_id=61, attachment_id=45, name="new procedure.pdf",
    ))
    assert not t.writes
    result = writer.execute_governed_execution(plan)
    assert result.data["resource_id"] == 45
    assert result.data["mutation_performed"] is True
    assert t.attachment["attributes"]["name"] == "new procedure.pdf"
    assert t.writes == 1
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert [call for call in t.calls if call[0] == "PATCH"][0][2] == {
        "data": {"type": "attachments", "attributes": {
            "id": 45, "name": "new procedure.pdf",
        }},
    }


def test_rename_noop_does_not_modify_provider(enabled):
    writer, t, *_ = harness()
    result = writer.execute_governed_execution(writer.prepare_governed_execution(req(
        "it_glue.attachment.update", resource_family="document", parent_id=61,
        attachment_id=45, name="previous.pdf",
    )))
    assert result.data["mutation_performed"] is False
    assert t.writes == 0


@pytest.mark.parametrize("change,error", [
    ("scope", "CROSS_CLIENT"),
    ("restricted", "RESTRICTED"),
    ("parent_revision", "PARENT_CHANGED"),
    ("attachment_name", "STALE_PREIMAGE"),
    ("attachment_revision", "STALE_PREIMAGE"),
])
def test_changed_source_fails_closed_before_rename(enabled, change, error):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(
        "it_glue.attachment.update", resource_family="document",
        parent_id=61, attachment_id=45, name="latest.pdf",
    ))
    if change == "scope":
        t.parent_org = 82
    elif change == "restricted":
        t.parent_restrict = True
    elif change == "parent_revision":
        t.parent_version = "v2"
    elif change == "attachment_name":
        t.attachment["attributes"]["name"] = "other.pdf"
    else:
        t.attachment["attributes"]["updated-at"] = "v2"
    with pytest.raises(ConnectorAuthorizationError, match=error):
        writer.execute_governed_execution(plan)
    assert t.writes == 0


def test_ambiguous_create_is_never_retried(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**create_args()))
    t.ambiguous = True
    with pytest.raises(ConnectorTransportError):
        writer.execute_governed_execution(plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(plan)
    assert t.writes == 1


def test_corrupt_get_does_not_count_as_success(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**create_args()))
    t.corrupt = True
    with pytest.raises(RuntimeError, match="READBACK_MISMATCH"):
        writer.execute_governed_execution(plan)
    assert t.writes == 1


@pytest.mark.parametrize("override", [
    {"resource_family": "password"},
    {"resource_family": "organization"},
    {"file_name": "../evil.pdf"},
    {"file_name": "steal.exe"},
    {"file_name": "macro.docm"},
    {"content_base64": "invalid-base64!"},
    {"content_base64": base64.b64encode(b"PKNOTPDF").decode("ascii")},
    {"content_base64": base64.b64encode(b"X" * (4 * 1024 * 1024 + 1)).decode("ascii")},
    {"request_id": "bad"},
    {"unexpected": 1},
])
def test_unsupported_upload_fails_before_provider(enabled, override):
    writer, t, *_ = harness()
    args = create_args()
    args.update(override)
    with pytest.raises((ValueError, ConnectorAuthorizationError)):
        writer.prepare_governed_execution(req(**args))
    assert t.writes == 0


def test_unmapped_client_cannot_write(enabled):
    writer, t, *_ = harness()
    with pytest.raises(ConnectorAuthorizationError, match="UNAUTHORIZED_CLIENT"):
        writer.prepare_governed_execution(req(client="client-other", **create_args()))
    assert t.writes == 0


def test_restricted_parent_cannot_write(enabled):
    writer, t, *_ = harness()
    t.parent_restrict = True
    with pytest.raises(ConnectorAuthorizationError, match="RESTRICTED"):
        writer.prepare_governed_execution(req(**create_args()))
    assert t.writes == 0


def test_tampered_prepared_plan_is_rejected(enabled):
    writer, t, *_ = harness()
    plan = writer.prepare_governed_execution(req(**create_args()))
    with pytest.raises(ConnectorAuthorizationError, match="PLAN_TAMPERED"):
        writer.execute_governed_execution(replace(plan, normalized_path="/documents/999/relationships/attachments"))
    assert t.writes == 0


@pytest.mark.parametrize("profile", ["", "governed-records-v1", CONTENT_PROFILE_VALUE])
def test_attachment_execution_denied_on_non_v3_profile(monkeypatch, profile):
    if profile:
        monkeypatch.setenv(PROFILE_ENV, profile)
    else:
        monkeypatch.delenv(PROFILE_ENV, raising=False)
    writer, t, *_ = harness()
    with pytest.raises(PermissionError, match="WRITES_DISABLED|ATTACHMENT_PROFILE_REQUIRED"):
        writer.prepare_governed_execution(req(**create_args()))
    assert not t.calls
