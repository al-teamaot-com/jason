"""Exercise the isolated callback and real JSON transport without network access."""
from io import BytesIO
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from connectors.core import http_transport
from connectors.core.contracts import ConnectorTransportError
from orchestrator.partner_callback import CALLBACK, PartnerCallback
from test_partner_authorization import GRAPH, PARTNER, Pilot, REDIRECT, SCOPES, TARGETS


class Browser:
    def __init__(self, api, monkeypatch):
        self.api = api
        self.redirect = False
        self.sent = []
        app = Starlette()
        self.route = PartnerCallback(app, api.auth, api.factory, REDIRECT)
        self.client = TestClient(app, base_url="https://partner.example.test")
        monkeypatch.setattr(http_transport, "urlopen", self.unexpected)
        monkeypatch.setattr(http_transport, "build_opener", self.opener)

    def unexpected(self, *args, **kwargs):
        pytest.fail("Unexpected default opener")

    def opener(self, handler):
        assert handler().redirect_request(None, None, 302, "", {}, "https://example.invalid") is None
        return self

    def open(self, req, timeout):
        assert req.get_method() == "GET" and req.full_url.startswith(GRAPH)
        self.sent.append(req.full_url)
        if self.redirect:
            raise HTTPError(req.full_url, 302, "", {"Location": "https://example.invalid"}, BytesIO())
        base, _, query = req.full_url.partition("?")
        params = {k: v[0] for k, v in parse_qs(query).items()}
        if "$skiptoken" in params:
            base, params = req.full_url, {}
        data = self.api.request("GET", base, params, dict(req.header_items()), timeout)
        result = BytesIO(json.dumps(data).encode())
        result.headers = {}
        return result

    def start(self):
        url = self.route.begin(PARTNER)
        self.api.query = query = parse_qs(urlsplit(url).query)
        scopes = {s.removeprefix("https://graph.microsoft.com/") for s in query["scope"][0].split()}
        assert scopes - {"openid", "offline_access", "profile"} == PARTNER
        assert not scopes.intersection(SCOPES)
        return dict(code="fictional", state=query["state"][0])

    def login(self):
        response = self.client.post(CALLBACK, data=self.start())
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.text == "Partner session ready"
        return self.route.reader


def test_http_roundtrip(monkeypatch):
    api = Pilot()
    browser = Browser(api, monkeypatch)
    reader = browser.login()
    for scope, _ in TARGETS:
        assert reader.read(scope.client).owner == scope.tenant
    assert api.codes == 1 and len(api.posts) == 2 and len(browser.sent) == 18


@pytest.mark.parametrize("case", ["get", "host", "query", "json", "duplicate", "large", "denied",
                                   "wrong_state", "expired", "replay", "wrong_scopes"])
def test_reject_callback(case, monkeypatch):
    api = Pilot()
    browser = Browser(api, monkeypatch)
    data = browser.start()
    client = browser.client
    if case == "get":
        reply = client.get(CALLBACK)
    elif case == "host":
        reply = client.post(CALLBACK, headers={"Host": "wrong.invalid"}, data=data)
    elif case == "query":
        reply = client.post(CALLBACK + "?code=fictional", data=data)
    elif case == "json":
        reply = client.post(CALLBACK, json=data)
    elif case == "duplicate":
        reply = client.post(CALLBACK, data=dict(data, code=["fictional", "other"]))
    else:
        if case == "large":
            data["code"] = "x" * 17000
        elif case == "denied":
            data["error"] = "consent_required"
        elif case == "wrong_state":
            data["state"] = "untrusted"
        elif case == "expired":
            from datetime import timedelta
            api.now += timedelta(minutes=5)
        elif case == "replay":
            assert client.post(CALLBACK, data=data).status_code == 200
        elif case == "wrong_scopes":
            api.partner_scope = " ".join(SCOPES)
        reply = client.post(CALLBACK, data=data)
    assert reply.status_code in (400, 405) and "fictional" not in reply.text
    assert not browser.sent and not api.posts
    assert api.codes == int(case in ("replay", "wrong_scopes"))
    assert (browser.route.reader is not None) == (case == "replay")


def test_no_redirect(monkeypatch):
    browser = Browser(Pilot(), monkeypatch)
    reader = browser.login()
    browser.redirect = True
    with pytest.raises(ConnectorTransportError):
        reader.read(TARGETS[0][0].client)
    assert len(browser.sent) == 1 and not browser.api.posts


@pytest.mark.parametrize("case", ["valid", "cross", "loop", "gone"])
def test_membership_paging(case, monkeypatch):
    api = Pilot()
    browser = Browser(api, monkeypatch)
    reader = browser.login()
    link = GRAPH + "me/memberOf?$skiptoken=2"
    api.graph[link] = api.members
    api.members = {"value": [], "@odata.nextLink": link}
    if case == "valid":
        assert reader.read(TARGETS[0][0].client)
        return
    if case == "cross":
        api.members["@odata.nextLink"] = "https://example.invalid"
    elif case == "loop":
        api.graph[link] = api.members
    else:
        original = api.request

        def revoke(*args):
            value = original(*args)
            if api.reads:
                api.graph[link] = {"value": []}
            return value
        api.request = revoke
    with pytest.raises(ValueError):
        reader.read(TARGETS[0][0].client)
    assert bool(api.posts) == (case == "gone")
