#!/usr/bin/env python3
"""Native, separately enrolled Root anchor-pins rotation; no generic Root writer.

Installed independently of the trust anchor being updated. Source review,
exact owner approval, transaction, and rollback are distinct authorization
layers. Never run production writes from a developer checkout.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ANCHOR = Path("/usr/local/lib/jason/owner-objective/anchor")
PINS = Path("/etc/jason-owner-release/owner-objective-maintenance-anchor.json")
ENTRY = Path("/usr/local/lib/jason/root-anchor-rotation/tools/owner_objective_anchor_rotation.py")
TRUST = Path("/etc/jason-owner-release/root-anchor-rotation-trust.json")
LEDGER = Path("/var/lib/jason-owner-release/root-anchor-rotation")
LISTENER = "jason-owner-objective-executor.path"
WORKER = "jason-owner-objective-executor.service"
ACTION = "ROTATE-EXACT-ROOT-ANCHOR-CLOSURE"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
# These modules define the immutable source/Root recovery trust boundary.
# Rotating their bytes would make recovery itself depend on newly installed
# code and therefore requires a separately reviewed trust-anchor migration.
PROTECTED_VERIFIER_FILES = frozenset({
    "tools/owner_objective_maintenance_anchor.py",
    "tools/owner_objective_current_install_plan.py",
    "tools/owner_objective_root_worker.py",
    "tools/pmv4_teams_objective_admission.py",
    "tools/pmv4_teams_objective_store.py",
})


class RotationDenied(PermissionError):
    pass


def need(ok: bool, code: str) -> None:
    if not ok:
        raise RotationDenied("ROOT_ANCHOR_ROTATION_" + code)


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def root_file(path: Path, *, mode: int, size: int = 2_000_000) -> bytes:
    need(path.is_absolute(), "PATH_NOT_ABSOLUTE")
    for parent in path.parents:
        meta = parent.lstat()
        need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
             and not meta.st_mode & 0o022 and not parent.is_symlink(), "DIRECTORY_CUSTODY")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        meta, link = os.fstat(stream.fileno()), path.lstat()
        need(stat.S_ISREG(meta.st_mode) and stat.S_ISREG(link.st_mode)
             and meta.st_uid == meta.st_gid == 0 and meta.st_nlink == 1
             and stat.S_IMODE(meta.st_mode) == mode
             and (meta.st_dev, meta.st_ino) == (link.st_dev, link.st_ino)
             and 1 <= meta.st_size <= size, "ROOT_FILE_IDENTITY")
        raw = stream.read(size + 1)
    need(len(raw) == meta.st_size, "ROOT_FILE_CHANGED")
    return raw


def verify_enrolled_entry() -> dict:
    need(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode
         and Path(__file__).resolve() == ENTRY, "UNTRUSTED_ENTRYPOINT")
    doc = json.loads(root_file(TRUST, mode=0o400))
    need(set(doc) == {"schema_version", "action", "entry_sha256", "anchor",
                      "pins", "ledger", "listener", "worker"}
         and doc["schema_version"] == "1.0" and doc["action"] == ACTION
         and doc["anchor"] == str(ANCHOR) and doc["pins"] == str(PINS)
         and doc["ledger"] == str(LEDGER) and doc["listener"] == LISTENER
         and doc["worker"] == WORKER
         and HEX64.fullmatch(doc["entry_sha256"]) is not None, "UNTRUSTED_POLICY")
    need(digest(root_file(ENTRY, mode=0o444, size=500_000)) == doc["entry_sha256"],
         "ENTRY_DIGEST_CHANGED")
    return doc


@dataclass(frozen=True)
class Image:
    path: Path
    before: bytes
    after: bytes
    mode: int
    def scope(self) -> dict:
        return {"path": str(self.path), "before_sha256": digest(self.before),
                "after_sha256": digest(self.after), "uid": 0, "gid": 0,
                "mode": oct(self.mode)}


@dataclass(frozen=True)
class Plan:
    before_source: str
    candidate_source: str
    images: tuple[Image, ...]
    anchor_file_count: int
    reviewed_main_source: str
    def scope(self) -> dict:
        return {
            "action": ACTION, "source_before": self.before_source,
            "source_after": self.candidate_source,
            "reviewed_main_source": self.reviewed_main_source,
            "root_targets": [item.scope() for item in self.images],
            "root_anchor_file_count": self.anchor_file_count,
            "effects": "rotate-only-current-pinned-anchor-closure",
            "new_files_allowed": False,
            "new_capabilities_or_grants_allowed": False,
            "production_application_mutations_allowed": False,
            "breaker_mutations_allowed": False,
            "automatic_retry_budget_reset_allowed": False,
            "standing_authority": False,
        }
    @property
    def scope_sha256(self) -> str:
        return digest(canonical(self.scope()))


def build_plan(pins: dict, candidate: str, names: tuple[str, ...],
               source_bytes, installed_bytes, *, reviewed: str | None = None) -> Plan:
    """Derive every writable path from existing pinned anchor closure."""
    need(HEX40.fullmatch(candidate) is not None, "CANDIDATE_FORMAT")
    reviewed = candidate if reviewed is None else reviewed
    need(HEX40.fullmatch(reviewed) is not None, "REVIEWED_FORMAT")
    need(set(pins) == {"schema_version", "source_sha", "files_sha256"}
         and pins["schema_version"] == "1.0"
         and HEX40.fullmatch(pins["source_sha"]) is not None
         and set(pins["files_sha256"]) == set(names)
         and len(names) == len(set(names)) and 1 <= len(names) <= 32,
         "EXISTING_PIN_CLOSURE")
    after_hashes = {}
    changes = []
    for name in sorted(names):
        rel = Path(name)
        need(not rel.is_absolute() and ".." not in rel.parts
             and rel.parts[0] in ("tools", "implementation")
             and rel.suffix == ".py"
             and HEX64.fullmatch(pins["files_sha256"][name]) is not None,
             "PINNED_PATH")
        before = installed_bytes(ANCHOR / rel, 0o444)
        need(digest(before) == pins["files_sha256"][name], "PIN_CHANGED")
        after = source_bytes(candidate, name)
        need(isinstance(after, bytes) and 0 < len(after) <= 2_000_000,
             "SOURCE_FILE_SIZE")
        compile(after, name, "exec")  # reject malformed source before any mutation
        after_hashes[name] = digest(after)
        if before != after:
            need(name not in PROTECTED_VERIFIER_FILES,
                 "INDEPENDENT_TRUST_VERIFIER_CHANGE_REQUIRES_NEW_ENROLLMENT")
            changes.append(Image(ANCHOR / rel, before, after, 0o444))
    need(changes, "NO_SOURCE_CHANGE")
    before_doc = installed_bytes(PINS, 0o400)
    before_pins = json.loads(before_doc)
    need(before_pins == pins, "PIN_RECORD_CHANGED")
    after_doc = canonical({"schema_version": "1.0", "source_sha": candidate,
                           "files_sha256": after_hashes})
    need(before_doc != after_doc, "NO_PIN_CHANGE")
    changes.append(Image(PINS, before_doc, after_doc, 0o400))
    return Plan(pins["source_sha"], candidate, tuple(changes), len(names), reviewed)


def check_images(plan: Plan, installed_bytes) -> None:
    need(1 <= len(plan.images) <= plan.anchor_file_count + 1
         and plan.images[-1].path == PINS
         and len({x.path for x in plan.images}) == len(plan.images),
         "IMAGE_CLOSURE")
    for x in plan.images:
        need(x.path == PINS or
             (x.path.is_relative_to(ANCHOR) and x.path.suffix == ".py"),
             "TARGET_OUTSIDE_ANCHOR")
        need(x.mode == (0o400 if x.path == PINS else 0o444),
             "TARGET_MODE")
        need(installed_bytes(x.path, x.mode) == x.before, "BEFORE_CHANGED")


def root_sync(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def create_once(path: Path, data: bytes, *, mode: int = 0o400) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), mode)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        root_sync(path.parent)
    except BaseException:
        raise


def replace_image(image: Image, *, rollback: bool, read_exact=root_file) -> None:
    """Atomic single-file replacement; all-file consistency is journaled."""
    old, new = ((image.after, image.before) if rollback
                else (image.before, image.after))
    present = read_exact(image.path, mode=image.mode)
    need(present == old, "REPLACEMENT_PRECONDITION")
    fd, temp = tempfile.mkstemp(prefix=".jason-root-anchor-", dir=image.path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), image.mode)
            os.fchown(output.fileno(), 0, 0)
            output.write(new)
            output.flush()
            os.fsync(output.fileno())
        # Fail closed if another actor changed the image between staging and swap.
        need(read_exact(image.path, mode=image.mode) == old,
             "REPLACEMENT_RACED")
        os.replace(temp, image.path)
        root_sync(image.path.parent)
        need(read_exact(image.path, mode=image.mode) == new,
             "REPLACEMENT_READBACK")
    finally:
        if os.path.lexists(temp): os.unlink(temp)


def audit_intent(plan: Plan, owner_oid: str, root_ledger: Path = LEDGER,
                 *, listener_before: str) -> Path:
    need(root_ledger.is_absolute(), "LEDGER_ROOT")
    # The installed fixed entrypoint has already verified Root custody.
    root_ledger.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = root_ledger.lstat()
    need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
         and stat.S_IMODE(meta.st_mode) == 0o700, "LEDGER_CUSTODY")
    need(listener_before in ("active", "inactive"), "LISTENER_BEFORE")
    path = root_ledger / (plan.scope_sha256 + ".intent.json")
    data = {"scope": plan.scope(), "scope_sha256": plan.scope_sha256,
            "listener_before": listener_before,
            "owner_oid": owner_oid,
            "authenticated_at": datetime.now(timezone.utc).isoformat(),
            "images": [
                {"path": str(x.path), "mode": oct(x.mode),
                 "before": base64.b64encode(x.before).decode(),
                 "after": base64.b64encode(x.after).decode()}
                for x in plan.images],
            "source": "existing_owner_identity_and_native_source_verifier",
            "phase": "intent_before_any_root_mutation"}
    create_once(path, canonical(data))
    return path


def verify_intent(path: Path, scope: str, *, allowed_images: tuple[Image, ...]) -> dict:
    obj = json.loads(root_file(path, mode=0o400, size=16_000_000))
    need(obj["scope_sha256"] == scope and digest(canonical(obj["scope"])) == scope,
         "JOURNAL_SCOPE")
    need(obj["scope"]["action"] == ACTION, "JOURNAL_ACTION")
    rows = obj["images"]
    need(len(rows) == len(allowed_images), "JOURNAL_IMAGES")
    for row, image in zip(rows, allowed_images):
        need(row["path"] == str(image.path) and row["mode"] == oct(image.mode)
             and base64.b64decode(row["before"], validate=True) == image.before
             and base64.b64decode(row["after"], validate=True) == image.after,
             "JOURNAL_IMAGE_DRIFT")
    return obj


def rotate_images(plan: Plan, *, replace=replace_image, read_exact=root_file,
                  verify_new, verify_old) -> str:
    """Transaction body: restore every candidate image after a failed write.

    Root listener must already be paused and intent must already be durable.
    This helper never changes grants, containers, breaker, or protected policy.
    """
    completed = []
    try:
        for img in plan.images:
            replace(img, rollback=False)
            completed.append(img)
        verify_new()
        return "verified"
    except BaseException:
        # Restore only known originals/candidates. Unknown bytes are a hard
        # integrity incident; never overwrite unrelated file state.
        bad = []
        for img in reversed(plan.images):
            try:
                existing = read_exact(img.path, mode=img.mode)
                if existing == img.after:
                    replace(img, rollback=True)
                else:
                    need(existing == img.before, "UNKNOWN_IMAGE_DURING_ROLLBACK")
            except BaseException as err:
                bad.append((str(img.path), type(err).__name__))
        if bad:
            raise RotationDenied("ROOT_ANCHOR_ROTATION_ROLLBACK_UNVERIFIED:"+repr(bad))
        verify_old()
        raise


def ensure_ledger() -> None:
    # Every ancestor is Root-owned; no private state beneath a user-owned path.
    for parent in LEDGER.parents:
        meta = parent.lstat()
        need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
             and not meta.st_mode & 0o022, "LEDGER_PARENT_CUSTODY")
    LEDGER.mkdir(mode=0o700, exist_ok=True)
    meta = LEDGER.lstat()
    need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
         and stat.S_IMODE(meta.st_mode) == 0o700
         and not LEDGER.is_symlink(), "LEDGER_CUSTODY")


def exclusive_rotation():
    """The independent updater cannot run two rotations concurrently."""
    from contextlib import contextmanager
    @contextmanager
    def held():
        ensure_ledger()
        fd = os.open(LEDGER / "rotation.lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            st = os.fstat(fd)
            need(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0
                 and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600,
                 "ROTATION_LOCK_CUSTODY")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    return held()


def systemctl(command: str, unit: str) -> str:
    need(command in ("stop", "start", "is-active", "show"),
         "SYSTEMCTL_COMMAND")
    need(unit in (LISTENER, WORKER), "SYSTEMCTL_UNIT")
    args = (["/usr/bin/systemctl", "show", unit, "-p", "ActiveState", "--value"]
            if command in ("is-active", "show")
            else ["/usr/bin/systemctl", command, unit])
    row = subprocess.run(args, cwd="/", capture_output=True,
                         timeout=25, check=True)
    return row.stdout.decode().strip()


def root_ledger_result(plan: Plan, *, status: str, detail: str = "") -> str:
    need(status in ("verified", "rolled_back_verified",
                    "interrupted_rollback_verified", "rollback_unverified"),
         "RESULT_STATUS")
    row = {"scope_sha256": plan.scope_sha256, "scope": plan.scope(),
           "status": status, "detail": detail[:320],
           "at": datetime.now(timezone.utc).isoformat()}
    raw = canonical(row)
    create_once(LEDGER / (plan.scope_sha256 + ".result.json"), raw)
    return digest(raw)


def restore_known_images(plan: Plan, *, read_exact=root_file,
                         replace=replace_image, verify_old) -> None:
    errors = []
    for image in reversed(plan.images):
        try:
            current = read_exact(image.path, mode=image.mode)
            if current == image.after:
                replace(image, rollback=True)
            else:
                need(current == image.before, "FOREIGN_IMAGE_AT_ROLLBACK")
        except BaseException as error:
            errors.append((str(image.path), type(error).__name__))
    need(not errors, "ROLLBACK_UNVERIFIED:"+repr(errors))
    verify_old()


def maintenance_transaction(plan: Plan, owner_oid: str, *,
                            installed_bytes, verify_new, verify_old,
                            control=systemctl,
                            replace=replace_image) -> dict:
    """Execute only inside independent pinned Root updater + exact Owner sign-in.

    Production control path is paused only after immutable authorized intent.
    Any failure restores exact originals and the listener, or fails closed.
    """
    with exclusive_rotation():
        intent = LEDGER / (plan.scope_sha256 + ".intent.json")
        result = LEDGER / (plan.scope_sha256 + ".result.json")
        need(not os.path.lexists(intent) and not os.path.lexists(result),
             "SCOPE_ALREADY_USED")
        check_images(plan, installed_bytes)
        old_listener = control("is-active", LISTENER)
        need(old_listener in ("active", "inactive"), "LISTENER_UNKNOWN")
        need(control("is-active", WORKER) == "inactive",
             "NATIVE_EXECUTOR_ACTIVE")
        audit_intent(plan, owner_oid, listener_before=old_listener)
        verify_intent(intent, plan.scope_sha256, allowed_images=plan.images)
        status = None
        problem = ""
        try:
            if old_listener == "active":
                control("stop", LISTENER)
            need(control("is-active", LISTENER) == "inactive"
                 and control("is-active", WORKER) == "inactive",
                 "NATIVE_EXECUTOR_NOT_QUIESCED")
            # The caller holds the existing anchor.exclusive(...) lock, in
            # addition to the independent single-rotation ledger lock.
            rotate_images(plan, replace=replace, read_exact=installed_bytes,
                          verify_new=verify_new, verify_old=verify_old)
            if old_listener == "active":
                control("start", LISTENER)
            need(control("is-active", LISTENER) == old_listener
                 and control("is-active", WORKER) == "inactive",
                 "LISTENER_READBACK")
            verify_new()
            status = "verified"
        except BaseException as error:
            problem = type(error).__name__ + ":" + str(error)[:220]
            try:
                restore_known_images(plan, read_exact=installed_bytes,
                                     replace=replace, verify_old=verify_old)
                if old_listener == "active":
                    control("start", LISTENER)
                need(control("is-active", LISTENER) == old_listener,
                     "LISTENER_RECOVERY_FAILED")
                status = "rolled_back_verified"
            except BaseException as recovery:
                status = "rollback_unverified"
                problem += ";RECOVERY:" + type(recovery).__name__ + ":" + str(recovery)[:120]
        if status == "rollback_unverified":
            # Preserve an unresolved intent for a separately governed native
            # recovery, rather than falsely terminating an uncertain rollback.
            incident = canonical({"status": status, "scope_sha256": plan.scope_sha256,
                                  "detail": problem, "at": datetime.now(timezone.utc).isoformat()})
            create_once(LEDGER / (plan.scope_sha256 + ".incident.json"), incident)
            raise RotationDenied("ROOT_ANCHOR_ROTATION_ROLLBACK_UNVERIFIED")
        receipt = root_ledger_result(plan, status=status, detail=problem)
        need(status == "verified", "PRODUCTION_ROTATION_FAILED:"+status)
        return {"status": status, "scope_sha256": plan.scope_sha256,
                "result_sha256": receipt}


def recover_interrupted(plan: Plan, *,
                        installed_bytes, replace=replace_image,
                        verify_old, control=systemctl) -> str:
    """No new release attempt: restore only a previously approved intent."""
    with exclusive_rotation():
        intent = LEDGER / (plan.scope_sha256 + ".intent.json")
        result = LEDGER / (plan.scope_sha256 + ".result.json")
        need(os.path.lexists(intent) and not os.path.lexists(result),
             "NO_UNRESOLVED_NATIVE_INTENT")
        retained = verify_intent(intent, plan.scope_sha256, allowed_images=plan.images)
        prior_listener = retained["listener_before"]
        need(prior_listener in ("active", "inactive"), "RETENTION_LISTENER_IDENTITY")
        need(control("is-active", WORKER) == "inactive",
             "EXECUTOR_ACTIVE_ON_RECOVERY")
        was_active = control("is-active", LISTENER) == "active"
        if was_active: control("stop", LISTENER)
        try:
            restore_known_images(plan, read_exact=installed_bytes,
                                 replace=replace, verify_old=verify_old)
            if prior_listener == "active":
                control("start", LISTENER)
            need(control("is-active", LISTENER) == prior_listener,
                 "LISTENER_NOT_RESTORED")
            return root_ledger_result(plan, status="interrupted_rollback_verified")
        except BaseException:
            # Keep the native listener paused until a Root-reviewed recovery
            # is possible. Do not overwrite an unknown third-party mutation.
            raise RotationDenied("ROOT_ANCHOR_ROTATION_RECOVERY_INTEGRITY")


def run_cli(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Governed immutable Root anchor rotation")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args(argv)
    need(not (args.inspect and args.recover), "INCOMPATIBLE_MODES")
    verify_enrolled_entry()
    need(HEX40.fullmatch(args.candidate) is not None
         and HEX64.fullmatch(args.scope) is not None, "CLI_ARGS")
    # The independently trusted previously installed anchor owns Source/Git,
    # signed native owner identity, and approved production release controls.
    sys.path[:0] = [str(ANCHOR), "/usr/local/lib/jason/scoped-backport"]
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_current_install as install
    from tools import owner_objective_current_install_plan as policy
    from tools.scoped_backport_four_unit_drift_reconcile import owner_sign_in
    if args.recover:
        # An interrupted rotation can invalidate the old all-file hash,
        # so reconstruct the exact old source and target closure from the
        # immutable Root intent, not from a potentially half-updated pin file.
        ensure_ledger()
        intent_path = LEDGER / (args.scope + ".intent.json")
        raw = json.loads(root_file(intent_path, mode=0o400, size=16_000_000))
        scope = raw["scope"]
        need(digest(canonical(scope)) == args.scope and
             scope["action"] == ACTION and
             scope["source_after"] == args.candidate and
             not os.path.lexists(LEDGER / (args.scope + ".result.json")),
             "RECOVERY_INTENT_SCOPE")
        images = []
        for row in raw["images"]:
            path = Path(row["path"])
            mode = int(row["mode"], 8)
            need(path == PINS or
                 (path.is_relative_to(ANCHOR) and path.suffix == ".py"),
                 "RECOVERY_TARGET_NOT_ANCHOR")
            images.append(Image(path, base64.b64decode(row["before"], validate=True),
                                base64.b64decode(row["after"], validate=True), mode))
        plan = Plan(scope["source_before"], scope["source_after"], tuple(images),
                    scope["root_anchor_file_count"], scope["reviewed_main_source"])
        need(plan.scope_sha256 == args.scope, "RECOVERY_SCOPE_CHANGED")
        def read_current(path, mode):
            return root_file(path, mode=mode)
        def verify_prior():
            doc = json.loads(root_file(PINS, mode=0o400))
            need(doc["source_sha"] == plan.before_source,
                 "RESTORED_OLD_PIN_SOURCE")
            from tools import owner_objective_maintenance_anchor as installed_anchor
            installed_anchor.verify_anchor()
        from tools import owner_objective_current_install_plan as installed_policy
        from tools import owner_objective_maintenance_anchor as installed_anchor
        with installed_anchor.exclusive(installed_policy):
            receipt = recover_interrupted(plan, installed_bytes=read_current,
                                          verify_old=verify_prior)
        print(json.dumps({"status": "interrupted_rollback_verified",
                          "result_sha256": receipt}), flush=True)
        return
    pins, configured = anchor.verify_anchor()
    need(configured.ANCHOR == ANCHOR and configured.ANCHOR_CONFIG == PINS,
         "NATIVE_POLICY_CONFLICT")
    anchor.verify_review_source(configured, args.candidate, args.candidate)
    def source_at(candidate, filename):
        return install.git("show", candidate + ":" + filename)
    def current(path, mode):
        return root_file(path, mode=mode)
    plan = build_plan(pins, args.candidate, tuple(configured.ANCHOR_FILES),
                      source_at, current)
    need(plan.scope_sha256 == args.scope, "EXACT_OWNER_SCOPE")
    print(json.dumps({"status": "source_reviewed_anchor_rotation_preflight",
                      "scope_sha256": plan.scope_sha256,
                      "scope": plan.scope()}, sort_keys=True), flush=True)
    if args.inspect: return
    need(sys.stdin.isatty() and sys.stdout.isatty(), "INTERACTIVE_OWNER_REQUIRED")
    actor = owner_sign_in()
    need(actor == configured.OWNER_OID, "OWNER_IDENTITY")
    need(input("Type " + ACTION + " " + args.scope + " to approve this exact rotation: ").strip()
         == ACTION + " " + args.scope, "OWNER_EXACT_ACTION")
    # Source and every before-image are checked again after sign-in.
    anchor.verify_review_source(configured, args.candidate, args.candidate)
    pins_after, _ = anchor.verify_anchor()
    need(pins_after == pins, "PIN_DRIFT_AFTER_AUTH")
    check_images(plan, current)
    def verify_new():
        installed, _ = anchor.verify_anchor()
        need(installed["source_sha"] == args.candidate, "ROTATED_SOURCE")
        need(root_file(PINS, mode=0o400) == plan.images[-1].after,
             "ROTATED_PIN_READBACK")
        # Independent fixed Root entry; verify fresh imports rather than
        # trusting the currently cached pre-rotation code.
        result = subprocess.run(
            ["/usr/bin/python3", "-I", "-B",
             str(ANCHOR / "tools/owner_objective_maintenance_anchor.py"),
             "--verify-only"], cwd="/", capture_output=True, timeout=120)
        need(result.returncode == 0, "INDEPENDENT_ANCHOR_READBACK")
    def verify_old():
        installed, _ = anchor.verify_anchor()
        need(installed == pins, "ROLLBACK_ANCHOR_MISMATCH")
    with anchor.exclusive(configured):
        result = maintenance_transaction(plan, actor, installed_bytes=current,
                                         verify_new=verify_new,
                                         verify_old=verify_old)
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    run_cli()
