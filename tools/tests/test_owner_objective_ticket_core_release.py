"""Original signed Owner plan, existing queue, exact scope and crash recovery."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_authority_enrollment import plan_args as authority_args
from tools import owner_objective_ticket_core_release as t
from tools import owner_objective_anchor_successor as successor
from tools import owner_objective_maintenance_anchor as anchor
from tools import owner_objective_current_install_plan as p
from tools.pmv4_teams_objective_store import RootObjectiveStore
from test_owner_objective_journal_admission import before_material


def plan_args():
    prior = authority_args()
    config = json.loads(prior["observed"][p.CONFIG])
    config["production_release_contract_version"] = "2.0.0"
    registry = "/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3"
    return dict(source_sha="1" * 40, reviewed_sha="2" * 40, rollback_sha="3" * 40,
        owner_policy=prior["owner_policy"], native_config=p.canonical(config),
        evidence=dict(original_id="4" * 64, original_image="sha256:" + "5" * 64,
            candidate_image="sha256:" + "6" * 64, original_config_sha256="7" * 64,
            candidate_config_sha256="8" * 64,
            environment_delta={t.POLICY_ENV: str(t.POLICY), t.REGISTRY_ENV: registry},
            canonical_files={path: dict(device=7, inode=i + 100, uid=1000, gid=1000)
                for i, path in enumerate((str(t.WORK_DB), str(t.PROMOTION_DB), registry))},
            protected_peers={name: dict(container_id=str(i+1)*64, image_id="sha256:"+str(i+1)*64,
                config_sha256="9"*64, running=name != "jason-pmv4-shadow-gateway") for i, name in enumerate(t.PEERS)},
            freeze_sha256="a" * 64,
            policy_state=t.policy_state(p.canonical(dict(schema_version="1.0", organization_id="aot", entries=[]))),
            staged_image_offer_sha256="b" * 64, registry_path=registry,
            admin_store_parity={name: dict(registry_path=registry, promotion_db=str(t.PROMOTION_DB))
                               for name in ("runtime", "mcp")}, owner_lock_inode=500,
             journal_admission=before_material()))


def pins():
    source = Path(anchor.__file__).read_bytes()
    actions, files = successor.source_declarations(source)
    return dict(schema_version="3.0", source_sha="d" * 40, generation_id="bootstrap",
        bootstrap_sha256="c" * 64, files_sha256={name: "e" * 64 for name in set(files) | set(t.journal.SOURCE_FILES)},
        admitted_actions=list(actions))


def make_signed(case, tmp_path, plan_arguments=None):
    plan = t.build_plan(**(plan_arguments or plan_args()))
    prof = t.profile(plan)
    original, envelope, sign, verifier = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **prof.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest, allowed_capabilities=[t.CONTRACT[0]],
                              expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = {**verifier.ports, "policy_digest": prof.policy_digest,
             "allowed_components": frozenset({t.COMPONENT}), "registered_profiles": (prof,)}
    registry = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(), profile=prof, at=NOW-timedelta(seconds=20))
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope,
                at=NOW, verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = t.SignedTicketCoreReleaseDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return plan, decision, clock, ports


@pytest.fixture
def signed(case, tmp_path):
    return make_signed(case, tmp_path)


class PrivateHost:
    """Disposable host ports; the signature/plan/claim store remains the real implementation."""
    def __init__(self, root, plan):
        self.root, self.plan = root, plan
        self.effects = []
        self.state = "original"
        self.result = None
        self.broken_readback = False
        self.locked = False

    def boundary_pins(self):
        return pins()

    @contextmanager
    def lock(self):
        assert not self.locked
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def inspect_for_teams(self, plan, ref):
        assert self.locked and self.state == "original"
        return self.plan

    def retain_intent(self, row):
        assert self.locked
        self.row = deepcopy(row)
        (self.root / "intent.json").write_bytes(p.canonical(row))
        self.effects.append("intent")

    def deploy(self, plan, ref):
        assert self.locked and t.restore_intent(self.row) == (plan, ref)
        self.effects.append("replace")
        self.state = "candidate"

    def verify_candidate(self, plan, ref):
        assert self.locked
        if self.state != "candidate" or self.broken_readback:
            raise PermissionError("actual child proof unavailable")
        self.effects.append("actual_child_readback")

    def restore_original(self, plan, ref):
        assert self.locked
        self.effects.append("restore_original")
        self.state = "original"

    def verify_original(self, plan, ref):
        assert self.locked and self.state == "original"
        self.effects.append("original_owner_readback")

    def record_result(self, plan, ref, status):
        assert self.result in (None, status)
        self.result = status
        self.effects.append("result")

    def terminal_result(self, plan, ref):
        return self.result

    def native_readback(self, plan, ref):
        assert self.result == "ticket_core_release_verified"
        return t.a.native_receipt(plan, ref)


def test_exact_production_contract_and_visible_freeze_scope():
    plan = t.build_plan(**plan_args())
    prof = t.profile(plan)
    step = prof.expected_steps()[0]
    assert (step["capability_name"], step["capability_version"]) == t.CONTRACT
    assert prof.component_id == "coordinated-release"
    assert "exception" in prof.impact and "global freeze stays active" in prof.impact
    assert t.CONTAINER in prof.impact and str(t.PUBLIC) in prof.impact
    assert "Pause ALL new governed requests" in prof.impact and "300s each" in prof.impact
    assert "Rollback pauses/drains again" in prof.impact and len(prof.impact) <= 800
    assert plan.scope()["journal_admission_effect"]["exact_before"] == plan.evidence["journal_admission"]
    assert plan.scope()["changes_authority"] is False
    assert plan.scope()["changes_policy_contents"] is False
    assert t.admission(pins())["capability_name"] == "release.production.native.promote"
    assert all(row["action_id"] != t.ACTION for row in successor.catalogue(pins())["actions"])


@pytest.mark.parametrize("damage", ["v1", "v2_maintenance", "wrong_component", "wrong_contract", "wrong_version",
                                   "no_handler", "no_independent_guard", "no_action"])
def test_old_or_unrelated_independent_admission_cannot_release_ticket_core(damage):
    value = pins()
    row = next(row for row in value["admitted_actions"] if row["action_id"] == t.ACTION)
    if damage == "v1": value["schema_version"] = "1.0"
    elif damage == "v2_maintenance": value["schema_version"] = "2.0"
    elif damage == "wrong_component": row["component_id"] = "approval-infrastructure"
    elif damage == "wrong_contract": row["capability_name"] = "release.approval.maintenance.refresh"
    elif damage == "wrong_version": row["capability_version"] = "1.0.0"
    elif damage == "no_handler": del value["files_sha256"][t.IMPLEMENTATION]
    elif damage == "no_independent_guard": del value["files_sha256"]["tools/pmv4_host_release_guard.py"]
    else: value["admitted_actions"].remove(row)
    with pytest.raises(PermissionError):
        t.admission(value)


@pytest.mark.parametrize("damage", ["no_registration", "same_source", "same_image", "broad_registry",
    "mcp_store", "runtime_store", "new_work_db", "database_owner", "added_env", "missing_peer", "missing_freeze"])
def test_scope_expansion_and_unaligned_admin_stores_deny_before_card(damage):
    args = plan_args()
    e = args["evidence"]
    if damage == "no_registration":
        cfg = json.loads(args["native_config"]); cfg.pop("production_release_contract_version")
        args["native_config"] = p.canonical(cfg)
    elif damage == "same_source": args["rollback_sha"] = args["source_sha"]
    elif damage == "same_image": e["candidate_image"] = e["original_image"]
    elif damage == "broad_registry": e["registry_path"] = "/var/lib/jason/openclaw/json-playbooks.sqlite3"
    elif damage == "mcp_store": e["admin_store_parity"]["mcp"]["promotion_db"] = "/other.sqlite3"
    elif damage == "runtime_store": e["admin_store_parity"]["runtime"]["registry_path"] = "/other.sqlite3"
    elif damage == "new_work_db": e["canonical_files"]["/other.sqlite3"] = e["canonical_files"].pop(str(t.WORK_DB))
    elif damage == "database_owner": e["canonical_files"][str(t.WORK_DB)]["uid"] = 0
    elif damage == "added_env": e["environment_delta"]["JASON_PROVIDER_WRITES_ALLOWED"] = "true"
    elif damage == "missing_peer": del e["protected_peers"]["openbao"]
    else: e["freeze_sha256"] = ""
    with pytest.raises((PermissionError, KeyError)):
        t.build_plan(**args)


def test_policy_release_does_not_enable_a_selected_json_action():
    value = dict(schema_version="1.0", organization_id="aot", entries=[{
        "playbook_id": "private_fixture", "version": "1.0.0", "fingerprint": "a"*64,
        "client_id": "7", "target_id": "70", "allowed_read_capabilities": ["service.ticket.search"],
        "enabled": True, "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true"}}])
    with pytest.raises(PermissionError, match="DISABLED"):
        t.policy_state(p.canonical(value))


def test_original_signed_owner_claim_completes_after_actual_child_readback(signed, tmp_path):
    plan, decision, _, _ = signed
    host = PrivateHost(tmp_path, plan)
    result = t.transact(plan, host=host, decision=decision)
    assert result["status"] == "verified"
    assert host.effects.index("intent") < host.effects.index("replace") < host.effects.index("actual_child_readback") < host.effects.index("result")
    with pytest.raises(PermissionError):
        t.transact(plan, host=host, decision=decision)
    assert host.effects.count("replace") == 1


def test_missing_actual_child_proof_restores_original_under_same_claim(signed, tmp_path):
    plan, decision, _, _ = signed
    host = PrivateHost(tmp_path, plan)
    host.broken_readback = True
    with pytest.raises(PermissionError):
        t.transact(plan, host=host, decision=decision)
    assert host.state == "original" and host.result == "ticket_core_rollback_verified"
    assert host.effects.count("replace") == 1
    assert "original_owner_readback" in host.effects


@pytest.mark.parametrize("crash_boundary", ["intent", "replacement", "result"])
def test_crash_recovery_after_expiry_never_repeats_container_replacement(signed, tmp_path, crash_boundary):
    plan, decision, clock, _ = signed
    host = PrivateHost(tmp_path, plan)
    with host.lock():
        ref = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host.retain_intent(t.retained_intent(plan, ref))
        if crash_boundary != "intent":
            host.deploy(plan, ref)
        if crash_boundary == "result":
            host.verify_candidate(plan, ref)
            host.record_result(plan, ref, "ticket_core_release_verified")
    clock[0] += timedelta(hours=1)
    effects = host.effects.count("replace")
    result = t.recover(json.loads((tmp_path / "intent.json").read_bytes()), host=host, decision=decision)
    assert host.effects.count("replace") == effects
    assert result["status"] == ("ticket_core_rollback_verified" if crash_boundary == "intent" else "verified")


def test_owner_revocation_or_expiry_before_native_effect_cannot_create_intent(signed, tmp_path):
    plan, decision, clock, ports = signed
    host = PrivateHost(tmp_path, plan)
    old = ports["current_owner_identity"]
    ports["current_owner_identity"] = lambda *args: None
    with pytest.raises(PermissionError): t.transact(plan, host=host, decision=decision)
    ports["current_owner_identity"] = old
    clock[0] += timedelta(hours=1)
    with pytest.raises(PermissionError): t.transact(plan, host=host, decision=decision)
    assert host.effects == []


@pytest.mark.parametrize("field", ["scope", "owner_policy", "native_config", "teams_claim"])
def test_retained_recovery_damage_cannot_select_another_effect(signed, tmp_path, field):
    plan, decision, _, _ = signed
    ref, _ = decision.retained(plan)
    row = t.retained_intent(plan, ref)
    if field == "scope": row[field]["target"] = "jason-runtime"
    elif field == "teams_claim": row[field]["claim_id"] = "f" * 64
    else: row[field] = "{}"
    host = PrivateHost(tmp_path, plan)
    with pytest.raises((PermissionError, KeyError, ValueError)):
        t.recover(row, host=host, decision=decision)
    assert host.effects == []


def test_existing_root_prepare_retains_exact_typed_production_offer(tmp_path, monkeypatch):
    from tools import owner_objective_root_worker as worker
    plan = t.build_plan(**plan_args())
    prof = t.profile(plan)
    cfg = json.loads(plan.native_config)
    cfg["source_sha"] = "9" * 40
    root = tmp_path / "prepare"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    actions = worker.RegisteredNativeOperations((), allow_empty=True)
    ports = dict(registered_profiles=actions.profiles, policy_digest=prof.policy_digest,
                 current_owner_identity=lambda *args: p.OWNER)
    monkeypatch.setattr(worker, "root_read", lambda path: p.canonical(dict(ready=True, source_sha=cfg["source_sha"])))
    calls = []
    def call(operation, *args, **kwargs):
        calls.append((operation, args))
        if operation == "production-admission":
            return t.admission(pins())
        assert operation == "review-production"
        assert args == (plan.source_sha, plan.reviewed_sha, plan.rollback_sha)
        return dict(scope=plan.scope(), profile=prof.material(), profile_sha256=prof.sha256)
    monkeypatch.setattr(worker, "anchor_call", call)
    message = dict(schema_version="1.0", operation="prepare", observation_id="0"*32,
        component_id=t.COMPONENT, candidate_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha,
        rollback_sha=plan.rollback_sha, action_id=t.ACTION, scope_schema_id=t.SCHEMA)
    result = worker.process(message, cfg, (store, actions, ports, {}, p.canonical))
    assert result["expected_steps"] == list(prof.expected_steps())
    assert store.reviewed_offer(t.COMPONENT)["scope"] == plan.scope()
    assert [name for name, _ in calls] == ["review-production", "production-admission"]
    # Preparing an offer does not create a signed claim or container effect.
    assert not list(root.glob("planapproval-*"))
    cfg["production_release_contract_version"] = "1.0.0"
    with pytest.raises(PermissionError):
        worker.process(message, cfg, (store, actions, ports, {}, p.canonical))


def test_root_production_registration_requires_exact_independent_admission(monkeypatch):
    from tools import owner_objective_root_worker as worker
    cfg = json.loads(t.build_plan(**plan_args()).native_config)
    def accepted(operation, *args):
        if operation == "production-admission":
            return t.admission(pins())
        assert operation == "authority-admission"
        return dict(action_id="ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", scope_schema_id="authority-enrollment-v1",
                    capability_name="release.approval.maintenance.refresh", capability_version="2.0.0")
    monkeypatch.setattr(worker, "anchor_call", accepted)
    assert list(t.CONTRACT) in worker.current_registration(cfg)["contracts"]
    monkeypatch.setattr(worker, "anchor_call", lambda *args: {})
    with pytest.raises(PermissionError):
        worker.current_registration(cfg)


def test_retired_core_signed_plan_and_recovery_preserve_original_identity(case, tmp_path):
    args = plan_args()
    prior = t.build_plan(**args)
    from tools import owner_objective_json_registry_alignment as alignment
    args["source_sha"] = args["reviewed_sha"]
    args["rollback_sha"] = alignment.LEGACY_REPAIRED_TICKET_SOURCE
    args["evidence"].pop("freeze_sha256")
    args["evidence"]["release_policy_sha256"] = "a"*64
    plan, decision, _, _ = make_signed(case, tmp_path, args)
    assert prior.digest != plan.digest
    assert prior.scope()["global_freeze"] == "preserved-active-exact-owner-scope-exception"
    assert plan.scope()["global_freeze"] == "retired-normal-release-policy-preserved"
    assert "normal release policy" in t.profile(plan).impact
    host = PrivateHost(tmp_path, plan)
    host.broken_readback = True
    with pytest.raises(PermissionError):
        t.transact(plan, host=host, decision=decision)
    assert host.result == "ticket_core_rollback_verified" and host.state == "original"
    assert t.restore_intent(host.row)[0] == plan


@pytest.mark.parametrize("damage", ["missing", "both", "invalid"])
def test_retired_policy_plan_requires_exact_one_valid_boundary(damage):
    args = plan_args()
    args["evidence"]["release_policy_sha256"] = "a"*64
    if damage != "both":
        args["evidence"].pop("freeze_sha256")
    if damage == "missing":
        args["evidence"].pop("release_policy_sha256")
    if damage == "invalid":
        args["evidence"]["release_policy_sha256"] = "x"
    with pytest.raises(PermissionError):
        t.build_plan(**args)


def private_retired_boundary(monkeypatch, directory, digest="d"*64):
    from implementation.kernel import signed_owner_release_v2 as policy
    from tools import scoped_backport_coordinated_host as coordinated
    from tools import scoped_backport_native_host as native
    freeze = directory/"production-deployment-freeze"
    state = {"digest": digest, "frozen": False, "legacy_marker": freeze}
    monkeypatch.setattr(native, "FREEZE", freeze)
    monkeypatch.setattr(policy, "read_retired_release_policy", lambda: state["digest"])
    monkeypatch.setattr(coordinated, "read_retired_release_policy", lambda: state["digest"])
    monkeypatch.setattr(policy, "read_normal_deployment_freeze", lambda: state["frozen"])
    return state


def test_retired_policy_boundary_checks_native_freeze_and_mismatch(monkeypatch, tmp_path):
    from types import SimpleNamespace
    state = private_retired_boundary(monkeypatch, tmp_path, digest="a"*64)
    host = SimpleNamespace(_freeze=lambda: pytest.fail("retired path may never invoke active freeze"))
    evidence = {"release_policy_sha256": "a"*64}
    assert t.observe_release_boundary(host) == evidence
    assert not t.verify_release_boundary(host, {"release_policy_sha256": "b"*64})
    assert not t.verify_release_boundary(host, {"freeze_sha256": "a"*64})
    state["legacy_marker"].write_bytes(b"fixture")
    with pytest.raises(PermissionError, match="RETIREMENT_MODE_CONFLICT"):
        t.observe_release_boundary(host)
    with pytest.raises(PermissionError, match="RETIREMENT_MODE_CONFLICT"):
        t.verify_release_boundary(host, evidence)
    state["legacy_marker"].unlink()
    state["frozen"] = True
    with pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
        t.observe_release_boundary(host)
    with pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
        t.verify_release_boundary(host, evidence, forward=True)
    assert t.verify_release_boundary(host, evidence)
    state["digest"] = "b"*64
    assert not t.verify_release_boundary(host, evidence)


@pytest.mark.parametrize("damage", [None, "rollback", "protected_feature", "review_tree", "installed_source"])
def test_policy_consumer_binds_repaired_projection_and_protected_integrated_features(damage):
    from hashlib import sha256
    import subprocess
    from tools import owner_objective_json_registry_alignment as alignment
    root = Path(__file__).resolve().parents[2]
    review_path = alignment.LEGACY_REPAIRED_TICKET_REVIEW + ":" + alignment.LEGACY_REPAIRED_TICKET_REVIEW_PATH
    raw_review = subprocess.check_output(["git", "-C", str(root), "show", review_path])
    source = subprocess.check_output(["git", "-C", str(root), "show",
        alignment.LEGACY_TICKET_SOURCE + ":" + alignment.LEGACY_TICKET_MODULE])
    review = json.loads(raw_review)
    assert sha256(raw_review).hexdigest() == alignment.LEGACY_REPAIRED_TICKET_REVIEW_SHA256
    candidate = "b2d01815228535911069f39a08b63141afa9339e"
    reviewed = candidate
    revision = alignment.LEGACY_REPAIRED_TICKET_SOURCE
    original = {"Id": "1"*64, "Config": {"Env": ["JASON_SOURCE_REVISION="+(
        "f"*40 if damage == "rollback" else revision)]}}
    checked, files = [], []
    # Actual immutable source bytes above; ancestry fixture models remotely
    # verified GitHub comparisons unavailable in the shallow local clone.
    def git(*args):
        checked.append(args)
        if args[0] == "merge-base":
            if damage == "protected_feature" and args[2] == review["reviewed_projection"]["bounded_feature_sha"]:
                raise subprocess.CalledProcessError(1, ["git", *args])
            return b""
        if args == ("show", review_path):
            return raw_review
        if args == ("show", revision + ":" + alignment.LEGACY_TICKET_MODULE):
            return source
        if args[0] == "rev-parse":
            # Deliberately fail the repeated tree equality port for tamper.
            return b"changed" if damage == "review_tree" and checked.count(args) > 1 else b"same tree"
        raise AssertionError(args)
    def read_hash(cid, path):
        assert cid == original["Id"]
        files.append(path)
        return "e"*64 if damage == "installed_source" else review["reviewed_files"][path]["after_sha256"]
    if damage:
        with pytest.raises((PermissionError, subprocess.CalledProcessError)):
            t._verify_repaired_core_policy_source(git, original, candidate, reviewed, read_hash)
    else:
        t._verify_repaired_core_policy_source(git, original, candidate, reviewed, read_hash)
        assert len(files) == 2
        for key in ("reviewed_feature_sha", "bounded_feature_sha"):
            assert ("merge-base", "--is-ancestor", review["reviewed_projection"][key], reviewed) in checked


@pytest.mark.parametrize("damage", [None, "wrong_policy", "wrong_source", "wrong_image"])
def test_retired_policy_consumer_requires_exact_root_staged_candidate(monkeypatch, damage):
    from tools import scoped_backport_coordinated_host as staged
    candidate = "1"*40
    image = "sha256:"+"2"*64
    manifest = dict(schema_version="3.0", release_policy_sha256="a"*64,
        targets=[dict(name="jason-runtime", projection="runtime", candidate_image=image)],
        projections={"runtime": {"candidate_sha": candidate}})
    if damage == "wrong_policy":
        manifest["release_policy_sha256"] = "b"*64
    elif damage == "wrong_source":
        manifest["projections"]["runtime"]["candidate_sha"] = "b"*40
    monkeypatch.setattr(staged, "active_staged_offer", lambda: {"manifest": manifest})
    host = object.__new__(t.TicketCoreReleaseHost)
    host.candidate = host.reviewed = candidate
    host._docker = lambda *args, **kw: json.dumps([dict(
        Id="sha256:"+"3"*64 if damage == "wrong_image" else image,
        Config={"Labels":{"org.opencontainers.image.revision":candidate}})]).encode()
    if damage:
        with pytest.raises(PermissionError):
            host._candidate({"release_policy_sha256":"a"*64})
    else:
        assert host._candidate({"release_policy_sha256":"a"*64})[0] == image


def test_retired_review_exact_protected_candidate_uses_policy_consumer_not_repair(monkeypatch):
    from types import SimpleNamespace
    from implementation.kernel import signed_owner_release_v2 as policy
    monkeypatch.setattr(policy, "read_retired_release_policy", lambda: "a"*64)
    args = plan_args()
    from tools import owner_objective_json_registry_alignment as alignment
    args["source_sha"] = args["reviewed_sha"]
    args["rollback_sha"] = alignment.LEGACY_REPAIRED_TICKET_SOURCE
    args["evidence"]["release_policy_sha256"] = args["evidence"].pop("freeze_sha256")
    plan = t.build_plan(**args)
    monkeypatch.setattr(t, "TicketCoreReleaseHost", lambda *_: SimpleNamespace(inspect=lambda: plan))
    monkeypatch.setattr(t, "repair_review_release", lambda *args: pytest.fail("wrong native domain"))
    result = t.review_release(plan.source_sha, plan.reviewed_sha, plan.rollback_sha)
    assert result["scope"] == plan.scope() and "release_kind" not in result["scope"]


@pytest.mark.parametrize("damage", ["distinct_review", "unreviewed_rollback"])
def test_retired_core_plan_cannot_change_provenance(damage):
    from tools import owner_objective_json_registry_alignment as alignment
    args = plan_args()
    args["source_sha"] = args["reviewed_sha"]
    args["rollback_sha"] = alignment.LEGACY_REPAIRED_TICKET_SOURCE
    args["evidence"]["release_policy_sha256"] = args["evidence"].pop("freeze_sha256")
    if damage == "distinct_review":
        args["reviewed_sha"] = "a"*40
    else:
        args["rollback_sha"] = "b"*40
    with pytest.raises(PermissionError, match="EXACT_NORMAL_POLICY_CONSUMER_SOURCE"):
        t.build_plan(**args)


@pytest.mark.parametrize("damage", [None, "missing", "wrong_client", "count", "digest", "duplicate"])
def test_exact_disabled_policy_core_holds_are_read_back(damage):
    policy = dict(schema_version="1.0", organization_id="aot", entries=[dict(playbook_id="fixture",
        version="1.0.0", fingerprint="a"*64, client_id="10", target_id="99",
        allowed_read_capabilities=["service.ticket.search"], enabled=False,
        selector_context={"target_type":"ticket", "legacy_ticket_hold":"true"})])
    holds = [[99,10],[101,12]]
    if damage == "missing":
        holds = [[101,12]]
    elif damage == "wrong_client":
        holds[0][1] = 11
    elif damage == "duplicate":
        holds.insert(1,[99,10])
    proof = dict(ticket_holds=holds, held_ticket_count=len(holds), ticket_holds_sha256=t._hash(holds))
    if damage == "count":
        proof["held_ticket_count"] += 1
    if damage == "digest":
        proof["ticket_holds_sha256"] = "f"*64
    if damage:
        with pytest.raises(PermissionError, match="ACTUAL_POLICY_CONSUMER_HOLDS"):
            t.verify_policy_consumer_holds(p.canonical(policy), proof)
    else:
        t.verify_policy_consumer_holds(p.canonical(policy), proof)


def test_retired_core_new_preflight_denies_emergency_freeze(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from tools import owner_objective_json_registry_alignment as alignment
    state = private_retired_boundary(monkeypatch, tmp_path)
    args = plan_args()
    args["source_sha"] = args["reviewed_sha"]
    args["rollback_sha"] = alignment.LEGACY_REPAIRED_TICKET_SOURCE
    args["evidence"].pop("freeze_sha256")
    args["evidence"]["release_policy_sha256"] = state["digest"]
    plan = t.build_plan(**args)
    evidence = plan.evidence
    fake = SimpleNamespace(boundary_pins=lambda: pins(),
        _container=lambda: {"Id":evidence["original_id"], "Image":evidence["original_image"]},
        rollback_name=lambda plan: "exact-rollback",
        _optional_container=lambda name: None,
        _files=lambda path: evidence["canonical_files"],
        _peers=lambda: evidence["protected_peers"])
    monkeypatch.setattr(t, "TicketCoreReleaseHost", lambda *_: fake)
    monkeypatch.setattr(t, "config_fingerprint", lambda _: evidence["original_config_sha256"])
    monkeypatch.setattr(p, "LEDGER", tmp_path)
    monkeypatch.setattr(p, "ANCHOR_HANDOFF", tmp_path/"handoff")
    private = {p.OWNER_POLICY: plan.owner_policy, p.CONFIG: plan.native_config,
        t.POLICY: p.canonical(dict(schema_version="1.0", organization_id="aot", entries=[]))}
    monkeypatch.setattr(t.install, "read", lambda path, *a, **kw: private[path])
    assert t.exact_before_scope(plan.scope()) is True
    state["frozen"] = True
    with pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
        t.exact_before_scope(plan.scope())
