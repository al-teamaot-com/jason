"""Disposable CI-only Grafana config forward/rollback test, not a production deployer."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

IMAGE = "grafana/grafana:12.2.1"
PASSWORD = "fixture-only-not-a-real-secret"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_manifest(root):
    manifest = json.loads((root / "config/observability/grafana-dashboard-manifest.json").read_text())
    rows = manifest["dashboards"]
    by_uid = {row["uid"]: row for row in rows}
    assert len(rows) == len(by_uid) == 21
    output = {}
    for uid, row in by_uid.items():
        path = root / row["path"]
        assert path.parent == root / "infrastructure/showcase/grafana/dashboards"
        assert sha(path) == row["sha256"]
        dashboard = json.loads(path.read_text())
        assert dashboard["uid"] == uid and dashboard["title"] == row["title"]
        output[uid] = panel_evidence(dashboard)
    return output


def panel_evidence(dashboard):
    def expressions(panels):
        found = []
        for panel in panels:
            for target in panel.get("targets", []):
                if isinstance(target.get("expr"), str):
                    found.append([panel.get("id"), target.get("refId"), target["expr"]])
            found.extend(expressions(panel.get("panels", [])))
        return found
    return {"title": dashboard["title"], "promql": sorted(expressions(dashboard.get("panels", [])), key=lambda x: json.dumps(x))}


def fixture_compose(root):
    grafana = root / "infrastructure/showcase/grafana"
    return {"services": {
        "grafana": {"image": IMAGE, "ports": ["127.0.0.1::3000"],
            "environment": {"GF_SECURITY_ADMIN_USER": "admin", "GF_SECURITY_ADMIN_PASSWORD": PASSWORD,
                "GF_USERS_ALLOW_SIGN_UP": "false", "GF_ANALYTICS_REPORTING_ENABLED": "false", "GF_ANALYTICS_CHECK_FOR_UPDATES": "false"},
            "volumes": [f"{grafana}/provisioning:/etc/grafana/provisioning:ro", f"{grafana}/dashboards:/var/lib/grafana/dashboards:ro", "grafana-data:/var/lib/grafana"]},
        "peer": {"image": "alpine:3.20", "command": ["sleep", "600"]}},
        "volumes": {"grafana-data": {}}}


def assert_only_grafana_binds(before, after):
    def without_mount_sources(config):
        c = json.loads(json.dumps(config))
        mounts = c["services"]["grafana"]["volumes"]
        found = set()
        for item in mounts:
            if item.get("target") in {"/etc/grafana/provisioning", "/var/lib/grafana/dashboards"}:
                assert item["type"] == "bind" and item["read_only"] is True
                assert item["target"] not in found
                found.add(item["target"])
                item["source"] = "FIXTURE_GENERATION"
        assert len(found) == 2
        return c
    assert without_mount_sources(before) == without_mount_sources(after)
    def sources(c):
        return {m["target"]: m["source"] for m in c["services"]["grafana"]["volumes"] if m.get("target") in {"/etc/grafana/provisioning", "/var/lib/grafana/dashboards"}}
    assert all(sources(before)[k] != sources(after)[k] for k in sources(before))


def run_fixture(baseline, candidate, evidence):
    # Only the hosted disposable CI runner runs Docker; no real host targets or credentials.
    assert os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    before = checked_manifest(baseline)
    after = checked_manifest(candidate)
    assert set(before) == set(after) and before != after
    with tempfile.TemporaryDirectory(prefix="grafana-fixture-") as temp:
        tmp = Path(temp)
        roots = {}
        for key, source in (("before", baseline), ("after", candidate)):
            dest = tmp / key
            shutil.copytree(source / "infrastructure/showcase/grafana", dest / "infrastructure/showcase/grafana")
            roots[key] = dest
        config = tmp / "compose.json"
        project = "jason-ci-grafana-" + tmp.name.rsplit("-", 1)[-1].lower()
        def compose(*args):
            return subprocess.check_output(["docker", "compose", "--project-name", project, "--file", str(config), *args], text=True, timeout=180).strip()
        def write(key):
            config.write_text(json.dumps(fixture_compose(roots[key])))
            return json.loads(compose("config", "--format", "json"))
        def object_id(service):
            v = compose("ps", "-q", service)
            assert len(v.splitlines()) == 1 and len(v) == 64
            return v
        def observe(key):
            obj = json.loads(subprocess.check_output(["docker", "inspect", object_id("grafana")], text=True, timeout=10))[0]
            mount = next(m for m in obj["Mounts"] if m["Destination"] == "/var/lib/grafana")
            actual = {m["Destination"]: m for m in obj["Mounts"]}
            for relative, target in (("provisioning", "/etc/grafana/provisioning"), ("dashboards", "/var/lib/grafana/dashboards")):
                assert actual[target]["Source"] == str(roots[key] / "infrastructure/showcase/grafana" / relative) and actual[target]["RW"] is False
            return {"image": obj["Image"], "volume": mount["Name"], "peer": object_id("peer"), "network": sorted(n["NetworkID"] for n in obj["NetworkSettings"]["Networks"].values())}
        def dashboard_read(expected):
            address = compose("port", "grafana", "3000")
            assert address.startswith("127.0.0.1:")
            token = base64.b64encode(("admin:" + PASSWORD).encode()).decode()
            def get(path):
                req = urllib.request.Request("http://" + address + path, headers={"Authorization": "Basic " + token})
                with urllib.request.urlopen(req, timeout=3) as response:
                    return json.load(response)
            deadline = time.monotonic() + 90
            while True:
                try:
                    assert get("/api/health")["version"] == "12.2.1"
                    observed = {uid: panel_evidence(get("/api/dashboards/uid/" + uid)["dashboard"]) for uid in expected}
                    assert observed == expected
                    return len(observed)
                except (OSError, KeyError, AssertionError, ValueError):
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(2)
        old_config = write("before")
        new_config = write("after")
        assert_only_grafana_binds(old_config, new_config)
        write("before")
        try:
            compose("up", "-d")
            baseline_count = dashboard_read(before)
            baseline_state = observe("before")
            write("after")
            compose("up", "-d", "--no-deps", "--pull", "never", "--no-build", "--force-recreate", "grafana")
            candidate_count = dashboard_read(after)
            assert observe("after") == baseline_state
            write("before")
            compose("up", "-d", "--no-deps", "--pull", "never", "--no-build", "--force-recreate", "grafana")
            rollback_count = dashboard_read(before)
            assert observe("before") == baseline_state
            evidence.write_text(json.dumps({"scope": "disposable fixture only", "source": os.environ["GITHUB_SHA"], "version": "12.2.1", "baseline_dashboards": baseline_count, "candidate_dashboards": candidate_count, "rollback_dashboards": rollback_count, "peer_image_volume_network_unchanged": True, "changed_dashboard_evidence": sum(before[k] != after[k] for k in before)}, indent=2, sort_keys=True) + "\n")
        finally:
            compose("down", "--volumes")


if __name__ == "__main__":
    cwd = Path.cwd().resolve()
    run_fixture(cwd / "ci-grafana-baseline", cwd, cwd / "ci-release-evidence/grafana/forward-rollback-proof.json")
