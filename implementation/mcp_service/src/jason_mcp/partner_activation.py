"""One bounded, Owner-only partner pilot using the existing read-only host mount."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from threading import Lock, Timer
from uuid import uuid4
from urllib.parse import urlsplit

from connectors.microsoft_graph.group_reader import canonical_uuid
from orchestrator.gdap_onboarding import DIRECTORY_READERS
from orchestrator.license_reconciliation import Scope, require
from orchestrator.partner_authorization import Binding, PARTNER
from .initial_anchor_release_approval import _document, _read_file
from .owner_policy import POLICY_PATH

CONFIG = POLICY_PATH.with_name("partner-validation.json")


def _config():
    return _document(_read_file(CONFIG, uid=0, mode=0o444, maximum=8192, root_parents=True))


def _window(config):
    now = datetime.now(timezone.utc)
    start = datetime.fromisoformat(config["start"])
    end = datetime.fromisoformat(config["end"])
    require(start <= now < end and (end-start).total_seconds() <= 3600)
    return (end-now).total_seconds()


def isolated_transport_origin(resource_url):
    """Only a current Root-owned exact pilot config can select a separate host.

    Keep the ordinary production and historical development transport policy
    unchanged; a configured non-production HTTPS resource is fail-closed.
    """
    if resource_url in ("https://mcp-jason.teamaot.com/mcp",
                        "http://127.0.0.1:8000/mcp"):
        return None
    config = _config()
    require(config.get("credential_profile") == "isolated-preproduction")
    origin = config.get("origin")
    require(isinstance(origin, str) and resource_url == origin + "/mcp")
    parsed = urlsplit(origin)
    require(parsed.scheme == "https" and parsed.hostname
            and parsed.netloc == parsed.hostname and "." in parsed.hostname
            and parsed.hostname.isascii() and not parsed.path
            and not parsed.query and not parsed.fragment
            and origin == "https://" + parsed.hostname
            and parsed.hostname != "mcp-jason.teamaot.com")
    _window(config)
    return origin


def _bindings(config, policy):
    fields = {"home", "application", "thumbprint", "account", "clients",
              "approved", "start", "end"}
    isolated = config.get("credential_profile") == "isolated-preproduction"
    if "openbao_transport" in config:
        from .partner_bao_relay import PROFILE
        require(isolated and config["openbao_transport"] == PROFILE)
        fields.add("openbao_transport")
    require(set(config) == (fields | {"credential_profile", "origin"} if isolated else fields))
    require(policy.enabled and config["home"] == policy.tenant)
    require(type(config["clients"]) is list and len(config["clients"]) == 2)
    require(isinstance(config["approved"], dict) and len(config["approved"]) == 2)
    canonical_uuid(config["application"])
    rows = []
    for entry in config["clients"]:
        require(set(entry) == {"client", "tenant", "domain", "relationship", "group"})
        require(entry["relationship"] and config["approved"][entry["client"]] == entry["tenant"])
        rows.append(Binding(Scope(entry["client"], canonical_uuid(entry["tenant"]), "", 0, 0, ()),
                            entry["domain"], entry["relationship"], canonical_uuid(entry["group"]),
                            DIRECTORY_READERS))
    require(len({b.scope.client for b in rows}) == len({b.scope.tenant for b in rows}) == 2)
    return rows


def _boundary(config, settings):
    from connectors.microsoft_graph.group_executor import READ_PROVIDER, READ_PROFILE
    db = settings.microsoft_boundary_db or settings.authority_db.with_name("client-boundaries.sqlite3")
    conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        matches = conn.execute(
            "SELECT external_tenant_id, application_id, profile, status FROM client_boundaries "
            "WHERE client_id=? AND provider=? AND offboarded_at IS NULL",
            (config["account"], READ_PROVIDER)).fetchall()
        require(matches == [(config["home"], config["application"], READ_PROFILE, "validated")])
    finally:
        conn.close()


def _credential(config, settings):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from jason_runtime.microsoft_directory import group_read_credentials
    if "openbao_transport" in config:
        from .partner_bao_relay import PROFILE, ORIGIN, isolated_opener
        from connectors.core.openbao_secrets import partner_preprod_secret_resolver
        from connectors.microsoft_graph.openbao_credentials import OpenBaoMicrosoftCredentialSource
        require(config.get("credential_profile") == "isolated-preproduction"
                and config["openbao_transport"] == PROFILE and settings.openbao_url == ORIGIN)
        with isolated_opener(config, _window(config)) as opener:
            source = OpenBaoMicrosoftCredentialSource(secrets=partner_preprod_secret_resolver(
                base_url=ORIGIN, logical_name="microsoft_graph.group_read", opener=opener))
            value = source.resolve("microsoft_graph.group_read")
    else:
        if config.get("credential_profile") == "isolated-preproduction":
            source = group_read_credentials(settings.openbao_url, isolated_preproduction=True)
        else:
            source = group_read_credentials(settings.openbao_url)
        value = source.resolve("microsoft_graph.group_read")
    cert = x509.load_pem_x509_certificate(value.certificate_pem.encode())
    now = datetime.now(timezone.utc)
    require(cert.not_valid_before_utc <= now < cert.not_valid_after_utc)
    if "openbao_transport" in config:
        require(value.generation == "sha1:" + config["thumbprint"]
                and datetime.fromisoformat(config["end"]) < cert.not_valid_after_utc)
    # Compare the app's registered certificate identifier, never a signature policy.
    require(cert.fingerprint(hashes.SHA1()).hex().upper() == value.certificate_thumbprint
            == config["thumbprint"])
    key = serialization.load_pem_private_key(value.private_key_pem.encode(), password=None)
    require(key.public_key() == cert.public_key())
    return value


def activate(server):
    """Called once before serving. Missing configuration keeps the route and tool absent."""
    if not CONFIG.exists():
        return
    config = _config()
    _window(config)
    policy = server._configured_jason_owner_policy()
    bindings = _bindings(config, policy)
    if config.get("credential_profile") == "isolated-preproduction":
        require(config["origin"] != "https://mcp-jason.teamaot.com"
                and config["origin"] + "/mcp" == server.JASON_RESOURCE_URL
                and server.isolated_origin == config["origin"])
    settings = server.RuntimeSettings.from_env()
    _boundary(config, settings)
    pilot = server.prepare_partner_pilot(
        application_id=config["application"], user_id=policy.microsoft_admin_oid,
        credential=_credential(config, settings), approved=config["approved"],
        bindings=bindings, scopes=PARTNER)
    lock = Lock()

    def check():
        require(_config() == config and server._configured_jason_owner_policy() == policy)
        _window(config)
        _boundary(config, settings)

    pilot.set_guard(check)

    def partner_license_validation(action: str, client: str = "") -> dict:
        """Licensed Owner only. Begin one silent partner session, read one approved client, or close."""
        try:
            principal, org = server._licensed_jason_owner(policy)
            require(action in ("begin", "read", "close"))
            require(client in config["approved"] if action == "read" else client == "")
            with lock:
                audit = server._runtime().identity_authority.audit
                correlation = str(uuid4())

                def record(outcome):
                    audit.append_authority_audit(
                        event_type="partner_validation", correlation_id=correlation,
                        principal_id=principal, organization_id=org,
                        capability="partner_license_validation", outcome=outcome,
                        reason_codes=(action, client) if client else (action,))
                record("requested")
                try:
                    if action == "close":
                        pilot.close()
                        result = {"status": "closed"}
                    else:
                        check()
                        if action == "begin":
                            result = {"status": "pending", "authorization_url": pilot.begin()}
                        else:
                            result = pilot.validate(client, include_users=True)
                        check()
                except Exception:
                    record("denied")
                    raise
                record("succeeded" if result["status"] in ("verified", "pending", "closed") else "blocked")
                return result
        except Exception:
            return {"status": "unavailable"}

    try:
        timer = Timer(_window(config), pilot.close)
        timer.daemon = True
        timer.start()
        server.mcp.tool()(partner_license_validation)
        return True
    except Exception:
        pilot.close()
        raise
