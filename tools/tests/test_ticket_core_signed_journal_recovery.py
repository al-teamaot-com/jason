"""Original real signed Root claim and private journal across native crash phases."""
from contextlib import contextmanager
from datetime import timedelta

import pytest

from test_pmv4_teams_objective_admission import case
from test_owner_objective_ticket_core_release import make_signed, plan_args, PrivateHost
from test_owner_objective_journal_admission import private
from tools import owner_objective_ticket_core_release as t


class SignedJournalHost(PrivateHost):
    def __init__(self, root, plan, decision):
        super().__init__(root, plan)
        self.decision = decision
        self.barrier = None
        self.reference = None

    @contextmanager
    def lock(self):
        with super().lock():
            try:
                yield
            finally:
                if self.barrier is not None:
                    self.barrier.close()

    def _admission(self, ref):
        if self.barrier is None:
            def original():
                assert self.locked
                assert t.restore_intent(self.row) == (self.plan, ref)
                actual, _ = self.decision.retained(self.plan)
                assert actual == ref
            self.barrier = t.journal.RetainedJournalAdmission(scope_sha256=self.plan.digest,
                reference=ref, before=self.plan.evidence["journal_admission"],
                require_original_claim=original)
        return self.barrier

    def deploy(self, plan, ref):
        self._admission(ref).arm_and_drain()
        super().deploy(plan, ref)
        self._admission(ref).resume()

    def verify_candidate(self, plan, ref):
        if self.state == "candidate":
            self._admission(ref).resume()
        super().verify_candidate(plan, ref)
        self._admission(ref).assert_restored()

    def restore_original(self, plan, ref):
        self._admission(ref).arm_and_drain()
        super().restore_original(plan, ref)
        self._admission(ref).resume()

    def record_result(self, plan, ref, status):
        self._admission(ref).assert_restored()
        super().record_result(plan, ref, status)


def setup_signed(case, tmp_path, private):
    _, _, before, _ = private
    args = plan_args()
    args["evidence"]["journal_admission"] = before
    plan, decision, clock, _ = make_signed(case, tmp_path, args)
    return plan, decision, clock, SignedJournalHost(tmp_path, plan, decision)


def test_signed_transaction_uses_original_claim_for_pause_drain_and_resume(case, tmp_path, private):
    journal, _, _, _ = private
    plan, decision, _, host = setup_signed(case, tmp_path, private)
    journal.admitted()
    journal.on_wait = lambda: (journal.append(journal.event("orchestration.capability.completed")),
                               setattr(journal, "on_wait", None))
    result = t.transact(plan, host=host, decision=decision)
    assert result["status"] == "verified"
    assert journal.events == ["pause", "resume"]
    assert host.effects.count("replace") == 1
    saved = journal.load(plan.digest)
    assert saved["teams_claim"] == t.restore_intent(host.row)[1]
    assert saved["phase"] == "resumed"


@pytest.mark.parametrize("lost_at", ["paused", "candidate_started", "admission_restored", "result"])
def test_expired_original_claim_recovers_without_replacing_again(case, tmp_path, private, lost_at):
    journal, _, _, _ = private
    plan, decision, clock, host = setup_signed(case, tmp_path, private)
    with host.lock():
        ref = decision.authorize(plan, boundary_pins=host.boundary_pins(),
                                 native_preflight=lambda _: True)
        host.retain_intent(t.retained_intent(plan, ref))
        barrier = host._admission(ref)
        barrier.arm_and_drain()
        if lost_at != "paused":
            host.state = "candidate"
            host.effects.append("replace")
        if lost_at in ("admission_restored", "result"):
            barrier.resume()
        if lost_at == "result":
            host.verify_candidate(plan, ref)
            host.record_result(plan, ref, "ticket_core_release_verified")
    clock[0] += timedelta(hours=1)
    before_count = host.effects.count("replace")
    result = t.recover(host.row, host=host, decision=decision)
    assert host.effects.count("replace") == before_count
    assert journal.load(plan.digest)["phase"] == "resumed"
    if lost_at == "paused":
        assert result["status"] == "ticket_core_rollback_verified"
        assert host.state == "original"
    else:
        assert result["status"] == "verified"
        assert host.state == "candidate"
