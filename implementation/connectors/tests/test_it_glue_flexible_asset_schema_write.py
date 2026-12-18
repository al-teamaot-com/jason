"""Simulated disposable-provider tests; not live IT Glue acceptance."""
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import replace
from urllib.parse import urlsplit

import pytest

from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from connectors.it_glue.governed_record_write import PROFILE_ENV, ItGlueGovernedRecordWriter, _sha
from connectors.it_glue.flexible_asset_schema_write import (
    SCHEMA_CAPABILITIES, execute_schema, list_collection, prepare_schema,
)


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, details):
        self.events.append((event, deepcopy(details)))


class Secrets:
    def __init__(self):
        self.calls = 0

    def resolve(self, name, context):
        self.calls += 1
        assert name == "it_glue.readwrite"
        return {"api_key": "simulated-private-schema-key"}


class Scope:
    allowed = True

    def require_authorized(self, context):
        raise AssertionError("Schemas must not infer organization write authority")

    def require_schema_authorized(self, context):
        if not self.allowed or context.principal_id != "schema-manager" or context.client_id is not None:
            raise ConnectorAuthorizationError("SCHEMA_ACCOUNT_AUTHORITY_DENIED")

    def organization_id_for_client(self, *, client_id):
        raise AssertionError("An account-wide schema has no organization ID")


class Claims:
    def __init__(self):
        self.claimed, self.verified = {}, set()

    def claim_once(self, *, key, payload_sha256):
        if key in self.claimed:
            return False
        self.claimed[key] = payload_sha256
        return True

    def mark_verified(self, *, key, payload_sha256):
        assert self.claimed[key] == payload_sha256
        self.verified.add(key)

    def mutation_guard(self):
        # Only this in-memory fixture; production requires the real SQLite guard.
        return nullcontext()


def type_record(rid=11, name="Existing Products"):
    return {"id": str(rid), "type": "flexible-asset-types", "attributes": {
        "name": name, "description": "Preserve description", "show-in-menu": True,
        "icon": "briefcase", "updated-at": "2026-12-09T12:00:00Z",
        "created-at": "2026-12-01T12:00:00Z",
        "resource-url": "https://example.itglue.com/types/" + str(rid),
    }}


def field_record(rid=21, type_id=11, name="Product", **attrs):
    values = {
        "flexible-asset-type-id": type_id, "name": name, "name-key": name.lower().replace(" ", "-"),
        "kind": "Text", "order": 1, "required": False, "use-for-title": True,
        "show-in-list": True, "expiration": False, "hint": "Preserve hint",
        "updated-at": "2026-12-09T12:00:00Z", "created-at": "2026-12-01T12:00:00Z",
    }
    values.update(attrs)
    return {"id": str(rid), "type": "flexible-asset-fields", "attributes": values,
            "relationships": {
                "flexible-asset-type": {"data": {"id": str(type_id), "type": "flexible-asset-types"}},
                "remote-asset-field": {"data": None},
            }}


class DisposableProvider:
    """Only in-memory fake records; no network or real credentials."""

    def __init__(self):
        self.types = {11: type_record()}
        self.fields = {
            21: field_record(),
            22: field_record(22, name="Objectives", order=2, kind="Textbox",
                             **{"use-for-title": False, "show-in-list": False}),
        }
        self.assets, self.calls, self.mutations = [], [], []
        self.next_id = 100
        self.fail_after_write = self.corrupt_readback = self.corrupt_unrelated = False
        self.keep_deleted = self.repeat_pages = False
        self.fail_write_status = self.after_read_status = self.after_control_status = None
        self.bad_pagination = None

    def _page(self, items, params):
        number = 1 if self.repeat_pages else params["page[number]"]
        size = params["page[size]"]
        batch = items[(number - 1) * size:number * size]
        pages = max(1, (len(items) + size - 1) // size)
        result = {"data": deepcopy(batch), "meta": {
            "current-page": params["page[number]"], "total-pages": pages, "total-count": len(items),
            "next-page": params["page[number]"] + 1 if params["page[number]"] < pages else None,
        }}
        if params.get("include") == "remote_asset_field":
            result["included"] = []
        if self.bad_pagination == "missing":
            result.pop("meta")
        elif self.bad_pagination == "count":
            result["meta"]["total-count"] += 1
        elif self.bad_pagination == "pages":
            result["meta"]["total-pages"] = 0
        elif self.bad_pagination == "next":
            result["meta"]["next-page"] = 90
        return result

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=20.0):
        assert headers["x-api-key"] == "simulated-private-schema-key"
        path = urlsplit(url).path
        parts = path.strip("/").split("/")
        self.calls.append((method, path, deepcopy(params), deepcopy(json)))
        is_field = "flexible_asset_fields" in parts
        collection = parts[-1] in {"flexible_asset_types", "flexible_asset_fields", "flexible_assets"}
        if method == "GET":
            if collection:
                if self.mutations and self.after_control_status:
                    raise ConnectorTransportError("simulated control failure", status_code=self.after_control_status)
                if parts[-1] == "flexible_asset_types":
                    items = list(self.types.values())
                elif parts[-1] == "flexible_asset_fields":
                    items = list(self.fields.values())
                    if len(parts) > 1:
                        items = [item for item in items if item["attributes"]["flexible-asset-type-id"] == int(parts[1])]
                else:
                    items = [item for item in self.assets if item["attributes"]["flexible-asset-type-id"] == params["filter[flexible-asset-type-id]"]]
                return self._page(sorted(items, key=lambda item: int(item["id"])), params)
            if self.mutations and self.after_read_status:
                raise ConnectorTransportError("simulated readback failure", status_code=self.after_read_status)
            source = self.fields if is_field else self.types
            rid = int(parts[-1])
            if rid not in source:
                raise ConnectorTransportError("simulated not found", status_code=404)
            record = deepcopy(source[rid])
            if self.mutations and self.corrupt_readback:
                record["attributes"]["name"] = "Unexpected content"
            return {"data": record}
        self.mutations.append((method, path, deepcopy(json)))
        if method != "DELETE":
            # These values match the documented wire examples, independently
            # of the adapter's internal dash-case resource identifiers.
            assert json["data"]["type"] == ("flexible-asset-fields" if is_field else "flexible_asset_types")
        if self.fail_write_status:
            raise ConnectorTransportError("simulated rejection", status_code=self.fail_write_status)
        source = self.fields if is_field else self.types
        if method == "POST":
            rid = self.next_id
            self.next_id += 1
            attrs = deepcopy(json["data"]["attributes"])
            if is_field:
                source[rid] = field_record(rid, int(parts[1]), **attrs)
            else:
                name = attrs.pop("name")
                if "enabled" in attrs:
                    attrs["show-in-menu"] = attrs.pop("enabled")
                source[rid] = type_record(rid, name)
                source[rid]["attributes"].update(attrs)
                for entry in json["data"]["relationships"]["flexible-asset-fields"]["data"]:
                    assert entry["type"] == "flexible_asset_fields"
                    fid = self.next_id
                    self.next_id += 1
                    self.fields[fid] = field_record(fid, rid, **entry["attributes"])
        else:
            rid = int(parts[-1])
            if method == "PATCH":
                attrs = deepcopy(json["data"]["attributes"])
                if not is_field and "enabled" in attrs:
                    attrs["show-in-menu"] = attrs.pop("enabled")
                source[rid]["attributes"].update(attrs)
                source[rid]["attributes"]["updated-at"] = "2026-12-09T12:01:00Z"
                if self.corrupt_unrelated:
                    source[rid]["attributes"]["created-at"] = "Unexpected alteration"
            elif method == "DELETE" and not self.keep_deleted:
                source.pop(rid)
                if not is_field:
                    self.fields = {key: value for key, value in self.fields.items()
                                   if value["attributes"]["flexible-asset-type-id"] != rid}
        if self.fail_after_write:
            raise ConnectorTransportError("simulated timeout after dispatch")
        return {} if method == "DELETE" else {"data": {
            "id": str(rid), "type": "flexible-asset-fields" if is_field else "flexible-asset-types"}}


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, "governed-records-crud-v5")
    monkeypatch.delenv("JASON_IT_GLUE_SCHEMA_MAX_INVENTORY_PAGES", raising=False)
    provider, secrets, scope, audit, claims = DisposableProvider(), Secrets(), Scope(), Audit(), Claims()
    writer = ItGlueGovernedRecordWriter(transport=provider, credentials=secrets,
                authorization=scope, audit=audit, creation_claims=claims)
    return writer, provider, scope, audit, claims, secrets


def request(family="type", action="create", **args):
    values = {"request_id": "schema-simulated-disposable-0001"}
    if family == "field":
        values["flexible_asset_type_id"] = 11
    if action != "create":
        values["resource_id"] = 11 if family == "type" else 22
    if action == "delete":
        values.update({"confirm_resource_id": values["resource_id"], "delete_requested": True})
    values.update(args)
    return ConnectorRequest(ConnectorContext(
        correlation_id="schema-simulated-test", principal_id="schema-manager",
        organization_id="aot", client_id=None,
        capability="it_glue.flexible_asset." + family + "." + action, mode="execute"), values)


def create_type_request(**args):
    values = {"attributes": {"name": "Disposable Product Champion", "description": "Private schema description"},
              "fields": [{"name": "Product", "kind": "Text", "use_for_title": True, "show_in_list": True},
                         {"name": "Responsibilities", "kind": "Textbox"}]}
    values.update(args)
    return request(**values)


def existing_asset(org=81):
    return {"id": "501", "type": "flexible-assets", "attributes": {
        "organization-id": org, "flexible-asset-type-id": 11,
        "traits": {"product": "Keep this product"}, "updated-at": "2026-12-09T12:00:00Z"}}


def test_native_embedded_type_create_independent_schema_readback_and_audit(setup):
    writer, provider, _, audit, claims, _ = setup
    plan = prepare_schema(writer, create_type_request())
    assert not provider.mutations
    assert plan.resource_type == "documentation_flexible_asset_type"
    assert plan.resource_identifier is None
    assert "Private schema description" not in repr(plan)
    assert "simulated-private-schema-key" not in repr(plan)
    result = execute_schema(writer, plan)
    assert len(provider.mutations) == 1
    assert provider.mutations[0][2]["data"]["relationships"]["flexible-asset-fields"]
    assert result.data["resource_id"] == 100
    assert result.data["organization_id"] is None and result.data["scope"] == "account"
    assert result.data["resource_url"].endswith("/100")
    assert result.data["jasonVerification"]["readbackVerified"]
    assert len(claims.verified) == 1
    assert [event for event, _ in audit.events] == [
        "connector.mutation.requested", "connector.mutation.created", "connector.mutation.verified"]
    assert "Private schema description" not in str(audit.events)
    assert "simulated-private-schema-key" not in str(audit.events)
    assert all(item["attributes"]["required"] is False for item in provider.fields.values())


def test_metadata_patch_is_partial_and_preserves_fields(setup):
    writer, provider, *_ = setup
    before = deepcopy(provider.fields)
    result = execute_schema(writer, prepare_schema(writer, request(action="update", attributes={"description": "Changed"})))
    assert provider.mutations == [("PATCH", "/flexible_asset_types/11", {
        "data": {"type": "flexible_asset_types", "attributes": {"description": "Changed"}}})]
    assert provider.fields == before
    assert provider.types[11]["attributes"]["name"] == "Existing Products"
    assert result.data["mutation_performed"]


def test_field_create_patch_delete_disposable_lifecycle(setup):
    writer, provider, *_ = setup
    original = deepcopy(provider.fields)
    created = execute_schema(writer, prepare_schema(writer, request("field",
        attributes={"name": "Review Notes", "kind": "Textbox"})))
    rid = created.data["resource_id"]
    assert provider.fields[rid]["attributes"]["required"] is False
    execute_schema(writer, prepare_schema(writer, request("field", "update", resource_id=rid,
        attributes={"hint": "Review monthly"}, request_id="schema-simulated-disposable-update")))
    deleted = execute_schema(writer, prepare_schema(writer, request("field", "delete", resource_id=rid,
        confirm_resource_id=rid, request_id="schema-simulated-disposable-delete")))
    assert deleted.data["deleted"] and deleted.data["jasonVerification"]["deletionState"] == "not_found"
    assert provider.fields == original


def test_empty_type_delete_is_exact_and_control_read_verified(setup):
    writer, provider, _, _, claims, _ = setup
    result = execute_schema(writer, prepare_schema(writer, request(action="delete")))
    assert provider.mutations == [("DELETE", "/flexible_asset_types/11", None)]
    assert 11 not in provider.types and result.data["deleted"]
    assert provider.calls[-1][:2] == ("GET", "/flexible_asset_types")
    assert len(claims.verified) == 1


@pytest.mark.parametrize("args", [
    {"delete_requested": False}, {"delete_requested": "true"},
    {"confirm_resource_id": 12}, {"confirm_resource_id": True}, {"resource_id": "0"},
])
def test_delete_requires_exact_identifier_and_intent(setup, args):
    writer, provider, *_ = setup
    with pytest.raises((ValueError, ConnectorAuthorizationError)):
        prepare_schema(writer, request(action="delete", **args))
    assert not provider.mutations


@pytest.mark.parametrize("change", ["deny", "client", "principal", "tenant", "mode"])
def test_account_authority_precedes_credentials_and_provider(setup, change):
    writer, provider, scope, _, _, secrets = setup
    req = create_type_request()
    if change == "deny":
        scope.allowed = False
    else:
        key, value = {"client": ("client_id", "client-17"), "principal": ("principal_id", "reader"),
                      "tenant": ("organization_id", "other"), "mode": ("mode", "observe")}[change]
        req = replace(req, context=replace(req.context, **{key: value}))
    with pytest.raises(ConnectorAuthorizationError):
        prepare_schema(writer, req)
    assert not provider.calls and not secrets.calls


def test_authority_rechecked_before_dispatch(setup):
    writer, provider, scope, *_ = setup
    plan = prepare_schema(writer, create_type_request())
    scope.allowed = False
    with pytest.raises(ConnectorAuthorizationError):
        execute_schema(writer, plan)
    assert not provider.mutations


@pytest.mark.parametrize("change", ["path", "payload", "parameters", "identifier", "method", "symbols"])
def test_exact_plan_tampering_denied(setup, change):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="update", attributes={"description": "Update"}))
    changes = {
        "path": {"normalized_path": "/flexible_asset_types/99"},
        "payload": {"payload": {**plan.payload, "scope": "client"}},
        "parameters": {"parameters": {**plan.parameters, "extra": "tampered"}},
        "identifier": {"resource_identifier": "99"},
        "method": {"action_method": "DELETE"},
        "symbols": {"symbolic_resolutions": {"extra": "tampered"}},
    }
    with pytest.raises(ConnectorAuthorizationError, match="PLAN_TAMPERED"):
        execute_schema(writer, replace(plan, **changes[change]))
    assert not provider.mutations


def test_stale_preimage_with_unchanged_timestamp_denied(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="update", attributes={"description": "New"}))
    provider.types[11]["attributes"]["icon"] = "Concurrent edit"
    with pytest.raises(ConnectorAuthorizationError, match="STALE_PREIMAGE"):
        execute_schema(writer, plan)
    assert not provider.mutations


@pytest.mark.parametrize("guard", ["expected_revision", "expected_sha256"])
def test_optional_stale_caller_guard_denied(setup, guard):
    writer, provider, *_ = setup
    with pytest.raises(ConnectorAuthorizationError, match="EXPECTED_"):
        prepare_schema(writer, request(action="update", attributes={"description": "New"}, **{guard: "stale"}))
    assert not provider.mutations


def test_optional_matching_guards(setup):
    writer, provider, *_ = setup
    attrs = provider.types[11]["attributes"]
    result = execute_schema(writer, prepare_schema(writer, request(action="update",
        attributes={"description": "New"}, expected_revision=attrs["updated-at"], expected_sha256=_sha(attrs))))
    assert result.data["jasonVerification"]["readbackVerified"]


@pytest.mark.parametrize("org", [81, 999])
def test_type_delete_rejects_assets_in_any_organization(setup, org):
    writer, provider, *_ = setup
    provider.assets.append(existing_asset(org))
    with pytest.raises(ConnectorAuthorizationError, match="TYPE_IN_USE"):
        prepare_schema(writer, request(action="delete"))
    assert not provider.mutations
    assert all("filter[organization-id]" not in params for _, path, params, _ in provider.calls if path == "/flexible_assets")


def test_type_delete_rejects_tag_reference(setup):
    writer, provider, *_ = setup
    provider.types[12] = type_record(12, "Linked Type")
    provider.fields[30] = field_record(30, 12, "Linked Products", kind="Tag",
                                      **{"tag-type": "FlexibleAssetType: 11", "use-for-title": False})
    with pytest.raises(ConnectorAuthorizationError, match="TYPE_REFERENCED"):
        prepare_schema(writer, request(action="delete"))
    assert not provider.mutations


@pytest.mark.parametrize("change", ["delete", "kind", "required", "options"])
def test_breaking_field_changes_reject_existing_assets(setup, change):
    writer, provider, *_ = setup
    provider.assets.append(existing_asset())
    if change == "delete":
        req = request("field", "delete")
    elif change == "options":
        provider.fields[22]["attributes"].update({"kind": "Select", "default-value": "A\nB"})
        req = request("field", "update", attributes={"default_value": "A"})
    else:
        req = request("field", "update", attributes={change: "Text" if change == "kind" else True})
    with pytest.raises(ConnectorAuthorizationError, match="BREAKING_CHANGE_IN_USE"):
        prepare_schema(writer, req)
    assert not provider.mutations


def test_additive_optional_fields_and_select_options_with_existing_assets(setup):
    writer, provider, *_ = setup
    provider.assets.append(existing_asset())
    execute_schema(writer, prepare_schema(writer, request("field", attributes={"name": "Lessons", "kind": "Textbox"})))
    provider.fields[22]["attributes"].update({"kind": "Select", "default-value": "A\nB"})
    result = execute_schema(writer, prepare_schema(writer, request("field", "update",
        attributes={"default_value": "A\nB\nC"}, request_id="schema-simulated-select-addition")))
    assert result.data["mutation_performed"]


@pytest.mark.parametrize("family", ["type", "field"])
def test_duplicate_discovery_before_create(setup, family):
    writer, provider, *_ = setup
    req = create_type_request(attributes={"name": " existing products "}) if family == "type" else request(
        "field", attributes={"name": " PRODUCT ", "kind": "Text"})
    with pytest.raises(ConnectorAuthorizationError, match="DUPLICATE_NAME"):
        prepare_schema(writer, req)
    assert not provider.mutations


def test_later_inventory_page_duplicate_not_missed(setup):
    writer, provider, *_ = setup
    provider.types = {i: type_record(i, "Type " + str(i)) for i in range(1, 102)}
    provider.types[101]["attributes"]["name"] = "Disposable Product Champion"
    with pytest.raises(ConnectorAuthorizationError, match="DUPLICATE_NAME"):
        prepare_schema(writer, create_type_request())
    assert [params["page[number]"] for _, _, params, _ in provider.calls] == [1, 2]


@pytest.mark.parametrize("invalid", ["missing", "count", "pages", "next"])
def test_unverified_pagination_denies_mutation(setup, invalid):
    writer, provider, *_ = setup
    provider.bad_pagination = invalid
    with pytest.raises(ConnectorAuthorizationError, match="PAGINATION|INVENTORY"):
        prepare_schema(writer, create_type_request())
    assert not provider.mutations


def test_inventory_repeat_and_budget_denied(setup, monkeypatch):
    writer, provider, *_ = setup
    provider.types = {i: type_record(i, "Type " + str(i)) for i in range(1, 102)}
    provider.repeat_pages = True
    with pytest.raises(ConnectorAuthorizationError, match="DUPLICATE_PAGE"):
        list_collection(writer, "/flexible_asset_types", writer._headers(request().context))
    provider.repeat_pages = False
    monkeypatch.setenv("JASON_IT_GLUE_SCHEMA_MAX_INVENTORY_PAGES", "1")
    with pytest.raises(ConnectorAuthorizationError, match="INVENTORY_INCOMPLETE"):
        prepare_schema(writer, create_type_request())
    assert not provider.mutations


@pytest.mark.parametrize("status", [401, 403, 429, 500, None])
def test_delete_readback_errors_never_mean_absent(setup, status):
    writer, provider, _, audit, claims, _ = setup
    plan = prepare_schema(writer, request(action="delete"))
    if status is None:
        original = provider.request
        def timeout(**kwargs):
            if provider.mutations and kwargs["method"] == "GET":
                raise ConnectorTransportError("simulated timeout")
            return original(**kwargs)
        provider.request = timeout
    else:
        provider.after_read_status = status
    with pytest.raises(ConnectorTransportError):
        execute_schema(writer, plan)
    assert len(provider.mutations) == 1 and not claims.verified
    assert audit.events[-1][0] == "connector.mutation.verification_failed"


def test_delete_404_requires_authenticated_control_read(setup):
    writer, provider, _, _, claims, _ = setup
    plan = prepare_schema(writer, request(action="delete"))
    provider.after_control_status = 403
    with pytest.raises(ConnectorTransportError):
        execute_schema(writer, plan)
    assert not claims.verified


def test_delete_remaining_record_is_failure(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="delete"))
    provider.keep_deleted = True
    with pytest.raises(RuntimeError, match="DELETE_READBACK_MISMATCH"):
        execute_schema(writer, plan)


def test_create_id_audited_before_failed_readback(setup):
    writer, provider, _, audit, claims, _ = setup
    plan = prepare_schema(writer, create_type_request())
    provider.corrupt_readback = True
    with pytest.raises(RuntimeError, match="READBACK_MISMATCH"):
        execute_schema(writer, plan)
    assert next(details for event, details in audit.events if event == "connector.mutation.created")["resource_id"] == 100
    assert not claims.verified and len(claims.claimed) == 1


def test_ambiguous_create_not_retried(setup):
    writer, provider, _, _, claims, _ = setup
    plan = prepare_schema(writer, create_type_request())
    provider.fail_after_write = True
    with pytest.raises(ConnectorTransportError):
        execute_schema(writer, plan)
    with pytest.raises(ConnectorAuthorizationError):
        execute_schema(writer, plan)
    assert len(provider.mutations) == 1 and len(claims.claimed) == 1 and not claims.verified


def test_rejected_dispatch_claim_prevents_retry(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="delete"))
    provider.fail_write_status = 423
    with pytest.raises(ConnectorTransportError):
        execute_schema(writer, plan)
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        execute_schema(writer, plan)
    assert len(provider.mutations) == 1


def test_unrelated_patch_change_detected(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="update", attributes={"description": "Change"}))
    provider.corrupt_unrelated = True
    with pytest.raises(RuntimeError, match="UNRELATED_ATTRIBUTE_CHANGED"):
        execute_schema(writer, plan)


def test_noop_verified_without_mutation(setup):
    writer, provider, *_ = setup
    result = execute_schema(writer, prepare_schema(writer, request(action="update", attributes={"name": "Existing Products"})))
    assert result.data["mutation_performed"] is False and result.data["jasonVerification"]["readbackVerified"]
    assert not provider.mutations


def test_last_visible_field_and_remote_managed_field_denied(setup):
    writer, provider, *_ = setup
    with pytest.raises(ConnectorAuthorizationError, match="VISIBLE_FIELD_REQUIRED"):
        prepare_schema(writer, request("field", "delete", resource_id=21, confirm_resource_id=21))
    provider.fields[22]["relationships"] = {"remote-asset-field": {"data": {"id": "1000", "type": "remote-asset-fields"}}}
    with pytest.raises(ConnectorAuthorizationError, match="MANAGED_RESOURCE_DENIED"):
        prepare_schema(writer, request("field", "update", attributes={"hint": "New hint"}))
    assert not provider.mutations


@pytest.mark.parametrize("fields", [
    [], [{"name": "Name", "kind": "Text"}],
    [{"name": "Name", "kind": "Unknown", "show_in_list": True}],
    [{"name": "Name", "kind": "Number", "show_in_list": True}],
    [{"name": "Name", "kind": "Select", "show_in_list": True}],
    [{"name": "Name", "kind": "Tag", "show_in_list": True, "tag_type": "Unknown"}],
    [{"name": "Name", "kind": "Header", "show_in_list": True, "required": True}],
    [{"name": "Name", "kind": "Textbox", "show_in_list": True, "use_for_title": True}],
])
def test_invalid_provider_schema_denied_before_dispatch(setup, fields):
    writer, provider, *_ = setup
    with pytest.raises(ValueError):
        prepare_schema(writer, create_type_request(fields=fields))
    assert not provider.mutations


def test_all_six_schema_capabilities_declared():
    assert len(SCHEMA_CAPABILITIES) == 6
    assert SCHEMA_CAPABILITIES == {
        "it_glue.flexible_asset." + family + "." + action
        for family in ("type", "field") for action in ("create", "update", "delete")}


@pytest.mark.parametrize("profile", [
    None, "governed-records-v1", "governed-records-content-v2",
    "governed-records-attachments-v3", "governed-records-notes-v4",
])
def test_older_profiles_cannot_activate_schema_mutations(setup, monkeypatch, profile):
    writer, provider, _, _, _, secrets = setup
    if profile is None:
        monkeypatch.delenv(PROFILE_ENV, raising=False)
    else:
        monkeypatch.setenv(PROFILE_ENV, profile)
    with pytest.raises(PermissionError):
        prepare_schema(writer, create_type_request())
    assert not provider.calls and not secrets.calls


def test_disable_type_preserves_existing_asset_data(setup):
    writer, provider, *_ = setup
    provider.assets.append(existing_asset())
    before = deepcopy(provider.assets)
    result = execute_schema(writer, prepare_schema(writer, request(action="update", attributes={"enabled": False})))
    assert provider.types[11]["attributes"]["show-in-menu"] is False
    assert provider.assets == before and result.data["jasonVerification"]["readbackVerified"]


@pytest.mark.parametrize("tag", [None, 11, "", "FlexibleAssetType: unknown", "UnknownType"])
def test_type_delete_cannot_ignore_unclassified_tag_references(setup, tag):
    writer, provider, *_ = setup
    provider.types[12] = type_record(12, "Other type")
    provider.fields[30] = field_record(30, 12, "Unresolved link", kind="Tag",
                                      **{"tag-type": tag, "use-for-title": False})
    with pytest.raises(ConnectorAuthorizationError, match="TAG_REFERENCE_UNVERIFIED"):
        prepare_schema(writer, request(action="delete"))
    assert not provider.mutations


@pytest.mark.parametrize("case", ["omitted", "included_link", "missing_data", "malformed_included"])
def test_field_mutation_requires_explicit_remote_link_evidence(setup, case):
    writer, provider, *_ = setup
    provider.fields[22]["relationships"].pop("remote-asset-field")
    original = provider.request

    def unknown_remote(**kwargs):
        response = original(**kwargs)
        if (kwargs.get("params") or {}).get("include") == "remote_asset_field":
            if case == "omitted":
                response.pop("included", None)
            elif case == "included_link":
                response["included"] = [{"id": "900", "type": "remote-asset-fields",
                                          "attributes": {"name": "Managed remote field"}}]
            elif case == "malformed_included":
                response["included"] = {}
            else:
                for item in response["data"]:
                    if item["id"] == "22":
                        item["relationships"]["remote-asset-field"] = {"links": {"related": "unresolved"}}
        return response

    provider.request = unknown_remote
    with pytest.raises(ConnectorAuthorizationError, match="REMOTE_FIELD"):
        prepare_schema(writer, request("field", "delete"))
    assert not provider.mutations


def test_remote_include_evidence_is_bound_and_rechecked_before_mutation(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request("field", "update", attributes={"hint": "Update"}))
    assert plan.opaque.evidence["remote_asset_field_evidence"]
    original = provider.request

    def new_remote(**kwargs):
        response = original(**kwargs)
        if (kwargs.get("params") or {}).get("include") == "remote_asset_field":
            response["included"] = [{"id": "900", "type": "remote-asset-fields"}]
            for item in response["data"]:
                if item["id"] == "22":
                    item["relationships"]["remote-asset-field"]["data"] = {"id": "900", "type": "remote-asset-fields"}
        return response

    provider.request = new_remote
    with pytest.raises(ConnectorAuthorizationError, match="MANAGED_RESOURCE_DENIED"):
        execute_schema(writer, plan)
    assert not provider.mutations


def test_metadata_patch_verifies_existing_field_definitions_independently(setup):
    writer, provider, _, audit, claims, _ = setup
    plan = prepare_schema(writer, request(action="update", attributes={"description": "Metadata only"}))
    original = provider.request

    def unexpected_field_change(**kwargs):
        response = original(**kwargs)
        if kwargs["method"] == "PATCH":
            provider.fields[21]["attributes"]["kind"] = "Password"
        return response

    provider.request = unexpected_field_change
    with pytest.raises(RuntimeError, match="UNRELATED_ATTRIBUTE_CHANGED"):
        execute_schema(writer, plan)
    assert len(provider.mutations) == 1 and not claims.verified
    assert audit.events[-1][0] == "connector.mutation.verification_failed"


def test_concurrent_field_change_invalidates_type_metadata_plan(setup):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(action="update", attributes={"description": "Metadata only"}))
    provider.fields[21]["attributes"]["hint"] = "Another technician's edit"
    with pytest.raises(ConnectorAuthorizationError, match="STALE_PREIMAGE"):
        execute_schema(writer, plan)
    assert not provider.mutations


@pytest.mark.parametrize("family", ["type", "field"])
def test_changed_request_id_cannot_retry_uncertain_schema_delete(setup, family):
    writer, provider, *_ = setup
    plan = prepare_schema(writer, request(family, "delete"))
    provider.fail_write_status = 423
    with pytest.raises(ConnectorTransportError):
        execute_schema(writer, plan)
    retry = prepare_schema(writer, request(family, "delete", request_id="different-schema-delete-request"))
    with pytest.raises(ConnectorAuthorizationError, match="ALREADY_CLAIMED"):
        execute_schema(writer, retry)
    assert len(provider.mutations) == 1
