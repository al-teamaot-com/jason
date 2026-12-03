"""One typed, source-bound engineering activation under EXISTING Teams native control.

This adapter reuses native Owner service identity, original signed Teams claims,
the existing Root manager's locks/readback, and pinned source review. It does not
issue an approval, create an approval database, or authorize source-only deploy.
Until an independently admitted Root generation installs the handler, no Teams
request or production activation can select this source code.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from tools import pmv4_e_engineering_manager_install as manager
from tools import pmv4_e_bounded_review_guard as guard
from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as native_plan
from tools import owner_objective_authority_enrollment as owner
from tools import owner_objective_ticket_core_release as existing_release

ACTION=manager.BOUNDED_REVIEW_ACTION
SCHEMA=manager.BOUNDED_REVIEW_SCHEMA
COMPONENT="coordinated-release"
CONTRACT=("release.production.native.promote","2.0.0")
IMPLEMENTATION="tools/owner_objective_bounded_engineering_release.py"
REVIEW_SOURCES={
    IMPLEMENTATION,
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_bounded_review_guard.py",
    "tools/support_repair_host_worker.py",
}
SOURCE_PROFILE="config/operations/engineering-bounded-admission-v1.json"
BUNDLE_ASSETS=(
    SOURCE_PROFILE,
    *sorted(manager.BOUNDED_REVIEW_UNITS.values()),
)


def need(condition, code):
    if not condition:
        raise PermissionError("BOUNDED_ENGINEERING_NATIVE_"+code)


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def signed_teams_root_release_policy():
    """Root's actual signed-channel custody is 0:0/0644, not 0600.

    Reuse the existing Root exact reader. A trusted source JSON file or
    caller-provided policy never substitutes for current installed bytes.
    The accepted release-channel transition deliberately kept the policy
    world-readable, but never world-writable.
    """
    raw=install.read(manager.RELEASE_CHANNEL_POLICY_TARGET,0,0o644,maximum=4096)
    row=owner.document(raw,4096)
    need(type(row) is dict
         and set(row)=={
             "schema_version","production_freeze","release_approval_channel",
         }
         and row["schema_version"]=="1.0"
         and row["production_freeze"] is False
         and row["release_approval_channel"]=="signed_teams_owner_only",
         "CURRENT_ROOT_SIGNED_TEAMS_CHANNEL_REQUIRED")
    return raw


def digest(raw):
    return sha256(raw).hexdigest()


def admission(pins):
    """Only an installed, independently attested generation may choose this action."""
    from tools.owner_objective_anchor_successor import admitted_action
    need(isinstance(pins,dict)
         and REVIEW_SOURCES.issubset(pins.get("files_sha256",{})),
         "MISSING_INDEPENDENT_ROOT_SOURCE_CLOSURE")
    return admitted_action(pins,ACTION,SCHEMA,contract=CONTRACT,
                           component_id=COMPONENT)


@dataclass(frozen=True)
class BoundedReviewPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    root_scope: dict

    def scope(self):
        """One exact durable owner decision, not a standing filesystem grant."""
        return {
            "schema_version":"1.0",
            "action":ACTION,
            "scope_schema_id":SCHEMA,
            "component_id":COMPONENT,
            "capability_name":CONTRACT[0],
            "capability_version":CONTRACT[1],
            "source_sha":self.source_sha,
            "reviewed_sha":self.reviewed_sha,
            "rollback_sha":self.rollback_sha,
            "owner_policy_sha256":digest(self.owner_policy),
            "native_config_sha256":digest(self.native_config),
            "root_transaction_scope":self.root_scope,
            "allowed_targets":sorted(self.root_scope["installed_target_before"]),
            "original_teams_signed_plan_required":True,
            "old_retirement_immutable":True,
            "production_authority_granted":False,
            "provider_writes":False,
            "initial_activation_only":True,
            "rollback":"restore_exact_before_images_retaining_original_signed_claim",
        }

    @property
    def digest(self):
        return digest(canonical(self.scope()))


def build_plan(*, source_sha, reviewed_sha, rollback_sha,
               owner_policy, native_config, root_scope):
    need(all(isinstance(x,str) and re.fullmatch(r"[0-9a-f]{40}",x) is not None
             for x in (source_sha,reviewed_sha,rollback_sha))
         and source_sha!=rollback_sha
         and isinstance(owner_policy,bytes)
         and isinstance(native_config,bytes)
         and isinstance(root_scope,dict),
         "EXACT_SOURCE_AND_NATIVE_CONFIG")
    licensed=owner.owner_from(owner_policy)
    configuration=owner.document(native_config)
    need(configuration.get("production_release_contract_version")=="2.0.0"
         and COMPONENT in configuration.get("operations",())
         and configuration.get("owner_oid")==licensed.owner_oid
         and configuration.get("owner_identity_id")==licensed.owner_principal
         and configuration.get("tenant_id")==licensed.tenant
         and root_scope.get("action")==ACTION
         and root_scope.get("scope_schema_id")==SCHEMA
         and root_scope.get("source_sha")==source_sha
         and root_scope.get("rollback_sha")==rollback_sha
         and root_scope.get("component_id")==COMPONENT
         and root_scope.get("requires_original_teams_signed_claim") is True
         and root_scope.get("root_activation_performed") is False
         and root_scope.get("requires_exact_protected_main_ci") is True
         and root_scope.get("production_authority") is False
         and root_scope.get("provider_writes") is False,
         "SIGNED_TEAMS_NATIVE_ROOT_SCOPE_REQUIRED")
    expected_root_keys={
        "schema_version","action","scope_schema_id","capability",
        "component_id","source_sha","rollback_sha","target_support_items",
        "inert_source_scope_sha256","retirement_sha256","escrow_pause_sha256",
        "pause_retirement_event_sha256","production_approval_policy_sha256",
        "original_retirement_guard_sha256","original_manager_guard_sha256",
        "installed_target_before","reviewed_target_after",
        "new_root_policy_directory",
        "requires_original_teams_signed_claim","requires_held_native_root_lock",
        "requires_exact_protected_main_ci",
        "requires_rollback_and_native_revalidation","standing_authority",
        "production_authority","provider_writes","source_merge_allowed",
        "restarts_existing_services","restores_retired_engineering_units",
        "enable_new_timer_before_approval","root_activation_performed",
        "actual_scheduled_cycles_verified","rollback","scope_sha256",
    }
    need(set(root_scope)==expected_root_keys
         and root_scope["new_root_policy_directory"]=={
             "path":str(manager.BOUNDED_REVIEW_POLICY.parent),
             "uid":0,"gid":0,"mode":"0o755","before":"absent",
             "rollback":"remove_only_if_empty",
         }
         and root_scope["schema_version"]=="1.0"
         and root_scope["capability"]=="release.production.native.promote@2.0.0"
         and type(root_scope["actual_scheduled_cycles_verified"]) is int
         and root_scope["actual_scheduled_cycles_verified"]==0
         and all(root_scope.get(key) is True for key in (
             "requires_original_teams_signed_claim",
             "requires_held_native_root_lock","requires_exact_protected_main_ci",
             "requires_rollback_and_native_revalidation",
         ))
         and all(root_scope.get(key) is False for key in (
             "standing_authority","production_authority","provider_writes",
             "source_merge_allowed","restarts_existing_services",
             "restores_retired_engineering_units","enable_new_timer_before_approval",
             "root_activation_performed",
         ))
         and root_scope.get("rollback")
             =="restore_exact_before_images_and_retain_original_signed_claim"
         and all(type(root_scope.get(key)) is str
                 and re.fullmatch(r"[0-9a-f]{64}",root_scope[key]) is not None
                 for key in (
                     "inert_source_scope_sha256","retirement_sha256",
                     "escrow_pause_sha256","pause_retirement_event_sha256",
                     "production_approval_policy_sha256",
                     "original_retirement_guard_sha256",
                     "original_manager_guard_sha256",
                 )),
         "STRICT_ORIGINAL_TEAMS_ROOT_SCOPE")
    root_digest=root_scope.get("scope_sha256")
    unsigned=dict(root_scope)
    unsigned.pop("scope_sha256",None)
    need(type(root_digest) is str and re.fullmatch(r"[0-9a-f]{64}",root_digest)
         and digest(canonical(unsigned))==root_digest,
         "ROOT_SCOPE_NOT_CONTENT_ADDRESSED")
    approved_targets={
        str(manager.BOUNDED_REVIEW_WORKER),
        str(manager.BOUNDED_REVIEW_GUARD),
        str(manager.BOUNDED_REVIEW_POLICY),
        str(manager.SYSTEM_UNITS/"jason-bounded-engineering-review.service"),
        str(manager.SYSTEM_UNITS/"jason-bounded-engineering-review.timer"),
        str(manager.BOUNDED_REVIEW_RECEIPT),
        str(manager.BOUNDED_REVIEW_PROOF),
    }
    items=root_scope.get("target_support_items")
    need(set(root_scope.get("installed_target_before") or {})==approved_targets
         and set(root_scope.get("reviewed_target_after") or {})==approved_targets
         and type(items) is list and len(items)==1
         and type(items[0]) is str
         and re.fullmatch(r"SUPPORT-(?:[A-Z]+-[0-9]+|AUTO-[A-F0-9]{12})",
                          items[0]) is not None,
         "ROOT_SEVEN_EXACT_TARGETS")
    plan=BoundedReviewPlan(
        source_sha,reviewed_sha,rollback_sha,owner_policy,native_config,
        json.loads(canonical(root_scope)))
    need(plan.scope()["allowed_targets"]==sorted(approved_targets)
         and len(canonical(plan.scope()))<=32768,"BOUNDED_SIGNED_PLAN_BOUNDS")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    need(isinstance(plan,BoundedReviewPlan),"EXACT_BOUNDED_PLAN_TYPE")
    expected=build_plan(**{name:getattr(plan,name) for name in (
        "source_sha","reviewed_sha","rollback_sha",
        "owner_policy","native_config","root_scope")})
    need(plan==expected,"BOUNDED_REBUILD_PLAN_CHANGED")
    configured=plan.root_scope["target_support_items"]
    need(type(configured) is list and len(configured)==1
         and isinstance(configured[0],str)
         and re.fullmatch(r"SUPPORT-(?:[A-Z]+-[0-9]+|AUTO-[A-F0-9]{12})",configured[0]),
         "EXACT_CONFIGURED_SUPPORT_ITEM")
    desc=(
        "Install ONLY one Root-pinned bounded read-only engineering reviewer "
        "for configured support item "+configured[0]+", max two scheduled cycles. "
        "Preserve the exact accepted old engineering retirement, protected "
        "runtime/Teams/MCP/Ticket Core and original manager guard. "
        "Write one fixed bounded service/timer, sidecar guard, Root policy "
        "and approved user worker; persist immutable before-images and "
        "original signed Teams claim. Fail closed and exact rollback on drift."
    )
    return ReviewedNativeProfile(
        COMPONENT,owner.document(plan.native_config)["policy_digest"],
        "Activate one exact bounded engineering diagnostic release",desc,
        "Never restore retired engineering scheduler, merge source PRs, "
        "execute provider writes, grant standing authority, restart existing "
        "services or expand the fixed one-item two-cycle policy.",
        ({"capability_name":CONTRACT[0],"capability_version":CONTRACT[1],
          "arguments":{
            "component_id":COMPONENT,
            "candidate_sha":plan.source_sha,
            "rollback_sha":plan.rollback_sha,
            "scope_sha256":plan.digest,
            "manifest_sha256":plan.digest,
            "action_id":ACTION,
            "scope_schema_id":SCHEMA}},),
        maximum_lifetime_seconds=900,
    )


class SignedBoundedReviewDecision(owner.SignedAuthorityEnrollmentDecision):
    """Original signed Teams card with the existing Root-native claim store."""
    _profile=staticmethod(profile)
    _contract=CONTRACT
    _admission=staticmethod(admission)


class ReadOnlyBoundedReviewHost:
    """No mutation, shared-source preflight; no alternate Root command route."""

    def __init__(self,candidate,reviewed):
        self.candidate,self.reviewed=candidate,reviewed
        self._manager_guard=Path(
            "/usr/local/lib/jason/pmv4-e-engineering-manager/manager_guard.py"
        )

    def _root_manager_verified(self):
        # The original guard independently validates its immutable retirement
        # chain. This exact unprivileged subprocess is NOT an approval provider.
        code=subprocess.run([
            "/usr/sbin/runuser","-u","al","--","/usr/bin/python3",
            "-I","-B",str(self._manager_guard),"--status",
        ],cwd="/",capture_output=True,timeout=30)
        need(code.returncode==0 and len(code.stdout)<30000,
             "UNMODIFIED_MANAGER_STATUS_FAILED")
        row=json.loads(code.stdout)
        need(row.get("status")=="verified_system_manager"
             and row.get("engineering_retired") is True
             and row.get("operational_ready") is True,
             "EXISTING_ENGINEERING_RETIREMENT_NOT_OPERATIONAL")
        return row

    def inspect(self,*,rollback_sha):
        """Review Root-owned live bytes, candidate source, and exact inert plan.

        The independent anchor must already attest current protected main and
        GitHub checks. This method never creates an approval or changes files.
        """
        from tools import owner_objective_maintenance_anchor as anchor
        admission(anchor.verify_anchor()[0])
        need(not anchor.RECOVERY_ONLY,"INSTALLED_INDEPENDENT_ROOT_GENERATION")
        anchor.verify_review_source(native_plan,self.candidate,self.reviewed)
        need(self._root_manager_verified(),"OLD_ROOT_MANAGER")
        from tools.pmv4_host_release_guard import IndependentHostGuard
        need(IndependentHostGuard().host_mutation_quiescent(),
             "NATIVE_LOCK_OR_BREAKER_UNSAFE")
        raw_sources={
            name:install.git("show",self.candidate+":"+name)
            for name in (*BUNDLE_ASSETS,"tools/pmv4_e_bounded_review_guard.py",
                         "tools/support_repair_host_worker.py")
        }
        bounded_policy=json.loads(raw_sources[SOURCE_PROFILE])
        current_worker=install.read(manager.BOUNDED_REVIEW_WORKER,1000,0o700)
        original=install.read(self._manager_guard,0,0o444)
        original_sha=digest(original)
        retirement=install.read(manager.RETIRE_RECEIPT,0,0o444)
        archived=install.read(guard.BOUNDED_REVIEW_ARCHIVED_PAUSE,1000,0o600)
        event=install.read(guard.BOUNDED_REVIEW_PAUSE_RECORD,1000,0o600)
        signed_policy=signed_teams_root_release_policy()
        old_pause=manager.snapshot(guard.BOUNDED_REVIEW_ACTIVE_PAUSE)
        need(old_pause is None,"ORIGINAL_OWNER_PAUSE_WAS_RECREATED")
        assert_guard=manager.snapshot(manager.BOUNDED_REVIEW_GUARD)
        need(assert_guard is None,"BOUNDED_GUARD_ALREADY_INSTALLED")
        observed={}
        for name in manager.BOUNDED_REVIEW_UNITS:
            target=manager.SYSTEM_UNITS/name
            need(manager.snapshot(target) is None,
                 "BOUNDED_TIMER_OR_SERVICE_ALREADY_PRESENT")
            observed[name]=None
        need(not os.path.lexists(manager.BOUNDED_REVIEW_POLICY.parent),
             "BOUNDED_POLICY_ROOT_DIRECTORY_NOT_ABSENT")
        for target in (
            manager.BOUNDED_REVIEW_POLICY,
            manager.BOUNDED_REVIEW_RECEIPT,
            manager.BOUNDED_REVIEW_PROOF,
        ):
            need(manager.snapshot(target) is None,
                 "FOREIGN_ROOT_POLICY_OR_APPROVAL_RECEIPT")
        # The proof-backed review of archived pause and accepted retirement
        # is also separately enforced in the parent manager's existing tests.
        preflight={
            "status":"source_only_postpause_review_not_production_eligible",
            "root_engineering_retirement_preserved":True,
            "original_owner_pause_retired":True,
            "native_installation_route_available":False,
            "production_authority":False,"provider_writes":False,
        }
        inert=manager.build_inert_bounded_engineering_unit_plan(
            postpause_review=preflight,bounded_profile=bounded_policy,
            unit_sources={name:raw_sources[name] for name in manager.BOUNDED_REVIEW_UNITS.values()},
            existing_units=observed,worker_before=current_worker,
            worker_after=raw_sources["tools/support_repair_host_worker.py"],
            bounded_guard_source=raw_sources["tools/pmv4_e_bounded_review_guard.py"],
            bounded_guard_before=None,
        )
        scope=manager.build_bounded_root_transaction_scope(
            inert_plan=inert,source_sha=self.candidate,rollback_sha=rollback_sha,
            root_retirement_raw=retirement,pause_escrow_raw=archived,
            pause_retirement_raw=event,signed_release_policy_raw=signed_policy,
            observed_worker_before=current_worker,
            observed_root_manager_guard_sha256=original_sha,
        )
        owner_policy=install.read(native_plan.OWNER_POLICY,0,0o444)
        native_config=install.read(native_plan.CONFIG,0,0o600)
        return build_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            rollback_sha=rollback_sha,owner_policy=owner_policy,
            native_config=native_config,root_scope=scope)


def derive_exact_approved_images(
    plan, *, signed_reference, independently_pinned_issuer_sha,
    current_worker, source_images, retirement_raw, original_pause_raw,
    pause_retirement_event_raw, accepted_at,
):
    """Pure post-original-Teams-claim target images, not an authority grant.

    The LIVE trusted native transaction, holding its existing Root release lock,
    must independently reauthorize signed_reference and source admission.
    No unauthenticated source can invoke an actual install from this function.
    """
    from tools.owner_objective_authority_enrollment import reference_fields
    need(type(plan) is BoundedReviewPlan,"EXACT_PLAN_TYPE")
    assert_plan=build_plan(**{name:getattr(plan,name) for name in (
        "source_sha","reviewed_sha","rollback_sha","owner_policy",
        "native_config","root_scope")})
    need(plan==assert_plan,"EXACT_ORIGINAL_SIGNED_SCOPE")
    reference=reference_fields(signed_reference)
    need(type(independently_pinned_issuer_sha) is str
         and re.fullmatch(r"[0-9a-f]{64}",independently_pinned_issuer_sha)
         and isinstance(current_worker,bytes) and 1000<len(current_worker)<1000000
         and digest(current_worker)==plan.root_scope["installed_target_before"][
             str(manager.BOUNDED_REVIEW_WORKER)]["sha256"],
         "ORIGINAL_WORKER_SOURCE_IMAGE_CHANGED")
    required=set(BUNDLE_ASSETS)|{
        "tools/pmv4_e_bounded_review_guard.py",
        "tools/support_repair_host_worker.py",
    }
    need(isinstance(source_images,dict) and set(source_images)==required
         and all(isinstance(raw,bytes) and 16<len(raw)<1000000
                 for raw in source_images.values()),
         "EXACT_ROOT_SOURCE_FILE_BUNDLE")
    need(all(isinstance(raw,bytes) and 32<len(raw)<131072
             for raw in (
                 retirement_raw,original_pause_raw,pause_retirement_event_raw,
             )),"EXACT_ORIGINAL_HISTORY_IMAGES")
    try:
        policy=owner.document(source_images[SOURCE_PROFILE], 12000)
        from datetime import datetime, timezone
        when=datetime.fromisoformat(accepted_at)
        need(when.tzinfo is not None and when <= datetime.now(timezone.utc),
             "ACCEPTED_TIME_AWARE_AND_NOT_FUTURE")
    except (ValueError,TypeError,UnicodeError) as exc:
        raise PermissionError("BOUNDED_ENGINEERING_NATIVE_SOURCE_TIME") from exc
    # Canonicalize policy so the installed bytes match the reviewed
    # configuration digest; original pretty-printed source bytes are not
    # equivalent to an installed policy in immutable scope hashing.
    policy_raw=manager.canon(policy)
    root=plan.root_scope
    source_worker=source_images["tools/support_repair_host_worker.py"]
    source_guard=source_images["tools/pmv4_e_bounded_review_guard.py"]
    need(digest(policy_raw)==root["reviewed_target_after"][
             str(manager.BOUNDED_REVIEW_POLICY)]["sha256"]
         and digest(source_worker)==root["reviewed_target_after"][
             str(manager.BOUNDED_REVIEW_WORKER)]["sha256"]
         and digest(source_guard)==root["reviewed_target_after"][
             str(manager.BOUNDED_REVIEW_GUARD)]["sha256"]
         and all(digest(source_images[source_path])
                 == root["reviewed_target_after"][
                     str(manager.SYSTEM_UNITS/unit)]["sha256"]
                 for unit,source_path in manager.BOUNDED_REVIEW_UNITS.items()),
         "REVIEWED_EXACT_SOURCE_HASH_DRIFT")
    need(digest(retirement_raw)==root["retirement_sha256"]
         and digest(original_pause_raw)==root["escrow_pause_sha256"]
         and digest(pause_retirement_event_raw)==root["pause_retirement_event_sha256"],
         "ORIGINAL_PROTECTED_CHAIN_CHANGED")
    proof={
        "schema_version":"1.0",
        "authorization_kind":"verified_original_teams_plan",
        "claim_consumed":True,
        "source_sha":plan.source_sha,
        "scope_sha256":plan.digest,
        "teams_claim_sha256":digest(canonical(reference)),
        "issuer_verifier_sha256":independently_pinned_issuer_sha,
        "issued_at":accepted_at,
    }
    proof_raw=canonical(proof)
    receipt={
        "schema_version":"1.0",
        "action":manager.BOUNDED_REVIEW_ACTION,
        "state":"accepted",
        "source_sha":plan.source_sha,
        "scope_sha256":plan.digest,
        "retirement_sha256":root["retirement_sha256"],
        "historical_pause_sha256":root["escrow_pause_sha256"],
        "pause_retirement_record_sha256":root["pause_retirement_event_sha256"],
        "teams_plan_proof_sha256":digest(proof_raw),
        "root_policy_sha256":digest(policy_raw),
        "worker_sha256":digest(source_worker),
        "unit_sha256":{
            unit:digest(source_images[path])
            for unit,path in manager.BOUNDED_REVIEW_UNITS.items()
        },
        "bounded_guard_sha256":digest(source_guard),
        "allowed_support_ids":list(root["target_support_items"]),
        "required_scheduled_cycles":2,
        "teams_claim_consumed":True,
        "authorization_kind":"verified_original_teams_plan",
        "rollback_sha256":digest(current_worker),
        "accepted_at":accepted_at,
        "provider_writes":False,"source_merge_allowed":False,
        "production_release_allowed":False,
        "legacy_timer_restoration":False,
    }
    receipt_raw=canonical(receipt)
    actual=guard.verify_bounded_receipt_profile(
        receipt,retirement_raw=retirement_raw,
        pause_raw=original_pause_raw,
        retirement_event_raw=pause_retirement_event_raw,
        teams_proof_raw=proof_raw,policy_raw=policy_raw,
        installed_worker_raw=source_worker,unit_file_raw={
            unit:source_images[source]
            for unit,source in manager.BOUNDED_REVIEW_UNITS.items()},
        bounded_guard_raw=source_guard)
    need(actual["status"]=="accepted_for_exact_bounded_review"
         and actual["source_sha"]==plan.source_sha
         and actual["scope_sha256"]==plan.digest,
         "BOUNDED_SIDE_CAR_CAN_NOT_READ_ACCEPTED_IMAGES")
    after={
        manager.BOUNDED_REVIEW_GUARD:manager.image(source_guard,0,0o444),
        manager.BOUNDED_REVIEW_WORKER:manager.image(source_worker,1000,0o700),
        manager.BOUNDED_REVIEW_POLICY:manager.image(policy_raw,0,0o444),
        manager.BOUNDED_REVIEW_PROOF:manager.image(proof_raw,0,0o444),
        manager.BOUNDED_REVIEW_RECEIPT:manager.image(receipt_raw,0,0o444),
    }
    for unit,path in manager.BOUNDED_REVIEW_UNITS.items():
        after[manager.SYSTEM_UNITS/unit]=manager.image(source_images[path],0,0o644)
    need(set(map(str,after))==set(root["reviewed_target_after"])
         and all(
             root["reviewed_target_after"][str(path)] in (
                 "DERIVE_FROM_VERIFIED_ORIGINAL_TEAMS_CLAIM",
                 {"sha256":digest(image[0]),"uid":image[1],
                  "gid":image[2],"mode":oct(image[3]),"bytes":len(image[0])},
                 {"sha256":digest(image[0]),"uid":image[1],
                  "gid":image[2],"mode":oct(image[3])},
             )
             for path,image in after.items()),
         "BOUNDED_AFTER_IMAGES_DO_NOT_MATCH_SIGNED_SCOPE")
    return after


def encode_before_images(before):
    """Retain all seven original file images in Root journal BEFORE ANY write."""
    import base64
    return {str(path):None if image is None else {
        "base64":base64.b64encode(image[0]).decode("ascii"),
        "uid":image[1],"gid":image[2],"mode":oct(image[3]),
        "sha256":digest(image[0]),
    } for path,image in sorted(before.items(),key=lambda row:str(row[0]))}


def decode_before_images(retained,allowed):
    import base64
    need(isinstance(retained,dict) and set(retained)==set(map(str,allowed)),
         "ORIGINAL_ROLLBACK_TARGETS")
    out={}
    for path in allowed:
        value=retained[str(path)]
        if value is None:
            out[path]=None
            continue
        need(isinstance(value,dict) and set(value)=={
             "base64","uid","gid","mode","sha256"}
             and value["uid"]==value["gid"]
             and value["uid"] in (0,1000)
             and value["mode"] in ("0o700","0o444","0o644")
             and type(value["base64"]) is str
             and len(value["base64"])<2000000,
             "ORIGINAL_ROLLBACK_FILE_CUSTODY")
        try:
            raw=base64.b64decode(value["base64"],validate=True)
        except (ValueError,TypeError,base64.binascii.Error) as exc:
            raise PermissionError("BOUNDED_ENGINEERING_NATIVE_ROLLBACK_RAW") from exc
        need(0<len(raw)<1000000 and digest(raw)==value["sha256"],
             "BOUNDED_ROLLBACK_RAW_NOT_EXACT")
        out[path]=(raw,value["uid"],value["gid"],int(value["mode"],8))
    return out


def bounded_target_order():
    """Only newly reviewed isolation resources, not retired original units."""
    return (
        manager.BOUNDED_REVIEW_GUARD,
        manager.BOUNDED_REVIEW_WORKER,
        manager.BOUNDED_REVIEW_POLICY,
        manager.SYSTEM_UNITS/"jason-bounded-engineering-review.service",
        manager.SYSTEM_UNITS/"jason-bounded-engineering-review.timer",
        manager.BOUNDED_REVIEW_PROOF,
        manager.BOUNDED_REVIEW_RECEIPT,
    )


def transition_bounded_image_set(
    *, before, after, snapshot, atomic_replace, recovering=False,
):
    """Atomic, rollback-capable file pass behind EXISTING signed Root lock.

    The caller must verify original signed Teams authority and durably write
    immutable before-image journal BEFORE invoking this primitive. It itself
    offers no authorization and accepts no caller-selected target paths.
    """
    exact=bounded_target_order()
    need(isinstance(before,dict) and isinstance(after,dict)
         and set(before)==set(after)==set(exact)
         and type(recovering) is bool
         and callable(snapshot) and callable(atomic_replace),
         "EXACT_BOUND_TRANSACTION_IMAGE_SET")
    actual={}
    for path in exact:
        current=snapshot(path)
        need(current==before[path] or (recovering and current==after[path]),
             "FOREIGN_BOUND_TRANSACTION_BEFORE:"+path.name)
        actual[path]=current
    modified=[]
    for path in exact:
        if actual[path]==after[path]:
            continue
        # Native file writer must enforce unchanged before-image, no symlinks,
        # exact owner/mode, and atomic no-replace for formerly absent files.
        atomic_replace(path,actual[path],after[path])
        need(snapshot(path)==after[path],
             "BOUNDED_TARGET_AFTER_READBACK:"+path.name)
        modified.append(path)
    return tuple(modified)


def rollback_bounded_image_set(*, before, after, snapshot, atomic_replace):
    """Reverse EXACT original images only. Foreign state always DENIES."""
    exact=bounded_target_order()
    need(isinstance(before,dict) and isinstance(after,dict)
         and set(before)==set(after)==set(exact),
         "EXACT_ROOT_ROLLBACK_IMAGE_SET")
    current={}
    for path in exact:
        actual=snapshot(path)
        need(actual in (before[path],after[path]),
             "FOREIGN_BOUND_TRANSACTION_ROLLBACK:"+path.name)
        current[path]=actual
    changed=[]
    for path in reversed(exact):
        if current[path]==before[path]:
            continue
        atomic_replace(path,current[path],before[path])
        need(snapshot(path)==before[path],
             "BOUNDED_ROLLBACK_AFTER_READBACK:"+path.name)
        changed.append(path)
    return tuple(changed)


class BoundedReviewNativeHost(existing_release.TicketCoreReleaseHost):
    """Same original licensed-Owner Root release lock, journal and signer.

    This is NOT an alternative privileged CLI. The installed objective anchor
    creates this host only for a registered, original-signed Teams action. No
    provider or existing container action is implemented.
    """

    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins,_=anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY,"CURRENT_ROOT_GENERATION_REQUIRED")
        if execution:
            need(anchor.state_is_own_executor(native_plan),
                 "ROOT_EXECUTOR_IDENTITY_OR_UNIT_CHANGED")
        return pins

    def inspect(self, *, rollback_sha):
        self.boundary_pins()
        return ReadOnlyBoundedReviewHost(
            self.candidate,self.reviewed).inspect(rollback_sha=rollback_sha)

    def _io_before(self, plan):
        need(self._held and self.plan==plan,"SIGNED_ROOT_RELEASE_LOCK_REQUIRED")
        actual={path:manager.snapshot(path) for path in bounded_target_order()}
        described={str(path):manager.describe(raw) for path,raw in actual.items()}
        need(described==plan.root_scope["installed_target_before"],
             "ORIGINAL_PRODUCTION_FILE_IMAGES_CHANGED")
        return actual

    def _source_blobs(self):
        return {path:install.git("show",self.candidate+":"+path)
                for path in (
                    *BUNDLE_ASSETS,
                    "tools/pmv4_e_bounded_review_guard.py",
                    "tools/support_repair_host_worker.py",
                )}

    def _signed_after(self, plan, reference, before, *, accepted_at=None):
        from datetime import datetime,timezone
        need(self._held and self.plan==plan and
             isinstance(reference,dict),"EXACT_SIGNED_ROOT_SCOPE")
        pins=self.boundary_pins(execution=True)
        verifier_pin=pins["files_sha256"].get("tools/owner_objective_root_worker.py")
        need(type(verifier_pin) is str and
             re.fullmatch(r"[0-9a-f]{64}",verifier_pin) is not None,
             "ORIGINAL_SIGNED_TEAMS_VERIFIER_NOT_PINNED")
        return derive_exact_approved_images(
            plan,signed_reference=reference,
            independently_pinned_issuer_sha=verifier_pin,
            current_worker=before[manager.BOUNDED_REVIEW_WORKER][0],
            source_images=self._source_blobs(),
            retirement_raw=install.read(manager.RETIRE_RECEIPT,0,0o444),
            original_pause_raw=install.read(
                guard.BOUNDED_REVIEW_ARCHIVED_PAUSE,1000,0o600),
            pause_retirement_event_raw=install.read(
                guard.BOUNDED_REVIEW_PAUSE_RECORD,1000,0o600),
            accepted_at=(accepted_at or datetime.now(timezone.utc).isoformat()),
        )

    def _protected_peers(self):
        names=("jason-runtime","jason-mcp-pilot",
               "jason-teams-gateway","jason-pmv4-ticket-core")
        result={}
        for name in names:
            row=self._container(name)
            status=row["State"]
            need(status.get("Running") is True and
                 (status.get("Health") or {}).get("Status")
                 in (None,"healthy"),"PROTECTED_CORE_UNHEALTHY:"+name)
            result[name]={
                "id":row["Id"],"image":row["Image"],
                "started_at":status["StartedAt"],
            }
        return result

    def _signed_images_intent(self,plan,reference,before,after):
        from tools.owner_objective_authority_enrollment import reference_fields
        original=reference_fields(reference)
        return {
            "schema_version":"1.0",
            "action":ACTION,
            "scope":plan.scope(),
            "scope_sha256":plan.digest,
            "owner_authority_kind":"verified_original_teams_plan",
            "teams_claim":original,
            "before_images":encode_before_images(before),
            "after_images":encode_before_images(after),
            "after_sha256":{str(path):digest(image[0])
                for path,image in after.items()},
            "protected_peers_before":self._protected_peers(),
            "root_signed_claim_verified_before_mutation":True,
            "original_retirement_unchanged":True,
            "original_manager_guard_unchanged":True,
            "accepted_at":json.loads(after[
                manager.BOUNDED_REVIEW_RECEIPT][0])["accepted_at"],
        }

    def _rename_port(self):
        # The original hash-pinned PMv4 native helper owns the Root-safe
        # renameat2 no-replace primitive. No second filesystem writer.
        _,native_ports=manager.native()
        rename=native_ports["rename_noreplace"]
        need(callable(rename),"ROOT_ATOMIC_NO_REPLACE_REQUIRED")
        return rename

    def _root_policy_parent(self):
        # The sole newly needed Root policy directory is fixed, never
        # caller-supplied. If absent its creation belongs to this signed
        # 7-target release, and recovery verifies/removes only when empty.
        parent=manager.BOUNDED_REVIEW_POLICY.parent
        install.root_dir(parent.parent)
        # New-directory before-image is ABSENT in the signed seven-file
        # release. An existing directory belongs to a separate transaction
        # (or an interrupted original intent) and may not be adopted silently.
        need(not os.path.lexists(parent),
             "BOUNDED_ROOT_POLICY_DIRECTORY_ALREADY_PRESENT")
        parent.mkdir(mode=0o755)
        install.sync(parent.parent)
        install.root_dir(parent)

    def _write(self,path,before,after):
        need(self._held and self.plan is not None,"ROOT_ORIGINAL_LOCK_REQUIRED")
        manager.replace_exact(path,before,after,self._rename_port())

    def _restore_policy_parent(self,plan):
        need(self._held and self.plan==plan,"EXACT_ROOT_LOCK_FOR_DIRECTORY_ROLLBACK")
        folder=manager.BOUNDED_REVIEW_POLICY.parent
        need(plan.root_scope["new_root_policy_directory"]=={
            "path":str(folder),"uid":0,"gid":0,
            "mode":"0o755","before":"absent",
            "rollback":"remove_only_if_empty",
        },"FOREIGN_DIRECTORY_REMOVAL_SCOPE")
        if not os.path.lexists(folder):
            return
        install.root_dir(folder)
        need(not any(folder.iterdir()),"ROOT_BOUNDED_DIR_NOT_EMPTY")
        folder.rmdir()
        install.sync(folder.parent)
        need(not os.path.lexists(folder),"ROOT_BOUNDED_DIR_ROLLBACK_FAILED")

    def _status_systemd(self,unit):
        from tools.owner_objective_current_install import systemctl
        values=systemctl("show",unit,
            "-p","LoadState","-p","ActiveState","-p","UnitFileState",
            "-p","FragmentPath","--no-pager").decode()
        return dict(line.split("=",1) for line in values.splitlines()
                    if "=" in line)

    def _stop_owned_timer_and_service(self):
        """Never stop any legacy/protected unit; absent new units are no-ops."""
        need(self._held,"ROOT_BOUND_ROLLBACK_LOCK_REQUIRED")
        for name in (
            "jason-bounded-engineering-review.timer",
            "jason-bounded-engineering-review.service",
        ):
            current=self._status_systemd(name)
            need(current.get("LoadState") in ("loaded","not-found"),
                 "FOREIGN_SYSTEMD_UNIT_DURING_ROLLBACK:"+name)
            if current.get("LoadState")=="loaded":
                install.systemctl("stop",name)
                need(self._status_systemd(name).get("ActiveState")
                     in ("inactive","failed"),
                     "BOUNDED_SERVICE_COULD_NOT_QUIESCE:"+name)

    def _installed_timer(self, *, active):
        row=self._status_systemd("jason-bounded-engineering-review.timer")
        if active:
            need(row.get("ActiveState")=="active"
                 and row.get("LoadState")=="loaded"
                 and row.get("UnitFileState")=="static"
                 and row.get("FragmentPath")==str(
                     manager.SYSTEM_UNITS/
                     "jason-bounded-engineering-review.timer"),
                 "BOUND_TIMER_CURRENT_SYSTEMD_READBACK")
        else:
            need(row.get("ActiveState") in ("inactive","failed","")
                 and row.get("UnitFileState") in ("static","disabled",""),
                 "BOUND_TIMER_NOT_DISABLED")
        return row

    def _original_manager_status(self):
        status=ReadOnlyBoundedReviewHost(
            self.candidate,self.reviewed)._root_manager_verified()
        need(status.get("engineering_retired") is True,
             "ORIGINAL_ENGINEERING_RETIREMENT_CHANGED")
        return status

    def _verify_after(self,plan,reference,after,peers):
        need(self._held and self.plan==plan,"POSTFLIGHT_LOCK_REQUIRED")
        need(all(manager.snapshot(path)==image
                 for path,image in after.items()),
             "AFTER_IMAGE_NOT_CURRENT")
        need(self._installed_timer(active=True),
             "BOUNDED_TIMER_NOT_ACTIVE")
        need(self._protected_peers()==peers,"PROTECTED_PEER_REPLACED")
        self._original_manager_status()
        need(manager.snapshot(guard.BOUNDED_REVIEW_ACTIVE_PAUSE) is None,
             "ORIGINAL_PAUSE_RECREATED")
        for name in manager.RETIRED_UNITS:
            need(manager.snapshot(manager.SYSTEM_UNITS/name) is None,
                 "DELIBERATELY_RETIRED_SYSTEMD_UNIT_RECREATED")
        return {
            "status":"bounded_engineering_activation_verified",
            "scope_sha256":plan.digest,
            "source_sha":plan.source_sha,
            "original_signed_claim":reference,
            "bounded_timer_active":True,
            "actual_scheduled_cycles_verified":0,
            "provider_writes":False,
            "production_container_restarts":0,
        }

    def deploy(self,plan,reference):
        need(self._held and self.plan==plan,"ORIGINAL_SIGNED_TRANSACTION_REQUIRED")
        before=self._io_before(plan)
        after=self._signed_after(plan,reference,before)
        intent=self._signed_images_intent(plan,reference,before,after)
        # Source may have advanced after the original signed review was
        # prepared. Reverify protected main, precise candidate and required
        # CI under the held, original Root release lock before ANY mutation.
        from tools import owner_objective_maintenance_anchor as anchor
        anchor.verify_review_source(
            native_plan,plan.source_sha,plan.reviewed_sha)
        self._record(plan,"intent",intent)
        # Root journal is durable BEFORE the first file change.
        need(install.read(self._path(plan,"intent"),0,0o400,
                          maximum=2_000_000)==canonical(intent),
             "BOUND_ORIGINAL_INTENT_NOT_DURABLE")
        # Root journal exists before even the one newly permitted directory.
        # Any failure after this point, including mkdir failure, must attempt
        # exact audited rollback of all seven file targets and that directory.
        try:
            self._root_policy_parent()
            transition_bounded_image_set(
                before=before,after=after,
                snapshot=manager.snapshot,atomic_replace=self._write)
            install.systemctl("daemon-reload")
            self._installed_timer(active=False)
            install.systemctl("start","jason-bounded-engineering-review.timer")
            evidence=self._verify_after(
                plan,reference,after,intent["protected_peers_before"])
            self._record(plan,"result",evidence)
            return evidence
        except BaseException:
            self._stop_owned_timer_and_service()
            rollback_bounded_image_set(
                before=before,after=after,
                snapshot=manager.snapshot,atomic_replace=self._write)
            install.systemctl("daemon-reload")
            need(all(manager.snapshot(path)==image
                     for path,image in before.items()),
                 "ROOT_EXACT_ROLLBACK_FILE_READBACK")
            self._restore_policy_parent(plan)
            self._record(plan,"rollback",{
                "status":"bounded_engineering_exact_rollback_verified",
                "scope_sha256":plan.digest,
                "root_retirement_unchanged":True,
                "provider_writes":False,
            })
            raise

    def _retained_images(self,plan,reference):
        """Root immutable before/after images survive even if GitHub is down."""
        from tools.owner_objective_authority_enrollment import reference_fields
        need(self._held and self.plan==plan,
             "ROOT_SIGNED_RECOVERY_LOCK_REQUIRED")
        intent=owner.document(install.read(
            self._path(plan,"intent"),0,0o400,maximum=2_000_000),2_000_000)
        need(isinstance(intent,dict)
             and set(intent)=={
                 "schema_version","action","scope","scope_sha256",
                 "owner_authority_kind","teams_claim","before_images",
                 "after_images","after_sha256","protected_peers_before",
                 "root_signed_claim_verified_before_mutation",
                 "original_retirement_unchanged",
                 "original_manager_guard_unchanged","accepted_at",
             }
             and intent["schema_version"]=="1.0"
             and intent["action"]==ACTION
             and intent["scope"]==plan.scope()
             and intent["scope_sha256"]==plan.digest
             and intent["teams_claim"]==reference_fields(reference)
             and intent["owner_authority_kind"]=="verified_original_teams_plan"
             and intent["root_signed_claim_verified_before_mutation"] is True
             and intent["original_retirement_unchanged"] is True
             and intent["original_manager_guard_unchanged"] is True,
             "ORIGINAL_DURABLE_ROOT_TEAMS_INTENT_CHANGED")
        before=decode_before_images(
            intent["before_images"],set(bounded_target_order()))
        after=decode_before_images(
            intent["after_images"],set(bounded_target_order()))
        need(intent["after_sha256"]=={
            str(path):digest(image[0]) for path,image in after.items()
        },"RECOVERY_AFTER_IMAGE_SHA_CHANGED")
        need({str(path):manager.describe(image)
              for path,image in before.items()}
             ==plan.root_scope["installed_target_before"],
             "RECOVERY_BEFORE_IMAGE_SCOPE_CHANGED")
        need(after[manager.BOUNDED_REVIEW_WORKER][0]
             and digest(after[manager.BOUNDED_REVIEW_WORKER][0])
             ==plan.root_scope["reviewed_target_after"][
                 str(manager.BOUNDED_REVIEW_WORKER)]["sha256"],
             "RECOVERY_SIGNED_WORKER_IMAGE_CHANGED")
        return intent,before,after

    def terminal_result(self,plan,reference):
        need(self._held and self.plan==plan,"ORIGINAL_ROOT_LOCK_REQUIRED")
        path=self._path(plan,"result")
        if not os.path.lexists(path):
            return None
        row=owner.document(install.read(path,0,0o400,maximum=2_000_000))
        need(row.get("original_signed_claim")==reference
             and row.get("scope_sha256")==plan.digest
             and row.get("source_sha")==plan.source_sha
             and row.get("status")=="bounded_engineering_activation_verified"
             and row.get("bounded_timer_active") is True
             and row.get("actual_scheduled_cycles_verified")==0
             and row.get("provider_writes") is False,
             "FOREIGN_ROOT_BOUNDED_TERMINAL_RESULT")
        return row

    def original_signed_native_readback(self,plan,reference):
        need(self._held and self.plan==plan and
             self._own_reference==reference,
             "ORIGINAL_OWNER_CLAIM_AND_ROOT_LOCK_REQUIRED")
        receipt=self.terminal_result(plan,reference)
        need(receipt is not None,"ACTUAL_ROOT_RECEIPT_NOT_DURABLE")
        intent,_,after=self._retained_images(plan,reference)
        self._verify_after(plan,reference,after,
                           intent["protected_peers_before"])
        return owner.native_receipt(plan,reference)

    def recover_exact_original(self,plan,reference):
        """Recover ONLY the originally signed immutable Root intent.

        No new approval is generated or implied. A completed deployment is
        independently verified. A partial attempt rolls back exact originals;
        it never silently restarts legacy engineering or overwrites foreign
        files. Owner can later approve a fresh reviewed, exact release if the
        original transaction failed.
        """
        need(self._held and self.plan==plan and
             self._own_reference==reference,
             "ORIGINAL_OWNER_RECOVERY_LOCK_REQUIRED")
        intent,before,after=self._retained_images(plan,reference)
        outcome=self.terminal_result(plan,reference)
        if outcome is not None:
            return self.original_signed_native_readback(plan,reference)
        rollback_path=self._path(plan,"rollback")
        if os.path.lexists(rollback_path):
            rollback=owner.document(install.read(
                rollback_path,0,0o400,maximum=2_000_000))
            need(rollback=={
                "status":"bounded_engineering_exact_rollback_verified",
                "scope_sha256":plan.digest,
                "root_retirement_unchanged":True,
                "provider_writes":False,
            },"EXACT_ROLLBACK_RECEIPT")
            need(all(manager.snapshot(path)==image
                     for path,image in before.items()),
                 "POSTROLLBACK_IMMUTABLE_ORIGINAL_CHANGED")
            return {
                "status":"bounded_engineering_exact_rollback_verified",
                "scope_sha256":plan.digest,
            }
        # Existing fixed Root service names only. No broader systemd stop.
        self._stop_owned_timer_and_service()
        rollback_bounded_image_set(
            before=before,after=after,snapshot=manager.snapshot,
            atomic_replace=self._write)
        install.systemctl("daemon-reload")
        self._restore_policy_parent(plan)
        need(all(manager.snapshot(path)==image
                 for path,image in before.items()),
             "ORIGINAL_NATIVE_ROLLBACK_NOT_VERIFIED")
        self._original_manager_status()
        need(self._protected_peers()==intent["protected_peers_before"],
             "POSTROLLBACK_PROTECTED_PEER_CHANGED")
        self._record(plan,"rollback",{
            "status":"bounded_engineering_exact_rollback_verified",
            "scope_sha256":plan.digest,
            "root_retirement_unchanged":True,
            "provider_writes":False,
        })
        return {
            "status":"bounded_engineering_exact_rollback_verified",
            "scope_sha256":plan.digest,
        }


def review_activation(candidate, reviewed, rollback):
    """Existing native Root catalogue read-only publication; no activation."""
    host=BoundedReviewNativeHost(candidate,reviewed)
    plan=host.inspect(rollback_sha=rollback)
    need(plan.source_sha==candidate and plan.reviewed_sha==reviewed
         and plan.rollback_sha==rollback,"REVIEWED_ROOT_SOURCE_REVISIONS")
    identity=profile(plan)
    return {"scope":plan.scope(),"profile":identity.material(),
            "profile_sha256":identity.sha256}


def exact_before_scope(scope, *, handoff_absent=True):
    """A new original Teams decision can be issued only for truly absent work."""
    need(type(scope) is dict
         and scope.get("action")==ACTION
         and scope.get("scope_schema_id")==SCHEMA
         and type(scope.get("source_sha")) is str
         and type(scope.get("reviewed_sha")) is str
         and type(scope.get("rollback_sha")) is str,
         "EXACT_BOUNDED_SCOPE")
    if os.path.lexists(native_plan.LEDGER / (
            digest(canonical(scope)) + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(native_plan.ANCHOR_HANDOFF):
        return False
    host=BoundedReviewNativeHost(scope["source_sha"],scope["reviewed_sha"])
    try:
        return host.inspect(rollback_sha=scope["rollback_sha"]).scope()==scope
    except (PermissionError,ValueError,TypeError,OSError,
            subprocess.SubprocessError):
        return False


def _retained_plan(scope):
    """Never infer another Owner action from a partial installed file state."""
    need(type(scope) is dict and scope.get("action")==ACTION
         and scope.get("scope_schema_id")==SCHEMA,
         "RETAINED_SCOPE_NOT_BOUND")
    plan=build_plan(
        source_sha=scope["source_sha"],
        reviewed_sha=scope["reviewed_sha"],
        rollback_sha=scope["rollback_sha"],
        owner_policy=install.read(native_plan.OWNER_POLICY,0,0o444),
        native_config=install.read(native_plan.CONFIG,0,0o600),
        root_scope=scope["root_transaction_scope"])
    need(plan.scope()==scope,"RETAINED_ORIGINAL_PLAN_CHANGED")
    return plan


def dispatch_activation_handoff(pins,body):
    """Original Teams-native Root executor only; signed approval or deny.

    An installed anchor (not this module) validates current Root manifest,
    registered capability, generation SHA and fixed handoff before dispatch.
    This handler never trusts chat acknowledgement or a new approval JSON.
    """
    admission(pins)
    need(type(body) is dict
         and set(body)=={"scope_sha256","reference"}
         and type(body["scope_sha256"]) is str
         and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]),
         "ORIGINAL_OWNER_HANDOFF_NOT_TYPED")
    reference=owner.reference_fields(body["reference"])
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy

    cfg,store,_=anchor.context(native_plan,pins)
    offer=store.reviewed_offer(COMPONENT)
    need(offer is not None
         and offer["scope"].get("action")==ACTION
         and digest(canonical(offer["scope"]))==body["scope_sha256"],
         "ORIGINAL_BOUND_REVIEWED_PLAN")
    scope=offer["scope"]
    need(cfg.get("production_release_contract_version")=="2.0.0",
         "CURRENT_NATIVE_TEAMS_V2_REQUIRED")
    host=BoundedReviewNativeHost(scope["source_sha"],scope["reviewed_sha"])
    intent_path=native_plan.LEDGER/(body["scope_sha256"]+".intent.json")
    retained=os.path.lexists(intent_path)
    plan=(_retained_plan(scope) if retained else
          host.inspect(rollback_sha=scope["rollback_sha"]))
    host.plan=plan
    reviewed=profile(plan)
    need(plan.scope()==scope
         and reviewed.material()==offer["profile"]
         and reviewed.sha256==offer["profile_sha256"],
         "ORIGINAL_SIGNED_OWNER_SCOPE_CHANGED")
    worker.TRUSTED=Path(__file__).parents[1]
    authenticator,machines=worker.gateway_verifier(
        cfg,pins["files_sha256"])
    verify_installed_policy()
    ports={
        "authenticator":authenticator,
        "allowed_machine_identities":machines,
        "policy_digest":cfg["policy_digest"],
        "registered_profiles":(reviewed,),
        "allowed_components":frozenset({COMPONENT}),
        "current_owner_identity":lambda tenant,oid:worker.active_owner(
            cfg,tenant,oid,
            capabilities=tuple(native_plan.CAPABILITIES[op]
                               for op in cfg["operations"])),
    }
    envelope=store._read(store._plan(reference["approval_id"])/
                         "verified-decision.json")["signed_envelope"]
    decision=SignedBoundedReviewDecision(
        store=RootObjectiveStore(),
        approval_id=reference["approval_id"],
        signed_envelope=envelope,verify_ports=ports,
        clock=lambda:__import__("datetime").datetime.now(
            __import__("datetime").timezone.utc),
    )
    with host.lock():
        if retained:
            original,prior=decision.retained(plan)
            need(original==reference
                 and (prior is None or prior.get("status") in (
                     "verified","verified_rolled_back")),
                 "ORIGINAL_ALREADY_CLAIMED_TEAMS_SCOPE_CHANGED")
            host._own_reference=original
            state=host.recover_exact_original(plan,original)
            if state.get("status")=="bounded_engineering_exact_rollback_verified":
                action="verified_rolled_back"
            else:
                action="verified"
        else:
            authorized=decision.authorize(
                plan,boundary_pins=host.boundary_pins(),
                native_preflight=lambda ref: (
                    ref==reference
                    and bool(host._io_before(plan))
                    and host._original_manager_status().get("operational_ready") is True
                    and not os.path.lexists(
                        manager.BOUNDED_REVIEW_POLICY.parent)
                ),
            )
            need(authorized==reference,"ORIGINAL_SIGNED_TEAMS_CLAIM_CHANGED")
            host._own_reference=authorized
            try:
                result=host.deploy(plan,authorized)
                need(result["status"]=="bounded_engineering_activation_verified",
                     "NATIVE_EFFECT_NOT_VERIFIED")
                action="verified"
            except BaseException:
                rollback_path=host._path(plan,"rollback")
                if not os.path.lexists(rollback_path):
                    raise
                # Explicitly distinguish a complete exact rollback from a
                # successful activation. No false-positive service recovery.
                host.recover_exact_original(plan,authorized)
                action="verified_rolled_back"
        if action=="verified":
            decision.complete(plan,native_readback=lambda ref:
                              host.original_signed_native_readback(plan,ref))
        else:
            rollback_raw=install.read(host._path(plan,"rollback"),0,0o400)
            proof_digest=digest(rollback_raw)
            store.complete_verified_rollback(
                approval_id=reference["approval_id"],step_index=0,
                at=__import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc),
                native_proof=lambda claim:proof_digest
                    if claim.get("claim_id")==reference["claim_id"] else None,
            )
    need(owner.document(install.read(native_plan.ANCHOR_HANDOFF,0,0o400))
         ==body,"ORIGINAL_OWNER_HANDOFF_CHANGED")
    native_plan.ANCHOR_HANDOFF.unlink()
    install.sync(native_plan.ANCHOR_HANDOFF.parent)
    return {"status":action,"scope_sha256":plan.digest}
