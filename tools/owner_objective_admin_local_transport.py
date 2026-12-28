"""Candidate for an accountable local administrator's direct Teams readback.

This is the PMv3 administrator-attested model, NOT a Microsoft token verifier.
The designated human must independently retrieve the original message in their
existing authorized Microsoft session, then attest the actual observation in
the separately enrolled fixed Root executor. A tty/audit identity alone, a
connector transcript, a general chat approval, or a copied JSON file is not
authorization. This source has no CLI, enrollment or standing privilege.
"""
from __future__ import annotations

import os
import pwd
import stat
import sys
import time

from .owner_objective_admin_admission_contract import require
from .owner_objective_admin_teams_handoff import AdministrativeReadback, TeamsScope


ATTESTATION = ("I personally retrieved the original message directly in the authorized "
               "Microsoft Teams session and verified its actual identity, metadata and text.")
_UNSET = 4294967295


def validate_session_evidence(scope: TeamsScope, evidence: AdministrativeReadback):
    """Validate retained fields after the independently sealed transport/custody.

    This does not authenticate provider bytes or an arbitrary caller. The real
    admitted executor must have performed the audited local capture below.
    """
    account = pwd.getpwnam(scope.designated_local_admin)
    require(account.pw_name == scope.designated_local_admin
            and evidence.observed_by_local_admin == account.pw_name
            and type(evidence.local_uid) is int
            and 0 < evidence.local_uid < _UNSET
            and evidence.local_uid == account.pw_uid
            and type(evidence.local_audit_session) is int
            and 0 < evidence.local_audit_session < _UNSET
            and evidence.local_terminal == "/dev/tty"
            and evidence.direct_readback_attestation == ATTESTATION,
            "EXACT_ADMIN_AUDIT_ATTESTATION")
    return evidence


def _audit_number(name: str) -> int:
    # Fixed kernel audit files; no SUDO_USER, USER, env, or stdin identity.
    require(name in ("loginuid", "sessionid"), "FIXED_KERNEL_AUDIT_FIELD")
    fd = os.open("/proc/self/" + name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        raw = os.read(fd, 32)
        require(raw.strip().isdigit(), "KERNEL_AUDIT_NUMBER")
        return int(raw)
    finally:
        os.close(fd)


def _actual_session(scope: TeamsScope, tty: int):
    require(os.geteuid() == 0 and sys.flags.isolated and sys.dont_write_bytecode,
            "ISOLATED_ADMIN_EXECUTOR")
    account = pwd.getpwnam(scope.designated_local_admin)
    uid, session = _audit_number("loginuid"), _audit_number("sessionid")
    require(account.pw_name == scope.designated_local_admin
            and uid == account.pw_uid and 0 < uid < _UNSET
            and 0 < session < _UNSET, "EXACT_LOCAL_ADMIN_AUDIT_SESSION")
    require(stat.S_ISCHR(os.fstat(tty).st_mode) and os.isatty(tty)
            and os.tcgetpgrp(tty) == os.getpgrp(), "FOREGROUND_ADMIN_TERMINAL")
    return uid, session


class LocalAdministratorTransport:
    """Fixed interactive accountable administrator transport; not self-admitting.

    The independent enrollment must bind the reviewed executable and require
    actual authenticated administrator use, not automation of the console.
    No Microsoft credentials are requested or retained. No arbitrary input file
    or redirected stdin is read. This is administrator attestation, never
    cryptographic verification of a Teams message by the host itself.
    """
    def observe_direct(self, scope: TeamsScope) -> AdministrativeReadback:
        scope.validate()
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
        try:
            uid, session = _actual_session(scope, fd)
            with os.fdopen(os.dup(fd), "r", encoding="utf-8", errors="strict") as reader, \
                 os.fdopen(os.dup(fd), "w", encoding="utf-8", errors="strict", buffering=1) as writer:
                def field(label):
                    writer.write(label + ": "); writer.flush()
                    raw = reader.readline(4097)
                    require(0 < len(raw) <= 4096 and raw.endswith("\n"),
                            "ADMIN_ATTESTATION_FIELD")
                    return raw.removesuffix("\n")

                writer.write("Independently retrieve the ORIGINAL Microsoft Teams message in your\n"
                             "existing authorized session. Do not use a pasted connector result or\n"
                             "another person's summary. Enter the actual observed metadata.\n"
                             "Use NONE only for an actually absent optional provider field.\n")
                tenant = field("Actual Microsoft tenant ID")
                conversation = field("Actual conversation ID")
                message = field("Actual provider message ID")
                author = field("Actual Microsoft author object ID")
                application = field("Actual author application ID or NONE")
                body = field("Exact original message text")
                created = field("Actual creation timestamp with timezone")
                edited = field("Actual edit timestamp or NONE")
                deleted = field("Actual deletion timestamp or NONE")
                writer.write("Only attest if the independent direct readback occurred.\n"
                             + ATTESTATION + "\n")
                attested = field("Type the complete attestation above")
            require(_actual_session(scope, fd) == (uid, session),
                    "ADMIN_AUDIT_SESSION_CHANGED")
            evidence = AdministrativeReadback(
                tenant, conversation, scope.designated_local_admin, message,
                author, None if application == "NONE" else application, body,
                created, None if edited == "NONE" else edited,
                None if deleted == "NONE" else deleted, int(time.time()),
                uid, session, "/dev/tty", attested)
            return validate_session_evidence(scope, evidence)
        finally:
            os.close(fd)
