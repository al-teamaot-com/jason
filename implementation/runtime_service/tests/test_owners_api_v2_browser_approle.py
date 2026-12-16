"""Exercise the real V2 browser wiring with disposable files and no network."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.microsoft_graph import token

CLIENT = "9bdefd9b-df74-4ac7-801b-8aa610366901"
REFERENCE = "JASON_OWNER_V2_BROWSER_OAUTH_KV_PATH"
EXISTING = "secret/data/connectors/entra/production/test-existing-oauth"
ENV = "JASON_OWNER_V2_BROWSER_OPENBAO_DIR"
BROWSER_REQUESTS = [
    "v1/auth/approle/login",
    f"v1/{EXISTING}",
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
    monkeypatch.setenv(REFERENCE, EXISTING)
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
            oauth_client_id=CLIENT, oauth_scope=f"api://{uuid4()}/Jason.Read",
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


@pytest.mark.parametrize("path", [
    "", "https://untrusted.invalid", EXISTING + "/../other", EXISTING + "?v=2",
    EXISTING.replace("production", "development"), "secret/data/other",
])
def test_only_reviewed_production_reference_is_accepted(browser, monkeypatch, path):
    build, request, _, _ = browser
    monkeypatch.setenv(REFERENCE, path)
    with pytest.raises(PermissionError, match="REFERENCE_INVALID"):
        build()
    request.assert_not_called()
    token.default_msal_application_factory.assert_not_called()


def test_browser_reuses_existing_client_secret_without_provisioning(browser):
    build, request, _, reader = browser
    value = str(uuid4())
    request.side_effect = [
        {"auth": {"client_token": str(uuid4())}},
        {"data": {"data": {"client_id": CLIENT, "client_secret": value}}},
        {},
    ]
    flow = build()
    assert [c.kwargs["path"] for c in request.call_args_list] == BROWSER_REQUESTS
    assert [c.kwargs["method"] for c in request.call_args_list] == ["POST", "GET", "POST"]
    assert request.call_args_list[0].kwargs["payload"] == {
        name: (reader / name).read_text() for name in ("role_id", "secret_id")
    }
    token.default_msal_application_factory.assert_called_once_with(
        client_id=CLIENT, client_credential=value,
        authority="https://login.microsoftonline.com/f7054323-d52b-4863-8c2f-1898f0b6077c",
    )
    assert value not in repr(flow)


@pytest.mark.parametrize("case", ["denied", "missing", "blank", "null", "wrong_app"])
def test_invalid_secret_revokes_without_retry_or_disclosure(browser, case):
    build, request, _, _ = browser
    value = str(uuid4())
    record = {"client_id": CLIENT, "client_secret": value}
    if case == "wrong_app":
        record["client_id"] = str(uuid4())
    elif case == "missing":
        del record["client_secret"]
    elif case == "blank":
        record["client_secret"] = " "
    elif case == "null":
        record["client_secret"] = None
    request.side_effect = [
        {"auth": {"client_token": str(uuid4())}},
        PermissionError(value) if case == "denied" else {"data": {"data": record}},
        {},
    ]
    with pytest.raises(PermissionError, match="OAUTH_UNAVAILABLE") as exc:
        build()
    assert value not in str(exc.value)
    assert [c.kwargs["path"] for c in request.call_args_list] == BROWSER_REQUESTS
    token.default_msal_application_factory.assert_not_called()
