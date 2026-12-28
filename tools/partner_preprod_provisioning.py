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


# A source-only native launch specification for the independent Root reviewer.
# This module is intentionally not an executable privileged entrypoint.
RUNTIME_ROOT = Path("/opt/jason-preprod/isolated-auth")
CONTAINER = "jason-graph-usercount-preprod"
NETWORK = CONTAINER
POLICY_DIR = "/etc/jason-owner-release/coordinated-readback"
SECRET_ROOT = "/run/jason-preprod-secrets/openbao"


def prepare_runtime_launch(*, scope, launch, reviewed_launch, now):
    """Bind the isolated runtime image, network and mounts to an exact review.

    No claim is accepted as authority here and no Docker/host action is taken.
    The independently admitted Root handler must verify custody, image,
    dedicated network/egress and finite lifecycle before using this plan.
    """
    import ipaddress
    import json
    import re
    from hashlib import sha256

    require(type(launch) is dict and launch == reviewed_launch
            and set(launch) == {"image", "bind_ipv4", "port", "openbao_url",
                                "oauth_scope", "network", "runtime_config_sha256",
                                "identity_boundary_sha256"},
            "EXACT_REVIEWED_RUNTIME_REQUIRED")
    require(type(scope) is dict and scope.get("production_authority") is False
            and scope.get("provider_mutations_allowed") is False
            and scope.get("requires_independent_root_admission") is True,
            "ISOLATED_REVIEWED_SCOPE_REQUIRED")
    cfg = scope["pilot_config"]
    origin = cfg["origin"]
    _origin(origin)
    require(origin != "https://mcp-jason.teamaot.com"
            and cfg["credential_profile"] == "isolated-preproduction"
            and scope["resource_url"] == origin + "/mcp"
            and scope["callback_url"] == origin + CALLBACK,
            "EXACT_ISOLATED_RESOURCE_REQUIRED")
    start, end = (datetime.fromisoformat(cfg[k]) for k in ("start", "end"))
    require(now.tzinfo is not None and start <= now < end
            and end - start <= timedelta(hours=1), "PILOT_WINDOW_INVALID")
    remaining = int((end - now).total_seconds())
    require(remaining > 0, "PILOT_WINDOW_EXPIRED")
    require(isinstance(launch["image"], str)
            and re.fullmatch(r"sha256:[0-9a-f]{64}", launch["image"]),
            "IMMUTABLE_LOCAL_IMAGE_REQUIRED")
    bind = ipaddress.IPv4Address(launch["bind_ipv4"])
    require(str(bind) == launch["bind_ipv4"] and any(
        bind in ipaddress.IPv4Network(cidr) for cidr in
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")),
        "EXACT_PRIVATE_RELAY_BIND_REQUIRED")
    require(type(launch["port"]) is int and 1024 <= launch["port"] <= 65535,
            "ISOLATED_PORT_REQUIRED")
    require(launch["network"] == NETWORK, "DEDICATED_NETWORK_REQUIRED")
    bao = urlsplit(launch["openbao_url"])
    require(bao.scheme in ("http", "https") and bao.hostname
            and bao.username is None and bao.password is None
            and not bao.path and not bao.query and not bao.fragment
            and bao.port is not None, "REVIEWED_OPENBAO_ORIGIN_REQUIRED")
    require(isinstance(launch["oauth_scope"], str)
            and launch["oauth_scope"].endswith("/Jason.Read")
            and len(launch["oauth_scope"]) < 512
            and not any(c.isspace() for c in launch["oauth_scope"]),
            "EXACT_EXISTING_OWNER_OAUTH_SCOPE_REQUIRED")

    require(all(isinstance(launch[k], str) and re.fullmatch(r"[0-9a-f]{64}", launch[k])
                for k in ("runtime_config_sha256", "identity_boundary_sha256")),
            "EXACT_CONFIG_AND_BOUNDARY_PINS_REQUIRED")
    def fingerprint(value):
        return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                 ensure_ascii=True, allow_nan=False).encode()).hexdigest()

    # All host sources are dedicated to this pilot. No caller-supplied mounts,
    # inherited environment, privileged flags, production paths or socket.
    mounts = [
        (RUNTIME_ROOT / "runtime-config" / "partner-validation.json",
         POLICY_DIR + "/partner-validation.json", True),
        (RUNTIME_ROOT / "runtime-config" / "jason-owner-authorization-profile.json",
         POLICY_DIR + "/jason-owner-authorization-profile.json", True),
        (RUNTIME_ROOT / "runtime-state", "/var/lib/jason", False),
        (RUNTIME_ROOT / "runtime-projection" / "microsoft-group-read",
         SECRET_ROOT + "/microsoft-group-read", True),
        (RUNTIME_ROOT / "runtime-projection" / "autotask-read-only",
         SECRET_ROOT + "/autotask-read-only", True),
    ]
    env = {
        "JASON_MCP_RESOURCE_URL": origin + "/mcp",
        "JASON_MCP_OAUTH_ISSUER_URL": origin + "/",
        "JASON_MCP_OAUTH_REQUEST_SCOPE": launch["oauth_scope"],
        "JASON_AOT_ADMIN_APPROVER_PROFILE": "jason-owner-v1",
        "JASON_OPENBAO_URL": launch["openbao_url"],
    }
    manifest = {
        "schema_version": "1.0", "action": "LAUNCH-EXACT-ISOLATED-PARTNER-PILOT",
        "scope_schema_id": "isolated-partner-pilot-launch-v1",
        "container": CONTAINER, "image": launch["image"], "pull": "never",
        "network": NETWORK, "host_bind": str(bind), "host_port": launch["port"],
        "container_port": 8000, "user": "1000:1000", "read_only": True,
        "cap_drop": ["ALL"], "no_new_privileges": True, "restart": "no",
        "mounts": [{"source": str(path), "target": target, "read_only": ro}
                   for path, target, ro in mounts],
        "environment": env, "entrypoint": ["jason-mcp"],
        "expires_at": cfg["end"],
        "runtime_max_seconds": int((end - start).total_seconds()),
        "pilot_config_sha256": fingerprint(cfg),
        "runtime_config_sha256": launch["runtime_config_sha256"],
        "identity_boundary_sha256": launch["identity_boundary_sha256"],
        "provider_mutations_allowed": False, "production_authority": False,
        "requires_independent_root_admission": True,
        "requires_authenticated_owner_decision": True,
        "requires_network_and_egress_verification": True,
        "requires_exact_image_and_mount_custody": True,
        "requires_isolated_identity_and_boundary_readback": True,
        "requires_no_ambient_provider_authority": True,
        "requires_verified_tls_route": True,
        "requires_host_enforced_expiry": True,
    }
    digest = fingerprint(manifest)
    return {"manifest": manifest, "manifest_sha256": digest,
            "execution_eligible": False}


def prepare_executor_path_extension(*, before, reviewed_before_sha256):
    """Render the sole approved Root executor path delta, without installing it.

    Mirrors the existing native installer byte-substitution contract. The
    independently admitted installer must recheck exact before bytes, create
    the dedicated root-owned directory through approved provisioning, retain
    the before-image, reload without restarting and verify the effective unit.
    """
    from hashlib import sha256
    import re

    marker = b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n"
    addition = b"ReadWritePaths=/opt/jason-preprod/isolated-auth\n"
    entry = (b"ExecStart=/usr/bin/python3 -I -B "
             b"/usr/local/lib/jason/owner-objective/anchor/tools/"
             b"owner_objective_maintenance_anchor.py\n")
    require(type(before) is bytes and 0 < len(before) <= 16384
            and isinstance(reviewed_before_sha256, str)
            and re.fullmatch(r"[0-9a-f]{64}", reviewed_before_sha256)
            and sha256(before).hexdigest() == reviewed_before_sha256,
            "EXACT_REVIEWED_EXECUTOR_BEFORE_REQUIRED")
    require(before.count(b"[Service]\n") == 1 and before.count(entry) == 1
            and before.count(b"ExecStart=") == 1 and before.count(marker) == 1
            and before.count(b"User=") == before.count(b"User=root\n") == 1
            and before.count(b"ProtectSystem=") == before.count(b"ProtectSystem=strict\n") == 1
            and before.count(b"ProtectHome=") == before.count(b"ProtectHome=read-only\n") == 1
            and before.count(b"NoNewPrivileges=") == before.count(b"NoNewPrivileges=yes\n") == 1
            and before.index(b"[Service]\n") < before.index(marker)
            and addition not in before, "EXACT_EXISTING_ROOT_EXECUTOR_REQUIRED")
    paths = [path for line in before.splitlines()
             if line.startswith(b"ReadWritePaths=")
             for path in line.split(b"=", 1)[1].split()]
    from posixpath import normpath
    cleaned = [path.lstrip(b"-+") for path in paths]
    forbidden = {b"/", b"/opt", b"/opt/jason", b"/opt/jason/preprod", b"/opt/jason-preprod",
                 b"/opt/jason/preprod/isolated-auth", b"/opt/jason-preprod/isolated-auth"}
    require(all(path.startswith(b"/") and path == normpath(path)
                and b'"' not in path and b"'" not in path for path in cleaned)
            and not forbidden & set(cleaned), "NO_EXISTING_OR_BROAD_PILOT_WRITE_SCOPE")
    after = before.replace(marker, addition + marker, 1)
    require(after.count(addition) == 1 and after.replace(addition, b"", 1) == before,
            "EXACT_SINGLE_PATH_DELTA")
    return {
        "action": "EXTEND-EXACT-ISOLATED-PARTNER-EXECUTOR-PATH",
        "scope_schema_id": "isolated-partner-executor-path-v1",
        "unit": "jason-owner-objective-executor.service",
        "before_sha256": reviewed_before_sha256,
        "after_sha256": sha256(after).hexdigest(),
        "after": after,
        "added_write_path": str(RUNTIME_ROOT),
        "directory_required_before_install": True,
        "requires_independent_root_admission": True,
        "requires_authenticated_owner_decision": True,
        "requires_preserved_exact_before_image": True,
        "requires_effective_systemd_readback": True,
        "service_restart_allowed": False,
        "production_workload_changes_allowed": False,
        "execution_eligible": False,
    }
