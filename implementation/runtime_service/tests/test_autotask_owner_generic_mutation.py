"""Provider-free generic Owner write acceptance: no production API use."""
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from connectors.autotask.dynamic_schema_mutation import (
    compile_generic_mutation,
    validate_live_generic_mutation,
    udf_values_match,
)
from connectors.core.contracts import (
    ConnectorContext, ConnectorRequest, ConnectorTransportError,
)
from jason_runtime.autotask_procurement import (
    AutotaskReadbackPending,
    AUTOTASK_PROCUREMENT_PROFILE_ENV,
    OWNER_GENERIC_CAPABILITY, OWNER_GENERIC_PROFILE_ENV,
    OWNER_GENERIC_PROFILE, OWNER_GENERIC_PROVIDER_OPERATION,
    AutotaskProductionProcurementConnector,
    register_autotask_procurement_runtime_foundation,
)
from kernel.capabilities import (
    CapabilityRegistryService, InMemoryCapabilityRegistry, CapabilityLifecycle,
)
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry


FIELDS = {"fields": [
    {"name": "id", "isReadOnly": True, "isRequired": True},
    {"name": "name", "isReadOnly": False},
    # Provider metadata explicitly permits required/read-only fields on POST.
    {"name": "parentID", "isReadOnly": True, "isRequired": True},
]}
INFO = {"info": {
    "name": "NewWidget", "canCreate": True, "canUpdate": True,
    "canQuery": True, "canDelete": True,
    "userAccessForCreate": "All", "userAccessForUpdate": "All",
    "userAccessForDelete": "All", "userAccessForQuery": "All",
}}


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "autotask.write"
        return {
            "username": "jason-service@example.invalid",
            "secret": "transient-not-in-plan",
            "integration_code": "test-code",
        }


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event_type, context, details):
        self.events.append((event_type, details))


class Transport:
    def __init__(self, *, info=None, fields=None):
        self.info = INFO if info is None else info
        self.fields = FIELDS if fields is None else fields
        self.calls = []
        self.items = {77: {"id": 77, "name": "Before", "parentID": 1}}
        self.next_id = 123

    def request(self, **kw):
        self.calls.append(kw)
        url = kw["url"]
        method = kw["method"]
        if url.endswith("/zoneInformation"):
            return {"url": "https://example.invalid/atservicesrest/"}
        if url.endswith("/entityInformation"):
            return self.info
        if url.endswith("/entityInformation/fields"):
            return self.fields
        if url.endswith("/entityInformation/userDefinedFields"):
            return {"fields": [
                {"name": "Business_Hours", "isReadOnly": False},
                {"name": "Special Instructions", "isReadOnly": False},
            ]}
        if "/V1.0/NewWidgets/" in url and method == "GET":
            item_id = int(url.rsplit("/", 1)[-1])
            if item_id not in self.items:
                raise ConnectorTransportError("not found", status_code=404)
            return {"item": dict(self.items[item_id])}
        if url.endswith("/V1.0/NewWidgets") and method == "POST":
            self.items[self.next_id] = {"id": self.next_id, **kw["json"]}
            return {"itemId": self.next_id}
        if url.endswith("/V1.0/NewWidgets") and method in {"PATCH", "PUT"}:
            item_id = kw["json"]["id"]
            if method == "PUT":
                for field in self.fields["fields"]:
                    if not field.get("isReadOnly"):
                        self.items[item_id][field["name"]] = kw["json"].get(field["name"])
            else:
                self.items[item_id].update(kw["json"])
            return {"itemId": item_id}
        if "/V1.0/NewWidgets/" in url and method == "DELETE":
            del self.items[int(url.rsplit("/", 1)[-1])]
            return {}
        raise AssertionError((method, url))


@pytest.fixture(autouse=True)
def activation(monkeypatch):
    monkeypatch.setenv(AUTOTASK_PROCUREMENT_PROFILE_ENV, "owner-procurement-v1")
    monkeypatch.setenv("JASON_AUTOTASK_MUTATION_ENABLED", "true")
    monkeypatch.setenv(OWNER_GENERIC_PROFILE_ENV, OWNER_GENERIC_PROFILE)


def request(operation, payload=None, **additional):
    args = {"entity": "NewWidgets", "operation": operation, **additional}
    if payload is not None:
        args["payload"] = payload
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="synthetic",
            principal_id="owner-entra-bound",
            organization_id="aot", client_id=None,
            capability=OWNER_GENERIC_PROVIDER_OPERATION, mode="execute",
        ),
        arguments=args,
    )


def connector(transport=None):
    return AutotaskProductionProcurementConnector(
        secrets=Secrets(), transport=transport or Transport(), audit=Audit(), bindings=None
    )


def test_one_generic_compiler_handles_unlisted_provider_entity_and_all_standard_write_verbs():
    assert compile_generic_mutation({
        "entity": "NewWidgets", "operation": "create", "payload": {"name": "Test"},
    }) == ("POST", "/V1.0/NewWidgets", None, {"name": "Test"})
    assert compile_generic_mutation({
        "entity": "NewWidgets", "operation": "update", "payload": {"id": 77, "name": "After"},
    })[0:2] == ("PATCH", "/V1.0/NewWidgets")
    assert compile_generic_mutation({
        "entity": "NewWidgets", "operation": "replace", "payload": {"id": 77, "name": "After"},
    })[0] == "PUT"
    assert compile_generic_mutation({
        "entity": "NewWidgets", "operation": "delete", "resource_id": 77,
    }) == ("DELETE", "/V1.0/NewWidgets/77", None, None)


@pytest.mark.parametrize("args", [
    {"entity": "NewWidgets/../../Tickets", "operation": "delete", "resource_id": 77},
    {"entity": "NewWidgets", "operation": "delete", "resource_id": True},
    {"entity": "NewWidgets", "operation": "delete", "resource_id": 77, "payload": {}},
    {"entity": "NewWidgets", "operation": "update", "payload": {"name": "x"}},
    {"entity": "NewWidgets", "operation": "create", "payload": {"id": 77, "name": "x"}},
    {"entity": "NewWidgets", "operation": "patch", "payload": {"name": "x"}},
    {"entity": "NewWidgets", "operation": "create", "payload": {"name": "x"}, "url": "/Tickets"},
])
def test_no_raw_path_or_invalid_target_or_unbound_operation(args):
    with pytest.raises(ValueError):
        compile_generic_mutation(args)


def test_provider_schema_allows_required_readonly_field_on_create_but_not_update():
    assert "parentID" in validate_live_generic_mutation(
        entity="NewWidgets", operation="create", payload={"name": "x", "parentID": 1},
        entity_metadata=INFO, field_metadata=FIELDS,
    )
    with pytest.raises(PermissionError, match="READONLY"):
        validate_live_generic_mutation(
            entity="NewWidgets", operation="update", payload={"id": 77, "parentID": 2},
            entity_metadata=INFO, field_metadata=FIELDS,
        )


def test_new_entity_create_then_update_then_delete_provider_readback():
    transport = Transport()
    c = connector(transport)
    created = c.execute_governed_execution(c.prepare_governed_execution(
        request("create", {"name": "New", "parentID": 1})
    ))
    assert created.data["jasonVerification"]["readbackVerified"] is True
    assert created.data["jasonVerification"]["resourceId"] == 123
    assert not any(
        "ImpersonationResourceId" in call.get("headers", {}) for call in transport.calls
    )
    assert all(
        call["headers"]["UserName"] == "jason-service@example.invalid"
        for call in transport.calls if call["method"] != "GET"
    )
    prepared = c.prepare_governed_execution(request("update", {"id": 123, "name": "Renamed"}))
    assert prepared.parameters["operation"] == "update"
    assert prepared.resource_identifier == "123"
    updated = c.execute_governed_execution(prepared)
    assert updated.data["jasonVerification"]["readbackVerified"] is True
    assert updated.data["jasonVerification"]["providerAccepted"] is True
    assert transport.items[123]["name"] == "Renamed"
    deleted = c.execute_governed_execution(c.prepare_governed_execution(
        request("delete", resource_id=123)
    ))
    assert deleted.data["jasonVerification"]["readbackVerified"] is True
    assert 123 not in transport.items
    assert [x[0] for x in c._audit.events].count("connector.mutation.completed") == 3


def test_no_provider_write_on_permission_denial():
    transport = Transport(info={"info": {**INFO["info"], "userAccessForCreate": "None"}})
    c = connector(transport)
    with pytest.raises(PermissionError, match="ACCESS_DENIED"):
        c.prepare_governed_execution(request("create", {"name": "N"}))
    assert all(call["method"] == "GET" for call in transport.calls)


def test_no_provider_write_on_unsupported_operation_or_missing_schema_field():
    for info, fields, expected in [
        ({"info": {**INFO["info"], "canDelete": False}}, FIELDS, "UNSUPPORTED"),
        (INFO, {"fields": FIELDS["fields"][:-1]}, "NOT_IN_LIVE_SCHEMA"),
    ]:
        transport = Transport(info=info, fields=fields)
        c = connector(transport)
        call = request("delete", resource_id=77) if expected == "UNSUPPORTED" else (
            request("create", {"name": "N", "parentID": 1})
        )
        with pytest.raises(PermissionError, match=expected):
            c.prepare_governed_execution(call)
        assert all(x["method"] == "GET" for x in transport.calls)


def test_plan_tampering_stops_before_mutation():
    transport = Transport()
    c = connector(transport)
    planned = c.prepare_governed_execution(request("update", {"id": 77, "name": "After"}))
    with pytest.raises(PermissionError, match="PLAN_DRIFT"):
        c.execute_governed_execution(replace(
            planned, parameters={**planned.parameters, "operation": "delete"}
        ))
    assert transport.items[77]["name"] == "Before"
    assert all(x["method"] == "GET" for x in transport.calls)


def test_internal_worker_cannot_claim_generic_owner_access():
    c = connector()
    original = request("create", {"name": "New"})
    req = replace(original, context=replace(original.context, principal_id="jason-procurement-worker"))
    with pytest.raises(PermissionError, match="HUMAN_AUTHORITY"):
        c.prepare_governed_execution(req)


def test_activation_requires_explicit_generic_profile_and_is_dormant_by_default(monkeypatch):
    monkeypatch.delenv(OWNER_GENERIC_PROFILE_ENV)
    c = connector()
    with pytest.raises(PermissionError, match="NOT_ACTIVATED"):
        c.prepare_governed_execution(request("create", {"name": "New"}))
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    state = register_autotask_procurement_runtime_foundation(
        capabilities=capabilities, providers=providers, now=datetime.now(timezone.utc)
    )
    assert OWNER_GENERIC_CAPABILITY not in state.capability_names
    assert capabilities.get(
        capability_name=OWNER_GENERIC_CAPABILITY, version="1.0"
    ).lifecycle_status is CapabilityLifecycle.BUILDING
    monkeypatch.setenv(OWNER_GENERIC_PROFILE_ENV, OWNER_GENERIC_PROFILE)
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    state = register_autotask_procurement_runtime_foundation(
        capabilities=capabilities, providers=providers, now=datetime.now(timezone.utc)
    )
    assert OWNER_GENERIC_CAPABILITY in state.capability_names
    definition = capabilities.get(capability_name=OWNER_GENERIC_CAPABILITY, version="1.0")
    assert definition.lifecycle_status is CapabilityLifecycle.ACTIVE
    assert definition.approval.required is True
    assert "owner" in definition.approval.approver_classes


def test_provider_revocation_after_plan_prevents_effect():
    transport = Transport()
    c = connector(transport)
    planned = c.prepare_governed_execution(request("update", {"id": 77, "name": "No"}))
    transport.info = {"info": {**INFO["info"], "userAccessForUpdate": "None"}}
    with pytest.raises(PermissionError, match="ACCESS_DENIED"):
        c.execute_governed_execution(planned)
    assert transport.items[77]["name"] == "Before"
    assert all(x["method"] == "GET" for x in transport.calls)


def test_field_disappearing_from_live_schema_blocks_stale_plan():
    transport = Transport()
    c = connector(transport)
    planned = c.prepare_governed_execution(request("update", {"id": 77, "name": "No"}))
    transport.fields = {"fields": [FIELDS["fields"][0], FIELDS["fields"][2]]}
    with pytest.raises(PermissionError, match="NOT_IN_LIVE_SCHEMA"):
        c.execute_governed_execution(planned)
    assert transport.items[77]["name"] == "Before"


def test_field_not_visible_on_readback_is_not_reported_as_verified():
    class OpaqueFieldTransport(Transport):
        def request(self, **kw):
            value = super().request(**kw)
            if (kw["method"] == "GET" and
                    "/V1.0/NewWidgets/" in kw["url"] and
                    isinstance(value.get("item"), dict)):
                value["item"].pop("name", None)
            return value

    c = connector(OpaqueFieldTransport())
    with pytest.raises(AutotaskReadbackPending):
        c.execute_governed_execution(c.prepare_governed_execution(
            request("update", {"id": 77, "name": "After"})
        ))
    assert c._audit.events[-1][0] == "connector.mutation.verification_pending"
    assert [x[0] for x in c._audit.events].count("connector.mutation.accepted") == 1


def test_put_requires_explicit_clear_and_patch_preserves_omitted_values():
    transport = Transport(fields={"fields": FIELDS["fields"] + [{"name": "description"}]})
    transport.items[77]["description"] = "Preserve this"
    c = connector(transport)
    changes = {"id": 77, "name": "After"}
    with pytest.raises(PermissionError, match="USE_PATCH"):
        c.execute_governed_execution(c.prepare_governed_execution(request("replace", changes)))
    assert not any(x["method"] == "PUT" for x in transport.calls)
    c.execute_governed_execution(c.prepare_governed_execution(request("update", changes)))
    assert transport.items[77]["description"] == "Preserve this"
    result = c.execute_governed_execution(c.prepare_governed_execution(
        request("replace", {**changes, "description": None})))
    assert transport.items[77]["description"] is None
    assert "description" in result.data["jasonVerification"]["fieldsVerified"]


def test_put_rechecks_udf_added_after_preparation():
    c = connector()
    plan = c.prepare_governed_execution(request("replace", {"id": 77, "name": "After"}))
    c._transport.items[77]["userDefinedFields"] = [{"name": "Site", "value": "Keep"}]
    with pytest.raises(PermissionError, match="CLEAR_UDF"):
        c.execute_governed_execution(plan)
    assert not any(x["method"] == "PUT" for x in c._transport.calls)


def test_accepted_create_timeout_preserves_receipt_without_second_post():
    class Delayed(Transport):
        def request(self, **kw):
            if kw["url"].endswith("/NewWidgets/123"):
                raise ConnectorTransportError("read unavailable")
            return super().request(**kw)

    c = connector(Delayed())
    with pytest.raises(AutotaskReadbackPending):
        c.execute_governed_execution(c.prepare_governed_execution(
            request("create", {"name": "New", "parentID": 1})))
    assert len([x for x in c._transport.calls if x["method"] == "POST"]) == 1
    assert c._audit.events[-2][1]["resourceId"] == 123
    assert [x[0] for x in c._audit.events] == [
        "connector.mutation.requested", "connector.mutation.accepted",
        "connector.mutation.verification_pending",
    ]


def test_bad_activation_profile_denied_before_network(monkeypatch):
    monkeypatch.setenv(OWNER_GENERIC_PROFILE_ENV, "unknown")
    c = connector()
    with pytest.raises(PermissionError, match="NOT_ACTIVATED"):
        c.prepare_governed_execution(request("create", {"name": "New"}))
    assert c._transport.calls == []


def test_udfs_use_live_tenant_specific_metadata_not_fixed_field_allowlists():
    transport = Transport(info={"info": {**INFO["info"], "hasUserDefinedFields": True}})
    c = connector(transport)
    udfs = [{"name": "Special Instructions", "value": "use schedule"}]
    result = c.execute_governed_execution(c.prepare_governed_execution(
        request("update", {"id": 77, "userDefinedFields": udfs})
    ))
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert transport.items[77]["userDefinedFields"] == udfs
    assert any(x["url"].endswith("/entityInformation/userDefinedFields") for x in transport.calls)


def test_unknown_udf_rejected_with_no_write():
    transport = Transport(info={"info": {**INFO["info"], "hasUserDefinedFields": True}})
    c = connector(transport)
    with pytest.raises(PermissionError, match="UDF_PAYLOAD_INVALID"):
        c.prepare_governed_execution(request("create", {
            "name": "N", "userDefinedFields": [{"name": "Not a real UDF", "value": "x"}],
        }))
    assert all(x["method"] == "GET" for x in transport.calls)


def test_generic_owner_profile_is_independent_of_procurement(monkeypatch):
    monkeypatch.delenv(AUTOTASK_PROCUREMENT_PROFILE_ENV)
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    state = register_autotask_procurement_runtime_foundation(
        capabilities=capabilities, providers=providers, now=datetime.now(timezone.utc)
    )
    assert state.enabled is True
    assert state.capability_names == (OWNER_GENERIC_CAPABILITY,)
    assert OWNER_GENERIC_CAPABILITY in providers.get("autotask_procurement").capabilities
    assert capabilities.get(
        capability_name="service.product.create", version="1.0"
    ).lifecycle_status is CapabilityLifecycle.BUILDING


@pytest.mark.parametrize("actual,expected,kind,matches", [
    ("500.0000", "500", "double", True),
    ("0.0010", "0.001", 4, True),
    ("0.0011", "0.0010", 4, False),
    ("9007199254740993.0000", "9007199254740992", 4, False),
    ("NaN", "NaN", 4, False), ("Infinity", "Infinity", 4, False),
    (True, "1", 4, False), (None, "", 4, False),
    ("", "", 4, True), (None, None, 4, True),
    ("500.0000", "500", "string", False),
    ("00123", "123", "string", False),
    ("500.0000", "500", None, False),
    ("12/16/2026", "2026-12-16", "date", True),
    ("16/12/2026", "2026-12-16", 2, True),
    ("12/11/2026", "2026-12-11", 2, False),
    ("2026-12-11T00:00:00.000Z", "2026-12-11", 2, True),
    ("2026-12-11T01:00:00Z", "2026-12-11", 2, False),
    ("2026-02-30", "2026-02-30", 2, False),
])
def test_udf_comparison_preserves_precision_and_does_not_guess(actual, expected, kind, matches):
    assert udf_values_match(actual, expected, {"type": kind}) is matches


@pytest.mark.parametrize("operation", ["create", "update"])
def test_generic_write_verifies_provider_normalized_udfs_using_live_metadata(operation):
    class Typed(Transport):
        def request(self, **kw):
            if kw["url"].endswith("/entityInformation/userDefinedFields"):
                self.calls.append(kw)
                return {"fields": [{"name": "Unit Rate", "type": "double"},
                                   {"name": "Cutoff", "type": "date"}]}
            result = super().request(**kw)
            if kw["method"] == "GET" and "/NewWidgets/" in kw["url"] and "item" in result:
                result["item"]["userDefinedFields"] = [
                    {"name": "Unit Rate", "value": "0.0010"},
                    {"name": "Cutoff", "value": "2026-12-16T00:00:00Z"},
                ]
            return result

    c = connector(Typed(info={"info": {**INFO["info"], "hasUserDefinedFields": True}}))
    body = {"userDefinedFields": [{"name": "Unit Rate", "value": "0.001"},
                                  {"name": "Cutoff", "value": "2026-12-16"}]}
    body.update({"name": "New", "parentID": 1} if operation == "create" else {"id": 77})
    result = c.execute_governed_execution(c.prepare_governed_execution(request(operation, body)))
    assert result.data["jasonVerification"]["readbackVerified"] is True
    assert len([x for x in c._transport.calls if x["method"] != "GET"]) == 1


@pytest.mark.parametrize("status,indeterminate", [(400, False), (500, True)])
def test_write_error_retains_safe_diagnostics_without_changing_uncertain_outcome(status, indeterminate):
    from orchestrator.service import ProviderOutcomeIndeterminate

    class Rejected(Transport):
        def request(self, **kw):
            if kw["method"] == "PATCH":
                self.calls.append(kw)
                raise ConnectorTransportError(
                    "raw secret", status_code=status,
                    provider_error_message="Invalid field; password: private-value",
                )
            return super().request(**kw)

    c = connector(Rejected())
    error = ProviderOutcomeIndeterminate if indeterminate else ConnectorTransportError
    with pytest.raises(error):
        c.execute_governed_execution(c.prepare_governed_execution(
            request("update", {"id": 77, "name": "After"})))
    event, details = c._audit.events[-1]
    assert event == "connector.mutation.failed"
    assert details["http_status"] == status
    assert details["provider_error_message"] == "Invalid field; password: [REDACTED]"
    assert "raw secret" not in str(details) and "private-value" not in str(details)
    assert len([x for x in c._transport.calls if x["method"] == "PATCH"]) == 1


@pytest.mark.parametrize("observed,metadata", [
    ([{"name": "Rate", "value": "0.0011"}], {"fields": [{"name": "Rate", "type": "double"}]}),
    ([{"name": "Rate", "value": "0.0010"}] * 2, {"fields": [{"name": "Rate", "type": "double"}]}),
    ([{"name": "Rate", "value": "0.0010"}], {"fields": []}),
    ([{"name": "Rate", "value": "0.0010"}], {"fields": [{"name": "Rate", "type": "double"}] * 2}),
])
def test_readback_rejects_changed_or_ambiguous_udfs(observed, metadata):
    with pytest.raises(ValueError):
        AutotaskProductionProcurementConnector._verify_fields(
            {"id": 77, "userDefinedFields": observed},
            {"userDefinedFields": [{"name": "Rate", "value": "0.001"}]}, 77, metadata)


def test_readback_transport_failure_keeps_receipt_and_safe_diagnostics():
    class Delayed(Transport):
        def request(self, **kw):
            if kw["url"].endswith("/NewWidgets/123"):
                raise ConnectorTransportError(
                    "raw private error", status_code=503,
                    provider_error_message="Read unavailable", provider_trace_id="trace-123")
            return super().request(**kw)

    c = connector(Delayed())
    with pytest.raises(AutotaskReadbackPending):
        c.execute_governed_execution(c.prepare_governed_execution(
            request("create", {"name": "New", "parentID": 1})))
    accepted = [d for event, d in c._audit.events if event == "connector.mutation.accepted"]
    assert accepted[0]["resourceId"] == 123 and len(accepted) == 1
    event, details = c._audit.events[-1]
    assert event == "connector.mutation.verification_pending"
    assert details["http_status"] == 503 and details["provider_trace_id"] == "trace-123"
    assert "raw private error" not in str(details)
    assert len([x for x in c._transport.calls if x["method"] == "POST"]) == 1


@pytest.mark.parametrize("accepted", [False, True])
def test_diagnostic_audit_failure_cannot_make_a_consumed_write_retryable(accepted):
    from orchestrator.service import ProviderOutcomeIndeterminate

    class FailedAudit(Audit):
        def record(self, event_type, context, details):
            if event_type in {"connector.mutation.failed", "connector.mutation.verification_pending"}:
                raise RuntimeError("diagnostic sink unavailable")
            super().record(event_type, context, details)

    class Unavailable(Transport):
        def request(self, **kw):
            if not accepted and kw["method"] == "POST":
                self.calls.append(kw)
                raise ConnectorTransportError("uncertain write", status_code=500)
            if accepted and kw["url"].endswith("/NewWidgets/123"):
                raise ConnectorTransportError("read unavailable", status_code=503)
            return super().request(**kw)

    c = connector(Unavailable())
    c._audit = FailedAudit()
    error = AutotaskReadbackPending if accepted else ProviderOutcomeIndeterminate
    with pytest.raises(error):
        c.execute_governed_execution(c.prepare_governed_execution(
            request("create", {"name": "New", "parentID": 1})))
    assert len([x for x in c._transport.calls if x["method"] == "POST"]) == 1
    assert [x[0] for x in c._audit.events].count("connector.mutation.accepted") == int(accepted)
