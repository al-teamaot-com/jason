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
        "root_policy_additions", "discovery_timer",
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
    hashes = {"runtime", "grafana", "root_policy_canonical"}
    need(set(scope["before_sha256"]) == hashes
         and set(scope["after_sha256"]) == hashes
         and all(SHA64.fullmatch(v or "")
                 for phase in ("before_sha256", "after_sha256")
                 for v in scope[phase].values())
         and all(scope["before_sha256"][k] != scope["after_sha256"][k]
                 for k in hashes),
         "BEFORE_AFTER_FINGERPRINTS")
    need(scope["root_policy_additions"] == {
        "allowed_running_containers": ["jason-sharepoint-site-control"],
        "allowed_system_units": [
            "jason-sharepoint-discovery.service",
            "jason-sharepoint-discovery.timer",
        ],
    }, "ONLY_THREE_PROTECTED_POLICY_ENTRIES")
    need(scope["discovery_timer"] == "*-*-* 04:30:00 America/New_York"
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
        "sidecar, reader profile, specified Root policy entries, "
        "Grafana controls and 04:30 discovery timer last. "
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
        "steps": list(STEPS),
        "shared_state_restore_forbidden": sorted(PRESERVE_ON_ROLLBACK),
    }


def rollback_exact(scope, reference, *, io, completed_steps):
    """Recover ONLY this original signed transaction, reverse bounded effects.

    io is the existing Root-selected native host, never caller-supplied CLI
    material. Every step independently checks before/after identity and a
    retained immutable intent; unknown outcomes are inspected, not retried.
    """
    plan = intent_material(scope, reference)
    need(io.original_intent() == plan, "ORIGINAL_SIGNED_INTENT_CHANGED")
    need(type(completed_steps) is tuple
         and len(set(completed_steps)) == len(completed_steps)
         and all(step in STEPS for step in completed_steps)
         and tuple(STEPS[:len(completed_steps)]) == completed_steps,
         "RETAINED_FORWARD_STEPS_CHANGED")
    io.check_original_root_generation()
    restored = []
    for step in reversed(completed_steps):
        # A foreign concurrent change is not permission to restore a stale
        # whole-file snapshot or force-replace somebody else's container.
        observed = io.inspect_exact(step)
        need(observed in ("original", "installed"),
             "FOREIGN_CHANGE_REQUIRES_ESCALATION")
        if observed == "installed":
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
        for step in STEPS:
            need(io.current_step_is_original(step),
                 "FOREIGN_OR_PREEXISTING_STEP")
            io.apply_exact(step, scope)
            need(io.inspect_exact(step) == "installed",
                 "PROVIDER_OR_HOST_READBACK_REQUIRED")
            io.record_forward_exact(step, digest(canonical(plan)))
            completed.append(step)
        io.verify_protected_peers_and_drift()
        return {
            "status": "sharepoint_native_release_verified",
            "scope_sha256": digest(canonical(scope)),
            "original_signed_claim": reference,
            "steps": list(STEPS),
        }
    except BaseException:
        # Unknown last-step result may already have committed. Inspect it
        # before rollback; never blindly replay a financial/provider mutation.
        if len(completed) < len(STEPS):
            pending = STEPS[len(completed)]
            observed = io.inspect_exact(pending)
            need(observed in ("original", "installed"),
                 "INDETERMINATE_HOST_EFFECT_HUMAN_ESCALATION")
            if observed == "installed":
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
    need(io.original_intent() == plan, "RETAINED_ORIGINAL_INTENT_REQUIRED")
    io.check_original_root_generation()
    observed = tuple(io.inspect_exact(step) for step in STEPS)
    need(all(state in ("original", "installed") for state in observed),
         "RECOVERY_UNKNOWN_OR_FOREIGN_STATE")
    completed = tuple(step for step, state in zip(STEPS, observed)
                      if state == "installed")
    need(completed == STEPS[:len(completed)],
         "RECOVERY_PARTIAL_EFFECTS_NOT_FORWARD_PREFIX")
    if len(completed) == len(STEPS):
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
