"""Typed Teams objective for the existing exact controller-maintenance transaction.

This module is not an issuer and has no command-line or request-selected
execution surface. The Root worker must compose it from a sealed, separately
approved native maintenance scope and the canonical signed Teams decision.
The legacy native bearer verifier and its consumption ledger remain unchanged.

The activation-extension case is dormant until this handler and its native
planning helpers are independently installed in the trusted approval closure.
An existing repair decision cannot authorize that trust transition or this
distinct case. The ordinary closure-refresh installer still requires its own
exact canonical predecessor, protected source and signed native decision.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
from typing import Mapping

from tools import scoped_backport_controller_upgrade_root as native
from tools import scoped_backport_controller_upgrade as upgrade
from tools.pmv4_teams_objective_admission import ReviewedNativeProfile, need
from tools.scoped_backport_release import digest, require_sha, require_hash

CAPABILITY = "release.controller.maintenance.upgrade"
VERSION = "1.0.0"
FINANCE_VERSION = "2.0.0"
FINANCE_ACTION = "ENABLE-EXACT-LORI-FINANCE-NATIVE-RELEASE-PROFILE"
FINANCE_SCOPE_SCHEMA = "finance-lori-controller-source-extension-v1"
# One reviewed case, not a general ability to expand privileged release profiles.
FINANCE_CANDIDATE = "2222174ca0e1ad249bf21163007bb145d6c1b2ea"
FINANCE_ROLLBACK = "86905aa9f438c56b234a09d67a68cc120554fb51"
FINANCE_REVIEWED = "410fde5a62539ae60ce89ff96a138353ad343054"
FINANCE_PRIOR_RELEASE = "release-5117cf9c61035df7"
FINANCE_HOST_BEFORE = "923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517"
FINANCE_HOST_AFTER = "b9e0fe1eab444c3daf4b08661f62b595b9b534d127150c353743ccde8f79b5a1"
COMPONENT = "coordinated-controller"
INSTALL = Path("/usr/local/lib/jason/owner-objective/trusted")
ENTRY = INSTALL / "tools/pmv4_objective_controller_upgrade.py"
SOURCE = "tools/pmv4_objective_controller_upgrade.py"


def _finance_v2_scope(scope):
    """Only the case-specific reviewed Lori controller delta may use V2."""
    need(set(scope) == {
             "action", "candidate_sha", "rollback_sha", "files",
             "installer_sha", "reviewed_sha", "prior_release_id", "release_policy_sha256"}
         and scope.get("candidate_sha") == FINANCE_CANDIDATE
         and scope.get("rollback_sha") == FINANCE_ROLLBACK
         and scope.get("reviewed_sha") == FINANCE_REVIEWED
         and scope.get("prior_release_id") == FINANCE_PRIOR_RELEASE
         and isinstance(scope.get("files"), list) and len(scope["files"]) == 2,
         "LORI_CONTROLLER_CASE_SPECIFIC_SOURCE")
    paths = {str(upgrade.INSTALLED): (FINANCE_HOST_BEFORE, FINANCE_HOST_AFTER),
             str(upgrade.POLICY): (None, None)}
    for row in scope["files"]:
        need(row.get("path") in paths
             and row.get("mode") == ("0444" if row["path"] == str(upgrade.INSTALLED) else "0600"),
             "LORI_CONTROLLER_TWO_ROOT_FILES")
        if row["path"] == str(upgrade.INSTALLED):
            need(row.get("before_sha256") == FINANCE_HOST_BEFORE
                 and row.get("after_sha256") == FINANCE_HOST_AFTER,
                 "LORI_CONTROLLER_ONLY_APPROVED_HOST_BYTES")
        else:
            need(row.get("before_sha256") != row.get("after_sha256")
                 and all(isinstance(row.get(k), str) and len(row[k]) == 64
                         for k in ("before_sha256", "after_sha256")),
                 "LORI_CONTROLLER_POLICY_PIN_ONLY")
    need({row["path"] for row in scope["files"]} == set(paths),
         "LORI_CONTROLLER_EXACT_TWO_ROOT_FILES")


def _dependency_scope(scope):
    fields = {"action", "candidate_sha", "rollback_sha", "files", "closure_schema",
              "installer_sha", "reviewed_sha", "prior_release_id", "release_policy_sha256"}
    staged = scope.get("staged_baseline")
    if "staged_baseline" in scope:
        fields.add("staged_baseline")
        need(isinstance(staged, dict) and set(staged) ==
             {"prior_release_id", "offer_sha256", "receipt_sha256", "readback_sha256",
              "administrator_history_sha256", "peer_snapshot_sha256"}
             and isinstance(staged["prior_release_id"], str)
             and re.fullmatch(r"release-[0-9a-f]{16}", staged["prior_release_id"])
             and staged["prior_release_id"] == scope["prior_release_id"],
             "CONTROLLER_MAINTENANCE_HISTORICAL_BASELINE")
        for key in set(staged) - {"prior_release_id"}:
            require_hash(staged[key], "CONTROLLER_MAINTENANCE_HISTORICAL_BASELINE")
    need(set(scope) == fields
         and scope["closure_schema"] == upgrade.DEPENDENCY_CLOSURE,
         "CONTROLLER_MAINTENANCE_FIXED_CLOSURE")
    paths = [(str(upgrade.NATIVE_ROOT / name), "0444", key in upgrade.DEPENDENCY_SOURCES)
             for key, name in upgrade.CLOSURE_SOURCES.items()]
    paths.append((str(upgrade.POLICY), "0600", False))
    need(isinstance(scope["files"], list) and len(scope["files"]) == len(paths),
         "CONTROLLER_MAINTENANCE_FIXED_FILES")
    for row, (path, mode, may_be_absent) in zip(scope["files"], paths):
        need(isinstance(row, dict) and set(row) ==
             {"path", "mode", "before_sha256", "after_sha256"}
             and row["path"] == path and row["mode"] == mode,
             "CONTROLLER_MAINTENANCE_FIXED_FILES")
        require_hash(row["after_sha256"], "CONTROLLER_MAINTENANCE_AFTER")
        if row["before_sha256"] is None:
            need(may_be_absent, "CONTROLLER_MAINTENANCE_ABSENT_DEPENDENCY")
        else:
            require_hash(row["before_sha256"], "CONTROLLER_MAINTENANCE_BEFORE")


def profile_for(scope, policy_digest, *, contract_version=VERSION):
    helper = isinstance(scope, dict) and scope.get("action") == upgrade.HELPER_ACTION
    if helper:
        files = scope.get("files")
        need("closure_schema" not in scope and contract_version == VERSION and isinstance(files, list) and len(files) == 2
             and all(isinstance(f, dict) and f.get("path") == str(path) and f.get("mode") == mode
                     and f.get("before_sha256") != f.get("after_sha256")
                     and all(re.fullmatch("[0-9a-f]{64}", str(f.get(k, "")))
                             for k in ("before_sha256", "after_sha256"))
                     for f, (path, mode) in zip(files, ((upgrade.NATIVE, "0444"), (upgrade.POLICY, "0600")))),
             "CONTROLLER_HELPER_EXACT_SCOPE")
    need(isinstance(scope, dict) and (helper or scope.get("action") == upgrade.ACTION),
         "CONTROLLER_MAINTENANCE_ACTION")
    for name in ("candidate_sha", "rollback_sha", "installer_sha", "reviewed_sha"):
        require_sha(scope.get(name), "CONTROLLER_MAINTENANCE_" + name.upper())
    require_hash(scope.get("release_policy_sha256"), "CONTROLLER_MAINTENANCE_POLICY")
    need(contract_version in (VERSION, FINANCE_VERSION),
         "CONTROLLER_MAINTENANCE_CONTRACT")
    closure = "closure_schema" in scope
    if closure:
        need(contract_version == VERSION, "CONTROLLER_MAINTENANCE_CLOSURE_CONTRACT")
        _dependency_scope(scope)
    elif contract_version == FINANCE_VERSION:
        _finance_v2_scope(scope)
    value = digest(scope)
    arguments = {"component_id": COMPONENT,
                 "candidate_sha": scope["candidate_sha"],
                 "rollback_sha": scope["rollback_sha"],
                 "scope_sha256": value, "manifest_sha256": value,
                 "release_policy_sha256": scope["release_policy_sha256"]}
    if contract_version == FINANCE_VERSION:
        arguments.update(action_id=FINANCE_ACTION, scope_schema_id=FINANCE_SCOPE_SCHEMA)
    extension = upgrade.activation_extension(scope)
    if extension:
        need(contract_version == VERSION and not helper and not closure, "CONTROLLER_ACTIVATION_CONTRACT")
        return ReviewedNativeProfile(
            COMPONENT, policy_digest,
            "Install the reviewed IT Glue writer activation rules",
            "Replace only the exact controller source and its pinned file digest. "
            "Extend accepted release configurations to support the IT Glue v4 Runtime-only "
            "writer and v5 Runtime/MCP writer pair, with the fixed read-only dedicated "
            "writer AppRole mounts. V5 requires shared writable mutation-claim storage; "
            "mixed activations remain denied. Briefly pause and restore the existing "
            "release listeners, verify protected applications, and restore both original "
            "files if verification fails. Container activation needs its own admitted release.",
            "No application container restart or activation, provider write, credential "
            "creation, grant, standing authority, unrelated policy expansion or Ticket Core change.",
            ({"capability_name": CAPABILITY, "capability_version": VERSION,
              "arguments": {"component_id": COMPONENT,
                            "candidate_sha": scope["candidate_sha"],
                            "rollback_sha": scope["rollback_sha"],
                            "scope_sha256": value, "manifest_sha256": value,
                            "release_policy_sha256": scope["release_policy_sha256"]}},),
            maximum_lifetime_seconds=900)
    return ReviewedNativeProfile(
        COMPONENT, policy_digest,
        ("Repair the coordinated deployment rollback helper" if helper else
         "Install the reviewed Lori-only Root release profile"
         if contract_version == FINANCE_VERSION else
         "Repair the coordinated release controller dependency closure" if closure else
         "Repair the coordinated release controller"),
        ("Replace only the reviewed deployment helper and its policy hash. Pause and restore "
         "the two existing release listeners, verify peers and restore both files on failure."
         if helper else "Replace only the exact reviewed Lori-specific controller source and its pinned "
         "file digest; pause and restore the two existing release listeners under the "
         "native lock, verify protected peers and exact rollback on failure."
         if contract_version == FINANCE_VERSION else
         "Replace the exact coordinated controller, coordinator, two fixed dependencies "
         "and their installed file pins. Pause and restore the two existing release "
         "listeners under the native lock; independently verify installed bytes and "
         "protected peers. Restore every before-image, including prior file absence, "
         "on failure." if closure else
         "Replace only the exact controller source and its pinned file digest; "
         "briefly pause and restore the existing release listeners; verify live "
         "application identity and protected peers. Restore both original files "
         "if verification fails."),
        ("This expands Root's permitted release profiles solely to the existing "
         "AOT Lori mailbox service policy; it does not install the application image, "
         "grant any mail access, add consent, start mail discovery, perform provider "
         "writes, change Ticket Core, or admit any other policy extension."
         if contract_version == FINANCE_VERSION else
         "No application release, container restart, provider write, component enrollment, "
         "permission grant or Ticket Core change. Existing release policy, migrated "
         "readers and host guard are preserved; only the disclosed executable file "
         "pins are updated." if closure else
         "No application container restart, provider write, release promotion, "
         "grant, standing authority, policy expansion or Ticket Core change."),
        ({"capability_name": CAPABILITY, "capability_version": contract_version,
          "arguments": arguments},),
        maximum_lifetime_seconds=900)


def prepare_reviewed_scope(*, installer_sha, candidate_sha, reviewed_sha, rollback_sha,
                           policy_digest, contract_version=VERSION, helper=False):
    """Prepare only Root-derived exact material, never authority."""
    need(not helper or contract_version == VERSION, "CONTROLLER_HELPER_VERSION")
    options = {"helper": True} if helper else {}
    native.verified_teams_source(installer_sha, reviewed_sha, candidate_sha, rollback_sha, **options)
    plan = (native.make_plan(candidate_sha, rollback_sha, **options)
            if helper or contract_version == FINANCE_VERSION
            else native.make_supported_plan(candidate_sha, rollback_sha))
    if plan.closure_schema is not None:
        need(contract_version == VERSION and not helper, "CONTROLLER_MAINTENANCE_CLOSURE_CONTRACT")
        options["closure_schema"] = plan.closure_schema
        native.verified_teams_source(installer_sha, reviewed_sha, candidate_sha, rollback_sha, **options)
    host, manifest, baseline = native.review_baseline(**options)
    scope = native.maintenance_scope(plan, installer_sha, reviewed_sha, manifest, baseline)
    action = ControllerUpgradeObjective(scope, policy_digest, contract_version=contract_version)
    # Verify the actual installed handler, lock-independent live baseline, and
    # no previous attempt before retaining or presenting a new offer.
    need(action.preflight(step_index=0, after_attempt=False) is True,
         "CONTROLLER_MAINTENANCE_REVIEW_PREFLIGHT")
    return scope, action.profile


def claim_reference(claim, profile):
    """Reduce a Root-verified exact claim to durable native provenance."""
    need(isinstance(claim, Mapping) and claim.get("step_index") == 0
         and claim.get("already_verified") is not True,
         "CONTROLLER_MAINTENANCE_CLAIM")
    approval = claim.get("approval_id")
    need(isinstance(approval, str) and re.fullmatch(
        r"planapproval-(?:objective-)?[0-9a-f]{32}", approval),
        "CONTROLLER_MAINTENANCE_APPROVAL")
    step = claim.get("step_material")
    need(isinstance(step, Mapping) and {
        k: step.get(k) for k in ("capability_name", "capability_version", "arguments")
    } == profile.expected_steps()[0], "CONTROLLER_MAINTENANCE_EXACT_STEP")
    for key in ("claim_id", "plan_fingerprint", "owner_evidence_sha256"):
        require_hash(claim.get(key), "CONTROLLER_MAINTENANCE_" + key.upper())
    return {key: claim[key] for key in ("approval_id", "plan_fingerprint", "step_index",
                                       "claim_id", "owner_evidence_sha256")}


class ControllerUpgradeObjective:
    """An installed typed handler, not a caller-configurable mutation port."""

    def __init__(self, scope, policy_digest, *, contract_version=VERSION):
        self._scope = deepcopy(scope)
        self._contract_version = contract_version
        self._options = {"helper": True} if scope.get("action") == upgrade.HELPER_ACTION else {}
        self._baseline_options = dict(self._options)
        if "closure_schema" in scope:
            self._baseline_options["closure_schema"] = scope["closure_schema"]
        self.profile = profile_for(self._scope, policy_digest, contract_version=contract_version)

    def _verify_source(self, *, historical=False):
        need(os.geteuid() == 0 and sys.flags.isolated == 1
             and sys.dont_write_bytecode and Path(__file__).resolve() == ENTRY,
             "CONTROLLER_MAINTENANCE_INSTALLED_ROOT_REQUIRED")
        s = self._scope
        native.verified_teams_source(s["installer_sha"], s["reviewed_sha"],
                                     s["candidate_sha"], s["rollback_sha"], historical=historical, **self._options,
                                     **({"closure_schema": s["closure_schema"]} if "closure_schema" in s else {}))
        need(native.live.trusted_bytes(ENTRY) ==
             native.git("show", s["installer_sha"] + ":" + SOURCE),
             "CONTROLLER_MAINTENANCE_HANDLER_SOURCE_CHANGED")

    def _offer(self):
        self._verify_source()
        s = self._scope
        host, manifest, baseline = native.review_baseline(**self._baseline_options)
        plan = native.plan_for_scope(s)
        need(native.maintenance_scope(plan, s["installer_sha"], s["reviewed_sha"], manifest, baseline)
             == s, "CONTROLLER_MAINTENANCE_SCOPE_CHANGED")
        intent, result = native.attempt_paths(digest(s))
        need(not os.path.lexists(intent) and not os.path.lexists(result),
             "CONTROLLER_MAINTENANCE_PRIOR_ATTEMPT")
        return host, manifest, plan

    def preflight(self, *, step_index, after_attempt):
        need(step_index == 0, "CONTROLLER_MAINTENANCE_STEP")
        if not after_attempt:
            self._offer()
        else:
            # Do not reconstruct a fresh mutation offer after an effect. The
            # exact durable native intent is required for independent readback.
            self._verify_source(historical=True)
        return True

    def execute(self, claim, *, reauthorize):
        expected = claim_reference(claim, self.profile)
        host, manifest, plan = self._offer()

        def authorize(current):
            # Native transaction owns the shared host lock and has independently
            # repeated the exact scope/baseline admission at this point.
            need(current == plan, "CONTROLLER_MAINTENANCE_PLAN_CHANGED")
            verified = claim_reference(reauthorize(), self.profile)
            need(verified == expected, "CONTROLLER_MAINTENANCE_CLAIM_CHANGED")
            return verified["approval_id"], verified

        try:
            native._apply_native(plan, self._scope, host, manifest, authorize=authorize)
        except Exception:
            self.recover_interrupted()
            raise

    def recover_interrupted(self):
        """Only restore an existing unresolved exact Teams before-image.

        Called before accepting new packets after an interrupted worker, and
        after a failed native transaction. Expired votes cannot authorize a
        fresh mutation; historical Root evidence permits only exact rollback.
        """
        scope = self._scope
        scope_hash = digest(scope)
        intent, result = native.attempt_paths(scope_hash)
        if not os.path.lexists(intent) or os.path.lexists(result):
            return False
        self._verify_source(historical=True)
        row = native.live.root_json(intent, max_size=2_000_000)
        need(row.get("authority_kind") == "verified_original_teams_plan"
             and row.get("scope") == scope and row.get("scope_sha256") == scope_hash,
             "CONTROLLER_MAINTENANCE_RECOVERY_SCOPE")
        native.recover(scope["installer_sha"], scope["reviewed_sha"],
                       scope["candidate_sha"], scope["rollback_sha"], scope_hash)
        record = native.live.root_json(result)
        need(record == {"status": "controller_interrupted_rollback_verified",
                        "scope_sha256": scope_hash},
             "CONTROLLER_MAINTENANCE_RECOVERY_NOT_VERIFIED")
        return True

    def readback(self, claim):
        self._verify_source(historical=True)
        # An existing verified claim can be read repeatedly, never executed.
        current = dict(claim, already_verified=False)
        reference = claim_reference(current, self.profile)
        scope = self._scope
        scope_hash = digest(scope)
        intent, result = native.attempt_paths(scope_hash)
        row = native.live.root_json(intent, max_size=2_000_000)
        need(row.get("authority_kind") == "verified_original_teams_plan"
             and row.get("teams_claim") == reference
             and row.get("approval_id") == reference["approval_id"]
             and row.get("scope") == scope and row.get("scope_sha256") == scope_hash,
             "CONTROLLER_MAINTENANCE_NATIVE_INTENT")
        record = native.live.root_json(result)
        need(record == {"status": "controller_installed_verified", "scope_sha256": scope_hash},
             "CONTROLLER_MAINTENANCE_OUTCOME_NOT_VERIFIED")
        plan = native.retained_plan(scope, row.get("before_images"))
        if plan.closure_schema == upgrade.DEPENDENCY_CLOSURE:
            need(native.fresh_installed_report(maintenance_scope=scope_hash) == {
                "status": "controller_installed_verified", "scope_sha256": scope_hash,
                "intent_sha256": digest(row), "result_sha256": digest(record),
                "policy_sha256": sha256(plan.files[-1].after).hexdigest()},
                "CONTROLLER_MAINTENANCE_FRESH_READBACK")
        else:
            host, manifest, _ = native.review_baseline(**self._options)
            with host.release_lock(manifest):
                _, current, baseline = native.review_baseline(**self._options)
                need(current == manifest and native.maintenance_scope(
                    plan, scope["installer_sha"], scope["reviewed_sha"], current, baseline) == scope,
                     "CONTROLLER_MAINTENANCE_READBACK_SCOPE")
                native.verify_files(plan, False)
                host.verify_protected_unchanged(row["protected_before"])
                native.live.readback.verify_live()
                need(all(native.state(unit) == "active" for unit in native.TRIGGERS),
                     "CONTROLLER_MAINTENANCE_LISTENER_READBACK")
        return {"status": "verified", **{k: reference[k] for k in
                 ("approval_id", "plan_fingerprint", "step_index", "claim_id")},
                "candidate_sha": scope["candidate_sha"], "scope_sha256": scope_hash,
                "manifest_sha256": scope_hash}
