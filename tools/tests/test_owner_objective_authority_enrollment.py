"""Disposable signed Teams + canonical SQLite enrollment, never live installation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import sqlite3

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_current_install import enrollment_fixture
from kernel.identity_authority.durable import SQLiteIdentityAuthorityStore
from tools import owner_objective_authority_enrollment as a
from tools import owner_objective_current_install_plan as p
from tools.pmv4_teams_objective_store import RootObjectiveStore


def plan_args():
    prior = p.build_enrollment_plan(**enrollment_fixture())
    observed = {f.path: f.after for f in prior.activation_files}
    cfg = json.loads(observed[p.CONFIG])
    cfg["maintenance_contract_version"] = "2.0.0"
    observed[p.CONFIG] = p.canonical(cfg)
    observed[p.REGISTRATION] = p.canonical(p.registration_for(cfg))
    observed[a.POLICY] = None
    repo = Path(__file__).resolve().parents[2]
    return dict(source_sha="1" * 40, reviewed_sha="2" * 40, observed=observed,
        source={name: (repo / name).read_bytes() for name in a.SOURCE_FILES},
        owner_policy=(repo / p.OWNER_POLICY_SOURCE).read_bytes(),
        subject=dict(identity_id=p.SERVICE, identity_type="service", organization_id="aot", status="active"),
        grants=prior.refresh.grants + prior.new_grants,
        evidence=dict(predecessor_scope=prior.digest, action_grants_absent=True,
            consumers={name: dict(container_id=str(i) * 64, image_id="sha256:" + str(i + 2) * 64,
                                  revision_sha="1" * 40) for i, name in enumerate(a.CONSUMERS, 1)},
            action_contracts=[dict(name=cap,version="1.0.0",contract_token="approval-contract-sha256:"+str(i)*64)
                              for i,cap in enumerate(a.ACTION_CAPABILITIES,1)],
            protected_files={}, native={"retained_plans": {}}, gates={"breaker_state": "closed"}))


def pins():
    return dict(schema_version="2.0", source_sha="3" * 40,
        files_sha256={name: "4" * 64 for name in set(p.ANCHOR_FILES) | {a.IMPLEMENTATION, a.OWNER_READER}},
        admitted_actions=[dict(action_id=a.ACTION, scope_schema_id=a.SCHEMA,
                               capability_name=a.CONTRACT[0], capability_version=a.CONTRACT[1])])


def reference():
    return dict(approval_id="planapproval-" + "a" * 32, plan_fingerprint="b" * 64,
                step_index=0, claim_id="c" * 64, owner_evidence_sha256="d" * 64)


def database(path, plan):
    store = SQLiteIdentityAuthorityStore(path)
    db = store.connection
    for row in plan.preserved_grants:
        db.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
                   (row["grant_id"], row["subject_id"], p.canonical(row).decode()))
    db.commit()
    return db


def test_exact_four_file_projection_and_no_provider_or_anchor_authority():
    args = plan_args(); plan = a.build_plan(**args)
    assert {f.path for f in plan.files} == set(a.TARGETS)
    assert plan.files[-1].path == a.POLICY and json.loads(plan.files[-1].after)["enabled"]
    assert len(plan.grants) == 4
    assert {g["capability"] for g in plan.grants} == set(a.ACTION_CAPABILITIES)
    assert all(g["approval_required"] is (g["subject_id"] == p.SERVICE) for g in plan.grants)
    changed = {f.path: (json.loads(f.before) if f.before else None, json.loads(f.after)) for f in plan.files}
    for path in (p.CONFIG, p.REGISTRATION):
        before, after = changed[path]
        assert {k: v for k, v in before.items() if k != "policy_digest"} == {
            k: v for k, v in after.items() if k != "policy_digest"}
    old_shared, new_shared = changed[p.APPROVAL_POLICY]
    route = new_shared["organizations"]["aot"]["routes"].pop()
    assert route == a.EXPECTED_ROUTE
    new_shared["organizations"]["aot"]["service_requesters"][p.SERVICE]["route_ids"].pop()
    new_shared["policy_version"] = old_shared["policy_version"]
    assert new_shared == old_shared
    material = a.profile(plan).material()
    assert material["steps"][0]["capability_version"] == "2.0.0"
    assert material["steps"][0]["arguments"]["action_id"] == a.ACTION
    assert material["steps"][0]["arguments"]["scope_schema_id"] == a.SCHEMA
    assert not plan.scope()["independent_boundary_update_allowed"]
    assert not plan.scope()["provider_grants_created"]
    assert plan.scope()["same_container_reload"] == args["evidence"]["consumers"]


@pytest.mark.parametrize("fault", ["legacy", "wrong_action", "missing_code", "extra_code", "wrong_version"])
def test_old_or_inexact_independent_boundary_always_denies(fault):
    value = pins()
    if fault == "legacy":
        value.pop("admitted_actions"); value["schema_version"] = "1.0"
    elif fault == "wrong_action": value["admitted_actions"][0]["action_id"] = p.REFRESH_ACTION
    elif fault == "wrong_version": value["admitted_actions"][0]["capability_version"] = "1.0.0"
    elif fault == "missing_code": value["files_sha256"].pop(a.IMPLEMENTATION)
    else: value["files_sha256"]["tools/caller_supplied.py"] = "f" * 64
    with pytest.raises(PermissionError): a.admission(value)


@pytest.mark.parametrize("fault", ["extra_path", "already_active", "admin_owner", "self_approval", "human",
    "native_registration", "v1_contract", "changed_route", "duplicate_route", "unbounded", "provider_grant",
    "wrong_container", "wrong_image_revision", "policy_pin", "duplicate_key"])
def test_changed_scope_rejected_before_any_effect(fault):
    args = plan_args()
    if fault == "extra_path": args["observed"][Path("/etc/other")] = b"x"
    elif fault == "already_active": args["observed"][a.POLICY] = args["source"][a.POLICY_SOURCE]
    elif fault == "admin_owner":
        doc = json.loads(args["owner_policy"]); doc["jason_owner_object_id"] = doc["microsoft_admin_object_id"]
        args["owner_policy"] = p.canonical(doc)
    elif fault == "self_approval": args["subject"]["identity_id"] = p.OWNER
    elif fault == "human": args["subject"]["identity_type"] = "human"
    elif fault == "native_registration":
        doc = json.loads(args["observed"][p.REGISTRATION]); doc["contracts"].append([a.ACTION_CAPABILITIES[0], "1.0.0"])
        args["observed"][p.REGISTRATION] = p.canonical(doc)
    elif fault == "v1_contract":
        doc = json.loads(args["observed"][p.CONFIG]); doc.pop("maintenance_contract_version")
        args["observed"][p.CONFIG] = p.canonical(doc); args["observed"][p.REGISTRATION] = p.canonical(p.registration_for(doc))
    elif fault == "changed_route":
        doc = json.loads(args["source"][a.ROUTE_SOURCE]); doc["permission_modes"] = ["administer"]
        args["source"][a.ROUTE_SOURCE] = p.canonical(doc)
    elif fault == "duplicate_route":
        doc = json.loads(args["observed"][p.APPROVAL_POLICY]); doc["organizations"]["aot"]["routes"].append(a.EXPECTED_ROUTE)
        args["observed"][p.APPROVAL_POLICY] = p.canonical(doc)
    elif fault == "unbounded":
        doc = json.loads(args["source"][a.POLICY_SOURCE]); doc["maximum_grant_seconds"] = 86401
        args["source"][a.POLICY_SOURCE] = p.canonical(doc)
    elif fault == "provider_grant": args["grants"] = args["grants"] + (dict(args["grants"][0], capability="autotask.ticket.update"),)
    elif fault == "wrong_container": args["evidence"]["consumers"]["arbitrary"] = args["evidence"]["consumers"].pop(a.CONSUMERS[0])
    elif fault == "wrong_image_revision": args["evidence"]["consumers"][a.CONSUMERS[0]]["revision_sha"] = "9" * 40
    elif fault == "policy_pin":
        doc = json.loads(args["observed"][p.CONFIG]); doc["policy_digest"] = "9" * 64
        args["observed"][p.CONFIG] = p.canonical(doc)
    else: args["source"][a.POLICY_SOURCE] = b'{"enabled":false,"enabled":true}'
    with pytest.raises((PermissionError, KeyError)): a.build_plan(**args)


def test_atomic_grants_audit_concurrency_replay_and_permanent_revocation(tmp_path):
    plan = a.build_plan(**plan_args()); ref = reference(); path = tmp_path / "canonical.sqlite"
    db = database(path, plan); db.close()
    def apply():
        with sqlite3.connect(path, timeout=5) as connection:
            return a.grant_transition(connection, plan, ref)
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(lambda _: apply(), range(2))) == [0, 4]
    db = sqlite3.connect(path)
    a.verify_grants(db, plan, ref, after=True)
    assert db.execute("SELECT count(*) FROM authority_audit").fetchone()[0] == 4
    with pytest.raises(PermissionError): a.grant_transition(db, plan, dict(ref, claim_id="f" * 64))
    assert a.grant_transition(db, plan, ref, rollback=True) == 4
    assert a.grant_transition(db, plan, ref, rollback=True) == 0
    a.verify_grants(db, plan, ref, after=False)
    with pytest.raises(PermissionError): a.grant_transition(db, plan, ref)
    assert db.execute("SELECT count(*) FROM authority_audit").fetchone()[0] == 8


def test_entire_grant_batch_rolls_back_when_fourth_insert_fails(tmp_path):
    plan = a.build_plan(**plan_args()); db = database(tmp_path / "atomic.sqlite", plan)
    # SQLite itself interrupts the fourth write, proving no split audit/grants survive.
    db.execute("CREATE TRIGGER fail_fourth BEFORE INSERT ON authority_grants WHEN NEW.grant_id='" +
               plan.grants[-1]["grant_id"] + "' BEGIN SELECT RAISE(ABORT,'injected disk boundary'); END")
    db.commit()
    with pytest.raises(sqlite3.DatabaseError): a.grant_transition(db, plan, reference())
    assert db.execute("SELECT count(*) FROM authority_grants").fetchone()[0] == len(plan.preserved_grants)
    assert db.execute("SELECT count(*) FROM authority_audit").fetchone()[0] == 0


def test_foreign_effect_or_missing_audit_is_never_adopted(tmp_path):
    plan = a.build_plan(**plan_args()); db = database(tmp_path / "foreign.sqlite", plan)
    row = plan.grants[0]
    db.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
               (row["grant_id"], row["subject_id"], p.canonical(row).decode())); db.commit()
    with pytest.raises(PermissionError): a.grant_transition(db, plan, reference())
    with pytest.raises(PermissionError): a.grant_transition(db, plan, reference(), rollback=True)
    assert db.execute("SELECT count(*) FROM authority_audit").fetchone()[0] == 0


def make_signed(case, tmp_path):
    plan = a.build_plan(**plan_args()); prof = a.profile(plan)
    original, envelope, sign, verify = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **prof.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest, allowed_capabilities=[a.CONTRACT[0]],
                             expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = {**verify.ports, "policy_digest": prof.policy_digest,
             "allowed_components": frozenset({prof.component_id}), "registered_profiles": (prof,)}
    registry = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "root"; root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]; sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope,
                at=NOW, verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = a.SignedAuthorityEnrollmentDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return plan, decision, clock, ports


@pytest.fixture
def signed(case, tmp_path):
    return make_signed(case, tmp_path)


def loaded_readbacks(plan):
    policy = next(f.after for f in plan.files if f.path == a.POLICY)
    shared = next(f.after for f in plan.files if f.path == p.APPROVAL_POLICY)
    return {name: dict(consumer, healthy=True, authority_grant_enrollment=dict(
        schema_version="1.0", status="ready", loaded_policy_sha256=p.hash_bytes(policy),
        current_policy_sha256=p.hash_bytes(policy), loaded_approval_policy_sha256=p.hash_bytes(shared),
        current_approval_policy_sha256=p.hash_bytes(shared), native_policy_sha256=p.hash_bytes(shared),
        contracts=plan.evidence["action_contracts"], workflow_ready=True, process_id=17))
        for name, consumer in plan.evidence["consumers"].items()}


class PrivateHost:
    def __init__(self, root, plan, *, fault=None):
        self.root, self.plan, self.fault = root, plan, fault
        self.db = database(root / "authority.sqlite", plan)
        self.files = {f.path: f.before for f in plan.files}
        self.running = True; self.locked = False; self.log = []; self.result = None
    def event(self, name):
        self.log.append(name)
        if name == self.fault:
            self.fault = None
            raise RuntimeError("lost response at " + name)
    @contextmanager
    def lock(self):
        assert not self.locked; self.locked = True
        try: yield
        finally: self.locked = False
    def boundary_pins(self): return pins()
    def inspect_for_teams(self, plan, reference):
        assert self.locked and self.files == {f.path: f.before for f in plan.files}
        return plan
    def retain_intent(self, row):
        assert self.locked
        (self.root / "intent.json").write_bytes(p.canonical(row)); self.event("intent")
    def retained_intent(self, plan): return json.loads((self.root / "intent.json").read_bytes())
    def pause_consumers(self, plan): self.running = False; self.event("pause")
    def verify_quiescent(self, plan): assert not self.running
    def compare_and_set_grants(self, plan, reference, *, rollback):
        assert self.locked and not self.running
        a.grant_transition(self.db, plan, reference, rollback=rollback)
        self.event("revoke" if rollback else "grants")
    def apply_file(self, file):
        assert not self.running and self.files[file.path] == file.before
        self.files[file.path] = file.after; self.event("file-" + file.path.name)
    def verify_images_and_grants(self, plan, reference, *, after):
        assert self.files == {f.path: f.after if after else f.before for f in plan.files}
        a.verify_grants(self.db, plan, reference, after=after)
    def retain_ready(self, plan, reference):
        (self.root / "ready.json").write_bytes(p.canonical(dict(scope_sha256=plan.digest, reference=reference)))
        self.event("ready")
    def ready_retained(self, plan, reference):
        path = self.root / "ready.json"
        if not path.exists(): return False
        assert json.loads(path.read_bytes()) == dict(scope_sha256=plan.digest, reference=reference)
        return True
    def resume_consumers(self, plan): self.running = True; self.event("resume")
    def verify_loaded(self, plan, reference):
        assert self.running and self.ready_retained(plan, reference)
        self.verify_images_and_grants(plan, reference, after=True)
        self.event("loaded")
        return loaded_readbacks(plan)
    def retain_result(self, plan, reference, status):
        assert self.result in (None, status); self.result = status; self.event("result")
    def readback(self, plan, reference):
        assert self.result == "authority_enrollment_verified"
        self.verify_loaded(plan, reference)
        return a.native_receipt(plan, reference)
    def verify_recoverable_images(self, plan):
        assert all(self.files[f.path] in (f.before, f.after) for f in plan.files)
    def restore_file(self, file):
        assert not self.running and self.files[file.path] in (file.before, file.after)
        self.files[file.path] = file.before
    def verify_restored_consumers(self, plan): assert self.running


def test_real_signed_decision_completes_only_after_loaded_readback(signed, tmp_path):
    plan, decision, _, _ = signed; host = PrivateHost(tmp_path, plan)
    result = a.transact(plan, host=host, decision=decision)
    assert result["status"] == "verified"
    assert host.log.index("intent") < host.log.index("pause") < host.log.index("grants")
    assert host.log.index("file-authority-grant-actions.json") < host.log.index("ready") < host.log.index("resume")
    assert host.log.index("loaded") < host.log.index("result")
    with pytest.raises(PermissionError): a.transact(plan, host=host, decision=decision)
    assert host.log.count("grants") == 1


@pytest.mark.parametrize("fault", ["pause", "grants", "file-universal-approval-policy.json",
    "file-owner-objective.json", "file-owner-objective-registration.json", "file-authority-grant-actions.json"])
def test_every_precommit_boundary_restores_files_and_retires_only_own_grants(signed, tmp_path, fault):
    plan, decision, _, _ = signed; host = PrivateHost(tmp_path, plan, fault=fault)
    with pytest.raises(RuntimeError): a.transact(plan, host=host, decision=decision)
    ref, _ = decision.retained(plan)
    host.verify_images_and_grants(plan, ref, after=False)
    assert host.running and host.result == "authority_enrollment_rollback_verified"
    assert host.log.count("grants") <= 1


@pytest.mark.parametrize("fault", ["intent", "ready", "resume", "loaded", "result"])
def test_crash_recovery_after_expiry_never_repeats_grant_effect(signed, tmp_path, fault):
    plan, decision, clock, _ = signed; host = PrivateHost(tmp_path, plan, fault=fault)
    with pytest.raises(RuntimeError): a.transact(plan, host=host, decision=decision)
    clock[0] += timedelta(hours=1)
    count = host.log.count("grants")
    result = a.recover(host.retained_intent(plan), host=host, decision=decision)
    assert host.log.count("grants") == count
    if fault == "intent":
        assert result["status"] == "authority_enrollment_rollback_verified"
        assert count == 0
    else:
        assert result["status"] == "verified" and count == 1


@pytest.mark.parametrize("field", ["owner_policy", "scope", "images", "teams_claim"])
def test_tampered_retained_images_claim_or_scope_never_recovers(signed, tmp_path, field):
    plan, decision, _, _ = signed; host = PrivateHost(tmp_path, plan, fault="ready")
    with pytest.raises(RuntimeError): a.transact(plan, host=host, decision=decision)
    row = host.retained_intent(plan)
    if field == "owner_policy": row[field] = "e30="
    elif field == "scope": row[field]["capability_version"] = "1.0.0"
    elif field == "images": row[field][-1]["after"] = "e30="
    else: row[field]["claim_id"] = "e" * 64
    prior = list(host.log)
    with pytest.raises((PermissionError, KeyError, ValueError)): a.recover(row, host=host, decision=decision)
    assert host.log == prior


def test_changed_current_owner_and_expired_original_claim_have_no_effect(signed, tmp_path):
    plan, decision, clock, ports = signed; host = PrivateHost(tmp_path, plan)
    ports["current_owner_identity"] = lambda *args: None
    with pytest.raises(PermissionError): a.transact(plan, host=host, decision=decision)
    ports["current_owner_identity"] = lambda *args: p.OWNER
    clock[0] += timedelta(hours=1)
    with pytest.raises(PermissionError): a.transact(plan, host=host, decision=decision)
    assert host.log == []


def test_v1_refresh_scope_and_action_set_remain_unchanged():
    from test_owner_objective_current_install import refresh_fixture
    refresh = p.build_refresh_plan(**refresh_fixture())
    assert "scope_schema_id" not in refresh.scope()
    assert p.refresh_profile(refresh).steps[0]["capability_version"] == "1.0.0"
    assert "action_id" not in p.refresh_profile(refresh).steps[0]["arguments"]
    assert a.POLICY not in p.REFRESH_TARGETS and p.APPROVAL_POLICY not in p.REFRESH_TARGETS


def test_current_worker_refuses_config_only_v2_activation(monkeypatch):
    from tools import owner_objective_root_worker as worker
    cfg = json.loads(plan_args()["observed"][p.CONFIG])
    def denied(*args): raise PermissionError("installed schema-1 anchor")
    monkeypatch.setattr(worker, "anchor_call", denied)
    with pytest.raises(PermissionError): worker.current_registration(cfg)
    monkeypatch.setattr(worker, "anchor_call", lambda *args: a.admission(pins()))
    assert worker.current_registration(cfg) == p.registration_for(cfg)


@pytest.mark.parametrize("fault", ["missing_consumer", "wrong_container", "old_loaded_policy", "old_route",
    "wrong_registry", "fresh_probe_only", "unhealthy", "missing_native_pin"])
def test_actual_loaded_readback_fails_closed(fault):
    plan = a.build_plan(**plan_args()); proof = loaded_readbacks(plan)
    one = proof[a.CONSUMERS[0]]; state = one["authority_grant_enrollment"]
    if fault == "missing_consumer": proof.pop(a.CONSUMERS[1])
    elif fault == "wrong_container": one["container_id"] = "f" * 64
    elif fault == "old_loaded_policy": state["loaded_policy_sha256"] = "f" * 64
    elif fault == "old_route": state["loaded_approval_policy_sha256"] = "f" * 64
    elif fault == "wrong_registry": state["contracts"] = []
    elif fault == "fresh_probe_only": state["status"] = "inactive"
    elif fault == "unhealthy": one["healthy"] = False
    else: state.pop("native_policy_sha256")
    with pytest.raises(PermissionError): a.verify_loaded_readbacks(plan, proof)


def test_foreign_deleted_batch_member_is_not_recreated(tmp_path):
    plan = a.build_plan(**plan_args()); ref = reference(); db = database(tmp_path / "deleted.sqlite", plan)
    a.grant_transition(db, plan, ref)
    db.execute("DELETE FROM authority_grants WHERE grant_id=?", (plan.grants[-1]["grant_id"],)); db.commit()
    with pytest.raises(PermissionError): a.grant_transition(db, plan, ref)
    with pytest.raises(PermissionError): a.grant_transition(db, plan, ref, rollback=True)


@pytest.fixture
def integrated_host(case, tmp_path, monkeypatch):
    """Real Root dispatcher/store/host methods with private files/DB and a Docker port."""
    import base64
    import os
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    from tools import scoped_backport_four_unit_drift_reconcile as drift
    ledger=tmp_path/"ledger";ledger.mkdir(mode=0o700)
    queue=tmp_path/"queue";queue.mkdir(mode=0o700)
    files=tmp_path/"files";files.mkdir(mode=0o700)
    monkeypatch.setattr(p,"LEDGER",ledger)
    monkeypatch.setattr(p,"ANCHOR_HANDOFF",queue/"maintenance-handoff.json")
    monkeypatch.setattr(worker,"PRIVATE",queue)
    old_policy=a.POLICY
    monkeypatch.setattr(a,"POLICY",files/"authority-grant-actions.json")
    monkeypatch.setattr(a,"TARGETS",{(a.POLICY if path==old_policy else path):mode for path,mode in a.TARGETS.items()})
    monkeypatch.setattr(p,"AUTHORITY",tmp_path/"canonical.sqlite")
    plan,decision,clock,ports=make_signed(case,tmp_path)
    prof=a.profile(plan);store=decision.store
    store.retain_reviewed_offer(scope=plan.scope(),profile=prof,at=NOW)
    db=database(p.AUTHORITY,plan);db.close()
    # The concrete host checks the production UID contract even in this private
    # fixture. Preserve that check when the existing disposable CI runs as Root.
    if os.geteuid() == 0:
        assert p.AUTHORITY == tmp_path / "canonical.sqlite"
        os.chown(p.AUTHORITY, 1000, 1000)
    mapping={f.path:(f.path if f.path==a.POLICY else files/f.path.name) for f in plan.files}
    for f in plan.files:
        if f.before is not None:
            mapping[f.path].write_bytes(f.before);mapping[f.path].chmod(f.mode)
    cfg=json.loads(next(f.before for f in plan.files if f.path==p.CONFIG))
    log=[];fault=[None];states={p.UNITS[1]:"active"}
    def event(name):
        log.append(name)
        if fault[0]==name:
            fault[0]=None
            raise RuntimeError("lost response: "+name)
    def local(path):return mapping.get(Path(path),Path(path))
    def read(path,uid,mode,**kwargs):
        target=local(path)
        assert target==tmp_path or tmp_path in target.parents
        assert not target.is_symlink() and target.stat().st_nlink==1
        assert target.stat().st_mode&0o777==mode
        return target.read_bytes()
    def write(path,before,after,mode):
        target=local(path)
        assert tmp_path in target.parents and (target.read_bytes() if target.exists() else None)==before
        temp=target.with_suffix(target.suffix+".tmp")
        temp.write_bytes(after);temp.chmod(mode);os.replace(temp,target)
        event("write:"+target.name)
    monkeypatch.setattr(a.install,"read",read)
    monkeypatch.setattr(a.install,"write_root",write)
    monkeypatch.setattr(a.install,"state",lambda unit:states.get(unit,"inactive"))
    def systemctl(operation,unit,*args):
        assert unit==p.UNITS[1] and operation in ("start","stop")
        states[unit]="active" if operation=="start" else "inactive"
        event(operation+":listener")
        return b""
    monkeypatch.setattr(a.install,"systemctl",systemctl)
    monkeypatch.setattr(anchor,"authority_boundary_pins",lambda **kwargs:pins())
    monkeypatch.setattr(anchor,"pinned_bytes",lambda path,mode=0o444,maximum=2_000_000:read(path,0,mode))
    monkeypatch.setattr(anchor,"context",lambda *args,**kwargs:(cfg,store,ports))
    monkeypatch.setattr(worker,"admitted_maintenance_pairs",lambda:frozenset(
        (row["action_id"],row["scope_schema_id"]) for row in anchor.maintenance_catalogue(pins())["actions"]))
    monkeypatch.setattr(drift,"eval_guard",lambda path:dict(status="pass",problems=[]))
    # Anchor's default store remains the real class, rooted only in this private fixture.
    original_init=RootObjectiveStore.__init__
    monkeypatch.setattr(RootObjectiveStore,"__init__",lambda self,**kwargs:
        original_init(self,root=store.root,production=False))
    class Clock:
        @staticmethod
        def now(tz):return clock[0]
    monkeypatch.setattr(a,"datetime",Clock)
    containers={}
    def loaded():
        policy=a.POLICY.read_bytes() if a.POLICY.exists() else None
        shared=local(p.APPROVAL_POLICY).read_bytes()
        return dict(schema_version="1.0",status="ready" if policy else "inactive",
            loaded_policy_sha256=None if policy is None else p.hash_bytes(policy),
            current_policy_sha256=None if policy is None else p.hash_bytes(policy),
            loaded_approval_policy_sha256=p.hash_bytes(shared),current_approval_policy_sha256=p.hash_bytes(shared),
            native_policy_sha256=json.loads(local(p.CONFIG).read_bytes())["policy_digest"],
            contracts=plan.evidence["action_contracts"] if policy else [],workflow_ready=bool(policy),process_id=101)
    for name,identity in plan.evidence["consumers"].items():
        containers[name]=dict(Name="/"+name,Id=identity["container_id"],Image=identity["image_id"],
            Config={"Labels":{"org.opencontainers.image.revision":identity["revision_sha"]}}, HostConfig={},
            State={"Running":True,"Health":None if name=="jason-mcp-pilot" else {"Status":"healthy"},
                   "Pid":101,"StartedAt":"before"},loaded=loaded(),started="before")
    def run(*argv,**kwargs):
        if argv[:3]==("/usr/bin/docker","inspect","--type"):
            assert argv[3]=="container" and argv[4] in a.CONSUMERS
            return json.dumps([containers[argv[4]]]).encode()
        if argv[:2] in (("/usr/bin/docker","stop"),("/usr/bin/docker","start")):
            target=argv[-1];name=next(name for name,row in containers.items() if row["Id"]==target)
            assert name in a.CONSUMERS
            if argv[1]=="stop":
                assert argv[2:4]==("--time","30")
                containers[name]["State"]["Running"]=False
            else:
                containers[name]["State"].update(Running=True,Pid=102,StartedAt="after")
                containers[name]["loaded"]=loaded();containers[name]["started"]="after"
            event(argv[1]+":"+name);return b""
        if argv[:2]==("/usr/bin/docker","exec"):
            if argv[-1]==a.MCP_HEALTH_PROGRAM:
                assert argv[2:4]==("--user","1000:1000")
                assert argv[4]==containers["jason-mcp-pilot"]["Id"]
                assert argv[5:9]==("python3","-I","-B","-c")
                return p.canonical(mcp_health())
            assert argv[2:4]==("--user","1000:1000") and argv[4] in a.CONSUMERS
            assert argv[5:9]==("python3","-I","-B","-c") and argv[9]==a._HEALTH_CODE
            name=argv[4];assert argv[10]==str(a._HEALTH_PORTS[name])
            value=deepcopy(containers[name]["loaded"])
            value["current_policy_sha256"]=p.hash_bytes(a.POLICY.read_bytes()) if a.POLICY.exists() else None
            value["current_approval_policy_sha256"]=p.hash_bytes(local(p.APPROVAL_POLICY).read_bytes())
            event("health:"+name)
            return json.dumps(value).encode()
        assert argv[:4]==a.install.AL
        if argv[-1]==a._GRANT_CODE.replace("__PINNED_AUTHORITY_ANCHOR__",repr(str(p.ANCHOR))):
            row=json.loads(kwargs["input"]);actual,ref=a.restore_intent(row["intent"])
            assert actual==plan and all(not c["State"]["Running"] for c in containers.values())
            with sqlite3.connect(p.AUTHORITY) as db:
                count=a.grant_transition(db,actual,ref,rollback=row["rollback"])
            event("cas:rollback" if row["rollback"] else "cas:create")
            return str(count).encode()
        assert a.install.USER_FILE_CODE in argv
        path,before,after=argv[-3:]
        write(Path(path),base64.b64decode(before),base64.b64decode(after),0o600)
        return b""
    monkeypatch.setattr(a.install,"run",run)
    real_class=a.AuthorityEnrollmentHost
    hosts=[]
    def factory(candidate,reviewed):
        host=real_class(candidate,reviewed);host.plan=plan
        host.boundary_pins=lambda:pins()
        host._protected=lambda:plan.evidence["protected_files"]
        def inspect():
            assert all(host._read_optional(f.path)==f.before for f in plan.files)
            return plan
        host.inspect=inspect
        host._native_after_reload=lambda value:None  # existing native guard has separate source tests
        @contextmanager
        def lock():yield
        host.lock=lock
        hosts.append(host);return host
    monkeypatch.setattr(a,"AuthorityEnrollmentHost",factory)
    def historical(actual,installed):
        assert actual==plan and installed==pins()
        assert local(p.APPROVAL_POLICY).read_bytes() in tuple(
            value for f in plan.files if f.path==p.APPROVAL_POLICY for value in (f.before,f.after))
        return store,ports
    monkeypatch.setattr(a,"_historical_context",historical)
    claim,_=store.historical_native_claim(approval_id=decision.approval_id,step_index=0,
        signed_envelope=decision.signed_envelope,authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    offer=store.reviewed_offer(a.COMPONENT)
    adapter=worker.ApprovalInfrastructureObjective(offer,cfg)
    with pytest.raises(PermissionError,match="HANDOFF_PENDING"):
        adapter.execute(claim,reauthorize=lambda:claim)
    assert p.ANCHOR_HANDOFF.exists()
    return dict(plan=plan,decision=decision,clock=clock,store=store,ports=ports,anchor=anchor,
        hosts=hosts,log=log,fault=fault,containers=containers,states=states,read=read)


def test_existing_worker_handoff_reaches_real_fixed_adapter_and_original_receipt(integrated_host):
    x=integrated_host
    result=x["anchor"].handle_handoff(p,pins())
    assert result["status"]=="verified" and not p.ANCHOR_HANDOFF.exists()
    assert x["states"][p.UNITS[1]]=="active"
    assert x["log"].count("cas:create")==1
    assert x["log"].index("stop:jason-runtime")<x["log"].index("cas:create")
    assert x["log"].index("write:authority-grant-actions.json")<x["log"].index("start:jason-runtime")
    assert x["store"].status(approval_id=x["decision"].approval_id)["state"]=="verified_complete"
    ref,_=x["decision"].retained(x["plan"])
    with sqlite3.connect(p.AUTHORITY) as db:a.verify_grants(db,x["plan"],ref,after=True)


def test_fixed_adapter_recovers_original_signed_claim_after_policy_change_and_expiry(integrated_host):
    x=integrated_host;x["fault"][0]="write:"+x["plan"].digest+".ready.json"
    with pytest.raises(RuntimeError):x["anchor"].handle_handoff(p,pins())
    assert p.ANCHOR_HANDOFF.exists() and x["log"].count("cas:create")==1
    original=x["decision"].retained(x["plan"])[0]
    assert json.loads(x["read"](p.CONFIG,0,0o600))["policy_digest"]!=a.profile(x["plan"]).policy_digest
    x["clock"][0]+=timedelta(hours=1)
    result=x["anchor"].handle_handoff(p,pins())
    assert result["status"]=="verified" and result["claim_id"]==original["claim_id"]
    assert x["log"].count("cas:create")==1 and not p.ANCHOR_HANDOFF.exists()


def test_fixed_adapter_closes_verified_rollback_without_new_decision(integrated_host):
    x=integrated_host;x["fault"][0]="write:authority-grant-actions.json"
    result=x["anchor"].handle_handoff(p,pins())
    assert result["status"]=="verified_rolled_back"
    assert x["log"].count("cas:create")==1 and x["log"].count("cas:rollback")==1
    assert all(row["loaded"]["status"]=="inactive" for row in x["containers"].values())
    assert not p.ANCHOR_HANDOFF.exists() and x["states"][p.UNITS[1]]=="active"


def test_expanded_handoff_is_denied_by_old_anchor_before_host_effect(integrated_host):
    x=integrated_host;legacy=dict(pins(),schema_version="1.0");legacy.pop("admitted_actions")
    # Schema-1 never selects the new dispatcher. Its original exact refresh
    # scope gate fails before any host adapter or effect is invoked.
    with pytest.raises((PermissionError,KeyError,FileNotFoundError)):
        x["anchor"].handle_handoff(p,legacy)
    assert x["log"]==[] and p.ANCHOR_HANDOFF.exists()


def test_same_reviewed_source_can_enroll_real_authority_without_noop_release():
    args=plan_args();cfg=json.loads(args["observed"][p.CONFIG]);cfg["source_sha"]=args["source_sha"]
    args["observed"][p.CONFIG]=p.canonical(cfg)
    args["observed"][p.REGISTRATION]=p.canonical(p.registration_for(cfg))
    plan=a.build_plan(**args);material=a.profile(plan).material()
    assert material["steps"][0]["arguments"]["candidate_sha"]==material["steps"][0]["arguments"]["rollback_sha"]
    assert plan.grants and plan.files[-1].before is None


def test_verified_rollback_needs_fresh_reviewed_state_and_never_revives_tombstones(tmp_path):
    args=plan_args();original=a.build_plan(**args);old_reference=reference()
    db=database(tmp_path/"retry.sqlite",original)
    a.grant_transition(db,original,old_reference)
    a.grant_transition(db,original,old_reference,rollback=True)
    with pytest.raises(PermissionError):a.grant_transition(db,original,old_reference)
    # A real stop/restore changes observed start state. That exact new before
    # image is scope-bound and receives a new signed plan; there is no nonce.
    fresh_args=deepcopy(args)
    fresh_args["evidence"]["native"]["peers"]={name:{"started_at":"2026-11-21T04:10:00Z"}
                                             for name in a.CONSUMERS}
    fresh=a.build_plan(**fresh_args)
    assert fresh.digest!=original.digest
    assert not {g["grant_id"] for g in fresh.grants}&{g["grant_id"] for g in original.grants}
    assert a.grant_transition(db,fresh,dict(old_reference,claim_id="f"*64))==4
    for row in original.grants:
        saved=json.loads(db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",(row["grant_id"],)).fetchone()[0])
        assert saved==dict(row,status="revoked")


def test_pinned_owner_reader_loads_without_importing_foreign_regular_kernel_package(tmp_path,monkeypatch):
    import importlib.util
    import sys
    from types import SimpleNamespace
    repo=Path(__file__).resolve().parents[2]
    module_path=tmp_path/a.IMPLEMENTATION
    reader_path=tmp_path/a.OWNER_READER
    module_path.parent.mkdir(parents=True);reader_path.parent.mkdir(parents=True)
    module_path.write_bytes((repo/a.IMPLEMENTATION).read_bytes())
    reader_path.write_bytes((repo/a.OWNER_READER).read_bytes())
    assert not (reader_path.parent/"__init__.py").exists()
    def wrong(*args):raise AssertionError("foreign kernel reader selected")
    monkeypatch.setitem(sys.modules,"implementation.kernel.owner_authorization_policy",SimpleNamespace(validate_policy=wrong))
    spec=importlib.util.spec_from_file_location("_private_pinned_authority",module_path)
    module=importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules,spec.name,module);spec.loader.exec_module(module)
    owner=module.owner_from((repo/p.OWNER_POLICY_SOURCE).read_bytes())
    assert owner.owner_principal==p.OWNER and owner.owner_oid==p.OWNER_OID
    with pytest.raises(PermissionError):module.owner_from(b"{}")


def mcp_health():
    """Same six-field readiness contract observed on the actual MCP process."""
    return dict(status="ok", service="jason-mcp", mcp_path="/mcp",
                mode="governed-read-plus-actions", write_capabilities=["service.ticket.note.create"],
                write_tools_enabled=True)


def mcp_row():
    return dict(Name="/jason-mcp-pilot", Id="a"*64, Image="sha256:"+"b"*64,
        Config={"Env":[],"Labels":{}}, HostConfig={}, Mounts=[],
        State=dict(Running=True, Pid=321, StartedAt="2026-11-29T12:33:43Z", Health=None))


def test_mcp_readiness_uses_fixed_actual_process_without_docker_health():
    row = mcp_row()
    calls = []
    def docker(*args, **kwargs):
        calls.append((args, kwargs))
        return p.canonical(mcp_health())
    actual = a.mcp_readiness(row, docker=docker, read_container=lambda: deepcopy(row))
    assert actual == row
    assert calls == [(("exec","--user","1000:1000",row["Id"],"python3","-I","-B","-c",a.MCP_HEALTH_PROGRAM),
                     {"timeout":15})]
    readonly = dict(mcp_health(), mode="read-only", write_capabilities=[], write_tools_enabled=False)
    assert a.validate_mcp_readiness(p.canonical(readonly)) == readonly


@pytest.mark.parametrize("damage", ["id","image","pid","start","config"])
def test_mcp_readiness_rejects_any_process_or_config_change_across_the_probe(damage):
    row = mcp_row(); after = deepcopy(row)
    if damage == "id": after["Id"] = "c"*64
    elif damage == "image": after["Image"] = "sha256:"+"c"*64
    elif damage == "pid": after["State"]["Pid"] += 1
    elif damage == "start": after["State"]["StartedAt"] = "2026-11-29T13:00:00Z"
    else: after["Config"]["Env"] = ["EXACT_FIXTURE=value"]
    with pytest.raises(PermissionError, match="MCP_PROCESS_CHANGED_DURING_READINESS"):
        a.mcp_readiness(row, docker=lambda *args,**kwargs:p.canonical(mcp_health()), read_container=lambda:after)


@pytest.mark.parametrize("damage", ["status","service","path","mode","flags","duplicates","types","empty","json"])
def test_mcp_readiness_requires_the_complete_existing_service_contract(damage):
    value = mcp_health()
    if damage == "status": value["status"] = "failed"
    elif damage == "service": value["service"] = "other"
    elif damage == "path": value["mcp_path"] = "/alternate"
    elif damage == "mode": value["mode"] = "read-only"
    elif damage == "flags": value["write_tools_enabled"] = False
    elif damage == "duplicates": value["write_capabilities"] *= 2
    elif damage == "types": value["write_capabilities"] = [False]
    raw = b"" if damage == "empty" else b"{" if damage == "json" else p.canonical(value)
    with pytest.raises(PermissionError, match="MCP_READINESS_RESPONSE"):
        a.validate_mcp_readiness(raw)


def test_shared_health_keeps_runtime_docker_health_mandatory():
    host = object.__new__(a.AuthorityEnrollmentHost)
    runtime = dict(State=dict(Running=True, Health=None))
    assert host._consumer_healthy("jason-runtime", runtime) is False
    runtime["State"]["Health"] = {"Status":"healthy"}
    assert host._consumer_healthy("jason-runtime", runtime) is True
    runtime["State"]["Running"] = False
    assert host._consumer_healthy("jason-runtime", runtime) is False
