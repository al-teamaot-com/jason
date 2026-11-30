"""Exercise the real signed flow at the registry/promotion transaction boundary."""
import sqlite3

import pytest

from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from test_json_playbook_admin import PLAYBOOK, VERSION, approve, environment, request_operation


@pytest.mark.parametrize("operation", ["promote", "revoke_promotion"])
def test_registry_change_after_final_prepare_cannot_commit_promotion(tmp_path, monkeypatch, operation):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    before = env.promotions.list_all()
    ledger_type = type(env.execution_ledger)
    verify = ledger_type.verify_execution_plan
    intervened = []

    def verify_then_competing_change(ledger, request, plan):
        verified = verify(ledger, request, plan)
        if ledger is env.execution_ledger and not intervened:
            # The final concrete plan is already consumed and verified. A real
            # second registry connection changes the reviewed state before CAS.
            other = SQLitePlaybookRegistry(env.json_registry.path)
            try:
                other.activate(PLAYBOOK, VERSION, actor="synthetic-competing-owner")
            finally:
                other.close()
            intervened.append(request.execution_id)
        return verified

    monkeypatch.setattr(ledger_type, "verify_execution_plan", verify_then_competing_change)
    approve(env, result)
    assert len(intervened) == 1
    assert env.json_registry.active(PLAYBOOK).activated_by == "synthetic-competing-owner"
    assert env.promotions.list_all() == before
    assert env.promotions.governed_receipt(intervened[0]) is None
    assert env.handler.requests.progress(result["approval_id"])["state"] != "completed"


@pytest.mark.parametrize("operation", ["promote", "revoke_promotion"])
def test_registry_writer_lock_is_held_through_the_promotion_store_commit(tmp_path, monkeypatch, operation):
    env = environment(tmp_path)
    result = request_operation(env, operation)
    apply = env.promotions.apply_governed
    protected = []

    def apply_while_competing_writer_is_excluded(**kwargs):
        probe = sqlite3.connect(env.json_registry.path, timeout=0, isolation_level=None)
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                probe.execute("BEGIN IMMEDIATE")
            protected.append(kwargs["governed_context"]["execution_id"])
        finally:
            probe.close()
        return apply(**kwargs)

    monkeypatch.setattr(env.promotions, "apply_governed", apply_while_competing_writer_is_excluded)
    approve(env, result)
    assert len(protected) == 1
    assert env.handler.requests.progress(result["approval_id"])["state"] == "completed"
    receipt = env.promotions.governed_receipt(protected[0])
    assert receipt["proof"]["operation"] == operation
    record, = env.promotions.list_all()
    assert record.status == ("approved" if operation == "promote" else "revoked")
