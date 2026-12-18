"""Fail-closed ORCH-001 audit for IT Glue MSA mapping UI."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from connectors.core.contracts import ConnectorContext
from jason_runtime.itglue_msa_audit import CanonicalMsaAudit


def context():
    return ConnectorContext(
        correlation_id="msa-audit-101",
        principal_id="owner-bound-principal",
        organization_id="aot",
        client_id="101",
        capability="it_glue.organization.get",
        mode="observe",
    )


def test_reuses_canonical_orchestration_event_store_without_leaking_provider_data(tmp_path):
    path = tmp_path / "audit.sqlite3"
    audit = CanonicalMsaAudit(path)
    audit.record("connector.requested", context(), {
        "provider": "it_glue", "operation": "/organizations/202",
        "raw_notes": "VERY-PRIVATE-CLIENT-NOTES",
        "api_key": "VERY-PRIVATE-API-KEY",
    })
    audit.record("connector.completed", context(), {
        "provider": "it_glue",
        "provider_pages_examined": 1,
        "body": "SENSITIVE-DOCUMENT-BODY",
    })
    audit.close()

    reopened = CanonicalMsaAudit(path)
    items = reopened.events.list_by_correlation("msa-audit-101")
    assert len(items) == 2
    assert [x.event_type for x in items] == [
        "connector.requested", "connector.completed",
    ]
    assert items[0].principal_id == "owner-bound-principal"
    assert items[0].payload["client_id"] == "101"
    assert items[0].payload["details"] == {
        "provider": "it_glue", "operation": "/organizations/202",
    }
    reopened.close()
    raw = path.read_bytes()
    for prohibited in (
        b"VERY-PRIVATE-CLIENT-NOTES", b"VERY-PRIVATE-API-KEY",
        b"SENSITIVE-DOCUMENT-BODY",
    ):
        assert prohibited not in raw


def test_mapping_audit_contains_hash_not_approval_text(tmp_path):
    audit = CanonicalMsaAudit(tmp_path/"audit.sqlite3")
    digest = "a"*64
    audit.record("client_boundary.mapping.requested", {
        "actor": "admin", "company_id": 101,
        "itglue_org_id": 202, "scope_sha256": digest,
        "approval_reference": "PRIVATE-APPROVAL-NOTES",
    })
    audit.record("client_boundary.mapping.verified", {
        "actor": "admin", "company_id": 101,
        "itglue_org_id": 202, "scope_sha256": digest,
        "boundary_id": "bnd_synthetic",
    })
    records = audit.events.list_by_correlation("itglue-msa:" + digest)
    assert len(records) == 2
    assert records[0].stage == "invoking"
    assert records[1].stage == "completed"
    assert records[0].principal_id == "admin"
    audit.close()
    assert b"PRIVATE-APPROVAL-NOTES" not in (tmp_path/"audit.sqlite3").read_bytes()


@pytest.mark.parametrize("event,args", [
    ("connector.fake", (context(), {"provider": "it_glue"})),
    ("connector.requested", ({"provider": "it_glue"},)),
    ("client_boundary.mapping.requested", ({
        "actor": "admin", "scope_sha256": "invalid",
    },)),
])
def test_unknown_or_malformed_audit_events_fail_closed(tmp_path, event, args):
    audit = CanonicalMsaAudit(tmp_path/"audit.sqlite3")
    with pytest.raises(PermissionError):
        audit.record(event, *args)
    audit.close()


def test_sensitive_approved_field_is_not_logged(tmp_path):
    audit = CanonicalMsaAudit(tmp_path/"audit.sqlite3")
    with pytest.raises(PermissionError, match="SENSITIVE_FIELD_DENIED"):
        audit.record("connector.requested", context(), {
            "provider": "it_glue", "operation": "Authorization: Bearer SECRET-CREDENTIAL",
        })
    assert audit.events.list_by_correlation("msa-audit-101") == ()
    audit.close()


def test_unprovisioned_or_world_writable_audit_db_denied(tmp_path):
    with pytest.raises(PermissionError):
        CanonicalMsaAudit(tmp_path/"missing"/"audit.sqlite3")
    with pytest.raises(PermissionError):
        CanonicalMsaAudit(Path("audit.sqlite3"))
    path = tmp_path/"audit.sqlite3"
    path.write_bytes(b"")
    path.chmod(0o666)
    with pytest.raises(PermissionError):
        CanonicalMsaAudit(path)
