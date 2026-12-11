"""Create-only exact-scope Grafana installer tests for MSA mapping."""
import json
from pathlib import Path

import pytest

from tools import itglue_msa_grafana_install as inst


ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / inst.DASHBOARD
GRAFANA_TOKEN = "grafana-admin-test-token-1234567890"
CONTROL_TOKEN = "owner-only-mapping-proxy-test-token-1234567890"


def configured_datasource():
    return {
        "uid": inst.DATASOURCE_UID,
        "type": "yesoreyeram-infinity-datasource",
        "url": inst.DATASOURCE_URL,
        "access": "proxy",
        "isDefault": False,
        "jsonData": {
            "httpHeaderName1": "Authorization",
            "allowedHosts": [inst.DATASOURCE_URL],
            "allowDangerousHTTPMethods": False,
            "global_queries": [],
        },
        "secureJsonFields": {"httpHeaderValue1": True},
    }


class GrafanaFake:
    def __init__(self, *, ds=None, dashboard=None):
        self.ds = ds
        self.dashboard = dashboard
        self.calls = []
        self.folder = "jason-folder"

    def request(self, base, bearer, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "GET":
            if path == "/api/health":
                return 200, {"database": "ok"}
            if path.startswith("/api/plugins/"):
                return 200, {"enabled": True}
            if path == "/api/folders":
                return 200, [{"title": "Jason", "uid": self.folder}]
            if path.endswith("/" + inst.DATASOURCE_UID):
                return (200, self.ds) if self.ds else (404, None)
            if path.endswith("/" + inst.DASHBOARD_UID):
                return (200, {"dashboard": self.dashboard}) if self.dashboard else (404, None)
        if method == "POST" and path == "/api/datasources":
            assert payload["uid"] == inst.DATASOURCE_UID
            assert payload["secureJsonData"]["httpHeaderValue1"] == "Bearer " + CONTROL_TOKEN
            assert payload["jsonData"]["allowedHosts"] == [inst.DATASOURCE_URL]
            assert payload["jsonData"]["allowDangerousHTTPMethods"] is False
            self.ds = configured_datasource()
            return 200, {"id": 18}
        if method == "POST" and path == "/api/dashboards/db":
            assert payload["overwrite"] is False
            assert payload["folderUid"] == "jason-folder"
            self.dashboard = payload["dashboard"]
            return 200, {"uid": inst.DASHBOARD_UID}
        raise AssertionError((method, path))


def test_offline_dashboard_source_contract_is_validated():
    info = inst.validate_dashboard(ROOT)
    assert info["panels"] == 5
    assert info["dashboard_uid"] == inst.DASHBOARD_UID
    assert len(info["sha256"]) == 64
    content = json.loads(DASH.read_text())
    assert content["editable"] is False
    assert all(x.get("type") != "volkovlabs-form-panel" or
               "/itglue-msa/confirm" not in x["options"]["initial"]["code"]
               for x in content["panels"])
    assert all(x.get("type") != "volkovlabs-form-panel" or
               "approval_reference" not in x["options"]["initial"]["code"]
               for x in content["panels"])


def test_preflight_makes_no_grafana_mutations(monkeypatch):
    fake = GrafanaFake()
    monkeypatch.setattr(inst, "_request", fake.request)
    result = inst.install(
        base="http://grafana:3000", bearer=GRAFANA_TOKEN,
        service_bearer="", dashboard_path=DASH, apply=False,
    )
    assert result["status"] == "preflight"
    assert not result["changed"]
    assert all(method == "GET" for method, *_ in fake.calls)


def test_apply_creates_only_two_new_uids_and_second_run_is_noop(monkeypatch):
    fake = GrafanaFake()
    monkeypatch.setattr(inst, "_request", fake.request)
    created = inst.install(
        base="http://grafana:3000", bearer=GRAFANA_TOKEN,
        service_bearer=CONTROL_TOKEN, dashboard_path=DASH, apply=True,
    )
    assert created["status"] == "assets_created_metadata_readback_verified"
    assert created["opaque_secret_present"] is True
    assert created["secret_value_verified"] is False
    assert created["operational_verified"] is False
    writes = [(method, path) for method, path, _ in fake.calls if method != "GET"]
    assert writes == [
        ("POST", "/api/datasources"),
        ("POST", "/api/dashboards/db"),
    ]
    fake.calls.clear()
    existing = inst.install(
        base="http://grafana:3000", bearer=GRAFANA_TOKEN,
        service_bearer="", dashboard_path=DASH, apply=True,
    )
    assert existing["status"] == "existing_assets_metadata_verified"
    assert existing["secret_value_verified"] is False
    assert existing["owner_identity_verified"] is False
    assert not existing["changed"]
    assert all(method == "GET" for method, *_ in fake.calls)


@pytest.mark.parametrize("existing", ["wrong_ds", "wrong_dashboard", "half_installed"])
def test_name_collision_or_partial_installed_never_overwritten(monkeypatch, existing):
    dashboard = json.loads(DASH.read_text())
    ds = configured_datasource()
    if existing == "wrong_ds":
        ds["url"] = "http://unapproved.example:9586"
        fake = GrafanaFake(ds=ds, dashboard=dashboard)
    elif existing == "wrong_dashboard":
        dashboard["panels"][0]["title"] = "Unrelated content"
        fake = GrafanaFake(ds=ds, dashboard=dashboard)
    else:
        fake = GrafanaFake(ds=ds)
    monkeypatch.setattr(inst, "_request", fake.request)
    with pytest.raises(PermissionError):
        inst.install(
            base="http://grafana:3000", bearer=GRAFANA_TOKEN,
            service_bearer=CONTROL_TOKEN, dashboard_path=DASH, apply=True,
        )
    assert all(method == "GET" for method, *_ in fake.calls)


def test_invalid_dashboard_uid_is_rejected_offline(tmp_path):
    data = json.loads(DASH.read_text())
    data["uid"] = "other"
    root = tmp_path
    path = root / inst.DASHBOARD
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="UID_OR_GOVERNANCE"):
        inst.validate_dashboard(root)


def test_wrong_datasource_in_existing_dashboard_is_not_accepted(tmp_path):
    data = json.loads(DASH.read_text())
    data["panels"][1]["targets"][0]["datasource"]["uid"] = "some-other-datasource"
    path = tmp_path / inst.DASHBOARD
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="FOREIGN_DATASOURCE"):
        inst.validate_dashboard(tmp_path)

@pytest.mark.parametrize("tamper", [
    lambda ds: ds["secureJsonFields"].pop("httpHeaderValue1"),
    lambda ds: ds["jsonData"].update({"httpHeaderName1": "X-Other"}),
    lambda ds: ds["jsonData"].update({"allowedHosts": ["http://other.example"]}),
    lambda ds: ds["jsonData"].update({"allowDangerousHTTPMethods": True}),
    lambda ds: ds.update({"access": "direct"}),
    lambda ds: ds.update({"isDefault": True}),
])
def test_existing_datasource_missing_secret_or_bounded_host_is_not_verified(monkeypatch, tamper):
    datasource = configured_datasource()
    tamper(datasource)
    fake = GrafanaFake(ds=datasource, dashboard=json.loads(DASH.read_text()))
    monkeypatch.setattr(inst, "_request", fake.request)
    with pytest.raises(PermissionError, match="DATASOURCE_SCOPE_OR_SECRET_UNVERIFIED"):
        inst.install(
            base="http://grafana:3000", bearer=GRAFANA_TOKEN,
            service_bearer=CONTROL_TOKEN, dashboard_path=DASH, apply=True,
        )
    assert all(method == "GET" for method, *_ in fake.calls)


def test_existing_grafana_secret_value_is_never_claimed_verified(monkeypatch):
    fake = GrafanaFake(ds=configured_datasource(), dashboard=json.loads(DASH.read_text()))
    monkeypatch.setattr(inst, "_request", fake.request)
    result = inst.install(
        base="http://grafana:3000", bearer=GRAFANA_TOKEN,
        service_bearer="", dashboard_path=DASH, apply=True,
    )
    assert result["opaque_secret_present"]
    assert not result["secret_value_verified"]
    assert not result["owner_identity_verified"]
    assert not result["operational_verified"]
    assert all(method == "GET" for method, *_ in fake.calls)


def test_standalone_cli_apply_denied_before_any_credential_or_provider_access(monkeypatch):
    import sys

    monkeypatch.setattr(
        sys, "argv", [
            "itglue_msa_grafana_install.py",
            "--apply",
            "--expected-sha=" + "a"*40,
        ],
    )
    monkeypatch.setattr(
        inst, "_required_token",
        lambda *_: (_ for _ in ()).throw(AssertionError("credential read forbidden")),
    )
    monkeypatch.setattr(
        inst, "_request",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("network write forbidden")
        ),
    )
    monkeypatch.setattr(
        inst, "validate_dashboard",
        lambda *_: (_ for _ in ()).throw(AssertionError("apply must reject first")),
    )
    with pytest.raises(PermissionError, match="CANONICAL_RELEASE_MANAGER_REQUIRED"):
        inst.main()


def test_sidecar_image_includes_canonical_orchestration_event_store():
    source = (ROOT / "infrastructure/itglue-msa-mapping/Dockerfile").read_text()
    assert "COPY implementation/orchestrator /app/implementation/orchestrator" in source
    assert "COPY implementation/kernel /app/implementation/kernel" in source
    assert "COPY implementation/connectors /app/implementation/connectors" in source
    assert "USER 1000:1000" in source


def test_grafana_manual_review_exposes_native_psa_identifiers_and_credit_hold_review():
    dashboard = json.loads(DASH.read_text())
    by_id = {p["id"]: p for p in dashboard["panels"]}
    clients = by_id[2]["targets"][0]["columns"]
    organizations = by_id[3]["targets"][0]["columns"]
    client_fields = {x["selector"] for x in clients}
    org_fields = {x["selector"] for x in organizations}
    assert {"psa_company_number", "credit_hold_review"} <= client_fields
    assert {"psa_company_number", "psa_integrated"} <= org_fields
    assert "Autotask PSA Number" in by_id[2]["targets"][0]["columns"][2]["text"]
    assert "IT Glue PSA Number" in [x["text"] for x in organizations]



def test_isolated_sidecar_docker_build_context_includes_exact_source_only():
    ignore = (ROOT / ".dockerignore").read_text()
    for line in (
        "!infrastructure/itglue-msa-mapping/",
        "!infrastructure/itglue-msa-mapping/Dockerfile",
        "!infrastructure/itglue-msa-mapping/server.py",
        "!infrastructure/itglue-msa-mapping/policy.json",
    ):
        assert line in ignore
    # Explicit exclusion prevents accidental packaging of dashboards,
    # credential examples or other unreviewed local files in the image.
    assert "infrastructure/itglue-msa-mapping/*" in ignore


def test_dashboard_cannot_be_changed_to_direct_client_mapping_execution(tmp_path):
    current = json.loads(DASH.read_text())
    form = next(x for x in current["panels"]
                if x.get("type") == "volkovlabs-form-panel")
    form["options"]["initial"]["code"] += (
        "\nfetch('/itglue-msa/confirm',{method:'POST'});"
    )
    path = tmp_path / inst.DASHBOARD
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(current))
    with pytest.raises(ValueError, match="DIRECT_WRITE_OR_BROWSER_APPROVAL_DENIED"):
        inst.validate_dashboard(tmp_path)
