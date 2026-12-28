"""Source-only scope validation for an isolated partner pilot.

No privileged launcher, provider execution, secret access, or authority is
provided here. An independently admitted Root handler must supply the exact
reviewed scope and verify the isolated runtime, TLS route, credential authority,
and authenticated Owner decision before doing anything with the rendered plan.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from tools.autotask_preprod_credential_gate import check

CALLBACK = "/oauth/microsoft/partner/callback"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _origin(origin):
    parsed = urlsplit(origin)
    require(
        parsed.scheme == "https" and parsed.hostname
        and parsed.netloc == parsed.hostname
        and parsed.hostname.isascii() and "." in parsed.hostname
        and parsed.path == "" and not parsed.query and not parsed.fragment
        and origin == "https://" + parsed.hostname,
        "EXACT_HTTPS_HOST_REQUIRED",
    )
    return parsed.hostname


def _uuid(value):
    require(isinstance(value, str) and str(UUID(value)) == value, "CANONICAL_UUID")
    return value


def prepare_scope(*, origin, reviewed_origin, excluded_origins, config,
                  reviewed_clients, graph_credentials, autotask_credentials,
                  now):
    """Render the exact existing pilot config; metadata-only credential checks.

    The independent reviewed origin/client values are inputs from the Root plan,
    not proof of authority. This function has no execute or install entry point.
    """
    host = _origin(origin)
    require(origin == reviewed_origin, "ORIGIN_NOT_EXACTLY_REVIEWED")
    require(bool(excluded_origins) and all(_origin(x) != host for x in excluded_origins),
            "PRODUCTION_ORIGIN_FORBIDDEN")
    require(set(config) == {"home", "application", "thumbprint", "account",
                            "clients", "approved", "start", "end"},
            "PILOT_CONFIG_FIELDS")
    _uuid(config["home"])
    _uuid(config["application"])
    thumbprint = config["thumbprint"]
    require(isinstance(thumbprint, str) and len(thumbprint) == 40
            and all(c in "0123456789ABCDEF" for c in thumbprint), "CERTIFICATE_PIN")
    require(isinstance(config["account"], str) and bool(config["account"].strip()),
            "ACCOUNT_BOUNDARY_REQUIRED")
    require(isinstance(reviewed_clients, dict) and len(reviewed_clients) == 2
            and config["approved"] == reviewed_clients, "EXACT_TWO_CLIENT_SCOPE")
    rows = config["clients"]
    require(isinstance(rows, list) and len(rows) == 2, "EXACT_TWO_BINDINGS")
    bindings = {}
    for row in rows:
        require(set(row) == {"client", "tenant", "domain", "relationship", "group"},
                "CLIENT_BINDING_FIELDS")
        client, tenant = row["client"], _uuid(row["tenant"])
        _uuid(row["group"])
        require(isinstance(client, str) and client and client not in bindings
                and tenant != config["home"] and tenant not in bindings.values(),
                "DISTINCT_CLIENT_BOUNDARIES")
        require(isinstance(row["domain"], str) and "." in row["domain"]
                and row["domain"] == row["domain"].strip().lower()
                and isinstance(row["relationship"], str) and row["relationship"],
                "GDAP_BINDING_REQUIRED")
        bindings[client] = tenant
    require(bindings == reviewed_clients, "EXACT_TENANT_BINDINGS")
    start = datetime.fromisoformat(config["start"])
    end = datetime.fromisoformat(config["end"])
    require(now.tzinfo is not None and start.tzinfo is not None and end.tzinfo is not None
            and start <= now < end and end - start <= timedelta(hours=1),
            "PILOT_WINDOW_INVALID")
    roots = [Path(graph_credentials), Path(autotask_credentials)]
    for root in roots:
        require(root.is_absolute() and root == root.resolve(),
                "ISOLATED_CANONICAL_CREDENTIAL_ROOT")
    require(roots[0] != roots[1] and roots[0] not in roots[1].parents
            and roots[1] not in roots[0].parents, "DISTINCT_CREDENTIAL_ROOTS")
    for root in roots:
        require(check(root, lifecycle_artifacts=True)["ready"], "ISOLATED_CREDENTIAL_METADATA_NOT_READY")
    return {
        "resource_url": origin + "/mcp",
        "callback_url": origin + CALLBACK,
        "allowed_host": host,
        "pilot_config": {**config, "credential_profile": "isolated-preproduction", "origin": origin},
        "provider_mutations_allowed": False,
        "production_authority": False,
        "authentication_ready": False,
        "requires_independent_root_admission": True,
        "requires_verified_tls_route": True,
        "requires_verified_service_identity": True,
    }
