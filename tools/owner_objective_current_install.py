#!/usr/bin/env python3
"""Reviewed installation and recovery of the existing native approval control.

Run only from a Root-sealed exact protected-source bundle. Inspection is
read-only. Each apply mode requires its own independently verified exact
approval. Initial independent-anchor admission preserves the consumed earlier
enrollment and may reload only its reviewed existing containers. Its original
retained proof permits exact rollback or completion of a verified ready state.
This installer does not issue approval for a production release.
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
ROOT_EMERGENCY_LINEAGE = Path("/var/lib/jason-owner-release/objectives/emergency-3file-owner-approved-20261208")
# Immutable historical evidence, never a grant or a default for future releases.
ADMIN_AUDIT = Path("/var/lib/jason/openclaw/release-manager/root-operator-approvals/"
                   "release-53dc118dd77b76ac-administrator-led.json")
ADMIN_AUDIT_SHA256 = "088a1ab1842e7d731d39f2e5db03ef38c64073cdbf9cb634f579d96c6b6a5bce"
ADMIN_PACKET_SHA256 = "579ab8cc8d8b42158a6666ca87f33fd482ed3f92c205f3225791e87c53bcb436"
ADMIN_MESSAGE_SHA256 = "d9c0fbba109f8d64d0a48a53d969239e1495296abcd6d0726688349dc08e1979"
# Exact later authenticated historical policy transition after initial admission.
# It identifies provenance only; a fresh signed refresh remains mandatory.
INITIAL_POLICY_AUDIT = ADMIN_AUDIT.parent / "release-64f27955b5c9042f-administrator-led.json"
INITIAL_POLICY_AUDIT_SHA256 = "8566b67bc993e353fdc718370c69efb4a70e5b622e9661024f8ac5d83205a6e4"
INITIAL_POLICY_PREDECESSOR = "749535951e770103123eeecab5cebc592f194d3a9cb8d3fe2e52e5abe93200e6"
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



def _read_pinned_policy_audit(path, digest):
    # The release-manager ancestor is service-owned. Require the fixed Root
    # directory, private file identity and the independently reviewed byte pin.
    directory = path.parent.lstat()
    need(stat.S_ISDIR(directory.st_mode) and directory.st_uid == directory.st_gid == 0
         and stat.S_IMODE(directory.st_mode) == 0o700, "ADMIN_AUDIT_DIRECTORY")
    mode = stat.S_IMODE(path.lstat().st_mode)
    need(mode in (0o400, 0o600), "ADMIN_AUDIT_MODE")
    raw = read(path, 0, mode, fixed_read=True, maximum=262144)
    need(sha256(raw).hexdigest() == digest, "ADMIN_AUDIT_PIN")
    return raw


def _read_policy_audit():
    return _read_pinned_policy_audit(ADMIN_AUDIT, ADMIN_AUDIT_SHA256)


def _read_initial_policy_audit():
    return _read_pinned_policy_audit(INITIAL_POLICY_AUDIT, INITIAL_POLICY_AUDIT_SHA256)


# Only the four reviewed unsigned enrollments can use the prior policy.
# These hashes identify historical evidence and confer no execution rights.
_PRIOR_ENROLLMENTS = frozenset({
    "8a27151d543cc488dd93757368b5ca242a009d81935401b41e021070e7120c83",
    "4a164d3ccc03846dde8bc025313a06d1d823a7b6d51515167c5583432389276e",
    "9e2e7a972ba152a10095822cc365e20a6a6b4c399d9929d4c0e11533551e11ea",
    "cd9f417c2ca84a20349f0c02c72584196ff76227e481085aa807320b5c642158",
})


def _orphan_policy_matches(recorded, live, enrollment_hash, unchanged):
    if recorded == live:
        return True
    if (enrollment_hash not in _PRIOR_ENROLLMENTS or not unchanged
            or unchanged.get(str(ADMIN_AUDIT)) != ADMIN_AUDIT_SHA256):
        return False
    # The predecessor verified this exact transition. Recheck its pinned bytes
    # both at inspection and at the final settlement before mutation.
    audit = json.loads(_read_policy_audit())
    keys = [k for k, v in audit["replacement_policy_hashes"].items() if v == live]
    return len(keys) == 1 and audit["original_policy_hashes"][keys[0]] == recorded


def _verify_policy_transition(p, observed, targets):
    """Reconstruct both prior JSON images without changing the live files."""
    audit = json.loads(_read_policy_audit())
    need(ADMIN_AUDIT.name == audit["release_id"] + "-administrator-led.json"
         and audit["packet_sha256"] == ADMIN_PACKET_SHA256
         and audit["owner_entra_id"] == p.OWNER_OID
         and p.hash_bytes(str(audit["owner_message_id"]).encode()) == ADMIN_MESSAGE_SHA256
         and audit["native_eligibility_not_claimed"] is True
         and audit["native_approval_registration_verified"] is True
         and audit["status"] == "deployed_pending_provider_write_canary",
         "ADMIN_POLICY_HISTORY")
    _verify_policy_hash_transition(p, observed, targets, audit)


def _verify_policy_hash_transition(p, observed, targets, audit):
    """Prove exactly two digest-only JSON transitions and the actual policy."""
    paths = (p.CONFIG, p.REGISTRATION)
    live = p.hash_bytes(read(p.APPROVAL_POLICY, 1000, 0o600))
    original = audit["original_policy_hashes"]
    replacement = audit["replacement_policy_hashes"]
    need(type(original) is dict and type(replacement) is dict
         and len(original) == 3 and original.keys() == replacement.keys()
         and all(isinstance(v, str) for v in (*original.values(), *replacement.values()))
         and len(set(replacement.values())) == 3
         and set(replacement.values()) == {live, *(p.hash_bytes(observed[f]) for f in paths)},
         "ADMIN_POLICY_AFTER")
    prior = original[next(k for k in replacement if replacement[k] == live)]
    need(re.fullmatch(r"[0-9a-f]{64}", prior) and prior != live, "ADMIN_POLICY_BEFORE")
    for path in paths:
        raw = observed[path]
        old = targets[path]["after_sha256"]
        key = next(k for k in replacement if replacement[k] == p.hash_bytes(raw))
        need(original[key] == old and json.loads(raw)["policy_digest"] == live
             and raw.count(live.encode()) == 1
             and p.hash_bytes(raw.replace(live.encode(), prior.encode())) == old,
             "ADMIN_POLICY_ONLY_DIGEST_CHANGED")


def _verify_initial_policy_predecessor(p, observed, entries, plan):
    """Reconcile only the original signed initial plan and pinned later audit."""
    need(plan.digest == INITIAL_POLICY_PREDECESSOR
         and set(observed) == set(p.REFRESH_TARGETS)
         and {path for path, raw in observed.items()
              if entries.get(str(path), {}).get("after_sha256") != p.hash_bytes(raw)} == {p.CONFIG, p.REGISTRATION},
         "INITIAL_POLICY_EXACT_PREDECESSOR")
    audit = json.loads(_read_initial_policy_audit())
    need(INITIAL_POLICY_AUDIT.name == audit["release_id"] + "-administrator-led.json"
         and audit["schema_version"] == "1.0" and audit["kind"] == "administrator-led"
         and audit["owner_entra_id"] == p.OWNER_OID
         and audit["owner_decision_channel"] == "Microsoft Teams"
         and audit["native_eligibility_not_claimed"] is True
         and audit["native_approval_registration_verified"] is True
         and audit["status"] == "deployed_pending_provider_write_canary"
         and set(audit["original_policy_hashes"]) == {"native_config", "native_registration", "policy"}
         and audit["original_policy_hashes"]["policy"] == plan.evidence["policy_digest"]
         and audit["original_policy_hashes"]["native_config"] == entries[str(p.CONFIG)]["after_sha256"]
         and audit["original_policy_hashes"]["native_registration"] == entries[str(p.REGISTRATION)]["after_sha256"]
         and audit["replacement_policy_hashes"]["native_config"] == p.hash_bytes(observed[p.CONFIG])
         and audit["replacement_policy_hashes"]["native_registration"] == p.hash_bytes(observed[p.REGISTRATION]),
         "INITIAL_POLICY_AUTHENTICATED_HISTORY")
    _verify_policy_hash_transition(p, observed,
        {path: entries[str(path)] for path in (p.CONFIG, p.REGISTRATION)}, audit)


def sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def _publish_absent(source, destination):
    """Publish one complete durable file without a hard-link crash window."""
    import ctypes
    library = ctypes.CDLL(None, use_errno=True)
    function = getattr(library, "renameat2", None)
    need(function is not None, "ATOMIC_NOREPLACE_UNAVAILABLE")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    if function(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def write_root(path, before, after, mode):
    root_dir(path.parent)
    if before is None:need(not os.path.lexists(path),"NEW_FILE_PRESENT")
    else:need(read(path,0,mode)==before,"BEFORE_IMAGE_CHANGED")
    if after is None:
        # Only restoration of an exact retained absent preimage uses deletion.
        # The caller's reviewed fixed plan owns the path and before bytes.
        need(before is not None,"DELETE_BEFORE_IMAGE_REQUIRED")
        path.unlink();sync(path.parent)
        need(not os.path.lexists(path),"ABSENT_FILE_READBACK")
        return
    fd,tmp=tempfile.mkstemp(prefix=".native-objective-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            os.fchmod(out.fileno(),mode);out.write(after);out.flush();os.fsync(out.fileno())
        if before is None:_publish_absent(tmp,path)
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
    extra=tuple(sorted(set(BOOTSTRAP_FILES)|set(plan.SOURCE_FILES)|set(plan.ANCHOR_FILES)|set(plan.TRUSTED_REFRESH_FILES)|{
        plan.RELEASE_COMPONENTS_SOURCE,
        "AGENTS.md","docs/engineering/JASON_ENGINEERING_STANDARDS.md",
        "docs/engineering/Owner-Objective-Approval-Policy-v1.md"}))
    verify_pinned_candidate_against_main(REPO,old,candidate,current_main=remote[0],
        read_command=root_read_git,additional_protected_paths=extra)
    need(git("ls-remote","origin","refs/heads/main").decode().split()==remote,
         "REFRESH_PROTECTED_MAIN_MOVED_DURING_REVIEW")


def verify_bundle(candidate, reviewed, *, recovery_scope=None, refresh_review=False,
                  initial_anchor=False, recovery_approval_id=None,
                  original_signed_recovery=False, original_mcp_recovery=False):
    need(os.geteuid()==0 and sys.flags.isolated and sys.dont_write_bytecode,
         "ISOLATED_ROOT_REQUIRED")
    # A consumed claim is signed against its original source.
    # Verify that separately Root-sealed historical bundle as DATA, while the
    # currently reviewed recovery implementation remains the executing code.
    bundle = BUNDLE
    if original_signed_recovery or original_mcp_recovery:
        approval_pattern = (r"owner-mcp-[0-9a-f]{32}" if original_mcp_recovery
                            else r"planapproval-(?:objective-)?[0-9a-f]{32}")
        need(not (original_signed_recovery and original_mcp_recovery)
             and initial_anchor and recovery_scope is not None
             and candidate == reviewed and re.fullmatch(r"[0-9a-f]{40}",candidate)
             and isinstance(recovery_approval_id,str)
             and re.fullmatch(approval_pattern, recovery_approval_id),
             "EXACT_ORIGINAL_SIGNED_RECOVERY_ONLY")
        need(re.fullmatch(r"first-trust-stage-[0-9a-f]{12}",BUNDLE.name),
             "CURRENT_REVIEWED_ROOT_STAGE_ONLY")
        bundle = BUNDLE.parent / ("first-trust-stage-" + candidate[:12])
    root_dir(bundle);root_dir(REPO)
    need(all(re.fullmatch(r"[0-9a-f]{40}",v) for v in (candidate,reviewed)),"SOURCE")
    need(git("remote","get-url","origin").strip()==b"https://github.com/al-teamaot-com/jason.git","ORIGIN")
    need(git("rev-parse",candidate+"^{tree}")==git("rev-parse",reviewed+"^{tree}"),"REVIEWED_TREE")
    for name in BOOTSTRAP_FILES:
        need(read(bundle/name,0,0o444)==git("show",candidate+":"+name),"BOOTSTRAP_SOURCE")
    names = set(BOOTSTRAP_FILES)
    if initial_anchor:
        # A separately typed fresh bundle is needed for the existing journal
        # ports. Ordinary bootstrap/refresh keeps its original exact closure.
        # Load only the already hashed stdlib file. In particular an unlisted
        # tools/__init__.py cannot run before the complete inventory is denied.
        import importlib.util
        declared_path = bundle / "tools/owner_objective_current_scope.py"
        spec = importlib.util.spec_from_file_location("_jason_sealed_initial_declarations", declared_path)
        need(spec is not None and spec.loader is not None, "INITIAL_DECLARATION_LOADER")
        declaration = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = declaration
        spec.loader.exec_module(declaration)
        _, extra = declaration.anchor_source_declarations(
            git("show", candidate + ":" + declaration.ANCHOR_ENTRY), declaration.ANCHOR_FILES)
        names.update(extra)
        names.update(declaration.TRUSTED_FILES)
        need(all(path.lstat().st_mode & 0o001 for path in (bundle, *bundle.parents)),
             "INITIAL_WRITER_SOURCE_TRAVERSAL")
    need({str(path.relative_to(bundle)) for path in bundle.rglob("*") if not path.is_dir()} == names
         and not any(path.is_symlink() for path in bundle.rglob("*")), "BOOTSTRAP_CLOSURE")
    for name in names:
        need(read(bundle/name,0,0o444)==git("show",candidate+":"+name),"BOOTSTRAP_SOURCE")
    if recovery_scope is not None:
        # Recovery uses the original verified Root intent, not fresh online
        # approval authority. A newer main or GitHub outage must not prevent
        # restoration of exact original bytes.
        need(re.fullmatch(r"[0-9a-f]{64}",recovery_scope),"RECOVERY_SCOPE")
        ledger=Path("/etc/jason-owner-release/native-objective-current-install-ledger")
        target = ledger / (recovery_scope + ".intent.json")
        if initial_anchor:
            need(isinstance(recovery_approval_id, str),
                 "INITIAL_RECOVERY_APPROVAL_ID")
            if re.fullmatch(r"owner-mcp-[0-9a-f]{32}",recovery_approval_id):
                target=ledger/(recovery_approval_id+".initial-consumed.json")
                expected_kind="verified_initial_owner_exact_release"
                claim_key="reference"
            elif re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}",
                              recovery_approval_id):
                target=ledger/(recovery_approval_id+".initial-teams-consumed.json")
                expected_kind="verified_original_teams_initial_anchor"
                claim_key="original_claim"
            else:
                raise PermissionError("INITIAL_RECOVERY_APPROVAL_ID")
        row=json.loads(read(target,0,0o400,maximum=16_000_000))
        if initial_anchor:
            need(row.get("authority_kind")==expected_kind
                 and row.get(claim_key,{}).get("approval_id")==recovery_approval_id
                 and (claim_key=="reference" or (
                     row.get("original_legacy_mcp_proof_reused") is False
                     and row.get("provider_writes") is False
                     and row.get("prior_enrollment_changes_allowed") is False
                     and row.get("standing_authority") is False)),
                 "INITIAL_RECOVERY_SIGNED_AUTHORITY")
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

    def _reviewed_files(self, names, denial):
        """Read each immutable Git input once per inspection. Never retain live evidence."""
        need(all(isinstance(rev, str) and re.fullmatch(r"[0-9a-f]{40}", rev)
                 for rev in (self.candidate, self.reviewed)), denial)
        source = {name: git("show", self.candidate + ":" + name) for name in dict.fromkeys(names)}
        if self.candidate != self.reviewed:
            need(all(raw == git("show", self.reviewed + ":" + name)
                     for name, raw in source.items()), denial)
        return source

    @contextmanager
    def lock(self):
        # The installed Root guard owns both existing locks. Keep its lease
        # in a separate process rather than import operator-controlled code.
        child=subprocess.Popen(["/usr/bin/python3","-I","-B","-u","-c",LOCK_PORT],
            cwd="/",stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            ready,_,_=select.select([child.stdout],[],[],15)
            need(bool(ready) and child.stdout.readline().strip()=="LOCKED","SHARED_LOCK")
            yield child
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
        source = self._reviewed_files(p.SOURCE_FILES, "SOURCE_BYTES")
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
            root_dir(path.parent)
            # The root installer is single-threaded; create the signed mode
            # atomically even under the systemd unit's restrictive umask.
            previous=os.umask(0)
            try:path.mkdir(mode=mode)
            finally:os.umask(previous)
            sync(path.parent)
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
        source = self._reviewed_files(p.TRUSTED_FILES, "SUCCESSOR_SOURCE_BYTES")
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
    is_own=own is not None and directory.name==own['reference']['approval_id']
    names={f.name for f in directory.iterdir()}
    if 'delivery.json' not in names:
        # An undelivered enrollment is not an attempted Root action. Retain
        # its exact evidence digest; never ignore a claim or partial delivery.
        assert not is_own and names=={'enrollment.json','root-plan.lock'}
        staged=store._read(directory/'enrollment.json')
        assert (staged.get('schema_version')=='1.0' and
                staged.get('approval_id')==directory.name and
                staged.get('provider_message_id') is None)
        records[directory.name]={'status':'awaiting_step','records':{
            'enrollment.json':hashlib.sha256(
                w.root_read(directory/'enrollment.json',0o600,maximum=196608)).hexdigest()}}
        continue
    enrollment=store._enrollment(directory)
    plan_status=store.status(approval_id=directory.name)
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
    """Refresh the exact trusted closure while retaining its original authority.

    Historical ten-file scopes pause only the native listener. The fixed
    extended scope also discloses same-container Runtime/MCP reload, reusing
    initial admission's exact identity, journal and actual loaded-health ports.
    """
    @contextmanager
    def lock(self):
        with super().lock() as lease:
            try:yield lease
            finally:
                barrier=getattr(self,"_refresh_barrier",None)
                if barrier is not None:
                    barrier.close();self._refresh_barrier=None

    def _retained(self,plan,*,forward=False):
        """Re-read the original immutable consumed claim; never mint authority."""
        need(plan.reloads_consumers,"REFRESH_CONSUMER_SCOPE_REQUIRED")
        own=getattr(self,"_own_refresh",None)
        row=json.loads(read(self.p.LEDGER/(plan.digest+".intent.json"),0,0o400,maximum=16_000_000))
        need(isinstance(own,dict) and own["scope_sha256"]==plan.digest
             and row["scope"]==plan.scope() and row["scope_sha256"]==plan.digest
             and row["authority_kind"]=="verified_original_teams_plan"
             and row["owner_oid"]==self.p.OWNER_OID
             and row["teams_claim"]==own["reference"]
             and row["own_plan_records"]==getattr(self,"_own_plan_records",None),
             "REFRESH_ORIGINAL_CONSUMER_CLAIM")
        directory=self.p.PRIVATE/own["reference"]["approval_id"]
        root_dir(directory)
        need(row["own_plan_records"]==dict(status="indeterminate",records={
            file.name:self.p.hash_bytes(read(file,0,0o600,maximum=196608))
            for file in sorted(directory.glob("*.json"))}),"REFRESH_ORIGINAL_CLAIM_CHANGED")
        return own["reference"]

    def _journal(self,plan):
        from tools.owner_objective_journal_admission import RetainedJournalAdmission
        reference=self._retained(plan)
        barrier=getattr(self,"_refresh_barrier",None)
        if barrier is None:
            barrier=RetainedJournalAdmission(scope_sha256=plan.digest,reference=reference,
                before=plan.evidence["journal_admission"],require_original_claim=lambda:self._retained(plan))
            self._refresh_barrier=barrier
        need(barrier.scope==plan.digest and barrier.reference==reference,"REFRESH_ORIGINAL_JOURNAL")
        return barrier

    # These shared ports compare exact fixed container/image/config identities
    # and observe the running application; a new subprocess import is not proof.
    def _container(self,name):return InitialAnchorHost._container(self,name)
    def _health(self,name,expected,*,healthy):return InitialAnchorHost._health(self,name,expected,healthy=healthy)
    def _consumer_exact(self,plan,name):return InitialAnchorHost._consumer_exact(self,plan,name)
    def _settle_initial_receipts(self,plan):return None
    def start_consumers(self,plan):return InitialAnchorHost.start_consumers(self,plan)
    def pause_refresh_consumers(self,plan):return InitialAnchorHost.pause(self,plan,forward=False)

    def finish_refresh(self,plan,*,after=True):
        self.start_consumers(plan)
        self.verify_refresh(plan,after=after,healthy=False)
        self._journal(plan).resume()
        self.verify_refresh(plan,after=after,healthy=True)
        self.resume_refresh()
        self._journal(plan).assert_restored()

    def native_observation(self):
        return self._observe_native(REFRESH_PROBE)

    def _observe_native(self, probe):
        own=getattr(self,"_own_refresh",None)
        observed=json.loads(run("/usr/bin/python3","-I","-B","-c",probe,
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

    def _verified_emergency_lineage(self, observed):
        """Bind an existing signed native predecessor to a verified three-file repair.

        This is *technical provenance*, not a signed Owner approval or permission
        to install. The later first-trust release still requires fresh Teams consent.
        Ordinary refresh/maintenance never uses this exceptional reader.
        """
        p = self.p
        root = ROOT_EMERGENCY_LINEAGE
        root_dir(root)
        need(stat.S_IMODE(root.lstat().st_mode) == 0o700,
             "EMERGENCY_LINEAGE_CUSTODY")
        intent_path, result_path = root / "intent.json", root / "result.json"
        intent_raw = read(intent_path, 0, 0o400, maximum=262144)
        result_raw = read(result_path, 0, 0o400, maximum=262144)
        intent, outcome = json.loads(intent_raw), json.loads(result_raw)
        need(set(intent) == {"approval_channel", "created_at_utc", "kind",
                 "native_signed_receipt", "no_provider_mutation",
                 "no_service_restart", "previous_source_sha", "source_sha",
                 "targets"} and
             intent["kind"] == "owner_approved_one_time_out_of_band_root_recovery"
             and intent["approval_channel"] ==
                 "authenticated ChatGPT Owner explicit one-time emergency exception"
             and intent["native_signed_receipt"] is False
             and intent["no_provider_mutation"] is True
             and intent["no_service_restart"] is True
             and set(outcome) == {"completed_at_utc", "native_signed_receipt",
                 "rollback_preimages_retained", "source_sha", "status"}
             and outcome["status"] == "installed_and_native_verified"
             and outcome["native_signed_receipt"] is False
             and outcome["rollback_preimages_retained"] is True
             and outcome["source_sha"] == intent["source_sha"]
             and isinstance(intent["source_sha"], str)
             and re.fullmatch(r"[0-9a-f]{40}", intent["source_sha"])
             and isinstance(intent["previous_source_sha"], str)
             and re.fullmatch(r"[0-9a-f]{40}", intent["previous_source_sha"])
             and intent["source_sha"] != intent["previous_source_sha"]
             and set(observed) == set(p.REFRESH_TARGETS)
             and json.loads(observed[p.CONFIG])["source_sha"] == intent["source_sha"],
             "EMERGENCY_LINEAGE_EXACT_RECORD")
        start = datetime.fromisoformat(intent["created_at_utc"])
        end = datetime.fromisoformat(outcome["completed_at_utc"])
        need(start.tzinfo is not None and end.tzinfo is not None and end >= start,
             "EMERGENCY_LINEAGE_TIME")
        expected = {p.CONFIG, p.REGISTRATION,
                    p.TRUSTED / "tools/owner_objective_root_worker.py"}
        targets = intent["targets"]
        need(isinstance(targets, list) and len(targets) == len(expected),
             "EMERGENCY_LINEAGE_TARGETS")
        targets_by_path = {}
        for target in targets:
            need(isinstance(target, dict) and set(target) ==
                 {"path", "uid", "mode", "before_sha256", "after_sha256"}
                 and isinstance(target["path"], str),
                 "EMERGENCY_LINEAGE_TARGET_FIELDS")
            path = Path(target["path"])
            need(path in expected and path not in targets_by_path
                 and target["uid"] == 0
                 and target["mode"] == oct(p.REFRESH_TARGETS[path][1])
                 and all(isinstance(target[key], str)
                         and re.fullmatch(r"[0-9a-f]{64}", target[key])
                         for key in ("before_sha256", "after_sha256"))
                 and target["before_sha256"] != target["after_sha256"]
                 and (path in (p.CONFIG, p.REGISTRATION)
                      or target["after_sha256"] == p.hash_bytes(observed[path])),
                 "EMERGENCY_LINEAGE_EXACT_FILES")
            targets_by_path[path] = target
        need(set(targets_by_path) == expected, "EMERGENCY_LINEAGE_TARGET_SET")
        changed = {f for f in expected if targets_by_path[f]["after_sha256"] != p.hash_bytes(observed[f])}
        if changed:
            need(changed == {p.CONFIG, p.REGISTRATION}, "EMERGENCY_LINEAGE_EXACT_FILES")
            _verify_policy_transition(p, observed, targets_by_path)
        candidates = []
        for path in p.LEDGER.iterdir():
            match = re.fullmatch(r"([0-9a-f]{64})\.intent\.json", path.name)
            if not match:
                continue
            scope_key = match.group(1)
            row = json.loads(read(path, 0, 0o400, maximum=16_000_000))
            scope = row.get("scope", {})
            if (scope.get("action") != p.REFRESH_ACTION
                    or scope.get("source_sha") != intent["previous_source_sha"]):
                continue
            result = json.loads(read(p.LEDGER / (scope_key + ".result.json"),
                                     0, 0o400))
            if result.get("status") != "refresh_verified":
                continue
            need(row.get("authority_kind") == "verified_original_teams_plan"
                 and isinstance(row.get("teams_claim"), dict)
                 and row.get("owner_oid") == p.OWNER_OID
                 and row.get("scope_sha256") == scope_key
                 and p.hash_bytes(p.canonical(scope)) == scope_key
                 and result.get("scope_sha256") == scope_key,
                 "EMERGENCY_LINEAGE_SIGNED_NATIVE_PARENT")
            from tools.owner_objective_authority_enrollment import reference_fields
            reference_fields(row["teams_claim"])
            files = scope.get("files", [])
            need(isinstance(files, list) and
                 {str(f.get("path")) for f in files if isinstance(f, dict)}
                     == {str(t) for t in p.REFRESH_TARGETS} and
                 len(files) == len(p.REFRESH_TARGETS),
                 "EMERGENCY_LINEAGE_SIGNED_FILE_SET")
            hashes = {Path(f["path"]): f.get("after_sha256") for f in files}
            need(all(hashes[path] ==
                     (targets_by_path[path]["before_sha256"] if path in expected
                      else p.hash_bytes(observed[path]))
                     for path in p.REFRESH_TARGETS),
                 "EMERGENCY_LINEAGE_SIGNED_BEFORE")
            candidates.append(scope_key)
        need(len(candidates) == 1, "EMERGENCY_LINEAGE_UNIQUE_PREDECESSOR")
        return candidates[0], {
            **({str(ADMIN_AUDIT): ADMIN_AUDIT_SHA256} if changed else {}),
            str(intent_path): p.hash_bytes(intent_raw),
            str(result_path): p.hash_bytes(result_raw),
        }

    def _installed_original_anchor(self):
        """Load only the independently installed Root anchor for history proof."""
        import importlib.util
        entry = self.p.active_anchor() / "tools/owner_objective_maintenance_anchor.py"
        # The staged Git-identical module is NOT the installed trust root.
        # Validate the existing installed directory and immutable file before
        # using the same explicit-path loader as first-trust-bootstrap-once.
        read(entry, 0, 0o444, maximum=1_000_000)
        spec = importlib.util.spec_from_file_location(
            "_jason_original_installed_history_anchor", entry)
        need(spec is not None and spec.loader is not None,
             "ORIGINAL_INSTALLED_ANCHOR_LOADER")
        anchor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(anchor)
        need(Path(anchor.__file__) == entry, "ORIGINAL_INSTALLED_ANCHOR_PATH")
        return anchor

    @staticmethod
    def _verify_history_policy(p, before, current, ports, evidence, *, signed_scope):
        historical = before["policy_digest"]
        need(re.fullmatch(r"[0-9a-f]{64}", historical)
             and historical == evidence["policy_digest"]
             == evidence["unchanged_files"][str(p.APPROVAL_POLICY)],
             "INITIAL_HISTORY_POLICY_PIN")
        need(ports["policy_digest"] == current["policy_digest"]
             and current["policy_path"] == str(p.APPROVAL_POLICY)
             and current["policy_digest"] == p.hash_bytes(read(p.APPROVAL_POLICY, 1000, 0o600)),
             "INITIAL_CURRENT_POLICY_PIN")
        # Preserve the original gateway and identity checks even after a
        # separately registered change to the universal approval policy.
        keys = ("gateway_keys", "tenant_id", "owner_oid", "owner_identity_id",
                "requester_identity_id", "authority_db", "bindings_db",
                "activation_path", "operations", "policy_path")
        # The reconstructed Teams plan binds both sides of the upgrade.
        # Compare each registration to its own signed version, including
        # the unchanged controller. The retained decision is verified below.
        need(all(before[key] == current[key] for key in keys)
             and p.registration_for(before)["contracts"] == signed_scope["native_contracts_before"]
             and p.registration_for(current)["contracts"] == signed_scope["native_contracts_after"],
             "INITIAL_HISTORY_TRUST_CHANGED")

    def _initial_teams_predecessor(self, row, *, observed_config=None):
        """Read the original typed Teams history, never mint or reuse authority."""
        # Historical signed Teams verification imports its already installed
        # native transport. An isolated sealed installer omits that namespace;
        # resolve only the existing Root-owned directory before that import.
        root_dir(NATIVE)
        root_dir(NATIVE / "tools")
        sys.path.append(str(NATIVE))
        fixed = self._installed_original_anchor()
        # The signed Teams module imports the historical Root store. Verify
        # and select the installed anchor namespace BEFORE that import, or
        # Python caches the staged store and rightly rejects its identity.
        pins, _ = fixed.verify_anchor()
        from tools import owner_objective_initial_anchor_teams as signed
        p = self.p
        plan, reference = signed.restore_teams_initial_anchor_intent(row)
        need(read(p.LEDGER/(reference["approval_id"]+".initial-teams-consumed.json"),
                  0,0o400,maximum=16_000_000) == p.canonical(row),
             "INITIAL_PREDECESSOR_ORIGINAL_CONSUMPTION")
        # This is historical readback, not a new Teams approval admission.
        # The current Root channel may have migrated to signed Entra Owner;
        # the independent installed Root store still verifies the original
        # Teams decision, immutable scope, Owner binding and terminal result.
        before = json.loads(next(f.before for f in plan.files if f.path == p.CONFIG))
        if observed_config is None or before["policy_digest"] == observed_config["policy_digest"]:
            _, store, ports = fixed.context(p, pins, retained_config=before)
        else:
            # Only a separately registered transition can select the live
            # context. Never retry a failed signature or policy check.
            current, store, ports = fixed.context(p, pins)
            need(current == observed_config, "INITIAL_CURRENT_CONFIG_CHANGED")
            self._verify_history_policy(p, before, current, ports, plan.evidence,
                                        signed_scope=plan.scope())
        owner_raw = read(p.OWNER_POLICY,0,0o444,maximum=32768)
        owner = signed.owner_from(owner_raw)
        need(p.hash_bytes(owner_raw) == plan.evidence["unchanged_files"][str(p.OWNER_POLICY)]
             and ports["current_owner_identity"](owner.tenant,owner.owner_oid) == owner.owner_principal,
             "INITIAL_PREDECESSOR_CURRENT_OWNER")
        original = store._read(store._plan(reference["approval_id"])/"verified-decision.json")
        need(isinstance(original,dict) and isinstance(original.get("signed_envelope"),dict),
             "INITIAL_PREDECESSOR_ORIGINAL_SIGNED_DECISION")
        decision = signed.SignedInitialAnchorDecision(
            store=store,approval_id=reference["approval_id"],
            signed_envelope=original["signed_envelope"],verify_ports=ports,
            clock=lambda:datetime.now(timezone.utc))
        verified, outcome = decision.retained(plan)
        need(verified == reference,"INITIAL_PREDECESSOR_ORIGINAL_TEAMS_CLAIM")
        return plan, reference, outcome

    def _ticket_history_context(self):
        fixed = self._installed_original_anchor()
        pins, p = fixed.verify_anchor()
        name = "tools/owner_objective_ticket_core_release.py"
        need(name in pins["files_sha256"], "TICKET_HISTORY_HANDLER")
        from tools import owner_objective_ticket_core_release as ticket
        need(Path(ticket.__file__) == p.active_anchor() / name, "TICKET_HISTORY_ORIGIN")
        _, store, ports = fixed.context(p, pins)
        return ticket, pins, store, ports

    def _verify_ticket_history(self, row, context):
        """Authenticate a terminal Ticket Core transaction without replaying it."""
        ticket, pins, store, ports = context
        scope = row["scope"]
        need(scope.get("scope_schema_id") == ticket.SCHEMA, "TICKET_HISTORY_SCHEMA")
        if "release_kind" in scope:
            need(scope["release_kind"] in ticket.REPAIR_ARTIFACT_PROFILES, "TICKET_HISTORY_KIND")
            ticket.repair_admission(pins)
            plan, ref = ticket.repair_restore_intent(row)
            decision_type, host_type = ticket.SignedCoreRepairDecision, ticket.CoreRepairHost
        else:
            ticket.admission(pins)
            plan, ref = ticket.restore_intent(row)
            decision_type, host_type = ticket.SignedTicketCoreReleaseDecision, ticket.TicketCoreReleaseHost
        need(plan.owner_policy == read(self.p.OWNER_POLICY, 0, 0o444)
             and ticket.a.owner_from(plan.owner_policy).owner_oid == self.p.OWNER_OID,
             "TICKET_HISTORY_OWNER")
        folder = store._plan(ref["approval_id"])
        need((folder / "root-plan.lock").is_file(), "TICKET_HISTORY_LOCK")
        envelope = store._read(folder / "verified-decision.json")["signed_envelope"]
        decision = decision_type(store=store, approval_id=ref["approval_id"],
            signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
        actual, outcome = decision.retained(plan)
        need(actual == ref and outcome is not None, "TICKET_HISTORY_CLAIM")
        path = self.p.LEDGER / (plan.digest + ".result.json")
        need(path.is_file(), "TICKET_HISTORY_MISSING_RESULT")
        raw = read(path, 0, 0o400)
        terminal = host_type.validate_terminal_result(plan, ref, raw)
        if terminal == "ticket_core_rollback_verified":
            need(outcome["status"] == "verified_rolled_back"
                 and outcome["native_result_sha256"] == self.p.hash_bytes(raw), "TICKET_HISTORY_ROLLBACK")
        else:
            need(terminal == "ticket_core_release_verified" and outcome == ticket.a.native_receipt(plan, ref),
                 "TICKET_HISTORY_RESULT")

    def predecessor(self,observed,*,allow_emergency=False):
        p=self.p
        root_dir(p.LEDGER)
        config=json.loads(observed[p.CONFIG])
        matches=[]
        historical_policy_parent = None
        ticket_context = None
        self._verified_initial_policy_lineage_hashes = {}
        for path in p.LEDGER.iterdir():
            match=re.fullmatch(r"([0-9a-f]{64}).intent.json",path.name)
            if not match:continue
            key=match.group(1)
            row=json.loads(read(path,0,0o400,maximum=16_000_000))
            scope=row["scope"]
            need(row["scope_sha256"]==key and p.hash_bytes(p.canonical(scope))==key,"REFRESH_HISTORY")
            if scope.get("action") == "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER":
                if ticket_context is None:
                    ticket_context = self._ticket_history_context()
                self._verify_ticket_history(row, ticket_context)
                # A Ticket Core receipt can never establish the approval worker predecessor.
                continue
            need(row.get("owner_oid")==p.OWNER_OID,"REFRESH_HISTORY")
            authority_action = scope["action"] == "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY"
            initial_action = scope["action"] == p.INITIAL_ANCHOR_ACTION
            if (scope["action"] not in (p.SUCCESSOR_ACTION,p.REFRESH_ACTION,p.ENROLLMENT_ACTION)
                    and not authority_action and not initial_action):continue
            if initial_action:
                original_teams = row.get("authority_kind") == "verified_original_teams_initial_anchor"
                if original_teams:
                    initial_plan, reference, outcome = self._initial_teams_predecessor(row, observed_config=config)
                else:
                    # Historical MCP records retain their original typed verifier.
                    # Neither family may be relabelled as the other's authority.
                    initial_plan, reference = p.restore_initial_anchor_intent(row)
                    verifier = InitialAnchorHost(p, initial_plan.source_sha, initial_plan.reviewed_sha)
                    verifier._verify_proof(initial_plan, row["signed_owner_proof"],
                        at=datetime.fromisoformat(row["accepted_at"]), consumed_ids=())
                    need(read(verifier._consumed(reference["approval_id"]), 0, 0o400, maximum=16_000_000)
                         == p.canonical(row), "INITIAL_PREDECESSOR_ORIGINAL_CONSUMPTION")
                completed = json.loads(read(p.LEDGER/(key+".result.json"), 0, 0o400))
                if completed["status"] == "initial_anchor_admission_rollback_verified":
                    continue
                if original_teams:
                    need(outcome == dict(status="verified",
                         **{name:reference[name] for name in (
                             "approval_id","plan_fingerprint","step_index","claim_id")},
                         candidate_sha=initial_plan.source_sha,scope_sha256=initial_plan.digest,
                         manifest_sha256=p.initial_anchor_offer(initial_plan)["manifest_sha256"]),
                         "INITIAL_PREDECESSOR_ORIGINAL_TEAMS_TERMINAL")
                ready = json.loads(read(p.LEDGER/(key+".initial-ready.json"), 0, 0o400, maximum=262144))
                need(completed == dict(scope_sha256=key, status="initial_anchor_admission_verified", reference=reference)
                     and set(ready) == {"scope_sha256","reference","status","consumer_readbacks"}
                     and ready["scope_sha256"] == key and ready["reference"] == reference
                     and ready["status"] == "initial_anchor_loaded_verified",
                     "INITIAL_PREDECESSOR_TERMINAL_PROOF")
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
                      "maintenance_enrollment_verified","authority_enrollment_verified",
                      "initial_anchor_admission_verified")):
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
                elif initial_action and not original_teams and key == INITIAL_POLICY_PREDECESSOR:
                    # Original signed intent, consumed proof and terminal
                    # readback have already been authenticated above.
                    historical_policy_parent = (key, entries, initial_plan)
        # Prefer a later exact signed predecessor, if one already exists.
        if not matches and historical_policy_parent is not None:
            key, entries, initial_plan = historical_policy_parent
            _verify_initial_policy_predecessor(p, observed, entries, initial_plan)
            self._verified_initial_policy_lineage_hashes = {
                str(INITIAL_POLICY_AUDIT): INITIAL_POLICY_AUDIT_SHA256}
            matches.append(key)
        self._verified_emergency_lineage_hashes = {}
        if not matches and allow_emergency:
            parent, receipt_hashes = self._verified_emergency_lineage(observed)
            matches.append(parent)
            self._verified_emergency_lineage_hashes = receipt_hashes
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

    def _refresh_image(self,file):
        if os.path.lexists(file.path):
            return read(file.path,file.uid,file.mode)
        need(file.before is None and file.path in
             {self.p.TRUSTED/name for name in self.p.TRUSTED_REFRESH_EXTENSION_FILES},
             "REFRESH_REQUIRED_FILE_MISSING")
        return None

    def _reviewed_component_configuration(self):
        p=self.p
        listings=[git("ls-tree","--name-only",revision,"--",p.RELEASE_COMPONENTS_SOURCE)
                  for revision in (self.candidate,self.reviewed)]
        need(listings[0]==listings[1] and listings[0] in
             (b"",(p.RELEASE_COMPONENTS_SOURCE+"\n").encode()),
             "REFRESH_REVIEWED_CONFIGURATION_PATH")
        if not listings[0]:
            return None
        raw=git("show",self.candidate+":"+p.RELEASE_COMPONENTS_SOURCE)
        need(raw==git("show",self.reviewed+":"+p.RELEASE_COMPONENTS_SOURCE),
             "REFRESH_REVIEWED_CONFIGURATION_BYTES")
        p.reviewed_release_components(raw)
        return raw

    def inspect(self):
        p=self.p
        verify_refresh_review(self.candidate,p)
        need(state(p.UNITS[1])=="active","REFRESH_PATH")
        observed={path:read(path,uid,mode) if os.path.lexists(path) else None
                  for path,(uid,mode) in p.EXTENDED_REFRESH_TARGETS.items()}
        config=json.loads(observed[p.CONFIG])
        prior_names=p.refresh_trusted_files(config)
        need({path for path,raw in observed.items() if raw is not None}==
             {p.TRUSTED/name for name in prior_names}|{p.CONFIG,p.REGISTRATION},
             "REFRESH_EXACT_EXISTING_CLOSURE")
        old=config["source_sha"]
        need(re.fullmatch(r"[0-9a-f]{40}",old),"REFRESH_INSTALLED_SOURCE")
        git("merge-base","--is-ancestor",old,self.candidate)
        need(all(observed[p.TRUSTED/name]==git("show",old+":"+name)
                 for name in prior_names),"REFRESH_INSTALLED_SOURCE_BYTES")
        source = self._reviewed_files(p.TRUSTED_REFRESH_FILES, "REFRESH_REVIEWED_SOURCE_BYTES")
        for name,raw in source.items():compile(raw,name,"exec")
        created=[]
        for directory in p.REFRESH_EXTENSION_DIRECTORIES:
            if os.path.lexists(directory):
                root_dir(directory)
                need(stat.S_IMODE(directory.lstat().st_mode)==0o755,"REFRESH_DIRECTORY_MODE")
            else:
                root_dir(directory.parent)
                created.append(directory)
        components=self._reviewed_component_configuration()
        prior=self.predecessor({path:raw for path,raw in observed.items() if raw is not None})
        unchanged,grants=self.preserved(config)
        unchanged.update(getattr(self, "_verified_initial_policy_lineage_hashes", {}))
        from tools import owner_objective_journal_admission as journal
        expected=json.loads(observed[p.REGISTRATION])
        consumers={name:self._health(name,expected,healthy=True) for name in p.INITIAL_ANCHOR_CONSUMERS}
        evidence=dict(predecessor_scope=prior,policy_digest=config["policy_digest"],
                      unchanged_files=unchanged,native=self.native_observation(),gates=self.gates(),
                      consumer_states=consumers,journal_admission=journal.inspect_before())
        return p.build_refresh_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,grants=grants,evidence=evidence,
            created_directories=tuple(created),release_components_source=components)

    def record_teams_refresh_intent(self,plan,reference):
        # The independently enrolled maintenance port must call this only
        # after SignedRefreshDecision revalidates the retained original
        # signed claim under the native transaction locks.
        p=self.p
        root_dir(p.LEDGER)
        need(stat.S_IMODE(p.LEDGER.stat().st_mode)==0o700,"LEDGER_MODE")
        encode=lambda raw:None if raw is None else base64.b64encode(raw).decode()
        need(getattr(self,"_own_refresh",None)==dict(reference=reference,scope_sha256=plan.digest)
             and isinstance(getattr(self,"_own_plan_records",None),dict),"REFRESH_CLAIM_READBACK_REQUIRED")
        row=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=p.OWNER_OID,
                 authenticated_at=datetime.now(timezone.utc).isoformat(),
                 authority_kind="verified_original_teams_plan",teams_claim=reference,
                 own_plan_records=self._own_plan_records,
                 images=[dict(path=str(f.path),before=encode(f.before),after=encode(f.after))
                         for f in plan.files])
        if plan.release_components_source is not None:
            row["release_components_source"]=encode(plan.release_components_source)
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

    def verify_refresh(self,plan,*,after,healthy=True):
        p=self.p
        need(all(self._refresh_image(f)==(f.after if after else f.before) for f in plan.files),
             "REFRESH_FILE_READBACK")
        for directory in plan.created_directories:
            if after:
                root_dir(directory)
                need(stat.S_IMODE(directory.lstat().st_mode)==0o755,"REFRESH_DIRECTORY_MODE")
            else:
                need(not os.path.lexists(directory),"REFRESH_DIRECTORY_ROLLBACK_READBACK")
        config=json.loads(read(p.CONFIG,0,0o600))
        unchanged,grants=self.preserved(config)
        if str(INITIAL_POLICY_AUDIT) in plan.evidence["unchanged_files"]:
            # Receipt stays immutable across exact apply/rollback/readback.
            unchanged[str(INITIAL_POLICY_AUDIT)] = p.hash_bytes(_read_initial_policy_audit())
        need(unchanged==plan.evidence["unchanged_files"] and grants==plan.grants,
             "REFRESH_PROTECTED_AUTHORITY_CHANGED")
        if plan.reloads_consumers:
            loaded=InitialAnchorHost.verify_consumers(self,plan,after=after,healthy=healthy)
            if after and not healthy:self._refresh_loaded_readback=loaded
        if healthy:
            current=self.native_observation()
            expected=json.loads(p.canonical(plan.evidence["native"]))
            if plan.reloads_consumers:
                # A disclosed reload changes start time only. Container/image/
                # configuration and every unaffected peer stay exact.
                for name in p.INITIAL_ANCHOR_CONSUMERS:
                    expected["peers"][name]["started_at"]=current["peers"][name]["started_at"]
            need(current==expected,"REFRESH_NATIVE_OR_PLAN_CHANGED")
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
        row=dict(scope_sha256=plan.digest,status="refresh_ready_verified")
        if plan.reloads_consumers:
            loaded=getattr(self,"_refresh_loaded_readback",None)
            p.validate_bound_consumer_states({**plan.evidence,"consumer_states":loaded}, maintenance=True)
            row["consumer_readbacks"]=loaded
        write_root(p.LEDGER/(plan.digest+".ready.json"),None,p.canonical(row),0o400)

    def refresh_ready_retained(self,plan):
        path=self.p.LEDGER/(plan.digest+".ready.json")
        if not os.path.lexists(path):return False
        row=json.loads(read(path,0,0o400))
        expected=dict(scope_sha256=plan.digest,status="refresh_ready_verified")
        if plan.reloads_consumers:
            loaded=row.get("consumer_readbacks")
            self.p.validate_bound_consumer_states({**plan.evidence,"consumer_states":loaded}, maintenance=True)
            expected["consumer_readbacks"]=loaded
        need(row==expected,"REFRESH_READY_SCOPE")
        return True

    def rollback_refresh(self,plan):
        need(not self.refresh_ready_retained(plan),"REFRESH_READY_CANNOT_ROLL_BACK")
        observed={f.path:self._refresh_image(f) for f in plan.files}
        need(all(observed[f.path] in (f.before,f.after) for f in plan.files),
             "REFRESH_FOREIGN_ROLLBACK_FILE")
        if (all(observed[f.path]==f.before for f in plan.files)
                and not any(os.path.lexists(path) for path in plan.created_directories)):
            # Restore a possibly paused consumer/barrier without another stop
            # when no Root image changed and the exact original files remain.
            if plan.reloads_consumers:self.finish_refresh(plan,after=False)
            else:
                self.verify_refresh(plan,after=False)
                self.resume_refresh()
            return
        if plan.reloads_consumers:self.pause_refresh_consumers(plan)
        else:self.pause_refresh()
        need(all(self._refresh_image(f)==observed[f.path] for f in plan.files),
             "REFRESH_ROLLBACK_SCOPE_CHANGED")
        for f in reversed(plan.files):
            if observed[f.path]==f.after and f.before!=f.after:
                self.apply_file(self.p.FileChange(f.path,f.uid,f.mode,f.after,f.before))
        for directory in reversed(plan.created_directories):
            if os.path.lexists(directory):
                root_dir(directory)
                need(stat.S_IMODE(directory.lstat().st_mode)==0o755
                     and not any(directory.iterdir()),"REFRESH_FOREIGN_ROLLBACK_DIRECTORY")
                directory.rmdir();sync(directory.parent)
        if plan.reloads_consumers:self.finish_refresh(plan,after=False)
        else:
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
        need(len(images)==len(row["images"]),"REFRESH_RECOVERY_DUPLICATE_IMAGE")
        targets=p.refresh_targets(Path(item["path"]) for item in scope["files"])
        need(set(images)=={str(path) for path in targets},"REFRESH_RECOVERY_EXACT_IMAGES")
        observed={};source={}
        for item in scope["files"]:
            path=Path(item["path"]);uid,mode=targets[path]
            image=images[str(path)]
            observed[path]=(None if image["before"] is None else
                            base64.b64decode(image["before"],validate=True))
            if path not in (p.CONFIG,p.REGISTRATION):
                source[str(path.relative_to(p.TRUSTED))]=base64.b64decode(image["after"],validate=True)
        encoded=row.get("release_components_source")
        components=None if encoded is None else base64.b64decode(encoded,validate=True)
        plan=p.build_refresh_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,
            observed=observed,source=source,grants=tuple(scope["grants_preserved"]),evidence=scope["observed"],
            created_directories=tuple(Path(item["path"]) for item in scope.get("created_directories",())),
            release_components_source=components)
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
        if self.refresh_ready_retained(plan):
            # Revalidate live readback and preserved authority even on recovery.
            if plan.reloads_consumers:
                self.finish_refresh(plan)
            else:
                self.verify_refresh(plan, after=True)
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
        anchor = self._reviewed_files(p.ANCHOR_FILES, "ENROLLMENT_ANCHOR_REVIEW")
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


# Fresh initial trust uses the already installed independent Owner verifier.
# This mode is not reachable through the old anchor or the consumed enrollment.
INITIAL_OWNER_LIB = Path("/usr/local/lib/jason/owner_signed_release.py")
INITIAL_OWNER_LIB_SHA256 = "f50eea90102d9a1de82b3753ec8d0cd225280d385ac7a658ae2c2a303934a0e3"
INITIAL_OWNER_KEY = Path("/etc/jason-owner-release/verified-owner-public-key.json")
INITIAL_FREEZE = Path("/var/lib/jason/openclaw/release-manager/production-deployment-freeze")
INITIAL_NATIVE_HEALTH = """import json,sys,urllib.request,urllib.error
port={'jason-runtime':8080,'jason-mcp-pilot':8000}[sys.argv[1]]
try:r=urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/healthz',timeout=5)
except urllib.error.HTTPError as e:r=e
with r:
 raw=r.read(262145)
 assert 0<len(raw)<=262144
 body=json.loads(raw)
 print(json.dumps({'http_status':r.code,'body':body},sort_keys=True))
"""


# Reuse the installed native journal and live peer verification.
# A rollback restores the old contracts and preserves any late original native
# request, so its readback intentionally does not require that request's state
# to remain equal to the earlier review.
# Fixed historical inputs, not authority for a new deployment. Bind the
# ordered journal, audit bytes, approval references and verified readback
# together. Never accept "latest", caller-selected files or a partial chain.
_INITIAL_HISTORY = """def verify_component_history():
    import stat
    def require(ok):
        if not ok:
            raise PermissionError('INITIAL_COMPONENT_HISTORY_MISMATCH')
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()
    def canonical(obj):
        return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    folder = Path('/var/lib/jason/openclaw/release-manager/root-operator-approvals')
    meta = folder.lstat()
    require(folder.resolve(strict=True) == folder and stat.S_ISDIR(meta.st_mode)
            and meta.st_uid == meta.st_gid == 0 and stat.S_IMODE(meta.st_mode) == 0o700)
    journal_raw = w.root_read(journal, 0o600, maximum=16384)
    require(json.loads(journal_raw) == j and j['outcome'] == 'production_components_verified')
    rows = []
    for rid in ('release-53dc118dd77b76ac', 'release-d81b7d2c66974408', 'release-449ddb77c7ff9521'):
        raw = w.root_read(folder / (rid + '-administrator-led.json'), 0o600, maximum=262144)
        record = json.loads(raw)
        require(record['release_id'] == rid and record['native_eligibility_not_claimed'] is True)
        if not rows:
            require(record['previous_release_id'] == m['release_id'])
            previous = record['previous_readback_sha256']
            packet, message = record['packet_sha256'], record['owner_message_id']
            first_result = record['root_component_readback_sha256']
        else:
            previous = record['original_readback_sha256']
            packet, message = record['review_packet_sha256'], record['owner_teams_message_id']
            if len(rows) == 1:
                require(previous == first_result)
            else:
                prior = record['original_component_readback']
                require(prior['release_id'] == rows[-1][0] and prior['manifest_sha256'] == rows[-1][-1]
                        and digest(canonical(prior)) == previous)
        rows.append([rid, digest(raw), packet, str(message), previous, record['manifest_sha256']])
    live = l.readback._root_read(l.readback.READBACK)
    require(json.loads(live) == effective and effective['release_id'] == rows[-1][0]
            and effective['manifest_sha256'] == rows[-1][-1]
            and record['new_readback_sha256'] == digest(live))
    proof = [m['release_id'], digest(journal_raw), rows, digest(live)]
    require(digest(canonical(proof)) == 'de92aba695e9f4b3a58bb5deb60710c0bc2c10339e68c419bbff4b123dd871ea')
"""
# Only initial inspection and its matching recovery projection may consume
# this evidence. Leave REFRESH_PROBE and the native journal unchanged.
_NATIVE_MATCH = "if j['outcome']=='production_components_verified':assert effective['release_id']==m['release_id']"
need(REFRESH_PROBE.count(_NATIVE_MATCH) == 1, "INITIAL_NATIVE_MATCH_SITE")
# Only the independent successor and trusted-closure refresh review this
# history. The ordinary refresh, enrollment and initial probes remain strict.
# The sealed parent validates the private chain before exposing an observation.
_MAINTENANCE_PROBE = REFRESH_PROBE.replace(_NATIVE_MATCH, """if j['outcome']=='production_components_verified':
        if effective['release_id']!=m['release_id']:
            raw=w.root_read(journal,0o600,maximum=16384)
            if json.loads(raw)!=j or j['release_id']!=m['release_id']:
                raise PermissionError('MAINTENANCE_JOURNAL_CHANGED')
            history=hashlib.sha256(raw).hexdigest()""", 1).replace(
    "try:journal.lstat()", "history=None\ntry:journal.lstat()", 1).replace(
    "dict(effective=effective,", "dict(history=history,effective=effective,", 1)
need(_MAINTENANCE_PROBE.count("history=None") == 1 and _MAINTENANCE_PROBE.count("history=history") == 1,
     "MAINTENANCE_PROBE_HISTORY_SITE")


class MaintenanceRefreshHost(RefreshHost):
    # Only closure refresh may extend the signed native observation. Anchor
    # successors and historical verifiers must retain the prior projection.
    _bind_unsigned_history = False

    def native_observation(self):
        from tools.owner_objective_root_worker import (
            maintenance_history_predecessor, verified_maintenance_history, _HISTORY_LIVE)
        observed = self._observe_native(_MAINTENANCE_PROBE)
        history = observed.pop("history")
        if history is not None:
            observed["administrator_history_sha256"] = verified_maintenance_history(
                observed["staged_release"], history, observed["effective"])
        elif (self._bind_unsigned_history and observed.get("native_intent_present") is False
                and self.p.hash_bytes(self.p.canonical(observed["effective"])) == _HISTORY_LIVE):
            # The unsigned active stage has already passed exact-original and
            # no-intent checks in REFRESH_PROBE. It is not the completed native
            # predecessor of this independently pinned historical readback.
            # Reuse the existing fixed predecessor resolver and original
            # journal commitment; do not substitute the staged candidate ID.
            predecessor = maintenance_history_predecessor(observed["effective"])
            need(predecessor != observed["staged_release"], "MAINTENANCE_HISTORY_STAGE")
            journal = REPO.parent / "transactions" / (predecessor + ".json")
            raw = read(journal, 0, 0o600, maximum=16384)
            observed["administrator_history_sha256"] = verified_maintenance_history(
                predecessor, self.p.hash_bytes(raw), observed["effective"])
            observed["administrator_history_predecessor"] = predecessor
        return observed


_INITIAL_SNAPSHOT = _INITIAL_HISTORY + REFRESH_PROBE.replace(
    _NATIVE_MATCH, "if j['outcome']=='production_components_verified':\n"
    "        if effective['release_id'] != m['release_id']: verify_component_history()", 1)

INITIAL_PROTECTED_NATIVE_PROBE = _INITIAL_SNAPSHOT.split(
    "cfg=json.loads(w.root_read(w.CONFIG,0o600))", 1)[0] + """names=sorted(set(l.co.TARGET_ORDER)|set(l.co.ALWAYS_PROTECTED))
peers={n:l.peer_snapshot(l.required_container(n),n) for n in names}
assert all(row['running'] and not row['oom'] for n,row in peers.items() if n!='jason-pmv4-shadow-gateway')
print(json.dumps(dict(effective=effective,staged_release=m['release_id'],staged_scope=m['scope_sha256'],
                     native_intent_present=started,peers=peers),sort_keys=True))
"""


INITIAL_READONLY_ROOT_STORE_CLASS = """import sys
# Only a proven self-held original V1 execute packet may be read while its
# parent holds the exclusive plan lock. All unrelated plans retain flock.
lock_arg=sys.argv[-1] if len(sys.argv)>1 else ''
OWN_LOCKED_SELF=(lock_arg[len('native-own:'):] if
 lock_arg.startswith('native-own:') else None)
if OWN_LOCKED_SELF=='null':OWN_LOCKED_SELF=None
assert OWN_LOCKED_SELF is None or (
 isinstance(OWN_LOCKED_SELF,str) and len(OWN_LOCKED_SELF)==55
 and OWN_LOCKED_SELF.startswith('planapproval-objective-')
 and all(c in '0123456789abcdef' for c in OWN_LOCKED_SELF[-32:]))
class ReadOnlyStore(RootObjectiveStore):
 @contextmanager
 def _locked(self,path):
  fd=os.open(path/'root-plan.lock',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
  try:
   m=os.fstat(fd)
   assert stat.S_ISREG(m.st_mode) and m.st_uid==m.st_gid==0 and m.st_nlink==1 and stat.S_IMODE(m.st_mode)==0o600
   if path.name==OWN_LOCKED_SELF:
    try: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
    except BlockingIOError:
     # This is a read-only child of the original fixed Root worker. The
     # caller independently checks signed scope and exact worker cgroup.
     assert os.geteuid()==0 and (
      '0::/system.slice/jason-owner-objective-executor.service'
      in Path('/proc/self/cgroup').read_text().splitlines())
   else: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   yield
  finally:os.close(fd)
"""

INITIAL_UNDELIVERED_PLAN_PROBE = """def initial_undelivered_plan(store,directory):
 # Before first delivery, only the original Root enrollment may exist.
 # The original status reader can also have created its owned plan lock.
 names={f.name for f in directory.iterdir()}
 if names not in ({'enrollment.json'},{'enrollment.json','root-plan.lock'}):return None
 if 'root-plan.lock' in names:
  m=(directory/'root-plan.lock').lstat()
  assert stat.S_ISREG(m.st_mode) and m.st_uid==m.st_gid==os.geteuid()
  assert m.st_nlink==1 and stat.S_IMODE(m.st_mode)==0o600
 row=store._read(directory/'enrollment.json')
 steps=row['material']['requests']
 assert isinstance(steps,list) and len(steps)==1
 args=steps[0]['arguments']
 assert row['approval_id']==directory.name and row.get('provider_message_id') is None
 assert row['material']['scope']['allowed_capabilities']==['release.approval.maintenance.refresh']
 assert steps[0]['capability_name']=='release.approval.maintenance.refresh'
 assert args.get('action_id')=='ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR'
 assert args.get('scope_schema_id')=='initial-independent-anchor-admission-v1'
 assert args.get('component_id')=='approval-infrastructure'
 file=directory/'enrollment.json'
 return {'status':'awaiting_step','records':{
  file.name:hashlib.sha256(w.root_read(file,0o600,maximum=196608)).hexdigest()}}
"""

# Only the exact previously verified signed, expired, unclaimed plans may
# enter Root history as revoked. No other revocation relaxes initial trust.
INITIAL_EXACT_REVOKED = {
    "planapproval-objective-628ee65648664fd9d562948d941c745c": (
        "628ee65648664fd9d562948d941c745c6cf2456b24aa392b914bdc18ac7f00c1",
        "93e4673eff3d780fbf44340994c7f421f61909dd"),
    "planapproval-objective-dfed6f08a83b93c6bcc7fc13d2660131": (
        "dfed6f08a83b93c6bcc7fc13d26601311cd4645efe852a6ff36ee664f214e7c8",
        "14acd22172fee71f084b9cce49fe1677f03c3e0b"),
    "planapproval-objective-6e265f2aaee489d981c9534b7213b7dc": (
        "6e265f2aaee489d981c9534b7213b7dcd17ab70b5056c838bea577dbc73b74fc",
        "449fc18de4eff15ce31a144a615ed9630e197f90"),
    "planapproval-objective-c6f4d7952477ae53772c44854e89821e": (
        "c6f4d7952477ae53772c44854e89821edbb688f7eda306975db731ac935c4e82",
        "d5ea1e972d1eb52cf6c5df5d61170af439430f3c"),
    "planapproval-objective-b98276f2afa440947699598a87fbcbcb": (
        "b98276f2afa440947699598a87fbcbcb879ae9caa47c70bcc9f4ec3a13756ff6",
        "b273c64be125ee4a80226a29e921879c00e9c2cf"),
}

INITIAL_EXACT_REVOKED_PROBE = """from datetime import datetime,timezone
from tools.pmv4_teams_objective_admission import canonical

def verified_exact_two_revoked(store,directory,status,auth,machines,cfg):
 if status['state']!='revoked':return False
 pinned={
  'planapproval-objective-628ee65648664fd9d562948d941c745c':(
   '628ee65648664fd9d562948d941c745c6cf2456b24aa392b914bdc18ac7f00c1',
   '93e4673eff3d780fbf44340994c7f421f61909dd'),
  'planapproval-objective-dfed6f08a83b93c6bcc7fc13d2660131':(
   'dfed6f08a83b93c6bcc7fc13d26601311cd4645efe852a6ff36ee664f214e7c8',
   '14acd22172fee71f084b9cce49fe1677f03c3e0b'),
  'planapproval-objective-6e265f2aaee489d981c9534b7213b7dc':(
   '6e265f2aaee489d981c9534b7213b7dcd17ab70b5056c838bea577dbc73b74fc',
   '449fc18de4eff15ce31a144a615ed9630e197f90'),
  'planapproval-objective-c6f4d7952477ae53772c44854e89821e':(
   'c6f4d7952477ae53772c44854e89821edbb688f7eda306975db731ac935c4e82',
   'd5ea1e972d1eb52cf6c5df5d61170af439430f3c'),
  'planapproval-objective-b98276f2afa440947699598a87fbcbcb':(
   'b98276f2afa440947699598a87fbcbcb879ae9caa47c70bcc9f4ec3a13756ff6',
   'b273c64be125ee4a80226a29e921879c00e9c2cf')}
 assert directory.name in pinned
 names={f.name for f in directory.iterdir()}
 assert names=={'root-plan.lock','enrollment.json','verified-decision.json',
                'delivery-claim.json','delivery.json','revoked.json'}
 original=store._read(directory/'enrollment.json')
 proof=store._read(directory/'verified-decision.json')
 marker=store._read(directory/'revoked.json')
 scope=original['material']['scope']
 steps=original['material']['requests']
 assert len(steps)==1 and original['approval_id']==directory.name
 args=steps[0]['arguments']
 assert (args['scope_sha256'],args['candidate_sha'])==pinned[directory.name]
 assert args['component_id']=='approval-infrastructure'
 assert args['action_id']=='ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR'
 assert args['scope_schema_id']=='initial-independent-anchor-admission-v1'
 assert steps[0]['capability_name']=='release.approval.maintenance.refresh'
 assert scope['plan_id']=='plan-'+directory.name
 assert scope['organization_id']=='aot' and scope['allowed_clients']==[]
 assert scope['allowed_capabilities']==['release.approval.maintenance.refresh']
 assert scope['production_allowed'] is True
 cutoff=datetime.fromisoformat(scope['expires_at'])
 assert cutoff.tzinfo is not None and datetime.now(timezone.utc)>=cutoff
 signed=proof['signed_envelope']
 issued=datetime.fromisoformat(signed['issued_at'])
 expires=datetime.fromisoformat(signed['expires_at'])
 verified=datetime.fromisoformat(proof['verified_at'])
 assert all(t.tzinfo is not None for t in (issued,expires,verified))
 assert datetime.fromisoformat(original['staged_at'])<=issued<=verified<expires
 assert verified<=cutoff and auth.authenticate(signed) in machines
 identity=signed['transport_identity'];choice=signed['interaction']
 assert signed['kind']=='conversation.turn' and signed['channel']=='msteams'
 assert identity['microsoft_tenant_id']==cfg['tenant_id']
 assert identity['microsoft_object_id']==cfg['owner_oid']
 assert identity['authentication_assurance']=='botframework-authenticated'
 assert choice['kind']=='approval.submit' and choice['decision']=='approve'
 assert choice['approval_id']==directory.name
 assert choice['selections']=={'card_challenge':original['card_instance_challenge']}
 delivery=store._read(directory/'delivery.json')
 assert delivery['plan_fingerprint']==original['plan_fingerprint']
 assert isinstance(delivery.get('provider_message_id'),str) and bool(delivery['provider_message_id'])
 assert choice['callback_reply_to_id']==delivery['provider_message_id']
 assert choice['channel_response_id']==signed['message_id']
 assert proof['plan_fingerprint']==original['plan_fingerprint']
 assert proof['evidence_sha256']==hashlib.sha256(canonical(
   {k:v for k,v in signed.items() if k!='signature'})).hexdigest()
 evidence={'schema':('root-expired-one-followup-v1' if directory.name=='planapproval-objective-6e265f2aaee489d981c9534b7213b7dc' else 'root-expired-two-exact-cancel-v1'),
     'approval_id':directory.name,
     'scope_sha256':args['scope_sha256'],'candidate_sha':args['candidate_sha'],
     'enrollment_sha256':hashlib.sha256(canonical(original)).hexdigest(),
     'signed_evidence_sha256':proof['evidence_sha256'],
     'owner_id':cfg['owner_identity_id']}
 digest=hashlib.sha256(canonical(evidence)).hexdigest()
 assert marker=={'approval_id':directory.name,'verified_revocation_sha256':digest}
 return True
"""

need(REFRESH_PROBE.count("store=RootObjectiveStore()") == 1, "INITIAL_FIXED_READBACK_PROBE")
INITIAL_READONLY_NATIVE_PROBE = _INITIAL_SNAPSHOT.replace("store=RootObjectiveStore()",
    "import fcntl,stat\nfrom contextlib import contextmanager\n" +
    INITIAL_READONLY_ROOT_STORE_CLASS + INITIAL_UNDELIVERED_PLAN_PROBE +
    INITIAL_EXACT_REVOKED_PROBE + "store=ReadOnlyStore()", 1).replace(
    "    if 'delivery.json' not in names:\n",
    # The original Root stage writes enrollment.json BEFORE it makes the
    # plan lock. Verify exactly that single-file first-trust state first;
    # all other stages still follow their unchanged legacy lock gate.
    "    if names == {'enrollment.json'}:\n"
    "        undelivered=initial_undelivered_plan(store,directory)\n"
    "        assert undelivered is not None\n"
    "        records[directory.name]=undelivered\n"
    "        continue\n"
    "    if 'delivery.json' not in names:\n", 1)
# Require the original signed revocation marker to verify before a historical
# plan can appear as revoked in the initial Root scope snapshot.
_probe_status="    plan_status=store.status(approval_id=directory.name)\n"
need(INITIAL_READONLY_NATIVE_PROBE.count(_probe_status)==1,
     "INITIAL_EXACT_REVOKED_READONLY_PROBE")
INITIAL_READONLY_NATIVE_PROBE=INITIAL_READONLY_NATIVE_PROBE.replace(
    _probe_status,
    _probe_status+"    if plan_status['state']=='revoked':\n"
        "        assert verified_exact_two_revoked(store,directory,plan_status,auth,machines,cfg)\n",
    1)

# The coordinated readback probe assumes its original production scope and
# manifest hashes match. Original signed first trust is a separate target with
# independently hashed scope and manifest; both must be checked distinctly.
_own_scope_test="assert args['scope_sha256']==args['manifest_sha256']==own['scope_sha256']"
need(INITIAL_READONLY_NATIVE_PROBE.count(_own_scope_test)==1,
     "INITIAL_OWN_CLAIM_PROBE_IDENTITY")
INITIAL_READONLY_NATIVE_PROBE = INITIAL_READONLY_NATIVE_PROBE.replace(
    _own_scope_test,
    "assert args['scope_sha256']==own['scope_sha256'] and "
    "args['manifest_sha256']==own['manifest_sha256'] and "
    "args['action_id']=='ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR' and "
    "args['scope_schema_id']=='initial-independent-anchor-admission-v1'",
    1)

INITIAL_SETTLED_NATIVE_PROBE = """import sys,json,hashlib,os,fcntl,stat,re
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
sys.path[:0]=['/usr/local/lib/jason/scoped-backport','/usr/local/lib/jason/owner-objective/trusted']
from tools import owner_objective_root_worker as w
from tools.pmv4_teams_objective_store import RootObjectiveStore
cfg=json.loads(w.root_read(w.CONFIG,0o600))
files=w.verify_code_closure(cfg)
auth,machines=w.gateway_verifier(cfg,files)
""" + INITIAL_READONLY_ROOT_STORE_CLASS + INITIAL_UNDELIVERED_PLAN_PROBE + INITIAL_EXACT_REVOKED_PROBE + """store=ReadOnlyStore();records={}
own=OWN_LOCKED_SELF
own_claim=(json.loads(sys.argv[1]) if len(sys.argv)==2
           and sys.argv[1].startswith('{') else None)
for directory in sorted(store.root.iterdir()):
 if not directory.name.startswith('planapproval-'):continue
 store._plan(directory.name)
 undelivered=initial_undelivered_plan(store,directory)
 if undelivered is not None:
  records[directory.name]=undelivered
  continue
 enrollment=store._enrollment(directory)
 status=store.status(approval_id=directory.name)
 if status['state']=='revoked':
  assert verified_exact_two_revoked(store,directory,status,auth,machines,cfg)
  records[directory.name]={'status':'revoked','records':{
   file.name:hashlib.sha256(w.root_read(file,0o600,maximum=196608)).hexdigest()
   for file in sorted(directory.glob('*.json'))}}
  continue
 if own_claim is not None and directory.name==own_claim['reference']['approval_id']:
  assert status['state']=='indeterminate'
  assert {f.name for f in directory.iterdir()}=={
    'root-plan.lock','enrollment.json','delivery-claim.json',
    'delivery.json','verified-decision.json','claim-0.json'}
  signed=store._read(directory/'verified-decision.json')['signed_envelope']
  claim,outcome=store.historical_native_claim(
    approval_id=directory.name,step_index=0,signed_envelope=signed,
    authenticator=auth,allowed_machine_identities=machines)
  args=claim['step_material']['arguments']
  step=claim['step_material']
  from tools import scoped_backport_coordinated as co
  assert outcome is None
  assert args['scope_sha256']==own_claim['scope_sha256']
  assert args['manifest_sha256']==own_claim['manifest_sha256']
  assert args['action_id']=='ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR'
  assert args['scope_schema_id']=='initial-independent-anchor-admission-v1'
  assert co.teams_reference(claim,capability=step['capability_name'],
     version=step['capability_version'],
     arguments={k:v for k,v in args.items() if k!='native_profile_sha256'})==own_claim['reference']
  continue
 expires=enrollment['material']['scope']['expires_at']
 # An expired unsigned card or a genuinely signed but never-claimed
 # card is historical evidence, not new execution authority. Any native
 # claim, missing Root signature, active card or foreign record stays denied.
 names={f.name for f in directory.iterdir()}
 expired=(isinstance(expires,str) and datetime.fromisoformat(expires).tzinfo is not None
  and datetime.now(timezone.utc)>=datetime.fromisoformat(expires))
 expired_unsigned=(status['state']=='awaiting_step' and expired and names ==
    {'root-plan.lock','enrollment.json','delivery-claim.json','delivery.json'})
 expired_signed=(status['state']=='awaiting_step' and expired and names ==
    {'root-plan.lock','enrollment.json','delivery-claim.json','delivery.json','verified-decision.json'})
 active_signed=(status['state']=='awaiting_step' and directory.name==own
  and not expired and names ==
    {'root-plan.lock','enrollment.json','delivery-claim.json','delivery.json','verified-decision.json'})
 if expired_signed or active_signed:
  from tools.pmv4_teams_objective_admission import canonical
  proof=store._read(directory/'verified-decision.json')
  signed=proof['signed_envelope']
  choice=signed.get('interaction',{})
  identity=signed.get('transport_identity',{})
  verified=datetime.fromisoformat(proof['verified_at'])
  issued=datetime.fromisoformat(signed['issued_at'])
  signed_expiry=datetime.fromisoformat(signed['expires_at'])
  assert all(t.tzinfo is not None for t in (verified,issued,signed_expiry))
  assert datetime.fromisoformat(enrollment['staged_at'])<=issued<=verified<signed_expiry
  assert verified<=datetime.fromisoformat(expires)
  assert auth.authenticate(signed) in machines
  assert signed.get('kind')=='conversation.turn' and signed.get('channel')=='msteams'
  assert identity.get('microsoft_tenant_id')==cfg['tenant_id']
  assert identity.get('microsoft_object_id')==cfg['owner_oid']
  assert identity.get('authentication_assurance')=='botframework-authenticated'
  assert choice.get('kind')=='approval.submit' and choice.get('decision')=='approve'
  assert choice.get('approval_id')==directory.name
  assert choice.get('selections')=={'card_challenge':enrollment['card_instance_challenge']}
  delivery=store._read(directory/'delivery.json')
  assert delivery['plan_fingerprint']==enrollment['plan_fingerprint']
  assert isinstance(delivery.get('provider_message_id'),str) and bool(delivery['provider_message_id'])
  assert choice.get('callback_reply_to_id')==delivery['provider_message_id']
  assert choice.get('channel_response_id')==signed.get('message_id')
  assert proof['plan_fingerprint']==enrollment['plan_fingerprint']
  assert proof['evidence_sha256']==hashlib.sha256(canonical(
    {k:v for k,v in signed.items() if k!='signature'})).hexdigest()
 assert status['state'] in ('verified_complete','verified_not_started','verified_rolled_back') or expired_unsigned or expired_signed or active_signed
 for index,step in enumerate(enrollment['material']['requests']):
  if not os.path.lexists(directory/('claim-'+str(index)+'.json')):continue
  signed=store._read(directory/'verified-decision.json')['signed_envelope']
  claim,outcome=store.historical_native_claim(approval_id=directory.name,step_index=index,
    signed_envelope=signed,authenticator=auth,allowed_machine_identities=machines)
  assert outcome is not None or (status['state'] in ('verified_not_started','verified_rolled_back') and index==status['completed_steps'])
 records[directory.name]={'status':status['state'],'records':{
  file.name:hashlib.sha256(w.root_read(file,0o600,maximum=196608)).hexdigest()
  for file in sorted(directory.glob('*.json'))}}
print(json.dumps(records,sort_keys=True))
"""


def initial_owner_verifier():
    import importlib.util
    raw = read(INITIAL_OWNER_LIB, 0, 0o644)
    need(sha256(raw).hexdigest() == INITIAL_OWNER_LIB_SHA256, "INITIAL_OWNER_VERIFIER_PIN")
    spec = importlib.util.spec_from_file_location("_jason_pinned_initial_owner", INITIAL_OWNER_LIB)
    need(spec is not None and spec.loader is not None, "INITIAL_OWNER_VERIFIER")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module.read_pinned_root_owner_public_key(INITIAL_OWNER_KEY, require_root_owned=True)


# The single, already-executed Owner-authorized recovery; not a general
# exception policy or evidence of a new signed Teams approval.
EXACT_UNIT_BEFORE_SHA256 = "5546ad27ac59340bb051ee2e53d438eabbda09960ad0cd12c6c5ba173667002f"
EXACT_UNIT_AFTER_SHA256 = "0b19812d9d9a11629458750e0b0738c43803ca97dbbc852c34fc6169741a5916"
EXACT_UNIT_RECEIPT_SHA256 = "8dec7f4d523f86f573c8fb2d55bce2d2a6c4f45d65801d3d20703ed667ef2a23"
# This exact prior independently signed admission used the original receipt
# verifier and subsequently restored its verified before-image. Its durable
# records may prove that SAME historical baseline, never authorize execution.
EXACT_UNIT_PRIOR_SOURCE = "1523f3ae71431fb1dbfc36238175be42759e5139"
EXACT_UNIT_PRIOR_SCOPE = "41587d8543567306731e6014f5f2fe20b25c3a63ba5937a4c8aa9efd90bf66d4"
EXACT_UNIT_EVIDENCE = Path("/run/jason-root-unit-exception-20261204")


def original_inflight_initial_signed_id(p):
    """Select the one original Root execute/readback packet; no claim or write.

    Original native/canonical receipt and cgroup validation stays in _settled.
    Without this exact self-binding, a signed plan is misread as foreign while
    the Root worker itself still holds the original plan lock.
    """
    selected = []
    for packet in (p.SPOOL / "requests").iterdir():
        need(packet.name.endswith(".json"), "INITIAL_SIGNED_PACKET_NAME")
        raw = read(packet, 1000, 0o600, maximum=196608, fixed_read=True)
        need(packet.name == sha256(raw).hexdigest() + ".json",
             "INITIAL_SIGNED_PACKET_BYTES")
        message = json.loads(raw)
        need(isinstance(message, dict), "INITIAL_SIGNED_PACKET_OBJECT")
        if message.get("operation") not in ("execute", "readback"):
            continue
        aid = message.get("approval_id")
        need(set(message) == {
            "schema_version", "operation", "approval_id", "step_index",
            "signed_envelope", "observation_id"}
            and message["schema_version"] == "1.0"
            and type(message["step_index"]) is int and message["step_index"] == 0
            and isinstance(aid, str)
            and re.fullmatch(r"planapproval-objective-[0-9a-f]{32}", aid)
            and isinstance(message["signed_envelope"], dict)
            and isinstance(message["observation_id"], str)
            and re.fullmatch(r"[0-9a-f]{32}", message["observation_id"]),
            "INITIAL_SIGNED_PACKET_SHAPE")
        selected.append(aid)
    need(len(selected) <= 1, "INITIAL_SIGNED_PACKET_AMBIGUOUS")
    return selected[0] if selected else None


def _initial_release_channel(denial):
    """Read fresh Root policy at each boundary. Bootstrap permits no legacy defaults."""
    path = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
    try:
        policy = json.loads(read(path, 0, 0o644, maximum=4096))
    except (OSError, ValueError, TypeError) as exc:
        raise PermissionError(denial) from exc
    need(type(policy) is dict and set(policy) == {
        "schema_version", "production_freeze", "release_approval_channel"}
        and policy["schema_version"] == "1.0"
        and policy["production_freeze"] is False
        and policy["release_approval_channel"] in ("legacy_oauth_owner", "signed_teams_owner_only"), denial)
    return policy["release_approval_channel"]


class InitialAnchorHost(RefreshHost):
    """Existing sealed installer, a new exact scope and one fresh original proof.

    Independent Root staging/invocation is still required. No legacy native
    action, terminal confirmation or application setting can invoke this mode.
    """
    def __init__(self, p, candidate, reviewed):
        super().__init__(p, candidate, reviewed)
        self._native_teams_review = False
        self._initial_lock = None
        self._initial_row = None
        self._initial_barrier = None
        self._initial_recovery = False

    def _review_executor_ready(self):
        if state(self.p.UNITS[1]) != "active":
            return False
        executor = state(self.p.UNITS[0])
        if executor == "inactive":
            return True
        # A one-shot service is "activating" while it dispatches its own
        # non-mutating signed-Teams review/preflight. No installer mode receives
        # this allowance, and an unrelated active executor is never accepted.
        if (not self._native_teams_review or self._initial_lock is None
                or os.geteuid() != 0 or executor not in ("activating", "active")):
            return False
        try:
            return ("0::/system.slice/" + self.p.UNITS[0]) in (
                Path("/proc/self/cgroup").read_text().splitlines())
        except OSError:
            return False

    @contextmanager
    def lock(self):
        with super().lock() as guard:
            self._initial_lock = guard
            try:
                yield
            finally:
                if self._initial_barrier is not None:
                    self._initial_barrier.close()
                    self._initial_barrier = None
                self._initial_lock = None

    @staticmethod
    def _verify_native_component_release(effective, consumers):
        """Bind a Root-verified coordinated release to both actual consumers.

        The Root initial-anchor source revision is a distinct authorization
        boundary. A coordinated component release has its own independently
        signed release ID. The most recently released component may be Runtime
        OR MCP: both live identities must match the same protected native
        receipt before accepting either release lineage. This does not
        authorize a future Root trust source or an unrelated release ID.
        """
        required = {"jason-runtime", "jason-mcp-pilot"}
        need(isinstance(effective, dict)
             and effective.get("schema_version") == "3.0"
             and effective.get("status") == "verified_component_release"
             and isinstance(consumers, dict) and set(consumers) == required
             and isinstance(effective.get("components"), dict)
             and set(effective["components"]) ==
                 {"jason-runtime", "jason-mcp-pilot", "jason-teams-gateway"},
             "INITIAL_COMPATIBILITY_RELEASE_SCHEMA")
        need(all(re.fullmatch(r"[0-9a-f]{64}", effective.get(k, "")) is not None
                 for k in ("manifest_sha256", "scope_sha256", "release_policy_sha256")),
             "INITIAL_COMPATIBILITY_RELEASE_REQUIRED")
        for name in sorted(required):
            observed, actual = consumers[name], effective["components"][name]
            need(isinstance(observed, dict) and isinstance(actual, dict)
                 and re.fullmatch(r"[0-9a-f]{40}", observed.get("source_sha", "")) is not None
                 and re.fullmatch(r"[0-9a-f]{64}", observed.get("id", "")) is not None
                 and re.fullmatch(r"sha256:[0-9a-f]{64}", observed.get("image", "")) is not None
                 and actual.get("revision") == observed["source_sha"]
                 and actual.get("container_id") == observed["id"]
                 and actual.get("image_id") == observed["image"],
                 "INITIAL_COMPATIBILITY_EXACT_COMPONENT_BINDING")
        # The signed coordinated receipt may describe an MCP-only release
        # while Runtime retains its earlier independently verified revision.
        # Never accept a release ID not belonging to a LIVE bound consumer.
        need(effective.get("release_id") in {
                 "release-" + consumers[name]["source_sha"][:16]
                 for name in required},
             "INITIAL_COMPATIBILITY_RELEASE_REQUIRED")

    def _detect_fixed_bootstrap_claim(self, pins):
        # The installed one-use Root bootstrap is independently pinned and
        # byte-identical to protected main. It does not pass an own-plan marker.
        # Only that FIXED existing entrypoint may select its one original
        # signed, already-claimed (but uncompleted) Root plan for read-only
        # pre-card observation; it never issues or reissues authority.
        if Path(sys.argv[0]) != Path(
                "/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py"):
            return
        need(os.geteuid()==0,"INITIAL_ROOT_BOOTSTRAP_IDENTITY")
        if not os.path.lexists(self.p.INITIAL_ANCHOR_OFFER):
            return
        offer=json.loads(read(self.p.INITIAL_ANCHOR_OFFER,0,0o444,
                              maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES))
        need(offer.get("candidate_sha")==self.candidate
             and offer.get("reviewed_sha")==self.reviewed
             and offer.get("action_id")==self.p.INITIAL_ANCHOR_ACTION
             and offer.get("scope_schema_id")==self.p.INITIAL_ANCHOR_SCHEMA,
             "INITIAL_FIXED_BOOTSTRAP_OFFER")
        # This projection is exclusively for the original Teams claim whose
        # delivery adds its own retained records after the immutable offer.
        # The Root-selected OAuth route has no such Teams self-claim; leave
        # every historical plan in the ordinary native/settled inspection.
        if _initial_release_channel("INITIAL_FIXED_BOOTSTRAP_CHANNEL") == "legacy_oauth_owner":
            need(getattr(self, "_initial_root_claim", None) is None
                 and getattr(self, "_initial_preflight_own_id", None) is None,
                 "INITIAL_FIXED_BOOTSTRAP_CHANNEL")
            # Signed MCP proof, immutable offer, Root custody, interactive
            # Owner sign-in and locked apply-time rechecks remain mandatory.
            return
        from importlib.util import spec_from_file_location, module_from_spec
        from tools.scoped_backport_coordinated import teams_reference
        from tools.owner_objective_authority_enrollment import reference_fields
        # Reuse the independently pinned ORIGINAL Root authorization and
        # signer context already used by the immutable bootstrap. No staged
        # Root authority or second signer is introduced.
        original=self.p.ANCHOR/"tools/owner_objective_maintenance_anchor.py"
        spec=spec_from_file_location("original_root_firsttrust_inspector",original)
        need(spec is not None and spec.loader is not None,
             "INITIAL_FIXED_BOOTSTRAP_PINNED_LOADER")
        anchor=module_from_spec(spec)
        spec.loader.exec_module(anchor)
        verified,old_plan=anchor.verify_anchor()
        need(verified==pins and old_plan.ANCHOR==self.p.ANCHOR,
             "INITIAL_FIXED_BOOTSTRAP_PINNED_CLOSURE")
        _,store,ports=anchor.context(self.p,pins)
        auth=ports["authenticator"]
        machines=ports["allowed_machine_identities"]
        reviewed=store.reviewed_offer("approval-infrastructure")
        need(isinstance(reviewed,dict)
             and reviewed.get("scope")==offer.get("scope")
             and reviewed.get("profile_sha256") is not None
             and reviewed.get("scope",{}).get("source_sha")==self.candidate,
             "INITIAL_FIXED_BOOTSTRAP_REVIEW")
        matched=[]
        with sqlite3.connect("file:"+str(self.p.APPROVAL_DB)+"?mode=ro",
                             uri=True,timeout=3) as db:
            for directory in store.root.iterdir():
                aid=directory.name
                if (re.fullmatch(r"planapproval-objective-[0-9a-f]{32}",aid)
                        is None or not (directory/"verified-decision.json").is_file()
                        or not (directory/"claim-0.json").is_file()
                        or (directory/"outcome-0.json").exists()):
                    continue
                enrolled=store._read(directory/"enrollment.json")
                steps=enrolled.get("material",{}).get("requests")
                if not isinstance(steps,list) or len(steps)!=1:
                    continue
                args=steps[0].get("arguments",{})
                if (args.get("scope_sha256")!=offer.get("scope_sha256")
                        or args.get("manifest_sha256")!=offer.get("manifest_sha256")
                        or args.get("candidate_sha")!=self.candidate
                        or args.get("rollback_sha")!=offer.get("rollback_sha")
                        or args.get("native_profile_sha256")!=reviewed["profile_sha256"]
                        or args.get("action_id")!=self.p.INITIAL_ANCHOR_ACTION
                        or args.get("scope_schema_id")!=self.p.INITIAL_ANCHOR_SCHEMA
                        or args.get("component_id")!="approval-infrastructure"):
                    continue
                # Canonical PlanScope and native install scope are distinct.
                # Bind the retained full plan to its original canonical row.
                canonical=db.execute(
                    "SELECT material_json FROM universal_plan_requests WHERE approval_id=?",
                    (aid,)).fetchone()
                if canonical is None or json.loads(canonical[0])!=enrolled["material"]:
                    continue
                progress=db.execute(
                    "SELECT state,progress_json FROM universal_plan_progress WHERE approval_id=?",
                    (aid,)).fetchone()
                if progress is None or progress[0]!="indeterminate":
                    continue
                detail=json.loads(progress[1])
                # The original V1 first-trust handler intentionally leaves
                # its signed Root claim pending for the authenticated bootstrap.
                # Canonical readback may classify that exact pending claim as
                # ProviderOutcomeIndeterminate; the immutable claim, signer,
                # before-state and scope are independently checked below.
                need(detail.get("reason_code") in
                     ("native_readback_required","native_verified_receipt_pending",
                      "native_readback_ProviderOutcomeIndeterminate",
                      "native_readback_ObjectiveRootRequestDenied",
                      "native_independent_handoff_pending")
                     and detail.get("completed_steps")==0
                     and detail.get("current_execution_id")==aid+"-0",
                     "INITIAL_FIXED_BOOTSTRAP_CANONICAL")
                signed=store._read(directory/"verified-decision.json")["signed_envelope"]
                claim,outcome=store.historical_native_claim(
                    approval_id=aid,step_index=0,signed_envelope=signed,
                    authenticator=auth,allowed_machine_identities=machines)
                need(outcome is None and claim["step_material"]==steps[0],
                     "INITIAL_FIXED_BOOTSTRAP_SIGNED_CLAIM")
                reference=reference_fields(teams_reference(
                    claim,capability=steps[0]["capability_name"],
                    version=steps[0]["capability_version"],
                    arguments={k:v for k,v in args.items()
                               if k!="native_profile_sha256"}))
                matched.append({"reference":reference,
                                "scope_sha256":args["scope_sha256"],
                                "manifest_sha256":args["manifest_sha256"]})
        need(len(matched)<=1,"INITIAL_FIXED_BOOTSTRAP_AMBIGUOUS")
        if matched:
            self._initial_root_claim=matched[0]

    def native_observation(self):
        own_signed=getattr(self,"_initial_preflight_own_id",None)
        own_claim=getattr(self,"_initial_root_claim",None)
        argv=["/usr/bin/python3","-I","-B","-c",INITIAL_READONLY_NATIVE_PROBE,
              json.dumps(own_claim,sort_keys=True)]
        if own_signed is not None: argv.append("native-own:"+own_signed)
        observed=json.loads(run(*argv,timeout=120))
        original_records=observed.pop("own_plan_records")
        if own_claim is None:
            need(original_records is None,"INITIAL_UNEXPECTED_NATIVE_OWN_PLAN")
        else:
            need(isinstance(original_records,dict)
                 and original_records.get("status")=="indeterminate"
                 and set(original_records.get("records",{}))==
                    {"enrollment.json","delivery-claim.json","delivery.json",
                     "verified-decision.json","claim-0.json"},
                 "INITIAL_EXACT_SIGNED_ROOT_CLAIM")
            self._initial_root_claim_record=original_records
            # The independent probe segregates this exact signed Root claim
            # into own_plan_records. Restore only its verified immutable echo
            # for the existing _settled and before-scope exclusion checks.
            # The latter removes it again before deriving the admission scope.
            records=observed.get("retained_plans")
            own_id=own_claim["reference"]["approval_id"]
            need(isinstance(records,dict) and own_id not in records,
                 "INITIAL_SIGNED_ROOT_CLAIM_DUPLICATE")
            records[own_id]=original_records
        return observed

    @staticmethod
    def clock():
        return datetime.now(timezone.utc)

    def _locked(self):
        need(self._initial_lock is not None and self._initial_lock.poll() is None,
             "INITIAL_SHARED_LOCK_REQUIRED")

    def _container(self, name):
        need(name in self.p.INITIAL_ANCHOR_CONSUMERS, "INITIAL_EXACT_CONSUMER")
        rows = json.loads(run("/usr/bin/docker", "inspect", "--type", "container", name, timeout=20))
        need(isinstance(rows, list) and len(rows) == 1 and rows[0]["Name"] == "/" + name,
             "INITIAL_CONSUMER_IDENTITY")
        row = rows[0]
        env = row["Config"].get("Env") or []
        versions = [value.split("=", 1)[1] for value in env if value.startswith("JASON_SOURCE_REVISION=")]
        need(len(versions) == 1 and re.fullmatch(r"[0-9a-f]{40}", versions[0]),
             "INITIAL_APPLICATION_SOURCE")
        from tools.owner_objective_ticket_core_release import config_fingerprint
        return row, dict(id=row["Id"], image=row["Image"], config_sha256=config_fingerprint(row),
            source_sha=versions[0], running=row["State"]["Running"], started_at=row["State"]["StartedAt"],
            host_pid=row["State"]["Pid"])

    def _health(self, name, expected, *, healthy):
        row, identity = self._container(name)
        need(identity["running"] is True, "INITIAL_RUNNING_CONSUMER")
        raw = run("/usr/bin/docker", "exec", "--user", "1000:1000", row["Id"],
                  "python", "-I", "-B", "-c", INITIAL_NATIVE_HEALTH, name, timeout=15)
        need(len(raw) <= 262144, "INITIAL_HEALTH_BOUND")
        health = json.loads(raw)
        proof = health["body"].get("native_approval")
        need(isinstance(proof, dict) and proof.get("schema_version") == "1.0"
             and proof.get("status") == "ready" and proof.get("workflow_ready") is True
             and type(proof.get("process_id")) is int and proof["process_id"] > 0,
             "INITIAL_LOADED_NATIVE_CONTRACTS_REQUIRED")
        for prefix in ("loaded", "current"):
            need(proof.get(prefix + "_source_sha") == expected["source_sha"]
                 and proof.get(prefix + "_policy_digest") == expected["policy_digest"]
                 and proof.get(prefix + "_approval_policy_digest") == expected["policy_digest"]
                 and proof.get(prefix + "_requester_identity_id") == expected["requester_identity_id"]
                 and proof.get(prefix + "_contracts") == expected["contracts"],
                 "INITIAL_LOADED_NATIVE_REGISTRATION")
        need(proof.get("registered_contracts") == expected["contracts"],
             "INITIAL_REGISTERED_NATIVE_CONTRACTS")
        if "release_components" in expected:
            need(all(proof.get(prefix+"_release_components")==expected["release_components"]
                     for prefix in ("loaded","current")),"INITIAL_LOADED_RELEASE_COMPONENTS")
        if healthy:
            need(health["http_status"] == 200 and health["body"].get("status") == "ok", "INITIAL_PROCESS_HEALTH")
            if name == "jason-runtime":
                need(row["State"].get("Health", {}).get("Status") == "healthy", "INITIAL_RUNTIME_DOCKER_HEALTH")
            else:
                from tools.owner_objective_authority_enrollment import validate_mcp_readiness
                validate_mcp_readiness(self.p.canonical(health["body"]))
        need(self._container(name)[1] == identity, "INITIAL_CONSUMER_CHANGED_DURING_READBACK")
        return dict(identity, application_pid=proof["process_id"])

    @staticmethod
    def _follow_verified_rotations(expected, observed, steps, anchor_config):
        """Accept only a contiguous, uniquely verified Root rotation history.

        Each image must consume the exact previous bytes; a successful
        enrollment alone cannot authorize unrelated later file changes.
        """
        current = dict(expected)
        remaining = {source: list(rows) for source, rows in steps.items()}
        scopes = []
        while current != observed:
            pins = json.loads(current[anchor_config])
            candidates = remaining.get(pins["source_sha"], ())
            need(len(candidates) == 1 and len(scopes) < 32,
                 "INITIAL_VERIFIED_ROTATION_CHAIN_REQUIRED")
            plan = candidates[0]
            need(plan.scope_sha256 not in scopes
                 and plan.before_source == pins["source_sha"],
                 "INITIAL_ROTATION_REPLAY_OR_SOURCE")
            for image in plan.images:
                need(image.path in current and current[image.path] == image.before,
                     "INITIAL_ROTATION_BEFORE_IMAGE")
                current[image.path] = image.after
            need(json.loads(current[anchor_config])["source_sha"] == plan.candidate_source,
                 "INITIAL_ROTATION_AFTER_PIN")
            scopes.append(plan.scope_sha256)
            remaining.pop(plan.before_source)
        need(current == observed and scopes, "INITIAL_ROTATION_CURRENT_STATE")
        return tuple(scopes)

    @staticmethod
    def _reconcile_exact_prior_executor_exception(selected, observed, *, prior_unit_baseline=False):
        """Recognize only the one audited WAL-path repair; never bypass rotation.

        The emergency receipt is NOT a signed Owner release. This comparison
        only restores the signed enrollment's original unit image for historical
        rotation validation. A new, independent signed Teams decision is still
        required before Root admission or any production activation.
        """
        unit = Path("/etc/systemd/system/jason-owner-objective-executor.service")
        if unit not in selected or unit not in observed or selected[unit] == observed[unit]:
            return observed
        need(set(selected) == set(observed), "INITIAL_EXACT_UNIT_EXCEPTION_BOUNDARY")
        before, after = selected[unit], observed[unit]
        marker = b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n"
        added = b"ReadWritePaths=/var/lib/jason/governed-ticket-shared\n"
        need(isinstance(before, bytes) and isinstance(after, bytes)
             and sha256(before).hexdigest() == EXACT_UNIT_BEFORE_SHA256
             and sha256(after).hexdigest() == EXACT_UNIT_AFTER_SHA256
             and before.count(marker) == 1 and added not in before
             and after == before.replace(marker, added + marker, 1),
             "INITIAL_EXACT_UNIT_EXCEPTION_IMAGE")
        evidence = EXACT_UNIT_EVIDENCE
        # /run is volatile. Only an already independently verified, exact
        # historical signed rollback for this enrollment can replace missing
        # volatile evidence. Never fall back on partial or corrupt evidence.
        if prior_unit_baseline and not os.path.lexists(evidence):
            return {**observed, unit: before}
        need(read(evidence / "before.service", 0, 0o600, maximum=8192) == before,
             "INITIAL_EXACT_UNIT_EXCEPTION_BACKUP")
        receipt = read(evidence / "readback.json", 0, 0o600, maximum=8192)
        need(sha256(receipt).hexdigest() == EXACT_UNIT_RECEIPT_SHA256,
             "INITIAL_EXACT_UNIT_EXCEPTION_RECEIPT_DIGEST")
        row = json.loads(receipt)
        need(set(row) == {"action", "after_sha256", "authorization_note",
                          "before_sha256", "effect", "no_service_restart",
                          "status", "time_utc"}
             and row["action"] == "EXACT_ONE_TIME_OWNER_EXCEPTION_ROOT_JOURNAL_PATH"
             and row["before_sha256"] == EXACT_UNIT_BEFORE_SHA256
             and row["after_sha256"] == EXACT_UNIT_AFTER_SHA256
             and row["effect"] == "unit_replacement_and_daemon_reload_only"
             and row["no_service_restart"] is True
             and row["status"] == "unit_and_effective_systemd_readback_verified",
             "INITIAL_EXACT_UNIT_EXCEPTION_RECEIPT_SCOPE")
        # All anchor source/code changes remain subject to the original signed
        # contiguous rotation chain; only this exact prior unit image is masked.
        return {**observed, unit: before}

    def _verified_predecessor_rotation(self, selected, observed, *, prior_unit_baseline=False):
        """Prove authorized later Root trust rotation from the original ledger.

        The verifier is loaded only after validating its independent Root pin.
        A mutable checkout, a receipt without the original intent, or a
        recorded change outside that prior signed rotation never suffices.
        """
        import importlib.util
        import sys
        entry = Path("/usr/local/lib/jason/root-anchor-rotation/tools/owner_objective_anchor_rotation.py")
        trust = Path("/etc/jason-owner-release/root-anchor-rotation-trust.json")
        policy = json.loads(read(trust, 0, 0o400))
        need(set(policy) == {"schema_version", "action", "entry_sha256",
                            "anchor", "pins", "ledger", "listener", "worker"}
             and policy["schema_version"] == "1.0"
             and policy["action"] == "ROTATE-EXACT-ROOT-ANCHOR-CLOSURE"
             and policy["anchor"] == str(self.p.ANCHOR)
             and policy["pins"] == str(self.p.ANCHOR_CONFIG)
             and policy["ledger"] == "/var/lib/jason-owner-release/root-anchor-rotation"
             and policy["entry_sha256"] == sha256(read(entry, 0, 0o444)).hexdigest(),
             "INITIAL_TRUSTED_ROTATION_VERIFIER")
        spec = importlib.util.spec_from_file_location("_jason_verified_prior_rotation", entry)
        need(spec is not None and spec.loader is not None, "INITIAL_ROTATION_MODULE")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        module.verify_enrolled_entry()
        ledger = Path(policy["ledger"])
        root_dir(ledger)
        files = sorted(ledger.glob("*.intent.json"))
        need(0 < len(files) <= 32, "INITIAL_ROTATION_AUDIT_BOUND")
        steps = {}
        for intent_path in files:
            need(re.fullmatch(r"[0-9a-f]{64}\.intent\.json", intent_path.name),
                 "INITIAL_ROTATION_INTENT_NAME")
            identity = intent_path.name[:64]
            row = json.loads(module.root_file(intent_path, mode=0o400, size=16_000_000))
            scope = row["scope"]
            images = tuple(module.Image(
                Path(item["path"]), base64.b64decode(item["before"], validate=True),
                base64.b64decode(item["after"], validate=True), int(item["mode"], 8))
                for item in row["images"])
            plan = module.Plan(scope["source_before"], scope["source_after"],
                               images, scope["root_anchor_file_count"],
                               scope["reviewed_main_source"])
            module.verify_intent(intent_path, identity, allowed_images=images)
            need(plan.scope_sha256 == identity and plan.scope() == scope
                 and scope["reviewed_main_source"] == scope["source_after"]
                 and row["owner_oid"] == self.p.OWNER_OID
                 and row["source"] == "existing_owner_identity_and_native_source_verifier"
                 and row["phase"] == "intent_before_any_root_mutation"
                 and images and images[-1].path == self.p.ANCHOR_CONFIG
                 and len({image.path for image in images}) == len(images)
                 and all(image.path in selected
                         and (image.path == self.p.ANCHOR_CONFIG
                              or (self.p.ANCHOR in image.path.parents
                                  and image.path.suffix == ".py"))
                         and image.mode == (0o400 if image.path == self.p.ANCHOR_CONFIG
                                            else 0o444)
                         for image in images),
                 "INITIAL_ROTATION_ORIGINAL_AUTHORITY_AND_BOUNDARY")
            result = json.loads(module.root_file(
                ledger / (identity + ".result.json"), mode=0o400))
            need(result["scope_sha256"] == identity and result["scope"] == scope
                 and result["status"] in ("verified", "rolled_back_verified",
                                          "interrupted_rollback_verified"),
                 "INITIAL_ROTATION_TERMINAL_PROOF")
            if result["status"] == "verified":
                steps.setdefault(plan.before_source, []).append(plan)
        return self._follow_verified_rotations(
            selected, self._reconcile_exact_prior_executor_exception(
                selected, observed, prior_unit_baseline=prior_unit_baseline),
            steps, self.p.ANCHOR_CONFIG)

    def _completed_enrollment(self, observed, *, prior_unit_baselines=frozenset()):
        p = self.p
        matches = []
        for path in p.LEDGER.glob("*.intent.json"):
            if not re.fullmatch(r"[0-9a-f]{64}\.intent\.json", path.name):
                continue
            row = json.loads(read(path, 0, 0o400, maximum=16_000_000))
            scope = row.get("scope", {})
            if scope.get("action") != p.ENROLLMENT_ACTION:
                continue
            key = path.name.split(".")[0]
            need(row.get("scope_sha256") == key == p.hash_bytes(p.canonical(scope))
                 and row.get("owner_oid") == p.OWNER_OID, "INITIAL_ENROLLMENT_HISTORY")
            result_path = p.LEDGER / (key + ".result.json")
            if not os.path.lexists(result_path):
                continue
            result = json.loads(read(result_path, 0, 0o400))
            if result.get("status") != "maintenance_enrollment_verified":
                continue
            need(result.get("scope_sha256") == key, "INITIAL_ENROLLMENT_RESULT")
            old = EnrollmentHost(p, scope["source_sha"], scope["reviewed_sha"]).retained_enrollment(key)
            selected = {file.path: file.after for file in old.files if file.path in
                        {p.ANCHOR / name for name in p.ANCHOR_FILES} | {p.ANCHOR_CONFIG, p.EXECUTOR_UNIT}}
            if any(observed[path] != raw for path, raw in selected.items()):
                self._verified_predecessor_rotation(
                    selected, {path: observed[path] for path in selected},
                    prior_unit_baseline=key in prior_unit_baselines)
            marker = json.loads(read(p.LEDGER / (key + ".activation-ready.json"), 0, 0o400))
            need(marker == dict(scope_sha256=key, status="maintenance_enrollment_activation_verified"),
                 "INITIAL_COMPLETED_ENROLLMENT_REQUIRED")
            records = {}
            for suffix in ("intent", "phase1-ready", "phase1-result", "activation-started", "activation-ready", "result"):
                record = p.LEDGER / (key + "." + suffix + ".json")
                if os.path.lexists(record):
                    records[record.name] = p.hash_bytes(read(record, 0, 0o400, maximum=16_000_000))
            matches.append((key, records))
        need(len(matches) == 1, "INITIAL_EXACT_SUCCESSFUL_ENROLLMENT")
        return matches[0]

    def _settled(self, expected, *, unchanged=None):
        p = self.p
        self._initial_own_delivery_id = None
        own_delivery_id = None
        own_signed = getattr(self,"_initial_preflight_own_id",None)
        own_claim=getattr(self,"_initial_root_claim",None)
        need(own_claim is None or (
             isinstance(own_claim,dict)
             and set(own_claim)=={"reference","scope_sha256","manifest_sha256"}
             and isinstance(getattr(self,"_initial_root_claim_record",None),dict)),
             "INITIAL_EXACT_SIGNED_ROOT_CLAIM")
        if own_claim is not None:
            # This independent settled probe deliberately excludes the signed
            # original self-claim. Project only that ID out of its expected
            # readback; native_observation and _native_before_own_delivery
            # still require its exact five-file immutable Root echo.
            own_id = own_claim["reference"]["approval_id"]
            need(isinstance(expected, dict), "INITIAL_SIGNED_ROOT_CLAIM_SETTLED")
            expected = {aid: row for aid, row in expected.items() if aid != own_id}
        if own_signed is not None:
            need(self._native_teams_review and self._initial_lock is not None
                 and getattr(self,"_initial_review_rollback",None) is None
                 and re.fullmatch(r"planapproval-objective-[0-9a-f]{32}",own_signed),
                 "INITIAL_OWN_SIGNED_PREFLIGHT_BOUNDARY")
        benign_receipt = None
        benign_receipt_verified = False
        pending = tuple((p.SPOOL / "requests").iterdir())
        need(own_claim is None or not pending,"INITIAL_BOOTSTRAP_QUEUE_BUSY")
        need(not any((p.SPOOL / "staging").iterdir()), "INITIAL_NATIVE_QUEUE_BUSY")
        if pending:
            # Only the in-flight exact original request is normally admitted.
            # One concurrent historical receipt may be present if an expired,
            # signed, *unclaimed* plan is being polled. Prove that exception
            # against the already verified Root/canonical history below.
            need(self._native_teams_review and len(pending) in (1, 2),
                 "INITIAL_NATIVE_QUEUE_BUSY")
            if len(pending) == 2:
                # The exact original prepare review also runs while its own
                # packet remains queued. Its rollback and action are checked
                # below, and the other receipt is independently verified.
                others = []
                for candidate in pending:
                    need(re.fullmatch(r"[0-9a-f]{64}\.json", candidate.name) is not None,
                         "INITIAL_NATIVE_QUEUE_BUSY")
                    raw = read(candidate, 1000, 0o600, maximum=196608, fixed_read=True)
                    need(sha256(raw).hexdigest() == candidate.stem, "INITIAL_NATIVE_QUEUE_BUSY")
                    item = json.loads(raw)
                    if isinstance(item, dict) and item.get("operation") == "receipt":
                        need(benign_receipt is None
                             and set(item) == {"schema_version", "operation",
                                               "approval_id", "step_index",
                                               "signed_envelope", "observation_id"}
                             and item["schema_version"] == "1.0"
                             and isinstance(item["approval_id"], str)
                             and re.fullmatch(r"planapproval-objective-[0-9a-f]{32}",
                                              item["approval_id"]) is not None
                             and type(item["step_index"]) is int and item["step_index"] == 0
                             and isinstance(item["signed_envelope"], dict)
                             and isinstance(item["observation_id"], str)
                             and re.fullmatch(r"[0-9a-f]{32}",
                                              item["observation_id"]) is not None,
                             "INITIAL_NATIVE_QUEUE_BUSY")
                        benign_receipt = item
                    else:
                        others.append(candidate)
                need(benign_receipt is not None and len(others) == 1,
                     "INITIAL_NATIVE_QUEUE_BUSY")
                packet = others[0]
            else:
                packet = pending[0]
            need(re.fullmatch(r"[0-9a-f]{64}\.json", packet.name) is not None,
                 "INITIAL_NATIVE_QUEUE_BUSY")
            raw = read(packet, 1000, 0o600, maximum=196608, fixed_read=True)
            need(sha256(raw).hexdigest() == packet.stem, "INITIAL_NATIVE_QUEUE_BUSY")
            request = json.loads(raw)
            need(isinstance(request, dict) and request.get("schema_version") == "1.0",
                 "INITIAL_NATIVE_QUEUE_BUSY")
            kind = request.get("operation")
            if (kind in ("stage", "deliver")
                    and getattr(self, "_initial_review_rollback", None) is None):
                # The original V1 worker still holds its own packet when it
                # performs read-only preflight. Admit no other packet, release,
                # or signed/claimed action; actual installation still requires
                # an empty queue and an independently signed Owner decision.
                approval_id = request.get("approval_id")
                need(isinstance(approval_id, str) and
                     re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", approval_id),
                     "INITIAL_NATIVE_QUEUE_BUSY")
                if kind == "stage":
                    need(set(request) == {"schema_version", "operation", "approval_id", "material"},
                         "INITIAL_NATIVE_QUEUE_BUSY")
                    material = request["material"]
                else:
                    need(set(request) == {"schema_version", "operation", "approval_id"},
                         "INITIAL_NATIVE_QUEUE_BUSY")
                    enrolled = json.loads(read(p.PRIVATE / approval_id / "enrollment.json", 0, 0o600))
                    need(enrolled.get("approval_id") == approval_id, "INITIAL_NATIVE_QUEUE_BUSY")
                    material = enrolled.get("material")
                offer = json.loads(read(p.INITIAL_ANCHOR_OFFER, 0, 0o444,
                                        maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES))
                pointer = json.loads(read(p.PRIVATE / "review-approval-infrastructure.json",
                                          0, 0o600))
                steps = material.get("requests") if isinstance(material, dict) else None
                scope = material.get("scope") if isinstance(material, dict) else None
                step = steps[0] if isinstance(steps, list) and len(steps) == 1 else None
                args = step.get("arguments") if isinstance(step, dict) else None
                need(isinstance(args, dict) and isinstance(scope, dict)
                     and scope.get("plan_id") == "plan-" + approval_id
                     and scope.get("allowed_capabilities") == ["release.approval.maintenance.refresh"]
                     and step.get("capability_name") == "release.approval.maintenance.refresh"
                     and step.get("capability_version") == "1.0.0"
                     and offer.get("action_id") == p.INITIAL_ANCHOR_ACTION
                     and offer.get("scope_schema_id") == p.INITIAL_ANCHOR_SCHEMA
                     and offer.get("candidate_sha") == self.candidate
                     and offer.get("reviewed_sha") == self.reviewed
                     and args.get("action_id") == p.INITIAL_ANCHOR_ACTION
                     and args.get("scope_schema_id") == p.INITIAL_ANCHOR_SCHEMA
                     and args.get("component_id") == "approval-infrastructure"
                     and args.get("candidate_sha") == self.candidate
                     and args.get("rollback_sha") == offer.get("rollback_sha")
                     and args.get("scope_sha256") == offer.get("scope_sha256")
                     and args.get("manifest_sha256") == offer.get("manifest_sha256")
                     and pointer == {"component_id": "approval-infrastructure",
                                     "profile_sha256": args.get("native_profile_sha256")},
                     "INITIAL_NATIVE_QUEUE_BUSY")
                if kind == "deliver":
                    own_delivery_id = approval_id
            elif (own_signed is not None and kind in ("execute","readback")):
                need(set(request) == {"schema_version","operation","approval_id",
                     "step_index","signed_envelope","observation_id"}
                     and request["approval_id"] == own_signed
                     and type(request["step_index"]) is int
                     and request["step_index"] == 0
                     and isinstance(request["signed_envelope"],dict)
                     and isinstance(request.get("observation_id"),str)
                     and re.fullmatch(r"[0-9a-f]{32}",request["observation_id"]),
                     "INITIAL_NATIVE_QUEUE_BUSY")
                original_signed = json.loads(read(p.PRIVATE / own_signed /
                    "verified-decision.json",0,0o600))
                need(request["signed_envelope"] == original_signed["signed_envelope"],
                     "INITIAL_NATIVE_QUEUE_BUSY")
            else:
                need(request.get("component_id") == "approval-infrastructure"
                     and isinstance(request.get("observation_id"), str)
                     and re.fullmatch(r"[0-9a-f]{32}", request["observation_id"]) is not None,
                     "INITIAL_NATIVE_QUEUE_BUSY")
                if getattr(self, "_initial_review_rollback", None) is None:
                    need(set(request) == {"schema_version", "operation", "component_id",
                         "observation_id"} and kind == "review",
                         "INITIAL_NATIVE_QUEUE_BUSY")
                else:
                    need(set(request) == {"schema_version", "operation", "component_id",
                         "candidate_sha", "reviewed_sha", "rollback_sha", "action_id",
                         "scope_schema_id", "observation_id"}
                         and kind == "prepare"
                         and request["candidate_sha"] == self.candidate
                         and request["reviewed_sha"] == self.reviewed
                         and request["rollback_sha"] == self._initial_review_rollback
                         and request["action_id"] == p.INITIAL_ANCHOR_ACTION
                         and request["scope_schema_id"] == p.INITIAL_ANCHOR_SCHEMA,
                         "INITIAL_NATIVE_QUEUE_BUSY")
        argv=["/usr/bin/python3", "-I", "-B", "-c", INITIAL_SETTLED_NATIVE_PROBE]
        if own_claim is not None: argv.append(json.dumps(own_claim,sort_keys=True))
        elif own_signed is not None: argv.append("native-own:"+own_signed)
        records = json.loads(run(*argv, timeout=120))
        need(records == expected, "INITIAL_NATIVE_CLAIM_OR_OUTCOME_CHANGED")
        native_names = set(p.CAPABILITIES.values())
        with sqlite3.connect("file:" + str(p.APPROVAL_DB) + "?mode=ro", uri=True, timeout=3) as db:
            rows = db.execute("SELECT q.approval_id,q.material_json,g.state,g.progress_json,o.proposal_json "
                "FROM universal_plan_requests q LEFT JOIN universal_plan_progress g ON g.approval_id=q.approval_id "
                "LEFT JOIN plan_proposals o ON o.approval_id=q.approval_id").fetchall()
            seen = set()
            for approval_id, raw, phase, progress, proposal_raw in rows:
                material = json.loads(raw)
                requests = material.get("requests")
                need(isinstance(requests, list) and 1 <= len(requests) <= 32
                     and all(isinstance(step, dict) and isinstance(step.get("capability_name"), str)
                             and isinstance(step.get("arguments"), dict) for step in requests),
                     "INITIAL_CANONICAL_PLAN_MATERIAL")
                request_names = {step["capability_name"] for step in requests}
                native = approval_id in records or bool(request_names & native_names) or any(
                    "native_profile_sha256" in step["arguments"] for step in requests)
                if not native:
                    # Ordinary business approvals keep their own original lifecycle.
                    continue
                if own_claim is not None and approval_id==own_claim["reference"]["approval_id"]:
                    # The original Root probe verified the exact signed claim,
                    # with no outcome, and excluded only this immutable self
                    # record. Canonical approval, grant and step must agree.
                    need(approval_id not in records and proposal_raw is not None
                         and phase=="indeterminate" and progress is not None
                         and json.loads(progress).get("reason_code") in
                             ("native_readback_required","native_verified_receipt_pending",
                              "native_readback_ProviderOutcomeIndeterminate",
                              "native_readback_ObjectiveRootRequestDenied",
                              "native_independent_handoff_pending")
                         and isinstance(material,dict) and len(requests)==1
                         and requests[0]["arguments"].get("scope_sha256")==
                             own_claim["scope_sha256"]
                         and requests[0]["arguments"].get("manifest_sha256")==
                             own_claim["manifest_sha256"]
                         and db.execute("SELECT 1 FROM universal_plan_step_results "
                                        "WHERE approval_id=? LIMIT 1",
                                        (approval_id,)).fetchone() is None,
                         "INITIAL_EXACT_SIGNED_ROOT_CLAIM")
                    retained=json.loads(read(p.PRIVATE / approval_id /
                                             "verified-decision.json",0,0o600))
                    receipts=db.execute("SELECT response_json FROM approval_decision_receipts "
                                        "WHERE approval_id=?",(approval_id,)).fetchall()
                    grants=db.execute("SELECT plan_id,approver,fingerprint,scope_json,decided_at "
                                      "FROM plan_grants WHERE approval_id=?",
                                      (approval_id,)).fetchall()
                    rec=json.loads(receipts[0][0]) if len(receipts)==1 else {}
                    grant=grants[0] if len(grants)==1 else ()
                    proposal=json.loads(proposal_raw)
                    cutoff=datetime.fromisoformat(proposal["scope"]["expires_at"])
                    need(len(grant)==5 and cutoff.tzinfo is not None
                         and rec.get("approval_id")==approval_id
                         and rec.get("decision")=="approve"
                         and rec.get("channel")=="microsoft_teams"
                         and rec.get("authentication_evidence_hash")==retained["evidence_sha256"]
                         and rec.get("channel_response_id")==retained["signed_envelope"]["message_id"]
                         and grant[0]=="plan-"+approval_id
                         and grant[1]==rec.get("approver_identity_id")
                         and grant[2]==retained["plan_fingerprint"]
                         and json.loads(grant[3])==proposal["scope"]
                         and datetime.fromisoformat(grant[4])<=cutoff
                         and datetime.fromisoformat(rec["decided_at"])<=cutoff,
                         "INITIAL_EXACT_SIGNED_ROOT_CLAIM")
                    seen.add(approval_id)
                    continue
                need(approval_id in records and proposal_raw is not None, "INITIAL_NATIVE_ROOT_COUNTERPART_REQUIRED")
                proposal = json.loads(proposal_raw)
                need(proposal.get("approval_id") == approval_id and
                     set(proposal.get("scope", {}).get("allowed_capabilities", ())) == request_names
                     and request_names <= native_names, "INITIAL_VERIFIED_NATIVE_IDENTITIES")
                seen.add(approval_id)
                if records[approval_id]["status"] == "revoked":
                    pinned = INITIAL_EXACT_REVOKED.get(approval_id)
                    root_plan = json.loads(read(p.PRIVATE / approval_id /
                                               "enrollment.json", 0, 0o600))
                    progress_doc = json.loads(progress) if progress else {}
                    retained = json.loads(read(p.PRIVATE / approval_id /
                                               "verified-decision.json", 0, 0o600))
                    receipts = db.execute("SELECT response_json FROM approval_decision_receipts "
                                          "WHERE approval_id=?", (approval_id,)).fetchall()
                    grants = db.execute("SELECT plan_id,approver,fingerprint,scope_json,decided_at "
                                        "FROM plan_grants WHERE approval_id=?", (approval_id,)).fetchall()
                    receipt = json.loads(receipts[0][0]) if len(receipts) == 1 else {}
                    grant = grants[0] if len(grants) == 1 else ()
                    expiry = datetime.fromisoformat(proposal["scope"]["expires_at"])
                    need(pinned is not None and phase == "denied"
                         and progress_doc.get("reason_code") ==
                             "owner_revoked_exact_expired_unclaimed"
                         and progress_doc.get("completed_steps") == 0
                         and root_plan.get("material") == material
                         and len(requests) == 1
                         and (requests[0]["arguments"].get("scope_sha256"),
                              requests[0]["arguments"].get("candidate_sha")) == pinned
                         and len(grant) == 5 and expiry.tzinfo is not None
                         and receipt.get("approval_id") == approval_id
                         and receipt.get("decision") == "approve"
                         and receipt.get("channel") == "microsoft_teams"
                         and receipt.get("authentication_evidence_hash") ==
                             retained["evidence_sha256"]
                         and receipt.get("channel_response_id") ==
                             retained["signed_envelope"]["message_id"]
                         and grant[0] == "plan-" + approval_id
                         and grant[1] == receipt.get("approver_identity_id")
                         and grant[2] == retained["plan_fingerprint"]
                         and json.loads(grant[3]) == proposal["scope"]
                         and datetime.fromisoformat(grant[4]) <= expiry
                         and datetime.fromisoformat(receipt["decided_at"]) <= expiry
                         and set(records[approval_id]["records"]) ==
                             {"enrollment.json", "verified-decision.json",
                              "delivery-claim.json", "delivery.json", "revoked.json"}
                         and all(db.execute("SELECT 1 FROM " + table +
                                            " WHERE approval_id=? LIMIT 1",
                                            (approval_id,)).fetchone() is None
                                 for table in ("approval_continuation_claims",
                                               "universal_plan_step_results")),
                         "INITIAL_EXACT_REVOKED_CANONICAL_TERMINAL")
                    continue
                if records[approval_id]["status"] == "awaiting_step":
                    # Retain the original expired plan verbatim. No consent,
                    # native claim, mutation, or synthetic denial is inferred.
                    original = json.loads(read(p.PRIVATE / approval_id / "enrollment.json", 0, 0o600))
                    expiry = original["material"]["scope"]["expires_at"]
                    cutoff = datetime.fromisoformat(expiry)
                    # The original first delivery creates its Root receipt
                    # after preflight. A failed, never-delivered original plan
                    # remains immutable and becomes nonblocking only on expiry.
                    now = datetime.now(timezone.utc)
                    names = set(records[approval_id]["records"])
                    expired_unsigned = (phase == "awaiting_approval" and
                        now >= cutoff and names ==
                        {"enrollment.json", "delivery-claim.json", "delivery.json"})
                    own_unsigned_delivery = (phase == "awaiting_approval" and
                        own_delivery_id == approval_id and now < cutoff and
                        names == {"enrollment.json"})
                    expired_undelivered = (phase == "blocked" and now >= cutoff
                        and names == {"enrollment.json"} and progress is not None
                        and json.loads(progress).get("reason_code") ==
                            "approval_delivery_ObjectiveRootRequestDenied")
                    expired_signed_unclaimed = (
                        now >= cutoff and progress is not None
                        and ((phase == "indeterminate" and
                              json.loads(progress).get("reason_code") ==
                              "native_verified_receipt_pending") or
                             (phase == "blocked" and
                              json.loads(progress).get("reason_code") ==
                              "decision_validation_OperationalError"))
                        and names == {"enrollment.json", "delivery-claim.json",
                                     "delivery.json", "verified-decision.json"})
                    # The canonical continuation retries an unstarted native
                    # step while indeterminate. Only its exact denied-readback
                    # reason may reuse this still-valid, signed, unclaimed self;
                    # all scope, no-effect and original before-state checks stay.
                    active_signed_unclaimed = (
                        own_signed == approval_id and now < cutoff
                        and progress is not None
                        and (phase == "running" or (phase == "indeterminate"
                             and json.loads(progress).get("reason_code") ==
                                 "native_readback_ObjectiveRootRequestDenied"))
                        and names == {"enrollment.json","delivery-claim.json",
                                     "delivery.json","verified-decision.json"}
                        and json.loads(progress).get("completed_steps") == 0
                        and json.loads(progress).get("current_execution_id") ==
                            approval_id + "-0"
                        and requests[0]["arguments"].get("scope_sha256") ==
                            getattr(self,"_initial_preflight_scope",None)
                        and original["material"]["requests"] == requests)
                    if expired_signed_unclaimed or active_signed_unclaimed:
                        # Root's isolated probe verified the original Ed25519
                        # signature and exact no-claim file closure above.
                        # Match its immutable human decision against the
                        # canonical receipt and grant; expiry grants no write.
                        retained = json.loads(read(p.PRIVATE / approval_id /
                                                  "verified-decision.json", 0, 0o600))
                        receipt = db.execute("SELECT response_json FROM approval_decision_receipts "
                                             "WHERE approval_id=?", (approval_id,)).fetchall()
                        grants = db.execute("SELECT plan_id,approver,fingerprint,scope_json,decided_at "
                                            "FROM plan_grants WHERE approval_id=?",
                                            (approval_id,)).fetchall()
                        original_receipt = json.loads(receipt[0][0]) if len(receipt) == 1 else {}
                        grant = grants[0] if len(grants) == 1 else ()
                        need(cutoff.tzinfo is not None
                             and expiry == proposal["scope"]["expires_at"]
                             and original_receipt.get("approval_id") == approval_id
                             and original_receipt.get("decision") == "approve"
                             and original_receipt.get("channel") == "microsoft_teams"
                             and original_receipt.get("authentication_evidence_hash") ==
                                 retained["evidence_sha256"]
                             and original_receipt.get("channel_response_id") ==
                                 retained["signed_envelope"]["message_id"]
                             and retained["plan_fingerprint"] == original["plan_fingerprint"]
                             and len(grant) == 5 and grant[0] == "plan-" + approval_id
                             and grant[1] == original_receipt.get("approver_identity_id")
                             and grant[2] == retained["plan_fingerprint"]
                             and json.loads(grant[3]) == proposal["scope"]
                             and datetime.fromisoformat(grant[4]) <= cutoff
                             and datetime.fromisoformat(original_receipt["decided_at"]) <= cutoff,
                             "INITIAL_EXPIRED_SIGNED_UNCLAIMED_PROOF")
                        if active_signed_unclaimed:
                            need(original["material"]["scope"] == proposal["scope"]
                                 and original["material"]["requests"] == requests
                                 and requests[0]["arguments"]["action_id"] ==
                                     p.INITIAL_ANCHOR_ACTION
                                 and requests[0]["arguments"]["scope_schema_id"] ==
                                     p.INITIAL_ANCHOR_SCHEMA
                                 and receipt[0] is not None
                                 and grant[4] is not None,
                                 "INITIAL_OWN_SIGNED_EXACT_SCOPE")
                        if benign_receipt is not None and benign_receipt["approval_id"] == approval_id:
                            need(benign_receipt["signed_envelope"] == retained["signed_envelope"],
                                 "INITIAL_NATIVE_QUEUE_BUSY")
                            benign_receipt_verified = True
                        for table in ("approval_continuation_claims", "universal_plan_step_results"):
                            need(db.execute("SELECT 1 FROM " + table +
                                            " WHERE approval_id=? LIMIT 1",
                                            (approval_id,)).fetchone() is None,
                                 "INITIAL_EXPIRED_SIGNED_UNCLAIMED_PROOF")
                        continue
                    need(expiry == proposal["scope"]["expires_at"]
                         and cutoff.tzinfo is not None
                         and (expired_unsigned or own_unsigned_delivery or expired_undelivered),
                         "INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE")
                    for table in ("approval_decision_receipts", "plan_grants",
                                  "approval_continuation_claims", "universal_plan_step_results"):
                        need(db.execute("SELECT 1 FROM " + table +
                                        " WHERE approval_id=? LIMIT 1",
                                        (approval_id,)).fetchone() is None,
                             "INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE")
                    continue
                if records[approval_id]["status"] == "verified_rolled_back":
                    # The installed Root store independently authenticated the
                    # original signed claim and verified its immutable rollback
                    # receipt above. A rollback is terminal, never a success or
                    # reusable authorization. Require the canonical failed step
                    # and exact original signed approval to agree with Root.
                    result = db.execute(
                        "SELECT execution_id,result_json FROM universal_plan_step_results "
                        "WHERE approval_id=?", (approval_id,)).fetchall()
                    receipt = db.execute(
                        "SELECT response_json FROM approval_decision_receipts "
                        "WHERE approval_id=?", (approval_id,)).fetchall()
                    grant = db.execute(
                        "SELECT plan_id,approver,fingerprint,scope_json,decided_at "
                        "FROM plan_grants WHERE approval_id=?", (approval_id,)).fetchall()
                    progress_doc = json.loads(progress) if progress else {}
                    expiry = datetime.fromisoformat(proposal["scope"]["expires_at"])
                    original = json.loads(read(p.PRIVATE / approval_id /
                                               "enrollment.json", 0, 0o600))
                    retained = json.loads(read(p.PRIVATE / approval_id /
                                               "verified-decision.json", 0, 0o600))
                    decision = json.loads(receipt[0][0]) if len(receipt) == 1 else {}
                    step = json.loads(result[0][1]) if len(result) == 1 else {}
                    row = grant[0] if len(grant) == 1 else ()
                    names = set(records[approval_id]["records"])
                    execution = approval_id + "-0"
                    need(phase == "blocked" and progress_doc.get("reason_code") ==
                             "native_verified_rolled_back"
                         and progress_doc.get("completed_steps") == 0
                         and progress_doc.get("current_execution_id") == execution
                         and len(requests) == 1 and expiry.tzinfo is not None
                         and datetime.now(timezone.utc) >= expiry
                         and original.get("approval_id") == approval_id
                         and original.get("material") == material
                         and proposal["scope"]["expires_at"] ==
                             original["material"]["scope"]["expires_at"]
                         and {"enrollment.json", "verified-decision.json",
                              "claim-0.json", "rolled-back-0.json"} <= names
                         and not ({"outcome-0.json", "not-started-0.json"} & names)
                         and len(result) == 1 and result[0][0] == execution
                         and step.get("execution_id") == execution
                         and step.get("status") == "failed"
                         and step.get("stage") == "failed"
                         and len(receipt) == 1
                         and decision.get("approval_id") == approval_id
                         and decision.get("decision") == "approve"
                         and decision.get("channel") == "microsoft_teams"
                         and decision.get("authentication_evidence_hash") ==
                             retained.get("evidence_sha256")
                         and decision.get("channel_response_id") ==
                             retained.get("signed_envelope", {}).get("message_id")
                         and len(row) == 5 and row[0] == "plan-" + approval_id
                         and row[1] == decision.get("approver_identity_id")
                         and row[2] == original.get("plan_fingerprint")
                         and json.loads(row[3]) == proposal["scope"]
                         and datetime.fromisoformat(row[4]) <= expiry
                         and datetime.fromisoformat(decision["decided_at"]) <= expiry
                         and db.execute("SELECT 1 FROM approval_continuation_claims "
                                        "WHERE approval_id=? LIMIT 1",
                                        (approval_id,)).fetchone() is None,
                         "INITIAL_ROLLBACK_CANONICAL_TERMINAL")
                    continue
                if phase in ("completed", "denied"):
                    continue
                need(phase == "blocked" and json.loads(progress).get("reason_code") == "native_expired_verified_not_started"
                     and records[approval_id]["status"] == "verified_not_started",
                     "INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE")
            # A card delivered by the ORIGINAL Root worker can be retained
            # even if the canonical issuer never committed its plan. Once
            # expired, such a card is inert ONLY when both stores prove that
            # it has no signed decision, claim, grant, or execution record.
            # Keep the immutable Root evidence; never reconstruct authority.
            for approval_id in set(records) - seen:
                snapshot = records[approval_id]
                names = {"enrollment.json", "delivery-claim.json", "delivery.json"}
                directory = p.PRIVATE / approval_id
                need(snapshot["status"] == "awaiting_step"
                     and set(snapshot["records"]) == names
                     and {item.name for item in directory.iterdir()} ==
                         names | {"root-plan.lock"}, "INITIAL_ORPHAN_NATIVE_EFFECT")
                raw = {name: read(directory / name, 0, 0o600) for name in names}
                need(all(p.hash_bytes(raw[name]) == snapshot["records"][name]
                         for name in names), "INITIAL_ORPHAN_ROOT_BYTES_CHANGED")
                enrollment, claimed, delivered = (
                    json.loads(raw[name]) for name in
                    ("enrollment.json", "delivery-claim.json", "delivery.json"))
                scope = enrollment["material"]["scope"]
                steps = enrollment["material"]["requests"]
                from tools.pmv4_teams_objective_admission import plan_digest
                need(set(enrollment) == {
                    "schema_version", "approval_id", "plan_fingerprint",
                    "material", "card_instance_challenge",
                    "provider_message_id", "staged_at"}
                    and enrollment["schema_version"] == "1.0"
                    and enrollment["approval_id"] == approval_id
                    and enrollment["provider_message_id"] is None
                    and enrollment["plan_fingerprint"] ==
                        plan_digest(enrollment["material"])
                    and isinstance(steps, list) and len(steps) == 1,
                    "INITIAL_ORPHAN_ORIGINAL_ENROLLMENT")
                step = steps[0]
                need(scope.get("plan_id") == "plan-" + approval_id
                     and scope.get("organization_id") == "aot"
                     and scope.get("allowed_clients") == []
                     and scope.get("production_allowed") is True
                     and _orphan_policy_matches(
                         scope.get("policy_digest"), json.loads(read(p.CONFIG, 0, 0o600))["policy_digest"],
                         snapshot["records"]["enrollment.json"], unchanged)
                     and scope.get("allowed_capabilities") ==
                         [step.get("capability_name")]
                     and step.get("capability_name") in native_names
                     and step.get("principal_id") == p.SERVICE
                     and step.get("organization_id") == "aot"
                     and step.get("requester_kind") == "service"
                     and step.get("client_id") is None
                     and step.get("approval_present") is False
                     and step.get("authority_allowed") is False,
                     "INITIAL_ORPHAN_EXACT_NATIVE_SERVICE")
                staged = datetime.fromisoformat(enrollment["staged_at"])
                delivered_at = datetime.fromisoformat(claimed["claimed_at"])
                expired_at = datetime.fromisoformat(scope["expires_at"])
                need(all(t.tzinfo is not None for t in
                         (staged, delivered_at, expired_at))
                     and staged <= delivered_at <= expired_at <=
                         datetime.now(timezone.utc)
                     and set(claimed) == {"claimed_at", "plan_fingerprint"}
                     and set(delivered) == {"provider_message_id", "plan_fingerprint"}
                     and claimed["plan_fingerprint"] ==
                         delivered["plan_fingerprint"] == enrollment["plan_fingerprint"]
                     and isinstance(delivered["provider_message_id"], str)
                     and bool(delivered["provider_message_id"]),
                     "INITIAL_ORPHAN_EXPIRED_DELIVERY")
                for table in (
                    "approval_audit_events", "approval_continuation_claims",
                    "approval_decision_receipts", "approval_requests",
                    "plan_grants", "plan_proposals",
                    "universal_objective_decision_handoffs",
                    "universal_objective_submissions", "universal_plan_progress",
                    "universal_plan_requests", "universal_plan_status_deliveries",
                    "universal_plan_step_results",
                ):
                    need(db.execute("SELECT 1 FROM " + table +
                                    " WHERE approval_id=? LIMIT 1",
                                    (approval_id,)).fetchone() is None,
                         "INITIAL_ORPHAN_CANONICAL_AUTHORITY_PRESENT")
                seen.add(approval_id)
            need(set(records) <= seen, "INITIAL_NATIVE_CANONICAL_COUNTERPART_REQUIRED")
            orphan = db.execute("SELECT g.approval_id FROM universal_plan_progress g LEFT JOIN "
                "universal_plan_requests q ON q.approval_id=g.approval_id WHERE q.approval_id IS NULL").fetchall()
            need(not orphan, "INITIAL_CANONICAL_PROGRESS_WITHOUT_MATERIAL")
        need(benign_receipt is None or benign_receipt_verified,
             "INITIAL_NATIVE_QUEUE_BUSY")
        # The original worker's exact unsigned delivery packet and its
        # canonical zero-decision state have now been checked against ALL
        # live Root records. Only this one self-record may be left out of
        # the already-published before-state used to derive the offer scope.
        self._initial_own_delivery_id = own_delivery_id
        return records

    def _native_before_own_delivery(self, observed):
        own_signed = getattr(self,"_initial_preflight_own_id",None)
        own = own_signed or getattr(self, "_initial_own_delivery_id", None)
        own_claim = getattr(self, "_initial_root_claim", None)
        if own_claim is not None:
            # After the original signed claim is retained, its exact five-file
            # indeterminate Root plan is also new relative to the published
            # BEFORE snapshot. It was independently authenticated against the
            # Root store, canonical plan and gateway by the fixed bootstrap.
            # Never let that plan recursively change the scope it authorized.
            need(own is None and type(own_claim) is dict
                 and set(own_claim) == {"reference","scope_sha256","manifest_sha256"}
                 and type(own_claim["reference"]) is dict
                 and re.fullmatch(r"planapproval-objective-[0-9a-f]{32}",
                                  own_claim["reference"].get("approval_id", "")) is not None,
                 "INITIAL_OWN_CLAIM_SCOPE")
            own = own_claim["reference"]["approval_id"]
        if own is None:
            return observed
        # The fixed, Owner-authenticated bootstrap does not run in the
        # transient Teams review mode. Its independently pinned signed Root
        # claim was validated by _detect_fixed_bootstrap_claim above. Permit
        # only that exact claim to project its own immutable evidence out of
        # the original BEFORE scope; all unsigned/review cases still require
        # the existing review-mode gate and exclusive lock.
        need((self._native_teams_review or own_claim is not None)
             and self._initial_lock is not None
             and getattr(self, "_initial_review_rollback", None) is None,
             "INITIAL_OWN_DELIVERY_READ_ONLY")
        records = observed.get("retained_plans")
        row = records.get(own) if isinstance(records, dict) else None
        if own_claim is not None:
            # native_observation and _settled already checked ALL live Root and
            # canonical rows, including the claimed plan. Exclude ONLY its
            # immutable verified echo, not any foreign plan or queued packet.
            need(isinstance(row, dict) and row.get("status") == "indeterminate"
                 and type(row.get("records")) is dict
                 and set(row["records"]) == {
                     "enrollment.json","delivery-claim.json","delivery.json",
                     "verified-decision.json","claim-0.json"}
                 and row == getattr(self, "_initial_root_claim_record", None),
                 "INITIAL_OWN_CLAIM_CHANGED")
        else:
            allowed = ({"enrollment.json","delivery-claim.json",
                        "delivery.json","verified-decision.json"}
                       if own_signed is not None else {"enrollment.json"})
            need(isinstance(row, dict) and row.get("status") == "awaiting_step"
                 and isinstance(row.get("records"), dict)
                 and set(row["records"]) == allowed,
                 "INITIAL_OWN_SIGNED_SCOPE" if own_signed else "INITIAL_OWN_UNSIGNED_SCOPE")
        # Preserve the full verified live snapshot above. Only the exact own
        # original enrollment or Root-signed claim was absent from the review.
        # No request may change the BEFORE state authorizing itself.
        return {**observed, "retained_plans": {
            key: value for key, value in records.items() if key != own}}

    def _retained_normal_release(self, reader, plan):
        """Verify exact component identity through the reviewed pause and restart."""
        self._locked()
        need(self._initial_row is not None
             and all(state(unit) == "inactive" for unit in self.p.UNITS),
             "INITIAL_NORMAL_READBACK_REQUIRES_PAUSE")
        approved = reader.read()
        need(approved is not None and approved["schema_version"] == "3.0",
             "INITIAL_RETIRED_NORMAL_POLICY")
        need(reader.HOST_CURRENT.is_symlink(), "INITIAL_NORMAL_HOST_POINTER")
        host = reader.HOST_CURRENT.resolve(strict=True)
        need(host.parent == Path("/opt/jason/releases")
             and not os.path.lexists(reader.FREEZE), "INITIAL_NORMAL_HOST_OR_FREEZE")
        raw = reader._root_read(reader.NORMAL_POLICY)
        env = os.environ.copy()
        env.pop("DOCKER_HOST", None)
        env.pop("DOCKER_CONTEXT", None)
        rows = json.loads(run("/usr/bin/docker", "inspect", "--type", "container",
                              *reader.COMPONENTS, timeout=25, env=env))
        need(isinstance(rows, list) and len(rows) == len(reader.COMPONENTS),
             "INITIAL_NORMAL_COMPONENT_COUNT")
        actual = {}
        for row in rows:
            name = row["Name"].lstrip("/")
            need(name in reader.COMPONENTS and name not in actual,
                 "INITIAL_NORMAL_COMPONENT_NAME")
            version = (row["Config"].get("Labels") or {}).get("com.teamaot.jason.source_revision")
            component = dict(revision=version, image_id=row["Image"], container_id=row["Id"])
            runtime = row["State"]
            health = (runtime.get("Health") or {}).get("Status", "none")
            if name in self.p.INITIAL_ANCHOR_CONSUMERS:
                before = plan.evidence["consumer_states"][name]
                from tools.owner_objective_ticket_core_release import config_fingerprint
                revisions = [item for item in row["Config"].get("Env") or []
                             if item.startswith("JASON_SOURCE_REVISION=")]
                need(component == dict(revision=before["source_sha"], image_id=before["image"],
                                       container_id=before["id"])
                     and revisions == ["JASON_SOURCE_REVISION=" + before["source_sha"]]
                     and config_fingerprint(row) == before["config_sha256"],
                     "INITIAL_NORMAL_CONSUMER_IDENTITY")
                need((runtime["Running"] is False and runtime["Status"] == "exited") or
                     (runtime["Running"] is True and runtime["Status"] == "running"
                      and health in (("healthy", "starting") if name == "jason-runtime"
                                     else ("none", "healthy"))),
                     "INITIAL_NORMAL_CONSUMER_STATE")
            else:
                need(runtime["Running"] is True and runtime["Status"] == "running"
                     and health in ("none", "healthy"), "INITIAL_NORMAL_PEER_HEALTH")
            actual[name] = component
        return reader.verify(approved, actual, host_revision=host.name,
                             release_policy_sha256=self.p.hash_bytes(raw))

    def _freeze(self, *, retained=None):
        if not os.path.lexists(INITIAL_FREEZE):
            # The approved global-freeze retirement replaced the legacy marker
            # with a Root-custodied, signed-manager-attested normal release
            # policy. Bind the existing exact-scope digest to that policy.
            # Missing or stale retirement evidence is never treated as consent.
            root_dir(NATIVE)
            sys.path.insert(0, str(NATIVE))
            from tools import scoped_backport_component_readback as reader
            need(Path(reader.__file__) == NATIVE / "tools/scoped_backport_component_readback.py"
                 and reader.root_attested_reader_install() == NATIVE,
                 "INITIAL_RETIRED_READER_CUSTODY")
            retirement = reader.accepted_retirement_proof()
            need(isinstance(retirement, dict) and
                 retirement.get("status") == "verified_system_manager" and
                 retirement.get("engineering_retired") is True and
                 retirement.get("operational_ready") is True,
                 "INITIAL_RETIRED_MANAGER_PROOF")
            if retained is not None and all(state(unit) == "inactive" for unit in self.p.UNITS):
                observed = self._retained_normal_release(reader, retained)
            else:
                observed = reader.verify_live()
            need(isinstance(observed, dict) and observed.get("schema_version") == "3.0"
                 and isinstance(observed.get("release_policy_sha256"), str)
                 and re.fullmatch(r"[0-9a-f]{64}", observed["release_policy_sha256"]),
                 "INITIAL_RETIRED_NORMAL_POLICY")
            return observed["release_policy_sha256"]
        meta = INITIAL_FREEZE.lstat()
        need(meta.st_uid == meta.st_gid == 0 and stat.S_ISREG(meta.st_mode) and not meta.st_mode & 0o022,
             "INITIAL_FREEZE_CUSTODY")
        return self.p.hash_bytes(read(INITIAL_FREEZE, 0, stat.S_IMODE(meta.st_mode), maximum=65536,
                                      empty=True, fixed_read=True))

    def _owner(self, plan=None):
        from tools.owner_objective_authority_enrollment import owner_from
        raw = read(self.p.OWNER_POLICY, 0, 0o444)
        owner = owner_from(raw)
        need((owner.tenant, owner.owner_oid, owner.owner_principal) ==
             (self.p.TENANT, self.p.OWNER_OID, self.p.OWNER), "INITIAL_CANONICAL_REGULAR_OWNER")
        if plan is not None:
            need(self.p.hash_bytes(raw) == plan.evidence["unchanged_files"][str(self.p.OWNER_POLICY)],
                 "INITIAL_OWNER_POLICY_CHANGED")
            self.identity(plan.grants, installed=True)
        return owner

    def inspect(self):
        from tools import owner_objective_journal_admission as journal
        p = self.p
        verify_refresh_review(self.candidate, p)
        need(self._review_executor_ready(), "INITIAL_EXISTING_EXECUTOR_IDLE")
        need(not os.path.lexists(p.INITIAL_ANCHOR_BOOTSTRAP)
             and not os.path.lexists(p.INITIAL_ANCHOR_GENERATIONS), "INITIAL_ALREADY_ADMITTED")
        entry = git("show", self.candidate + ":" + p.ANCHOR_ENTRY)
        _, names = p.anchor_source_declarations(entry, p.ANCHOR_FILES)
        files = self._reviewed_files((*names, *p.TRUSTED_FILES), "INITIAL_REVIEWED_SOURCE")
        anchor = {name: files[name] for name in names}
        source = {name: files[name] for name in p.TRUSTED_FILES}
        observed = {path: read(path, uid, mode) if os.path.lexists(path) else None
                    for path, (uid, mode) in p.initial_anchor_targets(anchor).items()}
        pins = json.loads(observed[p.ANCHOR_CONFIG])
        need(set(pins) == {"schema_version", "source_sha", "files_sha256"}
             and pins["schema_version"] == "1.0", "INITIAL_SCHEMA1_BASELINE")
        root_dir(p.ANCHOR)
        need({str(path.relative_to(p.ANCHOR)) for path in p.ANCHOR.rglob("*") if not path.is_dir()}
             == set(p.ANCHOR_FILES) and not any(path.is_symlink() for path in p.ANCHOR.rglob("*")),
             "INITIAL_EXACT_OLD_CLOSURE")
        for name in p.ANCHOR_FILES:
            need(observed[p.ANCHOR / name] == git("show", pins["source_sha"] + ":" + name),
                 "INITIAL_OLD_ANCHOR_SOURCE")
        git("merge-base", "--is-ancestor", pins["source_sha"], self.candidate)
        for directory in p.initial_anchor_directories(anchor):
            need(not os.path.lexists(directory), "INITIAL_NEW_DIRECTORY_PRESENT")
        cfg = json.loads(observed[p.CONFIG])
        git("merge-base", "--is-ancestor", cfg["source_sha"], self.candidate)
        need(all(observed[p.TRUSTED / name] == git("show", cfg["source_sha"] + ":" + name)
                 for name in p.TRUSTED_FILES), "INITIAL_OLD_WORKER_SOURCE")
        predecessor = self.predecessor(
            {path: observed[path] for path in p.REFRESH_TARGETS}, allow_emergency=True)
        unchanged, grants = self.preserved(cfg)
        unchanged.update(self._verified_emergency_lineage_hashes)
        self._owner()
        module, _ = initial_owner_verifier()
        key_meta = INITIAL_OWNER_KEY.lstat()
        unchanged[str(INITIAL_OWNER_KEY)] = p.hash_bytes(read(INITIAL_OWNER_KEY, 0, stat.S_IMODE(key_meta.st_mode)))
        unchanged[str(INITIAL_OWNER_LIB)] = p.hash_bytes(read(INITIAL_OWNER_LIB, 0, 0o644))
        # Reuse the same verified immutable prior history in this inspection.
        # Its hashes remain bound into the new offer and protected readback.
        prior_unit_baselines = set()
        prior_results = self._prior_initial_results(unit_baselines=prior_unit_baselines)
        enrollment, records = self._completed_enrollment(
            observed, prior_unit_baselines=prior_unit_baselines)
        expected = json.loads(observed[p.REGISTRATION])
        consumers = {name: self._health(name, expected, healthy=True) for name in p.INITIAL_ANCHOR_CONSUMERS}
        self._detect_fixed_bootstrap_claim(pins)
        native = self.native_observation()
        self._verify_native_component_release(native["effective"], consumers)
        self._settled(native["retained_plans"], unchanged=unchanged)
        native = self._native_before_own_delivery(native)
        evidence = dict(predecessor_scope=predecessor, policy_digest=cfg["policy_digest"],
            unchanged_files=unchanged, native=native, gates=self.gates(), enrollment_scope=enrollment,
            enrollment_records=records, consumer_states=consumers, journal_admission=journal.inspect_before(),
            freeze_sha256=self._freeze(), prior_initial_results=prior_results)
        return p.build_initial_anchor_plan(source_sha=self.candidate, reviewed_sha=self.reviewed, observed=observed,
            source=source, anchor_source=anchor, grants=grants, evidence=evidence)

    def publish_offer(self, plan):
        self._locked()
        need(self.inspect() == plan, "INITIAL_REVIEW_CHANGED")
        raw = self.p.canonical(self.p.initial_anchor_offer(plan))
        retained = self.p.LEDGER / (plan.digest + ".initial-offer.json")
        if os.path.lexists(retained):
            need(read(retained, 0, 0o400, maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES) == raw,
                 "INITIAL_IMMUTABLE_OFFER_CHANGED")
        else:
            write_root(retained, None, raw, 0o400)
        target = self.p.INITIAL_ANCHOR_OFFER
        before = read(target, 0, 0o444, maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES) if os.path.lexists(target) else None
        if before != raw:
            write_root(target, before, raw, 0o444)
        return self.p.initial_anchor_offer(plan)

    def _verify_proof(self, plan, signed, *, at, consumed_ids):
        offer = self.p.initial_anchor_offer(plan)
        module, public = initial_owner_verifier()
        proof = module.verify_exact_owner_release(signed, public_key=public,
            expected_candidate_sha=offer["candidate_sha"], expected_rollback_sha=offer["rollback_sha"],
            expected_release_id=offer["release_id"], expected_scope_sha256=offer["scope_sha256"],
            expected_manifest_sha256=offer["manifest_sha256"], expected_freeze_sha256=offer["freeze_sha256"],
            at=at, consumed_ids=frozenset(consumed_ids))
        owner = self._owner(plan)
        need((proof["tenant_id"], proof["owner_oid"], proof["owner_principal"], proof["organization_id"]) ==
             (owner.tenant, owner.owner_oid, owner.owner_principal, "aot"), "INITIAL_REGULAR_OWNER_ONLY")
        return proof

    def _path(self, plan, suffix):
        return self.p.LEDGER / (plan.digest + "." + suffix + ".json")

    def _consumed(self, approval_id):
        need(isinstance(approval_id, str) and re.fullmatch(r"owner-mcp-[0-9a-f]{32}", approval_id),
             "INITIAL_OWNER_APPROVAL_ID")
        return self.p.LEDGER / (approval_id + ".initial-consumed.json")

    def _record(self, path, row):
        raw = self.p.canonical(row)
        if os.path.lexists(path):
            need(read(path, 0, 0o400, maximum=16_000_000) == raw, "INITIAL_IMMUTABLE_RECORD_CHANGED")
            # Complete durability after a lost publication response before any
            # nonterminal recovery effect; terminal readback never calls this.
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            sync(path.parent)
        else:
            write_root(path, None, raw, 0o400)

    def _retire_offer(self, plan):
        self._retained(plan)
        target = self.p.INITIAL_ANCHOR_OFFER
        if os.path.lexists(target):
            need(read(target, 0, 0o444, maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES) ==
                 self.p.canonical(self.p.initial_anchor_offer(plan)), "INITIAL_PUBLIC_OFFER_CHANGED")
            target.unlink(); sync(target.parent)

    def _prior_initial_results(self, *, unit_baselines=None):
        result = {}
        for path in self.p.LEDGER.glob("owner-mcp-*.initial-consumed.json"):
            raw = read(path, 0, 0o400, maximum=16_000_000)
            row = json.loads(raw)
            old, reference = self.p.restore_initial_anchor_intent(row)
            # Historical signed-MCP receipts keep their own immutable ID and
            # reader even if a new initial Teams host shares this transaction.
            # Dynamic dispatch through TeamsInitialAnchorHost._consumed would
            # otherwise invalidate legitimate old audit/rollback history.
            need(path == InitialAnchorHost._consumed(
                self, reference["approval_id"]), "INITIAL_HISTORY_PROOF_ID")
            self._verify_proof(old, row["signed_owner_proof"],
                               at=datetime.fromisoformat(row["accepted_at"]), consumed_ids=())
            terminal = self._path(old, "result")
            terminal_raw = read(terminal, 0, 0o400)
            actual = json.loads(terminal_raw)
            need(actual == dict(scope_sha256=old.digest, status="initial_anchor_admission_rollback_verified",
                                reference=reference), "INITIAL_PREVIOUS_ATTEMPT_UNRESOLVED")
            intent = self._path(old, "intent")
            need(read(intent, 0, 0o400, maximum=16_000_000) == raw,
                 "INITIAL_HISTORY_INTENT")
            for name, verified_raw in ((path, raw), (intent, raw), (terminal, terminal_raw)):
                result[name.name] = self.p.hash_bytes(verified_raw)
            if (unit_baselines is not None and old.digest == EXACT_UNIT_PRIOR_SCOPE
                    and old.source_sha == old.reviewed_sha == EXACT_UNIT_PRIOR_SOURCE):
                unit = next(file for file in old.files if file.path == self.p.EXECUTOR_UNIT)
                need(isinstance(unit.before, bytes)
                     and sha256(unit.before).hexdigest() == EXACT_UNIT_AFTER_SHA256
                     and old.evidence["unchanged_files"].get(str(self.p.EXECUTOR_UNIT))
                         == EXACT_UNIT_AFTER_SHA256, "INITIAL_HISTORY_EXACT_UNIT_BASELINE")
                unit_baselines.add(old.evidence["enrollment_scope"])
        need(len(result) <= 192, "INITIAL_HISTORY_BOUND")
        return result

    def _protected(self, plan):
        p = self.p
        for name, digest in {**plan.evidence["enrollment_records"], **plan.evidence["prior_initial_results"]}.items():
            need(p.hash_bytes(read(p.LEDGER / name, 0, 0o400, maximum=16_000_000)) == digest,
                 "INITIAL_ORIGINAL_ENROLLMENT_CHANGED")
        for name, digest in plan.evidence["unchanged_files"].items():
            path = Path(name)
            if path == ADMIN_AUDIT:
                need(p.hash_bytes(_read_policy_audit()) == digest, "INITIAL_PROTECTED_AUTHORITY_CHANGED")
                continue
            if path == p.EXECUTOR_UNIT:
                file = next(file for file in plan.files if file.path == path)
                need(read(path, 0, 0o644) in (file.before, file.after), "INITIAL_EXECUTOR_CHANGED")
                continue
            uid = 1000 if path == p.APPROVAL_POLICY else 0
            modes = {p.APPROVAL_POLICY: 0o600, p.NATIVE_POLICY: 0o600, p.HOST_POLICY: 0o600,
                     INITIAL_OWNER_LIB: 0o644, **{file: 0o644 for file in p.UNIT_SOURCES},
                     ROOT_EMERGENCY_LINEAGE / "intent.json": 0o400,
                     ROOT_EMERGENCY_LINEAGE / "result.json": 0o400}
            mode = stat.S_IMODE(path.lstat().st_mode) if path == INITIAL_OWNER_KEY else modes.get(path, 0o444)
            need(p.hash_bytes(read(path, uid, mode)) == digest, "INITIAL_PROTECTED_AUTHORITY_CHANGED")
        need(self._freeze(retained=plan) == plan.evidence["freeze_sha256"], "INITIAL_FREEZE_CHANGED")
        self._owner(plan)

    def _retained(self, plan, *, forward=False):
        self._locked()
        row = self._initial_row
        need(row is not None, "INITIAL_RETAINED_ORIGINAL_PROOF_REQUIRED")
        rebuilt, reference = self.p.restore_initial_anchor_intent(row)
        need(rebuilt == plan, "INITIAL_RETAINED_PLAN_CHANGED")
        raw = self.p.canonical(row)
        need(read(self._consumed(reference["approval_id"]), 0, 0o400, maximum=16_000_000) == raw,
             "INITIAL_DURABLE_PROOF_CONSUMPTION_REQUIRED")
        need(read(self._path(plan, "intent"), 0, 0o400, maximum=16_000_000) == raw,
             "INITIAL_DURABLE_INTENT_REQUIRED")
        self._verify_proof(plan, row["signed_owner_proof"], at=datetime.fromisoformat(row["accepted_at"]), consumed_ids=())
        self._protected(plan)
        if forward:
            need(not self._initial_recovery, "INITIAL_RECOVERY_CANNOT_REEXECUTE")
            self._verify_proof(plan, row["signed_owner_proof"], at=self.clock(), consumed_ids=())
        return reference

    def _journal(self, plan):
        from tools.owner_objective_journal_admission import RetainedJournalAdmission
        reference = self._retained(plan)
        if self._initial_barrier is None:
            self._initial_barrier = RetainedJournalAdmission(scope_sha256=plan.digest, reference=reference,
                before=plan.evidence["journal_admission"], require_original_claim=lambda: self._retained(plan))
        need(self._initial_barrier.scope == plan.digest and self._initial_barrier.reference == reference,
             "INITIAL_ORIGINAL_JOURNAL_TRANSACTION")
        return self._initial_barrier

    def _consumer_exact(self, plan, name):
        row, current = self._container(name)
        expected = plan.evidence["consumer_states"][name]
        need(all(current[key] == expected[key] for key in ("id", "image", "config_sha256", "source_sha")),
             "INITIAL_FOREIGN_CONSUMER")
        return row, current

    def _settle_initial_receipts(self, plan):
        """Typed Teams host may drain its original read-only receipt here."""

    def pause(self, plan, *, forward):
        self._retained(plan, forward=forward)
        self.pause_refresh()
        barrier = self._journal(plan)
        barrier.arm_and_drain()
        owner = barrier.host.ticket_owner()
        need(owner["container_id"] == plan.evidence["journal_admission"]["producer_before"]["jason-pmv4-ticket-core"]["container_id"],
             "INITIAL_PROTECTED_TICKET_OWNER")
        barrier.fence_ticket_core(container_id=owner["container_id"], owner_lock_inode=owner["lock_inode"])
        for name in reversed(self.p.INITIAL_ANCHOR_CONSUMERS):
            self._retained(plan, forward=forward)
            row, current = self._consumer_exact(plan, name)
            if current["running"]:
                run("/usr/bin/docker", "stop", "--time", "30", row["Id"], timeout=90)
            need(not self._consumer_exact(plan, name)[1]["running"], "INITIAL_CONSUMER_NOT_STOPPED")
        self._settle_initial_receipts(plan)
        if forward:
            self._settled(plan.evidence["native"]["retained_plans"],
                          unchanged=plan.evidence["unchanged_files"])

    def _mutation_fence(self, plan):
        """Do not switch contracts while an old issuer/executor can still run."""
        need(state(self.p.UNITS[1]) == "inactive" and state(self.p.UNITS[0]) == "inactive"
             and all(not self._consumer_exact(plan, name)[1]["running"]
                     for name in self.p.INITIAL_ANCHOR_CONSUMERS), "INITIAL_ISSUERS_NOT_QUIESCENT")
        need(not any((self.p.SPOOL / "requests").iterdir())
             and not any((self.p.SPOOL / "staging").iterdir()), "INITIAL_NATIVE_QUEUE_BUSY")

    def start_consumers(self, plan, *, forward=False):
        self._retained(plan, forward=forward)
        for name in self.p.INITIAL_ANCHOR_CONSUMERS:
            row, current = self._consumer_exact(plan, name)
            if not current["running"]:
                self._retained(plan, forward=forward)
                run("/usr/bin/docker", "start", row["Id"], timeout=90)
            need(self._consumer_exact(plan, name)[1]["running"], "INITIAL_CONSUMER_START_FAILED")

    def verify_files(self, plan, *, after):
        for file in plan.files:
            expected = file.after if after else file.before
            actual = read(file.path, file.uid, file.mode) if os.path.lexists(file.path) else None
            need(actual == expected, "INITIAL_FILE_READBACK")
        self._protected(plan)
        if not after:
            need(not os.path.lexists(self.p.INITIAL_ANCHOR_BOOTSTRAP), "INITIAL_ROLLBACK_BOOTSTRAP_PRESENT")
        run("/usr/bin/python3", "-I", "-B", self.p.ANCHOR / self.p.ANCHOR_ENTRY, "--verify-only", timeout=120)

    def verify_consumers(self, plan, *, after, healthy):
        expected = json.loads(next((file.after if after else file.before) for file in plan.files
                                   if file.path == self.p.REGISTRATION))
        deadline = time.monotonic() + 180
        while True:
            try:
                result = {}
                for name in self.p.INITIAL_ANCHOR_CONSUMERS:
                    self._consumer_exact(plan, name)
                    result[name] = self._health(name, expected, healthy=healthy)
                return result
            except (OSError, ValueError, PermissionError, subprocess.SubprocessError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(3)

    def verify_native(self, plan, *, restoring=False):
        prior = json.loads(self.p.canonical(plan.evidence["native"]))
        if restoring:
            # A late original @1 request can require rollback before the switch.
            # Preserve it and restore the old capable consumer; never require
            # its record to disappear or mark it complete to restore service.
            current = json.loads(run("/usr/bin/python3", "-I", "-B", "-c",
                                     INITIAL_PROTECTED_NATIVE_PROBE, timeout=120))
            need(set(current) == {"effective", "staged_release", "staged_scope", "native_intent_present", "peers"},
                 "INITIAL_ROLLBACK_NATIVE_PROJECTION")
            prior.pop("retained_plans")
        else:
            current = self.native_observation()
        for name in self.p.INITIAL_ANCHOR_CONSUMERS:
            prior["peers"][name]["started_at"] = current["peers"][name]["started_at"]
        need(current == prior and self.gates() == plan.evidence["gates"], "INITIAL_PROTECTED_NATIVE_CHANGED")

    def ready(self, plan):
        path = self._path(plan, "initial-ready")
        if not os.path.lexists(path):
            return False
        row = json.loads(read(path, 0, 0o400, maximum=262144))
        need(set(row) == {"scope_sha256", "reference", "status", "consumer_readbacks"}
             and row["scope_sha256"] == plan.digest and row["reference"] == self._retained(plan)
             and row["status"] == "initial_anchor_loaded_verified", "INITIAL_READY_RECEIPT")
        return True

    def _finish(self, plan, *, restoring=False):
        """Verify the selected files and consumers before recording either outcome."""
        if restoring:
            need(not self.ready(plan), "INITIAL_VERIFIED_READY_CANNOT_ROLL_BACK")
            status = "initial_anchor_admission_rollback_verified"
        else:
            need(self.ready(plan), "INITIAL_READY_REQUIRED")
            status = "initial_anchor_admission_verified"
        # A retained ready receipt cannot prove the files still match at restart.
        self.verify_files(plan, after=not restoring)
        self.start_consumers(plan)
        self.verify_consumers(plan, after=not restoring, healthy=False)
        self._journal(plan).resume()
        self.verify_consumers(plan, after=not restoring, healthy=True)
        self.verify_native(plan, restoring=restoring)
        self.resume_refresh()
        self._journal(plan).assert_restored()
        self._record(self._path(plan, "result"), dict(scope_sha256=plan.digest,
            status=status, reference=self._retained(plan)))
        return status

    def rollback(self, plan):
        need(not self.ready(plan), "INITIAL_VERIFIED_READY_CANNOT_ROLL_BACK")
        self.pause(plan, forward=False)
        for file in reversed(plan.files):
            self._retained(plan)
            current = read(file.path, file.uid, file.mode) if os.path.lexists(file.path) else None
            need(current in (file.before, file.after), "INITIAL_FOREIGN_ROLLBACK_FILE")
            if current == file.after and file.before != file.after:
                if file.before is None:
                    file.path.unlink(); sync(file.path.parent)
                else:
                    self.apply_file(self.p.FileChange(file.path, file.uid, file.mode, file.after, file.before))
        for directory in reversed(plan.directories):
            if os.path.lexists(directory):
                root_dir(directory)
                need(not any(directory.iterdir()), "INITIAL_FOREIGN_ROLLBACK_DIRECTORY")
                directory.rmdir(); sync(directory.parent)
        self.reload_units()
        return self._finish(plan, restoring=True)

    def apply_initial(self, plan, approval_id):
        """Admit an exact signed Entra Owner proof only on the Root-selected OAuth channel.

        This is the existing pre-Teams signed transaction, with its original
        one-use receipt, audit, root locks and rollback. No chat consent, missing
        policy or ordinary unverified bearer token is execution authority.
        """
        with self.lock():
            denial = "INITIAL_OWNER_OAUTH_CHANNEL_REQUIRED"
            need(_initial_release_channel(denial) == "legacy_oauth_owner", denial)
            return self._mcp_initial_locked(plan, approval_id)

    def _historical_pre_teams_initial(self, plan, approval_id):
        """Preserved signed proof/rollback fixture; never a production CLI option."""
        with self.lock():
            return self._mcp_initial_locked(plan, approval_id)

    def _mcp_initial_locked(self, plan, approval_id):
        """Shared original Root proof verification and durable transaction."""
        need(self.inspect() == plan, "INITIAL_LIVE_SCOPE_CHANGED")
        offer_raw = self.p.canonical(self.p.initial_anchor_offer(plan))
        need(read(self.p.INITIAL_ANCHOR_OFFER, 0, 0o444, maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES) == offer_raw
             and read(self._path(plan, "initial-offer"), 0, 0o400,
                      maximum=self.p.INITIAL_ANCHOR_OFFER_MAX_BYTES) == offer_raw,
             "INITIAL_ROOT_OFFER_REQUIRED")
        consumed = {path.name.removesuffix(".initial-consumed.json")
                    for path in self.p.LEDGER.glob("owner-mcp-*.initial-consumed.json")}
        need(not os.path.lexists(self._path(plan, "intent")), "INITIAL_SCOPE_ALREADY_CONSUMED")
        envelope = json.loads(read(self.p.initial_anchor_receipt_path(plan.digest, approval_id), 1000, 0o600, maximum=32768))
        signed = self.p.validate_initial_anchor_receipt(plan, envelope)
        need(signed["payload"]["approval_id"] == approval_id, "INITIAL_APPROVAL_ID_CHANGED")
        at = self.clock()
        proof = self._verify_proof(plan, signed, at=at, consumed_ids=consumed)
        row = self.p.initial_anchor_intent(plan, issuer_receipt=envelope, accepted_at=at.isoformat())
        need(len(self.p.canonical(row)) <= 16_000_000, "INITIAL_RETAINED_INTENT_BOUND")
        # Atomic no-overwrite publication consumes the proof before any effect.
        write_root(self._consumed(proof["approval_id"]), None, self.p.canonical(row), 0o400)
        self._record(self._path(plan, "intent"), row)
        self._initial_row = row
        return self._apply_retained_initial(plan)

    def _apply_retained_initial(self, plan):
        """One original Root transaction, shared across exact approval formats.

        The caller has already verified a signed original decision, persisted
        its immutable consumed and per-scope intent, and set _initial_row.
        Every transition retains the original approval, lock, checked images
        and existing journal fence. This helper grants no authority itself.
        """
        self._locked()
        self._retained(plan, forward=True)
        self._retire_offer(plan)
        try:
            self.pause(plan, forward=True)
            for directory in plan.directories:
                self._retained(plan, forward=True)
                self._mutation_fence(plan)
                self.create_directory(directory, 0, 0o755)
            for file in plan.files:
                self._retained(plan, forward=True)
                self._mutation_fence(plan)
                if file.before != file.after:
                    self.apply_file(file)
            self._mutation_fence(plan)
            self.reload_units()
            self.verify_files(plan, after=True)
            self.start_consumers(plan, forward=True)
            loaded = self.verify_consumers(plan, after=True, healthy=False)
            self._retained(plan, forward=True)
            self._record(self._path(plan, "initial-ready"), dict(scope_sha256=plan.digest,
                reference=self._retained(plan), status="initial_anchor_loaded_verified", consumer_readbacks=loaded))
        except BaseException:
            if not self.ready(plan):
                self.rollback(plan)
            raise
        return self._finish(plan)

    def _terminal_readback(self, plan, reference, result):
        success = result.get("status") == "initial_anchor_admission_verified"
        expected = "initial_anchor_admission_verified" if success else "initial_anchor_admission_rollback_verified"
        need(result == dict(scope_sha256=plan.digest, status=expected, reference=reference),
             "INITIAL_TERMINAL_RECOVERY")
        need(self.ready(plan) if success else not self.ready(plan), "INITIAL_TERMINAL_READY_STATE")
        need(state(self.p.UNITS[1]) == "active"
             and all(self._consumer_exact(plan, name)[1]["running"] for name in self.p.INITIAL_ANCHOR_CONSUMERS),
             "INITIAL_TERMINAL_CURRENT_STATE_DRIFT")
        self.verify_files(plan, after=success)
        self.verify_consumers(plan, after=success, healthy=True)
        self.verify_native(plan, restoring=not success)
        if success:
            self._journal(plan).assert_restored()
        else:
            self._journal(plan).restored_rollback()
        return expected

    def _close_unmodified_initial(self, plan):
        """Restore only the original admission fence and listener."""
        need(not self.ready(plan), "INITIAL_UNMODIFIED_READY")
        need(state(self.p.UNITS[0]) == "inactive"
             and state(self.p.UNITS[1]) in ("inactive", "active"),
             "INITIAL_UNMODIFIED_EXECUTOR")
        need(not any(os.path.lexists(path) for path in plan.directories),
             "INITIAL_UNMODIFIED_DIRECTORIES")
        self.verify_files(plan, after=False)
        self.verify_consumers(plan, after=False, healthy=False)
        self.verify_native(plan, restoring=True)
        self._journal(plan).restored_rollback(resume=True)
        self.verify_consumers(plan, after=False, healthy=True)
        self.resume_refresh()
        self._journal(plan).restored_rollback()
        result = dict(scope_sha256=plan.digest, status="initial_anchor_admission_rollback_verified",
                      reference=self._retained(plan))
        self._record(self._path(plan, "result"), result)
        return self._terminal_readback(plan, result["reference"], result)

    def recover_initial(self, approval_id, *, unchanged_only=False):
        with self.lock():
            row = json.loads(read(self._consumed(approval_id), 0, 0o400, maximum=16_000_000))
            plan, reference = self.p.restore_initial_anchor_intent(row)
            need(plan.source_sha == self.candidate and plan.reviewed_sha == self.reviewed
                 and reference["approval_id"] == approval_id, "INITIAL_RECOVERY_SOURCE")
            self._verify_proof(plan, row["signed_owner_proof"],
                               at=datetime.fromisoformat(row["accepted_at"]), consumed_ids=())
            self._initial_row, self._initial_recovery = row, True
            result = self._path(plan, "result")
            if os.path.lexists(result):
                # A completed action confers no authority to repair later drift.
                # Do not write a missing intent, retire an offer, start a process
                # or resume a listener on this strictly read-only terminal path.
                need(read(self._path(plan, "intent"), 0, 0o400, maximum=16_000_000) == self.p.canonical(row),
                     "INITIAL_TERMINAL_ORIGINAL_INTENT")
                return self._terminal_readback(plan, reference, json.loads(read(result, 0, 0o400)))
            self._record(self._consumed(approval_id), row)
            self._record(self._path(plan, "intent"), row)
            self._retire_offer(plan)
            if unchanged_only:
                return self._close_unmodified_initial(plan)
            if self.ready(plan):
                return self._finish(plan)
            # A rollback can restore all original files, consumers and admission
            # before its final health gate succeeds. Do not stop the restored
            # consumers and rearm the journal on a subsequent closeout attempt.
            # The existing unmodified closeout rechecks the full signed plan,
            # protected native state, fresh production gates and admission.
            if (not any(os.path.lexists(path) for path in plan.directories)
                    and all((read(file.path, file.uid, file.mode)
                             if os.path.lexists(file.path) else None) == file.before
                            for file in plan.files)
                    and all(self._consumer_exact(plan, name)[1]["running"]
                            for name in self.p.INITIAL_ANCHOR_CONSUMERS)):
                journal = self._journal(plan)._load()
                if journal is not None and journal["phase"] == "resumed":
                    return self._close_unmodified_initial(plan)
            return self.rollback(plan)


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
    mode.add_argument("--inspect-initial-anchor", action="store_true")
    mode.add_argument("--review-initial-teams", action="store_true")
    mode.add_argument("--preflight-initial-teams", action="store_true")
    mode.add_argument("--prepare-initial-anchor", action="store_true")
    mode.add_argument("--apply-initial-anchor", action="store_true")
    mode.add_argument("--recover-initial-anchor", action="store_true")
    ap.add_argument("--rollback")
    ap.add_argument("--approval-id")
    mode.add_argument("--inspect-breaker",action="store_true")
    mode.add_argument("--revalidate-breaker",action="store_true")
    ap.add_argument("--scope")
    args=ap.parse_args()
    rebinding=args.inspect_maintenance_runtime_rebind or args.apply_maintenance_runtime_rebind or args.recover_maintenance_runtime_rebind
    enrolling=args.inspect_maintenance_enrollment or args.apply_maintenance_enrollment
    initial_anchor = (args.inspect_initial_anchor or args.review_initial_teams or
                      args.preflight_initial_teams or args.prepare_initial_anchor or
                      args.apply_initial_anchor or args.recover_initial_anchor)
    recovering=args.recover or args.recover_successor or args.recover_refresh or args.resume_maintenance_enrollment or args.recover_maintenance_runtime_rebind or args.recover_initial_anchor
    need(not recovering or args.scope is not None,"RECOVERY_SCOPE")
    p=verify_bundle(args.candidate,args.reviewed,recovery_scope=args.scope if recovering else None,
                    refresh_review=args.inspect_refresh or args.apply_refresh or enrolling or rebinding,
                    initial_anchor=initial_anchor, recovery_approval_id=args.approval_id if args.recover_initial_anchor else None)
    if initial_anchor:
        # The separately sealed first-trust review uses the already installed
        # Root-owned coordinated-release binding; isolated Python does not
        # inherit PYTHONPATH. Keep the reviewed bundle ahead of that namespace.
        if args.review_initial_teams or args.preflight_initial_teams:
            native_meta = NATIVE.lstat()
            need(stat.S_ISDIR(native_meta.st_mode) and native_meta.st_uid == native_meta.st_gid == 0
                 and not native_meta.st_mode & 0o022,
                 "INITIAL_TEAMS_SHARED_SOURCE_CUSTODY")
            sys.path.append(str(NATIVE))
        host = InitialAnchorHost(p, args.candidate, args.reviewed)
        if args.review_initial_teams or args.preflight_initial_teams:
            host._native_teams_review = True
        if args.preflight_initial_teams:
            need(isinstance(args.scope,str) and
                 re.fullmatch(r"[0-9a-f]{64}",args.scope),
                 "INITIAL_SIGNED_TEAMS_EXACT_PREFLIGHT")
            host._initial_preflight_scope = args.scope
            host._initial_preflight_own_id = original_inflight_initial_signed_id(p)
        if args.recover_initial_anchor:
            result = host.recover_initial(args.approval_id)
            print(json.dumps(dict(status=result, scope_sha256=args.scope)), flush=True)
            return
        if args.review_initial_teams or args.preflight_initial_teams:
            from tools.owner_objective_initial_anchor_teams import reviewed_profile
            if args.review_initial_teams:
                host._initial_review_rollback = args.rollback
            with host.lock():
                plan=host.inspect()
                profile=reviewed_profile(plan)
                raw=read(p.INITIAL_ANCHOR_OFFER,0,0o444,
                         maximum=p.INITIAL_ANCHOR_OFFER_MAX_BYTES)
                need(raw==p.canonical(p.initial_anchor_offer(plan)),
                     "INITIAL_SIGNED_TEAMS_ORIGINAL_OFFER")
                if args.review_initial_teams:
                    config=json.loads(next(f.before for f in plan.files
                                           if f.path==p.CONFIG))
                    need(args.rollback==config["source_sha"],
                         "INITIAL_SIGNED_TEAMS_ROLLBACK")
                    print(json.dumps(dict(scope=plan.scope(),profile=profile.material(),
                        profile_sha256=profile.sha256),sort_keys=True),flush=True)
                    return
                need(args.scope==plan.digest and args.rollback is None,
                     "INITIAL_SIGNED_TEAMS_EXACT_PREFLIGHT")
                # Pure readback of the already installed canonical Root store.
                # The existing registered native worker alone stages, delivers,
                # and consumes an original signed Owner Teams claim.
                component="approval-infrastructure"
                base=p.PRIVATE
                ptr=json.loads(read(base/("review-"+component+".json"),0,0o600))
                need(ptr==dict(component_id=component,profile_sha256=profile.sha256),
                     "INITIAL_SIGNED_TEAMS_REGISTERED_REVIEW")
                row=json.loads(read(base/("review-"+component+"-"+profile.sha256+".json"),
                                    0,0o600))
                need(row==dict(component_id=component,profile_sha256=profile.sha256,
                               scope=plan.scope(),profile=profile.material()),
                     "INITIAL_SIGNED_TEAMS_EXACT_REGISTERED_PROFILE")
                need(not os.path.lexists(host._path(plan,"intent")),
                     "INITIAL_SIGNED_TEAMS_ALREADY_CONSUMED")
                print(json.dumps({"ready":True}),flush=True)
            return
        if args.inspect_initial_anchor or args.prepare_initial_anchor:
            with host.lock():
                plan = host.inspect()
                offer = host.publish_offer(plan) if args.prepare_initial_anchor else p.initial_anchor_offer(plan)
            print(json.dumps(dict(status="initial_anchor_offer_published" if args.prepare_initial_anchor else
                                  "reviewed_initial_anchor_not_admitted", offer=offer), sort_keys=True), flush=True)
            return
        plan = host.inspect()
        need(args.scope == plan.digest, "INITIAL_EXACT_SCOPE_REQUIRED")
        result = host.apply_initial(plan, args.approval_id)
        print(json.dumps(dict(status=result, scope_sha256=plan.digest)), flush=True)
        return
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
