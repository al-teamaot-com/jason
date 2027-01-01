"""Exact finite partner-pilot transaction for the existing native Root store.

No CLI, new approval transport, Root bootstrap or ambient provider authority.
The independently pinned native dispatcher must supply the canonical signed
decision and an admitted host implementing the exact preflight/readback ports.
Scope rendering and the metadata-only gate are kept in this single source
module so the existing bounded Root closure need not gain extra file slots.
This source is not itself admission and must not be executed from a checkout.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from tools import owner_objective_authority_enrollment as owner
from tools import owner_objective_anchor_successor as successor

FORBIDDEN = ('/opt/jason/bootstrap', '/run/jason-runtime-credentials', '/run/jason-secrets', '/var/lib/jason')


def check(root: Path, *, lifecycle_artifacts: bool = False) -> dict:
    root = root.absolute()
    if root.is_symlink() or not root.is_dir():
        return {'ready': False, 'reason': 'PRIVATE_DIRECTORY_MISSING_OR_SYMLINK'}
    resolved = root.resolve()
    if any(str(resolved) == p or str(resolved).startswith(p + '/') for p in FORBIDDEN):
        return {'ready': False, 'reason': 'PRODUCTION_CREDENTIAL_PATH_FORBIDDEN'}
    if root.stat().st_mode & 0o077:
        return {'ready': False, 'reason': 'DIRECTORY_PERMISSIONS_TOO_BROAD'}
    names = ('role-id', 'secret-id') if lifecycle_artifacts else ('role_id', 'secret_id')
    for name in names:
        p = root / name
        if p.is_symlink() or not p.is_file():
            return {'ready': False, 'reason': 'ISOLATED_CREDENTIAL_NOT_PRESENT'}
        stat = p.stat()
        if stat.st_mode & 0o077 or stat.st_size == 0 or stat.st_size > 16384:
            return {'ready': False, 'reason': 'CREDENTIAL_METADATA_INVALID'}
    return {'ready': True, 'reason': 'ISOLATION_METADATA_CHECK_PASSED_NOT_AUTHORIZATION_PROOF'}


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
                  reviewed_clients, graph_credentials, now, lifecycle_artifacts=True):
    """Render the exact existing pilot config; metadata-only credential checks.

    Root launch supplies the runtime projection, while the existing standalone
    provisioning check continues to inspect lifecycle artifacts.

    The independent reviewed origin/client values are inputs from the Root plan,
    not proof of authority. This function has no execute or install entry point.
    """
    host = _origin(origin)
    require(origin == reviewed_origin, "ORIGIN_NOT_EXACTLY_REVIEWED")
    require(bool(excluded_origins) and all(_origin(x) != host for x in excluded_origins),
            "PRODUCTION_ORIGIN_FORBIDDEN")
    fields = {"home", "application", "thumbprint", "account", "clients", "approved", "start", "end"}
    require(set(config) == fields or (set(config) == fields | {"openbao_transport"}
            and config["openbao_transport"] == BAO_RELAY_PROFILE), "PILOT_CONFIG_FIELDS")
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
    # Graph is the only provider authenticated inside this pilot. Autotask
    # data is read separately through Jason's existing governed RO capability.
    # Never copy, expose, or mount its production credential into this runtime.
    root = Path(graph_credentials)
    require(root.is_absolute() and root == root.resolve(),
            "ISOLATED_CANONICAL_CREDENTIAL_ROOT")
    require(check(root, lifecycle_artifacts=lifecycle_artifacts)["ready"],
            "ISOLATED_CREDENTIAL_METADATA_NOT_READY")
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
BAO_RELAY_PROFILE = "root-unix-relay-v1"
BAO_RELAY_ORIGIN = "http://127.0.0.1:8200"
BAO_LOGIN = "/v1/auth/approle/login"
BAO_READ = "/v1/secret/data/connectors/microsoft-graph/preproduction/group-read"
BAO_REVOKE = "/v1/auth/token/revoke-self"
BAO_MAX_FRAME = 65536
# Linux asm-generic/socket.h SO_PEERPIDFD (kernel >=6.5); Python may
# not yet export the constant. No PID-only fallback is permitted.
BAO_SO_PEERPIDFD = 77


def microsoft_hosts(pins):
    """Use only the two signed HTTPS names for this finite Graph window."""
    import ipaddress
    require(type(pins) is dict and set(pins) == {
        "login.microsoftonline.com", "graph.microsoft.com"}, "EXACT_MICROSOFT_HOSTS")
    entries = []
    for host, ips in sorted(pins.items()):
        require(type(ips) is list and 1 <= len(ips) <= 16 and all(
            type(ip) is str for ip in ips) and ips == sorted(set(ips)), "EXACT_MICROSOFT_IPS")
        for ip in ips:
            addr = ipaddress.IPv4Address(ip)
            require(ip == str(addr) and addr.is_global and not addr.is_reserved
                    and not addr.is_multicast, "PUBLIC_MICROSOFT_ADDRESS")
            entries.append(host + ":" + ip)
    return entries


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
            and set(launch) - {"microsoft_ipv4", "openbao_transport"} == {"image", "bind_ipv4", "port", "openbao_url",
                                "oauth_scope", "network", "runtime_config_sha256",
                                "identity_boundary_sha256", "engine_sha256"},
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
    relay = "openbao_transport" in launch or "openbao_transport" in cfg
    require(not relay or (launch.get("openbao_transport") == cfg.get("openbao_transport") == BAO_RELAY_PROFILE
                          and launch["openbao_url"] == BAO_RELAY_ORIGIN), "EXACT_ISOLATED_BAO_RELAY")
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
                for k in ("runtime_config_sha256", "identity_boundary_sha256", "engine_sha256")),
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
        "engine_sha256": launch["engine_sha256"],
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
    if relay:
        manifest["openbao_transport"] = BAO_RELAY_PROFILE
    if "microsoft_ipv4" in launch:
        microsoft_hosts(launch["microsoft_ipv4"])
        manifest["microsoft_ipv4"] = launch["microsoft_ipv4"]
    digest = fingerprint(manifest)
    return {"manifest": manifest, "manifest_sha256": digest,
            "execution_eligible": False}


def prepare_executor_path_extension(*, before, reviewed_before_sha256):
    """Render the historical proposed executor-path extension, never install it.

    The finite launch host now intentionally keeps the isolated inputs host-RO;
    this compatibility renderer is not a launch prerequisite or authority.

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

ACTION = "LAUNCH-EXACT-ISOLATED-PARTNER-PILOT"
SCHEMA = "isolated-partner-pilot-launch-v1"
COMPONENT = "approval-infrastructure"
CONTRACT = ("release.approval.maintenance.refresh", "2.0.0")


def need(ok, reason):
    if not ok:
        raise PermissionError("ISOLATED_NATIVE_LAUNCH_" + reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return sha256(value).hexdigest()


@dataclass(frozen=True)
class NativeLaunchPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    manifest_bytes: bytes

    @property
    def manifest(self):
        return json.loads(self.manifest_bytes)

    def scope(self):
        return dict(action=ACTION, scope_schema_id=SCHEMA,
                    source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
                    rollback_sha=self.rollback_sha,
                    owner_policy_sha256=digest(self.owner_policy),
                    native_config_sha256=digest(self.native_config),
                    runtime_manifest_sha256=digest(self.manifest_bytes),
                    runtime_manifest=self.manifest,
                    production_authority=False, provider_mutations_allowed=False)

    @property
    def digest(self):
        return digest(canonical(self.scope()))


def build_plan(*, source_sha, reviewed_sha, rollback_sha, owner_policy, native_config,
               scope, launch, reviewed_launch, now):
    need(all(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}", s)
             for s in (source_sha, reviewed_sha, rollback_sha)), "EXACT_SOURCE")
    need(source_sha != rollback_sha and isinstance(owner_policy, bytes)
         and isinstance(native_config, bytes), "EXACT_REVIEWED_POLICY")
    owner.owner_from(owner_policy)
    cfg = json.loads(native_config)
    need(isinstance(cfg, dict) and re.fullmatch(r"[0-9a-f]{64}", cfg.get("policy_digest", ""))
         and cfg.get("maintenance_contract_version") == "2.0.0", "NATIVE_CONTRACT")
    rendered = prepare_runtime_launch(
        scope=scope, launch=launch, reviewed_launch=reviewed_launch, now=now)
    manifest = canonical(rendered["manifest"])
    need(digest(manifest) == rendered["manifest_sha256"], "MANIFEST_DIGEST")
    return NativeLaunchPlan(source_sha, reviewed_sha, rollback_sha,
                            owner_policy, native_config, manifest)


def admission(pins):
    return successor.admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT,
                                     component_id=COMPONENT)


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    cfg = json.loads(plan.native_config)
    args = dict(component_id=COMPONENT, candidate_sha=plan.source_sha,
                rollback_sha=plan.rollback_sha, scope_sha256=plan.digest,
                manifest_sha256=plan.digest, action_id=ACTION, scope_schema_id=SCHEMA)
    return ReviewedNativeProfile(
        COMPONENT, cfg["policy_digest"], "Launch exact isolated partner pilot",
        "One bounded read-only isolated Graph pilot, with exact "
        "engine, image, private relay bind, dedicated mounts and expiry."
        + (" One exact startup AppRole Unix relay to host loopback, no provider proxy."
           if plan.manifest.get("openbao_transport") == BAO_RELAY_PROFILE else "")
        + " Scope=" + plan.digest,
        "No production mount, provider write, standing credential, service restart "
        "or another container. On failure or expiry remove only the verified "
        "one-use pilot container bearing the original signed claim.",
        (dict(capability_name=CONTRACT[0], capability_version=CONTRACT[1],
              arguments=args),), maximum_lifetime_seconds=900)


class SignedPartnerLaunchDecision(owner.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def remaining_seconds(plan, now):
    expiry = datetime.fromisoformat(plan.manifest["expires_at"])
    need(now.tzinfo is not None and expiry.tzinfo is not None, "TIMEZONE")
    seconds = int((expiry - now).total_seconds())
    need(0 < seconds <= plan.manifest["runtime_max_seconds"] <= 3600,
         "FINITE_WINDOW")
    return seconds


def fixed_launch_argv(plan, reference, now):
    """Only exact reviewed manifest material, no shell or caller command."""
    reference = owner.reference_fields(reference)
    m = plan.manifest
    need(m["action"] == ACTION and m["scope_schema_id"] == SCHEMA
         and m["container"] == CONTAINER
         and m["network"] == NETWORK
         and m["pull"] == "never" and m["user"] == "1000:1000"
         and m["read_only"] is True and m["cap_drop"] == ["ALL"]
         and m["no_new_privileges"] is True and m["restart"] == "no"
         and m["provider_mutations_allowed"] is False
         and m["production_authority"] is False
         and m["entrypoint"] == ["jason-mcp"], "EXACT_MANIFEST_CONTRACT")
    expected_mounts = [
        (RUNTIME_ROOT / "runtime-config" / "partner-validation.json",
         POLICY_DIR + "/partner-validation.json", True),
        (RUNTIME_ROOT / "runtime-config" / "jason-owner-authorization-profile.json",
         POLICY_DIR + "/jason-owner-authorization-profile.json", True),
        (RUNTIME_ROOT / "runtime-state", "/var/lib/jason", False),
        (RUNTIME_ROOT / "runtime-projection" / "microsoft-group-read",
         SECRET_ROOT + "/microsoft-group-read", True),
    ]
    need(m["mounts"] == [dict(source=str(path), target=target, read_only=ro)
                          for path, target, ro in expected_mounts], "EXACT_ISOLATED_MOUNTS")
    env = m["environment"]
    need(set(env) == {"JASON_MCP_RESOURCE_URL", "JASON_MCP_OAUTH_ISSUER_URL",
                      "JASON_MCP_OAUTH_REQUEST_SCOPE", "JASON_AOT_ADMIN_APPROVER_PROFILE",
                      "JASON_OPENBAO_URL"} and env["JASON_AOT_ADMIN_APPROVER_PROFILE"] == "jason-owner-v1"
         and all(isinstance(v, str) and "\x00" not in v and "\n" not in v for v in env.values()),
         "EXACT_ISOLATED_ENVIRONMENT")
    need("openbao_transport" not in m or (m["openbao_transport"] == BAO_RELAY_PROFILE
         and env["JASON_OPENBAO_URL"] == BAO_RELAY_ORIGIN), "EXACT_BAO_RELAY_MANIFEST")
    import ipaddress
    origin = env["JASON_MCP_OAUTH_ISSUER_URL"].removesuffix("/")
    _origin(origin)
    bind = ipaddress.IPv4Address(m["host_bind"])
    need(origin != "https://mcp-jason.teamaot.com"
         and env["JASON_MCP_RESOURCE_URL"] == origin + "/mcp"
         and env["JASON_MCP_OAUTH_REQUEST_SCOPE"].endswith("/Jason.Read")
         and str(bind) == m["host_bind"] and any(bind in ipaddress.IPv4Network(cidr)
             for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
         and type(m["host_port"]) is int and 1024 <= m["host_port"] <= 65535
         and m["container_port"] == 8000
         and re.fullmatch(r"sha256:[0-9a-f]{64}", m["image"]), "EXACT_ISOLATED_ORIGIN_IMAGE_BIND")
    seconds = remaining_seconds(plan, now)
    need(re.fullmatch(r"[0-9a-f]{64}", m.get("engine_sha256", "")), "ENGINE_PIN")
    args = [*ENGINE_PREFIX, "run",
            "--rm", "--init", "--pull=never", "--name", m["container"],
            "--label", "com.teamaot.jason.isolated-claim=" + reference["claim_id"],
            "--label", "com.teamaot.jason.isolated-scope=" + plan.digest,
            "--network", m["network"],
            "--publish", f'{m["host_bind"]}:{m["host_port"]}:{m["container_port"]}',
            "--user", "1000:1000", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,mode=1777"]
    if "microsoft_ipv4" in m:
        for entry in microsoft_hosts(m["microsoft_ipv4"]):
            args += ["--add-host", entry]
    for mount in m["mounts"]:
        args += ["--mount", "type=bind,src=" + mount["source"] +
                 ",dst=" + mount["target"] + (",readonly" if mount["read_only"] else "")]
    for key, value in sorted(m["environment"].items()):
        args += ["--env", key + "=" + value]
    # Foreground host supervision and an image-local timeout provide separate
    # cutoff paths. The host preflight must verify the pinned timeout binary.
    return tuple(args + ["--entrypoint", "/usr/bin/timeout", m["image"],
                         "--signal=TERM", "--kill-after=5s", str(seconds) + "s",
                         "jason-mcp"])


def execute_finite_launch(plan, *, pins, decision, host, clock=None):
    """Consume the existing original signed claim and supervise exactly one pilot.

    host is the independently admitted Root host port, not a request-supplied
    executable. It must verify actual image/mount custody, effective executor
    write boundary, dedicated network/egress, TLS route, identity snapshots,
    absent container and timer binary before mutation. It owns exact cleanup
    and independent launch readback. No live counts are inferred from launch.
    """
    clock = clock or (lambda: datetime.now(timezone.utc))
    admission(pins)
    need(isinstance(decision, SignedPartnerLaunchDecision), "CANONICAL_DECISION")
    need(type(plan) is NativeLaunchPlan, "EXACT_PLAN")
    with host.lock():
        reference, outcome = decision.retained(plan)
        if outcome is not None:
            # Previous native completion is readback only; never re-launch.
            return outcome
        reference = decision.authorize(plan, boundary_pins=pins,
            native_preflight=lambda r: host.verify_exact_before(plan, r) is True)
        process = ExactDockerLease(plan, reference)
        # The original signed claim is consumed before a durable intent. A
        # retained intent is recovered, never used to launch the pilot again.
        host.retain_intent(plan, reference)
        result = None
        try:
            result = host.run_lease(plan, reference, process, clock())
            need(result["host_expiry"] is True or result["process_exit_code"] in (0, 124),
                 "PILOT_PROCESS_EXIT_NOT_VERIFIED")
            need(result.get("route_verified") is True
                 and re.fullmatch(r"[0-9a-f]{64}", result.get("observed_id", "")),
                 "ACTUAL_ISOLATED_ROUTE_NOT_OBSERVED")
        finally:
            # Verify original claim label, image, network and container ID
            # before cleanup; never remove a name-only match.
            try:
                need(process.cleanup() is True, "EXACT_CLEANUP")
                host.retain_terminal(plan, reference, result)
            except BaseException as exc:
                # An unresolved claim remains unresolved. Best-effort
                # diagnostic receipt is not a terminal or cleanup proof.
                if isinstance(host, RootPartnerHost):
                    host.retain_failure_diagnostic(plan, reference, result,
                        terminal_verified=False, cleanup_error=exc)
                raise
        return decision.complete(plan, native_readback=lambda r:
                                 host.native_launch_readback(plan, r))


# One fixed, privately provisioned endpoint. The signer binds the actual
# engine instance, not just a pathname. Never start, configure or repair it.
ENGINE_HOME = Path("/opt/jason-preprod/engine")
ENGINE_CONFIG = ENGINE_HOME / "daemon.json"
ENGINE_CONFIG_SHA256 = "0b6220f99add7ea716afbad61b45ca889252058454454beedb94422c4be6377a"
ENGINE_UNIT_SHA256 = "ef273325932e1c0813ba54804ed20ee61e44eca98e078ee8d571f67c27957a35"
ENGINE_SOCKET = Path("/run/jason-graph-engine/docker.sock")
ENGINE_NETWORK = Path("/run/netns/jason-graph-preprod")
ENGINE_PREFIX = ("/usr/bin/docker", "--host", "unix://" + str(ENGINE_SOCKET))
ENGINE_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/nonexistent"}


def _engine_peer():
    """Attest the socket and its Root peer before sending any Docker request."""
    import socket, stat, struct
    from tools import owner_objective_current_install as install

    install.root_dir(ENGINE_SOCKET.parent)
    install.root_dir(ENGINE_HOME / "data")
    install.root_dir(ENGINE_NETWORK.parent)
    need(stat.S_IMODE(ENGINE_SOCKET.parent.stat().st_mode) == 0o700
         and digest(install.read(ENGINE_CONFIG, 0, 0o400, maximum=4096)) == ENGINE_CONFIG_SHA256,
         "PRIVATE_ENGINE_CONFIGURATION")
    meta = ENGINE_SOCKET.lstat()
    need(stat.S_ISSOCK(meta.st_mode) and meta.st_uid == meta.st_gid == 0
         and meta.st_nlink == 1 and stat.S_IMODE(meta.st_mode) in (0o600, 0o660),
         "PRIVATE_ENGINE_SOCKET")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(2)
        peer.connect(str(ENGINE_SOCKET))
        pid, uid, gid = struct.unpack("3i", peer.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        need(uid == gid == 0 and pid > 1, "PRIVATE_ENGINE_OWNER")
        proc = Path("/proc") / str(pid)
        need((proc / "exe").samefile("/usr/bin/dockerd")
             and (proc / "cmdline").read_bytes() == (
                 "/usr/bin/dockerd\0--config-file=" + str(ENGINE_CONFIG) + "\0").encode(),
             "PRIVATE_ENGINE_PROCESS")
        net = proc / "ns/net"
        need(not ENGINE_NETWORK.is_symlink() and net.samefile(ENGINE_NETWORK)
             and not net.samefile("/proc/1/ns/net") and not net.samefile("/proc/self/ns/net")
             and not (proc / "ns/mnt").samefile("/proc/1/ns/mnt")
             and not (proc / "root/run/containerd").samefile("/run/containerd"),
             "PRIVATE_ENGINE_NAMESPACES")
        current = ENGINE_SOCKET.lstat()
        need((current.st_dev, current.st_ino, current.st_ctime_ns) ==
             (meta.st_dev, meta.st_ino, meta.st_ctime_ns), "PRIVATE_ENGINE_REPLACED")
        return (pid, meta.st_dev, meta.st_ino, meta.st_ctime_ns, net.stat().st_ino)


def engine_fingerprint():
    """Read-only Root observation for the existing reviewed launch document."""
    import subprocess
    peer = _engine_peer()
    info = subprocess.run(ENGINE_PREFIX + ("info", "--format", "{{.ID}} {{.DockerRootDir}}"),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=dict(ENGINE_ENV), cwd="/", shell=False, check=False, timeout=5)
    fields = info.stdout.decode("ascii").split()
    need(info.returncode == 0 and len(fields) == 2
         and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", fields[0])
         and fields[1] == str(ENGINE_HOME / "data") and _engine_peer() == peer,
         "PRIVATE_ENGINE_READBACK")
    return digest(canonical([ENGINE_CONFIG_SHA256, peer, fields]))


def _engine_window(expires_at):
    """Check the effective Root service during review and pre-claim inspection."""
    import subprocess, time
    from tools import owner_objective_current_install as install
    name = "jason-graph-engine.service"
    keys = ("ActiveState", "MainPID", "ExecMainStartTimestampMonotonic",
            "RuntimeMaxUSec", "FragmentPath", "DropInPaths", "NeedDaemonReload")
    data = subprocess.check_output(
        ["/usr/bin/systemctl", "show", name, "--no-pager", "-p", ",".join(keys)],
        cwd="/", timeout=5, env=dict(ENGINE_ENV), text=True)
    row = dict(line.split("=", 1) for line in data.splitlines())
    need(set(row) == set(keys) and row["ActiveState"] == "active"
         and row["NeedDaemonReload"] == "no" and row["DropInPaths"] == ""
         and row["RuntimeMaxUSec"] == "1h" and row["MainPID"] == str(_engine_peer()[0]),
         "ACTIVE_ENGINE_SERVICE")
    unit = Path(row["FragmentPath"])
    need(unit in (Path("/run/systemd/system") / name, Path("/etc/systemd/system") / name)
         and digest(install.read(unit, 0, 0o644, maximum=4096)) == ENGINE_UNIT_SHA256,
         "REVIEWED_ENGINE_UNIT")
    started = int(row["ExecMainStartTimestampMonotonic"]) / 1_000_000
    elapsed = time.monotonic() - started
    window = (datetime.fromisoformat(expires_at) - datetime.now(timezone.utc)).total_seconds()
    # Allow four minutes for bounded removal, terminal proofs and clean stop.
    need(started > 0 and elapsed >= 0 and 0 < window < 3600 - elapsed - 240,
         "INSUFFICIENT_ENGINE_LIFETIME")


def _check_engine(pin):
    import subprocess
    try:
        need(isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin)
             and engine_fingerprint() == pin, "REVIEWED_ENGINE_REQUIRED")
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        raise PermissionError("ISOLATED_NATIVE_LAUNCH_ENGINE_PROBE_TIMEOUT") from exc


def _engine_call(pin, argv, timeout, *, runner=None):
    """Shared fail-closed route for inspection and exact claim cleanup."""
    import subprocess
    need(argv[:3] == ENGINE_PREFIX, "REVIEWED_ENGINE_REQUIRED")
    _check_engine(pin)
    result = (runner or subprocess.run)(argv, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=dict(ENGINE_ENV), cwd="/", shell=False, timeout=timeout, check=False)
    _check_engine(pin)
    return result


class ExactDockerLease:
    """Concrete fixed Root process port. No CLI or authority of its own.

    Construct and invoke only from the independently admitted native host
    after the original signed decision and exact preflight. Tests inject an
    offline process runner; a checkout must never be executed as Root.
    """
    PREFIX = ENGINE_PREFIX

    def __init__(self, plan, reference, *, runner=None):
        import subprocess
        self.plan = plan
        self.reference = owner.reference_fields(reference)
        self.runner = runner or subprocess.run

    def _call(self, argv, timeout):
        return _engine_call(self.plan.manifest.get("engine_sha256"), argv, timeout,
                            runner=self.runner)

    def _ids(self):
        result = self._call(self.PREFIX + ("container", "ls", "--all", "--no-trunc",
            "--filter", "name=^/" + CONTAINER + "$",
            "--format", "{{.ID}}"), 15)
        need(result.returncode == 0 and len(result.stdout) <= 256, "CONTAINER_LIST_READBACK")
        ids = result.stdout.decode("ascii").split()
        need(len(ids) <= 1 and all(re.fullmatch(r"[0-9a-f]{64}", x) for x in ids),
             "EXACT_CONTAINER_ID")
        return ids

    def _owned_id(self, identity, *, verify_binding=False, return_row=False):
        result = self._call(self.PREFIX + ("container", "inspect", identity), 15)
        need(result.returncode == 0 and len(result.stdout) <= 262144,
             "CONTAINER_INSPECT_READBACK")
        rows = json.loads(result.stdout)
        need(type(rows) is list and len(rows) == 1, "EXACT_CONTAINER_INSPECT")
        row = rows[0]
        m = self.plan.manifest
        labels = row.get("Config", {}).get("Labels") or {}
        config = row.get("HostConfig", {})
        mounts = row.get("Mounts", [])
        expected = {(x["source"], x["target"], not x["read_only"]) for x in m["mounts"]}
        binding = {str(m["container_port"]) + "/tcp": [
            {"HostIp": m["host_bind"], "HostPort": str(m["host_port"])}]}
        actual = {(x["Source"], x["Destination"], x["RW"]) for x in mounts
                  if x.get("Type") == "bind"}
        need(row.get("Id") == identity and row.get("Name") == "/" + CONTAINER
             and row.get("Image") == m["image"] and
             labels.get("com.teamaot.jason.isolated-claim") == self.reference["claim_id"]
             and labels.get("com.teamaot.jason.isolated-scope") == self.plan.digest
             and config.get("NetworkMode") == NETWORK
             and config.get("Privileged") is False and config.get("ReadonlyRootfs") is True
             and expected == actual and len(mounts) == len(expected),
             "FOREIGN_CONTAINER_NOT_TOUCHED")
        # Wrong publication prevents acceptance, not cleanup of a separately
        # proven claim-owned container on the bounded failure path.
        if verify_binding:
            if row.get("State", {}).get("Running"):
                need(set(row.get("NetworkSettings", {}).get("Networks", {})) == {NETWORK},
                     "EXACT_CONTAINER_NETWORK")
            hosts = microsoft_hosts(m["microsoft_ipv4"]) if "microsoft_ipv4" in m else []
            need(sorted(config.get("ExtraHosts") or []) == sorted(hosts),
                 "EXACT_MICROSOFT_HOST_READBACK")
            # Docker includes image-declared, unpublished EXPOSE entries as
            # null in live Ports. The reviewed MCP image also declares
            # 8080/tcp; it is NOT an approved host publication. Preserve the
            # exact requested and effective binding and tolerate only this
            # one explicit null entry for the exact image exposure shape.
            live = row.get("NetworkSettings", {}).get("Ports")
            exposed = row.get("Config", {}).get("ExposedPorts")
            allowed_live = (live == binding or (
                exposed == {"8000/tcp": {}, "8080/tcp": {}}
                and live == {**binding, "8080/tcp": None}))
            need(config.get("PortBindings") == binding
                 and (not row.get("State", {}).get("Running") or allowed_live),
                 "EXACT_CONTAINER_PUBLISHED_BINDING")
        return row if return_row else identity

    def run(self, now):
        """Run one foreground container with a host timeout and local cutoff."""
        import subprocess, time
        need(not self._ids(), "CONTAINER_ALREADY_PRESENT")
        pin = self.plan.manifest.get("engine_sha256")
        _check_engine(pin)
        # Never add preflight or probe time to the signed absolute deadline.
        start = max(now, datetime.now(timezone.utc))
        argv = fixed_launch_argv(self.plan, self.reference, start)
        seconds = remaining_seconds(self.plan, start)
        deadline = time.monotonic() + seconds
        try:
            result = self.runner(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env=dict(ENGINE_ENV), cwd="/", shell=False,
                timeout=seconds, check=False)
            return {"process_exit_code": result.returncode, "host_expiry": False}
        except subprocess.TimeoutExpired as exc:
            # CPython can report the fractional time remaining at wait().
            need(exc.cmd == argv and time.monotonic() >= deadline, "FOREGROUND_TIMEOUT_REQUIRED")
            return {"process_exit_code": None, "host_expiry": True}
        finally:
            _check_engine(pin)

    def cleanup(self):
        """Remove only the exact claim-owned immutable container, never by name."""
        ids = self._ids()
        if ids:
            identity = self._owned_id(ids[0])
            result = self._call(self.PREFIX + ("container", "rm", "--force", identity), 20)
            need(result.returncode == 0 or not self._ids(), "EXACT_REMOVAL_FAILED")
        need(not self._ids(), "PILOT_CONTAINER_REMAINS")
        return True


# Fixed host ports for the existing independently admitted Root dispatcher.
# The reviewed configuration is not a command or approval transport. It is
# protected launch material, bound into the original exact Owner decision.
PILOT_ORIGIN = "https://mcp-jason-preprod.teamaot.com"
ROOT_CONFIG = RUNTIME_ROOT / "runtime-config"
PILOT_CONFIG = ROOT_CONFIG / "partner-validation.json"
PILOT_OWNER = ROOT_CONFIG / "jason-owner-authorization-profile.json"
HOST_REVIEW = ROOT_CONFIG / "partner-launch-review.json"
STATE_ROOT = RUNTIME_ROOT / "runtime-state"
BOUNDARY_DB = STATE_ROOT / "authority" / "client-boundaries.sqlite3"
GRAPH_PROJECTION = RUNTIME_ROOT / "runtime-projection" / "microsoft-group-read"
BAO_LIFECYCLE_SOURCE = RUNTIME_ROOT / "openbao" / "microsoft-graph-group-read"
BAO_RELAY_SOCKET = STATE_ROOT / "partner-openbao.sock"


def network_fingerprint(row):
    """Readback the exact dedicated, egress-capable bridge, never a peer."""
    import ipaddress
    need(isinstance(row, dict) and row.get("Name") == NETWORK
         and re.fullmatch(r"[0-9a-f]{64}", row.get("Id", ""))
         and row.get("Driver") == "bridge" and row.get("Scope") == "local"
         and row.get("Internal") is False and row.get("Attachable") is False
         and row.get("Ingress") is False and not (row.get("Containers") or {}),
         "DEDICATED_EGRESS_NETWORK")
    pools = row.get("IPAM", {}).get("Config")
    need(isinstance(pools, list) and 0 < len(pools) <= 2, "EXACT_PRIVATE_NETWORK_POOL")
    for pool in pools:
        block = ipaddress.ip_network(pool["Subnet"], strict=True)
        need(block.version == 4 and any(block.subnet_of(ipaddress.ip_network(parent))
             for parent in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")),
             "PRIVATE_NETWORK_POOL")
        if pool.get("Gateway"):
            need(ipaddress.ip_address(pool["Gateway"]) in block, "PRIVATE_NETWORK_GATEWAY")
    return digest(canonical({key: row.get(key) for key in (
        "Id", "Name", "Driver", "Scope", "Internal", "Attachable", "Ingress",
        "IPAM", "Options", "Labels")}))


def verify_relay_readback(row, launch, now):
    """Validate independently collected effective Caddy route evidence before launch."""
    need(type(row) is dict and set(row) == {
         "source", "command_id", "status", "origin", "upstream", "route_count",
         "effective_config_sha256", "observed_at"}
         and row["source"] == "aws-ssm-caddy-effective-config"
         and row["status"] == "Success"
         and row["origin"] == PILOT_ORIGIN
         and row["upstream"] == f"http://{launch['bind_ipv4']}:{launch['port']}"
         and type(row["route_count"]) is int and row["route_count"] == 1
         and isinstance(row["effective_config_sha256"],str)
         and re.fullmatch(r"[0-9a-f]{64}", row["effective_config_sha256"]),
         "EXACT_EFFECTIVE_RELAY_READBACK_REQUIRED")
    try:
        _uuid(row["command_id"])
        observed = datetime.fromisoformat(row["observed_at"])
        age = (now - observed).total_seconds()
    except (ValueError, TypeError):
        need(False, "FRESH_EFFECTIVE_RELAY_READBACK")
    need(0 <= age <= 900, "FRESH_EFFECTIVE_RELAY_READBACK")


def reviewed_config_fingerprint(config, owner_policy, review):
    """Bind actual immutable config and reviewed network/image evidence."""
    material = dict(review)
    material["launch"] = dict(material["launch"])
    material["launch"].pop("runtime_config_sha256", None)
    return digest(canonical(dict(config_sha256=digest(config),
        owner_policy_sha256=digest(owner_policy), reviewed_host=material)))


def plan_from_reviewed_scope(scope, policy, native_config):
    need(isinstance(scope, dict) and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA, "EXACT_RETAINED_ACTION")
    plan = NativeLaunchPlan(scope["source_sha"], scope["reviewed_sha"],
        scope["rollback_sha"], policy, native_config,
        canonical(scope["runtime_manifest"]))
    need(plan.scope() == scope and all(re.fullmatch(r"[0-9a-f]{40}", x)
         for x in (plan.source_sha, plan.reviewed_sha, plan.rollback_sha))
         and plan.source_sha != plan.rollback_sha, "EXACT_RETAINED_SCOPE")
    return plan


def _bao_relay_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            need(key not in result, "BAO_RELAY_DUPLICATE_FIELD")
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise PermissionError("BAO_RELAY_INVALID_JSON") from None


def _bao_relay_timeout(peer, deadline):
    import time
    remaining = deadline - time.monotonic()
    need(remaining > 0, "BAO_RELAY_EXPIRED")
    peer.settimeout(min(remaining, 25.0))


def _bao_relay_recv(peer, deadline):
    import struct
    def get(size):
        result = bytearray()
        while len(result) < size:
            _bao_relay_timeout(peer, deadline)
            value = peer.recv(size - len(result))
            need(value, "BAO_RELAY_DISCONNECTED")
            result.extend(value)
        return bytes(result)
    length = struct.unpack("!I", get(4))[0]
    need(0 < length <= BAO_MAX_FRAME, "BAO_RELAY_FRAME_BOUND")
    return _bao_relay_json(get(length))


def _bao_relay_send(peer, deadline, value):
    import struct
    raw = canonical(value)
    need(0 < len(raw) <= BAO_MAX_FRAME, "BAO_RELAY_FRAME_BOUND")
    _bao_relay_timeout(peer, deadline)
    peer.sendall(struct.pack("!I", len(raw)) + raw)


def _bao_deadline(deadline):
    import time
    left = deadline - time.monotonic()
    need(left > 0, "BAO_RELAY_EXPIRED")
    return left


def _bao_relay_http(path, method, payload, token, *, deadline):
    """Fixed local HTTP with total send/header/body deadlines and byte bounds."""
    import http.client, io, socket, time
    need((path, method) in ((BAO_LOGIN, "POST"), (BAO_READ, "GET"), (BAO_REVOKE, "POST")),
         "BAO_RELAY_FIXED_REQUEST")
    if path == BAO_LOGIN:
        need(token is None and type(payload) is dict and set(payload) == {"role_id", "secret_id"}
             and all(_bao_relay_token(value) for value in payload.values()), "BAO_RELAY_FIXED_LOGIN")
    else:
        need(payload is None and _bao_relay_token(token), "BAO_RELAY_FIXED_TOKEN")
    body = canonical(payload) if payload is not None else b""
    headers = ["Host: 127.0.0.1:8200", "Accept: application/json", "Connection: close",
               "Content-Length: " + str(len(body))]
    if payload is not None:
        headers.append("Content-Type: application/json")
    if token is not None:
        headers.append("X-Vault-Token: " + token)
    request = ("\r\n".join([method + " " + path + " HTTP/1.1", *headers, "", ""])).encode("ascii") + body
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as channel:
            channel.settimeout(min(5.0, _bao_deadline(deadline)))
            channel.connect(("127.0.0.1", 8200))
            channel.settimeout(min(5.0, _bao_deadline(deadline)))
            started = time.monotonic()
            channel.sendall(request)
            # An already-dispatched login alone may collect its response for a
            # bounded cleanup grace after cutoff, solely to learn/revoke the
            # issued token. No second request is allowed on this connection.
            response_deadline = min(started + 10, deadline + (5 if path == BAO_LOGIN else 0))
            class BoundedReader(io.RawIOBase):
                budget = 16384
                received = 0
                def readable(self):
                    return True
                def readinto(self, buf):
                    allowed = min(len(buf), self.budget - self.received)
                    need(allowed > 0, "BAO_RELAY_HTTP_HEADER_OR_BODY_BOUND")
                    channel.settimeout(min(5.0, _bao_deadline(response_deadline)))
                    count = channel.recv_into(buf, allowed)
                    self.received += count
                    return count
            reader = BoundedReader()
            class ResponsePort:
                def makefile(self, mode):
                    need(mode == "rb", "BAO_RELAY_HTTP_MODE")
                    return io.BufferedReader(reader)
            with http.client.HTTPResponse(ResponsePort(), method=method) as response:
                response.begin()
                # Standard HTTP parser handles framing; readinto enforces a
                # total deadline even for a slow-trickling line or chunk.
                reader.budget += BAO_MAX_FRAME
                raw = response.read(BAO_MAX_FRAME + 1)
                need(len(raw) <= BAO_MAX_FRAME, "BAO_RELAY_HTTP_BOUND")
                status = response.status
                if not 200 <= status < 300:
                    return status, None
                return status, _bao_relay_json(raw) if raw else None
    except (OSError, http.client.HTTPException):
        raise PermissionError("BAO_RELAY_LOCAL_HTTP_FAILED") from None


def _bao_relay_token(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and all(
        33 <= ord(c) <= 126 for c in value)


def _bao_relay_session(peer, deadline, config_sha, credentials, verify_peer, transport=None):
    """Exact three-message sequence; a token never outlives the session silently."""
    import hmac, time
    transport = transport or _bao_relay_http
    token = None
    success = False
    try:
        verify_peer()
        _bao_relay_send(peer, deadline, {"profile": BAO_RELAY_PROFILE, "config_sha256": config_sha})
        for path, method in ((BAO_LOGIN, "POST"), (BAO_READ, "GET"), (BAO_REVOKE, "POST")):
            request = _bao_relay_recv(peer, deadline)
            verify_peer()
            need(isinstance(request, dict) and set(request) == {"path", "method", "payload", "token"}
                 and request["path"] == path and request["method"] == method,
                 "BAO_RELAY_SEQUENCE")
            payload, supplied = request["payload"], request["token"]
            if path == BAO_LOGIN:
                need(supplied is None and type(payload) is dict and set(payload) == set(credentials)
                     and all(_bao_relay_token(payload[key]) and hmac.compare_digest(payload[key], credentials[key])
                             for key in credentials), "BAO_RELAY_EXACT_APPROLE")
                _bao_deadline(deadline)
                status, data = transport(path, method, credentials, None, deadline=deadline)
                if 200 <= status < 300:
                    candidate = data.get("auth", {}).get("client_token") if isinstance(data, dict) and isinstance(data.get("auth"),dict) else None
                    need(_bao_relay_token(candidate), "BAO_RELAY_LOGIN_RESPONSE")
                    token = candidate
                    data = {"auth": {"client_token": token}}
            else:
                need(payload is None and _bao_relay_token(supplied) and token is not None
                     and hmac.compare_digest(supplied, token), "BAO_RELAY_EXACT_TOKEN")
                _bao_deadline(deadline)
                status, data = transport(path, method, None, token, deadline=deadline)
                if path == BAO_READ:
                    if 200 <= status < 300:
                        values = data.get("data", {}).get("data") if isinstance(data, dict) and isinstance(data.get("data"),dict) else None
                        keys = {"private_key_pem", "certificate_pem", "certificate_thumbprint", "generation"}
                        need(isinstance(values, dict) and keys.issubset(values)
                             and all(isinstance(values[k],str) and 0 < len(values[k]) <= 32768 for k in keys),
                             "BAO_RELAY_FIXED_SECRET_FIELDS")
                        data = {"data": {"data": {key: values[key] for key in keys}}}
                        success = True
                elif 200 <= status < 300:
                    token = None
                    data = None
            _bao_deadline(deadline)
            verify_peer()
            _bao_relay_send(peer, deadline, {"status": status, "data": data if 200 <= status < 300 else None})
            if path == BAO_LOGIN and not 200 <= status < 300:
                break
        need(success and token is None, "BAO_RELAY_NOT_VERIFIED")
    finally:
        # Even a peer loss, timeout, malformed read or changed ownership cannot
        # prevent attempting to revoke this exact one-session token. Never read
        # another resource or retry login on this path. Failure blocks success.
        if token is not None:
            status, _ = transport(BAO_REVOKE, "POST", None, token, deadline=time.monotonic()+5)
            need(200 <= status < 300, "BAO_RELAY_REVOCATION_UNVERIFIED")


def _bao_socket_identity(path):
    import stat
    meta = path.lstat()
    need(stat.S_ISSOCK(meta.st_mode) and meta.st_uid == meta.st_gid == 1000
         and stat.S_IMODE(meta.st_mode) == 0o600 and meta.st_nlink == 1
         and path.parent.resolve(strict=True) == path.parent, "BAO_RELAY_SOCKET_CUSTODY")
    return (meta.st_dev, meta.st_ino, meta.st_uid, meta.st_gid)


def _bao_pid_identity(pid):
    """Independently observe the lifetime, namespace and cgroup of a host PID."""
    need(type(pid) is int and pid > 1, "BAO_RELAY_PID")
    root = Path("/proc") / str(pid)
    status = (root / "status").read_text()
    rows = {line.split(":", 1)[0]: line.split(":", 1)[1].split() for line in status.splitlines() if ":" in line}
    raw = (root / "stat").read_text()
    tail = raw[raw.rfind(")") + 2:].split()
    ns = tuple((info.st_dev, info.st_ino) for info in ((root / "ns/pid").stat(), (root / "ns/mnt").stat(),
             (root / "ns/net").stat(), (root / "ns/user").stat()))
    cgroup = (root / "cgroup").read_bytes()
    need(0 < len(cgroup) <= 8192 and rows.get("Uid") == ["1000"] * 4
         and rows.get("Gid") == ["1000"] * 4 and rows.get("NSpid")
         and all(x.isdecimal() for x in rows["NSpid"]), "BAO_RELAY_ACTUAL_PROCESS")
    return (tail[19], ns, cgroup, tuple(map(int, rows["NSpid"])))


def _bao_pidfd_matches(fd, pid):
    raw = (Path("/proc/self/fdinfo") / str(fd)).read_text()
    values = [line.split()[1:] for line in raw.splitlines() if line.startswith("Pid:")]
    return values == [[str(pid)]]


def _bao_relay_credentials(host):
    import hmac
    host.install.root_dir(BAO_LIFECYCLE_SOURCE)
    credentials = {}
    for key in ("role_id", "secret_id"):
        # Same exact root-owned lifecycle AppRole, not a merely UID1000-owned
        # projection that could select another role. Never log either value.
        source = host.install.read(BAO_LIFECYCLE_SOURCE / key.replace("_","-"), 0, 0o600, maximum=4096)
        raw = host.install.read(GRAPH_PROJECTION / key, 1000, 0o600, maximum=4096)
        need(hmac.compare_digest(source, raw), "BAO_RELAY_APPROLE_PROJECTION_CHANGED")
        try:
            value = raw.decode("ascii").strip()
        except UnicodeError:
            raise PermissionError("BAO_RELAY_APPROLE_ENCODING") from None
        need(_bao_relay_token(value), "BAO_RELAY_APPROLE_BOUND")
        credentials[key] = value
    return credentials


def _run_claim_bao_relay(host, plan, reference, process, identity, deadline):
    import os, select, socket, struct
    path = BAO_RELAY_SOCKET
    socket_id = _bao_socket_identity(path)
    def current_init():
        row = process._owned_id(identity, verify_binding=True, return_row=True)
        state = row.get("State", {})
        need(state.get("Running") is True and type(state.get("Pid")) is int, "BAO_RELAY_RUNNING_INIT")
        return state["Pid"]
    init = current_init()
    init_fd = os.pidfd_open(init)
    try:
        init_identity = _bao_pid_identity(init)
        need(_bao_pidfd_matches(init_fd, init) and init_identity[3][-1] == 1 and len(init_identity[3]) >= 2, "BAO_RELAY_ACTUAL_CONTAINER_INIT")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            _bao_relay_timeout(peer, deadline)
            try:
                peer.connect(str(path))
            except ConnectionRefusedError:
                # No accepted connection or credential effect yet; exact same
                # socket/init may still be between bind and listen.
                need(_bao_socket_identity(path) == socket_id and current_init() == init,
                     "BAO_RELAY_SOCKET_CHANGED_BEFORE_CONNECT")
                return False
            pid, uid, gid = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                                struct.calcsize("3i")))
            need(pid != init and uid == gid == 1000, "BAO_RELAY_ACTUAL_PEER")
            # Obtain the kernel-retained peer PID file descriptor directly
            # from this connected socket, not by reopening a reusable PID.
            peer_fd = peer.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", BAO_SO_PEERPIDFD))
            need(type(peer_fd) is int and peer_fd >= 0, "BAO_RELAY_PEER_PIDFD")
            try:
                need(_bao_pidfd_matches(peer_fd, pid), "BAO_RELAY_PEER_PIDFD")
                peer_identity = _bao_pid_identity(pid)
                need(peer_identity[1:3] == init_identity[1:3]
                     and len(peer_identity[3]) == len(init_identity[3]) and peer_identity[3][-1] > 1,
                     "BAO_RELAY_PEER_OUTSIDE_CLAIM")
                def verify_peer():
                    host.verify_intent(plan, reference)
                    need(not select.select([init_fd, peer_fd], [], [], 0)[0]
                         and current_init() == init and _bao_pidfd_matches(init_fd, init)
                         and _bao_pidfd_matches(peer_fd, pid) and _bao_pid_identity(init) == init_identity
                         and _bao_pid_identity(pid) == peer_identity and _bao_socket_identity(path) == socket_id,
                         "BAO_RELAY_PEER_OR_SOCKET_CHANGED")
                verify_peer()
                credentials = _bao_relay_credentials(host)
                _bao_relay_session(peer, deadline, plan.manifest["pilot_config_sha256"], credentials, verify_peer)
                return True
            finally:
                os.close(peer_fd)
    finally:
        os.close(init_fd)


# Closed, non-secret diagnostic vocabulary. This is observational only: no
# exception messages, Docker output, provider HTTP body, credential, token,
# PID, host path or peer identity is copied into the retained child receipt.
_LAUNCH_PHASES = frozenset({"intent", "foreground_start", "container_list",
    "container_binding", "relay_socket", "relay_exchange", "relay_wait",
    "route_probe", "foreground_result", "recovery"})
_LAUNCH_NATIVE_CODES = frozenset({
    "ORIGINAL_PILOT_INTENT", "REVIEWED_ENGINE_REQUIRED", "ENGINE_PROBE_TIMEOUT",
    "CONTAINER_LIST_READBACK", "EXACT_CONTAINER_ID", "CONTAINER_INSPECT_READBACK",
    "EXACT_CONTAINER_INSPECT", "FOREIGN_CONTAINER_NOT_TOUCHED",
    "EXACT_CONTAINER_NETWORK", "EXACT_MICROSOFT_HOST_READBACK",
    "EXACT_CONTAINER_PUBLISHED_BINDING", "CONTAINER_ALREADY_PRESENT",
    "FOREGROUND_TIMEOUT_REQUIRED", "FINITE_WINDOW", "PUBLIC_METADATA_BOUND",
    "EXACT_CLEANUP", "EXACT_REMOVAL_FAILED", "PILOT_CONTAINER_REMAINS", "PILOT_NOT_CLEANED_UP",
    "FOREIGN_BAO_RELAY_SOCKET", "BAO_RELAY_STARTUP_EXPIRED",
    "BAO_RELAY_SOCKET_CUSTODY", "BAO_RELAY_PID", "BAO_RELAY_ACTUAL_PROCESS",
    "BAO_RELAY_RUNNING_INIT", "BAO_RELAY_ACTUAL_CONTAINER_INIT",
    "BAO_RELAY_SOCKET_CHANGED_BEFORE_CONNECT", "BAO_RELAY_ACTUAL_PEER",
    "BAO_RELAY_PEER_PIDFD", "BAO_RELAY_PEER_OUTSIDE_CLAIM",
    "BAO_RELAY_PEER_OR_SOCKET_CHANGED", "BAO_RELAY_APPROLE_PROJECTION_CHANGED",
    "BAO_RELAY_APPROLE_ENCODING", "BAO_RELAY_APPROLE_BOUND",
    "BAO_RELAY_EXPIRED", "BAO_RELAY_DISCONNECTED", "BAO_RELAY_FRAME_BOUND",
    "BAO_RELAY_DUPLICATE_FIELD", "BAO_RELAY_INVALID_JSON",
    "BAO_RELAY_FIXED_REQUEST", "BAO_RELAY_FIXED_LOGIN", "BAO_RELAY_FIXED_TOKEN",
    "BAO_RELAY_HTTP_HEADER_OR_BODY_BOUND", "BAO_RELAY_HTTP_MODE",
    "BAO_RELAY_HTTP_BOUND", "BAO_RELAY_LOCAL_HTTP_FAILED", "BAO_RELAY_SEQUENCE",
    "BAO_RELAY_EXACT_APPROLE", "BAO_RELAY_LOGIN_RESPONSE",
    "BAO_RELAY_EXACT_TOKEN", "BAO_RELAY_FIXED_SECRET_FIELDS",
    "BAO_RELAY_NOT_VERIFIED", "BAO_RELAY_REVOCATION_UNVERIFIED",
})
_LAUNCH_GENERIC_CODES = frozenset({"TIMEOUT", "PERMISSION_DENIED", "OS_ERROR",
    "INVALID_VALUE", "UNCLASSIFIED_ERROR", "PROCESS_EXIT_NOT_VERIFIED",
    "RELAY_NOT_COMPLETED", "ROUTE_NOT_VERIFIED", "RETAINED_FAILURE_UNKNOWN"})


def _launch_error_code(exc):
    import subprocess
    # Never stringify or interpolate an exception: raw args may contain
    # secrets from a lower layer. Only exact, fixed known codes can survive.
    if isinstance(exc, PermissionError) and len(exc.args) == 1 and type(exc.args[0]) is str:
        code = exc.args[0].removeprefix("ISOLATED_NATIVE_LAUNCH_")
        if code in _LAUNCH_NATIVE_CODES:
            return code
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
        return "TIMEOUT"
    if isinstance(exc, PermissionError):
        return "PERMISSION_DENIED"
    if isinstance(exc, OSError):
        return "OS_ERROR"
    if isinstance(exc, ValueError):
        return "INVALID_VALUE"
    return "UNCLASSIFIED_ERROR"


def _launch_diagnostic(phase, code, *, elapsed_ms, result=None):
    # Bounded scalar output only. Unknown process status (including after a
    # forced cleanup) is null, not a fabricated application exit code.
    if (type(phase) is not str or type(code) is not str or phase not in _LAUNCH_PHASES
            or code not in _LAUNCH_NATIVE_CODES | _LAUNCH_GENERIC_CODES):
        phase, code = "recovery", "RETAINED_FAILURE_UNKNOWN"
    code_value = result.get("process_exit_code") if type(result) is dict else None
    expiry = result.get("host_expiry") if type(result) is dict else None
    return dict(phase=phase, code=code,
        elapsed_ms=min(max(elapsed_ms, 0), 3_700_000) if type(elapsed_ms) is int else None,
        process_exit_code=code_value if type(code_value) is int and -255 <= code_value <= 255 else None,
        host_expiry=expiry if type(expiry) is bool else None)


class RootPartnerHost:
    """Fixed trusted host. No request-provided commands, paths or callables.

    Provisioning is a separate prerequisite: this consumer never mounts a
    production credential, changes a shared unit, creates a network, opens a
    relay or grants access on the strength of an unreviewed input file.
    """
    def __init__(self, pins):
        from tools import owner_objective_current_install as install
        from tools import owner_objective_current_install_plan as p
        from tools import owner_objective_maintenance_anchor as anchor
        self.pins, self.install, self.p, self.anchor = pins, install, p, anchor
        self._plan = None
        self._engine_pin = None
        self._launch_failure = None

    def _docker_rows(self, *args):
        # Fixed argv selected by the methods below, not request material.
        result = _engine_call(self._engine_pin, ENGINE_PREFIX + args, 15)
        need(result.returncode == 0 and len(result.stdout) <= 262144, "HOST_DOCKER_READBACK")
        rows = json.loads(result.stdout)
        need(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict,
             "HOST_DOCKER_EXACT_ROW")
        return rows[0]

    def protected_material(self):
        return (self.install.read(self.p.OWNER_POLICY, 0, 0o444),
                self.install.read(self.p.CONFIG, 0, 0o600))

    def _image(self, launch, acceptance, source):
        # An accepted immutable image carries the reviewed source and timeout
        # binary fingerprint. Do not spin up a second probe container.
        need(type(acceptance) is dict and set(acceptance) == {
             "source_sha", "image", "timeout_path", "timeout_sha256"}
             and acceptance["source_sha"] == source
             and acceptance["image"] == launch["image"]
             and acceptance["timeout_path"] == "/usr/bin/timeout"
             and re.fullmatch(r"[0-9a-f]{64}", acceptance["timeout_sha256"]),
             "EXACT_IMAGE_ACCEPTANCE_REQUIRED")
        row = self._docker_rows("image", "inspect", launch["image"])
        labels = row.get("Config", {}).get("Labels") or {}
        need(row.get("Id") == launch["image"]
             and labels.get("com.aot.jason.release_sha") == source
             and labels.get("com.teamaot.jason.timeout_sha256") == acceptance["timeout_sha256"],
             "REVIEWED_IMAGE_AND_TIMEOUT_PROVENANCE")
        # Exact reviewed image provenance plus the fixed entrypoint; the
        # actual supervised process must also prove startup and route.
        for value in row.get("Config", {}).get("Env") or []:
            key, _, secret = value.partition("=")
            need(not (secret and re.search(
                r"(?:PASSWORD|SECRET|TOKEN|API_KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL)", key, re.I)),
                "NO_AMBIENT_IMAGE_CREDENTIAL")

    def _metadata_custody(self):
        import os, stat
        self.install.root_dir(ROOT_CONFIG)
        for directory in (STATE_ROOT, STATE_ROOT / "authority", GRAPH_PROJECTION):
            meta = directory.lstat()
            need(directory.resolve(strict=True) == directory and not directory.is_symlink()
                 and stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 1000
                 and stat.S_IMODE(meta.st_mode) == 0o700, "ISOLATED_RUNTIME_DIRECTORY_CUSTODY")
        self.install.root_dir(GRAPH_PROJECTION.parent)
        # Validate the files consumed by the runtime, not the separately named
        # credential lifecycle artifacts. The bind mount does not rename files.
        need(check(GRAPH_PROJECTION)["ready"], "GRAPH_PROJECTION_ABSENT")
        for name in ("role_id", "secret_id"):
            meta = (GRAPH_PROJECTION / name).lstat()
            need(meta.st_uid == meta.st_gid == 1000 and meta.st_nlink == 1
                 and stat.S_IMODE(meta.st_mode) == 0o600,
                 "GRAPH_PROJECTION_EFFECTIVE_CONTAINER_CUSTODY")
        need(not any(os.path.lexists(str(BOUNDARY_DB) + suffix)
                 for suffix in ("-wal", "-shm", "-journal")), "ISOLATED_BOUNDARY_NOT_QUIESCENT")

    def _boundary(self, config):
        import sqlite3
        raw = self.install.read(BOUNDARY_DB, 1000, 0o600, maximum=16_000_000)
        with sqlite3.connect(BOUNDARY_DB.as_uri() + "?mode=ro&immutable=1", uri=True,
                             timeout=2) as db:
            rows = db.execute(
                "SELECT external_tenant_id, application_id, profile, status "
                "FROM client_boundaries WHERE client_id=? AND provider=? AND offboarded_at IS NULL",
                (config["account"], "microsoft_graph_group_read")).fetchall()
        need(rows == [(config["home"], config["application"], "group-read", "validated")]
             and self.install.read(BOUNDARY_DB, 1000, 0o600, maximum=16_000_000) == raw,
             "ISOLATED_BOUNDARY_READBACK")
        return digest(raw)

    def _unit(self):
        paths = self.install.systemctl("show", self.p.UNITS[0], "-p", "ReadWritePaths",
                                       "--value").decode().split()
        # The fixed native host only reads the pilot's Root-custodied inputs.
        # Docker independently mounts the exact credential/config inputs RO and
        # mounts only the isolated state directory RW for the non-root process.
        # Its own durable intent/result writes are to the existing Root ledger.
        # Requiring a direct host RW path over the entire pilot root (including
        # the private key) would enlarge the executor's authority unnecessarily.
        from posixpath import normpath
        need(bool(paths) and all(x.startswith("/") and x == normpath(x)
             for x in paths), "EXACT_EXECUTOR_CANONICAL_PATHS")
        writable = {Path(x).resolve() for x in paths}
        isolated = RUNTIME_ROOT.resolve()
        need(all(x != isolated and x not in isolated.parents
                 and isolated not in x.parents for x in writable),
             "ISOLATED_INPUTS_MUST_REMAIN_HOST_READ_ONLY")
        production = Path("/opt/jason").resolve()
        need(all(x != production and x not in production.parents
                 and production not in x.parents for x in writable),
             "NO_PRODUCTION_TREE_EXECUTOR_WRITE_PATH")
        # AF_UNIX connection needs no writable mount. Never widen the fixed
        # executor to give it write access to daemon state or configuration.
        for private in (ENGINE_HOME, ENGINE_SOCKET.parent, ENGINE_NETWORK):
            need(all(x != private and x not in private.parents and private not in x.parents
                     for x in writable), "ENGINE_MUST_REMAIN_HOST_READ_ONLY")
        ledger = self.p.LEDGER.resolve()
        need(any(x == ledger or x in ledger.parents for x in writable), "EXISTING_LEDGER_REQUIRED")
        need(self.install.systemctl("show", self.p.UNITS[0], "-p", "ProtectSystem",
             "--value").strip() == b"strict" and self.install.systemctl("show",
             self.p.UNITS[0], "-p", "ProtectHome", "--value").strip() == b"read-only"
             and self.install.systemctl("show", self.p.UNITS[0], "-p", "NoNewPrivileges",
             "--value").strip() == b"yes", "EXISTING_ROOT_EXECUTOR_PROTECTION")

    def _probe(self, origin, suffix, *, host=None):
        from secrets import token_hex
        from urllib.request import build_opener, HTTPRedirectHandler, Request, ProxyHandler
        from urllib.error import HTTPError, URLError
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        # The unique, uncached observation is proof of process identity only,
        # never authorization, a token, or provider data.
        def marker(headers):
            values = headers.get_all("X-Jason-Isolated-Instance") or []
            return values[0] if len(values) == 1 and re.fullmatch(r"[0-9a-f]{64}", values[0]) else None
        headers = {"Cache-Control":"no-cache, no-store", "Pragma":"no-cache"}
        if host is not None:
            headers["Host"] = host
        opener = build_opener(ProxyHandler({}), NoRedirect())
        try:
            with opener.open(Request(origin + suffix + "?jason_probe=" + token_hex(16),
                    headers=headers), timeout=4) as response:
                raw = response.read(8193)
                need(len(raw) <= 8192, "PUBLIC_METADATA_BOUND")
                return response.status, raw, marker(response.headers)
        except HTTPError as exc:
            return exc.code, b"", marker(exc.headers)
        except (URLError, OSError, TimeoutError):
            return 0, b"", None

    def _public(self, suffix):
        return self._probe(PILOT_ORIGIN, suffix)

    def _local(self, manifest, suffix):
        # The claim-owned Docker container inspection independently verifies
        # this exact private published port.
        origin = f"http://{manifest['host_bind']}:{manifest['host_port']}"
        return self._probe(origin, suffix, host=urlsplit(PILOT_ORIGIN).hostname)

    def observe_route(self, manifest):
        metadata = "/.well-known/oauth-protected-resource"
        ps, public, pm = self._public(metadata)
        ls, local, lm = self._local(manifest, metadata)
        if ps != 200 or ls != 200 or not pm or pm != lm:
            return False
        try:
            row = json.loads(public)
            direct = json.loads(local)
        except ValueError:
            return False
        if not (isinstance(row,dict) and row == direct
            and row.get("resource") == manifest["environment"]["JASON_MCP_RESOURCE_URL"]
            and row.get("authorization_servers") == [manifest["environment"]["JASON_MCP_OAUTH_ISSUER_URL"]]
            and row.get("scopes_supported") == [manifest["environment"]["JASON_MCP_OAUTH_REQUEST_SCOPE"]]):
            return False
        pa, _, pam = self._public("/mcp")
        la, _, lam = self._local(manifest, "/mcp")
        return pa == la == 401 and pm == pam == lam

    def inspect(self, candidate, reviewed, rollback, *, clock=None):
        import os
        admission(self.pins)
        need(candidate == self.pins.get("source_sha") and candidate != rollback,
             "ACTIVE_ADMITTED_SOURCE_ONLY")
        self.anchor.verify_review_source(self.p, candidate, reviewed)
        self.install.git("merge-base", "--is-ancestor", rollback, candidate)
        policy, native = self.protected_material()
        self._metadata_custody()
        config_raw = self.install.read(PILOT_CONFIG, 0, 0o444, maximum=8192)
        owner_raw = self.install.read(PILOT_OWNER, 0, 0o444, maximum=4096)
        need(owner_raw == policy, "ISOLATED_OWNER_POLICY_EXACT")
        config = json.loads(config_raw)
        review = json.loads(self.install.read(HOST_REVIEW, 0, 0o400, maximum=32768))
        need(type(review) is dict and set(review) == {
            "schema_version", "origin", "approved_clients", "launch", "network_sha256",
            "image_acceptance", "relay_readback"} and review["schema_version"] == "1.0"
            and review["origin"] == PILOT_ORIGIN and config.get("origin") == PILOT_ORIGIN
            and config.get("credential_profile") == "isolated-preproduction"
            and config.get("home") == owner.owner_from(policy).tenant, "EXACT_ROOT_PILOT_CONFIG")
        launch = review["launch"]
        if launch.get("openbao_transport") == BAO_RELAY_PROFILE:
            need(not os.path.lexists(BAO_RELAY_SOCKET), "UNKNOWN_ISOLATED_BAO_SOCKET")
            _bao_relay_credentials(self)
        now = (clock or (lambda:datetime.now(timezone.utc)))()
        # Independently obtain this record from the actual relay. A configured
        # destination or anonymous 503 alone is not effective-route evidence.
        verify_relay_readback(review["relay_readback"], launch, now)
        need(launch["runtime_config_sha256"] == reviewed_config_fingerprint(config_raw, owner_raw, review)
             and launch["identity_boundary_sha256"] == self._boundary(config),
             "ACTUAL_CONFIG_AND_BOUNDARY_PINS")
        _engine_window(config["end"])
        self._engine_pin = launch.get("engine_sha256")
        self._image(launch, review["image_acceptance"], candidate)
        need(network_fingerprint(self._docker_rows("network", "inspect", NETWORK))
             == review["network_sha256"], "REVIEWED_NETWORK_READBACK")
        self._unit()
        need(self._public("/mcp")[0] == 503, "EXACT_FAIL_CLOSED_TLS_ROUTE_REQUIRED")
        cfg = {k:v for k,v in config.items() if k not in ("origin", "credential_profile")}
        scope = prepare_scope(origin=PILOT_ORIGIN, reviewed_origin=review["origin"],
            excluded_origins=["https://mcp-jason.teamaot.com"], config=cfg,
            reviewed_clients=review["approved_clients"], graph_credentials=GRAPH_PROJECTION,
            now=now, lifecycle_artifacts=False)
        need(scope["pilot_config"] == config, "EXACT_RENDERED_CONFIG")
        plan = build_plan(source_sha=candidate, reviewed_sha=reviewed, rollback_sha=rollback,
            owner_policy=policy, native_config=native, scope=scope, launch=launch,
            reviewed_launch=review["launch"], now=now)
        need(not self._intent_exists(plan) and not self._ids(plan), "PILOT_ALREADY_PRESENT_OR_RETAINED")
        self._plan = plan
        return plan

    def _ids(self, plan):
        need(plan.manifest.get("container")==CONTAINER,"EXACT_CONTAINER")
        result = _engine_call(plan.manifest.get("engine_sha256"), ENGINE_PREFIX + (
            "container", "ls", "--all", "--no-trunc", "--filter",
            "name=^/"+CONTAINER+"$", "--format", "{{.ID}}"), 15)
        need(result.returncode==0 and len(result.stdout)<=256,"CONTAINER_LIST_READBACK")
        ids=result.stdout.decode("ascii").split()
        need(len(ids)<=1 and all(re.fullmatch(r"[0-9a-f]{64}",x) for x in ids),"EXACT_CONTAINER_ID")
        return ids

    def _path(self, plan, part):
        need(part in ("intent", "result", "diagnostic") and re.fullmatch(r"[0-9a-f]{64}", plan.digest),
             "EXACT_PILOT_LEDGER")
        return self.p.LEDGER / (plan.digest + ".partner-" + part + ".json")

    def _intent_exists(self, plan):
        import os
        return os.path.lexists(self._path(plan,"intent"))

    def mutation_boundary(self):
        active, _ = self.anchor.verify_anchor()
        admission(active)
        need(active == self.pins and self.anchor.state_is_own_executor(self.p)
             and not self.anchor.RECOVERY_ONLY, "FIXED_ADMITTED_ROOT_EXECUTOR")

    def lock(self):
        from contextlib import contextmanager
        @contextmanager
        def held():
            # Existing anchor exclusive lock is already held by the fixed
            # main process in handle_handoff; never create a second queue.
            self.mutation_boundary()
            yield
        return held()

    def verify_exact_before(self, plan, reference):
        owner.reference_fields(reference)
        self.mutation_boundary()
        return self.inspect(plan.source_sha, plan.reviewed_sha, plan.rollback_sha) == plan

    def _record(self, plan, part, row):
        self.mutation_boundary()
        import os
        path = self._path(plan, part)
        raw = canonical(row)
        if os.path.lexists(path):
            need(self.install.read(path,0,0o400,maximum=262144)==raw, "IMMUTABLE_PILOT_LEDGER")
        else:
            self.install.write_root(path,None,raw,0o400)

    def retain_intent(self, plan, reference):
        need(not self._intent_exists(plan), "PILOT_RELAUNCH_FORBIDDEN")
        self._record(plan,"intent",dict(scope_sha256=plan.digest, reference=reference))

    def verify_intent(self, plan, reference):
        need(json.loads(self.install.read(self._path(plan,"intent"),0,0o400))
             ==dict(scope_sha256=plan.digest,reference=reference), "ORIGINAL_PILOT_INTENT")

    def run_lease(self, plan, reference, process, now):
        import os, stat, time
        from concurrent.futures import ThreadPoolExecutor
        started = time.monotonic()
        phase = "intent"
        self._launch_failure = None
        def failure(code, result=None):
            self._launch_failure = _launch_diagnostic(phase, code,
                elapsed_ms=int((time.monotonic() - started) * 1000), result=result)
        try:
            self.verify_intent(plan,reference)
            observed = None
            relay_required = plan.manifest.get("openbao_transport") == BAO_RELAY_PROFILE
            relay_done = not relay_required
            relay_deadline = time.monotonic() + min(90, remaining_seconds(plan, max(now, datetime.now(timezone.utc)))) if relay_required else None
            phase = "foreground_start"
            with ThreadPoolExecutor(max_workers=1) as worker:
                task = worker.submit(process.run, now)
                try:
                    while not task.done():
                        phase = "container_list"
                        ids = process._ids()
                        if ids:
                            phase = "container_binding"
                            actual = process._owned_id(ids[0], verify_binding=True)
                            if not relay_done:
                                phase = "relay_socket"
                                need(time.monotonic() < relay_deadline, "BAO_RELAY_STARTUP_EXPIRED")
                                if os.path.lexists(BAO_RELAY_SOCKET):
                                    meta = BAO_RELAY_SOCKET.lstat()
                                    need(stat.S_ISSOCK(meta.st_mode) and meta.st_uid == meta.st_gid == 1000,
                                         "FOREIGN_BAO_RELAY_SOCKET")
                                    if stat.S_IMODE(meta.st_mode) == 0o600:
                                        phase = "relay_exchange"
                                        relay_done = _run_claim_bao_relay(self, plan, reference, process, actual, relay_deadline)
                            if relay_done and observed is None:
                                phase = "route_probe"
                                if self.observe_route(plan.manifest):
                                    observed = actual
                        if not relay_done:
                            phase = "relay_wait"
                            need(time.monotonic() < relay_deadline, "BAO_RELAY_STARTUP_EXPIRED")
                        time.sleep(1)
                except BaseException as exc:
                    # Capture pre-cleanup evidence, not a forced-kill exit
                    # caused by our own compensation. Never wait for or retry
                    # a foreground process just to collect diagnostics.
                    known = None
                    if task.done():
                        try:
                            known = task.result()
                        except BaseException:
                            pass
                    failure(_launch_error_code(exc), known)
                    # Existing exact claim cleanup also ends the foreground
                    # process. The host timeout remains.
                    process.cleanup()
                    raise
                phase = "foreground_result"
                result = task.result()
            if not (result.get("host_expiry") is True or result.get("process_exit_code") in (0,124)):
                failure("PROCESS_EXIT_NOT_VERIFIED", result)
            elif observed is None:
                failure("RELAY_NOT_COMPLETED" if not relay_done else "ROUTE_NOT_VERIFIED", result)
            return dict(result, observed_id=observed or "", route_verified=observed is not None)
        except BaseException as exc:
            if self._launch_failure is None:
                failure(_launch_error_code(exc))
            raise

    def retain_terminal(self, plan, reference, result):
        self.verify_intent(plan, reference)
        need(not self._ids(plan), "PILOT_NOT_CLEANED_UP")
        ok = (type(result) is dict and result.get("route_verified") is True
              and re.fullmatch(r"[0-9a-f]{64}",result.get("observed_id",""))
              and (result.get("host_expiry") is True or result.get("process_exit_code") in (0,124)))
        self._record(plan,"result",dict(scope_sha256=plan.digest, reference=reference,
            status="launch_verified" if ok else "launch_rollback_verified",
            observed_id=result["observed_id"] if ok else None))
        if not ok:
            self.retain_failure_diagnostic(plan, reference, result, terminal_verified=True)

    def retain_failure_diagnostic(self, plan, reference, result, *, terminal_verified, cleanup_error=None):
        # Preserve historical terminal-result bytes and verification contract
        # verbatim. The child receipt is advisory, including when cleanup
        # could not be confirmed: it must never become a terminal or replay
        # proof. An immutable unverified receipt remains historical if a
        # later exact recovery independently verifies rollback.
        try:
            self.verify_intent(plan, reference)
            failure = getattr(self, "_launch_failure", None)
            if type(failure) is dict:
                diagnostic = _launch_diagnostic(failure.get("phase"), failure.get("code"),
                    elapsed_ms=failure.get("elapsed_ms"), result=failure)
            else:
                diagnostic = _launch_diagnostic("recovery", "RETAINED_FAILURE_UNKNOWN",
                    elapsed_ms=None, result=result)
            self._record(plan,"diagnostic",dict(scope_sha256=plan.digest, reference=reference,
                status="launch_failure_diagnostic", terminal_verified=terminal_verified is True,
                cleanup_error_code=_launch_error_code(cleanup_error) if cleanup_error is not None else None,
                **diagnostic))
        except Exception:
            # Failure to record advisory evidence cannot invalidate an
            # exact terminal rollback or authorize another launch.
            pass

    def terminal(self, plan, reference):
        self.verify_intent(plan,reference)
        raw=self.install.read(self._path(plan,"result"),0,0o400)
        row=json.loads(raw)
        need(row.get("scope_sha256")==plan.digest and row.get("reference")==reference
            and row.get("status") in ("launch_verified","launch_rollback_verified")
            and not self._ids(plan),"ORIGINAL_PILOT_TERMINAL_READBACK")
        return row, digest(raw)

    def native_launch_readback(self, plan, reference):
        row,_ = self.terminal(plan,reference)
        need(row["status"]=="launch_verified" and re.fullmatch(r"[0-9a-f]{64}",row.get("observed_id","")),
             "LIVE_ROUTE_AND_CLEANUP_REQUIRED")
        return owner.native_receipt(plan, reference)


def review_partner(pins,candidate,reviewed,rollback):
    host=RootPartnerHost(pins)
    plan=host.inspect(candidate,reviewed,rollback)
    reviewed_profile=profile(plan)
    return dict(scope=plan.scope(),profile=reviewed_profile.material(),
                profile_sha256=reviewed_profile.sha256)


def exact_before_scope(pins,scope):
    host=RootPartnerHost(pins)
    try:
        plan=host.inspect(scope["source_sha"],scope["reviewed_sha"],scope["rollback_sha"])
        return plan.scope() == scope
    except (PermissionError,ValueError,OSError,KeyError):
        return False


def dispatch_partner_handoff(pins,body):
    """Use only the existing independently verified original Teams claim."""
    import os
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_current_install_plan as p
    from tools import owner_objective_current_install as install
    admission(pins)
    need(set(body)=={"scope_sha256","reference"}
         and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]), "EXACT_PILOT_HANDOFF")
    reference=owner.reference_fields(body["reference"])
    cfg,store,ports=anchor.context(p,pins)
    offer=store.reviewed_offer(COMPONENT)
    need(offer is not None and digest(canonical(offer["scope"]))==body["scope_sha256"],
         "ORIGINAL_REVIEWED_PILOT_OFFER")
    host=RootPartnerHost(pins)
    plan=plan_from_reviewed_scope(offer["scope"],*host.protected_material())
    reviewed_profile=profile(plan)
    need(offer["profile"]==reviewed_profile.material()
         and offer["profile_sha256"]==reviewed_profile.sha256,"EXACT_PILOT_PROFILE")
    ports.update(registered_profiles=(reviewed_profile,),allowed_components=frozenset({COMPONENT}))
    envelope=store._read(store._plan(reference["approval_id"])/"verified-decision.json")["signed_envelope"]
    decision=SignedPartnerLaunchDecision(store=store,approval_id=reference["approval_id"],
        signed_envelope=envelope,verify_ports=ports,clock=lambda:datetime.now(timezone.utc))
    historical,outcome=decision.retained(plan)
    need(historical==reference,"ORIGINAL_PILOT_SIGNED_CLAIM")
    host.mutation_boundary()
    if outcome is None:
        if not host._intent_exists(plan):
            try:
                outcome=execute_finite_launch(plan,pins=pins,decision=decision,host=host)
            except BaseException:
                if not host._intent_exists(plan):
                    raise
                if not os.path.lexists(host._path(plan,"result")):
                    raise
        else:
            # A crash after intent cannot authorize any replay. Clean up only
            # the exact claim-owned container and retain rollback evidence.
            host.verify_intent(plan,reference)
            if not os.path.lexists(host._path(plan,"result")):
                need(ExactDockerLease(plan,reference).cleanup(),"RECOVERY_EXACT_CLEANUP")
                host.retain_terminal(plan,reference,None)
        if outcome is None:
            row,result_hash=host.terminal(plan,reference)
            if row["status"]=="launch_verified":
                outcome=decision.complete(plan,native_readback=lambda r:host.native_launch_readback(plan,r))
            else:
                outcome=store.complete_verified_rollback(approval_id=reference["approval_id"],
                    step_index=0,at=datetime.now(timezone.utc),
                    native_proof=lambda claim:result_hash if claim.get("claim_id")==reference["claim_id"] else None)
    need(outcome["status"] in ("verified","verified_rolled_back","verified_not_started"),
         "PILOT_TERMINAL_RECEIPT")
    need(json.loads(install.read(p.ANCHOR_HANDOFF,0,0o400))==body,"PILOT_HANDOFF_CHANGED")
    host.mutation_boundary()
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
