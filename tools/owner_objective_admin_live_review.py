"""Read-only host observation for the reviewed, exceptional anchor migration.

Not an installer, decision issuer, recovery command, or admitted Root entrypoint.
Run only after independent review and exact administrative custody of this file.
The observer closure is never selected, installed in an anchor generation, or
used to authorize itself. No candidate code is imported as the active anchor.
The only temporary writes are an isolated /run observer and the already
existing protected Git object's normal review fetch; both locks are retained
during observation. No system unit, provider, receipt, policy or selector write.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

BASE = "44b4e954626283db4ae31b5ef6f29d62a09d292b"
SOURCE = "45afc9eb6fc36da0816f0a0040e61f46a32261c8"
REVIEW = SOURCE  # installed attestor requires exact protected Main-push CI
CLOSURE_REVIEW = "56ee221f6175b78df170677a6c53d97d45c41fbb"
BOOT_HASH = "b16332b89fb35229ef73e7681354b7cd4b0c31c07368d602986da20cb58a3fe4"
BEFORE_HASH = "559254d767deb49135dffe4870dd476ff1c2aa59aa44afa6cfbf34012cab1884"
BASE_MAP = "16e86043bef34446269e25089dd174caab8a16df2b0c860ea3ece79b975ecc3b"
OBSERVER_MAP = "610fd0ab37b5a85ecd56dd9d05ba07177215baeb8e4f4050d09b07abcc805448"
FINAL_MAP = "c5109aa142c14bddd5f1c14c824aabee48dd9c1ade53b2df73feef493d1446f7"
PROJECTOR = "tools/owner_objective_prior_verifier.py"
PROJECTOR_HASH = "e4461ef162c23d0727718f9f7a6e9e527e0e9d3523e33dbce592ec4faaf44490"
ROOT = Path("/usr/local/lib/jason/owner-objective/anchor")
GENERATIONS = Path("/usr/local/lib/jason/owner-objective/anchor-generations")
CONTROL = Path("/etc/jason-owner-release")
NATIVE = Path("/usr/local/lib/jason/scoped-backport")
BOOTSTRAP = CONTROL / "owner-objective-maintenance-bootstrap.json"
SELECTOR = CONTROL / "owner-objective-maintenance-anchor.json"
ENTRY = "tools/owner_objective_maintenance_anchor.py"
PROBE = """
import json,sys
from pathlib import Path
sys.path[:0]=[sys.argv[1],'/usr/local/lib/jason/scoped-backport']
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools.owner_objective_anchor_successor import AnchorSuccessorHost
host=AnchorSuccessorHost(sys.argv[2],sys.argv[3])
cfg=json.loads(install.read(p.CONFIG,0,0o600))
print(json.dumps(dict(protected_files=host._protected(cfg),
    native=host.native_observation(),gates=host.gates()),sort_keys=True))
"""


def need(ok, code):
    if not ok:
        raise PermissionError("ADMIN_LIVE_REVIEW_" + code)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_map(files):
    return {name: digest(raw) for name, raw in sorted(files.items())}


def relative_path(name):
    p = Path(name)
    need(not p.is_absolute() and ".." not in p.parts and p.suffix == ".py"
         and p.parts[0] in ("tools", "implementation") and str(p) == name,
         "PATH")
    return p


def require_map(files, expected, count):
    need(len(files) == count and digest(canonical(file_map(files))) == expected,
         "INDEPENDENT_CLOSURE")
    for name, raw in files.items():
        relative_path(name)
        need(0 < len(raw) <= 1_000_000, "SOURCE_SIZE")
    need(sum(map(len, files.values())) <= 8_000_000, "CLOSURE_SIZE")


def root_directory(path):
    for p in (path, *path.parents):
        m = p.lstat()
        need(stat.S_ISDIR(m.st_mode) and m.st_uid == m.st_gid == 0 and
             not m.st_mode & 0o022, "ROOT_DIRECTORY")


def read_root(path, mode):
    root_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        m = os.fstat(f.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_uid == m.st_gid == 0 and
             m.st_nlink == 1 and stat.S_IMODE(m.st_mode) == mode,
             "ROOT_FILE")
        raw = f.read(1_000_001)
        need(len(raw) <= 1_000_000, "ROOT_FILE_SIZE")
        return raw


def verify_original_inventory(boot, before_pins):
    need(digest(boot) == BOOT_HASH and digest(before_pins) == BEFORE_HASH,
         "EXACT_ORIGINAL_PINS")
    b, a = json.loads(boot), json.loads(before_pins)
    need(b["source_sha"] == a["source_sha"] == BASE and
         a["generation_id"] == "bootstrap" and
         a["bootstrap_sha256"] == BOOT_HASH and
         b["files_sha256"] == a["files_sha256"], "ORIGINAL_IDENTITY")
    verify_tree(ROOT, b["files_sha256"], BASE_MAP, 45)


def check_original():
    boot, active = read_root(BOOTSTRAP, 0o400), read_root(SELECTOR, 0o400)
    verify_original_inventory(boot, active)
    return boot, active


def verify_tree(root, pins, expected, count):
    root_directory(root)
    actual_paths = list(root.rglob("*"))
    need(not any(p.is_symlink() for p in actual_paths), "FOREIGN_SYMLINK")
    need({str(p.relative_to(root)) for p in actual_paths if not p.is_dir()}
         == set(pins), "FOREIGN_CLOSURE")
    files = {name: read_root(root / relative_path(name), 0o444) for name in pins}
    require_map(files, expected, count)
    need(file_map(files) == pins, "FILE_PIN_CHANGED")


def exact_selector_pair(before_pins, after_pins, *, source=None):
    source = SOURCE if source is None else source
    need(isinstance(source, str) and re.fullmatch(r"[0-9a-f]{40}", source), "EXACT_SOURCE_SHA")
    before, after = json.loads(before_pins), json.loads(after_pins)
    fields = {"schema_version", "source_sha", "files_sha256", "admitted_actions",
              "generation_id", "bootstrap_sha256"}
    need(set(before) == set(after) == fields
         and before["schema_version"] == after["schema_version"] == "3.0"
         and before_pins == canonical(before) and after_pins == canonical(after),
         "CANONICAL_SELECTORS")
    need(isinstance(before["admitted_actions"], list)
         and before["admitted_actions"] == after["admitted_actions"],
         "EXACT_UNCHANGED_ACTIONS")
    need(digest(before_pins) == BEFORE_HASH
         and before["source_sha"] == BASE and before["generation_id"] == "bootstrap"
         and after["source_sha"] == source
         and isinstance(after["generation_id"], str)
         and re.fullmatch(re.escape(source) + r"-[0-9a-f]{24}", after["generation_id"])
         and len(after["files_sha256"]) == 46
         and digest(canonical(after["files_sha256"])) == FINAL_MAP
         and before["bootstrap_sha256"] == after["bootstrap_sha256"] == BOOT_HASH,
         "EXACT_ADMIN_SCOPE")
    return before, after


def observe_retained_generation(before_pins, after_pins, *, source=None):
    """Read-only cold custody observation for a future admitted recovery Host.

    Its exact selector pair must come from the independently authenticated
    original retained administrative intent, under BOTH existing locks. This
    does not authenticate that intent, issue a decision or confer authority.
    Never import the selected candidate or projection to inspect custody.
    No path argument, repair, cleanup or generic recovery command is provided.
    """
    _, after = exact_selector_pair(before_pins, after_pins, source=source)
    boot = read_root(BOOTSTRAP, 0o400)
    verify_original_inventory(boot, before_pins)
    active = read_root(SELECTOR, 0o400)
    need(active in (before_pins, after_pins), "FOREIGN_SELECTOR")
    root_directory(GENERATIONS)
    need(stat.S_IMODE(GENERATIONS.lstat().st_mode) == 0o755,
         "INDEPENDENT_GENERATION_DIRECTORY_REQUIRED")
    target = GENERATIONS / after["generation_id"]
    if not os.path.lexists(target):
        need(active == before_pins, "SELECTED_GENERATION_ABSENT")
        stage = "absent"
    else:
        verify_tree(target, after["files_sha256"], FINAL_MAP, 46)
        parents = {parent for name in after["files_sha256"]
                   for parent in (target / relative_path(name)).parents
                   if parent == target or target in parent.parents}
        actual_dirs = {target, *(p for p in target.rglob("*") if p.is_dir())}
        need(actual_dirs == parents, "FOREIGN_GENERATION_DIRECTORY")
        for directory in actual_dirs:
            root_directory(directory)
            need(stat.S_IMODE(directory.lstat().st_mode) == 0o755,
                 "GENERATION_DIRECTORY_MODE")
        stage = "exact"
    need(read_root(BOOTSTRAP, 0o400) == boot
         and read_root(SELECTOR, 0o400) == active, "RECOVERY_CUSTODY_CHANGED")
    return dict(selector="before" if active == before_pins else "after",
                staging=stage, generation_id=after["generation_id"],
                selected_pins_sha256=digest(active), authority_created=False)


def project_observer(install, *, source=None):
    # This exact protected-source, independently reviewed helper is data-only.
    # It cannot write, select, or authorize. Its resulting map independently
    # pins every projected byte before any observer import.
    source = SOURCE if source is None else source
    raw = install.git("show", source + ":" + PROJECTOR)
    need(digest(raw) == PROJECTOR_HASH, "PROJECTOR_CHANGED")
    ns = {"__name__": "_exact_readonly_projector"}
    exec(compile(raw, PROJECTOR, "exec"), ns)
    files = ns["project"](lambda rev, name: install.git("show", rev + ":" + name))
    require_map(files, OBSERVER_MAP, 45)
    return files


def observe(install, *, source=None, reviewed=None):
    source = SOURCE if source is None else source
    reviewed = REVIEW if reviewed is None else reviewed
    files = project_observer(install, source=source)
    root_directory(Path("/run"))
    with tempfile.TemporaryDirectory(prefix="jason-exact-admin-review-", dir="/run") as d:
        root = Path(d)
        for name, raw in sorted(files.items()):
            target = root / relative_path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(raw)
            target.chmod(0o444)
        verify_tree(root, file_map(files), OBSERVER_MAP, 45)
        process = subprocess.run(
            ["/usr/bin/python3", "-I", "-B", "-c", PROBE, str(root), source, reviewed],
            cwd="/", capture_output=True, timeout=240, check=False,
            env={"PATH": "/usr/bin:/bin:/usr/sbin", "HOME": "/root", "LANG": "C.UTF-8"})
        need(process.returncode == 0 and 0 < len(process.stdout) <= 8_000_000,
             "INDEPENDENT_NATIVE_OBSERVATION")
        verify_tree(root, file_map(files), OBSERVER_MAP, 45)
        result = json.loads(process.stdout)
    need(set(result) == {"protected_files", "native", "gates"} and
         isinstance(result["protected_files"], dict) and
         isinstance(result["native"], dict) and isinstance(result["gates"], dict),
         "OBSERVATION_SCHEMA")
    return result


def verify_executor_custody(p, successor, install):
    """Carry forward the existing native successor's service/directory gate."""
    unit = install.read(p.EXECUTOR_UNIT, 0, 0o644)
    need(unit.count(("ReadWritePaths=" + str(successor.GENERATIONS) + "\n").encode()) == 1
         and unit.count(("ExecStart=/usr/bin/python3 -I -B " + str(ROOT / ENTRY) + "\n").encode()) == 1
         and b"ProtectSystem=strict\n" in unit and b"Restart=on-failure\n" in unit,
         "INDEPENDENT_GENERATION_SERVICE_ADMISSION_REQUIRED")
    install.root_dir(successor.GENERATIONS)
    need(stat.S_IMODE(successor.GENERATIONS.lstat().st_mode) == 0o755,
         "INDEPENDENT_GENERATION_DIRECTORY_REQUIRED")
    return digest(unit)


def administrative_scope_fingerprint(*, before_pins, after_pins, owner_raw, cfg, evidence, source=None, reviewed=None):
    """Exact read-only administrative packet digest; not a native decision.

    The standalone Root observation runner must not import a separate
    review-branch helper to hash the packet. Keep this wire representation
    identical to Scope.fingerprint; the isolated conformance test compares
    them. Actual identity, policy, provenance and safety are checked by the
    surrounding installed verifiers before this function is called.
    """
    source = SOURCE if source is None else source
    reviewed = REVIEW if reviewed is None else reviewed
    exact_selector_pair(before_pins, after_pins, source=source)
    need(bool(cfg["tenant_id"]) and bool(cfg["owner_oid"]), "ADMIN_SCOPE_OWNER")
    return digest(canonical({
        "kind": "administrative_final_generation_admission_v1",
        "source_sha": source, "reviewed_sha": reviewed,
        "bootstrap_sha256": BOOT_HASH,
        "observer_map_sha256": OBSERVER_MAP, "final_map_sha256": FINAL_MAP,
        "protected_observation_sha256": digest(canonical(evidence)),
        "before_pins_sha256": digest(before_pins),
        "after_pins_sha256": digest(after_pins),
        "owner_policy_sha256": digest(owner_raw),
        "tenant": cfg["tenant_id"], "owner_oid": cfg["owner_oid"],
        "listener_before": "active", "observer_selected": False,
        "provider_writes": False,
    }))


def current_protected_source(install):
    """Resolve only the protected Main ref via the existing Root Git port.

    This selects no arbitrary caller SHA. The installed verifier still
    requires current protected-source history and Main-push CI, and the
    independently reviewed 46-file closure must remain byte-identical.
    """
    need(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
         "ISOLATED_ADMIN_REVIEW_REQUIRED")
    install.root_dir(install.REPO)
    need(install.git("remote", "get-url", "origin").strip() ==
         b"https://github.com/al-teamaot-com/jason.git", "EXACT_PROTECTED_ORIGIN")
    remote = install.git("ls-remote", "origin", "refs/heads/main").decode().split()
    need(len(remote) == 2 and remote[1] == "refs/heads/main"
         and re.fullmatch(r"[0-9a-f]{40}", remote[0]), "EXACT_PROTECTED_MAIN")
    source = remote[0]
    install.git("fetch", "--no-tags", "--no-write-fetch-head", "origin", source)
    need(install.git("ls-remote", "origin", "refs/heads/main").decode().split() == remote,
         "PROTECTED_MAIN_MOVED_DURING_FETCH")
    return source


def inspect_packet(*, local_current=False):
    """Return the observed scope internally; the standalone CLI prints only its summary."""
    need(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
         "ISOLATED_ADMIN_REVIEW_REQUIRED")
    boot, active = check_original()
    # Only after checking every original bootstrap byte independently, import
    # the existing installed trusted verifier.
    sys.path[:0] = [str(ROOT), str(NATIVE)]
    from tools import owner_objective_maintenance_anchor as anchor
    pins, p = anchor.verify_anchor()
    from tools import owner_objective_current_install as install
    from tools import owner_objective_anchor_successor as successor
    need(pins == json.loads(active) and not anchor.RECOVERY_ONLY,
         "SELECTED_VERIFIER")
    need(type(local_current) is bool, "EXACT_REVIEW_MODE")
    source = current_protected_source(install) if local_current else SOURCE
    reviewed = source if local_current else REVIEW
    host = install.Host(p, source, reviewed)
    with anchor.exclusive(p), host.lock():
        need(check_original() == (boot, active), "ORIGINAL_CHANGED")
        need(not os.path.lexists(p.ANCHOR_HANDOFF) and
             install.state(p.UNITS[0]) == "inactive" and
             install.state(p.UNITS[1]) == "active", "NATIVE_BUSY_OR_UNAVAILABLE")
        executor_pin = verify_executor_custody(p, successor, install)
        cfg, _, _ = anchor.context(p, pins)
        anchor.verify_review_source(p, source, reviewed)
        install.git("merge-base", "--is-ancestor", BASE, source)
        _, names = successor.source_declarations(install.git("show", source + ":" + ENTRY))
        final = {name: install.git("show", source + ":" + name) for name in names}
        require_map(final, FINAL_MAP, 46)
        need(all(raw == install.git("show", CLOSURE_REVIEW + ":" + name)
                 for name, raw in final.items()), "EXACT_INDEPENDENT_CLOSURE_REVIEW")
        evidence = observe(install, source=source, reviewed=reviewed)
        need(evidence["gates"] == host.gates(), "GATES_CHANGED")
        need(evidence["protected_files"].get(str(p.EXECUTOR_UNIT)) == executor_pin,
             "EXECUTOR_OBSERVATION_CHANGED")
        generation = successor.generation_id_for(source, reviewed, active, final, evidence)
        target = successor.GENERATIONS / generation
        need(not os.path.lexists(target), "GENERATION_ALREADY_PRESENT")
        owner_raw = install.read(p.OWNER_POLICY, 0, 0o444)
        native_raw = install.read(p.CONFIG, 0, 0o600)
        need(json.loads(native_raw) == cfg, "OWNER_REGISTRATION_CHANGED")
        plan = successor.build_plan(source_sha=source, reviewed_sha=reviewed,
            before_pins=active, bootstrap_pins=boot, owner_policy=owner_raw,
            native_config=native_raw, source=final,
            staged_before={name: None for name in names}, evidence=evidence)
        need(plan.target == target and check_original() == (boot, active),
             "PLAN_OR_ORIGINAL_CHANGED")
        need(verify_executor_custody(p, successor, install) == executor_pin,
             "EXECUTOR_CUSTODY_CHANGED")
        need(not os.path.lexists(p.ANCHOR_HANDOFF) and
             install.state(p.UNITS[0]) == "inactive" and
             install.state(p.UNITS[1]) == "active", "NATIVE_BUSY_OR_UNAVAILABLE")
        administrative_digest = administrative_scope_fingerprint(
            before_pins=active, after_pins=plan.after_pins, owner_raw=owner_raw,
            cfg=cfg, evidence=evidence, source=source, reviewed=reviewed)
        # Print only scope fingerprints and sanitized copies of the selector
        # identity. The evidence is observed but does not grant authority.
        summary = dict(status="read_only_live_review", execution_eligible=False,
            source_sha=source, reviewed_sha=reviewed, closure_review_sha=CLOSURE_REVIEW,
            bootstrap_sha256=BOOT_HASH, before_pins_sha256=BEFORE_HASH,
            after_pins_sha256=digest(plan.after_pins),
            observer_map_sha256=OBSERVER_MAP, final_map_sha256=FINAL_MAP,
            observed_protected_sha256=digest(canonical(evidence)),
            native_review_scope_sha256=plan.digest, generation_id=generation,
            administrative_scope_sha256=administrative_digest,
            owner_policy_sha256=digest(owner_raw), listener_before="active",
            original_selector_preserved=True, provider_writes=False,
            native_receipt_issued=False, authority_created=False)
        packet = dict(source_sha=source, reviewed_sha=reviewed,
            bootstrap_sha256=BOOT_HASH, observer_map_sha256=OBSERVER_MAP,
            final_map_sha256=FINAL_MAP, protected_observation_sha256=digest(canonical(evidence)),
            before_pins=active, after_pins=plan.after_pins, tenant=cfg["tenant_id"],
            owner_oid=cfg["owner_oid"], owner_policy_sha256=digest(owner_raw), listener_before="active")
        return summary, packet


def inspect():
    return inspect_packet()[0]


if __name__ == "__main__":
    # No alternate command, arbitrary path, caller payload, install or recovery.
    need(len(sys.argv) == 1, "NO_ARGUMENTS")
    print(json.dumps(inspect(), sort_keys=True))

