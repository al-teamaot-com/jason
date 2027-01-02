"""Separately admitted production release of the actual Ticket Core consumer.

The old coordinated-release@1 and maintenance@2 grants do not select this
action. Source support is dormant until independent schema-3 admission and
the exact production@2 registration. Every replacement consumes the original
signed Owner plan and preserves the global freeze and canonical worker state.
The normal-policy code-only mode reuses this exact existing action/target with
an independently reviewed scope discriminator and immutable image/source offer.
The legacy policy-consumer mode and its active-freeze requirements are unchanged.
Neither mode grants standing release authority.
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



# Exactly one release boundary belongs to an immutable signed plan. Older
# freeze-bound intents retain their original wire shape and digest.
def release_boundary_valid(evidence, historical_fields):
    normal_fields = (set(historical_fields) - {"freeze_sha256"}) | {"release_policy_sha256"}
    return (isinstance(evidence, dict) and (
        (set(evidence) == set(historical_fields) and _hex(evidence["freeze_sha256"]))
        or (set(evidence) == normal_fields and _hex(evidence["release_policy_sha256"]))))


def release_boundary_scope(evidence):
    return ("retired-normal-release-policy-preserved" if "release_policy_sha256" in evidence
            else "preserved-active-exact-owner-scope-exception")


def observe_release_boundary(host):
    from implementation.kernel.signed_owner_release_v2 import read_retired_release_policy
    if read_retired_release_policy() is not None:
        return {"release_policy_sha256": repair_retired_policy()}
    return {"freeze_sha256": host._freeze()}


def verify_release_boundary(host, evidence, *, forward=False):
    # Recovery remains bound to the immutable retirement receipt and the
    # absence of the legacy freeze marker. A configured emergency freeze must
    # stop new promotion, never prevent the original signed rollback/readback.
    from implementation.kernel.signed_owner_release_v2 import (
        read_retired_release_policy, require_retired_release_mode)
    from tools.scoped_backport_native_host import FREEZE
    if forward:
        current = observe_release_boundary(host)
    elif "release_policy_sha256" in evidence:
        digest = read_retired_release_policy()
        require_retired_release_mode(FREEZE.parent, digest)
        current = {"release_policy_sha256": digest}
    else:
        # Historical receipt remains in the historical mode only.
        if read_retired_release_policy() is not None:
            return False
        current = {"freeze_sha256": host._freeze()}
    return current == {
        key: evidence[key] for key in ("freeze_sha256", "release_policy_sha256") if key in evidence
    }


def require_forward_release_boundary(host, plan):
    # Only normal new plans acquire the new forward guard. Historical active
    # freeze contracts already use the original exact retained exception.
    if "release_policy_sha256" in plan.evidence:
        need(verify_release_boundary(host, plan.evidence, forward=True),
             "NORMAL_RELEASE_POLICY_FORWARD_CHANGED")


def _verify_repaired_core_policy_source(git, original, candidate, reviewed, read_hash):
    """Retain the actual two-feature repaired Core as the rollback identity.

    The protected integration tree contains additional JSON worker changes;
    it is not falsely presented as identical to the repaired projection.
    """
    from tools import owner_objective_json_registry_alignment as alignment
    rollback = source_revision(original)
    need(rollback == alignment.LEGACY_REPAIRED_TICKET_SOURCE,
         "EXACT_REPAIRED_CORE_POLICY_ROLLBACK")
    alignment._verify_legacy_ticket_source(git, rollback, reviewed)
    # The original private overlay was independently reviewed against these
    # two protected commits. Require both to be ancestors of the independently
    # reviewed candidate tree; do not require a private projection merge.
    review = json.loads(git("show", alignment.LEGACY_REPAIRED_TICKET_REVIEW + ":" +
                            alignment.LEGACY_REPAIRED_TICKET_REVIEW_PATH))
    for key in ("reviewed_feature_sha", "bounded_feature_sha"):
        feature = review["reviewed_projection"][key]
        need(_hex(feature, 40), "EXACT_PROTECTED_CORE_REPAIR_FEATURE")
        git("merge-base", "--is-ancestor", feature, reviewed)
    need(git("rev-parse", candidate + "^{tree}") == git("rev-parse", reviewed + "^{tree}"),
         "EXACT_REVIEWED_POLICY_CONSUMER_TREE")
    for path, row in review["reviewed_files"].items():
        # These exact runtime files, not test-only files, are present in the
        # repaired image and must still match its reviewed projection.
        if path.startswith("implementation/autonomous_remediation/test_") or "/tests/" in path:
            continue
        need(read_hash(original["Id"], path) == row["after_sha256"],
             "ACTUAL_REPAIRED_CORE_SOURCE_PARITY")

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
            global_freeze=release_boundary_scope(self.evidence),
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
    need(release_boundary_valid(evidence, fields), "EXACT_EVIDENCE")
    if "release_policy_sha256" in evidence:
        # New consumer reviews use the exact protected source itself, not the
        # distinct private repair-projection contract or an arbitrary ancestor.
        from tools import owner_objective_json_registry_alignment as alignment
        need(source_sha == reviewed_sha and rollback_sha == alignment.LEGACY_REPAIRED_TICKET_SOURCE,
             "EXACT_NORMAL_POLICY_CONSUMER_SOURCE")
    need(_hex(evidence["original_id"])
         and all(_hex(evidence[key]) for key in ("original_config_sha256", "candidate_config_sha256",
                     "staged_image_offer_sha256"))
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
        + ("Exact Owner approval; normal release policy remains unchanged. " if "release_policy_sha256" in e
           else "Exact Owner exception; global freeze stays active. ")
        + "Pause ALL new governed requests; "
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
    return _transact(plan, host=host, decision=decision, validate=validate_plan,
                     decision_type=SignedTicketCoreReleaseDecision, intent=retained_intent)


def _transact(plan, *, host, decision, validate, decision_type, intent):
    """Shared Core transaction; exact domain wrappers select validators."""
    validate(plan)
    need(type(decision) is decision_type, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host.retain_intent(intent(plan, reference))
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
    return _recover(row, host=host, decision=decision, restore=restore_intent,
                    decision_type=SignedTicketCoreReleaseDecision)


def _recover(row, *, host, decision, restore, decision_type):
    """Only verify or restore the original claimed transaction; never redispatch."""
    plan, reference = restore(row)
    need(type(decision) is decision_type, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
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


def verify_policy_consumer_holds(raw, proof):
    """Prove the loaded child enforces the exact reviewed static holds.

    Additional dynamic holds are retained; malformed, missing or conflicting
    static ticket/company pairs are never considered ready.
    """
    expected = {}
    for row in json.loads(raw)["entries"]:
        ctx = row["selector_context"]
        need(isinstance(ctx, dict), "EXACT_POLICY_CONSUMER_HOLD")
        if "legacy_ticket_hold" not in ctx:
            continue
        need(ctx["legacy_ticket_hold"] == "true" and ctx.get("target_type") == "ticket",
             "EXACT_POLICY_CONSUMER_HOLD")
        ids = (row["target_id"], row["client_id"])
        need(all(isinstance(v, str) and re.fullmatch(r"[1-9][0-9]{0,18}", v) for v in ids),
             "EXACT_POLICY_CONSUMER_HOLD")
        target, client = map(int, ids)
        need(expected.get(target, client) == client, "EXACT_POLICY_CONSUMER_HOLD")
        expected[target] = client
    holds = proof.get("ticket_holds")
    need(isinstance(holds, list) and all(isinstance(row, list) and len(row) == 2
            and all(type(v) is int and v > 0 for v in row) for row in holds)
         and holds == sorted(holds) and len({row[0] for row in holds}) == len(holds)
         and proof.get("held_ticket_count") == len(holds)
         and proof.get("ticket_holds_sha256") == _hash(holds)
         and all(dict(holds).get(target) == client for target, client in expected.items()),
         "ACTUAL_POLICY_CONSUMER_HOLDS")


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
            need(journal.exact_container_absent(result.stderr, name), "CONTAINER_LOOKUP_UNCERTAIN")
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

    def _candidate(self, boundary=None):
        from tools import scoped_backport_coordinated_host as existing
        offer = existing.active_staged_offer()
        need(isinstance(offer, dict), "EXISTING_ROOT_STAGED_RUNTIME_IMAGE_REQUIRED")
        manifest = offer["manifest"]
        if boundary is not None and "release_policy_sha256" in boundary:
            need(manifest.get("schema_version") == "3.0"
                 and manifest.get("release_policy_sha256") == boundary["release_policy_sha256"],
                 "EXACT_STAGED_NORMAL_RELEASE_POLICY")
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
        boundary = observe_release_boundary(self)
        if "release_policy_sha256" in boundary:
            def installed_hash(container_id, path):
                full = "/app/" + path
                raw = self._docker("exec", "--user", "1000:1000", container_id,
                                   "sha256sum", full, timeout=15).decode().split()
                need(len(raw) == 2 and raw[1] == full and _hex(raw[0]), "EXACT_REPAIRED_FILE_HASH")
                return raw[0]
            _verify_repaired_core_policy_source(install.git, original, self.candidate,
                                                self.reviewed, installed_hash)
        image, offer_hash = self._candidate(boundary)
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
            **boundary, policy_state=policy_state(install.read(POLICY, 0, 0o444, maximum=131072)),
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
        need(verify_release_boundary(self, plan.evidence), "GLOBAL_FREEZE_CHANGED")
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
        if type(plan) is TicketCoreReleasePlan:
            require_forward_release_boundary(self, plan)
        fence = self._drain_ticket_core(plan, reference)
        if type(plan) is TicketCoreReleasePlan:
            require_forward_release_boundary(self, plan)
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
        barrier = self._journal(plan, reference)
        if type(plan) is TicketCoreReleasePlan and "release_policy_sha256" in plan.evidence:
            # Readback of an already restored candidate is not a fresh release.
            try:
                barrier.assert_restored()
            except PermissionError:
                require_forward_release_boundary(self, plan)
            else:
                return
        barrier.resume()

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
        require_forward_release_boundary(self, plan)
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
        if "release_policy_sha256" in plan.evidence:
            raw = install.read(POLICY, 0, 0o444, maximum=131072)
            need(policy_state(raw) == plan.evidence["policy_state"], "REVIEWED_POLICY_CHANGED")
            verify_policy_consumer_holds(raw, proof)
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
    from implementation.kernel.signed_owner_release_v2 import read_retired_release_policy
    if read_retired_release_policy() is not None and candidate != reviewed:
        return repair_review_release(candidate, reviewed, rollback)
    host = TicketCoreReleaseHost(candidate, reviewed)
    plan = host.inspect()
    need(plan.rollback_sha == rollback, "EXACT_CURRENT_ROLLBACK_SOURCE")
    value = profile(plan)
    return dict(scope=plan.scope(), profile=value.material(), profile_sha256=value.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    if isinstance(scope, dict) and scope.get("release_kind") in REPAIR_ARTIFACT_PROFILES:
        return repair_exact_before_scope(scope, handoff_absent=handoff_absent)
    need(isinstance(scope, dict) and "release_kind" not in scope, "UNKNOWN_CORE_RELEASE_KIND")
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
        and verify_release_boundary(host, plan.evidence, forward=True)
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
    # Route by the retained exact reviewed scope, never by caller mode. Legacy
    # transactions and their recovery continue to use the original verifier.
    admission(pins)
    need(set(body) == {"scope_sha256", "reference"} and _hex(body["scope_sha256"]), "HANDOFF_SCHEMA")
    intent = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    if os.path.lexists(intent):
        row = a.document(install.read(intent, 0, 0o400, maximum=2_000_000), 2_000_000)
        scope = row["scope"]
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None, "EXACT_REVIEWED_PRODUCTION_OFFER")
        scope = offer["scope"]
    need(_hash(scope) == body["scope_sha256"] and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA, "EXACT_RETAINED_ACTION_SCOPE")
    if scope.get("release_kind") in REPAIR_ARTIFACT_PROFILES:
        return repair_dispatch_release_handoff(pins, body, host_factory=host_factory,
                                               context_factory=context_factory)
    need("release_kind" not in scope, "UNKNOWN_CORE_RELEASE_KIND")
    return _dispatch_release_handoff(pins, body, host_factory=host_factory,
        context_factory=context_factory, require_admission=admission, action=ACTION,
        restore=restore_intent, build_profile=profile, decision_type=SignedTicketCoreReleaseDecision,
        before_scope=exact_before_scope, transact_release=transact, recover_release=recover)


def _dispatch_release_handoff(pins, body, *, host_factory=None, context_factory=None,
        require_admission, action, restore, build_profile, decision_type,
        before_scope, transact_release, recover_release):
    """Same retained offer, signed Owner claim, service handoff and terminal ledger.

    Only the independently routed literal domain wrapper selects these callbacks;
    the handoff body remains exactly scope digest and original claim reference.
    """
    require_admission(pins)
    need(set(body) == {"scope_sha256", "reference"} and _hex(body["scope_sha256"]), "HANDOFF_SCHEMA")
    a.reference_fields(body["reference"])
    host_factory = TicketCoreReleaseHost if host_factory is None else host_factory
    context_factory = _historical_context if context_factory is None else context_factory
    intent_path = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    row = None
    if os.path.lexists(intent_path):
        row = a.document(install.read(intent_path, 0, 0o400, maximum=2_000_000), 2_000_000)
        plan, reference = restore(row)
        need(reference == body["reference"] and plan.digest == body["scope_sha256"], "EXACT_RETAINED_HANDOFF")
        host = host_factory(plan.source_sha, plan.reviewed_sha)
        host.plan = plan
        host._own_reference = reference
        store, ports = context_factory(plan, pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None and offer["scope"].get("action") == action
             and _hash(offer["scope"]) == body["scope_sha256"], "EXACT_REVIEWED_PRODUCTION_OFFER")
        host = host_factory(offer["scope"]["source_sha"], offer["scope"]["reviewed_sha"])
        host._own_reference = body["reference"]
        plan = host.inspect()
        need(plan.scope() == offer["scope"] and build_profile(plan).material() == offer["profile"]
             and build_profile(plan).sha256 == offer["profile_sha256"], "CURRENT_REVIEW_CHANGED")
        store, ports = context_factory(plan, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"] == plan.scope()
         and offer["profile_sha256"] == build_profile(plan).sha256, "ORIGINAL_REVIEW_RETAINED")
    envelope = store._read(store._plan(body["reference"]["approval_id"]) / "verified-decision.json")["signed_envelope"]
    decision = decision_type(store=store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    reference, outcome = decision.retained(plan)
    need(reference == body["reference"], "ORIGINAL_SIGNED_OWNER_CLAIM")
    if outcome is None:
        if row is None:
            with host.lock():
                outcome = store.complete_expired_unattempted(approval_id=reference["approval_id"],
                    step_index=0, at=datetime.now(timezone.utc),
                    native_proof=lambda claim: before_scope(plan.scope(), handoff_absent=False))
            if outcome is None:
                try:
                    outcome = transact_release(plan, host=host, decision=decision)
                except BaseException:
                    if host.terminal_result(plan, reference) != "ticket_core_rollback_verified":
                        raise
                    outcome = {"status": "ticket_core_rollback_verified", "scope_sha256": plan.digest}
        else:
            outcome = recover_release(row, host=host, decision=decision)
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


# Normal-mode code-only repair of the same independently admitted Ticket Core.
from typing import Mapping
from io import BytesIO
import tarfile
import sqlite3
from io import BytesIO
import re
import tarfile
from typing import Mapping

REPAIR_ARTIFACT_TARGET = "jason-pmv4-ticket-core"
REPAIR_ARTIFACT_PROFILE = "ticket-core-code-repair-v1"
REPAIR_ARTIFACT_SOURCE = "implementation/autonomous_remediation/autotask_queue_source.py"
REPAIR_ARTIFACT_TEST = "implementation/autonomous_remediation/test_autotask_queue_source.py"
# Initial narrow reviewed repair scope, not permission to replace arbitrary
# Ticket Core source, Runtime, JSON registry, configuration or credentials.
REPAIR_ARTIFACT_PATHS = (REPAIR_ARTIFACT_SOURCE, REPAIR_ARTIFACT_TEST)
REPAIR_ARTIFACT_V2_PROFILE = "ticket-core-code-repair-v2"
REPAIR_ARTIFACT_WORKER_PATHS = (
    "implementation/runtime_service/src/jason_runtime/autonomy_worker_runtime.py",
    "implementation/runtime_service/tests/test_autonomy_worker_runtime.py",
)
REPAIR_ARTIFACT_V2_PATHS = REPAIR_ARTIFACT_PATHS + REPAIR_ARTIFACT_WORKER_PATHS
# A distinct historical repair profile, not a relaxation of either prior
# queue-only or bounded-worker overlay. Exact reviewed/source identities are
# pinned here; caller-selected historical bases or file scopes are forbidden.
REPAIR_LOWDISK_PROFILE = "ticket-core-lowdisk-backupiq-repair-v1"
REPAIR_LOWDISK_PATHS = (
    *REPAIR_ARTIFACT_PATHS,
    REPAIR_ARTIFACT_WORKER_PATHS[0],
    "implementation/runtime_service/src/jason_runtime/low_disk_analysis.py",
    REPAIR_ARTIFACT_WORKER_PATHS[1],
)
REPAIR_LOWDISK_ROLLBACK = "1ac4868799804c0f42183832768742141899a6cc"
REPAIR_LOWDISK_FEATURE = "6b4d1ecfdb308e7f442591fd9d84fd7493f677bc"
REPAIR_LOWDISK_FEATURE_PARENT1 = "ee4daa31f4cebc549eb3fdcb06efd2c0a68c071c"
REPAIR_LOWDISK_FEATURE_PARENT2 = "b2d01815228535911069f39a08b63141afa9339e"
REPAIR_LOWDISK_TREE = "386889eb50070226cb235b6e5550a39abe9ca466"
REPAIR_LOWDISK_PATCH = "8297f7aac6e7c6bf9df4b07cd2cd1b36a09f11c6fb47a8d4e7b5806eb19ea773"
REPAIR_LOWDISK_FEATURE_PATCH = "149c60c7e2ef1941a0e26f60f258efb9a0f2a8db9c0932609b9cc77d43dc43ad"
# Corrected non-C evidence projection: preserve historical v1 admission and
# signed recovery unchanged. This is the same native action and five paths;
# the old projection is source provenance only, never another image release.
REPAIR_LOWDISK_CORRECTED_PROFILE = "ticket-core-lowdisk-backupiq-repair-v2"
REPAIR_LOWDISK_CORRECTED_TREE = "0b58f63a39091904c42372f669cb8b62e328a933"
REPAIR_LOWDISK_CORRECTED_PATCH = "0cdbd963506cf910372659492948f2ca51f29848c91283df51c3e6a48d7fc8eb"
REPAIR_LOWDISK_CORRECTION = "6a61438ce19ca90bf8acd663a40b52851e8f8d38"
REPAIR_LOWDISK_CORRECTION_PARENT = "588f2eeaa48d6fad03a5788735656e9fa15b11a7"
REPAIR_LOWDISK_CORRECTION_ACCEPTED = "2dfe49db296c06789316caa1030fcb3f829cdfbf"
REPAIR_LOWDISK_CORRECTION_FEATURE_PATCH = "6afb98b39c3ace6579dbcad1b156a6df567b1f20e3d33204addbd99793169f35"
REPAIR_LOWDISK_CORRECTION_PROJECTION_PATCH = "c1d806f0a9e95a43e94458e3cbaad865fb9d5ee79ad45f52aab5a4e9d53f806d"
REPAIR_LOWDISK_CORRECTED_PROVENANCE = (
    "historical_projection_sha", "historical_projection_ref",
)
REPAIR_ARTIFACT_PROFILES = (REPAIR_ARTIFACT_PROFILE, REPAIR_ARTIFACT_V2_PROFILE,
                            REPAIR_LOWDISK_PROFILE, REPAIR_LOWDISK_CORRECTED_PROFILE)
REPAIR_V2_FEATURE_PATHS = REPAIR_ARTIFACT_WORKER_PATHS + (
    "tools/owner_objective_journal_admission.py",
    "tools/tests/test_owner_objective_journal_admission.py",
)
REPAIR_V2_PROVENANCE = (
    "queue_projection_sha", "queue_projection_patch_sha256",
    "bounded_feature_sha", "bounded_feature_patch_sha256",
    "bounded_projection_patch_sha256",
)
REPAIR_ARTIFACT_MAX_LAYER_BYTES = 2_000_000
REPAIR_ARTIFACT_LABELS = ("org.opencontainers.image.revision", "com.teamaot.jason.source_revision")


def repair_artifact_need(value, code):
    if not value:
        raise PermissionError("TICKET_CORE_CODE_REPAIR_" + code)


def repair_artifact_paths(profile):
    repair_artifact_need(profile in REPAIR_ARTIFACT_PROFILES, "UNKNOWN_REPAIR_PROFILE")
    if profile in (REPAIR_LOWDISK_PROFILE, REPAIR_LOWDISK_CORRECTED_PROFILE):
        return REPAIR_LOWDISK_PATHS
    return REPAIR_ARTIFACT_V2_PATHS if profile == REPAIR_ARTIFACT_V2_PROFILE else REPAIR_ARTIFACT_PATHS


def repair_artifact_parent_paths(paths):
    parents = set()
    for path in paths:
        parts = ("app/" + path).split("/")[:-1]
        parents.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return parents


def repair_artifact_digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def repair_artifact__sha(value, size=64):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % size, value) is not None


def repair_artifact__image(value):
    return isinstance(value, str) and value.startswith("sha256:") and repair_artifact__sha(value[7:])


def repair_artifact_check_source_files(before: Mapping[str, bytes], after: Mapping[str, bytes],
                       expected: Mapping[str, Mapping], *, profile=REPAIR_ARTIFACT_PROFILE) -> dict:
    """Check the actual Core projection against exact protected review hashes.

    The protected review authorizes the exact two source blob pairs, not a
    caller-selected path or a mutable branch. The native source-admission
    phase also independently validates the exact projection commit, ancestry,
    complete changed-file list, and the original merged feature's patch.
    """
    paths = repair_artifact_paths(profile)
    repair_artifact_need(set(before) == set(after) == set(expected) == set(paths), "EXACT_SOURCE_SCOPE")
    verified = {}
    for path in paths:
        a, b, row = before[path], after[path], expected[path]
        repair_artifact_need(type(a) is bytes and type(b) is bytes and
             0 < len(a) <= REPAIR_ARTIFACT_MAX_LAYER_BYTES and 0 < len(b) <= REPAIR_ARTIFACT_MAX_LAYER_BYTES, "SOURCE_BOUND")
        repair_artifact_need(isinstance(row, Mapping) and set(row) == {"before_sha256", "after_sha256", "uid", "gid", "mode"}
             and repair_artifact__sha(row["before_sha256"]) and repair_artifact__sha(row["after_sha256"])
             and row["before_sha256"] != row["after_sha256"]
             and type(row["uid"]) is int and row["uid"] == 0
             and type(row["gid"]) is int and row["gid"] in (0, 1000)
             and type(row["mode"]) is int and row["mode"] in (0o644, 0o640, 0o444, 0o440),
             "EXACT_REVIEWED_FILE")
        repair_artifact_need(repair_artifact_digest(a) == row["before_sha256"] and repair_artifact_digest(b) == row["after_sha256"],
             "REVIEWED_CONTENT_MISMATCH")
        verified[path] = dict(row)
    return verified


def repair_artifact_verify_image_configuration(original: Mapping, candidate: Mapping,
                               *, candidate_sha: str) -> str:
    """The image must be a single exact overlay on the *current Core* image.

    Image configuration (including entrypoint, healthcheck and environment)
    must stay byte-for-byte equivalent, except two exact revision labels.
    The separate live container clone contract binds unchanged mounts,
    environment, worker process, resource limits and all protected peers.
    """
    repair_artifact_need(repair_artifact__sha(candidate_sha, 40), "REVISION")
    repair_artifact_need(repair_artifact__image(original.get("Id")) and repair_artifact__image(candidate.get("Id"))
         and original["Id"] != candidate["Id"], "EXACT_DISTINCT_IMAGES")
    for key in ("Architecture", "Os", "Variant"):
        repair_artifact_need(original.get(key) == candidate.get(key), "IMAGE_PLATFORM")
    old = original.get("RootFS") or {}
    new = candidate.get("RootFS") or {}
    repair_artifact_need(old.get("Type") == new.get("Type") == "layers", "IMAGE_ROOTFS_TYPE")
    before, after = old.get("Layers"), new.get("Layers")
    repair_artifact_need(isinstance(before, list) and before and isinstance(after, list)
         and all(repair_artifact__image(v) for v in before + after)
         and len(after) == len(before) + 1 and after[:-1] == before,
         "EXACT_ONE_DERIVED_LAYER")
    a, b = original.get("Config"), candidate.get("Config")
    repair_artifact_need(isinstance(a, Mapping) and isinstance(b, Mapping), "IMAGE_CONFIG")
    repair_artifact_need({k:v for k,v in a.items() if k != "Labels"} ==
         {k:v for k,v in b.items() if k != "Labels"}, "IMAGE_CONFIG_CHANGED")
    old_labels, new_labels = a.get("Labels") or {}, b.get("Labels") or {}
    repair_artifact_need(isinstance(old_labels, Mapping) and isinstance(new_labels, Mapping), "IMAGE_LABELS")
    expected = {**old_labels, **{key: candidate_sha for key in REPAIR_ARTIFACT_LABELS}}
    repair_artifact_need(dict(new_labels) == expected, "IMAGE_LABELS_CHANGED")
    return after[-1]


def repair_artifact_verify_layer(raw: bytes, *, layer_diff_id: str, files: Mapping[str, Mapping],
                 original_directories: Mapping[str, Mapping] | None = None,
                 profile=REPAIR_ARTIFACT_PROFILE) -> dict:
    """Verify the uncompressed OCI/Docker layer, without extracting anything.

    No whiteouts, links, extended attributes, arbitrary paths, additional
    payloads or changed file ownership/mode. Reject unknown tar metadata.
    The root review may obtain layer bytes from the exact already-built local
    image via the existing private artifact custody; never upload an image.
    """
    repair_artifact_need(type(raw) is bytes and 0 < len(raw) <= REPAIR_ARTIFACT_MAX_LAYER_BYTES
         and repair_artifact__image(layer_diff_id) and repair_artifact_digest(raw) == layer_diff_id[7:], "LAYER_DIGEST")
    paths = repair_artifact_paths(profile)
    repair_artifact_need(set(files) == set(paths), "EXACT_LAYER_SCOPE")
    wanted = {"app/" + path: row for path, row in files.items()}
    parents = set()
    for name in wanted:
        parts = name.split("/")[:-1]
        parents.update("/".join(parts[:i]) for i in range(1,len(parts)+1))
    original_directories = {} if original_directories is None else original_directories
    repair_artifact_need(isinstance(original_directories, Mapping) and set(original_directories) <= parents,
         "EXACT_PARENT_SCOPE")
    seen = set()
    actual = {}
    last_payload_end = 0
    try:
        with tarfile.open(fileobj=BytesIO(raw), mode="r:") as tar:
            for member in tar:
                last_payload_end = max(last_payload_end, member.offset_data + ((member.size + 511)//512)*512)
                name = member.name
                # OCI tar paths may have a trailing slash only on directories.
                if member.isdir():
                    name = name.rstrip("/")
                repair_artifact_need(name not in seen and name and not name.startswith("/")
                     and not any(x in ("", ".", "..") for x in name.split("/"))
                     and not member.pax_headers and not member.linkname,
                     "UNTRUSTED_LAYER_ENTRY")
                seen.add(name)
                if member.isdir():
                    # Build engines can emit existing parent entries. Permit
                    # them only when root-observed original metadata is exact;
                    # arbitrary parent creation or mode changes deny.
                    row = original_directories.get(name)
                    repair_artifact_need(name in parents and isinstance(row, Mapping)
                         and set(row) == {"uid", "gid", "mode"}
                         and member.uid == row["uid"] and member.gid == row["gid"]
                         and member.mode == row["mode"] and member.size == 0,
                         "LAYER_DIRECTORY_CHANGE")
                    continue
                repair_artifact_need(member.isfile() and name in wanted, "UNREVIEWED_LAYER_ENTRY")
                row = wanted[name]
                repair_artifact_need(member.uid == row["uid"] and member.gid == row["gid"]
                     and member.mode == row["mode"] and 0 < member.size <= REPAIR_ARTIFACT_MAX_LAYER_BYTES,
                     "LAYER_FILE_METADATA")
                f = tar.extractfile(member)
                repair_artifact_need(f is not None, "LAYER_PAYLOAD")
                data = f.read(REPAIR_ARTIFACT_MAX_LAYER_BYTES+1)
                repair_artifact_need(len(data) == member.size and repair_artifact_digest(data) == row["after_sha256"],
                     "LAYER_FILE_HASH")
                actual[name[4:]] = repair_artifact_digest(data)
    except (tarfile.TarError, OSError, ValueError) as exc:
        raise PermissionError("TICKET_CORE_CODE_REPAIR_LAYER_INVALID") from exc
    repair_artifact_need(set(actual) == set(paths), "MISSING_LAYER_FILE")
    repair_artifact_need(len(raw)-last_payload_end >= 1024 and not any(raw[last_payload_end:]), "UNREVIEWED_LAYER_TRAILING_DATA")
    return actual


def repair_artifact__stamp(value):
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        repair_artifact_need(d.tzinfo is not None, "AWARE_SCAN_TIMESTAMP")
        return d.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise PermissionError("TICKET_CORE_CODE_REPAIR_SCAN_TIMESTAMP") from exc


def repair_artifact_verify_live_scans(*, started_at: str, observed_at: str, scans: list[Mapping],
                      before_owner: Mapping, after_owner: Mapping,
                      candidate_container_id: str, owner_lock_inode: int) -> dict:
    """Do not certify the old worker's scan or a healthy container.

    The native host reads the canonical SQLite ledger in query_only mode.
    Existing kernel-owner inspection is repeated around the read. A later
    complete scan can be quiet, but when work was eligible it must have a
    recorded selection or independently explained disposition; no deliberate
    replay of a provider job is part of deployment verification.
    """
    start, now = repair_artifact__stamp(started_at), repair_artifact__stamp(observed_at)
    repair_artifact_need(start < now and repair_artifact__sha(candidate_container_id)
         and type(owner_lock_inode) is int and owner_lock_inode > 0,
         "LIVE_SCOPE")
    repair_artifact_need(isinstance(before_owner, Mapping) and isinstance(after_owner, Mapping)
         and before_owner == after_owner and type(before_owner.get("lock_owner_pid")) is int
         and before_owner["lock_owner_pid"] > 1
         and before_owner.get("container_id") == candidate_container_id
         and before_owner.get("lock_inode") == owner_lock_inode
         and before_owner.get("unique_owner") is True
         and before_owner.get("exclusive_owner_count") == 1,
         "EXCLUSIVE_WORKER_CHANGED")
    repair_artifact_need(isinstance(scans,list) and len(scans) == 2, "TWO_DISTINCT_SCANS")
    fields = {"scanned_at","pages_traversed","evaluated","eligible","selected"}
    times=[]
    for row in scans:
        repair_artifact_need(isinstance(row, Mapping) and set(row)==fields, "EXACT_SCAN_EVIDENCE")
        t = repair_artifact__stamp(row["scanned_at"])
        repair_artifact_need(start < t <= now, "NOT_FRESH_CANDIDATE_SCAN")
        for key in fields-{"scanned_at"}:
            repair_artifact_need(type(row[key]) is int and row[key] >= 0, "MALFORMED_SCAN_COUNTS")
        repair_artifact_need(row["pages_traversed"] > 0 and
             row["selected"] <= row["eligible"] <= row["evaluated"], "INCOMPLETE_SCAN")
        times.append(t)
    repair_artifact_need(times[0] < times[1], "DUPLICATE_OR_UNORDERED_SCANS")
    selected = any(row["selected"] > 0 for row in scans)
    quiet = all(row["eligible"] == 0 for row in scans)
    # Two complete scans prove the queue reader is running, not that eligible
    # work is admitted. This narrow release has no independently corroborated
    # disposition input; fail closed if eligible work never gets selected.
    repair_artifact_need(quiet or selected, "ELIGIBLE_WORK_NOT_SELECTED")
    return {"status":"verified_candidate_scans","scans":[dict(x) for x in scans],
            "exclusive_owner":dict(after_owner),
            "selected_work_observed":selected, "quiet_queue":quiet}


def repair_artifact_validate_offer(value: Mapping) -> dict:
    """Exact private artifact offer. The protected review stores its digest.

    An al-owned offer is only data, never authority; the root review must
    verify its complete hash against the protected-main review file.
    """
    fields={"schema_version","profile","target","candidate_sha","rollback_sha",
            "reviewed_feature_sha","projection_ref","patch_sha256","feature_patch_sha256",
            "base_image","candidate_image","layer_diff_id","files","original_directories",
            "production_authority"}
    repair_artifact_need(isinstance(value, Mapping), "OFFER_SCHEMA")
    paths = repair_artifact_paths(value.get("profile"))
    v2 = value.get("profile") == REPAIR_ARTIFACT_V2_PROFILE
    corrected = value.get("profile") == REPAIR_LOWDISK_CORRECTED_PROFILE
    if v2:
        fields.update(REPAIR_V2_PROVENANCE)
    if corrected:
        fields.update(REPAIR_LOWDISK_CORRECTED_PROVENANCE)
    repair_artifact_need(set(value)==fields, "OFFER_SCHEMA")
    v=dict(value)
    repair_artifact_need(v["schema_version"]==("2.0" if v2 or corrected else "1.0") and v["target"]==REPAIR_ARTIFACT_TARGET
         and v["production_authority"] is False and
         all(repair_artifact__sha(v[k],40) for k in ("candidate_sha","rollback_sha","reviewed_feature_sha"))
         and v["candidate_sha"]!=v["rollback_sha"]
         and all(repair_artifact__sha(v[k]) for k in ("patch_sha256","feature_patch_sha256"))
         and all(repair_artifact__image(v[k]) for k in ("base_image","candidate_image","layer_diff_id"))
         and v["base_image"]!=v["candidate_image"]
         and isinstance(v["projection_ref"],str)
         and re.fullmatch(r"refs/heads/prep/[a-z0-9-]{5,100}",v["projection_ref"]), "EXACT_OFFER")
    if v2:
        repair_artifact_need(all(repair_artifact__sha(v[k],40) for k in
            ("queue_projection_sha","bounded_feature_sha"))
            and all(repair_artifact__sha(v[k]) for k in REPAIR_V2_PROVENANCE
                if k.endswith("_sha256"))
            and len({v[k] for k in ("rollback_sha","queue_projection_sha","candidate_sha",
                                   "reviewed_feature_sha","bounded_feature_sha")})==5,
            "EXACT_V2_PROVENANCE")
    if v["profile"] == REPAIR_LOWDISK_PROFILE:
        repair_artifact_need(v["rollback_sha"] == REPAIR_LOWDISK_ROLLBACK
            and v["reviewed_feature_sha"] == REPAIR_LOWDISK_FEATURE
            and v["patch_sha256"] == REPAIR_LOWDISK_PATCH
            and v["feature_patch_sha256"] == REPAIR_LOWDISK_FEATURE_PATCH,
            "EXACT_LOWDISK_HISTORICAL_PROVENANCE")
    if corrected:
        repair_artifact_need(
            v["rollback_sha"] == REPAIR_LOWDISK_ROLLBACK
            and v["reviewed_feature_sha"] == REPAIR_LOWDISK_FEATURE
            and v["patch_sha256"] == REPAIR_LOWDISK_CORRECTED_PATCH
            and v["feature_patch_sha256"] == REPAIR_LOWDISK_FEATURE_PATCH
            and repair_artifact__sha(v["historical_projection_sha"],40)
            and len({v["historical_projection_sha"],v["candidate_sha"],v["rollback_sha"],
                     v["reviewed_feature_sha"],REPAIR_LOWDISK_CORRECTION})==5
            and isinstance(v["historical_projection_ref"],str)
            and re.fullmatch(r"refs/heads/prep/[a-z0-9-]{5,100}",v["historical_projection_ref"])
            and v["historical_projection_ref"] != v["projection_ref"],
            "EXACT_LOWDISK_CORRECTED_PROVENANCE")
    repair_artifact_need(isinstance(v["files"],Mapping) and set(v["files"])==set(paths), "EXACT_OFFER_FILES")
    # Full reviewed file hashes and metadata are validated again by the root
    # source and layer validators, from actual Git and image data.
    for row in v["files"].values():
        repair_artifact_need(isinstance(row,Mapping) and set(row)=={"before_sha256","after_sha256","uid","gid","mode"}
             and repair_artifact__sha(row["before_sha256"]) and repair_artifact__sha(row["after_sha256"])
             and row["before_sha256"]!=row["after_sha256"]
             and type(row["uid"]) is int and row["uid"]==0
             and type(row["gid"]) is int and row["gid"] in (0,1000)
             and type(row["mode"]) is int and row["mode"] in (0o644,0o640,0o444,0o440),
             "OFFER_FILE_METADATA")
    parents=repair_artifact_parent_paths(paths)
    repair_artifact_need(isinstance(v["original_directories"],Mapping)
         and set(v["original_directories"])==parents, "ORIGINAL_PARENT_METADATA")
    for row in v["original_directories"].values():
        repair_artifact_need(isinstance(row,Mapping) and set(row)=={"uid","gid","mode"}
             and type(row["uid"]) is int and row["uid"]==0
             and type(row["gid"]) is int and row["gid"] in (0,1000)
             and type(row["mode"]) is int and row["mode"] in (0o755,0o2755,0o750,0o2750),
             "ORIGINAL_PARENT_CUSTODY")
    return v


def repair_artifact_patch_edits(raw: bytes, *, paths=REPAIR_ARTIFACT_PATHS) -> tuple[tuple[bytes, tuple[bytes,...]], ...]:
    """Compare exact changed lines per file; ignore only hunk locations.

    Both full binary patch SHA256 values are independently bound in the offer.
    The candidate file pairs are also bound by content hashes. This check
    forbids transplanting additional source edits from protected main.
    """
    repair_artifact_need(type(raw) is bytes and 0<len(raw)<=REPAIR_ARTIFACT_MAX_LAYER_BYTES, "PATCH_SIZE")
    entries=[]
    for line in raw.splitlines():
        if line.startswith(b"diff --git a/"):
            match=re.fullmatch(rb"diff --git a/([^ ]+) b/([^ ]+)",line)
            repair_artifact_need(match is not None and match[1]==match[2], "PATCH_FILE")
            entries.append((match[1],[]))
        elif line.startswith((b"index ",b"--- a/",b"+++ b/",b"@@ ",b" ",b"\\ No newline at end of file")):
            continue
        else:
            repair_artifact_need(entries and (line.startswith(b"+") or line.startswith(b"-")), "PATCH_NON_TEXT_CHANGE")
            entries[-1][1].append(line)
    repair_artifact_need(tuple(path.decode("ascii") for path,_ in entries)==paths and all(lines for _,lines in entries),
         "PATCH_EXACT_FILES")
    return tuple((path,tuple(lines)) for path,lines in entries)

from types import SimpleNamespace
repair_artifact=SimpleNamespace(TARGET=REPAIR_ARTIFACT_TARGET, PROFILE=REPAIR_ARTIFACT_PROFILE, SOURCE=REPAIR_ARTIFACT_SOURCE, TEST=REPAIR_ARTIFACT_TEST, PATHS=REPAIR_ARTIFACT_PATHS, MAX_LAYER_BYTES=REPAIR_ARTIFACT_MAX_LAYER_BYTES, LABELS=REPAIR_ARTIFACT_LABELS, need=repair_artifact_need, digest=repair_artifact_digest, _sha=repair_artifact__sha, _image=repair_artifact__image, check_source_files=repair_artifact_check_source_files, verify_image_configuration=repair_artifact_verify_image_configuration, verify_layer=repair_artifact_verify_layer, _stamp=repair_artifact__stamp, verify_live_scans=repair_artifact_verify_live_scans, validate_offer=repair_artifact_validate_offer, patch_edits=repair_artifact_patch_edits)

artifact=repair_artifact
REPAIR_ACTION = ACTION
REPAIR_SCHEMA = SCHEMA
COMPONENT, CONTRACT = COMPONENT, CONTRACT
REPAIR_IMPLEMENTATION = IMPLEMENTATION
REPAIR_ARTIFACT_CONTRACT = IMPLEMENTATION
REPAIR_REVIEW = "config/ticket-core-code-repair-review.json"
REPAIR_V2_REVIEW = "config/ticket-core-code-repair-v2-review.json"
REPAIR_LOWDISK_REVIEW = "config/ticket-core-lowdisk-backupiq-repair-v1-review.json"
REPAIR_LOWDISK_CORRECTED_REVIEW = "config/ticket-core-lowdisk-backupiq-repair-v2-review.json"
REPAIR_CONTAINER = CONTAINER
REPAIR_VERIFY_SECONDS = 300


def repair_admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    closure = {REPAIR_IMPLEMENTATION, REPAIR_ARTIFACT_CONTRACT, IMPLEMENTATION,
               "tools/pmv4_host_release_guard.py", "tools/deploy_live_container.py",
               *journal.SOURCE_FILES}
    need(closure.issubset(pins.get("files_sha256", {})), "PINNED_CODE_REPAIR_HANDLER_REQUIRED")
    return admitted_action(pins,REPAIR_ACTION,REPAIR_SCHEMA,contract=CONTRACT,component_id=COMPONENT)


@dataclass(frozen=True)
class CoreRepairPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    evidence: dict

    def scope(self):
        return dict(action=REPAIR_ACTION, scope_schema_id=REPAIR_SCHEMA, release_kind=self.evidence["offer"]["profile"], component_id=COMPONENT,
            capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha, rollback_sha=self.rollback_sha,
            owner_policy_sha256=sha256(self.owner_policy).hexdigest(),
            native_config_sha256=sha256(self.native_config).hexdigest(), target=REPAIR_CONTAINER,
            observed=self.evidence, permitted_effects=["replace-exact-ticket-core-code-overlay",
                "temporary-global-admission-pause-drain-and-exact-restore"],
            journal_admission_effect=journal.scope_effect(self.evidence["journal_admission"]),
            canonical_work_database=str(WORK_DB),canonical_promotion_database=str(PROMOTION_DB),
            normal_release_policy="preserved-exact-retired-freeze-and-enabled-policy",
            rollback="restore-retained-exact-original-container-without-replaying-release",
            changes_authority=False,changes_policy_contents=False,changes_provider_credentials=False,
            changes_json_registry=False,changes_container_configuration=False)

    @property
    def digest(self):
        return _hash(self.scope())


def repair_build_plan(*,source_sha,reviewed_sha,rollback_sha,owner_policy,native_config,evidence):
    need(all(_hex(v,40) for v in (source_sha,reviewed_sha,rollback_sha))
         and source_sha!=rollback_sha,"EXACT_DISTINCT_REPAIR_SOURCE")
    owner=a.owner_from(owner_policy);cfg=a.document(native_config)
    need(cfg.get("production_release_contract_version")=="2.0.0"
         and COMPONENT in cfg.get("operations",[]) and cfg.get("tenant_id")==owner.tenant
         and cfg.get("owner_oid")==owner.owner_oid and cfg.get("owner_identity_id")==owner.owner_principal,
         "INDEPENDENT_PRODUCTION_V2_REGISTRATION")
    fields={"original_id","original_image","candidate_image","original_config_sha256",
        "candidate_config_sha256","canonical_files","protected_peers","release_policy_sha256",
        "offer","offer_sha256","owner_lock_inode","journal_admission"}
    need(isinstance(evidence,dict) and set(evidence)==fields,"CODE_REPAIR_EVIDENCE")
    e=evidence; offer=artifact.validate_offer(e["offer"])
    need(e["offer_sha256"]==_hash(offer) and offer["candidate_sha"]==source_sha
         and offer["rollback_sha"]==rollback_sha and offer["base_image"]==e["original_image"]
         and offer["candidate_image"]==e["candidate_image"] and _hex(e["original_id"])
         and _hex(e["original_config_sha256"])
         and e["original_config_sha256"]==e["candidate_config_sha256"]
         and _hex(e["release_policy_sha256"]), "EXACT_OFFER_AND_UNCHANGED_CONFIG")
    need(set(e["canonical_files"])=={str(WORK_DB),str(PROMOTION_DB)}
         and all(isinstance(row,dict) and set(row)=={"device","inode","uid","gid"}
                 and type(row["device"]) is int and row["device"]>=0
                 and type(row["inode"]) is int and row["inode"]>0
                 and row["uid"]==row["gid"]==1000 for row in e["canonical_files"].values()),
         "PRESERVED_CORE_DATABASES")
    need(type(e["owner_lock_inode"]) is int and e["owner_lock_inode"]>0
         and set(e["protected_peers"])==set(PEERS),"PROTECTED_PEERS_AND_OWNER")
    for name,row in e["protected_peers"].items():
        need(set(row)=={"container_id","image_id","config_sha256","running"}
             and _hex(row["container_id"]) and _hex(row["config_sha256"])
             and artifact._image(row["image_id"]) and type(row["running"]) is bool
             and (row["running"] or name=="jason-pmv4-shadow-gateway"),"PROTECTED_PEER")
    journal.validate_before(e["journal_admission"])
    return CoreRepairPlan(source_sha,reviewed_sha,rollback_sha,owner_policy,native_config,
                         json.loads(p.canonical(e)))


def repair_validate_plan(plan):
    need(type(plan) is CoreRepairPlan,"CODE_REPAIR_PLAN_TYPE")
    need(repair_build_plan(**{key:getattr(plan,key) for key in
        ("source_sha","reviewed_sha","rollback_sha","owner_policy","native_config","evidence")})==plan,
        "EXACT_REBUILT_CODE_REPAIR")
    return plan


def repair_profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    repair_validate_plan(plan); e=plan.evidence
    impact = (
        ". Exact source overlay for signed Autotask ticket source handling and bounded waiting-device rechecks; "
        "retain canonical database files with additive compatible recheck timestamp; unchanged container configuration. "
        if e["offer"]["profile"] == REPAIR_ARTIFACT_V2_PROFILE else
        ". Exact source overlay for signed Autotask ticket source handling; unchanged configuration and databases. "
    )
    if e["offer"]["profile"] == REPAIR_LOWDISK_PROFILE:
        impact = (". Exact reviewed five-file structured Datto disk-alert and BackupIQ read repair; "
                  "preserve cleanup limits, server protections, existing worker controls and configuration. ")
    if e["offer"]["profile"] == REPAIR_LOWDISK_CORRECTED_PROFILE:
        impact = (". Exact reviewed five-file structured Datto disk-alert and BackupIQ repair; "
                  "evidence scoped to affected volume, preserve cleanup limits and server protections. ")
    return ReviewedNativeProfile(COMPONENT,a.document(plan.native_config)["policy_digest"],
        "Release the exact Ticket Core code repair",
        "Replace only "+REPAIR_CONTAINER+" from "+e["original_image"]+" to "+e["candidate_image"]+
        impact +
        "Pause ALL new governed requests; drain and fence the same exclusive worker (300s each), "
        "replace and restore admission, verify two fresh scans. Rollback pauses/drains again, restores "
        "the retained original and exact admission. No provider replay.",
        "No Runtime/MCP/gateway replacement, JSON selection or registry changes, new grants, "
        "provider credential change, freeze reactivation, provider replay or configuration changes.",
        ({"capability_name":CONTRACT[0],"capability_version":CONTRACT[1],"arguments":dict(
            component_id=COMPONENT,candidate_sha=plan.source_sha,rollback_sha=plan.rollback_sha,
            scope_sha256=plan.digest,manifest_sha256=plan.digest,action_id=REPAIR_ACTION,scope_schema_id=REPAIR_SCHEMA)},),
        maximum_lifetime_seconds=900)


class SignedCoreRepairDecision(a.SignedAuthorityEnrollmentDecision):
    _profile=staticmethod(repair_profile)
    _contract=CONTRACT
    _admission=staticmethod(repair_admission)


def repair_retained_intent(plan,reference):
    repair_validate_plan(plan);a.reference_fields(reference)
    return dict(schema_version="1.0",authority_kind="verified_original_teams_plan",
        scope_sha256=plan.digest,scope=plan.scope(),teams_claim=reference,
        owner_policy=plan.owner_policy.decode(),native_config=plan.native_config.decode())


def repair_restore_intent(row):
    need(isinstance(row,dict) and set(row)=={"schema_version","authority_kind","scope_sha256",
        "scope","teams_claim","owner_policy","native_config"} and row["schema_version"]=="1.0"
        and row["authority_kind"]=="verified_original_teams_plan","RETAINED_CODE_REPAIR_INTENT")
    s=row["scope"]
    plan=repair_build_plan(source_sha=s["source_sha"],reviewed_sha=s["reviewed_sha"],rollback_sha=s["rollback_sha"],
        owner_policy=row["owner_policy"].encode(),native_config=row["native_config"].encode(),evidence=s["observed"])
    need(plan.scope()==s and plan.digest==row["scope_sha256"],"RETAINED_CODE_REPAIR_SCOPE")
    return plan,a.reference_fields(row["teams_claim"])


def repair_transact(plan,*,host,decision):
    return _transact(plan,host=host,decision=decision,validate=repair_validate_plan,
                         decision_type=SignedCoreRepairDecision,intent=repair_retained_intent)


def repair_recover(row,*,host,decision):
    return _recover(row,host=host,decision=decision,restore=repair_restore_intent,
                         decision_type=SignedCoreRepairDecision)


def repair_retired_policy():
    from tools.scoped_backport_coordinated_host import read_retired_release_policy,require_retired_release_mode,require_normal_deployment_enabled
    from tools.scoped_backport_native_host import FREEZE
    policy=read_retired_release_policy()
    need(_hex(policy),"NORMAL_RELEASE_POLICY_REQUIRED")
    require_retired_release_mode(FREEZE.parent,policy)
    require_normal_deployment_enabled(FREEZE.parent,policy)
    return policy


def repair_original_revision(row):
    # Legacy Core images used this historical label. When standard labels
    # exist, retain the old lineage label but use the exact standard identity.
    labels=row["Config"].get("Labels") or {}
    current=[v for v in (environment(row).get("JASON_SOURCE_REVISION"),
        labels.get("org.opencontainers.image.revision"),labels.get("com.teamaot.jason.source_revision")) if v]
    if current:
        need(all(_hex(v,40) for v in current) and len(set(current))==1,"CORE_SOURCE_IDENTITY")
        return current[0]
    legacy=labels.get("com.aot.jason.source_revision")
    need(_hex(legacy,40),"EXACT_LEGACY_CORE_SOURCE")
    return legacy


def repair_v2_fingerprint(offer):
    """Independent protected review binds both projection stages, not only an offer digest."""
    offer = artifact.validate_offer(offer)
    need(offer["profile"] == REPAIR_ARTIFACT_V2_PROFILE, "EXACT_V2_PROFILE")
    return dict(schema_version="2.0", profile=REPAIR_ARTIFACT_V2_PROFILE,
        candidate_sha=offer["candidate_sha"], rollback_sha=offer["rollback_sha"],
        offer_sha256=_hash(offer), production_authority=False,
        reviewed_projection={key:offer[key] for key in (
            "reviewed_feature_sha","feature_patch_sha256","patch_sha256",*REPAIR_V2_PROVENANCE)},
        reviewed_files={path:{key:row[key] for key in ("before_sha256","after_sha256")}
            for path,row in offer["files"].items()})


def repair_v2_source_proof(git, offer, reviewed):
    """Verify two exact linked projections with independently protected legacy-specific review.

    The queue patch retains V1's exact changed-line parity with its merged feature.
    The bounded worker projection intentionally differs from the newer held-ticket
    mainline worker. Both immutable patch digests and exact before/after file hashes
    must match protected review, not an automatically stripped or caller-chosen patch.
    """
    v=artifact.validate_offer(offer)
    need(v["profile"]==REPAIR_ARTIFACT_V2_PROFILE and _hex(reviewed,40),"EXACT_V2_REVIEW")
    need(json.loads(git("show",reviewed+":"+REPAIR_V2_REVIEW))==repair_v2_fingerprint(v),
         "PROTECTED_V2_REPAIR_FINGERPRINT")
    rollback, queue, candidate = (v[key] for key in
        ("rollback_sha","queue_projection_sha","candidate_sha"))
    first, second = v["reviewed_feature_sha"],v["bounded_feature_sha"]
    git("fetch","--no-tags","--no-write-fetch-head","origin",candidate,rollback,queue,first,second)
    ref=v["projection_ref"]
    need(git("ls-remote","origin",ref).decode().split()==[candidate,ref],"PROJECTION_REF_MOVED")
    for child,parent in ((queue,rollback),(candidate,queue)):
        need(git("rev-list","--parents","-n","1",child).decode().split()==[child,parent],
             "EXACT_V2_PROJECTION_PARENT")
    for feature in (first,second):
        git("merge-base","--is-ancestor",feature,reviewed)
    def patch(base,tip,paths,digest):
        actual=git("diff","--no-renames","--name-only",base,tip).decode().splitlines()
        need(actual==list(paths),"EXACT_V2_PATCH_SCOPE")
        raw=git("diff","--binary","--full-index",base,tip)
        need(artifact.digest(raw)==digest,"EXACT_V2_PATCH_DIGEST")
        return repair_artifact_patch_edits(raw,paths=paths)
    queue_edits=patch(rollback,queue,REPAIR_ARTIFACT_PATHS,v["queue_projection_patch_sha256"])
    need(patch(first+"^1",first,REPAIR_ARTIFACT_PATHS,v["feature_patch_sha256"])==queue_edits,
         "EXACT_REVIEWED_QUEUE_PATCH_EDITS")
    patch(queue,candidate,REPAIR_ARTIFACT_WORKER_PATHS,v["bounded_projection_patch_sha256"])
    patch(second+"^1",second,REPAIR_V2_FEATURE_PATHS,v["bounded_feature_patch_sha256"])
    patch(rollback,candidate,REPAIR_ARTIFACT_V2_PATHS,v["patch_sha256"])
    return artifact.check_source_files(
        {x:git("show",rollback+":"+x) for x in REPAIR_ARTIFACT_V2_PATHS},
        {x:git("show",candidate+":"+x) for x in REPAIR_ARTIFACT_V2_PATHS},
        v["files"],profile=v["profile"])


def repair_lowdisk_fingerprint(offer):
    offer = artifact.validate_offer(offer)
    need(offer["profile"] == REPAIR_LOWDISK_PROFILE, "EXACT_LOWDISK_PROFILE")
    return dict(schema_version="1.0", profile=REPAIR_LOWDISK_PROFILE,
        candidate_sha=offer["candidate_sha"], rollback_sha=offer["rollback_sha"],
        candidate_tree=REPAIR_LOWDISK_TREE, offer_sha256=_hash(offer), production_authority=False,
        reviewed_projection={
            "reviewed_feature_sha": REPAIR_LOWDISK_FEATURE,
            "reviewed_feature_first_parent": REPAIR_LOWDISK_FEATURE_PARENT1,
            "reviewed_feature_second_parent": REPAIR_LOWDISK_FEATURE_PARENT2,
            "patch_sha256": REPAIR_LOWDISK_PATCH,
            "feature_patch_sha256": REPAIR_LOWDISK_FEATURE_PATCH},
        reviewed_files={path:{key:row[key] for key in ("before_sha256","after_sha256")}
                        for path,row in offer["files"].items()})


def repair_lowdisk_source_proof(git, offer, reviewed):
    """Exact legacy-only projection of #3246, reviewed relative to merge parent 2.

    The public feature is a merge of the protected baseline into its branch.
    First-parent diff is not the five-file reviewed change. Verify both parent
    identities and protected ancestry, then compare the second-parent changed
    lines with the immutable one-parent legacy projection, plus exact patch
    digests/tree/content. The existing live original/image/layer checks remain.
    """
    v = artifact.validate_offer(offer)
    need(v["profile"] == REPAIR_LOWDISK_PROFILE and _hex(reviewed,40), "EXACT_LOWDISK_REVIEW")
    need(json.loads(git("show",reviewed+":"+REPAIR_LOWDISK_REVIEW)) == repair_lowdisk_fingerprint(v),
         "PROTECTED_LOWDISK_REPAIR_FINGERPRINT")
    rollback, candidate, feature = (v[k] for k in ("rollback_sha","candidate_sha","reviewed_feature_sha"))
    git("fetch","--no-tags","--no-write-fetch-head","origin",candidate,rollback,feature)
    ref = v["projection_ref"]
    need(git("ls-remote","origin",ref).decode().split()==[candidate,ref],"PROJECTION_REF_MOVED")
    need(git("rev-list","--parents","-n","1",candidate).decode().split()==[candidate,rollback],
         "EXACT_LOWDISK_PROJECTION_PARENT")
    need(git("rev-parse",candidate+"^{tree}").decode().strip()==REPAIR_LOWDISK_TREE,
         "EXACT_LOWDISK_PROJECTION_TREE")
    need(git("rev-list","--parents","-n","1",feature).decode().split()==[
        feature,REPAIR_LOWDISK_FEATURE_PARENT1,REPAIR_LOWDISK_FEATURE_PARENT2],
         "EXACT_LOWDISK_FEATURE_MERGE_PARENTS")
    # Fail closed if the protected reviewed revision does not actually contain
    # the original, non-squashed feature history; shallow caches cannot prove it.
    git("merge-base","--is-ancestor",feature,reviewed)
    git("merge-base","--is-ancestor",REPAIR_LOWDISK_FEATURE_PARENT2,reviewed)
    def patch(base, tip, digest):
        need(git("diff","--no-renames","--name-only",base,tip).decode().splitlines()==list(REPAIR_LOWDISK_PATHS),
             "EXACT_LOWDISK_PATCH_SCOPE")
        raw=git("diff","--binary","--full-index",base,tip)
        need(artifact.digest(raw)==digest,"EXACT_LOWDISK_PATCH_DIGEST")
        return artifact.patch_edits(raw,paths=REPAIR_LOWDISK_PATHS)
    projected = patch(rollback,candidate,REPAIR_LOWDISK_PATCH)
    reviewed_edits = patch(REPAIR_LOWDISK_FEATURE_PARENT2,feature,REPAIR_LOWDISK_FEATURE_PATCH)
    need(projected==reviewed_edits,"EXACT_LOWDISK_REVIEWED_PATCH_EDITS")
    return artifact.check_source_files(
        {x:git("show",rollback+":"+x) for x in REPAIR_LOWDISK_PATHS},
        {x:git("show",candidate+":"+x) for x in REPAIR_LOWDISK_PATHS},
        v["files"],profile=v["profile"])


def repair_lowdisk_corrected_fingerprint(offer):
    offer = artifact.validate_offer(offer)
    need(offer["profile"] == REPAIR_LOWDISK_CORRECTED_PROFILE, "EXACT_LOWDISK_CORRECTED_PROFILE")
    return dict(schema_version="2.0", profile=REPAIR_LOWDISK_CORRECTED_PROFILE,
        candidate_sha=offer["candidate_sha"], rollback_sha=offer["rollback_sha"],
        candidate_tree=REPAIR_LOWDISK_CORRECTED_TREE, offer_sha256=_hash(offer),
        production_authority=False,
        reviewed_projection={
            "historical_projection_sha": offer["historical_projection_sha"],
            "historical_projection_ref": offer["historical_projection_ref"],
            "historical_projection_tree": REPAIR_LOWDISK_TREE,
            "historical_projection_patch_sha256": REPAIR_LOWDISK_PATCH,
            "reviewed_feature_sha": REPAIR_LOWDISK_FEATURE,
            "reviewed_feature_first_parent": REPAIR_LOWDISK_FEATURE_PARENT1,
            "reviewed_feature_second_parent": REPAIR_LOWDISK_FEATURE_PARENT2,
            "feature_patch_sha256": REPAIR_LOWDISK_FEATURE_PATCH,
            "correction_feature_sha": REPAIR_LOWDISK_CORRECTION,
            "correction_feature_parent": REPAIR_LOWDISK_CORRECTION_PARENT,
            "correction_accepted_sha": REPAIR_LOWDISK_CORRECTION_ACCEPTED,
            "correction_feature_patch_sha256": REPAIR_LOWDISK_CORRECTION_FEATURE_PATCH,
            "correction_projection_patch_sha256": REPAIR_LOWDISK_CORRECTION_PROJECTION_PATCH,
            "patch_sha256": REPAIR_LOWDISK_CORRECTED_PATCH},
        reviewed_files={path:{key:row[key] for key in ("before_sha256","after_sha256")}
                        for path,row in offer["files"].items()})


def repair_lowdisk_corrected_source_proof(git, offer, reviewed):
    """Verify both independently reviewed deltas, never replay the original repair.

    The two immutable direct-parent projections have distinct source refs. Only
    the corrected candidate can be offered as an image. Both trees and every
    full-index patch are fixed; protected review binds complete offer and exact
    Git commit identities (including the historical proof-only commit).
    """
    v = artifact.validate_offer(offer)
    need(v["profile"] == REPAIR_LOWDISK_CORRECTED_PROFILE and _hex(reviewed,40),
         "EXACT_LOWDISK_CORRECTED_REVIEW")
    need(json.loads(git("show",reviewed+":"+REPAIR_LOWDISK_CORRECTED_REVIEW))
         == repair_lowdisk_corrected_fingerprint(v), "PROTECTED_LOWDISK_CORRECTED_FINGERPRINT")
    rollback, candidate, prior, feature = (v[k] for k in
        ("rollback_sha","candidate_sha","historical_projection_sha","reviewed_feature_sha"))
    correction=REPAIR_LOWDISK_CORRECTION
    git("fetch","--no-tags","--no-write-fetch-head","origin",
        candidate,prior,rollback,feature,correction,REPAIR_LOWDISK_CORRECTION_ACCEPTED)
    for sha,ref,tree in ((prior,v["historical_projection_ref"],REPAIR_LOWDISK_TREE),
                        (candidate,v["projection_ref"],REPAIR_LOWDISK_CORRECTED_TREE)):
        need(git("ls-remote","origin",ref).decode().split()==[sha,ref],"PROJECTION_REF_MOVED")
        need(git("rev-list","--parents","-n","1",sha).decode().split()==[sha,rollback],
             "EXACT_LOWDISK_PROJECTION_PARENT")
        need(git("rev-parse",sha+"^{tree}").decode().strip()==tree,
             "EXACT_LOWDISK_PROJECTION_TREE")
    need(git("rev-list","--parents","-n","1",feature).decode().split()==[
        feature,REPAIR_LOWDISK_FEATURE_PARENT1,REPAIR_LOWDISK_FEATURE_PARENT2],
         "EXACT_LOWDISK_FEATURE_MERGE_PARENTS")
    need(git("rev-list","--parents","-n","1",correction).decode().split()==[
        correction,REPAIR_LOWDISK_CORRECTION_PARENT],"EXACT_LOWDISK_CORRECTION_PARENT")
    need(git("rev-list","--parents","-n","1",REPAIR_LOWDISK_CORRECTION_ACCEPTED).decode().split()==[
        REPAIR_LOWDISK_CORRECTION_ACCEPTED,REPAIR_LOWDISK_CORRECTION_PARENT,correction],
         "EXACT_LOWDISK_ACCEPTED_MERGE")
    for sha in (feature,REPAIR_LOWDISK_FEATURE_PARENT2,correction,REPAIR_LOWDISK_CORRECTION_ACCEPTED):
        git("merge-base","--is-ancestor",sha,reviewed)
    def patch(base, tip, digest, paths):
        need(git("diff","--no-renames","--name-only",base,tip).decode().splitlines()==list(paths),
             "EXACT_LOWDISK_PATCH_SCOPE")
        raw=git("diff","--binary","--full-index",base,tip)
        need(artifact.digest(raw)==digest,"EXACT_LOWDISK_PATCH_DIGEST")
        return artifact.patch_edits(raw,paths=paths)
    paths=REPAIR_LOWDISK_PATHS
    workers=REPAIR_ARTIFACT_WORKER_PATHS
    need(patch(rollback,prior,REPAIR_LOWDISK_PATCH,paths)
        ==patch(REPAIR_LOWDISK_FEATURE_PARENT2,feature,REPAIR_LOWDISK_FEATURE_PATCH,paths),
         "EXACT_LOWDISK_REVIEWED_PATCH_EDITS")
    need(patch(prior,candidate,REPAIR_LOWDISK_CORRECTION_PROJECTION_PATCH,workers)
        ==patch(REPAIR_LOWDISK_CORRECTION_PARENT,correction,REPAIR_LOWDISK_CORRECTION_FEATURE_PATCH,workers),
         "EXACT_LOWDISK_CORRECTION_PATCH_EDITS")
    patch(rollback,candidate,REPAIR_LOWDISK_CORRECTED_PATCH,paths)
    return artifact.check_source_files(
        {x:git("show",rollback+":"+x) for x in paths},
        {x:git("show",candidate+":"+x) for x in paths},v["files"],profile=v["profile"])


class CoreRepairHost(TicketCoreReleaseHost):
    """Existing Core lifecycle with *only* the image source overlay changed."""
    def boundary_pins(self,*,execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins,_=anchor.verify_anchor();repair_admission(pins)
        need(not anchor.RECOVERY_ONLY,"SELECTED_INDEPENDENT_GENERATION")
        if execution:
            need(anchor.state_is_own_executor(p),"EXISTING_FIXED_EXECUTOR_REQUIRED")
        return pins

    def _files(self):
        result={}
        for path in (WORK_DB,PROMOTION_DB):
            info=path.lstat()
            need(path.resolve(strict=True)==path and stat.S_ISREG(info.st_mode)
                 and info.st_nlink==1 and info.st_uid==info.st_gid==1000
                 and not info.st_mode&0o007,"CANONICAL_FILE_CUSTODY")
            result[str(path)]=dict(device=info.st_dev,inode=info.st_ino,uid=info.st_uid,gid=info.st_gid)
        return result

    def _private_offer(self):
        from tools import scoped_backport_coordinated_root as entry
        from tools.scoped_backport_native_host import exact_file
        folder=entry.AUTH/"offers";meta=folder.lstat()
        need(not folder.is_symlink() and stat.S_ISDIR(meta.st_mode) and meta.st_uid==1000
             and stat.S_IMODE(meta.st_mode)==0o700,"EXACT_PRIVATE_OFFER_CUSTODY")
        stem="ticket-core-repair-"+self.candidate[:16]
        v=artifact.validate_offer(json.loads(exact_file(folder/(stem+".json"),uid=1000,mode=0o600,max_size=65536)))
        need(v["candidate_sha"]==self.candidate,"EXACT_REQUEST_CANDIDATE")
        raw=exact_file(folder/(stem+".layer.tar"),uid=1000,mode=0o600,max_size=artifact.MAX_LAYER_BYTES)
        return v,raw

    def _source_proof(self,offer,rollback):
        from tools import owner_objective_maintenance_anchor as anchor
        # The independent protected review owns the exact private offer digest;
        # the repair projection is not pretended to be the tree of main.
        anchor.verify_review_source(p,self.reviewed,self.reviewed)
        if offer["profile"] == REPAIR_ARTIFACT_V2_PROFILE:
            return repair_v2_source_proof(install.git, offer, self.reviewed)
        if offer["profile"] == REPAIR_LOWDISK_PROFILE:
            return repair_lowdisk_source_proof(install.git, offer, self.reviewed)
        if offer["profile"] == REPAIR_LOWDISK_CORRECTED_PROFILE:
            return repair_lowdisk_corrected_source_proof(install.git, offer, self.reviewed)
        fp=dict(schema_version="1.0",profile=artifact.PROFILE,candidate_sha=self.candidate,
                rollback_sha=rollback,offer_sha256=_hash(offer),production_authority=False)
        need(json.loads(install.git("show",self.reviewed+":"+REPAIR_REVIEW))==fp,"PROTECTED_REPAIR_FINGERPRINT")
        feature=offer["reviewed_feature_sha"];ref=offer["projection_ref"]
        install.git("fetch","--no-tags","--no-write-fetch-head","origin",self.candidate,rollback,feature)
        need(install.git("ls-remote","origin",ref).decode().split()==[self.candidate,ref],"PROJECTION_REF_MOVED")
        need(install.git("rev-parse",self.candidate+"^").decode().strip()==rollback
             and len(install.git("rev-list","--parents","-n","1",self.candidate).decode().split())==2,
             "EXACT_CORE_PROJECTION_PARENT")
        install.git("merge-base","--is-ancestor",feature,self.reviewed)
        for base,cand,expected in ((rollback,self.candidate,offer["patch_sha256"]),
                                   (feature+"^1",feature,offer["feature_patch_sha256"])):
            files=install.git("diff","--no-renames","--name-only",base,cand).decode().splitlines()
            need(files==list(artifact.PATHS),"EXACT_PATCH_SCOPE")
            raw=install.git("diff","--binary","--full-index",base,cand)
            need(artifact.digest(raw)==expected,"EXACT_PATCH_DIGEST")
            if cand==self.candidate: edits=artifact.patch_edits(raw)
            else:need(artifact.patch_edits(raw)==edits,"EXACT_REVIEWED_PATCH_EDITS")
        return artifact.check_source_files(
            {x:install.git("show",rollback+":"+x) for x in artifact.PATHS},
            {x:install.git("show",self.candidate+":"+x) for x in artifact.PATHS},offer["files"])

    def _image_inspect(self,image):
        rows=json.loads(self._docker("image","inspect",image,timeout=20))
        need(len(rows)==1 and rows[0]["Id"]==image,"EXACT_LOCAL_IMAGE")
        return rows[0]

    def _observe_original_file(self,container_id,path):
        raw=self._docker("exec","--user","1000:1000",container_id,"stat","-c","%u %g %a %F",path,timeout=15).decode().strip().split(" ",3)
        need(len(raw)==4 and all(x.isdecimal() for x in raw[:3]),"EXACT_ORIGINAL_FILE_METADATA")
        row=dict(uid=int(raw[0]),gid=int(raw[1]),mode=int(raw[2],8))
        return row,raw[3]

    def _artifact(self,original,rollback):
        offer,layer=self._private_offer()
        need(offer["rollback_sha"]==rollback and offer["base_image"]==original["Image"],"ACTUAL_CORE_ROLLBACK_IMAGE")
        files=self._source_proof(offer,rollback)
        for name,row in files.items():
            path="/app/"+name
            meta,typ=self._observe_original_file(original["Id"],path)
            need(typ=="regular file" and meta=={k:row[k] for k in ("uid","gid","mode")},"ORIGINAL_FILE_METADATA")
            hashed=self._docker("exec","--user","1000:1000",original["Id"],"sha256sum",path,timeout=15).decode().split()
            need(hashed==[row["before_sha256"],path],"LIVE_CORE_SOURCE_PARITY")
        for name,row in offer["original_directories"].items():
            meta,typ=self._observe_original_file(original["Id"],"/"+name)
            need(typ=="directory" and meta==row,"ORIGINAL_DIRECTORY_METADATA")
        diff=artifact.verify_image_configuration(self._image_inspect(original["Image"]),
                self._image_inspect(offer["candidate_image"]),candidate_sha=self.candidate)
        need(diff==offer["layer_diff_id"],"EXACT_LOCAL_OVERLAY_LAYER")
        artifact.verify_layer(layer,layer_diff_id=diff,files=files,
                              original_directories=offer["original_directories"],profile=offer["profile"])
        return offer

    def inspect(self):
        from tools import owner_objective_maintenance_anchor as anchor
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        pins=self.boundary_pins();cfg,_,_=anchor.context(p,pins)
        need(cfg.get("production_release_contract_version")=="2.0.0","PRODUCTION_V2_NOT_INSTALLED")
        need(self.guard.host_mutation_quiescent(),"PROTECTED_RELEASE_BREAKER")
        original=self._container();exact_baseline(original)
        need(original["State"]["Running"] and original["State"].get("Health",{}).get("Status")=="healthy",
             "EXISTING_CORE_CONTAINER_HEALTH")
        rollback=repair_original_revision(original)
        owner=owner_lock.inspect()
        need(owner["container_id"]==original["Id"],"EXACT_CORE_EXCLUSIVE_OWNER")
        loop=journal.inspect_ticket_core_loop(original["Id"])
        for file,digest in loop["files_sha256"].items():
            raw=install.git("show",rollback+":implementation/runtime_service/src/jason_runtime/"+file)
            need(sha256(raw).hexdigest()==digest,"EXACT_ORIGINAL_FENCE_LOOP")
        offer=self._artifact(original,rollback); cfg_hash=config_fingerprint(original)
        evidence=dict(original_id=original["Id"],original_image=original["Image"],
            candidate_image=offer["candidate_image"],original_config_sha256=cfg_hash,candidate_config_sha256=cfg_hash,
            canonical_files=self._files(),protected_peers=self._peers(),release_policy_sha256=repair_retired_policy(),
            offer=offer,offer_sha256=_hash(offer),owner_lock_inode=owner["lock_inode"],
            journal_admission=journal.inspect_before())
        plan=repair_build_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,rollback_sha=rollback,
             owner_policy=install.read(p.OWNER_POLICY,0,0o444),native_config=install.read(p.CONFIG,0,0o600),evidence=evidence)
        self.plan=plan
        return plan

    def retain_intent(self,row):
        plan,reference=repair_restore_intent(row)
        need(plan==self.plan and reference==self._own_reference,"EXACT_ORIGINAL_REPAIR_INTENT")
        self._record(plan,"intent",row)

    def _retained(self,plan,reference):
        self.boundary_pins(execution=True);need(self._held,"SHARED_RELEASE_LOCK_REQUIRED")
        actual=a.document(install.read(self._path(plan,"intent"),0,0o400,maximum=2_000_000),2_000_000)
        need(repair_restore_intent(actual)==(plan,reference),"EXACT_RETAINED_REPAIR_CLAIM")
        need(repair_retired_policy()==plan.evidence["release_policy_sha256"],"NORMAL_RELEASE_POLICY_CHANGED")
        need(self._files()==plan.evidence["canonical_files"],"CANONICAL_DATABASE_REPLACED")
        need(self._peers()==plan.evidence["protected_peers"],"PROTECTED_PEER_CHANGED")
        need(install.read(p.CONFIG,0,0o600)==plan.native_config and
             install.read(p.OWNER_POLICY,0,0o444)==plan.owner_policy,"NATIVE_OWNER_REGISTRATION_CHANGED")

    def deploy(self,plan,reference):
        self._retained(plan,reference)
        need(self.guard.host_mutation_quiescent(),"PROTECTED_RELEASE_BREAKER")
        original=self._container()
        need(original["Id"]==plan.evidence["original_id"] and original["Image"]==plan.evidence["original_image"]
             and config_fingerprint(original)==plan.evidence["original_config_sha256"],"BEFORE_CONTAINER_CHANGED")
        # Re-read immutable layer evidence and current source before mutation.
        need(self._artifact(original,plan.rollback_sha)==plan.evidence["offer"],"LIVE_REPAIR_ARTIFACT_CHANGED")
        args=["--live",REPAIR_CONTAINER,"--image",plan.evidence["candidate_image"],"--rollback",self.rollback_name(plan),
            "--source-revision",plan.source_sha,"--health-url","docker-health://configured","--health-runtime","docker",
            "--health-attempts","60","--health-interval","2","--preserve-exact-process","--release-scope-sha256",plan.digest]
        # Intentionally no environment/mount/configuration overrides.
        from tools import deploy_live_container as clone
        import io
        from contextlib import redirect_stdout
        output=io.StringIO()
        with redirect_stdout(output):
            self._journal(plan,reference)
            status=clone.main(args,lifecycle=clone.DeploymentLifecycle(
                before_original_stop=lambda:self._prepare_clone_start(plan,reference),
                after_candidate_start=lambda:self._candidate_admission(plan,reference),
                before_rollback_stop=lambda:self._drain_ticket_core(plan,reference),
                after_original_restore=lambda:self._original_admission(plan,reference),
                caller_owns_rollback=True))
        need(status==0 and "DEPLOYMENT=PASS" in output.getvalue(),"EXISTING_DEPLOYER_DID_NOT_VERIFY")

    def _fresh_scans(self,plan,row):
        from tools import pmv4_e_ticket_owner_readback as owner_lock
        start=row["State"]["StartedAt"]; deadline=time.monotonic()+REPAIR_VERIFY_SECONDS
        while True:
            before=owner_lock.inspect()
            try:
                with sqlite3.connect("file:"+str(WORK_DB)+"?mode=ro",uri=True,timeout=2) as db:
                    db.execute("PRAGMA query_only=ON");db.row_factory=sqlite3.Row
                    observed=[dict(x) for x in db.execute(
                        "SELECT scanned_at,pages_traversed,evaluated,eligible,selected "
                        "FROM autonomy_ticket_scan_cycle ORDER BY scanned_at DESC LIMIT 2")][::-1]
            except sqlite3.Error as exc:
                # Normalize read failures to the retained recovery contract:
                # a candidate without ledger evidence must trigger the exact
                # original rollback, including after an interrupted release.
                raise PermissionError("TICKET_CORE_RELEASE_REPAIR_SCAN_READ_FAILED") from exc
            after=owner_lock.inspect()
            # Only recent timestamps qualify. Malformed current evidence or an
            # ownership change is not a transient 'wait' condition.
            need(before==after and after["container_id"]==row["Id"]
                 and after["lock_inode"]==plan.evidence["owner_lock_inode"],"EXCLUSIVE_OWNER_CHANGED")
            if len(observed)==2 and all(artifact._stamp(x["scanned_at"])>artifact._stamp(start) for x in observed):
                return artifact.verify_live_scans(started_at=start,observed_at=datetime.now(timezone.utc).isoformat(),
                    scans=observed,before_owner=before,after_owner=after,candidate_container_id=row["Id"],
                    owner_lock_inode=plan.evidence["owner_lock_inode"])
            need(time.monotonic()<deadline,"TWO_FRESH_CANDIDATE_SCANS_REQUIRED")
            time.sleep(2)

    def verify_candidate(self,plan,reference):
        self._retained(plan,reference)
        row=self._container();original=self._container(self.rollback_name(plan))
        need(row["Image"]==plan.evidence["candidate_image"] and row["Id"]!=plan.evidence["original_id"]
             and config_fingerprint(row)==plan.evidence["candidate_config_sha256"]
             and repair_original_revision(row)==plan.source_sha
             and row["Config"]["Labels"].get("com.teamaot.jason.release-scope")==plan.digest,"EXACT_CANDIDATE_IDENTITY")
        need(original["Id"]==plan.evidence["original_id"] and original["Image"]==plan.evidence["original_image"]
             and config_fingerprint(original)==plan.evidence["original_config_sha256"]
             and original["State"]["Running"] is False,"EXACT_RETAINED_ORIGINAL")
        self._candidate_admission(plan,reference)
        from tools import deploy_live_container as clone
        clone._health(REPAIR_CONTAINER,"docker-health://configured",60,2.0,"docker")
        proof=self._fresh_scans(plan,row)
        self._retained(plan,reference)
        need(self._container()["Id"]==row["Id"],"CANDIDATE_CHANGED_AFTER_SCANS")
        self._journal(plan,reference).assert_restored()
        self._verified_child=dict(container_id=row["Id"],image_id=row["Image"],
            started_at=row["State"]["StartedAt"],observed_at=datetime.now(timezone.utc).isoformat(),
            scan_readback=proof)

    def terminal_result(self,plan,reference):
        path=self._path(plan,"result")
        if not os.path.lexists(path): return None
        result=a.document(install.read(path,0,0o400))
        need(set(result)=={"status","scope_sha256","teams_claim","readback","journal_admission"}
             and result["scope_sha256"]==plan.digest and result["teams_claim"]==reference,"DURABLE_RESULT_BINDING")
        restoration=result["journal_admission"]
        need(isinstance(restoration,dict) and restoration.get("status")=="original_admission_restored"
             and restoration.get("scope_sha256")==plan.digest
             and restoration.get("pin")==plan.evidence["journal_admission"]["pin"]
             and restoration.get("barriers")==plan.evidence["journal_admission"]["barriers"],"DURABLE_ADMISSION_RESTORATION")
        status=result["status"]
        need(status in ("ticket_core_release_verified","ticket_core_rollback_verified"),"TERMINAL_STATUS")
        if status=="ticket_core_release_verified":
            proof=result["readback"]; need(isinstance(proof,dict)
                 and set(proof)=={"container_id","image_id","started_at","observed_at","scan_readback"}
                 and proof["image_id"]==plan.evidence["candidate_image"]
                 and proof["container_id"]!=plan.evidence["original_id"],"DURABLE_CANDIDATE_PROOF")
            scans=proof["scan_readback"]; owner=scans["exclusive_owner"]
            actual=artifact.verify_live_scans(started_at=proof["started_at"],observed_at=proof["observed_at"],
                scans=scans["scans"],before_owner=owner,after_owner=owner,
                candidate_container_id=proof["container_id"],owner_lock_inode=plan.evidence["owner_lock_inode"])
            need(actual==scans,"DURABLE_FRESH_SCAN_PROOF")
        else: need(result["readback"] is None,"ROLLBACK_RESULT")
        return status


def repair_review_release(candidate,reviewed,rollback):
    host=CoreRepairHost(candidate,reviewed); plan=host.inspect()
    need(plan.rollback_sha==rollback,"EXACT_CORE_ROLLBACK_SOURCE")
    value=repair_profile(plan)
    return dict(scope=plan.scope(),profile=value.material(),profile_sha256=value.sha256)


def repair_exact_before_scope(scope,*,handoff_absent=True):
    need(isinstance(scope,dict) and scope.get("action")==REPAIR_ACTION and scope.get("scope_schema_id")==REPAIR_SCHEMA and scope.get("release_kind") in REPAIR_ARTIFACT_PROFILES,
         "EXACT_REPAIR_SCOPE")
    if os.path.lexists(p.LEDGER/(_hash(scope)+".intent.json")): return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF): return False
    host=CoreRepairHost(scope["source_sha"],scope["reviewed_sha"])
    plan=host.inspect()
    return plan.scope()==scope and host._optional_container(host.rollback_name(plan)) is None


def repair__historical_context(plan,pins):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg=a.document(plan.native_config)
    need(install.read(p.OWNER_POLICY,0,0o444)==plan.owner_policy,"ORIGINAL_OWNER_POLICY_CHANGED")
    worker.TRUSTED=Path(__file__).parents[1]
    authenticator,machines=worker.gateway_verifier(cfg,pins["files_sha256"]);verify_installed_policy()
    return RootObjectiveStore(),dict(authenticator=authenticator,allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"],registered_profiles=(repair_profile(plan),),
        allowed_components=frozenset({COMPONENT}),current_owner_identity=lambda tenant,oid:
            worker.active_owner(cfg,tenant,oid,capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))


def repair_dispatch_release_handoff(pins,body,*,host_factory=None,context_factory=None):
    return _dispatch_release_handoff(pins,body,host_factory=host_factory or CoreRepairHost,
        context_factory=context_factory or repair__historical_context,require_admission=repair_admission,action=REPAIR_ACTION,
        restore=repair_restore_intent,build_profile=repair_profile,decision_type=SignedCoreRepairDecision,
        before_scope=repair_exact_before_scope,transact_release=repair_transact,recover_release=repair_recover)
