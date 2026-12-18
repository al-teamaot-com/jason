"""Disposable in-memory provider tests; these are not live IT Glue acceptance."""
from copy import deepcopy
from dataclasses import replace

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorTransportError
from connectors.it_glue.governed_record_write import CRUD_PROFILE_VALUE, PROFILE_ENV
from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore
from test_it_glue_governed_record_write import harness, request, Transport


def page(data):
    return {"data": deepcopy(data), "meta": {"current-page": 1, "total-pages": 1}}


class ScopedProvider(Transport):
    def __init__(self):
        super().__init__()
        self.type_record = {"id": "42", "type": "flexible-asset-types", "attributes": {
            "name": "Disposable Product Champion", "enabled": True, "updated-at": "type-v1"}}
        self.fields = [{"id": str(i), "type": "flexible-asset-fields", "attributes": {
            "flexible-asset-type-id": 42, "name-key": key, "kind": kind,
            "required": key == "product", "use-for-title": key == "product",
            "updated-at": "field-v1", **extra}}
            for i, (key, kind, extra) in enumerate([
                ("product", "Text", {}), ("owner", "Text", {}),
                ("responsibilities", "Textbox", {}),
                ("procedure", "Tag", {"tag-type": "Documents"}),
                ("review-date", "Date", {}), ("notes", "Text", {}),
                ("status", "Select", {"default-value": "Active\nReview"}),
            ], 1)]
        self.existing["attributes"].update({"flexible-asset-type-id": 42,
            "resource-url": "https://example.itglue.com/81/assets/101",
            "traits": {"product": "Test Product", "owner": "Lindsey",
                       "responsibilities": "Original duties", "notes": None,
                       "procedure": {"type": "Documents", "values": [{"id": 900, "name": "Procedure"}]}}})
        self.link_org = 81
        self.duplicates = []
        self.timeout_after_mutation = False

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20):
        path = url.removeprefix("https://api.itglue.com")
        if method == "GET":
            if path == "/flexible_asset_types/42":
                return {"data": deepcopy(self.type_record)}
            if path == "/flexible_asset_types/42/relationships/flexible_asset_fields":
                return page(self.fields)
            if path == "/flexible_assets":
                assert params["filter[organization-id]"] == 81
                assert params["filter[flexible-asset-type-id]"] == 42
                return page(self.duplicates)
            if path == "/organizations/81/relationships/documents":
                return page(self.duplicates)
            if path == "/documents/900":
                return {"data": {"id": "900", "type": "documents", "attributes": {
                    "organization-id": self.link_org, "restricted": False}}}
        result = super().request(method=method, url=url, headers=headers,
                                 params=params, json=json, timeout_seconds=timeout_seconds)
        if method == "PATCH" and self.timeout_after_mutation:
            self.timeout_after_mutation = False
            raise ConnectorTransportError("test timeout")
        return result


@pytest.fixture
def ready_v5(monkeypatch, tmp_path):
    monkeypatch.setenv(PROFILE_ENV, CRUD_PROFILE_VALUE)
    provider = ScopedProvider()
    writer, _, _, _, audit, claims = harness()
    claims = SQLiteItGlueCreationClaimStore(tmp_path / "claims.sqlite3")
    writer = replace(writer, transport=provider, creation_claims=claims)
    return writer, provider, audit, claims


def update(traits, request_id="disposable-update-0001"):
    return request("it_glue.flexible_asset.update", **{
        "resource_id": 101, "traits": traits, "request_id": request_id})


def test_v5_update_preserves_unrelated_values_nulls_and_expanded_tag(ready_v5):
    writer, provider, audit, _ = ready_v5
    result = writer.execute_governed_execution(writer.prepare_governed_execution(
        update({"owner": "Adam"})))
    attrs = provider.existing["attributes"]
    assert attrs["traits"] == {"product": "Test Product", "owner": "Adam",
        "responsibilities": "Original duties", "notes": None, "procedure": [900]}
    assert result.data["resource_id"] == 101 and result.data["organization_id"] == 81
    assert result.data["resource_url"] == "https://example.itglue.com/81/assets/101"
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert audit.events[-1][0] == "connector.mutation.verified"


@pytest.mark.parametrize("traits", [
    {"unknown": "x"}, {"product": None}, {"review-date": "tomorrow"},
    {"status": "Unavailable"}, {"procedure": [{"id": 900}]},
])
def test_schema_invalid_values_rejected_before_mutation(ready_v5, traits):
    writer, provider, _, _ = ready_v5
    with pytest.raises((ValueError, ConnectorAuthorizationError)):
        writer.prepare_governed_execution(update(traits))
    assert not provider.writes


def test_cross_organization_tag_assignment_denied(ready_v5):
    writer, provider, _, _ = ready_v5
    provider.link_org = 999
    with pytest.raises(ConnectorAuthorizationError, match="TAG_TARGET_OUTSIDE"):
        writer.prepare_governed_execution(update({"procedure": [900]}))
    assert not provider.writes


def test_new_tag_scope_is_revalidated_before_dispatch(ready_v5):
    writer, provider, _, _ = ready_v5
    provider.existing["attributes"]["traits"].pop("procedure")
    plan = writer.prepare_governed_execution(update({"procedure": [900]}))
    provider.link_org = 999
    with pytest.raises(ConnectorAuthorizationError, match="TAG_TARGET_OUTSIDE"):
        writer.execute_governed_execution(plan)
    assert provider.writes == 0


def test_vendor_show_in_menu_alias_and_tag_type_checked(ready_v5):
    writer, provider, _, _ = ready_v5
    provider.type_record["attributes"].pop("enabled")
    provider.type_record["attributes"]["show-in-menu"] = True
    writer.prepare_governed_execution(update({"owner": "Adam"}))
    provider.existing["attributes"]["traits"]["procedure"]["type"] = "Contacts"
    with pytest.raises(ConnectorAuthorizationError, match="TAG_READ_TYPE_MISMATCH"):
        writer.prepare_governed_execution(update({"owner": "Adam"}))
    assert provider.writes == 0


def test_schema_change_after_approval_requires_new_plan(ready_v5):
    writer, provider, _, _ = ready_v5
    plan = writer.prepare_governed_execution(update({"owner": "Adam"}))
    provider.fields[1]["attributes"]["kind"] = "Checkbox"
    with pytest.raises(ConnectorAuthorizationError, match="SCHEMA_CHANGED"):
        writer.execute_governed_execution(plan)
    assert not provider.writes


def test_unrelated_concurrent_trait_edit_is_not_overwritten(ready_v5):
    writer, provider, _, _ = ready_v5
    plan = writer.prepare_governed_execution(update({"owner": "Adam"}))
    provider.existing["attributes"]["traits"]["responsibilities"] = "Concurrent edit"
    with pytest.raises(ConnectorAuthorizationError, match="STALE_RESOURCE"):
        writer.execute_governed_execution(plan)
    assert not provider.writes


def test_duplicate_product_title_discovered_even_with_different_values(ready_v5):
    writer, provider, _, _ = ready_v5
    provider.duplicates = [provider.existing]
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_EXISTS_USE_EXACT_ID"):
        writer.prepare_governed_execution(request("it_glue.flexible_asset.create", **{
            "flexible_asset_type_id": 42, "traits": {"product": "Test Product", "owner": "Adam"},
            "request_id": "disposable-create-0001"}))
    assert not provider.writes


def test_duplicate_document_same_folder_is_rejected(ready_v5):
    writer, provider, _, _ = ready_v5
    provider.duplicates = [{"id": "77", "type": "documents", "attributes": {
        "organization-id": 81, "name": "Disposable Procedure", "document-folder-id": None}}]
    with pytest.raises(ConnectorAuthorizationError, match="DOCUMENT_ALREADY_EXISTS"):
        writer.prepare_governed_execution(request("it_glue.document.create", **{
            "name": "Disposable Procedure", "request_id": "disposable-create-0002"}))
    assert not provider.writes


def test_ambiguous_update_is_reconciled_without_redispatch(ready_v5):
    writer, provider, audit, _ = ready_v5
    provider.timeout_after_mutation = True
    plan = writer.prepare_governed_execution(update({"owner": "Adam"}))
    with pytest.raises(ConnectorTransportError):
        writer.execute_governed_execution(plan)
    count = provider.writes
    result = writer.execute_governed_execution(writer.prepare_governed_execution(update({"owner": "Adam"})))
    assert result.data["mutation_performed"] is False
    assert provider.writes == count == 1
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        writer.execute_governed_execution(writer.prepare_governed_execution(update({"owner": "Lindsey"})))
    assert provider.writes == 1
    assert any(e[0] == "connector.mutation.failed" for e in audit.events)


def test_corrupt_readback_never_reports_success(ready_v5):
    writer, provider, audit, _ = ready_v5
    plan = writer.prepare_governed_execution(update({"owner": "Adam"}))
    provider.readback_corrupt = True
    with pytest.raises(RuntimeError):
        writer.execute_governed_execution(plan)
    assert audit.events[-1][0] == "connector.mutation.failed"


def test_competing_writer_cannot_check_and_dispatch_same_preimage(ready_v5):
    writer, provider, _, claims = ready_v5
    first = writer.prepare_governed_execution(update({"owner": "Adam"}))
    second = writer.prepare_governed_execution(update({"responsibilities": "Competing change"},
                                                     "disposable-update-0002"))
    another = replace(writer, creation_claims=SQLiteItGlueCreationClaimStore(claims.path))
    with claims.mutation_guard():
        with pytest.raises(ConnectorAuthorizationError, match="MUTATION_BUSY"):
            another.execute_governed_execution(second)
    assert provider.writes == 0
    writer.execute_governed_execution(first)
    with pytest.raises(ConnectorAuthorizationError, match="STALE_RESOURCE"):
        another.execute_governed_execution(second)
    assert provider.writes == 1
    assert provider.existing["attributes"]["traits"]["responsibilities"] == "Original duties"


def test_v5_requires_real_mutation_guard_contract(ready_v5):
    writer, provider, _, _ = ready_v5
    plan = writer.prepare_governed_execution(update({"owner": "Adam"}))
    with pytest.raises(ConnectorAuthorizationError, match="MUTATION_GUARD_REQUIRED"):
        replace(writer, creation_claims=object()).execute_governed_execution(plan)
    assert provider.writes == 0
