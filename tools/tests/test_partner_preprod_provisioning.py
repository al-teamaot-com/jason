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
        for name in ("role_id", "secret_id"):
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
    assert result["pilot_config"] == scope["config"]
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
        (scope["graph_credentials"] / "role_id").unlink()
    elif fault == "world_readable":
        (scope["graph_credentials"] / "secret_id").chmod(0o644)
    elif fault == "prod":
        scope["graph_credentials"] = Path("/run/jason-secrets/openbao")
    else:
        link = tmp_path / "link"
        link.symlink_to(scope["graph_credentials"])
        scope["graph_credentials"] = link
    with pytest.raises(ValueError):
        prepare_scope(**scope)
