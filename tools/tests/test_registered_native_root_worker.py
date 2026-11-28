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
