"""Hardware normal-worker paths with real governed ports and private stores.

Only synthetic provider transport is replaced. The existing worker, immutable
registry, exact selection, finite promotion, request factory, JSON interpreter
and durable mutation checkpoints stay in the execution and recovery path.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.test_autonomous_principal import capability as write_definition
from kernel.identity_authority import AuthorityGrant, PermissionMode
from jason_runtime.json_hardware_worker import hardware_ticket_bindings
from jason_runtime.json_registered_ticket_worker import (
    RegisteredJsonTicketDispatcher, default_registered_ticket_bindings,
)
from implementation.runtime_service.tests.test_json_activity_worker import read_definition
from implementation.runtime_service.tests.test_json_gpt_insights_worker import gpt_case, candidate
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import publish

ROOT = Path(__file__).resolve().parents[3]
POST = "post_error_investigation"
DISK = "disk_bad_block_event_7"
PLAYBOOKS = (POST, DISK)
READS = frozenset({
    "service.ticket.search", "service.ticket.notes.search",
    "service.configuration.read", "endpoint.device.read",
    "endpoint.alert.history.search",
})
WRITES = frozenset({"service.ticket.note.create", "service.ticket.update"})
TITLES = {
    POST: "Jason - Autonomous POST Diagnostic",
    DISK: "Jason - Autonomous Disk Event ID 7 Diagnostic",
}


def alert(playbook, *, uid="fixture-alert-1", ticket="T-HARDWARE", timestamp=100):
    return {
        "alertUid": uid, "ticketNumber": ticket, "timestamp": timestamp,
        "alertSourceInfo": {"deviceUid": "fixture-device-71"},
        "alertContext": (
            {"description": "Power-On-Self-Test: POST errors occurred"}
            if playbook == POST else
            {"code": "7", "description": r"The device, \Device\Harddisk2\DR3, has a bad block."}
        ),
    }


@pytest.fixture
def hardware_case(gpt_case):
    def create(playbook=POST, **kwargs):
        c = gpt_case(**kwargs)
        c.now = datetime.now(timezone.utc)
        c.document = validate_playbook_document(json.loads((ROOT /
            ("docs/playbooks/json/migration/candidates/" + playbook + ".v1.json")).read_text()))
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if kwargs.get("active", True):
            c.registry.activate(playbook, c.document.version, actor="synthetic-owner",
                                expected_fingerprint=c.document.fingerprint)
        c.binding = next(b for b in hardware_ticket_bindings() if b.playbook_id == playbook)
        c.row.update(playbook_id=playbook, version=c.document.version,
            fingerprint=c.document.fingerprint,
            allowed_read_capabilities=sorted(c.binding.read_capabilities))
        c.approval = replace(c.approval, approval_id="synthetic-json-" + playbook,
            playbook_id=playbook, playbook_version=c.document.version,
            policy_id="playbook-autonomy:" + playbook,
            approved_at=c.now-timedelta(minutes=1), expires_at=c.now+timedelta(hours=1),
            allowed_capabilities=tuple(sorted(WRITES)))
        c.promotion.put(c.approval)
        for cap in (c.binding.read_capabilities - READS) | {
                "endpoint.alert.history.search", "service.ticket.update"}:
            definition = write_definition() if cap == "service.ticket.update" else read_definition()
            c.factory.capabilities.register(replace(definition, capability_name=cap,
                                                    client_isolation_required=True))
            c.factory.authority.grants.put(AuthorityGrant(grant_id="synthetic-" + cap,
                subject_id="jason-autonomy-worker", capability=cap, organization_id="aot",
                client_id=kwargs.get("grant_client", "777"),
                permission=PermissionMode.EXECUTE if cap == "service.ticket.update" else PermissionMode.OBSERVE,
                approval_required=cap == "service.ticket.update"))
        c.ticket.update(title=(
            "[Monitor] Power-On-Self-Test: POST errors occurred" if playbook == POST
            else "[Monitor] Event ID 7: disk has a bad block"),
            description="Exact hardware diagnostic requires human review.",
            ticketNumber="T-HARDWARE", lastTrackedModificationDateTime="hardware-v1",
            queueID=101, status=8, assignedResourceID=950)
        c.source_queue, c.source_status = "Jason", "In Progress"
        c.configuration["rmmDeviceAuditHostname"] = "Fixture-PC"
        c.device["device_type"] = "Desktop"
        c.history, c.history_page = [alert(playbook)], {}
        c.audit_data = {
            "attachedDevices": [{"description": "USB mass-storage", "serialNumber": "synthetic"}],
            "logicalDisks": [{"description": "Local Fixed Disk", "diskIdentifier": "C:"}],
        }
        c.after_commit, c.bad_receipt = None, False
        c.history_override, c.audit_override = None, None
        c.owned, c.assigned_elsewhere = True, False
        publish(c.policy.path, [c.row])

        class Provider:
            def execute(self, request):
                c.requests.append(request)
                cap, args = request.capability_name, request.arguments
                assert request.client_id == "777" and request.principal_id == "jason-autonomy-worker"
                if request.permission_mode == "observe":
                    if cap in c.fail_reads:
                        raise TimeoutError("synthetic required evidence unavailable")
                    if cap == "service.ticket.search":
                        assert args == {"resource_id": 321, "page_size": 2}
                        output = {"data": {"items": [deepcopy(c.ticket)],
                            "pageDetails": {"count": 1, "requestCount": 2},
                            "jasonPagination": {"pagesFetched": 1, "itemCount": 1,
                                "requestedMaxRecords": 2, "requestedLimitSatisfied": False}}}
                    elif cap == "service.ticket.notes.search":
                        assert args in ({"ticket_id": 321}, {"ticket_id": "321"})
                        output = {"data": {"items": deepcopy(c.notes), **deepcopy(c.notes_page)}}
                    elif cap == "service.configuration.read":
                        assert args == {"resource_id": 71}
                        output = {"data": {"item": deepcopy(c.configuration)}}
                    elif cap == "endpoint.device.read":
                        assert args == {"resource_id": "fixture-device-71"}
                        output = {"record": deepcopy(c.device)}
                    elif cap == "endpoint.alert.history.search":
                        assert args == {"resource_id": "fixture-device-71"}
                        output = deepcopy(c.history_override) if c.history_override is not None else {
                            "data": {"alerts": deepcopy(c.history), **deepcopy(c.history_page)}}
                    elif cap == "endpoint.audit.read":
                        assert args == {"resource_id": "fixture-device-71"}
                        output = deepcopy(c.audit_override) if c.audit_override is not None else {
                            "data": deepcopy(c.audit_data)}
                    else:
                        raise AssertionError("unexpected governed read: " + cap)
                    response = SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-only",
                        execution_id=request.execution_id,
                        correlation_id="foreign" if c.wrong_correlation else request.correlation_id,
                        capability_name=cap, reason_codes=(), error_code=None, output=output)
                    if c.after_read is not None and c.after_read(request) is not False:
                        c.after_read = None
                    return response
                assert request.permission_mode == "execute" and request.approval_present
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                assert cap in WRITES
                c.writes.append(request)
                payload = deepcopy(args["payload"])
                if cap == "service.ticket.note.create":
                    assert payload["ticketID"] == 321
                    assert payload["title"] == TITLES[playbook]
                    assert payload["noteType"] == 3 and payload["publish"] == 2
                    receipt = {"readbackVerified": True, "ticketNoteId": 41,
                        "creatorResourceId": 950, "impersonatorRecorded": False}
                    if c.commit:
                        c.notes.append({**payload, "id": 41, "creatorResourceID": 950})
                        c.ticket["lastActivityDate"] = "write-" + str(len(c.writes))
                    if c.bad_receipt:
                        receipt["ticketNoteId"] = 999
                else:
                    assert payload == {"id": 321, "queueID": "Help Desk I", "status": "Human Review"}
                    receipt = {"readbackVerified": True, "verifiedFields": ["queueID", "status"]}
                    if c.commit:
                        c.ticket.update(queueID=29682833, status=37)
                if c.after_commit is not None:
                    c.after_commit(request)
                if c.lose_response:
                    raise TimeoutError("synthetic response lost after possible effect")
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                    reason_codes=(), error_code=None, output={"data": {"jasonVerification": receipt}})

        c.transport = Provider()
        c.new_dispatcher = lambda: RegisteredJsonTicketDispatcher(policy=c.policy,
            registry_path=c.root/"registry.sqlite3", request_factory=c.factory,
            orchestrator=c.transport, promotion_store=c.promotion,
            bindings=hardware_ticket_bindings(), clock=lambda: c.now)
        c.dispatcher = c.new_dispatcher()
        c.worker = c.new_worker()

        def tick():
            item = replace(candidate(), resource_id="321", source_queue=c.source_queue,
                owned_by_jason=c.owned,
                source_version=(c.ticket.get("lastTrackedModificationDateTime") or c.ticket["lastActivityDate"]),
                context={**deepcopy(c.ticket), "_jason_source_status_label": c.source_status,
                    "_jason_source_label": c.source_label,
                    "_jason_assigned_elsewhere": c.assigned_elsewhere})
            c.queue.items = (c.queue_override or item,) if c.in_queue else ()
            c.worker.tick()
        c.tick = tick
        return c
    return create


def result(c):
    events = [payload for kind, payload in c.audit.events if kind == "registered_ticket.json.sync"]
    assert events
    return next(row for row in events[-1]["bindings"] if row["playbook_id"] == c.document.playbook_id)


def checkpoints(c):
    exists = c.work_store._connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='json_mutation_checkpoints'").fetchone()
    if exists is None:
        return []
    return [dict(row) for row in c.work_store._connection.execute(
        "SELECT * FROM json_mutation_checkpoints ORDER BY rowid")]


def assert_no_legacy(c):
    assert not c.legacy_actions.calls
    assert c.work_store.get(321) is None


def diagnostic_reads(c):
    return [r for r in c.requests if r.capability_name in {
        "service.configuration.read", "endpoint.device.read",
        "endpoint.alert.history.search", "endpoint.audit.read"}]


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_exact_registered_contract_and_finite_writes(hardware_case, playbook):
    c = hardware_case(playbook)
    assert c.document.version == "1.0.0-migration.3"
    assert c.document.payload["expected_state"]["note_mode"] == "append_history"
    assert c.binding.action_capabilities == WRITES
    assert c.binding.read_capabilities == READS | (
        {"endpoint.audit.read"} if playbook == DISK else set())
    assert c.binding.reads_require_action_promotion is True
    assert playbook in {b.playbook_id for b in default_registered_ticket_bindings()}


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_normal_note_then_exact_handoff_obeys_shared_budget_and_restart(hardware_case, playbook):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create"]
    assert len(c.notes) == 1 and c.ticket["queueID"] == 101 and c.ticket["status"] == 8
    assert checkpoints(c)[0]["state"] == "verified"
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create", "service.ticket.update"]
    assert all(r["state"] == "verified" for r in checkpoints(c))
    assert {(r["step_id"], r["verification_step_id"], r["terminal_step_id"]) for r in checkpoints(c)} == {
        ("create_note", "verify_note", "verified_complete"),
        ("handoff_update", "verify_handoff", "handoff_complete"),
    }
    assert c.ticket["queueID"] == 29682833 and c.ticket["status"] == 37
    assert c.ticket["assignedResourceID"] == 950
    c.in_queue = False
    c.restart()
    c.tick()
    assert len(c.writes) == 2 and len(c.notes) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("missing", ["ci", "offline"])
def test_missing_identity_or_offline_waits_without_effect_or_legacy(hardware_case, playbook, missing):
    c = hardware_case(playbook, with_ci=missing != "ci")
    if missing == "offline":
        c.device["online"] = False
    c.tick()
    assert not c.writes and not c.notes and not checkpoints(c)
    assert not [r for r in c.requests if r.capability_name == "endpoint.alert.history.search"]
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_valid_empty_history_documents_uncertainty_and_hands_off(hardware_case, playbook):
    c = hardware_case(playbook)
    c.history = []
    c.tick()
    assert len(c.notes) == 1
    assert any(r.capability_name == "service.ticket.update" for r in c.writes)
    body = c.notes[0]["description"]
    if playbook == POST:
        assert "HistoricalPOSTAlerts=0" in body and "HistoricalPOSTTickets=0" in body
        assert "diagnostic-only" in body and "closure remains gated" in body
    else:
        assert "No authoritative Event ID 7/bad-block alert" in body
        assert "cannot establish a physical-disk diagnosis" in body
    assert c.ticket["queueID"] == 29682833 and c.ticket["status"] == 37
    assert_no_legacy(c)


@pytest.mark.parametrize("protected_by", ["title", "device"])
def test_post_protected_role_is_preserved_in_diagnostic(hardware_case, protected_by):
    c = hardware_case()
    if protected_by == "title":
        c.ticket["title"] += " - domain controller"
    else:
        c.device["operatingSystem"] = "Windows Server 2022"
    c.tick()
    assert len(c.notes) == 1
    assert "ProtectedRole=Yes" in c.notes[0]["description"]
    assert "requires technician review" in c.notes[0]["description"]
    assert {r.capability_name for r in c.writes} == WRITES
    assert_no_legacy(c)


def test_post_recurrence_is_diagnostic_and_never_clears_alert(hardware_case):
    c = hardware_case()
    c.history.append(alert(POST, uid="fixture-alert-2", ticket="T-EARLIER", timestamp=200))
    c.tick()
    assert "Recurring=Yes" in c.notes[0]["description"]
    assert "HistoricalPOSTAlerts=2" in c.notes[0]["description"]
    assert {r.capability_name for r in c.writes} == WRITES
    assert not any("powershell" in r.capability_name or "resolve" in r.capability_name for r in c.requests)


@pytest.mark.parametrize("nested", [False, True])
def test_event7_exact_ticket_alert_and_audit_do_not_claim_physical_mapping(hardware_case, nested):
    c = hardware_case(DISK)
    c.history.append(alert(DISK, uid="fixture-newer-other-ticket", ticket="T-OTHER", timestamp=200))
    if nested:
        c.audit_data = {"audit": c.audit_data}
    c.tick()
    body = c.notes[0]["description"]
    assert "fixture-alert-1" in body
    assert "HarddiskX=2" in body and "DRX=3" in body
    assert "does not authoritatively map" in body
    assert "did not guess whether the affected disk is internal or removable" in body
    assert {r.capability_name for r in c.writes} == WRITES


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("fault", [
    "ticket_client", "ci_client", "ci_inactive", "ci_hostname",
    "endpoint_uid", "endpoint_client", "endpoint_hostname",
    "alert_uid", "history_not_list", "history_next_page", "history_nested_count",
    "history_negative_count", "history_bool_count", "history_nested_total",
    "foreign_execution", "unowned", "assigned_elsewhere",
])
def test_untrusted_or_ineligible_evidence_never_mutates(hardware_case, playbook, fault):
    c = hardware_case(playbook)
    if fault == "ticket_client": c.ticket["companyID"] = 778
    elif fault == "ci_client": c.configuration["companyID"] = 778
    elif fault == "ci_inactive": c.configuration["isActive"] = False
    elif fault == "ci_hostname": c.configuration["rmmDeviceAuditHostname"] = "Different-PC"
    elif fault == "endpoint_uid": c.device["resource_id"] = "foreign-device"
    elif fault == "endpoint_client": c.device["companyID"] = 778
    elif fault == "endpoint_hostname": c.device["hostname"] = "Different-PC"
    elif fault == "alert_uid": c.history[0]["alertSourceInfo"]["deviceUid"] = "foreign-device"
    elif fault == "history_not_list": c.history_override = {"data": {"alerts": "untrusted"}}
    elif fault == "history_next_page": c.history_page = {"nextPageUrl": "synthetic-next"}
    elif fault == "history_nested_count": c.history_page = {"pageDetails": {"count": 2}}
    elif fault == "history_negative_count": c.history_page = {"pageDetails": {"count": -1}}
    elif fault == "history_bool_count": c.history_page = {"pageDetails": {"count": True}}
    elif fault == "history_nested_total": c.history_page = {"pageDetails": {"totalCount": 2}}
    elif fault == "foreign_execution": c.wrong_correlation = True
    elif fault == "unowned": c.owned = False
    elif fault == "assigned_elsewhere": c.assigned_elsewhere = True
    c.tick()
    assert not c.writes and not c.notes and not checkpoints(c)
    assert_no_legacy(c)


@pytest.mark.parametrize("fault", ["missing_attached", "missing_logical", "invalid_attached"])
def test_event7_incomplete_audit_is_not_accepted_as_physical_evidence(hardware_case, fault):
    c = hardware_case(DISK)
    if fault == "missing_attached": c.audit_data.pop("attachedDevices")
    elif fault == "missing_logical": c.audit_data.pop("logicalDisks")
    else: c.audit_data["attachedDevices"] = "invalid"
    c.tick()
    assert not c.writes and not checkpoints(c)
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("authority", ["revoked", "wrong_version", "draft", "disabled", "wrong_client"])
def test_exact_activation_selection_and_promotion_are_required(hardware_case, playbook, authority):
    c = hardware_case(playbook, active=authority != "draft",
        enabled=authority != "disabled", grant_client="778" if authority == "wrong_client" else "777")
    if authority in {"revoked", "wrong_version"}:
        c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    if authority == "wrong_version":
        c.promotion.put(replace(c.approval, approval_id="synthetic-prior-version",
            playbook_version="1.0.0-migration.2"))
    c.tick()
    assert not c.writes and not checkpoints(c)
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_source_changed_during_diagnostics_denies_original_write(hardware_case, playbook):
    c = hardware_case(playbook)
    def change(request):
        if request.capability_name != "endpoint.alert.history.search": return False
        c.ticket["lastTrackedModificationDateTime"] = "hardware-v2"
        c.ticket["description"] += " Changed by another technician."
    c.after_read = change
    c.tick()
    assert not c.writes and not checkpoints(c)
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("committed", [False, True])
def test_original_note_response_loss_recovers_readonly_without_diagnostic_replay(
        hardware_case, playbook, committed):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 1
    c.commit, c.lose_response = committed, True
    c.tick()
    assert len(c.writes) == 1 and checkpoints(c)[0]["state"] == "indeterminate"
    original_reads = len(diagnostic_reads(c))
    c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    c.in_queue, c.lose_response = False, False
    c.restart()
    c.tick()
    assert len(c.writes) == 1 and len(diagnostic_reads(c)) == original_reads
    assert checkpoints(c)[0]["state"] == ("verified" if committed else "indeterminate")
    assert len(c.notes) == (1 if committed else 0)
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("committed", [False, True])
def test_original_handoff_response_loss_recovers_without_replay(hardware_case, playbook, committed):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 1
    c.tick()
    c.commit, c.lose_response = committed, True
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create", "service.ticket.update"]
    c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    c.in_queue, c.lose_response = False, False
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    handoff = next(r for r in checkpoints(c) if r["capability"] == "service.ticket.update")
    assert handoff["state"] == ("verified" if committed else "indeterminate")
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("tamper", ["body", "creator"])
def test_verified_note_changed_before_handoff_cannot_authorize_ticket_transition(
        hardware_case, playbook, tamper):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 1
    c.tick()
    if tamper == "body": c.notes[0]["description"] += " Foreign edit."
    else: c.notes[0]["creatorResourceID"] = 951
    c.restart()
    c.tick()
    assert len(c.writes) == 1
    assert c.ticket["queueID"] == 101 and c.ticket["status"] == 8
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_actual_composition_installs_hardware_binding_and_governed_factory(hardware_case, monkeypatch, playbook):
    from autonomous_remediation.autonomous_principal import AutonomousRequestFactory
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
    import jason_runtime.json_registered_shadow as selection_module
    c = hardware_case(playbook)
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path: ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.factory.authority, capabilities=c.factory.capabilities,
        approvals=c.factory.approvals, execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport, work_db=c.work_store.path, promotion_db=c.promotion.path,
        targeted_wake_db=c.root/"wakes.sqlite3", registered_policy_path=c.policy.path,
        registered_registry_path=c.root/"registry.sqlite3", audit=c.audit, interval_seconds=30)
    targeted, worker = built.services
    try:
        assert isinstance(worker.registered_ticket_dispatcher.request_factory, AutonomousRequestFactory)
        assert set(PLAYBOOKS).issubset(worker.registered_ticket_dispatcher.bindings)
        worker.queue_source = c.queue
        c.worker = worker
        c.tick()
        assert len(c.notes) == 1
        assert [r.capability_name for r in c.writes] == ["service.ticket.note.create", "service.ticket.update"]
        assert worker.store.get(321) is None and not c.legacy_actions.calls
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_exact_legacy_note_observation_hands_off_without_creating_another_note(hardware_case, playbook):
    original = hardware_case(playbook)
    original.worker.max_active_work_items = 1
    original.tick()
    assert len(original.notes) == 1
    c = hardware_case(playbook)
    c.notes = deepcopy(original.notes)
    body = c.notes[0]["description"]
    c.work_store.remember_note_fingerprint(321, playbook, TITLES[playbook], sha256(body.encode()).hexdigest())
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.update"]
    assert len(c.notes) == 1
    observation = c.work_store._connection.execute("SELECT * FROM json_shadow_runs").fetchone()
    assert observation is not None and observation["status"] == "observation_complete"
    before = dict(observation)
    assert all(r["capability"] == "service.ticket.update" for r in checkpoints(c))
    c.in_queue = False
    c.restart()
    c.tick()
    after = dict(c.work_store._connection.execute("SELECT * FROM json_shadow_runs").fetchone())
    assert after == before and len(c.writes) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("tamper", ["body", "removed"])
def test_pending_handoff_cannot_settle_after_original_note_changes(hardware_case, playbook, tamper):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 1
    c.tick()
    c.lose_response = True
    c.tick()
    assert len(c.writes) == 2
    if tamper == "body": c.notes[0]["description"] += " Foreign edit after handoff."
    else: c.notes.clear()
    c.in_queue, c.lose_response = False, False
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    handoff = next(r for r in checkpoints(c) if r["capability"] == "service.ticket.update")
    assert handoff["state"] == "indeterminate"
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_zero_action_budget_never_claims_fresh_hardware_effect(hardware_case, playbook):
    c = hardware_case(playbook)
    c.worker.max_active_work_items = 0
    c.tick()
    assert not c.writes and not checkpoints(c)
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create"]
    assert checkpoints(c)[0]["state"] == "verified"
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_actual_datto_raw_device_uses_verified_ci_company_without_invented_provider_field(hardware_case, playbook):
    from connectors.datto_rmm.connector import DattoRmmConnector
    c = hardware_case(playbook)
    raw = {"uid": c.device["resource_id"], "hostname": c.device["hostname"],
           "online": True, "operatingSystem": "Windows 11", "device_type": "Desktop"}
    c.device = DattoRmmConnector._normalize_result("datto_rmm.device.get", raw)
    assert c.device == raw and "companyID" not in c.device
    c.worker.max_active_work_items = 1
    c.tick()
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == [
        "service.ticket.note.create", "service.ticket.update"]
    assert result(c)["status"] == "verified"
    assert c.configuration["companyID"] == 777
    assert all(r.client_id == "777" for r in c.requests)
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("hostname_source", ["rmm_audit", "datto", "uid_and_provider"])
def test_ci_display_label_does_not_replace_original_rmm_identity_contract(hardware_case, playbook, hostname_source):
    c = hardware_case(playbook)
    c.configuration["referenceTitle"] = "Friendly hardware asset label"
    if hostname_source != "rmm_audit":
        c.configuration.pop("rmmDeviceAuditHostname")
    if hostname_source == "datto":
        c.configuration["dattoHostname"] = c.device["hostname"]
    c.worker.max_active_work_items = 1
    c.tick()
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert result(c)["status"] == "verified"
    assert [r.capability_name for r in c.writes] == [
        "service.ticket.note.create", "service.ticket.update"]
    assert "Device=Fixture-PC;" in c.notes[0]["description"]
    assert "Friendly hardware asset label" not in c.notes[0]["description"]
    assert_no_legacy(c)


def note_receipt(c):
    row = next(r for r in checkpoints(c) if r["capability"] == "service.ticket.note.create")
    return json.loads(row["verified_note_receipt_json"])


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("budget", [1, 2])
def test_last_activity_only_revision_survives_own_note_and_handoff(hardware_case, playbook, budget):
    c = hardware_case(playbook)
    c.ticket.pop("lastTrackedModificationDateTime")
    original = c.ticket["lastActivityDate"]
    def provider_activity(request):
        if request.capability_name == "service.ticket.update":
            c.ticket["lastActivityDate"] = "handoff-provider-activity"
    c.after_commit = provider_activity
    c.worker.max_active_work_items = budget
    c.tick()
    if budget == 1:
        assert len(c.writes) == 1
        receipt = note_receipt(c)
        assert receipt["source_version"] == original
        assert receipt["append_state"]["source_version"] == original
        assert receipt["verified_source_version"] == "write-1"
        c.restart()
        c.worker.max_active_work_items = 1
        c.tick()
    assert result(c)["status"] == "verified"
    receipt = note_receipt(c)
    assert receipt["source_version"] == original
    assert receipt["append_state"]["source_version"] == original
    assert receipt["verified_source_version"] == "write-1"
    assert c.ticket["lastActivityDate"] == "handoff-provider-activity"
    c.in_queue = False
    c.restart()
    c.tick()
    assert result(c)["status"] == "verified"
    assert note_receipt(c) == receipt
    assert [r.capability_name for r in c.writes] == [
        "service.ticket.note.create", "service.ticket.update"]
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
@pytest.mark.parametrize("committed", [False, True])
def test_last_activity_only_lost_note_response_recovers_only_original_effect(hardware_case, playbook, committed):
    c = hardware_case(playbook)
    c.ticket.pop("lastTrackedModificationDateTime")
    original = c.ticket["lastActivityDate"]
    c.worker.max_active_work_items = 1
    c.commit, c.lose_response = committed, True
    c.tick()
    assert len(c.writes) == 1
    assert checkpoints(c)[0]["state"] == "indeterminate"
    c.commit, c.lose_response = True, False
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    if committed:
        assert result(c)["status"] == "verified"
        assert note_receipt(c)["source_version"] == original
        assert note_receipt(c)["verified_source_version"] == "write-1"
        assert [r.capability_name for r in c.writes] == [
            "service.ticket.note.create", "service.ticket.update"]
    else:
        assert result(c)["status"] == "indeterminate"
        assert len(c.writes) == 1 and not c.notes
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_revision_after_first_verified_note_cannot_be_rebound_for_handoff(hardware_case, playbook):
    c = hardware_case(playbook)
    c.ticket.pop("lastTrackedModificationDateTime")
    c.worker.max_active_work_items = 1
    c.tick()
    original = note_receipt(c)
    assert original["verified_source_version"] == "write-1"
    c.ticket["lastActivityDate"] = "unrelated-later-revision"
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert len(c.writes) == 1
    assert note_receipt(c) == original
    assert len(checkpoints(c)) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("playbook", PLAYBOOKS)
def test_first_lost_response_verification_binds_observed_revision_without_claiming_causality(hardware_case, playbook):
    c = hardware_case(playbook)
    c.ticket.pop("lastTrackedModificationDateTime")
    original = c.ticket["lastActivityDate"]
    c.worker.max_active_work_items = 1
    c.lose_response = True
    c.tick()
    assert checkpoints(c)[0]["state"] == "indeterminate"
    c.ticket["lastActivityDate"] = "current-at-first-verification"
    c.lose_response = False
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert result(c)["status"] == "verified"
    receipt = note_receipt(c)
    assert receipt["source_version"] == original
    assert receipt["verified_source_version"] == "current-at-first-verification"
    assert [r.capability_name for r in c.writes] == [
        "service.ticket.note.create", "service.ticket.update"]
    assert_no_legacy(c)
