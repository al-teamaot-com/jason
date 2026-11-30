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
from pathlib import Path
import stat
import subprocess
import sys
from typing import Mapping


PRODUCTION_MARKERS = (
    "/opt/jason/current",
    "/var/lib/jason/openclaw",
    "/etc/jason-owner-release",
)


class IsolationError(RuntimeError):
    pass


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
        raise IsolationError("development Docker endpoint is not the pinned rootless user socket")
    path = Path(expected.removeprefix("unix://"))
    try:
        metadata = path.lstat() if socket_stat is None else socket_stat(path)
        resolved = path.resolve(strict=True) if socket_resolve is None else socket_resolve(path)
    except (OSError, ValueError) as exc:
        raise IsolationError("pinned rootless Docker socket is unavailable") from exc
    if (not stat.S_ISSOCK(metadata.st_mode) or metadata.st_uid != uid
            or resolved != path):
        raise IsolationError("rootless Docker socket owner, type, or path is untrusted")
    # Refuse host Docker even when a caller supplies an alias or custom context.
    for alias in (Path("/run/docker.sock"), Path("/var/run/docker.sock")):
        try:
            if resolved.samefile(alias):
                raise IsolationError("production Docker daemon is forbidden in development")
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
        raise IsolationError("isolated Docker daemon is unreachable")
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        raise IsolationError("Docker backend attestation is malformed")
    try:
        security = json.loads(lines[0])
    except (TypeError, ValueError) as exc:
        raise IsolationError("Docker security options are invalid") from exc
    root = lines[1].strip()
    if marked:
        if not isinstance(security, list) or "name=rootless" not in security:
            raise IsolationError("non-rootless Docker backend is forbidden on Jason")
        home = Path(pwd.getpwuid(user).pw_dir)
        if root == "/var/lib/docker" or not root.startswith(str(home) + "/"):
            raise IsolationError("Docker backend uses an untrusted data root")
    return {
        "mode": "local_rootless" if marked else "github_disposable",
        "isolation": "verified",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    try:
        result = verify_backend()
    except (IsolationError, subprocess.TimeoutExpired, OSError) as exc:
        print("DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=" + type(exc).__name__, file=sys.stderr)
        return 3
    print("DEVELOPMENT_DOCKER_ISOLATION=PASS mode=" + result["mode"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
