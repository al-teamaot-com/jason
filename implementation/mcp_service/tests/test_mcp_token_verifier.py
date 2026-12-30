"""An Entra signing-key refresh must not stall unrelated MCP requests."""
import asyncio
from threading import Event
import time
from types import SimpleNamespace

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from jason_mcp import server


def test_slow_lookup_is_isolated_and_every_token_is_verified(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = server.EntraTokenVerifier()
    now = int(time.time())
    claims = dict(tid=server.JASON_ENTRA_TENANT_ID, oid="fixture", aud=server.JASON_ENTRA_CLIENT_ID,
                  iss=server.JASON_ENTRA_ISSUER, scp=server.JASON_REQUIRED_SCOPE,
                  iat=now, nbf=now, exp=now + 600)

    def token(**changes):
        return jwt.encode({**claims, **changes}, key, algorithm="RS256")

    async def run():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), Event()
        pending = token(oid="pending")

        def lookup(raw):
            if raw == pending:
                loop.call_soon_threadsafe(started.set)
                release.wait(timeout=3)
                raise TimeoutError("synthetic signing-key timeout")
            return SimpleNamespace(key=key.public_key())

        monkeypatch.setattr(verifier._jwks, "get_signing_key_from_jwt", lookup)
        slow = asyncio.create_task(verifier.verify_token(pending))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            valid = await verifier.verify_token(token())
            assert valid.claims == {"tid": claims["tid"], "oid": "fixture"}
            assert not slow.done(), "one signing-key lookup stalled the event loop"
        finally:
            release.set()
        assert await slow is None
        foreign = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        wrong_signature = jwt.encode(claims, foreign, algorithm="RS256")
        for invalid in (wrong_signature, token(exp=now - 120), token(aud="other"), token(tid="other"),
                        token(iss="other"), token(scp="other"), "not-a-token"):
            assert await verifier.verify_token(invalid) is None

    asyncio.run(run())
