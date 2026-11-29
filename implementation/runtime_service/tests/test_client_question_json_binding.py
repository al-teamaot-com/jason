"""Private existing-ledger JSON binding and lifecycle, with no worker admission."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_document import validate_playbook_document
from jason_runtime.autonomy_worker_runtime import PlaybookScope
from jason_runtime.client_information_requests import (
    CLIENT_QUESTION_PROFILE_ENV, CLIENT_QUESTION_APPROVED_PROFILE,
    ClientQuestionError, ClientQuestionWorkflow, SQLiteClientQuestionLedger,
    client_question_catalog_digest, load_round1_catalog, render_question,
)
from jason_runtime.client_question_binding import (
    ClientQuestionBindingError, ClientQuestionJsonBinding, JsonQuestionRunIdentity,
)
from jason_runtime.json_client_question_plan import bind_client_question_run, JsonClientQuestionBoundaryError
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from test_client_information_requests_engine import FakeReads, FakeActions, TICKET, CONTACT, EVIDENCE


NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
REPO = Path(__file__).resolve().parents[3]


def materials():
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/client_information_request.v1.json").read_bytes())
    document = validate_playbook_document(payload)
    policy = dict(schema_version="1.0", organization_id="aot", entries=[dict(
        playbook_id=document.playbook_id, version=document.version, fingerprint=document.fingerprint,
        client_id="42", target_id="1001", enabled=True,
        allowed_read_capabilities=["service.ticket.read", "service.contact.read",
            "service.ticket.notes.search", "service.notification.history.search"],
        selector_context=dict(target_type="ticket", legacy_ticket_hold="true"))])
    return payload, document, policy


def bind(document, policy, *, origin=True):
    entry, = ReviewedShadowPolicyFile.parse_bytes(json.dumps(policy).encode())
    prior = (JsonQuestionRunIdentity(playbook_id="unconnected_origin", version="1.0.0",
        fingerprint="1" * 64, activation_actor="private-origin-owner", activation_at=NOW.isoformat(),
        run_id="private-origin-run", step_id="missing_error") if origin else None)
    return bind_client_question_run(document=document, entry=entry,
        activation_identity=("private-question-owner", NOW.isoformat()), run_id="private-question-run",
        origin=prior, origin_resume_step="resume_diagnostic" if prior else None)


@pytest.fixture
def bound(tmp_path, monkeypatch):
    monkeypatch.setenv(CLIENT_QUESTION_PROFILE_ENV, CLIENT_QUESTION_APPROVED_PROFILE)
    _, document, policy = materials()
    binding = bind(document, policy)
    reads = FakeReads(); actions = FakeActions(reads)
    clock = [NOW]; current = [binding]; promoted = [True]; checks = []
    ledger = SQLiteClientQuestionLedger(tmp_path / "client-questions.sqlite3", clock=lambda: clock[0])
    scope = PlaybookScope(playbook_id=binding.run.playbook_id, playbook_version=binding.run.version,
        policy_id="playbook-autonomy:client_information_request",
        required_action_capabilities=("service.ticket.client.notification.create",))
    def guard():
        checks.append(current[0])
        if current[0] != binding:
            raise ClientQuestionError("PRIVATE_CURRENT_BINDING_CHANGED")
    def workflow(**changes):
        values = dict(reads=reads, actions=actions, ledger=ledger, scope=scope,
            scope_is_promoted=lambda: promoted[0], json_binding=binding, require_current_binding=guard)
        values.update(changes)
        return ClientQuestionWorkflow(**values)
    service = workflow()
    value = SimpleNamespace(binding=binding, reads=reads, actions=actions, clock=clock, current=current,
        promoted=promoted, checks=checks, ledger=ledger, scope=scope, service=service, workflow=workflow)
    yield value
    ledger.close()


def request(service, **changes):
    values = dict(ticket_id=1001, question_id="JQ-017", missing_fact_code="error_text_missing",
        evidence_hash=EVIDENCE, corroborated=True, resume_phase="resume_diagnostic")
    values.update(changes)
    return service.request(**values)


def row(f):
    return f.ledger.find(1001, "JQ-017", EVIDENCE)


def observed_notification(f, *, reply=False):
    f.reads.history.append(dict(id=10, ticketID=1001, companyID=42,
        recipientEmailAddress=CONTACT["emailAddress"],
        templateName="Ticket - Update ticket notification 12082024",
        notificationSentTime="2026-11-29T12:00:01Z"))
    if reply:
        f.reads.notes.append(dict(id=201, ticketID=1001, createdByContactID=88,
                                 description="The exact error is recorded here."))


def test_original_ledger_retains_exact_json_catalog_recipient_and_activation(bound):
    f = bound
    assert request(f.service) == "delivery_pending"
    record = row(f)
    assert record.json_binding == f.binding
    assert ClientQuestionJsonBinding.decode(record.json_binding_json) == f.binding
    assert record.catalog_sha256 == client_question_catalog_digest(load_round1_catalog())
    assert record.created_at == NOW.isoformat() and len(record.recipient_sha256) == 64
    expected = render_question(load_round1_catalog().by_id("JQ-017"), TICKET["ticketNumber"])
    assert record.body_sha256 == hashlib.sha256(expected.encode()).hexdigest()
    assert f.actions.calls[0][0] == f.scope and len(f.actions.calls) == 1
    assert len(f.checks) >= 2 * len(f.reads.calls)


def test_exact_registry_actor_may_be_a_qualified_principal(bound):
    binding = replace(bound.binding, run=replace(bound.binding.run,
        activation_actor="owner:private@example.invalid"))
    assert ClientQuestionJsonBinding.decode(binding.encoded()) == binding
    with pytest.raises(ClientQuestionBindingError, match="ACTIVATION_ACTOR_REQUIRED"):
        replace(binding.run, activation_actor="owner:private@example.invalid\n")


def test_binding_factory_requires_the_shared_validated_document_type():
    _, document, policy = materials()
    unvalidated = SimpleNamespace(**{name: getattr(document, name) for name in (
        "playbook_id", "version", "fingerprint", "payload", "target_type",
        "autonomy_activation", "capabilities")})
    with pytest.raises(JsonClientQuestionBoundaryError, match="TYPED_JSON_RUN_REQUIRED"):
        bind(unvalidated, policy)


def test_historical_json_reply_marker_never_substitutes_for_delivery_or_resume_proof(bound):
    f = bound; request(f.service); observed_notification(f, reply=True)
    callbacks = []
    result = f.service.reconcile(on_verified_reply=lambda value: callbacks.append(value) or True)
    assert result == ((1001, "JQ-017", "delivery_correlation_unavailable"),)
    assert row(f).state == "delivery_pending" and row(f).reply_note_id == 0
    assert row(f).resumed_at == "" and callbacks == []
    # A historical state written under the previous weak history check is
    # still not an exact provider receipt or originating continuation.
    f.ledger.transition(row(f), "awaiting_reply")
    f.ledger.transition(row(f), "reply_verified", reply_note_id=201)
    with pytest.raises(ClientQuestionError, match="JSON_ORIGIN_RESUME_UNAVAILABLE"):
        f.ledger.transition(row(f), "resumed")
    assert f.service.reconcile(on_verified_reply=lambda _: True) == result
    assert len(f.actions.calls) == 1


def test_unknown_origin_is_retained_and_visible_without_inventing_a_resume_port(bound):
    f = bound
    binding = replace(f.binding, origin=None, origin_resume_step=None)
    service = f.workflow(json_binding=binding, require_current_binding=lambda: None)
    request(service, resume_phase=""); observed_notification(f, reply=True)
    assert service.reconcile(on_verified_reply=lambda _: pytest.fail("legacy resume called")) == (
        (1001, "JQ-017", "delivery_correlation_unavailable"),)
    assert row(f).json_binding.origin is None and row(f).state == "delivery_pending"


def test_committed_provider_write_with_lost_response_recovers_after_execute_expiry_without_replay(bound, monkeypatch):
    f = bound; original = f.actions.execute
    def lose_response(*args):
        original(*args)
        raise TimeoutError("private lost response after provider effect")
    f.actions.execute = lose_response
    with pytest.raises(TimeoutError): request(f.service)
    assert row(f).state == "send_uncertain" and len(f.actions.calls) == 1
    f.promoted[0] = False
    monkeypatch.delenv(CLIENT_QUESTION_PROFILE_ENV)
    observed_notification(f)
    restarted = f.workflow()
    assert restarted.reconcile() == ((1001, "JQ-017", "delivery_correlation_unavailable"),)
    assert row(f).state == "delivery_pending" and len(f.actions.calls) == 1
    assert restarted.reconcile() == ((1001, "JQ-017", "delivery_correlation_unavailable"),)
    with pytest.raises(ClientQuestionError, match="PROFILE_DISABLED"): request(restarted)
    assert len(f.actions.calls) == 1


def test_uncertain_send_without_effect_stays_held_and_never_retries(bound):
    f = bound; f.actions.fail_before_write = True
    with pytest.raises(TimeoutError): request(f.service)
    for _ in range(3):
        assert f.service.reconcile() == ((1001, "JQ-017", "send_uncertain"),)
    assert request(f.service) == "already_reserved"
    assert len(f.actions.calls) == 1


def test_original_reservation_time_controls_aging_without_reset_or_nag(bound):
    f = bound; f.actions.fail_before_write = True
    with pytest.raises(TimeoutError): request(f.service)
    created = row(f).created_at
    f.clock[0] += timedelta(days=9)
    assert f.service.reconcile() == ((1001, "JQ-017", "send_uncertain"),)
    f.clock[0] += timedelta(days=1)
    assert f.service.reconcile() == ((1001, "JQ-017", "aging_review_required"),)
    assert row(f).state == "aging_review_required" and row(f).created_at == created
    assert f.service.reconcile() == ((1001, "JQ-017", "aging_review_required"),)
    assert request(f.service) == "already_reserved" and len(f.actions.calls) == 1


@pytest.mark.parametrize("defect", ["different_recipient", "old_history", "other_contact_reply"])
def test_delivery_or_reply_identity_mismatch_cannot_advance_to_resume(bound, defect):
    f = bound
    f.reads.history = [dict(id=10, ticketID=1001, companyID=42, recipientEmailAddress=CONTACT["emailAddress"])]
    request(f.service)
    if defect == "different_recipient":
        f.reads.history.append(dict(id=11, ticketID=1001, companyID=42, recipientEmailAddress="different@example.invalid"))
    elif defect == "other_contact_reply":
        f.reads.history.append(dict(id=11, ticketID=1001, companyID=42, recipientEmailAddress=CONTACT["emailAddress"]))
        f.reads.notes.append(dict(id=201, ticketID=1001, createdByContactID=89, description="Other contact reply"))
    result = f.service.reconcile(on_verified_reply=lambda _: pytest.fail("resume called"))
    assert result[0][2] == ("delivery_correlation_unavailable" if defect == "other_contact_reply" else "delivery_pending")
    assert row(f).reply_note_id == 0 and len(f.actions.calls) == 1


@pytest.mark.parametrize("defect", [
    "other_ticket", "missing_ticket", "duplicate_id", "missing_id", "boolean_id", "fractional_id",
    "nonpositive_id", "provider_next_page", "wrong_total", "read_limit", "oversized",
])
def test_incomplete_or_wrong_ticket_timeline_denies_before_reservation(bound, defect):
    f = bound
    note = dict(id=1, ticketID=1001, title="Unrelated note", description="Existing evidence")
    f.reads.notes = [note]
    metadata = {}
    if defect == "other_ticket": note["ticketID"] = 1002
    elif defect == "missing_ticket": del note["ticketID"]
    elif defect == "duplicate_id": f.reads.notes.append({**note, "id": "1"})
    elif defect == "missing_id": del note["id"]
    elif defect == "boolean_id": note["id"] = True
    elif defect == "fractional_id": note["id"] = 1.5
    elif defect == "nonpositive_id": note["id"] = 0
    elif defect == "provider_next_page": metadata = {"pageDetails": {"nextPageUrl": "https://example.invalid/next"}}
    elif defect == "wrong_total": metadata = {"total_count": 2}
    else:
        f.reads.notes = [{**note, "id": ident + 1} for ident in range(100 if defect == "read_limit" else 101)]
    original = f.reads.execute
    def read(capability, arguments):
        output = original(capability, arguments)
        if capability == "service.ticket.notes.search": output["evidence"]["data"].update(metadata)
        return output
    f.reads.execute = read
    with pytest.raises(ClientQuestionError): request(f.service)
    assert f.actions.calls == [] and f.ledger.waiting() == ()


@pytest.mark.parametrize("stage", ["send_readback", "uncertain_recovery", "later_reply"])
@pytest.mark.parametrize("defect", ["other_ticket", "duplicate_id"])
def test_wrong_ticket_or_duplicate_note_never_becomes_an_outbound_or_reply_receipt(bound, stage, defect):
    f = bound
    def corrupt():
        note = f.reads.notes[-1]
        if defect == "other_ticket": note["ticketID"] = 1002
        else: f.reads.notes.append(dict(note))
    if stage == "send_readback":
        original = f.actions.execute
        def action(*args):
            output = original(*args); corrupt(); return output
        f.actions.execute = action
        with pytest.raises(ClientQuestionError): request(f.service)
    elif stage == "uncertain_recovery":
        f.actions.fail_before_write = True
        with pytest.raises(TimeoutError): request(f.service)
        question = load_round1_catalog().by_id("JQ-017")
        f.reads.notes.append(dict(id=200, ticketID=1001, title=question.title,
            description=render_question(question, TICKET["ticketNumber"])))
        corrupt()
    else:
        request(f.service); observed_notification(f, reply=True); corrupt()
    original = row(f)
    assert f.service.reconcile(on_verified_reply=lambda _: pytest.fail("unverified resume")) == (
        (1001, "JQ-017", "reconcile_blocked"),)
    assert row(f) == original and row(f).reply_note_id == 0 and len(f.actions.calls) == 1
    if stage != "later_reply":
        assert row(f).state == "send_uncertain" and row(f).outbound_note_id == 0


@pytest.mark.parametrize("extra", [
    {}, {"templateName": "Unrelated alert"},
    {"templateName": "aot-client-question-jq-017-v1"},
    {"notificationSentTime": None},
    {"deliveryStatus": "failed"},
    {"deliveryStatus": "delivered", "ticketNoteID": 200, "status": "success"},
])
def test_notification_fields_or_invented_status_never_prove_this_question_delivery(bound, extra):
    f = bound; request(f.service); observed_notification(f, reply=True)
    f.reads.history[-1].update(extra)
    assert f.service.reconcile(on_verified_reply=lambda _: pytest.fail("unverified resume")) == (
        (1001, "JQ-017", "delivery_correlation_unavailable"),)
    assert row(f).state == "delivery_pending" and row(f).reply_note_id == 0
    assert len(f.actions.calls) == 1


@pytest.mark.parametrize("defect", ["company", "ticket", "missing_company", "duplicate", "provider_next_page", "wrong_total"])
def test_notification_history_requires_exact_scope_and_complete_unique_timeline(bound, defect):
    f = bound; request(f.service); observed_notification(f)
    history = f.reads.history[-1]; metadata = {}
    if defect == "company": history["companyID"] = 43
    elif defect == "ticket": history["ticketID"] = 1002
    elif defect == "missing_company": del history["companyID"]
    elif defect == "duplicate": f.reads.history.append(dict(history))
    elif defect == "provider_next_page": metadata = {"pageDetails": {"nextPageUrl": "https://example.invalid/next"}}
    else: metadata = {"total_count": 2}
    original = f.reads.execute
    def read(capability, arguments):
        output = original(capability, arguments)
        if capability == "service.notification.history.search": output["evidence"]["data"].update(metadata)
        return output
    f.reads.execute = read
    assert f.service.reconcile() == ((1001, "JQ-017", "reconcile_blocked"),)
    assert row(f).state == "delivery_pending" and row(f).reply_note_id == 0
    assert len(f.actions.calls) == 1


def test_uncorrelated_delivery_ages_without_resend_or_false_reply_verification(bound):
    f = bound; request(f.service); observed_notification(f, reply=True)
    f.clock[0] += timedelta(days=10)
    assert f.service.reconcile() == ((1001, "JQ-017", "aging_review_required"),)
    assert row(f).reply_note_id == 0 and len(f.actions.calls) == 1
    assert f.service.reconcile() == ((1001, "JQ-017", "aging_review_required"),)


@pytest.mark.parametrize("change", ["version", "fingerprint", "activation", "selection", "origin"])
def test_changed_json_binding_cannot_consume_original_pending_record(bound, change):
    f = bound; f.actions.fail_before_write = True
    with pytest.raises(TimeoutError): request(f.service)
    binding = f.binding
    if change == "version": binding = replace(binding, run=replace(binding.run, version="2.0.0"))
    elif change == "fingerprint": binding = replace(binding, run=replace(binding.run, fingerprint="2" * 64))
    elif change == "activation": binding = replace(binding, run=replace(binding.run, activation_at=(NOW + timedelta(seconds=1)).isoformat()))
    elif change == "selection": binding = replace(binding, selection_sha256="2" * 64)
    else: binding = replace(binding, origin=replace(binding.origin, run_id="other-origin"))
    service = f.workflow(json_binding=binding, scope=replace(f.scope, playbook_version=binding.run.version),
                         require_current_binding=lambda: None)
    before = len(f.reads.calls)
    assert service.reconcile() == ((1001, "JQ-017", "original_json_binding_changed"),)
    assert len(f.reads.calls) == before and len(f.actions.calls) == 1
    assert request(service, question_id="JQ-019", missing_fact_code="error_code_missing",
                   evidence_hash="f" * 64) == "already_reserved"
    assert len(f.actions.calls) == 1


def test_legacy_workflow_never_consumes_or_supersedes_json_bound_pending_record(bound):
    f = bound; f.actions.fail_before_write = True
    with pytest.raises(TimeoutError): request(f.service)
    service = f.workflow(json_binding=None, require_current_binding=None)
    before = len(f.reads.calls)
    assert service.reconcile(on_verified_reply=lambda _: pytest.fail("legacy resume called")) == (
        (1001, "JQ-017", "json_binding_required"),)
    assert len(f.reads.calls) == before
    assert request(service, question_id="JQ-019", missing_fact_code="error_code_missing",
                   evidence_hash="f" * 64) == "already_reserved"
    assert len(f.actions.calls) == 1


def test_current_guard_drift_after_read_prevents_reservation_and_action(bound):
    f = bound; original = f.reads.execute
    def drift(*args):
        value = original(*args); f.current[0] = None; return value
    f.reads.execute = drift
    with pytest.raises(ClientQuestionError, match="CURRENT_BINDING_CHANGED"):
        request(f.service)
    assert len(f.reads.calls) == 1 and f.actions.calls == []
    assert f.ledger.waiting() == ()


def test_current_guard_drift_after_action_preserves_uncertain_receipt(bound):
    f = bound; original = f.actions.execute
    def drift(*args):
        value = original(*args); f.current[0] = None; return value
    f.actions.execute = drift
    with pytest.raises(ClientQuestionError, match="CURRENT_BINDING_CHANGED"):
        request(f.service)
    assert row(f).state == "send_uncertain" and len(f.actions.calls) == 1
    assert f.service.reconcile() == ((1001, "JQ-017", "reconcile_blocked"),)


def test_reservation_crash_is_visible_but_readonly_recovery_does_not_send(bound, monkeypatch):
    f = bound; original = f.ledger.transition
    monkeypatch.setattr(f.ledger, "transition", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("private crash")))
    with pytest.raises(RuntimeError, match="private crash"): request(f.service)
    monkeypatch.setattr(f.ledger, "transition", original)
    assert row(f).state == "reserved" and f.actions.calls == []
    before = len(f.reads.calls)
    assert f.service.reconcile() == ((1001, "JQ-017", "reserved_not_started"),)
    assert len(f.reads.calls) == before and f.actions.calls == []


def test_competing_ledger_transition_cannot_overwrite_original_state(bound):
    f = bound; request(f.service); original = row(f)
    second = SQLiteClientQuestionLedger(f.ledger.path, clock=lambda: NOW)
    try:
        second.transition(original, "awaiting_reply")
        with pytest.raises(ClientQuestionError, match="CONCURRENT_TRANSITION"):
            f.ledger.transition(original, "awaiting_reply")
    finally:
        second.close()
    assert row(f).json_binding == f.binding


def test_old_schema_migration_preserves_unbound_history_without_invented_json_proof(tmp_path, monkeypatch):
    path = tmp_path / "legacy-client-questions.sqlite3"
    with sqlite3.connect(path) as old:
        old.execute("""CREATE TABLE client_question_requests (
            ticket_id INTEGER NOT NULL, ticket_number TEXT NOT NULL,
            company_id INTEGER NOT NULL, contact_id INTEGER NOT NULL,
            contact_email TEXT NOT NULL, question_id TEXT NOT NULL,
            evidence_hash TEXT NOT NULL, resume_phase TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL, baseline_notification_id INTEGER NOT NULL DEFAULT 0,
            outbound_note_id INTEGER NOT NULL DEFAULT 0, reply_note_id INTEGER NOT NULL DEFAULT 0,
            resumed_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
            PRIMARY KEY (ticket_id,question_id,evidence_hash))""")
        old.execute("INSERT INTO client_question_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1001, TICKET["ticketNumber"], 42, 88, CONTACT["emailAddress"], "JQ-017", EVIDENCE,
             "old_diagnostic", "awaiting_reply", 8, 200, 0, "", "2026-10-01T12:00:00+00:00"))
    monkeypatch.setenv(CLIENT_QUESTION_PROFILE_ENV, CLIENT_QUESTION_APPROVED_PROFILE)
    _, document, policy = materials()
    binding = bind(document, policy)
    reads = FakeReads(); actions = FakeActions(reads)
    ledger = SQLiteClientQuestionLedger(path, clock=lambda: NOW)
    try:
        original = ledger.find(1001, "JQ-017", EVIDENCE)
        assert original.state == "awaiting_reply" and original.resume_phase == "old_diagnostic"
        assert original.baseline_notification_id == 8 and original.outbound_note_id == 200
        assert original.json_binding is None
        assert (original.json_binding_json, original.recipient_sha256, original.catalog_sha256,
                original.body_sha256, original.created_at) == ("", "", "", "", "")
        assert ledger.db.execute("SELECT updated_at FROM client_question_requests").fetchone()[0] == (
            "2026-10-01T12:00:00+00:00")
        scope = PlaybookScope(playbook_id=binding.run.playbook_id, playbook_version=binding.run.version,
            policy_id="playbook-autonomy:client_information_request",
            required_action_capabilities=("service.ticket.client.notification.create",))
        service = ClientQuestionWorkflow(reads=reads, actions=actions, ledger=ledger, scope=scope,
            scope_is_promoted=lambda: True, json_binding=binding, require_current_binding=lambda: None)
        assert service.reconcile() == ((1001, "JQ-017", "original_json_binding_changed"),)
        assert reads.calls == []
        assert request(service, question_id="JQ-019", missing_fact_code="error_code_missing",
                       evidence_hash="f" * 64) == "already_reserved"
        assert actions.calls == [] and ledger.find(1001, "JQ-017", EVIDENCE) == original
    finally:
        ledger.close()


def test_clock_reversal_cannot_reset_the_original_aging_deadline(bound):
    f = bound; f.actions.fail_before_write = True
    with pytest.raises(TimeoutError): request(f.service)
    original = row(f)
    f.clock[0] = NOW - timedelta(seconds=1)
    assert f.service.reconcile() == ((1001, "JQ-017", "reconcile_blocked"),)
    assert row(f) == original and len(f.actions.calls) == 1


@pytest.mark.parametrize("field,value", [
    ("company_id", 43), ("contact_id", 89), ("contact_email", "other@example.invalid"),
    ("catalog_sha256", "f" * 64), ("body_sha256", "bad"), ("created_at", "unverified"),
])
def test_tampered_original_identity_or_proof_is_not_a_recovery_receipt(bound, field, value):
    f = bound; request(f.service)
    f.ledger.db.execute("UPDATE client_question_requests SET " + field + "=?", (value,))
    with pytest.raises((ClientQuestionError, ClientQuestionBindingError)):
        f.service.reconcile()
    assert len(f.actions.calls) == 1


@pytest.mark.parametrize("defect", ["disabled", "fingerprint", "reads", "context", "aging", "send_step"])
def test_pure_binding_factory_requires_actual_reviewed_document_and_exact_protocol(defect):
    payload, document, policy = materials()
    if defect == "disabled": policy["entries"][0]["enabled"] = False
    elif defect == "fingerprint": policy["entries"][0]["fingerprint"] = "f" * 64
    elif defect == "reads": policy["entries"][0]["allowed_read_capabilities"].pop()
    elif defect == "context": policy["entries"][0]["selector_context"]["freeform"] = "yes"
    else:
        if defect == "aging": payload["state_model"]["aging_review_days"] = 31
        else:
            next(step for step in payload["steps"] if step["id"] == "send_question")["retry"] = {"max_attempts": 2}
        document = validate_playbook_document(payload)
        policy["entries"][0]["fingerprint"] = document.fingerprint
    with pytest.raises((JsonClientQuestionBoundaryError, ValueError)):
        bind(document, policy)
