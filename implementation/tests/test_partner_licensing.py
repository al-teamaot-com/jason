"""Exercise the installed MSAL library entirely offline with fictional data."""
import base64
import json
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from msal import ConfidentialClientApplication, TokenCache
from requests import Response

from orchestrator.partner_licensing import PartnerAccess, PartnerLicensing
from test_microsoft_license_binding import A, APP, B, NOW, TARGETS, example_graph

HOME = "33333333-2222-4444-aaaa-555555555555"
USER = "77777777-2222-4444-aaaa-555555555555"
ACCOUNT = USER + "." + HOME
HOST = "https://login.microsoftonline.com/"
SCOPES = frozenset({"User.Read.All", "Organization.Read.All"})


def response(body, status=200):
    result = Response()
    result.status_code = status
    result._content = json.dumps(body).encode()
    return result


class Offline:
    def __init__(self, targets=TARGETS):
        self.grants = {s.client: PartnerAccess(s, d, HOME, ACCOUNT, APP.application_id,
                       "active", NOW + timedelta(days=1), True, SCOPES) for s, d in targets}
        self.records = {s.tenant: example_graph(s, d) for s, d in targets}
        self.posts, self.reads = [], []
        self.reply = {"scope": "User.Read.All Organization.Read.All"}
        cache = TokenCache()
        info = base64.urlsafe_b64encode(json.dumps(dict(uid=USER, utid=HOME)).encode()).decode()
        cache.add(dict(client_id=APP.application_id, scope=list(SCOPES),
                       token_endpoint=HOST + HOME + "/oauth2/v2.0/token",
                       response=dict(client_info=info, refresh_token="offline-only",
                                     token_type="Bearer", access_token="home", expires_in=3600),
                       grant_type="authorization_code"))
        self.partner = self.factory(client_id=APP.application_id, authority=HOST + HOME,
                                    token_cache=cache)
        self.reader = PartnerLicensing(self.partner, ACCOUNT, self.factory, self.grants.get,
                                       self, clock=lambda: NOW)

    def factory(self, **kwargs):
        return ConfidentialClientApplication(**kwargs, client_credential="offline-only",
                                             instance_discovery=False, http_client=self)

    def get(self, url, **kwargs):
        assert url.startswith(HOST)
        if "/discovery/instance" in url:
            return response(dict(metadata=[]))
        base = url.split("/v2.0/.well-known/")[0]
        assert base.split("/")[-1] in {HOME, *self.records}
        return response(dict(authorization_endpoint=base + "/oauth2/v2.0/authorize",
                             token_endpoint=base + "/oauth2/v2.0/token", issuer=base + "/v2.0"))

    def post(self, url, data, **kwargs):
        tenant = urlsplit(url).path.split("/")[1]
        assert tenant in self.records and url == HOST + tenant + "/oauth2/v2.0/token"
        assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "offline-only"
        assert data["client_id"] == APP.application_id
        assert {s for s in data["scope"].split() if s.startswith("https:")} == {
            "https://graph.microsoft.com/" + s for s in SCOPES}
        self.posts.append(tenant)
        if "error" in self.reply:
            return response(self.reply, 400)
        return response(dict(access_token=tenant, expires_in=3600, token_type="Bearer", **self.reply))

    def request(self, method, url, params, headers, timeout_seconds):
        assert method == "GET" and url.startswith("https://graph.microsoft.com/v1.0/")
        tenant = headers["Authorization"].removeprefix("Bearer ")
        resource = url.split("/v1.0/")[1]
        self.reads.append((tenant, resource))
        return self.records[tenant][resource]


def test_same_home_account_distinct_authorities():
    api = Offline()
    for s in (A, B, A):
        assert api.reader.read(s.client).owner == s.tenant
        assert api.reads[-3:] == [(s.tenant, r) for r in ("organization", "users", "subscribedSkus")]
    assert api.posts == [A.tenant, B.tenant, A.tenant]


@pytest.mark.parametrize("change", [
    dict(scope=B), dict(role_assigned=False), dict(expires_at=NOW), dict(relationship_status="pending"),
    dict(home_account_id="other"), dict(app_id=HOME), dict(partner_tenant=A.tenant),
    dict(delegated_scopes=frozenset({"User.Read.All"})),
])
def test_invalid_relationship(change):
    api = Offline()
    api.grants[A.client] = replace(api.grants[A.client], **change)
    with pytest.raises(PermissionError):
        api.reader.read(A.client)
    assert not api.posts and not api.reads


@pytest.mark.parametrize("reply", [
    dict(error="interaction_required"), dict(error="invalid_grant"), dict(scope="User.Read.All"),
    dict(scope="Organization.Read.All User.Read.All User.ReadWrite.All"),
])
def test_token_denied(reply):
    api = Offline()
    api.reply = reply
    with pytest.raises(PermissionError):
        api.reader.read(A.client)
    assert not api.reads


def test_empty_cache():
    api = Offline()
    api.partner.token_cache = TokenCache()
    with pytest.raises(PermissionError):
        api.reader.read(A.client)
    assert not api.posts and not api.reads


def test_wrong_directory():
    api = Offline()
    api.records[A.tenant] = api.records[B.tenant]
    with pytest.raises(ValueError):
        api.reader.read(A.client)
    assert api.reads == [(A.tenant, "organization")]


def test_revocation_during_read():
    api = Offline()
    api.reader.access_for = lambda key: None if api.reads else api.grants[key]
    with pytest.raises(ValueError):
        api.reader.read(A.client)


def test_inconsistent_counts():
    api = Offline()
    api.records[A.tenant]["subscribedSkus"]["value"][0]["consumedUnits"] += 1
    with pytest.raises(ValueError):
        api.reader.read(A.client)


def test_wrong_authority_factory():
    api = Offline()
    api.reader.factory = lambda **kwargs: api.partner
    with pytest.raises(ValueError):
        api.reader.read(A.client)
    assert not api.posts and not api.reads
