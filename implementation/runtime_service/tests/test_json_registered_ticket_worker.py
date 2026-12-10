"""Normal worker and retained handoff recovery with private real authority stores.

Only provider transport is synthetic. The current registry, promotion checks,
request factory, guarded ports, interpreter and durable checkpoints are real.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from autonomous_remediation.playbook_ticket_evidence import MANAGED_NOTE_TITLE
from autonomous_remediation.test_autonomous_observe_principal import _capability as read_definition
from autonomous_remediation.test_autonomous_principal import capability as write_definition
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.identity_authority import AuthorityGrant, IdentityAuthorityService, IdentityRecord, PermissionMode
from kernel.identity_authority.repositories import (
    InMemoryApprovalRepository, InMemoryAuthorityGrantRepository, InMemoryIdentityRepository,
)
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from jason_runtime.autonomy_worker_runtime import (
    OperationalAutonomyMaintenance, SQLiteOperationalWorkStore,
)
from jason_runtime.json_governed_mutation_bridge import SQLiteJsonMutationCheckpoint
from jason_runtime.json_handoff_worker import unsupported_handoff_binding
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from jason_runtime.json_registered_ticket_worker import RegisteredJsonTicketDispatcher
from implementation.runtime_service.tests.test_autonomy_worker_runtime import Actions, Reads, candidate
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import Queue, publish

ROOT = Path(__file__).resolve().parents[3]
PLAYBOOK = "unsupported_triage_human_review"
TARGET = 143305
CLIENT = "777"
BODY = "JASON READ-ONLY INVESTIGATION\nSynthetic verified investigation; technician review required."


class Audit:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append((kind, payload))


@pytest.fixture
def handoff_case(tmp_path):
    cases = []

    def create(*, active=True, enabled=True, in_queue=True):
        root = tmp_path / str(len(cases))
        root.mkdir(mode=0o700)
        c = SimpleNamespace(root=root, now=datetime.now(timezone.utc),
            requests=[], after_read=None, after_action=None, commit=True, crash=False,
            verification=True, mismatch=False, legacy_actions=Actions(), audit=Audit())
        cases.append(c)
        c.document = validate_playbook_document(json.loads(
            (ROOT/"docs/playbooks/json/migration/candidates/unsupported_triage_human_review.v1.json").read_text()))
        c.registry = SQLitePlaybookRegistry(root/"registry.sqlite3")
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if active:
            c.registry.activate(PLAYBOOK, c.document.version, actor="synthetic-owner",
                expected_fingerprint=c.document.fingerprint)
        c.row = {"playbook_id": PLAYBOOK, "version": c.document.version,
            "fingerprint": c.document.fingerprint, "client_id": CLIENT, "target_id": str(TARGET),
            "allowed_read_capabilities": ["service.ticket.search", "service.ticket.notes.search"],
            "enabled": enabled, "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true"}}
        c.policy = ReviewedShadowPolicyFile(root/"selection.json", trusted_uid=os.geteuid())
        publish(c.policy.path, [c.row])
        c.promotion = SQLitePlaybookAutonomyApprovalStore(root/"promotion.sqlite3")
        c.promotion.put(PlaybookAutonomyApproval(
            approval_id="synthetic-exact", playbook_id=PLAYBOOK,
            playbook_version=c.document.version, policy_id="playbook-autonomy:"+PLAYBOOK,
            allowed_capabilities=("service.ticket.update",), approved_by="synthetic-owner",
            approved_at=c.now-timedelta(minutes=1), expires_at=c.now+timedelta(hours=1)))
        c.identities = InMemoryIdentityRepository()
        c.grants = InMemoryAuthorityGrantRepository()
        approvals = InMemoryApprovalRepository()
        c.identities.put(IdentityRecord("jason-autonomy-worker", "service", "aot"))
        capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
        for name in ("service.ticket.search", "service.ticket.notes.search", "service.ticket.update"):
            writing = name == "service.ticket.update"
            definition = write_definition() if writing else read_definition()
            capabilities.register(replace(definition, capability_name=name, client_isolation_required=True))
            c.grants.put(AuthorityGrant(
                grant_id="synthetic-"+name, subject_id="jason-autonomy-worker", capability=name,
                organization_id="aot", client_id=CLIENT,
                permission=PermissionMode.EXECUTE if writing else PermissionMode.OBSERVE,
                approval_required=writing))
        c.authority = IdentityAuthorityService(identities=c.identities, grants=c.grants, approvals=approvals)
        ledger = SQLiteGovernedExecutionLedger(str(root/"execution.sqlite3"))
        ledger.initialize()
        c.factory = AutonomousRequestFactory(principal=AutonomousPrincipal(), authority=c.authority,
            capabilities=capabilities, approvals=approvals, execution_ledger=ledger,
            promotion_store=c.promotion)
        c.ticket = {"id": TARGET, "companyID": int(CLIENT), "ticketNumber": "SYNTHETIC-143305",
            "queueID": 101, "status": 8, "assignedResourceID": 9001,
            "title": "Unsupported isolated fixture", "description": "Synthetic description",
            "configurationItemID": 123, "source": 2}
        item = replace(candidate(), resource_id=str(TARGET), source_queue="Jason",
            owned_by_jason=True, source_version="synthetic-source-v1",
            context={**c.ticket, "_jason_source_status_label": "In Progress",
                     "_jason_assigned_elsewhere": False})
        c.queue = Queue(item) if in_queue else Queue()
        c.work = SQLiteOperationalWorkStore(root/"work.sqlite3")
        c.work.record_unsupported_triage(ticket_id=TARGET, ticket_number=c.ticket["ticketNumber"],
            source_version=item.source_version, category="unsupported", state="needs_human_review",
            evidence={"company_verified": True, "note_draft": BODY},
            next_step="Technician review", attempts=0, checked_at=c.now.isoformat(),
            next_due_at=(c.now+timedelta(hours=1)).isoformat())
        c.work.remember_note_fingerprint(TARGET, "unsupported_readonly_triage_note",
            MANAGED_NOTE_TITLE, sha256(BODY.encode()).hexdigest())
        c.notes = [{"title": MANAGED_NOTE_TITLE, "description": BODY}]
        c.tickets = {TARGET: c.ticket}
        c.notes_by_ticket = {TARGET: c.notes}

        class Transport:
            def execute(self, request):
                c.requests.append(request)
                assert request.client_id == CLIENT
                assert request.principal_id == "jason-autonomy-worker"
                if request.permission_mode == "observe":
                    if request.capability_name == "service.ticket.search":
                        target = request.arguments["resource_id"]
                        assert target in c.tickets and request.arguments == {"resource_id": target, "page_size": 2}
                        record = {**c.tickets[target]}
                        if c.mismatch:
                            record["companyID"] = 888
                        data = {"items": [record],
                            "pageDetails": {"count": 1, "requestCount": 2},
                            "jasonPagination": {"itemCount": 1, "pagesFetched": 1,
                                "requestedMaxRecords": 2, "requestedLimitSatisfied": False}}
                    else:
                        assert request.capability_name == "service.ticket.notes.search"
                        target = request.arguments["ticket_id"]
                        assert target in c.tickets and request.arguments == {"ticket_id": target}
                        data = {"items": [dict(note) for note in c.notes_by_ticket[target]]}
                    result = SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-autotask",
                        execution_id=request.execution_id, correlation_id=request.correlation_id,
                        capability_name=request.capability_name, reason_codes=(), error_code=None,
                        output={"data": data})
                    callback, c.after_read = c.after_read, None
                    if callback:
                        callback()
                    return result
                assert request.permission_mode == "execute" and request.approval_present
                assert request.capability_name == "service.ticket.update"
                target = request.arguments["payload"]["id"]
                assert target in c.tickets and request.arguments == {"payload": {
                    "id": target, "queueID": "Help Desk I", "status": "Human Review"}}
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                if c.commit:
                    c.tickets[target].update(queueID=29682833, status=37)
                callback, c.after_action = c.after_action, None
                if callback:
                    callback()
                if c.crash:
                    raise RuntimeError("synthetic lost provider response")
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"), error_code=None,
                    reason_codes=(), output={"data": {"jasonVerification": {
                        "readbackVerified": c.verification,
                        "verifiedFields": ["queueID", "status"] if c.verification else []}}})

        c.transport = Transport()
        c.new_dispatcher = lambda: RegisteredJsonTicketDispatcher(
            policy=c.policy, registry_path=root/"registry.sqlite3", request_factory=c.factory,
            orchestrator=c.transport, promotion_store=c.promotion,
            bindings=(unsupported_handoff_binding(),), clock=lambda: c.now)
        c.dispatcher = c.new_dispatcher()

        def worker():
            ticks = count(0, 31)
            return OperationalAutonomyMaintenance(queue_source=c.queue, reads=Reads(),
                actions=c.legacy_actions, store=c.work, promotion_store=c.promotion,
                interval_seconds=30, monotonic=lambda: next(ticks), audit=c.audit,
                legacy_ticket_holds=c.policy.legacy_ticket_holds,
                registered_ticket_dispatcher=c.dispatcher)
        c.new_worker = worker
        c.worker = worker()
        return c

    yield create
    for c in reversed(cases):
        c.registry.close()
        c.work.close()
        c.promotion.close()


def writes(c):
    return [request for request in c.requests if request.permission_mode == "execute"]


def status(c):
    events = [data for kind, data in c.audit.events if kind == "registered_ticket.json.sync"]
    return events[-1]["bindings"][0]["status"]


def checkpoint_rows(c):
    checkpoint = SQLiteJsonMutationCheckpoint(c.work.path)
    try:
        return [dict(row) for row in checkpoint.db.execute("SELECT * FROM json_mutation_checkpoints")]
    finally:
        checkpoint.close()


def test_normal_tick_executes_selected_graph_with_real_authority_and_fresh_readback(handoff_case):
    c = handoff_case()
    c.worker.tick()
    assert status(c) == "verified"
    assert len(writes(c)) == 1 and not c.legacy_actions.calls
    row, = checkpoint_rows(c)
    assert row["state"] == "verified"
    assert row["verification_step_id"] == "readback"
    assert row["terminal_step_id"] == "handoff_complete"
    assert row["pending_handoff_intent_json"] is None
    assert c.ticket["queueID"] == 29682833 and c.ticket["status"] == 37
    c.queue = Queue()
    c.dispatcher = c.new_dispatcher()
    c.new_worker().tick()
    assert status(c) == "verified" and len(writes(c)) == 1


@pytest.mark.parametrize("active,enabled,in_queue,expected", [
    (False, True, True, "inactive"),
    (True, False, True, "disabled"),
    (True, True, False, "not_in_current_queue"),
])
def test_missing_activation_enablement_or_current_queue_never_executes(
        handoff_case, active, enabled, in_queue, expected):
    c = handoff_case(active=active, enabled=enabled, in_queue=in_queue)
    c.worker.tick()
    assert status(c) == expected and not c.requests and not c.legacy_actions.calls


@pytest.mark.parametrize("unbound_playbook_id", (
    "backupiq_endpoint_backup",  # Existing out-of-target sentinel.
    "client_information_request", "low_disk_space",
    "unexpected_shutdown", "vulscan_missing_patch",
))
def test_unknown_binding_stays_held_and_explicitly_unavailable(handoff_case, unbound_playbook_id):
    c = handoff_case()
    c.row["playbook_id"] = unbound_playbook_id
    publish(c.policy.path, [c.row])
    c.worker.tick()
    assert status(c) == "binding_unavailable" and not c.requests and not c.legacy_actions.calls


@pytest.mark.parametrize("failure", [
    "note_provenance", "triage_version", "triage_company", "note_body", "note_duplicate",
    "current_company", "current_title", "foreign_queue", "foreign_owner", "legacy_pending",
])
def test_initial_evidence_failure_never_creates_action_claim(handoff_case, failure):
    c = handoff_case()
    if failure == "note_provenance":
        c.work.remember_note_fingerprint(TARGET, "unsupported_readonly_triage_note", MANAGED_NOTE_TITLE, "bad")
    elif failure == "triage_version":
        c.work._connection.execute("UPDATE autonomy_unsupported_triage SET source_version='stale'")
        c.work._connection.commit()
    elif failure == "triage_company":
        row = c.work.unsupported_triage(TARGET)
        c.work._connection.execute("UPDATE autonomy_unsupported_triage SET evidence_json=?",
            (json.dumps({**row["evidence"], "company_verified": False}),))
        c.work._connection.commit()
    elif failure == "note_body":
        c.notes[0]["description"] = "changed"
    elif failure == "note_duplicate":
        c.notes.append(dict(c.notes[0]))
    elif failure == "current_company":
        c.mismatch = True
    elif failure == "current_title":
        c.ticket["title"] = "Human changed current ticket"
    elif failure in {"foreign_queue", "foreign_owner"}:
        current = c.queue.reconcile_candidates()[0]
        c.queue = Queue(replace(current, source_queue="Help Desk I") if failure == "foreign_queue"
                        else replace(current, owned_by_jason=False))
        c.worker = c.new_worker()
    else:
        c.work.record_unsupported_handoff_delivery(ticket_id=TARGET, note_fingerprint="synthetic",
            state="retry_pending", attempts=1, next_due_at=c.now.isoformat(), last_error="unknown")
    c.worker.tick()
    assert status(c) in {"failed_closed", "legacy_handoff_requires_review"}
    assert not writes(c) and not checkpoint_rows(c) and not c.legacy_actions.calls


@pytest.mark.parametrize("change", ["disabled", "retired", "promotion_revoked", "execute_grant_revoked"])
def test_scope_or_authority_change_during_read_never_calls_action_provider(handoff_case, change):
    c = handoff_case()
    def drift():
        if change == "disabled":
            publish(c.policy.path, [{**c.row, "enabled": False}])
        elif change == "retired":
            c.registry.retire(PLAYBOOK, actor="synthetic-owner")
        elif change == "promotion_revoked":
            c.promotion.revoke("synthetic-exact", revoked_by="synthetic-owner")
        else:
            c.grants.revoke("synthetic-service.ticket.update")
    c.after_read = drift
    c.worker.tick()
    assert not writes(c) and not c.legacy_actions.calls


@pytest.mark.parametrize("commit", [True, False])
def test_process_restart_recovers_original_claim_without_redispatch(handoff_case, commit):
    c = handoff_case()
    c.commit, c.crash = commit, True
    c.worker.tick()
    assert status(c) == "indeterminate" and len(writes(c)) == 1
    row, = checkpoint_rows(c)
    assert row["pending_handoff_intent_json"] and row["state"] == "indeterminate"
    c.queue = Queue()
    c.dispatcher = c.new_dispatcher()
    c.new_worker().tick()
    assert len(writes(c)) == 1
    assert status(c) == ("verified" if commit else "indeterminate")


def test_pending_read_only_recovery_survives_revoked_execute_promotion(handoff_case):
    c = handoff_case()
    c.crash = True
    c.worker.tick()
    c.promotion.revoke("synthetic-exact", revoked_by="synthetic-owner")
    c.queue = Queue()
    c.new_worker().tick()
    assert status(c) == "verified" and len(writes(c)) == 1
    # Revocation never authorizes a fresh action or diagnostic plan.
    fresh = handoff_case()
    fresh.promotion.revoke("synthetic-exact", revoked_by="synthetic-owner")
    fresh.worker.tick()
    assert status(fresh) == "failed_closed" and not fresh.requests


def test_recovery_requires_current_observe_grant_and_exact_retained_intent(handoff_case):
    c = handoff_case()
    c.crash = True
    c.worker.tick()
    c.grants.revoke("synthetic-service.ticket.search")
    c.new_worker().tick()
    assert status(c) == "failed_closed" and len(writes(c)) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"
    c.work._connection.execute("UPDATE json_mutation_checkpoints SET pending_handoff_intent_json='{}'")
    c.work._connection.commit()
    c.new_worker().tick()
    assert status(c) == "failed_closed" and len(writes(c)) == 1


def test_changed_review_cannot_retarget_pending_action(handoff_case):
    c = handoff_case()
    c.crash = True
    c.worker.tick()
    c.registry.retire(PLAYBOOK, actor="synthetic-owner")
    c.registry.activate(PLAYBOOK, c.document.version, actor="synthetic-owner-new-activation",
        expected_fingerprint=c.document.fingerprint)
    c.new_worker().tick()
    assert status(c) == "failed_closed" and len(writes(c)) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"


def test_actual_composition_uses_shared_factory_and_existing_cadence(handoff_case, monkeypatch):
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    from jason_runtime.json_registered_ticket_worker import default_registered_ticket_bindings
    import jason_runtime.json_registered_shadow as selection_module
    c = handoff_case()
    policy_type = ReviewedShadowPolicyFile
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path: policy_type(path, trusted_uid=os.geteuid()))
    composed = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.authority, capabilities=c.factory.capabilities,
        approvals=c.factory.approvals, execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport, work_db=c.work.path, promotion_db=c.promotion.path,
        targeted_wake_db=c.root/"wakes.sqlite3", registered_policy_path=c.policy.path,
        registered_registry_path=c.root/"registry.sqlite3", audit=c.audit, interval_seconds=30)
    targeted, worker = composed.services
    try:
        assert set(worker.registered_ticket_dispatcher.bindings) == {
            binding.playbook_id for binding in default_registered_ticket_bindings()}
        worker.queue_source = c.queue
        worker.tick()
        assert status(c) == "verified" and len(writes(c)) == 1
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


def test_ticket_change_after_initial_read_fails_final_preflight(handoff_case):
    c = handoff_case()
    c.after_read = lambda: c.ticket.update(title="Human changed title after initial proof")
    c.worker.tick()
    assert status(c) == "failed_closed" and not writes(c) and not checkpoint_rows(c)


@pytest.mark.parametrize("field,value", [
    ("evidence_sha256", "not-a-digest"),
    ("verification_step_id", "foreign-verifier"),
    ("terminal_step_id", "foreign-terminal"),
    ("intent_fingerprint", "f"*64),
    ("document_fingerprint", "f"*64),
])
def test_tampered_completed_receipt_is_not_reported_verified(handoff_case, field, value):
    c = handoff_case()
    c.worker.tick()
    c.work._connection.execute("UPDATE json_mutation_checkpoints SET "+field+"=?", (value,))
    c.work._connection.commit()
    c.new_worker().tick()
    assert status(c) == "failed_closed" and len(writes(c)) == 1


def test_deleted_claim_between_recovery_read_and_validation_is_never_reinserted(
        handoff_case, monkeypatch):
    c = handoff_case()
    c.crash = True
    c.worker.tick()
    c.queue = Queue()
    real_read = SQLiteJsonMutationCheckpoint.read
    armed = [True]

    def remove_after_read(checkpoint, plan):
        row = real_read(checkpoint, plan)
        if row and armed[0]:
            armed[0] = False
            checkpoint.db.execute("DELETE FROM json_mutation_checkpoints WHERE run_id=? AND step_id=?",
                                  (plan.run_id, plan.step_id))
        return row

    monkeypatch.setattr(SQLiteJsonMutationCheckpoint, "read", remove_after_read)
    c.new_worker().tick()
    assert not checkpoint_rows(c) and len(writes(c)) == 1
    assert status(c) != "verified"


def test_deleted_claim_during_provider_readback_cannot_be_recreated(handoff_case):
    c = handoff_case()
    c.crash = True
    c.worker.tick()
    def remove():
        c.work._connection.execute("DELETE FROM json_mutation_checkpoints")
        c.work._connection.commit()
    c.after_read = remove
    c.queue = Queue()
    c.new_worker().tick()
    assert not checkpoint_rows(c) and len(writes(c)) == 1
    assert status(c) != "verified"


def test_normal_tick_shares_existing_action_budget_across_selected_targets(handoff_case):
    c = handoff_case()
    other = 143272  # Second exact target declared by the existing pilot document.
    c.tickets[other] = {**c.ticket, "id": other, "ticketNumber": "SYNTHETIC-143272"}
    c.notes_by_ticket[other] = [dict(note) for note in c.notes]
    first = c.queue.reconcile_candidates()[0]
    second = replace(first, resource_id=str(other),
        context={**first.context, **c.tickets[other]})
    c.queue = Queue(first, second)
    c.work.record_unsupported_triage(ticket_id=other,
        ticket_number=c.tickets[other]["ticketNumber"],
        source_version=second.source_version, category="unsupported", state="needs_human_review",
        evidence={"company_verified": True, "note_draft": BODY},
        next_step="Technician review", attempts=0, checked_at=c.now.isoformat(),
        next_due_at=(c.now+timedelta(hours=1)).isoformat())
    c.work.remember_note_fingerprint(other, "unsupported_readonly_triage_note",
        MANAGED_NOTE_TITLE, sha256(BODY.encode()).hexdigest())
    publish(c.policy.path, [c.row, {**c.row, "target_id": str(other)}])
    c.worker = c.new_worker()
    c.worker.max_active_work_items = 1
    c.worker.tick()
    assert len(writes(c)) == 1 and len(checkpoint_rows(c)) == 1
    assert status(c) == "waiting_action_budget"
    # The unstarted target has no indeterminate claim and can progress next tick.
    c.worker.tick()
    assert len(writes(c)) == 2 and len(checkpoint_rows(c)) == 2


def test_zero_action_budget_permits_only_existing_readback_recovery(handoff_case):
    c = handoff_case()
    candidate = c.queue.reconcile_candidates()[0]
    denied = c.dispatcher.sync(work_store=c.work, ticket_id=TARGET,
        candidate=candidate, max_actions=0)
    assert denied["status"] == "waiting_action_budget"
    assert denied["action_attempts"] == 0 and not c.requests and not checkpoint_rows(c)
    c.crash = True
    c.worker.tick()
    recovered = c.dispatcher.sync(work_store=c.work, ticket_id=TARGET,
        candidate=None, max_actions=0)
    assert recovered["status"] == "verified" and recovered["action_attempts"] == 0
    assert len(writes(c)) == 1


def _select_json_revision(c, payload, *, approve):
    """Private registry/policy enrollment; never a production approval."""
    document = validate_playbook_document(payload)
    c.registry.stage(payload, actor="synthetic-json-editor")
    c.registry.activate(PLAYBOOK, document.version, actor="synthetic-owner",
                        expected_fingerprint=document.fingerprint)
    c.row.update(version=document.version, fingerprint=document.fingerprint)
    publish(c.policy.path, [c.row])
    if approve:
        c.promotion.put(PlaybookAutonomyApproval(
            approval_id="synthetic-revision-" + document.version,
            playbook_id=PLAYBOOK, playbook_version=document.version,
            policy_id="playbook-autonomy:" + PLAYBOOK,
            allowed_capabilities=("service.ticket.update",),
            approved_by="synthetic-owner",
            approved_at=c.now - timedelta(minutes=1),
            expires_at=c.now + timedelta(hours=1)))
    return document


def _restricted_json_revision(c):
    payload = json.loads(c.document.canonical_json)
    payload["playbook"]["version"] = "1.0.0-config.1"
    gate, = (step for step in payload["steps"] if step["id"] == "state_gate")
    # This is a workflow eligibility change, not an authority or target change.
    gate["branches"][0]["when"]["value"] = ["read_only_assessed"]
    return payload


def test_json_only_gate_change_and_rollback_use_same_running_worker(handoff_case):
    c = handoff_case()
    original = json.loads(c.document.canonical_json)
    runtime_files = (
        ROOT / "implementation/autonomous_remediation/playbook_runtime.py",
        ROOT / "implementation/runtime_service/src/jason_runtime/json_handoff_worker.py",
        ROOT / "implementation/runtime_service/src/jason_runtime/json_registered_ticket_worker.py",
    )
    code_before = {path: sha256(path.read_bytes()).hexdigest() for path in runtime_files}
    worker, dispatcher = c.worker, c.dispatcher

    revised = _select_json_revision(c, _restricted_json_revision(c), approve=True)
    assert revised.fingerprint != c.document.fingerprint
    worker.tick()
    assert status(c) == "needs_human_review"
    assert not writes(c) and not checkpoint_rows(c)
    assert {r.capability_name for r in c.requests} == {
        "service.ticket.search", "service.ticket.notes.search"}
    assert c.ticket["queueID"] == 101 and c.ticket["status"] == 8

    _select_json_revision(c, original, approve=False)
    worker.tick()
    assert c.worker is worker and c.dispatcher is dispatcher
    assert status(c) == "verified" and len(writes(c)) == 1
    assert c.ticket["queueID"] == 29682833 and c.ticket["status"] == 37
    assert not c.legacy_actions.calls
    assert code_before == {path: sha256(path.read_bytes()).hexdigest() for path in runtime_files}


def test_json_version_selection_cannot_reuse_previous_version_promotion(handoff_case):
    c = handoff_case()
    _select_json_revision(c, _restricted_json_revision(c), approve=False)
    c.worker.tick()
    assert status(c) == "failed_closed"
    assert not writes(c) and not checkpoint_rows(c) and not c.legacy_actions.calls
    assert c.ticket["queueID"] == 101 and c.ticket["status"] == 8
