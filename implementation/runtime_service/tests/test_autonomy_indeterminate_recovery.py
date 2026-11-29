from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from jason_runtime.autonomy_worker_runtime import (
    GovernedAutonomyActionPort,
    OperationalAutonomyError,
)


class _Ledger:
    def __init__(self, observed_match: bool = True):
        self.observed_match = observed_match
        self.reconciled = []

    def evidence(self, approval_id):
        assert approval_id == "approval-1"
        return {
            "state": "consumed",
            "execution_plan_json": json.dumps({
                "canonical_capability": "service.ticket.update",
                "normalized_payload": {
                    "id": 143589,
                    "queueID": 29683489,
                    "status": 8,
                    "billingCodeID": 29682801,
                },
            }),
        }

    def reconcile_consumed_success(self, request, *, output, reason_code):
        self.reconciled.append((request, output, reason_code))


class _Factory:
    def __init__(self, ledger):
        self.execution_ledger = ledger

    def build(self, **kwargs):
        return SimpleNamespace(
            approval_id="approval-1",
            correlation_id="corr-1",
            client_id=kwargs.get("client_id"),
        )

    def build_observe(self, **kwargs):
        assert kwargs["capability_name"] == "service.ticket.read"
        assert kwargs["arguments"] == {"ticket_id": 143589}
        return SimpleNamespace(kind="read",client_id=kwargs.get("client_id"))


class _PromotionStore:
    def find_scope_approved(self, **kwargs):
        return SimpleNamespace(
            approval_id="owner-promotion",
            allowed_capabilities=("service.ticket.update",),
        )


class _Orchestrator:
    def __init__(self, *, observed_match=True, company_id=None):
        self.observed_match = observed_match
        self.company_id = company_id
        self.calls = 0

    def execute(self, request):
        self.calls += 1
        if getattr(request, "kind", "") == "read":
            status = 8 if self.observed_match else 1
            return SimpleNamespace(
                status=SimpleNamespace(value="succeeded"),
                output={
                    "data": {
                        "items": [{
                            "id": 143589,
                            "companyID": self.company_id,
                            "queueID": 29683489,
                            "status": status,
                            "billingCodeID": 29682801,
                        }]
                    }
                },
            )
        return SimpleNamespace(
            status=SimpleNamespace(value="denied"),
            error_code="APPROVAL_CONSUMPTION_REJECTED",
            reason_codes=("approval_consumption_rejected",),
        )


_SCOPE = SimpleNamespace(
    playbook_id="backupiq_endpoint_backup",
    playbook_version="1",
    policy_id="policy-1",
    required_action_capabilities=("service.ticket.update",),
)


def test_consumed_ticket_update_reconciles_from_exact_provider_readback():
    ledger = _Ledger()
    port = GovernedAutonomyActionPort(
        request_factory=_Factory(ledger),
        orchestrator=_Orchestrator(observed_match=True),
        promotion_store=_PromotionStore(),
    )

    output = port.execute(
        _SCOPE,
        "service.ticket.update",
        {
            "payload": {
                "id": 143589,
                "queueID": "Jason",
                "status": "In Progress",
                "billingCodeID": "Remote Support",
            }
        },
    )

    verification = output["data"]["jasonVerification"]
    assert verification["readbackVerified"] is True
    assert verification["recoveryDisposition"] == "confirmed_completed"
    assert verification["verifiedFields"] == ["billingCodeID", "queueID", "status"]
    assert len(ledger.reconciled) == 1
    assert ledger.reconciled[0][2] == "indeterminate_provider_readback_confirmed"


def test_consumed_ticket_update_mismatch_remains_failed_closed():
    ledger = _Ledger()
    port = GovernedAutonomyActionPort(
        request_factory=_Factory(ledger),
        orchestrator=_Orchestrator(observed_match=False),
        promotion_store=_PromotionStore(),
    )

    with pytest.raises(OperationalAutonomyError, match="APPROVAL_CONSUMPTION_REJECTED"):
        port.execute(
            _SCOPE,
            "service.ticket.update",
            {
                "payload": {
                    "id": 143589,
                    "queueID": "Jason",
                    "status": "In Progress",
                    "billingCodeID": "Remote Support",
                }
            },
        )

    assert ledger.reconciled == []


@pytest.mark.parametrize("observed_company,expected", [
    (777, True), ("777", True), (888, False), (None, False)
])
def test_client_bound_consumed_action_recovery_requires_same_company(
        observed_company,expected):
    ledger=_Ledger()
    provider=_Orchestrator(company_id=observed_company)
    port=GovernedAutonomyActionPort(
        request_factory=_Factory(ledger),orchestrator=provider,
        promotion_store=_PromotionStore(),client_id="777")
    args={"payload":{"id":143589,"queueID":"Jason","status":"In Progress",
                     "billingCodeID":"Remote Support"}}
    if expected:
        result=port.execute(_SCOPE,"service.ticket.update",args)
        assert result["data"]["jasonVerification"]["readbackVerified"]
    else:
        with pytest.raises(OperationalAutonomyError,match="APPROVAL_CONSUMPTION_REJECTED"):
            port.execute(_SCOPE,"service.ticket.update",args)
    assert len(ledger.reconciled)==int(expected)
    assert provider.calls==2


def test_client_binding_cannot_disappear_on_recovery_request():
    ledger=_Ledger()
    factory=_Factory(ledger)
    original=factory.build_observe
    def changed(**kwargs):
        assert kwargs["client_id"]=="777"
        r=original(**kwargs)
        r.client_id=None
        return r
    factory.build_observe=changed
    provider=_Orchestrator(company_id=777)
    port=GovernedAutonomyActionPort(
        request_factory=factory,orchestrator=provider,
        promotion_store=_PromotionStore(),client_id="777")
    with pytest.raises(OperationalAutonomyError,match="APPROVAL_CONSUMPTION_REJECTED"):
        port.execute(_SCOPE,"service.ticket.update",{"payload":{"id":143589,"status":"In Progress"}})
    assert provider.calls==1 and ledger.reconciled==[]


@pytest.mark.parametrize("invalid",["","   "," 777",777,True])
def test_invalid_explicit_client_binding_rejected(invalid):
    with pytest.raises(ValueError,match="AUTONOMY_ACTION_CLIENT_SCOPE_INVALID"):
        GovernedAutonomyActionPort(request_factory=_Factory(_Ledger()),
            orchestrator=_Orchestrator(),promotion_store=_PromotionStore(),client_id=invalid)
