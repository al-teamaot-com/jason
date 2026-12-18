"""Bounded, provider-free tests for native ServiceBundleService CRUD."""
from __future__ import annotations

import pytest

from connectors.autotask.operations import AUTOTASK_OPERATIONS
from connectors.autotask.procurement_mutation_connector import (
    AutotaskProcurementMutationConnector,
    PROCUREMENT_OPERATION_PREFLIGHT,
)
from connectors.core.connector_base import PreparedRequest
from jason_runtime.autotask_procurement import (
    AUTOTASK_PROCUREMENT_PROVIDER,
    AutotaskProductionProcurementConnector,
    PROCUREMENT_CAPABILITIES,
    PROVIDER_MAP,
)
from orchestrator.provider_mutation_capability_catalog import (
    SERVICE_SERVICE_BUNDLE_MEMBERSHIP_CREATE,
    SERVICE_SERVICE_BUNDLE_MEMBERSHIP_DELETE,
)

CREATE = "autotask.service.bundle.membership.create"
DELETE = "autotask.service.bundle.membership.delete"


class NativeReadTransport:
    def __init__(self, rows=None, bundle_price=65):
        self.rows = rows if rows is not None else [
            {"id": 1, "serviceBundleID": 1, "serviceID": 48},
            {"id": 2, "serviceBundleID": 1, "serviceID": 133},
        ]
        self.bundle_price = bundle_price
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        path = kwargs["url"]
        if path.endswith("/ServiceBundles/1"):
            return {"item": {
                "id": 1, "name": "Essentials Workstation",
                "unitPrice": self.bundle_price, "lastModifiedDate": "2026-01-01",
            }}
        if "/Services/" in path:
            return {"item": {"id": int(path.rsplit("/", 1)[-1]), "isActive": True}}
        if path.endswith("/ServiceBundleServices/query"):
            return {"items": self.rows, "pageDetails": {"count": len(self.rows)}}
        raise AssertionError("Unexpected provider request: " + path)


def connector_with(rows=None):
    obj = object.__new__(AutotaskProductionProcurementConnector)
    obj._transport = NativeReadTransport(rows)
    prepared = PreparedRequest(
        method="DELETE",
        url="https://example.invalid/ATServicesRest/V1.0/ServiceBundleServices/1",
        headers={"ApiIntegrationCode": "synthetic"},
        json=None,
        timeout_seconds=10,
    )
    return obj, prepared


def test_native_create_and_delete_are_registered_under_existing_governance():
    for cap, native in (
        (SERVICE_SERVICE_BUNDLE_MEMBERSHIP_CREATE, CREATE),
        (SERVICE_SERVICE_BUNDLE_MEMBERSHIP_DELETE, DELETE),
    ):
        assert cap in PROCUREMENT_CAPABILITIES
        assert PROVIDER_MAP[(AUTOTASK_PROCUREMENT_PROVIDER, cap)] == native
        assert native in AUTOTASK_OPERATIONS
        assert native in PROCUREMENT_OPERATION_PREFLIGHT
    assert AUTOTASK_OPERATIONS[CREATE].method == "POST"
    assert AUTOTASK_OPERATIONS[DELETE].method == "DELETE"
    assert AUTOTASK_OPERATIONS[DELETE].path_arguments == ("membership_id",)
    from connectors.autotask.operations import resolve_operation_request
    assert resolve_operation_request(DELETE, {"membership_id": 1}) == (
        "DELETE", "/V1.0/ServiceBundleServices/1", None, None,
    )


def test_exact_link_payloads_only():
    create = AutotaskProcurementMutationConnector._validated_payload(
        CREATE, {"serviceBundleID": 1, "serviceID": 48}
    )
    delete = AutotaskProcurementMutationConnector._validated_payload(
        DELETE, {"id": 1, "serviceBundleID": 1, "serviceID": 48}
    )
    assert create == {"serviceBundleID": 1, "serviceID": 48}
    assert delete == {"id": 1, "serviceBundleID": 1, "serviceID": 48}
    for native, payload in (
        (CREATE, {"serviceBundleID": 1, "serviceID": 48, "unitPrice": 0}),
        (DELETE, {"id": 1, "serviceBundleID": 1, "serviceID": 48, "unitPrice": 0}),
    ):
        with pytest.raises(PermissionError, match="FIELD_NOT_ALLOWED"):
            AutotaskProcurementMutationConnector._validated_payload(native, payload)
    with pytest.raises(ValueError, match="ID_INVALID"):
        AutotaskProcurementMutationConnector._validated_payload(
            CREATE, {"serviceBundleID": -1, "serviceID": 48}
        )


def test_delete_preflight_binds_exact_existing_parent_and_child_without_write():
    obj, prepared = connector_with()
    before = obj._membership_preflight(
        prepared, {"id": 1, "serviceBundleID": 1, "serviceID": 48}, DELETE
    )
    assert before["bundleID"] == 1
    assert before["serviceID"] == 48
    assert before["existingLinkIDs"] == [1, 2]
    assert before["unitPrice"] == "65"
    assert all(x["method"] == "GET" for x in obj._transport.calls)


def test_create_preflight_rejects_duplicate_without_write():
    obj, prepared = connector_with()
    with pytest.raises(PermissionError, match="DUPLICATE_COMPONENT"):
        obj._membership_preflight(
            prepared, {"serviceBundleID": 1, "serviceID": 48}, CREATE
        )
    assert all(x["method"] == "GET" for x in obj._transport.calls)


def test_delete_rejects_wrong_relationship_id_and_last_component():
    obj, prepared = connector_with()
    with pytest.raises(PermissionError, match="LINK_ID_MISMATCH"):
        obj._membership_preflight(
            prepared, {"id": 999, "serviceBundleID": 1, "serviceID": 48}, DELETE
        )
    obj, prepared = connector_with(
        [{"id": 1, "serviceBundleID": 1, "serviceID": 48}]
    )
    with pytest.raises(PermissionError, match="LAST_COMPONENT_DELETE_DENIED"):
        obj._membership_preflight(
            prepared, {"id": 1, "serviceBundleID": 1, "serviceID": 48}, DELETE
        )


def test_incomplete_or_cross_bundle_read_denied():
    obj, prepared = connector_with(
        [{"id": 1, "serviceBundleID": 2, "serviceID": 48}]
    )
    with pytest.raises(PermissionError, match="QUERY_INCOMPLETE"):
        obj._membership_preflight(
            prepared, {"id": 1, "serviceBundleID": 1, "serviceID": 48}, DELETE
        )
    obj, prepared = connector_with(
        [{"id": i, "serviceBundleID": 1, "serviceID": i + 10} for i in range(100)]
    )
    with pytest.raises(PermissionError, match="QUERY_INCOMPLETE"):
        obj._membership_preflight(
            prepared, {"serviceBundleID": 1, "serviceID": 201}, CREATE
        )

def test_delete_executes_once_and_verifies_membership_and_price(monkeypatch):
    from connectors.core.contracts import ConnectorContext, ConnectorRequest
    from jason_runtime.autotask_procurement import _PreparedAutotaskProcurement
    from orchestrator.connector_invoker import ProviderPreparedExecution

    monkeypatch.setenv("JASON_AUTOTASK_MUTATION_ENABLED", "true")
    monkeypatch.setenv("JASON_AUTOTASK_CATALOG_AUTH_MODE", "jason_managed")

    class Transport(NativeReadTransport):
        def request(self, **kwargs):
            if kwargs["method"] == "DELETE":
                assert kwargs["url"].endswith("/ServiceBundleServices/1")
                self.calls.append(kwargs)
                self.rows = [r for r in self.rows if r["id"] != 1]
                return {}
            return super().request(**kwargs)

    class Audit:
        def record(self, *args, **kwargs):
            pass

    obj, prepared = connector_with()
    obj._transport = Transport()
    obj._audit = Audit()
    prepared = PreparedRequest(
        method="DELETE",
        url="https://example.invalid/ATServicesRest/V1.0/ServiceBundleServices/1",
        headers={"UserName": "jason-service-identity"},
        json=None,
        timeout_seconds=10,
        audit_operation="/V1.0/ServiceBundleServices/1",
    )
    payload = {"id": 1, "serviceBundleID": 1, "serviceID": 48}
    before = obj._membership_preflight(prepared, payload, DELETE)
    request = ConnectorRequest(
        context=ConnectorContext(
            correlation_id="test-membership",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability=DELETE,
            mode="execute",
        ),
        arguments={"payload": payload, "membership_id": 1},
    )
    opaque = _PreparedAutotaskProcurement(
        request=request,
        entity="ServiceBundleServices",
        resource_id=1,
        prepared=prepared,
    )
    execution = ProviderPreparedExecution(
        provider_capability=DELETE,
        action_method="DELETE",
        resource_type="autotask_ServiceBundleServices",
        resource_identifier="1",
        normalized_path="/V1.0/ServiceBundleServices/1",
        parameters={
            "entity": "ServiceBundleServices",
            "operation": DELETE,
            "execution_auth_mode": "jason_managed",
            "execution_account": "jason-service-identity",
            "impersonation_resource_id": "",
            "membership_before": before,
        },
        opaque=opaque,
    )
    result = obj.execute_governed_execution(execution)
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert result.data["jasonVerification"]["resourceId"] == 1
    assert obj._transport.rows == [{"id": 2, "serviceBundleID": 1, "serviceID": 133}]
    assert sum(c["method"] == "DELETE" for c in obj._transport.calls) == 1

def test_create_executes_once_and_verifies_added_link(monkeypatch):
    from connectors.core.contracts import ConnectorContext, ConnectorRequest
    from jason_runtime.autotask_procurement import _PreparedAutotaskProcurement
    from orchestrator.connector_invoker import ProviderPreparedExecution

    monkeypatch.setenv("JASON_AUTOTASK_MUTATION_ENABLED", "true")
    monkeypatch.setenv("JASON_AUTOTASK_CATALOG_AUTH_MODE", "jason_managed")

    class Transport(NativeReadTransport):
        def request(self, **kwargs):
            if kwargs["method"] == "POST":
                assert kwargs["json"] == {"serviceBundleID": 1, "serviceID": 129}
                self.calls.append(kwargs)
                self.rows.append({"id": 55, "serviceBundleID": 1, "serviceID": 129})
                return {"itemId": 55}
            if kwargs["url"].endswith("/ServiceBundleServices/55"):
                self.calls.append(kwargs)
                return {"item": {"id": 55, "serviceBundleID": 1, "serviceID": 129}}
            return super().request(**kwargs)

    class Audit:
        def record(self, *args, **kwargs):
            pass

    obj, _ = connector_with()
    obj._transport = Transport()
    obj._audit = Audit()
    payload = {"serviceBundleID": 1, "serviceID": 129}
    prepared = PreparedRequest(
        method="POST",
        url="https://example.invalid/ATServicesRest/V1.0/ServiceBundleServices",
        headers={"UserName": "jason-service-identity"},
        json=payload,
        timeout_seconds=10,
        audit_operation="/V1.0/ServiceBundleServices",
    )
    before = obj._membership_preflight(prepared, payload, CREATE)
    request = ConnectorRequest(
        context=ConnectorContext(
            correlation_id="test-create-membership",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability=CREATE,
            mode="execute",
        ),
        arguments={"payload": payload},
    )
    opaque = _PreparedAutotaskProcurement(
        request=request, entity="ServiceBundleServices",
        resource_id=None, prepared=prepared,
    )
    execution = ProviderPreparedExecution(
        provider_capability=CREATE,
        action_method="POST",
        resource_type="autotask_ServiceBundleServices",
        resource_identifier=None,
        normalized_path="/V1.0/ServiceBundleServices",
        payload=payload,
        parameters={
            "entity": "ServiceBundleServices",
            "operation": CREATE,
            "execution_auth_mode": "jason_managed",
            "execution_account": "jason-service-identity",
            "impersonation_resource_id": "",
            "membership_before": before,
        },
        opaque=opaque,
    )
    result = obj.execute_governed_execution(execution)
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert result.data["jasonVerification"]["resourceId"] == 55
    assert len(obj._transport.rows) == 3
    assert sum(c["method"] == "POST" for c in obj._transport.calls) == 1

def test_membership_write_requires_jason_service_identity_before_secret_lookup(monkeypatch):
    from connectors.core.contracts import ConnectorContext, ConnectorRequest

    monkeypatch.setenv("JASON_AUTOTASK_MUTATION_ENABLED", "true")
    monkeypatch.delenv("JASON_AUTOTASK_CATALOG_AUTH_MODE", raising=False)
    obj, _ = connector_with()

    class NeverResolveSecret:
        def resolve(self, *args, **kwargs):
            raise AssertionError("Must fail before secret lookup")
    obj._secrets = NeverResolveSecret()
    request = ConnectorRequest(
        context=ConnectorContext(
            correlation_id="test-no-impersonation",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability=CREATE,
            mode="execute",
        ),
        arguments={"payload": {"serviceBundleID": 1, "serviceID": 129}},
    )
    with pytest.raises(PermissionError, match="SERVICE_IDENTITY_REQUIRED"):
        obj.prepare_governed_execution(request)
    assert obj._transport.calls == []
