"""Source-only original-Teams review contract for the initial independent anchor.

This bridges the EXISTING RootObjectiveStore profile/claim format to the
EXISTING immutable initial-anchor source plan. It cannot issue, stage, claim,
complete or execute a release. In particular it is NOT a new native admission
handler. That independently registered, Root-pinned handler is an unresolved
separate source/release dependency.
"""
from __future__ import annotations

from typing import Any, Callable
from pathlib import Path

from tools import owner_objective_current_install_plan as plan_source
from tools import owner_objective_current_install as installed_reader
from tools.owner_objective_authority_enrollment import owner_from, reference_fields, document
from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools.scoped_backport_coordinated import teams_reference


COMPONENT = "approval-infrastructure"
# This existing V1 capability does NOT itself admit the distinct new action.
# The Root installed operation registration must independently bind the exact
# action+schema below to the original reviewed plan before any execution.
CONTRACT = ("release.approval.maintenance.refresh", "1.0.0")
RELEASE_POLICY = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")


def need(value: bool, code: str) -> None:
    if not value:
        raise PermissionError("INITIAL_ANCHOR_TEAMS_" + code)


def require_installed_signed_teams_only_channel() -> str:
    """Root owned 0644 channel file, no caller JSON or legacy acceptance."""
    raw=installed_reader.read(RELEASE_POLICY,0,0o644,maximum=4096)
    parsed=document(raw,4096)
    need(type(parsed) is dict and set(parsed)=={
         "schema_version","production_freeze","release_approval_channel"}
         and parsed["schema_version"]=="1.0"
         and parsed["production_freeze"] is False
         and parsed["release_approval_channel"]=="signed_teams_owner_only",
         "CURRENT_EFFECTIVE_SIGNED_TEAMS_REQUIRED")
    return plan_source.hash_bytes(raw)


def reviewed_profile(plan: plan_source.InitialAnchorPlan) -> ReviewedNativeProfile:
    """Exact one-card review only; no authority to add an unregistered action."""
    plan_source.validate_initial_anchor_plan(plan)
    before = next(file.before for file in plan.files
                  if file.path == plan_source.CONFIG)
    config = plan_source.json.loads(before)
    scope = plan.scope()
    need(config.get("maintenance_contract_version","1.0.0") == "1.0.0"
         and config.get("production_release_contract_version","1.0.0") == "1.0.0"
         and scope["native_contracts_before"]
             == plan_source.registration_for(config)["contracts"]
         and scope["grants_preserved"] == list(plan.grants)
         and scope["consumed_enrollment_reuse_allowed"] is False
         and scope["prior_enrollment_changes_allowed"] is False
         and scope["provider_mutations_allowed"] is False
         and scope["production_container_replacement_allowed"] is False,
         "ORIGINAL_UNCHANGED_V1_AND_SCOPE")
    args = dict(component_id=COMPONENT, candidate_sha=plan.source_sha,
        rollback_sha=config["source_sha"],
        scope_sha256=plan.digest, manifest_sha256=plan_source.hash_bytes(
            plan_source.canonical(plan_source.initial_anchor_offer(plan)["manifest"])),
        action_id=plan_source.INITIAL_ANCHOR_ACTION,
        scope_schema_id=plan_source.INITIAL_ANCHOR_SCHEMA)
    result = ReviewedNativeProfile(
        COMPONENT, config["policy_digest"],
        "Admit the exact independent Root maintenance anchor",
        "One original licensed Owner signed Microsoft Teams decision over the "
        "exact reviewed initial Root anchor source, frozen target before-images, "
        "two existing application consumers, protected native release/health "
        "evidence, historical enrollment preservation and complete rollback.",
        "No reused initial Owner MCP approval; no new grants, client/provider "
        "writes, standing authority, unrelated actions, generic shell access, "
        "image replacement or independent approval transport.",
        (dict(capability_name=CONTRACT[0],capability_version=CONTRACT[1],
              arguments=args),), maximum_lifetime_seconds=900)
    result.material()  # Require the existing exact native profile validator.
    return result


def retained_original_claim(*, plan: plan_source.InitialAnchorPlan,
                            store: RootObjectiveStore, approval_id: str,
                            signed_envelope: dict[str, Any], authenticator: Any,
                            allowed_machine_identities: frozenset[str],
                            owner_policy_bytes: bytes,
                            current_owner_identity: Callable[[str,str], str | None],
                            registered_profiles: tuple[ReviewedNativeProfile,...]):
    """Read original signed evidence only: never create/consume a claim.

    The canonical Root store verifies its originally signed gateway envelope,
    retained delivery, human decision, expiry-at-acceptance, one card challenge
    and historical immutable claim. The *current* licensed Owner and the exact
    reviewed offer are independently required here. An already resolved claim
    never confers authority for a fresh effect.
    """
    need(type(store) is RootObjectiveStore, "INSTALLED_CANONICAL_ROOT_STORE_REQUIRED")
    require_installed_signed_teams_only_channel()
    profile = reviewed_profile(plan)
    owner = owner_from(owner_policy_bytes)
    need(plan_source.hash_bytes(owner_policy_bytes)
             == plan.evidence["unchanged_files"][str(plan_source.OWNER_POLICY)]
         and type(registered_profiles) is tuple
         and profile in registered_profiles
         and callable(current_owner_identity)
         and current_owner_identity(owner.tenant,owner.owner_oid)
             == owner.owner_principal,
         "LIVE_OWNER_AND_INDEPENDENT_REGISTRATION_REQUIRED")
    need(type(allowed_machine_identities) is frozenset
         and callable(getattr(authenticator,"authenticate",None)),
         "ORIGINAL_SIGNED_GATEWAY_REQUIRED")
    claim, outcome = store.historical_native_claim(
        approval_id=approval_id, step_index=0, signed_envelope=signed_envelope,
        authenticator=authenticator,
        allowed_machine_identities=allowed_machine_identities)
    expected = profile.expected_steps()[0]
    need(type(claim) is dict and type(claim.get("step_material")) is dict,
         "ORIGINAL_CLAIM_SHAPE")
    need(all(claim["step_material"].get(k)==v for k,v in expected.items()),
         "ORIGINAL_EXACT_REGISTERED_ACTION_REQUIRED")
    reference = teams_reference(claim, capability=CONTRACT[0],
        version=CONTRACT[1], arguments=profile.steps[0]["arguments"])
    reference_fields(reference)
    need(outcome is None, "ORIGINAL_CLAIM_ALREADY_TERMINAL")
    return reference
