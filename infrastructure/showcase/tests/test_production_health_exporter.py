from __future__ import annotations

import builtins
import importlib.util
import io
from pathlib import Path


def load_exporter():
    path = Path(__file__).resolve().parents[1] / "production_health_exporter.py"
    spec = importlib.util.spec_from_file_location("jason_production_health_exporter", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_render_metrics_is_secret_safe_and_reports_current_governed_datto_contract(monkeypatch):
    monkeypatch.setenv(
        "JASON_EXPECTED_MCP_SOURCE_REVISION",
        "0123456789abcdef0123456789abcdef01234567",
    )
    module = load_exporter()

    runtime = {
        "State": {"Running": True, "Health": {"Status": "healthy"}},
        "Config": {},
        "HostConfig": {},
        "Mounts": [],
    }
    mcp = {
        "State": {"Running": True},
        "Config": {
            "Image": module.EXPECTED_MCP_IMAGE_PREFIX + "test-release",
            "Labels": {"com.teamaot.jason.source_revision": module.EXPECTED_SOURCE_REVISION},
            "Env": [
                f"JASON_SOURCE_REVISION={module.EXPECTED_SOURCE_REVISION}",
                f"JASON_PROVIDER_READ_ACTIVATION_PROFILE={module.EXPECTED_PROVIDER_PROFILE}",
                "JASON_PROVIDER_READ_ACTIVATION_PROFILE=itglue-autotask-governed-catalog-v3",
                f"JASON_AUTOTASK_REQUESTER_AUTH_MODE={module.EXPECTED_AUTOTASK_MODE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE={module.EXPECTED_DATTO_EXECUTION_PROFILE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME={module.EXPECTED_DATTO_ALLOWLIST}",
                f"JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON={module.EXPECTED_DATTO_COMPONENTS_JSON}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID={module.EXPECTED_DATTO_DEVICE_UID}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS={module.EXPECTED_DATTO_DEVICE_CLASS}",
                f"JASON_DATTO_SITE_VARIABLE_MCP_PROFILE={module.EXPECTED_DATTO_SITE_VARIABLE_PROFILE}",
            ],
        },
        "HostConfig": {
            "NetworkMode": module.EXPECTED_MCP_NETWORK,
            "RestartPolicy": {"Name": module.EXPECTED_MCP_RESTART_POLICY},
            "PortBindings": {
                "8000/tcp": [
                    {
                        "HostIp": module.EXPECTED_MCP_HOST_IP,
                        "HostPort": module.EXPECTED_MCP_HOST_PORT,
                    }
                ]
            },
        },
        "Mounts": [
            {"Type": "bind", "RW": False, "Destination": destination}
            for destination in module.REQUIRED_SECRET_MOUNTS
        ],
    }
    openbao_container = {"State": {"Running": True}}

    def inspect(name):
        return {
            "jason-runtime": runtime,
            "jason-mcp-pilot": mcp,
            "openbao": openbao_container,
        }[name]

    monkeypatch.setattr(module, "_docker_inspect", inspect)
    monkeypatch.setattr(module, "_openbao_health", lambda: {"initialized": True, "sealed": False})
    monkeypatch.setattr(module, "_kernel_error_count", lambda: 0)
    monkeypatch.setattr(module, "_failed_systemd_units", lambda: 0)
    monkeypatch.setattr(module, "_root_writable", lambda: 1)
    monkeypatch.setattr(module, "_docker_names", lambda: ("jason-mcp-pilot-rollback-20260916T131914Z",))
    monkeypatch.setattr(module, "_production_drift_report", lambda: {"schema_version": "1.0", "status": "pass", "problems": []})

    metrics = module.render_metrics()

    assert 'jason_production_component_health{component="jason_runtime"} 1' in metrics
    assert 'jason_production_component_health{component="jason_mcp"} 1' in metrics
    assert 'jason_production_component_health{component="openbao"} 1' in metrics
    assert 'jason_mcp_contract{check="image"} 1' in metrics
    assert 'jason_mcp_contract{check="source_revision"} 1' in metrics
    assert 'jason_mcp_contract{check="provider_profile"} 1' in metrics
    assert 'jason_mcp_contract{check="datto_execution_profile"} 1' in metrics
    assert 'jason_mcp_contract{check="datto_execution_scope"} 1' in metrics
    assert 'jason_mcp_contract{check="datto_site_variable_profile"} 1' in metrics
    assert 'jason_mcp_contract{check="environment_unique"} 0' in metrics
    assert 'jason_mcp_env_duplicate_count{key="JASON_PROVIDER_READ_ACTIVATION_PROFILE"} 1' in metrics
    assert "jason_mcp_required_secret_mount_contract 1" in metrics
    assert "jason_datto_governed_execution_contract 1" in metrics
    assert "jason_datto_site_variable_contract 1" in metrics
    assert "jason_host_kernel_error_count 0" in metrics
    assert "jason_root_filesystem_writable 1" in metrics
    assert "jason_mcp_rollback_available 1" in metrics
    assert "jason_production_desired_state_converged 1" in metrics
    assert "jason_production_drift_problem_count 0" in metrics
    assert 'jason_production_health_exporter_build_info{version="5"} 1' in metrics

    for forbidden in ("password", "secret_id=", "role_id=", "access_token", "refresh_token"):
        assert forbidden not in metrics.casefold()


def test_datto_contract_fails_closed_when_scope_does_not_match(monkeypatch):
    module = load_exporter()
    mcp = {
        "State": {"Running": True},
        "Config": {
            "Image": module.EXPECTED_MCP_IMAGE_PREFIX + "test-release",
            "Labels": {"com.teamaot.jason.source_revision": module.EXPECTED_SOURCE_REVISION},
            "Env": [
                f"JASON_PROVIDER_READ_ACTIVATION_PROFILE={module.EXPECTED_PROVIDER_PROFILE}",
                f"JASON_AUTOTASK_REQUESTER_AUTH_MODE={module.EXPECTED_AUTOTASK_MODE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE={module.EXPECTED_DATTO_EXECUTION_PROFILE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME={module.EXPECTED_DATTO_ALLOWLIST}",
                f"JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON={module.EXPECTED_DATTO_COMPONENTS_JSON}",
                "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID=wrong-device",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS={module.EXPECTED_DATTO_DEVICE_CLASS}",
            ],
        },
        "HostConfig": {
            "NetworkMode": module.EXPECTED_MCP_NETWORK,
            "RestartPolicy": {"Name": module.EXPECTED_MCP_RESTART_POLICY},
            "PortBindings": {"8000/tcp": [{"HostIp": module.EXPECTED_MCP_HOST_IP, "HostPort": module.EXPECTED_MCP_HOST_PORT}]},
        },
        "Mounts": [
            {"Type": "bind", "RW": False, "Destination": destination}
            for destination in module.REQUIRED_SECRET_MOUNTS
        ],
    }
    runtime = {"State": {"Running": True, "Health": {"Status": "healthy"}}}
    openbao_container = {"State": {"Running": True}}

    monkeypatch.setattr(
        module,
        "_docker_inspect",
        lambda name: {"jason-runtime": runtime, "jason-mcp-pilot": mcp, "openbao": openbao_container}[name],
    )
    monkeypatch.setattr(module, "_openbao_health", lambda: {"initialized": True, "sealed": False})
    monkeypatch.setattr(module, "_kernel_error_count", lambda: 0)
    monkeypatch.setattr(module, "_failed_systemd_units", lambda: 0)
    monkeypatch.setattr(module, "_root_writable", lambda: 1)
    monkeypatch.setattr(module, "_docker_names", lambda: ("jason-mcp-pilot-rollback-test",))
    monkeypatch.setattr(module, "_production_drift_report", lambda: {"schema_version": "1.0", "status": "drift_detected", "problems": [{"kind": "test"}]})

    metrics = module.render_metrics()
    assert 'jason_mcp_contract{check="datto_execution_scope"} 0' in metrics
    assert "jason_datto_governed_execution_contract 0" in metrics
    assert "jason_production_desired_state_converged 0" in metrics
    assert "jason_production_drift_problem_count 1" in metrics



def test_datto_contract_fails_closed_when_component_classification_changes():
    module = load_exporter()

    bad_scope = module.EXPECTED_DATTO_COMPONENTS_JSON.replace(
        '"approval_mode":"standing_safe"}]',
        '"approval_mode":"per_run"}]',
    )
    assert bad_scope != module.EXPECTED_DATTO_COMPONENTS_JSON

    mcp = {
        "State": {"Running": True},
        "Config": {
            "Image": module.EXPECTED_MCP_IMAGE_PREFIX + "test-release",
            "Labels": {"com.teamaot.jason.source_revision": module.EXPECTED_SOURCE_REVISION},
            "Env": [
                f"JASON_SOURCE_REVISION={module.EXPECTED_SOURCE_REVISION}",
                f"JASON_PROVIDER_READ_ACTIVATION_PROFILE={module.EXPECTED_PROVIDER_PROFILE}",
                f"JASON_AUTOTASK_REQUESTER_AUTH_MODE={module.EXPECTED_AUTOTASK_MODE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE={module.EXPECTED_DATTO_EXECUTION_PROFILE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME={module.EXPECTED_DATTO_ALLOWLIST}",
                f"JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON={bad_scope}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID={module.EXPECTED_DATTO_DEVICE_UID}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS={module.EXPECTED_DATTO_DEVICE_CLASS}",
            ],
        },
        "HostConfig": {
            "NetworkMode": module.EXPECTED_MCP_NETWORK,
            "RestartPolicy": {"Name": module.EXPECTED_MCP_RESTART_POLICY},
            "PortBindings": {
                "8000/tcp": [{
                    "HostIp": module.EXPECTED_MCP_HOST_IP,
                    "HostPort": module.EXPECTED_MCP_HOST_PORT,
                }]
            },
        },
        "Mounts": [
            {"Type": "bind", "RW": False, "Destination": destination}
            for destination in module.REQUIRED_SECRET_MOUNTS
        ],
    }

    checks, _, _, _ = module._mcp_contract(mcp)
    assert checks["datto_execution_scope"] == 0


def test_root_writable_prefers_pid1_host_mount_namespace(monkeypatch):
    module = load_exporter()
    seen = []

    def fake_open(path, *args, **kwargs):
        seen.append(path)
        if path == "/proc/1/mounts":
            return io.StringIO("/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n")
        if path == "/proc/mounts":
            return io.StringIO("/dev/nvme0n1p2 / ext4 ro,relatime 0 0\n")
        raise FileNotFoundError(path)

    monkeypatch.setattr(builtins, "open", fake_open)
    assert module._root_writable() == 1
    assert seen == ["/proc/1/mounts"]


def test_root_writable_falls_back_when_pid1_mounts_unavailable(monkeypatch):
    module = load_exporter()

    def fake_open(path, *args, **kwargs):
        if path == "/proc/1/mounts":
            raise PermissionError(path)
        if path == "/proc/mounts":
            return io.StringIO("/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n")
        raise FileNotFoundError(path)

    monkeypatch.setattr(builtins, "open", fake_open)
    assert module._root_writable() == 1


def test_missing_components_fail_closed(monkeypatch):
    module = load_exporter()
    monkeypatch.setattr(module, "_docker_inspect", lambda _name: {})
    monkeypatch.setattr(module, "_openbao_health", lambda: {})
    monkeypatch.setattr(module, "_kernel_error_count", lambda: -1)
    monkeypatch.setattr(module, "_failed_systemd_units", lambda: -1)
    monkeypatch.setattr(module, "_root_writable", lambda: -1)
    monkeypatch.setattr(module, "_docker_names", lambda: ())
    monkeypatch.setattr(module, "_production_drift_report", lambda: {})

    metrics = module.render_metrics()

    assert 'jason_production_component_health{component="jason_runtime"} 0' in metrics
    assert 'jason_production_component_health{component="jason_mcp"} 0' in metrics
    assert 'jason_production_component_health{component="openbao"} 0' in metrics
    assert "jason_mcp_required_secret_mount_contract 0" in metrics
    assert "jason_datto_governed_execution_contract 0" in metrics
    assert "jason_root_filesystem_writable -1" in metrics
    assert "jason_mcp_rollback_available 0" in metrics
    assert "jason_production_desired_state_converged 0" in metrics
    assert "jason_production_drift_problem_count -1" in metrics


def test_datto_contract_allows_additional_governed_components() -> None:
    module = load_exporter()
    actual_components = module.EXPECTED_DATTO_COMPONENTS_JSON[:-1] + (
        ',{"uid":"extra-component","name":"Additional Governed Diagnostic",'
        '"approval_mode":"per_run"}]'
    )
    mcp = {
        "State": {"Running": True},
        "Config": {
            "Image": module.EXPECTED_MCP_IMAGE_PREFIX + "test-release",
            "Labels": {"com.teamaot.jason.source_revision": module.EXPECTED_SOURCE_REVISION},
            "Env": [
                f"JASON_SOURCE_REVISION={module.EXPECTED_SOURCE_REVISION}",
                f"JASON_PROVIDER_READ_ACTIVATION_PROFILE={module.EXPECTED_PROVIDER_PROFILE}",
                f"JASON_AUTOTASK_REQUESTER_AUTH_MODE={module.EXPECTED_AUTOTASK_MODE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE={module.EXPECTED_DATTO_EXECUTION_PROFILE}",
                f"JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME={module.EXPECTED_DATTO_ALLOWLIST}",
                f"JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON={actual_components}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID={module.EXPECTED_DATTO_DEVICE_UID}",
                f"JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS={module.EXPECTED_DATTO_DEVICE_CLASS}",
            ],
        },
        "HostConfig": {
            "NetworkMode": module.EXPECTED_MCP_NETWORK,
            "RestartPolicy": {"Name": module.EXPECTED_MCP_RESTART_POLICY},
            "PortBindings": {
                "8000/tcp": [{
                    "HostIp": module.EXPECTED_MCP_HOST_IP,
                    "HostPort": module.EXPECTED_MCP_HOST_PORT,
                }]
            },
        },
        "Mounts": [
            {"Type": "bind", "RW": False, "Destination": destination}
            for destination in module.REQUIRED_SECRET_MOUNTS
        ],
    }

    checks, _, _, _ = module._mcp_contract(mcp)
    assert checks["datto_execution_scope"] == 1


def test_provider_canary_metrics_are_bounded_and_secret_safe(monkeypatch):
    module = load_exporter()
    monkeypatch.setattr(module, "_docker_inspect", lambda _name: {})
    monkeypatch.setattr(module, "_openbao_health", lambda: {})
    monkeypatch.setattr(module, "_kernel_error_count", lambda: 0)
    monkeypatch.setattr(module, "_failed_systemd_units", lambda: 0)
    monkeypatch.setattr(module, "_root_writable", lambda: 1)
    monkeypatch.setattr(module, "_docker_names", lambda: ())
    monkeypatch.setattr(
        module,
        "_provider_canary_report",
        lambda: {
            "schema_version": 1,
            "generated_at_epoch": 1234.5,
            "results": [
                {
                    "provider": "autotask",
                    "capability": "service.company.search",
                    "healthy": True,
                    "latency_seconds": 0.42,
                    "error_class": "none",
                    "correlation_id": "corr_secret_not_exported",
                },
                {
                    "provider": "it_glue",
                    "capability": "documentation.organization.search",
                    "healthy": False,
                    "latency_seconds": 1.25,
                    "error_class": "provider_unavailable",
                    "correlation_id": "corr_secret_not_exported_2",
                },
            ],
        },
    )

    metrics = module.render_metrics()

    assert "jason_provider_canary_report_timestamp_seconds 1234.500000" in metrics
    assert 'jason_provider_canary_health{provider="autotask",capability="service.company.search"} 1' in metrics
    assert 'jason_provider_canary_health{provider="it_glue",capability="documentation.organization.search"} 0' in metrics
    assert 'error_class="provider_unavailable"' in metrics
    assert "corr_secret_not_exported" not in metrics
    assert "__jason_provider_canary_nonexistent__" not in metrics


def test_service_reads_the_protected_drift_readback(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone

    unit = (Path(__file__).resolve().parents[1] / "systemd" / "jason-production-health-exporter.service").read_text()
    assert "Environment=JASON_PRODUCTION_DRIFT_REPORT_PATH=/var/lib/jason/openclaw/release-manager/protected-readback/production-drift.json" in unit.splitlines()
    report = tmp_path / "production-drift.json"
    def write_report(observed):
        report.write_text(json.dumps({"schema_version": "1.0", "status": "pass", "problems": [], "observed_at": observed}))

    write_report(datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv("JASON_PRODUCTION_DRIFT_REPORT_PATH", str(report))
    module = load_exporter()
    assert module._production_drift_report()["status"] == "pass"
    write_report((datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat())
    assert module._production_drift_report() == {}
    write_report((datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat())
    assert module._production_drift_report() == {}
    write_report("not-a-timestamp")
    assert module._production_drift_report() == {}
    write_report(datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv("JASON_PRODUCTION_DRIFT_MAX_AGE_SECONDS", "invalid")
    assert module._production_drift_report() == {}
    report.write_text("invalid")
    assert module._production_drift_report() == {}
    report.unlink()
    assert module._production_drift_report() == {}
