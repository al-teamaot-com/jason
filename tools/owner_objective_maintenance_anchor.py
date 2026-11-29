#!/usr/bin/env python3
"""Fixed independently enrolled launcher for the existing native approval queue.

No new approval store, signature, identity, listener, or arbitrary command.
A child worker may retain an exact signed claim, but only this independently
pinned process applies the reviewed closure after the child has exited.
"""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

ROOT=Path("/usr/local/lib/jason/owner-objective")
ANCHOR=ROOT/"anchor"
ENTRY=ANCHOR/"tools/owner_objective_maintenance_anchor.py"
PINS=Path("/etc/jason-owner-release/owner-objective-maintenance-anchor.json")
NATIVE=Path("/usr/local/lib/jason/scoped-backport")
WORKER=ROOT/"trusted/tools/owner_objective_root_worker.py"


def need(value,code):
    if not value:raise PermissionError("MAINTENANCE_ANCHOR_"+code)


def pinned_bytes(path,mode=0o444,maximum=2_000_000):
    for parent in path.parents:
        m=parent.lstat()
        need(stat.S_ISDIR(m.st_mode) and m.st_uid==m.st_gid==0 and not m.st_mode&0o022,"CUSTODY")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        m=os.fstat(f.fileno());link=path.lstat()
        need(stat.S_ISREG(m.st_mode) and m.st_uid==m.st_gid==0 and m.st_nlink==1
             and stat.S_IMODE(m.st_mode)==mode and (m.st_dev,m.st_ino)==(link.st_dev,link.st_ino)
             and 0<m.st_size<=maximum,"FILE")
        raw=f.read(maximum+1)
    need(len(raw)==m.st_size,"FILE_CHANGED")
    return raw


def verify_anchor():
    need(os.geteuid()==0 and sys.flags.isolated and sys.dont_write_bytecode
         and Path(__file__).resolve()==ENTRY,"INSTALLED_ROOT")
    doc=json.loads(pinned_bytes(PINS,0o400))
    legacy = doc.get("schema_version") == "1.0"
    expected_fields = {"schema_version", "source_sha", "files_sha256"}
    if not legacy:
        expected_fields.add("admitted_actions")
    need(set(doc)==expected_fields and doc["schema_version"] in ("1.0", "2.0")
         and re.fullmatch("[0-9a-f]{40}",doc["source_sha"])
         and 1<=len(doc["files_sha256"])<=32,"PINS")
    for name,digest in doc["files_sha256"].items():
        path=Path(name)
        need(not path.is_absolute() and ".." not in path.parts and path.suffix==".py"
             and path.parts[0] in ("tools","implementation")
             and re.fullmatch("[0-9a-f]{64}",digest)
             and sha256(pinned_bytes(ANCHOR/path)).hexdigest()==digest,"PIN_CHANGED")
    need(str(ENTRY.relative_to(ANCHOR)) in doc["files_sha256"]
         and {str(x.relative_to(ANCHOR)) for x in ANCHOR.rglob("*") if not x.is_dir()}
             ==set(doc["files_sha256"]),"CLOSURE")
    sys.path[:0]=[str(ANCHOR),str(NATIVE)]
    from tools import owner_objective_current_install_plan as p
    if legacy:
        need(set(doc["files_sha256"])==set(p.ANCHOR_FILES),"EXPECTED_CLOSURE")
    else:
        # The new closure and action admission require a separately reviewed
        # independent Root installation. Ordinary refresh cannot write PINS or
        # any anchor file, and a schema-1 record never admits this action.
        from tools.owner_objective_authority_enrollment import admission
        admission(doc)
    return doc,p


def authority_boundary_pins(*, execution=False):
    """Fixed Root source of v2 admission, never a worker-supplied allow flag."""
    pins, p = verify_anchor()
    from tools.owner_objective_authority_enrollment import admission
    admission(pins)
    if execution:
        need(state_is_own_executor(p), "FIXED_SERVICE")
    return pins


def context(p,pins,*,retained_config=None):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_admission import plan_digest
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools import scoped_backport_coordinated_host as live
    cfg=json.loads(pinned_bytes(p.CONFIG,0o600)) if retained_config is None else retained_config
    reg=worker.current_registration(cfg)
    if retained_config is None:
        need(reg==json.loads(pinned_bytes(p.REGISTRATION)),"REGISTRATION")
    # Use the independently enrolled signature implementation rather than the
    # mutable worker's imports to authenticate the original decision.
    worker.TRUSTED=ANCHOR
    auth,machines=worker.gateway_verifier(cfg,pins["files_sha256"])
    worker.current_policy(cfg,plan_digest)
    live.verify_installed_policy()
    caps=tuple(name for name,_ in reg["contracts"])
    def owner(tenant,oid):
        worker.current_policy(cfg,plan_digest)
        return worker.active_owner(cfg,tenant,oid,capabilities=caps)
    need(owner(cfg["tenant_id"],cfg["owner_oid"])==cfg["owner_identity_id"],"CURRENT_OWNER")
    ports=dict(authenticator=auth,allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"],current_owner_identity=owner)
    return cfg,RootObjectiveStore(),ports


def verify_review_source(p,candidate,reviewed):
    from tools import owner_objective_current_install as install
    from tools import pmv4_e_ci_refresh as ci
    from tools.owner_objective_ci import require_acceptance
    need(all(re.fullmatch("[0-9a-f]{40}",v) for v in (candidate,reviewed)),"SOURCE")
    # Fetch only immutable candidate/reviewed objects into existing Root
    # custody; no branch update or caller-controlled execution.
    install.git("fetch","--no-tags","--no-write-fetch-head","origin",candidate,reviewed)
    need(install.git("rev-parse",candidate+"^{tree}")==install.git("rev-parse",reviewed+"^{tree}"),"REVIEW_TREE")
    install.verify_refresh_review(candidate,p)
    ns=ci.load_pinned_attestor(ci.SOURCE,production=True);ci.paginate_required_checks(ns)
    evidence=ns["verify_ci"](reviewed)
    need(evidence["required_ci_passed"] is True and evidence["protected_main_ancestor"] is True,"CI")
    require_acceptance(ns["gh_api"],candidate)
    install.verify_refresh_review(candidate,p)


def exact_before(p,scope,*,handoff_absent=True):
    """Lock-independent no-intent/read-only probe; never import mutable code."""
    from tools import owner_objective_current_install as install
    digest=p.hash_bytes(p.canonical(scope))
    need(scope["action"]==p.REFRESH_ACTION and
         {row["path"] for row in scope["files"]}=={str(path) for path in p.REFRESH_TARGETS}
         and len(scope["files"])==len(p.REFRESH_TARGETS),"EXACT_TARGETS")
    if os.path.lexists(p.LEDGER/(digest+".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    for row in scope["files"]:
        path=Path(row["path"]);uid,mode=p.REFRESH_TARGETS[path]
        need((row["uid"],row["mode"])==(uid,oct(mode)),"TARGET_MODE")
        if p.hash_bytes(install.read(path,uid,mode))!=row["before_sha256"]:
            return False
    return True


def review(p,pins,candidate,reviewed,rollback):
    from tools import owner_objective_current_install as install
    cfg,_,_=context(p,pins)
    need(p.MAINTENANCE_COMPONENT in cfg["operations"] and cfg["source_sha"]==rollback,"NOT_ENROLLED")
    verify_review_source(p,candidate,reviewed)
    host=install.RefreshHost(p,candidate,reviewed)
    plan=host.inspect()
    profile=p.refresh_profile(plan)
    return dict(scope=plan.scope(),profile=profile.material(),profile_sha256=profile.sha256)


def make_host(p,scope,reference):
    from tools import owner_objective_current_install as install
    # The fixed launcher owns the exclusive anchor lock, and has already
    # waited for its sole child. It is itself the existing systemd service;
    # waiting for the service to become inactive would deadlock.
    class AnchorHost(install.RefreshHost):
        def pause_refresh(self):
            need(state_is_own_executor(p),"EXECUTOR_OWNERSHIP")
            if install.state(p.UNITS[1])=="active":install.systemctl("stop",p.UNITS[1])
            need(install.state(p.UNITS[1])=="inactive","LISTENER_NOT_PAUSED")
        def resume_refresh(self):
            need(state_is_own_executor(p),"EXECUTOR_OWNERSHIP")
            super().resume_refresh()
    host=AnchorHost(p,scope["source_sha"],scope["reviewed_sha"])
    host._own_refresh=dict(reference=reference,scope_sha256=p.hash_bytes(p.canonical(scope)))
    return host


def state_is_own_executor(p):
    from tools import owner_objective_current_install as install
    # The Root-owned fixed unit identifies the actual main process. No other
    # direct invocation of this module can acquire native mutation authority.
    main=install.systemctl("show",p.UNITS[0],"-p","MainPID","--value").strip()
    return main==str(os.getpid()).encode()


def handle_handoff(p,pins):
    from tools import owner_objective_current_install as install
    from tools.scoped_backport_coordinated import teams_reference
    if not os.path.lexists(p.ANCHOR_HANDOFF):return None
    body=json.loads(pinned_bytes(p.ANCHOR_HANDOFF,0o400))
    need(set(body)=={"scope_sha256","reference"} and re.fullmatch("[0-9a-f]{64}",body["scope_sha256"]),"HANDOFF")
    ref=body["reference"]
    if pins.get("schema_version") == "2.0":
        # Only the independently pinned v2 closure can import the expanded
        # action. It consumes the SAME immutable handoff and original store.
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        from tools.owner_objective_authority_enrollment import ACTION, dispatch_authority_handoff
        offered = RootObjectiveStore().reviewed_offer(p.MAINTENANCE_COMPONENT)
        if (offered is not None and offered["scope"].get("action") == ACTION
                and p.hash_bytes(p.canonical(offered["scope"])) == body["scope_sha256"]):
            return dispatch_authority_handoff(pins, body)
    # If the previous process died between config and registration writes,
    # use the immutable exact before-image solely to recover the retained
    # transaction. Current policy/grants and original signature still bind.
    intent=p.LEDGER/(body["scope_sha256"]+".intent.json")
    before=None
    if os.path.lexists(intent):
        import base64
        row=json.loads(pinned_bytes(intent,0o400,maximum=16_000_000))
        need(row["scope_sha256"]==body["scope_sha256"]==p.hash_bytes(p.canonical(row["scope"]))
             and row["authority_kind"]=="verified_original_teams_plan"
             and row["teams_claim"]==ref and row["scope"]["action"]==p.REFRESH_ACTION,"RECOVERY_INTENT")
        items=[x for x in row["images"] if x["path"]==str(p.CONFIG)]
        need(len(items)==1,"RECOVERY_CONFIG")
        before=json.loads(base64.b64decode(items[0]["before"],validate=True))
    cfg,store,ports=context(p,pins,retained_config=before)
    need(p.MAINTENANCE_COMPONENT in cfg["operations"],"NOT_ENROLLED")
    offer=store.reviewed_offer(p.MAINTENANCE_COMPONENT)
    need(offer is not None and p.hash_bytes(p.canonical(offer["scope"]))==body["scope_sha256"],"HANDOFF_SCOPE")
    scope=offer["scope"]
    path=store._plan(ref["approval_id"])
    envelope=store._read(path/"verified-decision.json")["signed_envelope"]
    claim,outcome=store.historical_native_claim(approval_id=ref["approval_id"],step_index=0,
        signed_envelope=envelope,authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    profile=ReviewedNativeProfile(**{**offer["profile"],"steps":tuple(offer["profile"]["steps"])})
    args=profile.material()["steps"][0]["arguments"]
    need(teams_reference(claim,capability=profile.steps[0]["capability_name"],
                         version=profile.steps[0]["capability_version"],arguments=args)==ref
         and profile.sha256==offer["profile_sha256"] and args["scope_sha256"]==body["scope_sha256"],
         "HANDOFF_CLAIM")
    if outcome is None:
        ports.update(registered_profiles=(profile,),allowed_components=frozenset({p.MAINTENANCE_COMPONENT}))
        decision=p.SignedRefreshDecision(store=store,approval_id=ref["approval_id"],
            signed_envelope=envelope,verify_ports=ports,clock=lambda:datetime.now(timezone.utc))
        host=make_host(p,scope,ref)
        digest=body["scope_sha256"]
        intent=p.LEDGER/(digest+".intent.json")
        result=p.LEDGER/(digest+".result.json")
        if os.path.lexists(intent):
            with host.lock():
                plan=host.retained_refresh(digest,allow_terminal=True)
                if not os.path.lexists(result):host.recover_refresh(plan)
                terminal=json.loads(pinned_bytes(result,0o400))
                if terminal["status"] in ("refresh_rollback_verified","refresh_interrupted_rollback_verified"):
                    need(terminal["scope_sha256"]==digest and not host.refresh_ready_retained(plan),
                         "ROLLBACK_RESULT")
                    host.verify_refresh(plan,after=False)
                    need(install.state(p.UNITS[1])=="active","ROLLBACK_LISTENER")
                    result_digest=sha256(pinned_bytes(result,0o400)).hexdigest()
                    outcome=store.complete_verified_rollback(approval_id=ref["approval_id"],step_index=0,
                        at=datetime.now(timezone.utc),
                        native_proof=lambda c:result_digest if c==claim else None)
                else:
                    need(terminal["status"] in ("refresh_verified","refresh_verified_recovered"),"TERMINAL_RESULT")
                    outcome=decision.complete(plan,native_readback=lambda r:host.readback_teams_refresh(plan,r))
        else:
            with host.lock():
                expired=store.complete_expired_unattempted(approval_id=ref["approval_id"],step_index=0,
                    at=datetime.now(timezone.utc),native_proof=lambda _:exact_before(p,scope,handoff_absent=False))
            if expired is not None:
                outcome=expired
            else:
                verify_review_source(p,scope["source_sha"],scope["reviewed_sha"])
                plan=host.inspect()
                need(plan.scope()==scope and plan.digest==digest,"REVIEW_CHANGED")
                outcome=p.transact_refresh(plan,host=host,decision=decision)
    need(outcome["status"] in ("verified","verified_not_started","verified_rolled_back"),"TERMINAL_RECEIPT")
    # Retain the immutable original claim and terminal receipt. Remove only
    # the processed transport handoff, not the authorization or audit trail.
    need(json.loads(pinned_bytes(p.ANCHOR_HANDOFF,0o400))==body,"HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink();install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome


@contextmanager
def exclusive(p):
    fd=os.open(p.ANCHOR_LOCK,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        m=os.fstat(fd)
        need(stat.S_ISREG(m.st_mode) and m.st_uid==m.st_gid==0 and m.st_nlink==1
             and stat.S_IMODE(m.st_mode)==0o600,"LOCK")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:os.close(fd)


def main():
    pins,p=verify_anchor()
    args=sys.argv[1:]
    if args == ["authority-admission"]:
        from tools.owner_objective_authority_enrollment import admission
        print(json.dumps(admission(pins), sort_keys=True));return
    if len(args)==4 and args[0]=="review-authority":
        from tools.owner_objective_authority_enrollment import admission, review_authority
        admission(pins)
        print(json.dumps(review_authority(*args[1:]),sort_keys=True));return
    if len(args)==4 and args[0]=="review":
        print(json.dumps(review(p,pins,*args[1:]),sort_keys=True));return
    if len(args)==2 and args[0]=="preflight":
        cfg,store,_=context(p,pins)
        offer=store.reviewed_offer(p.MAINTENANCE_COMPONENT)
        ready=False
        if (p.MAINTENANCE_COMPONENT in cfg["operations"] and offer is not None
                and p.hash_bytes(p.canonical(offer["scope"]))==args[1]):
            if offer["scope"].get("action") == "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY":
                from tools.owner_objective_authority_enrollment import admission, exact_before_scope
                admission(pins)
                ready=exact_before_scope(offer["scope"])
            else:
                ready=exact_before(p,offer["scope"])
        print(json.dumps({"ready":ready}));return
    if args==["--verify-only"]:
        context(p,pins)
        subprocess.run(["/usr/bin/python3","-I","-B",str(WORKER),"--verify-only"],check=True,timeout=120,cwd="/")
        return
    need(not args and state_is_own_executor(p),"FIXED_SERVICE")
    with exclusive(p):
        # Recover a retained transaction before starting a new child.
        handle_handoff(p,pins)
        subprocess.run(["/usr/bin/python3","-I","-B",str(WORKER)],check=True,timeout=3500,cwd="/")
        handle_handoff(p,pins)


if __name__=="__main__":
    main()
