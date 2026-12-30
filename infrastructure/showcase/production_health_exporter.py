#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

HOST = os.environ.get("JASON_PRODUCTION_HEALTH_HOST", "0.0.0.0")
PORT = int(os.environ.get("JASON_PRODUCTION_HEALTH_PORT", "9467"))
PROVIDER_CANARY_REPORT_PATH = os.environ.get(
    "JASON_PROVIDER_CANARY_REPORT_PATH",
    "/var/lib/jason/provider-health-canaries.json",
)
PRODUCTION_DRIFT_REPORT_PATH = os.environ.get(
    "JASON_PRODUCTION_DRIFT_REPORT_PATH",
    "/var/lib/jason/openclaw/release-manager/production-drift.json",
)
PROVIDER_CANARY_CAPABILITIES = {
    "autotask": "service.company.search",
    "it_glue": "documentation.organization.search",
    "datto_rmm": "endpoint.device.search",
    "microsoft_graph": "identity.user.search",
}
PROVIDER_CANARY_ERROR_CLASSES = frozenset(
    {
        "none",
        "authority_denied",
        "information_release_denied",
        "timeout",
        "provider_unavailable",
        "provider_error",
        "unexpected_provider",
        "execution_failed",
        "runner_error",
    }
)

EXPECTED_MCP_IMAGE_PREFIX = os.environ.get(
    "JASON_EXPECTED_MCP_IMAGE_PREFIX",
    "jason-mcp:",
)
EXPECTED_SOURCE_REVISION = os.environ.get(
    "JASON_EXPECTED_MCP_SOURCE_REVISION",
    "",
).strip()
EXPECTED_PROVIDER_PROFILE = os.environ.get(
    "JASON_EXPECTED_PROVIDER_PROFILE",
    "itglue-autotask-entra-procurement-billing-reconciliation-catalog-v10",
)
EXPECTED_AUTOTASK_MODE = os.environ.get(
    "JASON_EXPECTED_AUTOTASK_REQUESTER_MODE",
    "jason_managed",
)
EXPECTED_DATTO_EXECUTION_PROFILE = os.environ.get(
    "JASON_EXPECTED_DATTO_EXECUTION_PROFILE",
    "owner-diagnostic-v1",
)
EXPECTED_DATTO_ALLOWLIST = os.environ.get(
    "JASON_EXPECTED_DATTO_EXECUTION_ALLOWLIST",
    "AOT governed diagnostic pilot",
)
EXPECTED_DATTO_COMPONENTS_JSON = os.environ.get(
    "JASON_EXPECTED_DATTO_COMPONENTS_JSON",
    (
        '[{"uid":"afb858ae-e0d5-4c7b-b0da-8617a22b60d4",'
        '"name":"Get-DNS Settings AOT Ver 06042025-1",'
        '"approval_mode":"standing_safe"},'
        '{"uid":"8cb0f063-5875-452e-88ad-2e1748ed0fd0",'
        '"name":"Check Datto EDR/AV Status AOT Ver 12122025-1",'
        '"approval_mode":"standing_safe"}]'
    ),
)
EXPECTED_DATTO_DEVICE_UID = os.environ.get(
    "JASON_EXPECTED_DATTO_DEVICE_UID",
    "69571572-83f7-1e33-9cdf-01717d4e74a4",
)
EXPECTED_DATTO_DEVICE_CLASS = os.environ.get(
    "JASON_EXPECTED_DATTO_DEVICE_CLASS",
    "Desktop",
)
EXPECTED_DATTO_SITE_VARIABLE_PROFILE = os.environ.get(
    "JASON_EXPECTED_DATTO_SITE_VARIABLE_PROFILE",
    "owner-site-variable-v1",
)

EXPECTED_MCP_NETWORK = "jason-core"
EXPECTED_MCP_HOST_IP = "10.87.246.157"
EXPECTED_MCP_HOST_PORT = "8765"
EXPECTED_MCP_RESTART_POLICY = "unless-stopped"

WATCHED_ENV_KEYS = (
    "JASON_SOURCE_REVISION",
    "JASON_PROVIDER_READ_ACTIVATION_PROFILE",
    "JASON_AUTOTASK_REQUESTER_AUTH_MODE",
    "JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE",
    "JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME",
    "JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON",
    "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID",
    "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS",
    "JASON_DATTO_SITE_VARIABLE_MCP_PROFILE",
)

REQUIRED_SECRET_MOUNTS = frozenset(
    {
        "/run/jason-secrets/openbao/role_id",
        "/run/jason-secrets/openbao/secret_id",
        "/run/jason-secrets/openbao/autotask/role_id",
        "/run/jason-secrets/openbao/autotask/secret_id",
        "/run/jason-secrets/openbao/autotask-write/role_id",
        "/run/jason-secrets/openbao/autotask-write/secret_id",
        "/run/jason-secrets/openbao/it-glue/role_id",
        "/run/jason-secrets/openbao/it-glue/secret_id",
        "/run/jason-secrets/openbao/datto-edr/role_id",
        "/run/jason-secrets/openbao/datto-edr/secret_id",
        "/run/jason-secrets/openbao/microsoft-graph/role_id",
        "/run/jason-secrets/openbao/microsoft-graph/secret_id",
        "/run/jason-secrets/openbao/openai/role_id",
        "/run/jason-secrets/openbao/openai/secret_id",
        "/run/jason-secrets/openbao/aws-ses/role_id",
        "/run/jason-secrets/openbao/aws-ses/secret_id",
        "/run/jason-secrets/openbao/datto-rmm-execution/role_id",
        "/run/jason-secrets/openbao/datto-rmm-execution/secret_id",
    }
)

_CACHE: dict[str, tuple[float, int]] = {}


def _metric_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _run(args: list[str], timeout: float = 3.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _docker_inspect(container: str) -> dict:
    completed = _run(["docker", "inspect", container])
    if completed is None or completed.returncode != 0:
        return {}
    try:
        payload = json.loads(completed.stdout)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
        return {}
    return payload[0]


def _docker_names() -> tuple[str, ...]:
    completed = _run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    if completed is None or completed.returncode != 0:
        return ()
    return tuple(line.strip() for line in completed.stdout.splitlines() if line.strip())


def _env_values(inspect: dict, key: str) -> list[str]:
    config = inspect.get("Config") if isinstance(inspect.get("Config"), dict) else {}
    raw = config.get("Env") if isinstance(config.get("Env"), list) else []
    prefix = key + "="
    return [
        str(item)[len(prefix):]
        for item in raw
        if isinstance(item, str) and item.startswith(prefix)
    ]


def _container_running(inspect: dict) -> bool:
    state = inspect.get("State") if isinstance(inspect.get("State"), dict) else {}
    return state.get("Running") is True


def _container_healthy(inspect: dict) -> bool:
    state = inspect.get("State") if isinstance(inspect.get("State"), dict) else {}
    health = state.get("Health") if isinstance(state.get("Health"), dict) else {}
    return str(health.get("Status") or "").casefold() == "healthy"


def _openbao_health() -> dict:
    request = urllib.request.Request("http://127.0.0.1:8200/v1/sys/health")
    try:
        response = urllib.request.urlopen(request, timeout=2)
        body = response.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except OSError:
            return {}
    except (OSError, urllib.error.URLError):
        return {}
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _root_writable_from_mounts(path: str) -> int | None:
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return None
    for line in lines:
        parts = line.split()
        if len(parts) >= 4 and parts[1] == "/":
            options = set(parts[3].split(","))
            return 1 if "rw" in options and "ro" not in options else 0
    return None


def _root_writable() -> int:
    for path in ("/proc/1/mounts", "/proc/mounts"):
        value = _root_writable_from_mounts(path)
        if value is not None:
            return value
    return -1


def _cached_count(name: str, ttl: float, loader) -> int:
    now = time.monotonic()
    cached = _CACHE.get(name)
    if cached is not None and now - cached[0] < ttl:
        return cached[1]
    value = int(loader())
    _CACHE[name] = (now, value)
    return value


def _kernel_error_count_uncached() -> int:
    completed = _run(["journalctl", "-k", "-b", "--no-pager", "-o", "cat"], timeout=5)
    if completed is None or completed.returncode != 0:
        return -1
    patterns = (
        "ext4-fs error",
        "general protection fault",
        "list_del corruption",
        "i/o error",
        "media error",
        "kernel bug",
        "oops:",
    )
    return sum(
        1
        for line in completed.stdout.splitlines()
        if any(pattern in line.casefold() for pattern in patterns)
    )


def _kernel_error_count() -> int:
    return _cached_count("kernel-errors", 60.0, _kernel_error_count_uncached)


def _failed_systemd_units_uncached() -> int:
    completed = _run(["systemctl", "--failed", "--no-legend", "--plain"], timeout=5)
    if completed is None or completed.returncode != 0:
        return -1
    return sum(1 for line in completed.stdout.splitlines() if line.strip())


def _failed_systemd_units() -> int:
    return _cached_count("failed-units", 60.0, _failed_systemd_units_uncached)


def _production_drift_report() -> dict:
    try:
        raw = open(PRODUCTION_DRIFT_REPORT_PATH, encoding="utf-8").read()
        payload = json.loads(raw)
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
        return {}
    if not isinstance(payload.get("problems"), list):
        return {}
    try:
        max_age = int(os.environ.get("JASON_PRODUCTION_DRIFT_MAX_AGE_SECONDS", "300"))
        if not 1 <= max_age <= 3600:
            return {}
        observed = datetime.fromisoformat(str(payload["observed_at"]).replace("Z", "+00:00"))
        if observed.tzinfo is None or observed.utcoffset() is None:
            return {}
        age = time.time() - observed.timestamp()
        if age < -30 or age > max_age:
            return {}
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return {}
    return payload


def _provider_canary_report() -> dict:
    try:
        raw = open(PROVIDER_CANARY_REPORT_PATH, encoding="utf-8").read()
        payload = json.loads(raw)
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    if payload.get("schema_version") != 1:
        return {}
    if not isinstance(payload.get("results"), list):
        return {}
    return payload


def _mcp_contract(mcp: dict) -> tuple[dict[str, int], dict[str, int], int, int]:
    config = mcp.get("Config") if isinstance(mcp.get("Config"), dict) else {}
    host_config = mcp.get("HostConfig") if isinstance(mcp.get("HostConfig"), dict) else {}

    env = {key: _env_values(mcp, key) for key in WATCHED_ENV_KEYS}
    duplicates = {key: max(0, len(values) - 1) for key, values in env.items()}

    image_ref = str(config.get("Image") or "")
    labels = config.get("Labels") if isinstance(config.get("Labels"), dict) else {}
    image_revision = str(
        labels.get("com.teamaot.jason.source_revision")
        or labels.get("org.opencontainers.image.revision")
        or ""
    ).strip()
    image_ok = (
        bool(EXPECTED_SOURCE_REVISION)
        and image_ref.startswith(EXPECTED_MCP_IMAGE_PREFIX)
        and image_revision == EXPECTED_SOURCE_REVISION
    )
    source_ok = (
        bool(EXPECTED_SOURCE_REVISION)
        and EXPECTED_SOURCE_REVISION in env["JASON_SOURCE_REVISION"]
        and image_revision == EXPECTED_SOURCE_REVISION
    )

    ports = host_config.get("PortBindings") if isinstance(host_config.get("PortBindings"), dict) else {}
    binding_rows = ports.get("8000/tcp") if isinstance(ports.get("8000/tcp"), list) else []
    port_ok = any(
        isinstance(row, dict)
        and str(row.get("HostIp") or "") == EXPECTED_MCP_HOST_IP
        and str(row.get("HostPort") or "") == EXPECTED_MCP_HOST_PORT
        for row in binding_rows
    )

    restart = host_config.get("RestartPolicy") if isinstance(host_config.get("RestartPolicy"), dict) else {}
    network_ok = str(host_config.get("NetworkMode") or "") == EXPECTED_MCP_NETWORK
    restart_ok = str(restart.get("Name") or "") == EXPECTED_MCP_RESTART_POLICY

    datto_profile_ok = (
        EXPECTED_DATTO_EXECUTION_PROFILE
        in env["JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE"]
    )
    datto_site_variable_profile_ok = (
        EXPECTED_DATTO_SITE_VARIABLE_PROFILE
        in env["JASON_DATTO_SITE_VARIABLE_MCP_PROFILE"]
    )

    expected_components = {
        str(item.get("uid")): item
        for item in json.loads(EXPECTED_DATTO_COMPONENTS_JSON)
        if isinstance(item, dict) and item.get("uid")
    }
    component_scope_ok = False
    for raw_scope in env["JASON_DATTO_COMPONENT_EXECUTION_COMPONENTS_JSON"]:
        try:
            parsed_scope = json.loads(raw_scope)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(parsed_scope, list):
            continue
        actual_components = {
            str(item.get("uid")): item
            for item in parsed_scope
            if isinstance(item, dict) and item.get("uid")
        }
        if all(
            uid in actual_components
            and actual_components[uid].get("name") == expected.get("name")
            and actual_components[uid].get("approval_mode") == expected.get("approval_mode")
            for uid, expected in expected_components.items()
        ):
            component_scope_ok = True
            break

    datto_scope_ok = (
        EXPECTED_DATTO_ALLOWLIST
        in env["JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME"]
        and component_scope_ok
        and EXPECTED_DATTO_DEVICE_UID
        in env["JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID"]
        and EXPECTED_DATTO_DEVICE_CLASS
        in env["JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS"]
    )

    checks = {
        "running": 1 if _container_running(mcp) else 0,
        "image": 1 if image_ok else 0,
        "source_revision": 1 if source_ok else 0,
        "provider_profile": 1 if EXPECTED_PROVIDER_PROFILE in env["JASON_PROVIDER_READ_ACTIVATION_PROFILE"] else 0,
        "autotask_requester_mode": 1 if EXPECTED_AUTOTASK_MODE in env["JASON_AUTOTASK_REQUESTER_AUTH_MODE"] else 0,
        "datto_execution_profile": 1 if datto_profile_ok else 0,
        "datto_execution_scope": 1 if datto_scope_ok else 0,
        "datto_site_variable_profile": 1 if datto_site_variable_profile_ok else 0,
        "network": 1 if network_ok else 0,
        "port_binding": 1 if port_ok else 0,
        "restart_policy": 1 if restart_ok else 0,
        "environment_unique": 1 if not any(duplicates.values()) else 0,
    }

    mounts = mcp.get("Mounts") if isinstance(mcp.get("Mounts"), list) else []
    destinations = {
        str(item.get("Destination") or "")
        for item in mounts
        if isinstance(item, dict)
        and item.get("Type") == "bind"
        and item.get("RW") is False
    }
    mounted = len(REQUIRED_SECRET_MOUNTS & destinations)
    mount_contract = 1 if REQUIRED_SECRET_MOUNTS.issubset(destinations) else 0
    return checks, duplicates, mounted, mount_contract


def render_metrics() -> str:
    runtime = _docker_inspect("jason-runtime")
    mcp = _docker_inspect("jason-mcp-pilot")
    openbao_container = _docker_inspect("openbao")
    openbao = _openbao_health()

    checks, duplicates, mounted, mount_contract = _mcp_contract(mcp)
    kernel_errors = _kernel_error_count()
    failed_units = _failed_systemd_units()
    root_writable = _root_writable()
    provider_canaries = _provider_canary_report()
    drift_report = _production_drift_report()
    drift_status = str(drift_report.get("status") or "unknown")
    drift_converged = 1 if drift_status == "pass" else 0
    drift_problem_count = len(drift_report.get("problems") or []) if drift_report else -1
    rollback_available = 1 if any(
        name.startswith("jason-mcp-pilot-rollback-")
        or name.startswith("jason-mcp-pilot-pre-v4-")
        for name in _docker_names()
    ) else 0
    datto_contract = 1 if (
        checks.get("running") == 1
        and checks.get("image") == 1
        and checks.get("datto_execution_profile") == 1
        and checks.get("datto_execution_scope") == 1
        and mount_contract == 1
    ) else 0

    site_variable_contract = 1 if (
        checks.get("running") == 1
        and checks.get("image") == 1
        and checks.get("source_revision") == 1
        and checks.get("datto_site_variable_profile") == 1
        and mount_contract == 1
    ) else 0

    lines = [
        "# HELP jason_production_component_health Secret-safe production component health.",
        "# TYPE jason_production_component_health gauge",
        f'jason_production_component_health{{component="jason_runtime"}} {1 if _container_running(runtime) and _container_healthy(runtime) else 0}',
        f'jason_production_component_health{{component="jason_mcp"}} {1 if _container_running(mcp) else 0}',
        f'jason_production_component_health{{component="openbao"}} {1 if _container_running(openbao_container) and openbao.get("initialized") is True and openbao.get("sealed") is False else 0}',
        "# HELP jason_openbao_initialized OpenBao initialization state from the unauthenticated health endpoint.",
        "# TYPE jason_openbao_initialized gauge",
        f'jason_openbao_initialized {1 if openbao.get("initialized") is True else 0}',
        "# HELP jason_openbao_unsealed OpenBao unsealed state from the unauthenticated health endpoint.",
        "# TYPE jason_openbao_unsealed gauge",
        f'jason_openbao_unsealed {1 if openbao.get("initialized") is True and openbao.get("sealed") is False else 0}',
        "# HELP jason_mcp_contract Production MCP deployment and bounded governed-action contract checks.",
        "# TYPE jason_mcp_contract gauge",
    ]

    for check, value in sorted(checks.items()):
        lines.append(f'jason_mcp_contract{{check="{_metric_escape(check)}"}} {value}')

    lines.extend([
        "# HELP jason_mcp_env_duplicate_count Extra Docker environment entries for watched production MCP keys.",
        "# TYPE jason_mcp_env_duplicate_count gauge",
    ])
    for key, value in sorted(duplicates.items()):
        lines.append(f'jason_mcp_env_duplicate_count{{key="{_metric_escape(key)}"}} {value}')

    lines.extend([
        "# HELP jason_mcp_required_secret_mounts_present Number of required read-only OpenBao credential bind destinations present on the MCP.",
        "# TYPE jason_mcp_required_secret_mounts_present gauge",
        f"jason_mcp_required_secret_mounts_present {mounted}",
        "# HELP jason_mcp_required_secret_mount_contract Whether all required read-only credential mount destinations are present.",
        "# TYPE jason_mcp_required_secret_mount_contract gauge",
        f"jason_mcp_required_secret_mount_contract {mount_contract}",
        "# HELP jason_datto_governed_execution_contract Secret-safe readiness of the exact bounded Datto governed-execution pilot configuration. This is not provider execution authority or a provider canary.",
        "# TYPE jason_datto_governed_execution_contract gauge",
        f"jason_datto_governed_execution_contract {datto_contract}",
        "# HELP jason_datto_site_variable_contract Secret-safe readiness of governed Datto RMM site-variable create/update using the existing Datto execution identity. This metric does not expose values and does not grant action authority.",
        "# TYPE jason_datto_site_variable_contract gauge",
        f"jason_datto_site_variable_contract {site_variable_contract}",
        "# HELP jason_host_kernel_error_count Current-boot kernel corruption/storage error signature count; -1 means unavailable.",
        "# TYPE jason_host_kernel_error_count gauge",
        f"jason_host_kernel_error_count {kernel_errors}",
        "# HELP jason_host_failed_systemd_units Failed systemd unit count; -1 means unavailable.",
        "# TYPE jason_host_failed_systemd_units gauge",
        f"jason_host_failed_systemd_units {failed_units}",
        "# HELP jason_root_filesystem_writable Whether the host root filesystem is mounted read/write; -1 means unavailable.",
        "# TYPE jason_root_filesystem_writable gauge",
        f"jason_root_filesystem_writable {root_writable}",
        "# HELP jason_mcp_rollback_available Whether a preserved MCP rollback container is present.",
        "# TYPE jason_mcp_rollback_available gauge",
        f"jason_mcp_rollback_available {rollback_available}",
        "# HELP jason_production_desired_state_converged Whether the latest production drift watchdog evidence reports full desired-state convergence.",
        "# TYPE jason_production_desired_state_converged gauge",
        f"jason_production_desired_state_converged {drift_converged}",
        "# HELP jason_production_drift_problem_count Number of desired-state drift problems in the latest watchdog evidence; -1 means unavailable.",
        "# TYPE jason_production_drift_problem_count gauge",
        f"jason_production_drift_problem_count {drift_problem_count}",
        "# HELP jason_production_expected_info Expected production MCP release metadata. No credentials or provider records are exposed.",
        "# TYPE jason_production_expected_info gauge",
        (
            'jason_production_expected_info{image="'
            + _metric_escape(EXPECTED_MCP_IMAGE_PREFIX + "<revision-bound>")
            + '",source_revision="'
            + _metric_escape(EXPECTED_SOURCE_REVISION)
            + '",provider_profile="'
            + _metric_escape(EXPECTED_PROVIDER_PROFILE)
            + '"} 1'
        ),
        "# HELP jason_production_health_exporter_build_info Production health exporter metadata.",
        "# TYPE jason_production_health_exporter_build_info gauge",
        'jason_production_health_exporter_build_info{version="5"} 1',
    ])

    generated_at = provider_canaries.get("generated_at_epoch")
    try:
        generated_at_value = float(generated_at)
    except (TypeError, ValueError):
        generated_at_value = 0.0
    lines.extend(
        [
            "# HELP jason_provider_canary_report_timestamp_seconds Unix timestamp of the last governed provider-canary report; zero means unavailable.",
            "# TYPE jason_provider_canary_report_timestamp_seconds gauge",
            f"jason_provider_canary_report_timestamp_seconds {generated_at_value:.6f}",
            "# HELP jason_provider_canary_health End-to-end governed provider-read canary health using synthetic empty-result selectors.",
            "# TYPE jason_provider_canary_health gauge",
            "# HELP jason_provider_canary_latency_seconds End-to-end governed provider-read canary latency.",
            "# TYPE jason_provider_canary_latency_seconds gauge",
            "# HELP jason_provider_canary_error Safe bounded error-class metadata for the latest governed provider canary.",
            "# TYPE jason_provider_canary_error gauge",
        ]
    )
    by_provider = {}
    for item in provider_canaries.get("results", []):
        if not isinstance(item, dict):
            continue
        provider = str(item.get("provider") or "")
        capability = str(item.get("capability") or "")
        if PROVIDER_CANARY_CAPABILITIES.get(provider) != capability:
            continue
        by_provider[provider] = item

    for provider, capability in sorted(PROVIDER_CANARY_CAPABILITIES.items()):
        item = by_provider.get(provider)
        healthy = 1 if item and item.get("healthy") is True else 0
        try:
            latency = float(item.get("latency_seconds")) if item else 0.0
        except (TypeError, ValueError):
            latency = 0.0
        error_class = str(item.get("error_class") or "runner_error") if item else "runner_error"
        if error_class not in PROVIDER_CANARY_ERROR_CLASSES:
            error_class = "runner_error"
        labels = (
            f'provider="{_metric_escape(provider)}",'
            f'capability="{_metric_escape(capability)}"'
        )
        lines.append(f"jason_provider_canary_health{{{labels}}} {healthy}")
        lines.append(f"jason_provider_canary_latency_seconds{{{labels}}} {max(0.0, latency):.6f}")
        lines.append(
            f'jason_provider_canary_error{{{labels},error_class="{_metric_escape(error_class)}"}} 1'
        )

    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path not in ("/", "/metrics"):
            self.send_response(404)
            self.end_headers()
            return
        payload = render_metrics().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


if __name__ == "__main__":
    server = HTTPServer((HOST, PORT), Handler)
    print(f"Jason production health exporter listening on {HOST}:{PORT}", flush=True)
    while True:
        server.handle_request()
        time.sleep(0)
