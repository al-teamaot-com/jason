"""Normal worker GPT Insights tests with private authority and fake providers.

The real registry, reviewed selection, exact-version promotion, request factory,
client-bound governed ports, JSON interpreter and durable work/checkpoint stores
remain in the path. Only provider transport returns synthetic records.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from kernel.identity_authority import AuthorityGrant, PermissionMode
from jason_runtime.autonomy_worker_runtime import (
    OperationalAutonomyMaintenance, SQLiteOperationalWorkStore,
)
from jason_runtime.gpt_insights import AUGMENTATION_ID, BASE_TITLE, NETWORK_COMMAND
from jason_runtime.json_gpt_insights_worker import (
    PLAYBOOK_ID, READS, WRITES, gpt_insights_binding,
)
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from jason_runtime.json_registered_ticket_worker import RegisteredJsonTicketDispatcher
from implementation.runtime_service.tests.test_autonomy_worker_runtime import Actions, Reads, candidate
from implementation.runtime_service.tests.test_json_activity_worker import (
    Audit, isolated_factory, read_definition,
)
from implementation.runtime_service.tests.test_json_governed_mutation_bridge import NOW
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import Queue, publish


ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def gpt_case(tmp_path):
    cases = []

    def create(*, in_queue=True, active=True, enabled=True, with_ci=True, grant_client="777"):
        root = tmp_path / str(len(cases))
        root.mkdir(mode=0o700)
        document = validate_playbook_document(json.loads((ROOT /
            "docs/playbooks/json/migration/candidates/gpt_insights_tech_assist.v1.json").read_text()))
        c = SimpleNamespace(root=root, document=document, in_queue=in_queue,
            source_label="Phone", source_queue="Help Desk I", source_status="New",
            requests=[], writes=[], notes=[], related=[], related_page={},
            commit=True, lose_response=False, after_read=None, fail_reads=set(),
            wrong_correlation=False, notes_page={}, queue_override=None)
        c.ticket = {"id":321, "companyID":777, "queueID":100, "status":1,
            "assignedResourceID":None, "configurationItemID":71 if with_ci else None,
            "title":"Network wifi disconnected", "description":"Internet unreliable",
            "source":1, "ticketNumber":"T-SYNTHETIC", "lastActivityDate":"old"}
        c.configuration = {"id":71, "companyID":777, "isActive":True,
            "referenceNumber":"fixture-device-71", "referenceTitle":"Fixture-PC"}
        c.device = {"resource_id":"fixture-device-71", "hostname":"Fixture-PC",
            "companyID":777, "online":True, "operatingSystem":"Windows 11",
            "lastSeen":"2026-11-29T10:00:00Z"}
        c.network = [{"Name":"Ethernet", "MediaType":"802.3", "Profile":"Office"}]
        c.registry = SQLitePlaybookRegistry(root / "registry.sqlite3")
        c.registry.stage(json.loads(document.canonical_json), actor="synthetic-only")
        if active:
            c.registry.activate(document.playbook_id, document.version,
                actor="synthetic-owner", expected_fingerprint=document.fingerprint)
        c.row = {"playbook_id":document.playbook_id, "version":document.version,
            "fingerprint":document.fingerprint, "client_id":"777", "target_id":"321",
            "allowed_read_capabilities":sorted(READS), "enabled":enabled,
            "selector_context":{"target_type":"ticket", "legacy_ticket_hold":"true",
                                "creator_resource_id":"950"}}
        c.policy = ReviewedShadowPolicyFile(root / "selection.json", trusted_uid=os.geteuid())
        publish(c.policy.path, [c.row])
        c.promotion = SQLitePlaybookAutonomyApprovalStore(root / "promotions.sqlite3")
        c.approval = PlaybookAutonomyApproval(approval_id="synthetic-json-gpt",
            playbook_id=PLAYBOOK_ID, playbook_version=document.version,
            policy_id="playbook-autonomy:" + PLAYBOOK_ID,
            allowed_capabilities=tuple(sorted(WRITES)), approved_by="synthetic-owner",
            approved_at=NOW-timedelta(minutes=1), expires_at=NOW+timedelta(hours=1))
        c.promotion.put(c.approval)
        c.factory = isolated_factory(root, c.promotion, grant_client=grant_client)
        for name in READS - {"service.ticket.search", "service.ticket.notes.search"}:
            c.factory.capabilities.register(replace(read_definition(),
                capability_name=name, client_isolation_required=True))
            c.factory.authority.grants.put(AuthorityGrant(grant_id="synthetic-" + name,
                subject_id="jason-autonomy-worker", capability=name, organization_id="aot",
                client_id=grant_client, permission=PermissionMode.OBSERVE, approval_required=False))
        c.work_store = SQLiteOperationalWorkStore(root / "existing-work.sqlite3")
        c.legacy_actions, c.audit, c.queue = Actions(), Audit(), Queue()

        class ProviderTransport:
            def execute(self, request):
                assert request.principal_id == "jason-autonomy-worker"
                assert request.client_id == "777"
                c.requests.append(request)
                cap, args = request.capability_name, request.arguments
                if request.permission_mode == "observe":
                    if cap in c.fail_reads:
                        raise TimeoutError("synthetic optional read unavailable")
                    if cap == "service.ticket.search":
                        if args == {"resource_id":321, "page_size":2}:
                            data = {"items":[deepcopy(c.ticket)], "pageDetails":{"count":1, "requestCount":2},
                                "jasonPagination":{"pagesFetched":1, "itemCount":1,
                                    "requestedMaxRecords":2, "requestedLimitSatisfied":False}}
                        else:
                            assert args == {"company_id":777, "page_size":100}
                            data = {"items":deepcopy(c.related), **deepcopy(c.related_page)}
                        output = {"data":data}
                    elif cap == "service.ticket.notes.search":
                        assert args in ({"ticket_id":"321"}, {"ticket_id":321})
                        output = {"data":{"items":deepcopy(c.notes), **deepcopy(c.notes_page)}}
                    elif cap == "service.configuration.read":
                        assert args == {"resource_id":71}
                        output = {"data":{"items":[deepcopy(c.configuration)]}}
                    elif cap == "endpoint.device.read":
                        assert args == {"resource_id":"fixture-device-71"}
                        output = {"record":deepcopy(c.device)}
                    elif cap == "endpoint.powershell.read":
                        assert args == {"device_uid":"fixture-device-71",
                                        "command":NETWORK_COMMAND, "timeout_seconds":45}
                        output = {"data":{"stdout":json.dumps(c.network)}}
                    else:
                        raise AssertionError(cap)
                    result = SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-only",
                        execution_id=request.execution_id,
                        correlation_id="foreign" if c.wrong_correlation else request.correlation_id,
                        capability_name=cap, reason_codes=(), error_code=None, output=output)
                    if c.after_read is not None:
                        callback = c.after_read
                        if callback(request) is not False:
                            c.after_read = None
                    return result
                assert request.permission_mode == "execute" and request.approval_present
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                assert cap in WRITES
                c.writes.append(request)
                payload = deepcopy(args["payload"])
                assert payload["ticketID"] == 321 and payload["noteType"] == 3 and payload["publish"] == 2
                assert payload["title"] == BASE_TITLE
                old = next((note for note in c.notes if note["title"] == BASE_TITLE), None)
                if cap.endswith(".create"):
                    assert old is None
                    note_id = 41
                    receipt = {"readbackVerified":True, "ticketNoteId":note_id,
                               "creatorResourceId":950, "impersonatorRecorded":False}
                else:
                    assert old is not None and payload["id"] == old["id"]
                    note_id = old["id"]
                    receipt = {"readbackVerified":True, "ticketNoteId":note_id,
                        "ticketId":321, "ownerResourceId":950,
                        "priorSha256":sha256(old["description"].encode()).hexdigest(),
                        "revisedSha256":sha256(payload["description"].encode()).hexdigest()}
                if c.commit:
                    c.notes = [{**payload, "id":note_id, "creatorResourceID":950}]
                    c.ticket["lastActivityDate"] = "write-" + str(len(c.writes))
                if c.lose_response:
                    raise TimeoutError("synthetic provider response lost")
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                    reason_codes=(), error_code=None, output={"data":{"jasonVerification":receipt}})

        c.transport = ProviderTransport()
        c.new_dispatcher = lambda: RegisteredJsonTicketDispatcher(policy=c.policy,
            registry_path=root / "registry.sqlite3", request_factory=c.factory,
            orchestrator=c.transport, promotion_store=c.promotion,
            bindings=(gpt_insights_binding(),))
        c.dispatcher = c.new_dispatcher()

        def new_worker():
            ticks = count(0, 31)
            return OperationalAutonomyMaintenance(queue_source=c.queue, reads=Reads(),
                actions=c.legacy_actions, store=c.work_store, promotion_store=c.promotion,
                interval_seconds=30, monotonic=lambda:next(ticks), audit=c.audit,
                legacy_ticket_holds=c.policy.legacy_ticket_holds,
                registered_ticket_dispatcher=c.dispatcher)
        c.new_worker = new_worker
        c.worker = new_worker()

        def tick():
            item = replace(candidate(), resource_id="321", source_queue=c.source_queue,
                context={**deepcopy(c.ticket), "_jason_source_status_label":c.source_status,
                         "_jason_source_label":c.source_label})
            c.queue.items = (c.queue_override or item,) if c.in_queue else ()
            c.worker.tick()
        c.tick = tick

        def restart():
            path = c.work_store.path
            c.work_store.close()
            c.work_store = SQLiteOperationalWorkStore(path)
            c.dispatcher = c.new_dispatcher()
            c.worker = c.new_worker()
        c.restart = restart
        cases.append(c)
        return c

    yield create
    for c in reversed(cases):
        c.registry.close()
        c.work_store.close()
        c.promotion.close()


def result(c):
    return [data for kind, data in c.audit.events
            if kind == "registered_ticket.json.sync"][-1]["bindings"][0]


def checkpoint_rows(c):
    return [dict(row) for row in c.work_store._connection.execute(
        "SELECT * FROM json_mutation_checkpoints ORDER BY rowid")]


def assert_no_legacy(c):
    assert c.legacy_actions.calls == []
    assert c.work_store.get(321) is None


def test_normal_worker_creates_current_and_updates_one_internal_note(gpt_case):
    c = gpt_case()
    c.tick()
    assert result(c)["status"] == "verified"
    assert len(c.writes) == 1 and c.writes[0].capability_name == "service.ticket.note.create"
    note_id, original = c.notes[0]["id"], c.notes[0]["description"]
    assert "Fixture-PC (online)" in original and "Wired: Ethernet (Office)" in original
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is not None
    c.tick()
    assert result(c)["status"] == "current" and len(c.writes) == 1
    c.network = [{"Name":"Wi-Fi", "MediaType":"802.11", "Profile":"Office"}]
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 2
    assert c.writes[-1].capability_name == "service.ticket.note.update"
    assert len(c.notes) == 1 and c.notes[0]["id"] == note_id
    assert "Wi-Fi: Wi-Fi (Office)" in c.notes[0]["description"]
    assert c.notes[0]["description"] != original
    assert {row["state"] for row in checkpoint_rows(c)} == {"verified"}
    assert all(request.client_id == "777" for request in c.requests)
    assert_no_legacy(c)


def test_existing_owned_note_seeds_cache_without_retroactive_rewrite(gpt_case):
    c = gpt_case()
    c.notes = [{"id":80, "ticketID":321, "creatorResourceID":950, "title":BASE_TITLE,
                "description":"Existing technician guidance", "noteType":3, "publish":2}]
    before = deepcopy(c.notes)
    c.tick()
    assert result(c)["status"] == "seed_existing"
    assert c.notes == before and c.writes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is not None
    c.tick()
    assert result(c)["status"] == "current" and c.notes == before
    assert_no_legacy(c)


@pytest.mark.parametrize("ineligible", ["absent", "recurring", "unknown_source", "wrong_queue", "wrong_status"])
def test_ineligible_or_absent_source_has_no_diagnostic_or_action(gpt_case, ineligible):
    c = gpt_case(in_queue=ineligible != "absent")
    if ineligible == "recurring":
        c.source_label = " ReCuRrInG "
    elif ineligible == "unknown_source":
        c.source_label = ""
    elif ineligible == "wrong_queue":
        c.source_queue = "Monitoring Alert"
    elif ineligible == "wrong_status":
        c.source_status = "Complete"
    c.tick()
    assert result(c)["status"] == "not_in_current_queue"
    assert c.requests == [] and c.writes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    assert_no_legacy(c)


@pytest.mark.parametrize("committed", [True, False])
def test_restart_reconciles_original_uncertain_effect_without_replay(gpt_case, committed):
    c = gpt_case()
    c.commit, c.lose_response = committed, True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"
    c.restart()
    c.in_queue = False
    c.commit, c.lose_response = True, False
    c.tick()
    assert len(c.writes) == 1
    assert result(c)["status"] == ("not_in_current_queue" if committed else "indeterminate")
    assert checkpoint_rows(c)[0]["state"] == ("verified" if committed else "indeterminate")
    assert len(c.notes) == (1 if committed else 0)
    assert_no_legacy(c)


@pytest.mark.parametrize("capability", [
    "service.configuration.read", "endpoint.device.read", "endpoint.powershell.read",
])
def test_optional_device_reads_fail_safely_and_still_document_limitations(gpt_case, capability):
    c = gpt_case()
    c.fail_reads.add(capability)
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    body = c.notes[0]["description"]
    assert "Limitation:" in body and "Wired: Ethernet" not in body
    calls = [r.capability_name for r in c.requests]
    if capability == "service.configuration.read":
        assert "endpoint.device.read" not in calls and "endpoint.powershell.read" not in calls
    elif capability == "endpoint.device.read":
        assert "endpoint.powershell.read" not in calls
    assert_no_legacy(c)


@pytest.mark.parametrize("condition", ["no_ci", "inactive_ci", "offline", "not_network"])
def test_network_command_requires_exact_active_online_network_identity(gpt_case, condition):
    c = gpt_case(with_ci=condition != "no_ci")
    if condition == "inactive_ci":
        c.configuration["isActive"] = False
    elif condition == "offline":
        c.device["online"] = False
    elif condition == "not_network":
        c.ticket.update(title="Printer queue stuck", description="Unable to print")
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    caps = [request.capability_name for request in c.requests]
    assert "endpoint.powershell.read" not in caps
    if condition in {"no_ci", "inactive_ci"}:
        assert "endpoint.device.read" not in caps
    if condition == "no_ci":
        assert "service.configuration.read" not in caps
    assert_no_legacy(c)


@pytest.mark.parametrize("foreign", [
    "configuration_id", "configuration_company", "endpoint_id",
    "endpoint_hostname", "endpoint_company", "related_company",
])
def test_foreign_evidence_cannot_produce_note_or_cache(gpt_case, foreign):
    c = gpt_case()
    if foreign == "configuration_id":
        c.configuration["id"] = 72
    elif foreign == "configuration_company":
        c.configuration["companyID"] = 888
    elif foreign == "endpoint_id":
        c.device["resource_id"] = "foreign-device"
    elif foreign == "endpoint_hostname":
        c.device["hostname"] = "Foreign-PC"
    elif foreign == "endpoint_company":
        c.device["companyID"] = 888
    else:
        c.related = [{"id":800, "companyID":888, "title":"Network outage"}]
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.writes == [] and c.notes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    assert_no_legacy(c)


@pytest.mark.parametrize("scope", ["client_grant", "result_correlation", "ticket_company", "queue_snapshot"])
def test_original_scope_and_governed_result_identity_cannot_be_substituted(gpt_case, scope):
    c = gpt_case(grant_client=None if scope == "client_grant" else "777")
    if scope == "result_correlation":
        c.wrong_correlation = True
    elif scope == "ticket_company":
        c.ticket["companyID"] = 888
    elif scope == "queue_snapshot":
        c.queue_override = replace(candidate(), resource_id="321", source_queue="Help Desk I",
            context={**c.ticket, "source":2, "_jason_source_status_label":"New",
                     "_jason_source_label":"Phone"})
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.writes == [] and c.notes == []
    assert_no_legacy(c)


@pytest.mark.parametrize("pagination", ["next_page", "total_count", "bounded_limit"])
def test_related_pagination_uncertainty_is_not_site_correlation(gpt_case, pagination):
    c = gpt_case()
    c.related = [{"id":800+i, "companyID":777, "title":"Network outage " + str(i)}
                 for i in range(100 if pagination == "bounded_limit" else 2)]
    if pagination == "next_page":
        c.related_page = {"pageDetails":{"nextPageUrl":"https://synthetic.invalid/next"}}
    elif pagination == "total_count":
        c.related_page = {"total_count":3}
    else:
        c.related_page = {"jasonPagination":{"pagesFetched":1, "itemCount":100,
            "requestedMaxRecords":100, "requestedLimitSatisfied":True}}
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    body = c.notes[0]["description"]
    assert "Related ticket evidence is incomplete" in body
    assert "Related recent tickets found:" not in body
    assert "Multiple potentially related" not in body
    assert_no_legacy(c)


def test_related_same_company_exact_records_are_bounded_and_not_cause_assertions(gpt_case):
    c = gpt_case()
    c.related = [deepcopy(c.ticket),
        {"id":800, "companyID":777, "title":"Network outage upstairs"},
        {"id":801, "companyID":777, "title":"Internet unreliable downstairs"},
        {"id":802, "companyID":777, "title":"Printer broken"}]
    c.tick()
    assert result(c)["status"] == "verified"
    body = c.notes[0]["description"]
    assert "Related recent tickets found: 2" in body
    assert "confirm site/peer-device correlation" in body
    assert "not a confirmed root cause" in body


@pytest.mark.parametrize("change", ["policy", "retirement", "reactivation", "promotion_revoke", "promotion_replace"])
def test_change_during_optional_reads_denies_action_and_cache(gpt_case, change):
    c = gpt_case()

    def changed(request):
        if request.capability_name != "service.configuration.read":
            return False
        if change == "policy":
            c.row["enabled"] = False
            publish(c.policy.path, [c.row])
        elif change in {"retirement", "reactivation"}:
            c.registry.retire(PLAYBOOK_ID, actor="synthetic-owner")
            if change == "reactivation":
                c.registry.activate(PLAYBOOK_ID, c.document.version,
                    actor="synthetic-new-activation", expected_fingerprint=c.document.fingerprint)
        else:
            c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
            if change == "promotion_replace":
                c.promotion.put(replace(c.approval, approval_id="synthetic-replacement-promotion"))
    c.after_read = changed
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.writes == [] and c.notes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    assert_no_legacy(c)


def test_source_lifecycle_change_during_diagnostics_denies_note_and_cache(gpt_case):
    c = gpt_case()

    def changed(request):
        if request.capability_name != "endpoint.device.read":
            return False
        c.ticket["status"] = 2
    c.after_read = changed
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    assert_no_legacy(c)


def test_provider_effect_and_receipt_survive_crash_before_augmentation_cache(gpt_case):
    c = gpt_case()
    c.work_store._connection.executescript("""
        CREATE TRIGGER synthetic_cache_crash BEFORE INSERT ON autonomy_ticket_augmentation_state
        BEGIN SELECT RAISE(ABORT, 'synthetic crash after provider receipt'); END;
    """)
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "verified"
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    original = deepcopy(c.notes)
    c.restart()
    c.work_store._connection.execute("DROP TRIGGER synthetic_cache_crash")
    c.tick()
    assert result(c)["status"] == "current"
    assert c.notes == original and len(c.writes) == 1
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is not None
    assert_no_legacy(c)


@pytest.mark.parametrize("field,value", [
    ("description", "Changed outside Jason"), ("creatorResourceID", 951),
    ("id", 99), ("publish", 1), ("noteType", 1),
])
def test_existing_verified_note_changed_externally_is_not_silently_overwritten(gpt_case, field, value):
    c = gpt_case()
    c.tick()
    assert result(c)["status"] == "verified"
    old_cache = dict(c.work_store.augmentation_state(321, AUGMENTATION_ID))
    c.notes[0][field] = value
    c.network = [{"Name":"Wi-Fi", "MediaType":"802.11", "Profile":"Changed"}]
    changed = deepcopy(c.notes)
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1
    assert c.notes == changed
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) == old_cache
    assert_no_legacy(c)


@pytest.mark.parametrize("change", ["creator", "version", "activation", "read_scope", "disabled"])
def test_pending_original_claim_cannot_move_to_changed_review_scope(gpt_case, change):
    c = gpt_case()
    c.lose_response = True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    requests_before = len(c.requests)
    if change == "creator":
        c.row["selector_context"]["creator_resource_id"] = "951"
    elif change == "version":
        payload = json.loads(c.document.canonical_json)
        payload["playbook"]["version"] = "0.2.1-synthetic-next"
        successor = validate_playbook_document(payload)
        c.registry.stage(payload, actor="synthetic-only")
        c.registry.activate(PLAYBOOK_ID, successor.version, actor="synthetic-owner",
                            expected_fingerprint=successor.fingerprint)
        c.row.update(version=successor.version, fingerprint=successor.fingerprint)
        c.promotion.put(replace(c.approval, approval_id="synthetic-next-version",
                                playbook_version=successor.version))
    elif change == "activation":
        c.registry.retire(PLAYBOOK_ID, actor="synthetic-owner")
        c.registry.activate(PLAYBOOK_ID, c.document.version, actor="synthetic-new-activation",
                            expected_fingerprint=c.document.fingerprint)
    elif change == "read_scope":
        c.row["allowed_read_capabilities"].remove("endpoint.powershell.read")
    else:
        c.row["enabled"] = False
    publish(c.policy.path, [c.row])
    c.restart()
    c.in_queue = False
    c.lose_response = False
    c.tick()
    assert result(c)["status"] == ("disabled" if change == "disabled" else "failed_closed")
    assert len(c.writes) == 1 and len(c.requests) == requests_before
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"
    assert_no_legacy(c)


@pytest.mark.parametrize("promotion_end", ["revoked", "expired"])
def test_pending_committed_effect_can_be_observed_after_execute_authority_ends(gpt_case, monkeypatch, promotion_end):
    c = gpt_case()
    c.lose_response = True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    if promotion_end == "revoked":
        c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    else:
        # Move only the approval clock; the unchanged authorizes() check still
        # independently rejects the actual finite promotion.
        import autonomous_remediation.playbook_autonomy_approval as approvals
        real_datetime = approvals.datetime
        class LaterClock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW + timedelta(hours=2)
        monkeypatch.setattr(approvals, "datetime", LaterClock)
    assert c.promotion.find_approved(playbook_id=PLAYBOOK_ID,
        playbook_version=c.document.version, policy_id=c.approval.policy_id,
        capability="service.ticket.note.create") is None
    c.restart()
    c.in_queue = False
    c.lose_response = False
    c.tick()
    assert result(c)["status"] == "not_in_current_queue"
    assert result(c)["recovered_writes"] == 1
    assert checkpoint_rows(c)[0]["state"] == "verified"
    assert len(c.writes) == 1 and len(c.notes) == 1
    # A subsequent eligible candidate cannot turn recovery authority into a write.
    c.in_queue = True
    c.network = [{"Name":"Wi-Fi", "MediaType":"802.11"}]
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("committed", [True, False])
def test_lost_update_response_is_reconciled_or_held_without_replay(gpt_case, committed):
    c = gpt_case()
    c.tick()
    original = deepcopy(c.notes)
    c.network = [{"Name":"Wi-Fi", "MediaType":"802.11", "Profile":"Office"}]
    c.commit, c.lose_response = committed, True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 2
    assert c.writes[-1].capability_name == "service.ticket.note.update"
    assert [row["state"] for row in checkpoint_rows(c)] == ["verified", "indeterminate"]
    c.restart()
    c.in_queue = False
    c.commit, c.lose_response = True, False
    c.tick()
    assert len(c.writes) == 2
    assert [row["state"] for row in checkpoint_rows(c)] == [
        "verified", "verified" if committed else "indeterminate"]
    assert len(c.notes) == 1 and c.notes[0]["id"] == original[0]["id"]
    assert (c.notes != original) is committed
    assert_no_legacy(c)


def test_deleted_verified_note_cannot_be_blindly_recreated(gpt_case):
    c = gpt_case()
    c.tick()
    c.notes.clear()
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert len(c.writes) == 1 and c.notes == []
    assert_no_legacy(c)


def test_legacy_version_promotion_does_not_authorize_registered_gpt(gpt_case):
    c = gpt_case()
    c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    c.promotion.put(replace(c.approval, approval_id="synthetic-legacy-only",
                            playbook_version="0.2.1"))
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.requests == [] and c.writes == []
    assert_no_legacy(c)


def test_actual_composition_installs_gpt_binding_using_existing_governed_factory(gpt_case, monkeypatch):
    from autonomous_remediation.autonomous_principal import AutonomousRequestFactory
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    import jason_runtime.json_registered_shadow as selection_module

    c = gpt_case()
    policy_type = ReviewedShadowPolicyFile
    # Only private-file custody differs from Root-owned deployment. The actual
    # parser, selection guard, request factory, promotions and ports are intact.
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path:policy_type(path, trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.factory.authority, capabilities=c.factory.capabilities,
        approvals=c.factory.approvals, execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport, work_db=c.work_store.path, promotion_db=c.promotion.path,
        targeted_wake_db=c.root / "wakes.sqlite3", registered_policy_path=c.policy.path,
        registered_registry_path=c.root / "registry.sqlite3", audit=c.audit,
        interval_seconds=30)
    targeted, worker = built.services
    try:
        dispatcher = worker.registered_ticket_dispatcher
        assert isinstance(dispatcher.request_factory, AutonomousRequestFactory)
        assert PLAYBOOK_ID in dispatcher.bindings
        assert dispatcher.bindings[PLAYBOOK_ID].action_capabilities == WRITES
        assert dispatcher.registry_path == c.root / "registry.sqlite3"
        c.worker = worker
        worker.queue_source = c.queue
        c.tick()
        assert result(c)["status"] == "verified" and len(c.writes) == 1
        assert "Fixture-PC (online)" in c.notes[0]["description"]
        assert all(request.client_id == "777" for request in c.requests)
        assert worker.store.get(321) is None
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


def test_zero_action_budget_does_not_claim_gpt_intent_or_poison_later_tick(gpt_case):
    c = gpt_case()
    item = replace(candidate(), resource_id="321", source_queue="Help Desk I",
        context={**deepcopy(c.ticket), "_jason_source_status_label":"New",
                 "_jason_source_label":"Phone"})
    outcome = c.dispatcher.sync(work_store=c.work_store, ticket_id=321,
                                candidate=item, max_actions=0)
    assert outcome["status"] == "waiting_action_budget"
    assert outcome["action_attempts"] == 0
    assert checkpoint_rows(c) == [] and c.writes == [] and c.notes == []
    assert c.work_store.augmentation_state(321, AUGMENTATION_ID) is None
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    assert_no_legacy(c)


def test_zero_action_budget_still_recovers_committed_gpt_receipt_without_replay(gpt_case):
    c = gpt_case()
    c.lose_response = True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    c.restart()
    outcome = c.dispatcher.sync(work_store=c.work_store, ticket_id=321,
                                candidate=None, max_actions=0)
    assert outcome["status"] == "not_in_current_queue"
    assert outcome["bindings"][0]["recovered_writes"] == 1
    assert outcome["action_attempts"] == 0 and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "verified"
    assert_no_legacy(c)
