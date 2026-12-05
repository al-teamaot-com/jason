"""Exact parent plan readback must come from existing governed JKD ledger."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

import pytest

from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger

NOW = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
PARENT = "planapproval-msa-parent-exact"
FINGERPRINT = "a"*64


def fixture(tmp_path):
    ledger = SQLiteGovernedExecutionLedger(
        str(tmp_path/"ledger.sqlite3"), clock=lambda: NOW)
    ledger.initialize()
    original = OrchestrationRequest(
        execution_id="exec-msa", correlation_id="corr-msa", principal_id="owner-bound",
        organization_id="aot", client_id="101",
        capability_name="documentation.organization.mapping.create",
        capability_version=None, requested_mode="execute",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=False, approval_present=False,
        risk="high", data_handling=DataHandlingPolicy(
            "internal", False, retention_allowed=True),
        budget=ExecutionBudget(Decimal("0")),
        arguments={"company_id":101,"itglue_org_id":202,"scope_sha256":"b"*64},
    )
    child="planstep-"+sha256(
        (PARENT+"|"+original.execution_id+"|"+FINGERPRINT).encode()).hexdigest()
    claim=ledger.reserve_approved_plan_step(
        approval_id=child, parent_approval_id=PARENT,
        plan_fingerprint=FINGERPRINT,request=original,
        expires_at=NOW+timedelta(minutes=20))
    return ledger, replace(original,approval_id=child,
        idempotency_key=claim.idempotency_key)


def test_canonical_child_readback_recovers_exact_parent_and_fingerprint(tmp_path):
    ledger, child=fixture(tmp_path)
    assert ledger.require_original_approved_plan(child)==(PARENT,FINGERPRINT)
    assert child.approval_id.startswith("planstep-")


@pytest.mark.parametrize("change", [
    {"arguments":{"company_id":101,"itglue_org_id":303,"scope_sha256":"b"*64}},
    {"principal_id":"other"},
    {"client_id":"102"},
    {"idempotency_key":"other"},
    {"execution_id":"different-execution"},
    {"approval_id":"planstep-"+"f"*64},
])
def test_changed_child_cannot_recover_parent_or_canonical_grant(tmp_path,change):
    ledger, child=fixture(tmp_path)
    with pytest.raises(PermissionError):
        ledger.require_original_approved_plan(replace(child,**change))


def test_child_reservation_expiration_blocks_source_mapping(tmp_path):
    ledger, child=fixture(tmp_path)
    expired=replace(ledger,clock=lambda:NOW+timedelta(minutes=30))
    with pytest.raises(PermissionError,match="expired"):
        expired.require_original_approved_plan(child)
