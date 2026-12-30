"""Root entry for exact coordinated-controller maintenance.

Run from a sealed, root-owned source bundle after protected-main review.
Apply requires an independently issued signed decision for this maintenance
scope. The entry point does not issue approvals or promote a release.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
from hashlib import sha256
import json
from hashlib import sha256
import os
import re
from pathlib import Path
import subprocess
import sys

# Isolated interpreter; trust neither the caller's PYTHONPATH nor their cwd.
NATIVE = Path("/usr/local/lib/jason/scoped-backport")
if __name__ == "__main__":
    bundle = Path(__file__).absolute().parents[1]
    for path in (Path(__file__), bundle / "tools", bundle, *bundle.parents):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise SystemExit("CONTROLLER_UPGRADE_UNTRUSTED_SOURCE_BUNDLE")
    if os.geteuid() != 0 or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("CONTROLLER_UPGRADE_REQUIRES_ISOLATED_ROOT")
    sys.path[:0] = [str(NATIVE), str(bundle)]

from implementation.kernel.signed_owner_release import read_pinned_root_owner_public_key
from implementation.kernel.signed_owner_release_v2 import (
    read_retired_release_policy,
    require_normal_deployment_enabled,
    verify_exact_owner_release,
)
from tools import scoped_backport_coordinated_host as live
from tools import scoped_backport_coordinated_root as dispatcher
from tools import scoped_backport_controller_upgrade as upgrade
from tools.scoped_backport_four_unit_drift_reconcile import (
    atomic_exact_root_file, release_operator_uid,
    require_ci_green, restore_attempted_root_files,
)
from tools.scoped_backport_release import deny, digest, require_hash, require_sha

LEDGER = live.PRIVATE / "controller-maintenance"
REQUEST = "jason-scoped-backport-requests.service"
RECOVERY = "jason-scoped-backport-recovery.service"
TRIGGERS = ("jason-scoped-backport-requests.path", "jason-scoped-backport-recovery.timer")
SOURCE = "tools/scoped_backport_coordinated_host.py"
VERIFY_ENTRY = Path("/usr/local/lib/jason/owner-objective/trusted/tools/scoped_backport_controller_upgrade_root.py")
HELPER_SOURCE = "tools/deploy_live_container.py"


def source_for(scope):
    if scope["action"] == upgrade.HELPER_ACTION:
        return HELPER_SOURCE
    if scope["action"] != upgrade.ACTION:
        deny("CONTROLLER_UPGRADE_TARGET")
    return SOURCE


BUNDLE_FILES = (
    "tools/scoped_backport_controller_upgrade_root.py",
    "tools/scoped_backport_controller_upgrade.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
)


def git(*args: str) -> bytes:
    return subprocess.run(
        ["/usr/bin/git", "-C", str(live.REPO), "-c", "core.hooksPath=/dev/null", *args],
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"},
        check=True, capture_output=True, timeout=30,
    ).stdout


def verified_source(installer: str, reviewed: str, candidate: str, rollback: str) -> None:
    for revision in (installer, reviewed, candidate, rollback):
        require_sha(revision, "CONTROLLER_UPGRADE_SOURCE")
    live.trusted_directory(live.REPO)
    if git("remote", "get-url", "origin").strip() != b"https://github.com/al-teamaot-com/jason.git":
        deny("CONTROLLER_UPGRADE_ORIGIN")
    remote = git("ls-remote", "origin", "refs/heads/main").decode().split()
    if len(remote) != 2 or remote[1] != "refs/heads/main":
        deny("CONTROLLER_UPGRADE_PROTECTED_MAIN")
    require_sha(remote[0], "CONTROLLER_UPGRADE_PROTECTED_MAIN")
    git("merge-base", "--is-ancestor", installer, remote[0])
    git("merge-base", "--is-ancestor", candidate, installer)
    git("merge-base", "--is-ancestor", rollback, candidate)
    if git("rev-parse", installer + "^{tree}") != git("rev-parse", reviewed + "^{tree}"):
        deny("CONTROLLER_UPGRADE_REVIEWED_TREE_MISMATCH")
    require_ci_green(reviewed)
    source = Path(__file__).absolute().parents[1]
    for name in BUNDLE_FILES:
        if live.trusted_bytes(source / name) != git("show", installer + ":" + name):
            deny("CONTROLLER_UPGRADE_INSTALLER_BYTES_CHANGED")


def verify_installer_module_origins():
    """Native-first imports must not shadow the admitted maintenance helpers."""
    bundle = Path(__file__).absolute().parents[1]
    for name in ("tools.scoped_backport_controller_upgrade",
                 "tools.scoped_backport_four_unit_drift_reconcile"):
        module = sys.modules.get(name)
        expected = bundle / (name.replace(".", "/") + ".py")
        if module is None or Path(module.__file__).absolute() != expected:
            deny("CONTROLLER_UPGRADE_INSTALLER_MODULE_ORIGIN")


def verified_teams_source(installer: str, reviewed: str, candidate: str, rollback: str, *, historical=False, helper=False, closure_schema=None) -> None:
    """Separate the installed trust anchor from each later exact reviewed repair.

    No new source can execute as Root. The existing installed helpers remain
    byte-pinned to their activation source; the candidate is data for the
    fixed maintenance transaction, independently admitted from protected main.
    The legacy bearer installer retains its original stricter admission.
    """
    if (helper and closure_schema is not None) or closure_schema not in (None, upgrade.DEPENDENCY_CLOSURE):
        deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
    if closure_schema is not None:
        verify_installer_module_origins()
    for revision in (installer, reviewed, candidate, rollback):
        require_sha(revision, "CONTROLLER_UPGRADE_SOURCE")
    live.trusted_directory(live.REPO)
    if git("remote", "get-url", "origin").strip() != b"https://github.com/al-teamaot-com/jason.git":
        deny("CONTROLLER_UPGRADE_ORIGIN")
    git("merge-base", "--is-ancestor", rollback, candidate)
    if git("rev-parse", candidate + "^{tree}") != git("rev-parse", reviewed + "^{tree}"):
        deny("CONTROLLER_UPGRADE_REVIEWED_TREE_MISMATCH")
    # Historical readback or rollback is bound to an existing Root intent;
    # it must remain possible during a GitHub outage or a subsequent edit.
    # Never use this mode for a new mutation or issuance.
    if not historical:
        remote = git("ls-remote", "origin", "refs/heads/main").decode().split()
        if len(remote) != 2 or remote[1] != "refs/heads/main":
            deny("CONTROLLER_UPGRADE_PROTECTED_MAIN")
        require_sha(remote[0], "CONTROLLER_UPGRADE_PROTECTED_MAIN")
        git("merge-base", "--is-ancestor", installer, remote[0])
        git("merge-base", "--is-ancestor", candidate, remote[0])
        paths = tuple(upgrade.CLOSURE_SOURCES.values()) if closure_schema else (HELPER_SOURCE if helper else SOURCE,)
        if git("log", "-m", "--format=", "--name-only", candidate + ".." + remote[0], "--", *paths).strip():
            deny("CONTROLLER_UPGRADE_REVIEWED_SOURCE_CHANGED")
        require_ci_green(reviewed)
    source = Path(__file__).absolute().parents[1]
    for name in BUNDLE_FILES:
        if live.trusted_bytes(source / name) != git("show", installer + ":" + name):
            deny("CONTROLLER_UPGRADE_INSTALLER_BYTES_CHANGED")


def verify_successful_predecessor(manifest, journal):
    # The native readback includes authenticated post-boot identity repairs.
    # It independently checks current container IDs, health, host and policy.
    current = live.readback.verify_live()
    original = live.readback.validate(journal["proposed_readback"])
    if (not current or journal.get("mutation_attempted") is not True
            or current["release_id"] != manifest["release_id"]
            or current["manifest_sha256"] != digest(manifest)
            or current["scope_sha256"] != manifest["scope_sha256"]
            or current["release_policy_sha256"] != manifest["release_policy_sha256"]
            or {k:v for k,v in current.items() if k != "components"} !=
               {k:v for k,v in original.items() if k != "components"}):
        deny("CONTROLLER_UPGRADE_VERIFIED_RELEASE_MISMATCH")
    expected = journal.get("candidate_configs", journal["original_configs"])
    targets = {target["name"] for target in manifest["targets"]}
    protected = journal["protected_before"]
    protected_names = set(manifest["protected_services"])
    components = set(current["components"])
    if (set(expected) != targets or set(journal["original_configs"]) != targets
            or set(protected) != protected_names or targets & protected_names
            or not targets <= components or not components <= targets | protected_names):
        deny("CONTROLLER_UPGRADE_COMPONENT_SET")
    for name, row in current["components"].items():
        prior = original["components"][name]
        item = live.required_container(name)
        if name in targets:
            configuration = expected[name]
        else:
            # Unchanged coordinated peers have their own protected snapshot,
            # not a target candidate fingerprint. Retain exact original image
            # and ID evidence; a current ID may only come from verified root
            # readback (including an authenticated post-boot reconciliation).
            peer = protected[name]
            if (peer["id"] != prior["container_id"] or peer["image"] != prior["image_id"]
                    or peer["running"] is not True or peer["status"] != "running"
                    or peer["oom"] is True):
                deny("CONTROLLER_UPGRADE_PROTECTED_PEER_EVIDENCE")
            configuration = peer["configuration_sha256"]
        if (row["revision"] != prior["revision"] or row["image_id"] != prior["image_id"]
                or item["Id"] != row["container_id"]
                or live.config_fingerprint(item) != configuration):
            deny("CONTROLLER_UPGRADE_COMPONENT_DRIFT")


def terminal_offer():
    host, manifest, _ = dispatcher.load_installed()
    # A maintenance preflight can inspect the prior transaction, never run it.
    path = host._journal_path(manifest)
    if manifest["schema_version"] != "3.0" or not os.path.lexists(path):
        deny("CONTROLLER_UPGRADE_ACTIVE_RELEASE")
    require_normal_deployment_enabled(live.FREEZE.parent, manifest["release_policy_sha256"])
    journal = live.root_json(path)
    if (journal.get("release_id") != manifest["release_id"]
            or journal.get("manifest_sha256") != digest(manifest)
            or journal.get("scope_sha256") != manifest["scope_sha256"]):
        deny("CONTROLLER_UPGRADE_PRIOR_SCOPE_MISMATCH")
    if journal.get("outcome") == "production_components_verified":
        verify_successful_predecessor(manifest, journal)
    elif journal.get("outcome") != "rollback_verified":
        deny("CONTROLLER_UPGRADE_UNRESOLVED_PREDECESSOR")
    if any((dispatcher.AUTH / "requests").glob("*.json")):
        deny("CONTROLLER_UPGRADE_PENDING_REQUESTS")
    return host, manifest


def _prior_decision(prior, journal):
    """Historical evidence only. Never consume or reissue a decision."""
    aid = journal.get("approval_id")
    if journal.get("authority_kind") == "verified_original_teams_plan":
        ref = journal.get("teams_claim")
        if (not isinstance(aid, str) or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", aid)
                or journal.get("teams_claim_consumed") is not True
                or not isinstance(ref, dict) or ref.get("approval_id") != aid):
            deny("CONTROLLER_UPGRADE_PRIOR_TEAMS")
        from tools import owner_objective_root_worker as worker
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        store = RootObjectiveStore()
        folder = store._plan(aid)
        if not (folder / "root-plan.lock").is_file():
            deny("CONTROLLER_UPGRADE_PRIOR_LOCK")
        config = json.loads(worker.root_read(worker.CONFIG, 0o600))
        auth, machines = worker.gateway_verifier(config, worker.verify_code_closure(config))
        signed = store._read(folder / "verified-decision.json")["signed_envelope"]
        claim, result = store.historical_native_claim(approval_id=aid, step_index=ref["step_index"],
            signed_envelope=signed, authenticator=auth, allowed_machine_identities=machines)
        if (not result or result["status"] != "verified"
                or live.co.teams_reference(claim, capability=live.co.TEAMS_RELEASE_CAPABILITY,
                    arguments=live.co.teams_release_arguments(prior)) != ref):
            deny("CONTROLLER_UPGRADE_PRIOR_TEAMS_RESULT")
        return
    if (any(k in journal for k in ("authority_kind", "teams_claim", "teams_claim_consumed"))
            or not isinstance(aid, str) or not live.APPROVAL.fullmatch(aid)):
        deny("CONTROLLER_UPGRADE_PRIOR_AUTHORITY")
    live.trusted_directory(consumption_path(aid).parent)
    live.root_directory(consumption_path(aid).parent)
    receipt = live.root_json(consumption_path(aid), max_size=4096)
    if (receipt.get("schema_version") != "2.0" or receipt.get("one_use") is not True
            or receipt.get("approval_id") != aid or receipt.get("release_id") != prior["release_id"]):
        deny("CONTROLLER_UPGRADE_PRIOR_CONSUMPTION")
    folder = dispatcher.AUTH / "owner-approvals"
    uid = release_operator_uid()
    info = folder.lstat()
    if folder.is_symlink() or not folder.is_dir() or info.st_uid != uid or info.st_mode & 0o077:
        deny("CONTROLLER_UPGRADE_PRIOR_DIRECTORY")
    envelope = json.loads(live.exact_file(folder / (prior["release_id"] + ".json"),
                                          uid=uid, mode=0o600, max_size=32768))
    if (envelope.get("release_id") != prior["release_id"] or envelope.get("candidate_sha") != prior["candidate_sha"]
            or envelope.get("manifest_sha256") != digest(prior)
            or envelope.get("standing_authority") is not prior["standing_authority"]
            or envelope.get("provider_mutations_approved") is not False
            or not isinstance(envelope.get("signed_owner_proof"), dict)):
        deny("CONTROLLER_UPGRADE_PRIOR_ENVELOPE")
    signed = verify_exact_owner_release(envelope["signed_owner_proof"],
        public_key=read_pinned_root_owner_public_key(live.TRUST_KEY),
        expected_candidate_sha=prior["candidate_sha"], expected_rollback_sha=prior["rollback_sha"],
        expected_release_id=prior["release_id"], expected_scope_sha256=prior["scope_sha256"],
        expected_manifest_sha256=digest(prior), expected_release_policy_sha256=prior["release_policy_sha256"],
        at=datetime.fromisoformat(receipt["consumed_at"]))
    if signed["approval_id"] != aid:
        deny("CONTROLLER_UPGRADE_PRIOR_DECISION")


def _require_idle_release():
    """Check release plans only. The maintenance claim can hold its own lock."""
    from tools.pmv4_teams_objective_admission import timestamp
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    store = RootObjectiveStore()
    now = datetime.now(timezone.utc)
    for path in store.root.iterdir():
        if not path.name.startswith("planapproval-"):
            continue
        enrollment = store._read(store._plan(path.name) / "enrollment.json")
        steps = enrollment["material"]["requests"]
        if enrollment.get("approval_id") != path.name or not isinstance(steps, list) or not steps:
            deny("CONTROLLER_UPGRADE_PLAN_IDENTITY")
        if not any(step["capability_name"] == live.co.TEAMS_RELEASE_CAPABILITY
                   or step["arguments"].get("component_id") == live.co.TEAMS_RELEASE_COMPONENT
                   for step in steps):
            continue
        if not (path / "root-plan.lock").is_file():
            deny("CONTROLLER_UPGRADE_RELEASE_LOCK")
        state = store.status(approval_id=path.name)["state"]
        if state in ("verified_complete", "verified_not_started", "verified_rolled_back"):
            continue
        if (any(path.glob("claim-*.json")) or (state != "revoked"
                and now < timestamp(enrollment["material"]["scope"]["expires_at"]))):
            deny("CONTROLLER_UPGRADE_PENDING_RELEASE_PLAN")


def _historical_helper_baseline(host, m, profile, path, current):
    """A completed original transaction followed by exact administrator receipts.
    No native promotion or staged/unsigned fallback may consume this evidence.
    """
    from tools import owner_objective_root_worker as worker
    require_normal_deployment_enabled(live.FREEZE.parent, m["release_policy_sha256"])
    offer = live.active_staged_offer()
    if (m["schema_version"] != "3.0" or not offer or offer["manifest"] != m
            or offer["profile"] != profile or offer["review_source_sha"] != host.active_review_sha
            or current["release_policy_sha256"] != m["release_policy_sha256"]):
        deny("CONTROLLER_UPGRADE_HISTORY_OFFER")
    live.trusted_directory(path.parent)
    live.root_directory(path.parent)
    raw = worker.root_read(path, 0o600, maximum=16384)
    journal = live.root_json(path)
    if (json.loads(raw) != journal or journal.get("release_id") != m["release_id"]
            or journal.get("manifest_sha256") != digest(m) or journal.get("scope_sha256") != m["scope_sha256"]
            or journal.get("outcome") != "production_components_verified"
            or journal.get("mutation_attempted") is not True):
        deny("CONTROLLER_UPGRADE_HISTORY_JOURNAL")
    history = worker.verified_maintenance_history(m["release_id"], sha256(raw).hexdigest(), current)
    _prior_decision(m, journal)
    _require_idle_release()
    peers = {}
    for name, component in current["components"].items():
        snapshot = live.peer_snapshot(live.required_container(name), name)
        if (snapshot["id"] != component["container_id"] or snapshot["image"] != component["image_id"]
                or snapshot["running"] is not True or snapshot["oom"] is not False):
            deny("CONTROLLER_UPGRADE_HISTORY_COMPONENT")
        peers[name] = snapshot
    requests = dispatcher.AUTH / "requests"
    if (requests.is_symlink() or any(p.suffix == ".json" for p in requests.iterdir())
            or live.active_staged_offer() != offer or live.readback.verify_live() != current):
        deny("CONTROLLER_UPGRADE_HISTORY_BUSY_OR_CHANGED")
    return host, m, dict(prior_release_id=current["release_id"], offer_sha256=digest(offer),
                         administrator_history_sha256=history, readback_sha256=digest(current),
                         peer_snapshot_sha256=digest(peers))


def _history_peer_snapshot(current):
    peers = {}
    for service, component in current["components"].items():
        snapshot = live.peer_snapshot(live.required_container(service), service)
        if (snapshot["id"] != component["container_id"] or snapshot["image"] != component["image_id"]
                or snapshot["running"] is not True or snapshot["oom"] is not False):
            deny("CONTROLLER_UPGRADE_HISTORY_COMPONENT")
        peers[service] = snapshot
    return peers


def review_baseline(*, helper=False, closure_schema=None):
    """An unsigned stage admits only the helper or exact pinned historical closure."""
    if (helper and closure_schema is not None) or closure_schema not in (None, upgrade.DEPENDENCY_CLOSURE):
        deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
    if not helper and closure_schema is None:
        return (*terminal_offer(), None)
    host, m, profile = dispatcher.load_installed()
    path = host._journal_path(m)
    if os.path.lexists(path):
        from tools import owner_objective_root_worker as worker
        current = live.readback.verify_live()
        if helper and current and worker.maintenance_pair(m["release_id"], current["release_id"]):
            return _historical_helper_baseline(host, m, profile, path, current)
        # Never fall back from a failed journal check to staged admission.
        return (*terminal_offer(), None)
    offer = live.active_staged_offer()
    if (m["schema_version"] != "3.0" or not offer or offer["manifest"] != m
            or offer["profile"] != profile or offer["review_source_sha"] != host.active_review_sha):
        deny("CONTROLLER_UPGRADE_STAGE_CHANGED")
    require_normal_deployment_enabled(live.FREEZE.parent, m["release_policy_sha256"])
    live.trusted_directory(path.parent)
    live.root_directory(path.parent)
    host.deny_unresolved_attempt(m)
    current = live.readback.verify_live()
    if (not current or current["release_id"] == m["release_id"]
            or current.get("release_policy_sha256") != m["release_policy_sha256"]):
        deny("CONTROLLER_UPGRADE_STAGE_BASELINE")
    # Ordinary helper admission still requires the exact live native receipt.
    # The fixed dependency closure may consume only the previously reviewed
    # administrator lineage, not a different or caller-selected receipt.
    history = None
    if closure_schema is not None:
        from tools import owner_objective_root_worker as worker
        predecessor = worker.maintenance_history_predecessor(current)
    else:
        predecessor = current["release_id"]
    name = predecessor + ".json"
    live.trusted_directory(live.PRIVATE / "offers")
    live.root_directory(live.PRIVATE / "offers")
    if not (live.PRIVATE / "offers" / name).is_file() or not (path.parent / name).is_file():
        deny("CONTROLLER_UPGRADE_LIVE_RECEIPT_REQUIRED")
    prior = live.validate_staged_offer(live.root_json(
        live.PRIVATE / "offers" / name, max_size=2_000_000))["manifest"]
    journal = live.root_json(path.parent / name)
    if (journal.get("schema_version") != "2.0"
            or prior["release_policy_sha256"] != current["release_policy_sha256"]
            or prior["release_id"] != predecessor or journal.get("release_id") != prior["release_id"]
            or journal.get("manifest_sha256") != digest(prior)
            or journal.get("scope_sha256") != prior["scope_sha256"]
            or journal.get("outcome") != "production_components_verified"):
        deny("CONTROLLER_UPGRADE_PRIOR_RECEIPT")
    _prior_decision(prior, journal)
    if closure_schema is not None:
        raw = worker.root_read(path.parent / name, 0o600, maximum=16384)
        if json.loads(raw) != journal or journal.get("mutation_attempted") is not True:
            deny("CONTROLLER_UPGRADE_PRIOR_RECEIPT")
        history = worker.verified_maintenance_history(predecessor, sha256(raw).hexdigest(), current)
    else:
        verify_successful_predecessor(prior, journal)
    for target in m["targets"]:
        service = target["name"]
        item = live.required_container(service)
        live.assert_healthy(item, service)
        if (not live.exact_original(item, target)
                or current["components"][service] != dict(container_id=target["rollback_container_id"],
                    revision=target["rollback_revision"], image_id=target["rollback_image"])
                or live.inspect_container(host._rollback_name(service, m)) is not None):
            deny("CONTROLLER_UPGRADE_ORIGINAL_CHANGED")
    peers = _history_peer_snapshot(current) if history is not None else {}
    _require_idle_release()
    requests = dispatcher.AUTH / "requests"
    approvals = dispatcher.AUTH / "owner-approvals"
    if (requests.is_symlink() or approvals.is_symlink() or not approvals.is_dir()
            or any(p.suffix == ".json" for p in requests.iterdir())
            or os.path.lexists(approvals / path.name) or os.path.lexists(path)
            or live.active_staged_offer() != offer or live.readback.verify_live() != current):
        deny("CONTROLLER_UPGRADE_STAGE_BUSY_OR_CHANGED")
    baseline = dict(prior_release_id=current["release_id"], offer_sha256=digest(offer),
                    receipt_sha256=digest(journal), readback_sha256=digest(current))
    if history is not None:
        baseline.update(administrator_history_sha256=history, peer_snapshot_sha256=digest(peers))
    return host, m, baseline


def maintenance_scope(plan, installer, reviewed, manifest, staged=None):
    mode = read_retired_release_policy()
    if mode is None:
        deny("CONTROLLER_UPGRADE_NORMAL_POLICY_REQUIRED")
    require_normal_deployment_enabled(live.FREEZE.parent, mode)
    scope = dict(plan.scope(), installer_sha=installer, reviewed_sha=reviewed,
                 prior_release_id=manifest["release_id"], release_policy_sha256=mode)
    if staged is not None:
        active = live.active_staged_offer()
        permitted = (scope["action"] == upgrade.HELPER_ACTION or
                     (scope["action"] == upgrade.ACTION and plan.closure_schema == upgrade.DEPENDENCY_CLOSURE
                      and set(staged) == {"prior_release_id", "offer_sha256", "receipt_sha256", "readback_sha256",
                                          "administrator_history_sha256", "peer_snapshot_sha256"}))
        if (not permitted or not active or active["manifest"] != manifest
                or digest(active) != staged["offer_sha256"] or mode != manifest["release_policy_sha256"]):
            deny("CONTROLLER_UPGRADE_STAGED_SCOPE")
        scope.update(prior_release_id=staged["prior_release_id"], staged_baseline=staged)
    # A declaration selects a finite reviewed case; it cannot authorize its own
    # code. The complete controller before/after images must also match the
    # independently installed contract's artifact pins.
    if scope["action"] == upgrade.ACTION and plan.closure_schema is None:
        before = activation_descriptor(plan.rollback_sha)
        after = activation_descriptor(plan.candidate_sha)
        known_after = any(scope["files"][0]["after_sha256"] == target
                          for _, target in upgrade.IT_GLUE_CONTROLLER_TRANSITIONS)
        if before != after or known_after:
            # Protected main may already contain the inert descriptor. Its
            # unchanged presence is not activation; exact ordered host pins,
            # scope disclosure and original Teams claim remain mandatory.
            if after != upgrade.IT_GLUE_ACTIVATION_SHA256 or before not in (None, after):
                deny("CONTROLLER_ACTIVATION_SOURCE_DENIED")
            scope.update(maintenance_case=upgrade.IT_GLUE_ACTIVATION_CASE,
                         activation_descriptor_sha256=after)
    upgrade.activation_extension(scope)
    return scope


def activation_descriptor(revision: str) -> str | None:
    """Read only the fixed immutable source declaration; no checkout or stage."""
    path = upgrade.IT_GLUE_ACTIVATION_SOURCE
    entry = git("ls-tree", "-z", revision, "--", path)
    if not entry:
        return None
    if (len(entry) > 1024 or re.fullmatch(rb"100644 blob [0-9a-f]{40}\t"
            + re.escape(path.encode()) + rb"\x00", entry) is None):
        deny("CONTROLLER_ACTIVATION_SOURCE_INVENTORY")
    raw = git("show", revision + ":" + path)
    if not 0 < len(raw) <= 4096:
        deny("CONTROLLER_ACTIVATION_SOURCE_SIZE")
    return sha256(raw).hexdigest()


def state(unit: str) -> str:
    return live.run("systemctl", "show", unit, "-p", "ActiveState",
                    "--value", timeout=12).stdout.decode().strip()


def set_triggers(command: str) -> None:
    live.run("systemctl", command, *TRIGGERS, timeout=45)
    expected = "active" if command == "start" else "inactive"
    if any(state(unit) != expected for unit in TRIGGERS):
        deny("CONTROLLER_UPGRADE_TRIGGER_STATE")


def check_workers() -> None:
    if state(REQUEST) not in ("failed", "inactive") or state(RECOVERY) != "inactive":
        deny("CONTROLLER_UPGRADE_WORKER_NOT_QUIESCENT")


def fresh_installed_report(*, maintenance_scope=None):
    """Read installed bytes in a fresh isolated process, never a caller path.

    A running worker can still hold the former native module after the exact
    transaction. It must not substitute that cached reader for the new closure.
    """
    if Path(__file__).absolute() != VERIFY_ENTRY:
        deny("CONTROLLER_UPGRADE_FIXED_VERIFY_ENTRY")
    live.trusted_bytes(VERIFY_ENTRY)
    command = ["/usr/bin/python3", "-I", "-B", str(VERIFY_ENTRY), "--verify-installed"]
    if maintenance_scope is not None:
        require_hash(maintenance_scope, "CONTROLLER_UPGRADE_SCOPE")
        command += ["--maintenance-scope", maintenance_scope]
    result = subprocess.run(command, env={"PATH": "/usr/bin:/bin"},
                            check=True, capture_output=True, timeout=120)
    if len(result.stdout) > 4096:
        deny("CONTROLLER_UPGRADE_FRESH_READBACK")
    record = json.loads(result.stdout)
    if not isinstance(record, dict):
        deny("CONTROLLER_UPGRADE_FRESH_READBACK")
    return record


def installed_policy_report():
    policy = live.verify_installed_policy()
    if policy["per_release_review_required"] is not True:
        deny("CONTROLLER_UPGRADE_POLICY_READBACK")
    return {"status": "controller_installed_policy_verified",
            "policy_sha256": sha256(live.exact_file(live.POLICY, uid=0, mode=0o600)).hexdigest()}


def verify_files(plan: upgrade.Upgrade, rolled_back: bool, *, fresh=True) -> None:
    for item in plan.files:
        expected = item.before if rolled_back else item.after
        if expected is None:
            live.trusted_directory(item.path.parent)
            if os.path.lexists(item.path):
                deny("CONTROLLER_UPGRADE_FILE_READBACK")
        elif live.exact_file(item.path, uid=0, mode=item.mode) != expected:
            deny("CONTROLLER_UPGRADE_FILE_READBACK")
    if plan.closure_schema == upgrade.DEPENDENCY_CLOSURE and fresh:
        expected_policy = plan.files[-1].before if rolled_back else plan.files[-1].after
        if fresh_installed_report() != {
                "status": "controller_installed_policy_verified",
                "policy_sha256": sha256(expected_policy).hexdigest()}:
            deny("CONTROLLER_UPGRADE_POLICY_READBACK")
    else:
        installed_policy_report()


def make_plan(candidate: str, rollback: str, *, helper=False) -> upgrade.Upgrade:
    live.verify_installed_policy()
    source, path = (HELPER_SOURCE, live.NATIVE) if helper else (SOURCE, live.INSTALLED)
    if helper and live.trusted_bytes(live.FILES["native_projection"]) != git(
            "show", candidate + ":tools/pmv4_mcp_projection.py"):
        deny("CONTROLLER_UPGRADE_PROJECTION_MISMATCH")
    return upgrade.plan_upgrade(
        candidate, rollback, live.exact_file(path, uid=0, mode=0o444),
        git("show", rollback + ":" + source), git("show", candidate + ":" + source),
        live.exact_file(live.POLICY, uid=0, mode=0o600), helper=helper,
    )


def make_dependency_plan(candidate: str, rollback: str) -> upgrade.Upgrade:
    live.verify_installed_policy()
    installed_policy = live.exact_file(live.POLICY, uid=0, mode=0o600)
    policy = json.loads(installed_policy)
    installed = {}
    for key, name in upgrade.CLOSURE_SOURCES.items():
        path = NATIVE / name
        if key in upgrade.DEPENDENCY_SOURCES and key not in policy["file_sha256"]:
            live.trusted_directory(path.parent)
            if os.path.lexists(path):
                deny("CONTROLLER_UPGRADE_UNPINNED_DEPENDENCY")
            installed[key] = None
        else:
            installed[key] = live.exact_file(path, uid=0, mode=0o444)
    return upgrade.plan_dependency_upgrade(candidate, rollback, installed,
        {key: git("show", rollback + ":" + name) for key, name in upgrade.CLOSURE_SOURCES.items()
         if installed[key] is not None},
        {key: git("show", candidate + ":" + name) for key, name in upgrade.CLOSURE_SOURCES.items()},
        installed_policy)


def make_supported_plan(candidate: str, rollback: str) -> upgrade.Upgrade:
    """Select executable maintenance from fixed installed/candidate bytes only."""
    live.verify_installed_policy()
    policy = json.loads(live.exact_file(live.POLICY, uid=0, mode=0o600))
    coordinator = upgrade.CLOSURE_SOURCES["coordinator"]
    if live.exact_file(NATIVE / coordinator, uid=0, mode=0o444) != git("show", candidate + ":" + coordinator):
        return make_dependency_plan(candidate, rollback)
    if set(upgrade.DEPENDENCY_SOURCES) <= set(policy["file_sha256"]):
        for key, name in upgrade.DEPENDENCY_SOURCES.items():
            if live.exact_file(NATIVE / name, uid=0, mode=0o444) != git("show", candidate + ":" + name):
                return make_dependency_plan(candidate, rollback)
    else:
        # A historical host-only repair may predate the new fixed closure.
        # Its original two-file contract does not acquire missing source files.
        names = set(git("ls-tree", "-r", "--name-only", candidate, "--",
                        *upgrade.DEPENDENCY_SOURCES.values()).decode().splitlines())
        if names == set(upgrade.DEPENDENCY_SOURCES.values()):
            return make_dependency_plan(candidate, rollback)
    return make_plan(candidate, rollback)


def plan_for_scope(scope):
    if source_for(scope) == HELPER_SOURCE:
        if "closure_schema" in scope:
            deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
        return make_plan(scope["candidate_sha"], scope["rollback_sha"], helper=True)
    if "closure_schema" not in scope:
        return make_plan(scope["candidate_sha"], scope["rollback_sha"])
    if scope["closure_schema"] != upgrade.DEPENDENCY_CLOSURE:
        deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
    return make_dependency_plan(scope["candidate_sha"], scope["rollback_sha"])


def retained_plan(scope, before_images):
    """Reconstruct the original exact file contract, never today's selection."""
    target = source_for(scope)
    closure = scope.get("closure_schema")
    if target == HELPER_SOURCE and closure is not None:
        deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
    if "closure_schema" in scope and closure != upgrade.DEPENDENCY_CLOSURE:
        deny("CONTROLLER_UPGRADE_CLOSURE_SCHEMA")
    expected = len(upgrade.CLOSURE_SOURCES) + 1 if closure else 2
    if not isinstance(before_images, list) or len(before_images) != expected:
        deny("CONTROLLER_UPGRADE_BEFORE_IMAGES")
    decoded = [base64.b64decode(raw, validate=True) if isinstance(raw, str) else None
               for raw in before_images]
    if any(raw is not None and not isinstance(raw, str) for raw in before_images):
        deny("CONTROLLER_UPGRADE_BEFORE_IMAGES")
    candidate, rollback = scope["candidate_sha"], scope["rollback_sha"]
    if closure:
        installed = dict(zip(upgrade.CLOSURE_SOURCES, decoded[:-1]))
        return upgrade.plan_dependency_upgrade(candidate, rollback, installed,
            {key: git("show", rollback + ":" + name) for key, name in upgrade.CLOSURE_SOURCES.items()
             if installed[key] is not None},
            {key: git("show", candidate + ":" + name) for key, name in upgrade.CLOSURE_SOURCES.items()},
            decoded[-1])
    if any(raw is None for raw in decoded):
        deny("CONTROLLER_UPGRADE_BEFORE_IMAGES")
    return upgrade.plan_upgrade(candidate, rollback, decoded[0],
        git("show", rollback + ":" + target), git("show", candidate + ":" + target), decoded[1],
        helper=target == HELPER_SOURCE)


def verify_decision(plan, scope, proof, host):
    scope_hash = digest(scope)
    decision = verify_exact_owner_release(
        proof, public_key=read_pinned_root_owner_public_key(live.TRUST_KEY),
        expected_candidate_sha=plan.candidate_sha,
        expected_rollback_sha=plan.rollback_sha,
        expected_release_id="release-" + plan.candidate_sha[:16],
        expected_scope_sha256=scope_hash, expected_manifest_sha256=scope_hash,
        expected_release_policy_sha256=scope["release_policy_sha256"],
        at=datetime.now(timezone.utc), consumed_ids=host.consumed_approvals(),
    )
    if not live.APPROVAL.fullmatch(decision["approval_id"]):
        deny("CONTROLLER_UPGRADE_APPROVAL_ID")
    return decision["approval_id"]


def attempt_paths(scope_hash):
    require_hash(scope_hash, "CONTROLLER_UPGRADE_SCOPE")
    return (LEDGER / (scope_hash + ".intent.json"), LEDGER / (scope_hash + ".result.json"))


def consumption_path(approval_id):
    if not live.APPROVAL.fullmatch(approval_id):
        deny("CONTROLLER_UPGRADE_APPROVAL_ID")
    return live.ROOT_STATE / "consumed-owner-approvals" / (approval_id + ".json")


def apply(plan, scope, proof, host, manifest):
    """Historical bearer-bound entry; its proof verifier is unchanged."""
    if scope["action"] != upgrade.ACTION or plan.scope()["action"] != upgrade.ACTION:
        deny("CONTROLLER_UPGRADE_TEAMS_REQUIRED")
    if upgrade.activation_extension(scope):
        deny("CONTROLLER_ACTIVATION_ORIGINAL_TEAMS_REQUIRED")
    return _apply_native(plan, scope, host, manifest,
                         authorize=lambda current: (verify_decision(current, scope, proof, host), None))


def _apply_native(plan, scope, host, manifest, *, authorize):
    """Shared native transaction. Only reviewed, internal authority ports call it."""
    extension = upgrade.activation_extension(scope)
    scope_hash = digest(scope)
    with host.release_lock(manifest):
        protected = host.snapshot_protected()
        live.readback.verify_live()
        if any(state(unit) != "active" for unit in TRIGGERS):
            deny("CONTROLLER_UPGRADE_UNEXPECTED_TRIGGER_BASELINE")

        def revalidate():
            options = {"helper": source_for(scope) == HELPER_SOURCE}
            if "closure_schema" in scope:
                options["closure_schema"] = scope["closure_schema"]
            _, current, baseline = review_baseline(**options)
            current_plan = plan_for_scope(scope)
            if maintenance_scope(current_plan, scope["installer_sha"], scope["reviewed_sha"],
                                 current, baseline) != scope:
                deny("CONTROLLER_UPGRADE_LIVE_SCOPE_CHANGED")
            return current_plan

        intent, result = attempt_paths(scope_hash)
        triggers_touched = False

        def claim(current):
            nonlocal triggers_touched
            approval_id, teams_claim = authorize(current)
            if "staged_baseline" in scope:
                if teams_claim is None:
                    deny("CONTROLLER_UPGRADE_TEAMS_REQUIRED")
                revalidate()
            if extension and teams_claim is None:
                deny("CONTROLLER_ACTIVATION_ORIGINAL_TEAMS_REQUIRED")
            if not os.path.lexists(LEDGER):
                LEDGER.mkdir(mode=0o700)
            live.root_directory(LEDGER)
            if os.path.lexists(intent) or os.path.lexists(result):
                deny("CONTROLLER_UPGRADE_SCOPE_ALREADY_ATTEMPTED")
            row = {
                "scope": scope, "scope_sha256": scope_hash, "approval_id": approval_id,
                "before_images": [base64.b64encode(file.before).decode() if file.before is not None else None
                                  for file in current.files],
            }
            if teams_claim is not None:
                # The canonical Root claim already exists, and was independently
                # reverified under the native release lock. Do not mint or
                # masquerade as an Entra bearer proof or a second approval.
                row.update(authority_kind="verified_original_teams_plan",
                           teams_claim=teams_claim, protected_before=protected)
            live.atomic_root_json(intent, row)
            if teams_claim is None:
                live.atomic_root_json(consumption_path(approval_id), {
                    "schema_version": "2.0", "approval_id": approval_id,
                    "release_id": "release-" + plan.candidate_sha[:16],
                    "action": upgrade.ACTION, "scope_sha256": scope_hash,
                    "consumed_at": live.utcnow(), "one_use": True,
                })
            triggers_touched = True
            set_triggers("stop")
            check_workers()

        def restore(changes):
            set_triggers("stop")
            check_workers()
            restore_attempted_root_files(changes)

        def verify(current, rolled_back):
            set_triggers("start")
            verify_files(current, rolled_back)
            host.verify_protected_unchanged(protected)
            observed = live.readback.verify_live()
            baseline = scope.get("staged_baseline")
            if plan.closure_schema == upgrade.DEPENDENCY_CLOSURE and baseline is not None:
                if (not observed or digest(observed) != baseline["readback_sha256"]
                        or digest(_history_peer_snapshot(observed)) != baseline["peer_snapshot_sha256"]):
                    deny("CONTROLLER_UPGRADE_HISTORICAL_BASELINE_CHANGED")
            if maintenance_scope(current, scope["installer_sha"], scope["reviewed_sha"],
                                 manifest, scope.get("staged_baseline")) != scope:
                deny("CONTROLLER_UPGRADE_POLICY_CHANGED")
            live.atomic_root_json(result, {
                "status": "controller_rollback_verified" if rolled_back else "controller_installed_verified",
                "scope_sha256": scope_hash,
            })

        try:
            upgrade.apply_under_held_transaction(
                plan, revalidate=revalidate, consume_and_record_rollback=claim,
                replace=atomic_exact_root_file, restore=restore, verify=verify,
            )
        finally:
            if triggers_touched and any(state(unit) != "active" for unit in TRIGGERS):
                # An unresolved intent remains recoverable under the existing
                # shared locks even after the process dies between the writes.
                set_triggers("start")


def verify_retained_authority(row, scope, installer):
    if source_for(scope) == HELPER_SOURCE and row.get("authority_kind") != "verified_original_teams_plan":
        deny("CONTROLLER_UPGRADE_TEAMS_REQUIRED")
    scope_hash = digest(scope)
    if row.get("authority_kind") == "verified_original_teams_plan":
        from tools import scoped_backport_coordinated as co
        reference = row.get("teams_claim")
        aid = row.get("approval_id")
        if (not isinstance(reference, dict) or reference.get("approval_id") != aid
                or not isinstance(aid, str)
                or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", aid)):
            deny("CONTROLLER_UPGRADE_RECOVERY_AUTHORITY")
        directory = live.TEAMS_OBJECTIVES / aid
        live.trusted_directory(directory)
        live.root_directory(directory)
        if type(reference.get("step_index")) is not int or reference["step_index"] != 0:
            deny("CONTROLLER_UPGRADE_RECOVERY_AUTHORITY")
        read_record = lambda name: live.root_json(directory / name, max_size=196608)
        original = read_record("claim-0.json")
        step = original.get("step_material")
        version = step.get("capability_version") if isinstance(step, dict) else None
        arguments = {"component_id": "coordinated-controller",
            "candidate_sha": scope["candidate_sha"], "rollback_sha": scope["rollback_sha"],
            "scope_sha256": scope_hash, "manifest_sha256": scope_hash,
            "release_policy_sha256": scope["release_policy_sha256"]}
        if version == "2.0.0":
            if "closure_schema" in scope:
                deny("CONTROLLER_UPGRADE_RECOVERY_CONTRACT")
            # The retained version selects a verifier, never its own authority
            # or arguments. Reuse the exact finance-only reviewed scope from
            # the independently pinned typed handler before adding selectors.
            name = "tools/pmv4_objective_controller_upgrade.py"
            source = Path(__file__).absolute().parents[1] / name
            if live.trusted_bytes(source) != git("show", installer + ":" + name):
                deny("CONTROLLER_UPGRADE_RECOVERY_HANDLER_SOURCE")
            from tools import pmv4_objective_controller_upgrade as binding
            if Path(binding.__file__).resolve() != source.resolve():
                deny("CONTROLLER_UPGRADE_RECOVERY_HANDLER_SOURCE")
            binding._finance_v2_scope(scope)
            arguments.update(action_id=binding.FINANCE_ACTION,
                             scope_schema_id=binding.FINANCE_SCOPE_SCHEMA)
        elif version != "1.0.0":
            deny("CONTROLLER_UPGRADE_RECOVERY_CONTRACT")
        co.retained_teams_claim(reference, read_record=read_record,
            capability="release.controller.maintenance.upgrade",
            arguments=arguments, version=version)
    elif "authority_kind" in row or "teams_claim" in row:
        deny("CONTROLLER_UPGRADE_RECOVERY_AUTHORITY")
    else:
        if "closure_schema" in scope:
            deny("CONTROLLER_UPGRADE_RECOVERY_AUTHORITY")
        consumption = live.root_json(consumption_path(row["approval_id"]))
        if (consumption.get("action") != upgrade.ACTION
                or consumption.get("scope_sha256") != scope_hash
                or consumption.get("approval_id") != row["approval_id"]):
            deny("CONTROLLER_UPGRADE_RECOVERY_AUTHORITY")


def recover(installer, reviewed, candidate, rollback, scope_hash):
    """Restore before-images from an authenticated interrupted transaction."""
    with live.IndependentHostGuard().host_release_transaction():
        live.root_directory(LEDGER)
        intent, result = attempt_paths(scope_hash)
        if os.path.lexists(result):
            deny("CONTROLLER_UPGRADE_ALREADY_RESOLVED")
        row = live.root_json(intent, max_size=2_000_000)
        scope = row["scope"]
        if (row["scope_sha256"] != scope_hash or digest(scope) != scope_hash
                or any(scope.get(key) != value for key, value in (
                    ("installer_sha", installer), ("reviewed_sha", reviewed),
                    ("candidate_sha", candidate), ("rollback_sha", rollback)))):
            deny("CONTROLLER_UPGRADE_RECOVERY_SCOPE")
        if (upgrade.activation_extension(scope)
                and row.get("authority_kind") != "verified_original_teams_plan"):
            deny("CONTROLLER_ACTIVATION_ORIGINAL_TEAMS_REQUIRED")
        verify_retained_authority(row, scope, installer)
        plan = retained_plan(scope, row.get("before_images"))
        offer = live.active_staged_offer()
        if offer is None or maintenance_scope(
                plan, installer, reviewed, offer["manifest"], scope.get("staged_baseline")) != scope:
            deny("CONTROLLER_UPGRADE_RECOVERY_SCOPE_CHANGED")
        # Validate every before/after identity before touching either file.
        for item in plan.files:
            if item.before is None and not os.path.lexists(item.path):
                live.trusted_directory(item.path.parent)
                continue
            if live.exact_file(item.path, uid=0, mode=item.mode) not in (item.before, item.after):
                deny("CONTROLLER_UPGRADE_RECOVERY_FOREIGN_FILE")
        try:
            set_triggers("stop")
            check_workers()
            restore_attempted_root_files([(f.path, f.before, f.after, f.mode) for f in plan.files])
        finally:
            set_triggers("start")
        verify_files(plan, True)
        live.readback.verify_live()
        live.atomic_root_json(result, {"status": "controller_interrupted_rollback_verified",
                                      "scope_sha256": scope_hash})


def maintenance_readback_report(scope_hash):
    """Read one retained exact transaction with the freshly installed reader."""
    intent, result = attempt_paths(scope_hash)
    row = live.root_json(intent, max_size=2_000_000)
    scope = row.get("scope")
    if (not isinstance(scope, dict) or scope.get("closure_schema") != upgrade.DEPENDENCY_CLOSURE
            or digest(scope) != scope_hash or row.get("scope_sha256") != scope_hash):
        deny("CONTROLLER_UPGRADE_READBACK_SCOPE")
    verify_retained_authority(row, scope, scope["installer_sha"])
    verified_teams_source(scope["installer_sha"], scope["reviewed_sha"],
        scope["candidate_sha"], scope["rollback_sha"], historical=True,
        closure_schema=upgrade.DEPENDENCY_CLOSURE)
    record = live.root_json(result)
    if record != {"status": "controller_installed_verified", "scope_sha256": scope_hash}:
        deny("CONTROLLER_UPGRADE_READBACK_RESULT")
    plan = retained_plan(scope, row.get("before_images"))
    if "staged_baseline" in scope:
        host, manifest, _ = review_baseline(closure_schema=upgrade.DEPENDENCY_CLOSURE)
    else:
        host, manifest = terminal_offer()
    with host.release_lock(manifest):
        if "staged_baseline" in scope:
            _, current, baseline = review_baseline(closure_schema=upgrade.DEPENDENCY_CLOSURE)
            if current != manifest:
                deny("CONTROLLER_UPGRADE_READBACK_SCOPE")
        else:
            baseline = None
        if maintenance_scope(plan, scope["installer_sha"], scope["reviewed_sha"], manifest, baseline) != scope:
            deny("CONTROLLER_UPGRADE_READBACK_SCOPE")
        verify_files(plan, False, fresh=False)
        host.verify_protected_unchanged(row["protected_before"])
        live.readback.verify_live()
        if any(state(unit) != "active" for unit in TRIGGERS):
            deny("CONTROLLER_UPGRADE_TRIGGER_STATE")
    return {"status": "controller_installed_verified", "scope_sha256": scope_hash,
            "intent_sha256": digest(row), "result_sha256": digest(record),
            "policy_sha256": sha256(plan.files[-1].after).hexdigest()}


def main():
    if sys.argv[1:2] == ["--verify-installed"]:
        if Path(__file__).absolute() != VERIFY_ENTRY:
            deny("CONTROLLER_UPGRADE_FIXED_VERIFY_ENTRY")
        verify_installer_module_origins()
        if len(sys.argv) == 2:
            report = installed_policy_report()
        elif len(sys.argv) == 4 and sys.argv[2] == "--maintenance-scope":
            report = maintenance_readback_report(sys.argv[3])
        else:
            deny("CONTROLLER_UPGRADE_VERIFY_ARGUMENTS")
        print(json.dumps(report, sort_keys=True))
        return
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--installer-sha", required=True)
    cli.add_argument("--reviewed-sha", required=True)
    cli.add_argument("--candidate-sha", required=True)
    cli.add_argument("--rollback-sha", required=True)
    action = cli.add_mutually_exclusive_group()
    action.add_argument("--apply-scope")
    action.add_argument("--recover-scope")
    args = cli.parse_args()
    verified_source(args.installer_sha, args.reviewed_sha, args.candidate_sha, args.rollback_sha)
    if args.recover_scope is not None:
        recover(args.installer_sha, args.reviewed_sha, args.candidate_sha, args.rollback_sha, args.recover_scope)
        return
    host, manifest = terminal_offer()
    plan = make_plan(args.candidate_sha, args.rollback_sha)
    scope = maintenance_scope(plan, args.installer_sha, args.reviewed_sha, manifest)
    if args.apply_scope is None:
        print(json.dumps({"scope": scope, "scope_sha256": digest(scope)}, sort_keys=True))
        return
    if args.apply_scope != digest(scope):
        deny("CONTROLLER_UPGRADE_OPERATOR_SCOPE_MISMATCH")
    apply(plan, scope, json.loads(sys.stdin.buffer.read(32769)), host, manifest)


if __name__ == "__main__":
    main()
