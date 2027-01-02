"""No real host, service, key, approval or release calls. Use disposable native records."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from test_pmv4_objective_coordinated_release import release_case
from test_pmv4_teams_objective_admission import case
from test_scoped_backport_coordinated import normal_profile, normal_proof
from test_scoped_backport_coordinated_host import container
from tools import owner_objective_root_worker as worker
from tools import pmv4_objective_controller_upgrade as binding
from tools import pmv4_teams_objective_store as stores
from tools import scoped_backport_controller_upgrade_root as root
from tools.scoped_backport_release import digest, ScopedBackportDenied

live, dispatcher = root.live, root.dispatcher


def put(path, row):
    path.write_text(json.dumps(row))


def offer(m):
    return dict(schema_version="3.0", manifest=m, profile=normal_profile(m),
                eligibility=dispatcher.eligibility_record(m), review_source_sha="a"*40)


@pytest.fixture
def staged(tmp_path, monkeypatch, release_case):
    store, prior, _, adapter, claim, ports = release_case
    auth = ports["verify_ports"]
    monkeypatch.setattr(worker, "root_read", lambda *a: b"{}")
    monkeypatch.setattr(worker, "verify_code_closure", lambda _: {})
    monkeypatch.setattr(worker, "gateway_verifier", lambda *a:
        (auth["authenticator"], auth["allowed_machine_identities"]))
    private = tmp_path / "coordinated"
    for folder in (private/"transactions", private/"offers", tmp_path/"transactions",
                   tmp_path/"owner-approvals", tmp_path/"requests", tmp_path/"consumed-owner-approvals"):
        folder.mkdir(parents=True)
    monkeypatch.setattr(live, "PRIVATE", private)
    monkeypatch.setattr(live, "ROOT_STATE", tmp_path)
    monkeypatch.setattr(live, "TEAMS_OBJECTIVES", store.root)
    monkeypatch.setattr(dispatcher, "AUTH", tmp_path)
    monkeypatch.setattr(root, "LEDGER", tmp_path/"ledger")
    monkeypatch.setattr(stores, "RootObjectiveStore", lambda: store)
    monkeypatch.setattr(live, "root_directory", lambda p: p.stat())
    monkeypatch.setattr(live, "trusted_directory", lambda p: p.stat())
    monkeypatch.setattr(live, "root_json", lambda p, **kw: json.loads(p.read_text()))
    monkeypatch.setattr(root, "require_normal_deployment_enabled", lambda *a: None)
    monkeypatch.setattr(root, "read_retired_release_policy", lambda: prior["release_policy_sha256"])
    monkeypatch.setattr(live, "run", lambda *a, **k: pytest.fail("host operation"))
    host = live.CoordinatedHost()
    host.root = private
    host.active_review_sha = "a"*40
    monkeypatch.setattr(host, "_bound", lambda m: None)
    items = {t["name"]: container(t["name"], t["candidate_image"], prior["candidate_sha"], str(i+1)*64)
             for i, t in enumerate(prior["targets"])}
    current = live.readback.validate(dict(schema_version="3.0", status="verified_component_release",
        release_id=prior["release_id"], host_revision="8"*40, release_policy_sha256=prior["release_policy_sha256"],
        scope_sha256=prior["scope_sha256"], manifest_sha256=digest(prior),
        components=live.readback.observed(list(items.values()))))
    monkeypatch.setattr(live.readback, "verify_live", lambda: deepcopy(current))
    monkeypatch.setattr(live, "required_container", items.__getitem__)
    monkeypatch.setattr(live, "inspect_container", lambda n: None)
    ref = adapter._reference(claim)
    outcome = dict(status="verified", candidate_sha=prior["candidate_sha"], scope_sha256=prior["scope_sha256"],
                   manifest_sha256=digest(prior), **{k: ref[k] for k in
                   ("claim_id", "plan_fingerprint", "approval_id", "step_index")})
    store.complete_from_native_readback(approval_id=ref["approval_id"], step_index=0,
                                        native_readback=lambda _: outcome)
    journal = dict(schema_version="2.0", release_id=prior["release_id"], scope_sha256=prior["scope_sha256"],
        manifest_sha256=digest(prior), mutation_attempted=True, outcome="production_components_verified",
        approval_id=ref["approval_id"], authority_kind="verified_original_teams_plan",
        teams_claim=ref, teams_claim_consumed=True, proposed_readback=deepcopy(current),
        original_configs={k: live.config_fingerprint(v) for k,v in items.items()},
        protected_before=dict.fromkeys(prior["protected_services"], {}))
    put(host._journal_path(prior), journal)
    put(private/"offers"/(prior["release_id"]+".json"), offer(prior))
    m = deepcopy(prior)
    m.update(release_id="release-"+"d"*16, candidate_sha="d"*40, rollback_sha=prior["candidate_sha"])
    m["projections"]["shared-core"].update(candidate_sha=m["candidate_sha"], rollback_sha=m["rollback_sha"])
    # The candidate changes Runtime only. MCP and the gateway remain protected.
    m["targets"] = [t for t in m["targets"] if t["name"] == "jason-runtime"]
    m["protected_services"] = sorted(set(live.co.ALWAYS_PROTECTED) | (set(live.co.TARGET_ORDER) - {"jason-runtime"}))
    for t in m["targets"]:
        item = items[t["name"]]
        t.update(rollback_image=item["Image"], rollback_revision=prior["candidate_sha"],
                 rollback_container_id=item["Id"], candidate_image="sha256:"+"e"*64)
    m["scope_sha256"] = digest(live.co._scope(m))
    def publish():
        value = offer(m)
        put(private/"offers"/(m["release_id"]+".json"), value)
        put(private/"active-offer.json", dict(schema_version="3.0", release_id=m["release_id"],
                                              offer_sha256=digest(value)))
    publish()
    monkeypatch.setattr(dispatcher, "load_installed", lambda: (host, m, normal_profile(m)))
    return SimpleNamespace(prior=prior, journal=journal, path=host._journal_path(prior),
        candidate=host._journal_path(m), host=host, m=m, current=current, store=store, items=items,
        publish=publish, auth=tmp_path, plan=store.root/ref["approval_id"])


def snapshot(s):
    return {p: p.read_bytes() for d in (s.store.root, s.auth) for p in d.rglob("*") if p.is_file()}


def test_exact_staged_review_is_read_only_and_helper_only(staged, monkeypatch):
    s = staged
    before = snapshot(s)
    with pytest.raises(ScopedBackportDenied, match="ACTIVE_RELEASE"):
        root.review_baseline()
    host, m, baseline = root.review_baseline(helper=True)
    assert host is s.host and m == s.m and baseline["prior_release_id"] == s.prior["release_id"]
    assert [t["name"] for t in m["targets"]] == ["jason-runtime"]
    assert baseline["readback_sha256"] == digest(s.current)
    policy = dict.fromkeys(root.upgrade.REUSABLE_POLICY_FIELDS)
    policy.update(schema_version="3.0", per_release_review_required=True,
                  file_sha256={"native_deploy": sha256(b"old").hexdigest()})
    plan = root.upgrade.plan_upgrade("a"*40, "b"*40, b"old", b"old", b"new",
                                     json.dumps(policy).encode(), helper=True)
    monkeypatch.setattr(root, "make_plan", lambda *a, **k: plan)
    monkeypatch.setattr(root, "verified_teams_source", lambda *a, **k: None)
    monkeypatch.setattr(binding.ControllerUpgradeObjective, "_verify_source", lambda self: None)
    scope, profile = binding.prepare_reviewed_scope(installer_sha="c"*40, candidate_sha="a"*40,
        reviewed_sha="a"*40, rollback_sha="b"*40, policy_digest="1"*64, helper=True)
    assert scope["staged_baseline"] == baseline and scope["prior_release_id"] == s.prior["release_id"]
    assert profile.expected_steps()[0]["arguments"]["scope_sha256"] == digest(scope)
    assert snapshot(s) == before
    s.m["protected_main_sha"] = "f"*40
    s.m["scope_sha256"] = digest(live.co._scope(s.m))
    s.publish()
    with pytest.raises(PermissionError, match="SCOPE_CHANGED"):
        binding.ControllerUpgradeObjective(scope, "1"*64).preflight(step_index=0, after_attempt=False)


@pytest.mark.parametrize("fault", ["missing_prior", "foreign_prior", "rollback", "unconsumed", "bad_scope",
    "bad_manifest", "wrong_receipt", "altered_signature", "absent_outcome", "prior_config", "active_attempt", "other_attempt",
    "target_id", "target_image", "target_revision", "unhealthy", "rollback_name", "policy", "live_id",
    "stale_pointer", "pending_approval", "request", "pending_card", "unresolved_claim", "race",
    "peer_drift", "expired_claim", "missing_lock", "wrong_live_manifest"])
@pytest.mark.parametrize("closure", [False, True])
def test_staged_review_rejects_unsafe_state(staged, monkeypatch, fault, closure):
    s = staged
    opts = {"closure_schema": root.upgrade.DEPENDENCY_CLOSURE} if closure else {"helper": True}
    for item in s.items.values():
        item["State"]["OOMKilled"] = False
    j = s.journal
    if fault == "foreign_prior": j["release_id"] = s.m["release_id"]
    if fault == "rollback": j["outcome"] = "rollback_verified"
    if fault == "unconsumed": j["teams_claim_consumed"] = False
    if fault == "bad_scope": j["scope_sha256"] = "f"*64
    if fault == "bad_manifest": j["manifest_sha256"] = "f"*64
    if fault == "wrong_receipt": j["teams_claim"]["claim_id"] = "f"*64
    if fault == "prior_config": j["original_configs"]["jason-runtime"] = "f"*64
    put(s.path, j)
    if fault == "missing_prior": s.path.unlink()
    if fault == "altered_signature":
        f = s.plan/"verified-decision.json"
        row = json.loads(f.read_text())
        row["signed_envelope"]["signature"] = "a"*88
        put(f, row)
    if fault == "absent_outcome": (s.plan/"outcome-0.json").unlink()
    if fault == "active_attempt": put(s.candidate, j)
    if fault == "other_attempt": put(s.path.with_name("release-"+"e"*16+".json"), {"outcome":"started"})
    if fault == "rollback_name": monkeypatch.setattr(live, "inspect_container", lambda _: {})
    if fault == "unhealthy": s.items["jason-runtime"]["State"]["Running"] = False
    if fault == "policy": s.current["release_policy_sha256"] = "f"*64
    if fault == "wrong_live_manifest": s.current["manifest_sha256"] = "f"*64
    if fault == "missing_lock": (s.plan/"root-plan.lock").unlink()
    if fault == "peer_drift": s.items["jason-mcp-pilot"]["Config"]["User"] = "5000:5000"
    if fault == "live_id": s.current["release_id"] = s.m["release_id"]
    if fault.startswith("target_"):
        key = {"target_id":"rollback_container_id","target_revision":"rollback_revision","target_image":"rollback_image"}[fault]
        t = s.m["targets"][0]
        t[key] = t[key][:-1]+"f"
        s.m["scope_sha256"] = digest(live.co._scope(s.m))
        s.publish()
    if fault == "stale_pointer": s.host.active_review_sha = "b"*40
    if fault == "pending_approval": put(s.auth/"owner-approvals"/s.candidate.name,{})
    if fault == "request": put(s.auth/"requests"/"pending.json",{})
    if fault in ("pending_card","unresolved_claim","expired_claim"):
        folder = s.store.root/("planapproval-"+"d"*32)
        folder.mkdir(mode=0o700)
        data = json.loads((s.plan/"enrollment.json").read_text())
        data["approval_id"] = folder.name
        offset = -1 if fault == "expired_claim" else 1
        data["material"]["scope"]["expires_at"] = (datetime.now(timezone.utc)+timedelta(hours=offset)).isoformat()
        put(folder/"enrollment.json",data)
        (folder/"enrollment.json").chmod(0o600)
        (folder/"root-plan.lock").touch(mode=0o600)
        if fault in ("unresolved_claim","expired_claim"): put(folder/"claim-0.json",{})
    if fault == "race":
        idle = root._require_idle_release
        def concurrent():
            idle()
            put(s.candidate, {"outcome":"started"})
        monkeypatch.setattr(root,"_require_idle_release",concurrent)
    with pytest.raises((PermissionError, FileNotFoundError)):
        root.review_baseline(**opts)


def test_later_live_release_cannot_borrow_an_older_valid_receipt(staged):
    s = staged
    root.review_baseline(helper=True)
    s.current["release_id"] = "release-" + "9"*16
    before = snapshot(s)
    with pytest.raises(ScopedBackportDenied, match="LIVE_RECEIPT_REQUIRED"):
        root.review_baseline(helper=True)
    assert snapshot(s) == before


@pytest.mark.parametrize("fault", ["none","consumption","wrong_release","expired","signature","unknown_authority","directory","envelope"])
@pytest.mark.parametrize("closure", [False, True])
def test_historical_owner_receipt_is_evidence_only(staged, monkeypatch, fault, closure):
    import pwd
    s = staged
    opts = {"closure_schema": root.upgrade.DEPENDENCY_CLOSURE} if closure else {"helper": True}
    for item in s.items.values():
        item["State"]["OOMKilled"] = False
    key = Ed25519PrivateKey.generate()
    proof = normal_proof(s.prior, key)
    aid = proof["payload"]["approval_id"]
    receipt = dict(schema_version="2.0", approval_id=aid, release_id=s.prior["release_id"],
                   consumed_at=proof["payload"]["issued_at"], one_use=True)
    for k in ("authority_kind","teams_claim","teams_claim_consumed"):
        s.journal.pop(k)
    s.journal["approval_id"] = aid
    if fault == "unknown_authority": s.journal["authority_kind"] = "custom"
    if fault == "consumption": receipt["one_use"] = False
    if fault == "wrong_release": receipt["release_id"] = s.m["release_id"]
    if fault == "expired": receipt["consumed_at"] = proof["payload"]["expires_at"]
    if fault == "signature": proof["payload"]["scope_sha256"] = "e"*64
    put(s.path,s.journal)
    put(root.consumption_path(aid),receipt)
    file = s.auth/"owner-approvals"/s.path.name
    file.parent.chmod(0o755 if fault == "directory" else 0o700)
    put(file,dict(signed_owner_proof=proof, release_id=s.prior["release_id"],
                  candidate_sha=s.prior["candidate_sha"], manifest_sha256=digest(s.prior),
                  standing_authority=s.prior["standing_authority"], provider_mutations_approved=fault == "envelope"))
    monkeypatch.setattr(root,"read_pinned_root_owner_public_key",lambda _:key.public_key())
    monkeypatch.setattr(pwd,"getpwnam",lambda _:SimpleNamespace(pw_uid=file.stat().st_uid))
    file.chmod(0o600)
    before = snapshot(s)
    if fault == "none":
        assert root.review_baseline(**opts)[2]["receipt_sha256"] == digest(s.journal)
    else:
        with pytest.raises(PermissionError):
            root.review_baseline(**opts)
    assert snapshot(s) == before


@pytest.mark.parametrize("fault", ["none","late_approval","lost_authority","write_failure"])
def test_scoped_recheck_under_lock_and_rollback(staged, monkeypatch, fault):
    from contextlib import contextmanager
    s = staged
    policy = dict.fromkeys(root.upgrade.REUSABLE_POLICY_FIELDS)
    policy.update(schema_version="3.0", per_release_review_required=True,
                  file_sha256={"native_deploy":sha256(b"old").hexdigest()})
    plan = root.upgrade.plan_upgrade("a"*40,"b"*40,b"old",b"old",b"new",
                                    json.dumps(policy).encode(),helper=True)
    host, m, baseline = root.review_baseline(helper=True)
    scope = root.maintenance_scope(plan,"c"*40,"a"*40,m,baseline)
    held, writes, listeners = [], [], ["active"]
    @contextmanager
    def lock(manifest):
        assert manifest == m and not held
        held.append(1)
        try: yield
        finally: held.pop()
    monkeypatch.setattr(host,"release_lock",lock)
    monkeypatch.setattr(host,"snapshot_protected",lambda: {})
    monkeypatch.setattr(host,"verify_protected_unchanged",lambda _:None)
    monkeypatch.setattr(root,"make_plan",lambda *a,**kw:plan)
    monkeypatch.setattr(root,"state",lambda _:listeners[0])
    monkeypatch.setattr(root,"set_triggers",lambda cmd:listeners.__setitem__(0,"active" if cmd=="start" else "inactive"))
    monkeypatch.setattr(root,"check_workers",lambda:None)
    monkeypatch.setattr(live,"atomic_root_json",put)
    data = {f.path:f.before for f in plan.files}
    def replace(path,before,after,mode):
        assert held and listeners == ["inactive"] and data[path] == before
        writes.append(path)
        data[path] = after
        if fault=="write_failure" and len(writes)==2: raise RuntimeError("injected")
    def restore(changes):
        assert held and listeners == ["inactive"]
        for path,before,_,_ in changes: data[path]=before
    def verify(current,rolled_back):
        assert all(data[f.path]==(f.before if rolled_back else f.after) for f in current.files)
    monkeypatch.setattr(root,"atomic_exact_root_file",replace)
    monkeypatch.setattr(root,"restore_attempted_root_files",restore)
    monkeypatch.setattr(root,"verify_files",verify)
    def authorize(current):
        assert held and current==plan
        if fault=="late_approval": put(s.auth/"owner-approvals"/s.candidate.name,{})
        aid="planapproval-"+"b"*32
        return aid, None if fault=="lost_authority" else {"approval_id":aid}
    def exercise():
        root._apply_native(plan, scope, host, m, authorize=authorize)
    if fault=="none":
        exercise()
        assert writes == [root.upgrade.NATIVE, root.upgrade.POLICY]
    elif fault=="write_failure":
        with pytest.raises(RuntimeError,match="injected"): exercise()
        assert len(writes)==2
    else:
        with pytest.raises(ScopedBackportDenied): exercise()
        assert not writes and not root.LEDGER.exists()
    assert all(data[f.path]==(f.after if fault=="none" else f.before) for f in plan.files)
    assert not held and listeners==["active"] and not s.candidate.exists()


def test_native_closure_binds_exact_receipt_and_peers(staged, monkeypatch):
    from test_controller_dependency_closure import dependency_plan
    s = staged
    for item in s.items.values():
        item["State"]["OOMKilled"] = False
    monkeypatch.setattr(worker, "maintenance_history_predecessor",
                        lambda *_: pytest.fail("unexpected administrator lineage"))
    before = snapshot(s)
    host, m, baseline = root.review_baseline(closure_schema=root.upgrade.DEPENDENCY_CLOSURE)
    assert host is s.host and m == s.m
    assert baseline["native_manifest_sha256"] == digest(s.prior)
    assert "administrator_history_sha256" not in baseline
    assert baseline["receipt_sha256"] == digest(s.journal)
    assert baseline["peer_snapshot_sha256"] == digest(root._history_peer_snapshot(s.current))
    scope = root.maintenance_scope(dependency_plan(), "c"*40, "a"*40, m, baseline)
    assert binding.profile_for(scope, "7"*64).expected_steps()[0]["arguments"]["scope_sha256"] == digest(scope)
    assert snapshot(s) == before
    for change in ("wrong_kind", "both", "missing_peer", "bad_hash"):
        altered = deepcopy(scope)
        row = altered["staged_baseline"]
        if change in ("wrong_kind", "both"):
            row["administrator_history_sha256"] = row["native_manifest_sha256"]
        if change == "wrong_kind":
            del row["native_manifest_sha256"]
        if change == "missing_peer":
            del row["peer_snapshot_sha256"]
        if change == "bad_hash":
            row["native_manifest_sha256"] = "invalid"
        with pytest.raises(PermissionError):
            binding.profile_for(altered, "7"*64)
    s.items["jason-mcp-pilot"]["State"]["OOMKilled"] = True
    with pytest.raises(ScopedBackportDenied):
        root.review_baseline(closure_schema=root.upgrade.DEPENDENCY_CLOSURE)
