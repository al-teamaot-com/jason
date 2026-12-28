"""One exact Root-signed recovery of the existing Runtime DNSFilter bind mount.

No direct executable, new credential access, general restart port, or standing
authority. Dormant until an independent pinned generation admits this action.
An interrupted or uncertain restart is held for evidence, never dispatched twice.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import os
from pathlib import Path
import stat
import time

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as owner
from tools import owner_objective_ticket_core_release as release
from tools.pmv4_host_release_guard import PROTECTED_CONTROL, PROTECTED_DRIFT

RUNTIME = "jason-runtime"
PEERS = ("jason-mcp-pilot", "jason-teams-gateway", "jason-pmv4-ticket-core")
SOURCE = "/var/lib/jason/runtime-secrets/openbao/dnsfilter-read-approle/secret-id"
DEST = "/run/jason-secrets/openbao/dnsfilter/secret_id"
PROBLEM = {"kind": "failed_user_unit", "state": "failed",
           "unit": "jason-dnsfilter-boundary-reconcile.service"}
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def need(ok, code):
    if not ok:
        raise PermissionError("RUNTIME_REMOUNT_" + code)


def _hex(value):
    return type(value) is str and HEX64.fullmatch(value) is not None


def protected_state(control, drift, *, rollback_sha, manifest_sha256, now):
    """Permit only the observed drift-only incident, not a failed release."""
    lkg = (control.get("last_known_good") or {}).get("manifest") or {}
    breaker = control.get("circuit_breaker") or {}
    need(type(rollback_sha) is str and SHA.fullmatch(rollback_sha)
         and lkg.get("revision") == rollback_sha
         and lkg.get("runtime_revision") == rollback_sha
         and lkg.get("mcp_revision") == rollback_sha
         and lkg.get("complete") is True and _hex(manifest_sha256),
         "EXACT_LKG_REQUIRED")
    need(breaker.get("state") == "open"
         and breaker.get("source") == "production_drift_watchdog"
         and breaker.get("reason") == "continuous_production_drift_detected"
         and type(breaker.get("opened_at")) is str
         and bool(breaker["opened_at"])
         and breaker.get("problem_count") == 1
         and breaker.get("problem_kinds") == ["failed_user_unit"],
         "EXACT_DRIFT_BREAKER_REQUIRED")
    need(drift.get("status") == "drift_detected"
         and drift.get("problems") == [PROBLEM], "EXACT_SINGLE_DRIFT_REQUIRED")
    observed = datetime.fromisoformat(drift["observed_at"].replace("Z", "+00:00"))
    need(observed.tzinfo is not None and now.tzinfo is not None
         and 0 <= (now - observed).total_seconds() <= 120, "FRESH_DRIFT_REQUIRED")
    # Watchdog refresh timestamps change on every sample. The immutable LKG,
    # cause, exact problem and containers/mount observations bind the incident.
    return {"revision": rollback_sha, "lkg_manifest_sha256": manifest_sha256,
            "state": "open", "source": breaker["source"],
            "reason": breaker["reason"], "opened_at": breaker["opened_at"],
            "problem": dict(PROBLEM)}


def verify_before(before):
    need(type(before) is dict and set(before) == {
        "protected", "runtime", "peers", "host_inode", "mounted_inode"
    }, "EXACT_OBSERVATION")
    runtime = before["runtime"]
    need(type(runtime) is dict and set(runtime) == {
        "id", "image", "config_sha256", "started_at"
    } and _hex(runtime["id"]) and isinstance(runtime["image"], str)
        and runtime["image"].startswith("sha256:") and _hex(runtime["image"][7:])
        and _hex(runtime["config_sha256"]) and isinstance(runtime["started_at"], str)
        and bool(runtime["started_at"]), "EXACT_RUNTIME")
    need(type(before["peers"]) is dict and set(before["peers"]) == set(PEERS),
         "EXACT_PEERS")
    for peer in before["peers"].values():
        need(type(peer) is dict and set(peer) == set(runtime)
             and _hex(peer["id"]) and isinstance(peer["image"], str)
             and peer["image"].startswith("sha256:") and _hex(peer["image"][7:])
             and _hex(peer["config_sha256"]) and bool(peer["started_at"]),
             "PEER_IDENTITY")
    for key in ("host_inode", "mounted_inode"):
        value = before[key]
        need(type(value) is list and len(value) == 5 and
             all(type(v) is int and v >= 0 for v in value)
             and value[1] > 0 and value[4] > 0, "INODE_METADATA")
    need(before["host_inode"][:2] != before["mounted_inode"][:2], "STALE_MOUNT_REQUIRED")
    return before


def verify_after(before, after):
    """One restart may change Runtime start time and its live inode only."""
    verify_before(before)
    need(set(after) == set(before), "EXACT_AFTER")
    need(after["protected"] == before["protected"], "PROTECTED_STATE_CHANGED")
    need(after["peers"] == before["peers"], "PEER_CHANGED")
    need(after["host_inode"] == before["host_inode"]
         and after["mounted_inode"] == before["host_inode"], "MOUNT_NOT_RESTORED")
    old, new = before["runtime"], after["runtime"]
    need(type(new) is dict and set(new) == set(old)
         and all(new[k] == old[k] for k in ("id", "image", "config_sha256"))
         and isinstance(new["started_at"], str) and new["started_at"]
         and new["started_at"] != old["started_at"], "SAME_CONTAINER_RESTART_REQUIRED")
    return True


ACTION = "RESTORE-EXACT-RUNTIME-DNSFILTER-MOUNT"
SCHEMA = "runtime-dnsfilter-mount-recovery-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_root_runtime_remount.py"
CONTROL = PROTECTED_CONTROL
DRIFT = PROTECTED_DRIFT
CHANNEL = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
SOURCE_PATH = Path(SOURCE)


def digest(value):
    return sha256(p.canonical(value)).hexdigest()


def admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    need({IMPLEMENTATION, "tools/pmv4_host_release_guard.py"}
           .issubset(pins.get("files_sha256", {})), "PINNED_SOURCE_CLOSURE")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT,
                           component_id=COMPONENT)


@dataclass(frozen=True)
class RemountPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    channel: bytes
    before: dict

    def scope(self):
        return {"action": ACTION, "scope_schema_id": SCHEMA,
                "component_id": COMPONENT, "capability_name": CONTRACT[0],
                "capability_version": CONTRACT[1],
                "source_sha": self.source_sha, "reviewed_sha": self.reviewed_sha,
                "rollback_sha": self.rollback_sha,
                "owner_policy_sha256": sha256(self.owner_policy).hexdigest(),
                "native_config_sha256": sha256(self.native_config).hexdigest(),
                "channel_sha256": sha256(self.channel).hexdigest(),
                "runtime": RUNTIME, "source_path": SOURCE,
                "mount_destination": DEST, "before": self.before,
                "maximum_restarts": 1, "container_replacement_allowed": False,
                "credential_mutation_allowed": False, "provider_mutation_allowed": False,
                "breaker_mutation_allowed": False, "standing_authority": False,
                "uncertain_effect": "hold-original-claim-no-automatic-restart"}

    @property
    def digest(self):
        return digest(self.scope())


def validate_plan(plan):
    need(type(plan) is RemountPlan
           and all(type(v) is str and SHA.fullmatch(v) for v in (
               plan.source_sha, plan.reviewed_sha, plan.rollback_sha))
           and plan.source_sha != plan.rollback_sha, "EXACT_REVIEWED_SOURCE")
    verify_before(plan.before)
    need(plan.before["protected"]["revision"] == plan.rollback_sha,
           "EXACT_LKG_ROLLBACK")
    policy = owner.owner_from(plan.owner_policy)
    cfg = json.loads(plan.native_config)
    channel = json.loads(plan.channel)
    need(cfg.get("owner_oid") == policy.owner_oid
           and cfg.get("owner_identity_id") == policy.owner_principal
           and cfg.get("tenant_id") == policy.tenant
           and cfg.get("production_release_contract_version") == "2.0.0"
           and COMPONENT in cfg.get("operations", [])
           and channel.get("release_approval_channel") == "signed_teams_owner_only"
           and channel.get("production_freeze") is False,
           "EXISTING_OWNER_NATIVE_CHANNEL")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    return ReviewedNativeProfile(
        COMPONENT, json.loads(plan.native_config)["policy_digest"],
        "Recover the exact stale Runtime DNSFilter credential mount",
        "One same-container restart; current image, configuration and peers are fixed. "
        "The exact drift-only breaker remains open; normal reconciliation and Root "
        "revalidation are separate. The signed claim binds the observed stale mount.",
        "No credential rotation, policy change, container replacement, peer restart, "
        "provider write, breaker modification or standing permission. "
        "An uncertain restart is never automatically retried.",
        ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1],
          "arguments": {"component_id": COMPONENT, "candidate_sha": plan.source_sha,
                        "rollback_sha": plan.rollback_sha, "scope_sha256": plan.digest,
                        "manifest_sha256": plan.digest, "action_id": ACTION,
                        "scope_schema_id": SCHEMA}},),
        maximum_lifetime_seconds=300)


class SignedRemountDecision(owner.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def _trusted_source_inode():
    """No secret read. Root leaf under an untrusted parent is NOT custody."""
    for parent in SOURCE_PATH.parents:
        meta = parent.lstat()
        need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
               and meta.st_mode & 0o022 == 0, "UNTRUSTED_CREDENTIAL_PARENT")
    meta = SOURCE_PATH.lstat()
    need(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0
           and meta.st_gid == 1000 and stat.S_IMODE(meta.st_mode) == 0o640
           and meta.st_nlink == 1 and meta.st_size > 0, "CREDENTIAL_SOURCE_CUSTODY")
    return [meta.st_dev, meta.st_ino, meta.st_mtime_ns, meta.st_ctime_ns, meta.st_size]


def _identity(row):
    state = row["State"]
    need(state.get("Running") is True
           and (state.get("Health") or {}).get("Status") in (None, "healthy"),
           "UNHEALTHY_PROTECTED_COMPONENT")
    # Secret-bearing environment/config stays in process; only an aggregate
    # fingerprint is retained, no raw Docker configuration or credential values.
    return {"id": row["Id"], "image": row["Image"],
            "config_sha256": digest([row["Config"], row["HostConfig"],
                                     sorted(row["Mounts"], key=lambda m: m["Destination"])]),
            "started_at": state["StartedAt"]}


class RemountHost(release.TicketCoreReleaseHost):
    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins, _ = anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY, "SELECTED_GENERATION_REQUIRED")
        if execution:
            need(anchor.state_is_own_executor(p), "FIXED_ROOT_EXECUTOR_REQUIRED")
        return pins

    def _observe(self, rollback):
        health = self.guard.core_health_evidence()
        need(health["source_sha"] == rollback, "CURRENT_LKG_SOURCE")
        control = json.loads(install.read(CONTROL, 0, 0o600, fixed_read=True))
        drift = json.loads(install.read(DRIFT, 0, 0o600, fixed_read=True))
        protected = protected_state(
            control, drift, rollback_sha=rollback,
            manifest_sha256=digest(control["last_known_good"]["manifest"]),
            now=datetime.now(timezone.utc))
        row = self._container(RUNTIME)
        mounts = [m for m in row["Mounts"] if m["Destination"] == DEST]
        need(len(mounts) == 1 and mounts[0].get("Type") == "bind"
               and mounts[0].get("RW") is False and mounts[0].get("Source") == SOURCE,
               "EXACT_READONLY_BIND_REQUIRED")
        pid = row["State"]["Pid"]
        need(type(pid) is int and pid > 0
               and row["State"]["Health"]["Status"] == "healthy", "RUNTIME_HEALTH")
        first = _trusted_source_inode()
        live = Path("/proc/" + str(pid) + "/root" + DEST).stat()
        need(stat.S_ISREG(live.st_mode) and _trusted_source_inode() == first,
               "SOURCE_CHANGED_DURING_OBSERVATION")
        return {"protected": protected, "runtime": _identity(row),
                "peers": {name: _identity(self._container(name)) for name in PEERS},
                "host_inode": first, "mounted_inode": [live.st_dev, live.st_ino, live.st_mtime_ns, live.st_ctime_ns, live.st_size]}

    def inspect(self, *, rollback_sha):
        from tools import owner_objective_maintenance_anchor as anchor
        pins = self.boundary_pins()
        need(os.geteuid() == 0 and pins["source_sha"] == self.candidate,
               "ROOT_EXACT_SOURCE_REQUIRED")
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        plan = RemountPlan(self.candidate, self.reviewed, rollback_sha,
            install.read(p.OWNER_POLICY, 0, 0o444, fixed_read=True),
            install.read(p.CONFIG, 0, 0o600, fixed_read=True),
            install.read(CHANNEL, 0, 0o644, fixed_read=True),
            self._observe(rollback_sha))
        return validate_plan(plan)

    def _intent(self, plan, reference):
        return {"schema_version": "1.0", "action": ACTION, "scope": plan.scope(),
                "scope_sha256": plan.digest, "original_signed_teams_claim": reference}

    def _read_record(self, plan, suffix):
        return owner.document(install.read(self._path(plan, suffix), 0, 0o400,
                                           maximum=262144))

    def _assert_original(self, plan, reference):
        self.boundary_pins(execution=True)
        need(self._held and self.plan == plan and self._own_reference == reference,
               "ORIGINAL_LOCKED_SIGNED_CONTEXT")
        need(install.read(p.OWNER_POLICY, 0, 0o444, fixed_read=True) == plan.owner_policy
               and install.read(p.CONFIG, 0, 0o600, fixed_read=True) == plan.native_config
               and install.read(CHANNEL, 0, 0o644, fixed_read=True) == plan.channel,
               "PROTECTED_POLICY_CHANGED")

    def restart_signed_once(self, plan, decision, reference):
        need(type(decision) is SignedRemountDecision and self._held and self.plan == plan,
               "EXACT_SIGNED_DECISION_REQUIRED")
        authorized = decision.authorize(plan, boundary_pins=self.boundary_pins(execution=True),
            native_preflight=lambda ref: ref == reference and
                self.inspect(rollback_sha=plan.rollback_sha).scope() == plan.scope())
        need(authorized == reference, "ORIGINAL_OWNER_CLAIM_CHANGED")
        self._own_reference = authorized
        self._assert_original(plan, reference)
        need(not os.path.lexists(self._path(plan, "intent"))
               and not os.path.lexists(self._path(plan, "restart-ack"))
               and not os.path.lexists(self._path(plan, "result"))
               and self.inspect(rollback_sha=plan.rollback_sha).scope() == plan.scope(),
               "EXACT_UNSTARTED_SIGNED_PRESTATE")
        self._record(plan, "intent", self._intent(plan, reference))
        # The only effect, bound to the exact signed container ID. Never called
        # when an intent already exists. A CLI timeout is an uncertain effect.
        self._docker("restart", "--time", "20", plan.before["runtime"]["id"], timeout=85)
        current = self._container(RUNTIME)
        started = current["State"]["StartedAt"]
        need(current["Id"] == plan.before["runtime"]["id"]
               and current["Image"] == plan.before["runtime"]["image"]
               and started != plan.before["runtime"]["started_at"], "RESTART_ACK_IDENTITY")
        self._record(plan, "restart-ack",
                     {"scope_sha256": plan.digest, "claim_id": reference["claim_id"],
                      "started_at": started})

    def native_readback(self, plan, reference):
        self._assert_original(plan, reference)
        need(self._read_record(plan, "intent") == self._intent(plan, reference),
               "ORIGINAL_INTENT_CHANGED")
        need(os.path.lexists(self._path(plan, "restart-ack")),
               "UNCERTAIN_RESTART_NO_RETRY")
        ack = self._read_record(plan, "restart-ack")
        need(set(ack) == {"scope_sha256", "claim_id", "started_at"}
               and ack["scope_sha256"] == plan.digest
               and ack["claim_id"] == reference["claim_id"], "SIGNED_RESTART_ACK")
        deadline = time.monotonic() + 90
        while True:
            row = self._container(RUNTIME)
            need(row["Id"] == plan.before["runtime"]["id"]
                   and row["Image"] == plan.before["runtime"]["image"]
                   and row["State"]["StartedAt"] == ack["started_at"],
                   "ACKNOWLEDGED_RUNTIME_CHANGED")
            if (row["State"].get("Health") or {}).get("Status") == "healthy":
                break
            need(time.monotonic() < deadline, "RUNTIME_HEALTH_TIMEOUT_NO_RETRY")
            time.sleep(2)
        after = self._observe(plan.rollback_sha)
        verify_after(plan.before, after)
        need(after["runtime"]["started_at"] == ack["started_at"], "RESTART_ACK_CHANGED")
        self._record(plan, "result", {"scope_sha256": plan.digest,
            "claim_id": reference["claim_id"], "after": after})
        return owner.native_receipt(plan, reference)


def review_activation(candidate, reviewed, rollback):
    plan = RemountHost(candidate, reviewed).inspect(rollback_sha=rollback)
    identity = profile(plan)
    return {"scope": plan.scope(), "profile": identity.material(),
            "profile_sha256": identity.sha256}


def exact_before_scope(scope, *, handoff_absent=True):
    try:
        need(type(scope) is dict and scope.get("action") == ACTION
               and scope.get("scope_schema_id") == SCHEMA, "EXACT_REVIEWED_SCOPE")
        if os.path.lexists(p.LEDGER / (digest(scope) + ".intent.json")):
            return False
        if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
            return False
        return RemountHost(scope["source_sha"], scope["reviewed_sha"]).inspect(
            rollback_sha=scope["rollback_sha"]).scope() == scope
    except (OSError, ValueError, TypeError, KeyError, PermissionError):
        return False


def retained_plan(scope):
    plan = validate_plan(RemountPlan(scope["source_sha"], scope["reviewed_sha"],
        scope["rollback_sha"], install.read(p.OWNER_POLICY, 0, 0o444, fixed_read=True),
        install.read(p.CONFIG, 0, 0o600, fixed_read=True),
        install.read(CHANNEL, 0, 0o644, fixed_read=True), scope["before"]))
    need(plan.scope() == scope, "ORIGINAL_SCOPE_CHANGED")
    return plan


def dispatch_activation_handoff(pins, body):
    admission(pins)
    need(type(body) is dict and set(body) == {"scope_sha256", "reference"}
           and type(body["scope_sha256"]) is str
           and HEX64.fullmatch(body["scope_sha256"]), "ORIGINAL_SIGNED_HANDOFF")
    reference = owner.reference_fields(body["reference"])
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg, store, _ = anchor.context(p, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"].get("action") == ACTION
           and offer["scope"].get("scope_schema_id") == SCHEMA
           and digest(offer["scope"]) == body["scope_sha256"],
           "EXACT_REVIEWED_OFFER")
    scope = offer["scope"]
    host = RemountHost(scope["source_sha"], scope["reviewed_sha"])
    retained = os.path.lexists(p.LEDGER / (body["scope_sha256"] + ".intent.json"))
    plan = retained_plan(scope) if retained else host.inspect(rollback_sha=scope["rollback_sha"])
    host.plan = plan
    reviewed = profile(plan)
    need(plan.scope() == scope and reviewed.material() == offer["profile"]
           and reviewed.sha256 == offer["profile_sha256"], "REVIEWED_TEAMS_SCOPE_CHANGED")
    worker.TRUSTED = Path(__file__).parents[1]
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    verify_installed_policy()
    ports = {"authenticator": authenticator, "allowed_machine_identities": machines,
             "policy_digest": cfg["policy_digest"], "registered_profiles": (reviewed,),
             "allowed_components": frozenset({COMPONENT}),
             "current_owner_identity": lambda tenant, oid: worker.active_owner(
                 cfg, tenant, oid, capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"]))}
    envelope = store._read(store._plan(reference["approval_id"]) /
                           "verified-decision.json")["signed_envelope"]
    decision = SignedRemountDecision(store=RootObjectiveStore(),
        approval_id=reference["approval_id"], signed_envelope=envelope,
        verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    with host.lock():
        if retained:
            original, prior = decision.retained(plan)
            need(original == reference and (prior is None or prior.get("status") == "verified"),
                   "ORIGINAL_RETAINED_CLAIM_CHANGED")
            host._own_reference = original
        else:
            host.restart_signed_once(plan, decision, reference)
        # Even on retained claims, independently observe the exact acknowledged
        # state before completing; never dispatch another restart.
        if retained and prior is not None:
            need(host.native_readback(plan, reference) == prior, "TERMINAL_READBACK_CHANGED")
        decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))
    need(owner.document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body,
           "ORIGINAL_HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return {"status": "verified", "scope_sha256": plan.digest}
