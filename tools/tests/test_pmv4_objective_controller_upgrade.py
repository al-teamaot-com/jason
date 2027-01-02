"""Exercise the real typed controller maintenance binding on disposable files.

Only host/systemd/Git I/O and the final reauthorization port are substituted.
No production paths, credentials, services or provider writes are used.
"""
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from test_scoped_backport_controller_upgrade import make_plan, make_activation_scope
from test_pmv4_teams_objective_admission import case, NOW
from tools import pmv4_objective_controller_upgrade as binding
from tools import scoped_backport_controller_upgrade_root as native
from tools.scoped_backport_release import digest
from tools.pmv4_teams_objective_store import RootObjectiveStore


@pytest.fixture
def controller(tmp_path, monkeypatch, request):
    selection = getattr(request, "param", None)
    baseline = None
    offer = None
    observed = None
    snapshots = None
    if selection in ("activation", "activation_finance"):
        extension = make_activation_scope(monkeypatch, transition="finance" if selection == "activation_finance" else "original")
        plan, manifest, scope = extension.plan, extension.manifest, extension.scope
    elif selection == "finance_v2":
        root = Path(__file__).resolve().parents[2]
        before, after = [subprocess.check_output(["git", "-C", str(root), "show",
            revision + ":" + native.SOURCE]) for revision in
            (binding.FINANCE_ROLLBACK, binding.FINANCE_CANDIDATE)]
        policy = dict.fromkeys(native.upgrade.REUSABLE_POLICY_FIELDS)
        policy.update(schema_version="3.0", per_release_review_required=True,
                      file_sha256={"host": sha256(before).hexdigest()})
        plan = native.upgrade.plan_upgrade(binding.FINANCE_CANDIDATE,
            binding.FINANCE_ROLLBACK, before, before, after, json.dumps(policy).encode())
        manifest = {"release_id": binding.FINANCE_PRIOR_RELEASE}
        scope = dict(plan.scope(), installer_sha="c"*40, reviewed_sha=binding.FINANCE_REVIEWED,
                     prior_release_id=manifest["release_id"], release_policy_sha256="e"*64)
    else:
        if selection in ("dependency_closure", "historical_closure"):
            from test_controller_dependency_closure import dependency_plan
            plan = dependency_plan()
        else:
            plan = make_plan()
        if selection == "helper":
            policy = json.loads(plan.files[1].before)
            policy["file_sha256"]["native_deploy"] = sha256(b"prior helper").hexdigest()
            plan = native.upgrade.plan_upgrade("a"*40, "b"*40, b"prior helper",
                b"prior helper", b"new helper", json.dumps(policy).encode(), helper=True)
        manifest = {"release_id": "release-" + "a"*16}
        scope = dict(plan.scope(), installer_sha="c"*40, reviewed_sha="d"*40,
                     prior_release_id=manifest["release_id"], release_policy_sha256="e"*64)
        if selection == "historical_closure":
            manifest["release_policy_sha256"] = scope["release_policy_sha256"]
            offer = {"manifest": manifest, "review_source_sha": "c"*40}
            observed = dict(release_id="release-"+"9"*16, components={})
            snapshots = dict(peers="unchanged")
            baseline = dict(prior_release_id=observed["release_id"], offer_sha256=digest(offer),
                receipt_sha256="2"*64, readback_sha256=digest(observed),
                administrator_history_sha256="4"*64, peer_snapshot_sha256=digest(snapshots))
            scope.update(prior_release_id=baseline["prior_release_id"], staged_baseline=deepcopy(baseline))
    handler = binding.ControllerUpgradeObjective(scope, "1"*64,
        contract_version=binding.FINANCE_VERSION if selection == "finance_v2" else binding.VERSION)
    ledger = tmp_path/"maintenance"
    listener = ["active"]
    held = [False]
    writes = []
    contents = {item.path: item.before for item in plan.files}
    protected = {"core": {"id": "protected"}}
    @contextmanager
    def lock(m):
        assert m == manifest and not held[0]
        held[0] = True
        try:
            yield
        finally:
            held[0] = False
    def replace(path, before, after, mode):
        assert held[0] and listener[0] == "inactive"
        assert contents[path] == before
        intent, _ = native.attempt_paths(digest(scope))
        row = json.loads(intent.read_text())
        assert row["authority_kind"] == "verified_original_teams_plan"
        assert row["teams_claim"]["approval_id"].startswith("planapproval-")
        writes.append(path)
        contents[path] = after
    def restore(changes):
        assert held[0] and listener[0] == "inactive"
        for path, before, after, _ in reversed(changes):
            assert contents[path] in (before, after)
            contents[path] = before
    def verify(current, rolled_back, **kwargs):
        assert held[0] and listener[0] == "active"
        assert all(contents[f.path] == (f.before if rolled_back else f.after)
                   for f in current.files)
    def peers(expected):
        assert expected == protected
    host = SimpleNamespace(release_lock=lock,
        snapshot_protected=lambda: deepcopy(protected),verify_protected_unchanged=peers)
    def atomic(path, value):
        assert not path.exists()
        path.write_text(json.dumps(value))
    def raw(path, **_):
        return json.loads(path.read_text())
    def git(*args):
        if selection in ("dependency_closure", "historical_closure") and args[0] == "show":
            from test_controller_dependency_closure import git_for_plan
            return git_for_plan(plan)(*args)
        if args == ("show",scope["rollback_sha"]+":"+native.source_for(scope)):
            return plan.files[0].before
        if args == ("show",scope["candidate_sha"]+":"+native.source_for(scope)):
            return plan.files[0].after
        if args == ("show",scope["installer_sha"]+":"+binding.SOURCE):
            return Path(binding.__file__).read_bytes()
        raise AssertionError(args)
    monkeypatch.setattr(handler,"_verify_source",lambda **kw: None)
    monkeypatch.setattr(native,"LEDGER",ledger)
    def review(**kw):
        if baseline is not None:
            assert kw.get("closure_schema") == native.upgrade.DEPENDENCY_CLOSURE
            assert not kw.get("helper")
        return host, manifest, deepcopy(baseline)
    monkeypatch.setattr(native,"review_baseline",review)
    monkeypatch.setattr(native,"make_plan",lambda *_, **kw:plan)
    monkeypatch.setattr(native,"terminal_offer",lambda:(host,manifest))
    monkeypatch.setattr(native,"make_dependency_plan",lambda *_:plan)
    if baseline is None:
        monkeypatch.setattr(native,"maintenance_scope",lambda *_:scope)
    else:
        monkeypatch.setattr(native,"read_retired_release_policy",lambda:scope["release_policy_sha256"])
        monkeypatch.setattr(native,"require_normal_deployment_enabled",lambda *_:None)
        monkeypatch.setattr(native.live,"active_staged_offer",lambda:deepcopy(offer))
    monkeypatch.setattr(native,"state",lambda _:listener[0])
    monkeypatch.setattr(native,"set_triggers",lambda cmd:listener.__setitem__(
        0,"active" if cmd=="start" else "inactive"))
    monkeypatch.setattr(native,"check_workers",lambda:None)
    monkeypatch.setattr(native,"atomic_exact_root_file",replace)
    monkeypatch.setattr(native,"restore_attempted_root_files",restore)
    monkeypatch.setattr(native,"verify_files",verify)
    monkeypatch.setattr(native,"git",git)
    monkeypatch.setattr(native.live,"root_directory",lambda p:p.is_dir())
    monkeypatch.setattr(native.live,"root_json",raw)
    monkeypatch.setattr(native.live,"trusted_bytes",lambda p: Path(p).read_bytes())
    monkeypatch.setattr(native.live,"atomic_root_json",atomic)
    monkeypatch.setattr(native.live.readback,"verify_live",lambda:deepcopy(observed))
    if snapshots is not None:
        monkeypatch.setattr(native,"_history_peer_snapshot",lambda _:deepcopy(snapshots))
    monkeypatch.setattr(native,"consumption_path",lambda _:pytest.fail(
        "Teams must not use or fabricate a legacy bearer approval"))
    claim = dict(approval_id="planapproval-"+"2"*32,
        plan_fingerprint="3"*64,step_index=0,claim_id="4"*64,
        owner_evidence_sha256="5"*64,step_material=handler.profile.expected_steps()[0])
    votes=[]
    def reauthorize():
        assert held[0] and listener[0]=="active" and not writes
        votes.append("original")
        return dict(claim)
    return SimpleNamespace(handler=handler,scope=scope,claim=claim,
        reauthorize=reauthorize,votes=votes,writes=writes,listener=listener,
        contents=contents,plan=plan,protected=protected,ledger=ledger,
        host=host,manifest=manifest,offer=offer,baseline=baseline,observed=observed,snapshots=snapshots)


@pytest.mark.parametrize("controller", ["repair", "finance_v2", "helper", "activation", "activation_finance"], indirect=True)
def test_real_native_binding_uses_original_teams_claim_and_exact_readback(controller):
    c=controller
    assert c.handler.preflight(step_index=0,after_attempt=False)
    c.handler.execute(c.claim,reauthorize=c.reauthorize)
    assert c.votes==["original"] and len(c.writes)==2
    result=c.handler.readback(c.claim)
    assert result["status"]=="verified" and result["scope_sha256"]==digest(c.scope)
    assert result["claim_id"]==c.claim["claim_id"]
    assert c.handler.readback(c.claim)==result
    assert c.listener==["active"]
    with pytest.raises(PermissionError,match="PRIOR_ATTEMPT"):
        c.handler.execute(c.claim,reauthorize=c.reauthorize)
    assert len(c.writes)==2


def test_existing_repair_profile_material_and_hash_remain_unchanged(controller):
    assert controller.handler.profile.sha256 == "731ce055571a6115848878ab6732336e4c50389321fe9a90878f97fec3c224a2"
    assert controller.handler.profile.material()["exclusions"] == (
        "No application container restart, provider write, release promotion, "
        "grant, standing authority, policy expansion or Ticket Core change.")


@pytest.mark.parametrize("controller", ["activation"], indirect=True)
def test_activation_profile_discloses_bounded_install_without_runtime_effects(controller):
    c = controller
    material = c.handler.profile.material()
    assert material["title"] == "Install the reviewed IT Glue writer activation rules"
    assert "v4 Runtime-only" in material["impact"] and "v5 Runtime/MCP" in material["impact"]
    assert "read-only" in material["impact"] and "shared writable mutation-claim storage" in material["impact"]
    assert "No application container restart or activation, provider write" in material["exclusions"]
    assert c.claim["step_material"]["arguments"]["scope_sha256"] == digest(c.scope)
    assert c.handler.profile.sha256 != "731ce055571a6115848878ab6732336e4c50389321fe9a90878f97fec3c224a2"


@pytest.mark.parametrize("controller", ["activation"], indirect=True)
def test_old_repair_step_cannot_authorize_activation(controller):
    c = controller
    old_scope = dict(c.scope)
    old_scope.pop("maintenance_case")
    old_scope.pop("activation_descriptor_sha256")
    claim = deepcopy(c.claim)
    claim["step_material"]["arguments"].update(scope_sha256=digest(old_scope), manifest_sha256=digest(old_scope))
    with pytest.raises(PermissionError, match="EXACT_STEP"):
        c.handler.execute(claim, reauthorize=c.reauthorize)
    assert not c.writes and not c.votes


@pytest.mark.parametrize("controller", ["activation"], indirect=True)
def test_under_lock_case_drift_denies_before_claim_or_effect(controller, monkeypatch):
    c = controller
    original = native.maintenance_scope
    count = [0]
    def scope(*args):
        count[0] += 1
        result = dict(original(*args))
        if count[0] > 1:
            result["activation_descriptor_sha256"] = "0"*64
        return result
    monkeypatch.setattr(native, "maintenance_scope", scope)
    with pytest.raises(PermissionError, match="LIVE_SCOPE_CHANGED"):
        c.handler.execute(c.claim, reauthorize=c.reauthorize)
    assert not c.votes and not c.writes and not c.ledger.exists()


@pytest.mark.parametrize("controller", ["activation"], indirect=True)
def test_readback_rejects_case_tampering_in_retained_native_intent(controller):
    c = controller
    c.handler.execute(c.claim, reauthorize=c.reauthorize)
    intent, _ = native.attempt_paths(digest(c.scope))
    row = json.loads(intent.read_text())
    row["scope"].pop("maintenance_case")
    intent.write_text(json.dumps(row))
    with pytest.raises(PermissionError, match="NATIVE_INTENT"):
        c.handler.readback(c.claim)


@pytest.mark.parametrize("controller", ["activation"], indirect=True)
def test_interrupted_activation_restores_original_files_from_same_teams_claim(controller, monkeypatch, tmp_path):
    from tools import scoped_backport_coordinated as co
    c = controller
    c.handler.execute(c.claim, reauthorize=c.reauthorize)
    _, result = native.attempt_paths(digest(c.scope))
    result.unlink()
    c.contents[c.plan.files[1].path] = c.plan.files[1].before
    monkeypatch.setattr(native.live, "IndependentHostGuard", lambda: SimpleNamespace(
        host_release_transaction=lambda: c.host.release_lock(c.manifest)))
    monkeypatch.setattr(native.live, "active_staged_offer", lambda: {"manifest": c.manifest})
    monkeypatch.setattr(native.live, "TEAMS_OBJECTIVES", tmp_path / "original-teams")
    monkeypatch.setattr(native.live, "trusted_directory", lambda _: None)
    monkeypatch.setattr(native.live, "exact_file", lambda path, **_kw: c.contents[path])
    checked = []
    claim_dir = tmp_path / "original-teams" / c.claim["approval_id"]
    claim_dir.mkdir(parents=True)
    (claim_dir / "claim-0.json").write_text(json.dumps({"step_material": {"capability_version": "1.0.0"}}))
    def retained(reference, *, capability, arguments, read_record, version):
        assert version == "1.0.0"
        assert reference == binding.claim_reference(c.claim, c.handler.profile)
        assert capability == binding.CAPABILITY
        assert arguments == {k: v for k, v in c.handler.profile.expected_steps()[0]["arguments"].items()
                             if k != "native_profile_sha256"}
        checked.append(reference)
    monkeypatch.setattr(co, "retained_teams_claim", retained)
    assert c.handler.recover_interrupted() is True
    assert len(checked) == 1 and c.votes == ["original"]
    assert all(c.contents[f.path] == f.before for f in c.plan.files)
    assert c.listener == ["active"]
    assert json.loads(result.read_text())["status"] == "controller_interrupted_rollback_verified"
    assert c.handler.recover_interrupted() is False


@pytest.mark.parametrize("field",["claim_id","owner_evidence_sha256","plan_fingerprint"])
def test_changed_reauthorization_never_writes(controller,field):
    c=controller
    with pytest.raises(PermissionError,match="CLAIM_CHANGED"):
        c.handler.execute(c.claim,reauthorize=lambda:dict(c.claim,**{field:"0"*64}))
    assert not c.writes and not c.ledger.exists()


def test_changed_reviewed_step_never_enters_native_transaction(controller):
    c=controller
    claim=deepcopy(c.claim)
    claim["step_material"]["arguments"]["candidate_sha"]="9"*40
    with pytest.raises(PermissionError,match="EXACT_STEP"):
        c.handler.execute(claim,reauthorize=c.reauthorize)
    assert not c.votes and not c.writes


@pytest.mark.parametrize("controller", ["repair", "helper", "activation"], indirect=True)
def test_native_fault_rolls_back_without_second_decision(controller,monkeypatch):
    c=controller
    original=native.atomic_exact_root_file
    def replace(path,before,after,mode):
        if path==c.plan.files[1].path:
            raise RuntimeError("disposable replacement fault")
        return original(path,before,after,mode)
    monkeypatch.setattr(native,"atomic_exact_root_file",replace)
    with pytest.raises(RuntimeError,match="replacement fault"):
        c.handler.execute(c.claim,reauthorize=c.reauthorize)
    assert c.votes==["original"]
    assert c.listener==["active"]
    assert all(c.contents[f.path]==f.before for f in c.plan.files)
    with pytest.raises(PermissionError,match="OUTCOME_NOT_VERIFIED"):
        c.handler.readback(c.claim)


def test_foreign_native_intent_is_not_readback_authority(controller):
    c=controller
    c.handler.execute(c.claim,reauthorize=c.reauthorize)
    intent,_=native.attempt_paths(digest(c.scope))
    row=json.loads(intent.read_text());row["teams_claim"]["owner_evidence_sha256"]="0"*64
    intent.write_text(json.dumps(row))
    with pytest.raises(PermissionError,match="NATIVE_INTENT"):
        c.handler.readback(c.claim)


def test_teams_source_admission_separates_installed_trust_from_reviewed_candidate(monkeypatch):
    installer, reviewed, candidate, rollback, main = ("a"*40,"b"*40,"c"*40,"d"*40,"e"*40)
    calls=[]
    later=[b""]
    foreign=[False]
    def git(*args):
        calls.append(args)
        if args==("remote","get-url","origin"):
            return b"https://github.com/al-teamaot-com/jason.git\n"
        if args==("ls-remote","origin","refs/heads/main"):
            return (main+" refs/heads/main\n").encode()
        if args[0]=="merge-base":
            return b""
        if args[0]=="rev-parse":
            return b"same-reviewed-tree\n"
        if args[0]=="log":
            return later[0]
        if args[0]=="show":
            return b"pinned installer"
        raise AssertionError(args)
    monkeypatch.setattr(native,"git",git)
    monkeypatch.setattr(native.live,"trusted_directory",lambda _:None)
    monkeypatch.setattr(native.live,"trusted_bytes",lambda _:b"foreign" if foreign[0] else b"pinned installer")
    checked=[]
    monkeypatch.setattr(native,"require_ci_green",checked.append)
    native.verified_teams_source(installer,reviewed,candidate,rollback)
    assert ("merge-base","--is-ancestor",candidate,main) in calls
    assert ("merge-base","--is-ancestor",installer,main) in calls
    assert ("merge-base","--is-ancestor",candidate,installer) not in calls
    assert checked==[reviewed]
    assert all(("show",installer+":"+name) in calls for name in native.BUNDLE_FILES)
    later[0]=(native.SOURCE+"\n").encode()
    with pytest.raises(PermissionError,match="REVIEWED_SOURCE_CHANGED"):
        native.verified_teams_source(installer,reviewed,candidate,rollback)
    calls.clear()
    checked.clear()
    native.verified_teams_source(installer,reviewed,candidate,rollback,historical=True)
    assert not any(c[0] in ("ls-remote","log") for c in calls)
    assert not checked
    later[0]=b"";foreign[0]=True
    with pytest.raises(PermissionError,match="INSTALLER_BYTES_CHANGED"):
        native.verified_teams_source(installer,reviewed,candidate,rollback)


@pytest.fixture
def interrupted_controller(controller, case, monkeypatch, tmp_path):
    c = controller
    original, envelope, sign, verify = case
    c.handler = binding.ControllerUpgradeObjective(c.scope, verify.ports["policy_digest"],
        contract_version=c.handler._contract_version)
    monkeypatch.setattr(c.handler, "_verify_source", lambda **kw: None)
    profile = c.handler.profile
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0]}]
    material["scope"]["allowed_capabilities"] = [binding.CAPABILITY]
    material["scope"]["expires_at"] = (NOW + timedelta(minutes=10)).isoformat()
    ports = {**verify.ports, "allowed_components": frozenset({binding.COMPONENT}),
             "registered_profiles": (profile,)}
    registry = {k: ports[k] for k in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "original-teams"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({"jason-release-manager"}),
        native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    claim = store.claim(approval_id=aid, step_index=0, signed_envelope=envelope, at=NOW,
                        verify_ports=ports, native_preflight=lambda *a: True)
    c.claim.clear()
    c.claim.update(claim)
    c.handler.execute(c.claim, reauthorize=c.reauthorize)
    _, c.result = native.attempt_paths(digest(c.scope))
    c.result.unlink()
    c.contents[c.plan.files[1].path] = c.plan.files[1].before
    c.claim_path = root / aid / "claim-0.json"
    monkeypatch.setattr(native.live, "IndependentHostGuard", lambda: SimpleNamespace(
        host_release_transaction=lambda: c.host.release_lock(c.manifest)))
    monkeypatch.setattr(native.live, "active_staged_offer", lambda: deepcopy(c.offer) if c.offer else {"manifest": c.manifest})
    monkeypatch.setattr(native.live, "TEAMS_OBJECTIVES", root)
    monkeypatch.setattr(native.live, "trusted_directory", lambda _: None)
    monkeypatch.setattr(native.live, "exact_file", lambda path, **_kw: c.contents[path])
    return c


@pytest.mark.parametrize("controller", ["repair", "finance_v2", "helper", "dependency_closure", "historical_closure"], indirect=True)
def test_interrupted_controller_restores_original_files_from_same_teams_claim(interrupted_controller):
    c = interrupted_controller
    # The actual retained-claim verifier checks the originally signed plan even
    # though its synthetic November approval has expired; no new vote is issued.
    assert c.handler.recover_interrupted() is True
    assert c.votes == ["original"]
    assert all(c.contents[f.path] == f.before for f in c.plan.files)
    assert c.listener == ["active"]
    assert json.loads(c.result.read_text())["status"] == "controller_interrupted_rollback_verified"
    assert c.handler.recover_interrupted() is False


@pytest.mark.parametrize("controller", ["repair", "finance_v2", "helper", "dependency_closure", "historical_closure"], indirect=True)
@pytest.mark.parametrize("fault", ["missing_version", "unknown_version", "changed_version"])
def test_recovery_rejects_changed_or_missing_original_version(interrupted_controller, fault):
    c = interrupted_controller
    claim = json.loads(c.claim_path.read_text())
    step = claim["step_material"]
    if fault == "missing_version": step.pop("capability_version")
    elif fault == "unknown_version": step["capability_version"] = "3.0.0"
    else: step["capability_version"] = "1.0.0" if step["capability_version"] == "2.0.0" else "2.0.0"
    c.claim_path.write_text(json.dumps(claim))
    before = dict(c.contents)
    with pytest.raises(PermissionError):
        c.handler.recover_interrupted()
    assert c.contents == before and not c.result.exists() and c.votes == ["original"]


@pytest.mark.parametrize("controller", ["finance_v2"], indirect=True)
@pytest.mark.parametrize("selector", ["action_id", "scope_schema_id"])
@pytest.mark.parametrize("missing", [False, True])
def test_finance_recovery_reconstructs_exact_selectors(interrupted_controller, selector, missing):
    c = interrupted_controller
    claim = json.loads(c.claim_path.read_text())
    arguments = claim["step_material"]["arguments"]
    if missing: arguments.pop(selector)
    else: arguments[selector] = "unreviewed-selector"
    c.claim_path.write_text(json.dumps(claim))
    before = dict(c.contents)
    with pytest.raises(PermissionError, match="EXACT_ARGUMENTS"):
        c.handler.recover_interrupted()
    assert c.contents == before and not c.result.exists() and c.votes == ["original"]


@pytest.mark.parametrize("controller", ["finance_v2"], indirect=True)
def test_finance_recovery_rejects_changed_installed_handler(interrupted_controller, monkeypatch):
    c = interrupted_controller
    monkeypatch.setattr(native.live, "trusted_bytes", lambda _: b"unreviewed typed handler")
    before = dict(c.contents)
    with pytest.raises(PermissionError, match="RECOVERY_HANDLER_SOURCE"):
        c.handler.recover_interrupted()
    assert c.contents == before and not c.result.exists() and c.votes == ["original"]


@pytest.mark.parametrize("controller", ["dependency_closure", "historical_closure"], indirect=True)
def test_fixed_closure_readback_uses_original_claim_and_fresh_installed_reader(interrupted_controller, monkeypatch):
    c = interrupted_controller
    # Retained real signed Root claim, with a fully installed disposable state.
    for file in c.plan.files:
        c.contents[file.path] = file.after
    c.result.write_text(json.dumps({"status": "controller_installed_verified",
                                   "scope_sha256": digest(c.scope)}))
    monkeypatch.setattr(native, "verified_teams_source", lambda *a, **kw: None)
    calls = []
    def fresh(*, maintenance_scope):
        calls.append(maintenance_scope)
        return native.maintenance_readback_report(maintenance_scope)
    monkeypatch.setattr(native, "fresh_installed_report", fresh)
    writes = list(c.writes)
    first = c.handler.readback(c.claim)
    assert first["status"] == "verified"
    assert c.handler.readback(c.claim) == first
    assert calls == [digest(c.scope), digest(c.scope)]
    assert c.writes == writes and c.votes == ["original"]
    stored = json.loads(c.claim_path.read_text())
    stored["step_material"]["arguments"]["scope_sha256"] = "0"*64
    c.claim_path.write_text(json.dumps(stored))
    with pytest.raises(PermissionError):
        c.handler.readback(c.claim)
    assert c.writes == writes and c.votes == ["original"]


@pytest.mark.parametrize("controller", ["helper"], indirect=True)
def test_helper_scope_cannot_select_dependency_closure(controller):
    mixed = dict(controller.scope, closure_schema=native.upgrade.DEPENDENCY_CLOSURE)
    with pytest.raises(PermissionError, match="HELPER_EXACT_SCOPE"):
        binding.profile_for(mixed, "1"*64)
    with pytest.raises(PermissionError, match="CLOSURE_SCHEMA"):
        native.plan_for_scope(mixed)
    with pytest.raises(PermissionError, match="CLOSURE_SCHEMA"):
        native.retained_plan(mixed, [])
    assert not controller.writes and not controller.votes


@pytest.mark.parametrize("controller", ["helper", "dependency_closure"], indirect=True)
def test_retained_repair_never_accepts_missing_original_authority(interrupted_controller):
    c = interrupted_controller
    intent, _ = native.attempt_paths(digest(c.scope))
    row = json.loads(intent.read_text())
    del row["authority_kind"], row["teams_claim"]
    intent.write_text(json.dumps(row))
    before = dict(c.contents)
    with pytest.raises(PermissionError):
        c.handler.recover_interrupted()
    assert c.contents == before and not c.result.exists()
    assert c.listener == ["active"] and c.votes == ["original"]


@pytest.mark.parametrize("controller", ["historical_closure"], indirect=True)
def test_signed_historical_scope_changed_before_execution_never_writes(controller):
    c=controller
    c.baseline["administrator_history_sha256"]="6"*64
    with pytest.raises(PermissionError,match="SCOPE_CHANGED"):
        c.handler.execute(c.claim,reauthorize=c.reauthorize)
    assert not c.writes and not c.votes and not c.ledger.exists()


@pytest.mark.parametrize("controller", ["historical_closure"], indirect=True)
def test_historical_scope_requires_teams_even_for_legacy_apply(controller):
    c=controller
    with pytest.raises(PermissionError,match="TEAMS_REQUIRED"):
        native._apply_native(c.plan,c.scope,c.host,c.manifest,
                            authorize=lambda _:("legacy-not-a-teams-claim",None))
    assert not c.writes and not c.ledger.exists()

@pytest.mark.parametrize("controller", ["historical_closure"], indirect=True)
@pytest.mark.parametrize("fault", ["readback", "peers"])
def test_postwrite_historical_drift_rolls_back_without_success(controller, monkeypatch, fault):
    c=controller
    called=[]
    if fault=="readback":
        def read():
            if len(c.writes)==len(c.plan.files) and not called:
                called.append(True)
                return dict(c.observed, release_id="release-"+"0"*16)
            return deepcopy(c.observed)
        monkeypatch.setattr(native.live.readback,"verify_live",read)
    else:
        def peers(_):
            if len(c.writes)==len(c.plan.files) and not called:
                called.append(True)
                return dict(c.snapshots, extra="drift")
            return deepcopy(c.snapshots)
        monkeypatch.setattr(native,"_history_peer_snapshot",peers)
    with pytest.raises(PermissionError,match="HISTORICAL_BASELINE_CHANGED"):
        c.handler.execute(c.claim,reauthorize=c.reauthorize)
    assert called and c.votes==["original"]
    assert all(c.contents[f.path]==f.before for f in c.plan.files)
    _, result=native.attempt_paths(digest(c.scope))
    assert json.loads(result.read_text())["status"]!="controller_installed_verified"


@pytest.mark.parametrize("controller", ["historical_closure"], indirect=True)
@pytest.mark.parametrize("fault", ["baseline", "pointer"])
def test_fresh_historical_receipt_refuses_postwrite_scope_drift(interrupted_controller, monkeypatch, fault):
    c=interrupted_controller
    for f in c.plan.files:
        c.contents[f.path]=f.after
    c.result.write_text(json.dumps({"status":"controller_installed_verified","scope_sha256":digest(c.scope)}))
    monkeypatch.setattr(native,"verified_teams_source",lambda *a,**kw:None)
    if fault=="baseline":
        c.baseline["administrator_history_sha256"]="8"*64
    else:
        c.offer["review_source_sha"]="8"*40
    writes=deepcopy(c.writes)
    with pytest.raises(PermissionError,match="SCOPE"):
        native.maintenance_readback_report(digest(c.scope))
    assert c.writes==writes

@pytest.mark.parametrize("controller", ["historical_closure"], indirect=True)
def test_historical_recovery_refuses_changed_pointer_before_restoration(interrupted_controller):
    c=interrupted_controller
    c.offer["review_source_sha"]="8"*40
    before=deepcopy(c.contents)
    with pytest.raises(PermissionError,match="SCOPE"):
        c.handler.recover_interrupted()
    assert c.contents==before and not c.result.exists() and c.votes==["original"]
