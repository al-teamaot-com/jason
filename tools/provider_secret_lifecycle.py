#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from tools import provider_secret_kv_write as kv
    from tools import provider_secret_provision as base
except ModuleNotFoundError:
    import provider_secret_kv_write as kv
    import provider_secret_provision as base

ROOT = Path(__file__).resolve().parents[1]
IMPLEMENTATION = ROOT / "implementation"
if str(IMPLEMENTATION) not in sys.path:
    sys.path.insert(0, str(IMPLEMENTATION))

ACTIONS = (
    "status",
    "create",
    "update",
    "verify",
    "rotate-identity",
    "deactivate",
    "reactivate",
)


class LifecycleError(RuntimeError):
    """Safe lifecycle error that must never contain secret values."""


def mounted_file_matches_source(source: Path, mounted: Path) -> bool:
    """Compare the actual mounted inode with its source without reading it.

    The caller must separately establish trusted paths, the container/process
    identity and its namespace, and hold the existing host transaction lock.
    A match is not a credential, service-health, or authorization check.
    """
    def identity(info: os.stat_result) -> tuple[int, ...]:
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns)

    fds: list[int] = []
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        for path in (source, mounted):
            fd = os.open(path, flags)
            fds.append(fd)
        before = [os.fstat(fd) for fd in fds]
        if not all(stat.S_ISREG(info.st_mode) for info in before):
            return False
        if (before[0].st_dev, before[0].st_ino) != (before[1].st_dev, before[1].st_ino):
            return False
        for path, fd, original in zip((source, mounted), fds, before):
            if identity(os.fstat(fd)) != identity(original):
                return False
            if identity(os.stat(path, follow_symlinks=False)) != identity(original):
                return False
        return True
    except (OSError, ValueError):
        return False
    finally:
        for fd in fds:
            os.close(fd)


def verify_dnsfilter_replacement(*, address: str, role_id: str, secret_id: str) -> bool:
    """Authenticate a replacement and resolve only the existing DNSFilter read secret.

    This validates the presented identity, not a container mount or approval.
    The caller supplies protected credentials from the existing Root transaction
    and must never treat a failed or uncertain verification as permission to revoke.
    """
    if any(not isinstance(value, str) or not value.strip() or len(value) > 2048
           for value in (role_id, secret_id)):
        return False
    token = ""
    valid = False
    try:
        login = base.api_request(address, "auth/approle/login", method="POST",
                                 payload={"role_id": role_id, "secret_id": secret_id})
        auth = login.get("auth")
        if isinstance(auth, Mapping) and isinstance(auth.get("client_token"), str):
            token = auth["client_token"]
        if token:
            resolved = base.api_request(address, str(base.PROVIDERS["dnsfilter"]["secret_path"]),
                                        method="GET", token=token)
            outer = resolved.get("data")
            values = outer.get("data") if isinstance(outer, Mapping) else None
            valid = (isinstance(values, Mapping) and isinstance(values.get("api_key"), str)
                     and bool(values["api_key"].strip()))
    except Exception:
        # Provider errors may contain sensitive material. Return only denial.
        valid = False
    finally:
        if token:
            try:
                base.api_request(address, "auth/token/revoke-self", method="POST",
                                 token=token, payload={}, allow_empty=True)
            except Exception:
                valid = False
        token = ""
    return valid


def _dnsfilter_claim_guard(store: Any, claim: Mapping[str, Any], reauthorize: Any):
    """Recheck the original signed claim and its Root-custodied intent."""
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    fields = ("approval_id", "step_index", "claim_id", "plan_fingerprint",
              "owner_evidence_sha256", "step_material")
    if (not isinstance(store, RootObjectiveStore) or not isinstance(claim, Mapping)
            or not callable(reauthorize)
            or any(key not in claim for key in fields)
            or not isinstance(claim.get("claim_id"), str)
            or re.fullmatch(r"[0-9a-f]{64}", claim["claim_id"]) is None
            or type(claim.get("step_index")) is not int or not 0 <= claim["step_index"] < 12):
        raise LifecycleError("DNSFILTER_CLAIM_INVALID")
    reference = {key: claim[key] for key in fields}
    plan = store._plan(reference["approval_id"])
    index = reference["step_index"]
    args = reference["step_material"].get("arguments", {}) if isinstance(reference["step_material"], dict) else {}
    expected_intent = {
        "schema_version": "1.0", "approval_id": reference["approval_id"],
        "step_index": index, "claim_id": reference["claim_id"],
        "plan_fingerprint": reference["plan_fingerprint"],
        "owner_evidence_sha256": reference["owner_evidence_sha256"],
        "capability_name": "identity.dnsfilter.recover", "capability_version": "1.0.0",
        "action_id": "RECOVER-EXACT-DNSFILTER-IDENTITY",
        "scope_schema_id": "dnsfilter-identity-recovery-v1",
        "candidate_sha": args.get("candidate_sha"), "rollback_sha": args.get("rollback_sha"),
        "native_profile_sha256": args.get("native_profile_sha256"),
        "native_verifier_sha256": args.get("native_verifier_sha256"),
        "scope_sha256": args.get("scope_sha256"), "manifest_sha256": args.get("manifest_sha256"),
        "status": "creation_reserved_outcome_unknown",
    }

    def authorized() -> None:
        # The canonical completion callback already holds this plan lock.
        # Refuse re-entry before calling reauthorize(), which would otherwise
        # wait on the same non-reentrant lock indefinitely.
        with store._locked(plan, nonblocking=True):
            pass
        current = reauthorize()
        if (not isinstance(current, Mapping) or any(current.get(key) != reference[key] for key in fields)
                or current.get("already_verified") is True):
            raise LifecycleError("DNSFILTER_CLAIM_CHANGED")
        with store._locked(plan):
            retained = store._read(plan / ("claim-" + str(index) + ".json"))
            intent = store._read(plan / ("dnsfilter-create-intent-" + str(index) + ".json"))
            if (retained != reference or intent != expected_intent
                    or any(plan.glob("not-started-*.json")) or any(plan.glob("rolled-back-*.json"))
                    or os.path.lexists(plan / ("outcome-" + str(index) + ".json"))):
                raise LifecycleError("DNSFILTER_ORIGINAL_INTENT_CHANGED")

    return reference, authorized


def _dnsfilter_source_evidence(arguments: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """Measure fixed source metadata, not credential contents; caller holds the host lock.

    The returned digest is only evidence for comparison to an independently
    approved profile. This function is not an approval or an issuance grant.
    """
    ids = [arguments.get("runtime_container_id"), arguments.get("mcp_container_id")]
    if any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None for value in ids):
        raise LifecycleError("DNSFILTER_CLAIMED_COMPONENT_IDENTITIES_REQUIRED")
    uid, gid, dir_mode, file_mode = base.credential_permissions("dnsfilter")
    directory = Path(base.PROVIDERS["dnsfilter"]["credential_dir"])
    dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(dfd)
        linked = os.stat(directory, follow_symlinks=False)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != gid
                or stat.S_IMODE(info.st_mode) != dir_mode or directory.resolve(strict=True) != directory
                or (info.st_dev, info.st_ino) != (linked.st_dev, linked.st_ino)):
            raise LifecycleError("DNSFILTER_DIRECTORY_UNTRUSTED")
        identities = {}
        for name in ("role-id", "secret-id"):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            try:
                current = os.fstat(fd)
                entry = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if (not stat.S_ISREG(current.st_mode) or current.st_uid != uid or current.st_gid != gid
                        or stat.S_IMODE(current.st_mode) != file_mode or current.st_nlink != 1
                        or not 0 < current.st_size <= 2049
                        or (current.st_dev, current.st_ino) != (entry.st_dev, entry.st_ino)):
                    raise LifecycleError("DNSFILTER_PROTECTED_FILE_INVALID")
                identities[name] = [current.st_dev, current.st_ino, current.st_size,
                                    current.st_mtime_ns, current.st_ctime_ns]
            finally:
                os.close(fd)
        linked = os.stat(directory, follow_symlinks=False)
        if (info.st_dev, info.st_ino) != (linked.st_dev, linked.st_ino):
            raise LifecycleError("DNSFILTER_DIRECTORY_CHANGED")
    finally:
        os.close(dfd)
    evidence = {"schema_version": "1.0", "provider": "dnsfilter.readonly",
                "runtime_container_id": ids[0], "mcp_container_id": ids[1],
                "source_identities": identities}
    encoded = json.dumps(evidence, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("ascii")
    return hashlib.sha256(encoded).hexdigest(), evidence


def _dnsfilter_custody(store: Any, claim: Mapping[str, Any], reauthorize: Any,
                       generated: tuple[str, str] | None = None) -> dict[str, str]:
    """Retain or re-read one generated identity; caller holds the host lock.

    The Root creation reservation is mandatory. A partial file is never
    overwritten or interpreted as permission to create another identity.
    This helper is internal and its return value must never be logged.
    """
    reference, authorized = _dnsfilter_claim_guard(store, claim, reauthorize)
    authorized()
    directory = Path(base.PROVIDERS["dnsfilter"]["credential_dir"])
    uid, gid, mode, _ = base.credential_permissions("dnsfilter")
    name = ".dnsfilter-recovery-" + reference["claim_id"] + "-generated"
    dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        directory_info = os.fstat(dfd)
        linked = os.stat(directory, follow_symlinks=False)
        if (not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_uid != uid
                or directory_info.st_gid != gid or stat.S_IMODE(directory_info.st_mode) != mode
                or directory.resolve(strict=True) != directory
                or (directory_info.st_dev, directory_info.st_ino) != (linked.st_dev, linked.st_ino)):
            raise LifecycleError("DNSFILTER_DIRECTORY_UNTRUSTED")
        if generated is not None:
            if (not isinstance(generated, tuple) or len(generated) != 2
                    or any(not isinstance(v, str) or not 1 <= len(v) <= 2048
                           or any(ord(c) < 33 or ord(c) > 126 for c in v) for v in generated)):
                raise LifecycleError("DNSFILTER_GENERATED_IDENTITY_INVALID")
            payload = {"schema_version": "1.0", "claim_id": reference["claim_id"],
                       "secret_id": generated[0], "accessor": generated[1]}
            data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=dfd)
            try:
                os.fchmod(fd, 0o600)
                os.fchown(fd, uid, gid)
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(fd)
            os.fsync(dfd)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        try:
            info, link = os.fstat(fd), os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_gid != gid
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or not 0 < info.st_size <= 8192
                    or (info.st_dev, info.st_ino) != (link.st_dev, link.st_ino)):
                raise LifecycleError("DNSFILTER_CUSTODY_INVALID")
            raw = os.read(fd, 8193)
            after = os.fstat(fd)
            if (len(raw) != info.st_size or (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                raise LifecycleError("DNSFILTER_CUSTODY_CHANGED")
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                raise LifecycleError("DNSFILTER_CUSTODY_INVALID") from None
            if (not isinstance(result, dict) or set(result) != {"schema_version", "claim_id", "secret_id", "accessor"}
                    or result["schema_version"] != "1.0" or result["claim_id"] != reference["claim_id"]
                    or any(not isinstance(result[k], str) or not 1 <= len(result[k]) <= 2048
                           or any(ord(c) < 33 or ord(c) > 126 for c in result[k])
                           for k in ("secret_id", "accessor"))):
                raise LifecycleError("DNSFILTER_CUSTODY_INVALID")
            if json.dumps(result, sort_keys=True, separators=(",", ":")).encode("ascii") != raw:
                raise LifecycleError("DNSFILTER_CUSTODY_INVALID")
            os.fsync(fd)
            os.fsync(dfd)
            if generated is not None and (result["secret_id"], result["accessor"]) != generated:
                raise LifecycleError("DNSFILTER_CUSTODY_CHANGED")
            authorized()
            linked = os.stat(directory, follow_symlinks=False)
            latest = os.fstat(fd)
            entry = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if (directory_info.st_dev, directory_info.st_ino) != (linked.st_dev, linked.st_ino):
                raise LifecycleError("DNSFILTER_DIRECTORY_CHANGED")
            if ((latest.st_dev, latest.st_ino, latest.st_size, latest.st_mtime_ns, latest.st_ctime_ns)
                    != (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    or (entry.st_dev, entry.st_ino) != (info.st_dev, info.st_ino)):
                raise LifecycleError("DNSFILTER_CUSTODY_CHANGED")
            return result
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def stage_dnsfilter_source_from_claim(*, store: Any, claim: Mapping[str, Any],
                                      reauthorize: Any, expected_source_identity: tuple[int, ...],
                                      replacement: str | None = None,
                                      rollback: bool = False,
                                      use_retained_identity: bool = False) -> dict[str, Any]:
    """Stage or conditionally restore the fixed source under the existing host lock.

    Only an installed, independently admitted Root handler may call this. The
    claim's durable creation intent must already exist. Before-images remain in
    the existing private credential directory for governed cold reconciliation.
    The source device, inode, size, modification time, and change time must
    come from independently trusted host evidence;
    this function does not authenticate that evidence or register a handler.
    This function never revokes an accessor, refreshes a component, creates a
    terminal receipt, or claims a successful service rollback.
    """
    from tools import jason_boot_recovery as boot

    reference, authorized = _dnsfilter_claim_guard(store, claim, reauthorize)
    if (type(rollback) is not bool or type(use_retained_identity) is not bool
            or (use_retained_identity and (rollback or replacement is not None))
            or not isinstance(expected_source_identity, tuple)
            or len(expected_source_identity) != 5
            or any(type(value) is not int or value < 0 for value in expected_source_identity)):
        raise LifecycleError("DNSFILTER_SOURCE_EVIDENCE_INVALID")
    if not rollback and not use_retained_identity and (not isinstance(replacement, str) or not replacement
                         or len(replacement) > 2048 or any(ord(c) < 33 or ord(c) > 126 for c in replacement)):
        raise LifecycleError("DNSFILTER_REPLACEMENT_INVALID")
    if rollback and replacement is not None:
        raise LifecycleError("DNSFILTER_ROLLBACK_INPUT_INVALID")

    uid, gid, dir_mode, file_mode = base.credential_permissions("dnsfilter")
    directory = Path(base.PROVIDERS["dnsfilter"]["credential_dir"])
    prefix = ".dnsfilter-recovery-" + reference["claim_id"]
    before_name, candidate_name = prefix + "-before", prefix + "-candidate"
    with boot.runtime_recovery_transaction():
        authorized()
        measured = None
        if use_retained_identity:
            digest, measured = _dnsfilter_source_evidence(reference["step_material"]["arguments"])
            expected_evidence = reference["step_material"]["arguments"].get("source_evidence_sha256")
            if (not isinstance(expected_evidence, str)
                    or re.fullmatch(r"[0-9a-f]{64}", expected_evidence) is None
                    or not hmac.compare_digest(digest, expected_evidence)):
                raise LifecycleError("DNSFILTER_SOURCE_EVIDENCE_CHANGED")
            replacement = _dnsfilter_custody(store, claim, reauthorize)["secret_id"]
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            dm = os.fstat(dfd)
            linked = os.stat(directory, follow_symlinks=False)
            if (not stat.S_ISDIR(dm.st_mode) or dm.st_uid != uid or dm.st_gid != gid
                    or stat.S_IMODE(dm.st_mode) != dir_mode or directory.resolve(strict=True) != directory
                    or (dm.st_dev, dm.st_ino) != (linked.st_dev, linked.st_ino)):
                raise LifecycleError("DNSFILTER_DIRECTORY_UNTRUSTED")

            def read(name: str, mode: int) -> tuple[bytes, tuple[int, ...]]:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
                try:
                    info, link = os.fstat(fd), os.stat(name, dir_fd=dfd, follow_symlinks=False)
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_gid != gid
                            or stat.S_IMODE(info.st_mode) != mode or info.st_nlink != 1
                            or not 0 < info.st_size <= 2049
                            or (info.st_dev, info.st_ino) != (link.st_dev, link.st_ino)):
                        raise LifecycleError("DNSFILTER_PROTECTED_FILE_INVALID")
                    value = os.read(fd, 2050)
                    after = os.fstat(fd)
                    if len(value) != info.st_size or (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
                            info.st_size, info.st_mtime_ns, info.st_ctime_ns):
                        raise LifecycleError("DNSFILTER_PROTECTED_FILE_CHANGED")
                    return value, (info.st_dev, info.st_ino, info.st_size,
                                   info.st_mtime_ns, info.st_ctime_ns)
                finally:
                    os.close(fd)

            def create(name: str, value: bytes, mode: int) -> None:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             mode, dir_fd=dfd)
                try:
                    os.fchmod(fd, mode)
                    os.fchown(fd, uid, gid)
                    with os.fdopen(fd, "wb", closefd=False) as stream:
                        stream.write(value); stream.flush(); os.fsync(stream.fileno())
                finally:
                    os.close(fd)
                os.fsync(dfd)

            def retain(name: str, value: bytes) -> None:
                try:
                    create(name, value, 0o600)
                except FileExistsError:
                    retained, retained_inode = read(name, 0o600)
                    if not hmac.compare_digest(retained, value):
                        raise LifecycleError("DNSFILTER_RETAINED_IDENTITY_CHANGED") from None
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
                    try:
                        info = os.fstat(fd)
                        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                                info.st_ctime_ns) != retained_inode:
                            raise LifecycleError("DNSFILTER_RETAINED_IDENTITY_CHANGED")
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    os.fsync(dfd)

            role, role_inode = read("role-id", file_mode)
            current, original_inode = read("secret-id", file_mode)
            if measured is not None and (list(role_inode) != measured["source_identities"]["role-id"]
                    or list(original_inode) != measured["source_identities"]["secret-id"]):
                raise LifecycleError("DNSFILTER_SOURCE_EVIDENCE_CHANGED")
            if original_inode != expected_source_identity:
                raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
            if rollback:
                before, before_inode = read(before_name, 0o600)
                candidate, candidate_inode = read(candidate_name, 0o600)
                expected, desired = candidate, before
            else:
                expected, desired = current, (replacement + "\n").encode("ascii")
                if hmac.compare_digest(expected, desired):
                    raise LifecycleError("DNSFILTER_REPLACEMENT_UNCHANGED")
            try:
                role_value, desired_value = role.strip().decode("ascii"), desired.strip().decode("ascii")
            except UnicodeDecodeError:
                raise LifecycleError("DNSFILTER_IDENTITY_INVALID") from None
            if not verify_dnsfilter_replacement(address=base.DEFAULT_ADDRESS, role_id=role_value,
                                                secret_id=desired_value):
                raise LifecycleError("DNSFILTER_REPLACEMENT_NOT_VERIFIED")
            authorized()
            if not rollback:
                retain(before_name, expected)
                retain(candidate_name, desired)
                before, before_inode = read(before_name, 0o600)
                candidate, candidate_inode = read(candidate_name, 0o600)
                if not hmac.compare_digest(before, expected) or not hmac.compare_digest(candidate, desired):
                    raise LifecycleError("DNSFILTER_RETAINED_IDENTITY_CHANGED")
            latest, latest_inode = read("secret-id", file_mode)
            if latest_inode != original_inode or not hmac.compare_digest(latest, expected):
                raise LifecycleError("DNSFILTER_SOURCE_CHANGED")
            authorized()
            temp = prefix + "-stage-" + secrets.token_hex(12)
            created_temp = False
            try:
                create(temp, desired, file_mode)
                created_temp = True
                latest, latest_inode = read("secret-id", file_mode)
                if latest_inode != original_inode or not hmac.compare_digest(latest, expected):
                    raise LifecycleError("DNSFILTER_SOURCE_CHANGED")
                latest_role, latest_role_inode = read("role-id", file_mode)
                latest_before, latest_before_inode = read(before_name, 0o600)
                latest_candidate, latest_candidate_inode = read(candidate_name, 0o600)
                if (latest_role_inode != role_inode or not hmac.compare_digest(latest_role, role)
                        or latest_before_inode != before_inode or not hmac.compare_digest(latest_before, before)
                        or latest_candidate_inode != candidate_inode
                        or not hmac.compare_digest(latest_candidate, candidate)):
                    raise LifecycleError("DNSFILTER_RETAINED_IDENTITY_CHANGED")
                linked = os.stat(directory, follow_symlinks=False)
                if (dm.st_dev, dm.st_ino) != (linked.st_dev, linked.st_ino):
                    raise LifecycleError("DNSFILTER_DIRECTORY_CHANGED")
                authorized()
                os.replace(temp, "secret-id", src_dir_fd=dfd, dst_dir_fd=dfd)
                os.fsync(dfd)
                observed, observed_inode = read("secret-id", file_mode)
                linked = os.stat(directory, follow_symlinks=False)
                if (not hmac.compare_digest(observed, desired)
                        or (dm.st_dev, dm.st_ino) != (linked.st_dev, linked.st_ino)):
                    raise LifecycleError("DNSFILTER_SOURCE_READBACK_FAILED")
            finally:
                if created_temp:
                    try: os.unlink(temp, dir_fd=dfd)
                    except FileNotFoundError: pass
        finally:
            os.close(dfd)
    return {"status": "source_restored_unverified" if rollback else "source_staged_unverified",
            "source_device": observed_inode[0], "source_inode": observed_inode[1],
            "source_size": observed_inode[2], "source_mtime_ns": observed_inode[3],
            "source_ctime_ns": observed_inode[4],
            "old_identity_revoked": False, "component_mounts_verified": False}


def read_dnsfilter_mounts_from_claim(*, store: Any, claim: Mapping[str, Any],
                                    reauthorize: Any, expected_source_identity: tuple[int, ...],
                                    expected_container_ids: Mapping[str, str]) -> dict[str, Any]:
    """Read both fixed mounts under the original claim and existing host locks.

    The trusted handler must independently authenticate the expected source and
    container identities. This is a mount observation only: it does not prove
    health, provider behavior, terminal receipt, or authority to revoke.
    """
    from tools import jason_boot_recovery as boot
    _, authorized = _dnsfilter_claim_guard(store, claim, reauthorize)
    components = (boot.RUNTIME_CONTAINER, boot.MCP_CONTAINER)
    if (not isinstance(expected_source_identity, tuple) or len(expected_source_identity) != 5
            or any(type(value) is not int or value < 0 for value in expected_source_identity)
            or not isinstance(expected_container_ids, Mapping)
            or set(expected_container_ids) != set(components)
            or Path(base.PROVIDERS["dnsfilter"]["credential_dir"]) / "secret-id" != boot.DNSFILTER_SECRET_SOURCE):
        raise LifecycleError("DNSFILTER_MOUNT_EVIDENCE_INVALID")

    def source_id():
        info = os.lstat(boot.DNSFILTER_SECRET_SOURCE)
        if not stat.S_ISREG(info.st_mode):
            raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    with boot.runtime_recovery_transaction():
        authorized()
        if source_id() != expected_source_identity:
            raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
        observed = {}
        for component in components:
            authorized()
            observed[component] = boot.dnsfilter_credential_mount_current(
                component, expected_container_ids[component])
        authorized()
        if source_id() != expected_source_identity:
            raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
        return {"status": "mounts_match_unverified" if all(observed.values()) else "mounts_not_current",
                "runtime_current": observed[boot.RUNTIME_CONTAINER],
                "mcp_current": observed[boot.MCP_CONTAINER],
                "service_health_verified": False, "native_receipt_verified": False,
                "old_identity_revoked": False}


def _observe_claimed_dnsfilter_mounts(reference: Mapping[str, Any], authorized: Any) -> dict[str, Any]:
    """Read fixed live mount facts; caller holds the existing host transaction lock."""
    from tools import jason_boot_recovery as boot
    args = reference["step_material"]["arguments"]
    ids = {boot.RUNTIME_CONTAINER: args.get("runtime_container_id"),
           boot.MCP_CONTAINER: args.get("mcp_container_id")}
    if (any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
            for value in ids.values())
            or Path(base.PROVIDERS["dnsfilter"]["credential_dir"]) / "secret-id" != boot.DNSFILTER_SECRET_SOURCE):
        raise LifecycleError("DNSFILTER_CLAIMED_COMPONENT_IDENTITIES_REQUIRED")

    def source_identity(path):
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
        return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    authorized()
    source = source_identity(boot.DNSFILTER_SECRET_SOURCE)
    role_source = source_identity(boot.DNSFILTER_ROLE_SOURCE)
    for component in (boot.RUNTIME_CONTAINER, boot.MCP_CONTAINER):
        authorized()
        if boot.dnsfilter_credential_mount_current(component, ids[component]) is not True:
            raise LifecycleError("DNSFILTER_MOUNT_NOT_CURRENT")
    authorized()
    if (source_identity(boot.DNSFILTER_SECRET_SOURCE) != source
            or source_identity(boot.DNSFILTER_ROLE_SOURCE) != role_source):
        raise LifecycleError("DNSFILTER_SOURCE_IDENTITY_CHANGED")
    return {"schema_version": "1.0", "kind": "dnsfilter-mount-observation",
            "approval_id": reference["approval_id"], "step_index": reference["step_index"],
            "claim_id": reference["claim_id"], "plan_fingerprint": reference["plan_fingerprint"],
            "owner_evidence_sha256": reference["owner_evidence_sha256"],
            "scope_sha256": args["scope_sha256"], "manifest_sha256": args["manifest_sha256"],
            "native_profile_sha256": args["native_profile_sha256"],
            "native_verifier_sha256": args["native_verifier_sha256"],
            "candidate_sha": args["candidate_sha"], "rollback_sha": args["rollback_sha"],
            "source_identity": source, "role_source_identity": role_source, "container_ids": ids,
            "terminal": False}


def record_dnsfilter_mount_observation(*, store: Any, claim: Mapping[str, Any],
                                       reauthorize: Any) -> dict[str, Any]:
    """Retain a nonterminal mount observation in the existing Root plan store.

    The original signed action must itself bind both exact container IDs. This
    is not a health check, a provider readback, or an authorization to revoke.
    A separately trusted verifier must re-observe the host before using it.
    """
    from tools import jason_boot_recovery as boot
    from tools.pmv4_teams_objective_store import _atomic_json
    reference, authorized = _dnsfilter_claim_guard(store, claim, reauthorize)
    plan = store._plan(reference["approval_id"])
    path = plan / ("dnsfilter-mount-observation-" + str(reference["step_index"]) + ".json")
    with boot.runtime_recovery_transaction():
        observation = _observe_claimed_dnsfilter_mounts(reference, authorized)
        with store._locked(plan):
            if (os.path.lexists(plan / "revoked.json")
                    or any(plan.glob("not-started-*.json")) or any(plan.glob("rolled-back-*.json"))
                    or os.path.lexists(plan / ("outcome-" + str(reference["step_index"]) + ".json"))
                    or store._read(plan / ("claim-" + str(reference["step_index"]) + ".json")) != reference):
                raise LifecycleError("DNSFILTER_CLAIM_CHANGED")
            if os.path.lexists(path):
                if store._read(path) != observation:
                    raise LifecycleError("DNSFILTER_MOUNT_OBSERVATION_CHANGED")
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try: os.fsync(fd)
                finally: os.close(fd)
                fd = os.open(plan, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try: os.fsync(fd)
                finally: os.close(fd)
                if store._read(path) != observation:
                    raise LifecycleError("DNSFILTER_MOUNT_OBSERVATION_CHANGED")
            else:
                _atomic_json(path, observation)
    return {"status": "mount_observation_recorded_nonterminal", "claim_id": reference["claim_id"]}


def verify_dnsfilter_mount_observation(*, store: Any, claim: Mapping[str, Any],
                                       reauthorize: Any) -> dict[str, Any]:
    """Re-observe live mounts and compare a retained nonterminal Root record.

    The independent Root verifier must be separately admitted and source-pinned;
    this source function alone does not establish that trust or prove health,
    credential validity, rollback, old-accessor status, or terminal success.
    """
    from tools import jason_boot_recovery as boot
    reference, authorized = _dnsfilter_claim_guard(store, claim, reauthorize)
    plan = store._plan(reference["approval_id"])
    path = plan / ("dnsfilter-mount-observation-" + str(reference["step_index"]) + ".json")
    with boot.runtime_recovery_transaction():
        observation = _observe_claimed_dnsfilter_mounts(reference, authorized)
        with store._locked(plan):
            if (os.path.lexists(plan / "revoked.json")
                    or any(plan.glob("not-started-*.json")) or any(plan.glob("rolled-back-*.json"))
                    or os.path.lexists(plan / ("outcome-" + str(reference["step_index"]) + ".json"))
                    or store._read(path) != observation
                    or store._read(plan / ("claim-" + str(reference["step_index"]) + ".json")) != reference):
                raise LifecycleError("DNSFILTER_MOUNT_OBSERVATION_CHANGED")
    return {"status": "mount_observation_rechecked_nonterminal", "claim_id": reference["claim_id"]}


def _metadata(provider: str) -> dict[str, Any]:
    path = Path(base.PROVIDERS[provider]["credential_dir"]) / "credential-metadata.json"
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LifecycleError("Provider AppRole metadata is unreadable.") from exc
    if not isinstance(parsed, dict):
        raise LifecycleError("Provider AppRole metadata has an invalid shape.")
    return parsed


def _credential_state(provider: str) -> dict[str, Any]:
    directory = Path(base.PROVIDERS[provider]["credential_dir"])
    role_id = directory / "role-id"
    secret_id = directory / "secret-id"
    metadata = directory / "credential-metadata.json"
    present = directory.is_dir()
    complete = present and role_id.is_file() and secret_id.is_file() and metadata.is_file()
    return {
        "credential_dir": str(directory),
        "directory_present": present,
        "artifacts_complete": complete,
        "role_id_present": role_id.is_file(),
        "secret_id_present": secret_id.is_file(),
        "metadata_present": metadata.is_file(),
    }


def _atomic_private_file(
    path: Path,
    value: str,
    *,
    provider: str,
) -> None:
    uid, gid, _, file_mode = base.credential_permissions(provider)
    tmp = path.with_name(path.name + ".new")
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, file_mode)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.write("\n")
        os.chown(tmp, uid, gid)
        os.chmod(tmp, file_mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _create_dnsfilter_identity_once(*, store: Any, claim: Mapping[str, Any],
                                    signed_envelope: Mapping[str, Any], verify_ports: dict,
                                    native_preflight: Any, reauthorize: Any,
                                    issuer_token: str) -> dict[str, Any]:
    """Reserve, issue once, and retain the result under the original Root claim.

    Internal source-only primitive. An installed, independently admitted native
    handler must supply a narrowly scoped issuer token from its trusted custody;
    this function does not acquire that authority or register an operation.
    An interruption after reservation is ambiguous and must never be retried as
    another creation. It does not stage, restart, revoke, or report completion.
    """
    from tools import jason_boot_recovery as boot
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    fields = ("approval_id", "step_index", "claim_id", "plan_fingerprint",
              "owner_evidence_sha256", "step_material")
    if (not isinstance(store, RootObjectiveStore) or not isinstance(claim, Mapping)
            or any(k not in claim for k in fields) or not callable(reauthorize)
            or not callable(native_preflight) or not isinstance(issuer_token, str)
            or not issuer_token or len(issuer_token) > 8192):
        raise LifecycleError("DNSFILTER_CREATION_INPUT_INVALID")
    # Until the existing Root composition independently establishes the
    # issuer's exact authority and protected custody, caller-supplied tokens
    # are permitted only in isolated, non-production tests.
    if store.production:
        raise LifecycleError("DNSFILTER_ISSUER_AUTHORITY_NOT_ESTABLISHED")
    reference = {k: claim[k] for k in fields}

    def check_claim() -> None:
        current = reauthorize()
        if (not isinstance(current, Mapping) or current.get("already_verified") is True
                or any(current.get(k) != reference[k] for k in fields)):
            raise LifecycleError("DNSFILTER_CLAIM_CHANGED")

    with boot.runtime_recovery_transaction():
        check_claim()
        intent = store.reserve_dnsfilter_identity_creation(
            approval_id=reference["approval_id"], step_index=reference["step_index"],
            signed_envelope=signed_envelope, at=datetime.now(timezone.utc),
            verify_ports=verify_ports, native_preflight=native_preflight)
        if intent.get("claim_id") != reference["claim_id"]:
            raise LifecycleError("DNSFILTER_ORIGINAL_INTENT_CHANGED")
        check_claim()
        try:
            generated = _new_secret_id(address=base.DEFAULT_ADDRESS,
                                       admin_token=issuer_token, provider="dnsfilter")
        except Exception:
            # OpenBao errors can include sensitive response data. Reservation
            # remains durable and the creation outcome is unknown.
            raise LifecycleError("DNSFILTER_CREATION_OUTCOME_UNKNOWN") from None
        _dnsfilter_custody(store, reference, reauthorize, generated)
    return {"status": "identity_retained_unverified", "claim_id": reference["claim_id"],
            "old_identity_revoked": False, "component_mounts_verified": False}


def _new_secret_id(
    *, address: str, admin_token: str, provider: str
) -> tuple[str, str]:
    spec = base.PROVIDERS[provider]
    environment = str(spec.get("environment", "production"))
    response = base.api_request(
        address,
        f"auth/approle/role/{spec['role_name']}/secret-id",
        method="POST",
        token=admin_token,
        payload={
            "metadata": json.dumps(
                {
                    "connector": str(spec["connector_identity"]),
                    "environment": environment,
                }
            ),
            "ttl": "2160h",
            "num_uses": 0,
        },
    )
    data = response.get("data") or {}
    return (
        base.require_string(data, "secret_id", "the AppRole SecretID"),
        base.require_string(data, "secret_id_accessor", "the SecretID accessor"),
    )


def _revoke_secret_id_accessor(
    *, address: str, admin_token: str, provider: str, accessor: str
) -> None:
    spec = base.PROVIDERS[provider]
    base.api_request(
        address,
        f"auth/approle/role/{spec['role_name']}/secret-id-accessor/destroy",
        method="POST",
        token=admin_token,
        payload={"secret_id_accessor": accessor},
        allow_empty=True,
    )


def _write_rotation_metadata(provider: str, accessor: str) -> None:
    spec = base.PROVIDERS[provider]
    directory = Path(spec["credential_dir"])
    metadata = _metadata(provider)
    now = datetime.now(timezone.utc)
    metadata.update(
        {
            "created_at_utc": now.isoformat(),
            "expires_at_utc": (now + timedelta(days=90)).isoformat(),
            "secret_id_accessor": accessor,
            "rotation_required": True,
            "environment": str(spec.get("environment", "production")),
            "last_identity_rotation_utc": now.isoformat(),
            "service_token_ttl_seconds": 300,
            "service_token_explicit_max_ttl_seconds": 300,
            "service_token_num_uses": 2,
        }
    )
    _atomic_private_file(
        directory / "credential-metadata.json",
        json.dumps(metadata, indent=2, sort_keys=True),
        provider=provider,
    )


def rotate_identity(*, address: str, admin_token: str, provider: str) -> dict[str, Any]:
    # DNSFilter uses separately bind-mounted files in Runtime and MCP. Replacing
    # the source inode and revoking the old accessor here can strand both mounts.
    # Its recovery needs a separately governed, verified host transaction.
    if provider == "dnsfilter":
        raise LifecycleError(
            "DNSFilter identity rotation requires the governed recovery transaction."
        )
    state = _credential_state(provider)
    if not state["artifacts_complete"]:
        raise LifecycleError("Provider AppRole artifacts are incomplete; use reactivate or create.")
    metadata = _metadata(provider)
    old_accessor = metadata.get("secret_id_accessor")
    if not isinstance(old_accessor, str) or not old_accessor:
        raise LifecycleError("Current AppRole SecretID accessor is unavailable.")

    spec = base.PROVIDERS[provider]
    base.configure_read_approle(
        address=address,
        admin_token=admin_token,
        provider=provider,
    )
    new_secret_id, new_accessor = _new_secret_id(
        address=address,
        admin_token=admin_token,
        provider=provider,
    )
    directory = Path(spec["credential_dir"])
    _atomic_private_file(
        directory / "secret-id",
        new_secret_id,
        provider=provider,
    )
    _write_rotation_metadata(provider, new_accessor)
    new_secret_id = ""
    _revoke_secret_id_accessor(
        address=address,
        admin_token=admin_token,
        provider=provider,
        accessor=old_accessor,
    )
    return {
        "provider": provider,
        "action": "rotate-identity",
        "old_identity_revoked": True,
        "new_identity_installed": True,
        "secret_values_printed": False,
        "status": "pass",
    }


def deactivate(*, address: str, admin_token: str, provider: str) -> dict[str, Any]:
    spec = base.PROVIDERS[provider]
    directory = Path(spec["credential_dir"])
    metadata = _metadata(provider)
    accessor = metadata.get("secret_id_accessor")
    if isinstance(accessor, str) and accessor:
        try:
            _revoke_secret_id_accessor(
                address=address,
                admin_token=admin_token,
                provider=provider,
                accessor=accessor,
            )
        except base.ProvisionError:
            pass

    base.api_request(
        address,
        f"auth/approle/role/{spec['role_name']}",
        method="DELETE",
        token=admin_token,
        allow_empty=True,
    )

    if directory.exists():
        for name in ("secret-id", "role-id", "credential-metadata.json"):
            path = directory / name
            if path.exists():
                path.unlink()
        try:
            directory.rmdir()
        except OSError as exc:
            raise LifecycleError("Provider AppRole directory could not be retired cleanly.") from exc

    return {
        "provider": provider,
        "action": "deactivate",
        "runtime_access_active": False,
        "kv_history_preserved": True,
        "provider_secret_destroyed": False,
        "status": "pass",
    }


def reactivate(*, address: str, admin_token: str, provider: str) -> dict[str, Any]:
    state = _credential_state(provider)
    if state["directory_present"]:
        raise LifecycleError("Provider credential directory already exists; use verify or rotate-identity.")
    version = kv.current_version(
        address,
        str(base.PROVIDERS[provider]["secret_path"]),
        admin_token,
    )
    if version < 1:
        if base.PROVIDERS[provider].get("shared_secret_provider"):
            raise LifecycleError("Canonical shared provider secret does not exist; alias cannot create it.")
        raise LifecycleError("Provider secret does not exist; use create instead.")
    shared = base.PROVIDERS[provider].get("shared_secret_provider")
    if shared:
        spec = base.PROVIDERS[provider]
        if (provider != "it_glue_write" or shared != "it_glue"
                or spec["secret_path"] != base.PROVIDERS[shared]["secret_path"]
                or any(spec[k] == base.PROVIDERS[shared][k]
                       for k in ("role_name","policy_name","credential_dir"))
                or address.rstrip("/") != base.DEFAULT_ADDRESS.rstrip("/")):
            raise LifecycleError("Unreviewed shared provider credential identity.")
        if verify(str(shared)).get("status") != "pass":
            raise LifecycleError("Canonical shared provider secret verification failed.")
    identity = base.configure_read_approle(
        address=address,
        admin_token=admin_token,
        provider=provider,
    )
    result = {
        "provider": provider,
        "action": "reactivate",
        "runtime_access_active": True,
        "credential_dir": identity["credential_dir"],
        "kv_version": version,
        "provider_secret_reentered": False,
        "status": "pass",
    }
    if shared:
        written = verify(provider)
        canonical = verify(str(shared))
        after = kv.current_version(address, str(base.PROVIDERS[provider]["secret_path"]), admin_token)
        if written.get("status") != "pass" or canonical.get("status") != "pass" or after != version:
            raise LifecycleError("Shared provider credential identity readback failed.")
        result.update(shared_secret_provider=shared, shared_kv_version_unchanged=True,
                      canonical_identity_verified=True, alias_identity_verified=True)
    return result


def verify(provider: str) -> dict[str, Any]:
    from connectors.core.contracts import ConnectorContext
    from connectors.core.openbao_secrets import (
        OpenBaoSecretResolver, IT_GLUE_WRITE_SHARED_MAPPINGS, IT_GLUE_WRITE_SHARED_FIELDS,
    )

    spec = base.PROVIDERS[provider]
    directory = Path(spec["credential_dir"])
    state = _credential_state(provider)
    if not state["artifacts_complete"]:
        raise LifecycleError("Provider AppRole artifacts are incomplete or inactive.")
    alias_options = {}
    if spec.get("shared_secret_provider"):
        if (provider != "it_glue_write"
                or spec["shared_secret_provider"] != "it_glue"
                or spec["secret_path"] != base.PROVIDERS["it_glue"]["secret_path"]
                or IT_GLUE_WRITE_SHARED_MAPPINGS != {spec["logical_name"]: spec["secret_path"]}):
            raise LifecycleError("Unreviewed shared provider credential alias.")
        alias_options = {"mappings": IT_GLUE_WRITE_SHARED_MAPPINGS,
                         "allowed_fields": IT_GLUE_WRITE_SHARED_FIELDS}
    resolver = OpenBaoSecretResolver(
        base_url=base.DEFAULT_ADDRESS,
        role_id_path=directory / "role-id",
        secret_id_path=directory / "secret-id",
        **alias_options,
    )
    context = ConnectorContext(
        correlation_id=f"provider-secret-verify-{provider}",
        principal_id="provider-secret-lifecycle",
        organization_id="aot",
        client_id=None,
        capability=f"{provider}.secret.verify",
        mode="observe",
    )
    values = dict(resolver.resolve(str(spec["logical_name"]), context))
    try:
        allowed = set(spec["fields"])
        required = set(spec.get("required_fields", spec["fields"]))
        present = set(values)
        if not required.issubset(present) or not present.issubset(allowed):
            raise LifecycleError("Provider secret field contract mismatch.")
        if any(not str(values[field]).strip() for field in required):
            raise LifecycleError("Provider secret required field is empty.")
        return {
            "provider": provider,
            "action": "verify",
            "runtime_access_active": True,
            "field_contract_valid": True,
            "secret_values_printed": False,
            "runtime_token_persisted": False,
            "status": "pass",
        }
    finally:
        values.clear()


def status(*, address: str, admin_token: str, provider: str) -> dict[str, Any]:
    spec = base.PROVIDERS[provider]
    state = _credential_state(provider)
    version = kv.current_version(address, str(spec["secret_path"]), admin_token)
    metadata = _metadata(provider) if state["metadata_present"] else {}
    return {
        "provider": provider,
        "action": "status",
        "logical_name": spec["logical_name"],
        "kv_version": version,
        "secret_present": version > 0,
        "runtime_access_active": bool(state["artifacts_complete"]),
        "approle_artifacts": state,
        "identity_expires_at_utc": metadata.get("expires_at_utc"),
        "secret_values_printed": False,
        "status": "pass",
    }


def create_or_update(
    *, address: str, admin_token: str, provider: str, action: str
) -> dict[str, Any]:
    try:
        base.require_secret_value_mutation_allowed(provider)
    except base.ProvisionError as exc:
        raise LifecycleError(str(exc)) from None
    current = kv.current_version(
        address,
        str(base.PROVIDERS[provider]["secret_path"]),
        admin_token,
    )
    if action == "create" and current != 0:
        raise LifecycleError("Provider secret already exists; use update.")
    if action == "update" and current == 0:
        raise LifecycleError("Provider secret does not exist; use create.")
    identity = base.configure_read_approle(
        address=address,
        admin_token=admin_token,
        provider=provider,
    )
    values = base.collect_values(provider)
    try:
        version = kv.write_provider_secret_cas(
            address=address,
            admin_token=admin_token,
            provider=provider,
            values=values,
        )
    finally:
        values.clear()
    return {
        "provider": provider,
        "action": action,
        "kv_version_written": version,
        "credential_dir": identity["credential_dir"],
        "runtime_authentication": "approle",
        "runtime_token_persisted": False,
        "secret_values_printed": False,
        "status": "pass",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Canonical lifecycle manager for governed provider secrets."
    )
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("provider", choices=sorted(base.PROVIDERS))
    parser.add_argument("--address", default=base.DEFAULT_ADDRESS)
    parser.add_argument("--admin-username", default=base.DEFAULT_ADMIN_USERNAME)
    parser.add_argument("--check-only", action="store_true")
    return parser


def _check_only(action: str, provider: str) -> dict[str, Any]:
    spec = base.PROVIDERS[provider]
    result = {
        "provider": provider,
        "action": action,
        "logical_name": spec["logical_name"],
        "secret_path": spec["secret_path"],
        "runtime_authentication": "approle",
        "kv_write_semantics": (
            "shared_secret_value_mutation_denied"
            if spec.get("shared_secret_provider") else "kv_v2_compare_and_set"
        ),
        "shared_secret_provider": spec.get("shared_secret_provider"),
        "deactivation_semantics": "revoke_runtime_identity_preserve_kv_history",
        "runtime_token_persisted": False,
        "network_contacted": False,
        "secret_entered": False,
        "status": "pass",
    }
    if action == "rotate-identity" and provider == "dnsfilter":
        result.update(status="denied", reason="governed_dnsfilter_recovery_required")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check_only:
        result = _check_only(args.action, args.provider)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["status"] == "pass" else 1
    if args.action == "rotate-identity" and args.provider == "dnsfilter":
        raise SystemExit("DENIED: DNSFilter identity rotation requires the governed recovery transaction.")
    if os.geteuid() != 0:
        raise SystemExit("DENIED: provider secret lifecycle operations must run as root")
    if args.action in {"create", "update"}:
        try:
            base.require_secret_value_mutation_allowed(args.provider)
        except base.ProvisionError as exc:
            raise SystemExit(f"DENIED: {exc}") from None
    if args.action == "verify":
        print(json.dumps(verify(args.provider), indent=2, sort_keys=True))
        return 0

    admin_password = getpass.getpass(f"OpenBao password for {args.admin_username}: ")
    admin_token: str | None = None
    try:
        admin_token = base.admin_login(args.address, args.admin_username, admin_password)
        admin_password = ""
        if args.action in {"create", "update"}:
            result = create_or_update(
                address=args.address,
                admin_token=admin_token,
                provider=args.provider,
                action=args.action,
            )
        elif args.action == "rotate-identity":
            result = rotate_identity(
                address=args.address, admin_token=admin_token, provider=args.provider
            )
        elif args.action == "deactivate":
            result = deactivate(
                address=args.address, admin_token=admin_token, provider=args.provider
            )
        elif args.action == "reactivate":
            result = reactivate(
                address=args.address, admin_token=admin_token, provider=args.provider
            )
        elif args.action == "status":
            result = status(
                address=args.address, admin_token=admin_token, provider=args.provider
            )
        else:
            raise LifecycleError("Unsupported lifecycle action.")
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (LifecycleError, base.ProvisionError) as exc:
        raise SystemExit(f"DENIED: {exc}") from exc
    finally:
        admin_password = ""
        if admin_token:
            try:
                base.revoke_admin_token(args.address, admin_token)
                print("[PASS] Temporary administrative token revoked.")
            except base.ProvisionError:
                print(
                    "[WARN] Temporary administrative token could not be revoked explicitly.",
                    file=sys.stderr,
                )


if __name__ == "__main__":
    raise SystemExit(main())
