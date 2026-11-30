"""Private real SQLite evidence for the external selection publisher."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from jason_runtime import json_external_selection_validation as v
from jason_runtime.json_governed_mutation_bridge import SQLiteJsonMutationCheckpoint

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
REPO = Path(__file__).resolve().parents[3]
EMPTY = {"schema_version": "1.0", "organization_id": "aot", "entries": []}


@pytest.fixture
def source(tmp_path):
    registry = SQLitePlaybookRegistry(tmp_path / "registry.sqlite3")
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
    record = registry.stage(payload, actor="synthetic-owner")
    doc = record.document
    promotion = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotion.sqlite3")
    checkpoint = SQLiteJsonMutationCheckpoint(tmp_path / "work.sqlite3")
    row = dict(playbook_id=doc.playbook_id, version=doc.version, fingerprint=doc.fingerprint,
        client_id="10", target_id="99", allowed_read_capabilities=["service.ticket.search", "service.ticket.notes.search"],
        enabled=False, selector_context=dict(target_type="ticket", legacy_ticket_hold="true",
                                            creator_resource_id="123", max_actions="8"))
    policy = dict(EMPTY, entries=[row])
    approval = PlaybookAutonomyApproval(approval_id="private-finite", playbook_id=doc.playbook_id,
        playbook_version=doc.version, policy_id="playbook-autonomy:" + doc.playbook_id,
        allowed_capabilities=("service.ticket.note.create", "service.ticket.note.update"),
        approved_by="synthetic-owner", approved_at=NOW-timedelta(minutes=1),
        expires_at=NOW+timedelta(minutes=10))
    yield dict(registry=registry, promotion=promotion, checkpoint=checkpoint, row=row, policy=policy, approval=approval)
    checkpoint.close()
    promotion.close()
    registry.close()


def validate(source, before, after):
    return v.validate_transition(v.canonical(before), v.canonical(after), registry=source["registry"],
        promotion_db=source["promotion"].path, work_db=source["checkpoint"].path, now=NOW)


def ready(source):
    row = source["row"]
    source["registry"].activate(row["playbook_id"], row["version"], actor="synthetic-owner",
                               expected_fingerprint=row["fingerprint"])
    source["promotion"].put(source["approval"])
    return dict(source["policy"], entries=[dict(row, enabled=True)])


def test_real_parser_staged_disabled_hold_needs_no_promotion_or_activation(source):
    before = source["registry"].generation()
    result = validate(source, EMPTY, source["policy"])
    assert result["selection_after"]["ticket_holds"] == {"99": 10}
    assert result["authority_bindings"] == []
    assert result["claim_guard"]["99"]["pending"] is False
    assert source["registry"].generation() == before
    assert source["promotion"].list_all() == ()


def test_exact_held_enable_proves_current_active_immutable_version_and_finite_promotion(source):
    enabled = ready(source)
    result = validate(source, source["policy"], enabled)
    proof = result["authority_bindings"][0]
    assert proof["playbook_id"] == source["row"]["playbook_id"]
    assert proof["fingerprint"] == source["row"]["fingerprint"]
    assert proof["promotion"]["approval_id"] == "private-finite"
    assert proof["promotion"]["expires_at"] == source["approval"].expires_at.isoformat()


@pytest.mark.parametrize("change", ["none", "expired", "indefinite", "future", "wrong-version", "revoked", "wide"])
def test_unsupported_finite_authority_cannot_enable(source, change):
    row = source["row"]
    source["registry"].activate(row["playbook_id"], row["version"], actor="synthetic-owner",
                               expected_fingerprint=row["fingerprint"])
    record = source["approval"]
    if change == "expired": record = replace(record, expires_at=NOW)
    if change == "indefinite": record = replace(record, expires_at=None)
    if change == "future": record = replace(record, approved_at=NOW+timedelta(seconds=1))
    if change == "wrong-version": record = replace(record, playbook_version="1.0.0-other")
    if change == "revoked": record = replace(record, status="revoked")
    if change == "wide": record = replace(record, allowed_capabilities=(*record.allowed_capabilities, "service.ticket.update"))
    if change != "none": source["promotion"].put(record)
    with pytest.raises(PermissionError, match="FINITE_PROMOTION"):
        validate(source, source["policy"], dict(source["policy"], entries=[dict(row, enabled=True)]))


def test_active_version_fingerprint_and_selector_cannot_be_substituted(source):
    enabled = ready(source)
    changed = deepcopy(enabled)
    changed["entries"][0]["selector_context"]["creator_resource_id"] = "124"
    with pytest.raises(PermissionError, match="DISABLED_EXACT_BASELINE"):
        validate(source, source["policy"], changed)
    source["registry"].retire(source["row"]["playbook_id"], actor="synthetic-owner")
    with pytest.raises(PermissionError, match="ACTIVE_VERSION"):
        validate(source, source["policy"], enabled)


def checkpoint(source, *, state="indeterminate", client="10", terminal=None):
    from jason_runtime.json_governed_mutation_bridge import JsonMutationPlan
    db = source["checkpoint"].db
    document = source["registry"].get(source["row"]["playbook_id"], source["row"]["version"]).document
    step = next(row for row in document.payload["steps"] if row.get("type") == "remediation"
                and row.get("capability") == "service.ticket.note.create")
    plan = JsonMutationPlan("original", client, "99", document.fingerprint, document.playbook_id,
        document.version, step["id"], step["capability"], {}, "f"*64, "modifying", frozenset(),
        {"kind": "managed_internal_note_v1"})
    source["checkpoint"].claim(plan)
    receipt = dict(ticket_id="99", client_id=client, note_id=101, creator_resource_id=123,
        title="Jason Activity", body_sha256="a"*64, ticket_lifecycle_sha256="b"*64)
    if state == "verified" and terminal:
        source["checkpoint"].complete(plan, document=document, evidence=receipt)
    elif state == "verified":
        # Deliberately historical and incomplete; never backfill a scope proof.
        db.execute("UPDATE json_mutation_checkpoints SET state='verified',evidence_sha256='old'")
    return plan, document, receipt


def test_original_unknown_claim_blocks_hold_removal_and_material_change(source):
    checkpoint(source)
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        validate(source, source["policy"], EMPTY)
    changed = deepcopy(source["policy"])
    changed["entries"][0]["selector_context"]["creator_resource_id"] = "124"
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        validate(source, source["policy"], changed)


def test_original_unknown_claim_allows_exact_disable_hold_and_exact_recovery_enable(source):
    enabled = ready(source)
    checkpoint(source)
    disabled = validate(source, enabled, source["policy"])
    recovered = validate(source, source["policy"], enabled)
    assert disabled["selection_after"]["ticket_holds"] == recovered["selection_after"]["ticket_holds"] == {"99": 10}
    assert disabled["claim_guard"]["99"]["pending"] is recovered["claim_guard"]["99"]["pending"] is True


@pytest.mark.parametrize("terminal", [None, "complete"])
def test_only_verified_json_terminal_can_release_disabled_hold(source, terminal):
    checkpoint(source, state="verified", terminal=terminal)
    if terminal is None:
        with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
            validate(source, source["policy"], EMPTY)
    else:
        result = validate(source, source["policy"], EMPTY)
        assert result["selection_after"]["ticket_holds"] == {}


def test_foreign_client_claim_is_never_treated_as_no_pending_work(source):
    checkpoint(source, client="11")
    with pytest.raises(PermissionError, match="CLAIM_CLIENT_CHANGED"):
        validate(source, source["policy"], EMPTY)


def test_new_enabled_target_and_enabled_hold_removal_deny(source):
    enabled = ready(source)
    with pytest.raises(PermissionError, match="NEW_HOLD_MUST_BE_DISABLED"):
        validate(source, EMPTY, enabled)
    with pytest.raises(PermissionError, match="DISABLE_BEFORE_HOLD_REMOVAL"):
        validate(source, enabled, EMPTY)


def test_validator_is_select_only_and_observes_wal_committed_claims(source):
    checkpoint(source)
    # A fresh RO connection observes committed WAL data without constructor DDL.
    db = source["checkpoint"].db
    before = db.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    source["checkpoint"].close()
    reopened = sqlite3.connect(source["checkpoint"].path)
    try:
        result = v.claim_guard(source["checkpoint"].path, None, {99: 10})
        assert result["99"]["pending"]
        assert reopened.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == [tuple(r) for r in before]
    finally:
        reopened.close()


def test_untrusted_or_linked_work_store_cannot_release_hold(source, tmp_path):
    source["checkpoint"].path.chmod(0o666)
    with pytest.raises(PermissionError, match="STORE_CUSTODY"):
        validate(source, source["policy"], EMPTY)
    source["checkpoint"].path.chmod(0o600)
    linked = tmp_path / "alias.sqlite3"
    linked.symlink_to(source["checkpoint"].path)
    with pytest.raises(PermissionError, match="STORE_CUSTODY"):
        v.claim_guard(linked, None, {99: 10})


@pytest.mark.parametrize("extra", ["wider", "subset", "indefinite", "future"])
def test_exact_finite_approval_cannot_hide_runtime_per_capability_ambiguity(source, extra):
    enabled = ready(source)
    value = replace(source["approval"], approval_id="conflicting")
    if extra == "wider":
        value = replace(value, allowed_capabilities=(*value.allowed_capabilities, "service.ticket.update"))
    elif extra == "subset":
        value = replace(value, allowed_capabilities=("service.ticket.note.create",))
    elif extra == "indefinite":
        value = replace(value, expires_at=None)
    else:
        value = replace(value, approved_at=NOW+timedelta(seconds=1))
    source["promotion"].put(value)
    with pytest.raises(PermissionError, match="PROMOTION_AMBIGUOUS"):
        validate(source, source["policy"], enabled)


@pytest.mark.parametrize("field,value", [
    ("run_id", "changed-run"), ("client_id", "11"), ("playbook_version", "changed-version"),
    ("target_id", "100"), ("document_fingerprint", "0"*64), ("step_id", "not-a-step"),
    ("terminal_step_id", "not-complete"), ("verification_step_id", "not-verification"),
    ("intent_fingerprint", "0"*64), ("evidence_sha256", "0"*64),
])
def test_atomic_original_completion_binding_detects_row_scope_or_verifier_tampering(source, field, value):
    checkpoint(source, state="verified", terminal="complete")
    db = source["checkpoint"].db
    db.execute("UPDATE json_mutation_checkpoints SET " + field + "=?", (value,))
    row = dict(db.execute("SELECT * FROM json_mutation_checkpoints").fetchone())
    assert v._settled_mutation(row, source["registry"]) is False
    target, client = int(row["target_id"]), int(row["client_id"])
    result = v.claim_guard(source["checkpoint"].path, None, {target: client}, registry=source["registry"])
    assert result[str(target)]["pending"] is True


def test_interrupted_atomic_completion_keeps_original_claim_and_no_release_proof(source):
    plan, document, receipt = checkpoint(source)
    db = source["checkpoint"].db
    original = dict(db.execute("SELECT * FROM json_mutation_checkpoints").fetchone())
    db.execute("CREATE TRIGGER reject_completion BEFORE UPDATE ON json_mutation_checkpoints "
               "BEGIN SELECT RAISE(ABORT,'synthetic receipt failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="synthetic"):
        source["checkpoint"].complete(plan, document=document, evidence=receipt)
    assert dict(db.execute("SELECT * FROM json_mutation_checkpoints").fetchone()) == original
    assert original["state"] == "indeterminate" and original["verified_scope_sha256"] is None
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        validate(source, source["policy"], EMPTY)


def test_completed_scope_survives_reopen_without_revealing_original_note_text(source):
    checkpoint(source, state="verified", terminal="complete")
    row = dict(source["checkpoint"].db.execute("SELECT * FROM json_mutation_checkpoints").fetchone())
    assert len(row["verified_scope_sha256"]) == 64
    assert row["pending_note_intent_json"] is None
    assert v._settled_mutation(row, source["registry"])
    result = validate(source, source["policy"], EMPTY)
    assert result["claim_guard"]["99"]["pending"] is False
    source["checkpoint"].db.execute("UPDATE json_mutation_checkpoints SET verified_scope_sha256=NULL")
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        validate(source, source["policy"], EMPTY)


@pytest.mark.parametrize("consumer", v.CONSUMERS)
def test_actual_fixed_probe_uses_shared_parser_and_real_readonly_stores(source, monkeypatch, capsys, consumer):
    import io
    import os
    import sys
    from tools.owner_objective_external_json_policy import _SELECTION_CODE
    paths = {"REGISTRY": source["registry"].path, "PROMOTIONS": source["promotion"].path,
             "WORK": source["checkpoint"].path, "QUESTIONS": source["checkpoint"].path.with_name("absent-questions.sqlite3"),
             "POLICY": source["checkpoint"].path.with_name("root-selection.json")}
    for key, value in paths.items():
        monkeypatch.setattr(v, key, value)
    for key, value in {
        "JASON_JSON_PLAYBOOK_DB": paths["REGISTRY"], "JASON_AUTONOMY_PROMOTION_DB": paths["PROMOTIONS"],
        "JASON_AUTONOMY_WORKER_DB": paths["WORK"], "JASON_REGISTERED_JSON_SHADOW_POLICY": paths["POLICY"],
        "JASON_TICKET_WORKER_HOSTING": "external", "JASON_AUTONOMY_WORKER_ENABLED": "true",
    }.items():
        monkeypatch.setenv(key, str(value))
    raw = v.canonical(dict(before=EMPTY, after=source["policy"]))
    monkeypatch.setattr(sys, "argv", ["fixed-probe", consumer])
    monkeypatch.setattr(sys, "stdin", __import__("types").SimpleNamespace(buffer=io.BytesIO(raw)))
    before = source["registry"].generation()
    exec(compile(_SELECTION_CODE, "<fixed-external-consumer-probe>", "exec"), {})
    result = json.loads(capsys.readouterr().out)
    assert result["selection_after"]["ticket_holds"] == {"99": 10}
    assert result["authority_bindings"] == []
    assert source["registry"].generation() == before and source["promotion"].list_all() == ()


def test_old_reader_compatibility_never_fakes_a_historical_publication_scope(tmp_path):
    from test_json_governed_mutation_bridge import build, execute, close
    parts = build(tmp_path)
    try:
        document, plan, _, _, provider, _, _, store = parts
        execute(parts)
        assert len(provider.calls) == 1
        assert store.existing_claim(plan, document=document)["verified_scope_sha256"]
        store.db.execute("UPDATE json_mutation_checkpoints SET verified_scope_sha256=NULL")
        # Existing exact-original-plan readers retain compatibility. Publication
        # still cannot reconstruct the omitted old scope from a caller flag.
        assert store.existing_claim(plan, document=document)["state"] == "verified"
        from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
        registry = SQLitePlaybookRegistry(tmp_path / "historical-registry.sqlite3")
        try:
            registry.stage(document.payload, actor="synthetic-owner")
            row = dict(store.db.execute("SELECT * FROM json_mutation_checkpoints").fetchone())
            assert not v._settled_mutation(row, registry)
        finally:
            registry.close()
    finally:
        close(parts)


@pytest.mark.parametrize("state", ["pending", "awaiting_reply", "resumed"])
def test_question_state_or_timestamp_never_substitutes_for_original_json_completion(source, tmp_path, state):
    from jason_runtime.client_information_requests import SQLiteClientQuestionLedger
    path = tmp_path/"client-questions.sqlite3"
    ledger = SQLiteClientQuestionLedger(path, clock=lambda: NOW)
    try:
        assert ledger.reserve(ticket_id=99, ticket_number="SYNTHETIC", company_id=10,
            contact_id=7, contact_email="private@example.invalid", question_id="diagnostic-question",
            evidence_hash="e"*64, baseline_notification_id=0)
        # A historical/foreign JSON marker and resumed timestamp are not the
        # original exact delivery/readback/continuation proof.
        ledger.db.execute("UPDATE client_question_requests SET json_binding_json=?,state=?,resumed_at=?",
                          ('{"historical_unverified_binding":true}', state, NOW.isoformat()))
    finally:
        ledger.close()
    with pytest.raises(PermissionError, match="ORIGINAL_JSON_CLAIM_UNRESOLVED"):
        v.validate_transition(v.canonical(source["policy"]), v.canonical(EMPTY),
            registry=source["registry"], promotion_db=source["promotion"].path,
            work_db=source["checkpoint"].path, question_db=path, now=NOW)
    assert path.exists()
