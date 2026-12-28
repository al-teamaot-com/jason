"""One-use exact administrator-run transaction candidate; no self-admission.

Independently review and seal the exact source closure in the fixed Root path
before executing. A local administrator must authenticate, personally post the
exact decision as the regular Owner in the existing Teams approval chat, and
supply an existing authorized delegated Graph read token and message locator. This module cannot enroll
its own source or substitute its audit record for a native signed receipt.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

from . import owner_objective_admin_live_review as review
from .owner_objective_admin_admission_contract import Scope, execute_trial, recover_trial, require
from .owner_objective_admin_teams_handoff import TeamsScope
from .owner_objective_admin_native_host import ExactAdministrativeHost, administrative_record_paths
from .owner_objective_admin_local_transport import _actual_session


# Exact read-only Root observation supplied by the designated local administrator.
EXPECTED_SCOPE = "40d4328c2039fca60a519cb8e22f1478b42431ec96aa27668de6238895e82b84"
OWNER_CHAT = "19:bee80bdc-ffb0-4c50-b453-c09d4d411f5f_c94301b7-7194-46ab-aab7-94f9366f51a9@unq.gbl.spaces"
LOCAL_ADMIN = "al"
MAX_WINDOW = 900
SEALED_ROOT = Path("/usr/local/lib/jason/owner-objective/admin-admission")
MODULES = frozenset("tools/owner_objective_admin_" + name + ".py" for name in (
    "admission_contract", "live_review", "teams_handoff", "local_transport", "native_host", "local_runner"))


def verify_external_custody():
    """Check fixed filesystem custody, never establish independent admission.

    The designated administrator must independently verify the exact reviewed
    source inventory/hash and admission BEFORE the interpreter imports this
    closure. This function only detects subsequent wrong path/mode/inventory.
    """
    require(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
            "ISOLATED_ADMIN_RUNNER")
    require(Path(__file__) == SEALED_ROOT / "tools/owner_objective_admin_local_runner.py",
            "FIXED_INDEPENDENTLY_SEALED_ROOT")
    review.root_directory(SEALED_ROOT)
    review.root_directory(SEALED_ROOT / "tools")
    entries = list(SEALED_ROOT.rglob("*"))
    require({str(x.relative_to(SEALED_ROOT)) for x in entries} == MODULES | {"tools"}
            and not any(x.is_symlink() for x in entries)
            and {str(x.relative_to(SEALED_ROOT)) for x in entries if x.is_file()} == MODULES
            and {str(x.relative_to(SEALED_ROOT)) for x in entries if x.is_dir()} == {"tools"},
            "EXACT_ADMIN_CLOSURE_INVENTORY")
    for name in MODULES:
        review.read_root(SEALED_ROOT / name, 0o444)


def build_fresh_scope(summary, material, now):
    """Pure reconstruction of the exact observed packet, not decision authority."""
    packet = Scope(**material).validate()
    require(summary["status"] == "read_only_live_review"
            and summary["execution_eligible"] is False
            and summary["authority_created"] is False
            and summary["administrative_scope_sha256"] == packet.fingerprint == EXPECTED_SCOPE,
            "EXACT_OBSERVED_PACKET_CHANGED")
    require(type(now) is int, "ADMIN_WINDOW_TIME")
    return TeamsScope(packet, packet.tenant, OWNER_CHAT, LOCAL_ADMIN, now, now + MAX_WINDOW).validate()


def restore_original_scope(record):
    """Reconstruct only the exact originally retained administrative material.

    The caller must read the fixed Root-custodied record. The Host revalidates
    the actual record, original decision, custody and gates under both locks.
    """
    require(record["authority_kind"] == "independent_administrative_teams_readback"
            and record["record_version"] == 1, "EXACT_ORIGINAL_RECORD_KIND")
    material = dict(record["packet"])
    for name in ("before_pins", "after_pins"):
        material[name] = material[name].encode("utf-8")
    scope = Scope(**material).validate()
    handoff = record["handoff"]
    require(scope.fingerprint == EXPECTED_SCOPE and handoff["conversation_id"] == OWNER_CHAT
            and handoff["designated_local_admin"] == LOCAL_ADMIN, "EXACT_ORIGINAL_HANDOFF")
    teams = TeamsScope(scope, handoff["actual_tenant"], OWNER_CHAT, LOCAL_ADMIN,
                       handoff["decision_opened_at"], handoff["decision_expires_at"]).validate()
    require(teams.decision_fingerprint == handoff["handoff_sha256"]
            and teams.decision_expires_at - teams.decision_opened_at == MAX_WINDOW,
            "EXACT_ORIGINAL_HANDOFF_WINDOW")
    return teams


def _local_ready(teams, *, fresh):
    fd = os.open("/dev/tty", os.O_RDWR | os.O_CLOEXEC | os.O_NOCTTY)
    try:
        session = _actual_session(teams, fd)
        if fresh:
            with os.fdopen(os.dup(fd), "w", encoding="utf-8", buffering=1) as writer, \
                 os.fdopen(os.dup(fd), "r", encoding="utf-8") as reader:
                writer.write("Exact protected Root final-generation admission only.\n"
                             "Post this exact message PERSONALLY in the existing Jason Approval Bot Teams chat.\n"
                             "Have the original message ID and existing authorized Microsoft Graph delegated read token ready.\n"
                             + teams.decision_text + "\n"
                             "Type READY only when the message and authorized token are available; READY is NOT approval: ")
                writer.flush()
                require(reader.readline(16) == "READY\n", "ADMIN_DIRECT_READBACK_NOT_READY")
            require(_actual_session(teams, fd) == session
                    and int(time.time()) < teams.decision_expires_at, "ADMIN_SESSION_OR_WINDOW_CHANGED")
    finally:
        os.close(fd)


def run_fresh():
    """Fixed candidate entrypoint; external independent source admission mandatory."""
    verify_external_custody()
    intent_path, terminal_path = administrative_record_paths()
    require(not os.path.lexists(intent_path) and not os.path.lexists(terminal_path), "ADMIN_USE_ALREADY_CONSUMED")
    summary, material = review.inspect_packet()
    teams = build_fresh_scope(summary, material, int(time.time()))
    _local_ready(teams, fresh=True)
    # The exact host re-observes scope and gates under both shared locks before
    # actual administrative readback, durable intent and any protected effect.
    status = execute_trial(ExactAdministrativeHost(teams), teams.packet)
    return {"status": status, "administrative_scope_sha256": teams.packet.fingerprint,
            "native_receipt_issued": False, "provider_writes": False}


def run_recovery():
    """Fixed cold recovery: original retained intent only, never new approval."""
    verify_external_custody()
    intent_path, _ = administrative_record_paths()
    teams = restore_original_scope(json.loads(review.read_root(intent_path, 0o400)))
    _local_ready(teams, fresh=False)
    status = recover_trial(ExactAdministrativeHost(teams), teams.packet)
    return {"status": status, "administrative_scope_sha256": teams.packet.fingerprint,
            "native_receipt_issued": False, "provider_writes": False}
