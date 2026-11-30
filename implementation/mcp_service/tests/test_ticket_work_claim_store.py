from pathlib import Path

import pytest

from jason_mcp.ticket_work_claim_store import TicketWorkClaimStore


def test_claim_store_preserves_original_state_and_marks_returned(tmp_path: Path) -> None:
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    staged = store.stage({"id": 123, "queueID": 8, "status": 1})
    assert staged.state == "pending"

    claimed = store.mark_claimed(123)
    assert claimed.state == "claimed"
    assert claimed.original_queue_id == 8
    assert claimed.original_status_id == 1

    returned = store.mark_returned(
        123,
        reason_class="human_review",
        blocker_fingerprint="needs-onsite-usb",
    )
    assert returned.state == "returned"
    assert returned.original_queue_id == 8
    assert returned.original_status_id == 1
    assert returned.handoff_reason_class == "human_review"
    assert returned.blocker_fingerprint == "needs-onsite-usb"


def test_claim_store_blocks_reclaim_when_blocker_is_unchanged(tmp_path: Path) -> None:
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    store.stage({"id": 123, "queueID": 8, "status": 1})
    store.mark_claimed(123)
    store.mark_returned(
        123,
        reason_class="provider_blocked",
        blocker_fingerprint="provider-403",
    )

    with pytest.raises(ValueError, match="BLOCKER_UNCHANGED"):
        store.stage(
            {"id": 123, "queueID": 8, "status": 1},
            blocker_fingerprint="provider-403",
        )


def test_claim_store_allows_reclaim_when_blocker_changes(tmp_path: Path) -> None:
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    store.stage({"id": 123, "queueID": 8, "status": 1})
    store.mark_claimed(123)
    store.mark_returned(
        123,
        reason_class="provider_blocked",
        blocker_fingerprint="provider-403",
    )

    next_claim = store.stage(
        {"id": 123, "queueID": 8, "status": 1},
        blocker_fingerprint="provider-restored",
    )
    assert next_claim.state == "pending"


def test_claim_store_blocks_reclaim_after_human_review_until_blocker_changes(tmp_path: Path) -> None:
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    store.stage({"id": 321, "queueID": 8, "status": 1})
    store.mark_claimed(321)
    store.mark_returned(
        321,
        reason_class="human_review",
        blocker_fingerprint="security-review-required",
    )

    with pytest.raises(ValueError, match="BLOCKER_UNCHANGED"):
        store.stage(
            {"id": 321, "queueID": 29682833, "status": 8},
            blocker_fingerprint="security-review-required",
        )

    next_claim = store.stage(
        {"id": 321, "queueID": 29682833, "status": 8},
        blocker_fingerprint="technician-returned-to-jason",
    )
    assert next_claim.state == "pending"


def test_claim_store_marks_completion_idempotently(tmp_path: Path) -> None:
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    store.stage({"id": 777, "queueID": 8, "status": 1})
    store.mark_claimed(777)

    completed = store.mark_completed(
        777,
        resolution_case_id="autotask-ticket-777-resolution-v1",
    )
    assert completed.state == "completed"
    assert completed.resolution_case_id == "autotask-ticket-777-resolution-v1"
    assert completed.completed_at

    repeated = store.mark_completed(
        777,
        resolution_case_id="autotask-ticket-777-resolution-v1",
    )
    assert repeated == completed

    with pytest.raises(ValueError, match="COMPLETION_CONFLICT"):
        store.mark_completed(
            777,
            resolution_case_id="different-resolution-case",
        )


def _competing_reservation(path, claim_sha, intent, barrier, queue):
    import time

    class SlowReadStore(TicketWorkClaimStore):
        def _load_all(self):
            value = super()._load_all()
            time.sleep(0.05)  # Force the read/replace race if the shared lock is absent.
            return value

    barrier.wait(timeout=10)
    try:
        SlowReadStore(path).reserve_completion(123, claim_sha256=claim_sha,
                                               completion_intent_sha256=intent)
        queue.put("reserved")
    except ValueError as exc:
        queue.put(str(exc))


def test_completion_reservation_serializes_competing_processes(tmp_path):
    import multiprocessing
    store = TicketWorkClaimStore(tmp_path / "claims.json")
    store.stage({"id": 123, "queueID": 8, "status": 1})
    claim = store.mark_claimed(123)
    context = multiprocessing.get_context("fork")
    barrier, queue = context.Barrier(2), context.Queue()
    processes = [context.Process(target=_competing_reservation,
        args=(store.path, claim.fingerprint, character * 64, barrier, queue))
        for character in ("a", "b")]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=15)
        assert process.exitcode == 0
    assert sorted(queue.get(timeout=2) for _ in processes) == [
        "AUTOTASK_TICKET_WORK_COMPLETION_CONFLICT", "reserved"]
    assert store.get(123).completion_intent_sha256 in ("a" * 64, "b" * 64)


def test_existing_claim_format_is_readable_and_claim_epoch_survives_completion(tmp_path):
    import json
    from dataclasses import asdict
    from jason_mcp.ticket_work_claim_store import TicketWorkClaim
    from orchestrator.ticket_work_claim_store import TicketWorkClaimStore as SharedStore
    assert SharedStore is TicketWorkClaimStore
    claim = TicketWorkClaim(123, 8, 1, "claimed", "2026-11-29T00:00:00Z",
                           claimed_at="2026-11-29T00:01:00Z")
    original = asdict(claim)
    for key in ("completion_intent_sha256", "transition_intent_sha256", "transition_approval_id"):
        original.pop(key)
    path = tmp_path / "claims.json"
    path.write_text(json.dumps({"123": original}))
    store = TicketWorkClaimStore(path)
    assert store.get(123) == claim
    store.reserve_completion(123, claim_sha256=claim.fingerprint, completion_intent_sha256="a" * 64)
    with pytest.raises(ValueError, match="CLAIM_CHANGED"):
        store.mark_completed(123, resolution_case_id="case")
    completed = store.mark_completed(123, resolution_case_id="case",
        claim_sha256=claim.fingerprint, completion_intent_sha256="a" * 64)
    assert completed.fingerprint == claim.fingerprint
    with pytest.raises(ValueError, match="COMPLETION_CONFLICT"):
        store.mark_completed(123, resolution_case_id="case",
            claim_sha256=claim.fingerprint, completion_intent_sha256="b" * 64)
