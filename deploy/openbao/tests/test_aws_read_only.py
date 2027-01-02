"""Offline one-read pilot. No real credentials, networking or policy writes."""
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from connectors.aws.roles_anywhere_read import LOGICAL_SECRET, SECRET_FIELDS
from connectors.core.openbao_secrets import OpenBaoSecretResolutionError, OpenBaoSecretResolver
from jason_runtime.aws_read_activation import SECRET_PATH

CONFIG = Path(__file__).resolve().parents[1] / "config"


def test_policy_exact_and_role_bounded():
    policy = (CONFIG/"jason-aws-read-only-policy.hcl").read_text()
    assert SECRET_PATH == "secret/data/connectors/aws/production/read-only"
    assert policy.split() == (f'path "{SECRET_PATH}" {{ capabilities = ["read"] }} '
                              'path "auth/token/revoke-self" { capabilities = ["update"] }').split()
    assert json.loads((CONFIG/"jason-aws-read-only-approle.json").read_text()) == dict(
        bind_secret_id=True, secret_id_ttl="24h", secret_id_num_uses=1,
        token_policies=["jason-aws-read-only"], token_no_default_policy=True,
        token_ttl="5m", token_max_ttl="5m", token_explicit_max_ttl="5m",
        token_num_uses=2, token_type="service")


@pytest.mark.parametrize("case", ["complete", "incomplete", "unrelated", "read_failed"])
def test_resolver_uses_dedicated_path_and_revokes(tmp_path, monkeypatch, case):
    role, secret = tmp_path/"role_id", tmp_path/"secret_id"
    for path in (role, secret):
        path.write_text("synthetic")
    resolver = OpenBaoSecretResolver(
        base_url="https://synthetic.invalid", role_id_path=role, secret_id_path=secret,
        mappings={LOGICAL_SECRET: SECRET_PATH}, allowed_fields={LOGICAL_SECRET: SECRET_FIELDS})
    calls = []
    def fake(*, method, path, **kwargs):
        calls.append((method, path))
        if path == "v1/auth/approle/login":
            return {"auth": {"client_token": "synthetic"}}
        if path == "v1/" + SECRET_PATH:
            if case == "read_failed":
                raise OpenBaoSecretResolutionError("synthetic read failure")
            row = dict.fromkeys(SECRET_FIELDS, "synthetic") if case == "complete" else {}
            return {"data": {"data": row}}
        assert path == "v1/auth/token/revoke-self"
        return {}
    monkeypatch.setattr(resolver, "_request_json", fake)
    ctx = SimpleNamespace(correlation_id="fixture")
    if case == "complete":
        assert set(resolver.resolve(LOGICAL_SECRET, ctx)) == {
            "certificate_pem", "private_key_pem", "certificate_sha256"}
    else:
        with pytest.raises(OpenBaoSecretResolutionError):
            resolver.resolve("other" if case == "unrelated" else LOGICAL_SECRET, ctx)
    assert calls == ([] if case == "unrelated" else [
        ("POST", "v1/auth/approle/login"), ("GET", "v1/" + SECRET_PATH),
        ("POST", "v1/auth/token/revoke-self")])
