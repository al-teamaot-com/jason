"""Exact SharePoint Root release transaction within the existing signed controller.

The original, independently selected Root generation owns authority and locks.
This module cannot authorize itself, add an approval store, select commands or
promote a review package. All effects are a finite, fixed set of native steps.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from tools import owner_objective_authority_enrollment as owner

ACTION = "INSTALL-EXACT-SHAREPOINT-READER"
SCHEMA = "sharepoint-reader-native-release-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_sharepoint_release.py"

# Only these names and reverse order can be activated by the signed Root
# transaction. There is no user-supplied command, path, provider or plugin.
STEPS = (
    "root_policy",
    "private_state",
    "isolated_site_control",
    "runtime_reader",
    "grafana_controls",
    "accounting_site",
    "discovery_timer",
)
MANUAL_STEPS = tuple(step for step in STEPS if step not in ("grafana_controls", "discovery_timer"))
PRESERVE_ON_ROLLBACK = frozenset((
    "site_registry",
    "client_boundary_database",
    "audit_history",
    "credential_material",
))
SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA64 = re.compile(r"^[0-9a-f]{64}$")
IMAGE = re.compile(r"^sha256:[0-9a-f]{64}$")


def need(ok, code):
    if not ok:
        raise PermissionError("SHAREPOINT_ROOT_RELEASE_" + code)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode()


def digest(value):
    return sha256(value).hexdigest()


def validate_scope(scope):
    """Require only one precisely typed, non-standing AOT reader action."""
    fields = {
        "schema_version", "action", "scope_schema_id", "component_id",
        "capability_name", "capability_version", "source_sha",
        "rollback_sha", "installation_plan_sha256",
        "candidate_runtime_image", "candidate_sidecar_image",
        "before_sha256", "after_sha256", "exact_site_id", "exact_site_url",
        "root_policy_additions", "discovery_timer", "activation_mode",
        "owner_signed_exact_action_required",
        "root_source_and_image_attestation_required",
        "private_before_images_and_journal_required",
        "native_rollback_required", "timer_enabled_only_after_acceptance",
        "new_sites_disabled_by_default",
        "root_raw_before_image_pinned_independently",
        "provider_financial_writes", "standing_authority",
        "native_release_admitted", "site_approval_applied",
        "production_ready", "production_changes_performed",
    }
    need(type(scope) is dict and set(scope) == fields, "EXACT_SCOPE_KEYS")
    need(scope["schema_version"] == "1.0"
         and scope["action"] == ACTION
         and scope["scope_schema_id"] == SCHEMA
         and scope["component_id"] == COMPONENT
         and (scope["capability_name"], scope["capability_version"]) == CONTRACT,
         "ACTION_CONTRACT")
    need(SHA40.fullmatch(scope["source_sha"] or "")
         and SHA40.fullmatch(scope["rollback_sha"] or "")
         and scope["source_sha"] != scope["rollback_sha"],
         "SOURCE_AND_ROLLBACK_REVISIONS")
    need(all(IMAGE.fullmatch(scope[k] or "") for k in (
         "candidate_runtime_image", "candidate_sidecar_image"))
         and scope["candidate_runtime_image"] != scope["candidate_sidecar_image"],
         "EXACT_COMPONENT_IMAGES")
    need(SHA64.fullmatch(scope["installation_plan_sha256"] or ""),
         "INSTALLATION_PLAN_SHA")
    need(scope["activation_mode"] in ("manual", "scheduled"), "ACTIVATION_MODE")
    scheduled = scope["activation_mode"] == "scheduled"
    hashes = {"runtime", "grafana", "root_policy_canonical"}
    need(set(scope["before_sha256"]) == hashes
         and set(scope["after_sha256"]) == hashes
         and all(SHA64.fullmatch(v or "")
                 for phase in ("before_sha256", "after_sha256")
                 for v in scope[phase].values())
         and all(scope["before_sha256"][k] != scope["after_sha256"][k]
                 for k in hashes - {"grafana"})
         and (scope["before_sha256"]["grafana"] != scope["after_sha256"]["grafana"]) == scheduled,
         "BEFORE_AFTER_FINGERPRINTS")
    need(scope["root_policy_additions"] == {
        "allowed_running_containers": ["jason-sharepoint-site-control"],
        "allowed_system_units": [
            "jason-sharepoint-discovery.service",
            "jason-sharepoint-discovery.timer",
        ] if scheduled else [],
    }, "EXACT_PROTECTED_POLICY_ENTRIES")
    need(scope["discovery_timer"] == ("*-*-* 04:30:00 America/New_York" if scheduled else None)
         and isinstance(scope["exact_site_id"], str)
         and scope["exact_site_id"].startswith("absolnet.sharepoint.com,")
         and scope["exact_site_url"] ==
         "https://absolnet.sharepoint.com/sites/AOTAccountingDocuments",
         "ONE_EXACT_ACCOUNTING_SITE")
    for name in (
        "owner_signed_exact_action_required",
        "root_source_and_image_attestation_required",
        "private_before_images_and_journal_required",
        "native_rollback_required",
        "timer_enabled_only_after_acceptance",
        "new_sites_disabled_by_default",
        "root_raw_before_image_pinned_independently",
    ):
        need(scope[name] is True, "MISSING_REQUIRED_SAFEGUARD")
    for name in (
        "provider_financial_writes", "standing_authority",
        "native_release_admitted", "site_approval_applied",
        "production_ready", "production_changes_performed",
    ):
        need(scope[name] is False, "REVIEW_CANNOT_GRANT_PRODUCTION")
    return scope


def scope_steps(scope):
    return STEPS if validate_scope(scope)["activation_mode"] == "scheduled" else MANUAL_STEPS


@dataclass(frozen=True)
class SignedSharePointPlan:
    """Exact one-use scope and existing Owner policy; no self-authorization."""
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    reviewed_scope: dict

    def scope(self):
        validate_scope(self.reviewed_scope)
        need(self.source_sha == self.reviewed_sha ==
             self.reviewed_scope["source_sha"]
             and self.rollback_sha == self.reviewed_scope["rollback_sha"],
             "EXACT_REVIEWED_SOURCE")
        return {
            "action": ACTION,
            "scope_schema_id": SCHEMA,
            "component_id": COMPONENT,
            "capability_name": CONTRACT[0],
            "capability_version": CONTRACT[1],
            "source_sha": self.source_sha,
            "reviewed_sha": self.reviewed_sha,
            "rollback_sha": self.rollback_sha,
            "owner_policy_sha256": digest(self.owner_policy),
            "native_config_sha256": digest(self.native_config),
            "reviewed_sharepoint_scope": self.reviewed_scope,
            "original_signed_owner_claim_required": True,
            "native_root_admission_required": True,
            "standing_root_authority": False,
            "provider_financial_writes": False,
        }

    @property
    def digest(self):
        return digest(canonical(self.scope()))


def profile(plan):
    """Reuse the existing native Teams approval fingerprint and expiry."""
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    need(type(plan) is SignedSharePointPlan, "EXACT_PLAN_TYPE")
    scope = plan.scope()
    cfg = json.loads(plan.native_config)
    need(cfg.get("production_release_contract_version") == "2.0.0"
         and COMPONENT in cfg.get("operations", [])
         and isinstance(cfg.get("policy_digest"), str)
         and SHA64.fullmatch(cfg["policy_digest"]),
         "INSTALLED_OWNER_NATIVE_REGISTRATION")
    selected_effects = (
        "Grafana controls and 04:30 discovery timer last. "
        if plan.reviewed_scope["activation_mode"] == "scheduled"
        else "One manual discovery; no Grafana changes or scheduled units. "
    )
    args = {
        "component_id": COMPONENT,
        "candidate_sha": plan.source_sha,
        "rollback_sha": plan.rollback_sha,
        "scope_sha256": plan.digest,
        "manifest_sha256": plan.digest,
        "action_id": ACTION,
        "scope_schema_id": SCHEMA,
    }
    return ReviewedNativeProfile(
        COMPONENT,
        cfg["policy_digest"],
        "Install exact AOT SharePoint reader through existing Root",
        "One signed Root action, exact source " + plan.source_sha +
        ", exact scope " + plan.digest + ". Add only one SharePoint "
        "sidecar, reader profile, specified Root policy entries. " + selected_effects +
        "Every new site starts disabled; only AOT Accounting is requested. "
        "Preserve unrelated services and shared financial/authority data. "
        "Reverse only transaction-owned changes after independent readback. "
        "No standing authority, identity change or financial write.",
        "No financial provider writes, site grant by assumption, service restart "
        "outside this exact signed native release, or blanket database restore.",
        ({"capability_name": CONTRACT[0],
          "capability_version": CONTRACT[1], "arguments": args},),
        maximum_lifetime_seconds=900,
    )


class SignedSharePointDecision(owner.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(lambda pins: admission(pins))


def admission(pins):
    """Only the Root-signed successor can add this one source-pinned action."""
    from tools.owner_objective_anchor_successor import admitted_action
    need(isinstance(pins, dict) and IMPLEMENTATION in
         pins.get("files_sha256", {}), "NATIVE_ROOT_MODULE_NOT_PINNED")
    return admitted_action(
        pins, ACTION, SCHEMA, contract=CONTRACT, component_id=COMPONENT)


# The actual protected desired-state bytes are NOT the JSON review package.
# Reuse the existing signed Root desired-state dependency pin writer.
ROOT_SYSTEM_UNITS = (
    "jason-sharepoint-discovery.service",
    "jason-sharepoint-discovery.timer",
)
ROOT_POLICY_CONTAINER = "jason-sharepoint-site-control"
ROOT_SYSTEM_UNIT_PARENT = "/etc/jason-owner-release/sharepoint-control"


def executor_sandbox_admission(readback):
    """Exactly the existing unit's effective systemd protections, read-only.

    Systemd links the two exact source files from the EXISTING Root-owned
    configuration directory. No direct /etc/systemd/system write path, sudo
    bypass, transient runner, or relaxed mount protection is required.
    A later signed release must still verify systemd's real link/readback.
    """
    need(isinstance(readback, str) and 0 < len(readback) <= 8192,
         "ROOT_SANDBOX_READBACK")
    fields = {}
    for line in readback.splitlines():
        key, sep, value = line.partition("=")
        need(sep and key in ("ReadWritePaths", "ProtectSystem",
                            "ProtectHome", "NoNewPrivileges", "User")
             and key not in fields, "ROOT_SANDBOX_PROPERTIES")
        fields[key] = value
    need(set(fields) == {"ReadWritePaths", "ProtectSystem",
                         "ProtectHome", "NoNewPrivileges", "User"},
         "ROOT_SANDBOX_PROPERTIES")
    paths = fields["ReadWritePaths"].split()
    need("/etc/jason-owner-release" in paths
         and paths.count("/etc/jason-owner-release") == 1
         and "/etc/systemd/system" not in paths
         and fields["ProtectSystem"] == "strict"
         and fields["NoNewPrivileges"] == "yes"
         and fields["User"] == "root"
         and fields["ProtectHome"] in ("yes", "read-only", "true"),
         "EXACT_ROOT_CONFIG_AND_SYSTEMD_LINK_SANDBOX_NOT_ADMITTED")
    return True


@dataclass(frozen=True)
class RootPolicyBinding:
    """Two existing Root-protected files, exact before/after and interrupted rollback."""
    desired_before: bytes
    desired_after: bytes
    native_before: bytes
    native_after: bytes

    @classmethod
    def observed(cls, read, *, mode="scheduled"):
        need(mode in ("manual", "scheduled"), "ACTIVATION_MODE")
        from tools import owner_objective_current_install_plan as p
        from tools.owner_objective_root_breaker_timer_release import exact_native_desired_pin_after
        from tools import owner_objective_current_install as install
        desired_before = read(p.HOST_POLICY, 0, 0o600, fixed_read=True)
        native_before = read(p.NATIVE_POLICY, 0, 0o600, fixed_read=True)
        doc = json.loads(desired_before)
        need(isinstance(doc, dict) and doc.get("schema_version") == "1.0",
             "ROOT_POLICY_SCHEMA")
        for key, required in (
            ("allowed_running_containers", (ROOT_POLICY_CONTAINER,)),
            ("allowed_system_units", ROOT_SYSTEM_UNITS if mode == "scheduled" else ()),
        ):
            old = doc.get(key)
            need(isinstance(old, list) and all(isinstance(x, str) for x in old)
                 and len(set(old)) == len(old)
                 and not set(old) & set(required),
                 "ROOT_POLICY_TARGET_ALREADY_PRESENT")
            doc[key] = [*old, *required]
        desired_after = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()
        native_after = exact_native_desired_pin_after(
            native_before, desired_before, desired_after)
        return cls(desired_before, desired_after, native_before, native_after)

    def signed_policy_matches(self, reviewed_scope):
        """Pin actual protected bytes to the pure review projections.

        The pure review uses normalized canonical JSON with one newline, not
        the Root-owned indented policy file's raw SHA. Both must match, and
        raw before/after hashes remain separately bound by the native plan.
        """
        validate_scope(reviewed_scope)
        def review_digest(raw):
            parsed = json.loads(raw)
            review_raw = (json.dumps(parsed, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False) + "\n").encode()
            return digest(review_raw)
        need(review_digest(self.desired_before) ==
             reviewed_scope["before_sha256"]["root_policy_canonical"]
             and review_digest(self.desired_after) ==
             reviewed_scope["after_sha256"]["root_policy_canonical"],
             "PROTECTED_ROOT_BYTES_DO_NOT_MATCH_REVIEWED_SCOPE")
        old, new = json.loads(self.desired_before), json.loads(self.desired_after)
        need(set(old) == set(new)
             and new["allowed_system_units"] == old["allowed_system_units"] +
             reviewed_scope["root_policy_additions"]["allowed_system_units"]
             and new["allowed_running_containers"] == old["allowed_running_containers"] +
             reviewed_scope["root_policy_additions"]["allowed_running_containers"]
             and all(old[key] == new[key] for key in old if key not in (
                 "allowed_system_units", "allowed_running_containers")),
             "PROTECTED_ROOT_POLICY_EXCEEDS_SIGNED_ADDITIONS")
        return True

    def state(self, read):
        from tools import owner_objective_current_install_plan as p
        desired = read(p.HOST_POLICY, 0, 0o600, fixed_read=True)
        native = read(p.NATIVE_POLICY, 0, 0o600, fixed_read=True)
        is_desired = desired == self.desired_after
        is_native = native == self.native_after
        if desired not in (self.desired_before, self.desired_after):
            return "foreign"
        if native not in (self.native_before, self.native_after):
            return "foreign"
        if is_desired and is_native:
            return "installed"
        if not is_desired and not is_native:
            return "original"
        return "partial"

    def apply(self, read, write):
        from tools import owner_objective_current_install_plan as p
        need(self.state(read) == "original", "ROOT_POLICY_NOT_ORIGINAL")
        write(p.HOST_POLICY, self.desired_before, self.desired_after, 0o600)
        write(p.NATIVE_POLICY, self.native_before, self.native_after, 0o600)
        need(self.state(read) == "installed", "ROOT_POLICY_READBACK_MISSING")

    def rollback(self, read, write):
        from tools import owner_objective_current_install_plan as p
        need(self.state(read) in ("original", "partial", "installed"),
             "ROOT_POLICY_FOREIGN_ROLLBACK_DENIED")
        # Existing writer has a compare-and-swap and atomic fsync contract.
        for path, before, after in (
            (p.NATIVE_POLICY, self.native_before, self.native_after),
            (p.HOST_POLICY, self.desired_before, self.desired_after),
        ):
            actual = read(path, 0, 0o600, fixed_read=True)
            if actual == after:
                write(path, after, before, 0o600)
            else:
                need(actual == before, "ROOT_POLICY_FOREIGN_ROLLBACK_DENIED")
        need(self.state(read) == "original",
             "ROOT_POLICY_ORIGINAL_READBACK_MISSING")


SOURCE_READER = "infrastructure/sharepoint-site-control/accounting-reader.json"
SOURCE_COMPOSE = "infrastructure/sharepoint-site-control/compose.release.yaml"
SOURCE_SERVICE = "infrastructure/sharepoint-site-control/jason-sharepoint-discovery.service"
SOURCE_TIMER = "infrastructure/sharepoint-site-control/jason-sharepoint-discovery.timer"


def reviewed_site_control_sources(scope, read_git_blob):
    """Independently inspect the four exact reviewed Git blobs, never exec them.

    The native Root host invokes this only AFTER its protected-Main/CI verifier.
    A plan cannot swap site ID, discovery schedule, systemd unit paths or an
    arbitrary Compose declaration after the signed Owner release is issued.
    """
    validate_scope(scope)
    raw = {}
    for path in (SOURCE_READER, SOURCE_COMPOSE, SOURCE_SERVICE, SOURCE_TIMER):
        value = read_git_blob(path)
        need(type(value) is bytes and 0 < len(value) <= 131072
             and b"\x00" not in value, "EXACT_REVIEW_SOURCE")
        raw[path] = value
    reader = json.loads(raw[SOURCE_READER])
    need(type(reader) is dict
         and set(reader) == {"tenant_id", "application_id", "service_principal_id",
                             "site_id", "site_url", "allowed_hosts",
                             "activation_profile", "client_id", "activation_mode"}
         and reader["activation_mode"] == scope["activation_mode"]
         and reader["site_id"] == scope["exact_site_id"]
         and reader["site_url"] == scope["exact_site_url"]
         and reader["client_id"] == "client-aot-internal"
         and reader["activation_profile"] == "aot-sharepoint-read-v1"
         and isinstance(reader["allowed_hosts"], list)
         and len(reader["allowed_hosts"]) == len(set(reader["allowed_hosts"]))
         and reader["site_id"].split(",", 1)[0] in reader["allowed_hosts"],
         "REVIEWED_AOT_SITE_CONFIG")
    service = raw[SOURCE_SERVICE].decode("utf-8")
    timer = raw[SOURCE_TIMER].decode("utf-8")
    need("WorkingDirectory=/etc/jason-owner-release/sharepoint-control\n" in service
         and "EnvironmentFile=/etc/jason-owner-release/sharepoint-control/site-control.env\n" in service
         and "ExecStart=/usr/bin/docker compose -f compose.release.yaml run --pull never --rm --no-deps sharepoint-site-control python /app/tools/sharepoint_site_access_service.py discover\n" in service
         and "NoNewPrivileges=yes\n" in service
         and "OnCalendar=*-*-* 04:30:00 America/New_York\n" in timer
         and "Unit=jason-sharepoint-discovery.service\n" in timer
         and scope["discovery_timer"] == ("*-*-* 04:30:00 America/New_York"
                                             if scope["activation_mode"] == "scheduled" else None),
         "EXACT_REVIEWED_DISCOVERY_UNITS")
    # Docker Compose resolves the actual YAML and mounts, and the fixed native
    # host independently checks the JSON shape before even staging a plan.
    need(b"jason-sharepoint-site-control" in raw[SOURCE_COMPOSE]
         and b"pull_policy: never" in raw[SOURCE_COMPOSE]
         and b"read_only: true" in raw[SOURCE_COMPOSE],
         "EXACT_REVIEWED_COMPOSE_SHAPE")
    return dict(reader=reader, files_sha256={
        path: digest(value) for path, value in raw.items()
    })


@dataclass(frozen=True)
class DiscoverySystemUnits:
    """Exact, reversible systemd files using the existing atomic Root writer."""
    service: bytes
    timer: bytes

    @classmethod
    def reviewed(cls, files):
        need(type(files) is dict
             and set(files) == {SOURCE_SERVICE, SOURCE_TIMER},
             "EXACT_TWO_DISCOVERY_UNITS")
        service, timer = files[SOURCE_SERVICE], files[SOURCE_TIMER]
        need(type(service) is bytes and type(timer) is bytes
             and 0 < len(service) <= 16384
             and 0 < len(timer) <= 16384,
             "DISCOVERY_UNIT_SOURCE_BOUNDS")
        # Literal reviewed names and schedule; never accept a new command or
        # a wildcard timer from this signed installation action.
        must = (
            b"WorkingDirectory=/etc/jason-owner-release/sharepoint-control",
            b"EnvironmentFile=/etc/jason-owner-release/sharepoint-control/site-control.env",
            b"ExecStart=/usr/bin/docker compose -f compose.release.yaml run --pull never --rm --no-deps sharepoint-site-control python /app/tools/sharepoint_site_access_service.py discover",
            b"NoNewPrivileges=yes",
        )
        need(all(value in service.splitlines() for value in must)
             and b"OnCalendar=*-*-* 04:30:00 America/New_York" in timer.splitlines()
             and b"Unit=jason-sharepoint-discovery.service" in timer.splitlines()
             and b"Persistent=true" in timer.splitlines(),
             "EXACT_REVIEWED_SYSTEMD_UNITS")
        return cls(service, timer)

    def targets(self):
        from pathlib import Path
        base = Path(ROOT_SYSTEM_UNIT_PARENT)
        return ((base / ROOT_SYSTEM_UNITS[0], self.service),
                (base / ROOT_SYSTEM_UNITS[1], self.timer))

    def state(self, exists, read):
        states = []
        for target, payload in self.targets():
            if not exists(target):
                states.append("original")
            else:
                current = read(target, 0, 0o644, fixed_read=True)
                states.append("installed" if current == payload else "foreign")
        if "foreign" in states:
            return "foreign"
        if states == ["installed", "installed"]:
            return "installed"
        if states == ["original", "original"]:
            return "original"
        return "partial"

    def install(self, exists, read, write):
        need(self.state(exists, read) == "original",
             "SYSTEMD_UNITS_NOT_ABSENT")
        for target, payload in self.targets():
            write(target, None, payload, 0o644)
        need(self.state(exists, read) == "installed",
             "SYSTEMD_UNIT_ACTUAL_READBACK_MISSING")

    def rollback(self, exists, read, remove_exact):
        need(self.state(exists, read) != "foreign",
             "SYSTEMD_UNITS_FOREIGN_ROLLBACK_DENIED")
        for target, payload in reversed(self.targets()):
            if exists(target):
                need(read(target, 0, 0o644, fixed_read=True) == payload,
                     "SYSTEMD_UNITS_FOREIGN_ROLLBACK_DENIED")
                # Existing fixed Root writer removes ONLY if same signed bytes.
                remove_exact(target, payload)
        need(self.state(exists, read) == "original",
             "SYSTEMD_UNIT_ROLLBACK_READBACK_MISSING")


@dataclass(frozen=True)
class FixedSharePointGrafana:
    """Exact same-image Grafana setting via already installed native clone."""
    existing_image: str
    source_sha: str
    scope_sha256: str

    def __post_init__(self):
        need(IMAGE.fullmatch(self.existing_image or "")
             and SHA40.fullmatch(self.source_sha or "")
             and SHA64.fullmatch(self.scope_sha256 or ""),
             "EXACT_GRAFANA_RELEASE_IDENTIFIERS")

    def reviewed_arguments(self):
        return [
            "--live", "jason-grafana",
            "--image", self.existing_image,
            "--rollback", "jason-grafana-rollback-objective-" +
                          self.scope_sha256[:16],
            "--source-revision", self.source_sha,
            "--preserve-exact-process",
            "--release-scope-sha256", self.scope_sha256,
            "--health-url", "http://127.0.0.1:3000/api/health",
            "--set-env", "GF_DATAPROXY_SEND_USER_HEADER=true",
        ]

    def clone_with_existing_native_lifecycle(self, *, deploy, lifecycle,
                                             current_inspect, local_image_inspect):
        from tools import deploy_live_container as existing
        need(type(lifecycle) is existing.DeploymentLifecycle
             and lifecycle.caller_owns_rollback is True
             and lifecycle.caller_owns_readiness is True,
             "EXACT_NATIVE_RETAINED_LIFECYCLE")
        original = current_inspect("jason-grafana")
        image = local_image_inspect(self.existing_image)
        need(isinstance(original, dict) and original.get("Image") == self.existing_image
             and original.get("State", {}).get("Running") is True
             and isinstance(image, dict) and image.get("Id") == self.existing_image,
             "GRAFANA_ORIGINAL_IMAGE_CHANGED")
        need(deploy(self.reviewed_arguments(), lifecycle=lifecycle) == 0,
             "EXISTING_GRAFANA_DEPLOYER_FAILED")
        return original
        # The caller retains its before-image/lock, checks actual candidate
        # config + fixed /api/health and owns exact rollback on failed readback.


@dataclass(frozen=True)
class FixedSharePointRuntime:
    """Existing named-volume-aware clone helper; one exact Runtime replacement."""
    candidate_image: str
    source_sha: str
    scope_sha256: str

    def __post_init__(self):
        need(IMAGE.fullmatch(self.candidate_image or "")
             and SHA40.fullmatch(self.source_sha or "")
             and SHA64.fullmatch(self.scope_sha256 or ""),
             "EXACT_RUNTIME_RELEASE_IDENTIFIERS")

    def reviewed_arguments(self):
        from tools import sharepoint_install_package as package
        need(package.MOUNTS == [
            {"Type": "bind", "Source": package.ROLE_DIR,
             "Target": "/run/jason-secrets/openbao/sharepoint", "ReadOnly": True},
            {"Type": "volume", "Source": "jason-sharepoint-site-state",
             "Target": "/var/lib/jason/sharepoint", "ReadOnly": False}],
            "FIXED_RUNTIME_MOUNT_PROJECTION")
        need(set(package.ENV) == {
            "JASON_SHAREPOINT_READER_PROFILE", "JASON_SHAREPOINT_AOT_TENANT_ID",
            "JASON_SHAREPOINT_BOUNDARY_DB", "JASON_SHAREPOINT_SITE_ACCESS_DB",
            "JASON_SHAREPOINT_OPENBAO_ROLE_ID_PATH",
            "JASON_SHAREPOINT_OPENBAO_SECRET_ID_PATH"},
            "FIXED_RUNTIME_ENVIRONMENT")
        return [
            "--live", "jason-runtime",
            "--image", self.candidate_image,
            "--rollback", "jason-runtime-rollback-objective-" +
                          self.scope_sha256[:16],
            "--source-revision", self.source_sha,
            "--preserve-exact-process",
            "--release-scope-sha256", self.scope_sha256,
            "--health-url", "docker-health://configured",
            "--health-runtime", "docker",
            "--add-readonly-bind",
            package.ROLE_DIR + ":/run/jason-secrets/openbao/sharepoint",
            *(item for name, value in sorted(package.ENV.items())
              for item in ("--set-env", name + "=" + value)),
        ]

    def clone_with_existing_native_lifecycle(self, *, deploy, lifecycle, image_inspect):
        from tools import deploy_live_container as existing
        need(type(lifecycle) is existing.DeploymentLifecycle
             and lifecycle.caller_owns_rollback is True
             and lifecycle.caller_owns_readiness is True,
             "EXACT_NATIVE_RETAINED_LIFECYCLE")
        raw = image_inspect(self.candidate_image)
        need(isinstance(raw, dict) and raw.get("Id") == self.candidate_image
             and (raw.get("Config", {}).get("Labels") or {}).get(
                 "org.opencontainers.image.revision") == self.source_sha,
             "SOURCE_PINNED_RUNTIME_IMAGE_REQUIRED")
        result = deploy(self.reviewed_arguments(), lifecycle=lifecycle,
                        trusted_named_volumes=((
                            "jason-sharepoint-site-state",
                            "/var/lib/jason/sharepoint", False),))
        need(result == 0, "EXISTING_RUNTIME_DEPLOYER_FAILED")
        # Retained native host must independently check image/config and
        # readiness before the original signed claim can be marked complete.
        return result


@dataclass(frozen=True)
class FixedSharePointSidecar:
    """Existing Docker Compose; no new release service, runner, or dynamic CLI."""
    image_id: str
    source_sha: str

    def __post_init__(self):
        need(isinstance(self.image_id, str) and IMAGE.fullmatch(self.image_id)
             and isinstance(self.source_sha, str) and SHA40.fullmatch(self.source_sha),
             "EXACT_SIDECAR_SOURCE_AND_IMAGE")

    def image_attested(self, image_inspect):
        # Immutable image ID and a build label tied to the exact candidate
        # source. This cannot be provided by the review package or caller
        # instead of a real local Docker image inspect.
        image = image_inspect(self.image_id)
        need(isinstance(image, dict)
             and image.get("Id") == self.image_id
             and (image.get("Config", {}).get("Labels") or {}).get(
                "org.opencontainers.image.revision") == self.source_sha,
             "IMMUTABLE_SIDECAR_IMAGE_SOURCE_NOT_ATTESTED")
        return True

    @staticmethod
    def compose_args():
        return (
            "/usr/bin/docker", "compose",
            "--project-name", "jason-sharepoint-site-control",
            "--file", ROOT_SYSTEM_UNIT_PARENT + "/compose.release.yaml",
        )

    def resolve(self, compose_config):
        need(isinstance(compose_config, dict)
             and set(compose_config.get("services", {})) == {"sharepoint-site-control"},
             "SIDECAR_RESOLVED_COMPOSE_SINGLE_SERVICE")
        target = compose_config["services"]["sharepoint-site-control"]
        need(target.get("image") == self.image_id
             and target.get("container_name") == "jason-sharepoint-site-control"
             and target.get("read_only") is True
             and target.get("user") == "1000:1000"
             and target.get("privileged") is not True
             and not target.get("ports")
             and not target.get("build")
             and not target.get("depends_on")
             and target.get("pull_policy", "never") == "never"
             and "ALL" in target.get("cap_drop", [])
             and "no-new-privileges:true" in target.get("security_opt", []),
             "SIDECAR_RESOLVED_COMPOSE_UNSAFE")
        networks = compose_config.get("networks", {})
        need(set(net.get("name") for net in networks.values()) ==
             {"jason-core", "jason-observability"}
             and all(net.get("external") is True for net in networks.values()),
             "SIDECAR_NETWORKS_CHANGED")
        mounted = target.get("volumes") or []
        expected = {
            "/run/jason-boundaries/clients.sqlite3": True,
            "/run/jason-secrets/openbao/sharepoint": True,
            "/run/jason-secrets/sharepoint-control": True,
            "/var/lib/jason/sharepoint": False,
        }
        need(len(mounted) == len(expected)
             and {m["target"]: bool(m.get("read_only")) for m in mounted} == expected
             and all(m.get("type") in ("bind", "volume") for m in mounted),
             "SIDECAR_MOUNTS_CHANGED")
        return True

    def state(self, inspect):
        item = inspect("jason-sharepoint-site-control")
        if item is None:
            return "original"
        if (item.get("Name") != "/jason-sharepoint-site-control"
                or item.get("Image") != self.image_id
                or (item.get("Config", {}).get("Labels") or {}).get(
                    "com.docker.compose.project") != "jason-sharepoint-site-control"
                or (item.get("Config", {}).get("Labels") or {}).get(
                    "com.docker.compose.service") != "sharepoint-site-control"):
            return "foreign"
        return "installed" if item.get("State", {}).get("Running") is True else "partial"

    def install(self, *, inspect, run, compose_config, image_inspect):
        self.resolve(compose_config)
        self.image_attested(image_inspect)
        need(self.state(inspect) == "original",
             "EXACT_SIDECAR_ALREADY_PRESENT")
        run(*(self.compose_args() + (
            "up", "-d", "--no-deps", "--pull", "never", "sharepoint-site-control")))
        need(self.state(inspect) == "installed",
             "EXACT_SIDECAR_LIVE_IDENTITY_READBACK")

    def discover_once(self, scope, *, inspect, capture, image_inspect):
        """Invoke the existing metadata discovery in the exact running sidecar.

        This is only a fixed effect for the independently admitted native host.
        Discovery refreshes the retained private registry, never enables a site.
        The native transaction must still verify the registry and site decision.
        """
        validate_scope(scope)
        need(scope["activation_mode"] == "manual"
             and scope["source_sha"] == self.source_sha
             and scope["candidate_sidecar_image"] == self.image_id,
             "EXACT_MANUAL_DISCOVERY_SCOPE")
        self.image_attested(image_inspect)
        need(self.state(inspect) == "installed", "EXACT_SIDECAR_NOT_RUNNING")
        item = inspect("jason-sharepoint-site-control")
        need(type(item) is dict and SHA64.fullmatch(item.get("Id", ""))
             and item.get("Image") == self.image_id,
             "EXACT_SIDECAR_ID_CHANGED")
        result = capture("/usr/bin/docker", "exec", "--user", "1000:1000",
                         item["Id"], "python", "/app/tools/sharepoint_site_access_service.py",
                         "discover")
        need(type(result) is str
             and re.fullmatch(r"SHAREPOINT_DISCOVERY_SUCCEEDED sites_seen=[1-9][0-9]*",
                              result.strip()) is not None,
             "MANUAL_DISCOVERY_READBACK_REQUIRED")
        need(self.state(inspect) == "installed"
             and inspect("jason-sharepoint-site-control").get("Id") == item["Id"],
             "EXACT_SIDECAR_CHANGED_DURING_DISCOVERY")
        return True

    def site_readback(self, scope, *, inspect, capture, image_inspect,
                      apply_original_root_receipt=False):
        """Existing sidecar's exact-site administrative service, no HTTP spoofing."""
        validate_scope(scope)
        need(scope["activation_mode"] == "manual"
             and scope["source_sha"] == self.source_sha
             and scope["candidate_sidecar_image"] == self.image_id
             and type(apply_original_root_receipt) is bool,
             "EXACT_MANUAL_SITE_SCOPE")
        self.image_attested(image_inspect)
        need(self.state(inspect) == "installed", "EXACT_SIDECAR_NOT_RUNNING")
        item = inspect("jason-sharepoint-site-control")
        need(type(item) is dict and SHA64.fullmatch(item.get("Id", ""))
             and item.get("Image") == self.image_id, "EXACT_SIDECAR_ID_CHANGED")
        action = "apply-root-site-decision" if apply_original_root_receipt else "root-site-status"
        raw = capture("/usr/bin/docker", "exec", "--user", "1000:1000", item["Id"],
                      "python", "/app/tools/sharepoint_site_access_service.py", action)
        need(type(raw) is str and 0 < len(raw) <= 8192, "EXACT_SITE_READBACK_SIZE")
        value = json.loads(raw)
        need(type(value) is dict and set(value) == {
            "site_id", "site_url", "revision", "enabled", "enabled_site_count"}
            and value["site_id"] == scope["exact_site_id"]
            and value["site_url"] == scope["exact_site_url"]
            and type(value["revision"]) is int and value["revision"] > 0
            and type(value["enabled"]) is bool
            and type(value["enabled_site_count"]) is int
            and value["enabled_site_count"] == int(value["enabled"]),
            "ONLY_EXACT_ACCOUNTING_SITE")
        need(self.state(inspect) == "installed"
             and inspect("jason-sharepoint-site-control").get("Id") == item["Id"],
             "EXACT_SIDECAR_CHANGED_DURING_SITE_READBACK")
        return value

    def rollback(self, *, inspect, run):
        status = self.state(inspect)
        need(status in ("original", "installed", "partial"),
             "EXACT_SIDECAR_FOREIGN_ROLLBACK_DENIED")
        if status != "original":
            item = inspect("jason-sharepoint-site-control")
            need(isinstance(item, dict)
                 and SHA64.fullmatch(item.get("Id", ""))
                 and item.get("Image") == self.image_id,
                 "EXACT_SIDECAR_ID_CHANGED")
            run("/usr/bin/docker", "rm", "-f", item["Id"])
        need(self.state(inspect) == "original",
             "EXACT_SIDECAR_ROLLBACK_READBACK_MISSING")
        # Retain the named site-state volume, audit, and credential references.


def exact_site_receipt(plan, reference, reader, before, *, rollback=False):
    """Pure serialized transport; does not verify or grant any authority.

    A concrete trusted host may publish these bytes only after the original
    SignedSharePointDecision is independently checked, a retained immutable
    intent exists, and the Root transaction lock is held.
    """
    need(type(plan) is SignedSharePointPlan and type(rollback) is bool,
         "EXACT_ORIGINAL_SITE_PLAN")
    plan.scope()
    scope = plan.reviewed_scope
    need(scope["activation_mode"] == "manual"
         and reader["activation_mode"] == "manual"
         and reader["site_id"] == scope["exact_site_id"]
         and reader["site_url"] == scope["exact_site_url"]
         and before["site_id"] == scope["exact_site_id"]
         and before["site_url"] == scope["exact_site_url"]
         and before["enabled"] is rollback
         and before["enabled_site_count"] == int(rollback)
         and type(before["revision"]) is int and before["revision"] > 0,
         "EXACT_SITE_BEFORE")
    return canonical({
        "schema_version": "1.0", "action": ACTION,
        "scope_sha256": plan.digest, "source_sha": plan.source_sha,
        "original_claim": signed_reference(reference),
        "tenant_id": reader["tenant_id"], "site_id": reader["site_id"],
        "site_url": reader["site_url"], "enabled": not rollback,
        "expected_revision": before["revision"],
    })


class FixedLinkedDiscoverySystemd:
    """Existing systemd manager API, only two signed linked units, no unit overrides."""

    def __init__(self, units, systemctl):
        need(type(units) is DiscoverySystemUnits and callable(systemctl),
             "EXACT_SYSTEMD_NATIVE_PORT")
        self.units, self.systemctl = units, systemctl

    def status(self, unit):
        need(unit in ROOT_SYSTEM_UNITS, "UNREGISTERED_SYSTEMD_UNIT")
        data = self.systemctl("show", unit, "-p", "LoadState",
                              "-p", "ActiveState", "-p", "UnitFileState",
                              "-p", "FragmentPath", "--no-pager")
        need(type(data) is bytes and len(data) <= 4096, "SYSTEMD_READBACK_BOUNDS")
        fields = {}
        for line in data.decode().splitlines():
            key, sep, value = line.partition("=")
            need(sep and key in ("LoadState", "ActiveState",
                                 "UnitFileState", "FragmentPath")
                 and key not in fields, "SYSTEMD_READBACK_FIELDS")
            fields[key] = value
        need(set(fields) == {"LoadState", "ActiveState",
                             "UnitFileState", "FragmentPath"},
             "SYSTEMD_READBACK_FIELDS")
        return fields

    def absent(self):
        return all(
            (s := self.status(unit))["LoadState"] == "not-found"
            and s["ActiveState"] != "active"
            and s["FragmentPath"] in ("", "n/a")
            and s["UnitFileState"] in ("", "disabled", "not-found")
            for unit in ROOT_SYSTEM_UNITS
        )

    def linked(self):
        for name, (path, _) in zip(ROOT_SYSTEM_UNITS, self.units.targets()):
            s = self.status(name)
            if (s["LoadState"] != "loaded"
                    or s["FragmentPath"] != str(path)
                    or s["UnitFileState"] not in ("linked", "enabled")):
                return False
        return True

    def link_only(self):
        need(self.absent(), "DISCOVERY_UNITS_ALREADY_REGISTERED")
        self.systemctl("link", *(str(path) for path, _ in self.units.targets()))
        need(self.linked(), "DISCOVERY_EXACT_SYSTEMD_LINK_READBACK")

    def enable_timer_last(self):
        need(self.linked(), "DISCOVERY_UNITS_NOT_LINKED")
        timer = self.status(ROOT_SYSTEM_UNITS[1])
        need(timer["ActiveState"] != "active"
             and timer["UnitFileState"] == "linked",
             "DISCOVERY_TIMER_ALREADY_ENABLED")
        self.systemctl("enable", "--now", ROOT_SYSTEM_UNITS[1])
        active = self.status(ROOT_SYSTEM_UNITS[1])
        need(self.linked() and active["ActiveState"] == "active"
             and active["UnitFileState"] == "enabled",
             "DISCOVERY_SCHEDULE_NOT_VERIFIED")

    def disable_and_unlink_exact(self):
        # Retained signed rollback only; first prove no foreign UnitFiles.
        for name, (path, _) in zip(ROOT_SYSTEM_UNITS, self.units.targets()):
            actual = self.status(name)
            need(actual["FragmentPath"] in ("", "n/a", str(path)),
                 "DISCOVERY_FOREIGN_SYSTEMD_UNIT")
        self.systemctl("disable", "--now", ROOT_SYSTEM_UNITS[1])
        self.systemctl("disable", ROOT_SYSTEM_UNITS[0])
        self.systemctl("daemon-reload")
        need(self.absent(), "DISCOVERY_UNIT_LINK_ROLLBACK_NOT_VERIFIED")


def grafana_readiness(*, previous, current, health_payload):
    """Existing Grafana image; authenticated UI deployment, no Docker HEALTHCHECK.

    Caller must also verify the exact HTTP 200 response from the *fixed*
    localhost Grafana /api/health endpoint after the native replacement.
    """
    need(isinstance(previous, dict) and isinstance(current, dict)
         and isinstance(health_payload, dict)
         and health_payload.get("database") == "ok"
         and isinstance(health_payload.get("version"), str)
         and health_payload["version"], "GRAFANA_HTTP_HEALTH")
    need(current.get("Image") == previous.get("Image")
         and current.get("State", {}).get("Running") is True,
         "GRAFANA_EXACT_IMAGE_AND_RUNNING")
    old_config, new_config = previous.get("Config"), current.get("Config")
    need(isinstance(old_config, dict) and isinstance(new_config, dict),
         "GRAFANA_CONFIG")
    def env(config):
        result = {}
        for value in config.get("Env") or []:
            key, sep, val = value.partition("=")
            need(sep and key not in result, "GRAFANA_DUPLICATE_ENV")
            result[key] = val
        return result
    old, new = env(old_config), env(new_config)
    need(old.get("GF_DATAPROXY_SEND_USER_HEADER") in (None, "false", "true")
         and new.get("GF_DATAPROXY_SEND_USER_HEADER") == "true"
         and all(new.get(k) == v for k, v in old.items()
                 if k != "GF_DATAPROXY_SEND_USER_HEADER")
         and set(new) == set(old) | {"GF_DATAPROXY_SEND_USER_HEADER"},
         "GRAFANA_FOREIGN_ENV_CHANGE")
    need(previous.get("Mounts") == current.get("Mounts")
         and previous.get("HostConfig") == current.get("HostConfig")
         and previous.get("NetworkSettings", {}).get("Networks", {}).keys()
         == current.get("NetworkSettings", {}).get("Networks", {}).keys(),
         "GRAFANA_FOREIGN_RUNTIME_CONFIGURATION")
    return True


def fixed_grafana_http_health(urlopen=None):
    import urllib.request
    opener = urllib.request.urlopen if urlopen is None else urlopen
    # No user-provided address, redirects or credentials accepted.
    with opener("http://127.0.0.1:3000/api/health", timeout=5) as response:
        need(response.status == 200, "GRAFANA_HTTP_STATUS")
        data = response.read(4097)
        need(len(data) <= 4096, "GRAFANA_HEALTH_RESPONSE_BOUND")
    payload = json.loads(data)
    need(isinstance(payload, dict), "GRAFANA_HEALTH_SCHEMA")
    need(payload.get("database") == "ok"
         and isinstance(payload.get("version"), str),
         "GRAFANA_HTTP_HEALTH")
    return payload


def signed_reference(reference):
    """No boolean approval, chat confirmation or unbound Teams signature."""
    return owner.reference_fields(reference)


def intent_material(scope, reference):
    validate_scope(scope)
    signed_reference(reference)
    return {
        "schema_version": "1.0",
        "action": ACTION,
        "scope_sha256": digest(canonical(scope)),
        "scope": scope,
        "original_signed_teams_claim": reference,
        "steps": list(scope_steps(scope)),
        "shared_state_restore_forbidden": sorted(PRESERVE_ON_ROLLBACK),
    }


def rollback_exact(scope, reference, *, io, completed_steps):
    """Recover ONLY this original signed transaction, reverse bounded effects.

    io is the existing Root-selected native host, never caller-supplied CLI
    material. Every step independently checks before/after identity and a
    retained immutable intent; unknown outcomes are inspected, not retried.
    """
    plan = intent_material(scope, reference)
    steps = scope_steps(scope)
    need(io.original_intent() == plan, "ORIGINAL_SIGNED_INTENT_CHANGED")
    need(type(completed_steps) is tuple
         and len(set(completed_steps)) == len(completed_steps)
         and all(step in steps for step in completed_steps)
         and tuple(steps[:len(completed_steps)]) == completed_steps,
         "RETAINED_FORWARD_STEPS_CHANGED")
    io.check_original_root_generation()
    restored = []
    for step in reversed(completed_steps):
        # A foreign concurrent change is not permission to restore a stale
        # whole-file snapshot or force-replace somebody else's container.
        observed = io.inspect_exact(step)
        need(observed in ("original", "installed", "partial"),
             "FOREIGN_CHANGE_REQUIRES_ESCALATION")
        if observed in ("installed", "partial"):
            io.undo_exact(step, scope)
            need(io.inspect_exact(step) == "original",
                 "INDEPENDENT_ROLLBACK_READBACK_MISSING")
        io.record_rollback_exact(step, digest(canonical(plan)))
        restored.append(step)
    io.verify_preserved_shared_state(PRESERVE_ON_ROLLBACK)
    io.verify_protected_peers_and_drift()
    return {
        "status": "sharepoint_exact_rollback_verified",
        "scope_sha256": digest(canonical(scope)),
        "original_signed_claim": reference,
        "reversed_steps": restored,
        "shared_state_preserved": sorted(PRESERVE_ON_ROLLBACK),
    }


def transact_exact(scope, reference, *, io):
    """The existing Root controller owns the signed decision and transaction."""
    plan = intent_material(scope, reference)
    steps = scope_steps(scope)
    need(io.independently_admitted_action(ACTION, SCHEMA)
         and io.signed_original_owner_claim(reference)
         and io.exact_root_scope_current(scope)
         and io.private_before_images_sealed(scope)
         and io.source_ci_and_images_verified(scope)
         and io.protected_services_quiescent(),
         "EXACT_SIGNED_ROOT_PRECONDITION")
    io.retain_immutable_intent(plan)
    need(io.original_intent() == plan, "DURABLE_INTENT_BEFORE_EFFECTS")
    completed = []
    try:
        for step in steps:
            need(io.current_step_is_original(step),
                 "FOREIGN_OR_PREEXISTING_STEP")
            io.apply_exact(step, scope)
            need(io.inspect_exact(step) == "installed",
                 "PROVIDER_OR_HOST_READBACK_REQUIRED")
            io.record_forward_exact(step, digest(canonical(plan)))
            completed.append(step)
        if scope["activation_mode"] == "manual":
            need(io.final_acceptance_valid(scope, reference) is True,
                 "MANUAL_READER_LIVE_ACCEPTANCE_REQUIRED")
        io.verify_protected_peers_and_drift()
        return {
            "status": "sharepoint_native_release_verified",
            "scope_sha256": digest(canonical(scope)),
            "original_signed_claim": reference,
            "steps": list(steps),
        }
    except BaseException:
        # Unknown last-step result may already have committed. Inspect it
        # before rollback; never blindly replay a financial/provider mutation.
        if len(completed) < len(steps):
            pending = steps[len(completed)]
            observed = io.inspect_exact(pending)
            need(observed in ("original", "installed", "partial"),
                 "INDETERMINATE_HOST_EFFECT_HUMAN_ESCALATION")
            if observed in ("installed", "partial"):
                completed.append(pending)
        rollback_exact(scope, reference, io=io,
                       completed_steps=tuple(completed))
        raise


def recover_exact(scope, reference, *, io):
    """Recover one original signed transaction from observed host states.

    Never dispatch a second apply, reuse an arbitrary approval, treat a
    foreign edit as rollback permission, or mistake a partial provider effect
    for a completed release. All installed effects must form a forward prefix.
    """
    plan = intent_material(scope, reference)
    steps = scope_steps(scope)
    need(io.original_intent() == plan, "RETAINED_ORIGINAL_INTENT_REQUIRED")
    io.check_original_root_generation()
    observed = tuple(io.inspect_exact(step) for step in steps)
    need(all(state in ("original", "installed", "partial") for state in observed),
         "RECOVERY_UNKNOWN_OR_FOREIGN_STATE")
    completed = tuple(step for step, state in zip(steps, observed)
                      if state in ("installed", "partial"))
    need(completed == steps[:len(completed)],
         "RECOVERY_PARTIAL_EFFECTS_NOT_FORWARD_PREFIX")
    if len(completed) == len(steps):
        # Full appearance alone is insufficient. A separately verified
        # actual-site/timer/peer/audit closeout must accompany live success.
        if io.final_acceptance_valid(scope, reference) is True:
            io.verify_protected_peers_and_drift()
            return {
                "status": "sharepoint_native_release_verified",
                "scope_sha256": digest(canonical(scope)),
                "original_signed_claim": reference,
                "recovered_from_original_intent": True,
            }
    return rollback_exact(scope, reference, io=io,
                          completed_steps=completed)


def review_activation(candidate, reviewed, rollback):
    """Trusted Root read-only review. Never offer an unimplemented host action."""
    from tools import owner_objective_current_install_plan as native
    from tools import owner_objective_maintenance_anchor as anchor
    need(all(isinstance(x, str) and SHA40.fullmatch(x)
             for x in (candidate, reviewed, rollback))
         and candidate == reviewed and candidate != rollback,
         "EXACT_SOURCE_REVIEW")
    pins, _ = anchor.verify_anchor()
    admission(pins)
    anchor.verify_review_source(native, candidate, reviewed)
    # The seven effects require sealed native host adapters, a sidecar image
    # built/attested from this exact source, and actual sandbox allowlists.
    # A good CI run or review ZIP alone must never produce an eligible card.
    raise PermissionError(
        "SHAREPOINT_ROOT_RELEASE_EXACT_HOST_EFFECT_ADMISSION_REQUIRED")


def exact_before_scope(scope, *, handoff_absent=True):
    """A reviewed source record is not proof an installed effect is actionable."""
    need(isinstance(scope, dict)
         and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA,
         "EXACT_SHAREPOINT_RELEASE_SCOPE")
    return False


def dispatch_activation_handoff(pins, body):
    """No Root handoff can silently upgrade source-only review to execution."""
    admission(pins)
    need(isinstance(body, dict) and set(body) ==
         {"scope_sha256", "reference"}
         and isinstance(body["scope_sha256"], str)
         and SHA64.fullmatch(body["scope_sha256"]),
         "EXACT_ORIGINAL_HANDOFF")
    signed_reference(body["reference"])
    raise PermissionError(
        "SHAREPOINT_ROOT_RELEASE_EXACT_HOST_EFFECT_ADMISSION_REQUIRED")
