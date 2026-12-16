"""Exercise the real V2 browser wiring with disposable files and no network."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.microsoft_graph import token

ENV = "JASON_OWNER_V2_BROWSER_OPENBAO_DIR"
BROWSER_REQUESTS = [
    "v1/auth/approle/login",
    "v1/secret/data/connectors/microsoft-graph/production/owner-v2-browser-oauth",
    "v1/auth/token/revoke-self",
]


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "mcp_service/src"))
    from jason_mcp.owners_api_v2_runtime import build_owner_v2_msal_browser_flow

    graph, dedicated = tmp_path / "graph", tmp_path / "browser"
    for folder in (graph, dedicated):
        folder.mkdir()
        for name in ("role_id", "secret_id"):
            (folder / name).write_text(str(uuid4()))
    monkeypatch.setenv(ENV, str(dedicated))
    settings = SimpleNamespace(
        openbao_url="https://bao.invalid",
        microsoft_openbao_role_id_path=graph / "role_id",
        microsoft_openbao_secret_id_path=graph / "secret_id",
    )
    request = Mock(side_effect=AssertionError("unexpected OpenBao request"))
    monkeypatch.setattr(OpenBaoSecretResolver, "_request_json", request)
    monkeypatch.setattr(token, "default_msal_application_factory", Mock())

    def build(enabled=True):
        return build_owner_v2_msal_browser_flow(
            runtime=SimpleNamespace(authority=lambda: enabled, handoff=object()),
            settings=settings, signed_entra_tokens=object(),
            oauth_client_id=str(uuid4()), oauth_scope=f"api://{uuid4()}/Jason.Read",
        )

    return build, request, graph, dedicated


@pytest.mark.parametrize("case", [
    "off", "unset", "relative", "missing_role", "missing_secret", "graph",
    "copied_role", "linked_secret", "aliased_pair", "unknown_graph_role", "empty_role",
])
def test_browser_denies_before_openbao(browser, monkeypatch, case):
    build, request, graph, dedicated = browser
    role, secret = dedicated / "role_id", dedicated / "secret_id"
    if case in ("off", "unset"):
        monkeypatch.delenv(ENV)
    elif case == "relative":
        monkeypatch.setenv(ENV, "browser")
    elif case == "missing_role":
        role.unlink()
    elif case == "missing_secret":
        secret.unlink()
    elif case == "graph":
        monkeypatch.setenv(ENV, str(graph))
    elif case == "empty_role":
        role.write_text("  ")
    elif case == "copied_role":
        role.write_text((graph / "role_id").read_text() + "\n")
    elif case == "linked_secret":
        secret.unlink()
        secret.symlink_to(graph / "secret_id")
    elif case == "aliased_pair":
        secret.unlink()
        secret.hardlink_to(role)
    elif case == "unknown_graph_role":
        (graph / "role_id").unlink()

    denied = "NOT_ADOPTED" if case == "off" else "APPROLE_"
    with pytest.raises(PermissionError, match="OWNER_V2_BROWSER_" + denied):
        build(enabled=case != "off")
    request.assert_not_called()
    token.default_msal_application_factory.assert_not_called()


def test_browser_uses_only_dedicated_pair_and_exact_certificate(browser):
    build, request, _, dedicated = browser
    request.side_effect = [
        {"auth": {"client_token": str(uuid4())}},
        {"data": {"data": {
            "private_key_pem": "synthetic PRIVATE KEY",
            "certificate_pem": "synthetic BEGIN CERTIFICATE",
            "certificate_thumbprint": "A" * 40,
            "generation": "1",
        }}},
        {},
    ]
    build()
    assert [c.kwargs["path"] for c in request.call_args_list] == BROWSER_REQUESTS
    assert request.call_args_list[0].kwargs["payload"] == {
        name: (dedicated / name).read_text() for name in ("role_id", "secret_id")
    }
    token.default_msal_application_factory.assert_called_once()


def test_denied_browser_certificate_revokes_without_graph_retry(browser):
    build, request, _, _ = browser
    request.side_effect = [
        {"auth": {"client_token": str(uuid4())}}, PermissionError("403"), {},
    ]
    with pytest.raises(token.MicrosoftCredentialError):
        build()
    assert [c.kwargs["path"] for c in request.call_args_list] == BROWSER_REQUESTS
    token.default_msal_application_factory.assert_not_called()
