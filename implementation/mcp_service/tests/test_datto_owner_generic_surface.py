"""Source-only MCP projection for generic Datto Owner API results.

Provider permissions are authoritative. Jason preserves complete verified
responses for authenticated Owner requests while protecting credential fields.
"""
from __future__ import annotations

import pytest

from jason_mcp import server

CAPABILITY = "platform.api.operation"
PROVIDER = "datto_rmm"
PROVIDER_CAPABILITY = "datto_rmm.owner.operation"


def make_output(response, *, verified=True, provider=PROVIDER,
                provider_capability=PROVIDER_CAPABILITY):
    return {
        "provider": provider,
        "provider_capability": provider_capability,
        "data": {
            "providerResponse": response,
            "jasonVerification": {
                "readbackVerified": verified,
                "providerAccepted": True,
                "operation": "getSites",
                "schemaDigest": "safe-digest",
                "providerResponseProtected": True,
            },
        },
    }


def owner(monkeypatch):
    monkeypatch.setattr(
        server, "_authenticated_write_identity",
        lambda: ("person-entra-synthetic", "aot", "entra-oauth-bearer", None),
    )


def test_generic_datto_mcp_preserves_all_pages_and_fields_without_credential_leak(
    monkeypatch,
):
    owner(monkeypatch)
    items = [
        {"id": i, **{f"field_{j}": j for j in range(85)}}
        for i in range(125)
    ]
    items[0]["proxySettings"] = {"password": "PROXY_SECRET_TEST_ONLY"}
    items[1]["apiSecretKey"] = "API_SECRET_TEST_ONLY"
    result = server._project_action_result(
        CAPABILITY,
        make_output({
            "sites": items, "pageDetails": {"nextPageUrl": "vendor-continuation"},
        }),
    )
    assert result["result_exposed"] is True
    assert result["readback_verified"] is True
    assert result["provider_accepted"] is True
    assert len(result["provider_response"]["sites"]) == 125
    assert len(result["provider_response"]["sites"][0]) == 87
    assert result["provider_response"]["pageDetails"]["nextPageUrl"] == "vendor-continuation"
    assert result["provider_response"]["sites"][0]["proxySettings"]["password"] == "[REDACTED]"
    assert result["provider_response"]["sites"][1]["apiSecretKey"] == "[REDACTED]"
    assert "PROXY_SECRET_TEST_ONLY" not in str(result)
    assert "API_SECRET_TEST_ONLY" not in str(result)
    assert "_bounded" not in str(result)
    assert result["raw_provider_evidence_exposed"] is False


@pytest.mark.parametrize("identity", [
    ("person-entra-synthetic", "aot", "other", None),
    ("person-entra-synthetic", "other", "entra-oauth-bearer", None),
    ("person-entra-synthetic", "aot", "entra-oauth-bearer", "client-a"),
])
def test_generic_datto_mcp_requires_authenticated_unscoped_owner_transport(
    monkeypatch, identity,
):
    monkeypatch.setattr(server, "_authenticated_write_identity", lambda: identity)
    result = server._project_action_result(
        CAPABILITY, make_output({"sites": [{"id": "private"}]}),
    )
    assert result["provider_response_denied"] == "owner_identity_not_verified"
    assert "provider_response" not in result


@pytest.mark.parametrize("provider,provider_capability", [
    ("other", PROVIDER_CAPABILITY),
    (PROVIDER, "other.capability"),
])
def test_generic_datto_mcp_denies_wrong_provider_binding(
    monkeypatch, provider, provider_capability,
):
    owner(monkeypatch)
    result = server._project_action_result(
        CAPABILITY,
        make_output({"items": [{"id": "private"}]},
                    provider=provider, provider_capability=provider_capability),
    )
    assert result["provider_response_denied"] == "provider_binding_not_verified"
    assert "provider_response" not in result


def test_generic_datto_mcp_denies_output_without_verified_provider_state(monkeypatch):
    owner(monkeypatch)
    result = server._project_action_result(
        CAPABILITY, make_output({"site": "changed"}, verified=False),
    )
    assert result["verification_available"] is True
    assert result["readback_verified"] is False
    assert "provider_response" not in result
    assert result.get("result_exposed") is not True
