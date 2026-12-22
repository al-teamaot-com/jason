"""Exact signed successor handoff and recovery against private native boundaries."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_authority_enrollment import plan_args as authority_plan_args
from tools import owner_objective_anchor_successor as s
from tools import owner_objective_current_install_plan as p
from tools.pmv4_teams_objective_store import RootObjectiveStore

SUCCESSOR_SUFFIX = b"\n# Private successor fixture: reviewed immutable next generation.\n"


def plan_args():
    """Pure real-source fixture, shared with independent launcher tests."""
    prior = authority_plan_args()
    repo = Path(__file__).resolve().parents[2]
    actions, names = s.source_declarations((repo / s.ENTRY).read_bytes())
    bootstrap_source = {name: (repo / name).read_bytes() for name in names}
    files = {name: p.hash_bytes(raw) for name, raw in bootstrap_source.items()}
    bootstrap = p.canonical(dict(schema_version="1.0", source_sha="3" * 40,
                                 files_sha256=files))
    before = p.canonical(dict(schema_version="3.0", source_sha="3" * 40,
        files_sha256=files, admitted_actions=list(actions), generation_id="bootstrap",
        bootstrap_sha256=p.hash_bytes(bootstrap)))
    source = dict(bootstrap_source)
    source[s.ENTRY] += SUCCESSOR_SUFFIX
    return dict(source_sha="1" * 40, reviewed_sha="2" * 40, before_pins=before,
        bootstrap_pins=bootstrap, owner_policy=prior["owner_policy"],
        native_config=prior["observed"][p.CONFIG], source=source,
        staged_before={name: None for name in names},
        evidence=dict(protected_files={}, native={"retained_plans": {}},
                      gates={"breaker_state": "closed"}))


def make_signed(case, tmp_path, plan):
    """A real Root-retained original Teams signature, claim and reviewed offer."""
    prof = s.profile(plan)
    original, envelope, sign, verify = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **prof.expected_steps()[0],
                             "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest,
        allowed_capabilities=[s.CONTRACT[0]], expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = {**verify.ports, "policy_digest": prof.policy_digest,
        "allowed_components": frozenset({prof.component_id}), "registered_profiles": (prof,)}
    registry = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "root"; root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(), profile=prof, at=NOW)
    staged = store.stage(approval_id=aid, material=material, at=NOW - timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope,
                at=NOW, verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = s.SignedAnchorSuccessorDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return decision, clock, ports


@pytest.fixture
def integrated_host(case, tmp_path, monkeypatch):
    """Real host, queue adapter, dispatcher and Root store; native IO stays private.

    The process/protected-state ports model the fixed service without starting
    systemd or a subprocess. Files use the actual atomic writer and bundle
    verifier. Only native observations, UID custody and reviewed Git reads are
    supplied by the fixture; transaction and recovery methods are unmodified.
    """
    return make_private_host(case, tmp_path, monkeypatch)


def make_private_host(case, tmp_path, monkeypatch, *, prior=None):
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    args = plan_args()
    directories = {name: tmp_path / name for name in
                   ("bootstrap", "generations", "control", "ledger", "queue", "protected")}
    for directory in directories.values(): directory.mkdir(mode=0o700)
    monkeypatch.setattr(s, "BOOTSTRAP_ROOT", directories["bootstrap"])
    monkeypatch.setattr(s, "BOOTSTRAP_PINS", directories["control"] / "bootstrap.json")
    monkeypatch.setattr(s, "GENERATIONS", directories["generations"])
    s.GENERATIONS.chmod(0o755)
    monkeypatch.setattr(p, "ANCHOR_CONFIG", directories["control"] / "active.json")
    monkeypatch.setattr(p, "LEDGER", directories["ledger"])
    monkeypatch.setattr(p, "ANCHOR_HANDOFF", directories["queue"] / "maintenance-handoff.json")
    monkeypatch.setattr(worker, "PRIVATE", directories["queue"])
    monkeypatch.setattr(anchor, "__file__", str(s.BOOTSTRAP_ROOT / s.ENTRY))
    monkeypatch.setattr(anchor, "RECOVERY_ONLY", False, raising=False)
    mapping = {}
    def seed(path, raw, mode):
        path.parent.mkdir(parents=True, exist_ok=True)
        for parent in path.parents:
            if parent == tmp_path: break
            parent.chmod(0o755)
        path.write_bytes(raw); path.chmod(mode)
    bootstrap_source = dict(args["source"])
    bootstrap_source[s.ENTRY] = bootstrap_source[s.ENTRY].removesuffix(SUCCESSOR_SUFFIX)
    if prior is not None:
        # Model an already independently admitted prior generation. Only
        # disposable selectors are seeded, never a production enrollment.
        bootstrap_source = prior.bootstrap
        args["bootstrap_pins"] = p.canonical(dict(schema_version="1.0", source_sha="4" * 40,
            files_sha256={k: p.hash_bytes(v) for k, v in bootstrap_source.items()}))
        pins = dict(json.loads(args["before_pins"]), generation_id="3" * 40 + "-" + "a" * 24,
            bootstrap_sha256=p.hash_bytes(args["bootstrap_pins"]),
            files_sha256={k: p.hash_bytes(v) for k, v in prior.source.items()})
        args["before_pins"] = p.canonical(pins)
        for name, raw in prior.source.items():
            seed(s.generation_root(pins) / name, raw, 0o444)
        monkeypatch.setattr(anchor, "__file__", str(s.generation_root(pins) / s.ENTRY))
    seed(s.BOOTSTRAP_PINS, args["bootstrap_pins"], 0o400)
    seed(p.ANCHOR_CONFIG, args["before_pins"], 0o400)
    for name, raw in bootstrap_source.items(): seed(s.BOOTSTRAP_ROOT / name, raw, 0o444)
    cfg = json.loads(args["native_config"])
    unit = ("[Service]\nProtectSystem=strict\nRestart=on-failure\nReadWritePaths="
            + str(s.GENERATIONS) + "\nExecStart=/usr/bin/python3 -I -B "
            + str(s.BOOTSTRAP_ROOT / s.ENTRY) + "\n").encode()
    protected = {p.CONFIG: (args["native_config"], 0o600), p.EXECUTOR_UNIT: (unit, 0o644),
                 p.REGISTRATION: (p.canonical(p.registration_for(cfg)), 0o444),
                 p.OWNER_POLICY: (args["owner_policy"], 0o444)}
    for i, name in enumerate(p.TRUSTED_FILES):
        protected[p.TRUSTED / name] = (b"# private protected trusted source " + str(i).encode() + b"\n", 0o444)
    for i, (logical, (raw, mode)) in enumerate(protected.items()):
        physical = directories["protected"] / str(i) / logical.name
        seed(physical, raw, mode); mapping[logical] = physical
    log = []; fault = [None]; states = {p.UNITS[1]: "active"}; locked = [False]
    native = deepcopy(args["evidence"]["native"]); gates = deepcopy(args["evidence"]["gates"])
    def event(name):
        log.append(name)
        if fault[0] == name:
            fault[0] = None
            raise RuntimeError("lost response: " + name)
    def local(path):
        target = mapping.get(Path(path), Path(path))
        assert target == tmp_path or tmp_path in target.parents
        assert target.is_absolute() and ".." not in target.parts
        return target
    def root_dir(path):
        target = local(path)
        for item in (target, *target.parents):
            if item == tmp_path.parent: break
            assert item.is_dir() and not item.is_symlink() and not item.stat().st_mode & 0o022
    def read(path, uid, mode, maximum=1_000_000, empty=False, **kwargs):
        target = local(path); root_dir(target.parent)
        assert target.is_file() and not target.is_symlink() and target.resolve() == target
        meta = target.stat()
        assert meta.st_nlink == 1 and meta.st_mode & 0o777 == mode
        assert (0 if empty else 1) <= meta.st_size <= maximum
        return target.read_bytes()
    original_write = s.install.write_root
    def write(path, before, after, mode):
        target = local(path)
        assert locked[0], "native write outside existing maintenance lock"
        original_write(target, before, after, mode)
        event("write:" + target.name)
    monkeypatch.setattr(s.install, "root_dir", root_dir)
    monkeypatch.setattr(s.install, "read", read)
    monkeypatch.setattr(s.install, "write_root", write)
    monkeypatch.setattr(s.install, "state", lambda unit: states.get(unit, "inactive"))
    def systemctl(operation, unit, *extra):
        assert locked[0] and unit == p.UNITS[1] and operation in ("start", "stop") and not extra
        states[unit] = "active" if operation == "start" else "inactive"
        event(operation + ":listener"); return b""
    monkeypatch.setattr(s.install, "systemctl", systemctl)
    def pinned(path, mode=0o444, maximum=2_000_000): return read(path, 0, mode, maximum=maximum)
    monkeypatch.setattr(anchor, "pinned_bytes", pinned)
    def verified():
        pins, root, recovery = s.select_verified_generation(entry_path=Path(anchor.__file__).resolve(),
            active_raw=read(p.ANCHOR_CONFIG, 0, 0o400),
            bootstrap_raw=read(s.BOOTSTRAP_PINS, 0, 0o400), read_bytes=pinned)
        anchor.RECOVERY_ONLY = recovery
        return pins, root
    monkeypatch.setattr(anchor, "verify_anchor", verified)
    monkeypatch.setattr(anchor, "state_is_own_executor", lambda value: value is p)
    def git(*argv):
        if argv == ("merge-base", "--is-ancestor", "3" * 40, args["source_sha"]): return b""
        assert len(argv) == 2 and argv[0] == "show"
        sha, name = argv[1].split(":", 1)
        assert sha in (args["source_sha"], args["reviewed_sha"])
        return args["source"][name]
    monkeypatch.setattr(s.install, "git", git)
    def review_source(value, candidate, reviewed):
        assert value is p and (candidate, reviewed) == (args["source_sha"], args["reviewed_sha"])
    monkeypatch.setattr(anchor, "verify_review_source", review_source)
    shared = {"store": None, "ports": {}}
    monkeypatch.setattr(anchor, "context", lambda *a, **kw: (cfg, shared["store"], shared["ports"]))
    hosts = []
    real_host = s.AnchorSuccessorHost
    class PrivateNativeHost(real_host):
        @contextmanager
        def lock(self):
            assert not locked[0]
            locked[0] = True
            try: yield
            finally: locked[0] = False
        def preserved(self, config):
            assert config == cfg
            return {str(p.EXECUTOR_UNIT): p.hash_bytes(read(p.EXECUTOR_UNIT, 0, 0o644))}, []
        def native_observation(self):
            return super().native_observation() if prior is not None else deepcopy(native)
        def gates(self): return deepcopy(gates)
    def factory(candidate, reviewed):
        host = PrivateNativeHost(candidate, reviewed); hosts.append(host); return host
    monkeypatch.setattr(s, "AnchorSuccessorHost", factory)
    def run(*argv, **kwargs):
        if prior is not None and argv[3] == "-c":
            return prior.observe(*argv[4:])
        assert locked[0] and argv == ("/usr/bin/python3", "-I", "-B", str(plan.target / s.ENTRY), "generation-proof")
        assert kwargs == {"timeout": 180}
        event("candidate-proof")
        return p.canonical(s.generation_proof(json.loads(read(p.ANCHOR_CONFIG, 0, 0o400))))
    monkeypatch.setattr(s.install, "run", run)
    plan = factory(args["source_sha"], args["reviewed_sha"]).inspect()
    decision, clock, ports = make_signed(case, tmp_path, plan)
    store = decision.store; shared.update(store=store, ports=ports)
    monkeypatch.setattr(worker, "admitted_maintenance_pairs", lambda: frozenset(
        (row["action_id"], row["scope_schema_id"]) for row in anchor.maintenance_catalogue(verified()[0])["actions"]))
    original_init = RootObjectiveStore.__init__
    monkeypatch.setattr(RootObjectiveStore, "__init__", lambda self, **kw:
        original_init(self, root=store.root, production=False))
    class Clock:
        @staticmethod
        def now(tz): return clock[0]
    monkeypatch.setattr(s, "datetime", Clock)
    claim, _ = store.historical_native_claim(approval_id=decision.approval_id, step_index=0,
        signed_envelope=decision.signed_envelope, authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    adapter = worker.ApprovalInfrastructureObjective(store.reviewed_offer("approval-infrastructure"), cfg)
    with pytest.raises(PermissionError, match="HANDOFF_PENDING"):
        adapter.execute(claim, reauthorize=lambda: claim)
    body = json.loads(p.ANCHOR_HANDOFF.read_bytes())
    def dispatch(): return anchor.handle_handoff(p, verified()[0])
    def selected_process():
        # The separate launcher test file verifies the actual exec boundary.
        # Here all three real host guards must agree on the newly loaded process.
        monkeypatch.setattr(anchor, "__file__", str(plan.target / s.ENTRY))
        verified()
    return SimpleNamespace(plan=plan, decision=decision, clock=clock, ports=ports, store=store,
        hosts=hosts, log=log, fault=fault, states=states, read=read, local=local, body=body,
        dispatch=dispatch, selected_process=selected_process, anchor=anchor,
        native=native, gates=gates, bootstrap_source=bootstrap_source, args=args, locked=locked)


def test_worker_handoff_requires_selected_running_process_before_original_receipt(integrated_host):
    x = integrated_host; plan = x.plan
    original = x.decision.retained(plan)[0]
    assert x.dispatch() == dict(status="anchor_successor_ready", scope_sha256=plan.digest)
    assert p.ANCHOR_CONFIG.read_bytes() == plan.after_pins
    assert p.ANCHOR_HANDOFF.exists() and x.decision.retained(plan)[1] is None
    assert x.states[p.UNITS[1]] == "active"
    assert x.log.index("write:" + plan.digest + ".intent.json") < x.log.index("stop:listener")
    assert x.log.index("write:active.json") < x.log.index("candidate-proof")
    assert x.log.index("candidate-proof") < x.log.index("write:" + plan.digest + ".ready.json")
    writes = [value for value in x.log if value.startswith("write:")]
    assert x.dispatch()["status"] == "anchor_successor_ready"
    assert [value for value in x.log if value.startswith("write:")] == writes
    assert x.decision.retained(plan)[1] is None
    x.selected_process()
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert not p.ANCHOR_HANDOFF.exists()
    assert x.store.status(approval_id=x.decision.approval_id)["state"] == "verified_complete"
    assert x.log.count("write:active.json") == 1
    assert s.BOOTSTRAP_PINS.read_bytes() == plan.bootstrap_pins
    assert {name: (s.BOOTSTRAP_ROOT / name).read_bytes() for name in x.bootstrap_source} == x.bootstrap_source
    assert x.dispatch() is None


@pytest.mark.parametrize("fault", ["stage", "pins", "proof"])
def test_interrupted_before_ready_restores_selector_and_retains_original_rollback(integrated_host, fault):
    x = integrated_host; plan = x.plan
    original = x.decision.retained(plan)[0]
    x.fault[0] = {"stage": "write:" + Path(sorted(plan.source)[0]).name,
                  "pins": "write:active.json", "proof": "candidate-proof"}[fault]
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == original["claim_id"]
    assert p.ANCHOR_CONFIG.read_bytes() == plan.before_pins
    assert not p.ANCHOR_HANDOFF.exists() and x.states[p.UNITS[1]] == "active"
    assert not (p.LEDGER / (plan.digest + ".ready.json")).exists()
    assert json.loads((p.LEDGER / (plan.digest + ".result.json")).read_bytes())["status"] == "anchor_successor_rollback_verified"
    assert plan.target.exists() and any(path.is_file() for path in plan.target.rglob("*"))
    assert x.log.count("write:" + Path(sorted(plan.source)[0]).name) == 1
    assert s.BOOTSTRAP_PINS.read_bytes() == plan.bootstrap_pins


def test_ready_response_loss_recovers_original_expired_decision_without_staging_again(integrated_host):
    x = integrated_host; plan = x.plan
    original = x.decision.retained(plan)[0]
    x.fault[0] = "write:" + plan.digest + ".ready.json"
    with pytest.raises(RuntimeError, match="lost response"):
        x.dispatch()
    assert p.ANCHOR_CONFIG.read_bytes() == plan.after_pins and p.ANCHOR_HANDOFF.exists()
    assert x.decision.retained(plan)[1] is None
    writes = [value for value in x.log if value.startswith("write:")]
    x.clock[0] += timedelta(hours=1)
    assert x.dispatch()["status"] == "anchor_successor_ready"
    assert x.states[p.UNITS[1]] == "active"
    assert [value for value in x.log if value.startswith("write:")] == writes
    x.selected_process()
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert not p.ANCHOR_HANDOFF.exists()
    assert [value for value in x.log if value.startswith("write:")] == writes + ["write:" + plan.digest + ".result.json"]


def test_expired_claim_without_attempt_closes_only_after_exact_before_proof(integrated_host):
    x = integrated_host
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified_not_started"
    assert x.log == [] and not x.plan.target.exists()
    assert p.ANCHOR_CONFIG.read_bytes() == x.plan.before_pins and not p.ANCHOR_HANDOFF.exists()
    assert list(p.LEDGER.iterdir()) == []


def replace_private(path, raw, mode):
    """Inject foreign/corrupt fixture state without the production mutation port."""
    path.chmod(0o600); path.write_bytes(raw); path.chmod(mode)


def test_intent_response_loss_is_recovered_by_original_claim_even_after_expiry(integrated_host):
    x = integrated_host; plan = x.plan
    original = x.decision.retained(plan)[0]
    x.fault[0] = "write:" + plan.digest + ".intent.json"
    with pytest.raises(RuntimeError, match="lost response"):
        x.dispatch()
    assert x.log == ["write:" + plan.digest + ".intent.json"]
    assert not plan.target.exists() and p.ANCHOR_HANDOFF.exists()
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == original["claim_id"]
    assert not plan.target.exists() and not p.ANCHOR_HANDOFF.exists()
    assert p.ANCHOR_CONFIG.read_bytes() == plan.before_pins


@pytest.mark.parametrize("drift", ["current_owner", "native", "gate", "protected_unit", "source_review"])
def test_current_authority_and_review_drift_deny_before_first_native_write(integrated_host, monkeypatch, drift):
    x = integrated_host
    if drift == "current_owner":
        x.ports["current_owner_identity"] = lambda *args: None
    elif drift == "native":
        x.native["foreign_pending_claim"] = "f" * 64
    elif drift == "gate":
        x.gates["breaker_state"] = "open"
    elif drift == "protected_unit":
        path = x.local(p.EXECUTOR_UNIT)
        replace_private(path, path.read_bytes() + b"# changed after review\n", 0o644)
    else:
        original = s.install.git
        def changed(*argv):
            value = original(*argv)
            if argv == ("show", x.args["reviewed_sha"] + ":" + s.ENTRY):
                return value + b"# different reviewed source\n"
            return value
        monkeypatch.setattr(s.install, "git", changed)
    with pytest.raises(PermissionError): x.dispatch()
    assert x.log == [] and not x.plan.target.exists() and list(p.LEDGER.iterdir()) == []
    assert p.ANCHOR_HANDOFF.exists() and x.decision.retained(x.plan)[1] is None


@pytest.mark.parametrize("legacy", ["1.0", "2.0"])
def test_legacy_independent_boundary_cannot_admit_successor(integrated_host, legacy):
    x = integrated_host
    pins = json.loads(x.plan.before_pins); pins["schema_version"] = legacy
    with pytest.raises(PermissionError): s.dispatch_successor_handoff(pins, x.body)
    assert x.log == [] and not x.plan.target.exists() and p.ANCHOR_HANDOFF.exists()


def test_signed_reference_cannot_be_replaced_in_existing_worker_handoff(integrated_host):
    x = integrated_host
    body = deepcopy(x.body); body["reference"]["claim_id"] = "f" * 64
    replace_private(p.ANCHOR_HANDOFF, p.canonical(body), 0o400)
    with pytest.raises(PermissionError, match="ORIGINAL_SIGNED_CLAIM"): x.dispatch()
    assert x.log == [] and list(p.LEDGER.iterdir()) == []
    assert x.decision.retained(x.plan)[1] is None and p.ANCHOR_HANDOFF.exists()


def test_original_signature_is_reauthenticated_before_retained_recovery(integrated_host):
    x = integrated_host; x.dispatch()
    before = list(x.log)
    path = x.store._plan(x.decision.approval_id) / "verified-decision.json"
    row = json.loads(path.read_bytes())
    row["signed_envelope"]["signature"] = "invalid-original-signature"
    replace_private(path, p.canonical(row), 0o600)
    with pytest.raises((PermissionError, ValueError)): x.dispatch()
    assert x.log == before and p.ANCHOR_HANDOFF.exists()
    assert not (p.LEDGER / (x.plan.digest + ".result.json")).exists()


@pytest.mark.parametrize("corruption", ["ready_claim", "foreign_pins", "extra_file", "source_bytes", "bootstrap_pins"])
def test_ready_generation_never_adopts_foreign_or_unpinned_recovery_state(integrated_host, corruption):
    x = integrated_host; plan = x.plan; x.dispatch()
    before = list(x.log)
    if corruption == "ready_claim":
        path = p.LEDGER / (plan.digest + ".ready.json")
        row = json.loads(path.read_bytes()); row["teams_claim"]["claim_id"] = "f" * 64
        replace_private(path, p.canonical(row), 0o400)
    elif corruption == "foreign_pins":
        value = json.loads(plan.after_pins)
        value["generation_id"] = value["source_sha"] + "-" + "f" * 24
        replace_private(p.ANCHOR_CONFIG, p.canonical(value), 0o400)
    elif corruption == "extra_file":
        path = plan.target / "tools" / "__init__.py"
        assert not path.exists(); path.write_bytes(b"raise RuntimeError('unlisted import')\n"); path.chmod(0o444)
    elif corruption == "source_bytes":
        path = plan.target / s.ENTRY
        replace_private(path, path.read_bytes() + b"# foreign code\n", 0o444)
    else:
        value = json.loads(plan.bootstrap_pins); value["source_sha"] = "4" * 40
        replace_private(s.BOOTSTRAP_PINS, p.canonical(value), 0o400)
    with pytest.raises(PermissionError): x.dispatch()
    assert x.log == before and p.ANCHOR_HANDOFF.exists()
    assert x.decision.retained(plan)[1] is None


def test_candidate_proof_does_not_replace_fixed_executor_identity(integrated_host, monkeypatch):
    x = integrated_host; x.dispatch(); x.selected_process()
    before = list(x.log)
    monkeypatch.setattr(x.anchor, "state_is_own_executor", lambda value: False)
    with pytest.raises(PermissionError, match="FIXED_EXECUTOR"): x.dispatch()
    assert x.log == before and x.decision.retained(x.plan)[1] is None
    assert p.ANCHOR_HANDOFF.exists()


@pytest.mark.parametrize("difference", ["reviewed_source", "native_before", "source_bytes", "before_pins"])
def test_generation_identity_binds_complete_review_and_before_evidence(difference):
    args = plan_args(); original = s.build_plan(**args)
    assert s.build_plan(**deepcopy(args)).target == original.target
    if difference == "reviewed_source": args["reviewed_sha"] = "4" * 40
    elif difference == "native_before": args["evidence"]["native"]["service_started_at"] = NOW.isoformat()
    elif difference == "source_bytes": args["source"][s.ENTRY] += b"# separately reviewed update\n"
    else:
        before = json.loads(args["before_pins"])
        bootstrap = json.loads(args["bootstrap_pins"])
        before["source_sha"] = bootstrap["source_sha"] = "4" * 40
        args["bootstrap_pins"] = p.canonical(bootstrap)
        before["bootstrap_sha256"] = p.hash_bytes(args["bootstrap_pins"])
        args["before_pins"] = p.canonical(before)
    replacement = s.build_plan(**args)
    assert replacement.target != original.target and replacement.digest != original.digest
    assert replacement.target.parent == s.GENERATIONS


def test_retained_source_scope_is_exact_and_not_caller_retargetable():
    from test_owner_objective_authority_enrollment import reference
    plan = s.build_plan(**plan_args()); ref = reference()
    row = s.retained_intent(plan, ref)
    assert s.restore_intent(row) == (plan, ref)
    row["scope"]["source_sha"] = "f" * 40
    with pytest.raises(PermissionError): s.restore_intent(row)


def test_existing_recovery_action_contract_cannot_be_relabelled():
    args = plan_args(); before = json.loads(args["before_pins"])
    before["admitted_actions"][0]["title"] = "Different previously admitted action"
    args["before_pins"] = p.canonical(before)
    with pytest.raises(PermissionError, match="PRESERVE_EXISTING_ACTION_CONTRACTS"):
        s.build_plan(**args)


def test_separately_reviewed_prior_source(tmp_path):
    """Run the signed recovery fixture in a clean interpreter on prior code."""
    import subprocess
    import sys
    from functools import lru_cache
    from tools import owner_objective_prior_verifier as v

    repo = Path(__file__).resolve().parents[2]

    @lru_cache(None)
    def read(ref, name):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "cat-file", "blob", ref + ":" + name], cwd=repo)

    source = v.project(read)
    for ref, path in ((v.BASE, v.WORKER), (v.HISTORY, v.INSTALL), (v.BASE, v.SUCCESSOR)):
        with pytest.raises(PermissionError, match="PRIOR_VERIFIER_SOURCE_MISMATCH"):
            v.project(lambda sha, name: read(sha, name) + (b" " if (sha, name) == (ref, path) else b""))
    for name, raw in source.items():
        compile(raw, name, "exec")
        for folder, data in (("prior", raw), ("original", read(v.BASE, name))):
            target = tmp_path / folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    # Only the frozen prior code is added to the child import path. The
    # proposed successor remains data throughout pre-ready recovery.
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    paths = [os.path.abspath(entry) for entry in env.get("PYTHONPATH", "").split(os.pathsep) if entry]
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path / "prior"), str(repo), *paths])
    subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    str(repo / "tools/tests/prior_verifier_cases.py")],
                   check=True, cwd=tmp_path, env=env, timeout=180)
