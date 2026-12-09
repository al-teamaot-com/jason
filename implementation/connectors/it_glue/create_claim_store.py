"""Durable single-dispatch IT Glue creation claim store.

Stores only opaque SHA-256 digests and attempt timestamps. An ambiguous POST
is never automatically retried; provider reconciliation is a distinct workflow.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from connectors.core.contracts import ConnectorAuthorizationError


class SQLiteItGlueCreationClaimStore:
    def __init__(self, database_path: str | Path):
        self.path = Path(database_path)

    @staticmethod
    def _digest(value: str) -> bool:
        return (isinstance(value, str) and len(value) == 64
                and all(c in "0123456789abcdef" for c in value))

    @staticmethod
    def _require_safe_inode(mode) -> None:
        if stat.S_ISLNK(mode.st_mode):
            raise PermissionError("IT_GLUE_CLAIM_PATH_SYMLINK")
        if (not stat.S_ISREG(mode.st_mode) or
                mode.st_uid != os.geteuid() or
                stat.S_IMODE(mode.st_mode) & 0o077):
            raise PermissionError("IT_GLUE_CLAIM_PERMISSIONS_UNSAFE")

    def _ensure_file(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # sqlite3.connect creates files with the process umask (often 0644).
        # With concurrent first writers, another worker could inspect the new
        # DB before chmod and spuriously deny it. Create a mode-0600 inode
        # atomically before any connection; never weaken an existing mode.
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        flags |= getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_CLOEXEC", 0)
        try:
            fd = os.open(self.path, flags, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        mode = os.lstat(self.path)
        self._require_safe_inode(mode)
        return mode

    def _require_same_inode(self, descriptor: int, initial) -> None:
        opened, current = os.fstat(descriptor), os.lstat(self.path)
        self._require_safe_inode(opened)
        self._require_safe_inode(current)
        identity = (initial.st_dev, initial.st_ino)
        if (opened.st_dev, opened.st_ino) != identity or (current.st_dev, current.st_ino) != identity:
            raise PermissionError("IT_GLUE_CLAIM_PATH_CHANGED")

    @contextmanager
    def mutation_guard(self) -> Iterator[None]:
        """Serialize governed reread, dispatch and verification on this database.

        The existing SQLite inode is the lock identity. Independent processes
        and store instances contend on the same lock without another database
        or lockfile. This is non-reentrant and never waits for a busy mutation.
        SQLite's transactional claim locks remain independent on Linux.
        """
        try:
            import fcntl
        except ImportError:
            raise ConnectorAuthorizationError("IT_GLUE_MUTATION_LOCK_UNAVAILABLE") from None
        if not hasattr(os, "O_NOFOLLOW"):
            raise ConnectorAuthorizationError("IT_GLUE_MUTATION_LOCK_UNAVAILABLE")
        initial = self._ensure_file()
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        flags |= getattr(os, "O_CLOEXEC", 0)
        descriptor = os.open(self.path, flags)
        locked = False
        try:
            self._require_same_inode(descriptor, initial)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ConnectorAuthorizationError("IT_GLUE_MUTATION_BUSY") from None
            locked = True
            self._require_same_inode(descriptor, initial)
            yield
            self._require_same_inode(descriptor, initial)
        finally:
            try:
                if locked:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def _connect(self):
        self._ensure_file()
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=15)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS itglue_create_claims("
            "intent_sha256 TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL,"
            "claimed_at INTEGER NOT NULL, state TEXT NOT NULL "
            "CHECK (state IN ('claimed', 'verified', 'needs_reconciliation')))"
        )
        return connection

    def claim_once(self, *, key: str, payload_sha256: str) -> bool:
        if not self._digest(key) or not self._digest(payload_sha256):
            raise ValueError("IT_GLUE_CLAIM_DIGEST_INVALID")
        with self._connect() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO itglue_create_claims"
                    "(intent_sha256,payload_sha256,claimed_at,state) "
                    "VALUES(?,?,?,'claimed')",
                    (key, payload_sha256, int(time.time())),
                )
                db.execute("COMMIT")
            except sqlite3.IntegrityError:
                db.execute("ROLLBACK")
                return False
        return True

    def mark_verified(self, *, key: str, payload_sha256: str) -> None:
        if not self._digest(key) or not self._digest(payload_sha256):
            raise ValueError("IT_GLUE_CLAIM_DIGEST_INVALID")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            outcome = db.execute(
                "UPDATE itglue_create_claims SET state='verified' "
                "WHERE intent_sha256=? AND payload_sha256=? "
                "AND state IN ('claimed','verified')",
                (key, payload_sha256),
            )
            if outcome.rowcount != 1:
                db.execute("ROLLBACK")
                raise PermissionError("IT_GLUE_CLAIM_VERIFICATION_MISMATCH")
            db.execute("COMMIT")

    def status(self, *, key: str) -> str | None:
        if not self._digest(key):
            raise ValueError("IT_GLUE_CLAIM_DIGEST_INVALID")
        with self._connect() as db:
            row = db.execute(
                "SELECT state FROM itglue_create_claims WHERE intent_sha256=?",
                (key,),
            ).fetchone()
        return row[0] if row else None
