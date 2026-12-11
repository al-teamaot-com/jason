#!/usr/bin/env python3
"""Create-only, exact-scoped Grafana provisioning for the MSA mapping page.

No existing dashboard, datasource, credential or Grafana setting may be
overwritten. Source validation is offline; direct --apply is denied.
The existing protected Release Manager must verify production approval before
any separate privileged executor invokes the create-only install function.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


DASHBOARD_UID = "jason-itglue-msa-matching"
DATASOURCE_UID = "jason-itglue-msa-mapping"
DATASOURCE_URL = "http://jason-itglue-msa-mapping:9586"
DASHBOARD = Path("infrastructure/itglue-msa-mapping/grafana/jason-itglue-msa-matching.json")

_EXPECTED_HEADER = "Authorization"
_EXPECTED_HOSTS = [DATASOURCE_URL]


def _verified_datasource_metadata(ds: dict) -> bool:
    """Only opaque secret presence is readable; never infer the token value."""
    if not isinstance(ds, dict):
        return False
    config = ds.get("jsonData")
    protected = ds.get("secureJsonFields")
    return (ds.get("uid") == DATASOURCE_UID
            and ds.get("type") == "yesoreyeram-infinity-datasource"
            and ds.get("url") == DATASOURCE_URL
            and ds.get("access") == "proxy"
            and ds.get("isDefault") is False
            and isinstance(config, dict)
            and config.get("httpHeaderName1") == _EXPECTED_HEADER
            and config.get("allowedHosts") == _EXPECTED_HOSTS
            and config.get("allowDangerousHTTPMethods") is False
            and isinstance(protected, dict)
            and protected.get("httpHeaderValue1") is True)




def validate_dashboard(root: Path) -> dict:
    path = root / DASHBOARD
    raw = path.read_bytes()
    doc = json.loads(raw)
    if doc.get("uid") != DASHBOARD_UID or doc.get("editable") is not False:
        raise ValueError("MSA_GRAFANA_DASHBOARD_UID_OR_GOVERNANCE_INVALID")
    panels = doc.get("panels")
    if not isinstance(panels, list) or len(panels) < 4:
        raise ValueError("MSA_GRAFANA_DASHBOARD_INCOMPLETE")
    ids = [p.get("id") for p in panels]
    if len(ids) != len(set(ids)):
        raise ValueError("MSA_GRAFANA_PANEL_IDS_NOT_UNIQUE")
    form = [p for p in panels if p.get("type") == "volkovlabs-form-panel"]
    if len(form) != 1:
        raise ValueError("MSA_GRAFANA_ONE_APPROVED_FORM_REQUIRED")
    js = form[0].get("options", {}).get("initial", {}).get("code", "")
    for marker in (
        "/itglue-msa/preview", "itglue_org_id",
        "company_id",
    ):
        if marker not in js:
            raise ValueError("MSA_GRAFANA_FORM_CONTRACT_INCOMPLETE")
    if "api_key" in js or "x-api-key" in js or "secret_id" in js:
        raise ValueError("MSA_GRAFANA_FORM_MUST_NOT_CONTAIN_PROVIDER_CREDENTIALS")
    if any(unsafe in js for unsafe in (
            "/itglue-msa/confirm", "approval_reference",
            "window.__jasonItGlueMsaReview", "Apply exact approved match")):
        raise ValueError("MSA_GRAFANA_DIRECT_WRITE_OR_BROWSER_APPROVAL_DENIED")
    for panel in panels:
        for target in panel.get("targets", []):
            if target.get("datasource", {}).get("uid") != DATASOURCE_UID:
                raise ValueError("MSA_GRAFANA_FOREIGN_DATASOURCE_DENIED")
            if not str(target.get("url", "")).startswith("/itglue-msa/"):
                raise ValueError("MSA_GRAFANA_UNAPPROVED_API_ROUTE")
    return {
        "dashboard_uid": DASHBOARD_UID, "datasource_uid": DATASOURCE_UID,
        "panels": len(panels),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _request(base: str, bearer: str, method: str, path: str, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(
        base.rstrip("/") + path, method=method, data=body,
        headers={
            "Authorization": "Bearer " + bearer,
            "Content-Type": "application/json", "Accept": "application/json",
        },
    )
    try:
        with urlopen(req, timeout=12) as r:
            data = r.read()
            return r.status, json.loads(data) if data else {}
    except HTTPError as e:
        if e.code == 404:
            return 404, None
        raise RuntimeError("MSA_GRAFANA_HTTP_" + str(e.code)) from e


def _required_token(file: str) -> str:
    p = Path(file)
    if p.is_symlink() or not p.is_file():
        raise PermissionError("MSA_GRAFANA_SECRET_FILE_REQUIRED")
    token = p.read_text().strip()
    if len(token) < 32:
        raise PermissionError("MSA_GRAFANA_SECRET_NOT_PROVISIONED")
    return token


def preflight(*, base: str, bearer: str, dashboard_path: Path) -> dict:
    if not bearer:
        raise PermissionError("MSA_GRAFANA_SERVICE_CREDENTIAL_REQUIRED")
    doc = json.loads(dashboard_path.read_text())
    if doc.get("uid") != DASHBOARD_UID:
        raise PermissionError("MSA_GRAFANA_WRONG_DASHBOARD")
    code, health = _request(base, bearer, "GET", "/api/health")
    if code != 200 or not isinstance(health, dict):
        raise RuntimeError("MSA_GRAFANA_HEALTH_UNAVAILABLE")
    for plugin in ("volkovlabs-form-panel", "yesoreyeram-infinity-datasource"):
        code, item = _request(base, bearer, "GET", f"/api/plugins/{plugin}/settings")
        if code != 200 or not isinstance(item, dict) or item.get("enabled") is False:
            raise RuntimeError("MSA_GRAFANA_REQUIRED_PLUGIN_MISSING")
    code, folders = _request(base, bearer, "GET", "/api/folders")
    matches = [x for x in folders if x.get("title") == "Jason" and x.get("uid")] if code == 200 and isinstance(folders, list) else []
    if len(matches) != 1:
        raise PermissionError("MSA_GRAFANA_EXACT_JASON_FOLDER_REQUIRED")
    dcode, ds = _request(base, bearer, "GET", f"/api/datasources/uid/{DATASOURCE_UID}")
    vcode, existing = _request(base, bearer, "GET", f"/api/dashboards/uid/{DASHBOARD_UID}")
    if dcode not in {200, 404} or vcode not in {200, 404}:
        raise RuntimeError("MSA_GRAFANA_LOOKUP_FAILED")
    if ds is not None and not _verified_datasource_metadata(ds):
        raise PermissionError("MSA_GRAFANA_DATASOURCE_SCOPE_OR_SECRET_UNVERIFIED")
    if existing is not None:
        curr = existing.get("dashboard", {})
        if curr.get("uid") != DASHBOARD_UID:
            raise PermissionError("MSA_GRAFANA_DASHBOARD_UID_COLLISION")
        # Never overwrite a dashboard owned by another rollout, even if its
        # UID matches. A mismatch is a reviewed reconciliation, not automatic.
        current_panels = curr.get("panels")
        if current_panels != doc.get("panels"):
            raise PermissionError("MSA_GRAFANA_DASHBOARD_DRIFT_DENIED")
    if (ds is None) != (existing is None):
        raise PermissionError("MSA_GRAFANA_PARTIAL_EXISTING_INSTALL_DENIED")
    return {
        "status": "preflight", "folder_uid": matches[0]["uid"],
        "datasource_exists": ds is not None,
        "dashboard_exists": existing is not None,
        "changed": False,
    }


def install(*, base: str, bearer: str, service_bearer: str,
            dashboard_path: Path, apply: bool) -> dict:
    state = preflight(base=base, bearer=bearer, dashboard_path=dashboard_path)
    if not apply:
        return state
    if state["datasource_exists"]:
        return {
            "status": "existing_assets_metadata_verified",
            "changed": False,
            "dashboard_uid": DASHBOARD_UID,
            "datasource_uid": DATASOURCE_UID,
            "opaque_secret_present": True,
            "secret_value_verified": False,
            "owner_identity_verified": False,
            "operational_verified": False,
        }
    if len(service_bearer) < 32:
        raise PermissionError("MSA_GRAFANA_PRIVATE_PROXY_TOKEN_REQUIRED")
    payload = {
        "name": "Jason IT Glue MSA Matching",
        "uid": DATASOURCE_UID,
        "type": "yesoreyeram-infinity-datasource",
        "access": "proxy", "url": DATASOURCE_URL,
        "jsonData": {
            "httpHeaderName1": _EXPECTED_HEADER,
            "allowedHosts": _EXPECTED_HOSTS,
            "allowDangerousHTTPMethods": False,
            "global_queries": [],
        },
        "secureJsonData": {"httpHeaderValue1": "Bearer " + service_bearer},
        "isDefault": False,
    }
    _request(base, bearer, "POST", "/api/datasources", payload)
    dashboard = json.loads(dashboard_path.read_text())
    _request(base, bearer, "POST", "/api/dashboards/db", {
        "dashboard": dashboard, "overwrite": False,
        "folderUid": state["folder_uid"],
        "message": "Exact approved source-only MSA matching dashboard",
    })
    _, ds = _request(base, bearer, "GET", f"/api/datasources/uid/{DATASOURCE_UID}")
    _, dash = _request(base, bearer, "GET", f"/api/dashboards/uid/{DASHBOARD_UID}")
    if (not _verified_datasource_metadata(ds) or not dash
            or dash.get("dashboard", {}).get("uid") != DASHBOARD_UID
            or dash.get("dashboard", {}).get("panels") != dashboard.get("panels")):
        raise RuntimeError("MSA_GRAFANA_PROVIDER_READBACK_FAILED")
    return {
        "status": "assets_created_metadata_readback_verified",
        "changed": True,
        "dashboard_uid": DASHBOARD_UID,
        "datasource_uid": DATASOURCE_UID,
        "opaque_secret_present": True,
        "secret_value_verified": False,
        "owner_identity_verified": False,
        "operational_verified": False,
    }


def main():
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--apply", action="store_true")
    p.add_argument("--expected-sha", default="")
    args = p.parse_args()
    if args.apply:
        # This source-only tool has no approved production approval-verifier.
        # A Git SHA and possession of a Grafana token are not authority to
        # modify production. The existing protected Release Manager must
        # verify the exact action first and invoke install() from its
        # governed, audited release path; this CLI never promotes itself.
        raise PermissionError("MSA_GRAFANA_CANONICAL_RELEASE_MANAGER_REQUIRED")
    metadata = validate_dashboard(root)
    if args.check_only:
        print(json.dumps({"status": "validated", "network_contacted": False, **metadata}, sort_keys=True))
        return
    base = os.getenv("JASON_GRAFANA_URL", "http://127.0.0.1:3000")
    bearer = _required_token(os.environ["JASON_GRAFANA_API_TOKEN_FILE"])
    result = install(base=base, bearer=bearer, service_bearer="",
                     dashboard_path=root / DASHBOARD, apply=False)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
