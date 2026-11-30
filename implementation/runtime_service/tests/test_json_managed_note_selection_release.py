"""Normal-worker managed notes remain exact evidence at selection hold release."""
import json

import pytest

from jason_runtime import json_external_selection_validation as validation
from jason_runtime.json_governed_mutation_bridge import (
    _digest, _verification_contract, verified_completion_scope_sha256,
)
from implementation.runtime_service.tests.test_json_triage_note_worker import (
    TARGET, PLAYBOOK_ID, gpt_case, triage_case,
)


EMPTY = {"schema_version": "1.0", "organization_id": "aot", "entries": []}


def removal(c):
    before = {**EMPTY, "entries": [dict(row, enabled=False) for row in c.rows]}
    return validation.validate_transition(validation.canonical(before), validation.canonical(EMPTY),
        registry=c.registry, promotion_db=c.promotion.path, work_db=c.work_store.path,
        now=c.now)


def note_row(c):
    return dict(c.work_store._connection.execute(
        "SELECT * FROM json_mutation_checkpoints WHERE playbook_id=?", (PLAYBOOK_ID,)).fetchone())


def test_real_managed_note_and_handoff_completion_can_release_disabled_hold(triage_case):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 1
    c.tick()
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert len(c.writes) == 2
    assert note_row(c)["state"] == "verified"
    result = removal(c)
    assert result["claim_guard"][str(TARGET)]["pending"] is False
    assert result["selection_after"]["ticket_holds"] == {}


@pytest.mark.parametrize("committed", [True, False])
def test_original_unknown_managed_note_still_prevents_hold_removal(triage_case, committed):
    c = triage_case()
    c.commit, c.lose_response = committed, True
    c.tick()
    assert note_row(c)["state"] == "indeterminate"
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        removal(c)
    assert len(c.writes) == 1


@pytest.mark.parametrize("field,value", [
    ("source_identity_sha256", "invalid"), ("stable_source_sha256", "invalid"),
    ("source_version", ""), ("note_id", True), ("creator_resource_id", 0),
    ("title", "Foreign note"), ("client_id", "888"), ("ticket_id", "999"),
])
def test_internally_hashed_but_invalid_receipt_cannot_release_hold(triage_case, field, value):
    from types import SimpleNamespace
    c = triage_case()
    c.tick()
    row = note_row(c)
    receipt = json.loads(row["verified_note_receipt_json"])
    receipt[field] = value
    verification, fact, terminal = _verification_contract(SimpleNamespace(**row), c.document)
    row["evidence_sha256"] = _digest(dict(intent_fingerprint=row["intent_fingerprint"],
        verification_step_id=verification.step_id, verified_fact=fact,
        terminal_step_id=terminal, observed=receipt))
    row["verified_scope_sha256"] = verified_completion_scope_sha256(row)
    c.work_store._connection.execute(
        "UPDATE json_mutation_checkpoints SET verified_note_receipt_json=?,evidence_sha256=?,verified_scope_sha256=?",
        (json.dumps(receipt), row["evidence_sha256"], row["verified_scope_sha256"]))
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        removal(c)


@pytest.mark.parametrize("field,value", [
    ("run_id", "foreign-run"), ("playbook_version", "foreign-version"),
    ("document_fingerprint", "0" * 64), ("verified_scope_sha256", None),
    ("terminal_step_id", "foreign-terminal"), ("pending_note_intent_json", "{}"),
])
def test_managed_original_scope_and_unfinished_intent_remain_held(triage_case, field, value):
    c = triage_case()
    c.tick()
    c.work_store._connection.execute("UPDATE json_mutation_checkpoints SET " + field + "=?", (value,))
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        removal(c)


def test_hold_reader_does_not_construct_or_migrate_checkpoint_store(triage_case, monkeypatch):
    from jason_runtime.json_governed_mutation_bridge import SQLiteJsonMutationCheckpoint
    c = triage_case()
    c.tick()
    before = c.work_store._connection.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    def forbidden(*args, **kwargs):
        raise AssertionError("The hold reader must not initialize a checkpoint DB")
    monkeypatch.setattr(SQLiteJsonMutationCheckpoint, "__init__", forbidden)
    assert removal(c)["claim_guard"][str(TARGET)]["pending"] is False
    after = c.work_store._connection.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    assert [tuple(row) for row in before] == [tuple(row) for row in after]


from implementation.runtime_service.tests.test_json_hardware_worker import hardware_case, PLAYBOOKS


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_declared_append_note_and_handoff_completions_release_the_disabled_hold(hardware_case, playbook):
    c = hardware_case(playbook)
    c.rows = [c.row]
    c.worker.max_active_work_items = 1
    c.tick()
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create", "service.ticket.update"]
    result = removal(c)
    assert result["claim_guard"]["321"]["pending"] is False
    assert result["selection_after"]["ticket_holds"] == {}


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("commit", [False, True])
def test_completed_append_note_never_settles_unknown_handoff(hardware_case, playbook, commit):
    c = hardware_case(playbook)
    c.rows = [c.row]
    c.worker.max_active_work_items = 1
    c.tick()
    c.commit, c.lose_response = commit, True
    c.tick()
    rows = c.work_store._connection.execute(
        "SELECT capability,state FROM json_mutation_checkpoints ORDER BY rowid").fetchall()
    assert [tuple(r) for r in rows] == [
        ("service.ticket.note.create", "verified"), ("service.ticket.update", "indeterminate")]
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        removal(c)
    assert len(c.writes) == 2


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("fault", ["original_append_source", "invalid_verified_revision"])
def test_append_state_source_cannot_drift_even_with_rehashed_completion(hardware_case, playbook, fault):
    from types import SimpleNamespace
    c = hardware_case(playbook)
    c.rows = [c.row]
    c.worker.max_active_work_items = 1
    c.tick()
    row = dict(c.work_store._connection.execute(
        "SELECT * FROM json_mutation_checkpoints WHERE capability='service.ticket.note.create'").fetchone())
    receipt = json.loads(row["verified_note_receipt_json"])
    if fault == "original_append_source":
        receipt["append_state"]["source_version"] = "foreign-source"
    else:
        receipt["verified_source_version"] = ""
    verification, fact, terminal = _verification_contract(SimpleNamespace(**row), c.document)
    row["evidence_sha256"] = _digest(dict(intent_fingerprint=row["intent_fingerprint"],
        verification_step_id=verification.step_id, verified_fact=fact,
        terminal_step_id=terminal, observed=receipt))
    row["verified_scope_sha256"] = verified_completion_scope_sha256(row)
    c.work_store._connection.execute(
        "UPDATE json_mutation_checkpoints SET verified_note_receipt_json=?,evidence_sha256=?,verified_scope_sha256=? "
        "WHERE capability='service.ticket.note.create'",
        (json.dumps(receipt), row["evidence_sha256"], row["verified_scope_sha256"]))
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        removal(c)
