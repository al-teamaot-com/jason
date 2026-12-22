"""End-to-end host wiring. Only Entra credentials and provider traffic are synthetic."""
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import msal
import pytest
from starlette.testclient import TestClient

from connectors.microsoft_graph.token import MicrosoftCertificateCredential
from jason_mcp import server
from orchestrator.partner_callback import CALLBACK
from test_gdap_onboarding import prepare
from test_partner_authorization import APP, HOME, PARTNER, Pilot, TARGETS, USER
from test_partner_callback import Browser
from test_partner_directory import populate

ORIGIN = "https://" + server.transport_security.allowed_hosts[0]


def configure(api, monkeypatch, home, app_id):
    monkeypatch.setattr(server, "JASON_ENTRA_TENANT_ID", home)
    monkeypatch.setattr(server, "JASON_RESOURCE_URL", ORIGIN + "/mcp")
    cert = MicrosoftCertificateCredential("offline PRIVATE KEY", "offline BEGIN CERTIFICATE",
                                          "A"*40, "fictional")
    def offline(*, client_credential, **kwargs):
        assert client_credential["thumbprint"] == cert.certificate_thumbprint
        assert kwargs["client_id"] == app_id
        return api.factory(**kwargs)
    monkeypatch.setattr(msal, "ConfidentialClientApplication", offline)
    return dict(application_id=app_id, user_id=USER, credential=cert, scopes=PARTNER,
                approved={k: b.scope.tenant for k, b in api.auth.bindings.items()},
                bindings=list(api.auth.bindings.values()))


def connect(api, monkeypatch, options):
    pilot = server.prepare_partner_pilot(**options)
    browser = Browser(api, monkeypatch)
    browser.client = TestClient(server.app, base_url=ORIGIN)
    url = pilot.begin()
    api.query = parse_qs(urlsplit(url).query)
    assert api.query["redirect_uri"] == [ORIGIN + CALLBACK]
    assert api.query["prompt"] == ["none"] and api.query["response_mode"] == ["form_post"]
    return pilot, browser, dict(code="fictional", state=api.query["state"][0])


@pytest.fixture
def setup(monkeypatch):
    api = Pilot()
    prepare(api)
    for scope, _ in TARGETS:
        table = api.records[scope.tenant]
        populate(table, table["users"]["value"], scope.client)
    monkeypatch.setattr(server.app, "middleware_stack", None)
    return api, configure(api, monkeypatch, HOME, APP.application_id)


def test_host_session(setup, monkeypatch):
    api, opts = setup
    original = list(server.app.routes)
    assert all(r.path != CALLBACK for r in original)
    pilot, browser, form = connect(api, monkeypatch, opts)
    try:
        assert server.app.routes[:-1] == original
        assert server.app.routes[-1].methods == {"POST"}
        with pytest.raises(ValueError):
            server.prepare_partner_pilot(**opts)
        with pytest.raises(PermissionError):
            pilot.validate(TARGETS[0][0].client)
        client = browser.client
        assert client.post(CALLBACK, data=form, headers={"Host":"wrong.invalid"}).status_code == 400
        assert client.post(CALLBACK, data=form).status_code == 200
        assert client.post(CALLBACK, data=form).status_code == 400
        assert client.get("/.well-known/oauth-protected-resource").status_code == 200
        with pytest.raises(PermissionError):
            pilot.validate("third")
        for scope, _ in TARGETS:
            result = pilot.validate(scope.client)
            assert result["status"] == "verified" and result["licensed_accounts"] == 5
        assert "licensed_users" not in result
        assert api.codes == 1 and len(api.posts) == 2
        api.members["value"].clear()
        assert pilot.validate(TARGETS[0][0].client)["status"] == "missing_group_membership"
        assert len(api.posts) == 2
    finally:
        pilot.close()
    pilot.close()
    assert server.app.routes == original
    assert browser.client.post(CALLBACK, data=form).status_code == 404
    with pytest.raises(PermissionError):
        pilot.validate(TARGETS[0][0].client)


@pytest.mark.parametrize("case", ["swapped", "extra", "role", "app", "scopes", "origin", "credential"])
def test_reject_config(setup, case, monkeypatch):
    api, opts = setup
    a, b = opts["bindings"]
    if case == "swapped":
        opts["approved"] = {a.scope.client:b.scope.tenant, b.scope.client:a.scope.tenant}
    elif case == "extra":
        opts["bindings"].append(a)
    elif case == "role":
        opts["bindings"][0] = replace(a, reader_role_id=USER)
    elif case == "app":
        opts["application_id"] = server.JASON_ENTRA_CLIENT_ID
    elif case == "scopes":
        opts["scopes"] = PARTNER | {"Directory.Read.All"}
    elif case == "origin":
        monkeypatch.setattr(server, "JASON_RESOURCE_URL", "https://example.invalid/mcp")
    else:
        opts["credential"] = None
    with pytest.raises(ValueError):
        server.prepare_partner_pilot(**opts)
    assert not any(r.path == CALLBACK for r in server.app.routes)
    assert not api.posts and not api.reads


def test_detail_only_for_validated_client(setup, monkeypatch):
    api, opts = setup
    pilot, browser, form = connect(api, monkeypatch, opts)
    try:
        assert browser.client.post(CALLBACK, data=form).status_code == 200
        with pytest.raises(PermissionError):
            pilot.validate("third", include_users=True)
        for scope, _ in TARGETS:
            report = pilot.validate(scope.client, include_users=True)
            users = report["licensed_users"]
            assert report["tenant"] == scope.tenant
            assert report["licensed_accounts"] == len(users) == 5
            for user in users:
                assert user["upn"] and user["skus"]
                assert {g["name"] for g in user["direct_groups"]} == {scope.client, None}
                assert [g["name"] for g in user["nested_groups"]] == ["Parent"]
                assert {s["sku"] for s in user["license_sources"]} == set(user["skus"])
            assert {s["source"] for s in users[0]["license_sources"]} == {"direct", "group"}
        api.members["value"].clear()
        denied = pilot.validate(TARGETS[0][0].client, include_users=True)
        assert denied["status"] == "missing_group_membership"
        assert "licensed_users" not in denied
    finally:
        pilot.close()
