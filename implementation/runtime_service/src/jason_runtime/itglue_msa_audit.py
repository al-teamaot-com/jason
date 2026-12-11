"""Fail-closed canonical Jason event audit for the isolated MSA control.

Reuse the existing ORCH-001 append-only SQLiteOrchestrationEventStore contract;
never create a second approval engine, log provider keys or client records.
This component owns a separate persistent event file, not the runtime audit DB.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from threading import RLock
from typing import Any, Mapping

from connectors.core.contracts import ConnectorContext
from orchestrator.event_store import SQLiteOrchestrationEventStore


_CONNECTOR_EVENTS = frozenset({"connector.requested", "connector.completed", "connector.retrying"})
_MAPPING_EVENTS = frozenset({
    "client_boundary.mapping.requested", "client_boundary.mapping.verified",
    "client_boundary.mapping.owner_read", "client_boundary.mapping.preview_read",
})
_ALLOWED_CONNECTOR_FIELDS = frozenset({
    "provider", "operation", "provider_pages_examined", "reason", "attempt",
})
_ALLOWED_MAPPING_FIELDS = frozenset({
    "actor", "company_id", "itglue_org_id", "scope_sha256",
    "boundary_id",
})


def _safe_fields(values: Mapping[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in values.items():
        if key not in allowed:
            continue
        if value is None or isinstance(value, bool):
            continue
        if type(value) is int and 0 <= value <= 1000000000000000:
            result[key] = value
        elif isinstance(value, str) and 0 < len(value) <= 512:
            # Do not log paths containing credential query strings, raw
            # provider payloads, or user secrets.
            if any(x in value.lower() for x in (
                "bearer ", "x-api-key", "api_key=", "secret=", "password=",
            )):
                raise PermissionError("MSA_AUDIT_SENSITIVE_FIELD_DENIED")
            result[key] = value
        else:
            raise PermissionError("MSA_AUDIT_INVALID_FIELD_TYPE")
    return result


class CanonicalMsaAudit:
    """Append only to a separately provisioned persistent ORCH-001 journal."""

    def __init__(self, event_db: str | Path):
        path = Path(event_db)
        if not path.is_absolute() or path.is_symlink() or not path.parent.is_dir():
            raise PermissionError("MSA_DURABLE_AUDIT_LOCATION_NOT_PROVISIONED")
        if path.exists() and (not path.is_file() or path.stat().st_mode & 0o022):
            raise PermissionError("MSA_DURABLE_AUDIT_FILE_UNSAFE")
        self.events = SQLiteOrchestrationEventStore(path)
        self._mutex = RLock()

    def close(self):
        with self._mutex:
            self.events.close()

    def record(self, event_type: str, *args):
        if event_type in _CONNECTOR_EVENTS and len(args) == 2:
            context, details = args
            if not isinstance(context, ConnectorContext) or not isinstance(details, Mapping):
                raise PermissionError("MSA_CONNECTOR_AUDIT_CONTEXT_REQUIRED")
            if context.organization_id != "aot" or not context.principal_id.strip():
                raise PermissionError("MSA_AUDIT_IDENTITY_UNVERIFIED")
            fields = _safe_fields(details, _ALLOWED_CONNECTOR_FIELDS)
            envelope = {
                "execution_id": "itglue-msa:" + str(context.correlation_id),
                "correlation_id": str(context.correlation_id),
                "organization_id": context.organization_id,
                "principal_id": context.principal_id,
                "capability_name": context.capability,
                "stage": "invoking" if event_type == "connector.requested" else "completed",
                "client_id": context.client_id,
                "permission_mode": context.mode,
                "details": fields,
            }
        elif event_type in _MAPPING_EVENTS and len(args) == 1:
            details = args[0]
            if not isinstance(details, Mapping):
                raise PermissionError("MSA_MAPPING_AUDIT_FIELDS_INVALID")
            fields = _safe_fields(details, _ALLOWED_MAPPING_FIELDS)
            actor = fields.get("actor")
            digest = fields.get("scope_sha256")
            if (not isinstance(actor, str) or not actor
                    or not isinstance(digest, str) or len(digest) != 64):
                raise PermissionError("MSA_MAPPING_AUDIT_ACTOR_SCOPE_REQUIRED")
            envelope = {
                "execution_id": "itglue-msa:review:" + digest,
                "correlation_id": "itglue-msa:" + digest,
                "organization_id": "aot",
                "principal_id": actor,
                "capability_name": "documentation.organization.mapping.review",
                "stage": "invoking" if event_type.endswith("requested") else "completed",
                "details": fields,
            }
        else:
            raise PermissionError("MSA_AUDIT_UNKNOWN_EVENT_DENIED")
        with self._mutex:
            self.events.append(event_type, envelope)
