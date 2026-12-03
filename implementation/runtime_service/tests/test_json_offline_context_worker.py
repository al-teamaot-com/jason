"""Full offline registered worker, real governed ports and private stores."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.playbook_autonomy_approval import PlaybookAutonomyApproval
from autonomous_remediation.playbook_document import validate_playbook_document
from connectors.datto_rmm.connector import DattoRmmConnector
from kernel.identity_authority import AuthorityGrant, PermissionMode
from jason_runtime.json_offline_context_worker import (
    PLAYBOOK_ID, READS, WRITES, offline_context_binding,
)
from jason_runtime.json_registered_ticket_worker import RegisteredJsonTicketDispatcher
from jason_runtime.technical_notes import canonical_title
from implementation.runtime_service.tests.test_json_activity_worker import read_definition
from implementation.runtime_service.tests.test_json_gpt_insights_worker import (
    gpt_case, candidate, result, checkpoint_rows, assert_no_legacy,
)
from implementation.runtime_service.tests.test_json_preprod_ticket_hold import publish

ROOT = Path(__file__).resolve().parents[3]
TITLE = canonical_title("technical_review")


def peer(uid, hostname, role="Server", online=True, site="site-uid-a"):
    return {"resource_id":uid, "hostname":hostname, "siteUid":site, "site":"Site A",
            "companyID":777, "device_type":role, "online":online,
            "operatingSystem":"Windows Server 2022" if role == "Server" else "Windows 11"}


@pytest.fixture
def offline_case(gpt_case):
    def create(**kwargs):
        c = gpt_case(**kwargs)
        c.document = validate_playbook_document(json.loads((ROOT /
            "docs/playbooks/json/migration/candidates/offline_ticket_context_augmentation.v1.json").read_text()))
        c.registry.stage(json.loads(c.document.canonical_json), actor="synthetic-only")
        if kwargs.get("active", True):
            c.registry.activate(PLAYBOOK_ID, c.document.version, actor="synthetic-owner",
                                expected_fingerprint=c.document.fingerprint)
        c.row.update(playbook_id=PLAYBOOK_ID, version=c.document.version,
                     fingerprint=c.document.fingerprint, allowed_read_capabilities=sorted(READS))
        publish(c.policy.path, [c.row])
        c.approval = replace(c.approval, approval_id="synthetic-json-offline",
            playbook_id=PLAYBOOK_ID, playbook_version=c.document.version,
            policy_id="playbook-autonomy:" + PLAYBOOK_ID,
            allowed_capabilities=tuple(WRITES))
        c.promotion.put(c.approval)
        for cap in ("backup.endpoint.asset.search", "endpoint.device.search"):
            c.factory.capabilities.register(replace(read_definition(),
                capability_name=cap, client_isolation_required=True))
            c.factory.authority.grants.put(AuthorityGrant(grant_id="synthetic-" + cap,
                subject_id="jason-autonomy-worker", capability=cap, organization_id="aot",
                client_id="777", permission=PermissionMode.OBSERVE, approval_required=False))
        c.ticket.update(title="Device offline", description="Managed computer is not responding",
            lastTrackedModificationDateTime="version-1", assignedResourceID=991)
        c.device.update(online=False, site="Site A", siteUid="site-uid-a", device_type="Desktop")
        c.peer_records = [peer("server-1", "Server-A"), peer("desktop-1", "Desktop-A", "Desktop", False)]
        c.deb = [{"id":"deb-71", "name":"Fixture-PC", "status":"offline"}]
        c.deb_metadata = {}
        c.peer_inventory_override = None
        c.failed_peer_ids = set()
        c.witness_stdout, c.witness_exit = "InterfaceAlias: Ethernet", 0
        c.failed_witness_ids, c.witness_results = set(), {}
        c.bad_receipt = False
        c.after_commit = None
        original = c.transport

        class Provider:
            def execute(self, request):
                cap, args = request.capability_name, request.arguments
                custom_read = (cap in {"service.configuration.read", "backup.endpoint.asset.search",
                                     "endpoint.device.search", "endpoint.powershell.read"} or
                               cap == "endpoint.device.read" and args != {"resource_id":"fixture-device-71"})
                if request.permission_mode == "observe" and not custom_read:
                    return original.execute(request)
                assert request.client_id == "777" and request.principal_id == "jason-autonomy-worker"
                c.requests.append(request)
                if request.permission_mode == "observe":
                    if cap in c.fail_reads:
                        raise TimeoutError("synthetic optional evidence unavailable")
                    if cap == "service.configuration.read":
                        assert args == {"resource_id":71}
                        output = {"data":{"item":deepcopy(c.configuration)}}
                    elif cap == "backup.endpoint.asset.search":
                        assert args == {"company_id":777, "name":"Fixture-PC", "page_size":100}
                        output = {"data":{"items":deepcopy(c.deb), **deepcopy(c.deb_metadata)}}
                    elif cap == "endpoint.device.search":
                        assert args == {"site":"Site A"}
                        raw = [{**row, "uid":row["resource_id"], "siteName":row["site"]}
                               for row in c.peer_records]
                        # Exercise the real connector's normalized discovery shape:
                        # site_id is present, role and online need exact refresh.
                        data = DattoRmmConnector._normalize_result("datto_rmm.device.search", {"devices":raw})
                        output = {"data":deepcopy(c.peer_inventory_override if c.peer_inventory_override is not None else data)}
                    elif cap == "endpoint.device.read":
                        uid = args["resource_id"]
                        assert set(args) == {"resource_id"}
                        if uid in c.failed_peer_ids:
                            raise TimeoutError("synthetic exact peer read failed")
                        exact = [row for row in c.peer_records if row["resource_id"] == uid]
                        assert len(exact) == 1
                        output = {"record":deepcopy(exact[0])}
                    else:
                        assert cap == "endpoint.powershell.read"
                        assert args["command"] == "Get-NetIPConfiguration" and args["timeout_seconds"] == 30
                        exact = [row for row in c.peer_records if row["resource_id"] == args["device_uid"]]
                        assert len(exact) == 1 and exact[0]["online"] is True
                        if args["device_uid"] in c.failed_witness_ids:
                            raise TimeoutError("synthetic exact witness read failed")
                        stdout, exit_code = c.witness_results.get(
                            args["device_uid"], (c.witness_stdout, c.witness_exit))
                        output = {"data":{"stdout":stdout, "exit_code":exit_code}}
                    response = SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                        stage=SimpleNamespace(value="completed"), provider_id="synthetic-only",
                        execution_id=request.execution_id, correlation_id=request.correlation_id,
                        capability_name=cap, reason_codes=(), error_code=None, output=output)
                    if c.after_read is not None:
                        callback = c.after_read
                        if callback(request) is not False:
                            c.after_read = None
                    return response
                assert request.permission_mode == "execute" and request.approval_present
                assert c.factory.execution_ledger.evidence(request.approval_id)["state"] == "reserved"
                assert cap == "service.ticket.note.create"
                payload = deepcopy(args["payload"])
                assert payload["title"] == TITLE and payload["ticketID"] == 321
                assert payload["noteType"] == 3 and payload["publish"] == 2
                c.writes.append(request)
                note_id = max([40]+[int(note["id"]) for note in c.notes])+1
                if c.commit:
                    c.notes.append({**payload, "id":note_id, "creatorResourceID":950})
                    c.ticket["lastActivityDate"] = "write-" + str(len(c.writes))
                    if c.after_commit is not None:
                        c.after_commit()
                if c.lose_response:
                    raise TimeoutError("synthetic append response lost")
                receipt = {"readbackVerified":True,
                    "ticketNoteId":999 if c.bad_receipt else note_id,
                    "creatorResourceId":950, "impersonatorRecorded":False}
                return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                    reason_codes=(), error_code=None, output={"data":{"jasonVerification":receipt}})

        c.transport = Provider()
        c.new_dispatcher = lambda: RegisteredJsonTicketDispatcher(policy=c.policy,
            registry_path=c.root / "registry.sqlite3", request_factory=c.factory,
            orchestrator=c.transport, promotion_store=c.promotion,
            bindings=(offline_context_binding(),))
        c.dispatcher = c.new_dispatcher()
        c.worker = c.new_worker()

        def tick():
            version = c.ticket.get("lastTrackedModificationDateTime") or c.ticket.get("lastActivityDate")
            item = replace(candidate(), resource_id="321", source_queue=c.source_queue,
                source_version=version, context={**deepcopy(c.ticket),
                    "_jason_source_status_label":c.source_status, "_jason_source_label":c.source_label})
            c.queue.items = (c.queue_override or item,) if c.in_queue else ()
            c.worker.tick()
        c.tick = tick
        return c
    return create


def expire_check(c):
    c.work_store._connection.execute(
        "UPDATE autonomy_ticket_augmentation_state SET checked_at=? WHERE ticket_id=321 AND augmentation_id=?",
        ((datetime.now(timezone.utc)-timedelta(minutes=11)).isoformat(), PLAYBOOK_ID))


def witness_requests(c):
    return [r for r in c.requests if r.capability_name == "endpoint.powershell.read"]


def test_complete_worker_live_witness_cadence_material_change_and_return_to_prior_body(offline_case):
    c = offline_case()
    c.tick()
    assert result(c)["status"] == "verified" and result(c)["classification"] == "site_confirmed_up"
    assert len(c.writes) == 1 and len(witness_requests(c)) == 1
    assert "Classification=site_confirmed_up" in c.notes[0]["description"]
    original_body, original_id = c.notes[0]["description"], c.notes[0]["id"]
    before = len(c.requests)
    c.tick()
    assert result(c)["status"] == "not_due" and len(c.requests) == before
    expire_check(c)
    c.tick()
    assert result(c)["status"] == "current" and len(c.writes) == 1
    assert len(witness_requests(c)) == 2
    c.peer_records[0]["online"] = False
    c.ticket["lastTrackedModificationDateTime"] = "version-2"
    c.tick()
    assert result(c)["status"] == "verified" and result(c)["classification"] == "site_likely_down"
    assert len(c.writes) == 2 and len(witness_requests(c)) == 2
    c.peer_records[0]["online"] = True
    c.ticket["lastTrackedModificationDateTime"] = "version-3"
    c.tick()
    assert result(c)["status"] == "verified" and len(c.notes) == 3
    assert c.notes[-1]["description"] == original_body and c.notes[-1]["id"] != original_id
    assert c.notes[0]["description"] == original_body
    assert len({note["id"] for note in c.notes}) == 3
    assert {row["state"] for row in checkpoint_rows(c)} == {"verified"}
    assert_no_legacy(c)


@pytest.mark.parametrize("committed", [True, False])
def test_original_append_recovers_or_holds_after_restart_without_replay(offline_case, committed):
    c = offline_case()
    c.commit, c.lose_response = committed, True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    c.restart()
    c.in_queue = False
    c.lose_response = False
    c.tick()
    assert result(c)["status"] == ("verified" if committed else "indeterminate")
    assert len(c.writes) == 1 and len(c.notes) == (1 if committed else 0)
    assert checkpoint_rows(c)[0]["state"] == ("verified" if committed else "indeterminate")
    assert len(witness_requests(c)) == 1
    assert_no_legacy(c)


@pytest.mark.parametrize("classification", [
    "site_likely_up", "site_likely_down", "partial_or_segment_outage_suspected", "site_status_unknown",
])
def test_full_worker_uses_existing_classifier_states(offline_case, classification):
    c = offline_case()
    if classification == "site_likely_up":
        c.peer_records = [peer("d1","Desktop-1","Desktop",True), peer("d2","Desktop-2","Desktop",True)]
    elif classification == "site_likely_down":
        c.peer_records = [peer("d1","Desktop-1","Desktop",False), peer("d2","Desktop-2","Desktop",False)]
    elif classification == "partial_or_segment_outage_suspected":
        c.peer_records.append(peer("d2","Desktop-2","Desktop",False))
    else:
        c.peer_records = [peer("l1","Laptop-1","Laptop",True)]
    c.tick()
    assert result(c)["status"] == "verified" and result(c)["classification"] == classification
    assert len(c.writes) == 1
    assert len(witness_requests(c)) == (1 if classification == "partial_or_segment_outage_suspected" else 0)
    assert_no_legacy(c)


@pytest.mark.parametrize("missing", ["backup", "peers", "peer_refresh", "witness", "witness_output", "site"])
def test_optional_evidence_reduces_confidence_without_inventing_outage(offline_case, missing):
    c = offline_case()
    if missing == "backup":
        c.fail_reads.add("backup.endpoint.asset.search")
    elif missing == "peers":
        c.fail_reads.add("endpoint.device.search")
    elif missing == "peer_refresh":
        c.failed_peer_ids.add("server-1")
    elif missing == "witness":
        c.fail_reads.add("endpoint.powershell.read")
    elif missing == "witness_output":
        c.witness_stdout = ""
    else:
        c.device.pop("siteUid")
        c.device.pop("site")
    c.tick()
    assert result(c)["status"] == "verified"
    assert result(c)["classification"] == ("site_confirmed_up" if missing == "backup" else "site_status_unknown")
    assert len(c.writes) == 1
    if missing == "backup":
        assert "DEBOnline=None" in c.notes[0]["description"]
    if missing in {"peers", "peer_refresh", "site"}:
        assert witness_requests(c) == []
    assert_no_legacy(c)


@pytest.mark.parametrize("backup_state", ["online", "ambiguous", "wrong_company", "full_page"])
def test_backup_asset_corroboration_is_exact_and_optional(offline_case, backup_state):
    c = offline_case()
    c.deb = [{"id":"deb-one", "name":"Fixture-PC", "status":"online"}]
    if backup_state == "ambiguous":
        c.deb.append({"id":"deb-two", "name":"Fixture-PC", "status":"online"})
    elif backup_state == "wrong_company":
        c.deb[0]["companyID"] = 888
    elif backup_state == "full_page":
        c.deb.extend({"id":f"deb-{i}", "name":f"Other-{i}", "status":"online"}
                     for i in range(99))
    c.tick()
    if backup_state == "wrong_company":
        assert result(c)["status"] == "failed_closed" and c.writes == []
    else:
        assert result(c)["status"] == "verified"
        assert ("DEBOnline=True" if backup_state == "online" else "DEBOnline=None") in c.notes[0]["description"]
    assert_no_legacy(c)


def test_one_witness_attempt_with_multiple_servers_and_first_failure(offline_case):
    c = offline_case()
    c.peer_records = [peer("server-1","Server-1"), peer("server-2","Server-2")]
    c.fail_reads.add("endpoint.powershell.read")
    c.tick()
    assert result(c)["status"] == "verified" and result(c)["classification"] == "site_likely_up"
    assert len(witness_requests(c)) == 1


def legacy_offline_check(c):
    from jason_runtime.autonomy_shadow_runtime import GovernedAutonomyReadPort
    from jason_runtime.autonomy_worker_runtime import GovernedAutonomyActionPort
    c.promotion.put(replace(c.approval, approval_id="synthetic-legacy-offline",
                            playbook_version="0.1.0"))
    c.worker.reads = GovernedAutonomyReadPort(request_factory=c.factory,
        orchestrator=c.transport, client_id="777", policy_id="synthetic-legacy-offline-read")
    c.worker.actions = GovernedAutonomyActionPort(request_factory=c.factory,
        orchestrator=c.transport, promotion_store=c.promotion, client_id="777")
    item = replace(candidate(), resource_id="321", source_queue="Help Desk I",
        source_version="version-1", context={**deepcopy(c.ticket), "_jason_source_status_label":"New"})
    c.worker._augment_offline_ticket_context(item)


@pytest.mark.parametrize("failure", ["timeout", "empty"])
def test_failed_first_witness_preserves_canonical_limit_and_next_due_success(offline_case, failure):
    legacy, registered = offline_case(), offline_case()
    for c in (legacy, registered):
        c.peer_records = [peer("server-1", "Server-1"), peer("server-2", "Server-2")]
        if failure == "timeout":
            c.failed_witness_ids.add("server-1")
        else:
            c.witness_results["server-1"] = ("", 0)
    legacy_offline_check(legacy)
    registered.tick()
    for c in (legacy, registered):
        assert [r.arguments["device_uid"] for r in witness_requests(c)] == ["server-1"]
        assert c.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"] == "site_likely_up"
        assert len(c.writes) == 1 and c.work_store.get(321) is None
    assert legacy.writes[0].arguments == registered.writes[0].arguments
    legacy_offline_check(legacy)
    registered.tick()
    for c in (legacy, registered):
        assert len(witness_requests(c)) == 1 and len(c.writes) == 1
        c.failed_witness_ids.clear()
        c.witness_results.clear()
        expire_check(c)
    legacy_offline_check(legacy)
    registered.tick()
    for c in (legacy, registered):
        assert len(witness_requests(c)) == 2 and len(c.writes) == 2
        assert c.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"] == "site_confirmed_up"
    assert legacy.writes[1].arguments == registered.writes[1].arguments
    assert_no_legacy(registered)


def test_all_failed_servers_keep_one_active_attempt_inside_twenty_peer_sample(offline_case):
    legacy, registered = offline_case(), offline_case()
    for c in (legacy, registered):
        c.peer_records = [peer("server-"+str(i), "Server-"+str(i)) for i in range(1, 22)]
        c.failed_witness_ids.update(row["resource_id"] for row in c.peer_records)
    legacy_offline_check(legacy)
    registered.tick()
    for c in (legacy, registered):
        assert [r.arguments["device_uid"] for r in witness_requests(c)] == ["server-1"]
        assert all(r.arguments["timeout_seconds"] == 30 and r.client_id == "777" for r in witness_requests(c))
        assert "server-21" not in [r.arguments.get("resource_id") for r in c.requests]
        assert c.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"] == "site_likely_up"
        assert len(c.writes) == 1
    assert legacy.writes[0].arguments == registered.writes[0].arguments
    assert_no_legacy(registered)


@pytest.mark.parametrize("committed", [True, False])
def test_failed_witness_note_recovery_never_retries_probe_or_note(offline_case, committed):
    c = offline_case()
    c.peer_records = [peer("server-1", "Server-1"), peer("server-2", "Server-2")]
    c.failed_witness_ids.add("server-1")
    c.commit, c.lose_response = committed, True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    assert [r.arguments["device_uid"] for r in witness_requests(c)] == ["server-1"]
    c.restart()
    c.in_queue = False
    c.lose_response = False
    c.tick()
    assert result(c)["status"] == ("verified" if committed else "indeterminate")
    assert len(c.writes) == 1 and len(c.notes) == (1 if committed else 0)
    assert checkpoint_rows(c)[0]["state"] == ("verified" if committed else "indeterminate")
    assert len(witness_requests(c)) == 1
    assert_no_legacy(c)


def test_larger_inventory_preserves_twenty_refresh_bound(offline_case):
    c = offline_case()
    c.peer_records = [peer(f"desktop-{i}",f"Desktop-{i}","Desktop",True) for i in range(21)]
    c.tick()
    assert result(c)["status"] == "verified" and result(c)["classification"] == "site_likely_up"
    peers_read = [r.arguments["resource_id"] for r in c.requests
                  if r.capability_name == "endpoint.device.read" and r.arguments["resource_id"] != "fixture-device-71"]
    assert len(peers_read) == 20 and "desktop-20" not in peers_read
    assert witness_requests(c) == [] and len(c.writes) == 1


@pytest.mark.parametrize("wrong", ["ci_company", "target_uid", "target_hostname", "target_company", "peer_site", "duplicate_peer", "unselected_peer_site"])
def test_identity_conflicts_never_create_context_note(offline_case, wrong):
    c = offline_case()
    if wrong == "ci_company":
        c.configuration["companyID"] = 888
    elif wrong == "target_uid":
        c.device["resource_id"] = "foreign-device"
    elif wrong == "target_hostname":
        c.device["hostname"] = "Foreign-PC"
    elif wrong == "target_company":
        c.device["companyID"] = 888
    elif wrong == "peer_site":
        c.peer_records[0]["siteUid"] = "foreign-site"
    elif wrong == "duplicate_peer":
        c.peer_records.append(deepcopy(c.peer_records[0]))
    else:
        c.peer_records = [peer(f"d-{i}",f"Desktop-{i}","Desktop",True) for i in range(21)]
        c.peer_records[-1]["siteUid"] = "foreign-site"
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.writes == [] and c.notes == [] and witness_requests(c) == []
    assert_no_legacy(c)


def test_refreshed_peer_cannot_change_original_site_or_hostname(offline_case):
    c = offline_case()
    def moved(request):
        if request.capability_name != "endpoint.device.search":
            return False
        c.peer_records[0]["siteUid"] = "foreign-site"
    c.after_read = moved
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert c.writes == [] and witness_requests(c) == []


@pytest.mark.parametrize("ineligible", ["absent", "closed", "unrelated", "missing_ci"])
def test_ineligible_or_unresolvable_ticket_is_not_claimed(offline_case, ineligible):
    c = offline_case(in_queue=ineligible != "absent", with_ci=ineligible != "missing_ci")
    if ineligible == "closed":
        c.source_status = "Complete"
    elif ineligible == "unrelated":
        c.ticket.update(title="Offline files synchronization", description="Folder synchronization issue",
                        configurationItemID=None)
    c.tick()
    assert result(c)["status"] == ("inconclusive" if ineligible == "missing_ci" else "not_in_current_queue")
    assert c.writes == [] and witness_requests(c) == []
    assert_no_legacy(c)


@pytest.mark.parametrize("change", ["policy", "activation", "promotion", "source"])
def test_read_window_changes_deny_note_and_preserve_ticket_ownership(offline_case, change):
    c = offline_case()
    before = {key:c.ticket[key] for key in ("queueID","status","assignedResourceID","configurationItemID")}
    def changed(request):
        if request.capability_name != "endpoint.device.search":
            return False
        if change == "policy":
            c.row["enabled"] = False
            publish(c.policy.path, [c.row])
        elif change == "activation":
            c.registry.retire(PLAYBOOK_ID, actor="synthetic-owner")
            c.registry.activate(PLAYBOOK_ID, c.document.version, actor="different-activation",
                                expected_fingerprint=c.document.fingerprint)
        elif change == "promotion":
            c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
        else:
            c.ticket["lastTrackedModificationDateTime"] = "changed-during-reads"
    c.after_read = changed
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []
    assert {key:c.ticket[key] for key in before} == before
    assert_no_legacy(c)


def test_failed_required_read_is_throttled_and_source_change_retries(offline_case):
    c = offline_case()
    c.fail_reads.add("service.configuration.read")
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []
    state = c.work_store.augmentation_state(321, PLAYBOOK_ID)
    assert state["classification"] == "identity_unavailable"
    count = len(c.requests)
    c.tick()
    assert result(c)["status"] == "not_due" and len(c.requests) == count
    c.fail_reads.clear()
    c.ticket["lastTrackedModificationDateTime"] = "version-2"
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1


def historical_note(ident=10, body="Earlier technical note"):
    return {"id":ident, "ticketID":321, "creatorResourceID":950, "title":TITLE,
            "description":body, "noteType":3, "publish":2}


@pytest.mark.parametrize("change", ["insert", "delete", "replace", "body"])
def test_append_preflight_binds_exact_existing_history(offline_case, change):
    c = offline_case()
    c.notes = [historical_note()]
    def changed(request):
        if request.capability_name != "service.ticket.notes.search":
            return False
        if change == "insert":
            c.notes.append(historical_note(11, "Concurrent note"))
        elif change == "delete":
            c.notes.clear()
        elif change == "replace":
            c.notes[0]["id"] = 11
        else:
            c.notes[0]["description"] = "External change to existing note"
    c.after_read = changed
    c.tick()
    assert result(c)["status"] == "failed_closed" and c.writes == []
    assert checkpoint_rows(c) == []
    assert_no_legacy(c)


@pytest.mark.parametrize("change", ["zero_new", "two_new", "delete_baseline", "replace_baseline", "change_baseline"])
def test_uncertain_append_requires_one_new_id_and_unchanged_original_baseline(offline_case, change):
    c = offline_case()
    c.notes = [historical_note()]
    c.commit = change != "zero_new"
    c.lose_response = True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    if change == "two_new":
        c.notes.append(historical_note(99, c.notes[-1]["description"]))
    elif change == "delete_baseline":
        c.notes = [note for note in c.notes if note["id"] != 10]
    elif change == "replace_baseline":
        c.notes[0]["id"] = 100
    elif change == "change_baseline":
        c.notes[0]["description"] = "Changed after dispatch"
    c.restart()
    c.in_queue = False
    c.lose_response = False
    c.tick()
    assert result(c)["status"] == "indeterminate"
    assert len(c.writes) == 1 and checkpoint_rows(c)[0]["state"] == "indeterminate"
    assert_no_legacy(c)


def test_corrupted_retained_append_baseline_cannot_recover(offline_case):
    c = offline_case()
    c.notes = [historical_note()]
    c.lose_response = True
    c.tick()
    row = checkpoint_rows(c)[0]
    pending = json.loads(row["pending_note_intent_json"])
    pending["evidence_binding"]["append_baseline"][0]["record_sha256"] = "f"*64
    c.work_store._connection.execute(
        "UPDATE json_mutation_checkpoints SET pending_note_intent_json=?",
        (json.dumps(pending),))
    before = len(c.requests)
    c.restart()
    c.in_queue = False
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert len(c.requests) == before and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"


def test_provider_receipt_id_mismatch_needs_independent_recovery(offline_case):
    c = offline_case()
    c.bad_receipt = True
    c.tick()
    assert result(c)["status"] == "indeterminate" and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"
    c.restart()
    c.in_queue = False
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "verified"


def test_verified_append_survives_failure_before_cache_publication(offline_case):
    c = offline_case()
    c.work_store._connection.executescript("""
        CREATE TRIGGER synthetic_offline_cache_crash BEFORE INSERT ON autonomy_ticket_augmentation_state
        BEGIN SELECT RAISE(ABORT, 'synthetic cache crash'); END;
    """)
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "verified"
    c.restart()
    c.work_store._connection.execute("DROP TRIGGER synthetic_offline_cache_crash")
    c.tick()
    assert result(c)["status"] == "current" and len(c.writes) == 1
    assert c.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"] == "site_confirmed_up"
    assert_no_legacy(c)


def test_current_verified_history_changed_externally_cannot_be_adopted(offline_case):
    c = offline_case()
    c.tick()
    assert result(c)["status"] == "verified"
    c.notes[-1]["description"] = "Edited outside Jason"
    c.ticket["lastTrackedModificationDateTime"] = "version-2"
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1
    assert c.notes[-1]["description"] == "Edited outside Jason"


@pytest.mark.parametrize("change", ["creator", "version", "activation"])
def test_pending_append_cannot_follow_replaced_review(offline_case, change):
    c = offline_case()
    c.lose_response = True
    c.tick()
    before = len(c.requests)
    if change == "creator":
        c.row["selector_context"]["creator_resource_id"] = "951"
    elif change == "version":
        payload = json.loads(c.document.canonical_json)
        payload["playbook"]["version"] = "0.1.0-synthetic-next"
        successor = validate_playbook_document(payload)
        c.registry.stage(payload, actor="synthetic-only")
        c.registry.activate(PLAYBOOK_ID, successor.version, actor="synthetic-owner",
                            expected_fingerprint=successor.fingerprint)
        c.row.update(version=successor.version, fingerprint=successor.fingerprint)
    else:
        c.registry.retire(PLAYBOOK_ID, actor="synthetic-owner")
        c.registry.activate(PLAYBOOK_ID, c.document.version, actor="changed-owner-activation",
                            expected_fingerprint=c.document.fingerprint)
    publish(c.policy.path, [c.row])
    c.restart()
    c.in_queue = False
    c.tick()
    assert result(c)["status"] == "failed_closed"
    assert len(c.requests) == before and len(c.writes) == 1
    assert checkpoint_rows(c)[0]["state"] == "indeterminate"


def test_revoked_execution_promotion_and_zero_budget_allow_only_original_readback(offline_case):
    c = offline_case()
    c.lose_response = True
    c.tick()
    assert len(c.writes) == 1
    c.promotion.revoke(c.approval.approval_id, revoked_by="synthetic-owner")
    c.restart()
    recovered = c.dispatcher.sync(work_store=c.work_store, ticket_id=321, candidate=None, max_actions=0)
    assert recovered["status"] == "verified" and recovered["action_attempts"] == 0
    assert recovered["bindings"][0]["recovered_writes"] == 1
    assert checkpoint_rows(c)[0]["state"] == "verified" and len(c.writes) == 1
    c.ticket["lastTrackedModificationDateTime"] = "version-2"
    c.tick()
    assert result(c)["status"] == "failed_closed" and len(c.writes) == 1


def test_zero_budget_preserves_fresh_offline_intent_for_next_normal_tick(offline_case):
    c = offline_case()
    item = replace(candidate(), resource_id="321", source_queue="Help Desk I",
        source_version="version-1", context={**deepcopy(c.ticket), "_jason_source_status_label":"New"})
    outcome = c.dispatcher.sync(work_store=c.work_store, ticket_id=321, candidate=item, max_actions=0)
    assert outcome["status"] == "waiting_action_budget" and outcome["action_attempts"] == 0
    assert checkpoint_rows(c) == [] and c.work_store.augmentation_state(321, PLAYBOOK_ID) is None
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1


def test_actual_composition_reaches_full_offline_binding(offline_case, monkeypatch):
    from autonomous_remediation.autonomous_principal import AutonomousRequestFactory
    from jason_runtime.autonomy_worker_composition import build_autonomy_worker_maintenance
    from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
    import jason_runtime.json_registered_shadow as selection_module
    c = offline_case()
    monkeypatch.setattr(selection_module, "ReviewedShadowPolicyFile",
        lambda path:ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid()))
    built = build_autonomy_worker_maintenance(enabled=True,
        identity_authority=c.factory.authority, capabilities=c.factory.capabilities,
        approvals=c.factory.approvals, execution_ledger=c.factory.execution_ledger,
        orchestrator=c.transport, work_db=c.work_store.path, promotion_db=c.promotion.path,
        targeted_wake_db=c.root / "wakes.sqlite3", registered_policy_path=c.policy.path,
        registered_registry_path=c.root / "registry.sqlite3", audit=c.audit, interval_seconds=30)
    targeted, worker = built.services
    try:
        assert isinstance(worker.registered_ticket_dispatcher.request_factory, AutonomousRequestFactory)
        assert PLAYBOOK_ID in worker.registered_ticket_dispatcher.bindings
        worker.queue_source = c.queue
        c.worker = worker
        c.tick()
        assert result(c)["status"] == "verified" and len(c.writes) == 1
        assert result(c)["classification"] == "site_confirmed_up"
        assert worker.store.get(321) is None
    finally:
        targeted.store.close()
        worker.ticket_splitter.store.close()
        worker.store.close()
        worker.promotion_store.close()


@pytest.mark.parametrize("scenario", ["confirmed", "partial", "likely_up", "likely_down", "unknown", "large_site"])
def test_same_fixture_legacy_and_full_json_note_payload_and_material_fingerprint_match(offline_case, scenario):
    from jason_runtime.autonomy_shadow_runtime import GovernedAutonomyReadPort
    from jason_runtime.autonomy_worker_runtime import GovernedAutonomyActionPort

    legacy, registered = offline_case(), offline_case()
    records = [peer("server-1","Server-A"), peer("desktop-1","Desktop-A","Desktop",False)]
    if scenario == "partial":
        records.append(peer("desktop-2","Desktop-B","Desktop",False))
    elif scenario == "likely_up":
        records = [peer("d1","Desktop-A","Desktop",True), peer("d2","Desktop-B","Desktop",True)]
    elif scenario == "likely_down":
        records = [peer("d1","Desktop-A","Desktop",False), peer("d2","Desktop-B","Desktop",False)]
    elif scenario == "unknown":
        records = [peer("l1","Laptop-A","Laptop",True)]
    elif scenario == "large_site":
        records = [peer(f"d-{i}",f"Desktop-{i}","Desktop",True) for i in range(21)]
    for c in (legacy, registered):
        c.peer_records = deepcopy(records)
    legacy.promotion.put(replace(legacy.approval, approval_id="synthetic-legacy-offline",
                                 playbook_version="0.1.0"))
    legacy.worker.reads = GovernedAutonomyReadPort(request_factory=legacy.factory,
        orchestrator=legacy.transport, client_id="777", policy_id="synthetic-legacy-offline-read")
    legacy.worker.actions = GovernedAutonomyActionPort(request_factory=legacy.factory,
        orchestrator=legacy.transport, promotion_store=legacy.promotion, client_id="777")
    item = replace(candidate(), resource_id="321", source_queue="Help Desk I",
        source_version="version-1", context={**deepcopy(legacy.ticket), "_jason_source_status_label":"New"})
    legacy.worker._augment_offline_ticket_context(item)
    registered.tick()
    assert len(legacy.writes) == len(registered.writes) == 1
    assert legacy.writes[0].arguments == registered.writes[0].arguments
    assert legacy.work_store.last_note_fingerprint(321, PLAYBOOK_ID, TITLE) == (
        registered.work_store.last_note_fingerprint(321, PLAYBOOK_ID, TITLE))
    assert legacy.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"] == (
        registered.work_store.augmentation_state(321, PLAYBOOK_ID)["classification"])
    assert legacy.work_store.get(321) is None and registered.work_store.get(321) is None


@pytest.mark.parametrize("metadata", [
    {"hasMore": True},
    {"nextCursor": "another-page"},
    {"next_page_url": "https://provider.invalid/page/2"},
    {"pageDetails": {"nextPageUrl": "https://provider.invalid/page/2"}},
    {"total_count": 2},
    {"totalCount": 2},
    {"total_count": 0},
    {"total_count": "1"},
    {"pageDetails": []},
    {"has_more": "false"},
    {"pagination": {"has_more": True}},
    {"meta": {"pagination": {"total_count": 2}}},
    {"jasonPagination": {"requestedLimitSatisfied": True}},
    {"page_number": 2},
])
def test_incomplete_or_ambiguous_deb_page_is_optional_unknown(offline_case, metadata):
    c = offline_case()
    c.deb = [{"id":"deb-one", "name":"Fixture-PC", "status":"online"}]
    c.deb_metadata = metadata
    c.tick()
    assert result(c)["status"] == "verified"
    assert result(c)["classification"] == "site_confirmed_up"
    assert len(c.writes) == 1 and "DEBOnline=None" in c.notes[0]["description"]
    assert len([r for r in c.requests if r.capability_name == "backup.endpoint.asset.search"]) == 1
    assert_no_legacy(c)


def test_explicit_complete_deb_metadata_preserves_corroboration(offline_case):
    c = offline_case()
    c.deb = [{"id":"deb-one", "name":"Fixture-PC", "status":"online"}]
    c.deb_metadata = {"total_count":1, "hasMore":False,
        "pageDetails":{"count":1, "nextPageUrl":None},
        "pagination":{"page_number":1, "total_pages":1}}
    c.tick()
    assert result(c)["status"] == "verified" and len(c.writes) == 1
    assert "DEBOnline=True" in c.notes[0]["description"]
    assert_no_legacy(c)
