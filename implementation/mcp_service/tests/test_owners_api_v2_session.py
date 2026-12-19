"""Isolated HTTP + MCP step-up. Synthetic in-memory issuer and provider only."""
import asyncio
from http.cookies import SimpleCookie
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from jason_mcp import server
from jason_runtime.owners_api_v2 import AOT_TENANT
from jason_runtime.owners_api_v2_authority import RootCustodiedOwnerV2Authority
from jason_runtime.owners_api_v2_oauth import ORIGIN
from connectors.core.openbao_secrets import OpenBaoSecretResolver


def request(url, origin="", body="", cookie=""):
    """Drive the real ASGI routes in memory with no test HTTP client dependency."""
    parsed = urlsplit(url)
    messages = []
    headers = {"host": parsed.netloc, "origin": origin, "cookie": cookie,
               "content-type": "application/x-www-form-urlencoded"}

    async def receive():
        return {"type": "http.request", "body": body.encode(), "more_body": False}

    async def send(message):
        messages.append(message)

    asyncio.run(server.app.router({
        "type": "http", "method": "POST" if origin else "GET",
        "scheme": "https", "path": parsed.path, "query_string": parsed.query.encode(),
        "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
    }, receive, send))
    return SimpleNamespace(status_code=messages[0]["status"],
                           headers={k.decode(): v.decode() for k, v in messages[0]["headers"]},
                           text=messages[-1]["body"].decode())


def test_owner_session_browser_and_provider_boundary(tmp_path, monkeypatch):
    # All keys, identities, audit data and provider responses are test-local.
    from jason_runtime.owners_api_v2 import AOT_OWNERS_GROUP, AOT_OWNERS_NAME
    oid = "00000000-1111-4222-8333-444444444444"
    client = "11111111-2222-4333-8444-555555555555"
    now = int(time.time())
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    policy = {"oauth_client_id": client}
    active = [None]
    reads = []
    directory = SimpleNamespace(
        read_group=lambda **kw: dict(id=AOT_OWNERS_GROUP, displayName=AOT_OWNERS_NAME,
                                    securityEnabled=True, mailEnabled=False,
                                    isAssignableToRole=False, groupTypes=[]),
        read_user=lambda **kw: dict(id=oid, accountEnabled=True),
        is_member=lambda **kw: True,
    )
    settings = SimpleNamespace(orchestration_events_db=tmp_path / "audit.sqlite3",
                               openbao_url="https://unused.invalid",
                               autotask_write_openbao_role_id_path=tmp_path / "unused-role",
                               autotask_write_openbao_secret_id_path=tmp_path / "unused-secret")
    monkeypatch.setattr(RootCustodiedOwnerV2Authority, "adopted", lambda self: active[0])
    monkeypatch.setattr(OpenBaoSecretResolver, "resolve", lambda *a, **kw: reads.append(1))
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(microsoft_owner_group_reader=directory))
    monkeypatch.setattr(server.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(server._entra_token_verifier, "_jwks", SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=signing.public_key())))
    common = dict(iss=server.JASON_ENTRA_ISSUER, tid=AOT_TENANT, oid=oid, sub="subject",
                  sid="one-session", iat=now, nbf=now - 5, exp=now + 300, ver="2.0")
    bearer = jwt.encode(dict(common, aud=server.JASON_ENTRA_CLIENT_ID, azp=client,
                             scp="Jason.Read"), signing, algorithm="RS256")
    monkeypatch.setattr(server, "get_access_token", lambda: SimpleNamespace(token=bearer))
    server._owners_v2_source_runtime.cache_clear()
    try:
        assert server.owners_api_v2_signin_link()["status"] == "unavailable"
        assert not settings.orchestration_events_db.exists()
        active[0] = policy
        # No trust in a chat-provided identity, another audience, or a broken signature.
        for change in ({"aud": client}, {"iss": "https://invalid.example"}, {"sid": None}):
            invalid = jwt.encode({**common, "azp": client, "scp": "Jason.Read",
                                  "aud": server.JASON_ENTRA_CLIENT_ID, **change},
                                 signing, algorithm="RS256")
            monkeypatch.setattr(server, "get_access_token", lambda: SimpleNamespace(token=invalid))
            assert server.owners_api_v2_signin_link()["status"] == "unavailable"
        monkeypatch.setattr(server, "get_access_token", lambda: SimpleNamespace(token=bearer))
        link = server.owners_api_v2_signin_link()["url"]
        assert server.owners_api_v2_activate()["status"] == "denied"
        assert request(link).status_code == 200
        assert request(link, "https://elsewhere.invalid").status_code == 403
        start = request(link, ORIGIN)
        assert start.status_code == 303
        cookie = start.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=none" in cookie
        query = parse_qs(urlsplit(start.headers["location"]).query)
        assert not {"prompt", "max_age"}.intersection(query)
        claims = dict(common, aud=client, nonce=query["nonce"][0])
        proof = jwt.encode(claims, signing, algorithm="RS256")
        callback = query["redirect_uri"][0]
        form = dict(state=query["state"][0], id_token=proof)
        headers = SimpleCookie(start.headers["set-cookie"])
        cookie = headers[server._V2_COOKIE].OutputString().split(";")[0]
        args = (callback, "https://login.microsoftonline.com", urlencode(form), cookie)
        assert request(callback).status_code == 405
        for invalid_body in (args[2] + "&state=duplicate", "x" * 24577):
            assert request(callback, args[1], invalid_body, cookie).status_code == 403
        for change in ({"iss": "https://invalid.example"}, {"aud": server.JASON_ENTRA_CLIENT_ID}, {}):
            wrong = jwt.encode({**claims, **change}, signing, algorithm="RS256")
            if not change:
                wrong = wrong.rsplit(".", 1)[0] + ".AAAA"
            assert server._owners_v2_source_runtime().handoff._verify(wrong) is None
        result = request(*args)
        assert result.status_code == 200 and proof not in result.text
        assert request(*args).status_code == 403
        assert server.owners_api_v2_activate() == {"adminMode": "active", "expiresInSeconds": 3600}
        runtime = server._owners_v2_source_runtime()
        runtime.gateway._providers["autotask"] = SimpleNamespace(
            discover=lambda **kw: [{"operationId": "fixture"}])
        assert server.owners_api_v2_discover_operations("autotask")["total"] == 1
        assert server.owners_api_v2_deactivate() == {"adminMode": "inactive"}
        assert server.owners_api_v2_discover_operations("autotask")["status"] == "denied"

        # A previous signed ID token is invalid even with a new state and cookie.
        retry = request(server.owners_api_v2_signin_link()["url"], ORIGIN)
        fresh = parse_qs(urlsplit(retry.headers["location"]).query)
        retry_form = urlencode({"state": fresh["state"][0], "id_token": proof})
        retry_cookie = retry.headers["set-cookie"].split(";")[0]
        denial = request(callback, args[1], retry_form, retry_cookie)
        assert denial.status_code == 403 and proof not in denial.text
        assert server.owners_api_v2_activate()["status"] == "denied"

        # A new deliberate confirmation may reuse the same Microsoft sign-in.
        again = request(server.owners_api_v2_signin_link()["url"], ORIGIN)
        next_query = parse_qs(urlsplit(again.headers["location"]).query)
        next_token = jwt.encode({**claims, "nonce": next_query["nonce"][0], "auth_time": now - 7200},
                                signing, algorithm="RS256")
        next_form = urlencode({"state": next_query["state"][0], "id_token": next_token})
        assert request(callback, args[1], next_form,
                       again.headers["set-cookie"].split(";")[0]).status_code == 200
        assert server.owners_api_v2_activate()["adminMode"] == "active"

        # Cached runtime bindings must never follow a different Root policy.
        active[0] = {**policy, "oauth_client_id": oid}
        assert server.owners_api_v2_signin_link()["status"] == "unavailable"
        assert reads == []
    finally:
        server._owners_v2_source_runtime.cache_clear()
