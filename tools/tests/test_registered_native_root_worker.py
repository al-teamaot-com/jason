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
from test_pmv4_teams_objective_store import native_verified
from tools import owner_objective_root_worker as worker
from tools import owner_objective_teams_delivery as teams
from tools.pmv4_teams_objective_admission import canonical
from tools.pmv4_teams_objective_store import RootObjectiveStore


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
        helper = dict(msg, action_id="UPGRADE-COORDINATED-DEPLOY-HELPER",
                      scope_schema_id="coordinated-deploy-helper-v1")
        with pytest.raises(PermissionError, match="NOT_REGISTERED"):
            worker.process(dict(helper, scope_schema_id="wrong"), config, ctx)
        assert len(calls) == 1
        worker.process(helper, config, ctx)
        assert calls[-1] == dict(calls[0], helper=True)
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
