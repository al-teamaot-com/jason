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
    graph = tmp_path / "graph"
    graph.mkdir(mode=0o700)
    for name in ("role-id", "secret-id"):
        p = graph / name
        p.write_text("synthetic-placeholder")
        p.chmod(0o600)
    return dict(origin=ORIGIN, reviewed_origin=ORIGIN, excluded_origins=[PROD],
                config=cfg, reviewed_clients=approved, graph_credentials=graph,
                now=now)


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


@pytest.mark.parametrize("fault", ["missing", "world_readable", "prod", "symlink"])
def test_bad_credential_metadata(scope, tmp_path, fault):
    if fault == "missing":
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
    assert spec["credential_dir"].is_relative_to("/opt/jason-preprod/isolated-auth/openbao")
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
    monkeypatch.setattr(base, "require_isolated_credential_custody", lambda _: None)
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


def test_runtime_launch_has_only_dedicated_mounts(scope):
    from tools.partner_preprod_provisioning import prepare_runtime_launch, NETWORK, RUNTIME_ROOT
    launch = dict(image="sha256:" + "a"*64, bind_ipv4="10.12.0.7", port=18080,
                  openbao_url="https://isolated-bao.example.test:8200",
                  oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64,
                  engine_sha256="e"*64)
    plan = prepare_runtime_launch(scope=prepare_scope(**scope), launch=launch,
                                  reviewed_launch=deepcopy(launch), now=scope["now"])
    assert not plan["execution_eligible"]
    m = plan["manifest"]
    assert m["network"] == NETWORK and m["user"] == "1000:1000"
    assert m["read_only"] and m["no_new_privileges"]
    assert m["cap_drop"] == ["ALL"] and m["restart"] == "no"
    assert m["pull"] == "never" and m["requires_host_enforced_expiry"]
    assert not m["provider_mutations_allowed"] and not m["production_authority"]
    assert all(Path(row["source"]).is_relative_to(RUNTIME_ROOT) for row in m["mounts"])
    assert all(row["read_only"] for row in m["mounts"] if row["target"] != "/var/lib/jason")
    assert not any("docker.sock" in str(row) for row in m["mounts"])
    assert not any("autotask" in str(row).lower() for row in m["mounts"])
    assert len(plan["manifest_sha256"]) == 64


@pytest.mark.parametrize("field,value", [
    ("image", "latest"), ("bind_ipv4", "0.0.0.0"),
    ("bind_ipv4", "8.8.8.8"), ("port", 80), ("network", "host"),
    ("openbao_url", "http://user:pass@example.test:8200"),
    ("oauth_scope", "unreviewed"), ("runtime_config_sha256", "latest"),
])
def test_runtime_launch_rejects_unsafe_exact_review(scope, field, value):
    from tools.partner_preprod_provisioning import prepare_runtime_launch, NETWORK
    launch = dict(image="sha256:"+"a"*64, bind_ipv4="10.12.0.7", port=18080,
                  openbao_url="https://isolated-bao.example.test:8200",
                  oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64,
                  engine_sha256="e"*64)
    launch[field] = value
    with pytest.raises(ValueError):
        prepare_runtime_launch(scope=prepare_scope(**scope), launch=launch,
                               reviewed_launch=deepcopy(launch), now=scope["now"])


def test_runtime_launch_rejects_unreviewed_change(scope):
    from tools.partner_preprod_provisioning import prepare_runtime_launch, NETWORK
    launch = dict(image="sha256:"+"a"*64, bind_ipv4="10.12.0.7", port=18080,
                  openbao_url="https://isolated-bao.example.test:8200",
                  oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64,
                  engine_sha256="e"*64)
    reviewed = deepcopy(launch)
    launch["port"] = 18081
    with pytest.raises(ValueError, match="EXACT_REVIEWED_RUNTIME_REQUIRED"):
        prepare_runtime_launch(scope=prepare_scope(**scope), launch=launch,
                               reviewed_launch=reviewed, now=scope["now"])


def test_runtime_launch_digest_pins_exact_scope_and_is_time_stable(scope):
    from tools.partner_preprod_provisioning import prepare_runtime_launch, NETWORK
    launch = dict(image="sha256:"+"a"*64, bind_ipv4="10.12.0.7", port=18080,
                  openbao_url="https://isolated-bao.example.test:8200",
                  oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64,
                  engine_sha256="e"*64)
    rendered = prepare_scope(**scope)
    plan = prepare_runtime_launch(scope=rendered, launch=launch,
                                  reviewed_launch=deepcopy(launch), now=scope["now"])
    later = prepare_runtime_launch(scope=rendered, launch=launch,
                                   reviewed_launch=deepcopy(launch),
                                   now=scope["now"]+timedelta(seconds=1))
    assert plan == later
    changed = deepcopy(rendered)
    changed["pilot_config"]["clients"][0]["group"] = "00000000-0000-0000-0000-000000000006"
    other = prepare_runtime_launch(scope=changed, launch=launch,
                                   reviewed_launch=deepcopy(launch), now=scope["now"])
    assert plan["manifest_sha256"] != other["manifest_sha256"]


@pytest.fixture
def executor_unit():
    from hashlib import sha256
    before = (b"[Unit]\nDescription=Existing anchor\n[Service]\nUser=root\n"
              b"ExecStart=/usr/bin/python3 -I -B /usr/local/lib/jason/owner-objective/"
              b"anchor/tools/owner_objective_maintenance_anchor.py\n"
              b"ProtectSystem=strict\nProtectHome=read-only\nNoNewPrivileges=yes\n"
              b"ReadWritePaths=/etc/jason-owner-release\n"
              b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n")
    return before, sha256(before).hexdigest()


def test_exact_executor_single_path_delta(executor_unit):
    from tools.partner_preprod_provisioning import prepare_executor_path_extension
    before, pin = executor_unit
    result = prepare_executor_path_extension(before=before, reviewed_before_sha256=pin)
    added = b"ReadWritePaths=/opt/jason-preprod/isolated-auth\n"
    assert result["after"].count(added) == 1
    assert result["after"].replace(added, b"", 1) == before
    assert result["before_sha256"] == pin and result["after_sha256"] != pin
    assert result["requires_independent_root_admission"]
    assert result["directory_required_before_install"]
    assert not result["execution_eligible"]
    assert not result["service_restart_allowed"]
    assert not result["production_workload_changes_allowed"]


@pytest.mark.parametrize("old,new", [
    (b"ProtectSystem=strict", b"ProtectSystem=false"),
    (b"ProtectSystem=strict", b"ProtectSystem=strict\nProtectSystem=false"),
    (b"ProtectHome=read-only", b"ProtectHome=no"),
    (b"NoNewPrivileges=yes", b"NoNewPrivileges=no"),
    (b"User=root", b"User=al"),
    (b"ReadWritePaths=/etc/jason-owner-release", b"ReadWritePaths=/opt"),
    (b"ReadWritePaths=/etc/jason-owner-release", b"ReadWritePaths=/opt/jason/preprod"),
    (b"ReadWritePaths=/etc/jason-owner-release", b"ReadWritePaths=/opt/jason-preprod"),
    (b"ReadWritePaths=/etc/jason-owner-release", b"ReadWritePaths=/opt/jason/preprod/."),
    (b"ReadWritePaths=/etc/jason-owner-release", b"ReadWritePaths=/opt/jason-preprod/isolated-auth"),
    (b"ReadWritePaths=/run/docker.sock /var/run/docker.sock", b"ReadWritePaths=/run/docker.sock"),
])
def test_executor_delta_does_not_accept_changed_or_broad_baseline(executor_unit, old, new):
    from hashlib import sha256
    from tools.partner_preprod_provisioning import prepare_executor_path_extension
    before, pin = executor_unit
    changed = before.replace(old, new, 1)
    with pytest.raises(ValueError):
        prepare_executor_path_extension(before=changed, reviewed_before_sha256=pin)
    with pytest.raises(ValueError):
        prepare_executor_path_extension(before=changed,
                                        reviewed_before_sha256=sha256(changed).hexdigest())



@pytest.mark.parametrize("fault", [None, "missing", "service_owner", "symlink", "group_write"])
def test_isolated_credential_root_custody(monkeypatch, fault):
    from stat import S_IFDIR, S_IFLNK
    from types import SimpleNamespace
    from tools import provider_secret_provision as base
    root = Path("/opt/jason-preprod/isolated-auth")
    def inspect(path):
        if path == root and fault == "missing":
            raise FileNotFoundError
        if path == root.parent:
            if fault == "service_owner":
                return SimpleNamespace(st_mode=S_IFDIR|0o700, st_uid=1000, st_gid=0)
            if fault == "symlink":
                return SimpleNamespace(st_mode=S_IFLNK|0o777, st_uid=0, st_gid=0)
            if fault == "group_write":
                return SimpleNamespace(st_mode=S_IFDIR|0o770, st_uid=0, st_gid=0)
        if root in path.parents:
            raise FileNotFoundError
        return SimpleNamespace(st_mode=S_IFDIR|(0o700 if path in {root, root.parent} else 0o755),
                               st_uid=0, st_gid=0)
    monkeypatch.setattr(Path, "lstat", inspect)
    if fault is None:
        base.require_isolated_credential_custody("autotask_readonly_preprod")
    else:
        with pytest.raises(base.ProvisionError):
            base.require_isolated_credential_custody("autotask_readonly_preprod")


def test_pilot_missing_custody_denies_before_provider_call(monkeypatch):
    from tools import provider_secret_provision as base
    def reject(_):
        raise base.ProvisionError("Root custody absent")
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected provider contact")
    monkeypatch.setattr(base, "require_isolated_credential_custody", reject)
    monkeypatch.setattr(base, "api_request", forbidden)
    with pytest.raises(base.ProvisionError, match="Root custody absent"):
        base.configure_read_approle(address="http://unused.invalid", admin_token="synthetic",
                                    provider="autotask_readonly_preprod")


@pytest.mark.parametrize("outcome", ["ok", "denied", "redirect", "incomplete", "revoke_denied", "cas_lost"])
def test_isolated_graph_provision_to_revoke(tmp_path, monkeypatch, outcome):
    """Existing provisioning and HTTP resolver. No real key, account or provider."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from tools import provider_secret_provision as base
    from tools import provider_secret_lifecycle as lifecycle
    from tools.partner_preprod_native_launch import check
    from connectors.core.contracts import ConnectorContext
    from connectors.core.openbao_secrets import (
        OpenBaoSecretResolutionError, partner_preprod_secret_resolver)

    provider = "microsoft_graph_group_read_preprod"
    source = tmp_path / "custody"
    projected = tmp_path / "projection"
    spec = dict(base.PROVIDERS[provider], credential_dir=source)
    monkeypatch.setitem(base.PROVIDERS, provider, spec)
    monkeypatch.setattr(base, "require_isolated_credential_custody", lambda _: None)
    monkeypatch.setattr(base.os, "chown", lambda *a: None)
    issued = []
    def api(address, path, *, method, token=None, payload=None, allow_empty=False):
        issued.append((path, payload))
        if path.endswith("/role-id"):
            return {"data":{"role_id":"test-role"}}
        if path.endswith("/secret-id"):
            return {"data":{"secret_id":"test-secret","secret_id_accessor":"test-accessor"}}
        return {}
    monkeypatch.setattr(base, "api_request", api)
    kwargs = dict(address="http://unused.invalid", admin_token="fixture", provider=provider)
    values = {k:"test-"+k for k in spec["fields"]}
    versions = iter([0, 1 if outcome == "cas_lost" else 0])
    monkeypatch.setattr(lifecycle.kv, "current_version", lambda *a: next(versions))
    monkeypatch.setattr(base, "collect_values", lambda _: dict(values))
    if outcome == "cas_lost":
        with pytest.raises(base.ProvisionError, match="overwrite denied"):
            lifecycle.create_or_update(**kwargs, action="create")
        assert source.exists() and not projected.exists()
        assert all(path != spec["secret_path"] for path, payload in issued)
        # Only this fixture owns the newly created identity. Deactivation
        # preserves KV and does not undo the ACL. Review that separately.
        result = lifecycle.deactivate(**kwargs)
        assert result["kv_history_preserved"] and not source.exists()
        assert issued[-2][0].endswith("/secret-id-accessor/destroy")
        assert issued[-1][0] == "auth/approle/role/"+spec["role_name"]
        assert sum(path.startswith("sys/policies/") for path, _ in issued) == 1
        return
    assert lifecycle.create_or_update(**kwargs, action="create")["kv_version_written"] == 1
    assert issued[-1] == (spec["secret_path"], {"data":values, "options":{"cas":0}})
    assert issued[0][1]["policy"] == base.provider_policy_text(provider)
    role = issued[1][1]
    assert role["token_policies"] == [spec["policy_name"]] and role["token_no_default_policy"]
    assert role["token_num_uses"] == 2 and role["token_explicit_max_ttl"] == "5m"
    assert role["secret_id_ttl"] == issued[-2][1]["ttl"] == "1h"
    assert check(source, lifecycle_artifacts=True)["ready"]
    projected.mkdir(mode=0o700)
    for name in ("role-id", "secret-id"):
        target = projected / name.replace("-", "_")
        target.write_bytes((source / name).read_bytes())
        target.chmod(0o600)
    assert check(projected)["ready"] and len(list(projected.iterdir())) == 2
    events = []
    login, kv, revoke = "/v1/auth/approle/login", "/v1/"+spec["secret_path"], "/v1/auth/token/revoke-self"
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            events.append((self.command, self.path, self.headers.get("X-Vault-Token"), body))
            code, data = 200, {}
            if self.path == login:
                data = {"auth":{"client_token":"test-token"}}
            elif self.path == kv:
                code = {"denied":403, "redirect":302}.get(outcome, 200)
                data = {"data":{"data": {} if outcome == "incomplete" else values}}
            elif self.path == revoke:
                code = 403 if outcome == "revoke_denied" else 204
            else:
                code = 404
            self.send_response(code)
            if code == 302:
                self.send_header("Location", "/forbidden")
            self.end_headers()
            if code != 204:
                self.wfile.write(json.dumps(data).encode())
        do_POST = do_GET

    with HTTPServer(("127.0.0.1", 0), Fixture) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            name = spec["logical_name"]
            client = partner_preprod_secret_resolver(
                base_url=f"http://127.0.0.1:{server.server_port}", logical_name=name
            ).with_credential_paths(role_id_path=projected/"role_id", secret_id_path=projected/"secret_id")
            context = ConnectorContext("fixture", "test", "test", "test", "test")
            if outcome == "ok":
                assert client.resolve(name, context) == values
            else:
                with pytest.raises(OpenBaoSecretResolutionError):
                    client.resolve(name, context)
            with pytest.raises(OpenBaoSecretResolutionError):
                client.resolve("autotask.readonly", context)
        finally:
            server.shutdown()
            worker.join(timeout=2)
    assert [e[:3] for e in events] == [("POST",login,None), ("GET",kv,"test-token"),
                                       ("POST",revoke,"test-token")]
    assert json.loads(events[0][3]) == dict(role_id="test-role",secret_id="test-secret")
