"""Exact authenticated operator continuation of exhausted watchdog recovery.

No alternate approval service, automatic retry permit, direct breaker write,
new authority grant, or deployment. Reuse the existing pinned recovery
policy, existing Owner verifier, independent native health verifier and
existing operator-to-root transition. The intent is one-use per breaker.
"""
from __future__ import annotations
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

TRUSTED_ROOT_ENTRY = Path(
    "/usr/local/lib/jason/owner-objective/anchor/tools/"
    "owner_objective_manual_revalidation.py"
)

# Python -I excludes the script directory from module lookup. Only the
# exact installed, isolated Root entrypoint may add its Root-owned bundle
# location; never import packages from a caller-selected working directory.
if __name__ == "__main__":
    if (os.geteuid() != 0 or not sys.flags.isolated
            or not sys.dont_write_bytecode
            or Path(__file__).resolve() != TRUSTED_ROOT_ENTRY):
        raise SystemExit("NATIVE_MANUAL_REVALIDATION_PINNED_ROOT_ENTRY_REQUIRED")
    sys.path.insert(0, str(TRUSTED_ROOT_ENTRY.parents[1]))

from tools import owner_objective_current_install as installer
from tools import release_breaker_recovery_manager as recovery

ROOT = Path("/var/lib/jason/openclaw/release-manager")
TRACK = ROOT.parent / "support-repair/release-breaker-recovery-state.json"
WORKER = Path("/usr/local/lib/jason/scoped-backport/tools/release_control_transition_worker.py")
OPERATOR = Path("/home/al/.local/lib/jason/release_manager_host_runner.py")
ACTION = "REVALIDATE-EXACT-NATIVE-BREAKER"
HEALTH = """import importlib.util,json,sys
from pathlib import Path
p=Path('/usr/local/lib/jason/scoped-backport/tools/release_control_transition_worker.py')
s=importlib.util.spec_from_file_location('native_transition_observer',p)
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
c=m.protected_read(Path('/var/lib/jason/openclaw/release-manager/production-control-state.json'))
lkg=c['last_known_good']['manifest']
assert lkg['revision']==sys.argv[1]
h=m.verify_health(sys.argv[1]);m.verify_immutable_lkg_fingerprint(lkg,h)
print(json.dumps({'coordinated_readback_sha256':h['coordinated_readback_sha256'],
                  'revision':h['revision']},sort_keys=True))"""
REQUEST = """import sys
from pathlib import Path
sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools']
import release_manager_host_runner as r
r.request_root_control_transition(Path('/var/lib/jason/openclaw/release-manager'),
                                  action='revalidate',revision=sys.argv[1])"""


def need(ok, code):
    if not ok:
        raise PermissionError("NATIVE_MANUAL_REVALIDATION_" + code)


def digest(data):
    return sha256(data).hexdigest()


def utcnow():
    return datetime.now(timezone.utc)


def checked_history(control, drift, tracker, policy, now):
    """Require a real exhausted legacy precheck history, never mint a retry."""
    row = recovery.decision(control, drift, tracker, policy, now)
    need(row["next_action"] == "operator_review_recovery_attempt_budget_exhausted"
         and row["breaker_id"] == tracker.get("breaker_id")
         and row["lkg_revision"] == tracker.get("lkg_revision"), "NOT_EXHAUSTED_CLEAN_DRIFT")
    attempts = row["attempts"]
    need(len(attempts) == policy["maximum_authorized_attempts_per_breaker"]
         and attempts == tracker.get("attempts")
         and all(a.get("result") == "root_revalidation_rejected"
                 and a.get("failure_class") == "production_manifest_precheck_failed"
                 for a in attempts), "UNEXPECTED_PRIOR_FAILURE")
    return row


def owner_policy(host):
    raw = installer.git("show", host.candidate+":config/jason-owner-authorization-profile.json")
    obj = json.loads(raw)
    need(obj["enabled"] is True and obj["schema_version"] == "1.0"
         and obj["policy_id"] == "aot-jason-owner-exact-entra-v1"
         and obj["jason_owner_identity"] == host.p.OWNER
         and obj["jason_owner_object_id"] == host.p.OWNER_OID
         and obj["microsoft_tenant_id"] == host.p.TENANT
         and obj["organization_id"] == "aot"
         and obj["microsoft_admin_object_id"] != host.p.OWNER_OID
         and obj["microsoft_admin_jason_owner_authority"] is False
         and obj["approval_per_exact_action"] is True
         and obj["preserve_production_freeze"] is True
         and obj["provider_execution_uses_jason_service_identity"] is True,
         "OWNER_POLICY_CONFLICT")
    with sqlite3.connect("file:"+str(host.p.BINDINGS)+"?mode=ro",uri=True,timeout=2) as db:
        binding = db.execute("SELECT jason_identity_id,client_id,status FROM microsoft_identity_bindings WHERE microsoft_tenant_id=? AND microsoft_object_id=?",
                             (obj["microsoft_tenant_id"],obj["jason_owner_object_id"])).fetchone()
    need(binding==(obj["jason_owner_identity"],None,"active"),"OWNER_BINDING")
    with sqlite3.connect("file:"+str(host.p.AUTHORITY)+"?mode=ro",uri=True,timeout=2) as db:
        row=db.execute("SELECT payload FROM identities WHERE identity_id=?",(obj["jason_owner_identity"],)).fetchone()
    need(row is not None and json.loads(row[0])==dict(identity_id=obj["jason_owner_identity"],
            identity_type="human",organization_id=obj["organization_id"],status="active"),
         "OWNER_IDENTITY")
    return {"owner_oid":obj["jason_owner_object_id"],"tenant":obj["microsoft_tenant_id"],
            "identity_id":obj["jason_owner_identity"],"policy_sha256":digest(raw)}


def control_state():
    return json.loads(installer.read(ROOT/"production-control-state.json",0,0o600,fixed_read=True))


def drift_state():
    return json.loads(installer.read(ROOT/"production-drift.json",0,0o600,fixed_read=True))


def health(anchor):
    data=json.loads(installer.run("/usr/bin/python3","-I","-B","-c",HEALTH,anchor,timeout=180))
    need(data["revision"]==anchor and re.fullmatch(r"[0-9a-f]{64}",data["coordinated_readback_sha256"]),
         "NATIVE_HEALTH")
    return data


def paths(host, breaker_id):
    need(re.fullmatch(r"[0-9a-f]{64}",breaker_id),"BREAKER_ID")
    return (host.p.LEDGER/("breaker-"+breaker_id+".intent.json"),
            host.p.LEDGER/("breaker-"+breaker_id+".result.json"))


def observe(host):
    ctl=control_state()
    lkg=ctl["last_known_good"]["manifest"]
    anchor=lkg["revision"]
    need(re.fullmatch(r"[0-9a-f]{40}",anchor) and lkg["host_revision"]==anchor
         and lkg["complete"] is True,"LKG")
    # Limits come from the installed, exact LKG version of the existing policy,
    # not new hardcoded retry/expiry settings or an altered current policy.
    policy_raw=installer.git("show",anchor+":"+recovery.POLICY_PATH)
    policy=json.loads(policy_raw)
    drift=drift_state()
    tracker=json.loads(installer.read(TRACK,1000,0o600))
    row=checked_history(ctl,drift,tracker,policy,utcnow())
    intent,result=paths(host,row["breaker_id"])
    need(not os.path.lexists(intent) and not os.path.lexists(result),"ALREADY_ATTEMPTED")
    need(not recovery.transaction_busy(ROOT/"production-transaction.lock"),"TRANSACTION_BUSY")
    need(installer.run("/usr/bin/systemctl","--failed","--no-legend","--plain",timeout=15).strip()==b"",
         "FAILED_SYSTEM_UNIT")
    # Root-custodied, independently installed verifier. Its exact bytes and
    # the operator request client are bound to the Owner's displayed scope.
    worker_sha=digest(installer.read(WORKER,0,0o444))
    operator_sha=digest(installer.read(OPERATOR,1000,0o755))
    native=host.native_observation()
    verified=health(anchor)
    need(native["readback"]["host_revision"]==anchor,"NATIVE_HOST_ANCHOR")
    need(verified["coordinated_readback_sha256"]==digest(host.p.canonical(native["readback"])),
         "NATIVE_READBACK_CHANGED")
    # Record stable material only. Fresh timestamps and clean sample history
    # are rechecked after authentication and retained in the durable intent.
    scope={"action":ACTION,"source_sha":host.candidate,"reviewed_sha":host.reviewed,
           "breaker_id":row["breaker_id"],"breaker":ctl["circuit_breaker"],
           "legacy_lkg_revision":anchor,"legacy_lkg_sha256":digest(host.p.canonical(lkg)),
           "native":native,"native_health":verified,"prior_automatic_attempts":row["attempts"],
           "recovery_policy_sha256":digest(policy_raw),"owner":owner_policy(host),
           "native_transition_worker_sha256":worker_sha,"operator_client_sha256":operator_sha,
           "reset_retry_budget":False,"production_container_replacement_allowed":False,
           "provider_mutations_allowed":False,"standing_authority":False}
    return scope,{"root_drift":drift,"clean_observations":row["clean_observations"]}


def require_closed(host, scope):
    ctl=control_state()
    b=ctl["circuit_breaker"]
    lkg=ctl["last_known_good"]["manifest"]
    anchor=scope["legacy_lkg_revision"]
    need(b["state"]=="closed" and b["reason"]=="root_verified_revalidate"
         and b["revalidated_revision"]==anchor
         and digest(host.p.canonical(lkg))==scope["legacy_lkg_sha256"],"ROOT_CLOSEOUT")
    need(host.gates()["legacy_lkg"]==anchor
         and host.native_observation()==scope["native"]
         and health(anchor)==scope["native_health"],"INDEPENDENT_CLOSEOUT")
    return b


def execute(host, scope, actor, *, ports=None):
    """One authorized action; verify actual readback even if response is lost."""
    port = ports or sys.modules[__name__]
    need(actor==scope["owner"]["owner_oid"]==host.p.OWNER_OID,"OWNER")
    current,observations=port.observe(host)
    need(current==scope,"SCOPE_CHANGED")
    scope_hash=digest(host.p.canonical(scope))
    intent,result=port.paths(host,scope["breaker_id"])
    # Same root-custodied durable ledger used by activation; exclusive intent
    # keyed by breaker identity, so a newer source SHA cannot replay it.
    if not os.path.lexists(host.p.LEDGER):
        host.p.LEDGER.mkdir(mode=0o700);installer.sync(host.p.LEDGER.parent)
    installer.root_dir(host.p.LEDGER)
    need(stat.S_IMODE(host.p.LEDGER.stat().st_mode)==0o700,"LEDGER_MODE")
    installer.write_root(intent,None,host.p.canonical(
        {"scope":scope,"scope_sha256":scope_hash,"owner_oid":actor,
         "decision":"approve","authenticated_at":utcnow().isoformat(),
         "observations":observations}),0o400)
    error=None
    try:
        port.request(host,scope)
    except Exception as exc:
        error=type(exc).__name__
    try:
        breaker=port.require_closed(host,scope)
    except Exception as exc:
        installer.write_root(result,None,host.p.canonical(
            {"status":"native_revalidation_not_verified","scope_sha256":scope_hash,
             "at":utcnow().isoformat(),"request_error":error,"readback_error":type(exc).__name__}),0o400)
        raise
    installer.write_root(result,None,host.p.canonical(
        {"status":"native_revalidation_verified","scope_sha256":scope_hash,
         "at":utcnow().isoformat(),"breaker":breaker,"request_error":error}),0o400)
    return scope_hash


def request(host,scope):
    need(digest(installer.read(WORKER,0,0o444))==scope["native_transition_worker_sha256"]
         and digest(installer.read(OPERATOR,1000,0o755))==scope["operator_client_sha256"],
         "NATIVE_CLIENT_CHANGED")
    # The ordinary installed root transition still independently checks the
    # exact host LKG fingerprint, fresh protected drift and native readback.
    # No direct state write, new automatic permit, or root execution of
    # operator-owned source is allowed here.
    installer.run(*installer.AL,"/usr/bin/python3","-I","-B","-c",REQUEST,
                  scope["legacy_lkg_revision"],timeout=145)


def run_cli(*,host,inspect_only,expected_scope,verify_bundle):
    scope,_=observe(host)
    scope_hash=digest(host.p.canonical(scope))
    print(json.dumps({"status":"manual_revalidation_preflight_passed",
                      "scope_sha256":scope_hash,"scope":scope},sort_keys=True),flush=True)
    if inspect_only:
        return
    need(expected_scope==scope_hash and sys.stdin.isatty() and sys.stdout.isatty(),"INTERACTIVE_SCOPE")
    from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
    actor=owner_sign_in()
    need(actor==scope["owner"]["owner_oid"],"OWNER")
    need(input("Type "+ACTION+" "+scope_hash+" to authorize only this native revalidation: ").strip()
         ==ACTION+" "+scope_hash,"EXACT_DECISION")
    verify_bundle(host.candidate,host.reviewed)
    result=execute(host,scope,actor)
    print(json.dumps({"status":"native_revalidation_verified","scope_sha256":result}),flush=True)


# Stable installed operator entrypoint. The historical current-install CLI
# accepts only its original bootstrap closure; the independently enrolled
# maintenance anchor has a larger, separately pinned closure. Do not mutate
# that closure or execute caller-supplied Python to invoke the manual action.
def require_sealed_root_entry():
    need(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode
         and Path(__file__).resolve() == TRUSTED_ROOT_ENTRY,
         "PINNED_ROOT_ENTRY_REQUIRED")


def sealed_root_main(argv=None):
    """Re-use the pinned maintenance-anchor source gate and original action."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Existing exact Owner native breaker revalidation")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--reviewed", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--inspect", action="store_true")
    args = parser.parse_args(argv)
    require_sealed_root_entry()
    need(re.fullmatch(r"[0-9a-f]{40}", args.candidate) is not None
         and re.fullmatch(r"[0-9a-f]{40}", args.reviewed) is not None
         and re.fullmatch(r"[0-9a-f]{64}", args.scope) is not None,
         "FIXED_CLI_SCOPE_FORMAT")

    # The independently installed anchor checks every Root-owned byte,
    # its immutable enrollment pins, exact file modes and absence of extras.
    # No generic privilege launcher, new approval path or new state writer.
    from tools import owner_objective_maintenance_anchor as anchor

    pinned, policy = anchor.verify_anchor()
    entry_rel = str(TRUSTED_ROOT_ENTRY.relative_to(anchor.ANCHOR))
    need(pinned["files_sha256"].get(entry_rel)
         == digest(anchor.pinned_bytes(TRUSTED_ROOT_ENTRY)),
         "FIXED_CLI_ROOT_PIN_CHANGED")
    anchor.verify_review_source(policy, args.candidate, args.reviewed)
    host = installer.Host(policy, args.candidate, args.reviewed)

    def review_after_owner_sign_in(candidate, reviewed):
        current, current_policy = anchor.verify_anchor()
        need(current == pinned, "FIXED_CLI_ANCHOR_CHANGED")
        need(current["files_sha256"].get(entry_rel)
             == digest(anchor.pinned_bytes(TRUSTED_ROOT_ENTRY)),
             "FIXED_CLI_ROOT_PIN_CHANGED")
        anchor.verify_review_source(current_policy, candidate, reviewed)

    # run_cli already enforces a matching scoped TTY decision, fresh Microsoft
    # Owner sign-in, one immutable native intent and independent Root closeout.
    run_cli(host=host, inspect_only=args.inspect, expected_scope=args.scope,
            verify_bundle=review_after_owner_sign_in)


if __name__ == "__main__":
    sealed_root_main()
