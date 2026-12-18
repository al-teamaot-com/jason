"""Typed Teams objective for the existing exact controller-maintenance transaction.

This module is not an issuer and has no command-line or request-selected
execution surface. The Root worker must compose it from a sealed, separately
approved native maintenance scope and the canonical signed Teams decision.
The legacy native bearer verifier and its consumption ledger remain unchanged.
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


def _catalog_only_scope(scope):
    """Describe only the exact one-time catalog source image, never a generic policy extension."""
    rows = scope.get("files")
    if not isinstance(rows, list) or len(rows) != 2:
        return False
    host = [row for row in rows if row.get("path") == str(upgrade.INSTALLED)]
    if len(host) != 1 or host[0].get("after_sha256") != native.CATALOG_AFTER_SHA256:
        return False
    need(scope.get("rollback_sha") == native.CATALOG_ROLLBACK_SHA
         and scope.get("prior_release_id") == "release-5117cf9c61035df7"
         and host[0].get("before_sha256") == native.CATALOG_BEFORE_SHA256
         and host[0].get("mode") == "0444"
         and {row.get("path") for row in rows} == {
             str(upgrade.INSTALLED), str(upgrade.POLICY)}
         and all(row.get("mode") == ("0444" if row is host[0] else "0600")
                 for row in rows),
         "CATALOG_ONLY_CONTROLLER_SCOPE")
    return True


def profile_for(scope, policy_digest, *, contract_version=VERSION):
    need(isinstance(scope, dict) and scope.get("action") == upgrade.ACTION,
         "CONTROLLER_MAINTENANCE_ACTION")
    for name in ("candidate_sha", "rollback_sha", "installer_sha", "reviewed_sha"):
        require_sha(scope.get(name), "CONTROLLER_MAINTENANCE_" + name.upper())
    require_hash(scope.get("release_policy_sha256"), "CONTROLLER_MAINTENANCE_POLICY")
    need(contract_version in (VERSION, FINANCE_VERSION),
         "CONTROLLER_MAINTENANCE_CONTRACT")
    if contract_version == FINANCE_VERSION:
        _finance_v2_scope(scope)
    is_catalog = _catalog_only_scope(scope)
    need(not is_catalog or contract_version == VERSION, "CATALOG_ONLY_CONTRACT_VERSION")
    value = digest(scope)
    arguments = {"component_id": COMPONENT,
                 "candidate_sha": scope["candidate_sha"],
                 "rollback_sha": scope["rollback_sha"],
                 "scope_sha256": value, "manifest_sha256": value,
                 "release_policy_sha256": scope["release_policy_sha256"]}
    if contract_version == FINANCE_VERSION:
        arguments.update(action_id=FINANCE_ACTION, scope_schema_id=FINANCE_SCOPE_SCHEMA)
    return ReviewedNativeProfile(
        COMPONENT, policy_digest,
        ("Install the reviewed Lori-only Root release profile"
         if contract_version == FINANCE_VERSION else
         "Admit exact AOT catalog-only controller source"
         if is_catalog else
         "Repair the coordinated release controller"),
        ("Replace only the exact reviewed Lori-specific controller source and its pinned "
         "file digest; pause and restore the two existing release listeners under the "
         "native lock, verify protected peers and exact rollback on failure."
         if contract_version == FINANCE_VERSION else
         "Install only the pinned AOT catalog execution-identity admission profile "
         "from its immutable protected Git artifact; preserve original controller "
         "bytes as rollback, pause/restore existing listeners, verify protected peers."
         if is_catalog else
         "Replace only the exact controller source and its pinned file digest; "
         "briefly pause and restore the existing release listeners; verify live "
         "application identity and protected peers. Restore both original files "
         "if verification fails."),
        ("This expands Root's permitted release profiles solely to the existing "
         "AOT Lori mailbox service policy; it does not install the application image, "
         "grant any mail access, add consent, start mail discovery, perform provider "
         "writes, change Ticket Core, or admit any other policy extension."
         if contract_version == FINANCE_VERSION else
         "Adds one tightly validated catalog service-identity setting option. "
         "Does not select the option, deploy containers, grant provider permission, "
         "write Autotask records, change existing client billing, or alter Ticket Core."
         if is_catalog else
         "No application container restart, provider write, release promotion, "
         "grant, standing authority, policy expansion or Ticket Core change."),
        ({"capability_name": CAPABILITY, "capability_version": contract_version,
          "arguments": arguments},),
        maximum_lifetime_seconds=900)


def prepare_reviewed_scope(*, installer_sha, candidate_sha, reviewed_sha, rollback_sha,
                           policy_digest, contract_version=VERSION):
    """Prepare only Root-derived exact material, never authority."""
    native.verified_teams_source(installer_sha, reviewed_sha, candidate_sha, rollback_sha)
    host, manifest = native.terminal_offer()
    plan = native.make_plan(candidate_sha, rollback_sha)
    scope = native.maintenance_scope(plan, installer_sha, reviewed_sha, manifest)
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
        self.profile = profile_for(self._scope, policy_digest, contract_version=contract_version)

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
        # Read back exactly the signed catalog-only source image, not unrelated
        # controller code that exists in the same later protected Git tree.
        proposed, original = native.catalog_source_images(
            scope["candidate_sha"], scope["rollback_sha"], old_controller)
        plan = upgrade.plan_upgrade(
            scope["candidate_sha"], scope["rollback_sha"],
            old_controller, original, proposed, old_policy)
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
