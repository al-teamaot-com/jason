"""The existing Root worker dispatches registered exact profiles, not caller commands.

Disposable typed executor and actual signed fixture. No real service changes,
provider writes, production paths, or Teams credentials.
"""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import tempfile

import pytest

from test_pmv4_teams_objective_admission import case, NOW, registered_case
from test_pmv4_objective_controller_upgrade import controller
from test_pmv4_teams_objective_store import native_verified
from tools import owner_objective_root_worker as worker
from tools import owner_objective_teams_delivery as teams
from tools.pmv4_teams_objective_admission import canonical
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools.scoped_backport_controller_upgrade_root import maintenance_scope as native_maintenance_scope


class Handler:
    def __init__(self):
        self.effects = []
        self.receipts = {}
        self.live = True
        self.fail_after_effect = False
        self.before_authorize = lambda: None

    def preflight(self, *, step_index, after_attempt):
        return self.live

    def execute(self, claim, *, reauthorize):
        self.before_authorize()
        assert reauthorize()["claim_id"] == claim["claim_id"]
        assert claim["claim_id"] not in self.receipts
        self.effects.append(claim["claim_id"])
        self.receipts[claim["claim_id"]] = native_verified(claim)
        if self.fail_after_effect:
            raise TimeoutError("simulated native effect before transport loss")

    def readback(self, claim):
        return self.receipts[claim["claim_id"]]


@pytest.fixture
def registered_worker(case, monkeypatch):
    original, envelope, sign, profile, ports = registered_case(case,
        component="native-maintenance",
        names=("infrastructure.maintenance.apply","infrastructure.maintenance.verify"))
    handler = Handler()
    registry = worker.RegisteredNativeOperations((worker.NativeOperationBinding(profile, handler),))
    clock = [NOW]
    class Clock:
        @staticmethod
        def now(tz):
            return clock[0]
    monkeypatch.setattr(worker, "datetime", Clock)
    monkeypatch.setattr(worker, "root_read",
                        lambda *a: b'{"ready":true,"source_sha":"source"}')
    sent = []
    def send(enrollment, config, native, **kwargs):
        assert kwargs["registered_profiles"] == (profile,)
        sent.append(teams.review(enrollment, **kwargs))
        return original["provider_message_id"]
    monkeypatch.setattr(teams, "send", send)
    config = dict(activation_path="/unused", source_sha="source",
                  requester_identity_id="jason-release-manager",
                  tenant_id="tenant", owner_oid="oid",
                  owner_identity_id=ports["current_owner_identity"]("tenant","oid"))
    with tempfile.TemporaryDirectory(prefix="native-root-worker-",dir="/tmp") as temp:
        store = RootObjectiveStore(root=Path(temp),production=False)
        context = (store,registry,ports,None,canonical)
        def call(operation, **kwargs):
            if operation in ("execute","status","readback"):
                kwargs["observation_id"] = "1"*32
            return worker.process(dict(schema_version="1.0",operation=operation,
                       approval_id=original["approval_id"],**kwargs),config,context)
        def stage():
            receipt=call("stage",material=original["material"])
            call("deliver")
            envelope["interaction"]["selections"]["card_challenge"]=receipt["card_instance_challenge"]
            sign()
        yield call,stage,handler,sent,envelope,clock,ports,original


def test_registered_worker_reuses_original_decision_for_both_steps(registered_worker):
    call,stage,handler,sent,envelope,clock,_,_=registered_worker
    stage()
    call("deliver")
    assert len(sent)==1
    assert call("admit",signed_envelope=envelope)["owner_decision_recorded"]
    assert call("execute",step_index=0,signed_envelope=envelope)["status"]=="verified"
    clock[0] += timedelta(minutes=10)
    assert call("execute",step_index=1,signed_envelope=envelope)["status"]=="verified"
    assert call("status")["state"]=="verified_complete"
    assert len(handler.effects)==2 and len(sent)==1
    call("execute",step_index=0,signed_envelope=envelope)
    assert len(handler.effects)==2


def test_registered_worker_lost_result_reads_back_without_duplicate_effect(registered_worker):
    call,stage,handler,_,envelope,_,_,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    handler.fail_after_effect=True
    with pytest.raises(TimeoutError):
        call("execute",step_index=0,signed_envelope=envelope)
    with pytest.raises(PermissionError,match="INDETERMINATE"):
        call("execute",step_index=0,signed_envelope=envelope)
    assert call("readback",step_index=0,signed_envelope=envelope)["status"]=="verified"
    assert len(handler.effects)==1


def test_registered_worker_revoked_authority_inside_native_transaction_blocks_effect(registered_worker):
    call,stage,handler,_,envelope,_,ports,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    handler.before_authorize=lambda: ports.update(current_owner_identity=lambda *a:None)
    with pytest.raises(PermissionError,match="CURRENT_OWNER_INACTIVE"):
        call("execute",step_index=0,signed_envelope=envelope)
    assert not handler.effects


def test_registered_worker_changed_profile_is_denied_before_delivery(registered_worker):
    call,_,handler,sent,_,_,_,original=registered_worker
    material=deepcopy(original["material"])
    material["requests"][0]["arguments"]["scope_sha256"]="1"*64
    with pytest.raises(PermissionError,match="EXACT_MATCH"):
        call("stage",material=material)
    assert not sent and not handler.effects


def test_unverified_delivery_cannot_be_acknowledged(registered_worker):
    call,_,_,_,_,_,_,original=registered_worker
    call("stage",material=original["material"])
    with pytest.raises(PermissionError,match="DELIVERY_NOT_CONFIRMED"):
        call("delivery",provider_message_id=None)


def test_prepare_is_review_only_and_rejects_unregistered_authority(tmp_path, monkeypatch):
    from tools import pmv4_objective_controller_upgrade as maintenance
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    from tools.pmv4_teams_objective_store import plan_digest
    from tools.scoped_backport_release import digest
    import json
    monkeypatch.setattr(worker, "root_read", lambda *a: b'{"ready":true,"source_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}')
    scope = {"action": "test-controller-review", "candidate_sha": "b"*40, "rollback_sha": "c"*40}
    profile = ReviewedNativeProfile(
        "coordinated-controller", "d"*64, "Review", "Bounded", "No effects",
        ({"capability_name":"release.controller.maintenance.upgrade","capability_version":"1.0.0",
          "arguments":{"component_id":"coordinated-controller","candidate_sha":"b"*40,
                       "rollback_sha":"c"*40,"scope_sha256":digest(scope),"manifest_sha256":digest(scope)}},),
        maximum_lifetime_seconds=900)
    calls=[]
    def prepare(**kw):
        calls.append(kw)
        return scope,profile
    monkeypatch.setattr(maintenance,"prepare_reviewed_scope",prepare)
    config=dict(activation_path="/unused",source_sha="a"*40,tenant_id="tenant",owner_oid="oid",
        owner_identity_id="owner",operations=["coordinated-controller"],controller_reviewed_offers=True)
    ports=dict(registered_profiles=(),policy_digest="d"*64,
               current_owner_identity=lambda *a:"owner",allowed_components=frozenset())
    msg=dict(schema_version="1.0",operation="prepare",observation_id="1"*32,
             component_id="coordinated-controller",candidate_sha="b"*40,reviewed_sha="e"*40,rollback_sha="c"*40)
    with tempfile.TemporaryDirectory(prefix="native-review-worker-",dir="/tmp") as temp:
        store=RootObjectiveStore(root=Path(temp),production=False)
        ctx=(store,worker.RegisteredNativeOperations((),allow_empty=True),ports,None,canonical)
        with pytest.raises(PermissionError,match="NOT_REGISTERED"):
            worker.process(msg,{**config,"controller_reviewed_offers":False},ctx)
        ports["current_owner_identity"]=lambda *a:None
        with pytest.raises(PermissionError,match="NOT_REGISTERED"):
            worker.process(msg,config,ctx)
        assert not calls
        ports["current_owner_identity"]=lambda *a:"owner"
        result=worker.process(msg,config,ctx)
        assert result["profile_sha256"]==profile.sha256
        assert store.reviewed_offer("coordinated-controller")["scope"]==scope
        assert calls==[dict(installer_sha="a"*40,candidate_sha="b"*40,reviewed_sha="e"*40,
                            rollback_sha="c"*40,policy_digest="d"*64)]
        assert not list(Path(temp).glob("planapproval-*"))


def test_existing_native_claim_can_start_only_after_independent_no_intent_proof(registered_worker):
    call,stage,handler,_,envelope,_,_,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    def fail_before_intent():
        raise PermissionError("transient native admission")
    handler.before_authorize=fail_before_intent
    handler.prove_unattempted=lambda claim:claim["claim_id"] not in handler.receipts
    with pytest.raises(PermissionError,match="transient"):
        call("execute",step_index=0,signed_envelope=envelope)
    assert call("status")["state"]=="indeterminate"
    assert not handler.effects
    with pytest.raises(worker.NativeFirstAttemptNotStarted):
        call("readback",step_index=0,signed_envelope=envelope)
    handler.before_authorize=lambda:None
    assert call("execute",step_index=0,signed_envelope=envelope)["status"]=="verified"
    assert len(handler.effects)==1
    assert call("execute",step_index=0,signed_envelope=envelope)["status"]=="verified"
    assert len(handler.effects)==1


@pytest.mark.parametrize("condition",["expired","revoked","changed_decision","native_intent"])
def test_recovery_never_reuses_expired_or_changed_authority_or_started_intent(registered_worker,condition):
    call,stage,handler,_,envelope,clock,ports,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    def stop():
        raise PermissionError("transient native admission")
    handler.before_authorize=stop
    handler.prove_unattempted=lambda claim:condition!="native_intent"
    with pytest.raises(PermissionError,match="transient"):
        call("execute",step_index=0,signed_envelope=envelope)
    assert not handler.effects
    handler.before_authorize=lambda:None
    if condition=="expired":
        clock[0]+=timedelta(days=1)
    elif condition=="revoked":
        ports["current_owner_identity"]=lambda *a:None
    elif condition=="changed_decision":
        envelope=deepcopy(envelope)
        envelope["interaction"]["selections"]["card_challenge"]="0"*48
    with pytest.raises(PermissionError):
        call("execute",step_index=0,signed_envelope=envelope)
    assert not handler.effects
    if condition!="native_intent":
        with pytest.raises(PermissionError) as exc:
            call("readback",step_index=0,signed_envelope=envelope)
        assert not isinstance(exc.value,worker.NativeFirstAttemptNotStarted)
    else:
        with pytest.raises(KeyError):
            call("readback",step_index=0,signed_envelope=envelope)
    assert not handler.effects


def test_independent_no_intent_proof_is_not_current_authority(registered_worker):
    call,stage,handler,_,envelope,_,ports,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    handler.before_authorize=lambda:(_ for _ in ()).throw(PermissionError("transient"))
    with pytest.raises(PermissionError,match="transient"):
        call("execute",step_index=0,signed_envelope=envelope)
    handler.prove_unattempted=lambda _:True
    handler.before_authorize=lambda:ports.update(current_owner_identity=lambda *a:None)
    with pytest.raises(PermissionError,match="CURRENT_OWNER_INACTIVE"):
        call("execute",step_index=0,signed_envelope=envelope)
    assert not handler.effects


def test_receipt_closes_expired_preintent_without_execution(registered_worker):
    call,stage,handler,_,envelope,clock,_,_=registered_worker
    stage()
    call("admit",signed_envelope=envelope)
    handler.before_authorize=lambda:(_ for _ in ()).throw(PermissionError("transient"))
    with pytest.raises(PermissionError,match="transient"):
        call("execute",step_index=0,signed_envelope=envelope)
    handler.prove_unattempted=lambda _:True
    clock[0]+=timedelta(days=1)
    # 'receipt' remains read-only with respect to all native effects.
    receipt=call("receipt",observation_id="1"*32,step_index=0,signed_envelope=envelope)
    assert receipt["status"]=="verified_not_started"
    assert call("status")["state"]=="verified_not_started"
    assert not handler.effects
    assert call("receipt",observation_id="2"*32,step_index=0,signed_envelope=envelope)==receipt


@pytest.fixture
def completed_finance_worker(controller, case, monkeypatch, tmp_path):
    """Actual signed canonical history and native transaction in disposable stores."""
    import json
    from tools import pmv4_objective_controller_upgrade as binding
    from tools import scoped_backport_controller_upgrade_root as native
    from tools import pmv4_teams_objective_store as stores
    from tools.pmv4_teams_objective_admission import LICENSED_OWNER, TENANT
    c = controller
    original, envelope, sign, verify = case
    c.handler = binding.ControllerUpgradeObjective(c.scope, verify.ports["policy_digest"],
                                                   contract_version=binding.FINANCE_VERSION)
    monkeypatch.setattr(c.handler, "_verify_source", lambda **kw: None)
    c.profile = c.handler.profile
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **c.profile.expected_steps()[0]}]
    material["scope"]["allowed_capabilities"] = [binding.CAPABILITY]
    material["scope"]["expires_at"] = (NOW + timedelta(minutes=10)).isoformat()
    c.ports = {**verify.ports, "allowed_components": frozenset({binding.COMPONENT}),
               "registered_profiles": (c.profile,)}
    c.registry = {key: c.ports[key] for key in (
        "policy_digest", "allowed_components", "registered_profiles")}
    (tmp_path / "finance-history").mkdir(mode=0o700)
    c.store = RootObjectiveStore(root=tmp_path / "finance-history", production=False)
    c.store.retain_reviewed_offer(scope=c.scope, profile=c.profile, at=NOW)
    c.aid = original["approval_id"]
    staged = c.store.stage(approval_id=c.aid, material=material,
        at=NOW-timedelta(seconds=10), allowed_requesters=frozenset({"jason-release-manager"}),
        native_preflight=lambda _: True, **c.registry)
    c.store.record_delivery(approval_id=c.aid,
        provider_message_id=original["provider_message_id"], **c.registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    claim = c.store.claim(approval_id=c.aid, step_index=0, signed_envelope=envelope,
        at=NOW, verify_ports=c.ports, native_preflight=lambda *a: True)
    c.claim.clear()
    c.claim.update(claim)
    c.handler.execute(c.claim, reauthorize=c.reauthorize)
    c.store.complete_from_native_readback(approval_id=c.aid, step_index=0,
                                          native_readback=c.handler.readback)
    c.original_offer = c.store.reviewed_offer(binding.COMPONENT)
    c.material = material
    c.config = dict(schema_version="2.0", enabled=True,
        operations=[binding.COMPONENT], controller_reviewed_offers=True,
        controller_contract_version="1.0.0", requester_identity_id="jason-autonomy-worker",
        policy_path=str(worker.CURRENT_POLICY), authority_db=str(worker.CURRENT_AUTHORITY),
        bindings_db=str(worker.CURRENT_BINDINGS), activation_path=str(worker.CURRENT_REGISTRATION),
        source_sha="f"*40, policy_digest=verify.ports["policy_digest"],
        tenant_id=TENANT, owner_oid=LICENSED_OWNER,
        owner_identity_id=verify.ports["current_owner_identity"](TENANT, LICENSED_OWNER))
    c.clock = [NOW + timedelta(minutes=30)]
    class Clock:
        @staticmethod
        def now(tz):
            return c.clock[0]
    monkeypatch.setattr(worker, "datetime", Clock)
    monkeypatch.setattr(stores, "RootObjectiveStore", lambda: c.store)
    monkeypatch.setattr(worker, "root_read", lambda path, *a, **kw:
        canonical(worker.current_registration(c.config))
        if path == worker.CURRENT_REGISTRATION else pytest.fail("unexpected worker read"))
    monkeypatch.setattr(worker, "current_policy", lambda config, digest: {})
    monkeypatch.setattr(worker, "active_owner", lambda config, tenant, oid, **kw:
        verify.ports["current_owner_identity"](tenant, oid))
    monkeypatch.setattr(native.live, "verify_installed_policy", lambda: None)
    monkeypatch.setattr(native.live, "exact_file", lambda path, **kw: c.contents[path])
    original_git = native.git
    c.source_checks = []
    c.source_fault = [False]
    c.lineage_fault = [False]
    def source(installer, reviewed, candidate, rollback, *, historical=False):
        c.source_checks.append((installer, reviewed, candidate, rollback, historical))
        if c.source_fault[0]:
            raise PermissionError("CONTROLLER_UPGRADE_INSTALLER_BYTES_CHANGED")
        assert (installer, reviewed, candidate, rollback, historical) == (
            c.config["source_sha"], c.scope["reviewed_sha"], c.scope["candidate_sha"],
            c.scope["rollback_sha"], True)
    def git(*args):
        if args[0] == "merge-base":
            assert args == ("merge-base", "--is-ancestor",
                            c.scope["installer_sha"], c.config["source_sha"])
            if c.lineage_fault[0]:
                raise PermissionError("foreign original installer")
            return b""
        return original_git(*args)
    monkeypatch.setattr(native, "verified_teams_source", source)
    monkeypatch.setattr(native, "git", git)
    c.run = lambda **kw: worker.current_runtime(c.config, {}, c.ports["authenticator"],
        c.ports["allowed_machine_identities"], **kw)
    c.history = lambda: {str(path): path.read_bytes()
        for root in (c.store.root, c.ledger) for path in root.rglob("*.json")}
    return c


@pytest.mark.parametrize("controller", ["finance_v2"], indirect=True)
def test_completed_finance_history_allows_fresh_itglue_prepare_without_v2_binding(
        completed_finance_worker, monkeypatch):
    from tools import pmv4_objective_controller_upgrade as binding
    from tools import scoped_backport_controller_upgrade_root as native
    from test_scoped_backport_controller_upgrade import make_activation_scope
    c = completed_finance_worker
    before = c.history()
    context = c.run()
    assert context[1].bindings == ()
    assert context[2]["registered_profiles"] == ()
    assert c.source_checks == [(c.config["source_sha"], c.scope["reviewed_sha"],
        c.scope["candidate_sha"], c.scope["rollback_sha"], True)]
    assert c.store.reviewed_offer(binding.COMPONENT) == c.original_offer
    assert c.history() == before
    with pytest.raises(PermissionError, match="CURRENT_PROFILE_UNAVAILABLE"):
        worker.process(dict(schema_version="1.0", operation="review",
            observation_id="1"*32, component_id=binding.COMPONENT), c.config, context)
    fresh_material = deepcopy(c.material)
    fresh_material["scope"].update(plan_id="plan-planapproval-"+"9"*32,
        expires_at=(c.clock[0] + timedelta(minutes=10)).isoformat())
    fresh_material["requests"][0]["principal_id"] = c.config["requester_identity_id"]
    with pytest.raises(PermissionError):
        worker.process(dict(schema_version="1.0", operation="stage",
            approval_id="planapproval-"+"9"*32, material=fresh_material), c.config, context)
    assert c.history() == before

    # Use the actual current worker prepare path, typed IT Glue constructor,
    # source admission call and canonical offer replacement. Only native I/O
    # ports are disposable; no new claim, vote or native effect is produced.
    monkeypatch.setattr(native, "maintenance_scope", native_maintenance_scope)
    extension = make_activation_scope(monkeypatch, transition="finance")
    prepared = native.maintenance_scope(extension.plan, c.config["source_sha"],
                                         "d"*40, extension.manifest)
    profile = binding.profile_for(prepared, c.config["policy_digest"])
    source_calls = []
    def admitted(installer, reviewed, candidate, rollback, **kw):
        source_calls.append((installer, reviewed, candidate, rollback, kw))
        assert (installer, reviewed, candidate, rollback) == (
            c.config["source_sha"], "d"*40, "a"*40, "b"*40)
    monkeypatch.setattr(native, "verified_teams_source", admitted)
    monkeypatch.setattr(native, "terminal_offer", lambda: (c.host, extension.manifest))
    monkeypatch.setattr(native, "make_plan", lambda *args: extension.plan)
    monkeypatch.setattr(binding.ControllerUpgradeObjective, "_verify_source",
        lambda self, **kw: admitted(self._scope["installer_sha"],
            self._scope["reviewed_sha"], self._scope["candidate_sha"],
            self._scope["rollback_sha"], **kw))
    result = worker.process(dict(schema_version="1.0", operation="prepare",
        observation_id="2"*32, component_id=binding.COMPONENT, candidate_sha="a"*40,
        reviewed_sha="d"*40, rollback_sha="b"*40), c.config, context)
    assert result["profile_sha256"] == profile.sha256
    assert source_calls
    assert c.store.reviewed_offer(binding.COMPONENT)["profile_sha256"] == profile.sha256
    after = c.history()
    pointer = str(c.store.root / "review-coordinated-controller.json")
    assert all(after[path] == raw for path, raw in before.items() if path != pointer)
    assert len(list(c.store.root.glob("planapproval-*"))) == 1
    assert len(c.writes) == 2 and c.votes == ["original"]
    fresh = c.run()
    assert [item.profile.sha256 for item in fresh[1].bindings] == [profile.sha256]
    assert fresh[1].bindings[0].profile.steps[0]["capability_version"] == "1.0.0"


@pytest.mark.parametrize("controller", ["finance_v2"], indirect=True)
@pytest.mark.parametrize("changed", [
    "unresolved", "missing_claim", "missing_native_intent", "missing_native_result",
    "wrong_native_result", "foreign_native_claim", "foreign_native_scope",
    "changed_signature", "wrong_contract", "changed_outcome", "revoked",
    "host_drift", "policy_drift", "before_image", "source", "lineage",
    "foreign_gateway", "active_card",
])
def test_finance_review_retirement_requires_original_complete_exact_evidence(
        completed_finance_worker, changed):
    import json
    from tools import scoped_backport_controller_upgrade_root as native
    c = completed_finance_worker
    directory = c.store.root / c.aid
    intent, result = native.attempt_paths(c.profile.steps[0]["arguments"]["scope_sha256"])
    def edit(path, change):
        row = json.loads(path.read_text())
        change(row)
        path.write_bytes(canonical(row))
    if changed == "unresolved":
        (directory / "outcome-0.json").unlink()
    elif changed == "missing_claim":
        (directory / "claim-0.json").unlink()
    elif changed == "missing_native_intent":
        intent.unlink()
    elif changed == "missing_native_result":
        result.unlink()
    elif changed == "wrong_native_result":
        edit(result, lambda row: row.update(status="controller_interrupted_rollback_verified"))
    elif changed == "foreign_native_claim":
        edit(intent, lambda row: row["teams_claim"].update(claim_id="8"*64))
    elif changed == "foreign_native_scope":
        edit(intent, lambda row: row["scope"].update(installer_sha="8"*40))
    elif changed == "changed_signature":
        edit(directory / "verified-decision.json",
             lambda row: row["signed_envelope"].update(signature="invalid"))
    elif changed == "wrong_contract":
        edit(directory / "claim-0.json",
             lambda row: row["step_material"].update(capability_version="1.0.0"))
    elif changed == "changed_outcome":
        edit(directory / "outcome-0.json", lambda row: row.update(candidate_sha="8"*40))
    elif changed == "revoked":
        (directory / "revoked.json").write_bytes(b"{}")
        (directory / "revoked.json").chmod(0o600)
    elif changed in ("host_drift", "policy_drift"):
        item = c.plan.files[0 if changed == "host_drift" else 1]
        c.contents[item.path] = item.before
    elif changed == "before_image":
        edit(intent, lambda row: row.update(before_images=[]))
    elif changed == "source":
        c.source_fault[0] = True
    elif changed == "lineage":
        c.lineage_fault[0] = True
    elif changed == "foreign_gateway":
        c.ports["allowed_machine_identities"] = frozenset({"foreign"})
    elif changed == "active_card":
        c.clock[0] = NOW + timedelta(minutes=1)
        material = deepcopy(c.material)
        material["scope"]["plan_id"] = "plan-planapproval-"+"9"*32
        c.store.stage(approval_id="planapproval-"+"9"*32, material=material,
            at=NOW, allowed_requesters=frozenset({"jason-release-manager"}),
            native_preflight=lambda _: True, **c.registry)
    before = c.history()
    with pytest.raises((PermissionError, FileNotFoundError)):
        c.run()
    assert c.history() == before
    assert len(c.writes) == 2


@pytest.mark.parametrize("controller", ["finance_v2"], indirect=True)
def test_unchanged_finance_selection_preserves_original_v2_runtime_binding(
        completed_finance_worker):
    from tools import pmv4_objective_controller_upgrade as binding
    c = completed_finance_worker
    c.config.update(controller_contract_version=binding.FINANCE_VERSION,
        controller_contract_action=binding.FINANCE_ACTION,
        controller_contract_scope_schema=binding.FINANCE_SCOPE_SCHEMA)
    before = c.history()
    context = c.run()
    assert [item.profile.sha256 for item in context[1].bindings] == [c.profile.sha256]
    assert context[1].bindings[0].handler._contract_version == binding.FINANCE_VERSION
    assert c.source_checks == []
    assert c.history() == before
