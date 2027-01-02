"""Production autonomous ticket worker for bounded approved playbooks.

The worker is deliberately narrower than generic "AI autonomy".  It continuously
reviews the approved Autotask intake queues, claims only tickets that satisfy a
deterministic operational playbook, executes only capabilities covered by an
exact durable owner promotion, verifies provider outcomes independently, and
fails closed whenever identity, evidence, authority, or verification is
ambiguous.

The first production executor is the health-only Datto EDR/AV path.  It may:
* claim an exact ticket with an existing active CI whose DRMM UID is authoritative;
* run the standing-safe EDR/AV health component;
* when health is not proven, run the separately standing-safe Force Reinstall
  component once;
* rerun the authoritative health component;
* document and close only after Status=Healthy is observed.

It never remediates threat-triggered tickets, schedules reboots, runs
free-form PowerShell, or performs clean-uninstall recovery. Unsupported
tickets may receive bounded read-only evidence collection using fixed
commands only; changing anything remains approval-gated.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from autonomous_remediation.autonomous_principal import (
    AutonomousRequestFactory,
    StandingPolicyAuthorization,
)
from autonomous_remediation.autotask_queue_source import (
    AutotaskQueueDiscoveryConfig,
    AutotaskQueueSource,
)
from autonomous_remediation.playbook_autonomy_approval import (
    SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.datto_edr_av_playbook import PLAYBOOK_VERSION as EDR_PLAYBOOK_VERSION
from autonomous_remediation.datto_edr_av_runtime_contract import VERIFIED_COMPONENTS
from autonomous_remediation.deb_availability import (
    DebAssetSelection,
    DebAvailabilityState,
    select_deb_asset,
)

from .low_disk_analysis import (
    LARGE_FILE_COMMAND,
    LOW_DISK_GRACE_SECONDS,
    PHYSICAL_DISK_COMMAND,
    RELIABILITY_COMMAND,
    SOFTWARE_DISTRIBUTION_COMMAND,
    SYSMON_COMMAND,
    SYSMON_DEPENDENCY_COMMAND,
    SYSTEM_FILE_COMMAND,
    TOP_FOLDER_COMMAND,
    VSS_COMMAND,
    artifact_bytes,
    choose_cleanup,
    disk_trigger,
    exact_open_disk_alerts,
    volume_bytes,
    numeric,
    parse_json_records,
    recommendation,
    relevant_findings,
    storage_health_summary,
)
from .unexpected_shutdown_analysis import (
    INCIDENT_WINDOW_MS,
    PHYSICAL_DISK_COMMAND as SHUTDOWN_PHYSICAL_DISK_COMMAND,
    RELIABILITY_COMMAND as SHUTDOWN_RELIABILITY_COMMAND,
    SHUTDOWN_EVENT_COMMAND,
    VOLUME_HEALTH_COMMAND,
    WHEA_EVENT_COMMAND,
    classify_site_scope,
    protected_role as shutdown_protected_role,
    shutdown_character,
    site_event_id,
    storage_health_risk as shutdown_storage_health_risk,
)
from .approved_client_messages import resolve_approved_client_message
from .technical_notes import TechnicalNote, canonical_title, legacy_technical_note, render_technical_note
from .ticket_split_runtime import TicketSplitExecutor, TicketSplitRequest, TicketSplitTarget
from autonomous_remediation.offline_ticket_augmentation import (
    SiteContextEvidence,
    SiteWitness,
    classify_site_context,
    is_offline_ticket,
    render_site_context_note,
)
from .vulscan_client_policy import resolve_vulscan_policy
from .vulscan_non_kb import (
    analyze_non_kb_vulscan,
    render_non_kb_assessment,
)
from .gpt_insights import (
    AUGMENTATION_ID as GPT_INSIGHTS_AUGMENTATION_ID,
    InsightEvidence,
    NETWORK_COMMAND as GPT_INSIGHTS_NETWORK_COMMAND,
    classify_ticket as classify_gpt_insights_ticket,
    connection_summary as gpt_insights_connection_summary,
    material_fingerprint as gpt_insights_fingerprint,
    render_insight as render_gpt_insight,
)
from .unsupported_ticket_triage import (
    TRIAGE_NOTE_TITLE, gather as gather_unsupported_triage,
    category_for as unsupported_triage_category, render_triage_note,
)

# Force a single safe re-evaluation of old read-policy-denied rows after an
# implementation change, without editing production SQLite state manually.
UNSUPPORTED_TRIAGE_LOGIC_VERSION = "read_only_admission_assurance_v5"
from .managed_ticket_notes import (
    GPT_INSIGHTS_TITLE,
    exact_named_note,
    managed_note_mutation,
    render_activity_chunks,
)


@dataclass(frozen=True, slots=True)
class PlaybookScope:
    playbook_id: str
    playbook_version: str
    policy_id: str
    required_action_capabilities: tuple[str, ...]


PLAYBOOK_ID = "datto_edr_av"
PLAYBOOK_VERSION = EDR_PLAYBOOK_VERSION
POLICY_ID = "playbook-autonomy:datto_edr_av"
REQUIRED_ACTION_CAPABILITIES = (
    "automation.component.execute",
    "service.ticket.note.create",
    "service.ticket.update",
)
EDR_SCOPE = PlaybookScope(
    playbook_id=PLAYBOOK_ID,
    playbook_version=PLAYBOOK_VERSION,
    policy_id=POLICY_ID,
    required_action_capabilities=REQUIRED_ACTION_CAPABILITIES,
)
DNS_SCOPE = PlaybookScope(
    playbook_id="dns_agent_diagnostic",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:dns_agent_diagnostic",
    required_action_capabilities=REQUIRED_ACTION_CAPABILITIES,
)
SECURITY_LOG_SCOPE = PlaybookScope(
    playbook_id="security_log_self_heal",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:security_log_self_heal",
    required_action_capabilities=REQUIRED_ACTION_CAPABILITIES,
)
POST_SCOPE = PlaybookScope(
    playbook_id="post_error_investigation",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:post_error_investigation",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
UNEXPECTED_SHUTDOWN_SCOPE = PlaybookScope(
    playbook_id="unexpected_shutdown",
    playbook_version="1.1.0",
    policy_id="playbook-autonomy:unexpected_shutdown",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
BACKUPIQ_SCOPE = PlaybookScope(
    playbook_id="backupiq_endpoint_backup",
    playbook_version="1.2.0",
    policy_id="playbook-autonomy:backupiq_endpoint_backup",
    required_action_capabilities=(
        "automation.component.execute",
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
LOW_DISK_SCOPE = PlaybookScope(
    playbook_id="low_disk_space",
    playbook_version="1.1.0",
    policy_id="playbook-autonomy:low_disk_space",
    required_action_capabilities=(
        "automation.component.execute",
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
# Preserve the exact previously owner-promoted diagnostic/classification scope.
# The v1.1 client-disposition branch is separately promotion-bound so adding
# client communication cannot disable safe core VulScan work.
VULSCAN_SCOPE = PlaybookScope(
    playbook_id="vulscan_missing_patch",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:vulscan_missing_patch",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
VULSCAN_SPLIT_SCOPE = PlaybookScope(
    playbook_id="vulscan_multi_device_split",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:vulscan_multi_device_split",
    required_action_capabilities=(
        "service.ticket.create",
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
CLIENT_QUESTION_SCOPE = PlaybookScope(
    playbook_id="client_information_request",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:client_information_request",
    required_action_capabilities=("service.ticket.client.notification.create",),
)

VULSCAN_CLIENT_DISPOSITION_SCOPE = PlaybookScope(
    playbook_id="vulscan_missing_patch",
    playbook_version="1.1.0",
    policy_id="playbook-autonomy:vulscan_missing_patch",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.update",
        "service.ticket.client.notification.create",
    ),
)
DISK_BAD_BLOCK_SCOPE = PlaybookScope(
    playbook_id="disk_bad_block_event_7",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:disk_bad_block_event_7",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
IDLE_LOG_OFF_SCOPE = PlaybookScope(
    playbook_id="idle_log_off",
    playbook_version="1.1.0",
    policy_id="playbook-autonomy:idle_log_off",
    required_action_capabilities=(
        "automation.component.execute",
        "service.ticket.note.create",
        "service.ticket.update",
    ),
)
OFFLINE_AUGMENTATION_SCOPE = PlaybookScope(
    playbook_id="offline_ticket_context_augmentation",
    playbook_version="0.1.0",
    policy_id="playbook-autonomy:offline_ticket_context_augmentation",
    required_action_capabilities=(
        "service.ticket.note.create",
    ),
)
GPT_INSIGHTS_SCOPE = PlaybookScope(
    playbook_id="gpt_insights_tech_assist",
    playbook_version="0.2.1",
    policy_id="playbook-autonomy:gpt_insights_tech_assist",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.note.update",
    ),
)
# Dedicated standing owner promotion is required before a generic
# read-only diagnostic may write a technician-visible Autotask internal note.
# This never inherits a remediation playbook's action scope.
UNSUPPORTED_TRIAGE_NOTE_SCOPE = PlaybookScope(
    playbook_id="unsupported_readonly_triage_note",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:unsupported_readonly_triage_note",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.note.update",
    ),
)
UNSUPPORTED_TRIAGE_HANDOFF_STATES = frozenset({
    "needs_human_review",
    "needs_device_identity",
    "needs_execution_authority",
    "needs_security_review",
    "needs_playbook_review",
    # No further autonomous safe branch is available after an evidence-only
    # assessment or an evidence gap; hand off, never claim ticket resolution.
    "read_only_assessed",
    "needs_diagnostic_evidence",
})

UNSUPPORTED_TRIAGE_HANDOFF_SCOPE = PlaybookScope(
    playbook_id="unsupported_triage_human_review",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:unsupported_triage_human_review",
    required_action_capabilities=("service.ticket.update",),
)
JASON_ACTIVITY_SCOPE = PlaybookScope(
    playbook_id="jason_activity_log",
    playbook_version="1.0.0",
    policy_id="playbook-autonomy:jason_activity_log",
    required_action_capabilities=(
        "service.ticket.note.create",
        "service.ticket.note.update",
    ),
)
PLAYBOOK_SCOPES = {
    EDR_SCOPE.playbook_id: EDR_SCOPE,
    DNS_SCOPE.playbook_id: DNS_SCOPE,
    SECURITY_LOG_SCOPE.playbook_id: SECURITY_LOG_SCOPE,
    POST_SCOPE.playbook_id: POST_SCOPE,
    UNEXPECTED_SHUTDOWN_SCOPE.playbook_id: UNEXPECTED_SHUTDOWN_SCOPE,
    BACKUPIQ_SCOPE.playbook_id: BACKUPIQ_SCOPE,
    LOW_DISK_SCOPE.playbook_id: LOW_DISK_SCOPE,
    VULSCAN_SCOPE.playbook_id: VULSCAN_SCOPE,
    DISK_BAD_BLOCK_SCOPE.playbook_id: DISK_BAD_BLOCK_SCOPE,
    IDLE_LOG_OFF_SCOPE.playbook_id: IDLE_LOG_OFF_SCOPE,
    OFFLINE_AUGMENTATION_SCOPE.playbook_id: OFFLINE_AUGMENTATION_SCOPE,
    GPT_INSIGHTS_SCOPE.playbook_id: GPT_INSIGHTS_SCOPE,
    JASON_ACTIVITY_SCOPE.playbook_id: JASON_ACTIVITY_SCOPE,
    UNSUPPORTED_TRIAGE_NOTE_SCOPE.playbook_id: UNSUPPORTED_TRIAGE_NOTE_SCOPE,
    UNSUPPORTED_TRIAGE_HANDOFF_SCOPE.playbook_id: UNSUPPORTED_TRIAGE_HANDOFF_SCOPE,
}

HEALTH_COMPONENT_NAME = "Check Datto EDR/AV Status AOT Ver 12122025-1"
REPAIR_COMPONENT_NAME = "Datto EDR Force Reinstall and Upgrade [WIN] AOT 09162024"
DNS_DIAGNOSTIC_COMPONENT_NAME = "DNSFilter / DNS Agent Diagnostic [WIN] AOT Ver 09242026"
DNS_DIAGNOSTIC_COMPONENT_UID = "c3340a58-48d5-457b-bc30-5fd79e5ad8b1"
IDLE_LOG_OFF_SETTER_NAME = "Set Idle Log Off AOT Ver 02042026-1"
IDLE_LOG_OFF_SETTER_UID = "acc6a240-881d-4655-9470-87f60c8e35e8"
SECURITY_LOG_QUICK_TEST_NAME = "Security Log Quick Test [WIN] AOT Ver 12012025-1"
SECURITY_LOG_QUICK_TEST_UID = "a50d486b-2cce-4658-9e11-64fb6bf9ab9d"
SECURITY_LOG_SELF_HEAL_NAME = "Security Log Self-Heal [WIN] AOT Ver 11262025-2"
SECURITY_LOG_SELF_HEAL_UID = "cdd297b4-378f-4ffc-b272-56833e926c81"
BACKUPIQ_INSTALLER_NAME = "Datto Endpoint Backup Agent v2 [WIN]"
BACKUPIQ_INSTALLER_UID = "f39412b2-bfdc-4ac6-b4be-f2fa8bc5f967"
BACKUPIQ_REINSTALL_VERIFY_SECONDS = 3 * 60 * 60
# Human review only; never cancel or re-execute a nonterminal Datto job.
BACKUPIQ_REINSTALL_JOB_STALL_SECONDS = 2 * 60 * 60
BACKUPIQ_INITIAL_BACKUP_MAX_SECONDS = 7 * 24 * 60 * 60
BACKUPIQ_PROGRESS_STALL_SECONDS = 12 * 60 * 60
LOW_DISK_SYSMON_CLEANUP_NAME = "Sysmon - Clear C:\\Sysmon Folder - AOT"
LOW_DISK_SYSMON_CLEANUP_UID = "97ddcdd5-2b74-4a4b-9516-cc872af6a7b6"
TERMINAL_PHASES = frozenset({"complete", "escalated", "blocked", "approval_pending"})
RECOVERABLE_BLOCK_RETRY_SECONDS = 300
VULSCAN_APPROVAL_RECHECK_SECONDS = 24 * 60 * 60
VULSCAN_APPROVAL_ESCALATION_SECONDS = 10 * 24 * 60 * 60
VULSCAN_PATCH_WINDOW_RECHECK_SECONDS = 6 * 60 * 60
OFFLINE_AUGMENTATION_RECHECK_SECONDS = 10 * 60
OFFLINE_AUGMENTATION_WITNESS_COMMAND = "Get-NetIPConfiguration"


class OperationalAutonomyError(RuntimeError):
    pass


class DeviceAccessDeferred(OperationalAutonomyError):
    def __init__(self, *, work: "OperationalWork", reason: str) -> None:
        self.work = work
        super().__init__(reason)


class BackupIQManagedEndpointMissing(OperationalAutonomyError):
    def __init__(self, *, company_id: int, ci_id: int, hostname: str, provider_status: str) -> None:
        self.company_id = int(company_id)
        self.ci_id = int(ci_id)
        self.hostname = str(hostname)
        self.provider_status = str(provider_status)
        super().__init__(
            "BackupIQ provider asset is uniquely proven but the managed DRMM endpoint is absent; "
            f"company_id={self.company_id}; ci_id={self.ci_id}; hostname={self.hostname}; "
            f"provider_status={self.provider_status or 'unknown'}"
        )


@dataclass(frozen=True, slots=True)
class TicketScanSnapshot:
    cycle_id: str
    scanned_at: str
    pages_traversed: int
    provider_items: int
    duplicate_items: int
    evaluated: int
    eligible: int
    unsupported: int
    governance_blocked: int
    assigned_elsewhere: int
    active_slots: int
    selected: int
    waiting_device: int
    human_review: int


@dataclass(frozen=True, slots=True)
class OperationalWork:
    ticket_id: int
    ticket_number: str
    title: str
    playbook_id: str
    source_queue: str
    company_id: int
    configuration_item_id: int
    device_uid: str
    hostname: str
    phase: str
    job_uid: str | None = None
    component_uid: str | None = None
    repair_attempts: int = 0
    last_reason: str = ""
    source_version: str | None = None
    updated_at: str = ""


class SQLiteOperationalWorkStore:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS autonomy_operational_work (
        ticket_id INTEGER PRIMARY KEY,
        ticket_number TEXT NOT NULL,
        title TEXT NOT NULL,
        playbook_id TEXT NOT NULL DEFAULT 'datto_edr_av',
        source_queue TEXT NOT NULL,
        company_id INTEGER NOT NULL,
        configuration_item_id INTEGER NOT NULL,
        device_uid TEXT NOT NULL,
        hostname TEXT NOT NULL,
        phase TEXT NOT NULL,
        job_uid TEXT,
        component_uid TEXT,
        repair_attempts INTEGER NOT NULL DEFAULT 0,
        last_reason TEXT NOT NULL DEFAULT '',
        source_version TEXT,
        updated_at TEXT NOT NULL,
        last_waiting_recheck_at TEXT
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_worker_heartbeat (
        singleton_id INTEGER PRIMARY KEY CHECK(singleton_id=1),
        last_started_at TEXT,
        last_completed_at TEXT,
        state TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_scan_cycle (
        cycle_id TEXT PRIMARY KEY,
        scanned_at TEXT NOT NULL,
        pages_traversed INTEGER NOT NULL,
        provider_items INTEGER NOT NULL,
        duplicate_items INTEGER NOT NULL DEFAULT 0,
        evaluated INTEGER NOT NULL,
        eligible INTEGER NOT NULL,
        unsupported INTEGER NOT NULL,
        governance_blocked INTEGER NOT NULL,
        assigned_elsewhere INTEGER NOT NULL,
        active_slots INTEGER NOT NULL,
        selected INTEGER NOT NULL,
        waiting_device INTEGER NOT NULL,
        human_review INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS autonomy_unsupported_handoff_delivery (
        ticket_id INTEGER PRIMARY KEY,
        note_fingerprint TEXT NOT NULL,
        state TEXT NOT NULL,
        attempts INTEGER NOT NULL,
        next_due_at TEXT NOT NULL,
        last_error TEXT
    );

    CREATE TABLE IF NOT EXISTS autonomy_teams_notification_outbox (
        event_key TEXT PRIMARY KEY,
        ticket_id INTEGER NOT NULL,
        playbook_id TEXT NOT NULL,
        note_title TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        event_type TEXT NOT NULL,
        arguments_json TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_due_at TEXT NOT NULL,
        last_error TEXT,
        message_id TEXT,
        recorded_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_autonomy_teams_notification_due
       ON autonomy_teams_notification_outbox(state, next_due_at);

    CREATE TABLE IF NOT EXISTS autonomy_unsupported_note_delivery (
        ticket_id INTEGER PRIMARY KEY,
        fingerprint TEXT NOT NULL,
        attempts INTEGER NOT NULL,
        next_due_at TEXT NOT NULL,
        last_error TEXT
    );

    CREATE TABLE IF NOT EXISTS autonomy_unsupported_triage (
        ticket_id INTEGER PRIMARY KEY,
        ticket_number TEXT NOT NULL,
        source_version TEXT,
        category TEXT NOT NULL,
        state TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        next_step TEXT NOT NULL,
        attempts INTEGER NOT NULL,
        checked_at TEXT NOT NULL,
        next_due_at TEXT NOT NULL,
        last_error TEXT
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_classification (
        ticket_id INTEGER PRIMARY KEY,
        state TEXT NOT NULL,
        reason_code TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        selected_count INTEGER NOT NULL DEFAULT 0,
        source_version TEXT
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_note_state (
        ticket_id INTEGER NOT NULL,
        playbook_id TEXT NOT NULL,
        note_title TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        documented_at TEXT NOT NULL,
        PRIMARY KEY(ticket_id, playbook_id, note_title)
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_semantic_note_state (
        ticket_id INTEGER NOT NULL,
        playbook_id TEXT NOT NULL,
        playbook_version TEXT NOT NULL,
        target_identity TEXT NOT NULL,
        semantic_class TEXT NOT NULL,
        evidence_fingerprint TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT '',
        documented_at TEXT NOT NULL,
        PRIMARY KEY(
            ticket_id, playbook_id, playbook_version,
            target_identity, semantic_class, evidence_fingerprint
        )
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_augmentation_state (
        ticket_id INTEGER NOT NULL,
        augmentation_id TEXT NOT NULL,
        source_version TEXT,
        classification TEXT NOT NULL,
        evidence_fingerprint TEXT NOT NULL,
        checked_at TEXT NOT NULL,
        PRIMARY KEY(ticket_id, augmentation_id)
    );

    CREATE TABLE IF NOT EXISTS autonomy_ticket_activity (
        activity_id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id INTEGER NOT NULL,
        company_id INTEGER,
        ticket_number TEXT NOT NULL,
        title TEXT NOT NULL,
        playbook_id TEXT NOT NULL,
        source_queue TEXT NOT NULL,
        phase TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        occurred_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_autonomy_ticket_activity_occurred
        ON autonomy_ticket_activity(occurred_at, ticket_id);
    CREATE INDEX IF NOT EXISTS idx_autonomy_ticket_activity_ticket
        ON autonomy_ticket_activity(ticket_id, occurred_at);
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            str(self.path), timeout=10.0, isolation_level=None
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.executescript(self._SCHEMA)
        self._migrate_ticket_worker_heartbeat()
        columns = {
            str(row["name"])
            for row in self._connection.execute(
                "PRAGMA table_info(autonomy_operational_work)"
            ).fetchall()
        }
        if "playbook_id" not in columns:
            self._connection.execute(
                "ALTER TABLE autonomy_operational_work "
                "ADD COLUMN playbook_id TEXT NOT NULL DEFAULT 'datto_edr_av'"
            )
        if "source_version" not in columns:
            self._connection.execute(
                "ALTER TABLE autonomy_operational_work ADD COLUMN source_version TEXT"
            )
        if "last_waiting_recheck_at" not in columns:
            self._connection.execute(
                "ALTER TABLE autonomy_operational_work ADD COLUMN last_waiting_recheck_at TEXT"
            )
        scan_columns = {
            str(row["name"])
            for row in self._connection.execute(
                "PRAGMA table_info(autonomy_ticket_scan_cycle)"
            ).fetchall()
        }
        if "duplicate_items" not in scan_columns:
            self._connection.execute(
                "ALTER TABLE autonomy_ticket_scan_cycle "
                "ADD COLUMN duplicate_items INTEGER NOT NULL DEFAULT 0"
            )
        # Bind new activity records to their actual client at capture time.
        # Never attribute an old unscoped activity row to today's ticket
        # company: a provider ticket may have changed company historically.
        with self._connection:
            self._connection.execute("BEGIN IMMEDIATE")
            activity_columns = {
                str(row["name"]) for row in self._connection.execute(
                    "PRAGMA table_info(autonomy_ticket_activity)")
            }
            if "company_id" not in activity_columns:
                self._connection.execute(
                    "ALTER TABLE autonomy_ticket_activity ADD COLUMN company_id INTEGER")
        # Preserve the latest known timestamp for pre-ledger work so historical
        # reporting has a bounded migration baseline without inventing events.
        self._connection.execute(
            """
            INSERT INTO autonomy_ticket_activity(
                ticket_id,company_id,ticket_number,title,playbook_id,source_queue,phase,reason,occurred_at
            )
            SELECT
                work.ticket_id,work.company_id,work.ticket_number,work.title,work.playbook_id,
                work.source_queue,work.phase,work.last_reason,work.updated_at
            FROM autonomy_operational_work AS work
            WHERE work.updated_at <> ''
              AND NOT EXISTS (
                  SELECT 1 FROM autonomy_ticket_activity AS activity
                  WHERE activity.ticket_id = work.ticket_id
                    AND activity.occurred_at = work.updated_at
                    AND activity.phase = work.phase
              )
            """
        )
        os.chmod(self.path, 0o600)

    def get(self, ticket_id: int) -> OperationalWork | None:
        row = self._connection.execute(
            "SELECT * FROM autonomy_operational_work WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        return None if row is None else self._row(row)

    def list_open(self) -> tuple[OperationalWork, ...]:
        rows = self._connection.execute(
            "SELECT * FROM autonomy_operational_work "
            "WHERE phase NOT IN ("
            "'complete','escalated','blocked','approval_pending',"
            "'waiting_patch_approval','waiting_patch_window',"
            "'waiting_client_notification_authority'"
            ") "
            "AND phase NOT LIKE 'waiting_device_access:%' "
            "AND phase NOT LIKE 'waiting_recheck:%' "
            "AND phase NOT LIKE 'waiting_client_information:%' "
            "ORDER BY updated_at,ticket_id"
        ).fetchall()
        return tuple(self._row(row) for row in rows)

    def list_prior_low_disk_incidents(self, work: OperationalWork) -> tuple[OperationalWork, ...]:
        """Select an earlier, exact-scope unresolved primary; preserve ongoing work."""
        rows = self._connection.execute(
            "SELECT work.*, (SELECT MIN(occurred_at) FROM autonomy_ticket_activity "
            "WHERE ticket_id=work.ticket_id) AS first_event "
            "FROM autonomy_operational_work AS work WHERE playbook_id=? "
            "AND company_id=? AND configuration_item_id=? AND device_uid=? "
            "AND phase!='complete' AND last_reason NOT LIKE 'low_disk_repeat_of=%' "
            "ORDER BY CASE WHEN repair_attempts>0 OR job_uid IS NOT NULL THEN 0 ELSE 1 END, "
            "COALESCE(first_event,updated_at),ticket_id LIMIT 51",
            (LOW_DISK_SCOPE.playbook_id, work.company_id, work.configuration_item_id, work.device_uid),
        ).fetchall()
        if len(rows) > 50:
            raise OperationalAutonomyError("Prior low-disk incident inventory is incomplete")
        target, _ = disk_trigger(work.title)
        prior = []
        for row in rows:
            if row["ticket_id"] == work.ticket_id:
                return tuple(prior)
            if target is not None and disk_trigger(str(row["title"]))[0] == target:
                prior.append(self._row(row))
        raise OperationalAutonomyError("Current low-disk incident is not durably recorded")

    def list_notification_blocked(
        self, *, limit: int = 8, excluded_ticket_ids: frozenset[int] = frozenset(),
    ) -> tuple[OperationalWork, ...]:
        # Reconcile verified Autotask completions stranded by prior Teams
        # failures or waiting for a verification that PSA already completed.
        # No endpoint or PSA mutations are permitted in this recovery.
        excluded = tuple(sorted(excluded_ticket_ids))
        exclusion = (" AND ticket_id NOT IN (" + ",".join("?" for _ in excluded) + ")"
                     if excluded else "")
        rows = self._connection.execute(
            "SELECT * FROM autonomy_operational_work WHERE "
            "((phase='blocked' AND last_reason LIKE "
            "'%autonomous completion Teams notification failed%') "
            "OR phase LIKE 'waiting_recheck:%') "
            "AND (last_waiting_recheck_at IS NULL OR last_waiting_recheck_at<=?) "
            + exclusion + " ORDER BY MAX(COALESCE(last_waiting_recheck_at,updated_at),updated_at),ticket_id LIMIT ?",
            ((datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat(),
             *excluded, min(8, max(1, int(limit)))),
        ).fetchall()
        return tuple(self._row(row) for row in rows)

    def queue_teams_notification(
        self, *, ticket_id: int, playbook_id: str, note_title: str,
        fingerprint: str, event_type: str, arguments: Mapping[str, Any],
        now: datetime,
    ) -> str:
        event_key = hashlib.sha256(
            f"{ticket_id}|{playbook_id}|{note_title}|{fingerprint}".encode("utf-8")
        ).hexdigest()
        if event_type not in {"work_started", "work_completed", "patch_completed", "work_blocked"}:
            raise ValueError("unsupported owner notification event")
        serialized = json.dumps(dict(arguments), sort_keys=True)
        if len(serialized) > 2400:
            raise ValueError("owner notification exceeds bounded payload")
        with self._connection:
            self._connection.execute(
                "INSERT OR IGNORE INTO autonomy_teams_notification_outbox("
                "event_key,ticket_id,playbook_id,note_title,fingerprint,"
                "event_type,arguments_json,state,next_due_at,recorded_at)"
                " VALUES (?,?,?,?,?,?,?,'pending',?,?)",
                (event_key, int(ticket_id), playbook_id, note_title, fingerprint,
                 event_type, serialized, now.isoformat(), now.isoformat()),
            )
        return event_key

    def due_teams_notifications(
        self, *, now: datetime, limit: int = 4,
        excluded_ticket_ids: frozenset[int] = frozenset(),
    ) -> tuple[Mapping[str, Any], ...]:
        excluded = tuple(sorted(excluded_ticket_ids))
        exclusion = ("AND ticket_id NOT IN (" + ",".join("?" for _ in excluded) + ") "
                     if excluded else "")
        rows = self._connection.execute(
            "SELECT * FROM autonomy_teams_notification_outbox "
            "WHERE state='pending' AND next_due_at<=? " + exclusion +
            "ORDER BY CASE WHEN event_type IN (\'work_started\',\'work_completed\',\'patch_completed\') THEN 0 ELSE 1 END, "
            "next_due_at,recorded_at LIMIT ?",
            (now.isoformat(), *excluded, min(4, max(1, int(limit)))),
        ).fetchall()
        return tuple(dict(r) for r in rows)

    def record_teams_notification_result(
        self, *, event_key: str, state: str, attempts: int,
        next_due_at: datetime, last_error: str | None,
        message_id: str | None = None,
    ) -> None:
        if state not in {"pending", "delivered", "unverified", "expired"}:
            raise ValueError("invalid notification delivery state")
        with self._connection:
            self._connection.execute(
                "UPDATE autonomy_teams_notification_outbox SET "
                "state=?,attempts=?,next_due_at=?,last_error=?,message_id=? "
                "WHERE event_key=?",
                (state,int(attempts),next_due_at.isoformat(),
                 last_error,message_id,event_key),
            )

    def list_waiting_device_access(self) -> tuple[OperationalWork, ...]:
        rows = self._connection.execute(
            "SELECT * FROM autonomy_operational_work "
            "WHERE phase LIKE 'waiting_device_access:%' "
            "ORDER BY MAX(COALESCE(last_waiting_recheck_at, updated_at), updated_at),ticket_id"
        ).fetchall()
        return tuple(self._row(row) for row in rows)

    def mark_waiting_rechecked(self, work: OperationalWork) -> None:
        """Record a recheck attempt without creating a state-change event."""
        with self._connection:
            self._connection.execute(
                "UPDATE autonomy_operational_work SET last_waiting_recheck_at=? "
                "WHERE ticket_id=? AND phase=? AND updated_at=?",
                (datetime.now(timezone.utc).isoformat(), work.ticket_id,
                 work.phase, work.updated_at),
            )

    def put(self, work: OperationalWork) -> None:
        value = work.updated_at or datetime.now(timezone.utc).isoformat()
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_operational_work(
                    ticket_id,ticket_number,title,playbook_id,source_queue,company_id,
                    configuration_item_id,device_uid,hostname,phase,job_uid,
                    component_uid,repair_attempts,last_reason,source_version,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    ticket_number=excluded.ticket_number,
                    title=excluded.title,
                    playbook_id=excluded.playbook_id,
                    source_queue=excluded.source_queue,
                    company_id=excluded.company_id,
                    configuration_item_id=excluded.configuration_item_id,
                    device_uid=excluded.device_uid,
                    hostname=excluded.hostname,
                    phase=excluded.phase,
                    job_uid=excluded.job_uid,
                    component_uid=excluded.component_uid,
                    repair_attempts=excluded.repair_attempts,
                    last_reason=excluded.last_reason,
                    source_version=excluded.source_version,
                    last_waiting_recheck_at=CASE
                        WHEN autonomy_operational_work.phase=excluded.phase
                        THEN autonomy_operational_work.last_waiting_recheck_at
                        ELSE NULL END,
                    updated_at=excluded.updated_at
                """,
                (
                    work.ticket_id,
                    work.ticket_number,
                    work.title,
                    work.playbook_id,
                    work.source_queue,
                    work.company_id,
                    work.configuration_item_id,
                    work.device_uid,
                    work.hostname,
                    work.phase,
                    work.job_uid,
                    work.component_uid,
                    work.repair_attempts,
                    work.last_reason,
                    work.source_version,
                    value,
                ),
            )
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_activity(
                    ticket_id,company_id,ticket_number,title,playbook_id,source_queue,phase,reason,occurred_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    work.ticket_id,
                    work.company_id,
                    work.ticket_number,
                    work.title,
                    work.playbook_id,
                    work.source_queue,
                    work.phase,
                    work.last_reason,
                    value,
                ),
            )

    def delete(self, ticket_id: int) -> None:
        # Deliberately retain autonomy_ticket_note_state. A terminal work row may
        # be reconsidered after provider/ticket evidence changes, but unchanged
        # documentation must not be emitted again merely because the work row
        # was reopened.
        with self._connection:
            self._connection.execute(
                "DELETE FROM autonomy_operational_work WHERE ticket_id=?",
                (int(ticket_id),),
            )

    def _migrate_ticket_worker_heartbeat(self) -> None:
        """Upgrade the pre-supervisor heartbeat without losing old evidence.

        Older databases have (singleton_id, heartbeat_at, phase, cycle_id).
        CREATE TABLE IF NOT EXISTS does not change that layout, and new worker
        writes then fail indefinitely. Rename that table once, preserving its
        entire row, and create the new scan-specific heartbeat shape. Do not
        pretend an old reconciliation heartbeat is a completed ticket scan.
        """
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(autonomy_ticket_worker_heartbeat)"
                ).fetchall()
            }
            expected = {
                "singleton_id", "last_started_at", "last_completed_at", "state"
            }
            legacy = {"singleton_id", "heartbeat_at", "phase", "cycle_id"}
            if columns == expected:
                connection.execute("COMMIT")
                return
            if columns != legacy:
                raise OperationalAutonomyError(
                    "ticket worker heartbeat schema is unrecognized; "
                    "migration requires technician review"
                )
            archived = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='autonomy_ticket_worker_heartbeat_legacy_v1'"
            ).fetchone()
            if archived is not None:
                raise OperationalAutonomyError(
                    "legacy ticket heartbeat archive exists; refusing overwrite"
                )
            connection.execute(
                "ALTER TABLE autonomy_ticket_worker_heartbeat "
                "RENAME TO autonomy_ticket_worker_heartbeat_legacy_v1"
            )
            connection.execute(
                "CREATE TABLE autonomy_ticket_worker_heartbeat ("
                "singleton_id INTEGER PRIMARY KEY CHECK(singleton_id=1),"
                "last_started_at TEXT,"
                "last_completed_at TEXT,"
                "state TEXT NOT NULL)"
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def mark_scan_started(self, *, started_at: str) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_worker_heartbeat(
                    singleton_id,last_started_at,last_completed_at,state
                ) VALUES (1,?,NULL,'running')
                ON CONFLICT(singleton_id) DO UPDATE SET
                    last_started_at=excluded.last_started_at,
                    state='running'
                """,
                (started_at,),
            )

    def mark_scan_failed(self, *, finished_at: str) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_worker_heartbeat(
                    singleton_id,last_started_at,last_completed_at,state
                ) VALUES (1,?,?, 'failed')
                ON CONFLICT(singleton_id) DO UPDATE SET
                    last_completed_at=excluded.last_completed_at,
                    state='failed'
                """,
                (finished_at, finished_at),
            )

    def record_scan(self, snapshot: TicketScanSnapshot) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT OR REPLACE INTO autonomy_ticket_scan_cycle(
                    cycle_id,scanned_at,pages_traversed,provider_items,duplicate_items,
                    evaluated,eligible,unsupported,governance_blocked,assigned_elsewhere,
                    active_slots,selected,waiting_device,human_review
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    snapshot.cycle_id, snapshot.scanned_at, snapshot.pages_traversed,
                    snapshot.provider_items, snapshot.duplicate_items, snapshot.evaluated,
                    snapshot.eligible, snapshot.unsupported, snapshot.governance_blocked,
                    snapshot.assigned_elsewhere, snapshot.active_slots,
                    snapshot.selected, snapshot.waiting_device, snapshot.human_review,
                ),
            )
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_worker_heartbeat(
                    singleton_id,last_started_at,last_completed_at,state
                ) VALUES (1,?,?, 'completed')
                ON CONFLICT(singleton_id) DO UPDATE SET
                    last_completed_at=excluded.last_completed_at,
                    state='completed'
                """,
                (snapshot.scanned_at, snapshot.scanned_at),
            )
            self._connection.execute(
                """
                DELETE FROM autonomy_ticket_scan_cycle
                WHERE cycle_id NOT IN (
                    SELECT cycle_id FROM autonomy_ticket_scan_cycle
                    ORDER BY scanned_at DESC LIMIT 500
                )
                """
            )

    def latest_scan(self) -> TicketScanSnapshot | None:
        row = self._connection.execute(
            "SELECT * FROM autonomy_ticket_scan_cycle ORDER BY scanned_at DESC LIMIT 1"
        ).fetchone()
        return None if row is None else TicketScanSnapshot(**dict(row))

    def record_classifications(
        self,
        rows: Sequence[tuple[int, str, str, str | None, bool]],
        *,
        observed_at: str,
    ) -> None:
        current_ids = [int(row[0]) for row in rows]
        with self._connection:
            if current_ids:
                placeholders = ",".join("?" for _ in current_ids)
                self._connection.execute(
                    f"DELETE FROM autonomy_ticket_classification "
                    f"WHERE ticket_id NOT IN ({placeholders})",
                    current_ids,
                )
            else:
                self._connection.execute("DELETE FROM autonomy_ticket_classification")
            for ticket_id, state, reason_code, source_version, selected in rows:
                self._connection.execute(
                    """
                    INSERT INTO autonomy_ticket_classification(
                        ticket_id,state,reason_code,first_seen,last_seen,
                        selected_count,source_version
                    ) VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(ticket_id) DO UPDATE SET
                        state=excluded.state,
                        reason_code=excluded.reason_code,
                        last_seen=excluded.last_seen,
                        selected_count=autonomy_ticket_classification.selected_count
                            + CASE WHEN excluded.selected_count > 0 THEN 1 ELSE 0 END,
                        source_version=excluded.source_version
                    """,
                    (
                        int(ticket_id), state, reason_code, observed_at, observed_at,
                        1 if selected else 0, source_version,
                    ),
                )

    def classification_state(self, ticket_id: int) -> str | None:
        row = self._connection.execute(
            "SELECT state FROM autonomy_ticket_classification WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        return None if row is None else str(row["state"])

    def classification_disposition(self, ticket_id: int) -> tuple[str, str] | None:
        row = self._connection.execute(
            "SELECT state,reason_code FROM autonomy_ticket_classification WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        return None if row is None else (str(row["state"]), str(row["reason_code"]))

    def ticket_activity(self, ticket_id: int) -> tuple[Mapping[str, Any], ...]:
        rows = self._connection.execute(
            "SELECT activity_id,phase,reason,occurred_at "
            "FROM autonomy_ticket_activity WHERE ticket_id=? "
            "ORDER BY activity_id",
            (int(ticket_id),),
        ).fetchall()
        return tuple(dict(row) for row in rows)

    def activity_projection_source(self, ticket_id: int, *, company_id: int,
                                   maximum: int = 10000) -> tuple[Mapping[str, Any], ...]:
        """Same-ticket history with explicit, never inferred, company provenance.

        Old unscoped rows may only form a historical prefix. The projection
        consumer must independently prove that this entire prefix already
        exists in the same ticket's Jason-owned internal notes before writing
        any new activity. Known foreign rows or interleaved unknowns deny.
        """
        if (type(ticket_id) is not int or ticket_id < 1
                or type(company_id) is not int or company_id < 0
                or type(maximum) is not int or not 1 <= maximum <= 10000):
            raise OperationalAutonomyError("ACTIVITY_EXACT_SOURCE_SCOPE_REQUIRED")
        rows = self._connection.execute(
            "SELECT activity_id,company_id,phase,reason,occurred_at "
            "FROM autonomy_ticket_activity WHERE ticket_id=? ORDER BY activity_id LIMIT ?",
            (ticket_id, maximum + 1),
        ).fetchall()
        if len(rows) > maximum:
            raise OperationalAutonomyError("ACTIVITY_SOURCE_LIMIT")
        seen_scoped = False
        for row in rows:
            if row["company_id"] is None:
                if seen_scoped:
                    raise OperationalAutonomyError("ACTIVITY_HISTORICAL_CLIENT_SCOPE_UNVERIFIED")
            elif row["company_id"] != company_id:
                raise OperationalAutonomyError("ACTIVITY_HISTORICAL_CLIENT_SCOPE_UNVERIFIED")
            else:
                seen_scoped = True
        return tuple(dict(row) for row in rows)

    def last_note_fingerprint(
        self, ticket_id: int, playbook_id: str, note_title: str
    ) -> str | None:
        row = self._connection.execute(
            "SELECT fingerprint FROM autonomy_ticket_note_state "
            "WHERE ticket_id=? AND playbook_id=? AND note_title=?",
            (int(ticket_id), str(playbook_id), str(note_title)),
        ).fetchone()
        return None if row is None else str(row["fingerprint"])

    def claim_client_notification_send(
        self, ticket_id: int, playbook_id: str, note_key: str,
        baseline_key: str, fingerprint: str, baseline_id: int,
    ) -> bool:
        """Atomically record a non-idempotent provider dispatch intent.

        Once this intent exists, even an unknown/crashed provider outcome must
        never cause a blind resend. Baseline and intent commit together.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._connection:
            result = self._connection.execute(
                "INSERT OR IGNORE INTO autonomy_ticket_note_state("
                "ticket_id,playbook_id,note_title,fingerprint,documented_at)"
                "VALUES(?,?,?,?,?)",
                (int(ticket_id), str(playbook_id), str(note_key),
                 f"dispatch-pending:{fingerprint}", now),
            )
            if result.rowcount != 1:
                return False
            self._connection.execute(
                "INSERT INTO autonomy_ticket_note_state("
                "ticket_id,playbook_id,note_title,fingerprint,documented_at)"
                "VALUES(?,?,?,?,?) "
                "ON CONFLICT(ticket_id,playbook_id,note_title) DO UPDATE SET "
                "fingerprint=excluded.fingerprint,documented_at=excluded.documented_at",
                (int(ticket_id), str(playbook_id), str(baseline_key),
                 str(int(baseline_id)), now),
            )
            return True

    def remember_note_fingerprint(
        self,
        ticket_id: int,
        playbook_id: str,
        note_title: str,
        fingerprint: str,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_note_state(
                    ticket_id,playbook_id,note_title,fingerprint,documented_at
                ) VALUES (?,?,?,?,?)
                ON CONFLICT(ticket_id,playbook_id,note_title) DO UPDATE SET
                    fingerprint=excluded.fingerprint,
                    documented_at=excluded.documented_at
                """,
                (
                    int(ticket_id),
                    str(playbook_id),
                    str(note_title),
                    str(fingerprint),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def semantic_note_documented(
        self,
        *,
        ticket_id: int,
        playbook_id: str,
        playbook_version: str,
        target_identity: str,
        semantic_class: str,
        evidence_fingerprint: str,
    ) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM autonomy_ticket_semantic_note_state "
            "WHERE ticket_id=? AND playbook_id=? AND playbook_version=? "
            "AND target_identity=? AND semantic_class=? AND evidence_fingerprint=?",
            (
                int(ticket_id),
                str(playbook_id),
                str(playbook_version),
                str(target_identity),
                str(semantic_class),
                str(evidence_fingerprint),
            ),
        ).fetchone()
        return row is not None

    def remember_semantic_note(
        self,
        *,
        ticket_id: int,
        playbook_id: str,
        playbook_version: str,
        target_identity: str,
        semantic_class: str,
        evidence_fingerprint: str,
        origin: str,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT OR REPLACE INTO autonomy_ticket_semantic_note_state(
                    ticket_id,playbook_id,playbook_version,target_identity,
                    semantic_class,evidence_fingerprint,origin,documented_at
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    int(ticket_id),
                    str(playbook_id),
                    str(playbook_version),
                    str(target_identity),
                    str(semantic_class),
                    str(evidence_fingerprint),
                    str(origin),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def augmentation_state(
        self,
        ticket_id: int,
        augmentation_id: str,
    ) -> Mapping[str, Any] | None:
        row = self._connection.execute(
            "SELECT source_version,classification,evidence_fingerprint,checked_at "
            "FROM autonomy_ticket_augmentation_state "
            "WHERE ticket_id=? AND augmentation_id=?",
            (int(ticket_id), str(augmentation_id)),
        ).fetchone()
        return None if row is None else dict(row)

    def remember_augmentation_state(
        self,
        *,
        ticket_id: int,
        augmentation_id: str,
        source_version: str | None,
        classification: str,
        evidence_fingerprint: str,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_ticket_augmentation_state(
                    ticket_id,augmentation_id,source_version,classification,
                    evidence_fingerprint,checked_at
                ) VALUES (?,?,?,?,?,?)
                ON CONFLICT(ticket_id,augmentation_id) DO UPDATE SET
                    source_version=excluded.source_version,
                    classification=excluded.classification,
                    evidence_fingerprint=excluded.evidence_fingerprint,
                    checked_at=excluded.checked_at
                """,
                (
                    int(ticket_id),
                    str(augmentation_id),
                    str(source_version or "") or None,
                    str(classification),
                    str(evidence_fingerprint),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def unsupported_handoff_delivery(self, ticket_id: int) -> Mapping[str, Any] | None:
        row = self._connection.execute(
            "SELECT ticket_id,note_fingerprint,state,attempts,next_due_at,last_error "
            "FROM autonomy_unsupported_handoff_delivery WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        return dict(row) if row else None

    def record_unsupported_handoff_delivery(
        self, *, ticket_id: int, note_fingerprint: str, state: str,
        attempts: int, next_due_at: str, last_error: str | None,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_unsupported_handoff_delivery (
                    ticket_id,note_fingerprint,state,attempts,next_due_at,last_error
                ) VALUES (?,?,?,?,?,?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    note_fingerprint=excluded.note_fingerprint,
                    state=excluded.state,
                    attempts=excluded.attempts,
                    next_due_at=excluded.next_due_at,
                    last_error=excluded.last_error
                """,
                (ticket_id,note_fingerprint,state,attempts,next_due_at,last_error),
            )

    def unsupported_note_delivery(self, ticket_id: int) -> Mapping[str, Any] | None:
        row = self._connection.execute(
            "SELECT ticket_id,fingerprint,attempts,next_due_at,last_error "
            "FROM autonomy_unsupported_note_delivery WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        return dict(row) if row else None

    def record_unsupported_note_delivery(
        self, *, ticket_id: int, fingerprint: str,
        attempts: int, next_due_at: str, last_error: str | None,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_unsupported_note_delivery(
                    ticket_id,fingerprint,attempts,next_due_at,last_error
                ) VALUES (?,?,?,?,?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    fingerprint=excluded.fingerprint,
                    attempts=excluded.attempts,
                    next_due_at=excluded.next_due_at,
                    last_error=excluded.last_error
                """,
                (int(ticket_id),fingerprint,int(attempts),next_due_at,last_error),
            )

    def unsupported_triage(self, ticket_id: int) -> Mapping[str, Any] | None:
        row = self._connection.execute(
            "SELECT * FROM autonomy_unsupported_triage WHERE ticket_id=?",
            (int(ticket_id),),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["evidence"] = json.loads(result.pop("evidence_json"))
        return result

    def record_unsupported_triage(
        self, *, ticket_id: int, ticket_number: str, source_version: str | None,
        category: str, state: str, evidence: Mapping[str, Any], next_step: str,
        attempts: int, checked_at: str, next_due_at: str, last_error: str | None = None,
    ) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO autonomy_unsupported_triage(
                    ticket_id,ticket_number,source_version,category,state,
                    evidence_json,next_step,attempts,checked_at,next_due_at,last_error
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    ticket_number=excluded.ticket_number,
                    source_version=excluded.source_version,
                    category=excluded.category,
                    state=excluded.state,
                    evidence_json=excluded.evidence_json,
                    next_step=excluded.next_step,
                    attempts=excluded.attempts,
                    checked_at=excluded.checked_at,
                    next_due_at=excluded.next_due_at,
                    last_error=excluded.last_error
                """,
                (int(ticket_id), str(ticket_number), source_version, str(category),
                 str(state), json.dumps(dict(evidence), sort_keys=True),
                 str(next_step), int(attempts), str(checked_at),
                 str(next_due_at), last_error),
            )

    def close(self) -> None:
        self._connection.close()

    @staticmethod
    def _row(row: sqlite3.Row) -> OperationalWork:
        return OperationalWork(
            ticket_id=int(row["ticket_id"]),
            ticket_number=str(row["ticket_number"]),
            title=str(row["title"]),
            playbook_id=str(row["playbook_id"]),
            source_queue=str(row["source_queue"]),
            company_id=int(row["company_id"]),
            configuration_item_id=int(row["configuration_item_id"]),
            device_uid=str(row["device_uid"]),
            hostname=str(row["hostname"]),
            phase=str(row["phase"]),
            job_uid=row["job_uid"],
            component_uid=row["component_uid"],
            repair_attempts=int(row["repair_attempts"]),
            last_reason=str(row["last_reason"]),
            source_version=row["source_version"],
            updated_at=str(row["updated_at"]),
        )


class GovernedAutonomyActionPort:
    def __init__(
        self,
        *,
        request_factory: AutonomousRequestFactory,
        orchestrator,
        promotion_store: SQLitePlaybookAutonomyApprovalStore,
        client_id: str | None = None,
    ) -> None:
        # Existing organization-wide legacy composition is unchanged. The
        # isolated JSON composition must explicitly bind a verified client.
        if client_id is not None and (
            not isinstance(client_id, str) or not client_id.strip()
            or client_id != client_id.strip()
        ):
            raise ValueError("AUTONOMY_ACTION_CLIENT_SCOPE_INVALID")
        self.client_id = client_id
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.promotion_store = promotion_store

    def _standing_policy(
        self, scope: PlaybookScope, capability: str
    ) -> StandingPolicyAuthorization:
        promotion = self.promotion_store.find_scope_approved(
            playbook_id=scope.playbook_id,
            playbook_version=scope.playbook_version,
            policy_id=scope.policy_id,
            required_capabilities=scope.required_action_capabilities,
        )
        if promotion is None or capability not in promotion.allowed_capabilities:
            raise OperationalAutonomyError(
                f"{scope.playbook_id} lacks exact durable owner promotion"
            )
        return StandingPolicyAuthorization(
            playbook_id=scope.playbook_id,
            playbook_version=scope.playbook_version,
            policy_id=scope.policy_id,
            promotion_approval_id=promotion.approval_id,
        )

    @staticmethod
    def _ticket_record_from_output(
        value: Any,
        *,
        ticket_id: int,
    ) -> Mapping[str, Any] | None:
        if isinstance(value, Mapping):
            record = value.get("record")
            if isinstance(record, Mapping):
                observed_id = record.get("id")
                if observed_id is None or str(observed_id) == str(ticket_id):
                    return record
            for key in ("items", "tickets"):
                items = value.get(key)
                if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                    for item in items:
                        if isinstance(item, Mapping) and str(item.get("id") or "") == str(ticket_id):
                            return item
            for key in ("data", "provider_data", "evidence", "output"):
                nested = value.get(key)
                found = GovernedAutonomyActionPort._ticket_record_from_output(
                    nested,
                    ticket_id=ticket_id,
                )
                if found is not None:
                    return found
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            for item in value:
                found = GovernedAutonomyActionPort._ticket_record_from_output(
                    item,
                    ticket_id=ticket_id,
                )
                if found is not None:
                    return found
        return None

    def _reconcile_consumed_ticket_update(
        self,
        request,
    ) -> Mapping[str, Any] | None:
        approval_id = str(getattr(request, "approval_id", None) or "").strip()
        if not approval_id:
            return None
        ledger = self.request_factory.execution_ledger
        evidence = ledger.evidence(approval_id)
        if not isinstance(evidence, Mapping) or str(evidence.get("state") or "") != "consumed":
            return None
        try:
            plan = json.loads(str(evidence.get("execution_plan_json") or "{}"))
        except Exception:
            return None
        if not isinstance(plan, Mapping):
            return None
        if str(plan.get("canonical_capability") or "") != "service.ticket.update":
            return None
        expected = plan.get("normalized_payload")
        if not isinstance(expected, Mapping):
            return None
        try:
            ticket_id = int(expected.get("id"))
        except (TypeError, ValueError):
            return None
        verified_fields = sorted(str(key) for key in expected if str(key) != "id")
        if not verified_fields:
            return None

        read_request = self.request_factory.build_observe(
            capability_name="service.ticket.read",
            arguments={"ticket_id": ticket_id},
            client_id=getattr(request, "client_id", None),
            correlation_id=f"{request.correlation_id}-reconcile",
            policy_id="autonomous-indeterminate-mutation-reconciliation-v1",
        )
        if self.client_id is not None and (
            getattr(read_request, "client_id", None) != self.client_id
        ):
            return None
        read_result = self.orchestrator.execute(read_request)
        if getattr(getattr(read_result, "status", None), "value", "") != "succeeded":
            return None
        observed = self._ticket_record_from_output(
            getattr(read_result, "output", None),
            ticket_id=ticket_id,
        )
        if observed is None:
            return None
        if self.client_id is not None and (
            getattr(request, "client_id", None) != self.client_id
            or str(observed.get("companyID")) != self.client_id
        ):
            return None
        for key in verified_fields:
            expected_value = expected.get(key)
            observed_value = observed.get(key)
            if expected_value is None:
                if observed_value is not None:
                    return None
                continue
            if str(observed_value).strip().casefold() != str(expected_value).strip().casefold():
                return None

        output = {
            "data": {
                "jasonVerification": {
                    "readbackVerified": True,
                    "ticketId": ticket_id,
                    "verifiedFields": verified_fields,
                    "recoveryDisposition": "confirmed_completed",
                    "recoveredApprovalId": approval_id,
                }
            }
        }
        ledger.reconcile_consumed_success(
            request,
            output=output,
            reason_code="indeterminate_provider_readback_confirmed",
        )
        return output

    def execute(
        self,
        scope: PlaybookScope,
        capability: str,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        request = self.request_factory.build(
            capability_name=capability,
            arguments=dict(arguments),
            client_id=self.client_id,
            standing_policy=self._standing_policy(scope, capability),
        )
        if self.client_id is not None and (
            getattr(request, "client_id", None) != self.client_id
        ):
            raise OperationalAutonomyError("AUTONOMY_ACTION_REQUEST_CLIENT_SCOPE_CHANGED")
        result = self.orchestrator.execute(request)
        status = getattr(getattr(result, "status", None), "value", "")
        if status != "succeeded":
            error_code = str(getattr(result, "error_code", None) or "")
            if (
                capability == "service.ticket.update"
                and error_code == "APPROVAL_CONSUMPTION_REJECTED"
            ):
                reconciled = self._reconcile_consumed_ticket_update(request)
                if reconciled is not None:
                    return reconciled
            raise OperationalAutonomyError(
                "governed autonomous action failed: "
                + str(error_code or getattr(result, "reason_codes", ()))
            )
        output = getattr(result, "output", None)
        return dict(output) if isinstance(output, Mapping) else {}


class OperationalAutonomyMaintenance:
    """Bounded production ticket worker.

    The runtime's HTTP server invokes tick frequently on its owning thread.  This
    object performs work only when its cadence is due, so it never spawns a
    competing SQLite thread or a second unmanaged scheduler.
    """

    def __init__(
        self,
        *,
        queue_source: AutotaskQueueSource,
        reads,
        actions: GovernedAutonomyActionPort,
        store: SQLiteOperationalWorkStore,
        promotion_store: SQLitePlaybookAutonomyApprovalStore,
        max_active_work_items: int = 2,
        max_admission_attempts_per_scan: int = 4,
        max_candidate_evaluations_per_scan: int = 40,
        max_unsupported_triage_per_scan: int = 4,
        triage_note_pilot_ticket_ids: Iterable[int] = (),
        interval_seconds: int = 60,
        monotonic: Callable[[], float] = time.monotonic,
        audit=None,
        completion_notifier=None,
        ticket_splitter=None,
        client_questions=None,
        contact_reads=None,
        vulscan_notification_reads=None,
        legacy_ticket_holds=None,
        registered_activity=None,
        registered_vulscan_split=None,
        registered_ticket_dispatcher=None,
    ) -> None:
        if not 1 <= int(max_active_work_items) <= 20:
            raise ValueError("max_active_work_items must be between 1 and 20")
        if not 1 <= int(max_admission_attempts_per_scan) <= 20:
            raise ValueError("max_admission_attempts_per_scan must be between 1 and 20")
        if not 1 <= int(max_candidate_evaluations_per_scan) <= 200:
            raise ValueError("max_candidate_evaluations_per_scan must be between 1 and 200")
        if not 1 <= int(max_unsupported_triage_per_scan) <= 20:
            raise ValueError("max_unsupported_triage_per_scan must be between 1 and 20")
        if int(interval_seconds) < 30:
            raise ValueError("operational autonomy interval must be at least 30 seconds")
        self.queue_source = queue_source
        self.reads = reads
        self.actions = actions
        self.store = store
        self.promotion_store = promotion_store
        self.max_active_work_items = int(max_active_work_items)
        self.max_admission_attempts_per_scan = int(max_admission_attempts_per_scan)
        self.max_candidate_evaluations_per_scan = int(max_candidate_evaluations_per_scan)
        self.max_unsupported_triage_per_scan = int(max_unsupported_triage_per_scan)
        pilot_ids = tuple(int(value) for value in triage_note_pilot_ticket_ids)
        if len(pilot_ids) > 5 or any(value <= 0 for value in pilot_ids):
            raise ValueError("triage note pilot must contain at most five positive ticket IDs")
        if len(pilot_ids) != len(set(pilot_ids)):
            raise ValueError("triage note pilot ticket IDs must be unique")
        self.triage_note_pilot_ticket_ids = frozenset(pilot_ids)
        self.interval_seconds = int(interval_seconds)
        self.monotonic = monotonic
        self.audit = audit
        self.completion_notifier = completion_notifier
        self.ticket_splitter = ticket_splitter
        self.client_questions = client_questions
        self.contact_reads = contact_reads
        self.vulscan_notification_reads = vulscan_notification_reads
        self.legacy_ticket_holds = legacy_ticket_holds
        self.registered_activity = registered_activity
        self.registered_vulscan_split = registered_vulscan_split
        self.registered_ticket_dispatcher = registered_ticket_dispatcher
        self._next_due = 0.0
        self._resource_automation_cache: dict[int, bool] = {}
        self._ticket_status_cache: dict[int, str] = {}

    @staticmethod
    def _status_for_phase(phase: str) -> str | None:
        value = str(phase or "")
        if value == "waiting_patch_approval":
            return "Waiting Patch Approval"
        if value == "waiting_patch_window":
            return "On Hold"
        if value.startswith("waiting_device_access:"):
            return "Waiting Device Access"
        if value.startswith("waiting_recheck:"):
            return "On Hold"
        if value == "waiting_client_notification_authority":
            return "On Hold"
        if value == "approval_pending":
            return "Human Review"
        if value == "escalated":
            return "Human Review"
        if value == "complete":
            return "Complete"
        if value == "blocked":
            return "On Hold"
        return None

    def _drain_teams_notifications(self) -> None:
        """Kept for controlled tests; real delivery runs in the auxiliary lane."""
        from .autonomy_teams_notification_maintenance import (
            drain_owner_notification_outbox,
        )
        drain_owner_notification_outbox(
            store=self.store,
            notifier=self.completion_notifier,
            audit=self._audit_diagnostic if self.audit is not None else None,
            excluded_ticket_ids=(frozenset(self.legacy_ticket_holds())
                                 if self.legacy_ticket_holds is not None else frozenset()),
        )

    def _reconcile_completed_notification_blocks(
        self, held_ticket_ids: frozenset[int] = frozenset(),
    ) -> None:
        """Recover PSA-complete work stranded by Teams or stale recheck state."""
        selector = getattr(self.store, "list_notification_blocked", None)
        if not callable(selector):
            return
        rows = (selector(limit=4, excluded_ticket_ids=held_ticket_ids)
                if held_ticket_ids else selector(limit=4))
        for work in rows:
            self.store.mark_waiting_rechecked(work)
            try:
                data = self._read_data("service.ticket.search", {
                    "resource_id": work.ticket_id, "page_size": 2,
                })
                items = data.get("items")
                if not isinstance(items, list) or len(items) != 1:
                    raise OperationalAutonomyError(
                        "completion reconciliation requires exactly one ticket"
                    )
                ticket = items[0]
                if not isinstance(ticket, Mapping):
                    raise OperationalAutonomyError("ticket readback malformed")
                if (int(ticket.get("id") or 0) != work.ticket_id
                        or int(ticket.get("companyID") or 0) != work.company_id
                        or str(ticket.get("ticketNumber") or "") != work.ticket_number):
                    raise OperationalAutonomyError(
                        "completion reconciliation ticket/company mismatch"
                    )
                status = str(ticket.get("status") or "").casefold()
                if not (ticket.get("completedDate") and status in {"5", "complete"}):
                    # Never claim completion without authoritative PSA agreement.
                    self._audit_diagnostic("ticket_teams_block_not_psa_complete", {
                        "ticket_id": work.ticket_id,
                    })
                    continue
                prior_teams_block = work.phase == "blocked"
                self.store.put(self._replace(
                    work, phase="complete", job_uid=None, component_uid=None,
                    last_reason=(
                        "Autotask completion date, status, company and ticket "
                        "readback verified. "
                        + (
                            "Prior Teams delivery failure was not a ticket remediation failure."
                            if prior_teams_block
                            else "Stale scheduled verification retired without repeating remediation."
                        )
                    ),
                ))
                # Historical recheck completions are bookkeeping only; do not
                # generate a delayed completion card for an old PSA ticket.
                if prior_teams_block:
                    self._notify_ticket_event(work, "status_change", "Complete")
                self._audit_diagnostic(
                    "ticket_teams_block_completion_reconciled"
                    if prior_teams_block
                    else "ticket_waiting_recheck_completion_reconciled",
                    {"ticket_id": work.ticket_id},
                )
            except sqlite3.Error:
                raise
            except Exception as exc:
                self._ticket_cycle_diagnostic("ticket_teams_block_reconcile_failed", {
                    "ticket_id": work.ticket_id,
                    "error_type": type(exc).__name__,
                })

    def _notify_ticket_event(self, work: OperationalWork, event: str, status: str) -> None:
        """Best-effort owner Teams card only after Autotask readback verification.

        Notification failure must never undo an already-verified ticket change.
        A fingerprint prevents duplicate cards when a queued work item is resumed.
        In-progress, on-hold, and other transient ticket-status updates stay quiet;
        this notification rule does not affect governed ticket writes or approvals.
        """
        if self.completion_notifier is None:
            return
        # Routine status churn is not an owner-action event. Only initial pickup
        # and readback-verified completion produce lifecycle cards.
        if event != "pickup" and status.casefold() != "complete":
            return
        category = "pickup" if event == "pickup" else "completion"
        fingerprint = hashlib.sha256(
            f"teams-ticket-v2|{category}|{work.ticket_number}".encode("utf-8")
        ).hexdigest()
        note_title = "Teams - Ticket Activity - " + category
        previous = self.store.last_note_fingerprint(work.ticket_id, work.playbook_id, note_title)
        if previous == fingerprint:
            return
        # Prior deployments fingerprinted pickup with its status. Avoid a new
        # pickup card immediately after upgrading the notification policy.
        if category == "pickup" and previous == hashlib.sha256(
            f"teams-ticket-v1|pickup|{work.ticket_number}|In Progress".encode("utf-8")
        ).hexdigest():
            return
        event_type = "work_started" if category == "pickup" else "work_completed"
        summary = (
            f"Ticket: {work.ticket_number} | Device: {work.hostname or 'Not linked'} | "
            f"Status: {status} | Action: {'Picked up by Jason' if category == 'pickup' else 'Completed by Jason'}"
        )
        if callable(getattr(self.store, "queue_teams_notification", None)):
            try:
                self.store.queue_teams_notification(
                    ticket_id=work.ticket_id,
                    playbook_id=work.playbook_id,
                    note_title=note_title,
                    fingerprint=fingerprint,
                    event_type=event_type,
                    arguments={
                        "work_id": work.ticket_number[:80],
                        "work_title": work.title[:180],
                        "summary": summary[:400],
                    },
                    now=datetime.now(timezone.utc),
                )
                # A separate supervised auxiliary process sends this event.
                # Never wait for an external Teams provider inside a PSA scan.
            except Exception:
                # Even a disk-full outbox error must not undo PSA verification.
                pass
            return
        # Backward-compatible lightweight unit test store: all real workers
        # must provide the durable outbox methods above.
        try:
            self.completion_notifier.send(
                event_type,
                work_id=work.ticket_number[:80],
                work_title=work.title[:180],
                summary=summary[:400],
            )
            self.store.remember_note_fingerprint(
                work.ticket_id, work.playbook_id, note_title, fingerprint,
            )
        except Exception as exc:
            self._audit_diagnostic("ticket_teams_notification_failed", {
                "ticket_number": work.ticket_number,
                "event": event,
                "error_type": type(exc).__name__,
            })

    def _update_ticket_status_verified(self, work: OperationalWork, status: str) -> None:
        normalized = str(status).strip()
        if self._ticket_status_cache.get(work.ticket_id, "").casefold() == normalized.casefold():
            return
        output = self.actions.execute(
            self._scope_for_work(work),
            "service.ticket.update",
            {"payload": {"id": work.ticket_id, "status": normalized}},
        )
        verification = self._action_data(output).get("jasonVerification")
        fields = verification.get("verifiedFields") if isinstance(verification, Mapping) else None
        if not (
            isinstance(verification, Mapping)
            and verification.get("readbackVerified") is True
            and isinstance(fields, Sequence)
            and not isinstance(fields, (str, bytes))
            and "status" in {str(value) for value in fields}
        ):
            raise OperationalAutonomyError(
                f"ticket status transition to {normalized!r} was not verified by provider readback"
            )
        self._ticket_status_cache[work.ticket_id] = normalized
        self._notify_ticket_event(work, "status_change", normalized)

    def _reconcile_ticket_status_for_phase(
        self,
        work: OperationalWork,
        observed_status: str | None = None,
    ) -> None:
        desired = self._status_for_phase(work.phase)
        if not desired:
            return
        observed = str(observed_status or "").strip()
        if observed.casefold() == desired.casefold():
            self._ticket_status_cache[work.ticket_id] = desired
            return
        # The current queue observation overrides a cached prior status.
        self._ticket_status_cache.pop(work.ticket_id, None)
        self._update_ticket_status_verified(work, desired)

    def request_reconcile(self, reason: str) -> None:
        """Request a full queue reconciliation on the next maintenance tick."""
        del reason
        self._next_due = 0.0


    def _audit_diagnostic(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """Emit one canonical worker diagnostic event without affecting ticket flow."""
        if self.audit is None:
            return
        event_id = f"autonomy-worker-{uuid4().hex}"
        self.audit.append(
            event_type,
            {
                "execution_id": event_id,
                "correlation_id": event_id,
                "organization_id": "aot",
                "principal_id": "jason-autonomy-worker",
                "capability_name": "autonomy.ticket.worker.scan",
                "stage": "completed",
                **dict(payload),
            },
        )

    def _ticket_cycle_diagnostic(self, event_type: str, payload: Mapping[str, Any]) -> None:
        # The provider action boundary remains authoritative. A failed diagnostic
        # append cannot turn a denied ticket into permitted work, or abort
        # classification of unrelated tickets.
        try:
            self._audit_diagnostic(event_type, payload)
        except Exception:
            pass

    def _reconcile_orphaned_waiting_device_rows(
        self,
        candidates_by_id: Mapping[int, Any],
        recheck_ids: set[int],
        held_ticket_ids: frozenset[int] = frozenset(),
    ) -> None:
        """Stop stale waiting rows without overriding authoritative PSA changes."""
        for work in self.store.list_waiting_device_access():
            if (work.ticket_id in candidates_by_id or work.ticket_id in held_ticket_ids
                    or work.ticket_id not in recheck_ids):
                continue
            self.store.mark_waiting_rechecked(work)
            try:
                data = self._read_data(
                    "service.ticket.search",
                    {"resource_id": work.ticket_id, "page_size": 2},
                )
                items = data.get("items")
                if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping):
                    raise OperationalAutonomyError(
                        "waiting-device reconciliation requires exactly one ticket readback"
                    )
                ticket = dict(items[0])
                if (int(ticket.get("id") or 0) != work.ticket_id
                        or "companyID" not in ticket
                        or int(ticket["companyID"]) != work.company_id
                        or str(ticket.get("ticketNumber") or "") != work.ticket_number):
                    raise OperationalAutonomyError(
                        "waiting-device reconciliation ticket/company identity mismatch"
                    )
                if ticket.get("completedDate"):
                    if str(ticket.get("status") or "").casefold() not in {"5", "complete"}:
                        raise OperationalAutonomyError(
                            "waiting-device completion status/date disagreement"
                        )
                    self.store.put(
                        self._replace(
                            work,
                            phase="complete",
                            last_reason=(
                                "Autotask ticket is complete; stale Waiting Device Access "
                                "worker state was retired without a PSA mutation."
                            ),
                        )
                    )
                    continue
                self.store.put(
                    self._replace(
                        work,
                        phase="escalated",
                        last_reason=(
                            "Autotask no longer presents this ticket in Jason's governed "
                            "Waiting Device Access candidate set. Autonomous waiting/resume "
                            "was stopped to preserve authoritative PSA/human state."
                        ),
                    )
                )
            except Exception as exc:
                if self.audit is not None:
                    self._ticket_cycle_diagnostic(
                        "autonomy.waiting_device_reverse_reconcile.failed",
                        {
                            "ticket_id": work.ticket_id,
                            "error_type": type(exc).__name__,
                        },
                    )

    @staticmethod
    def _offline_augmentation_role(
        endpoint: Mapping[str, Any],
    ) -> tuple[str, bool, bool]:
        material = " ".join(
            (
                json.dumps(endpoint.get("device_type"), sort_keys=True, default=str),
                str(endpoint.get("operatingSystem") or endpoint.get("operating_system") or ""),
            )
        ).casefold()
        if any(token in material for token in ("laptop", "notebook", "portable")):
            return "laptop", False, True
        if "server" in material:
            return "server", True, False
        if any(token in material for token in ("desktop", "workstation", "main system chassis")):
            return "desktop", True, False
        return "unknown", False, False

    def _offline_augmentation_due(self, candidate) -> bool:
        ticket_id = int(candidate.resource_id)
        state = self.store.augmentation_state(
            ticket_id,
            OFFLINE_AUGMENTATION_SCOPE.playbook_id,
        )
        if state is None:
            return True
        observed_version = str(candidate.source_version or "").strip() or None
        recorded_version = str(state.get("source_version") or "").strip() or None
        if observed_version != recorded_version:
            return True
        checked = self._parse_iso_timestamp(state.get("checked_at"))
        if checked is None:
            return True
        return (
            datetime.now(timezone.utc) - checked
        ).total_seconds() >= OFFLINE_AUGMENTATION_RECHECK_SECONDS

    def _deb_asset_selection(
        self,
        *,
        company_id: int,
        hostname: str,
    ) -> DebAssetSelection:
        try:
            data = self._read_data(
                "backup.endpoint.asset.search",
                {
                    "company_id": company_id,
                    "name": hostname,
                    "page_size": 100,
                },
            )
        except Exception as exc:
            # Expose only a bounded canonical reason, never raw provider error
            # text (which can contain credentials or client payloads).
            code = None
            if isinstance(exc, OperationalAutonomyError):
                match = re.fullmatch(r"governed read failed: ([A-Z][A-Z0-9_]{0,63})", str(exc))
                if match:
                    code = match.group(1)
            if code is None:
                error_type = type(exc).__name__
                code = error_type if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", error_type) else "READ_FAILED"
            return DebAssetSelection(
                state=DebAvailabilityState.UNAVAILABLE,
                hostname=hostname,
                exact_match_count=0,
                asset=None,
                selected_asset_id=None,
                selected_status=None,
                activity_at=None,
                reason=f"DEB availability read failed or is unavailable. ErrorCode={code}.",
            )
        items = data.get("items")
        if not isinstance(items, list):
            return DebAssetSelection(
                state=DebAvailabilityState.UNAVAILABLE,
                hostname=hostname,
                exact_match_count=0,
                asset=None,
                selected_asset_id=None,
                selected_status=None,
                activity_at=None,
                reason="DEB availability response did not contain an asset list.",
            )
        return select_deb_asset(
            items,
            hostname=hostname,
            observed_at=datetime.now(timezone.utc),
        )

    def _offline_augmentation_deb_online(
        self,
        *,
        company_id: int,
        hostname: str,
    ) -> bool | None:
        selection = self._deb_asset_selection(
            company_id=company_id,
            hostname=hostname,
        )
        if selection.state is DebAvailabilityState.ONLINE:
            return True
        if selection.state is DebAvailabilityState.OFFLINE:
            return False
        return None

    def _device_access_state(
        self,
        work: OperationalWork,
        *,
        endpoint: Mapping[str, Any] | None = None,
    ) -> tuple[str, DebAssetSelection]:
        current = (
            dict(endpoint)
            if endpoint is not None
            else self._read_record(
                "endpoint.device.read", {"resource_id": work.device_uid}
            )
        )
        endpoint_uid = str(
            current.get("resource_id")
            or current.get("uid")
            or current.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            current.get("hostname")
            or current.get("hostName")
            or current.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid:
            raise OperationalAutonomyError(
                "device availability DRMM identity changed during execution"
            )
        if endpoint_hostname and endpoint_hostname.casefold() != work.hostname.casefold():
            raise OperationalAutonomyError(
                "device availability DRMM hostname changed during execution"
            )

        if current.get("online") is True:
            return (
                "drmm_online",
                DebAssetSelection(
                    state=DebAvailabilityState.UNKNOWN,
                    hostname=work.hostname,
                    exact_match_count=0,
                    asset=None,
                    selected_asset_id=None,
                    selected_status=None,
                    activity_at=None,
                    reason="DEB read not required because DRMM is currently online.",
                ),
            )

        deb = self._deb_asset_selection(
            company_id=work.company_id,
            hostname=work.hostname,
        )
        if deb.state is DebAvailabilityState.ONLINE:
            return "deb_online_drmm_offline", deb
        if deb.state is DebAvailabilityState.OFFLINE:
            return "offline_corroborated", deb
        return "drmm_offline_unconfirmed", deb

    @staticmethod
    def _device_wait_reason(
        state: str,
        deb: DebAssetSelection,
    ) -> str:
        activity = (
            deb.activity_at.isoformat()
            if deb.activity_at is not None
            else "unknown"
        )
        if state == "deb_online_drmm_offline":
            return (
                "availability=deb_online_drmm_offline; DRMM reports the endpoint "
                "offline while DEB reports the current device online; waiting for "
                "DRMM management access rather than device power-on; "
                f"deb_asset={deb.selected_asset_id or 'unknown'}; "
                f"deb_activity={activity}."
            )
        if state == "offline_corroborated":
            return (
                "availability=offline_corroborated; DRMM and DEB independently "
                "report the endpoint offline; waiting for exact endpoint access; "
                f"deb_asset={deb.selected_asset_id or 'unknown'}; "
                f"deb_activity={activity}."
            )
        return (
            "availability=drmm_offline_unconfirmed; DRMM reports the endpoint "
            f"offline; DEB state={deb.state.value} and did not independently "
            "confirm whether the device is online; waiting for DRMM/device access."
        )

    def _document_deb_drmm_conflict(
        self,
        work: OperationalWork,
        deb: DebAssetSelection,
    ) -> None:
        activity = (
            deb.activity_at.isoformat()
            if deb.activity_at is not None
            else "unknown"
        )
        self._write_note(
            work,
            (
                "STATUS\n"
                f"{work.hostname} is not being treated as powered off. DEB reports "
                "the endpoint online while DRMM currently reports it offline.\n\n"
                "NEXT STEP\n"
                "Jason will preserve the ticket and wait for the DRMM management "
                "path when DRMM access is required. If an already-dispatched job "
                "can be polled safely, Jason may continue that read-only/status "
                "verification without waiting for DRMM's online flag to change.\n\n"
                "KEY EVIDENCE\n"
                "- DRMM online state=No\n"
                "- DEB online state=Yes\n"
                f"- DEB asset={deb.selected_asset_id or 'unknown'}\n"
                f"- DEB most recent activity={activity}\n"
                f"- Exact DEB hostname matches={deb.exact_match_count}\n\n"
                "CHANGES MADE\n"
                "None. Availability evidence only.\n\n"
                "JASON STATE\n"
                "waiting for DRMM management access; device itself is independently "
                "reported online by DEB"
            ),
            "Jason - Device Availability - DRMM Access",
        )

    def _offline_augmentation_live_server_witness(
        self,
        *,
        device_uid: str,
    ) -> bool:
        try:
            data = self._read_data(
                "endpoint.powershell.read",
                {
                    "device_uid": device_uid,
                    "command": OFFLINE_AUGMENTATION_WITNESS_COMMAND,
                    "timeout_seconds": 30,
                },
            )
        except Exception:
            return False
        stdout = str(data.get("stdout") or data.get("text") or "").strip()
        return bool(stdout)

    def _augment_offline_ticket_context(self, candidate) -> None:
        ticket = candidate.context
        ticket_id = int(candidate.resource_id)
        ci_raw = ticket.get("configurationItemID")
        try:
            ci_id = int(ci_raw)
        except (TypeError, ValueError):
            ci_id = 0

        if not is_offline_ticket(
            title=str(ticket.get("title") or ""),
            description=str(ticket.get("description") or ""),
            has_device_context=ci_id > 0,
        ):
            return
        if not self._offline_augmentation_due(candidate):
            return

        classification = "identity_unavailable"
        evidence_fingerprint = ""
        try:
            if ci_id <= 0:
                return

            company_id = self._company_id(ticket.get("companyID"))
            ci = self._read_data(
                "service.configuration.read",
                {"resource_id": ci_id},
            )
            if isinstance(ci.get("item"), Mapping):
                ci = dict(ci["item"])
            if (
                int(ci.get("id") or 0) != ci_id
                or self._company_id(ci.get("companyID")) != company_id
                or ci.get("isActive") is not True
            ):
                return

            device_uid = str(ci.get("referenceNumber") or "").strip()
            hostname = str(ci.get("referenceTitle") or "").strip()
            if not device_uid or not hostname:
                return

            endpoint = self._read_record(
                "endpoint.device.read",
                {"resource_id": device_uid},
            )
            observed_uid = str(
                endpoint.get("resource_id")
                or endpoint.get("uid")
                or endpoint.get("deviceUid")
                or ""
            ).strip()
            if observed_uid != device_uid:
                return
            target_drmm_online = (
                True if endpoint.get("online") is True
                else False if endpoint.get("online") is False
                else None
            )
            target_deb_online = self._offline_augmentation_deb_online(
                company_id=company_id,
                hostname=hostname,
            )
            site = str(endpoint.get("site") or "").strip() or None

            witnesses: list[SiteWitness] = []
            live_server_attempted = False
            if site:
                site_data = self._read_data(
                    "endpoint.device.search",
                    {"site": site},
                )
                matches = site_data.get("resource_matches")
                if isinstance(matches, list):
                    for raw_peer in matches[:20]:
                        if not isinstance(raw_peer, Mapping):
                            continue
                        peer_uid = str(
                            raw_peer.get("resource_id")
                            or raw_peer.get("uid")
                            or raw_peer.get("deviceUid")
                            or ""
                        ).strip()
                        if not peer_uid or peer_uid == device_uid:
                            continue

                        peer = dict(raw_peer)
                        role, fixed, mobile = self._offline_augmentation_role(peer)
                        peer_online = (
                            True if peer.get("online") is True
                            else False if peer.get("online") is False
                            else None
                        )
                        if role == "unknown" or peer_online is None:
                            try:
                                peer = self._read_record(
                                    "endpoint.device.read",
                                    {"resource_id": peer_uid},
                                )
                            except Exception:
                                continue
                            role, fixed, mobile = self._offline_augmentation_role(peer)
                            peer_online = (
                                True if peer.get("online") is True
                                else False if peer.get("online") is False
                                else None
                            )

                        peer_hostname = str(
                            peer.get("hostname")
                            or peer.get("hostName")
                            or peer.get("name")
                            or peer_uid
                        ).strip()
                        if not peer_hostname:
                            continue

                        live_read = False
                        site_confirmed = fixed and not mobile
                        if (
                            role == "server"
                            and peer_online is True
                            and not live_server_attempted
                        ):
                            # The approved assessment allows one active witness,
                            # including a failed or empty provider read.
                            live_server_attempted = True
                            live_read = self._offline_augmentation_live_server_witness(
                                device_uid=peer_uid,
                            )
                            if live_read:
                                site_confirmed = True

                        witnesses.append(
                            SiteWitness(
                                device_uid=peer_uid,
                                hostname=peer_hostname,
                                role=role,
                                online=peer_online,
                                fixed=fixed,
                                mobile=mobile,
                                site_presence_confirmed=site_confirmed,
                                live_read_succeeded=live_read,
                            )
                        )

            evidence = SiteContextEvidence(
                target_hostname=hostname,
                target_drmm_online=target_drmm_online,
                target_deb_online=target_deb_online,
                site_name=site,
                witnesses=tuple(witnesses),
            )
            assessment = classify_site_context(evidence)
            legacy_body = render_site_context_note(
                assessment,
                target_drmm_online=target_drmm_online,
                target_deb_online=target_deb_online,
                site_name=site,
            )
            classification = assessment.state.value
            note_title = canonical_title("technical_review")
            body = render_technical_note(
                TechnicalNote(
                    kind="technical_review",
                    status="Offline Context Assessed",
                    issue=str(candidate.context.get("title") or "Offline endpoint availability"),
                    scope=[
                        f"Ticket={candidate.context.get('ticketNumber') or ticket_id}",
                        f"CompanyID={candidate.context.get('companyID') or 0}",
                        f"Device={hostname or 'not resolved'}",
                        f"Site={site or 'not resolved'}",
                    ],
                    findings=[legacy_body],
                    evidence=[
                        f"Classification={classification}",
                        f"DRMMOnline={target_drmm_online}",
                        f"DEBOnline={target_deb_online}",
                        f"SiteWitnessCount={len(witnesses)}",
                    ],
                    actions_taken=["No endpoint remediation performed; this note records read-only availability correlation."],
                    verification=["Provider availability evidence was classified and fingerprinted."],
                    next_action="Continue according to the ticket playbook; this augmentation does not broaden execution authority.",
                    jason_state=[
                        f"Playbook={OFFLINE_AUGMENTATION_SCOPE.playbook_id}",
                        "Phase=offline_context_augmentation",
                        f"Classification={classification}",
                    ],
                )
            )
            evidence_fingerprint = assessment.fingerprint()

            prior = self.store.last_note_fingerprint(
                ticket_id,
                OFFLINE_AUGMENTATION_SCOPE.playbook_id,
                note_title,
            )
            if prior != evidence_fingerprint:
                self.actions.execute(
                    OFFLINE_AUGMENTATION_SCOPE,
                    "service.ticket.note.create",
                    {
                        "payload": {
                            "ticketID": ticket_id,
                            "title": note_title,
                            "description": body,
                            "noteType": 3,
                            "publish": 2,
                        }
                    },
                )
                self.store.remember_note_fingerprint(
                    ticket_id,
                    OFFLINE_AUGMENTATION_SCOPE.playbook_id,
                    note_title,
                    evidence_fingerprint,
                )
        finally:
            self.store.remember_augmentation_state(
                ticket_id=ticket_id,
                augmentation_id=OFFLINE_AUGMENTATION_SCOPE.playbook_id,
                source_version=(
                    str(candidate.source_version or "").strip() or None
                ),
                classification=classification,
                evidence_fingerprint=evidence_fingerprint,
            )

    def request_client_information_for_work(
        self, work: OperationalWork, *, question_id: str,
        missing_fact_code: str, evidence_hash: str,
    ) -> str:
        """Only a promoted diagnostic playbook may suspend for an exact question."""
        if self.client_questions is None:
            raise OperationalAutonomyError("client question workflow is disabled")
        current = self.store.get(work.ticket_id)
        if current is None or current != work:
            raise OperationalAutonomyError("client question work state is stale")
        if work.phase in TERMINAL_PHASES or work.phase.startswith("waiting_"):
            raise OperationalAutonomyError("client question cannot suspend current phase")
        if not self._scope_is_promoted(self._scope_for_work(work)):
            raise OperationalAutonomyError("diagnostic playbook promotion is missing")
        if not self._scope_is_promoted(CLIENT_QUESTION_SCOPE):
            raise OperationalAutonomyError("client question promotion is missing")
        result = self.client_questions.request(
            ticket_id=work.ticket_id, question_id=question_id,
            missing_fact_code=missing_fact_code,
            evidence_hash=evidence_hash, corroborated=True,
            resume_phase=work.phase,
        )
        if result in {"delivery_pending", "already_reserved"}:
            self.store.put(self._replace(
                work, phase=f"waiting_client_information:{work.phase}",
                last_reason=f"Waiting for verified reply to approved {question_id}.",
            ))
        return result

    def _resume_client_question_work(self, reply, candidates: Mapping[int, Any]) -> bool:
        candidate = candidates.get(reply.ticket_id)
        if candidate is None or str(candidate.source_queue).strip().casefold() != "jason":
            return False
        try:
            if int(candidate.context.get("companyID") or 0) != reply.company_id:
                return False
        except (TypeError, ValueError):
            return False
        work = self.store.get(reply.ticket_id)
        if work is None:
            # The safe initial-intake branch has no previously claimed
            # remediation phase. Its verified reply is re-evaluated by the
            # ordinary ticket worker on the next/remaining scan cycle.
            return (
                reply.resume_phase == "queue_reassessment"
                and str(candidate.context.get("ticketNumber") or "")
                == reply.ticket_number
            )
        if work.company_id != reply.company_id:
            return False
        if work.ticket_number != reply.ticket_number:
            return False
        try:
            if not self._scope_is_promoted(self._scope_for_work(work)):
                return False
        except (OperationalAutonomyError, TypeError, ValueError):
            return False
        if not reply.resume_phase:
            return False
        # Retrying after a successful work-store write is safe: the ledger
        # transition may not yet have been committed during the first pass.
        if work.phase == reply.resume_phase:
            return True
        if work.phase != f"waiting_client_information:{reply.resume_phase}":
            return False
        self.store.put(self._replace(
            work, phase=reply.resume_phase,
            last_reason=(
                f"Client response to {reply.question_id} verified in Autotask "
                f"note {reply.reply_note_id}; diagnostic work resuming."
            ),
        ))
        return True

    def _maybe_request_missing_client_description(self, candidate) -> None:
        """Bounded autonomous example using authoritative missing-fact evidence.

        Never solicit generic monitoring alerts, technician-created tickets,
        non-Jason tickets or requests whose originating client is unverified.
        """
        if self.client_questions is None or not self._scope_is_promoted(CLIENT_QUESTION_SCOPE):
            return
        if str(candidate.source_queue).strip().casefold() != "jason":
            return
        ticket = candidate.context
        if str(ticket.get("_jason_source_status_label") or "").strip().casefold() not in {
            "new", "in progress",
        }:
            return
        if str(ticket.get("description") or "").strip():
            return
        try:
            ticket_id = int(candidate.resource_id)
            company_id = int(ticket.get("companyID") or 0)
            contact_id = int(ticket.get("contactID") or 0)
            originating_contact_id = int(ticket.get("createdByContactID") or 0)
        except (TypeError, ValueError):
            return
        if ticket_id <= 0 or company_id <= 0 or contact_id <= 0:
            return
        if originating_contact_id != contact_id:
            return
        if self.store.get(ticket_id) is not None:
            return
        if self.client_questions.ledger.has_question(ticket_id, "JQ-001"):
            return
        # Only the same objective absence in the authoritative ticket permits
        # the engine to send. It will repeat the ticket/notes reads itself.
        evidence_hash = hashlib.sha256(
            f"{ticket_id}|{company_id}|{contact_id}|missing_description_v1".encode()
        ).hexdigest()
        self.client_questions.request(
            ticket_id=ticket_id, question_id="JQ-001",
            missing_fact_code="problem_description_missing",
            evidence_hash=evidence_hash, corroborated=True,
            resume_phase="queue_reassessment",
        )

    def _current_ticket_holds(self):
        holds = self.legacy_ticket_holds() if self.legacy_ticket_holds is not None else {}
        if self.registered_activity is not None:
            activity_holds = self.registered_activity.ticket_holds()
            if len(activity_holds) > self.max_candidate_evaluations_per_scan:
                raise OperationalAutonomyError("JSON_ACTIVITY_REVIEWED_TARGET_LIMIT")
            for ticket_id, company_id in activity_holds.items():
                if ticket_id in holds and holds[ticket_id] != company_id:
                    raise OperationalAutonomyError("JSON_ACTIVITY_HOLD_CLIENT_CONFLICT")
            holds = {**holds, **activity_holds}
        if self.registered_vulscan_split is not None:
            if len(self.registered_vulscan_split.selections()) > self.max_admission_attempts_per_scan:
                raise OperationalAutonomyError("JSON_SPLIT_REVIEWED_TARGET_LIMIT")
            split_holds = self.registered_vulscan_split.ticket_holds()
            if any(ident in holds and holds[ident] != client for ident, client in split_holds.items()):
                raise OperationalAutonomyError("JSON_SPLIT_HOLD_CLIENT_CONFLICT")
            holds = {**holds, **split_holds}
        if self.registered_ticket_dispatcher is not None:
            dispatcher = self.registered_ticket_dispatcher
            if len(dispatcher.selections()) > self.max_candidate_evaluations_per_scan:
                raise OperationalAutonomyError("REGISTERED_TICKET_REVIEWED_TARGET_LIMIT")
            selected_holds = dispatcher.ticket_holds()
            if any(ident in holds and holds[ident] != client
                   for ident, client in selected_holds.items()):
                raise OperationalAutonomyError("REGISTERED_TICKET_HOLD_CLIENT_CONFLICT")
            holds = {**holds, **selected_holds}
        return holds

    def tick(self) -> None:
        now = self.monotonic()
        if now < self._next_due:
            return
        self._next_due = now + self.interval_seconds
        self.store.mark_scan_started(started_at=datetime.now(timezone.utc).isoformat())
        try:
            holds = self._current_ticket_holds()
            candidates = tuple(self.queue_source.reconcile_candidates())
            # Keep holds observed on either side of the provider queue read.
            # A concurrent reviewed removal takes effect on a later full scan.
            holds = {**holds, **self._current_ticket_holds()}
            if self.registered_vulscan_split is not None:
                child_holds = self.registered_vulscan_split.discovered_child_holds(candidates)
                if any(ident in holds and holds[ident] != client
                       for ident, client in child_holds.items()):
                    raise OperationalAutonomyError("JSON_SPLIT_CHILD_HOLD_CLIENT_CONFLICT")
                holds = {**holds, **child_holds}
        except Exception:
            # Provider/read failures are never authority to mutate or redispatch.
            # A later cadence retry will reconcile again.
            self.store.mark_scan_failed(
                finished_at=datetime.now(timezone.utc).isoformat()
            )
            return
        held_ids = frozenset(holds)
        held_candidates = tuple(item for item in candidates if int(item.resource_id) in held_ids)
        registered_candidates = {int(item.resource_id): item for item in held_candidates}
        candidates = tuple(item for item in candidates if int(item.resource_id) not in held_ids)
        if held_ids:
            self._audit_diagnostic("autonomy.json_preprod_ticket_holds_observed", {
                "holds": [{"ticket_id": ident, "company_id": holds[ident]}
                          for ident in sorted(held_ids)],
            })
        by_id = {int(item.resource_id): item for item in candidates}
        # A complete queue scan is distinct from attempting every expensive
        # waiting-device check. Share one bounded oldest-first batch across
        # orphan and current candidates, including after a process restart.
        waiting_rows = [work for work in self.store.list_waiting_device_access()
                        if work.ticket_id not in held_ids]
        waiting_recheck_ids = {
            work.ticket_id for work in waiting_rows[
                :min(8, self.max_candidate_evaluations_per_scan)
            ]
        }
        self._reconcile_orphaned_waiting_device_rows(by_id, waiting_recheck_ids, held_ids)
        self._reconcile_completed_notification_blocks(held_ids)
        if self.client_questions is not None and self._scope_is_promoted(CLIENT_QUESTION_SCOPE):
            # Only a fresh client-created ticket with a truly missing
            # description may trigger this initial question automatically.
            for item in candidates[: self.max_candidate_evaluations_per_scan]:
                try:
                    self._maybe_request_missing_client_description(item)
                except Exception as exc:
                    self._ticket_cycle_diagnostic(
                        "client_question.initial_intake.failed",
                        {"ticket_id": int(item.resource_id), "error_type": type(exc).__name__},
                    )
            # Read-only recovery of delivered questions and contact-authored
            # replies, followed by a bounded existing-playbook state advance.
            question_scope = {"excluded_ticket_ids": held_ids} if held_ids else {}
            self.client_questions.reconcile(
                on_verified_reply=lambda row: self._resume_client_question_work(row, by_id),
                **question_scope,
            )

        # GPT Insights is a technician-assist augmentation for every eligible
        # Help Desk I / New ticket. It is independent of remediation matching and
        # never claims, moves, or otherwise changes the ticket. Recurring-source
        # tickets are already excluded by the queue source before this point.
        if self._scope_is_promoted(GPT_INSIGHTS_SCOPE):
            for item in candidates[: self.max_candidate_evaluations_per_scan]:
                try:
                    self._maybe_write_gpt_insights(item)
                except Exception as exc:
                    self._ticket_cycle_diagnostic(
                        "gpt_insights.review.failed",
                        {"ticket_id": int(item.resource_id), "error_type": type(exc).__name__},
                    )

        # Ticket augmentation is deliberately independent of queue ownership and
        # active-work capacity. It may add read-only context to a technician-owned
        # offline ticket, but it never claims, requeues, or changes ticket status.
        if self._scope_is_promoted(OFFLINE_AUGMENTATION_SCOPE):
            for item in candidates[: self.max_candidate_evaluations_per_scan]:
                try:
                    self._augment_offline_ticket_context(item)
                except Exception as exc:
                    if self.audit is not None:
                        self._ticket_cycle_diagnostic(
                            "autonomy.offline_ticket_augmentation.failed",
                            {
                                "ticket_id": int(item.resource_id),
                                "error_type": type(exc).__name__,
                            },
                        )

        unsupported_triage_candidates: list[tuple[Any, str]] = []
        classifications: dict[
            int, tuple[str, str, str | None, bool]
        ] = {
            int(item.resource_id): (
                "not_actionable",
                ("isolated_json_test_target_held"
                 if str(item.context.get("companyID")) == str(holds[int(item.resource_id)])
                 else "isolated_json_test_target_company_conflict"),
                item.source_version, False,
            )
            for item in held_candidates
        }
        backupiq_queue_blocked: set[int] = set()

        # BackupIQ ownership is a queue-routing invariant, not an active-work
        # scheduling decision. Normalize every open BackupIQ candidate before
        # evaluating active slots, endpoint availability, or remediation.
        for item in candidates:
            ticket_id = int(item.resource_id)
            existing_backupiq = self.store.get(ticket_id)
            backupiq_status = str(
                item.context.get("_jason_source_status_label") or ""
            ).strip().casefold()
            backupiq_human_handoff = (
                existing_backupiq is not None
                and existing_backupiq.playbook_id == BACKUPIQ_SCOPE.playbook_id
                and existing_backupiq.phase == "escalated"
            )
            if (
                self._is_backupiq_ticket(item.context)
                and str(item.source_queue).strip().casefold() != "jason"
                and backupiq_status != "human review"
                and not backupiq_human_handoff
            ):
                try:
                    self._normalize_backupiq_queue(item)
                except Exception:
                    ticket_id = int(item.resource_id)
                    backupiq_queue_blocked.add(ticket_id)
                    classifications[ticket_id] = (
                        "governance_blocked",
                        "backupiq_queue_normalization_failed",
                        item.source_version,
                        False,
                    )

        active = [work for work in self.store.list_open() if work.ticket_id not in held_ids]
        processed: set[int] = set()
        for work in active[: self.max_active_work_items]:
            candidate = by_id.get(work.ticket_id)
            if candidate is not None:
                classifications[work.ticket_id] = (
                    "eligible_now",
                    "active_work",
                    candidate.source_version,
                    True,
                )
            if candidate is None:
                self._block(
                    work,
                    "Ticket left the governed queue set while autonomous work was active.",
                )
                continue
            try:
                if self._pause_active_work_if_endpoint_offline(work, candidate):
                    state, reason_code = self._classify_persisted_work(work.ticket_id)
                    classifications[work.ticket_id] = (
                        state,
                        reason_code,
                        candidate.source_version,
                        False,
                    )
                    processed.add(work.ticket_id)
                    continue
                self._advance(work, candidate.context)
            except Exception as exc:
                self._block(
                    work,
                    f"Execution failed closed: {type(exc).__name__}: {str(exc)[:350]}",
                )
            state, reason_code = self._classify_persisted_work(work.ticket_id)
            classifications[work.ticket_id] = (
                state,
                reason_code,
                candidate.source_version,
                state == "eligible_now",
            )
            processed.add(work.ticket_id)

        eligible: list[tuple[Any, PlaybookScope]] = []
        unsupported = 0
        governance_blocked = 0
        assigned_elsewhere = 0
        human_review = 0

        for item in candidates:
            ticket_id = int(item.resource_id)
            try:
                if ticket_id in backupiq_queue_blocked:
                    governance_blocked += 1
                    continue
                existing = self.store.get(ticket_id)
                if existing is not None and existing.phase == "blocked" and existing.job_uid:
                    # A provider job with an unresolved outcome is not a new
                    # admission candidate, even when PSA source version changes.
                    classifications[ticket_id] = (
                        "governance_blocked", "retained_job_requires_review",
                        item.source_version, False,
                    )
                    continue
                if (
                    existing is not None
                    and existing.playbook_id == BACKUPIQ_SCOPE.playbook_id
                    and existing.phase == "escalated"
                    and "inactive/offline endpoint"
                    in str(existing.last_reason or "").casefold()
                ):
                    endpoint_online = self._endpoint_is_online(existing.device_uid)
                    desired_status = "In Progress" if endpoint_online else "Waiting Device Access"
                    status_label = str(
                        item.context.get("_jason_source_status_label") or ""
                    ).strip()
                    if status_label.casefold() != desired_status.casefold():
                        self._ticket_status_cache.pop(existing.ticket_id, None)
                        self._update_ticket_status_verified(existing, desired_status)
                    existing = self._replace(
                        existing,
                        phase=(
                            "backupiq_investigate"
                            if endpoint_online
                            else "waiting_device_access:backupiq_investigate"
                        ),
                        last_reason=(
                            "Migrated legacy BackupIQ offline escalation into the "
                            "resumable waiting-device lifecycle."
                            if not endpoint_online
                            else "Legacy BackupIQ offline escalation is online again; "
                            "resuming backupiq_investigate."
                        ),
                    )
                    self.store.put(existing)
                if existing is not None and existing.phase in TERMINAL_PHASES:
                    observed_version = str(item.source_version or "").strip() or None
                    if (
                        existing.phase == "blocked"
                        and observed_version
                        and observed_version != existing.source_version
                    ):
                        # New PSA/provider evidence gets a fresh admission decision
                        # before any automatic Human Review disposition.
                        self.store.delete(ticket_id)
                        existing = None
                    elif (
                        existing.phase == "blocked"
                        and self._recoverable_block_retry_due(existing)
                    ):
                        self.store.delete(ticket_id)
                        existing = None
                    elif existing.phase == "blocked":
                        try:
                            self._synchronize_blocked_ticket_lifecycle(existing, item)
                        except Exception as exc:
                            if self.audit is not None:
                                self._ticket_cycle_diagnostic(
                                    "autonomy.blocked_ticket_lifecycle_sync.failed",
                                    {
                                        "ticket_id": ticket_id,
                                        "error_type": type(exc).__name__,
                                    },
                                )
                        existing = self.store.get(ticket_id)
                if existing is not None and existing.phase in TERMINAL_PHASES:
                    observed_version = str(item.source_version or "").strip() or None
                    # A human-review handoff remains terminal while it stays outside
                    # the Jason queue. The worker must not immediately reselect its
                    # own Help Desk handoff merely because that governed update
                    # changed the Autotask source-version marker.
                    human_handoff = (
                        existing.phase == "escalated"
                        and (
                            existing.playbook_id == BACKUPIQ_SCOPE.playbook_id
                            or str(item.source_queue).strip().casefold() != "jason"
                        )
                    )
                    if (
                        not human_handoff
                        and observed_version
                        and observed_version != existing.source_version
                    ):
                        self.store.delete(ticket_id)
                        existing = None
                if ticket_id in processed:
                    continue
                if existing is not None:
                    if existing.phase == "waiting_client_notification_authority":
                        if self._scope_is_promoted(VULSCAN_CLIENT_DISPOSITION_SCOPE):
                            if len(self.store.list_open()) < self.max_active_work_items:
                                existing = self._replace(
                                    existing,
                                    phase="vulscan_investigate",
                                    last_reason=(
                                        "Exact VulScan client-disposition authority is active; "
                                        "resuming preserved work."
                                    ),
                                )
                                self.store.put(existing)
                                try:
                                    self._advance(existing, item.context)
                                except Exception as exc:
                                    self._block(
                                        existing,
                                        "Execution failed closed after VulScan client-disposition "
                                        "authority resume: "
                                        f"{type(exc).__name__}: {str(exc)[:350]}",
                                    )
                                state, reason_code = self._classify_persisted_work(ticket_id)
                                classifications[ticket_id] = (
                                    state,
                                    reason_code,
                                    item.source_version,
                                    state == "eligible_now",
                                )
                            else:
                                classifications[ticket_id] = (
                                    "waiting_dependency",
                                    "active_capacity_full",
                                    item.source_version,
                                    False,
                                )
                        else:
                            classifications[ticket_id] = (
                                "waiting_dependency",
                                "client_notification_authority_pending",
                                item.source_version,
                                False,
                            )
                        continue
                    if existing.phase in {"waiting_patch_approval", "waiting_patch_window"}:
                        self._reconcile_ticket_status_for_phase(
                            existing,
                            item.context.get("_jason_source_status_label"),
                        )
                        interval = (
                            VULSCAN_APPROVAL_RECHECK_SECONDS
                            if existing.phase == "waiting_patch_approval"
                            else VULSCAN_PATCH_WINDOW_RECHECK_SECONDS
                        )
                        updated = self._parse_iso_timestamp(existing.updated_at)
                        due = (
                            updated is None
                            or (datetime.now(timezone.utc) - updated).total_seconds() >= interval
                        )
                        if due:
                            self._update_ticket_status_verified(existing, "In Progress")
                            existing = self._replace(
                                existing,
                                phase="vulscan_investigate",
                                last_reason=existing.last_reason,
                            )
                            self.store.put(existing)
                            try:
                                self._advance(existing, item.context)
                            except Exception as exc:
                                self._block(
                                    existing,
                                    "Execution failed closed during VulScan waiting-state recheck: "
                                    f"{type(exc).__name__}: {str(exc)[:350]}",
                                )
                        state, reason_code = self._classify_persisted_work(ticket_id)
                        classifications[ticket_id] = (
                            state,
                            reason_code,
                            item.source_version,
                            False,
                        )
                        continue
                    if existing.phase.startswith("waiting_device_access:"):
                        if ticket_id not in waiting_recheck_ids:
                            classifications[ticket_id] = (
                                "waiting_device_access", "waiting_device_recheck_deferred",
                                item.source_version, False,
                            )
                            continue
                        self.store.mark_waiting_rechecked(existing)
                        try:
                            self._reconcile_ticket_status_for_phase(
                                existing,
                                item.context.get("_jason_source_status_label"),
                            )
                        except Exception as exc:
                            self._ticket_cycle_diagnostic(
                                "autonomy.waiting_device_status_reconcile.failed",
                                {"ticket_id": ticket_id, "error_type": type(exc).__name__},
                            )
                            classifications[ticket_id] = (
                                "waiting_device_access", "waiting_device_status_reconcile_failed",
                                item.source_version, False,
                            )
                            continue
                        waiting_phase = existing.phase
                        try:
                            access_state, deb = self._device_access_state(existing)
                        except Exception:
                            access_state = "drmm_offline_unconfirmed"
                            deb = DebAssetSelection(
                                state=DebAvailabilityState.UNAVAILABLE,
                                hostname=existing.hostname,
                                exact_match_count=0,
                                asset=None,
                                selected_asset_id=None,
                                selected_status=None,
                                activity_at=None,
                                reason="Availability recheck failed closed.",
                            )

                        resume_phase = waiting_phase.split(":", 1)[1]
                        safe_deb_resume = (
                            access_state == "deb_online_drmm_offline"
                            and bool(existing.job_uid)
                            and resume_phase.endswith("_wait")
                        )
                        may_resume = access_state == "drmm_online" or safe_deb_resume

                        if access_state == "deb_online_drmm_offline":
                            try:
                                self._document_deb_drmm_conflict(existing, deb)
                            except Exception as exc:
                                self._ticket_cycle_diagnostic(
                                    "autonomy.waiting_device_conflict_note.failed",
                                    {"ticket_id": ticket_id, "error_type": type(exc).__name__},
                                )
                                classifications[ticket_id] = (
                                    "waiting_device_access", "waiting_device_conflict_note_failed",
                                    item.source_version, False,
                                )
                                continue

                        if may_resume:
                            if len(self.store.list_open()) < self.max_active_work_items:
                                try:
                                    self._update_ticket_status_verified(existing, "In Progress")
                                except Exception as exc:
                                    self._ticket_cycle_diagnostic(
                                        "autonomy.waiting_device_resume_status.failed",
                                        {"ticket_id": ticket_id, "error_type": type(exc).__name__},
                                    )
                                    classifications[ticket_id] = (
                                        "waiting_device_access", "waiting_device_resume_status_failed",
                                        item.source_version, False,
                                    )
                                    continue
                                resume_reason = (
                                    existing.last_reason
                                    if (
                                        existing.playbook_id == BACKUPIQ_SCOPE.playbook_id
                                        and resume_phase == "backupiq_verify_reinstall"
                                    )
                                    else (
                                        "DEB independently reports the endpoint online while "
                                        "DRMM is offline; resuming only the already-dispatched "
                                        "job polling phase."
                                        if safe_deb_resume
                                        else "Exact endpoint is online again; resuming preserved work."
                                    )
                                )
                                existing = self._replace(
                                    existing,
                                    phase=resume_phase,
                                    last_reason=resume_reason,
                                )
                                self.store.put(existing)
                                try:
                                    self._advance(existing, item.context)
                                except Exception as exc:
                                    self._block(
                                        existing,
                                        "Execution failed closed after device-access resume: "
                                        f"{type(exc).__name__}: {str(exc)[:350]}",
                                    )
                                state, reason_code = self._classify_persisted_work(ticket_id)
                                classifications[ticket_id] = (
                                    state,
                                    reason_code,
                                    item.source_version,
                                    state == "eligible_now",
                                )
                            else:
                                classifications[ticket_id] = (
                                    "waiting_device_access",
                                    "active_capacity_full",
                                    item.source_version,
                                    False,
                                )
                        else:
                            reason = self._device_wait_reason(access_state, deb)
                            prior_reason = str(existing.last_reason or "").strip()
                            prior_prefix = (
                                prior_reason.split("availability=", 1)[0].strip(" ;")
                                if "availability=" in prior_reason
                                else prior_reason
                            )
                            combined_reason = (
                                f"{prior_prefix}; {reason}"
                                if prior_prefix
                                else reason
                            )
                            if combined_reason != existing.last_reason:
                                existing = self._replace(
                                    existing,
                                    last_reason=combined_reason,
                                )
                                self.store.put(existing)
                            reason_code = (
                                "drmm_access_unavailable_device_online_deb"
                                if access_state == "deb_online_drmm_offline"
                                else "endpoint_offline_corroborated_deb"
                                if access_state == "offline_corroborated"
                                else "endpoint_offline_deb_unconfirmed"
                            )
                            classifications[ticket_id] = (
                                "waiting_device_access",
                                reason_code,
                                item.source_version,
                                False,
                            )
                        continue
                    if existing.phase.startswith("waiting_recheck:"):
                        self._reconcile_ticket_status_for_phase(
                            existing,
                            item.context.get("_jason_source_status_label"),
                        )
                        if len(self.store.list_open()) < self.max_active_work_items:
                            self._update_ticket_status_verified(existing, "In Progress")
                            waiting_phase = existing.phase
                            resume_phase = waiting_phase.split(":", 1)[1]
                            waiting_since = existing.updated_at
                            resume_reason = (
                                existing.last_reason
                                if (
                                    (
                                        existing.playbook_id == BACKUPIQ_SCOPE.playbook_id
                                        and resume_phase == "backupiq_verify_reinstall"
                                    )
                                    or existing.playbook_id == LOW_DISK_SCOPE.playbook_id
                                )
                                else "Scheduled recheck due; resuming preserved work."
                            )
                            existing = self._replace(
                                existing,
                                phase=resume_phase,
                                last_reason=resume_reason,
                                updated_at=waiting_since,
                            )
                            self.store.put(existing)
                            try:
                                self._advance(existing, item.context)
                            except Exception as exc:
                                self._block(
                                    existing,
                                    "Execution failed closed after scheduled recheck resume: "
                                    f"{type(exc).__name__}: {str(exc)[:350]}",
                                )
                            state, reason_code = self._classify_persisted_work(ticket_id)
                            classifications[ticket_id] = (
                                state,
                                reason_code,
                                item.source_version,
                                state == "eligible_now",
                            )
                        else:
                            classifications[ticket_id] = (
                                "waiting_recheck",
                                "active_capacity_full",
                                item.source_version,
                                False,
                            )
                        continue
                    if existing.phase == "escalated":
                        human_review += 1
                        if existing.playbook_id == BACKUPIQ_SCOPE.playbook_id:
                            state, reason_code = (
                                "waiting_human_review",
                                "technician_review_required",
                            )
                        elif str(item.source_queue).strip().casefold() == "jason":
                            try:
                                self._handoff_to_helpdesk(existing)
                                state, reason_code = (
                                    "waiting_human_review",
                                    "technician_review_required",
                                )
                            except Exception:
                                governance_blocked += 1
                                state, reason_code = (
                                    "governance_blocked",
                                    "human_review_handoff_failed",
                                )
                        else:
                            state, reason_code = (
                                "waiting_human_review",
                                "technician_review_required",
                            )
                    elif existing.phase == "approval_pending":
                        state, reason_code = "waiting_human_review", "approval_required"
                    elif existing.phase == "blocked":
                        state, reason_code = "governance_blocked", "worker_blocked"
                    elif existing.phase == "complete":
                        state, reason_code = "not_actionable", "already_complete"
                    else:
                        state, reason_code = "eligible_now", "existing_active_work"
                    classifications[ticket_id] = (
                        state, reason_code, item.source_version, state == "eligible_now"
                    )
                    continue
                # Classify already-active technician tickets before playbook coverage.
                # These are discovery-only, not actionable admission candidates; a
                # missing playbook here is not an autonomous coverage failure.
                source_status = str(
                    item.context.get("_jason_source_status_label") or ""
                ).strip().casefold()
                if (
                    str(item.source_queue).strip().casefold() != "jason"
                    and source_status not in {"new", "emergency"}
                ):
                    classifications[ticket_id] = (
                        "not_actionable", "discovery_status_not_admissible",
                        item.source_version, False,
                    )
                    continue
                scope = self._match_scope(item.context)
                if scope is None:
                    unsupported += 1
                    unsupported_reason = self._unsupported_capability_reason(item.context)
                    classifications[ticket_id] = (
                        "unsupported_capability",
                        unsupported_reason,
                        item.source_version, False,
                    )
                    # Read-only investigation is separate from remediation admission:
                    # a technician-owned New ticket still benefits from durable
                    # evidence without being claimed, updated or requeued. The
                    # note publisher separately blocks writes to human-owned work.
                    unsupported_triage_candidates.append((item, unsupported_reason))
                    continue
                if not self._scope_is_promoted(scope):
                    governance_blocked += 1
                    classifications[ticket_id] = (
                        "governance_blocked", "playbook_not_promoted",
                        item.source_version, False,
                    )
                    # An unpromoted remediation scope is NOT a reason to skip
                    # governed read-only investigation. No playbook approval is
                    # inferred; persist what can be learned without executing it.
                    unsupported_triage_candidates.append((item, "playbook_not_promoted"))
                    continue
                if item.context.get("_jason_assigned_elsewhere") is True:
                    assigned_elsewhere += 1
                    if not self._assigned_new_ticket_is_unworked(item):
                        classifications[ticket_id] = (
                            "not_actionable", "existing_technician_activity",
                            item.source_version, False,
                        )
                        continue
                eligible.append((item, scope))
                classifications[ticket_id] = (
                    "eligible_now", "promoted_safe_branch_available",
                    item.source_version, False,
                )
            except (OperationalAutonomyError, PermissionError, TimeoutError, ConnectionError) as exc:
                # A denied/unverified action is local to this exact ticket. Do
                # not change the prior phase/job or make a second provider attempt.
                self._ticket_cycle_diagnostic(
                    "autonomy.ticket_scan_item.failed",
                    {"ticket_id": ticket_id, "error_type": type(exc).__name__},
                )
                classifications[ticket_id] = (
                    "governance_blocked", "per_ticket_reconciliation_failed",
                    item.source_version, False,
                )
                continue

        # Keep prioritization deliberately simple and auditable: urgent first,
        # then PSA priority, then already-owned work, then oldest ticket ID.
        # Endpoints already proven offline in the previous scan are deprioritized
        # so unrelated work gets first use of the bounded candidate-evaluation budget.
        # Offline state is local to the affected ticket and never consumes an active
        # work slot or the non-offline admission-attempt budget.
        prior_states = {
            int(item.resource_id): self.store.classification_state(int(item.resource_id))
            for item, _ in eligible
        }
        eligible.sort(
            key=lambda pair: (
                int(prior_states.get(int(pair[0].resource_id)) == "waiting_device_access"),
                -int(pair[0].urgent),
                -pair[0].priority,
                -int(pair[0].owned_by_jason),
                int(pair[0].resource_id),
            )
        )
        started = 0
        waiting_device = 0
        admission_attempts = 0
        candidate_evaluations = 0
        for candidate, scope in eligible:
            # Recompute occupancy after every advancement. If a ticket completes,
            # blocks, or hands off immediately, refill the freed slot during this
            # same scan rather than idling until the next cadence.
            if len(self.store.list_open()) >= self.max_active_work_items:
                break
            if admission_attempts >= self.max_admission_attempts_per_scan:
                break
            if candidate_evaluations >= self.max_candidate_evaluations_per_scan:
                break
            candidate_evaluations += 1
            try:
                if self._split_multi_device_vulscan(candidate, scope):
                    admission_attempts += 1
                    started += 1
                    classifications[int(candidate.resource_id)] = (
                        "complete",
                        "multi_device_split_complete",
                        candidate.source_version,
                        True,
                    )
                    continue
                work = self._admit(candidate, scope)
            except Exception as exc:
                message = str(exc).casefold()
                if (
                    "endpoint is not currently online" in message
                    or "drmm access unavailable while deb reports endpoint online" in message
                ):
                    waiting_device += 1
                    reason_code = (
                        "drmm_access_unavailable_device_online_deb"
                        if "drmm access unavailable while deb reports endpoint online" in message
                        else "endpoint_offline_corroborated_deb"
                        if "deb corroborated" in message
                        else "endpoint_offline_deb_unconfirmed"
                    )
                    classifications[int(candidate.resource_id)] = (
                        "waiting_device_access", reason_code,
                        candidate.source_version, False,
                    )
                    if not self._record_admission_failure_isolated(candidate, scope, exc):
                        classifications[int(candidate.resource_id)] = (
                            "governance_blocked", "admission_failure_record_denied",
                            candidate.source_version, False,
                        )
                    # Endpoint/management-path availability is local to this ticket.
                    # Defer it and keep searching for unrelated eligible work.
                    continue
                admission_attempts += 1
                classifications[int(candidate.resource_id)] = (
                    "governance_blocked", "admission_identity_or_governance_failure",
                    candidate.source_version, False,
                )
                # Non-offline admission failures consume the bounded admission
                # budget because they can involve expensive identity/governance work.
                self._record_admission_failure_isolated(candidate, scope, exc)
                continue
            admission_attempts += 1
            started += 1
            classifications[int(candidate.resource_id)] = (
                "eligible_now", "active_work", candidate.source_version, True
            )
            try:
                self._advance(work, candidate.context)
            except Exception as exc:
                self._block(
                    work,
                    f"Execution failed closed: {type(exc).__name__}: {str(exc)[:350]}",
                )
            state, reason_code = self._classify_persisted_work(work.ticket_id)
            classifications[work.ticket_id] = (
                state,
                reason_code,
                candidate.source_version,
                True,
            )

        # Always run after established playbooks, so generic evidence reads
        # cannot starve already-admitted or newly eligible remediation.
        self._triage_unsupported(unsupported_triage_candidates)

        # Keep one readable Jason Activity work log per ticket. The durable
        # local activity ledger is authoritative; unchanged consecutive state is
        # suppressed and Autotask notes are updated only through the Jason-owned
        # managed-note boundary.
        # Reviewed JSON tickets were excluded from every legacy lane above.
        # Service their persisted activity explicitly, even when not returned
        # by queue discovery, on this same worker cadence.
        registered_action_attempts = 0
        for family, adapter in (("jason_activity", self.registered_activity),
                                ("vulscan_split", self.registered_vulscan_split),
                                ("registered_ticket", self.registered_ticket_dispatcher)):
            if adapter is None:
                continue
            for ticket_id in sorted(held_ids):
                try:
                    kwargs = {
                        "candidate": registered_candidates.get(ticket_id),
                        "max_actions": max(0, self.max_active_work_items - registered_action_attempts),
                        "source_admission": self._registered_source_admission,
                    } if adapter is self.registered_ticket_dispatcher else {}
                    result = adapter.sync(work_store=self.store, ticket_id=ticket_id, **kwargs)
                    if adapter is self.registered_ticket_dispatcher and isinstance(result, Mapping):
                        registered_action_attempts += result.get("action_attempts", 0)
                    if result is not None:
                        status = (result if isinstance(result, str) else
                                  result.get("status") if isinstance(result, Mapping) else result.status)
                        self._audit_diagnostic(family + ".json.sync", {
                            "ticket_id": ticket_id, "status": status,
                            "verified_writes": getattr(result, "verified_writes", 0),
                            "recovered_writes": getattr(result, "recovered_writes", 0),
                            "source_fingerprint": getattr(result, "source_fingerprint", None),
                            **({"bindings": result.get("bindings", [])}
                               if family == "registered_ticket" and isinstance(result, Mapping) else {}),
                        })
                except Exception as exc:
                    self._audit_diagnostic(family + ".json.sync.failed", {
                        "ticket_id": ticket_id, "error_type": type(exc).__name__,
                    })
        if self._scope_is_promoted(JASON_ACTIVITY_SCOPE):
            for item in candidates:
                work = self.store.get(int(item.resource_id))
                if work is None:
                    continue
                try:
                    self._maybe_sync_jason_activity(work)
                except Exception as exc:
                    self._ticket_cycle_diagnostic(
                        "jason_activity.sync.failed",
                        {
                            "ticket_id": work.ticket_id,
                            "error_type": type(exc).__name__,
                        },
                    )

        # Derive coverage counts from the final current classifications so
        # telemetry includes existing active/waiting/handoff rows as well as new
        # admissions from this cycle.
        unsupported = sum(
            1 for state, _, _, _ in classifications.values()
            if state == "unsupported_capability"
        )
        governance_blocked = sum(
            1 for state, _, _, _ in classifications.values()
            if state == "governance_blocked"
        )
        human_review = sum(
            1 for state, _, _, _ in classifications.values()
            if state == "waiting_human_review"
        )
        waiting_device = sum(
            1 for state, _, _, _ in classifications.values()
            if state == "waiting_device_access"
        )
        assigned_elsewhere = sum(
            1 for state, reason, _, _ in classifications.values()
            if state == "not_actionable" and reason == "existing_technician_activity"
        )
        # Eligibility is an admission candidate count, not a count of
        # tickets STILL marked eligible after _advance(). A ticket can be
        # selected and immediately complete, block, or enter a waiting
        # state during this very scan. Snapshot metrics must preserve the
        # population that was eligible at scan decision time.
        eligible_count = len(eligible)

        trace = getattr(self.queue_source, "last_trace", None)
        scanned_at = datetime.now(timezone.utc).isoformat()
        self.store.record_classifications(
            [
                (ticket_id, state, reason, source_version, selected)
                for ticket_id, (state, reason, source_version, selected)
                in classifications.items()
            ],
            observed_at=scanned_at,
        )
        cycle_id = f"scan-{uuid4().hex}"
        snapshot = TicketScanSnapshot(
            cycle_id=cycle_id,
            scanned_at=scanned_at,
            pages_traversed=int(getattr(trace, "pages_traversed", 0)),
            provider_items=int(getattr(trace, "provider_items", len(candidates) + len(held_candidates))),
            duplicate_items=int(getattr(trace, "duplicate_items", 0)),
            evaluated=len(candidates) + len(held_candidates),
            eligible=eligible_count,
            unsupported=unsupported,
            governance_blocked=governance_blocked,
            assigned_elsewhere=assigned_elsewhere,
            # Observed occupancy at scan end; not admission capacity at start.
            # Some started work has already advanced into terminal/waiting.
            active_slots=len(self.store.list_open()),
            selected=started,
            waiting_device=waiting_device,
            human_review=human_review,
        )
        self.store.record_scan(snapshot)
        # Owner escalation is durable and never sends Teams from this worker.
        # Backlog gets one event per ticket/disposition without consuming a
        # remediation slot or interfering with the verified scan heartbeat.
        try:
            self._enqueue_owner_attention(candidates, classifications)
        except Exception as exc:
            if self.audit is not None:
                self._audit_diagnostic("ticket_owner_attention_enqueue_failed", {
                    "error_type": type(exc).__name__,
                })
        self._emit_scan_reflection(snapshot)

    _OWNER_ATTENTION_STATES = frozenset({
        "unsupported_capability", "governance_blocked", "waiting_human_review",
        "waiting_device_access",
    })
    _OWNER_ATTENTION_DEPENDENCIES = frozenset({
        "patch_approval_pending", "client_notification_authority_pending",
        "active_capacity_full",
    })
    _OWNER_ACTION_BY_REASON = {
        "retained_job_requires_review": (
            "Technician: verify the retained provider job outcome before any retry."
        ),
        "per_ticket_reconciliation_failed": (
            "Technician: review the denied or unverified ticket status transition; "
            "the worker preserved its existing lifecycle."
        ),
        "no_applicable_promoted_playbook": (
            "Technician: identify the issue and approve an applicable playbook "
            "or take ownership of the investigation."
        ),
        "windows_licensing_diagnostics_candidate": (
            "Technician: check Windows activation and licensing entitlement; "
            "approve a governed diagnostic playbook before remediation."
        ),
        "playbook_not_promoted": (
            "Owner: review and explicitly promote the exact applicable playbook "
            "before autonomous remediation."
        ),
        "backupiq_queue_normalization_failed": (
            "Technician: verify Autotask queue permissions and correct the "
            "failed governed BackupIQ queue association."
        ),
        "worker_blocked": (
            "Technician: review Jason's persisted block and resolve the exact "
            "identity, evidence, provider, or permission failure."
        ),
        "human_review_handoff_failed": (
            "Technician: verify the required Human Review ticket handoff "
            "and Autotask update authority."
        ),
        "admission_identity_or_governance_failure": (
            "Technician: verify the ticket/company/device identity and "
            "governed execution permission."
        ),
        "technician_review_required": (
            "Technician: review Jason's existing handoff and choose the next "
            "safe action or request missing client information."
        ),
        "approval_required": (
            "Owner: review the exact pending governed action and explicitly "
            "approve or reject it."
        ),
        "endpoint_offline_corroborated_deb": (
            "Technician: confirm endpoint availability or wait for reconnection; "
            "Jason will retry the existing playbook after exact access returns."
        ),
        "endpoint_offline_deb_unconfirmed": (
            "Technician: verify the device/backup reporting path and access; "
            "no endpoint action was attempted."
        ),
        "drmm_access_unavailable_device_online_deb": (
            "Technician: restore Datto RMM device access; backup evidence alone "
            "does not grant remote action permission."
        ),
        "patch_approval_pending": (
            "Owner: approve or defer the exact outstanding VulScan KBs; "
            "no patch approval is granted by this message."
        ),
        "client_notification_authority_pending": (
            "Owner: review the required client notification authority or "
            "assign a technician for the customer communication."
        ),
        "active_capacity_full": (
            "No new permission required: Jason must admit this work when an "
            "active remediation slot opens. Technician may reprioritize."
        ),
    }

    def _enqueue_owner_attention(
        self,
        candidates: Sequence[Any],
        classifications: Mapping[int, tuple[str, str, str | None, bool]],
    ) -> None:
        if self.completion_notifier is None:
            return
        for candidate in candidates:
            ticket_id = int(candidate.resource_id)
            disposition = classifications.get(ticket_id)
            if disposition is None:
                continue
            state, reason_code = disposition[0], disposition[1]
            # Scheduled deferral is intentional, not fresh evidence of an
            # endpoint failure or a reason to generate a new owner alert.
            if reason_code == "waiting_device_recheck_deferred":
                continue
            if (
                state not in self._OWNER_ATTENTION_STATES
                and not (
                    state == "waiting_dependency"
                    and reason_code in self._OWNER_ATTENTION_DEPENDENCIES
                )
            ):
                continue
            ticket = candidate.context
            number = str(ticket.get("ticketNumber") or "").strip()
            title = " ".join(str(ticket.get("title") or "").split())
            if not number or not title:
                # Unknown source identity is a scan defect, not permission to
                # construct a misleading Teams card with invented ticket IDs.
                continue
            try:
                company_id = int(ticket.get("companyID") or 0)
            except (TypeError, ValueError):
                company_id = 0
            client_name = " ".join(str(
                ticket.get("companyName") or ticket.get("_jason_company_name") or ""
            ).split())
            client = (
                client_name[:75]
                if client_name else
                "Autotask company #" + str(company_id)
                if company_id > 0 else "Not verified"
            )
            work = self.store.get(ticket_id)
            try:
                ci_id = int(ticket.get("configurationItemID") or 0)
            except (TypeError, ValueError):
                ci_id = 0
            device = (
                str(work.hostname)[:75]
                if work is not None and work.hostname else
                "CI #" + str(ci_id) if ci_id > 0 else "Unlinked"
            )
            triage = (
                self.store.unsupported_triage(ticket_id)
                if state == "unsupported_capability" else None
            )
            if (triage is not None and
                    str(triage.get("source_version") or "") !=
                    str(disposition[2] or "")):
                triage = None  # never present previous-version triage as current
            checked = (
                "governed read-only triage: " +
                str(triage.get("state") or "unverified")[:45]
                if triage is not None else
                "Autotask queue, status and promoted-playbook assessment"
            )
            summary = (
                f"Ticket {number}; Client {client}; Device {device}; "
                f"State {state}; Reason {reason_code}; Checked {checked}."
            )
            next_step = (
                str(triage.get("next_step") or "").strip()
                if triage is not None else ""
            )
            owner_action = (
                next_step
                or self._OWNER_ACTION_BY_REASON.get(
                    reason_code,
                    "Technician: review the exact ticket and Jason decision; "
                    "supply missing evidence or authorized next action.",
                )
            )
            note_title = f"Teams - Owner Action - {state} - {reason_code}"
            fingerprint = hashlib.sha256(
                f"owner-action-v1|{ticket_id}|{state}|{reason_code}".encode()
            ).hexdigest()
            try:
                self.store.queue_teams_notification(
                    ticket_id=ticket_id,
                    playbook_id=(
                        work.playbook_id if work is not None
                        else "canonical_ticket_assessment"
                    ),
                    note_title=note_title, fingerprint=fingerprint,
                    event_type="work_blocked",
                    arguments={
                        "work_id": number[:80],
                        "work_title": title[:180],
                        "summary": summary[:400],
                        "owner_action": owner_action[:300],
                    },
                    now=datetime.now(timezone.utc),
                )
            except Exception as exc:
                if self.audit is not None:
                    self._audit_diagnostic(
                        "ticket_owner_attention_enqueue_failed",
                        {"ticket_id": ticket_id, "error_type": type(exc).__name__},
                    )

    def _triage_unsupported(self, candidates: Sequence[tuple[Any, str]]) -> None:
        """Bounded diagnosis only; zero provider writes, claims or resolutions."""
        now = datetime.now(timezone.utc)
        order = sorted(
            candidates,
            key=lambda pair: (
                -int(pair[0].urgent),
                -int(pair[0].priority),
                # Preserve fair intake service when a technician already owns
                # a ticket: both are investigated, but unowned work is first
                # at the same urgency/priority.
                int(pair[0].context.get("_jason_assigned_elsewhere") is True),
                int(pair[0].resource_id),
            ),
        )
        attempted = 0
        note_attempted = 0
        # AOT's two-active-ticket limit controls mutations/remediation.
        # Read-only evidence collection has its own bounded scan budget.
        # Note publication remains separately capped at two per scan.
        max_note_attempts = 2
        for candidate, unsupported_reason in order:
            if attempted >= self.max_unsupported_triage_per_scan:
                break
            ticket_id = int(candidate.resource_id)
            version = str(candidate.source_version or "").strip() or None
            previous = self.store.unsupported_triage(ticket_id)
            if (
                previous is not None
                and previous.get("source_version") == version
                and isinstance(previous.get("evidence"), Mapping)
                and previous["evidence"].get("triage_logic_version")
                == UNSUPPORTED_TRIAGE_LOGIC_VERSION
            ):
                try:
                    due = datetime.fromisoformat(str(previous["next_due_at"]))
                    if due.tzinfo is not None and due > now:
                        if note_attempted < max_note_attempts:
                            if self._maybe_publish_unsupported_triage_note(
                                candidate, previous, now=now,
                            ):
                                note_attempted += 1
                        continue
                except (TypeError, ValueError):
                    pass
            attempted += 1
            title = str(candidate.context.get("title") or "")
            category = unsupported_triage_category(
                title, unsupported_reason, str(candidate.context.get("description") or ""),
            )
            prior_attempts = int(previous.get("attempts") or 0) if previous else 0
            attempts = prior_attempts + 1
            error = None
            try:
                ci = candidate.context.get("configurationItemID")
                result = gather_unsupported_triage(
                    ticket_id=ticket_id,
                    company_id=int(candidate.context.get("companyID") or 0),
                    configuration_item_id=(int(ci) if ci not in (None, "", 0, "0") else None),
                    ticket_snapshot=candidate.context,
                    title=title,
                    unsupported_reason=unsupported_reason,
                    read=self._triage_read_data,
                )
                state = result.state
                category = result.category
                evidence = {
                    "triage_logic_version": UNSUPPORTED_TRIAGE_LOGIC_VERSION,
                    "read_only_investigation": True,
                    "admission_reason": unsupported_reason,
                    **result.evidence,
                }
                next_step = result.next_step
                if unsupported_reason == "playbook_not_promoted":
                    evidence["remediation_promotion_required"] = True
                    if state in {"needs_playbook_review", "read_only_assessed"}:
                        state = "needs_playbook_promotion"
                    next_step = (
                        "A matching remediation playbook exists but has not "
                        "received exact governed promotion. Read-only evidence "
                        "collection may continue; do not execute or claim work. "
                        + next_step
                    )
                attempts = 0
                hours = (24 if state == "read_only_assessed" else
                         4 if state == "needs_playbook_promotion" else
                         4 if state in {"needs_device_identity", "needs_company_identity"} else
                         0.25 if state == "waiting_device_access" else 1)
                next_due = now + timedelta(hours=hours)
            except Exception as exc:
                # Never retain untrusted provider exception messages or data.
                # Persist a durable outcome and allow later tickets to proceed.
                error = type(exc).__name__
                code = str(exc).upper()
                company_identity_codes = {
                    "TICKET_READBACK_MISMATCH", "TICKET_COMPANY_MISMATCH",
                    "CONTACT_IDENTITY_UNVERIFIED",
                }
                device_identity_codes = {
                    "TICKET_CI_MISMATCH", "CONFIGURATION_IDENTITY_UNVERIFIED",
                    "ENDPOINT_IDENTITY_MISMATCH", "ENDPOINT_HOSTNAME_MISMATCH",
                }
                if type(exc) is ValueError and code in company_identity_codes:
                    state = "needs_company_identity"
                    next_step = (
                        "Conflicting ticket/customer/contact identity evidence; "
                        "technician must verify company and contact before user-scoped reads."
                    )
                    next_due = now + timedelta(hours=4)
                elif type(exc) is ValueError and code in device_identity_codes:
                    state = "needs_device_identity"
                    next_step = (
                        "Conflicting authoritative CI/endpoint evidence; "
                        "technician must verify identity before any device read."
                    )
                    next_due = now + timedelta(hours=4)
                elif "INFORMATION_RELEASE_DENIED" in code or "AUTHORIZATION" in code:
                    state = "governance_blocked"
                    next_step = (
                        "Owner must resolve governed read authorization; "
                        "the worker did not bypass the denied capability."
                    )
                    next_due = now + timedelta(hours=24)
                elif attempts >= 3:
                    state = "needs_human_review"
                    next_step = (
                        "Three or more consecutive governed diagnostic attempts failed; "
                        "a technician must review the provider evidence path."
                    )
                    next_due = now + timedelta(hours=4)
                else:
                    state = "read_failed_retry"
                    next_step = (
                        "Governed evidence read failed; bounded retry is scheduled."
                    )
                    next_due = now + timedelta(minutes=min(60, 5 * 2 ** min(attempts - 1, 4)))
                evidence = {
                    "ticket_id": ticket_id,
                    "triage_logic_version": UNSUPPORTED_TRIAGE_LOGIC_VERSION,
                }
            # Always stage a bounded technician note draft in durable evidence,
            # even before autonomous write permission is independently promoted.
            # Never send raw ticket descriptions, RMM output or credentials.
            evidence["note_draft"] = render_triage_note(
                ticket_number=str(candidate.context.get("ticketNumber") or ""),
                state=state, category=category, evidence=evidence,
                next_step=next_step,
            )
            self.store.record_unsupported_triage(
                ticket_id=ticket_id,
                ticket_number=str(candidate.context.get("ticketNumber") or ticket_id),
                source_version=version,
                category=category,
                state=state,
                evidence=evidence,
                next_step=next_step,
                attempts=attempts,
                checked_at=now.isoformat(),
                next_due_at=next_due.isoformat(),
                last_error=error,
            )
            stored = self.store.unsupported_triage(ticket_id)
            if stored is not None and note_attempted < max_note_attempts:
                if self._maybe_publish_unsupported_triage_note(
                    candidate, stored, now=now,
                ):
                    note_attempted += 1
            self._audit_diagnostic(
                "autonomy.unsupported_ticket.readonly_triage",
                {"ticket_id": ticket_id, "state": state, "category": category,
                 "attempts": attempts, "last_error_type": error},
            )

    def _maybe_publish_unsupported_triage_note(
        self, candidate, record: Mapping[str, Any], *, now: datetime,
    ) -> bool:
        """Internal note only after separate exact owner promotion and readback.

        A failed write never changes the diagnostic state, never gets treated
        as success, and is retried with a bounded durable backoff.
        """
        if not self._scope_is_promoted(UNSUPPORTED_TRIAGE_NOTE_SCOPE):
            return False
        if candidate.context.get("_jason_assigned_elsewhere") is True:
            return False
        ticket_id = int(candidate.resource_id)
        if ticket_id not in self.triage_note_pilot_ticket_ids:
            return False
        # Source-version binding: do not publish a stale draft after a human
        # or another worker has changed the Autotask ticket.
        record_version = str(record.get("source_version") or "").strip()
        current_version = str(candidate.source_version or "").strip()
        if not current_version or record_version != current_version:
            return False
        if (
            str(record.get("ticket_number") or "").strip()
            != str(candidate.context.get("ticketNumber") or "").strip()
        ):
            return False
        evidence = record.get("evidence")
        if not isinstance(evidence, Mapping) or evidence.get("company_verified") is not True:
            return False
        # Do not publish transient read errors. Document them only after
        # repeated failures have been classified for human review.
        state = str(record.get("state") or "")
        if state in {"read_failed_retry", "governance_blocked"}:
            return False
        body = evidence.get("note_draft")
        if not isinstance(body, str) or not body.startswith("JASON READ-ONLY INVESTIGATION"):
            return False
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if self.store.last_note_fingerprint(
            ticket_id, UNSUPPORTED_TRIAGE_NOTE_SCOPE.playbook_id, TRIAGE_NOTE_TITLE,
        ) == digest:
            # A later separate handoff promotion must resume already-verified
            # note work; do not require a new note mutation to trigger it.
            return self._maybe_handoff_unsupported_ticket(
                candidate, state=state, body=body, note_fingerprint=digest, now=now,
            )
        prior = self.store.unsupported_note_delivery(ticket_id)
        if prior is not None and str(prior.get("fingerprint")) == digest:
            try:
                retry_at = datetime.fromisoformat(str(prior["next_due_at"]))
                if retry_at.tzinfo is not None and retry_at > now:
                    return False
            except (TypeError, ValueError):
                pass
        attempts = (
            int(prior["attempts"]) + 1
            if prior is not None and str(prior.get("fingerprint")) == digest else 1
        )
        try:
            notes = self._read_data(
                "service.ticket.notes.search", {"ticket_id": ticket_id},
            ).get("items")
            if not isinstance(notes, list):
                raise OperationalAutonomyError("triage notes readback missing")
            existing = exact_named_note(notes, title=TRIAGE_NOTE_TITLE)
            if existing is not None and str(existing.get("description") or "") != body:
                # Reject same-title collisions and human edits. Never claim
                # ownership of a note the worker did not previously verify.
                known_fingerprint = self.store.last_note_fingerprint(
                    ticket_id, UNSUPPORTED_TRIAGE_NOTE_SCOPE.playbook_id,
                    TRIAGE_NOTE_TITLE,
                )
                if not known_fingerprint:
                    raise OperationalAutonomyError("triage managed note ownership not proven")
                current_body = str(existing.get("description") or "")
                if hashlib.sha256(current_body.encode("utf-8")).hexdigest() != known_fingerprint:
                    raise OperationalAutonomyError("triage managed note modified externally")
            if existing is None or str(existing.get("description") or "") != body:
                mutation = managed_note_mutation(
                    ticket_id=ticket_id, title=TRIAGE_NOTE_TITLE,
                    body=body, notes=notes,
                )
                self.actions.execute(
                    UNSUPPORTED_TRIAGE_NOTE_SCOPE,
                    mutation.capability, {"payload": dict(mutation.payload)},
                )
                # This is an actual provider mutation: never mark it complete
                # on an action response alone.
                after = self._read_data(
                    "service.ticket.notes.search", {"ticket_id": ticket_id},
                ).get("items")
                if not isinstance(after, list):
                    raise OperationalAutonomyError("triage note readback missing")
                existing = exact_named_note(after, title=TRIAGE_NOTE_TITLE)
                if existing is None or str(existing.get("description") or "") != body:
                    raise OperationalAutonomyError("triage note readback not verified")
            # The diagnostic note is independently complete once its provider
            # readback matches; a later distinct handoff may retry without
            # creating or updating the note again.
            self.store.remember_note_fingerprint(
                ticket_id, UNSUPPORTED_TRIAGE_NOTE_SCOPE.playbook_id,
                TRIAGE_NOTE_TITLE, digest,
            )
            self.store.record_unsupported_note_delivery(
                ticket_id=ticket_id, fingerprint=digest, attempts=0,
                next_due_at=(now + timedelta(days=365)).isoformat(),
                last_error=None,
            )
            self._audit_diagnostic(
                "autonomy.unsupported_ticket.internal_note.verified",
                {"ticket_id": ticket_id, "state": state},
            )
            self._maybe_handoff_unsupported_ticket(
                candidate, state=state, body=body, note_fingerprint=digest, now=now,
            )
        except Exception as exc:
            self.store.record_unsupported_note_delivery(
                ticket_id=ticket_id, fingerprint=digest, attempts=attempts,
                next_due_at=(now + timedelta(minutes=min(60, 5 * 2 ** min(attempts - 1, 4)))).isoformat(),
                last_error=type(exc).__name__,
            )
            self._audit_diagnostic(
                "autonomy.unsupported_ticket.internal_note.pending",
                {"ticket_id": ticket_id, "attempts": attempts,
                 "error_type": type(exc).__name__},
            )
        # This result counts against the bounded, per-scan mutation budget.
        return True

    def _maybe_handoff_unsupported_ticket(
        self, candidate, *, state: str, body: str,
        note_fingerprint: str, now: datetime,
    ) -> bool:
        """Independent, idempotent, owner-promoted ticket handoff.

        Authorization or evidence failures are durable, never hidden under a
        successful note publication. Provider status must be verified before
        the handoff is counted.
        """
        if state not in UNSUPPORTED_TRIAGE_HANDOFF_STATES:
            return False
        ticket_id = int(candidate.resource_id)
        if ticket_id not in self.triage_note_pilot_ticket_ids:
            return False
        if not candidate.owned_by_jason or str(candidate.source_queue).strip().casefold() != "jason":
            return False
        # A Waiting Customer / On Hold / Waiting Device Access ticket already
        # has a dependency. Never overwrite that lifecycle just because an
        # earlier read-only assessment has no autonomous resolution branch.
        # Unknown source status must fail closed rather than infer readiness.
        current_status = str(
            candidate.context.get("_jason_source_status_label") or ""
        ).strip().casefold()
        if current_status not in {"new", "in progress"}:
            return False
        if not self._scope_is_promoted(UNSUPPORTED_TRIAGE_HANDOFF_SCOPE):
            return False
        previous = self.store.unsupported_handoff_delivery(ticket_id)
        if previous is not None and previous.get("note_fingerprint") == note_fingerprint:
            if previous.get("state") in {"verified", "needs_human_review"}:
                # A terminal failed handoff needs technician intervention, not
                # another unattended queue mutation attempt.
                return False
            try:
                due = datetime.fromisoformat(str(previous["next_due_at"]))
                if due.tzinfo is not None and due > now:
                    return False
            except (TypeError, ValueError):
                pass
        attempts = (
            int(previous["attempts"]) + 1
            if previous is not None and previous.get("note_fingerprint") == note_fingerprint
            else 1
        )
        try:
            # The queue snapshot may predate a technician move or assignment.
            # Re-read the exact ticket through existing governed read authority
            # immediately before writing; do not overwrite newer human work.
            current = self._read_data("service.ticket.search", {
                "resource_id": ticket_id, "page_size": 2,
            }).get("items")
            if not isinstance(current, list) or len(current) != 1 or not isinstance(current[0], Mapping):
                raise OperationalAutonomyError("handoff exact ticket pre-read unavailable")
            live_ticket = current[0]
            if live_ticket.get("id") != ticket_id or any(
                field not in candidate.context or field not in live_ticket
                or candidate.context[field] != live_ticket[field]
                for field in ("companyID", "queueID", "status", "assignedResourceID")
            ):
                raise OperationalAutonomyError("handoff ticket scope/ownership/status changed")
            # Always verify the current Autotask note before any queue/status
            # write, even if the local fingerprint was previously persisted.
            notes = self._read_data("service.ticket.notes.search", {"ticket_id": ticket_id}).get("items")
            if not isinstance(notes, list):
                raise OperationalAutonomyError("handoff current notes readback missing")
            managed = exact_named_note(notes, title=TRIAGE_NOTE_TITLE)
            if managed is None or str(managed.get("description") or "") != body:
                raise OperationalAutonomyError("handoff note no longer matches verified evidence")
            result = self.actions.execute(
                UNSUPPORTED_TRIAGE_HANDOFF_SCOPE,
                "service.ticket.update",
                {"payload": {
                    "id": ticket_id, "queueID": "Help Desk I", "status": "Human Review",
                }},
            )
            data = self._action_data(result)
            verification = data.get("jasonVerification")
            fields = verification.get("verifiedFields") if isinstance(verification, Mapping) else None
            if not (
                isinstance(verification, Mapping)
                and verification.get("readbackVerified") is True
                and isinstance(fields, Sequence)
                and not isinstance(fields, (str, bytes))
                and {"queueID", "status"}.issubset({str(field) for field in fields})
            ):
                raise OperationalAutonomyError("handoff queue/status readback not verified")
            self.store.record_unsupported_handoff_delivery(
                ticket_id=ticket_id, note_fingerprint=note_fingerprint,
                state="verified", attempts=0,
                next_due_at=(now + timedelta(days=365)).isoformat(),
                last_error=None,
            )
            self._audit_diagnostic(
                "autonomy.unsupported_ticket.human_review.verified",
                {"ticket_id": ticket_id, "state": state},
            )
        except Exception as exc:
            self.store.record_unsupported_handoff_delivery(
                ticket_id=ticket_id, note_fingerprint=note_fingerprint,
                state="retry_pending" if attempts < 3 else "needs_human_review",
                attempts=attempts,
                next_due_at=(now + timedelta(minutes=min(60, 5 * 2 ** min(attempts - 1, 4)))).isoformat(),
                last_error=type(exc).__name__,
            )
            self._audit_diagnostic(
                "autonomy.unsupported_ticket.human_review.pending",
                {"ticket_id": ticket_id, "attempts": attempts,
                 "error_type": type(exc).__name__},
            )
        return True

    def _emit_scan_reflection(self, snapshot: TicketScanSnapshot) -> None:
        if self.audit is None:
            return
        warnings: list[str] = []
        if snapshot.unsupported:
            warnings.append("worker_unsupported_capability_present")
        if snapshot.governance_blocked:
            warnings.append("worker_governance_blocked_present")
        self.audit.append(
            "orchestration.capability.completed",
            {
                "execution_id": snapshot.cycle_id,
                "correlation_id": snapshot.cycle_id,
                "organization_id": "aot",
                "principal_id": "jason-autonomy-worker",
                "capability_name": "autonomy.ticket.worker.scan",
                "stage": "completed",
                "provider_id": "autotask",
                "status": "completed",
                "reflection_normalized_intent": "scan_approved_open_ticket_scope",
                "reflection_selector_strategy": "open_status_queue_scoped_pagination",
                "reflection_requested_result_scope": "full",
                "reflection_result_count": snapshot.evaluated,
                "reflection_candidate_count": snapshot.eligible,
                "reflection_provider_call_count": snapshot.pages_traversed,
                "reflection_pagination_count": snapshot.pages_traversed,
                "reflection_evidence_item_count": snapshot.provider_items,
                "reflection_warning_codes": warnings,
            },
        )

    def _endpoint_is_online(self, device_uid: str) -> bool:
        try:
            endpoint = self._read_record(
                "endpoint.device.read", {"resource_id": device_uid}
            )
        except Exception:
            return False
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        if endpoint_uid != device_uid:
            return False
        return endpoint.get("online") is True

    def _pause_active_work_if_endpoint_offline(self, work: OperationalWork, candidate) -> bool:
        # BackupIQ owns its full dual-source branch separately.
        if work.playbook_id == BACKUPIQ_SCOPE.playbook_id:
            return False
        if not work.job_uid:
            return False
        if work.phase.startswith("waiting_device_access:"):
            return True

        try:
            access_state, deb = self._device_access_state(work)
        except Exception:
            return False

        if access_state == "drmm_online":
            return False
        if access_state == "deb_online_drmm_offline":
            # A job is already dispatched. DEB proves the machine is alive, so
            # polling the existing provider job is safe and does not redispatch.
            self._document_deb_drmm_conflict(work, deb)
            return False

        scope = self._scope_for_work(work)
        status_label = str(
            candidate.context.get("_jason_source_status_label") or ""
        ).strip()
        if status_label.casefold() != "waiting device access":
            self.actions.execute(
                scope,
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "status": "Waiting Device Access",
                    }
                },
            )
        self.store.put(
            self._replace(
                work,
                phase=f"waiting_device_access:{work.phase}",
                last_reason=self._device_wait_reason(access_state, deb),
            )
        )
        return True

    @staticmethod
    def _block_is_retryable(work: OperationalWork) -> bool:
        reason = str(work.last_reason or "").casefold()
        return any(
            token in reason
            for token in (
                "governed read failed",
                "database is locked",
                "execution_plan_authorization_rejected",
                "datto_component_autonomy_requires_standing_safe",
                "provider_http_status_500",
                "provider_http_status_502",
                "provider_http_status_503",
                "provider_http_status_504",
                "autotask ci and drmm hostname do not match",
                "autotask ci rmm hostname and drmm hostname do not match",
                "same-company configuration and datto hostname do not match",
            )
        )

    def _recoverable_block_retry_due(self, work: OperationalWork) -> bool:
        if not self._block_is_retryable(work):
            return False
        updated = self._parse_iso_timestamp(work.updated_at)
        if updated is None:
            return False
        age = (datetime.now(timezone.utc) - updated).total_seconds()
        return age >= RECOVERABLE_BLOCK_RETRY_SECONDS

    def _synchronize_blocked_ticket_lifecycle(self, work: OperationalWork, candidate) -> None:
        current_queue = str(candidate.source_queue or "").strip().casefold()
        origin_queue = str(work.source_queue or "").strip().casefold()
        # Do not override a human/workflow move made after Jason persisted the
        # block. Automatic disposition is limited to the original intake queue
        # or Jason's own claimed-work queue.
        if current_queue not in {origin_queue, "jason"}:
            return
        status_label = str(
            candidate.context.get("_jason_source_status_label") or ""
        ).strip()
        if self._block_is_retryable(work):
            if status_label.casefold() != "on hold":
                self._update_ticket_status_verified(work, "On Hold")
            return

        self._write_note(
            work,
            (
                "Jason cannot safely continue this ticket automatically. "
                f"Blocker: {work.last_reason}. "
                "The ticket is being routed to Help Desk I for technician review "
                "instead of remaining in an intake queue with a misleading active/new state."
            ),
            "Jason - Human Review Required",
        )
        self._handoff_to_helpdesk(work, status="Human Review")
        self.store.put(
            self._replace(
                work,
                phase="escalated",
                last_reason=work.last_reason,
            )
        )

    def _classify_persisted_work(self, ticket_id: int) -> tuple[str, str]:
        current = self.store.get(ticket_id)
        if current is None:
            return "eligible_now", "active_work"
        if current.phase == "escalated":
            return "waiting_human_review", "technician_review_required"
        if current.phase == "approval_pending":
            return "waiting_human_review", "approval_required"
        if current.phase == "waiting_patch_approval":
            return "waiting_dependency", "patch_approval_pending"
        if current.phase == "waiting_patch_window":
            return "waiting_dependency", "patch_window_pending"
        if current.phase == "waiting_client_notification_authority":
            return "waiting_dependency", "client_notification_authority_pending"
        if current.phase == "blocked":
            return "governance_blocked", "worker_blocked"
        if current.phase == "complete":
            return "not_actionable", "already_complete"
        if current.phase.startswith("waiting_device_access:"):
            reason = str(current.last_reason or "")
            if "availability=deb_online_drmm_offline" in reason:
                return (
                    "waiting_device_access",
                    "drmm_access_unavailable_device_online_deb",
                )
            if "availability=offline_corroborated" in reason:
                return "waiting_device_access", "endpoint_offline_corroborated_deb"
            return "waiting_device_access", "endpoint_offline_deb_unconfirmed"
        if current.phase.startswith("waiting_recheck:"):
            return "waiting_recheck", "scheduled_recheck"
        return "eligible_now", "active_work"

    @staticmethod
    def _is_health_only_edr_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "antivirus status" in title
            and "security threat detected" not in title
        )

    @staticmethod
    def _is_dns_agent_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return "dns agent" in title or "dnsfilter" in title

    @staticmethod
    def _is_security_log_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return "security log unreadable" in title

    @staticmethod
    def _is_post_error_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "power-on-self-test" in title
            or "post errors occurred" in title
        )

    @staticmethod
    def _is_unexpected_shutdown_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "previous system shutdown" in title
            and "unexpected" in title
        )

    @staticmethod
    def _is_backupiq_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return title.startswith("backupiq:") and "backup" in title

    def _normalize_backupiq_queue(self, candidate) -> None:
        output = self.actions.execute(
            BACKUPIQ_SCOPE,
            "service.ticket.update",
            {
                "payload": {
                    "id": int(candidate.resource_id),
                    "queueID": "Jason",
                }
            },
        )
        verification = self._action_data(output).get("jasonVerification")
        verified_fields = (
            verification.get("verifiedFields")
            if isinstance(verification, Mapping)
            else None
        )
        if not (
            isinstance(verification, Mapping)
            and verification.get("readbackVerified") is True
            and isinstance(verified_fields, Sequence)
            and not isinstance(verified_fields, (str, bytes))
            and "queueID" in {str(value) for value in verified_fields}
        ):
            raise OperationalAutonomyError(
                "BackupIQ queue normalization readback did not verify queueID"
            )

    @staticmethod
    def _is_low_disk_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "low disk space" in title
            or "critical low disk space" in title
            or "hard disk full" in title
            or (
                "drive has" in title
                and "used out of" in title
                and "% used" in title
            )
        )

    @staticmethod
    def _is_vulscan_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "vulnerability detected by vulscan" in title
            or "missing critical security patch" in title
        )

    @staticmethod
    def _vulscan_affected_nodes(ticket: Mapping[str, Any]) -> tuple[str, ...]:
        description = str(ticket.get("description") or "")
        match = re.search(r"Affected Nodes:\s*(.+)", description, flags=re.IGNORECASE | re.DOTALL)
        if match is None:
            return ()
        material = match.group(1)
        nodes = []
        for node in re.findall(
            r"(?:Discovery Agent\s+)?([A-Za-z0-9_.-]+)\s*\([^)]*\)",
            material,
            flags=re.IGNORECASE,
        ):
            normalized = str(node).strip()
            if normalized and normalized.casefold() not in {value.casefold() for value in nodes}:
                nodes.append(normalized)
        return tuple(nodes)

    def _resolve_vulscan_split_target(
        self,
        *,
        company_id: int,
        hostname: str,
        source_title: str,
        source_description: str,
    ) -> TicketSplitTarget:
        data = self._read_data(
            "service.configuration.search",
            {"company_id": company_id, "name": hostname, "page_size": 25},
        )
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            raise OperationalAutonomyError("VulScan split configuration search returned invalid items")
        matches = [
            item
            for item in raw_items
            if isinstance(item, Mapping)
            and item.get("isActive") is True
            and self._company_id(item.get("companyID")) == company_id
            and str(
                item.get("rmmDeviceAuditHostname")
                or item.get("referenceTitle")
                or ""
            ).strip().casefold() == hostname.casefold()
            and str(item.get("referenceNumber") or "").strip()
        ]
        unique = {int(item.get("id")): item for item in matches if item.get("id")}
        if len(unique) != 1:
            raise OperationalAutonomyError(
                f"VulScan split target {hostname!r} did not resolve to exactly one active same-company CI"
            )
        ci = next(iter(unique.values()))
        ci_id = self._positive_int(ci.get("id"), "configuration item id")
        device_uid = str(ci.get("referenceNumber") or "").strip()
        endpoint = self._read_record(
            "endpoint.device.read",
            {"resource_id": device_uid},
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != device_uid:
            raise OperationalAutonomyError(
                f"VulScan split target {hostname!r} failed exact DRMM UID readback"
            )
        if endpoint_hostname.casefold() != hostname.casefold():
            raise OperationalAutonomyError(
                f"VulScan split target {hostname!r} failed DRMM hostname readback"
            )
        child_title = f"{source_title} - {hostname}"
        child_description = (
            f"Target device: {hostname}\n"
            f"Target Datto UID: {device_uid}\n\n"
            f"Original VulScan finding:\n{source_description.strip()}"
        )
        return TicketSplitTarget(
            target_key=device_uid,
            title=child_title,
            description=child_description,
            configuration_item_id=ci_id,
        )

    def _split_multi_device_vulscan(self, candidate, scope: PlaybookScope) -> bool:
        if scope.playbook_id != VULSCAN_SCOPE.playbook_id:
            return False
        if TicketSplitExecutor.is_split_child_description(
                str(candidate.context.get("description") or "")):
            return False
        nodes = self._vulscan_affected_nodes(candidate.context)
        if len(nodes) < 2:
            return False
        if self.ticket_splitter is None:
            raise OperationalAutonomyError("ticket split runtime is unavailable")
        if not self._scope_is_promoted(VULSCAN_SPLIT_SCOPE):
            raise OperationalAutonomyError("multi-device VulScan split scope is not promoted")

        ticket = candidate.context
        source_ticket_id = self._positive_int(ticket.get("id"), "ticket id")
        source_ticket_number = str(
            ticket.get("ticketNumber")
            or ticket.get("ticket_number")
            or source_ticket_id
        ).strip()
        company_id = self._company_id(ticket.get("companyID"))
        if company_id <= 0:
            raise OperationalAutonomyError("multi-device VulScan split requires a client company")
        source_title = str(ticket.get("title") or "").strip()
        source_description = str(ticket.get("description") or "").strip()
        targets = tuple(
            self._resolve_vulscan_split_target(
                company_id=company_id,
                hostname=hostname,
                source_title=source_title,
                source_description=source_description,
            )
            for hostname in nodes
        )

        # Claim the source before performing a composite write so the PSA visibly
        # reflects that Jason is processing the alert.
        claim = self.actions.execute(
            VULSCAN_SPLIT_SCOPE,
            "service.ticket.update",
            {
                "payload": {
                    "id": source_ticket_id,
                    "queueID": "Jason",
                    "status": "In Progress",
                    "billingCodeID": "Remote Support",
                }
            },
        )
        verification = self._action_data(claim).get("jasonVerification")
        if not (
            isinstance(verification, Mapping)
            and verification.get("readbackVerified") is True
        ):
            raise OperationalAutonomyError("VulScan split source claim was not verified")

        result = self.ticket_splitter.execute(
            scope=VULSCAN_SPLIT_SCOPE,
            request=TicketSplitRequest(
                source_ticket_id=source_ticket_id,
                source_ticket_number=source_ticket_number,
                company_id=company_id,
                queue_id="Jason",
                priority=self._positive_int(ticket.get("priority") or 1, "priority"),
                status="New",
                issue_type=(
                    self._positive_int(ticket.get("issueType"), "issueType")
                    if ticket.get("issueType") not in (None, "", 0, "0")
                    else None
                ),
                sub_issue_type=(
                    self._positive_int(ticket.get("subIssueType"), "subIssueType")
                    if ticket.get("subIssueType") not in (None, "", 0, "0")
                    else None
                ),
                ticket_type=(
                    self._positive_int(ticket.get("ticketType"), "ticketType")
                    if ticket.get("ticketType") not in (None, "", 0, "0")
                    else None
                ),
                targets=targets,
            ),
        )
        child_summary = ", ".join(
            f"{target.title.rsplit(' - ', 1)[-1]} -> ticket {child.child_ticket_id}"
            for target, child in zip(targets, result.children)
        )
        self.actions.execute(
            VULSCAN_SPLIT_SCOPE,
            "service.ticket.note.create",
            {
                "payload": {
                    "ticketID": source_ticket_id,
                    "title": "Jason - Multi-device VulScan Split",
                    "description": (
                        f"Jason split this multi-device VulScan alert into {len(result.children)} "
                        f"one-device child tickets. {child_summary}. "
                        "Each child has one verified Autotask CI and preserves this source ticket lineage."
                    ),
                    "noteType": 3,
                    "publish": 2,
                }
            },
        )
        complete = self.actions.execute(
            VULSCAN_SPLIT_SCOPE,
            "service.ticket.update",
            {"payload": {"id": source_ticket_id, "status": "Complete"}},
        )
        complete_verification = self._action_data(complete).get("jasonVerification")
        fields = (
            complete_verification.get("verifiedFields")
            if isinstance(complete_verification, Mapping)
            else None
        )
        if not (
            isinstance(complete_verification, Mapping)
            and complete_verification.get("readbackVerified") is True
            and isinstance(fields, Sequence)
            and not isinstance(fields, (str, bytes))
            and "status" in {str(value) for value in fields}
        ):
            raise OperationalAutonomyError("VulScan split source completion was not verified")
        return True

    @staticmethod
    def _is_disk_bad_block_ticket(ticket: Mapping[str, Any]) -> bool:
        material = (
            str(ticket.get("title") or "") + " " + str(ticket.get("description") or "")
        ).casefold()
        return (
            "bad block" in material
            or "event id 7" in material
            or ("\\device\\harddisk" in material and "\\dr" in material)
        )

    @staticmethod
    def _is_idle_log_off_ticket(ticket: Mapping[str, Any]) -> bool:
        title = str(ticket.get("title") or "").strip().casefold()
        return (
            "get idle log off status" in title
            and ("compliant: false" in title or "enabled: false" in title)
        )

    def _registered_source_admission(self, candidate, ticket, *, expected_playbook_id=None):
        """Local existing admission rules; no provider reads or authority changes."""
        if (candidate is None or str(ticket.get("id")) != candidate.resource_id
                or candidate.context.get("_jason_assigned_elsewhere") is True):
            return None
        from autonomous_remediation.autotask_queue_source import AutotaskQueueDiscoveryConfig
        config = getattr(self.queue_source, "config", None) or AutotaskQueueDiscoveryConfig()
        status = str(candidate.context.get("_jason_source_status_label") or "").strip().casefold()
        queue = str(candidate.source_queue).strip().casefold()
        owned = queue in {value.casefold() for value in config.owned_queue_labels}
        discovered = queue in {value.casefold() for value in config.discovery_queue_labels}
        allowed = config.owned_status_labels if owned else config.discovery_status_labels
        if not (owned or discovered) or status not in {value.casefold() for value in allowed}:
            return None
        scope = self._match_scope(ticket)
        if expected_playbook_id is not None:
            return expected_playbook_id if scope is not None and scope.playbook_id == expected_playbook_id else None
        if scope is None:
            return self._unsupported_capability_reason(ticket)
        return None if self._scope_is_promoted(scope) else "playbook_not_promoted"

    @staticmethod
    def _unsupported_capability_reason(ticket: Mapping[str, Any]) -> str:
        """Read-only gap telemetry; never qualifies a ticket for admission."""
        title = str(ticket.get("title") or "").casefold()
        if "device went offline" in title or "offline for 5 mins" in title:
            return "site_outage_correlation_candidate"
        if "security threat detected" in title or "detected threat from datto av" in title:
            return "edr_threat_requires_security_triage"
        if "corruption was discovered in the file system" in title:
            return "filesystem_corruption_diagnostics_candidate"
        if "unable to ascertain os licence" in title or "os licence status" in title:
            return "windows_licensing_diagnostics_candidate"
        if "onedrive" in title:
            return "m365_onedrive_diagnostics_candidate"
        return "no_applicable_promoted_playbook"

    def _match_scope(self, ticket: Mapping[str, Any]) -> PlaybookScope | None:
        if self._is_health_only_edr_ticket(ticket):
            return EDR_SCOPE
        if self._is_dns_agent_ticket(ticket):
            return DNS_SCOPE
        if self._is_security_log_ticket(ticket):
            return SECURITY_LOG_SCOPE
        if self._is_post_error_ticket(ticket):
            return POST_SCOPE
        if self._is_unexpected_shutdown_ticket(ticket):
            return UNEXPECTED_SHUTDOWN_SCOPE
        if self._is_backupiq_ticket(ticket):
            return BACKUPIQ_SCOPE
        if self._is_low_disk_ticket(ticket):
            return LOW_DISK_SCOPE
        if self._is_vulscan_ticket(ticket):
            return VULSCAN_SCOPE
        if self._is_disk_bad_block_ticket(ticket):
            return DISK_BAD_BLOCK_SCOPE
        if self._is_idle_log_off_ticket(ticket):
            return IDLE_LOG_OFF_SCOPE
        return None

    def _scope_is_promoted(self, scope: PlaybookScope) -> bool:
        return self.promotion_store.find_scope_approved(
            playbook_id=scope.playbook_id,
            playbook_version=scope.playbook_version,
            policy_id=scope.policy_id,
            required_capabilities=scope.required_action_capabilities,
        ) is not None

    @staticmethod
    def _scope_for_work(work: OperationalWork) -> PlaybookScope:
        scope = PLAYBOOK_SCOPES.get(work.playbook_id)
        if scope is None:
            raise OperationalAutonomyError(
                f"unknown autonomous playbook scope: {work.playbook_id}"
            )
        return scope

    @staticmethod
    def _structured_ticket_hostname(title: str) -> str | None:
        for pattern in (
            r"^Vulnerability Detected by VulScan\s*-\s*([A-Za-z0-9._-]+)\s*\(",
            r"\bfor\s+([A-Za-z0-9._-]+)\s*$",
        ):
            match = re.search(pattern, title, flags=re.IGNORECASE)
            if match:
                value = match.group(1).strip()
                if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", value):
                    continue
                return value
        return None

    @staticmethod
    def _normalized_mac(value: object) -> str:
        return re.sub(r"[^0-9A-Fa-f]", "", str(value or "")).casefold()

    @classmethod
    def _ticket_identity_evidence(cls, candidate) -> Mapping[str, set[str]]:
        material = " ".join(
            (
                str(candidate.context.get("title") or ""),
                str(candidate.context.get("description") or ""),
            )
        )
        ips = {
            value
            for value in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", material)
            if all(0 <= int(part) <= 255 for part in value.split("."))
        }
        macs = {
            cls._normalized_mac(value)
            for value in re.findall(
                r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", material
            )
        }
        serials = {
            value.casefold()
            for value in re.findall(
                r"\bserial(?:\s+number)?\s*[:=#-]?\s*([A-Za-z0-9._-]{4,64})",
                material,
                flags=re.IGNORECASE,
            )
        }
        tokens = {
            value.casefold()
            for value in re.findall(r"\b[A-Za-z0-9][A-Za-z0-9._-]{2,127}\b", material)
        }
        return {
            "ips": ips,
            "macs": {value for value in macs if value},
            "serials": serials,
            "tokens": tokens,
        }

    @classmethod
    def _endpoint_identity_score(
        cls,
        endpoint: Mapping[str, Any],
        *,
        hints: Sequence[str],
        evidence: Mapping[str, set[str]],
    ) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
        matched: list[str] = []
        conflicts: list[str] = []
        hostname = str(
            endpoint.get("hostname") or endpoint.get("hostName") or endpoint.get("name") or ""
        ).strip()
        if hostname and hostname.casefold() in {hint.casefold() for hint in hints}:
            matched.append("hostname")

        endpoint_uid = str(
            endpoint.get("resource_id") or endpoint.get("uid") or endpoint.get("deviceUid") or ""
        ).strip()
        if endpoint_uid and endpoint_uid.casefold() in evidence.get("tokens", set()):
            matched.append("device_uid")

        endpoint_ips = {
            str(endpoint.get(key) or "").strip()
            for key in ("lan_ip", "wan_ip", "intIpAddress", "extIpAddress")
            if str(endpoint.get(key) or "").strip()
        }
        if endpoint_ips & evidence.get("ips", set()):
            matched.append("ip")

        endpoint_mac = cls._normalized_mac(
            endpoint.get("mac_address") or endpoint.get("macAddress") or endpoint.get("mac")
        )
        ticket_macs = evidence.get("macs", set())
        if endpoint_mac and ticket_macs:
            if endpoint_mac in ticket_macs:
                matched.append("mac")
            else:
                conflicts.append("mac")

        endpoint_serial = str(
            endpoint.get("serial_number")
            or endpoint.get("serialNumber")
            or endpoint.get("serial")
            or ""
        ).strip().casefold()
        ticket_serials = evidence.get("serials", set())
        if endpoint_serial and ticket_serials:
            if endpoint_serial in ticket_serials:
                matched.append("serial")
            else:
                conflicts.append("serial")

        return len(set(matched)), tuple(sorted(set(matched))), tuple(sorted(set(conflicts)))

    def _write_verified_ci_association(
        self, *, candidate, scope: PlaybookScope, ci_id: int
    ) -> int:
        output = self.actions.execute(
            scope,
            "service.ticket.update",
            {"payload": {"id": int(candidate.resource_id), "configurationItemID": ci_id}},
        )
        verification = self._action_data(output).get("jasonVerification")
        fields = verification.get("verifiedFields") if isinstance(verification, Mapping) else None
        if not (
            isinstance(verification, Mapping)
            and verification.get("readbackVerified") is True
            and isinstance(fields, Sequence)
            and not isinstance(fields, (str, bytes))
            and "configurationItemID" in {str(value) for value in fields}
        ):
            raise OperationalAutonomyError(
                "device association write was not verified by provider readback"
            )
        return ci_id

    @staticmethod
    def _backupiq_asset_hint(description: str) -> str | None:
        """Use the explicit provider Asset field, including letter-only names.

        Do not turn arbitrary prose or an ambiguous field into a device identity.
        The caller must still prove one exact governed endpoint/client/CI.
        """
        fields = re.findall(r"^[ \t]*Asset[ \t]*:[ \t]*([^\r\n;]*)", description, re.IGNORECASE | re.MULTILINE)
        if not fields:
            return None
        names = [field.strip() for field in fields]
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", name)
               or not any(ch.isalpha() for ch in name) for name in names):
            raise OperationalAutonomyError("BackupIQ Asset field is malformed; exact asset identity required")
        if len({name.casefold() for name in names}) != 1:
            raise OperationalAutonomyError("BackupIQ Asset fields are ambiguous; exact asset identity required")
        return names[0]

    def _associate_backupiq_unassigned_ticket_device(
        self, *, candidate, scope: PlaybookScope
    ) -> tuple[int, int] | None:
        """Recover a BackupIQ ticket that arrived without an authoritative company.

        BackupIQ email-created tickets can arrive as company 0 even when the exact
        managed endpoint and Autotask configuration belong to a client company.
        Recover only when one exact DRMM endpoint and one exact active Autotask CI
        prove the same identity. Never guess across multiple companies/devices.
        """
        material = " ".join(
            (
                str(candidate.context.get("title") or ""),
                str(candidate.context.get("description") or ""),
            )
        )
        hints: list[str] = []
        explicit_asset = self._backupiq_asset_hint(str(candidate.context.get("description") or ""))
        structured_hostname = explicit_asset or self._structured_ticket_hostname(
            str(candidate.context.get("title") or "")
        )
        if structured_hostname:
            hints.append(structured_hostname)
        for token in (() if explicit_asset else re.findall(r"\b[A-Za-z0-9][A-Za-z0-9._-]{2,62}\b", material)):
            if not any(ch.isalpha() for ch in token) or not any(ch.isdigit() for ch in token):
                continue
            if token.casefold() not in {item.casefold() for item in hints}:
                hints.append(token)
            if len(hints) >= 8:
                break
        if not hints:
            return None

        endpoints: dict[str, Mapping[str, Any]] = {}
        for hint in hints:
            data = self._read_data("endpoint.device.search", {"hostname": hint})
            raw = data.get("resource_matches") or data.get("records") or data.get("items") or ()
            if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
                continue
            for item in raw:
                if not isinstance(item, Mapping):
                    continue
                hostname = str(
                    item.get("hostname") or item.get("hostName") or item.get("name") or ""
                ).strip()
                uid = str(
                    item.get("resource_id") or item.get("uid") or item.get("deviceUid") or ""
                ).strip()
                if hostname.casefold() == hint.casefold() and uid:
                    endpoints[uid] = item
        if len(endpoints) == 0:
            ci_matches: list[Mapping[str, Any]] = []
            for hint in hints:
                data = self._read_data(
                    "service.configuration.search",
                    {"name": hint, "page_size": 25},
                )
                raw_items = data.get("items")
                if not isinstance(raw_items, list):
                    continue
                for item in raw_items:
                    if not isinstance(item, Mapping) or item.get("isActive") is not True:
                        continue
                    if str(item.get("referenceTitle") or "").strip().casefold() != hint.casefold():
                        continue
                    ci_matches.append(item)
            unique_ci = {int(item.get("id")): item for item in ci_matches if item.get("id")}
            if len(unique_ci) == 1:
                ci = next(iter(unique_ci.values()))
                company_id = self._company_id(ci.get("companyID"))
                ci_id = self._positive_int(ci.get("id"), "configuration item id")
                hostname = str(ci.get("referenceTitle") or "").strip()
                if company_id > 0 and hostname:
                    asset_data = self._read_data(
                        "backup.endpoint.asset.search",
                        {"company_id": company_id, "name": hostname, "page_size": 25},
                    )
                    asset_items = asset_data.get("items")
                    if isinstance(asset_items, list):
                        exact_assets = [
                            item for item in asset_items
                            if isinstance(item, Mapping)
                            and str(item.get("name") or "").strip().casefold() == hostname.casefold()
                        ]
                        if len(exact_assets) == 1:
                            raise BackupIQManagedEndpointMissing(
                                company_id=company_id,
                                ci_id=ci_id,
                                hostname=hostname,
                                provider_status=str(exact_assets[0].get("status") or ""),
                            )
            return None
        if len(endpoints) != 1:
            return None

        endpoint_uid, endpoint = next(iter(endpoints.items()))
        hostname = str(
            endpoint.get("hostname") or endpoint.get("hostName") or endpoint.get("name") or ""
        ).strip()
        if not hostname:
            return None

        data = self._read_data(
            "service.configuration.search",
            {"name": hostname, "page_size": 25},
        )
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            return None
        matches = [
            item
            for item in raw_items
            if isinstance(item, Mapping)
            and item.get("isActive") is True
            and str(item.get("referenceNumber") or "").strip() == endpoint_uid
            and str(
                item.get("rmmDeviceAuditHostname")
                or item.get("referenceTitle")
                or ""
            ).strip().casefold() == hostname.casefold()
        ]
        if len(matches) != 1:
            return None
        company_id = self._company_id(matches[0].get("companyID"))
        if company_id <= 0:
            return None
        ci_id = self._positive_int(matches[0].get("id"), "configuration item id")
        # The inbound BackupIQ ticket may legitimately be company 0 even when
        # provider/CI evidence proves the client. Do not attempt a cross-company
        # CI mutation: Autotask rejects it and the ticket field is not authority.
        # Carry the independently proven company/CI inside governed work instead.
        return ci_id, company_id

    def _associate_exact_ticket_device(
        self, *, candidate, scope: PlaybookScope, company_id: int
    ) -> int:
        title = str(candidate.context.get("title") or "")
        explicit_asset = (self._backupiq_asset_hint(str(candidate.context.get("description") or ""))
                          if scope.playbook_id == BACKUPIQ_SCOPE.playbook_id else None)
        structured_hostname = explicit_asset or self._structured_ticket_hostname(title)
        if structured_hostname:
            data = self._read_data(
                "service.configuration.search",
                {
                    "company_id": company_id,
                    "name": structured_hostname,
                    "page_size": 25,
                },
            )
            raw_items = data.get("items")
            if not isinstance(raw_items, list):
                raise OperationalAutonomyError(
                    "configuration search returned invalid items"
                )
            matches = [
                item
                for item in raw_items
                if isinstance(item, Mapping)
                and item.get("isActive") is True
                and self._company_id(item.get("companyID")) == company_id
                and str(
                    item.get("rmmDeviceAuditHostname")
                    or item.get("referenceTitle")
                    or ""
                ).strip().casefold() == structured_hostname.casefold()
                and str(item.get("referenceNumber") or "").strip()
            ]
            if len(matches) == 1:
                ci = matches[0]
                ci_id = self._positive_int(ci.get("id"), "configuration item id")
                endpoint_uid = str(ci.get("referenceNumber") or "").strip()
                endpoint = self._read_record(
                    "endpoint.device.read", {"resource_id": endpoint_uid}
                )
                read_uid = str(
                    endpoint.get("resource_id")
                    or endpoint.get("uid")
                    or endpoint.get("deviceUid")
                    or ""
                ).strip()
                read_hostname = str(
                    endpoint.get("hostname")
                    or endpoint.get("hostName")
                    or endpoint.get("name")
                    or ""
                ).strip()
                if read_uid != endpoint_uid:
                    raise OperationalAutonomyError(
                        "same-company configuration Datto identity readback mismatch"
                    )
                if read_hostname.casefold() != structured_hostname.casefold():
                    raise OperationalAutonomyError(
                        "same-company configuration and Datto hostname do not match"
                    )
                return self._write_verified_ci_association(
                    candidate=candidate, scope=scope, ci_id=ci_id
                )
            # Zero or multiple same-company exact-title CIs are not guessed.
            # Continue into multi-signal endpoint correlation, which still must
            # produce one uniquely winning endpoint and one exact same-company CI.

        material = " ".join(
            (
                str(candidate.context.get("title") or ""),
                str(candidate.context.get("description") or ""),
            )
        )
        hints: list[str] = []
        if structured_hostname:
            hints.append(structured_hostname)
        for token in (() if explicit_asset else re.findall(r"\b[A-Za-z0-9][A-Za-z0-9._-]{2,62}\b", material)):
            if not any(ch.isalpha() for ch in token) or not any(ch.isdigit() for ch in token):
                continue
            normalized = token.casefold()
            if normalized not in {item.casefold() for item in hints}:
                hints.append(token)
            if len(hints) >= 8:
                break
        if not hints:
            raise OperationalAutonomyError(
                "configuration item id is missing and ticket contains no bounded hostname hint"
            )

        endpoint_matches: dict[str, Mapping[str, Any]] = {}
        for hint in hints:
            data = self._read_data("endpoint.device.search", {"hostname": hint})
            raw = data.get("resource_matches") or data.get("records") or data.get("items") or ()
            if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
                continue
            exact = [
                item for item in raw
                if isinstance(item, Mapping)
                and str(item.get("hostname") or item.get("hostName") or item.get("name") or "").casefold()
                == hint.casefold()
                and str(item.get("resource_id") or item.get("uid") or item.get("deviceUid") or "").strip()
            ]
            for item in exact:
                endpoint_matches[
                    str(item.get("resource_id") or item.get("uid") or item.get("deviceUid"))
                ] = item
        if not endpoint_matches:
            raise OperationalAutonomyError(
                "configuration item id is missing and endpoint hostname correlation found no exact endpoint"
            )
        if len(endpoint_matches) == 1:
            endpoint_uid, endpoint = next(iter(endpoint_matches.items()))
        else:
            evidence = self._ticket_identity_evidence(candidate)
            scored: list[tuple[int, str, Mapping[str, Any], tuple[str, ...]]] = []
            for uid, item in endpoint_matches.items():
                score, matched, conflicts = self._endpoint_identity_score(
                    item, hints=hints, evidence=evidence
                )
                if conflicts:
                    continue
                scored.append((score, uid, item, matched))
            scored.sort(key=lambda value: (-value[0], value[1]))
            if not scored or scored[0][0] < 2:
                raise OperationalAutonomyError(
                    "configuration item id is missing and endpoint correlation lacks two independent matching identifiers"
                )
            if len(scored) > 1 and scored[1][0] == scored[0][0]:
                raise OperationalAutonomyError(
                    "configuration item id is missing and endpoint correlation remains ambiguous after multi-signal scoring"
                )
            _, endpoint_uid, endpoint, _ = scored[0]
        hostname = str(
            endpoint.get("hostname") or endpoint.get("hostName") or endpoint.get("name") or ""
        ).strip()

        data = self._read_data(
            "service.configuration.search",
            {"company_id": company_id, "name": hostname, "page_size": 25},
        )
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            raise OperationalAutonomyError("configuration search returned invalid items")
        matches = [
            item for item in raw_items
            if isinstance(item, Mapping)
            and item.get("isActive") is True
            and self._company_id(item.get("companyID")) == company_id
            and str(item.get("referenceNumber") or "").strip() == endpoint_uid
            and str(
                item.get("rmmDeviceAuditHostname")
                or item.get("referenceTitle")
                or ""
            ).strip().casefold() == hostname.casefold()
        ]
        if len(matches) != 1:
            raise OperationalAutonomyError(
                "exact endpoint did not resolve to one active same-company configuration item"
            )
        ci_id = self._positive_int(matches[0].get("id"), "configuration item id")
        output = self.actions.execute(
            scope,
            "service.ticket.update",
            {"payload": {"id": int(candidate.resource_id), "configurationItemID": ci_id}},
        )
        verification = self._action_data(output).get("jasonVerification")
        fields = verification.get("verifiedFields") if isinstance(verification, Mapping) else None
        if not (
            isinstance(verification, Mapping)
            and verification.get("readbackVerified") is True
            and isinstance(fields, Sequence)
            and not isinstance(fields, (str, bytes))
            and "configurationItemID" in {str(value) for value in fields}
        ):
            raise OperationalAutonomyError(
                "device association write was not verified by provider readback"
            )
        return ci_id

    def _admit(self, candidate, scope: PlaybookScope) -> OperationalWork:
        ticket = candidate.context
        ticket_id = self._positive_int(ticket.get("id"), "ticket id")
        company_id = self._company_id(ticket.get("companyID"))
        ci_value = ticket.get("configurationItemID")
        recovered_backupiq_identity = None
        if (
            scope.playbook_id == BACKUPIQ_SCOPE.playbook_id
            and company_id == 0
            and ci_value in (None, "", 0, "0")
        ):
            recovered_backupiq_identity = self._associate_backupiq_unassigned_ticket_device(
                candidate=candidate, scope=scope
            )
        if recovered_backupiq_identity is not None:
            ci_id, company_id = recovered_backupiq_identity
        elif ci_value in (None, "", 0, "0"):
            ci_id = self._associate_exact_ticket_device(
                candidate=candidate,
                scope=scope,
                company_id=company_id,
            )
        else:
            ci_id = self._positive_int(ci_value, "configuration item id")

        ci = self._read_data(
            "service.configuration.read", {"resource_id": ci_id}
        )
        if "item" in ci and isinstance(ci["item"], Mapping):
            ci = dict(ci["item"])
        if int(ci.get("id") or 0) != ci_id:
            raise OperationalAutonomyError("configuration identity readback mismatch")
        if self._company_id(ci.get("companyID")) != company_id:
            raise OperationalAutonomyError("configuration belongs to another company")
        if ci.get("isActive") is not True:
            raise OperationalAutonomyError("configuration is inactive")

        device_uid = str(ci.get("referenceNumber") or "").strip()
        ci_hostname = str(
            ci.get("rmmDeviceAuditHostname")
            or ci.get("dattoHostname")
            or ""
        ).strip()
        if not device_uid:
            raise OperationalAutonomyError("configuration lacks exact DRMM identity")

        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != device_uid:
            raise OperationalAutonomyError("DRMM device identity mismatch")
        if (
            ci_hostname
            and endpoint_hostname
            and endpoint_hostname.casefold() != ci_hostname.casefold()
        ):
            raise OperationalAutonomyError(
                "Autotask CI RMM hostname and DRMM hostname do not match"
            )
        hostname = (
            endpoint_hostname
            or ci_hostname
            or str(ci.get("referenceTitle") or "").strip()
        )
        if not hostname:
            raise OperationalAutonomyError("configuration lacks DRMM hostname evidence")
        if scope.playbook_id == BACKUPIQ_SCOPE.playbook_id:
            asset_hint = self._backupiq_asset_hint(str(ticket.get("description") or ""))
            if asset_hint is not None and asset_hint.casefold() != endpoint_hostname.casefold():
                raise OperationalAutonomyError("BackupIQ Asset field does not match the verified DRMM endpoint")

        work = OperationalWork(
            ticket_id=ticket_id,
            ticket_number=str(ticket.get("ticketNumber") or ticket.get("ticket_number") or ticket_id),
            title=str(ticket.get("title") or ""),
            playbook_id=scope.playbook_id,
            source_queue=str(candidate.source_queue),
            company_id=company_id,
            configuration_item_id=ci_id,
            device_uid=device_uid,
            hostname=hostname,
            phase="claim",
            source_version=(str(candidate.source_version or "").strip() or None),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        offline_wait_scopes = {
            BACKUPIQ_SCOPE.playbook_id,
            IDLE_LOG_OFF_SCOPE.playbook_id,
        }
        if (
            endpoint.get("online") is not True
            and scope.playbook_id not in offline_wait_scopes
        ):
            deb = self._deb_asset_selection(
                company_id=company_id,
                hostname=hostname,
            )
            if deb.state is DebAvailabilityState.ONLINE:
                reason = "DRMM access unavailable while DEB reports endpoint online"
            elif deb.state is DebAvailabilityState.OFFLINE:
                reason = "endpoint is not currently online (DEB corroborated)"
            else:
                reason = "endpoint is not currently online (DEB unconfirmed)"
            raise DeviceAccessDeferred(work=work, reason=reason)

        return work

    def _advance(self, work: OperationalWork, ticket: Mapping[str, Any]) -> None:
        scope = self._scope_for_work(work)
        if not self._scope_is_promoted(scope):
            self._block(work, "Durable playbook promotion is no longer active.")
            return

        if work.phase == "claim":
            claim_output = self.actions.execute(
                scope,
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "queueID": "Jason",
                        "status": "In Progress",
                        "billingCodeID": "Remote Support",
                    }
                },
            )
            claim_data = self._action_data(claim_output)
            verification = claim_data.get("jasonVerification")
            verified_fields = (
                verification.get("verifiedFields")
                if isinstance(verification, Mapping)
                else None
            )
            verified_field_set = (
                {str(value) for value in verified_fields}
                if isinstance(verified_fields, Sequence)
                and not isinstance(verified_fields, (str, bytes))
                else set()
            )
            if not (
                isinstance(verification, Mapping)
                and verification.get("readbackVerified") is True
                and {"queueID", "status"}.issubset(verified_field_set)
            ):
                raise OperationalAutonomyError(
                    "Jason queue claim readback did not verify queueID and status"
                )
            if work.playbook_id == EDR_SCOPE.playbook_id:
                next_phase = "health_dispatch"
            elif work.playbook_id == DNS_SCOPE.playbook_id:
                next_phase = "dns_diagnostic_dispatch"
            elif work.playbook_id == SECURITY_LOG_SCOPE.playbook_id:
                next_phase = "security_quick_dispatch"
            elif work.playbook_id == POST_SCOPE.playbook_id:
                next_phase = "post_investigate"
            elif work.playbook_id == UNEXPECTED_SHUTDOWN_SCOPE.playbook_id:
                next_phase = "shutdown_investigate"
            elif work.playbook_id == BACKUPIQ_SCOPE.playbook_id:
                next_phase = "backupiq_investigate"
            elif work.playbook_id == LOW_DISK_SCOPE.playbook_id:
                next_phase = "low_disk_investigate"
            elif work.playbook_id == VULSCAN_SCOPE.playbook_id:
                next_phase = "vulscan_investigate"
            elif work.playbook_id == DISK_BAD_BLOCK_SCOPE.playbook_id:
                next_phase = "disk_bad_block_investigate"
            elif work.playbook_id == IDLE_LOG_OFF_SCOPE.playbook_id:
                next_phase = "idle_log_off_investigate"
            else:
                raise OperationalAutonomyError(
                    f"unsupported autonomous playbook: {work.playbook_id}"
                )
            work = self._replace(work, phase=next_phase)
            self.store.put(work)
            self._notify_ticket_event(work, "pickup", "In Progress")

        if work.playbook_id == DNS_SCOPE.playbook_id:
            if work.phase == "dns_diagnostic_dispatch":
                self._dispatch_component(
                    work,
                    DNS_DIAGNOSTIC_COMPONENT_NAME,
                    "dns_diagnostic_wait",
                )
                return
            if work.phase == "dns_diagnostic_wait":
                self._poll_dns_diagnostic(work)
                return

        if work.playbook_id == POST_SCOPE.playbook_id:
            if work.phase == "post_investigate":
                self._investigate_post_error(work)
                return

        if work.playbook_id == UNEXPECTED_SHUTDOWN_SCOPE.playbook_id:
            if work.phase == "shutdown_investigate":
                self._investigate_unexpected_shutdown(work)
                return

        if work.playbook_id == BACKUPIQ_SCOPE.playbook_id:
            if work.phase == "backupiq_investigate":
                self._investigate_backupiq(work, ticket)
                return
            if work.phase == "backupiq_reinstall_dispatch":
                self._dispatch_component(
                    work,
                    BACKUPIQ_INSTALLER_NAME,
                    "backupiq_reinstall_wait",
                )
                return
            if work.phase == "backupiq_reinstall_wait":
                self._poll_backupiq_reinstall(work)
                return
            if work.phase == "backupiq_verify_reinstall":
                self._verify_backupiq_reinstall(work)
                return

        if work.playbook_id == LOW_DISK_SCOPE.playbook_id:
            if work.phase == "low_disk_investigate":
                self._investigate_low_disk(work, ticket)
                return
            if work.phase == "low_disk_sysmon_cleanup_dispatch":
                self._dispatch_low_disk_cleanup(work, ticket)
                return
            if work.phase == "low_disk_cleanup_wait":
                self._poll_low_disk_cleanup(work)
                return
            if work.phase == "low_disk_verify":
                self._verify_low_disk_cleanup(work, ticket)
                return

        if work.playbook_id == VULSCAN_SCOPE.playbook_id:
            if work.phase in {"vulscan_investigate", "vulscan_monitoring"}:
                self._investigate_vulscan(work, ticket)
                return
            if work.phase in {
                "vulscan_client_notification_verify_complete",
                "vulscan_client_notification_verify_monitoring",
            }:
                # A removed client disposition must not strand an old durable
                # notification-verification phase. Preserve the original
                # dispatch-pending fingerprint and baseline for audit, without
                # claiming delivery or retrying a non-idempotent message.
                policy = resolve_vulscan_policy(
                    client_id=work.company_id,
                    site_id=ticket.get("companyLocationID"),
                    device_id=work.device_uid,
                    user_id=ticket.get("contactID"),
                    ticket_id=work.ticket_id,
                )
                if not policy.client_notification_required:
                    # The old notification phase replaced the prior patch
                    # wait reason. Keep its first-NOT_APPROVED timestamp so a
                    # migration cannot silently reset the ten-day escalation.
                    approval_age = ""
                    for event in reversed(self.store.ticket_activity(work.ticket_id)):
                        match = re.search(
                            r"first_not_approved_at=[^;]+",
                            str(event.get("reason") or ""),
                        )
                        if match:
                            approval_age = "; " + match.group(0)
                            break
                    reconsider = self._replace(
                        work,
                        phase="vulscan_investigate",
                        last_reason=(
                            "Legacy client-notification requirement retired; "
                            "prior dispatch intent retained without resend or "
                            "delivery claim. Rechecking exact patches under "
                            "standard VulScan policy." + approval_age
                        ),
                    )
                    self.store.put(reconsider)
                    self._investigate_vulscan(reconsider, ticket)
                    return
                self._verify_vulscan_client_notification(
                    work,
                    continue_monitoring=(
                        work.phase == "vulscan_client_notification_verify_monitoring"
                    ),
                )
                return

        if work.playbook_id == DISK_BAD_BLOCK_SCOPE.playbook_id:
            if work.phase == "disk_bad_block_investigate":
                self._investigate_disk_bad_block(work)
                return

        if work.playbook_id == IDLE_LOG_OFF_SCOPE.playbook_id:
            if work.phase == "idle_log_off_investigate":
                self._investigate_idle_log_off(work)
                return
            if work.phase == "idle_log_off_repair_dispatch":
                self._dispatch_component(
                    work,
                    IDLE_LOG_OFF_SETTER_NAME,
                    "idle_log_off_repair_wait",
                )
                return
            if work.phase == "idle_log_off_repair_wait":
                self._poll_idle_log_off_repair(work)
                return
            if work.phase == "idle_log_off_verify_monitor":
                self._verify_idle_log_off_monitor(work)
                return

        if work.playbook_id == SECURITY_LOG_SCOPE.playbook_id:
            if work.phase == "security_quick_dispatch":
                self._dispatch_component(
                    work,
                    SECURITY_LOG_QUICK_TEST_NAME,
                    "security_quick_wait",
                )
                return
            if work.phase == "security_repair_dispatch":
                self._dispatch_component(
                    work,
                    SECURITY_LOG_SELF_HEAL_NAME,
                    "security_repair_wait",
                )
                return
            if work.phase == "security_verify_dispatch":
                self._dispatch_component(
                    work,
                    SECURITY_LOG_QUICK_TEST_NAME,
                    "security_verify_wait",
                )
                return
            if work.phase in {
                "security_quick_wait",
                "security_repair_wait",
                "security_verify_wait",
            }:
                self._poll_security_log(work)
                return

        if work.phase == "health_dispatch":
            self._dispatch_component(work, HEALTH_COMPONENT_NAME, "health_wait")
            return

        if work.phase == "repair_dispatch":
            self._dispatch_component(work, REPAIR_COMPONENT_NAME, "repair_wait")
            return

        if work.phase == "verify_dispatch":
            self._dispatch_component(work, HEALTH_COMPONENT_NAME, "verify_wait")
            return

        if work.phase in {"health_wait", "repair_wait", "verify_wait"}:
            self._poll_job(work)

    def _dispatch_component(
        self, work: OperationalWork, component_name: str, next_phase: str
    ) -> None:
        scope = self._scope_for_work(work)
        if component_name == DNS_DIAGNOSTIC_COMPONENT_NAME:
            component_uid = DNS_DIAGNOSTIC_COMPONENT_UID
            resolved_component_name = DNS_DIAGNOSTIC_COMPONENT_NAME
            step = "dns_diagnostic"
        elif component_name == SECURITY_LOG_QUICK_TEST_NAME:
            component_uid = SECURITY_LOG_QUICK_TEST_UID
            resolved_component_name = SECURITY_LOG_QUICK_TEST_NAME
            step = (
                "security_verify"
                if next_phase == "security_verify_wait"
                else "security_quick"
            )
        elif component_name == SECURITY_LOG_SELF_HEAL_NAME:
            component_uid = SECURITY_LOG_SELF_HEAL_UID
            resolved_component_name = SECURITY_LOG_SELF_HEAL_NAME
            step = "security_repair"
        elif component_name == IDLE_LOG_OFF_SETTER_NAME:
            component_uid = IDLE_LOG_OFF_SETTER_UID
            resolved_component_name = IDLE_LOG_OFF_SETTER_NAME
            step = "idle_log_off_repair"
        elif component_name == BACKUPIQ_INSTALLER_NAME:
            component_uid = BACKUPIQ_INSTALLER_UID
            resolved_component_name = BACKUPIQ_INSTALLER_NAME
            step = "backupiq_reinstall"
        elif component_name == LOW_DISK_SYSMON_CLEANUP_NAME:
            component_uid = LOW_DISK_SYSMON_CLEANUP_UID
            resolved_component_name = LOW_DISK_SYSMON_CLEANUP_NAME
            step = "low_disk_cleanup"
        else:
            identity = VERIFIED_COMPONENTS[component_name]
            component_uid = identity.uid
            resolved_component_name = identity.name
            step = (
                "health"
                if next_phase == "health_wait"
                else "repair"
                if next_phase == "repair_wait"
                else "verify"
            )
        if step == "backupiq_reinstall" and work.repair_attempts >= 1:
            raise OperationalAutonomyError(
                "BackupIQ autonomous reinstall limit is one per incident cycle"
            )
        if step == "low_disk_cleanup" and work.repair_attempts >= 1:
            raise OperationalAutonomyError(
                "Low Disk autonomous cleanup limit is one per incident cycle"
            )

        output = self.actions.execute(
            scope,
            "automation.component.execute",
            {
                "device_uid": work.device_uid,
                "component_uid": component_uid,
                "component_name": resolved_component_name,
                "variables": {},
                "job_name": f"Jason autonomous {scope.playbook_id} {step} T{work.ticket_id}",
                "idempotency_key": (
                    f"autonomy:{scope.playbook_id}:{scope.playbook_version}:"
                    f"{work.ticket_id}:{work.device_uid}:{step}"
                ),
            },
        )
        data = self._action_data(output)
        job_uid = str(data.get("job_uid") or "").strip()
        if not job_uid:
            raise OperationalAutonomyError("component dispatch returned no durable job UID")
        repair_attempts = work.repair_attempts + (
            1
            if step in {
                "repair",
                "security_repair",
                "idle_log_off_repair",
                "backupiq_reinstall",
                "low_disk_cleanup",
            }
            else 0
        )
        last_reason = f"Dispatched {resolved_component_name}."
        if step == "backupiq_reinstall":
            started_at = datetime.now(timezone.utc).isoformat()
            last_reason = (
                f"backupiq_reinstall_started_at={started_at}; "
                f"Dispatched {resolved_component_name}."
            )
        self.store.put(
            self._replace(
                work,
                phase=next_phase,
                job_uid=job_uid,
                component_uid=component_uid,
                repair_attempts=repair_attempts,
                last_reason=last_reason,
            )
        )

    def _investigate_idle_log_off(self, work: OperationalWork) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if (
            endpoint_uid != work.device_uid
            or endpoint_hostname.casefold() != work.hostname.casefold()
        ):
            self._block(work, "Idle Log Off device identity changed during execution.")
            return

        role = endpoint.get("device_type")
        role_text = (
            json.dumps(role, sort_keys=True, default=str)
            if isinstance(role, (Mapping, list))
            else str(role or "")
        )
        role_material = (
            f"{role_text} "
            f"{endpoint.get('operating_system') or endpoint.get('operatingSystem') or ''}"
        ).casefold()
        protected = any(
            token in role_material
            for token in (
                "server",
                "domain controller",
                "rds",
                "terminal server",
                "kiosk",
            )
        )
        supported_workstation = (
            "windows" in role_material
            and any(
                token in role_material
                for token in ("desktop", "laptop", "notebook", "workstation")
            )
        )

        if endpoint.get("online") is False:
            access_state, deb = self._device_access_state(work, endpoint=endpoint)
            self.actions.execute(
                self._scope_for_work(work),
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "status": "Waiting Device Access",
                    }
                },
            )
            if access_state == "deb_online_drmm_offline":
                self._document_deb_drmm_conflict(work, deb)
                status_text = (
                    f"{work.hostname} is independently online in DEB, but DRMM "
                    "management access is currently unavailable."
                )
            elif access_state == "offline_corroborated":
                status_text = (
                    f"{work.hostname} is reported offline by both DRMM and DEB."
                )
            else:
                status_text = (
                    f"{work.hostname} is offline in DRMM; DEB could not independently "
                    "confirm the endpoint state."
                )
            note = (
                "STATUS\n"
                + status_text
                + "\n\nNEXT STEP\n"
                "Keep the ticket in the Jason queue and resume "
                "idle_log_off_investigate automatically when the exact DRMM management "
                "path is available.\n\n"
                "KEY EVIDENCE\n"
                f"- Device={work.hostname}\n"
                f"- DRMM UID={work.device_uid}\n"
                "- DRMM online state=No\n"
                f"- DEB state={deb.state.value}\n"
                "- No setter, alert resolution, forced logoff, reboot, policy change, "
                "or generic PowerShell was attempted.\n\n"
                "JASON STATE\n"
                "waiting_device_access:idle_log_off_investigate"
            )
            self._write_note(
                work,
                note,
                "Jason - Idle Log Off - Waiting Device Access",
            )
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_device_access:idle_log_off_investigate",
                    last_reason=self._device_wait_reason(access_state, deb),
                )
            )
            return

        current_data = self._read_data(
            "endpoint.alert.search",
            {"resource_id": work.device_uid, "status": "open"},
        )
        current_items = current_data.get("items")
        if not isinstance(current_items, list):
            current_items = []
        current_idle_alerts = [
            item
            for item in current_items
            if isinstance(item, Mapping)
            and "idle log off"
            in json.dumps(item, sort_keys=True, default=str).casefold()
        ]

        history = self._read_data(
            "endpoint.alert.history.search", {"resource_id": work.device_uid}
        )
        history_items = history.get("alerts")
        if not isinstance(history_items, list):
            history_items = []
        idle_history = [
            item
            for item in history_items
            if isinstance(item, Mapping)
            and (
                "idle log off"
                in json.dumps(item, sort_keys=True, default=str).casefold()
                or (
                    str(item.get("ticketNumber") or "").strip()
                    == work.ticket_number
                    and "compliant: false"
                    in json.dumps(item, sort_keys=True, default=str).casefold()
                )
            )
        ]
        exact_history = next(
            (
                item
                for item in idle_history
                if str(item.get("ticketNumber") or "").strip()
                == work.ticket_number
            ),
            None,
        )
        if exact_history is None and idle_history:
            exact_history = max(
                idle_history,
                key=lambda item: int(item.get("timestamp") or 0),
            )

        diagnostic_material = " ".join(
            (
                json.dumps(
                    current_idle_alerts,
                    sort_keys=True,
                    default=str,
                ),
                (
                    json.dumps(
                        exact_history,
                        sort_keys=True,
                        default=str,
                    )
                    if exact_history is not None
                    else ""
                ),
            )
        ).casefold()
        plumbing_error = any(
            token in diagnostic_material
            for token in (
                "invalid myfiledestination",
                "powershell",
                "runtime mismatch",
                "missing variable",
                "script exception",
            )
        )

        if protected or not supported_workstation:
            classification = "protected_or_exception_role"
            reason = (
                "Idle Log Off diagnostic complete; endpoint role is not an "
                "autonomous workstation/laptop remediation target."
            )
        elif plumbing_error:
            classification = "monitor_execution_failure"
            reason = (
                "Idle Log Off diagnostic identified monitor/plumbing failure; "
                "endpoint noncompliance is not proven."
            )
        elif len(current_idle_alerts) != 1:
            classification = "current_alert_not_exact"
            reason = (
                "Idle Log Off autonomous remediation requires exactly one current "
                "Idle Log Off alert on the exact endpoint."
            )
        else:
            classification = "confirmed_current_noncompliance"
            reason = (
                "Exactly one current Idle Log Off alert is present on a supported "
                "Windows workstation/laptop; the exact playbook-scoped setter branch "
                "is eligible."
            )

        note = (
            "Jason Idle Log Off diagnostic completed using governed endpoint, "
            "current-alert, and alert-history evidence. "
            f"Device={work.hostname}; "
            f"Online={'Yes' if endpoint.get('online') is True else 'No'}; "
            f"DeviceType={role_text[:180] or 'unknown'}; "
            f"ProtectedOrExceptionRole={'Yes' if protected else 'No'}; "
            f"CurrentIdleAlerts={len(current_idle_alerts)}; "
            f"Classification={classification}. "
        )
        if classification == "confirmed_current_noncompliance":
            note += (
                "The exact approved remediation candidate is "
                f"{IDLE_LOG_OFF_SETTER_NAME} ({IDLE_LOG_OFF_SETTER_UID}) using "
                "built-in defaults only. The playbook-scoped branch does not "
                "authorize reboot, forced logoff, policy changes, generic PowerShell, "
                "or another component."
            )
        else:
            note += (
                "Jason did not run the setter, resolve an alert, force a logoff, "
                "change policy, run generic PowerShell, reboot, or perform another "
                "modifying action."
            )
        self._write_note(work, note, "Jason - Idle Log Off - Diagnostic")

        if classification == "confirmed_current_noncompliance":
            self.store.put(
                self._replace(
                    work,
                    phase="idle_log_off_repair_dispatch",
                    last_reason=reason,
                )
            )
            return

        self._persist_human_review_escalation(work, reason=reason)

    def _poll_idle_log_off_repair(self, work: OperationalWork) -> None:
        if not work.job_uid or work.component_uid != IDLE_LOG_OFF_SETTER_UID:
            self._block(
                work,
                "Persisted Idle Log Off remediation job identity is incomplete or changed.",
            )
            return

        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = (
            job_data.get("job")
            if isinstance(job_data.get("job"), Mapping)
            else job_data
        )
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            return
        if status in {"stale_or_unknown", "unknown"}:
            self._block(
                work,
                "Idle Log Off setter job state became stale or unknown; "
                "no duplicate dispatch is allowed.",
            )
            return
        if status not in {
            "completed",
            "complete",
            "success",
            "succeeded",
            "finished",
        }:
            self._escalate(
                work,
                "Idle Log Off setter job ended with provider status "
                f"{status or 'unknown'}; no automatic redispatch was attempted.",
            )
            return

        stdout_data = self._read_data(
            "automation.job.output.read",
            {
                "resource_id": work.job_uid,
                "device_uid": work.device_uid,
                "component_uid": work.component_uid,
                "stream": "stdout",
            },
        )
        stderr_data = self._read_data(
            "automation.job.output.read",
            {
                "resource_id": work.job_uid,
                "device_uid": work.device_uid,
                "component_uid": work.component_uid,
                "stream": "stderr",
            },
        )
        stdout_text = self._output_text(stdout_data)
        stderr_text = self._output_text(stderr_data)
        if stderr_text.strip():
            self._escalate(
                work,
                "Idle Log Off setter returned provider success but non-empty stderr; "
                "monitor verification was not treated as resolved.",
            )
            return

        summary = self._bounded_health_summary(stdout_text)
        self._write_note(
            work,
            (
                "Jason ran the exact playbook-scoped Idle Log Off setter using built-in "
                f"defaults on {work.hostname}. Job={work.job_uid}; "
                f"ProviderStatus={status}; Output={summary}. "
                "No reboot, immediate forced logoff, policy change, generic PowerShell, "
                "or unrelated component was used. Action success is not resolution; "
                "Jason is waiting for the normal Idle Log Off monitor to clear."
            ),
            "Jason - Idle Log Off - Remediation",
        )
        self.store.put(
            self._replace(
                work,
                phase="waiting_recheck:idle_log_off_verify_monitor",
                job_uid=None,
                component_uid=None,
                last_reason=(
                    "Idle Log Off setter completed; waiting for the authoritative "
                    "normal monitor cycle to clear the exact alert."
                ),
            )
        )

    def _verify_idle_log_off_monitor(self, work: OperationalWork) -> None:
        current_data = self._read_data(
            "endpoint.alert.search",
            {"resource_id": work.device_uid, "status": "open"},
        )
        current_items = current_data.get("items")
        if not isinstance(current_items, list):
            current_items = []
        current_idle_alerts = [
            item
            for item in current_items
            if isinstance(item, Mapping)
            and "idle log off"
            in json.dumps(item, sort_keys=True, default=str).casefold()
        ]

        if not current_idle_alerts:
            self._write_note(
                work,
                (
                    "Jason verified the normal DRMM Idle Log Off alert is no longer "
                    f"open for {work.hostname} after the playbook-scoped setter. "
                    "This authoritative monitor-clear evidence completes the remediation "
                    "verification. No reboot or forced logoff was used."
                ),
                "Jason - Idle Log Off - Verification",
            )
            self._complete_verified_ticket(
                work,
                reason=(
                    "Idle Log Off remediation completed and the authoritative current "
                    "DRMM alert cleared; ticket completion readback succeeded."
                ),
            )
            return

        waiting_since = self._parse_iso_timestamp(work.updated_at)
        age_seconds = (
            (datetime.now(timezone.utc) - waiting_since).total_seconds()
            if waiting_since is not None
            else 0
        )
        if age_seconds < 900:
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_recheck:idle_log_off_verify_monitor",
                    last_reason=(
                        "Idle Log Off alert remains open inside the bounded monitor "
                        "propagation window; waiting without redispatch."
                    ),
                    updated_at=work.updated_at,
                )
            )
            return

        self._write_note(
            work,
            (
                "Jason's exact Idle Log Off setter completed, but a current Idle Log Off "
                "alert remains after the 15-minute monitor propagation window. "
                "Jason did not rerun the setter, force a logoff, reboot, or change policy. "
                "Monitor/policy investigation is required."
            ),
            "Jason - Idle Log Off - Verification",
        )
        self._persist_human_review_escalation(
            work,
            reason=(
                "Current Idle Log Off alert remained after successful setter execution "
                "and bounded monitor propagation; monitor/policy review is required."
            ),
            clear_job=True,
        )

    def _investigate_disk_bad_block(self, work: OperationalWork) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._block(work, "Disk Event ID 7 device identity changed during execution.")
            return
        if endpoint.get("online") is not True:
            self._block(work, "Disk Event ID 7 target went offline before evidence collection.")
            return

        history = self._read_data(
            "endpoint.alert.history.search", {"resource_id": work.device_uid}
        )
        alerts = history.get("alerts")
        if not isinstance(alerts, list):
            alerts = []
        bad_block_alerts: list[Mapping[str, Any]] = []
        for alert in alerts:
            if not isinstance(alert, Mapping):
                continue
            context = alert.get("alertContext")
            context_map = context if isinstance(context, Mapping) else {}
            code = str(context_map.get("code") or "").strip()
            description = str(context_map.get("description") or "")
            material = json.dumps(alert, sort_keys=True, default=str).casefold()
            if code == "7" or "bad block" in description.casefold() or "bad block" in material:
                bad_block_alerts.append(alert)

        exact = next(
            (
                item for item in bad_block_alerts
                if str(item.get("ticketNumber") or "").strip() == work.ticket_number
            ),
            None,
        )
        if exact is None and bad_block_alerts:
            exact = max(
                bad_block_alerts,
                key=lambda item: int(item.get("timestamp") or 0),
            )
        if exact is None:
            self._escalate(
                work,
                "No authoritative Event ID 7/bad-block alert was found in governed history.",
            )
            return

        context = exact.get("alertContext")
        context_map = context if isinstance(context, Mapping) else {}
        description = str(context_map.get("description") or "").strip()
        disk_match = re.search(
            r"\\Device\\Harddisk(\d+)\\DR(\d+)",
            description,
            flags=re.IGNORECASE,
        )
        harddisk = disk_match.group(1) if disk_match else "unknown"
        dr = disk_match.group(2) if disk_match else "unknown"

        audit = self._read_data("endpoint.audit.read", {"resource_id": work.device_uid})
        attached = audit.get("attachedDevices")
        logical = audit.get("logicalDisks")
        if attached is None and isinstance(audit.get("audit"), Mapping):
            attached = audit["audit"].get("attachedDevices")
            logical = audit["audit"].get("logicalDisks")
        attached = attached if isinstance(attached, list) else []
        logical = logical if isinstance(logical, list) else []
        removable_hints = 0
        for device in attached:
            if not isinstance(device, Mapping):
                continue
            material = json.dumps(device, sort_keys=True, default=str).casefold()
            if any(token in material for token in ("usb", "removable", "mass-storage", "sd card")):
                removable_hints += 1

        note = (
            "Jason autonomous Disk Event ID 7 diagnostic completed using governed "
            "read-only alert-history and endpoint-audit evidence. "
            f"Device={work.hostname}; AlertUid={str(exact.get('alertUid') or '')[:90] or 'unknown'}; "
            f"HarddiskX={harddisk}; DRX={dr}; "
            f"LogicalDiskCount={len(logical)}; AttachedDeviceCount={len(attached)}; "
            f"RemovableDeviceHints={removable_hints}. "
            "Current provider audit does not authoritatively map Windows HarddiskX/DRX "
            "to a physical disk model/serial/bus. The preferred comprehensive storage "
            "diagnostic remains standing-safe blocked by Component Control, so Jason did "
            "not guess whether the affected disk is internal or removable. No disk repair, "
            "CHKDSK repair, formatting, firmware/driver change, alert resolution, ticket "
            "completion, reboot, or other modifying action was attempted."
        )
        self._write_note(work, note, "Jason - Autonomous Disk Event ID 7 Diagnostic")
        self._persist_human_review_escalation(
            work,
            reason=(
                "Disk Event ID 7 diagnostic complete; authoritative physical-disk "
                "mapping remains component/technician gated."
            ),
        )

    @staticmethod
    def _notification_history_items(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        items = data.get("items")
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            return []
        return [item for item in items if isinstance(item, Mapping)]

    def _vulscan_notification_history_data(
        self, *, ticket_id: int, company_id: int,
    ) -> dict[str, Any]:
        """Read a single ticket's notification receipts under its promoted scope."""
        if not self._scope_is_promoted(VULSCAN_CLIENT_DISPOSITION_SCOPE):
            raise OperationalAutonomyError(
                "VULSCAN_CLIENT_DISPOSITION_SCOPE_NOT_PROMOTED"
            )
        if self.vulscan_notification_reads is None:
            raise OperationalAutonomyError(
                "VULSCAN_NOTIFICATION_READ_AUTHORITY_NOT_CONFIGURED"
            )
        policy = resolve_vulscan_policy(
            client_id=company_id, ticket_id=ticket_id,
        )
        if not policy.client_notification_required:
            raise OperationalAutonomyError(
                "VULSCAN_NOTIFICATION_READ_CLIENT_SCOPE_NOT_APPROVED"
            )
        result = self.vulscan_notification_reads.execute(
            "service.notification.history.search",
            {"company_id": int(company_id), "ticket_id": int(ticket_id), "page_size": 100},
        )
        return self._validated_read_data(result)

    def _notification_history_max_id(self, *, ticket_id: int, company_id: int) -> int:
        data = self._vulscan_notification_history_data(
            ticket_id=ticket_id, company_id=company_id,
        )
        ids: list[int] = []
        for item in self._notification_history_items(data):
            try:
                ids.append(int(item.get("id")))
            except (TypeError, ValueError):
                continue
        return max(ids, default=0)

    def _gromelski_notification_copy_observed(
        self,
        *,
        ticket_id: int,
        company_id: int,
        baseline_id: int,
    ) -> bool:
        data = self._vulscan_notification_history_data(
            ticket_id=ticket_id, company_id=company_id,
        )
        for item in self._notification_history_items(data):
            try:
                item_id = int(item.get("id"))
                item_ticket_id = int(item.get("ticketID"))
            except (TypeError, ValueError):
                continue
            if item_id <= int(baseline_id) or item_ticket_id != int(ticket_id):
                continue
            if (
                str(item.get("recipientEmailAddress") or "").strip().casefold()
                == "chris.benton@e-gai.com"
            ):
                return True
        return False

    def _set_vulscan_terminal_status(
        self, work: OperationalWork, *, contact_id: int, status: str,
    ) -> None:
        """Change terminal ticket state only after verified notification receipt."""
        scope = VULSCAN_CLIENT_DISPOSITION_SCOPE
        desired_contact = int(contact_id)
        status_update = self.actions.execute(
            scope,
            "service.ticket.update",
            {
                "payload": {
                    "id": work.ticket_id,
                    "contactID": desired_contact,
                    "status": status,
                }
            },
        )
        status_data = self._action_data(status_update)
        verification = status_data.get("jasonVerification")
        verified_fields = (
            verification.get("verifiedFields")
            if isinstance(verification, Mapping)
            else None
        )
        if (
            not isinstance(verification, Mapping)
            or verification.get("readbackVerified") is not True
            or not isinstance(verified_fields, Sequence)
            or isinstance(verified_fields, (str, bytes))
            or not {"contactID", "status"}.issubset(
                {str(value) for value in verified_fields}
            )
        ):
            raise OperationalAutonomyError(
                "VulScan Close Pending/contact readback verification failed"
            )


    @staticmethod
    def _notification_baseline_from_reason(reason: str) -> int:
        match = re.search(r"notification_baseline_id=(\d+)", str(reason or ""))
        if match is None:
            raise OperationalAutonomyError(
                "client-notification verification has no durable baseline"
            )
        return int(match.group(1))

    def _acknowledge_vulscan_notification_intent(
        self, work: OperationalWork, policy: Any,
    ) -> None:
        """Mark a pending intent acknowledged only after matching history."""
        template = resolve_approved_client_message(
            workflow_id=work.playbook_id,
            template_id=str(policy.client_notification_template_id or ""),
        )
        note_key = f"Client - Approved Communication - {template.template_id}"
        prior = self.store.last_note_fingerprint(
            work.ticket_id, work.playbook_id, note_key,
        )
        if prior == f"dispatch-pending:{template.fingerprint}":
            self.store.remember_note_fingerprint(
                work.ticket_id, work.playbook_id, note_key,
                template.fingerprint,
            )
        elif prior not in (None, template.fingerprint):
            raise OperationalAutonomyError(
                "verified notification history conflicts with durable send intent"
            )

    def _verify_vulscan_client_notification(
        self,
        work: OperationalWork,
        *,
        continue_monitoring: bool,
    ) -> None:
        baseline_id = self._notification_baseline_from_reason(work.last_reason)
        if not self._gromelski_notification_copy_observed(
            ticket_id=work.ticket_id,
            company_id=work.company_id,
            baseline_id=baseline_id,
        ):
            return
        policy = resolve_vulscan_policy(
            client_id=work.company_id, ticket_id=work.ticket_id,
        )
        if not policy.client_notification_required or policy.primary_contact_id is None:
            raise OperationalAutonomyError(
                "VulScan verified notification has no active client disposition policy"
            )
        self._acknowledge_vulscan_notification_intent(work, policy)
        self._set_vulscan_terminal_status(
            work, contact_id=int(policy.primary_contact_id),
            status=policy.terminal_status,
        )
        self.store.put(
            self._replace(
                work,
                phase="vulscan_monitoring" if continue_monitoring else "complete",
                last_reason=(
                    "Client-facing VulScan notification copy verified in "
                    "Autotask Notification History."
                ),
            )
        )

    def _apply_vulscan_client_disposition(
        self,
        work: OperationalWork,
        ticket: Mapping[str, Any],
        *,
        continue_monitoring: bool,
    ) -> bool:
        policy = resolve_vulscan_policy(
            client_id=work.company_id,
            site_id=ticket.get("companyLocationID"),
            device_id=work.device_uid,
            user_id=ticket.get("contactID"),
            ticket_id=work.ticket_id,
        )
        if not policy.client_notification_required:
            return False
        if policy.primary_contact_id is None:
            raise OperationalAutonomyError(
                "client-specific VulScan policy requires a primary contact"
            )

        if not self._scope_is_promoted(VULSCAN_CLIENT_DISPOSITION_SCOPE):
            self._write_note(
                work,
                (
                    "STATUS: WAITING - CLIENT NOTIFICATION AUTHORITY. "
                    "NEXT STEP: Jason will resume automatically when the exact "
                    "VulScan v1.1.0 client-disposition scope is durably promoted. "
                    "The patch classification is preserved. "
                    "CHANGES MADE: No client contact change, client notification, "
                    "or Close Pending transition was attempted."
                ),
                "Jason - VulScan - Waiting Client Notification Authority",
            )
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_client_notification_authority",
                    last_reason=(
                        "VulScan client disposition is waiting for exact v1.1.0 "
                        "durable promotion; no client communication or Close Pending "
                        "transition was attempted."
                    ),
                )
            )
            return True

        scope = VULSCAN_CLIENT_DISPOSITION_SCOPE
        desired_contact = int(policy.primary_contact_id)

        if int(ticket.get("contactID") or 0) != desired_contact:
            contact_update = self.actions.execute(
                scope,
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "contactID": desired_contact,
                    }
                },
            )
            contact_data = self._action_data(contact_update)
            verification = contact_data.get("jasonVerification")
            verified_fields = (
                verification.get("verifiedFields")
                if isinstance(verification, Mapping)
                else None
            )
            if (
                not isinstance(verification, Mapping)
                or verification.get("readbackVerified") is not True
                or not isinstance(verified_fields, Sequence)
                or isinstance(verified_fields, (str, bytes))
                or "contactID" not in {str(value) for value in verified_fields}
            ):
                raise OperationalAutonomyError(
                    "VulScan primary-contact association failed readback"
                )

        template = resolve_approved_client_message(
            workflow_id=work.playbook_id,
            template_id=str(policy.client_notification_template_id or ""),
        )
        note_key = f"Client - Approved Communication - {template.template_id}"
        note_fingerprint = template.fingerprint
        baseline_key = f"{note_key} :: notification receipt baseline"
        pending_fingerprint = f"dispatch-pending:{note_fingerprint}"
        prior = self.store.last_note_fingerprint(
            work.ticket_id, work.playbook_id, note_key,
        )
        if prior is not None and prior not in (note_fingerprint, pending_fingerprint):
            raise OperationalAutonomyError(
                "client-notification fingerprint changed with a prior send "
                "or pending dispatch; manual review required before another send"
            )

        if prior is None:
            baseline_id = self._notification_history_max_id(
                ticket_id=work.ticket_id, company_id=work.company_id,
            )
            # The atomic, durable claim is committed BEFORE provider dispatch.
            # If the worker dies after Autotask accepted the non-idempotent
            # request but before the acknowledgement, a successor observes
            # pending intent and reconciles history without sending again.
            claimed = self.store.claim_client_notification_send(
                work.ticket_id, work.playbook_id, note_key,
                baseline_key, note_fingerprint, baseline_id,
            )
            prior = self.store.last_note_fingerprint(
                work.ticket_id, work.playbook_id, note_key,
            )
            if claimed:
                self.actions.execute(
                    scope, "service.ticket.client.notification.create",
                    {
                        "workflow_id": template.workflow_id,
                        "template_id": template.template_id,
                        "payload": {"ticketID": int(work.ticket_id)},
                    },
                )
                self.store.remember_note_fingerprint(
                    work.ticket_id, work.playbook_id, note_key,
                    note_fingerprint,
                )
                prior = note_fingerprint
            elif prior not in (note_fingerprint, pending_fingerprint):
                raise OperationalAutonomyError(
                    "client-notification dispatch claim changed concurrently"
                )

        prior_baseline = self.store.last_note_fingerprint(
            work.ticket_id, work.playbook_id, baseline_key,
        )
        if prior_baseline is not None:
            if not prior_baseline.isdecimal():
                raise OperationalAutonomyError(
                    "client-notification durable baseline is invalid"
                )
            baseline_id = int(prior_baseline)
        elif prior == note_fingerprint:
            # Compatibility for a historical accepted send before the durable
            # baseline key was introduced. Missing evidence fails closed.
            baseline_id = self._notification_baseline_from_reason(work.last_reason)
        else:
            raise OperationalAutonomyError(
                "client-notification pending dispatch has no durable baseline"
            )
        # Even when an earlier send fingerprint matches, a real, post-baseline
        # Autotask Notification History entry is required for completion.
        if self._gromelski_notification_copy_observed(
            ticket_id=work.ticket_id,
            company_id=work.company_id,
            baseline_id=baseline_id,
        ):
            self._acknowledge_vulscan_notification_intent(work, policy)
            self._set_vulscan_terminal_status(
                work, contact_id=desired_contact, status=policy.terminal_status,
            )
            self.store.put(
                self._replace(
                    work,
                    phase="vulscan_monitoring" if continue_monitoring else "complete",
                    last_reason=(
                        "Close Pending, primary contact, canned note, and client "
                        "notification copy verified."
                    ),
                )
            )
            return True

        self.store.put(
            self._replace(
                work,
                phase=(
                    "vulscan_client_notification_verify_monitoring"
                    if continue_monitoring
                    else "vulscan_client_notification_verify_complete"
                ),
                last_reason=f"notification_baseline_id={baseline_id}",
            )
        )
        return True

    def _investigate_vulscan(
        self,
        work: OperationalWork,
        ticket: Mapping[str, Any],
    ) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._block(work, "VulScan device identity changed during execution.")
            return

        material = " ".join(
            str(ticket.get(key) or "")
            for key in ("title", "description", "resolution")
        )
        kbs = sorted(set(re.findall(r"KB\s*(\d{6,8})", material, flags=re.IGNORECASE)))
        if not kbs:
            software_items = ()
            try:
                software_data = self._read_data(
                    "endpoint.software.search",
                    {"resource_id": work.device_uid},
                )
                raw_software = software_data.get("items")
                if isinstance(raw_software, Sequence) and not isinstance(
                    raw_software, (str, bytes)
                ):
                    software_items = tuple(
                        item for item in raw_software if isinstance(item, Mapping)
                    )
            except Exception:
                software_items = ()

            assessment = analyze_non_kb_vulscan(material, software_items)
            detail = render_non_kb_assessment(assessment)
            note = (
                "Jason autonomous VulScan non-KB assessment completed using "
                "ticket evidence and governed read-only endpoint inventory where available. "
                f"Device={work.hostname}; Online={'Yes' if endpoint.get('online') is True else 'No'}; "
                + detail
            )
            self._write_note(
                work,
                note,
                "Jason - VulScan - Non-KB Technical Assessment",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "VulScan non-KB finding researched and classified read-only; "
                    f"classification={assessment.classification}; "
                    "any remediation remains separately approval/capability governed."
                ),
            )
            return

        rows: list[tuple[str, str, bool]] = []
        for kb_digits in kbs:
            kb = f"KB{kb_digits}"
            try:
                patch_data = self._read_data(
                    "endpoint.patch.search",
                    {"resource_id": work.device_uid, "kb": kb},
                )
            except OperationalAutonomyError as exc:
                if "INVALID_CAPABILITY_ARGUMENTS" not in str(exc):
                    raise
                # Request-construction drift is not a provider failure. Correct
                # the selector deterministically against the endpoint-only
                # collection form of the same governed capability, then perform
                # the exact KB match locally. Never switch providers/capabilities.
                patch_data = self._read_data(
                    "endpoint.patch.search",
                    {"resource_id": work.device_uid},
                )
                raw_items = patch_data.get("items")
                if raw_items is None:
                    raw_items = patch_data.get("patches")
                if not isinstance(raw_items, Sequence) or isinstance(
                    raw_items, (str, bytes)
                ):
                    raw_items = ()
                kb_digits_lower = kb[2:].casefold()
                matched = []
                for patch_item in raw_items:
                    if not isinstance(patch_item, Mapping):
                        continue
                    values = (
                        patch_item.get("kbArticleId"),
                        patch_item.get("kb"),
                        patch_item.get("title"),
                    )
                    normalized_values = [str(value or "").casefold() for value in values]
                    if (
                        kb.casefold() in normalized_values
                        or kb_digits_lower in normalized_values
                        or any(kb.casefold() in value for value in normalized_values)
                    ):
                        matched.append(dict(patch_item))
                patch_data = dict(patch_data)
                patch_data["items"] = matched
                patch_data["patches"] = matched
                self._audit_diagnostic(
                    "vulscan_patch_selector_corrected",
                    {
                        "ticket_number": work.ticket_number,
                        "kb": kb,
                        "device_uid": work.device_uid,
                    },
                )
            items = patch_data.get("items")
            if items is None:
                items = patch_data.get("patches")
            if not isinstance(items, Sequence) or isinstance(items, (str, bytes)) or len(items) != 1:
                rows.append((kb, "AMBIGUOUS_OR_MISSING", False))
                continue
            item = items[0]
            if not isinstance(item, Mapping):
                rows.append((kb, "AMBIGUOUS_OR_MISSING", False))
                continue
            status = str(item.get("installStatus") or "").strip().upper() or "UNKNOWN"
            rows.append((kb, status, bool(item.get("rebootRequired"))))

        statuses = {status for _, status, _ in rows}
        if "NOT_APPROVED" in statuses:
            classification = "approval_blocked"
        elif statuses & {"INSTALL_ERROR", "FAILED", "ERROR"}:
            classification = "install_failure"
        elif "APPROVED_PENDING" in statuses or "PENDING" in statuses:
            classification = "approved_pending"
        elif statuses and statuses <= {"INSTALLED"}:
            classification = "stale_or_recovered_finding"
        elif "AMBIGUOUS_OR_MISSING" in statuses:
            classification = "patch_identity_or_supersedence_review"
        else:
            classification = "patch_state_review"

        patch_summary = "; ".join(
            f"{kb}={status}{'/RebootRequired' if reboot else ''}"
            for kb, status, reboot in rows
        )
        online = endpoint.get("online") is True
        note = (
            "Jason autonomous VulScan diagnostic completed using governed endpoint and "
            "exact patch-inventory reads. "
            f"Device={work.hostname}; Online={'Yes' if online else 'No'}; "
            f"EndpointRebootRequired={'Yes' if bool(endpoint.get('reboot_required')) else 'No'}; "
            f"PatchStates={patch_summary}; Classification={classification}. "
            "No patch approval, forced installation, Windows Update repair, WSUS-policy "
            "change, reboot scheduling, reboot, or other modifying action was attempted. "
        )
        if classification == "approval_blocked":
            first_seen = self._vulscan_first_not_approved_at(work)
            now = datetime.now(timezone.utc)
            if first_seen is None:
                first_seen = now
            age_seconds = max(0.0, (now - first_seen).total_seconds())
            if age_seconds >= VULSCAN_APPROVAL_ESCALATION_SECONDS:
                note = (
                    "STATUS: HUMAN REVIEW REQUIRED. "
                    "ACTION REQUIRED: Approve or intentionally defer the listed patch(es). "
                    "WHY: One or more exact VulScan KBs have remained NOT_APPROVED for at least "
                    "10 calendar days. "
                    f"Device={work.hostname}; PatchStates={patch_summary}. "
                    "No patch approval, forced installation, Windows Update repair, WSUS-policy "
                    "change, reboot scheduling, reboot, or other modifying action was attempted."
                )
                self._write_note(
                    work,
                    note,
                    "Jason - VulScan - Human Review Required",
                )
                self._handoff_vulscan_approval_review(work)
                self.store.put(
                    self._replace(
                        work,
                        phase="escalated",
                        last_reason=(
                            "VulScan patch approval remained NOT_APPROVED for 10 days; "
                            "technician approve/defer decision required."
                        ),
                    )
                )
                return
            note += (
                "At least one reported KB is currently NOT_APPROVED. "
                "STATUS: WAITING - PATCH NOT APPROVED. "
                "NEXT STEP: No technician action is required yet; Jason will recheck the exact "
                "KB approval state daily and keep this ticket in the Jason queue. "
                "ESCALATION: If the same exact KB remains NOT_APPROVED for 10 calendar days, "
                "Jason will move the ticket to Help Desk I / Human Review for an approve-or-defer "
                "decision. The playbook will not approve patches autonomously."
            )
            reason = (
                "VulScan waiting for patch approval; "
                f"first_not_approved_at={first_seen.isoformat()}; "
                "one or more exact KBs remain NOT_APPROVED."
            )
        elif classification == "stale_or_recovered_finding":
            # Current endpoint reboot state is authoritative. Patch-level
            # rebootRequired is update metadata, not proof that the endpoint
            # still has a pending reboot after installation.
            reboot_gated = bool(endpoint.get("reboot_required"))
            if not reboot_gated:
                note += (
                    "All exact reported KBs are installed and no reboot is required. "
                    "This is a verified stale/recovered VulScan finding; Jason may close "
                    "the ticket without patching, rebooting, or other endpoint mutation."
                )
                self._write_note(work, note, "Jason - Autonomous VulScan Resolution")
                if self._apply_vulscan_client_disposition(
                    work,
                    ticket,
                    continue_monitoring=False,
                ):
                    self._notify_patch_completion(
                        work,
                        patch_summary=patch_summary,
                    )
                    return
                self._complete_verified_ticket(
                    work,
                    reason="All exact VulScan KBs verified installed with no reboot required.",
                )
                self._notify_patch_completion(
                    work,
                    patch_summary=patch_summary,
                )
                return
            note += (
                "All exact reported KBs are installed, but a reboot requirement is present. "
                "Ticket completion remains gated because Jason has no autonomous reboot authority."
            )
            reason = "VulScan diagnostic complete; reported KBs installed but reboot remains required."
        elif classification == "approved_pending":
            note += (
                "STATUS: WAITING - PATCH APPROVED/PENDING. "
                "NEXT STEP: Jason will keep the ticket in the Jason queue and recheck after the "
                "normal patch-processing window. No forced installation or reboot is authorized."
            )
            reason = (
                "VulScan waiting for normal patch processing; one or more exact KBs are "
                "APPROVED_PENDING."
            )
            if self._apply_vulscan_client_disposition(
                work,
                ticket,
                continue_monitoring=True,
            ):
                self._write_note(
                    work,
                    note,
                    "Jason - VulScan - Waiting Patch Window",
                )
                return
        else:
            note += (
                "Technician review or a separately accepted Windows Update remediation branch "
                "is required before modifying the endpoint."
            )
            reason = f"VulScan diagnostic classified {classification}; remediation remains gated."

        if classification == "approval_blocked":
            self._write_note(
                work,
                note,
                "Jason - VulScan - Waiting Patch Approval",
            )
            self._update_ticket_status_verified(work, "Waiting Patch Approval")
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_patch_approval",
                    last_reason=reason,
                )
            )
            return
        if classification == "approved_pending":
            self._write_note(
                work,
                note,
                "Jason - VulScan - Waiting Patch Window",
            )
            self._update_ticket_status_verified(work, "On Hold")
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_patch_window",
                    last_reason=reason,
                )
            )
            return

        self._write_note(work, note, "Jason - Autonomous VulScan Diagnostic")
        self._persist_human_review_escalation(work, reason=reason)

    def _low_disk_link_repeat(self, work: OperationalWork) -> bool:
        """One primary investigation per exact unresolved client/device/volume.

        Do not automatically resolve a repeated PSA ticket. Link it to the
        existing open incident and hand it off without another cleanup or
        independent diagnostic run. Provider ticket creation stays unchanged.
        """
        for primary in self.store.list_prior_low_disk_incidents(work):
            data = self._read_data("service.ticket.read", {"ticket_id": primary.ticket_id})
            record = GovernedAutonomyActionPort._ticket_record_from_output(data, ticket_id=primary.ticket_id)
            if (record is None or str(record.get("id")) != str(primary.ticket_id)
                or self._company_id(record.get("companyID")) != work.company_id
                or str(record.get("configurationItemID")) != str(work.configuration_item_id)
                or disk_trigger(str(record.get("title") or ""))[0] != disk_trigger(work.title)[0]):
                raise OperationalAutonomyError("Prior low-disk incident identity is unverified")
            status = record.get("status")
            if isinstance(status, bool) or not isinstance(status, (int, str)) or not str(status).strip():
                raise OperationalAutonomyError("Prior low-disk incident status is unverified")
            label = str(status).strip().casefold()
            if label.isdigit():
                resolver = getattr(self.queue_source, "resolve_status_label", None)
                label = str(resolver(status) or "").strip().casefold() if callable(resolver) else ""
            if label in {"complete", "completed", "closed", "cancelled", "canceled"}:
                if primary.job_uid:
                    raise OperationalAutonomyError(
                        "Prior low-disk incident has an unresolved retained provider job despite PSA closure"
                    )
                continue
            if label not in {"new", "in progress", "human review", "on hold", "waiting device access",
                             "updated by email", "updated by email - client", "updated by aot", "emergency"} or record.get("completedDate"):
                raise OperationalAutonomyError("Prior low-disk incident open status is unverified")
            target, _ = disk_trigger(work.title)
            self._write_note(
                work,
                f"Repeated low-disk alert on exact device/volume {target}; primary unresolved incident "
                f"{primary.ticket_number}. No additional cleanup or resolution claimed; "
                "review this repeat with the primary incident.",
                "Jason - Low Disk - Repeat Linked",
            )
            self._persist_human_review_escalation(
                work, reason=f"low_disk_repeat_of={primary.ticket_id}; linked to unresolved primary without another repair.",
            )
            return True
        return False

    def _low_disk_open_alerts(self, work: OperationalWork, drive: str) -> list[Mapping[str, Any]]:
        current = self._read_data(
            "endpoint.alert.search",
            {"resource_id": work.device_uid, "status": "open"},
        )
        try:
            return exact_open_disk_alerts(current, work.device_uid, drive)
        except ValueError as exc:
            raise OperationalAutonomyError(str(exc)) from exc

    def _low_disk_audit_time(self, endpoint: Mapping[str, Any]) -> datetime | None:
        value = endpoint.get("last_audit", endpoint.get("lastAuditDate"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                return None
        return self._parse_iso_timestamp(value)

    @staticmethod
    def _low_disk_exact_endpoint(work: OperationalWork, endpoint: Mapping[str, Any]) -> bool:
        uid = str(endpoint.get("resource_id") or endpoint.get("uid") or endpoint.get("deviceUid") or "").strip()
        name = str(endpoint.get("hostname") or endpoint.get("hostName") or endpoint.get("name") or "").strip()
        return uid == work.device_uid and name.casefold() == work.hostname.casefold() and endpoint.get("online") is True

    def _low_disk_consistent_audit(
        self, work: OperationalWork, endpoint: Mapping[str, Any],
    ) -> tuple[Mapping[str, Any], float, float, float, str]:
        baseline = self._low_disk_volume_baseline(work)
        after = self._read_record("endpoint.device.read", {"resource_id": work.device_uid})
        before_time = self._low_disk_audit_time(endpoint)
        if (not self._low_disk_exact_endpoint(work, after) or before_time is None
            or self._low_disk_audit_time(after) != before_time):
            raise OperationalAutonomyError("Low-disk audit identity or timestamp changed during verification")
        return baseline

    def _low_disk_ticket_trigger_at(self, work: OperationalWork, ticket: Mapping[str, Any]) -> datetime | None:
        if ticket.get("configurationItemID") in (None, "", 0, "0"):
            # Admission may have just associated the exact CI. Re-read the PSA
            # rather than trusting the pre-association queue snapshot.
            data = self._read_data("service.ticket.read", {"ticket_id": work.ticket_id})
            record = GovernedAutonomyActionPort._ticket_record_from_output(data, ticket_id=work.ticket_id)
            if record is None:
                raise OperationalAutonomyError("Low-disk associated ticket readback is unavailable")
            ticket = record
        if (str(ticket.get("id")) != str(work.ticket_id)
            or self._company_id(ticket.get("companyID")) != work.company_id
            or str(ticket.get("configurationItemID")) != str(work.configuration_item_id)
            or disk_trigger(str(ticket.get("title") or "")) != disk_trigger(work.title)):
            raise OperationalAutonomyError("Low-disk ticket identity, volume or threshold changed")
        return self._parse_iso_timestamp(ticket.get("createDate"))

    @staticmethod
    def _low_disk_clear_healthy_marker(reason: str) -> str:
        return re.sub(r"(?:^|; )low_disk_healthy_audit_at=[^;]+;?", "", reason).strip("; ")

    def _low_disk_resolution_gate(
        self, work: OperationalWork, *, endpoint: Mapping[str, Any],
        drive: str, free_pct: float, alerts: list[Mapping[str, Any]],
        resume_phase: str, not_before: datetime | None = None,
    ) -> str:
        """Persist one healthy audit and require a second, fresh sustained reading.

        Reuse the existing 15-minute monitor-propagation window and the
        threshold in the exact original alert. Never turn absence of evidence
        into completion or use a fixed invented capacity threshold.
        """
        target, threshold = disk_trigger(work.title)
        if target != drive or threshold is None or not_before is None:
            return "unverified"
        audit_at = self._low_disk_audit_time(endpoint)
        now = datetime.now(timezone.utc)
        if (audit_at is None or audit_at > now
            or (now - audit_at).total_seconds() > LOW_DISK_GRACE_SECONDS
            or (not_before is not None and audit_at <= not_before)):
            return "unverified"
        if alerts or free_pct <= 100.0 - threshold:
            return "unhealthy"
        match = re.search(r"low_disk_healthy_audit_at=([^;,]+),([A-Z]:),(\d+(?:\.\d+)?)", work.last_reason)
        first = self._parse_iso_timestamp(match.group(1)) if match else None
        if first is not None:
            if (match.group(2) != drive or float(match.group(3)) != threshold
                or audit_at < first or first > now or first <= not_before):
                return "unverified"
            if (now - first).total_seconds() > 2 * LOW_DISK_GRACE_SECONDS:
                return "unverified"
            if (audit_at - first).total_seconds() >= LOW_DISK_GRACE_SECONDS:
                return "healthy"
        else:
            first = audit_at
        reason = self._low_disk_clear_healthy_marker(work.last_reason)
        self.store.put(self._replace(
            work, phase=f"waiting_recheck:{resume_phase}",
            last_reason=f"{reason}; low_disk_healthy_audit_at={first.isoformat()},{drive},{threshold}".lstrip("; "),
        ))
        return "waiting"

    def _low_disk_powershell_records(
        self,
        work: OperationalWork,
        command: str,
        *,
        timeout_seconds: int = 60,
        require_json: bool = False,
    ) -> list[dict[str, Any]]:
        data = self._read_data(
            "endpoint.powershell.read",
            {
                "device_uid": work.device_uid,
                "command": command,
                "timeout_seconds": timeout_seconds,
            },
        )
        stdout = data.get("stdout") or data.get("text") or ""
        if require_json:
            try:
                raw = json.loads(stdout)
            except (TypeError, ValueError) as exc:
                raise OperationalAutonomyError("Low-disk cleanup diagnostic JSON is unverified") from exc
            if not isinstance(raw, Mapping) and (
                    not isinstance(raw, list) or not all(isinstance(row, Mapping) for row in raw)):
                raise OperationalAutonomyError("Low-disk cleanup diagnostic records are malformed")
        return parse_json_records(stdout)

    def _low_disk_collect_evidence(self, work: OperationalWork, drive: str) -> dict[str, Any]:
        # The reviewed diagnostic commands and cleanup component are C:-specific;
        # never present their results as root-cause evidence for another volume.
        if drive != "C:":
            raise OperationalAutonomyError("Low-disk root-cause diagnostics are not approved for this volume.")
        reads = (
            ("top_folders", TOP_FOLDER_COMMAND, 120),
            ("large_files", LARGE_FILE_COMMAND, 120),
            ("vss", VSS_COMMAND, 60),
            ("system_files", SYSTEM_FILE_COMMAND, 60),
            ("physical_disks", PHYSICAL_DISK_COMMAND, 60),
            ("reliability", RELIABILITY_COMMAND, 60),
            ("sysmon", SYSMON_COMMAND, 60),
            ("sysmon_dependencies", SYSMON_DEPENDENCY_COMMAND, 60),
            ("software_distribution", SOFTWARE_DISTRIBUTION_COMMAND, 90),
        )
        evidence: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for name, command, timeout_seconds in reads:
            try:
                evidence[name] = self._low_disk_powershell_records(
                    work,
                    command,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                evidence[name] = []
                errors[name] = f"{type(exc).__name__}: {str(exc)[:180]}"
        evidence["errors"] = errors
        return evidence

    def _low_disk_prior_ticket_count(self, work: OperationalWork) -> int:
        try:
            data = self._read_data(
                "service.ticket.search",
                {"company_id": work.company_id, "page_size": 100},
            )
        except Exception:
            return 0
        items = data.get("items")
        if not isinstance(items, list):
            items = data.get("tickets")
        if not isinstance(items, list):
            return 0
        hostname = work.hostname.casefold()
        return sum(
            1
            for item in items
            if isinstance(item, Mapping)
            and int(item.get("id") or 0) != work.ticket_id
            and "low disk" in str(item.get("title") or "").casefold()
            and hostname in str(item.get("title") or "").casefold()
        )

    def _low_disk_volume_baseline(
        self,
        work: OperationalWork,
    ) -> tuple[Mapping[str, Any], float, float, float, str]:
        audit = self._read_data(
            "endpoint.audit.read", {"resource_id": work.device_uid}
        )
        logical_disks = audit.get("logicalDisks")
        if logical_disks is None and isinstance(audit.get("audit"), Mapping):
            logical_disks = audit["audit"].get("logicalDisks")
        if not isinstance(logical_disks, list) or not logical_disks:
            raise OperationalAutonomyError(
                "Low-disk endpoint audit contained no logical-disk evidence."
            )
        fixed = [
            disk for disk in logical_disks
            if isinstance(disk, Mapping)
            and str(disk.get("description") or "").casefold() == "local fixed disk"
        ]
        target, _threshold = disk_trigger(work.title)
        choices = [disk for disk in fixed if target is None or
                   str(disk.get("diskIdentifier") or "").upper() == target]
        if len(choices) != 1:
            raise OperationalAutonomyError("Affected low-disk volume is not uniquely identified.")
        disk = choices[0]
        drive = str(disk.get("diskIdentifier") or "").upper()
        if not re.fullmatch(r"[A-Z]:", drive):
            raise OperationalAutonomyError("Affected low-disk volume has invalid identity.")
        try:
            size, free = volume_bytes(disk)
        except ValueError as exc:
            raise OperationalAutonomyError(str(exc)) from exc
        return disk, size, free, free / size * 100.0, drive

    def _low_disk_note(
        self,
        work: OperationalWork,
        *,
        size: float,
        free: float,
        free_pct: float,
        drive: str,
        findings: Sequence[str],
        health_text: str,
        recommendation_text: str,
        prior_count: int,
        action: str,
        changes: str,
        state: str,
    ) -> str:
        lines = [
            "STATUS",
            (
                f"{drive} has {free / (1024**3):.1f} GB free of "
                f"{size / (1024**3):.1f} GB ({free_pct:.1f}% free)."
            ),
            "",
            "NEXT STEP" if changes == "None" else "RESULT / NEXT STEP",
            recommendation_text,
            "",
            "KEY EVIDENCE",
        ]
        lines.extend(f"- {item}" for item in findings[:5])
        if prior_count:
            lines.append(f"- Recurrence: {prior_count} prior low-disk ticket(s) found for this endpoint.")
        if health_text:
            lines.extend(["", "DISK HEALTH", health_text])
        lines.extend(
            [
                "",
                "WHAT JASON DID",
                action,
                "",
                "CHANGES MADE",
                changes,
                "",
                "JASON STATE",
                state,
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def _low_disk_endpoint_role(endpoint: Mapping[str, Any]) -> tuple[bool, bool]:
        """Return protected and positively identified workstation flags."""
        role = endpoint.get("device_type")
        role_text = (
            json.dumps(role, sort_keys=True, default=str)
            if isinstance(role, (Mapping, list))
            else str(role or "")
        )
        role_material = (
            f"{role_text} "
            f"{endpoint.get('operating_system') or endpoint.get('operatingSystem') or ''}"
        ).casefold()
        protected = any(
            token in role_material
            for token in (
                "server",
                "domain controller",
                "hyper-v",
                "hyperv",
                "database",
                "backup repository",
            )
        )
        workstation = any(token in role_material for token in
                          ("workstation", "desktop", "laptop", "notebook", "windows 10", "windows 11"))
        return protected, workstation

    def _dispatch_low_disk_cleanup(self, work: OperationalWork, ticket: Mapping[str, Any]) -> None:
        """Revalidate a durable, exact scoped selection before any cleanup dispatch."""
        target, threshold = disk_trigger(work.title)
        match = re.fullmatch(r"Selected approved cleanup target=sysmon; low_disk_dispatch_audit_at=([^;,]+),C:,(\d+(?:\.\d+)?)", work.last_reason)
        selected_at = self._parse_iso_timestamp(match.group(1)) if match else None
        trigger_at = self._low_disk_ticket_trigger_at(work, ticket)
        now = datetime.now(timezone.utc)
        if (work.repair_attempts != 0 or work.job_uid or work.component_uid or target != "C:"
                or threshold is None or selected_at is None or trigger_at is None
                or float(match.group(2)) != threshold or not trigger_at < selected_at <= now
                or (now - selected_at).total_seconds() > LOW_DISK_GRACE_SECONDS):
            raise OperationalAutonomyError("Low-disk cleanup dispatch lacks a fresh exact scoped selection")
        if self._low_disk_link_repeat(work):
            return
        endpoint = self._read_record("endpoint.device.read", {"resource_id": work.device_uid})
        if not self._low_disk_exact_endpoint(work, endpoint):
            raise OperationalAutonomyError("Low-disk cleanup dispatch endpoint identity or availability unverified")
        protected, workstation = self._low_disk_endpoint_role(endpoint)
        if protected or not workstation:
            raise OperationalAutonomyError("Low-disk cleanup dispatch requires an exact unprotected workstation")
        _disk, _size, _free, free_pct, drive = self._low_disk_consistent_audit(work, endpoint)
        audited_at = self._low_disk_audit_time(endpoint)
        current_alerts = self._low_disk_open_alerts(work, drive)
        now = datetime.now(timezone.utc)
        if (drive != "C:" or audited_at is None or not selected_at <= audited_at <= now
                or (now - audited_at).total_seconds() > LOW_DISK_GRACE_SECONDS
                or free_pct > 100.0 - threshold or not current_alerts):
            raise OperationalAutonomyError("Low-disk cleanup dispatch lacks fresh matching open alert and unhealthy capacity")
        # The exact cleanup target and absence of active service dependencies
        # are rechecked, not inferred from an earlier selection note.
        sysmon = self._low_disk_powershell_records(work, SYSMON_COMMAND, require_json=True)
        dependencies = self._low_disk_powershell_records(work, SYSMON_DEPENDENCY_COMMAND, require_json=True)
        cleanup_kind, _ = choose_cleanup(sysmon=sysmon, sysmon_dependencies=dependencies,
                                         software_distribution=[], storage_health_risk=False)
        if (cleanup_kind != "sysmon"
                or (datetime.now(timezone.utc) - audited_at).total_seconds() > LOW_DISK_GRACE_SECONDS):
            raise OperationalAutonomyError("Low-disk cleanup target or dependency evidence changed before dispatch")
        self._dispatch_component(work, LOW_DISK_SYSMON_CLEANUP_NAME, "low_disk_cleanup_wait")

    def _investigate_low_disk(self, work: OperationalWork, ticket: Mapping[str, Any]) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if (
            endpoint_uid != work.device_uid
            or endpoint_hostname.casefold() != work.hostname.casefold()
        ):
            self._block(work, "Low-disk device identity changed during execution.")
            return
        if endpoint.get("online") is not True:
            access_state, deb = self._device_access_state(work, endpoint=endpoint)
            self.actions.execute(
                self._scope_for_work(work),
                "service.ticket.update",
                {"payload": {"id": work.ticket_id, "status": "Waiting Device Access"}},
            )
            if access_state == "deb_online_drmm_offline":
                self._document_deb_drmm_conflict(work, deb)
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_device_access:low_disk_investigate",
                    last_reason=self._device_wait_reason(access_state, deb),
                )
            )
            return

        trigger_at = self._low_disk_ticket_trigger_at(work, ticket)
        if self._low_disk_link_repeat(work):
            return
        _disk, size, free, free_pct, drive = self._low_disk_consistent_audit(work, endpoint)
        current_alerts = self._low_disk_open_alerts(work, drive)
        gate = self._low_disk_resolution_gate(
            work, endpoint=endpoint, drive=drive, free_pct=free_pct,
            alerts=current_alerts, resume_phase="low_disk_investigate", not_before=trigger_at,
        )
        if gate == "waiting":
            return
        if gate == "healthy":
            note = self._low_disk_note(
                work,
                size=size,
                free=free,
                free_pct=free_pct,
                drive=drive,
                findings=[],
                health_text="",
                recommendation_text=(
                    "The current DRMM low-disk monitor is healthy. The existing "
                    "Autotask-triggered cleanup appears to have resolved this incident."
                ),
                prior_count=0,
                action=(
                    "Verified sustained healthy free space from two distinct fresh audits "
                    "and confirmed the authoritative volume alert is no longer open."
                ),
                changes="None",
                state="complete",
            )
            self._write_note(work, note, "Jason - Low Disk - Resolution")
            self._complete_verified_ticket(
                work,
                reason=(
                    "Current low-disk monitor cleared after the existing Autotask cleanup "
                    "opportunity; ticket completion readback succeeded."
                ),
            )
            return

        work = self._replace(work, last_reason=self._low_disk_clear_healthy_marker(work.last_reason))
        if gate == "unverified":
            self._persist_human_review_escalation(
                work, reason="Low-disk volume, threshold, or fresh sustained recovery evidence unavailable.",
            )
            return
        grace_match = re.search(
            r"low_disk_grace_started_at=([^;]+)",
            str(work.last_reason or ""),
        )
        grace_started = (
            self._parse_iso_timestamp(grace_match.group(1).strip())
            if grace_match
            else None
        )
        if grace_started is None:
            grace_started = datetime.now(timezone.utc)
        grace_age = (datetime.now(timezone.utc) - grace_started).total_seconds()
        if grace_age < LOW_DISK_GRACE_SECONDS:
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_recheck:low_disk_investigate",
                    last_reason=(
                        f"low_disk_grace_started_at={grace_started.isoformat()}; "
                        "Waiting for the existing Autotask-triggered Disk Cleanup and "
                        "normal monitor propagation before deeper diagnostics."
                    ),
                )
            )
            return

        _target, used_threshold = disk_trigger(work.title)
        if drive != "C:":
            protected, _workstation = self._low_disk_endpoint_role(endpoint)
            note = self._low_disk_note(
                work, size=size, free=free, free_pct=free_pct, drive=drive,
                findings=[
                    f"{len(current_alerts)} authoritative open disk alert(s) for {drive}; "
                    f"ticket threshold {used_threshold:g}% used.",
                    "No volume-specific root-cause diagnostic has been approved for this drive.",
                ],
                health_text="",
                recommendation_text=(f"Technician review of {drive} is required. "
                    "No unattended cleanup is authorized for this volume."),
                prior_count=0,
                action="Verified exact volume capacity and current structured alert after the cleanup grace period.",
                changes="None", state="human_review",
            )
            self._write_note(work, note, "Jason - Low Disk - Human Review Required")
            self._persist_human_review_escalation(work, reason=(
                f"Protected/server role; {drive} requires volume-specific technician review."
                if protected else f"{drive} requires volume-specific technician review."
            ))
            return
        if current_alerts and used_threshold is not None and free_pct > 100.0 - used_threshold:
            self._persist_human_review_escalation(
                work, reason="Low-disk monitor remains open despite healthy measured free space; no cleanup authorized.",
            )
            return

        protected, _workstation = self._low_disk_endpoint_role(endpoint)

        alerts_data = self._read_data(
            "endpoint.alert.history.search", {"resource_id": work.device_uid}
        )
        alerts = alerts_data.get("alerts")
        if not isinstance(alerts, list):
            alerts = []
        storage_risk_hits = sum(
            1
            for alert in alerts
            if isinstance(alert, Mapping)
            and any(
                token in json.dumps(alert, sort_keys=True, default=str).casefold()
                for token in (
                    '"code":"7"',
                    '"code": "7"',
                    "bad block",
                    "ntfs",
                    "storport",
                    "storage controller",
                    "smart error",
                )
            )
        )

        evidence = self._low_disk_collect_evidence(work, drive)
        health_risk, health_text = storage_health_summary(
            evidence["physical_disks"],
            evidence["reliability"],
            storage_risk_hits,
        )
        safe_sysmon = (
            evidence["sysmon"]
            if "sysmon" not in evidence["errors"]
            else []
        )
        safe_sysmon_dependencies = evidence["sysmon_dependencies"]
        if "sysmon_dependencies" in evidence["errors"]:
            safe_sysmon_dependencies = [{"Name": "dependency evidence unavailable"}]
        safe_software_distribution = (
            evidence["software_distribution"]
            if "software_distribution" not in evidence["errors"]
            else []
        )
        cleanup_kind, cleanup_bytes = choose_cleanup(
            sysmon=safe_sysmon,
            sysmon_dependencies=safe_sysmon_dependencies,
            software_distribution=safe_software_distribution,
            storage_health_risk=health_risk,
        )
        artifacts = artifact_bytes(evidence["large_files"])
        software_review_bytes = sum(
            numeric(item.get("Bytes"))
            for item in safe_software_distribution
            if isinstance(item, Mapping)
        )
        findings = relevant_findings(
            top_folders=evidence["top_folders"],
            large_files=evidence["large_files"],
            vss=evidence["vss"],
            system_files=evidence["system_files"],
            sysmon=evidence["sysmon"],
            software_distribution=evidence["software_distribution"],
        )
        prior_count = self._low_disk_prior_ticket_count(work)
        recommendation_text = recommendation(
            alert_still_open=True,
            storage_health_risk=health_risk,
            cleanup_kind=cleanup_kind if not protected else None,
            cleanup_bytes=cleanup_bytes,
            artifact_bytes=artifacts,
        )
        if (
            not health_risk
            and not protected
            and cleanup_kind is None
            and software_review_bytes >= 1024**3
        ):
            recommendation_text = (
                f"Old SoftwareDistribution backup folders account for about "
                f"{software_review_bytes / (1024**3):.1f} GB. The current cleanup "
                "component is destructive/review-bound, so Jason will not run it "
                "unattended; technician review can approve cleanup if appropriate."
            )
        if evidence["errors"] and not findings:
            recommendation_text = (
                "Root-cause evidence was incomplete and no useful large-consumer result "
                "was returned. Technician review is required rather than guessing."
            )

        if health_risk or protected or (evidence["errors"] and not findings):
            reason = (
                "Storage-health evidence requires technician review."
                if health_risk
                else "Protected/server role requires technician review."
                if protected
                else "Low-disk root-cause evidence was incomplete."
            )
            note = self._low_disk_note(
                work,
                size=size,
                free=free,
                free_pct=free_pct,
                drive=drive,
                findings=findings,
                health_text=health_text,
                recommendation_text=recommendation_text,
                prior_count=prior_count,
                action=(
                    "Allowed the existing Autotask cleanup grace period, then collected "
                    "read-only folder/file, VSS, system-file, SMART/physical-disk, "
                    "reliability, and storage-event evidence."
                ),
                changes="None",
                state="human_review",
            )
            self._write_note(work, note, "Jason - Low Disk - Human Review Required")
            self._persist_human_review_escalation(work, reason=reason)
            return

        if cleanup_kind and drive == "C:" and current_alerts and work.repair_attempts == 0:
            note = self._low_disk_note(
                work,
                size=size,
                free=free,
                free_pct=free_pct,
                drive=drive,
                findings=findings,
                health_text=health_text,
                recommendation_text=recommendation_text,
                prior_count=prior_count,
                action=(
                    "Allowed the existing Autotask cleanup grace period and performed "
                    "read-only root-cause analysis. One narrow approved cleanup target "
                    "was positively identified."
                ),
                changes="None yet",
                state="remediating",
            )
            self._write_note(work, note, "Jason - Low Disk - Diagnostic")
            phase = "low_disk_sysmon_cleanup_dispatch"
            self.store.put(
                self._replace(
                    work,
                    phase=phase,
                    last_reason=(f"Selected approved cleanup target={cleanup_kind}; "
                                 f"low_disk_dispatch_audit_at={self._low_disk_audit_time(endpoint).isoformat()},C:,{used_threshold}"),
                )
            )
            return

        note = self._low_disk_note(
            work,
            size=size,
            free=free,
            free_pct=free_pct,
            drive=drive,
            findings=findings,
            health_text=health_text,
            recommendation_text=recommendation_text,
            prior_count=prior_count,
            action=(
                "Allowed the existing Autotask cleanup grace period and completed "
                "read-only root-cause analysis. No additional approved autonomous "
                "cleanup target was identified."
            ),
            changes="None",
            state="human_review",
        )
        self._write_note(work, note, "Jason - Low Disk - Human Review Required")
        self._persist_human_review_escalation(
            work,
            reason=(
                "Low-disk condition remains after the Autotask cleanup opportunity and "
                "no further approved autonomous cleanup target applies."
            ),
        )

    def _poll_low_disk_cleanup(self, work: OperationalWork) -> None:
        if not work.job_uid or work.component_uid != LOW_DISK_SYSMON_CLEANUP_UID:
            raise OperationalAutonomyError("Low Disk cleanup job identity is incomplete or changed")
        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = job_data.get("job") if isinstance(job_data.get("job"), Mapping) else job_data
        if job.get("resource_id") != work.job_uid:
            raise OperationalAutonomyError("Low Disk cleanup job readback identity is unverified")
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            return
        if status not in {"completed", "complete", "success", "succeeded", "finished"}:
            if status not in {"failed", "failure", "error", "cancelled", "canceled", "aborted"}:
                raise OperationalAutonomyError("Low Disk cleanup job outcome remains unverified")
            self._persist_human_review_escalation(
                work,
                reason=(
                    f"Approved Low Disk cleanup ended with provider status "
                    f"{status or 'unknown'}; no second cleanup was attempted."
                ),
                clear_job=True,
            )
            return

        component_name = LOW_DISK_SYSMON_CLEANUP_NAME
        completed_at = datetime.now(timezone.utc)
        self._write_note(
            work,
            (
                "STATUS\nApproved narrow Low Disk cleanup completed.\n\n"
                "NEXT STEP\nJason will independently re-read free space and the current "
                "DRMM low-disk monitor before considering the incident resolved.\n\n"
                f"WHAT JASON DID\nRan {component_name}; Job={work.job_uid}; "
                f"ProviderStatus={status}.\n\n"
                "CHANGES MADE\nOnly the exact approved cleanup target was modified. "
                "No user documents, application data, VSS, hibernation, pagefile, "
                "Recycle Bin, reboot, or service change was performed.\n\n"
                "JASON STATE\nverifying"
            ),
            "Jason - Low Disk - Remediation",
        )
        self.store.put(
            self._replace(
                work,
                phase="waiting_recheck:low_disk_verify",
                job_uid=None,
                component_uid=None,
                last_reason=(
                    f"low_disk_cleanup_completed_at={completed_at.isoformat()}; "
                    f"low_disk_cleanup_component={component_name}; "
                    "Waiting for free-space and monitor verification."
                ),
            )
        )

    def _verify_low_disk_cleanup(self, work: OperationalWork, ticket: Mapping[str, Any]) -> None:
        match = re.search(
            r"low_disk_cleanup_completed_at=([^;]+)",
            str(work.last_reason or ""),
        )
        completed_at = (
            self._parse_iso_timestamp(match.group(1).strip())
            if match
            else None
        )
        if completed_at is None:
            self._persist_human_review_escalation(
                work,
                reason="Low Disk cleanup verification timestamp is missing.",
            )
            return
        endpoint = self._read_record("endpoint.device.read", {"resource_id": work.device_uid})
        if not self._low_disk_exact_endpoint(work, endpoint):
            self._persist_human_review_escalation(work, reason="Low-disk verification endpoint is not available or exact.")
            return
        _disk, size, free, free_pct, drive = self._low_disk_consistent_audit(work, endpoint)
        if drive != "C:":
            self._persist_human_review_escalation(
                work, reason="Low-disk cleanup verification volume does not match the approved C: cleanup.",
            )
            return
        alerts = self._low_disk_open_alerts(work, drive)
        trigger_at = self._low_disk_ticket_trigger_at(work, ticket)
        gate = self._low_disk_resolution_gate(
            work, endpoint=endpoint, drive=drive, free_pct=free_pct,
            alerts=alerts, resume_phase="low_disk_verify",
            not_before=max(trigger_at, completed_at) if trigger_at else None,
        )
        if gate == "waiting":
            return
        if gate == "healthy":
            note = self._low_disk_note(
                work,
                size=size,
                free=free,
                free_pct=free_pct,
                drive=drive,
                findings=[],
                health_text="",
                recommendation_text=(
                    "The authoritative DRMM low-disk monitor is healthy after the one "
                    "approved cleanup. No additional cleanup or capacity action is required "
                    "from this incident."
                ),
                prior_count=0,
                action=(
                    "Verified sustained healthy free space from two distinct post-cleanup "
                    "audits and confirmed the authoritative volume alert is no longer open."
                ),
                changes="One approved narrow cleanup completed.",
                state="complete",
            )
            self._write_note(work, note, "Jason - Low Disk - Verification")
            self._complete_verified_ticket(
                work,
                reason=(
                    "One approved Low Disk cleanup completed and the authoritative "
                    "current monitor cleared; ticket completion readback succeeded."
                ),
            )
            return

        work = self._replace(work, last_reason=self._low_disk_clear_healthy_marker(work.last_reason))
        age = (datetime.now(timezone.utc) - completed_at).total_seconds()
        if age < LOW_DISK_GRACE_SECONDS:
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_recheck:low_disk_verify",
                    last_reason=work.last_reason,
                    updated_at=work.updated_at,
                )
            )
            return

        evidence = self._low_disk_collect_evidence(work, drive)
        health_risk, health_text = storage_health_summary(
            evidence["physical_disks"],
            evidence["reliability"],
            0,
        )
        findings = relevant_findings(
            top_folders=evidence["top_folders"],
            large_files=evidence["large_files"],
            vss=evidence["vss"],
            system_files=evidence["system_files"],
            sysmon=evidence["sysmon"],
            software_distribution=evidence["software_distribution"],
        )
        recommendation_text = recommendation(
            alert_still_open=True,
            storage_health_risk=health_risk,
            cleanup_kind=None,
            cleanup_bytes=0,
            artifact_bytes=artifact_bytes(evidence["large_files"]),
        )
        note = self._low_disk_note(
            work,
            size=size,
            free=free,
            free_pct=free_pct,
            drive=drive,
            findings=findings,
            health_text=health_text,
            recommendation_text=recommendation_text,
            prior_count=self._low_disk_prior_ticket_count(work),
            action=(
                "Verified the one approved cleanup completed, re-read free space, and "
                "re-ran read-only root-cause evidence after the monitor propagation window."
            ),
            changes="One approved narrow cleanup completed; no second cleanup attempted.",
            state="human_review",
        )
        self._write_note(work, note, "Jason - Low Disk - Human Review Required")
        self._persist_human_review_escalation(
            work,
            reason=(
                "Low-disk healthy free space and cleared monitor were not jointly verified "
                "after the one approved cleanup; technician review/capacity planning required."
            ),
        )

    @staticmethod
    def _parse_iso_timestamp(value: Any) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _backupiq_timestamp_from_reason(
        work: OperationalWork,
        key: str,
    ) -> datetime | None:
        match = re.search(
            rf"(?:^|;)\s*{re.escape(key)}=([^;]+)",
            str(work.last_reason or ""),
        )
        if match is None:
            return None
        return OperationalAutonomyMaintenance._parse_iso_timestamp(
            match.group(1).strip()
        )

    def _backupiq_exact_asset(
        self,
        work: OperationalWork,
    ) -> Mapping[str, Any] | None:
        selection = self._deb_asset_selection(
            company_id=work.company_id,
            hostname=work.hostname,
        )
        return (
            dict(selection.asset)
            if isinstance(selection.asset, Mapping)
            and selection.state
            not in {
                DebAvailabilityState.AMBIGUOUS,
                DebAvailabilityState.NOT_FOUND,
                DebAvailabilityState.UNAVAILABLE,
            }
            else None
        )

    def _investigate_backupiq(
        self,
        work: OperationalWork,
        ticket: Mapping[str, Any],
    ) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._block(work, "BackupIQ device identity changed during execution.")
            return

        asset_selection = self._deb_asset_selection(
            company_id=work.company_id,
            hostname=work.hostname,
        )
        asset = asset_selection.asset
        if not isinstance(asset, Mapping):
            classification = (
                "asset_identity_or_lifecycle_issue"
                if asset_selection.state is DebAvailabilityState.NOT_FOUND
                else "duplicate_or_ambiguous_provider_asset"
                if asset_selection.state is DebAvailabilityState.AMBIGUOUS
                else "provider_asset_evidence_unavailable"
            )
            self._write_note(
                work,
                (
                    "Jason autonomous BackupIQ diagnostic stopped before remediation. "
                    f"Device={work.hostname}; ExactProviderAssetMatches="
                    f"{asset_selection.exact_match_count}; "
                    f"Classification={classification}; "
                    f"SelectionReason={asset_selection.reason}. Exact DRMM/provider asset "
                    "identity was not safely established. No reinstall, clean install, "
                    "policy change, backup deletion, retention change, or other modifying "
                    "backup action was attempted."
                ),
                "Jason - BackupIQ - Asset Validation",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "BackupIQ provider asset identity was not safely established; "
                    "technician review required."
                ),
            )
            return

        provider_status = str(asset.get("status") or "").strip().casefold()
        provider_online = provider_status == "online"
        backup_enabled = asset.get("backupEnabled") is True
        last_success = self._parse_iso_timestamp(
            asset.get("lastSuccessfulBackupTimestamp")
        )
        last_online = self._parse_iso_timestamp(asset.get("lastOnlineTimestamp"))
        ticket_created = self._parse_iso_timestamp(ticket.get("createDate"))
        endpoint_online = endpoint.get("online") is True

        alert_data = self._read_data(
            "backup.backupiq.alert.search",
            {
                "company_id": work.company_id,
                "asset_name": work.hostname,
                "page_size": 100,
            },
        )
        alert_items = alert_data.get("items")
        if not isinstance(alert_items, list):
            self._block(work, "BackupIQ alert evidence is unavailable or malformed.")
            return

        recovered_after_ticket = (
            last_success is not None
            and ticket_created is not None
            and last_success >= ticket_created
        )

        if not backup_enabled:
            classification = "backup_configuration_issue"
        elif not endpoint_online and not provider_online:
            classification = "true_offline_both_sources"
        elif not endpoint_online and provider_online:
            classification = "drmm_only_offline_conflict"
        elif endpoint_online and not provider_online:
            classification = "backup_agent_connectivity_failure"
        elif recovered_after_ticket and not alert_items:
            classification = "stale_or_recovered_alert"
        elif recovered_after_ticket:
            classification = "persistent_backupiq_condition_after_success"
        elif endpoint_online and provider_online:
            classification = "backup_failure_or_stale_success"
        else:
            classification = "provider_endpoint_state_conflict"

        semantic_evidence_fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "classification": classification,
                    "endpoint_online": endpoint_online,
                    "provider_online": provider_online,
                    "backup_enabled": backup_enabled,
                    "last_success": last_success.isoformat() if last_success else None,
                    "last_online": last_online.isoformat() if last_online else None,
                    "current_alert_count": len(alert_items),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        note = (
            "Jason autonomous BackupIQ diagnostic completed using governed DRMM and "
            "Backup.net/UniView evidence. "
            f"Device={work.hostname}; DRMMOnline={'Yes' if endpoint_online else 'No'}; "
            f"ProviderAssetId={str(asset.get('id') or '')[:80] or 'unknown'}; "
            f"ProviderStatus={provider_status or 'unknown'}; "
            f"BackupEnabled={'Yes' if backup_enabled else 'No'}; "
            f"LastSuccessfulBackup={last_success.isoformat() if last_success else 'unknown'}; "
            f"LastProviderOnline={last_online.isoformat() if last_online else 'unknown'}; "
            f"CurrentBackupIQAlerts={len(alert_items)}; "
            f"Classification={classification}. "
        )

        if classification == "true_offline_both_sources":
            note += (
                "Both DRMM and Backup.net independently report the endpoint offline. "
                "This is the playbook's true-offline condition. No reinstall was attempted; "
                "Jason will retain ownership, release the active-work slot, and resume "
                "when the exact endpoint is available again."
            )
            self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
            self.actions.execute(
                self._scope_for_work(work),
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "status": "Waiting Device Access",
                    }
                },
            )
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_device_access:backupiq_investigate",
                    last_reason=(
                        "BackupIQ true-offline state verified by both DRMM and Backup.net; "
                        "waiting for exact endpoint access."
                    ),
                )
            )
            return

        if classification == "drmm_only_offline_conflict":
            note += (
                "DRMM alone reports the endpoint offline while Backup.net reports the "
                "provider asset online. This is contradictory availability evidence, not "
                "a true-offline condition. No reinstall was attempted."
            )
            self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "DRMM-only offline conflict: Backup.net remains online. "
                    "Moved to Help Desk I / Human Review with evidence."
                ),
            )
            return

        if classification == "backup_configuration_issue":
            note += (
                "Backup is disabled or provider configuration is not in the expected state. "
                "Policy/configuration changes remain outside autonomous remediation."
            )
            self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "BackupIQ configuration/policy condition requires technician review."
                ),
            )
            return

        if classification == "stale_or_recovered_alert":
            note += (
                "Both providers are online, Backup.net shows a successful backup at or "
                "after ticket creation, and no current BackupIQ alert remains. The alert "
                "is recovered/stale and can be completed automatically."
            )
            self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
            self._complete_verified_ticket(
                work,
                reason=(
                    "BackupIQ recovered/healthy evidence verified and ticket completion "
                    "readback succeeded."
                ),
            )
            return

        if classification in {
            "backup_agent_connectivity_failure",
            "persistent_backupiq_condition_after_success",
            "backup_failure_or_stale_success",
        }:
            if work.repair_attempts >= 1:
                note += (
                    "The single approved autonomous Endpoint Backup reinstall has already "
                    "been used for this incident cycle. Additional remediation requires "
                    "technician review."
                )
                self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
                self._persist_human_review_escalation(
                    work,
                    reason=(
                        "BackupIQ remains unhealthy after the one approved autonomous "
                        "reinstall attempt."
                    ),
                )
                return
            note += (
                "DRMM confirms the endpoint is online. The current evidence either shows "
                "Backup.net offline, an unresolved BackupIQ condition despite a recent "
                "successful backup, or a stale/failed backup while both providers are "
                "online. No lower-impact playbook repair fits this evidence, so the "
                "owner-approved standing-safe Endpoint Backup reinstall is the bounded "
                "fallback remediation."
            )
            self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
            self.store.put(
                self._replace(
                    work,
                    phase="backupiq_reinstall_dispatch",
                    last_reason=f"BackupIQ classification={classification}; reinstall approved.",
                )
            )
            return

        note += (
            "Availability/provider evidence does not match an approved autonomous branch. "
            "Technician review is required."
        )
        self._write_note(
                work,
                note,
                "Jason - BackupIQ - Diagnostic",
                semantic_class=classification,
                evidence_fingerprint=semantic_evidence_fingerprint,
                origin="autonomous",
            )
        self._persist_human_review_escalation(
            work,
            reason=(
                f"BackupIQ diagnostic classified {classification}; technician review required."
            ),
        )

    def _poll_backupiq_reinstall(self, work: OperationalWork) -> None:
        if not work.job_uid or not work.component_uid:
            raise OperationalAutonomyError("BackupIQ reinstall job identity is incomplete")

        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = job_data.get("job") if isinstance(job_data.get("job"), Mapping) else job_data
        if job.get("resource_id") != work.job_uid:
            raise OperationalAutonomyError("BackupIQ reinstall job readback identity is unverified")
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            started_at = self._backupiq_timestamp_from_reason(
                work, "backupiq_reinstall_started_at"
            )
            if started_at is None:
                self._persist_human_review_escalation(
                    work, reason=(
                        "BackupIQ reinstall job remains nonterminal, but the "
                        "trusted dispatch timestamp is missing. Technician "
                        "must verify the existing Datto job and ticket."
                    ),
                )
                return
            age_seconds = (datetime.now(timezone.utc) - started_at).total_seconds()
            if age_seconds >= BACKUPIQ_REINSTALL_JOB_STALL_SECONDS:
                # Provider active state does not prove failure. Persist
                # observation; never redispatch, cancel, restart or close.
                self._write_note(
                    work,
                    (
                        "Single approved Endpoint Backup reinstall is still "
                        f"nonterminal after {int(age_seconds / 60)} minutes. "
                        f"Job={work.job_uid}; Component={work.component_uid}; "
                        f"ProviderStatus={status}; Device={work.hostname}. "
                        "No second reinstall, job cancellation, endpoint restart, "
                        "or ticket completion attempted. Technician must verify "
                        "the exact Datto job and new backup result."
                    ),
                    "Jason - BackupIQ - Job Progress Review",
                )
                self._persist_human_review_escalation(
                    work, reason=(
                        "BackupIQ reinstall job remains nonterminal for at least "
                        f"{BACKUPIQ_REINSTALL_JOB_STALL_SECONDS // 60} minutes; "
                        f"job={work.job_uid}; status={status}. "
                        "Technician verify exact job; do not redispatch."
                    ),
                )
            return
        if status not in {"completed", "complete", "success", "succeeded", "finished"}:
            if status not in {"failed", "failure", "error", "cancelled", "canceled", "aborted"}:
                raise OperationalAutonomyError("BackupIQ reinstall job outcome remains unverified")
            self._write_note(
                work,
                (
                    "Jason's approved Endpoint Backup reinstall did not complete "
                    f"successfully. Job={work.job_uid}; ProviderStatus={status or 'unknown'}. "
                    "No second autonomous reinstall was attempted."
                ),
                "Jason - BackupIQ - Remediation",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Endpoint Backup reinstall failed or ended in a non-success terminal "
                    "state; technician review required."
                ),
                clear_job=True,
            )
            return

        started_at = self._backupiq_timestamp_from_reason(
            work, "backupiq_reinstall_started_at"
        )
        if started_at is None:
            self._persist_human_review_escalation(
                work,
                reason="BackupIQ reinstall verification baseline timestamp is missing.",
                clear_job=True,
            )
            return

        summary = "provider job completed successfully"
        try:
            output = self._read_data(
                "automation.job.output.read",
                {
                    "resource_id": work.job_uid,
                    "device_uid": work.device_uid,
                    "component_uid": work.component_uid,
                    "stream": "stdout",
                },
            )
            text = self._output_text(output)
            if text:
                summary = self._bounded_health_summary(text)
        except Exception:
            # Provider-side backup verification below is authoritative for incident
            # resolution, so unreadable installer stdout does not itself trigger a
            # second install or false failure.
            summary = "provider job succeeded; installer stdout unavailable"

        self._write_note(
            work,
            (
                "Jason ran the owner-approved standing-safe Endpoint Backup reinstall. "
                f"Component={BACKUPIQ_INSTALLER_NAME}; Job={work.job_uid}; "
                f"Result={summary}. Installer success is not incident resolution; "
                "Backup.net must report the exact asset online and a new successful "
                "backup after the reinstall baseline before completion."
            ),
            "Jason - BackupIQ - Remediation",
        )

        deadline = started_at.timestamp() + BACKUPIQ_REINSTALL_VERIFY_SECONDS
        deadline_at = datetime.fromtimestamp(deadline, tz=timezone.utc)
        self.store.put(
            self._replace(
                work,
                phase="waiting_recheck:backupiq_verify_reinstall",
                job_uid=None,
                component_uid=None,
                last_reason=(
                    f"backupiq_reinstall_started_at={started_at.isoformat()}; "
                    f"backupiq_verify_deadline_at={deadline_at.isoformat()}; "
                    "Reinstall completed; waiting for provider recovery and a new "
                    "successful backup."
                ),
            )
        )

    @staticmethod
    def _backupiq_progress_percent(asset: Mapping[str, Any]) -> float | None:
        """Only accept a documented numeric percentage; status alone is not progress."""
        for key in ("progressPercent", "progressPercentage", "percentComplete"):
            value = asset.get(key)
            if isinstance(value, bool) or value is None:
                continue
            try:
                percent = float(value)
            except (ValueError, TypeError):
                continue
            if 0 <= percent <= 100:
                return percent
        return None

    def _verify_backupiq_reinstall(self, work: OperationalWork) -> None:
        started_at = self._backupiq_timestamp_from_reason(
            work, "backupiq_reinstall_started_at"
        )
        deadline_at = self._backupiq_timestamp_from_reason(
            work, "backupiq_verify_deadline_at"
        )
        if started_at is None or deadline_at is None:
            self._persist_human_review_escalation(
                work,
                reason="BackupIQ post-reinstall verification timestamps are missing.",
            )
            return

        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._persist_human_review_escalation(
                work,
                reason="BackupIQ device identity changed during post-reinstall verification.",
            )
            return

        asset = self._backupiq_exact_asset(work)
        if asset is None:
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Exact Backup.net asset could not be uniquely re-established after reinstall."
                ),
            )
            return

        provider_status = str(asset.get("status") or "").strip().casefold()
        provider_online = provider_status == "online"
        endpoint_online = endpoint.get("online") is True
        backup_enabled = asset.get("backupEnabled") is True
        last_success = self._parse_iso_timestamp(
            asset.get("lastSuccessfulBackupTimestamp")
        )

        if not backup_enabled:
            self._persist_human_review_escalation(
                work,
                reason="Backup became disabled during post-reinstall verification.",
            )
            return

        if not endpoint_online and not provider_online:
            self.actions.execute(
                self._scope_for_work(work),
                "service.ticket.update",
                {
                    "payload": {
                        "id": work.ticket_id,
                        "status": "Waiting Device Access",
                    }
                },
            )
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_device_access:backupiq_verify_reinstall",
                    last_reason=work.last_reason,
                )
            )
            return

        if not endpoint_online and provider_online:
            self._write_note(
                work,
                (
                    "Post-reinstall verification found DRMM offline while Backup.net "
                    "remains online. This is contradictory availability evidence and "
                    "requires technician review."
                ),
                "Jason - BackupIQ - Verification",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "DRMM-only offline conflict during BackupIQ post-reinstall verification."
                ),
            )
            return

        if (
            endpoint_online
            and provider_online
            and last_success is not None
            and last_success > started_at
        ):
            self._write_note(
                work,
                (
                    "BackupIQ post-remediation verification succeeded. "
                    f"Device={work.hostname}; DRMMOnline=Yes; BackupNetOnline=Yes; "
                    f"NewSuccessfulBackup={last_success.isoformat()}; "
                    f"ReinstallBaseline={started_at.isoformat()}. "
                    "The successful backup occurred after remediation."
                ),
                "Jason - BackupIQ - Verification",
            )
            self._complete_verified_ticket(
                work,
                reason=(
                    "Endpoint Backup reinstall independently verified by Backup.net "
                    "online state and a new successful backup."
                ),
            )
            return

        # An initial full backup may legitimately take days. Extend the short
        # reinstall window ONLY with numeric progress evidence for this exact
        # asset. Persist observations so restarts cannot refresh the deadline
        # or mistake an unchanged in-progress label for ongoing progress.
        now = datetime.now(timezone.utc)
        progress = self._backupiq_progress_percent(asset)
        in_progress = provider_status in {"inprogress", "in_progress", "running"}
        baseline_match = re.search(
            r"(?:^|;)\s*backupiq_progress_percent=([0-9.]+)",
            str(work.last_reason or ""),
        )
        prior_progress = float(baseline_match.group(1)) if baseline_match else None
        last_advance = self._backupiq_timestamp_from_reason(
            work, "backupiq_progress_seen_at"
        )
        if endpoint_online and in_progress and progress is not None:
            advanced = prior_progress is None or progress > prior_progress
            if advanced:
                last_advance = now
            if last_advance is not None and progress >= (prior_progress or 0):
                max_deadline = started_at.timestamp() + BACKUPIQ_INITIAL_BACKUP_MAX_SECONDS
                stalled = (now - last_advance).total_seconds() >= BACKUPIQ_PROGRESS_STALL_SECONDS
                if not stalled and now.timestamp() < max_deadline:
                    self.store.put(self._replace(
                        work,
                        phase="waiting_recheck:backupiq_verify_reinstall",
                        last_reason=(
                            f"backupiq_reinstall_started_at={started_at.isoformat()}; "
                            f"backupiq_verify_deadline_at={deadline_at.isoformat()}; "
                            f"backupiq_progress_percent={progress}; "
                            f"backupiq_progress_seen_at={last_advance.isoformat()}; "
                            "Initial full backup underway; awaiting verified completion."
                        ),
                    ))
                    return
                # Progress stalled or seven-day ceiling reached. Fall through
                # to technician review, never silently mute a genuine failure.
                deadline_at = now
        if now >= deadline_at:
            self._write_note(
                work,
                (
                    "BackupIQ post-reinstall verification window expired without proving "
                    "a new successful backup after remediation. "
                    f"DRMMOnline={'Yes' if endpoint_online else 'No'}; "
                    f"BackupNetStatus={provider_status or 'unknown'}; "
                    f"LastSuccessfulBackup={last_success.isoformat() if last_success else 'unknown'}; "
                    f"ReinstallBaseline={started_at.isoformat()}."
                ),
                "Jason - BackupIQ - Verification",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "BackupIQ did not produce a verified new successful backup within "
                    "the bounded post-reinstall verification window."
                ),
            )
            return

        self.store.put(
            self._replace(
                work,
                phase="waiting_recheck:backupiq_verify_reinstall",
                last_reason=work.last_reason,
            )
        )

    @staticmethod
    def _unexpected_shutdown_alert(alert: Mapping[str, Any]) -> bool:
        context = alert.get("alertContext")
        if isinstance(context, Mapping):
            code = str(context.get("code") or "").strip()
            description = str(context.get("description") or "").casefold()
            if code == "6008" or (
                "previous system shutdown" in description
                and "unexpected" in description
            ):
                return True
        material = json.dumps(alert, sort_keys=True, default=str).casefold()
        return (
            "previous system shutdown" in material
            and "unexpected" in material
        )

    @staticmethod
    def _alert_timestamp_ms(alert: Mapping[str, Any]) -> int | None:
        value = alert.get("timestamp")
        if isinstance(value, bool):
            return None
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None

    @staticmethod
    def _physical_device(endpoint: Mapping[str, Any]) -> bool | None:
        device_type = endpoint.get("device_type")
        material = (
            json.dumps(device_type, sort_keys=True, default=str)
            if isinstance(device_type, (Mapping, list))
            else str(device_type or "")
        ).casefold()
        if any(token in material for token in ("virtual machine", "vmware", "virtualbox", "xen")):
            return False
        if any(
            token in material
            for token in (
                "main system chassis",
                "desktop",
                "laptop",
                "notebook",
                "workstation",
                "server",
            )
        ):
            return True
        return None

    def _unexpected_shutdown_powershell_records(
        self,
        work: OperationalWork,
        command: str,
        *,
        timeout_seconds: int = 60,
    ) -> list[dict[str, Any]]:
        data = self._read_data(
            "endpoint.powershell.read",
            {
                "device_uid": work.device_uid,
                "command": command,
                "timeout_seconds": timeout_seconds,
            },
        )
        stdout = data.get("stdout") or data.get("text") or ""
        return parse_json_records(stdout)

    def _unexpected_shutdown_health_evidence(
        self,
        work: OperationalWork,
    ) -> dict[str, Any]:
        reads = (
            ("events", SHUTDOWN_EVENT_COMMAND, 90),
            ("whea", WHEA_EVENT_COMMAND, 90),
            ("physical_disks", SHUTDOWN_PHYSICAL_DISK_COMMAND, 60),
            ("reliability", SHUTDOWN_RELIABILITY_COMMAND, 60),
            ("volumes", VOLUME_HEALTH_COMMAND, 60),
        )
        evidence: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for name, command, timeout_seconds in reads:
            try:
                evidence[name] = self._unexpected_shutdown_powershell_records(
                    work,
                    command,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                evidence[name] = []
                errors[name] = f"{type(exc).__name__}: {str(exc)[:180]}"
        evidence["errors"] = errors
        return evidence

    def _investigate_unexpected_shutdown(self, work: OperationalWork) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._block(work, "Unexpected-shutdown device identity changed during execution.")
            return
        if endpoint.get("online") is not True:
            access_state, deb = self._device_access_state(work, endpoint=endpoint)
            self.actions.execute(
                self._scope_for_work(work),
                "service.ticket.update",
                {"payload": {"id": work.ticket_id, "status": "Waiting Device Access"}},
            )
            if access_state == "deb_online_drmm_offline":
                self._document_deb_drmm_conflict(work, deb)
            self.store.put(
                self._replace(
                    work,
                    phase="waiting_device_access:shutdown_investigate",
                    last_reason=self._device_wait_reason(access_state, deb),
                )
            )
            return

        history = self._read_data(
            "endpoint.alert.history.search",
            {"resource_id": work.device_uid},
        )
        alerts = history.get("alerts")
        if not isinstance(alerts, list):
            self._block(work, "Unexpected-shutdown alert history is unavailable or malformed.")
            return
        shutdown_alerts = [
            item for item in alerts
            if isinstance(item, Mapping) and self._unexpected_shutdown_alert(item)
        ]
        incident = next(
            (
                item for item in shutdown_alerts
                if str(item.get("ticketNumber") or "").strip() == work.ticket_number
            ),
            None,
        )
        if incident is None and shutdown_alerts:
            incident = max(
                shutdown_alerts,
                key=lambda item: self._alert_timestamp_ms(item) or 0,
            )
        incident_ms = self._alert_timestamp_ms(incident) if incident is not None else None
        if incident_ms is None:
            self._escalate(
                work,
                "Exact shutdown incident timestamp could not be recovered from governed alert history.",
            )
            return

        thirty_days_ms = 30 * 24 * 60 * 60 * 1000
        recurrence = [
            item for item in shutdown_alerts
            if (
                (ts := self._alert_timestamp_ms(item)) is not None
                and incident_ms - thirty_days_ms <= ts <= incident_ms + 5 * 60 * 1000
            )
        ]

        site = str(endpoint.get("site") or "").strip()
        physical_hits: set[str] = set()
        correlated_event_times: list[int] = [incident_ms]
        active_physical_devices = 0
        ambiguous_peers = 0
        checked_peers = 0
        if self._physical_device(endpoint) is True:
            physical_hits.add(work.device_uid)
            active_physical_devices += 1
        if site:
            site_data = self._read_data("endpoint.device.search", {"site": site})
            matches = site_data.get("resource_matches")
            if isinstance(matches, list):
                for match in matches[:100]:
                    if not isinstance(match, Mapping):
                        continue
                    uid = str(match.get("resource_id") or "").strip()
                    if not uid or uid == work.device_uid:
                        continue
                    peer = self._read_record("endpoint.device.read", {"resource_id": uid})
                    physical = self._physical_device(peer)
                    if physical is None:
                        ambiguous_peers += 1
                        continue
                    if physical is False:
                        continue
                    checked_peers += 1
                    if peer.get("online") is True:
                        active_physical_devices += 1
                    peer_history = self._read_data(
                        "endpoint.alert.history.search", {"resource_id": uid}
                    )
                    peer_alerts = peer_history.get("alerts")
                    if not isinstance(peer_alerts, list):
                        ambiguous_peers += 1
                        continue
                    matching_times = [
                        ts
                        for item in peer_alerts
                        if isinstance(item, Mapping)
                        and self._unexpected_shutdown_alert(item)
                        and (ts := self._alert_timestamp_ms(item)) is not None
                        and abs(ts - incident_ms) <= INCIDENT_WINDOW_MS
                    ]
                    if matching_times:
                        physical_hits.add(uid)
                        correlated_event_times.append(min(matching_times))

        site_classification = classify_site_scope(
            affected_physical_devices=len(physical_hits),
            active_physical_devices=active_physical_devices,
            ambiguous_physical_devices=ambiguous_peers,
        )
        site_event = (
            site_event_id(site, min(correlated_event_times))
            if site_classification in {"SITE_ENVIRONMENTAL", "SITE_CORRELATED_SMALL_SITE"}
            else ""
        )

        health = self._unexpected_shutdown_health_evidence(work)
        if health["errors"]:
            self._write_note(
                work,
                (
                    "Jason unexpected-shutdown evidence collection was incomplete. "
                    f"Device={work.hostname}; SiteClassification={site_classification}; "
                    f"EvidenceErrors={json.dumps(health['errors'], sort_keys=True)[:700]}. "
                    "No repair, reboot, service change, firmware change, or disk mutation "
                    "was attempted."
                ),
                "Jason - Unexpected Shutdown - Diagnostic",
            )
            self._persist_human_review_escalation(
                work,
                reason="Unexpected-shutdown health evidence was incomplete.",
            )
            return

        storage_risk, storage_reasons = shutdown_storage_health_risk(
            events=health["events"],
            whea_events=health["whea"],
            physical_disks=health["physical_disks"],
            reliability=health["reliability"],
            volumes=health["volumes"],
        )
        shutdown_type = shutdown_character(health["events"])
        protected = shutdown_protected_role(endpoint)
        recurring = len(recurrence) >= 2 and site_classification not in {
            "SITE_ENVIRONMENTAL",
            "SITE_CORRELATED_SMALL_SITE",
        }
        independent_risk = storage_risk or protected or recurring

        note = (
            "STATUS\n"
            f"Unexpected shutdown classification for {work.hostname}: {site_classification}.\n\n"
            "KEY EVIDENCE\n"
            f"- IncidentTimestampMs={incident_ms}\n"
            f"- ShutdownCharacter={shutdown_type}\n"
            f"- ShutdownEvents30d={len(recurrence)}\n"
            f"- AffectedPhysicalDevicesPlusMinus15Min={len(physical_hits)}\n"
            f"- ActivePhysicalDevicesAtSite={active_physical_devices}\n"
            f"- PhysicalPeersChecked={checked_peers}\n"
            f"- AmbiguousPhysicalPeers={ambiguous_peers}\n"
            f"- SiteEventId={site_event or 'none'}\n"
            f"- StorageHealthRisk={'Yes' if storage_risk else 'No'}"
            + (
                f" ({'; '.join(storage_reasons)[:500]})"
                if storage_reasons
                else ""
            )
            + "\n"
            f"- ProtectedOrCriticalRole={'Yes' if protected else 'No'}\n"
            f"- IndependentDeviceRisk={'Yes' if independent_risk else 'No'}\n\n"
            "WHAT JASON DID\n"
            "Correlated same-site physical-device shutdown history and collected "
            "read-only Windows shutdown, WHEA, physical-disk, reliability, and volume-health evidence.\n\n"
            "CHANGES MADE\n"
            "None to the endpoint. No CHKDSK repair, storage repair, reboot, firmware/driver "
            "change, service interruption, or other disruptive action was attempted.\n\n"
            "JASON STATE\n"
        )

        if site_classification == "UNDETERMINED":
            note += "human_review"
            self._write_note(work, note, "Jason - Unexpected Shutdown - Correlation")
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Site-vs-device classification could not be proven from complete "
                    "same-site physical-device evidence."
                ),
            )
            return

        if independent_risk:
            note += "human_review"
            self._write_note(work, note, "Jason - Unexpected Shutdown - Diagnostic")
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Unexpected shutdown has independent device risk requiring technician "
                    "review despite site correlation."
                ),
            )
            return

        if site_classification == "DEVICE_SPECIFIC":
            note += "human_review"
            self._write_note(work, note, "Jason - Unexpected Shutdown - Device Specific")
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Unexpected shutdown is isolated to one physical device. No hardware "
                    "or storage damage is proven, but device-specific root cause requires "
                    "technician review before autonomous closure."
                ),
            )
            return

        note += "complete"
        self._write_note(work, note, "Jason - Unexpected Shutdown - Resolution")
        self._complete_verified_ticket(
            work,
            reason=(
                f"{site_classification} shutdown event verified with no independent "
                "device/storage risk; ticket completion readback succeeded."
            ),
        )

    def _investigate_post_error(self, work: OperationalWork) -> None:
        endpoint = self._read_record(
            "endpoint.device.read", {"resource_id": work.device_uid}
        )
        endpoint_uid = str(
            endpoint.get("resource_id")
            or endpoint.get("uid")
            or endpoint.get("deviceUid")
            or ""
        ).strip()
        endpoint_hostname = str(
            endpoint.get("hostname")
            or endpoint.get("hostName")
            or endpoint.get("name")
            or ""
        ).strip()
        if endpoint_uid != work.device_uid or endpoint_hostname.casefold() != work.hostname.casefold():
            self._block(work, "POST investigation device identity changed during execution.")
            return
        if endpoint.get("online") is not True:
            self._block(work, "POST investigation target went offline before evidence collection.")
            return

        history = self._read_data(
            "endpoint.alert.history.search",
            {"resource_id": work.device_uid},
        )
        alerts = history.get("alerts")
        if alerts is None and isinstance(history.get("data"), Mapping):
            alerts = history["data"].get("alerts")
        if not isinstance(alerts, list):
            self._block(work, "POST alert history evidence is unavailable or malformed.")
            return

        post_alerts: list[Mapping[str, Any]] = []
        unique_tickets: set[str] = set()
        for alert in alerts:
            if not isinstance(alert, Mapping):
                continue
            material = json.dumps(alert, sort_keys=True, default=str).casefold()
            if "power-on-self-test" not in material and "post errors occurred" not in material:
                continue
            post_alerts.append(alert)
            ticket_number = str(alert.get("ticketNumber") or "").strip()
            if ticket_number:
                unique_tickets.add(ticket_number)

        operating_system = str(
            endpoint.get("operating_system")
            or endpoint.get("operatingSystem")
            or ""
        ).strip()
        device_type = endpoint.get("device_type")
        device_type_text = (
            json.dumps(device_type, sort_keys=True, default=str)
            if isinstance(device_type, (Mapping, list))
            else str(device_type or "")
        )
        role_material = f"{operating_system} {device_type_text} {work.title}".casefold()
        protected_role = any(
            token in role_material
            for token in ("server", "hyper-v", "hyperv", "domain controller", "physical host")
        )
        recurring = len(unique_tickets) >= 2 or len(post_alerts) >= 2
        reboot_required = bool(endpoint.get("reboot_required"))

        note = (
            "Jason autonomous POST diagnostic completed using read-only provider evidence. "
            f"Device={work.hostname}; Online=True; OS={operating_system or 'unknown'}; "
            f"ProtectedRole={'Yes' if protected_role else 'No'}; "
            f"HistoricalPOSTAlerts={len(post_alerts)}; "
            f"HistoricalPOSTTickets={len(unique_tickets)}; "
            f"Recurring={'Yes' if recurring else 'No'}; "
            f"RebootRequired={'Yes' if reboot_required else 'No'}. "
            "No reboot, firmware change, hardware mutation, service change, or generic "
            "PowerShell was attempted. "
        )
        if protected_role:
            note += (
                "Protected server/hypervisor evidence requires technician review; "
                "automatic remediation and closure are not authorized."
            )
        elif recurring:
            note += (
                "Recurring POST evidence requires technician review; automatic closure "
                "is not authorized."
            )
        else:
            note += (
                "The baseline autonomous branch is diagnostic-only; closure remains "
                "gated until isolated-workstation acceptance is separately proven."
            )

        self._write_note(work, note, "Jason - Autonomous POST Diagnostic")
        self._persist_human_review_escalation(
            work,
            reason=(
                "POST diagnostic complete; protected/recurring/closure branch "
                "requires technician review."
                if protected_role or recurring
                else "POST diagnostic complete; isolated closure branch not yet promoted."
            ),
        )

    def _poll_security_log(self, work: OperationalWork) -> None:
        if not work.job_uid or not work.component_uid:
            self._block(work, "Persisted Security Log job identity is incomplete.")
            return
        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = job_data.get("job") if isinstance(job_data.get("job"), Mapping) else job_data
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            return
        if status in {"stale_or_unknown", "unknown"}:
            self._block(
                work,
                "Security Log job state became stale or unknown; no redispatch allowed.",
            )
            return
        if status not in {"completed", "complete", "success", "succeeded", "finished"}:
            self._escalate(
                work,
                f"Security Log job ended with provider status {status or 'unknown'}.",
            )
            return

        if work.phase == "security_repair_wait":
            self.store.put(
                self._replace(
                    work,
                    phase="security_verify_dispatch",
                    job_uid=None,
                    component_uid=None,
                    last_reason=(
                        "Security Log Self-Heal completed; independent Quick Test "
                        "verification is required."
                    ),
                )
            )
            return

        output = self._read_data(
            "automation.job.output.read",
            {
                "resource_id": work.job_uid,
                "device_uid": work.device_uid,
                "component_uid": work.component_uid,
                "stream": "stdout",
            },
        )
        text = self._output_text(output)
        if not text:
            self._block(work, "Security Log Quick Test produced no readable stdout.")
            return

        if self._status_healthy(text):
            summary = self._bounded_health_summary(text)
            body = (
                "Jason autonomous Security Log playbook verified the endpoint "
                f"Security Log healthy on {work.hostname}. "
                + (
                    "One standing-safe Security Log Self-Heal attempt was used. "
                    if work.repair_attempts
                    else "No repair was required. "
                )
                + f"Verification: {summary}. "
                "Alert/SOC side-effect correlation and cleanup remain a separately "
                "gated completion branch; no unrelated security alert or ticket was "
                "closed automatically."
            )
            self._write_note(work, body, "Jason - Autonomous Security Log Verification")
            self._persist_human_review_escalation(
                work,
                reason=(
                    "Security Log verified healthy; exact alert and process-generated "
                    "security-ticket cleanup remains separately gated."
                ),
                clear_job=True,
            )
            return

        if work.phase == "security_quick_wait" and work.repair_attempts == 0:
            self.store.put(
                self._replace(
                    work,
                    phase="security_repair_dispatch",
                    job_uid=None,
                    component_uid=None,
                    last_reason=(
                        "Security Log Quick Test confirmed unhealthy; one standing-safe "
                        "Self-Heal attempt is permitted."
                    ),
                )
            )
            return

        self._escalate(
            work,
            "Security Log remains unhealthy after the single standing-safe Self-Heal attempt.",
        )

    def _poll_dns_diagnostic(self, work: OperationalWork) -> None:
        if not work.job_uid or not work.component_uid:
            self._block(work, "Persisted DNS diagnostic job identity is incomplete.")
            return
        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = job_data.get("job") if isinstance(job_data.get("job"), Mapping) else job_data
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            return
        if status in {"stale_or_unknown", "unknown"}:
            self._block(
                work,
                "DNS diagnostic job state became stale or unknown; no redispatch allowed.",
            )
            return
        if status not in {"completed", "complete", "success", "succeeded", "finished"}:
            self._escalate(
                work,
                f"DNS diagnostic job ended with provider status {status or 'unknown'}.",
            )
            return

        output = self._read_data(
            "automation.job.output.read",
            {
                "resource_id": work.job_uid,
                "device_uid": work.device_uid,
                "component_uid": work.component_uid,
                "stream": "stdout",
            },
        )
        text = self._output_text(output)
        if not text:
            self._block(work, "DNS diagnostic completed without readable stdout.")
            return

        summary = self._bounded_health_summary(text)
        self._write_note(
            work,
            (
                "Jason autonomous DNS Agent diagnostic completed using the "
                "standing-safe dedicated diagnostic component. "
                f"Evidence summary: {summary}. "
                "No service restart, DNS/NIC change, reinstall, uninstall, registry "
                "change, or reboot was attempted. Repair/install remains separately "
                "gated pending its controlled acceptance."
            ),
            "Jason - Autonomous DNS Agent Diagnostic",
        )
        self._persist_human_review_escalation(
            work,
            reason=(
                "Standing-safe DNS diagnostic completed; remediation branch "
                "requires separate accepted authority."
            ),
            clear_job=True,
        )

    def _poll_job(self, work: OperationalWork) -> None:
        if not work.job_uid or not work.component_uid:
            self._block(work, "Persisted automation job identity is incomplete.")
            return
        job_data = self._read_data(
            "automation.job.read", {"resource_id": work.job_uid}
        )
        job = job_data.get("job") if isinstance(job_data.get("job"), Mapping) else job_data
        status = str(job.get("status") or "").strip().casefold()
        if status in {"active", "running", "queued", "pending", "scheduled"}:
            return
        if status in {"stale_or_unknown", "unknown"}:
            self._block(work, "Provider job state became stale or unknown; no redispatch allowed.")
            return

        successful_terminal = {
            "completed",
            "complete",
            "success",
            "succeeded",
            "finished",
        }
        if work.phase == "repair_wait":
            if status not in successful_terminal:
                self._escalate(
                    work,
                    f"EDR repair job ended with provider status {status or 'unknown'}.",
                )
                return
            self.store.put(
                self._replace(
                    work,
                    phase="verify_dispatch",
                    job_uid=None,
                    component_uid=None,
                    last_reason=(
                        "Repair job completed; authoritative health verification "
                        "required."
                    ),
                )
            )
            return

        if status not in successful_terminal:
            self._block(
                work,
                "Authoritative health job ended without provider success "
                f"(status={status or 'unknown'}); no remediation was dispatched.",
            )
            return

        output = self._read_data(
            "automation.job.output.read",
            {
                "resource_id": work.job_uid,
                "device_uid": work.device_uid,
                "component_uid": work.component_uid,
                "stream": "stdout",
            },
        )
        text = self._output_text(output)
        if not text:
            self._block(work, "Authoritative health job produced no readable stdout.")
            return

        if self._status_healthy(text):
            self._complete(work, text)
            return

        if work.phase == "health_wait" and work.repair_attempts == 0:
            self.store.put(
                self._replace(
                    work,
                    phase="repair_dispatch",
                    job_uid=None,
                    component_uid=None,
                    last_reason="Authoritative health check did not return Status=Healthy.",
                )
            )
            return

        self._escalate(
            work,
            "EDR/AV remains non-Healthy after the single standing-safe repair attempt.",
        )

    def _complete_verified_ticket(self, work: OperationalWork, *, reason: str) -> None:
        scope = self._scope_for_work(work)
        update_output = self.actions.execute(
            scope,
            "service.ticket.update",
            {"payload": {"id": work.ticket_id, "status": "Complete"}},
        )
        update_data = self._action_data(update_output)
        verification = update_data.get("jasonVerification")
        verified_fields = verification.get("verifiedFields") if isinstance(verification, Mapping) else None
        if (
            not isinstance(verification, Mapping)
            or verification.get("readbackVerified") is not True
            or not isinstance(verified_fields, Sequence)
            or isinstance(verified_fields, (str, bytes))
            or "status" not in {str(value) for value in verified_fields}
        ):
            raise OperationalAutonomyError(
                "ticket completion readback did not verify the requested status"
            )
        self.store.put(
            self._replace(
                work,
                phase="complete",
                job_uid=None,
                component_uid=None,
                last_reason=reason,
            )
        )
        self._notify_ticket_event(work, "status_change", "Complete")

    def _notify_patch_completion(
        self,
        work: OperationalWork,
        *,
        patch_summary: str,
    ) -> None:
        if self.completion_notifier is None:
            return
        fingerprint = hashlib.sha256(
            (
                "patch_completed|"
                + work.ticket_number
                + "|"
                + work.hostname
                + "|"
                + patch_summary
            ).encode("utf-8")
        ).hexdigest()
        note_title = "Teams - Autonomous Patch Completion"
        if (
            self.store.last_note_fingerprint(
                work.ticket_id,
                work.playbook_id,
                note_title,
            )
            == fingerprint
        ):
            return
        arguments = {
            "ticket_number": work.ticket_number[:80],
            "hostname": work.hostname[:120],
            "patch_summary": patch_summary[:300],
        }
        if callable(getattr(self.store, "queue_teams_notification", None)):
            try:
                self.store.queue_teams_notification(
                    ticket_id=work.ticket_id,
                    playbook_id=work.playbook_id,
                    note_title=note_title,
                    fingerprint=fingerprint,
                    event_type="patch_completed",
                    arguments=arguments,
                    now=datetime.now(timezone.utc),
                )
                # The independent notification maintenance drains this outbox.
            except Exception:
                pass  # Verified PSA state is authoritative, not Teams transport.
            return
        try:
            self.completion_notifier.send("patch_completed", **arguments)
            self.store.remember_note_fingerprint(
                work.ticket_id, work.playbook_id, note_title, fingerprint,
            )
        except Exception as exc:
            self._audit_diagnostic("ticket_teams_notification_failed", {
                "ticket_id": work.ticket_id,
                "event_type": "patch_completed",
                "error_type": type(exc).__name__,
            })

    def _complete(self, work: OperationalWork, stdout: str) -> None:
        summary = self._bounded_health_summary(stdout)
        note = (
            "Jason autonomous EDR/AV playbook completed. "
            f"Endpoint {work.hostname} returned authoritative Status=Healthy"
            + (" after one standing-safe repair attempt." if work.repair_attempts else ".")
            + f" Verification: {summary}. Autotask terminal status readback verified."
        )
        self._complete_verified_ticket(
            work,
            reason="Verified healthy and ticket completion readback succeeded.",
        )
        self._write_note(work, note, "Jason - Autonomous EDR/AV Resolution")

    def _escalate(self, work: OperationalWork, reason: str) -> None:
        if work.playbook_id == IDLE_LOG_OFF_SCOPE.playbook_id:
            body = (
                "Jason autonomous Idle Log Off diagnostic stopped for technician review. "
                f"{reason} The setter was not run and no alert resolution, forced logoff, "
                "policy change, generic PowerShell, reboot, or other modifying action was attempted."
            )
            title = "Jason - Autonomous Idle Log Off Escalation"
        elif work.playbook_id == DISK_BAD_BLOCK_SCOPE.playbook_id:
            body = (
                "Jason autonomous Disk Event ID 7 diagnostic stopped for technician review. "
                f"{reason} No disk repair, CHKDSK repair, formatting, firmware/driver "
                "change, alert resolution, ticket completion, reboot, or other modifying "
                "action was attempted."
            )
            title = "Jason - Autonomous Disk Event ID 7 Escalation"
        elif work.playbook_id == VULSCAN_SCOPE.playbook_id:
            body = (
                "Jason autonomous VulScan diagnostic stopped for technician review. "
                f"{reason} No patch approval, forced install, Windows Update repair, "
                "WSUS-policy change, reboot scheduling, reboot, or other modifying action "
                "was attempted."
            )
            title = "Jason - Autonomous VulScan Escalation"
        elif work.playbook_id == LOW_DISK_SCOPE.playbook_id:
            body = (
                "Jason autonomous low-disk diagnostic stopped for technician review. "
                f"{reason} No file deletion, cleanup component, BitLocker change, reboot, "
                "service change, or other user-disruptive action was attempted."
            )
            title = "Jason - Autonomous Low Disk Escalation"
        elif work.playbook_id == BACKUPIQ_SCOPE.playbook_id:
            body = (
                "Jason autonomous BackupIQ work stopped for technician review. "
                f"{reason} "
                + (
                    "One owner-approved bounded Endpoint Backup reinstall was attempted. "
                    if work.repair_attempts
                    else "No Endpoint Backup reinstall was attempted. "
                )
                + "No clean install/new-asset lifecycle mutation, backup deletion, "
                "retention/policy change, restore, credential disclosure, reboot, or "
                "other unrelated modifying backup action was attempted."
            )
            title = "Jason - Autonomous BackupIQ Escalation"
        elif work.playbook_id == UNEXPECTED_SHUTDOWN_SCOPE.playbook_id:
            body = (
                "Jason autonomous unexpected-shutdown diagnostic stopped for technician review. "
                f"{reason} No reboot, shutdown, firmware change, storage repair, service "
                "change, or PowerShell action was attempted."
            )
            title = "Jason - Autonomous Unexpected Shutdown Escalation"
        elif work.playbook_id == POST_SCOPE.playbook_id:
            body = (
                "Jason autonomous POST diagnostic stopped for technician review. "
                f"{reason} No reboot, firmware change, hardware mutation, service "
                "change, or generic PowerShell was attempted."
            )
            title = "Jason - Autonomous POST Diagnostic Escalation"
        elif work.playbook_id == SECURITY_LOG_SCOPE.playbook_id:
            body = (
                "Jason autonomous Security Log playbook stopped for technician review. "
                f"{reason} No reboot, generic PowerShell, or unrelated endpoint/security "
                "action was attempted."
            )
            title = "Jason - Autonomous Security Log Escalation"
        elif work.playbook_id == DNS_SCOPE.playbook_id:
            body = (
                "Jason autonomous DNS Agent diagnostic stopped for technician review. "
                f"{reason} No service restart, DNS/NIC change, reinstall, uninstall, "
                "registry change, generic PowerShell, or reboot was attempted."
            )
            title = "Jason - Autonomous DNS Agent Escalation"
        else:
            body = (
                "Jason autonomous EDR/AV playbook stopped for technician review. "
                f"{reason} No reboot, clean uninstall, generic PowerShell, or other "
                "user-disruptive action was attempted."
            )
            title = "Jason - Autonomous EDR/AV Escalation"
        self._write_note(work, body, title)
        self._persist_human_review_escalation(
            work,
            reason=reason,
            clear_job=True,
        )

    def _persist_human_review_escalation(
        self,
        work: OperationalWork,
        *,
        reason: str,
        clear_job: bool = False,
    ) -> None:
        if work.playbook_id in {
            BACKUPIQ_SCOPE.playbook_id,
            LOW_DISK_SCOPE.playbook_id,
        }:
            self._handoff_to_helpdesk(work, status="Human Review")
        else:
            self._handoff_to_helpdesk(work)
        changes: dict[str, Any] = {
            "phase": "escalated",
            "last_reason": reason,
        }
        if clear_job:
            changes["job_uid"] = None
            changes["component_uid"] = None
        self.store.put(self._replace(work, **changes))

    @staticmethod
    def _vulscan_first_not_approved_at(work: OperationalWork) -> datetime | None:
        match = re.search(
            r"first_not_approved_at=([^;]+)",
            str(work.last_reason or ""),
        )
        if match is None:
            return None
        try:
            parsed = datetime.fromisoformat(match.group(1).strip())
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _handoff_vulscan_approval_review(self, work: OperationalWork) -> None:
        scope = self._scope_for_work(work)
        handoff = self.actions.execute(
            scope,
            "service.ticket.update",
            {
                "payload": {
                    "id": work.ticket_id,
                    "queueID": "Help Desk I",
                    "status": "Human Review",
                }
            },
        )
        handoff_data = self._action_data(handoff)
        verification = handoff_data.get("jasonVerification")
        verified_fields = (
            verification.get("verifiedFields")
            if isinstance(verification, Mapping)
            else None
        )
        verified = (
            verification.get("readbackVerified") is True
            and isinstance(verified_fields, Sequence)
            and not isinstance(verified_fields, (str, bytes))
            and {"queueID", "status"}.issubset(
                {str(value) for value in verified_fields}
            )
        ) if isinstance(verification, Mapping) else False
        if not verified:
            raise OperationalAutonomyError(
                "VulScan approval-review handoff readback did not verify queue and status"
            )

    def _handoff_to_helpdesk(
        self,
        work: OperationalWork,
        *,
        status: str = "New",
    ) -> None:
        # Human-review work must not be stranded in Jason's queue. Return it to
        # Help Desk I with an actionable status and require provider readback.
        scope = self._scope_for_work(work)
        handoff = self.actions.execute(
            scope,
            "service.ticket.update",
            {
                "payload": {
                    "id": work.ticket_id,
                    "queueID": "Help Desk I",
                    "status": status,
                }
            },
        )
        handoff_data = self._action_data(handoff)
        verification = handoff_data.get("jasonVerification")
        verified_fields = (
            verification.get("verifiedFields")
            if isinstance(verification, Mapping)
            else None
        )
        verified = (
            verification.get("readbackVerified") is True
            and isinstance(verified_fields, Sequence)
            and not isinstance(verified_fields, (str, bytes))
            and {"queueID", "status"}.issubset(
                {str(value) for value in verified_fields}
            )
        ) if isinstance(verification, Mapping) else False
        if not verified:
            raise OperationalAutonomyError(
                "human-review handoff readback did not verify queue and status"
            )

    def _maybe_sync_jason_activity(self, work: OperationalWork) -> None:
        rows = self.store.ticket_activity(work.ticket_id)
        chunks = render_activity_chunks(rows)
        if not chunks:
            return
        notes = self._read_data(
            "service.ticket.notes.search",
            {"ticket_id": work.ticket_id},
        ).get("items")
        notes = notes if isinstance(notes, list) else []
        for title, body in chunks:
            existing = exact_named_note(notes, title=title)
            if existing is not None and str(existing.get("description") or "") == body:
                continue
            mutation = managed_note_mutation(
                ticket_id=work.ticket_id,
                title=title,
                body=body,
                notes=notes,
            )
            self.actions.execute(
                JASON_ACTIVITY_SCOPE,
                mutation.capability,
                {"payload": dict(mutation.payload)},
            )
            if existing is None:
                notes.append(
                    {
                        "id": -1,
                        "title": title,
                        "description": body,
                    }
                )

    def _maybe_write_gpt_insights(self, candidate) -> None:
        """Maintain one evidence-first technician-assist note for eligible Help Desk I/New work."""
        if str(candidate.source_queue).strip().casefold() != "help desk i":
            return
        source_status = str(
            candidate.context.get("_jason_source_status_label") or ""
        ).strip().casefold()
        if source_status != "new":
            return
        if not self._scope_is_promoted(GPT_INSIGHTS_SCOPE):
            return

        ticket_id = int(candidate.resource_id)
        context = candidate.context
        title = str(context.get("title") or "").strip()
        description = str(context.get("description") or "").strip()
        category = classify_gpt_insights_ticket(title, description)

        notes = self._read_data("service.ticket.notes.search", {"ticket_id": ticket_id}).get("items")
        notes = notes if isinstance(notes, list) else []
        base_note = exact_named_note(notes, title=GPT_INSIGHTS_TITLE)
        has_base = base_note is not None

        company_id = self._company_id(context.get("companyID"))
        device_name = None
        device_online = None
        last_seen = None
        operating_system = None
        connection = None
        unresolved = None
        ci_value = context.get("configurationItemID")
        if ci_value not in (None, "", 0, "0"):
            try:
                ci_id = self._positive_int(ci_value, "configuration item id")
                ci = self._read_data("service.configuration.read", {"resource_id": ci_id})
                if isinstance(ci.get("item"), Mapping):
                    ci = dict(ci["item"])
                if self._company_id(ci.get("companyID")) == company_id and ci.get("isActive") is True:
                    device_uid = str(ci.get("referenceNumber") or "").strip()
                    device_name = str(ci.get("referenceTitle") or "").strip() or None
                    if device_uid:
                        endpoint = self._read_record("endpoint.device.read", {"resource_id": device_uid})
                        device_online = endpoint.get("online") if isinstance(endpoint.get("online"), bool) else None
                        operating_system = str(endpoint.get("operatingSystem") or endpoint.get("operating_system") or "").strip() or None
                        last_seen = str(endpoint.get("lastSeen") or endpoint.get("last_seen") or endpoint.get("lastAuditDate") or endpoint.get("last_audit_date") or "").strip() or None
                        if category == "network" and device_online is True:
                            try:
                                data = self._read_data(
                                    "endpoint.powershell.read",
                                    {"device_uid": device_uid, "command": GPT_INSIGHTS_NETWORK_COMMAND, "timeout_seconds": 45},
                                )
                                records = parse_json_records(data.get("stdout") or data.get("text") or "")
                                connection = gpt_insights_connection_summary(records)
                            except Exception:
                                connection = None
                else:
                    unresolved = "The associated configuration item could not be verified as one active same-company device."
            except Exception:
                unresolved = "Device evidence could not be safely resolved from the ticket association."
        else:
            unresolved = "No configuration item is associated and Jason could not safely infer a device from authoritative ticket fields."

        related_titles: list[str] = []
        if company_id > 0:
            try:
                data = self._read_data("service.ticket.search", {"company_id": company_id, "page_size": 100})
                items = data.get("items") if isinstance(data.get("items"), list) else data.get("tickets")
                if isinstance(items, list):
                    tokens = {token for token in re.findall(r"[a-z0-9]{4,}", f"{title} {description}".casefold()) if token not in {"with", "from", "this", "that", "have", "user", "computer"}}
                    for other in items:
                        if not isinstance(other, Mapping) or int(other.get("id") or 0) == ticket_id:
                            continue
                        other_title = str(other.get("title") or "").strip()
                        other_tokens = set(re.findall(r"[a-z0-9]{4,}", other_title.casefold()))
                        if tokens and len(tokens & other_tokens) >= 1:
                            related_titles.append(other_title)
            except Exception:
                pass
        site_correlation = None
        if category == "network":
            site_correlation = (
                "Multiple potentially related same-company tickets are visible; confirm site/peer-device correlation before treating this as endpoint-only."
                if len(related_titles) >= 2
                else "No site-wide conclusion is established from the currently available correlated ticket evidence."
            )

        evidence = InsightEvidence(
            category=category,
            ticket_number=str(context.get("ticketNumber") or candidate.resource_id),
            ticket_title=title,
            device_name=device_name,
            device_online=device_online,
            last_seen=last_seen,
            operating_system=operating_system,
            connection_summary=connection,
            related_ticket_count=len(related_titles),
            related_ticket_titles=tuple(related_titles[:3]),
            site_correlation=site_correlation,
            unresolved_reason=unresolved,
        )
        fingerprint = gpt_insights_fingerprint(evidence)
        prior = self.store.augmentation_state(ticket_id, GPT_INSIGHTS_AUGMENTATION_ID)
        prior_fingerprint = str(prior.get("evidence_fingerprint") or "") if prior else ""

        # If Autotask already has the base note but local state is absent, seed state
        # rather than creating an ungrounded duplicate/update after a database reset.
        if has_base and not prior:
            self.store.remember_augmentation_state(
                ticket_id=ticket_id, augmentation_id=GPT_INSIGHTS_AUGMENTATION_ID,
                source_version=str(candidate.source_version or "") or None,
                classification=category, evidence_fingerprint=fingerprint,
            )
            return
        if prior_fingerprint == fingerprint:
            return

        body = render_gpt_insight(evidence)
        mutation = managed_note_mutation(
            ticket_id=ticket_id,
            title=GPT_INSIGHTS_TITLE,
            body=body,
            notes=notes,
        )
        self.actions.execute(
            GPT_INSIGHTS_SCOPE,
            mutation.capability,
            {"payload": dict(mutation.payload)},
        )
        self.store.remember_augmentation_state(
            ticket_id=ticket_id, augmentation_id=GPT_INSIGHTS_AUGMENTATION_ID,
            source_version=str(candidate.source_version or "") or None,
            classification=category, evidence_fingerprint=fingerprint,
        )
        self._audit_diagnostic(
            "gpt_insights.note.created",
            {
                "ticket_id": ticket_id,
                "update": has_base,
                "category": category,
            },
        )

    def _assigned_new_ticket_is_unworked(self, candidate) -> bool:
        """Return True only for assigned New tickets with no technician-authored notes.

        Workflow/system notes, GPT Insights, customer/contact notes, and Jason's own
        notes do not establish human technician ownership. Read failure fails closed.
        """
        status_label = str(
            candidate.context.get("_jason_source_status_label") or ""
        ).strip()
        if status_label.casefold() != "new":
            return False
        try:
            result = self.reads.execute(
                "service.ticket.notes.search",
                {"ticket_id": int(candidate.resource_id)},
            )
        except Exception:
            return False
        evidence = result.get("evidence") if isinstance(result, Mapping) else None
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        items = data.get("items") if isinstance(data, Mapping) else None
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            return False

        owned_ids = set(
            getattr(
                getattr(self.queue_source, "config", None),
                "owned_resource_ids",
                (),
            )
            or ()
        )
        for note in items:
            if not isinstance(note, Mapping):
                continue
            title = str(note.get("title") or "").casefold()
            description = str(note.get("description") or "").casefold()
            if "gpt insight" in title or "gpt insight" in description:
                continue
            if note.get("createdByContactID") is not None:
                continue
            creator = note.get("creatorResourceID")
            try:
                creator_id = int(creator) if creator is not None else None
            except (TypeError, ValueError):
                creator_id = None
            if creator_id is None:
                continue
            if creator_id == 4 or creator_id in owned_ids:
                continue
            if self._resource_is_automation_identity(creator_id):
                continue
            return False
        return True

    def _resource_is_automation_identity(self, resource_id: int) -> bool:
        cached = self._resource_automation_cache.get(resource_id)
        if cached is not None:
            return cached
        try:
            result = self.reads.execute(
                "service.resource.read",
                {"resource_id": resource_id},
            )
        except Exception:
            self._resource_automation_cache[resource_id] = False
            return False
        evidence = result.get("evidence") if isinstance(result, Mapping) else None
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        item = data.get("item") if isinstance(data, Mapping) else None
        if not isinstance(item, Mapping):
            self._resource_automation_cache[resource_id] = False
            return False
        automation_identity = int(item.get("licenseType") or 0) == 7
        self._resource_automation_cache[resource_id] = automation_identity
        return automation_identity

    def _block(self, work: OperationalWork, reason: str) -> None:
        try:
            self._write_note(
                work,
                "Jason autonomous work blocked safely. " + reason,
                "Jason - Autonomous Work Blocked",
            )
        except (OperationalAutonomyError, PermissionError, TimeoutError, ConnectionError) as exc:
            self._ticket_cycle_diagnostic(
                "autonomy.ticket_block_note.failed",
                {"ticket_id": work.ticket_id, "error_type": type(exc).__name__},
            )
        finally:
            self.store.put(
                self._replace(
                    work,
                    phase="blocked",
                    # A blocked job may still be running or have an unknown
                    # outcome. Preserve its identity for verification, never
                    # infer that a successful explanatory note retired it.
                    job_uid=work.job_uid,
                    component_uid=work.component_uid,
                    last_reason=reason,
                )
            )

    @staticmethod
    def _exact_deferred_identity(candidate, scope, error: Exception) -> bool:
        if not isinstance(error, DeviceAccessDeferred) or not isinstance(error.work, OperationalWork):
            return False
        return (
            error.work.ticket_id == int(candidate.resource_id)
            and error.work.playbook_id == scope.playbook_id
            and str(candidate.context.get("ticketNumber") or error.work.ticket_number) == error.work.ticket_number
        )

    def _record_admission_failure_isolated(self, candidate, scope, error: Exception) -> bool:
        try:
            self._record_admission_failure(candidate, scope, error)
            return True
        except (OperationalAutonomyError, PermissionError, TimeoutError, ConnectionError) as exc:
            if self._exact_deferred_identity(candidate, scope, error):
                # Preserve exact local identity; a later recheck must still
                # verify PSA status before it can resume any provider work.
                self.store.put(self._replace(
                    error.work, phase="waiting_device_access:claim",
                    last_reason=str(error)[:500],
                ))
            self._ticket_cycle_diagnostic(
                "autonomy.ticket_admission_failure_record.failed",
                {"ticket_id": int(candidate.resource_id), "error_type": type(exc).__name__},
            )
            return False

    def _record_admission_failure(
        self, candidate, scope: PlaybookScope, error: Exception
    ) -> None:
        # Offline is transient and must not consume an active-work slot. For a
        # ticket already owned by Jason, reflect that state explicitly in
        # Autotask exactly once. The queue source continues to reconcile
        # Waiting Device Access tickets, so the normal claim path restores In
        # Progress automatically as soon as the exact DRMM endpoint is online.
        message = str(error).casefold()
        if isinstance(error, DeviceAccessDeferred) and not self._exact_deferred_identity(candidate, scope, error):
            raise OperationalAutonomyError("deferred ticket identity does not match candidate")
        if isinstance(error, BackupIQManagedEndpointMissing):
            ticket_id = int(candidate.resource_id)
            context = candidate.context
            work = OperationalWork(
                ticket_id=ticket_id,
                ticket_number=str(context.get("ticketNumber") or ticket_id),
                title=str(context.get("title") or ""),
                playbook_id=scope.playbook_id,
                source_queue=str(candidate.source_queue),
                company_id=error.company_id,
                configuration_item_id=error.ci_id,
                device_uid="",
                hostname=error.hostname,
                phase="escalated",
                last_reason=str(error)[:500],
                source_version=(str(candidate.source_version or "").strip() or None),
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            self._write_note(
                work,
                (
                    "Jason verified the BackupIQ provider asset and Autotask configuration, "
                    "but the corresponding managed Datto RMM endpoint is no longer present. "
                    f"Device={error.hostname}; AutotaskCompanyID={error.company_id}; "
                    f"ConfigurationItemID={error.ci_id}; BackupProviderStatus={error.provider_status or 'unknown'}. "
                    "No reinstall, backup deletion, retention change, or endpoint mutation was attempted. "
                    "Technician review is required to determine whether the device was retired, replaced, "
                    "or needs to be restored to managed RMM coverage."
                ),
                "Jason - BackupIQ - Managed Endpoint Missing",
            )
            self._persist_human_review_escalation(
                work,
                reason=(
                    "BackupIQ asset and Autotask CI are proven, but no managed Datto RMM endpoint exists."
                ),
            )
            return
        if (
            "endpoint is not currently online" in message
            or "drmm access unavailable while deb reports endpoint online" in message
        ):
            status_label = str(
                candidate.context.get("_jason_source_status_label") or ""
            ).strip()
            if (
                str(candidate.source_queue).strip().casefold() == "jason"
                and candidate.owned_by_jason
                and status_label.casefold() != "waiting device access"
            ):
                if not self._exact_deferred_identity(candidate, scope, error):
                    raise OperationalAutonomyError("waiting device status requires exact deferred work identity")
                self._ticket_status_cache.pop(error.work.ticket_id, None)
                self._update_ticket_status_verified(error.work, "Waiting Device Access")
            if isinstance(error, DeviceAccessDeferred):
                waiting_work = self._replace(
                    error.work,
                    phase="waiting_device_access:claim",
                    last_reason=str(error)[:500],
                )
                self.store.put(waiting_work)
            return
        # Missing/invalid ticket identity prerequisites outside Jason are not a
        # durable failure. They can be corrected by normal PSA triage; keeping a
        # terminal row would suppress reconsideration forever.
        if (
            str(candidate.source_queue).strip().casefold() != "jason"
            and (
                "company id must be a positive integer" in message
                or "company id must be a non-negative integer" in message
                or "configuration item id must be a positive integer" in message
                or "configuration belongs to another company" in message
            )
        ):
            return

        ticket_id = int(candidate.resource_id)
        context = candidate.context
        ci_value = context.get("configurationItemID")
        try:
            ci_id = int(ci_value)
        except (TypeError, ValueError):
            ci_id = 0
        work = OperationalWork(
            ticket_id=ticket_id,
            ticket_number=str(context.get("ticketNumber") or ticket_id),
            title=str(context.get("title") or ""),
            playbook_id=scope.playbook_id,
            source_queue=str(candidate.source_queue),
            company_id=int(context.get("companyID") or 0),
            configuration_item_id=ci_id,
            device_uid="",
            hostname="",
            phase="blocked",
            last_reason=str(error)[:500],
            source_version=(str(candidate.source_version or "").strip() or None),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        self.store.put(work)
        try:
            self._synchronize_blocked_ticket_lifecycle(work, candidate)
        except Exception as exc:
            if self.audit is not None:
                self._ticket_cycle_diagnostic(
                    "autonomy.blocked_ticket_lifecycle_sync.failed",
                    {
                        "ticket_id": ticket_id,
                        "error_type": type(exc).__name__,
                    },
                )

    def _write_note(
        self,
        work: OperationalWork,
        body: str,
        title: str,
        *,
        semantic_class: str | None = None,
        evidence_fingerprint: str | None = None,
        origin: str = "autonomous",
    ) -> bool:
        scope = self._scope_for_work(work)
        target_identity = (
            str(work.device_uid or "").strip()
            or (f"ci:{int(work.configuration_item_id)}" if work.configuration_item_id else "")
            or str(work.hostname or "").strip().casefold()
            or f"ticket:{int(work.ticket_id)}"
        )
        semantic_class_normalized = " ".join(str(semantic_class or "").split()).casefold()
        evidence_fingerprint_normalized = str(evidence_fingerprint or "").strip().casefold()
        semantic_enabled = bool(
            semantic_class_normalized and evidence_fingerprint_normalized
        )
        if semantic_enabled and self.store.semantic_note_documented(
            ticket_id=work.ticket_id,
            playbook_id=work.playbook_id,
            playbook_version=scope.playbook_version,
            target_identity=target_identity,
            semantic_class=semantic_class_normalized,
            evidence_fingerprint=evidence_fingerprint_normalized,
        ):
            return False

        legacy_normalized_title = " ".join(str(title).split())
        legacy_normalized_body = " ".join(str(body).split())
        legacy_encoded = json.dumps(
            {
                "title": legacy_normalized_title,
                "body": legacy_normalized_body,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        legacy_fingerprint = hashlib.sha256(legacy_encoded).hexdigest()

        structured = legacy_technical_note(
            title=title,
            body=body,
            issue=work.title,
            scope=[
                f"Ticket={work.ticket_number}",
                f"CompanyID={work.company_id}",
                f"Device={work.hostname or 'not resolved'}",
                f"ConfigurationItemID={work.configuration_item_id or 'not associated'}",
                f"EndpointUID={work.device_uid or 'not resolved'}",
            ],
            playbook=work.playbook_id,
            phase=work.phase,
            reason=work.last_reason,
        )
        title = canonical_title(structured.kind)
        body = render_technical_note(structured)
        normalized_title = " ".join(str(title).split())
        normalized_body = " ".join(str(body).split())
        encoded = json.dumps(
            {"title": normalized_title, "body": normalized_body},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        fingerprint = hashlib.sha256(encoded).hexdigest()
        prior = self.store.last_note_fingerprint(
            work.ticket_id, work.playbook_id, normalized_title
        )
        if prior == fingerprint:
            return False

        legacy_prior = self.store.last_note_fingerprint(
            work.ticket_id,
            work.playbook_id,
            legacy_normalized_title,
        )
        if legacy_prior == legacy_fingerprint:
            self.store.remember_note_fingerprint(
                work.ticket_id,
                work.playbook_id,
                normalized_title,
                fingerprint,
            )
            if semantic_enabled:
                self.store.remember_semantic_note(
                    ticket_id=work.ticket_id,
                    playbook_id=work.playbook_id,
                    playbook_version=scope.playbook_version,
                    target_identity=target_identity,
                    semantic_class=semantic_class_normalized,
                    evidence_fingerprint=evidence_fingerprint_normalized,
                    origin=origin,
                )
            return False

        self.actions.execute(
            self._scope_for_work(work),
            "service.ticket.note.create",
            {
                "payload": {
                    "ticketID": int(work.ticket_id),
                    "title": title,
                    "description": body,
                    "noteType": 3,
                    "publish": 2,
                }
            },
        )
        self.store.remember_note_fingerprint(
            work.ticket_id, work.playbook_id, normalized_title, fingerprint
        )
        if semantic_enabled:
            self.store.remember_semantic_note(
                ticket_id=work.ticket_id,
                playbook_id=work.playbook_id,
                playbook_version=scope.playbook_version,
                target_identity=target_identity,
                semantic_class=semantic_class_normalized,
                evidence_fingerprint=evidence_fingerprint_normalized,
                origin=origin,
            )
        return True

    def _triage_read_data(self, capability: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if capability == "service.contact.read":
            if self.contact_reads is None:
                raise OperationalAutonomyError("CONTACT_READ_PROFILE_NOT_ENABLED")
            result = self.contact_reads.execute(capability, arguments)
            return self._validated_read_data(result)
        return self._read_data(capability, arguments)

    @staticmethod
    def _validated_read_data(result: Mapping[str, Any]) -> dict[str, Any]:
        if str(result.get("status") or "") != "succeeded":
            raise OperationalAutonomyError(
                "governed read failed: "
                + str(result.get("error_code") or result.get("reason_codes"))
            )
        evidence = result.get("evidence")
        if not isinstance(evidence, Mapping):
            raise OperationalAutonomyError("governed read returned no evidence mapping")
        data = evidence.get("data")
        return dict(data) if isinstance(data, Mapping) else dict(evidence)

    def _read_data(self, capability: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        result = self.reads.execute(capability, arguments)
        if str(result.get("status") or "") != "succeeded":
            raise OperationalAutonomyError(
                "governed read failed: "
                + str(result.get("error_code") or result.get("reason_codes"))
            )
        evidence = result.get("evidence")
        if not isinstance(evidence, Mapping):
            raise OperationalAutonomyError("governed read returned no evidence mapping")
        data = evidence.get("data")
        return dict(data) if isinstance(data, Mapping) else dict(evidence)

    def _read_record(self, capability: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        data = self._read_data(capability, arguments)
        record = data.get("record")
        return dict(record) if isinstance(record, Mapping) else data

    @staticmethod
    def _action_data(output: Mapping[str, Any]) -> dict[str, Any]:
        data = output.get("data")
        return dict(data) if isinstance(data, Mapping) else dict(output)

    @staticmethod
    def _output_text(data: Mapping[str, Any]) -> str:
        outputs = data.get("outputs")
        if not isinstance(outputs, Sequence) or isinstance(outputs, (str, bytes)):
            return str(data.get("text") or "").strip()
        return "\n".join(
            str(item.get("text") or "")
            for item in outputs
            if isinstance(item, Mapping)
        ).strip()

    @staticmethod
    def _status_healthy(text: str) -> bool:
        for line in str(text).splitlines():
            normalized = line.strip().replace(" ", "").casefold()
            if normalized in {"status=healthy", "status:healthy"}:
                return True
        return False

    @staticmethod
    def _bounded_health_summary(text: str) -> str:
        selected = []
        for line in str(text).splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if any(
                token in stripped.casefold()
                for token in ("password", "secret", "token", "authorization")
            ):
                continue
            selected.append(stripped[:200])
            if len(selected) >= 6:
                break
        return " | ".join(selected)[:900] or "Status=Healthy"

    @staticmethod
    def _company_id(value: Any) -> int:
        if isinstance(value, bool):
            raise OperationalAutonomyError("company id must be a non-negative integer")
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise OperationalAutonomyError(
                "company id must be a non-negative integer"
            ) from exc
        if parsed < 0:
            raise OperationalAutonomyError("company id must be a non-negative integer")
        return parsed

    @staticmethod
    def _positive_int(value: Any, label: str) -> int:
        if isinstance(value, bool):
            raise OperationalAutonomyError(f"{label} must be a positive integer")
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise OperationalAutonomyError(
                f"{label} must be a positive integer"
            ) from exc
        if parsed < 1:
            raise OperationalAutonomyError(f"{label} must be a positive integer")
        return parsed

    @staticmethod
    def _replace(work: OperationalWork, **changes: Any) -> OperationalWork:
        values = {
            "ticket_id": work.ticket_id,
            "ticket_number": work.ticket_number,
            "title": work.title,
            "playbook_id": work.playbook_id,
            "source_queue": work.source_queue,
            "company_id": work.company_id,
            "configuration_item_id": work.configuration_item_id,
            "device_uid": work.device_uid,
            "hostname": work.hostname,
            "phase": work.phase,
            "job_uid": work.job_uid,
            "component_uid": work.component_uid,
            "repair_attempts": work.repair_attempts,
            "last_reason": work.last_reason,
            "source_version": work.source_version,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        values.update(changes)
        return OperationalWork(**values)
