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
