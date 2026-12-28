"""Synthetic scope checks only; no live credentials, network, or Root effects."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from tools.partner_preprod_provisioning import prepare_scope

HOME = "00000000-0000-0000-0000-000000000001"
APP = "00000000-0000-0000-0000-000000000002"
TENANT_A = "00000000-0000-0000-0000-000000000003"
TENANT_B = "00000000-0000-0000-0000-000000000004"
GROUP = "00000000-0000-0000-0000-000000000005"
PROD = "https://production.example.test"
ORIGIN = "https://isolated.example.test"


@pytest.fixture
def scope(tmp_path):
    now = datetime.now(timezone.utc)
    approved = {"client-a": TENANT_A, "client-b": TENANT_B}
    cfg = dict(home=HOME, application=APP, account="internal", thumbprint="A"*40,
               approved=deepcopy(approved), clients=[
                   dict(client=c, tenant=t, domain=c+".example.test",
                        relationship="relationship-"+c, group=GROUP)
                   for c, t in approved.items()],
               start=(now-timedelta(seconds=1)).isoformat(),
               end=(now+timedelta(minutes=10)).isoformat())
    graph, autotask = (tmp_path / name for name in ("graph", "autotask"))
    for root in (graph, autotask):
        root.mkdir(mode=0o700)
        for name in ("role-id", "secret-id"):
            p = root / name
            p.write_text("synthetic-placeholder")
            p.chmod(0o600)
    return dict(origin=ORIGIN, reviewed_origin=ORIGIN, excluded_origins=[PROD],
                config=cfg, reviewed_clients=approved, graph_credentials=graph,
                autotask_credentials=autotask, now=now)


def test_exact_scope_is_only_a_plan(scope):
    result = prepare_scope(**scope)
    assert result["callback_url"] == ORIGIN + "/oauth/microsoft/partner/callback"
    assert result["resource_url"] == ORIGIN + "/mcp"
    assert result["pilot_config"] == {**scope["config"], "credential_profile": "isolated-preproduction", "origin": ORIGIN}
    assert not result["authentication_ready"]
    assert not result["production_authority"]
    assert not result["provider_mutations_allowed"]
    assert result["requires_independent_root_admission"]
    assert result["requires_verified_tls_route"]
    assert result["requires_verified_service_identity"]


@pytest.mark.parametrize("invalid", [
    "http://isolated.example.test", ORIGIN+"/", ORIGIN+"?x=y",
    ORIGIN+"#a", "https://user@isolated.example.test",
    "https://localhost", "https://isolated.example.test:8443",
])
def test_bad_origins(scope, invalid):
    scope.update(origin=invalid, reviewed_origin=invalid)
    with pytest.raises(ValueError):
        prepare_scope(**scope)


def test_production_even_if_reviewed(scope):
    scope.update(origin=PROD, reviewed_origin=PROD)
    with pytest.raises(ValueError, match="PRODUCTION_ORIGIN_FORBIDDEN"):
        prepare_scope(**scope)


def test_unreviewed_origin(scope):
    scope["origin"] = "https://other.example.test"
    with pytest.raises(ValueError, match="ORIGIN_NOT_EXACTLY_REVIEWED"):
        prepare_scope(**scope)


@pytest.mark.parametrize("fault", ["expired", "long", "swap", "duplicate",
                                   "extra", "wrong_client", "home", "pin"])
def test_invalid_pilot_scope(scope, fault):
    c = scope["config"]
    if fault == "expired":
        c["end"] = scope["now"].isoformat()
    elif fault == "long":
        c["end"] = (scope["now"]+timedelta(hours=2)).isoformat()
    elif fault == "swap":
        c["clients"][0]["tenant"], c["clients"][1]["tenant"] = TENANT_B, TENANT_A
    elif fault == "duplicate":
        c["clients"][1]["tenant"] = TENANT_A
    elif fault == "extra":
        c["clients"].append(deepcopy(c["clients"][0]))
    elif fault == "wrong_client":
        c["approved"]["client-a"] = TENANT_B
    elif fault == "home":
        c["clients"][0]["tenant"] = HOME
    else:
        c["thumbprint"] = "0"
    with pytest.raises(ValueError):
        prepare_scope(**scope)


@pytest.mark.parametrize("fault", ["same", "missing", "world_readable", "prod", "symlink"])
def test_bad_credential_metadata(scope, tmp_path, fault):
    if fault == "same":
        scope["autotask_credentials"] = scope["graph_credentials"]
    elif fault == "missing":
        (scope["graph_credentials"] / "role-id").unlink()
    elif fault == "world_readable":
        (scope["graph_credentials"] / "secret-id").chmod(0o644)
    elif fault == "prod":
        scope["graph_credentials"] = Path("/run/jason-secrets/openbao")
    else:
        link = tmp_path / "link"
        link.symlink_to(scope["graph_credentials"])
        scope["graph_credentials"] = link
    with pytest.raises(ValueError):
        prepare_scope(**scope)


@pytest.mark.parametrize("provider,logical", [
    ("microsoft_graph_group_read_preprod", "microsoft_graph.group_read"),
    ("autotask_readonly_preprod", "autotask.readonly"),
])
def test_isolated_profiles_do_not_fall_back_to_production(provider, logical):
    from tools import provider_secret_provision as provisioning
    from connectors.core.openbao_secrets import DEFAULT_MAPPINGS, PARTNER_PREPROD_MAPPINGS

    spec = provisioning.PROVIDERS[provider]
    assert spec["environment"] == "preproduction"
    assert spec["logical_name"] == logical
    assert spec["secret_path"] == PARTNER_PREPROD_MAPPINGS[logical]
    assert spec["secret_path"] != DEFAULT_MAPPINGS[logical]
    assert "/preproduction/" in spec["secret_path"]
    assert spec["credential_dir"].is_relative_to("/opt/jason/preprod/isolated-auth/openbao")
    assert provisioning.credential_permissions(provider) == (0, 0, 0o700, 0o600)
    assert spec["create_only_secret"] is True
    policy = provisioning.provider_policy_text(provider)
    assert DEFAULT_MAPPINGS[logical] not in policy
    assert policy.count('capabilities = ["read"]') == 1
    assert policy.count('capabilities = ["update"]') == 1
    assert all(other["role_name"] != spec["role_name"]
               and other["policy_name"] != spec["policy_name"]
               and other["credential_dir"] != spec["credential_dir"]
               for name, other in provisioning.PROVIDERS.items() if name != provider)


@pytest.mark.parametrize("provider", [
    "microsoft_graph_group_read_preprod", "autotask_readonly_preprod",
])
def test_isolated_lifecycle_verify_explicit_mapping(monkeypatch, provider):
    from tools import provider_secret_lifecycle as lifecycle
    from connectors.core import openbao_secrets
    spec = lifecycle.base.PROVIDERS[provider]
    recorded = {}
    class FakeResolver:
        def __init__(self, **kwargs):
            recorded.update(kwargs)
        def resolve(self, logical_name, context):
            assert logical_name == spec["logical_name"]
            assert context.mode == "observe"
            return {field: "synthetic" for field in spec["fields"]}
    monkeypatch.setattr(lifecycle, "_credential_state", lambda _: {"artifacts_complete": True})
    monkeypatch.setattr(openbao_secrets, "OpenBaoSecretResolver", FakeResolver)
    result = lifecycle.verify(provider)
    assert result["status"] == "pass"
    assert recorded["mappings"] == {spec["logical_name"]: spec["secret_path"]}
    assert recorded["allowed_fields"] == {
        spec["logical_name"]: frozenset(spec["fields"]),
    }
    assert recorded["role_id_path"] == spec["credential_dir"] / "role-id"
    assert recorded["secret_id_path"] == spec["credential_dir"] / "secret-id"


def test_isolated_lifecycle_rejects_production_mapping(monkeypatch):
    from tools import provider_secret_lifecycle as lifecycle
    from connectors.core.openbao_secrets import DEFAULT_MAPPINGS
    provider = "microsoft_graph_group_read_preprod"
    original = lifecycle.base.PROVIDERS[provider]
    bad = dict(original, secret_path=DEFAULT_MAPPINGS["microsoft_graph.group_read"])
    monkeypatch.setitem(lifecycle.base.PROVIDERS, provider, bad)
    monkeypatch.setattr(lifecycle, "_credential_state", lambda _: {"artifacts_complete": True})
    with pytest.raises(lifecycle.LifecycleError, match="Unreviewed preproduction"):
        lifecycle.verify(provider)


@pytest.mark.parametrize("provider", [
    "microsoft_graph_group_read_preprod", "autotask_readonly_preprod",
])
def test_isolated_secret_never_overwrites_or_rotates(monkeypatch, provider):
    from tools import provider_secret_lifecycle as lifecycle
    from tools import provider_secret_kv_write as kv
    spec = lifecycle.base.PROVIDERS[provider]
    def deny(*args, **kwargs):
        pytest.fail("unexpected provider call")
    monkeypatch.setattr(lifecycle.base, "api_request", deny)
    monkeypatch.setattr(lifecycle.kv, "current_version", deny)
    with pytest.raises(lifecycle.LifecycleError, match="create-only"):
        lifecycle.create_or_update(address="http://unused.invalid", admin_token="synthetic",
                                   provider=provider, action="update")
    with pytest.raises(lifecycle.LifecycleError, match="cannot be rotated"):
        lifecycle.rotate_identity(address="http://unused.invalid", admin_token="synthetic", provider=provider)
    monkeypatch.setattr(kv, "current_version", lambda *args: 1)
    with pytest.raises(lifecycle.base.ProvisionError, match="overwrite denied"):
        kv.write_provider_secret_cas(address="http://unused.invalid", admin_token="synthetic",
                                     provider=provider, values={k: "synthetic" for k in spec["fields"]})


def test_isolated_approle_has_one_hour_lifetime(monkeypatch, tmp_path):
    from tools import provider_secret_provision as base
    provider = "autotask_readonly_preprod"
    spec = dict(base.PROVIDERS[provider], credential_dir=tmp_path/"isolated")
    monkeypatch.setitem(base.PROVIDERS, provider, spec)
    calls=[]
    def fake_api(address, path, *, method, token=None, payload=None, allow_empty=False):
        calls.append((path,payload))
        if path.endswith("/role-id"):
            return {"data":{"role_id":"synthetic-role"}}
        if path.endswith("/secret-id"):
            return {"data":{"secret_id":"synthetic-id","secret_id_accessor":"synthetic-accessor"}}
        return {}
    monkeypatch.setattr(base, "api_request", fake_api)
    monkeypatch.setattr(base.os, "chown", lambda *args: None)
    monkeypatch.setattr(base, "write_private_file", lambda *args, **kwargs: None)
    result=base.configure_read_approle(address="http://unused.invalid", admin_token="synthetic", provider=provider)
    assert result["credentials_created"]
    assert calls[1][1]["secret_id_ttl"] == "1h"
    assert calls[1][1]["token_max_ttl"] == "5m"
    assert calls[-1][1]["ttl"] == "1h"


@pytest.mark.parametrize("logical_name,directory", [
    ("microsoft_graph.group_read", "microsoft-group-read"),
    ("autotask.readonly", "autotask-read-only"),
])
def test_isolated_runtime_resolver_has_no_production_fallback(logical_name, directory):
    from connectors.core.openbao_secrets import (
        DEFAULT_MAPPINGS, PARTNER_PREPROD_MAPPINGS, partner_preprod_secret_resolver,
        OpenBaoSecretResolutionError,
    )
    from connectors.core.contracts import ConnectorContext
    resolver = partner_preprod_secret_resolver(base_url="http://unused.invalid", logical_name=logical_name)
    assert resolver.role_id_path == Path("/run/jason-preprod-secrets/openbao") / directory / "role_id"
    assert resolver.secret_id_path == Path("/run/jason-preprod-secrets/openbao") / directory / "secret_id"
    assert resolver._mappings == {logical_name: PARTNER_PREPROD_MAPPINGS[logical_name]}
    assert not any(path in DEFAULT_MAPPINGS.values() for path in resolver._mappings.values())
    with pytest.raises(OpenBaoSecretResolutionError, match="Unsupported isolated"):
        partner_preprod_secret_resolver(base_url="http://unused.invalid", logical_name="autotask.write")
