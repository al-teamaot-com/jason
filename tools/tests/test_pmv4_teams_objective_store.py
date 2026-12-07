"""Protected receipts and restart semantics in disposable storage only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import os
from pathlib import Path
import tempfile

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from tools.pmv4_teams_objective_admission import TeamsObjectiveDenied, plan_digest
from tools.pmv4_teams_objective_store import RootObjectiveStore


@pytest.fixture
def store_case(case):
    original, envelope, sign, verify = case
    with tempfile.TemporaryDirectory(prefix="jason-objective-root-test-", dir="/tmp") as temp:
        root = Path(temp)
        root.chmod(0o700)
        store = RootObjectiveStore(root=root, production=False)
        staged = store.stage(approval_id=original["approval_id"], material=original["material"],
            at=NOW - timedelta(seconds=10), policy_digest="b" * 64,
            allowed_components=frozenset({"documentation-publisher"}),
            allowed_requesters=frozenset({"jason-release-manager"}),
            native_preflight=lambda candidate: True)
        store.record_delivery(approval_id=staged["approval_id"],
            provider_message_id=original["provider_message_id"], policy_digest="b" * 64,
            allowed_components=frozenset({"documentation-publisher"}))
        envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
        sign()
        yield store, staged, envelope, verify.ports


def claim(store_case, index, **options):
    store, staged, envelope, ports = store_case
    return store.claim(approval_id=staged["approval_id"], step_index=index,
        signed_envelope=envelope, at=NOW, verify_ports=ports,
        native_preflight=lambda *args: True, **options)


def native_verified(c):
    args = c["step_material"]["arguments"]
    return dict(status="verified", approval_id=c["approval_id"],
        plan_fingerprint=c["plan_fingerprint"], step_index=c["step_index"],
        claim_id=c["claim_id"], candidate_sha=args["candidate_sha"],
        scope_sha256=args["scope_sha256"], manifest_sha256=args["manifest_sha256"])


def finish(store_case, index):
    store, staged, _, _ = store_case
    return store.complete_from_native_readback(approval_id=staged["approval_id"],
        step_index=index, native_readback=native_verified)


def test_one_original_human_decision_reaches_verified_complete_after_restart(store_case):
    store, staged, _, _ = store_case
    first = claim(store_case, 0)
    assert first["already_verified"] is False
    decision_path = store.root / staged["approval_id"] / "verified-decision.json"
    original_decision = decision_path.read_bytes()
    finish(store_case, 0)
    restarted = RootObjectiveStore(root=store.root, production=False)
    next_case = (restarted, *store_case[1:])
    second = claim(next_case, 1)
    finish(next_case, 1)
    assert first["claim_id"] != second["claim_id"]
    assert decision_path.read_bytes() == original_decision
    assert restarted.status(approval_id=staged["approval_id"])["state"] == "verified_complete"
    assert claim(next_case, 0)["already_verified"] is True


def test_uncertain_native_outcome_requires_readback_before_retry(store_case):
    store, staged, _, _ = store_case
    claim(store_case, 0)
    restarted = (RootObjectiveStore(root=store.root, production=False), *store_case[1:])
    with pytest.raises(TeamsObjectiveDenied, match="INDETERMINATE"):
        claim(restarted, 0)
    assert store.status(approval_id=staged["approval_id"])["state"] == "indeterminate"
    finish(restarted, 0)
    assert claim(restarted, 0)["already_verified"] is True


def test_concurrent_root_step_has_only_one_native_claim(store_case):
    def attempt():
        try:
            claim(store_case, 0)
            return "claimed"
        except TeamsObjectiveDenied:
            return "denied"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(results) == ["claimed", "denied"]


def test_native_failure_does_not_create_success(store_case):
    store, staged, _, _ = store_case
    claim(store_case, 0)
    with pytest.raises(TeamsObjectiveDenied, match="NATIVE_OUTCOME_NOT_VERIFIED"):
        store.complete_from_native_readback(approval_id=staged["approval_id"], step_index=0,
            native_readback=lambda c: dict(native_verified(c), status="rolled_back"))
    assert store.status(approval_id=staged["approval_id"])["state"] == "indeterminate"


def test_current_root_revocation_blocks_next_step_without_new_human_decision(store_case):
    store, staged, _, _ = store_case
    claim(store_case, 0); finish(store_case, 0)
    store.revoke_from_root(approval_id=staged["approval_id"], verified_revocation_sha256="5" * 64)
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_PLAN_REVOKED"):
        claim(store_case, 1)
    assert store.status(approval_id=staged["approval_id"])["state"] == "revoked"


def _original_no_claim_review(store_case):
    store, staged, envelope, ports = store_case
    store.admit(approval_id=staged["approval_id"], signed_envelope=envelope,
                at=NOW, verify_ports=ports)
    from json import loads
    root = store.root / staged["approval_id"]
    signed = loads((root / "verified-decision.json").read_text())
    return dict(approval_id=staged["approval_id"],
                at=NOW + timedelta(hours=2),
                expected_plan_fingerprint=staged["plan_fingerprint"],
                expected_owner_evidence_sha256=signed["evidence_sha256"],
                verified_revocation_sha256="5" * 64,
                independent_no_effect=lambda enrollment, decision: True)


def test_expired_signed_but_never_claimed_root_plan_reconciles_once(store_case):
    store, staged, _, _ = store_case
    args = _original_no_claim_review(store_case)
    before = (store.root / staged["approval_id"] / "verified-decision.json").read_bytes()
    first = store.revoke_expired_unclaimed(**args)
    assert first["status"] == "revoked"
    terminal = store.status(approval_id=staged["approval_id"])
    assert terminal["state"] == "revoked"
    assert terminal["verified_revocation_sha256"] == "5" * 64
    assert store.revoke_expired_unclaimed(**args) == first
    # Retained terminal readback must not require a NEW no-effect probe.
    # A replay with a DIFFERENT proof remains rejected separately.
    same = dict(args, independent_no_effect=lambda *_: False)
    assert store.revoke_expired_unclaimed(**same) == first
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_PLAN_REVOKED"):
        claim(store_case, 0)
    assert not list((store.root / staged["approval_id"]).glob("claim-*.json"))
    assert (store.root / staged["approval_id"] / "verified-decision.json").read_bytes() == before


@pytest.mark.parametrize("fault", ["early", "wrong_plan", "wrong_owner_evidence", "wrong_digest",
                                  "native_unproven", "claim_present", "foreign_step", "no_decision"])
def test_no_claim_reconciliation_fails_closed_on_foreign_or_uncertain_evidence(store_case, fault):
    store, staged, _, _ = store_case
    args = _original_no_claim_review(store_case)
    p = store.root / staged["approval_id"]
    if fault == "early":
        args["at"] = NOW
    elif fault == "wrong_plan":
        args["expected_plan_fingerprint"] = "f" * 64
    elif fault == "wrong_owner_evidence":
        args["expected_owner_evidence_sha256"] = "f" * 64
    elif fault == "wrong_digest":
        args["verified_revocation_sha256"] = "not-a-digest"
    elif fault == "native_unproven":
        args["independent_no_effect"] = lambda *_: False
    elif fault == "claim_present":
        from json import dumps
        (p / "claim-0.json").write_text(dumps({"foreign": True}))
    elif fault == "foreign_step":
        (p / "outcome-1.json").write_text("{}")
    elif fault == "no_decision":
        (p / "verified-decision.json").unlink()
    with pytest.raises((TeamsObjectiveDenied, FileNotFoundError)):
        store.revoke_expired_unclaimed(**args)
    assert not (p / "revoked.json").exists()


def test_expired_no_claim_reconciliation_rejects_changed_original_receipt(store_case):
    store, staged, _, _ = store_case
    args = _original_no_claim_review(store_case)
    path = store.root / staged["approval_id"] / "verified-decision.json"
    from json import loads, dumps
    item = loads(path.read_text());item["plan_fingerprint"] = "f" * 64
    path.write_text(dumps(item));path.chmod(0o600)
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_ORIGINAL_SIGNED_DECISION_CHANGED"):
        store.revoke_expired_unclaimed(**args)

def test_root_revocation_and_native_claim_serialize_under_same_plan_lock(store_case):
    store, staged, _, _ = store_case
    args = _original_no_claim_review(store_case)
    def revoke():
        try:
            store.revoke_expired_unclaimed(**args)
            return "revoked"
        except TeamsObjectiveDenied:
            return "denied"
    def attempt_claim():
        try:
            claim(store_case, 0)
            return "claimed"
        except TeamsObjectiveDenied:
            return "denied"
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = (pool.submit(revoke), pool.submit(attempt_claim))
        result = [future.result() for future in futures]
    assert sorted(result) in (["denied", "claimed"], ["denied", "revoked"])
    if "revoked" in result:
        assert not list((store.root / staged["approval_id"]).glob("claim-*.json"))
    else:
        assert not (store.root / staged["approval_id"] / "revoked.json").exists()


@pytest.mark.parametrize("tamper", (
    "other_approval", "invalid_digest", "foreign_field", "unsafe_mode", "hardlink",
))
def test_native_status_rejects_changed_original_root_revocation_receipt(store_case, tamper):
    store, staged, _, _ = store_case
    args = _original_no_claim_review(store_case)
    store.revoke_expired_unclaimed(**args)
    path = store.root / staged["approval_id"] / "revoked.json"
    from json import dumps, loads
    if tamper == "other_approval":
        value = loads(path.read_text())
        value["approval_id"] = "planapproval-objective-" + "f" * 32
        path.write_text(dumps(value))
    elif tamper == "invalid_digest":
        value = loads(path.read_text())
        value["verified_revocation_sha256"] = "invalid"
        path.write_text(dumps(value))
    elif tamper == "foreign_field":
        value = loads(path.read_text())
        value["unverified"] = True
        path.write_text(dumps(value))
    elif tamper == "unsafe_mode":
        path.chmod(0o644)
    elif tamper == "hardlink":
        os.link(path, store.root / "foreign-terminal-link")
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_(REVOCATION_TERMINAL_CHANGED|FILE_IDENTITY)"):
        store.status(approval_id=staged["approval_id"])


def test_no_claim_reconciliation_refuses_rebinding_existing_revocation(store_case):
    store, staged, _, _ = store_case
    original = _original_no_claim_review(store_case)
    store.revoke_expired_unclaimed(**original)
    changed = dict(original, verified_revocation_sha256="6" * 64)
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_REVOCATION_CHANGED"):
        store.revoke_expired_unclaimed(**changed)
    assert store.status(approval_id=staged["approval_id"])["state"] == "revoked"

def test_native_preflight_failure_writes_no_decision_or_claim(store_case):
    store, staged, envelope, ports = store_case
    with pytest.raises(TeamsObjectiveDenied, match="NATIVE_PREFLIGHT"):
        store.claim(approval_id=staged["approval_id"], step_index=0, signed_envelope=envelope,
            at=NOW, verify_ports=ports, native_preflight=lambda *args: False)
    directory = store.root / staged["approval_id"]
    assert not (directory / "verified-decision.json").exists()
    assert not list(directory.glob("claim-*.json"))


def test_root_store_production_mode_cannot_be_enabled_from_worktree(store_case):
    store, _, _, _ = store_case
    with pytest.raises(TeamsObjectiveDenied, match="INSTALLED_ROOT_STORE_REQUIRED"):
        RootObjectiveStore(root=store.root, production=True)


def test_foreign_or_hardlinked_enrollment_is_rejected(store_case):
    store, staged, _, _ = store_case
    enrollment = store.root / staged["approval_id"] / "enrollment.json"
    os.link(enrollment, store.root / "foreign-hardlink")
    with pytest.raises(TeamsObjectiveDenied, match="ROOT_FILE_IDENTITY"):
        claim(store_case, 0)


def test_reviewed_native_profile_uses_existing_enrollment_delivery_claim_and_readback(case,tmp_path):
    from test_pmv4_teams_objective_admission import registered_case
    from tools.owner_objective_teams_delivery import review
    from dataclasses import replace
    original,envelope,sign,profile,ports=registered_case(case,component="native-maintenance",
        names=("infrastructure.maintenance.apply","infrastructure.maintenance.verify"))
    with tempfile.TemporaryDirectory(prefix="jason-native-profile-test-",dir="/tmp") as temp:
        root=Path(temp);root.chmod(0o700)
        store=RootObjectiveStore(root=root,production=False)
        registry=dict(policy_digest=profile.policy_digest,
            allowed_components=ports["allowed_components"],registered_profiles=(profile,))
        staged=store.stage(approval_id=original["approval_id"],material=original["material"],
            at=NOW-timedelta(seconds=10),allowed_requesters=frozenset({"jason-release-manager"}),
            native_preflight=lambda _:True,**registry)
        sent=[]
        def deliver(enrollment):
            card=review(enrollment,**registry)
            facts=card["card"]["body"][-1]["facts"]
            assert {f["title"]:f["value"] for f in facts}["Production impact"]==profile.impact
            assert card["card"]["body"][1]["text"]==profile.title
            assert card["card"]["actions"][0]["data"]["card_challenge"]==staged["card_instance_challenge"]
            sent.append(card)
            return original["provider_message_id"]
        assert store.deliver(approval_id=staged["approval_id"],at=NOW,native_delivery=deliver,**registry)==original["provider_message_id"]
        assert store.deliver(approval_id=staged["approval_id"],at=NOW,native_delivery=deliver,**registry)==original["provider_message_id"]
        assert len(sent)==1
        envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"]
        sign()
        first=store.claim(approval_id=staged["approval_id"],step_index=0,signed_envelope=envelope,
            at=NOW,verify_ports=ports,native_preflight=lambda *a:True)
        store.complete_from_native_readback(approval_id=staged["approval_id"],step_index=0,
            native_readback=native_verified)
        restarted=RootObjectiveStore(root=root,production=False)
        with pytest.raises(TeamsObjectiveDenied,match="NATIVE_PROFILE_EXACT_MATCH"):
            restarted.claim(approval_id=staged["approval_id"],step_index=1,
                signed_envelope=envelope,at=NOW,verify_ports={**ports,
                    "registered_profiles":(replace(profile,exclusions="Changed exclusions"),)},
                native_preflight=lambda *a:True)
        second=restarted.claim(approval_id=staged["approval_id"],step_index=1,
            signed_envelope=envelope,at=NOW+timedelta(minutes=15),verify_ports=ports,
            native_preflight=lambda *a:True)
        restarted.complete_from_native_readback(approval_id=staged["approval_id"],step_index=1,
            native_readback=native_verified)
        assert first["claim_id"]!=second["claim_id"]
        assert restarted.status(approval_id=staged["approval_id"])["state"]=="verified_complete"
        assert len(list((root/staged["approval_id"]).glob("verified-decision.json")))==1


def reviewed_offer_fixture(scope, *, title="Review exact maintenance"):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    from tools.scoped_backport_release import digest
    return ReviewedNativeProfile(
        "native-maintenance", "b"*64, title,
        "Change only the independently reviewed native material.",
        "No provider mutation or standing authority.",
        ({"capability_name": "infrastructure.maintenance.apply",
          "capability_version": "1.0.0",
          "arguments": {"component_id": "native-maintenance", "candidate_sha": "a"*40,
                        "rollback_sha": "c"*40, "scope_sha256": digest(scope),
                        "manifest_sha256": digest(scope)}},),
        maximum_lifetime_seconds=900)


def test_reviewed_offer_retention_is_generic_and_preserves_exact_history():
    with tempfile.TemporaryDirectory(prefix="jason-reviewed-offer-",dir="/tmp") as temp:
        store = RootObjectiveStore(root=Path(temp),production=False)
        first_scope = {"reviewed_revision":"a"*40}
        first = reviewed_offer_fixture(first_scope, title="Review approved scope – exact")
        second_scope = {"reviewed_revision":"d"*40}
        second = reviewed_offer_fixture(second_scope)
        assert store.reviewed_offer(first.component_id) is None
        row = store.retain_reviewed_offer(scope=first_scope,profile=first,at=NOW)
        assert store.retain_reviewed_offer(scope=first_scope,profile=first,at=NOW)==row
        old = store.root / ("review-"+first.component_id+"-"+first.sha256+".json")
        retained = old.read_bytes()
        assert store.retain_reviewed_offer(scope=second_scope,profile=second,at=NOW)["scope"]==second_scope
        assert old.read_bytes()==retained
        assert store.reviewed_offer(first.component_id)["profile_sha256"]==second.sha256
        assert not list(store.root.glob("planapproval-*"))
        with pytest.raises(TeamsObjectiveDenied,match="REVIEW_EXACT_SCOPE"):
            store.retain_reviewed_offer(scope=first_scope,profile=second,at=NOW)
        with pytest.raises(TeamsObjectiveDenied,match="REVIEW_COMPONENT"):
            store.reviewed_offer("../foreign")


@pytest.mark.parametrize("state",["pending","expired","indeterminate","complete"])
def test_offer_change_never_invalidates_live_card_or_unresolved_claim(case,state):
    from dataclasses import replace
    from test_pmv4_teams_objective_admission import registered_case
    from tools.pmv4_teams_objective_admission import plan_digest
    from tools.scoped_backport_release import digest
    original,envelope,sign,base,ports=registered_case(case,component="native-maintenance",
        names=("infrastructure.maintenance.apply",))
    scope={"reviewed_revision":"a"*40}
    steps=tuple({**step,"arguments":{**step["arguments"],
                                    "scope_sha256":digest(scope),
                                    "manifest_sha256":digest(scope)}} for step in base.steps)
    profile=replace(base,steps=steps)
    material=deepcopy(original["material"])
    material["requests"][0]["arguments"]=profile.expected_steps()[0]["arguments"]
    original["plan_fingerprint"]=plan_digest(material)
    original["material"]=material
    ports.update(registered_profiles=(profile,))
    with tempfile.TemporaryDirectory(prefix="jason-reviewed-offer-",dir="/tmp") as temp:
        store=RootObjectiveStore(root=Path(temp),production=False)
        store.retain_reviewed_offer(scope=scope,profile=profile,at=NOW)
        reg=dict(policy_digest=profile.policy_digest,allowed_components=ports["allowed_components"],
                 registered_profiles=(profile,))
        staged=store.stage(approval_id=original["approval_id"],material=material,
            at=NOW-timedelta(seconds=10),allowed_requesters=frozenset({"jason-release-manager"}),
            native_preflight=lambda _:True,**reg)
        store.record_delivery(approval_id=staged["approval_id"],
            provider_message_id=original["provider_message_id"],**reg)
        envelope["interaction"]["selections"]["card_challenge"]=staged["card_instance_challenge"]
        sign()
        at=NOW
        if state in ("indeterminate","complete"):
            store.claim(approval_id=staged["approval_id"],step_index=0,signed_envelope=envelope,
                        at=NOW,verify_ports=ports,native_preflight=lambda *_:True)
            if state=="complete":
                store.complete_from_native_readback(approval_id=staged["approval_id"],step_index=0,
                    native_readback=native_verified)
        if state in ("expired","indeterminate"):
            at=NOW+timedelta(hours=2)
        new_scope={"reviewed_revision":"d"*40}
        new_profile=replace(profile,steps=tuple({**step,"arguments":{**step["arguments"],
                                    "scope_sha256":digest(new_scope),
                                    "manifest_sha256":digest(new_scope)}} for step in profile.steps))
        if state in ("pending","indeterminate"):
            with pytest.raises(TeamsObjectiveDenied,match="REVIEW_ACTIVE_APPROVAL|REVIEW_UNRESOLVED_NATIVE_CLAIM"):
                store.retain_reviewed_offer(scope=new_scope,profile=new_profile,at=at)
            assert store.reviewed_offer(profile.component_id)["scope"]==scope
        else:
            assert store.retain_reviewed_offer(scope=new_scope,profile=new_profile,at=at)["scope"]==new_scope


def test_verified_native_rollback_is_terminal_failure_and_cannot_be_replayed(store_case):
    store, staged, _, _ = store_case
    first=claim(store_case,0)
    with pytest.raises(TeamsObjectiveDenied,match="ROLLBACK_RECEIPT"):
        store.complete_verified_rollback(approval_id=staged["approval_id"],step_index=0,
            at=NOW,native_proof=lambda _:None)
    out=store.complete_verified_rollback(approval_id=staged["approval_id"],step_index=0,
        at=NOW+timedelta(seconds=1),native_proof=lambda c:"a"*64 if c["claim_id"]==first["claim_id"] else None)
    assert out["status"]=="verified_rolled_back"
    assert store.status(approval_id=staged["approval_id"])["state"]=="verified_rolled_back"
    assert store.complete_verified_rollback(approval_id=staged["approval_id"],step_index=0,
        at=NOW+timedelta(seconds=2),native_proof=lambda _:pytest.fail("replayed"))==out
    with pytest.raises(TeamsObjectiveDenied,match="TERMINAL"):
        claim(store_case,0)
    with pytest.raises(TeamsObjectiveDenied,match="TERMINAL"):
        finish(store_case,0)


def test_independent_store_requires_its_full_anchor_verification(monkeypatch):
    from tools import pmv4_teams_objective_store as module
    from tools import owner_objective_maintenance_anchor as anchor
    monkeypatch.setattr(module.os,"geteuid",lambda:0)
    monkeypatch.setattr(module,"__file__",str(module.ANCHOR_ENTRY))
    calls=[]
    from types import SimpleNamespace
    def verified():
        calls.append("verified")
        return {},SimpleNamespace(ANCHOR=module.ANCHOR_ENTRY.parents[1])
    monkeypatch.setattr(anchor,"verify_anchor",verified)
    module.require_installed_store(module.ROOT)
    assert calls==["verified"]
    def denied():raise PermissionError("unverified anchor")
    monkeypatch.setattr(anchor,"verify_anchor",denied)
    with pytest.raises(PermissionError,match="unverified anchor"):
        module.require_installed_store(module.ROOT)
    monkeypatch.setattr(module,"__file__","/tmp/foreign/pmv4_teams_objective_store.py")
    with pytest.raises(PermissionError,match="INSTALLED_ROOT_STORE_REQUIRED"):
        module.require_installed_store(module.ROOT)
