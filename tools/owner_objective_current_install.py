#!/usr/bin/env python3
"""Reviewed, one-use bootstrap of current-mode native release approval.

Run only from a Root-sealed exact protected-source bundle. Inspection is
read-only. Apply requires an independently authenticated Entra Owner and the
exact displayed activation digest. A retained intent permits rollback only.
Never deploy a container or issue an approval for a production release here.
"""
from __future__ import annotations
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import select
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

BUNDLE = Path(__file__).resolve().parents[1]
REPO = Path("/var/lib/jason-scoped-backport/coordinated/source.git")
NATIVE = Path("/usr/local/lib/jason/scoped-backport")
AL = ("/usr/sbin/runuser","-u","al","--")
SAFE_GIT = {"PATH":"/usr/bin:/bin","GIT_CONFIG_NOSYSTEM":"1",
            "GIT_CONFIG_GLOBAL":"/dev/null","GIT_NO_REPLACE_OBJECTS":"1","GIT_TERMINAL_PROMPT":"0"}
BOOTSTRAP_FILES = (
    "tools/owner_objective_current_install.py",
    "tools/owner_objective_current_install_plan.py",
    "tools/owner_objective_current_scope.py",
    "tools/owner_objective_ci.py",
    "tools/manual_release_scope.py",
    "tools/pmv4_e_ci_refresh.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
    "tools/release_breaker_recovery_manager.py",
    "tools/owner_objective_manual_revalidation.py",
    "tools/owner_objective_enrollment_rebind.py",
)
KEYS = Path("/var/lib/jason/openclaw/trusted-keys/registry.json")
TOKEN = Path("/var/lib/jason/openclaw/teams-proactive-token")
TRIGGERS = ("jason-scoped-backport-requests.path","jason-scoped-backport-recovery.timer")
WORKERS = ("jason-scoped-backport-requests.service","jason-scoped-backport-recovery.service")
KEY_PROBE = """const fs=require('node:fs'),c=require('node:crypto');
const p=c.createPublicKey(fs.readFileSync(process.env.JASON_INGRESS_PRIVATE_KEY_PATH||'/run/jason/ingress.pem'));
console.log(JSON.stringify({key_id:process.env.JASON_INGRESS_KEY_ID||'openclaw-gateway-2',
pem:p.export({type:'spki',format:'pem'}),fingerprint:c.createHash('sha256').update(p.export({type:'spki',format:'der'})).digest('hex')}));"""
# The existing canonical identity repository executes under its existing local
# service UID. No copy of its database, raw replacement or Owner credential.
GRANTS_CODE = """import json,sys
from kernel.identity_authority import SQLiteIdentityAuthorityStore,SQLiteAuthorityGrantRepository,AuthorityGrant,PermissionMode
from dataclasses import asdict
store=SQLiteIdentityAuthorityStore(sys.argv[1])
repo=SQLiteAuthorityGrantRepository(store)
operation,rows=sys.argv[2],json.loads(sys.argv[3])
for row in rows:
    prior=repo.get(row['grant_id'])
    if operation=='install':
        assert prior is None,'grant already exists'
    elif prior is not None:
        p=asdict(prior);p['permission']=p['permission'].value
        assert p==row or p==dict(row,status='revoked'),'foreign grant'
for row in rows:
    if operation=='install':
        repo.put(AuthorityGrant(**dict(row,permission=PermissionMode(row['permission']))))
    else:
        prior=repo.get(row['grant_id'])
        if prior is not None and prior.status=='active':repo.revoke(row['grant_id'])
"""
# This local UID1000 helper has a fixed target path supplied only by the
# compiled activation plan. It cannot write a Root-owned directory.
USER_FILE_CODE = """import os,sys,stat,base64,tempfile
from pathlib import Path
p=Path(sys.argv[1]);before=base64.b64decode(sys.argv[2]);after=base64.b64decode(sys.argv[3])
assert p==Path('/var/lib/jason/authority/universal-approval-policy.json')
f=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
with os.fdopen(f,'rb') as stream:
    m=os.fstat(stream.fileno())
    assert m.st_uid==m.st_gid==1000 and m.st_nlink==1 and stat.S_IMODE(m.st_mode)==0o600 and stat.S_ISREG(m.st_mode)
    assert stream.read(1000001)==before
fd,tmp=tempfile.mkstemp(prefix='.native-approval-policy-',dir=p.parent)
try:
    with os.fdopen(fd,'wb') as out:
        os.fchmod(out.fileno(),0o600);out.write(after);out.flush();os.fsync(out.fileno())
    os.replace(tmp,p)
    d=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(d)
    finally:os.close(d)
finally:
    if os.path.lexists(tmp):os.unlink(tmp)
"""
NATIVE_PROBE = """import sys,json
sys.path.insert(0,'/usr/local/lib/jason/scoped-backport')
from tools import scoped_backport_coordinated_host as l
from tools import scoped_backport_coordinated_root as d
host,m,p=d.load_installed()
j=l.root_json(host._journal_path(m))
assert j['outcome']=='production_components_verified'
assert j['manifest_sha256']==l.digest(m) and j['scope_sha256']==m['scope_sha256']
readback=l.readback.verify_live();assert readback is not None
assert readback['release_id']==m['release_id']
names=sorted(set(l.co.TARGET_ORDER)|set(l.co.ALWAYS_PROTECTED))
peers={n:l.peer_snapshot(l.required_container(n),n) for n in names}
assert all(row['running'] and not row['oom'] for n,row in peers.items() if n!='jason-pmv4-shadow-gateway')
print(json.dumps({'release_id':m['release_id'],'release_policy_sha256':m['release_policy_sha256'],'readback':readback,'peers':peers},sort_keys=True))"""
LOCK_PORT = """import sys
sys.path.insert(0,'/usr/local/lib/jason/scoped-backport')
from tools.pmv4_host_release_guard import IndependentHostGuard
with IndependentHostGuard().host_release_transaction():
    print('LOCKED',flush=True)
    if sys.stdin.readline()!='RELEASE\\n':raise SystemExit(1)
"""


def need(ok, code):
    if not ok:
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_" + code)


def run(*argv, timeout=120, env=None, input=None):
    p=subprocess.run(list(map(str,argv)),cwd="/",input=input,capture_output=True,timeout=timeout,env=env)
    need(p.returncode==0,"COMMAND_"+Path(str(argv[0])).name)
    return p.stdout


def git(*args):
    return run("/usr/bin/git","-C",REPO,"-c","core.hooksPath=/dev/null",*args,
               timeout=60,env=SAFE_GIT)


def root_dir(path):
    for p in (path,*path.parents):
        m=p.lstat()
        need(stat.S_ISDIR(m.st_mode) and m.st_uid==m.st_gid==0
             and not m.st_mode&0o022 and not p.is_symlink(),"ROOT_DIRECTORY")


def read(path, uid, mode, maximum=1_000_000, empty=False, *, fixed_read=False):
    path=Path(path)
    if uid==0 and not fixed_read:root_dir(path.parent)
    need(path.is_absolute() and path.resolve(strict=True)==path,"READ_PATH")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        m=os.fstat(stream.fileno());link=path.lstat()
        need(stat.S_ISREG(m.st_mode) and m.st_uid==m.st_gid==uid and m.st_nlink==1
             and (m.st_dev,m.st_ino)==(link.st_dev,link.st_ino)
             and stat.S_IMODE(m.st_mode)==mode
             and (0 if empty else 1)<=m.st_size<=maximum,"FILE_IDENTITY")
        raw=stream.read(maximum+1)
    need(len(raw)==m.st_size,"FILE_CHANGED")
    return raw


def sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def write_root(path, before, after, mode):
    root_dir(path.parent)
    if before is None:need(not os.path.lexists(path),"NEW_FILE_PRESENT")
    else:need(read(path,0,mode)==before,"BEFORE_IMAGE_CHANGED")
    fd,tmp=tempfile.mkstemp(prefix=".native-objective-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            os.fchmod(out.fileno(),mode);out.write(after);out.flush();os.fsync(out.fileno())
        if before is None:os.link(tmp,path,follow_symlinks=False);os.unlink(tmp)
        else:os.replace(tmp,path)
        sync(path.parent)
        need(read(path,0,mode,maximum=16_000_000)==after,"FILE_READBACK")
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)


def verify_refresh_review(candidate, plan):
    """Use the canonical protected-history policy for the exact root closure.

    A subsequent protected-control or candidate-file change is a real review
    conflict, not authorization to ignore newer Main. Unrelated merges alone
    do not substitute a new candidate or invalidate an unchanged decision.
    This function does not authenticate a human or authorize an installation.
    """
    from tools.manual_release_scope import verify_pinned_candidate_against_main
    root_dir(REPO)
    need(git("remote","get-url","origin").strip()==b"https://github.com/al-teamaot-com/jason.git","ORIGIN")
    remote=git("ls-remote","origin","refs/heads/main").decode().split()
    need(len(remote)==2 and remote[1]=="refs/heads/main"
         and re.fullmatch(r"[0-9a-f]{40}",remote[0]),"REFRESH_PROTECTED_MAIN")
    old=json.loads(read(plan.CONFIG,0,0o600))["source_sha"]
    need(re.fullmatch(r"[0-9a-f]{40}",old) is not None,"REFRESH_INSTALLED_SOURCE")
    if remote[0]!=candidate:
        # Refresh only the existing trusted object cache, not any ref or
        # deployed source. The existing sanitized Root Git port is mandatory.
        git("fetch","--no-tags","--no-write-fetch-head","origin",remote[0])
    def root_read_git(argv, cwd=None):
        need(cwd==REPO and argv[0]=="git","REFRESH_GIT_PORT")
        raw=git(*argv[1:])
        need(len(raw)<=6_000_000,"REFRESH_GIT_EVIDENCE_BOUND")
        return raw.decode()
    extra=tuple(sorted(set(BOOTSTRAP_FILES)|set(plan.SOURCE_FILES)|set(plan.ANCHOR_FILES)|{
        "AGENTS.md","docs/engineering/JASON_ENGINEERING_STANDARDS.md",
        "docs/engineering/Owner-Objective-Approval-Policy-v1.md"}))
    verify_pinned_candidate_against_main(REPO,old,candidate,current_main=remote[0],
        read_command=root_read_git,additional_protected_paths=extra)
    need(git("ls-remote","origin","refs/heads/main").decode().split()==remote,
         "REFRESH_PROTECTED_MAIN_MOVED_DURING_REVIEW")


def verify_bundle(candidate, reviewed, *, recovery_scope=None, refresh_review=False):
    need(os.geteuid()==0 and sys.flags.isolated and sys.dont_write_bytecode,
         "ISOLATED_ROOT_REQUIRED")
    root_dir(BUNDLE);root_dir(REPO)
    need(all(re.fullmatch(r"[0-9a-f]{40}",v) for v in (candidate,reviewed)),"SOURCE")
    need(git("remote","get-url","origin").strip()==b"https://github.com/al-teamaot-com/jason.git","ORIGIN")
    need(git("rev-parse",candidate+"^{tree}")==git("rev-parse",reviewed+"^{tree}"),"REVIEWED_TREE")
    need({str(p.relative_to(BUNDLE)) for p in BUNDLE.rglob("*") if not p.is_dir()}
         ==set(BOOTSTRAP_FILES),"BOOTSTRAP_CLOSURE")
    for name in BOOTSTRAP_FILES:
        need(read(BUNDLE/name,0,0o444)==git("show",candidate+":"+name),"BOOTSTRAP_SOURCE")
    if recovery_scope is not None:
        # Recovery uses the original verified Root intent, not fresh online
        # approval authority. A newer main or GitHub outage must not prevent
        # restoration of exact original bytes.
        need(re.fullmatch(r"[0-9a-f]{64}",recovery_scope),"RECOVERY_SCOPE")
        ledger=Path("/etc/jason-owner-release/native-objective-current-install-ledger")
        row=json.loads(read(ledger/(recovery_scope+".intent.json"),0,0o400,maximum=16_000_000))
        scope=row["scope"]
        need(row["scope_sha256"]==recovery_scope
             and sha256(json.dumps(scope,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()==recovery_scope
             and scope["source_sha"]==candidate and scope["reviewed_sha"]==reviewed
             and row["owner_oid"]=="bee80bdc-ffb0-4c50-b453-c09d4d411f5f","RECOVERY_AUTHORITY")
        sys.path.insert(0,str(BUNDLE))
        from tools import owner_objective_current_install_plan as plan
        return plan
    sys.path.insert(0,str(BUNDLE))
    from tools import owner_objective_current_install_plan as plan
    if refresh_review:
        verify_refresh_review(candidate,plan)
    else:
        remote=git("ls-remote","origin","refs/heads/main").decode().split()
        need(remote==[candidate,"refs/heads/main"],"PROTECTED_MAIN_MOVED")
    from tools import pmv4_e_ci_refresh as ci
    from tools.owner_objective_ci import require_acceptance
    ns=ci.load_pinned_attestor(ci.SOURCE,production=True)
    ci.paginate_required_checks(ns)
    evidence=ns["verify_ci"](reviewed)
    need(evidence["required_ci_passed"] is True and evidence["protected_main_ancestor"] is True,
         "PROTECTED_CI")
    require_acceptance(ns["gh_api"],candidate)
    if refresh_review:
        verify_refresh_review(candidate,plan)
    return plan


def systemctl(*args):
    return run("/usr/bin/systemctl",*args,timeout=180)


def state(unit):
    return systemctl("show",unit,"-p","ActiveState","--value").decode().strip()


def grant_operation(plan,operation,rows):
    # Use the existing runtime's installed canonical identity API under its
    # already registered UID. No new provider identity or database migration.
    run("/usr/bin/docker","exec","--user","1000:1000","jason-runtime",
        "python3","-I","-B","-c",GRANTS_CODE,plan.AUTHORITY,operation,
        plan.canonical(rows).decode(),timeout=60)


class Host:
    def __init__(self,plan,candidate,reviewed):
        self.p,self.candidate,self.reviewed=plan,candidate,reviewed

    @contextmanager
    def lock(self):
        # The installed Root guard owns both existing locks. Keep its lease
        # in a separate process rather than import operator-controlled code.
        child=subprocess.Popen(["/usr/bin/python3","-I","-B","-u","-c",LOCK_PORT],
            cwd="/",stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            ready,_,_=select.select([child.stdout],[],[],15)
            need(bool(ready) and child.stdout.readline().strip()=="LOCKED","SHARED_LOCK")
            yield
        finally:
            if child.poll() is None:
                try:child.stdin.write("RELEASE\n");child.stdin.flush()
                except BrokenPipeError:pass
            try:child.communicate(timeout=15)
            except subprocess.TimeoutExpired:child.kill();child.communicate()

    def native_observation(self):
        return json.loads(run("/usr/bin/python3","-I","-B","-c",NATIVE_PROBE,timeout=240))

    def gates(self):
        p=Path("/var/lib/jason/openclaw/release-manager")
        ctl=json.loads(read(p/"production-control-state.json",0,0o600,fixed_read=True))
        drift=json.loads(read(p/"production-drift.json",0,0o600,fixed_read=True))
        # Metadata/identity is stable; timestamps are revalidated, not part of
        # the scope. Neither the freeze nor the breaker is changed here.
        at=datetime.fromisoformat(drift["observed_at"].replace("Z","+00:00"))
        need(ctl["circuit_breaker"]["state"]=="closed" and drift["status"]=="pass"
             and drift["problems"]==[] and 0<=(datetime.now(timezone.utc)-at).total_seconds()<=120,
             "PRODUCTION_GATE")
        need(all(state(u)=="active" for u in TRIGGERS),"NATIVE_LISTENERS")
        need(all(state(u) in ("inactive","failed") for u in WORKERS),"NATIVE_WORKER_BUSY")
        anchor=ctl["last_known_good"]["manifest"]
        need(anchor.get("complete") is True and anchor.get("revision")==anchor.get("host_revision")
             and ctl["circuit_breaker"]["revalidated_revision"]==anchor["revision"],"LKG")
        return {"breaker_state":"closed","legacy_lkg":anchor["revision"]}

    def gateway(self):
        from cryptography.hazmat.primitives.serialization import load_pem_public_key,Encoding,PublicFormat
        key=json.loads(run("/usr/bin/docker","exec","--user","node","jason-teams-gateway",
                           "node","-e",KEY_PROBE,timeout=25))
        raw=load_pem_public_key(key["pem"].encode()).public_bytes(Encoding.DER,PublicFormat.SubjectPublicKeyInfo)
        need(sha256(raw).hexdigest()==key["fingerprint"],"GATEWAY_FINGERPRINT")
        registry=json.loads(read(KEYS,1000,0o600))
        rows=[r for r in registry["keys"] if r["key_id"]==key["key_id"]
              and r["sha256_fingerprint"]==key["fingerprint"] and r.get("status","active")=="active"]
        need(len(rows)==1,"GATEWAY_REGISTRATION")
        key["machine_identity"]=rows[0]["machine_identity"]
        return key

    def identity(self,grants,installed=False):
        p=self.p
        with sqlite3.connect("file:"+str(p.BINDINGS)+"?mode=ro",uri=True,timeout=2) as db:
            binding=db.execute("SELECT jason_identity_id,client_id,status FROM microsoft_identity_bindings WHERE microsoft_tenant_id=? AND microsoft_object_id=?",(p.TENANT,p.OWNER_OID)).fetchone()
        need(binding==(p.OWNER,None,"active"),"OWNER_BINDING")
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for subject,kind in ((p.OWNER,"human"),(p.SERVICE,"service")):
                row=db.execute("SELECT payload FROM identities WHERE identity_id=?",(subject,)).fetchone()
                need(row is not None and json.loads(row[0])==dict(identity_id=subject,identity_type=kind,organization_id="aot",status="active"),"IDENTITY")
            for grant in grants:
                row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(grant["grant_id"],)).fetchone()
                need((row is not None and json.loads(row[0])==grant) if installed else row is None,"GRANT_STATE")
                # Successor IDs never permit duplicate or foreign active
                # authority for the same exact native subject/capability.
                active = db.execute(
                    "SELECT payload FROM authority_grants WHERE "
                    "json_extract(payload,'$.subject_id')=? AND "
                    "json_extract(payload,'$.capability')=? AND "
                    "json_extract(payload,'$.organization_id')=? AND "
                    "json_extract(payload,'$.status')='active'",
                    (grant["subject_id"],grant["capability"],grant["organization_id"])).fetchall()
                need([json.loads(r[0]) for r in active] == ([grant] if installed else []),
                     "CONFLICTING_ACTIVE_NATIVE_GRANT")
        if not installed:
            with sqlite3.connect("file:"+str(p.APPROVAL_DB)+"?mode=ro",uri=True,timeout=2) as db:
                need(db.execute("SELECT count(*) FROM universal_plan_progress WHERE state NOT IN ('completed','denied')").fetchone()==(0,),"ACTIVE_APPROVAL_PLAN")

    def prior_rollback_scope(self):
        """Accept only a single fully rolled-back Root-custodied lineage.

        No consumed grant is reactivated. Failed or incomplete attempts are
        recovered through the original retained intent, never a new enrollment.
        """
        p = self.p
        if not os.path.lexists(p.LEDGER):
            return None
        root_dir(p.LEDGER)
        need(stat.S_IMODE(p.LEDGER.stat().st_mode) == 0o700, "LEDGER_MODE")
        intents = {}
        results = set()
        for path in p.LEDGER.iterdir():
            match = re.fullmatch(r"([0-9a-f]{64})\.(intent|result)\.json", path.name)
            if not match:
                continue  # other separately governed operations
            key, kind = match.groups()
            row = json.loads(read(path, 0, 0o400, maximum=16_000_000))
            need(row.get("scope_sha256") == key, "HISTORICAL_SCOPE")
            if kind == "result":
                need(row.get("status") in ("rollback_verified", "interrupted_rollback_verified"),
                     "HISTORICAL_ENROLLMENT_NOT_ROLLED_BACK")
                results.add(key)
                continue
            scope = row.get("scope")
            need(isinstance(scope, dict) and scope.get("action") == p.ACTION
                 and row.get("owner_oid") == p.OWNER_OID
                 and sha256(p.canonical(scope)).hexdigest() == key
                 and scope.get("operations") == list(p.OPERATIONS)
                 and all(isinstance(scope.get(k), str) and re.fullmatch(r"[0-9a-f]{40}", scope[k])
                         for k in ("source_sha", "reviewed_sha"))
                 and isinstance(scope.get("observed"), dict),
                 "HISTORICAL_ENROLLMENT_INTENT")
            parent = scope["observed"].get("prior_rollback_scope_sha256")
            grants = p.exact_grants(p.OPERATIONS, parent)
            need(scope.get("grants") == list(grants), "HISTORICAL_GRANTS")
            intents[key] = (parent, grants)
        need(set(intents) == results, "HISTORICAL_ENROLLMENT_UNRESOLVED")
        if not intents:
            return None
        successors = {}
        for key, (parent, grants) in intents.items():
            need(parent is None or parent in intents, "HISTORICAL_LINEAGE")
            need(parent not in successors, "HISTORICAL_LINEAGE_FORK")
            successors[parent] = key
        current = None
        visited = set()
        with sqlite3.connect("file:" + str(p.AUTHORITY) + "?mode=ro", uri=True, timeout=2) as db:
            while current in successors:
                current = successors[current]
                need(current not in visited, "HISTORICAL_LINEAGE_CYCLE")
                visited.add(current)
                for grant in intents[current][1]:
                    row = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",
                                     (grant["grant_id"],)).fetchone()
                    need(row is None or json.loads(row[0]) == dict(grant, status="revoked"),
                         "HISTORICAL_GRANT_NOT_REVOKED")
        need(visited == set(intents), "HISTORICAL_LINEAGE_DISCONNECTED")
        return current

    def inspect(self):
        p=self.p
        need(git("ls-remote","origin","refs/heads/main").decode().split()==
             [self.candidate,"refs/heads/main"],"PROTECTED_MAIN_MOVED")
        need(all(not os.path.lexists(path) for path in (*p.NEW,*p.DIRS)),"INSTALL_TARGET_PRESENT")
        source={name:git("show",self.candidate+":"+name) for name in p.SOURCE_FILES}
        need(all(raw==git("show",self.reviewed+":"+name) for name,raw in source.items()),"SOURCE_BYTES")
        for name,raw in source.items():
            if name.endswith(".py"):compile(raw,name,"exec")
        observed={path:read(path,uid,mode) for path,(uid,mode) in p.EXISTING.items()}
        predecessor=self.prior_rollback_scope()
        self.identity(p.exact_grants(p.OPERATIONS, predecessor))
        native=self.native_observation()
        gates=self.gates()
        # Check both existing consumers see the same canonical stores and the
        # existing root-owned read-only receipt mount. No configuration change.
        mounts={}
        for name in ("jason-runtime","jason-mcp-pilot"):
            row=json.loads(run("/usr/bin/docker","inspect","--type","container",name,timeout=20))[0]
            expected={str(p.SPOOL.parent):True,str(p.APPROVAL_DB.parent):True,str(p.PUBLIC):False}
            actual={r["Destination"]:r["RW"] for r in row["Mounts"] if r["Destination"] in expected}
            need(actual==expected,"CANONICAL_MOUNTS")
            mounts[name]=actual
        evidence={"native":native,"gates":gates,"mounts":mounts}
        if predecessor is not None:evidence["prior_rollback_scope_sha256"]=predecessor
        return p.build_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,gateway=self.gateway(),token_digest=sha256(read(TOKEN,1000,0o600)).hexdigest(),evidence=evidence)

    def record_intent(self,plan,actor):
        p=self.p
        if not os.path.lexists(p.LEDGER):p.LEDGER.mkdir(mode=0o700);sync(p.LEDGER.parent)
        root_dir(p.LEDGER);need(stat.S_IMODE(p.LEDGER.stat().st_mode)==0o700,"LEDGER_MODE")
        encode=lambda raw:None if raw is None else base64.b64encode(raw).decode()
        row=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=actor,
                 authenticated_at=datetime.now(timezone.utc).isoformat(),
                 images=[dict(path=str(f.path),before=encode(f.before),after=encode(f.after)) for f in plan.files])
        write_root(p.LEDGER/(plan.digest+".intent.json"),None,p.canonical(row),0o400)

    def record_result(self,plan,status):
        p=self.p
        write_root(p.LEDGER/(plan.digest+".result.json"),None,p.canonical(
            dict(scope_sha256=plan.digest,status=status,at=datetime.now(timezone.utc).isoformat())),0o400)

    def pause_existing(self):
        systemctl("stop",*TRIGGERS)
        need(all(state(u)=="inactive" for u in TRIGGERS),"LISTENER_STOP")
        need(all(state(u) in ("inactive","failed") for u in WORKERS),"NATIVE_WORKER_BUSY")

    def resume_existing(self):
        systemctl("start",*TRIGGERS)
        need(all(state(u)=="active" for u in TRIGGERS),"LISTENER_RESTORE")

    def create_directory(self,path,uid,mode):
        need(not os.path.lexists(path),"DIRECTORY_PRESENT")
        if uid==0:
            root_dir(path.parent);path.mkdir(mode=mode);sync(path.parent)
        else:run(*AL,"/usr/bin/mkdir","-m",oct(mode)[2:],path)
        m=path.lstat()
        need(stat.S_ISDIR(m.st_mode) and m.st_uid==m.st_gid==uid
             and stat.S_IMODE(m.st_mode)==mode and not path.is_symlink(),"DIRECTORY_READBACK")

    def apply_file(self,file):
        if file.uid==0:write_root(file.path,file.before,file.after,file.mode)
        else:
            need(file.path==self.p.APPROVAL_POLICY and file.before is not None,"UID1000_TARGET")
            run(*AL,"/usr/bin/python3","-I","-B","-c",USER_FILE_CODE,file.path,
                base64.b64encode(file.before).decode(),base64.b64encode(file.after).decode())
            need(read(file.path,file.uid,file.mode)==file.after,"POLICY_READBACK")

    def install_grants(self,grants):
        grant_operation(self.p,"install",grants);self.identity(grants,installed=True)

    def reload_units(self):
        systemctl("daemon-reload")

    def verify_native_and_drift(self,plan):
        need(self.native_observation()==plan.evidence["native"],"PROTECTED_PEER_OR_RELEASE_CHANGED")
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        doc=eval_guard(self.p.HOST_POLICY)
        need(doc["status"]=="pass" and doc["problems"]==[],"INDEPENDENT_DRIFT")

    def verify_and_enable(self,plan):
        p=self.p
        need(all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),"ACTIVATION_FILE_READBACK")
        self.identity(plan.grants,installed=True)
        self.verify_native_and_drift(plan)
        need(not any((p.SPOOL/"requests").iterdir()),"QUEUE_NOT_EMPTY")
        # Actual installed systemd service imports and attests the entire Root
        # closure and canonical policy. Empty queue means no operation executes.
        systemctl("start",p.UNITS[0])
        need(systemctl("show",p.UNITS[0],"-p","Result","--value").strip()==b"success","ROOT_SERVICE_PROBE")
        systemctl("enable","--now",p.UNITS[1])
        need(state(p.UNITS[1])=="active" and systemctl("is-enabled",p.UNITS[1]).strip()==b"enabled","ROOT_PATH")
        self.verify_native_and_drift(plan)

    def stop_verified_executor_for_rollback(self):
        """Called only after exact installed unit bytes have been checked."""
        unit = self.p.UNITS[0]
        systemctl("stop",unit)
        # A failed oneshot can remain failed after stop. Clear only this
        # verified newly installed unit, not the production release breaker.
        if state(unit) == "failed":
            systemctl("reset-failed",unit)
        need(state(unit) == "inactive","ROLLBACK_EXECUTOR_STOP")

    def clear_removed_executor_failure(self):
        """Recover an interrupted rollback that already removed its unit."""
        unit = self.p.UNITS[0]
        if state(unit) != "failed":
            return
        values = dict(line.split("=",1) for line in systemctl(
            "show",unit,"-p","LoadState","-p","FragmentPath","-p","DropInPaths"
        ).decode().splitlines() if "=" in line)
        need(values == {"LoadState":"not-found","FragmentPath":"","DropInPaths":""},
             "FOREIGN_REMOVED_EXECUTOR")
        systemctl("reset-failed",unit)
        need(state(unit) == "inactive","ROLLBACK_EXECUTOR_STOP")

    def rollback(self,plan):
        p=self.p
        # Revoke the ready marker and stop the new queue before restoring any
        # authority. Never overwrite a foreign modification or discard evidence.
        if os.path.lexists(p.REGISTRATION):
            file=plan.files[-1];need(read(file.path,0,file.mode)==file.after,"FOREIGN_REGISTRATION")
            file.path.unlink();sync(file.path.parent)
        if any(os.path.lexists(path) for path in p.UNIT_SOURCES):
            # A crash may have created only one unit, before daemon-reload.
            for f in plan.files:
                if f.path in p.UNIT_SOURCES and os.path.lexists(f.path):
                    need(read(f.path,0,f.mode)==f.after,"FOREIGN_UNIT")
            self.reload_units()
            if os.path.lexists(Path("/etc/systemd/system")/p.UNITS[1]):
                systemctl("disable","--now",p.UNITS[1])
            if os.path.lexists(Path("/etc/systemd/system")/p.UNITS[0]):
                self.stop_verified_executor_for_rollback()
        self.pause_existing()
        grant_operation(p,"revoke",plan.grants)
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for grant in plan.grants:
                row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(grant["grant_id"],)).fetchone()
                need(row is None or json.loads(row[0])==dict(grant,status="revoked"),
                     "ROLLBACK_GRANT_READBACK")
        for f in reversed(plan.files[:-1]):
            if not os.path.lexists(f.path):
                need(f.before is None,"MISSING_BEFORE_IMAGE");continue
            raw=read(f.path,f.uid,f.mode)
            if raw==f.before:continue
            need(raw==f.after,"FOREIGN_ROLLBACK_FILE")
            if f.before is None:
                need(f.uid==0,"NEW_FILE_UID");f.path.unlink();sync(f.path.parent)
            else:self.apply_file(p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
        self.reload_units();self.clear_removed_executor_failure();self.resume_existing()
        for path,(uid,mode) in sorted(p.DIRS.items(),key=lambda row:len(row[0].parts),reverse=True):
            if not os.path.lexists(path):continue
            m=path.lstat()
            need(stat.S_ISDIR(m.st_mode) and m.st_uid==m.st_gid==uid
                 and stat.S_IMODE(m.st_mode)==mode,"FOREIGN_ROLLBACK_DIRECTORY")
            if any(path.iterdir()):continue  # preserve durable receipts
            if uid==0:path.rmdir();sync(path.parent)
            else:run(*AL,"/usr/bin/rmdir",path)
        self.verify_native_and_drift(plan)
        need(all((not os.path.lexists(f.path) if f.before is None else
                  read(f.path,f.uid,f.mode)==f.before) for f in plan.files),"ROLLBACK_READBACK")

    def retained_plan(self,digest):
        p=self.p
        need(re.fullmatch(r"[0-9a-f]{64}",digest),"SCOPE")
        need(not os.path.lexists(p.LEDGER/(digest+".result.json")),"ATTEMPT_RESOLVED")
        record=json.loads(read(p.LEDGER/(digest+".intent.json"),0,0o400,maximum=16_000_000))
        scope=record["scope"]
        need(record["owner_oid"]==p.OWNER_OID and record["scope_sha256"]==digest
             and sha256(p.canonical(scope)).hexdigest()==digest
             and scope["source_sha"]==self.candidate and scope["reviewed_sha"]==self.reviewed,
             "RECOVERY_AUTHORITY")
        images={r["path"]:r for r in record["images"]}
        files=[]
        for item in scope["files"]:
            path=Path(item["path"]);uid,mode=(p.EXISTING|p.NEW)[path]
            row=images[str(path)]
            before=None if row["before"] is None else base64.b64decode(row["before"],validate=True)
            after=base64.b64decode(row["after"],validate=True)
            files.append(p.FileChange(path,uid,mode,before,after))
        plan=p.Plan(self.candidate,self.reviewed,tuple(files),tuple(scope["grants"]),scope["observed"])
        need(plan.scope()==scope and plan.digest==digest
             and {f.path for f in files}==set(p.EXISTING)|set(p.NEW)
             and plan.grants==p.exact_grants(p.OPERATIONS,
                 scope["observed"].get("prior_rollback_scope_sha256")),"RECOVERY_SCOPE")
        return plan


class SuccessorHost(Host):
    """Exact successor of the installed release-only enrollment.

    Source, consent and effects are checked by the existing independently
    authenticated bootstrap boundary. This is not a runtime or shell tool.
    """

    def history(self, observed):
        p=self.p
        root_dir(p.LEDGER)
        config=json.loads(observed[p.CONFIG])
        matches=[]
        retries={}
        for path in p.LEDGER.iterdir():
            match=re.fullmatch(r"([0-9a-f]{64})\.intent\.json",path.name)
            if not match:
                continue
            key=match.group(1)
            row=json.loads(read(path,0,0o400,maximum=16_000_000))
            scope=row["scope"]
            need(row["owner_oid"]==p.OWNER_OID and row["scope_sha256"]==key
                 and p.hash_bytes(p.canonical(scope))==key,"SUCCESSOR_HISTORY")
            result=json.loads(read(p.LEDGER/(key+".result.json"),0,0o400))
            need(result["scope_sha256"]==key,"SUCCESSOR_HISTORY_RESULT")
            if scope["action"]==p.ACTION and result["status"] in (
                    "activation_verified","activation_verified_recovered"):
                if scope["source_sha"]==config["source_sha"]:
                    entries={f["path"]:f for f in scope["files"]}
                    need(all(entries[str(target)]["after_sha256"]==p.hash_bytes(raw)
                             for target,raw in observed.items()),"SUCCESSOR_PREDECESSOR_BYTES")
                    matches.append((key,tuple(scope["grants"])))
            elif scope["action"]==p.SUCCESSOR_ACTION:
                need(result["status"] in ("successor_rollback_verified",
                         "successor_interrupted_rollback_verified"),"SUCCESSOR_PRIOR_ATTEMPT_UNRESOLVED")
                retries[key]=scope
        need(len(matches)==1,"SUCCESSOR_EXACT_PREDECESSOR")
        prior,grants=matches[0]
        children={}
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for key,scope in retries.items():
                evidence=scope["observed"]
                parent=evidence.get("prior_successor_rollback_scope")
                need(evidence["prior_activation_scope"]==prior and parent not in children
                     and (parent is None or parent in retries),"SUCCESSOR_LINEAGE")
                expected=p.exact_grants(("coordinated-controller",),parent)
                need(scope["grants"]==list(expected) and scope["prior_grants"]==list(grants),
                     "SUCCESSOR_HISTORICAL_GRANTS")
                for grant in expected:
                    row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",
                                   (grant["grant_id"],)).fetchone()
                    need(row is None or json.loads(row[0])==dict(grant,status="revoked"),
                         "SUCCESSOR_HISTORICAL_GRANT_ACTIVE")
                children[parent]=key
        visited=set(); parent=None
        while parent in children:
            parent=children[parent]
            need(parent not in visited,"SUCCESSOR_LINEAGE_CYCLE")
            visited.add(parent)
        need(visited==set(retries),"SUCCESSOR_LINEAGE_DISCONNECTED")
        return prior,grants,parent

    def idle(self, *, path_active):
        p=self.p
        need(state(p.UNITS[0])=="inactive"
             and state(p.UNITS[1])==("active" if path_active else "inactive"),
             "SUCCESSOR_EXECUTOR_BUSY")
        need(not any((p.SPOOL/"requests").iterdir())
             and not any((p.SPOOL/"staging").iterdir()),"SUCCESSOR_QUEUE_BUSY")
        # No native enrollment may be silently invalidated by this initial
        # successor. Historical native receipts remain in their original store.
        root_dir(p.PRIVATE)
        need(not any(p.PRIVATE.glob("planapproval-*")),"SUCCESSOR_NATIVE_ENROLLMENT_EXISTS")
        with sqlite3.connect("file:"+str(p.APPROVAL_DB)+"?mode=ro",uri=True,timeout=2) as db:
            need(db.execute("SELECT count(*) FROM universal_plan_progress WHERE state NOT IN ('completed','denied')").fetchone()==(0,),
                 "SUCCESSOR_ACTIVE_APPROVAL_PLAN")

    def inspect(self):
        p=self.p
        need(git("ls-remote","origin","refs/heads/main").decode().split()==
             [self.candidate,"refs/heads/main"],"PROTECTED_MAIN_MOVED")
        self.idle(path_active=True)
        observed={path:read(path,uid,mode) for path,(uid,mode) in p.SUCCESSOR_TARGETS.items()}
        config=json.loads(observed[p.CONFIG])
        old=config["source_sha"]
        need(re.fullmatch(r"[0-9a-f]{40}",old),"SUCCESSOR_INSTALLED_SOURCE")
        git("merge-base","--is-ancestor",old,self.candidate)
        need(all(observed[p.TRUSTED/name]==git("show",old+":"+name)
                 for name in p.TRUSTED_FILES)
             and observed[p.EXECUTOR_UNIT]==git("show",old+":"+p.UNIT_SOURCES[p.EXECUTOR_UNIT]),
             "SUCCESSOR_INSTALLED_SOURCE_BYTES")
        source={name:git("show",self.candidate+":"+name) for name in p.TRUSTED_FILES}
        need(all(raw==git("show",self.reviewed+":"+name) for name,raw in source.items()),
             "SUCCESSOR_SOURCE_BYTES")
        for name,raw in source.items():
            compile(raw,name,"exec")
        prior,grants,previous=self.history(observed)
        self.identity(grants,installed=True)
        self.identity(p.exact_grants(("coordinated-controller",),previous))
        gateway=self.gateway()
        need(config["gateway_keys"]==[dict(key_id=gateway["key_id"],machine_identity=gateway["machine_identity"],
                   public_key_path=str(p.GATEWAY_PEM),sha256_fingerprint=gateway["fingerprint"])]
             and read(p.GATEWAY_PEM,0,0o444)==gateway["pem"].encode()
             and config["teams_token_sha256"]==sha256(read(TOKEN,1000,0o600)).hexdigest(),
             "SUCCESSOR_GATEWAY_CHANGED")
        native=self.native_observation()
        gates=self.gates()
        # The existing readback, native policy and host policy are not changed.
        evidence=dict(native=native,gates=gates,prior_activation_scope=prior,
            unchanged_files={str(path):sha256(read(path,*modes)).hexdigest()
                  for path,modes in {p.NATIVE_POLICY:(0,0o600),p.HOST_POLICY:(0,0o600),
                                      p.OWNER_POLICY:(0,0o444),p.GATEWAY_PEM:(0,0o444),
                                      **{p.NATIVE/name:(0,0o444) for name in p.NATIVE_FILES.values()},
                                      Path("/etc/systemd/system")/p.UNITS[1]:(0,0o644)}.items()})
        if previous is not None:evidence["prior_successor_rollback_scope"]=previous
        return p.build_successor_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,prior_grants=grants,evidence=evidence)

    def pause_successor(self):
        self.idle(path_active=True)
        systemctl("stop",self.p.UNITS[1])
        self.idle(path_active=False)
        self.pause_existing()

    def install_successor_grants(self,plan):
        grant_operation(self.p,"install",plan.grants)
        self.identity(plan.prior_grants+plan.grants,installed=True)

    def consumer_state(self,name,plan):
        need(name in self.p.CONSUMERS,"SUCCESSOR_CONSUMER")
        row=json.loads(run("/usr/bin/docker","inspect","--type","container",name,timeout=20))[0]
        prior=plan.evidence["native"]["peers"][name]
        need(row["Id"]==prior["id"] and row["Image"]==prior["image"]
             and row["Name"]=="/"+name,"SUCCESSOR_FOREIGN_CONSUMER")
        return row["State"]

    def stop_consumers(self,plan):
        for name in reversed(self.p.CONSUMERS):
            state_now=self.consumer_state(name,plan)
            if state_now["Running"]:
                run("/usr/bin/docker","stop","--time","30",name,timeout=90)
            need(not self.consumer_state(name,plan)["Running"],"SUCCESSOR_CONSUMER_STOP")
        self.idle(path_active=False)

    def start_consumers(self,plan):
        for name in self.p.CONSUMERS:
            if not self.consumer_state(name,plan)["Running"]:
                run("/usr/bin/docker","start",name,timeout=90)
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            try:
                self.verify_successor_native(plan)
                return
            except (OSError,ValueError,subprocess.SubprocessError):
                time.sleep(3)
        self.verify_successor_native(plan)

    def verify_successor_native(self,plan):
        p=self.p
        prior=json.loads(json.dumps(plan.evidence["native"]))
        current=self.native_observation()
        # Only the exact approved same-container reload may change StartedAt.
        for name in p.CONSUMERS:
            prior["peers"][name]["started_at"]=current["peers"][name]["started_at"]
        need(current==prior,"SUCCESSOR_PROTECTED_PEER_OR_RELEASE_CHANGED")
        for path,value in plan.evidence["unchanged_files"].items():
            target=Path(path)
            mode=0o600 if target in (p.HOST_POLICY,p.NATIVE_POLICY) else (
                0o644 if target==Path("/etc/systemd/system")/p.UNITS[1] else 0o444)
            need(sha256(read(target,0,mode)).hexdigest()==value,
                 "SUCCESSOR_UNCHANGED_FILE")
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        doc=eval_guard(p.HOST_POLICY)
        need(doc["status"]=="pass" and doc["problems"]==[],"SUCCESSOR_INDEPENDENT_DRIFT")
        ctl=json.loads(read(Path("/var/lib/jason/openclaw/release-manager/production-control-state.json"),
                           0,0o600,fixed_read=True))
        need(ctl["circuit_breaker"]["state"]=="closed","SUCCESSOR_BREAKER_OPEN")

    def verify_consumers(self,plan,*,after):
        p=self.p
        registration=next(f for f in plan.files if f.path==p.REGISTRATION)
        expected=json.loads(registration.after if after else registration.before)
        # The independently verified Runtime image uses an explicit /app
        # source layout, not a wheel installed in site-packages. Isolated
        # Python ignores PYTHONPATH; admit only these fixed image paths.
        code=("import sys,json; sys.path[:0]=['/app/implementation',"
              "'/app/implementation/cap-007/src','/app/implementation/connectors/openclaw/src',"
              "'/app/implementation/runtime_service/src']; "
              "from jason_runtime.composition import RuntimeSettings; "
              "from jason_runtime.native_approval_boundary import load_installed_native_boundary; "
              "b=load_installed_native_boundary(RuntimeSettings.from_env()); "
              "assert b is not None; print(json.dumps(dict(contracts=list(b.contracts),"
              "policy_digest=b.policy_digest,requester_identity_id=b.requester_identity_id)))")
        for name in p.CONSUMERS:
            actual=json.loads(run("/usr/bin/docker","exec","--user","1000:1000",name,
                                  "python3","-I","-B","-c",code,timeout=45))
            need(actual=={k:expected[k] for k in actual} and set(actual)=={
                     "contracts","policy_digest","requester_identity_id"},"SUCCESSOR_CONSUMER_READBACK")

    def verify_successor(self,plan):
        p=self.p
        need(all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),
             "SUCCESSOR_FILE_READBACK")
        # Probe the actual installed service with no pending operation before
        # enabling the path. Keep the approval consumers stopped until then.
        self.idle(path_active=False)
        systemctl("start",p.UNITS[0])
        need(systemctl("show",p.UNITS[0],"-p","Result","--value").strip()==b"success",
             "SUCCESSOR_ROOT_SERVICE_PROBE")
        self.start_consumers(plan)
        self.identity(plan.prior_grants+plan.grants,installed=True)
        self.verify_consumers(plan,after=True)
        systemctl("start",p.UNITS[1])
        need(state(p.UNITS[1])=="active" and systemctl("is-enabled",p.UNITS[1]).strip()==b"enabled",
             "SUCCESSOR_ROOT_PATH")
        self.verify_successor_native(plan)

    def rollback_successor(self,plan):
        p=self.p
        # Never halt an active native effect or discard an unknown request.
        if state(p.UNITS[1])=="active":systemctl("stop",p.UNITS[1])
        if state(p.UNITS[0])=="failed":
            need(read(p.EXECUTOR_UNIT,0,0o644) in
                 tuple(raw for f in plan.files if f.path==p.EXECUTOR_UNIT
                       for raw in (f.before,f.after)),"SUCCESSOR_FOREIGN_UNIT")
            systemctl("reset-failed",p.UNITS[0])
        # If a request arrived during quiescence, the old registration may
        # still be wholly intact. Preserve that request and restore the old
        # listeners/consumers, rather than strand them stopped. If any policy
        # or code changed, require quiescence before restoring those bytes.
        need(state(p.UNITS[0])=="inactive","SUCCESSOR_ROLLBACK_EXECUTOR_BUSY")
        observed={f.path:read(f.path,f.uid,f.mode) for f in plan.files}
        need(all(observed[f.path] in (f.before,f.after) for f in plan.files),
             "SUCCESSOR_FOREIGN_ROLLBACK_FILE")
        changed=any(observed[f.path]!=f.before for f in plan.files)
        if changed:
            self.idle(path_active=False)
            self.stop_consumers(plan)
            self.pause_existing()
            for f in reversed(plan.files):
                if observed[f.path]==f.after and f.before!=f.after:
                    self.apply_file(p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
            self.reload_units()
        self.resume_existing()
        self.start_consumers(plan)
        grant_operation(p,"revoke",plan.grants)
        self.identity(plan.prior_grants,installed=True)
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for g in plan.grants:
                row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(g["grant_id"],)).fetchone()
                need(row is None or json.loads(row[0])==dict(g,status="revoked"),
                     "SUCCESSOR_ROLLBACK_GRANT_READBACK")
        self.verify_consumers(plan,after=False)
        need(all(read(f.path,f.uid,f.mode)==f.before for f in plan.files),
             "SUCCESSOR_ROLLBACK_FILE_READBACK")
        # A queued request belongs to the restored policy. Let the original
        # path resume normal admission; never explicitly dispatch it here.
        if not any((p.SPOOL/"requests").iterdir()):
            systemctl("start",p.UNITS[0])
            need(systemctl("show",p.UNITS[0],"-p","Result","--value").strip()==b"success",
                 "SUCCESSOR_ROLLBACK_ROOT_SERVICE")
        systemctl("start",p.UNITS[1])
        need(state(p.UNITS[1])=="active","SUCCESSOR_ROLLBACK_ROOT_PATH")
        self.verify_successor_native(plan)

    def retained_successor(self,digest):
        p=self.p
        need(re.fullmatch(r"[0-9a-f]{64}",digest) and
             not os.path.lexists(p.LEDGER/(digest+".result.json")),"SUCCESSOR_RECOVERY_SCOPE")
        row=json.loads(read(p.LEDGER/(digest+".intent.json"),0,0o400,maximum=16_000_000))
        scope=row["scope"]
        need(row["owner_oid"]==p.OWNER_OID and row["scope_sha256"]==digest
             and p.hash_bytes(p.canonical(scope))==digest and scope["action"]==p.SUCCESSOR_ACTION
             and scope["source_sha"]==self.candidate and scope["reviewed_sha"]==self.reviewed,
             "SUCCESSOR_RECOVERY_AUTHORITY")
        images={r["path"]:r for r in row["images"]}
        files=[]
        for item in scope["files"]:
            path=Path(item["path"]);uid,mode=p.SUCCESSOR_TARGETS[path]
            image=images[str(path)]
            files.append(p.FileChange(path,uid,mode,
                base64.b64decode(image["before"],validate=True),
                base64.b64decode(image["after"],validate=True)))
        plan=p.SuccessorPlan(self.candidate,self.reviewed,tuple(files),
                   tuple(scope["prior_grants"]),tuple(scope["grants"]),scope["observed"])
        need(plan.scope()==scope and plan.digest==digest and
             {f.path for f in files}==set(p.SUCCESSOR_TARGETS) and len(files)==len(p.SUCCESSOR_TARGETS)
             and plan.grants==p.exact_grants(("coordinated-controller",),
                   plan.evidence.get("prior_successor_rollback_scope")),"SUCCESSOR_RECOVERY_MATERIAL")
        return plan



# A fixed read-only probe: inspect the actual staged offer separately from
# the effective release. A pre-intent claim is not a successful deployment.
REFRESH_PROBE = """import sys,json,hashlib,os
from pathlib import Path
sys.path[:0]=['/usr/local/lib/jason/scoped-backport','/usr/local/lib/jason/owner-objective/trusted']
from tools import scoped_backport_coordinated_host as l
from tools import scoped_backport_coordinated_root as d
from tools import owner_objective_root_worker as w
from tools.pmv4_teams_objective_store import RootObjectiveStore
host,m,p=d.load_installed()
journal=host._journal_path(m)
l.trusted_directory(journal.parent);l.root_directory(journal.parent)
effective=l.readback.verify_live()
assert effective is not None
try:journal.lstat()
except FileNotFoundError:
    started=False
    assert not os.path.lexists(d.AUTH/'owner-approvals'/journal.name)
    for t in m['targets']:
        row=l.required_container(t['name'])
        assert l.exact_original(row,t)
        l.assert_healthy(row,t['name'])
        assert l.inspect_container(host._rollback_name(t['name'],m)) is None
else:
    started=True
    j=l.root_json(journal)
    assert j['manifest_sha256']==l.digest(m) and j['scope_sha256']==m['scope_sha256']
    assert j['outcome'] in ('production_components_verified','rollback_verified','failed_before_mutation')
    if j['outcome']=='production_components_verified':assert effective['release_id']==m['release_id']
    else:
        for t in m['targets']:assert l.exact_original(l.required_container(t['name']),t)
cfg=json.loads(w.root_read(w.CONFIG,0o600))
files=w.verify_code_closure(cfg)
auth,machines=w.gateway_verifier(cfg,files)
store=RootObjectiveStore()
records={}
own=json.loads(sys.argv[1]) if len(sys.argv)>1 else None
own_records=None
for directory in sorted(store.root.iterdir()):
    if not directory.name.startswith('planapproval-'):continue
    store._plan(directory.name)
    enrollment=store._enrollment(directory)
    plan_status=store.status(approval_id=directory.name)
    is_own=own is not None and directory.name==own['reference']['approval_id']
    if is_own:
        assert len(enrollment['material']['requests'])==1
        assert plan_status['state']=='indeterminate'
    for index,step in enumerate(enrollment['material']['requests']):
        cp=directory/('claim-'+str(index)+'.json')
        if not os.path.lexists(cp):
            assert not is_own
            continue
        signed=store._read(directory/'verified-decision.json')['signed_envelope']
        claim,outcome=store.historical_native_claim(approval_id=directory.name,step_index=index,
            signed_envelope=signed,authenticator=auth,allowed_machine_identities=machines)
        if is_own:
            assert outcome is None and index==0
            assert step['capability_name']=='release.approval.maintenance.refresh'
            args=claim['step_material']['arguments']
            assert args['component_id']=='approval-infrastructure'
            assert args['scope_sha256']==args['manifest_sha256']==own['scope_sha256']
            assert l.co.teams_reference(claim,capability=step['capability_name'],version=step['capability_version'],
                arguments={k:v for k,v in args.items() if k!='native_profile_sha256'})==own['reference']
        elif outcome is None:
            assert not started and step['capability_name']==l.co.TEAMS_RELEASE_CAPABILITY
            assert claim['step_material']['arguments']['scope_sha256']==m['scope_sha256']
            assert claim['step_material']['arguments']['manifest_sha256']==l.digest(m)
    row={'status':plan_status['state'],'records':{
        f.name:hashlib.sha256(w.root_read(f,0o600,maximum=196608)).hexdigest()
        for f in sorted(directory.glob('*.json'))}}
    if is_own:own_records=row
    else:records[directory.name]=row
assert own is None or own_records is not None
names=sorted(set(l.co.TARGET_ORDER)|set(l.co.ALWAYS_PROTECTED))
peers={n:l.peer_snapshot(l.required_container(n),n) for n in names}
assert all(row['running'] and not row['oom'] for n,row in peers.items() if n!='jason-pmv4-shadow-gateway')
print(json.dumps(dict(effective=effective,staged_release=m['release_id'],staged_scope=m['scope_sha256'],
                     native_intent_present=started,peers=peers,retained_plans=records,
                     own_plan_records=own_records),sort_keys=True))
"""


class RefreshHost(Host):
    """Replace only the reviewed existing trusted closure, not authority.

    No container restart, policy edit, grant, new capability, or clearing of
    a plan/claim/receipt. The same canonical executor path is restored after
    verification; it retains every queued signed decision.
    """
    def native_observation(self):
        own=getattr(self,"_own_refresh",None)
        observed=json.loads(run("/usr/bin/python3","-I","-B","-c",REFRESH_PROBE,
                               json.dumps(own,sort_keys=True),timeout=120))
        records=observed.pop("own_plan_records")
        if own is None:
            need(records is None,"REFRESH_UNEXPECTED_OWN_PLAN")
        else:
            need(isinstance(records,dict) and records.get("status")=="indeterminate",
                 "REFRESH_OWN_PLAN_READBACK")
            old=getattr(self,"_own_plan_records",None)
            need(old is None or old==records,"REFRESH_OWN_PLAN_CHANGED")
            self._own_plan_records=records
        return observed

    def inspect_for_teams(self,plan,reference):
        # The independently reauthenticated original claim is the only plan
        # whose expected lifecycle may differ from the pre-card review.
        self._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
        return self.inspect()

    def predecessor(self,observed):
        p=self.p
        root_dir(p.LEDGER)
        config=json.loads(observed[p.CONFIG])
        matches=[]
        for path in p.LEDGER.iterdir():
            match=re.fullmatch(r"([0-9a-f]{64}).intent.json",path.name)
            if not match:continue
            key=match.group(1)
            row=json.loads(read(path,0,0o400,maximum=16_000_000))
            scope=row["scope"]
            need(row["owner_oid"]==p.OWNER_OID and row["scope_sha256"]==key
                 and p.hash_bytes(p.canonical(scope))==key,"REFRESH_HISTORY")
            authority_action = scope["action"] == "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY"
            if scope["action"] not in (p.SUCCESSOR_ACTION,p.REFRESH_ACTION,p.ENROLLMENT_ACTION) and not authority_action:continue
            authority_plan = None
            if authority_action:
                from tools.owner_objective_authority_enrollment import restore_intent
                authority_plan, _ = restore_intent(row)
            result=json.loads(read(p.LEDGER/(key+".result.json"),0,0o400))
            need(result["scope_sha256"]==key,"REFRESH_HISTORY_RESULT")
            worker_source = scope["source_sha"]
            if authority_plan is not None:
                worker_source = json.loads(next(f.after for f in authority_plan.files if f.path==p.CONFIG))["source_sha"]
            if (worker_source==config["source_sha"] and result["status"] in
                    ("successor_activation_verified","successor_activation_verified_recovered",
                     "refresh_verified","refresh_verified_recovered",
                     "maintenance_enrollment_verified","authority_enrollment_verified")):
                entries={f["path"]:f for f in scope["files"]}
                if authority_plan is not None:
                    entries.update({path:{"after_sha256":digest} for path,digest in
                                    authority_plan.evidence["protected_files"].items()})
                if scope["action"]==p.ENROLLMENT_ACTION:
                    entries.update({f["path"]:f for f in scope["activation_files"]})
                # A separately verified policy enrollment can preserve the
                # worker source while superseding its policy pins. Select the
                # one exact current image, never a mismatching older receipt.
                if all(entries.get(str(t),{}).get("after_sha256")==p.hash_bytes(raw)
                       for t,raw in observed.items()):
                    matches.append(key)
        need(len(matches)==1,"REFRESH_EXACT_PREDECESSOR")
        return matches[0]

    def preserved(self,config):
        p=self.p
        paths={p.APPROVAL_POLICY:(1000,0o600),p.NATIVE_POLICY:(0,0o600),
               p.HOST_POLICY:(0,0o600),p.OWNER_POLICY:(0,0o444),
               p.GATEWAY_PEM:(0,0o444),**{f:(0,0o644) for f in p.UNIT_SOURCES},
               **{p.NATIVE/name:(0,0o444) for name in p.NATIVE_FILES.values()}}
        hashes={str(path):p.hash_bytes(read(path,*mode)) for path,mode in paths.items()}
        need(hashes[str(p.APPROVAL_POLICY)]==config["policy_digest"],
             "REFRESH_POLICY_CHANGED")
        need(config["teams_token_sha256"]==sha256(read(TOKEN,1000,0o600)).hexdigest(),
             "REFRESH_GATEWAY_TOKEN_CHANGED")
        key=self.gateway()
        need(config["gateway_keys"]==[dict(key_id=key["key_id"],machine_identity=key["machine_identity"],
            public_key_path=str(p.GATEWAY_PEM),sha256_fingerprint=key["fingerprint"])]
            and read(p.GATEWAY_PEM,0,0o444)==key["pem"].encode(),"REFRESH_GATEWAY_CHANGED")
        grants=[]
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for gid,pin in sorted(config["required_grants_sha256"].items()):
                row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(gid,)).fetchone()
                need(row is not None,"REFRESH_REQUIRED_GRANT")
                grant=json.loads(row[0])
                need(p.hash_bytes(p.canonical(grant))==pin,"REFRESH_GRANT_CHANGED")
                grants.append(grant)
        self.identity(tuple(grants),installed=True)
        return hashes,tuple(grants)

    def inspect(self):
        p=self.p
        verify_refresh_review(self.candidate,p)
        need(state(p.UNITS[1])=="active","REFRESH_PATH")
        observed={path:read(path,uid,mode) for path,(uid,mode) in p.REFRESH_TARGETS.items()}
        config=json.loads(observed[p.CONFIG])
        old=config["source_sha"]
        need(re.fullmatch(r"[0-9a-f]{40}",old),"REFRESH_INSTALLED_SOURCE")
        git("merge-base","--is-ancestor",old,self.candidate)
        need(all(observed[p.TRUSTED/name]==git("show",old+":"+name)
                 for name in p.TRUSTED_FILES),"REFRESH_INSTALLED_SOURCE_BYTES")
        source={name:git("show",self.candidate+":"+name) for name in p.TRUSTED_FILES}
        need(all(raw==git("show",self.reviewed+":"+name) for name,raw in source.items()),
             "REFRESH_REVIEWED_SOURCE_BYTES")
        for name,raw in source.items():compile(raw,name,"exec")
        prior=self.predecessor(observed)
        unchanged,grants=self.preserved(config)
        evidence=dict(predecessor_scope=prior,policy_digest=config["policy_digest"],
                      unchanged_files=unchanged,native=self.native_observation(),gates=self.gates())
        return p.build_refresh_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,grants=grants,evidence=evidence)

    def record_teams_refresh_intent(self,plan,reference):
        # The independently enrolled maintenance port must call this only
        # after SignedRefreshDecision revalidates the retained original
        # signed claim under the native transaction locks.
        p=self.p
        root_dir(p.LEDGER)
        need(stat.S_IMODE(p.LEDGER.stat().st_mode)==0o700,"LEDGER_MODE")
        encode=lambda raw:base64.b64encode(raw).decode()
        need(getattr(self,"_own_refresh",None)==dict(reference=reference,scope_sha256=plan.digest)
             and isinstance(getattr(self,"_own_plan_records",None),dict),"REFRESH_CLAIM_READBACK_REQUIRED")
        row=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=p.OWNER_OID,
                 authenticated_at=datetime.now(timezone.utc).isoformat(),
                 authority_kind="verified_original_teams_plan",teams_claim=reference,
                 own_plan_records=self._own_plan_records,
                 images=[dict(path=str(f.path),before=encode(f.before),after=encode(f.after))
                         for f in plan.files])
        write_root(p.LEDGER/(plan.digest+".intent.json"),None,p.canonical(row),0o400)

    def pause_refresh(self):
        p=self.p
        if state(p.UNITS[1])=="active":systemctl("stop",p.UNITS[1])
        deadline=time.monotonic()+45
        while state(p.UNITS[0]) not in ("inactive","failed") and time.monotonic()<deadline:
            time.sleep(1)
        need(state(p.UNITS[1])=="inactive" and state(p.UNITS[0])=="inactive",
             "REFRESH_EXECUTOR_NOT_QUIESCENT")

    def resume_refresh(self):
        p=self.p
        systemctl("start",p.UNITS[1])
        need(state(p.UNITS[1])=="active" and systemctl("is-enabled",p.UNITS[1]).strip()==b"enabled",
             "REFRESH_PATH_RESTORE")

    def verify_refresh(self,plan,*,after):
        p=self.p
        need(all(read(f.path,f.uid,f.mode)==(f.after if after else f.before) for f in plan.files),
             "REFRESH_FILE_READBACK")
        config=json.loads(read(p.CONFIG,0,0o600))
        unchanged,grants=self.preserved(config)
        need(unchanged==plan.evidence["unchanged_files"] and grants==plan.grants,
             "REFRESH_PROTECTED_AUTHORITY_CHANGED")
        need(self.native_observation()==plan.evidence["native"],"REFRESH_NATIVE_OR_PLAN_CHANGED")
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        doc=eval_guard(p.HOST_POLICY)
        need(doc["status"]=="pass" and doc["problems"]==[],"REFRESH_INDEPENDENT_DRIFT")
        if after:
            actual=json.loads(run("/usr/bin/python3","-I","-B",
                p.TRUSTED/"tools/owner_objective_root_worker.py","--verify-only",timeout=60))
            need(actual==dict(status="native_approval_worker_verified",source_sha=plan.source_sha,
                              policy_digest=config["policy_digest"]),"REFRESH_ROOT_WORKER_READBACK")

    def readback_teams_refresh(self,plan,reference):
        p=self.p
        row=json.loads(read(p.LEDGER/(plan.digest+".intent.json"),0,0o400,maximum=16_000_000))
        result=json.loads(read(p.LEDGER/(plan.digest+".result.json"),0,0o400))
        need(row["scope"]==plan.scope() and row["scope_sha256"]==plan.digest
             and row["authority_kind"]=="verified_original_teams_plan"
             and row["teams_claim"]==reference
             and result["scope_sha256"]==plan.digest
             and result["status"] in ("refresh_verified","refresh_verified_recovered")
             and self.refresh_ready_retained(plan),"REFRESH_NATIVE_RESULT_REQUIRED")
        need(getattr(self,"_own_refresh",None)==dict(reference=reference,scope_sha256=plan.digest)
             and self._own_plan_records==row["own_plan_records"],"REFRESH_READBACK_ORIGINAL_CLAIM")
        need(state(p.UNITS[1])=="active","REFRESH_LISTENER_READBACK")
        self.verify_refresh(plan,after=True)
        return dict(status="verified",
            **{k:reference[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
            candidate_sha=plan.source_sha,scope_sha256=plan.digest,manifest_sha256=plan.digest)

    def record_refresh_ready(self,plan):
        p=self.p
        write_root(p.LEDGER/(plan.digest+".ready.json"),None,p.canonical(
            dict(scope_sha256=plan.digest,status="refresh_ready_verified")),0o400)

    def refresh_ready_retained(self,plan):
        path=self.p.LEDGER/(plan.digest+".ready.json")
        if not os.path.lexists(path):return False
        need(json.loads(read(path,0,0o400))==dict(scope_sha256=plan.digest,status="refresh_ready_verified"),
             "REFRESH_READY_SCOPE")
        return True

    def rollback_refresh(self,plan):
        need(not self.refresh_ready_retained(plan),"REFRESH_READY_CANNOT_ROLL_BACK")
        observed={f.path:read(f.path,f.uid,f.mode) for f in plan.files}
        need(all(observed[f.path] in (f.before,f.after) for f in plan.files),
             "REFRESH_FOREIGN_ROLLBACK_FILE")
        if all(observed[f.path]==f.before for f in plan.files):
            # A failed quiescence attempt may have stopped only the listener.
            # No file restoration is necessary; do not strand the old worker.
            self.resume_refresh()
            return
        self.pause_refresh()
        need(all(read(f.path,f.uid,f.mode)==observed[f.path] for f in plan.files),
             "REFRESH_ROLLBACK_SCOPE_CHANGED")
        for f in reversed(plan.files):
            if observed[f.path]==f.after and f.before!=f.after:
                self.apply_file(self.p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
        self.verify_refresh(plan,after=False)
        self.resume_refresh()

    def retained_refresh(self,digest,*,allow_terminal=False):
        p=self.p
        need(re.fullmatch(r"[0-9a-f]{64}",digest)
             and (allow_terminal or not os.path.lexists(p.LEDGER/(digest+".result.json"))),
             "REFRESH_RECOVERY_SCOPE")
        row=json.loads(read(p.LEDGER/(digest+".intent.json"),0,0o400,maximum=16_000_000))
        scope=row["scope"]
        need(row["owner_oid"]==p.OWNER_OID and row["scope_sha256"]==digest
             and p.hash_bytes(p.canonical(scope))==digest and scope["action"]==p.REFRESH_ACTION
             and scope["source_sha"]==self.candidate and scope["reviewed_sha"]==self.reviewed,
             "REFRESH_RECOVERY_AUTHORITY")
        images={x["path"]:x for x in row["images"]}
        observed={};source={}
        for item in scope["files"]:
            path=Path(item["path"]);uid,mode=p.REFRESH_TARGETS[path]
            image=images[str(path)]
            observed[path]=base64.b64decode(image["before"],validate=True)
            if path not in (p.CONFIG,p.REGISTRATION):
                source[str(path.relative_to(p.TRUSTED))]=base64.b64decode(image["after"],validate=True)
        plan=p.build_refresh_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,grants=tuple(scope["grants_preserved"]),evidence=scope["observed"])
        need(plan.scope()==scope and plan.digest==digest and len(images)==len(plan.files),
             "REFRESH_RECOVERY_MATERIAL")
        if row.get("authority_kind")=="verified_original_teams_plan":
            ref=row["teams_claim"]
            need(set(ref)=={"approval_id","plan_fingerprint","step_index","claim_id","owner_evidence_sha256"}
                 and re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}",ref["approval_id"])
                 and ref["step_index"]==0
                 and all(re.fullmatch(r"[0-9a-f]{64}",ref[k]) for k in
                         ("plan_fingerprint","claim_id","owner_evidence_sha256")),
                 "REFRESH_RECOVERY_TEAMS_REFERENCE")
            records=row["own_plan_records"]
            directory=p.PRIVATE/ref["approval_id"]
            root_dir(directory)
            # Recovery consumes only immutable, Root-custodied original
            # transaction evidence. Do not import a partly replaced worker.
            need(records["status"]=="indeterminate"
                 and records["records"]=={
                     f.name:p.hash_bytes(read(f,0,0o600,maximum=196608))
                     for f in sorted(directory.glob("*.json"))},
                 "REFRESH_RECOVERY_ORIGINAL_CLAIM_CHANGED")
            self._own_refresh=dict(reference=ref,scope_sha256=digest)
            self._own_plan_records=records
        return plan

    def recover_refresh(self,plan):
        p=self.p
        ready=p.LEDGER/(plan.digest+".ready.json")
        if os.path.lexists(ready):
            need(json.loads(read(ready,0,0o400))==dict(scope_sha256=plan.digest,status="refresh_ready_verified")
                 and all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),
                 "REFRESH_READY_SCOPE")
            config=json.loads(read(p.CONFIG,0,0o600))
            unchanged,grants=self.preserved(config)
            need(unchanged==plan.evidence["unchanged_files"] and grants==plan.grants,
                 "REFRESH_READY_AUTHORITY_CHANGED")
            self.resume_refresh()
            outcome="refresh_verified_recovered"
        else:
            self.rollback_refresh(plan)
            outcome="refresh_interrupted_rollback_verified"
        self.record_result(plan,outcome)
        return outcome


# This initial trust enrollment is the only interactive exception. The exact
# compatibility release is independently approved in Teams before activation.
ENROLLMENT_RELEASE_PROBE = """import sys,json
from pathlib import Path
sys.path.insert(0,'/usr/local/lib/jason/scoped-backport')
from tools import scoped_backport_coordinated_root as d
from tools import scoped_backport_coordinated_host as l
from tools import scoped_backport_coordinated as co
from tools.scoped_backport_release import digest
release=sys.argv[1]
m,p,review=d.exact_public_offer(release)
assert len(m['targets'])==1 and m['targets'][0]['name']=='jason-runtime'
t=m['targets'][0]
# The installed coordinated verifier owns the exact review and source gates.
host,_,_=d.load_installed()
repo=host.repo
co.source_admission(repo,m,p)
r=json.loads(co._git(repo,'show',review+':config/coordinated-scoped-release-review.json'))
head=co._git(repo,'ls-remote','origin','refs/heads/main').decode().split()[0]
assert co._ancestor(repo,review,head) and co._ancestor(repo,m['protected_main_sha'],review)
assert r['manifest_sha256']==digest(m) and r['scope_sha256']==m['scope_sha256']
assert r['candidate_sha']==m['candidate_sha'] and r['production_authority'] is False
for key,revision in (('candidate_image',m['candidate_sha']),('rollback_image',t['rollback_revision'])):
    image=json.loads(l.run('/usr/bin/docker','image','inspect',t[key],timeout=30).stdout)
    assert len(image)==1 and image[0]['Id']==t[key]
    labels=image[0]['Config'].get('Labels',{})
    assert labels.get('org.opencontainers.image.revision')==revision
    assert labels.get('com.teamaot.jason.source_revision',revision)==revision
print(json.dumps(dict(release_id=release,candidate_sha=m['candidate_sha'],rollback_sha=m['rollback_sha'],
    scope_sha256=m['scope_sha256'],manifest_sha256=digest(m),candidate_image=t['candidate_image'],
    original_image=t['rollback_image'],original_container_id=t['rollback_container_id'],
    review_source_sha=review),sort_keys=True))"""

ENROLLMENT_ACTIVATION_PROBE = """import sys,json
from pathlib import Path
sys.path.insert(0,'/usr/local/lib/jason/scoped-backport')
from tools import scoped_backport_coordinated_host as l
from tools import scoped_backport_coordinated_root as d
from tools import scoped_backport_coordinated as co
from tools.scoped_backport_release import digest
expected=json.loads(sys.argv[1]);host,m,p=d.load_installed()
assert m['release_id']==expected['release_id'] and digest(m)==expected['manifest_sha256']
assert m['scope_sha256']==expected['scope_sha256'] and m['candidate_sha']==expected['candidate_sha']
j=l.root_json(host._journal_path(m));ref=j['teams_claim']
assert j['outcome']=='production_components_verified' and j['authority_kind']=='verified_original_teams_plan'
assert j['manifest_sha256']==expected['manifest_sha256'] and j['scope_sha256']==expected['scope_sha256']
directory=l.TEAMS_OBJECTIVES/ref['approval_id'];l.trusted_directory(directory);l.root_directory(directory)
co.retained_teams_claim(ref,read_record=lambda name:l.root_json(directory/name,max_size=196608),
                       capability=co.TEAMS_RELEASE_CAPABILITY,arguments=co.teams_release_arguments(m))
out=l.root_json(directory/('outcome-'+str(ref['step_index'])+'.json'),max_size=196608)
assert out['status']=='verified' and all(out[k]==ref[k] for k in ('approval_id','plan_fingerprint','step_index','claim_id'))
assert out['manifest_sha256']==expected['manifest_sha256'] and out['scope_sha256']==expected['scope_sha256']
effective=l.readback.verify_live();assert effective['release_id']==m['release_id']
actual=effective['components']['jason-runtime'];assert actual['revision']==m['candidate_sha'] and actual['image_id']==expected['candidate_image']
print(json.dumps(dict(approval_id=ref['approval_id'],container_id=actual['container_id'],effective=effective),sort_keys=True))"""


class EnrollmentHost(RefreshHost):
    def __init__(self,p,candidate,reviewed,release_id=None):
        super().__init__(p,candidate,reviewed);self.release_id=release_id

    def prior_maintenance_rollback(self):
        """Only terminal, fully restored initial enrollment attempts qualify.

        This is admission for a fresh exact review/decision, never reuse of
        a consumed human authorization. Preserve the original Root records.
        """
        p=self.p
        root_dir(p.LEDGER)
        attempts={}
        for path in p.LEDGER.glob("*.intent.json"):
            row=json.loads(read(path,0,0o400,maximum=16_000_000))
            scope=row["scope"]
            if scope["action"]!=p.ENROLLMENT_ACTION:continue
            key=path.name.removesuffix(".intent.json")
            need(re.fullmatch(r"[0-9a-f]{64}",key) and row["scope_sha256"]==key
                 and p.hash_bytes(p.canonical(scope))==key and row["owner_oid"]==p.OWNER_OID,
                 "ENROLLMENT_HISTORY")
            result=json.loads(read(p.LEDGER/(key+".result.json"),0,0o400))
            need(result["scope_sha256"]==key and result["status"] in (
                 "maintenance_enrollment_rollback_verified",
                 "maintenance_enrollment_interrupted_rollback_verified"),
                 "ENROLLMENT_EXCEPTION_ALREADY_CONSUMED")
            need(not any(os.path.lexists(p.LEDGER/(key+"."+suffix+".json"))
                         for suffix in ("phase1-ready","phase1-result","activation-started","activation-ready")),
                 "ENROLLMENT_HISTORY_CROSSED_READY")
            parent=scope["refresh_scope"]["observed"].get("prior_maintenance_rollback_scope")
            grants=p.exact_grants((p.MAINTENANCE_COMPONENT,),parent)
            need(scope["new_grants"]==list(grants),"ENROLLMENT_HISTORICAL_GRANTS")
            attempts[key]=(parent,scope,grants)
        children={}
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for key,(parent,scope,grants) in attempts.items():
                need(parent not in children and (parent is None or parent in attempts),"ENROLLMENT_HISTORY_LINEAGE")
                children[parent]=key
                for grant in grants:
                    row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(grant["grant_id"],)).fetchone()
                    need(row is None,"ENROLLMENT_HISTORY_GRANT_PRESENT")
        current=None;visited=set()
        while current in children:
            current=children[current]
            need(current not in visited,"ENROLLMENT_HISTORY_CYCLE")
            visited.add(current)
        need(visited==set(attempts),"ENROLLMENT_HISTORY_DISCONNECTED")
        if current is not None:
            scope=attempts[current][1]
            for f in scope["files"]:
                path=Path(f["path"])
                if f["before_sha256"] is None:
                    need(not os.path.lexists(path),"ENROLLMENT_HISTORY_NOT_RESTORED")
                else:
                    need(p.hash_bytes(read(path,f["uid"],int(f["mode"],8)))==f["before_sha256"],
                         "ENROLLMENT_HISTORY_NOT_RESTORED")
            need(not any(os.path.lexists(Path(path)) for path in scope["directories"]),
                 "ENROLLMENT_HISTORY_DIRECTORY_PRESENT")
        return current

    def inspect(self):
        p=self.p
        need(not os.path.lexists(p.ANCHOR) and not os.path.lexists(p.ANCHOR_CONFIG),
             "ENROLLMENT_ANCHOR_ALREADY_PRESENT")
        prior=self.prior_maintenance_rollback()
        base=super().inspect()
        if prior is not None:
            from dataclasses import replace
            base=replace(base,evidence={**base.evidence,"prior_maintenance_rollback_scope":prior})
        unit=read(p.EXECUTOR_UNIT,0,0o644)
        old=json.loads(next(f.before for f in base.files if f.path==p.CONFIG))["source_sha"]
        need(unit==p.maintenance_unit(git("show",old+":"+p.UNIT_SOURCES[p.EXECUTOR_UNIT])),"ENROLLMENT_UNIT_SOURCE")
        anchor={n:git("show",self.candidate+":"+n) for n in p.ANCHOR_FILES}
        need(all(v==git("show",self.reviewed+":"+n) for n,v in anchor.items()),"ENROLLMENT_ANCHOR_REVIEW")
        for name,raw in anchor.items():compile(raw,name,"exec")
        release=json.loads(run("/usr/bin/python3","-I","-B","-c",ENROLLMENT_RELEASE_PROBE,
                               self.release_id,timeout=180))
        plan=p.build_enrollment_plan(refresh=base,anchor_source=anchor,unit_before=unit,
            policy_before=read(p.APPROVAL_POLICY,1000,0o600),runtime_release=release)
        self.verify_new_grants(plan,allow_installed=False)
        return plan

    def verify_new_grants(self,plan,*,allow_installed):
        p=self.p
        self.identity(plan.refresh.grants,installed=True)
        present=[]
        with sqlite3.connect("file:"+str(p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
            for grant in plan.new_grants:
                row=db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(grant["grant_id"],)).fetchone()
                if row is not None:
                    need(allow_installed and json.loads(row[0])==grant,"ENROLLMENT_NEW_GRANT_STATE")
                    present.append(grant)
                active=db.execute("SELECT payload FROM authority_grants WHERE "
                    "json_extract(payload,'$.subject_id')=? AND json_extract(payload,'$.capability')=? "
                    "AND json_extract(payload,'$.status')='active'",(grant["subject_id"],grant["capability"])).fetchall()
                need([json.loads(r[0]) for r in active]==([grant] if row else []),"ENROLLMENT_FOREIGN_GRANT")
        return tuple(present)

    def record_enrollment_intent(self,plan,actor):
        p=self.p
        root_dir(p.LEDGER)
        encode=lambda v:None if v is None else base64.b64encode(v).decode()
        images=lambda files:[dict(path=str(f.path),before=encode(f.before),after=encode(f.after)) for f in files]
        row=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=actor,
                 authenticated_at=datetime.now(timezone.utc).isoformat(),images=images(plan.files),
                 activation_images=images(plan.activation_files))
        write_root(p.LEDGER/(plan.digest+".intent.json"),None,p.canonical(row),0o400)

    def enrollment_marker(self,plan,name,status):
        path=self.p.LEDGER/(plan.digest+"."+name+".json")
        if not os.path.lexists(path):return False
        need(json.loads(read(path,0,0o400))==dict(scope_sha256=plan.digest,status=status),
             "ENROLLMENT_MARKER_CHANGED")
        return True

    def record_enrollment_marker(self,plan,name,status):
        p=self.p
        if not self.enrollment_marker(plan,name,status):
            write_root(p.LEDGER/(plan.digest+"."+name+".json"),None,
                       p.canonical(dict(scope_sha256=plan.digest,status=status)),0o400)

    def verify_enrollment_phase1(self,plan):
        p=self.p
        need(all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),"ENROLLMENT_PHASE1_READBACK")
        cfg=json.loads(read(p.CONFIG,0,0o600))
        hashes,grants=self.preserved(cfg)
        expected=dict(plan.refresh.evidence["unchanged_files"])
        expected[str(p.EXECUTOR_UNIT)]=p.hash_bytes(next(f.after for f in plan.files if f.path==p.EXECUTOR_UNIT))
        need(hashes==expected and grants==plan.refresh.grants,"ENROLLMENT_PRESERVED_AUTHORITY")
        need(self.native_observation()==plan.refresh.evidence["native"],"ENROLLMENT_NATIVE_CHANGED")
        run("/usr/bin/python3","-I","-B",p.ANCHOR/p.ANCHOR_ENTRY,"--verify-only",timeout=120)
        self.verify_new_grants(plan,allow_installed=False)
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        report=eval_guard(p.HOST_POLICY)
        need(report["status"]=="pass" and not report["problems"],"ENROLLMENT_DRIFT")

    def rollback_enrollment_phase1(self,plan):
        p=self.p
        need(not self.enrollment_marker(plan,"phase1-ready","maintenance_anchor_ready_verified"),
             "ENROLLMENT_READY_NO_ROLLBACK")
        self.pause_refresh()
        for f in reversed(plan.files):
            if not os.path.lexists(f.path):
                need(f.before is None,"ENROLLMENT_ROLLBACK_MISSING")
                continue
            raw=read(f.path,f.uid,f.mode)
            need(raw in (f.before,f.after),"ENROLLMENT_FOREIGN_FILE")
            if raw==f.before:continue
            if f.before is None:
                f.path.unlink();sync(f.path.parent)
            else:self.apply_file(p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
        for path in reversed(p.ENROLLMENT_DIRS):
            if os.path.lexists(path):
                root_dir(path);path.rmdir();sync(path.parent)
        self.reload_units()
        need(all((not os.path.lexists(f.path)) if f.before is None else read(f.path,f.uid,f.mode)==f.before
                 for f in plan.files),"ENROLLMENT_ROLLBACK_READBACK")
        self.resume_refresh()

    def retained_enrollment(self,digest):
        p=self.p
        row=json.loads(read(p.LEDGER/(digest+".intent.json"),0,0o400,maximum=16_000_000))
        scope=row["scope"]
        need(row["scope_sha256"]==digest==p.hash_bytes(p.canonical(scope))
             and row["owner_oid"]==p.OWNER_OID and scope["action"]==p.ENROLLMENT_ACTION
             and scope["source_sha"]==self.candidate and scope["reviewed_sha"]==self.reviewed,
             "ENROLLMENT_RETAINED_AUTHORITY")
        decode=lambda v:None if v is None else base64.b64decode(v,validate=True)
        def images(key):
            return {Path(x["path"]):(decode(x["before"]),decode(x["after"])) for x in row[key]}
        files=images("images");activation=images("activation_images")
        r=scope["refresh_scope"]
        refresh=p.build_refresh_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed={path:files[path][0] for path in p.REFRESH_TARGETS},
            source={n:files[p.TRUSTED/n][1] for n in p.TRUSTED_FILES},
            grants=tuple(r["grants_preserved"]),evidence=r["observed"])
        plan=p.build_enrollment_plan(refresh=refresh,anchor_source={n:files[p.ANCHOR/n][1] for n in p.ANCHOR_FILES},
            unit_before=files[p.EXECUTOR_UNIT][0],policy_before=activation[p.APPROVAL_POLICY][0],
            runtime_release=scope["runtime_release"])
        need(plan.digest==digest and plan.scope()==scope
             and files=={f.path:(f.before,f.after) for f in plan.files}
             and activation=={f.path:(f.before,f.after) for f in plan.activation_files},"ENROLLMENT_RETAINED_IMAGES")
        return plan

    def phase2_gate(self,plan):
        p=self.p
        proof=json.loads(run("/usr/bin/python3","-I","-B","-c",ENROLLMENT_ACTIVATION_PROBE,
                             p.canonical(plan.runtime_release).decode(),timeout=120))
        actual=self.native_observation()
        before=plan.refresh.evidence["native"]["peers"]
        need(all(actual["peers"][n]==v for n,v in before.items() if n!="jason-runtime"),
             "ENROLLMENT_PROTECTED_PEER_CHANGED")
        need(actual["peers"]["jason-runtime"]["id"]==proof["container_id"],"ENROLLMENT_RUNTIME_ID")
        self.canonical_terminal(proof["approval_id"],actual["retained_plans"])
        self.gates()
        return proof

    def canonical_terminal(self,approval_id,retained_plans):
        p=self.p
        with sqlite3.connect("file:"+str(p.APPROVAL_DB)+"?mode=ro",uri=True,timeout=3) as db:
            need(db.execute("SELECT state FROM universal_plan_progress WHERE approval_id=?",
                            (approval_id,)).fetchone()==("completed",),"ENROLLMENT_TEAMS_PLAN_NOT_COMPLETE")
            for aid,state_value,raw in db.execute("SELECT approval_id,state,progress_json FROM universal_plan_progress"):
                if state_value in ("completed","denied"):continue
                need(state_value=="blocked" and json.loads(raw).get("reason_code")=="native_expired_verified_not_started"
                     and retained_plans.get(aid,{}).get("status")=="verified_not_started",
                     "ENROLLMENT_OTHER_PLAN_UNRESOLVED")

    def runtime_state(self,plan,container_id):
        row=json.loads(run("/usr/bin/docker","inspect","--type","container","jason-runtime",timeout=20))[0]
        need(row["Id"]==container_id and row["Image"]==plan.runtime_release["candidate_image"],
             "ENROLLMENT_RUNTIME_CHANGED")
        return row["State"]

    def start_runtime(self,plan,container_id):
        if not self.runtime_state(plan,container_id)["Running"]:
            run("/usr/bin/docker","start",container_id,timeout=90)
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            current=self.runtime_state(plan,container_id)
            if current["Running"] and current.get("Health",{}).get("Status")=="healthy":return
            time.sleep(3)
        need(False,"ENROLLMENT_RUNTIME_HEALTH")

    def phase2_verify(self,plan,container_id,*,after):
        p=self.p
        need(all(read(f.path,f.uid,f.mode)==(f.after if after else f.before) for f in plan.activation_files),
             "ENROLLMENT_ACTIVATION_READBACK")
        self.start_runtime(plan,container_id)
        from types import SimpleNamespace
        SuccessorHost.verify_consumers(self,SimpleNamespace(files=plan.activation_files),after=after)
        run("/usr/bin/python3","-I","-B",p.ANCHOR/p.ANCHOR_ENTRY,"--verify-only",timeout=120)
        self.identity(plan.refresh.grants+(plan.new_grants if after else ()),installed=True)
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        d=eval_guard(p.HOST_POLICY)
        need(d["status"]=="pass" and not d["problems"],"ENROLLMENT_ACTIVATION_DRIFT")

    def activate(self,plan):
        p=self.p
        need(self.enrollment_marker(plan,"phase1-result","maintenance_anchor_installed_waiting_for_teams_runtime"),
             "ENROLLMENT_PHASE1_NOT_COMPLETE")
        for f in plan.files:
            if f.path not in (p.CONFIG,p.REGISTRATION):
                need(read(f.path,f.uid,f.mode)==f.after,"ENROLLMENT_PHASE1_CHANGED")
        result=p.LEDGER/(plan.digest+".result.json")
        if os.path.lexists(result):
            saved=json.loads(read(result,0,0o400))
            need(saved["status"]=="maintenance_enrollment_verified","ENROLLMENT_TERMINAL_FAILURE")
            return saved["status"]
        started=p.LEDGER/(plan.digest+".activation-started.json")
        ready=self.enrollment_marker(plan,"activation-ready","maintenance_enrollment_activation_verified")
        if os.path.lexists(started):
            row=json.loads(read(started,0,0o400))
            need(row["scope_sha256"]==plan.digest and re.fullmatch("[0-9a-f]{64}",row["container_id"]),
                 "ENROLLMENT_ACTIVATION_INTENT")
            container_id=row["container_id"]
        else:
            proof=self.phase2_gate(plan);container_id=proof["container_id"]
            need(all(read(f.path,f.uid,f.mode)==f.before for f in plan.activation_files),
                 "ENROLLMENT_ACTIVATION_BASELINE")
            self.verify_new_grants(plan,allow_installed=False)
            retained=self.native_observation()["retained_plans"]
            row=dict(scope_sha256=plan.digest,container_id=container_id,
                     approval_id=proof["approval_id"],retained_plans=retained)
            write_root(started,None,p.canonical(row),0o400)
        if ready:
            self.phase2_verify(plan,container_id,after=True)
            self.resume_refresh()
            self.record_result(plan,"maintenance_enrollment_verified")
            return "maintenance_enrollment_verified"
        try:
            self.pause_refresh()
            # If interrupted before changing files, retain any exact newly
            # installed grants and continue the same authorized enrollment.
            observed={f.path:read(f.path,f.uid,f.mode) for f in plan.activation_files}
            need(all(observed[f.path] in (f.before,f.after) for f in plan.activation_files),
                 "ENROLLMENT_ACTIVATION_FOREIGN_FILE")
            present=self.verify_new_grants(plan,allow_installed=True)
            missing=tuple(g for g in plan.new_grants if g not in present)
            if missing:
                need(self.runtime_state(plan,container_id)["Running"],"ENROLLMENT_GRANT_CONSUMER_STOPPED")
                grant_operation(p,"install",missing)
            self.identity(plan.refresh.grants+plan.new_grants,installed=True)
            if self.runtime_state(plan,container_id)["Running"]:
                run("/usr/bin/docker","stop","--time","30",container_id,timeout=90)
            self.canonical_terminal(row["approval_id"],row["retained_plans"])
            for f in plan.activation_files:
                if observed[f.path]==f.before:self.apply_file(f)
            self.phase2_verify(plan,container_id,after=True)
            self.record_enrollment_marker(plan,"activation-ready","maintenance_enrollment_activation_verified")
        except BaseException:
            if not self.enrollment_marker(plan,"activation-ready","maintenance_enrollment_activation_verified"):
                self.pause_refresh()
                observed={f.path:read(f.path,f.uid,f.mode) for f in plan.activation_files}
                need(all(observed[f.path] in (f.before,f.after) for f in plan.activation_files),
                     "ENROLLMENT_ACTIVATION_FOREIGN_ROLLBACK")
                if self.runtime_state(plan,container_id)["Running"]:
                    run("/usr/bin/docker","stop","--time","30",container_id,timeout=90)
                for f in reversed(plan.activation_files):
                    if observed[f.path]==f.after:self.apply_file(p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
                self.start_runtime(plan,container_id)
                grant_operation(p,"revoke",plan.new_grants)
                self.phase2_verify(plan,container_id,after=False)
                self.resume_refresh()
                self.record_result(plan,"maintenance_enrollment_activation_rollback_verified")
            raise
        self.resume_refresh()
        self.record_result(plan,"maintenance_enrollment_verified")
        return "maintenance_enrollment_verified"

    def resume_enrollment(self,plan):
        p=self.p
        with self.lock():
            if not self.enrollment_marker(plan,"phase1-ready","maintenance_anchor_ready_verified"):
                self.rollback_enrollment_phase1(plan)
                self.record_result(plan,"maintenance_enrollment_interrupted_rollback_verified")
                return "maintenance_enrollment_interrupted_rollback_verified"
            if not self.enrollment_marker(plan,"phase1-result","maintenance_anchor_installed_waiting_for_teams_runtime"):
                self.verify_enrollment_phase1(plan);self.resume_refresh()
                self.record_enrollment_marker(plan,"phase1-result","maintenance_anchor_installed_waiting_for_teams_runtime")
                return "maintenance_anchor_installed_waiting_for_teams_runtime"
            return self.activate(plan)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--candidate",required=True);ap.add_argument("--reviewed",required=True)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect",action="store_true");mode.add_argument("--apply",action="store_true")
    mode.add_argument("--recover",action="store_true")
    mode.add_argument("--inspect-successor",action="store_true")
    mode.add_argument("--apply-successor",action="store_true")
    mode.add_argument("--recover-successor",action="store_true")
    mode.add_argument("--inspect-refresh",action="store_true")
    mode.add_argument("--apply-refresh",action="store_true")
    mode.add_argument("--recover-refresh",action="store_true")
    mode.add_argument("--inspect-maintenance-enrollment",action="store_true")
    mode.add_argument("--apply-maintenance-enrollment",action="store_true")
    mode.add_argument("--resume-maintenance-enrollment",action="store_true")
    mode.add_argument("--inspect-maintenance-runtime-rebind",action="store_true")
    mode.add_argument("--apply-maintenance-runtime-rebind",action="store_true")
    mode.add_argument("--recover-maintenance-runtime-rebind",action="store_true")
    ap.add_argument("--enrollment-scope")
    ap.add_argument("--runtime-release-id")
    mode.add_argument("--inspect-breaker",action="store_true")
    mode.add_argument("--revalidate-breaker",action="store_true")
    ap.add_argument("--scope")
    args=ap.parse_args()
    rebinding=args.inspect_maintenance_runtime_rebind or args.apply_maintenance_runtime_rebind or args.recover_maintenance_runtime_rebind
    enrolling=args.inspect_maintenance_enrollment or args.apply_maintenance_enrollment
    recovering=args.recover or args.recover_successor or args.recover_refresh or args.resume_maintenance_enrollment or args.recover_maintenance_runtime_rebind
    need(not recovering or args.scope is not None,"RECOVERY_SCOPE")
    p=verify_bundle(args.candidate,args.reviewed,recovery_scope=args.scope if recovering else None,
                    refresh_review=args.inspect_refresh or args.apply_refresh or enrolling or rebinding)
    if rebinding:
        from tools.owner_objective_enrollment_rebind import run_cli
        run_cli(args,p)
        return
    if enrolling or args.resume_maintenance_enrollment:
        host=EnrollmentHost(p,args.candidate,args.reviewed,args.runtime_release_id)
        if args.resume_maintenance_enrollment:
            plan=host.retained_enrollment(args.scope)
            outcome=host.resume_enrollment(plan)
            print(json.dumps(dict(status=outcome,scope_sha256=plan.digest)),flush=True)
            return
        need(re.fullmatch("release-[0-9a-f]{16}",args.runtime_release_id or ""),"ENROLLMENT_RELEASE_ID")
        plan=host.inspect()
        if args.inspect_maintenance_enrollment:
            print(json.dumps(dict(status="reviewed_exact_maintenance_enrollment_not_applied",
                scope_sha256=plan.digest,scope=plan.scope()),sort_keys=True),flush=True)
            return
        need(args.scope==plan.digest and sys.stdin.isatty() and sys.stdout.isatty(),"EXACT_INTERACTIVE_SCOPE")
        print("Initial Teams maintenance enrollment only. No application deployment or client writes.",flush=True)
        print("Reviewed scope: "+plan.digest,flush=True)
        print("Phase two requires the independently verified Teams-approved Runtime release.",flush=True)
        from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
        actor=owner_sign_in()
        need(input("Approve this exact enrollment? Type APPROVE or DENY: ").strip()=="APPROVE","OWNER_DECISION")
        verify_bundle(args.candidate,args.reviewed,refresh_review=True)
        p.transact_enrollment_phase1(plan,actor,host=host)
        print(json.dumps(dict(status="maintenance_anchor_installed_waiting_for_teams_runtime",
                              scope_sha256=plan.digest)),flush=True)
        return
    if args.inspect_refresh or args.apply_refresh or args.recover_refresh:
        host=RefreshHost(p,args.candidate,args.reviewed)
        if args.recover_refresh:
            with host.lock():
                plan=host.retained_refresh(args.scope)
                outcome=host.recover_refresh(plan)
            print(json.dumps(dict(status=outcome,scope_sha256=plan.digest)),flush=True)
            return
        plan=host.inspect()
        print(json.dumps(dict(status="reviewed_exact_refresh_not_applied",
                              scope_sha256=plan.digest,scope=plan.scope()),sort_keys=True),flush=True)
        if args.inspect_refresh:return
        # JES-010: the reviewed transaction is retained for the shared signed
        # Teams maintenance authority, not a new interactive authorization.
        # The current installed release/controller contracts do not cover
        # refreshing their own approval closure. Do not infer a grant.
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_SIGNED_TEAMS_MAINTENANCE_REQUIRED")
    if args.inspect_successor or args.apply_successor or args.recover_successor:
        host=SuccessorHost(p,args.candidate,args.reviewed)
        if args.recover_successor:
            with host.lock():
                plan=host.retained_successor(args.scope)
                # Do not reverse a fully verified activation merely because the
                # final immutable receipt was interrupted. No new effect here.
                try:
                    need(all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),
                         "SUCCESSOR_NOT_INSTALLED")
                    host.identity(plan.prior_grants+plan.grants,installed=True)
                    host.verify_consumers(plan,after=True)
                    need(state(p.UNITS[1])=="active" and state(p.UNITS[0])=="inactive"
                         and systemctl("show",p.UNITS[0],"-p","Result","--value").strip()==b"success",
                         "SUCCESSOR_UNITS_NOT_VERIFIED")
                    host.verify_successor_native(plan)
                except (OSError,ValueError,PermissionError,subprocess.SubprocessError):
                    host.rollback_successor(plan)
                    outcome="successor_interrupted_rollback_verified"
                else:outcome="successor_activation_verified_recovered"
                host.record_result(plan,outcome)
            print(json.dumps(dict(status=outcome,scope_sha256=plan.digest)),flush=True)
            return
        plan=host.inspect()
        print(json.dumps(dict(status="reviewed_exact_successor_not_applied",
                              scope_sha256=plan.digest,scope=plan.scope()),sort_keys=True),flush=True)
        if args.inspect_successor:return
        need(args.scope==plan.digest and sys.stdin.isatty() and sys.stdout.isatty(),
             "EXACT_INTERACTIVE_SCOPE")
        from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
        actor=owner_sign_in()
        need(input("Type "+p.SUCCESSOR_ACTION+" "+plan.digest+" to approve only this registration update: ").strip()
             ==p.SUCCESSOR_ACTION+" "+plan.digest,"OWNER_DECISION")
        verify_bundle(args.candidate,args.reviewed)
        p.transact_successor(plan,actor,host=host)
        print(json.dumps(dict(status="successor_activation_verified",scope_sha256=plan.digest)),flush=True)
        return
    host=Host(p,args.candidate,args.reviewed)
    if args.inspect_breaker or args.revalidate_breaker:
        from tools.owner_objective_manual_revalidation import run_cli
        run_cli(host=host, inspect_only=args.inspect_breaker, expected_scope=args.scope,
                verify_bundle=verify_bundle)
        return
    if args.recover:
        with host.lock():
            plan=host.retained_plan(args.scope)
            # If the process died after final verification but before the
            # result write, do not undo a demonstrably complete activation.
            try:
                need(all(read(f.path,f.uid,f.mode)==f.after for f in plan.files),"RECOVERY_NOT_INSTALLED")
                host.identity(plan.grants,installed=True)
                need(state(p.UNITS[1])=="active" and systemctl("is-enabled",p.UNITS[1]).strip()==b"enabled"
                     and systemctl("show",p.UNITS[0],"-p","Result","--value").strip()==b"success",
                     "RECOVERY_UNIT_READBACK")
                host.verify_native_and_drift(plan)
            except (OSError,ValueError,PermissionError,subprocess.SubprocessError):
                host.rollback(plan)
                outcome="interrupted_rollback_verified"
            else:outcome="activation_verified_recovered"
            host.record_result(plan,outcome)
        print(json.dumps(dict(status=outcome,scope_sha256=plan.digest)))
        return
    plan=host.inspect()
    print(json.dumps(dict(status="reviewed_exact_activation_not_applied",scope_sha256=plan.digest,
                          scope=plan.scope()),sort_keys=True),flush=True)
    if args.inspect:return
    need(args.scope==plan.digest and sys.stdin.isatty() and sys.stdout.isatty(),"EXACT_INTERACTIVE_SCOPE")
    from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
    actor=owner_sign_in()
    need(input("Type "+p.ACTION+" "+plan.digest+" to approve only this activation: ").strip()
         ==p.ACTION+" "+plan.digest,"OWNER_DECISION")
    verify_bundle(args.candidate,args.reviewed)
    p.transact(plan,actor,host=host)
    print(json.dumps(dict(status="activation_verified",scope_sha256=plan.digest)),flush=True)


if __name__=="__main__":
    main()
