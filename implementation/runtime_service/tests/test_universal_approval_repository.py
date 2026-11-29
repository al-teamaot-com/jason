"""One actual shared repository preserves atomic decisions across SDK worker threads."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, get_ident

import pytest

from connectors.src.jason_connectors.approval_requests import (
    ApprovalDecision, ApprovalRequest, ApprovalRequestService, ApprovalResponse,
    SQLiteApprovalRequestRepository)
from jason_runtime.universal_approval_repository import OperationBoundApprovalRequestRepository

NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


@pytest.mark.parametrize("second", [ApprovalDecision.APPROVE, ApprovalDecision.DENY])
def test_one_startup_repository_serializes_competing_worker_decisions_and_closes_connections(tmp_path, second):
    repo = OperationBoundApprovalRequestRepository(tmp_path / "approvals.db")
    item = ApprovalRequest("planapproval-threaded", "execution", "correlation", "org", None,
        "worker", "playbook.json.manage", "execute", NOW, NOW + timedelta(minutes=10),
        ("owner-a", "owner-b"))
    repo.put(item)
    barrier = Barrier(2)
    opened, closed = [], []
    class TrackedRepository(SQLiteApprovalRequestRepository):
        def __init__(self, path):
            super().__init__(path)
            self.owner_thread = get_ident()
            opened.append(self)
        def close(self):
            assert self.owner_thread == get_ident()
            super().close()
            closed.append(self)
    repo._factory = TrackedRepository
    class Authority:
        def can_approve(self, **kwargs):
            barrier.wait(timeout=5)
            return True
    service = ApprovalRequestService(repo, Authority())
    def decide(index):
        actor = "owner-a" if index == 0 else "owner-b"
        decision = ApprovalDecision.APPROVE if index == 0 else second
        try:
            result = service.accept_response(ApprovalResponse(item.approval_id, "org", actor,
                decision, NOW, "microsoft_teams", "receipt-" + actor), now=NOW)
            return result.status
        except ValueError as exc:
            assert "no longer pending" in str(exc)
            return "held"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(decide, (0, 1)))
    assert outcomes.count("held") == 1
    winner = next(outcome for outcome in outcomes if outcome != "held")
    assert repo.get(item.approval_id).status.value == winner
    assert repo.accepted_decision(item.approval_id).status == winner
    assert service.expire_if_due(item.approval_id, now=NOW + timedelta(days=1)) is False
    assert repo.accepted_decision(item.approval_id).status == winner
    assert len(opened) == len(closed) and set(map(id, opened)) == set(map(id, closed))
    assert not hasattr(repo._local, "store")
    repo.close()
