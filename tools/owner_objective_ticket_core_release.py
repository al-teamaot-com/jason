"""Separately admitted production release of the actual Ticket Core consumer.

The old coordinated-release@1 and maintenance@2 grants do not select this
action. Source support is dormant until independent schema-3 admission and
the exact production@2 registration. Every replacement consumes the original
signed Owner plan and preserves the global freeze and canonical worker state.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as a
from tools import owner_objective_journal_admission as journal

ACTION = "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER"
SCHEMA = "ticket-core-policy-consumer-release-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_ticket_core_release.py"
CONTAINER = "jason-pmv4-ticket-core"
WORK_DB = Path("/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3")
PROMOTION_DB = Path("/var/lib/jason/ticket-core/playbook-autonomy.sqlite3")
PUBLIC = Path("/etc/jason-owner-release/coordinated-readback")
POLICY = PUBLIC / "registered-json-selection-policy.json"
REGISTRY_ENV = "JASON_JSON_PLAYBOOK_DB"
POLICY_ENV = "JASON_REGISTERED_JSON_SHADOW_POLICY"
PEERS = ("jason-runtime", "jason-mcp-pilot", "jason-teams-gateway",
         "jason-pmv4-shadow-gateway", "openbao")
PROCESS = ["python", "-m", "jason_runtime.ticket_worker_service"]
READBACK_MOUNT = ("bind", str(PUBLIC), str(PUBLIC), False)


def need(value, code):
    if not value:
        raise PermissionError("TICKET_CORE_RELEASE_" + code)


def admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    need(({IMPLEMENTATION, "tools/pmv4_host_release_guard.py"} | set(journal.SOURCE_FILES)).issubset(pins.get("files_sha256", {})),
         "PINNED_PRODUCTION_HANDLER_REQUIRED")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT, component_id=COMPONENT)


def environment(row):
    result = {}
    for item in row["Config"].get("Env") or []:
        key, sep, value = item.partition("=")
        need(sep and key not in result, "EXACT_ENVIRONMENT")
        result[key] = value
    return result


def source_revision(row):
    labels = row["Config"].get("Labels") or {}
    values = [environment(row).get("JASON_SOURCE_REVISION"),
              labels.get("org.opencontainers.image.revision"),
              labels.get("com.teamaot.jason.source_revision")]
    present = [value for value in values if value not in (None, "")]
    need(present and all(_hex(value, 40) for value in present) and len(set(present)) == 1,
         "EXACT_ORIGINAL_SOURCE_IDENTITY")
    return present[0]


def mounts(row):
    values = [(item["Type"], item["Source"], item["Destination"], item["RW"])
              for item in row.get("Mounts", [])]
    need(len(values) == len(set(item[2] for item in values)), "DUPLICATE_MOUNT")
    return sorted(values)


def config_fingerprint(row, *, env_delta=None, with_public=False):
    """Exact historical container digest without importing an unpinned module.

    The Root bootstrap is a deliberately closed source bundle. Keep this
    computation byte-compatible with scoped_backport_coordinated_host, while
    rejecting duplicate/conflicting RO mounts and never logging credentials.
    """
    from copy import deepcopy
    normalized = deepcopy(row)
    cfg, host = normalized["Config"], normalized["HostConfig"]
    # Docker's null and [] entrypoints mean the same empty command vector.
    cfg["Entrypoint"] = cfg.get("Entrypoint") or []
    health = cfg.get("Healthcheck") or {}
    if health.get("Test") == ["CMD", "python", "-m", "jason_runtime.ticket_worker_health"]:
        health["Test"] = ["CMD-SHELL", "python -m jason_runtime.ticket_worker_health"]
    values = environment(normalized)
    values.pop("JASON_SOURCE_REVISION", None)
    values.update(env_delta or {})
    bindings = mounts(normalized)
    if with_public:
        existing = [item for item in bindings if item[2] == READBACK_MOUNT[2]]
        need(not existing or existing == [READBACK_MOUNT],
             "ROOT_PUBLIC_READBACK_MOUNT_CONFLICT")
        if not existing:
            bindings.append(READBACK_MOUNT)
    material = {
        "environment": values,
        "config": {key: cfg.get(key) for key in
                   ("User", "WorkingDir", "Entrypoint", "Cmd", "Healthcheck")},
        "host": {key: host.get(key) for key in
                 ("ReadonlyRootfs", "Privileged", "CapDrop", "CapAdd", "SecurityOpt",
                  "Memory", "NanoCpus", "PidsLimit", "NetworkMode", "RestartPolicy",
                  "PortBindings", "Devices", "Tmpfs", "PidMode", "IpcMode")},
        "mounts": sorted(bindings),
        "networks": sorted(normalized.get("NetworkSettings", {}).get("Networks", {})),
    }
    return sha256(json.dumps(material, sort_keys=True, separators=(",", ":"),
                             allow_nan=False, ensure_ascii=False).encode("utf-8")).hexdigest()


def exact_baseline(row):
    from tools.pmv4_ticket_core_exact_projection import expected_docker_mounts
    from tools.deploy_live_container import validate_no_paid_container
    need(row.get("Name") == "/" + CONTAINER, "FIXED_TARGET")
    need(re.fullmatch(r"[0-9a-f]{64}", row.get("Id", "")) and
         re.fullmatch(r"sha256:[0-9a-f]{64}", row.get("Image", "")), "CONTAINER_IDENTITY")
    cfg, host = row["Config"], row["HostConfig"]
    need((cfg.get("Entrypoint") or []) == [] and cfg.get("Cmd") == PROCESS
         and cfg.get("User") == "1000:1000" and host.get("ReadonlyRootfs") is True
         and host.get("Privileged") is False and set(host.get("CapDrop") or []) == {"ALL"}
         and not host.get("CapAdd") and "no-new-privileges:true" in (host.get("SecurityOpt") or [])
         and not host.get("PortBindings") and not host.get("Devices")
         and host.get("NetworkMode") == "jason-core"
         and host.get("Memory") == 2147483648 and host.get("NanoCpus") == 1000000000
         and host.get("PidsLimit") == 256
         and (cfg.get("Healthcheck") or {}).get("Test") in (
             ["CMD", "python", "-m", "jason_runtime.ticket_worker_health"],
             ["CMD-SHELL", "python -m jason_runtime.ticket_worker_health"]), "EXACT_PROCESS_ISOLATION")
    expected = sorted((x["Type"], x["Source"], x["Destination"], x["RW"])
                      for x in expected_docker_mounts())
    # Preserve the separately adopted audit journal closure. These are the
    # existing finite audit projection, not extra caller-selected mounts.
    adopted = [(item["Type"], item["Source"], item["Target"], not item["ReadOnly"])
               for item in journal.consumers.readonly_binds(CONTAINER)]
    expected = sorted(set(expected + adopted))
    actual = mounts(row)
    # A previously governed release may already have the same fixed RO mount.
    need(actual in (expected, sorted(set(expected + [READBACK_MOUNT]))), "EXACT_MOUNT_BASELINE")
    env = environment(row)
    need(env.get("JASON_TICKET_WORKER_HOSTING") == "external"
         and env.get("JASON_AUTONOMY_WORKER_ENABLED") == "true"
         and env.get("JASON_AUTONOMY_WORKER_DB") == str(WORK_DB)
         and env.get("JASON_AUTONOMY_PROMOTION_DB") == str(PROMOTION_DB),
         "CANONICAL_WORKER_STORES")
    need(env.get(POLICY_ENV) in (None, "", str(POLICY)), "SELECTION_PATH_CONFLICT")
    validate_no_paid_container(row)
    return env


def _hash(value):
    return sha256(p.canonical(value)).hexdigest()


def _hex(value, length=64):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(length) + "}", value)


@dataclass(frozen=True)
class TicketCoreReleasePlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    evidence: dict

    def scope(self):
        return dict(action=ACTION, scope_schema_id=SCHEMA,
            component_id=COMPONENT, capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha, rollback_sha=self.rollback_sha,
            owner_policy_sha256=sha256(self.owner_policy).hexdigest(),
            native_config_sha256=sha256(self.native_config).hexdigest(),
            target=CONTAINER, observed=self.evidence,
            permitted_effects=["replace-exact-ticket-core-image", "add-fixed-read-only-policy-directory",
                               "set-reviewed-selection-and-registry-paths", "publish-actual-child-readback",
                                "temporary-global-admission-pause-drain-and-exact-restore"],
            journal_admission_effect=journal.scope_effect(self.evidence["journal_admission"]),
            canonical_work_database=str(WORK_DB), canonical_promotion_database=str(PROMOTION_DB),
            global_freeze="preserved-active-exact-owner-scope-exception",
            rollback="restore-retained-exact-original-container-without-replaying-release",
            changes_authority=False, changes_policy_contents=False, changes_provider_credentials=False)

    @property
    def digest(self):
        return _hash(self.scope())


def build_plan(*, source_sha, reviewed_sha, rollback_sha, owner_policy, native_config, evidence):
    need(all(_hex(value, 40) for value in (source_sha, reviewed_sha, rollback_sha))
         and source_sha != rollback_sha, "EXACT_DISTINCT_REVIEWED_SOURCE")
    owner = a.owner_from(owner_policy)
    cfg = a.document(native_config)
    need(cfg.get("production_release_contract_version") == "2.0.0"
         and COMPONENT in cfg.get("operations", [])
         and cfg.get("tenant_id") == owner.tenant and cfg.get("owner_oid") == owner.owner_oid
         and cfg.get("owner_identity_id") == owner.owner_principal, "INDEPENDENT_PRODUCTION_V2_REGISTRATION")
    fields = {"original_id", "original_image", "candidate_image", "original_config_sha256",
              "candidate_config_sha256", "environment_delta", "canonical_files", "protected_peers",
              "freeze_sha256", "policy_state", "staged_image_offer_sha256", "registry_path",
              "admin_store_parity", "owner_lock_inode", "journal_admission"}
    need(isinstance(evidence, dict) and set(evidence) == fields, "EXACT_EVIDENCE")
    need(_hex(evidence["original_id"])
         and all(_hex(evidence[key]) for key in ("original_config_sha256", "candidate_config_sha256",
                     "freeze_sha256", "staged_image_offer_sha256"))
         and all(isinstance(evidence[key], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", evidence[key])
                 for key in ("original_image", "candidate_image"))
         and evidence["original_image"] != evidence["candidate_image"], "EXACT_IMAGES_AND_CONFIG")
    registry = evidence["registry_path"]
    # Reuse already mounted, purpose-specific canonical state. This action does
    # not copy a SQLite file, add a broad openclaw mount, or switch admin stores.
    need(registry in ("/var/lib/jason/ticket-core/json-playbooks.sqlite3",
                      "/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3"),
         "SEPARATELY_ALIGNED_CANONICAL_JSON_REGISTRY_REQUIRED")
    need(evidence["environment_delta"] == {POLICY_ENV: str(POLICY), REGISTRY_ENV: registry}
         and evidence["admin_store_parity"] == {
             "runtime": {"registry_path": registry, "promotion_db": str(PROMOTION_DB)},
             "mcp": {"registry_path": registry, "promotion_db": str(PROMOTION_DB)}},
         "ACTUAL_ADMIN_WORKER_STORE_PARITY_REQUIRED")
    need(set(evidence["canonical_files"]) == {str(WORK_DB), str(PROMOTION_DB), registry}
         and all(isinstance(row, dict) and set(row) == {"device", "inode", "uid", "gid"}
                 and type(row["device"]) is int and row["device"] >= 0
                 and type(row["inode"]) is int and row["inode"] > 0
                 and row["uid"] == row["gid"] == 1000
                 for row in evidence["canonical_files"].values()), "PRESERVED_CANONICAL_FILES")
    need(type(evidence["owner_lock_inode"]) is int and evidence["owner_lock_inode"] > 0
         and set(evidence["protected_peers"]) == set(PEERS), "PROTECTED_PEERS_AND_OWNER")
    for name, row in evidence["protected_peers"].items():
        need(set(row) == {"container_id", "image_id", "config_sha256", "running"}
             and _hex(row["container_id"]) and _hex(row["config_sha256"])
             and re.fullmatch(r"sha256:[0-9a-f]{64}", row["image_id"])
              and type(row["running"]) is bool
              and (row["running"] or name == "jason-pmv4-shadow-gateway"), "PROTECTED_PEER")
    state = evidence["policy_state"]
    need(isinstance(state, dict) and set(state) == {
             "file_sha256", "selection_bindings_sha256", "selection_count"}
         and _hex(state["file_sha256"]) and _hex(state["selection_bindings_sha256"])
         and type(state["selection_count"]) is int and 0 <= state["selection_count"] <= 100,
         "EXISTING_REVIEWED_POLICY_REQUIRED")
    journal.validate_before(evidence["journal_admission"])
    return TicketCoreReleasePlan(source_sha, reviewed_sha, rollback_sha, owner_policy,
                                 native_config, json.loads(p.canonical(evidence)))


def validate_plan(plan):
    need(type(plan) is TicketCoreReleasePlan, "PLAN_TYPE")
    rebuilt = build_plan(**{key: getattr(plan, key) for key in (
        "source_sha", "reviewed_sha", "rollback_sha", "owner_policy", "native_config", "evidence")})
    need(rebuilt == plan, "EXACT_REBUILT_PLAN")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    e = plan.evidence
    impact = ("Replace " + CONTAINER + " from " + e["original_image"] + " to " + e["candidate_image"]
        + ". Add fixed RO mount " + str(PUBLIC) + "; registry " + e["registry_path"]
        + ". Preserve work/promotion stores and provider authority/credentials. "
        "Exact Owner exception; global freeze stays active. Pause ALL new governed requests; "
        "drain work/outcomes and a fresh denied scan (300s each). Restore exact prior admission "
        "before the fresh lock-owning child scan/policy/hold verification. Rollback pauses/drains again, "
        "restores the retained original and prior admission. No provider replay.")
    return ReviewedNativeProfile(COMPONENT, a.document(plan.native_config)["policy_digest"],
        "Release the exact Ticket Core policy consumer", impact,
        "No Runtime/MCP/gateway replacement, new grants, policy publication, data migration, provider credential change, "
        "or blanket production-freeze waiver. JSON execution still requires exact selection, activation and authority.",
        ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1], "arguments": dict(
            component_id=COMPONENT, candidate_sha=plan.source_sha, rollback_sha=plan.rollback_sha,
            scope_sha256=plan.digest, manifest_sha256=plan.digest, action_id=ACTION, scope_schema_id=SCHEMA)},),
        maximum_lifetime_seconds=900)


class SignedTicketCoreReleaseDecision(a.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def retained_intent(plan, reference):
    validate_plan(plan)
    a.reference_fields(reference)
    return dict(schema_version="1.0", authority_kind="verified_original_teams_plan",
        scope_sha256=plan.digest, scope=plan.scope(), teams_claim=reference,
        owner_policy=plan.owner_policy.decode(), native_config=plan.native_config.decode())


def restore_intent(row):
    need(isinstance(row, dict) and set(row) == {"schema_version", "authority_kind", "scope_sha256",
         "scope", "teams_claim", "owner_policy", "native_config"} and row["schema_version"] == "1.0"
         and row["authority_kind"] == "verified_original_teams_plan", "RETAINED_INTENT")
    scope = row["scope"]
    plan = build_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        rollback_sha=scope["rollback_sha"], owner_policy=row["owner_policy"].encode(),
        native_config=row["native_config"].encode(), evidence=scope["observed"])
    need(plan.scope() == scope and plan.digest == row["scope_sha256"], "RETAINED_SCOPE")
    return plan, a.reference_fields(row["teams_claim"])


def transact(plan, *, host, decision):
    validate_plan(plan)
    need(type(decision) is SignedTicketCoreReleaseDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host.retain_intent(retained_intent(plan, reference))
        try:
            host.deploy(plan, reference)
            host.verify_candidate(plan, reference)
            host.record_result(plan, reference, "ticket_core_release_verified")
        except BaseException:
            host.restore_original(plan, reference)
            host.verify_original(plan, reference)
            host.record_result(plan, reference, "ticket_core_rollback_verified")
            raise
        # A lost canonical completion after durable native success is recovered
        # from this original receipt. It must not roll back an observed success.
        return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))


def recover(row, *, host, decision):
    """Only verify or restore the original claimed transaction; never redispatch."""
    plan, reference = restore_intent(row)
    need(type(decision) is SignedTicketCoreReleaseDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        actual, outcome = decision.retained(plan)
        need(actual == reference, "RECOVERY_ORIGINAL_SIGNED_CLAIM")
        if outcome is not None:
            return outcome
        terminal = host.terminal_result(plan, reference)
        if terminal == "ticket_core_release_verified":
            return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))
        if terminal == "ticket_core_rollback_verified":
            host.verify_original(plan, reference)
            return {"status": terminal, "scope_sha256": plan.digest}
        try:
            host.verify_candidate(plan, reference)
        except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
            host.restore_original(plan, reference)
            host.verify_original(plan, reference)
            host.record_result(plan, reference, "ticket_core_rollback_verified")
            return {"status": "ticket_core_rollback_verified", "scope_sha256": plan.digest}
        host.record_result(plan, reference, "ticket_core_release_verified")
        return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))


def policy_state(raw):
    """Exact already Root-custodied policy; enabled JSON work requires later approval."""
    document = json.loads(raw)
    need(set(document) == {"schema_version", "organization_id", "entries"}
         and document["schema_version"] == "1.0" and document["organization_id"] == "aot"
         and isinstance(document["entries"], list) and len(document["entries"]) <= 100,
         "REVIEWED_SELECTION_SCHEMA")
    rows = []
    for value in document["entries"]:
        need(isinstance(value, dict) and set(value) == {
            "playbook_id", "version", "fingerprint", "client_id", "target_id",
            "allowed_read_capabilities", "enabled", "selector_context"}
            and value["enabled"] is False, "JSON_SELECTIONS_MUST_BE_DISABLED_FOR_RELEASE")
        row = dict(value, allowed_read_capabilities=sorted(value["allowed_read_capabilities"]))
        rows.append(row)
    rows.sort(key=lambda row: (row["playbook_id"], row["client_id"], row["target_id"]))
    return dict(file_sha256=sha256(raw).hexdigest(),
                selection_bindings_sha256=sha256(json.dumps(rows, sort_keys=True,
                    separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest(),
                selection_count=len(rows))


class TicketCoreReleaseHost:
    """Fixed host ports behind the independently selected Root action closure."""

    def __init__(self, candidate, reviewed):
        self.candidate, self.reviewed = candidate, reviewed
        self.plan = None
        self._own_reference = None
        self._held = False
        self._journal_adapter = None
        from tools.pmv4_host_release_guard import IndependentHostGuard
        self.guard = IndependentHostGuard()

    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins, _ = anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY, "SELECTED_INDEPENDENT_GENERATION")
        if execution:
            need(anchor.state_is_own_executor(p), "EXISTING_FIXED_EXECUTOR_REQUIRED")
        return pins

    @contextmanager
    def lock(self):
        self.boundary_pins(execution=True)
        need(not self._held, "NON_NESTED_TRANSACTION")
        with self.guard.host_release_transaction():
            self._held = True
            try:
                yield
            finally:
                if self._journal_adapter is not None:
                    self._journal_adapter.close()
                    self._journal_adapter = None
                self._held = False

    def _docker(self, *args, **kwargs):
        return install.run("/usr/bin/docker", *args, **kwargs)

    def _container(self, name=CONTAINER):
        rows = json.loads(self._docker("inspect", "--type", "container", name, timeout=20))
        need(isinstance(rows, list) and len(rows) == 1 and rows[0]["Name"] == "/" + name, "EXACT_CONTAINER")
        return rows[0]

    def _optional_container(self, name):
        result = subprocess.run(["/usr/bin/docker", "inspect", "--type", "container", name],
                                cwd="/", capture_output=True, timeout=20)
        if result.returncode:
            # An unavailable Docker daemon is not proof of absence.
            self._docker("info", "--format", "{{.ID}}", timeout=20)
            need(b"No such" in result.stderr, "CONTAINER_LOOKUP_UNCERTAIN")
            return None
        rows = json.loads(result.stdout)
        need(len(rows) == 1 and rows[0]["Name"] == "/" + name, "EXACT_CONTAINER")
        return rows[0]

    def _freeze(self):
        from tools.scoped_backport_native_host import FREEZE, exact_file
        raw = exact_file(FREEZE, uid=1000, mode=0o600, max_size=4096)
        value = json.loads(raw)
        need(value.get("status") == "active"
             and value.get("scope") == "manual-and-automatic-production-promotions",
             "ACTIVE_FREEZE_REQUIRED")
        return sha256(raw).hexdigest()

    def _peers(self):
        values = {}
        for name in PEERS:
            row = self._container(name)
            running = row["State"]["Running"]
            need(type(running) is bool and (running or name == "jason-pmv4-shadow-gateway"),
                 "PROTECTED_PEER_RUNNING")
            values[name] = dict(container_id=row["Id"], image_id=row["Image"],
                                config_sha256=config_fingerprint(row), running=running)
        return values

    def _files(self, registry):
        result = {}
        for path in (WORK_DB, PROMOTION_DB, Path(registry)):
            info = path.lstat()
            need(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
                 and info.st_nlink == 1 and info.st_uid == info.st_gid == 1000
                 and not info.st_mode & 0o007, "CANONICAL_FILE_CUSTODY")
            result[str(path)] = dict(device=info.st_dev, inode=info.st_ino,
                                    uid=info.st_uid, gid=info.st_gid)
        return result

    def _admin_parity(self):
        rows = {}
        for key, name in (("runtime", "jason-runtime"), ("mcp", "jason-mcp-pilot")):
            row = self._container(name)
            env = environment(row)
            registry = env.get(REGISTRY_ENV, "/var/lib/jason/openclaw/json-playbooks.sqlite3")
            promotion = env.get("JASON_AUTONOMY_PROMOTION_DB",
                                "/var/lib/jason/openclaw/playbook-autonomy.sqlite3")
            for path in (registry, promotion):
                matching = [item for item in mounts(row) if item[0] == "bind" and item[3] is True
                    and Path(item[2]) in Path(path).parents
                    and str(Path(item[1]) / Path(path).relative_to(item[2])) == path]
                need(len(matching) == 1, "ACTUAL_ADMIN_CANONICAL_MOUNT_REQUIRED")
            rows[key] = dict(registry_path=registry, promotion_db=promotion)
        need(rows["runtime"] == rows["mcp"], "ACTUAL_ADMIN_STORES_DIFFER")
        return rows

    def _candidate(self):
        from tools import scoped_backport_coordinated_host as existing
        offer = existing.active_staged_offer()
        need(isinstance(offer, dict), "EXISTING_ROOT_STAGED_RUNTIME_IMAGE_REQUIRED")
        manifest = offer["manifest"]
        targets = [target for target in manifest["targets"] if target["name"] == "jason-runtime"]
        need(len(targets) == 1, "EXACT_EXISTING_RUNTIME_IMAGE_ARTIFACT")
        target = targets[0]
        need(manifest["projections"][target["projection"]]["candidate_sha"] == self.candidate,
             "STAGED_RUNTIME_IMAGE_SOURCE")
        image = target["candidate_image"]
        rows = json.loads(self._docker("image", "inspect", image, timeout=20))
        need(len(rows) == 1 and rows[0]["Id"] == image
             and rows[0]["Config"]["Labels"].get("org.opencontainers.image.revision") == self.candidate,
             "LOCAL_CANDIDATE_IMAGE_IDENTITY")
        return image, _hash(offer)

    def inspect(self):
        from tools import owner_objective_maintenance_anchor as anchor
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        pins = self.boundary_pins()
        cfg, _, _ = anchor.context(p, pins)
        need(cfg.get("production_release_contract_version") == "2.0.0", "PRODUCTION_V2_NOT_INSTALLED")
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        original = self._container()
        old_env = exact_baseline(original)
        need(original["State"]["Running"] and original["State"].get("Health", {}).get("Status") == "healthy",
             "HEALTHY_CURRENT_WORKER")
        rollback = source_revision(original)
        loop = journal.inspect_ticket_core_loop(original["Id"])
        # Legacy containers have no revision labels. Verify the installed files
        # against the exact preserved source, instead of trusting an env string.
        for file, digest in loop["files_sha256"].items():
            raw = install.git("show", rollback + ":implementation/runtime_service/src/jason_runtime/" + file)
            need(sha256(raw).hexdigest() == digest, "ACTUAL_ORIGINAL_SOURCE_PARITY")
        image, offer_hash = self._candidate()
        admin = self._admin_parity()
        registry = admin["runtime"]["registry_path"]
        delta = {POLICY_ENV: str(POLICY), REGISTRY_ENV: registry}
        # A conflicting explicit path cannot be changed by a policy release.
        need(old_env.get(REGISTRY_ENV) in (None, registry), "EXISTING_REGISTRY_PATH_CONFLICT")
        owner = owner_lock.inspect()
        evidence = dict(original_id=original["Id"], original_image=original["Image"], candidate_image=image,
            original_config_sha256=config_fingerprint(original),
            candidate_config_sha256=config_fingerprint(original, env_delta=delta, with_public=True),
            environment_delta=delta, canonical_files=self._files(registry), protected_peers=self._peers(),
            freeze_sha256=self._freeze(), policy_state=policy_state(install.read(POLICY, 0, 0o444, maximum=131072)),
            staged_image_offer_sha256=offer_hash, registry_path=registry, admin_store_parity=admin,
            owner_lock_inode=owner["lock_inode"], journal_admission=journal.inspect_before())
        plan = build_plan(source_sha=self.candidate, reviewed_sha=self.reviewed, rollback_sha=rollback,
            owner_policy=install.read(p.OWNER_POLICY, 0, 0o444),
            native_config=install.read(p.CONFIG, 0, 0o600), evidence=evidence)
        self.plan = plan
        return plan

    def inspect_for_teams(self, plan, reference):
        a.reference_fields(reference)
        self._own_reference = reference
        need(self.inspect() == plan, "CURRENT_REVIEW_CHANGED")
        need(self._optional_container(self.rollback_name(plan)) is None, "ROLLBACK_SLOT_OCCUPIED")
        return plan

    @staticmethod
    def rollback_name(plan):
        return CONTAINER + "-rollback-objective-" + plan.digest[:16]

    def _path(self, plan, suffix):
        return p.LEDGER / (plan.digest + "." + suffix + ".json")

    def _record(self, plan, suffix, value):
        self.boundary_pins(execution=True)
        need(self._held and self.plan == plan, "EXACT_HELD_TRANSACTION")
        path = self._path(plan, suffix)
        raw = p.canonical(value)
        if os.path.lexists(path):
            need(install.read(path, 0, 0o400, maximum=2_000_000) == raw, "IMMUTABLE_RECEIPT_CONFLICT")
        else:
            install.write_root(path, None, raw, 0o400)

    def retain_intent(self, row):
        plan, reference = restore_intent(row)
        need(plan == self.plan and reference == self._own_reference, "EXACT_ORIGINAL_INTENT")
        self._record(plan, "intent", row)

    def _retained(self, plan, reference):
        self.boundary_pins(execution=True)
        need(self._held, "SHARED_RELEASE_LOCK_REQUIRED")
        actual = a.document(install.read(self._path(plan, "intent"), 0, 0o400, maximum=2_000_000), 2_000_000)
        need(restore_intent(actual) == (plan, reference), "EXACT_RETAINED_CLAIM")
        need(self._freeze() == plan.evidence["freeze_sha256"], "GLOBAL_FREEZE_CHANGED")
        need(self._files(plan.evidence["registry_path"]) == plan.evidence["canonical_files"],
             "CANONICAL_DATABASE_REPLACED")
        need(self._peers() == plan.evidence["protected_peers"], "PROTECTED_PEER_CHANGED")
        need(install.read(p.CONFIG, 0, 0o600) == plan.native_config
             and install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy,
             "NATIVE_OWNER_REGISTRATION_CHANGED")
        need(policy_state(install.read(POLICY, 0, 0o444, maximum=131072)) == plan.evidence["policy_state"],
             "REVIEWED_POLICY_CHANGED")

    def _journal(self, plan, reference):
        if self._journal_adapter is None:
            self._journal_adapter = journal.RetainedJournalAdmission(
                scope_sha256=plan.digest, reference=reference, before=plan.evidence["journal_admission"],
                require_original_claim=lambda: self._retained(plan, reference))
        need(self._journal_adapter.scope == plan.digest and self._journal_adapter.reference == reference,
             "EXACT_JOURNAL_TRANSACTION")
        return self._journal_adapter

    def _start_intent(self, plan, reference, kind):
        path = self._path(plan, kind)
        if not os.path.lexists(path):
            return None
        row = a.document(install.read(path, 0, 0o400, maximum=262144), 262144)
        need(set(row) == {"scope_sha256", "teams_claim", "kind", "recorded_at", "original_fence"}
             and row["scope_sha256"] == plan.digest and row["teams_claim"] == reference
             and row["kind"] == kind, "EXACT_RETAINED_START_INTENT")
        journal._stamp(row["recorded_at"])
        need(row["original_fence"].get("scope_sha256") == plan.digest,
             "START_INTENT_ORIGINAL_FENCE")
        return row

    def _retain_start_intent(self, plan, reference, kind, fence):
        existing = self._start_intent(plan, reference, kind)
        if existing is not None:
            return existing
        row = dict(scope_sha256=plan.digest, teams_claim=reference, kind=kind,
                   recorded_at=self._journal(plan, reference).host.utcnow().isoformat(),
                   original_fence=fence)
        self._record(plan, kind, row)
        return row

    def _blocked_start(self, plan, reference, row, kind):
        intent = self._start_intent(plan, reference, kind)
        if intent is None:
            return None
        since = journal._stamp(intent["recorded_at"])
        started = row["State"]["StartedAt"]
        if kind == "clone-start":
            need(row["Id"] != plan.evidence["original_id"]
                 and row["Image"] == plan.evidence["candidate_image"]
                 and config_fingerprint(row) == plan.evidence["candidate_config_sha256"]
                 and row["Config"]["Labels"].get("com.teamaot.jason.release-scope") == plan.digest
                 and journal._stamp(row["Created"]) >= since, "EXACT_CREATED_BLOCKED_CANDIDATE")
            if not str(started).startswith("0001-"):
                need(journal._stamp(started) >= journal._stamp(row["Created"]), "EXACT_CANDIDATE_START")
        else:
            need(row["Id"] == plan.evidence["original_id"]
                 and row["Image"] == plan.evidence["original_image"]
                 and config_fingerprint(row) == plan.evidence["original_config_sha256"], "EXACT_BLOCKED_ORIGINAL_RESTART")
            if journal._stamp(started) < since:
                return None
        try:
            self._journal(plan, reference).continuously_blocked_since(intent["original_fence"])
        except PermissionError:
            # No exemption after any admission resume. A fresh normal fence is
            # still available for a running child; a stopped unknown start holds.
            return None
        return intent["original_fence"]

    def _drain_ticket_core(self, plan, reference):
        self._retained(plan, reference)
        row = self._container()
        original = row["Id"] == plan.evidence["original_id"]
        if original:
            need(row["Image"] == plan.evidence["original_image"]
                 and config_fingerprint(row) == plan.evidence["original_config_sha256"], "ORIGINAL_DRAIN_IDENTITY")
        else:
            need(row["Image"] == plan.evidence["candidate_image"]
                 and config_fingerprint(row) == plan.evidence["candidate_config_sha256"]
                 and row["Config"]["Labels"].get("com.teamaot.jason.release-scope") == plan.digest,
                 "CANDIDATE_DRAIN_IDENTITY")
        barrier = self._journal(plan, reference)
        barrier.arm_and_drain()
        blocked = self._blocked_start(plan, reference, row, "restore-start" if original else "clone-start")
        if row["State"]["Running"]:
            proof = barrier.fence_ticket_core(container_id=row["Id"],
                owner_lock_inode=plan.evidence["owner_lock_inode"], original_fence=blocked)
        elif blocked is not None:
            proof = blocked
        else:
            proof = barrier.fenced_container_start(container_id=row["Id"],
                                                   container_started_at=row["State"]["StartedAt"])
        need(self._container()["Id"] == row["Id"], "WORKER_CHANGED_AFTER_LOCAL_FENCE")
        return proof

    def _prepare_clone_start(self, plan, reference):
        fence = self._drain_ticket_core(plan, reference)
        need(fence["ticket_owner"]["container_id"] == plan.evidence["original_id"], "ORIGINAL_CLONE_FENCE")
        self._retain_start_intent(plan, reference, "clone-start", fence)

    def _original_start_proof(self, plan, reference, row):
        if self._blocked_start(plan, reference, row, "restore-start") is not None:
            return
        self._journal(plan, reference).fenced_container_start(
            container_id=row["Id"], container_started_at=row["State"]["StartedAt"])

    def _candidate_admission(self, plan, reference):
        self._retained(plan, reference)
        row = self._container()
        need(row["Image"] == plan.evidence["candidate_image"]
             and row["Id"] != plan.evidence["original_id"]
             and config_fingerprint(row) == plan.evidence["candidate_config_sha256"]
             and row["Config"]["Labels"].get("com.teamaot.jason.release-scope") == plan.digest,
             "EXACT_CANDIDATE_BEFORE_ADMISSION")
        self._journal(plan, reference).resume()

    def _original_admission(self, plan, reference):
        self._retained(plan, reference)
        row = self._container()
        need(row["Id"] == plan.evidence["original_id"]
             and row["Image"] == plan.evidence["original_image"]
             and config_fingerprint(row) == plan.evidence["original_config_sha256"]
             and row["State"]["Running"], "EXACT_ORIGINAL_BEFORE_ADMISSION")
        self._journal(plan, reference).resume()

    def deploy(self, plan, reference):
        self._retained(plan, reference)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        original = self._container()
        need(original["Id"] == plan.evidence["original_id"]
             and original["Image"] == plan.evidence["original_image"]
             and config_fingerprint(original) == plan.evidence["original_config_sha256"],
             "BEFORE_CONTAINER_CHANGED")
        args = ["--live", CONTAINER,
                "--image", plan.evidence["candidate_image"], "--rollback", self.rollback_name(plan),
                "--source-revision", plan.source_sha, "--health-url", "docker-health://configured",
                "--health-runtime", "docker", "--health-attempts", "60", "--health-interval", "2",
                "--preserve-exact-process", "--release-scope-sha256", plan.digest,
                "--add-readonly-bind", str(PUBLIC) + ":" + str(PUBLIC)]
        for key, value in sorted(plan.evidence["environment_delta"].items()):
            args.extend(("--set-env", key + "=" + value))
        # The existing clone helper retains the original container. No alternate
        # deployer, shell payload, provider token or arbitrary path is admitted.
        from tools import deploy_live_container as clone
        import io
        from contextlib import redirect_stdout
        output = io.StringIO()
        with redirect_stdout(output):
            barrier = self._journal(plan, reference)
            status = clone.main(args, lifecycle=clone.DeploymentLifecycle(
                before_original_stop=lambda: self._prepare_clone_start(plan, reference),
                after_candidate_start=lambda: self._candidate_admission(plan, reference),
                before_rollback_stop=lambda: self._drain_ticket_core(plan, reference),
                after_original_restore=lambda: self._original_admission(plan, reference),
                caller_owns_rollback=True))
        need(status == 0 and "DEPLOYMENT=PASS" in output.getvalue(), "EXISTING_DEPLOYER_DID_NOT_VERIFY")

    def _loaded(self):
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        before = owner_lock.inspect()
        raw = self._docker("exec", "--user", "1000:1000", CONTAINER, "python", "-B",
                           "-m", "jason_runtime.ticket_worker_health", "--policy-readback", timeout=15)
        need(len(raw) <= 262144, "CHILD_READBACK_BOUND")
        proof = json.loads(raw)
        need(owner_lock.inspect() == before, "CHILD_OWNER_CHANGED_DURING_READ")
        pid = before["lock_owner_pid"]
        status = Path("/proc") / str(pid) / "status"
        nspid = [line.split()[1:] for line in status.read_text().splitlines() if line.startswith("NSpid:")]
        process = proof.get("process", {})
        stat_raw = (Path("/proc") / str(pid) / "stat").read_text()
        tail = stat_raw[stat_raw.rfind(")") + 2:].split()
        need(len(nspid) == 1 and int(nspid[0][-1]) == process.get("pid")
             and int(tail[19]) == process.get("start_ticks")
             and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == process.get("boot_id"),
             "READBACK_NOT_FROM_EXCLUSIVE_DISPATCH_CHILD")
        return proof, before

    def verify_candidate(self, plan, reference):
        self._retained(plan, reference)
        row = self._container()
        original = self._container(self.rollback_name(plan))
        need(row["Image"] == plan.evidence["candidate_image"]
             and row["Id"] != plan.evidence["original_id"]
             and config_fingerprint(row) == plan.evidence["candidate_config_sha256"]
             and row["Config"]["Labels"].get("com.teamaot.jason.source_revision") == plan.source_sha
             and row["Config"]["Labels"].get("com.teamaot.jason.release-scope") == plan.digest,
             "EXACT_CANDIDATE_IDENTITY")
        need(original["Id"] == plan.evidence["original_id"]
             and original["Image"] == plan.evidence["original_image"]
             and config_fingerprint(original) == plan.evidence["original_config_sha256"]
             and original["State"]["Running"] is False, "EXACT_RETAINED_ORIGINAL")
        # Recovery can arrive after candidate start but before admission resume.
        # Exact identity is proved first; restoring admission allows its fresh scan.
        self._candidate_admission(plan, reference)
        from tools import deploy_live_container as clone
        clone._health(CONTAINER, "docker-health://configured", 60, 2.0, "docker")
        proof, owner = self._loaded()
        need(proof.get("status") == "ready" and proof.get("hosting") == "external"
             and proof.get("source_revision") == plan.source_sha
             and proof.get("worker_enabled") is True and proof.get("work_db") == str(WORK_DB)
             and proof.get("promotion_db") == str(PROMOTION_DB)
             and proof.get("registry_path") == plan.evidence["registry_path"]
             and proof.get("effective_selection_path") == str(POLICY)
             and proof.get("selection_status") == "ready"
             and proof.get("selection_bindings_sha256") == plan.evidence["policy_state"]["selection_bindings_sha256"]
             and proof.get("selection_count") == plan.evidence["policy_state"]["selection_count"]
             and owner["lock_inode"] == plan.evidence["owner_lock_inode"]
             and owner["container_id"] == row["Id"], "ACTUAL_CHILD_POLICY_CONSUMPTION")
        self._journal(plan, reference).assert_restored()
        self._verified_child = dict(container_id=row["Id"], image_id=row["Image"],
                                    child_readback=proof, exclusive_owner=owner)

    def restore_original(self, plan, reference):
        self._retained(plan, reference)
        current = self._optional_container(CONTAINER)
        old = self._optional_container(self.rollback_name(plan))
        if current is not None and current["Id"] == plan.evidence["original_id"]:
            need(old is None, "ORIGINAL_NAME_CONFLICT")
            if not current["State"]["Running"]:
                self._original_start_proof(plan, reference, current)
                self._docker("start", CONTAINER, timeout=60)
            self._original_admission(plan, reference)
            return
        need(old is not None and old["Id"] == plan.evidence["original_id"]
             and old["Image"] == plan.evidence["original_image"]
             and config_fingerprint(old) == plan.evidence["original_config_sha256"], "ROLLBACK_ORIGINAL_UNAVAILABLE")
        if current is not None:
            need(current["Image"] == plan.evidence["candidate_image"]
                 and current["Config"]["Labels"].get("com.teamaot.jason.release-scope") == plan.digest
                 and config_fingerprint(current) == plan.evidence["candidate_config_sha256"], "UNRELATED_CONTAINER_BLOCKS_ROLLBACK")
            fence = self._drain_ticket_core(plan, reference)
            self._retain_start_intent(plan, reference, "restore-start", fence)
            need(self._container()["Id"] == current["Id"], "CANDIDATE_CHANGED_AFTER_ROLLBACK_DRAIN")
            self._docker("stop", "--time", "30", current["Id"], timeout=90)
            self._docker("rm", current["Id"], timeout=30)
        if current is None and self._start_intent(plan, reference, "restore-start") is None:
            intent = self._start_intent(plan, reference, "clone-start")
            need(intent is not None, "MISSING_CANDIDATE_REQUIRES_ORIGINAL_START_INTENT")
            self._journal(plan, reference).continuously_blocked_since(intent["original_fence"])
            self._retain_start_intent(plan, reference, "restore-start", intent["original_fence"])
        self._original_start_proof(plan, reference, old)
        self._docker("rename", self.rollback_name(plan), CONTAINER, timeout=30)
        self._docker("start", CONTAINER, timeout=60)
        self._original_admission(plan, reference)

    def verify_original(self, plan, reference):
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        from tools import deploy_live_container as clone
        self._retained(plan, reference)
        self._original_admission(plan, reference)
        clone._health(CONTAINER, "docker-health://configured", 60, 2.0, "docker")
        row = self._container()
        owner = owner_lock.inspect()
        need(row["Id"] == plan.evidence["original_id"] and row["Image"] == plan.evidence["original_image"]
             and config_fingerprint(row) == plan.evidence["original_config_sha256"]
             and owner["container_id"] == row["Id"] and owner["lock_inode"] == plan.evidence["owner_lock_inode"],
             "EXACT_ORIGINAL_RECOVERY_READBACK")
        self._journal(plan, reference).assert_restored()

    def terminal_result(self, plan, reference):
        path = self._path(plan, "result")
        if not os.path.lexists(path):
            return None
        result = a.document(install.read(path, 0, 0o400))
        need(set(result) == {"status", "scope_sha256", "teams_claim", "readback", "journal_admission"}
             and result["scope_sha256"] == plan.digest and result["teams_claim"] == reference,
             "DURABLE_RESULT_BINDING")
        restoration = result["journal_admission"]
        need(isinstance(restoration, dict) and restoration.get("status") == "original_admission_restored"
             and restoration.get("scope_sha256") == plan.digest
             and restoration.get("pin") == plan.evidence["journal_admission"]["pin"]
             and restoration.get("barriers") == plan.evidence["journal_admission"]["barriers"],
             "DURABLE_ADMISSION_RESTORATION")
        status = result["status"]
        need(status in ("ticket_core_release_verified", "ticket_core_rollback_verified"), "TERMINAL_STATUS")
        if status == "ticket_core_release_verified":
            proof = result["readback"]
            need(isinstance(proof, dict) and proof.get("image_id") == plan.evidence["candidate_image"]
                 and proof.get("child_readback", {}).get("selection_bindings_sha256") ==
                     plan.evidence["policy_state"]["selection_bindings_sha256"]
                 and proof.get("exclusive_owner", {}).get("container_id") == proof.get("container_id"),
                 "RETAINED_ACTUAL_CHILD_PROOF")
        else:
            need(result["readback"] is None, "ROLLBACK_RESULT")
        return status

    def record_result(self, plan, reference, status):
        need(status in ("ticket_core_release_verified", "ticket_core_rollback_verified"), "TERMINAL_STATUS")
        prior = self.terminal_result(plan, reference)
        if prior is not None:
            need(prior == status, "TERMINAL_RESULT_CONFLICT")
            return
        proof = getattr(self, "_verified_child", None) if status == "ticket_core_release_verified" else None
        need(status != "ticket_core_release_verified" or proof is not None, "ACTUAL_CHILD_PROOF_REQUIRED")
        self._record(plan, "result", dict(status=status, scope_sha256=plan.digest,
                                         teams_claim=reference, readback=proof,
                                          journal_admission=self._journal(plan, reference).assert_restored()))

    def native_readback(self, plan, reference):
        need(self.terminal_result(plan, reference) == "ticket_core_release_verified", "DURABLE_NATIVE_RESULT")
        return a.native_receipt(plan, reference)


def review_release(candidate, reviewed, rollback):
    host = TicketCoreReleaseHost(candidate, reviewed)
    plan = host.inspect()
    need(plan.rollback_sha == rollback, "EXACT_CURRENT_ROLLBACK_SOURCE")
    value = profile(plan)
    return dict(scope=plan.scope(), profile=value.material(), profile_sha256=value.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    need(isinstance(scope, dict) and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA, "EXACT_RELEASE_SCOPE")
    digest = _hash(scope)
    if os.path.lexists(p.LEDGER / (digest + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = TicketCoreReleaseHost(scope["source_sha"], scope["reviewed_sha"])
    admission(host.boundary_pins())
    owner = install.read(p.OWNER_POLICY, 0, 0o444)
    cfg = install.read(p.CONFIG, 0, 0o600)
    plan = build_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        rollback_sha=scope["rollback_sha"], owner_policy=owner, native_config=cfg, evidence=scope["observed"])
    need(plan.scope() == scope, "EXACT_BEFORE_SCOPE_BINDING")
    original = host._container()
    return (original["Id"] == plan.evidence["original_id"]
        and original["Image"] == plan.evidence["original_image"]
        and config_fingerprint(original) == plan.evidence["original_config_sha256"]
        and host._optional_container(host.rollback_name(plan)) is None
        and host._files(plan.evidence["registry_path"]) == plan.evidence["canonical_files"]
        and host._freeze() == plan.evidence["freeze_sha256"]
        and host._peers() == plan.evidence["protected_peers"]
        and policy_state(install.read(POLICY, 0, 0o444, maximum=131072)) == plan.evidence["policy_state"])


def _historical_context(plan, pins):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg = a.document(plan.native_config)
    need(install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy, "ORIGINAL_OWNER_POLICY_CHANGED")
    worker.TRUSTED = Path(__file__).parents[1]
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    verify_installed_policy()
    ports = dict(authenticator=authenticator, allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"], registered_profiles=(profile(plan),),
        allowed_components=frozenset({COMPONENT}),
        current_owner_identity=lambda tenant, oid: worker.active_owner(cfg, tenant, oid,
            capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))
    return RootObjectiveStore(), ports


def dispatch_release_handoff(pins, body, *, host_factory=None, context_factory=None):
    """Same retained offer, signed Owner claim, service handoff and terminal ledger."""
    admission(pins)
    need(set(body) == {"scope_sha256", "reference"} and _hex(body["scope_sha256"]), "HANDOFF_SCHEMA")
    a.reference_fields(body["reference"])
    host_factory = TicketCoreReleaseHost if host_factory is None else host_factory
    context_factory = _historical_context if context_factory is None else context_factory
    intent_path = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    row = None
    if os.path.lexists(intent_path):
        row = a.document(install.read(intent_path, 0, 0o400, maximum=2_000_000), 2_000_000)
        plan, reference = restore_intent(row)
        need(reference == body["reference"] and plan.digest == body["scope_sha256"], "EXACT_RETAINED_HANDOFF")
        host = host_factory(plan.source_sha, plan.reviewed_sha)
        host.plan = plan
        host._own_reference = reference
        store, ports = context_factory(plan, pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None and offer["scope"].get("action") == ACTION
             and _hash(offer["scope"]) == body["scope_sha256"], "EXACT_REVIEWED_PRODUCTION_OFFER")
        host = host_factory(offer["scope"]["source_sha"], offer["scope"]["reviewed_sha"])
        host._own_reference = body["reference"]
        plan = host.inspect()
        need(plan.scope() == offer["scope"] and profile(plan).material() == offer["profile"]
             and profile(plan).sha256 == offer["profile_sha256"], "CURRENT_REVIEW_CHANGED")
        store, ports = context_factory(plan, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"] == plan.scope()
         and offer["profile_sha256"] == profile(plan).sha256, "ORIGINAL_REVIEW_RETAINED")
    envelope = store._read(store._plan(body["reference"]["approval_id"]) / "verified-decision.json")["signed_envelope"]
    decision = SignedTicketCoreReleaseDecision(store=store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    reference, outcome = decision.retained(plan)
    need(reference == body["reference"], "ORIGINAL_SIGNED_OWNER_CLAIM")
    if outcome is None:
        if row is None:
            with host.lock():
                outcome = store.complete_expired_unattempted(approval_id=reference["approval_id"],
                    step_index=0, at=datetime.now(timezone.utc),
                    native_proof=lambda claim: exact_before_scope(plan.scope(), handoff_absent=False))
            if outcome is None:
                try:
                    outcome = transact(plan, host=host, decision=decision)
                except BaseException:
                    if host.terminal_result(plan, reference) != "ticket_core_rollback_verified":
                        raise
                    outcome = {"status": "ticket_core_rollback_verified", "scope_sha256": plan.digest}
        else:
            outcome = recover(row, host=host, decision=decision)
        if outcome["status"] == "ticket_core_rollback_verified":
            with host.lock():
                host.verify_original(plan, reference)
                raw = install.read(host._path(plan, "result"), 0, 0o400)
                need(host.terminal_result(plan, reference) == "ticket_core_rollback_verified", "EXACT_ROLLBACK_RECEIPT")
                outcome = store.complete_verified_rollback(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc), native_proof=lambda claim:
                    sha256(raw).hexdigest() if claim["claim_id"] == reference["claim_id"] else None)
    need(outcome["status"] in ("verified", "verified_not_started", "verified_rolled_back"), "CANONICAL_TERMINAL_RECEIPT")
    host.boundary_pins(execution=True)
    need(a.document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body, "HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
