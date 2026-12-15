"""Autotask generic write MCP identity boundary: no live provider effects."""
from pytest import mark

from jason_mcp import server
from orchestrator.provider_mutation_capability_catalog import SERVICE_ENTITY_MUTATE


@mark.parametrize("principal,organization,assurance,client", [
    ("person-other", "aot", "entra-oauth-bearer", None),
    ("person-legacy-admin", "aot", "entra-oauth-bearer", None),
    ("person-owner", "other", "entra-oauth-bearer", None),
    ("person-owner", "aot", "other-assurance", None),
    ("person-owner", "aot", "entra-oauth-bearer", "123"),
])
def test_generic_api_denies_unverified_actor_before_governed_execution(
    monkeypatch, principal, organization, assurance, client,
):
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("person-owner", "aot"))
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: (principal, organization, assurance, client),
    )

    def unexpected(**kwargs):
        raise AssertionError("governed execution was reached without Owner identity")

    monkeypatch.setattr(server, "_governed_execute", unexpected)
    result = server.execute_governed_capability(
        SERVICE_ENTITY_MUTATE,
        {"entity": "NewWidgets", "operation": "create", "payload": {"name": "X"}},
    )
    assert result == {
        "status": "denied",
        "capability": SERVICE_ENTITY_MUTATE,
        "error_code": "AUTOTASK_GENERIC_OWNER_IDENTITY_REQUIRED",
        "executed": False,
    }


def test_canonical_owner_reaches_existing_governed_execution_with_unchanged_args(monkeypatch):
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("person-owner", "aot"))
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: ("person-owner", "aot", "entra-oauth-bearer", None),
    )
    monkeypatch.setattr(
        server, "_discoverable_capability",
        lambda name: {"read_only": False, "action_enabled": True},
    )
    calls = []

    def invoked(**kwargs):
        calls.append(kwargs)
        return {"status": "planned", "executed": False}

    monkeypatch.setattr(server, "_governed_execute", invoked)
    arguments = {"entity": "NewWidgets", "operation": "create", "payload": {"name": "X"}}
    result = server.execute_governed_capability(SERVICE_ENTITY_MUTATE, arguments)
    assert result["status"] == "planned"
    assert calls == [{
        "capability_name": SERVICE_ENTITY_MUTATE,
        "arguments": arguments,
        "explicit_approval": False,
    }]


def test_generic_owner_receives_verification_without_false_success():
    projected = server._project_action_result(SERVICE_ENTITY_MUTATE, {
        "data": {
            "jasonVerification": {
                "readbackVerified": False,
                "resourceId": 123,
                "entity": "NewWidgets",
                "operation": "update",
                "fieldsVerified": ["name"],
                "fieldsNotVerified": ["privateData"],
            },
        },
    })
    assert projected["readback_verified"] is False
    assert projected["fields_verified"] == ["name"]
    assert projected["fields_not_verified"] == ["privateData"]
    assert projected["raw_provider_evidence_exposed"] is False



def test_owner_receives_all_authorized_fields_and_pages_without_silent_bounding(monkeypatch):
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("person-owner", "aot"))
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: ("person-owner", "aot", "entra-oauth-bearer", None),
    )
    items = [{"id": i, **{f"field_{j}": j for j in range(90)}}
             for i in range(130)]
    data = {"providerResponse": {"items": items,
                                "pageDetails": {"nextPageUrl": "vendor-continuation"}},
            "jasonVerification": {
                "readbackVerified": True, "entity": "Tickets",
                "operation": "Tickets_UrlParameterQuery",
                "providerAccepted": True,
            }}
    result = server._project_action_result(SERVICE_ENTITY_MUTATE, {"data": data})
    assert len(result["provider_response"]["items"]) == 130
    assert len(result["provider_response"]["items"][0]) == 91
    assert result["provider_response"]["pageDetails"]["nextPageUrl"] == "vendor-continuation"
    assert "_bounded" not in repr(result)
    assert result["raw_provider_evidence_exposed"] is True


def test_provider_response_protects_only_explicit_credentials_not_other_data(monkeypatch):
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("person-owner", "aot"))
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: ("person-owner", "aot", "entra-oauth-bearer", None),
    )
    output = {
        "data": {
            "providerResponse": {
                "email": "owner@example.invalid", "description": "complete",
                "nested": {"Secret": "do-not-expose", "value": "keep",
                           "accessToken": "private", "client_secret": "private",
                           "API-Integration-Code": "private"},
            },
            "jasonVerification": {"readbackVerified": True},
        },
    }
    response = server._project_action_result(SERVICE_ENTITY_MUTATE, output)
    assert response["provider_response"]["email"] == "owner@example.invalid"
    assert response["provider_response"]["nested"]["Secret"] == "[protected credential]"
    assert response["provider_response"]["nested"]["value"] == "keep"
    assert response["protected_credential_fields"] == [
        "nested.Secret", "nested.accessToken", "nested.client_secret", "nested.API-Integration-Code"]
    assert "private" not in repr(response)
    assert response["raw_provider_evidence_exposed"] is False


def test_unverified_owner_cannot_view_raw_generic_response(monkeypatch):
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: (_ for _ in ()).throw(PermissionError()))
    response = server._project_action_result(
        SERVICE_ENTITY_MUTATE,
        {"data": {"providerResponse": {"client_details": "protected"},
                  "jasonVerification": {"readbackVerified": True}}},
    )
    assert "provider_response" not in response
    assert response["provider_response_denied"] == "owner_identity_not_verified"


@mark.parametrize('outcome,handler_present,expected', [
    (server.AuthorityOutcome.APPROVAL_REQUIRED, True, 'awaiting_approval'),
    (server.AuthorityOutcome.APPROVAL_REQUIRED, False, 'blocked'),
    (server.AuthorityOutcome.ALLOWED, True, 'denied'),
])
def test_live_baseline_uses_existing_signed_intake_only(monkeypatch, outcome, handler_present, expected):
    from types import SimpleNamespace
    calls = []
    def request_approval(**kwargs):
        calls.append(kwargs)
        return {'approval_id': 'planapproval-test', 'delivered': True, 'status': 'awaiting_approval'}
    app = SimpleNamespace(
        capabilities=SimpleNamespace(get_current=lambda **kw: SimpleNamespace(
            metadata={'mcp_action_enabled': 'true'}, risk_level=SimpleNamespace(value='high'))),
        identity_authority=SimpleNamespace(evaluate=lambda request: SimpleNamespace(outcome=outcome)),
        universal_approval_handler=SimpleNamespace(request_approval=request_approval) if handler_present else None,
    )
    monkeypatch.setattr(server, '_runtime', lambda: app)
    monkeypatch.setattr(server, '_licensed_jason_owner', lambda: ('person-owner', 'aot'))
    monkeypatch.setattr(server, '_authenticated_write_identity', lambda: ('person-owner', 'aot', 'entra-oauth-bearer', None))
    monkeypatch.setattr(server, '_authenticated_microsoft_transport_identity', lambda: ('tenant', 'owner'))
    monkeypatch.setattr(server, '_governed_execution_ledger', lambda: (_ for _ in ()).throw(AssertionError('direct approval must not run')))
    result = server._governed_execute(capability_name=SERVICE_ENTITY_MUTATE, arguments={
        'entity':'NewWidgets', 'operation':'create', 'payload':{'name':'X'}, 'jason_request_key':'one-operation'}, explicit_approval=True)
    assert result['status'] == expected
    assert result['executed'] is False
    if expected == 'awaiting_approval':
        assert len(calls) == 1 and calls[0]['reuse_intent'] is True
        assert calls[0]['request_key'] == 'one-operation'
        assert 'jason_request_key' not in calls[0]['request'].arguments
        assert calls[0]['request'].approval_present is False
    else:
        assert not calls
