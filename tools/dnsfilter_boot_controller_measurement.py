"""Source-only fixed-file measurement. No CLI, publisher or authorization.

This module is an isolated candidate, not an installed or trusted inspector.
An authenticated root-custodied caller, coordination lock and freshness-checked
receipt are required before its result could be used operationally.
"""

import hashlib
import os
import stat
from datetime import datetime, timezone

TARGET = "/usr/local/sbin/jason-boot-recovery"
_PARTS = ("usr", "local", "sbin", "jason-boot-recovery")
_MAX_BYTES = 1024 * 1024
_LIFECYCLE_PARTS = ("var", "lib", "jason", "runtime-secrets", "openbao", "identity-lifecycle-approle")


class InspectionDenied(PermissionError):
    pass


def _metadata(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
            st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _measure_from_directory(root_fd, parts, *, uid, gid, target_mode):
    """Internal seam for disposable tests; never a public path selector."""
    held = []
    directories = []
    try:
        directory = os.dup(root_fd)
        held.append(directory)
        for part in (None, *parts[:-1]):
            if part is not None:
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=directory)
                held.append(directory)
            st = os.fstat(directory)
            if (not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or st.st_gid != gid
                    or stat.S_IMODE(st.st_mode) & 0o022):
                raise InspectionDenied("untrusted directory")
            directories.append((directory, _metadata(st)))
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory)
        held.append(fd)
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != uid
                or before.st_gid != gid or stat.S_IMODE(before.st_mode) != target_mode
                or before.st_nlink != 1 or not 0 < before.st_size <= _MAX_BYTES):
            raise InspectionDenied("untrusted target")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_BYTES:
                raise InspectionDenied("target too large")
            digest.update(chunk)
        after = os.fstat(fd)
        pathname = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if (total != before.st_size or _metadata(before) != _metadata(after)
                or _metadata(after) != _metadata(pathname)):
            raise InspectionDenied("target changed during read")
        # Rewalk the fixed chain so a replaced directory is not accepted merely
        # because the original open descriptor still points at a detached tree.
        current = os.dup(root_fd)
        held.append(current)
        for index, part in enumerate((None, *parts[:-1])):
            if part is not None:
                current = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                  dir_fd=current)
                held.append(current)
            original_fd, original_meta = directories[index]
            if (_metadata(os.fstat(original_fd)) != original_meta
                    or _metadata(os.fstat(current)) != original_meta):
                raise InspectionDenied("directory changed during read")
        final_fd = os.fstat(fd)
        final_path = os.stat(parts[-1], dir_fd=current, follow_symlinks=False)
        if _metadata(final_fd) != _metadata(before) or _metadata(final_path) != _metadata(before):
            raise InspectionDenied("target changed during verification")
        return {"sha256": digest.hexdigest(), "size": total,
                "device": before.st_dev, "inode": before.st_ino,
                "uid": before.st_uid, "gid": before.st_gid,
                "mode": stat.S_IMODE(before.st_mode)}
    except InspectionDenied:
        raise
    except OSError as exc:
        raise InspectionDenied("inspection unavailable") from exc
    finally:
        for descriptor in reversed(held):
            os.close(descriptor)


def inspect_boot_controller():
    """Measure only the fixed controller; output is NOT an attested receipt."""
    if os.geteuid() != 0:
        raise InspectionDenied("root caller required")
    root = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        result = _measure_from_directory(root, _PARTS, uid=0, gid=0, target_mode=0o750)
    finally:
        os.close(root)
    return {"target": TARGET, "observed_at": datetime.now(timezone.utc).isoformat(),
            "attested": False, **result}


def _inspect_lifecycle_metadata_from_directory(root_fd, parts, *, uid, gid):
    """Check fixed identity file metadata without opening or reading credentials."""
    held = []
    directories = []
    try:
        current = os.dup(root_fd)
        held.append(current)
        for part in (None, *parts):
            if part is not None:
                current = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                held.append(current)
            st = os.fstat(current)
            if (not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or st.st_gid != gid
                    or stat.S_IMODE(st.st_mode) & 0o022):
                raise InspectionDenied("untrusted identity directory")
            directories.append(_metadata(st))
        if stat.S_IMODE(os.fstat(current).st_mode) != 0o700:
            raise InspectionDenied("identity directory protection invalid")
        files = []
        for name in ("role-id", "secret-id"):
            st = os.stat(name, dir_fd=current, follow_symlinks=False)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_gid != gid
                    or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1
                    or not 0 < st.st_size <= 4096):
                raise InspectionDenied("identity file protection invalid")
            files.append(_metadata(st))
        check = os.dup(root_fd)
        held.append(check)
        for index, part in enumerate((None, *parts)):
            if part is not None:
                check = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=check)
                held.append(check)
            if _metadata(os.fstat(check)) != directories[index]:
                raise InspectionDenied("identity directory changed during inspection")
        for index, name in enumerate(("role-id", "secret-id")):
            if _metadata(os.stat(name, dir_fd=check, follow_symlinks=False)) != files[index]:
                raise InspectionDenied("identity file changed during inspection")
        return {"identity_files_protected": True}
    except InspectionDenied:
        raise
    except OSError as exc:
        raise InspectionDenied("identity metadata unavailable") from exc
    finally:
        for descriptor in reversed(held):
            os.close(descriptor)


def inspect_lifecycle_identity_metadata():
    """Observe protection metadata only; this does not verify OpenBao authority."""
    if os.geteuid() != 0:
        raise InspectionDenied("root caller required")
    root = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        result = _inspect_lifecycle_metadata_from_directory(root, _LIFECYCLE_PARTS, uid=0, gid=0)
    finally:
        os.close(root)
    return {"observed_at": datetime.now(timezone.utc).isoformat(), "attested": False,
            "openbao_identity_verified": False, **result}
