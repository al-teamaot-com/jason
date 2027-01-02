"""Owners API V2 independent session and Autotask transport: synthetic-only tests."""
from copy import deepcopy

import pytest

from connectors.autotask.owners_api_v2_adapter import AutotaskOwnersApiV2
from jason_runtime.owners_api_v2 import (
    AOT_OWNERS_GROUP, AOT_OWNERS_NAME, AOT_TENANT, OwnerAdminModeGateway,
)

AL = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
OTHER = "199eaa29-0fa4-42ba-884f-8ae477dc59c2"
PROVIDER_ROOT = "https://webservices3.autotask.net/atservicesrest/"
SPEC = {
    "swagger": "2.0", "host": "webservices3.autotask.net",
    "basePath": "/atservicesrest", "definitions": {},
    "paths": {
        "/V1.0/Companies/{id}": {
            "get": {"operationId": "Company_Read", "tags": ["Companies"],
                    "parameters": [{"in": "path", "name": "id", "type": "integer",
                                    "required": True}]},
            "patch": {"operationId": "Company_Update", "tags": ["Companies"],
                      "parameters": [{"in": "path", "name": "id", "type": "integer",
                                      "required": True},
                                     {"in": "body", "name": "model", "required": True,
                                      "schema": {"type": "object",
                                                 "properties": {
                                                     "name": {"type": "string"}}}}]},
        },
    },
}


class FakeSignedEntra:
    def __init__(self):
        self.calls = []

    def verify_signed_claims(self, bearer_token):
        self.calls.append(bearer_token)
        if bearer_token not in {"signed-al", "signed-other", "signed-bad-tenant", "signed-bad-scope"}:
            return None
        return {
            "tid": AOT_TENANT if bearer_token != "signed-bad-tenant" else OTHER,
            "oid": AL if bearer_token != "signed-other" else OTHER,
            "azp": "trusted-entra-client", "sid": "signed-session", "exp": 4102444800,
            "scp": "Jason.Read" if bearer_token != "signed-bad-scope" else "Other.Scope",
        }


class FakeStepUp:
    def __init__(self):
        self.consumed = []
        self.valid = {"mfa-once"}

    def consume(self, *, proof, tenant_id, user_oid, oauth_client_id, now):
        self.consumed.append((proof, tenant_id, user_oid, oauth_client_id, now))
        if proof not in self.valid:
            return False
        self.valid.remove(proof)
        return True


class FakeDirectory:
    def __init__(self):
        self.member = True
        self.enabled = True
        self.fail = False
        self.calls = []

    def read_group(self, *, tenant_id, group_id):
        self.calls.append(("group", tenant_id, group_id))
        if self.fail:
            raise RuntimeError("Graph unavailable")
        return {"id": AOT_OWNERS_GROUP, "displayName": AOT_OWNERS_NAME,
                "securityEnabled": True, "mailEnabled": False,
                "isAssignableToRole": False, "onPremisesSyncEnabled": None,
                "groupTypes": []}

    def read_user(self, *, tenant_id, user_id):
        self.calls.append(("user", tenant_id, user_id))
        return {"id": user_id, "accountEnabled": self.enabled}

    def is_member(self, *, tenant_id, group_id, user_id):
        self.calls.append(("member", tenant_id, group_id, user_id))
        return self.member


class FakeAudit:
    def __init__(self):
        self.events = []
        self.fail_on = None

    def record(self, event_type, details):
        if event_type == self.fail_on:
            raise RuntimeError("audit offline")
        self.events.append((event_type, dict(details)))


class FakeProvider:
    def __init__(self):
        self.calls = []

    def discover(self, *, user_oid):
        self.calls.append(("discover", user_oid))
        return [{"operationId": "new_vendor_op"}]

    def execute(self, *, user_oid, operation_id, arguments):
        self.calls.append(("execute", user_oid, operation_id, dict(arguments)))
        return {"providerResponse": {"verified": "provider only"}}


class FakeSecrets:
    def __init__(self):
        self.calls = []

    def resolve(self, name, context):
        self.calls.append((name, context.principal_id, context.client_id))
        assert name == "autotask.write"
        assert context.organization_id == "aot"
        assert context.client_id is None
        return {"username": "existing-rw@example.invalid",
                "secret": "EXISTING-RW-SECRET",
                "integration_code": "INTEGRATION-CODE"}


class FakeTransport:
    def __init__(self, spec=None, zone=PROVIDER_ROOT):
        self.spec = deepcopy(spec or SPEC)
        self.zone = zone
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(dict(kwargs))
        url = kwargs["url"]
        if url.endswith("/zoneInformation"):
            return {"url": self.zone}
        if url.endswith("/swagger/docs/v1"):
            return deepcopy(self.spec)
        if kwargs["method"] == "GET":
            return {"item": {"id": 1, "name": "AOT"}, "pageDetails": {"nextPageUrl": None}}
        if kwargs["method"] == "POST":
            return {"items": [{"id": 1}]}
        if kwargs["method"] == "PATCH":
            return {"accepted": True, "transactionID": "tx-5"}
        raise AssertionError(kwargs)


def new_gateway(*, enabled=True, provider=None):
    now = [1000.0]
    graph = FakeDirectory()
    step = FakeStepUp()
    audit = FakeAudit()
    provider = provider or FakeProvider()
    access = [enabled]
    gateway = OwnerAdminModeGateway(
        signed_tokens=FakeSignedEntra(), step_up=step, directory=graph,
        providers={"autotask": provider}, audit=audit,
        authority_enabled=lambda: access[0], clock=lambda: now[0],
    )
    return gateway, graph, step, audit, provider, now, access


def activate(gateway):
    return gateway.activate(bearer_token="signed-al", activation_proof="mfa-once")


def test_administration_is_disabled_by_default_and_cannot_just_accept_chat_words():
    gateway = OwnerAdminModeGateway(
        signed_tokens=FakeSignedEntra(), step_up=FakeStepUp(),
        directory=FakeDirectory(), providers={"autotask": FakeProvider()},
        audit=FakeAudit(),
    )
    with pytest.raises(PermissionError, match="NOT_ADOPTED"):
        gateway.activate(bearer_token="signed-al", activation_proof="mfa-once")
    gateway, _, _, _, _, _, _ = new_gateway()
    with pytest.raises(PermissionError, match="PROOF_DENIED"):
        gateway.activate(bearer_token="signed-al", activation_proof="enable admin mode")


def test_activation_requires_verified_scope_group_and_one_time_step_up():
    gateway, graph, step, audit, _, _, _ = new_gateway()
    with pytest.raises(PermissionError, match="SIGNED_IDENTITY_INVALID"):
        gateway.activate(bearer_token='{"tid":"f7054323","oid":"spoof"}',
                         activation_proof="mfa-once")
    for bad in ["signed-bad-tenant", "signed-bad-scope"]:
        with pytest.raises(PermissionError, match="UNAUTHORIZED"):
            gateway.activate(bearer_token=bad, activation_proof="mfa-once")
    graph.member = False
    with pytest.raises(PermissionError, match="GROUP_DENIED"):
        activate(gateway)
    graph.member = True
    lease = activate(gateway)
    assert len(lease) > 35
    assert len(step.consumed) == 1
    assert audit.events[0][0] == "owner_v2.session.activated"
    assert all(lease not in str(item) and "mfa-once" not in str(item)
               for item in audit.events)
    with pytest.raises(PermissionError, match="PROOF_DENIED"):
        activate(gateway)


def test_member_revocation_and_external_root_gate_cannot_revive_session():
    gateway, graph, _, _, provider, now, authority = new_gateway()
    lease = activate(gateway)
    gateway.execute(bearer_token="signed-al", lease_secret=lease,
                    provider_name="autotask", operation_id="Company_Read",
                    arguments={"id": 1})
    assert len(provider.calls) == 1
    graph.member = False
    with pytest.raises(PermissionError, match="GROUP_DENIED"):
        gateway.execute(bearer_token="signed-al", lease_secret=lease,
                        provider_name="autotask", operation_id="Company_Delete",
                        arguments={"id": 1})
    assert len(provider.calls) == 1
    graph.member = True
    authority[0] = False
    with pytest.raises(PermissionError, match="NOT_ADOPTED"):
        gateway.execute(bearer_token="signed-al", lease_secret=lease,
                        provider_name="autotask", operation_id="Company_Delete",
                        arguments={"id": 1})
    assert len(provider.calls) == 1
    authority[0] = True
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        gateway.execute(bearer_token="signed-al", lease_secret=lease,
                        provider_name="autotask", operation_id="Company_Read",
                        arguments={"id": 1})
    assert len(provider.calls) == 1


def test_session_is_bound_to_verified_human_and_manual_deactivation():
    gateway, _, _, audit, provider, _, _ = new_gateway()
    lease = activate(gateway)
    with pytest.raises(PermissionError, match="IDENTITY_MISMATCH"):
        gateway.execute(bearer_token="signed-other", lease_secret=lease,
                        provider_name="autotask", operation_id="X", arguments={})
    gateway.deactivate(bearer_token="signed-al", lease_secret=lease)
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        gateway.discover(bearer_token="signed-al", lease_secret=lease,
                         provider_name="autotask")
    assert not provider.calls
    assert audit.events[-1][0] == "owner_v2.session.deactivated"


def test_provider_and_audit_failure_never_dispatch_without_verified_preflight():
    gateway, graph, _, audit, provider, _, _ = new_gateway()
    lease = activate(gateway)
    with pytest.raises(PermissionError, match="NOT_CONFIGURED"):
        gateway.execute(bearer_token="signed-al", lease_secret=lease,
                        provider_name="https://evil.example", operation_id="X",
                        arguments={})
    graph.fail = True
    with pytest.raises(PermissionError, match="MEMBERSHIP_UNAVAILABLE"):
        gateway.discover(bearer_token="signed-al", lease_secret=lease,
                         provider_name="autotask")
    graph.fail = False
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        gateway.discover(bearer_token="signed-al", lease_secret=lease,
                         provider_name="autotask")
    gateway, _, _, audit, provider, _, _ = new_gateway()
    lease = activate(gateway)
    audit.fail_on = "owner_v2.operation.requested"
    with pytest.raises(RuntimeError, match="audit offline"):
        gateway.execute(bearer_token="signed-al", lease_secret=lease,
                        provider_name="autotask", operation_id="Company_Update",
                        arguments={"payload": {"name": "Changed"}})
    assert not provider.calls


def test_autotask_v2_reuses_rw_credentials_and_full_vendor_json_response():
    transport, secrets, audit = FakeTransport(), FakeSecrets(), FakeAudit()
    provider = AutotaskOwnersApiV2(
        secrets=secrets, transport=transport, audit=audit)
    gateway, _, _, audit_events, _, _, _ = new_gateway(provider=provider)
    lease = activate(gateway)
    metadata = gateway.discover(
        bearer_token="signed-al", lease_secret=lease, provider_name="autotask")
    assert {op["operationId"] for op in metadata} == {"Company_Read", "Company_Update"}
    data = gateway.execute(
        bearer_token="signed-al", lease_secret=lease, provider_name="autotask",
        operation_id="Company_Read", arguments={"path_arguments": {"id": 1}})
    assert data["providerResponse"]["pageDetails"] == {"nextPageUrl": None}
    assert data["readbackVerified"] is False
    changed = gateway.execute(
        bearer_token="signed-al", lease_secret=lease, provider_name="autotask",
        operation_id="Company_Update",
        arguments={"path_arguments": {"id": 1}, "payload": {"name": "Updated"}})
    assert changed["providerResponse"]["transactionID"] == "tx-5"
    assert changed["readbackVerified"] is False
    assert ("autotask.write", "person-entra-" + AL.replace("-", ""), None) in secrets.calls
    assert sum(c["method"] == "PATCH" for c in transport.calls) == 1
    assert any(c["url"].endswith("/V1.0/Companies/1") for c in transport.calls)
    assert all("EXISTING-RW-SECRET" not in str(event) for event in audit_events.events)
    assert all("EXISTING-RW-SECRET" not in str(changed) for _ in range(1))


def test_new_vendor_operation_needs_no_jason_registration_or_script():
    changed = deepcopy(SPEC)
    changed["paths"]["/V2.0/NewLedger/query"] = {
        "post": {"operationId": "NewLedger_Query", "tags": ["NewLedger"],
                 "parameters": [
                     {"in": "body", "name": "model", "required": True,
                      "schema": {"type": "object", "properties": {
                          "count": {"type": "integer"}}}},
                 ]},
    }
    transport = FakeTransport(spec=changed)
    provider = AutotaskOwnersApiV2(
        secrets=FakeSecrets(), transport=transport, audit=FakeAudit())
    gateway, _, _, _, _, _, _ = new_gateway(provider=provider)
    lease = activate(gateway)
    discovered = gateway.discover(
        bearer_token="signed-al", lease_secret=lease, provider_name="autotask")
    assert "NewLedger_Query" in {x["operationId"] for x in discovered}
    gateway.execute(
        bearer_token="signed-al", lease_secret=lease, provider_name="autotask",
        operation_id="NewLedger_Query", arguments={"payload": {"count": 3}})
    assert sum(c["method"] == "POST"
               and c["url"].endswith("/V2.0/NewLedger/query")
               for c in transport.calls) == 1


def test_provider_zone_or_untrusted_request_target_is_never_sent():
    for bad_zone in ["https://evil.invalid/atservicesrest/",
                     "http://webservices3.autotask.net/atservicesrest/",
                     "https://webservices3.autotask.net.evil.invalid/atservicesrest/"]:
        transport = FakeTransport(zone=bad_zone)
        provider = AutotaskOwnersApiV2(
            secrets=FakeSecrets(), transport=transport, audit=FakeAudit())
        with pytest.raises(PermissionError, match="DISCOVERED_ZONE_INVALID"):
            provider.execute(user_oid=AL, operation_id="Company_Read",
                             arguments={"path_arguments": {"id": 1}})
        assert len(transport.calls) == 1
    transport = FakeTransport()
    provider = AutotaskOwnersApiV2(
        secrets=FakeSecrets(), transport=transport, audit=FakeAudit())
    with pytest.raises(ValueError, match="UNRECOGNIZED_ARGUMENT"):
        provider.execute(user_oid=AL, operation_id="Company_Update",
                         arguments={"path_arguments": {"id": 1},
                                    "url": "https://evil.invalid/",
                                    "payload": {"name": "hijack"}})
    assert not any(c["method"] == "PATCH" for c in transport.calls)


def test_provider_schema_drift_is_enforced_before_mutation():
    changed = deepcopy(SPEC)
    changed["host"] = "different.autotask.net"
    transport = FakeTransport(spec=changed)
    provider = AutotaskOwnersApiV2(
        secrets=FakeSecrets(), transport=transport, audit=FakeAudit())
    with pytest.raises(PermissionError, match="ZONE_MISMATCH"):
        provider.execute(user_oid=AL, operation_id="Company_Update",
                         arguments={"path_arguments": {"id": 1},
                                    "payload": {"name": "mutate"}})
    assert not any(c["method"] == "PATCH" for c in transport.calls)


def test_audit_failure_during_deactivation_cannot_leave_owner_elevated():
    gateway, _, _, audit, _, _, _ = new_gateway()
    lease = activate(gateway)
    audit.fail_on = "owner_v2.session.deactivated"
    with pytest.raises(RuntimeError, match="audit offline"):
        gateway.deactivate(bearer_token="signed-al", lease_secret=lease)
    audit.fail_on = None
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        gateway.discover(
            bearer_token="signed-al", lease_secret=lease,
            provider_name="autotask")


def test_group_revocation_during_mfa_challenge_never_issues_elevated_session():
    gateway, graph, step, audit, _, _, _ = new_gateway()
    original = step.consume

    def revoke_after_proof(**kwargs):
        valid = original(**kwargs)
        graph.member = False
        return valid

    step.consume = revoke_after_proof
    with pytest.raises(PermissionError, match="GROUP_DENIED"):
        activate(gateway)
    assert audit.events == []


def test_unavailable_external_authority_and_failed_activation_audit_deny_elevation():
    gateway, _, _, audit, _, _, authority = new_gateway()
    authority[0] = False
    with pytest.raises(PermissionError, match="NOT_ADOPTED"):
        activate(gateway)
    authority[0] = True
    audit.fail_on = "owner_v2.session.activated"
    with pytest.raises(RuntimeError, match="audit offline"):
        activate(gateway)
    audit.fail_on = None
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        gateway.discover(bearer_token="signed-al",
                         lease_secret="not-an-issued-session",
                         provider_name="autotask")


def test_60_minute_default_session_expires_at_exact_boundary():
    gateway, _, _, audit, provider, now, _ = new_gateway()
    lease = activate(gateway)
    assert audit.events[0][1]["expires_at"] == 4600.0
    now[0] += 3599.0
    gateway.discover(bearer_token="signed-al", lease_secret=lease,
                     provider_name="autotask")
    assert len(provider.calls) == 1
    now[0] += 1.0
    with pytest.raises(PermissionError, match="EXPIRED"):
        gateway.discover(bearer_token="signed-al", lease_secret=lease,
                         provider_name="autotask")
    assert len(provider.calls) == 1


def test_single_mfa_activation_allows_multiple_operations_until_fixed_hour():
    """Owner activity in the same session must not require one approval per call."""
    gateway, graph, step_up, audit, provider, now, _ = new_gateway()
    lease = activate(gateway)
    assert gateway.discover(
        bearer_token="signed-al", lease_secret=lease,
        provider_name="autotask",
    )
    for count in range(3):
        gateway.execute(
            bearer_token="signed-al", lease_secret=lease,
            provider_name="autotask", operation_id="Company_Update",
            arguments={"payload": {"name": "Verified" + str(count)}},
        )
    assert len(step_up.consumed) == 1
    assert sum(1 for kind, _ in audit.events
               if kind == "owner_v2.session.activated") == 1
    assert len([c for c in provider.calls if c[0] == "execute"]) == 3
    assert len([c for c in graph.calls if c[0] == "member"]) >= 5
    assert not any("teams" in kind.lower() for kind, _ in audit.events)
    now[0] += 3600
    with pytest.raises(PermissionError, match="EXPIRED"):
        gateway.execute(
            bearer_token="signed-al", lease_secret=lease,
            provider_name="autotask", operation_id="Company_Update",
            arguments={"payload": {"name": "MustNotExecute"}},
        )
    assert len([c for c in provider.calls if c[0] == "execute"]) == 3


def test_session_duration_cannot_exceed_60_minutes():
    with pytest.raises(ValueError, match="DURATION_INVALID"):
        OwnerAdminModeGateway(
            signed_tokens=FakeSignedEntra(), step_up=FakeStepUp(),
            directory=FakeDirectory(), providers={"autotask": FakeProvider()},
            audit=FakeAudit(), duration_seconds=3601)


def test_autotask_v2_reuses_existing_exact_provider_readback_without_jason_approval():
    from jason_runtime.autotask_procurement import (
        AutotaskProductionProcurementConnector,
    )

    class Stateful(FakeTransport):
        def __init__(self):
            super().__init__()
            self.name = "AOT"
        def request(self, **kwargs):
            if kwargs["url"].endswith("/V1.0/Companies/1"):
                self.calls.append(dict(kwargs))
                if kwargs["method"] == "PATCH":
                    self.name = kwargs["json"]["name"]
                    return {"accepted": True}
                if kwargs["method"] == "GET":
                    return {"item": {"id": 1, "name": self.name}}
            return super().request(**kwargs)

    transport, secrets, audit = Stateful(), FakeSecrets(), FakeAudit()
    existing = AutotaskProductionProcurementConnector(
        secrets=secrets, transport=transport, audit=audit, bindings=None)
    provider = AutotaskOwnersApiV2(
        secrets=secrets, transport=transport, audit=audit,
        readback=existing._swagger_write_readback)
    result = provider.execute(
        user_oid=AL, operation_id="Company_Update",
        arguments={"path_arguments": {"id": 1}, "payload": {"name": "Updated"}})
    assert result["providerResponse"] == {"accepted": True}
    assert result["readbackVerified"] is True
    assert result["readback"]["fieldsVerified"] == ["name"]
    assert result["verificationStatus"] == "provider_write_readback_verified"
    assert sum(x["method"] == "PATCH" for x in transport.calls) == 1


def test_autotask_v2_does_not_retry_accepted_mutation_after_readback_failure():
    from jason_runtime.autotask_procurement import (
        AutotaskProductionProcurementConnector,
    )

    class FailingReadback(FakeTransport):
        def request(self, **kwargs):
            if (kwargs["url"].endswith("/V1.0/Companies/1")
                    and kwargs["method"] == "GET"):
                self.calls.append(dict(kwargs))
                raise RuntimeError("unavailable after accepted write")
            return super().request(**kwargs)

    transport, secrets, audit = FailingReadback(), FakeSecrets(), FakeAudit()
    existing = AutotaskProductionProcurementConnector(
        secrets=secrets, transport=transport, audit=audit, bindings=None)
    provider = AutotaskOwnersApiV2(
        secrets=secrets, transport=transport, audit=audit,
        readback=existing._swagger_write_readback)
    result = provider.execute(
        user_oid=AL, operation_id="Company_Update",
        arguments={"path_arguments": {"id": 1}, "payload": {"name": "Updated"}})
    assert result["providerResponse"]["accepted"] is True
    assert result["readbackVerified"] is False
    assert result["verificationStatus"] == "provider_write_readback_pending"
    assert sum(x["method"] == "PATCH" for x in transport.calls) == 1

def test_vendor_get_command_never_inherits_readonly_admin_session():
    command_spec = deepcopy(SPEC)
    command_spec["paths"]["/V1.0/TimeOffRequests/{parentId}/Approve"] = {
        "get": {
            "operationId": "TimeOffRequestsApproveChild_CreateEntity",
            "tags": ["TimeOffRequests"],
            "parameters": [{"in": "path", "name": "parentId",
                            "type": "integer", "required": True}],
            "responses": {"200": {"schema": {
                "$ref": "#/definitions/OperationResultModel"}}},
        },
    }
    command_spec["definitions"]["OperationResultModel"] = {
        "type": "object", "properties": {"itemId": {"type": "integer"}}}
    transport = FakeTransport(spec=command_spec)
    adapter = AutotaskOwnersApiV2(
        secrets=FakeSecrets(), transport=transport, audit=FakeAudit())
    with pytest.raises(PermissionError, match="GET_COMMAND_REQUIRES_RESTRICTED_REVIEW"):
        adapter.execute(user_oid=AL,
                        operation_id="TimeOffRequestsApproveChild_CreateEntity",
                        arguments={"path_arguments": {"parentId": 1}})
    assert not any(x["url"].endswith("/TimeOffRequests/1/Approve")
                   for x in transport.calls)
