"""Bind a Root-reviewed normal coordinated release to the shared Teams plan.

Only the installed Root worker constructs this typed binding. Staging, source,
CI, image/rollback, freeze, native health, transaction, recovery and readback
remain owned by the existing coordinated release controller.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

from tools import scoped_backport_coordinated as co
from tools import scoped_backport_coordinated_host as live
from tools import scoped_backport_coordinated_root as dispatcher
from tools import scoped_backport_controller_upgrade_root as maintenance
from tools.pmv4_teams_objective_admission import ReviewedNativeProfile, need
from tools.scoped_backport_release import digest

ENTRY = Path("/usr/local/lib/jason/owner-objective/trusted/tools/pmv4_objective_coordinated_release.py")


def profile_for(manifest, native_profile, policy_digest, *, component_id=co.TEAMS_RELEASE_COMPONENT, contract_version="1.0.0"):
    m = co.validate_manifest(manifest)
    co.validate_profile(native_profile, m)
    if contract_version == "1.0.0":
        need(component_id == co.TEAMS_RELEASE_COMPONENT, "COORDINATED_RELEASE_LEGACY_COMPONENT")
        # Root closure refresh precedes native controller maintenance. Preserve
        # the installed V1 ABI until the separately approved native upgrade.
        args = co.teams_release_arguments(m)
    else:
        need(contract_version == "2.0.0" and callable(getattr(co, "teams_claim_contract", None)),
             "COORDINATED_RELEASE_REGISTERED_NATIVE_CLOSURE_REQUIRED")
        args = co.teams_release_arguments(m, component_id=component_id, version=contract_version)
    targets = ", ".join(row["name"] for row in m["targets"])
    peers = ", ".join(m["protected_services"])
    return ReviewedNativeProfile(
        component_id, policy_digest,
        "Deploy the exact reviewed Jason release",
        "Replace only these reviewed components: " + targets +
        ". Verify each component and native release readback; restore the exact "
        "retained originals if verification fails.",
        "Protected components: " + peers + ". No provider data writes, "
        "new grants, standing authority or release policy changes.",
        ({"capability_name": co.TEAMS_RELEASE_CAPABILITY,
          "capability_version": contract_version, "arguments": args},),
        maximum_lifetime_seconds=900)


class CoordinatedReleaseObjective:
    def __init__(self, manifest, native_profile, policy_digest, *,
                 component_id=co.TEAMS_RELEASE_COMPONENT, contract_version="1.0.0"):
        self._manifest = deepcopy(manifest)
        self._native_profile = deepcopy(native_profile)
        self.profile = profile_for(self._manifest, self._native_profile, policy_digest,
                                   component_id=component_id, contract_version=contract_version)

    def _offer(self, *, before_attempt):
        need(os.geteuid() == 0 and sys.flags.isolated == 1
             and sys.dont_write_bytecode and Path(__file__).resolve() == ENTRY,
             "COORDINATED_RELEASE_OBJECTIVE_INSTALLED_ROOT_REQUIRED")
        host, m, p = dispatcher.load_installed()
        need(m == self._manifest and p == self._native_profile
             and m["schema_version"] == "3.0", "COORDINATED_RELEASE_OBJECTIVE_SCOPE_CHANGED")
        offer = live.active_staged_offer()
        need(isinstance(offer, dict) and offer.get("manifest") == m
             and offer.get("profile") == p, "COORDINATED_RELEASE_OBJECTIVE_OFFER")
        actual = offer.get("eligibility")
        expected = dispatcher.eligibility_record(m)
        need(isinstance(actual, dict) and set(actual) == set(expected)
             and all(actual[k] == v for k, v in expected.items() if k != "observed_at"),
             "COORDINATED_RELEASE_OBJECTIVE_ELIGIBILITY")
        if before_attempt:
            need(not os.path.lexists(host._journal_path(m)),
                 "COORDINATED_RELEASE_OBJECTIVE_PRIOR_ATTEMPT")
            # The legacy bearer route must not be independently pending for
            # the same offer. The actual native transaction checks its shared
            # lock and prior journal again before any mutation.
            need(not os.path.lexists(dispatcher.AUTH / "owner-approvals" /
                                     (m["release_id"] + ".json")),
                 "COORDINATED_RELEASE_OBJECTIVE_OTHER_APPROVAL")
        return host, m, p

    def preflight(self, *, step_index, after_attempt):
        need(type(step_index) is int and step_index == 0, "COORDINATED_RELEASE_OBJECTIVE_STEP")
        self._offer(before_attempt=not after_attempt)
        return True

    def _reference(self, claim):
        need(claim.get("step_index") == 0 and
             {k: claim["step_material"].get(k) for k in
              ("capability_name", "capability_version", "arguments")} ==
             self.profile.expected_steps()[0], "COORDINATED_RELEASE_OBJECTIVE_EXACT_STEP")
        step = self.profile.steps[0]
        return co.teams_reference(claim, capability=co.TEAMS_RELEASE_CAPABILITY,
                                  arguments=step["arguments"], version=step["capability_version"])

    def prove_unattempted(self, claim):
        """A claimed release may still be before its durable native intent.

        Absence is checked only in trusted Root custody under both host
        transaction locks. A journal, including a failed or rolled-back
        transaction, always means readback/recovery only. The actual execute
        path repeats full admission, one-use intent absence, live authority
        and original signed claim checks under the same native locks.
        """
        reference = self._reference(claim)
        host, m, _ = self._offer(before_attempt=False)
        with host.release_lock(m):
            host._require_current_staged_scope()
            journal = host._journal_path(m)
            live.trusted_directory(journal.parent)
            live.root_directory(journal.parent)
            try:
                journal.lstat()
            except FileNotFoundError:
                pass
            else:
                return False
            host.verify_teams_claim(m, reference)
            # This is a historical no-effect observation, not current
            # execution admission. Do not require network/CI or an open
            # execution window to establish that the intent never existed.
            # The actual native execute repeats every original gate.
            effective = live.readback.verify_live()
            need(effective is not None and effective["release_id"] != m["release_id"],
                 "COORDINATED_RELEASE_OBJECTIVE_NO_EFFECT_READBACK")
            for target in m["targets"]:
                need(live.exact_original(live.required_container(target["name"]), target)
                     and live.inspect_container(host._rollback_name(target["name"], m)) is None,
                     "COORDINATED_RELEASE_OBJECTIVE_ORIGINAL_CHANGED")
            need(not os.path.lexists(dispatcher.AUTH / "owner-approvals" /
                                     (m["release_id"] + ".json")),
                 "COORDINATED_RELEASE_OBJECTIVE_OTHER_APPROVAL")
            return True

    def execute(self, claim, *, reauthorize):
        expected = self._reference(claim)
        host, m, p = self._offer(before_attempt=True)
        def current():
            verified = reauthorize()
            need(self._reference(verified) == expected,
                 "COORDINATED_RELEASE_OBJECTIVE_CLAIM_CHANGED")
            return verified
        co.governed_promote_teams(m, p, host=host, original_claim=claim, reauthorize=current)

    def readback(self, claim):
        reference = self._reference(claim)
        host, m, _ = self._offer(before_attempt=False)
        with host.release_lock(m):
            host._require_current_staged_scope()
            journal = host._journal(m)
            need(journal.get("authority_kind") == "verified_original_teams_plan"
                 and journal.get("teams_claim") == reference
                 and journal.get("approval_id") == reference["approval_id"]
                 and journal.get("manifest_sha256") == digest(m)
                 and journal.get("scope_sha256") == m["scope_sha256"]
                 and host.authorization_consumed(m, journal),
                 "COORDINATED_RELEASE_OBJECTIVE_READBACK")
            common = {**{k: reference[k] for k in
                ("approval_id", "plan_fingerprint", "step_index", "claim_id")},
                "candidate_sha": m["candidate_sha"], "scope_sha256": m["scope_sha256"],
                "manifest_sha256": digest(m)}
            outcome = journal.get("outcome")
            if outcome == "production_components_verified":
                maintenance.verify_successful_predecessor(m, journal)
                return dict(status="verified", **common)
            need(journal.get("status") == "outcome_recorded"
                 and outcome in ("rollback_verified", "failed_before_mutation")
                 and type(journal.get("mutation_attempted")) is bool
                 and (outcome != "failed_before_mutation" or journal["mutation_attempted"] is False),
                 "COORDINATED_RELEASE_OBJECTIVE_TERMINAL_REQUIRED")
            # Observe an already-resolved native transaction only. Recovery
            # remains in the original host recovery worker; this port cannot
            # restore, promote, consume again or clear a breaker. Independently
            # recheck exact original containers/configuration, protected peers,
            # policy and native receipt before settling the canonical failure.
            host.verify_rollback(m)
            need(set(journal["protected_before"]) == set(m["protected_services"]),
                 "COORDINATED_RELEASE_OBJECTIVE_PROTECTED_SCOPE")
            host.verify_protected_unchanged(journal["protected_before"])
            host._frozen(m)
            need(live.readback.read() == journal["previous_readback"]
                 and live.readback.verify_live() is not None,
                 "COORDINATED_RELEASE_OBJECTIVE_ORIGINAL_READBACK")
            return dict(status=("verified_rolled_back" if outcome == "rollback_verified"
                                else "verified_not_started"), **common,
                native_result_sha256=digest(journal),
                verified_at=datetime.now(timezone.utc).isoformat())
