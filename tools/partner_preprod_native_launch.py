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
                  reviewed_clients, graph_credentials, now):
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
    # Graph is the only provider authenticated inside this pilot. Autotask
    # data is read separately through Jason's existing governed RO capability.
    # Never copy, expose, or mount its production credential into this runtime.
    root = Path(graph_credentials)
    require(root.is_absolute() and root == root.resolve(),
            "ISOLATED_CANONICAL_CREDENTIAL_ROOT")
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
        "image, private relay bind, dedicated mounts and expiry. Scope=" + plan.digest,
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
    args = ["/usr/bin/docker", "--host", "unix:///run/docker.sock", "run",
            "--rm", "--init", "--pull=never", "--name", m["container"],
            "--label", "com.teamaot.jason.isolated-claim=" + reference["claim_id"],
            "--label", "com.teamaot.jason.isolated-scope=" + plan.digest,
            "--network", m["network"],
            "--publish", f'{m["host_bind"]}:{m["host_port"]}:{m["container_port"]}',
            "--user", "1000:1000", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,mode=1777"]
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
        try:
            result = process.run(clock())
            need(result["host_expiry"] is True or result["process_exit_code"] in (0, 124),
                 "PILOT_PROCESS_EXIT_NOT_VERIFIED")
        finally:
            # Verify original claim label, image, network and container ID
            # before cleanup; never remove a name-only match.
            need(process.cleanup() is True, "EXACT_CLEANUP")
        return decision.complete(plan, native_readback=lambda r:
                                 host.native_launch_readback(plan, r))


class ExactDockerLease:
    """Concrete fixed Root process port. No CLI or authority of its own.

    Construct and invoke only from the independently admitted native host
    after the original signed decision and exact preflight. Tests inject an
    offline process runner; a checkout must never be executed as Root.
    """
    PREFIX = ("/usr/bin/docker", "--host", "unix:///run/docker.sock")
    ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/root"}

    def __init__(self, plan, reference, *, runner=None):
        import subprocess
        self.plan = plan
        self.reference = owner.reference_fields(reference)
        self.runner = runner or subprocess.run

    def _call(self, argv, timeout, *, quiet=False):
        import subprocess
        output = subprocess.DEVNULL if quiet else subprocess.PIPE
        return self.runner(tuple(argv), stdin=subprocess.DEVNULL,
                           stdout=output, stderr=output,
                           env=dict(self.ENV), cwd="/", shell=False,
                           timeout=timeout, check=False)

    def _ids(self):
        result = self._call(self.PREFIX + ("container", "ls", "--all", "--no-trunc",
            "--filter", "name=^/" + CONTAINER + "$",
            "--format", "{{.ID}}"), 15)
        need(result.returncode == 0 and len(result.stdout) <= 256, "CONTAINER_LIST_READBACK")
        ids = result.stdout.decode("ascii").split()
        need(len(ids) <= 1 and all(re.fullmatch(r"[0-9a-f]{64}", x) for x in ids),
             "EXACT_CONTAINER_ID")
        return ids

    def _owned_id(self, identity):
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
        return identity

    def run(self, now):
        """Run one foreground container with a host timeout and local cutoff."""
        import subprocess
        need(not self._ids(), "CONTAINER_ALREADY_PRESENT")
        argv = fixed_launch_argv(self.plan, self.reference, now)
        try:
            result = self._call(argv, remaining_seconds(self.plan, now), quiet=True)
            return {"process_exit_code": result.returncode, "host_expiry": False}
        except subprocess.TimeoutExpired:
            return {"process_exit_code": None, "host_expiry": True}

    def cleanup(self):
        """Remove only the exact claim-owned immutable container, never by name."""
        ids = self._ids()
        if ids:
            identity = self._owned_id(ids[0])
            result = self._call(self.PREFIX + ("container", "rm", "--force", identity), 20)
            need(result.returncode == 0 or not self._ids(), "EXACT_REMOVAL_FAILED")
        need(not self._ids(), "PILOT_CONTAINER_REMAINS")
        return True
