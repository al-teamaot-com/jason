"""Real signed proof, retained files and SQLite barrier; private external ports."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import base64
import json
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from kernel import signed_owner_release as signing
from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_journal_admission as journal
from test_owner_objective_initial_anchor import initial_args, v1_enrollment_fixture
from test_owner_objective_journal_admission import PrivateJournal, rollover_private


@pytest.fixture
def initial_host(tmp_path, monkeypatch):
    if os.geteuid() != 0:
        pytest.skip("private Root custody/UID1000 receipt case runs in the isolated UID0 gate")
    root = tmp_path / "private-system"
    root.mkdir(mode=0o700)
    original = Path(__file__).resolve().parents[2]
    def mapped(value):
        if isinstance(value, Path) and value.is_absolute(): return root / str(value).lstrip("/")
        if isinstance(value, dict): return {mapped(key): mapped(item) for key, item in value.items()}
        if isinstance(value, tuple): return tuple(mapped(item) for item in value)
        return value
    for name, value in list(vars(p).items()):
        replacement = mapped(value)
        if replacement != value: monkeypatch.setattr(p, name, replacement)
    for name in ("INITIAL_OWNER_LIB", "INITIAL_OWNER_KEY", "INITIAL_FREEZE"):
        monkeypatch.setattr(install, name, mapped(getattr(install, name)))
    def root_dir(path):
        assert path == root or root in path.parents
        for value in (path, *path.parents):
            if value == root.parent: break
            meta = value.lstat()
            assert stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0 and not meta.st_mode & 0o022
    monkeypatch.setattr(install, "root_dir", root_dir)
    def put(path, raw, mode=0o400, uid=0):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        path.write_bytes(raw); path.chmod(mode); os.chown(path, uid, uid)
    args = initial_args()
    for path, raw in args["observed"].items():
        if raw is not None: put(path, raw, p.initial_anchor_targets(args["anchor_source"])[path][1])
    p.LEDGER.mkdir(parents=True, mode=0o700)
    for name in ("requests", "staging"): (p.SPOOL / name).mkdir(parents=True, mode=0o700)
    owner_raw = (original / "config/jason-owner-authorization-profile.json").read_bytes()
    put(p.OWNER_POLICY, owner_raw, 0o444)
    old = p.build_enrollment_plan(**v1_enrollment_fixture())
    policy = next(file.after for file in old.activation_files if file.path == p.APPROVAL_POLICY)
    put(p.APPROVAL_POLICY, policy, 0o600, 1000)
    prior = install.EnrollmentHost(p, old.source_sha, old.reviewed_sha)
    prior.record_enrollment_intent(old, p.OWNER_OID)
    for suffix, status in (("phase1-ready", "maintenance_anchor_ready_verified"),
                           ("phase1-result", "maintenance_anchor_installed_waiting_for_teams_runtime"),
                           ("activation-ready", "maintenance_enrollment_activation_verified")):
        prior.record_enrollment_marker(old, suffix, status)
    prior.record_result(old, "maintenance_enrollment_verified")
    args["evidence"]["enrollment_records"] = {path.name: p.hash_bytes(path.read_bytes())
        for path in p.LEDGER.glob(old.digest + ".*.json")}
    for path in (p.AUTHORITY, p.BINDINGS, p.APPROVAL_DB):
        path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(p.AUTHORITY) as db:
        db.execute("CREATE TABLE identities(identity_id TEXT PRIMARY KEY,payload TEXT)")
        db.execute("CREATE TABLE authority_grants(grant_id TEXT PRIMARY KEY,payload TEXT)")
        for subject, kind in ((p.OWNER, "human"), (p.SERVICE, "service")):
            db.execute("INSERT INTO identities VALUES(?,?)", (subject, json.dumps(dict(identity_id=subject,
                identity_type=kind, organization_id="aot", status="active"))))
        for grant in args["grants"]: db.execute("INSERT INTO authority_grants VALUES(?,?)", (grant["grant_id"], json.dumps(grant)))
    with sqlite3.connect(p.BINDINGS) as db:
        db.execute("CREATE TABLE microsoft_identity_bindings(microsoft_tenant_id TEXT,microsoft_object_id TEXT,jason_identity_id TEXT,client_id TEXT,status TEXT)")
        db.execute("INSERT INTO microsoft_identity_bindings VALUES(?,?,?,?,?)", (p.TENANT,p.OWNER_OID,p.OWNER,None,"active"))
    with sqlite3.connect(p.APPROVAL_DB) as db:
        db.execute("CREATE TABLE universal_plan_progress(approval_id TEXT PRIMARY KEY,state TEXT,progress_json TEXT)")
        db.execute("CREATE TABLE universal_plan_requests(approval_id TEXT PRIMARY KEY,material_json TEXT)")
        db.execute("CREATE TABLE plan_proposals(approval_id TEXT PRIMARY KEY,proposal_json TEXT)")
    private_key = Ed25519PrivateKey.generate()
    public = private_key.public_key()
    key_doc = dict(schema_version="1.0", authorization="authenticated_entra_owner_exact_release",
        organization_id="aot", tenant_id=signing.TID,
        authorized_owner_subjects=[dict(owner_oid=oid,owner_principal=principal)
            for oid,principal in sorted(signing.EXACT_OWNER_OAUTH_SUBJECTS.items())],
        public_key_base64=base64.b64encode(public.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)).decode(),
        public_key_sha256=signing.public_key_sha256(public), standing_authority=False)
    put(install.INITIAL_OWNER_KEY,p.canonical(key_doc),0o444)
    put(install.INITIAL_OWNER_LIB,(original/"implementation/kernel/signed_owner_release.py").read_bytes(),0o644)
    assert sha256(install.INITIAL_OWNER_LIB.read_bytes()).hexdigest() == install.INITIAL_OWNER_LIB_SHA256
    put(install.INITIAL_FREEZE,b"existing-production-freeze\n",0o600)
    args["evidence"]["freeze_sha256"] = p.hash_bytes(install.INITIAL_FREEZE.read_bytes())
    args["evidence"]["unchanged_files"] = {str(path): p.hash_bytes(path.read_bytes()) for path in
        (p.APPROVAL_POLICY,p.OWNER_POLICY,install.INITIAL_OWNER_KEY,install.INITIAL_OWNER_LIB)}
    disk = PrivateJournal(tmp_path / "journal")
    monkeypatch.setattr(journal,"_JournalHost",lambda:disk)
    args["evidence"]["journal_admission"] = journal.inspect_before()
    expected_tc = args["evidence"]["journal_admission"]["producer_before"]["jason-pmv4-ticket-core"]["container_id"]
    old_ticket_owner = disk.ticket_owner
    disk.ticket_owner = lambda:dict(old_ticket_owner(),container_id=expected_tc)
    initial_registry = json.loads(args["observed"][p.REGISTRATION])
    # Keep the complete independently verified per-consumer receipt supplied
    # by initial_args. Do not replace it with a release-id-only fixture: the
    # Root's pure plan and host both require the same signed native binding.
    args["evidence"]["native"].update(
        staged_release="release-"+args["source_sha"][:16],staged_scope="6"*64,
        peers={name:{"image":item["image"],"started_at":item["started_at"],"running":True}
               for name,item in args["evidence"]["consumer_states"].items()})
    states = deepcopy(args["evidence"]["consumer_states"])
    loaded = {name: deepcopy(initial_registry) for name in p.INITIAL_ANCHOR_CONSUMERS}
    units = {p.UNITS[0]:"inactive",p.UNITS[1]:"active"}
    effects = []
    root_records = {}
    now = [datetime(2026,11,30,12,tzinfo=timezone.utc)]
    guard = SimpleNamespace(poll=lambda:None)
    @contextmanager
    def host_lock(self): yield guard
    monkeypatch.setattr(install.Host,"lock",host_lock)
    monkeypatch.setattr(install,"state",lambda unit:units[unit])
    def systemctl(*argv):
        effects.append(("systemctl",*map(str,argv)))
        if argv[0] == "stop": units[argv[1]]="inactive"
        if argv[0] == "start": units[argv[1]]="active"
        if argv[0] == "is-enabled": return b"enabled\n"
        return b""
    monkeypatch.setattr(install,"systemctl",systemctl)
    def container(self,name):
        item=states[name]
        identity={key:value for key,value in item.items() if key!="application_pid"}
        return dict(Id=item["id"],Name="/"+name,State=dict(Running=item["running"],Health={"Status":"healthy"})),identity
    monkeypatch.setattr(install.InitialAnchorHost,"_container",container)
    def run(*argv,**kwargs):
        if argv[0] == "/usr/bin/docker":
            action=argv[1];identity=argv[2] if action=="start" else argv[-1] if action=="stop" else argv[4]
            if action in ("start","stop"):
                name=next(name for name,item in states.items() if item["id"]==identity)
                effects.append((action,name));states[name]["running"] = action=="start"
                if action=="start":
                    states[name]["host_pid"]+=1;states[name]["application_pid"]+=1
                    states[name]["started_at"]=now[0].isoformat()
                    loaded[name]=json.loads(p.REGISTRATION.read_bytes())
                return b""
            assert action=="exec" and argv[-2]==install.INITIAL_NATIVE_HEALTH
            name=argv[-1];reg=loaded[name]
            proof=dict(schema_version="1.0",status="ready",process_id=states[name]["application_pid"],workflow_ready=True,
                       registered_contracts=reg["contracts"])
            current=json.loads(p.REGISTRATION.read_bytes())
            for prefix,value in (("loaded",reg),("current",current)):
                proof.update({prefix+"_"+key:value[key] for key in ("source_sha","policy_digest","requester_identity_id","contracts")})
                proof[prefix+"_approval_policy_digest"]=p.hash_bytes(p.APPROVAL_POLICY.read_bytes())
            body=dict(status="ok",native_approval=proof)
            if name=="jason-mcp-pilot":body.update(service="jason-mcp",mode="read-only",write_tools_enabled=False,write_capabilities=[],mcp_path="/mcp")
            return p.canonical(dict(http_status=200,body=body))
        if argv[-1] == install.INITIAL_SETTLED_NATIVE_PROBE: return p.canonical(root_records)
        if any(code in argv for code in (install.REFRESH_PROBE,install.INITIAL_READONLY_NATIVE_PROBE,install.INITIAL_PROTECTED_NATIVE_PROBE)):
            observed=deepcopy(args["evidence"]["native"])
            for name in states:
                observed["peers"][name]["started_at"]=states[name]["started_at"]
                observed["peers"][name]["running"]=states[name]["running"]
            if install.REFRESH_PROBE in argv or install.INITIAL_READONLY_NATIVE_PROBE in argv:
                observed["retained_plans"]=deepcopy(root_records)
                observed["own_plan_records"]=None
            else:
                observed.pop("retained_plans")
            return p.canonical(observed)
        assert argv[0]=="/usr/bin/python3" and argv[-1]=="--verify-only"
        effects.append(("verify_anchor",));return b"{}"
    monkeypatch.setattr(install,"run",run)
    plan=p.build_initial_anchor_plan(**args)
    def inspect(self):
        observed={file.path:(install.read(file.path,file.uid,file.mode) if file.path.exists() else None) for file in plan.files}
        current=self._completed_enrollment(observed)
        assert current==(args["evidence"]["enrollment_scope"],args["evidence"]["enrollment_records"])
        self._owner(plan);self._settled(args["evidence"]["native"]["retained_plans"])
        return p.build_initial_anchor_plan(**{**args,"observed":observed})
    monkeypatch.setattr(install.InitialAnchorHost,"inspect",inspect)
    monkeypatch.setattr(install.InitialAnchorHost,"gates",lambda self:deepcopy(args["evidence"]["gates"]))
    monkeypatch.setattr(install.InitialAnchorHost,"clock",staticmethod(lambda:now[0]))
    # Keep private retry failures immediate; do not sleep through real service deadlines.
    elapsed = [0]
    def monotonic():
        elapsed[0] += 1000
        return elapsed[0]
    monkeypatch.setattr(install,"time",SimpleNamespace(monotonic=monotonic,sleep=lambda _:None))
    host=install.InitialAnchorHost(p,plan.source_sha,plan.reviewed_sha)
    # Simulate the accepted original pre-Teams policy ONLY in the disposable
    # historical transaction tests. Public Root CLI remains permanently
    # denied for fresh legacy MCP proof even when Root policy is absent.
    monkeypatch.setattr(install.InitialAnchorHost,"apply_initial",
                        install.InitialAnchorHost._historical_pre_teams_initial)
    with host.lock():host.publish_offer(plan)
    def issue(*,approval_id="owner-mcp-"+"a"*32,at=None,owner_oid=signing.OWNER_OID):
        offer=p.initial_anchor_offer(plan)
        signed=signing.issue_exact_owner_release(approval_id=approval_id,release_id=offer["release_id"],
            candidate_sha=offer["candidate_sha"],rollback_sha=offer["rollback_sha"],scope_sha256=plan.digest,
            manifest_sha256=offer["manifest_sha256"],freeze_sha256=offer["freeze_sha256"],verified_tenant_id=p.TENANT,
            verified_owner_oid=owner_oid,verified_principal=signing.EXACT_OWNER_OAUTH_SUBJECTS[owner_oid],
            verified_organization_id="aot",confirmed_decision="approve",at=at or now[0],private_key=private_key)
        envelope={key:value for key,value in offer.items() if key not in ("scope","manifest")}
        envelope.update(offer_sha256=p.hash_bytes(p.canonical(offer)),approved_by=p.OWNER,organization_id="aot",
                        source="authenticated_jason_mcp_owner:"+approval_id,signed_owner_proof=signed)
        put(p.initial_anchor_receipt_path(plan.digest,approval_id),p.canonical(envelope),0o600,1000)
        return approval_id,envelope
    return SimpleNamespace(host=host,plan=plan,issue=issue,args=args,put=put,effects=effects,states=states,loaded=loaded,
        units=units,now=now,disk=disk,root_records=root_records,guard=guard,private_key=private_key)


def test_signed_initial_transaction_preserves_enrollment_and_restores_admission(initial_host):
    case=initial_host;aid,envelope=case.issue()
    before={name:(p.LEDGER/name).read_bytes() for name in case.plan.evidence["enrollment_records"]}
    assert case.host.apply_initial(case.plan,aid)=="initial_anchor_admission_verified"
    assert all(file.path.read_bytes()==file.after for file in case.plan.files)
    assert {name:(p.LEDGER/name).read_bytes() for name in before}==before
    assert not p.INITIAL_ANCHOR_OFFER.exists()
    assert case.disk.saved["phase"]=="resumed" and "owner_release_claim" in case.disk.saved
    assert "teams_claim" not in case.disk.saved
    assert case.units[p.UNITS[1]]=="active"
    consumed=json.loads(case.host._consumed(aid).read_bytes())
    assert consumed["issuer_receipt"]==envelope
    assert json.loads(p.CONFIG.read_bytes())["production_release_contract_version"]=="2.0.0"
    observed = {path: path.read_bytes() for path in p.REFRESH_TARGETS}
    assert install.RefreshHost(p,case.plan.source_sha,case.plan.reviewed_sha).predecessor(observed) == case.plan.digest
    consumed_path = case.host._consumed(aid)
    original_consumed = consumed_path.read_bytes()
    changed = json.loads(original_consumed); changed["signed_owner_proof"]["signature_base64url"] = "A"*86
    consumed_path.write_bytes(p.canonical(changed))
    with pytest.raises(PermissionError,match="INITIAL_PREDECESSOR_ORIGINAL_CONSUMPTION"):
        install.RefreshHost(p,case.plan.source_sha,case.plan.reviewed_sha).predecessor(observed)
    consumed_path.write_bytes(original_consumed)


@pytest.mark.parametrize("fault",["admin","expired","signature","manifest","issuer_action","scoped_owner","disabled_owner"])
def test_unacceptable_owner_evidence_has_no_consumption_or_transaction_effect(initial_host,fault):
    case=initial_host
    aid,envelope=case.issue(owner_oid=signing.ADMIN_OWNER_OID if fault=="admin" else signing.OWNER_OID,
                            at=case.now[0]-timedelta(minutes=16) if fault=="expired" else None)
    if fault=="signature":envelope["signed_owner_proof"]["signature_base64url"]="A"*86
    if fault=="manifest":envelope["manifest_sha256"]="0"*64
    if fault=="issuer_action":envelope["action_id"]="UNRELATED-RELEASE"
    if fault in ("signature","manifest","issuer_action"):
        case.put(p.initial_anchor_receipt_path(case.plan.digest,aid),p.canonical(envelope),0o600,1000)
    if fault=="scoped_owner":
        with sqlite3.connect(p.BINDINGS) as db:db.execute("UPDATE microsoft_identity_bindings SET client_id='scope'")
    if fault=="disabled_owner":
        with sqlite3.connect(p.AUTHORITY) as db:
            db.execute("UPDATE identities SET payload=? WHERE identity_id=?",(json.dumps(dict(identity_id=p.OWNER,identity_type="human",organization_id="aot",status="inactive")),p.OWNER))
    effects=list(case.effects)
    with pytest.raises(PermissionError):case.host.apply_initial(case.plan,aid)
    assert case.effects==effects and not case.host._consumed(aid).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None)==file.before for file in case.plan.files)


@pytest.mark.parametrize("boundary",["consume","file","ready_before","ready_after","result_after"])
def test_original_signed_transaction_recovers_after_interruption_and_expiry(initial_host,monkeypatch,boundary):
    case=initial_host;aid,_=case.issue()
    original=install.write_root
    fired=[False]
    target=next(file.path for file in case.plan.files if file.before is None and p.ANCHOR in file.path.parents)
    def fail(path,before,after,mode):
        match=(boundary=="consume" and path==case.host._consumed(aid) or boundary=="file" and path==target
            or boundary.startswith("ready") and path==case.host._path(case.plan,"initial-ready")
            or boundary=="result_after" and path==case.host._path(case.plan,"result"))
        if match and not fired[0] and boundary=="ready_before":
            fired[0]=True;raise RuntimeError("lost before ready")
        original(path,before,after,mode)
        if match and not fired[0]:fired[0]=True;raise RuntimeError("lost after durable boundary")
    monkeypatch.setattr(install,"write_root",fail)
    with pytest.raises(RuntimeError):case.host.apply_initial(case.plan,aid)
    assert fired[0]
    case.now[0]+=timedelta(hours=1)
    if boundary == "ready_after":
        # A stopped consumer would load any changed registration on restart.
        case.states["jason-mcp-pilot"]["running"] = False
        original_registration = p.REGISTRATION.read_bytes()
        case.put(p.REGISTRATION, original_registration + b" ", 0o444)
        effects, history = list(case.effects), deepcopy(case.disk.saved)
        with pytest.raises(PermissionError, match="INITIAL_FILE_READBACK"):
            install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha).recover_initial(aid)
        assert case.effects == effects and case.disk.saved == history
        assert not case.states["jason-mcp-pilot"]["running"]
        assert not case.host._path(case.plan, "result").exists()
        case.put(p.REGISTRATION, original_registration, 0o444)
    recovered=install.InitialAnchorHost(p,case.plan.source_sha,case.plan.reviewed_sha)
    expected="initial_anchor_admission_verified" if boundary in ("ready_after","result_after") else "initial_anchor_admission_rollback_verified"
    assert recovered.recover_initial(aid)==expected
    assert all((file.path.read_bytes() if file.path.exists() else None)==(file.after if expected.endswith("admission_verified") else file.before)
               for file in case.plan.files)
    assert case.disk.saved["phase"]=="resumed" and not p.INITIAL_ANCHOR_OFFER.exists()


@pytest.mark.parametrize("later_stop",["jason-runtime","jason-mcp-pilot","listener"])
def test_completed_success_cannot_restart_later_stopped_process_or_listener(initial_host,later_stop):
    case=initial_host;aid,_=case.issue();case.host.apply_initial(case.plan,aid)
    if later_stop=="listener":case.units[p.UNITS[1]]="inactive"
    else:case.states[later_stop]["running"]=False
    case.now[0]+=timedelta(hours=1);effects=list(case.effects);history=deepcopy(case.disk.saved)
    with pytest.raises(PermissionError,match="INITIAL_TERMINAL_CURRENT_STATE_DRIFT"):
        install.InitialAnchorHost(p,case.plan.source_sha,case.plan.reviewed_sha).recover_initial(aid)
    assert case.effects==effects and case.disk.saved==history


def test_unrelated_pending_business_approval_does_not_block_native_review(initial_host):
    case = initial_host
    with sqlite3.connect(p.APPROVAL_DB) as db:
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)", ("ordinary-pending", json.dumps(
            {"requests":[{"capability_name":"service.ticket.note.create","arguments":{"ticket_id":"private"}}]})))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)", ("ordinary-pending","awaiting_owner_approval","{}"))
    assert case.host.inspect() == case.plan


def test_old_native_approval_without_verified_root_counterpart_denies_before_consumption(initial_host):
    case = initial_host
    aid, _ = case.issue()
    with sqlite3.connect(p.APPROVAL_DB) as db:
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)", ("old-native-pending", json.dumps(
            {"requests":[{"capability_name":p.CAPABILITIES["coordinated-release"],"arguments":{}}]})))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)", ("old-native-pending","indeterminate","{}"))
    effects = list(case.effects)
    with pytest.raises(PermissionError,match="INITIAL_NATIVE_ROOT_COUNTERPART_REQUIRED"):
        case.host.apply_initial(case.plan,aid)
    assert case.effects == effects and not case.host._consumed(aid).exists()


def test_late_old_native_request_restores_old_consumers_and_preserves_request(initial_host,monkeypatch):
    case = initial_host
    aid, _ = case.issue()
    original = case.host.pause
    request = p.SPOOL / "requests" / "original-native-request.json"
    def pause(plan, *, forward):
        original(plan,forward=forward)
        if forward:
            request.write_bytes(b'{"retained_original_native_request":true}')
            request.chmod(0o600)
    monkeypatch.setattr(case.host,"pause",pause)
    with pytest.raises(PermissionError,match="INITIAL_NATIVE_QUEUE_BUSY"):
        case.host.apply_initial(case.plan,aid)
    assert request.read_bytes() == b'{"retained_original_native_request":true}'
    assert all((file.path.read_bytes() if file.path.exists() else None)==file.before for file in case.plan.files)
    assert all(item["running"] for item in case.states.values())
    assert case.units[p.UNITS[1]] == "active" and case.disk.saved["phase"] == "resumed"
    assert json.loads(case.host._path(case.plan,"result").read_bytes())["status"] == "initial_anchor_admission_rollback_verified"


def test_independent_verifier_pin_drift_denies_before_consumption(initial_host):
    case = initial_host
    aid, _ = case.issue()
    install.INITIAL_OWNER_LIB.write_bytes(install.INITIAL_OWNER_LIB.read_bytes()+b"\n# different verifier\n")
    effects = list(case.effects)
    with pytest.raises(PermissionError,match="INITIAL_OWNER_VERIFIER_PIN"):
        case.host.apply_initial(case.plan,aid)
    assert case.effects == effects and not case.host._consumed(aid).exists()


def test_loaded_contract_order_must_match_authoritative_registration(initial_host):
    case = initial_host
    expected = json.loads(p.REGISTRATION.read_bytes())
    assert len(expected["contracts"]) > 1
    case.loaded["jason-runtime"]["contracts"] = list(reversed(expected["contracts"]))
    with pytest.raises(PermissionError,match="INITIAL_LOADED_NATIVE_REGISTRATION"):
        case.host._health("jason-runtime",expected,healthy=True)


def test_expiry_before_forward_start_restores_old_source_without_starting_new_contracts(initial_host,monkeypatch):
    case=initial_host
    aid,_=case.issue()
    original_verify=case.host.verify_files
    original_run=install.run
    starts=[]
    advanced=[False]
    before_contracts=json.loads(next(file.before for file in case.plan.files if file.path==p.REGISTRATION))["contracts"]
    def verify(plan,*,after):
        original_verify(plan,after=after)
        if after and not advanced[0]:
            advanced[0]=True
            case.now[0]+=timedelta(minutes=16)
    def run(*args,**kwargs):
        if args[:2]==("/usr/bin/docker","start"):
            starts.append(json.loads(p.REGISTRATION.read_bytes())["contracts"])
        return original_run(*args,**kwargs)
    monkeypatch.setattr(case.host,"verify_files",verify)
    monkeypatch.setattr(install,"run",run)
    with pytest.raises(PermissionError,match="OWNER_RELEASE_EXPIRED_OR_FUTURE"):
        case.host.apply_initial(case.plan,aid)
    assert advanced[0] and len(starts)==2 and all(contracts==before_contracts for contracts in starts)
    assert all((file.path.read_bytes() if file.path.exists() else None)==file.before for file in case.plan.files)
    assert all(item["running"] for item in case.states.values())
    assert case.units[p.UNITS[1]]=="active" and case.disk.saved["phase"]=="resumed"
    assert json.loads(case.host._path(case.plan,"result").read_bytes())["status"]=="initial_anchor_admission_rollback_verified"


def test_forward_start_rechecks_expiry_after_container_inspection(initial_host,monkeypatch):
    case=initial_host
    aid,envelope=case.issue()
    row=p.initial_anchor_intent(case.plan,issuer_receipt=envelope,accepted_at=case.now[0].isoformat())
    first=p.INITIAL_ANCHOR_CONSUMERS[0]
    case.states[first]["running"]=False
    original=case.host._consumer_exact
    def inspect(plan,name):
        result=original(plan,name)
        if name==first:
            case.now[0]+=timedelta(minutes=16)
        return result
    monkeypatch.setattr(case.host,"_consumer_exact",inspect)
    with case.host.lock():
        case.host._record(case.host._consumed(aid),row)
        case.host._record(case.host._path(case.plan,"intent"),row)
        case.host._initial_row=row
        effects=list(case.effects)
        with pytest.raises(PermissionError,match="OWNER_RELEASE_EXPIRED_OR_FUTURE"):
            case.host.start_consumers(case.plan,forward=True)
        assert case.effects==effects and case.states[first]["running"] is False
        assert all((file.path.read_bytes() if file.path.exists() else None)==file.before for file in case.plan.files)


@pytest.mark.parametrize("modified", [False, True])
def test_corrected_recovery_restores_only_unmodified_admission(initial_host, monkeypatch, modified):
    case = initial_host
    approval_id, _ = case.issue()

    def interrupted(plan):
        case.host.pause_refresh()
        case.host._journal(plan).arm_and_drain()
        raise RuntimeError("interrupted before installing Root files")

    with monkeypatch.context() as patch:
        patch.setattr(case.host, "_apply_retained_initial", interrupted)
        with pytest.raises(RuntimeError, match="interrupted before installing"):
            case.host.apply_initial(case.plan, approval_id)

    recovered = install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    case.now[0] += timedelta(hours=1)
    assert case.disk.saved["phase"] == "drained"
    if modified:
        target = next(file for file in case.plan.files if file.before is None)
        case.put(target.path, target.after, target.mode, target.uid)
        with pytest.raises(PermissionError, match="INITIAL_(UNMODIFIED_DIRECTORIES|FILE_READBACK)"):
            recovered.recover_initial(approval_id, unchanged_only=True)
        assert case.disk.saved["phase"] == "drained"
        assert case.units[p.UNITS[1]] == "inactive"
        return

    case.effects.clear()
    assert recovered.recover_initial(approval_id, unchanged_only=True) == (
        "initial_anchor_admission_rollback_verified")
    assert case.disk.saved["phase"] == "resumed"
    assert case.units[p.UNITS[1]] == "active"
    assert not any(effect[0] in {"stop", "start"} for effect in case.effects)


def test_corrected_recovery_finishes_after_journal_already_restored(initial_host, monkeypatch):
    case = initial_host
    approval_id, _ = case.issue()

    def interrupted(plan):
        case.host.pause_refresh()
        journal = case.host._journal(plan)
        journal.arm_and_drain()
        journal.resume()
        raise RuntimeError("rollback interrupted after restoring the journal")

    with monkeypatch.context() as patch:
        patch.setattr(case.host, "_apply_retained_initial", interrupted)
        with pytest.raises(RuntimeError, match="after restoring the journal"):
            case.host.apply_initial(case.plan, approval_id)

    assert case.disk.saved["phase"] == "resumed"
    assert case.units[p.UNITS[1]] == "inactive"
    case.effects.clear()
    recovered = install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    assert recovered.recover_initial(approval_id, unchanged_only=True) == (
        "initial_anchor_admission_rollback_verified")
    assert case.units[p.UNITS[1]] == "active"
    assert case.disk.saved["phase"] == "resumed"
    assert not any(effect[0] in {"stop", "start"} for effect in case.effects)

    effects = list(case.effects)
    assert recovered.recover_initial(approval_id, unchanged_only=True) == (
        "initial_anchor_admission_rollback_verified")
    assert case.effects[len(effects):] == [("verify_anchor",)]

def test_corrected_recovery_finishes_after_verified_journal_rollover(initial_host, monkeypatch):
    case = initial_host
    approval_id, _ = case.issue()

    def interrupted(plan):
        case.host.pause_refresh()
        retained = case.host._journal(plan)
        retained.arm_and_drain()
        retained.resume()
        raise RuntimeError("rollback interrupted after restoring the journal")

    with monkeypatch.context() as patch:
        patch.setattr(case.host, "_apply_retained_initial", interrupted)
        with pytest.raises(RuntimeError, match="after restoring the journal"):
            case.host.apply_initial(case.plan, approval_id)
    assert case.disk.saved["phase"] == "resumed"
    assert case.units[p.UNITS[1]] == "inactive"
    rollover_private(case.disk)
    retained = deepcopy(case.disk.saved)
    journal_effects = list(case.disk.events)
    case.effects.clear()
    recovered = install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    assert recovered.recover_initial(approval_id, unchanged_only=True) == "initial_anchor_admission_rollback_verified"
    assert case.units[p.UNITS[1]] == "active"
    assert case.disk.saved == retained and case.disk.events == journal_effects
    assert not any(effect[0] in {"stop", "start"} for effect in case.effects)
    effects = list(case.effects)
    assert recovered.recover_initial(approval_id, unchanged_only=True) == "initial_anchor_admission_rollback_verified"
    assert case.effects[len(effects):] == [("verify_anchor",)]
    assert case.disk.saved == retained and case.disk.events == journal_effects


def test_original_recovery_closes_restored_rollback_without_another_pause(initial_host, monkeypatch):
    case = initial_host
    approval_id, _ = case.issue()
    original_verify = case.host.verify_files

    def reject_forward(plan, *, after):
        if after:
            raise PermissionError("forward verifier failed")
        return original_verify(plan, after=after)

    def stale_gate(*args, **kwargs):
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_PRODUCTION_GATE")

    with monkeypatch.context() as patch:
        patch.setattr(case.host, "verify_files", reject_forward)
        patch.setattr(case.host, "verify_native", stale_gate)
        with pytest.raises(PermissionError, match="PRODUCTION_GATE"):
            case.host.apply_initial(case.plan, approval_id)

    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in case.plan.files)
    assert all(item["running"] for item in case.states.values())
    assert case.disk.saved["phase"] == "resumed"
    assert case.units[p.UNITS[1]] == "inactive"
    assert not case.host._path(case.plan, "result").exists()
    retained = deepcopy(case.disk.saved)
    journal_effects = list(case.disk.events)
    case.effects.clear()
    recovered = install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    with monkeypatch.context() as patch:
        patch.setattr(recovered, "verify_native", stale_gate)
        with pytest.raises(PermissionError, match="PRODUCTION_GATE"):
            recovered.recover_initial(approval_id)
    assert case.disk.saved == retained and case.disk.events == journal_effects
    assert not any(effect[0] in {"stop", "start", "systemctl"} for effect in case.effects)
    assert not recovered._path(case.plan, "result").exists()
    case.effects.clear()
    assert recovered.recover_initial(approval_id) == "initial_anchor_admission_rollback_verified"
    assert case.units[p.UNITS[1]] == "active"
    assert case.disk.saved == retained and case.disk.events == journal_effects
    assert not any(effect[0] in {"stop", "start"} for effect in case.effects)


def test_historical_mcp_signed_intent_rebuilds_under_successor_generation(initial_host, monkeypatch):
    case = initial_host
    _, envelope = case.issue()
    row = p.initial_anchor_intent(case.plan, issuer_receipt=envelope,
                                  accepted_at=case.now[0].isoformat())
    original = p.ANCHOR
    generation = p.INITIAL_ANCHOR_GENERATIONS / ("a" * 40 + "-" + "b" * 24)
    monkeypatch.setattr(p, "_ACTIVE_ANCHOR", generation)
    rebuilt, reference = p.restore_initial_anchor_intent(row)
    assert rebuilt == case.plan and reference == row["reference"]
    assert p.ANCHOR == original and p.active_anchor() == generation
    case.host._verify_proof(rebuilt, row["signed_owner_proof"],
                            at=datetime.fromisoformat(row["accepted_at"]), consumed_ids=())
    altered = deepcopy(row)
    image = next(image for image in altered["images"]
                 if original in Path(image["path"]).parents)
    image["path"] = str(generation / Path(image["path"]).relative_to(original))
    with pytest.raises(PermissionError):
        p.restore_initial_anchor_intent(altered)


def test_signed_initial_predecessor_reconciles_only_pinned_policy_transition(initial_host, monkeypatch):
    case = initial_host
    aid, _ = case.issue()
    assert case.host.apply_initial(case.plan, aid) == "initial_anchor_admission_verified"
    observed = {path: path.read_bytes() for path in p.REFRESH_TARGETS}
    prior = p.hash_bytes(p.APPROVAL_POLICY.read_bytes())
    new_policy = b"independently authenticated subsequent policy"
    current = p.hash_bytes(new_policy)
    before, after = {"policy": prior}, {"policy": current}
    for path, key in ((p.CONFIG, "native_config"), (p.REGISTRATION, "native_registration")):
        before[key] = p.hash_bytes(observed[path])
        assert observed[path].count(prior.encode()) == 1
        observed[path] = observed[path].replace(prior.encode(), current.encode())
        after[key] = p.hash_bytes(observed[path])
    case.put(p.APPROVAL_POLICY, new_policy, 0o600, 1000)
    receipt = p.LEDGER / "release-test-administrator-led.json"
    body = dict(schema_version="1.0", kind="administrator-led", release_id="release-test",
                owner_entra_id=p.OWNER_OID, owner_decision_channel="Microsoft Teams",
                native_eligibility_not_claimed=True, native_approval_registration_verified=True,
                status="deployed_pending_provider_write_canary",
                original_policy_hashes=before, replacement_policy_hashes=after)
    raw = p.canonical(body)
    case.put(receipt, raw, 0o600)
    monkeypatch.setattr(install, "INITIAL_POLICY_AUDIT", receipt)
    monkeypatch.setattr(install, "INITIAL_POLICY_AUDIT_SHA256", p.hash_bytes(raw))
    monkeypatch.setattr(install, "INITIAL_POLICY_PREDECESSOR", case.plan.digest)
    host = install.RefreshHost(p, case.plan.source_sha, case.plan.reviewed_sha)
    assert host.predecessor(observed) == case.plan.digest
    assert host._verified_initial_policy_lineage_hashes == {str(receipt): p.hash_bytes(raw)}
    foreign = dict(observed)
    other = next(path for path in observed if path not in (p.CONFIG, p.REGISTRATION))
    foreign[other] += b"unexpected change"
    with pytest.raises(PermissionError, match="INITIAL_POLICY_EXACT_PREDECESSOR"):
        host.predecessor(foreign)
    case.put(receipt, raw + b" ", 0o600)
    with pytest.raises(PermissionError, match="ADMIN_AUDIT_PIN"):
        host.predecessor(observed)
    case.put(receipt, raw, 0o600)
    case.put(p.APPROVAL_POLICY, b"wrong current policy", 0o600, 1000)
    with pytest.raises(PermissionError, match="ADMIN_POLICY_AFTER"):
        host.predecessor(observed)
    case.put(p.APPROVAL_POLICY, new_policy, 0o600, 1000)
    consumed = case.host._consumed(aid)
    consumed.write_bytes(consumed.read_bytes() + b" ")
    with pytest.raises(PermissionError, match="INITIAL_PREDECESSOR_ORIGINAL_CONSUMPTION"):
        host.predecessor(observed)
