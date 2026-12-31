from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Any

from .contracts import (
    ApprovalRecord,
    AuthorityGrant,
    ExecutionContext,
    IdentityRecord,
    PermissionMode,
    AuthorityOutcome,
)
from .delegation import DelegationRecord


_SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS identities (
  identity_id TEXT PRIMARY KEY,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authority_grants (
  grant_id TEXT PRIMARY KEY,
  subject_id TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_authority_grants_subject
  ON authority_grants(subject_id);
CREATE TABLE IF NOT EXISTS approvals (
  approval_id TEXT PRIMARY KEY,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delegations (
  delegation_id TEXT PRIMARY KEY,
  delegator_id TEXT NOT NULL,
  delegate_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  revoked_at TEXT,
  revoked_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_delegations_delegator
  ON delegations(delegator_id);
CREATE INDEX IF NOT EXISTS ix_delegations_delegate
  ON delegations(delegate_id);
CREATE TABLE IF NOT EXISTS execution_contexts (
  context_id TEXT PRIMARY KEY,
  payload TEXT NOT NULL,
  revoked_at TEXT,
  revoked_reason TEXT
);
CREATE TABLE IF NOT EXISTS authority_audit (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_type TEXT NOT NULL,
  correlation_id TEXT NOT NULL,
  principal_id TEXT NOT NULL,
  organization_id TEXT NOT NULL,
  capability TEXT NOT NULL,
  outcome TEXT NOT NULL,
  reason_codes TEXT NOT NULL,
  occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _encode(value: Any) -> str:
    def default(item: Any) -> Any:
        if isinstance(item, datetime):
            return item.isoformat()
        if hasattr(item, "value"):
            return item.value
        raise TypeError(type(item).__name__)
    return json.dumps(asdict(value), default=default, sort_keys=True, separators=(",", ":"))


def _dt(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _serialized(method):
    """Keep each operation, including cursor fetch or rollback, on its own turn."""
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return locked


class SQLiteIdentityAuthorityStore:
    """Durable local pilot store for JKD-001 state and authority audit."""

    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        # check_same_thread=False allows worker handoff but transactions still
        # belong to the connection. revoke_grant also calls get_grant.
        self._lock = RLock()
        self.path = Path(path)
        if type(read_only) is not bool:
            raise TypeError("read_only must be a boolean")
        if read_only:
            self.connection = sqlite3.connect(
                self.path.absolute().as_uri() + "?mode=ro", uri=True,
                check_same_thread=False,
            )
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA query_only=ON")
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Runtime composition is cached process-wide while MCP synchronous tools may
        # execute in worker threads. Keep the same governed durable store available
        # across those threads; authority checks and SQLite transactions remain intact.
        self.connection = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(_SCHEMA)
        self.connection.commit()
        os.chmod(self.path, 0o600)

    @_serialized
    def close(self) -> None:
        self.connection.close()

    @_serialized
    def put_identity(self, record: IdentityRecord) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO identities(identity_id,payload) VALUES (?,?)",
                (record.identity_id, _encode(record)),
            )

    def get_identity(self, identity_id: str) -> IdentityRecord | None:
        # A bounded re-read is safe: identity lookup is read-only, and a
        # temporarily busy shared authority database must never be interpreted
        # as an absent or unauthorized identity. Permanent contention and all
        # non-contention database failures still propagate fail-closed.
        for attempt in range(3):
            try:
                # Release the connection before sleeping between busy retries.
                with self._lock:
                    row = self.connection.execute(
                        "SELECT payload FROM identities WHERE identity_id=?", (identity_id,)
                    ).fetchone()
                return None if row is None else IdentityRecord(**json.loads(row["payload"]))
            except sqlite3.OperationalError as exc:
                # Extended SQLite codes share the low eight bits of BUSY/LOCKED.
                code = getattr(exc, "sqlite_errorcode", None)
                busy = isinstance(code, int) and (code & 0xff) in (
                    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
                )
                if not busy or attempt == 2:
                    raise
                time.sleep((0.1, 0.25)[attempt])
        raise AssertionError("unreachable identity read retry state")

    @_serialized
    def put_grant(self, record: AuthorityGrant) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
                (record.grant_id, record.subject_id, _encode(record)),
            )

    @_serialized
    def compare_and_set_grant(self, *, expected: AuthorityGrant | None,
                              record: AuthorityGrant, audit_event: dict) -> bool:
        """Atomically create/revoke one exact grant and its existing authority audit.

        Never replace or reactivate an existing grant. This storage primitive
        grants no authority: the caller must validate the signed decision.
        """
        from dataclasses import replace
        if self.connection.execute("PRAGMA query_only").fetchone()[0]:
            raise PermissionError("read-only authority store cannot mutate grants")
        if (record.status not in {"active", "revoked"}
                or (expected is None and record.status != "active")
                or (expected is not None and (expected.status != "active"
                    or replace(expected, status="revoked") != record))):
            raise ValueError("only exact grant creation or revocation is permitted")
        fields = {"event_type", "correlation_id", "principal_id", "organization_id",
                  "capability", "outcome", "reason_codes"}
        if (set(audit_event) != fields or audit_event["outcome"] != "succeeded"
                or any(not isinstance(audit_event[k], str) or not audit_event[k]
                       for k in fields - {"reason_codes"})
                or not isinstance(audit_event["reason_codes"], tuple)
                or not audit_event["reason_codes"]
                or any(not isinstance(x, str) or not x for x in audit_event["reason_codes"])):
            raise ValueError("exact authority audit evidence is required")
        # A separate short transaction avoids reusing a shared threaded connection.
        # It uses the same existing DB/schema, never a second grant store.
        with closing(sqlite3.connect(str(self.path), timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?",
                             (record.grant_id,)).fetchone()
            current = None if row is None else json.loads(row[0])
            desired = json.loads(_encode(record))
            idempotent = current == desired
            baseline = None if expected is None else json.loads(_encode(expected))
            prior = db.execute("SELECT reason_codes FROM authority_audit WHERE event_type=? AND correlation_id=? "
                               "AND principal_id=? AND organization_id=? AND capability=? AND outcome=?",
                               tuple(audit_event[k] for k in ("event_type", "correlation_id", "principal_id",
                                     "organization_id", "capability", "outcome"))).fetchall()
            if any(json.loads(row[0]) == list(audit_event["reason_codes"]) for row in prior):
                if not idempotent:
                    raise PermissionError("prior exact grant receipt conflicts with current state")
                return False
            if not idempotent and current != baseline:
                raise PermissionError("exact grant changed, conflicts, or was revoked")
            if not idempotent and expected is None:
                db.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
                           (record.grant_id, record.subject_id, _encode(record)))
            elif not idempotent:
                db.execute("UPDATE authority_grants SET payload=? WHERE grant_id=?",
                           (_encode(record), record.grant_id))
            db.execute("INSERT INTO authority_audit(event_type,correlation_id,principal_id,"
                       "organization_id,capability,outcome,reason_codes) VALUES (?,?,?,?,?,?,?)",
                       tuple(audit_event[k] for k in ("event_type", "correlation_id", "principal_id",
                             "organization_id", "capability", "outcome")) +
                       (json.dumps(audit_event["reason_codes"]),))
        return not idempotent

    @_serialized
    def contains_authority_audit(self, audit_event: dict) -> bool:
        rows = self.connection.execute(
            "SELECT reason_codes FROM authority_audit WHERE event_type=? AND correlation_id=? "
            "AND principal_id=? AND organization_id=? AND capability=? AND outcome=?",
            tuple(audit_event[k] for k in ("event_type", "correlation_id", "principal_id",
                  "organization_id", "capability", "outcome"))).fetchall()
        return any(json.loads(row[0]) == list(audit_event["reason_codes"]) for row in rows)

    @_serialized
    def list_grants_for_subject(self, subject_id: str) -> tuple[AuthorityGrant, ...]:
        rows = self.connection.execute(
            "SELECT payload FROM authority_grants WHERE subject_id=? ORDER BY grant_id",
            (subject_id,),
        ).fetchall()
        result = []
        for row in rows:
            p = json.loads(row["payload"])
            p["permission"] = PermissionMode(p["permission"])
            p["effective_from"] = _dt(p.get("effective_from"))
            p["effective_until"] = _dt(p.get("effective_until"))
            result.append(AuthorityGrant(**p))
        return tuple(result)

    @_serialized
    def get_grant(self, grant_id: str) -> AuthorityGrant | None:
        row = self.connection.execute(
            "SELECT payload FROM authority_grants WHERE grant_id=?", (grant_id,)
        ).fetchone()
        if row is None:
            return None
        p = json.loads(row["payload"])
        p["permission"] = PermissionMode(p["permission"])
        p["effective_from"] = _dt(p.get("effective_from"))
        p["effective_until"] = _dt(p.get("effective_until"))
        return AuthorityGrant(**p)

    @_serialized
    def revoke_grant(self, grant_id: str) -> AuthorityGrant | None:
        current = self.get_grant(grant_id)
        if current is None:
            return None
        if current.status == "revoked":
            return current
        payload = asdict(current)
        payload["status"] = "revoked"
        revoked = AuthorityGrant(**payload)
        with self.connection:
            self.connection.execute(
                "UPDATE authority_grants SET payload=? WHERE grant_id=?",
                (_encode(revoked), grant_id),
            )
        return revoked

    @_serialized
    def put_approval(self, record: ApprovalRecord) -> None:
        """Persist a formal approval once; identical retries are idempotent.

        Approval records are authority evidence. Reusing an approval ID for different
        scope, requester, approver, timing, or status must fail closed rather than
        replacing the historical authority object.
        """
        payload = _encode(record)
        with self.connection:
            existing = self.connection.execute(
                "SELECT payload FROM approvals WHERE approval_id=?",
                (record.approval_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload"] == payload:
                    return
                raise ValueError("conflicting JKD-001 approval_id reuse is not permitted")
            try:
                self.connection.execute(
                    "INSERT INTO approvals(approval_id,payload) VALUES (?,?)",
                    (record.approval_id, payload),
                )
            except sqlite3.IntegrityError as exc:
                # A competing writer may have inserted the same approval after our
                # initial lookup. Treat an exact replay as idempotent, otherwise fail.
                existing = self.connection.execute(
                    "SELECT payload FROM approvals WHERE approval_id=?",
                    (record.approval_id,),
                ).fetchone()
                if existing is not None and existing["payload"] == payload:
                    return
                raise ValueError("conflicting JKD-001 approval_id reuse is not permitted") from exc

    @_serialized
    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        row = self.connection.execute(
            "SELECT payload FROM approvals WHERE approval_id=?", (approval_id,)
        ).fetchone()
        if row is None:
            return None
        p = json.loads(row["payload"])
        p["decided_at"] = _dt(p.get("decided_at"))
        p["expires_at"] = _dt(p.get("expires_at"))
        return ApprovalRecord(**p)

    @_serialized
    def put_delegation(self, record: DelegationRecord) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT OR REPLACE INTO delegations(
                       delegation_id,delegator_id,delegate_id,payload,revoked_at,revoked_reason
                   ) VALUES (?,?,?,?,NULL,NULL)""",
                (record.delegation_id, record.delegator_id, record.delegate_id, _encode(record)),
            )

    @_serialized
    def get_delegation(self, delegation_id: str) -> DelegationRecord | None:
        row = self.connection.execute(
            "SELECT payload,revoked_at FROM delegations WHERE delegation_id=?",
            (delegation_id,),
        ).fetchone()
        if row is None:
            return None
        p = json.loads(row["payload"])
        p["maximum_mode"] = PermissionMode(p["maximum_mode"])
        p["effective_from"] = datetime.fromisoformat(p["effective_from"])
        p["effective_until"] = datetime.fromisoformat(p["effective_until"])
        if row["revoked_at"] is not None:
            p["status"] = "revoked"
        return DelegationRecord(**p)

    @_serialized
    def revoke_delegation(self, delegation_id: str, *, revoked_at: datetime, reason: str) -> bool:
        if revoked_at.tzinfo is None or not reason.strip():
            raise ValueError("delegation revocation requires timezone-aware time and reason")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE delegations SET revoked_at=?, revoked_reason=? WHERE delegation_id=? AND revoked_at IS NULL",
                (revoked_at.isoformat(), reason, delegation_id),
            )
        return cursor.rowcount == 1

    @_serialized
    def put_context(self, context: ExecutionContext) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO execution_contexts(context_id,payload,revoked_at,revoked_reason) VALUES (?,?,NULL,NULL)",
                (context.context_id, _encode(context)),
            )

    @_serialized
    def get_context(self, context_id: str) -> ExecutionContext | None:
        row = self.connection.execute(
            "SELECT payload FROM execution_contexts WHERE context_id=?", (context_id,)
        ).fetchone()
        if row is None:
            return None
        p = json.loads(row["payload"])
        p["requested_mode"] = PermissionMode(p["requested_mode"])
        p["maximum_mode"] = PermissionMode(p["maximum_mode"])
        p["outcome"] = AuthorityOutcome(p["outcome"])
        p["matched_grants"] = tuple(p["matched_grants"])
        p["issued_at"] = datetime.fromisoformat(p["issued_at"])
        p["expires_at"] = datetime.fromisoformat(p["expires_at"])
        return ExecutionContext(**p)

    @_serialized
    def revoke_context(self, context_id: str, *, revoked_at: datetime, reason: str) -> bool:
        if revoked_at.tzinfo is None or not reason.strip():
            raise ValueError("revocation requires timezone-aware time and reason")
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE execution_contexts SET revoked_at=?, revoked_reason=? WHERE context_id=? AND revoked_at IS NULL",
                (revoked_at.isoformat(), reason, context_id),
            )
        return cursor.rowcount == 1

    @_serialized
    def context_revocation(self, context_id: str) -> tuple[datetime, str] | None:
        row = self.connection.execute(
            "SELECT revoked_at,revoked_reason FROM execution_contexts WHERE context_id=?",
            (context_id,),
        ).fetchone()
        if row is None or row["revoked_at"] is None:
            return None
        return datetime.fromisoformat(row["revoked_at"]), str(row["revoked_reason"])

    @_serialized
    def append_authority_audit(
        self,
        *,
        event_type: str,
        correlation_id: str,
        principal_id: str,
        organization_id: str,
        capability: str,
        outcome: str,
        reason_codes: tuple[str, ...],
    ) -> None:
        with self.connection:
            self.connection.execute(
                """INSERT INTO authority_audit(event_type,correlation_id,principal_id,organization_id,capability,outcome,reason_codes)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    event_type, correlation_id, principal_id, organization_id,
                    capability, outcome, json.dumps(reason_codes),
                ),
            )


@dataclass(frozen=True)
class SQLiteIdentityRepository:
    store: SQLiteIdentityAuthorityStore
    def get(self, identity_id: str) -> IdentityRecord | None:
        return self.store.get_identity(identity_id)
    def put(self, record: IdentityRecord) -> None:
        self.store.put_identity(record)


@dataclass(frozen=True)
class SQLiteAuthorityGrantRepository:
    store: SQLiteIdentityAuthorityStore
    def list_for_subject(self, subject_id: str) -> tuple[AuthorityGrant, ...]:
        return self.store.list_grants_for_subject(subject_id)
    def get(self, grant_id: str) -> AuthorityGrant | None:
        return self.store.get_grant(grant_id)
    def put(self, record: AuthorityGrant) -> None:
        self.store.put_grant(record)
    def revoke(self, grant_id: str) -> AuthorityGrant | None:
        return self.store.revoke_grant(grant_id)
    def compare_and_set(self, *, expected: AuthorityGrant | None,
                        record: AuthorityGrant, audit_event: dict) -> bool:
        return self.store.compare_and_set_grant(expected=expected, record=record,
                                                audit_event=audit_event)
    def contains_audit(self, audit_event: dict) -> bool:
        return self.store.contains_authority_audit(audit_event)


@dataclass(frozen=True)
class SQLiteApprovalRepository:
    store: SQLiteIdentityAuthorityStore
    def get(self, approval_id: str) -> ApprovalRecord | None:
        return self.store.get_approval(approval_id)
    def put(self, record: ApprovalRecord) -> None:
        self.store.put_approval(record)


@dataclass(frozen=True)
class SQLiteDelegationRepository:
    store: SQLiteIdentityAuthorityStore
    def get_delegation(self, delegation_id: str) -> DelegationRecord | None:
        return self.store.get_delegation(delegation_id)
    def put(self, record: DelegationRecord) -> None:
        self.store.put_delegation(record)
    def revoke(self, delegation_id: str, *, revoked_at: datetime, reason: str) -> bool:
        return self.store.revoke_delegation(delegation_id, revoked_at=revoked_at, reason=reason)
