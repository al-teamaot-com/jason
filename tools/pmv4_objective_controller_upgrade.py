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

import base64
from copy import deepcopy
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
COMPONENT = "coordinated-controller"
INSTALL = Path("/usr/local/lib/jason/owner-objective/trusted")
ENTRY = INSTALL / "tools/pmv4_objective_controller_upgrade.py"
SOURCE = "tools/pmv4_objective_controller_upgrade.py"


def profile_for(scope, policy_digest):
    need(isinstance(scope, dict) and scope.get("action") == upgrade.ACTION,
         "CONTROLLER_MAINTENANCE_ACTION")
    for name in ("candidate_sha", "rollback_sha", "installer_sha", "reviewed_sha"):
        require_sha(scope.get(name), "CONTROLLER_MAINTENANCE_" + name.upper())
    require_hash(scope.get("release_policy_sha256"), "CONTROLLER_MAINTENANCE_POLICY")
    value = digest(scope)
    extension = upgrade.activation_extension(scope)
    if extension:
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
        "Repair the coordinated release controller",
        "Replace only the exact controller source and its pinned file digest; "
        "briefly pause and restore the existing release listeners; verify live "
        "application identity and protected peers. Restore both original files "
        "if verification fails.",
        "No application container restart, provider write, release promotion, "
        "grant, standing authority, policy expansion or Ticket Core change.",
        ({"capability_name": CAPABILITY, "capability_version": VERSION,
          "arguments": {"component_id": COMPONENT,
                        "candidate_sha": scope["candidate_sha"],
                        "rollback_sha": scope["rollback_sha"],
                        "scope_sha256": value, "manifest_sha256": value,
                        "release_policy_sha256": scope["release_policy_sha256"]}},),
        maximum_lifetime_seconds=900)


def prepare_reviewed_scope(*, installer_sha, candidate_sha, reviewed_sha, rollback_sha, policy_digest):
    """Prepare only Root-derived exact maintenance material, never authority."""
    native.verified_teams_source(installer_sha, reviewed_sha, candidate_sha, rollback_sha)
    host, manifest = native.terminal_offer()
    plan = native.make_plan(candidate_sha, rollback_sha)
    scope = native.maintenance_scope(plan, installer_sha, reviewed_sha, manifest)
    action = ControllerUpgradeObjective(scope, policy_digest)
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

    def __init__(self, scope, policy_digest):
        self._scope = deepcopy(scope)
        self.profile = profile_for(self._scope, policy_digest)

    def _verify_source(self, *, historical=False):
        need(os.geteuid() == 0 and sys.flags.isolated == 1
             and sys.dont_write_bytecode and Path(__file__).resolve() == ENTRY,
             "CONTROLLER_MAINTENANCE_INSTALLED_ROOT_REQUIRED")
        s = self._scope
        native.verified_teams_source(s["installer_sha"], s["reviewed_sha"],
                                     s["candidate_sha"], s["rollback_sha"], historical=historical)
        need(native.live.trusted_bytes(ENTRY) ==
             native.git("show", s["installer_sha"] + ":" + SOURCE),
             "CONTROLLER_MAINTENANCE_HANDLER_SOURCE_CHANGED")

    def _offer(self):
        self._verify_source()
        s = self._scope
        host, manifest = native.terminal_offer()
        plan = native.make_plan(s["candidate_sha"], s["rollback_sha"])
        need(native.maintenance_scope(plan, s["installer_sha"], s["reviewed_sha"], manifest)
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
        before = row.get("before_images")
        need(isinstance(before, list) and len(before) == 2,
             "CONTROLLER_MAINTENANCE_BEFORE_IMAGES")
        old_controller, old_policy = [base64.b64decode(x, validate=True) for x in before]
        plan = upgrade.plan_upgrade(
            scope["candidate_sha"], scope["rollback_sha"], old_controller,
            native.git("show", scope["rollback_sha"] + ":" + native.SOURCE),
            native.git("show", scope["candidate_sha"] + ":" + native.SOURCE), old_policy)
        host, manifest = native.terminal_offer()
        with host.release_lock(manifest):
            need(native.maintenance_scope(plan, scope["installer_sha"], scope["reviewed_sha"],
                                          manifest) == scope,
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
