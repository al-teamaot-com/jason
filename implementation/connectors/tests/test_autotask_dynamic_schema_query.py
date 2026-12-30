"""One generic provider-schema query, not one function for each Autotask entity.

All provider responses are fixtures; network disabled by fake transport.
No production activation, credentials or data writes.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from connectors.autotask.dynamic_schema_read import (
    DYNAMIC_READ_PROFILE, dynamic_generic_entity_eligible,
    proven_queryable_fields,
)
from connectors.autotask.impersonating_connector import AutotaskImpersonatingConnector
from connectors.autotask.operations import resolve_operation_request
from connectors.core.contracts import (
    ConnectorAuthorizationError, ConnectorContext, ConnectorRequest,
)
from orchestrator.provider_read_argument_adapter import adapt_autotask_arguments
from orchestrator.provider_read_capability_catalog import (
    SERVICE_ENTITY_READ, SERVICE_ENTITY_SEARCH,
)


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "autotask.readonly"
        return {
            "username": "synthetic@invalid.example",
            "integration_code": "synthetic-only",
            "secret": "synthetic-only",
        }


class Audit:
    def record(self, *args, **kwargs):
        pass


class Transport:
    def __init__(self):
        self.requests = []
        self.access = "All"
        self.queryable = True
        self.fields = [
            {"name": "id", "isQueryable": True},
            {"name": "name", "isQueryable": True},
            {"name": "createdDate", "isQueryable": True},
            {"name": "internalValue", "isQueryable": False},
        ]

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
        assert method == "GET"
        self.requests.append((url,params))
        if url.endswith("/v1.0/zoneInformation"):
            return {"url":"https://webservices3.autotask.net/atservicesrest"}
        entity = url.split("/V1.0/")[-1].split("/")[0]
        if url.endswith("/entityInformation"):
            # Real 2026-10-28 Autotask response uses a singular info.name
            # even for plural REST paths. A strict equality check broke
            # valid dynamic record retrieval.
            singular={
                "ActionTypes": "ActionType",
                "Appointments": "Appointment",
                "Projects": "Project",
                "TicketHistory": "TicketHistory",
                "CompanyToDos": "CompanyToDo",
                "TaxRegions": "TaxRegion",
            }.get(entity,entity)
            return {"info":{
                "name":singular, "canQuery":self.queryable,
                "userAccessForQuery":self.access,
            }}
        if url.endswith("/entityInformation/fields"):
            return {"fields": self.fields}
        if url.endswith("/query"):
            return {"items":[
                {"id":23,"name":"Visible","createdDate":"2026-10-28",
                 "internalValue":"SHOULD_NOT_RETURN_WHEN_PROJECTED"},
            ]}
        raise AssertionError("unexpected provider route: "+url)


@pytest.fixture(autouse=True)
def v13(monkeypatch):
    monkeypatch.setenv("JASON_PROVIDER_READ_ACTIVATION_PROFILE",DYNAMIC_READ_PROFILE)
    monkeypatch.setenv("JASON_AUTOTASK_REQUESTER_AUTH_MODE","jason_managed")


def context(capability="autotask.entity.query", **kw):
    return ConnectorContext(
        correlation_id="test-dynamic-AOT", principal_id=kw.get("principal_id","person-al"),
        organization_id=kw.get("organization_id","aot"),
        client_id=kw.get("client_id"), capability=capability, mode=kw.get("mode","observe"),
    )


def request(entity="ActionTypes", *, read=False, **args):
    operation=SERVICE_ENTITY_READ if read else SERVICE_ENTITY_SEARCH
    selectors={"entity":entity,**args}
    adapted=adapt_autotask_arguments(operation,selectors)
    return ConnectorRequest(context=context(),arguments=adapted)


def connector(transport):
    return AutotaskImpersonatingConnector(
        secrets=Secrets(),transport=transport,audit=Audit()
    )


def test_arbitrary_provider_entity_uses_same_single_dynamic_route_with_live_metadata():
    for entity in ("ActionTypes","Appointments","TaxRegions","TicketHistory","CompanyToDos"):
        transport=Transport()
        r=connector(transport).execute(request(entity,filters={"name":{"op":"contains","value":"Vis"}},page_size=5))
        assert r.data["items"][0]["id"]==23
        assert len(transport.requests)==4
        assert transport.requests[1][0].endswith(f"/{entity}/entityInformation")
        assert transport.requests[2][0].endswith(f"/{entity}/entityInformation/fields")
        url,params=transport.requests[3]
        assert url.endswith(f"/{entity}/query")
        assert json.loads(params["search"])=={"MaxRecords":5,"filter":[
            {"field":"name","op":"contains","value":"Vis"}
        ]}


def test_select_only_requested_fields_even_if_provider_ignores_include_fields():
    transport=Transport()
    r=connector(transport).execute(request(select=["name"],page_size=1))
    assert r.data["items"]==[{"id":23,"name":"Visible"}]
    raw=json.loads(transport.requests[-1][1]["search"])
    assert raw["IncludeFields"]==["id","name"]
    assert "internalValue" not in json.dumps(r.data)


def test_exact_id_generic_read_preserves_unique_proven_readback():
    transport=Transport()
    r=connector(transport).execute(request(resource_id=23,read=True,select=["name"]))
    assert r.data["items"]==[{"id":23,"name":"Visible"}]
    query=json.loads(transport.requests[-1][1]["search"])
    assert query["MaxRecords"]==2
    assert query["filter"]==[{"field":"id","op":"eq","value":23}]


def test_live_metadata_denial_refuses_query_before_record_content_is_requested():
    t=Transport()
    t.access="None"
    with pytest.raises(PermissionError,match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request())
    assert len(t.requests)==2
    assert not any(url.endswith("/query") for url,_ in t.requests)


@pytest.mark.parametrize("access", ["Restricted","Mine",None,"unknown"])
def test_restricted_or_ambiguous_provider_rights_fail_closed(access):
    t=Transport()
    t.access=access
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("Appointments"))
    assert not any(url.endswith("/query") for url,_ in t.requests)


@pytest.mark.parametrize("entity", ["TimeEntries","TicketAttachments","TaskAttachments","TicketCharges","TicketNotes","../../secrets","ClientPortalUsers/query"])
def test_specialized_or_noncanonical_entity_cannot_use_generic_path(entity):
    with pytest.raises(ValueError,match="not yet API-accepted"):
        request(entity)
    assert not dynamic_generic_entity_eligible(entity)


def test_query_field_must_be_actually_queryable_in_live_api_schema():
    t=Transport()
    with pytest.raises(PermissionError,match="FILTER_FIELD_NOT_QUERYABLE"):
        connector(t).execute(request(filters={"internalValue":123}))
    assert len(t.requests)==3


def test_unknown_field_or_provider_malformed_schema_is_refused():
    t=Transport()
    with pytest.raises(PermissionError,match="FILTER_FIELD_NOT_QUERYABLE"):
        connector(t).execute(request(filters={"unrecognizedField":123}))
    assert len(t.requests)==3
    t=Transport()
    t.fields=[{"name":"id","isQueryable":False}]
    with pytest.raises(PermissionError,match="ID_NOT_QUERYABLE"):
        connector(t).execute(request())


@pytest.mark.parametrize("context_override",[
    {"client_id":"customer-14"}, {"organization_id":"another-org"},
    {"principal_id":"svc-jason"}, {"mode":"execute"},
])
def test_dynamic_generic_cross_client_or_service_not_authorized(context_override):
    t=Transport()
    req=request()
    r=ConnectorRequest(context=context(**context_override),arguments=req.arguments)
    with pytest.raises((PermissionError, ConnectorAuthorizationError)):
        connector(t).execute(r)
    assert not any(url.endswith("/query") for url,_ in t.requests)


def test_even_bare_provider_call_with_dynamic_name_and_raw_search_fails():
    t=Transport()
    r=ConnectorRequest(
        context=context(), arguments={"entity":"TaxRegions",
             "search":'{"MaxRecords":1,"filter":[{"field":"id","op":"exist"}]}'}
    )
    with pytest.raises(PermissionError,match="CANONICAL_SELECTOR"):
        connector(t).execute(r)
    assert not any(url.endswith("/query") for url,_ in t.requests)


def test_dormant_legacy_profile_does_not_accept_new_entity(monkeypatch):
    monkeypatch.setenv("JASON_PROVIDER_READ_ACTIVATION_PROFILE",
                       "itglue-autotask-entra-comprehensive-entity-read-catalog-v11")
    with pytest.raises(ValueError,match="not yet API-accepted"):
        request("ActionTypes")
    with pytest.raises(ValueError,match="not approved"):
        resolve_operation_request("autotask.entity.query",{
            "entity":"ActionTypes","search":'{"filter":[]}'
        })


def test_unknown_mutation_remains_unregistered_in_dynamically_enabled_profile():
    for operation in ("autotask.entity.create","autotask.entity.update","autotask.entity.delete"):
        with pytest.raises(ValueError,match="Unsupported capability"):
            resolve_operation_request(operation,{"entity":"ActionTypes","payload":{"id":23}})


def test_filter_operator_and_pagination_compile_dynamically():
    args=adapt_autotask_arguments(SERVICE_ENTITY_SEARCH,{
        "entity":"ActionTypes","filters":{
            "name":{"op":"beginsWith","value":"A"},
            "createdDate":{"op":"gte","value":"2026-01-01"},
        },"after_resource_id":45,"page_size":100,
        "select":["name","createdDate"],
    })
    search=json.loads(args["search"])
    assert search["MaxRecords"]==100
    assert search["IncludeFields"]==["id","name","createdDate"]
    assert search["filter"]==[
        {"field":"name","op":"beginsWith","value":"A"},
        {"field":"createdDate","op":"gte","value":"2026-01-01"},
        {"field":"id","op":"gt","value":45},
    ]


@pytest.mark.parametrize("filters",[
    {"name":{"op":"eval","value":"x"}},
    {"name":{"op":"contains","value":"x"*513}},
    {"name":{"op":"in","value":list(range(31))}},
    {"name":{"op":"contains","value":{"raw":"x"}}},
])
def test_raw_query_or_unsupported_filter_is_rejected_before_provider(filters):
    with pytest.raises(ValueError):
        request(filters=filters)


def test_provider_live_schema_is_rechecked_each_call_not_cached():
    t=Transport()
    c=connector(t)
    c.execute(request("ActionTypes"))
    t.access="None"
    with pytest.raises(PermissionError,match="QUERY_NOT_AUTHORIZED"):
        c.execute(request("ActionTypes"))
    assert sum(1 for url,_ in t.requests if url.endswith("/entityInformation"))==2
    assert sum(1 for url,_ in t.requests if url.endswith("/query"))==1


def test_api_reports_not_queryable_refuses_record_get():
    t=Transport()
    t.queryable=False
    with pytest.raises(PermissionError,match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("TaxRegions"))
    assert not any(url.endswith("/query") for url,_ in t.requests)


def test_customer_bound_disclosure_is_denied_even_if_provider_api_returns_records():
    from types import SimpleNamespace
    from orchestrator.autotask_information_authorizer import (
        AutotaskImpersonationInformationAuthorizer,
    )
    from orchestrator.information_authorization import (
        InformationAction,
    )
    from orchestrator.tests.test_autotask_information_authorizer import (
        _Bindings, _Delegate, _request, _resolution,
    )
    from orchestrator.provider_read_capability_catalog import SERVICE_ENTITY_SEARCH
    result = AutotaskImpersonationInformationAuthorizer(
        delegate=_Delegate({"provider":"autotask","data":{
            "items":[{"id":23,"companyID":14,"name":"private-client-data"}],
        }}),
        bindings=_Bindings(SimpleNamespace(client_id="14")),
    ).invoke(
        request=_request(SERVICE_ENTITY_SEARCH),
        resolution=_resolution(SERVICE_ENTITY_SEARCH),
    )
    decision=result.information_authorization.require_allowed(InformationAction.RELEASE)
    assert decision.allowed is False



def test_live_singular_names_are_accepted_as_metadata_not_route_identifiers():
    for entity in ("ActionTypes", "Appointments", "Projects"):
        transport = Transport()
        res = connector(transport).execute(request(entity, select=["id"], page_size=1))
        assert res.data["items"][0]["id"] == 23
        assert len(transport.requests) == 4
        assert transport.requests[-1][0].endswith("/V1.0/"+entity+"/query")


def test_missing_or_malformed_live_entity_information_fails_closed():
    class BadMetadataTransport(Transport):
        def request(self, **kwargs):
            if kwargs["url"].endswith("/entityInformation"):
                return {"info": {"name": "", "canQuery": True, "userAccessForQuery": "All"}}
            return super().request(**kwargs)

    transport = BadMetadataTransport()
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(transport).execute(request("ActionTypes"))
    assert not any(url.endswith("/query") for url, _ in transport.requests)

class ContractScopedTransport(Transport):
    def __init__(self, *, parent_exists=True, cross_contract=False):
        super().__init__()
        self.access = "Restricted"
        self.parent_exists = parent_exists
        self.cross_contract = cross_contract
        self.fields = [
            {"name": "id", "isQueryable": True},
            {"name": "contractID", "isQueryable": True},
            {"name": "serviceID", "isQueryable": True},
        ]

    def request(self, **kwargs):
        url = kwargs["url"]
        if url.endswith("/Contracts/query"):
            self.requests.append((url, kwargs.get("params")))
            rows = [{"id": 42, "companyID": 311}] if self.parent_exists else []
            return {"items": rows, "pageDetails": {"count": len(rows), "nextPageUrl": None}}
        if url.endswith(("/ContractServices/query", "/ContractServiceUnits/query",
                         "/ContractServiceBundles/query", "/ContractServiceBundleUnits/query")):
            self.requests.append((url, kwargs.get("params")))
            row = {"id": 9, "contractID": 99 if self.cross_contract else 42,
                   "unitPrice": 12345, "unitCost": 1234}
            row["serviceBundleID" if "Bundle" in url else "serviceID"] = 48
            if "Units" in url:
                row.update(units=2, startDate="2026-01-01", endDate="2026-01-31")
            return {"items": [row], "pageDetails": {"count": 1, "nextPageUrl": None}}
        return super().request(**kwargs)


def test_restricted_contract_requires_exact_parent_and_checks_returned_rows():
    t = ContractScopedTransport()
    result = connector(t).execute(request(
        "ContractServices", filters={"contractID": 42}, page_size=5,
    ))
    assert result.data["items"] == [{"id": 9, "contractID": 42, "serviceID": 48}]
    assert sum(url.endswith("/Contracts/query") for url, _ in t.requests) == 1


@pytest.mark.parametrize("filters", [{}, {"serviceID": 48},
                                      {"contractID": {"op": "gt", "value": 0}}])
def test_restricted_contract_unscoped_queries_never_reach_provider(filters):
    t = ContractScopedTransport()
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("ContractServices", filters=filters))
    assert not any(url.endswith("/query") for url, _ in t.requests)


def test_restricted_contract_parent_must_be_readable_and_unique():
    t = ContractScopedTransport(parent_exists=False)
    with pytest.raises(PermissionError, match="PARENT_UNVERIFIED"):
        connector(t).execute(request("ContractServices", filters={"contractID":42}))
    assert not any(url.endswith("/ContractServices/query") for url, _ in t.requests)


def test_restricted_contract_cross_parent_rows_are_denied():
    t = ContractScopedTransport(cross_contract=True)
    with pytest.raises(PermissionError, match="ROW_SCOPE_MISMATCH"):
        connector(t).execute(request("ContractServices", filters={"contractID":42}))


def test_restricted_contract_selection_must_include_join_key():
    t = ContractScopedTransport()
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("ContractServices", filters={"contractID":42},
                                     select=["serviceID"]))
    assert not any(url.endswith("/query") for url, _ in t.requests)


@pytest.mark.parametrize("entity", ["ContractServices", "ContractServiceUnits",
                                    "ContractServiceBundles", "ContractServiceBundleUnits"])
def test_four_restricted_contract_entities_require_exact_parent(entity):
    t = ContractScopedTransport()
    r = connector(t).execute(request(entity, filters={"contractID": 42}))
    assert len(r.data["items"]) == 1
    assert r.data["items"][0]["contractID"] == 42
    assert any(url.endswith("/Contracts/query") for url, _ in t.requests)


def test_restricted_contract_malformed_parent_does_not_allow_child_query():
    class MalformedContractTransport(ContractScopedTransport):
        def request(self, **kwargs):
            if kwargs["url"].endswith("/Contracts/query"):
                self.requests.append((kwargs["url"], kwargs.get("params")))
                return {"items": [None]}
            return super().request(**kwargs)

    t = MalformedContractTransport()
    with pytest.raises(PermissionError, match="PARENT_UNVERIFIED"):
        connector(t).execute(request("ContractServices", filters={"contractID":42}))
    assert not any(url.endswith("/ContractServices/query") for url, _ in t.requests)


def test_restricted_contract_redacts_financial_fields_without_explicit_projection():
    t = ContractScopedTransport()
    r = connector(t).execute(request("ContractServices", filters={"contractID":42}))
    assert r.data["items"] == [{"id":9,"contractID":42,"serviceID":48}]
    assert "unitPrice" not in json.dumps(r.data)


def test_restricted_contract_financial_selection_denied_before_native_query():
    t = ContractScopedTransport()
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("ContractServices", filters={"contractID":42},
                                     select=["contractID","unitCost"]))
    assert not any(url.endswith("/query") for url, _ in t.requests)


class ContractPages(ContractScopedTransport):
    def __init__(self, first, second=None, *, alter=None):
        super().__init__()
        self.first, self.second, self.alter = first, second, alter

    def request(self, **kwargs):
        from urllib.parse import urlencode
        url = kwargs["url"]
        if "/query/next?" in url:
            self.requests.append((url, kwargs.get("params")))
            return self.second
        if url.endswith(("/ContractServices/query", "/ContractServiceUnits/query",
                         "/ContractServiceBundleUnits/query")):
            self.requests.append((url, kwargs.get("params")))
            if self.second is not None:
                search = json.loads(kwargs["params"]["search"])
                if self.alter == "parent":
                    search["filter"][0]["value"] = 99
                if self.alter == "entity":
                    url = url.replace("ContractServices", "Companies")
                if self.alter == "host":
                    url = url.replace("webservices3.autotask.net", "invalid.example")
                params = {"paging": '{"nextIds":[9]}'}
                if self.alter != "paging_only":
                    params["search"] = json.dumps(search)
                self.first["pageDetails"]["nextPageUrl"] = url + "/next?" + urlencode(params)
            return self.first
        return super().request(**kwargs)


def _page(row_id):
    return {"items": [{"id": row_id, "contractID": 42, "serviceID": 48, "unitCost": 3}],
            "pageDetails": {"count": 1, "requestCount": 2, "nextPageUrl": None,
                            "prevPageUrl": "private", "nested": {"unitPrice": 17}},
            "jasonPagination": {"pagesFetched": "spoofed", "unitPrice": 17},
            "unexpected_test_field": {"unitPrice": 17}}


def test_restricted_contract_projects_entire_envelope_without_provider_metadata():
    page = _page(9)
    result = connector(ContractPages(page)).execute(
        request("ContractServices", filters={"contractID": 42}, select=["contractID"]))
    assert result.data["items"] == [{"id": 9, "contractID": 42}]
    assert set(result.data) == {"items", "pageDetails", "jasonPagination"}
    assert "unitPrice" not in json.dumps(result.data)


def test_restricted_contract_pagination_preserves_bounded_counts_without_provider_urls():
    t = ContractPages(_page(9), _page(10))
    result = connector(t).execute(request("ContractServices", filters={"contractID": 42}, page_size=2))
    assert result.data == {
        "items": [{"id": 9, "contractID": 42, "serviceID": 48},
                  {"id": 10, "contractID": 42, "serviceID": 48}],
        "pageDetails": {"count": 1, "requestCount": 2, "hasNextPage": False},
        "jasonPagination": {"pagesFetched": 2, "itemCount": 2, "requestedMaxRecords": 2,
                            "requestedLimitSatisfied": True},
    }
    assert t.requests[-1][1] is None


def test_restricted_contract_paging_only_continuation_reuses_verified_search():
    from urllib.parse import parse_qs, urlsplit
    t = ContractPages(_page(9), _page(10), alter="paging_only")
    result = connector(t).execute(request("ContractServices", filters={"contractID": 42}, page_size=2))
    assert [row["id"] for row in result.data["items"]] == [9, 10]
    query = parse_qs(urlsplit(t.requests[-1][0]).query)
    assert json.loads(query["search"][0])["filter"] == [{"field": "contractID", "op": "eq", "value": 42}]
    assert query["paging"] == ['{"nextIds":[9]}']


@pytest.mark.parametrize("alter", [None, "paging_only"])
def test_restricted_contract_bounded_page_signals_more_without_returning_cursor(alter):
    t = ContractPages(_page(9), _page(10), alter=alter)
    result = connector(t).execute(request("ContractServices", filters={"contractID": 42}, page_size=1))
    assert result.data["pageDetails"] == {"count": 1, "requestCount": 2, "hasNextPage": True}
    assert not any("/query/next?" in url for url, _ in t.requests)


@pytest.mark.parametrize("alter", ["entity", "parent", "host"])
def test_restricted_continuation_cannot_change_origin_entity_or_query(alter):
    t = ContractPages(_page(9), _page(10), alter=alter)
    with pytest.raises(PermissionError, match="CONTINUATION_INVALID"):
        connector(t).execute(request("ContractServices", filters={"contractID": 42}, page_size=2))
    assert not any("/query/next?" in url for url, _ in t.requests)


@pytest.mark.parametrize("bad", ["repeat", "foreign", "missing", "nested", "count", "url"])
def test_restricted_contract_invalid_second_page_never_releases_partial_results(bad):
    page = _page(9 if bad == "repeat" else 10)
    if bad == "foreign":
        page["items"][0]["contractID"] = 99
    if bad == "missing":
        del page["pageDetails"]
    if bad == "nested":
        page["pageDetails"]["requestCount"] = {"unitPrice": 17}
    if bad == "count":
        page["pageDetails"]["count"] = 2
    if bad == "url":
        page["pageDetails"]["nextPageUrl"] = ["private"]
    with pytest.raises(PermissionError, match="AUTOTASK_RESTRICTED_CONTRACT"):
        connector(ContractPages(_page(9), page)).execute(
            request("ContractServices", filters={"contractID": 42}, page_size=2))


@pytest.mark.parametrize("field,value", [
    ("units", {"price": 5}), ("units", True), ("units", float("nan")), ("units", 2.5),
    ("startDate", None), ("endDate", None), ("serviceID", None),
    ("startDate", "unitPrice:17"), ("endDate", [17]), ("serviceID", {"unitPrice": 17}),
])
def test_restricted_contract_rejects_invalid_visible_values(field, value):
    page = _page(9)
    page["items"][0].update(units=2, startDate="2026-01-01", endDate="2026-01-31")
    page["items"][0][field] = value
    with pytest.raises(PermissionError, match="ROW_SCOPE_MISMATCH"):
        connector(ContractPages(page)).execute(request("ContractServiceUnits", filters={"contractID": 42}))


def test_restricted_contract_unit_values_and_dates_survive_projection():
    page = _page(9)
    row = {"id": 9, "contractID": 42, "units": 2, "serviceID": 22, "contractServiceID": None,
           "startDate": "2026-01-01T00:00:00Z", "endDate": "2026-01-31T23:59:59Z"}
    page["items"][0].update(row)
    result = connector(ContractPages(page)).execute(request("ContractServiceUnits", filters={"contractID": 42}))
    assert result.data["items"] == [row]


def test_restricted_contract_hidden_fields_cannot_be_used_as_filters():
    t = ContractScopedTransport()
    t.fields.append({"name": "unitPrice", "isQueryable": True})
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        connector(t).execute(request("ContractServices", filters={"contractID": 42, "unitPrice": 17}))
    assert not any(url.endswith("/query") for url, _ in t.requests)


def test_restricted_contract_rejects_paged_parent_before_reading_children():
    class PagedParent(ContractScopedTransport):
        def request(self, **kwargs):
            response = super().request(**kwargs)
            if kwargs["url"].endswith("/Contracts/query"):
                response["pageDetails"] = {"nextPageUrl": "more"}
            return response

    transport = PagedParent()
    with pytest.raises(PermissionError, match="PARENT_UNVERIFIED"):
        connector(transport).execute(request("ContractServices", filters={"contractID": 42}))
    assert not any(url.endswith("/ContractServices/query") for url, _ in transport.requests)


def test_restricted_contract_never_silently_truncates_an_overfull_page():
    page = _page(10)
    page["items"].append({"id": 11, "contractID": 42, "serviceID": 48})
    page["pageDetails"]["count"] = 2
    with pytest.raises(PermissionError, match="PAGE_INVALID"):
        connector(ContractPages(_page(9), page)).execute(
            request("ContractServices", filters={"contractID": 42}, page_size=2))


def test_contract_metadata_rechecked_for_each_query_on_shared_connector():
    t = ContractScopedTransport()
    client = connector(t)
    req = request("ContractServices", filters={"contractID": 42})
    assert "unitPrice" not in client.execute(req).data["items"][0]
    t.access = "Mine"
    with pytest.raises(PermissionError, match="QUERY_NOT_AUTHORIZED"):
        client.execute(req)
    assert sum(url.endswith("/ContractServices/query") for url, _ in t.requests) == 1


@pytest.mark.parametrize("field", ["serviceID", "units", "startDate", "endDate"])
@pytest.mark.parametrize("selected", [False, True])
def test_restricted_contract_requires_every_requested_mandatory_value(field, selected):
    page = _page(9)
    page["items"][0].update(units=2, startDate="2026-01-01", endDate="2026-01-31")
    del page["items"][0][field]
    transport = ContractPages(page)
    if field != "serviceID":
        transport.fields.append({"name": field, "isQueryable": True})
    extra = {"select": ["contractID", field]} if selected else {}
    with pytest.raises(PermissionError, match="ROW_SCOPE_MISMATCH"):
        connector(transport).execute(request("ContractServiceUnits", filters={"contractID": 42}, **extra))


def test_restricted_contract_bundle_units_nullable_link_and_integer_count():
    page = _page(9)
    page["items"][0].update(serviceBundleID=12, units=0, startDate="2026-01-01",
                            endDate="2026-01-31", contractServiceBundleID=None)
    result = connector(ContractPages(page)).execute(
        request("ContractServiceBundleUnits", filters={"contractID": 42}))
    assert result.data["items"][0]["contractServiceBundleID"] is None
    assert result.data["items"][0]["units"] == 0
    assert "unitCost" not in json.dumps(result.data)


@pytest.mark.parametrize("missing", ["pageDetails", "nextPageUrl", "count"])
def test_restricted_first_page_needs_explicit_completion_evidence(missing):
    page = _page(9)
    if missing == "pageDetails":
        del page[missing]
    else:
        del page["pageDetails"][missing]
    with pytest.raises(PermissionError, match="PAGE_INVALID"):
        connector(ContractPages(page)).execute(request("ContractServices", filters={"contractID": 42}))


@pytest.mark.parametrize("mode", ["cursor", "within", "across"])
def test_restricted_contract_must_advance_requested_cursor_and_page_order(mode):
    first = _page(9)
    if mode == "within":
        first["items"].extend(_page(8)["items"])
        first["pageDetails"]["count"] = 2
    t = ContractPages(first, _page(8) if mode == "across" else None)
    with pytest.raises(PermissionError, match="CURSOR_INVALID"):
        connector(t).execute(request("ContractServices", filters={"contractID": 42},
                                     after_resource_id=9 if mode == "cursor" else 7, page_size=2))
