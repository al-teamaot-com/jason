"""Guard one additional expired unclaimed plan and retain two old revocations."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from tools import owner_objective_exact_expired_cancel as recovery


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    expiry = (now - timedelta(hours=1)).isoformat()
    before = (now - timedelta(hours=2)).isoformat()
    root = tmp_path / "root"
    root.mkdir()
    database = tmp_path / "canonical.sqlite3"
    monkeypatch.setattr(recovery, "ROOT_DIR", root)
    monkeypatch.setattr(recovery, "CANONICAL_DB", database)
    conf = {"owner_oid": "owner-oid", "owner_identity_id": "owner-identity",
            "tenant_id": "tenant"}
    class Signer:
        def authenticate(self, message):
            if message.get("signature") != "valid":
                raise PermissionError("SIGNED_ORIGINAL_NOT_VALID")
            return "signed-gateway"
    ports = dict(authenticator=Signer(),
                 allowed_machine_identities=frozenset({"signed-gateway"}),
                 current_owner_identity=lambda t, o: conf["owner_identity_id"])
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_progress(approval_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,progress_json TEXT NOT NULL);
            CREATE TABLE universal_plan_requests(approval_id TEXT PRIMARY KEY,
                material_json TEXT NOT NULL);
            CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT);
            CREATE TABLE plan_grants(plan_id TEXT,approval_id TEXT,approver TEXT,
                fingerprint TEXT,scope_json TEXT,decided_at TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)
        for aid, meta in recovery.IDS.items():
            folder = root / aid
            folder.mkdir()
            envelope = {"kind": "conversation.turn", "channel": "msteams",
                        "signature": "valid", "message_id": "message-" + aid[-8:],
                        "transport_identity": {"microsoft_tenant_id": conf["tenant_id"],
                                               "microsoft_object_id": conf["owner_oid"]},
                        "interaction": {"approval_id": aid, "decision": "approve",
                                        "channel_response_id": "message-" + aid[-8:]}}
            scope = dict(plan_id="plan-" + aid, organization_id="aot",
                         allowed_clients=[], production_allowed=True,
                         allowed_capabilities=["release.approval.maintenance.refresh"],
                         expires_at=expiry)
            material = dict(scope=scope, requests=[
                {"arguments": {"action_id": "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                               "component_id": "approval-infrastructure",
                               "scope_sha256": meta["scope"],
                               "candidate_sha": meta["candidate"]}}])
            enrolled = dict(approval_id=aid, plan_fingerprint="fingerprint",
                            material=material)
            decision = dict(plan_fingerprint="fingerprint",
                            evidence_sha256="e"*64, signed_envelope=envelope)
            write(folder / "enrollment.json", enrolled)
            write(folder / "verified-decision.json", decision)
            write(folder / "delivery.json", {})
            write(folder / "delivery-claim.json", {})
            (folder / "root-plan.lock").write_text("")
            db.execute("INSERT INTO universal_plan_progress VALUES (?,?,?)",
                (aid,meta["state"],json.dumps(dict(reason_code=meta["reason"]))))
            db.execute("INSERT INTO universal_plan_requests VALUES (?,?)",
                       (aid,json.dumps(material)))
            db.execute("INSERT INTO approval_decision_receipts VALUES (?,?)",
                       (aid,json.dumps(dict(decision="approve",channel="microsoft_teams",
                           approval_id=aid,authentication_evidence_hash="e"*64,
                           channel_response_id=envelope["message_id"],
                           approver_identity_id=conf["owner_identity_id"],
                           decided_at=before))))
            db.execute("INSERT INTO plan_grants VALUES (?,?,?,?,?,?)",
                       ("plan-"+aid,aid,conf["owner_identity_id"],"fingerprint",
                        json.dumps(scope),before))

    class Store:
        def _read(self, path):
            return json.loads(Path(path).read_text())
        def status(self, *, approval_id):
            files = {x.name for x in (root / approval_id).iterdir()}
            return {"state": ("revoked" if "revoked.json" in files else
                              "indeterminate" if "claim-0.json" in files else "awaiting_step")}
        def revoke_from_root(self, *, approval_id, verified_revocation_sha256):
            assert not (root / approval_id / "revoked.json").exists()
            write(root / approval_id / "revoked.json",
                {"approval_id": approval_id,
                 "verified_revocation_sha256": verified_revocation_sha256})
    store = Store()
    # Actual live inputs: the original two plans are already Root revoked and
    # canonically denied. Only the third is still expired and unclaimed.
    for aid in tuple(recovery.IDS)[:2]:
        with sqlite3.connect(database) as db:
            original = recovery.audit_plan(store, ports, conf, db, aid,
                                           accept_revoked=True)
            store.revoke_from_root(approval_id=aid,
                                   verified_revocation_sha256=original["receipt_digest"])
            db.execute("UPDATE universal_plan_progress SET state=?,progress_json=? "
                       "WHERE approval_id=?", ("denied", json.dumps(dict(
                           reason_code=recovery.DENIAL, completed_steps=0)), aid))
    return SimpleNamespace(root=root, db=database, store=store, cfg=conf, ports=ports)


def audit(prepared, identifier=None):
    aid = identifier or next(iter(recovery.IDS))
    with sqlite3.connect(prepared.db) as db:
        return recovery.audit_plan(prepared.store,prepared.ports,prepared.cfg,db,aid,
                                   accept_revoked=True)


def test_two_originals_remain_revoked_and_one_new_expired_plan_is_unclaimed(prepared):
    with sqlite3.connect(prepared.db) as db:
        rows = [recovery.audit_plan(prepared.store, prepared.ports,
                                    prepared.cfg, db, aid, accept_revoked=True)
                for aid in recovery.IDS]
    assert len(rows)==3
    assert all(r["signed_original_verified"] and len(r["receipt_digest"])==64
               for r in rows)
    assert all(r["root_state"]=="revoked" and r["canonical_state"]=="denied"
               for r in rows[:2])
    assert rows[2]["root_state"]=="awaiting_step"
    assert rows[2]["canonical_state"]=="blocked"
    recovery.require_one_new_only(rows)


@pytest.mark.parametrize("change", (
    "old_claim", "old_outcome", "extra_root_file", "signed_message_forged",
    "wrong_owner", "wrong_scope", "wrong_candidate", "wrong_state",
    "changed_decision_hash", "changed_grant", "new_step_result",
    "missing_receipt", "unexpired", "wrong_client", "different_approval",
))
def test_fail_closed_on_exact_cancellation_evidence_drift(prepared,change):
    aid=next(iter(recovery.IDS))
    root=prepared.root / aid
    e=json.loads((root/"enrollment.json").read_text())
    d=json.loads((root/"verified-decision.json").read_text())
    with sqlite3.connect(prepared.db) as db:
        if change=="old_claim":
            write(root/"claim-0.json",{})
        elif change=="old_outcome":
            write(root/"outcome-0.json",{})
        elif change=="extra_root_file":
            (root/"unknown.json").write_text("{}")
        elif change=="signed_message_forged":
            d["signed_envelope"]["signature"]="forged"
            write(root/"verified-decision.json",d)
        elif change=="wrong_owner":
            d["signed_envelope"]["transport_identity"]["microsoft_object_id"]="other-owner"
            write(root/"verified-decision.json",d)
        elif change=="wrong_scope":
            e["material"]["requests"][0]["arguments"]["scope_sha256"]="0"*64
            write(root/"enrollment.json",e)
        elif change=="wrong_candidate":
            e["material"]["requests"][0]["arguments"]["candidate_sha"]="0"*40
            write(root/"enrollment.json",e)
        elif change=="wrong_state":
            db.execute("UPDATE universal_plan_progress SET state='completed' WHERE approval_id=?",(aid,))
        elif change=="changed_decision_hash":
            row=json.loads(db.execute("SELECT response_json FROM approval_decision_receipts WHERE approval_id=?",(aid,)).fetchone()[0])
            row["authentication_evidence_hash"]="0"*64
            db.execute("UPDATE approval_decision_receipts SET response_json=? WHERE approval_id=?",(json.dumps(row),aid))
        elif change=="changed_grant":
            db.execute("UPDATE plan_grants SET fingerprint='bad' WHERE approval_id=?",(aid,))
        elif change=="new_step_result":
            db.execute("INSERT INTO universal_plan_step_results VALUES (?)",(aid,))
        elif change=="missing_receipt":
            db.execute("DELETE FROM approval_decision_receipts WHERE approval_id=?",(aid,))
        elif change=="unexpired":
            e["material"]["scope"]["expires_at"]=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
            write(root/"enrollment.json",e)
        elif change=="wrong_client":
            e["material"]["scope"]["allowed_clients"]=["client"]
            write(root/"enrollment.json",e)
        elif change=="different_approval":
            e["approval_id"]="planapproval-objective-"+"f"*32
            write(root/"enrollment.json",e)
    with pytest.raises((PermissionError,KeyError)):
        audit(prepared,aid)


def test_only_new_root_is_revoked_before_canonical_denial(prepared,monkeypatch):
    order=[]
    monkeypatch.setattr(recovery,"worker_lock",lambda:nullcontext())
    monkeypatch.setattr(recovery,"verify_worker_queue",lambda store:None)
    def canonical(ids,policy_digest):
        assert set(ids)==set(recovery.IDS)
        assert all(prepared.store.status(approval_id=aid)["state"]=="revoked" for aid in ids)
        order.append("canonical_after_all_three_root_markers")
        with sqlite3.connect(prepared.db) as db:
            for aid in ids:
                db.execute("UPDATE universal_plan_progress SET state=?,progress_json=? WHERE approval_id=?",
                    ("denied",json.dumps(dict(reason_code=recovery.DENIAL)),aid))
        return "TERMINAL"
    monkeypatch.setattr(recovery,"reconcile_canonical",canonical)
    prepared.ports["policy_digest"]="test"
    after=recovery.apply(prepared.store,prepared.ports,prepared.cfg,
                         prepared.cfg["owner_oid"])
    assert order==["canonical_after_all_three_root_markers"]
    assert all(r["canonical_state"]=="denied" and r["root_state"]=="revoked" for r in after)
    assert audit(prepared)["root_state"]=="revoked"


def test_owner_signin_mismatch_denies_before_any_root_effect(prepared,monkeypatch):
    monkeypatch.setattr(recovery,"worker_lock",lambda:(_ for _ in ()).throw(
        AssertionError("worker lock must not be entered")))
    with pytest.raises(PermissionError,match="OWNER_REAUTHENTICATION_CHANGED"):
        recovery.apply(prepared.store,prepared.ports,prepared.cfg,"wrong-user")
    assert all(prepared.store.status(approval_id=aid)["state"]=="revoked"
               for aid in tuple(recovery.IDS)[:2])
    assert prepared.store.status(approval_id=tuple(recovery.IDS)[-1])["state"]=="awaiting_step"


def test_recovery_native_repository_is_bounded_and_uses_existing_service(monkeypatch):
    called=[]
    def run(cmd,**kwargs):
        called.append(cmd)
        assert cmd[:5]==["/usr/bin/docker","exec","jason-runtime","python","-I"]
        assert "PlanRequestRepository" in cmd[7]
        assert cmd[-2]==json.dumps(dict(recovery.IDS))
        assert cmd[-1]=="policy"
        return SimpleNamespace(returncode=0,stdout="native OK",stderr="")
    monkeypatch.setattr(recovery.subprocess,"run",run)
    assert recovery.reconcile_canonical(recovery.IDS,"policy")=="native OK"
    assert len(called)==1


def test_recovery_native_repository_fail_closed(monkeypatch):
    monkeypatch.setattr(recovery.subprocess,"run",
                        lambda *args,**kwargs:SimpleNamespace(returncode=1,stdout="",stderr="failed"))
    with pytest.raises(PermissionError,match="NATIVE_RECONCILIATION_FAILED"):
        recovery.reconcile_canonical(recovery.IDS,"policy")


def test_partial_root_revocation_recovers_using_same_exact_evidence(prepared, monkeypatch):
    target = tuple(recovery.IDS)[-1]
    proof = audit(prepared, target)
    prepared.store.revoke_from_root(
        approval_id=target, verified_revocation_sha256=proof["receipt_digest"])
    monkeypatch.setattr(recovery, "worker_lock", lambda: nullcontext())
    monkeypatch.setattr(recovery, "verify_worker_queue", lambda store: None)

    calls = []
    original = prepared.store.revoke_from_root
    def record(**kwargs):
        calls.append(kwargs["approval_id"])
        return original(**kwargs)
    prepared.store.revoke_from_root = record
    def reconcile(ids, policy_digest):
        with sqlite3.connect(prepared.db) as db:
            for aid in ids:
                assert prepared.store.status(approval_id=aid)["state"] == "revoked"
                db.execute("UPDATE universal_plan_progress SET state=?,progress_json=? "
                           "WHERE approval_id=?",
                           ("denied", json.dumps({"reason_code": recovery.DENIAL}), aid))
        return "terminal"
    monkeypatch.setattr(recovery, "reconcile_canonical", reconcile)
    prepared.ports["policy_digest"] = "test"
    result = recovery.apply(prepared.store, prepared.ports, prepared.cfg,
                            prepared.cfg["owner_oid"])
    assert calls == []
    assert len(result) == 3 and all(item["root_state"] == "revoked"
                                    and item["canonical_state"] == "denied" for item in result)


def test_changed_existing_revocation_receipt_denied(prepared):
    aid = next(iter(recovery.IDS))
    write(prepared.root / aid / "revoked.json", {
        "approval_id": aid, "verified_revocation_sha256": "0" * 64})
    with pytest.raises(PermissionError, match="REVOCATION_RECEIPT_CHANGED"):
        audit(prepared, aid)


def test_followup_refuses_other_active_or_unverified_priors(prepared):
    rows = [audit(prepared, aid) for aid in recovery.IDS]
    assert recovery.require_one_new_only(rows) is None
    unreviewed = [{**row} for row in rows]
    unreviewed[0]["canonical_state"] = "blocked"
    with pytest.raises(PermissionError, match="EXACT_TWO_PRIOR_TERMINAL"):
        recovery.require_one_new_only(unreviewed)
    unreviewed = [{**row} for row in rows]
    unreviewed[-1]["root_state"] = "indeterminate"
    with pytest.raises(PermissionError, match="EXACT_TWO_PRIOR_TERMINAL"):
        recovery.require_one_new_only(unreviewed)


def test_followup_root_claim_cannot_be_cancelled(prepared):
    target = tuple(recovery.IDS)[-1]
    write(prepared.root / target / "claim-0.json", {})
    with pytest.raises((PermissionError, KeyError)):
        audit(prepared, target)


@pytest.fixture
def current_pair_prepared(prepared, monkeypatch):
    # Reuse the full prior signed-plan fixtures and add exactly two new
    # historical signed approvals. Legacy Root revocations remain untouched.
    old = tuple(recovery.IDS)[-1]
    native = prepared.root / "native-first-trust-ledger"
    native.mkdir(mode=0o700)
    native.chmod(0o700)
    monkeypatch.setattr(recovery, "INITIAL_LEDGER", native)
    template_root = prepared.root / old
    original = json.loads((template_root / "enrollment.json").read_text())
    decision = json.loads((template_root / "verified-decision.json").read_text())
    for aid, bound in recovery.CURRENT_PAIR_IDS.items():
        folder = prepared.root / aid
        folder.mkdir()
        enrolled = json.loads(json.dumps(original))
        enrolled["approval_id"] = aid
        args = enrolled["material"]["requests"][0]["arguments"]
        args["scope_sha256"] = bound["scope"]
        args["candidate_sha"] = bound["candidate"]
        enrolled["material"]["scope"]["plan_id"] = "plan-" + aid
        signed = json.loads(json.dumps(decision))
        envelope = signed["signed_envelope"]
        envelope["message_id"] = "message-" + aid[-8:]
        envelope["interaction"]["approval_id"] = aid
        envelope["interaction"]["channel_response_id"] = envelope["message_id"]
        for filename, data in (("enrollment.json", enrolled),
                               ("verified-decision.json", signed),
                               ("delivery-claim.json", {}), ("delivery.json", {})):
            write(folder / filename, data)
        (folder / "root-plan.lock").write_text("")
        with sqlite3.connect(prepared.db) as db:
            db.execute("INSERT INTO universal_plan_progress VALUES (?,?,?)",
                       (aid, bound["state"], json.dumps({"reason_code": bound["reason"]})))
            db.execute("INSERT INTO universal_plan_requests VALUES (?,?)",
                       (aid, json.dumps(enrolled["material"])))
            db.execute("INSERT INTO approval_decision_receipts VALUES (?,?)",
                       (aid, json.dumps(dict(
                           approval_id=aid, decision="approve", channel="microsoft_teams",
                           authentication_evidence_hash=signed["evidence_sha256"],
                           channel_response_id=envelope["message_id"],
                           approver_identity_id=prepared.cfg["owner_identity_id"],
                           decided_at=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()))))
            db.execute("INSERT INTO plan_grants VALUES (?,?,?,?,?,?)",
                       ("plan-" + aid, aid, prepared.cfg["owner_identity_id"],
                        signed["plan_fingerprint"],
                        json.dumps(enrolled["material"]["scope"]),
                        (datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()))
    return prepared


def pair_audit(prepared, aid):
    with sqlite3.connect(prepared.db) as db:
        return recovery.audit_plan(prepared.store, prepared.ports, prepared.cfg,
                                   db, aid, accept_revoked=True, exact_pair=True)


def test_current_pair_exact_root_and_canonical_evidence(current_pair_prepared):
    e = current_pair_prepared
    rows = recovery.inspect(e.store, e.ports, e.cfg, exact_pair=True)
    assert [item["approval_id"] for item in rows] == list(recovery.CURRENT_PAIR_IDS)
    assert all(item["root_state"] == "awaiting_step" and
               item["canonical_state"] == "indeterminate" and
               item["signed_original_verified"] is True and
               len(item["receipt_digest"]) == 64 for item in rows)
    assert recovery.require_exact_current_pair(rows) is None
    assert len(recovery.CURRENT_PAIR_IDS) == 2
    assert not (set(recovery.CURRENT_PAIR_IDS) & set(recovery.IDS))


@pytest.mark.parametrize("change", (
    "root_claim", "root_outcome", "foreign_root_file", "forged_signature",
    "wrong_owner", "wrong_scope", "wrong_candidate", "wrong_state",
    "changed_receipt", "changed_grant", "step_result", "continuation_claim",
    "missing_receipt", "unexpired", "wrong_client", "wrong_approval",
    "native_intent", "native_result", "native_ready", "native_consumed",
))
def test_current_pair_fail_closed_on_drift(current_pair_prepared, change):
    e = current_pair_prepared
    aid = next(iter(recovery.CURRENT_PAIR_IDS))
    folder = e.root / aid
    enrolled = json.loads((folder / "enrollment.json").read_text())
    signed = json.loads((folder / "verified-decision.json").read_text())
    with sqlite3.connect(e.db) as db:
        if change == "root_claim":
            write(folder / "claim-0.json", {})
        elif change == "root_outcome":
            write(folder / "outcome-0.json", {})
        elif change == "foreign_root_file":
            write(folder / "foreign.json", {})
        elif change == "forged_signature":
            signed["signed_envelope"]["signature"] = "forged"
            write(folder / "verified-decision.json", signed)
        elif change == "wrong_owner":
            signed["signed_envelope"]["transport_identity"]["microsoft_object_id"] = "wrong"
            write(folder / "verified-decision.json", signed)
        elif change == "wrong_scope":
            enrolled["material"]["requests"][0]["arguments"]["scope_sha256"] = "0" * 64
            write(folder / "enrollment.json", enrolled)
        elif change == "wrong_candidate":
            enrolled["material"]["requests"][0]["arguments"]["candidate_sha"] = "0" * 40
            write(folder / "enrollment.json", enrolled)
        elif change == "wrong_state":
            db.execute("UPDATE universal_plan_progress SET state='completed' WHERE approval_id=?", (aid,))
        elif change == "changed_receipt":
            db.execute("UPDATE approval_decision_receipts SET response_json='{}' WHERE approval_id=?", (aid,))
        elif change == "changed_grant":
            db.execute("UPDATE plan_grants SET fingerprint='invalid' WHERE approval_id=?", (aid,))
        elif change == "step_result":
            db.execute("INSERT INTO universal_plan_step_results VALUES (?)", (aid,))
        elif change == "continuation_claim":
            db.execute("INSERT INTO approval_continuation_claims VALUES (?)", (aid,))
        elif change == "missing_receipt":
            db.execute("DELETE FROM approval_decision_receipts WHERE approval_id=?", (aid,))
        elif change == "unexpired":
            enrolled["material"]["scope"]["expires_at"] = (
                datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
            write(folder / "enrollment.json", enrolled)
        elif change == "wrong_client":
            enrolled["material"]["scope"]["allowed_clients"] = ["another-client"]
            write(folder / "enrollment.json", enrolled)
        elif change == "wrong_approval":
            enrolled["approval_id"] = "planapproval-objective-" + "f" * 32
            write(folder / "enrollment.json", enrolled)
        elif change.startswith("native_"):
            scope = recovery.CURRENT_PAIR_IDS[aid]["scope"]
            filename = (aid + ".initial-teams-consumed.json" if change == "native_consumed"
                        else scope + {"native_intent": ".intent.json",
                                      "native_result": ".result.json",
                                      "native_ready": ".initial-ready.json"}[change])
            write(recovery.INITIAL_LEDGER / filename, {})
    with pytest.raises((PermissionError, KeyError)):
        pair_audit(e, aid)


def test_current_pair_root_first_canonical_second_only_two(current_pair_prepared, monkeypatch):
    e = current_pair_prepared
    old_original = [pair_audit(e, aid)["receipt_digest"]
                    for aid in recovery.CURRENT_PAIR_IDS]
    legacy_names = {aid: sorted(x.name for x in (e.root / aid).iterdir())
                    for aid in recovery.IDS}
    order = []
    monkeypatch.setattr(recovery, "worker_lock", lambda: nullcontext())
    monkeypatch.setattr(recovery, "verify_worker_queue", lambda store: None)
    def native(ids, policy_digest):
        assert list(ids) == list(recovery.CURRENT_PAIR_IDS)
        assert all(e.store.status(approval_id=aid)["state"] == "revoked" for aid in ids)
        assert all(sorted(x.name for x in (e.root / aid).iterdir()) == names
                   for aid,names in legacy_names.items())
        order.append("two_root_tombstones_before_canonical")
        with sqlite3.connect(e.db) as db:
            for aid in ids:
                db.execute("UPDATE universal_plan_progress SET state=?,progress_json=? "
                           "WHERE approval_id=?", ("denied", json.dumps(
                               {"reason_code": recovery.DENIAL, "completed_steps": 0}), aid))
        return "NATIVE_TERMINAL"
    monkeypatch.setattr(recovery, "reconcile_canonical", native)
    e.ports["policy_digest"] = "policy"
    result = recovery.apply(e.store, e.ports, e.cfg, e.cfg["owner_oid"],
                            exact_pair=True)
    assert order == ["two_root_tombstones_before_canonical"]
    assert {row["approval_id"] for row in result} == set(recovery.CURRENT_PAIR_IDS)
    assert all(row["root_state"] == "revoked" and row["canonical_state"] == "denied"
               for row in result)
    assert sorted(row["receipt_digest"] for row in result) == sorted(old_original)
    assert all(sorted(x.name for x in (e.root / aid).iterdir()) == names
               for aid,names in legacy_names.items())


def test_current_pair_partial_root_only_recovery(current_pair_prepared, monkeypatch):
    e = current_pair_prepared
    first,second = tuple(recovery.CURRENT_PAIR_IDS)
    proof = pair_audit(e, first)
    e.store.revoke_from_root(approval_id=first, verified_revocation_sha256=proof["receipt_digest"])
    root_calls = []
    original = e.store.revoke_from_root
    def track(**kw):
        root_calls.append(kw["approval_id"])
        return original(**kw)
    e.store.revoke_from_root = track
    monkeypatch.setattr(recovery, "worker_lock", lambda: nullcontext())
    monkeypatch.setattr(recovery, "verify_worker_queue", lambda store: None)
    def native(ids,policy_digest):
        with sqlite3.connect(e.db) as db:
            for aid in ids:
                db.execute("UPDATE universal_plan_progress SET state=?,progress_json=? "
                           "WHERE approval_id=?", ("denied",json.dumps(
                               {"reason_code":recovery.DENIAL,"completed_steps":0}),aid))
        return "TERMINAL"
    monkeypatch.setattr(recovery, "reconcile_canonical", native)
    e.ports["policy_digest"] = "policy"
    done = recovery.apply(e.store,e.ports,e.cfg,e.cfg["owner_oid"],exact_pair=True)
    assert root_calls == [second]
    assert all(row["root_state"] == "revoked" for row in done)


def test_current_pair_owner_identity_mismatch_denies_before_effect(current_pair_prepared,monkeypatch):
    e=current_pair_prepared
    monkeypatch.setattr(recovery,"worker_lock",lambda:(_ for _ in ()).throw(
        AssertionError("must not acquire lock for wrong Owner")))
    with pytest.raises(PermissionError,match="OWNER_REAUTHENTICATION_CHANGED"):
        recovery.apply(e.store,e.ports,e.cfg,"wrong-owner",exact_pair=True)
    assert all(e.store.status(approval_id=a)["state"]=="awaiting_step"
               for a in recovery.CURRENT_PAIR_IDS)


def test_current_pair_scope_must_remain_exact(current_pair_prepared):
    e=current_pair_prepared
    rows=recovery.inspect(e.store,e.ports,e.cfg,exact_pair=True)
    for key,value in (("approval_id","wrong"),("root_state","indeterminate"),
                      ("canonical_state","blocked")):
        forged=[dict(row) for row in rows]
        forged[0][key]=value
        with pytest.raises(PermissionError,match="EXACT_CURRENT_PAIR_ONLY"):
            recovery.require_exact_current_pair(forged)
