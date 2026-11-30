"""Normal registered triage, real governed ports and private durable stores."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.test_autonomous_principal import capability as write_definition
from kernel.identity_authority import AuthorityGrant, PermissionMode
from jason_runtime.json_handoff_worker import unsupported_handoff_binding
from jason_runtime.json_registered_ticket_worker import RegisteredJsonTicketDispatcher
from jason_runtime.json_triage_note_worker import PLAYBOOK_ID, READS, WRITES, triage_note_binding
from jason_runtime.unsupported_ticket_triage import TRIAGE_NOTE_TITLE
from implementation.runtime_service.tests.test_json_activity_worker import read_definition
from implementation.runtime_service.tests.test_json_gpt_insights_worker import gpt_case, candidate
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import publish

ROOT = Path(__file__).resolve().parents[3]
TARGET = 143305


@pytest.fixture
def triage_case(gpt_case):
    def create(*, handoff=False, producer_first=True, target=TARGET, **kwargs):
        c = gpt_case(**kwargs)
        c.now = datetime.now(timezone.utc)
        c.document = validate_playbook_document(json.loads((ROOT /
            "docs/playbooks/json/migration/candidates/unsupported_readonly_triage_note.v1.json").read_text()))
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if kwargs.get("active", True):
            c.registry.activate(PLAYBOOK_ID, c.document.version, actor="synthetic-owner",
                                expected_fingerprint=c.document.fingerprint)
        c.row.update(playbook_id=PLAYBOOK_ID, version=c.document.version,
            fingerprint=c.document.fingerprint, target_id=str(target), allowed_read_capabilities=sorted(READS))
        c.rows = [c.row]
        c.approval = replace(c.approval, approval_id="synthetic-json-triage",
            playbook_id=PLAYBOOK_ID, playbook_version=c.document.version,
            policy_id="playbook-autonomy:" + PLAYBOOK_ID, allowed_capabilities=tuple(sorted(WRITES)))
        c.promotion.put(c.approval)
        for cap in READS | {"service.ticket.update"}:
            try:
                c.factory.capabilities.get(cap)
            except Exception:
                pass
            definition = write_definition() if cap == "service.ticket.update" else read_definition()
            if cap not in {"service.ticket.search", "service.ticket.notes.search",
                           "service.configuration.read", "endpoint.device.read"}:
                c.factory.capabilities.register(replace(definition, capability_name=cap,
                                                        client_isolation_required=True))
                c.factory.authority.grants.put(AuthorityGrant(grant_id="synthetic-" + cap,
                    subject_id="jason-autonomy-worker", capability=cap, organization_id="aot", client_id="777",
                    permission=PermissionMode.EXECUTE if cap == "service.ticket.update" else PermissionMode.OBSERVE,
                    approval_required=cap == "service.ticket.update"))
        c.ticket.update(id=target, title="Account access request", description="Needs technician investigation",
            ticketNumber="T20261130.0001", lastTrackedModificationDateTime="v1",
            queueID=101, status=8, assignedResourceID=9001, contactID=51)
        c.source_queue, c.source_status = "Jason", "In Progress"
        c.configuration["rmmDeviceAuditHostname"] = "Fixture-PC"
        c.contact = {"id":51, "companyID":777}
        c.hints = []
        c.hint_page = {}
        c.audit_data = {"logicalDisks":[{"description":"Local Fixed Disk", "diskIdentifier":"C:",
            "freespace":10 * 1073741824, "size":100 * 1073741824}]}
        c.after_commit, c.bad_receipt = None, False
        c.bindings = [triage_note_binding()]
        if handoff:
            c.handoff_document = validate_playbook_document(json.loads((ROOT /
                "docs/playbooks/json/migration/candidates/unsupported_triage_human_review.v1.json").read_text()))
            c.registry.stage(json.loads(c.handoff_document.canonical_json), actor="synthetic-only")
            c.registry.activate(c.handoff_document.playbook_id, c.handoff_document.version,
                actor="synthetic-owner", expected_fingerprint=c.handoff_document.fingerprint)
            c.handoff_row = {**c.row, "playbook_id":c.handoff_document.playbook_id,
                "version":c.handoff_document.version, "fingerprint":c.handoff_document.fingerprint,
                "allowed_read_capabilities":["service.ticket.search","service.ticket.notes.search"],
                "selector_context":{"target_type":"ticket","legacy_ticket_hold":"true"}}
            c.rows = [c.row,c.handoff_row] if producer_first else [c.handoff_row,c.row]
            c.promotion.put(replace(c.approval, approval_id="synthetic-json-handoff",
                playbook_id=c.handoff_document.playbook_id, playbook_version=c.handoff_document.version,
                policy_id="playbook-autonomy:"+c.handoff_document.playbook_id,
                allowed_capabilities=("service.ticket.update",)))
            c.bindings.append(unsupported_handoff_binding())
        publish(c.policy.path, c.rows)

        class Provider:
            def execute(self, request):
                c.requests.append(request)
                cap, args = request.capability_name, request.arguments
                assert request.client_id == "777" and request.principal_id == "jason-autonomy-worker"
                if request.permission_mode == "observe":
                    if cap in c.fail_reads:
                        raise TimeoutError("synthetic read failure")
                    if cap == "service.ticket.search":
                        assert args == {"resource_id":target,"page_size":2}
                        output = {"data":{"items":[deepcopy(c.ticket)],
                            "pageDetails":{"count":1,"requestCount":2},
                            "jasonPagination":{"pagesFetched":1,"itemCount":1,"requestedMaxRecords":2,
                                               "requestedLimitSatisfied":False}}}
                    elif cap == "service.ticket.notes.search":
                        assert args in ({"ticket_id":target},{"ticket_id":str(target)})
                        output = {"data":{"items":deepcopy(c.notes), **deepcopy(c.notes_page)}}
                    elif cap == "service.contact.read":
                        assert args == {"resource_id":51}
                        output = {"data":{"item":deepcopy(c.contact)}}
                    elif cap == "service.configuration.read":
                        assert args == {"resource_id":71}
                        output = {"data":{"item":deepcopy(c.configuration)}}
                    elif cap == "service.configuration.search":
                        assert args == {"company_id":777,"name":"Fixture-PC","page_size":25}
                        output = {"data":{"items":deepcopy(c.hints), **deepcopy(c.hint_page)}}
                    elif cap == "endpoint.device.read":
                        assert args == {"resource_id":"fixture-device-71"}
                        output = {"record":deepcopy(c.device)}
                    elif cap == "endpoint.audit.read":
                        assert args == {"resource_id":"fixture-device-71"}
                        output = {"data":deepcopy(c.audit_data)}
                    else:
                        raise AssertionError(cap)
                    response = SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-only",
                        execution_id=request.execution_id, correlation_id=request.correlation_id,
                        capability_name=cap, reason_codes=(), error_code=None, output=output)
                    if c.after_read is not None and c.after_read(request) is not False:
                        c.after_read = None
                    return response
                assert request.permission_mode == "execute" and request.approval_present
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                c.writes.append(request)
                payload = deepcopy(args["payload"])
                if cap == "service.ticket.update":
                    assert payload == {"id":target,"queueID":"Help Desk I","status":"Human Review"}
                    if c.commit:
                        c.ticket.update(queueID=29682833,status=37)
                    receipt = {"readbackVerified":True,"verifiedFields":["queueID","status"]}
                else:
                    assert cap in WRITES and payload["ticketID"] == target
                    assert payload["title"] == TRIAGE_NOTE_TITLE
                    assert payload["noteType"] == 3 and payload["publish"] == 2
                    old = next((n for n in c.notes if n["title"] == TRIAGE_NOTE_TITLE),None)
                    if cap.endswith(".create"):
                        assert old is None
                        receipt = {"readbackVerified":True,"ticketNoteId":41,
                                   "creatorResourceId":950,"impersonatorRecorded":False}
                    else:
                        assert old is not None and payload["id"] == old["id"]
                        receipt = {"readbackVerified":True,"ticketNoteId":41,
                            "ticketId":target,"ownerResourceId":950,
                            "priorSha256":sha256(old["description"].encode()).hexdigest(),
                            "revisedSha256":sha256(payload["description"].encode()).hexdigest()}
                    if c.commit:
                        c.notes = [n for n in c.notes if n.get("id") != 41]
                        c.notes.append({**payload,"id":41,"creatorResourceID":950})
                        c.ticket["lastActivityDate"] = "write-" + str(len(c.writes))
                    if c.bad_receipt:
                        receipt["ticketNoteId"] = 999
                if c.after_commit is not None:
                    c.after_commit()
                if c.lose_response:
                    raise TimeoutError("synthetic response lost")
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"),error_code=None,
                    reason_codes=(),output={"data":{"jasonVerification":receipt}})

        c.transport = Provider()
        c.new_dispatcher = lambda: RegisteredJsonTicketDispatcher(policy=c.policy,
            registry_path=c.root/"registry.sqlite3", request_factory=c.factory, orchestrator=c.transport,
            promotion_store=c.promotion, bindings=tuple(c.bindings), clock=lambda:c.now,
            read_policy_bindings={"service.contact.read":"autonomous-ticket-contact-context-read-v1"})
        c.dispatcher = c.new_dispatcher()
        c.worker = c.new_worker()

        def tick():
            item = replace(candidate(),resource_id=str(target),source_queue=c.source_queue,
                owned_by_jason=True, source_version=c.ticket["lastTrackedModificationDateTime"],
                context={**deepcopy(c.ticket),"_jason_source_status_label":c.source_status,
                         "_jason_source_label":c.source_label,"_jason_assigned_elsewhere":False})
            c.queue.items = (c.queue_override or item,) if c.in_queue else ()
            c.worker.tick()
        c.tick = tick
        return c
    return create


def result(c, playbook=PLAYBOOK_ID):
    event = [payload for kind,payload in c.audit.events if kind == "registered_ticket.json.sync"][-1]
    return next(item for item in event["bindings"] if item["playbook_id"] == playbook)


def rows(c):
    return [dict(row) for row in c.work_store._connection.execute("SELECT * FROM json_mutation_checkpoints")]


def assert_no_legacy(c):
    assert c.legacy_actions.calls == []


def test_normal_create_current_and_restart(triage_case):
    c = triage_case()
    c.tick()
    assert result(c)["status"] == "verified"
    assert len(c.writes) == 1
    assert rows(c)[0]["state"] == "verified"
    triage = c.work_store.unsupported_triage(TARGET)
    assert triage["evidence"]["json_note_publication"]["source_version"] == "v1"
    assert "contact and company association: verified" in c.notes[0]["description"]
    c.restart()
    c.tick()
    assert result(c)["status"] == "current"
    assert len(c.writes) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("producer_first", [True, False])
def test_producer_then_handoff_on_normal_cadence(triage_case, producer_first):
    c = triage_case(handoff=True, producer_first=producer_first)
    c.worker.max_active_work_items = 1
    c.tick()
    assert len(c.writes) == 1 and c.writes[0].capability_name == "service.ticket.note.create"
    c.restart()
    c.worker.max_active_work_items = 1
    c.tick()
    assert len(c.writes) == 2 and c.writes[-1].capability_name == "service.ticket.update"
    assert result(c, "unsupported_triage_human_review")["state"] == "verified"
    assert c.ticket["queueID"] == 29682833 and c.ticket["status"] == 37
    assert_no_legacy(c)


@pytest.mark.parametrize("committed", [True, False])
def test_lost_note_response_restart_never_redispatches(triage_case, committed):
    c = triage_case()
    c.commit, c.lose_response = committed, True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    c.restart()
    c.lose_response = False
    c.tick()
    assert len(c.writes) == 1
    assert rows(c)[0]["state"] == ("verified" if committed else "indeterminate")
    assert result(c)["status"] == ("current" if committed else "indeterminate")
    assert_no_legacy(c)


def test_changed_source_reinvestigates_and_updates_last_owned_note(triage_case):
    c = triage_case()
    c.tick()
    body = c.notes[0]["description"]
    c.ticket.update(title="Device licensing activation", description="Verify activation", lastTrackedModificationDateTime="v2")
    c.tick()
    assert len(c.writes) == 2
    assert c.writes[-1].capability_name == "service.ticket.note.update"
    assert "needs execution authority" in c.notes[0]["description"]
    assert c.notes[0]["description"] != body
    assert c.work_store.unsupported_triage(TARGET)["source_version"] == "v2"
    assert not any(req.capability_name == "endpoint.powershell.read" for req in c.requests)


def test_passive_disk_evidence_and_due_schedule(triage_case):
    c = triage_case()
    c.ticket.update(title="Space Issue", description="Disk free space is low")
    c.tick()
    assert result(c)["status"] == "verified"
    record = c.work_store.unsupported_triage(TARGET)
    assert record["state"] == "read_only_assessed"
    assert datetime.fromisoformat(record["next_due_at"]) == c.now + timedelta(hours=24)
    assert "10.0 GiB free of 100.0 GiB" in c.notes[0]["description"]
    audits = len([r for r in c.requests if r.capability_name == "endpoint.audit.read"])
    c.audit_data["logicalDisks"][0]["freespace"] = 20 * 1073741824
    c.tick()
    assert len([r for r in c.requests if r.capability_name == "endpoint.audit.read"]) == audits
    assert len(c.writes) == 1
    c.now += timedelta(hours=25)
    c.tick()
    assert len(c.writes) == 2
    assert "20.0 GiB free of 100.0 GiB" in c.notes[0]["description"]


@pytest.mark.parametrize("change", ["company", "configuration_company", "device_uid", "device_company",
                                    "contact_company", "source_during_read", "policy_during_read",
                                    "retire_during_read", "promotion_during_read"])
def test_foreign_or_changed_evidence_never_writes(triage_case, change):
    c = triage_case()
    c.ticket.update(title="Space Issue", description="Disk free space")
    if change == "company":
        c.ticket["companyID"] = 888
    elif change == "configuration_company":
        c.configuration["companyID"] = 888
    elif change == "device_uid":
        c.device["resource_id"] = "foreign"
    elif change == "device_company":
        c.device["companyID"] = 888
    elif change == "contact_company":
        c.contact["companyID"] = 888
    else:
        def mutate(request):
            if request.capability_name != "service.ticket.notes.search":
                return False
            if change == "source_during_read":
                c.ticket["description"] = "Changed externally"
            elif change == "policy_during_read":
                publish(c.policy.path, [{**c.row,"enabled":False}])
            elif change == "retire_during_read":
                c.registry.retire(PLAYBOOK_ID,actor="synthetic-owner")
            else:
                c.promotion.revoke(c.approval.approval_id,revoked_by="synthetic-owner")
        c.after_read = mutate
    c.tick()
    assert c.writes == []
    assert_no_legacy(c)


@pytest.mark.parametrize("mutation", ["body", "creator", "visibility", "deleted", "replacement", "duplicate"])
def test_external_note_change_is_never_adopted(triage_case, mutation):
    c = triage_case()
    c.tick()
    if mutation == "body":
        c.notes[0]["description"] += "\nTechnician addition"
    elif mutation == "creator":
        c.notes[0]["creatorResourceID"] = 888
    elif mutation == "visibility":
        c.notes[0]["publish"] = 1
    elif mutation == "deleted":
        c.notes.clear()
    elif mutation == "replacement":
        c.notes[0]["id"] = 42
    else:
        c.notes.append({**c.notes[0],"id":42})
    c.restart()
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert len(c.writes) == 1


@pytest.mark.parametrize("metadata", [
    {"next_page_url":"next"}, {"hasMore":True},
    {"pageDetails":{"nextPageUrl":"next"}}, {"jasonPagination":{"requestedLimitSatisfied":True}},
    {"total_count":5},
])
def test_incomplete_notes_never_publish(triage_case, metadata):
    c = triage_case()
    c.notes_page = metadata
    c.tick()
    assert c.writes == []


def test_optional_contact_failure_is_explicit_and_no_endpoint_command(triage_case):
    c = triage_case()
    c.fail_reads.add("service.contact.read")
    c.tick()
    assert result(c)["status"] == "verified"
    assert "contact lookup unavailable" in c.notes[0]["description"]
    assert not any(r.capability_name.startswith("endpoint.") for r in c.requests)


def test_no_action_budget_persists_draft_without_claim(triage_case):
    c = triage_case()
    c.worker.max_active_work_items = 0
    c.tick()
    assert result(c)["status"] == "waiting_action_budget"
    assert rows(c) == [] and c.writes == []
    assert c.work_store.unsupported_triage(TARGET)["evidence"]["note_draft"]
    c.worker.max_active_work_items = 1
    c.tick()
    assert result(c)["status"] == "verified"


def test_committed_receipt_repairs_interrupted_fingerprint_cache(triage_case, monkeypatch):
    c = triage_case()
    original = c.work_store.remember_note_fingerprint
    monkeypatch.setattr(c.work_store,"remember_note_fingerprint",lambda *args,**kwargs: (_ for _ in ()).throw(RuntimeError("synthetic cache crash")))
    c.tick()
    assert rows(c)[0]["state"] == "verified" and len(c.writes) == 1
    monkeypatch.setattr(c.work_store,"remember_note_fingerprint",original)
    c.restart()
    c.tick()
    assert len(c.writes) == 1 and result(c)["status"] == "current"
    assert c.work_store.last_note_fingerprint(TARGET,PLAYBOOK_ID,TRIAGE_NOTE_TITLE) == sha256(c.notes[0]["description"].encode()).hexdigest()


def test_existing_verified_legacy_note_adopts_readonly_then_handoff(triage_case):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 0
    c.tick()
    draft = c.work_store.unsupported_triage(TARGET)["evidence"]["note_draft"]
    c.notes = [{"id":41,"ticketID":TARGET,"title":TRIAGE_NOTE_TITLE,"description":draft,
                "creatorResourceID":950,"noteType":3,"publish":2}]
    c.work_store.remember_note_fingerprint(TARGET,PLAYBOOK_ID,TRIAGE_NOTE_TITLE,sha256(draft.encode()).hexdigest())
    c.worker.max_active_work_items = 1
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.update"]
    assert all(row["playbook_id"] != PLAYBOOK_ID for row in rows(c))
    observation = c.work_store._connection.execute("SELECT * FROM json_shadow_runs").fetchone()
    assert observation["status"] == "observation_complete"
    evidence = c.work_store.unsupported_triage(TARGET)["evidence"]["json_note_publication"]
    assert evidence["kind"] == "observation"
    assert result(c,"unsupported_triage_human_review")["state"] == "verified"


@pytest.mark.parametrize("change", ["body","source","producer_run","delete","ordinary_upsert"])
def test_observation_provenance_is_immutable_and_fails_closed(triage_case, change):
    from autonomous_remediation.json_shadow_integration import SQLiteJsonShadowState, JsonShadowBoundaryError
    c = triage_case()
    c.worker.max_active_work_items = 0
    c.tick()
    body = c.work_store.unsupported_triage(TARGET)["evidence"]["note_draft"]
    c.notes = [{"id":41,"ticketID":TARGET,"title":TRIAGE_NOTE_TITLE,"description":body,
                "creatorResourceID":950,"noteType":3,"publish":2}]
    c.work_store.remember_note_fingerprint(TARGET,PLAYBOOK_ID,TRIAGE_NOTE_TITLE,sha256(body.encode()).hexdigest())
    c.tick()
    row = dict(c.work_store._connection.execute("SELECT * FROM json_shadow_runs").fetchone())
    if change == "ordinary_upsert":
        store = SQLiteJsonShadowState(c.work_store.path)
        with pytest.raises(JsonShadowBoundaryError,match="CHECKPOINT_IDENTITY_CHANGED"):
            store.put({**row,"status":"complete"})
        store.close()
        c.tick()
        assert result(c)["status"] == "current"
        return
    if change == "delete":
        c.work_store._connection.execute("DELETE FROM json_shadow_runs")
    else:
        facts = json.loads(row["facts_json"])
        if change == "body":
            facts["receipt"]["body_sha256"] = "a"*64
        elif change == "source":
            facts["source_version"] = "foreign"
        else:
            facts["producer_run_id"] = "registered-ticket:"+"b"*64
        c.work_store._connection.execute("UPDATE json_shadow_runs SET facts_json=?", (json.dumps(facts),))
    c.restart()
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []


@pytest.mark.parametrize("mode", ["revoked","expired"])
def test_observe_draft_remains_available_without_execute_promotion(triage_case, mode):
    c = triage_case()
    if mode == "revoked":
        c.promotion.revoke(c.approval.approval_id,revoked_by="synthetic-owner")
    else:
        c.promotion.revoke(c.approval.approval_id,revoked_by="synthetic-owner")
        c.promotion.put(replace(c.approval,approval_id="synthetic-expired-triage",
                                expires_at=c.now-timedelta(seconds=1),
                                approved_at=c.now-timedelta(hours=1)))
    c.tick()
    record = c.work_store.unsupported_triage(TARGET)
    assert record["evidence"]["company_verified"] is True and record["evidence"]["note_draft"]
    assert c.writes == [] and rows(c) == []
    assert_no_legacy(c)


def test_unknown_committed_note_recovers_with_expired_promotion(triage_case):
    c = triage_case()
    c.lose_response = True
    c.tick()
    c.promotion.revoke(c.approval.approval_id,revoked_by="synthetic-owner")
    c.restart()
    c.tick()
    assert len(c.writes) == 1 and rows(c)[0]["state"] == "verified"
    assert c.work_store.last_note_fingerprint(TARGET,PLAYBOOK_ID,TRIAGE_NOTE_TITLE)


@pytest.mark.parametrize("change", ["disabled","removed","retired","reactivated","foreign_cache","stale_version","creator"])
def test_handoff_requires_current_exact_producer_provenance(triage_case, change):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 1
    c.tick()
    assert len(c.writes) == 1
    if change == "disabled":
        c.row["enabled"] = False
        publish(c.policy.path,c.rows)
    elif change == "removed":
        publish(c.policy.path,[c.handoff_row])
    elif change in {"retired","reactivated"}:
        c.registry.retire(PLAYBOOK_ID,actor="synthetic-owner")
        if change == "reactivated":
            c.registry.activate(PLAYBOOK_ID,c.document.version,actor="different-activation",
                                expected_fingerprint=c.document.fingerprint)
    elif change == "creator":
        c.row["selector_context"]["creator_resource_id"] = "951"
        publish(c.policy.path,c.rows)
    else:
        triage = c.work_store.unsupported_triage(TARGET)
        if change == "foreign_cache":
            triage["evidence"]["json_producer"]["client_id"] = "888"
        else:
            triage["source_version"] = "foreign"
        c.work_store._connection.execute("UPDATE autonomy_unsupported_triage SET evidence_json=?,source_version=?",
            (json.dumps(triage["evidence"]),triage["source_version"]))
        # Consumer goes first so a legitimate producer re-investigation cannot
        # mask the attempted stale dependency.
        c.rows = [c.handoff_row,c.row]
        publish(c.policy.path,c.rows)
    c.restart()
    c.tick()
    assert result(c,"unsupported_triage_human_review")["status"] == "failed_closed"
    assert not any(r.capability_name == "service.ticket.update" for r in c.writes)


def test_supported_promoted_scope_is_not_triage_eligible(triage_case):
    c = triage_case()
    c.ticket["title"] = "Low disk space"
    scope = c.worker._match_scope(c.ticket)
    assert scope is not None
    c.promotion.put(replace(c.approval,approval_id="synthetic-existing-remediation",
        playbook_id=scope.playbook_id,playbook_version=scope.playbook_version,
        policy_id=scope.policy_id,allowed_capabilities=scope.required_action_capabilities))
    c.tick()
    assert c.writes == [] and c.work_store.unsupported_triage(TARGET) is None


def test_supported_scope_promotion_during_reads_prevents_note_write(triage_case):
    c = triage_case()
    c.ticket["title"] = "Low disk space"
    scope = c.worker._match_scope(c.ticket)
    def promote(request):
        if request.capability_name != "service.ticket.notes.search":
            return False
        c.promotion.put(replace(c.approval,approval_id="synthetic-new-remediation",
            playbook_id=scope.playbook_id,playbook_version=scope.playbook_version,
            policy_id=scope.policy_id,allowed_capabilities=scope.required_action_capabilities))
    c.after_read = promote
    c.tick()
    assert c.writes == []


def test_missing_admission_callback_is_not_title_based_permission(triage_case):
    c = triage_case()
    c.worker._registered_source_admission = None
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []


def test_second_exact_pilot_uses_same_missing_ci_lifecycle(triage_case):
    c = triage_case(target=143272,with_ci=False)
    c.ticket.update(title="Licensing activation",description="Verify Windows activation")
    c.tick()
    assert result(c)["status"] == "verified"
    assert c.writes[0].arguments["payload"]["ticketID"] == 143272
    assert c.work_store.unsupported_triage(143272)["state"] == "needs_device_identity"


def test_nonpilot_selection_stays_held_with_no_provider_or_legacy_work(triage_case):
    c = triage_case(target=321)
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.requests == [] and c.writes == []
    assert_no_legacy(c)


def test_read_failure_uses_existing_durable_backoff_and_bounded_escalation(triage_case):
    c = triage_case()
    c.ticket.update(title="Space Issue",description="Disk capacity")
    c.fail_reads.add("endpoint.audit.read")
    for attempt, delay in ((1,5),(2,10),(3,240)):
        c.tick()
        record = c.work_store.unsupported_triage(TARGET)
        assert record["attempts"] == attempt
        assert record["state"] == ("read_failed_retry" if attempt < 3 else "needs_human_review")
        assert datetime.fromisoformat(record["next_due_at"]) == c.now + timedelta(minutes=delay)
        before = len(c.requests)
        c.tick()
        assert len([r for r in c.requests[before:] if r.capability_name == "endpoint.audit.read"]) == 0
        c.now += timedelta(minutes=delay+1)
    assert c.writes == []


@pytest.mark.parametrize("change", ["creator","reactivation","version","foreign_source"])
def test_pending_note_cannot_be_rebound_after_restart(triage_case, change):
    c = triage_case()
    c.lose_response = True
    c.tick()
    assert rows(c)[0]["state"] == "indeterminate"
    if change == "creator":
        c.row["selector_context"]["creator_resource_id"] = "951"
        publish(c.policy.path,c.rows)
    elif change == "reactivation":
        c.registry.retire(PLAYBOOK_ID,actor="synthetic-owner")
        c.registry.activate(PLAYBOOK_ID,c.document.version,actor="new-activation",
                            expected_fingerprint=c.document.fingerprint)
    elif change == "version":
        payload = json.loads(c.document.canonical_json)
        payload["playbook"]["version"] = "1.0.0-fixture-successor"
        successor = validate_playbook_document(payload)
        c.registry.stage(payload,actor="synthetic-only")
        c.registry.activate(PLAYBOOK_ID,successor.version,actor="synthetic-owner",
                            expected_fingerprint=successor.fingerprint)
        c.row.update(version=successor.version,fingerprint=successor.fingerprint)
        publish(c.policy.path,c.rows)
    else:
        c.ticket["contactID"] = 52
    c.restart()
    c.tick()
    assert len(c.writes) == 1
    assert rows(c)[0]["state"] == "indeterminate"


@pytest.mark.parametrize("committed", [True,False])
def test_dependent_handoff_original_recovery_never_replays(triage_case,committed):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 1
    c.tick()
    c.lose_response, c.commit = True, committed
    c.tick()
    assert [r.capability_name for r in c.writes] == ["service.ticket.note.create","service.ticket.update"]
    c.in_queue, c.lose_response = False, False
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    handoff = [r for r in rows(c) if r["playbook_id"] == "unsupported_triage_human_review"][0]
    assert handoff["state"] == ("verified" if committed else "indeterminate")


def test_handoff_recovery_denies_tampered_original_note(triage_case):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 1
    c.tick()
    c.lose_response = True
    c.tick()
    c.notes[0]["description"] += "\nChanged by a technician"
    c.in_queue = False
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    assert [r for r in rows(c) if r["playbook_id"] == "unsupported_triage_human_review"][0]["state"] == "indeterminate"


@pytest.mark.parametrize("kind", ["missing_id","duplicate_id","foreign_ticket"])
def test_untrusted_note_collection_denies_draft_and_write(triage_case,kind):
    c = triage_case()
    c.notes = [{"id":40,"ticketID":TARGET,"title":"Technician note","description":"Fixture"}]
    if kind == "missing_id":
        del c.notes[0]["id"]
    elif kind == "duplicate_id":
        c.notes.append(dict(c.notes[0]))
    else:
        c.notes[0]["ticketID"] = 321
    c.tick()
    assert c.writes == [] and c.work_store.unsupported_triage(TARGET) is None


def test_handoff_note_identity_change_between_reads_denies_dispatch(triage_case):
    c = triage_case(handoff=True,producer_first=False)
    c.worker.max_active_work_items = 1
    c.tick()
    def change(request):
        if request.capability_name != "service.ticket.search":
            return False
        c.notes[0]["id"] = 42
    c.after_read = change
    c.tick()
    assert len(c.writes) == 1
    assert result(c,"unsupported_triage_human_review")["status"] == "failed_closed"


def test_unchanged_body_new_source_version_has_fresh_observation_proof(triage_case):
    c = triage_case(handoff=True,producer_first=False)
    c.worker.max_active_work_items = 1
    c.tick()
    c.ticket["lastTrackedModificationDateTime"] = "v2"
    c.tick()
    assert len(c.writes) == 1
    triage = c.work_store.unsupported_triage(TARGET)
    assert triage["evidence"]["json_note_publication"]["kind"] == "observation"
    assert triage["evidence"]["json_note_publication"]["source_version"] == "v2"
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    assert result(c,"unsupported_triage_human_review")["state"] == "verified"


@pytest.mark.parametrize("profile", [True,False])
def test_actual_composition_preserves_optional_contact_profile(triage_case,monkeypatch,profile):
    import os
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
    import jason_runtime.json_registered_shadow as selection_module
    c = triage_case()
    monkeypatch.setenv("JASON_TICKET_CONTACT_CONTEXT_PROFILE","approved-v1" if profile else "")
    monkeypatch.delenv("JASON_CLIENT_QUESTION_PROFILE",raising=False)
    monkeypatch.setattr(selection_module,"ReviewedShadowPolicyFile",
        lambda path:ReviewedShadowPolicyFile(path,trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.factory.authority,capabilities=c.factory.capabilities,
        approvals=c.factory.approvals,execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport,work_db=c.work_store.path,promotion_db=c.promotion.path,
        targeted_wake_db=c.root/"wakes.sqlite3",registered_policy_path=c.policy.path,
        registered_registry_path=c.root/"registry.sqlite3",audit=c.audit,interval_seconds=30)
    targeted, worker = built.services
    try:
        c.worker = worker
        worker.queue_source = c.queue
        c.tick()
        assert result(c)["status"] == "verified"
        reads = [request for request in c.requests if request.capability_name == "service.contact.read"]
        assert bool(reads) is profile
        if profile:
            assert all(request.policy_ids == ("autonomous-ticket-contact-context-read-v1",) for request in reads)
            assert "contact and company association: verified" in c.notes[0]["description"]
        else:
            assert "contact lookup unavailable" in c.notes[0]["description"]
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


@pytest.mark.parametrize("field,value", [
    ("title","Changed title"),("description","Changed description"),("contactID",52),
    ("configurationItemID",72),("assignedResourceID",9002),
])
def test_lost_handoff_response_recovery_requires_unchanged_non_effect_source(triage_case,field,value):
    c = triage_case(handoff=True)
    c.worker.max_active_work_items = 1
    c.tick()
    c.lose_response = True
    c.tick()
    c.ticket[field] = value
    c.in_queue = False
    c.restart()
    c.tick()
    assert len(c.writes) == 2
    row = [r for r in rows(c) if r["playbook_id"] == "unsupported_triage_human_review"][0]
    assert row["state"] == "indeterminate"
    assert result(c,"unsupported_triage_human_review")["status"] != "verified"


@pytest.mark.parametrize("status,eligible", [("Updated by Email",True),("Waiting Device Access",True),
                                           ("Complete",False),("Waiting Customer",False)])
def test_existing_queue_discovery_status_rules_are_preserved(triage_case,status,eligible):
    c = triage_case()
    c.source_status = status
    c.tick()
    assert bool(c.writes) is eligible


def test_return_to_prior_content_is_a_new_exact_update_after_restart(triage_case):
    c = triage_case()
    original = deepcopy(c.ticket)
    c.tick()
    body = c.notes[0]["description"]
    c.ticket.update(title="Device licensing activation", description="Verify activation",
                    lastTrackedModificationDateTime="v2")
    c.tick()
    c.restart()
    c.ticket.update(original, lastTrackedModificationDateTime="v3")
    c.tick()
    assert c.notes[0]["description"] == body
    assert [r.capability_name for r in c.writes] == [
        "service.ticket.note.create", "service.ticket.note.update", "service.ticket.note.update"]
    claims = rows(c)
    assert len(claims) == 3 and all(r["state"] == "verified" for r in claims)
    assert len({r["intent_fingerprint"] for r in claims}) == 3
    c.tick()
    assert len(c.writes) == 3


def test_changed_optional_read_contract_cannot_publish_a_note(triage_case):
    c = triage_case()
    payload = json.loads(c.document.canonical_json)
    payload["playbook"]["version"] = "1.0.0-fixture-optional-contract"
    contact = next(s for s in payload["steps"] if s.get("capability") == "service.contact.read")
    contact["optional_evidence"] = False
    c.document = validate_playbook_document(payload)
    c.registry.stage(payload, actor="synthetic-only")
    c.registry.activate(PLAYBOOK_ID, c.document.version, actor="synthetic-owner",
                        expected_fingerprint=c.document.fingerprint)
    c.row.update(version=c.document.version, fingerprint=c.document.fingerprint)
    c.promotion.put(replace(c.approval, approval_id="synthetic-contract-successor",
                            playbook_version=c.document.version))
    publish(c.policy.path, c.rows)
    c.tick()
    assert c.writes == [] and rows(c) == []
    assert not any(r.capability_name == "service.contact.read" for r in c.requests)
    assert result(c)["status"] == "failed_closed"
    assert c.work_store.unsupported_triage(TARGET) is None


def test_absent_write_promotion_is_not_reported_as_an_unknown_provider_effect(triage_case):
    c = triage_case()
    c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    c.tick()
    assert c.writes == [] and rows(c) == []
    assert result(c)["status"] == "waiting_note_recheck"
    assert c.work_store.unsupported_note_delivery(TARGET)["last_error"] is not None
