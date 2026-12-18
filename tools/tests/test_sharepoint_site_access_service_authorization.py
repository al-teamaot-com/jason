"""Undeployed sidecar must never treat Grafana Owner identity as a signed grant."""
from tools.sharepoint_site_access_service import OwnerSiteAuthority


def test_owner_grafana_identity_alone_never_authorizes_any_site_toggle():
    owner = OwnerSiteAuthority(frozenset({'owner@example.com'}))
    for site, enabled, revision, approval in (
        ('accounting-site', True, 1, 'I approve'),
        ('accounting-site', False, 3, 'owner-mcp-audit-reference'),
        ('foreign-site', True, 1, 'other'),
    ):
        assert owner.verify_signed_site_change(
            'owner@example.com', site, enabled, revision, approval) is False
        assert owner.can_change_site_access(
            authenticated_principal='owner@example.com',
            tenant_id='aot-tenant', site_id=site,
            desired_enabled=enabled, approval_reference=approval) is False


def _reader():
    return {"tenant_id": "aot", "site_id": "accounting",
            "site_url": "https://aot.sharepoint.com/sites/accounting",
            "activation_mode": "manual"}


def _receipt(*, enabled=True, revision=1):
    reader = _reader()
    return {"schema_version": "1.0", "action": "INSTALL-EXACT-SHAREPOINT-READER",
            "scope_sha256": "a" * 64, "source_sha": "b" * 40,
            "original_claim": {"approval_id": "planapproval-" + "c" * 32,
                "plan_fingerprint": "d" * 64, "step_index": 0,
                "claim_id": "e" * 64, "owner_evidence_sha256": "f" * 64},
            "tenant_id": reader["tenant_id"], "site_id": reader["site_id"],
            "site_url": reader["site_url"], "enabled": enabled,
            "expected_revision": revision}


def _registry(tmp_path):
    from connectors.microsoft_graph.site_access_registry import SharePointSiteAccess
    reader = _reader()
    registry = SharePointSiteAccess(str(tmp_path / "sites.sqlite3"), tenant_id="aot")
    registry.discover([
        {"tenant_id": "aot", "site_id": "accounting", "name": "Accounting",
         "web_url": reader["site_url"]},
        {"tenant_id": "aot", "site_id": "other", "name": "Other",
         "web_url": "https://aot.sharepoint.com/sites/other"},
    ])
    return registry


def test_exact_root_receipt_uses_existing_site_cas_and_audit(tmp_path):
    from tools.sharepoint_site_access_service import RootSiteDecisionAuthority
    import pytest
    registry = _registry(tmp_path)
    authority = RootSiteDecisionAuthority(_reader(), _receipt())
    assert authority.apply(registry, _reader())["enabled_site_count"] == 1
    assert [row["site_id"] for row in registry.sites() if row["enabled"]] == ["accounting"]
    with pytest.raises(PermissionError, match="EXACT_SITE_BEFORE"):
        authority.apply(registry, _reader())
    rollback = RootSiteDecisionAuthority(_reader(), _receipt(enabled=False, revision=2))
    result = rollback.apply(registry, _reader())
    assert result["enabled_site_count"] == 0 and result["revision"] == 3
    assert registry.last_site_access_change("accounting")["old_enabled"] == 1


def test_root_receipt_rejects_foreign_site_and_later_site_decision(tmp_path):
    from tools.sharepoint_site_access_service import RootSiteDecisionAuthority
    import pytest
    registry = _registry(tmp_path)
    receipt = _receipt()
    for change in ({"site_id": "other"}, {"tenant_id": "foreign"},
                   {"site_url": "https://foreign.invalid"}, {"enabled": 1},
                   {"original_claim": {"approval_id": "chat-approved"}}):
        with pytest.raises(PermissionError):
            RootSiteDecisionAuthority(_reader(), dict(receipt, **change))
    registry.set_enabled(site_id="accounting", enabled=True, actor="other",
                         approval_reference="foreign-claim", expected_revision=1)
    with pytest.raises(PermissionError, match="ORIGINAL_ENABLE_AUDIT"):
        RootSiteDecisionAuthority(_reader(), _receipt(enabled=False, revision=2)).apply(
            registry, _reader())
    assert next(row for row in registry.sites() if row["site_id"] == "accounting")["enabled"]


def test_root_receipt_requires_actual_complete_discovery(tmp_path):
    import pytest
    from tools.sharepoint_site_access_service import RootSiteDecisionAuthority
    registry = _registry(tmp_path)
    registry.discovery_failed("controlled test")
    with pytest.raises(PermissionError, match="COMPLETE_CURRENT_DISCOVERY"):
        RootSiteDecisionAuthority(_reader(), _receipt()).apply(registry, _reader())
    assert not any(row["enabled"] for row in registry.sites())


def test_receipt_read_does_not_trust_a_writable_or_absent_control_mount():
    import pytest
    from tools.sharepoint_site_access_service import read_root_site_receipt
    with pytest.raises(PermissionError, match="CONTROL_MOUNT_NOT_READ_ONLY"):
        read_root_site_receipt()
