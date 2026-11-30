"""Reusable, claim-gated publication of reviewed Root-owned JSON policies.

The native objective worker supplies independently verified signed claims,
its existing host lock, policy allowlist, audit writer, drift and peer readback.
This module has no command-line entrypoint and cannot mint approvals or
grant authority. A configuration change never creates provider permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import ctypes
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Callable, Mapping


class PolicyPublicationDenied(PermissionError):
    pass


def need(condition: bool, reason: str) -> None:
    if not condition:
        raise PolicyPublicationDenied("ROOT_JSON_PUBLICATION_" + reason)


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def canonical(value: Mapping) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode()


@dataclass(frozen=True)
class RegisteredPolicy:
    """Selected from independently pinned Root registration, not a request."""
    policy_id: str
    target: Path
    consumer: str
    maximum_bytes: int = 131072

    def __post_init__(self):
        protected_root = Path("/etc/jason-owner-release/coordinated-readback")
        need(self.target.parent == protected_root, "FIXED_ROOT_POLICY_DIRECTORY")
        need(bool(re.fullmatch(r"[a-z][a-z0-9._-]{2,95}", self.policy_id)),
             "POLICY_IDENTIFIER")
        need(isinstance(self.target, Path) and self.target.is_absolute()
             and ".." not in self.target.parts and not self.target.is_symlink(),
             "ABSOLUTE_REGISTERED_TARGET")
        need(bool(re.fullmatch(r"jason-[a-z0-9-]{1,80}", self.consumer)),
             "REGISTERED_CONSUMER")
        need(type(self.maximum_bytes) is int and 0 < self.maximum_bytes <= 131072,
             "MAXIMUM_BYTES")


@dataclass(frozen=True)
class ReviewedPolicy:
    registration: RegisteredPolicy
    manifest_sha256: str
    disabled: bytes
    enabled: bytes
    disabled_sha256: str
    enabled_sha256: str

    def validate(self, *, schema_validator: Callable[[dict], None]) -> None:
        need(all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x)
                 for x in (self.manifest_sha256, self.disabled_sha256,
                           self.enabled_sha256)), "EXACT_SHA256")
        for raw, expected, enabled in ((self.disabled, self.disabled_sha256, False),
                                        (self.enabled, self.enabled_sha256, True)):
            need(isinstance(raw, bytes) and 0 < len(raw) <=
                 self.registration.maximum_bytes and digest(raw) == expected,
                 "REVIEWED_POLICY_BYTES")
            try:
                doc = json.loads(raw)
                need(isinstance(doc, dict) and doc.get("enabled") is enabled,
                     "REVIEWED_STATE")
                schema_validator(doc)
            except (ValueError, TypeError, KeyError) as exc:
                raise PolicyPublicationDenied("ROOT_JSON_PUBLICATION_SCHEMA") from exc
        need(self.disabled_sha256 != self.enabled_sha256,
             "NO_OPERATION")


def _root_directory(path: Path) -> None:
    for part in (path, *path.parents):
        info = part.lstat()
        need(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
             and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
             "ROOT_CUSTODY")


def _verified_existing(path: Path, *, maximum: int) -> bytes | None:
    _root_directory(path.parent)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as source:
        info, link = os.fstat(source.fileno()), path.lstat()
        need(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(link.st_mode)
             and info.st_uid == info.st_gid == 0 and info.st_nlink == 1
             and stat.S_IMODE(info.st_mode) == 0o444
             and (info.st_dev, info.st_ino) == (link.st_dev, link.st_ino)
             and 0 < info.st_size <= maximum, "EXISTING_ROOT_FILE")
        result = source.read(maximum + 1)
        need(len(result) == info.st_size, "FILE_CHANGED")
        return result


def _rename_noreplace(source: str, destination: Path) -> None:
    """Linux RENAME_NOREPLACE keeps initial publish atomic without a hard-link window."""
    libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(libc, "renameat2", None)
    need(fn is not None, "ATOMIC_NOREPLACE_UNAVAILABLE")
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def _atomic_root_file(path: Path, *, before: bytes | None,
                      after: bytes, maximum: int) -> None:
    need(os.geteuid() == 0, "ROOT_ONLY")
    need(_verified_existing(path, maximum=maximum) == before,
         "BEFORE_IMAGE_CHANGED")
    _root_directory(path.parent)
    fd, temporary = tempfile.mkstemp(prefix=".reviewed-root-policy-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchown(output.fileno(), 0, 0)
            os.fchmod(output.fileno(), 0o444)
            output.write(after)
            output.flush()
            os.fsync(output.fileno())
        if before is None:
            _rename_noreplace(temporary, path)
        else:
            os.replace(temporary, path)
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        need(_verified_existing(path, maximum=maximum) == after,
             "ATOMIC_READBACK")
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def apply_reviewed_policy(
    plan: ReviewedPolicy,
    *,
    schema_validator: Callable[[dict], None],
    verify_signed_claim: Callable[[str], str],
    verify_admission: Callable[[], None],
    observe_services: Callable[[], Mapping],
    restart_one_consumer: Callable[[str], None],
    read_effective_policy_sha256: Callable[[str], str],
    write_immutable_intent: Callable[[str, str, Mapping], None],
    write_immutable_result: Callable[[str, str, Mapping], None],
) -> dict:
    """Call only while holding the canonical native host transaction lock.

    The claim verifier MUST check a real signed, unexpired, unconsumed Owner
    grant and bind its immutable action to the reviewed manifest SHA. Neither
    a chat instruction nor this module can bypass that independent verifier.
    The audit writer MUST reject duplicate scope/approval intents.
    """
    need(os.geteuid() == 0, "ROOT_ONLY")
    plan.validate(schema_validator=schema_validator)
    target = plan.registration.target
    before = _verified_existing(target, maximum=plan.registration.maximum_bytes)
    need(before is None, "INITIAL_INSTALL_NOT_EMPTY")
    verify_admission()
    original = dict(observe_services())
    need(plan.registration.consumer in original
         and original[plan.registration.consumer].get("healthy") is True,
         "RUNNING_CONSUMER")
    claim_id = verify_signed_claim(plan.manifest_sha256)
    need(isinstance(claim_id, str) and bool(re.fullmatch(r"[0-9a-f]{64}", claim_id)),
         "INDEPENDENT_EXACT_SIGNED_CLAIM")
    scope = digest(canonical({"policy_id": plan.registration.policy_id,
        "manifest_sha256": plan.manifest_sha256,
        "disabled_sha256": plan.disabled_sha256,
        "enabled_sha256": plan.enabled_sha256,
        "consumer": plan.registration.consumer,
        "target": str(target)}))
    write_immutable_intent(scope, claim_id, {
        "status": "intent", "manifest_sha256": plan.manifest_sha256,
        "before_sha256": None, "after_sha256": plan.enabled_sha256,
        "services": original,
    })
    attempted_install = False
    try:
        verify_admission()
        attempted_install = True
        _atomic_root_file(target, before=None, after=plan.disabled,
                          maximum=plan.registration.maximum_bytes)
        restart_one_consumer(plan.registration.consumer)
        observed = dict(observe_services())
        need(set(observed) == set(original), "SERVICE_SET_CHANGED")
        for name, info in original.items():
            current = observed[name]
            need(current.get("image") == info.get("image")
                 and current.get("id") == info.get("id")
                 and current.get("healthy") is True,
                 "PROTECTED_SERVICE_CHANGED")
        need(read_effective_policy_sha256(plan.registration.consumer)
             == plan.disabled_sha256, "DISABLED_CONSUMER_READBACK")
        verify_admission()
        _atomic_root_file(target, before=plan.disabled, after=plan.enabled,
                          maximum=plan.registration.maximum_bytes)
        verify_admission()
        need(_verified_existing(target, maximum=plan.registration.maximum_bytes)
             == plan.enabled, "ENABLED_READBACK")
        need(read_effective_policy_sha256(plan.registration.consumer)
             == plan.enabled_sha256, "EFFECTIVE_CONSUMER_READBACK")
        terminal = {"status": "activated_verified", "manifest_sha256":
                    plan.manifest_sha256, "policy_sha256": plan.enabled_sha256}
        write_immutable_result(scope, claim_id, terminal)
        return terminal
    except BaseException:
        if attempted_install:
            current = _verified_existing(target, maximum=plan.registration.maximum_bytes)
            if current == plan.enabled:
                _atomic_root_file(target, before=plan.enabled, after=plan.disabled,
                                  maximum=plan.registration.maximum_bytes)
            elif current not in (None, plan.disabled):
                raise PolicyPublicationDenied("ROOT_JSON_PUBLICATION_UNSAFE_RECOVERY")
            if current is not None:
                need(_verified_existing(target, maximum=plan.registration.maximum_bytes)
                     == plan.disabled, "FAILED_ROLLBACK_READBACK")
                write_immutable_result(scope, claim_id, {
                    "status": "disabled_rollback_verified",
                    "policy_sha256": plan.disabled_sha256})
        raise
