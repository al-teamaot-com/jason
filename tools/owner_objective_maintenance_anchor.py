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
BOOTSTRAP_ROOT=ANCHOR
BOOTSTRAP_PINS=Path("/etc/jason-owner-release/owner-objective-maintenance-bootstrap.json")
GENERATIONS=ROOT/"anchor-generations"
RECOVERY_ONLY=False

# Literal reviewed declarations are consumed without executing candidate code.
# A future exact signed generation update may add a handler and its declaration;
# it cannot silently change or remove an existing action contract.
MAINTENANCE_ACTION_SCOPES = (
    {"action_id": "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "scope_schema_id": "native-approval-closure-v2",
     "title": "Refresh the exact native approval implementation"},
    {"action_id": "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "scope_schema_id": "authority-enrollment-v1",
     "title": "Enroll exact finite client authority actions"},
    {"action_id": "UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR", "scope_schema_id": "maintenance-anchor-successor-v1",
     "title": "Upgrade the independently verified maintenance generation"},
    {"action_id": "PUBLISH-EXACT-REGISTERED-JSON-SELECTION", "scope_schema_id": "registered-json-selection-v1",
     "title": "Publish an exact registered JSON worker selection"},
    {"action_id": "ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION", "scope_schema_id": "json-playbook-admin-enrollment-v1",
     "title": "Enroll exact JSON playbook administration"},
    {"action_id": "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", "scope_schema_id": "ticket-core-policy-consumer-release-v1",
     "title": "Release the exact Ticket Core policy consumer",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS", "scope_schema_id": "json-registry-consumer-alignment-v1",
     "title": "Align the preserved JSON registry across its consumers",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION", "scope_schema_id": "external-ticket-json-selection-v1",
     "title": "Publish an exact external ticket JSON selection",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "PUBLISH-EXACT-ROOT-JSON-POLICY", "scope_schema_id": "root-json-policy-publication-v1",
     "title": "Publish a reviewed Root-owned JSON workflow policy",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
     "scope_schema_id": "initial-independent-anchor-admission-v1",
     "title": "Admit the originally signed first independent Root anchor",
     "component_id": "approval-infrastructure",
     "capability_name": "release.approval.maintenance.refresh",
     "capability_version": "1.0.0"},
    {"action_id": "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW",
     "scope_schema_id": "bounded-engineering-activation-v1",
     "title": "Activate exact bounded engineering reviewer",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "RESTORE-EXACT-RUNTIME-DNSFILTER-MOUNT",
     "scope_schema_id": "runtime-dnsfilter-mount-recovery-v1",
     "title": "Recover one exact stale Runtime credential mount",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "RESTORE-EXACT-ROOT-BREAKER-RECOVERY-TIMER",
     "scope_schema_id": "root-breaker-recovery-timer-release-v1",
     "title": "Install exactly the approved Root breaker recovery timer pair",
     "component_id": "coordinated-release", "capability_name": "release.production.native.promote",
     "capability_version": "2.0.0"},
    {"action_id": "LAUNCH-EXACT-ISOLATED-PARTNER-PILOT",
     "scope_schema_id": "isolated-partner-pilot-launch-v1",
     "title": "Launch exact isolated partner pilot"},
)
ANCHOR_EXTENSION_FILES = (
    "tools/owner_objective_authority_enrollment.py",
    "implementation/kernel/owner_authorization_policy.py",
    "tools/owner_objective_anchor_successor.py",
    "tools/owner_objective_json_policy.py",
    "tools/owner_objective_ticket_core_release.py",
    "tools/owner_objective_journal_admission.py",
    "tools/audit_journal_container_release.py",
    "implementation/orchestrator/journal_sql.py",
    "implementation/orchestrator/segmented_journal.py",
    "implementation/orchestrator/journal_outcomes.py",
    "implementation/orchestrator/event_store.py",
    "tools/owner_objective_json_registry_alignment.py",
    "tools/owner_objective_external_json_policy.py",
    "tools/owner_objective_root_json_publication.py",
    "tools/owner_objective_root_json_policy.py",
    "tools/deploy_live_container.py",
    "tools/pmv4_host_release_guard.py",
    "tools/pmv4_mcp_projection.py",
    "tools/pmv4_ticket_core_exact_projection.py",
    "tools/pmv4_e_ticket_owner_readback.py",
    "tools/owner_objective_initial_anchor_teams.py",
    "tools/owner_objective_initial_anchor_teams_host.py",
    "tools/owner_objective_bounded_engineering_release.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_bounded_review_guard.py",
    "tools/support_repair_host_worker.py",
    "tools/pmv4_e_dispatch_install.py",
    "tools/parallel_development_install.py",
    "tools/install_support_repair_host_worker.py",
    "tools/owner_objective_root_breaker_timer_release.py",
    "tools/owner_objective_root_runtime_remount.py",
    "implementation/kernel/native_release_selection.py",
    "tools/partner_preprod_native_launch.py",
)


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


def _stdlib_bundle(root,pins):
    # This verifier deliberately imports only stdlib. In particular, no
    # candidate helper or packages may establish their own initial trust.
    need(isinstance(pins,dict) and isinstance(pins.get("files_sha256"),dict)
         and 1<=len(pins["files_sha256"])<=64,"BOOTSTRAP_PIN_FIELDS")
    total=0
    for name,digest in pins["files_sha256"].items():
        path=Path(name)
        need(isinstance(name,str) and str(path)==name and not path.is_absolute()
             and ".." not in path.parts and path.suffix==".py" and 2<=len(path.parts)<=8
             and path.parts[0] in ("tools","implementation")
             and all(re.fullmatch(r"[A-Za-z0-9_.-]+",part) for part in path.parts)
             and isinstance(digest,str) and re.fullmatch(r"[0-9a-f]{64}",digest),"BOOTSTRAP_PIN_NAME")
        raw=pinned_bytes(root/path);total+=len(raw)
        need(sha256(raw).hexdigest()==digest and total<=8_000_000,"BOOTSTRAP_PIN_CHANGED")
    paths=tuple(root.rglob("*"))
    need(not root.is_symlink() and not any(path.is_symlink() for path in paths)
         and {str(path.relative_to(root)) for path in paths if not path.is_dir()}==set(pins["files_sha256"]),
         "BOOTSTRAP_EXACT_CLOSURE")


def _preliminary_generation(entry,doc,raw):
    bootstrap_raw=pinned_bytes(BOOTSTRAP_PINS,0o400)
    bootstrap=json.loads(bootstrap_raw)
    need(set(bootstrap)=={"schema_version","source_sha","files_sha256"}
         and bootstrap["schema_version"]=="1.0"
         and re.fullmatch(r"[0-9a-f]{40}",bootstrap["source_sha"])
         and {"tools/owner_objective_maintenance_anchor.py","tools/owner_objective_anchor_successor.py"}
             <=set(bootstrap["files_sha256"]),"IMMUTABLE_BOOTSTRAP_RECORD")
    _stdlib_bundle(BOOTSTRAP_ROOT,bootstrap)
    if entry==BOOTSTRAP_ROOT/"tools/owner_objective_maintenance_anchor.py":
        return BOOTSTRAP_ROOT,bootstrap_raw
    need(set(doc)=={"schema_version","source_sha","files_sha256","admitted_actions","generation_id","bootstrap_sha256"}
         and doc["bootstrap_sha256"]==sha256(bootstrap_raw).hexdigest(),"ACTIVE_GENERATION_FIELDS")
    selected=doc
    expected=GENERATIONS/str(doc["generation_id"])/"tools/owner_objective_maintenance_anchor.py"
    if entry!=expected:
        # A Root-retained before-image may choose old verified recovery code;
        # that code must still authenticate the original claim before effects.
        body=json.loads(pinned_bytes(Path("/var/lib/jason-owner-release/objectives/maintenance-handoff.json"),0o400))
        need(set(body)=={"scope_sha256","reference"} and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]),
             "RETAINED_GENERATION_HANDOFF")
        import base64
        intent=json.loads(pinned_bytes(Path("/etc/jason-owner-release/native-objective-current-install-ledger")/
            (body["scope_sha256"]+".intent.json"),0o400,maximum=16_000_000))
        need(intent.get("scope",{}).get("action")=="UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR"
             and intent["scope_sha256"]==body["scope_sha256"]==sha256(
                 json.dumps(intent["scope"],sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()).hexdigest()
             and intent["teams_claim"]==body["reference"]
             and raw in (base64.b64decode(intent["before_pins"],validate=True),
                         base64.b64decode(intent["after_pins"],validate=True)),"RETAINED_EXACT_GENERATION")
        selected=json.loads(base64.b64decode(intent["before_pins"],validate=True))
    need(selected.get("schema_version")=="3.0"
         and selected.get("bootstrap_sha256")==sha256(bootstrap_raw).hexdigest()
         and isinstance(selected.get("source_sha"),str) and re.fullmatch(r"[0-9a-f]{40}",selected["source_sha"])
         and isinstance(selected.get("generation_id"),str)
         and re.fullmatch(re.escape(selected["source_sha"])+r"-[0-9a-f]{24}",selected["generation_id"]),
         "EXECUTING_GENERATION_ID")
    root=GENERATIONS/selected["generation_id"]
    need(entry==root/"tools/owner_objective_maintenance_anchor.py","EXECUTING_GENERATION_ENTRY")
    _stdlib_bundle(root,selected)
    return root,bootstrap_raw


def verify_anchor():
    global ANCHOR,RECOVERY_ONLY
    entry=Path(__file__)
    need(os.geteuid()==0 and sys.flags.isolated and sys.dont_write_bytecode
         and entry.is_absolute() and entry.resolve()==entry,"INSTALLED_ROOT")
    raw=pinned_bytes(PINS,0o400)
    doc=json.loads(raw)
    if doc.get("schema_version")=="3.0":
        root,bootstrap_raw=_preliminary_generation(entry,doc,raw)
        sys.path[:0]=[str(root),str(NATIVE)]
        from tools import owner_objective_anchor_successor as successor
        pins,root,recovery=successor.select_verified_generation(entry_path=entry,
            active_raw=raw,bootstrap_raw=bootstrap_raw,read_bytes=pinned_bytes)
        from tools import owner_objective_current_install_plan as p
        ANCHOR=p._ACTIVE_ANCHOR=root;RECOVERY_ONLY=recovery
        return pins,p
    need(entry==ENTRY,"INSTALLED_ROOT")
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
    need(not RECOVERY_ONLY,"SELECTED_GENERATION_REQUIRED")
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
    need(scope["action"]==p.REFRESH_ACTION,"EXACT_ACTION")
    targets=p.refresh_targets(Path(row["path"]) for row in scope["files"])
    if os.path.lexists(p.LEDGER/(digest+".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    for row in scope["files"]:
        path=Path(row["path"]);uid,mode=targets[path]
        need((row["uid"],row["mode"])==(uid,oct(mode)),"TARGET_MODE")
        if row["before_sha256"] is None:
            need(path in {p.TRUSTED/name for name in p.TRUSTED_REFRESH_EXTENSION_FILES},
                 "EXACT_ABSENT_TARGET")
            if os.path.lexists(path):return False
        elif p.hash_bytes(install.read(path,uid,mode))!=row["before_sha256"]:
            return False
    directories=scope.get("created_directories",[])
    need(isinstance(directories,list) and len(directories)==len({row["path"] for row in directories})
         and all(row==dict(path=row["path"],uid=0,mode="0o755")
                 and Path(row["path"]) in p.REFRESH_EXTENSION_DIRECTORIES for row in directories),
         "EXACT_NEW_DIRECTORIES")
    return not any(os.path.lexists(Path(row["path"])) for row in directories)


def review(p,pins,candidate,reviewed,rollback):
    from tools import owner_objective_current_install as install
    cfg,_,_=context(p,pins)
    need(p.MAINTENANCE_COMPONENT in cfg["operations"] and cfg["source_sha"]==rollback,"NOT_ENROLLED")
    verify_review_source(p,candidate,reviewed)
    host=install.MaintenanceRefreshHost(p,candidate,reviewed)
    host._bind_unsigned_history=True
    plan=host.inspect()
    profile=p.refresh_profile(plan)
    return dict(scope=plan.scope(),profile=profile.material(),profile_sha256=profile.sha256)


def make_host(p,scope,reference):
    from tools import owner_objective_current_install as install
    # The fixed launcher owns the exclusive anchor lock, and has already
    # waited for its sole child. It is itself the existing systemd service;
    # waiting for the service to become inactive would deadlock.
    class AnchorHost(install.MaintenanceRefreshHost):
        _bind_unsigned_history=True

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
    if pins.get("schema_version") in ("1.0","3.0"):
        # Before first trust: only sealed first Root source can admit this
        # *one* new action after original Teams Owner approval.
        # After first trust: NEVER start a fresh bootstrap. The same Root
        # handoff may only finish/revert its already durable exact intent,
        # with original signed claim and source verified offline.
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        offered=RootObjectiveStore().reviewed_offer(p.MAINTENANCE_COMPONENT)
        if (offered is not None
                and offered["scope"].get("action")==
                    "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
                and offered["scope"].get("scope_schema_id")==
                    "initial-independent-anchor-admission-v1"
                and p.hash_bytes(p.canonical(offered["scope"]))==
                    body["scope_sha256"]):
            from tools.owner_objective_authority_enrollment import reference_fields
            refid=reference_fields(ref)["approval_id"]
            retained=p.LEDGER/(refid+".initial-teams-consumed.json")
            need(pins.get("schema_version")=="1.0"
                 or os.path.lexists(retained),
                 "SCHEMA3_ORIGINAL_FIRST_TRUST_RECOVERY_ONLY")
            from tools.owner_objective_initial_anchor_teams_host import (
                dispatch_initial_teams_handoff)
            return dispatch_initial_teams_handoff(p,pins,body)
    if pins.get("schema_version") == "3.0":
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        production = RootObjectiveStore().reviewed_offer("coordinated-release")
        if (production is not None
                and p.hash_bytes(p.canonical(production["scope"])) == body["scope_sha256"]):
            scope = production["scope"]
            domain, _, dispatch = production_handler(scope.get("action"), scope.get("scope_schema_id"))
            domain.admission(pins)
            return dispatch(pins, body)
    if pins.get("schema_version") in ("2.0","3.0"):
        # Only the independently pinned v2 closure can import the expanded
        # action. It consumes the SAME immutable handoff and original store.
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        from tools.owner_objective_authority_enrollment import ACTION, dispatch_authority_handoff
        offered = RootObjectiveStore().reviewed_offer(p.MAINTENANCE_COMPONENT)
        if (pins.get("schema_version")=="3.0" and offered is not None
                and offered["scope"].get("action") in ("PUBLISH-EXACT-REGISTERED-JSON-SELECTION",
                    "ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION")
                and p.hash_bytes(p.canonical(offered["scope"]))==body["scope_sha256"]):
            from tools.owner_objective_json_policy import dispatch_json_policy_handoff
            return dispatch_json_policy_handoff(pins,body)
        if (pins.get("schema_version")=="3.0" and offered is not None
                and offered["scope"].get("action")=="UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR"
                and p.hash_bytes(p.canonical(offered["scope"]))==body["scope_sha256"]):
            from tools.owner_objective_anchor_successor import dispatch_successor_handoff
            return dispatch_successor_handoff(pins,body)
        if (pins.get("schema_version")=="3.0" and offered is not None
                and (offered["scope"].get("action"), offered["scope"].get("scope_schema_id")) ==
                ("LAUNCH-EXACT-ISOLATED-PARTNER-PILOT", "isolated-partner-pilot-launch-v1")
                and p.hash_bytes(p.canonical(offered["scope"]))==body["scope_sha256"]):
            from tools.partner_preprod_native_launch import dispatch_partner_handoff
            return dispatch_partner_handoff(pins,body)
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


def maintenance_catalogue(pins):
    if pins.get("schema_version")=="3.0":
        from tools.owner_objective_anchor_successor import catalogue
        return catalogue(pins)
    from tools.owner_objective_authority_enrollment import admission
    admission(pins)
    return dict(schema_version="1.0",capability_name="release.approval.maintenance.refresh",
        capability_version="2.0.0",anchor_source_sha=pins["source_sha"],actions=list(MAINTENANCE_ACTION_SCOPES[:2]))


def review_action(p,pins,action,schema,candidate,reviewed,rollback,*,selection_policy=None):
    pairs={(row["action_id"],row["scope_schema_id"]) for row in maintenance_catalogue(pins)["actions"]}
    need((action,schema) in pairs,"ACTION_NOT_INDEPENDENTLY_ADMITTED")
    publication=(action,schema)==("PUBLISH-EXACT-REGISTERED-JSON-SELECTION","registered-json-selection-v1")
    need((publication and isinstance(selection_policy,dict)) or (not publication and selection_policy is None),
         "EXACT_PUBLICATION_PAYLOAD_ONLY")
    if publication:
        from tools.owner_objective_json_policy import review_selection
        return review_selection(candidate,reviewed,rollback,selection_policy)
    if (action,schema)==("ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION","json-playbook-admin-enrollment-v1"):
        from tools.owner_objective_json_policy import review_admin
        return review_admin(candidate,reviewed,rollback)
    if (action,schema)==("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE","native-approval-closure-v2"):
        return review(p,pins,candidate,reviewed,rollback)
    if (action,schema)==("ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                         "initial-independent-anchor-admission-v1"):
        from tools.owner_objective_initial_anchor_teams_host import review_initial_anchor
        return review_initial_anchor(candidate,reviewed,rollback)
    if (action,schema)==("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","authority-enrollment-v1"):
        from tools.owner_objective_authority_enrollment import review_authority
        return review_authority(candidate,reviewed,rollback)
    if (action,schema)==("UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR","maintenance-anchor-successor-v1"):
        from tools.owner_objective_anchor_successor import review_successor
        return review_successor(candidate,reviewed,rollback)
    if (action,schema)==("LAUNCH-EXACT-ISOLATED-PARTNER-PILOT","isolated-partner-pilot-launch-v1"):
        from tools.partner_preprod_native_launch import review_partner
        return review_partner(pins,candidate,reviewed,rollback)
    raise PermissionError("MAINTENANCE_ANCHOR_TYPED_HANDLER_UNAVAILABLE")


def exec_verified_generation(pins,args=()):
    from tools import owner_objective_anchor_successor as successor
    root=successor.generation_root(pins)
    successor.validate_generation(pins,pinned_bytes(BOOTSTRAP_PINS,0o400))
    successor.verified_bundle(root,pins,pinned_bytes)
    os.execv("/usr/bin/python3",["/usr/bin/python3","-I","-B",str(root/successor.ENTRY),*args])


def route_bootstrap(p,args):
    """Cold starts visit original trusted recovery code before any successor."""
    if Path(__file__)!=BOOTSTRAP_ROOT/"tools/owner_objective_maintenance_anchor.py":return
    from tools import owner_objective_anchor_successor as successor
    raw=pinned_bytes(PINS,0o400)
    active=successor.validate_generation(json.loads(raw),pinned_bytes(BOOTSTRAP_PINS,0o400))
    if args:
        # Read-only calls report the currently selected implementation. They
        # do not reconcile a transaction or borrow service mutation authority.
        if active["generation_id"]!="bootstrap":exec_verified_generation(active,args)
        return
    need(state_is_own_executor(p),"FIXED_SERVICE")
    transition=successor.retained_transition(pinned_bytes,raw)
    target=json.loads(transition.before_pins) if transition is not None else active
    if target["generation_id"]!="bootstrap":exec_verified_generation(target)


def forward_after_handoff(p,pins,outcome):
    if pins.get("schema_version")!="3.0":return
    from tools import owner_objective_anchor_successor as successor
    active=successor.validate_generation(json.loads(pinned_bytes(PINS,0o400)),pinned_bytes(BOOTSTRAP_PINS,0o400))
    if outcome is not None and outcome.get("status")=="anchor_successor_ready":
        # Only the independently authenticated original handler returns ready.
        # The unchanged handoff survives exec and is closed by the new MainPID.
        exec_verified_generation(active)
    if Path(__file__)!=successor.generation_root(active)/successor.ENTRY:
        exec_verified_generation(active)



def production_handler(action, schema):
    """Fixed, independently pinned production implementations; no caller module path."""
    if (action, schema) == ("RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER",
                            "ticket-core-policy-consumer-release-v1"):
        from tools import owner_objective_ticket_core_release as domain
        return domain, domain.review_release, domain.dispatch_release_handoff
    if (action, schema) == ("ALIGN-EXACT-JSON-REGISTRY-CONSUMERS",
                            "json-registry-consumer-alignment-v1"):
        from tools import owner_objective_json_registry_alignment as domain
        return domain, domain.review_alignment, domain.dispatch_alignment_handoff
    if (action, schema) == ("PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION",
                            "external-ticket-json-selection-v1"):
        from tools import owner_objective_external_json_policy as domain
        return domain, domain.review_publication, domain.dispatch_publication_handoff
    if (action, schema) == ("PUBLISH-EXACT-ROOT-JSON-POLICY",
                            "root-json-policy-publication-v1"):
        from tools import owner_objective_root_json_policy as domain
        return domain, domain.review_publication, domain.dispatch_publication_handoff
    if (action, schema) == (
            "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW",
            "bounded-engineering-activation-v1"):
        from tools import owner_objective_bounded_engineering_release as domain
        return domain, domain.review_activation, domain.dispatch_activation_handoff
    if (action, schema) == (
            "RESTORE-EXACT-ROOT-BREAKER-RECOVERY-TIMER",
            "root-breaker-recovery-timer-release-v1"):
        from tools import owner_objective_root_breaker_timer_release as domain
        return domain, domain.review_activation, domain.dispatch_activation_handoff
    if (action, schema) == ("RESTORE-EXACT-RUNTIME-DNSFILTER-MOUNT",
                            "runtime-dnsfilter-mount-recovery-v1"):
        from tools import owner_objective_root_runtime_remount as domain
        return domain, domain.review_activation, domain.dispatch_activation_handoff
    raise PermissionError("OBJECTIVE_EXACT_PRODUCTION_ACTION_REQUIRED")

def main():
    pins,p=verify_anchor()
    args=sys.argv[1:]
    if pins.get("schema_version")=="3.0":route_bootstrap(p,args)
    if len(args) in (1, 3) and args[0] == "production-admission":
        pair = args[1:] if len(args) == 3 else (
            "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", "ticket-core-policy-consumer-release-v1")
        domain, _, _ = production_handler(*pair)
        print(json.dumps(domain.admission(pins), sort_keys=True)); return
    if len(args) in (4, 6) and args[0] == "review-production":
        need(not RECOVERY_ONLY, "SELECTED_GENERATION_REQUIRED")
        pair = args[1:3] if len(args) == 6 else (
            "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", "ticket-core-policy-consumer-release-v1")
        domain, review, _ = production_handler(*pair)
        domain.admission(pins)
        extra = {}
        if tuple(pair) in (
                ("PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION", "external-ticket-json-selection-v1"),
                ("PUBLISH-EXACT-ROOT-JSON-POLICY", "root-json-policy-publication-v1")):
            from tools.owner_objective_authority_enrollment import document
            maximum = (65536 if tuple(pair) == (
                "PUBLISH-EXACT-ROOT-JSON-POLICY", "root-json-policy-publication-v1") else 131072)
            extra["selection_policy"] = document(sys.stdin.buffer.read(maximum + 1), maximum)
        revisions = args[3:] if len(args) == 6 else args[1:]
        print(json.dumps(review(*revisions, **extra), sort_keys=True)); return
    if len(args) == 2 and args[0] == "production-preflight":
        cfg, store, _ = context(p, pins)
        offer = store.reviewed_offer("coordinated-release")
        ready = False
        if (cfg.get("production_release_contract_version") == "2.0.0" and offer is not None
                and p.hash_bytes(p.canonical(offer["scope"])) == args[1]):
            scope = offer["scope"]
            domain, _, _ = production_handler(scope.get("action"), scope.get("scope_schema_id"))
            domain.admission(pins)
            ready = domain.exact_before_scope(scope)
        print(json.dumps({"ready": bool(ready)})); return
    if len(args)==4 and args[0]=="review-initial-teams":
        need(not RECOVERY_ONLY and pins.get("schema_version")=="1.0",
             "EXACT_FIRST_TRUST_REVIEW_ONLY")
        from tools.owner_objective_initial_anchor_teams_host import (
            review_initial_anchor)
        print(json.dumps(review_initial_anchor(*args[1:]),
                         sort_keys=True));return
    if len(args)==2 and args[0]=="preflight-initial-teams":
        need(not RECOVERY_ONLY and pins.get("schema_version")=="1.0"
             and re.fullmatch(r"[0-9a-f]{64}",args[1]),
             "EXACT_FIRST_TRUST_PREFLIGHT_ONLY")
        from tools.owner_objective_initial_anchor_teams_host import (
            initial_anchor_exact_before)
        print(json.dumps({"ready":bool(
            initial_anchor_exact_before(p,pins,args[1]))},
            sort_keys=True));return
    if args==["maintenance-catalogue"]:
        print(json.dumps(maintenance_catalogue(pins),sort_keys=True));return
    if len(args)==6 and args[0]=="review-action":
        need(not RECOVERY_ONLY,"SELECTED_GENERATION_REQUIRED")
        payload=None
        if tuple(args[1:3])==("PUBLISH-EXACT-REGISTERED-JSON-SELECTION","registered-json-selection-v1"):
            from tools.owner_objective_authority_enrollment import document
            payload=document(sys.stdin.buffer.read(131073),131072)
        print(json.dumps(review_action(p,pins,*args[1:],selection_policy=payload),sort_keys=True));return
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
            elif offer["scope"].get("action")=="UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR":
                from tools.owner_objective_anchor_successor import exact_before_scope
                ready=exact_before_scope(offer["scope"])
            elif offer["scope"].get("action") in ("PUBLISH-EXACT-REGISTERED-JSON-SELECTION",
                    "ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION"):
                from tools.owner_objective_json_policy import exact_before_scope
                ready=exact_before_scope(offer["scope"])
            elif (offer["scope"].get("action"),offer["scope"].get("scope_schema_id")) == (
                    "LAUNCH-EXACT-ISOLATED-PARTNER-PILOT","isolated-partner-pilot-launch-v1"):
                from tools.partner_preprod_native_launch import exact_before_scope
                ready=exact_before_scope(pins,offer["scope"])
            else:
                ready=exact_before(p,offer["scope"])
        print(json.dumps({"ready":ready}));return
    if args in (["--verify-only"],["generation-proof"]):
        need(not RECOVERY_ONLY,"SELECTED_GENERATION_REQUIRED")
        context(p,pins)
        subprocess.run(["/usr/bin/python3","-I","-B",str(WORKER),"--verify-only"],check=True,timeout=120,cwd="/",capture_output=True)
        if args==["generation-proof"]:
            from tools.owner_objective_anchor_successor import generation_proof
            print(json.dumps(generation_proof(pins),sort_keys=True))
        return
    need(not args and state_is_own_executor(p),"FIXED_SERVICE")
    with exclusive(p):
        # Recover a retained transaction before starting a new child.
        outcome=handle_handoff(p,pins)
        forward_after_handoff(p,pins,outcome)
        pins,p=verify_anchor()
        need(not RECOVERY_ONLY,"RECOVERY_MUST_FINISH_BEFORE_NEW_WORK")
        subprocess.run(["/usr/bin/python3","-I","-B",str(WORKER)],check=True,timeout=3500,cwd="/")
        outcome=handle_handoff(p,pins)
        forward_after_handoff(p,pins,outcome)


if __name__=="__main__":
    main()
