"""Storage fault/restart tests; synthetic proof is not runtime authorization."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from .playbook_autonomy_approval import PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore
from .playbook_store import SQLitePlaybookRegistry
from .test_json_playbook_document import sample


NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
OWNER = "synthetic-owner"
CAPABILITY = "service.ticket.update"


def proof(operation, execution_id="synthetic-execution"):
    return {
        "execution_id": execution_id,
        "child_approval_id": "synthetic-child",
        "parent_approval_id": "synthetic-parent",
        "plan_fingerprint": "a" * 64,
        "execution_plan_fingerprint": "b" * 64,
        "authentication_evidence_hash": "c" * 64,
        "requester_id": "synthetic-service",
        "owner_id": OWNER,
        "operation": operation,
        "arguments_sha256": "d" * 64,
    }


def promotion(approval_id="synthetic-promotion", version="1.0.0"):
    return PlaybookAutonomyApproval(
        approval_id=approval_id, playbook_id="sample_service_repair",
        playbook_version=version, policy_id="playbook-autonomy:sample_service_repair",
        allowed_capabilities=(CAPABILITY,), approved_by=OWNER,
        approved_at=NOW-timedelta(minutes=1), expires_at=NOW+timedelta(hours=1),
    )


def scope(store, record):
    return store.scope_binding(playbook_id=record.playbook_id,
        playbook_version=record.playbook_version, policy_id=record.policy_id)


def apply_promotion(store, record, *, execution_id="synthetic-execution", expected_scope=None):
    return store.apply_governed(record=record, expected_record=None,
        expected_scope=scope(store, record) if expected_scope is None else expected_scope,
        governed_context=proof("promote", execution_id), now=NOW)


@pytest.fixture
def registry(tmp_path):
    store = SQLitePlaybookRegistry(tmp_path / "registry.sqlite3")
    one = store.stage(sample(), actor="synthetic-technician")
    newer = sample()
    newer["playbook"]["version"] = "1.1.0"
    two = store.stage(newer, actor="synthetic-technician")
    store.activate(one.document.playbook_id, one.document.version, actor=OWNER)
    try:
        yield store, one, two
    finally:
        store.close()


@pytest.fixture
def approvals(tmp_path):
    store = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotions.sqlite3")
    try:
        yield store
    finally:
        store.close()


@pytest.mark.parametrize("operation", ["activate", "retire"])
def test_lifecycle_receipt_write_failure_rolls_back_effect_and_generation(registry, operation):
    store, one, two = registry
    target = two if operation == "activate" else one
    ident, version = target.document.playbook_id, target.document.version
    before = store.lifecycle_binding(ident, version)
    generation, events = store.generation(), store.lifecycle_events()
    store._connection.executescript("""
        CREATE TEMP TRIGGER fail_governed_receipt
        BEFORE INSERT ON json_playbook_lifecycle_events
        WHEN NEW.governed_execution_id IS NOT NULL
        BEGIN SELECT RAISE(ABORT, 'injected receipt failure'); END;
    """)
    kwargs = dict(actor=OWNER, expected_before=before, governed_context=proof(operation))
    with pytest.raises(sqlite3.IntegrityError, match="injected receipt failure"):
        if operation == "activate":
            store.activate(ident, version, expected_fingerprint=target.document.fingerprint, **kwargs)
        else:
            store.retire(ident, **kwargs)
    assert store.lifecycle_binding(ident, version) == before
    assert store.generation() == generation and store.lifecycle_events() == events
    assert store.governed_lifecycle_receipt("synthetic-execution") is None
    reader = SQLitePlaybookRegistry(store.path, read_only=True)
    try:
        assert reader.lifecycle_binding(ident, version) == before
        assert reader.generation() == generation and reader.lifecycle_events() == events
    finally:
        reader.close()


def test_lifecycle_cas_rejects_another_connection_changing_the_reviewed_active_state(registry):
    store, one, two = registry
    ident, version = two.document.playbook_id, two.document.version
    before = store.lifecycle_binding(ident, version)
    other = SQLitePlaybookRegistry(store.path)
    try:
        other.retire(ident, actor="synthetic-other-owner")
    finally:
        other.close()
    current, generation = store.lifecycle_binding(ident, version), store.generation()
    with pytest.raises(ValueError, match="BEFORE_STATE_CHANGED"):
        store.activate(ident, version, actor=OWNER, expected_before=before,
                       governed_context=proof("activate"))
    assert store.lifecycle_binding(ident, version) == current
    assert store.generation() == generation
    assert store.governed_lifecycle_receipt("synthetic-execution") is None


def test_lifecycle_effect_and_exact_receipt_survive_close_and_readonly_reopen(registry):
    store, one, two = registry
    ident, version = two.document.playbook_id, two.document.version
    before = store.lifecycle_binding(ident, version)
    context = proof("activate")
    store.activate(ident, version, actor=OWNER, expected_before=before,
                   expected_fingerprint=two.document.fingerprint, governed_context=context)
    after = store.lifecycle_binding(ident, version)
    generation = store.generation()
    store.close()
    reader = SQLitePlaybookRegistry(store.path, read_only=True)
    try:
        assert reader.governed_lifecycle_receipt(context["execution_id"]) == {
            "proof": context, "before": before, "after": after}
        assert reader.lifecycle_binding(ident, version) == after
        assert reader.audited_read_only_snapshot()[0] == generation
        assert reader.get(one.document.playbook_id, one.document.version).state == "retired"
    finally:
        reader.close()


def test_one_consumed_execution_cannot_record_a_second_lifecycle_effect(registry):
    store, _, target = registry
    ident, version = target.document.playbook_id, target.document.version
    store.activate(ident, version, actor=OWNER,
        expected_before=store.lifecycle_binding(ident, version), governed_context=proof("activate"))
    original = store.governed_lifecycle_receipt("synthetic-execution")
    generation = store.generation()
    with pytest.raises(ValueError, match="ALREADY_RECORDED"):
        store.retire(ident, actor=OWNER, expected_before=store.lifecycle_binding(ident, version),
                     governed_context=proof("retire"))
    assert store.active(ident).document.version == version and store.generation() == generation
    assert store.governed_lifecycle_receipt("synthetic-execution") == original


def test_governed_already_active_request_cannot_succeed_without_a_receipt(registry):
    store, target, _ = registry
    ident, version = target.document.playbook_id, target.document.version
    before = store.lifecycle_binding(ident, version)
    generation, events = store.generation(), store.lifecycle_events()
    with pytest.raises(ValueError, match="actual lifecycle change"):
        store.activate(ident, version, actor=OWNER, expected_before=before,
                       governed_context=proof("activate"))
    assert store.governed_lifecycle_receipt("synthetic-execution") is None
    assert store.lifecycle_binding(ident, version) == before
    assert store.generation() == generation and store.lifecycle_events() == events


@pytest.mark.parametrize("operation", ["promote", "revoke_promotion"])
def test_promotion_receipt_write_failure_rolls_back_the_authorizing_record(approvals, operation):
    record = promotion()
    expected = None
    if operation == "revoke_promotion":
        approvals.put(record)
        expected = record
        record = replace(record, status="revoked", revoked_by=OWNER, revoked_at=NOW,
                         revoke_reason="synthetic exact removal")
    before = approvals.list_all()
    before_scope = scope(approvals, record)
    approvals._connection.executescript("""
        CREATE TEMP TRIGGER fail_promotion_receipt
        BEFORE INSERT ON playbook_autonomy_action_receipts
        BEGIN SELECT RAISE(ABORT, 'injected receipt failure'); END;
    """)
    with pytest.raises(sqlite3.IntegrityError, match="injected receipt failure"):
        approvals.apply_governed(record=record, expected_record=expected,
            expected_scope=before_scope, governed_context=proof(operation), now=NOW)
    assert approvals.list_all() == before and scope(approvals, record) == before_scope
    assert approvals.governed_receipt("synthetic-execution") is None
    reopened = SQLitePlaybookAutonomyApprovalStore(approvals.path)
    try:
        assert reopened.list_all() == before
        assert reopened.governed_receipt("synthetic-execution") is None
    finally:
        reopened.close()


def test_promotion_before_scope_cas_detects_even_expired_intervening_records(approvals):
    record = promotion()
    before = scope(approvals, record)
    intervening = replace(promotion("synthetic-intervening"),
                          expires_at=NOW-timedelta(seconds=1))
    other = SQLitePlaybookAutonomyApprovalStore(approvals.path)
    try:
        other.put(intervening)
    finally:
        other.close()
    with pytest.raises(ValueError, match="changed since"):
        apply_promotion(approvals, record, expected_scope=before)
    assert approvals.list_all() == (intervening,)
    assert approvals.governed_receipt("synthetic-execution") is None


def test_revocation_cas_preserves_a_prior_concurrent_revocation(approvals):
    original = promotion()
    approvals.put(original)
    before = scope(approvals, original)
    other = SQLitePlaybookAutonomyApprovalStore(approvals.path)
    try:
        changed = other.revoke(original.approval_id, revoked_by="synthetic-other-owner")
    finally:
        other.close()
    proposed = replace(original, status="revoked", revoked_by=OWNER,
                       revoked_at=NOW, revoke_reason="synthetic exact removal")
    with pytest.raises(ValueError, match="changed since"):
        approvals.apply_governed(record=proposed, expected_record=original,
            expected_scope=before, governed_context=proof("revoke_promotion"), now=NOW)
    assert approvals.get(original.approval_id) == changed
    assert approvals.governed_receipt("synthetic-execution") is None


def test_duplicate_execution_cannot_authorize_a_different_version(approvals):
    original = promotion()
    apply_promotion(approvals, original)
    receipt = approvals.governed_receipt("synthetic-execution")
    different = promotion("synthetic-other", "2.0.0")
    with pytest.raises(ValueError, match="execution already recorded"):
        apply_promotion(approvals, different)
    assert approvals.get(different.approval_id) is None
    assert approvals.get(original.approval_id) == original
    assert approvals.governed_receipt("synthetic-execution") == receipt


@pytest.mark.parametrize("invalid", ["unbounded", "expired", "future", "revocation_metadata"])
def test_governed_promotions_must_be_current_finite_and_unrevoked(approvals, invalid):
    record = promotion()
    if invalid == "unbounded":
        record = replace(record, expires_at=None)
    elif invalid == "expired":
        record = replace(record, expires_at=NOW)
    elif invalid == "future":
        record = replace(record, approved_at=NOW+timedelta(seconds=1))
    else:
        record = replace(record, revoked_by=OWNER)
    with pytest.raises(ValueError, match="finite exact promotion"):
        apply_promotion(approvals, record)
    assert approvals.list_all() == () and approvals.governed_receipt("synthetic-execution") is None


def test_a_second_active_scope_cannot_be_hidden_behind_other_capabilities(approvals):
    original = replace(promotion("synthetic-existing"), expires_at=None)
    approvals.put(original)
    proposed = replace(promotion(), allowed_capabilities=("service.ticket.note.create",))
    with pytest.raises(ValueError, match="another active approval"):
        apply_promotion(approvals, proposed)
    assert approvals.list_all() == (original,)
    assert approvals.governed_receipt("synthetic-execution") is None


def test_promotion_receipt_survives_reopen_and_only_exact_finite_scope_authorizes(approvals):
    expired = replace(promotion("synthetic-expired"), expires_at=NOW-timedelta(seconds=1))
    approvals.put(expired)
    record = promotion()
    before = scope(approvals, record)
    apply_promotion(approvals, record)
    receipt = approvals.governed_receipt("synthetic-execution")
    assert receipt["proof"] == proof("promote")
    assert receipt["before"] == {"record": None, "scope": before}
    approvals.close()
    reopened = SQLitePlaybookAutonomyApprovalStore(approvals.path)
    try:
        assert reopened.governed_receipt("synthetic-execution") == receipt
        assert reopened.get(record.approval_id) == record
        selector = dict(playbook_id=record.playbook_id, playbook_version=record.playbook_version,
                        policy_id=record.policy_id, capability=CAPABILITY, now=NOW)
        assert reopened.find_approved(**selector) == record
        for key, value in (("playbook_version", "2.0.0"), ("policy_id", "other-policy"),
                           ("capability", "service.ticket.note.create"), ("now", record.expires_at)):
            assert reopened.find_approved(**{**selector, key: value}) is None
    finally:
        reopened.close()


@pytest.mark.parametrize("field,value", [
    ("approval_id", "another-approval"), ("playbook_id", "another-playbook"),
    ("playbook_version", "2.0.0"), ("policy_id", "another-policy"),
    ("allowed_capabilities", ("service.ticket.note.create",)),
    ("approved_by", "another-owner"), ("approved_at", NOW-timedelta(days=1)),
    ("expires_at", NOW+timedelta(days=1)),
])
def test_revocation_cannot_edit_original_approval_fields(approvals, field, value):
    original = promotion()
    approvals.put(original)
    proposed = replace(original, status="revoked", revoked_by=OWNER,
        revoked_at=NOW, revoke_reason="synthetic exact removal", **{field: value})
    with pytest.raises(ValueError, match="preserve the entire existing approval scope"):
        approvals.apply_governed(record=proposed, expected_record=original,
            expected_scope=scope(approvals, original), governed_context=proof("revoke_promotion"), now=NOW)
    assert approvals.get(original.approval_id) == original
    assert approvals.governed_receipt("synthetic-execution") is None


def test_exact_revocation_of_an_expired_record_is_durable_and_preserves_scope(approvals):
    original = replace(promotion(), expires_at=NOW-timedelta(seconds=1))
    approvals.put(original)
    before = scope(approvals, original)
    revoked = replace(original, status="revoked", revoked_by=OWNER,
                      revoked_at=NOW, revoke_reason="synthetic exact removal")
    result = approvals.apply_governed(record=revoked, expected_record=original,
        expected_scope=before, governed_context=proof("revoke_promotion"), now=NOW)
    assert result == revoked and approvals.get(original.approval_id) == revoked
    receipt = approvals.governed_receipt("synthetic-execution")
    assert receipt["proof"] == proof("revoke_promotion")
    assert receipt["before"]["scope"] == before
    approvals.close()
    reopened = SQLitePlaybookAutonomyApprovalStore(approvals.path)
    try:
        assert reopened.get(original.approval_id) == revoked
        assert reopened.governed_receipt("synthetic-execution") == receipt
    finally:
        reopened.close()


def test_historical_registry_reader_performs_no_schema_migration_or_writes(tmp_path):
    path = tmp_path / "historical-registry.sqlite3"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE json_playbooks (
          playbook_id TEXT NOT NULL, version TEXT NOT NULL, state TEXT NOT NULL,
          fingerprint TEXT NOT NULL, canonical_json TEXT NOT NULL,
          created_by TEXT NOT NULL, created_at TEXT NOT NULL,
          activated_by TEXT, activated_at TEXT, retired_at TEXT,
          PRIMARY KEY(playbook_id,version));
        CREATE TABLE json_playbook_registry_meta (singleton INTEGER PRIMARY KEY, generation INTEGER NOT NULL);
        INSERT INTO json_playbook_registry_meta VALUES (1,0);
        CREATE TABLE json_playbook_lifecycle_events (
          event_id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL,
          event_type TEXT NOT NULL, playbook_id TEXT NOT NULL, version TEXT NOT NULL,
          fingerprint TEXT NOT NULL, actor TEXT NOT NULL,
          generation_before INTEGER NOT NULL, generation_after INTEGER NOT NULL);
    """)
    con.close()
    path.chmod(0o600)
    before, mode = path.read_bytes(), path.stat().st_mode
    reader = SQLitePlaybookRegistry(path, read_only=True)
    try:
        assert reader.audited_read_only_snapshot() == (0, ())
        with pytest.raises(sqlite3.OperationalError, match="no such column"):
            reader.governed_lifecycle_receipt("synthetic-execution")
        assert path.read_bytes() == before and path.stat().st_mode == mode
        assert not {"governed_execution_id", "governed_context_json"} & {
            row[1] for row in reader._connection.execute("PRAGMA table_info(json_playbook_lifecycle_events)")}
    finally:
        reader.close()
