"""The opted-in document check must hold if the existing provider is unavailable."""
import json
import pytest

from jason_runtime.composition import build_runtime_application
from test_composition import _settings
from test_financial_document_discovery_maintenance import policy


def test_enabled_check_stays_required_even_without_sharepoint_provider(tmp_path, monkeypatch):
    cfg = policy()
    cfg["document_duplicate_check"] = {"enabled": True, "max_discovery_age_seconds": 3600,
                                       "max_items": 100, "max_depth": 10}
    path = tmp_path / "financial-policy.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", str(path))
    monkeypatch.delenv("JASON_SHAREPOINT_READER_PROFILE", raising=False)
    app = build_runtime_application(_settings(tmp_path))
    ingress = app.ingress.ingress
    assert ingress.document_duplicate_check_required is True
    assert ingress.document_duplicate_gate is None


def test_invalid_filing_policy_does_not_silently_disable_required_check(tmp_path, monkeypatch):
    cfg = policy()
    cfg["document_duplicate_check"] = {"enabled": True, "max_discovery_age_seconds": 3600,
                                       "max_items": 100, "max_depth": 10}
    cfg["invoice_filing"] = {"enabled": True, "require_sharepoint_duplicate_check": False}
    path = tmp_path / "financial-policy.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", str(path))
    app = build_runtime_application(_settings(tmp_path))
    assert app.ingress.ingress.document_duplicate_check_required is True
    assert app.ingress.ingress.document_duplicate_gate is None


@pytest.mark.parametrize("validation_only", [False, True])
def test_existing_governed_sharepoint_provider_is_composed_for_configured_service(tmp_path, monkeypatch, validation_only):
    from types import SimpleNamespace
    from connectors.microsoft_graph.site_access_registry import SharePointSiteAccess
    from jason_runtime import composition
    cfg = policy()
    cfg["document_duplicate_check"] = {"enabled": True, "max_discovery_age_seconds": 3600,
                                       "max_items": 100, "max_depth": 10}
    if validation_only:
        cfg["enabled"] = False
        cfg["document_duplicate_check"].update(validation_only=True, approved_site_ids=["approved-site"])
    path = tmp_path / "financial-policy.json"
    path.write_text(json.dumps(cfg))
    site_db = tmp_path / "sites.sqlite3"
    SharePointSiteAccess(str(site_db), tenant_id="tenant-reviewed")
    boundary_db, role, secret = (tmp_path / name for name in ("boundary.sqlite3", "role", "secret"))
    for file in (boundary_db, role, secret):
        file.touch()
    for name, value in {
        "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH": str(path),
        "JASON_SHAREPOINT_READER_PROFILE": "aot-sharepoint-read-v1",
        "JASON_SHAREPOINT_BOUNDARY_DB": str(boundary_db),
        "JASON_SHAREPOINT_SITE_ACCESS_DB": str(site_db),
        "JASON_SHAREPOINT_OPENBAO_ROLE_ID_PATH": str(role),
        "JASON_SHAREPOINT_OPENBAO_SECRET_ID_PATH": str(secret),
        "JASON_SHAREPOINT_AOT_TENANT_ID": "tenant-reviewed",
        "JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED": "false" if validation_only else "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(composition, "require_validated_sharepoint_service_boundary", lambda **kw: None)
    configured = []
    def invoker(**kwargs):
        configured.append(kwargs["approved_duplicate_workloads"])
        return SimpleNamespace(invoke=lambda **kw: None)
    monkeypatch.setattr(composition, "build_sharepoint_read_invoker", invoker)
    app = build_runtime_application(_settings(tmp_path))
    gate = app.ingress.ingress.document_duplicate_gate
    assert configured == [frozenset({"jason-financial-mail-intake"})]
    if validation_only:
        assert not app.ingress.ingress.document_duplicate_check_required
        assert gate is None
        checker = app.document_validation_checker
        assert checker is not None and checker.approved_site_ids == frozenset({"approved-site"})
        assert checker.attachment_reads.policy_id == "aot-financial-document-discovery-read-v1"
        assert checker.validation_scope_current()
        cfg["document_duplicate_check"]["approved_site_ids"] = ["different-site"]
        path.write_text(json.dumps(cfg))
        assert not checker.validation_scope_current()
    else:
        assert gate is not None and app.document_validation_checker is None
        checker = gate.duplicates
    assert checker.reads.policy_id == "aot-document-duplicate-check-v1"
    assert checker.check_bytes(b"not-yet-indexed").status == "incomplete"


def test_required_switch_holds_intake_if_the_policy_mount_disappears(tmp_path, monkeypatch):
    monkeypatch.setenv("JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED", "true")
    monkeypatch.setenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", str(tmp_path / "missing.json"))
    app = build_runtime_application(_settings(tmp_path))
    assert app.ingress.ingress.document_duplicate_check_required is True
    assert app.ingress.ingress.document_duplicate_gate is None


def test_validation_only_policy_is_not_global_and_never_weakens_required_switch(tmp_path, monkeypatch):
    from jason_runtime.financial_document_discovery import validate_policy, document_validation_sites, finance_service_scope
    cfg = policy(enabled=False)
    cfg["document_duplicate_check"] = {"enabled": True, "max_discovery_age_seconds": 3600,
                                       "max_items": 100, "max_depth": 10,
                                       "validation_only": True, "approved_site_ids": ["approved-site"]}
    assert document_validation_sites(validate_policy(cfg)) == frozenset({"approved-site"})
    assert finance_service_scope(cfg)["enabled"] is False
    cfg["attachment_identification"] = {"enabled": True, "mailboxes": cfg["approved_mailboxes"],
                                        "invoice_keywords": ["invoice"]}
    cfg["invoice_filing"] = {"enabled": False, "business_owners": ["Sample Organization LLC"],
                             "excluded_vendors": []}
    scope = finance_service_scope(validate_policy(cfg))
    assert scope["enabled"] is True and scope["facts_only"] is True
    assert cfg["enabled"] is False and cfg["invoice_filing"]["enabled"] is False
    path = tmp_path / "finance-policy.json"
    path.write_text(json.dumps(cfg))
    monkeypatch.setenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", str(path))
    monkeypatch.delenv("JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED", raising=False)
    monkeypatch.delenv("JASON_SHAREPOINT_READER_PROFILE", raising=False)
    app = build_runtime_application(_settings(tmp_path))
    assert app.ingress.ingress.document_duplicate_check_required is False
    assert app.ingress.ingress.document_duplicate_gate is None
    assert app.document_validation_checker is None
    monkeypatch.setenv("JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED", "true")
    app = build_runtime_application(_settings(tmp_path))
    assert app.ingress.ingress.document_duplicate_check_required is True
    assert app.ingress.ingress.document_duplicate_gate is None
    assert app.document_validation_checker is None
    cfg["enabled"] = True
    with pytest.raises(ValueError):
        validate_policy(cfg)
    cfg["enabled"] = False
    for sites in ([], ["*"], ["site", "site"]):
        cfg["document_duplicate_check"]["approved_site_ids"] = sites
        with pytest.raises(ValueError):
            validate_policy(cfg)
