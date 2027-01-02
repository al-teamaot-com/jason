from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

import pytest

from connectors.autotask.impersonating_connector import (
    AUTOTASK_AUTH_MODE_IMPERSONATED,
    AUTOTASK_AUTH_MODE_JASON_MANAGED,
    AUTOTASK_REQUESTER_AUTH_MODE_ENV,
    AutotaskImpersonatingConnector,
)
from connectors.core.contracts import ConnectorContext, ConnectorRequest


class _Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "autotask.readonly"
        return {
            "username": "api-user@example.invalid",
            "secret": "synthetic-secret",
            "integration_code": "synthetic-integration-code",
        }


class _Audit:
    def record(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class _Binding:
    jason_identity_id: str = "person-al"
    email_address: str = "al@example.com"


class _Bindings:
    def __init__(self, binding=_Binding()):
        self.binding = binding

    def find_active_by_jason_identity(self, *, jason_identity_id: str):
        if self.binding is None or self.binding.jason_identity_id != jason_identity_id:
            return None
        return self.binding


class _Transport:
    def __init__(self, resource_items, ticket_fields=None):
        self.resource_items = resource_items
        self.ticket_fields = ticket_fields or [
            {
                "name": "status",
                "isPickList": True,
                "picklistValues": [
                    {"value": "1", "label": "New"},
                    {"value": "5", "label": "Complete"},
                ],
            }
        ]
        self.requests: list[dict[str, Any]] = []

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params=None,
        json=None,
        timeout_seconds=30.0,
    ):
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "params": params,
            }
        )
        if url.endswith("/v1.0/zoneInformation"):
            return {
                "url": "https://webservices3.autotask.net/atservicesrest/",
            }
        if url.endswith("/V1.0/Resources/query"):
            return {"items": list(self.resource_items)}
        if url.endswith("/V1.0/Tickets/entityInformation/fields"):
            return {"fields": list(self.ticket_fields)}
        return {"item": {"id": 12345, "title": "Synthetic ticket"}}


@pytest.fixture(autouse=True)
def _provider_native_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_IMPERSONATED,
    )


def _request(ticket_id: int | str = 12345) -> ConnectorRequest:
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-impersonation",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability="autotask.ticket.get",
            mode="observe",
        ),
        arguments={"ticket_id": ticket_id},
    )


def _ticket_search_request(status: int | str) -> ConnectorRequest:
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-ticket-status",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability="autotask.ticket.search",
            mode="observe",
        ),
        arguments={
            "search": json.dumps(
                {
                    "MaxRecords": 1,
                    "filter": [
                        {
                            "op": "eq",
                            "field": "status",
                            "value": status,
                        }
                    ],
                }
            )
        },
    )


def test_supported_read_maps_trusted_email_and_applies_impersonation_header() -> None:
    transport = _Transport(
        [{"id": 77, "email": "AL@example.com", "isActive": True}]
    )
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(),
    )

    result = connector.execute(_request())

    assert result.data["item"]["id"] == 12345
    assert len(transport.requests) == 3
    lookup = transport.requests[1]
    target = transport.requests[2]
    assert lookup["url"].endswith("/V1.0/Resources/query")
    assert "ImpersonationResourceId" not in lookup["headers"]
    assert "al@example.com" in lookup["params"]["search"]
    assert target["url"].endswith("/V1.0/Tickets/query")
    assert json.loads(target["params"]["search"]) == {
        "MaxRecords": 2,
        "filter": [{"op": "eq", "field": "id", "value": 12345}],
    }
    assert target["headers"]["ImpersonationResourceId"] == "77"


def test_ticket_search_resolves_queue_label_before_provider_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport(
        [],
        ticket_fields=[
            {
                "name": "queueID",
                "isPickList": True,
                "picklistValues": [
                    {"value": "8", "label": "Jason"},
                    {"value": "29682833", "label": "Help Desk I"},
                ],
            }
        ],
    )
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )
    request = ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-ticket-queue",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability="autotask.ticket.search",
            mode="observe",
        ),
        arguments={
            "search": json.dumps(
                {
                    "MaxRecords": 10,
                    "filter": [
                        {"op": "eq", "field": "queueID", "value": "Jason"}
                    ],
                }
            )
        },
    )

    connector.execute(request)

    assert len(transport.requests) == 3
    metadata = transport.requests[1]
    target = transport.requests[2]
    assert metadata["url"].endswith("/V1.0/Tickets/entityInformation/fields")
    assert json.loads(target["params"]["search"]) == {
        "MaxRecords": 10,
        "filter": [{"op": "eq", "field": "queueID", "value": 8}],
    }


def test_jason_managed_mode_uses_service_account_without_impersonation_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    result = connector.execute(_request())

    assert result.data["item"]["id"] == 12345
    assert len(transport.requests) == 2
    assert transport.requests[0]["url"].endswith("/v1.0/zoneInformation")
    target = transport.requests[1]
    assert target["url"].endswith("/V1.0/Tickets/query")
    assert json.loads(target["params"]["search"]) == {
        "MaxRecords": 2,
        "filter": [{"op": "eq", "field": "id", "value": 12345}],
    }
    assert not any(
        request["url"].endswith("/V1.0/Resources/query")
        for request in transport.requests
    )
    assert all(
        "ImpersonationResourceId" not in request["headers"]
        for request in transport.requests
    )


def test_jason_managed_ticket_number_read_uses_exact_ticket_number_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    connector.execute(_request("T20260911.0010"))

    assert len(transport.requests) == 2
    target = transport.requests[1]
    assert target["url"].endswith("/V1.0/Tickets/query")
    assert json.loads(target["params"]["search"]) == {
        "MaxRecords": 2,
        "filter": [
            {
                "op": "eq",
                "field": "ticketNumber",
                "value": "T20260911.0010",
            }
        ],
    }


def test_jason_managed_ticket_search_resolves_status_label_from_entity_metadata_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    connector.execute(_ticket_search_request("new"))

    assert len(transport.requests) == 3
    assert transport.requests[1]["url"].endswith(
        "/V1.0/Tickets/entityInformation/fields"
    )
    target = transport.requests[2]
    assert target["url"].endswith("/V1.0/Tickets/query")
    assert json.loads(target["params"]["search"]) == {
        "MaxRecords": 1,
        "filter": [{"op": "eq", "field": "status", "value": 1}],
    }


def test_numeric_ticket_status_does_not_require_metadata_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    connector.execute(_ticket_search_request(1))

    assert len(transport.requests) == 2
    assert not any(
        request["url"].endswith("/V1.0/Tickets/entityInformation/fields")
        for request in transport.requests
    )


def test_unknown_ticket_status_label_fails_closed_before_ticket_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    with pytest.raises(ValueError, match="AUTOTASK_TICKET_STATUS_LABEL_NOT_UNIQUE"):
        connector.execute(_ticket_search_request("does-not-exist"))

    assert len(transport.requests) == 2
    assert transport.requests[1]["url"].endswith(
        "/V1.0/Tickets/entityInformation/fields"
    )
    assert not any(
        request["url"].endswith("/V1.0/Tickets/query")
        for request in transport.requests[1:]
    )


def test_invalid_requester_authorization_mode_fails_before_provider_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(AUTOTASK_REQUESTER_AUTH_MODE_ENV, "invalid-mode")
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(),
    )

    with pytest.raises(RuntimeError, match="AUTOTASK_REQUESTER_AUTH_MODE_INVALID"):
        connector.execute(_request())

    assert transport.requests == []


def test_missing_trusted_binding_fails_closed_before_requested_read() -> None:
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(None),
    )

    with pytest.raises(PermissionError, match="AUTOTASK_TRUSTED_PRINCIPAL_BINDING_REQUIRED"):
        connector.execute(_request())

    assert len(transport.requests) == 1
    assert transport.requests[0]["url"].endswith("/v1.0/zoneInformation")


def test_zero_matching_autotask_resources_fails_before_requested_read() -> None:
    transport = _Transport([])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(),
    )

    with pytest.raises(PermissionError, match="AUTOTASK_REQUESTER_RESOURCE_NOT_UNIQUE"):
        connector.execute(_request())

    assert len(transport.requests) == 2


def test_multiple_matching_autotask_resources_fail_before_requested_read() -> None:
    transport = _Transport(
        [
            {"id": 77, "email": "al@example.com", "isActive": True},
            {"id": 88, "email": "al@example.com", "isActive": True},
        ]
    )
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(),
    )

    with pytest.raises(PermissionError, match="AUTOTASK_REQUESTER_RESOURCE_NOT_UNIQUE"):
        connector.execute(_request())

    assert len(transport.requests) == 2


def test_inactive_resource_is_not_accepted_as_requester_identity() -> None:
    transport = _Transport(
        [{"id": 77, "email": "al@example.com", "isActive": False}]
    )
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(),
        transport=transport,
        audit=_Audit(),
        bindings=_Bindings(),
    )

    with pytest.raises(PermissionError, match="AUTOTASK_REQUESTER_RESOURCE_NOT_UNIQUE"):
        connector.execute(_request())

    assert len(transport.requests) == 2

@pytest.mark.parametrize("status", [None, "false", "true", 2, -1])
def test_unknown_resource_active_status_fails_closed(status) -> None:
    resource = {"id": 77, "email": "al@example.com"}
    if status is not None:
        resource["isActive"] = status
    transport = _Transport([resource])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(), transport=transport, audit=_Audit(), bindings=_Bindings(),
    )
    with pytest.raises(PermissionError, match="AUTOTASK_REQUESTER_RESOURCE_NOT_UNIQUE"):
        connector.execute(_request())
    assert not any(r["url"].endswith("/V1.0/Tickets/query") for r in transport.requests)

@pytest.mark.parametrize("status", [True, 1])
def test_positive_resource_active_status_remains_accepted(status) -> None:
    transport = _Transport([{"id": 77, "email": "al@example.com", "isActive": status}])
    connector = AutotaskImpersonatingConnector(
        secrets=_Secrets(), transport=transport, audit=_Audit(), bindings=_Bindings(),
    )
    assert connector.execute(_request()).data["item"]["id"] == 12345
    assert transport.requests[-1]["headers"]["ImpersonationResourceId"] == "77"
