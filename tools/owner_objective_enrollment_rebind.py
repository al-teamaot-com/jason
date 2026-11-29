"""Exact, independently approved metadata repair of an unfinished enrollment.

This bootstrap port appends audit records only. It neither installs code nor
approves a release. The original fixed anchor and signed Teams boundary remain.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import base64
import json
import os
from pathlib import Path
import re

from tools import owner_objective_current_install as install

ACTION = "REBIND-EXACT-INITIAL-MAINTENANCE-RUNTIME"
REVISION_LABELS = ("org.opencontainers.image.revision", "com.teamaot.jason.source_revision")
SUPERSEDED = "maintenance_enrollment_superseded_by_authenticated_rebind"
READY = "maintenance_anchor_ready_verified"
WAITING = "maintenance_anchor_installed_waiting_for_teams_runtime"
COMPLETE = "maintenance_runtime_binding_rebound"


def need(ok, code):
    install.need(ok, "REBIND_" + code)


def image_metadata_proof(old, new, original, replacement):
    """Permit only the two revision labels read by the installed controller."""
    candidate = original["candidate_sha"]
    stable = set(original) - {"candidate_image", "scope_sha256", "manifest_sha256", "review_source_sha"}
    need(set(replacement) == set(original) and all(original[k] == replacement[k] for k in stable),
         "RELEASE_SCOPE_EXPANDED")
    need(old["Id"] == original["candidate_image"] and new["Id"] == replacement["candidate_image"]
         and old["Id"] != new["Id"], "IMAGE_IDENTITY")
    need(old["RootFS"] == new["RootFS"] and old["RootFS"].get("Layers")
         and all(old.get(k) == new.get(k) for k in ("Architecture", "Os", "Variant")), "IMAGE_FILESYSTEM_CHANGED")
    expected = deepcopy(old["Config"])
    labels = expected.setdefault("Labels", {})
    need(any(labels.get(key) != candidate for key in REVISION_LABELS), "IMAGE_METADATA_NO_CHANGE")
    for key in REVISION_LABELS:
        labels[key] = candidate
    need(new["Config"] == expected, "IMAGE_CONFIG_CHANGED")
    canonical = install.json.dumps
    h = lambda value: install.sha256(canonical(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return dict(old_image=old["Id"], new_image=new["Id"], rootfs_sha256=h(old["RootFS"]),
                old_config_sha256=h(old["Config"]), new_config_sha256=h(new["Config"]),
                corrected_labels={key: candidate for key in REVISION_LABELS},
                platform={key: old.get(key) for key in ("Architecture", "Os", "Variant")})


def replacement_plan(p, original, runtime_release, source_sha, reviewed_sha, proof):
    need(all(isinstance(v, str) and re.fullmatch("[0-9a-f]{40}", v)
             for v in (source_sha, reviewed_sha)), "HELPER_SOURCE")
    need("initial_runtime_rebind" not in original.refresh.evidence, "ALREADY_REBOUND")
    evidence = dict(original.refresh.evidence, initial_runtime_rebind=dict(
        original_scope_sha256=original.digest, source_sha=source_sha, reviewed_sha=reviewed_sha,
        previous_runtime_release=original.runtime_release, image_metadata_proof=proof))
    refresh = replace(original.refresh, evidence=evidence)
    files = {f.path: f for f in original.files}
    updated = p.build_enrollment_plan(refresh=refresh,
        anchor_source={name: files[p.ANCHOR/name].after for name in p.ANCHOR_FILES},
        unit_before=files[p.EXECUTOR_UNIT].before,
        policy_before=next(f.before for f in original.activation_files if f.path == p.APPROVAL_POLICY),
        runtime_release=runtime_release)
    need(updated.files == original.files and updated.activation_files == original.activation_files
         and updated.new_grants == original.new_grants and updated.source_sha == original.source_sha
         and updated.reviewed_sha == original.reviewed_sha, "INSTALLED_SCOPE_CHANGED")
    return updated


@dataclass(frozen=True)
class RebindPlan:
    original: object
    replacement: object
    source_sha: str
    reviewed_sha: str
    evidence: dict

    def scope(self):
        return dict(action=ACTION, source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
            original_scope_sha256=self.original.digest,
            replacement_scope_sha256=self.replacement.digest,
            replacement_scope=self.replacement.scope(), observed=self.evidence,
            effects="append-exact-enrollment-audit-records-only",
            application_deployment_allowed=False, grant_changes_allowed=False,
            installed_file_changes_allowed=False, standing_authority=False,
            subsequent_human_decisions="signed-teams-only")

    @property
    def digest(self):
        return install.sha256(json.dumps(self.scope(),sort_keys=True,separators=(",", ":"),allow_nan=False).encode()).hexdigest()


def intent_for(p, plan, actor, at):
    encode = lambda v: None if v is None else base64.b64encode(v).decode()
    images = lambda rows: [dict(path=str(f.path),before=encode(f.before),after=encode(f.after)) for f in rows]
    return dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=actor,authenticated_at=at,
                images=images(plan.files),activation_images=images(plan.activation_files))


def publication_records(p, plan, actor, at):
    """The executable replacement intent is last; ready files precede it."""
    old, new = plan.original, plan.replacement
    return (
        (old.digest+".result.json", dict(scope_sha256=old.digest,status=SUPERSEDED,
            replacement_scope_sha256=new.digest,rebind_scope_sha256=plan.digest,at=at)),
        (new.digest+".phase1-ready.json", dict(scope_sha256=new.digest,status=READY)),
        (new.digest+".phase1-result.json", dict(scope_sha256=new.digest,status=WAITING)),
        (new.digest+".intent.json", intent_for(p,new,actor,at)),
    )


# This independent process acquires the installed native locks itself. Run it
# before the bootstrap lock; never recursively wait for the same host locks.
PREFLIGHT = """import sys,json,os
sys.path.insert(0,'/usr/local/lib/jason/scoped-backport')
from tools import scoped_backport_coordinated_root as d
from tools import scoped_backport_coordinated_host as l
m,p,review=d.exact_public_offer(sys.argv[1])
host=l.CoordinatedHost();host.bind_for_stage(m,p,review)
with host.release_lock(m):
    host.freshly_validate_live_scope(m)
    host.ensure_breaker_closed_and_workers_quiescent()
    host.deny_unresolved_attempt(m)
    assert not any(os.path.lexists(path) for path in (
        l.PRIVATE/'offers'/(m['release_id']+'.json'),host._journal_path(m),
        d.AUTH/'owner-approvals'/(m['release_id']+'.json'),
        d.PUBLIC_VIEW/('eligible-'+m['release_id']+'.json')))
print(json.dumps(dict(status='native_rebind_dependency_verified',release_id=m['release_id'])))
"""

ABSENCE = """import sys,json,os
sys.path[:0]=['/usr/local/lib/jason/scoped-backport','/usr/local/lib/jason/owner-objective/trusted']
from tools import scoped_backport_coordinated_root as d
from tools import scoped_backport_coordinated_host as l
from tools.pmv4_teams_objective_store import RootObjectiveStore
old=json.loads(sys.argv[1]);m,p,review=d.exact_public_offer(old['release_id'])
host=l.CoordinatedHost();host.bind_for_stage(m,p,review)
assert not any(os.path.lexists(path) for path in (
    l.PRIVATE/'offers'/(old['release_id']+'.json'),host._journal_path(m),
    d.AUTH/'owner-approvals'/(old['release_id']+'.json'),
    d.PUBLIC_VIEW/('eligible-'+old['release_id']+'.json')))
store=RootObjectiveStore()
for directory in store.root.iterdir():
    if not directory.name.startswith('planapproval-'):continue
    enrollment=store._enrollment(store._plan(directory.name))
    for step in enrollment['material']['requests']:
        args=step['arguments']
        assert args.get('scope_sha256') not in (old['scope_sha256'],m['scope_sha256'])
print(json.dumps(dict(manifest=m,profile=p,review_source_sha=review),sort_keys=True))
"""


class RebindHost:
    def __init__(self,p,candidate,reviewed):
        self.p=p; self.candidate=candidate; self.reviewed=reviewed

    def original(self,digest):
        p=self.p
        need(re.fullmatch("[0-9a-f]{64}",digest or ""),"ORIGINAL_SCOPE")
        row=json.loads(install.read(p.LEDGER/(digest+".intent.json"),0,0o400,maximum=16_000_000))
        scope=row["scope"]
        host=install.EnrollmentHost(p,scope["source_sha"],scope["reviewed_sha"])
        original=host.retained_enrollment(digest)
        need("initial_runtime_rebind" not in original.refresh.evidence,"ALREADY_REBOUND")
        return host,original

    def read_json(self,name):
        return json.loads(install.read(self.p.LEDGER/name,0,0o400,maximum=16_000_000))

    def append(self,name,value):
        path=self.p.LEDGER/name;raw=self.p.canonical(value)
        if os.path.lexists(path):
            need(install.read(path,0,0o400,maximum=16_000_000)==raw,"FOREIGN_LEDGER_RECORD")
        else:install.write_root(path,None,raw,0o400)

    def no_fork(self,original,allowed=None):
        for path in self.p.LEDGER.glob("*.intent.json"):
            row=self.read_json(path.name)
            scope=row["scope"]
            if scope.get("action")==ACTION and scope.get("original_scope_sha256")==original.digest:
                need(path.name==allowed,"EXISTING_DECISION_USE_RECOVERY")

    def inherited_live(self,host,original,*,superseded=None):
        p=self.p
        need(host.enrollment_marker(original,"phase1-ready",READY)
             and host.enrollment_marker(original,"phase1-result",WAITING),"PHASE1_NOT_VERIFIED")
        for suffix in ("activation-started","activation-ready"):
            need(not os.path.lexists(p.LEDGER/(original.digest+"."+suffix+".json")),"ACTIVATION_STARTED")
        result=p.LEDGER/(original.digest+".result.json")
        if os.path.lexists(result):
            need(superseded is not None and self.read_json(result.name)==superseded,"ORIGINAL_TERMINAL")
        need(all(install.read(f.path,f.uid,f.mode)==f.after for f in original.files),"PHASE1_CHANGED")
        need(all(install.read(f.path,f.uid,f.mode)==f.before for f in original.activation_files),"ACTIVATION_CHANGED")
        cfg=json.loads(install.read(p.CONFIG,0,0o600))
        hashes,grants=host.preserved(cfg)
        expected=dict(original.refresh.evidence["unchanged_files"])
        expected[str(p.EXECUTOR_UNIT)]=p.hash_bytes(next(f.after for f in original.files if f.path==p.EXECUTOR_UNIT))
        need(hashes==expected and grants==original.refresh.grants,"PRESERVED_AUTHORITY_CHANGED")
        host.verify_new_grants(original,allow_installed=False)
        install.run("/usr/bin/python3","-I","-B",p.ANCHOR/p.ANCHOR_ENTRY,"--verify-only",timeout=120)
        actual=host.native_observation()
        need(actual["peers"]==original.refresh.evidence["native"]["peers"],"PROTECTED_PEER_CHANGED")
        host.gates()
        # The retained plan can legitimately gain a no-effect receipt after
        # enrollment; bind its current immutable evidence, never stale timing.
        return {k:actual[k] for k in ("effective","peers","staged_release","staged_scope","native_intent_present","retained_plans")}

    def dependencies(self,original,*,preflight):
        p=self.p;release=original.runtime_release["release_id"]
        if preflight:install.run("/usr/bin/python3","-I","-B","-c",PREFLIGHT,release,timeout=240)
        raw=json.loads(install.run("/usr/bin/python3","-I","-B","-c",ABSENCE,p.canonical(original.runtime_release).decode(),timeout=120))
        current=json.loads(install.run("/usr/bin/python3","-I","-B","-c",install.ENROLLMENT_RELEASE_PROBE,release,timeout=180))
        need(current["manifest_sha256"]==p.hash_bytes(p.canonical(raw["manifest"]))
             and current["review_source_sha"]==raw["review_source_sha"],"OFFER_CHANGED")
        rows=json.loads(install.run("/usr/bin/docker","image","inspect",original.runtime_release["candidate_image"],current["candidate_image"],timeout=30))
        need(len(rows)==2,"IMAGE_COUNT")
        proof=image_metadata_proof(rows[0],rows[1],original.runtime_release,current)
        return current,proof

    def inspect(self,digest):
        host,original=self.original(digest)
        self.no_fork(original)
        observed=self.inherited_live(host,original)
        current,proof=self.dependencies(original,preflight=True)
        updated=replacement_plan(self.p,original,current,self.candidate,self.reviewed,proof)
        return RebindPlan(original,updated,self.candidate,self.reviewed,dict(native=observed,image=proof))

    def validate_live(self,plan,*,superseded=None):
        host,old=self.original(plan.original.digest)
        need(old==plan.original,"ORIGINAL_CHANGED")
        observed=self.inherited_live(host,old,superseded=superseded)
        current,proof=self.dependencies(old,preflight=False)
        need(observed==plan.evidence["native"] and proof==plan.evidence["image"]
             and current==plan.replacement.runtime_release,"LIVE_SCOPE_CHANGED")
        return host

    def decision(self,plan,actor,at):
        return dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=actor,authenticated_at=at)

    def retained(self,digest):
        need(re.fullmatch("[0-9a-f]{64}",digest or ""),"RECOVERY_SCOPE")
        row=self.read_json(digest+".intent.json");scope=row["scope"]
        need(row["scope_sha256"]==digest==self.p.hash_bytes(self.p.canonical(scope))
             and row["owner_oid"]==self.p.OWNER_OID and scope["action"]==ACTION
             and scope["source_sha"]==self.candidate and scope["reviewed_sha"]==self.reviewed,"RECOVERY_AUTHORITY")
        host,old=self.original(scope["original_scope_sha256"])
        replacement=replacement_plan(self.p,old,scope["replacement_scope"]["runtime_release"],
            self.candidate,self.reviewed,scope["observed"]["image"])
        plan=RebindPlan(old,replacement,self.candidate,self.reviewed,scope["observed"])
        need(plan.scope()==scope and plan.digest==digest,"RECOVERY_MATERIAL")
        return plan,row

    def publish(self,plan,row):
        p=self.p;records=publication_records(p,plan,row["owner_oid"],row["authenticated_at"])
        self.no_fork(plan.original,allowed=plan.digest+".intent.json")
        final_intent=p.LEDGER/records[-1][0]
        if not os.path.lexists(final_intent):
            self.validate_live(plan,superseded=records[0][1])
        else:
            # Publication may have finished before its response. Do not inspect
            # or undo a separately authorized phase-two activation afterward.
            for name,value in records:
                need(self.read_json(name)==value,"PUBLICATION_CHANGED")
        for name,value in records:self.append(name,value)
        old_host,_=self.original(plan.original.digest)
        need(old_host.retained_enrollment(plan.replacement.digest)==plan.replacement,"REPLACEMENT_RECONSTRUCTION")
        self.append(plan.digest+".result.json",dict(scope_sha256=plan.digest,status=COMPLETE,
            replacement_scope_sha256=plan.replacement.digest,original_scope_sha256=plan.original.digest))
        return dict(status=COMPLETE,scope_sha256=plan.digest,replacement_scope_sha256=plan.replacement.digest,
                    source_sha=plan.original.source_sha,reviewed_sha=plan.original.reviewed_sha)

    def apply(self,plan,actor):
        need(actor==self.p.OWNER_OID,"OWNER")
        # Complete expensive native preflight before acquiring its shared locks.
        need(self.inspect(plan.original.digest)==plan,"LIVE_SCOPE_CHANGED")
        host,_=self.original(plan.original.digest)
        with host.lock():
            self.no_fork(plan.original)
            self.validate_live(plan)
            at=datetime.now(timezone.utc).isoformat();row=self.decision(plan,actor,at)
            self.append(plan.digest+".intent.json",row)
            return self.publish(plan,row)

    def recover(self,digest):
        plan,row=self.retained(digest)
        host,_=self.original(plan.original.digest)
        with host.lock():return self.publish(plan,row)


def run_cli(args,p):
    need(args.runtime_release_id is None,"RELEASE_SELECTED_BY_ORIGINAL_SCOPE")
    host=RebindHost(p,args.candidate,args.reviewed)
    if args.recover_maintenance_runtime_rebind:
        need(args.enrollment_scope is None,"RECOVERY_SELECTS_RETAINED_SCOPE_ONLY")
        result=host.recover(args.scope)
    else:
        need(args.enrollment_scope is not None,"ORIGINAL_SCOPE_REQUIRED")
        plan=host.inspect(args.enrollment_scope)
        if args.inspect_maintenance_runtime_rebind:
            print(json.dumps(dict(status="reviewed_initial_runtime_rebind_not_applied",
                                  scope_sha256=plan.digest,scope=plan.scope()),sort_keys=True),flush=True)
            return
        need(args.scope==plan.digest and install.sys.stdin.isatty() and install.sys.stdout.isatty(),"EXACT_INTERACTIVE_SCOPE")
        print("Correct the remaining initial-enrollment Runtime image binding only.",flush=True)
        print("The installed anchor, files, grants and application containers are preserved.",flush=True)
        print("Reviewed scope: "+plan.digest,flush=True)
        print("Application deployment still requires its separate signed Teams decision.",flush=True)
        from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
        actor=owner_sign_in()
        need(input("Approve this exact correction? Type APPROVE or DENY: ").strip()=="APPROVE","OWNER_DECISION")
        install.verify_bundle(args.candidate,args.reviewed,refresh_review=True)
        result=host.apply(plan,actor)
    print(json.dumps(result,sort_keys=True),flush=True)
