"""Exact, root-isolated native manager relocation; no standing new authority.

Must be launched from an externally hash-pinned protected-main checkout. The
existing native CI attestor, exact Owner verifier, production locks and root
transition worker remain authoritative. All production targets are fixed.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
BASELINE = "f79360ab053b4ab479d7053d99f75645a258f82c"
ROOT = Path("/usr/local/lib/jason/pmv4-e-engineering-manager")
LIB = Path("/home/al/.local/lib/jason")
USER_UNITS = Path("/home/al/.config/systemd/user")
SYSTEM_UNITS = Path("/etc/systemd/system")
STATE = Path("/var/lib/jason-owner-release/engineering-manager-install")
MANAGER = Path("/var/lib/jason/openclaw/release-manager")
POLICY = Path("/etc/jason/release-readback-recovery/production-desired-state.json")
ENV = Path("/var/lib/jason/production-health.env")
PROFILE = Path("/opt/jason/current/config/autotask-entity-read-profile.json")
RECEIPT = Path("/etc/jason-owner-release/pmv4-e/engineering-manager-system-authorized.json")
STAGE_E = RECEIPT.with_name("replacement-retirement-accepted.json")
PAUSE = MANAGER.parent / "support-repair/pmv3-engineering-owner-pause.json"
PARALLEL = Path("/var/lib/jason-owner-release/parallel-development-install/fe4a941073dc55542554bfae2a78ac61a4a65c0e")
DROPIN = USER_UNITS / "jason-self-heal-watchdog.service.d/99-pmv4-e-accepted-source.conf"
EXPORTER = "jason-production-health-exporter.service"
TIMERS = ("jason-pmv4-engineering.timer", "jason-self-heal-watchdog.timer")
SERVICES = tuple(x.replace(".timer", ".service") for x in TIMERS)
UNITS = TIMERS + SERVICES
LKG = "d1b8c196dadd4b672ec8ba47075f27bb61c98d63"
ACTION = "RELOCATE-EXACT-PMV4-ENGINEERING-AND-WATCHDOG-MANAGERS"
RETIRE_ACTION = "RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG"
RETIRE_RECEIPT = RECEIPT.with_name("engineering-timer-retirement-accepted.json")
RETIRED_MANAGER_REFRESH = RECEIPT.with_name("release-manager-controller-successor-accepted.json")
MANAGER_ADVANCES = RECEIPT.with_name("release-manager-controller-advances")
RETIRED_MANAGER_REFRESH_ACTION = "MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER"
RETIRED_MANAGER_REFRESH_SOURCES = frozenset({
    "config/jason-owner-authorization-profile.json",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/release_manager_host_runner.py",
    "tools/pmv4_e_engineering_manager_client.py",
    "tools/scoped_backport_coordinated_host.py",
    "tools/tests/test_retired_manager_refresh.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "docs/operations/Retired-Release-Manager-Native-Refresh-20261201.md",
})
RETIRED_MANAGER_ADVANCE_SOURCES = frozenset(RETIRED_MANAGER_REFRESH_SOURCES | {
    # Existing reviewed immutable escrow proves the active Owner pause was
    # legitimately retired; absence alone never authorizes controller work.
    "config/operations/engineering-postpause-review-v1.json",
    "config/production-release-channel-teams-only-candidate.json",
    "implementation/kernel/signed_owner_release_v2.py",
    "tools/scoped_backport_coordinated_root.py",
    "tools/scoped_backport_coordinated.py",
    "tools/tests/test_standing_observe_coordinated_release.py",
    "tools/tests/test_retired_manager_advance.py",
    "tools/tests/test_teams_only_release_channel.py",
    "tools/tests/test_release_manager_host_runner.py",
    "tools/release_host_reconcile_worker.py",
    "tools/install_release_host_reconciler.py",
})
# The same signed Root installer owns this reviewed, configuration-first update.
# It cannot write caller-selected paths or create a second Owner-approval issuer.
RELEASE_CHANNEL_POLICY_ACTION = "ADOPT-EXACT-NORMAL-RELEASE-CHANNEL"
RELEASE_CHANNEL_POLICY_TARGET = Path(
    "/etc/jason-owner-release/normal-release-policy/deployment.json")
RELEASE_CHANNEL_POLICY_SOURCE = "config/production-release-channel-owner-reviewed-candidate.json"
RELEASE_CHANNEL_POLICY_LEDGER = Path("/var/lib/jason-owner-release/normal-release-channel-adoption")
ROOT_FIRST_TRUST_LAUNCHER_SOURCE = "tools/owner_objective_first_trust_bootstrap_once.py"
ROOT_FIRST_TRUST_LAUNCHER_TARGET = Path(
    "/usr/local/lib/jason/owner-objective/first-trust-bootstrap-once.py")
ROOT_FIRST_TRUST_LAUNCHER_PREVIOUS_SHA256 = (
    "167f276e8b5e26aaa9aa9612b4e46acc67099808cb1d54ee14554bc96e90ae91")
RELEASE_CHANNEL_POLICY_SOURCES = frozenset({
    "tools/pmv4_e_engineering_manager_install.py",
    "config/jason-owner-authorization-profile.json",
    RELEASE_CHANNEL_POLICY_SOURCE,
    ROOT_FIRST_TRUST_LAUNCHER_SOURCE,
    "implementation/kernel/signed_owner_release_v2.py",
    "tools/tests/test_normal_release_channel_activation.py",
    "docs/operations/Retired-Release-Manager-Native-Refresh-20261201.md",
})

COORDINATED_NORMAL_OWNER_PROOF = Path(
    "/usr/local/lib/jason/scoped-backport/implementation/kernel/signed_owner_release_v2.py")
NATIVE_NORMAL_OWNER_PROOF = Path("/usr/local/lib/jason/owner_signed_release_v2.py")
NATIVE_RELEASE_HOST_RECONCILER = Path("/usr/local/lib/jason/release_host_reconcile_worker.py")
COORDINATED_NATIVE_DISPATCH = Path(
    "/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_root.py")
COORDINATED_POLICY = Path("/etc/jason-owner-release/scoped-backport-coordinated-installed.json")
# Small, Root-authenticated successor for the existing readback/policy pair.
READBACK_ADOPTION_ACTION = "ADOPT-EXACT-VERIFIED-RETIREMENT-READBACK"
READBACK_ADOPTION_SOURCE_FILES = frozenset({
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/scoped_backport_component_readback.py",
    "tools/tests/test_scoped_backport_component_readback.py",
    "tools/tests/test_native_readback_adoption.py",
})
READBACK_ADOPTION_TARGET = Path(
    "/usr/local/lib/jason/scoped-backport/tools/scoped_backport_component_readback.py")
READBACK_ADOPTION_LEDGER = Path("/var/lib/jason-owner-release/native-readback-adoption")
READBACK_ADOPTION_BEFORE_SHA = "f0f75ff698bce9c5a82e97b4b9b33f37b90f8c70a1e389b1ad250b9478beb596"
COORDINATED_HOST = Path("/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_host.py")
COORDINATED_COORDINATOR = Path("/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated.py")
RETIRED_UNITS = (TIMERS[0], SERVICES[0])
WATCHDOG_UNITS = (TIMERS[1], SERVICES[1])
OWNER_PROFILE_SOURCE = "config/jason-owner-authorization-profile.json"
RETIRE_SOURCE_FILES = frozenset({
    OWNER_PROFILE_SOURCE,
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_client.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_transaction.py",
    "tools/release_manager_host_runner.py",
    "tools/jason_self_heal_watchdog.py",
    "tools/scoped_backport_coordinated_host.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_manager_install.py",
    "tools/tests/test_scoped_backport_coordinated_host.py",
})
NATIVE = {
    "tools/pmv4_e_dispatch_install.py": "6d276b67538e1bf988a751dc9ef10ac6996cc6955ff6bc3e562a506da13282f7",
    "tools/parallel_development_install.py": "e38e1c4f227d9d785c5610f6dece06b16064d98e7bc1ddd9f74cbb299ed198c8",
}
OLD = {
    USER_UNITS / SERVICES[0]: (0, 0o644, "e865a61a40b7dedb566b09759fab004325636f40e8179c028dc95a672bc59630"),
    USER_UNITS / TIMERS[0]: (0, 0o644, "8103e5cc8bdfa0ec9e3d87f763534cb7266a93ff32e3f674f2fd786b0d5385f2"),
    USER_UNITS / SERVICES[1]: (1000, 0o600, "fc49a66be3692c650f03a537cbd1d5265bee1d9e6593c91aab880fe1daf4ebb1"),
    USER_UNITS / TIMERS[1]: (1000, 0o600, "d1739344579c0cdcf9634b463818e79718c1742dd636b5a8b466926e16a11242"),
    DROPIN: (1000, 0o644, "ed1a2029bd4821f68acec8f1ed21a08583010dfecd28d79402f9ca8fb8c8c321"),
    LIB / "release_manager_host_runner.py": (1000, 0o755, "6c05cab43e04c69e482cc7073190899352174f73a627bc443609cc8d37bbf31c"),
    LIB / "jason_self_heal_watchdog.py": (1000, 0o700, "786aa5e64dde025c2c254a75a1295eef1d8491370516f0a19c6c8551db52be65"),
    POLICY: (0, 0o600, "9480380c2847b65d428927bd80e0cc101ae80f2a6b6ea8359b5e0a02e4ace47d"),
    ENV: (0, 0o644, "ff9b609ff0581a0f95a4742c15b6946e9bbad8c7ab3c9b8fc061fee923626a92"),
    PAUSE: (1000, 0o600, "4a5de8286bf9d77842ca94dafe6f1d38c1a835e8f12bc0dfda46b7a3cf867747"),
}
PARALLEL_FILES = {
    "owner_approved_development_worker.py": (0o700, "856eee72496931ca58d24997ba5c2ff172c81b74186b277b24efe238a414de27"),
    "dependency_conflict_service.py": (0o600, "517c6fd03033b13c1bfc2b3c261257fd9f5dcc3a281b1095872e7a19c920a8fa"),
    "development-concurrency-scopes.json": (0o600, "5d01893673c054b0f1636fffef8ad58c684e9352ef4b9136dcc2f33476e32423"),
    "isolated_service_common.py": (0o600, "b13b333e8463b2e32011872f4c82f0698ae7db001aaee8b28c089cd4dd110992"),
}
CLIENT = "pmv4_e_engineering_manager_client.py"
STAGE_SHA = "a74d159851ca82cd1d94e996ee9469cc7ad923046d36f642c341a8a90fd20141"
PARALLEL_RESULT_SHA = "e0fab889ba182db3092cfe55296dce66d27264834cfcaf1dd638f2b9d85f16be"
SOURCE_FILES = {
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_client.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_transaction.py",
    "tools/release_manager_host_runner.py",
    "tools/jason_self_heal_watchdog.py",
    "tools/tests/test_jason_self_heal_watchdog.py",
    "tests/test_pmv4_e_engineering_manager_relocation.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_manager_transaction.py",
    "tests/test_pmv4_e_engineering_manager_install.py",
    ".github/workflows/pmv4-e-providerfree-scheduler-parity.yml",
    "docs/operations/PMv4-Engineering-Manager-Sandbox-Recovery-20261125.md",
    *("infrastructure/pmv4-e-engineering-manager/systemd/" + n for n in UNITS),
}


def need(ok, why):
    if not ok:
        raise PermissionError("ENGINEERING_MANAGER_INSTALL_" + why)


# Preserve a bounded diagnostic from the existing independent health reader.
# This changes error reporting only; it never converts a denied check into PASS.
PIPELINE_HEALTH_DENIAL_REASONS = frozenset({
    "noncanonical_engineering_spool",
    "audit_migration_not_accepted",
    "audit_release_not_quiescent",
    "audit_maintenance_not_active",
    "audit_maintenance_not_verified",
    "native_readback_schema_invalid",
    "native_release_health_unverified",
    "live_core_health_unverified",
    "live_core_image_mismatch",
    "live_core_component_anchor_mismatch",
    "live_core_component_readback_missing",
    "authority_health_unverified",
    "full_restore_proof_unverified",
    "native_health_changed_during_probe",
    "native_health_evidence_unavailable",
    *("native_health_unit_not_successful:" + name for name in (
        "jason-production-drift-watchdog.service",
        "jason-pmv4-component-readback.service",
        "jason-openclaw-authority-health.service",
    )),
})


def verify_pipeline_native_core_health(health):
    if isinstance(health, dict):
        if (health.get("verified") is True
                and health.get("production_authority") is False
                and health.get("production_revision") == LKG):
            return
        reason = health.get("reason")
        if isinstance(reason, str) and reason in PIPELINE_HEALTH_DENIAL_REASONS:
            need(False, "PIPELINE_NATIVE_CORE_HEALTH:" + reason)
        if health.get("verified") is True:
            need(False, "PIPELINE_NATIVE_CORE_HEALTH:invalid_authority_or_revision")
    need(False, "PIPELINE_NATIVE_CORE_HEALTH:invalid_or_unrecognized_result")


def digest(raw):
    return sha256(raw).hexdigest()


def canon(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def load(raw, path):
    ns = {"__name__": "reviewed_engineering_manager_" + path.stem, "__file__": str(path)}
    exec(compile(raw, str(path), "exec"), ns)
    return ns


def image(raw, uid, mode):
    return (raw, uid, uid, mode)


def describe(value):
    return None if value is None else {"sha256": digest(value[0]), "uid": value[1],
                                       "gid": value[2], "mode": oct(value[3]), "bytes": len(value[0])}


def encode(values):
    return {str(k): None if v is None else [base64.b64encode(v[0]).decode(), *v[1:]]
            for k, v in values.items()}


def decode(values, allowed):
    need(set(values) == {str(x) for x in allowed}, "RECOVERY_TARGET_SET")
    return {Path(k): None if v is None else (base64.b64decode(v[0], validate=True), *v[1:])
            for k, v in values.items()}


def build_worker_replacement_plan(*, profile, observed, source_sha, source_files):
    """Prepare exact worker/rollback bytes without admitting or applying them.

    Inputs are read-only snapshots. This deliberately has no CLI dispatch,
    signing, receipt publication or production-write port. Existing native
    admission must independently review source, custody, CI and authority.
    """
    from tools import pmv4_e_engineering_manager_guard as guard

    receipt_image = observed.get(RECEIPT) if isinstance(observed, dict) else None
    need(isinstance(receipt_image, tuple) and len(receipt_image) == 4
         and all(type(value) is int for value in receipt_image[1:])
         and receipt_image[1:] == (0, 0, 0o444), "WORKER_PLAN_RECEIPT_CUSTODY")
    receipt = guard.validate_worker_replacement_profile(profile, receipt_image[0])
    names = sorted(profile["workers"])
    targets = {LIB / name for name in names}
    need(set(observed) == targets | {RECEIPT}, "WORKER_PLAN_OBSERVED_TARGETS")
    need(source_sha == profile["source_sha"] and isinstance(source_files, dict)
         and set(source_files) == {"tools/" + name for name in names},
         "WORKER_PLAN_SOURCE_SET")
    before, after = {}, {}
    for name in names:
        path = LIB / name
        prior, proposed = observed[path], source_files["tools/" + name]
        need(isinstance(prior, tuple) and len(prior) == 4
             and all(type(value) is int for value in prior[1:])
             and prior[1:] == (1000, 1000, 0o700)
             and isinstance(prior[0], bytes) and 0 < len(prior[0]) <= 2_000_000
             and isinstance(proposed, bytes) and 0 < len(proposed) <= 2_000_000,
             "WORKER_PLAN_ARTIFACT_CUSTODY")
        pins = profile["workers"][name]
        need(digest(prior[0]) == pins["before_sha256"]
             and digest(proposed) == pins["after_sha256"], "WORKER_PLAN_SOURCE_DRIFT")
        try:
            compile(proposed, "tools/" + name, "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            raise PermissionError("ENGINEERING_MANAGER_INSTALL_WORKER_PLAN_SOURCE_SYNTAX") from exc
        before[path], after[path] = prior, image(proposed, prior[1], prior[3])
    row = {
        "schema_version": "1.0",
        "action": "PLAN-EXACT-ENGINEERING-WORKER-REPLACEMENT",
        "status": "source_only_not_production_eligible",
        "source_sha": source_sha,
        "profile_sha256": digest(canon(profile)),
        "predecessor_candidate_sha": receipt["candidate_sha"],
        "predecessor_receipt_sha256": digest(receipt_image[0]),
        "engineering_source_sha": receipt["engineering_source_sha"],
        "changes": {str(path): {"before": describe(before[path]), "after": describe(after[path])}
                    for path in sorted(targets)},
        "before_images": encode(before),
        "after_images": encode(after),
        "preserved_images": encode({RECEIPT: receipt_image}),
        "rollback": {"restore_order": [str(path) for path in reversed(sorted(targets))],
                     "before_images_sha256": digest(canon(encode(before)))},
        "required_scheduled_cycles": profile["required_scheduled_cycles"],
        "native_admission_required": True,
        "manager_receipt_update_required": True,
        "production_authority": False,
        "provider_writes": False,
        "runtime_or_mcp_restart_allowed": False,
        "queue_cutover": False,
    }
    return {**row, "scope_sha256": digest(canon(row))}


def build_retired_engineering_resume_review(
    *, profile, worker_profile, observed, retirement_image, pause_image,
    source_sha, source_files,
):
    """Reuse the native exact worker planner for a dormant post-retirement review.

    No installed Root dispatcher or mutation route is created. A later signed
    successor must independently verify Root custody, current source CI,
    owner identity, release/rollback, and service activation before any write.
    """
    from tools import pmv4_e_engineering_manager_guard as guard
    need(isinstance(retirement_image, tuple)
         and len(retirement_image) == 4
         and retirement_image[1:] == (0, 0, 0o444)
         and isinstance(retirement_image[0], bytes),
         "RESUME_REVIEW_RETIREMENT_CUSTODY")
    need(isinstance(pause_image, tuple)
         and len(pause_image) == 4
         and pause_image[1:] == (1000, 1000, 0o600)
         and isinstance(pause_image[0], bytes),
         "RESUME_REVIEW_PAUSE_CUSTODY")
    worker_plan = build_worker_replacement_plan(
        profile=worker_profile, observed=observed, source_sha=source_sha,
        source_files=source_files,
    )
    evidence = guard.review_retired_worker_resume_evidence(
        profile, predecessor_bytes=observed[RECEIPT][0],
        retirement_bytes=retirement_image[0],
        owner_pause_bytes=pause_image[0], worker_plan=worker_plan,
    )
    review = {
        "schema_version": "1.0",
        "status": "source_review_only_not_production_eligible",
        "action": "REVIEW-EXACT-RETIRED-ENGINEERING-RESUME",
        "source_sha": source_sha,
        "review_policy_sha256": digest(canon(profile)),
        "worker_plan_sha256": worker_plan["scope_sha256"],
        "retirement_sha256": evidence["retirement_sha256"],
        "owner_pause_sha256": evidence["pause_sha256"],
        "selected_workers": evidence["selected_workers"],
        "required_scheduled_cycles": evidence["required_scheduled_cycles"],
        "prior_retirement_remains_accepted": True,
        "owner_pause_remains_effective": True,
        "native_installation_route_available": False,
        "production_authority": False,
        "provider_writes": False,
        "apply_authorized": False,
    }
    return {**review, "review_sha256": digest(canon(review))}


def build_postpause_resume_review(
    *, active_review_profile, escrow_review_profile, worker_profile,
    observed, retirement_image, archived_pause_image, retire_event_image,
    root_component_image, live_pause_snapshot, source_sha, source_files,
):
    """Combine existing Root/worker plan-only review with verified pause escrow.

    Root acceptance, deployment and schedule activation remain unavailable.
    """
    from tools import pmv4_e_engineering_manager_guard as guard
    need(live_pause_snapshot is None, "POSTPAUSE_ACTIVE_PAUSE_STILL_PRESENT")
    need(isinstance(archived_pause_image, tuple)
         and archived_pause_image[1:] == (1000,1000,0o600),
         "POSTPAUSE_ESCROW_CUSTODY")
    need(isinstance(retire_event_image, tuple)
         and retire_event_image[1:] == (1000,1000,0o600),
         "POSTPAUSE_RECORD_CUSTODY")
    need(isinstance(root_component_image, tuple)
         and root_component_image[1] == 0
         and root_component_image[3] & 0o022 == 0,
         "POSTPAUSE_ROOT_READBACK_CUSTODY")
    historical = build_retired_engineering_resume_review(
        profile=active_review_profile, worker_profile=worker_profile,
        observed=observed, retirement_image=retirement_image,
        pause_image=archived_pause_image, source_sha=source_sha,
        source_files=source_files,
    )
    retired = guard.review_retired_owner_pause_escrow(
        escrow_review_profile,
        original_pause_bytes=archived_pause_image[0],
        retirement_record_bytes=retire_event_image[0],
        accepted_retirement_bytes=retirement_image[0],
        verified_release_bytes=root_component_image[0],
        active_pause_observed=live_pause_snapshot,
    )
    need(historical["status"] == "source_review_only_not_production_eligible"
         and historical["owner_pause_sha256"] ==
             retired["historical_pause_sha256"],
         "POSTPAUSE_HISTORICAL_REVIEW_MISMATCH")
    row = {
        "schema_version": "1.0",
        "status": "source_only_postpause_review_not_production_eligible",
        "historical_review_sha256": historical["review_sha256"],
        "postpause_review_sha256": digest(canon(retired)),
        "original_owner_pause_retired": True,
        "root_engineering_retirement_preserved": True,
        "native_installation_route_available": False,
        "production_authority": False,
        "provider_writes": False,
        "apply_authorized": False,
    }
    return {**row, "review_sha256": digest(canon(row))}


# Distinct from the deliberately retired jason-pmv4-engineering unit pair.
# This is only an inert source-plan contract until the existing signed Root
# manager gains and accepts a separate post-retirement activation successor.
BOUNDED_REVIEW_UNITS = {
    "jason-bounded-engineering-review.service":
        "infrastructure/isolated-services/bounded-engineering/jason-bounded-engineering-review.service",
    "jason-bounded-engineering-review.timer":
        "infrastructure/isolated-services/bounded-engineering/jason-bounded-engineering-review.timer",
}


def build_inert_bounded_engineering_unit_plan(
    *, postpause_review, bounded_profile, unit_sources, existing_units,
    worker_before, worker_after, bounded_guard_source, bounded_guard_before,
):
    """Review exact fixed disabled-only unit images; grant NO Root activation.

    The separately signed Root successor must independently re-read real
    custody/CI, own the transaction and install/enable using pinned before/
    after images. These source templates are never installation authority.
    """
    need(postpause_review.get("status")
         == "source_only_postpause_review_not_production_eligible"
         and postpause_review.get("root_engineering_retirement_preserved") is True
         and postpause_review.get("original_owner_pause_retired") is True
         and postpause_review.get("native_installation_route_available") is False
         and postpause_review.get("production_authority") is False
         and postpause_review.get("provider_writes") is False,
         "BOUNDED_REVIEW_POSTRETIREMENT_EVIDENCE")
    need(isinstance(bounded_profile, dict)
         and set(bounded_profile) == {
             "schema_version", "mode", "allowed_support_items", "max_active",
             "allowed_phases", "max_scheduled_cycles",
             "source_publication_allowed", "source_merge_allowed",
             "production_release_allowed", "provider_writes_allowed",
         }
         and bounded_profile.get("schema_version") == "1.0"
         and bounded_profile.get("mode") == "diagnosis_only"
         and isinstance(bounded_profile.get("allowed_support_items"), list)
         and len(bounded_profile["allowed_support_items"]) == 1
         and isinstance(bounded_profile["allowed_support_items"][0], str)
         and re.fullmatch(
             r"SUPPORT-(?:[A-Z]+-[0-9]+|AUTO-[A-F0-9]{12})",
             bounded_profile["allowed_support_items"][0]
         ) is not None
         and bounded_profile.get("max_active") == 1
         and type(bounded_profile["max_active"]) is int
         and bounded_profile.get("allowed_phases") == ["identified", "diagnosing", "bounded_readmission_waiting"]
         and bounded_profile.get("max_scheduled_cycles") == 2
         and type(bounded_profile["max_scheduled_cycles"]) is int
         and all(bounded_profile.get(name) is False for name in (
             "source_publication_allowed", "source_merge_allowed",
             "production_release_allowed", "provider_writes_allowed",
         )), "BOUNDED_REVIEW_SINGLE_ITEM_POLICY")
    need(isinstance(unit_sources, dict)
         and set(unit_sources) == set(BOUNDED_REVIEW_UNITS.values())
         and isinstance(existing_units, dict)
         and set(existing_units) == set(BOUNDED_REVIEW_UNITS)
         and all(value is None for value in existing_units.values()),
         "BOUNDED_REVIEW_NO_EXISTING_UNIT")
    need(isinstance(worker_before, bytes) and worker_before
         and isinstance(worker_after, bytes) and worker_after
         and digest(worker_before) != digest(worker_after),
         "BOUNDED_REVIEW_WORKER_CHANGE_REQUIRED")
    need(bounded_guard_before is None
         and isinstance(bounded_guard_source, bytes)
         and 1000 <= len(bounded_guard_source) <= 20000
         and b"def require_bounded_review" in bounded_guard_source
         and b"base=runpy.run_path(str(base_source))" in bounded_guard_source
         and b'ENTRY = ROOT/"bounded_review_guard.py"' in bounded_guard_source,
         "BOUNDED_REVIEW_SEPARATE_ROOT_GUARD_NOT_VERIFIED")
    service = unit_sources[BOUNDED_REVIEW_UNITS[
        "jason-bounded-engineering-review.service"]]
    timer = unit_sources[BOUNDED_REVIEW_UNITS[
        "jason-bounded-engineering-review.timer"]]
    need(all(isinstance(source, bytes)
             and 10 < len(source) < 16000 for source in (service, timer))
         and service.count(b"ExecStart=") == 1
         and service.count(b"ExecCondition=") == 2
         and b"bounded_review_guard.py --require-bounded-review" in service
         and b"manager_guard.py --require-bounded-review" not in service
         and b"--bounded-review" in service
         and b"User=al" in service and b"Group=al" in service
         and b"ProtectSystem=strict" in service
         and b"ProtectHome=read-only" in service
         and b"NoNewPrivileges=true" in service
         and service.count(b"\nInaccessiblePaths=") == 1
         and b"\nInaccessiblePaths=/run/docker.sock\n" in service
         and b"DOCKER_HOST=unix:///run/user/1000/docker.sock" in service
         and b"DOCKER_HOST=unix:///var/run/docker.sock" not in service
         and b"jason-pmv4-engineering.service" not in service
         and b"jason-pmv4-engineering.timer" not in timer
         and b"Persistent=false" in timer
         and b"jason-bounded-engineering-review.service" in timer
         and all(b"[Install]" not in raw
                 and b"ExecStartPre=" not in raw
                 and b"ExecStopPost=" not in raw
                 and b"Restart=" not in raw
                 for raw in (service, timer)),
         "BOUNDED_REVIEW_UNIT_DOES_NOT_FAIL_CLOSED")
    guard_target = str(ROOT / "bounded_review_guard.py")
    before = {
        **{str(SYSTEM_UNITS / name): None
           for name in sorted(existing_units)},
        guard_target: None,
    }
    after = {
        **{str(SYSTEM_UNITS / name):
           describe(image(unit_sources[source], 0, 0o644))
           for name, source in sorted(BOUNDED_REVIEW_UNITS.items())},
        guard_target: describe(image(bounded_guard_source, 0, 0o444)),
    }
    row = {
        "schema_version": "1.0",
        "status": "source_only_disabled_unit_plan_not_root_eligible",
        "stage": "inert_disabled_only",
        "existing_root_retirement_kept": True,
        "active_owner_pause_reintroduction_allowed": False,
        "profile_sha256": digest(canon(bounded_profile)),
        "allowed_support_items": list(bounded_profile["allowed_support_items"]),
        "worker_before_sha256": digest(worker_before),
        "worker_after_sha256": digest(worker_after),
        "separate_bounded_guard_sha256": digest(bounded_guard_source),
        "source_unit_sha256": {
            name: digest(unit_sources[source])
            for name, source in sorted(BOUNDED_REVIEW_UNITS.items())
        },
        "before": before,
        "after": after,
        "enable_timer": False,
        "restart_services": False,
        "provider_writes": False,
        "production_authority": False,
        "root_signed_owner_release_required": True,
        "root_successor_installed": False,
        "actual_scheduled_cycles_verified": 0,
    }
    return {**row, "scope_sha256": digest(canon(row))}


BOUNDED_REVIEW_ACTION = (
    "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW"
)
BOUNDED_REVIEW_SCHEMA = "bounded-engineering-activation-v1"
BOUNDED_REVIEW_GUARD = ROOT / "bounded_review_guard.py"
BOUNDED_REVIEW_POLICY = Path(
    "/etc/jason-owner-release/engineering-resume/bounded-admission.json"
)
BOUNDED_REVIEW_PROOF = RECEIPT.with_name(
    "bounded-engineering-original-teams-plan.json"
)
BOUNDED_REVIEW_RECEIPT = RECEIPT.with_name(
    "bounded-engineering-activation-accepted.json"
)
BOUNDED_REVIEW_WORKER = LIB / "support_repair_host_worker.py"


def build_bounded_root_transaction_scope(
    *, inert_plan, source_sha, rollback_sha, root_retirement_raw,
    pause_escrow_raw, pause_retirement_raw, signed_release_policy_raw,
    observed_worker_before, observed_root_manager_guard_sha256,
):
    """Pure bounded transaction envelope for EXISTING signed native Root control.

    Not an installer or an approval. The original signed Teams claim must
    later bind this exact scope; final proof/receipt bytes are derived only
    AFTER independent Root verification of that claim under native locks.
    """
    sha40=lambda x:isinstance(x,str) and re.fullmatch(r"[0-9a-f]{40}",x)
    sha64=lambda x:isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x)
    need(sha40(source_sha) and sha40(rollback_sha)
         and source_sha!=rollback_sha, "BOUNDED_ROOT_EXACT_SOURCE_REVISIONS")
    expected_inert={
        "schema_version", "status", "stage",
        "existing_root_retirement_kept",
        "active_owner_pause_reintroduction_allowed",
        "profile_sha256", "allowed_support_items",
        "worker_before_sha256", "worker_after_sha256",
        "separate_bounded_guard_sha256", "source_unit_sha256",
        "before", "after", "enable_timer", "restart_services",
        "provider_writes", "production_authority",
        "root_signed_owner_release_required", "root_successor_installed",
        "actual_scheduled_cycles_verified", "scope_sha256",
    }
    need(isinstance(inert_plan,dict)
         and set(inert_plan)==expected_inert
         and inert_plan.get("schema_version")=="1.0"
         and inert_plan.get("status")
            == "source_only_disabled_unit_plan_not_root_eligible"
         and inert_plan.get("stage")=="inert_disabled_only"
         and inert_plan.get("enable_timer") is False
         and inert_plan.get("restart_services") is False
         and inert_plan.get("root_successor_installed") is False
         and inert_plan.get("root_signed_owner_release_required") is True
         and inert_plan.get("actual_scheduled_cycles_verified")==0
         and inert_plan.get("existing_root_retirement_kept") is True
         and inert_plan.get("active_owner_pause_reintroduction_allowed") is False
         and sha64(inert_plan.get("profile_sha256"))
         and sha64(inert_plan.get("worker_before_sha256"))
         and sha64(inert_plan.get("worker_after_sha256"))
         and sha64(inert_plan.get("separate_bounded_guard_sha256"))
         and inert_plan.get("source_unit_sha256")=={
             name:inert_plan.get("after",{}).get(
                 str(SYSTEM_UNITS/name),{}).get("sha256")
             for name in BOUNDED_REVIEW_UNITS
         }
         and inert_plan.get("production_authority") is False
         and inert_plan.get("provider_writes") is False,
         "BOUNDED_ROOT_REVIEWED_INERT_SCOPE_REQUIRED")
    item_scope=dict(inert_plan)
    scope_sha=item_scope.pop("scope_sha256",None)
    need(sha64(scope_sha) and scope_sha==digest(canon(item_scope)),
         "BOUNDED_ROOT_INERT_SCOPE_HASH")
    need(isinstance(observed_worker_before,bytes)
         and 1000<len(observed_worker_before)<=1000000
         and digest(observed_worker_before)==inert_plan["worker_before_sha256"]
         and sha64(observed_root_manager_guard_sha256),
         "BOUNDED_ROOT_OBSERVED_SOURCE_IMAGE")
    need(all(isinstance(raw,bytes) and 32<len(raw)<131072
             for raw in (root_retirement_raw,pause_escrow_raw,
                         pause_retirement_raw,signed_release_policy_raw)),
         "BOUNDED_ROOT_EVIDENCE_BYTES")
    try:
        retirement=json.loads(root_retirement_raw)
        pause=json.loads(pause_escrow_raw)
        event=json.loads(pause_retirement_raw)
        channel=json.loads(signed_release_policy_raw)
    except (ValueError,TypeError,UnicodeError,KeyError) as exc:
        raise PermissionError("BOUNDED_ROOT_EVIDENCE_UNTRUSTED") from exc
    need(retirement.get("action")==RETIRE_ACTION
         and retirement.get("state")=="accepted"
         # The separately accepted later Root manager refresh may have a
         # DIFFERENT installed guard. Do not rewrite historical retirement.
         and sha64(retirement.get("guard_sha256"))
         and pause.get("status")=="paused_by_owner"
         and pause.get("scope",{}).get("action")
             =="TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE"
         and event.get("action")
             =="RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION"
         and event.get("original_sha256")==digest(pause_escrow_raw)
         and event.get("accepted_root_engineering_retirement_sha256")
             ==digest(root_retirement_raw)
         and event.get("engineering_services_activated") is False
         and event.get("root_retirement_altered") is False
         and event.get("production_release_performed") is False,
         "BOUNDED_ROOT_ORIGINAL_RETIREMENT_LINKAGE")
    need(channel.get("release_approval_channel")=="signed_teams_owner_only"
         and channel.get("production_freeze") is False,
         "BOUNDED_ROOT_SIGNED_TEAMS_POLICY_REQUIRED")
    image_targets={
        str(BOUNDED_REVIEW_WORKER),
        str(BOUNDED_REVIEW_GUARD),
        str(BOUNDED_REVIEW_POLICY),
        str(SYSTEM_UNITS/"jason-bounded-engineering-review.service"),
        str(SYSTEM_UNITS/"jason-bounded-engineering-review.timer"),
        str(BOUNDED_REVIEW_RECEIPT),
        str(BOUNDED_REVIEW_PROOF),
    }
    staged=dict(inert_plan["before"])
    after=dict(inert_plan["after"])
    need(set(staged)=={
         str(BOUNDED_REVIEW_GUARD),
         str(SYSTEM_UNITS/"jason-bounded-engineering-review.service"),
         str(SYSTEM_UNITS/"jason-bounded-engineering-review.timer"),
         }
         and all(value is None for value in staged.values())
         and set(after)==set(staged)
         and all(isinstance(value,dict) and sha64(value.get("sha256"))
                 and value.get("uid")==value.get("gid")==0
                 for value in after.values())
         and after.get(str(BOUNDED_REVIEW_GUARD),{}).get("sha256")
             == inert_plan["separate_bounded_guard_sha256"],
         "BOUNDED_ROOT_INERT_EXACT_TARGET_SET")
    before={
        **staged,
        str(BOUNDED_REVIEW_WORKER):{
            "sha256":digest(observed_worker_before),
            "uid":1000,"gid":1000,"mode":"0o700",
            "bytes":len(observed_worker_before)},
        str(BOUNDED_REVIEW_POLICY):None,
        str(BOUNDED_REVIEW_RECEIPT):None,
        str(BOUNDED_REVIEW_PROOF):None,
    }
    projected={
        **after,
        str(BOUNDED_REVIEW_WORKER):{
            "sha256":inert_plan["worker_after_sha256"],
            "uid":1000,"gid":1000,"mode":"0o700"},
        str(BOUNDED_REVIEW_POLICY):{
            "sha256":inert_plan["profile_sha256"],
            "uid":0,"gid":0,"mode":"0o444"},
        # Only the signed original Teams claim produces these two images;
        # this source envelope does NOT construct or accept arbitrary files.
        str(BOUNDED_REVIEW_RECEIPT):"DERIVE_FROM_VERIFIED_ORIGINAL_TEAMS_CLAIM",
        str(BOUNDED_REVIEW_PROOF):"DERIVE_FROM_VERIFIED_ORIGINAL_TEAMS_CLAIM",
    }
    need(set(before)==image_targets and set(projected)==image_targets
         and isinstance(inert_plan.get("allowed_support_items"),list)
         and len(inert_plan["allowed_support_items"])==1
         and re.fullmatch(r"SUPPORT-(?:[A-Z]+-[0-9]+|AUTO-[A-F0-9]{12})",
                          inert_plan["allowed_support_items"][0]) is not None,
         "BOUNDED_ROOT_NO_EXTRA_TARGETS")
    row={
        "schema_version":"1.0",
        "action":BOUNDED_REVIEW_ACTION,
        "scope_schema_id":BOUNDED_REVIEW_SCHEMA,
        "capability":"release.production.native.promote@2.0.0",
        "component_id":"coordinated-release",
        "source_sha":source_sha,
        "rollback_sha":rollback_sha,
        "target_support_items":list(inert_plan["allowed_support_items"]),
        "inert_source_scope_sha256":scope_sha,
        "retirement_sha256":digest(root_retirement_raw),
        "escrow_pause_sha256":digest(pause_escrow_raw),
        "pause_retirement_event_sha256":digest(pause_retirement_raw),
        "production_approval_policy_sha256":digest(signed_release_policy_raw),
        "original_retirement_guard_sha256":retirement["guard_sha256"],
        "original_manager_guard_sha256":observed_root_manager_guard_sha256,
        "installed_target_before":before,
        "reviewed_target_after":projected,
        "new_root_policy_directory":{
            "path":str(BOUNDED_REVIEW_POLICY.parent),
            "uid":0,"gid":0,"mode":"0o755",
            "before":"absent","rollback":"remove_only_if_empty",
        },
        "requires_original_teams_signed_claim":True,
        "requires_held_native_root_lock":True,
        "requires_exact_protected_main_ci":True,
        "requires_rollback_and_native_revalidation":True,
        "standing_authority":False,
        "production_authority":False,
        "provider_writes":False,
        "source_merge_allowed":False,
        "restarts_existing_services":False,
        "restores_retired_engineering_units":False,
        "enable_new_timer_before_approval":False,
        "root_activation_performed":False,
        "actual_scheduled_cycles_verified":0,
        "rollback":"restore_exact_before_images_and_retain_original_signed_claim",
    }
    return {**row,"scope_sha256":digest(canon(row))}


def parent_fd(path):
    parent = path.parent
    need(parent.resolve(strict=True) == parent, "PARENT_ALIAS")
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    m = os.fstat(fd)
    try:
        need(m.st_uid == m.st_gid and m.st_uid in (0, 1000) and not m.st_mode & 0o022,
             "PARENT_CUSTODY")
        live = parent.lstat()
        need((live.st_dev, live.st_ino) == (m.st_dev, m.st_ino), "PARENT_CHANGED")
    except BaseException:
        os.close(fd)
        raise
    return fd


def snapshot_at(fd, name):
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(f, "rb") as s:
        m = os.fstat(s.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and m.st_uid == m.st_gid
             and m.st_uid in (0, 1000) and not m.st_mode & 0o022 and 0 < m.st_size <= 2000000,
             "FILE_CUSTODY:" + name)
        raw = s.read(2000001)
    need(len(raw) == m.st_size, "FILE_CHANGED")
    return (raw, m.st_uid, m.st_gid, stat.S_IMODE(m.st_mode))


def snapshot(path):
    if not path.parent.exists():
        need(not os.path.lexists(path.parent), "PARENT_ALIAS")
        return None
    fd = parent_fd(path)
    try:
        return snapshot_at(fd, path.name)
    finally:
        os.close(fd)


def replace_exact(path, before, after, rename_noreplace):
    fd = parent_fd(path)
    name = path.name
    temp = None
    try:
        need(snapshot_at(fd, name) == before, "BEFORE_IMAGE_CHANGED:" + name)
        if after is None:
            need(before is not None, "REMOVE_ABSENT")
            os.unlink(name, dir_fd=fd)
        else:
            temp = ".engineering-manager-" + name + "-" + digest(after[0])[:24] + ".tmp"
            out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(out, "wb") as f:
                    f.write(after[0]); f.flush()
                    os.fchown(f.fileno(), after[1], after[2])
                    os.fchmod(f.fileno(), after[3]); os.fsync(f.fileno())
                need(snapshot_at(fd, name) == before, "TARGET_CHANGED_DURING_STAGE")
                if before is None:
                    rename_noreplace(fd, temp, name)
                else:
                    os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try: os.unlink(temp, dir_fd=fd)
                except FileNotFoundError: pass
        os.fsync(fd)
        need(snapshot_at(fd, name) == after, "AFTER_IMAGE_CHANGED:" + name)
    finally:
        os.close(fd)


def cleanup_staged(path, values):
    if not path.parent.is_dir():
        return
    fd = parent_fd(path)
    try:
        for value in values:
            if value is None:
                continue
            name = ".engineering-manager-" + path.name + "-" + digest(value[0])[:24] + ".tmp"
            try:
                temp = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                continue
            with os.fdopen(temp, "rb") as f:
                m = os.fstat(f.fileno())
                raw = f.read(len(value[0]) + 1)
                complete = (m.st_uid,m.st_gid,stat.S_IMODE(m.st_mode)) == value[1:] and raw == value[0]
                partial = m.st_uid == m.st_gid == 0 and stat.S_IMODE(m.st_mode) == 0o600 and value[0].startswith(raw)
                need(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and (complete or partial),
                     "FOREIGN_STAGED_TEMP")
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                need((m.st_dev,m.st_ino)==(current.st_dev,current.st_ino),"TEMP_CHANGED")
            os.unlink(name,dir_fd=fd)
            os.fsync(fd)
    finally:
        os.close(fd)


def target_set(candidate):
    need(re.fullmatch("[0-9a-f]{40}",candidate) is not None,"INVALID_CANDIDATE")
    artifacts = [*PARALLEL_FILES,"release_manager_host_runner.py","jason_self_heal_watchdog.py",CLIENT]
    return (set(OLD) | {SYSTEM_UNITS/n for n in UNITS} | {LIB/CLIENT, RECEIPT, ROOT/"manager_guard.py"}
            | {ROOT/"releases"/candidate/"tools"/n for n in artifacts})



def native():
    need(os.geteuid() == 0 and sys.flags.isolated == 1, "ROOT_ISOLATED_REQUIRED")
    out = []
    for name, pin in NATIVE.items():
        path = REPO / name
        v = snapshot(path)
        need(v is not None and v[1] == 1000 and digest(v[0]) == pin, "NATIVE_HELPER_CHANGED")
        out.append(load(v[0], path))
    return out


# Documentation reconciliation may advance protected main after CI without
# changing any installable source. Only this exact pair of generated records
# may be excluded from the source-integration successor's changed-path set.
# The candidate itself must STILL be current protected main with exact CI.
SOURCE_METADATA_PATHS = frozenset({
    "docs/control/AUTOMATED-CHANGE-STATE.json",
    "docs/control/AUTOMATED-CHANGE-STATE.md",
})


def review_exact_successor_delta(git, candidate, baseline, scope_files, protected_paths, label):
    """Bind the exact squash-integrated change and inventory every excluded path.

    The candidate itself still must be current protected main with native CI.
    Other source-only work is never installed; intervening changes to any
    scoped worker, dependency, unit or native control deny this transaction.
    """
    need(re.fullmatch(r"[0-9a-f]{40}", candidate) is not None, label + "_CANDIDATE")
    git("merge-base", "--is-ancestor", baseline, candidate)
    anchor = git("log", "--first-parent", "-1", "--format=%H",
                 baseline + ".." + candidate, "--",
                 "tools/pmv4_e_engineering_manager_install.py").decode().strip()
    need(re.fullmatch(r"[0-9a-f]{40}", anchor) is not None, label + "_SCOPE_COMMIT")
    parents = git("rev-list", "--parents", "-n", "1", anchor).decode().split()
    need(len(parents) == 2 and parents[0] == anchor
         and re.fullmatch(r"[0-9a-f]{40}", parents[1]) is not None,
         label + "_SINGLE_REVIEWED_COMMIT_REQUIRED")
    parent = parents[1]
    git("merge-base", "--is-ancestor", baseline, parent)
    git("merge-base", "--is-ancestor", anchor, candidate)
    changed = set(git("diff", "--no-renames", "--name-only", parent, anchor).decode().splitlines())
    need(changed == scope_files, label + "_REVIEWED_PATHS_CHANGED")
    before = git("log", "--format=", "--name-only", "--no-renames",
                 baseline + ".." + parent).decode().splitlines()
    after = git("log", "--format=", "--name-only", "--no-renames",
                anchor + ".." + candidate).decode().splitlines()
    excluded = {path for path in before + after if path}
    need(not (excluded & protected_paths)
         and not any(path.startswith(("infrastructure/pmv4-e-engineering-manager/",
                                      "tools/pmv4_e_", "config/")) for path in excluded),
         label + "_INTERVENING_PROTECTED_SOURCE_CHANGE")
    need(set(git("diff", "--no-renames", "--name-only", parent, candidate).decode().splitlines())
         <= scope_files | excluded, label + "_SOURCE_INVENTORY_INCOMPLETE")
    return {"scope_commit": anchor, "scope_parent": parent,
            "excluded_source_paths": sorted(excluded)}


def review_closed_loop_delta(git, candidate):
    return review_exact_successor_delta(
        git, candidate, CLOSED_LOOP_BASELINE, CLOSED_LOOP_SCOPE_FILES,
        CLOSED_LOOP_PROTECTED_PATHS, "CLOSED_LOOP")


def review_breaker_custody_delta(git, candidate):
    return review_exact_successor_delta(
        git, candidate, BREAKER_CUSTODY_BASELINE, BREAKER_CUSTODY_SCOPE_FILES,
        BREAKER_CUSTODY_PROTECTED_PATHS, "BREAKER_CUSTODY")


def reviewed_source_delta(git, baseline, candidate, source_files):
    if baseline == REVIEWED_WORKER_BASELINE:
        need(set(source_files)==REVIEWED_WORKER_SCOPE_FILES,"REVIEWED_WORKER_SOURCE_SCOPE")
        return review_reviewed_worker_delta(git,candidate)
    if baseline == POST_RETIREMENT_MANAGER_BASELINE:
        need(set(source_files) == POST_RETIREMENT_SCOPE_FILES,
             "POST_RETIREMENT_SOURCE_SCOPE_INVALID")
        git("merge-base","--is-ancestor",baseline,POST_RETIREMENT_SOURCE_BASELINE)
        git("merge-base","--is-ancestor",POST_RETIREMENT_SOURCE_BASELINE,candidate)
        changed=set(git("diff","--no-renames","--name-only",
                        POST_RETIREMENT_SOURCE_BASELINE,candidate).decode().splitlines())
        need(changed==POST_RETIREMENT_SCOPE_FILES,"POST_RETIREMENT_SOURCE_DELTA")
        return
    if baseline == NORMAL_MANAGER_BASELINE:
        need(set(source_files) == NORMAL_MANAGER_SCOPE_FILES,
             "NORMAL_MANAGER_SOURCE_SCOPE_INVALID")
        return review_normal_manager_delta(git, candidate)
    if baseline == WATCHDOG_RECOVERY_BASELINE:
        need(set(source_files) == WATCHDOG_RECOVERY_SCOPE_FILES,
             "WATCHDOG_RECOVERY_SOURCE_SCOPE_INVALID")
        git("merge-base", "--is-ancestor", baseline, candidate)
        need(set(git("diff","--no-renames","--name-only",baseline,candidate).decode().splitlines())
             == WATCHDOG_RECOVERY_SCOPE_FILES, "WATCHDOG_RECOVERY_SOURCE_DELTA_CHANGED")
        return
    if baseline == BREAKER_CUSTODY_BASELINE:
        need(set(source_files) == BREAKER_CUSTODY_SCOPE_FILES, "BREAKER_CUSTODY_SCOPE_INVALID")
        return review_breaker_custody_delta(git, candidate)
    if baseline == CLOSED_LOOP_BASELINE:
        need(set(source_files) == CLOSED_LOOP_SCOPE_FILES, "CLOSED_LOOP_SCOPE_INVALID")
        return review_closed_loop_delta(git, candidate)
    changed = set(git("diff", "--name-only", baseline, candidate).decode().splitlines())
    if changed == source_files:
        return
    need(baseline == SOURCE_INTEGRATION_BASELINE
         and set(source_files) == SOURCE_INTEGRATION_SCOPE_FILES
         and changed == set(source_files) | SOURCE_METADATA_PATHS,
         "UNREVIEWED_SOURCE_CHANGE")
    # These records are never loaded into the installation source map. Verify
    # ordinary tracked blobs and constrain the change to the validated-source
    # evidence fields; neither production state nor arbitrary Markdown may drift.
    json_path = "docs/control/AUTOMATED-CHANGE-STATE.json"
    md_path = "docs/control/AUTOMATED-CHANGE-STATE.md"
    for revision in (baseline, candidate):
        for path in SOURCE_METADATA_PATHS:
            entry = git("ls-tree", revision, "--", path).decode().strip()
            need(re.fullmatch(r"100644 blob [0-9a-f]{40}\t" + re.escape(path), entry)
                 is not None, "SOURCE_METADATA_NOT_REGULAR_BLOB")
    old = json.loads(git("show", baseline + ":" + json_path))
    new = json.loads(git("show", candidate + ":" + json_path))
    need(isinstance(old, dict) and isinstance(new, dict)
         and old.keys() == new.keys()
         and {k:v for k,v in old.items() if k != "validated_source"}
             == {k:v for k,v in new.items() if k != "validated_source"},
         "SOURCE_METADATA_PRODUCTION_OR_SCHEMA_CHANGED")
    a, b = old.get("validated_source"), new.get("validated_source")
    keys = {"revision", "status", "workflow", "workflow_run_id",
            "workflow_url", "observed_at"}
    for value in (a, b):
        need(isinstance(value, dict) and set(value) == keys
             and all(isinstance(v, str) for v in value.values())
             and value["status"] == "ci_passed"
             and value["workflow"] == "Validate Jason"
             and re.fullmatch(r"[0-9a-f]{40}", value["revision"]) is not None
             and re.fullmatch(r"[0-9]+", value["workflow_run_id"]) is not None
             and value["workflow_url"] == "https://github.com/al-teamaot-com/jason/actions/runs/" + value["workflow_run_id"],
             "SOURCE_METADATA_EVIDENCE_SHAPE")
        try:
            timestamp = datetime.fromisoformat(value["observed_at"])
            need(timestamp.utcoffset() is not None, "SOURCE_METADATA_TIMESTAMP")
        except (ValueError, TypeError):
            need(False, "SOURCE_METADATA_TIMESTAMP")
    old_md = git("show", baseline + ":" + md_path).decode()
    new_md = git("show", candidate + ":" + md_path).decode()
    heading = "## Latest validated source\n"
    next_heading = "## Latest production alignment\n"
    need(old_md.count(heading) == 1 and old_md.count(next_heading) == 1,
         "SOURCE_METADATA_MARKDOWN_LAYOUT")
    prefix, section = old_md.split(heading, 1)
    body, suffix = section.split(next_heading, 1)
    for label, key in (("Revision", "revision"), ("Workflow run", "workflow_run_id"),
                       ("Observed", "observed_at")):
        line = "- " + label + ": `" + a[key] + "`\n"
        need(body.count(line) == 1, "SOURCE_METADATA_MARKDOWN_EVIDENCE")
        body = body.replace(line, "- " + label + ": `" + b[key] + "`\n", 1)
    need(new_md == prefix + heading + body + next_heading + suffix,
         "SOURCE_METADATA_MARKDOWN_UNREVIEWED_CHANGE")


RETENTION_SOURCE_FILES = frozenset({
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/rollback_retention_plan.py",
    "tools/rollback_retention_native.py",
    "tools/production_freeze_retirement.py",
    "config/operations/rollback-retention-v1.json",
    "config/operations/rollback-retention-v2.json",
    "config/operations/rollback-capacity-reservation-v1.json",
})


RETENTION_SCHEDULER_SOURCE_FILES = frozenset(RETENTION_SOURCE_FILES | {
    "tools/rollback_retention_schedule_install.py",
    "tools/scoped_backport_coordinated_host.py",
    "tools/scoped_backport_coordinated_root.py",
})

RETENTION_MAINTENANCE_SOURCE_FILES = frozenset(RETENTION_SOURCE_FILES | {
    "config/operations/rollback-retention-maintenance-v1.json",
})


def source_review(candidate, p, *, recovery=False, baseline=BASELINE, source_files=SOURCE_FILES,
                  supporting_files=frozenset(), operation_profile=None,
                  inflight_continuation=False):
    git = lambda *args: p["git"](REPO, *args)
    # Continuation never creates a new Owner scope. Only typed maintenance
    # operations already in apply-after-Owner or immutable --resume may use it.
    need(not inflight_continuation or (not recovery and not supporting_files
         and operation_profile in ("rollback-retention-v1",
                                   "rollback-retention-scheduler-v1")),
         "UNAUTHORIZED_SOURCE_CONTINUATION")
    need(re.fullmatch("[0-9a-f]{40}", candidate) is not None and
         git("rev-parse", "HEAD").decode().strip() == candidate and
         not git("status", "--porcelain", "--untracked-files=all").strip() and
         git("remote", "get-url", "origin").decode().strip() == "https://github.com/al-teamaot-com/jason.git" and
         git("rev-parse", "--is-shallow-repository").decode().strip() == "false",
         "PROTECTED_CHECKOUT_NOT_EXACT")
    if operation_profile is None:
        reviewed_source_delta(git, baseline, candidate, source_files)
    else:
        # Reusable fixed maintenance source closure, not a successor delta.
        # Every operation still requires exact current protected main CI and
        # hash-bound source, configuration and authenticated execution scope.
        need(((operation_profile == "rollback-retention-v1" and set(source_files) == RETENTION_SOURCE_FILES)
              or (operation_profile == "rollback-retention-scheduler-v1" and set(source_files) == RETENTION_SCHEDULER_SOURCE_FILES)
              or (operation_profile == "rollback-retention-maintenance-v1" and set(source_files) == RETENTION_MAINTENANCE_SOURCE_FILES)
              or (operation_profile == "engineering-retirement-v1" and set(source_files) == RETIRE_SOURCE_FILES)
              or (operation_profile == "retired-manager-refresh-v1" and set(source_files) == RETIRED_MANAGER_REFRESH_SOURCES)
              or (operation_profile == "retired-manager-advance-v2" and set(source_files) == RETIRED_MANAGER_ADVANCE_SOURCES)
              or (operation_profile == "native-readback-adoption-v1" and set(source_files) == READBACK_ADOPTION_SOURCE_FILES)
              or (operation_profile == "normal-release-channel-v1" and set(source_files) == RELEASE_CHANNEL_POLICY_SOURCES))
             and not supporting_files
             and (not recovery or operation_profile in ("engineering-retirement-v1",
                                                          "retired-manager-refresh-v1",
                                                          "retired-manager-advance-v2",
                                                          "native-readback-adoption-v1",
                                                          "normal-release-channel-v1")),
             "RETENTION_SOURCE_PROFILE")
    if not recovery:
        helper_path = p["NATIVE"] / "pmv4_e_ci_refresh.py"
        helper = p["native_code"](helper_path, str(helper_path), 0, 0o444)
        attestor = helper["load_pinned_attestor"](helper["SOURCE"], production=True)
        helper["paginate_required_checks"](attestor)
        ci = attestor["verify_ci"](candidate)
        need(ci["candidate_sha"] == candidate and ci["required_ci_passed"] is True and
             ci["protected_main_ancestor"] is True,
             "CURRENT_MAIN_CI_NOT_EXACT")
        def remote():
            result=p["command"]([*p["USER"], "/usr/bin/git", "ls-remote",
                 "https://github.com/al-teamaot-com/jason.git", "refs/heads/main"]).decode().split()
            need(len(result)==2 and result[1]=="refs/heads/main"
                 and re.fullmatch(r"[0-9a-f]{40}",result[0]),"CURRENT_MAIN_SOURCE_UNAVAILABLE")
            return result[0]
        if not inflight_continuation:
            need(ci["protected_main"] == candidate and remote()==candidate,
                 "CURRENT_MAIN_CI_NOT_EXACT")
        else:
            # The signed candidate's immutable source is still loaded and
            # byte-equal. A bounded in-flight continuation may accept *only*
            # a fully signed descendant with every reviewed/control path
            # untouched across its entire history. Never alter Git evidence.
            verifier=load(git("show",candidate+":tools/rollback_retention_plan.py"),
                          REPO/"tools/rollback_retention_plan.py")
            for attempt in range(30):
                head=remote()
                try:
                    verifier["verify_source_continuity"](candidate,head,git=git,
                        checked_remote=remote,protected_paths=set(source_files),
                        verify_ci=attestor["verify_ci"])
                    break
                except PermissionError as error:
                    if ("SOURCE_CONTINUITY_PROTECTED_CI" in str(error)
                            and attempt<29):
                        time.sleep(12)
                        continue
                    raise
            else:
                need(False,"CURRENT_MAIN_CONTINUATION_TIMED_OUT")
    files = {}
    need(not (set(source_files) & set(supporting_files)), "DUPLICATE_SOURCE_REVIEW_PATH")
    for name in sorted(set(source_files) | set(supporting_files)):
        raw = git("show", candidate + ":" + name)
        if name in supporting_files:
            supporting_baseline=(POST_RETIREMENT_SOURCE_BASELINE
                                 if baseline==POST_RETIREMENT_MANAGER_BASELINE else baseline)
            need(raw == git("show", supporting_baseline + ":" + name), "SUPPORTING_SOURCE_CHANGED")
        need(raw == p["read"](REPO / name, 1000, source=True), "SOURCE_BYTES_CHANGED")
        files[name] = raw
    need(files["tools/pmv4_e_engineering_manager_install.py"] == Path(__file__).read_bytes(),
         "EXECUTED_INSTALLER_CHANGED")
    return files


class NativeAdapter:
    def __init__(self, candidate, n, p, code):
        self.candidate = candidate
        self.n, self.p, self.code = n, p, code
        self.g = load(code["tools/pmv4_e_engineering_manager_guard.py"],
                      REPO / "tools/pmv4_e_engineering_manager_guard.py")
        self.m = load(code["tools/pmv4_e_engineering_manager_relocation.py"],
                      REPO / "tools/pmv4_e_engineering_manager_relocation.py")
        self.t = load(code["tools/pmv4_e_engineering_manager_transaction.py"],
                      REPO / "tools/pmv4_e_engineering_manager_transaction.py")
        self.release = ROOT / "releases" / candidate / "tools"
        self.directory = STATE / candidate
        self.lock = None
        self.actor = None
        self.plan = None
        self.before = self.after = None
        self.receipt_bytes = None

    def command(self, args, timeout=90):
        return self.p["command"](list(args), timeout=timeout)

    def systemctl(self, args, user=False, timeout=90):
        return self.command([*(self.p["USER"] if user else ()), "/usr/bin/systemctl",
                             *(["--user"] if user else []), *args], timeout)

    def properties(self, name, user):
        keys = ("LoadState", "ActiveState", "MainPID", "UnitFileState", "FragmentPath", "DropInPaths")
        data = self.systemctl(["show", name, *["-p" + k for k in keys]], user)
        return dict(x.split("=", 1) for x in data.decode().splitlines() if "=" in x)

    def inspect(self):
        p = self.p
        need(not os.path.lexists(ROOT) and not os.path.lexists(RECEIPT)
             and not os.path.lexists(self.directory), "SUCCESSOR_ALREADY_PRESENT")
        self.n["directory"](STATE.parent, 0o700)
        need(digest(p["read"](STAGE_E, 0, 0o444)) == STAGE_SHA, "STAGE_E_CHANGED")
        need(digest(p["read"](PARALLEL / "result.json", 0, 0o600)) == PARALLEL_RESULT_SHA,
             "PARALLEL_RECEIPT_CHANGED")
        need(digest(p["read"](PARALLEL / "approval.json", 0, 0o600)) ==
             "07b2b023a3fd2b4373a9b098c471f0d57184dc28ce3dbcba6cabf509a5fb2dd1",
             "PARALLEL_APPROVAL_CHANGED")
        before = {}
        for target, (uid, mode, pin) in OLD.items():
            v = snapshot(target)
            need(v is not None and v[1:] == (uid, uid, mode) and digest(v[0]) == pin,
                 "PINNED_BEFORE_CHANGED:" + target.name)
            before[target] = v
        for name in UNITS:
            old = self.properties(name, True); new = self.properties(name, False)
            need(old.get("LoadState") == "loaded" and old.get("FragmentPath") == str(USER_UNITS / name),
                 "OLD_UNIT_CHANGED")
            need(new.get("LoadState") == "not-found" and new.get("ActiveState") == "inactive",
                 "SYSTEM_COUNTERPART_ALREADY_EXISTS")
            if name in TIMERS:
                need(old.get("ActiveState") == "active" and old.get("UnitFileState") == "enabled",
                     "OLD_TIMER_NOT_ENABLED")
            else:
                need(old.get("ActiveState") == "inactive" and old.get("MainPID") == "0",
                     "OLD_SERVICE_NOT_QUIESCENT")
            want = str(DROPIN) if name == SERVICES[1] else ""
            need(old.get("DropInPaths", "") == want, "OLD_DROPIN_CHANGED")
        protected = p["protected_health"](expected_guard_sha=p["GUARD_AFTER_SHA"])
        control = json.loads(p["read"](MANAGER / "production-control-state.json", 0, 0o600))
        profile_raw = p["read"](PROFILE, 0)
        new_env = self.t["monitoring_environment"](before[ENV][0], profile_raw,
                                                    control["last_known_good"]["manifest"])
        new_policy = self.m["desired_state_delta"](json.loads(before[POLICY][0]))
        after = {k: None if k.parent == USER_UNITS or k == DROPIN else v for k, v in before.items()}
        after[POLICY] = image(json.dumps(new_policy, sort_keys=True, indent=2).encode()+b"\n", 0, 0o600)
        after[ENV] = image(new_env, 0, 0o644)
        source_units = self.m["units"](REPO)
        unit_hashes = {}
        for name in UNITS:
            rel = "infrastructure/pmv4-e-engineering-manager/systemd/" + name
            raw = self.code[rel]
            need(raw == source_units[rel], "GENERATED_UNIT_MISMATCH")
            after[SYSTEM_UNITS / name] = image(raw, 0, 0o644)
            unit_hashes[name] = digest(raw)
        artifacts = {}
        for name, mode in (("release_manager_host_runner.py", 0o755),
                           ("jason_self_heal_watchdog.py", 0o700), (CLIENT, 0o600)):
            raw = self.code["tools/" + name]
            after[LIB / name] = image(raw, 1000, mode)
            after[self.release / name] = image(raw, 0, 0o444)
            artifacts[name] = digest(raw)
        for name, (mode, pin) in PARALLEL_FILES.items():
            raw = p["read"](LIB / name, 1000, mode)
            need(digest(raw) == pin, "PARALLEL_ARTIFACT_CHANGED")
            after[self.release / name] = image(raw, 0, 0o444)
            artifacts[name] = pin
        after[ROOT / "manager_guard.py"] = image(self.code["tools/pmv4_e_engineering_manager_guard.py"], 0, 0o444)
        for path in after:
            if path not in before:
                need(snapshot(path) is None, "NEW_TARGET_EXISTS:" + path.name)
                before[path] = None
        before[RECEIPT] = None
        # The receipt is constructed only after native Owner verification.
        plan = {"action": ACTION, "policy": {"candidate_sha": self.candidate, "rollback_sha": LKG},
                "old_user_timers": list(TIMERS), "new_system_timers": list(TIMERS), "services": list(SERVICES),
                "production_authority": False, "provider_writes": False, "runtime_or_mcp_restart_allowed": False,
                "freeze_or_hold_change": False, "monitoring_restart": EXPORTER,
                "pause_preserved_during_cutover": True, "rollback_authorized": True,
                "queue_cutover": False, "resume_after_cutover": True,
                "resume_target": str(PAUSE), "resume_before_sha256": OLD[PAUSE][2],
                "resume_only_after_native_cutover_verification": True,
                "readonly_systemd_acceptance_probe":"jason-engineering-manager-readonly-acceptance",
                "restore_pause_on_failed_scheduled_acceptance": True,
                "installation_targets": [str(x) for x in sorted(before)],
                "before": {str(k): describe(v) for k,v in before.items()},
                "after": {str(k): describe(v) for k,v in after.items()},
                "root_receipt_recipe": {"stage_e_sha256": STAGE_SHA,
                    "parallel_result_sha256": PARALLEL_RESULT_SHA, "unit_sha256": unit_hashes,
                    "artifact_sha256": artifacts, "effective_policy_sha256": digest(after[POLICY][0]),
                    "guard_sha256": digest(after[ROOT / "manager_guard.py"][0])},
                "protected_health": protected,
                "source_hashes": {k:digest(v) for k,v in self.code.items()},
                "rollback": "restore exact reviewed file images and original user timers; preserve pause, freeze, hold and runtime; native revalidation only"}
        return plan, before, after

    def verify_owner_and_before(self, plan, sha):
        need(self.actor is not None and self.plan == plan and self.t["verify_plan"](plan) == sha,
             "OWNER_SCOPE_UNVERIFIED")
        self.lock = self.n["locks"](); self.lock.__enter__()
        try:
            need(source_review(self.candidate, self.p) == self.code, "APPROVED_SOURCE_CHANGED")
            again, self.before, self.after = self.inspect()
            need(again == plan, "APPROVED_SCOPE_CHANGED")
        except BaseException:
            self.release_lock()
            raise
        return True

    def release_lock(self):
        if self.lock is not None:
            self.lock.__exit__(None, None, None); self.lock = None

    def persist_before_images(self, plan):
        if not STATE.exists():
            STATE.mkdir(mode=0o700); self.n["sync_dir"](STATE.parent)
        self.n["directory"](STATE, 0o700)
        self.directory.mkdir(mode=0o700)
        self.n["sync_dir"](STATE)
        record = {"scope": plan, "scope_sha256": self.t["verify_plan"](plan),
                  "owner_oid": self.actor, "approved_at": stamp(),
                  "before_images": encode(self.before), "after_images": encode(self.after)}
        raw = canon(record)
        self.n["write"](self.directory/"approval.json", raw, 0o400)
        receipt = {"schema_version":"1.0","action":ACTION,"status":"accepted",
                   "candidate_sha":self.candidate,"rollback_sha":LKG,
                   "scope_sha256":record["scope_sha256"],"approval_sha256":digest(raw),
                   **plan["root_receipt_recipe"],"accepted_at":stamp()}
        self.g["validate_receipt"](receipt)
        self.receipt_bytes = canon(receipt)
        self.after[RECEIPT] = image(self.receipt_bytes, 0, 0o444)
        self.n["write"](self.directory/"receipt-image.json", self.receipt_bytes, 0o400)

    def stop_old_timers(self, names):
        need(tuple(names) == TIMERS, "OLD_TIMER_SCOPE")
        self.systemctl(["disable", "--now", *names], True)

    def verify_old_services_quiescent(self, names):
        need(tuple(names) == SERVICES, "OLD_SERVICE_SCOPE")
        for _ in range(30):
            if all(self.properties(n, True).get("ActiveState") == "inactive" and
                   self.properties(n, True).get("MainPID") == "0" for n in names):
                return
            time.sleep(1)
        need(False, "OLD_SERVICE_DID_NOT_QUIESCE")

    def publish_files_without_receipt(self, plan):
        for d in (ROOT, ROOT/"releases", self.release.parent, self.release):
            d.mkdir(mode=0o755); self.n["sync_dir"](d.parent)
        for path in self.after:
            if path != RECEIPT and self.before[path] != self.after[path]:
                replace_exact(path, self.before[path], self.after[path], self.p["rename_noreplace"])

    def reload_managers(self):
        self.systemctl(["daemon-reload"], True)
        self.systemctl(["daemon-reload"])

    def verify_old_units_retired(self, names):
        need(set(names) == set(UNITS), "RETIRED_SCOPE")
        for name in names:
            props = self.properties(name, True)
            need(props.get("LoadState") == "not-found" and props.get("ActiveState") == "inactive"
                 and not props.get("FragmentPath") and not props.get("DropInPaths"), "OLD_UNIT_NOT_RETIRED")

    def enable_new_system_timers(self, names):
        need(tuple(names) == TIMERS, "SYSTEM_TIMER_SCOPE")
        self.systemctl(["enable", "--now", *names])

    def verify_new_timers(self, names):
        for name in names:
            row = self.properties(name, False)
            need(row.get("ActiveState") == "active" and row.get("UnitFileState") == "enabled",
                 "SYSTEM_TIMER_NOT_ENABLED")

    def restart_exact_monitoring_exporter(self):
        self.systemctl(["restart", EXPORTER])

    def verify_approved_monitoring_expectations(self):
        probe = ("import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:9467/metrics',timeout=8); "
                 "s=r.read(2000000).decode(); a=s.splitlines(); "
                 "assert all('jason_mcp_contract{check=\"'+k+'\"} 1' in a or "
                 "'jason_mcp_contract{check=\"'+k+'\"} 1.0' in a for k in ('image','provider_profile','source_revision')); "
                 "print('MCP_EXPECTATIONS_VERIFIED')")
        for _ in range(20):
            try:
                raw = self.command([*self.p["USER"], "/usr/bin/python3", "-I", "-B", "-c", probe], 12)
                if raw.strip() == b"MCP_EXPECTATIONS_VERIFIED":
                    return
            except (OSError, PermissionError, subprocess.SubprocessError):
                pass
            time.sleep(2)
        need(False, "MONITORING_CONTRACT_NOT_VERIFIED")

    def publish_exact_native_receipt(self, plan, sha):
        need(self.after[RECEIPT][0] == self.receipt_bytes and
             json.loads(self.receipt_bytes)["scope_sha256"] == sha, "RECEIPT_SCOPE_CHANGED")
        replace_exact(RECEIPT, None, self.after[RECEIPT], self.p["rename_noreplace"])

    def verify_successor_topology_and_source(self, *, resumed=False):
        raw = self.command([*self.p["USER"], "/usr/bin/python3", "-I", "-B",
                            str(ROOT/"manager_guard.py"), "--status"], 130)
        proof = json.loads(raw)
        need(proof.get("status") == "verified_system_manager" and proof.get("candidate_sha") == self.candidate
             and proof.get("production_authority") is False, "SUCCESSOR_GUARD_DENIED")
        for path, value in self.after.items():
            expected = None if resumed and path == PAUSE else value
            need(snapshot(path) == expected, "INSTALLED_FILE_READBACK_CHANGED")
        code = ("import json,sys;sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                "import jason_self_heal_watchdog as w;f,e=w.production_convergence_failures();"
                "print(json.dumps({'failures':f,'mode':e.get('pmv4_e_controlplane_mode')}))")
        row = json.loads(self.command([*self.p["USER"], "/usr/bin/python3", "-I", "-B", "-c", code], 180))
        need(row == {"failures": [], "mode": "replacement"}, "WATCHDOG_CONVERGENCE_NOT_VERIFIED")

    def verify_preserved_pause_and_controls(self):
        need(snapshot(PAUSE) == self.before[PAUSE], "PAUSE_CHANGED")
        need(self.p["control_bytes"]() == self.plan["protected_health"]["controls"], "PROTECTED_CONTROL_CHANGED")

    def native_revalidation(self):
        self.systemctl(["start", "jason-production-drift-watchdog.service"])
        code = ("import json,sys;from pathlib import Path;sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                "import release_manager_host_runner as r;"
                "r.request_root_control_transition(Path(sys.argv[1]),action='revalidate',revision=sys.argv[2]);"
                "print('NATIVE_REVALIDATION_REQUEST_ACCEPTED')")
        self.command([*self.p["USER"], "/usr/bin/python3", "-I", "-B", "-c", code, str(MANAGER), LKG], 145)
        for _ in range(30):
            row = json.loads(self.p["read"](MANAGER/"protected-readback/production-control-state.json",1000,0o600))
            drift = json.loads(self.p["read"](MANAGER/"protected-readback/production-drift.json",1000,0o600))
            if (row.get("circuit_breaker",{}).get("state") == "closed" and
                row.get("circuit_breaker",{}).get("revalidated_revision") == LKG and
                drift.get("status") == "pass" and drift.get("problems") == []):
                return
            time.sleep(1)
        need(False, "NATIVE_REVALIDATION_READBACK_FAILED")

    def verify_native_drift_and_lkg(self):
        # Independent read-only evaluation under the same native lock, then
        # release it before requesting the existing root transition.
        guard = Path("/opt/jason/current/tools/production_drift_guard.py")
        need(digest(self.p["read"](guard,0)) == self.p["PINNED"][str(guard)], "NATIVE_DRIFT_CODE_CHANGED")
        row = json.loads(self.command(["/usr/bin/python3", str(guard), "--config", str(POLICY)], 75))
        need(row.get("status") == "pass" and row.get("problems") == [], "NATIVE_DRIFT_DENIED")
        self.release_lock()
        self.native_revalidation()
        self.verify_preserved_pause_and_controls()
        self.verify_successor_topology_and_source()
        # Independently preserve exact container identities/images/start times.
        data = json.loads(self.command(["/usr/bin/docker", "inspect", "--type", "container", *self.p["PEERS"]]))
        peers = {r["Name"].lstrip("/"): {"id": r["Id"], "image": r["Image"],
                 "started_at": r["State"]["StartedAt"]} for r in data}
        need(peers == self.plan["protected_health"]["protected_peers"] and
             all(r["State"]["Running"] is True and (r["State"].get("Health") or {}).get("Status") in ("healthy",None)
                 for r in data), "PROTECTED_PEERS_CHANGED")

    def record_cutover_verified(self):
        self.n["write"](self.directory/"result.json",
                        canon({"status":"cutover_verified_paused","scope_sha256":self.t["verify_plan"](self.plan),
                               "at":stamp(),"live_scheduler_unpaused":False,"production_authority":False}),0o400)

    def restore_before_images_and_topology(self, plan):
        if self.lock is None:
            self.lock = self.n["locks"](); self.lock.__enter__()
        # Only an authenticated native transaction may call rollback. Refuse
        # all foreign file images before any restorative write.
        need(self.before is not None and self.after is not None, "ROLLBACK_IMAGES_MISSING")
        for path, old in self.before.items():
            new = self.after.get(path)
            need(snapshot(path) in (old,new), "FOREIGN_ROLLBACK_IMAGE:" + path.name)
        for path, old in self.before.items():
            cleanup_staged(path,(old,self.after.get(path)))
        # Remove admission first so no new system worker can launch.
        if snapshot(RECEIPT) is not None:
            replace_exact(RECEIPT,self.after[RECEIPT],None,self.p["rename_noreplace"])
        for name in TIMERS:
            if self.properties(name,False).get("LoadState") == "loaded":
                self.systemctl(["disable","--now",name])
        for _ in range(30):
            if all(self.properties(n,False).get("ActiveState") in ("inactive","failed")
                   and self.properties(n,False).get("MainPID","0") in ("","0") for n in SERVICES):
                break
            time.sleep(1)
        else:
            need(False,"ROLLBACK_WORKER_NOT_QUIESCENT")
        for path in reversed(list(self.after)):
            if path == RECEIPT: continue
            current = snapshot(path)
            if current != self.before[path]:
                replace_exact(path,current,self.before[path],self.p["rename_noreplace"])
        for d in (self.release,self.release.parent,ROOT/"releases",ROOT):
            if d.exists(): d.rmdir(); self.n["sync_dir"](d.parent)
        self.reload_managers()
        self.systemctl(["enable","--now",*TIMERS],True)
        # Reset only the failed relocated service latches, never the breaker.
        for name in SERVICES:
            if self.properties(name,False).get("ActiveState") == "failed":
                self.systemctl(["reset-failed",name])
        self.restart_exact_monitoring_exporter()
        self.release_lock()
        self.native_revalidation()

    def verify_rollback_and_preserved_controls(self):
        need(all(snapshot(p)==v for p,v in self.before.items()),"ROLLBACK_BYTES_CHANGED")
        self.verify_preserved_pause_and_controls()
        need(all(self.properties(n,True).get("ActiveState")=="active" for n in TIMERS),
             "ROLLBACK_TIMER_NOT_ACTIVE")

    def record_rollback(self):
        self.n["write"](self.directory/"rollback.json",
                        canon({"status":"original_topology_restored","scope_sha256":self.t["verify_plan"](self.plan),
                               "at":stamp(),"production_authority":False}),0o400)


    def load_record(self):
        self.n["directory"](STATE,0o700); self.n["directory"](self.directory,0o700)
        raw = self.n["read"](self.directory/"approval.json",0,0o400,8_000_000)
        record = json.loads(raw)
        plan = record["scope"]
        sha = self.t["verify_plan"](plan)
        need(sha == record["scope_sha256"] and plan["policy"]["candidate_sha"] == self.candidate
             and re.fullmatch("[0-9a-f-]{36}",str(record.get("owner_oid",""))) is not None
             and plan.get("rollback_authorized") is True
             and plan["source_hashes"] == {k:digest(v) for k,v in self.code.items()}
             and set(plan["installation_targets"]) == {str(p) for p in target_set(self.candidate)},
             "RECOVERY_APPROVAL_IDENTITY")
        self.plan = plan
        self.actor = record["owner_oid"]
        self.before = decode(record["before_images"],target_set(self.candidate))
        self.after = decode(record["after_images"],target_set(self.candidate)-{RECEIPT})
        need({str(k):describe(v) for k,v in self.before.items()} == plan["before"]
             and {str(k):describe(v) for k,v in self.after.items()} == plan["after"],
             "RECOVERY_FILE_IMAGES_CHANGED")
        receipt = self.directory/"receipt-image.json"
        if receipt.exists():
            self.receipt_bytes = self.n["read"](receipt,0,0o400)
            row = self.g["validate_receipt"](json.loads(self.receipt_bytes))
            need(row["approval_sha256"] == digest(raw) and row["scope_sha256"] == sha
                 and row["candidate_sha"] == self.candidate
                 and all(row[k]==v for k,v in plan["root_receipt_recipe"].items()),
                 "RECOVERY_RECEIPT_IDENTITY")
            self.after[RECEIPT] = image(self.receipt_bytes,0,0o444)
        else:
            self.after[RECEIPT] = None
        return sha

    def recover(self):
        self.load_record()
        need(not os.path.lexists(self.directory/"result.json")
             and not os.path.lexists(self.directory/"rollback.json"),"RECOVERY_ALREADY_TERMINAL")
        if self.receipt_bytes is None:
            # The receipt image is persisted before any production mutation.
            need(all(snapshot(p)==v for p,v in self.before.items()),"MUTATION_BEFORE_DURABLE_RECEIPT")
            self.record_rollback()
            return
        try:
            self.restore_before_images_and_topology(self.plan)
            self.verify_rollback_and_preserved_controls()
            self.record_rollback()
        finally:
            self.release_lock()

    def resume_verified_cutover(self):
        # The same native exact Owner approval explicitly includes resume after
        # successful cutover. This is not a fresh or standing approval.
        sha = self.load_record()
        need(self.plan.get("resume_after_cutover") is True
             and self.plan.get("resume_target") == str(PAUSE)
             and self.plan.get("resume_before_sha256") == OLD[PAUSE][2]
             and self.plan.get("resume_only_after_native_cutover_verification") is True
             and not os.path.lexists(self.directory/"rollback.json"),"RESUME_SCOPE_NOT_AUTHORIZED")
        result = json.loads(self.n["read"](self.directory/"result.json",0,0o400))
        need(result.get("status")=="cutover_verified_paused" and result.get("scope_sha256")==sha,
             "CUTOVER_NOT_VERIFIED")
        with self.n["locks"]():
            need(not os.path.lexists(self.directory/"activation.json"),"RESUME_ALREADY_RECORDED")
            self.verify_successor_topology_and_source()
            self.verify_preserved_pause_and_controls()
            row = json.loads(self.p["read"](MANAGER/"production-control-state.json",0,0o600))
            need(row.get("circuit_breaker",{}).get("state")=="closed"
                 and row.get("circuit_breaker",{}).get("revalidated_revision")==LKG,
                 "NATIVE_BREAKER_NOT_REVALIDATED")
            drift = json.loads(self.p["read"](MANAGER/"production-drift.json",0,0o600))
            age = (datetime.now(timezone.utc)-datetime.fromisoformat(drift["observed_at"])).total_seconds()
            need(drift.get("status")=="pass" and drift.get("problems")==[] and 0<=age<=120,
                 "NATIVE_DRIFT_NOT_FRESH")
            need(self.properties(SERVICES[0],False).get("ActiveState")=="inactive",
                 "ENGINEERING_NOT_QUIESCENT")
            # Read-only production health verification; no watchdog recovery or
            # provider mutation is invoked by this probe.
            probe=("import json,sys;sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                   "import owner_approved_development_worker as w;from pathlib import Path;"
                   "print(json.dumps(w.verified_development_health(Path('/var/lib/jason/openclaw/support-repair'))))")
            # Test the actual system-manager mount namespace, not the shell
            # namespace that hid the first scheduled failure.
            probe=("import os,sys,json;from pathlib import Path;"
                   "assert os.getuid()==os.getgid()==1000;"
                   "assert Path('/etc/jason-owner-release/pmv4-e/replacement-retirement-accepted.json').stat().st_uid==0;"
                   "assert 'NoNewPrivs:\t1' in Path('/proc/self/status').read_text();"
                   "p=Path('/home/al/.local/lib/jason/engineering-worker-source');"
                   "assert bool(os.statvfs(p).f_flag&os.ST_RDONLY) and os.access(p/'.git',os.W_OK);"
                   +probe)
            health=json.loads(self.command(["/usr/bin/systemd-run","--quiet","--wait","--pipe","--collect",
                "--unit=jason-engineering-manager-readonly-acceptance",
                "-p","User=al","-p","Group=al","-p","NoNewPrivileges=yes","-p","PrivateTmp=yes",
                "-p","ProtectSystem=strict","-p","ProtectHome=read-only",
                "-p","Environment=HOME=/home/al",
                "-p","Environment=XDG_RUNTIME_DIR=/run/user/1000",
                "-p","Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
                "-p","ReadWritePaths=/home/al/.local/lib/jason/engineering-worker-source/.git",
                "/usr/bin/python3","-I","-B","-c",probe],150))
            need(health.get("verified") is True and health.get("production_authority") is False,
                 "SYSTEM_MANAGER_DEVELOPMENT_HEALTH_NOT_VERIFIED")
            # Persist the exact rollback image before unlink; if any write
            # after removal fails, restore the pause immediately.
            attempt=self.directory/"activation-attempt.json"
            need(not os.path.lexists(attempt),"ACTIVATION_ATTEMPT_REQUIRES_RECOVERY")
            self.n["write"](attempt,canon({"scope_sha256":sha,"pause_sha256":OLD[PAUSE][2],
                                           "at":stamp(),"rollback_authorized":True}),0o400)
            try:
                replace_exact(PAUSE,self.before[PAUSE],None,self.p["rename_noreplace"])
                self.n["write"](self.directory/"activation.json",
                    canon({"status":"resumed_pending_scheduled_acceptance","scope_sha256":sha,
                           "at":stamp(),"production_authority":False}),0o400)
            except BaseException:
                if snapshot(PAUSE) is None:
                    replace_exact(PAUSE,None,self.before[PAUSE],self.p["rename_noreplace"])
                raise


    def verify_activation(self):
        sha=self.load_record()
        act=json.loads(self.n["read"](self.directory/"activation.json",0,0o400))
        need(act.get("scope_sha256")==sha and act.get("status")=="resumed_pending_scheduled_acceptance",
             "ACTIVATION_RECEIPT_INVALID")
        start=datetime.fromisoformat(act["at"])
        need(snapshot(PAUSE) is None,"ACTIVATION_PAUSED")
        self.verify_successor_topology_and_source(resumed=True)
        state_dir=PAUSE.parent
        states={}
        for name in ("pmv3-engineering-controller-state.json","engineering-pipeline-state.json",
                     "development-state.json"):
            states[name]=json.loads(self.p["read"](state_dir/name,1000,0o600))
        controller=states["pmv3-engineering-controller-state.json"]
        pipeline=states["engineering-pipeline-state.json"]
        development=states["development-state.json"]
        admission=development.get("dependency_admission") or {}
        health=admission.get("production_health_evidence") or {}
        def fresh(value):
            try:
                return datetime.fromisoformat(value.replace("Z","+00:00"))>=start
            except (AttributeError,ValueError,TypeError):
                return False
        timer=self.systemctl(["show",TIMERS[0],"-pLastTriggerUSec"]).decode().strip().partition("=")[2]
        try:
            timer_at=datetime.fromtimestamp(int(self.command(["/usr/bin/date","-d",timer,"+%s"]).decode()),timezone.utc)
        except (OSError,ValueError,PermissionError,subprocess.SubprocessError):
            timer_at=datetime.fromtimestamp(0,timezone.utc)
        service=self.systemctl(["show",SERVICES[0],"-pActiveState","-pResult","-pExecMainStatus",
                                "-pConditionResult","-pMainPID"]).decode()
        svc=dict(x.split("=",1) for x in service.splitlines() if "=" in x)
        drift=json.loads(self.p["read"](MANAGER/"production-drift.json",0,0o600))
        control=json.loads(self.p["read"](MANAGER/"production-control-state.json",0,0o600))
        fresh_admission=(fresh(admission.get("observed_at")) and health.get("verified") is True
                         and admission.get("production_authority") is False)
        holds=admission.get("active_editor_holds") or {}
        records=development.get("items") or {}
        editor={"identified","diagnosing","implementing","ci_repair_needed","ci_repairing"}
        conflicts=admission.get("existing_conflicts") or []
        def held(c):
            a,b=c["a"],c["b"]
            if records.get(a,{}).get("phase") not in editor and records.get(b,{}).get("phase") not in editor:
                return True
            return any(x.get("with")==b for x in holds.get(a,[])) or any(x.get("with")==a for x in holds.get(b,[]))
        peer_rows=json.loads(self.command(["/usr/bin/docker","inspect","--type","container",*self.p["PEERS"]]))
        peers={r["Name"].lstrip("/"):{"id":r["Id"],"image":r["Image"],"started_at":r["State"]["StartedAt"]}
               for r in peer_rows}
        controls=self.plan["protected_health"]["controls"]
        if getattr(self,"predecessor",None) in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            need(self.retired_control_snapshot()==controls,"POST_RETIREMENT_CONTROL_CHANGED")
        else:
            for path in (self.n["FREEZE"],self.n["HOLD"]):
                uid,mode,pin=self.p["CONTROLS"][path]
                need(digest(self.p["read"](path,uid,mode))==pin==controls[str(path)],"CONTROL_CHANGED")
        evidence={
            "normal_timer_invocation":timer_at>=start and fresh(controller.get("started_at"))
                 and svc.get("ConditionResult")=="yes",
            "native_manager_guard":"pass",
            "worker_identity":"al",
            "pipeline_completed":fresh(pipeline.get("finished_at")) and fresh(controller.get("finished_at"))
                 and svc.get("ActiveState")=="inactive" and svc.get("Result")=="success"
                 and svc.get("ExecMainStatus")=="0" and not pipeline.get("failed_control_stages")
                 and pipeline.get("stages",{}).get("development",{}).get("status")=="succeeded",
            "dependency_admission_verified":fresh_admission,
            "conflicting_work_blocked":all(held(c) for c in conflicts),
            "observed_conflict_count":len(conflicts),
            "protected_peers_unchanged":peers==self.plan["protected_health"]["protected_peers"],
            "native_drift":drift.get("status") if drift.get("problems")==[]
                and 0 <= (datetime.now(timezone.utc)-datetime.fromisoformat(drift["observed_at"])).total_seconds() <= 120 else "fail",
            "breaker":control.get("circuit_breaker",{}).get("state")
                if control.get("circuit_breaker",{}).get("revalidated_revision")==LKG else "unverified",
            "production_authority":False,
            "controller_status":controller.get("status"),
            "pipeline_status":pipeline.get("status"),
            "max_active_engineering":development.get("max_active_engineering"),
        }
        # The final acceptance receipt requires actual normal-cycle evidence;
        # it is not manufactured from source tests or service installation.
        if not all(evidence.get(k) is True for k in ("normal_timer_invocation","pipeline_completed",
                "dependency_admission_verified","conflicting_work_blocked","protected_peers_unchanged")) or \
                evidence["native_drift"]!="pass" or evidence["breaker"]!="closed":
            print(json.dumps({"status":"scheduled_acceptance_pending_or_failed","evidence":evidence},sort_keys=True))
            return False
        return self.record_scheduled_acceptance(sha,evidence,controller,pipeline,timer_at)

    def record_scheduled_acceptance(self,sha,evidence,controller,pipeline,timer_at):
        with self.n["locks"]():
            need(snapshot(PAUSE) is None,"ACTIVATION_PAUSED_DURING_ACCEPTANCE")
            if not os.path.lexists(self.directory/"scheduled-acceptance.json"):
                self.n["write"](self.directory/"scheduled-acceptance.json",canon({
                    "status":"scheduled_engineering_acceptance_verified","scope_sha256":sha,
                    "at":stamp(),"evidence":evidence}),0o400)
        print(json.dumps({"status":"scheduled_engineering_acceptance_verified","evidence":evidence},sort_keys=True))
        return True

    def restore_failed_activation_pause(self):
        sha=self.load_record()
        need(self.plan.get("restore_pause_on_failed_scheduled_acceptance") is True
             and not os.path.lexists(self.directory/"scheduled-acceptance.json"),"ACTIVATION_ROLLBACK_NOT_AUTHORIZED")
        attempt=json.loads(self.n["read"](self.directory/"activation-attempt.json",0,0o400))
        need(attempt.get("scope_sha256")==sha and attempt.get("pause_sha256")==OLD[PAUSE][2]
             and attempt.get("rollback_authorized") is True,"ACTIVATION_ROLLBACK_RECEIPT_INVALID")
        with self.n["locks"]():
            props=self.properties(SERVICES[0],False)
            control=json.loads(self.p["read"](MANAGER/"production-control-state.json",0,0o600))
            # Interrupted resume or an actual failed service/native breaker is
            # the only automatic authority to restore the already approved pause.
            interrupted=not os.path.lexists(self.directory/"activation.json")
            need(interrupted or props.get("ActiveState")=="failed"
                 or control.get("circuit_breaker",{}).get("state")=="open","NO_FAILED_ACTIVATION_EVIDENCE")
            need(snapshot(PAUSE) in (None,self.before[PAUSE]),"PAUSE_FOREIGN_IMAGE")
            if snapshot(PAUSE) is None:
                replace_exact(PAUSE,None,self.before[PAUSE],self.p["rename_noreplace"])
            if not os.path.lexists(self.directory/"activation-rollback.json"):
                self.n["write"](self.directory/"activation-rollback.json",canon({
                    "status":"original_pause_restored","scope_sha256":sha,"at":stamp(),
                    "reason":"interrupted_or_failed_live_acceptance","production_authority":False}),0o400)
            if props.get("ActiveState")=="failed" and props.get("MainPID","0") in ("","0"):
                self.systemctl(["reset-failed",SERVICES[0]])
        self.native_revalidation()
        self.verify_preserved_pause_and_controls()
        print("ENGINEERING_ACTIVATION_PAUSE_ROLLBACK_VERIFIED")




# Reuse the installed manager's native release/rollback primitives. This
# successor has no independent authority, generic file write or service CLI.
PIPELINE_BASELINE = "d46248cc20c5510d6686a7cb665f922f27268762"
PIPELINE_SCOPE_FILES = {
    "tools/engineering_pipeline.py",
    "tools/install_support_repair_host_worker.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/tests/test_engineering_pipeline.py",
    "tools/tests/test_pmv4_e_release_manager_convergence.py",
    "tools/tests/test_pmv4_e_watchdog_retarget.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_manager_relocation.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/jason-pmv4-engineering.service",
    ".github/workflows/pmv4-e-providerfree-scheduler-parity.yml",
    "docs/operations/PMv4-Engineering-Manager-Sandbox-Recovery-20261125.md",
}
TODO_CONFLICT_BASELINE = "0e8008f0a5577b4fd30804bbefe0db2134341778"
TODO_CONFLICT_WORKERS = frozenset({
    "todo_engineering_intake.py", "engineering_supervisor.py", "pmv3_engineering_controller.py",
})
TODO_CONFLICT_SCOPE_FILES = {
    "docs/operations/PMV3-Autonomous-TODO-Conflict-Isolation-20261104.md",
    "tools/engineering_supervisor.py",
    "tools/pmv3_engineering_controller.py",
    "tools/todo_engineering_intake.py",
    "tools/tests/test_engineering_supervisor.py",
    "tools/tests/test_pmv3_autonomous_stall.py",
    "tools/tests/test_todo_engineering_intake.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    ".github/workflows/pmv4-e-providerfree-scheduler-parity.yml",
}
TODO_CONFLICT_SUPPORTING_FILES = {
    "tools/engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/" + SERVICES[0],
}
RELEASE_RETRY_BASELINE = "04c0bd881cbef69f7d1b4ef20f806533c353dadb"
RELEASE_RETRY_WORKERS = frozenset({"pmv3_worker_release_gate.py", "pmv3_engineering_controller.py"})
RELEASE_RETRY_SCOPE_FILES = {
    "tools/pmv3_worker_release_gate.py",
    "tools/pmv3_engineering_controller.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/" + SERVICES[0],
    "tools/tests/test_pmv3_worker_release_gate.py",
    "tools/tests/test_pmv3_engineering_controller.py",
    "tests/test_pmv4_e_engineering_manager_relocation.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "tools/ci/pmv3_worker_admission_systemd_lab.py",
    ".github/workflows/pmv4-e-providerfree-scheduler-parity.yml",
    "docs/operations/PMV4-Engineering-Release-Lock-Retry-20261125.md",
}
RELEASE_RETRY_SUPPORTING_FILES = {
    "tools/engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_guard.py",
}
SOURCE_INTEGRATION_BASELINE = "e73d282e0f2526e1a7a819120900a24c9f9b20bf"
SOURCE_INTEGRATION_WORKERS = frozenset({"pmv3_integration_queue.py", "change_integration_gate.py"})
SOURCE_INTEGRATION_SCOPE_FILES = {
    "tools/pmv3_integration_queue.py",
    "tools/change_integration_gate.py",
    "tools/tests/test_pmv3_integration_queue.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "docs/engineering/PMV3-Work-Engine.md",
    "docs/engineering/Jason-Change-Integration-and-Release-Standard.md",
    "docs/operations/PMV4-Independent-Source-Integration-20261125.md",
}
SOURCE_INTEGRATION_SUPPORTING_FILES = {
    "tools/engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/" + SERVICES[0],
}
# Exact successor of the accepted independent-source manager. The installed
# watchdog, resolver, supervisor and controller are one reviewed transaction.
CLOSED_LOOP_BASELINE = "9b69aa8e2cdc7c9a037d044a5ac9d00cfcc2870f"
CLOSED_LOOP_WORKERS = frozenset({"engineering_supervisor.py", "pmv3_engineering_controller.py",
                                 "jason_self_heal_watchdog.py", "issue_resolution_engine.py"})
CLOSED_LOOP_SCOPE_FILES = {
    "docs/roadmaps/Project-Jason-TODO-and-Future-Ideas.md",
    "docs/operations/PMV4-Engineering-Closed-Loop-Recovery-20261126.md",
    *("tools/" + name for name in CLOSED_LOOP_WORKERS),
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/tests/test_engineering_supervisor.py",
    "tools/tests/test_issue_resolution_engine.py",
    "tools/tests/test_jason_self_heal_watchdog.py",
    "tools/tests/test_pmv3_engineering_controller.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
}
CLOSED_LOOP_SUPPORTING_FILES = {
    "tools/engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_relocation.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/" + SERVICES[0],
}
# These are the entire existing native-manager install surfaces and controls;
# unrelated source-only merges may not modify them outside the exact scope.
CLOSED_LOOP_PROTECTED_PATHS = {
    *CLOSED_LOOP_SCOPE_FILES, *CLOSED_LOOP_SUPPORTING_FILES, *NATIVE,
    "tools/release_manager_host_runner.py",
    "tools/pmv4_e_engineering_manager_client.py",
    "tools/owner_approved_development_worker.py",
    "tools/dependency_conflict_service.py",
    "tools/development-concurrency-scopes.json",
    "tools/isolated_service_common.py",
    "tools/support_repair_host_worker.py", "tools/todo_engineering_intake.py",
    "tools/todo_release_bridge.py", "tools/release_breaker_recovery_manager.py",
    "tools/pmv3_integration_queue.py", "tools/engineering_evidence_tools.py",
    "tools/operational_acceptance_reader.py", "tools/release_manager_gate.py",
    "tools/pmv3_worker_release_gate.py", "tools/change_integration_gate.py",
    "tools/documentation_impact_gate.py", "tools/production_drift_guard.py",
    "config/release-manager-policy.json", "config/production-desired-state.json",
}
# Reuse the existing signed transaction for the exact accepted predecessor.
BREAKER_CUSTODY_BASELINE = "1c028724328e0a758a59f7a58478e242317b84b1"
BREAKER_CUSTODY_WORKERS = frozenset({"engineering_pipeline.py"})
BREAKER_CUSTODY_SCOPE_FILES = {
    "docs/operations/PMV4-Breaker-Recovery-Policy-Custody-20261125.md",
    "tools/engineering_pipeline.py",
    "tools/tests/test_engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
}
BREAKER_CUSTODY_SUPPORTING_FILES = CLOSED_LOOP_SUPPORTING_FILES - {"tools/engineering_pipeline.py"}
# Exclude only the already-reviewed weekly reconciliation documentation.
BREAKER_CUSTODY_PROTECTED_PATHS = (
    CLOSED_LOOP_PROTECTED_PATHS | BREAKER_CUSTODY_SCOPE_FILES
) - {"docs/roadmaps/Project-Jason-TODO-and-Future-Ideas.md"}
BREAKER_POLICY_REL = "config/release-breaker-self-recovery-policy.json"
BREAKER_POLICY_SOURCE = {
    "repository": str(LIB / "engineering-source-repo"),
    "revision": LKG,
    "policy_sha256": "aa50f13341b228344b4da3e153fd2102d88ef0ffe71d96bd213605b42f14ba2d",
}
WATCHDOG_RECOVERY_BASELINE = "c4e78d700b7ac347e9dee50c750d5de99780e2a2"
WATCHDOG_RECOVERY_WORKERS = frozenset({
    "jason_self_heal_watchdog.py", "support_repair_host_worker.py",
    "owner_approved_development_worker.py", "engineering_supervisor.py",
})
WATCHDOG_RECOVERY_SCOPE_FILES = {
    ".github/workflows/conversation-experience.yml",
    "docs/operations/PMv4-Watchdog-Failure-Recovery-20261127.md",
    "implementation/orchestrator/model_runtime_adapter.py",
    "implementation/orchestrator/ollama_reasoning.py",
    "implementation/orchestrator/tests/test_model_runtime_adapter.py",
    "implementation/orchestrator/tests/test_ollama_reasoning.py",
    "implementation/runtime_service/src/jason_runtime/composition.py",
    "implementation/runtime_service/src/jason_runtime/conversation_experience_cutover.py",
    "implementation/runtime_service/src/jason_runtime/support_repair_reasoning.py",
    "implementation/runtime_service/tests/test_conversation_experience_cutover.py",
    "implementation/runtime_service/tests/test_support_repair_reasoning.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "tools/engineering_supervisor.py",
    "tools/jason_self_heal_watchdog.py",
    "tools/owner_approved_development_worker.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/support_repair_host_worker.py",
    "tools/tests/test_engineering_supervisor.py",
    "tools/tests/test_jason_self_heal_watchdog.py",
    "tools/tests/test_owner_approved_development_worker.py",
    "tools/tests/test_support_repair_host_worker.py",
}
WATCHDOG_RECOVERY_SUPPORTING_FILES = BREAKER_CUSTODY_SUPPORTING_FILES | {"tools/engineering_pipeline.py"}
# This preparatory successor does NOT remove a freeze, change a hold,
# deploy a container, grant provider rights, or activate a normal release.
# Reuse the existing authenticated transaction and predecessor acceptance.
NORMAL_MANAGER_BASELINE = "81ad19542cc8a720debb09d2ea7c511db6b9fc20"
# Historical rollback evidence, not an approval token. The next candidate
# must independently obtain its own authenticated exact-scope decision.
NORMAL_MANAGER_ROLLBACK_EVIDENCE = {
    "failed_candidate_sha": "34f9fc7cd57adf9889ec0461e74e06ede1f36a64",
    "approval_sha256": "52bc6e0f4954d20a0b440d78f8255e45ee1ae6b845e480fa7720c228912f770f",
    "receipt_sha256": "9dcb25de47df65bc962be27cc4d402010cbf52ccdb8e4fabd0cecf8e5ef8df76",
    "rollback_sha256": "0f40843379602702add79992d6d4c0cb1ff90910e77ecd158576ff7e77c12ff6",
}
NORMAL_MANAGER_WORKERS = frozenset({
    "release_manager_host_runner.py", "jason_self_heal_watchdog.py",
    "owner_approved_development_worker.py",
})
NORMAL_MANAGER_STAGE_FILES = {
    Path("/usr/local/lib/jason/owner_signed_release_v2.py"):
        "implementation/kernel/signed_owner_release_v2.py",
    Path("/usr/local/lib/jason/scoped-backport/tools/pmv4_host_release_guard.py"):
        "tools/pmv4_host_release_guard.py",
    Path("/usr/local/lib/jason/scoped-backport/tools/scoped_backport_component_readback.py"):
        "tools/scoped_backport_component_readback.py",
}
def normal_manager_stage_images(code):
    """Stage the native guard using the exact custody required by its reader."""
    return {path: image(code[rel], 0,
                        0o444 if rel == "tools/pmv4_host_release_guard.py" else 0o644)
            for path, rel in NORMAL_MANAGER_STAGE_FILES.items()}


NORMAL_MANAGER_SCOPE_FILES = {
    *(NORMAL_MANAGER_STAGE_FILES.values()),
    *("tools/" + name for name in NORMAL_MANAGER_WORKERS),
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "docs/operations/Production-Freeze-Retirement-Source-Review-20261127.md",
    # The concurrently reviewed composition source changed since the installed
    # manager. Include its exact bytes in source review, but never materialize
    # it or any application artifact in this preparatory host transaction.
    "implementation/runtime_service/src/jason_runtime/composition.py",
}
NORMAL_MANAGER_SCOPE_FILES |= {
    "tools/production_freeze_retirement.py",
    "tools/tests/test_production_freeze_retirement.py",
    "tools/scoped_backport_coordinated.py",
    "tools/scoped_backport_coordinated_host.py",
    "tools/scoped_backport_coordinated_root.py",
    "tools/scoped_backport_release_control_transition_worker.py",
    "tools/tests/test_scoped_backport_release_control_transition_worker.py",
    "tools/tests/test_release_control_transition_worker.py",
    "implementation/mcp_service/src/jason_mcp/release_approval_request.py",
    *("infrastructure/scoped-backport-release/" + unit +
      ".d/95-coordinated-normal-release.conf" for unit in (
        "jason-scoped-backport-requests.service",
        "jason-scoped-backport-requests.path",
        "jason-scoped-backport-recovery.service")),
}
NORMAL_MANAGER_SUPPORTING_FILES = WATCHDOG_RECOVERY_SUPPORTING_FILES | {
    "tools/deploy_live_container.py", "tools/pmv4_mcp_projection.py",
    "tools/release_control_transition_worker.py",
}
NORMAL_MANAGER_PROTECTED_PATHS = (
    CLOSED_LOOP_PROTECTED_PATHS | WATCHDOG_RECOVERY_SCOPE_FILES
    | NORMAL_MANAGER_SUPPORTING_FILES | {
        "tools/pmv4_e_engineering_manager_transaction.py",
        "tools/pmv4_e_engineering_manager_relocation.py",
        "tools/pmv4_e_unit_admission.py",
        "config/release-breaker-self-recovery-policy.json",
    }
) - NORMAL_MANAGER_SCOPE_FILES

def review_normal_manager_delta(git, candidate):
    # Independently CI-attest the complete protected-main commit using the
    # existing source_review() gate. Project only these exact reviewed files
    # onto the installed receipt; enumerate, but NEVER install unrelated work.
    git("merge-base", "--is-ancestor", NORMAL_MANAGER_BASELINE, candidate)
    changed = set(git("diff", "--no-renames", "--name-only",
                      NORMAL_MANAGER_BASELINE, candidate).decode().splitlines())
    need(NORMAL_MANAGER_SCOPE_FILES <= changed, "NORMAL_MANAGER_SOURCE_DELTA_INCOMPLETE")
    excluded = changed - NORMAL_MANAGER_SCOPE_FILES
    need(not (excluded & NORMAL_MANAGER_PROTECTED_PATHS)
         and not any(path.startswith(("infrastructure/pmv4-e-engineering-manager/",
                                      "tools/pmv4_e_")) for path in excluded),
         "NORMAL_MANAGER_UNREVIEWED_PROTECTED_SOURCE")
    return {"baseline": NORMAL_MANAGER_BASELINE, "candidate": candidate,
            "reviewed_source_paths": sorted(NORMAL_MANAGER_SCOPE_FILES),
            "excluded_source_paths": sorted(excluded)}

# Reuse the signed native manager successor transaction in the retired
# configuration. The accepted host rollback anchor and live component
# identities are distinct, and the migrated watchdog receipt must follow
# the newly attested manager copy without changing watchdog bytes.
POST_RETIREMENT_MANAGER_BASELINE = "db14810b945a39546ef27d48dbe439b5e0ec4e80"
POST_RETIREMENT_SOURCE_BASELINE = "92719c6303f633879dbd384e06829b193dad20ea"
POST_RETIREMENT_WORKERS = frozenset({"owner_approved_development_worker.py"})
POST_RETIREMENT_SCOPE_FILES = frozenset({
    "tools/owner_approved_development_worker.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tools/tests/test_parallel_development_install.py",
    "tests/test_pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "docs/operations/Production-Freeze-Retirement-Source-Review-20261127.md",
})
POST_RETIREMENT_SUPPORTING_FILES = frozenset(CLOSED_LOOP_SUPPORTING_FILES | {
    "tools/production_freeze_retirement.py",
})
POST_RETIREMENT_PUB = Path("/etc/jason-owner-release/normal-release-policy")
POST_RETIREMENT_CONFIG = POST_RETIREMENT_PUB/"deployment.json"
POST_RETIREMENT_RECEIPT = POST_RETIREMENT_PUB/"production-freeze-retirement.json"
POST_RETIREMENT_COMPONENTS = Path("/etc/jason-owner-release/coordinated-readback/component.json")
POST_RETIREMENT_MIGRATION = Path("/etc/jason-owner-release/coordinated-reader-migration.json")
POST_RETIREMENT_POLICY = Path("/etc/jason-owner-release/scoped-backport-coordinated-installed.json")
POST_RETIREMENT_READER_TARGETS = frozenset({POST_RETIREMENT_MIGRATION,POST_RETIREMENT_POLICY})
POST_RETIREMENT_TRIGGERS = ("jason-scoped-backport-recovery.timer","jason-scoped-backport-requests.path")
POST_RETIREMENT_SERVICES = ("jason-scoped-backport-recovery.service","jason-scoped-backport-requests.service")
# Latest native receipt is the exact predecessor of this reusable, single
# reviewed-worker successor. The successor never grants arbitrary file writes:
# the reviewed worker, manager metadata, supporting source and install targets
# remain exhaustively enumerated and bound to protected CI.
REVIEWED_WORKER_BASELINE = "a027db56dff24e7adbad056e68038fb02ca9f126"
REVIEWED_WORKER_WORKERS = frozenset({"engineering_pipeline.py"})
REVIEWED_WORKER_SCOPE_FILES = frozenset({
    "tools/engineering_pipeline.py",
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/pmv4_e_engineering_manager_guard.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "docs/operations/Reviewed-Engineering-Worker-Successor-20261130.md",
})
REVIEWED_WORKER_SUPPORTING_FILES = frozenset({
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_transaction.py",
    "tools/production_freeze_retirement.py",
    "tools/owner_approved_development_worker.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/jason-pmv4-engineering.service",
})
REVIEWED_WORKER_PROTECTED_SOURCE_PATHS = frozenset({
    "tools/pmv4_e_engineering_manager_relocation.py",
    "tools/pmv4_e_engineering_manager_transaction.py",
    "tools/pmv4_e_engineering_manager_client.py",
    "tools/pmv4_e_unit_admission.py",
    "tools/production_freeze_retirement.py",
    "tools/owner_approved_development_worker.py",
    "infrastructure/pmv4-e-engineering-manager/systemd/jason-pmv4-engineering.service",
    "config/release-breaker-self-recovery-policy.json",
})
# A previously governed retired-controller release changed this client; the
# worker successor reviews its EXACT source bytes but never installs the client.
# A later client change remains protected and fails closed.
REVIEWED_WORKER_EXISTING_CLIENT = "tools/pmv4_e_engineering_manager_client.py"
REVIEWED_WORKER_EXISTING_CLIENT_SHA256 = "41f7c7b543722d7beda73ced869588e1a5bc3abe4d9ce2323fa620ed42393ba5"

def review_reviewed_worker_delta(git,candidate):
    git("merge-base", "--is-ancestor", REVIEWED_WORKER_BASELINE,candidate)
    changed=set(git("diff","--no-renames","--name-only",REVIEWED_WORKER_BASELINE,candidate).decode().splitlines())
    need(REVIEWED_WORKER_SCOPE_FILES <= changed,"REVIEWED_WORKER_DELTA_INCOMPLETE")
    reviewed=set(REVIEWED_WORKER_SCOPE_FILES)
    excluded=changed-reviewed
    if REVIEWED_WORKER_EXISTING_CLIENT in excluded:
        need(sha256(git("show",candidate+":"+REVIEWED_WORKER_EXISTING_CLIENT)).hexdigest()
             == REVIEWED_WORKER_EXISTING_CLIENT_SHA256,
             "REVIEWED_WORKER_PROTECTED_SOURCE_DRIFT")
        reviewed.add(REVIEWED_WORKER_EXISTING_CLIENT)
        excluded.remove(REVIEWED_WORKER_EXISTING_CLIENT)
    need(not (excluded & REVIEWED_WORKER_PROTECTED_SOURCE_PATHS)
         and not any(path.startswith("infrastructure/pmv4-e-engineering-manager/")
                     for path in excluded),"REVIEWED_WORKER_PROTECTED_SOURCE_DRIFT")
    return {"baseline":REVIEWED_WORKER_BASELINE,"candidate":candidate,
            "reviewed_source_paths":sorted(reviewed),
            "excluded_source_paths":sorted(excluded)}

CLOSED_LOOP_BASELINES = (CLOSED_LOOP_BASELINE, BREAKER_CUSTODY_BASELINE, WATCHDOG_RECOVERY_BASELINE, NORMAL_MANAGER_BASELINE, POST_RETIREMENT_MANAGER_BASELINE, REVIEWED_WORKER_BASELINE)
CUSTODY_BASELINES = (BREAKER_CUSTODY_BASELINE, WATCHDOG_RECOVERY_BASELINE, NORMAL_MANAGER_BASELINE, POST_RETIREMENT_MANAGER_BASELINE, REVIEWED_WORKER_BASELINE)
SOURCE_POLICY_BASELINES = (SOURCE_INTEGRATION_BASELINE, *CLOSED_LOOP_BASELINES)
SCHEDULED_BASELINES = (TODO_CONFLICT_BASELINE, RELEASE_RETRY_BASELINE, *SOURCE_POLICY_BASELINES)
SUCCESSOR_BASELINES = (PIPELINE_BASELINE, *SCHEDULED_BASELINES)
WATCHDOG_RECOVERY_FAULTS = sorted(
    ({"kind": "failed_system_unit", "state": "failed", "unit": n} for n in SERVICES),
    key=lambda row: row["unit"],
)

DRIFT_REPORTER_UNIT = "jason-production-drift-watchdog.service"
DRIFT_REPORTER_FAULT = {"kind":"failed_system_unit","state":"failed","unit":DRIFT_REPORTER_UNIT}
DRIFT_REPORTER_PINS = {
    "/opt/jason/current/tools/production_drift_watchdog.py":
        "b6c53a7c015b83fccc5f2fd8c123e7a676ef212a9dd9800811db1ac5a1da7d8f",
    "/etc/systemd/system/jason-production-drift-watchdog.service":
        "c5ad8d61dedc7a31b417754c9122bff576648fb1650783644d52166fb9a8b5b6",
    "/etc/systemd/system/jason-production-drift-watchdog.service.d/10-readback-recovery.conf":
        "6ab206d2775324bd24ff86446d5f7e427f7e248dcebe010d6de59449215b2790",
}
DRIFT_REPORTER_EXIT2 = {
    "LoadState":"loaded","ActiveState":"failed","MainPID":"0",
    "Result":"exit-code","ExecMainCode":"1","ExecMainStatus":"2",
    "FragmentPath":"/etc/systemd/system/jason-production-drift-watchdog.service",
    "DropInPaths":"/etc/systemd/system/jason-production-drift-watchdog.service.d/10-readback-recovery.conf",
}

def verify_failed_manager_drift(control, drift, evaluated, *, reporter=None):
    """Exact failed-unit containment, not a waiver of native drift."""
    breaker = control.get("circuit_breaker") or {}
    need(breaker.get("state") == "open"
         and breaker.get("source") == "production_drift_watchdog"
         and breaker.get("reason") == "continuous_production_drift_detected"
         and breaker.get("problem_count") == 2
         and breaker.get("problem_kinds") == ["failed_system_unit"],
         "WATCHDOG_RECOVERY_BREAKER_NOT_EXACT")
    # The pinned drift reporter returns 2 after recording the actual pair.
    # Its *own* later failed-unit record is a derived symptom, not a third
    # independent fault. The authoritative recorded list must still be the
    # exact pair; allow the derived record only in a fresh external evaluation
    # with verified reporter custody and exact systemd exit-status evidence.
    for row, external in ((drift,False),(evaluated,True)):
        problems = sorted(row.get("problems") or [],key=lambda item:item.get("unit",""))
        allowed = problems == WATCHDOG_RECOVERY_FAULTS
        if external and reporter == DRIFT_REPORTER_EXIT2:
            allowed = allowed or problems == sorted(
                [*WATCHDOG_RECOVERY_FAULTS,DRIFT_REPORTER_FAULT],key=lambda item:item["unit"])
        need(row.get("status") == "drift_detected" and allowed,
             "WATCHDOG_RECOVERY_UNRELATED_DRIFT")
        observed = datetime.fromisoformat(row["observed_at"])
        need(observed.tzinfo is not None
             and 0 <= (datetime.now(timezone.utc)-observed).total_seconds() <= 180,
             "WATCHDOG_RECOVERY_STALE_DRIFT")
    return list(WATCHDOG_RECOVERY_FAULTS)

PIPELINE_UNIT = SYSTEM_UNITS / SERVICES[0]
PIPELINE_PROGRAM = LIB / "engineering_pipeline.py"
MANAGER_GUARD = ROOT / "manager_guard.py"


def pipeline_scope_sha(plan):
    need(plan.get("action") == "REPAIR-EXACT-PMV4-ENGINEERING-PIPELINE-CONTRACT"
         and plan.get("policy", {}).get("rollback_sha") == LKG
         and plan.get("predecessor_candidate_sha") in SUCCESSOR_BASELINES
         and re.fullmatch("[0-9a-f]{40}", str(plan.get("policy", {}).get("candidate_sha", "")))
         and plan["policy"]["candidate_sha"] not in (LKG, *SUCCESSOR_BASELINES)
         and plan.get("queue_cutover") is False
         and plan.get("temporary_timer_stops") == list(
             TIMERS + (POST_RETIREMENT_TRIGGERS
                       if plan.get("predecessor_candidate_sha") in
                       (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE) else ()))
         and plan.get("resume_after_verified_cutover") is True
         and plan.get("restore_pause_on_completed_work_stage_failure") is True
         and plan.get("restore_pause_on_failed_scheduled_acceptance") is True
         and plan.get("provider_writes") is False
         and plan.get("production_authority") is False
         and plan.get("freeze_or_hold_change") is False
         and plan.get("runtime_or_mcp_restart_allowed") is False
         and plan.get("rollback_authorized") is True,
         "PIPELINE_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] in (TODO_CONFLICT_BASELINE, RELEASE_RETRY_BASELINE):
        workers = (RELEASE_RETRY_WORKERS if plan["predecessor_candidate_sha"] == RELEASE_RETRY_BASELINE
                   else TODO_CONFLICT_WORKERS)
        need(plan.get("worker_replacements") == sorted(workers)
             and plan.get("required_scheduled_cycles") == 2
             and plan.get("quarantine_existing_todo_identity") == "TODO-OPS-013"
             and plan.get("conflicted_issues") == [1459,1500]
             and plan.get("preserve_existing_issue_authority") is True,
             "TODO_CONFLICT_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] == RELEASE_RETRY_BASELINE:
        need(plan.get("release_gate_retry_budget_seconds") == 20
             and plan.get("retry_only_on_contention") is True
             and plan.get("legacy_release_guard_immediate") is True
             and plan.get("preserve_predecessor_acceptance_requirements") is True
             and plan.get("supersede_pending_only_before_first_worker_execution") is True,
             "RELEASE_RETRY_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] == SOURCE_INTEGRATION_BASELINE:
        need(plan.get("worker_replacements") == sorted(SOURCE_INTEGRATION_WORKERS)
             and plan.get("required_scheduled_cycles") == 2
             and plan.get("quarantine_existing_todo_identity") == "TODO-OPS-013"
             and plan.get("conflicted_issues") == [1459,1500]
             and plan.get("preserve_existing_issue_authority") is True
             and plan.get("source_integration_policy") == "independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds") == 20,
             "SOURCE_INTEGRATION_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] in (CLOSED_LOOP_BASELINE, BREAKER_CUSTODY_BASELINE):
        custody = plan["predecessor_candidate_sha"] == BREAKER_CUSTODY_BASELINE
        workers = BREAKER_CUSTODY_WORKERS if custody else CLOSED_LOOP_WORKERS
        protected_paths = BREAKER_CUSTODY_PROTECTED_PATHS if custody else CLOSED_LOOP_PROTECTED_PATHS
        source = plan.get("breaker_custody_source_review" if custody else "closed_loop_source_review")
        need(isinstance(source, dict), "CLOSED_LOOP_SOURCE_REVIEW_MISSING")
        excluded = source.get("excluded_source_paths")
        need(plan.get("worker_replacements") == sorted(workers)
             and plan.get("required_scheduled_cycles") == 2
             and plan.get("source_integration_policy") == "independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds") == 20
             and plan.get("quarantine_existing_todo_identity") == "TODO-OPS-013"
             and plan.get("conflicted_issues") == [1459,1500]
             and plan.get("preserve_existing_issue_authority") is True
             and plan.get("engineering_progress_detector_required") is True
             and isinstance(source, dict) and set(source) == {
                 "scope_commit", "scope_parent", "excluded_source_paths"}
             and all(re.fullmatch(r"[0-9a-f]{40}", str(source.get(k,"")))
                     for k in ("scope_commit", "scope_parent"))
             and isinstance(excluded, list) and all(isinstance(x,str) for x in excluded)
             and excluded == sorted(set(excluded))
             and not (set(excluded) & protected_paths)
             and not any(x.startswith(("infrastructure/pmv4-e-engineering-manager/",
                                       "tools/pmv4_e_", "config/")) for x in excluded),
             "CLOSED_LOOP_EXACT_SCOPE_INVALID")
        if custody:
            need(plan.get("breaker_policy_source") == BREAKER_POLICY_SOURCE,
                 "BREAKER_CUSTODY_EXACT_POLICY_SOURCE_REQUIRED")
    if plan["predecessor_candidate_sha"] == WATCHDOG_RECOVERY_BASELINE:
        need(plan.get("worker_replacements") == sorted(WATCHDOG_RECOVERY_WORKERS)
             and plan.get("required_scheduled_cycles") == 2
             and plan.get("source_integration_policy") == "independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds") == 20
             and plan.get("quarantine_existing_todo_identity") == "TODO-OPS-013"
             and plan.get("conflicted_issues") == [1459,1500]
             and plan.get("preserve_existing_issue_authority") is True
             and plan.get("engineering_progress_detector_required") is True
             and plan.get("breaker_policy_source") == BREAKER_POLICY_SOURCE
             and plan.get("failed_unit_reset_scope") == list(SERVICES)
             and plan.get("precutover_exact_faults") == WATCHDOG_RECOVERY_FAULTS
             and plan.get("derived_reporter_exit2_only") == {
                 "unit":DRIFT_REPORTER_UNIT,"pins":DRIFT_REPORTER_PINS,
                 "properties":DRIFT_REPORTER_EXIT2}
             and plan.get("local_reasoning_runtime_activation") is False,
             "WATCHDOG_RECOVERY_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] == NORMAL_MANAGER_BASELINE:
        source = plan.get("normal_manager_source_review")
        need(isinstance(source, dict) and set(source) == {
                "baseline", "candidate", "reviewed_source_paths", "excluded_source_paths"}
             and source["baseline"] == NORMAL_MANAGER_BASELINE
             and source["candidate"] == plan["policy"]["candidate_sha"]
             and source["reviewed_source_paths"] == sorted(NORMAL_MANAGER_SCOPE_FILES)
             and isinstance(source["excluded_source_paths"], list)
             and all(isinstance(x,str) for x in source["excluded_source_paths"])
             and source["excluded_source_paths"] == sorted(set(source["excluded_source_paths"]))
             and not set(source["excluded_source_paths"]) & (NORMAL_MANAGER_SCOPE_FILES | NORMAL_MANAGER_PROTECTED_PATHS)
             and not any(x.startswith(("infrastructure/pmv4-e-engineering-manager/","tools/pmv4_e_"))
                         for x in source["excluded_source_paths"])
             and plan.get("worker_replacements") == sorted(NORMAL_MANAGER_WORKERS)
             and plan.get("normal_manager_stage_targets") == sorted(map(str,NORMAL_MANAGER_STAGE_FILES))
             and plan.get("normal_mode_activation") is False
             and plan.get("required_scheduled_cycles") == 2
             and plan.get("engineering_progress_detector_required") is True
             and plan.get("breaker_policy_source") == BREAKER_POLICY_SOURCE
             and plan.get("source_integration_policy") == "independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds") == 20
             and plan.get("quarantine_existing_todo_identity") == "TODO-OPS-013"
             and plan.get("conflicted_issues") == [1459,1500]
             and plan.get("preserve_existing_issue_authority") is True,
             "NORMAL_MANAGER_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] == REVIEWED_WORKER_BASELINE:
        source = plan.get("reviewed_worker_source_review")
        need(isinstance(source,dict) and set(source)=={
                "baseline","candidate","reviewed_source_paths","excluded_source_paths"}
             and source["baseline"]==REVIEWED_WORKER_BASELINE
             and source["candidate"]==plan["policy"]["candidate_sha"]
             and source["reviewed_source_paths"]==sorted(REVIEWED_WORKER_SCOPE_FILES)
             and isinstance(source["excluded_source_paths"],list)
             and source["excluded_source_paths"]==sorted(set(source["excluded_source_paths"]))
             and not (set(source["excluded_source_paths"]) & REVIEWED_WORKER_PROTECTED_SOURCE_PATHS)
             and plan.get("worker_replacements")==sorted(REVIEWED_WORKER_WORKERS)
             and plan.get("required_scheduled_cycles")==2
             and plan.get("source_integration_policy")=="independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds")==20
             and plan.get("quarantine_existing_todo_identity")=="TODO-OPS-013"
             and plan.get("conflicted_issues")==[1459,1500]
             and plan.get("preserve_existing_issue_authority") is True
             and plan.get("engineering_progress_detector_required") is True
             and plan.get("breaker_policy_source")==BREAKER_POLICY_SOURCE
             and plan.get("post_retirement_reader_targets")==sorted(map(str,POST_RETIREMENT_READER_TARGETS))
             and plan.get("post_retirement_source_baseline")==POST_RETIREMENT_SOURCE_BASELINE
             and plan.get("preserve_retired_freeze_and_components") is True
             and set(map(str,POST_RETIREMENT_READER_TARGETS)) <= set(plan.get("installation_targets",()))
             and not any(str(path) in plan["installation_targets"] for path in
                         (POST_RETIREMENT_CONFIG,POST_RETIREMENT_RECEIPT,POST_RETIREMENT_COMPONENTS))
             and plan.get("protected_health",{}).get("effective_policy_sha256") is not None,
             "REVIEWED_WORKER_EXACT_SCOPE_INVALID")
    if plan["predecessor_candidate_sha"] == POST_RETIREMENT_MANAGER_BASELINE:
        need(plan.get("worker_replacements")==sorted(POST_RETIREMENT_WORKERS)
             and plan.get("required_scheduled_cycles")==2
             and plan.get("source_integration_policy")=="independent_source_v1"
             and plan.get("production_transaction_mutex_preserved") is True
             and plan.get("exact_native_release_records_unchanged") is True
             and plan.get("source_merges_not_rolled_back") is True
             and plan.get("release_gate_retry_budget_seconds")==20
             and plan.get("quarantine_existing_todo_identity")=="TODO-OPS-013"
             and plan.get("conflicted_issues")==[1459,1500]
             and plan.get("preserve_existing_issue_authority") is True
             and plan.get("engineering_progress_detector_required") is True
             and plan.get("breaker_policy_source")==BREAKER_POLICY_SOURCE
             and plan.get("post_retirement_reader_targets")==sorted(map(str,POST_RETIREMENT_READER_TARGETS))
             and plan.get("post_retirement_source_baseline")==POST_RETIREMENT_SOURCE_BASELINE
             and plan.get("preserve_retired_freeze_and_components") is True
             and set(map(str,POST_RETIREMENT_READER_TARGETS)) <= set(plan.get("installation_targets",()))
             and not any(str(path) in plan["installation_targets"] for path in
                         (POST_RETIREMENT_CONFIG,POST_RETIREMENT_RECEIPT,POST_RETIREMENT_COMPONENTS)),
             "POST_RETIREMENT_EXACT_SCOPE_INVALID")
    if "normal_manager_rollback_predecessor" in plan:
        proof = plan["normal_manager_rollback_predecessor"]
        final = plan.get("normal_retirement")
        need(plan["predecessor_candidate_sha"] == NORMAL_MANAGER_BASELINE
             and proof == NORMAL_MANAGER_ROLLBACK_EVIDENCE
             and isinstance(final, dict)
             and final.get("action") == "RETIRE-EXACT-GLOBAL-PRODUCTION-FREEZE"
             and final.get("candidate_sha") == plan["policy"]["candidate_sha"]
             and plan["policy"]["candidate_sha"] != proof["failed_candidate_sha"],
             "NORMAL_MANAGER_ROLLBACK_SCOPE_INVALID")
    return digest(canon(plan))


def verify_scheduled_breaker_policy_route(pipeline, ledger):
    stage = pipeline.get("stages", {}).get("release_breaker_recovery", {})
    try:
        observed = datetime.fromisoformat(ledger["observed_at"])
        start = datetime.fromisoformat(pipeline["started_at"])
        finish = datetime.fromisoformat(pipeline["finished_at"])
        # The pipeline stores timestamps at second precision.
        fresh = all(x.utcoffset() is not None for x in (observed,start,finish)) and (
            int(start.timestamp()) <= int(observed.timestamp()) <= int(finish.timestamp()))
    except (TypeError,ValueError,KeyError,OverflowError):
        fresh = False
    need(stage.get("status") == "succeeded"
         and stage.get("policy_repository") == BREAKER_POLICY_SOURCE["repository"]
         and fresh and ledger.get("lkg_revision") == LKG
         and ledger.get("breaker_state") == "closed"
         and ledger.get("status") in ("already_closed","root_verified_closed")
         and ledger.get("next_action") == "none",
         "BREAKER_CUSTODY_SCHEDULED_POLICY_ROUTE_NOT_VERIFIED")
    return dict(BREAKER_POLICY_SOURCE)


class PipelineSuccessor(NativeAdapter):
    """Exact successor of the active manager receipt, with immutable ancestry."""

    predecessor = PIPELINE_BASELINE
    source_files = PIPELINE_SCOPE_FILES
    supporting_files = frozenset()
    changed_workers = frozenset({"engineering_pipeline.py"})

    def __init__(self, candidate, n, p, code, *, predecessor=PIPELINE_BASELINE):
        need(predecessor in SUCCESSOR_BASELINES, "PIPELINE_UNKNOWN_PREDECESSOR")
        self.predecessor = predecessor
        if predecessor == REVIEWED_WORKER_BASELINE:
            self.source_files = REVIEWED_WORKER_SCOPE_FILES
            self.supporting_files = REVIEWED_WORKER_SUPPORTING_FILES
            self.changed_workers = REVIEWED_WORKER_WORKERS
        elif predecessor == TODO_CONFLICT_BASELINE:
            self.source_files = TODO_CONFLICT_SCOPE_FILES
            self.supporting_files = TODO_CONFLICT_SUPPORTING_FILES
            self.changed_workers = TODO_CONFLICT_WORKERS
        elif predecessor == RELEASE_RETRY_BASELINE:
            self.source_files = RELEASE_RETRY_SCOPE_FILES
            self.supporting_files = RELEASE_RETRY_SUPPORTING_FILES
            self.changed_workers = RELEASE_RETRY_WORKERS
        elif predecessor == SOURCE_INTEGRATION_BASELINE:
            self.source_files = SOURCE_INTEGRATION_SCOPE_FILES
            self.supporting_files = SOURCE_INTEGRATION_SUPPORTING_FILES
            self.changed_workers = SOURCE_INTEGRATION_WORKERS
        elif predecessor == CLOSED_LOOP_BASELINE:
            self.source_files = CLOSED_LOOP_SCOPE_FILES
            self.supporting_files = CLOSED_LOOP_SUPPORTING_FILES
            self.changed_workers = CLOSED_LOOP_WORKERS
        elif predecessor == POST_RETIREMENT_MANAGER_BASELINE:
            self.source_files = POST_RETIREMENT_SCOPE_FILES
            self.supporting_files = POST_RETIREMENT_SUPPORTING_FILES
            self.changed_workers = POST_RETIREMENT_WORKERS
        elif predecessor == NORMAL_MANAGER_BASELINE:
            self.source_files = NORMAL_MANAGER_SCOPE_FILES
            self.supporting_files = NORMAL_MANAGER_SUPPORTING_FILES
            self.changed_workers = NORMAL_MANAGER_WORKERS
        elif predecessor == WATCHDOG_RECOVERY_BASELINE:
            self.source_files = WATCHDOG_RECOVERY_SCOPE_FILES
            self.supporting_files = WATCHDOG_RECOVERY_SUPPORTING_FILES
            self.changed_workers = WATCHDOG_RECOVERY_WORKERS
        elif predecessor == BREAKER_CUSTODY_BASELINE:
            self.source_files = BREAKER_CUSTODY_SCOPE_FILES
            self.supporting_files = BREAKER_CUSTODY_SUPPORTING_FILES
            self.changed_workers = BREAKER_CUSTODY_WORKERS
        self.candidate, self.n, self.p, self.code = candidate, n, p, code
        self.g = load(code["tools/pmv4_e_engineering_manager_guard.py"],
                      REPO / "tools/pmv4_e_engineering_manager_guard.py")
        self.m = load(code["tools/pmv4_e_engineering_manager_relocation.py"],
                      REPO / "tools/pmv4_e_engineering_manager_relocation.py")
        self.release = ROOT / "releases" / candidate / "tools"
        self.directory = STATE / candidate
        self.before = self.after = self.plan = self.actor = None
        self.pause_image = self.receipt_bytes = None
        self.lock = None

    def pipeline_artifact_names(self):
        names = set(self.g["PIPELINE_ARTIFACTS"])
        if self.predecessor in CLOSED_LOOP_BASELINES:
            names |= {"issue_resolution_engine.py"}
        return names

    def approved_targets(self):
        names = set(self.g["ARTIFACTS"]) | self.pipeline_artifact_names()
        targets = {PIPELINE_UNIT, PIPELINE_PROGRAM, MANAGER_GUARD, RECEIPT, PAUSE,
                   *(LIB / name for name in self.changed_workers),
                   self.release.parent / "predecessor.json",
                   *(self.release / name for name in names)}
        if self.predecessor == NORMAL_MANAGER_BASELINE:
            targets.update(NORMAL_MANAGER_STAGE_FILES)
        if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            targets.update(POST_RETIREMENT_READER_TARGETS)
        return targets

    def read_guard(self, candidate):
        row = json.loads(self.command([*self.p["USER"], "/usr/bin/python3", "-I", "-B",
                                       str(MANAGER_GUARD), "--status"], 130))
        need(row.get("status") == "verified_system_manager"
             and row.get("candidate_sha") == candidate
             and row.get("production_authority") is False,
             "PIPELINE_NATIVE_MANAGER_GUARD")
        return row

    def attest_failed_predecessor(self):
        need(self.predecessor == WATCHDOG_RECOVERY_BASELINE,
             "WATCHDOG_RECOVERY_PREDECESSOR_REQUIRED")
        raw = self.code["tools/pmv4_e_engineering_manager_guard.py"]
        code = ("import hashlib,json,sys; b=sys.stdin.buffer.read(2000001);"
                "assert hashlib.sha256(b).hexdigest()==sys.argv[1];"
                "ns={'__name__':'reviewed_failed_manager_preflight','__file__':sys.argv[2]};"
                "exec(compile(b,sys.argv[2],'exec'),ns);"
                "print(json.dumps(ns['status'](attest_failed_predecessor=True)))")
        row = json.loads(self.p["command"]([*self.p["USER"],"/usr/bin/python3","-I","-B",
                         "-c",code,digest(raw),str(REPO/"tools/pmv4_e_engineering_manager_guard.py")],
                         timeout=130,data=raw))
        need(row.get("status") == "verified_failed_manager_integrity"
             and row.get("candidate_sha") == self.predecessor
             and row.get("operational_ready") is False
             and row.get("production_authority") is False
             and row.get("failed_peer") == sorted(SERVICES),
             "WATCHDOG_RECOVERY_PREDECESSOR_INTEGRITY")
        return row

    def transaction_triggers(self):
        return TIMERS + (POST_RETIREMENT_TRIGGERS
                         if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE) else ())

    def transaction_reader_services(self):
        return (SERVICES[1],) + (POST_RETIREMENT_SERVICES
                                if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE) else ())

    def retired_control_snapshot(self):
        p=self.p
        need(not os.path.lexists(self.n["FREEZE"])
             and not os.path.lexists(Path(str(self.n["FREEZE"])+".pmv3-one-release-backup")),
             "POST_RETIREMENT_LEGACY_FREEZE_CONFLICT")
        hold=self.n["HOLD"]
        uid,mode,pin=p["CONTROLS"][hold]
        need(digest(p["read"](hold,uid,mode))==pin,"POST_RETIREMENT_INCIDENT_HOLD_CHANGED")
        config=p["read"](POST_RETIREMENT_CONFIG,0,0o644)
        need(json.loads(config)=={"schema_version":"1.0","production_freeze":False},
             "POST_RETIREMENT_CONFIG_CHANGED")
        return {str(hold):pin, str(POST_RETIREMENT_CONFIG):digest(config),
                str(POST_RETIREMENT_RECEIPT):digest(p["read"](POST_RETIREMENT_RECEIPT,0,0o644)),
                str(POST_RETIREMENT_COMPONENTS):digest(p["read"](POST_RETIREMENT_COMPONENTS,0,0o644))}

    def component_aware_protected(self):
        p=self.p
        controls=self.retired_control_snapshot()
        # Use the installed independent root policy and live component reader.
        # No historical LKG image is rewritten or substituted.
        probe=("import json,sys;sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
               "from tools import scoped_backport_coordinated_host as h;"
               "from tools import scoped_backport_component_readback as r;"
               "p=h.verify_installed_policy();s=r.verify_live();"
               "offer=h.active_staged_offer();"
               "j=(h.root_json(h.PRIVATE/'transactions'/(offer['manifest']['release_id']+'.json')) "
               "if offer is not None else None);"
               "assert offer is None or (j['outcome']=='production_components_verified' "
               "and j['status']=='outcome_recorded' "
               "and j['manifest_sha256']==h.digest(offer['manifest']) "
               "and j['scope_sha256']==offer['manifest']['scope_sha256'] "
               "and s['release_id']==offer['manifest']['release_id']);"
               "assert all(h.root_json(x).get('outcome') in h.RESOLVED "
               "for x in (h.PRIVATE/'transactions').glob('release-*.json'));"
               "print(json.dumps({'policy_source':p['source_sha'],'schema':p['schema_version'],"
               "'review_required':p['per_release_review_required'],'state':s}))")
        native=json.loads(self.command(["/usr/bin/python3","-I","-B","-c",probe],180))
        state=native["state"]
        need(native["policy_source"]==POST_RETIREMENT_SOURCE_BASELINE and native["schema"]=="3.0"
             and native["review_required"] is True
             and state["schema_version"]=="3.0" and state["host_revision"]==LKG
             and state["release_policy_sha256"]==controls[str(POST_RETIREMENT_RECEIPT)],
             "POST_RETIREMENT_NATIVE_POLICY_CHANGED")
        load(self.code["tools/production_freeze_retirement.py"],
             REPO/"tools/production_freeze_retirement.py")["check_pending"](self)
        control=json.loads(p["read"](MANAGER/"production-control-state.json",0,0o600))
        manifest=control["last_known_good"]["manifest"]
        need(manifest.get("complete") is True and all(manifest.get(k)==LKG for k in
             ("revision","runtime_revision","mcp_revision","host_revision"))
             and control["circuit_breaker"]["state"]=="closed"
             and control["circuit_breaker"]["revalidated_revision"]==LKG,
             "POST_RETIREMENT_HOST_ANCHOR_OR_BREAKER")
        guard=Path("/opt/jason/current/tools/production_drift_guard.py")
        need(digest(p["read"](guard,0))==p["PINNED"][str(guard)],"NATIVE_DRIFT_CODE_CHANGED")
        drift=json.loads(self.command(["/usr/bin/python3",str(guard),"--config",str(POLICY)],75))
        need(drift.get("status")=="pass" and drift.get("problems")==[],"PIPELINE_NATIVE_DRIFT")
        worker=LIB/"owner_approved_development_worker.py"
        raw=p["read"](worker,1000)
        corrected=self.code["tools/owner_approved_development_worker.py"]
        actual_probe=("import sys,json;from pathlib import Path;"
                      "sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                      "import owner_approved_development_worker as w;"
                      "print(json.dumps(w.verified_development_health(Path('/var/lib/jason/openclaw/support-repair'))))")
        actual=json.loads(self.command([*p["USER"],"/usr/bin/python3","-I","-B","-c",actual_probe],130))
        if raw==corrected:
            verify_pipeline_native_core_health(actual)
        else:
            need(digest(raw)==self.g["NORMAL_MANAGER_OWNER_WORKER_SHA256"]
                 and actual.get("verified") is False and actual.get("production_authority") is False
                 and actual.get("reason")=="live_core_image_mismatch",
                 "POST_RETIREMENT_UNRELATED_PREDECESSOR_HEALTH")
            # Evaluate reviewed candidate bytes only as the existing
            # unprivileged service account; never import them into root.
            candidate_probe=("import hashlib,sys,json;from pathlib import Path;"
                "b=sys.stdin.buffer.read(2000001);assert hashlib.sha256(b).hexdigest()==sys.argv[1];"
                "sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                "n={'__name__':'reviewed_readonly_development_health','__file__':sys.argv[2]};"
                "exec(compile(b,sys.argv[2],'exec'),n);"
                "print(json.dumps(n['verified_development_health'](n['DEFAULT_SPOOL'])))")
            health=json.loads(p["command"]([*p["USER"],"/usr/bin/python3","-I","-B","-c",
                     candidate_probe,digest(corrected),str(worker)],timeout=130,data=corrected))
            verify_pipeline_native_core_health(health)
        rows=json.loads(self.command(["/usr/bin/docker","inspect","--type","container",*p["PEERS"]]))
        peers={x["Name"].lstrip("/") : {"id":x["Id"],"image":x["Image"],
               "started_at":x["State"]["StartedAt"]} for x in rows}
        need(set(peers)==set(p["PEERS"]) and all(
             x["State"]["Running"] is True and
             (x["State"].get("Health") or {}).get("Status") in ("healthy",None) for x in rows),
             "POST_RETIREMENT_PROTECTED_PEERS_UNHEALTHY")
        for name,row in state["components"].items():
            need(peers[name]["id"]==row["container_id"] and peers[name]["image"]==row["image_id"],
                 "POST_RETIREMENT_COMPONENT_IDENTITY_CHANGED")
        need(self.retired_control_snapshot()==controls,"POST_RETIREMENT_CONTROLS_CHANGED")
        return {"controls":controls,"protected_peers":peers,"runtime_revision":LKG,
                "effective_policy_sha256":digest(p["read"](POLICY,0,0o600))}

    def protected(self, *, failed_manager_recovery=False):
        if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            need(not failed_manager_recovery,"POST_RETIREMENT_WRONG_RECOVERY_MODE")
            return self.component_aware_protected()
        p = self.p
        controls = {}
        for path in (self.n["FREEZE"], self.n["HOLD"]):
            uid, mode, pin = p["CONTROLS"][path]
            need(digest(p["read"](path, uid, mode)) == pin, "PROTECTED_CONTROL_CHANGED")
            controls[str(path)] = pin
        control = json.loads(p["read"](MANAGER/"production-control-state.json",0,0o600))
        manifest = control["last_known_good"]["manifest"]
        need(manifest.get("complete") is True
             and all(manifest.get(k) == LKG for k in
                     ("revision", "runtime_revision", "mcp_revision", "host_revision"))
             and (failed_manager_recovery or (
                 control["circuit_breaker"]["state"] == "closed"
                 and control["circuit_breaker"]["revalidated_revision"] == LKG)),
             "PIPELINE_PROTECTED_LKG_OR_BREAKER")
        if failed_manager_recovery:
            need(self.predecessor == WATCHDOG_RECOVERY_BASELINE,
                 "WATCHDOG_RECOVERY_PROFILE_REQUIRED")
        guard = Path("/opt/jason/current/tools/production_drift_guard.py")
        need(digest(p["read"](guard,0)) == p["PINNED"][str(guard)],
             "NATIVE_DRIFT_CODE_CHANGED")
        if failed_manager_recovery:
            # The existing evaluator returns rc=2 for real drift. Read its
            # result without invoking its output-writing CLI or changing the
            # authoritative breaker. Only these two exact faults are admitted
            # for this signed host repair, not for production promotion.
            probe = ("import json,sys;from pathlib import Path;"
                     "p=Path(sys.argv[1]);n={'__name__':'native_drift_preflight','__file__':str(p)};"
                     "exec(compile(p.read_bytes(),str(p),'exec'),n);"
                     "print(json.dumps(n['evaluate'](json.loads(Path(sys.argv[2]).read_text()))))")
            evaluated = json.loads(self.command(["/usr/bin/python3","-I","-B","-c",probe,
                                                  str(guard),str(POLICY)],75))
            drift = json.loads(p["read"](MANAGER/"production-drift.json",0,0o600))
            reporter = None
            if DRIFT_REPORTER_FAULT in evaluated.get("problems",[]):
                for path,pin in DRIFT_REPORTER_PINS.items():
                    need(digest(p["read"](Path(path),0)) == pin,
                         "WATCHDOG_RECOVERY_REPORTER_CUSTODY")
                show = self.systemctl(["show",DRIFT_REPORTER_UNIT,
                                       *["-p"+k for k in DRIFT_REPORTER_EXIT2]]).decode()
                reporter = dict(line.split("=",1) for line in show.splitlines() if "=" in line)
            verify_failed_manager_drift(control,drift,evaluated,reporter=reporter)
            need(p["forward_audit_accepted"](json.loads(p["read"](p["AUDIT"],0,0o444)))
                 and p["audit_recovery_service_complete"](),
                 "WATCHDOG_RECOVERY_AUDIT_NOT_ACCEPTED")
            native_core = p["GUARD_PATH"]
            need(digest(p["read"](native_core,0,0o444)) == p["GUARD_AFTER_SHA"],
                 "WATCHDOG_RECOVERY_CORE_GUARD_CHANGED")
            probe = ("import json,sys;from pathlib import Path;"
                     "p=Path(sys.argv[1]);n={'__name__':'native_core_preflight','__file__':str(p)};"
                     "exec(compile(p.read_bytes(),str(p),'exec'),n);"
                     "print(json.dumps(n['IndependentHostGuard']().core_health_evidence()))")
            health = json.loads(self.command([*p["USER"],"/usr/bin/python3","-I","-B","-c",
                                                probe,str(native_core)],130))
            need(health.get("status") == "verified" and health.get("source_sha") == LKG
                 and health.get("runtime_healthy") is True and health.get("mcp_running") is True
                 and health.get("worker_scan_fresh") is True,
                 "WATCHDOG_RECOVERY_CORE_HEALTH")
        else:
            drift = json.loads(self.command(["/usr/bin/python3",str(guard),"--config",str(POLICY)],75))
            need(drift.get("status") == "pass" and drift.get("problems") == [],
                 "PIPELINE_NATIVE_DRIFT")
            probe = ("import sys,json;from pathlib import Path;"
                     "sys.path[:0]=['/home/al/.local/lib/jason','/opt/jason/current/tools'];"
                     "import owner_approved_development_worker as w;"
                     "print(json.dumps(w.verified_development_health(Path('/var/lib/jason/openclaw/support-repair'))))")
            health = json.loads(self.command([*p["USER"],"/usr/bin/python3","-I","-B","-c",probe],130))
            verify_pipeline_native_core_health(health)
        rows = json.loads(self.command(["/usr/bin/docker","inspect","--type","container",*p["PEERS"]]))
        if self.predecessor == WATCHDOG_RECOVERY_BASELINE:
            for x in rows:
                if x["Name"].lstrip("/") not in ("jason-runtime","jason-mcp-pilot","jason-pmv4-ticket-core"):
                    continue
                env = dict(entry.split("=",1) for entry in x["Config"]["Env"])
                need(all(env.get(key) == "false" for key in (
                    "JASON_HOSTED_CONVERSATION_ENABLED","JASON_HOSTED_SEMANTICS_ENABLED"))
                     and not any(env.get(key) for key in ("OPENAI_API_KEY","JASON_OPENAI_API_KEY",
                                                         "OPENAI_API_TOKEN","JASON_OPENAI_API_TOKEN"))
                     and not any("/openai/" in mount.get("Destination","") + "/"
                                 for mount in x.get("Mounts",[])),
                     "WATCHDOG_RECOVERY_PAID_AI_CONFIGURATION_DENIED")
        peers = {x["Name"].lstrip("/"):{"id":x["Id"],"image":x["Image"],
                  "started_at":x["State"]["StartedAt"]} for x in rows}
        need(set(peers) == set(p["PEERS"])
             and peers["jason-runtime"]["image"] == manifest["runtime_image_id"]
             and peers["jason-mcp-pilot"]["image"] == manifest["mcp_image_id"]
             and all(x["State"]["Running"] is True and
                 (x["State"].get("Health") or {}).get("Status") in ("healthy",None) for x in rows),
             "PIPELINE_PROTECTED_PEERS_UNHEALTHY")
        return {"controls":controls,"protected_peers":peers,"runtime_revision":LKG,
                "effective_policy_sha256":digest(p["read"](POLICY,0,0o600))}

    def verify_retry_predecessor(self, history, activation, *, require_gate_skip):
        """Do not supersede an executing, failed or partly accepted predecessor."""
        need(not any(os.path.lexists(history/name) for name in
                     ("rollback.json","activation-rollback.json")),
             "RELEASE_RETRY_PREDECESSOR_ROLLED_BACK")
        accepted_path=history/"scheduled-acceptance.json"
        if os.path.lexists(accepted_path):
            accepted=json.loads(self.n["read"](accepted_path,0,0o400))
            evidence=accepted.get("evidence") or {}
            need(accepted.get("scope_sha256")==activation["scope_sha256"]
                 and accepted.get("status")=="scheduled_engineering_acceptance_verified"
                 and evidence.get("two_distinct_scheduled_cycles_verified") is True
                 and evidence.get("todo_identity_quarantined") is True
                 and evidence.get("production_authority") is False,
                 "RELEASE_RETRY_PREDECESSOR_ACCEPTANCE_INVALID")
            return
        need(not any(os.path.lexists(history/name) for name in
                     ("scheduled-cycle-1.json","scheduled-cycle-2.json")),
             "RELEASE_RETRY_PREDECESSOR_PARTIAL_CYCLE_ACCEPTANCE")
        start=datetime.fromisoformat(activation["at"])
        for name in ("pmv3-engineering-controller-state.json","engineering-pipeline-state.json"):
            state=json.loads(self.p["read"](PAUSE.parent/name,1000,0o600))
            try:
                no_execution=all(datetime.fromisoformat(state[key]) < start
                                 for key in ("started_at","finished_at"))
            except (TypeError,ValueError,KeyError):
                no_execution=False
            need(no_execution,"RELEASE_RETRY_PREDECESSOR_WORKER_ALREADY_EXECUTED")
        props=self.properties(SERVICES[0],False)
        need(props.get("ActiveState")=="inactive" and props.get("MainPID")=="0",
             "RELEASE_RETRY_PREDECESSOR_NOT_QUIESCENT")
        if require_gate_skip:
            # The existing gate did not emit a reason. Do not mislabel every
            # exit 1 as proven flock contention. Preserve both earlier guards.
            raw=self.systemctl(["show",SERVICES[0],"-pResult","-pExecCondition",
                                "-pExecMainStartTimestamp"]).decode()
            need("Result=exec-condition" in raw.splitlines()
                 and "ExecMainStartTimestamp=" in raw.splitlines(),
                 "RELEASE_RETRY_PREDECESSOR_NOT_GATE_DEFERRED")
            entries=re.findall(r"\{[^{}]+\}",raw)
            need(len(entries)==3 and all("status=0 }" in x for x in entries[:2])
                 and "pmv4_e_unit_admission.py" in entries[0]
                 and "manager_guard.py" in entries[1]
                 and "pmv3_worker_release_gate.py" in entries[2]
                 and "status=1 }" in entries[2],
                 "RELEASE_RETRY_PREDECESSOR_GATE_EVIDENCE_MISSING")

    def verify_source_integration_predecessor(self, history, activation):
        need(os.path.lexists(history/"scheduled-acceptance.json"),
             "SOURCE_INTEGRATION_PREDECESSOR_NOT_ACCEPTED")
        self.verify_retry_predecessor(history,activation,require_gate_skip=False)
        accepted=json.loads(self.n["read"](history/"scheduled-acceptance.json",0,0o400))
        need(accepted.get("evidence",{}).get("bounded_release_retry_policy_verified") is True,
             "SOURCE_INTEGRATION_PREDECESSOR_RETRY_NOT_VERIFIED")

    def verify_closed_loop_predecessor(self, history, activation):
        self.verify_source_integration_predecessor(history, activation)
        accepted=json.loads(self.n["read"](history/"scheduled-acceptance.json",0,0o400))
        need(accepted.get("evidence",{}).get("independent_source_policy_verified") is True,
             "CLOSED_LOOP_PREDECESSOR_SOURCE_POLICY_NOT_ACCEPTED")

    def verify_breaker_policy_source(self):
        expected = BREAKER_POLICY_SOURCE
        repo = Path(expected["repository"])
        need(repo.resolve(strict=True) == repo, "BREAKER_CUSTODY_POLICY_REPOSITORY_ALIAS")
        info = repo.lstat()
        need(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 1000
             and not info.st_mode & 0o022, "BREAKER_CUSTODY_POLICY_REPOSITORY_CUSTODY")
        git = self.p["git"]
        need(git(repo, "rev-parse", "HEAD").decode().strip() == expected["revision"]
             and not git(repo, "status", "--porcelain", "--untracked-files=all").strip(),
             "BREAKER_CUSTODY_POLICY_REPOSITORY_REVISION")
        raw = git(repo, "show", expected["revision"] + ":" + BREAKER_POLICY_REL)
        protected = self.p["read"](Path("/opt/jason/releases") / LKG / BREAKER_POLICY_REL, 0)
        need(raw == protected and digest(raw) == expected["policy_sha256"],
             "BREAKER_CUSTODY_POLICY_SOURCE_MISMATCH")
        return dict(expected)

    def wait_for_fresh_pipeline_readback(self, attempts=46):
        """Wait outside the production locks for the existing trusted publisher.

        This is a prerequisite, not native health acceptance. The actual
        independent evaluator, 120-second freshness gate, breaker, source,
        image, audit and ticket checks still run in protected().
        """
        path = MANAGER/"protected-readback/production-drift.json"
        for attempt in range(attempts):
            row = json.loads(self.p["read"](path,1000,0o600))
            need(row.get("schema_version") == "1.0"
                 and row.get("status") == "pass" and row.get("problems") == [],
                 "PIPELINE_READBACK_NOT_CLEAN")
            observed = datetime.fromisoformat(row["observed_at"])
            age = (datetime.now(timezone.utc)-observed).total_seconds()
            need(observed.utcoffset() is not None and age >= 0,
                 "PIPELINE_READBACK_TIME_INVALID")
            if age <= 40:
                return
            if attempt+1 < attempts:
                time.sleep(2)
        need(False,"PIPELINE_FRESH_READBACK_UNAVAILABLE")

    def verify_normal_manager_rollback_predecessor(self):
        """Read-only proof of the one reviewed terminal rollback.

        The pause remains intact. A fresh candidate and the existing exact
        authenticated Owner decision are still required before installation.
        """
        evidence = NORMAL_MANAGER_ROLLBACK_EVIDENCE
        failed = evidence["failed_candidate_sha"]
        need(self.predecessor == NORMAL_MANAGER_BASELINE
             and getattr(self, "retirement_requested", False) is True
             and self.candidate != failed,
             "NORMAL_MANAGER_ROLLBACK_CONTEXT")
        history = STATE / failed
        meta = history.lstat()
        need(stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
             and stat.S_IMODE(meta.st_mode) == 0o700
             and history.resolve(strict=True) == history
             and {p.name for p in history.iterdir()} ==
                 {"approval.json", "receipt-image.json", "rollback.json"},
             "NORMAL_MANAGER_ROLLBACK_HISTORY_CUSTODY")
        raw = self.n["read"](history/"approval.json",0,0o400,8_000_000)
        receipt_raw = self.n["read"](history/"receipt-image.json",0,0o400)
        rollback_raw = self.n["read"](history/"rollback.json",0,0o400)
        need(digest(raw) == evidence["approval_sha256"]
             and digest(receipt_raw) == evidence["receipt_sha256"]
             and digest(rollback_raw) == evidence["rollback_sha256"],
             "NORMAL_MANAGER_ROLLBACK_HISTORY_CHANGED")
        approval, rollback = json.loads(raw), json.loads(rollback_raw)
        scope = approval["scope"]
        receipt = self.g["validate_receipt"](json.loads(receipt_raw))
        sha = pipeline_scope_sha(scope)
        need(scope["policy"]["candidate_sha"] == failed
             and scope["predecessor_candidate_sha"] == self.predecessor
             and approval["owner_action"] == "RETIRE-EXACT-GLOBAL-PRODUCTION-FREEZE"
             and approval["owner_scope_sha256"] == digest(canon(self.owner_scope(scope)))
             and approval["scope_sha256"] == sha
             and receipt["candidate_sha"] == failed
             and receipt["scope_sha256"] == sha
             and receipt["approval_sha256"] == digest(raw)
             and receipt["predecessor_candidate_sha"] == self.predecessor
             and rollback["scope_sha256"] == sha
             and rollback["status"] == "predecessor_restored_engineering_paused"
             and rollback["production_authority"] is False,
             "NORMAL_MANAGER_ROLLBACK_SCOPE_MISMATCH")
        failed_release = ROOT/"releases"/failed
        targets = {failed_release / p.relative_to(self.release.parent)
                   if p.is_relative_to(self.release.parent) else p
                   for p in self.approved_targets()}
        need(scope["installation_targets"] == sorted(map(str,targets)),
             "NORMAL_MANAGER_ROLLBACK_TARGETS_CHANGED")
        before = decode(approval["before_images"],targets)
        after = decode(approval["after_images"],targets-{RECEIPT})
        need(scope["before"] == {str(k):describe(v) for k,v in before.items()}
             and scope["after"] == {str(k):describe(v) for k,v in after.items()},
             "NORMAL_MANAGER_ROLLBACK_IMAGES_CHANGED")
        pause = after[PAUSE]
        need(pause is not None and pause[1:] == (1000,1000,0o600)
             and digest(pause[0]) == OLD[PAUSE][2]
             and not os.path.lexists(failed_release),
             "NORMAL_MANAGER_ROLLBACK_PAUSE_OR_RELEASE_CHANGED")
        for path, value in before.items():
            need(snapshot(path) == (pause if path == PAUSE else value),
                 "NORMAL_MANAGER_ROLLBACK_LIVE_MISMATCH:"+path.name)
        return dict(evidence)

    def post_retirement_reader_images(self,before,after):
        migration,policy=(before[p] for p in (POST_RETIREMENT_MIGRATION,POST_RETIREMENT_POLICY))
        need(migration is not None and policy is not None
             and migration[1:]==policy[1:]==(0,0,0o600),"POST_RETIREMENT_READER_CUSTODY")
        m,q=json.loads(migration[0]),json.loads(policy[0])
        need(m["source_sha"]==q["source_sha"]==POST_RETIREMENT_SOURCE_BASELINE
             and m["schema_version"]=="2.0" and q["schema_version"]=="3.0"
             and q["native_reader_migration_receipt_sha256"]==digest(migration[0])
             and q["per_release_review_required"] is True,"POST_RETIREMENT_READER_POLICY")
        old_path=ROOT/"releases"/self.predecessor/"tools"/"jason_self_heal_watchdog.py"
        new_path=self.release/"jason_self_heal_watchdog.py"
        old=self.p["read"](old_path,0,0o444)
        new=after[new_path]
        matches=[row for row in m["installed_readers"] if row["path"]==str(old_path)]
        need(len(matches)==1 and new==image(old,0,0o444)
             and matches[0]["sha256"]==digest(old),"POST_RETIREMENT_WATCHDOG_REBIND")
        matches[0]["path"]=str(new_path)
        updated=canon(m)
        q["native_reader_migration_receipt_sha256"]=digest(updated)
        return {POST_RETIREMENT_MIGRATION:image(updated,0,0o600),
                POST_RETIREMENT_POLICY:image(canon(q),0,0o600)}

    def inspect(self):
        need(not os.path.lexists(self.directory) and not os.path.lexists(self.release.parent),
             "PIPELINE_SUCCESSOR_ALREADY_PRESENT")
        self.n["directory"](STATE,0o700)
        prior = snapshot(RECEIPT)
        need(prior is not None and prior[1:] == (0,0,0o444), "PIPELINE_PRIOR_RECEIPT_CUSTODY")
        receipt = self.g["validate_receipt"](json.loads(prior[0]))
        need(receipt["candidate_sha"] == self.predecessor, "PIPELINE_PRIOR_SOURCE_CHANGED")
        history = STATE / self.predecessor
        self.n["directory"](history,0o700)
        old_approval = self.n["read"](history/"approval.json",0,0o400,8_000_000)
        old = json.loads(old_approval)
        need(digest(old_approval) == receipt["approval_sha256"]
             and self.n["read"](history/"receipt-image.json",0,0o400) == prior[0]
             and old["scope_sha256"] == receipt["scope_sha256"]
             and digest(canon(old["scope"])) == receipt["scope_sha256"],
             "PIPELINE_PRIOR_APPROVAL_CHANGED")
        activated = json.loads(self.n["read"](history/"activation.json",0,0o400))
        need(activated.get("scope_sha256") == receipt["scope_sha256"]
             and activated.get("status") == "resumed_pending_scheduled_acceptance",
             "PIPELINE_PRIOR_ACTIVATION_NOT_VERIFIED")
        fault_recovery = self.predecessor == WATCHDOG_RECOVERY_BASELINE
        if fault_recovery:
            self.attest_failed_predecessor()
        else:
            self.read_guard(self.predecessor)
        protected = self.protected(failed_manager_recovery=True) if fault_recovery else self.protected()
        need(protected["effective_policy_sha256"] == receipt["effective_policy_sha256"],
             "PIPELINE_EFFECTIVE_POLICY_CHANGED")
        rollback_predecessor = None
        if self.predecessor == TODO_CONFLICT_BASELINE:
            failed = json.loads(self.n["read"](history/"activation-rollback.json",0,0o400))
            need(failed.get("status") == "engineering_paused_after_failed_acceptance"
                 and failed.get("scope_sha256") == receipt["scope_sha256"]
                 and failed.get("production_authority") is False
                 and not os.path.lexists(history/"scheduled-acceptance.json")
                 and not os.path.lexists(history/"rollback.json"),
                 "TODO_CONFLICT_PREDECESSOR_FAILURE_NOT_ATTESTED")
            encoded = old["after_images"][str(PAUSE)]
        elif self.predecessor == RELEASE_RETRY_BASELINE:
            need(snapshot(PAUSE) is None,"RELEASE_RETRY_PREDECESSOR_PAUSED")
            self.verify_retry_predecessor(history,activated,require_gate_skip=True)
            encoded = old["after_images"][str(PAUSE)]
        elif self.predecessor == SOURCE_INTEGRATION_BASELINE:
            need(snapshot(PAUSE) is None,"SOURCE_INTEGRATION_PREDECESSOR_PAUSED")
            self.verify_source_integration_predecessor(history,activated)
            encoded = old["after_images"][str(PAUSE)]
        elif self.predecessor in CLOSED_LOOP_BASELINES:
            self.verify_closed_loop_predecessor(history,activated)
            if snapshot(PAUSE) is not None:
                need(self.predecessor == NORMAL_MANAGER_BASELINE
                     and getattr(self,"retirement_requested",False) is True,
                     "CLOSED_LOOP_PREDECESSOR_PAUSED")
                rollback_predecessor = self.verify_normal_manager_rollback_predecessor()
            if self.predecessor in CUSTODY_BASELINES:
                self.verify_breaker_policy_source()
            encoded = old["after_images"][str(PAUSE)]
        else:
            encoded = old["before_images"][str(PAUSE)]
        pause = (base64.b64decode(encoded[0],validate=True),*encoded[1:])
        need(pause[1:] == (1000,1000,0o600) and digest(pause[0]) == OLD[PAUSE][2],
             "PIPELINE_PRIOR_PAUSE_CHANGED")
        self.pause_image = pause
        if self.predecessor == TODO_CONFLICT_BASELINE:
            need(snapshot(PAUSE) == pause, "TODO_CONFLICT_REQUIRES_RESTORED_PAUSE")
        source = self.g["PIPELINE_SOURCE"]
        need(source.is_symlink() and os.readlink(source) == self.p["SOURCE_TARGET"]
             and self.p["git"](source,"rev-parse","HEAD").decode().strip()
             == self.g["PIPELINE_SOURCE_SHA"]
             and not self.p["git"](source,"status","--porcelain","--untracked-files=all").strip(),
             "PIPELINE_PINNED_SOURCE_CHANGED")
        for path in map(Path,self.g["PIPELINE_WRITES"]):
            m = path.stat()
            need(stat.S_ISDIR(m.st_mode) and m.st_uid == m.st_gid == 1000
                 and not m.st_mode & 0o022, "PIPELINE_WRITE_DIRECTORY_CUSTODY")
        before = {path:snapshot(path) for path in self.approved_targets()}
        need(before[PAUSE] in (None,pause) and before[RECEIPT] == prior,
             "PIPELINE_PAUSE_OR_RECEIPT_CHANGED")
        need(all(before[path] is None for path in before if self.release.parent in path.parents),
             "PIPELINE_IMMUTABLE_TARGET_EXISTS")
        unit_rel = "infrastructure/pmv4-e-engineering-manager/systemd/" + SERVICES[0]
        new_unit = self.code[unit_rel]
        need(new_unit == self.m["units"](REPO)[unit_rel]
             and digest(before[PIPELINE_UNIT][0]) == receipt["unit_sha256"][SERVICES[0]],
             "PIPELINE_UNIT_SOURCE_CHANGED")
        after = {PIPELINE_UNIT:image(new_unit,0,0o644),
                 MANAGER_GUARD:image(self.code["tools/pmv4_e_engineering_manager_guard.py"],0,0o444),
                 PAUSE:pause,self.release.parent/"predecessor.json":image(prior[0],0,0o444)}
        if self.predecessor == NORMAL_MANAGER_BASELINE:
            for path,value in normal_manager_stage_images(self.code).items():
                # Never overwrite a different native generation or adopt an
                # unrecorded existing artifact. All three files are absent in
                # the accepted predecessor, and rollback removes only ours.
                need(before[path] is None, "NORMAL_MANAGER_STAGE_TARGET_ALREADY_PRESENT")
                self.n["directory"](path.parent,0o755)
                after[path] = value
        pipeline_hashes = {}
        for name in sorted(self.pipeline_artifact_names()):
            live = snapshot(LIB/name)
            if self.predecessor == CLOSED_LOOP_BASELINE and name == "issue_resolution_engine.py":
                # This was a legacy runtime artifact, not a prior manager pin.
                # Pin its exact already installed predecessor bytes before
                # moving it into the root receipt's verified pipeline inventory.
                accepted = self.p["git"](REPO,"show",self.predecessor+":tools/"+name)
            elif receipt["schema_version"] == "1.1":
                accepted = self.p["read"](ROOT/"releases"/self.predecessor/"tools"/name,0,0o444)
                need(digest(accepted) == receipt["pipeline_artifact_sha256"][name],
                     "PIPELINE_PREDECESSOR_ARTIFACT_CHANGED:"+name)
            else:
                accepted = self.p["git"](source,"show",self.g["PIPELINE_SOURCE_SHA"]+":tools/"+name)
            need(live is not None and live[1] == live[2] == 1000 and live[0] == accepted,
                 "PIPELINE_UNAPPROVED_WORKER_CHANGED:"+name)
            raw = self.code["tools/"+name] if name in self.changed_workers else live[0]
            if name == PIPELINE_PROGRAM.name or name in self.changed_workers:
                after[LIB/name] = (raw,*live[1:])
            after[self.release/name] = image(raw,0,0o444)
            pipeline_hashes[name] = digest(raw)
        artifact_hashes = {}
        for name,pin in receipt["artifact_sha256"].items():
            raw = self.p["read"](LIB/name,1000)
            need(digest(raw) == pin, "PIPELINE_PREVIOUS_ARTIFACT_CHANGED:"+name)
            if self.predecessor in (CLOSED_LOOP_BASELINE, WATCHDOG_RECOVERY_BASELINE, NORMAL_MANAGER_BASELINE, POST_RETIREMENT_MANAGER_BASELINE) and name in self.changed_workers:
                live = before[LIB/name]
                need(live is not None and live[0] == raw and live[1] == live[2] == 1000,
                     "CLOSED_LOOP_WATCHDOG_CUSTODY")
                raw = self.code["tools/"+name]
                after[LIB/name] = (raw,*live[1:])
            after[self.release/name] = image(raw,0,0o444)
            artifact_hashes[name] = digest(raw)
        if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            after.update(self.post_retirement_reader_images(before,after))
        recipe = {k:v for k,v in receipt.items() if k not in
                  ("candidate_sha","scope_sha256","approval_sha256","accepted_at",
                   "schema_version","action","guard_sha256","unit_sha256")}
        recipe.update(schema_version="1.1",action=self.g["PIPELINE_ACTION"],
                      predecessor_candidate_sha=self.predecessor,
                      predecessor_receipt_sha256=digest(prior[0]),
                      engineering_source_sha=self.g["PIPELINE_SOURCE_SHA"],
                      pipeline_artifact_sha256=pipeline_hashes,
                      artifact_sha256=artifact_hashes,
                      guard_sha256=digest(after[MANAGER_GUARD][0]),
                      unit_sha256={**receipt["unit_sha256"],SERVICES[0]:digest(new_unit)})
        plan = {"action":self.g["PIPELINE_ACTION"],"policy":{"candidate_sha":self.candidate,
                  "rollback_sha":LKG},"predecessor_candidate_sha":self.predecessor,
                "queue_cutover":False,"production_authority":False,"provider_writes":False,
                "runtime_or_mcp_restart_allowed":False,"freeze_or_hold_change":False,
                "rollback_authorized":True,"restore_pause_on_failed_scheduled_acceptance":True,
                "restore_pause_on_completed_work_stage_failure":True,
                "resume_after_verified_cutover":True,"temporary_timer_stops":list(self.transaction_triggers()),
                "readonly_systemd_acceptance_probe":"jason-engineering-pipeline-contract-acceptance",
                "temporary_probe_write_paths":[self.m["LIFECYCLE_EVENTS"],self.m["SUPPORT_CLOSURE"]],
                "installation_targets":sorted(str(x) for x in before),
                "before":{str(k):describe(v) for k,v in before.items()},
                "after":{str(k):describe(v) for k,v in after.items()},
                "root_receipt_recipe":recipe,"protected_health":protected,
                "source_hashes":{k:digest(v) for k,v in self.code.items()},
                "rollback":"restore exact predecessor receipt and files; retain verified engineering pause; native revalidation only"}
        if self.predecessor in SCHEDULED_BASELINES:
            plan.update(worker_replacements=sorted(self.changed_workers),
                        required_scheduled_cycles=2, quarantine_existing_todo_identity="TODO-OPS-013",
                        conflicted_issues=[1459,1500],preserve_existing_issue_authority=True)
        if self.predecessor == RELEASE_RETRY_BASELINE:
            plan.update(release_gate_retry_budget_seconds=20,
                        retry_only_on_contention=True,legacy_release_guard_immediate=True,
                        preserve_predecessor_acceptance_requirements=True,
                        supersede_pending_only_before_first_worker_execution=True)
        if self.predecessor in SOURCE_POLICY_BASELINES:
            plan.update(source_integration_policy="independent_source_v1",
                        production_transaction_mutex_preserved=True,
                        exact_native_release_records_unchanged=True,
                        source_merges_not_rolled_back=True,
                        release_gate_retry_budget_seconds=20)
        if self.predecessor == CLOSED_LOOP_BASELINE:
            plan.update(closed_loop_source_review=review_closed_loop_delta(
                lambda *args: self.p["git"](REPO,*args),self.candidate),
                engineering_progress_detector_required=True)
        if self.predecessor == BREAKER_CUSTODY_BASELINE:
            plan.update(breaker_custody_source_review=review_breaker_custody_delta(
                lambda *args: self.p["git"](REPO,*args),self.candidate),
                breaker_policy_source=self.verify_breaker_policy_source(),
                engineering_progress_detector_required=True)
        if self.predecessor == REVIEWED_WORKER_BASELINE:
            plan.update(reviewed_worker_source_review=review_reviewed_worker_delta(
                            lambda *args:self.p["git"](REPO,*args),self.candidate),
                        breaker_policy_source=self.verify_breaker_policy_source(),
                        engineering_progress_detector_required=True)
        if self.predecessor == NORMAL_MANAGER_BASELINE:
            plan.update(normal_manager_source_review=review_normal_manager_delta(
                            lambda *args:self.p["git"](REPO,*args),self.candidate),
                        normal_manager_stage_targets=sorted(map(str,NORMAL_MANAGER_STAGE_FILES)),
                        normal_mode_activation=False,
                        breaker_policy_source=self.verify_breaker_policy_source(),
                        engineering_progress_detector_required=True)
        if self.predecessor == WATCHDOG_RECOVERY_BASELINE:
            plan.update(breaker_policy_source=self.verify_breaker_policy_source(),
                        engineering_progress_detector_required=True,
                        failed_unit_reset_scope=list(SERVICES),
                        precutover_exact_faults=list(WATCHDOG_RECOVERY_FAULTS),
                        derived_reporter_exit2_only={
                            "unit":DRIFT_REPORTER_UNIT,"pins":DRIFT_REPORTER_PINS,
                            "properties":DRIFT_REPORTER_EXIT2},
                        local_reasoning_runtime_activation=False)
        if self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            plan.update(post_retirement_reader_targets=sorted(map(str,POST_RETIREMENT_READER_TARGETS)),
                        post_retirement_source_baseline=POST_RETIREMENT_SOURCE_BASELINE,
                        preserve_retired_freeze_and_components=True,
                        breaker_policy_source=self.verify_breaker_policy_source(),
                        engineering_progress_detector_required=True)
        if rollback_predecessor is not None:
            plan["normal_manager_rollback_predecessor"] = rollback_predecessor
        if getattr(self,"retirement_requested",False):
            plan["normal_retirement"] = self.retirement_helper()["prepare"](self,plan,globals())
        return plan,before,after

    def retirement_helper(self):
        need(self.predecessor == NORMAL_MANAGER_BASELINE, "NORMAL_RETIREMENT_PREDECESSOR")
        return load(self.code["tools/production_freeze_retirement.py"],
                    REPO/"tools/production_freeze_retirement.py")

    def owner_scope(self, plan):
        if "normal_retirement" not in plan:
            return plan
        return self.retirement_helper()["owner_scope"](plan)

    def persist(self):
        self.directory.mkdir(mode=0o700); self.n["sync_dir"](STATE)
        row = {"scope":self.plan,"scope_sha256":pipeline_scope_sha(self.plan),
               "owner_oid":self.actor,"approved_at":stamp(),
               "before_images":encode(self.before),"after_images":encode(self.after)}
        if "normal_retirement" in self.plan:
            exact = self.owner_scope(self.plan)
            row.update(owner_scope_sha256=digest(canon(exact)),owner_action=exact["action"])
        raw = canon(row)
        self.n["write"](self.directory/"approval.json",raw,0o400)
        receipt = {**self.plan["root_receipt_recipe"],"candidate_sha":self.candidate,
                   "scope_sha256":row["scope_sha256"],"approval_sha256":digest(raw),"accepted_at":stamp()}
        self.g["validate_receipt"](receipt)
        self.receipt_bytes = canon(receipt)
        self.n["write"](self.directory/"receipt-image.json",self.receipt_bytes,0o400)
        self.after[RECEIPT] = image(self.receipt_bytes,0,0o444)

    def load_record(self, *, allow_unpublished=False):
        self.n["directory"](STATE,0o700); self.n["directory"](self.directory,0o700)
        raw = self.n["read"](self.directory/"approval.json",0,0o400,8_000_000)
        row = json.loads(raw); self.plan = row["scope"]
        sha = pipeline_scope_sha(self.plan)
        need(row["scope_sha256"] == sha
             and self.plan["policy"]["candidate_sha"] == self.candidate
             and self.plan["predecessor_candidate_sha"] == self.predecessor
             and self.plan["source_hashes"] == {k:digest(v) for k,v in self.code.items()}
             and set(self.plan["installation_targets"]) == {str(x) for x in self.approved_targets()}
             and re.fullmatch("[0-9a-f-]{36}",str(row.get("owner_oid",""))) is not None,
             "PIPELINE_APPROVAL_IDENTITY")
        if "normal_retirement" in self.plan:
            exact = self.owner_scope(self.plan)
            need(row.get("owner_action")==exact["action"]
                 and row.get("owner_scope_sha256")==digest(canon(exact)),
                 "NORMAL_RETIREMENT_PARENT_APPROVAL_MISSING")
        self.before = decode(row["before_images"],self.approved_targets())
        self.after = decode(row["after_images"],self.approved_targets()-{RECEIPT})
        need(self.plan["before"] == {str(k):describe(v) for k,v in self.before.items()}
             and self.plan["after"] == {str(k):describe(v) for k,v in self.after.items()},
             "PIPELINE_APPROVAL_IMAGES_CHANGED")
        self.pause_image = self.after[PAUSE]
        need(self.pause_image[1:] == (1000,1000,0o600)
             and digest(self.pause_image[0]) == OLD[PAUSE][2],"PIPELINE_APPROVED_PAUSE_CHANGED")
        if allow_unpublished and not os.path.lexists(self.directory/"receipt-image.json"):
            need(all(snapshot(k) == v for k,v in self.before.items()),
                 "PIPELINE_MUTATION_BEFORE_DURABLE_RECEIPT")
            self.receipt_bytes = None
            self.after[RECEIPT] = self.before[RECEIPT]
            return sha
        self.receipt_bytes = self.n["read"](self.directory/"receipt-image.json",0,0o400)
        receipt = self.g["validate_receipt"](json.loads(self.receipt_bytes))
        need(receipt["approval_sha256"] == digest(raw) and receipt["scope_sha256"] == sha
             and receipt["candidate_sha"] == self.candidate
             and all(receipt[k] == v for k,v in self.plan["root_receipt_recipe"].items()),
             "PIPELINE_RECEIPT_SCOPE_CHANGED")
        self.after[RECEIPT] = image(self.receipt_bytes,0,0o444)
        return sha

    def change(self,path,before,after):
        if before != after:
            replace_exact(path,before,after,self.p["rename_noreplace"])

    def pause(self):
        current = snapshot(PAUSE)
        need(current in (None,self.pause_image),"PIPELINE_FOREIGN_PAUSE")
        self.change(PAUSE,current,self.pause_image)

    def quiesce(self,names,attempts=1200,*,rollback=False):
        allowed = {"inactive","failed"} if rollback else {"inactive"}
        for _ in range(attempts):
            if all((r := self.properties(n,False)).get("ActiveState") in allowed and
                   r.get("MainPID") in ("","0") for n in names):
                return
            time.sleep(2)
        need(False,"PIPELINE_WORKER_NOT_QUIESCENT")

    def verify_successor_topology_and_source(self,*,resumed=False):
        self.read_guard(self.candidate)
        for path,value in self.after.items():
            need(snapshot(path) == (None if resumed and path == PAUSE else value),
                 "PIPELINE_INSTALLED_FILE_CHANGED:"+path.name)
        need(self.protected() == self.plan["protected_health"],"PIPELINE_PROTECTED_STATE_CHANGED")
        if self.predecessor in CUSTODY_BASELINES:
            need(self.verify_breaker_policy_source() == self.plan["breaker_policy_source"],
                 "BREAKER_CUSTODY_APPROVED_POLICY_SOURCE_CHANGED")

    def namespace_probe(self):
        # No real work item is run. The exact system-manager sandbox is tested
        # using only a provider-free readback and temporary atomic file operations.
        code = """
import os, runpy, tempfile
from pathlib import Path
g=runpy.run_path('/usr/local/lib/jason/pmv4-e-engineering-manager/manager_guard.py')
g['status']()
g['verify_pipeline_sandbox']()
for directory in (
    '/var/lib/jason/openclaw/autonomous-repair/lifecycle-events',
    '/home/al/jason-worktrees/support-repair-closure',
):
    fd,name=tempfile.mkstemp(prefix='.jason-contract-probe-',suffix='.tmp',dir=directory)
    p=Path(name); dest=p.with_suffix('.renamed.tmp')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(b'provider-free pipeline filesystem probe')
            f.flush();os.fsync(f.fileno())
        os.rename(p,dest)
        assert dest.read_bytes()==b'provider-free pipeline filesystem probe'
    finally:
        p.unlink(missing_ok=True);dest.unlink(missing_ok=True)
print('PIPELINE_NAMESPACE_CONTRACT_VERIFIED')
"""
        args = ["/usr/bin/systemd-run","--quiet","--wait","--pipe","--collect",
                "--unit=jason-engineering-pipeline-contract-acceptance"]
        for prop in ("User=al","Group=al","NoNewPrivileges=yes","PrivateTmp=yes",
                     "ProtectSystem=strict","ProtectHome=read-only","Environment=HOME=/home/al",
                     "Environment=XDG_RUNTIME_DIR=/run/user/1000",
                     "Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
                     "ReadWritePaths="+" ".join(self.g["PIPELINE_WRITES"])):
            args.extend(["-p",prop])
        need(self.command([*args,"/usr/bin/python3","-I","-B","-c",code],150).strip()
             == b"PIPELINE_NAMESPACE_CONTRACT_VERIFIED","PIPELINE_NAMESPACE_PROBE_FAILED")

    def restore(self):
        with self.n["locks"]():
            self.pause()
        self.quiesce((SERVICES[0],),rollback=True)
        with self.n["locks"]():
            for path,old in self.before.items():
                if path != PAUSE:
                    need(snapshot(path) in (old,self.after[path]),
                         "PIPELINE_FOREIGN_ROLLBACK_FILE:"+path.name)
                    cleanup_staged(path,(old,self.after[path]))
            self.systemctl(["stop",*self.transaction_triggers()])
            self.quiesce(self.transaction_reader_services(),45,rollback=True)
            for path in [x for x in reversed(sorted(self.after)) if x not in (PAUSE,RECEIPT)] + [RECEIPT]:
                current=snapshot(path)
                need(current in (self.before[path],self.after[path]),"PIPELINE_ROLLBACK_FILE_CHANGED")
                self.change(path,current,self.before[path])
            for d in (self.release,self.release.parent):
                if d.exists(): d.rmdir(); self.n["sync_dir"](d.parent)
            self.systemctl(["daemon-reload"])
            for service in SERVICES:
                if self.properties(service,False).get("ActiveState")=="failed":
                    self.systemctl(["reset-failed",service])
            self.systemctl(["start",*self.transaction_triggers()])
        self.native_revalidation()
        self.read_guard(self.predecessor)
        need(self.protected() == self.plan["protected_health"]
             and all(snapshot(k) == (self.pause_image if k == PAUSE else v)
                     for k,v in self.before.items()),"PIPELINE_ROLLBACK_READBACK_FAILED")
        self.n["write"](self.directory/"rollback.json",canon({
            "status":"predecessor_restored_engineering_paused",
            "scope_sha256":pipeline_scope_sha(self.plan),"at":stamp(),
            "production_authority":False}),0o400)

    def apply(self,plan,sha):
        manager_sha = pipeline_scope_sha(plan)
        exact = self.owner_scope(plan)
        need(sha == digest(canon(exact)),"PIPELINE_EXACT_SCOPE_REQUIRED")
        self.actor = self.n["owner"](exact)
        sha = manager_sha
        self.plan = plan
        if "normal_retirement" in plan or self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
            self.wait_for_fresh_pipeline_readback()
        with self.n["locks"]():
            need(source_review(self.candidate,self.p,baseline=self.predecessor,
                               source_files=self.source_files,supporting_files=self.supporting_files) == self.code,
                 "PIPELINE_APPROVED_SOURCE_CHANGED")
            again,self.before,self.after = self.inspect()
            need(again == plan,"PIPELINE_APPROVED_SCOPE_CHANGED")
            self.persist()
        fault_recovery = self.predecessor == WATCHDOG_RECOVERY_BASELINE
        mutation_started = not fault_recovery
        try:
            if not fault_recovery:
                with self.n["locks"](): self.pause()
                self.quiesce((SERVICES[0],))
            if "normal_retirement" in plan or self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
                self.wait_for_fresh_pipeline_readback()
            with self.n["locks"]():
                protected = (self.protected(failed_manager_recovery=True)
                             if fault_recovery else self.protected())
                need(protected == plan["protected_health"],"PIPELINE_PRECUTOVER_HEALTH_CHANGED")
                if fault_recovery:
                    self.attest_failed_predecessor()
                else:
                    self.read_guard(self.predecessor)
                if self.predecessor == RELEASE_RETRY_BASELINE:
                    history=STATE/self.predecessor
                    activated=json.loads(self.n["read"](history/"activation.json",0,0o400))
                    self.verify_retry_predecessor(history,activated,require_gate_skip=False)
                if self.predecessor == SOURCE_INTEGRATION_BASELINE:
                    history=STATE/self.predecessor
                    activated=json.loads(self.n["read"](history/"activation.json",0,0o400))
                    self.verify_source_integration_predecessor(history,activated)
                if self.predecessor in CLOSED_LOOP_BASELINES:
                    history=STATE/self.predecessor
                    activated=json.loads(self.n["read"](history/"activation.json",0,0o400))
                    self.verify_closed_loop_predecessor(history,activated)
                    if self.predecessor in CUSTODY_BASELINES:
                        need(self.verify_breaker_policy_source() == plan["breaker_policy_source"],
                             "BREAKER_CUSTODY_APPROVED_POLICY_SOURCE_CHANGED")
                if "normal_manager_rollback_predecessor" in plan:
                    need(self.verify_normal_manager_rollback_predecessor()
                         == plan["normal_manager_rollback_predecessor"],
                         "NORMAL_MANAGER_ROLLBACK_PROOF_CHANGED")
                for path,old in self.before.items():
                    need(snapshot(path) == (self.pause_image if path == PAUSE and not fault_recovery else old),
                         "PIPELINE_PRECUTOVER_FILE_CHANGED")
                if fault_recovery:
                    drift = json.loads(self.p["read"](MANAGER/"production-drift.json",0,0o600))
                    control = json.loads(self.p["read"](MANAGER/"production-control-state.json",0,0o600))
                    verify_failed_manager_drift(control,drift,drift)
                    evidence = {name:self.properties(name,False) for name in SERVICES}
                    need(all(row.get("ActiveState") == "failed" and row.get("MainPID") == "0"
                             for row in evidence.values()),"WATCHDOG_RECOVERY_NOT_QUIESCENT")
                    self.n["write"](self.directory/"precutover-fault.json",canon({
                        "scope_sha256":sha,"observed_at":drift["observed_at"],
                        "problems":drift["problems"],"breaker":control["circuit_breaker"],
                        "services":evidence,"production_authority":False,
                    }),0o400)
                    mutation_started = True
                self.systemctl(["stop",*self.transaction_triggers()])
                if fault_recovery:
                    self.pause()
                    self.quiesce(SERVICES,45,rollback=True)
                else:
                    self.quiesce(self.transaction_reader_services(),45)
                self.release.parent.mkdir(mode=0o755); self.n["sync_dir"](self.release.parent.parent)
                self.release.mkdir(mode=0o755); self.n["sync_dir"](self.release.parent)
                for path,value in self.after.items():
                    if path not in (PAUSE,RECEIPT): self.change(path,self.before[path],value)
                self.change(RECEIPT,self.before[RECEIPT],self.after[RECEIPT])
                self.systemctl(["daemon-reload"])
                if fault_recovery:
                    for service in SERVICES:
                        props = self.properties(service,False)
                        need(props.get("ActiveState") == "failed" and props.get("MainPID") == "0",
                             "WATCHDOG_RECOVERY_FAILED_STATE_CHANGED")
                    self.systemctl(["reset-failed",*SERVICES])
                self.systemctl(["start",*self.transaction_triggers()])
                self.read_guard(self.candidate)
                self.namespace_probe()
            self.native_revalidation()
            if "normal_retirement" in plan or self.predecessor in (POST_RETIREMENT_MANAGER_BASELINE,REVIEWED_WORKER_BASELINE):
                self.wait_for_fresh_pipeline_readback()
            with self.n["locks"]():
                self.verify_successor_topology_and_source()
                self.n["write"](self.directory/"result.json",canon({
                    "status":"cutover_verified_paused","scope_sha256":sha,"at":stamp(),
                    "production_authority":False}),0o400)
                self.n["write"](self.directory/"activation-attempt.json",canon({
                    "scope_sha256":sha,"pause_sha256":OLD[PAUSE][2],"rollback_authorized":True,
                    "at":stamp()}),0o400)
                self.change(PAUSE,self.pause_image,None)
                self.n["write"](self.directory/"activation.json",canon({
                    "status":"resumed_pending_scheduled_acceptance","scope_sha256":sha,
                    "at":stamp(),"production_authority":False}),0o400)
        except BaseException:
            if mutation_started:
                self.restore()
            elif fault_recovery:
                self.n["write"](self.directory/"rollback.json",canon({
                    "status":"no_mutation_after_durable_receipt",
                    "scope_sha256":sha,"at":stamp(),"production_authority":False}),0o400)
            raise
        print("ENGINEERING_PIPELINE_SUCCESSOR_RESUMED_PENDING_SCHEDULED_ACCEPTANCE")

    def recover(self):
        sha=self.load_record(allow_unpublished=True)
        need(not os.path.lexists(self.directory/"scheduled-acceptance.json")
             and not os.path.lexists(self.directory/"rollback.json")
             and not os.path.lexists(self.directory/"activation.json"),
             "PIPELINE_RECOVERY_NOT_INTERRUPTED")
        if self.receipt_bytes is None:
            self.n["write"](self.directory/"rollback.json",canon({
                "status":"no_mutation_before_durable_receipt","scope_sha256":sha,
                "at":stamp(),"production_authority":False}),0o400)
            return
        self.restore()

    def verify_activation(self):
        self.load_record()
        act=json.loads(self.n["read"](self.directory/"activation.json",0,0o400))
        pipeline=json.loads(self.p["read"](PAUSE.parent/"engineering-pipeline-state.json",1000,0o600))
        required={"support_repair","todo_intake","development","integration","release_bridge",
                  "engineering_supervisor","release_breaker_recovery"}
        start=datetime.fromisoformat(act["at"])
        finished=pipeline.get("finished_at")
        if not (finished and datetime.fromisoformat(finished)>=start
                and set(pipeline.get("stages",{}))==required
                and all(x.get("status")=="succeeded" for x in pipeline["stages"].values())):
            print("PIPELINE_FULL_STAGE_ACCEPTANCE_PENDING_OR_FAILED")
            return False
        watchdog=dict(x.split("=",1) for x in self.systemctl(
            ["show",SERVICES[1],"-pResult","-pExecMainStatus","-pExecMainExitTimestamp"]
        ).decode().splitlines() if "=" in x)
        try:
            watchdog_at=datetime.fromtimestamp(int(self.command([
                "/usr/bin/date","-d",watchdog["ExecMainExitTimestamp"],"+%s"
            ]).decode()),timezone.utc)
        except (OSError,ValueError,KeyError,PermissionError,subprocess.SubprocessError):
            watchdog_at=datetime.fromtimestamp(0,timezone.utc)
        if not (watchdog_at>=start and watchdog.get("Result")=="success"
                and watchdog.get("ExecMainStatus")=="0"):
            print("PIPELINE_SCHEDULED_WATCHDOG_ACCEPTANCE_PENDING")
            return False
        if self.predecessor in CLOSED_LOOP_BASELINES:
            observed=json.loads(self.p["read"](MANAGER.parent/"self-heal/state.json",1000,0o600))
            probe=observed.get("engineering_progress")
            try:
                probe_at=datetime.fromisoformat(observed.get("updated_at") or observed.get("last_verified_at") or observed.get("verified_at"))
            except (ValueError,TypeError):
                probe_at=datetime.fromtimestamp(0,timezone.utc)
            if not (probe_at>=start and isinstance(probe,dict)
                    and probe.get("probe_status")=="completed"):
                print("CLOSED_LOOP_FRESH_WATCHDOG_PROBE_PENDING")
                return False
        # Preserve the original native timer/authority/conflict/peer checks.
        return super().verify_activation()

    def record_scheduled_acceptance(self,sha,evidence,controller,pipeline,timer_at):
        if self.predecessor not in SCHEDULED_BASELINES:
            return super().record_scheduled_acceptance(sha,evidence,controller,pipeline,timer_at)
        if self.predecessor in (RELEASE_RETRY_BASELINE, *SOURCE_POLICY_BASELINES):
            need(controller.get("release_gate_status")=="allowed",
                 "RELEASE_RETRY_CONTROLLER_ADMISSION_NOT_VERIFIED")
            evidence={**evidence,"bounded_release_retry_policy_verified":True}
        state_dir=PAUSE.parent
        if self.predecessor in SOURCE_POLICY_BASELINES:
            queue=json.loads(self.p["read"](state_dir/"pmv3-integration-queue-state.json",1000,0o600))
            view=controller.get("integration_queue") or {}
            backlog=queue.get("source_backlog") or {}
            need(queue.get("integration_policy")=="independent_source_v1"
                 and queue.get("production_authority") is False
                 and queue.get("release_lock") is None
                 and queue.get("status") in ("idle","integrating","source_backlog")
                 and view.get("integration_policy")=="independent_source_v1"
                 and view.get("production_authority") is False
                 and view.get("status")==queue.get("status")
                 and backlog.get("verified_production_sha")==LKG
                 and backlog.get("production_authority") is False
                 and backlog.get("main_sha")==queue.get("main_sha")
                 and backlog.get("pending_production_review")==(queue.get("main_sha")!=LKG)
                 and datetime.fromisoformat(controller["started_at"]) <= datetime.fromisoformat(queue["updated_at"]) <= datetime.fromisoformat(controller["finished_at"]),
                 "SOURCE_INTEGRATION_SCHEDULED_POLICY_NOT_VERIFIED")
            evidence={**evidence,"independent_source_policy_verified":True,
                      "source_backlog_preserved":True,"native_production_unchanged":True}
        if self.predecessor in CUSTODY_BASELINES:
            ledger=json.loads(self.p["read"](state_dir/"release-breaker-recovery-state.json",1000,0o600))
            route=verify_scheduled_breaker_policy_route(pipeline,ledger)
            need(self.verify_breaker_policy_source() == BREAKER_POLICY_SOURCE,
                 "BREAKER_CUSTODY_SCHEDULED_POLICY_SOURCE_CHANGED")
            evidence={**evidence,"breaker_policy_route_verified":True,
                      "breaker_policy_source":route}
        intake=json.loads(self.p["read"](state_dir/"todo-intake-state.json",1000,0o600))
        supervisor=json.loads(self.p["read"](state_dir/"engineering-supervisor-state.json",1000,0o600))
        conflict=(intake.get("identity_conflicts") or {}).get("TODO-OPS-013",{})
        cycle_start=datetime.fromisoformat(controller["started_at"])
        cycle_finish=datetime.fromisoformat(controller["finished_at"])
        pipe_start=datetime.fromisoformat(pipeline["started_at"])
        pipe_finish=datetime.fromisoformat(pipeline["finished_at"])
        identities=conflict.get("issue_numbers") or []
        try:
            fresh = all(pipe_start <= datetime.fromisoformat(row["observed_at"]) <= cycle_finish
                        for row in (intake,supervisor))
        except (ValueError,KeyError,TypeError):
            fresh=False
        held=(conflict.get("status")=="quarantined" and conflict.get("new_work_authorized") is False
              and {1459,1500}.issubset(set(identities))
              and any(row.get("id")=="TODO-OPS-013" and row.get("lane")=="todo_identity"
                      and row.get("category")=="human_authority" for row in supervisor.get("items",[])))
        need(timer_at <= cycle_start <= pipe_start <= pipe_finish <= cycle_finish
             and (cycle_start-timer_at).total_seconds()<=120 and fresh and held,
             "TODO_CONFLICT_FRESH_QUARANTINE_NOT_VERIFIED")
        current={"scope_sha256":sha,"started_at":controller["started_at"],
                 "finished_at":controller["finished_at"],"timer_at":timer_at.isoformat(),
                 "quarantined_issue_numbers":identities,"new_work_authorized":False,
                 "evidence":evidence}
        first_path=self.directory/"scheduled-cycle-1.json"
        with self.n["locks"]():
            need(snapshot(PAUSE) is None and not os.path.lexists(self.directory/"activation-rollback.json"),
                 "TODO_CONFLICT_ACCEPTANCE_NOT_ACTIVE")
            if not first_path.exists():
                self.n["write"](first_path,canon(current),0o400)
                print("TODO_CONFLICT_FIRST_SCHEDULED_CYCLE_VERIFIED")
                return False
            first=json.loads(self.n["read"](first_path,0,0o400))
            need(first.get("scope_sha256")==sha and first.get("new_work_authorized") is False,
                 "TODO_CONFLICT_FIRST_CYCLE_CUSTODY")
            if first["started_at"]==current["started_at"]:
                print("TODO_CONFLICT_SECOND_DISTINCT_CYCLE_PENDING")
                return False
            need(datetime.fromisoformat(first["finished_at"]) < cycle_start
                 and datetime.fromisoformat(first["timer_at"]) < timer_at,
                 "TODO_CONFLICT_CYCLE_ORDER")
            # A later healthy state cannot hide a completed failed stage
            # between the first and second acceptance cycles.
            since=datetime.fromisoformat(first["finished_at"]).strftime("%Y-%m-%d %H:%M:%S UTC")
            until=cycle_finish.strftime("%Y-%m-%d %H:%M:%S UTC")
            log=self.command(["/usr/bin/journalctl","-u",SERVICES[0],"--since",since,
                              "--until",until,"--no-pager","--grep",
                              "^ENGINEERING_STAGE_END name=","-o","cat"],75).decode()
            need(not re.search(r"ENGINEERING_STAGE_END name=\S+ status=(?:failed|skipped_dependency)",log)
                 and "ENGINEERING_STAGE_END name=todo_intake status=succeeded" in log,
                 "TODO_CONFLICT_INTERVENING_FAILURE_OR_JOURNAL_MISSING")
            second_path=self.directory/"scheduled-cycle-2.json"
            if not os.path.lexists(second_path):
                self.n["write"](second_path,canon(current),0o400)
            else:
                second=json.loads(self.n["read"](second_path,0,0o400))
                need(second==current,"TODO_CONFLICT_SECOND_CYCLE_CHANGED")
        evidence={**evidence,"two_distinct_scheduled_cycles_verified":True,
                  "todo_identity_quarantined":True,"quarantined_issue_numbers":identities,
                  "first_cycle_sha256":digest(canon(first)),
                  "second_cycle_sha256":digest(canon(current))}
        return super().record_scheduled_acceptance(sha,evidence,controller,pipeline,timer_at)

    def restore_failed_activation_pause(self):
        sha=self.load_record()
        need(not os.path.lexists(self.directory/"scheduled-acceptance.json")
             and not os.path.lexists(self.directory/"rollback.json"),"PIPELINE_ACCEPTANCE_TERMINAL")
        attempt=json.loads(self.n["read"](self.directory/"activation-attempt.json",0,0o400))
        need(attempt.get("scope_sha256")==sha and attempt.get("rollback_authorized") is True,
             "PIPELINE_ACTIVATION_ROLLBACK_NOT_APPROVED")
        with self.n["locks"]():
            props=self.properties(SERVICES[0],False)
            c=json.loads(self.p["read"](MANAGER/"production-control-state.json",0,0o600))
            failure=(props.get("ActiveState")=="failed" or c["circuit_breaker"]["state"]=="open")
            if os.path.lexists(self.directory/"activation.json"):
                a=json.loads(self.n["read"](self.directory/"activation.json",0,0o400))
                j=json.loads(self.p["read"](PAUSE.parent/"engineering-pipeline-state.json",1000,0o600))
                failure = failure or bool(j.get("finished_at") and
                    datetime.fromisoformat(j["finished_at"])>=datetime.fromisoformat(a["at"])
                    and (j.get("failed_work_stages") or j.get("failed_control_stages")))
            else: failure=True
            need(failure,"PIPELINE_FAILED_ACCEPTANCE_NOT_VERIFIED")
            self.pause()
            if props.get("ActiveState")=="failed" and props.get("MainPID")=="0":
                self.systemctl(["reset-failed",SERVICES[0]])
            if not os.path.lexists(self.directory/"activation-rollback.json"):
                self.n["write"](self.directory/"activation-rollback.json",canon({
                    "status":"engineering_paused_after_failed_acceptance",
                    "scope_sha256":sha,"at":stamp(),"production_authority":False}),0o400)
        self.native_revalidation()
        need(snapshot(PAUSE)==self.pause_image,"PIPELINE_FAILED_ACCEPTANCE_PAUSE_NOT_RESTORED")
        print("ENGINEERING_PIPELINE_FAILED_ACCEPTANCE_PAUSE_VERIFIED")


# A reviewed terminal final-phase rollback may retain its independently
# accepted manager. This records a NEW authenticated final-only transaction;
# the old approval, acceptance, and terminal journal are never rewritten.
FINAL_RETIREMENT_PREPARATION = "db14810b945a39546ef27d48dbe439b5e0ec4e80"
FINAL_RETIREMENT_HISTORY = {
    "approval.json":"6fdedf7e4f87ca70da020e3bb58b0fe3be116a39e2061d24d6ecc6157142ad2e",
    "receipt-image.json":"1b534cac397aa26bab21258acedc25453546fd46cbfd912809701cb0ed85aea7",
    "scheduled-acceptance.json":"e4303bc4a63321426b8f4351c873a0092ad6522025cd8120bbce82d5cbd4f228",
    "retirement-intent.json":"c763b28fab4d857c801279a9fa31540ae1f87959be469d885289eb419c74f365",
    "retirement-policy-intent.json":"8170be2a19c0dd8611aa613721b55e456dc7cd6b8c9da464c24982bd387bcf63",
    "retirement-rollback.json":"75bfb80d240a02efebc53065029fcb777aabae82b9957c0e5adb9d93c4a3f8e1",
}
FINAL_RETIREMENT_DELTA = frozenset({
    "tools/pmv4_e_engineering_manager_install.py",
    "tools/production_freeze_retirement.py",
    "tools/scoped_backport_coordinated_host.py",
    "tools/tests/test_production_freeze_retirement.py",
    "tools/tests/test_scoped_backport_coordinated_host.py",
    "tests/test_pmv4_e_engineering_pipeline_successor.py",
    "docs/operations/Production-Freeze-Retirement-Source-Review-20261127.md",
})
FINAL_RETIREMENT_RECORDS = frozenset(FINAL_RETIREMENT_HISTORY) | {
    "activation-attempt.json","activation.json","result.json",
    "scheduled-cycle-1.json","scheduled-cycle-2.json",
}


def verify_final_retry_delta(git, candidate):
    need(candidate != FINAL_RETIREMENT_PREPARATION,"FINAL_RETRY_REQUIRES_NEW_CANDIDATE")
    git("merge-base","--is-ancestor",FINAL_RETIREMENT_PREPARATION,candidate)
    changed = set(git("diff","--no-renames","--name-only",
                      FINAL_RETIREMENT_PREPARATION,candidate).decode().splitlines())
    need(changed == FINAL_RETIREMENT_DELTA,"FINAL_RETRY_EXACT_SOURCE_DELTA")


class FinalRetirementRetry(PipelineSuccessor):
    """A fresh exact decision for only the previously rolled-back final phase."""

    def __init__(self,candidate,n,p,code):
        super().__init__(candidate,n,p,code,predecessor=NORMAL_MANAGER_BASELINE)
        self.retirement_requested=True
        git=lambda *args:p["git"](REPO,*args)
        verify_final_retry_delta(git,candidate)
        history=STATE/FINAL_RETIREMENT_PREPARATION
        n["directory"](history,0o700)
        raw=n["read"](history/"approval.json",0,0o400,8_000_000)
        need(digest(raw)==FINAL_RETIREMENT_HISTORY["approval.json"],
             "FINAL_RETRY_HISTORICAL_APPROVAL_CHANGED")
        original=json.loads(raw)
        old_code={k:git("show",FINAL_RETIREMENT_PREPARATION+":"+k) for k in code}
        need(original["scope"]["source_hashes"]=={k:digest(v) for k,v in old_code.items()},
             "FINAL_RETRY_HISTORICAL_SOURCE_CHANGED")
        self.retained=PipelineSuccessor(FINAL_RETIREMENT_PREPARATION,n,p,old_code,
                                       predecessor=NORMAL_MANAGER_BASELINE)
        self.retained.retirement_requested=True
        self.verify_retained_preparation_records()

    def verify_retained_preparation_records(self):
        history=STATE/FINAL_RETIREMENT_PREPARATION
        self.n["directory"](STATE,0o700); self.n["directory"](history,0o700)
        need({p.name for p in history.iterdir()}==FINAL_RETIREMENT_RECORDS,
             "FINAL_RETRY_HISTORICAL_RECORD_SET")
        rows={}
        for name,pin in FINAL_RETIREMENT_HISTORY.items():
            raw=self.n["read"](history/name,0,0o400,8_000_000)
            need(digest(raw)==pin,"FINAL_RETRY_HISTORICAL_RECORD_CHANGED:"+name)
            rows[name]=json.loads(raw)
        sha=self.retained.load_record()
        approval=rows["approval.json"]
        acceptance=rows["scheduled-acceptance.json"]
        rollback=rows["retirement-rollback.json"]
        parent=approval["owner_scope_sha256"]
        need(acceptance["scope_sha256"]==sha
             and acceptance["status"]=="scheduled_engineering_acceptance_verified"
             and acceptance["evidence"].get("two_distinct_scheduled_cycles_verified") is True
             and rollback=={"status":"original_freeze_and_mcp_restored","parent_sha256":parent,
                            "accepted_manager_preparation_retained":True}
             and all(rows[k]["parent_sha256"]==parent for k in
                     ("retirement-intent.json","retirement-policy-intent.json")),
             "FINAL_RETRY_TERMINAL_ROLLBACK_UNVERIFIED")
        for i,label in ((1,"first"),(2,"second")):
            raw=self.n["read"](history/("scheduled-cycle-"+str(i)+".json"),0,0o400)
            need(digest(raw)==acceptance["evidence"][label+"_cycle_sha256"],
                 "FINAL_RETRY_SCHEDULED_CYCLE_CHANGED")
        self.pause_image=self.retained.pause_image
        self.historical_rows=rows
        return {"accepted_candidate_sha":FINAL_RETIREMENT_PREPARATION,
                "manager_scope_sha256":sha,"prior_parent_scope_sha256":parent,
                "history_sha256":dict(FINAL_RETIREMENT_HISTORY)}

    def expected_plan(self):
        proof=self.verify_retained_preparation_records()
        helper=self.retirement_helper()
        old=self.retained.plan["normal_retirement"]
        final=json.loads(canon(old))
        final["candidate_sha"]=self.candidate
        files=helper["static_files"](self,globals())
        new_files={str(k):describe(v) for k,v in files.items()}
        changed={k for k in new_files if new_files[k]!=old["new_files"].get(k)}
        target="/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_host.py"
        need(set(new_files)==set(old["new_files"]) and changed=={target}
             and new_files[target]["mode"]==old["new_files"][target]["mode"],
             "FINAL_RETRY_INSTALL_DELTA")
        final["new_files"]=new_files
        return {"schema_version":"1.0","action":helper["ACTION"],
                "policy":{"candidate_sha":self.candidate,"rollback_sha":LKG},
                "installation_targets":[str(PAUSE)],
                "normal_retirement":final,"retained_preparation":proof,
                "protected_health":self.retained.plan["protected_health"],
                "source_hashes":{k:digest(v) for k,v in self.code.items()}}

    def verify_successor_topology_and_source(self,*,resumed=False):
        need(resumed,"FINAL_RETRY_REQUIRES_ACCEPTED_RESUMED_MANAGER")
        self.verify_retained_preparation_records()
        self.retained.verify_successor_topology_and_source(resumed=True)
        helper=self.retirement_helper()
        old_intent=self.historical_rows["retirement-intent.json"]
        paths=set(helper["static_files"](self,globals()))|set(helper["DYNAMIC"])|{helper["FREEZE"],helper["BACKUP"]}
        before=decode(old_intent["before"],paths)
        need(all(snapshot(path)==value for path,value in before.items()),
             "FINAL_RETRY_ORIGINAL_FILE_RESTORATION_CHANGED")
        need(all(not os.path.lexists(path) for path in self.retained.plan["normal_retirement"]["create_directories"]),
             "FINAL_RETRY_ROLLBACK_DIRECTORY_REMAINS")

    def inspect_final_retry(self):
        need(not os.path.lexists(self.directory),"FINAL_RETRY_NEW_JOURNAL_ALREADY_PRESENT")
        plan=self.expected_plan()
        self.verify_successor_topology_and_source(resumed=True)
        actual=self.retirement_helper()["prepare"](self,plan,globals())
        need(actual==plan["normal_retirement"],"FINAL_RETRY_LIVE_SCOPE_CHANGED")
        return plan

    def load_record(self,*,allow_unpublished=False):
        need(not allow_unpublished,"FINAL_RETRY_UNPUBLISHED_RECORD_DENIED")
        expected=self.expected_plan()
        self.n["directory"](self.directory,0o700)
        raw=self.n["read"](self.directory/"approval.json",0,0o400,8_000_000)
        row=json.loads(raw)
        need(set(row)=={"scope","scope_sha256","owner_oid","approved_at",
                       "owner_scope_sha256","owner_action"}
             and row["scope"]==expected
             and row["scope_sha256"]==digest(canon(expected))
             and row["owner_scope_sha256"]==digest(canon(self.owner_scope(expected)))
             and row["owner_action"]==self.retirement_helper()["ACTION"]
             and row["owner_oid"]==self.historical_rows["approval.json"]["owner_oid"],
             "FINAL_RETRY_NEW_APPROVAL_REQUIRED")
        self.plan=expected
        return row["scope_sha256"]

    def apply_final_retry(self,plan,sha):
        exact=self.owner_scope(plan)
        need(sha==digest(canon(exact)),"FINAL_RETRY_EXACT_SCOPE_REQUIRED")
        actor=self.n["owner"](exact)
        self.wait_for_fresh_pipeline_readback()
        with self.n["locks"]():
            need(source_review(self.candidate,self.p,baseline=self.predecessor,
                               source_files=self.source_files,supporting_files=self.supporting_files)==self.code,
                 "FINAL_RETRY_SOURCE_CHANGED")
            need(self.inspect_final_retry()==plan,"FINAL_RETRY_APPROVED_SCOPE_CHANGED")
            need(actor==self.historical_rows["approval.json"]["owner_oid"],"FINAL_RETRY_OWNER_CHANGED")
            self.directory.mkdir(mode=0o700); self.n["sync_dir"](STATE)
            self.n["write"](self.directory/"approval.json",canon({
                "scope":plan,"scope_sha256":digest(canon(plan)),"owner_oid":actor,
                "approved_at":stamp(),"owner_scope_sha256":sha,"owner_action":exact["action"],
            }),0o400)
        self.wait_for_fresh_pipeline_readback()
        return self.retirement_helper()["activate"](self,globals())


def retirement_preflight_service_allowed(name, state):
    # The independent watchdog may be running at review time. Its next
    # invocation is stopped by the timer transaction, and the current one
    # is allowed to exit naturally before any signed bytes are replaced.
    if not isinstance(state, dict) or state.get("UnitFileState") != "static":
        return False
    if state.get("ActiveState") == "inactive":
        return state.get("MainPID", "0") in ("0", "")
    return (name == SERVICES[1]
            and state.get("ActiveState") in ("active", "activating", "deactivating"))


def retirement_policy_delta(policy):
    """Remove only the two engineering unit declarations, preserve watchdog."""
    need(isinstance(policy, dict) and policy.get("schema_version") == "1.0",
         "RETIREMENT_POLICY_SCHEMA")
    keys = (("required_system_units", TIMERS[0], TIMERS[1]),
            ("allowed_system_units", SERVICES[0], SERVICES[1]))
    out = json.loads(canon(policy))
    for key, obsolete, retained in keys:
        entries = out.get(key)
        need(isinstance(entries, list) and len(entries) == len(set(entries))
             and obsolete in entries and retained in entries,
             "RETIREMENT_UNIT_POLICY_DRIFT:" + key)
        out[key] = [unit for unit in entries if unit != obsolete]
    for key in ("required_user_units", "allowed_user_units"):
        need(not any(x in out.get(key, ()) for x in UNITS),
             "RETIREMENT_USER_UNIT_REINSTALLED")
    return out


class EngineeringRetirement(NativeAdapter):
    """The existing native Root transaction, bounded to engineering *removal*.

    This is deliberately not a new daemon, generic privileged CLI or approval
    path. The pinned owner verifier, native locks and CI review are reused.
    """

    def __init__(self, candidate, n, p, code):
        super().__init__(candidate, n, p, code)
        self.coordinated_policy = None
        self.previous = None
        self.scope_sha = None
        self.retirement_receipt_bytes = None
        self.approval_bytes = None
        self.retirement_directory = STATE / ("retire-" + candidate)

    def coordinated_release_proof(self):
        # The production release host is independently pinned by its own Root
        # policy. Verify the actual installed entrypoint, not a source copy.
        script = (
            "import json,sys;"
            "sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
            "from tools import scoped_backport_coordinated_host as h;"
            "p=h.verify_installed_policy();"
            "print(json.dumps({'source_sha':p['source_sha'],"
            "'schema_version':p['schema_version']}))"
        )
        return json.loads(self.command(
            ["/usr/bin/python3","-I","-B","-c",script],130))

    def verified_retired_pause_escrow(self):
        # A separately accepted Owner retirement removed this active pause.
        # Use its already reviewed, hash-pinned escrow and signed Root lineage,
        # not an inferred absence or a recreated historical control.
        raw = self.code["config/operations/engineering-postpause-review-v1.json"]
        profile = json.loads(raw)
        escrow = Path(profile["escrow_original_path"])
        receipt_path = Path(profile["escrow_record_path"])
        need(profile.get("schema_version") == "1.0"
             and profile.get("mode") == "retired_owner_pause_review_only"
             and profile.get("require_active_pause_absent") is True
             and profile.get("active_pause_path") == str(PAUSE)
             and not os.path.lexists(PAUSE)
             and escrow.parent == PAUSE.parent / "owner-pause-retired"
             and receipt_path == escrow.with_suffix(".retirement-receipt.json")
             and escrow.name == profile.get("original_pause_sha256", "") + ".json"
             and profile.get("production_authority") is False
             and profile.get("provider_writes") is False,
             "RETIRED_MANAGER_PAUSE_ESCROW_PROFILE_OR_LIVE_STATE")
        original = self.p["read"](escrow, 1000, 0o600)
        record = self.p["read"](receipt_path, 1000, 0o600)
        retirement_raw = self.p["read"](RETIRE_RECEIPT, 0, 0o444)
        need(digest(original) == profile["original_pause_sha256"]
             and digest(record) == profile["pause_retirement_record_sha256"]
             and digest(retirement_raw) == profile["accepted_retirement_sha256"],
             "RETIRED_MANAGER_PAUSE_ESCROW_HASH_OR_ROOT_RETIREMENT")
        pause = json.loads(original)
        receipt = json.loads(record)
        retirement = json.loads(retirement_raw)
        need(retirement.get("state") == "accepted"
             and pause.get("schema_version") == "1.0"
             and pause.get("status") == "paused_by_owner"
             and pause.get("scope", {}).get("action")
                == "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE"
             and pause.get("scope", {}).get("owner_identity")
                == "verified_licensed_jason_owner"
             and receipt.get("action")
                == "RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION"
             and receipt.get("original_sha256") == digest(original)
             and receipt.get("pause_scope_sha256") == pause.get("scope_sha256")
             and receipt.get("original_pause_path") == str(PAUSE)
             and receipt.get("preserved_original_path") == str(escrow)
             and receipt.get("accepted_root_engineering_retirement_sha256")
                == digest(retirement_raw)
             and receipt.get("root_release_status") == "verified_component_release"
             and receipt.get("completion_release_id") == profile["verified_release_id"]
             and receipt.get("root_retirement_altered") is False
             and receipt.get("engineering_services_activated") is False
             and receipt.get("production_release_performed") is False,
             "RETIRED_MANAGER_PAUSE_ESCROW_RECEIPT_INVALID")
        return True

    def retirement_control_bytes(self, *, signed_retired_watchdog_only=False):
        # Historical freeze files are no longer mandatory after the signed
        # normal-release retirement. Missing is an exact state, not an approval.
        # The live coordinated release controller independently verifies the
        # root-retired deployment policy and its unchanged signed source.
        values={}
        for path,(uid,mode,_) in self.p["CONTROLS"].items():
            if not os.path.lexists(path):
                if path == PAUSE and signed_retired_watchdog_only:
                    self.verified_retired_pause_escrow()
                else:
                    need(path.name == "production-deployment-freeze",
                         "RETIREMENT_REQUIRED_CONTROL_MISSING:"+path.name)
                values[str(path)] = "absent"
                continue
            need(not path.is_symlink(),
                 "RETIREMENT_CONTROL_ALIAS:"+path.name)
            values[str(path)]=digest(self.p["read"](path,uid,mode))
        return values

    def retirement_protected_health(self, *, signed_retired_watchdog_only=False):
        """Recheck the *installed* coordinated component-native LKG.

        The earlier Stage C helper is bound to obsolete identical runtime/MCP
        revisions and its immutable pause bytes are no longer current. It is
        not an admissible proof for a component-scoped production deployment.
        Reuse the signed, already-installed native coordinated health reader.
        """
        self.coordinated_release_proof()
        # Do not reinterpret the historical LKG in ordinary release checks.
        # Only the already independently accepted, Root-signed engineering
        # retirement can authenticate the exact single-timer reduction.
        if signed_retired_watchdog_only:
            signed = self.manager_proof()
            need(signed.get("engineering_retired") is True
                 and signed.get("system_timers") == [TIMERS[1]]
                 and signed.get("operational_ready") is True,
                 "RETIRED_HOST_FINGERPRINT_SIGNED_MANAGER_REQUIRED")
        retired_schedule_proof = (
            "old=l['scheduled_control_units'];"
            "new=v['scheduled_control_units'];"
            "retired='jason-pmv4-engineering.timer';"
            "assert isinstance(old,dict) and isinstance(new,dict);"
            "assert retired in old and retired not in new;"
            "assert len(old)==len(new)+1;"
            "assert {k:value for k,value in old.items() if k!=retired}==new;"
            "projected=dict(l);projected['scheduled_control_units']=new;"
            "t.verify_immutable_lkg_fingerprint(projected,v);"
            if signed_retired_watchdog_only
            else "t.verify_immutable_lkg_fingerprint(l,v);"
        )
        code=(
            "import importlib.util,json;from pathlib import Path;"
            "p=Path('/usr/local/lib/jason/scoped-backport/tools/release_control_transition_worker.py');"
            "m=p.lstat();assert m.st_uid==m.st_gid==0 and not m.st_mode&0o022;"
            "s=importlib.util.spec_from_file_location('jason_signed_root_transition',p);"
            "t=importlib.util.module_from_spec(s);s.loader.exec_module(t);"
            "c=t.protected_read(Path('/var/lib/jason/openclaw/release-manager/production-control-state.json'));"
            "l=c['last_known_good']['manifest'];"
            "assert l['revision']=='" + LKG + "';"
            "b=c['circuit_breaker'];"
            "assert b['state']=='closed' and b['revalidated_revision']==l['revision'];"
            "v=t.verify_health(l['revision']);"
            + retired_schedule_proof +
            "print(json.dumps({'revision':v['revision'],"
            "'coordinated_readback_sha256':v['coordinated_readback_sha256']}))"
        )
        result=json.loads(self.command(
            ["/usr/bin/python3","-I","-B","-c",code],140))
        need(result.get("revision")==LKG
             and re.fullmatch(r"[0-9a-f]{64}",str(result.get("coordinated_readback_sha256",""))) is not None,
             "RETIREMENT_NATIVE_COORDINATED_HEALTH_DENIED")
        controls=self.retirement_control_bytes(
            signed_retired_watchdog_only=signed_retired_watchdog_only)
        pause=snapshot(PAUSE)
        need((pause is not None and
              controls.get(str(PAUSE)) == digest(pause[0]))
             or (signed_retired_watchdog_only and pause is None and
                 controls.get(str(PAUSE)) == "absent"),
             "RETIREMENT_PAUSE_CONTROL_UNPINNED")
        native=Path('/opt/jason/current/tools/production_drift_guard.py')
        need(digest(self.p["read"](native,0))==self.p["PINNED"][str(native)],
             "RETIREMENT_NATIVE_DRIFT_READER_CHANGED")
        drift=json.loads(self.command(
            ["/usr/bin/python3",str(native),"--config",str(POLICY)],75))
        need(drift.get("schema_version")=="1.0" and drift.get("status")=="pass"
             and drift.get("problems")==[], "RETIREMENT_NATIVE_DRIFT_DENIED")
        peers={}
        for name in self.p["PEERS"]:
            rows=json.loads(self.command(
                ["/usr/bin/docker","inspect","--type","container",name],25))
            need(len(rows)==1 and rows[0].get("Name")=="/"+name
                 and rows[0]["State"].get("Running") is True
                 and (rows[0]["State"].get("Health") or {}).get("Status")
                    in (None,"healthy"),
                 "RETIREMENT_PROTECTED_PEER_UNHEALTHY:"+name)
            peer=rows[0]
            peers[name]={"id":peer["Id"],"image":peer["Image"],
                         "started_at":peer["State"]["StartedAt"]}
        return {"controls":controls,"protected_peers":peers,
                "root_native_coordinated_health":result}

    def required_owner_oid(self):
        policy=json.loads(self.code[OWNER_PROFILE_SOURCE])
        need(isinstance(policy,dict)
             and policy.get("schema_version")=="1.0"
             and policy.get("enabled") is True
             and policy.get("policy_id")=="aot-jason-owner-exact-entra-v1"
             and policy.get("microsoft_admin_jason_owner_authority") is False
             and policy.get("approval_per_exact_action") is True
             and re.fullmatch(r"[0-9a-f-]{36}",
                              str(policy.get("jason_owner_object_id",""))) is not None
             and re.fullmatch(r"[0-9a-f-]{36}",
                              str(policy.get("microsoft_admin_object_id",""))) is not None
             and policy["jason_owner_object_id"]!=policy["microsoft_admin_object_id"],
             "RETIREMENT_CANONICAL_LICENSED_OWNER_REQUIRED")
        return policy["jason_owner_object_id"]

    def inspect_retirement(self):
        need(not os.path.lexists(RETIRE_RECEIPT)
             and not os.path.lexists(self.retirement_directory)
             and not os.path.lexists(self.release.parent),
             "RETIREMENT_ALREADY_ACCEPTED_OR_ATTEMPTED")
        previous_bytes = self.p["read"](RECEIPT, 0, 0o444)
        previous = self.g["validate_receipt"](json.loads(previous_bytes))
        need(previous["candidate_sha"] != self.candidate,
             "RETIREMENT_PREDECESSOR_SAME_CANDIDATE")
        need(digest(self.p["read"](ROOT / "manager_guard.py", 0, 0o444))
             == previous["guard_sha256"], "RETIREMENT_PREDECESSOR_GUARD_DRIFT")
        signed_readback = json.loads(self.command([
            *self.p["USER"], "/usr/bin/python3", "-I", "-B",
            str(ROOT / "manager_guard.py"), "--status"], 150))
        need(signed_readback.get("status") == "verified_system_manager"
             and signed_readback.get("candidate_sha") == previous["candidate_sha"]
             and signed_readback.get("system_timers") == list(TIMERS)
             and signed_readback.get("operational_ready") is True,
             "RETIREMENT_PREDECESSOR_NOT_ACCEPTED")
        for name in UNITS:
            need(self.properties(name, True).get("LoadState") == "not-found",
                 "RETIREMENT_OLD_USER_UNIT_REAPPEARED")
            state = self.properties(name, False)
            need(state.get("LoadState") == "loaded" and
                 state.get("FragmentPath") == str(SYSTEM_UNITS / name)
                 and not state.get("DropInPaths"),
                 "RETIREMENT_SYSTEM_UNIT_CHANGED:" + name)
            if name in TIMERS:
                need(state.get("ActiveState") == "active"
                     and state.get("UnitFileState") == "enabled",
                     "RETIREMENT_SYSTEM_TIMER_NOT_ACTIVE:" + name)
            else:
                need(retirement_preflight_service_allowed(name, state),
                     "RETIREMENT_SYSTEM_SERVICE_BUSY:" + name)
        pause_image = snapshot(PAUSE)
        need(pause_image is not None and pause_image[1:] == (1000, 1000, 0o600),
             "RETIREMENT_OWNER_PAUSE_CUSTODY")
        pause = json.loads(pause_image[0])
        need(pause.get("status") == "paused_by_owner"
             and pause.get("scope", {}).get("action") ==
                 "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE",
             "RETIREMENT_OWNER_PAUSE_INEXACT")
        before = {}
        targets = {SYSTEM_UNITS / name for name in RETIRED_UNITS}
        targets |= {ROOT / "manager_guard.py", LIB / CLIENT,
                    LIB / "release_manager_host_runner.py", POLICY,
                    COORDINATED_POLICY, COORDINATED_HOST}
        targets |= {self.release / name for name in previous["artifact_sha256"]}
        for name in UNITS:
            state = snapshot(SYSTEM_UNITS / name)
            need(state is not None and state[1:] == (0, 0, 0o644)
                 and digest(state[0]) == previous["unit_sha256"][name],
                 "RETIREMENT_ORIGINAL_UNIT_IMAGE_DRIFT:" + name)
        for target in targets:
            before[target] = snapshot(target)
        for target in (ROOT / "manager_guard.py", LIB / CLIENT,
                       LIB / "release_manager_host_runner.py", POLICY,
                       COORDINATED_POLICY, COORDINATED_HOST):
            need(before[target] is not None, "RETIREMENT_TARGET_MISSING:" + target.name)
        for name in RETIRED_UNITS:
            need(before[SYSTEM_UNITS / name] is not None,
                 "RETIREMENT_TARGET_UNIT_MISSING:" + name)
        for name in previous["artifact_sha256"]:
            target = self.release / name
            need(before[target] is None, "RETIREMENT_ARTIFACT_DESTINATION_OCCUPIED")
        need(before[LIB / CLIENT][1:] == (1000, 1000, 0o600)
             and before[LIB / "release_manager_host_runner.py"][1:] == (1000, 1000, 0o755)
             and before[POLICY][1:] == (0, 0, 0o600)
             and before[COORDINATED_POLICY][1:] == (0, 0, 0o600)
             and before[COORDINATED_HOST][1:] == (0, 0, 0o444),
             "RETIREMENT_SOURCE_CUSTODY")
        for name in previous["artifact_sha256"]:
            live = snapshot(LIB / name)
            saved = snapshot(ROOT / "releases" / previous["candidate_sha"] / "tools" / name)
            need(live is not None and saved is not None
                 and live[1] == live[2] == 1000
                 and saved[1:] == (0, 0, 0o444)
                 and digest(live[0]) == previous["artifact_sha256"][name]
                 and digest(saved[0]) == previous["artifact_sha256"][name],
                 "RETIREMENT_PREDECESSOR_ARTIFACT_DRIFT:" + name)
        protected = self.retirement_protected_health()
        installed_coordinated = self.coordinated_release_proof()
        current_policy = json.loads(before[POLICY][0])
        next_policy = retirement_policy_delta(current_policy)
        coordinated = json.loads(before[COORDINATED_POLICY][0])
        need(coordinated.get("schema_version") == "3.0"
             and installed_coordinated ==
                 {"schema_version":"3.0","source_sha":coordinated.get("source_sha")}
             and coordinated.get("per_release_review_required") is True
             and coordinated.get("file_sha256", {}).get("host")
                 == digest(before[COORDINATED_HOST][0])
             and coordinated["file_sha256"].get("desired_state")
                 == digest(before[POLICY][0]), "RETIREMENT_COORDINATED_POLICY_DRIFT")
        after = dict(before)
        for name in RETIRED_UNITS:
            after[SYSTEM_UNITS / name] = None
        after[ROOT / "manager_guard.py"] = image(
            self.code["tools/pmv4_e_engineering_manager_guard.py"], 0, 0o444)
        after[LIB / CLIENT] = image(
            self.code["tools/pmv4_e_engineering_manager_client.py"], 1000, 0o600)
        after[LIB / "release_manager_host_runner.py"] = image(
            self.code["tools/release_manager_host_runner.py"], 1000, 0o755)
        after[COORDINATED_HOST] = image(
            self.code["tools/scoped_backport_coordinated_host.py"], 0, 0o444)
        after[POLICY] = image(
            json.dumps(next_policy, sort_keys=True, indent=2).encode()+b"\n", 0, 0o600)
        coordinated["file_sha256"]["host"] = digest(after[COORDINATED_HOST][0])
        coordinated["file_sha256"]["desired_state"] = digest(after[POLICY][0])
        after[COORDINATED_POLICY] = image(
            json.dumps(coordinated, sort_keys=True, indent=2).encode()+b"\n", 0, 0o600)
        final_artifacts = {}
        for name, pin in previous["artifact_sha256"].items():
            if name == CLIENT:
                data = after[LIB / CLIENT][0]
            elif name == "release_manager_host_runner.py":
                data = after[LIB / name][0]
            else:
                data = snapshot(LIB / name)[0]
            final_artifacts[name] = digest(data)
            after[self.release / name] = image(data, 0, 0o444)
            if name not in (CLIENT, "release_manager_host_runner.py"):
                need(final_artifacts[name] == pin,
                     "RETIREMENT_UNRELATED_WORKER_CHANGED")
        self.g["validate_retirement_receipt"]({
            "schema_version":"1.0", "action":RETIRE_ACTION, "state":"accepted",
            "candidate_sha":self.candidate,
            "predecessor_candidate_sha":previous["candidate_sha"],
            "predecessor_receipt_sha256":digest(previous_bytes),
            "scope_sha256":"1"*64, "approval_sha256":"2"*64,
            "effective_policy_sha256":digest(after[POLICY][0]),
            "guard_sha256":digest(after[ROOT/"manager_guard.py"][0]),
            "unit_sha256":{name:previous["unit_sha256"][name] for name in WATCHDOG_UNITS},
            "artifact_sha256":final_artifacts, "accepted_at":stamp()},
            previous, previous_bytes)
        plan = {
            "schema_version":"1.0", "action":RETIRE_ACTION,
            "policy":{"candidate_sha":self.candidate,"rollback_sha":LKG},
            "predecessor_candidate_sha":previous["candidate_sha"],
            "predecessor_receipt_sha256":digest(previous_bytes),
            "preserve_watchdog":list(WATCHDOG_UNITS),
            "retire_only":list(RETIRED_UNITS),
            "pause_sha256":digest(pause_image[0]),
            "protected_services_not_restarted":list(self.p["PEERS"]),
            "production_authority":False,"provider_writes":False,
            "freeze_or_hold_change":False,"owner_identity_required":True,
            "required_owner_oid":self.required_owner_oid(),
            "owner_policy_sha256":digest(self.code[OWNER_PROFILE_SOURCE]),
            "rollback_authorized":True,
            "installation_targets":sorted(str(t) for t in set(after) | {RETIRE_RECEIPT}),
            "before":{str(k):describe(v) for k,v in before.items()},
            "after":{str(k):describe(v) for k,v in after.items()},
            "source_hashes":{k:digest(v) for k,v in self.code.items()},
            "protected_health": protected,
            "coordinated_source_sha":coordinated["source_sha"],
            "coordinated_policy_sha256":digest(after[COORDINATED_POLICY][0]),
            "effective_policy_sha256":digest(after[POLICY][0]),
            "guard_sha256":digest(after[ROOT/"manager_guard.py"][0]),
            "rollback":"restore exact before-images, original system engineering timer, and signed guard; keep owner pause and watchdog continuous",
        }
        self.before, self.after, self.previous, self.plan = before, after, previous, plan
        return plan

    def retirement_receipt(self, approval_bytes, approved_at):
        need(self.previous is not None and self.plan is not None
             and self.scope_sha == digest(canon(self.plan)), "RETIREMENT_PLAN_UNVERIFIED")
        prior_bytes = self.p["read"](RECEIPT, 0, 0o444)
        row = {
            "schema_version":"1.0", "action":RETIRE_ACTION, "state":"accepted",
            "candidate_sha":self.candidate,
            "predecessor_candidate_sha":self.previous["candidate_sha"],
            "predecessor_receipt_sha256":digest(prior_bytes),
            "scope_sha256":self.scope_sha,
            "approval_sha256":digest(approval_bytes),
            "effective_policy_sha256":self.plan["effective_policy_sha256"],
            "guard_sha256":self.plan["guard_sha256"],
            "unit_sha256":{name:self.previous["unit_sha256"][name]
                           for name in WATCHDOG_UNITS},
            "artifact_sha256":{name:digest(self.after[self.release / name][0])
                                for name in self.previous["artifact_sha256"]},
            "accepted_at":approved_at,
        }
        self.g["validate_retirement_receipt"](row,self.previous,prior_bytes)
        return canon(row)

    def rollback_retirement(self):
        # Retain immutable approval/history after rollback; avoid hiding failure.
        self.systemctl(["stop", TIMERS[1]])
        self.systemctl(["disable", "--now", TIMERS[0]])
        receipt_image = snapshot(RETIRE_RECEIPT)
        if receipt_image is not None:
            need(receipt_image[0] == self.retirement_receipt_bytes,
                 "RETIREMENT_ROLLBACK_FOREIGN_RECEIPT")
            replace_exact(RETIRE_RECEIPT, receipt_image, None, self.p["rename_noreplace"])
        for path, old in reversed(list(self.before.items())):
            actual = snapshot(path)
            need(actual in (old, self.after[path]),
                 "RETIREMENT_ROLLBACK_FOREIGN_FILE:" + path.name)
            if actual != old:
                replace_exact(path, actual, old, self.p["rename_noreplace"])
        self.systemctl(["daemon-reload"])
        self.systemctl(["enable", "--now", TIMERS[0]])
        self.systemctl(["start", TIMERS[1]])
        need(all(snapshot(p) == v for p,v in self.before.items()),
             "RETIREMENT_ROLLBACK_IMAGE_UNVERIFIED")

    def execute_retirement(self, exact_scope_sha):
        plan = self.inspect_retirement()
        self.scope_sha = digest(canon(plan))
        need(exact_scope_sha == self.scope_sha,
             "RETIREMENT_EXACT_SCOPE_REQUIRED")
        actor = self.n["owner"](plan)
        need(isinstance(actor,str) and actor.lower()==plan["required_owner_oid"]
             and actor.lower()!=json.loads(self.code[OWNER_PROFILE_SOURCE])[
                 "microsoft_admin_object_id"],
             "RETIREMENT_LICENSED_OWNER_IDENTITY_MISMATCH")
        with self.n["locks"]():
            need(source_review(self.candidate, self.p,
                    source_files=RETIRE_SOURCE_FILES,
                    operation_profile="engineering-retirement-v1")==self.code,
                 "RETIREMENT_SOURCE_CHANGED_AFTER_APPROVAL")
            need(self.inspect_retirement() == plan,
                 "RETIREMENT_REVIEWED_SCOPE_CHANGED_AFTER_APPROVAL")
            self.scope_sha = digest(canon(plan))
            need(not os.path.lexists(RETIRE_RECEIPT),
                 "RETIREMENT_ALREADY_APPLIED")
            self.n["directory"](STATE, 0o700)
            self.retirement_directory.mkdir(mode=0o700)
            self.n["sync_dir"](STATE)
            approved_at = stamp()
            approval={
                "schema_version":"1.0","action":RETIRE_ACTION,
                "scope":plan,"scope_sha256":self.scope_sha,
                "owner_oid":actor,"approved_at":approved_at,
                "before_images":encode(self.before),"after_images":encode(self.after),
            }
            self.approval_bytes=canon(approval)
            self.n["write"](self.retirement_directory/"approval.json",self.approval_bytes,0o400)
            self.retirement_receipt_bytes=self.retirement_receipt(self.approval_bytes,approved_at)
            self.n["write"](self.retirement_directory/"retirement-receipt.json",
                            self.retirement_receipt_bytes,0o400)
            mutated=False
            try:
                self.systemctl(["stop", TIMERS[1]])
                mutated=True
                self.systemctl(["disable", "--now", TIMERS[0]])
                # Never terminate a running self-heal execution. Stopping its
                # timer prevents the next invocation; wait for the existing
                # one to exit successfully before switching its signed guard.
                deadline=time.monotonic()+90
                while True:
                    current={n:self.properties(n,False) for n in SERVICES}
                    need(current[SERVICES[0]].get("ActiveState")=="inactive"
                         and current[SERVICES[0]].get("MainPID","0") in ("0",""),
                         "RETIREMENT_ENGINEERING_SERVICE_NOT_QUIESCENT")
                    active=current[SERVICES[1]].get("ActiveState")
                    if (active=="inactive" and
                            current[SERVICES[1]].get("MainPID","0") in ("0","")):
                        break
                    need(retirement_preflight_service_allowed(
                         SERVICES[1],current[SERVICES[1]])
                         and time.monotonic()<deadline,
                         "RETIREMENT_WATCHDOG_DID_NOT_EXIT_NATURALLY")
                    time.sleep(2)
                for folder in (self.release.parent, self.release):
                    folder.mkdir(mode=0o755)
                    self.n["sync_dir"](folder.parent)
                for path, before in self.before.items():
                    if before != self.after[path]:
                        replace_exact(path,before,self.after[path],
                                      self.p["rename_noreplace"])
                self.systemctl(["daemon-reload"])
                replace_exact(RETIRE_RECEIPT,None,
                    image(self.retirement_receipt_bytes,0,0o444),
                    self.p["rename_noreplace"])
                self.systemctl(["start", TIMERS[1]])
                proof = json.loads(self.command([
                    *self.p["USER"], "/usr/bin/python3","-I","-B",
                    str(ROOT/"manager_guard.py"),"--status"],120))
                need(proof.get("status")=="verified_system_manager"
                     and proof.get("candidate_sha")==self.candidate
                     and proof.get("engineering_retired") is True
                     and proof.get("system_timers")==[TIMERS[1]],
                     "RETIREMENT_WATCHDOG_SIGNED_PROOF_FAILED")
                need(self.properties(TIMERS[1],False).get("ActiveState")=="active"
                     and self.properties(TIMERS[0],False).get("LoadState")=="not-found",
                     "RETIREMENT_SCHEDULE_POSTFLIGHT")
                current=json.loads(self.command([
                    "/usr/bin/python3",str(Path("/opt/jason/current/tools/production_drift_guard.py")),
                    "--config",str(POLICY)],75))
                need(current.get("status")=="pass" and current.get("problems")==[],
                     "RETIREMENT_NATIVE_DRIFT_DENIED")
                need(self.retirement_control_bytes()==plan["protected_health"]["controls"],
                     "RETIREMENT_CONTROL_FREEZE_HOLD_CHANGED")
                need(snapshot(PAUSE) is not None
                     and digest(snapshot(PAUSE)[0])==plan["pause_sha256"],
                     "RETIREMENT_OWNER_PAUSE_CHANGED")
                rows=json.loads(self.command(["/usr/bin/docker","inspect","--type",
                                              "container",*self.p["PEERS"]],60))
                peers={r["Name"].lstrip("/"):{"id":r["Id"],"image":r["Image"],
                        "started_at":r["State"]["StartedAt"]} for r in rows}
                need(self.coordinated_release_proof() ==
                     {"schema_version":"3.0",
                      "source_sha":plan["coordinated_source_sha"]},
                     "RETIREMENT_COORDINATED_RELEASE_ADMISSION_DENIED")
                need(peers==plan["protected_health"]["protected_peers"]
                     and all(r["State"].get("Running") is True
                             and (r["State"].get("Health") or {}).get("Status")
                                 in (None,"healthy") for r in rows),
                     "RETIREMENT_PROTECTED_RUNTIME_PEER_CHANGED")
                self.n["write"](self.retirement_directory/"result.json",
                    canon({"status":"retired_engineering_watchdog_verified",
                           "scope_sha256":self.scope_sha,
                           "at":stamp(),"production_authority":False}),0o400)
            except BaseException:
                if mutated:
                    self.rollback_retirement()
                self.n["write"](self.retirement_directory/"failed.json",
                    canon({"status":"retirement_failed_restored",
                           "scope_sha256":self.scope_sha,"at":stamp()}),0o400)
                raise
        return {"status":"retired_engineering_watchdog_verified",
                "candidate_sha":self.candidate,"scope_sha256":self.scope_sha}

    def recover_retirement(self):
        """Recover only a previously authenticated, immutable exact-scope attempt.

        This path never creates new Owner authority or blindly overwrites
        foreign files. The original receipt, after-images and journal must all
        match the intended transaction.
        """
        journal=self.retirement_directory/"approval.json"
        raw=self.p["read"](journal,0,0o400)
        row=json.loads(raw)
        fixed = ({SYSTEM_UNITS / name for name in RETIRED_UNITS}
                 | {ROOT / "manager_guard.py", LIB / CLIENT,
                    LIB / "release_manager_host_runner.py", POLICY,
                    COORDINATED_POLICY, COORDINATED_HOST}
                 | {self.release / name for name in self.g["ARTIFACTS"]})
        need(isinstance(row,dict)
             and set(row)=={"schema_version","action","scope","scope_sha256",
                            "owner_oid","approved_at","before_images","after_images"}
             and row["schema_version"]=="1.0"
             and row["action"]==RETIRE_ACTION
             and re.fullmatch("[0-9a-f-]{36}",str(row.get("owner_oid",""))) is not None,
             "RETIREMENT_RECOVERY_OWNER_RECORD_INVALID")
        plan=row["scope"]
        need(isinstance(plan,dict) and plan.get("action")==RETIRE_ACTION
             and plan.get("policy",{}).get("candidate_sha")==self.candidate
             and plan.get("policy",{}).get("rollback_sha")==LKG
             and plan.get("preserve_watchdog")==list(WATCHDOG_UNITS)
             and plan.get("retire_only")==list(RETIRED_UNITS)
             and plan.get("owner_identity_required") is True
             and plan.get("required_owner_oid")==self.required_owner_oid()
             and plan.get("owner_policy_sha256")==digest(self.code[OWNER_PROFILE_SOURCE])
             and row.get("owner_oid")==plan["required_owner_oid"]
             and plan.get("provider_writes") is False
             and plan.get("production_authority") is False
             and plan.get("freeze_or_hold_change") is False
             and plan.get("rollback_authorized") is True
             and plan.get("source_hashes")=={k:digest(v) for k,v in self.code.items()}
             and set(plan.get("installation_targets",())) ==
                 {str(t) for t in fixed | {RETIRE_RECEIPT}}
             and row["scope_sha256"]==digest(canon(plan)),
             "RETIREMENT_RECOVERY_SCOPE_INVALID")
        before=decode(row["before_images"],fixed)
        after=decode(row["after_images"],fixed)
        need(plan.get("before")=={str(k):describe(v) for k,v in before.items()}
             and plan.get("after")=={str(k):describe(v) for k,v in after.items()}
             and all(before[SYSTEM_UNITS / n] is not None
                     and after[SYSTEM_UNITS / n] is None for n in RETIRED_UNITS)
             and all(after[self.release / n] is not None
                     and before[self.release / n] is None for n in self.g["ARTIFACTS"])
             and digest(after[POLICY][0])==plan["effective_policy_sha256"]
             and digest(after[COORDINATED_POLICY][0])==plan["coordinated_policy_sha256"]
             and digest(after[ROOT/"manager_guard.py"][0])==plan["guard_sha256"],
             "RETIREMENT_RECOVERY_IMAGES_INVALID")
        prev_raw=self.p["read"](RECEIPT,0,0o444)
        previous=self.g["validate_receipt"](json.loads(prev_raw))
        need(previous["candidate_sha"]==plan["predecessor_candidate_sha"]
             and digest(prev_raw)==plan["predecessor_receipt_sha256"],
             "RETIREMENT_RECOVERY_PREDECESSOR_CHANGED")
        self.before,self.after,self.previous,self.plan=before,after,previous,plan
        self.scope_sha=row["scope_sha256"]
        stored=self.p["read"](self.retirement_directory/"retirement-receipt.json",0,0o400)
        expected=self.retirement_receipt(raw,row["approved_at"])
        need(stored==expected,"RETIREMENT_RECOVERY_RECEIPT_CHANGED")
        self.retirement_receipt_bytes=stored
        with self.n["locks"]():
            need(not os.path.lexists(self.retirement_directory/"result.json")
                 and not os.path.lexists(self.retirement_directory/"failed.json")
                 and not os.path.lexists(self.retirement_directory/"recovered.json"),
                 "RETIREMENT_RECOVERY_TERMINAL")
            need(all(snapshot(k) in (v,after[k]) for k,v in before.items()),
                 "RETIREMENT_RECOVERY_FOREIGN_FILE")
            proof=snapshot(RETIRE_RECEIPT)
            need(proof is None or proof==image(stored,0,0o444),
                 "RETIREMENT_RECOVERY_FOREIGN_SIGNED_RECEIPT")
            pause=snapshot(PAUSE)
            need(pause is not None
                 and digest(pause[0])==plan.get("pause_sha256")
                 and self.retirement_control_bytes()==plan["protected_health"]["controls"],
                 "RETIREMENT_RECOVERY_PROTECTED_CONTROL_CHANGED")
            for unit in WATCHDOG_UNITS:
                current=snapshot(SYSTEM_UNITS/unit)
                need(current is not None and current[1:]==(0,0,0o644)
                     and digest(current[0])==previous["unit_sha256"][unit],
                     "RETIREMENT_RECOVERY_WATCHDOG_CHANGED")
            # If the transaction failed mid-apply, restore rather than trying
            # to infer whether a watchdog or root publication was activated.
            self.rollback_retirement()
            need(snapshot(RETIRE_RECEIPT) is None,
                 "RETIREMENT_RECOVERY_UNEXPECTED_RECEIPT")
            for n in UNITS:
                expected=previous["unit_sha256"][n]
                need(digest(snapshot(SYSTEM_UNITS/n)[0])==expected,
                     "RETIREMENT_RECOVERY_ORIGINAL_UNIT_DRIFT")
            self.n["write"](self.retirement_directory/"recovered.json",
                canon({"status":"original_manager_restored_after_interruption",
                       "scope_sha256":self.scope_sha,"at":stamp()}),0o400)
        return {"status":"original_manager_restored_after_interruption",
                "scope_sha256":self.scope_sha}




class RetiredManagerRefresh(EngineeringRetirement):
    """One bounded signed-Owner native maintenance of a retired controller.

    No new service, approval issuer, release builder or deployment identity.
    The existing Root locks, pinned Entra verifier and exact-file transaction
    preserve immutable retirement history, watchdog and coordinated release.
    """

    receipt_path = RETIRED_MANAGER_REFRESH
    LISTENERS = ("jason-scoped-backport-requests.path",
                 "jason-scoped-backport-recovery.timer")
    SERVICES_TO_DRAIN = ("jason-scoped-backport-requests.service",
                         "jason-scoped-backport-recovery.service")

    def __init__(self, candidate, n, p, code):
        # This is a controller-only operation. Do not load the retired
        # engineering relocation/transaction workers from NativeAdapter.
        self.candidate, self.n, self.p, self.code = candidate, n, p, code
        self.g = load(code["tools/pmv4_e_engineering_manager_guard.py"],
                      REPO / "tools/pmv4_e_engineering_manager_guard.py")
        self.release = ROOT / "releases" / candidate / "tools"
        self.directory = STATE / ("refresh-" + candidate)
        self.receipt_path = RETIRED_MANAGER_REFRESH
        self.before = self.after = self.scope = None
        self.approval_bytes = self.receipt_bytes = None
        self.refresh_target = self.release / "release_manager_host_runner.py"
        self.refresh_client_target = self.release / CLIENT

    def targets(self):
        return (ROOT / "manager_guard.py", COORDINATED_HOST,
                COORDINATED_POLICY, LIB / "release_manager_host_runner.py",
                LIB / CLIENT, self.refresh_target, self.refresh_client_target)

    def manager_proof(self):
        result = json.loads(self.command([
            *self.p["USER"], "/usr/bin/python3", "-I", "-B",
            str(ROOT / "manager_guard.py"), "--status"], 130))
        need(result.get("status") == "verified_system_manager"
             and result.get("engineering_retired") is True
             and result.get("operational_ready") is True
             and result.get("system_timers") == [TIMERS[1]]
             and result.get("production_authority") is False,
             "RETIRED_MANAGER_SIGNED_READBACK")
        return result

    def control_timers(self):
        watched = (TIMERS[0], SERVICES[0], TIMERS[1], SERVICES[1])
        values = {name: self.properties(name, False) for name in watched}
        need(all(values[name].get("LoadState") == "not-found"
                 and values[name].get("ActiveState") == "inactive"
                 for name in RETIRED_UNITS), "RETIRED_MANAGER_ENGINEERING_REINSTALLED")
        need(values[TIMERS[1]].get("LoadState") == "loaded"
             and values[TIMERS[1]].get("ActiveState") == "active"
             and values[TIMERS[1]].get("UnitFileState") == "enabled"
             and retirement_preflight_service_allowed(
                 SERVICES[1], values[SERVICES[1]]),
             "RETIRED_MANAGER_WATCHDOG_NOT_HEALTHY")
        for name in self.LISTENERS:
            row = self.properties(name, False)
            need(row.get("LoadState") == "loaded"
                 and row.get("ActiveState") == "active"
                 and row.get("UnitFileState") == "enabled",
                 "RETIRED_MANAGER_LISTENER_NOT_ACTIVE:" + name)
        for name in self.SERVICES_TO_DRAIN:
            row = self.properties(name, False)
            need(row.get("ActiveState") == "inactive"
                 and row.get("MainPID", "0") in ("", "0"),
                 "RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:" + name)

    def inspect_refresh(self):
        need(not os.path.lexists(self.receipt_path)
             and not os.path.lexists(self.directory)
             and not os.path.lexists(self.release.parent),
             "RETIRED_MANAGER_ALREADY_ACCEPTED_OR_ATTEMPTED")
        predecessor_raw = self.p["read"](RECEIPT, 0, 0o444)
        predecessor = self.g["validate_receipt"](json.loads(predecessor_raw))
        retirement_raw = self.p["read"](RETIRE_RECEIPT, 0, 0o444)
        retirement = self.g["validate_retirement_receipt"](
            json.loads(retirement_raw), predecessor, predecessor_raw)
        live = self.manager_proof()
        need(live.get("candidate_sha") == retirement["candidate_sha"]
             and self.candidate not in (retirement["candidate_sha"], LKG)
             and digest(self.p["read"](ROOT / "manager_guard.py", 0, 0o444))
                 == retirement["guard_sha256"],
             "RETIRED_MANAGER_RECEIPT_OR_GUARD_DRIFT")
        self.control_timers()
        need(self.coordinated_release_proof()["schema_version"] == "3.0",
             "RETIRED_MANAGER_COORDINATED_POLICY")
        health = self.retirement_protected_health(signed_retired_watchdog_only=True)
        required_runner = retirement["artifact_sha256"]["release_manager_host_runner.py"]
        need(live["artifact_sources"]["release_manager_host_runner.py"]["sha256"]
             == required_runner, "RETIRED_MANAGER_PREDECESSOR_RUNNER_CHANGED")
        required_client = retirement["artifact_sha256"][CLIENT]
        need(live["artifact_sources"][CLIENT]["sha256"] == required_client,
             "RETIRED_MANAGER_PREDECESSOR_CLIENT_CHANGED")
        original = ROOT / "releases" / retirement["candidate_sha"] / "tools" / "release_manager_host_runner.py"
        need(digest(self.p["read"](original, 0, 0o444)) == required_runner,
             "RETIRED_MANAGER_HISTORICAL_SOURCE_CHANGED")
        targets = self.targets()
        before = {path: snapshot(path) for path in targets}
        need(before[self.refresh_target] is None
             and before[self.refresh_client_target] is None,
             "RETIRED_MANAGER_SUCCESSOR_PATH_OCCUPIED")
        expected = {
            ROOT / "manager_guard.py": (0, 0, 0o444),
            COORDINATED_HOST: (0, 0, 0o444),
            COORDINATED_POLICY: (0, 0, 0o600),
            LIB / "release_manager_host_runner.py": (1000, 1000, 0o755),
            LIB / CLIENT: (1000, 1000, 0o600),
        }
        for path, ident in expected.items():
            need(before[path] is not None and before[path][1:] == ident,
                 "RETIRED_MANAGER_BEFORE_CUSTODY:" + path.name)
        need(digest(before[LIB / "release_manager_host_runner.py"][0])
             == required_runner,
             "RETIRED_MANAGER_LIVE_RUNNER_CHANGED")
        need(digest(before[LIB / CLIENT][0]) == required_client,
             "RETIRED_MANAGER_LIVE_CLIENT_CHANGED")
        original_client = ROOT / "releases" / retirement["candidate_sha"] / "tools" / CLIENT
        need(digest(self.p["read"](original_client, 0, 0o444)) == required_client,
             "RETIRED_MANAGER_HISTORICAL_CLIENT_CHANGED")
        raw_policy = before[COORDINATED_POLICY][0]
        policy = json.loads(raw_policy)
        pin = digest(before[COORDINATED_HOST][0])
        need(policy.get("schema_version") == "3.0"
             and policy.get("per_release_review_required") is True
             and policy.get("file_sha256", {}).get("host") == pin
             and raw_policy.count(pin.encode()) == 1,
             "RETIRED_MANAGER_INDEPENDENT_HOST_PIN_DRIFT")
        new_host = self.code["tools/scoped_backport_coordinated_host.py"]
        new_host_pin = digest(new_host)
        need(pin != new_host_pin, "RETIRED_MANAGER_HOST_SOURCE_IDENTICAL")
        proposed_policy = raw_policy.replace(pin.encode(), new_host_pin.encode(), 1)
        new_policy = json.loads(proposed_policy)
        need(new_policy == {**policy, "file_sha256": {
             **policy["file_sha256"], "host": new_host_pin}},
             "RETIRED_MANAGER_POLICY_CHANGE_OUTSIDE_HOST_PIN")
        new_runner = self.code["tools/release_manager_host_runner.py"]
        new_client = self.code["tools/" + CLIENT]
        need(digest(new_runner) != required_runner
             and digest(new_client) != required_client,
             "RETIRED_MANAGER_RUNNER_OR_CLIENT_SOURCE_IDENTICAL")
        after = {
            ROOT / "manager_guard.py": image(
                self.code["tools/pmv4_e_engineering_manager_guard.py"], 0, 0o444),
            COORDINATED_HOST: image(new_host, 0, 0o444),
            COORDINATED_POLICY: image(proposed_policy, 0, 0o600),
            LIB / "release_manager_host_runner.py": image(new_runner, 1000, 0o755),
            LIB / CLIENT: image(new_client, 1000, 0o600),
            self.refresh_target: image(new_runner, 0, 0o444),
            self.refresh_client_target: image(new_client, 0, 0o444),
        }
        need(all(after[path] != before[path] for path in targets),
             "RETIRED_MANAGER_NOOP_OR_TARGET_UNEXPECTED")
        need(snapshot(PAUSE) is not None,
             "RETIRED_MANAGER_OWNER_PAUSE_REQUIRED")
        scope = {
            "schema_version": "1.0",
            "action": RETIRED_MANAGER_REFRESH_ACTION,
            "policy": {"candidate_sha": self.candidate, "rollback_sha": LKG},
            "retirement_candidate_sha": retirement["candidate_sha"],
            "retirement_receipt_sha256": digest(retirement_raw),
            "old_guard_sha256": retirement["guard_sha256"],
            "old_runner_sha256": required_runner,
            "old_client_sha256": required_client,
            "new_guard_sha256": digest(after[ROOT / "manager_guard.py"][0]),
            "new_runner_sha256": digest(new_runner),
            "new_client_sha256": digest(new_client),
            "new_host_sha256": new_host_pin,
            "old_host_sha256": pin,
            "root_policy_before_sha256": digest(raw_policy),
            "root_policy_after_sha256": digest(proposed_policy),
            "required_owner_oid": self.required_owner_oid(),
            "owner_policy_sha256": digest(self.code[OWNER_PROFILE_SOURCE]),
            "installation_targets": sorted(str(path) for path in
                                           set(targets) | {self.receipt_path}),
            "before": {str(path): describe(value) for path, value in before.items()},
            "after": {str(path): describe(value) for path, value in after.items()},
            "source_sha256": {name: digest(body) for name, body in self.code.items()},
            "protected_health": health,
            "protected_health_watchdog_digest":
                live["artifact_sources"]["jason_self_heal_watchdog.py"]["sha256"],
            "coordinated_source_sha": self.coordinated_release_proof()["source_sha"],
            "preserve_retired_units": list(RETIRED_UNITS),
            "preserve_watchdog_units": list(WATCHDOG_UNITS),
            "pause_listeners_only": list(self.LISTENERS),
            "rollback_authorized": True,
            "production_authority": False,
            "provider_writes": False,
            "container_restarts_allowed": False,
            "freeze_or_hold_change": False,
            "rollback": "restore exact controller/guard/coordinated host and policy, retain sealed predecessor, resume existing watchdog and release listeners",
        }
        self.before,self.after,self.scope = before,after,scope
        return scope

    def receipt_from_approval(self, approved_at, actor, scope_sha):
        retirement_raw = self.p["read"](RETIRE_RECEIPT, 0, 0o444)
        retired = json.loads(retirement_raw)
        row = {
            "schema_version": "1.0",
            "action": RETIRED_MANAGER_REFRESH_ACTION,
            "state": "accepted", "candidate_sha": self.candidate,
            "retirement_candidate_sha": retired["candidate_sha"],
            "retirement_receipt_sha256": digest(retirement_raw),
            "scope_sha256": scope_sha,
            "approval_sha256": digest(self.approval_bytes),
            "guard_sha256": self.scope["new_guard_sha256"],
            "runner_sha256": self.scope["new_runner_sha256"],
            "previous_runner_sha256": self.scope["old_runner_sha256"],
            "client_sha256": self.scope["new_client_sha256"],
            "previous_client_sha256": self.scope["old_client_sha256"],
            "owner_oid": actor, "accepted_at": approved_at,
            "rollback_authorized": True,
            "provider_writes": False,
            "production_authority": False,
        }
        self.g["validate_manager_refresh"](row,retired,retirement_raw)
        return canon(row)

    def validate_receipt_for_recovery(self, row, retirement, retirement_raw):
        return self.g["validate_manager_refresh"](row, retirement, retirement_raw)

    def reviewed_source_files(self):
        return RETIRED_MANAGER_REFRESH_SOURCES

    def source_profile(self):
        return "retired-manager-refresh-v1"

    def assert_after(self):
        need(all(snapshot(path)==self.after[path] for path in self.targets()),
             "RETIRED_MANAGER_INSTALLED_BYTES_NOT_EXACT")
        need(snapshot(self.receipt_path) ==
             image(self.receipt_bytes,0,0o444),
             "RETIRED_MANAGER_ACCEPTED_RECEIPT_NOT_EXACT")
        routing=self.manager_proof()
        need(routing.get("controller_successor_sha")==self.candidate
             and routing["artifact_sources"]["release_manager_host_runner.py"]["sha256"]
                 == self.scope["new_runner_sha256"]
             and routing["artifact_sources"][CLIENT]["sha256"]
                 == self.scope["new_client_sha256"]
             and routing["artifact_sources"]["jason_self_heal_watchdog.py"]["sha256"]
                 == self.scope["protected_health_watchdog_digest"],
             "RETIRED_MANAGER_POSTFLIGHT_SIGNED_ROUTING")
        if (self.scope or {}).get("advance_kind") == "pinned_controller_only":
            self.wait_signed_controller_service_idle(self.control_timers)
        else:
            self.control_timers()
        result=self.coordinated_release_proof()
        need(result.get("schema_version")=="3.0"
             and result.get("source_sha")==self.scope["coordinated_source_sha"],
             "RETIRED_MANAGER_COORDINATED_POSTFLIGHT")
        health=self.retirement_protected_health(signed_retired_watchdog_only=True)
        need(health==self.scope["protected_health"],
             "RETIRED_MANAGER_PROTECTED_HEALTH_DRIFT")
        return routing

    def restore_images(self):
        # Caller holds the native Root locks. Reject foreign files, even
        # during rollback; never conceal partial recovery as success.
        actual_receipt=snapshot(self.receipt_path)
        need(actual_receipt in (None,image(self.receipt_bytes,0,0o444)),
             "RETIRED_MANAGER_FOREIGN_RECEIPT")
        if actual_receipt is not None:
            replace_exact(self.receipt_path, actual_receipt, None,
                          self.p["rename_noreplace"])
        for path in reversed(self.targets()):
            observed=snapshot(path)
            before=self.before[path]
            need(observed in (before,self.after[path]),
                 "RETIRED_MANAGER_FOREIGN_ROLLBACK_FILE:" + path.name)
            if observed != before:
                replace_exact(path,observed,before,self.p["rename_noreplace"])
        # Preserve predecessor Root receipt; its artifacts remain intact.
        need(all(snapshot(path)==self.before[path] for path in self.targets())
             and not os.path.lexists(self.receipt_path),
             "RETIRED_MANAGER_ROLLBACK_READBACK_FAILED")

    def wait_signed_controller_service_idle(self, proof):
        """Retry *only* a naturally finishing, known Root release worker.

        The ordinary preflight still denies busy services. After the Owner has
        signed the *exact* scope, an every-minute recovery invocation can begin
        while re-attesting live state. Do not restart/cancel it or waive any
        other preflight or receipt check. Strictly bound the wait to 90 seconds.
        """
        deadline = time.monotonic() + 90
        prefix = "ENGINEERING_MANAGER_INSTALL_RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:"
        while True:
            try:
                return proof()
            except PermissionError as exc:
                reason = str(exc)
                if not reason.startswith(prefix):
                    raise
                name = reason[len(prefix):]
                if name not in self.SERVICES_TO_DRAIN:
                    raise
                row = self.properties(name, False)
                need(row.get("LoadState") == "loaded"
                     and row.get("UnitFileState") == "static"
                     and row.get("ActiveState") in ("active", "activating", "deactivating")
                     and time.monotonic() < deadline,
                     "RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY_NOT_TRANSIENT:" + name)
                time.sleep(2)

    def resume_timers(self):
        self.systemctl(["start", *self.LISTENERS])
        self.systemctl(["start", TIMERS[1]])
        if (self.scope or {}).get("advance_kind") == "pinned_controller_only":
            self.wait_signed_controller_service_idle(self.control_timers)
        else:
            self.control_timers()

    def wait_quiescent_readers(self):
        deadline=time.monotonic()+90
        while True:
            running=self.properties(SERVICES[1],False)
            if (running.get("ActiveState")=="inactive"
                    and running.get("MainPID","0") in ("0","")):
                break
            need(retirement_preflight_service_allowed(SERVICES[1],running)
                 and time.monotonic()<deadline,
                 "RETIRED_MANAGER_WATCHDOG_DID_NOT_EXIT_NATURALLY")
            time.sleep(2)
        # Stopping the listener prevents *new* jobs, but it does not
        # synchronously terminate a request worker already running when
        # cutover began. Give only these two known static Root services the
        # remaining bounded quiescence window to finish naturally. Never
        # force-stop them or extend the original watchdog deadline.
        for name in self.SERVICES_TO_DRAIN:
            while True:
                row=self.properties(name,False)
                if (row.get("ActiveState")=="inactive"
                        and row.get("MainPID","0") in ("","0")):
                    break
                need(row.get("LoadState")=="loaded"
                     and row.get("UnitFileState")=="static"
                     and row.get("ActiveState") in ("active","activating","deactivating")
                     and time.monotonic()<deadline,
                     "RETIRED_MANAGER_RELEASE_SERVICE_BUSY_DURING_CUTOVER")
                time.sleep(2)

    def apply_refresh(self, plan, scope_sha):
        need(scope_sha==digest(canon(plan)),
             "RETIRED_MANAGER_EXACT_SCOPE_REQUIRED")
        actor=self.n["owner"](plan)
        need(isinstance(actor,str)
             and actor.lower()==plan["required_owner_oid"]
             and actor.lower()!=json.loads(self.code[OWNER_PROFILE_SOURCE])[
                 "microsoft_admin_object_id"],
             "RETIRED_MANAGER_LICENSED_OWNER_REQUIRED")
        with self.n["locks"]():
            need(source_review(self.candidate,self.p,
                               source_files=self.reviewed_source_files(),
                               operation_profile=self.source_profile())==self.code,
                 "RETIRED_MANAGER_SOURCE_CHANGED_AFTER_OWNER_APPROVAL")
            # A scheduled recovery tick may overlap this post-OAuth
            # re-attestation. Wait for the exact known static worker to exit
            # naturally; never accept a changed signed scope or unknown state.
            observed = (self.wait_signed_controller_service_idle(self.inspect_refresh)
                        if plan.get("advance_kind") == "pinned_controller_only"
                        else self.inspect_refresh())
            need(observed==plan,
                 "RETIRED_MANAGER_SCOPE_CHANGED_AFTER_OWNER_APPROVAL")
            self.n["directory"](STATE,0o700)
            self.directory.mkdir(mode=0o700)
            self.n["sync_dir"](STATE)
            approved_at=stamp()
            approval={
                "schema_version":"1.0","action":RETIRED_MANAGER_REFRESH_ACTION,
                "scope":plan,"scope_sha256":scope_sha,
                "owner_oid":actor,"approved_at":approved_at,
                "before_images":encode(self.before),"after_images":encode(self.after),
            }
            self.approval_bytes=canon(approval)
            self.receipt_bytes=self.receipt_from_approval(approved_at,actor,scope_sha)
            self.n["write"](self.directory/"approval.json",self.approval_bytes,0o400)
            self.n["write"](self.directory/"receipt-image.json",self.receipt_bytes,0o400)
            mutated=False
            restored=False
            try:
                self.systemctl(["stop",*self.LISTENERS])
                self.systemctl(["stop",TIMERS[1]])
                mutated=True
                self.wait_quiescent_readers()
                self.release.parent.mkdir(mode=0o755)
                self.n["sync_dir"](self.release.parent.parent)
                self.release.mkdir(mode=0o755)
                self.n["sync_dir"](self.release.parent)
                if self.receipt_path.parent == MANAGER_ADVANCES:
                    # Create only the pinned Root history folder; never
                    # permit symlink substitution or alter any old receipt.
                    if not os.path.lexists(MANAGER_ADVANCES):
                        self.n["directory"](MANAGER_ADVANCES.parent, 0o755)
                        MANAGER_ADVANCES.mkdir(mode=0o755)
                        self.n["sync_dir"](MANAGER_ADVANCES.parent)
                    self.n["directory"](MANAGER_ADVANCES, 0o755)
                for path in self.targets():
                    if self.before[path] != self.after[path]:
                        replace_exact(path,self.before[path],self.after[path],
                                      self.p["rename_noreplace"])
                replace_exact(self.receipt_path,None,
                              image(self.receipt_bytes,0,0o444),
                              self.p["rename_noreplace"])
                self.resume_timers()
                self.assert_after()
                self.n["write"](self.directory/"result.json",canon({
                    "status":"retired_release_controller_refreshed_verified",
                    "scope_sha256":scope_sha,"candidate_sha":self.candidate,
                    "verified_at":stamp(),"production_authority":False}),0o400)
                return {"status":"retired_release_controller_refreshed_verified",
                        "candidate_sha":self.candidate,"scope_sha256":scope_sha}
            except BaseException:
                if mutated:
                    self.systemctl(["stop",*self.LISTENERS])
                    self.systemctl(["stop",TIMERS[1]])
                    self.restore_images()
                    restored=True
                self.resume_timers()
                if restored:
                    self.n["write"](self.directory/"rollback.json",canon({
                        "status":"retired_controller_exact_rollback_verified",
                        "scope_sha256":scope_sha,"at":stamp(),
                        "production_authority":False}),0o400)
                raise

    def recover(self):
        """Only existing durable, Owner-authenticated incomplete attempt."""
        record=json.loads(self.p["read"](self.directory/"approval.json",0,0o400,8000000))
        need(isinstance(record,dict) and
             set(record)=={"schema_version","action","scope","scope_sha256",
                           "owner_oid","approved_at","before_images","after_images"}
             and record["schema_version"]=="1.0"
             and record["action"]==RETIRED_MANAGER_REFRESH_ACTION
             and record["scope"]["policy"]["candidate_sha"]==self.candidate
             and record["scope_sha256"]==digest(canon(record["scope"]))
             and record["scope"]["required_owner_oid"]==record["owner_oid"]
             and record["owner_oid"]==self.required_owner_oid()
             and record["scope"]["owner_policy_sha256"]==
                 digest(self.code[OWNER_PROFILE_SOURCE])
             and record["scope"]["source_sha256"]==
                 {k:digest(v) for k,v in self.code.items()}
             and set(record["scope"]["installation_targets"])==
                 {str(path) for path in set(self.targets())|{self.receipt_path}},
             "RETIRED_MANAGER_RECOVERY_OWNER_SCOPE_INVALID")
        need(not os.path.lexists(self.directory/"result.json")
             and not os.path.lexists(self.directory/"rollback.json"),
             "RETIRED_MANAGER_COMPLETED_ATTEMPT_NOT_RECOVERABLE")
        self.before=decode(record["before_images"],set(self.targets()))
        self.after=decode(record["after_images"],set(self.targets()))
        self.scope=record["scope"]
        need(self.scope["before"]=={str(k):describe(v) for k,v in self.before.items()}
             and self.scope["after"]=={str(k):describe(v) for k,v in self.after.items()}
             and self.scope["new_guard_sha256"]==
                 digest(self.after[ROOT/"manager_guard.py"][0])
             and self.scope["new_runner_sha256"]==
                 digest(self.after[self.refresh_target][0])
             and self.scope["new_client_sha256"]==
                 digest(self.after[self.refresh_client_target][0]),
             "RETIRED_MANAGER_RECOVERY_IMAGES_CHANGED")
        self.approval_bytes=canon(record)
        self.receipt_bytes=self.p["read"](self.directory/"receipt-image.json",0,0o400)
        base=self.p["read"](RECEIPT,0,0o444)
        raw=self.p["read"](RETIRE_RECEIPT,0,0o444)
        predecessor=self.g["validate_receipt"](json.loads(base))
        retirement=self.g["validate_retirement_receipt"](json.loads(raw),predecessor,base)
        proof=self.validate_receipt_for_recovery(
            json.loads(self.receipt_bytes), retirement, raw)
        need(proof["scope_sha256"]==record["scope_sha256"]
             and proof["approval_sha256"]==digest(self.approval_bytes)
             and proof["owner_oid"]==record["owner_oid"],
             "RETIRED_MANAGER_RECOVERY_SIGNED_EVIDENCE_CHANGED")
        with self.n["locks"]():
            self.systemctl(["stop",*self.LISTENERS])
            self.systemctl(["stop",TIMERS[1]])
            self.wait_quiescent_readers()
            self.restore_images()
            # Do not restart readers against unverified/foreign rollback bytes.
            self.resume_timers()
            self.n["write"](self.directory/"rollback.json",canon({
                "status":"retired_controller_exact_rollback_verified",
                "scope_sha256":record["scope_sha256"],"at":stamp(),
                "production_authority":False}),0o400)
        return {"status":"retired_controller_exact_rollback_verified",
                "scope_sha256":record["scope_sha256"]}






class RetiredManagerAdvance(RetiredManagerRefresh):
    """Repeatable exact signed successor, preserving every accepted receipt.

    The native Root issuer/locks, accepted Manager guard, protected source and
    rollback workflow are unchanged; only a new immutable revision is added.
    """

    def __init__(self, candidate, n, p, code):
        super().__init__(candidate, n, p, code)
        self.receipt_path = MANAGER_ADVANCES / (candidate + ".json")

    def reviewed_source_files(self):
        return RETIRED_MANAGER_ADVANCE_SOURCES

    def source_profile(self):
        return "retired-manager-advance-v2"

    def targets(self):
        return (*super().targets(), COORDINATED_COORDINATOR,
                COORDINATED_NORMAL_OWNER_PROOF,
                NATIVE_NORMAL_OWNER_PROOF, NATIVE_RELEASE_HOST_RECONCILER,
                COORDINATED_NATIVE_DISPATCH)

    def inspect_refresh(self):
        """Review an immutable successor of the currently accepted controller."""
        need(not os.path.lexists(self.receipt_path)
             and not os.path.lexists(self.directory)
             and not os.path.lexists(self.release.parent),
             "RETIRED_MANAGER_ALREADY_ACCEPTED_OR_ATTEMPTED")
        base_raw = self.p["read"](RECEIPT, 0, 0o444)
        original = self.g["validate_receipt"](json.loads(base_raw))
        retirement_raw = self.p["read"](RETIRE_RECEIPT, 0, 0o444)
        retirement = self.g["validate_retirement_receipt"](
            json.loads(retirement_raw), original, base_raw)
        latest = self.g["accepted_manager_refresh"](retirement, retirement_raw)
        need(isinstance(latest, dict)
             and latest.get("state") == "accepted"
             and self.candidate not in (latest["candidate_sha"], retirement["candidate_sha"], LKG),
             "RETIRED_MANAGER_ACCEPTED_PREDECESSOR_REQUIRED")
        previous_path = (RETIRED_MANAGER_REFRESH if latest["schema_version"] == "1.0"
                         else MANAGER_ADVANCES / (latest["candidate_sha"] + ".json"))
        previous_raw = self.p["read"](previous_path, 0, 0o444)
        need(json.loads(previous_raw) == latest,
             "RETIRED_MANAGER_PREDECESSOR_RECEIPT_CHANGED")
        live = self.manager_proof()
        need(live.get("candidate_sha") == retirement["candidate_sha"]
             and live.get("controller_successor_sha") == latest["candidate_sha"]
             and digest(self.p["read"](ROOT / "manager_guard.py", 0, 0o444))
                 == latest["guard_sha256"],
             "RETIRED_MANAGER_RECEIPT_OR_GUARD_DRIFT")
        self.control_timers()
        need(self.coordinated_release_proof()["schema_version"] == "3.0",
             "RETIRED_MANAGER_COORDINATED_POLICY")
        health = self.retirement_protected_health(signed_retired_watchdog_only=True)
        required_runner = latest["runner_sha256"]
        required_client = latest["client_sha256"]
        need(live["artifact_sources"]["release_manager_host_runner.py"]["sha256"]
             == required_runner and live["artifact_sources"][CLIENT]["sha256"]
             == required_client, "RETIRED_MANAGER_PREDECESSOR_ARTIFACT_CHANGED")
        previous_root = ROOT / "releases" / latest["candidate_sha"] / "tools"
        need(digest(self.p["read"](previous_root / "release_manager_host_runner.py",
                                  0, 0o444)) == required_runner
             and digest(self.p["read"](previous_root / CLIENT, 0, 0o444))
                 == required_client,
             "RETIRED_MANAGER_HISTORICAL_SOURCE_CHANGED")
        targets = self.targets()
        before = {path: snapshot(path) for path in targets}
        need(before[self.refresh_target] is None
             and before[self.refresh_client_target] is None,
             "RETIRED_MANAGER_SUCCESSOR_PATH_OCCUPIED")
        expected = {
            ROOT / "manager_guard.py": (0, 0, 0o444),
            COORDINATED_HOST: (0, 0, 0o444),
            COORDINATED_COORDINATOR: (0, 0, 0o444),
            COORDINATED_POLICY: (0, 0, 0o600),
            LIB / "release_manager_host_runner.py": (1000, 1000, 0o755),
            LIB / CLIENT: (1000, 1000, 0o600),
            COORDINATED_NORMAL_OWNER_PROOF: (0, 0, 0o444),
            NATIVE_NORMAL_OWNER_PROOF: (0, 0, 0o644),
            NATIVE_RELEASE_HOST_RECONCILER: (0, 0, 0o755),
            COORDINATED_NATIVE_DISPATCH: (0, 0, 0o444),
        }
        for path, ident in expected.items():
            need(before[path] is not None and before[path][1:] == ident,
                 "RETIRED_MANAGER_BEFORE_CUSTODY:" + path.name)
        need(digest(before[LIB / "release_manager_host_runner.py"][0])
             == required_runner,
             "RETIRED_MANAGER_LIVE_RUNNER_CHANGED")
        need(digest(before[LIB / CLIENT][0]) == required_client,
             "RETIRED_MANAGER_LIVE_CLIENT_CHANGED")
        original_client = ROOT / "releases" / latest["candidate_sha"] / "tools" / CLIENT
        need(digest(self.p["read"](original_client, 0, 0o444)) == required_client,
             "RETIRED_MANAGER_HISTORICAL_CLIENT_CHANGED")
        raw_policy = before[COORDINATED_POLICY][0]
        policy = json.loads(raw_policy)
        pin = digest(before[COORDINATED_HOST][0])
        need(policy.get("schema_version") == "3.0"
             and policy.get("per_release_review_required") is True
             and policy.get("file_sha256", {}).get("host") == pin
             and raw_policy.count(pin.encode()) == 1,
             "RETIRED_MANAGER_INDEPENDENT_HOST_PIN_DRIFT")
        new_host = self.code["tools/scoped_backport_coordinated_host.py"]
        new_host_pin = digest(new_host)
        new_coordinator = self.code["tools/scoped_backport_coordinated.py"]
        new_proof = self.code["implementation/kernel/signed_owner_release_v2.py"]
        new_dispatch = self.code["tools/scoped_backport_coordinated_root.py"]
        reviewed_reconciler = self.code["tools/release_host_reconcile_worker.py"]
        updated_installer = self.code["tools/install_release_host_reconciler.py"]
        # The installed Root reconciler predates some unrelated source work.
        # Preserve every old byte except the exact trusted verifier pin; do
        # not silently overwrite any Root hardening or change its logic.
        old_pin = (b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' +
                   digest(before[NATIVE_NORMAL_OWNER_PROOF][0]).encode() + b'"')
        new_pin = (b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' +
                   digest(new_proof).encode() + b'"')
        original_reconciler = before[NATIVE_RELEASE_HOST_RECONCILER][0]
        # Some accepted Root hosts still retain the original v1-only host
        # reconciler. It consumes owner_signed_release.py, not the v2 proof,
        # and may be superseded by a separately governed journal worker.
        # Preserve its *exact* trusted bytes instead of installing unrelated
        # changes merely to add a hash for a verifier it never loads.
        legacy_v1_only = (
            original_reconciler.count(
                b'ROOT_OWNER_PROOF_VERIFIER = Path("/usr/local/lib/jason/owner_signed_release.py")') == 1
            and b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256' not in original_reconciler
            and b'owner_signed_release_v2.py' not in original_reconciler
            and b'read_normal_release_approval_channel' not in original_reconciler
        )
        need((original_reconciler.count(old_pin) == 1 or legacy_v1_only)
             and reviewed_reconciler.count(new_pin) == 1,
             "RETIRED_MANAGER_ROOT_RECONCILER_FOREIGN_PIN")
        new_reconciler = (
            original_reconciler if legacy_v1_only or old_pin == new_pin
            else original_reconciler.replace(old_pin, new_pin, 1)
        )
        need(digest(before[NATIVE_NORMAL_OWNER_PROOF][0]) ==
             digest(before[COORDINATED_NORMAL_OWNER_PROOF][0]),
             "RETIRED_MANAGER_NATIVE_OWNER_PROOF_DRIFT")
        # The protected Root closure pins the parser, both native channels,
        # and the host adapter together; a partial install cannot run.
        keyed = {"host": (COORDINATED_HOST, new_host),
                 "coordinator": (COORDINATED_COORDINATOR, new_coordinator),
                 "normal_owner_proof": (COORDINATED_NORMAL_OWNER_PROOF, new_proof),
                 "dispatch": (COORDINATED_NATIVE_DISPATCH, new_dispatch)}
        expected_policy = {**policy, "file_sha256": dict(policy["file_sha256"])}
        for key, (path, data) in keyed.items():
            old_hash = digest(before[path][0])
            need(policy["file_sha256"].get(key) == old_hash,
                 "RETIRED_MANAGER_PINNED_CLOSURE_DRIFT:" + key)
            expected_policy["file_sha256"][key] = digest(data)
        proposed_policy = (raw_policy if expected_policy == policy
                           else canon(expected_policy))
        new_policy = json.loads(proposed_policy)
        need(new_policy == expected_policy
             and set(new_policy) == set(policy)
             and {k:v for k,v in new_policy.items() if k!="file_sha256"} ==
                 {k:v for k,v in policy.items() if k!="file_sha256"},
             "RETIRED_MANAGER_POLICY_CHANGE_OUTSIDE_PINNED_CLOSURE")
        new_runner = self.code["tools/release_manager_host_runner.py"]
        # The separately pinned legacy Owner proof is updated atomically with
        # the coordinated Root copy. No half-upgraded issuer is admissible.
        expected_owner_pin = (
            'NATIVE_NORMAL_OWNER_PROOF_SHA256 = "' + digest(new_proof) + '"').encode()
        need(expected_owner_pin in new_runner
             and (legacy_v1_only or (b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' +
                  digest(new_proof).encode() + b'"') in new_reconciler)
             and (b'NORMAL_VERIFIER_SHA256 = "' +
                  digest(new_proof).encode() + b'"') in updated_installer,
             "RETIRED_MANAGER_OWNER_PROOF_PIN_STALE")
        new_client = self.code["tools/" + CLIENT]
        # The signed Root controller transaction may advance the pinned
        # coordinator while preserving an already-correct host. Neither case
        # manufactures a runner/client change: verifier, dispatch, reconciler
        # and routing remain byte-identical and hash-bound to the signed scope.
        controller_only = (digest(new_runner) == required_runner
                           and digest(new_client) == required_client)
        if controller_only:
            need(digest(new_coordinator) != digest(before[COORDINATED_COORDINATOR][0])
                 and new_proof == before[COORDINATED_NORMAL_OWNER_PROOF][0]
                 and new_dispatch == before[COORDINATED_NATIVE_DISPATCH][0]
                 and new_reconciler == original_reconciler
                 and new_runner == before[LIB / "release_manager_host_runner.py"][0]
                 and new_client == before[LIB / CLIENT][0],
                 "RETIRED_MANAGER_CONTROLLER_ONLY_SCOPE")
        after = {
            ROOT / "manager_guard.py": image(
                self.code["tools/pmv4_e_engineering_manager_guard.py"], 0, 0o444),
            COORDINATED_HOST: image(new_host, 0, 0o444),
            COORDINATED_COORDINATOR: image(new_coordinator, 0, 0o444),
            COORDINATED_NORMAL_OWNER_PROOF: image(new_proof, 0, 0o444),
            NATIVE_NORMAL_OWNER_PROOF: image(new_proof, 0, 0o644),
            NATIVE_RELEASE_HOST_RECONCILER: image(new_reconciler, 0, 0o755),
            COORDINATED_NATIVE_DISPATCH: image(new_dispatch, 0, 0o444),
            COORDINATED_POLICY: image(proposed_policy, 0, 0o600),
            LIB / "release_manager_host_runner.py": image(new_runner, 1000, 0o755),
            LIB / CLIENT: image(new_client, 1000, 0o600),
            self.refresh_target: image(new_runner, 0, 0o444),
            self.refresh_client_target: image(new_client, 0, 0o444),
        }
        # A future controller-only revision must leave unchanged validated
        # Root proof, dispatcher, reconciler and policy bytes untouched.
        need(any(after[path] != before[path] for path in targets),
             "RETIRED_MANAGER_NOOP_OR_TARGET_UNEXPECTED")
        need(snapshot(PAUSE) is not None or self.verified_retired_pause_escrow(),
             "RETIRED_MANAGER_OWNER_PAUSE_REQUIRED")
        scope = {
            "schema_version": "1.0",
            "action": RETIRED_MANAGER_REFRESH_ACTION,
            "policy": {"candidate_sha": self.candidate, "rollback_sha": LKG},
            "retirement_candidate_sha": retirement["candidate_sha"],
            "retirement_receipt_sha256": digest(retirement_raw),
            "predecessor_candidate_sha": latest["candidate_sha"],
            "predecessor_receipt_sha256": digest(previous_raw),
            "old_guard_sha256": latest["guard_sha256"],
            "old_runner_sha256": required_runner,
            "old_client_sha256": required_client,
            "new_guard_sha256": digest(after[ROOT / "manager_guard.py"][0]),
            "new_runner_sha256": digest(new_runner),
            "new_client_sha256": digest(new_client),
            "new_host_sha256": new_host_pin,
            "new_coordinator_sha256": digest(new_coordinator),
            "new_normal_owner_proof_sha256": digest(new_proof),
            "new_native_owner_proof_sha256": digest(new_proof),
            "new_native_reconciler_sha256": digest(new_reconciler),
            "new_native_dispatch_sha256": digest(new_dispatch),
            "old_host_sha256": pin,
            **({"old_coordinator_sha256": digest(before[COORDINATED_COORDINATOR][0]),
                "advance_kind": "pinned_controller_only"} if controller_only else {}),
            "root_policy_before_sha256": digest(raw_policy),
            "root_policy_after_sha256": digest(proposed_policy),
            "required_owner_oid": self.required_owner_oid(),
            "owner_policy_sha256": digest(self.code[OWNER_PROFILE_SOURCE]),
            "installation_targets": sorted(str(path) for path in
                                           set(targets) | {self.receipt_path}),
            "before": {str(path): describe(value) for path, value in before.items()},
            "after": {str(path): describe(value) for path, value in after.items()},
            "source_sha256": {name: digest(body) for name, body in self.code.items()},
            "protected_health": health,
            "protected_health_watchdog_digest":
                live["artifact_sources"]["jason_self_heal_watchdog.py"]["sha256"],
            "coordinated_source_sha": self.coordinated_release_proof()["source_sha"],
            "preserve_retired_units": list(RETIRED_UNITS),
            "preserve_watchdog_units": list(WATCHDOG_UNITS),
            "pause_listeners_only": list(self.LISTENERS),
            "rollback_authorized": True,
            "production_authority": False,
            "provider_writes": False,
            "container_restarts_allowed": False,
            "freeze_or_hold_change": False,
            "rollback": "restore exact controller/guard/coordinated host and policy, retain sealed predecessor, resume existing watchdog and release listeners",
        }
        self.before,self.after,self.scope = before,after,scope
        return scope


    def receipt_from_approval(self, approved_at, actor, scope_sha):
        base = self.p["read"](RECEIPT, 0, 0o444)
        retirement_raw = self.p["read"](RETIRE_RECEIPT, 0, 0o444)
        retirement = self.g["validate_retirement_receipt"](
            json.loads(retirement_raw), self.g["validate_receipt"](json.loads(base)), base)
        previous_path = (RETIRED_MANAGER_REFRESH
                         if self.scope["predecessor_candidate_sha"] ==
                            json.loads(self.p["read"](RETIRED_MANAGER_REFRESH, 0, 0o444))["candidate_sha"]
                         else MANAGER_ADVANCES /
                            (self.scope["predecessor_candidate_sha"] + ".json"))
        previous_raw = self.p["read"](previous_path, 0, 0o444)
        previous = json.loads(previous_raw)
        need(digest(previous_raw) == self.scope["predecessor_receipt_sha256"]
             and previous["candidate_sha"] == self.scope["predecessor_candidate_sha"],
             "RETIRED_MANAGER_PREDECESSOR_CHANGED_AFTER_OWNER")
        row = {
            "schema_version": "2.0", "action": RETIRED_MANAGER_REFRESH_ACTION,
            "state": "accepted", "candidate_sha": self.candidate,
            "predecessor_candidate_sha": previous["candidate_sha"],
            "predecessor_receipt_sha256": digest(previous_raw),
            "retirement_candidate_sha": retirement["candidate_sha"],
            "retirement_receipt_sha256": digest(retirement_raw),
            "scope_sha256": scope_sha,
            "approval_sha256": digest(self.approval_bytes),
            "guard_sha256": self.scope["new_guard_sha256"],
            "runner_sha256": self.scope["new_runner_sha256"],
            "previous_runner_sha256": self.scope["old_runner_sha256"],
            "client_sha256": self.scope["new_client_sha256"],
            "previous_client_sha256": self.scope["old_client_sha256"],
            "owner_oid": actor, "accepted_at": approved_at,
            "rollback_authorized": True, "provider_writes": False,
            "production_authority": False,
        }
        if self.scope.get("advance_kind") == "pinned_controller_only":
            row.update(
                advance_kind="pinned_controller_only",
                previous_host_sha256=self.scope["old_host_sha256"],
                host_sha256=self.scope["new_host_sha256"],
                previous_coordinator_sha256=self.scope["old_coordinator_sha256"],
                coordinator_sha256=self.scope["new_coordinator_sha256"],
            )
        self.g["validate_manager_advance"](row, previous, previous_raw,
                                           retirement, retirement_raw)
        return canon(row)

    def validate_receipt_for_recovery(self, row, retirement, retirement_raw):
        previous_sha = self.scope["predecessor_candidate_sha"]
        first = json.loads(self.p["read"](RETIRED_MANAGER_REFRESH,0,0o444))
        previous_path = (RETIRED_MANAGER_REFRESH if previous_sha == first["candidate_sha"]
                         else MANAGER_ADVANCES / (previous_sha + ".json"))
        previous_raw = self.p["read"](previous_path,0,0o444)
        previous = json.loads(previous_raw)
        need(digest(previous_raw) == self.scope["predecessor_receipt_sha256"],
             "RETIRED_MANAGER_RECOVERY_PREDECESSOR_CHANGED")
        return self.g["validate_manager_advance"](
            row,previous,previous_raw,retirement,retirement_raw)


def native_readback_adoption_images(before_reader, before_policy, source_reader):
    """Exact two-file replacement; unchanged fields and legacy custody."""
    need(before_reader is not None and before_reader[1:] == (0,0,0o644)
         and digest(before_reader[0]) == READBACK_ADOPTION_BEFORE_SHA,
         "READBACK_ADOPTION_ORIGINAL_READER")
    need(before_policy is not None and before_policy[1:] == (0,0,0o600),
         "READBACK_ADOPTION_ORIGINAL_POLICY")
    need(isinstance(source_reader,bytes) and len(source_reader) > 1000
         and digest(source_reader) != READBACK_ADOPTION_BEFORE_SHA,
         "READBACK_ADOPTION_SOURCE")
    try:
        raw=json.loads(before_policy[0])
    except (TypeError,ValueError,UnicodeDecodeError):
        need(False,"READBACK_ADOPTION_POLICY_JSON")
    need(isinstance(raw,dict) and raw.get("schema_version") == "3.0"
         and raw.get("per_release_review_required") is True
         and isinstance(raw.get("file_sha256"),dict)
         and raw["file_sha256"].get("readback") == READBACK_ADOPTION_BEFORE_SHA,
         "READBACK_ADOPTION_POLICY_PIN")
    updated={**raw,"file_sha256":{**raw["file_sha256"],
                                   "readback":digest(source_reader)}}
    return image(source_reader,0,0o644),image(canon(updated),0,0o600)


def run_native_readback_adoption(args,n,p):
    """Reuse native Owner, protected-main CI, locks, and exact CAS rollback."""
    code=source_review(args.candidate,p,recovery=args.recover,
          source_files=READBACK_ADOPTION_SOURCE_FILES,
          operation_profile="native-readback-adoption-v1")
    ledger=READBACK_ADOPTION_LEDGER/args.candidate
    reader=READBACK_ADOPTION_TARGET
    policy=COORDINATED_POLICY
    def inspect():
        old_reader=snapshot(reader)
        old_policy=snapshot(policy)
        new_reader,new_policy=native_readback_adoption_images(
            old_reader,old_policy,code["tools/scoped_backport_component_readback.py"])
        # The existing Root-pinned controller must be consistent before any
        # replacement, even if the release breaker is already open.
        observed=json.loads(p["command"](["/usr/bin/python3","-I","-B","-c",
          "import sys,json;sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
          "from tools import scoped_backport_coordinated_host as h;"
          "h.verify_installed_policy();print(json.dumps(h.readback.verify_live()))"],90))
        # The canonical Root-installed host has already verified each fixed
        # live consumer's image, container identity, source SHA and custody.
        # A modular MCP-only release may be the current coordinated receipt
        # while Runtime retains its earlier independently bound revision.
        components=observed.get("components")
        need(observed.get("status")=="verified_component_release"
             and observed.get("schema_version")=="3.0"
             and isinstance(components,dict)
             and set(components)=={"jason-runtime","jason-mcp-pilot",
                                   "jason-teams-gateway"},
             "READBACK_ADOPTION_ROOT_RECEIPT_CHANGED")
        release_lineages=set()
        for name in ("jason-runtime","jason-mcp-pilot"):
            row=components[name]
            revision=row.get("revision") if isinstance(row,dict) else None
            need(isinstance(revision,str)
                 and re.fullmatch("[0-9a-f]{40}",revision) is not None,
                 "READBACK_ADOPTION_COMPONENT_REVISION")
            release_lineages.add("release-"+revision[:16])
        need(observed.get("release_id") in release_lineages,
             "READBACK_ADOPTION_RELEASE_NOT_BOUND")
        scoped={"schema_version":"1.0","action":READBACK_ADOPTION_ACTION,
                # The installed Owner challenge requires a signed candidate
                # and rollback lineage in this same exact hashed scope.
                "policy":{"candidate_sha":args.candidate,
                          "rollback_sha":json.loads(old_policy[0])["source_sha"]},
                "installation_targets":[str(reader),str(policy)],
                "preserved_component_sha256":digest(canon(observed)),
                "source_sha":args.candidate,"change_targets":[str(reader),str(policy)],
                "before":{"reader":describe(old_reader),"policy":describe(old_policy)},
                "after":{"reader":describe(new_reader),"policy":describe(new_policy)},
                "preserve_unrelated_pins":True,"service_restart_allowed":False,
                "provider_writes":False,"container_mutations":False,
                "breaker_revalidation_separate":True,
                "mcp_canary_retry_separate":True,
                "ledger":str(ledger)}
        return scoped,(old_reader,old_policy),(new_reader,new_policy)
    if args.recover:
        # The immutable authenticated approval and original bytes authorize
        # rollback of an interrupted attempt only, not a second promotion.
        approval=json.loads(p["read"](ledger/"approval.json",0,0o400))
        original_reader=p["read"](ledger/"before-reader.py",0,0o400)
        original_policy=p["read"](ledger/"before-policy.json",0,0o400)
        before=(image(original_reader,0,0o644),image(original_policy,0,0o600))
        after=native_readback_adoption_images(before[0],before[1],
                    code["tools/scoped_backport_component_readback.py"])
        scope={"schema_version":"1.0","action":READBACK_ADOPTION_ACTION,
               "policy":{"candidate_sha":args.candidate,
                         "rollback_sha":json.loads(original_policy)["source_sha"]},
               "installation_targets":[str(reader),str(policy)],
               "preserved_component_sha256":approval.get("scope",{}).get(
                  "preserved_component_sha256"),
               "source_sha":args.candidate,"change_targets":[str(reader),str(policy)],
               "before":{"reader":describe(before[0]),"policy":describe(before[1])},
               "after":{"reader":describe(after[0]),"policy":describe(after[1])},
               "preserve_unrelated_pins":True,"service_restart_allowed":False,
               "provider_writes":False,"container_mutations":False,
               "breaker_revalidation_separate":True,
               "mcp_canary_retry_separate":True,"ledger":str(ledger)}
        sha=digest(canon(scope))
        need(approval.get("scope")==scope and approval.get("scope_sha256")==sha
             and approval.get("owner_oid")=="bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
             and (args.scope_sha is None or args.scope_sha==sha),
             "READBACK_ADOPTION_RECOVERY_AUTHORITY")
        need(not os.path.lexists(ledger/"result.json"),
             "READBACK_ADOPTION_ALREADY_RESOLVED")
        with n["locks"]():
            for target,original,updated in ((reader,before[0],after[0]),
                                             (policy,before[1],after[1])):
                actual=snapshot(target)
                if actual==updated:
                    replace_exact(target,updated,original,p["rename_noreplace"])
                else:
                    need(actual==original,"READBACK_ADOPTION_RECOVERY_FOREIGN")
            need(snapshot(reader)==before[0] and snapshot(policy)==before[1],
                 "READBACK_ADOPTION_RECOVERY_UNVERIFIED")
            p["command"](["/usr/bin/python3","-I","-B","-c",
                "import sys;sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
                "from tools import scoped_backport_coordinated_host as h;"
                "h.verify_installed_policy()"],90)
            n["write"](ledger/"result.json",canon({
                "status":"readback_adoption_recovery_verified",
                "scope_sha256":sha,"provider_writes":False}),0o400)
        print(json.dumps({"status":"readback_adoption_recovery_verified",
                          "scope_sha256":sha},sort_keys=True))
        return
    need(not os.path.lexists(ledger),"READBACK_ADOPTION_ALREADY_ATTEMPTED")
    with n["locks"]():
        scope,before,after=inspect()
    scope_sha=digest(canon(scope))
    if not args.apply:
        print(json.dumps({"status":"exact_native_readback_adoption_preflight_passed",
                          "scope_sha256":scope_sha,"scope":scope},sort_keys=True))
        return
    need(args.scope_sha==scope_sha,"READBACK_ADOPTION_SCOPE_NOT_EXACT")
    owner=n["owner"](scope)
    need(owner=="bee80bdc-ffb0-4c50-b453-c09d4d411f5f",
         "READBACK_ADOPTION_OWNER_IDENTITY")
    need(source_review(args.candidate,p,source_files=READBACK_ADOPTION_SOURCE_FILES,
         operation_profile="native-readback-adoption-v1")==code,
         "READBACK_ADOPTION_REVIEWED_SOURCE_CHANGED")
    with n["locks"]():
        need(not os.path.lexists(ledger),"READBACK_ADOPTION_ALREADY_ATTEMPTED")
        need(inspect()==(scope,before,after),"READBACK_ADOPTION_SCOPE_CHANGED")
        n["directory"](READBACK_ADOPTION_LEDGER.parent,0o700)
        if not os.path.lexists(READBACK_ADOPTION_LEDGER):
            READBACK_ADOPTION_LEDGER.mkdir(mode=0o700)
            n["sync_dir"](READBACK_ADOPTION_LEDGER.parent)
        n["directory"](READBACK_ADOPTION_LEDGER,0o700)
        ledger.mkdir(mode=0o700)
        n["sync_dir"](READBACK_ADOPTION_LEDGER)
        n["directory"](ledger,0o700)
        n["write"](ledger/"before-reader.py",before[0][0],0o400)
        n["write"](ledger/"before-policy.json",before[1][0],0o400)
        n["write"](ledger/"approval.json",canon({"scope":scope,
                   "scope_sha256":scope_sha,"owner_oid":owner,
                   "approved_at":stamp()}),0o400)
        try:
            cleanup_staged(policy,[before[1],after[1]])
            cleanup_staged(reader,[before[0],after[0]])
            replace_exact(policy,before[1],after[1],p["rename_noreplace"])
            replace_exact(reader,before[0],after[0],p["rename_noreplace"])
            need(snapshot(reader)==after[0] and snapshot(policy)==after[1],
                 "READBACK_ADOPTION_AFTER_IMAGE")
            p["command"](["/usr/bin/python3","-I","-B","-c",
                "import sys;sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
                "from tools import scoped_backport_coordinated_host as h;"
                "h.verify_installed_policy()"],90)
        except BaseException:
            for target,original,updated in ((reader,before[0],after[0]),
                                             (policy,before[1],after[1])):
                current=snapshot(target)
                if current==updated:
                    replace_exact(target,updated,original,p["rename_noreplace"])
                else:
                    need(current==original,"READBACK_ADOPTION_ROLLBACK_FOREIGN")
            need(snapshot(reader)==before[0] and snapshot(policy)==before[1],
                 "READBACK_ADOPTION_ROLLBACK_UNVERIFIED")
            n["write"](ledger/"result.json",canon({
                  "status":"readback_adoption_rollback_verified",
                  "scope_sha256":scope_sha}),0o400)
            raise
        n["write"](ledger/"result.json",canon({
               "status":"native_readback_adoption_verified",
               "scope_sha256":scope_sha,"source_sha":args.candidate,
               "reader_sha256":digest(after[0][0]),"policy_sha256":digest(after[1][0]),
               "provider_writes":False,"service_restarts":0}),0o400)
        print(json.dumps({"status":"native_readback_adoption_verified",
                          "scope_sha256":scope_sha,"source_sha":args.candidate,
                          "reader_sha256":digest(after[0][0]),
                          "policy_sha256":digest(after[1][0]),
                          "provider_writes":False,"service_restarts":0},sort_keys=True))



def normal_release_channel_images(before, source, reader):
    """Validate a proposed config with the already-installed shared Root parser."""
    need(before is not None and before[1:] == (0,0,0o644)
         and 0 < len(before[0]) <= 4096,
         "NORMAL_CHANNEL_ORIGINAL_CUSTODY")
    need(isinstance(source, bytes) and 0 < len(source) <= 4096,
         "NORMAL_CHANNEL_SOURCE_BOUND")
    current = reader(before[0])
    candidate = reader(source)
    need(isinstance(current,dict) and
         set(current) in ({"schema_version","production_freeze"},
                          {"schema_version","production_freeze","release_approval_channel"})
         and candidate == {"schema_version":"1.0","production_freeze":False,
                            "release_approval_channel":"legacy_oauth_owner"}
         and current["production_freeze"] is False
         and current.get("release_approval_channel","legacy_oauth_owner")
                 == "signed_teams_owner_only"
         and before[0] != source,
         "NORMAL_CHANNEL_ONLY_REVIEWED_TRANSITION")
    return image(source,0,0o644)


def normal_release_channel_owner_oid(code):
    """Only the canonical licensed Owner, never an administrator or caller flag."""
    policy=json.loads(code[OWNER_PROFILE_SOURCE])
    need(isinstance(policy,dict) and policy.get("schema_version")=="1.0"
         and policy.get("enabled") is True
         and policy.get("policy_id")=="aot-jason-owner-exact-entra-v1"
         and policy.get("approval_per_exact_action") is True
         and policy.get("microsoft_admin_jason_owner_authority") is False
         and re.fullmatch(r"[0-9a-f-]{36}",str(policy.get("jason_owner_object_id","")))
         and re.fullmatch(r"[0-9a-f-]{36}",str(policy.get("microsoft_admin_object_id","")))
         and policy["jason_owner_object_id"] != policy["microsoft_admin_object_id"],
         "NORMAL_CHANNEL_LICENSED_OWNER_POLICY")
    return policy["jason_owner_object_id"]


def normal_release_channel_health(p):
    """The existing LKG, fresh Root drift and closed breaker are independent gates."""
    state=json.loads(p["read"](MANAGER/"protected-readback/production-control-state.json",1000,0o600))
    drift=json.loads(p["read"](MANAGER/"protected-readback/production-drift.json",1000,0o600))
    when=datetime.fromisoformat(drift["observed_at"].replace("Z","+00:00"))
    seconds=(datetime.now(timezone.utc)-when).total_seconds()
    need(state["circuit_breaker"]["state"]=="closed"
         and state["circuit_breaker"]["revalidated_revision"]==LKG
         and state["last_known_good"]["manifest"]["revision"]==LKG
         and drift["status"]=="pass" and drift["problems"]==[]
         and 0 <= seconds <= 180,
         "NORMAL_CHANNEL_PROTECTED_HEALTH")
    return {"lkg":LKG,"breaker":"closed","drift":"pass"}


def normal_release_channel_installed_reader(p):
    """Read the Root-enforced setting; source/test markers cannot prove activation."""
    script=(
        "import json,sys;"
        "sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
        "from implementation.kernel.signed_owner_release_v2 import read_normal_release_approval_channel as c;"
        "from tools import scoped_backport_coordinated_host as h;"
        "h.verify_installed_policy();"
        "print(json.dumps({'channel':c()}))"
    )
    state=json.loads(p["command"](["/usr/bin/python3","-I","-B","-c",script],90))
    need(isinstance(state,dict) and set(state)=={"channel"}
         and state["channel"] in ("legacy_oauth_owner","signed_teams_owner_only"),
         "NORMAL_CHANNEL_ROOT_READBACK_INVALID")
    return state["channel"]


def normal_release_first_trust_images(code):
    """Fixed, previously Root-sealed first-trust launcher, no arbitrary path."""
    old = snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)
    need(old is not None and old[1:] == (0,0,0o444)
         and digest(old[0]) == ROOT_FIRST_TRUST_LAUNCHER_PREVIOUS_SHA256,
         "NORMAL_CHANNEL_ORIGINAL_LAUNCHER_CHANGED")
    raw = code[ROOT_FIRST_TRUST_LAUNCHER_SOURCE]
    need(isinstance(raw,bytes) and 1024 < len(raw) <= 1000000
         and digest(raw) != digest(old[0]),
         "NORMAL_CHANNEL_REVIEWED_LAUNCHER_INVALID")
    return old, image(raw,0,0o444)


def run_normal_release_channel_policy(args,n,p):
    """One exact registered deployment-JSON transition in the existing native Root path.

    Reuses current protected-main CI, the canonical licensed Entra challenge,
    the shared host locks, before/after CAS, immutable audit and bounded rollback.
    No generic Root file writer, new service, provider call or implicit release.
    """
    code=source_review(args.candidate,p,recovery=args.recover,
                       source_files=RELEASE_CHANNEL_POLICY_SOURCES,
                       operation_profile="normal-release-channel-v1")
    target=RELEASE_CHANNEL_POLICY_TARGET
    directory=RELEASE_CHANNEL_POLICY_LEDGER/args.candidate
    proof=code["implementation/kernel/signed_owner_release_v2.py"]
    shared=load(proof,REPO/"implementation/kernel/signed_owner_release_v2.py")
    verified_reader=shared["_configured_deployment"]
    candidate=code[RELEASE_CHANNEL_POLICY_SOURCE]
    expected_owner=normal_release_channel_owner_oid(code)
    if args.recover:
        approval=json.loads(p["read"](directory/"approval.json",0,0o400))
        before_raw=p["read"](directory/"before-deployment.json",0,0o400)
        before=image(before_raw,0,0o644)
        after=normal_release_channel_images(before,candidate,verified_reader)
        old_launcher_raw=p["read"](directory/"before-launcher.py",0,0o400)
        launcher_before=image(old_launcher_raw,0,0o444)
        need(digest(old_launcher_raw)==ROOT_FIRST_TRUST_LAUNCHER_PREVIOUS_SHA256,
             "NORMAL_CHANNEL_RECOVERY_ORIGINAL_LAUNCHER")
        launcher_after=image(code[ROOT_FIRST_TRUST_LAUNCHER_SOURCE],0,0o444)
        scope=approval.get("scope")
        need(isinstance(scope,dict) and scope.get("action")==RELEASE_CHANNEL_POLICY_ACTION
             and scope.get("policy",{}).get("candidate_sha")==args.candidate
             and approval.get("owner_oid")==expected_owner
             and scope.get("target")==str(target)
             and scope.get("before")==describe(before)
             and scope.get("after")==describe(after)
             and scope.get("root_launcher")=={
                 "target":str(ROOT_FIRST_TRUST_LAUNCHER_TARGET),
                 "before":describe(launcher_before),
                 "after":describe(launcher_after)}
             and approval.get("scope_sha256")==digest(canon(scope))
             and (args.scope_sha is None or args.scope_sha==approval["scope_sha256"])
             and not os.path.lexists(directory/"result.json"),
             "NORMAL_CHANNEL_RECOVERY_AUTHORITY")
        with n["locks"]():
            current=snapshot(target)
            if current==after:
                replace_exact(target,after,before,p["rename_noreplace"])
            else:
                need(current==before,"NORMAL_CHANNEL_RECOVERY_FOREIGN_BYTES")
            current_launcher=snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)
            if current_launcher==launcher_after:
                replace_exact(ROOT_FIRST_TRUST_LAUNCHER_TARGET,
                              launcher_after,launcher_before,p["rename_noreplace"])
            else:
                need(current_launcher==launcher_before,
                     "NORMAL_CHANNEL_RECOVERY_FOREIGN_LAUNCHER")
            need(snapshot(target)==before
                 and snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)==launcher_before,
                 "NORMAL_CHANNEL_RECOVERY_NOT_VERIFIED")
            need(normal_release_channel_installed_reader(p)=="signed_teams_owner_only",
                 "NORMAL_CHANNEL_RECOVERY_ROOT_READBACK")
            n["write"](directory/"result.json",canon({
                "status":"normal_release_channel_rollback_verified",
                "scope_sha256":approval["scope_sha256"],
                "provider_writes":False,"production_release_approved":False}),0o400)
        print(json.dumps({"status":"normal_release_channel_rollback_verified",
                          "scope_sha256":approval["scope_sha256"]},sort_keys=True))
        return

    need(not os.path.lexists(directory),"NORMAL_CHANNEL_ALREADY_ATTEMPTED")
    def inspect():
        before=snapshot(target)
        after=normal_release_channel_images(before,candidate,verified_reader)
        launcher_before,launcher_after=normal_release_first_trust_images(code)
        # Both independent installed native owner verifiers are identical to
        # the protected reviewed source, not substituted by this transaction.
        coordinated=snapshot(COORDINATED_NORMAL_OWNER_PROOF)
        native_proof=snapshot(NATIVE_NORMAL_OWNER_PROOF)
        policy=snapshot(COORDINATED_POLICY)
        need(coordinated==image(proof,0,0o444)
             and native_proof==image(proof,0,0o644)
             and policy is not None and policy[1:]==(0,0,0o600),
             "NORMAL_CHANNEL_INSTALLED_PROOF_CHANGED")
        pins=json.loads(policy[0]).get("file_sha256",{})
        need(pins.get("normal_owner_proof")==digest(proof),
             "NORMAL_CHANNEL_ROOT_PROOF_PIN")
        need(normal_release_channel_installed_reader(p)=="signed_teams_owner_only",
             "NORMAL_CHANNEL_BASELINE_ROOT_READBACK")
        health=normal_release_channel_health(p)
        hold=p["read"](MANAGER/"auto-promotion-incident-hold",1000,0o664)
        scope={
            "schema_version":"1.0","action":RELEASE_CHANNEL_POLICY_ACTION,
            "policy":{"candidate_sha":args.candidate,"rollback_sha":LKG},
            "target":str(target),"installation_targets":[
                str(target),str(ROOT_FIRST_TRUST_LAUNCHER_TARGET)],
            "before":describe(before),"after":describe(after),
            "root_launcher":{
                "target":str(ROOT_FIRST_TRUST_LAUNCHER_TARGET),
                "before":describe(launcher_before),
                "after":describe(launcher_after)},
            "owner_policy_sha256":digest(code[OWNER_PROFILE_SOURCE]),
            "required_owner_oid":expected_owner,
            "reviewed_source_sha256":{k:digest(v) for k,v in sorted(code.items())},
            "root_owner_proof_sha256":digest(proof),
            "coordinated_policy_sha256":digest(policy[0]),
            "incident_hold_sha256":digest(hold),
            "protected_health":health,
            "new_release_approval_channel":"legacy_oauth_owner",
            "preserve_production_freeze":False,
            "service_restarts_allowed":False,"provider_writes":False,
            "production_release_approved":False,"standing_authority":False,
            "rollback_authorized":True,
            "rollback":"Restore exact original Root deployment JSON after a bounded failed or interrupted policy activation; preserve release history, Owner evidence and incident hold.",
        }
        return scope,before,after,launcher_before,launcher_after

    with n["locks"]():
        scope,before,after,launcher_before,launcher_after=inspect()
    scope_sha=digest(canon(scope))
    if not args.apply:
        print(json.dumps({"status":"normal_release_channel_exact_preflight_passed",
                          "scope_sha256":scope_sha,"scope":scope},sort_keys=True))
        return
    need(args.scope_sha==scope_sha,"NORMAL_CHANNEL_EXACT_SCOPE_REQUIRED")
    owner=n["owner"](scope)
    need(isinstance(owner,str) and owner.lower()==expected_owner.lower(),
         "NORMAL_CHANNEL_SIGNED_OWNER_MISMATCH")
    need(source_review(args.candidate,p,source_files=RELEASE_CHANNEL_POLICY_SOURCES,
         operation_profile="normal-release-channel-v1")==code,
         "NORMAL_CHANNEL_REVIEWED_SOURCE_CHANGED")
    with n["locks"]():
        need(not os.path.lexists(directory),"NORMAL_CHANNEL_ALREADY_ATTEMPTED")
        need(inspect()==(scope,before,after,launcher_before,launcher_after),
             "NORMAL_CHANNEL_CHANGED_AFTER_OWNER")
        root=RELEASE_CHANNEL_POLICY_LEDGER
        n["directory"](root.parent,0o700)
        if not os.path.lexists(root):
            root.mkdir(mode=0o700)
            n["sync_dir"](root.parent)
        n["directory"](root,0o700)
        directory.mkdir(mode=0o700)
        n["sync_dir"](root)
        n["directory"](directory,0o700)
        n["write"](directory/"before-deployment.json",before[0],0o400)
        n["write"](directory/"before-launcher.py",launcher_before[0],0o400)
        n["write"](directory/"approval.json",canon({
            "scope":scope,"scope_sha256":scope_sha,
            "owner_oid":owner,"approved_at":stamp()}),0o400)
        mutation_attempted=False
        try:
            # The Root release reader dynamically re-opens this fixed file on
            # every approval. No service or container restart is necessary.
            need(normal_release_channel_health(p)==scope["protected_health"],
                 "NORMAL_CHANNEL_PREMUTATION_HEALTH")
            need(digest(p["read"](MANAGER/"auto-promotion-incident-hold",1000,0o664))
                 ==scope["incident_hold_sha256"],
                 "NORMAL_CHANNEL_INCIDENT_HOLD_CHANGED")
            cleanup_staged(target,[before,after])
            cleanup_staged(ROOT_FIRST_TRUST_LAUNCHER_TARGET,
                           [launcher_before,launcher_after])
            mutation_attempted=True
            replace_exact(ROOT_FIRST_TRUST_LAUNCHER_TARGET,
                          launcher_before,launcher_after,p["rename_noreplace"])
            replace_exact(target,before,after,p["rename_noreplace"])
            need(snapshot(target)==after
                 and snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)==launcher_after,
                 "NORMAL_CHANNEL_AFTER_IMAGE")
            need(normal_release_channel_installed_reader(p)=="legacy_oauth_owner",
                 "NORMAL_CHANNEL_ROOT_NOT_ENFORCING")
            need(normal_release_channel_health(p)==scope["protected_health"],
                 "NORMAL_CHANNEL_POSTMUTATION_HEALTH")
            need(digest(p["read"](MANAGER/"auto-promotion-incident-hold",1000,0o664))
                 ==scope["incident_hold_sha256"],"NORMAL_CHANNEL_POSTMUTATION_HOLD")
        except BaseException:
            if mutation_attempted:
                current=snapshot(target)
                if current==after:
                    replace_exact(target,after,before,p["rename_noreplace"])
                else:
                    need(current==before,"NORMAL_CHANNEL_FOREIGN_ROLLBACK_BYTES")
                current_launcher=snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)
                if current_launcher==launcher_after:
                    replace_exact(ROOT_FIRST_TRUST_LAUNCHER_TARGET,
                                  launcher_after,launcher_before,p["rename_noreplace"])
                else:
                    need(current_launcher==launcher_before,
                         "NORMAL_CHANNEL_FOREIGN_LAUNCHER_ROLLBACK")
                need(snapshot(target)==before
                     and snapshot(ROOT_FIRST_TRUST_LAUNCHER_TARGET)==launcher_before,
                     "NORMAL_CHANNEL_ROLLBACK_MISMATCH")
                need(normal_release_channel_installed_reader(p)=="signed_teams_owner_only",
                     "NORMAL_CHANNEL_ROLLBACK_ROOT_READBACK")
                n["write"](directory/"result.json",canon({
                    "status":"normal_release_channel_rollback_verified",
                    "scope_sha256":scope_sha,
                    "provider_writes":False,"production_release_approved":False}),0o400)
            raise
        n["write"](directory/"result.json",canon({
            "status":"normal_release_channel_activated_verified",
            "scope_sha256":scope_sha,"source_sha":args.candidate,
            "before_sha256":digest(before[0]),"after_sha256":digest(after[0]),
            "before_launcher_sha256":digest(launcher_before[0]),
            "after_launcher_sha256":digest(launcher_after[0]),
            "provider_writes":False,"production_release_approved":False,
            "service_restarts":0}),0o400)
        print(json.dumps({"status":"normal_release_channel_activated_verified",
                          "scope_sha256":scope_sha,"source_sha":args.candidate,
                          "provider_writes":False,"service_restarts":0},sort_keys=True))



def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--candidate", required=True)
    cli.add_argument("--retire-engineering", action="store_true")
    successor = cli.add_mutually_exclusive_group()
    successor.add_argument("--pipeline-successor",action="store_true")
    successor.add_argument("--todo-conflict-successor",action="store_true")
    successor.add_argument("--release-retry-successor",action="store_true")
    successor.add_argument("--source-integration-successor",action="store_true")
    successor.add_argument("--closed-loop-successor",action="store_true")
    successor.add_argument("--breaker-custody-successor",action="store_true")
    successor.add_argument("--watchdog-recovery-successor",action="store_true")
    successor.add_argument("--normal-manager-successor",action="store_true")
    successor.add_argument("--post-retirement-manager-successor",action="store_true")
    successor.add_argument("--reviewed-worker-successor",action="store_true")
    successor.add_argument("--retired-manager-refresh",action="store_true")
    successor.add_argument("--native-readback-adoption",action="store_true")
    successor.add_argument("--normal-release-channel",action="store_true")
    successor.add_argument("--rollback-retention",action="store_true")
    successor.add_argument("--rollback-retention-scheduler",action="store_true")
    successor.add_argument("--rollback-retention-maintenance",action="store_true")
    cli.add_argument("--release-id")
    cli.add_argument("--retained-sibling-successor",action="store_true")
    cli.add_argument("--retention-resume-source")
    capacity = cli.add_mutually_exclusive_group()
    capacity.add_argument("--reserve-capacity", action="store_true")
    capacity.add_argument("--assess-capacity", action="store_true")
    capacity.add_argument("--reconcile-capacity-binding", action="store_true")
    capacity.add_argument("--reconcile-failed-retention-source")
    cli.add_argument("--reservation-source")
    cli.add_argument("--recover-binding-fault", action="store_true")
    cli.add_argument("--retire-production-freeze",action="store_true")
    cli.add_argument("--retry-retirement",action="store_true")
    choice=cli.add_mutually_exclusive_group()
    choice.add_argument("--apply", action="store_true")
    choice.add_argument("--recover",action="store_true")
    choice.add_argument("--resume",action="store_true")
    choice.add_argument("--verify-activation",action="store_true")
    choice.add_argument("--activate-retirement",action="store_true")
    choice.add_argument("--recover-retirement",action="store_true")
    choice.add_argument("--restore-failed-activation",action="store_true")
    cli.add_argument("--scope-sha")
    a = cli.parse_args()
    need(a.retention_resume_source is None or
         (a.rollback_retention and a.resume and a.retained_sibling_successor
          and re.fullmatch(r"[0-9a-f]{40}",a.retention_resume_source)
          and a.retention_resume_source!=a.candidate
          and not (a.reserve_capacity or a.assess_capacity or a.reconcile_capacity_binding
                   or a.reconcile_failed_retention_source)),
         "RETENTION_RECOVERY_EXACT_OLD_APPROVAL_ONLY")
    need(not a.retained_sibling_successor or (a.rollback_retention
         and a.release_id is not None
         and not (a.reserve_capacity or a.assess_capacity or a.reconcile_capacity_binding
                  or a.recover)),
         "HISTORICAL_SUCCESSOR_EXACT_RETENTION_PROFILE_ONLY")
    need(not (a.retire_production_freeze or a.activate_retirement or a.recover_retirement)
         or a.normal_manager_successor,"NORMAL_RETIREMENT_REQUIRES_NORMAL_SUCCESSOR")
    need(not a.retry_retirement or (a.normal_manager_successor and a.retire_production_freeze
         and not (a.resume or a.recover or a.verify_activation or a.restore_failed_activation)),
         "FINAL_RETRY_REQUIRES_EXACT_RETIREMENT_CONTEXT")
    need(not (a.reserve_capacity or a.assess_capacity or a.reconcile_capacity_binding
         or a.reconcile_failed_retention_source) or a.rollback_retention,
         "CAPACITY_REQUIRES_RETENTION_PROFILE")
    need((a.reservation_source is not None)==a.reconcile_capacity_binding,"CAPACITY_BINDING_SOURCE_REQUIRED")
    need(not a.recover_binding_fault or a.reconcile_capacity_binding,"BINDING_FAULT_REQUIRES_RECONCILIATION")
    need(not a.assess_capacity or not (a.apply or a.resume or a.scope_sha), "CAPACITY_ASSESSMENT_READ_ONLY")
    need(not a.reconcile_failed_retention_source or not (
         a.apply or a.resume or a.scope_sha or a.recover or a.verify_activation
         or a.activate_retirement or a.recover_retirement or a.restore_failed_activation),
         "FAILED_RETENTION_RECONCILIATION_NO_REMOVAL")
    n,p = native()
    if a.rollback_retention_maintenance:
        need(a.release_id is None and not any((
             a.retained_sibling_successor, a.retention_resume_source is not None,
             a.reserve_capacity, a.assess_capacity, a.reconcile_capacity_binding,
             a.reconcile_failed_retention_source is not None, a.recover_binding_fault,
             a.retire_production_freeze, a.retry_retirement, a.recover,
             a.verify_activation, a.activate_retirement, a.recover_retirement,
             a.restore_failed_activation, a.reservation_source is not None
        )) and bool(a.scope_sha) == bool(a.apply or a.resume),
             "ROLLBACK_MAINTENANCE_EXACT_ACTION_ONLY")
        code = source_review(a.candidate, p, source_files=RETENTION_MAINTENANCE_SOURCE_FILES,
                             operation_profile="rollback-retention-maintenance-v1")
        planner = load(code["tools/rollback_retention_plan.py"],
                       REPO/"tools/rollback_retention_plan.py")
        runner = load(code["tools/rollback_retention_native.py"],
                      REPO/"tools/rollback_retention_native.py")
        runner["run_independent_rollback_maintenance"](a,n,p,code,planner)
        return
    if a.normal_release_channel:
        need(not any((a.retire_engineering,a.retire_production_freeze,
            a.rollback_retention,a.rollback_retention_scheduler,a.retry_retirement,
            a.retained_sibling_successor,a.retention_resume_source is not None,
            a.reserve_capacity,a.assess_capacity,a.reconcile_capacity_binding,
            a.reconcile_failed_retention_source is not None,a.recover_binding_fault,
            a.release_id is not None,a.reservation_source is not None,
            a.resume,a.verify_activation,a.activate_retirement,
            a.recover_retirement,a.restore_failed_activation)),
            "NORMAL_RELEASE_CHANNEL_MIXED_ACTION")
        run_normal_release_channel_policy(a,n,p)
        return
    if a.native_readback_adoption:
        need(not any((a.rollback_retention,a.rollback_retention_scheduler,
                      a.retire_engineering,a.retire_production_freeze,
                      a.retry_retirement,a.resume,a.recover_binding_fault,
                      a.verify_activation,a.activate_retirement,
                      a.recover_retirement,a.restore_failed_activation,
                      a.release_id is not None,a.reservation_source is not None,
                      a.assess_capacity,a.reserve_capacity,a.reconcile_capacity_binding,
                      a.reconcile_failed_retention_source is not None,
                      a.scope_sha is not None and not a.apply)),
             "READBACK_ADOPTION_MIXED_ACTION")
        run_native_readback_adoption(a,n,p)
        return
    if a.retired_manager_refresh:
        need(not any((a.retire_engineering,a.rollback_retention,a.rollback_retention_scheduler,
                      a.retire_production_freeze,a.retry_retirement,a.activate_retirement,
                      a.recover_retirement,a.restore_failed_activation,
                      a.reconcile_capacity_binding,a.reconcile_failed_retention_source,
                      a.assess_capacity,a.reserve_capacity,a.recover_binding_fault,
                      a.release_id is not None,a.reservation_source is not None,
                      a.scope_sha is not None and not a.apply,
                      a.resume,a.verify_activation)),
             "RETIRED_MANAGER_REFRESH_MIXED_ACTION")
        advance = os.path.lexists(RETIRED_MANAGER_REFRESH)
        code=source_review(a.candidate,p,recovery=a.recover,
                           source_files=(RETIRED_MANAGER_ADVANCE_SOURCES if advance
                                         else RETIRED_MANAGER_REFRESH_SOURCES),
                           operation_profile=("retired-manager-advance-v2" if advance
                                              else "retired-manager-refresh-v1"))
        # Existing accepted first refresh is immutable. Subsequent exact
        # versions use the same native transaction with chained Root receipts.
        adapter=(RetiredManagerAdvance if advance
                 else RetiredManagerRefresh)(a.candidate,n,p,code)
        if a.recover:
            print(json.dumps(adapter.recover(),sort_keys=True))
            return
        with n["locks"]():
            reviewed=adapter.inspect_refresh()
        sha=digest(canon(reviewed))
        if not a.apply:
            print(json.dumps({"status":"retired_manager_exact_preflight_passed",
                              "scope_sha256":sha,"scope":reviewed},sort_keys=True))
            return
        need(a.scope_sha==sha,"RETIRED_MANAGER_REFRESH_EXACT_SCOPE_REQUIRED")
        print(json.dumps(adapter.apply_refresh(reviewed,sha),sort_keys=True))
        return
    if a.retire_engineering:
        need(not any((a.pipeline_successor,a.todo_conflict_successor,a.release_retry_successor,
                      a.source_integration_successor,a.closed_loop_successor,
                      a.breaker_custody_successor,a.watchdog_recovery_successor,
                      a.normal_manager_successor,a.post_retirement_manager_successor,
                      a.reviewed_worker_successor,a.rollback_retention,
                      a.rollback_retention_scheduler,a.resume,
                      a.verify_activation,a.activate_retirement,a.recover_retirement,
                      a.restore_failed_activation,a.retire_production_freeze,
                      a.retry_retirement,a.release_id is not None)),
             "RETIREMENT_MIXED_ACTION_DENIED")
        need(not a.recover or not (a.apply or a.scope_sha),
             "RETIREMENT_RECOVERY_ONLY")
        code=source_review(a.candidate,p,recovery=a.recover,
                           source_files=RETIRE_SOURCE_FILES,
                           operation_profile="engineering-retirement-v1")
        adapter=EngineeringRetirement(a.candidate,n,p,code)
        if a.recover:
            print(json.dumps(adapter.recover_retirement(),sort_keys=True))
            return
        with n["locks"]():
            plan=adapter.inspect_retirement()
        sha=digest(canon(plan))
        if not a.apply:
            print(json.dumps({"status":"exact_engineering_retirement_preflight_passed",
                              "scope_sha256":sha,"scope":plan},sort_keys=True))
            return
        print(json.dumps(adapter.execute_retirement(a.scope_sha),sort_keys=True))
        return
    if a.rollback_retention_scheduler:
        need(a.release_id is not None and not (a.retire_production_freeze
             or a.retry_retirement or a.recover or a.verify_activation
             or a.activate_retirement or a.recover_retirement or a.restore_failed_activation),
             "RETENTION_SCHEDULER_TYPED_OPERATION_ONLY")
        def reviewed_scheduler_source(*, inflight=False):
            return source_review(a.candidate,p,source_files=RETENTION_SCHEDULER_SOURCE_FILES,
                                 operation_profile="rollback-retention-scheduler-v1",
                                 inflight_continuation=inflight)
        code=reviewed_scheduler_source(inflight=a.resume)
        planner=load(code["tools/rollback_retention_plan.py"],REPO/"tools/rollback_retention_plan.py")
        retention=load(code["tools/rollback_retention_native.py"],REPO/"tools/rollback_retention_native.py")
        runner=load(code["tools/rollback_retention_schedule_install.py"],REPO/"tools/rollback_retention_schedule_install.py")
        pending=load(code["tools/production_freeze_retirement.py"],REPO/"tools/production_freeze_retirement.py")
        class SchedulerReadback:pass
        wait=SchedulerReadback()
        wait.p=p;wait.command=p["command"]
        wait.systemctl=lambda args:p["command"](["/usr/bin/systemctl",*args],90)
        runner["run_action"](a,n,p,code,planner,pending["check_pending"],
            lambda:reviewed_scheduler_source(inflight=True),
            lambda:PipelineSuccessor.wait_for_fresh_pipeline_readback(wait),
            globals(),retention)
        return
    if a.rollback_retention:
        need(a.release_id is not None and not (a.retire_production_freeze
             or a.retry_retirement or a.recover or a.verify_activation
             or a.activate_retirement or a.recover_retirement or a.restore_failed_activation),
             "RETENTION_TYPED_OPERATION_ONLY")
        def reviewed_retention_source(*, inflight=False):
            return source_review(a.candidate,p,source_files=RETENTION_SOURCE_FILES,
                                 operation_profile="rollback-retention-v1",
                                 inflight_continuation=inflight)
        code=reviewed_retention_source(inflight=a.resume)
        planner=load(code["tools/rollback_retention_plan.py"],REPO/"tools/rollback_retention_plan.py")
        runner=load(code["tools/rollback_retention_native.py"],REPO/"tools/rollback_retention_native.py")
        pending=load(code["tools/production_freeze_retirement.py"],REPO/"tools/production_freeze_retirement.py")
        # Reuse the existing readback wait; it never refreshes, waives or
        # rewrites native health or accepts synthetic production evidence.
        class RetentionReadback:
            pass
        wait=RetentionReadback()
        wait.p=p
        wait.command=p["command"]
        wait.systemctl=lambda args: p["command"](["/usr/bin/systemctl",*args],90)
        def recover_capacity_binding():
            wait.systemctl(["start","jason-scoped-backport-recovery.service"])
            PipelineSuccessor.native_revalidation(wait)
        runner["run_action"](a,n,p,code,planner,pending["check_pending"],
                             lambda:reviewed_retention_source(inflight=True),
                             lambda:PipelineSuccessor.wait_for_fresh_pipeline_readback(wait),
                             replace_policy=lambda before,after: replace_exact(
                                 POLICY,image(before,0,0o600),image(after,0,0o600),p["rename_noreplace"]),
                             cleanup_policy=lambda before,after: cleanup_staged(
                                 POLICY,[image(before,0,0o600),image(after,0,0o600)]),
                             replace_binding=lambda before,after: replace_exact(
                                 POST_RETIREMENT_POLICY,image(before,0,0o600),image(after,0,0o600),p["rename_noreplace"]),
                             cleanup_binding=lambda before,after: cleanup_staged(
                                 POST_RETIREMENT_POLICY,[image(before,0,0o600),image(after,0,0o600)]),
                             recover_native=recover_capacity_binding,reporter_pins=DRIFT_REPORTER_PINS)
        return
    need(a.release_id is None,"RELEASE_ID_REQUIRES_RETENTION_PROFILE")
    if (a.pipeline_successor or a.todo_conflict_successor or a.release_retry_successor
            or a.source_integration_successor or a.closed_loop_successor or a.breaker_custody_successor
            or a.watchdog_recovery_successor or a.normal_manager_successor
            or a.post_retirement_manager_successor or a.reviewed_worker_successor):
        need(not a.resume,"PIPELINE_RESUME_REQUIRES_VERIFIED_TRANSACTION")
        if a.reviewed_worker_successor:
            predecessor,files,supporting=REVIEWED_WORKER_BASELINE,REVIEWED_WORKER_SCOPE_FILES,REVIEWED_WORKER_SUPPORTING_FILES
        elif a.post_retirement_manager_successor:
            predecessor,files,supporting=POST_RETIREMENT_MANAGER_BASELINE,POST_RETIREMENT_SCOPE_FILES,POST_RETIREMENT_SUPPORTING_FILES
        elif a.normal_manager_successor:
            predecessor,files,supporting=NORMAL_MANAGER_BASELINE,NORMAL_MANAGER_SCOPE_FILES,NORMAL_MANAGER_SUPPORTING_FILES
        elif a.watchdog_recovery_successor:
            predecessor,files,supporting=WATCHDOG_RECOVERY_BASELINE,WATCHDOG_RECOVERY_SCOPE_FILES,WATCHDOG_RECOVERY_SUPPORTING_FILES
        elif a.breaker_custody_successor:
            predecessor,files,supporting=BREAKER_CUSTODY_BASELINE,BREAKER_CUSTODY_SCOPE_FILES,BREAKER_CUSTODY_SUPPORTING_FILES
        elif a.closed_loop_successor:
            predecessor,files,supporting=CLOSED_LOOP_BASELINE,CLOSED_LOOP_SCOPE_FILES,CLOSED_LOOP_SUPPORTING_FILES
        elif a.source_integration_successor:
            predecessor,files,supporting=SOURCE_INTEGRATION_BASELINE,SOURCE_INTEGRATION_SCOPE_FILES,SOURCE_INTEGRATION_SUPPORTING_FILES
        elif a.release_retry_successor:
            predecessor,files,supporting=RELEASE_RETRY_BASELINE,RELEASE_RETRY_SCOPE_FILES,RELEASE_RETRY_SUPPORTING_FILES
        elif a.todo_conflict_successor:
            predecessor,files,supporting=TODO_CONFLICT_BASELINE,TODO_CONFLICT_SCOPE_FILES,TODO_CONFLICT_SUPPORTING_FILES
        else:
            predecessor,files,supporting=PIPELINE_BASELINE,PIPELINE_SCOPE_FILES,frozenset()
        code = source_review(a.candidate,p,recovery=a.recover or a.verify_activation or a.restore_failed_activation
                             or a.recover_retirement,
                             baseline=predecessor,source_files=files,supporting_files=supporting)
        if a.retry_retirement:
            adapter = FinalRetirementRetry(a.candidate,n,p,code)
            if a.activate_retirement or a.recover_retirement:
                if not a.recover_retirement:
                    adapter.wait_for_fresh_pipeline_readback()
                print(json.dumps(adapter.retirement_helper()["activate"](
                    adapter,globals(),recover=a.recover_retirement),sort_keys=True))
                return
            adapter.wait_for_fresh_pipeline_readback()
            with n["locks"]():
                plan=adapter.inspect_final_retry()
            exact=adapter.owner_scope(plan)
            sha=digest(canon(exact))
            if not a.apply:
                print(json.dumps({"status":"exact_final_retirement_retry_preflight_passed",
                                  "scope_sha256":sha,"scope":exact},sort_keys=True))
                return
            print(json.dumps(adapter.apply_final_retry(plan,a.scope_sha),sort_keys=True))
            return
        adapter = PipelineSuccessor(a.candidate,n,p,code,predecessor=predecessor)
        adapter.retirement_requested=a.retire_production_freeze
        if a.activate_retirement or a.recover_retirement:
            print(json.dumps(adapter.retirement_helper()["activate"](
                adapter,globals(),recover=a.recover_retirement),sort_keys=True))
            return
        if a.verify_activation:
            if not adapter.verify_activation(): raise SystemExit(2)
            return
        if a.restore_failed_activation:
            adapter.restore_failed_activation_pause()
            return
        if a.recover:
            adapter.recover()
            return
        if a.retire_production_freeze or a.post_retirement_manager_successor:
            adapter.wait_for_fresh_pipeline_readback()
        with n["locks"](): plan,_,_=adapter.inspect()
        pipeline_scope_sha(plan)
        exact = adapter.owner_scope(plan)
        sha=digest(canon(exact))
        if not a.apply:
            print(json.dumps({"status":"exact_native_pipeline_successor_preflight_passed",
                              "scope_sha256":sha,"scope":exact},sort_keys=True))
            return
        adapter.apply(plan,a.scope_sha)
        return
    code = source_review(a.candidate,p,recovery=a.recover or a.resume or a.verify_activation or a.restore_failed_activation)
    adapter = NativeAdapter(a.candidate,n,p,code)
    if a.verify_activation:
        if not adapter.verify_activation():
            raise SystemExit(2)
        return
    if a.restore_failed_activation:
        adapter.restore_failed_activation_pause()
        return
    if a.recover:
        adapter.recover()
        print("ENGINEERING_MANAGER_EXACT_ROLLBACK_VERIFIED")
        return
    if a.resume:
        adapter.resume_verified_cutover()
        print("ENGINEERING_MANAGER_RESUMED_PENDING_SCHEDULED_ACCEPTANCE")
        return
    with n["locks"]():
        plan,_,_ = adapter.inspect()
    sha = adapter.t["verify_plan"](plan)
    if not a.apply:
        print(json.dumps({"status":"exact_native_manager_migration_preflight_passed","scope_sha256":sha,
                          "scope":plan},sort_keys=True))
        return
    need(a.scope_sha == sha,"EXACT_REVIEWED_SCOPE_REQUIRED")
    adapter.plan = plan
    adapter.actor = n["owner"](plan)
    try:
        adapter.t["migrate"](adapter,plan,sha)
    finally:
        adapter.release_lock()
    print("ENGINEERING_MANAGER_CUTOVER_VERIFIED_PAUSED",flush=True)
    adapter.resume_verified_cutover()
    print("ENGINEERING_MANAGER_RESUMED_PENDING_SCHEDULED_ACCEPTANCE")


if __name__ == "__main__":
    try: main()
    except Exception as exc: raise SystemExit("DENIED:"+type(exc).__name__+":"+str(exc)[:500])
