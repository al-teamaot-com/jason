"""Synthetic host activation. No real identities, certificates, or network."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlsplit
import sqlite3
import pytest
from starlette.testclient import TestClient
from jason_mcp import server, partner_activation as act
from orchestrator.partner_callback import CALLBACK
from test_partner_host import setup, Browser, ORIGIN, HOME, USER


@pytest.fixture
def activation(setup, monkeypatch, tmp_path):
    api, opts = setup
    now = datetime.now(timezone.utc)
    cfg = dict(home=HOME, account="internal", application=opts["application_id"],
               approved=opts["approved"], thumbprint="A"*40, start=(now-timedelta(seconds=5)).isoformat(),
               end=(now+timedelta(minutes=20)).isoformat(),
               clients=[dict(client=b.scope.client, tenant=b.scope.tenant, domain=b.domain,
                             relationship="rel-"+b.scope.client, group=b.group_id) for b in opts["bindings"]])
    policy = NS(enabled=True, tenant=HOME, microsoft_admin_oid=USER)
    db = tmp_path/"boundaries.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE client_boundaries (external_tenant_id,application_id,profile,status,"
                    "client_id,provider,offboarded_at)")
        con.execute("INSERT INTO client_boundaries VALUES (?,?,?,?,?,?,NULL)",
                    (HOME,cfg["application"],"group-read","validated","internal","microsoft_graph_group_read"))
    con.close()
    conf = tmp_path/"scope.json"
    conf.touch()
    monkeypatch.setattr(act,"CONFIG",conf)
    monkeypatch.setattr(act,"_config",lambda: dict(cfg))
    monkeypatch.setattr(act,"_credential",lambda c,s: opts["credential"])
    monkeypatch.setattr(server,"RuntimeSettings",NS(from_env=lambda: NS(microsoft_boundary_db=db)))
    monkeypatch.setattr(server,"_configured_jason_owner_policy",lambda: policy)
    monkeypatch.setattr(server,"_licensed_jason_owner",lambda p: ("owner","test"))
    events = []
    audit = NS(append_authority_audit=lambda **kw: events.append(kw))
    monkeypatch.setattr(server,"_runtime",lambda: NS(identity_authority=NS(audit=audit)))
    tools = []
    monkeypatch.setattr(server,"mcp",NS(tool=lambda: tools.append))
    callbacks = []
    monkeypatch.setattr(act,"Timer",lambda _,fn: NS(start=lambda: callbacks.append(fn)))
    yield api, cfg, tools, callbacks, events, db
    for close in callbacks:
        close()


def test_startup_and_single_session(activation, monkeypatch):
    import uvicorn
    api, cfg, tools, callbacks, events, db = activation
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
    server.main()
    invoke, = tools
    original = server._licensed_jason_owner
    monkeypatch.setattr(server,"_licensed_jason_owner",lambda p: (_ for _ in ()).throw(PermissionError()))
    assert invoke("begin") == {"status":"unavailable"}
    assert not api.posts and not events
    monkeypatch.setattr(server,"_licensed_jason_owner",original)
    browser = Browser(api, monkeypatch)
    browser.client = TestClient(server.app, base_url=ORIGIN)
    api.query = parse_qs(urlsplit(invoke("begin")["authorization_url"]).query)
    assert browser.client.post(CALLBACK,data=dict(code="fictional",state=api.query["state"][0])).status_code==200
    for name, tenant in cfg["approved"].items():
        result = invoke("read",name)
        assert result["tenant"]==tenant and len(result["licensed_users"])==5
    assert invoke("read","other")=={"status":"unavailable"}
    assert "licensed_users" not in str(events) and "authorization_url" not in str(events)
    with sqlite3.connect(db) as con:
        con.execute("UPDATE client_boundaries SET status='revoked'")
    assert invoke("read",name)=={"status":"unavailable"}
    callbacks[0]()
    assert invoke("read",name)=={"status":"unavailable"}
    assert all(r.path != CALLBACK for r in server.app.routes)


@pytest.mark.parametrize("fault", ["absent","expired","wide","swapped","extra","wrong_app","invalid_pin"])
def test_disabled_or_invalid(activation, fault, monkeypatch):
    api, cfg, tools, callbacks, events, db = activation
    if fault=="absent":
        act.CONFIG.unlink()
        act.activate(server)
    else:
        if fault=="expired":
            cfg["end"]=cfg["start"]
        elif fault=="wide":
            cfg["end"]=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        elif fault=="swapped":
            cfg["clients"][0]["tenant"]=cfg["clients"][1]["tenant"]
        elif fault=="extra":
            cfg["clients"].append(cfg["clients"][0])
        elif fault=="wrong_app":
            cfg["application"]=USER
        else:
            monkeypatch.setattr(act,"_credential",lambda *a: (_ for _ in ()).throw(ValueError()))
        with pytest.raises(ValueError):
            act.activate(server)
    assert not tools and not api.posts and not callbacks
    assert all(r.path != CALLBACK for r in server.app.routes)


def test_certificate_matches_only_current_pinned_pair(monkeypatch):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jason_runtime import microsoft_directory
    from connectors.microsoft_graph.token import MicrosoftCertificateCredential

    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "example.invalid")])
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .serial_number(1).public_key(key.public_key())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(minutes=2))
            .sign(key, hashes.SHA256()))
    pin = cert.fingerprint(hashes.SHA1()).hex().upper()

    def resolve(logical):
        assert logical == "microsoft_graph.group_read"
        return MicrosoftCertificateCredential(
            key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode(),
            cert.public_bytes(ser.Encoding.PEM).decode(), pin, "fixture")
    monkeypatch.setattr(microsoft_directory, "group_read_credentials", lambda url: NS(resolve=resolve))
    settings = NS(openbao_url="https://example.invalid")
    assert act._credential({"thumbprint":pin}, settings).generation == "fixture"
    isolated_calls = []
    def isolated_source(url, *, isolated_preproduction=False):
        isolated_calls.append((url, isolated_preproduction))
        return NS(resolve=resolve)
    monkeypatch.setattr(microsoft_directory, "group_read_credentials", isolated_source)
    assert act._credential({"thumbprint":pin, "credential_profile":"isolated-preproduction"},
                           settings).generation == "fixture"
    assert isolated_calls == [(settings.openbao_url, True)]
    with pytest.raises(ValueError):
        act._credential({"thumbprint":"0"*40}, settings)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(ValueError):
        act._credential({"thumbprint":pin}, settings)


def test_real_sdk_registration_and_close(activation, monkeypatch):
    import asyncio
    api, cfg, tools, callbacks, events, db = activation
    sdk = server.MCPServer("test")
    sdk.streamable_http_app()
    monkeypatch.setattr(server, "mcp", sdk)
    act.activate(server)
    names = [tool.name for tool in asyncio.run(sdk.list_tools())]
    assert "partner_license_validation" in names
    assert not api.posts


@pytest.mark.parametrize("matches", [True, False])
def test_isolated_pilot_is_bound_to_reviewed_origin(activation, matches, monkeypatch):
    api, cfg, tools, callbacks, events, db = activation
    isolated = "https://isolated.example.test"
    monkeypatch.setattr(server, "isolated_origin", isolated)
    monkeypatch.setattr(server, "JASON_RESOURCE_URL", isolated + "/mcp")
    monkeypatch.setattr(server.transport_security, "allowed_hosts", ["isolated.example.test"])
    cfg.update(credential_profile="isolated-preproduction",
               origin=isolated if matches else "https://different.example.invalid")
    if matches:
        act.activate(server)
        assert len(tools) == 1
    else:
        with pytest.raises(ValueError):
            act.activate(server)
        assert not tools
        assert all(r.path != CALLBACK for r in server.app.routes)
    assert not api.posts


def test_isolated_transport_uses_exact_current_root_config(activation):
    _, cfg, *_ = activation
    origin = "https://isolated.example.test"
    cfg.update(credential_profile="isolated-preproduction", origin=origin)
    assert act.isolated_transport_origin(origin + "/mcp") == origin
    for url in ("https://different.example.test/mcp", origin + "/mcp/",
                origin + "/mcp?x=y", "http://isolated.example.test/mcp"):
        with pytest.raises((ValueError, PermissionError)):
            act.isolated_transport_origin(url)
    cfg["end"] = datetime.now(timezone.utc).isoformat()
    with pytest.raises((ValueError, PermissionError)):
        act.isolated_transport_origin(origin + "/mcp")


def test_isolated_transport_cannot_use_production_or_mutable_env(activation):
    _, cfg, *_ = activation
    assert act.isolated_transport_origin("https://mcp-jason.teamaot.com/mcp") is None
    assert act.isolated_transport_origin("http://127.0.0.1:8000/mcp") is None
    with pytest.raises((ValueError, PermissionError)):
        act.isolated_transport_origin("https://isolated.example.test/mcp")
    cfg.update(credential_profile="isolated-preproduction",
               origin="https://isolated.example.test:8443")
    with pytest.raises((ValueError, PermissionError)):
        act.isolated_transport_origin(cfg["origin"] + "/mcp")


def test_isolated_main_does_not_listen_without_activation(monkeypatch):
    import uvicorn
    monkeypatch.setattr(server, "isolated_origin", "https://isolated.example.test")
    monkeypatch.setattr(server, "_isolated_pilot_instance", None)
    monkeypatch.setattr(act, "activate", lambda _: None)
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(RuntimeError, match="Isolated partner pilot activation required"):
        server.main()
    assert not calls
    assert server._isolated_pilot_instance is None
    monkeypatch.setattr(act, "activate", lambda _: True)
    server.main()
    assert len(calls) == 1
    import re
    assert re.fullmatch(r"[0-9a-f]{64}",server._isolated_pilot_instance)



def test_isolated_config_cannot_activate_production_listener(activation, monkeypatch):
    _, cfg, tools, *_ = activation
    monkeypatch.setattr(server, "isolated_origin", None)
    monkeypatch.setattr(server, "JASON_RESOURCE_URL", "https://mcp-jason.teamaot.com/mcp")
    cfg.update(credential_profile="isolated-preproduction",
               origin="https://mcp-jason.teamaot.com")
    with pytest.raises(ValueError):
        act.activate(server)
    assert not tools


def test_instance_observation_header_isolated_exact_routes_only(monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    async def response(request):
        return JSONResponse({"synthetic":True},status_code=401 if request.url.path=="/mcp" else 200,
                            headers={"Cache-Control":"public, max-age=300"})
    local=Starlette(routes=[Route("/.well-known/oauth-protected-resource",response),
                             Route("/mcp",response),Route("/healthz",response)])
    settings=server.TransportSecuritySettings(enable_dns_rebinding_protection=True,
                    allowed_hosts=["isolated.example.test"],allowed_origins=["https://isolated.example.test"])
    local.add_middleware(server.JasonMcpOuterTransportGuard,settings=settings)
    client=TestClient(local,base_url="https://isolated.example.test")
    monkeypatch.setattr(server,"isolated_origin","https://isolated.example.test")
    monkeypatch.setattr(server,"_isolated_pilot_instance","a"*64)
    result=client.get("/.well-known/oauth-protected-resource")
    assert result.headers["X-Jason-Isolated-Instance"]=="a"*64
    assert result.headers["Cache-Control"]=="no-store"
    challenge=client.get("/mcp")
    assert challenge.status_code==401
    assert challenge.headers["X-Jason-Isolated-Instance"]==result.headers["X-Jason-Isolated-Instance"]
    denial=client.get("/mcp",headers={"Host":"foreign.invalid"})
    assert denial.status_code==421
    assert "X-Jason-Isolated-Instance" not in denial.headers
    assert "X-Jason-Isolated-Instance" not in client.get("/healthz").headers
    monkeypatch.setattr(server,"isolated_origin",None)
    result=client.get("/.well-known/oauth-protected-resource")
    assert "X-Jason-Isolated-Instance" not in result.headers
    assert result.headers["Cache-Control"]=="public, max-age=300"
