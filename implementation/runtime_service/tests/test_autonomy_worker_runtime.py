from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from types import SimpleNamespace

from autonomous_remediation.autonomous_queue_worker import QueueCandidate
from jason_runtime.autonomy_worker_runtime import (
    BACKUPIQ_SCOPE,
    OperationalAutonomyError,
    OperationalAutonomyMaintenance,
    OperationalWork,
    SQLiteOperationalWorkStore,
    VULSCAN_SCOPE,
    VULSCAN_SPLIT_SCOPE,
)
from jason_runtime.ticket_split_runtime import SQLiteTicketSplitStore, TicketSplitExecutor


class PromotionStore:
    def __init__(self, promoted=("datto_edr_av",)):
        self.promoted = set(promoted)

    def find_scope_approved(self, **kwargs):
        if kwargs.get("playbook_id") not in self.promoted:
            return None
        return SimpleNamespace(
            approval_id="approval-owner",
            allowed_capabilities=(
                "automation.component.execute",
                "service.ticket.note.create",
                "service.ticket.note.update",
                "service.ticket.update",
                "service.ticket.client.notification.create",
            ),
        )


class ExactPromotionStore:
    def __init__(self, approved_scopes=()):
        self.approved_scopes = set(approved_scopes)

    def find_scope_approved(self, **kwargs):
        key = (
            kwargs.get("playbook_id"),
            kwargs.get("playbook_version"),
        )
        if key not in self.approved_scopes:
            return None
        return SimpleNamespace(
            approval_id="approval-owner-exact",
            allowed_capabilities=tuple(kwargs.get("required_capabilities") or ()),
        )


class QueueSource:
    def __init__(self, candidate):
        self.candidate = candidate

    def reconcile_candidates(self):
        context = dict(self.candidate.context)
        if (
            str(self.candidate.source_queue).strip().casefold() != "jason"
            and "_jason_source_status_label" not in context
        ):
            # Production Autotask discovery always supplies the source-status
            # marker. Keep generic worker fixtures shaped like live candidates.
            context["_jason_source_status_label"] = "New"
        return (replace(self.candidate, context=context),)


class Reads:
    def __init__(self):
        self.job_status = "completed"
        self.ticket_notes = []
        self.notification_history_reads = 0
        self.notification_history_arguments = []
        self.resource_license_types = {
            29682899: 1,
            29682888: 7,
            29682911: 7,
            29682922: 7,
        }

    def execute(self, capability, arguments):
        if capability == "service.ticket.notes.search":
            return {
                "status": "succeeded",
                "evidence": {"data": {"items": list(self.ticket_notes)}},
            }
        if capability == "service.notification.history.search":
            self.notification_history_arguments.append(dict(arguments))
            if arguments.get("company_id") != 597 or arguments.get("ticket_id") != 141183:
                return {"status": "failed", "error_code": "INVALID_CAPABILITY_ARGUMENTS"}
            self.notification_history_reads += 1
            items = []
            if self.notification_history_reads > 1:
                items = [{
                    "id": self.notification_history_reads,
                    "ticketID": int(arguments["ticket_id"]),
                    "recipientEmailAddress": "chris.benton@e-gai.com",
                    "templateName": "Ticket - Update ticket notification 12082024",
                }]
            return {
                "status": "succeeded",
                "evidence": {"data": {"items": items}},
            }
        if capability == "service.resource.read":
            resource_id = int(arguments["resource_id"])
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": resource_id,
                            "licenseType": self.resource_license_types.get(resource_id, 1),
                        }
                    }
                },
            }
        if capability == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": 1583,
                            "companyID": 507,
                            "isActive": True,
                            "referenceNumber": "device-uid-1",
                            "referenceTitle": "PC-1",
                        }
                    }
                },
            }
        if capability == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "device-uid-1",
                        "hostname": "PC-1",
                        "online": True,
                    }
                },
            }
        if capability == "automation.job.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "job": {
                        "resource_id": arguments["resource_id"],
                        "status": self.job_status,
                    }
                },
            }
        if capability == "automation.job.output.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "resource_id": arguments["resource_id"],
                    "outputs": [
                        {
                            "component_uid": arguments["component_uid"],
                            "stream": "stdout",
                            "text": "Status=Healthy\nEDRVersion=3.17.1",
                        }
                    ],
                },
            }
        raise AssertionError(capability)


class Actions:
    def __init__(self):
        self.calls = []
        self.jobs = 0

    def execute(self, scope, capability, arguments):
        self.calls.append((scope.playbook_id, capability, arguments))
        if capability == "automation.component.execute":
            self.jobs += 1
            return {
                "data": {
                    "job_uid": f"job-{self.jobs}",
                    "job_status": "active",
                }
            }
        if capability == "service.ticket.update":
            payload = arguments.get("payload") or {}
            verified = [key for key in payload if key != "id"]
            return {
                "data": {
                    "jasonVerification": {
                        "readbackVerified": True,
                        "ticketId": payload.get("id"),
                        "verifiedFields": verified,
                    }
                }
            }
        return {}


def candidate(title="[Monitor] Antivirus status issue"):
    return QueueCandidate(
        resource_id="140933",
        priority=100,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140933,
            "ticketNumber": "T20260925.9999",
            "title": title,
            "companyID": 507,
            "configurationItemID": 1583,
            "_jason_source_status_label": "New",
        },
    )


@pytest.mark.parametrize(
    ("queue_name", "status_label"),
    (
        ("Help Desk I", "New"),
        ("Help Desk II", "New"),
        ("Help Desk I", "Emergency"),
    ),
)
def test_help_desk_intake_status_is_continuously_admission_eligible(
    tmp_path: Path,
    queue_name: str,
    status_label: str,
):
    base = candidate()
    item = replace(
        base,
        source_queue=queue_name,
        context={
            **base.context,
            "_jason_source_status_label": status_label,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is not None
    assert any(
        capability == "service.ticket.update"
        and arguments["payload"].get("queueID") == "Jason"
        for _, capability, arguments in actions.calls
    )
    store.close()


def test_help_desk_in_progress_is_assessed_but_not_admitted(tmp_path: Path):
    base = candidate()
    item = replace(
        base,
        source_queue="Help Desk I",
        context={
            **base.context,
            "_jason_source_status_label": "In Progress",
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is None
    assert store.classification_state(140933) == "not_actionable"
    assert actions.calls == []
    store.close()




def _owned_device_candidate(*, status_label: str = "In Progress") -> QueueCandidate:
    return QueueCandidate(
        resource_id="140933",
        priority=100,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 140933,
            "ticketNumber": "T20260925.9999",
            "title": "[Monitor] Antivirus status issue",
            "companyID": 507,
            "configurationItemID": 1583,
            "_jason_source_status_label": status_label,
        },
    )


class UnverifiedClaimActions(Actions):
    def execute(self, scope, capability, arguments):
        if capability == "service.ticket.update":
            self.calls.append((scope.playbook_id, capability, arguments))
            payload = arguments.get("payload") or {}
            if payload.get("queueID") == "Jason":
                return {
                    "data": {
                        "jasonVerification": {
                            "readbackVerified": False,
                            "ticketId": payload.get("id"),
                            "verifiedFields": [],
                        }
                    }
                }
        return super().execute(scope, capability, arguments)


def test_claim_must_verify_jason_queue_before_diagnostics(tmp_path: Path):
    actions = UnverifiedClaimActions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    maintenance = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        interval_seconds=60,
    )

    maintenance.tick()

    capabilities = [call[1] for call in actions.calls]
    assert capabilities[0] == "service.ticket.update"
    assert "automation.component.execute" not in capabilities
    persisted = store.get(140933)
    assert persisted is not None
    assert persisted.phase == "blocked"
    assert store.list_open() == ()


class OfflineReads(Reads):
    def execute(self, capability, arguments):
        if capability == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "device-uid-1",
                        "hostname": "PC-1",
                        "online": False,
                    }
                },
            }
        return super().execute(capability, arguments)


class DebOnlineWhileDrmmOfflineReads(OfflineReads):
    def execute(self, capability, arguments):
        if capability == "backup.endpoint.asset.search":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "items": [
                            {
                                "id": "deb-current",
                                "name": "PC-1",
                                "status": "online",
                                "backupEnabled": True,
                                "lastSuccessfulBackupTimestamp": "2026-09-30T17:20:00Z",
                            }
                        ]
                    }
                },
            }
        return super().execute(capability, arguments)


class DebOfflineWhileDrmmOfflineReads(OfflineReads):
    def execute(self, capability, arguments):
        if capability == "backup.endpoint.asset.search":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "items": [
                            {
                                "id": "deb-offline",
                                "name": "PC-1",
                                "status": "offline",
                                "backupEnabled": True,
                                "lastOnlineTimestamp": "2026-09-29T17:20:00Z",
                            }
                        ]
                    }
                },
            }
        return super().execute(capability, arguments)


def test_recoverable_block_is_retried_after_backoff(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="blocked",
        last_reason="governed read failed: CAPABILITY_INVOCATION_FAILED",
        updated_at="2026-09-28T00:00:00+00:00",
    ))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    current = store.get(140933)
    assert current is not None
    assert current.phase == "health_wait"
    assert any(capability == "automation.component.execute" for _, capability, _ in actions.calls)
    store.close()


def test_identity_resolution_block_remains_terminal(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="blocked",
        last_reason="structured hostname did not resolve to one active same-company configuration item",
        updated_at="2026-09-28T00:00:00+00:00",
    ))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    current = store.get(140933)
    assert current is not None
    assert current.phase == "blocked"
    assert actions.calls == []
    store.close()


def test_owned_offline_ticket_moves_to_waiting_device_access_without_active_slot(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(_owned_device_candidate()),
        reads=OfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.phase == "waiting_device_access:claim"
    assert work.company_id == 507
    assert work.configuration_item_id == 1583
    assert work.device_uid == "device-uid-1"
    assert work.hostname == "PC-1"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "status": "Waiting Device Access"}]
    store.close()


def test_waiting_device_access_offline_is_idempotent(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(_owned_device_candidate(status_label="Waiting Device Access")),
        reads=OfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.phase == "waiting_device_access:claim"
    assert work.device_uid == "device-uid-1"
    assert work.hostname == "PC-1"
    assert actions.calls == []
    store.close()


def test_orphaned_waiting_device_completed_ticket_retires_local_wait(tmp_path: Path):
    class EmptyQueueSource:
        def reconcile_candidates(self):
            return ()

    class TicketReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                assert arguments == {"resource_id": 140933, "page_size": 2}
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "items": [
                                {
                                    "id": 140933, "companyID": 507,
                                    "ticketNumber": "T20260925.9999",
                                    "status": 5,
                                    "completedDate": "2026-09-30T11:32:22.750Z",
                                }
                            ]
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="waiting_device_access:health_wait",
        last_reason="endpoint offline",
    ))
    worker = OperationalAutonomyMaintenance(
        queue_source=EmptyQueueSource(), reads=TicketReads(), actions=actions,
        store=store, promotion_store=PromotionStore(), max_active_work_items=2,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "complete"
    assert "stale Waiting Device Access" in current.last_reason
    assert actions.calls == []
    store.close()


def test_orphaned_waiting_device_read_failure_does_not_abort_scan_with_canonical_audit(tmp_path: Path):
    # Regression for production issues #787/#790: audit diagnostics must use the canonical envelope.
    class EmptyQueueSource:
        def reconcile_candidates(self):
            return ()

    class DeniedTicketReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                assert arguments == {"resource_id": 140933, "page_size": 2}
                raise PermissionError("INFORMATION_RELEASE_DENIED")
            return super().execute(capability, arguments)

    class CanonicalAudit:
        def __init__(self):
            self.events = []

        def append(self, event_type, payload):
            for key in (
                "execution_id",
                "correlation_id",
                "organization_id",
                "principal_id",
                "capability_name",
                "stage",
            ):
                assert payload[key]
            self.events.append((event_type, dict(payload)))

    audit = CanonicalAudit()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="waiting_device_access:health_wait",
        last_reason="endpoint offline",
    ))
    worker = OperationalAutonomyMaintenance(
        queue_source=EmptyQueueSource(),
        reads=DeniedTicketReads(),
        actions=Actions(),
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
        audit=audit,
    )

    worker.tick()

    latest = store.latest_scan()
    assert latest is not None
    assert latest.evaluated == 0
    assert any(
        event_type == "autonomy.waiting_device_reverse_reconcile.failed"
        for event_type, _ in audit.events
    )
    assert any(
        event_type == "orchestration.capability.completed"
        for event_type, _ in audit.events
    )
    store.close()


def test_orphaned_waiting_device_open_ticket_stops_without_psa_override(tmp_path: Path):
    class EmptyQueueSource:
        def reconcile_candidates(self):
            return ()

    class TicketReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                assert arguments == {"resource_id": 140933, "page_size": 2}
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"items": [{"id": 140933, "companyID": 507,
                                                  "ticketNumber": "T20260925.9999",
                                                  "status": 1, "completedDate": None}]}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="waiting_device_access:health_wait",
        last_reason="endpoint offline",
    ))
    worker = OperationalAutonomyMaintenance(
        queue_source=EmptyQueueSource(), reads=TicketReads(), actions=actions,
        store=store, promotion_store=PromotionStore(), max_active_work_items=2,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "escalated"
    assert "preserve authoritative PSA/human state" in current.last_reason
    assert actions.calls == []
    store.close()


@pytest.mark.parametrize("field,value", [
    ("companyID", 999),
    ("ticketNumber", "T20260925.0001"),
    ("status", 7),
])
def test_orphaned_waiting_device_reconciliation_fails_closed_on_bad_identity_or_status(
    tmp_path: Path, field: str, value: object,
):
    class EmptyQueueSource:
        def reconcile_candidates(self):
            return ()

    class TicketReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                assert arguments == {"resource_id": 140933, "page_size": 2}
                ticket = {
                    "id": 140933, "companyID": 507,
                    "ticketNumber": "T20260925.9999",
                    "status": 5, "completedDate": "2026-09-30T11:32:22.750Z",
                }
                ticket[field] = value
                return {"status": "succeeded",
                        "evidence": {"data": {"items": [ticket]}}}
            return super().execute(capability, arguments)

    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(OperationalWork(
        ticket_id=140933, ticket_number="T20260925.9999",
        title="Antivirus status issue",
        playbook_id="datto_edr_av", source_queue="Jason",
        company_id=507, configuration_item_id=1583,
        device_uid="device-uid-1", hostname="PC-1",
        phase="waiting_device_access:health_wait",
        last_reason="endpoint offline",
    ))
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=EmptyQueueSource(), reads=TicketReads(),
        actions=actions, store=store,
        promotion_store=PromotionStore(),
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert store.get(140933).phase == "waiting_device_access:health_wait"
    assert actions.calls == []
    store.close()


def test_waiting_device_access_online_returns_to_in_progress_and_resumes(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(_owned_device_candidate(status_label="Waiting Device Access")),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.phase == "health_wait"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[0] == {
        "id": 140933,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }
    store.close()


def test_health_only_edr_ticket_is_admitted_but_threat_ticket_is_not():
    assert OperationalAutonomyMaintenance._is_health_only_edr_ticket(
        candidate().context
    )
    assert not OperationalAutonomyMaintenance._is_health_only_edr_ticket(
        candidate("Security Threat detected - Antivirus status").context
    )


def test_verified_healthy_ticket_is_claimed_documented_and_completed(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    first = store.get(140933)
    assert first is not None
    assert first.phase == "health_wait"
    assert first.job_uid == "job-1"

    worker.tick()
    final = store.get(140933)
    assert final is not None
    assert final.phase == "complete"
    assert final.repair_attempts == 0

    ticket_updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert ticket_updates[0] == {
        "id": 140933,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }
    assert ticket_updates[-1] == {"id": 140933, "status": "Complete"}

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_name"].startswith(
        "Check Datto EDR/AV Status"
    )

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert "Status=Healthy" in note_calls[0]["description"]
    store.close()



def test_duplicate_note_is_suppressed_across_terminal_work_reconsideration(tmp_path: Path):
    from jason_runtime.autonomy_worker_runtime import OperationalWork

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="escalated",
        last_reason="same terminal evidence",
    )

    assert worker._write_note(work, "Same result.", "Jason - Diagnostic") is True
    store.put(work)
    store.delete(work.ticket_id)
    assert worker._write_note(work, "Same   result.", "Jason - Diagnostic") is False

    note_calls = [
        args for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    store.close()


def test_semantic_cross_origin_note_dedup_ignores_origin_title_and_wording(tmp_path: Path):
    from jason_runtime.autonomy_worker_runtime import OperationalWork

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="BackupIQ: Backup for asset is not available",
        playbook_id="backupiq_endpoint_backup",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="backupiq_investigate",
        last_reason="same evidence",
    )

    assert worker._write_note(
        work,
        "Technician-triggered diagnostic: both sources show the endpoint offline.",
        "Jason - Technician Backup Diagnostic",
        semantic_class="true_offline_both_sources",
        evidence_fingerprint="a" * 64,
        origin="technician",
    ) is True
    assert worker._write_note(
        work,
        "Autonomous diagnostic reached the same material conclusion with different wording.",
        "Jason - BackupIQ - Diagnostic",
        semantic_class="true_offline_both_sources",
        evidence_fingerprint="a" * 64,
        origin="autonomous",
    ) is False
    assert worker._write_note(
        work,
        "Material evidence changed and should produce one new note.",
        "Jason - BackupIQ - Diagnostic",
        semantic_class="true_offline_both_sources",
        evidence_fingerprint="b" * 64,
        origin="scheduled",
    ) is True

    note_calls = [
        args for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 2
    store.close()


def test_legacy_note_fingerprint_seeds_canonical_key_without_duplicate_write(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="escalated",
        last_reason="technician review required",
    )
    legacy_title = "Jason - Diagnostic"
    legacy_body = "Same result."
    legacy_encoded = json.dumps(
        {"title": legacy_title, "body": legacy_body},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    legacy_fingerprint = hashlib.sha256(legacy_encoded).hexdigest()
    store.remember_note_fingerprint(
        work.ticket_id,
        work.playbook_id,
        legacy_title,
        legacy_fingerprint,
    )

    assert worker._write_note(work, legacy_body, legacy_title) is False
    assert not [
        args for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    canonical_fingerprint = store.last_note_fingerprint(
        work.ticket_id,
        work.playbook_id,
        "Jason - Human Review Required",
    )
    assert canonical_fingerprint
    assert canonical_fingerprint != legacy_fingerprint
    store.close()


def test_completion_fails_closed_without_terminal_readback_verification(tmp_path: Path):
    class NoReadbackActions(Actions):
        def execute(self, scope, capability, arguments):
            if capability == "service.ticket.update" and arguments.get("payload", {}).get("status") == "Complete":
                self.calls.append((scope.playbook_id, capability, arguments))
                return {"data": {"jasonVerification": {"readbackVerified": False, "verifiedFields": []}}}
            return super().execute(scope, capability, arguments)

    actions = NoReadbackActions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    from jason_runtime.autonomy_worker_runtime import OperationalWork, OperationalAutonomyError
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="health_wait",
    )

    try:
        worker._complete(work, "Status=Healthy\nEDRVersion=3.17.1")
    except OperationalAutonomyError:
        pass
    else:
        raise AssertionError("completion must fail closed when terminal readback is not verified")

    assert store.get(140933) is None
    assert not [
        args for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    store.close()


def test_nonhealthy_health_check_runs_one_repair_then_verifies(tmp_path: Path):
    class RepairReads(Reads):
        def __init__(self):
            super().__init__()
            self.output_reads = 0

        def execute(self, capability, arguments):
            if capability == "automation.job.output.read":
                self.output_reads += 1
                text = (
                    "Status=IssuesFound\nAVHealthy=False"
                    if self.output_reads == 1
                    else "Status=Healthy\nAVHealthy=True"
                )
                return {
                    "status": "succeeded",
                    "evidence": {
                        "outputs": [
                            {
                                "component_uid": arguments["component_uid"],
                                "stream": "stdout",
                                "text": text,
                            }
                        ]
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    reads = RepairReads()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    clock = iter((0.0, 31.0, 62.0, 93.0, 124.0)).__next__
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        interval_seconds=30,
        monotonic=clock,
    )

    worker.tick()  # claim + health dispatch
    worker.tick()  # nonhealthy -> repair_dispatch
    assert store.get(140933).phase == "repair_dispatch"
    worker.tick()  # repair dispatch
    assert store.get(140933).phase == "repair_wait"
    worker.tick()  # repair completed -> verify_dispatch
    assert store.get(140933).phase == "verify_dispatch"
    worker.tick()  # verify dispatch
    assert store.get(140933).phase == "verify_wait"

    component_names = [
        args["component_name"]
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_names == [
        "Check Datto EDR/AV Status AOT Ver 12122025-1",
        "Datto EDR Force Reinstall and Upgrade [WIN] AOT 09162024",
        "Check Datto EDR/AV Status AOT Ver 12122025-1",
    ]
    assert store.get(140933).repair_attempts == 1
    store.close()


def test_worker_accepts_provider_native_datto_device_identity(tmp_path: Path):
    class RawEndpointReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "uid": "device-uid-1",
                            "hostname": "PC-1",
                            "online": True,
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=RawEndpointReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.phase == "health_wait"
    assert work.device_uid == "device-uid-1"
    assert work.hostname == "PC-1"
    store.close()


def test_worker_uses_rmm_audit_hostname_when_reference_title_is_generic(tmp_path: Path):
    class GenericTitleReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 1583,
                                "companyID": 507,
                                "isActive": True,
                                "referenceNumber": "device-uid-1",
                                "referenceTitle": "Mac",
                                "rmmDeviceAuditHostname": "PC-1",
                            }
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=GenericTitleReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.device_uid == "device-uid-1"
    assert work.hostname == "PC-1"
    assert work.phase == "health_wait"
    store.close()


def test_exact_resource_id_can_bind_when_ci_display_title_is_not_hostname(tmp_path: Path):
    class GenericTitleNoAuditHostnameReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 1583,
                                "companyID": 507,
                                "isActive": True,
                                "referenceNumber": "device-uid-1",
                                "referenceTitle": "Mac",
                            }
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=GenericTitleNoAuditHostnameReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.device_uid == "device-uid-1"
    assert work.hostname == "PC-1"
    assert work.phase == "health_wait"
    store.close()


def test_legacy_hostname_mismatch_block_is_retryable():
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="Antivirus status is Not running for PC-1",
        playbook_id="datto_edr_av",
        source_queue="Monitoring Alert",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="blocked",
        last_reason="Autotask CI and DRMM hostname do not match",
    )
    assert OperationalAutonomyMaintenance._block_is_retryable(work) is True


def dns_candidate(title="DNS Agent service isStopped for PC-1"):
    return QueueCandidate(
        resource_id="140944",
        priority=90,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140944,
            "ticketNumber": "T20260926.0001",
            "title": title,
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )


def test_dns_ticket_requires_dns_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(dns_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("datto_edr_av",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140944) is None
    assert actions.calls == []
    store.close()


def test_dns_ticket_runs_standing_safe_diagnostic_then_escalates(tmp_path: Path):
    class DnsReads(Reads):
        def execute(self, capability, arguments):
            if capability == "automation.job.output.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "outputs": [
                            {
                                "component_uid": arguments["component_uid"],
                                "stream": "stdout",
                                "text": (
                                    "INCIDENT_CLASSIFICATION=agent_corrupt_or_partial\n"
                                    "FILTERING_SERVICE=Stopped\n"
                                    "SERVICE_MANAGER=Running\n"
                                    "DNS_RESOLUTION=Success"
                                ),
                            }
                        ]
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(dns_candidate()),
        reads=DnsReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("datto_edr_av", "dns_agent_diagnostic")),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    first = store.get(140944)
    assert first is not None
    assert first.playbook_id == "dns_agent_diagnostic"
    assert first.phase == "dns_diagnostic_wait"

    worker.tick()
    final = store.get(140944)
    assert final is not None
    assert final.phase == "escalated"
    assert "remediation branch requires separate accepted authority" in final.last_reason

    component_calls = [
        args
        for playbook_id, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_name"] == (
        "DNSFilter / DNS Agent Diagnostic [WIN] AOT Ver 09242026"
    )
    assert component_calls[0]["component_uid"] == (
        "c3340a58-48d5-457b-bc30-5fd79e5ad8b1"
    )

    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert update_calls == [
        {
            "id": 140944,
            "queueID": "Jason",
            "status": "In Progress",
            "billingCodeID": "Remote Support",
        },
        {"id": 140944, "queueID": "Help Desk I", "status": "New"},
    ]

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert "No service restart" in note_calls[0]["description"]
    store.close()


def security_candidate(title="SET-03 - Windows Security Log unreadable"):
    return QueueCandidate(
        resource_id="140955",
        priority=95,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140955,
            "ticketNumber": "T20260926.0002",
            "title": title,
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )


def test_security_log_ticket_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(security_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("datto_edr_av", "dns_agent_diagnostic")),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140955) is None
    assert actions.calls == []
    store.close()


def test_security_log_healthy_quick_test_documents_and_stops_before_alert_cleanup(
    tmp_path: Path,
):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(security_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=("datto_edr_av", "dns_agent_diagnostic", "security_log_self_heal")
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    first = store.get(140955)
    assert first is not None
    assert first.playbook_id == "security_log_self_heal"
    assert first.phase == "security_quick_wait"

    worker.tick()
    final = store.get(140955)
    assert final is not None
    assert final.phase == "escalated"
    assert final.repair_attempts == 0
    assert "cleanup remains separately gated" in final.last_reason

    component_calls = [
        args
        for playbook_id, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_name"] == (
        "Security Log Quick Test [WIN] AOT Ver 12012025-1"
    )

    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert update_calls == [
        {
            "id": 140955,
            "queueID": "Jason",
            "status": "In Progress",
            "billingCodeID": "Remote Support",
        },
        {"id": 140955, "queueID": "Help Desk I", "status": "New"},
    ]

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert "No repair was required" in note_calls[0]["description"]
    store.close()


def test_security_log_unhealthy_runs_one_self_heal_then_verifies(tmp_path: Path):
    class SecurityReads(Reads):
        def __init__(self):
            super().__init__()
            self.output_reads = 0

        def execute(self, capability, arguments):
            if capability == "automation.job.output.read":
                self.output_reads += 1
                text = (
                    "Status=Unhealthy\nSecurityLogReadable=False"
                    if self.output_reads == 1
                    else "Status=Healthy\nSecurityLogReadable=True"
                )
                return {
                    "status": "succeeded",
                    "evidence": {
                        "outputs": [
                            {
                                "component_uid": arguments["component_uid"],
                                "stream": "stdout",
                                "text": text,
                            }
                        ]
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    reads = SecurityReads()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(security_candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=("datto_edr_av", "dns_agent_diagnostic", "security_log_self_heal")
        ),
        interval_seconds=30,
        monotonic=iter((0.0, 31.0, 62.0, 93.0, 124.0, 155.0)).__next__,
    )

    worker.tick()
    worker.tick()
    assert store.get(140955).phase == "security_repair_dispatch"
    worker.tick()
    assert store.get(140955).phase == "security_repair_wait"
    worker.tick()
    assert store.get(140955).phase == "security_verify_dispatch"
    worker.tick()
    assert store.get(140955).phase == "security_verify_wait"
    worker.tick()

    final = store.get(140955)
    assert final.phase == "escalated"
    assert final.repair_attempts == 1
    assert "cleanup remains separately gated" in final.last_reason

    component_names = [
        args["component_name"]
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_names == [
        "Security Log Quick Test [WIN] AOT Ver 12012025-1",
        "Security Log Self-Heal [WIN] AOT Ver 11262025-2",
        "Security Log Quick Test [WIN] AOT Ver 12012025-1",
    ]
    store.close()


def post_candidate(title="Power-On-Self-Test (POST) errors occurred during the last system startup."):
    return QueueCandidate(
        resource_id="141004",
        priority=95,
        source_queue="Monitoring Alert",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141004,
            "ticketNumber": "T20260923.0075",
            "title": title,
            "companyID": 311,
            "configurationItemID": 1583,
            "_jason_source_status_label": "New",
        },
    )


def test_post_ticket_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(post_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=("datto_edr_av", "dns_agent_diagnostic", "security_log_self_heal")
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(141004) is None
    assert actions.calls == []
    store.close()


def test_post_protected_recurring_target_documents_and_escalates(tmp_path: Path):
    class PostReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 1583,
                                "companyID": 311,
                                "isActive": True,
                                "referenceNumber": "device-uid-1",
                                "referenceTitle": "PC-1",
                            }
                        }
                    },
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "device-uid-1",
                            "hostname": "PC-1",
                            "online": True,
                            "reboot_required": False,
                            "operating_system": "Microsoft HyperV Server 2012",
                            "device_type": {
                                "category": "Server",
                                "type": "Main System Chassis",
                            },
                        }
                    },
                }
            if capability == "endpoint.alert.history.search":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "alerts": [
                                {
                                    "alertUid": "post-1",
                                    "ticketNumber": "T20260923.0075",
                                    "alertContext": {
                                        "description": "Power-On-Self-Test (POST) errors occurred"
                                    },
                                },
                                {
                                    "alertUid": "post-2",
                                    "ticketNumber": "T20260726.0006",
                                    "alertContext": {
                                        "description": "Power-On-Self-Test (POST) errors occurred"
                                    },
                                },
                            ]
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(post_candidate()),
        reads=PostReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    first = store.get(141004)
    assert first is not None
    assert first.playbook_id == "post_error_investigation"

    final = store.get(141004)
    assert final is not None
    assert final.phase == "escalated"
    assert "requires technician review" in final.last_reason

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_calls == []

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    body = note_calls[0]["description"]
    assert "ProtectedRole=Yes" in body
    assert "Recurring=Yes" in body
    assert "No reboot" in body
    store.close()


def test_offline_high_priority_candidates_do_not_starve_online_post_ticket(tmp_path: Path):
    class MultiQueueSource:
        def reconcile_candidates(self):
            offline_one = candidate("[Monitor] Antivirus status issue")
            offline_one = QueueCandidate(
                resource_id="140901",
                priority=10000,
                source_queue="Monitoring Alert",
                owned_by_jason=False,
                urgent=True,
                context={
                    **offline_one.context,
                    "id": 140901,
                    "ticketNumber": "T20260926.0901",
                    "configurationItemID": 1901,
                },
            )
            offline_two = QueueCandidate(
                resource_id="140902",
                priority=9999,
                source_queue="Monitoring Alert",
                owned_by_jason=False,
                urgent=False,
                context={
                    **offline_one.context,
                    "id": 140902,
                    "ticketNumber": "T20260926.0902",
                    "configurationItemID": 1902,
                },
            )
            online_post = post_candidate()
            return (offline_one, offline_two, online_post)

    class StarvationReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                rid = int(arguments["resource_id"])
                if rid in {1901, 1902}:
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "data": {
                                "item": {
                                    "id": rid,
                                    "companyID": 507,
                                    "isActive": True,
                                    "referenceNumber": f"offline-{rid}",
                                    "referenceTitle": f"OFFLINE-{rid}",
                                }
                            }
                        },
                    }
                if rid == 1583:
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "data": {
                                "item": {
                                    "id": 1583,
                                    "companyID": 311,
                                    "isActive": True,
                                    "referenceNumber": "device-uid-1",
                                    "referenceTitle": "PC-1",
                                }
                            }
                        },
                    }
            if capability == "endpoint.device.read":
                rid = arguments["resource_id"]
                if str(rid).startswith("offline-"):
                    suffix = str(rid).split("-")[-1]
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "record": {
                                "resource_id": rid,
                                "hostname": f"OFFLINE-{suffix}",
                                "online": False,
                            }
                        },
                    }
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "device-uid-1",
                            "hostname": "PC-1",
                            "online": True,
                            "reboot_required": False,
                            "operating_system": "Microsoft HyperV Server 2012",
                            "device_type": {"category": "Server"},
                        }
                    },
                }
            if capability == "endpoint.alert.history.search":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "alerts": [
                                {
                                    "alertUid": "post-1",
                                    "ticketNumber": "T20260923.0075",
                                    "alertContext": {
                                        "description": "Power-On-Self-Test (POST) errors occurred"
                                    },
                                },
                                {
                                    "alertUid": "post-2",
                                    "ticketNumber": "T20260726.0006",
                                    "alertContext": {
                                        "description": "Power-On-Self-Test (POST) errors occurred"
                                    },
                                },
                            ]
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=MultiQueueSource(),
        reads=StarvationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    offline_one_work = store.get(140901)
    offline_two_work = store.get(140902)
    assert offline_one_work is not None
    assert offline_two_work is not None
    assert offline_one_work.phase == "waiting_device_access:claim"
    assert offline_two_work.phase == "waiting_device_access:claim"
    assert store.list_open() == ()
    post = store.get(141004)
    assert post is not None
    assert post.phase == "escalated"
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert note_calls[0]["ticketID"] == 141004
    store.close()


def unexpected_shutdown_candidate():
    return QueueCandidate(
        resource_id="141099",
        priority=95,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 141099,
            "ticketNumber": "T20260926.0100",
            "title": (
                "The previous system shutdown at 10:00:00 AM on 9/26/2026 "
                "was unexpected. for PC-1"
            ),
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )


def test_unexpected_shutdown_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(unexpected_shutdown_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(141099) is None
    assert actions.calls == []
    store.close()


def test_unexpected_shutdown_correlates_small_site_and_closes_after_clean_health_checks(
    tmp_path: Path,
):
    incident_ms = 1790416800000

    class ShutdownReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.read":
                rid = str(arguments["resource_id"])
                if rid == "device-uid-1":
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "record": {
                                "resource_id": "device-uid-1",
                                "hostname": "PC-1",
                                "site": "Site A",
                                "online": True,
                                "reboot_required": False,
                                "device_type": {
                                    "category": "Desktop",
                                    "type": "Desktop",
                                },
                            }
                        },
                    }
                if rid == "device-uid-2":
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "record": {
                                "resource_id": "device-uid-2",
                                "hostname": "PC-2",
                                "site": "Site A",
                                "online": True,
                                "device_type": {
                                    "category": "Desktop",
                                    "type": "Desktop",
                                },
                            }
                        },
                    }
                if rid == "device-uid-vm":
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "record": {
                                "resource_id": "device-uid-vm",
                                "hostname": "VM-1",
                                "site": "Site A",
                                "online": True,
                                "device_type": {
                                    "category": "Server",
                                    "type": "Virtual Machine",
                                },
                            }
                        },
                    }
            if capability == "endpoint.device.search":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "resource_matches": [
                            {"resource_id": "device-uid-1", "hostname": "PC-1"},
                            {"resource_id": "device-uid-2", "hostname": "PC-2"},
                            {"resource_id": "device-uid-vm", "hostname": "VM-1"},
                        ]
                    },
                }
            if capability == "endpoint.powershell.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"stdout": "[]"}},
                }
            if capability == "endpoint.alert.history.search":
                rid = str(arguments["resource_id"])
                if rid == "device-uid-1":
                    alerts = [
                        {
                            "alertUid": "shutdown-current",
                            "ticketNumber": "T20260926.0100",
                            "timestamp": incident_ms,
                            "alertContext": {
                                "code": "6008",
                                "description": "The previous system shutdown was unexpected.",
                            },
                        },
                        {
                            "alertUid": "shutdown-prior",
                            "ticketNumber": "T20260920.0001",
                            "timestamp": incident_ms - 5 * 24 * 60 * 60 * 1000,
                            "alertContext": {
                                "code": "6008",
                                "description": "The previous system shutdown was unexpected.",
                            },
                        },
                    ]
                elif rid == "device-uid-2":
                    alerts = [
                        {
                            "alertUid": "shutdown-peer",
                            "ticketNumber": "T20260926.0101",
                            "timestamp": incident_ms + 4 * 60 * 1000,
                            "alertContext": {
                                "code": "6008",
                                "description": "The previous system shutdown was unexpected.",
                            },
                        }
                    ]
                else:
                    alerts = [
                        {
                            "alertUid": "shutdown-vm",
                            "ticketNumber": "T20260926.0102",
                            "timestamp": incident_ms + 2 * 60 * 1000,
                            "alertContext": {
                                "code": "6008",
                                "description": "The previous system shutdown was unexpected.",
                            },
                        }
                    ]
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"alerts": alerts}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(unexpected_shutdown_candidate()),
        reads=ShutdownReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    final = store.get(141099)
    assert final is not None
    assert final.playbook_id == "unexpected_shutdown"
    assert final.phase == "complete"
    assert "SITE_CORRELATED_SMALL_SITE" in final.last_reason

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_calls == []

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    body = note_calls[0]["description"]
    assert "ShutdownEvents30d=2" in body
    assert "SITE_CORRELATED_SMALL_SITE" in body
    assert "AffectedPhysicalDevicesPlusMinus15Min=2" in body
    assert "StorageHealthRisk=No" in body
    assert "No CHKDSK repair" in body
    store.close()


def backupiq_candidate():
    return QueueCandidate(
        resource_id="141185",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141185,
            "ticketNumber": "T20260925.0003",
            "title": "BackupIQ: Backup for asset is not available for Atomic Plumbing & Drain Cleaning",
            "companyID": 333,
            "configurationItemID": 1259,
            "createDate": "2026-09-25T09:00:00Z",
        },
    )


@pytest.mark.parametrize("asset", ["SOS-50767", "SyntheticAsset"])
def test_backupiq_unassigned_company_recovers_from_exact_endpoint_and_ci(tmp_path: Path, asset: str):
    class RecoveryReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                if str(arguments.get("hostname") or "").casefold() == asset.casefold():
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "resource_matches": [
                                {
                                    "resource_id": "a241a6c6-c477-e7d3-4d1f-c878aaf92ce2",
                                    "hostname": asset,
                                }
                            ]
                        },
                    }
                return {"status": "succeeded", "evidence": {"resource_matches": []}}
            if capability == "service.configuration.search":
                assert "company_id" not in arguments
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "items": [
                                {
                                    "id": 433,
                                    "companyID": 878,
                                    "isActive": True,
                                    "referenceNumber": "a241a6c6-c477-e7d3-4d1f-c878aaf92ce2",
                                    "referenceTitle": asset,
                                }
                            ]
                        }
                    },
                }
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 433,
                                "companyID": 878,
                                "isActive": True,
                                "referenceNumber": "a241a6c6-c477-e7d3-4d1f-c878aaf92ce2",
                                "referenceTitle": asset,
                            }
                        }
                    },
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "a241a6c6-c477-e7d3-4d1f-c878aaf92ce2",
                            "hostname": asset,
                            "online": False,
                        }
                    },
                }
            return super().execute(capability, arguments)

    candidate = QueueCandidate(
        resource_id="141679",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141679,
            "ticketNumber": "T20260929.0041",
            "title": "BackupIQ: Backup for asset is not available for Star of the Sea Catholic Church",
            "description": f"Asset: {asset}; backup is not available.",
            "companyID": 0,
            "configurationItemID": None,
            "createDate": "2026-09-30T00:52:00Z",
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate),
        reads=RecoveryReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    work = worker._admit(candidate, BACKUPIQ_SCOPE)

    assert work.company_id == 878
    assert work.configuration_item_id == 433
    assert work.device_uid == "a241a6c6-c477-e7d3-4d1f-c878aaf92ce2"
    assert work.hostname == asset
    update_payloads = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {"id": 141679, "configurationItemID": 433} not in update_payloads
    store.close()


def test_backupiq_provider_asset_without_rmm_endpoint_hands_off_human_review(tmp_path: Path):
    class MissingEndpointReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                return {"status": "succeeded", "evidence": {"resource_matches": []}}
            if capability == "service.configuration.search":
                if str(arguments.get("name") or "").casefold() == "sos-50767":
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "data": {
                                "items": [
                                    {
                                        "id": 433,
                                        "companyID": 878,
                                        "isActive": True,
                                        "referenceNumber": "stale-rmm-uid",
                                        "referenceTitle": "SOS-50767",
                                    }
                                ]
                            }
                        },
                    }
                return {"status": "succeeded", "evidence": {"data": {"items": []}}}
            if capability == "backup.endpoint.asset.search":
                assert arguments["company_id"] == 878
                assert arguments["name"] == "SOS-50767"
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "items": [
                                {
                                    "id": "0XX3NXQH2",
                                    "name": "SOS-50767",
                                    "status": "offline",
                                }
                            ]
                        }
                    },
                }
            return super().execute(capability, arguments)

    candidate = QueueCandidate(
        resource_id="141679",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141679,
            "ticketNumber": "T20260929.0041",
            "title": "BackupIQ: Backup for asset is not available for Star of the Sea Catholic Church",
            "description": "Asset: SOS-50767; backup is not available.",
            "companyID": 0,
            "configurationItemID": None,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate), reads=MissingEndpointReads(), actions=actions, store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    try:
        worker._admit(candidate, BACKUPIQ_SCOPE)
    except OperationalAutonomyError as exc:
        worker._record_admission_failure(candidate, BACKUPIQ_SCOPE, exc)
    else:
        raise AssertionError("missing managed endpoint must not be admitted")

    work = store.get(141679)
    assert work is not None
    assert work.phase == "escalated"
    assert work.company_id == 878
    assert work.configuration_item_id == 433
    assert work.hostname == "SOS-50767"
    update_payloads = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {"id": 141679, "queueID": "Help Desk I", "status": "Human Review"} in update_payloads
    note_payloads = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert any(payload["title"] == "Jason - Human Review Required" for payload in note_payloads)
    assert any(
        "managed Datto RMM endpoint is no longer present" in payload["description"]
        for payload in note_payloads
    )
    store.close()


def test_backupiq_unassigned_company_does_not_guess_ambiguous_endpoint(tmp_path: Path):
    class AmbiguousReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                if str(arguments.get("hostname") or "").casefold() == "sos-50767":
                    return {
                        "status": "succeeded",
                        "evidence": {
                            "resource_matches": [
                                {"resource_id": "uid-1", "hostname": "SOS-50767"},
                                {"resource_id": "uid-2", "hostname": "SOS-50767"},
                            ]
                        },
                    }
                return {"status": "succeeded", "evidence": {"resource_matches": []}}
            if capability == "service.configuration.search":
                return {"status": "succeeded", "evidence": {"data": {"items": []}}}
            return super().execute(capability, arguments)

    candidate = QueueCandidate(
        resource_id="141679",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141679,
            "ticketNumber": "T20260929.0041",
            "title": "BackupIQ: Backup for asset is not available for Star of the Sea Catholic Church",
            "description": "Asset: SOS-50767; backup is not available.",
            "companyID": 0,
            "configurationItemID": None,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate), reads=AmbiguousReads(), actions=actions, store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    try:
        worker._admit(candidate, BACKUPIQ_SCOPE)
    except OperationalAutonomyError:
        pass
    else:
        raise AssertionError("ambiguous endpoint correlation must fail closed")
    store.close()


@pytest.mark.parametrize("description", ["Asset: One\nAsset: Two", "Asset: multiple words", "Asset: 10.0.0.1", "Asset: "])
def test_backupiq_asset_field_fails_closed_on_ambiguity(description):
    with pytest.raises(OperationalAutonomyError):
        OperationalAutonomyMaintenance._backupiq_asset_hint(description)


def test_backupiq_worker_read_error_retains_safe_reason_without_payload(tmp_path):
    class DeniedReads(Reads):
        def execute(self, capability, arguments):
            if capability == "backup.endpoint.asset.search":
                return {"status": "failed", "error_code": "NO_MATCHING_AUTHORITY_GRANT", "payload": "synthetic-private-value"}
            return super().execute(capability, arguments)
    worker, store, _ = _backupiq_worker(tmp_path, DeniedReads())
    result = worker._deb_asset_selection(company_id=333, hostname="SyntheticAsset")
    assert result.state.value == "unavailable"
    assert "NO_MATCHING_AUTHORITY_GRANT" in result.reason
    assert "synthetic-private-value" not in result.reason
    assert result.asset is None
    store.close()


@pytest.mark.parametrize("description", ["Asset: DifferentSyntheticAsset", "Asset: One\nAsset: Two"])
def test_backupiq_existing_ci_cannot_override_explicit_asset_conflict(tmp_path, description):
    candidate_value = replace(backupiq_candidate(), context={**backupiq_candidate().context, "description": description})
    reads = BackupIQScenarioReads(drmm_online=False, provider_status="offline", last_success=None)
    worker, store, actions = _backupiq_worker(tmp_path, reads, candidate_value=candidate_value)
    with pytest.raises(OperationalAutonomyError):
        worker._admit(candidate_value, BACKUPIQ_SCOPE)
    assert not actions.calls
    store.close()


def test_backupiq_scope_is_owner_approved_version_1_2_0():
    from jason_runtime.autonomy_worker_runtime import BACKUPIQ_SCOPE

    assert BACKUPIQ_SCOPE.playbook_id == "backupiq_endpoint_backup"
    assert BACKUPIQ_SCOPE.playbook_version == "1.2.0"
    assert BACKUPIQ_SCOPE.policy_id == "playbook-autonomy:backupiq_endpoint_backup"
    assert BACKUPIQ_SCOPE.required_action_capabilities == (
        "automation.component.execute",
        "service.ticket.note.create",
        "service.ticket.update",
    )


def test_backupiq_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    worker.tick()

    assert store.get(141185) is None
    assert actions.calls == []
    store.close()


def test_backupiq_queue_normalization_precedes_active_capacity(tmp_path: Path):
    class MultiQueueSource:
        def reconcile_candidates(self):
            return (
                candidate(),
                replace(
                    backupiq_candidate(),
                    source_queue="Monitoring Alert",
                    owned_by_jason=False,
                ),
            )

    actions = Actions()
    reads = Reads()
    reads.job_status = "active"
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(
        OperationalWork(
            ticket_id=140933,
            ticket_number="T20260925.9999",
            title="[Monitor] Antivirus status issue",
            playbook_id="datto_edr_av",
            source_queue="Jason",
            company_id=507,
            configuration_item_id=1583,
            device_uid="device-uid-1",
            hostname="PC-1",
            phase="health_wait",
            job_uid="job-active",
            component_uid="component-active",
        )
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=MultiQueueSource(),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=("datto_edr_av", "backupiq_endpoint_backup")
        ),
        max_active_work_items=1,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {"id": 141185, "queueID": "Jason"} in update_calls
    assert store.get(141185) is None
    store.close()


def test_backupiq_offline_endpoint_waits_for_device_without_consuming_slot(tmp_path: Path):
    class BackupReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 1259,
                                "companyID": 333,
                                "isActive": True,
                                "referenceNumber": "backup-device-1",
                                "referenceTitle": "APD-50399",
                            }
                        }
                    },
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "backup-device-1",
                            "hostname": "APD-50399",
                            "online": False,
                            "reboot_required": False,
                        }
                    },
                }
            if capability == "backup.endpoint.asset.search":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "items": [
                                {
                                    "id": "backup-asset-1",
                                    "name": "APD-50399",
                                    "status": "offline",
                                    "backupEnabled": True,
                                    "lastSuccessfulBackupTimestamp": "2026-09-24T08:00:00Z",
                                    "lastOnlineTimestamp": "2026-09-24T09:00:00Z",
                                }
                            ]
                        }
                    },
                }
            if capability == "backup.backupiq.alert.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"items": [{"id": "alert-1"}]}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=BackupReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    worker.tick()

    work = store.get(141185)
    assert work is not None
    assert work.phase == "waiting_device_access:backupiq_investigate"
    assert "waiting for exact endpoint access" in work.last_reason
    assert store.list_open() == ()
    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_calls == []
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert note_calls[0]["title"] == "Jason - Technical Review"
    description = note_calls[0]["description"]
    assert "STATUS:" in description
    assert "FINDINGS:" in description
    assert "NEXT ACTION:" in description
    assert "JASON STATE:" in description
    assert "Classification=true_offline_both_sources" in description
    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert update_calls[0] == {
        "id": 141185,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }
    assert update_calls[-1] == {
        "id": 141185,
        "status": "Waiting Device Access",
    }
    assert all(payload.get("queueID") != "Help Desk I" for payload in update_calls)
    store.close()


def test_backupiq_legacy_offline_escalation_migrates_to_waiting(tmp_path: Path):
    class LegacyOfflineReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "backup-device-1",
                            "hostname": "APD-50399",
                            "online": False,
                            "reboot_required": False,
                        }
                    },
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(
        OperationalWork(
            ticket_id=141185,
            ticket_number="T20260925.0003",
            title="BackupIQ: Backup for asset is not available for Atomic Plumbing & Drain Cleaning",
            playbook_id="backupiq_endpoint_backup",
            source_queue="Jason",
            company_id=333,
            configuration_item_id=1259,
            device_uid="backup-device-1",
            hostname="APD-50399",
            phase="escalated",
            last_reason=(
                "BackupIQ diagnostic classified an inactive/offline endpoint; "
                "waiting/recheck automation remains separately gated."
            ),
        )
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=LegacyOfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(141185)
    assert work is not None
    assert work.phase == "waiting_device_access:backupiq_investigate"
    assert "Migrated legacy BackupIQ offline escalation" in work.last_reason
    assert store.list_open() == ()
    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert update_calls
    assert update_calls[-1] == {
        "id": 141185,
        "status": "Waiting Device Access",
    }
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert note_calls == []
    store.close()



class BackupIQScenarioReads(Reads):
    def __init__(
        self,
        *,
        drmm_online: bool,
        provider_status: str,
        last_success: str | None,
        current_alerts: bool = True,
        recovered_after_reinstall: bool = False,
    ):
        super().__init__()
        self.drmm_online = drmm_online
        self.provider_status = provider_status
        self.last_success = last_success
        self.current_alerts = current_alerts
        self.recovered_after_reinstall = recovered_after_reinstall
        self.asset_reads = 0

    def execute(self, capability, arguments):
        if capability == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {"data": {"item": {
                    "id": 1259,
                    "companyID": 333,
                    "isActive": True,
                    "referenceNumber": "backup-device-1",
                    "referenceTitle": "APD-50399",
                }}},
            }
        if capability == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {"record": {
                    "resource_id": "backup-device-1",
                    "hostname": "APD-50399",
                    "online": self.drmm_online,
                    "reboot_required": False,
                }},
            }
        if capability == "backup.endpoint.asset.search":
            self.asset_reads += 1
            status = self.provider_status
            last_success = self.last_success
            if self.recovered_after_reinstall and self.asset_reads > 1:
                status = "online"
                last_success = "2099-01-01T00:00:00Z"
            return {
                "status": "succeeded",
                "evidence": {"data": {"items": [{
                    "id": "backup-asset-1",
                    "name": "APD-50399",
                    "status": status,
                    "backupEnabled": True,
                    "lastSuccessfulBackupTimestamp": last_success,
                    "lastOnlineTimestamp": "2026-09-29T14:00:00Z",
                }]}},
            }
        if capability == "backup.backupiq.alert.search":
            return {
                "status": "succeeded",
                "evidence": {"data": {
                    "items": ([{"id": "alert-1"}] if self.current_alerts else [])
                }},
            }
        return super().execute(capability, arguments)


def _backupiq_worker(tmp_path: Path, reads, actions=None, candidate_value=None, times=None):
    actions = actions or Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate_value or backupiq_candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter(times or (0.0, 31.0, 62.0, 93.0, 124.0)).__next__,
    )
    return worker, store, actions


def test_backupiq_drmm_only_offline_hands_off_to_hd1_human_review(tmp_path: Path):
    worker, store, actions = _backupiq_worker(
        tmp_path,
        BackupIQScenarioReads(
            drmm_online=False,
            provider_status="online",
            last_success="2026-09-29T13:00:00Z",
        ),
    )

    worker.tick()

    final = store.get(141185)
    assert final is not None
    assert final.phase == "escalated"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[-1] == {
        "id": 141185,
        "queueID": "Help Desk I",
        "status": "Human Review",
    }
    assert not [
        args for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    notes = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert any("DRMMOnline=No" in note["description"] for note in notes)
    assert any("ProviderStatus=online" in note["description"] for note in notes)
    store.close()


def test_backupiq_backup_only_offline_runs_one_standing_safe_reinstall_and_verifies(
    tmp_path: Path,
):
    worker, store, actions = _backupiq_worker(
        tmp_path,
        BackupIQScenarioReads(
            drmm_online=True,
            provider_status="offline",
            last_success="2026-09-24T08:00:00Z",
            recovered_after_reinstall=True,
        ),
    )

    worker.tick()
    assert store.get(141185).phase == "backupiq_reinstall_dispatch"

    worker.tick()
    assert store.get(141185).phase == "backupiq_reinstall_wait"

    worker.tick()
    assert store.get(141185).phase == "waiting_recheck:backupiq_verify_reinstall"

    worker.tick()
    final = store.get(141185)
    assert final is not None
    assert final.phase == "complete"
    assert final.repair_attempts == 1

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_name"] == "Datto Endpoint Backup Agent v2 [WIN]"
    assert component_calls[0]["component_uid"] == "f39412b2-bfdc-4ac6-b4be-f2fa8bc5f967"
    assert component_calls[0]["variables"] == {}

    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[-1] == {"id": 141185, "status": "Complete"}
    store.close()


def test_backupiq_online_online_recent_success_can_reinstall_when_condition_persists(
    tmp_path: Path,
):
    worker, store, actions = _backupiq_worker(
        tmp_path,
        BackupIQScenarioReads(
            drmm_online=True,
            provider_status="online",
            last_success="2026-09-25T10:00:00Z",
            current_alerts=True,
        ),
        times=(0.0, 31.0),
    )

    worker.tick()
    assert store.get(141185).phase == "backupiq_reinstall_dispatch"
    worker.tick()

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_name"] == "Datto Endpoint Backup Agent v2 [WIN]"
    store.close()


def test_backupiq_online_online_recovered_without_current_condition_completes(
    tmp_path: Path,
):
    worker, store, actions = _backupiq_worker(
        tmp_path,
        BackupIQScenarioReads(
            drmm_online=True,
            provider_status="online",
            last_success="2026-09-25T10:00:00Z",
            current_alerts=False,
        ),
        times=(0.0,),
    )

    worker.tick()

    final = store.get(141185)
    assert final is not None
    assert final.phase == "complete"
    assert not [
        args for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[-1] == {"id": 141185, "status": "Complete"}
    store.close()


def test_backupiq_online_online_stale_backup_uses_reinstall_fallback(tmp_path: Path):
    worker, store, actions = _backupiq_worker(
        tmp_path,
        BackupIQScenarioReads(
            drmm_online=True,
            provider_status="online",
            last_success="2026-09-24T08:00:00Z",
            current_alerts=True,
        ),
        times=(0.0, 31.0),
    )

    worker.tick()
    assert store.get(141185).phase == "backupiq_reinstall_dispatch"
    worker.tick()

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_uid"] == "f39412b2-bfdc-4ac6-b4be-f2fa8bc5f967"
    store.close()


def test_backupiq_human_review_handoff_is_not_normalized_back_to_jason(tmp_path: Path):
    human_candidate = replace(
        backupiq_candidate(),
        source_queue="Help Desk I",
        owned_by_jason=False,
        context={
            **backupiq_candidate().context,
            "_jason_source_status_label": "Human Review",
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(
        OperationalWork(
            ticket_id=141185,
            ticket_number="T20260925.0003",
            title=human_candidate.context["title"],
            playbook_id="backupiq_endpoint_backup",
            source_queue="Jason",
            company_id=333,
            configuration_item_id=1259,
            device_uid="backup-device-1",
            hostname="APD-50399",
            phase="escalated",
            last_reason="Technician review required.",
        )
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(human_candidate),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert actions.calls == []
    assert store.get(141185).phase == "escalated"
    store.close()



def test_backupiq_second_reinstall_is_blocked_before_component_dispatch(tmp_path: Path):
    from jason_runtime.autonomy_worker_runtime import (
        BACKUPIQ_INSTALLER_NAME,
        BACKUPIQ_SCOPE,
        OperationalAutonomyError,
    )

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=141185,
        ticket_number="T20260925.0003",
        title=backupiq_candidate().context["title"],
        playbook_id=BACKUPIQ_SCOPE.playbook_id,
        source_queue="Jason",
        company_id=333,
        configuration_item_id=1259,
        device_uid="backup-device-1",
        hostname="APD-50399",
        phase="backupiq_reinstall_dispatch",
        repair_attempts=1,
    )

    try:
        worker._dispatch_component(
            work,
            BACKUPIQ_INSTALLER_NAME,
            "backupiq_reinstall_wait",
        )
    except OperationalAutonomyError as exc:
        assert "one per incident cycle" in str(exc)
    else:
        raise AssertionError("second BackupIQ reinstall did not fail closed")

    assert not [
        args for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    store.close()


def test_low_disk_matcher_recognizes_aem_drive_usage_title():
    title = (
        "E: Drive has 2,456.4 GB used out of 2,682.6 GB (92% Used) "
        "(has passed 90.0 % Used for 5 mins) for VMHOST"
    )
    assert OperationalAutonomyMaintenance._is_low_disk_ticket({"title": title}) is True


def low_disk_candidate():
    return QueueCandidate(
        resource_id="141101",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 141101,
            "ticketNumber": "T20260924.0078",
            "title": "C: Drive has 240 GB used out of 250 GB (96% Used) (has passed 90.0 % Used for 5 mins) for GAI-LT2830",
            "companyID": 597,
            "configurationItemID": 280,
            "createDate": "2026-01-01T00:00:00Z",
        },
    )


def test_low_disk_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(low_disk_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(141101) is None
    assert actions.calls == []
    store.close()


class LowDiskReads(Reads):
    def __init__(
        self,
        *,
        alert_open=True,
        storage_warning=False,
        sysmon_bytes=0,
        software_bytes=0,
        protected=False,
        free_gib=10,
    ):
        super().__init__()
        self.free_gib = free_gib
        self.audit_at = datetime.now(timezone.utc)
        self.alert_data_override = None
        self.alert_disk = "C:"
        self.alert_source_uid = "disk-device-1"
        self.alert_open = alert_open
        self.storage_warning = storage_warning
        self.sysmon_bytes = sysmon_bytes
        self.software_bytes = software_bytes
        self.protected = protected

    def execute(self, capability, arguments):
        if capability == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": 280,
                            "companyID": 597,
                            "isActive": True,
                            "referenceNumber": "disk-device-1",
                            "referenceTitle": "GAI-LT2830",
                        }
                    }
                },
            }
        if capability == "endpoint.device.read":
            category = "Server" if self.protected else "Laptop"
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "disk-device-1",
                        "hostname": "GAI-LT2830",
                        "online": True,
                        "last_audit": int((self.audit_at or datetime.now(timezone.utc)).timestamp() * 1000),
                        "reboot_required": False,
                        "device_type": {"category": category, "type": "Notebook"},
                        "operating_system": (
                            "Microsoft Windows Server 2022"
                            if self.protected
                            else "Microsoft Windows 11 Pro"
                        ),
                    }
                },
            }
        if capability == "endpoint.audit.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "audit": {
                        "logicalDisks": [
                            {
                                "description": "Local Fixed Disk",
                                "diskIdentifier": "C:",
                                "freespace": self.free_gib * 1024**3,
                                "size": 250 * 1024**3,
                            }
                        ]
                    },
                },
            }
        if capability == "endpoint.alert.search":
            items = []
            if self.alert_open:
                items = [{"alertUid": "disk-alert-1", "resolved": False,
                          "alertContext": {"@class": "perf_disk_usage_ctx", "diskName": self.alert_disk},
                          "alertSourceInfo": {"deviceUid": self.alert_source_uid}}]
            data = {"items": items, "pageDetails": {"count": len(items), "totalCount": len(items), "nextPageUrl": None}}
            return {
                "status": "succeeded",
                "evidence": {"data": data if self.alert_data_override is None else self.alert_data_override},
            }
        if capability == "endpoint.alert.history.search":
            alerts = []
            if self.storage_warning:
                alerts = [{"code": "7", "description": "disk bad block"}]
            return {
                "status": "succeeded",
                "evidence": {"data": {"alerts": alerts}},
            }
        if capability == "service.ticket.search":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "items": [
                            {
                                "id": 141000,
                                "title": "Low Disk Space - GAI-LT2830",
                            }
                        ]
                    }
                },
            }
        if capability == "endpoint.powershell.read":
            command = arguments["command"]
            payload = []
            if "Get-ChildItem C:\\" in command and "-Directory -Force" in command:
                payload = [
                    {"FullName": r"C:\Users", "Bytes": 180 * 1024**3},
                    {"FullName": r"C:\Windows", "Bytes": 42 * 1024**3},
                ]
            elif "Sort-Object Length -Descending" in command:
                payload = [
                    {
                        "FullName": r"C:\ProgramData\App\data.bin",
                        "Length": 28 * 1024**3,
                        "Extension": ".bin",
                    }
                ]
            elif "Win32_ShadowStorage" in command:
                payload = [{"UsedSpace": 2 * 1024**3}]
            elif "hiberfil.sys" in command:
                payload = [{"FullName": r"C:\hiberfil.sys", "Length": 6 * 1024**3}]
            elif "Get-PhysicalDisk" in command and "Get-StorageReliabilityCounter" not in command:
                payload = [
                    {
                        "FriendlyName": "NVMe Test",
                        "MediaType": "SSD",
                        "BusType": "NVMe",
                        "HealthStatus": "Warning" if self.storage_warning else "Healthy",
                        "OperationalStatus": "OK",
                        "Size": 250 * 1024**3,
                    }
                ]
            elif "Get-StorageReliabilityCounter" in command:
                payload = [{"ReadErrorsTotal": 0, "WriteErrorsTotal": 0}]
            elif "Get-Item C:\\Sysmon" in command:
                payload = (
                    [{"FullName": r"C:\Sysmon", "Bytes": self.sysmon_bytes}]
                    if self.sysmon_bytes
                    else []
                )
            elif "Win32_Service" in command:
                payload = []
            elif "SoftwareDistribution.bak_*" in command:
                payload = (
                    [
                        {
                            "FullName": r"C:\Windows\SoftwareDistribution.bak_20260901",
                            "Bytes": self.software_bytes,
                        }
                    ]
                    if self.software_bytes
                    else []
                )
            return {
                "status": "succeeded",
                "evidence": {"data": {"stdout": json.dumps(payload)}},
            }
        return super().execute(capability, arguments)


def _promoted_low_disk_worker(tmp_path: Path, reads, actions=None):
    actions = actions or Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(low_disk_candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
                "low_disk_space",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter(float(value * 31) for value in range(100)).__next__,
    )
    return worker, store, actions


def _expire_low_disk_grace(store):
    current = store.get(141101)
    assert current is not None
    started = datetime.now(timezone.utc) - timedelta(minutes=20)
    store.put(
        replace(
            current,
            phase="waiting_recheck:low_disk_investigate",
            last_reason=f"low_disk_grace_started_at={started.isoformat()}; expired",
        )
    )


def test_low_disk_waits_for_existing_autotask_cleanup(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        LowDiskReads(),
    )

    worker.tick()

    current = store.get(141101)
    assert current is not None
    assert current.phase == "waiting_recheck:low_disk_investigate"
    assert "Autotask-triggered Disk Cleanup" in current.last_reason
    assert not [
        call for call in actions.calls
        if call[1] == "automation.component.execute"
    ]
    assert not [
        call for call in actions.calls
        if call[1] == "service.ticket.note.create"
    ]
    store.close()


def _expire_low_disk_healthy_dwell(store):
    current = store.get(141101)
    started = datetime.now(timezone.utc) - timedelta(minutes=16)
    reason = re.sub(r"low_disk_healthy_audit_at=[^;,]+", f"low_disk_healthy_audit_at={started.isoformat()}", current.last_reason)
    assert reason != current.last_reason
    store.put(replace(current, last_reason=reason))


def test_low_disk_recovered_after_autotask_cleanup_completes(tmp_path: Path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)

    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    _expire_low_disk_healthy_dwell(store)
    worker.tick()

    final = store.get(141101)
    assert final is not None
    assert final.phase == "complete"
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    assert "existing Autotask-triggered cleanup" in note_calls[0]["description"]
    store.close()


def test_low_disk_structured_open_alert_without_text_never_completes(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(tmp_path, LowDiskReads(free_gib=35))
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_healthy_audit_at" not in store.get(141101).last_reason
    store.close()


def test_low_disk_clear_alert_with_unhealthy_capacity_does_not_complete(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(tmp_path, LowDiskReads(alert_open=False))
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_healthy_audit_at" not in store.get(141101).last_reason
    store.close()


def test_low_disk_threshold_jitter_resets_sustained_proof(tmp_path: Path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert "low_disk_healthy_audit_at" in store.get(141101).last_reason
    reads.free_gib = 25  # Exactly 10% free is not healthy above the configured limit.
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_healthy_audit_at" not in store.get(141101).last_reason
    reads.free_gib = 35
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_healthy_audit_at" in store.get(141101).last_reason
    store.close()


def test_low_disk_incomplete_alert_page_fails_closed(tmp_path: Path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    reads.alert_data_override = {"items": [], "pageDetails": {"count": 0, "totalCount": 1, "nextPageUrl": "next"}}
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "incomplete" in store.get(141101).last_reason
    store.close()


def test_low_disk_wrong_alert_device_fails_closed(tmp_path: Path):
    reads = LowDiskReads(free_gib=35)
    reads.alert_source_uid = "different-device"
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "identity" in store.get(141101).last_reason
    store.close()


def test_low_disk_stale_audit_never_completes(tmp_path: Path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    reads.audit_at = datetime.now(timezone.utc) - timedelta(hours=1)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert store.get(141101).phase == "escalated"
    assert "unavailable" in store.get(141101).last_reason
    store.close()


@pytest.mark.parametrize("invalid", [
    {"items": [], "bounded": True, "pageDetails": {"totalCount": 0, "count": 0}},
    {"items": [], "bounded": False, "pageDetails": None},
    {"items": [], "bounded": False, "item_count_returned": 1},
    {"items": [{"alertUid": "one", "resolved": False, "alertContext": {"@class": ""}, "alertSourceInfo": {"deviceUid": "disk-device-1"}}], "bounded": False},
])
def test_low_disk_invalid_collection_never_treated_as_clear(tmp_path, invalid):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    reads.alert_data_override = invalid
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert store.get(141101).phase == "blocked"
    store.close()


def test_low_disk_contradictory_monitor_never_dispatches_cleanup(tmp_path):
    worker, store, actions = _promoted_low_disk_worker(tmp_path, LowDiskReads(free_gib=35, sysmon_bytes=12 * 1024**3))
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()
    assert store.get(141101).phase == "escalated"
    assert not [call for call in actions.calls if call[1] == "automation.component.execute"]
    store.close()


def test_low_disk_changed_audit_timestamp_blocks_completion(tmp_path):
    class MovingAudit(LowDiskReads):
        def execute(self, capability, arguments):
            result = super().execute(capability, arguments)
            if capability == "endpoint.audit.read":
                self.audit_at += timedelta(seconds=1)
            return result
    worker, store, actions = _promoted_low_disk_worker(tmp_path, MovingAudit(alert_open=False, free_gib=35))
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "timestamp changed" in store.get(141101).last_reason
    store.close()


def test_low_disk_duplicate_alert_uid_rejects_incomplete_evidence(tmp_path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    record = {"alertUid": "one", "resolved": False, "alertContext": {"@class": "perf_disk_usage_ctx", "diskName": "E:"}, "alertSourceInfo": {"deviceUid": "disk-device-1"}}
    reads.alert_data_override = {"items": [record, record], "pageDetails": {"totalCount": 2, "count": 2}}
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "duplicate" in store.get(141101).last_reason
    store.close()


def test_low_disk_repeat_links_exact_unresolved_primary_without_cleanup(tmp_path):
    class PrimaryReads(LowDiskReads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.read" and arguments.get("ticket_id") == 141100:
                return {"status": "succeeded", "evidence": {"data": {"items": [{"id": 141100, "companyID": 597, "configurationItemID": 280, "title": low_disk_candidate().context["title"], "status": "Human Review"}]}}}
            return super().execute(capability, arguments)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, PrimaryReads(sysmon_bytes=12 * 1024**3))
    store.put(OperationalWork(ticket_id=141100, ticket_number="T20260101.0001", title=low_disk_candidate().context["title"], playbook_id="low_disk_space", source_queue="Monitoring Alert", company_id=597, configuration_item_id=280, device_uid="disk-device-1", hostname="GAI-LT2830", phase="escalated"))
    worker.tick()
    current = store.get(141101)
    assert current.phase == "escalated" and "low_disk_repeat_of=141100" in current.last_reason
    assert not [args for _, cap, args in actions.calls if cap == "automation.component.execute" or (cap == "service.ticket.update" and args["payload"].get("status") == "Complete")]
    note_calls = [args for _, cap, args in actions.calls if cap == "service.ticket.note.create"]
    assert len(note_calls) == 1 and "T20260101.0001" in note_calls[0]["payload"]["description"]
    store.close()


def test_low_disk_old_healthy_marker_cannot_prove_sustained_recovery(tmp_path):
    reads = LowDiskReads(alert_open=False, free_gib=35)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    current = store.get(141101)
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    reason = re.sub(r"low_disk_healthy_audit_at=[^;,]+", f"low_disk_healthy_audit_at={old}", current.last_reason)
    store.put(replace(current, last_reason=reason))
    reads.audit_at = datetime.now(timezone.utc)
    worker.tick()
    assert store.get(141101).phase == "escalated"
    store.close()


def test_low_disk_repeat_higher_id_primary_with_existing_repair(tmp_path):
    class PriorReads(LowDiskReads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.read" and arguments.get("ticket_id") == 141102:
                return {"status": "succeeded", "evidence": {"data": {"items": [{"id": 141102, "companyID": 597, "configurationItemID": 280, "title": low_disk_candidate().context["title"], "status": "In Progress"}]}}}
            return super().execute(capability, arguments)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, PriorReads())
    store.put(OperationalWork(ticket_id=141102, ticket_number="T20260101.0002", title=low_disk_candidate().context["title"], playbook_id="low_disk_space", source_queue="Monitoring Alert", company_id=597, configuration_item_id=280, device_uid="disk-device-1", hostname="GAI-LT2830", phase="waiting_recheck:low_disk_verify", repair_attempts=1))
    worker.tick()
    assert store.get(141101).phase == "escalated"
    assert "low_disk_repeat_of=141102" in store.get(141101).last_reason
    store.close()



def test_low_disk_psa_closed_primary_with_retained_job_never_recleans(tmp_path):
    class ClosedPriorReads(LowDiskReads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.read" and arguments.get("ticket_id") == 141100:
                return {"status": "succeeded", "evidence": {"data": {"items": [{
                    "id": 141100, "companyID": 597, "configurationItemID": 280,
                    "title": low_disk_candidate().context["title"], "status": "Complete",
                }]}}}
            return super().execute(capability, arguments)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, ClosedPriorReads(sysmon_bytes=12 * 1024**3))
    primary = OperationalWork(ticket_id=141100, ticket_number="T20260101.0001",
        title=low_disk_candidate().context["title"], playbook_id="low_disk_space",
        source_queue="Monitoring Alert", company_id=597, configuration_item_id=280,
        device_uid="disk-device-1", hostname="GAI-LT2830", phase="blocked",
        repair_attempts=1, job_uid="retained-cleanup", component_uid="retained-component")
    store.put(primary)
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "unresolved retained provider job" in store.get(141101).last_reason
    assert store.get(141100).job_uid == "retained-cleanup"
    assert not [call for call in actions.calls if call[1] == "automation.component.execute"]
    store.close()


@pytest.mark.parametrize("failure", ["legacy_selection", "stale_audit", "server", "recovered", "closed_alert", "missing_target", "malformed_dependency"])
def test_low_disk_cleanup_dispatch_rechecks_exact_scope_and_current_evidence(tmp_path, failure):
    reads = LowDiskReads(sysmon_bytes=12 * 1024**3)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()
    current = store.get(141101)
    assert current.phase == "low_disk_sysmon_cleanup_dispatch"
    if failure == "legacy_selection":
        store.put(replace(current, last_reason="Selected approved cleanup target=sysmon."))
    elif failure == "stale_audit":
        reads.audit_at = datetime.now(timezone.utc) - timedelta(hours=1)
    elif failure == "server":
        reads.protected = True
    elif failure == "recovered":
        reads.free_gib = 35
    elif failure == "closed_alert":
        reads.alert_open = False
    elif failure == "missing_target":
        reads.sysmon_bytes = 0
    elif failure == "malformed_dependency":
        original = reads.execute
        def malformed(capability, arguments):
            if capability == "endpoint.powershell.read" and "Win32_Service" in arguments["command"]:
                return {"status": "succeeded", "evidence": {"data": {"stdout": "not JSON"}}}
            return original(capability, arguments)
        reads.execute = malformed
    worker.tick()
    assert store.get(141101).phase in {"blocked", "escalated"}
    assert "Low-disk cleanup" in store.get(141101).last_reason
    assert store.get(141101).repair_attempts == 0
    assert not [call for call in actions.calls if call[1] == "automation.component.execute"]
    store.close()


@pytest.mark.parametrize("failure", ["stale_or_unknown", "wrong_id", "missing_id"])
def test_low_disk_unknown_cleanup_job_never_drops_retained_identity(tmp_path, failure):
    class UnknownJobReads(LowDiskReads):
        def execute(self, capability, arguments):
            if capability == "automation.job.read":
                job = {"status": "stale_or_unknown" if failure == "stale_or_unknown" else "completed",
                       "resource_id": "different-job" if failure == "wrong_id" else arguments["resource_id"]}
                if failure == "missing_id": job.pop("resource_id")
                return {"status": "succeeded", "evidence": {"data": {"job": job}}}
            return super().execute(capability, arguments)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, UnknownJobReads(sysmon_bytes=12 * 1024**3))
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()
    worker.tick()
    before = store.get(141101)
    assert before.phase == "low_disk_cleanup_wait" and before.job_uid
    worker.tick()
    after = store.get(141101)
    assert after.phase == "blocked" and after.job_uid == before.job_uid
    assert after.component_uid == before.component_uid and after.repair_attempts == 1
    assert len([call for call in actions.calls if call[1] == "automation.component.execute"]) == 1
    store.close()

def test_low_disk_unknown_prior_status_fails_closed(tmp_path):
    class UnknownPriorReads(LowDiskReads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.read" and arguments.get("ticket_id") == 141100:
                return {"status": "succeeded", "evidence": {"data": {"items": [{"id": 141100, "companyID": 597, "configurationItemID": 280, "title": low_disk_candidate().context["title"], "status": "unknown-value"}]}}}
            return super().execute(capability, arguments)
    worker, store, actions = _promoted_low_disk_worker(tmp_path, UnknownPriorReads())
    store.put(OperationalWork(ticket_id=141100, ticket_number="T20260101.0001", title=low_disk_candidate().context["title"], playbook_id="low_disk_space", source_queue="Monitoring Alert", company_id=597, configuration_item_id=280, device_uid="disk-device-1", hostname="GAI-LT2830", phase="escalated"))
    worker.tick()
    assert store.get(141101).phase == "blocked"
    assert "open status is unverified" in store.get(141101).last_reason
    assert not [call for call in actions.calls if call[1] == "automation.component.execute"]
    store.close()


def test_low_disk_prior_different_volume_or_client_never_links(tmp_path):
    worker, store, actions = _promoted_low_disk_worker(tmp_path, LowDiskReads())
    primary = OperationalWork(ticket_id=141098, ticket_number="T20260101.0001", title=low_disk_candidate().context["title"], playbook_id="low_disk_space", source_queue="Monitoring Alert", company_id=888, configuration_item_id=280, device_uid="disk-device-1", hostname="GAI-LT2830", phase="escalated")
    store.put(primary)
    store.put(replace(primary, ticket_id=141099, company_id=597, title=primary.title.replace("C:", "E:", 1)))
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_repeat_of" not in store.get(141101).last_reason
    store.close()


def test_low_disk_root_cause_note_is_relevant_and_capacity_oriented(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        LowDiskReads(),
    )
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()

    final = store.get(141101)
    assert final is not None
    assert final.phase == "escalated"
    assert "no further approved autonomous cleanup target" in final.last_reason

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    body = note_calls[-1]["description"]
    assert r"C:\Users - 180.0 GB" in body
    assert "larger capacity" in body
    assert "Recurrence: 1 prior low-disk ticket" in body
    assert "VSS/shadow copies - 2.0 GB" in body
    assert "ReadErrorsTotal" not in body
    assert "ACTION REQUIRED" not in body
    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {"id": 141101, "queueID": "Help Desk I", "status": "Human Review"} in update_calls
    store.close()


def test_low_disk_storage_health_warning_prevents_cleanup(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        LowDiskReads(
            storage_warning=True,
            sysmon_bytes=20 * 1024**3,
        ),
    )
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()

    final = store.get(141101)
    assert final is not None
    assert final.phase == "escalated"
    assert "Storage-health evidence" in final.last_reason
    assert not [
        call for call in actions.calls
        if call[1] == "automation.component.execute"
    ]
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert "Drive replacement should be reviewed" in note_calls[-1]["description"]
    store.close()


def test_low_disk_failed_sysmon_dependency_read_never_authorizes_cleanup(tmp_path: Path):
    class MissingDependencyEvidenceReads(LowDiskReads):
        def execute(self, capability, arguments):
            if (
                capability == "endpoint.powershell.read"
                and "Win32_Service" in arguments.get("command", "")
            ):
                return {
                    "status": "failed",
                    "error_code": "DEPENDENCY_EVIDENCE_UNAVAILABLE",
                }
            return super().execute(capability, arguments)

    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        MissingDependencyEvidenceReads(sysmon_bytes=20 * 1024**3),
    )
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()

    final = store.get(141101)
    assert final is not None
    assert final.phase == "escalated"
    assert not [
        call for call in actions.calls
        if call[1] == "automation.component.execute"
    ]
    store.close()


def test_low_disk_softwaredistribution_cleanup_is_review_bound(tmp_path: Path):
    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        LowDiskReads(software_bytes=14 * 1024**3),
    )
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()

    final = store.get(141101)
    assert final is not None
    assert final.phase == "escalated"
    assert not [
        call for call in actions.calls
        if call[1] == "automation.component.execute"
    ]
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    body = note_calls[-1]["description"]
    assert "SoftwareDistribution backup folders - 14.0 GB" in body
    assert "destructive/review-bound" in body
    store.close()


def test_low_disk_runs_one_narrow_cleanup_then_verifies_monitor(tmp_path: Path):
    reads = LowDiskReads(sysmon_bytes=12 * 1024**3)
    worker, store, actions = _promoted_low_disk_worker(
        tmp_path,
        reads,
    )
    worker.tick()
    _expire_low_disk_grace(store)
    worker.tick()
    assert store.get(141101).phase == "low_disk_sysmon_cleanup_dispatch"

    worker.tick()
    current = store.get(141101)
    assert current.phase == "low_disk_cleanup_wait"
    assert current.repair_attempts == 1

    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_verify"

    reads.alert_open = False
    reads.free_gib = 35
    current = store.get(141101)
    completed = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    reason = re.sub(r"low_disk_cleanup_completed_at=[^;]+", f"low_disk_cleanup_completed_at={completed}", current.last_reason)
    store.put(replace(current, last_reason=reason))
    reads.audit_at = datetime.now(timezone.utc)
    worker.tick()
    assert store.get(141101).phase == "waiting_recheck:low_disk_verify"
    _expire_low_disk_healthy_dwell(store)
    worker.tick()

    final = store.get(141101)
    assert final.phase == "complete"
    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert len(component_calls) == 1
    assert component_calls[0]["component_uid"] == (
        "97ddcdd5-2b74-4a4b-9516-cc872af6a7b6"
    )
    store.close()


def vulscan_candidate():
    return QueueCandidate(
        resource_id="141183",
        priority=100,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=True,
        context={
            "id": 141183,
            "ticketNumber": "T20260925.0001",
            "title": "Vulnerability Detected by VulScan - GAI-DT2850",
            "description": (
                "Issue: Missing Critical Security Patch - "
                "2026-09 Security Update (KB5124008) (26100.9445)\n"
                "Issue: Missing Critical Security Patch - "
                "2026-09 .NET Framework Security Update (KB5126052)"
            ),
            "companyID": 597,
            "configurationItemID": 68,
        },
    )


class VulscanBranchReads(Reads):
    def __init__(self, patch_status: str):
        super().__init__()
        self.patch_status = patch_status

    def execute(self, capability, arguments):
        if capability == "service.configuration.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "item": {
                            "id": 68,
                            "companyID": 597,
                            "isActive": True,
                            "referenceNumber": "vul-device-1",
                            "referenceTitle": "GAI-DT2850",
                        }
                    }
                },
            }
        if capability == "endpoint.device.read":
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": "vul-device-1",
                        "hostname": "GAI-DT2850",
                        "online": True,
                        "reboot_required": False,
                    }
                },
            }
        if capability == "endpoint.patch.search":
            kb = str(arguments["kb"])
            return {
                "status": "succeeded",
                "evidence": {
                    "data": {
                        "patches": [
                            {
                                "kbArticleId": kb.replace("KB", ""),
                                "installStatus": self.patch_status,
                                "rebootRequired": False,
                            }
                        ],
                        "match_count": 1,
                        "exact_selector_match": True,
                        "ambiguous": False,
                    }
                },
            }
        return super().execute(capability, arguments)


def test_vulscan_core_scope_remains_eligible_without_client_disposition_promotion(
    tmp_path: Path,
):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=VulscanBranchReads("NOT_APPROVED"),
        actions=actions,
        store=store,
        promotion_store=ExactPromotionStore(
            approved_scopes=(("vulscan_missing_patch", "1.0.0"),)
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(141183)
    assert current is not None
    assert current.phase == "waiting_patch_approval"
    assert any(
        capability == "service.ticket.update"
        and (arguments.get("payload") or {}).get("status") == "Waiting Patch Approval"
        for _, capability, arguments in actions.calls
    )
    assert not any(
        capability == "service.ticket.client.notification.create"
        for _, capability, _ in actions.calls
    )
    store.close()


@pytest.fixture
def legacy_gai_vulscan_policy(monkeypatch):
    """Exercise preserved receipt safety with an explicit test-only override."""
    import jason_runtime.autonomy_worker_runtime as worker_module
    from jason_runtime.vulscan_client_policy import (
        VulScanDispositionPolicy, VulScanPolicyOverride, resolve_vulscan_policy,
    )

    legacy = VulScanDispositionPolicy(
        terminal_status="Close Pending",
        primary_contact_id=30684489,
        client_notification_required=True,
        client_notification_template_id="vulscan-approved-or-installed-v1",
        continue_patch_monitoring=True,
    )
    override = VulScanPolicyOverride("client", "597", legacy)

    def isolated(*, client_id=None, site_id=None, device_id=None, user_id=None,
                 ticket_id=None):
        return resolve_vulscan_policy(
            client_id=client_id, site_id=site_id, device_id=device_id,
            user_id=user_id, ticket_id=ticket_id,
            overrides=(override,),
        )

    monkeypatch.setattr(worker_module, "resolve_vulscan_policy", isolated)


@pytest.mark.usefixtures("legacy_gai_vulscan_policy")
def test_vulscan_client_disposition_waits_then_resumes_on_exact_v11_promotion(
    tmp_path: Path,
):
    reads = VulscanBranchReads("INSTALLED")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    promotions = ExactPromotionStore(
        approved_scopes=(("vulscan_missing_patch", "1.0.0"),)
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=reads,
        vulscan_notification_reads=reads,
        actions=actions,
        store=store,
        promotion_store=promotions,
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()

    waiting = store.get(141183)
    assert waiting is not None
    assert waiting.phase == "waiting_client_notification_authority"
    assert store.list_open() == ()
    assert not any(
        capability == "service.ticket.client.notification.create"
        for _, capability, _ in actions.calls
    )
    assert not any(
        capability == "service.ticket.update"
        and (args.get("payload") or {}).get("status") == "Close Pending"
        for _, capability, args in actions.calls
    )

    promotions.approved_scopes.add(("vulscan_missing_patch", "1.1.0"))
    worker.tick()

    final = store.get(141183)
    assert final is not None
    assert final.phase == "complete"
    assert reads.notification_history_arguments
    assert all(args == {"company_id": 597, "ticket_id": 141183, "page_size": 100}
               for args in reads.notification_history_arguments)

    client_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "service.ticket.client.notification.create"
    ]
    assert len(client_calls) == 1
    assert client_calls[0]["workflow_id"] == "vulscan_missing_patch"
    assert client_calls[0]["template_id"] == "vulscan-approved-or-installed-v1"
    assert client_calls[0]["payload"] == {"ticketID": 141183}
    assert "recipient" not in client_calls[0]

    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert any(
        update.get("contactID") == 30684489
        and update.get("status") == "Close Pending"
        for update in updates
    )
    store.close()


def test_vulscan_notification_baseline_parser_handles_numeric_receipt_id() -> None:
    assert OperationalAutonomyMaintenance._notification_baseline_from_reason(
        "notification_baseline_id=12345"
    ) == 12345
    with pytest.raises(OperationalAutonomyError):
        OperationalAutonomyMaintenance._notification_baseline_from_reason(
            "notification_baseline_id=not-an-id"
        )


@pytest.mark.usefixtures("legacy_gai_vulscan_policy")
def test_vulscan_notification_read_requires_promotion_and_dedicated_port(
    tmp_path: Path,
) -> None:
    reads = Reads()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    promotions = ExactPromotionStore(
        approved_scopes=(("vulscan_missing_patch", "1.0.0"),)
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=reads,
        actions=Actions(),
        store=store,
        promotion_store=promotions,
        vulscan_notification_reads=reads,
        max_active_work_items=2,
        interval_seconds=30,
    )
    with pytest.raises(OperationalAutonomyError, match="NOT_PROMOTED"):
        worker._notification_history_max_id(ticket_id=141183, company_id=597)
    assert reads.notification_history_reads == 0

    promotions.approved_scopes.add(("vulscan_missing_patch", "1.1.0"))
    assert worker._notification_history_max_id(ticket_id=141183, company_id=597) == 0
    assert reads.notification_history_reads == 1

    with pytest.raises(OperationalAutonomyError, match="CLIENT_SCOPE_NOT_APPROVED"):
        worker._notification_history_max_id(ticket_id=141183, company_id=208)
    assert reads.notification_history_reads == 1

    worker.vulscan_notification_reads = None
    with pytest.raises(OperationalAutonomyError, match="NOT_CONFIGURED"):
        worker._notification_history_max_id(ticket_id=141183, company_id=597)
    store.close()




def test_vulscan_invalid_exact_kb_selector_recovers_via_governed_endpoint_collection(tmp_path: Path):
    """A changed provider selector must not strand an otherwise eligible ticket."""
    class SelectorDriftReads(Reads):
        patch_queries = []

        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"item": {
                        "id": 68, "companyID": 597, "isActive": True,
                        "referenceNumber": "vul-device-1", "referenceTitle": "GAI-DT2850",
                    }}},
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vul-device-1", "hostname": "GAI-DT2850",
                        "online": True, "reboot_required": False,
                    }},
                }
            if capability == "endpoint.patch.search":
                self.patch_queries.append(dict(arguments))
                if arguments.get("kb"):
                    return {"status": "failed", "error_code": "INVALID_CAPABILITY_ARGUMENTS"}
                return {"status": "succeeded", "evidence": {"data": {"items": [
                    {"title": "2026 security update (KB5124008)", "installStatus": "INSTALLED", "rebootRequired": False},
                    {"title": "2026 framework update (KB5126052)", "installStatus": "INSTALLED", "rebootRequired": False},
                    {"title": "unrelated update (KB5999999)", "installStatus": "NOT_APPROVED", "rebootRequired": False},
                ]}}}
            return super().execute(capability, arguments)

    reads = SelectorDriftReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()), reads=reads, actions=actions,
        vulscan_notification_reads=reads,
        store=store, promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final = store.get(141183)
    assert final is not None
    assert final.phase == "complete"
    assert [x["kb"] for x in reads.patch_queries if "kb" in x] == ["KB5124008", "KB5126052"]
    assert all(x["resource_id"] == "vul-device-1" for x in reads.patch_queries)
    assert len([x for x in reads.patch_queries if "kb" in x]) == 2
    assert len([x for x in reads.patch_queries if "kb" not in x]) == 2
    updates = [args["payload"] for _, cap, args in actions.calls if cap == "service.ticket.update"]
    assert updates[-1]["status"] == "Complete"
    assert not any(u.get("status") == "Close Pending" for u in updates)
    store.close()


@pytest.mark.usefixtures("legacy_gai_vulscan_policy")
def test_vulscan_prior_notification_does_not_complete_without_receipt(
    tmp_path: Path,
) -> None:
    """An idempotent re-investigation must not assume a prior send was delivered."""
    class NoReceiptReads(VulscanBranchReads):
        receipt_visible = False

        def execute(self, capability, arguments):
            if capability == "service.notification.history.search":
                items = (
                    [{"id": 45, "ticketID": 141183,
                      "recipientEmailAddress": "chris.benton@e-gai.com"}]
                    if self.receipt_visible else []
                )
                return {"status": "succeeded", "evidence": {"data": {"items": items}}}
            return super().execute(capability, arguments)

    reads = NoReceiptReads("INSTALLED")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=reads,
        vulscan_notification_reads=reads,
        actions=actions,
        store=store,
        promotion_store=ExactPromotionStore(
            approved_scopes=(
                ("vulscan_missing_patch", "1.0.0"),
                ("vulscan_missing_patch", "1.1.0"),
            ),
        ),
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    pending = store.get(141183)
    assert pending is not None
    assert pending.phase == "vulscan_client_notification_verify_complete"
    assert "notification_baseline_id=0" in pending.last_reason
    assert not any(
        cap == "service.ticket.update"
        and (args.get("payload") or {}).get("status") == "Close Pending"
        for _, cap, args in actions.calls
    ), "Close Pending must wait for a provider-backed notification receipt"

    worker._apply_vulscan_client_disposition(
        pending, vulscan_candidate().context, continue_monitoring=False,
    )
    retried = store.get(141183)
    assert retried is not None
    assert retried.phase == "vulscan_client_notification_verify_complete"
    send_count = len([
        call for call in actions.calls
        if call[1] == "service.ticket.client.notification.create"
    ])
    assert send_count == 1  # No resend merely because the ticket was retried.

    reads.receipt_visible = True
    worker._apply_vulscan_client_disposition(
        retried, vulscan_candidate().context, continue_monitoring=False,
    )
    verified = store.get(141183)
    assert verified is not None
    assert verified.phase == "complete"
    assert "notification copy verified" in verified.last_reason
    assert len([
        args for _, cap, args in actions.calls
        if cap == "service.ticket.update"
        and (args.get("payload") or {}).get("status") == "Close Pending"
    ]) == 1
    assert len([
        call for call in actions.calls
        if call[1] == "service.ticket.client.notification.create"
    ]) == 1
    store.close()

def test_vulscan_requires_separate_promotion(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
                "low_disk_space",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert store.get(141183) is None
    assert actions.calls == []
    store.close()


def test_vulscan_not_approved_kbs_wait_in_jason_without_helpdesk_handoff(tmp_path: Path):
    class VulscanReads(Reads):
        def __init__(self):
            super().__init__()
            self.patch_status = "NOT_APPROVED"

        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 68,
                                "companyID": 597,
                                "isActive": True,
                                "referenceNumber": "vul-device-1",
                                "referenceTitle": "GAI-DT2850",
                            }
                        }
                    },
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "vul-device-1",
                            "hostname": "GAI-DT2850",
                            "online": True,
                            "reboot_required": False,
                        }
                    },
                }
            if capability == "endpoint.patch.search":
                kb = str(arguments["kb"])
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "patches": [
                                {
                                    "kbArticleId": kb.replace("KB", ""),
                                    "installStatus": self.patch_status,
                                    "rebootRequired": True,
                                }
                            ],
                            "match_count": 1,
                            "exact_selector_match": True,
                            "ambiguous": False,
                        }
                    },
                }
            return super().execute(capability, arguments)

    reads = VulscanReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
                "low_disk_space",
                "vulscan_missing_patch",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0, 62.0)).__next__,
    )

    worker.tick()

    final = store.get(141183)
    assert final is not None
    assert final.playbook_id == "vulscan_missing_patch"
    assert final.phase == "waiting_patch_approval"
    assert "first_not_approved_at=" in final.last_reason

    component_calls = [
        args
        for _, capability, args in actions.calls
        if capability == "automation.component.execute"
    ]
    assert component_calls == []

    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    body = note_calls[0]["description"]
    assert "KB5124008=NOT_APPROVED" in body
    assert "KB5126052=NOT_APPROVED" in body
    assert "STATUS: WAITING - PATCH NOT APPROVED" in body

    ticket_updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert ticket_updates[0] == {
        "id": 141183,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }
    assert {"id": 141183, "status": "Waiting Patch Approval"} in ticket_updates

    # A normal worker tick before the daily recheck is due must not emit
    # another note or hand the ticket off.
    worker.tick()
    assert store.get(141183).phase == "waiting_patch_approval"
    note_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(note_calls) == 1
    store.close()


def test_vulscan_approval_change_resumes_without_helpdesk_handoff(tmp_path: Path):
    class VulscanReads(Reads):
        def __init__(self):
            super().__init__()
            self.patch_status = "NOT_APPROVED"

        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"item": {
                        "id": 68,
                        "companyID": 261,
                        "isActive": True,
                        "referenceNumber": "vul-device-1",
                        "referenceTitle": "TEST-DT2850",
                    }}},
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vul-device-1",
                        "hostname": "TEST-DT2850",
                        "online": True,
                        "reboot_required": False,
                    }},
                }
            if capability == "endpoint.patch.search":
                kb = str(arguments["kb"])
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"patches": [{
                        "kbArticleId": kb.replace("KB", ""),
                        "installStatus": self.patch_status,
                        "rebootRequired": True,
                    }]}},
                }
            return super().execute(capability, arguments)

    reads = VulscanReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    base_candidate = vulscan_candidate()
    generic_candidate = replace(
        base_candidate,
        context={
            **base_candidate.context,
            "title": "Vulnerability Detected by VulScan - TEST-DT2850",
            "companyID": 261,
        },
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(generic_candidate),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    waiting = store.get(141183)
    assert waiting is not None
    reads.patch_status = "APPROVED_PENDING"
    store.put(
        replace(
            waiting,
            updated_at=(datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        )
    )

    worker.tick()
    resumed = store.get(141183)
    assert resumed is not None
    assert resumed.phase == "waiting_patch_window"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert any(update.get("status") == "Waiting Patch Approval" for update in updates)
    assert any(update.get("status") == "In Progress" for update in updates)
    assert any(update.get("status") == "On Hold" for update in updates)
    assert {"id": 141183, "queueID": "Help Desk I", "status": "New"} not in updates
    assert {"id": 141183, "queueID": "Help Desk I", "status": "Human Review"} not in updates
    store.close()


def test_vulscan_not_approved_for_ten_days_hands_off_as_human_review(tmp_path: Path):
    class VulscanReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"item": {
                        "id": 68,
                        "companyID": 597,
                        "isActive": True,
                        "referenceNumber": "vul-device-1",
                        "referenceTitle": "GAI-DT2850",
                    }}},
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vul-device-1",
                        "hostname": "GAI-DT2850",
                        "online": True,
                        "reboot_required": False,
                    }},
                }
            if capability == "endpoint.patch.search":
                kb = str(arguments["kb"])
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"patches": [{
                        "kbArticleId": kb.replace("KB", ""),
                        "installStatus": "NOT_APPROVED",
                        "rebootRequired": True,
                    }]}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=VulscanReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )

    worker.tick()
    waiting = store.get(141183)
    assert waiting is not None
    old = datetime.now(timezone.utc) - timedelta(days=11)
    store.put(
        replace(
            waiting,
            last_reason=(
                "VulScan waiting for patch approval; "
                f"first_not_approved_at={old.isoformat()}; "
                "one or more exact KBs remain NOT_APPROVED."
            ),
            updated_at=(datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        )
    )

    worker.tick()
    final = store.get(141183)
    assert final is not None
    assert final.phase == "escalated"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[-1] == {
        "id": 141183,
        "queueID": "Help Desk I",
        "status": "Human Review",
    }
    notes = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert any(
        "ACTION REQUIRED: Approve or intentionally defer" in note["description"]
        for note in notes
    )
    store.close()



def test_vulscan_all_exact_kbs_installed_without_reboot_completes(tmp_path: Path):
    class InstalledReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"item": {
                        "id": 68, "companyID": 597, "isActive": True,
                        "referenceNumber": "vul-device-1", "referenceTitle": "GAI-DT2850",
                    }}},
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vul-device-1", "hostname": "GAI-DT2850",
                        "online": True, "reboot_required": False,
                    }},
                }
            if capability == "endpoint.patch.search":
                kb = str(arguments["kb"])
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"patches": [{
                        "kbArticleId": kb.replace("KB", ""),
                        "installStatus": "INSTALLED",
                        "rebootRequired": True,
                    }], "match_count": 1, "exact_selector_match": True, "ambiguous": False}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    reads = InstalledReads()
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()), reads=reads, actions=actions,
        vulscan_notification_reads=reads,
        store=store, promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final = store.get(141183)
    assert final is not None
    assert final.phase == "complete"
    updates = [args["payload"] for _, capability, args in actions.calls if capability == "service.ticket.update"]
    assert updates[-1] == {"id": 141183, "status": "Complete"}
    assert {"id": 141183, "queueID": "Help Desk I", "status": "New"} not in updates
    assert not any(u.get("status") == "Close Pending" for u in updates)
    assert not any(
        capability == "service.ticket.client.notification.create"
        for _, capability, _ in actions.calls
    )
    notes = [args["payload"] for _, capability, args in actions.calls if capability == "service.ticket.note.create"]
    assert len(notes) == 1
    assert "verified stale/recovered VulScan finding" in notes[0]["description"]
    store.close()


def test_vulscan_installed_but_reboot_required_still_escalates(tmp_path: Path):
    class InstalledRebootReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"item": {
                        "id": 68, "companyID": 597, "isActive": True,
                        "referenceNumber": "vul-device-1", "referenceTitle": "GAI-DT2850",
                    }}},
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vul-device-1", "hostname": "GAI-DT2850",
                        "online": True, "reboot_required": True,
                    }},
                }
            if capability == "endpoint.patch.search":
                kb = str(arguments["kb"])
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"patches": [{
                        "kbArticleId": kb.replace("KB", ""),
                        "installStatus": "INSTALLED",
                        "rebootRequired": True,
                    }]}},
                }
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()), reads=InstalledRebootReads(), actions=actions,
        store=store, promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final = store.get(141183)
    assert final is not None
    assert final.phase == "escalated"
    assert "reboot remains required" in final.last_reason
    updates = [args["payload"] for _, capability, args in actions.calls if capability == "service.ticket.update"]
    assert updates[-1] == {"id": 141183, "queueID": "Help Desk I", "status": "New"}
    store.close()

def test_vulscan_offline_endpoint_waits_for_device_access(tmp_path: Path):
    class OfflineVulscanReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 68,
                                "companyID": 597,
                                "isActive": True,
                                "referenceNumber": "vul-device-1",
                                "referenceTitle": "GAI-DT2850",
                            }
                        }
                    },
                }
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "vul-device-1",
                            "hostname": "GAI-DT2850",
                            "online": False,
                            "reboot_required": True,
                        }
                    },
                }
            if capability == "endpoint.patch.search":
                raise AssertionError("offline admission must not query patch state")
            return super().execute(capability, arguments)

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(vulscan_candidate()),
        reads=OfflineVulscanReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=(
                "datto_edr_av",
                "dns_agent_diagnostic",
                "security_log_self_heal",
                "post_error_investigation",
                "unexpected_shutdown",
                "backupiq_endpoint_backup",
                "low_disk_space",
                "vulscan_missing_patch",
            )
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(141183)
    assert work is not None
    assert work.phase == "waiting_device_access:claim"
    assert work.device_uid == "vul-device-1"
    assert work.hostname == "GAI-DT2850"
    update_calls = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert update_calls == [{"id": 141183, "status": "Waiting Device Access"}]
    assert not [
        args
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    store.close()


def disk_bad_block_candidate():
    return QueueCandidate(
        resource_id="141300",
        priority=90,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 141300,
            "ticketNumber": "T20260926.0300",
            "title": "Disk Event ID 7 - The device, \\Device\\Harddisk1\\DR1, has a bad block.",
            "description": "The device, \\Device\\Harddisk1\\DR1, has a bad block.",
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )


def test_disk_bad_block_diagnostic_does_not_guess_physical_mapping(tmp_path: Path):
    class DiskReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {"status":"succeeded","evidence":{"data":{"item":{
                    "id":1583,"companyID":507,"isActive":True,
                    "referenceNumber":"disk-device-1","referenceTitle":"PC-1"}}}}
            if capability == "endpoint.device.read":
                return {"status":"succeeded","evidence":{"record":{
                    "resource_id":"disk-device-1","hostname":"PC-1","online":True}}}
            if capability == "endpoint.alert.history.search":
                return {"status":"succeeded","evidence":{"data":{"alerts":[{
                    "alertUid":"alert-7","ticketNumber":"T20260926.0300","timestamp":1790416800000,
                    "alertContext":{"code":"7","description":"The device, \\Device\\Harddisk1\\DR1, has a bad block."}
                }]}}}
            if capability == "endpoint.audit.read":
                return {"status":"succeeded","evidence":{"audit":{
                    "logicalDisks":[{"description":"Local Fixed Disk","diskIdentifier":"C:","freespace":1,"size":2}],
                    "attachedDevices":[{"deviceName":"USB Mass-Storage","deviceType":"Disk"}]
                }}}
            return super().execute(capability, arguments)

    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path/"worker.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(disk_bad_block_candidate()),
        reads=DiskReads(),actions=actions,store=store,
        promotion_store=PromotionStore(promoted=(
            "datto_edr_av","dns_agent_diagnostic","security_log_self_heal",
            "post_error_investigation","unexpected_shutdown","backupiq_endpoint_backup",
            "low_disk_space","vulscan_missing_patch","disk_bad_block_event_7")),
        max_active_work_items=2,interval_seconds=30,monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final=store.get(141300)
    assert final is not None
    assert final.phase=="escalated"
    assert "physical-disk mapping" in final.last_reason
    assert not [x for x in actions.calls if x[1]=="automation.component.execute"]
    notes=[x[2]["payload"] for x in actions.calls if x[1]=="service.ticket.note.create"]
    assert len(notes)==1
    assert "HarddiskX=1" in notes[0]["description"]
    assert "RemovableDeviceHints=1" in notes[0]["description"]
    assert "did not guess" in notes[0]["description"]
    store.close()


def idle_logoff_candidate():
    return QueueCandidate(
        resource_id="141066",
        priority=90,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id":141066,"ticketNumber":"T20260924.0043",
            "title":"[Get Idle Log Off Status AOT Ver 08202024] - Compliant: False () for AVMAC-1096",
            "companyID":1179,"configurationItemID":1583,
        },
    )


def test_idle_logoff_monitor_failure_is_diagnostic_only(tmp_path: Path):
    class IdleReads(Reads):
        def execute(self, capability, arguments):
            if capability=="service.configuration.read":
                return {"status":"succeeded","evidence":{"data":{"item":{
                    "id":1583,"companyID":1179,"isActive":True,
                    "referenceNumber":"idle-device-1","referenceTitle":"AVMAC-1096"}}}}
            if capability=="endpoint.device.read":
                return {"status":"succeeded","evidence":{"record":{
                    "resource_id":"idle-device-1","hostname":"AVMAC-1096","online":True,
                    "device_type":{"category":"Desktop","type":"Desktop"},
                    "operating_system":"Microsoft Windows 11 Pro"}}}
            if capability=="endpoint.alert.search":
                return {"status":"succeeded","evidence":{"items":[{
                    "alertUid":"idle-alert","ticketNumber":"T20260924.0043",
                    "diagnostics":"Invalid MyFileDestination",
                    "alertContext":{"description":"Get Idle Log Off Status - Compliant: False"}
                }]}}
            if capability=="endpoint.alert.history.search":
                return {"status":"succeeded","evidence":{"data":{"alerts":[{
                    "alertUid":"idle-alert","ticketNumber":"T20260924.0043","timestamp":1790416800000,
                    "diagnostics":"Invalid MyFileDestination",
                    "alertContext":{"description":"Get Idle Log Off Status - Compliant: False"}
                }]}}}
            return super().execute(capability, arguments)

    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path/"worker.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(idle_logoff_candidate()),reads=IdleReads(),
        actions=actions,store=store,
        promotion_store=PromotionStore(promoted=(
            "datto_edr_av","dns_agent_diagnostic","security_log_self_heal",
            "post_error_investigation","unexpected_shutdown","backupiq_endpoint_backup",
            "low_disk_space","vulscan_missing_patch","disk_bad_block_event_7","idle_log_off")),
        max_active_work_items=2,interval_seconds=30,monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final=store.get(141066)
    assert final is not None and final.phase=="escalated"
    assert "monitor/plumbing failure" in final.last_reason
    assert not [x for x in actions.calls if x[1]=="automation.component.execute"]
    notes=[x[2]["payload"] for x in actions.calls if x[1]=="service.ticket.note.create"]
    assert len(notes)==1
    assert "Classification=monitor_execution_failure" in notes[0]["description"]
    assert notes[0]["title"] == "Jason - Technical Review"
    assert "setter" in notes[0]["description"].casefold()
    store.close()


def test_idle_logoff_true_noncompliance_runs_exact_setter_and_waits_for_monitor_clear(tmp_path: Path):
    class IdleReads(Reads):
        def __init__(self):
            super().__init__()
            self.current_alert_reads = 0

        def execute(self, capability, arguments):
            if capability=="service.configuration.read":
                return {"status":"succeeded","evidence":{"data":{"item":{
                    "id":1583,"companyID":1179,"isActive":True,
                    "referenceNumber":"idle-device-1","referenceTitle":"AVMAC-1096"}}}}
            if capability=="endpoint.device.read":
                return {"status":"succeeded","evidence":{"record":{
                    "resource_id":"idle-device-1","hostname":"AVMAC-1096","online":True,
                    "device_type":{"category":"Desktop","type":"Desktop"},
                    "operating_system":"Microsoft Windows 11 Pro"}}}
            if capability=="endpoint.alert.search":
                self.current_alert_reads += 1
                alerts = ([{
                    "alertUid":"idle-alert","ticketNumber":"T20260924.0043",
                    "diagnostics":"Compliant: False",
                    "alertContext":{"description":"Get Idle Log Off Status - Compliant: False"}
                }] if self.current_alert_reads == 1 else [])
                return {"status":"succeeded","evidence":{"items":alerts}}
            if capability=="endpoint.alert.history.search":
                return {"status":"succeeded","evidence":{"data":{"alerts":[{
                    "alertUid":"idle-alert","ticketNumber":"T20260924.0043","timestamp":1790416800000,
                    "diagnostics":"Compliant: False",
                    "alertContext":{"description":"Get Idle Log Off Status - Compliant: False"}
                }]}}}
            if capability=="automation.job.read":
                return {"status":"succeeded","evidence":{"job":{
                    "resource_id":arguments["resource_id"],"status":"completed"}}}
            if capability=="automation.job.output.read":
                text = (
                    ""
                    if arguments.get("stream")=="stderr"
                    else "Idle Log Off installation completed successfully."
                )
                return {"status":"succeeded","evidence":{
                    "resource_id":arguments["resource_id"],
                    "outputs":[{
                        "component_uid":arguments["component_uid"],
                        "stream":arguments.get("stream"),
                        "text":text,
                    }]
                }}
            return super().execute(capability, arguments)

    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path/"worker.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(idle_logoff_candidate()),reads=IdleReads(),
        actions=actions,store=store,
        promotion_store=PromotionStore(promoted=(
            "datto_edr_av","dns_agent_diagnostic","security_log_self_heal",
            "post_error_investigation","unexpected_shutdown","backupiq_endpoint_backup",
            "low_disk_space","vulscan_missing_patch","disk_bad_block_event_7","idle_log_off")),
        max_active_work_items=2,interval_seconds=30,
        monotonic=iter((0.0,31.0,62.0,93.0)).__next__,
    )

    worker.tick()
    assert store.get(141066).phase=="idle_log_off_repair_dispatch"
    worker.tick()
    assert store.get(141066).phase=="idle_log_off_repair_wait"
    worker.tick()
    assert store.get(141066).phase=="waiting_recheck:idle_log_off_verify_monitor"
    assert store.list_open()==()
    worker.tick()

    final=store.get(141066)
    assert final is not None and final.phase=="complete"
    component_calls=[
        x[2] for x in actions.calls if x[1]=="automation.component.execute"
    ]
    assert len(component_calls)==1
    assert component_calls[0]["component_uid"]=="acc6a240-881d-4655-9470-87f60c8e35e8"
    assert component_calls[0]["component_name"]=="Set Idle Log Off AOT Ver 02042026-1"
    assert component_calls[0]["variables"]=={}
    notes=[x[2]["payload"] for x in actions.calls if x[1]=="service.ticket.note.create"]
    assert [n["title"] for n in notes]==[
        "Jason - Technical Review",
        "Jason - Remediation Result",
        "Jason - Remediation Result",
    ]
    assert all("NEXT ACTION:" in n["description"] for n in notes)
    assert not any(
        "powershell" in str(call).casefold()
        for call in component_calls
    )
    store.close()


def test_idle_logoff_offline_uses_resumable_waiting_state(tmp_path: Path):
    class IdleReads(Reads):
        def execute(self, capability, arguments):
            if capability=="service.configuration.read":
                return {"status":"succeeded","evidence":{"data":{"item":{
                    "id":1583,"companyID":1179,"isActive":True,
                    "referenceNumber":"idle-device-1","referenceTitle":"AVMAC-1096"}}}}
            if capability=="endpoint.device.read":
                return {"status":"succeeded","evidence":{"record":{
                    "resource_id":"idle-device-1","hostname":"AVMAC-1096","online":False,
                    "device_type":{"category":"Desktop","type":"Desktop"},
                    "operating_system":"Microsoft Windows 11 Pro"}}}
            return super().execute(capability, arguments)

    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path/"worker.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(idle_logoff_candidate()),reads=IdleReads(),
        actions=actions,store=store,
        promotion_store=PromotionStore(promoted=(
            "datto_edr_av","dns_agent_diagnostic","security_log_self_heal",
            "post_error_investigation","unexpected_shutdown","backupiq_endpoint_backup",
            "low_disk_space","vulscan_missing_patch","disk_bad_block_event_7","idle_log_off")),
        max_active_work_items=2,interval_seconds=30,monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    final=store.get(141066)
    assert final is not None
    assert final.phase=="waiting_device_access:idle_log_off_investigate"
    assert store.list_open()==()
    assert not [x for x in actions.calls if x[1]=="automation.component.execute"]
    update_calls=[x[2]["payload"] for x in actions.calls if x[1]=="service.ticket.update"]
    assert any(x.get("status")=="Waiting Device Access" for x in update_calls)
    store.close()


def test_unowned_candidate_missing_identity_is_retriable_not_terminal(tmp_path: Path):
    broken = candidate()
    broken = QueueCandidate(
        resource_id=broken.resource_id,
        priority=broken.priority,
        source_queue=broken.source_queue,
        owned_by_jason=broken.owned_by_jason,
        urgent=broken.urgent,
        source_version="v1",
        context={**broken.context, "companyID": 0},
    )
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(broken),
        reads=Reads(),
        actions=Actions(),
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is None
    store.close()


def test_terminal_work_is_reconsidered_when_ticket_source_version_changes(tmp_path: Path):
    from jason_runtime.autonomy_worker_runtime import OperationalWork

    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(
        OperationalWork(
            ticket_id=140933,
            ticket_number="T20260925.9999",
            title="[Monitor] Antivirus status issue",
            playbook_id="datto_edr_av",
            source_queue="Monitoring Alert",
            company_id=507,
            configuration_item_id=1583,
            device_uid="device-uid-1",
            hostname="PC-1",
            phase="blocked",
            last_reason="old evidence",
            source_version="v1",
        )
    )
    refreshed = candidate()
    refreshed = QueueCandidate(
        resource_id=refreshed.resource_id,
        priority=refreshed.priority,
        source_queue=refreshed.source_queue,
        owned_by_jason=refreshed.owned_by_jason,
        urgent=refreshed.urgent,
        source_version="v2",
        context=refreshed.context,
    )
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(refreshed),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.source_version == "v2"
    assert work.phase == "health_wait"
    assert any(capability == "service.ticket.update" for _, capability, _ in actions.calls)
    store.close()

def test_missing_ci_is_exactly_correlated_and_verified_before_claim(tmp_path: Path):
    class CorrelationReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"resource_matches": [{
                        "resource_id": "device-uid-1",
                        "hostname": "PC-1",
                        "online": True,
                    }]}}
                }
            if capability == "service.configuration.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"items": [{
                        "id": 1583,
                        "companyID": 507,
                        "isActive": True,
                        "referenceNumber": "device-uid-1",
                        "referenceTitle": "PC-1",
                    }]}}
                }
            return super().execute(capability, arguments)

    item = candidate(title="[Monitor] Antivirus status issue PC-1")

    item.context.pop("configurationItemID", None)
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=CorrelationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    ticket_updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert ticket_updates[0] == {"id": 140933, "configurationItemID": 1583}
    assert ticket_updates[1]["queueID"] == "Jason"
    store.close()


def test_structured_letters_only_hostname_correlates_within_company_before_datto(tmp_path: Path):
    class CompanyFirstReads(Reads):
        def __init__(self):
            super().__init__()
            self.endpoint_search_called = False

        def execute(self, capability, arguments):
            if capability == "service.configuration.search":
                assert arguments == {"company_id": 827, "name": "VMHOST", "page_size": 25}
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"items": [{
                        "id": 35,
                        "companyID": 827,
                        "isActive": True,
                        "referenceNumber": "vmhost-device-uid",
                        "referenceTitle": "VMHOST",
                    }]}},
                }
            if capability == "endpoint.device.read":
                assert arguments == {"resource_id": "vmhost-device-uid"}
                return {
                    "status": "succeeded",
                    "evidence": {"record": {
                        "resource_id": "vmhost-device-uid",
                        "hostname": "VMHOST",
                        "online": True,
                    }},
                }
            if capability == "endpoint.device.search":
                self.endpoint_search_called = True
                raise AssertionError("structured company-first correlation must not use global endpoint search")
            return super().execute(capability, arguments)

    item = candidate(title="Vulnerability Detected by VulScan - VMHOST (192.168.1.177 / D4:F5:EF:8F:E7:21)")
    item.context["companyID"] = 827
    item.context.pop("configurationItemID", None)
    reads = CompanyFirstReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    scope = worker._match_scope(item.context)
    assert scope is not None

    ci_id = worker._associate_exact_ticket_device(
        candidate=item, scope=scope, company_id=827
    )

    assert ci_id == 35
    assert reads.endpoint_search_called is False
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "configurationItemID": 35}]
    store.close()



def test_missing_ci_ambiguous_hostname_uses_two_signal_identity_score(tmp_path: Path):
    class ScoredCorrelationReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"resource_matches": [
                        {
                            "resource_id": "device-a",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.10",
                            "mac_address": "AA:BB:CC:DD:EE:01",
                            "serial_number": "SERIAL-A",
                        },
                        {
                            "resource_id": "device-b",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.20",
                            "mac_address": "AA:BB:CC:DD:EE:02",
                            "serial_number": "SERIAL-B",
                        },
                    ]}},
                }
            if capability == "service.configuration.search":
                assert arguments == {"company_id": 507, "name": "PC-1", "page_size": 25}
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"items": [{
                        "id": 1583,
                        "companyID": 507,
                        "isActive": True,
                        "referenceNumber": "device-b",
                        "referenceTitle": "PC-1",
                    }]}},
                }
            return super().execute(capability, arguments)

    item = candidate(
        title="[Monitor] Antivirus status issue PC-1 192.168.1.20 AA:BB:CC:DD:EE:02"
    )
    item.context.pop("configurationItemID", None)
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=ScoredCorrelationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    scope = worker._match_scope(item.context)
    assert scope is not None

    ci_id = worker._associate_exact_ticket_device(
        candidate=item, scope=scope, company_id=507
    )

    assert ci_id == 1583
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "configurationItemID": 1583}]
    store.close()


def test_missing_ci_multi_signal_tie_fails_closed(tmp_path: Path):
    class TiedCorrelationReads(Reads):
        def execute(self, capability, arguments):
            if capability == "endpoint.device.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"resource_matches": [
                        {
                            "resource_id": "device-a",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.20",
                        },
                        {
                            "resource_id": "device-b",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.20",
                        },
                    ]}},
                }
            return super().execute(capability, arguments)

    item = candidate(title="[Monitor] Antivirus status issue PC-1 192.168.1.20")
    item.context.pop("configurationItemID", None)
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=TiedCorrelationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    scope = worker._match_scope(item.context)
    assert scope is not None

    with pytest.raises(
        OperationalAutonomyError,
        match="remains ambiguous after multi-signal scoring",
    ):
        worker._associate_exact_ticket_device(
            candidate=item, scope=scope, company_id=507
        )
    store.close()



def test_structured_vulscan_duplicate_hostname_uses_multi_signal_score(tmp_path: Path):
    class StructuredScoredReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.search":
                if arguments == {"company_id": 827, "name": "PC-1", "page_size": 25}:
                    return {
                        "status": "succeeded",
                        "evidence": {"data": {"items": [
                            {
                                "id": 35,
                                "companyID": 827,
                                "isActive": True,
                                "referenceNumber": "device-a",
                                "referenceTitle": "PC-1",
                            },
                            {
                                "id": 36,
                                "companyID": 827,
                                "isActive": True,
                                "referenceNumber": "device-b",
                                "referenceTitle": "PC-1",
                            },
                        ]}},
                    }
            if capability == "endpoint.device.search":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"resource_matches": [
                        {
                            "resource_id": "device-a",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.10",
                            "mac_address": "AA:BB:CC:DD:EE:01",
                        },
                        {
                            "resource_id": "device-b",
                            "hostname": "PC-1",
                            "lan_ip": "192.168.1.20",
                            "mac_address": "AA:BB:CC:DD:EE:02",
                        },
                    ]}},
                }
            return super().execute(capability, arguments)

    item = candidate(
        title=(
            "Vulnerability Detected by VulScan - PC-1 "
            "(192.168.1.20 / AA:BB:CC:DD:EE:02)"
        )
    )
    item.context["companyID"] = 827
    item.context.pop("configurationItemID", None)
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=StructuredScoredReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    scope = worker._match_scope(item.context)
    assert scope is not None

    ci_id = worker._associate_exact_ticket_device(
        candidate=item, scope=scope, company_id=827
    )

    assert ci_id == 36
    store.close()


def test_internal_autotask_company_zero_preserves_exact_ticket_ci_boundary(tmp_path: Path):
    class InternalCompanyReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "data": {
                            "item": {
                                "id": 1583,
                                "companyID": 0,
                                "isActive": True,
                                "referenceNumber": "device-uid-1",
                                "referenceTitle": "PC-1",
                            }
                        }
                    },
                }
            return super().execute(capability, arguments)

    item = candidate()
    item.context["companyID"] = 0
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=InternalCompanyReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    work = store.get(140933)
    assert work is not None
    assert work.company_id == 0
    assert work.configuration_item_id == 1583
    assert work.phase == "health_wait"
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[0]["queueID"] == "Jason"
    store.close()

def test_existing_escalated_jason_ticket_is_backfilled_to_helpdesk(tmp_path: Path):
    from jason_runtime.autonomy_worker_runtime import OperationalWork

    item = QueueCandidate(
        resource_id="140933",
        priority=100,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        source_version="v1",
        context={
            "id": 140933,
            "ticketNumber": "T20260925.9999",
            "title": "[Monitor] Antivirus status issue",
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(
        OperationalWork(
            ticket_id=140933,
            ticket_number="T20260925.9999",
            title=item.context["title"],
            playbook_id="datto_edr_av",
            source_queue="Jason",
            company_id=507,
            configuration_item_id=1583,
            device_uid="device-uid-1",
            hostname="PC-1",
            phase="escalated",
            last_reason="technician review required",
            source_version="v1",
        )
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "queueID": "Help Desk I", "status": "New"}]
    current = store.get(140933)
    assert current is not None and current.phase == "escalated"
    store.close()

def test_scan_reflection_event_uses_canonical_audit_shape(tmp_path: Path):
    class StrictAudit:
        def __init__(self):
            self.events = []

        def append(self, event_type, payload):
            for key in (
                "execution_id",
                "correlation_id",
                "organization_id",
                "principal_id",
                "capability_name",
                "stage",
            ):
                assert payload[key]
            self.events.append((event_type, dict(payload)))

    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    audit = StrictAudit()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=Actions(),
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
        audit=audit,
    )

    worker.tick()

    assert len(audit.events) == 1
    event_type, payload = audit.events[0]
    assert event_type == "orchestration.capability.completed"
    assert payload["principal_id"] == "jason-autonomy-worker"
    assert payload["stage"] == "completed"
    assert payload["capability_name"] == "autonomy.ticket.worker.scan"
    store.close()


def test_assigned_new_ticket_without_technician_notes_can_be_claimed(tmp_path: Path):
    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = Reads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is not None
    assert any(capability == "service.ticket.update" for _, capability, _ in actions.calls)
    store.close()


def test_assigned_new_ticket_with_technician_note_is_not_claimed(tmp_path: Path):
    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = Reads()
    reads.ticket_notes = [
        {
            "creatorResourceID": 29682899,
            "createdByContactID": None,
            "noteType": 1,
            "title": "Technician update",
            "description": "Investigating with the user.",
        }
    ]
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is None
    assert not any(capability == "service.ticket.update" for _, capability, _ in actions.calls)
    store.close()


def test_assigned_new_ticket_with_only_system_and_gpt_insights_notes_can_be_claimed(tmp_path: Path):
    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = Reads()
    reads.ticket_notes = [
        {"creatorResourceID": 4, "noteType": 13, "title": "Workflow Rule fired", "description": "system"},
        {"creatorResourceID": 29682899, "noteType": 1, "title": "GPT Insights", "description": "automated insight"},
    ]
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert store.get(140933) is not None
    store.close()


def _active_dispatched_work() -> OperationalWork:
    return OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="health_wait",
        job_uid="job-existing",
        component_uid="component-existing",
        last_reason="Dispatched health diagnostic.",
    )


def test_dispatched_job_offline_moves_to_waiting_device_access_and_releases_slot(tmp_path: Path):
    item = _owned_device_candidate(status_label="In Progress")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    store.put(_active_dispatched_work())
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=OfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "waiting_device_access:health_wait"
    assert current.job_uid == "job-existing"
    assert current.component_uid == "component-existing"
    assert store.list_open() == ()
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "status": "Waiting Device Access"}]
    assert not any(capability == "automation.component.execute" for _, capability, _ in actions.calls)
    store.close()


def test_dispatched_job_offline_wait_is_idempotent(tmp_path: Path):
    item = _owned_device_candidate(status_label="Waiting Device Access")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = _active_dispatched_work()
    store.put(replace(work, phase="waiting_device_access:health_wait"))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=OfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None and current.phase == "waiting_device_access:health_wait"
    assert current.job_uid == "job-existing"
    assert store.list_open() == ()
    assert actions.calls == []
    store.close()


def test_dispatched_job_resumes_same_job_when_endpoint_returns_online(tmp_path: Path):
    item = _owned_device_candidate(status_label="Waiting Device Access")
    reads = Reads()
    reads.job_status = "active"
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = _active_dispatched_work()
    store.put(replace(work, phase="waiting_device_access:health_wait"))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "health_wait"
    assert current.job_uid == "job-existing"
    assert len(store.list_open()) == 1
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "status": "In Progress"}]
    assert not any(capability == "automation.component.execute" for _, capability, _ in actions.calls)
    store.close()


def test_waiting_job_uses_deb_online_to_poll_existing_job_without_redispatch(
    tmp_path: Path,
):
    item = _owned_device_candidate(status_label="Waiting Device Access")
    reads = DebOnlineWhileDrmmOfflineReads()
    reads.job_status = "active"
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = _active_dispatched_work()
    store.put(replace(work, phase="waiting_device_access:health_wait"))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "health_wait"
    assert current.job_uid == "job-existing"
    assert "DEB independently reports the endpoint online" in current.last_reason
    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates == [{"id": 140933, "status": "In Progress"}]
    notes = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(notes) == 1
    assert notes[0]["title"] == "Jason - Waiting State"
    assert "DEB online state=Yes" in notes[0]["description"]
    assert not any(
        capability == "automation.component.execute"
        for _, capability, _ in actions.calls
    )
    store.close()


def test_waiting_device_access_is_corroborated_when_drmm_and_deb_are_offline(
    tmp_path: Path,
):
    item = _owned_device_candidate(status_label="Waiting Device Access")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = _active_dispatched_work()
    store.put(replace(work, phase="waiting_device_access:health_wait"))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=DebOfflineWhileDrmmOfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "waiting_device_access:health_wait"
    assert "availability=offline_corroborated" in current.last_reason
    assert store.list_open() == ()
    assert actions.calls == []
    store.close()


def test_waiting_device_access_records_unconfirmed_when_deb_is_unavailable(
    tmp_path: Path,
):
    item = _owned_device_candidate(status_label="Waiting Device Access")
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = _active_dispatched_work()
    store.put(replace(work, phase="waiting_device_access:health_wait"))
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=OfflineReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    current = store.get(140933)
    assert current is not None
    assert current.phase == "waiting_device_access:health_wait"
    assert "availability=drmm_offline_unconfirmed" in current.last_reason
    assert actions.calls == []
    store.close()


def test_assigned_new_ticket_with_api_resource_note_can_be_claimed(tmp_path: Path):
    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = Reads()
    reads.ticket_notes = [
        {
            "creatorResourceID": 29682888,
            "createdByContactID": None,
            "noteType": 99,
            "title": "DEVICE SNAPSHOT",
            "description": "Automated Datto RMM device snapshot.",
        }
    ]
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item), reads=reads, actions=actions, store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert store.get(140933) is not None
    store.close()


def test_assigned_new_ticket_with_singular_gpt_insight_can_be_claimed(tmp_path: Path):
    item = candidate()
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = Reads()
    reads.ticket_notes = [
        {
            "creatorResourceID": 29682922,
            "createdByContactID": None,
            "noteType": 3,
            "title": "GPT Insight",
            "description": "Automated insight.",
        }
    ]
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item), reads=reads, actions=actions, store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert store.get(140933) is not None
    store.close()


def test_assigned_unsupported_ticket_gets_advisory_read_without_claim(tmp_path: Path):
    class TrackingReads(Reads):
        def __init__(self):
            super().__init__()
            self.notes_called = False

        def execute(self, capability, arguments):
            if capability == "service.ticket.notes.search":
                self.notes_called = True
            return super().execute(capability, arguments)

    item = candidate(title="General software question with no promoted playbook")
    item.context["_jason_assigned_elsewhere"] = True
    item.context["_jason_source_status_label"] = "New"
    reads = TrackingReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert reads.notes_called is True
    assessment = store.unsupported_triage(140933)
    assert assessment is not None
    assert assessment["state"] == "needs_playbook_review"
    assert assessment["evidence"]["read_only_investigation"] is True
    assert store.get(140933) is None
    assert actions.calls == []
    store.close()


def test_new_admission_attempts_are_throttled_per_scan(tmp_path: Path):
    class MultiQueue:
        def reconcile_candidates(self):
            items = []
            for i in range(6):
                base = candidate()
                item = replace(
                    base,
                    resource_id=str(150000 + i),
                    context={
                        **base.context,
                        "id": 150000 + i,
                        "ticketNumber": f"T{i}",
                    },
                )
                items.append(item)
            return tuple(items)

    class CountingWorker(OperationalAutonomyMaintenance):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.admission_attempts_seen = 0

        def _scope_is_promoted(self, scope):
            return True

        def _admit(self, candidate, scope):
            self.admission_attempts_seen += 1
            raise RuntimeError("synthetic admission failure")

    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = CountingWorker(
        queue_source=MultiQueue(),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        max_admission_attempts_per_scan=4,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert worker.admission_attempts_seen == 4
    assert store.get(150004) is None
    assert store.get(150005) is None
    store.close()


def test_offline_candidates_do_not_consume_actionable_admission_budget(tmp_path: Path):
    class MultiQueue:
        def reconcile_candidates(self):
            items = []
            for i in range(8):
                base = candidate()
                items.append(replace(base, resource_id=str(160000 + i), context={**base.context, "id": 160000 + i, "ticketNumber": f"O{i}"}))
            return tuple(items)

    class CountingWorker(OperationalAutonomyMaintenance):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.calls = 0

        def _scope_is_promoted(self, scope):
            return True

        def _admit(self, candidate, scope):
            self.calls += 1
            if self.calls <= 4:
                raise RuntimeError("endpoint is not currently online")
            raise RuntimeError("synthetic actionable admission failure")

    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = CountingWorker(
        queue_source=MultiQueue(), reads=Reads(), actions=Actions(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        max_admission_attempts_per_scan=4, interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert worker.calls == 8
    store.close()


def test_candidate_evaluation_budget_bounds_all_offline_probes(tmp_path: Path):
    class MultiQueue:
        def reconcile_candidates(self):
            items = []
            for i in range(12):
                base = candidate()
                items.append(replace(base, resource_id=str(170000 + i), context={**base.context, "id": 170000 + i, "ticketNumber": f"P{i}"}))
            return tuple(items)

    class OfflineWorker(OperationalAutonomyMaintenance):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.calls = 0

        def _scope_is_promoted(self, scope):
            return True

        def _admit(self, candidate, scope):
            self.calls += 1
            raise RuntimeError("endpoint is not currently online")

    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OfflineWorker(
        queue_source=MultiQueue(), reads=Reads(), actions=Actions(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        max_admission_attempts_per_scan=4, max_candidate_evaluations_per_scan=8,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert worker.calls == 8
    store.close()


def test_eight_offline_candidates_do_not_starve_online_candidate(tmp_path: Path):
    class MultiQueue:
        def reconcile_candidates(self):
            items = []
            for i in range(9):
                base = candidate()
                items.append(
                    replace(
                        base,
                        resource_id=str(180000 + i),
                        context={
                            **base.context,
                            "id": 180000 + i,
                            "ticketNumber": f"F{i}",
                        },
                    )
                )
            return tuple(items)

    class FairWorker(OperationalAutonomyMaintenance):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.calls = []

        def _scope_is_promoted(self, scope):
            return True

        def _admit(self, candidate, scope):
            ticket_id = int(candidate.resource_id)
            self.calls.append(ticket_id)
            if ticket_id < 180008:
                raise RuntimeError("endpoint is not currently online")
            return OperationalWork(
                ticket_id=ticket_id,
                ticket_number="F8",
                title="Synthetic online candidate",
                playbook_id=scope.playbook_id,
                source_queue=str(candidate.source_queue),
                company_id=1,
                configuration_item_id=1,
                device_uid="online-device",
                hostname="ONLINE-PC",
                phase="claim",
            )

        def _advance(self, work, ticket):
            self.store.put(self._replace(work, phase="active_test"))

    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = FairWorker(
        queue_source=MultiQueue(), reads=Reads(), actions=Actions(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        max_admission_attempts_per_scan=4, max_candidate_evaluations_per_scan=12,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    worker.tick()

    assert worker.calls == [180000, 180001, 180002, 180003, 180004, 180005, 180006, 180007, 180008]
    assert store.get(180008) is not None
    assert store.latest_scan().selected == 1
    store.close()


def test_operational_work_store_appends_ticket_activity_and_seeds_existing_state(tmp_path: Path):
    path = tmp_path / "worker.sqlite3"
    store = SQLiteOperationalWorkStore(path)
    first = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="claim",
        last_reason="claimed",
        updated_at="2026-09-29T01:00:00+00:00",
    )
    store.put(first)
    store.put(replace(
        first,
        phase="complete",
        last_reason="verified complete",
        updated_at="2026-09-29T01:05:00+00:00",
    ))
    rows = store._connection.execute(
        "SELECT phase,reason,occurred_at FROM autonomy_ticket_activity "
        "WHERE ticket_id=? ORDER BY activity_id",
        (140933,),
    ).fetchall()
    assert [(row["phase"], row["reason"], row["occurred_at"]) for row in rows] == [
        ("claim", "claimed", "2026-09-29T01:00:00+00:00"),
        ("complete", "verified complete", "2026-09-29T01:05:00+00:00"),
    ]

    store._connection.execute("DELETE FROM autonomy_ticket_activity")
    store._connection.close()
    reopened = SQLiteOperationalWorkStore(path)
    seeded = reopened._connection.execute(
        "SELECT phase,reason,occurred_at FROM autonomy_ticket_activity "
        "WHERE ticket_id=?",
        (140933,),
    ).fetchall()
    assert [(row["phase"], row["reason"], row["occurred_at"]) for row in seeded] == [
        ("complete", "verified complete", "2026-09-29T01:05:00+00:00")
    ]


def _owned_vulscan_candidate(*, status_label: str = "New") -> QueueCandidate:
    return QueueCandidate(
        resource_id="149001",
        priority=100,
        source_queue="Jason",
        owned_by_jason=True,
        urgent=False,
        context={
            "id": 149001,
            "ticketNumber": "T20260930.9001",
            "title": "Vulnerability Detected by VulScan - PC-1",
            "companyID": 507,
            "configurationItemID": 1583,
            "_jason_source_status_label": status_label,
        },
    )


class InactiveConfigurationReads(Reads):
    def execute(self, capability, arguments):
        if capability == "service.configuration.read":
            result = super().execute(capability, arguments)
            result["evidence"]["data"]["item"]["isActive"] = False
            return result
        return super().execute(capability, arguments)


def test_owned_nonretryable_admission_block_hands_off_instead_of_staying_new(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(_owned_vulscan_candidate()),
        reads=InactiveConfigurationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        interval_seconds=60,
    )

    worker.tick()

    persisted = store.get(149001)
    assert persisted is not None
    assert persisted.phase == "escalated"
    updates = [call[2]["payload"] for call in actions.calls if call[1] == "service.ticket.update"]
    assert {"id": 149001, "queueID": "Help Desk I", "status": "Human Review"} in updates
    assert any(call[1] == "service.ticket.note.create" for call in actions.calls)


class Provider500ConfigurationReads(Reads):
    def execute(self, capability, arguments):
        if capability == "service.configuration.read":
            return {"status": "failed", "error_code": "PROVIDER_HTTP_STATUS_500"}
        return super().execute(capability, arguments)


def test_owned_retryable_provider_block_leaves_new_status_and_retries_under_jason(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(_owned_vulscan_candidate()),
        reads=Provider500ConfigurationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        interval_seconds=60,
    )

    worker.tick()

    persisted = store.get(149001)
    assert persisted is not None
    assert persisted.phase == "blocked"
    updates = [call[2]["payload"] for call in actions.calls if call[1] == "service.ticket.update"]
    assert {"id": 149001, "status": "On Hold"} in updates
    assert not any(payload.get("queueID") == "Help Desk I" for payload in updates)


def test_phase_status_mapping_is_semantic_and_not_numeric() -> None:
    assert OperationalAutonomyMaintenance._status_for_phase("waiting_patch_approval") == "Waiting Patch Approval"
    assert OperationalAutonomyMaintenance._status_for_phase("waiting_patch_window") == "On Hold"
    assert OperationalAutonomyMaintenance._status_for_phase("waiting_device_access:claim") == "Waiting Device Access"
    assert OperationalAutonomyMaintenance._status_for_phase("waiting_recheck:verify") == "On Hold"
    assert OperationalAutonomyMaintenance._status_for_phase("escalated") == "Human Review"
    assert OperationalAutonomyMaintenance._status_for_phase("complete") == "Complete"


def test_monitoring_alert_nonretryable_block_handoffs_to_human_review(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="Vulnerability Detected by VulScan - Missing Critical Security Patch",
        playbook_id="vulscan_missing_patch",
        source_queue="Monitoring Alert",
        company_id=507,
        configuration_item_id=0,
        device_uid="",
        hostname="",
        phase="blocked",
        last_reason=(
            "configuration item id is missing and endpoint correlation remains "
            "ambiguous after multi-signal scoring"
        ),
    )

    store.put(work)
    worker._synchronize_blocked_ticket_lifecycle(work, candidate())

    current = store.get(140933)
    assert current is not None
    assert current.phase == "escalated"
    updates = [
        arguments["payload"]
        for _, capability, arguments in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {
        "id": 140933,
        "queueID": "Help Desk I",
        "status": "Human Review",
    } in updates
    assert any(
        capability == "service.ticket.note.create"
        for _, capability, _ in actions.calls
    )
    store.close()


def test_monitoring_alert_retryable_block_uses_on_hold_without_handoff(tmp_path: Path):
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="[Monitor] Antivirus status issue",
        playbook_id="datto_edr_av",
        source_queue="Monitoring Alert",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="blocked",
        last_reason="PROVIDER_HTTP_STATUS_503",
    )

    store.put(work)
    worker._synchronize_blocked_ticket_lifecycle(work, candidate())

    current = store.get(140933)
    assert current is not None
    assert current.phase == "blocked"
    updates = [
        arguments["payload"]
        for _, capability, arguments in actions.calls
        if capability == "service.ticket.update"
    ]
    assert {"id": 140933, "status": "On Hold"} in updates
    assert not any(
        update.get("queueID") == "Help Desk I"
        for update in updates
    )
    store.close()


class VulScanSplitReads(Reads):
    CONFIGS = {
        "PC-A": {
            "id": 2001,
            "companyID": 507,
            "isActive": True,
            "referenceNumber": "uid-a",
            "referenceTitle": "PC-A",
            "rmmDeviceAuditHostname": "PC-A",
        },
        "PC-B": {
            "id": 2002,
            "companyID": 507,
            "isActive": True,
            "referenceNumber": "uid-b",
            "referenceTitle": "PC-B",
            "rmmDeviceAuditHostname": "PC-B",
        },
    }

    def execute(self, capability, arguments):
        if capability == "service.configuration.search":
            name = str(arguments.get("name") or "")
            item = self.CONFIGS.get(name)
            return {
                "status": "succeeded",
                "evidence": {"data": {"items": [] if item is None else [item]}},
            }
        if capability == "endpoint.device.read":
            uid = str(arguments["resource_id"])
            by_uid = {item["referenceNumber"]: item for item in self.CONFIGS.values()}
            item = by_uid[uid]
            return {
                "status": "succeeded",
                "evidence": {
                    "record": {
                        "resource_id": uid,
                        "hostname": item["rmmDeviceAuditHostname"],
                        "online": True,
                    }
                },
            }
        return super().execute(capability, arguments)


class VulScanSplitActions(Actions):
    def __init__(self):
        super().__init__()
        self.ticket_ids = iter((3001, 3002, 3003, 3004))

    def execute(self, scope, capability, arguments):
        if capability == "service.ticket.create":
            self.calls.append((scope.playbook_id, capability, arguments))
            ticket_id = next(self.ticket_ids)
            return {
                "data": {
                    "itemId": ticket_id,
                    "jasonVerification": {
                        "readbackVerified": True,
                        "ticketId": ticket_id,
                        "verifiedFields": ["companyID", "title"],
                    },
                }
            }
        if capability == "service.ticket.note.create":
            self.calls.append((scope.playbook_id, capability, arguments))
            return {"data": {"itemId": 9001}}
        return super().execute(scope, capability, arguments)


def multi_device_vulscan_candidate():
    return QueueCandidate(
        resource_id="141900",
        priority=100,
        source_queue="Monitoring Alert",
        owned_by_jason=False,
        urgent=True,
        context={
            "id": 141900,
            "ticketNumber": "T20261003.0900",
            "title": "Vulnerability Detected by VulScan - Missing Critical Security Patch - KB5129195",
            "description": (
                "Issue: Missing Critical Security Patch - KB5129195\r\n"
                "Severity: Critical\r\n"
                "Affected Nodes: Discovery Agent PC-A (192.168.1.10 / AA:AA:AA:AA:AA:AA), "
                "PC-B (192.168.1.11 / BB:BB:BB:BB:BB:BB)"
            ),
            "companyID": 507,
            "configurationItemID": None,
            "priority": 1,
            "issueType": 23,
            "subIssueType": 497,
            "ticketType": 3,
            "_jason_source_status_label": "New",
        },
    )


def test_multi_device_vulscan_split_creates_one_child_per_verified_device(tmp_path: Path):
    actions = VulScanSplitActions()
    split_store = SQLiteTicketSplitStore(tmp_path / "split.sqlite3")
    splitter = TicketSplitExecutor(actions=actions, store=split_store)
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(multi_device_vulscan_candidate()),
        reads=VulScanSplitReads(),
        actions=actions,
        store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3"),
        promotion_store=ExactPromotionStore(
            approved_scopes={
                ("vulscan_missing_patch", "1.0.0"),
                ("vulscan_multi_device_split", "1.0.0"),
            }
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
        ticket_splitter=splitter,
    )

    assert worker._split_multi_device_vulscan(
        multi_device_vulscan_candidate(),
        VULSCAN_SCOPE,
    ) is True

    creates = [
        arguments["payload"]
        for _, capability, arguments in actions.calls
        if capability == "service.ticket.create"
    ]
    assert len(creates) == 2
    assert {item["configurationItemID"] for item in creates} == {2001, 2002}
    assert all(item["queueID"] == "Jason" for item in creates)
    assert all(item["status"] == "New" for item in creates)
    assert all("Source ticket: T20261003.0900" in item["description"] for item in creates)
    updates = [
        arguments["payload"]
        for _, capability, arguments in actions.calls
        if capability == "service.ticket.update"
    ]
    assert updates[0]["queueID"] == "Jason"
    assert updates[0]["status"] == "In Progress"
    assert updates[-1] == {"id": 141900, "status": "Complete"}
    assert len(split_store.list_for_source(141900)) == 2
    split_store.close()


def test_vulscan_split_requires_separate_promoted_create_scope(tmp_path: Path):
    actions = VulScanSplitActions()
    split_store = SQLiteTicketSplitStore(tmp_path / "split.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(multi_device_vulscan_candidate()),
        reads=VulScanSplitReads(),
        actions=actions,
        store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3"),
        promotion_store=ExactPromotionStore(
            approved_scopes={("vulscan_missing_patch", "1.0.0")}
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
        ticket_splitter=TicketSplitExecutor(actions=actions, store=split_store),
    )

    with pytest.raises(OperationalAutonomyError, match="split scope is not promoted"):
        worker._split_multi_device_vulscan(
            multi_device_vulscan_candidate(),
            VULSCAN_SCOPE,
        )
    assert not any(capability == "service.ticket.create" for _, capability, _ in actions.calls)
    split_store.close()

def test_unsupported_helpdesk_ticket_gets_one_gpt_insights_note_when_promoted(tmp_path: Path):
    class InsightReads(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                return {"status": "succeeded", "evidence": {"data": {"items": []}}}
            if capability == "endpoint.powershell.read":
                return {
                    "status": "succeeded",
                    "evidence": {"data": {"stdout": json.dumps({
                        "Name": "Ethernet",
                        "PhysicalMediaType": "802.3",
                        "Profile": "Rigginsco.local",
                    })}},
                }
            return super().execute(capability, arguments)

    item = QueueCandidate(
        resource_id="140999",
        priority=50,
        source_queue="Help Desk I",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140999,
            "ticketNumber": "T20261001.0099",
            "title": "My PC keeps disconnecting from the network",
            "description": "Connection drops randomly.",
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=InsightReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("gpt_insights_tech_assist",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()

    notes = [args["payload"] for _, capability, args in actions.calls if capability == "service.ticket.note.create"]
    assert len(notes) == 1
    assert notes[0]["title"] == "GPT Insights"
    assert notes[0]["publish"] == 2
    assert "Wired: Ethernet (Rigginsco.local)" in notes[0]["description"]
    assert "do not ask the technician or user to rediscover it" in notes[0]["description"]
    assert not any(capability == "service.ticket.update" for _, capability, _ in actions.calls)
    store.close()


def test_unsupported_helpdesk_ticket_does_not_write_without_exact_promotion(tmp_path: Path):
    item = QueueCandidate(
        resource_id="140998",
        priority=50,
        source_queue="Help Desk I",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140998,
            "ticketNumber": "T20261001.0098",
            "title": "General question Jason cannot classify",
            "description": "Please call me.",
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item), reads=Reads(), actions=actions, store=store,
        promotion_store=PromotionStore(promoted=()), max_active_work_items=2,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert actions.calls == []
    store.close()


def test_gpt_insights_does_not_run_in_help_desk_ii(tmp_path: Path):
    item = QueueCandidate(
        resource_id="140997",
        priority=50,
        source_queue="Help Desk II",
        owned_by_jason=False,
        urgent=False,
        context={
            "id": 140997,
            "ticketNumber": "T20261003.0097",
            "title": "Printer problem",
            "description": "Printer is not working.",
            "companyID": 507,
            "configurationItemID": 1583,
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("gpt_insights_tech_assist",)),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert not any(capability == "service.ticket.note.create" for _, capability, _ in actions.calls)
    store.close()



def test_gpt_insights_v02_updates_same_note_when_material_evidence_changes(tmp_path: Path):
    class InsightReads(Reads):
        def __init__(self):
            super().__init__()
            self.online = True

        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                return {"status": "succeeded", "evidence": {"data": {"items": []}}}
            if capability == "endpoint.device.read":
                return {
                    "status": "succeeded",
                    "evidence": {
                        "record": {
                            "resource_id": "device-uid-1",
                            "hostname": "PC-1",
                            "online": self.online,
                            "operatingSystem": "Microsoft Windows 11 Pro",
                        }
                    },
                }
            return super().execute(capability, arguments)

    base = candidate(title="Printer problem")
    item = replace(
        base,
        source_queue="Help Desk I",
        context={
            **base.context,
            "description": "Printer is not working.",
            "_jason_source_status_label": "New",
        },
    )
    reads = InsightReads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("gpt_insights_tech_assist",)),
        max_active_work_items=2,
        interval_seconds=30,
    )

    worker.tick()
    creates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.create"
    ]
    assert len(creates) == 1
    assert creates[0]["title"] == "GPT Insights"

    reads.ticket_notes = [{
        "id": 9001,
        "title": "GPT Insights",
        "description": creates[0]["description"],
        "noteType": 3,
        "publish": 2,
        "creatorResourceID": 29682930,
    }]
    reads.online = False
    worker.request_reconcile("test:material_evidence_change")
    worker.tick()

    updates = [
        args["payload"]
        for _, capability, args in actions.calls
        if capability == "service.ticket.note.update"
    ]
    assert len(updates) == 1
    assert updates[0]["id"] == 9001
    assert updates[0]["title"] == "GPT Insights"
    assert "offline" in updates[0]["description"]
    assert not any(
        str(payload.get("title") or "").startswith("GPT Insights - Update")
        for payload in updates
    )
    store.close()


def test_gpt_insights_v02_only_runs_for_help_desk_i_new(tmp_path: Path):
    base = candidate(title="Printer problem")
    item = replace(
        base,
        source_queue="Help Desk I",
        context={
            **base.context,
            "description": "Printer is not working.",
            "_jason_source_status_label": "In Progress",
        },
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("gpt_insights_tech_assist",)),
        max_active_work_items=2,
        interval_seconds=30,
    )
    worker.tick()
    assert not any(
        capability in {"service.ticket.note.create", "service.ticket.note.update"}
        for _, capability, _ in actions.calls
    )
    store.close()


def test_jason_activity_projects_meaningful_state_as_one_living_note(tmp_path: Path):
    reads = Reads()
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    work = OperationalWork(
        ticket_id=140933,
        ticket_number="T20260925.9999",
        title="Test",
        playbook_id="datto_edr_av",
        source_queue="Jason",
        company_id=507,
        configuration_item_id=1583,
        device_uid="device-uid-1",
        hostname="PC-1",
        phase="waiting_device_access:claim",
        last_reason="endpoint offline",
        updated_at="2026-10-06T10:00:00+00:00",
    )
    store.put(work)
    store.put(replace(
        work,
        updated_at="2026-10-06T11:00:00+00:00",
    ))

    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(candidate()),
        reads=reads,
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("jason_activity_log",)),
        max_active_work_items=2,
        interval_seconds=30,
    )
    worker._maybe_sync_jason_activity(work)
    creates = [
        args["payload"]
        for playbook, capability, args in actions.calls
        if playbook == "jason_activity_log"
        and capability == "service.ticket.note.create"
    ]
    assert len(creates) == 1
    assert creates[0]["title"] == "Jason Activity"
    assert creates[0]["description"].count("endpoint offline") == 1

    reads.ticket_notes = [{
        "id": 9010,
        "title": "Jason Activity",
        "description": creates[0]["description"],
        "noteType": 3,
        "publish": 2,
        "creatorResourceID": 29682930,
    }]
    resumed = replace(
        work,
        phase="claim",
        last_reason="Exact endpoint is online again; resuming preserved work.",
        updated_at="2026-10-06T12:00:00+00:00",
    )
    store.put(resumed)
    worker._maybe_sync_jason_activity(resumed)
    updates = [
        args["payload"]
        for playbook, capability, args in actions.calls
        if playbook == "jason_activity_log"
        and capability == "service.ticket.note.update"
    ]
    assert len(updates) == 1
    assert updates[0]["id"] == 9010
    assert updates[0]["description"].startswith(
        creates[0]["description"] + "\n\n"
    )
    assert "online again" in updates[0]["description"]
    store.close()


def test_gpt_insights_v021_runs_even_when_promoted_remediation_playbook_matches(tmp_path: Path):
    base = candidate(title="[Monitor] Antivirus status issue")
    item = replace(
        base,
        source_queue="Help Desk I",
        context={**base.context, "_jason_source_status_label": "New"},
    )
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(
            promoted=("gpt_insights_tech_assist", "datto_edr_av")
        ),
        max_active_work_items=2,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    assert any(
        capability == "service.ticket.note.create"
        and args.get("payload", {}).get("title") == "GPT Insights"
        for _, capability, args in actions.calls
    )
    store.close()


def test_backupiq_progress_percent_rejects_unverified_status_and_bad_values():
    from jason_runtime.autonomy_worker_runtime import OperationalAutonomyMaintenance
    parse = OperationalAutonomyMaintenance._backupiq_progress_percent
    assert parse({"status": "inprogress"}) is None
    assert parse({"progressPercent": "unknown"}) is None
    assert parse({"progressPercent": True}) is None
    assert parse({"progressPercent": -1}) is None
    assert parse({"progressPercent": 101}) is None
    assert parse({"progressPercent": "24.5"}) == 24.5
    assert parse({"percentComplete": 0}) == 0.0
    assert parse({"percentComplete": 100}) == 100.0
    assert parse({"progressPercentage": "NaN"}) is None


def test_ticket_lifecycle_cards_suppress_status_flapping_and_repeat_completion():
    class FingerprintStore:
        def __init__(self):
            self.values = {}

        def last_note_fingerprint(self, ticket_id, playbook_id, title):
            return self.values.get((ticket_id, playbook_id, title))

        def remember_note_fingerprint(self, ticket_id, playbook_id, title, fingerprint):
            self.values[(ticket_id, playbook_id, title)] = fingerprint

    sends = []
    worker = object.__new__(OperationalAutonomyMaintenance)
    worker.store = FingerprintStore()
    worker.completion_notifier = SimpleNamespace(send=lambda event, **kw: sends.append(event))
    work = SimpleNamespace(ticket_id=142415, playbook_id="backupiq_endpoint_backup", ticket_number="T20261011.0011", hostname="RBH-50940", title="BackupIQ")
    for status in ("In Progress", "On Hold", "In Progress", "Waiting Device Access"):
        worker._notify_ticket_event(work, "status_change", status)
    assert sends == []
    worker._notify_ticket_event(work, "pickup", "In Progress")
    worker._notify_ticket_event(work, "pickup", "In Progress")
    worker._notify_ticket_event(work, "status_change", "Complete")
    worker._notify_ticket_event(work, "status_change", "On Hold")
    worker._notify_ticket_event(work, "status_change", "Complete")
    assert sends == ["work_started", "work_completed"]


def test_deborah_gittens_backupiq_progress_never_spams_teams():
    class FingerprintStore:
        def __init__(self):
            self.values = {}

        def last_note_fingerprint(self, ticket_id, playbook_id, title):
            return self.values.get((ticket_id, playbook_id, title))

        def remember_note_fingerprint(self, ticket_id, playbook_id, title, fingerprint):
            self.values[(ticket_id, playbook_id, title)] = fingerprint

    store = FingerprintStore()
    sends = []
    worker = object.__new__(OperationalAutonomyMaintenance)
    worker.store = store
    worker.completion_notifier = SimpleNamespace(send=lambda event, **kwargs: sends.append((event, kwargs)))
    work = SimpleNamespace(
        ticket_id=141004, playbook_id="backupiq_endpoint_backup",
        ticket_number="T20261011.0004", hostname="DGV-50859",
        title="BackupIQ: Backup for asset is not available",
    )
    for status in ("In Progress", "On Hold", "In Progress", "Waiting Device Access", "In Progress"):
        worker._notify_ticket_event(work, "status_change", status)
    assert sends == []
    worker._notify_ticket_event(work, "pickup", "In Progress")
    worker._notify_ticket_event(work, "pickup", "In Progress")
    for status in ("On Hold", "In Progress", "In Progress"):
        worker._notify_ticket_event(work, "status_change", status)
    assert [event for event, _ in sends] == ["work_started"]
    worker._notify_ticket_event(work, "status_change", "Complete")
    worker._notify_ticket_event(work, "status_change", "Complete")
    assert [event for event, _ in sends] == ["work_started", "work_completed"]
    assert "DGV-50859" in sends[-1][1]["summary"]
    assert "Completed by Jason" in sends[-1][1]["summary"]


def test_legacy_pickup_fingerprint_does_not_resend_on_upgrade():
    import hashlib

    class FingerprintStore:
        def last_note_fingerprint(self, ticket_id, playbook_id, title):
            if title == "Teams - Ticket Activity - pickup":
                return hashlib.sha256(b"teams-ticket-v1|pickup|T20261011.0004|In Progress").hexdigest()
            return None

    sends = []
    worker = object.__new__(OperationalAutonomyMaintenance)
    worker.store = FingerprintStore()
    worker.completion_notifier = SimpleNamespace(send=lambda event, **kwargs: sends.append(event))
    work = SimpleNamespace(
        ticket_id=141004, playbook_id="backupiq_endpoint_backup",
        ticket_number="T20261011.0004", hostname="DGV-50859", title="BackupIQ",
    )
    worker._notify_ticket_event(work, "pickup", "In Progress")
    assert sends == []


def test_live_worker_scan_enqueues_each_unsupported_ticket_without_teams_io(tmp_path):
    """Unknown intake still enters the durable owner-notification outbox."""
    base = candidate(title="Unclassified application form data issue")
    item = replace(
        base,
        source_queue="Help Desk I",
        context={
            **base.context,
            "title": "Unclassified application form data issue",
            "description": "User requires unusual client-specific app troubleshooting",
            "_jason_source_status_label": "New",
        },
    )
    class NeverSendDuringScan:
        def __init__(self):
            self.calls = []
        def send(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            raise AssertionError("Ticket worker made a synchronous Teams call")
    notifier = NeverSendDuringScan()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item),
        reads=Reads(), actions=actions, store=store,
        promotion_store=PromotionStore(),
        completion_notifier=notifier,
        max_unsupported_triage_per_scan=1,
        interval_seconds=30,
        monotonic=iter((0.0, 31.0)).__next__,
    )
    worker.tick()
    assert store.classification_state(140933) == "unsupported_capability"
    rows = store._connection.execute(
        "SELECT event_type,state,arguments_json FROM autonomy_teams_notification_outbox"
    ).fetchall()
    assert len(rows)==1 and rows[0]["event_type"]=="work_blocked"
    assert rows[0]["state"]=="pending"
    args=json.loads(rows[0]["arguments_json"])
    assert "T20260925.9999" in args["summary"]
    assert "playbook" in args["owner_action"].casefold()
    assert notifier.calls == []
    assert actions.calls == []
    worker.tick()
    assert store._connection.execute(
        "SELECT count(*) FROM autonomy_teams_notification_outbox"
    ).fetchone()[0] == 1
    assert notifier.calls == []
    store.close()


def test_backupiq_stuck_active_install_job_escalates_without_redispatch(tmp_path, monkeypatch):
    """Live regression: provider active for 2+h must not block a slot forever."""
    from datetime import timedelta
    class JobReads:
        def execute(self, capability, arguments):
            assert capability == "automation.job.read"
            assert arguments == {"resource_id": "original-job-1"}
            return {
                "status": "succeeded",
                "evidence": {"data": {"job": {
                    "status": "active", "resource_id": "original-job-1",
                }}},
            }
    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path / "stuck-job.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=JobReads(), actions=actions, store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        interval_seconds=60,
    )
    started=(datetime.now(timezone.utc)-timedelta(hours=2,minutes=30)).isoformat()
    work=OperationalWork(
        ticket_id=141185,ticket_number="T20260925.0003",
        title=backupiq_candidate().context["title"],
        playbook_id="backupiq_endpoint_backup",source_queue="Jason",
        company_id=333,configuration_item_id=1259,device_uid="backup-device-1",
        hostname="APD-50399",phase="backupiq_reinstall_wait",
        job_uid="original-job-1",component_uid="original-component-1",
        repair_attempts=1,
        last_reason=f"backupiq_reinstall_started_at={started}; Installer dispatched.",
    )
    store.put(work)
    observed=[]
    monkeypatch.setattr(worker,"_write_note",lambda *args,**kwargs:observed.append((args,kwargs)))
    worker._poll_backupiq_reinstall(work)
    final=store.get(work.ticket_id)
    assert final is not None and final.phase=="escalated"
    assert final.job_uid=="original-job-1"
    assert final.component_uid=="original-component-1"
    assert final.repair_attempts==1
    assert len(observed)==1
    note=observed[0][0][1]
    assert "original-job-1" in note
    assert "nonterminal" in note
    assert "No second reinstall" in note
    assert not any(x[1]=="automation.component.execute" for x in actions.calls)
    assert [args["payload"] for _,cap,args in actions.calls if cap=="service.ticket.update"] == [{
        "id":141185,"queueID":"Help Desk I","status":"Human Review",
    }]
    store.close()



@pytest.mark.parametrize("failure", ["stale_or_unknown", "wrong_id", "missing_id"])
def test_backupiq_unknown_reinstall_job_never_dispatches_or_drops_identity(tmp_path, failure):
    class UnknownJobReads(Reads):
        def execute(self, capability, arguments):
            if capability == "automation.job.read":
                job = {"status": "stale_or_unknown" if failure == "stale_or_unknown" else "completed",
                       "resource_id": "different-job" if failure == "wrong_id" else arguments["resource_id"]}
                if failure == "missing_id": job.pop("resource_id")
                return {"status": "succeeded", "evidence": {"data": {"job": job}}}
            return super().execute(capability, arguments)
    actions = Actions()
    store = SQLiteOperationalWorkStore(tmp_path / "unknown-job.sqlite3")
    worker = OperationalAutonomyMaintenance(queue_source=QueueSource(backupiq_candidate()),
        reads=UnknownJobReads(), actions=actions, store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)), interval_seconds=60)
    work = OperationalWork(ticket_id=141185,ticket_number="T20260925.0003",
        title=backupiq_candidate().context["title"], playbook_id="backupiq_endpoint_backup", source_queue="Jason",
        company_id=333, configuration_item_id=1259, device_uid="backup-device-1", hostname="APD-50399",
        phase="backupiq_reinstall_wait", job_uid="original-job-1", component_uid="original-component-1",
        repair_attempts=1, last_reason="Persisted original provider job")
    store.put(work)
    worker.tick()
    after = store.get(work.ticket_id)
    assert after.phase == "blocked" and after.job_uid == work.job_uid
    assert after.component_uid == work.component_uid and after.repair_attempts == 1
    assert not any(call[1] == "automation.component.execute" for call in actions.calls)
    store.close()

def test_backupiq_recent_active_install_job_keeps_polling_without_mutation(tmp_path, monkeypatch):
    from datetime import timedelta
    class JobReads:
        def execute(self, capability, arguments):
            assert capability=="automation.job.read"
            return {"status":"succeeded","evidence":{"data":{"job":{"status":"running","resource_id":arguments["resource_id"]}}}}
    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path / "recent-job.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=JobReads(),actions=actions,store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        interval_seconds=60,
    )
    started=(datetime.now(timezone.utc)-timedelta(minutes=30)).isoformat()
    work=OperationalWork(
        ticket_id=141185,ticket_number="T20260925.0003",
        title=backupiq_candidate().context["title"],
        playbook_id="backupiq_endpoint_backup",source_queue="Jason",
        company_id=333,configuration_item_id=1259,
        device_uid="backup-device-1",hostname="APD-50399",
        phase="backupiq_reinstall_wait",job_uid="original-job-1",
        component_uid="original-component-1",repair_attempts=1,
        last_reason=f"backupiq_reinstall_started_at={started}; Installer dispatched.",
    )
    store.put(work)
    monkeypatch.setattr(worker,"_write_note",lambda *args,**kw:pytest.fail("no note while job fresh"))
    worker._poll_backupiq_reinstall(work)
    assert store.get(work.ticket_id).phase=="backupiq_reinstall_wait"
    assert actions.calls==[]
    store.close()


def test_backupiq_nonterminal_job_without_dispatch_timestamp_avoids_infinite_wait(tmp_path,monkeypatch):
    class JobReads:
        def execute(self, capability, arguments):
            assert capability=="automation.job.read"
            return {"status":"succeeded","evidence":{"data":{"job":{"status":"queued","resource_id":arguments["resource_id"]}}}}
    actions=Actions()
    store=SQLiteOperationalWorkStore(tmp_path / "missing-baseline.sqlite3")
    worker=OperationalAutonomyMaintenance(
        queue_source=QueueSource(backupiq_candidate()),
        reads=JobReads(),actions=actions,store=store,
        promotion_store=PromotionStore(promoted=("backupiq_endpoint_backup",)),
        interval_seconds=60,
    )
    work=OperationalWork(
        ticket_id=141185,ticket_number="T20260925.0003",
        title=backupiq_candidate().context["title"],
        playbook_id="backupiq_endpoint_backup",source_queue="Jason",
        company_id=333,configuration_item_id=1259,device_uid="backup-device-1",
        hostname="APD-50399",phase="backupiq_reinstall_wait",
        job_uid="original-job-1",component_uid="original-component-1",
        repair_attempts=1,last_reason="Original provider job present, dispatch timestamp absent.",
    )
    store.put(work)
    monkeypatch.setattr(worker,"_write_note",lambda *args,**kw:pytest.fail("no guessing note"))
    worker._poll_backupiq_reinstall(work)
    assert store.get(work.ticket_id).phase=="escalated"
    assert store.get(work.ticket_id).job_uid=="original-job-1"
    assert not any(x[1]=="automation.component.execute" for x in actions.calls)
    store.close()


def test_xyz_isolated_vulscan_notification_acceptance_without_provider_writes(
    tmp_path: Path, monkeypatch,
) -> None:
    """XYZ simulation exercises receipts without changing Gromelski production policy."""
    from dataclasses import replace

    import jason_runtime.autonomy_worker_runtime as runtime_module
    from jason_runtime.vulscan_client_policy import (
        VulScanDispositionPolicy,
        VulScanPolicyOverride,
        resolve_vulscan_policy as real_resolve_policy,
    )

    assert real_resolve_policy(client_id=1158, ticket_id=7701).client_notification_required is False
    xyz_only_policy = VulScanDispositionPolicy(
        terminal_status="Close Pending",
        primary_contact_id=30683022,
        client_notification_required=True,
        client_notification_template_id="vulscan-approved-or-installed-v1",
        continue_patch_monitoring=False,
    )
    isolated_overrides = (
        VulScanPolicyOverride(scope="client", scope_id="1158", policy=xyz_only_policy),
    )

    def isolated_policy(*, client_id=None, site_id=None, device_id=None,
                        user_id=None, ticket_id=None):
        # Test-only double allowlist: neither another client nor another
        # XYZ ticket inherits the synthetic disposition policy.
        exact_xyz_scope = str(client_id) == "1158" and str(ticket_id) == "7701"
        return real_resolve_policy(
            client_id=client_id, site_id=site_id, device_id=device_id,
            user_id=user_id, ticket_id=ticket_id,
            overrides=isolated_overrides if exact_xyz_scope else (),
        )

    monkeypatch.setattr(runtime_module, "resolve_vulscan_policy", isolated_policy)

    class XYZReads(VulscanBranchReads):
        receipt = None

        def execute(self, capability, arguments):
            if capability == "service.configuration.read":
                return {"status": "succeeded", "evidence": {"data": {"item": {
                    "id": 68, "companyID": 1158, "isActive": True,
                    "referenceNumber": "vul-device-1", "referenceTitle": "GAI-DT2850",
                }}}}
            if capability == "service.notification.history.search":
                assert arguments == {"company_id": 1158, "ticket_id": 7701, "page_size": 100}
                self.notification_history_reads += 1
                return {"status": "succeeded", "evidence": {"data": {
                    "items": [self.receipt] if self.receipt is not None else [],
                }}}
            return super().execute(capability, arguments)

    # Isolated receipt stub: this validates the XYZ fixture's ticket, recipient,
    # and post-baseline ID; the real Gromelski verifier is separately tested.
    def xyz_receipt_check(self, *, ticket_id, company_id, baseline_id):
        data = self._vulscan_notification_history_data(
            ticket_id=ticket_id, company_id=company_id,
        )
        return any(
            isinstance(row, dict)
            and row.get("ticketID") == 7701
            and row.get("recipientEmailAddress") == "al.bccomputers@gmail.com"
            and isinstance(row.get("id"), int)
            and row["id"] > baseline_id
            for row in data.get("items", ())
        )

    monkeypatch.setattr(
        runtime_module.OperationalAutonomyMaintenance,
        "_gromelski_notification_copy_observed",
        xyz_receipt_check,
    )
    xyz = replace(
        vulscan_candidate(), resource_id="7701", context={
            **vulscan_candidate().context, "id": 7701,
            "ticketNumber": "T20240821.0001", "companyID": 1158,
        },
    )
    reads = XYZReads("INSTALLED")
    actions = Actions()  # Records mock operations; never invokes a provider.
    store = SQLiteOperationalWorkStore(tmp_path / "xyz-vulscan-sim.sqlite3")
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(xyz), reads=reads,
        vulscan_notification_reads=reads, actions=actions, store=store,
        promotion_store=ExactPromotionStore(approved_scopes=(
            ("vulscan_missing_patch", "1.0.0"),
            ("vulscan_missing_patch", "1.1.0"),
        )),
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )

    assert isolated_policy(client_id=1158, ticket_id=7702).client_notification_required is False
    assert isolated_policy(client_id=208, ticket_id=7701).client_notification_required is False
    # Absent Owner promotion must block even the dedicated notification read
    # before any mock provider invocation. Restore only the test promotion.
    promoted_store = worker.promotion_store
    worker.promotion_store = ExactPromotionStore(
        approved_scopes=(("vulscan_missing_patch", "1.0.0"),)
    )
    with pytest.raises(OperationalAutonomyError, match="NOT_PROMOTED"):
        worker._notification_history_max_id(ticket_id=7701, company_id=1158)
    assert reads.notification_history_reads == 0
    worker.promotion_store = promoted_store
    for company_id, ticket_id in ((208, 7701), (1158, 7702)):
        with pytest.raises(OperationalAutonomyError, match="CLIENT_SCOPE_NOT_APPROVED"):
            worker._notification_history_max_id(ticket_id=ticket_id, company_id=company_id)
    assert reads.notification_history_reads == 0
    worker.tick()
    pending = store.get(7701)
    assert pending is not None
    assert pending.phase == "vulscan_client_notification_verify_complete"
    assert len([x for x in actions.calls if x[1] == "service.ticket.client.notification.create"]) == 1
    assert not any(x[1] == "service.ticket.update" and
                   x[2].get("payload", {}).get("status") == "Close Pending"
                   for x in actions.calls)

    # Restart/retry with no receipt: no resend and no terminal status.
    worker._apply_vulscan_client_disposition(pending, xyz.context, continue_monitoring=False)
    assert len([x for x in actions.calls if x[1] == "service.ticket.client.notification.create"]) == 1

    for invalid in (
        {"id": 0, "ticketID": 7701, "recipientEmailAddress": "al.bccomputers@gmail.com"},
        {"id": 100, "ticketID": 7702, "recipientEmailAddress": "al.bccomputers@gmail.com"},
        {"id": 101, "ticketID": 7701, "recipientEmailAddress": "other@example.com"},
    ):
        reads.receipt = invalid
        worker._verify_vulscan_client_notification(
            store.get(7701), continue_monitoring=False,
        )
        assert store.get(7701).phase == "vulscan_client_notification_verify_complete"
        assert not any(x[1] == "service.ticket.update" and
                       x[2].get("payload", {}).get("status") == "Close Pending"
                       for x in actions.calls)

    reads.receipt = {"id": 102, "ticketID": 7701,
                     "recipientEmailAddress": "al.bccomputers@gmail.com"}
    worker._verify_vulscan_client_notification(
        store.get(7701), continue_monitoring=False,
    )
    assert store.get(7701).phase == "complete"
    close_pending = [x for x in actions.calls if x[1] == "service.ticket.update"
                     and x[2].get("payload", {}).get("status") == "Close Pending"]
    assert len(close_pending) == 1
    assert close_pending[0][2]["payload"]["contactID"] == 30683022
    assert len([x for x in actions.calls if x[1] == "service.ticket.client.notification.create"]) == 1
    store.close()


def test_vulscan_notification_dispatch_intent_persists_atomically_across_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "notification-intent.sqlite3"
    first = SQLiteOperationalWorkStore(path)
    note = "Client - Approved Communication - vulscan-approved-or-installed-v1"
    baseline = f"{note} :: notification receipt baseline"
    assert first.claim_client_notification_send(
        141183, "vulscan_missing_patch", note, baseline, "sha-expected", 87
    )
    assert not first.claim_client_notification_send(
        141183, "vulscan_missing_patch", note, baseline, "sha-expected", 99
    )
    first.close()
    restarted = SQLiteOperationalWorkStore(path)
    assert restarted.last_note_fingerprint(
        141183, "vulscan_missing_patch", note
    ) == "dispatch-pending:sha-expected"
    assert restarted.last_note_fingerprint(
        141183, "vulscan_missing_patch", baseline
    ) == "87"
    assert not restarted.claim_client_notification_send(
        141183, "vulscan_missing_patch", note, baseline, "sha-expected", 100
    )
    restarted.close()


@pytest.mark.usefixtures("legacy_gai_vulscan_policy")
def test_vulscan_provider_accepted_then_worker_crashed_does_not_resend(
    tmp_path: Path,
) -> None:
    """A crash after non-idempotent provider acceptance must not double-send."""
    class ReceiptReads(VulscanBranchReads):
        receipt_visible = False

        def execute(self, capability, arguments):
            if capability == "service.notification.history.search":
                items = (
                    [{"id": 45, "ticketID": 141183,
                      "recipientEmailAddress": "chris.benton@e-gai.com"}]
                    if self.receipt_visible else []
                )
                return {"status": "succeeded", "evidence": {"data": {"items": items}}}
            return super().execute(capability, arguments)

    class CrashAfterProviderAcceptance(Actions):
        def execute(self, scope, capability, arguments):
            result = super().execute(scope, capability, arguments)
            if capability == "service.ticket.client.notification.create":
                # The provider may have accepted the send before caller crashed.
                raise RuntimeError("simulated process crash after provider acceptance")
            return result

    path = tmp_path / "worker.sqlite3"
    ticket = vulscan_candidate()
    work = OperationalWork(
        ticket_id=141183, ticket_number="T20260925.0001",
        title=ticket.context["title"], playbook_id="vulscan_missing_patch",
        source_queue="Jason", company_id=597, configuration_item_id=68,
        device_uid="vul-device-1", hostname="GAI-DT2850",
        phase="vulscan_investigate",
    )
    reads = ReceiptReads("INSTALLED")
    actions = CrashAfterProviderAcceptance()
    store = SQLiteOperationalWorkStore(path)
    store.put(work)
    promotion = ExactPromotionStore(
        approved_scopes=(
            ("vulscan_missing_patch", "1.0.0"),
            ("vulscan_missing_patch", "1.1.0"),
        ),
    )
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(ticket), reads=reads,
        vulscan_notification_reads=reads,
        actions=actions, store=store, promotion_store=promotion,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    with pytest.raises(RuntimeError, match="simulated process crash"):
        worker._apply_vulscan_client_disposition(
            work, ticket.context, continue_monitoring=False,
        )
    note_key = "Client - Approved Communication - vulscan-approved-or-installed-v1"
    assert str(store.last_note_fingerprint(
        work.ticket_id, work.playbook_id, note_key,
    )).startswith("dispatch-pending:")
    assert store.last_note_fingerprint(
        work.ticket_id, work.playbook_id,
        f"{note_key} :: notification receipt baseline",
    ) == "0"
    store.close()

    # A new process sees pending durable intent. Even with absent/delayed
    # history, it does NOT invoke the non-idempotent provider a second time.
    restarted_store = SQLiteOperationalWorkStore(path)
    restarted = OperationalAutonomyMaintenance(
        queue_source=QueueSource(ticket), reads=reads,
        vulscan_notification_reads=reads,
        actions=actions, store=restarted_store, promotion_store=promotion,
        interval_seconds=30, monotonic=iter((0.0,)).__next__,
    )
    restarted._apply_vulscan_client_disposition(
        restarted_store.get(141183), ticket.context, continue_monitoring=False,
    )
    pending = restarted_store.get(141183)
    assert pending.phase == "vulscan_client_notification_verify_complete"
    assert not any(
        cap == "service.ticket.update"
        and (args.get("payload") or {}).get("status") == "Close Pending"
        for _, cap, args in actions.calls
    )
    assert len([
        x for x in actions.calls
        if x[1] == "service.ticket.client.notification.create"
    ]) == 1

    reads.receipt_visible = True
    restarted._verify_vulscan_client_notification(
        pending, continue_monitoring=False,
    )
    assert restarted_store.get(141183).phase == "complete"
    assert not str(restarted_store.last_note_fingerprint(
        work.ticket_id, work.playbook_id, note_key,
    )).startswith("dispatch-pending:")
    assert len([
        x for x in actions.calls
        if x[1] == "service.ticket.client.notification.create"
    ]) == 1
    assert len([
        x for x in actions.calls
        if x[1] == "service.ticket.update"
        and x[2].get("payload", {}).get("status") == "Close Pending"
    ]) == 1
    restarted_store.close()


@pytest.mark.parametrize(
    ("patch_status", "expected_phase", "expected_ticket_status"),
    (
        ("INSTALLED", "complete", "Complete"),
        ("APPROVED_PENDING", "waiting_patch_window", "On Hold"),
        ("NOT_APPROVED", "waiting_patch_approval", "Waiting Patch Approval"),
    ),
)
def test_retired_gai_notification_phase_rechecks_patches_without_send(
    tmp_path: Path, patch_status: str, expected_phase: str, expected_ticket_status: str,
) -> None:
    """Old GAI receipts are not a requirement once the client override is retired."""
    from jason_runtime.vulscan_client_policy import resolve_vulscan_policy

    assert not resolve_vulscan_policy(client_id=597).client_notification_required
    ticket = vulscan_candidate()
    store = SQLiteOperationalWorkStore(tmp_path / "old-notification.sqlite3")
    first_not_approved = (
        datetime.now(timezone.utc) - timedelta(days=2)
    ).isoformat()
    original = OperationalWork(
        ticket_id=141183,
        ticket_number="T20260925.0001",
        title=ticket.context["title"],
        playbook_id="vulscan_missing_patch",
        source_queue="Jason",
        company_id=597,
        configuration_item_id=68,
        device_uid="vul-device-1",
        hostname="GAI-DT2850",
        phase="waiting_patch_approval",
        last_reason=f"first_not_approved_at={first_not_approved}; prior exact KB state",
    )
    store.put(original)
    store.put(replace(
        original,
        phase="vulscan_client_notification_verify_complete",
        last_reason="notification_baseline_id=0",
    ))
    note = "Client - Approved Communication - vulscan-approved-or-installed-v1"
    baseline = f"{note} :: notification receipt baseline"
    assert store.claim_client_notification_send(
        141183, "vulscan_missing_patch", note, baseline, "old-pilot-fingerprint", 0,
    )

    class NoNotificationReads:
        def execute(self, capability, arguments):
            raise AssertionError("retired pilot must not query notification history")

    reads = VulscanBranchReads(patch_status)
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(ticket),
        reads=reads,
        vulscan_notification_reads=NoNotificationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=4,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    current = store.get(141183)
    assert current is not None
    assert current.phase == expected_phase
    assert store.list_open() == ()
    assert store.last_note_fingerprint(
        141183, "vulscan_missing_patch", note,
    ) == "dispatch-pending:old-pilot-fingerprint"
    assert store.last_note_fingerprint(
        141183, "vulscan_missing_patch", baseline,
    ) == "0"
    assert reads.notification_history_reads == 0
    assert not any(
        capability == "service.ticket.client.notification.create"
        for _, capability, _ in actions.calls
    )
    updates = [
        args["payload"] for _, capability, args in actions.calls
        if capability == "service.ticket.update"
    ]
    assert any(u.get("status") == expected_ticket_status for u in updates)
    assert not any(u.get("status") == "Close Pending" for u in updates)
    if expected_phase == "waiting_patch_approval":
        assert f"first_not_approved_at={first_not_approved}" in current.last_reason
    assert any(
        "prior dispatch intent retained without resend" in row["reason"]
        for row in store.ticket_activity(141183)
    )
    store.close()


def test_retiring_four_gai_notification_slots_allows_new_ticket_admission(
    tmp_path: Path,
) -> None:
    """Four legacy waiters cannot monopolize admission after policy retirement."""
    from jason_runtime.vulscan_client_policy import resolve_vulscan_policy

    assert resolve_vulscan_policy(client_id=597).client_notification_required is False
    original = vulscan_candidate()
    stuck_ids = (143448, 143451, 143481, 143482)
    new_id = 143999
    candidates = []
    for ticket_id in (*stuck_ids, new_id):
        candidates.append(replace(
            original,
            resource_id=str(ticket_id),
            context={
                **original.context,
                "id": ticket_id,
                "ticketNumber": f"T20261111.{ticket_id}",
                "_jason_source_status_label": (
                    "In Progress" if ticket_id in stuck_ids else "New"
                ),
            },
        ))

    class AllTickets:
        def reconcile_candidates(self):
            return tuple(candidates)

    class NoNotificationReads:
        def execute(self, capability, arguments):
            raise AssertionError("cannot query retired client notification receipts")

    store = SQLiteOperationalWorkStore(tmp_path / "four-stalled.sqlite3")
    note = "Client - Approved Communication - vulscan-approved-or-installed-v1"
    baseline = f"{note} :: notification receipt baseline"
    for item in candidates[:4]:
        ticket_id = int(item.resource_id)
        store.put(OperationalWork(
            ticket_id=ticket_id,
            ticket_number=item.context["ticketNumber"],
            title=item.context["title"],
            playbook_id="vulscan_missing_patch",
            source_queue="Jason",
            company_id=597,
            configuration_item_id=68,
            device_uid="vul-device-1",
            hostname="GAI-DT2850",
            phase="vulscan_client_notification_verify_complete",
            last_reason="notification_baseline_id=0",
        ))
        assert store.claim_client_notification_send(
            ticket_id, "vulscan_missing_patch", note, baseline,
            f"old-pilot-fingerprint-{ticket_id}", 0,
        )
    assert len(store.list_open()) == 4

    reads = VulscanBranchReads("INSTALLED")
    actions = Actions()
    worker = OperationalAutonomyMaintenance(
        queue_source=AllTickets(),
        reads=reads,
        vulscan_notification_reads=NoNotificationReads(),
        actions=actions,
        store=store,
        promotion_store=PromotionStore(promoted=("vulscan_missing_patch",)),
        max_active_work_items=4,
        interval_seconds=30,
        monotonic=iter((0.0,)).__next__,
    )
    worker.tick()
    for ticket_id in stuck_ids:
        assert store.get(ticket_id).phase == "complete"
        assert store.last_note_fingerprint(
            ticket_id, "vulscan_missing_patch", note,
        ) == f"dispatch-pending:old-pilot-fingerprint-{ticket_id}"
    assert store.get(new_id) is not None, "fifth ticket must be admitted"
    assert store.get(new_id).phase == "complete"
    assert len(store.list_open()) == 0
    assert not any(
        cap == "service.ticket.client.notification.create"
        for _, cap, _ in actions.calls
    )
    assert reads.notification_history_reads == 0
    store.close()


@pytest.mark.parametrize("deny", [False, True])
def test_waiting_device_rechecks_are_bounded_fair_and_failure_isolated(tmp_path, monkeypatch, deny):
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    base = _owned_device_candidate(status_label="Waiting Device Access")
    rows = []
    for i in range(5):
        ticket_id = 140933 + i
        context = dict(base.context, id=ticket_id, ticketNumber=f"T20260925.{i:04}")
        if deny and i == 0:
            context["_jason_source_status_label"] = "In Progress"
        rows.append(replace(base, resource_id=str(ticket_id), context=context))
        store.put(OperationalWork(
            ticket_id=ticket_id, ticket_number=context["ticketNumber"],
            title=context["title"], playbook_id="datto_edr_av", source_queue="Jason",
            company_id=507, configuration_item_id=1583, device_uid=f"device-{i}",
            hostname=f"PC-{i}", phase="waiting_device_access:health_wait",
            last_reason="endpoint offline", updated_at=f"2026-09-25T00:00:0{i}+00:00",
        ))

    class DeniedActions(Actions):
        def execute(self, scope, capability, arguments):
            if deny and capability == "service.ticket.update":
                raise PermissionError("synthetic governance denial")
            return super().execute(scope, capability, arguments)

    checked = []
    worker = OperationalAutonomyMaintenance(
        queue_source=SimpleNamespace(reconcile_candidates=lambda: tuple(reversed(rows))),
        reads=OfflineReads(), actions=DeniedActions(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2,
        interval_seconds=30, max_candidate_evaluations_per_scan=2,
        monotonic=iter((0.,31.,62.)).__next__,
    )
    original = worker._device_access_state
    monkeypatch.setattr(worker, "_device_access_state",
                        lambda work: (checked.append(work.ticket_id), original(work))[1])
    worker.tick()
    assert checked == ([140934] if deny else [140934,140933])
    assert store.latest_scan().evaluated == 5
    assert store.latest_scan().waiting_device == 5
    assert store.get(140937).updated_at == "2026-09-25T00:00:04+00:00"
    activity_before = {i: store.ticket_activity(i) for i in range(140933,140938)}
    store.close()
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker.store = store
    assert {i: store.ticket_activity(i) for i in range(140933,140938)} == activity_before
    checked.clear()
    worker.tick()
    assert set(checked) == {140935,140936}
    assert store.latest_scan().evaluated == 5
    checked.clear()
    worker.tick()
    assert 140937 in checked and len(checked) <= 2
    assert all(store.classification_state(i) == "waiting_device_access" for i in range(140933,140938))
    store.close()


@pytest.mark.parametrize("result", ["denied", "unverified"])
def test_waiting_device_resume_requires_verified_status_and_keeps_scan_alive(tmp_path, result):
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    item = _owned_device_candidate(status_label="Waiting Device Access")
    store.put(OperationalWork(
        ticket_id=140933, ticket_number=item.context["ticketNumber"],
        title=item.context["title"], playbook_id="datto_edr_av", source_queue="Jason",
        company_id=507, configuration_item_id=1583, device_uid="device-uid-1",
        hostname="PC-1", phase="waiting_device_access:health_wait",
        job_uid="retained-job", last_reason="offline",
    ))

    class FailResume(Actions):
        def execute(self, scope, capability, arguments):
            if capability == "service.ticket.update":
                assert arguments["payload"] == {"id": 140933, "status": "In Progress"}
                if result == "denied":
                    raise PermissionError("synthetic denial")
                return {"data": {"jasonVerification": {"readbackVerified": False}}}
            pytest.fail(f"Unexpected action {capability}")

    worker = OperationalAutonomyMaintenance(
        queue_source=QueueSource(item), reads=Reads(), actions=FailResume(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2, interval_seconds=30,
    )
    worker.tick()
    current = store.get(140933)
    assert current.phase == "waiting_device_access:health_wait"
    assert current.job_uid == "retained-job"
    assert store.latest_scan().evaluated == 1
    assert store.latest_scan().waiting_device == 1
    store.close()


def test_waiting_device_held_ticket_does_not_consume_recheck_budget(tmp_path, monkeypatch):
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    base = _owned_device_candidate(status_label="Waiting Device Access")
    rows = []
    for i in range(2):
        tid = 140933 + i
        ctx = dict(base.context, id=tid, ticketNumber=f"T20260925.{i:04}")
        rows.append(replace(base, resource_id=str(tid), context=ctx))
        store.put(OperationalWork(
            ticket_id=tid, ticket_number=ctx["ticketNumber"], title=ctx["title"],
            playbook_id="datto_edr_av", source_queue="Jason", company_id=507,
            configuration_item_id=1583, device_uid=f"device-{i}", hostname=f"PC-{i}",
            phase="waiting_device_access:health_wait", last_reason="offline",
            updated_at=f"2026-09-25T00:00:0{i}+00:00",
        ))
    worker = OperationalAutonomyMaintenance(
        queue_source=SimpleNamespace(reconcile_candidates=lambda: tuple(rows)),
        reads=OfflineReads(), actions=Actions(), store=store,
        promotion_store=PromotionStore(), max_active_work_items=2, interval_seconds=30,
        max_candidate_evaluations_per_scan=1, legacy_ticket_holds=lambda: {140933: 507},
    )
    checked = []
    before = store.get(140933)
    before_activity = store.ticket_activity(140933)
    original = worker._device_access_state
    monkeypatch.setattr(worker, "_device_access_state",
                        lambda work: (checked.append(work.ticket_id), original(work))[1])
    worker.tick()
    assert checked == [140934]
    assert store.get(140933) == before
    assert store.ticket_activity(140933) == before_activity
    assert store._connection.execute(
        "SELECT last_waiting_recheck_at FROM autonomy_operational_work WHERE ticket_id=140933"
    ).fetchone()[0] is None
    store.close()


@pytest.mark.parametrize("result", ["denied", "unverified"])
def test_multiple_denied_waiting_and_legacy_statuses_do_not_abort_other_ticket(tmp_path, result):
    store = SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    base = _owned_device_candidate()
    waits = [
        ("waiting_patch_approval", "In Progress", "vulscan", "pending owner"),
        ("waiting_patch_window", "In Progress", "vulscan", "pending window"),
        ("waiting_recheck:health_wait", "On Hold", "datto_edr_av", "scheduled check"),
        ("escalated", "Human Review", BACKUPIQ_SCOPE.playbook_id, "inactive/offline endpoint"),
    ]
    rows = []
    for index, (phase, status, playbook, reason) in enumerate(waits, start=1):
        tid = 140933 + index
        ctx = dict(base.context, id=tid, ticketNumber=f"T20260925.{index:04}",
                   _jason_source_status_label=status)
        rows.append(replace(base, resource_id=str(tid), context=ctx))
        store.put(OperationalWork(
            ticket_id=tid, ticket_number=ctx["ticketNumber"], title=ctx["title"],
            playbook_id=playbook, source_queue="Jason", company_id=507,
            configuration_item_id=1583, device_uid="device-uid-1", hostname="PC-1",
            phase=phase, job_uid=f"retained-{index}", component_uid="retained-component",
            last_reason=reason, updated_at="2026-09-25T00:00:00+00:00",
        ))
    rows.append(candidate())
    denied_ids = {140934,140935,140936,140937}
    class SelectiveActions(Actions):
        def execute(self, scope, capability, arguments):
            if capability == "service.ticket.update" and arguments["payload"]["id"] in denied_ids:
                if result == "denied":
                    raise PermissionError("synthetic per-ticket denial")
                return {"data": {"jasonVerification": {"readbackVerified": False}}}
            return super().execute(scope, capability, arguments)
    actions=SelectiveActions()
    worker=OperationalAutonomyMaintenance(
        queue_source=SimpleNamespace(reconcile_candidates=lambda: tuple(rows)),
        reads=Reads(), actions=actions, store=store, promotion_store=PromotionStore(),
        max_active_work_items=2, interval_seconds=30, monotonic=iter((0.,31.)).__next__,
    )
    # Previous verified status cache may disagree with the fresh PSA row.
    # It must never allow a phase transition after a denied/unverified write.
    worker._ticket_status_cache.update({140934:"Waiting Patch Approval",140935:"On Hold",
                                        140936:"In Progress",140937:"In Progress"})
    worker.tick()
    scan=store.latest_scan()
    assert scan.evaluated==5 and scan.governance_blocked==4 and scan.selected==1
    assert actions.jobs==1 and store.get(140933).phase=="health_wait"
    for index,(phase,_,_,_) in enumerate(waits,start=1):
        tid=140933+index
        work=store.get(tid)
        assert work.phase==phase and work.job_uid==f"retained-{index}"
        assert work.component_uid=="retained-component"
        assert store.classification_state(tid)=="governance_blocked"
    store.close()


def test_notification_reconciliation_failure_cools_down_and_preserves_history(tmp_path, monkeypatch):
    store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    item=_owned_device_candidate(status_label="On Hold")
    work=OperationalWork(
        ticket_id=140933,ticket_number=item.context["ticketNumber"],title=item.context["title"],
        playbook_id="datto_edr_av",source_queue="Jason",company_id=507,
        configuration_item_id=1583,device_uid="device-uid-1",hostname="PC-1",
        phase="waiting_recheck:health_wait",job_uid="retained",last_reason="scheduled",
        updated_at="2026-09-25T00:00:00+00:00",
    )
    store.put(work)
    attempts=[]
    class FailedRead(Reads):
        def execute(self, capability, arguments):
            if capability == "service.ticket.search":
                attempts.append(int(arguments["resource_id"]))
                raise PermissionError("synthetic read denial")
            return super().execute(capability,arguments)
    worker=OperationalAutonomyMaintenance(queue_source=QueueSource(item),reads=FailedRead(),
        actions=Actions(),store=store,promotion_store=PromotionStore(),interval_seconds=30)
    def failed_diagnostics(*args,**kwargs):raise RuntimeError("synthetic diagnostic append failure")
    monkeypatch.setattr(worker,"_audit_diagnostic",failed_diagnostics)
    before=store.ticket_activity(140933)
    worker._reconcile_completed_notification_blocks()
    assert attempts==[140933] and store.get(140933)==work
    store.close()
    store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    worker.store=store
    worker._reconcile_completed_notification_blocks()
    assert attempts==[140933] and store.ticket_activity(140933)==before
    # Explicitly age only the scheduler observation; do not alter last state evidence.
    with store._connection:
        store._connection.execute("UPDATE autonomy_operational_work SET last_waiting_recheck_at=? WHERE ticket_id=?",
                                  ("2026-09-25T00:00:00+00:00",140933))
    worker._reconcile_completed_notification_blocks()
    assert attempts==[140933,140933] and store.get(140933)==work
    store.close()


@pytest.mark.parametrize("result", ["denied", "unverified"])
def test_denied_admission_status_preserves_deferred_identity_and_other_work(tmp_path, monkeypatch, result):
    from jason_runtime.autonomy_worker_runtime import DeviceAccessDeferred
    store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    item=_owned_device_candidate()
    ctx=dict(item.context,id=140934,ticketNumber="T20260925.9998")
    deferred=replace(item,resource_id="140934",context=ctx,urgent=True)
    work=OperationalWork(ticket_id=140934,ticket_number=ctx["ticketNumber"],title=ctx["title"],
        playbook_id="datto_edr_av",source_queue="Jason",company_id=507,configuration_item_id=1583,
        device_uid="device-uid-1",hostname="PC-1",phase="claim",last_reason="offline")
    class SelectiveActions(Actions):
        def execute(self, scope, capability, arguments):
            if capability=="service.ticket.update" and arguments["payload"]["id"]==140934:
                if result=="denied":raise PermissionError("synthetic waiting status denial")
                return {"data":{"jasonVerification":{"readbackVerified":False}}}
            return super().execute(scope,capability,arguments)
    actions=SelectiveActions()
    worker=OperationalAutonomyMaintenance(
        queue_source=SimpleNamespace(reconcile_candidates=lambda:(deferred,candidate())),
        reads=Reads(),actions=actions,store=store,promotion_store=PromotionStore(),
        max_active_work_items=2,interval_seconds=30)
    original=worker._admit
    def selective(item,scope):
        if item.resource_id=="140934":
            raise DeviceAccessDeferred(work=work,reason="Endpoint is not currently online")
        return original(item,scope)
    monkeypatch.setattr(worker,"_admit",selective)
    worker.tick()
    assert store.get(140934).phase=="waiting_device_access:claim"
    assert store.get(140934).device_uid==work.device_uid
    assert store.classification_state(140934)=="governance_blocked"
    assert store.latest_scan().evaluated==2 and store.latest_scan().selected==1
    assert actions.jobs==1 and store.get(140933).phase=="health_wait"
    store.close()


@pytest.mark.parametrize("deny_note", [False, True])
def test_block_preserves_unverified_job_evidence_regardless_of_note(tmp_path, deny_note):
    store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    item=_owned_device_candidate()
    work=OperationalWork(ticket_id=140933,ticket_number=item.context["ticketNumber"],
        title=item.context["title"],playbook_id="datto_edr_av",source_queue="Jason",
        company_id=507,configuration_item_id=1583,device_uid="device-uid-1",
        hostname="PC-1",phase="health_wait",job_uid="retained",component_uid="component")
    class DeniedNote(Actions):
        def execute(self,scope,capability,arguments):
            if capability=="service.ticket.note.create" and deny_note:raise PermissionError("synthetic note denial")
            return super().execute(scope,capability,arguments)
    worker=OperationalAutonomyMaintenance(queue_source=QueueSource(item),reads=Reads(),
        actions=DeniedNote(),store=store,promotion_store=PromotionStore(),interval_seconds=30)
    store.put(work)
    # An existing job requires a verified outcome. A denied read cannot
    # be treated as terminal even when the explanatory note succeeds.
    def denied_job_advance(*args):raise PermissionError("synthetic job read denied")
    worker._advance=denied_job_advance
    worker.tick()
    current=store.get(140933)
    assert current.phase=="blocked" and current.job_uid=="retained"
    assert current.component_uid=="component"
    # Fresh source-version changes cannot release a retained job for re-admission.
    worker.queue_source=QueueSource(replace(item,source_version="new-psa-version"))
    worker.request_reconcile("synthetic source changed")
    worker.tick()
    assert store.get(140933).phase=="blocked" and store.get(140933).job_uid=="retained"
    assert store.classification_state(140933)=="governance_blocked"
    assert worker.actions.jobs==0
    assert store.latest_scan().evaluated==1
    store.close()


@pytest.mark.parametrize("status", ["In Progress", "Waiting Device Access"])
def test_mismatched_deferred_work_never_writes_other_ticket(tmp_path, status):
    from jason_runtime.autonomy_worker_runtime import DeviceAccessDeferred, EDR_SCOPE
    store=SQLiteOperationalWorkStore(tmp_path / "worker.sqlite3")
    item=_owned_device_candidate(status_label=status)
    other=OperationalWork(ticket_id=140999,ticket_number="T20260925.9998",title="Other",
        playbook_id="datto_edr_av",source_queue="Jason",company_id=507,configuration_item_id=1583,
        device_uid="device-uid-1",hostname="PC-1",phase="health_wait",job_uid="other-job",
        updated_at="2026-09-25T00:00:00+00:00")
    store.put(other)
    actions=Actions()
    worker=OperationalAutonomyMaintenance(queue_source=QueueSource(item),reads=Reads(),
        actions=actions,store=store,promotion_store=PromotionStore(),interval_seconds=30)
    error=DeviceAccessDeferred(work=other,reason="endpoint is not currently online")
    assert worker._record_admission_failure_isolated(item,EDR_SCOPE,error) is False
    assert store.get(140933) is None and store.get(140999)==other
    assert actions.calls==[]
    store.close()


def test_low_disk_non_c_volume_review_uses_only_exact_audit_and_open_alert(tmp_path):
    original = low_disk_candidate()
    title = original.context["title"].replace("C: Drive", "E: Drive")
    selected = replace(original, context={**original.context, "title": title})

    class NonCReads(LowDiskReads):
        def __init__(self):
            super().__init__(protected=True, free_gib=125)
            self.probes = []
            self.alert_data_override = {
                "items": [{"alertUid": "synthetic-e-open", "resolved": False,
                    "alertContext": {"@class": "perf_disk_usage_ctx", "diskName": "E:",
                                     "thresholdType": "PERCENT", "threshold": 90},
                    "alertSourceInfo": {"deviceUid": "disk-device-1"}}],
                "pageDetails": {"count": 1, "totalCount": 1, "nextPageUrl": None},
            }

        def execute(self, capability, arguments):
            if capability == "service.ticket.read" and arguments.get("ticket_id") == 141100:
                return {"status": "succeeded", "evidence": {"data": {"items": [{
                    "id": 141100, "companyID": 597, "configurationItemID": 280,
                    "title": title, "status": "Complete",
                }]}}}
            if capability == "endpoint.powershell.read":
                self.probes.append(arguments["command"])
                raise TimeoutError("synthetic C-only diagnostic timeout")
            result = super().execute(capability, arguments)
            if capability == "endpoint.audit.read":
                result["evidence"]["audit"]["logicalDisks"].append({
                    "description": "Local Fixed Disk", "diskIdentifier": "E:",
                    "freespace": 67 * 1024**3, "size": 1000 * 1024**3,
                })
            return result

    reads = NonCReads()
    worker, store, actions = _promoted_low_disk_worker(tmp_path, reads)
    worker.queue_source = QueueSource(selected)
    store.put(OperationalWork(ticket_id=141100, ticket_number="T20260101.0001", title=title,
        playbook_id="low_disk_space", source_queue="Monitoring Alert", company_id=597,
        configuration_item_id=280, device_uid="disk-device-1", hostname="GAI-LT2830", phase="blocked"))
    worker.tick()
    first = store.get(141101)
    assert first.phase == "waiting_recheck:low_disk_investigate"
    assert "low_disk_healthy_audit_at" not in first.last_reason and "low_disk_repeat_of" not in first.last_reason
    _expire_low_disk_grace(store)
    worker.tick()
    final = store.get(141101)
    assert final.phase == "escalated" and "E: requires volume-specific technician review" in final.last_reason
    assert "low_disk_repeat_of" not in final.last_reason and store.get(141100).phase == "blocked"
    assert reads.probes == []  # C diagnostics would time out; never run them for E.
    assert not any(cap == "automation.component.execute" for _,cap,_ in actions.calls)
    notes = [args["payload"]["description"] for _,cap,args in actions.calls if cap == "service.ticket.note.create"]
    assert any("E: has 67.0 GB free of 1000.0 GB (6.7% free)" in body and
               "1 authoritative open disk alert(s) for E:" in body and
               "No volume-specific root-cause diagnostic" in body for body in notes)
    assert all("C:\\" not in body and "synthetic C-only diagnostic timeout" not in body for body in notes)
    updates = [args["payload"] for _,cap,args in actions.calls if cap == "service.ticket.update"]
    assert {"id": 141101, "queueID": "Help Desk I", "status": "Human Review"} in updates
    assert not any(row.get("status") == "Complete" for row in updates)
    assert not any(row.get("id") == 141100 for row in updates)

    # A separate ticket with a delivery error is not linked to the disk
    # incident, and a retryable provider failure is not a completion.
    unrelated = candidate()
    blocked = OperationalWork(ticket_id=int(unrelated.resource_id),
        ticket_number=unrelated.context["ticketNumber"], title=unrelated.context["title"],
        playbook_id="datto_edr_av", source_queue="Monitoring Alert", company_id=507,
        configuration_item_id=1583, device_uid="other-synthetic-device", hostname="PC-1",
        phase="blocked", last_reason="PROVIDER_HTTP_STATUS_503")
    store.put(blocked)
    worker._synchronize_blocked_ticket_lifecycle(blocked, unrelated)
    assert store.get(blocked.ticket_id).phase == "blocked"
    assert store.get(blocked.ticket_id).last_reason == "PROVIDER_HTTP_STATUS_503"
    assert store.get(141101).phase == "escalated"
    assert any(args["payload"] == {"id": blocked.ticket_id,"status":"On Hold"}
        for _,cap,args in actions.calls if cap=="service.ticket.update")
    assert not any(args["payload"].get("status")=="Complete"
        for _,cap,args in actions.calls if cap=="service.ticket.update")
    store.close()
