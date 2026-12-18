"""Only the two fully authenticated immutable revoked plans enter Root's next scope."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from tools import owner_objective_current_install as installer
from tools import owner_objective_exact_expired_cancel as operator
from tools.pmv4_teams_objective_admission import canonical


@pytest.fixture(params=tuple(operator.IDS) + tuple(operator.CURRENT_PAIR_IDS))
def revoked(tmp_path, request):
    aid = request.param
    candidate = (operator.IDS | operator.CURRENT_PAIR_IDS)[aid]
    now = datetime.now(timezone.utc)
    root = tmp_path / aid
    root.mkdir()
    scope = {"plan_id": "plan-" + aid, "organization_id": "aot",
             "allowed_clients": [], "production_allowed": True,
             "allowed_capabilities": ["release.approval.maintenance.refresh"],
             "expires_at": (now - timedelta(hours=1)).isoformat()}
    request = {
        "capability_name": "release.approval.maintenance.refresh",
        "arguments": {"action_id": "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                      "scope_schema_id": "initial-independent-anchor-admission-v1",
                      "scope_sha256": candidate["scope"],
                      "candidate_sha": candidate["candidate"],
                      "component_id": "approval-infrastructure"}}
    enrollment = {
        "approval_id": aid, "staged_at": (now - timedelta(hours=2)).isoformat(),
        "provider_message_id": None,
        "card_instance_challenge": "card-challenge",
        "plan_fingerprint": "plan-fingerprint",
        "material": {"scope": scope, "requests": [request]}}
    signed = {
        "issued_at": (now - timedelta(minutes=110)).isoformat(),
        "expires_at": (now - timedelta(minutes=90)).isoformat(),
        "kind": "conversation.turn", "channel": "msteams",
        "message_id": "signed-owner-message",
        "signature": "valid",
        "transport_identity": {"microsoft_tenant_id": "tenant",
                               "microsoft_object_id": "oid",
                               "authentication_assurance": "botframework-authenticated"},
        "interaction": {"kind": "approval.submit",
                        "approval_id": aid, "decision": "approve",
                        "selections": {"card_challenge": "card-challenge"},
                        "callback_reply_to_id": "delivery-message",
                        "channel_response_id": "signed-owner-message"}}
    proof = {"verified_at": (now - timedelta(minutes=100)).isoformat(),
             "plan_fingerprint": "plan-fingerprint",
             "evidence_sha256": hashlib.sha256(canonical(
                 {k:v for k,v in signed.items() if k != "signature"})).hexdigest(),
             "signed_envelope": signed}
    evidence = {"schema": candidate.get("evidence_schema","root-expired-two-exact-cancel-v1"),
                "approval_id": aid, "scope_sha256": candidate["scope"],
                "candidate_sha": candidate["candidate"],
                "enrollment_sha256": hashlib.sha256(canonical(enrollment)).hexdigest(),
                "signed_evidence_sha256": proof["evidence_sha256"],
                "owner_id": "owner-identity"}
    marker = {"approval_id": aid,
              "verified_revocation_sha256": hashlib.sha256(canonical(evidence)).hexdigest()}
    for name,obj in (
        ("enrollment.json", enrollment), ("verified-decision.json", proof),
        ("revoked.json", marker), ("delivery-claim.json", {"plan_fingerprint": "plan-fingerprint"}),
        ("delivery.json", {"plan_fingerprint": "plan-fingerprint",
                           "provider_message_id": "delivery-message"}), ("root-plan.lock", {})):
        (root / name).write_text(json.dumps(obj))
    namespace = {"hashlib": hashlib, "json": json}
    exec(installer.INITIAL_EXACT_REVOKED_PROBE, namespace)
    class FakeStore:
        @staticmethod
        def _read(path):
            return json.loads(Path(path).read_text())
    class FakeGateway:
        @staticmethod
        def authenticate(message):
            if message.get("signature") != "valid":
                raise PermissionError("forged")
            return "licensed-teams-gateway"
    return {
        "root":root, "approval":aid,
        "store":FakeStore(), "auth":FakeGateway(),
        "machines":frozenset({"licensed-teams-gateway"}),
        "cfg":{"tenant_id":"tenant","owner_oid":"oid","owner_identity_id":"owner-identity"},
        "proof":namespace["verified_exact_two_revoked"]}


def test_original_signed_native_probe_requires_separate_retained_delivery_binding():
    # Real enrollment.provider_message_id is intentionally null before delivery.
    # Signed approval binds to the independently retained Root delivery receipt.
    source=installer.INITIAL_SETTLED_NATIVE_PROBE
    assert "delivery=store._read(directory/'delivery.json')" in source
    assert "choice.get('callback_reply_to_id')==delivery['provider_message_id']" in source
    assert "choice.get('callback_reply_to_id')==enrollment['provider_message_id']" not in source


def test_exact_root_revoked_proof_passes(revoked):
    v = revoked
    assert v["proof"](v["store"],v["root"],{"state":"revoked"},
                      v["auth"],v["machines"],v["cfg"]) is True
    assert v["proof"](v["store"],v["root"],{"state":"awaiting_step"},
                      v["auth"],v["machines"],v["cfg"]) is False


@pytest.mark.parametrize("change", (
    "third_plan", "marker_forged", "signed_forged", "owner_forged",
    "scope_changed", "candidate_changed", "unexpected_claim", "unexpired",
    "extra_file", "missing_signature_proof", "delivery_message_changed", "delivery_fingerprint_changed",
))
def test_exact_root_revoked_proof_fails_closed(revoked,change):
    v=revoked; root=v["root"]
    def rewrite(name, mutate):
        file=root/name;data=json.loads(file.read_text());mutate(data)
        file.write_text(json.dumps(data))
    if change=="third_plan":
        new = root.parent / ("planapproval-objective-" + "f"*32)
        root.rename(new)
        v["root"]=new
    elif change=="marker_forged":
        rewrite("revoked.json",lambda x:x.update(verified_revocation_sha256="0"*64))
    elif change=="signed_forged":
        rewrite("verified-decision.json",
                lambda x:x["signed_envelope"].update(signature="forged"))
    elif change=="owner_forged":
        rewrite("verified-decision.json",
                lambda x:x["signed_envelope"]["transport_identity"].update(microsoft_object_id="other"))
    elif change=="scope_changed":
        rewrite("enrollment.json",
                lambda x:x["material"]["requests"][0]["arguments"].update(scope_sha256="0"*64))
    elif change=="candidate_changed":
        rewrite("enrollment.json",
                lambda x:x["material"]["requests"][0]["arguments"].update(candidate_sha="0"*40))
    elif change=="unexpected_claim":
        (root/"claim-0.json").write_text("{}")
    elif change=="unexpired":
        rewrite("enrollment.json",
                lambda x:x["material"]["scope"].update(
                    expires_at=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()))
    elif change=="extra_file":
        (root/"other.json").write_text("{}")
    elif change=="missing_signature_proof":
        rewrite("verified-decision.json",
                lambda x:x.update(evidence_sha256="0"*64))
    elif change=="delivery_message_changed":
        rewrite("delivery.json",lambda x:x.update(provider_message_id="foreign-delivery"))
    elif change=="delivery_fingerprint_changed":
        rewrite("delivery.json",lambda x:x.update(plan_fingerprint="foreign-plan"))
    with pytest.raises((AssertionError,PermissionError,KeyError)):
        v["proof"](v["store"],v["root"],{"state":"revoked"},
                   v["auth"],v["machines"],v["cfg"])


@pytest.mark.parametrize("change,allowed", (
    ("valid", True), ("wrong_state", False), ("wrong_reason", False),
    ("wrong_scope", False), ("unknown_id", False), ("step_result", False),
    ("nonmatching_root_material", False), ("extra_root_record", False),
    ("missing_grant", False), ("tampered_receipt", False),
))
def test_root_initial_canonical_settled_only_exact_terminal_revocation(
    tmp_path, monkeypatch, change, allowed
):
    import sqlite3
    from tools import owner_objective_current_install_plan as plan
    from tools import owner_objective_current_install as install

    aid=next(iter(operator.IDS))
    bound=operator.IDS[aid]
    folder=tmp_path/"private"/aid
    folder.mkdir(parents=True)
    scope={"plan_id":"plan-"+aid,"allowed_capabilities":
           ["release.approval.maintenance.refresh"],"expires_at":
           (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()}
    steps=[{"capability_name":"release.approval.maintenance.refresh",
            "arguments":{"scope_sha256":"0"*64 if change=="wrong_scope" else bound["scope"],
                         "candidate_sha":bound["candidate"]}}]
    material={"scope":scope,"requests":steps}
    enrollment={"approval_id":aid,"material":json.loads(json.dumps(material))}
    if change=="nonmatching_root_material":
        enrollment["material"]["scope"]["plan_id"]="foreign"
    (folder/"enrollment.json").write_text(json.dumps(enrollment))
    proof={"evidence_sha256":"e"*64,"plan_fingerprint":"f"*64,
           "signed_envelope":{"message_id":"original-teams-message"}}
    (folder/"verified-decision.json").write_text(json.dumps(proof))
    spool=tmp_path/"spool"
    (spool/"requests").mkdir(parents=True)
    (spool/"staging").mkdir()
    dbpath=tmp_path/"canonical.sqlite3"
    selected="planapproval-objective-"+"f"*32 if change=="unknown_id" else aid
    with sqlite3.connect(dbpath) as db:
        db.executescript("""
          CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
          CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
          CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
          CREATE TABLE approval_continuation_claims(approval_id TEXT);
          CREATE TABLE universal_plan_step_results(approval_id TEXT);
          CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT);
          CREATE TABLE plan_grants(plan_id TEXT,approval_id TEXT,approver TEXT,
                                   fingerprint TEXT,scope_json TEXT,decided_at TEXT);
        """)
        decided=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
        receipt={"approval_id":selected,"decision":"approve","channel":"microsoft_teams",
                 "authentication_evidence_hash":"e"*64,
                 "channel_response_id":"original-teams-message",
                 "approver_identity_id":"aot-owner","decided_at":decided}
        if change=="tampered_receipt":receipt["authentication_evidence_hash"]="0"*64
        db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                   (selected,json.dumps(receipt)))
        if change!="missing_grant":
            db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
                ("plan-"+selected,selected,"aot-owner","f"*64,json.dumps(scope),decided))
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (selected,json.dumps(material)))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (selected,"blocked" if change=="wrong_state" else "denied",
                    json.dumps({"reason_code":
                        "foreign" if change=="wrong_reason"
                        else "owner_revoked_exact_expired_unclaimed",
                        "completed_steps":0})))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (selected,json.dumps({"approval_id":selected,"scope":scope})))
        if change=="step_result":
            db.execute("INSERT INTO universal_plan_step_results VALUES(?)",(selected,))
    monkeypatch.setattr(plan,"PRIVATE",tmp_path/"private")
    monkeypatch.setattr(plan,"APPROVAL_DB",dbpath)
    monkeypatch.setattr(plan,"SPOOL",spool)
    monkeypatch.setattr(plan,"CAPABILITIES",{
        "maintenance":"release.approval.maintenance.refresh"})
    monkeypatch.setattr(install,"read",
        lambda path,*a,**kw:Path(path).read_bytes())
    records={selected:{"status":"revoked","records":{
        k:"a"*64 for k in ("enrollment.json","delivery.json",
                           "delivery-claim.json","verified-decision.json","revoked.json")}}}
    if change=="extra_root_record":
        records[selected]["records"]["foreign.json"]="a"*64
    monkeypatch.setattr(install,"run",
        lambda *a,**kw:json.dumps(records).encode())
    host=install.InitialAnchorHost(plan,"d"*40,"d"*40)
    if allowed:
        assert host._settled(records)==records
    else:
        with pytest.raises((PermissionError,FileNotFoundError)):
            host._settled(records)
