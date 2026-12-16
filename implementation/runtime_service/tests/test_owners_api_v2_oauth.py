"""Owners API V2 browser/MCP independent verified-identity handoff tests."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import secrets
from urllib.parse import urlencode

import pytest

from orchestrator.event_store import SQLiteOrchestrationEventStore
from jason_runtime.owners_api_v2 import OwnerAdminModeGateway, AOT_TENANT
from jason_runtime.owners_api_v2_bridge import OwnerV2SessionBridge
from jason_runtime.owners_api_v2_handoff import OwnerV2MfaBrowserHandoff
from jason_runtime.owners_api_v2_oauth import OwnerV2BrowserOAuth
from jason_runtime.owners_api_v2_step_up import FreshEntraMfaStepUp
from test_owners_api_v2 import (
    AL, OTHER, FakeSignedEntra, FakeAudit, FakeDirectory, FakeProvider,
)

CLIENT = "9bdefd9b-df74-4ac7-801b-8aa610366901"


class SignedMcp(FakeSignedEntra):
    def verify_signed_claims(self, bearer_token):
        claims = super().verify_signed_claims(bearer_token)
        if claims is not None:
            claims["azp"] = CLIENT
        return claims


REDIRECT = "https://mcp-jason.teamaot.com/owner-api-v2/callback"
SCOPE = "api://9b9996e9-5c34-48b7-948c-f44f89352f89/Jason.Read"


class FakeEntraJwt:
    def __init__(self):
        self.claims = {
            "tid": AOT_TENANT, "oid": AL, "azp": CLIENT, "scp": "Jason.Read",
            "amr": ["mfa"], "auth_time": 1950, "iat": 1970,
            "exp": 2600,
        }

    def verify_signed_claims(self, token):
        return deepcopy(self.claims) if token == "signed-browser-access-token" else None


class FakeMsal:
    def __init__(self):
        self.calls = []
        self.response_oid = AL
        self.response_nonce_wrong = False
        self.return_access_token = "signed-browser-access-token"

    def initiate_auth_code_flow(self, scopes, *, redirect_uri, **kwargs):
        self.calls.append(("start", scopes, redirect_uri, kwargs))
        state, nonce = secrets.token_urlsafe(30), secrets.token_urlsafe(30)
        query = urlencode({
            "client_id": CLIENT, "state": state, "redirect_uri": redirect_uri,
            "nonce": sha256(nonce.encode("ascii")).hexdigest(),
            "prompt": kwargs["prompt"], "code_challenge_method": "S256",
            "code_challenge": secrets.token_urlsafe(32),
        })
        return {
            "auth_uri": (f"https://login.microsoftonline.com/{AOT_TENANT}"
                         f"/oauth2/v2.0/authorize?{query}"),
            "state": state, "nonce": nonce,
        }

    def acquire_token_by_auth_code_flow(self, flow, auth_response, **kwargs):
        self.calls.append(("exchange", flow["state"], auth_response, kwargs))
        if auth_response.get("code") != "valid-code":
            return {"error": "invalid_grant"}
        return {
            "access_token": self.return_access_token,
            "id_token_claims": {
                "tid": AOT_TENANT,
                "oid": self.response_oid,
                "nonce": (flow["nonce"] if self.response_nonce_wrong else
                          sha256(flow["nonce"].encode("ascii")).hexdigest()),
            },
        }


def fixture(tmp_path, *, enabled=True):
    now = [2000.]
    audit_store = SQLiteOrchestrationEventStore(tmp_path / "mfa.sqlite3")
    verifier = FakeEntraJwt()
    handoff = OwnerV2MfaBrowserHandoff(
        signed_tokens=verifier,
        fresh_mfa=FreshEntraMfaStepUp(
            signed_tokens=verifier, spent_proofs=audit_store,
        ),
        clock=lambda: now[0],
    )
    msal = FakeMsal()
    authority = [enabled]
    browser = OwnerV2BrowserOAuth(
        client=msal, client_id=CLIENT, scopes=(SCOPE,),
        redirect_uri=REDIRECT, verifier=verifier,
        handoff=handoff, authority_enabled=lambda: authority[0],
        clock=lambda: now[0],
    )
    gateway = OwnerAdminModeGateway(
        signed_tokens=SignedMcp(), step_up=handoff,
        directory=FakeDirectory(),
        providers={"autotask": FakeProvider()},
        audit=FakeAudit(), authority_enabled=lambda: authority[0],
        clock=lambda: now[0],
    )
    bridge = OwnerV2SessionBridge(gateway)
    return browser, msal, verifier, handoff, bridge, now, authority, audit_store


def complete(browser):
    url, cookie = browser.start()
    assert "login.microsoftonline.com" in url
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(url).query)["state"][0]
    result = browser.complete(
        callback={"state": state, "code": "valid-code"},
        csrf_cookie=cookie,
    )
    assert result == {"status": "identity_verified", "next": "activate_in_chat"}
    return state, cookie


def test_only_browser_proof_and_same_signed_mcp_user_activate(tmp_path):
    browser, msal, verifier, handoff, bridge, now, _, store = fixture(tmp_path)
    complete(browser)
    assert msal.calls[-1][0] == "exchange"
    with pytest.raises(PermissionError, match="BROWSER_SIGNIN_REQUIRED"):
        bridge.activate_after_browser_signin(
            bearer_token="signed-other", handoff=handoff)
    with pytest.raises(PermissionError, match="BROWSER_SIGNIN_REQUIRED"):
        handoff.claim_for_authenticated_mcp(
            tenant_id=AOT_TENANT, user_oid=AL, oauth_client_id=OTHER)
    result = bridge.activate_after_browser_signin(
        bearer_token="signed-al", handoff=handoff)
    assert result == {"adminMode": "active", "expiresInSeconds": 3600}
    assert "signed-browser-access-token" not in str(result)
    assert "valid-code" not in str(result)
    assert bridge.discover(bearer_token="signed-al",
                           provider_name="autotask") == [
                               {"operationId": "new_vendor_op"}]
    with pytest.raises(PermissionError, match="BROWSER_SIGNIN_REQUIRED"):
        bridge.activate_after_browser_signin(
            bearer_token="signed-al", handoff=handoff)
    assert len(bridge.gateway._leases) == 1
    store.close()


def test_default_off_cannot_serve_entra_redirect_or_callback(tmp_path):
    browser, msal, _, _, _, _, authority, store = fixture(
        tmp_path, enabled=False)
    with pytest.raises(PermissionError, match="NOT_ENABLED"):
        browser.start()
    assert not msal.calls
    authority[0] = True
    url, cookie = browser.start()
    authority[0] = False
    with pytest.raises(PermissionError, match="NOT_ENABLED"):
        browser.complete(callback={"state": "anything", "code": "x"},
                         csrf_cookie=cookie)
    store.close()


def test_oauth_callback_requires_fresh_single_use_state_and_csrf_cookie(tmp_path):
    browser, msal, _, _, _, _, _, store = fixture(tmp_path)
    url, cookie = browser.start()
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(url).query)["state"][0]
    with pytest.raises(PermissionError, match="STATE_OR_CODE_INVALID"):
        browser.complete(
            callback={"state": "wrong", "code": "valid-code"},
            csrf_cookie=cookie)
    with pytest.raises(PermissionError, match="STATE_OR_CODE_INVALID"):
        browser.complete(callback={"state": state, "code": "valid-code"},
                         csrf_cookie=cookie)
    assert not any(x[0] == "exchange" for x in msal.calls)
    store.close()


def test_oauth_callback_state_timeout_and_replay_denied(tmp_path):
    browser, msal, _, _, _, now, _, store = fixture(tmp_path)
    url, cookie = browser.start()
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(url).query)["state"][0]
    now[0] += 300.
    with pytest.raises(PermissionError, match="STATE_OR_CODE_INVALID"):
        browser.complete(
            callback={"state": state, "code": "valid-code"},
            csrf_cookie=cookie)
    now[0] = 2000.
    state, cookie = complete(browser)
    with pytest.raises(PermissionError, match="STATE_OR_CODE_INVALID"):
        browser.complete(
            callback={"state": state, "code": "valid-code"},
            csrf_cookie=cookie)
    store.close()


@pytest.mark.parametrize("change", [
    ("oid", OTHER), ("tid", OTHER), ("amr", ["pwd"]),
    ("auth_time", 1500), ("azp", OTHER), ("scp", "Other.Scope"),
])
def test_wrong_signed_browser_identity_or_missing_fresh_mfa_fails(
    tmp_path, change):
    browser, msal, verifier, handoff, _, _, _, store = fixture(tmp_path)
    setattr(verifier, "_ignored", None)
    verifier.claims[change[0]] = change[1]
    with pytest.raises(PermissionError):
        complete(browser)
    with pytest.raises(PermissionError, match="BROWSER_SIGNIN_REQUIRED"):
        handoff.claim_for_authenticated_mcp(
            tenant_id=AOT_TENANT, user_oid=AL, oauth_client_id=CLIENT)
    store.close()


def test_oauth_nonce_user_mismatch_and_unsigned_response_never_activate(tmp_path):
    browser, msal, verifier, handoff, _, _, _, store = fixture(tmp_path)
    msal.response_nonce_wrong = True
    with pytest.raises(PermissionError, match="OIDC_BINDING_INVALID"):
        complete(browser)
    msal.response_nonce_wrong = False
    msal.response_oid = OTHER
    with pytest.raises(PermissionError, match="OIDC_BINDING_INVALID"):
        complete(browser)
    msal.response_oid = AL
    msal.return_access_token = "not-signed"
    with pytest.raises(PermissionError, match="OIDC_BINDING_INVALID"):
        complete(browser)
    store.close()


def test_pending_browser_authorization_state_is_bounded_and_expires(tmp_path):
    browser, msal, _, _, _, now, _, store = fixture(tmp_path)
    for _ in range(100):
        browser.start()
    assert len(browser._flows) == 100
    with pytest.raises(PermissionError, match="SIGNIN_CAPACITY"):
        browser.start()
    now[0] += 300.
    browser.start()
    assert len(browser._flows) == 1
    store.close()


def test_claimed_mfa_cannot_be_swapped_to_another_client_or_replayed(tmp_path):
    browser, _, _, handoff, _, now, _, store = fixture(tmp_path)
    complete(browser)
    proof = handoff.claim_for_authenticated_mcp(
        tenant_id=AOT_TENANT, user_oid=AL, oauth_client_id=CLIENT)
    for client in (OTHER, CLIENT):
        assert not handoff.consume(
            proof=proof, tenant_id=AOT_TENANT, user_oid=AL,
            oauth_client_id=client, now=now[0])
    store.close()
