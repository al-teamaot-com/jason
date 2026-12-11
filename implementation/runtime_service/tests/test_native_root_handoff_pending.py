"""Root handoff quiescence on the existing Runtime release baseline."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from jason_runtime.owner_objective_capabilities import NativeIndependentHandoffPending
from jason_runtime.universal_plan_continuation import UniversalPlanContinuationMaintenance
from orchestrator.service import ProviderOutcomeIndeterminate


class Requests:
    def __init__(self, at, reason):
        self.at = at
        self.reason = reason

    def candidate_ids(self, *, limit, include_indeterminate=False):
        assert limit == 32
        return ['plan-unchanged'] if include_indeterminate else []

    def progress(self, approval_id):
        assert approval_id == 'plan-unchanged'
        return {'state':'indeterminate',
                'updated_at':(self.at-timedelta(seconds=30)).isoformat(),
                'reason_code':self.reason}

    def steps(self, approval_id):
        assert approval_id == 'plan-unchanged'
        return ['original-native-request']


class Proposals:
    def __init__(self, deadline):
        self.deadline = deadline

    def require(self, approval_id):
        assert approval_id == 'plan-unchanged'
        return SimpleNamespace(scope=SimpleNamespace(expires_at=self.deadline))


def make_runner(now, expires, reason):
    calls=[]
    runner=UniversalPlanContinuationMaintenance(
        service=None, proposals=Proposals(expires),
        requests=Requests(now, reason), continuation=None, policy=None,
        execution_ledger=None, clock=lambda:now,
        native_plan_selector=lambda _:True,
        historical_native_receipt=lambda _:None,
    )
    runner.process=lambda approval_id:calls.append(approval_id)
    return runner,calls


def test_original_signed_root_handoff_does_not_requeue_before_expiration():
    now=datetime(2026,12,11,16,10,tzinfo=timezone.utc)
    runner,calls=make_runner(now,now+timedelta(minutes=10),
                             'native_independent_handoff_pending')
    assert runner.tick() is False
    assert calls==[]


def test_original_expired_handoff_can_only_enter_existing_historical_recovery():
    now=datetime(2026,12,11,16,20,tzinfo=timezone.utc)
    runner,calls=make_runner(now,now-timedelta(seconds=1),
                             'native_independent_handoff_pending')
    assert runner.tick() is True
    assert calls==['plan-unchanged']


def test_unrelated_native_readback_unchanged():
    now=datetime(2026,12,11,16,10,tzinfo=timezone.utc)
    runner,calls=make_runner(now,now+timedelta(minutes=10),'native_readback_required')
    assert runner.tick() is True
    assert calls==['plan-unchanged']


def test_independent_root_pending_class_preserves_existing_provider_fail_closed():
    err=NativeIndependentHandoffPending('Root owns a signed pending handoff')
    assert isinstance(err,ProviderOutcomeIndeterminate)
    assert err.error_code=='NATIVE_INDEPENDENT_HANDOFF_PENDING'
