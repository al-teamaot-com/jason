"""Durable hot-load registry for validated JSON playbooks."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
from typing import Any, Mapping

from .playbook_document import (
    PlaybookDocument,
    PlaybookValidationError,
    validate_playbook_document,
)


@dataclass(frozen=True, slots=True)
class StoredPlaybook:
    document: PlaybookDocument
    state: str
    created_by: str
    created_at: str
    activated_by: str | None = None
    activated_at: str | None = None


class SQLitePlaybookRegistry:
    """Versioned playbook data store.

    Definitions live in durable runtime data instead of the application image.
    Staging or activating a definition therefore does not require a Jason rebuild
    or process restart. Activation is a registry state transition only; it creates
    no execution authority.
    """

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS json_playbooks (
        playbook_id TEXT NOT NULL,
        version TEXT NOT NULL,
        state TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        canonical_json TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        activated_by TEXT,
        activated_at TEXT,
        retired_at TEXT,
        PRIMARY KEY(playbook_id, version)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_json_playbook_active
      ON json_playbooks(playbook_id)
      WHERE state='active';
    CREATE TABLE IF NOT EXISTS json_playbook_registry_meta (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        generation INTEGER NOT NULL
    );
    INSERT OR IGNORE INTO json_playbook_registry_meta(singleton,generation)
      VALUES(1,0);
    CREATE TABLE IF NOT EXISTS json_playbook_lifecycle_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        event_type TEXT NOT NULL,
        playbook_id TEXT NOT NULL,
        version TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        generation_before INTEGER NOT NULL,
        generation_after INTEGER NOT NULL
    );
    """

    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            # A list/read request must never execute schema DDL, chmod, mkdir
            # or silently migrate the historical two-table registry. Mode=ro
            # keeps the live WAL visible without using unsafe immutable=1.
            if (not self.path.is_absolute() or self.path.is_symlink()
                    or self.path.parent.is_symlink() or not self.path.is_file()
                    or "?" in str(self.path) or "#" in str(self.path)):
                raise RuntimeError("PLAYBOOK_READONLY_REGISTRY_UNTRUSTED")
            info = self.path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.geteuid() or info.st_mode & 0o022):
                raise RuntimeError("PLAYBOOK_READONLY_REGISTRY_UNTRUSTED")
            self._connection = sqlite3.connect(
                "file:" + self.path.as_posix() + "?mode=ro",
                uri=True, timeout=10.0, isolation_level=None,
            )
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA query_only=ON")
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            str(self.path), timeout=10.0, isolation_level=None
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.executescript(self._SCHEMA)
        columns = {row[1] for row in self._connection.execute(
            "PRAGMA table_info(json_playbook_lifecycle_events)")}
        for name in ("governed_execution_id", "governed_context_json"):
            if name not in columns:
                self._connection.execute(
                    "ALTER TABLE json_playbook_lifecycle_events ADD COLUMN " + name + " TEXT")
        self._connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_json_playbook_governed_execution "
            "ON json_playbook_lifecycle_events(governed_execution_id) "
            "WHERE governed_execution_id IS NOT NULL")
        os.chmod(self.path, 0o600)

    @contextmanager
    def _atomic_change(self):
        """Make version + active selection + generation + audit indivisible.

        In isolation_level=None SQLite's regular connection context manager
        does NOT open a transaction; each statement would autocommit. Explicit
        BEGIN IMMEDIATE serializes competing writers and rolls back on failure.
        This is the EXISTING JSON playbook registry, not a PM release journal.
        """
        if self.read_only:
            raise RuntimeError("PLAYBOOK_READONLY_MUTATION_FORBIDDEN")
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._connection.execute("COMMIT")
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise

    def _audit_event(
        self, *, event_type: str, document: PlaybookDocument,
        actor: str, occurred_at: str, previous_generation: int,
        governed_context: Mapping[str, Any] | None = None,
        expected_before: Mapping[str, Any] | None = None,
    ) -> None:
        receipt = None
        if governed_context is not None:
            from .governed_local_state import canonical, verified_material
            operation = {"activated": "activate", "retired": "retire"}[event_type]
            proof = verified_material(governed_context, operation=operation, actor=actor)
            receipt = canonical({
                "proof": proof, "before": expected_before,
                "after": self.lifecycle_binding(document.playbook_id, document.version),
            })
        self._connection.execute(
            """
            INSERT INTO json_playbook_lifecycle_events(
                occurred_at,event_type,playbook_id,version,fingerprint,
                actor,generation_before,generation_after,
                governed_execution_id,governed_context_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (occurred_at, event_type, document.playbook_id,
             document.version, document.fingerprint, actor,
             previous_generation, previous_generation + 1,
             governed_context["execution_id"] if governed_context is not None else None,
             receipt),
        )

    @staticmethod
    def _lifecycle_binding(row: StoredPlaybook | None):
        if row is None:
            return None
        return {
            "version": row.document.version, "fingerprint": row.document.fingerprint,
            "state": row.state, "activated_by": row.activated_by,
            "activated_at": row.activated_at,
        }

    def lifecycle_binding(self, playbook_id: str, version: str) -> dict[str, Any]:
        return {
            "target": self._lifecycle_binding(self.get(playbook_id, version)),
            "active": self._lifecycle_binding(self.active(playbook_id)),
        }

    def governed_lifecycle_receipt(self, execution_id: str):
        row = self._connection.execute(
            "SELECT governed_context_json FROM json_playbook_lifecycle_events "
            "WHERE governed_execution_id=?", (execution_id,)).fetchone()
        return None if row is None else json.loads(row["governed_context_json"])

    def _check_governed_lifecycle(self, *, playbook_id, version, operation, actor,
                                 governed_context, expected_before):
        if (governed_context is None) != (expected_before is None):
            raise ValueError("PLAYBOOK_GOVERNED_BINDING_REQUIRED")
        if governed_context is None:
            return
        from .governed_local_state import canonical, verified_material
        verified_material(governed_context, operation=operation, actor=actor)
        if self.governed_lifecycle_receipt(governed_context["execution_id"]) is not None:
            raise ValueError("PLAYBOOK_GOVERNED_EFFECT_ALREADY_RECORDED")
        current = self.lifecycle_binding(playbook_id, version)
        if canonical(current) != canonical(expected_before):
            raise ValueError("PLAYBOOK_GOVERNED_BEFORE_STATE_CHANGED")

    def lifecycle_events(self) -> tuple[dict[str, Any], ...]:
        """Read-only durable config-change receipts, independent of PM."""
        rows = self._connection.execute(
            """SELECT event_id,occurred_at,event_type,playbook_id,version,
                      fingerprint,actor,generation_before,generation_after
               FROM json_playbook_lifecycle_events ORDER BY event_id"""
        ).fetchall()
        return tuple(dict(row) for row in rows)

    def stage(
        self,
        payload: Mapping[str, Any],
        *,
        actor: str,
        known_capabilities: set[str] | frozenset[str] | None = None,
    ) -> StoredPlaybook:
        principal = str(actor or "").strip()
        if not principal:
            raise ValueError("PLAYBOOK_STAGE_ACTOR_REQUIRED")
        document = validate_playbook_document(
            payload,
            known_capabilities=known_capabilities,
        )
        now = datetime.now(timezone.utc).isoformat()
        with self._atomic_change():
            existing = self._connection.execute(
                "SELECT * FROM json_playbooks WHERE playbook_id=? AND version=?",
                (document.playbook_id, document.version),
            ).fetchone()
            if existing is not None:
                if str(existing["fingerprint"]) != document.fingerprint:
                    raise ValueError("PLAYBOOK_VERSION_IMMUTABLE")
                return self._row(existing)
            previous_generation = self.generation()
            self._connection.execute(
                """
                INSERT INTO json_playbooks(
                    playbook_id,version,state,fingerprint,canonical_json,
                    created_by,created_at,activated_by,activated_at,retired_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    document.playbook_id,
                    document.version,
                    "draft",
                    document.fingerprint,
                    document.canonical_json,
                    principal,
                    now,
                    None,
                    None,
                    None,
                ),
            )
            self._bump_generation()
            self._audit_event(
                event_type="staged", document=document, actor=principal,
                occurred_at=now, previous_generation=previous_generation,
            )
        return self.get(document.playbook_id, document.version)

    def activate(
        self,
        playbook_id: str,
        version: str,
        *,
        actor: str,
        expected_fingerprint: str | None = None,
        governed_context: Mapping[str, Any] | None = None,
        expected_before: Mapping[str, Any] | None = None,
    ) -> StoredPlaybook:
        principal = str(actor or "").strip()
        if not principal:
            raise ValueError("PLAYBOOK_ACTIVATE_ACTOR_REQUIRED")
        now = datetime.now(timezone.utc).isoformat()
        with self._atomic_change():
            self._check_governed_lifecycle(
                playbook_id=playbook_id, version=version, operation="activate", actor=principal,
                governed_context=governed_context, expected_before=expected_before)
            current = self.get(playbook_id, version)
            if expected_fingerprint and current.document.fingerprint != expected_fingerprint:
                raise ValueError("PLAYBOOK_ACTIVATION_FINGERPRINT_MISMATCH")
            if current.state == "active":
                if governed_context is not None:
                    raise ValueError("governed activation requires an actual lifecycle change")
                return current
            previous_generation = self.generation()
            self._connection.execute(
                """
                UPDATE json_playbooks
                   SET state='retired', retired_at=?
                 WHERE playbook_id=? AND state='active'
                """,
                (now, current.document.playbook_id),
            )
            self._connection.execute(
                """
                UPDATE json_playbooks
                   SET state='active', activated_by=?, activated_at=?, retired_at=NULL
                 WHERE playbook_id=? AND version=?
                """,
                (principal, now, current.document.playbook_id, current.document.version),
            )
            self._bump_generation()
            self._audit_event(
                event_type="activated", document=current.document, actor=principal,
                occurred_at=now, previous_generation=previous_generation,
                governed_context=governed_context, expected_before=expected_before,
            )
        return self.get(current.document.playbook_id, current.document.version)

    def retire(self, playbook_id: str, *, actor: str,
               governed_context: Mapping[str, Any] | None = None,
               expected_before: Mapping[str, Any] | None = None) -> bool:
        principal = str(actor or "").strip()
        if not principal:
            raise ValueError("PLAYBOOK_RETIRE_ACTOR_REQUIRED")
        now = datetime.now(timezone.utc).isoformat()
        with self._atomic_change():
            current = self.active(playbook_id)
            if current is None:
                if governed_context is not None:
                    raise ValueError("PLAYBOOK_GOVERNED_BEFORE_STATE_CHANGED")
                return False
            self._check_governed_lifecycle(
                playbook_id=playbook_id, version=current.document.version,
                operation="retire", actor=principal, governed_context=governed_context,
                expected_before=expected_before)
            previous_generation = self.generation()
            cursor = self._connection.execute(
                """
                UPDATE json_playbooks
                   SET state='retired', retired_at=?
                 WHERE playbook_id=? AND state='active'
                """,
                (now, current.document.playbook_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("PLAYBOOK_RETIRE_RACE")
            self._bump_generation()
            self._audit_event(
                event_type="retired", document=current.document, actor=principal,
                occurred_at=now, previous_generation=previous_generation,
                governed_context=governed_context, expected_before=expected_before,
            )
        return True

    def get(self, playbook_id: str, version: str) -> StoredPlaybook:
        row = self._connection.execute(
            "SELECT * FROM json_playbooks WHERE playbook_id=? AND version=?",
            (str(playbook_id).strip(), str(version).strip()),
        ).fetchone()
        if row is None:
            raise KeyError("PLAYBOOK_VERSION_NOT_FOUND")
        return self._row(row)

    def active(self, playbook_id: str) -> StoredPlaybook | None:
        row = self._connection.execute(
            "SELECT * FROM json_playbooks WHERE playbook_id=? AND state='active'",
            (str(playbook_id).strip(),),
        ).fetchone()
        return None if row is None else self._row(row)

    def list_all(self) -> tuple[StoredPlaybook, ...]:
        rows = self._connection.execute(
            "SELECT * FROM json_playbooks ORDER BY playbook_id,version"
        ).fetchall()
        return tuple(self._row(row) for row in rows)

    def audited_read_only_snapshot(self) -> tuple[int, tuple[StoredPlaybook, ...]]:
        """One immutable read transaction across active definitions and audit.

        Used by independently hosted Runbook Management readers. A config
        update never creates capability authority or invokes a provider.
        """
        if not self.read_only:
            raise RuntimeError("PLAYBOOK_SNAPSHOT_READONLY_REQUIRED")
        con = self._connection
        con.execute("BEGIN")
        try:
            generation, active = self.active_snapshot()
            events = self.lifecycle_events()
            if generation < 0 or generation != len(events):
                raise RuntimeError("PLAYBOOK_SNAPSHOT_AUDIT_MISMATCH")
            for expected, event in enumerate(events):
                if (type(event["generation_before"]) is not int
                        or type(event["generation_after"]) is not int
                        or event["generation_before"] != expected
                        or event["generation_after"] != expected + 1):
                    raise RuntimeError("PLAYBOOK_SNAPSHOT_AUDIT_CHAIN_INVALID")
            if len(active) > 200 or len({item.document.playbook_id for item in active}) != len(active):
                raise RuntimeError("PLAYBOOK_SNAPSHOT_ACTIVE_LIMIT_OR_DUPLICATE")
            # The lifecycle log is authoritative for the active selection.
            # A coherent generation count alone does not prove that a row
            # was activated by the governed registry operation.
            staged = {}
            selected = {}
            for event in events:
                key = (event["playbook_id"], event["version"])
                fingerprint = event["fingerprint"]
                if event["event_type"] == "staged":
                    if key in staged:
                        raise RuntimeError("PLAYBOOK_SNAPSHOT_LIFECYCLE_INVALID")
                    staged[key] = fingerprint
                elif event["event_type"] == "activated":
                    if staged.get(key) != fingerprint:
                        raise RuntimeError("PLAYBOOK_SNAPSHOT_LIFECYCLE_INVALID")
                    selected[key[0]] = (key[1], fingerprint,
                                         event["actor"], event["occurred_at"])
                elif event["event_type"] == "retired":
                    current = selected.get(key[0])
                    if current is None or current[:2] != (key[1], fingerprint):
                        raise RuntimeError("PLAYBOOK_SNAPSHOT_LIFECYCLE_INVALID")
                    del selected[key[0]]
                else:
                    raise RuntimeError("PLAYBOOK_SNAPSHOT_LIFECYCLE_INVALID")
            observed = {
                item.document.playbook_id: (
                    item.document.version, item.document.fingerprint,
                    item.activated_by, item.activated_at,
                ) for item in active
            }
            if observed != selected:
                raise RuntimeError("PLAYBOOK_SNAPSHOT_ACTIVE_AUDIT_MISMATCH")
            return generation, active
        finally:
            con.execute("ROLLBACK")

    def active_snapshot(self) -> tuple[int, tuple[StoredPlaybook, ...]]:
        rows = self._connection.execute(
            "SELECT * FROM json_playbooks WHERE state='active' ORDER BY playbook_id"
        ).fetchall()
        return self.generation(), tuple(self._row(row) for row in rows)

    def generation(self) -> int:
        row = self._connection.execute(
            "SELECT generation FROM json_playbook_registry_meta WHERE singleton=1"
        ).fetchone()
        return int(row["generation"])

    def close(self) -> None:
        self._connection.close()

    def _bump_generation(self) -> None:
        self._connection.execute(
            "UPDATE json_playbook_registry_meta SET generation=generation+1 WHERE singleton=1"
        )

    @staticmethod
    def _summary(row: sqlite3.Row) -> Mapping[str, Any]:
        return {
            "playbook_id": str(row["playbook_id"]),
            "version": str(row["version"]),
            "state": str(row["state"]),
            "fingerprint": str(row["fingerprint"]),
            "created_by": str(row["created_by"]),
            "created_at": str(row["created_at"]),
            "activated_by": (
                str(row["activated_by"]) if row["activated_by"] is not None else None
            ),
            "activated_at": (
                str(row["activated_at"]) if row["activated_at"] is not None else None
            ),
        }

    @classmethod
    def summary(cls, stored: StoredPlaybook) -> Mapping[str, Any]:
        return {
            "playbook_id": stored.document.playbook_id,
            "name": stored.document.name,
            "version": stored.document.version,
            "lifecycle": stored.document.lifecycle,
            "target_type": stored.document.target_type,
            "state": stored.state,
            "fingerprint": stored.document.fingerprint,
            "capabilities": list(stored.document.capabilities),
            "autonomy_activation": stored.document.autonomy_activation,
            "created_by": stored.created_by,
            "created_at": stored.created_at,
            "activated_by": stored.activated_by,
            "activated_at": stored.activated_at,
        }

    def _row(self, row: sqlite3.Row) -> StoredPlaybook:
        payload = json.loads(str(row["canonical_json"]))
        document = validate_playbook_document(payload)
        if document.fingerprint != str(row["fingerprint"]):
            raise RuntimeError("PLAYBOOK_REGISTRY_FINGERPRINT_CORRUPT")
        return StoredPlaybook(
            document=document,
            state=str(row["state"]),
            created_by=str(row["created_by"]),
            created_at=str(row["created_at"]),
            activated_by=(
                str(row["activated_by"]) if row["activated_by"] is not None else None
            ),
            activated_at=(
                str(row["activated_at"]) if row["activated_at"] is not None else None
            ),
        )
