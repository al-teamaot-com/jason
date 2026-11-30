"""Path-bound access to existing SQLite stores across MCP and Runtime threads.

A connection belongs to the thread and bounded operation that opens it. The
registry's existing transaction retains that same connection for nested guard,
commit and receipt reads; no SQLite connection is shared across threads.
"""
from __future__ import annotations

from contextlib import contextmanager
from .operation_bound_store import OperationBoundStore

from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore


class JsonAdminRegistry(OperationBoundStore):
    def __init__(self, path):
        super().__init__(path, SQLitePlaybookRegistry,
            {"get", "active", "lifecycle_binding", "governed_lifecycle_receipt", "activate", "retire"})
        with self._open():
            pass

    @contextmanager
    def _atomic_change(self):
        with self._open() as store:
            with store._atomic_change():
                yield


class JsonAdminPromotions(OperationBoundStore):
    def __init__(self, path):
        super().__init__(path, SQLitePlaybookAutonomyApprovalStore,
            {"get", "scope_binding", "governed_receipt", "apply_governed"})
        with self._open():
            pass

    _encode = staticmethod(SQLitePlaybookAutonomyApprovalStore._encode)
    _decode = staticmethod(SQLitePlaybookAutonomyApprovalStore._decode)
