"""Evidence published by the actual lock-owning ticket dispatch child.

This is loaded-policy/hold evidence, not provider acceptance or permission.
The health reader never composes an application or invokes provider ports.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import time

TABLE = "autonomy_ticket_worker_policy_readback"
SCHEMA_VERSION = "1.0"
MAX_READBACK_BYTES = 262144


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def process_identity(pid=None):
    pid = os.getpid() if pid is None else pid
    raw = Path(f"/proc/{pid}/stat").read_text()
    # comm may itself contain spaces and parentheses.
    tail = raw[raw.rfind(")") + 2:].split()
    if len(tail) < 20 or tail[0] == "Z":
        raise ValueError("worker process is not live")
    return {"pid": int(pid), "start_ticks": int(tail[19]),
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}


def _binding_rows(entries):
    rows = [{"playbook_id": row.selection.playbook_id,
             "version": row.selection.version, "fingerprint": row.selection.fingerprint,
             "client_id": row.selection.client_id, "target_id": row.selection.target_id,
             "allowed_read_capabilities": sorted(row.selection.allowed_read_capabilities),
             "enabled": row.enabled, "selector_context": dict(row.selector_context)}
            for row in entries]
    rows.sort(key=lambda row: (row["playbook_id"], row["client_id"], row["target_id"]))
    return rows


class TicketWorkerReadbackPublisher:
    """Capture the worker actually composed inside the exclusive-owner context."""

    def __init__(self, *, maintenance, settings, clock=lambda: datetime.now(timezone.utc),
                 monotonic=time.monotonic):
        from .autonomy_worker_runtime import OperationalAutonomyMaintenance
        from .autonomy_targeted_wake_runtime import CompositeAutonomyMaintenance
        if type(maintenance) is not CompositeAutonomyMaintenance:
            raise ValueError("ticket worker composition is not the existing composite")
        workers = [item for item in maintenance.services
                   if isinstance(item, OperationalAutonomyMaintenance)]
        if len(workers) != 1:
            raise ValueError("exactly one actual operational worker is required")
        self.worker = workers[0]
        self.maintenance = maintenance
        self.settings = settings
        self.clock = clock
        self.monotonic = monotonic
        self.identity = process_identity()
        self.started_at = self.clock().isoformat()
        self.next_publish = 0.0
        self.failure_latched = False
        self.failed_completion = None
        self.db = Path(settings.autonomy_worker_db)
        if (Path(self.worker.store.path) != self.db
                or Path(self.worker.promotion_store.path) != Path(settings.autonomy_promotion_db)):
            raise ValueError("actual worker stores do not match effective settings")
        with closing(sqlite3.connect("file:" + str(self.db) + "?mode=rw", uri=True)) as db:
            db.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} ("
                       "singleton_id INTEGER PRIMARY KEY CHECK(singleton_id=1), "
                       "payload TEXT NOT NULL)")
            db.commit()

    def snapshot(self):
        from .json_playbook_admin import SELECTION_POLICY_PATH
        from .json_registered_shadow import ReviewedShadowPolicyFile
        worker, settings = self.worker, self.settings
        path = settings.registered_json_shadow_policy
        result = {
            "schema_version": SCHEMA_VERSION,
            "proof_kind": "executing_ticket_worker_policy_consumption",
            "status": "ready", "process": self.identity,
            "published_at": self.clock().isoformat(), "instance_started_at": self.started_at,
            "source_revision": os.getenv("JASON_SOURCE_REVISION", ""),
            "worker_enabled": bool(settings.autonomy_worker_enabled),
            "hosting": settings.ticket_worker_hosting,
            "work_db": str(self.db),
            "promotion_db": str(worker.promotion_store.path),
            "registry_path": str(settings.registered_json_shadow_registry),
            "effective_selection_path": None if path is None else str(path),
            "required_selection_path": str(SELECTION_POLICY_PATH),
            "selection_status": "not_loaded",
            "selection_bindings_sha256": None,
            "selection_count": 0, "held_ticket_count": 0,
            "ticket_holds_sha256": None, "binding_catalogue": [],
        }
        if path is None:
            if any(getattr(worker, field) is not None for field in (
                    "legacy_ticket_holds", "registered_activity",
                    "registered_vulscan_split", "registered_ticket_dispatcher")):
                raise ValueError("unconfigured policy has composed ticket selectors")
            return result
        if Path(path) != SELECTION_POLICY_PATH:
            raise ValueError("actual ticket worker has a conflicting selection path")
        adapters = (worker.registered_activity, worker.registered_vulscan_split,
                    worker.registered_ticket_dispatcher)
        if worker.legacy_ticket_holds is None or any(item is None for item in adapters):
            raise ValueError("actual worker lacks a selection or hold consumer")
        for adapter in adapters:
            if (adapter.policy.path != Path(path)
                    or adapter.registry_path != Path(settings.registered_json_shadow_registry)
                    or adapter.promotion_store is not worker.promotion_store):
                raise ValueError("actual JSON adapter uses another policy or store")
        # Read through the actual adapters. A fresh factory is not evidence of
        # the worker's bindings. Hold resolution is read-only and includes
        # durable VulScan children from the same work DB.
        entries = adapters[2].policy.entries()
        bindings = _binding_rows(entries)
        holds = worker.legacy_ticket_holds()
        if any(holds.get(ticket) != client for ticket, client in
               ReviewedShadowPolicyFile.ticket_holds(entries).items()):
            raise ValueError("actual legacy hold consumer omits selected tickets")
        for adapter in adapters:
            extra = adapter.ticket_holds()
            if any(holds.get(ticket) != client for ticket, client in extra.items()):
                raise ValueError("actual selector and legacy hold consumer differ")
        catalogue = [
            {"playbook_id": name, "read_capabilities": sorted(binding.read_capabilities),
             "action_capabilities": sorted(binding.action_capabilities)}
            for name, binding in sorted(adapters[2].bindings.items())]
        result.update(selection_status="ready", selection_count=len(bindings),
            selection_bindings_sha256=digest(bindings),
            ticket_holds_sha256=digest(sorted([ticket, client] for ticket, client in holds.items())),
            held_ticket_count=len(holds),
            ticket_holds=sorted([ticket, client] for ticket, client in holds.items()),
            binding_catalogue=catalogue,
            delegated_playbook_ids=sorted(adapters[2].delegated_playbook_ids))
        # Detect a replacement between the selection and hold reads.
        if digest(_binding_rows(adapters[2].policy.entries())) != result["selection_bindings_sha256"]:
            raise ValueError("selection changed during worker readback")
        return result

    def publish(self, *, force=False, tick_failed=False):
        current = self.monotonic()
        # The composite deliberately contains service exceptions; the worker
        # also records some provider failures without raising. Neither may
        # preserve a ready receipt through the successful-publication throttle.
        with closing(sqlite3.connect("file:" + str(self.db) + "?mode=ro", uri=True)) as db:
            scan = db.execute("SELECT state,last_completed_at FROM autonomy_ticket_worker_heartbeat "
                              "WHERE singleton_id=1").fetchone()
        current_failure = bool(tick_failed or self.maintenance.last_tick_failed
                               or (scan is not None and scan[0] == "failed"))
        if current_failure:
            self.failure_latched = True
            self.failed_completion = scan[1] if scan is not None else None
        elif self.failure_latched and scan is not None and scan[0] in ("completed", "idle") and scan[1]:
            # An intervening no-op cadence tick does not repair a failed scan.
            completed = datetime.fromisoformat(scan[1])
            previous = datetime.fromisoformat(self.failed_completion) if self.failed_completion else None
            if completed.tzinfo is not None and (previous is None or
                    previous.tzinfo is not None and completed > previous):
                self.failure_latched = False
        tick_failed = self.failure_latched
        if not force and not tick_failed and current < self.next_publish:
            return
        if process_identity() != self.identity:
            raise ValueError("worker identity changed")
        try:
            result = self.snapshot()
            if tick_failed:
                result["status"] = "degraded"
                result["reason"] = "maintenance_tick_failed"
        except Exception as exc:
            result = {"schema_version": SCHEMA_VERSION, "status": "degraded",
                      "proof_kind": "executing_ticket_worker_policy_consumption",
                      "process": self.identity, "published_at": self.clock().isoformat(),
                      "reason": type(exc).__name__}
        with closing(sqlite3.connect("file:" + str(self.db) + "?mode=rw", uri=True)) as db:
            db.execute(f"INSERT INTO {TABLE}(singleton_id,payload) VALUES (1,?) "
                       "ON CONFLICT(singleton_id) DO UPDATE SET payload=excluded.payload",
                       (canonical(result).decode(),))
            db.commit()
        self.next_publish = current + 5.0


def read_loaded_worker(db, *, now=None, maximum_age_seconds=30, identity_reader=process_identity):
    """Read actual-child evidence; no application construction or provider calls."""
    with closing(sqlite3.connect("file:" + str(Path(db)) + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        row = connection.execute(f"SELECT payload FROM {TABLE} WHERE singleton_id=1").fetchone()
        scan = connection.execute("SELECT last_completed_at,state FROM autonomy_ticket_worker_heartbeat "
                                  "WHERE singleton_id=1").fetchone()
    if row is None or len(row[0].encode()) > MAX_READBACK_BYTES:
        raise ValueError("actual ticket worker readback is missing or oversized")
    value = json.loads(row[0])
    if (value.get("schema_version") != SCHEMA_VERSION
            or value.get("proof_kind") != "executing_ticket_worker_policy_consumption"
            or value.get("status") != "ready"):
        raise ValueError("actual ticket worker readback is not ready")
    if scan is None or scan[1] not in ("completed", "idle", "running"):
        raise ValueError("actual ticket worker latest scan is not ready")
    started = datetime.fromisoformat(value["instance_started_at"])
    completed = datetime.fromisoformat(scan[0]) if scan and scan[0] else None
    if (started.tzinfo is None or completed is None or completed.tzinfo is None
            or completed < started):
        raise ValueError("the actual new worker has not completed a scan")
    process = value.get("process")
    if (not isinstance(process, dict) or set(process) != {"pid", "start_ticks", "boot_id"}
            or type(process["pid"]) is not int or process["pid"] < 1
            or type(process["start_ticks"]) is not int or process["start_ticks"] < 1
            or not isinstance(process["boot_id"], str)
            or not re.fullmatch(r"[0-9a-f-]{36}", process["boot_id"])
            or identity_reader(process["pid"]) != process):
        raise ValueError("actual ticket worker process changed")
    instant = datetime.fromisoformat(value["published_at"])
    if instant.tzinfo is None:
        raise ValueError("worker readback timestamp has no timezone")
    age = ((now or datetime.now(timezone.utc)) - instant).total_seconds()
    if not 0 <= age <= maximum_age_seconds:
        raise ValueError("actual ticket worker readback is stale")
    return value
