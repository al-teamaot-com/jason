"""Native typed successor for the existing coordinated retention review.

The existing protected-main source review, Entra Owner verifier, shared
native locks, exact file-image replacement and immutable receipts supply
all authority. This installs only a read-only scheduled assessment; no
container, image, volume, provider, release policy or capacity mutation.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

ACTION="INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW"
INSTALL=Path("/usr/local/lib/jason/scoped-backport")
POLICY=Path("/etc/jason-owner-release/scoped-backport-coordinated-installed.json")
ROOT=Path("/var/lib/jason-owner-release/rollback-retention-scheduler")
TRIGGERS=("jason-scoped-backport-recovery.timer","jason-scoped-backport-requests.path")
SERVICES=("jason-scoped-backport-recovery.service","jason-scoped-backport-requests.service")
OWNER="bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
NEW={
 "retention_review_planner":(INSTALL/"tools/rollback_retention_plan.py","tools/rollback_retention_plan.py"),
 "retention_review_native":(INSTALL/"tools/rollback_retention_native.py","tools/rollback_retention_native.py"),
 "retention_review_policy":(Path("/etc/jason-owner-release/rollback-retention-policy-v2.json"),"config/operations/rollback-retention-v2.json"),
}
REPLACE={
 "host":(INSTALL/"tools/scoped_backport_coordinated_host.py","tools/scoped_backport_coordinated_host.py"),
 "dispatch":(INSTALL/"tools/scoped_backport_coordinated_root.py","tools/scoped_backport_coordinated_root.py"),
}


def need(ok,reason):
    if not ok:raise PermissionError("RETENTION_SCHEDULER_"+reason)


# An Owner who has just completed exact authenticated proof must not have to
# repeat sign-in because a *transient* independent health result raced the
# five-minute health cadence. This adds no authority or background worker:
# each bounded attempt reruns the untouched health, source and Root gates,
# and no Root approval or installation file is written unless all pass.
POST_OWNER_RETRYABLE_HEALTH_DENIALS=frozenset({
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_READBACK_NOT_CLEAN",
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_FRESH_READBACK_UNAVAILABLE",
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_NATIVE_CORE_HEALTH:authority_health_unverified",
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_NATIVE_CORE_HEALTH:full_restore_proof_unverified",
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_NATIVE_CORE_HEALTH:native_health_evidence_unavailable",
    "ENGINEERING_MANAGER_INSTALL_PIPELINE_NATIVE_CORE_HEALTH:native_health_changed_during_probe",
    "RETENTION_SCHEDULER_NATIVE_HEALTH",
    "PMV4_PROTECTED_PRODUCTION_BREAKER_OPEN",
    "PMV4_PRODUCTION_DRIFT_NOT_CLEAR",
    "PMV4_PRODUCTION_DRIFT_NOT_FRESH",
})


def continue_once_authenticated_with_healthy_gate(verified_once, *, clock=time.monotonic,
                                                  sleep=time.sleep, maximum_seconds=1200):
    """Retain only the in-memory exact identity proof through transient faults.

    Never replay the Owner identity prompt, never treat a failed health read as
    PASS, and never retry a changed source, scope, archive, file or target.
    Continuing the same proof requires the original process to remain alive.
    """
    need(callable(verified_once) and type(maximum_seconds) is int
         and 1 <= maximum_seconds <= 1200,"POST_OWNER_RETRY_BOUNDS")
    deadline=clock()+maximum_seconds
    attempts=0
    while True:
        try:
            return verified_once()
        except PermissionError as error:
            reason=str(error)
            if reason not in POST_OWNER_RETRYABLE_HEALTH_DENIALS:
                raise
            remaining=deadline-clock()
            if remaining<=0:
                raise
            attempts+=1
            print("POST_OWNER_AUTHENTICATED_SCOPE_PRESERVED_HEALTH_RETRY="+str(attempts)+
                  " REASON="+reason,flush=True)
            sleep(min(10.0,remaining))


def raw_digest(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(value):
    return raw_digest(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode())


def now():return datetime.now(timezone.utc)


def project_images(policy,code,ops):
    """Pure projection; no changes to any other existing pinned file."""
    snap,image=ops["snapshot"],ops["image"]
    old=snap(POLICY)
    need(old is not None and old[1:]==(0,0,0o600)
         and json.loads(old[0])==policy and policy["schema_version"]=="3.0",
         "POLICY_CUSTODY")
    pins=policy["file_sha256"]
    installed=set(NEW)&set(pins)
    need(installed in (set(),set(NEW)) and set(REPLACE)<=set(pins),
         "PRIOR_CLOSURE")
    # A fully pinned existing installation is a governed refresh of this same
    # native reader, not a second scheduler/approval engine. Partial installs
    # and unpinned foreign artifacts always deny.
    updating=installed==set(NEW)
    before={POLICY:old}
    after={}
    updated=json.loads(json.dumps(policy))
    for key,(path,source) in {**NEW,**REPLACE}.items():
        item=snap(path)
        if key in REPLACE or updating:
            need(item is not None and item[1:]==(0,0,0o444)
                 and raw_digest(item[0])==pins[key],"PRIOR_FILE")
        else:need(item is None,"NEW_FILE_EXISTS")
        before[path]=item
        # An existing verified retention closure already has its native host
        # and dispatcher. A retention-only maintenance transaction must not
        # implicitly deploy unrelated controller revisions (and their separately
        # governed dependency/authority changes). Retain the exact pinned bytes
        # and include them in the signed before/after scope. First installation
        # still projects the reviewed host/dispatcher to enable the scheduler.
        if updating and key in REPLACE:
            after[path]=item
            continue
        after[path]=image(code[source],0,0o444)
        updated["file_sha256"][key]=raw_digest(code[source])
    after[POLICY]=image((json.dumps(updated,sort_keys=True,separators=(",",":"))+"\n").encode(),0,0o600)
    return before,after


def replace_images(before,after,ops,p,*,restore=False):
    """Recover only exact approved before/after identities, never foreign data."""
    need(set(before)==set(after),"TARGET_SET")
    snap=ops["snapshot"]
    order=[x for x in after if x!=POLICY]+[POLICY]
    if restore:order.reverse()
    # Validate the complete actual set before touching any target.
    for path in order:
        need(snap(path) in (before[path],after[path]),"FOREIGN_FILE:"+path.name)
    for path in order:
        ops["cleanup_staged"](path,(before[path],after[path]))
        target=before[path] if restore else after[path]
        actual=snap(path)
        if actual!=target:
            ops["replace_exact"](path,actual,target,p["rename_noreplace"])
    need(all(snap(path)==(before if restore else after)[path] for path in order),
         "FILE_READBACK")


def run_action(args,n,p,code,planner,pending,verify_source,wait_fresh,ops,retention):
    need(os.geteuid()==0 and sys.flags.isolated==1,"ROOT_ISOLATED")
    need(re.fullmatch(r"[0-9a-f]{40}",args.candidate)
         and re.fullmatch(r"release-[0-9a-f]{16}",args.release_id or "")
         and bool(args.scope_sha)==bool(args.apply or args.resume),"EXACT_SCOPE")
    snap=ops["snapshot"]
    base=snap(POLICY)
    need(base is not None and base[1:]==(0,0,0o600),"NATIVE_POLICY")
    record=ROOT/args.candidate/args.release_id
    source_pins={k:raw_digest(v) for k,v in code.items()}
    expected_targets={POLICY}|{v[0] for v in (*NEW.values(),*REPLACE.values())}
    update_existing=set(NEW)<=set(json.loads(base[0])["file_sha256"])
    def current_source():
        remote=lambda: p["command"]([*p["USER"],"/usr/bin/git","ls-remote",
             "https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()
        pair=remote()
        need(len(pair)==2 and pair[1]=="refs/heads/main" and re.fullmatch(r"[0-9a-f]{40}",pair[0]),
             "PROTECTED_MAIN_UNVERIFIED")
        def git(*argv):
            return p["command"]([*p["USER"],"/usr/bin/git","-C",str(p["REPO"]),*argv])
        def ci(revision):
            helper=p["native_code"](p["NATIVE"]/"pmv4_e_ci_refresh.py",
                str(p["NATIVE"]/"pmv4_e_ci_refresh.py"),0,0o444)
            attestor=helper["load_pinned_attestor"](helper["SOURCE"],production=True)
            helper["paginate_required_checks"](attestor)
            return attestor["verify_ci"](revision)
        def checked():
            result=remote()
            return result[0] if len(result)==2 and result[1]=="refs/heads/main" else ""
        planner["verify_source_continuity"](args.candidate,pair[0],git=git,
            checked_remote=checked,protected_paths=set(source_pins),verify_ci=ci)
    def systemctl(*args):
        return p["command"](["/usr/bin/systemctl",*args],90)
    def triggers_active():
        for unit in TRIGGERS:
            need(systemctl("is-active",unit).strip()==b"active","TRIGGER_INACTIVE")
    def services_quiescent():
        for unit in SERVICES:
            need(systemctl("show",unit,"-p","ActiveState","--value").strip()==b"inactive",
                 "NATIVE_SERVICE_BUSY")
    # Resume verifies immutable exact before/after bytes before loading any
    # changed installed Python module. Its unchanged guard/readback ports
    # remain pinned by the original reviewed policy.
    approval=None
    if args.resume:
        for path in (ROOT,record.parent,record):retention["private_directory"](path,n)
        approval=json.loads(retention["read"](record/"approval.json",private=True))
        scope=approval["scope"];sha=digest(scope)
        need(sha==args.scope_sha==approval["scope_sha256"] and approval["owner_oid"]==OWNER
             and scope["action"]==ACTION and scope["policy"]["candidate_sha"]==args.candidate
             and scope["release_id"]==args.release_id and scope["source_files_sha256"]==source_pins
             and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800,
             "RESUME_SCOPE")
        before=ops["decode"](approval["before_images"],expected_targets)
        after=ops["decode"](approval["after_images"],expected_targets)
        need(scope["before"]=={str(k):ops["describe"](v) for k,v in before.items()}
             and scope["after"]=={str(k):ops["describe"](v) for k,v in after.items()}
             and all(snap(k) in (before[k],after[k]) for k in expected_targets),"RESUME_IMAGES")
        original_policy=json.loads(before[POLICY][0])
    else:
        need(not os.path.lexists(record),"EXISTING_TRANSACTION")
        original_policy=json.loads(base[0])
        before,after=project_images(original_policy,code,ops)
    # Check the installed host module before import. All other base
    # dependencies are independently pinned by the old native policy.
    for key,(path,source) in REPLACE.items():
        need(snap(path) in (before[path],after[path]),"INSTALLED_CODE_CHANGED")
    sys.path.insert(0,str(INSTALL))
    from tools import scoped_backport_coordinated_host as h
    from tools import scoped_backport_component_readback as readback
    from tools.pmv4_host_release_guard import IndependentHostGuard
    for key,path in h.FILES.items():
        if key not in REPLACE:
            need(raw_digest(h.trusted_bytes(path))==original_policy["file_sha256"][key],
                 "UNCHANGED_PIN:"+key)
    offer=h.active_staged_offer()
    need(offer is not None and offer["manifest"]["release_id"]==args.release_id,
         "ACTIVE_COMPLETED_RELEASE")
    manifest=offer["manifest"]
    def preserved(guard):
        current_source()
        need(guard.host_mutation_quiescent() and retention["audit_accepted"](),"NATIVE_HEALTH")
        pending(SimpleNamespace(p=p))
        need(h.active_staged_offer()==offer,"ACTIVE_OFFER_CHANGED")
        j=h.root_json(h.PRIVATE/"transactions"/(args.release_id+".json"))
        actual=readback.verify_live()
        need(j.get("status")=="outcome_recorded" and j.get("outcome")=="production_components_verified"
             and j.get("manifest_sha256")==digest(manifest)
             and j.get("scope_sha256")==manifest["scope_sha256"]
             and actual==j.get("proposed_readback"),"TERMINAL_COMPONENT_READBACK")
        for path in (h.PRIVATE/"transactions").glob("release-*.json"):
            need(h.root_json(path).get("outcome") in h.RESOLVED,"UNRESOLVED_RELEASE")
        desired=h.root_json(retention["DESIRED"])
        names,rows=retention["all_stopped"](p["command"],desired["rollback_container_prefixes"])
        return {"component_readback":actual,
             "protected_peers":{name:h.peer_snapshot(h.required_container(name),name) for name in manifest["protected_services"]},
             "desired_policy_sha256":raw_digest(h.trusted_bytes(retention["DESIRED"])),
             "deployment_config_sha256":raw_digest(h.trusted_bytes(retention["NORMAL"]/"deployment.json")),
             "rollback_count":len(names),"rollback_inventory_sha256":retention["inventory_digest"](planner,names,rows)}
    def make_scope(guard):
        h.verify_installed_policy()
        triggers_active()
        return {"schema_version":"1.0","action":ACTION,
            "policy":{"candidate_sha":args.candidate,"rollback_sha":original_policy["source_sha"]},
            "release_id":args.release_id,"manifest_sha256":digest(manifest),
            "release_scope_sha256":manifest["scope_sha256"],"source_files_sha256":source_pins,
            "installation_targets":sorted(map(str,expected_targets)),
            "before":{str(k):ops["describe"](v) for k,v in before.items()},
            "after":{str(k):ops["describe"](v) for k,v in after.items()},
            "existing_review_upgrade":update_existing,
            "approved_inflight_retention":retention["pending_exact_retention_recovery"](
                p,args.release_id,args.candidate,manifest_sha256=digest(manifest),
                expected_source_files=set(source_pins)-{
                    "tools/rollback_retention_schedule_install.py",
                    "tools/scoped_backport_coordinated_host.py",
                    "tools/scoped_backport_coordinated_root.py"}),
            "changed_installed_targets":[str(k) for k in sorted(expected_targets,key=str)
                                         if before[k]!=after[k]],
            "preserved":preserved(guard),"temporarily_paused_triggers":list(TRIGGERS),
            "queue_cutover":False,"production_release_approved":False,
            "provider_writes":False,"retirement_authorized":False,"standing_authority":False,
            "runtime_or_mcp_restart_allowed":False,"rollback_authorized":True}
    if not args.resume:
        wait_fresh()
        guard=IndependentHostGuard()
        with guard.host_release_transaction():scope=make_scope(guard)
        sha=digest(scope)
        if not args.apply:
            print(json.dumps({"status":"exact_retention_scheduler_preflight_passed","scope_sha256":sha,"scope":scope},sort_keys=True))
            return
        need(args.scope_sha==sha,"EXACT_SCOPE_APPROVAL")
        actor=n["owner"](scope)
        need(actor==OWNER,"OWNER_IDENTITY")
        def finalize_approved_scope_only_when_healthy():
            # On each retry, revalidate exact source, fresh readback, guard,
            # and re-derived original scope. A failure writes no Root receipt.
            nonlocal approval
            need(verify_source()==code,"APPROVED_SOURCE_CHANGED")
            wait_fresh()
            guard=IndependentHostGuard()
            with guard.host_release_transaction():
                need(make_scope(guard)==scope,"APPROVED_SCOPE_CHANGED")
                for path in (ROOT,record.parent,record):
                    retention["private_directory"](path,n,create=True)
                signed={"scope":scope,"scope_sha256":sha,"owner_oid":actor,
                        "approved_at":now().isoformat(),
                        "before_images":ops["encode"](before),"after_images":ops["encode"](after)}
                retention["immutable_record"](n,record/"approval.json",signed)
                approval=signed
        continue_once_authenticated_with_healthy_gate(finalize_approved_scope_only_when_healthy)
    need(approval is not None and approval["scope_sha256"]==digest(scope)
         and scope["manifest_sha256"]==digest(manifest),"DURABLE_APPROVAL")
    result_path=record/"result.json"
    if result_path.exists():
        result=json.loads(retention["read"](result_path,private=True))
        need(result.get("scope_sha256")==sha and result.get("status")=="scheduled_retention_review_verified",
             "TERMINAL_RECEIPT")
        print(json.dumps(result,sort_keys=True))
        return
    activation_path=record/"activation-start.json"
    if activation_path.exists():
        activation=json.loads(retention["read"](activation_path,private=True))
        need(activation.get("scope_sha256")==sha,"ACTIVATION_SCOPE")
    else:
        activation={"scope_sha256":sha,"observed_at":now().isoformat(),
                    "previous_timer_trigger":systemctl("show",TRIGGERS[0],"-p","LastTriggerUSec","--value").decode().strip()}
        retention["immutable_record"](n,activation_path,activation)
    # If a crash left the exact installation partially published, the same
    # authenticated transaction may finish it; every target must be one of
    # the two approved byte images. Never grant new authority on resume.
    def publish_files(*,restore=False):
        wait_fresh()
        guard=IndependentHostGuard()
        safe_to_resume=False
        paused=False
        try:
            with guard.host_release_transaction():
                need(preserved(guard)==scope["preserved"],"PRESERVED_SCOPE_CHANGED")
                if not restore and all(snap(k)==after[k] for k in expected_targets):
                    safe_to_resume=True
                    paused=True # idempotently restore triggers from a prior interrupted run
                    return
                services_quiescent()
                paused=True
                try:
                    systemctl("stop",*TRIGGERS)
                    services_quiescent()
                    replace_images(before,after,ops,p,restore=restore)
                    safe_to_resume=True
                except BaseException:
                    replace_images(before,after,ops,p,restore=True)
                    safe_to_resume=True
                    raise
        finally:
            # Never start a worker while the native mutation lock is held.
            # Unknown/foreign file state stays stopped for exact recovery.
            if paused and safe_to_resume:systemctl("start",*TRIGGERS)
        triggers_active()
    publish_files()
    triggers_active()
    # Verify the new installed module in a fresh isolated interpreter;
    # this process can still have the prior module in its import cache.
    try:
        result=p["command"](["/usr/bin/python3","-I","-B","-c",
            "import sys,json;sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');from tools import scoped_backport_coordinated_host as h;p=h.verify_installed_policy();print(json.dumps(h.retention_review_installed(p)))"],90)
        need(json.loads(result) is True,"INSTALLED_CLOSURE_READBACK")
    except BaseException:
        publish_files(restore=True)
        raise
    installed={"status":("retention_native_upgrade_pending_timer_verification"
                         if update_existing else "retention_scheduler_installed_not_yet_scheduled_verified"),
        "scope_sha256":sha,"release_id":args.release_id,"provider_writes":False,
        "retirement_authorized":False,"production_release_approved":False}
    retention["immutable_record"](n,record/"installed.json",installed)
    print(json.dumps(installed,sort_keys=True),flush=True)
    policy=planner["validate_policy"](json.loads(code["config/operations/rollback-retention-v2.json"]))
    policy_sha=planner["digest"](policy)
    review=h.PRIVATE/"retention-reviews"/(args.release_id+"-"+policy_sha[:16]+".json")
    # The actual existing timer, not a manual command, must create the first
    # receipt. A temporary health/lock deferral never authorizes cleanup.
    deadline=time.monotonic()+150
    while time.monotonic()<deadline:
        if review.exists():
            report=h.root_json(review)
            need(report.get("manifest_sha256")==scope["manifest_sha256"]
                 and report.get("scope_sha256")==scope["release_scope_sha256"]
                 and report.get("retention_policy_sha256")==policy_sha
                 and report.get("retirement_authorized") is False
                 and report.get("production_release_approved") is False
                 and report.get("native_preflight_required") is True
                 and report.get("owner_exact_approval_required") is True
                 and report.get("status") in ("retention_review_required","retention_review_no_eligible_targets")
                 and (update_existing or datetime.fromisoformat(report["observed_at"])
                      >=datetime.fromisoformat(activation["observed_at"])),
                 "SCHEDULED_RECEIPT_SCOPE")
            trigger=systemctl("show",TRIGGERS[0],"-p","LastTriggerUSec","--value").decode().strip()
            if trigger and trigger!=activation["previous_timer_trigger"] and (
                systemctl("show",SERVICES[0],"-p","Result","--value").strip()==b"success"
                and systemctl("show",SERVICES[0],"-p","ActiveState","--value").strip()==b"inactive"):
                wait_fresh()
                guard=IndependentHostGuard()
                with guard.host_release_transaction():
                    need(preserved(guard)==scope["preserved"] and
                         all(snap(k)==after[k] for k in expected_targets),"SCHEDULED_PRESERVED_SCOPE")
                    final={"status":("retention_native_upgrade_verified" if update_existing
                                     else "scheduled_retention_review_verified"),
                        "scope_sha256":sha,"release_id":args.release_id,"review_sha256":digest(report),
                        "review_status":report["status"],"retained":report["retained"],
                        "available_slots":report["available_slots"],
                        "eligible_historical_retirements":report["eligible_historical_retirements"],
                        "timer_trigger":trigger,"provider_writes":False,
                        "historical_review_reused":update_existing,
                        "retirement_authorized":False,"production_release_approved":False}
                    retention["immutable_record"](n,result_path,final)
                print(json.dumps(final,sort_keys=True))
                return
        time.sleep(5)
    print(json.dumps({"status":"installed_awaiting_scheduled_receipt","scope_sha256":sha,
        "same_approval_resume_required":True,"retirement_authorized":False},sort_keys=True))
