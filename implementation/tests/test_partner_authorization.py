"""No network, real tokens, or portal actions. Exercise MSAL's code and refresh flows."""
import base64
import hashlib
import json
import time
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from msal import TokenCache

from orchestrator.partner_authorization import Binding, PARTNER, GRAPH, PartnerAuthorization
from test_partner_licensing import ACCOUNT, APP, HOME, HOST, NOW, Offline, SCOPES, TARGETS, USER, response

GROUP = "dddddddd-aaaa-bbbb-cccc-111111111111"
ROLE = "eeeeeeee-aaaa-bbbb-cccc-111111111111"
REDIRECT = "https://partner.example.test/oauth/microsoft/partner/callback"


def encode(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class Pilot(Offline):
    def __init__(self, targets=TARGETS):
        super().__init__(targets)
        self.partner = self.factory(client_id=APP.application_id, authority=HOST + HOME,
                                    token_cache=TokenCache())
        self.now = NOW
        self.codes = 0
        self.claims = {}
        self.graph = {}
        self.members = {"value": [{"@odata.type": "#microsoft.graph.group", "id": GROUP}]}
        self.partner_scope = "User.Read DelegatedAdminRelationship.Read.All"
        bindings = []
        for s, domain in targets:
            rid = "rel-" + s.client
            bindings.append(Binding(s, domain, rid, GROUP, ROLE))
            details = dict(unifiedRoles=[dict(roleDefinitionId=ROLE)])
            rel = dict(id=rid, status="active", customer=dict(tenantId=s.tenant),
                       endDateTime=(NOW + timedelta(days=1)).isoformat(), accessDetails=details)
            assignment = dict(status="active", accessDetails=details, accessContainer=dict(
                accessContainerId=GROUP, accessContainerType="securityGroup"))
            path = "https://graph.microsoft.com/v1.0/tenantRelationships/delegatedAdminRelationships/" + rid
            self.graph[path] = rel
            self.graph[path + "/accessAssignments"] = dict(value=[assignment])
        self.auth = PartnerAuthorization(self.partner, USER, HOME, APP.application_id, bindings,
                                         clock=lambda: self.now)

    def request(self, method, url, params, headers, timeout_seconds):
        if headers["Authorization"] != "Bearer home":
            return super().request(method, url, params, headers, timeout_seconds)
        assert method == "GET" and url.startswith(GRAPH)
        if url == GRAPH + "me/memberOf":
            assert params == {"$select": "id"}
            return self.members
        return self.graph[url]

    def start(self):
        url = self.auth.begin(REDIRECT, PARTNER)
        assert url.split("?")[0] == HOST + HOME + "/oauth2/v2.0/authorize"
        self.query = parse_qs(urlsplit(url).query)
        assert self.query["prompt"] == ["none"] and self.query["redirect_uri"] == [REDIRECT]
        assert self.query["response_mode"] == ["form_post"]
        assert self.query["code_challenge_method"] == ["S256"]
        return dict(state=self.query["state"][0], code="fictional")

    def post(self, url, data, **kwargs):
        if data["grant_type"] != "authorization_code":
            return super().post(url, data, **kwargs)
        assert url == HOST + HOME + "/oauth2/v2.0/token" and data["code"] == "fictional"
        challenge = hashlib.sha256(data["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(challenge).decode().rstrip("=") == self.query["code_challenge"][0]
        self.codes += 1
        now = int(time.time())
        claims = dict(tid=HOME, oid=USER, sub=USER, aud=APP.application_id, iss=HOST + HOME + "/v2.0",
                      amr=["mfa"], iat=now, exp=now+3600, nonce=self.query["nonce"][0])
        claims.update(self.claims)
        token = encode({"alg": "RS256"}) + "." + encode(claims) + ".offline"
        return response(dict(client_info=encode(dict(uid=USER, utid=HOME)), id_token=token,
                             access_token="home", refresh_token="offline-only", expires_in=3600,
                             scope=self.partner_scope, token_type="Bearer"))

    def login(self):
        return self.auth.complete(self.start(), self.factory, self)


def test_one_session_two_customers():
    api = Pilot()
    reader = api.login()
    cycle = [*TARGETS, TARGETS[0]]
    for scope, _ in cycle:
        assert reader.read(scope.client).owner == scope.tenant
    assert api.codes == 1 and api.posts == [s.tenant for s, _ in cycle]


@pytest.mark.parametrize("claims", [dict(amr=[]), dict(amr="mfa"), dict(oid=GROUP), dict(tid=GROUP),
                                   dict(nonce="wrong"), dict(aud=GROUP)])
def test_identity(claims):
    api = Pilot()
    api.claims = claims
    with pytest.raises((ValueError, PermissionError, RuntimeError)):
        api.login()
    assert not api.auth.ready and not api.posts and not api.reads


@pytest.mark.parametrize("case", ["state", "expired", "consent_required", "interaction_required"])
def test_single_use_callback(case):
    api = Pilot()
    callback = api.start()
    if case == "state":
        callback["state"] = "bad"
    elif case == "expired":
        api.now += timedelta(minutes=5)
    else:
        callback = dict(error=case, state=callback["state"])
    with pytest.raises((ValueError, PermissionError)):
        api.auth.complete(callback, api.factory, api)
    with pytest.raises(ValueError):
        api.auth.complete(callback, api.factory, api)
    assert not api.codes and not api.posts and not api.reads


def test_current_application_only():
    api = Pilot()
    with pytest.raises(PermissionError):
        api.auth.begin(REDIRECT, frozenset())
    assert not api.auth.pending and not api.codes and not api.posts


@pytest.mark.parametrize("case", ["relationship", "customer", "role", "assignment", "group", "type",
                                   "expiry", "expired", "page", "wrong_role", "missing"])
def test_gdap(case):
    api = Pilot()
    reader = api.login()
    rel, page = list(api.graph.values())[:2]
    row = page["value"][0]
    if case == "relationship":
        rel["id"] = "other"
    elif case == "customer":
        rel["customer"]["tenantId"] = GROUP
    elif case == "role":
        rel["accessDetails"] = dict(unifiedRoles=[])
    elif case == "assignment":
        row["status"] = "deleted"
    elif case == "group":
        row["accessContainer"]["accessContainerId"] = HOME
    elif case == "type":
        row["accessContainer"]["accessContainerType"] = "user"
    elif case == "expiry":
        rel["endDateTime"] = NOW.isoformat()
    elif case == "expired":
        rel["status"] = "expired"
    elif case == "page":
        page["value"] = []
        page["@odata.nextLink"] = "https://example.invalid"
    elif case == "wrong_role":
        row["accessDetails"] = dict(unifiedRoles=[dict(roleDefinitionId=GROUP)])
    else:
        page["value"] = []
    with pytest.raises((PermissionError, ValueError)):
        reader.read(TARGETS[0][0].client)
    assert not api.posts and not api.reads
    assert reader.read(TARGETS[1][0].client).owner == TARGETS[1][0].tenant


@pytest.mark.parametrize("change", ["removed", "type", "wrong", "expired", "consent", "scope", "gdap", "app"])
def test_revocation(change):
    api = Pilot()
    reader = api.login()
    client = TARGETS[0][0].client
    reader.read(client)
    previous = list(api.reads)
    if change == "removed":
        api.members["value"].clear()
    elif change == "type":
        api.members["value"][0]["@odata.type"] = "#microsoft.graph.directoryRole"
    elif change == "wrong":
        api.members["value"][0]["id"] = USER
    elif change == "expired":
        api.now += timedelta(hours=1)
    elif change == "consent":
        api.reply = {"error": "consent_required"}
    elif change == "scope":
        api.reply = {"scope": api.partner_scope}
    elif change == "gdap":
        next(iter(api.graph.values()))["status"] = "terminated"
    else:
        api.partner.client_id = GROUP
    with pytest.raises(PermissionError):
        reader.read(client)
    assert api.reads == previous


@pytest.mark.parametrize("uri", ["", "http://example.test/", "https://@example.test/", "https://example.test/#bad"])
def test_redirect(uri):
    api = Pilot()
    with pytest.raises(ValueError):
        api.auth.begin(uri, PARTNER)
    assert not api.auth.pending


def test_success_is_single_use():
    api = Pilot()
    callback = api.start()
    api.auth.complete(callback, api.factory, api)
    with pytest.raises(ValueError):
        api.auth.complete(callback, api.factory, api)
    assert api.codes == 1


@pytest.mark.parametrize("field", ["tenant", "client", "domain", "relationship_id", "path"])
def test_mapping(field):
    api = Pilot()
    first, second = api.auth.bindings.values()
    if field in {"tenant", "client"}:
        second = replace(second, scope=replace(second.scope, **{field: getattr(first.scope, field)}))
    elif field == "path":
        second = replace(second, relationship_id="../users")
    else:
        second = replace(second, **{field: getattr(first, field)})
    with pytest.raises(ValueError):
        PartnerAuthorization(api.partner, USER, HOME, APP.application_id, [first, second])
    assert not api.codes and not api.posts
