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
from tools.owner_objective_authority_enrollment import (
    SignedAuthorityEnrollmentDecision, owner_from, reference_fields, document)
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


def admission(pins):
    """Two distinct pinned Root trust phases, never generic V1 maintenance.

    The *first* schema-1-to-3 upgrade cannot require schema-3 to exist.
    Its sealed prebootstrap evidence must come from the separate already
    Root-installed, exact-source/CI-verifying native installer and one
    ORIGINAL signed Teams Owner scope. An arbitrary raw schema-1 pins JSON
    (or old V1 maintenance refresh) CANNOT select the new action.

    Once independently enrolled, the ordinary schema3 generation uses its
    existing exact literal action admission. Both paths are only structural:
    the trusted Root entrypoint and Teams store independently verify sources,
    identity, policy and one-use owner claim, not a caller flag.
    """
    from tools.owner_objective_anchor_successor import admitted_action
    if type(pins) is dict and pins.get("schema_version")=="sealed-root-initial-teams-v1":
        need(set(pins)=={
             "schema_version","action_id","scope_schema_id",
             "component_id","capability_name","capability_version",
             "candidate_sha","reviewed_sha","root_policy_sha256"}
             and pins["action_id"]==plan_source.INITIAL_ANCHOR_ACTION
             and pins["scope_schema_id"]==plan_source.INITIAL_ANCHOR_SCHEMA
             and pins["component_id"]==COMPONENT
             and (pins["capability_name"],pins["capability_version"])==CONTRACT
             and all(type(pins[k]) is str
                 and __import__("re").fullmatch(r"[0-9a-f]{40}",pins[k])
                 for k in ("candidate_sha","reviewed_sha"))
             and type(pins["root_policy_sha256"]) is str
             and __import__("re").fullmatch(r"[0-9a-f]{64}",
                                           pins["root_policy_sha256"]) is not None
             and pins["root_policy_sha256"]==
                 require_installed_signed_teams_only_channel(),
             "EXACT_SEALED_FIRST_ROOT_SOURCE_REQUIRED")
        return {
            "action_id":plan_source.INITIAL_ANCHOR_ACTION,
            "scope_schema_id":plan_source.INITIAL_ANCHOR_SCHEMA,
            "capability_name":CONTRACT[0],
            "capability_version":CONTRACT[1],
        }
    need(type(pins) is dict and pins.get("schema_version")=="3.0",
         "INDEPENDENT_ROOT_NATIVE_BOUNDARY_REQUIRED")
    result=admitted_action(pins,plan_source.INITIAL_ANCHOR_ACTION,
                           plan_source.INITIAL_ANCHOR_SCHEMA,
                           component_id=COMPONENT,contract=CONTRACT)
    need(result["action_id"]==plan_source.INITIAL_ANCHOR_ACTION,
         "EXACT_INITIAL_ROOT_ACTION_REQUIRED")
    return result


def sealed_initial_source_admission(*, candidate_sha, reviewed_sha):
    """Only this already Root-sealed, code-pinned CLI constructs first trust.

    Independently replays the existing strict Root bundle verification under
    UID0 isolated Python against exact protected main and genuine GitHub CI.
    No operator-supplied proof and no authority on the prior generic action.
    """
    from tools import owner_objective_current_install as installer
    from hashlib import sha256
    installed=installer.verify_bundle(candidate_sha,reviewed_sha,
                                       initial_anchor=True)
    need(installed.ANCHOR==plan_source.ANCHOR,
         "EXACT_ALREADY_INSTALLED_ROOT_BUNDLE_REQUIRED")
    policy_sha=require_installed_signed_teams_only_channel()
    return {
        "schema_version":"sealed-root-initial-teams-v1",
        "action_id":plan_source.INITIAL_ANCHOR_ACTION,
        "scope_schema_id":plan_source.INITIAL_ANCHOR_SCHEMA,
        "component_id":COMPONENT,
        "capability_name":CONTRACT[0],
        "capability_version":CONTRACT[1],
        "candidate_sha":candidate_sha,
        "reviewed_sha":reviewed_sha,
        "root_policy_sha256":policy_sha,
    }


def sealed_initial_source_recovery(*, candidate_sha, reviewed_sha,
                                  scope_sha256, approval_id):
    """Verify immutable pre-bootstrap ROOT source under its original journal.

    Critical difference from new admission: recoveries may NOT depend on
    current protected main, GitHub availability or a new live Teams vote.
    The existing fixed installer checks the complete original Root sealed
    source inventory, original before-image and pinned original consumed
    signed Teams record (or old unchanged MCP history). This helper never
    claims fresh authority for a new release or broadens an old release.
    """
    from tools import owner_objective_current_install as installer
    selected=installer.verify_bundle(
        candidate_sha,reviewed_sha,initial_anchor=True,
        recovery_scope=scope_sha256,recovery_approval_id=approval_id,
        original_signed_recovery=True)
    need(selected.ANCHOR==plan_source.ANCHOR,
         "EXACT_ROOT_ORIGINAL_RECOVERY_BUNDLE_REQUIRED")
    original=installer.read(
        selected.LEDGER/(approval_id+".initial-teams-consumed.json"),
        0,0o400,maximum=16_000_000)
    row=document(original,16_000_000)
    plan,reference=restore_teams_initial_anchor_intent(row)
    need(plan.source_sha==candidate_sha
         and plan.reviewed_sha==reviewed_sha
         and plan.digest==scope_sha256
         and reference["approval_id"]==approval_id,
         "EXACT_ORIGINAL_RECOVERY_SOURCE_INTENT")
    policy_sha=require_installed_signed_teams_only_channel()
    return {
        "schema_version":"sealed-root-initial-teams-v1",
        "action_id":plan_source.INITIAL_ANCHOR_ACTION,
        "scope_schema_id":plan_source.INITIAL_ANCHOR_SCHEMA,
        "component_id":COMPONENT,"capability_name":CONTRACT[0],
        "capability_version":CONTRACT[1],
        "candidate_sha":candidate_sha,"reviewed_sha":reviewed_sha,
        "root_policy_sha256":policy_sha,
    }


class SignedInitialAnchorDecision(SignedAuthorityEnrollmentDecision):
    """Reuse existing original Teams auth, one-use claim and terminal receipt."""
    _profile=staticmethod(reviewed_profile)
    _contract=CONTRACT
    _admission=staticmethod(admission)

    def authorize(self, plan, *, boundary_pins, native_preflight):
        """Exact original licensed Teams claim, no legacy MCP source issuance."""
        from tools.scoped_backport_coordinated import teams_reference
        self._admission(boundary_pins)
        need(callable(native_preflight),
             "SIGNED_ROOT_EXACT_NATIVE_PREFLIGHT_REQUIRED")
        profile=reviewed_profile(plan)
        ports=self.verify_ports
        owner_raw=installed_reader.read(plan_source.OWNER_POLICY,0,0o444,
                                        maximum=32768)
        owner=owner_from(owner_raw)
        need(plan_source.hash_bytes(owner_raw)==
                 plan.evidence["unchanged_files"][str(plan_source.OWNER_POLICY)]
             and profile in ports.get("registered_profiles",())
             and profile.component_id in ports.get("allowed_components",())
             and profile.policy_digest==ports.get("policy_digest")
             and callable(ports.get("current_owner_identity"))
             and ports["current_owner_identity"](owner.tenant,owner.owner_oid)
                 ==owner.owner_principal,
             "CURRENT_LICENSED_OWNER_AND_NATIVE_BINDING")
        require_installed_signed_teams_only_channel()
        reference,outcome=self.retained(plan)
        need(outcome is None and native_preflight(reference) is True,
             "EXACT_CURRENT_BEFORE_AND_UNUSED_TEAMS_CLAIM")
        step=profile.expected_steps()[0]
        def exact(claim, material):
            return (len(claim["material"]["requests"])==1
                    and {k:material.get(k) for k in step}==step)
        claim=self.store.claim(
            approval_id=self.approval_id,step_index=0,
            signed_envelope=self.signed_envelope,
            at=self.clock(),verify_ports=ports,native_preflight=exact,
            readback_only=True)
        need(claim["already_verified"] is False
             and teams_reference(
                 claim,capability=self._contract[0],
                 version=self._contract[1],
                 arguments=profile.steps[0]["arguments"])==reference,
             "ORIGINAL_UNRESOLVED_TEAMS_DECISION_ONLY")
        return reference

    def complete(self, plan, *, native_readback):
        from tools.owner_objective_authority_enrollment import reference_fields
        reference, outcome=self.retained(plan)
        need(type(outcome) in (type(None),dict), "ORIGINAL_DECISION_OUTCOME_TYPE")
        reference_fields(reference)
        expected=dict(
            status="verified",
            **{name:reference[name] for name in (
                "approval_id","plan_fingerprint","step_index","claim_id")},
            candidate_sha=plan.source_sha,scope_sha256=plan.digest,
            manifest_sha256=plan_source.initial_anchor_offer(plan)["manifest_sha256"])
        if outcome is not None:
            need(outcome==expected,"ORIGINAL_TEAMS_TERMINAL_RECEIPT_CHANGED")
            return outcome
        actual=native_readback(reference)
        need(actual==expected,"ORIGINAL_TEAMS_NATIVE_ROOT_READBACK_REQUIRED")
        def original(claim):
            from tools.scoped_backport_coordinated import teams_reference
            need(teams_reference(claim,capability=self._contract[0],
                      version=self._contract[1],
                      arguments=reviewed_profile(plan).steps[0]["arguments"])
                 ==reference,"ORIGINAL_SIGNED_CLAIM_CHANGED_AT_COMPLETION")
            return actual
        return self.store.complete_from_native_readback(
            approval_id=self.approval_id,step_index=0,native_readback=original)


def teams_initial_anchor_intent(*, plan, reference, accepted_at):
    """Immutable original Teams before/after images for the existing journal.

    Pure, deterministic serialization; NOT approval issuance or an effect.
    The existing Root objective store must independently verify/consume the
    exact original signed Teams claim before the host may persist this record.
    """
    from datetime import datetime
    import base64
    from tools.owner_objective_authority_enrollment import reference_fields
    plan_source.validate_initial_anchor_plan(plan)
    verified=reference_fields(reference)
    need(type(accepted_at) is str and 20<=len(accepted_at)<=80,
         "ACCEPTANCE_TIME")
    try:
        at=datetime.fromisoformat(accepted_at)
    except (TypeError,ValueError) as exc:
        raise PermissionError("INITIAL_ANCHOR_TEAMS_TIME") from exc
    need(at.tzinfo is not None and at.utcoffset() is not None,
         "ACCEPTANCE_TIME_AWARE")
    profile=reviewed_profile(plan)
    from tools.owner_objective_authority_enrollment import owner_from
    offer=plan_source.initial_anchor_offer(plan)
    encoded=lambda raw: None if raw is None else base64.b64encode(raw).decode("ascii")
    row={
        "schema_version":"1.0",
        "authority_kind":"verified_original_teams_initial_anchor",
        "scope":plan.scope(),
        "scope_sha256":plan.digest,
        "source_sha":plan.source_sha,
        "profile_sha256":profile.sha256,
        "manifest_sha256":offer["manifest_sha256"],
        "owner_oid":plan_source.OWNER_OID,
        "original_claim":dict(verified),
        "accepted_at":accepted_at,
        "images":[{
            "path":str(file.path),
            "before":encoded(file.before),
            "after":encoded(file.after),
        } for file in plan.files],
        "original_legacy_mcp_proof_reused":False,
        "prior_enrollment_changes_allowed":False,
        "standing_authority":False,
        "provider_writes":False,
        "production_container_replacement_allowed":False,
    }
    need(len(plan_source.canonical(row))<=16_000_000,
         "IMMUTABLE_ORIGINAL_ROOT_JOURNAL_BOUND")
    return row


def restore_teams_initial_anchor_intent(row):
    """Restore SAME canonical initial source plan without a legacy MCP proof."""
    import base64
    from tools.owner_objective_authority_enrollment import reference_fields
    need(type(row) is dict and set(row)=={
         "schema_version","authority_kind","scope","scope_sha256",
         "source_sha","profile_sha256","manifest_sha256","owner_oid",
         "original_claim","accepted_at","images",
         "original_legacy_mcp_proof_reused","prior_enrollment_changes_allowed",
         "standing_authority","provider_writes",
         "production_container_replacement_allowed"}
         and row["schema_version"]=="1.0"
         and row["authority_kind"]=="verified_original_teams_initial_anchor"
         and row["owner_oid"]==plan_source.OWNER_OID
         and row["original_legacy_mcp_proof_reused"] is False
         and row["prior_enrollment_changes_allowed"] is False
         and row["standing_authority"] is False
         and row["provider_writes"] is False
         and row["production_container_replacement_allowed"] is False,
         "ROOT_SIGNED_TEAMS_INTENT_SCHEMA")
    need(type(row["images"]) is list and 1<=len(row["images"])<=96,
         "ROOT_IMAGE_COUNT")
    images={}
    for entry in row["images"]:
        need(type(entry) is dict and set(entry)=={"path","before","after"}
             and type(entry["path"]) is str and entry["path"] not in images,
             "ROOT_FILE_IMAGE_KEYS")
        need(all(value is None or
                 (type(value) is str and len(value)<=1_500_000)
                 for value in (entry["before"],entry["after"])),
             "ROOT_FILE_IMAGE_BOUNDS")
        try:
            decoded=tuple(None if raw is None else
                base64.b64decode(raw,validate=True)
                for raw in (entry["before"],entry["after"]))
        except (ValueError,base64.binascii.Error,TypeError) as exc:
            raise PermissionError("INITIAL_ANCHOR_TEAMS_ROOT_IMAGE_INVALID") from exc
        images[entry["path"]]=decoded
    scope=row["scope"]
    need(type(scope) is dict and scope.get("action")==plan_source.INITIAL_ANCHOR_ACTION
         and scope.get("scope_schema_id")==plan_source.INITIAL_ANCHOR_SCHEMA
         and row["scope_sha256"]==plan_source.hash_bytes(plan_source.canonical(scope))
         and scope.get("source_sha")==row["source_sha"],
         "ROOT_SCOPE_LINEAGE")
    observed={Path(path):before for path,(before,after) in images.items()}
    source={str(Path(path).relative_to(plan_source.TRUSTED)):after
            for path,(before,after) in images.items()
            if plan_source.TRUSTED in Path(path).parents}
    anchor={str(Path(path).relative_to(plan_source.ANCHOR)):after
            for path,(before,after) in images.items()
            if plan_source.ANCHOR in Path(path).parents}
    plan=plan_source.build_initial_anchor_plan(
        source_sha=row["source_sha"],reviewed_sha=scope["reviewed_sha"],
        observed=observed,source=source,anchor_source=anchor,
        grants=tuple(scope["grants_preserved"]),evidence=scope["observed"])
    ref=reference_fields(row["original_claim"])
    need(plan.scope()==scope and plan.digest==row["scope_sha256"]
         and reviewed_profile(plan).sha256==row["profile_sha256"]
         and plan_source.initial_anchor_offer(plan)["manifest_sha256"]
             ==row["manifest_sha256"]
         and row==teams_initial_anchor_intent(
             plan=plan,reference=ref,accepted_at=row["accepted_at"]),
         "ORIGINAL_ROOT_INTENT_RECONSTRUCTION")
    return plan,ref
