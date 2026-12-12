"""Source-only exact Teams initial-Root transaction using original installer.

This module has NO CLI and cannot install or admit itself. The *separately*
reviewed and installed independent Root launcher must authenticate its
literal action/schema/source-pinned entrypoint and original signed Teams
Owner before any of these methods are called. On the current schema1 Root,
action admission unconditionally fails. No existing root production file is
changed by importing this module or invoking its read-only methods.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from tools import owner_objective_current_install as old
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_initial_anchor_teams as signed
from tools.owner_objective_authority_enrollment import reference_fields


def need(predicate, code):
    if not predicate:
        raise PermissionError("ROOT_TEAMS_INITIAL_ANCHOR_"+code)


class TeamsInitialAnchorHost(old.InitialAnchorHost):
    """Same sealed Root lock, journal, file and consumer transaction as MCP v1.

    Fixed native caller has to construct original signed Teams decision
    with its independently pinned Root store + verifier ports and supply
    independently pinned schema3 generation before applying this source.
    This class CANNOT promote from the currently installed schema1 on its own.
    """

    def __init__(self, p, candidate, reviewed, *, decision, pinned_generation):
        super().__init__(p,candidate,reviewed)
        need(isinstance(decision,signed.SignedInitialAnchorDecision),
             "ORIGINAL_TEAMS_DECISION_REQUIRED")
        self._decision=decision
        self._pinned_generation=pinned_generation

    def _consumed(self, approval_id):
        need(type(approval_id) is str and re.fullmatch(
            r"planapproval-(?:objective-)?[0-9a-f]{32}",approval_id),
            "EXACT_ORIGINAL_SIGNED_TEAMS_ID")
        return self.p.LEDGER/(approval_id+".initial-teams-consumed.json")

    def _original(self, plan):
        """Never accept arbitrary offline JSON; reauthenticate canonical store."""
        pinned=signed.admission(self._pinned_generation)
        need(pinned["action_id"]==self.p.INITIAL_ANCHOR_ACTION
             and pinned["scope_schema_id"]==self.p.INITIAL_ANCHOR_SCHEMA,
             "INDEPENDENT_NATIVE_ROOT_GENERATION_REQUIRED")
        signed.require_installed_signed_teams_only_channel()
        return self._decision.retained(plan)

    def _retained(self, plan, *, forward=False):
        self._locked()
        row=self._initial_row
        need(type(row) is dict,"EXACT_SIGNED_TEAMS_ROOT_INTENT_REQUIRED")
        original,reference=signed.restore_teams_initial_anchor_intent(row)
        need(original==plan and reference["approval_id"]==self._decision.approval_id,
             "ORIGINAL_SIGNED_TEAMS_SCOPE_CHANGED")
        raw=self.p.canonical(row)
        need(old.read(self._consumed(reference["approval_id"]),0,0o400,
                      maximum=16_000_000)==raw
             and old.read(self._path(plan,"intent"),0,0o400,
                      maximum=16_000_000)==raw,
             "ORIGINAL_ROOT_JOURNAL_IMAGES_NOT_DURABLE")
        registered,terminal=self._original(plan)
        from tools.owner_objective_authority_enrollment import owner_from
        owner_raw=old.read(self.p.OWNER_POLICY,0,0o444,maximum=32768)
        licensed=owner_from(owner_raw)
        ports=self._decision.verify_ports
        need(self.p.hash_bytes(owner_raw)==
                 plan.evidence["unchanged_files"][str(self.p.OWNER_POLICY)]
             and callable(ports.get("current_owner_identity"))
             and ports["current_owner_identity"](
                 licensed.tenant,licensed.owner_oid)==licensed.owner_principal,
             "CURRENT_LIVE_OWNER_AND_BOUND_POLICY_REQUIRED")
        need(registered==reference,"ORIGINAL_SIGNED_TEAMS_CLAIM_CHANGED")
        if terminal is not None:
            need(forward is False and self._initial_recovery,
                 "CONSUMED_TEAMS_CLAIM_CANNOT_AUTHORIZE_NEW_EFFECT")
        self._protected(plan)
        if forward:
            need(not self._initial_recovery and terminal is None,
                 "RECOVERY_CANNOT_EXECUTE_NEW_PRODUCTION_EFFECT")
        return reference

    def pause_refresh(self):
        # The fixed bootstrap owns the anchor lock. A periodic receipt may
        # have started this exact executor after the last idle observation;
        # stop it only under the durable original signed transaction.
        plan, _ = signed.restore_teams_initial_anchor_intent(self._initial_row)
        self._retained(plan)
        old.systemctl("stop", self.p.UNITS[1], self.p.UNITS[0])
        need(all(old.state(unit) == "inactive" for unit in self.p.UNITS),
             "ORIGINAL_EXECUTOR_NOT_QUIESCENT")

    def _publish_consumed_handoff(self, plan, reference):
        self._retained(plan)
        self.pause_refresh()
        body = dict(scope_sha256=plan.digest, reference=reference)
        raw = self.p.canonical(body)
        if os.path.lexists(self.p.ANCHOR_HANDOFF):
            need(old.read(self.p.ANCHOR_HANDOFF, 0, 0o400) == raw,
                 "ORIGINAL_TEAMS_HANDOFF_CHANGED")
        else:
            old.write_root(self.p.ANCHOR_HANDOFF, None, raw, 0o400)

    def _settle_initial_receipts(self, plan):
        # Both existing issuers are stopped by the original transaction now.
        # Drain only this claim's genuine receipt through the existing worker;
        # foreign packets remain for the unchanged empty-spool fence to deny.
        self._retained(plan)
        need(all(old.state(unit) == "inactive" for unit in self.p.UNITS)
             and all(not self._consumer_exact(plan, name)[1]["running"]
                     for name in self.p.INITIAL_ANCHOR_CONSUMERS),
             "ORIGINAL_RECEIPT_ISSUERS_NOT_QUIESCENT")
        from tools import owner_objective_root_worker as worker
        from tools.pmv4_teams_objective_admission import canonical
        # Keep the independently pinned original worker/store/signer in the
        # canonical namespace. Only this exact signed queue implementation is
        # loaded separately; its receipt dispatch still calls that original.
        import importlib.util
        import sys
        path = Path(__file__).with_name("owner_objective_root_worker.py")
        expected = next(file.after for file in plan.files if file.path ==
                        self.p.TRUSTED / "tools/owner_objective_root_worker.py")
        raw = old.read(path, 0, 0o444)
        need(raw == expected, "ORIGINAL_RECEIPT_QUEUE_SOURCE_CHANGED")
        name = "_jason_initial_signed_receipt_queue"
        spec = importlib.util.spec_from_file_location(name, path)
        need(spec is not None and spec.loader is not None,
             "ORIGINAL_RECEIPT_QUEUE_LOADER")
        queue = importlib.util.module_from_spec(spec)
        prior = sys.modules.get(name)
        sys.modules[name] = queue
        try:
            exec(compile(raw, str(path), "exec"), queue.__dict__)
        finally:
            if prior is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prior
        config = json.loads(next(file.before for file in plan.files
                                 if file.path == self.p.CONFIG))
        profile = signed.reviewed_profile(plan)
        offer = self._decision.store.reviewed_offer(signed.COMPONENT)
        need(offer is not None and offer["scope"] == plan.scope()
             and offer["profile_sha256"] == profile.sha256,
             "ORIGINAL_RECEIPT_REVIEW_CHANGED")
        handler = worker.ApprovalInfrastructureObjective(offer, config)
        operations = worker.RegisteredNativeOperations((
            worker.NativeOperationBinding(profile, handler),))
        ports = dict(self._decision.verify_ports,
                     registered_profiles=(profile,),
                     allowed_components=frozenset({signed.COMPONENT}))
        context = (self._decision.store, operations, ports, {}, canonical)
        receipt = dict(approval_id=self._decision.approval_id, step_index=0,
                       signed_envelope=self._decision.signed_envelope)
        for _ in range(128):
            if not queue.drain_one(config, context, spool=self.p.SPOOL,
                    private=self.p.PRIVATE, results_directory=self.p.RESULTS,
                    processed_directory=self.p.PRIVATE / "processed", receipt=receipt):
                break

    def apply_teams(self, plan=None, *, handoff=None):
        """One Root source-pinned original Teams release and exact transaction."""
        with self.lock():
            verified=signed.sealed_initial_source_admission(
                candidate_sha=self.candidate,reviewed_sha=self.reviewed)
            need(verified==self._pinned_generation,
                 "INDEPENDENT_INSTALLED_ROOT_SOURCE_CHANGED")
            signed.admission(verified)
            signed.require_installed_signed_teams_only_channel()
            current = self.inspect()
            need(plan is None or current == plan, "ROOT_CURRENT_BEFORE_IMAGE_CHANGED")
            plan = current
            need(not os.path.lexists(self.p.ANCHOR_HANDOFF),
                 "PREEXISTING_ROOT_HANDOFF_REQUIRES_RECOVERY")
            offer=self.p.initial_anchor_offer(plan)
            raw=self.p.canonical(offer)
            need(old.read(self.p.INITIAL_ANCHOR_OFFER,0,0o444,
                          maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES)==raw
                 and old.read(self._path(plan,"initial-offer"),0,0o400,
                          maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES)==raw,
                 "ORIGINAL_IMMUTABLE_SOURCE_REVIEW_REQUIRED")
            need(not os.path.lexists(self._path(plan,"intent"))
                 and not os.path.lexists(self._consumed(self._decision.approval_id)),
                 "EXACT_INITIAL_TEAMS_SCOPE_ALREADY_USED")
            # Native issuer/gateway/registered policy remain original. This
            # call revalidates exact live source/generation and one-use claim.
            reference=self._decision.authorize(
                plan,boundary_pins=self._pinned_generation,
                native_preflight=lambda ref: (
                    type(ref) is dict and ref["approval_id"]==self._decision.approval_id
                    and self.inspect()==plan
                    and not os.path.lexists(self._path(plan,"intent"))))
            reference_fields(reference)
            need(handoff is None or handoff == dict(
                scope_sha256=plan.digest, reference=reference),
                "ORIGINAL_TEAMS_CLAIM_CHANGED")
            at=self.clock()
            row=signed.teams_initial_anchor_intent(
                plan=plan,reference=reference,accepted_at=at.isoformat())
            need(len(self.p.canonical(row))<=16_000_000,
                 "SIGNED_ROOT_ORIGINAL_INTENT_BOUND")
            # Original claim and immutable before/after files are persisted
            # before ANY Root file mutation, consumer stop or freeze override.
            old.write_root(self._consumed(reference["approval_id"]),None,
                           self.p.canonical(row),0o400)
            self._record(self._path(plan,"intent"),row)
            self._initial_row=row
            self._publish_consumed_handoff(plan, reference)
            result=self._apply_retained_initial(plan)
            need(result=="initial_anchor_admission_verified",
                 "LIVE_NATIVE_ROOT_NOT_VERIFIED")
            self._decision.complete(
                plan,native_readback=lambda claim:self._native_root_readback(
                    plan,claim))
            return result

    def _native_root_readback(self, plan, claim):
        """Outcome only after the normal original Root installer readback."""
        need(self._initial_lock is not None,"NATIVE_ROOT_LOCK_REQUIRED")
        need(self.ready(plan),"ROOT_SIGNED_TEAMS_LIVE_READY_REQUIRED")
        actual=json.loads(old.read(self._path(plan,"result"),0,0o400))
        need(actual=={
            "scope_sha256":plan.digest,
            "status":"initial_anchor_admission_verified",
            "reference":reference_fields(claim),
        },"ORIGINAL_SIGNED_TEAMS_LIVE_RESULT_REQUIRED")
        self.verify_files(plan,after=True)
        self.verify_consumers(plan,after=True,healthy=True)
        self.verify_native(plan)
        restored=self._journal(plan).assert_restored()
        need(type(restored) is dict
             and restored.get("status")=="original_admission_restored"
             and restored.get("scope_sha256")==plan.digest,
             "ROOT_ORIGINAL_JOURNAL_NOT_RESTORED")
        return {
            "status":"verified",
            **{name:claim[name] for name in (
                "approval_id","plan_fingerprint","step_index","claim_id")},
            "candidate_sha":plan.source_sha,
            "scope_sha256":plan.digest,
            "manifest_sha256":self.p.initial_anchor_offer(plan)["manifest_sha256"],
        }

    def _verified_unapplied_original(self, plan):
        """Close a consumed claim only when its exact original host was never changed.

        This is a rollback readback, not a new action or permission to discard
        any unknown journal reservation. The original admission was already
        resumed by its independently verified, same-claim CAS recovery.
        """
        self._retained(plan)
        need(not self.ready(plan)
             and not any(os.path.lexists(d) for d in plan.directories)
             and old.state(self.p.UNITS[0]) == "inactive"
             and old.state(self.p.UNITS[1]) == "inactive",
             "ORIGINAL_UNAPPLIED_ROOT_AND_EXECUTOR_REQUIRED")
        self.verify_files(plan, after=False)
        self.verify_consumers(plan, after=False, healthy=True)
        self.verify_native(plan, restoring=True)
        self._journal(plan).assert_restored()  # no deletion or fake terminal event
        return True

    def recover_teams(self, approval_id):
        """Only original signed claimed intent; no new Owner approval issuance."""
        with self.lock():
            need(self._decision.approval_id==approval_id,
                 "ORIGINAL_SIGNED_TEAMS_RECOVERY_ID")
            signed.admission(self._pinned_generation)
            signed.require_installed_signed_teams_only_channel()
            row=json.loads(old.read(self._consumed(approval_id),0,0o400,
                                    maximum=16_000_000))
            plan,reference=signed.restore_teams_initial_anchor_intent(row)
            need(plan.source_sha==self.candidate
                 and plan.reviewed_sha==self.reviewed
                 and reference["approval_id"]==approval_id,
                 "ROOT_ORIGINAL_SIGNED_RECOVERY_SOURCE")
            self._initial_row,self._initial_recovery=row,True
            terminal=self._path(plan,"result")
            if os.path.lexists(terminal):
                need(old.read(self._path(plan,"intent"),0,0o400,
                              maximum=16_000_000)==self.p.canonical(row),
                     "ORIGINAL_SIGNED_INTENT_TERMINAL_CHANGED")
                result=json.loads(old.read(terminal,0,0o400))
                if (result.get("status") == "initial_anchor_admission_rollback_verified"
                        and old.state(self.p.UNITS[1]) == "inactive"):
                    self._verified_unapplied_original(plan)
                    return "initial_anchor_admission_rollback_verified"
                return self._terminal_readback(plan,reference,result)
            # Recovery cannot execute a new action; it can only finish the
            # exact previously authorized ready state or roll back originals.
            self._record(self._path(plan,"intent"),row)
            self._publish_consumed_handoff(plan, reference)
            self._retire_offer(plan)
            if self.ready(plan):
                return self._finish(plan)
            # A previously claimed and durably paused bootstrap can fail
            # before changing any Root file. Do not re-enter an unnecessary
            # journal drain merely to prove the unchanged original state.
            unchanged = (not self.ready(plan)
                and old.state(self.p.UNITS[0]) == "inactive"
                and old.state(self.p.UNITS[1]) == "inactive"
                and not any(os.path.lexists(d) for d in plan.directories)
                and all((old.read(f.path, f.uid, f.mode)
                         if os.path.lexists(f.path) else None) == f.before
                        for f in plan.files))
            if unchanged:
                self._verified_unapplied_original(plan)
                self._record(self._path(plan, "result"), dict(
                    scope_sha256=plan.digest,
                    status="initial_anchor_admission_rollback_verified",
                    reference=reference))
                return "initial_anchor_admission_rollback_verified"
            return self.rollback(plan)

def review_initial_anchor(candidate, reviewed, rollback):
    """Source-only fixed Root review; ZERO approval, activation or staging."""
    root_plan=old.verify_bundle(candidate,reviewed,initial_anchor=True)
    host=old.InitialAnchorHost(root_plan,candidate,reviewed)
    with host.lock():
        plan=host.inspect()
        before=json.loads(next(file.before for file in plan.files
                               if file.path==root_plan.CONFIG))
        need(before["source_sha"]==rollback,
             "ORIGINAL_REVIEW_ROLLBACK_REVISION")
        profile=signed.reviewed_profile(plan)
        need(profile.component_id==signed.COMPONENT
             and len(profile.steps)==1,"EXACT_FIRST_BOOTSTRAP_PROFILE")
        return {
            "scope":plan.scope(),
            "profile":profile.material(),
            "profile_sha256":profile.sha256,
        }


def initial_anchor_exact_before(p, pins, requested_scope):
    """The separate sealed Root first-trust preflight, no Root writes."""
    from tools import owner_objective_maintenance_anchor as fixed
    from tools.owner_objective_authority_enrollment import document
    need(type(requested_scope) is str
         and re.fullmatch(r"[0-9a-f]{64}",requested_scope) is not None
         and type(pins) is dict and pins.get("schema_version")=="1.0",
         "ROOT_V1_EXACT_FIRST_TRUST_SCOPE")
    signed.require_installed_signed_teams_only_channel()
    cfg,store,_=fixed.context(p,pins)
    need("approval-infrastructure" in cfg["operations"],
         "ORIGINAL_APPROVAL_OPERATION_REQUIRED")
    offer=store.reviewed_offer(signed.COMPONENT)
    need(type(offer) is dict
         and offer["scope"].get("action")==p.INITIAL_ANCHOR_ACTION
         and offer["scope"].get("scope_schema_id")==p.INITIAL_ANCHOR_SCHEMA
         and p.hash_bytes(p.canonical(offer["scope"]))==requested_scope,
         "ORIGINAL_REGISTERED_TEAMS_SCOPE_REQUIRED")
    root_plan=old.verify_bundle(offer["scope"]["source_sha"],
                                offer["scope"]["reviewed_sha"],
                                initial_anchor=True)
    host=old.InitialAnchorHost(root_plan,offer["scope"]["source_sha"],
                              offer["scope"]["reviewed_sha"])
    # The live V1 worker may be evaluating its OWN just-approved execute
    # packet. Select that one original signed plan from Root custody and
    # canonical running state; this is not a new claim or execution authority.
    import sqlite3
    pending=[]
    with sqlite3.connect("file:"+str(p.APPROVAL_DB)+"?mode=ro",uri=True,timeout=3) as db:
        for directory in store.root.iterdir():
            aid=directory.name
            if (re.fullmatch(r"planapproval-objective-[0-9a-f]{32}",aid) is None
                    or not (directory/"verified-decision.json").is_file()
                    or (directory/"claim-0.json").exists()):
                continue
            original=store._read(directory/"enrollment.json")
            requests=original.get("material",{}).get("requests")
            if not isinstance(requests,list) or len(requests)!=1:
                continue
            args=requests[0].get("arguments",{})
            if (args.get("scope_sha256")!=requested_scope
                    or args.get("action_id")!=p.INITIAL_ANCHOR_ACTION
                    or args.get("scope_schema_id")!=p.INITIAL_ANCHOR_SCHEMA
                    or args.get("native_profile_sha256")!=offer["profile_sha256"]):
                continue
            progress=db.execute("SELECT state,progress_json FROM universal_plan_progress "
                                "WHERE approval_id=?",(aid,)).fetchone()
            if progress and progress[0]=="running":
                details=json.loads(progress[1])
                need(details.get("completed_steps")==0 and
                     details.get("current_execution_id")==aid+"-0",
                     "ORIGINAL_SIGNED_PREFLIGHT_STATE")
                pending.append(aid)
    need(len(pending)<=1,"ORIGINAL_SIGNED_PREFLIGHT_AMBIGUOUS")
    host._native_teams_review=True
    host._initial_preflight_own_id=pending[0] if pending else None
    host._initial_preflight_scope=requested_scope
    with host.lock():
        plan=host.inspect()
        profile=signed.reviewed_profile(plan)
        need(plan.scope()==offer["scope"]
             and profile.material()==offer["profile"]
             and profile.sha256==offer["profile_sha256"]
             and plan.digest==requested_scope,
             "EXACT_ROOT_CURRENT_SOURCE_ORIGINAL_PROFILE")
        need(not os.path.lexists(host._path(plan,"intent")),
             "ROOT_ALREADY_CONSUMED_SCOPE")
        # The preparatory Root source offer is already written by the
        # original fixed installer (not this reviewer).
        actual=old.read(root_plan.INITIAL_ANCHOR_OFFER,0,0o444,
                        maximum=root_plan.INITIAL_ANCHOR_OFFER_MAX_BYTES)
        need(actual==p.canonical(p.initial_anchor_offer(plan)),
             "ORIGINAL_INITIAL_REVIEW_OFFER_CHANGED")
        return True


def dispatch_initial_teams_handoff(p,pins,body):
    """Fixed original Root worker handoff, never an operator-supplied module.

    The independent Root launcher has already verified exact schema1 closure
    and holds its existing exclusive lock, with the worker exited. This
    function revalidates the original immutable signed Teams offer/claim and
    the separate sealed Root source/CI, then delegates all seven-phase file,
    journal, listener and application recovery behavior to the ORIGINAL
    fixed initial anchor transaction. No fresh claim is minted here.
    """
    from tools import owner_objective_maintenance_anchor as fixed
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    from tools.owner_objective_authority_enrollment import reference_fields
    need(type(body) is dict and set(body)=={"scope_sha256","reference"}
         and type(pins) is dict and pins.get("schema_version") in ("1.0","3.0"),
         "EXACT_ROOT_FIRST_SIGNED_HANDOFF")
    reference=reference_fields(body["reference"])
    # A retained original Teams Root intent is the ONLY basis for recovery,
    # even if source moved, GitHub is unavailable or schema3 is already
    # partially installed. Independently verify its complete original bytes
    # before consulting the live native registration/Owner store.
    retained=p.LEDGER/(reference["approval_id"]+".initial-teams-consumed.json")
    recovering=os.path.lexists(retained)
    previous_plan=None
    if recovering:
        original_row=json.loads(old.read(retained,0,0o400,
                                         maximum=16_000_000))
        previous_plan,old_ref=signed.restore_teams_initial_anchor_intent(
            original_row)
        need(old_ref==reference
             and previous_plan.digest==body["scope_sha256"],
             "RETAINED_ORIGINAL_SIGNED_RECOVERY_CHANGED")
        before_config=next(file.before for file in previous_plan.files
                           if file.path==p.CONFIG)
        need(type(before_config) is bytes,
             "RETAINED_ORIGINAL_ROOT_BEFORE_CONFIG")
        old_config=json.loads(before_config)
    else:
        need(pins.get("schema_version")=="1.0",
             "SCHEMA3_CANNOT_START_FIRST_V1_TRUST")
        old_config=None
    cfg,store,ports=fixed.context(p,pins,retained_config=old_config)
    need("approval-infrastructure" in cfg["operations"],
         "ROOT_SIGNED_TEAMS_COMPONENT_ABSENT")
    review=store.reviewed_offer(signed.COMPONENT)
    need(type(review) is dict
         and review["scope"].get("action")==p.INITIAL_ANCHOR_ACTION
         and review["scope"].get("scope_schema_id")==p.INITIAL_ANCHOR_SCHEMA
         and p.hash_bytes(p.canonical(review["scope"]))==body["scope_sha256"],
         "ROOT_SIGNED_FIRST_SCOPE_CHANGED")
    scope=review["scope"]
    profile=ReviewedNativeProfile(
        **{**review["profile"],"steps":tuple(review["profile"]["steps"])})
    need(profile.sha256==review["profile_sha256"],
         "ROOT_ORIGINAL_REGISTERED_PROFILE_CHANGED")
    if recovering:
        need(previous_plan.scope()==scope,
             "RETAINED_ORIGINAL_SCOPE_REVIEW_CHANGED")
        source=signed.sealed_initial_source_recovery(
            candidate_sha=scope["source_sha"],
            reviewed_sha=scope["reviewed_sha"],
            scope_sha256=body["scope_sha256"],
            approval_id=reference["approval_id"])
    else:
        source=signed.sealed_initial_source_admission(
            candidate_sha=scope["source_sha"],
            reviewed_sha=scope["reviewed_sha"])
    signed.admission(source)
    config_bytes=old.read(p.CONFIG,0,0o600)
    pinned_cfg=json.loads(config_bytes)
    if recovering:
        expected=next(file for file in previous_plan.files
                      if file.path==p.CONFIG)
        need(config_bytes in (expected.before,expected.after),
             "RECOVERY_ONLY_EXACT_ROOT_CONFIG_IMAGES")
    else:
        need(pinned_cfg["source_sha"]==profile.steps[0][
                 "arguments"]["rollback_sha"],
             "ROOT_INITIAL_ORIGINAL_PROTECTED_V1_CHANGED")
    need(cfg["policy_digest"]==profile.policy_digest,
         "ROOT_INITIAL_ORIGINAL_PROTECTED_POLICY_CHANGED")
    original=store._read(
        store._plan(reference["approval_id"])/"verified-decision.json")
    need(type(original) is dict and
         type(original.get("signed_envelope")) is dict,
         "ROOT_ORIGINAL_GATEWAY_DECISION_ABSENT")
    ports=dict(ports,registered_profiles=(profile,),
               allowed_components=frozenset({signed.COMPONENT}))
    decision=signed.SignedInitialAnchorDecision(
        store=store,approval_id=reference["approval_id"],
        signed_envelope=original["signed_envelope"],
        verify_ports=ports,
        clock=lambda:datetime.now(timezone.utc))
    root_plan=old.verify_bundle(
        scope["source_sha"],scope["reviewed_sha"],initial_anchor=True,
        recovery_scope=(body["scope_sha256"] if recovering else None),
        recovery_approval_id=(reference["approval_id"] if recovering else None),
        original_signed_recovery=recovering)
    host=TeamsInitialAnchorHost(
        root_plan,scope["source_sha"],scope["reviewed_sha"],
        decision=decision,pinned_generation=source)
    # Recovery is an action of the SAME original consumed claim; it never
    # reissues a card, nor bypasses signed Root proof with old MCP identity.
    consumed=host._consumed(reference["approval_id"])
    need(os.path.lexists(consumed)==recovering,
         "ORIGINAL_SIGNED_CONSUMPTION_CHANGED")
    if recovering:
        result=host.recover_teams(reference["approval_id"])
    else:
        # apply_teams owns the fresh inspection and original authorization in
        # one host lock. It compares this exact signed handoff before consuming
        # intent, and publishes transport only after executor quiescence.
        result=host.apply_teams(handoff=body)
    need(result in ("initial_anchor_admission_verified",
                    "initial_anchor_admission_rollback_verified"),
         "ROOT_TERMINAL_EXACT_INITIAL_EFFECT_MISSING")
    if result=="initial_anchor_admission_verified":
        # Applied path already completed the original canonical success.
        # Recovery from a crash between the Root receipt and canonical
        # completion must close the SAME claim, not mint another approval.
        if store.status(approval_id=reference["approval_id"])[
                "state"]!="verified_complete":
            host._initial_recovery=True  # recovery readback only; no effect
            with host.lock():
                plan,_=signed.restore_teams_initial_anchor_intent(
                    host._initial_row)
                decision.complete(plan,native_readback=lambda claim:
                                  host._native_root_readback(plan,claim))
    else:
        # Failure must not be recorded as a successful Root upgrade. The
        # exact original rollback must be independently rechecked under
        # the same Root lock before the canonical store marks it terminal.
        paused_unapplied = False
        with host.lock():
            plan,prior=signed.restore_teams_initial_anchor_intent(
                host._initial_row)
            recorded=host._path(plan,"result")
            receipt=json.loads(old.read(recorded,0,0o400))
            need(receipt=={
                "scope_sha256":plan.digest,
                "status":"initial_anchor_admission_rollback_verified",
                "reference":prior},
                "ROOT_EXACT_SIGNED_TEAMS_ROLLBACK_RECEIPT")
            if recovering and old.state(p.UNITS[1]) == "inactive":
                # The exact old Root watcher was temporarily paused by this
                # already-consumed signed release; no changed Root images may
                # be accepted as a no-effect rollback.
                host._verified_unapplied_original(plan)
                paused_unapplied = True
            else:
                host._terminal_readback(plan,prior,receipt)
            raw=old.read(recorded,0,0o400)
            digest=p.hash_bytes(raw)
            def exact_claim(claim):
                from tools.scoped_backport_coordinated import teams_reference
                need(teams_reference(
                    claim,capability=signed.CONTRACT[0],
                    version=signed.CONTRACT[1],
                    arguments=signed.reviewed_profile(plan).steps[0][
                        "arguments"])==prior,
                    "ORIGINAL_TEAMS_ROLLBACK_CLAIM_CHANGED")
                return digest
            store.complete_verified_rollback(
                approval_id=prior["approval_id"],step_index=0,
                at=datetime.now(timezone.utc),native_proof=exact_claim)
    # Only the Root-installed fixed launcher may unlink the transport
    # handoff, and only after the original Root journal is terminal and
    # the canonical approval store has a verified original result.
    status=store.status(approval_id=reference["approval_id"])
    need(status["state"] in ("verified_complete","verified_rolled_back"),
         "ROOT_CANONICAL_SIGNED_CLAIM_NOT_TERMINAL")
    if os.path.lexists(p.ANCHOR_HANDOFF):
        current=json.loads(fixed.pinned_bytes(p.ANCHOR_HANDOFF,0o400))
        need(current==body,"ORIGINAL_TEAMS_HANDOFF_CHANGED")
        p.ANCHOR_HANDOFF.unlink()
        old.sync(p.ANCHOR_HANDOFF.parent)
    else:
        # A prior successful cleanup can precede a lost terminal response.
        # recover_teams already verified the original native terminal images
        # and journal; canonical completion above binds the same signed claim.
        need(recovering,"ORIGINAL_TEAMS_HANDOFF_MISSING")
    if result == "initial_anchor_admission_rollback_verified" and paused_unapplied:
        # Restore exactly the pre-release listener only AFTER the verified
        # no-effect receipt is terminal and the stale signed handoff is gone.
        need(old.state(p.UNITS[0]) == "inactive"
             and old.state(p.UNITS[1]) == "inactive",
             "ORIGINAL_PAUSED_EXECUTOR_CHANGED")
        old.systemctl("start", p.UNITS[1])
        need(old.state(p.UNITS[1]) == "active", "ORIGINAL_LISTENER_NOT_RESTORED")
        with host.lock():
            host._terminal_readback(plan, prior, receipt)
    return {"status":result,"scope_sha256":body["scope_sha256"],
            "original_teams":True}
