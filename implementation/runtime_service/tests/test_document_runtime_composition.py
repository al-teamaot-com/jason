"""The opted-in document check must hold if the existing provider is unavailable."""
import json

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


def test_existing_governed_sharepoint_provider_is_composed_for_configured_service(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from connectors.microsoft_graph.site_access_registry import SharePointSiteAccess
    from jason_runtime import composition
    cfg = policy()
    cfg["document_duplicate_check"] = {"enabled": True, "max_discovery_age_seconds": 3600,
                                       "max_items": 100, "max_depth": 10}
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
        "JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED": "true",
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
    assert gate is not None and gate.duplicates.reads.policy_id == "aot-document-duplicate-check-v1"
    assert gate.duplicates.check_bytes(b"not-yet-indexed").status == "incomplete"


def test_required_switch_holds_intake_if_the_policy_mount_disappears(tmp_path, monkeypatch):
    monkeypatch.setenv("JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED", "true")
    monkeypatch.setenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", str(tmp_path / "missing.json"))
    app = build_runtime_application(_settings(tmp_path))
    assert app.ingress.ingress.document_duplicate_check_required is True
    assert app.ingress.ingress.document_duplicate_gate is None
