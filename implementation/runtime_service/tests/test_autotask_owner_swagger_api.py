"""Source-only Autotask OpenAPI operation coverage and exact-plan acceptance."""
from dataclasses import replace
from copy import deepcopy

import pytest

from connectors.autotask.swagger_operation import resolve_swagger_operation
from connectors.core.contracts import ConnectorContext, ConnectorRequest
from jason_runtime.autotask_procurement import (
    AutotaskReadbackPending,
    AutotaskProductionProcurementConnector,
)

BASE = "https://example.invalid/atservicesrest/"
SPEC = {
    "swagger": "2.0",
    "host": "example.invalid",
    "basePath": "/atservicesrest",
    "definitions": {
        "InvoiceUpdate": {
            "type": "object",
            "properties": {"companyID": {"type": "integer"},
                           "contactIDs": {"type": "array", "items": {"type": "integer"}}},
        },
        "QueryModel": {"type": "object", "properties": {
            "filter": {"type": "array", "items": {"$ref": "#/definitions/Filter"}}}},
        "Filter": {"type": "object", "properties": {
            "field": {"type": "string"}, "op": {"type": "string"},
            "value": {"type": "object", "properties": {}}}},
    },
    "paths": {
        "/V1.0/Companies/{id}/invoiceSettings": {
            "get": {
                "operationId": "CompanyInvoiceSettings_Read",
                "tags": ["AccountInvoiceSettings"],
                "parameters": [
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
            "put": {
                "operationId": "CompanyInvoiceSettings_Update",
                "tags": ["AccountInvoiceSettings"],
                "parameters": [
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                    {"in": "body", "name": "model", "required": True,
                     "schema": {"$ref": "#/definitions/InvoiceUpdate"}},
                ],
            },
        },
        "/V1.0/Tickets/{parentId}/Attachments": {
            "post": {
                "operationId": "TicketAttachmentsChild_CreateEntity",
                "tags": ["TicketAttachmentsChild"],
                "parameters": [
                    {"in": "path", "name": "parentId", "type": "integer", "required": True},
                    {"in": "body", "name": "model", "required": True,
                     "schema": {"type": "object", "properties": {
                         "title": {"type": "string"}, "data": {"type": "string"},
                     }}},
                ],
            },
        },
        "/V1.0/Tickets/{parentId}/Attachments/{id}": {
            "get": {
                "operationId": "TicketAttachmentsChild_QueryItem",
                "tags": ["TicketAttachmentsChild"],
                "parameters": [
                    {"in": "path", "name": "parentId", "type": "integer", "required": True},
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
            "delete": {
                "operationId": "TicketAttachmentsChild_DeleteEntity",
                "tags": ["TicketAttachmentsChild"],
                "parameters": [
                    {"in": "path", "name": "parentId", "type": "integer", "required": True},
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
        },
        "/V1.0/ServiceBundleServices/query": {
            "post": {
                "operationId": "ServiceBundleServices_Query",
                "tags": ["ServiceBundleServices"],
                "parameters": [
                    {"in": "body", "name": "queryModel", "required": True,
                     "schema": {"$ref": "#/definitions/QueryModel"}},
                ],
            },
        },
        "/V2.0/ContractServiceBundleUnits/{id}": {
            "get": {
                "operationId": "ContractServiceBundleUnitsRevised_QueryItem",
                "tags": ["ContractServiceBundleUnitsRevised"],
                "parameters": [
                    {"in": "path", "name": "id", "type": "integer", "required": True},
                ],
            },
        },
        "/VersionInformation": {
            "get": {
                "operationId": "ApiVersion_ApiVersionInformation",
                "tags": ["ApiVersion"],
                "parameters": [],
            },
        },
    },
}


class Secrets:
    def resolve(self, secret_name, context):
        assert secret_name == "autotask.write"
        return {"username": "jason-service@example.invalid",
                "secret": "ephemeral-test-secret", "integration_code": "test-code"}


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event_type, context, details):
        self.events.append((event_type, details))


class Transport:
    def __init__(self):
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["url"].endswith("/zoneInformation"):
            return {"url": BASE}
        if kwargs["method"] == "GET":
            return {"items": [{"id": 1}, {"id": 2}],
                    "pageDetails": {"count": 2, "nextPageUrl": None}}
        if kwargs["method"] == "POST":
            return {"itemId": 456}
        if kwargs["method"] == "PUT":
            return {"status": "accepted"}
        raise AssertionError(kwargs)


class MockSwaggerConnector(AutotaskProductionProcurementConnector):
    def _swagger_document(self, prepared):
        return deepcopy(self.mock_spec)


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("JASON_AUTOTASK_OWNER_GENERIC_PROFILE", "owner-generic-api-v1")
    monkeypatch.setenv("JASON_AUTOTASK_MUTATION_ENABLED", "true")


def owner_request(operation_id, **values):
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="synthetic", principal_id="verified-owner",
            organization_id="aot", client_id=None,
            capability="autotask.entity.mutate", mode="execute",
        ),
        arguments={"operation_id": operation_id, **values},
    )


def make_connector(spec=None):
    c = MockSwaggerConnector(
        secrets=Secrets(), transport=Transport(), audit=Audit(), bindings=None,
    )
    c.mock_spec = deepcopy(spec or SPEC)
    return c


def test_generated_swagger_resolves_child_parent_route_and_body_without_coded_capability():
    resolved = resolve_swagger_operation(
        spec=SPEC, api_url=BASE,
        arguments={
            "operation_id": "TicketAttachmentsChild_CreateEntity",
            "path_arguments": {"parentId": 45},
            "payload": {"title": "Example", "data": "base64-content"},
        },
    )
    assert resolved.method == "POST"
    assert resolved.path == "/V1.0/Tickets/45/Attachments"
    assert resolved.tag == "TicketAttachmentsChild"


def test_swagger_get_returns_full_vendor_page_data():
    c = make_connector()
    response = c.execute_governed_execution(c.prepare_governed_execution(
        owner_request("CompanyInvoiceSettings_Read", path_arguments={"id": 1})
    ))
    assert response.data["providerResponse"]["items"] == [{"id": 1}, {"id": 2}]
    assert response.data["providerResponse"]["pageDetails"]["count"] == 2
    assert response.data["jasonVerification"]["readbackVerified"] is True
    assert all(x["method"] == "GET" for x in c._transport.calls)


def test_special_put_is_provider_accepted_not_falsely_verified():
    c = make_connector()
    class Unchanged(Transport):
        def request(self, **kw):
            if kw["method"] == "GET" and kw["url"].endswith("/invoiceSettings"):
                return {"item": {"id": 1, "companyID": 1, "contactIDs": [9]}}
            return super().request(**kw)
    c._transport = Unchanged()
    exact_request = owner_request(
        "CompanyInvoiceSettings_Update", path_arguments={"id": 1},
        payload={"companyID": 1, "contactIDs": [12]},
    )
    plan = c.prepare_governed_execution(exact_request)
    assert plan.action_method == "PUT"
    assert plan.normalized_path == "/V1.0/Companies/1/invoiceSettings"
    assert "ephemeral-test-secret" not in repr(plan.parameters)
    with pytest.raises(AutotaskReadbackPending):
        c.execute_governed_execution(plan)
    assert c._audit.events[-1][0] == "connector.mutation.verification_pending"
    assert len([x for x in c._transport.calls if x["method"] == "PUT"]) == 1


@pytest.mark.parametrize("method", ["patch", "put"])
def test_collection_update_reads_documented_item_and_protects_omissions(method):
    class Widgets(Transport):
        name = "Before"

        def request(self, **kw):
            if kw["url"].endswith("/Widgets/77"):
                self.calls.append(kw)
                return {"item": {"id": 77, "name": self.name, "notes": "Retain"}}
            if kw["method"] == method.upper():
                self.calls.append(kw)
                self.name = kw["json"]["name"]
                return {"itemId": 77}
            return super().request(**kw)

    c = make_connector()
    c._transport = Widgets()
    paths = c.mock_spec["paths"]
    paths["/V1.0/Widgets"] = {method: {"operationId": "Widgets_Change",
        "parameters": [{"name": "model", "in": "body", "schema": {"type": "object"}}]}}
    paths["/V1.0/Widgets/{id}"] = {"get": {"operationId": "Widgets_Read",
        "parameters": [{"name": "id", "in": "path", "type": "integer"}]}}
    body = {"id": 77, "name": "After"}
    if method == "put":
        with pytest.raises(PermissionError, match="USE_PATCH"):
            c.execute_governed_execution(c.prepare_governed_execution(
                owner_request("Widgets_Change", payload=body)))
        assert all(x["method"] == "GET" for x in c._transport.calls)
        body["notes"] = "Retain"
    response = c.execute_governed_execution(c.prepare_governed_execution(
        owner_request("Widgets_Change", payload=body)))
    proof = response.data["jasonVerification"]
    assert proof["resourceId"] == 77 and proof["readbackVerified"]
    assert proof["verificationKind"] == "provider_write_verified"
    assert c._transport.calls[-1]["url"].endswith("/Widgets/77")


def test_swagger_write_uses_live_udf_type_for_normalized_readback():
    class Widgets(Transport):
        def request(self, **kw):
            self.calls.append(kw)
            if kw["url"].endswith("/entityInformation/userDefinedFields"):
                return {"fields": [{"name": "Unit Rate", "type": "double"}]}
            if "/entityInformation" in kw["url"]:
                return {"fields": [], "info": {}}
            if kw["url"].endswith("/Widgets/77"):
                return {"item": {"id": 77, "userDefinedFields": [
                    {"name": "Unit Rate", "value": "0.0010"}]}}
            if kw["method"] == "PATCH":
                return {"itemId": 77}
            return super().request(**kw)

    c = make_connector()
    c._transport = Widgets()
    c.mock_spec["paths"]["/V1.0/Widgets"] = {"patch": {
        "operationId": "Widgets_Change", "tags": ["Widgets"],
        "parameters": [{"name": "model", "in": "body", "schema": {"type": "object"}}]}}
    c.mock_spec["paths"]["/V1.0/Widgets/{id}"] = {"get": {
        "operationId": "Widgets_Read", "tags": ["Widgets"],
        "parameters": [{"name": "id", "in": "path", "type": "integer"}]}}
    response = c.execute_governed_execution(c.prepare_governed_execution(owner_request(
        "Widgets_Change", payload={"id": 77, "userDefinedFields": [
            {"name": "Unit Rate", "value": "0.001"}]})))
    assert response.data["jasonVerification"]["readbackVerified"] is True
    assert any(x["url"].endswith("/Widgets/entityInformation/userDefinedFields")
               for x in c._transport.calls)
    assert len([x for x in c._transport.calls if x["method"] == "PATCH"]) == 1


def test_live_swagger_route_drift_denies_before_write():
    c = make_connector()
    plan = c.prepare_governed_execution(owner_request(
        "CompanyInvoiceSettings_Update", path_arguments={"id": 1},
        payload={"companyID": 1},
    ))
    c.mock_spec["paths"]["/V1.0/Companies/{id}/invoiceSettings"]["put"]["parameters"][1]["schema"] = {
        "type": "object", "properties": {"nowDifferent": {"type": "string"}},
    }
    with pytest.raises((PermissionError, ValueError)):
        c.execute_governed_execution(plan)
    assert not any(x["method"] == "PUT" for x in c._transport.calls)


@pytest.mark.parametrize("change", [
    {"path_arguments": {"id": 1, "next": 2}},
    {"path_arguments": {"id": "../Tickets"}},
    {"path_arguments": {"id": True}},
    {"path_arguments": {"id": 0}},
    {"path_arguments": {"id": 1}, "url": "https://evil.invalid"},
    {"path_arguments": {"id": 1}, "query_arguments": {"payload": "true"}},
])
def test_swagger_rejects_raw_route_and_unrecognized_or_invalid_parameters(change):
    params = {"operation_id": "CompanyInvoiceSettings_Read",
              "path_arguments": {"id": 1}}
    params.update(change)
    with pytest.raises((PermissionError, ValueError)):
        resolve_swagger_operation(spec=SPEC, api_url=BASE, arguments=params)


def test_swagger_rejects_mismatched_host_and_unlisted_operation():
    with pytest.raises(PermissionError, match="ZONE_MISMATCH"):
        resolve_swagger_operation(
            spec={**SPEC, "host": "attacker.invalid"},
            api_url=BASE, arguments={"operation_id": "ApiVersion_ApiVersionInformation"},
        )
    with pytest.raises(PermissionError, match="MISSING_OR_AMBIGUOUS"):
        resolve_swagger_operation(
            spec=SPEC, api_url=BASE, arguments={"operation_id": "Unknown_DeleteEverything"},
        )


def test_swagger_uses_provider_version_two_and_root_version_information():
    for operation_id, expected_path, args in [
        ("ContractServiceBundleUnitsRevised_QueryItem",
         "/V2.0/ContractServiceBundleUnits/5", {"path_arguments": {"id": 5}}),
        ("ApiVersion_ApiVersionInformation", "/VersionInformation", {}),
    ]:
        selected = resolve_swagger_operation(
            spec=SPEC, api_url=BASE, arguments={"operation_id": operation_id, **args},
        )
        assert selected.path == expected_path
        assert selected.method == "GET"


def test_swagger_query_model_can_use_scalar_filter_value():
    selected = resolve_swagger_operation(
        spec=SPEC, api_url=BASE,
        arguments={"operation_id": "ServiceBundleServices_Query", "payload": {
            "filter": [{"field": "serviceBundleID", "op": "eq", "value": 8}],
        }},
    )
    assert selected.method == "POST"
    assert selected.body["filter"][0]["value"] == 8


def test_swagger_model_validates_types_for_special_update():
    with pytest.raises(ValueError, match="ARRAY_REQUIRED"):
        resolve_swagger_operation(
            spec=SPEC, api_url=BASE,
            arguments={"operation_id": "CompanyInvoiceSettings_Update",
                       "path_arguments": {"id": 1},
                       "payload": {"contactIDs": "not-an-array"}},
        )


def test_replaced_model_invalidates_exact_approval_digest():
    original = resolve_swagger_operation(
        spec=SPEC, api_url=BASE,
        arguments={"operation_id": "CompanyInvoiceSettings_Update",
                   "path_arguments": {"id": 1}, "payload": {"companyID": 1}},
    )
    changed = deepcopy(SPEC)
    changed["definitions"]["InvoiceUpdate"]["properties"]["companyID"]["description"] = "new contract"
    updated = resolve_swagger_operation(
        spec=changed, api_url=BASE,
        arguments={"operation_id": "CompanyInvoiceSettings_Update",
                   "path_arguments": {"id": 1}, "payload": {"companyID": 1}},
    )
    assert original.signature != updated.signature



def test_special_child_create_can_be_readback_verified_via_documented_child_get():
    class ChildTransport(Transport):
        def request(self, **kw):
            if (kw["method"] == "GET" and
                    kw["url"].endswith("/V1.0/Tickets/45/Attachments/456")):
                self.calls.append(kw)
                return {"item": {"id": 456, "title": "Sample", "data": "encoded"}}
            return super().request(**kw)
    c = make_connector()
    c._transport = ChildTransport()
    result = c.execute_governed_execution(c.prepare_governed_execution(owner_request(
        "TicketAttachmentsChild_CreateEntity",
        path_arguments={"parentId": 45},
        payload={"title": "Sample", "data": "encoded"},
    )))
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert result.data["jasonVerification"]["fieldsVerified"] == ["title", "data"]
    assert result.warnings == ()


def test_special_child_delete_requires_not_found_readback():
    from connectors.core.contracts import ConnectorTransportError
    class ChildTransport(Transport):
        def request(self, **kw):
            if kw["method"] == "DELETE":
                self.calls.append(kw)
                return {}
            if (kw["method"] == "GET" and
                    kw["url"].endswith("/V1.0/Tickets/45/Attachments/456")):
                self.calls.append(kw)
                if not any(c["method"] == "DELETE" for c in self.calls):
                    return {"item": {"id": 456}}
                raise ConnectorTransportError("missing", status_code=404)
            return super().request(**kw)
    c = make_connector()
    c._transport = ChildTransport()
    result = c.execute_governed_execution(c.prepare_governed_execution(owner_request(
        "TicketAttachmentsChild_DeleteEntity",
        path_arguments={"parentId": 45, "id": 456},
    )))
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert result.data["jasonVerification"]["reason"] == "target_absent_after_delete"


def test_underlying_get_command_is_never_replayed_or_marked_as_a_read():
    c = make_connector()
    c.mock_spec["paths"]["/V1.0/Requests/{parentId}/Approve"] = {"get": {
        "operationId": "RequestsApproveChild_CreateEntity",
        "parameters": [{"name": "parentId", "in": "path", "type": "integer"}],
        "responses": {"200": {"schema": {"$ref": "#/definitions/OperationResultModel"}}},
    }}
    plan = c.prepare_governed_execution(owner_request(
        "RequestsApproveChild_CreateEntity", path_arguments={"parentId": 8}))
    with pytest.raises(AutotaskReadbackPending):
        c.execute_governed_execution(plan)
    assert len([q for q in c._transport.calls if q["url"].endswith("/Approve")]) == 1
    assert c._audit.events[-1][0] == "connector.mutation.verification_pending"


def test_provider_shaped_singleton_and_recipient_array_use_exact_parent_readback():
    c = make_connector()
    template = "/V1.0/Companies/{id}/invoiceSettings"
    routes = c.mock_spec["paths"]
    settings = routes[template]
    parent = settings["get"]["parameters"][0]
    methods = {"otherEmails": {"type": "string"}, "taxExempt": {"type": "boolean"}}
    ids = {"type": "array", "items": {"type": "integer"}}
    c.mock_spec["definitions"]["InvoiceUpdate"]["properties"] = methods
    c.mock_spec["definitions"]["SettingsResult"] = {"type": "object", "properties": {
        **methods, "contactRecipients": ids}}
    settings["get"]["responses"] = {"200": {"schema": {"$ref": "#/definitions/SettingsResult"}}}
    routes[template + "/contactRecipients"] = {"post": {
        "operationId": "Settings_AddContactRecipients", "parameters": [parent, {
            "name": "model", "in": "body", "schema": {"type": "object", "properties": {"items": ids}},
        }]}}
    routes[template + "/contactRecipients/{contactId}"] = {"delete": {
        "operationId": "Settings_DeleteContactRecipient", "parameters": [parent, {
            "name": "contactId", "in": "path", "type": "integer"}]}}

    class Settings(Transport):
        def __init__(self):
            super().__init__()
            self.state = dict(taxExempt=False, otherEmails="old", contactRecipients=[4])

        def request(self, **kw):
            if kw["url"].endswith("zoneInformation"):
                return super().request(**kw)
            self.calls.append(kw)
            assert "/Companies/7/invoiceSettings" in kw["url"]
            if kw["method"] == "GET":
                assert kw["url"].endswith("/invoiceSettings")
                return deepcopy(self.state)
            if kw["method"] == "PUT":
                self.state.update(kw["json"])
                return {"itemId": None}
            if kw["method"] == "POST":
                self.state["contactRecipients"].extend(kw["json"]["items"])
                return {"contactRecipients": self.state["contactRecipients"]}
            if kw["method"] == "DELETE":
                self.state["contactRecipients"].remove(int(kw["url"].rsplit("/", 1)[-1]))
                return {}
            raise AssertionError(kw)

    c._transport = Settings()

    def execute(op, **kw):
        return c.execute_governed_execution(c.prepare_governed_execution(owner_request(
            op, path_arguments={"id": 7, **kw.pop("extra", {})}, **kw))).data["jasonVerification"]

    with pytest.raises(PermissionError, match="USE_PATCH"):
        execute("CompanyInvoiceSettings_Update", payload={"otherEmails": "new"})
    assert execute("CompanyInvoiceSettings_Update",
                   payload={"taxExempt": False, "otherEmails": "new"})["readbackVerified"]
    assert execute("Settings_AddContactRecipients", payload={"items": [8]})["fieldsVerified"] == [
        "contactRecipients"]
    assert c._transport.state["contactRecipients"] == [4, 8]
    assert execute("Settings_DeleteContactRecipient", extra={"contactId": 8})["readbackVerified"]
    assert c._transport.state["contactRecipients"] == [4]
    with pytest.raises(PermissionError, match="MEMBER_NOT_PRESENT"):
        execute("Settings_DeleteContactRecipient", extra={"contactId": 8})
    assert len([q for q in c._transport.calls if q["method"] == "DELETE"]) == 1


@pytest.mark.parametrize("verb", ["get", "post"])
def test_pagination_uses_original_query_and_vendor_cursor_only(verb):
    c = make_connector()
    query = "/V1.0/ServiceBundleServices/query"
    c.mock_spec["paths"][query]["get"] = {"operationId": "Services_UrlParameterQuery",
        "parameters": [{"in": "query", "name": "search", "type": "string", "required": True}]}
    name, kwargs = ("Services_UrlParameterQuery", {"query_arguments": {"search": '{"filter":[]}'}}) if (
        verb == "get") else ("ServiceBundleServices_Query", {"payload": {"filter": []}})

    class Pages(Transport):
        def request(self, **kw):
            if kw["url"].endswith("zoneInformation"):
                return super().request(**kw)
            self.calls.append(kw)
            assert kw["method"] == verb.upper()
            if kw["url"].endswith("/next"):
                assert kw["json"] == self.calls[1]["json"]
                assert (kw["params"] or {}).get("search") == (self.calls[1]["params"] or {}).get("search")
                assert kw["params"]["paging"] == '{"nextIds":[1]}'
                return {"items": [{"id": 2}], "pageDetails": {"nextPageUrl": None}}
            return {"items": [{"id": 1}], "pageDetails": {
                "nextPageUrl": BASE.rstrip("/") + query + "/next?paging=%7B%22nextIds%22%3A%5B1%5D%7D"}}

    c._transport = Pages()
    page = c.execute_governed_execution(c.prepare_governed_execution(owner_request(name, **kwargs)))
    cursor = page.data["jasonVerification"]["nextPage"]
    result = c.execute_governed_execution(c.prepare_governed_execution(
        owner_request(name, **kwargs, next_page=cursor)))
    assert result.data["providerResponse"]["items"] == [{"id": 2}]
    assert "nextPage" not in result.data["jasonVerification"]
    with pytest.raises(ValueError, match="CURSOR_INVALID"):
        c.prepare_governed_execution(owner_request(name, **kwargs, next_page="https://example.invalid"))


@pytest.mark.parametrize("requester_kind,client_id", [
    ("agent", None), ("service", None), ("human", "client-123")
])
def test_generic_swagger_denies_nonhuman_or_client_scoped_execution(requester_kind, client_id):
    c = make_connector()
    good = owner_request("CompanyInvoiceSettings_Read", path_arguments={"id": 1})
    denied = replace(good, context=replace(
        good.context, requester_kind=requester_kind, client_id=client_id,
    ))
    with pytest.raises(PermissionError, match="HUMAN_AUTHORITY"):
        c.prepare_governed_execution(denied)
    assert c._transport.calls == []
