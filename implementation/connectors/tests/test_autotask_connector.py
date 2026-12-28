from __future__ import annotations

from typing import Any, Mapping

import pytest

from connectors.autotask.connector import AutotaskConnector
from connectors.core.contracts import (
    ConnectorConfigurationError,
    ConnectorContext,
    ConnectorRequest,
)


class FakeSecrets:
    def resolve(
        self,
        logical_name: str,
        context: ConnectorContext,
    ) -> Mapping[str, str]:
        assert logical_name == "autotask.readonly"

        return {
            "username": "api-user@example.invalid",
            "secret": "synthetic-secret",
            "integration_code": "synthetic-integration-code",
        }


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[tuple[str, Mapping[str, Any]]] = []

    def record(
        self,
        event_type: str,
        context: ConnectorContext,
        details: Mapping[str, Any],
    ) -> None:
        self.events.append((event_type, details))


class FakeTransport:
    def __init__(self, zone_url: str | None) -> None:
        self.zone_url = zone_url
        self.requests: list[dict[str, Any]] = []

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None = None,
        json: Mapping[str, Any] | None = None,
        timeout_seconds: float = 30.0,
    ) -> Mapping[str, Any]:
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "params": params,
                "json": json,
                "timeout_seconds": timeout_seconds,
            }
        )

        if url.endswith("/v1.0/zoneInformation"):
            if self.zone_url is None:
                return {"zoneName": "Unknown"}

            return {
                "zoneName": "America East",
                "url": self.zone_url,
                "webUrl": "https://ww3.autotask.net/",
                "ci": 12345,
            }

        return {
            "item": {
                "id": 12345,
                "title": "Synthetic ticket",
            }
        }


class PaginatedFakeTransport(FakeTransport):
    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None = None,
        json: Mapping[str, Any] | None = None,
        timeout_seconds: float = 30.0,
    ) -> Mapping[str, Any]:
        if url.endswith("/v1.0/zoneInformation"):
            return super().request(
                method=method,
                url=url,
                headers=headers,
                params=params,
                json=json,
                timeout_seconds=timeout_seconds,
            )

        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "params": params,
                "json": json,
                "timeout_seconds": timeout_seconds,
            }
        )

        if url.endswith("/V1.0/Tickets/query"):
            return {
                "items": [{"id": 101, "ticketNumber": "T-PAGE-1"}],
                "pageDetails": {
                    "nextPageUrl": (
                        "https://webservices3.autotask.net/"
                        "atservicesrest/V1.0/Tickets/query?page=2"
                    ),
                },
            }

        if url.endswith("/V1.0/Tickets/query?page=2"):
            return {
                "items": [{"id": 102, "ticketNumber": "T-PAGE-2"}],
                "pageDetails": {
                    "nextPageUrl": (
                        "https://webservices3.autotask.net/"
                        "atservicesrest/V1.0/Tickets/query?page=3"
                    ),
                },
            }

        if url.endswith("/V1.0/Tickets/query?page=3"):
            return {
                "items": [{"id": 103, "ticketNumber": "T-PAGE-3"}],
                "pageDetails": {},
            }

        raise AssertionError(f"unexpected transport URL: {url}")


def _request() -> ConnectorRequest:
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-1",
            principal_id="user-1",
            organization_id="team-aot",
            client_id=None,
            capability="autotask.ticket.get",
            mode="observe",
        ),
        arguments={"ticket_id": 12345},
    )


def _search_request() -> ConnectorRequest:
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-pagination",
            principal_id="user-1",
            organization_id="team-aot",
            client_id=None,
            capability="autotask.ticket.search",
            mode="observe",
        ),
        arguments={
            "search": (
                '{"MaxRecords":3,"filter":'
                '[{"field":"id","op":"exist"}]}'
            ),
        },
    )


def test_discovers_zone_before_authenticated_ticket_request() -> None:
    transport = FakeTransport(
        "https://webservices3.autotask.net/atservicesrest/"
    )
    audit = FakeAudit()

    connector = AutotaskConnector(
        secrets=FakeSecrets(),
        transport=transport,
        audit=audit,
    )

    result = connector.execute(_request())

    assert result.data["item"]["id"] == 12345
    assert len(transport.requests) == 2

    zone_request = transport.requests[0]
    assert zone_request["method"] == "GET"
    assert zone_request["url"] == (
        "https://webservices.autotask.net/"
        "atservicesrest/v1.0/zoneInformation"
    )
    assert zone_request["params"] == {
        "user": "api-user@example.invalid"
    }
    assert "Secret" not in zone_request["headers"]
    assert "ApiIntegrationCode" not in zone_request["headers"]

    ticket_request = transport.requests[1]
    assert ticket_request["url"] == (
        "https://webservices3.autotask.net/"
        "atservicesrest/V1.0/Tickets/12345"
    )
    assert ticket_request["headers"]["UserName"] == (
        "api-user@example.invalid"
    )
    assert ticket_request["headers"]["Secret"] == (
        "synthetic-secret"
    )


def test_invalid_zone_response_fails_before_ticket_request() -> None:
    transport = FakeTransport(None)

    connector = AutotaskConnector(
        secrets=FakeSecrets(),
        transport=transport,
        audit=FakeAudit(),
    )

    with pytest.raises(
        ConnectorConfigurationError,
        match="zone discovery",
    ):
        connector.execute(_request())

    assert len(transport.requests) == 1


def test_ticket_search_follows_third_page_within_requested_bound() -> None:
    transport = PaginatedFakeTransport(
        "https://webservices3.autotask.net/atservicesrest/"
    )
    audit = FakeAudit()

    connector = AutotaskConnector(
        secrets=FakeSecrets(),
        transport=transport,
        audit=audit,
    )

    result = connector.execute(_search_request())

    assert [item["id"] for item in result.data["items"]] == [
        101,
        102,
        103,
    ]
    assert result.data["items"][2]["ticketNumber"] == "T-PAGE-3"
    assert result.data["jasonPagination"] == {
        "pagesFetched": 3,
        "itemCount": 3,
        "requestedMaxRecords": 3,
        "requestedLimitSatisfied": True,
    }
    assert len(transport.requests) == 4
    assert transport.requests[2]["params"] is None
    assert transport.requests[3]["params"] is None
    assert audit.events[-1][0] == "connector.completed"
    assert audit.events[-1][1]["provider_pages_examined"] == 3

class FlakyNotesTransport(FakeTransport):
    def __init__(self, failures):
        super().__init__("https://webservices3.autotask.net/atservicesrest/")
        self.failures = list(failures)

    def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
        if url.endswith("/v1.0/zoneInformation"):
            return super().request(method=method, url=url, headers=headers, params=params, json=json, timeout_seconds=timeout_seconds)
        self.requests.append({"method": method, "url": url, "headers": dict(headers), "params": params, "json": json, "timeout_seconds": timeout_seconds})
        if self.failures:
            raise self.failures.pop(0)
        return {"items": [{"id": 1, "ticketID": 12345}], "pageDetails": {"count": 1}}


def _notes_request() -> ConnectorRequest:
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-notes",
            principal_id="user-1",
            organization_id="team-aot",
            client_id=None,
            capability="autotask.ticket.notes.list",
            mode="observe",
        ),
        arguments={"ticket_id": 12345},
    )


def test_ticket_notes_retries_one_transient_transport_failure() -> None:
    from connectors.core.contracts import ConnectorTransportError

    transport = FlakyNotesTransport([ConnectorTransportError("synthetic timeout")])
    audit = FakeAudit()
    connector = AutotaskConnector(secrets=FakeSecrets(), transport=transport, audit=audit)

    result = connector.execute(_notes_request())

    assert result.data["items"][0]["ticketID"] == 12345
    note_requests = [r for r in transport.requests if "/Tickets/12345/Notes" in r["url"]]
    assert len(note_requests) == 2
    assert [e for e in audit.events if e[0] == "connector.retrying"] == [
        ("connector.retrying", {
            "provider": "autotask",
            "operation": "/V1.0/Tickets/12345/Notes",
            "attempt": 2,
            "reason": "transient_transport_failure",
        })
    ]


def test_ticket_notes_does_not_retry_nontransient_4xx() -> None:
    from connectors.core.contracts import ConnectorTransportError

    transport = FlakyNotesTransport([ConnectorTransportError("bad request", status_code=400)])
    connector = AutotaskConnector(secrets=FakeSecrets(), transport=transport, audit=FakeAudit())

    with pytest.raises(ConnectorTransportError):
        connector.execute(_notes_request())

    note_requests = [r for r in transport.requests if "/Tickets/12345/Notes" in r["url"]]
    assert len(note_requests) == 1


def test_non_notes_read_remains_single_attempt() -> None:
    from connectors.core.contracts import ConnectorTransportError

    transport = FlakyNotesTransport([ConnectorTransportError("synthetic timeout")])
    connector = AutotaskConnector(secrets=FakeSecrets(), transport=transport, audit=FakeAudit())

    with pytest.raises(ConnectorTransportError):
        connector.execute(_request())

    ticket_requests = [r for r in transport.requests if "/Tickets/12345" in r["url"]]
    assert len(ticket_requests) == 1

@pytest.mark.parametrize("items,details,expected", [
    ([{"id": 1}], {"nextPageUrl": None}, True),
    ([], {"nextPageUrl": None}, True),
    ([{"id": 1}], {}, None),
    ([{"id": 1}], {"nextPageUrl": ""}, None),
    ([{"id": 1}, {"id": 2}, {"id": 3}], {"nextPageUrl": None}, None),
    ([{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}], {"nextPageUrl": None}, False),
    ([{"id": 1}, {"id": 2}, {"id": 3}], {"nextPageUrl": "https://webservices3.autotask.net/atservicesrest/V1.0/Tickets/query?page=2"}, False),
])
def test_autotask_bounded_search_exposes_only_verified_coverage(items, details, expected):
    class TerminalTransport(FakeTransport):
        def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
            if url.endswith("/v1.0/zoneInformation"):
                return super().request(method=method, url=url, headers=headers, params=params, json=json, timeout_seconds=timeout_seconds)
            return {"items": items, "pageDetails": details}

    connector = AutotaskConnector(
        secrets=FakeSecrets(), transport=TerminalTransport("https://webservices3.autotask.net/atservicesrest/"), audit=FakeAudit()
    )
    result = connector.execute(_search_request())
    assert result.coverage_complete is expected

@pytest.mark.parametrize("details,should_succeed", [({"nextPageUrl": None}, True), ({}, False)])
def test_real_autotask_coverage_reaches_lookup_coordinator(details, should_succeed):
    from types import SimpleNamespace
    from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker
    from orchestrator.governed_query import DeterministicGovernedQueryEngine, GovernedQueryPlan, QueryField, QueryProjection
    from orchestrator.open_world_evidence_materialization import OpenWorldEvidenceMaterializer
    from orchestrator.open_world_execution import OpenWorldExecutionCoordinator, OpenWorldExecutionError
    from orchestrator.open_world_query_planning import OpenWorldLookup, OpenWorldLookupField, OpenWorldQueryPlan, OpenWorldQuerySource
    from orchestrator.open_world_schema import DiscoveredField, DiscoveredResourceSchema, OpenWorldResourceCatalog

    class ResponseTransport(FakeTransport):
        def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
            if url.endswith("/v1.0/zoneInformation"):
                return super().request(method=method, url=url, headers=headers, params=params, json=json, timeout_seconds=timeout_seconds)
            return {"items": [{"id": 7, "title": "verified"}], "pageDetails": details}

    connector = AutotaskConnector(secrets=FakeSecrets(), transport=ResponseTransport("https://webservices3.autotask.net/atservicesrest/"), audit=FakeAudit())
    source = DiscoveredResourceSchema(provider_id="p", capability_name="source.search", resource_type="source", operation="search", collection_supported=True, selector_keys=(), fields=(DiscoveredField("id", "id"),))
    lookup = DiscoveredResourceSchema(provider_id="autotask", capability_name="autotask.ticket.search", resource_type="ticket", operation="search", collection_supported=True, selector_keys=("id",), fields=(DiscoveredField("title", "title"),), query_filter_bindings=(("id", "eq", "id"),))
    plan = OpenWorldQueryPlan(sources=(OpenWorldQuerySource("s", source.resource_handle, ("id",)),), relational_plan=GovernedQueryPlan(sources=("s",), projections=(QueryProjection("id", QueryField("s", "id")),)), answer_mode="table", lookups=(OpenWorldLookup("t", lookup.resource_handle, "id", "id", (OpenWorldLookupField("title", "title"),)),))
    class Executor:
        def execute(self, intent):
            if intent.capability_name == "source.search":
                return SimpleNamespace(status="succeeded", provider_id="p", capability_name=intent.capability_name, execution_id="source", output={"data": {"items": [{"id": 7}]}, "coverage_complete": True})
            result = connector.execute(_search_request())
            invocation = GovernedConnectorCapabilityInvoker._invocation_result(result=result, connector=connector, provider_capability="autotask.ticket.search")
            return SimpleNamespace(status="succeeded", provider_id="autotask", capability_name=intent.capability_name, execution_id="lookup", output=invocation.output)
    coordinator = OpenWorldExecutionCoordinator(OpenWorldEvidenceMaterializer(), DeterministicGovernedQueryEngine())
    if should_succeed:
        result = coordinator.execute(plan=plan, catalog=OpenWorldResourceCatalog(resources=(source, lookup)), executor=Executor())
        assert result.query_result.rows == ({"id": 7, "title": "verified"},)
    else:
        with pytest.raises(OpenWorldExecutionError, match="coverage is not verified"):
            coordinator.execute(plan=plan, catalog=OpenWorldResourceCatalog(resources=(source, lookup)), executor=Executor())
