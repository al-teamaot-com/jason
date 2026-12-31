"""Exact production@2 publication of the fixed external ticket JSON policy.

The existing two-consumer maintenance publisher still denies external hosting.
This action adds no grants, activation, approval engine, scheduler or provider dispatch.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import time

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as a
from tools import owner_objective_json_policy as selection
from tools import owner_objective_ticket_core_release as ticket

ACTION = "PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION"
SCHEMA = "external-ticket-json-selection-v1"
COMPONENT = ticket.COMPONENT
CONTRACT = ticket.CONTRACT
IMPLEMENTATION = "tools/owner_objective_external_json_policy.py"
CONSUMERS = ("jason-runtime", "jason-mcp-pilot", ticket.CONTAINER)
PEERS = tuple(name for name in ticket.PEERS if name not in CONSUMERS)
REGISTRY = Path("/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3")
POLICY = ticket.POLICY
RESULT = "external_json_selection_verified"
ROLLED_BACK = "external_json_selection_rollback_verified"
VALIDATION_FIELDS = {"selection_before", "selection_after", "authority_bindings", "claim_guard",
                     "registered_bindings", "delegated_playbook_ids"}


def need(value, code):
    if not value:
        raise PermissionError("EXTERNAL_JSON_POLICY_" + code)


def _hash(value):
    return sha256(p.canonical(value)).hexdigest()


def _hex(value, length=64):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(length) + "}", value)


def admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    from tools.owner_objective_journal_admission import SOURCE_FILES
    need({IMPLEMENTATION, "tools/pmv4_host_release_guard.py", *SOURCE_FILES}
         .issubset(pins.get("files_sha256", {})), "PINNED_DOMAIN_AND_BARRIER_REQUIRED")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT, component_id=COMPONENT)


@dataclass(frozen=True)
class ExternalJsonSelectionPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    before: bytes
    after: bytes
    evidence: dict

    def scope(self):
        from tools.owner_objective_journal_admission import scope_effect
        return dict(action=ACTION, scope_schema_id=SCHEMA, component_id=COMPONENT,
            capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha, rollback_sha=self.rollback_sha,
            owner_policy_sha256=sha256(self.owner_policy).hexdigest(),
            native_config_sha256=sha256(self.native_config).hexdigest(),
            selection_policy_sha256=sha256(self.after).hexdigest(),
            selection_before_sha256=sha256(self.before).hexdigest(),
            selection_policy=a.document(self.after, 131072),
            selection_before=a.document(self.before, 131072), fixed_policy_path=str(POLICY),
            observed=self.evidence, journal_admission=scope_effect(self.evidence["journal_admission"]),
            same_container_reload=list(CONSUMERS), registry_path=str(REGISTRY),
            promotion_db=str(ticket.PROMOTION_DB), work_db=str(ticket.WORK_DB),
            changes_images=False, changes_authority=False, changes_active_versions=False,
            changes_promotions=False, provider_calls_by_publisher=False, operational_acceptance=False,
            global_freeze=ticket.release_boundary_scope(self.evidence),
            rollback="re-drain-and-restore-exact-before-policy-retaining-disabled-holds")

    @property
    def digest(self):
        return _hash(self.scope())


def _selection_semantics(before, after, proof):
    need(isinstance(proof, dict) and set(proof) == VALIDATION_FIELDS, "EXACT_PARSER_PROOF")
    selection._validate_selection_proof(before, proof["selection_before"])
    selection._validate_selection_proof(after, proof["selection_after"])
    left = {(r["playbook_id"], r["client_id"], r["target_id"]): r
            for r in proof["selection_before"]["bindings"]}
    right = {(r["playbook_id"], r["client_id"], r["target_id"]): r
             for r in proof["selection_after"]["bindings"]}
    changed = [key for key in sorted(left.keys() | right.keys()) if left.get(key) != right.get(key)]
    need(changed, "SEMANTIC_CHANGE_REQUIRED")
    targets = {}
    for key in changed:
        old, new = left.get(key), right.get(key)
        for row in (old, new):
            if row is None:
                continue
            need(row["selector_context"].get("target_type") == "ticket"
                 and row["selector_context"].get("legacy_ticket_hold") == "true"
                 and re.fullmatch(r"[1-9][0-9]{0,18}", row["target_id"])
                 and re.fullmatch(r"[1-9][0-9]{0,18}", row["client_id"]), "EXACT_TICKET_HOLD")
            need(row["target_id"] not in targets or targets[row["target_id"]] == int(row["client_id"]),
                 "CLIENT_REBIND_FORBIDDEN")
            targets[row["target_id"]] = int(row["client_id"])
        if old is None:
            need(new["enabled"] is False, "NEW_HOLD_MUST_BE_DISABLED")
        elif new is None:
            need(old["enabled"] is False, "DISABLE_BEFORE_HOLD_REMOVAL")
        elif new["enabled"]:
            need(old == dict(new, enabled=old["enabled"]), "DISABLED_EXACT_BASELINE_REQUIRED")
    claims = proof["claim_guard"]
    need(isinstance(claims, dict) and set(claims) == set(targets), "EXACT_CHANGED_TARGET_CLAIMS")
    for target, value in claims.items():
        need(isinstance(value, dict) and set(value) == {"client_id", "pending", "evidence_sha256", "split"}
             and value["client_id"] == targets[target] and type(value["pending"]) is bool
             and type(value["split"]) is bool and _hex(value["evidence_sha256"]), "EXACT_CLAIM_PROOF")
    for key in changed:
        old, new = left.get(key), right.get(key)
        only_enabled = old is not None and new is not None and old == dict(new, enabled=old["enabled"])
        need(not claims[key[2]]["pending"] or only_enabled
             and key[2] in proof["selection_after"]["ticket_holds"], "ORIGINAL_CLAIM_MUST_REMAIN_HELD")
    required = {(r["playbook_id"], r["version"], r["client_id"], r["target_id"], r["fingerprint"])
                for r in right.values() if r["enabled"] and r["selector_context"].get("target_type") == "ticket"}
    authority = proof["authority_bindings"]
    need(isinstance(authority, list) and len(authority) == len(required), "EXACT_ENABLED_AUTHORITY")
    seen = set()
    for row in authority:
        need(isinstance(row, dict) and set(row) == {"playbook_id", "version", "client_id", "target_id",
            "fingerprint", "activated_by", "activated_at", "promotion"}, "EXACT_ACTIVATION_PROOF")
        key = tuple(row[k] for k in ("playbook_id", "version", "client_id", "target_id", "fingerprint"))
        need(key in required and key not in seen and row["activated_by"] and row["activated_at"],
             "ORIGINAL_IMMUTABLE_ACTIVATION")
        seen.add(key)
        grant = row["promotion"]
        need(isinstance(grant, dict) and set(grant) == {"approval_id", "approved_at", "expires_at", "record_sha256"}
             and grant["approval_id"] and _hex(grant["record_sha256"]), "EXACT_PROMOTION_PROOF")
        start, end = (datetime.fromisoformat(grant[k]) for k in ("approved_at", "expires_at"))
        need(start.tzinfo is not None and end.tzinfo is not None and start < end, "FINITE_PROMOTION")
    catalogue = proof["registered_bindings"]
    need(isinstance(catalogue, list) and len(catalogue) <= 100
         and len({r["playbook_id"] for r in catalogue}) == len(catalogue)
         and all(set(r) == {"playbook_id", "read_capabilities", "action_capabilities"} for r in catalogue)
         and proof["delegated_playbook_ids"] == ["jason_activity_log", "vulscan_multi_device_split"],
         "EXACT_BINDING_CATALOGUE")
    return proof


def build_plan(*, source_sha, reviewed_sha, rollback_sha, owner_policy, native_config,
               before, selection_policy, evidence):
    from tools.owner_objective_journal_admission import validate_before
    need(all(_hex(value, 40) for value in (source_sha, reviewed_sha, rollback_sha)),
         "EXACT_REVIEWED_SOURCE")
    owner, cfg = a.owner_from(owner_policy), a.document(native_config)
    need(cfg.get("production_release_contract_version") == "2.0.0"
         and COMPONENT in cfg.get("operations", []) and cfg.get("enabled") is True
         and cfg.get("source_sha") == rollback_sha
         and cfg.get("tenant_id") == owner.tenant and cfg.get("owner_oid") == owner.owner_oid
         and cfg.get("owner_identity_id") == owner.owner_principal and _hex(cfg.get("policy_digest")),
         "INDEPENDENT_PRODUCTION_V2_REGISTRATION")
    need(isinstance(before, bytes) and 0 < len(before) <= 131072, "EXISTING_FIXED_POLICY")
    after = selection.policy_bytes(selection_policy)
    need(0 < len(after) <= 131072 and after != before, "EXACT_CHANGED_POLICY")
    fields = {"consumers", "canonical_files", "protected_peers", "freeze_sha256", "journal_admission",
              "validation", "baseline_health", "baseline_worker", "owner_lock_inode", "consumer_processes"}
    need(ticket.release_boundary_valid(evidence, fields), "EXACT_OBSERVATION")
    validate_before(evidence["journal_admission"])
    need(set(evidence["consumer_processes"]) == set(CONSUMERS) and all(
        set(value) == {"pid", "started_at"} and type(value["pid"]) is int and value["pid"] > 0
        and isinstance(value["started_at"], str) and value["started_at"]
        for value in evidence["consumer_processes"].values()), "ACTUAL_CONSUMER_PROCESSES")
    need(type(evidence["owner_lock_inode"]) is int
         and evidence["owner_lock_inode"] > 0, "FIXED_RELEASE_STATE")
    for field, names in (("consumers", CONSUMERS), ("protected_peers", PEERS)):
        need(set(evidence[field]) == set(names), "EXACT_CONTAINERS")
        for name, row in evidence[field].items():
            expected = {"container_id", "image_id", "config_sha256"}
            if field == "consumers":
                expected.add("revision_sha")
            else:
                expected.add("running")
                need(type(row.get("running")) is bool
                     and (row["running"] or name == "jason-pmv4-shadow-gateway"), "EXACT_PEER_RUNNING_STATE")
            need(set(row) == expected and _hex(row["container_id"])
                 and (field != "consumers" or _hex(row["revision_sha"], 40))
                 and _hex(row["config_sha256"]) and re.fullmatch(r"sha256:[0-9a-f]{64}", row["image_id"]),
                 "FIXED_IMAGE_AND_CONFIGURATION")
    need(set(evidence["canonical_files"]) == {str(REGISTRY), str(ticket.WORK_DB), str(ticket.PROMOTION_DB)}
         and all(set(row) == {"device", "inode", "uid", "gid"} and row["uid"] == row["gid"] == 1000
                 and type(row["inode"]) is int and row["inode"] > 0
                 for row in evidence["canonical_files"].values()), "CANONICAL_STORES")
    _selection_semantics(a.document(before, 131072), selection_policy, evidence["validation"])
    plan = ExternalJsonSelectionPlan(source_sha, reviewed_sha, rollback_sha, owner_policy, native_config,
                                    before, after, deepcopy(evidence))
    verify_readbacks(plan, evidence["baseline_health"], evidence["baseline_worker"], after=False, fresh=False)
    return plan


def validate_plan(plan):
    need(type(plan) is ExternalJsonSelectionPlan, "EXACT_PLAN_TYPE")
    rebuilt = build_plan(source_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha, rollback_sha=plan.rollback_sha,
        owner_policy=plan.owner_policy, native_config=plan.native_config, before=plan.before,
        selection_policy=a.document(plan.after, 131072), evidence=plan.evidence)
    need(rebuilt == plan, "EXACT_REBUILT_PLAN")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    cfg = a.document(plan.native_config)
    # The prior publisher's full transition renderer preserves every value,
    # including client/target, read capabilities and explicit hold context.
    proxy = type("SelectionDiff", (), {"evidence": plan.evidence["validation"]})()
    impact = ("Pause/drain; publish/reload same Runtime/MCP/Ticket Core. "
              + selection._selection_diff(proxy)
              + (" Normal release policy remains unchanged." if "release_policy_sha256" in plan.evidence else ""))
    exclusions = ("No image, grant, activation or promotion change; no provider calls by this publisher or acceptance claim. "
                  "New holds are disabled first. Rollback re-drains and restores the exact prior policy, retaining disabled holds.")
    need(len(impact) <= 800 and len(exclusions) <= 800 and len(p.canonical(plan.scope())) <= 160000,
         "OWNER_REVIEW_TOO_LARGE")
    args = dict(component_id=COMPONENT, candidate_sha=plan.source_sha, rollback_sha=plan.rollback_sha,
        scope_sha256=plan.digest, manifest_sha256=plan.digest, action_id=ACTION, scope_schema_id=SCHEMA,
        selection_policy_sha256=sha256(plan.after).hexdigest())
    return ReviewedNativeProfile(COMPONENT, cfg["policy_digest"], "Publish exact external ticket JSON selection",
        impact, exclusions, ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1],
                              "arguments": args},), maximum_lifetime_seconds=900)


class SignedExternalJsonSelectionDecision(a.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def verify_readbacks(plan, health, worker, *, after, fresh=True):
    need(isinstance(health, dict) and set(health) == set(CONSUMERS[:2]), "ACTUAL_ADMIN_CONSUMERS")
    validation = plan.evidence["validation"]
    expected = validation["selection_after" if after else "selection_before"]
    for name, value in health.items():
        need(isinstance(value, dict) and set(value) == selection.HEALTH_FIELDS
             and value["selection_status"] == "ready"
             and value["effective_selection_path"] == value["required_selection_path"] == str(POLICY)
             and value["registry_path"] == str(REGISTRY) and value["promotion_db"] == str(ticket.PROMOTION_DB)
             and value["selection_bindings_sha256"] == expected["bindings_sha256"]
             and value["status"] in ("ready", "inactive"), "ACTUAL_ADMIN_POLICY_AND_STORES")
        # A restarted container may still use namespace PID 1. The host also
        # checks changed Docker start time/PID for each exact retained container.
        baseline = plan.evidence["baseline_health"][name]
        stable = selection.HEALTH_FIELDS - {"process_id", "selection_status", "selection_bindings_sha256"}
        need(all(value[k] == baseline[k] for k in stable), "ADMIN_AUTHORITY_CHANGED")
    need(isinstance(worker, dict) and set(worker) == {"child_readback", "exclusive_owner"}, "ACTUAL_DISPATCH_CHILD")
    proof, owner = worker["child_readback"], worker["exclusive_owner"]
    identity = plan.evidence["consumers"][ticket.CONTAINER]
    need(proof.get("status") == "ready" and proof.get("hosting") == "external"
         and proof.get("worker_enabled") is True and proof.get("source_revision") == identity["revision_sha"]
         and proof.get("work_db") == str(ticket.WORK_DB) and proof.get("promotion_db") == str(ticket.PROMOTION_DB)
         and proof.get("registry_path") == str(REGISTRY)
         and proof.get("effective_selection_path") == proof.get("required_selection_path") == str(POLICY)
         and proof.get("selection_status") == "ready"
         and proof.get("selection_bindings_sha256") == expected["bindings_sha256"]
         and proof.get("selection_count") == len(expected["bindings"])
         and proof.get("binding_catalogue") == validation["registered_bindings"]
         and proof.get("delegated_playbook_ids") == validation["delegated_playbook_ids"]
         and owner.get("container_id") == identity["container_id"]
         and owner.get("lock_inode") == plan.evidence["owner_lock_inode"], "EXCLUSIVE_CHILD_CONSUMED_POLICY")
    holds = proof.get("ticket_holds")
    need(isinstance(holds, list) and holds == sorted(holds)
         and all(isinstance(r, list) and len(r) == 2 and all(type(v) is int and v > 0 for v in r) for r in holds)
         and len({r[0] for r in holds}) == len(holds)
         and proof.get("held_ticket_count") == len(holds) and proof.get("ticket_holds_sha256") == _hash(holds)
         and all(dict(holds).get(int(k)) == v for k, v in expected["ticket_holds"].items()),
         "ACTUAL_STATIC_AND_CHILD_HOLDS")
    process = proof.get("process")
    need(isinstance(process, dict) and set(process) == {"pid", "start_ticks", "boot_id"}
         and type(process["pid"]) is int and process["pid"] > 0
         and type(process["start_ticks"]) is int and process["start_ticks"] > 0, "ACTUAL_PROCESS_IDENTITY")
    if fresh:
        need(process != plan.evidence["baseline_worker"]["child_readback"]["process"],
             "OLD_DISPATCH_PROCESS_PROOF")
    return deepcopy(dict(health=health, worker=worker))


def retained_intent(plan, reference):
    validate_plan(plan)
    a.reference_fields(reference)
    encode = lambda value: base64.b64encode(value).decode()
    return dict(scope=plan.scope(), scope_sha256=plan.digest, teams_claim=reference,
        authority_kind="verified_original_teams_plan", owner_policy=encode(plan.owner_policy),
        native_config=encode(plan.native_config), before=encode(plan.before), after=encode(plan.after))


def restore_intent(row):
    need(isinstance(row, dict) and set(row) == {"scope", "scope_sha256", "teams_claim", "authority_kind",
         "owner_policy", "native_config", "before", "after"}
         and row["authority_kind"] == "verified_original_teams_plan", "RETAINED_INTENT")
    scope = row["scope"]
    need(scope.get("action") == ACTION and scope.get("scope_schema_id") == SCHEMA
         and _hash(scope) == row["scope_sha256"], "RETAINED_SCOPE")
    decode = lambda value: base64.b64decode(value, validate=True)
    plan = build_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        rollback_sha=scope["rollback_sha"], owner_policy=decode(row["owner_policy"]),
        native_config=decode(row["native_config"]), before=decode(row["before"]),
        selection_policy=a.document(decode(row["after"]), 131072), evidence=scope["observed"])
    need(retained_intent(plan, row["teams_claim"]) == row, "RETAINED_EXACT_POLICY_AND_CLAIM")
    return plan, row["teams_claim"]


def rollback(plan, *, host, reference):
    host.arm_and_drain(plan, reference)
    host.pause_consumers(plan, reference)
    host.restore_policy(plan, reference)
    host.resume_consumers(plan, reference)
    host.restore_admission(plan, reference)
    proof = host.verify_loaded(plan, reference, after=False)
    host.record_result(plan, reference, ROLLED_BACK, proof)
    return {"status": ROLLED_BACK, "scope_sha256": plan.digest}


def transact(plan, *, host, decision):
    validate_plan(plan)
    need(type(decision) is SignedExternalJsonSelectionDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host.bind_original(decision, reference)
        host.retain_intent(retained_intent(plan, reference))
        try:
            host.arm_and_drain(plan, reference, forward=True)
            host.revalidate_quiescent(plan, reference)
            host.pause_consumers(plan, reference, forward=True)
            host.apply_policy(plan, reference)
            host.retain_applied(plan, reference)
            host.resume_consumers(plan, reference, forward=True)
            host.restore_admission(plan, reference, forward=True)
            proof = host.verify_loaded(plan, reference, after=True)
            host.record_result(plan, reference, RESULT, proof)
        except BaseException:
            if host.terminal_result(plan, reference) != RESULT:
                rollback(plan, host=host, reference=reference)
            raise
        return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))


def recover(row, *, host, decision):
    plan, reference = restore_intent(row)
    need(type(decision) is SignedExternalJsonSelectionDecision, "ORIGINAL_SIGNED_OWNER_DECISION_REQUIRED")
    with host.lock():
        host.plan = plan
        actual, outcome = decision.retained(plan)
        need(actual == reference, "RECOVERY_ORIGINAL_CLAIM")
        if outcome is not None:
            return outcome
        host.bind_original(decision, reference)
        terminal = host.terminal_result(plan, reference)
        if terminal == RESULT:
            # Durable actual-consumer receipt proves the past effect even if a
            # finite execution promotion has expired. No fresh publication.
            return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))
        if terminal == ROLLED_BACK:
            host.verify_restored(plan, reference)
            return {"status": ROLLED_BACK, "scope_sha256": plan.digest}
        if host.applied_retained(plan, reference):
            try:
                proof = host.verify_loaded(plan, reference, after=True)
            except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
                pass
            else:
                host.record_result(plan, reference, RESULT, proof)
                return decision.complete(plan, native_readback=lambda ref: host.native_readback(plan, ref))
        return rollback(plan, host=host, reference=reference)


# This finite program reads the already mounted canonical stores. It imports
# the installed shared parser/binding implementation, never builds an app.
_SELECTION_CODE = """
import json,os,sys
from pathlib import Path
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from jason_runtime.json_external_selection_validation import (
    validate_transition,REGISTRY,PROMOTIONS,WORK,QUESTIONS,POLICY,CONSUMERS)
assert len(sys.argv)==2 and sys.argv[1] in CONSUMERS
assert os.environ.get('JASON_JSON_PLAYBOOK_DB')==str(REGISTRY)
assert os.environ.get('JASON_AUTONOMY_PROMOTION_DB')==str(PROMOTIONS)
assert os.environ.get('JASON_AUTONOMY_WORKER_DB')==str(WORK)
assert os.environ.get('JASON_REGISTERED_JSON_SHADOW_POLICY')==str(POLICY)
if sys.argv[1] in ('jason-runtime','jason-pmv4-ticket-core'):
 assert os.environ.get('JASON_TICKET_WORKER_HOSTING','').strip().casefold()=='external'
if sys.argv[1]=='jason-pmv4-ticket-core':
 assert os.environ.get('JASON_AUTONOMY_WORKER_ENABLED','').strip().casefold() in ('1','true','yes','on')
raw=sys.stdin.buffer.read(262145);assert 0<len(raw)<=262144
payload=json.loads(raw);assert set(payload)=={'before','after'}
canonical=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
db=SQLitePlaybookRegistry(REGISTRY,read_only=True)
try:
 result=validate_transition(canonical(payload['before']),canonical(payload['after']),
  registry=db,promotion_db=PROMOTIONS,work_db=WORK,question_db=QUESTIONS)
finally:db.close()
print(json.dumps(result,sort_keys=True,separators=(',',':'),allow_nan=False))
"""


def _worker_baseline(proof, owner):
    keys = {"status", "hosting", "worker_enabled", "source_revision", "work_db", "promotion_db", "registry_path",
            "effective_selection_path", "required_selection_path", "selection_status", "selection_bindings_sha256",
            "selection_count", "binding_catalogue", "delegated_playbook_ids", "ticket_holds", "ticket_holds_sha256",
            "held_ticket_count", "process"}
    need(keys <= set(proof), "LOADED_CHILD_SCHEMA")
    return dict(child_readback={key: proof[key] for key in keys},
        exclusive_owner={key: owner[key] for key in ("container_id", "lock_inode", "lock_owner_pid")})


class ExternalJsonSelectionHost(ticket.TicketCoreReleaseHost):
    """Fixed three-container ports under the existing shared host release lock."""

    def __init__(self, candidate, reviewed):
        super().__init__(candidate, reviewed)
        self._decision = None
        self._admission = None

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
        # RetainedJournalAdmission holds its existing journal maintenance lock
        # through admission restoration and fresh readback, then closes here.
        with super().lock():
            try:
                yield
            finally:
                if self._admission is not None:
                    self._admission.close()
                    self._admission = None

    @staticmethod
    def _identity(row, *, consumer=True):
        value = dict(container_id=row["Id"], image_id=row["Image"],
                     config_sha256=ticket.config_fingerprint(row))
        if consumer:
            labels = row["Config"].get("Labels", {})
            value["revision_sha"] = labels.get("com.teamaot.jason.source_revision") or labels.get("org.opencontainers.image.revision")
        return value

    def _peers(self):
        result = {}
        for name in PEERS:
            row = self._container(name)
            running = row["State"]["Running"]
            need(type(running) is bool and (running or name == "jason-pmv4-shadow-gateway"),
                 "REQUIRED_PROTECTED_PEER_RUNNING")
            result[name] = dict(self._identity(row, consumer=False), running=running)
        return result

    def _consumer(self, name):
        need(name in CONSUMERS, "FIXED_CONSUMER")
        row = self._container(name)
        env = ticket.environment(row)
        # Runtime/MCP preserve an absent setting and load the existing fixed Root
        # default. Their actual effective path is still required by readback.
        # Explicit empty/foreign values and Ticket Core absence remain denied.
        fixed_policy = (env.get(ticket.POLICY_ENV) == str(POLICY)
            or (name in CONSUMERS[:2] and ticket.POLICY_ENV not in env))
        need(env.get(ticket.REGISTRY_ENV) == str(REGISTRY)
             and fixed_policy
             and env.get("JASON_AUTONOMY_PROMOTION_DB") == str(ticket.PROMOTION_DB)
             and env.get("JASON_AUTONOMY_WORKER_DB") == str(ticket.WORK_DB), "ALIGNED_ACTUAL_CONSUMERS")
        if name in ("jason-runtime", ticket.CONTAINER):
            need(env.get("JASON_TICKET_WORKER_HOSTING", "").strip().casefold() == "external",
                 "EXTERNAL_TICKET_WORKER_REQUIRED")
        if name == ticket.CONTAINER:
            ticket.exact_baseline(row)
        for path in (REGISTRY, ticket.PROMOTION_DB, ticket.WORK_DB):
            matching = [item for item in ticket.mounts(row) if item[0] == "bind" and item[3] is True
                and Path(item[2]) in path.parents
                and str(Path(item[1]) / path.relative_to(item[2])) == str(path)]
            need(len(matching) == 1, "ACTUAL_SHARED_STORE_MOUNT")
        need(ticket.READBACK_MOUNT in ticket.mounts(row), "FIXED_READONLY_POLICY_MOUNT")
        return row

    def _consumer_ready(self, name):
        row = self._consumer(name)
        if name == "jason-mcp-pilot":
            # MCP's unchanged image has no Docker HEALTHCHECK. Use its existing
            # fixed loopback route, bound to the same actual container/process.
            return a.mcp_readiness(row, docker=self._docker,
                read_container=lambda: self._consumer(name))
        need(row["State"]["Running"] is True
             and (row["State"].get("Health") or {}).get("Status") == "healthy", "ACTUAL_CONSUMER_HEALTH")
        return row

    def _health(self, name):
        need(name in CONSUMERS[:2], "ACTUAL_ADMIN_HEALTH")
        return a.document(self._docker("exec", "--user", "1000:1000", name,
            "python3", "-I", "-B", "-c", selection._HEALTH_CODE, str(a._HEALTH_PORTS[name]), timeout=15), 65536)

    def _validation(self, before, after):
        payload = p.canonical({"before": a.document(before, 131072), "after": a.document(after, 131072)})
        need(len(payload) <= 262144, "BOUNDED_POLICY_PAIR")
        values = []
        for name in CONSUMERS:
            self._consumer(name)
            raw = self._docker("exec", "-i", "--user", "1000:1000", name,
                "python3", "-B", "-c", _SELECTION_CODE, name, input=payload, timeout=30)
            values.append(a.document(raw, 262144))
        need(values[0] == values[1] == values[2], "THREE_CONSUMER_PARSER_AND_STORE_PARITY")
        _selection_semantics(a.document(before, 131072), a.document(after, 131072), values[0])
        return values[0]

    def inspect(self, selection_policy):
        from tools import owner_objective_maintenance_anchor as anchor
        from tools.owner_objective_journal_admission import inspect_before
        pins = self.boundary_pins()
        anchor.context(p, pins)
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        before = install.read(POLICY, 0, 0o444, maximum=131072)
        owner = install.read(p.OWNER_POLICY, 0, 0o444)
        cfg = install.read(p.CONFIG, 0, 0o600)
        consumers, processes = {}, {}
        for name in CONSUMERS:
            row = self._consumer_ready(name)
            consumers[name] = self._identity(row)
            processes[name] = dict(pid=row["State"]["Pid"], started_at=row["State"]["StartedAt"])
        proof, owner_lock = self._loaded()
        evidence = dict(consumers=consumers, consumer_processes=processes,
            canonical_files=self._files(str(REGISTRY)), protected_peers=self._peers(),
            **ticket.observe_release_boundary(self), journal_admission=inspect_before(),
            validation=self._validation(before, selection.policy_bytes(selection_policy)),
            baseline_health={name: self._health(name) for name in CONSUMERS[:2]},
            baseline_worker=_worker_baseline(proof, owner_lock), owner_lock_inode=owner_lock["lock_inode"])
        plan = build_plan(source_sha=self.candidate, reviewed_sha=self.reviewed,
            rollback_sha=a.document(cfg)["source_sha"], owner_policy=owner, native_config=cfg,
            before=before, selection_policy=selection_policy, evidence=evidence)
        self.plan = plan
        return plan

    def inspect_for_teams(self, plan, reference):
        a.reference_fields(reference)
        self._own_reference = reference
        need(self.inspect(a.document(plan.after, 131072)) == plan, "CURRENT_REVIEW_CHANGED")
        return plan

    def bind_original(self, decision, reference):
        need(type(decision) is SignedExternalJsonSelectionDecision, "ORIGINAL_DECISION")
        self._decision, self._own_reference = decision, reference

    def retain_intent(self, row):
        plan, reference = restore_intent(row)
        need(plan == self.plan and reference == self._own_reference, "EXACT_ORIGINAL_INTENT")
        self._record(plan, "intent", row)

    def _same_consumers(self, plan, *, running=None, fresh=False):
        for name in CONSUMERS:
            row = self._consumer(name)
            need(self._identity(row) == plan.evidence["consumers"][name], "RETAINED_CONTAINER_CHANGED")
            if running is not None:
                need(row["State"]["Running"] is running, "CONSUMER_RUNNING_STATE")
            if fresh:
                original = plan.evidence["consumer_processes"][name]
                need(row["State"]["StartedAt"] != original["started_at"]
                     and row["State"]["Pid"] != original["pid"], "CONSUMER_RESTART_NOT_PROVEN")

    def _retained(self, plan, reference):
        self.boundary_pins(execution=True)
        need(self._held and type(plan) is ExternalJsonSelectionPlan and self.plan == plan
             and type(self._decision) is SignedExternalJsonSelectionDecision, "HELD_ORIGINAL_TRANSACTION")
        original = a.document(install.read(self._path(plan, "intent"), 0, 0o400, maximum=2_000_000), 2_000_000)
        need(restore_intent(original) == (plan, reference), "EXACT_RETAINED_POLICY_AND_CLAIM")
        actual, outcome = self._decision.retained(plan)
        need(actual == reference and outcome is None, "ORIGINAL_UNRESOLVED_SIGNED_CLAIM")
        need(ticket.verify_release_boundary(self, plan.evidence)
             and self._files(str(REGISTRY)) == plan.evidence["canonical_files"]
             and self._peers() == plan.evidence["protected_peers"], "PROTECTED_BASELINE_CHANGED")
        need(install.read(p.CONFIG, 0, 0o600) == plan.native_config
             and install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy, "NATIVE_OWNER_REGISTRATION_CHANGED")
        need(install.read(POLICY, 0, 0o444, maximum=131072) in (plan.before, plan.after), "FOREIGN_POLICY_CHANGE")
        self._same_consumers(plan)

    def _journal(self, plan, reference):
        if self._admission is None:
            from tools.owner_objective_journal_admission import RetainedJournalAdmission
            self._admission = RetainedJournalAdmission(scope_sha256=plan.digest, reference=reference,
                before=plan.evidence["journal_admission"], require_original_claim=lambda: self._retained(plan, reference))
        return self._admission

    @staticmethod
    def _process(row):
        return dict(container_id=row["Id"], started_at=row["State"]["StartedAt"])

    def _continuous_fence(self, plan, reference, row):
        """Exact current process, or a retained restart wholly behind the pause."""
        process = self._process(row)
        barrier = self._journal(plan, reference)
        paths = sorted(p.LEDGER.glob(plan.digest + ".fenced-" + _hash(process) + "-*.json"))
        need(len(paths) <= 8, "BOUNDED_FENCE_HISTORY")
        for path in paths:
            value = a.document(install.read(path, 0, 0o400, maximum=2_000_000), 2_000_000)
            need(set(value) == {"scope_sha256", "teams_claim", "process", "local_fence", "proof_kind"}
                 and value["scope_sha256"] == plan.digest and value["teams_claim"] == reference
                 and value["process"] == process
                 and value["proof_kind"] in ("completed-local-scan", "continuously-blocked-restart"),
                 "ORIGINAL_PROCESS_FENCE")
            try:
                barrier.continuously_blocked_since(value["local_fence"])
            except PermissionError:
                continue  # An older cycle cannot exempt the current child.
            return value["local_fence"]
        return self._restart_fence(plan, reference, row)

    def _restart_fence(self, plan, reference, row):
        process = self._process(row)
        paths = sorted(p.LEDGER.glob(plan.digest + ".restart-intent-*.json"))
        need(len(paths) <= 8, "BOUNDED_RESTART_HISTORY")
        matches = []
        for path in paths:
            value = a.document(install.read(path, 0, 0o400, maximum=2_000_000), 2_000_000)
            need(set(value) == {"scope_sha256", "teams_claim", "before_process", "requested_at",
                 "selection_policy_sha256", "local_fence"} and value["scope_sha256"] == plan.digest
                 and value["teams_claim"] == reference
                 and set(value["before_process"]) == {"container_id", "started_at"}
                 and value["selection_policy_sha256"] in (sha256(plan.before).hexdigest(), sha256(plan.after).hexdigest()),
                 "ORIGINAL_RESTART_INTENT")
            original = value["before_process"]
            if original["container_id"] != process["container_id"] or original == process:
                continue
            requested = datetime.fromisoformat(value["requested_at"])
            started = datetime.fromisoformat(process["started_at"].replace("Z", "+00:00"))
            need(requested.tzinfo is not None and started.tzinfo is not None, "RESTART_AWARE_IDENTITY")
            if not requested <= started <= datetime.now(timezone.utc):
                continue
            observed_path = self._path(plan, "restart-observed-" + _hash(original))
            if os.path.lexists(observed_path):
                observed = a.document(install.read(observed_path, 0, 0o400))
                need(set(observed) == {"scope_sha256", "teams_claim", "restart_intent_sha256", "process"}
                     and observed["scope_sha256"] == plan.digest and observed["teams_claim"] == reference
                     and observed["restart_intent_sha256"] == _hash(value), "ORIGINAL_RESTART_OBSERVATION")
                if observed["process"] != process:
                    continue
            try:
                self._journal(plan, reference).continuously_blocked_since(value["local_fence"])
            except PermissionError:
                continue  # A resume intent/effect excludes this narrow proof.
            matches.append(value)
        need(len(matches) <= 1, "AMBIGUOUS_RESTART_PROOF")
        if not matches:
            return None
        value = matches[0]
        self._record(plan, "restart-observed-" + _hash(value["before_process"]),
            dict(scope_sha256=plan.digest, teams_claim=reference, restart_intent_sha256=_hash(value), process=process))
        return value["local_fence"]

    def arm_and_drain(self, plan, reference, *, forward=False):
        self._retained(plan, reference)
        if forward:
            ticket.require_forward_release_boundary(self, plan)
        barrier = self._journal(plan, reference)
        barrier.arm_and_drain()
        row = self._consumer(ticket.CONTAINER)
        process = self._process(row)
        proof = self._continuous_fence(plan, reference, row)
        if row["State"]["Running"]:
            # A running replacement must itself finish a scan after its newly
            # retained child intent; the old child's scan is insufficient.
            proof = barrier.fence_ticket_core(container_id=row["Id"],
                owner_lock_inode=plan.evidence["owner_lock_inode"], original_fence=proof)
            kind = "completed-local-scan"
        else:
            need(proof is not None, "STOPPED_CHILD_REQUIRES_ORIGINAL_FENCE")
            kind = "continuously-blocked-restart"
        suffix = "fenced-" + _hash(process) + "-" + str(proof["cycle"])
        path = self._path(plan, suffix)
        if not os.path.lexists(path):
            self._record(plan, suffix, dict(scope_sha256=plan.digest, teams_claim=reference,
                process=process, local_fence=proof, proof_kind=kind))

    def revalidate_quiescent(self, plan, reference):
        self._retained(plan, reference)
        ticket.require_forward_release_boundary(self, plan)
        need(self._validation(plan.before, plan.after) == plan.evidence["validation"],
             "QUIESCENT_AUTHORITY_OR_CLAIM_CHANGED")

    def pause_consumers(self, plan, reference, *, forward=False):
        self._retained(plan, reference)
        if forward:
            ticket.require_forward_release_boundary(self, plan)
        # Core first: the exact failed scan has completed after this barrier arm.
        for name in (ticket.CONTAINER, *CONSUMERS[:2]):
            self._retained(plan, reference)
            if forward:
                ticket.require_forward_release_boundary(self, plan)
            row = self._consumer(name)
            if row["State"]["Running"]:
                self._docker("stop", "--time", "30", row["Id"], timeout=90)
        self._same_consumers(plan, running=False)

    def apply_policy(self, plan, reference):
        self._retained(plan, reference)
        ticket.require_forward_release_boundary(self, plan)
        self._same_consumers(plan, running=False)
        need(install.read(POLICY, 0, 0o444, maximum=131072) == plan.before, "BEFORE_POLICY_CHANGED")
        install.write_root(POLICY, plan.before, plan.after, 0o444)

    def restore_policy(self, plan, reference):
        self._retained(plan, reference)
        self._same_consumers(plan, running=False)
        current = install.read(POLICY, 0, 0o444, maximum=131072)
        need(current in (plan.before, plan.after), "FOREIGN_POLICY_BLOCKS_ROLLBACK")
        if current != plan.before:
            install.write_root(POLICY, plan.after, plan.before, 0o444)

    def retain_applied(self, plan, reference):
        self._retained(plan, reference)
        need(install.read(POLICY, 0, 0o444, maximum=131072) == plan.after, "APPLIED_POLICY_READBACK")
        self._record(plan, "applied", dict(scope_sha256=plan.digest, teams_claim=reference,
                                         selection_policy_sha256=sha256(plan.after).hexdigest()))

    def applied_retained(self, plan, reference):
        path = self._path(plan, "applied")
        if not os.path.lexists(path):
            return False
        need(a.document(install.read(path, 0, 0o400)) == dict(scope_sha256=plan.digest, teams_claim=reference,
             selection_policy_sha256=sha256(plan.after).hexdigest()), "APPLIED_RECEIPT_BINDING")
        return True

    def resume_consumers(self, plan, reference, *, forward=False):
        for name in CONSUMERS:
            self._retained(plan, reference)
            promoting = forward or install.read(POLICY, 0, 0o444, maximum=131072) == plan.after
            if promoting:
                ticket.require_forward_release_boundary(self, plan)
            row = self._consumer(name)
            if not row["State"]["Running"]:
                if name == ticket.CONTAINER:
                    original = self._process(row)
                    fence = self._continuous_fence(plan, reference, row)
                    need(fence is not None, "RESTART_REQUIRES_ORIGINAL_FENCE")
                    intent_path = self._path(plan, "restart-intent-" + _hash(original))
                    if os.path.lexists(intent_path):
                        intent = a.document(install.read(intent_path, 0, 0o400, maximum=2_000_000), 2_000_000)
                        need(intent["scope_sha256"] == plan.digest and intent["teams_claim"] == reference
                             and intent["before_process"] == original and intent["local_fence"] == fence,
                             "RESTART_ORIGINAL_NO_EFFECT_PROOF")
                    else:
                        need(len(list(p.LEDGER.glob(plan.digest + ".restart-intent-*.json"))) < 8,
                             "BOUNDED_RESTART_HISTORY")
                        intent = dict(scope_sha256=plan.digest, teams_claim=reference, before_process=original,
                            requested_at=datetime.now(timezone.utc).isoformat(),
                            selection_policy_sha256=sha256(install.read(POLICY, 0, 0o444, maximum=131072)).hexdigest(),
                            local_fence=fence)
                        self._record(plan, "restart-intent-" + _hash(original), intent)
                    self._journal(plan, reference).continuously_blocked_since(fence)
                if promoting:
                    ticket.require_forward_release_boundary(self, plan)
                self._docker("start", row["Id"], timeout=60)
                if name == ticket.CONTAINER:
                    current = self._consumer(name)
                    observed = self._process(current)
                    need(observed["container_id"] == original["container_id"] and observed != original,
                         "EXACT_RESTART_START_IDENTITY")
                    self._record(plan, "restart-observed-" + _hash(original),
                        dict(scope_sha256=plan.digest, teams_claim=reference,
                             restart_intent_sha256=_hash(intent), process=observed))
        self._same_consumers(plan, running=True, fresh=True)

    def restore_admission(self, plan, reference, *, forward=False):
        self._retained(plan, reference)
        if forward or install.read(POLICY, 0, 0o444, maximum=131072) == plan.after:
            ticket.require_forward_release_boundary(self, plan)
        self._journal(plan, reference).resume()
        self._journal(plan, reference).assert_restored()

    def verify_loaded(self, plan, reference, *, after):
        deadline = time.monotonic() + 180
        failure = None
        while time.monotonic() < deadline:
            try:
                self._retained(plan, reference)
                self._journal(plan, reference).assert_restored()
                self._same_consumers(plan, running=True, fresh=True)
                need(install.read(POLICY, 0, 0o444, maximum=131072) == (plan.after if after else plan.before),
                     "CURRENT_POLICY_CHANGED")
                for name in CONSUMERS:
                    self._consumer_ready(name)
                if after:
                    current = self._validation(plan.before, plan.after)
                    need(all(current[key] == plan.evidence["validation"][key]
                             for key in VALIDATION_FIELDS - {"claim_guard"}), "POST_PUBLICATION_AUTHORITY_CHANGED")
                child, owner = self._loaded()
                value = verify_readbacks(plan, {name: self._health(name) for name in CONSUMERS[:2]},
                    dict(child_readback=child, exclusive_owner=owner), after=after)
                return value
            except (PermissionError, ValueError, OSError, subprocess.SubprocessError) as exc:
                failure = exc
                time.sleep(2)
        raise PermissionError("EXTERNAL_JSON_POLICY_ACTUAL_CONSUMER_READBACK_TIMEOUT") from failure

    def verify_restored(self, plan, reference):
        return self.verify_loaded(plan, reference, after=False)

    def record_result(self, plan, reference, status, proof):
        self._retained(plan, reference)
        need(status in (RESULT, ROLLED_BACK), "TERMINAL_STATUS")
        verify_readbacks(plan, proof["health"], proof["worker"], after=status == RESULT)
        self._record(plan, "result", dict(status=status, scope_sha256=plan.digest,
                                         teams_claim=reference, readback=proof))

    def terminal_result(self, plan, reference):
        path = self._path(plan, "result")
        if not os.path.lexists(path):
            return None
        row = a.document(install.read(path, 0, 0o400, maximum=2_000_000), 2_000_000)
        need(set(row) == {"status", "scope_sha256", "teams_claim", "readback"}
             and row["scope_sha256"] == plan.digest and row["teams_claim"] == reference
             and row["status"] in (RESULT, ROLLED_BACK), "EXACT_DURABLE_RESULT")
        verify_readbacks(plan, row["readback"]["health"], row["readback"]["worker"], after=row["status"] == RESULT)
        return row["status"]

    def native_readback(self, plan, reference):
        need(self.terminal_result(plan, reference) == RESULT, "DURABLE_ACTUAL_CONSUMER_RECEIPT")
        return a.native_receipt(plan, reference)


def review_publication(candidate, reviewed, rollback, *, selection_policy):
    host = ExternalJsonSelectionHost(candidate, reviewed)
    plan = host.inspect(selection_policy)
    need(plan.rollback_sha == rollback, "EXACT_CURRENT_ROLLBACK_SOURCE")
    approved = profile(plan)
    return dict(scope=plan.scope(), profile=approved.material(), profile_sha256=approved.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    need(isinstance(scope, dict) and scope.get("action") == ACTION
         and scope.get("scope_schema_id") == SCHEMA, "EXACT_PUBLICATION_SCOPE")
    digest = _hash(scope)
    if os.path.lexists(p.LEDGER / (digest + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = ExternalJsonSelectionHost(scope["source_sha"], scope["reviewed_sha"])
    return host.inspect(scope["selection_policy"]).scope() == scope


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


def dispatch_publication_handoff(pins, body, *, host_factory=None, context_factory=None):
    """Consume only the already claimed, exact Root-retained production offer."""
    admission(pins)
    need(isinstance(body, dict) and set(body) == {"scope_sha256", "reference"}
         and _hex(body["scope_sha256"]), "EXACT_HANDOFF")
    a.reference_fields(body["reference"])
    host_factory = ExternalJsonSelectionHost if host_factory is None else host_factory
    context_factory = _historical_context if context_factory is None else context_factory
    path = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    row = None
    if os.path.lexists(path):
        row = a.document(install.read(path, 0, 0o400, maximum=2_000_000), 2_000_000)
        plan, reference = restore_intent(row)
        need(reference == body["reference"] and plan.digest == body["scope_sha256"], "ORIGINAL_RETAINED_HANDOFF")
        host = host_factory(plan.source_sha, plan.reviewed_sha)
        host.plan, host._own_reference = plan, reference
        store, ports = context_factory(plan, pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None and offer["scope"].get("action") == ACTION
             and _hash(offer["scope"]) == body["scope_sha256"], "EXACT_REVIEWED_OFFER")
        host = host_factory(offer["scope"]["source_sha"], offer["scope"]["reviewed_sha"])
        host._own_reference = body["reference"]
        plan = host.inspect(offer["scope"]["selection_policy"])
        need(plan.scope() == offer["scope"] and profile(plan).material() == offer["profile"]
             and profile(plan).sha256 == offer["profile_sha256"], "CURRENT_REVIEW_CHANGED")
        store, ports = context_factory(plan, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"] == plan.scope()
         and offer["profile_sha256"] == profile(plan).sha256, "ORIGINAL_OFFER_RETAINED")
    envelope = store._read(store._plan(body["reference"]["approval_id"]) / "verified-decision.json")["signed_envelope"]
    decision = SignedExternalJsonSelectionDecision(store=store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    reference, outcome = decision.retained(plan)
    need(reference == body["reference"], "ORIGINAL_SIGNED_OWNER_CLAIM")
    if outcome is None:
        if row is None:
            with host.lock():
                outcome = store.complete_expired_unattempted(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc),
                    native_proof=lambda claim: exact_before_scope(plan.scope(), handoff_absent=False))
            if outcome is None:
                try:
                    outcome = transact(plan, host=host, decision=decision)
                except BaseException:
                    if host.terminal_result(plan, reference) != ROLLED_BACK:
                        raise
                    outcome = {"status": ROLLED_BACK, "scope_sha256": plan.digest}
        else:
            outcome = recover(row, host=host, decision=decision)
        if outcome["status"] == ROLLED_BACK:
            with host.lock():
                host.bind_original(decision, reference)
                host.verify_restored(plan, reference)
                raw = install.read(host._path(plan, "result"), 0, 0o400, maximum=2_000_000)
                need(host.terminal_result(plan, reference) == ROLLED_BACK, "EXACT_ROLLBACK_RECEIPT")
                outcome = store.complete_verified_rollback(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc), native_proof=lambda claim:
                    sha256(raw).hexdigest() if claim["claim_id"] == reference["claim_id"] else None)
    need(outcome["status"] in ("verified", "verified_not_started", "verified_rolled_back"), "CANONICAL_TERMINAL_RECEIPT")
    host.boundary_pins(execution=True)
    need(a.document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body, "HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
