"""Isolated same-session Owner confirmation, with no tenant, credential or provider access."""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from orchestrator.event_store import SQLiteOrchestrationEventStore
from jason_runtime.owners_api_v2 import OwnerAdminModeGateway, AOT_TENANT
from jason_runtime.owners_api_v2_bridge import OwnerV2SessionBridge
from jason_runtime.owners_api_v2_oauth import OwnerV2BrowserOAuth, CALLBACK
from jason_runtime.owners_api_v2_audit import OwnerV2DurableAudit
from test_owners_api_v2 import AL, OTHER, FakeSignedEntra, FakeDirectory, FakeProvider

CLIENT = "11111111-2222-4333-8444-555555555555"


class SignedMcp(FakeSignedEntra):
    def verify_signed_claims(self, token):
        claims = super().verify_signed_claims("signed-al" if token in
                                             ("refreshed", "different", "missing") else token)
        if claims:
            claims.update(azp=CLIENT)
            if token == "different":
                claims["sid"] = "other"
            if token == "missing":
                del claims["sid"]
        return claims


@pytest.fixture
def env(tmp_path):
    db = SQLiteOrchestrationEventStore(tmp_path / "events.db")
    e = SimpleNamespace(now=2000, enabled=True, directory=FakeDirectory(), provider=FakeProvider())
    e.db = db
    e.claims = dict(tid=AOT_TENANT, oid=AL, sub="opaque", aud=CLIENT, ver="2.0",
                    sid="signed-session", nbf=1900,
                    iat=1980, exp=2500)
    e.flow = OwnerV2BrowserOAuth(
        client_id=CLIENT, events=db, clock=lambda: e.now,
        authority_enabled=lambda: e.enabled,
        verify_id_token=lambda token: e.claims if token == "signed-id" else None,
    )
    e.gateway = OwnerAdminModeGateway(
        signed_tokens=SignedMcp(), step_up=e.flow, directory=e.directory,
        providers={"autotask": e.provider}, audit=OwnerV2DurableAudit(db),
        authority_enabled=lambda: e.enabled, clock=lambda: e.now,
    )
    e.bridge = OwnerV2SessionBridge(e.gateway)
    e.activate = lambda token="signed-al": e.bridge.activate_after_browser_signin(
        bearer_token=token, handoff=e.flow)
    e.read = lambda token="signed-al": e.bridge.discover(bearer_token=token, provider_name="autotask")
    link = e.flow.offer(e.gateway._subject("signed-al"))
    e.ticket = parse_qs(urlsplit(link).query)["ticket"][0]
    url, e.cookie = e.flow.start(e.ticket)
    assert urlsplit(url).hostname == "login.microsoftonline.com"
    query = parse_qs(urlsplit(url).query)
    assert query["response_type"] == ["id_token"] and query["response_mode"] == ["form_post"]
    assert query["scope"] == ["openid profile"] and query["redirect_uri"] == [CALLBACK]
    assert query["client_id"] == [CLIENT] and "client_secret" not in query
    assert "prompt" not in query and "max_age" not in query
    assert all(name not in query["claims"][0] for name in ("auth_time", "amr", "acrs"))
    e.claims["nonce"] = query["nonce"][0]
    e.form = dict(state=query["state"][0], id_token="signed-id")
    e.finish = lambda: e.flow.complete(callback=e.form, csrf_cookie=e.cookie)
    yield e
    db.close()


def test_same_session_only_one_interactive_activation_and_no_renewal(env):
    with pytest.raises(PermissionError):
        env.activate()
    assert env.finish() == {"status": "identity_verified", "next": "activate_in_chat"}
    for token in ("signed-other", "different", "signed-bad-scope", "missing", "unsigned"):
        with pytest.raises(PermissionError):
            env.activate(token)
    assert env.activate("refreshed") == {"adminMode": "active", "expiresInSeconds": 3600}
    for retry in (env.finish, env.activate, lambda: env.flow.start(env.ticket),
                  lambda: env.read("different")):
        with pytest.raises(PermissionError):
            retry()
    assert env.read() == [{"operationId": "new_vendor_op"}]
    env.now += 3599
    assert env.read("refreshed")
    env.now += 1
    with pytest.raises(PermissionError):
        env.read()
    assert len(env.provider.calls) == 2


@pytest.mark.parametrize("change", [
    {"sid": "different"}, {"sid": None}, {"tid": OTHER}, {"oid": OTHER},
    {"aud": OTHER}, {"azp": OTHER}, {"nonce": "fake"}, {"sub": ""},
    {"iat": 1699}, {"nbf": 2020}, {"exp": 1999},
    {"iat": 2001}, {"iat": None}, {"scp": "Jason.Read"},
])
def test_wrong_or_stale_proof_denied(env, change):
    env.claims.update(change)
    with pytest.raises(PermissionError):
        env.finish()
    with pytest.raises(PermissionError):
        env.activate()
    assert not env.provider.calls


@pytest.mark.parametrize("change", [
    {"error": "interaction_required"}, {"error": "access_denied"},
    {"state": "wrong"}, {"error": "denied"}, {"id_token": "untrusted"}, {"code": "bad"},
])
def test_untrusted_callback_cannot_be_retried(env, change):
    original = env.form.copy()
    env.form.update(change)
    with pytest.raises(PermissionError):
        env.finish()
    env.form = original
    with pytest.raises(PermissionError):
        env.finish()


def test_browser_cookie_and_flow_deadline(env):
    with pytest.raises(PermissionError):
        env.flow.complete(callback=env.form, csrf_cookie="wrong")
    env.now += 300
    with pytest.raises(PermissionError):
        env.finish()


@pytest.mark.parametrize("change", ["revoked", "disabled", "stale", "expired", "root"])
def test_changes_before_activation_fail_closed(env, change):
    env.claims.update(iat=1701 if change == "stale" else 1950,
                      exp=2001 if change == "expired" else 2500)
    env.finish()
    if change == "revoked":
        env.directory.member = False
    elif change == "disabled":
        env.directory.enabled = False
    elif change == "root":
        env.enabled = False
    else:
        env.now += 1
    with pytest.raises(PermissionError):
        env.activate()
    assert not env.provider.calls


def test_integrated_signed_step_up_server_lease_and_durable_audit(env):
    env.finish()
    bridge, store = env.bridge, env.db
    activation = env.activate()
    assert activation == {"adminMode": "active", "expiresInSeconds": 3600}
    response = bridge.execute(
        bearer_token="signed-al", provider_name="autotask",
        operation_id="Company_Read", arguments={"path_arguments": {"id": 1}})
    assert response == {"providerResponse": {"verified": "provider only"}}
    assert bridge.deactivate(bearer_token="signed-al") == {
        "adminMode": "inactive"}
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Read", arguments={})
    with pytest.raises(PermissionError, match="SIGNIN_REQUIRED"):
        env.activate()
    events = store._connection.execute(
        "SELECT event_type, payload FROM orchestration_events"
    ).fetchall()
    assert {r["event_type"] for r in events} == {
        "owner_v2.confirmation.proof_consumed", "owner_v2.session.activated",
        "owner_v2.operation.requested", "owner_v2.operation.response_received",
        "owner_v2.session.deactivated",
    }
    for value in ("signed-id", "signed-al", env.cookie, env.claims["nonce"]):
        assert all(value not in r["payload"] for r in events)


def test_explicit_exit_invalidates_pending_sign_in(env):
    env.finish()
    env.flow.cancel(env.gateway._subject("signed-al"))
    with pytest.raises(PermissionError):
        env.activate()



@pytest.mark.parametrize("sign_in", [
    {}, {"auth_time": 10}, {"amr": ["pwd"]}, {"amr": ["pwd", "mfa"], "auth_time": 100},
])
def test_normal_entra_signin_accepts_existing_sso_and_microsoft_mfa(env, sign_in):
    env.claims.update(sign_in)
    env.finish()
    assert env.activate()["adminMode"] == "active"
    assert env.read() and env.read()
    assert env.bridge.deactivate(bearer_token="signed-al") == {"adminMode": "inactive"}
