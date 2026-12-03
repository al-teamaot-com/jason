"""Create-only exact-scope Grafana installer tests for MSA mapping."""
import json
from pathlib import Path

import pytest

from tools import itglue_msa_grafana_install as inst


ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / inst.DASHBOARD
GRAFANA_TOKEN = "grafana-admin-test-token-1234567890"
CONTROL_TOKEN = "owner-only-mapping-proxy-test-token-1234567890"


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
            self.ds = {
                "uid": inst.DATASOURCE_UID, "type": "yesoreyeram-infinity-datasource",
                "url": inst.DATASOURCE_URL,
            }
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
               "/itglue-msa/confirm" in x["options"]["initial"]["code"]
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
    assert created["status"] == "verified"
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
    assert existing["status"] == "already_verified"
    assert not existing["changed"]
    assert all(method == "GET" for method, *_ in fake.calls)


@pytest.mark.parametrize("existing", ["wrong_ds", "wrong_dashboard", "half_installed"])
def test_name_collision_or_partial_installed_never_overwritten(monkeypatch, existing):
    dashboard = json.loads(DASH.read_text())
    ds = {"uid": inst.DATASOURCE_UID, "type": "yesoreyeram-infinity-datasource",
          "url": inst.DATASOURCE_URL}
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
