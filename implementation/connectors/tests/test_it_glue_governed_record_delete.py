"""Disposable in-memory provider acceptance; no network or live credentials."""
from copy import deepcopy
from dataclasses import replace

import pytest

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore
from connectors.it_glue.governed_record_write import (
    ATTACHMENT_PROFILE_VALUE, CONTENT_PROFILE_VALUE, CRUD_PROFILE_VALUE,
    NOTES_PROFILE_VALUE, PROFILE_ENV, PROFILE_VALUE, ItGlueGovernedRecordWriter,
)


class Scope:
    org_id = 81
    allowed = True

    def require_authorized(self, context):
        if not self.allowed or context.principal_id != "synthetic-technician":
            raise ConnectorAuthorizationError("REQUESTER_DENIED")

    def organization_id_for_client(self, *, client_id):
        if client_id != "client-disposable":
            raise ConnectorAuthorizationError("CLIENT_DENIED")
        return self.org_id


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "it_glue.readwrite"
        return {"api_key": "disposable-provider-key"}


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, details):
        self.events.append((event, deepcopy(details)))


class DisposableProvider:
    """Provider-shaped persistent test records, including a protected bystander."""

    def __init__(self, kind):
        self.kind = kind
        self.route = "documents" if kind == "documents" else "flexible_assets"
        self.record = {
            "type": kind, "id": "101",
            "attributes": {
                "name": "disposable procedure", "organization-id": 81,
                "restricted": False, "public": False, "archived": False, "my-glue": False,
                "updated-at": "revision-1", "resource-url": "https://example.itglue.com/81/docs/101",
                **({"is-uploaded": False, "sections": []} if kind == "documents" else {
                    "flexible-asset-type-id": 42,
                    "traits": {"product": "disposable product", "secondary-owner": "preserve-owner"},
                }),
            },
        }
        self.bystander = {"id": "102", "type": kind, "content": "never change this record"}
        self.exists = True
        self.include = {"included": []}
        self.children = {"data": [], "meta": {"total-count": 0}}
        self.calls = []
        self.deletes = 0
        self.keep_after_delete = False
        self.delete_error = None
        self.readback_error = None
        self.control_error = None
        self.invalid_readback = False

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        assert headers["x-api-key"] == "disposable-provider-key"
        path = url.removeprefix("https://api.itglue.com")
        self.calls.append((method, path, deepcopy(params), deepcopy(json)))
        if method == "GET":
            if path == "/organizations/81":
                if self.deletes and self.control_error:
                    raise self.control_error
                return {"data": {"type": "organizations", "id": "81"}}
            if path == "/organizations/81/relationships/documents":
                if "filter[document_id]" in params:
                    assert params["filter[document_id]"] == 101
                    return deepcopy(self.children)
                records = ([deepcopy(self.record)] if self.exists and
                           self.record["attributes"]["name"] == params["filter[name]"] else [])
                return {"data": records, "meta": {
                    "current-page": 1, "total-pages": 1, "total-count": len(records),
                }}
            if path == "/flexible_asset_types/42":
                return {"data": {"type": "flexible-asset-types", "id": "42", "attributes": {
                    "name": "Disposable products", "enabled": True, "updated-at": "schema-1",
                }}}
            if path == "/flexible_asset_types/42/relationships/flexible_asset_fields":
                fields = [
                    {"id": str(301 + i), "type": "flexible-asset-fields", "attributes": {
                        "name-key": key, "kind": "Text", "required": False,
                        "flexible-asset-type-id": 42, "use-for-title": i == 0,
                    }} for i, key in enumerate(("product", "secondary-owner"))
                ]
                return {"data": fields, "meta": {
                    "current-page": 1, "total-pages": 1, "total-count": 2,
                }}
            if path == "/flexible_assets":
                assert params["filter[organization-id]"] == 81
                assert params["filter[flexible-asset-type-id]"] == 42
                records = [deepcopy(self.record)] if self.exists else []
                return {"data": records, "meta": {
                    "current-page": 1, "total-pages": 1, "total-count": len(records),
                }}
            if path == f"/{self.route}/101":
                if self.deletes and self.readback_error:
                    raise self.readback_error
                if self.deletes and self.invalid_readback:
                    return {"errors": [{"status": "404"}]}
                if not self.exists:
                    raise ConnectorTransportError("missing", status_code=404)
                return {"data": deepcopy(self.record), **(deepcopy(self.include) if params else {})}
            raise AssertionError("Unexpected disposable GET " + path)
        if method in {"POST", "PATCH"}:
            assert path in {f"/organizations/81/relationships/{self.route}", f"/{self.route}/101"}
            self.exists = True
            attrs = {k.replace("_", "-"): v for k, v in json["data"]["attributes"].items()}
            self.record["attributes"].update(deepcopy(attrs))
            self.record["attributes"]["updated-at"] += "-next"
            return {"data": {"type": self.kind, "id": "101"}}
        assert method == "DELETE"
        if self.kind == "documents":
            assert path == "/organizations/81/relationships/documents"
            assert json == {"data": [{"type": "documents", "attributes": {"id": 101}}]}
        else:
            assert path == "/flexible_assets/101"
            assert json is None
        self.deletes += 1
        if self.delete_error:
            raise self.delete_error
        if not self.keep_after_delete:
            self.exists = False
        return {"data": [deepcopy(self.record)]} if self.kind == "documents" else {}


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, CRUD_PROFILE_VALUE)


def harness(tmp_path, kind="documents"):
    provider, scope, audit = DisposableProvider(kind), Scope(), Audit()
    ledger = SQLiteItGlueCreationClaimStore(tmp_path / "claims.sqlite3")
    writer = ItGlueGovernedRecordWriter(provider, Secrets(), scope, audit, ledger)
    return writer, provider, scope, audit, ledger


def request(kind="documents", *, principal="synthetic-technician", client="client-disposable",
            tenant="aot", mode="execute", **changes):
    cap = "it_glue.document.delete" if kind == "documents" else "it_glue.flexible_asset.delete"
    return ConnectorRequest(
        ConnectorContext(
            correlation_id="disposable-delete-20261209", principal_id=principal,
            organization_id=tenant, client_id=client, capability=cap, mode=mode,
        ),
        {"resource_id": 101, "confirm_resource_id": 101, "delete_requested": True,
         "request_id": "disposable-delete-request-0001", **changes},
    )


@pytest.mark.parametrize("kind", ["documents", "flexible-assets"])
def test_disposable_create_update_delete_lifecycle_and_bystander_preserved(tmp_path, kind):
    writer, provider, _, audit, ledger = harness(tmp_path, kind)
    original_bystander = deepcopy(provider.bystander)
    provider.exists = False
    family = "it_glue.document" if kind == "documents" else "it_glue.flexible_asset"
    ctx = request(kind).context
    create_args = ({"name": "Disposable procedure"} if kind == "documents" else {
        "flexible_asset_type_id": 42,
        "traits": {"product": "disposable product", "secondary-owner": "preserve-owner"},
    })
    create = ConnectorRequest(replace(ctx, capability=family + ".create"), {
        **create_args, "request_id": "disposable-create-request-0001",
    })
    created = writer.execute_governed_execution(writer.prepare_governed_execution(create))
    assert created.data["resource_id"] == 101
    update_args = ({"name": "Disposable procedure reviewed"} if kind == "documents" else {
        "traits": {"product": "reviewed disposable product"},
    })
    update = ConnectorRequest(replace(ctx, capability=family + ".update"), {
        "resource_id": 101, "request_id": "disposable-update-request-0001", **update_args,
    })
    updated = writer.execute_governed_execution(writer.prepare_governed_execution(update))
    assert updated.data["jasonVerification"]["readbackVerified"]
    if kind == "flexible-assets":
        assert provider.record["attributes"]["traits"]["secondary-owner"] == "preserve-owner"
    plan = writer.prepare_governed_execution(request(kind))
    assert provider.deletes == 0
    assert plan.action_method == "DELETE" and plan.resource_identifier == "101"
    assert "disposable-provider-key" not in repr(plan)
    assert "Disposable procedure" not in str(plan.payload)
    deleted = writer.execute_governed_execution(plan)
    assert deleted.data["resource_id"] == 101 and deleted.data["organization_id"] == 81
    assert deleted.data["deletion_state"] == "absent"
    assert deleted.data["record_url"] == provider.record["attributes"]["resource-url"]
    assert deleted.data["jasonVerification"] == {
        "readbackVerified": True, "resourceAbsent": True,
        "organizationReadable": True, "httpStatus": 404,
    }
    assert not provider.exists and provider.deletes == 1
    assert provider.bystander == original_bystander
    assert [c[0:2] for c in provider.calls[-2:]] == [
        ("GET", f"/{provider.route}/101"), ("GET", "/organizations/81"),
    ]
    assert sum(event == "connector.mutation.verified" for event, _ in audit.events) == 3
    assert "disposable-provider-key" not in str(audit.events)
    assert "preserve-owner" not in str(audit.events)
    with ledger._connect() as connection:
        assert connection.execute("SELECT DISTINCT state FROM itglue_create_claims").fetchall() == [("verified",)]


@pytest.mark.parametrize("changes", [
    {"resource_id": True}, {"resource_id": 0}, {"resource_id": "101/102"},
    {"resource_id": [101]}, {"confirm_resource_id": 102},
    {"delete_requested": False}, {"delete_requested": "true"},
    {"request_id": "short"}, {"organization_id": 81}, {"approved": True},
])
def test_exact_explicit_input_only_before_provider_access(tmp_path, changes):
    writer, provider, *_ = harness(tmp_path)
    with pytest.raises((ConnectorAuthorizationError, ValueError)):
        writer.prepare_governed_execution(request(**changes))
    assert provider.calls == []


@pytest.mark.parametrize("changes", [
    {"principal": "untrusted"}, {"client": "different"}, {"client": None},
    {"tenant": "other"}, {"mode": "observe"},
])
def test_untrusted_requester_or_cross_tenant_client_cannot_delete(tmp_path, changes):
    writer, provider, *_ = harness(tmp_path)
    with pytest.raises(ConnectorAuthorizationError):
        writer.prepare_governed_execution(request(**changes))
    assert provider.calls == []


@pytest.mark.parametrize("profile", [
    None, PROFILE_VALUE, CONTENT_PROFILE_VALUE, ATTACHMENT_PROFILE_VALUE, NOTES_PROFILE_VALUE,
])
def test_prior_profile_and_direct_execute_do_not_grant_delete(tmp_path, monkeypatch, profile):
    writer, provider, *_ = harness(tmp_path)
    if profile is None:
        monkeypatch.delenv(PROFILE_ENV, raising=False)
    else:
        monkeypatch.setenv(PROFILE_ENV, profile)
    with pytest.raises(PermissionError):
        writer.prepare_governed_execution(request())
    with pytest.raises(ConnectorAuthorizationError, match="J102_PLAN_REQUIRED"):
        writer.execute(request())
    assert provider.calls == []


@pytest.mark.parametrize("change", [
    {"action_method": "PATCH"}, {"resource_identifier": "102"},
    {"normalized_path": "/documents"}, {"resource_type": "documentation_flexible_asset"},
    {"parameters": {"organization_id": 82}}, {"payload": {"delete_requested": False}},
])
def test_approved_exact_plan_changes_rejected_without_delete(tmp_path, change):
    writer, provider, *_ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    with pytest.raises(ConnectorAuthorizationError, match="PLAN_TAMPERED"):
        writer.execute_governed_execution(replace(plan, **change))
    assert provider.deletes == 0


@pytest.mark.parametrize("change", [
    {"name": "another technician's revision"}, {"updated-at": "revision-2"},
    {"organization-id": 82}, {"restricted": True}, {"archived": True},
])
def test_current_exact_record_rechecked_before_delete(tmp_path, change):
    writer, provider, *_ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    provider.record["attributes"].update(change)
    with pytest.raises(ConnectorAuthorizationError):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 0


def test_effective_authority_and_client_mapping_rechecked_before_delete(tmp_path):
    writer, provider, scope, *_ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    scope.allowed = False
    with pytest.raises(ConnectorAuthorizationError, match="REQUESTER_DENIED"):
        writer.execute_governed_execution(plan)
    scope.allowed, scope.org_id = True, 82
    with pytest.raises(ConnectorAuthorizationError, match="CLIENT_SCOPE_CHANGED"):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 0


@pytest.mark.parametrize("kind", ["documents", "flexible-assets"])
@pytest.mark.parametrize("linked", ["included", "relationship", "unknown", "omitted"])
def test_linked_or_unknown_relationships_block_delete(tmp_path, kind, linked):
    writer, provider, *_ = harness(tmp_path, kind)
    if linked == "included":
        provider.include = {"included": [{"id": "9", "type": "attachments"}]}
    elif linked in {"relationship", "unknown"}:
        key = "related-items" if linked == "relationship" else "unknown-children"
        provider.record["relationships"] = {key: {"data": [{"id": "9", "type": "related-items"}]}}
    else:
        provider.include = {}
    with pytest.raises(ConnectorAuthorizationError, match="(LINKED|RELATIONSHIPS_UNVERIFIED)"):
        writer.prepare_governed_execution(request(kind))
    assert provider.deletes == 0


def test_explicit_empty_relationships_are_sufficient_without_included(tmp_path):
    writer, provider, *_ = harness(tmp_path)
    provider.include = {}
    provider.record["relationships"] = {
        "attachments": {"data": []}, "related-items": {"data": []},
    }
    writer.execute_governed_execution(writer.prepare_governed_execution(request()))
    assert provider.deletes == 1


@pytest.mark.parametrize("children", [
    {"data": [{"id": "102", "type": "documents"}]},
    {"data": [], "links": {"next": "https://api.itglue.com/next"}},
    {"data": [], "meta": {"total-count": 1}},
    {"data": None},
])
def test_child_document_or_incomplete_child_inventory_blocks_delete(tmp_path, children):
    writer, provider, *_ = harness(tmp_path)
    provider.children = children
    with pytest.raises(ConnectorAuthorizationError):
        writer.prepare_governed_execution(request())
    assert provider.deletes == 0


def test_new_link_added_after_approval_blocks_delete(tmp_path):
    writer, provider, *_ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    provider.include = {"included": [{"id": "9", "type": "attachments"}]}
    with pytest.raises(ConnectorAuthorizationError, match="LINKED_RECORDS"):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 0


@pytest.mark.parametrize("content", [
    {"resource-type": "Document::Gallery", "document-images": [{"id": "9"}]},
    {"resource-type": "Document::Step"},
    {"resource-type": "Document::Text", "document-images": {}},
    {"resource-type": "Document::Text", "content": '<p><img src="document-image"></p>'},
])
def test_document_linked_images_or_unknown_image_inventory_denied(tmp_path, content):
    writer, provider, *_ = harness(tmp_path)
    provider.record["attributes"]["sections"] = [
        {"id": "5", "type": "document-sections", "attributes": content},
    ]
    with pytest.raises(ConnectorAuthorizationError):
        writer.prepare_governed_execution(request())
    assert provider.deletes == 0


@pytest.mark.parametrize("traits", [
    {"owner": {"type": "Tag", "values": [{"id": 9}]}},
    {"manual": {"type": "Upload", "values": [{"id": 9}]}},
    {"api-secret": "do not disclose"}, {"owner": {"unexpected": "shape"}},
])
def test_flexible_asset_linked_or_sensitive_traits_denied(tmp_path, traits):
    writer, provider, *_ = harness(tmp_path, "flexible-assets")
    provider.record["attributes"]["traits"] = traits
    with pytest.raises(ConnectorAuthorizationError):
        writer.prepare_governed_execution(request("flexible-assets"))
    assert provider.deletes == 0


@pytest.mark.parametrize("failure", [403, 500, "network", "still-present", "body-only-404"])
def test_only_real_http404_verifies_deletion(tmp_path, failure):
    writer, provider, _, audit, _ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    if failure == "still-present":
        provider.keep_after_delete = True
    elif failure == "body-only-404":
        provider.invalid_readback = True
    else:
        provider.readback_error = ConnectorTransportError(
            "sensitive diagnostic must not enter audit", status_code=failure if type(failure) is int else None,
        )
    with pytest.raises(RuntimeError, match="OUTCOME_UNKNOWN_RECONCILE_REQUIRED"):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 1
    assert not any(e == "connector.mutation.verified" for e, _ in audit.events)
    assert any(event == "connector.mutation.failed" and details.get("outcome") == "unknown"
               for event, details in audit.events)
    assert "sensitive diagnostic" not in str(audit.events)


def test_404_without_successful_organization_control_read_does_not_verify(tmp_path):
    writer, provider, _, audit, _ = harness(tmp_path)
    plan = writer.prepare_governed_execution(request())
    provider.control_error = ConnectorTransportError("revoked", status_code=403)
    with pytest.raises(RuntimeError, match="OUTCOME_UNKNOWN"):
        writer.execute_governed_execution(plan)
    assert not any(e == "connector.mutation.verified" for e, _ in audit.events)


@pytest.mark.parametrize("status", [403, 422, 423, None])
def test_rejected_or_ambiguous_delete_has_durable_no_retry_claim(tmp_path, status):
    writer, provider, _, audit, ledger = harness(tmp_path, "flexible-assets")
    plan = writer.prepare_governed_execution(request("flexible-assets"))
    provider.delete_error = ConnectorTransportError("provider private details", status_code=status)
    with pytest.raises(RuntimeError, match="(PROVIDER_REJECTED|OUTCOME_UNKNOWN)"):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 1
    assert audit.events[-1][0] == "connector.mutation.failed"
    assert any(event == "connector.mutation.failed" and details.get("reconciliation_required") is True
               for event, details in audit.events)
    assert "provider private details" not in str(audit.events)
    reopened = replace(writer, creation_claims=SQLiteItGlueCreationClaimStore(ledger.path))
    # Changing the request ID cannot re-dispatch an uncertain exact target.
    retry = reopened.prepare_governed_execution(request(
        "flexible-assets", request_id="different-delete-request-0002",
    ))
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED_RECONCILE_REQUIRED"):
        reopened.execute_governed_execution(retry)
    assert provider.deletes == 1


def test_missing_durable_claim_store_blocks_dispatch(tmp_path):
    writer, provider, *_ = harness(tmp_path)
    writer = replace(writer, creation_claims=None)
    plan = writer.prepare_governed_execution(request())
    with pytest.raises(ConnectorAuthorizationError, match="MUTATION_GUARD_REQUIRED"):
        writer.execute_governed_execution(plan)
    assert provider.deletes == 0
