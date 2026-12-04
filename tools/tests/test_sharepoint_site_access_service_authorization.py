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
