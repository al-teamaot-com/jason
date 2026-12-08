"""Only the exact initial signed-Teams upgrade under original V1 native worker."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import pytest

from tools import owner_objective_root_worker as worker
from tools import owner_objective_initial_anchor_teams as domain
from tools import owner_objective_initial_anchor_teams_host as host
from tools import owner_objective_current_install_plan as p
from test_owner_objective_initial_anchor_signed_teams_review import case as existing_case


def offer(case):
    plan,profile,store,claim,events,options=case
    return plan,profile,{
        "profile":profile.material(),
        "profile_sha256":profile.sha256,
        "scope":plan.scope(),
    },{"policy_digest":profile.policy_digest,
       "maintenance_contract_version":"1.0.0"}


def test_existing_v1_native_worker_only_selects_exact_initial_bootstrap(
    existing_case,monkeypatch
):
    plan,profile,row,cfg=offer(existing_case)
    typed=worker.ApprovalInfrastructureObjective(row,cfg)
    assert typed._initial_teams_first_root is True
    calls=[]
    monkeypatch.setattr(worker,"anchor_call",lambda operation,*args:
        calls.append((operation,args)) or {"ready":True})
    assert typed.preflight(step_index=0,after_attempt=False) is True
    monkeypatch.setattr(worker, "original_initial_no_effect",
                        lambda claim, row: claim["claim_id"] == "e"*64 and row is typed.offer)
    assert typed.prove_unattempted({"claim_id":"e"*64}) is True
    assert calls==[("preflight-initial-teams",(plan.digest,))]


@pytest.fixture
def original_no_effect_fixture(tmp_path, monkeypatch):
    from hashlib import sha256
    import json

    rows = []
    for i in range(60):
        path = tmp_path / ("file-%02d" % i)
        original = ("original-%02d" % i).encode() if i < 28 else None
        if original is not None:
            path.write_bytes(original)
        rows.append(dict(path=str(path), uid=0, mode="0o444",
                         before_sha256=sha256(original).hexdigest()
                         if original is not None else None,
                         after_sha256=sha256(b"candidate").hexdigest()))
    dirs = [dict(path=str(tmp_path / ("new-dir-%s" % i)), uid=0, mode="0o755")
            for i in range(3)]
    scope = dict(action="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                 scope_schema_id="initial-independent-anchor-admission-v1",
                 files=rows, directories=dirs)
    digest = sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode()).hexdigest()
    args = dict(action_id=scope["action"], scope_schema_id=scope["scope_schema_id"],
                candidate_sha="c"*40, rollback_sha="a"*40,
                scope_sha256=digest, manifest_sha256="b"*64)
    offer = dict(scope=scope, profile_sha256="d"*64,
                 profile=dict(steps=[dict(arguments=args)]))
    retained = dict(scope=scope, scope_sha256=digest,
                    candidate_sha=args["candidate_sha"], rollback_sha=args["rollback_sha"],
                    manifest_sha256=args["manifest_sha256"])
    claim = dict(approval_id="planapproval-objective-" + "e"*32,
                 step_index=0, step_material=dict(
        arguments={**args, "native_profile_sha256": offer["profile_sha256"]}))
    monkeypatch.setattr(worker, "_INITIAL_FIRST_TRUST_OFFER", tmp_path / "offer.json")
    monkeypatch.setattr(worker, "_INITIAL_FIRST_TRUST_LEDGER", tmp_path / "ledger")
    monkeypatch.setattr(worker, "PRIVATE", tmp_path / "private")
    (tmp_path / "ledger").mkdir()
    (tmp_path / "private").mkdir()

    def read_file(path, mode=0o444, maximum=2000000, uid=0, **kwargs):
        if Path(path) == worker._INITIAL_FIRST_TRUST_OFFER:
            return json.dumps(retained).encode()
        return Path(path).read_bytes()
    monkeypatch.setattr(worker, "root_read", read_file)
    return claim, offer, rows, retained, tmp_path


def test_original_signed_first_trust_no_effect_fails_closed(original_no_effect_fixture):
    claim, offer, rows, retained, tmp = original_no_effect_fixture
    assert worker.original_initial_no_effect(claim, offer) is True
    Path(rows[28]["path"]).write_bytes(b"unexpected-new-root-file")
    assert worker.original_initial_no_effect(claim, offer) is False
    Path(rows[28]["path"]).unlink()
    Path(rows[0]["path"]).write_bytes(b"tampered-original-root-file")
    assert worker.original_initial_no_effect(claim, offer) is False
    Path(rows[0]["path"]).write_bytes(b"original-00")
    assert worker.original_initial_no_effect(claim, offer) is True
    (tmp / "ledger" / (claim["step_material"]["arguments"]["scope_sha256"]
                       + ".intent.json")).write_text("intent")
    assert worker.original_initial_no_effect(claim, offer) is False



@pytest.fixture
def verified_later_rotation_fixture(original_no_effect_fixture, monkeypatch):
    """A genuine later Root rotator kept original bytes before changing files."""
    import base64
    import hashlib
    import json

    claim, offer_row, rows, retained, tmp = original_no_effect_fixture
    previous_read = worker.root_read

    def reads(path, mode=0o444, maximum=2000000, uid=0, **kwargs):
        if Path(path) == worker.CONFIG:
            return b'{"owner_oid":"expected-owner"}'
        if Path(path).name == "enrollment.json":
            return b'{"material":{"scope":{"expires_at":"2026-12-07T19:16:49+00:00"}}}'
        return previous_read(path, mode, maximum, uid=uid, **kwargs)

    monkeypatch.setattr(worker, "root_read", reads)
    images, targets, changed = [], [], {}
    for row in rows[:2]:
        path = Path(row["path"])
        before = path.read_bytes()
        after = b"verified-new-source-" + before
        path.write_bytes(after)
        changed[str(path)] = (row["before_sha256"],
                              hashlib.sha256(after).hexdigest(), row["mode"])
        images.append({"path": str(path),
                       "before": base64.b64encode(before).decode(),
                       "after": base64.b64encode(after).decode(),
                       "mode": row["mode"]})
        targets.append({"path": str(path),
                        "before_sha256": hashlib.sha256(before).hexdigest(),
                        "after_sha256": hashlib.sha256(after).hexdigest(),
                        "uid": 0, "gid": 0, "mode": row["mode"]})
    scope = {
        "action": "ROTATE-EXACT-ROOT-ANCHOR-CLOSURE",
        "effects": "rotate-only-current-pinned-anchor-closure",
        "source_before": "a" * 40, "source_after": "b" * 40,
        "reviewed_main_source": "b" * 40, "root_anchor_file_count": 14,
        "new_files_allowed": False, "standing_authority": False,
        "breaker_mutations_allowed": False,
        "production_application_mutations_allowed": False,
        "new_capabilities_or_grants_allowed": False,
        "automatic_retry_budget_reset_allowed": False,
        "root_targets": targets,
    }
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    intent = {
        "authenticated_at": "2026-12-08T14:27:00+00:00",
        "images": images, "listener_before": "active",
        "owner_oid": "expected-owner",
        "phase": "intent_before_any_root_mutation",
        "scope": scope, "scope_sha256": digest,
        "source": "existing_owner_identity_and_native_source_verifier",
    }
    terminal = {"at": "2026-12-08T14:28:00+00:00", "detail": "",
                "scope": scope, "scope_sha256": digest, "status": "verified"}
    return claim, offer_row, rows, changed, intent, terminal


def test_signed_first_trust_can_prove_original_before_from_verified_later_rotation(
        verified_later_rotation_fixture, monkeypatch):
    claim, offer_row, rows, changed, intent, terminal = verified_later_rotation_fixture
    expiry = "2026-12-07T19:16:49+00:00"
    assert worker._verified_later_root_rotation(changed, intent, terminal, expiry)
    monkeypatch.setattr(worker, "_later_rotation_preserves_original_before",
                        lambda actual, signed_claim: worker._verified_later_root_rotation(
                            actual, intent, terminal, expiry))
    assert worker.original_initial_no_effect(claim, offer_row) is True
    Path(rows[2]["path"]).write_bytes(b"unauthorized-foreign-file")
    assert worker.original_initial_no_effect(claim, offer_row) is False
    Path(rows[2]["path"]).write_bytes(b"original-02")
    assert worker.original_initial_no_effect(claim, offer_row) is True
    original_intent = (worker._INITIAL_FIRST_TRUST_LEDGER /
        (claim["step_material"]["arguments"]["scope_sha256"] + ".intent.json"))
    original_intent.write_text("native-write-ahead-intent")
    # A later verified rotation never excuses a prior native effect.
    assert worker.original_initial_no_effect(claim, offer_row) is False


@pytest.mark.parametrize("tamper", [
    "different_original_before", "changed_image_after", "wrong_owner",
    "wrong_action", "forged_scope", "not_verified", "early_terminal",
    "wrong_signed_target", "additional_image", "altered_current_file",
    "unapproved_grant", "before_original_expiry",
])
def test_signed_first_trust_rotation_proof_rejects_foreign_or_incomplete_evidence(
        verified_later_rotation_fixture, tamper):
    import copy

    claim, offer_row, rows, changed, original_intent, original_terminal = (
        verified_later_rotation_fixture)
    intent = copy.deepcopy(original_intent)
    terminal = copy.deepcopy(original_terminal)
    changes = dict(changed)
    if tamper == "different_original_before":
        changes[str(Path(rows[0]["path"]))] = ("e" * 64,
            changes[str(Path(rows[0]["path"]))][1],
            changes[str(Path(rows[0]["path"]))][2])
    elif tamper == "changed_image_after":
        intent["images"][0]["after"] = "aGVsbG8="
    elif tamper == "wrong_owner":
        intent["owner_oid"] = "someone-else"
    elif tamper == "wrong_action":
        intent["scope"]["action"] = "UNREVIEWED-ROOT-WRITE"
    elif tamper == "forged_scope":
        intent["scope_sha256"] = "0" * 64
    elif tamper == "not_verified":
        terminal["status"] = "rollback_unverified"
    elif tamper == "early_terminal":
        terminal["at"] = "2026-12-08T14:26:00+00:00"
    elif tamper == "wrong_signed_target":
        intent["scope"]["root_targets"][0]["before_sha256"] = "0" * 64
    elif tamper == "additional_image":
        intent["images"].append(copy.deepcopy(intent["images"][0]))
    elif tamper == "altered_current_file":
        Path(rows[1]["path"]).write_bytes(b"foreign-unreviewed-change")
    elif tamper == "unapproved_grant":
        intent["scope"]["new_capabilities_or_grants_allowed"] = True
    expiry = ("2026-12-08T14:30:00+00:00" if
              tamper == "before_original_expiry" else "2026-12-07T19:16:49+00:00")
    assert not worker._verified_later_root_rotation(changes, intent, terminal, expiry)


def test_signed_first_trust_untrusted_rotation_ledger_fails_closed(
        verified_later_rotation_fixture, tmp_path, monkeypatch):
    claim, offer_row, rows, changed, intent, terminal = verified_later_rotation_fixture
    owned_by_test = tmp_path / "untrusted-ledger"
    owned_by_test.mkdir()
    monkeypatch.setattr(worker, "_INITIAL_ROTATION_LEDGER", owned_by_test)
    assert worker._later_rotation_preserves_original_before(changed, claim) is False
    assert worker.original_initial_no_effect(claim, offer_row) is False


def test_original_signed_first_trust_rejects_foreign_claim_or_handoff(
        original_no_effect_fixture):
    from copy import deepcopy
    claim, offer, rows, retained, tmp = original_no_effect_fixture
    wrong = deepcopy(claim)
    wrong["step_material"]["arguments"]["candidate_sha"] = "f"*40
    assert worker.original_initial_no_effect(wrong, offer) is False
    retained["scope_sha256"] = "f"*64
    assert worker.original_initial_no_effect(claim, offer) is False
    retained["scope_sha256"] = claim["step_material"]["arguments"]["scope_sha256"]
    (tmp / "private" / "maintenance-handoff.json").write_text("handoff")
    assert worker.original_initial_no_effect(claim, offer) is False


@pytest.mark.parametrize("mutation",[
    "other_action","other_schema","extra_privilege","other_contract",
    "source_retarget","unscoped_v1","other_component",
])
def test_old_v1_native_worker_denies_scope_or_authority_expansion(
    existing_case,mutation
):
    plan,profile,row,cfg=offer(existing_case)
    row=deepcopy(row)
    args=row["profile"]["steps"][0]["arguments"]
    if mutation=="other_action":args["action_id"]="ENABLE-ROOT-SHELL"
    elif mutation=="other_schema":args["scope_schema_id"]="unknown-v1"
    elif mutation=="extra_privilege":args["sudo"]=True
    elif mutation=="other_contract":row["profile"]["steps"][0][
        "capability_version"]="2.0.0"
    elif mutation=="source_retarget":args["candidate_sha"]="a"*40
    elif mutation=="unscoped_v1":args.pop("scope_sha256")
    elif mutation=="other_component":args["component_id"]="coordinated-controller"
    with pytest.raises((PermissionError,ValueError)):
        worker.ApprovalInfrastructureObjective(row,cfg)


def test_root_initial_anchor_catalogue_literal_and_fixed_dispatch():
    from tools import owner_objective_current_scope as control
    from tools import owner_objective_maintenance_anchor as anchor
    from pathlib import Path
    actions,names=control.anchor_source_declarations(
        Path(anchor.__file__).read_bytes(),control.ANCHOR_FILES)
    exact=[a for a in actions
           if (a["action_id"],a["scope_schema_id"])==
              (p.INITIAL_ANCHOR_ACTION,p.INITIAL_ANCHOR_SCHEMA)]
    assert len(exact)==1
    assert exact[0]["component_id"]=="approval-infrastructure"
    assert exact[0]["capability_version"]=="1.0.0"
    assert {"tools/owner_objective_initial_anchor_teams_host.py",
            "tools/owner_objective_initial_anchor_teams.py"}<=set(names)
    assert "review-initial-teams" in (
        __import__("inspect").getsource(worker.anchor_call))
    assert "preflight-initial-teams" in (
        __import__("inspect").getsource(worker.anchor_call))


def test_schema3_bootstrap_never_admits_new_initial_install_without_old_intent(
    monkeypatch
):
    from tools import owner_objective_maintenance_anchor as anchor
    import inspect
    source=inspect.getsource(anchor.handle_handoff)
    assert "SCHEMA3_ORIGINAL_FIRST_TRUST_RECOVERY_ONLY" in source
    assert "dispatch_initial_teams_handoff" in source
    assert "initial-teams-consumed.json" in source


def test_original_v1_native_worker_prepares_only_sealed_initial_teams_source(
    existing_case, tmp_path, monkeypatch
):
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    import json
    plan,profile,source_offer,config=offer(existing_case)
    config=dict(config,source_sha="c"*40,
        activation_path="/unused",requester_identity_id="jason-autonomy-worker",
        operations=["approval-infrastructure"],
        tenant_id="tenant",owner_oid="owner",owner_identity_id="regular-owner")
    store=RootObjectiveStore(root=tmp_path,production=False)
    registered=worker.RegisteredNativeOperations((),allow_empty=True)
    ports=dict(registered_profiles=registered.profiles,
        policy_digest=profile.policy_digest,
        current_owner_identity=lambda tenant,oid:
            "regular-owner" if (tenant,oid)==("tenant","owner") else None)
    monkeypatch.setattr(worker,"root_read",lambda path:
        json.dumps({"ready":True,"source_sha":"c"*40}).encode())
    calls=[]
    def root_anchor(operation,*args,**kwargs):
        calls.append((operation,args,kwargs))
        return source_offer
    monkeypatch.setattr(worker,"anchor_call",root_anchor)
    message=dict(schema_version="1.0",operation="prepare",
        observation_id="1"*32,component_id="approval-infrastructure",
        action_id=p.INITIAL_ANCHOR_ACTION,
        scope_schema_id=p.INITIAL_ANCHOR_SCHEMA,
        candidate_sha=plan.source_sha,
        reviewed_sha=plan.reviewed_sha,
        rollback_sha="a"*40)
    result=worker.process(message,config,
        (store,registered,ports,None,p.canonical))
    assert result["profile_sha256"]==profile.sha256
    assert store.reviewed_offer("approval-infrastructure")["scope"]==plan.scope()
    assert calls==[("review-initial-teams",
                    (plan.source_sha,plan.reviewed_sha,"a"*40),{})]
    assert not list(tmp_path.glob("planapproval-*"))
    altered=dict(message,action_id="ENABLE-FOREIGN-ROOT")
    with pytest.raises(PermissionError,match="EXPLICIT_TYPED_ACTION_REQUIRED"):
        worker.process(altered,config,(store,registered,ports,None,p.canonical))
    assert len(calls)==1
