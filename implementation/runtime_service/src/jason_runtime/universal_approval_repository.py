"""Keep the shared signed approval repository safe across existing SDK threads."""
from __future__ import annotations

from connectors.src.jason_connectors.approval_requests import SQLiteApprovalRequestRepository
from .operation_bound_store import OperationBoundStore


class OperationBoundApprovalRequestRepository(OperationBoundStore):
    def __init__(self, path):
        super().__init__(path, SQLiteApprovalRequestRepository,
            {"get", "put", "list_all", "transition_pending", "accepted_decision"})
        # Preserve startup schema/permission validation while retaining no connection.
        with self._open():
            pass

    def close(self):
        # Each completed operation has already closed its own connection.
        if getattr(self._local, "store", None) is not None:
            raise RuntimeError("cannot close an active approval operation")
