#!/usr/bin/env python3
"""Fail-closed replacement of a live Docker container while preserving its runtime shape."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, NamedTuple
from pathlib import Path, PurePosixPath
from hashlib import sha256

if __package__:
    from .pmv4_mcp_projection import (
        EXACT_MOUNTS, add_projection_mounts, should_omit_existing,
    )
else:
    from pmv4_mcp_projection import (
        EXACT_MOUNTS, add_projection_mounts, should_omit_existing,
    )


# Exact no-paid-AI policy projection (pure metadata; no authority or I/O).
TARGETS = frozenset(("jason-runtime", "jason-mcp-pilot", "jason-pmv4-ticket-core"))
FLAGS = ("JASON_HOSTED_CONVERSATION_ENABLED", "JASON_HOSTED_SEMANTICS_ENABLED")
# Legacy diagnostic checks the conversation model BEFORE credential resolution.
# Blank both selectors in the same-image containment and every later rollback.
PAID_MODEL_SELECTORS = ("JASON_OPENAI_CONVERSATION_MODEL", "JASON_OPENAI_SEMANTIC_MODEL")
CREDENTIAL_MOUNTS = frozenset((
    "/run/jason-secrets/openbao/openai/role_id",
    "/run/jason-secrets/openbao/openai/secret_id",
))
ROLE_PATHS = {
    "JASON_OPENAI_OPENBAO_ROLE_ID_PATH": "/run/jason-secrets/openbao/openai/role_id",
    "JASON_OPENAI_OPENBAO_SECRET_ID_PATH": "/run/jason-secrets/openbao/openai/secret_id",
}
RAW_CREDENTIALS = frozenset(("OPENAI_API_KEY", "JASON_OPENAI_API_KEY",
                             "OPENAI_API_TOKEN", "JASON_OPENAI_API_TOKEN"))


class NoPaidAIDenied(PermissionError):
    pass


def _need(value: bool, reason: str) -> None:
    if not value:
        raise NoPaidAIDenied("NO_PAID_AI_" + reason)


def _canon(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _hash(value: Any) -> str:
    return sha256(_canon(value)).hexdigest()


def environment(container: Mapping[str, Any]) -> dict[str, str]:
    config = container.get("Config")
    _need(isinstance(config, Mapping) and isinstance(config.get("Env"), list),
          "CONTAINER_CONFIG_INVALID")
    env = {}
    for item in config["Env"]:
        _need(isinstance(item, str) and "=" in item, "ENV_INVALID")
        key, value = item.split("=", 1)
        _need(bool(key) and key not in env, "ENV_DUPLICATE_OR_INVALID")
        env[key] = value
    return env


def project_environment(env: Mapping[str, str]) -> dict[str, str]:
    _need(not any(env.get(k) for k in RAW_CREDENTIALS), "RAW_CREDENTIAL_PRESENT")
    result = dict(env)
    for key in FLAGS:
        result[key] = "false"
    for key in PAID_MODEL_SELECTORS:
        result[key] = ""
    # Do not inherit an alternate credential path from old configuration.
    # The fixed paths are deliberately absent from the successor mounts.
    result.update(ROLE_PATHS)
    return result


def _intersects_paid_path(destination: str) -> bool:
    _need(isinstance(destination, str) and destination.startswith("/")
          and str(PurePosixPath(destination)) == destination
          and ".." not in PurePosixPath(destination).parts, "MOUNT_DESTINATION_INVALID")
    d = PurePosixPath(destination)
    return any(d == PurePosixPath(p) or d in PurePosixPath(p).parents
               or PurePosixPath(p) in d.parents for p in CREDENTIAL_MOUNTS)


def project_mounts(mounts: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    _need(isinstance(mounts, list), "MOUNTS_INVALID")
    result = []
    seen = set()
    for row in mounts:
        _need(isinstance(row, Mapping), "MOUNT_INVALID")
        dest = row.get("Destination")
        _need(isinstance(dest, str) and dest not in seen, "MOUNT_DUPLICATE_OR_INVALID")
        seen.add(dest)
        if _intersects_paid_path(dest):
            _need(dest in CREDENTIAL_MOUNTS and row.get("Type") == "bind"
                  and row.get("RW") is False, "PAID_CREDENTIAL_MOUNT_SCOPE_INVALID")
            continue
        result.append(dict(row))
    return result


def project_host_config(host: Mapping[str, Any], effective_mounts: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Project both Docker's configured and effective mount inventories.

    A host config containing the old credential mount must never be mistaken
    for a safe rollback spec. Current native services use structured Mounts;
    ambiguous legacy Binds and VolumesFrom are denied, not reinterpreted.
    """
    from copy import deepcopy
    _need(isinstance(host, Mapping), "HOST_CONFIG_INVALID")
    _need(not host.get("Binds") and not host.get("VolumesFrom"), "LEGACY_MOUNT_SHAPE_DENIED")
    result = deepcopy(dict(host))
    configured = host.get("Mounts")
    _need(isinstance(configured, list), "CONFIGURED_MOUNTS_REQUIRED")
    effective_paid = {x["Destination"] for x in effective_mounts
                      if _intersects_paid_path(x["Destination"])}
    removed = set()
    remaining = []
    seen = set()
    for mount in configured:
        _need(isinstance(mount, Mapping), "CONFIGURED_MOUNT_INVALID")
        target = mount.get("Target")
        _need(isinstance(target, str) and target not in seen, "CONFIGURED_MOUNT_DUPLICATE")
        seen.add(target)
        if _intersects_paid_path(target):
            _need(target in CREDENTIAL_MOUNTS and mount.get("Type") == "bind"
                  and mount.get("ReadOnly") is True, "CONFIGURED_PAID_MOUNT_INVALID")
            removed.add(target)
        else:
            remaining.append(deepcopy(dict(mount)))
    _need(removed == effective_paid, "CONFIGURED_EFFECTIVE_PAID_MOUNT_MISMATCH")
    result["Mounts"] = remaining
    return result


def validate_no_paid_container(container: Mapping[str, Any]) -> None:
    env = environment(container)
    _need(all(env.get(k) == "false" for k in FLAGS), "HOSTED_FLAGS_ENABLED_OR_MISSING")
    _need(all(env.get(k) == "" for k in PAID_MODEL_SELECTORS), "PAID_MODEL_SELECTOR_NOT_EMPTY")
    _need(all(env.get(k, v) == v for k, v in ROLE_PATHS.items()), "ALTERNATE_CREDENTIAL_PATH")
    _need(not any(env.get(k) for k in RAW_CREDENTIALS), "RAW_CREDENTIAL_PRESENT")
    mounts = container.get("Mounts")
    projected = project_mounts(mounts)
    _need(len(projected) == len(mounts), "PAID_CREDENTIAL_MOUNT_PRESENT")
    _need(project_host_config(container.get("HostConfig"), mounts) == container["HostConfig"],
          "CONFIGURED_PAID_MOUNT_PRESENT")


def project_container(container: Mapping[str, Any]) -> dict[str, Any]:
    """Exact metadata projection, preserving all unrelated inspected fields."""
    from copy import deepcopy
    _need(container.get("Name", "").removeprefix("/") in TARGETS, "TARGET_DENIED")
    result = deepcopy(dict(container))
    result["Config"]["Env"] = [k + "=" + v for k, v in
                               project_environment(environment(container)).items()]
    result["Mounts"] = project_mounts(container.get("Mounts"))
    result["HostConfig"] = project_host_config(container.get("HostConfig"), container["Mounts"])
    validate_no_paid_container(result)
    return result


def release_evidence(container: Mapping[str, Any]) -> dict[str, Any]:
    """No raw environment values, mount sources, or credentials in evidence."""
    projected = project_container(container)
    env = environment(container)
    after = environment(projected)
    removed = sorted(set(x["Destination"] for x in container["Mounts"])
                     - set(x["Destination"] for x in projected["Mounts"]))
    _need(set(removed).issubset(CREDENTIAL_MOUNTS), "REMOVAL_SCOPE_EXPANDED")
    changed_keys = sorted(k for k in set(env) | set(after) if env.get(k) != after.get(k))
    _need(set(changed_keys).issubset(set(FLAGS) | set(ROLE_PATHS) | set(PAID_MODEL_SELECTORS)), "ENV_SCOPE_EXPANDED")
    return {
        "component": container["Name"].removeprefix("/"),
        "container_id": container["Id"],
        "image_id": container["Image"],
        "source_revision": env.get("JASON_SOURCE_REVISION"),
        "started_at": container.get("State", {}).get("StartedAt"),
        "changed_environment_keys": changed_keys,
        "removed_credential_destinations": removed,
        "before_environment_sha256": _hash(env),
        "after_environment_sha256": _hash(after),
        "before_mounts_sha256": _hash(sorted(container["Mounts"], key=lambda row: row["Destination"])),
        "after_mounts_sha256": _hash(sorted(projected["Mounts"], key=lambda row: row["Destination"])),
        "before_host_config_sha256": _hash(container["HostConfig"]),
        "after_host_config_sha256": _hash(projected["HostConfig"]),
        "unchanged_non_mount_host_config_sha256": _hash({
            k:v for k,v in container["HostConfig"].items() if k != "Mounts"}),
        "unrelated_host_config_preserved": all(
            v == projected["HostConfig"].get(k)
            for k,v in container["HostConfig"].items() if k != "Mounts"),
        "unchanged_command_sha256": _hash(container["Config"].get("Cmd")),
        "candidate_no_paid_flags": {k: after[k] for k in FLAGS},
        "rollback_requires_same_no_paid_projection": True,
        "production_mutations": False,
    }


def _run(args: list[str], *, env: dict[str, str] | None = None, quiet: bool = False) -> None:
    kwargs: dict[str, Any] = {"check": True, "text": True}
    if env is not None:
        kwargs["env"] = env
    if quiet:
        kwargs["stdout"] = subprocess.DEVNULL
    subprocess.run(args, **kwargs)


def _output(args: list[str]) -> str:
    return subprocess.check_output(args, text=True).strip()


def _inspect(name: str) -> dict[str, Any]:
    return json.loads(_output(["docker", "inspect", name]))[0]


def _image_id(image: str) -> str:
    return _output(["docker", "image", "inspect", image, "--format", "{{.Id}}"])


def _optional_image_id(image: str) -> str | None:
    completed = subprocess.run(
        ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    value = completed.stdout.strip()
    return value or None


def _snapshot_image_aliases(tags: list[str]) -> dict[str, str | None]:
    return {tag: _optional_image_id(tag) for tag in tags}


def _promote_image_aliases(
    *,
    candidate_id: str,
    previous_live_image_id: str,
    promote_tags: list[str],
    rollback_tag: str | None,
) -> None:
    if rollback_tag and previous_live_image_id != candidate_id:
        _run(["docker", "tag", previous_live_image_id, rollback_tag], quiet=True)
    for tag in promote_tags:
        _run(["docker", "tag", candidate_id, tag], quiet=True)

    for tag in promote_tags:
        if _image_id(tag) != candidate_id:
            raise RuntimeError(f"promoted image alias mismatch: {tag}")
    if rollback_tag and previous_live_image_id != candidate_id:
        if _image_id(rollback_tag) != previous_live_image_id:
            raise RuntimeError(f"rollback image alias mismatch: {rollback_tag}")


def _restore_image_aliases(snapshot: dict[str, str | None]) -> None:
    for tag, image_id in snapshot.items():
        if image_id:
            subprocess.run(
                ["docker", "tag", image_id, tag],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            subprocess.run(
                ["docker", "image", "rm", tag],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def _container_exists(name: str) -> bool:
    return subprocess.run(
        ["docker", "inspect", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode == 0


_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _parse_env_assignment(value: str) -> tuple[str, str]:
    key, separator, assigned = value.partition("=")
    if not separator or not _ENV_NAME.fullmatch(key):
        raise ValueError("set-env must use NAME=VALUE with an uppercase environment name")
    if key == "JASON_SOURCE_REVISION":
        raise ValueError("JASON_SOURCE_REVISION is controlled by --source-revision")
    return key, assigned


def _docker_bind_source_exists(*, source: str, image: str) -> bool:
    completed = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--user",
            "0:0",
            "--entrypoint",
            "python",
            "--mount",
            f"type=bind,src={source},dst=/jason-bind-probe,readonly",
            image,
            "-c",
            "import os,sys; sys.exit(0 if os.path.exists('/jason-bind-probe') else 1)",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    return completed.returncode == 0


def _parse_readonly_bind(
    value: str,
    *,
    probe_image: str | None = None,
) -> tuple[str, str]:
    source, separator, destination = value.partition(":")
    if not separator or not os.path.isabs(source) or not os.path.isabs(destination):
        raise ValueError("add-readonly-bind must use absolute SOURCE:DESTINATION paths")
    if not os.path.exists(source):
        if probe_image is None or not _docker_bind_source_exists(
            source=source,
            image=probe_image,
        ):
            raise ValueError(f"read-only bind source does not exist: {source}")
    return source, destination


# Existing AOT statement-maintenance audit state, reused by the read-only
# Lori discovery profile. No new database, writer, service or arbitrary mounts.
FINANCIAL_AUDIT_DIR = Path("/var/lib/jason/financial-statements")
FINANCIAL_AUDIT_DB = FINANCIAL_AUDIT_DIR / "maintenance.sqlite3"
FINANCIAL_AUDIT_POLICY = "/app/config/financial-document-discovery-v1.json"
FINANCIAL_AUDIT_UID = 1000
FINANCIAL_AUDIT_GID = 1000


def _verify_financial_audit_state() -> None:
    directory, database = FINANCIAL_AUDIT_DIR, FINANCIAL_AUDIT_DB
    if (not directory.is_dir() or directory.is_symlink()
            or not database.is_file() or database.is_symlink()
            or directory.stat().st_uid != FINANCIAL_AUDIT_UID
            or directory.stat().st_gid != FINANCIAL_AUDIT_GID
            or stat.S_IMODE(directory.stat().st_mode) != 0o700
            or database.stat().st_uid != FINANCIAL_AUDIT_UID
            or database.stat().st_gid != FINANCIAL_AUDIT_GID
            or stat.S_IMODE(database.stat().st_mode) != 0o600
            or database.stat().st_nlink != 1):
        raise ValueError("FINANCIAL_AUDIT_EXISTING_STATE_CUSTODY_REQUIRED")
    try:
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND "
                "name IN ('financial_statement_events','financial_statement_runs')")}
            valid = db.execute("PRAGMA quick_check").fetchone() == ("ok",)
            columns = {
                table: {row[1] for row in db.execute("PRAGMA table_info(" + table + ")")}
                for table in ("financial_statement_events", "financial_statement_runs")
            }
    except (sqlite3.DatabaseError, OSError) as exc:
        raise ValueError("FINANCIAL_AUDIT_EXISTING_STATE_INVALID") from exc
    expected = {
        "financial_statement_events": {
            "event_id", "recorded_at", "run_date", "event_type",
            "metadata_json", "previous_sha256", "event_sha256",
        },
        "financial_statement_runs": {
            "run_date", "started_at", "completed_at", "summary_json",
        },
    }
    if (tables != set(expected) or not valid
            or any(not fields <= columns[name] for name, fields in expected.items())):
        raise ValueError("FINANCIAL_AUDIT_EXISTING_SCHEMA_REQUIRED")


def _health(name: str, url: str, attempts: int, interval: float,
            runtime: str = "python") -> None:
    if runtime == "python":
        script = (
            "import urllib.request; "
            f"r=urllib.request.urlopen({url!r}, timeout=3); "
            "assert r.status == 200, r.status"
        )
        probe = ["python", "-c", script]
    elif runtime == "node":
        # The existing Teams gateway is a Node image with no Python binary.
        # Keep the same bounded HTTP-200 requirement, not a weaker liveness test.
        script = (
            f"fetch({json.dumps(url)}, {{signal: AbortSignal.timeout(3000)}})"
            ".then(r => { if (r.status !== 200) process.exit(1); })"
            ".catch(() => process.exit(1));"
        )
        probe = ["node", "-e", script]
    elif runtime == "docker":
        if url != "docker-health://configured":
            raise ValueError("configured Docker health requires the exact selector")
        for attempt in range(1, attempts + 1):
            state = _inspect(name).get("State") or {}
            if state.get("Running") is True and state.get("Health", {}).get("Status") == "healthy":
                return
            time.sleep(interval)
        raise RuntimeError("replacement did not pass its configured Docker healthcheck")
    else:
        raise ValueError("unsupported health runtime")
    for attempt in range(1, attempts + 1):
        completed = subprocess.run(
            ["docker", "exec", name, *probe],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        print(f"HEALTH_ATTEMPT={attempt} RESULT={'PASS' if completed.returncode == 0 else 'WAIT'}")
        if completed.returncode == 0:
            return
        time.sleep(interval)
    raise RuntimeError("replacement container did not pass health verification")


def _build_create_command(
    *,
    live: str,
    image: str,
    source_revision: str,
    harden: bool,
    set_env: tuple[str, ...] = (),
    additional_readonly_binds: tuple[str, ...] = (),
    financial_audit_state_bind: bool = False,
    omit_readonly_bind_destinations: tuple[str, ...] = (),
    pmv4_owner_projection: bool = False,
    omit_pmv4_owner_projection: bool = False,
    enforce_no_paid_ai: bool = False,
    preserve_exact_process: bool = False,
    release_scope_sha256: str | None = None,
):
    if pmv4_owner_projection and omit_pmv4_owner_projection:
        raise ValueError("PMV4_OWNER_PROJECTION_MODE_CONFLICT")
    if (pmv4_owner_projection or omit_pmv4_owner_projection) and live != "jason-mcp-pilot":
        raise ValueError("PMV4_OWNER_PROJECTION_TARGET_DENIED")
    src = _inspect(live)
    if enforce_no_paid_ai:
        # Exact same projection is required for both candidate and rollback.
        # Keep the original inspect record for authority/baseline validation.
        projected = project_container(src)
    else:
        projected = src
    config = projected["Config"]
    host = projected["HostConfig"]

    env_map = os.environ.copy()
    env_keys: list[str] = []
    for item in config.get("Env") or []:
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        if key == "JASON_SOURCE_REVISION":
            value = source_revision
        env_map[key] = value
        env_keys.append(key)

    if "JASON_SOURCE_REVISION" not in env_keys:
        env_map["JASON_SOURCE_REVISION"] = source_revision
        env_keys.append("JASON_SOURCE_REVISION")

    for assignment in set_env:
        key, value = _parse_env_assignment(assignment)
        if enforce_no_paid_ai:
            if ((key in FLAGS and value != "false")
                    or (key in PAID_MODEL_SELECTORS and value != "")
                    or (key in ROLE_PATHS and value != ROLE_PATHS[key])
                    or (key in RAW_CREDENTIALS and value)):
                raise NoPaidAIDenied("NO_PAID_AI_ENV_OVERRIDE_DENIED")
        env_map[key] = value
        if key not in env_keys:
            env_keys.append(key)

    args = ["docker", "create", "--name", live]
    if config.get("User"):
        args += ["--user", config["User"]]
    if config.get("WorkingDir"):
        args += ["--workdir", config["WorkingDir"]]
    restart = (host.get("RestartPolicy") or {}).get("Name")
    if restart:
        args += ["--restart", restart]
    if harden or host.get("ReadonlyRootfs"):
        args += ["--read-only"]
    if host.get("Privileged"):
        args += ["--privileged"]

    cap_drop = list(host.get("CapDrop") or [])
    if harden and "ALL" not in cap_drop:
        cap_drop.append("ALL")
    for capability in cap_drop:
        args += ["--cap-drop", capability]

    for capability in host.get("CapAdd") or []:
        args += ["--cap-add", capability]

    security_options = list(host.get("SecurityOpt") or [])
    if harden and "no-new-privileges:true" not in security_options:
        security_options.append("no-new-privileges:true")
    for option in security_options:
        args += ["--security-opt", option]

    tmpfs_entries = dict(host.get("Tmpfs") or {})
    if harden:
        tmpfs_entries["/tmp"] = "rw,nosuid,nodev,noexec,size=32m"
    for destination, options in tmpfs_entries.items():
        args += ["--tmpfs", f"{destination}:{options}"]
    for key in env_keys:
        args += ["--env", key]

    existing_mounts: dict[str, tuple[str, bool]] = {}
    for mount in projected.get("Mounts") or []:
        mount_type = mount.get("Type")
        if mount_type not in {"bind", "volume"}:
            raise RuntimeError(f"unsupported mount type for exact clone: {mount_type}")
        if mount_type == "volume":
            source = mount.get("Name")
            if not isinstance(source, str) or not source or "/" in source or "," in source:
                raise ValueError("invalid Docker volume name in container configuration")
        else:
            source = str(mount["Source"])
        destination = str(mount["Destination"])
        writable = bool(mount.get("RW", False))
        if omit_pmv4_owner_projection and should_omit_existing(source, destination, writable):
            if mount_type != "bind":
                raise ValueError("PMV4_OWNER_ROLLBACK_BIND_TYPE_INVALID")
            continue
        if (not pmv4_owner_projection and not omit_pmv4_owner_projection
                and destination in {row[1] for row in EXACT_MOUNTS}):
            raise ValueError("PMV4_OWNER_PROJECTION_MODE_REQUIRED")
        if destination in omit_readonly_bind_destinations:
            if writable or mount_type != "bind":
                raise ValueError("cannot omit writable or non-bind mount during rollback")
            continue
        existing_mounts[destination] = (source, writable)
        spec = f"type={mount_type},src={source},dst={destination}"
        if not writable:
            spec += ",readonly"
        args += ["--mount", spec]

    additional_destinations: set[str] = set()
    for raw_bind in additional_readonly_binds:
        source, destination = _parse_readonly_bind(
            raw_bind,
            probe_image=image,
        )
        if enforce_no_paid_ai and _intersects_paid_path(destination):
            raise NoPaidAIDenied("NO_PAID_AI_BIND_OVERRIDE_DENIED")
        if destination in additional_destinations:
            raise ValueError(f"duplicate additional bind destination: {destination}")
        additional_destinations.add(destination)
        existing = existing_mounts.get(destination)
        if existing is not None:
            existing_source, existing_writable = existing
            if existing_source == source and existing_writable is False:
                continue
            raise ValueError(
                f"additional bind conflicts with existing mount destination: {destination}"
            )
        args += [
            "--mount",
            f"type=bind,src={source},dst={destination},readonly",
        ]

    if financial_audit_state_bind:
        # This exact writable bind is restricted to the existing audited Lori
        # Runtime profile, never an arbitrary path, secret or other component.
        dest = str(FINANCIAL_AUDIT_DIR)
        if (live != "jason-runtime"
                or env_map.get("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH")
                    != FINANCIAL_AUDIT_POLICY
                or env_map.get("JASON_FINANCIAL_STATEMENT_STATE_DB")
                    != str(FINANCIAL_AUDIT_DB)
                or dest in additional_destinations):
            raise ValueError("FINANCIAL_AUDIT_EXACT_RUNTIME_PROFILE_REQUIRED")
        _verify_financial_audit_state()
        existing = existing_mounts.get(dest)
        if existing is not None and existing != (dest, True):
            raise ValueError("FINANCIAL_AUDIT_MOUNT_CONFLICT")
        if existing is None:
            args += ["--mount", f"type=bind,src={dest},dst={dest}"]

    if pmv4_owner_projection:
        if (not harden
                or "JASON_PMV4_OWNER_ISSUER_ENABLED=true" not in set_env
                or env_map.get("JASON_PMV4_OWNER_ISSUER_ENABLED") != "true"):
            raise ValueError("PMV4_OWNER_EXPLICIT_INSTALL_PROFILE_REQUIRED")
        add_projection_mounts(
            args, existing_mounts,
            # The established MCP verifier uses this same documented
            # AOT Entra application client ID as its default audience.
            expected_audience=env_map.get(
                "JASON_MCP_ENTRA_CLIENT_ID",
                "9b9996e9-5c34-48b7-948c-f44f89352f89",
            ),
        )
    if omit_pmv4_owner_projection and env_map.get("JASON_PMV4_OWNER_ISSUER_ENABLED") != "false":
        raise ValueError("PMV4_OWNER_ROLLBACK_MUST_DISABLE_ISSUER")
    if (not pmv4_owner_projection and not omit_pmv4_owner_projection
            and env_map.get("JASON_PMV4_OWNER_ISSUER_ENABLED") == "true"):
        raise ValueError("PMV4_OWNER_PROJECTION_REQUIRED_FOR_ENABLED_ISSUER")

    for container_port, bindings in (host.get("PortBindings") or {}).items():
        for binding in bindings or []:
            host_ip = binding.get("HostIp") or ""
            host_port = binding.get("HostPort") or ""
            prefix = f"{host_ip}:" if host_ip else ""
            args += ["--publish", f"{prefix}{host_port}:{container_port}"]

    primary_network = host.get("NetworkMode")
    if primary_network and primary_network not in {"default", "bridge"}:
        args += ["--network", primary_network]

    labels = dict(config.get("Labels") or {})
    if release_scope_sha256 is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", release_scope_sha256):
            raise ValueError("exact release scope digest required")
        labels["com.teamaot.jason.release-scope"] = release_scope_sha256
    labels["org.opencontainers.image.revision"] = source_revision
    labels["com.teamaot.jason.source_revision"] = source_revision
    labels["com.teamaot.jason.deployment-purpose"] = "production"
    for key, value in sorted(labels.items()):
        args += ["--label", f"{key}={value}"]

    health = config.get("Healthcheck") or {}
    test = health.get("Test") or []
    if test:
        if test[0] == "CMD-SHELL":
            args += ["--health-cmd", test[1]]
        elif test[0] == "CMD":
            args += ["--health-cmd", " ".join(test[1:])]
        if health.get("Interval"):
            args += ["--health-interval", f"{health['Interval']}ns"]
        if health.get("Timeout"):
            args += ["--health-timeout", f"{health['Timeout']}ns"]
        if health.get("StartPeriod"):
            args += ["--health-start-period", f"{health['StartPeriod']}ns"]
        if health.get("Retries") is not None:
            args += ["--health-retries", str(health["Retries"])]

    log_config = host.get("LogConfig") or {}
    if log_config.get("Type"):
        args += ["--log-driver", log_config["Type"]]
        for key, value in sorted((log_config.get("Config") or {}).items()):
            args += ["--log-opt", f"{key}={value}"]

    if preserve_exact_process:
        entrypoint = config.get("Entrypoint") or []
        command = config.get("Cmd") or []
        if (not isinstance(entrypoint, list) or len(entrypoint) > 1 or not isinstance(command, list)
                or not all(isinstance(value, str) and value for value in (*entrypoint, *command))
                or not (entrypoint or command)):
            raise ValueError("exact process vector required")
        # Docker supports one --entrypoint token. Reject multi-token metadata
        # so this opt-in path preserves both Config and the exec vector.
        args += ["--entrypoint", entrypoint[0] if entrypoint else ""]
        for key, option in (("Memory", "--memory"), ("PidsLimit", "--pids-limit")):
            value = host.get(key)
            if value:
                if type(value) is not int or value < -1:
                    raise ValueError("invalid process resource limit")
                args += [option, str(value)]
        if host.get("NanoCpus"):
            from decimal import Decimal
            value = host["NanoCpus"]
            if type(value) is not int or value <= 0:
                raise ValueError("invalid process CPU limit")
            args += ["--cpus", str(Decimal(value) / Decimal(1_000_000_000))]
        for key, option in (("PidMode", "--pid"), ("IpcMode", "--ipc")):
            if host.get(key):
                args += [option, host[key]]
    args.append(image)
    if preserve_exact_process:
        args += list(entrypoint[1:]) + list(command)
    secondary_networks = [
        network
        for network in sorted((src["NetworkSettings"].get("Networks") or {}))
        if network != primary_network
    ]
    return args, env_map, secondary_networks, src


class DeploymentLifecycle(NamedTuple):
    """Trusted Python host ports; deliberately unavailable as CLI arguments.

    A retained group transaction can own rollback/readiness when all writers
    must change together. It must verify their actual readiness after restoring
    admission; this helper reports only a started candidate in that mode.
    """
    before_original_stop: Callable[[], None]
    after_candidate_start: Callable[[], None]
    before_rollback_stop: Callable[[], None]
    after_original_restore: Callable[[], None]
    caller_owns_rollback: bool = False
    caller_owns_readiness: bool = False

    def validate(self):
        if not all(callable(getattr(self, key)) for key in (
            "before_original_stop", "after_candidate_start",
            "before_rollback_stop", "after_original_restore")):
            raise TypeError("trusted deployment lifecycle callbacks required")
        if (type(self.caller_owns_rollback) is not bool or type(self.caller_owns_readiness) is not bool
                or self.caller_owns_readiness and not self.caller_owns_rollback):
            raise ValueError("caller readiness requires retained group rollback")


def main(argv=None, *, lifecycle=None) -> int:
    if lifecycle is not None:
        if type(lifecycle) is not DeploymentLifecycle:
            raise TypeError("exact trusted deployment lifecycle required")
        lifecycle.validate()
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--rollback", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--health-url", required=True)
    parser.add_argument("--health-runtime", choices=("python", "node", "docker"), default="python")
    parser.add_argument("--health-attempts", type=int, default=30)
    parser.add_argument("--health-interval", type=float, default=2.0)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--preserve-exact-process", action="store_true",
                        help="Preserve the existing process vector and CPU/memory/PID limits")
    parser.add_argument("--harden", action="store_true")
    parser.add_argument("--enforce-no-paid-ai", action="store_true",
                        help="Preserve the Owner no-paid-AI policy on this fixed runtime target")
    parser.add_argument("--pmv4-owner-projection", action="store_true",
                        help="Project only the separately authorized PMv4 shadow Owner decision store")
    parser.add_argument("--omit-pmv4-owner-projection-on-rollback", action="store_true",
                        help="Remove only fixed PMv4 Owner mounts on exact MCP rollback")
    parser.add_argument(
        "--set-env",
        action="append",
        default=[],
        help="Set or add one non-secret container environment entry as NAME=VALUE.",
    )
    parser.add_argument(
        "--add-readonly-bind",
        action="append",
        default=[],
        help="Add one read-only bind mount as absolute SOURCE:DESTINATION.",
    )
    parser.add_argument(
        "--add-financial-audit-state-bind",
        action="store_true",
        help="Reuse only the existing verified finance audit state in the exact Lori Runtime profile.",
    )
    parser.add_argument(
        "--omit-owner-release-signer-bind-on-rollback",
        action="store_true",
        help="Remove only the exact owner signer private mount when deploying the rollback image.",
    )
    parser.add_argument(
        "--omit-microsoft-group-binds-on-rollback",
        action="store_true",
        help="Remove only fixed AOT Microsoft group AppRole read/write mounts on the exact rollback image.",
    )
    parser.add_argument(
        "--promote-image-tag",
        action="append",
        default=[],
        help="Canonical image tag to retarget to the verified candidate after health checks. May be repeated.",
    )
    parser.add_argument(
        "--rollback-image-tag",
        help="Image tag to retarget to the actual pre-deployment live image after successful verification.",
    )
    parser.add_argument("--release-scope-sha256")
    args = parser.parse_args(argv)
    SIGNER_DESTINATION = "/run/jason-secrets/owner-release/private_key"
    if args.omit_pmv4_owner_projection_on_rollback and (
        args.live != "jason-mcp-pilot"
        or args.image != "jason-mcp:rollback-current"
        or "JASON_PMV4_OWNER_ISSUER_ENABLED=false" not in args.set_env
    ):
        parser.error("PMv4 Owner projection may be omitted only for exact MCP rollback")
    if args.pmv4_owner_projection and (
        args.live != "jason-mcp-pilot"
        or "JASON_PMV4_OWNER_ISSUER_ENABLED=true" not in args.set_env
    ):
        parser.error("PMv4 Owner projection requires exact MCP activation")
    if args.omit_owner_release_signer_bind_on_rollback and (
        args.live != "jason-mcp-pilot"
        or args.image != "jason-mcp:rollback-current"
        or "JASON_OWNER_RELEASE_ED25519_KEY_PATH=" not in args.set_env
    ):
        parser.error("Owner signer mount may be omitted only for exact MCP rollback")

    GROUP_MOUNT_DESTINATIONS = tuple(
        f"/run/jason-secrets/openbao/microsoft-group-{role}/{field}"
        for role in ("read", "write") for field in ("role_id", "secret_id")
    )
    if args.omit_microsoft_group_binds_on_rollback and (
        (args.live, args.image) not in {
            ("jason-runtime", "jason-runtime:rollback-current"),
            ("jason-mcp-pilot", "jason-mcp:rollback-current"),
        } or "JASON_M365_GROUP_ADMIN_PROFILE=" not in args.set_env
    ):
        parser.error("Microsoft group AppRole mounts may be omitted only for an exact disabled rollback")
    promote_tags = list(dict.fromkeys(tag.strip() for tag in args.promote_image_tag if tag.strip()))
    rollback_image_tag = str(args.rollback_image_tag or "").strip() or None
    if lifecycle is not None and lifecycle.caller_owns_readiness and (promote_tags or rollback_image_tag):
        parser.error("image aliases require verified readiness in this helper")
    if rollback_image_tag and not promote_tags:
        parser.error("--rollback-image-tag requires at least one --promote-image-tag")
    if rollback_image_tag and rollback_image_tag in promote_tags:
        parser.error("rollback image tag must be distinct from promoted image tags")
    alias_tags = list(promote_tags)
    if rollback_image_tag:
        alias_tags.append(rollback_image_tag)
    alias_snapshot = _snapshot_image_aliases(alias_tags)

    if not _container_exists(args.live):
        raise SystemExit(f"live container not found: {args.live}")
    if _container_exists(args.rollback):
        raise SystemExit(f"rollback container already exists: {args.rollback}")
    candidate_id = _image_id(args.image)
    create_cmd, env_map, secondary_networks, source = _build_create_command(
        live=args.live,
        image=args.image,
        source_revision=args.source_revision,
        harden=args.harden,
        set_env=tuple(args.set_env),
        additional_readonly_binds=tuple(args.add_readonly_bind),
        financial_audit_state_bind=args.add_financial_audit_state_bind,
        omit_readonly_bind_destinations=(
            ((SIGNER_DESTINATION,) if args.omit_owner_release_signer_bind_on_rollback else ())
            + (GROUP_MOUNT_DESTINATIONS if args.omit_microsoft_group_binds_on_rollback else ())
        ),
        pmv4_owner_projection=args.pmv4_owner_projection,
        omit_pmv4_owner_projection=args.omit_pmv4_owner_projection_on_rollback,
        enforce_no_paid_ai=args.enforce_no_paid_ai,
        preserve_exact_process=args.preserve_exact_process,
        release_scope_sha256=args.release_scope_sha256,
    )
    if args.enforce_no_paid_ai:
        # The existing failure handler restarts the original container.
        # Never enter it with an unsafe predecessor. A separate exact first
        # transition must establish a compliant rollback baseline.
        try:
            validate_no_paid_container(source)
        except NoPaidAIDenied as error:
            raise SystemExit("NO_PAID_AI_INITIAL_TRANSITION_REQUIRED: " + str(error)) from error

    print("PREFLIGHT=PASS")
    print(f"LIVE_CONTAINER={args.live}")
    print(f"SOURCE_CONTAINER_ID={source['Id']}")
    print(f"SOURCE_IMAGE_ID={source['Image']}")
    print(f"CANDIDATE_IMAGE={args.image}")
    print(f"CANDIDATE_IMAGE_ID={candidate_id}")
    print(f"ROLLBACK_CONTAINER={args.rollback}")
    print(f"SECONDARY_NETWORK_COUNT={len(secondary_networks)}")
    print(f"MOUNT_COUNT={len(source.get('Mounts') or [])}")
    print(f"ENV_COUNT={len(source['Config'].get('Env') or [])}")
    print(f"HARDENING_REQUESTED={args.harden}")
    print(f"SET_ENV_COUNT={len(args.set_env)}")
    print(f"ADDITIONAL_READONLY_BIND_COUNT={len(args.add_readonly_bind)}")
    print(f"OWNER_SIGNER_BIND_OMITTED={args.omit_owner_release_signer_bind_on_rollback}")
    print(f"M365_GROUP_APPROLE_MOUNTS_REMOVED={args.omit_microsoft_group_binds_on_rollback}")
    print(f"PMV4_OWNER_PROJECTION_ENABLED={args.pmv4_owner_projection}")
    print(f"PMV4_OWNER_PROJECTION_REMOVED={args.omit_pmv4_owner_projection_on_rollback}")
    print(f"PROMOTE_IMAGE_TAG_COUNT={len(promote_tags)}")
    print(f"ROLLBACK_IMAGE_TAG={rollback_image_tag or ''}")
    if args.preflight:
        return 0

    old_renamed = False
    stop_attempted = False
    aliases_mutated = False
    try:
        if lifecycle is not None:
            lifecycle.before_original_stop()
            if _inspect(args.live)["Id"] != source["Id"]:
                raise RuntimeError("original identity changed after trusted drain")
        stop_attempted = True
        _run(["docker", "stop", args.live], quiet=True)
        _run(["docker", "rename", args.live, args.rollback], quiet=True)
        old_renamed = True
        _run(create_cmd, env=env_map, quiet=True)
        for network in secondary_networks:
            _run(["docker", "network", "connect", network, args.live], quiet=True)
        _run(["docker", "start", args.live], quiet=True)

        replacement = _inspect(args.live)
        if replacement["Image"] != candidate_id:
            raise RuntimeError("replacement container image does not match candidate image")
        label_revision = (replacement["Config"].get("Labels") or {}).get(
            "com.teamaot.jason.source_revision"
        )
        if label_revision != args.source_revision:
            raise RuntimeError("replacement source revision label mismatch")
        env_revision = None
        for item in replacement["Config"].get("Env") or []:
            if item.startswith("JASON_SOURCE_REVISION="):
                env_revision = item.split("=", 1)[1]
                break
        if env_revision is not None and env_revision != args.source_revision:
            raise RuntimeError("replacement JASON_SOURCE_REVISION mismatch")

        if args.enforce_no_paid_ai:
            validate_no_paid_container(replacement)
            print("NO_PAID_AI_CONFIGURATION=PASS")
        if args.harden:
            host_config = replacement["HostConfig"]
            if host_config.get("ReadonlyRootfs") is not True:
                raise RuntimeError("replacement root filesystem is not read-only")
            if "ALL" not in (host_config.get("CapDrop") or []):
                raise RuntimeError("replacement does not drop all Linux capabilities")
            if "no-new-privileges:true" not in (host_config.get("SecurityOpt") or []):
                raise RuntimeError("replacement does not enforce no-new-privileges")
            tmpfs = host_config.get("Tmpfs") or {}
            if "/tmp" not in tmpfs:
                raise RuntimeError("replacement does not provide hardened /tmp tmpfs")
            print("HARDENING_VERIFICATION=PASS")

        if lifecycle is not None:
            lifecycle.after_candidate_start()
        if lifecycle is None or not lifecycle.caller_owns_readiness:
            _health(args.live, args.health_url, args.health_attempts, args.health_interval, args.health_runtime)
        if promote_tags:
            aliases_mutated = True
            _promote_image_aliases(
                candidate_id=candidate_id,
                previous_live_image_id=source["Image"],
                promote_tags=promote_tags,
                rollback_tag=rollback_image_tag,
            )
            print("IMAGE_ALIAS_PROMOTION=PASS")
        print("DEPLOYMENT=STARTED_AWAITING_CALLER_READBACK" if lifecycle is not None
              and lifecycle.caller_owns_readiness else "DEPLOYMENT=PASS")
        print(f"NEW_CONTAINER_ID={replacement['Id']}")
        print(f"NEW_IMAGE_ID={replacement['Image']}")
        print(f"SOURCE_REVISION={args.source_revision}")
        return 0
    except Exception as error:
        print(f"DEPLOYMENT=FAIL ERROR={type(error).__name__}")
        if lifecycle is not None and lifecycle.caller_owns_rollback:
            # The exact retained group owns all writers and its before-images.
            # Never restart one of them into a half-restored group on our own.
            raise
        if aliases_mutated:
            _restore_image_aliases(alias_snapshot)
            print("IMAGE_ALIAS_ROLLBACK=ATTEMPTED")
        if old_renamed:
            replacement = _inspect(args.live) if _container_exists(args.live) else None
            if replacement is not None:
                if (replacement["Id"] == source["Id"] or replacement["Image"] != candidate_id
                        or (replacement["Config"].get("Labels") or {}).get(
                            "com.teamaot.jason.source_revision") != args.source_revision):
                    raise RuntimeError("unrelated container blocks exact rollback") from error
                if lifecycle is not None:
                    lifecycle.before_rollback_stop()
                    if _inspect(args.live)["Id"] != replacement["Id"]:
                        raise RuntimeError("candidate identity changed after rollback drain") from error
                subprocess.run(
                    ["docker", "rm", "-f", replacement["Id"]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        if old_renamed:
            subprocess.run(
                ["docker", "rename", args.rollback, args.live],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            subprocess.run(
                ["docker", "start", args.live],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            print("ROLLBACK=ATTEMPTED")
        elif stop_attempted and _container_exists(args.live) and _inspect(args.live)["Id"] == source["Id"]:
            # stop may have succeeded before rename failed. Preserve and resume
            # that exact original; it is never replacement-cleanup material.
            subprocess.run(["docker", "start", source["Id"]], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
        if lifecycle is not None:
            lifecycle.after_original_restore()
        raise


if __name__ == "__main__":
    sys.exit(main())
