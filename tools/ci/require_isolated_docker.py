#!/usr/bin/env python3
"""Require a truly nonproduction Docker backend before engineering test execution.

Read-only validation. No Docker container, daemon, policy, or provider mutation.
GitHub-hosted disposable runners are admitted only without Jason host markers.
Jason-local tests require a user-owned rootless daemon socket and rootless
server attestation, not merely a renamed Docker context or socket symlink.
"""
from __future__ import annotations

import argparse
import json
import os
import pwd
import shutil
from pathlib import Path
import stat
import subprocess
import sys
from typing import Mapping


PRODUCTION_DOCKER_SOCKETS = (Path("/run/docker.sock"), Path("/var/run/docker.sock"))

PRODUCTION_MARKERS = (
    "/opt/jason/current",
    "/var/lib/jason/openclaw",
    "/etc/jason-owner-release",
)


class IsolationError(RuntimeError):
    """Stable failure code without weakening the existing denial contract."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# Diagnostics are advisory. A missing tool is never grounds to use the
# privileged production Docker daemon or to install software automatically.
NEXT_ACTION = {
    "invalid_endpoint": "review_engineering_docker_environment",
    "rootless_socket_missing": "review_rootless_user_backend_setup",
    "rootless_socket_unavailable": "investigate_rootless_socket_access",
    "rootless_socket_untrusted": "investigate_socket_identity",
    "production_daemon_alias": "stop_untrusted_docker_endpoint",
    "production_socket_accessible": "isolate_engineering_service_identity_from_production_docker",
    "production_socket_probe_denied": "review_production_socket_custody",
    "rootless_daemon_unreachable": "investigate_user_docker_service",
    "backend_attestation_malformed": "investigate_backend_attestation",
    "rootless_attestation_failed": "investigate_rootless_daemon_identity",
    "untrusted_data_root": "investigate_rootless_storage_boundary",
    "backend_probe_failed": "investigate_backend_probe",
}


def blocker_diagnostics(error: IsolationError, *, find=shutil.which) -> dict[str, str]:
    """Bounded machine-readable preflight denial, with no privileged probes."""
    code = error.code if error.code in NEXT_ACTION else "backend_probe_failed"
    missing = []
    if code == "rootless_socket_missing":
        if not find("docker"):
            missing.append("docker_cli")
        if not find("newuidmap") or not find("newgidmap"):
            missing.append("uidmap")
        # Do not infer unavailable networking from absent external binaries:
        # RootlessKit may include a compiled-in gvisor-tap-vsock fallback.
        # Only report dependencies we can actually establish as missing.
    return {"code": code, "next_action": NEXT_ACTION[code],
            "missing_components": ",".join(missing) or "none"}



def verify_independent_workstream_receipts(
    receipts: list[dict], *, expected_workstreams: frozenset[str],
) -> None:
    """Prove independent hosted execution without trusting cloned Docker IDs.

    Some hosted runner images carry an identical `docker info .ID` even on
    distinct machines. Distinct kernel-boot identities and real local Unix
    Docker sockets are the actual isolation evidence. Neither environment
    variables nor Docker IDs alone confer authority.
    """
    if (len(receipts) != len(expected_workstreams)
            or len(expected_workstreams) < 2
            or not all(isinstance(row, dict) for row in receipts)):
        raise ValueError("workstream receipt population mismatch")
    if {row.get("workstream") for row in receipts} != expected_workstreams:
        raise ValueError("workstream identities mismatch")
    if any(row.get("schema_version") != "2.0" for row in receipts):
        raise ValueError("unsupported workstream receipt schema")
    source = {row.get("github_sha") for row in receipts}
    runners = {row.get("runner_name") for row in receipts}
    boots = {row.get("runner_boot_id_sha256") for row in receipts}
    if (len(source) != 1 or not all(isinstance(x, str) and x for x in source)
            or len(runners) != len(receipts)
            or not all(isinstance(x, str) and x for x in runners)
            or len(boots) != len(receipts)
            or not all(isinstance(x, str) and len(x) == 64
                       and all(c in "0123456789abcdef" for c in x)
                       for x in boots)):
        raise ValueError("source or runner isolation could not be attested")
    for row in receipts:
        if (row.get("runner_os") != "Linux"
                or row.get("docker_endpoint") != "unix:///var/run/docker.sock"
                or row.get("local_docker_socket_verified") is not True
                or row.get("production_host_markers_absent") is not True
                or row.get("disposable_container_verified") is not True
                or not isinstance(row.get("docker_id"), str)
                or not row["docker_id"]):
            raise ValueError("hosted Docker local-boundary attestation failed")


def production_socket_accessible(*, socket_access=os.access) -> bool:
    """Read-only proof: refuse local acceptance when the user can access Root Docker.

    This is an acceptance gate, not a claim that environment variables alone
    sandbox arbitrary developer commands. No socket connection is made.
    """
    for alias in PRODUCTION_DOCKER_SOCKETS:
        try:
            metadata = alias.stat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise IsolationError("production_socket_probe_denied",
                                 "production socket custody could not be verified") from exc
        # Linux AF_UNIX connect requires write permission; read is optional.
        if stat.S_ISSOCK(metadata.st_mode) and socket_access(alias, os.W_OK):
            return True
    return False


def safe_endpoint(
    environment: Mapping[str, str], *, uid: int, markers_present: bool,
    socket_stat=None, socket_resolve=None,
) -> str:
    """Evaluate the endpoint before contacting any Docker daemon."""
    endpoint = environment.get("DOCKER_HOST", "")
    if (not markers_present and environment.get("GITHUB_ACTIONS") == "true"
            and environment.get("GITHUB_WORKSPACE")
            and environment.get("RUNNER_OS") == "Linux"
            and not environment.get("DOCKER_CONTEXT")):
        # Only the separately disposable GitHub-runner mode permits the
        # runner's normal Docker daemon. Production markers always veto it.
        return endpoint or "unix:///var/run/docker.sock"
    expected = f"unix:///run/user/{uid}/docker.sock"
    if uid <= 0 or endpoint != expected or environment.get("DOCKER_CONTEXT"):
        raise IsolationError("invalid_endpoint", "development Docker endpoint is not the pinned rootless user socket")
    path = Path(expected.removeprefix("unix://"))
    try:
        metadata = path.lstat() if socket_stat is None else socket_stat(path)
        resolved = path.resolve(strict=True) if socket_resolve is None else socket_resolve(path)
    except FileNotFoundError as exc:
        raise IsolationError("rootless_socket_missing", "pinned rootless Docker socket is absent") from exc
    except (OSError, ValueError) as exc:
        raise IsolationError("rootless_socket_unavailable", "pinned rootless Docker socket is unavailable") from exc
    if (not stat.S_ISSOCK(metadata.st_mode) or metadata.st_uid != uid
            or resolved != path):
        raise IsolationError("rootless_socket_untrusted", "rootless Docker socket owner, type, or path is untrusted")
    # Refuse host Docker even when a caller supplies an alias or custom context.
    for alias in PRODUCTION_DOCKER_SOCKETS:
        try:
            if resolved.samefile(alias):
                raise IsolationError("production_daemon_alias", "production Docker daemon is forbidden in development")
        except FileNotFoundError:
            pass
    return expected


def verify_backend(
    environment: Mapping[str, str] | None = None,
    *, uid: int | None = None,
    marker_test=None,
    runner=subprocess.run,
) -> dict[str, str]:
    env = dict(os.environ if environment is None else environment)
    user = os.getuid() if uid is None else uid
    marked = (
        any(Path(path).exists() for path in PRODUCTION_MARKERS)
        if marker_test is None else bool(marker_test)
    )
    endpoint = safe_endpoint(env, uid=user, markers_present=marked)
    if marked and production_socket_accessible():
        raise IsolationError("production_socket_accessible",
                             "development user can access the production Docker socket")
    docker_env = dict(env)
    docker_env.pop("DOCKER_CONTEXT", None)
    docker_env["DOCKER_HOST"] = endpoint
    # This command is read-only and does not start containers.
    result = runner(
        ["docker", "--host", endpoint, "info",
         "--format", "{{json .SecurityOptions}}\n{{.DockerRootDir}}"],
        env=docker_env, text=True, capture_output=True, timeout=12, check=False,
    )
    if result.returncode != 0:
        raise IsolationError("rootless_daemon_unreachable", "isolated Docker daemon is unreachable")
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        raise IsolationError("backend_attestation_malformed", "Docker backend attestation is malformed")
    try:
        security = json.loads(lines[0])
    except (TypeError, ValueError) as exc:
        raise IsolationError("backend_attestation_malformed", "Docker security options are invalid") from exc
    root = lines[1].strip()
    if marked:
        if not isinstance(security, list) or "name=rootless" not in security:
            raise IsolationError("rootless_attestation_failed", "non-rootless Docker backend is forbidden on Jason")
        home = Path(pwd.getpwuid(user).pw_dir)
        if root == "/var/lib/docker" or not root.startswith(str(home) + "/"):
            raise IsolationError("untrusted_data_root", "Docker backend uses an untrusted data root")
    return {
        "mode": "local_rootless" if marked else "github_disposable",
        "isolation": "verified",
    }



def inspect_local_prerequisites(
    environment: Mapping[str, str] | None = None, *, uid: int | None = None,
    socket_stat=None, socket_resolve=None,
    production_access_check=None, binary_lookup=None,
) -> dict[str, object]:
    """Read-only aggregate blockers for a local engineering execution identity.

    A successful inspection is *never* Docker or production attestation. It
    does not connect to either daemon, discover secrets, install dependencies,
    or change systemd/Root permissions. Checks are independent, so an absent
    rootless socket cannot conceal access to the production Docker socket.
    """
    env = dict(os.environ if environment is None else environment)
    user = os.getuid() if uid is None else uid
    lookup = shutil.which if binary_lookup is None else binary_lookup
    access = production_socket_accessible if production_access_check is None else production_access_check
    issues: list[dict[str, str]] = []
    missing = []
    for name, programs in (
        ("docker_cli", ("docker",)),
        ("uidmap", ("newuidmap", "newgidmap")),
    ):
        if not all(lookup(program) for program in programs):
            missing.append(name)
    try:
        safe_endpoint(env, uid=user, markers_present=True,
                      socket_stat=socket_stat, socket_resolve=socket_resolve)
    except IsolationError as exc:
        d = blocker_diagnostics(exc, find=lookup)
        issues.append({"code": d["code"], "next_action": d["next_action"]})
    except (OSError, ValueError):
        issues.append({"code": "rootless_socket_unavailable",
                       "next_action": NEXT_ACTION["rootless_socket_unavailable"]})
    try:
        if access():
            issues.append({"code": "production_socket_accessible",
                           "next_action": NEXT_ACTION["production_socket_accessible"]})
    except (IsolationError, OSError):
        issues.append({"code": "production_socket_probe_denied",
                       "next_action": NEXT_ACTION["production_socket_probe_denied"]})
    # Do not return PASS. The local daemon's actual rootless security mode,
    # Docker data root and execution sandbox still require separate attestation.
    return {
        "schema_version": "1.0",
        "mode": "local_rootless_prerequisites_only",
        "status": "blocked" if issues or missing else "attestation_required",
        "backend_verified": False,
        "effective_uid": user,
        "expected_endpoint": (f"unix:///run/user/{user}/docker.sock"
                              if isinstance(user, int) and user > 0 else "untrusted"),
        "blockers": issues,
        "missing_components": missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--inspect-local", action="store_true")
    args = parser.parse_args()
    if args.inspect_local:
        report = inspect_local_prerequisites()
        print("DEVELOPMENT_DOCKER_READINESS "
              + json.dumps(report, sort_keys=True, separators=(",", ":")))
        # A diagnostic report is not a production admission or Docker PASS.
        # Keep every unverified outcome nonzero so shell/agent callers cannot
        # accidentally treat successful data collection as authorization.
        return 3 if report["status"] == "blocked" else 4
    try:
        result = verify_backend()
    except (IsolationError, subprocess.TimeoutExpired, OSError) as exc:
        denial = exc if isinstance(exc, IsolationError) else IsolationError(
            "backend_probe_failed", "Docker backend probe could not finish")
        detail = blocker_diagnostics(denial)
        # Retain the established reason field for existing CI consumers;
        # append stable non-sensitive diagnostics rather than raw exceptions.
        print("DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=IsolationError "
              + "code=" + detail["code"]
              + " next_action=" + detail["next_action"]
              + " missing_components=" + detail["missing_components"],
              file=sys.stderr)
        return 3
    print("DEVELOPMENT_DOCKER_ISOLATION=PASS mode=" + result["mode"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
