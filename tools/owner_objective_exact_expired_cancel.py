#!/usr/bin/env python3
"""Exact Owner-authenticated recovery of expired signed, unclaimed Root plans.

The original three-plan follow-up remains the unchanged default. The explicit
--current-exact-pair option permits only two additional reviewed historic IDs.
Both paths reuse the existing Root store and canonical Runtime repository.
No generic cancel service, approval-limit change, or service restart.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

IDS = {
    "planapproval-objective-628ee65648664fd9d562948d941c745c": {
        "scope": "628ee65648664fd9d562948d941c745c6cf2456b24aa392b914bdc18ac7f00c1",
        "candidate": "93e4673eff3d780fbf44340994c7f421f61909dd",
        "state": "indeterminate",
        "reason": "native_verified_receipt_pending",
    },
    "planapproval-objective-dfed6f08a83b93c6bcc7fc13d2660131": {
        "scope": "dfed6f08a83b93c6bcc7fc13d26601311cd4645efe852a6ff36ee664f214e7c8",
        "candidate": "14acd22172fee71f084b9cce49fe1677f03c3e0b",
        "state": "blocked",
        "reason": "decision_validation_OperationalError",
    },
    "planapproval-objective-6e265f2aaee489d981c9534b7213b7dc": {
        "scope": "6e265f2aaee489d981c9534b7213b7dcd17ab70b5056c838bea577dbc73b74fc",
        "candidate": "449fc18de4eff15ce31a144a615ed9630e197f90",
        "state": "blocked",
        "reason": "decision_validation_OperationalError",
        "evidence_schema": "root-expired-one-followup-v1",
    },
}
# This is an additional exact Owner-authorized pair, not a general cancel API.
# The historical three-plan follow-up above retains its original default path.
CURRENT_PAIR_IDS = {
    "planapproval-objective-c6f4d7952477ae53772c44854e89821e": {
        "scope": "c6f4d7952477ae53772c44854e89821edbb688f7eda306975db731ac935c4e82",
        "candidate": "d5ea1e972d1eb52cf6c5df5d61170af439430f3c",
        "state": "indeterminate", "reason": "native_verified_receipt_pending",
    },
    "planapproval-objective-b98276f2afa440947699598a87fbcbcb": {
        "scope": "b98276f2afa440947699598a87fbcbcb879ae9caa47c70bcc9f4ec3a13756ff6",
        "candidate": "b273c64be125ee4a80226a29e921879c00e9c2cf",
        "state": "indeterminate", "reason": "native_verified_receipt_pending",
    },
}
CURRENT_PAIR_ACTION = "CANCEL-EXACT-TWO-EXPIRED-UNCLAIMED-ROOT-PLANS"
ROOT_DIR = Path("/var/lib/jason-owner-release/objectives")
ROOT_TRUST = Path("/usr/local/lib/jason/owner-objective/trusted")
NATIVE = Path("/usr/local/lib/jason/scoped-backport")
CANONICAL_DB = Path("/var/lib/jason/openclaw/universal-approvals.sqlite3")
WORKER_LOCK = ROOT_DIR / "worker.lock"
REQUESTS = Path("/var/lib/jason/authority/owner-objective-inbox/requests")
LOGIN = ROOT_TRUST / "tools/scoped_backport_four_unit_drift_reconcile.py"
LOGIN_SHA = "703af40ff7761c7c7d7c8257c62c70f9c4486b9f0880b478031d3b45125bbbdc"
ROOT_WORKER = ROOT_TRUST / "tools/owner_objective_root_worker.py"
WORKER_SHA = "89f15ef76bf035a5a1c4dba4eea543cd16e147ece31d078d42a33ce2378ed3b5"
DENIAL = "owner_revoked_exact_expired_unclaimed"
ACTION = "CANCEL-EXACT-ONE-EXPIRED-UNCLAIMED-ROOT-PLAN"
REPO = Path("/var/lib/jason-scoped-backport/coordinated/source.git")
STAGE_ROOT = Path("/run/jason-expired-cancel")
CANDIDATE_PATH = "tools/owner_objective_exact_expired_cancel.py"
CONTROL = Path("/var/lib/jason/openclaw/release-manager/production-control-state.json")
DRIFT = Path("/var/lib/jason/openclaw/release-manager/production-drift.json")
INITIAL_LEDGER = Path("/etc/jason-owner-release/native-objective-current-install-ledger")


def need(ok, name):
    if not ok:
        raise PermissionError("ROOT_EXPIRED_CANCEL_" + name)


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode()



def verify_exact_main_stage(source_sha):
    """Require reviewed protected main and Root-owned immutable one-use bytes."""
    need(re.fullmatch(r"[0-9a-f]{40}", source_sha or "") is not None,
         "REVIEWED_SOURCE_REQUIRED")
    candidate = STAGE_ROOT / source_sha[:12] / "owner_objective_exact_expired_cancel.py"
    m = candidate.lstat()
    need(Path(__file__).resolve() == candidate and not candidate.is_symlink()
         and stat.S_ISREG(m.st_mode) and m.st_uid == m.st_gid == 0
         and m.st_nlink == 1 and stat.S_IMODE(m.st_mode) == 0o444,
         "REVIEWED_ROOT_SOURCE_CUSTODY")
    for directory in (STAGE_ROOT, STAGE_ROOT / source_sha[:12]):
        meta = directory.lstat()
        need(not directory.is_symlink() and stat.S_ISDIR(meta.st_mode)
             and meta.st_uid == meta.st_gid == 0 and not (meta.st_mode & 0o022),
             "REVIEWED_ROOT_STAGE_DIRECTORY")
    env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_TERMINAL_PROMPT": "0"}
    def git(*args):
        out = subprocess.run(["/usr/bin/git", "-C", str(REPO), *args],
                             cwd="/", env=env, capture_output=True, timeout=35)
        need(out.returncode == 0 and len(out.stdout) <= 1000000,
             "REVIEWED_PROTECTED_SOURCE")
        return out.stdout
    need(git("remote", "get-url", "origin").strip()
         == b"https://github.com/al-teamaot-com/jason.git", "REVIEWED_ORIGIN")
    need(git("ls-remote", "origin", "refs/heads/main") ==
         (source_sha + "\trefs/heads/main\n").encode(), "REVIEWED_MAIN_CHANGED")
    need(git("cat-file", "blob", source_sha + ":" + CANDIDATE_PATH)
         == candidate.read_bytes(), "REVIEWED_BLOB_CHANGED")
    control = json.loads(CONTROL.read_text())
    drift = json.loads(DRIFT.read_text())
    need(control["circuit_breaker"]["state"] == "closed"
         and drift["status"] == "pass" and not drift["problems"],
         "PRODUCTION_SAFETY_GATE")

def root_modules():
    need(os.geteuid() == 0 and sys.flags.isolated == 1, "ISOLATED_ROOT_REQUIRED")
    for f, expected in ((LOGIN, LOGIN_SHA), (ROOT_WORKER, WORKER_SHA)):
        m = f.lstat()
        need(stat.S_ISREG(m.st_mode) and not f.is_symlink() and m.st_uid == m.st_gid == 0
             and m.st_nlink == 1 and not (m.st_mode & 0o022)
             and sha256(f.read_bytes()).hexdigest() == expected, "PINNED_ROOT_SOURCE")
    sys.path.insert(0, str(ROOT_TRUST))
    sys.path.insert(0, str(NATIVE))
    from tools import owner_objective_root_worker as worker
    cfg = json.loads(worker.root_read(worker.CONFIG, 0o600))
    need(cfg.get("enabled") is True and cfg.get("schema_version") == "2.0",
         "NATIVE_ROOT_NOT_ACTIVE")
    store, _, ports, _, _ = worker.runtime(cfg, recover_interrupted=False)
    need(ports["current_owner_identity"](cfg["tenant_id"], cfg["owner_oid"])
         == cfg["owner_identity_id"], "OWNER_IDENTITY_INACTIVE")
    return worker, store, ports, cfg


@contextmanager
def worker_lock():
    fd = os.open(WORKER_LOCK, os.O_RDWR | os.O_NOFOLLOW)
    try:
        m = os.fstat(fd)
        need(stat.S_ISREG(m.st_mode) and m.st_uid == m.st_gid == 0 and
             stat.S_IMODE(m.st_mode) == 0o600 and m.st_nlink == 1,
             "WORKER_LOCK_IDENTITY")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def read_canonical():
    import sqlite3
    return sqlite3.connect("file:" + str(CANONICAL_DB) + "?mode=ro",
                           uri=True, timeout=4)


def audit_plan(store, ports, cfg, db, approval_id, *, accept_revoked=False, exact_pair=False):
    bound = (CURRENT_PAIR_IDS if exact_pair else IDS)[approval_id]
    if exact_pair:
        # Root's signed-plan store and the independent native first-trust
        # installer must both prove no effects before an expired cancellation.
        meta = INITIAL_LEDGER.lstat()
        need(stat.S_ISDIR(meta.st_mode) and not INITIAL_LEDGER.is_symlink()
             and meta.st_uid == os.geteuid() and not meta.st_mode & 0o022,
             "EXACT_PAIR_NATIVE_LEDGER_CUSTODY")
        for suffix in (".intent.json", ".result.json", ".initial-ready.json"):
            need(not os.path.lexists(INITIAL_LEDGER / (bound["scope"] + suffix)),
                 "EXACT_PAIR_NATIVE_EFFECT_PRESENT")
        need(not os.path.lexists(INITIAL_LEDGER / (
             approval_id + ".initial-teams-consumed.json")),
             "EXACT_PAIR_NATIVE_EFFECT_PRESENT")
    path = ROOT_DIR / approval_id
    status = store.status(approval_id=approval_id)
    need(status["state"] in (("awaiting_step", "revoked") if accept_revoked else ("awaiting_step",)),
         "ROOT_PLAN_NOT_UNCLAIMED")
    names = {f.name for f in path.iterdir() if f.is_file()}
    base = {"enrollment.json", "verified-decision.json", "delivery-claim.json",
            "delivery.json", "root-plan.lock"}
    need(names == (base | ({"revoked.json"} if status["state"] == "revoked" else set())),
         "EXTRA_ROOT_PLAN_FILES")
    enrolled = store._read(path / "enrollment.json")
    decision = store._read(path / "verified-decision.json")
    need(enrolled.get("approval_id") == approval_id
         and decision.get("plan_fingerprint") == enrolled.get("plan_fingerprint"),
         "ROOT_PLAN_FINGERPRINT")
    scope = enrolled["material"]["scope"]
    steps = enrolled["material"]["requests"]
    args = steps[0]["arguments"] if len(steps) == 1 else {}
    need(args.get("action_id") == "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
         and args.get("component_id") == "approval-infrastructure"
         and args.get("scope_sha256") == bound["scope"]
         and args.get("candidate_sha") == bound["candidate"]
         and scope.get("plan_id") == "plan-" + approval_id
         and scope.get("organization_id") == "aot"
         and scope.get("allowed_clients") == []
         and scope.get("allowed_capabilities") == ["release.approval.maintenance.refresh"]
         and scope.get("production_allowed") is True
         and datetime.now(timezone.utc) >= datetime.fromisoformat(scope["expires_at"]),
         "PLAN_SCOPE_OR_EXPIRY")
    envelope = decision["signed_envelope"]
    machine = ports["authenticator"].authenticate(envelope)
    need(machine in ports["allowed_machine_identities"]
         and envelope.get("kind") == "conversation.turn"
         and envelope.get("channel") == "msteams"
         and envelope.get("transport_identity", {}).get("microsoft_tenant_id") == cfg["tenant_id"]
         and envelope.get("transport_identity", {}).get("microsoft_object_id") == cfg["owner_oid"]
         and envelope.get("interaction", {}).get("approval_id") == approval_id
         and envelope.get("interaction", {}).get("decision") == "approve"
         and envelope.get("interaction", {}).get("channel_response_id") == envelope.get("message_id"),
         "ORIGINAL_SIGNED_OWNER_DECISION")
    row = db.execute("SELECT state,progress_json FROM universal_plan_progress "
                     "WHERE approval_id=?", (approval_id,)).fetchone()
    need(row is not None, "MISSING_CANONICAL_PROGRESS")
    progress = json.loads(row[1])
    canonical_denied = (row[0] == "denied" and progress.get("reason_code") == DENIAL)
    need(canonical_denied if status["state"] == "revoked" and row[0] == "denied"
         else (row[0] == bound["state"] and progress.get("reason_code") == bound["reason"]),
         "CANONICAL_PROGRESS_CHANGED")
    material = db.execute("SELECT material_json FROM universal_plan_requests "
                          "WHERE approval_id=?", (approval_id,)).fetchone()
    need(material is not None and json.loads(material[0]) == enrolled["material"],
         "CANONICAL_ENROLLMENT_CHANGED")
    receipt = db.execute("SELECT response_json FROM approval_decision_receipts "
                         "WHERE approval_id=?", (approval_id,)).fetchall()
    grants = db.execute("SELECT plan_id,approver,fingerprint,scope_json,decided_at "
                        "FROM plan_grants WHERE approval_id=?", (approval_id,)).fetchall()
    need(len(receipt) == len(grants) == 1, "ORIGINAL_GRANT_OR_RECEIPT")
    rec = json.loads(receipt[0][0])
    grant = grants[0]
    expiry = datetime.fromisoformat(scope["expires_at"])
    need(rec.get("decision") == "approve" and rec.get("channel") == "microsoft_teams"
         and rec.get("approval_id") == approval_id
         and rec.get("authentication_evidence_hash") == decision["evidence_sha256"]
         and rec.get("channel_response_id") == envelope["message_id"]
         and rec.get("approver_identity_id") == cfg["owner_identity_id"]
         and grant[0] == "plan-" + approval_id and grant[1] == cfg["owner_identity_id"]
         and grant[2] == decision["plan_fingerprint"]
         and json.loads(grant[3]) == scope
         and datetime.fromisoformat(grant[4]) <= expiry
         and datetime.fromisoformat(rec["decided_at"]) <= expiry,
         "SIGNATURE_GRANT_DECISION_BINDING")
    for table in ("approval_continuation_claims", "universal_plan_step_results"):
        need(db.execute("SELECT 1 FROM " + table + " WHERE approval_id=? LIMIT 1",
                        (approval_id,)).fetchone() is None,
             "ORIGINAL_EXECUTION_OR_STEP_RESULT")
    evidence = dict(schema=bound.get("evidence_schema","root-expired-two-exact-cancel-v1"),
                    approval_id=approval_id,
                    scope_sha256=bound["scope"], candidate_sha=bound["candidate"],
                    enrollment_sha256=sha256(canon(enrolled)).hexdigest(),
                    signed_evidence_sha256=decision["evidence_sha256"],
                    owner_id=cfg["owner_identity_id"])
    digest = sha256(canon(evidence)).hexdigest()
    if status["state"] == "revoked":
        need(store._read(path / "revoked.json") == {
            "approval_id": approval_id, "verified_revocation_sha256": digest},
            "REVOCATION_RECEIPT_CHANGED")
    return {"approval_id": approval_id, "scope_sha256": bound["scope"],
            "root_state": status["state"], "canonical_state": row[0],
            "signed_original_verified": True, "receipt_digest": digest}


def verify_worker_queue(store):
    directory = REQUESTS
    m = directory.lstat()
    need(stat.S_ISDIR(m.st_mode) and not directory.is_symlink()
         and m.st_uid == m.st_gid == 1000 and stat.S_IMODE(m.st_mode) == 0o700,
         "ROOT_QUEUE_IDENTITY")
    # Require empty (not merely absence of one known plan) for the short
    # two-plan revocation transaction.
    need(not any(directory.iterdir()), "ROOT_QUEUE_NONEMPTY")


def require_one_new_only(rows):
    """Prior two must be terminal; only the new expired plan may change."""
    indexed = {row["approval_id"]: row for row in rows}
    prior = tuple(IDS)[:2]
    target = tuple(IDS)[2]
    need(set(indexed) == set(IDS) and len(rows) == 3
         and all(indexed[aid]["root_state"] == "revoked"
                 and indexed[aid]["canonical_state"] == "denied"
                 for aid in prior)
         and (indexed[target]["root_state"], indexed[target]["canonical_state"])
            in (("awaiting_step", "blocked"), ("revoked", "blocked"),
                ("revoked", "denied")),
         "EXACT_TWO_PRIOR_TERMINAL_ONE_FOLLOWUP_UNCLAIMED")


def require_exact_current_pair(rows):
    # Both original signed decisions are expired and unclaimed. A partial
    # previous Root-only revocation may be resumed; other states fail closed.
    need(len(rows) == len(CURRENT_PAIR_IDS) and
         {item["approval_id"] for item in rows} == set(CURRENT_PAIR_IDS) and
         all((item["root_state"], item["canonical_state"]) in (
             ("awaiting_step", "indeterminate"),
             ("revoked", "indeterminate"),
             ("revoked", "denied")) for item in rows),
         "EXACT_CURRENT_PAIR_ONLY_UNCLAIMED_OR_REVOKED")


def inspect(store, ports, cfg, *, exact_pair=False):
    ids = CURRENT_PAIR_IDS if exact_pair else IDS
    with read_canonical() as db:
        result = [audit_plan(store, ports, cfg, db, aid,
                             accept_revoked=True, exact_pair=exact_pair)
                  for aid in ids]
    require_exact_current_pair(result) if exact_pair else require_one_new_only(result)
    return result


def reconcile_canonical(ids, policy_digest):
    # Use the existing production Runtime request repository method, not a
    # hand-edited SQLite update. All Root tombstones are already durable.
    code = """
import json,sys
from datetime import datetime,timezone
sys.path.insert(0,'/app/implementation')
from orchestrator.teams_plan_request_repository import PlanRequestRepository
ids=json.loads(sys.argv[1])
repo=PlanRequestRepository('/var/lib/jason/openclaw/universal-approvals.sqlite3',
    current_policy_digest=sys.argv[2])
for aid,expected in ids.items():
    current=repo.progress(aid)
    if current['state']=='denied' and current['reason_code']=='owner_revoked_exact_expired_unclaimed':
        continue
    assert current['state']==expected['state'] and current['reason_code']==expected['reason']
    repo.record_progress(aid,state='denied',now=datetime.now(timezone.utc),
       completed_steps=0,current_execution_id=None,
       reason_code='owner_revoked_exact_expired_unclaimed')
    after=repo.progress(aid)
    assert after['state']=='denied' and after['reason_code']=='owner_revoked_exact_expired_unclaimed'
    print('CANONICAL_TERMINAL='+aid,flush=True)
"""
    cmd = ["/usr/bin/docker", "exec", "jason-runtime", "python", "-I", "-B",
           "-c", code, json.dumps(dict(ids)), policy_digest]
    run = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                         env={"PATH": "/usr/bin:/bin", "DOCKER_HOST": "unix:///var/run/docker.sock"})
    need(run.returncode == 0, "CANONICAL_NATIVE_RECONCILIATION_FAILED")
    return run.stdout.strip()


def apply(store, ports, cfg, owner, *, exact_pair=False):
    need(owner == cfg["owner_oid"], "OWNER_REAUTHENTICATION_CHANGED")
    ids = CURRENT_PAIR_IDS if exact_pair else IDS
    with worker_lock():
        verify_worker_queue(store)
        with read_canonical() as db:
            before = [audit_plan(store, ports, cfg, db, aid,
                                 accept_revoked=True, exact_pair=exact_pair)
                      for aid in ids]
        require_exact_current_pair(before) if exact_pair else require_one_new_only(before)
        for item in before:
            if item["root_state"] == "revoked":
                continue
            store.revoke_from_root(approval_id=item["approval_id"],
                                   verified_revocation_sha256=item["receipt_digest"])
        with read_canonical() as db:
            root_verification = [audit_plan(store, ports, cfg, db, aid,
                                           accept_revoked=True, exact_pair=exact_pair)
                                 for aid in ids]
        need(all(item["root_state"] == "revoked" for item in root_verification),
             "ROOT_REVOCATION_NOT_DURABLE")
        print(reconcile_canonical(ids, ports["policy_digest"]), flush=True)
        with read_canonical() as db:
            after = [audit_plan(store, ports, cfg, db, aid,
                                accept_revoked=True, exact_pair=exact_pair)
                     for aid in ids]
        need(all(item["root_state"] == "revoked" and item["canonical_state"] == "denied"
                 for item in after), "TERMINAL_BOTH_STORES_NOT_VERIFIED")
        return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--reviewed-sha")
    parser.add_argument("--current-exact-pair", action="store_true",
                        help="exact two expired signed plans; preserve default historical mode")
    options = parser.parse_args()
    need(options.inspect != options.apply, "EXACT_MODE_REQUIRED")
    worker, store, ports, cfg = root_modules()
    current = inspect(store, ports, cfg, exact_pair=options.current_exact_pair)
    print(("EXACT_CURRENT_TWO_EXPIRED_UNCLAIMED=" if options.current_exact_pair
           else "EXACT_ONE_NEW_PLAN_WITH_TWO_RETAINED_TERMINAL=") +
          json.dumps(current, sort_keys=True), flush=True)
    if options.inspect:
        return
    verify_exact_main_stage(options.reviewed_sha)
    need(sys.stdin.isatty() and sys.stdout.isatty(), "OWNER_INTERACTIVE_TERMINAL_REQUIRED")
    need(all(item["root_state"] in ("awaiting_step", "revoked") for item in current),
         "RECOVERY_SCOPE_CHANGED")
    name = "tools.scoped_backport_four_unit_drift_reconcile"
    spec = importlib.util.spec_from_file_location(name, LOGIN)
    need(spec is not None and spec.loader is not None, "PINNED_OWNER_SIGNER_MISSING")
    helper = importlib.util.module_from_spec(spec)
    sys.modules[name] = helper
    spec.loader.exec_module(helper)
    owner = helper.owner_sign_in()
    need(owner == cfg["owner_oid"], "OWNER_AUTHENTICATION_FAILED")
    action = CURRENT_PAIR_ACTION if options.current_exact_pair else ACTION
    prompt = input("Type " + action + " to confirm the exact expired plan targets: ")
    need(prompt.strip() == action, "OWNER_EXACT_SCOPE_NOT_CONFIRMED")
    verify_exact_main_stage(options.reviewed_sha)
    results = apply(store, ports, cfg, owner, exact_pair=options.current_exact_pair)
    print("VERIFIED_TERMINAL_CANCEL=" + json.dumps(results, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
