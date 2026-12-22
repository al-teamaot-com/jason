"""Original signed Teams Root host: journal ordered BEFORE any mutation."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import json
import pytest

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_initial_anchor_teams as signed
from tools import owner_objective_initial_anchor_teams_host as native
from test_owner_objective_initial_anchor_signed_teams_review import case as test_case


@pytest.fixture
def fake_native(test_case,tmp_path,monkeypatch):
    plan,profile,store,claim,seen,options=test_case
    ref=signed.retained_original_claim(**options)
    events=[]
    host=object.__new__(native.TeamsInitialAnchorHost)
    host.p=p
    host.candidate=plan.source_sha
    host.reviewed=plan.reviewed_sha
    host._pinned_generation={"schema_version":"uninstalled-and-fake"}
    host._initial_row=None
    host._initial_recovery=False
    host._initial_lock=None
    host._decision=SimpleNamespace(
        approval_id=ref["approval_id"],
        authorize=lambda *args,**kwargs:events.append("verify-claim") or ref,
        complete=lambda *args,**kwargs:events.append("complete-original-teams-claim"),
        retained=lambda *args,**kwargs:(ref,None))
    @contextmanager
    def lock():
        events.append("acquire-existing-root-lock")
        host._initial_lock=object()
        try:
            yield
        finally:
            host._initial_lock=None
            events.append("release-original-lock")
    monkeypatch.setattr(host,"lock",lock)
    monkeypatch.setattr(host,"inspect",lambda:events.append("read-exact-current-root") or plan)
    monkeypatch.setattr(native.signed,"admission",
                        lambda pins:dict(action_id=p.INITIAL_ANCHOR_ACTION,
                                         scope_schema_id=p.INITIAL_ANCHOR_SCHEMA))
    monkeypatch.setattr(native.signed,"require_installed_signed_teams_only_channel",
                        lambda:events.append("check-installed-root-signed-channel"))
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
                        lambda **kwargs:host._pinned_generation)
    old= native.old
    offer=p.canonical(p.initial_anchor_offer(plan))
    monkeypatch.setattr(old,"read",lambda path,*args,**kwargs:offer)
    monkeypatch.setattr(native.os.path,"lexists",lambda path:False)
    monkeypatch.setattr(old,"write_root",lambda path,before,after,mode:
                        events.append(("write-original-consumed",path,after,mode)))
    monkeypatch.setattr(host,"_record",lambda path,row:
                        events.append(("persist-original-intent",path,row)))
    monkeypatch.setattr(host,"_path",lambda plan,suffix:
                        tmp_path/(plan.digest+"."+suffix+".json"))
    monkeypatch.setattr(host,"_publish_consumed_handoff",lambda plan,reference:
                        events.append("quiesce-and-publish-original-handoff"))
    monkeypatch.setattr(host,"_apply_retained_initial",lambda plan:
                        events.append("exact-existing-root-transaction")
                        or "initial_anchor_admission_verified")
    monkeypatch.setattr(host,"_native_root_readback",lambda plan,claim:None)
    return host,plan,ref,events


@pytest.mark.parametrize("fault", ["none", "worker_running", "changed_root", "unhealthy_consumer", "journal_not_resumed"])
def test_original_consumed_noeffect_rollback_requires_exact_unchanged_readback(fake_native, monkeypatch, fault):
    host, plan, reference, events = fake_native
    host._initial_row = {"fixture": "retained_original_teams"}
    host._initial_recovery = True
    monkeypatch.setattr(host, "_retained", lambda _: events.append("original_signed_claim"))
    monkeypatch.setattr(host, "ready", lambda _: False)
    monkeypatch.setattr(native.old, "state", lambda unit: "active" if fault == "worker_running" else "inactive")
    def root_files(*args, **kwargs):
        events.append("root_files")
        if fault == "changed_root":
            raise PermissionError("EXACT_ROOT_IMAGE_DRIFT")
    def consumers(*args, **kwargs):
        events.append("original_consumers")
        if fault == "unhealthy_consumer":
            raise PermissionError("ORIGINAL_CONSUMER_DRIFT")
    monkeypatch.setattr(host, "verify_files", root_files)
    monkeypatch.setattr(host, "verify_consumers", consumers)
    monkeypatch.setattr(host, "verify_native", lambda *a, **kw: events.append("native_before_image"))
    def journal():
        events.append("journal_resumed_readback")
        if fault == "journal_not_resumed":
            raise PermissionError("EXACT_ADMISSION_NOT_RESTORED")
    monkeypatch.setattr(host, "_journal", lambda _: SimpleNamespace(assert_restored=journal))
    if fault == "none":
        assert host._verified_unapplied_original(plan) is True
        assert events[-4:] == ["root_files", "original_consumers", "native_before_image", "journal_resumed_readback"]
    else:
        with pytest.raises(PermissionError):
            host._verified_unapplied_original(plan)


def test_original_teams_reuses_existing_root_transaction_only_after_immutable_journal(
    fake_native,
):
    host,plan,reference,events=fake_native
    assert host.apply_teams(plan)=="initial_anchor_admission_verified"
    assert events[0]=="acquire-existing-root-lock"
    assert events.index("verify-claim")<next(i for i,v in enumerate(events)
                                           if isinstance(v,tuple) and v[0]=="write-original-consumed")
    assert events.index("exact-existing-root-transaction")>next(
        i for i,v in enumerate(events) if isinstance(v,tuple)
        and v[0]=="persist-original-intent")
    assert events.index("complete-original-teams-claim")>events.index(
        "exact-existing-root-transaction")
    assert events.index("quiesce-and-publish-original-handoff") > next(
        i for i, value in enumerate(events) if isinstance(value, tuple)
        and value[0] == "persist-original-intent")
    assert events.index("quiesce-and-publish-original-handoff") < events.index(
        "exact-existing-root-transaction")
    assert events[-1]=="release-original-lock"
    intent=next(v[2] for v in events if isinstance(v,tuple) and v[0]=="write-original-consumed")
    row=json.loads(intent)
    assert row["authority_kind"]=="verified_original_teams_initial_anchor"
    assert row["original_claim"]==reference
    assert row["images"]
    assert row["original_legacy_mcp_proof_reused"] is False
    assert host._initial_row==row


def test_missing_original_signed_owner_evidence_denies_before_root_effect(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    host._decision.authorize=lambda *args,**kwargs:(
        (_ for _ in ()).throw(PermissionError("SIGNATURE_NOT_VERIFIED")))
    with pytest.raises(PermissionError,match="SIGNATURE_NOT_VERIFIED"):
        host.apply_teams(plan)
    assert not any(isinstance(x,tuple) and x[0].startswith(
        ("write","persist")) for x in events)
    assert "exact-existing-root-transaction" not in events


def test_existing_root_intent_denies_duplicate_teams_vote_before_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    original=native.os.path.lexists
    monkeypatch.setattr(native.os.path,"lexists",lambda path:
        str(path).endswith(".intent.json"))
    with pytest.raises(PermissionError,match="ALREADY_USED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_stale_root_source_denied_without_consuming_owner_claim(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(host,"inspect",lambda:None)
    with pytest.raises(PermissionError,match="CURRENT_BEFORE_IMAGE_CHANGED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_not_yet_installed_root_generation_denies_without_consume(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"admission",lambda pins:
                        (_ for _ in ()).throw(PermissionError("NOT_INSTALLED")))
    with pytest.raises(PermissionError,match="NOT_INSTALLED"):
        host.apply_teams(plan)
    assert events==["acquire-existing-root-lock","release-original-lock"]


def test_missing_source_offer_denies_before_consuming_teams_claim(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.old,"read",lambda *args,**kwargs:b'foreign-review')
    with pytest.raises(PermissionError,match="ORIGINAL_IMMUTABLE_SOURCE_REVIEW_REQUIRED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_not_installed_first_root_source_denies_before_owner_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
        lambda **kwargs:(_ for _ in ()).throw(
            PermissionError("INSTALLED_ROOT_SOURCE_NOT_VERIFIED")))
    with pytest.raises(PermissionError,match="INSTALLED_ROOT_SOURCE_NOT_VERIFIED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_foreign_first_root_source_evidence_denied_before_owner_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
        lambda **kwargs:{"unreviewed_source":True})
    with pytest.raises(PermissionError,match="INDEPENDENT_INSTALLED_ROOT_SOURCE_CHANGED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


from copy import deepcopy
from datetime import timedelta
from test_pmv4_teams_objective_admission import case as gateway_case, NOW
from test_owner_objective_initial_anchor import initial_args


@pytest.fixture
def completed_teams_initial(gateway_case, tmp_path, monkeypatch):
    """Actual typed initial plan and Ed25519 canonical claim in disposable stores."""
    from tools import owner_objective_maintenance_anchor as fixed
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    ledger = tmp_path / "native-ledger"
    ledger.mkdir()
    monkeypatch.setattr(p, "LEDGER", ledger)
    args = initial_args()
    owner_raw = (Path(__file__).resolve().parents[2] /
                 "config/jason-owner-authorization-profile.json").read_bytes()
    args["evidence"]["unchanged_files"][str(p.OWNER_POLICY)] = p.hash_bytes(owner_raw)
    plan = p.build_initial_anchor_plan(**args)
    profile = signed.reviewed_profile(plan)
    enrolled, envelope, sign, verify = gateway_case
    material = deepcopy(enrolled["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0],
                             "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=profile.policy_digest,
        allowed_capabilities=[signed.CONTRACT[0]],
        expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = dict(verify.ports, policy_digest=profile.policy_digest,
        allowed_components=frozenset({signed.COMPONENT}), registered_profiles=(profile,))
    registry = {k: ports[k] for k in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "canonical-original-store"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = enrolled["approval_id"]
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=enrolled["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope,
        at=NOW, verify_ports=ports, native_preflight=lambda *_: True)
    decision = signed.SignedInitialAnchorDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: NOW)
    reference, outcome = decision.retained(plan)
    assert outcome is None
    row = signed.teams_initial_anchor_intent(plan=plan, reference=reference,
                                             accepted_at=NOW.isoformat())
    def path(suffix):
        return ledger / (plan.digest + "." + suffix + ".json")
    def save(target, value):
        target.write_bytes(p.canonical(value))
    save(path("intent"), row)
    consumed = ledger / (aid + ".initial-teams-consumed.json")
    save(consumed, row)
    ready = dict(scope_sha256=plan.digest, reference=reference,
                 status="initial_anchor_loaded_verified", consumer_readbacks={})
    save(path("initial-ready"), ready)
    # Run the original native terminal constructor with disposable effect ports.
    events = []
    finish = SimpleNamespace(ready=lambda _: True, start_consumers=lambda _: None,
        verify_files=lambda *a, **kw: None, verify_consumers=lambda *a, **kw: None,
        verify_native=lambda _, *, restoring: events.append(restoring), resume_refresh=lambda: None,
        _journal=lambda _: SimpleNamespace(resume=lambda: None, assert_restored=lambda: None),
        _path=lambda _, suffix: path(suffix), _record=save, _retained=lambda _: reference)
    assert native.old.InitialAnchorHost._finish(finish, plan) == "initial_anchor_admission_verified"
    assert events == [False]
    decision.complete(plan, native_readback=lambda claim: dict(status="verified",
        **{k: claim[k] for k in ("approval_id", "plan_fingerprint", "step_index", "claim_id")},
        candidate_sha=plan.source_sha, scope_sha256=plan.digest,
        manifest_sha256=p.initial_anchor_offer(plan)["manifest_sha256"]))
    observed = {f.path: f.after for f in plan.files if f.path in p.REFRESH_TARGETS}
    before = json.loads(next(f.before for f in plan.files if f.path == p.CONFIG))
    pins = {"independently_verified_fixture": True}
    context_calls = []
    # Historical predecessor must select the independently installed anchor.
    # The disposable root fixture substitutes this precise trusted module.
    monkeypatch.setattr(native.old.RefreshHost, "_installed_original_anchor", lambda self: fixed)
    monkeypatch.setattr(fixed, "verify_anchor", lambda: (pins, p))
    def context(module, actual_pins, *, retained_config=None):
        assert module is p and actual_pins is pins and retained_config == before
        context_calls.append(retained_config)
        return before, store, ports
    monkeypatch.setattr(fixed, "context", context)
    # The sealed historical verifier checks the two fixed installed native
    # directories before loading the pre-existing signed Teams reference.
    # Keep the disposable fixture fail-closed for every other Root path.
    permitted = frozenset({ledger, native.old.NATIVE, native.old.NATIVE / "tools"})
    monkeypatch.setattr(native.old, "root_dir", lambda x: None if x in permitted else pytest.fail("outside fixture"))
    reads = []
    def read(target, uid, mode, **kwargs):
        reads.append((target, uid, mode))
        if target == p.OWNER_POLICY:
            assert (uid, mode) == (0, 0o444)
            return owner_raw
        if target == signed.RELEASE_POLICY:
            assert (uid, mode) == (0, 0o644)
            return b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}'
        assert target.parent == ledger and (uid, mode) == (0, 0o400)
        return target.read_bytes()
    monkeypatch.setattr(native.old, "read", read)
    for name in ("claim", "stage", "record_delivery", "complete_from_native_readback",
                 "complete_verified_rollback"):
        monkeypatch.setattr(store, name, lambda *a, **kw: pytest.fail("historical read attempted an effect"))
    host = native.old.RefreshHost(p, plan.source_sha, plan.source_sha)
    return dict(host=host, plan=plan, row=row, reference=reference, observed=observed,
        ledger=ledger, consumed=consumed, path=path, save=save, store=store,
        envelope=envelope, ports=ports, reads=reads, context_calls=context_calls)


@pytest.mark.parametrize("fault", [
    None, "maintenance_downgrade", "release_downgrade", "both_downgraded",
    "controller_upgrade", "gateway", "extra_operation",
    "missing_signature", "altered_signature", "revoked_owner", "wrong_policy",
])
def test_signed_upgrade_history_after_policy_change(completed_teams_initial, monkeypatch, fault):
    """Exercise the original signed decision with a separately pinned current policy."""
    from tools import owner_objective_maintenance_anchor as fixed

    case = completed_teams_initial
    current = json.loads(case["observed"][p.CONFIG])
    policy = b"new independently registered policy"
    current["policy_digest"] = p.hash_bytes(policy)
    ports = dict(case["ports"], policy_digest=current["policy_digest"])
    if fault in ("maintenance_downgrade", "both_downgraded"):
        current["maintenance_contract_version"] = "1.0.0"
    if fault in ("release_downgrade", "both_downgraded"):
        current["production_release_contract_version"] = "1.0.0"
    elif fault == "controller_upgrade":
        current["controller_contract_version"] = "2.0.0"
    elif fault == "gateway":
        current["gateway_keys"] = []
    elif fault == "extra_operation":
        current["operations"].append("unauthorized")
    elif fault in ("missing_signature", "altered_signature"):
        path = case["store"]._plan(case["reference"]["approval_id"]) / "verified-decision.json"
        if fault == "missing_signature":
            path.unlink()
        else:
            decision = json.loads(path.read_bytes())
            decision["signed_envelope"]["interaction"]["decision"] = "deny"
            path.chmod(0o600)
            case["save"](path, decision)
            path.chmod(0o400)
    elif fault == "revoked_owner":
        ports["current_owner_identity"] = lambda *_: None
    elif fault == "wrong_policy":
        policy = b"unregistered"
    original_read = native.old.read

    def read(path, uid, mode, **kwargs):
        if path == p.APPROVAL_POLICY:
            assert (uid, mode) == (1000, 0o600)
            return policy
        return original_read(path, uid, mode, **kwargs)

    monkeypatch.setattr(native.old, "read", read)
    monkeypatch.setattr(fixed, "context", lambda module, pins: (current, case["store"], ports))

    def verify():
        return case["host"]._initial_teams_predecessor(case["row"], observed_config=current)

    if fault is None:
        plan, reference, outcome = verify()
        assert plan == case["plan"] and reference == case["reference"]
        assert outcome["status"] == "verified" and outcome["scope_sha256"] == plan.digest
    elif fault in ("maintenance_downgrade", "release_downgrade", "both_downgraded",
                   "gateway", "extra_operation"):
        with pytest.raises(PermissionError, match="INITIAL_HISTORY_TRUST_CHANGED"):
            verify()
    else:
        with pytest.raises((PermissionError, FileNotFoundError, ValueError)):
            verify()


def test_real_completed_teams_initial_is_a_verified_refresh_predecessor(completed_teams_initial):
    case = completed_teams_initial
    assert case["host"].predecessor(case["observed"]) == case["plan"].digest
    assert case["context_calls"]
    assert case["host"]._verified_emergency_lineage_hashes == {}
    assert case["store"].status(approval_id=case["reference"]["approval_id"])["state"] == "verified_complete"


def test_completed_teams_history_survives_authenticated_owner_channel_migration(
    completed_teams_initial, monkeypatch,
):
    """Historical signed readback must not demand today's Teams-only channel."""
    case = completed_teams_initial
    monkeypatch.setattr(signed, "require_installed_signed_teams_only_channel",
                        lambda: pytest.fail("historical proof tried to use new Teams admission"))
    assert case["host"].predecessor(case["observed"]) == case["plan"].digest
    assert not any(path == signed.RELEASE_POLICY for path, *_ in case["reads"])
    assert case["store"].status(approval_id=case["reference"]["approval_id"])["state"] == "verified_complete"


@pytest.mark.parametrize("fault", [
    "missing_consumption", "changed_consumption", "swapped_claim", "legacy_relabel",
    "foreign_owner", "changed_scope", "missing_signature", "tampered_signature",
    "missing_terminal_claim", "changed_terminal_claim", "changed_native_result",
    "missing_native_ready", "current_owner_revoked", "current_owner_policy_changed",
    "current_bytes_changed",
])
def test_initial_teams_predecessor_denies_changed_original_evidence(
    completed_teams_initial, monkeypatch, fault,
):
    c = completed_teams_initial
    row = deepcopy(c["row"])
    store_path = c["store"]._plan(c["reference"]["approval_id"])
    def replace_store(name, edit):
        target = store_path / name
        value = json.loads(target.read_bytes())
        edit(value)
        target.chmod(0o600)
        target.write_bytes(p.canonical(value))
        target.chmod(0o400)
    if fault == "missing_consumption":
        c["consumed"].unlink()
    elif fault == "changed_consumption":
        row["accepted_at"] = (NOW + timedelta(seconds=1)).isoformat()
        c["save"](c["consumed"], row)
    elif fault == "swapped_claim":
        row["original_claim"]["claim_id"] = "0" * 64
        c["save"](c["path"]("intent"), row)
        c["save"](c["consumed"], row)
    elif fault == "legacy_relabel":
        row["authority_kind"] = "verified_initial_owner_exact_release"
        c["save"](c["path"]("intent"), row)
    elif fault == "foreign_owner":
        row["owner_oid"] = "foreign"
        c["save"](c["path"]("intent"), row)
    elif fault == "changed_scope":
        row["scope"]["source_sha"] = "0" * 40
        c["save"](c["path"]("intent"), row)
    elif fault == "missing_signature":
        (store_path / "verified-decision.json").unlink()
    elif fault == "tampered_signature":
        replace_store("verified-decision.json",
            lambda value: value["signed_envelope"]["interaction"].update(decision="deny"))
    elif fault == "missing_terminal_claim":
        (store_path / "outcome-0.json").unlink()
    elif fault == "changed_terminal_claim":
        replace_store("outcome-0.json", lambda value: value.update(scope_sha256="0" * 64))
    elif fault == "changed_native_result":
        result = json.loads(c["path"]("result").read_bytes())
        result["reference"]["claim_id"] = "0" * 64
        c["save"](c["path"]("result"), result)
    elif fault == "missing_native_ready":
        c["path"]("initial-ready").unlink()
    elif fault == "current_owner_revoked":
        c["ports"]["current_owner_identity"] = lambda *_: None
    elif fault == "current_owner_policy_changed":
        read = native.old.read
        monkeypatch.setattr(native.old, "read", lambda path, *a, **kw:
            read(path, *a, **kw) + b"\n" if path == p.OWNER_POLICY else read(path, *a, **kw))
    elif fault == "current_bytes_changed":
        c["observed"][p.TRUSTED / p.FINANCE_LORI_WORKER] += b"\n# drift\n"
    with pytest.raises((PermissionError, ValueError, FileNotFoundError, KeyError)):
        c["host"].predecessor(c["observed"])


def test_retained_signed_handoff_rechecks_original_bundle_at_second_root_gate(
        test_case, tmp_path, monkeypatch):
    """Both original-source gates must select c69, never the new review stage."""
    from tools import owner_objective_maintenance_anchor as fixed
    plan,profile,store,claim,seen,options=test_case
    reference=signed.retained_original_claim(**options)
    row=signed.teams_initial_anchor_intent(
        plan=plan,reference=reference,accepted_at="2026-12-12T09:00:00+00:00")
    monkeypatch.setattr(native.os.path,"lexists",
                        lambda path:str(path).endswith(".initial-teams-consumed.json"))
    before_config=next(file.before for file in plan.files if file.path==p.CONFIG)
    def read(path,uid,mode,maximum=1_000_000,empty=False,*,fixed_read=False):
        if path==p.CONFIG:return before_config
        if path.name.endswith(".initial-teams-consumed.json"):return p.canonical(row)
        pytest.fail("unexpected Root file read")
    monkeypatch.setattr(native.old,"read",read)
    native_store=SimpleNamespace(
        reviewed_offer=lambda component:dict(scope=plan.scope(),
             profile=profile.material(),profile_sha256=profile.sha256),
        _plan=lambda approval_id:tmp_path,
        _read=lambda path:{"signed_envelope":{"test":True}})
    monkeypatch.setattr(fixed,"context",lambda *args,**kwargs:(
        {"operations":["approval-infrastructure"],"policy_digest":profile.policy_digest},
        native_store,{}))
    monkeypatch.setattr(native.signed,"sealed_initial_source_recovery",
                        lambda **kwargs:{"schema_version":"fixed-original-test"})
    monkeypatch.setattr(native.signed,"admission",lambda source:None)
    monkeypatch.setattr(native.signed,"SignedInitialAnchorDecision",
                        lambda **kwargs:SimpleNamespace(approval_id=reference["approval_id"]))
    class SourceReached(Exception):pass
    captured=[]
    def bound(*args,**kwargs):
        captured.append((args,kwargs))
        raise SourceReached
    monkeypatch.setattr(native.old,"verify_bundle",bound)
    with pytest.raises(SourceReached):
        native.dispatch_initial_teams_handoff(p,{"schema_version":"1.0"},
               {"scope_sha256":plan.digest,"reference":reference})
    assert captured==[((plan.source_sha,plan.reviewed_sha),dict(
        initial_anchor=True,recovery_scope=plan.digest,
        recovery_approval_id=reference["approval_id"],
        original_signed_recovery=True))]
