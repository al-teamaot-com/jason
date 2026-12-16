from __future__ import annotations

import json
import os
import sqlite3
from threading import RLock
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Protocol
from uuid import uuid4

_SQLITE_BUSY_TIMEOUT_SECONDS = 30.0
_SQLITE_BUSY_TIMEOUT_MS = int(_SQLITE_BUSY_TIMEOUT_SECONDS * 1000)


_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS orchestration_events (
    event_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    event_type TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    organization_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    capability_name TEXT NOT NULL,
    stage TEXT NOT NULL,
    payload TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_orchestration_execution
    ON orchestration_events(execution_id, occurred_at, event_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_correlation
    ON orchestration_events(correlation_id, occurred_at, event_id);
"""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class OrchestrationEvent:
    event_type: str
    execution_id: str
    correlation_id: str
    organization_id: str
    principal_id: str
    capability_name: str
    stage: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = field(default_factory=_utcnow)
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        required = {
            "event_id": self.event_id,
            "schema_version": self.schema_version,
            "event_type": self.event_type,
            "execution_id": self.execution_id,
            "correlation_id": self.correlation_id,
            "organization_id": self.organization_id,
            "principal_id": self.principal_id,
            "capability_name": self.capability_name,
            "stage": self.stage,
        }
        missing = sorted(
            name for name, value in required.items() if not value.strip()
        )
        if missing:
            raise ValueError(
                "Required orchestration event fields are empty: "
                + ", ".join(missing)
            )
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware.")
        normalized = json.loads(
            json.dumps(dict(self.payload), sort_keys=True, separators=(",", ":"))
        )
        object.__setattr__(self, "payload", MappingProxyType(normalized))


class OrchestrationEventStore(Protocol):
    def append_event(self, event: OrchestrationEvent) -> None: ...

    def get(self, event_id: str) -> OrchestrationEvent | None: ...

    def list_by_execution(self, execution_id: str) -> tuple[OrchestrationEvent, ...]: ...

    def list_by_correlation(self, correlation_id: str) -> tuple[OrchestrationEvent, ...]: ...


class SQLiteOrchestrationEventStore:
    """Append-only durable orchestration event store for the local pilot."""

    def __new__(cls, path: str | Path = ":memory:"):
        if cls is SQLiteOrchestrationEventStore and str(path) != ":memory:" and os.getenv(
                "JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE", ""):
            from .segmented_journal import configured_journal
            configured = configured_journal(path)
            if configured is not None:
                return configured
        return super().__new__(cls)

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = path
        # SQLite's check_same_thread=False permits cross-thread access, but
        # does not serialize concurrent transactions on one shared connection.
        self._lock = RLock()
        # MCP synchronous tools may execute in worker threads while the runtime is
        # process-cached. Preserve the append-only audit store across those threads
        # rather than failing after authority succeeds and before/while execution.
        self._connection = sqlite3.connect(
            str(path),
            timeout=_SQLITE_BUSY_TIMEOUT_SECONDS,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
        if str(path) != ":memory:":
            journal_mode = self._connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(journal_mode).casefold() != "wal":
                raise RuntimeError("orchestration event store could not enable WAL mode")
        self._connection.executescript(_SCHEMA)
        self._connection.commit()
        if str(path) != ":memory:":
            os.chmod(Path(path), 0o600)

    def append(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """Adapt the ORCH-001 audit sink to the canonical event contract."""
        event = OrchestrationEvent(
            event_type=event_type,
            execution_id=str(payload["execution_id"]),
            correlation_id=str(payload["correlation_id"]),
            organization_id=str(payload["organization_id"]),
            principal_id=str(payload["principal_id"]),
            capability_name=str(payload["capability_name"]),
            stage=str(payload["stage"]),
            payload=dict(payload),
        )
        self.append_event(event)

    def append_event(self, event: OrchestrationEvent) -> None:
        serialized = json.dumps(
            dict(event.payload), sort_keys=True, separators=(",", ":")
        )
        try:
            with self._lock, self._connection:
                self._connection.execute(
                    """
                    INSERT INTO orchestration_events(
                        event_id, schema_version, event_type, execution_id,
                        correlation_id, organization_id, principal_id,
                        capability_name, stage, payload, occurred_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.event_id,
                        event.schema_version,
                        event.event_type,
                        event.execution_id,
                        event.correlation_id,
                        event.organization_id,
                        event.principal_id,
                        event.capability_name,
                        event.stage,
                        serialized,
                        event.occurred_at.astimezone(timezone.utc).isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"Orchestration event already exists: {event.event_id}"
            ) from exc

    def get(self, event_id: str) -> OrchestrationEvent | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM orchestration_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return None if row is None else self._from_row(row)

    def list_by_execution(self, execution_id: str) -> tuple[OrchestrationEvent, ...]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM orchestration_events
                WHERE execution_id = ?
                ORDER BY occurred_at, event_id
                """,
                (execution_id,),
            ).fetchall()
        return tuple(self._from_row(row) for row in rows)

    def list_by_correlation(self, correlation_id: str) -> tuple[OrchestrationEvent, ...]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM orchestration_events
                WHERE correlation_id = ?
                ORDER BY occurred_at, event_id
                """,
                (correlation_id,),
            ).fetchall()
        return tuple(self._from_row(row) for row in rows)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> OrchestrationEvent:
        return OrchestrationEvent(
            event_id=row["event_id"],
            schema_version=row["schema_version"],
            event_type=row["event_type"],
            execution_id=row["execution_id"],
            correlation_id=row["correlation_id"],
            organization_id=row["organization_id"],
            principal_id=row["principal_id"],
            capability_name=row["capability_name"],
            stage=row["stage"],
            payload=json.loads(row["payload"]),
            occurred_at=datetime.fromisoformat(row["occurred_at"]),
        )
