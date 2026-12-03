from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from connectors.autotask.impersonating_connector import (
    AUTOTASK_AUTH_MODE_JASON_MANAGED,
    AUTOTASK_REQUESTER_AUTH_MODE_ENV,
)
from connectors.autotask.mutation_connector import (
    AUTOTASK_MUTATION_ENABLED_ENV,
)
from connectors.core.contracts import (
    ConnectorContext,
    ConnectorRequest,
)
from jason_runtime.autotask_ticket_update import (
    AUTOTASK_TICKET_UPDATE_AUTONOMY_RESOURCE_ID_ENV,
    AUTOTASK_TICKET_UPDATE_PROFILE,
    AUTOTASK_TICKET_UPDATE_PROFILE_ENV,
    AUTOTASK_TICKET_UPDATE_PROVIDER,
    SAFE_TICKET_UPDATE_FIELDS,
    AutotaskTicketUpdateConnector,
    AutotaskTicketUpdateVerificationError,
    configured_autotask_ticket_update_autonomy_resource_id,
    register_autotask_ticket_update_runtime_foundation,
)
from kernel.capabilities import (
    CapabilityLifecycle,
    CapabilityRegistryService,
    InMemoryCapabilityRegistry,
)
from kernel.execution_providers import (
    ExecutionProviderRegistryService,
    InMemoryExecutionProviderRegistry,
    ProviderApproval,
    ProviderHealth,
    ProviderLifecycle,
)
from orchestrator.provider_mutation_capability_catalog import (
    SERVICE_TICKET_UPDATE,
)


def registries():
    return (
        CapabilityRegistryService(
            registry=InMemoryCapabilityRegistry()
        ),
        ExecutionProviderRegistryService(
            registry=InMemoryExecutionProviderRegistry()
        ),
    )


def test_ticket_update_is_dormant_by_default(monkeypatch):
    monkeypatch.delenv(
        AUTOTASK_TICKET_UPDATE_PROFILE_ENV,
        raising=False,
    )
    monkeypatch.delenv(
        AUTOTASK_MUTATION_ENABLED_ENV,
        raising=False,
    )
    monkeypatch.delenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        raising=False,
    )

    capabilities, providers = registries()

    state = register_autotask_ticket_update_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=datetime.now(timezone.utc),
    )

    assert state.enabled is False

    capability = capabilities.get(
        capability_name=SERVICE_TICKET_UPDATE,
        version="1.0",
    )

    provider = providers.get(
        AUTOTASK_TICKET_UPDATE_PROVIDER
    )

    assert (
        capability.lifecycle_status
        is CapabilityLifecycle.BUILDING
    )

    assert (
        provider.lifecycle_status
        is ProviderLifecycle.PLANNED
    )


def test_exact_profile_activates_generic_ticket_update(monkeypatch):
    monkeypatch.setenv(
        AUTOTASK_TICKET_UPDATE_PROFILE_ENV,
        AUTOTASK_TICKET_UPDATE_PROFILE,
    )
    monkeypatch.setenv(
        AUTOTASK_MUTATION_ENABLED_ENV,
        "true",
    )
    monkeypatch.setenv(
        AUTOTASK_REQUESTER_AUTH_MODE_ENV,
        AUTOTASK_AUTH_MODE_JASON_MANAGED,
    )

    capabilities, providers = registries()

    state = register_autotask_ticket_update_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=datetime.now(timezone.utc),
    )

    assert state.enabled is True
    assert state.capability_names == (
        SERVICE_TICKET_UPDATE,
    )

    capability = capabilities.get_current(
        capability_name=SERVICE_TICKET_UPDATE
    )

    provider = providers.get(
        AUTOTASK_TICKET_UPDATE_PROVIDER
    )

    assert (
        capability.lifecycle_status
        is CapabilityLifecycle.ACTIVE
    )

    assert capability.approval.required is True
    assert capability.maximum_attempts == 1
    assert capability.idempotency_key_required is True

    assert (
        capability.metadata["mcp_action_enabled"]
        == "true"
    )

    assert (
        set(
            capability.metadata[
                "safe_update_fields"
            ].split(",")
        )
        == SAFE_TICKET_UPDATE_FIELDS
    )

    assert (
        provider.lifecycle_status
        is ProviderLifecycle.AVAILABLE
    )

    assert (
        provider.health_status
        is ProviderHealth.HEALTHY
    )

    assert (
        provider.approval_status
        is ProviderApproval.APPROVED
    )


def request(payload):
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-test",
            principal_id="person-al",
            organization_id="aot",
            client_id=None,
            capability="autotask.ticket.update",
            mode="execute",
        ),
        arguments={
            "payload": payload,
        },
    )


def test_ticket_update_payload_allows_only_safe_fields():
    payload = AutotaskTicketUpdateConnector.validated_payload(
        request(
            {
                "id": 12345,
                "status": 1,
                "priority": 2,
                "queueID": 3,
                "assignedResourceID": 4,
                "dueDateTime": "2026-09-16T17:00:00Z",
            }
        )
    )

    assert payload["id"] == 12345
    assert set(payload) == {
        "id",
        "status",
        "priority",
        "queueID",
        "assignedResourceID",
        "dueDateTime",
    }
    assert set(payload) - {"id"} <= SAFE_TICKET_UPDATE_FIELDS




def test_ticket_update_payload_accepts_work_lifecycle_fields():
    payload = AutotaskTicketUpdateConnector.validated_payload(
        request(
            {
                "id": 12345,
                "configurationItemID": 1120,
                "contactID": 30684489,
                "billingCodeID": 29682801,
                "issueType": 10,
                "subIssueType": 104,
                "ticketType": 1,
            }
        )
    )

    assert payload == {
        "id": 12345,
        "configurationItemID": 1120,
        "contactID": 30684489,
        "billingCodeID": 29682801,
        "issueType": 10,
        "subIssueType": 104,
        "ticketType": 1,
    }


def test_ticket_picklist_label_resolution_honors_parent_value():
    fields_payload = {
        "fields": [
            {
                "name": "issueType",
                "picklistValues": [
                    {"value": "10", "label": "Hardware", "isActive": True},
                ],
            },
            {
                "name": "subIssueType",
                "picklistValues": [
                    {
                        "value": "104",
                        "label": "Workstation",
                        "parentValue": "10",
                        "isActive": True,
                    },
                    {
                        "value": "999",
                        "label": "Workstation",
                        "parentValue": "11",
                        "isActive": True,
                    },
                ],
            },
        ]
    }

    assert (
        AutotaskTicketUpdateConnector._picklist_value_for_label(
            fields_payload=fields_payload,
            field_name="issueType",
            label="Hardware",
        )
        == 10
    )
    assert (
        AutotaskTicketUpdateConnector._picklist_value_for_label(
            fields_payload=fields_payload,
            field_name="subIssueType",
            label="Workstation",
            parent_value=10,
        )
        == 104
    )


def test_symbolic_label_detection_keeps_numeric_strings_numeric():
    assert AutotaskTicketUpdateConnector._label_requires_resolution("Jason") is True
    assert AutotaskTicketUpdateConnector._label_requires_resolution("29682833") is False
    assert AutotaskTicketUpdateConnector._label_requires_resolution(29682833) is False


@pytest.mark.parametrize(
    "payload",
    [
        {"id": 12345},
        {"id": 12345, "title": "not allowed"},
        {"id": 0, "status": 1},
        {"id": 12345, "status": 0},
    ],
)
def test_ticket_update_payload_fails_closed(payload):
    with pytest.raises(
        (ValueError, PermissionError)
    ):
        AutotaskTicketUpdateConnector.validated_payload(
            request(payload)
        )


def test_ticket_update_readback_verifies_every_requested_field():
    expected = {
        "id": 12345,
        "status": 1,
        "priority": 2,
        "queueID": 3,
    }

    observed = {
        "id": 12345,
        "status": 1,
        "priority": 2,
        "queueID": 3,
        "title": "unchanged",
    }

    AutotaskTicketUpdateConnector._verify(
        expected=expected,
        observed=observed,
    )


def test_ticket_update_readback_rejects_mismatch():
    with pytest.raises(Exception):
        AutotaskTicketUpdateConnector._verify(
            expected={
                "id": 12345,
                "status": 1,
            },
            observed={
                "id": 12345,
                "status": 2,
            },
        )


def test_governed_plan_resolves_symbolic_queue_and_status_before_authorization(monkeypatch):
    from connectors.core.connector_base import PreparedRequest
    from connectors.autotask.mutation_connector import AutotaskMutationConnector

    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV, "true")

    class Secrets:
        def resolve(self, logical_secret, context):
            return {"username": "u", "integration_code": "i", "secret": "s"}

    class Transport:
        def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
            if url.endswith("/Tickets/entityInformation/fields"):
                return {
                    "fields": [
                        {"name": "queueID", "picklistValues": [
                            {"value": "29682837", "label": "Jason", "isActive": True}
                        ]},
                        {"name": "status", "picklistValues": [
                            {"value": "8", "label": "In Progress", "isActive": True}
                        ]},
                    ]
                }
            raise AssertionError(f"unexpected planning transport request: {method} {url}")

    class Audit:
        def record(self, *args, **kwargs):
            pass

    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(), transport=Transport(), audit=Audit(), bindings=None
    )
    resolution_prepared = PreparedRequest(
        method="PATCH",
        url="https://zone.example/atservicesrest/V1.0/Tickets",
        headers={},
        params=None,
        json=None,
        audit_operation="/V1.0/Tickets",
    )
    monkeypatch.setattr(
        connector,
        "_provider_resolution_context",
        lambda request: (resolution_prepared, {"ImpersonationResourceId": "1"}),
    )
    monkeypatch.setattr(
        AutotaskMutationConnector,
        "prepare_request",
        lambda self, request, credentials: PreparedRequest(
            method="PATCH",
            url="https://dynamic-zone.example/atservicesrest/V1.0/Tickets",
            headers={"Authorization": "not-fingerprinted"},
            params=None,
            json=dict(request.arguments["payload"]),
            audit_operation="/V1.0/Tickets",
        ),
    )

    prepared = connector.prepare_governed_execution(
        request({"id": 12345, "queueID": "Jason", "status": "In Progress"})
    )

    assert prepared.payload == {"id": 12345, "queueID": 29682837, "status": 8}
    assert prepared.symbolic_resolutions == {
        "queueID": {"symbolic": "Jason", "resolved": 29682837},
        "status": {"symbolic": "In Progress", "resolved": 8},
    }
    assert prepared.resource_type == "service_ticket"
    assert prepared.resource_identifier == "12345"
    assert prepared.action_method == "PATCH"
    assert prepared.normalized_path == "/V1.0/Tickets"
    assert "Authorization" not in prepared.payload
    assert "dynamic-zone.example" not in prepared.normalized_path


def test_symbolic_completion_resolution_fails_closed_when_ambiguous(monkeypatch):
    from connectors.core.connector_base import PreparedRequest

    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV, "true")

    class Secrets:
        def resolve(self, logical_secret, context):
            return {"username": "u", "integration_code": "i", "secret": "s"}

    class Transport:
        def request(self, **kwargs):
            return {"fields": [{"name": "status", "picklistValues": [
                {"value": "5", "label": "Complete", "isActive": True},
                {"value": "6", "label": "Complete", "isActive": True},
            ]}]}

    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(), transport=Transport(), audit=SimpleNamespace(record=lambda *a, **k: None), bindings=None
    )
    monkeypatch.setattr(
        connector, "_provider_resolution_context",
        lambda request: (PreparedRequest(method="PATCH", url="https://zone.example/atservicesrest/V1.0/Tickets", headers={}, params=None, json=None, audit_operation="/V1.0/Tickets"), {}),
    )
    with pytest.raises(ValueError, match="PICKLIST_LABEL_NOT_UNIQUE"):
        connector.prepare_governed_execution(request({"id": 12345, "status": "Complete"}))


def test_completion_plan_is_stable_single_write_and_readback_verified(monkeypatch):
    from connectors.core.connector_base import PreparedRequest
    from connectors.autotask.mutation_connector import AutotaskMutationConnector
    from orchestrator.execution_plan import ExecutionPlan

    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV, "true")
    calls = []

    class Secrets:
        def resolve(self, logical_secret, context):
            return {"username": "u", "integration_code": "i", "secret": "s"}

    class Transport:
        def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30.0):
            calls.append((method, url, json))
            if url.endswith("/Tickets/entityInformation/fields"):
                return {"fields": [{"name": "status", "picklistValues": [
                    {"value": "5", "label": "Complete", "isActive": True}
                ]}]}
            if method == "PATCH":
                return {"id": 12345, "status": 5}
            raise AssertionError((method, url))

    attention = []
    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(), transport=Transport(), audit=SimpleNamespace(record=lambda *a, **k: None), bindings=None,
        ticket_attention=lambda **event: attention.append(event),
    )

    base = PreparedRequest(
        method="PATCH", url="https://zone.example/atservicesrest/V1.0/Tickets",
        headers={}, params=None, json=None, audit_operation="/V1.0/Tickets",
    )
    monkeypatch.setattr(connector, "_provider_resolution_context", lambda request: (base, {}))
    monkeypatch.setattr(
        AutotaskMutationConnector, "prepare_request",
        lambda self, req, credentials: PreparedRequest(
            method="PATCH", url="https://dynamic-zone.example/atservicesrest/V1.0/Tickets",
            headers={}, params=None, json=dict(req.arguments["payload"]), audit_operation="/V1.0/Tickets",
        ),
    )
    monkeypatch.setattr(connector, "_readback", lambda **kwargs: {"id": 12345, "status": 5})

    first = connector.prepare_governed_execution(request({"id": 12345, "status": "Complete"}))
    second = connector.prepare_governed_execution(request({"id": 12345, "status": "Complete"}))
    def plan(prepared):
        return ExecutionPlan(
            principal_id="person-al", organization_id="aot", client_id=None,
            canonical_capability="service.ticket.update", selected_provider_id=AUTOTASK_TICKET_UPDATE_PROVIDER,
            provider_capability=prepared.provider_capability, action_method=prepared.action_method,
            resource_type=prepared.resource_type, resource_identifier=prepared.resource_identifier,
            normalized_path=prepared.normalized_path, normalized_payload=prepared.payload,
            material_parameters=prepared.parameters, symbolic_resolutions=prepared.symbolic_resolutions,
        )

    assert plan(first).fingerprint == plan(second).fingerprint
    assert second.payload == {"id": 12345, "status": 5}
    assert second.symbolic_resolutions == {"status": {"symbolic": "Complete", "resolved": 5}}

    result = connector.execute_governed_execution(second)
    patch_calls = [item for item in calls if item[0] == "PATCH"]
    assert len(patch_calls) == 1
    assert patch_calls[0][2] == {"id": 12345, "status": 5}
    assert result.data["jasonVerification"] == {
        "readbackVerified": True,
        "ticketId": 12345,
        "verifiedFields": ["status"],
    }
    assert attention == [{"event": "ticket_changed", "ticket_id": 12345}]


def test_ticket_update_resolution_is_bounded_and_verified(monkeypatch):
    from connectors.autotask.mutation_connector import AutotaskMutationConnector
    from connectors.core.connector_base import PreparedRequest

    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV, "true")
    calls = []

    class Secrets:
        def resolve(self, logical_name, context):
            return {
                "base_url": "https://zone.example",
                "username": "u",
                "secret": "s",
                "integration_code": "i",
            }

    class Transport:
        def request(self, *, method, url, headers, params=None, json=None, timeout_seconds=30):
            calls.append((method, url, json))
            if method == "PATCH":
                return {"id": 12345, "status": 5, "resolution": "Verified fixed."}
            raise AssertionError((method, url))

    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(),
        transport=Transport(),
        audit=SimpleNamespace(record=lambda *a, **k: None),
        bindings=None,
    )
    base = PreparedRequest(
        method="PATCH",
        url="https://zone.example/atservicesrest/V1.0/Tickets",
        headers={},
        params=None,
        json=None,
        audit_operation="/V1.0/Tickets",
    )
    monkeypatch.setattr(connector, "_provider_resolution_context", lambda request: (base, {}))
    monkeypatch.setattr(
        AutotaskMutationConnector,
        "prepare_request",
        lambda self, req, credentials: PreparedRequest(
            method="PATCH",
            url="https://dynamic-zone.example/atservicesrest/V1.0/Tickets",
            headers={},
            params=None,
            json=dict(req.arguments["payload"]),
            audit_operation="/V1.0/Tickets",
        ),
    )
    monkeypatch.setattr(
        connector,
        "_readback",
        lambda **kwargs: {
            "id": 12345,
            "status": 5,
            "resolution": "Verified fixed.",
        },
    )

    prepared = connector.prepare_governed_execution(
        request({"id": 12345, "status": 5, "resolution": " Verified fixed. "})
    )
    assert prepared.payload["resolution"] == "Verified fixed."
    result = connector.execute_governed_execution(prepared)
    assert len([call for call in calls if call[0] == "PATCH"]) == 1
    assert result.data["jasonVerification"]["verifiedFields"] == ["resolution", "status"]

    with pytest.raises(ValueError, match="must not exceed"):
        connector.validated_payload(
            request({"id": 12345, "resolution": "x" * 8001})
        )


def autonomy_request(payload):
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr-autonomy-test",
            principal_id="jason-autonomy-worker",
            organization_id="aot",
            client_id=None,
            capability="autotask.ticket.update",
            mode="execute",
        ),
        arguments={"payload": payload},
    )


def test_autonomy_resource_id_configuration_is_optional_and_validated(monkeypatch):
    monkeypatch.delenv(AUTOTASK_TICKET_UPDATE_AUTONOMY_RESOURCE_ID_ENV, raising=False)
    assert configured_autotask_ticket_update_autonomy_resource_id() is None

    monkeypatch.setenv(AUTOTASK_TICKET_UPDATE_AUTONOMY_RESOURCE_ID_ENV, "29682930")
    assert configured_autotask_ticket_update_autonomy_resource_id() == 29682930

    monkeypatch.setenv(AUTOTASK_TICKET_UPDATE_AUTONOMY_RESOURCE_ID_ENV, "not-an-id")
    with pytest.raises(RuntimeError, match="AUTOTASK_TICKET_UPDATE_AUTONOMY_RESOURCE_ID_INVALID"):
        configured_autotask_ticket_update_autonomy_resource_id()


def test_autonomy_ticket_update_uses_api_user_without_impersonation(monkeypatch):
    from connectors.autotask.connector import AutotaskConnector
    from connectors.core.connector_base import PreparedRequest

    class Secrets:
        def resolve(self, logical_secret, context):
            return {"username": "u", "integration_code": "i", "secret": "s"}

    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(),
        transport=SimpleNamespace(),
        audit=SimpleNamespace(record=lambda *a, **k: None),
        bindings=None,
        autonomy_api_resource_id=29682930,
    )
    monkeypatch.setattr(
        AutotaskConnector,
        "prepare_request",
        lambda self, req, credentials: PreparedRequest(
            method="PATCH",
            url="https://zone.example/atservicesrest/V1.0/Tickets",
            headers={
                "Authorization": "secret",
                "ImpersonationResourceId": "SHOULD-BE-REMOVED",
            },
            params=None,
            json=dict(req.arguments["payload"]),
            audit_operation="/V1.0/Tickets",
        ),
    )
    preflights = []
    monkeypatch.setattr(
        connector,
        "_preflight_requester_access",
        lambda **kwargs: preflights.append(kwargs),
    )

    _, headers = connector._provider_resolution_context(
        autonomy_request({"id": 12345, "status": "In Progress"})
    )

    assert "ImpersonationResourceId" not in headers
    assert len(preflights) == 1
    assert preflights[0]["operation"] == "autotask.ticket.update"


def test_autonomy_ticket_update_readback_uses_api_user_without_impersonation(monkeypatch):
    from connectors.autotask.connector import AutotaskConnector
    from connectors.core.connector_base import PreparedRequest

    seen_headers = []

    class Secrets:
        def resolve(self, logical_secret, context):
            return {"username": "u", "integration_code": "i", "secret": "s"}

    class Transport:
        def request(
            self,
            *,
            method,
            url,
            headers,
            params=None,
            json=None,
            timeout_seconds=30.0,
        ):
            seen_headers.append(dict(headers))
            return {"item": {"id": 12345, "status": 5}}

    connector = AutotaskTicketUpdateConnector(
        secrets=Secrets(),
        transport=Transport(),
        audit=SimpleNamespace(record=lambda *a, **k: None),
        bindings=None,
        autonomy_api_resource_id=29682930,
    )
    monkeypatch.setattr(
        AutotaskConnector,
        "prepare_request",
        lambda self, req, credentials: PreparedRequest(
            method="GET",
            url="https://zone.example/atservicesrest/V1.0/Tickets/12345",
            headers={
                "Authorization": "secret",
                "ImpersonationResourceId": "SHOULD-BE-REMOVED",
            },
            params=None,
            json=None,
            audit_operation="/V1.0/Tickets/12345",
        ),
    )

    observed = connector._readback(
        request=autonomy_request({"id": 12345, "status": 5}),
        ticket_id=12345,
    )

    assert observed == {"id": 12345, "status": 5}
    assert len(seen_headers) == 1
    assert "ImpersonationResourceId" not in seen_headers[0]

@pytest.mark.parametrize('observed,invalid,expected_calls',[
    ({'id':12345,'companyID':1158,'status':5,'resolution':'before'},False,1),
    ({'id':12345,'companyID':999,'status':5,'resolution':'before'},False,0),
    ({'id':12345,'companyID':1158,'status':1,'resolution':'before'},False,0),
    ({'id':12345,'companyID':1158,'status':5,'resolution':'concurrent change'},False,0),
    ({'id':12345,'companyID':1158,'status':5,'resolution':'before'},True,0),
])
def test_reviewed_expected_before_blocks_stale_or_foreign_ticket_before_write(monkeypatch,observed,invalid,expected_calls):
    from connectors.core.connector_base import PreparedRequest
    from dataclasses import replace
    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV,'true')
    calls=[]
    connector=AutotaskTicketUpdateConnector(secrets=SimpleNamespace(resolve=lambda *a:{}),
        transport=SimpleNamespace(request=lambda **kw:(calls.append(kw) or {'id':12345})),
        audit=SimpleNamespace(record=lambda *a,**k:None),bindings=None)
    payload={'id':12345,'resolution':'after'}
    before={'id':12345,'companyID':1158,'status':5,'resolution':'before'}
    if invalid: before['id']=999
    req=replace(request(payload),arguments={'payload':payload,'expected_before':before})
    prepared=PreparedRequest(method='PATCH',url='https://zone.example/atservicesrest/V1.0/Tickets',headers={},params=None,json=payload,audit_operation='/V1.0/Tickets')
    monkeypatch.setattr(connector,'_resolve_symbolic_payload',lambda r:payload)
    monkeypatch.setattr(connector,'prepare_request',lambda *a:prepared)
    values=iter([observed,{'id':12345,'companyID':1158,'resolution':'after'}]); monkeypatch.setattr(connector,'_readback',lambda **kw:next(values))
    plan=connector.prepare_governed_execution(req)
    if expected_calls:
        result=connector.execute_governed_execution(plan)
        assert result.data['jasonVerification']['readbackVerified'] is True
        assert calls[0]['json']==payload
    else:
        with pytest.raises((ValueError,AutotaskTicketUpdateVerificationError)):
            connector.execute_governed_execution(plan)
    assert len(calls)==expected_calls


def test_expected_before_cannot_use_unprepared_legacy_execution(monkeypatch):
    from dataclasses import replace
    connector=AutotaskTicketUpdateConnector(secrets=None,transport=None,audit=None,bindings=None)
    payload={'id':12345,'resolution':'after'}
    monkeypatch.setattr(connector,'_resolve_symbolic_payload',lambda r:payload)
    with pytest.raises(PermissionError,match='REQUIRES_GOVERNED_PLAN'):
        connector.execute(replace(request(payload),arguments={'payload':payload,'expected_before':{'id':12345,'resolution':'before'}}))


def company_bound_completion_connector(monkeypatch, *, before_company, after_company):
    from dataclasses import replace
    from connectors.core.connector_base import PreparedRequest

    monkeypatch.setenv(AUTOTASK_MUTATION_ENABLED_ENV, "true")
    calls, audit_events, attention = [], [], []
    # The PATCH response is deliberately not the company proof: only the two
    # independently read ticket states may establish the reviewed boundary.
    def transport(**kwargs):
        calls.append(kwargs)
        return {"id": 12345, "status": 5, "companyID": 999}
    connector = AutotaskTicketUpdateConnector(
        secrets=SimpleNamespace(resolve=lambda *args: {}),
        transport=SimpleNamespace(request=transport),
        audit=SimpleNamespace(record=lambda event, *args, **kwargs: audit_events.append(event)),
        bindings=None, ticket_attention=lambda **event: attention.append(event))
    payload = {"id": 12345, "status": 5}
    reviewed = replace(request(payload), arguments={"payload": payload,
        "expected_before": {"id": 12345, "companyID": 1158}})
    prepared = PreparedRequest(method="PATCH", url="https://zone.example/atservicesrest/V1.0/Tickets",
        headers={}, params=None, json=payload, audit_operation="/V1.0/Tickets")
    monkeypatch.setattr(connector, "_resolve_symbolic_payload", lambda _: payload)
    monkeypatch.setattr(connector, "prepare_request", lambda *args: prepared)
    reads = iter([{"id": 12345, "status": 1, "companyID": before_company},
                  {"id": 12345, "status": 5, "companyID": after_company}])
    monkeypatch.setattr(connector, "_readback", lambda **kwargs: next(reads))
    return connector, connector.prepare_governed_execution(reviewed), calls, audit_events, attention


def test_ticket_completion_company_pin_blocks_foreign_ticket_before_patch(monkeypatch):
    connector, prepared, calls, audit_events, attention = company_bound_completion_connector(
        monkeypatch, before_company=999, after_company=1158)
    with pytest.raises(AutotaskTicketUpdateVerificationError):
        connector.execute_governed_execution(prepared)
    assert not calls and not attention
    assert "connector.mutation.verified" not in audit_events


def test_ticket_completion_company_drift_after_patch_has_no_verified_result(monkeypatch):
    connector, prepared, calls, audit_events, attention = company_bound_completion_connector(
        monkeypatch, before_company=1158, after_company=999)
    with pytest.raises(AutotaskTicketUpdateVerificationError):
        connector.execute_governed_execution(prepared)
    assert len(calls) == 1 and calls[0]["method"] == "PATCH"
    assert "connector.mutation.verification_failed" in audit_events
    assert "connector.mutation.verified" not in audit_events and not attention


def test_ticket_completion_company_proof_comes_from_independent_readback(monkeypatch):
    connector, prepared, calls, audit_events, attention = company_bound_completion_connector(
        monkeypatch, before_company=1158, after_company=1158)
    result = connector.execute_governed_execution(prepared)
    assert len(calls) == 1 and calls[0]["json"] == {"id": 12345, "status": 5}
    assert "expected_before" not in calls[0]["json"]
    assert result.data["jasonVerification"] == {"readbackVerified": True, "ticketId": 12345,
                                               "verifiedFields": ["status"], "companyId": 1158}
    assert "connector.mutation.verified" in audit_events
    assert attention == [{"event": "ticket_changed", "ticket_id": 12345}]
