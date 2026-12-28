"""Exact finite partner-pilot transaction for the existing native Root store.

No CLI, new approval transport, Root bootstrap or ambient provider authority.
The independently pinned native dispatcher must supply the canonical signed
decision and an admitted host implementing the exact preflight/readback ports.
This source is not itself admission and must not be executed from a checkout.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from tools import partner_preprod_provisioning as provisioning
from tools import owner_objective_authority_enrollment as owner
from tools import owner_objective_anchor_successor as successor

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
    rendered = provisioning.prepare_runtime_launch(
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
        "One bounded read-only isolated Graph and Autotask pilot, with exact "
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
         and m["container"] == provisioning.CONTAINER
         and m["network"] == provisioning.NETWORK
         and m["pull"] == "never" and m["user"] == "1000:1000"
         and m["read_only"] is True and m["cap_drop"] == ["ALL"]
         and m["no_new_privileges"] is True and m["restart"] == "no"
         and m["provider_mutations_allowed"] is False
         and m["production_authority"] is False
         and m["entrypoint"] == ["jason-mcp"], "EXACT_MANIFEST_CONTRACT")
    expected_mounts = [
        (provisioning.RUNTIME_ROOT / "runtime-config" / "partner-validation.json",
         provisioning.POLICY_DIR + "/partner-validation.json", True),
        (provisioning.RUNTIME_ROOT / "runtime-config" / "jason-owner-authorization-profile.json",
         provisioning.POLICY_DIR + "/jason-owner-authorization-profile.json", True),
        (provisioning.RUNTIME_ROOT / "runtime-state", "/var/lib/jason", False),
        (provisioning.RUNTIME_ROOT / "runtime-projection" / "microsoft-group-read",
         provisioning.SECRET_ROOT + "/microsoft-group-read", True),
        (provisioning.RUNTIME_ROOT / "runtime-projection" / "autotask-read-only",
         provisioning.SECRET_ROOT + "/autotask-read-only", True),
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
    provisioning._origin(origin)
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
            "--filter", "name=^/" + provisioning.CONTAINER + "$",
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
        need(row.get("Id") == identity and row.get("Name") == "/" + provisioning.CONTAINER
             and row.get("Image") == m["image"] and
             labels.get("com.teamaot.jason.isolated-claim") == self.reference["claim_id"]
             and labels.get("com.teamaot.jason.isolated-scope") == self.plan.digest
             and config.get("NetworkMode") == provisioning.NETWORK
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
