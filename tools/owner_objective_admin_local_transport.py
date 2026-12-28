"""Direct Microsoft Graph readback in the independently admitted Root executor.

The local administrator supplies only a message locator and an existing,
authorized short-lived delegated Graph token. Neither console transcription nor
a caller-supplied message is accepted. Microsoft authenticates the token;
the fixed HTTPS API supplies the original message. No token is persisted.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import http.client
import json
import os
import re
import ssl
import termios
from urllib.parse import quote
import pwd
import stat
import sys
import time

from .owner_objective_admin_admission_contract import Intent, Scope, canonical, digest, require
from .owner_objective_admin_teams_handoff import AdministrativeReadback, TeamsScope


ATTESTATION = "direct_microsoft_graph_https_readback_v1"
_UNSET = 4294967295


def validate_session_evidence(scope: TeamsScope, evidence: AdministrativeReadback):
    """Validate retained fields after the independently sealed transport/custody.

    The source-reviewed, independently admitted executor must have performed
    the actual Microsoft-authenticated HTTPS read below.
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


def _actual_session(scope, tty: int):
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


def _graph_get(path: str, token: str):
    # Direct TLS only: no environment proxies, redirects, alternate hosts,
    # caller-supplied CA, response logging, or token persistence.
    require(path.startswith("/v1.0/") and re.fullmatch(r"[!-~]{20,16384}", token),
            "GRAPH_READBACK_REQUEST")
    connection = http.client.HTTPSConnection(
        "graph.microsoft.com", timeout=15,
        context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt"))
    try:
        connection.request("GET", path, headers={"Authorization": "Bearer "+token,
                                                "Accept": "application/json"})
        response = connection.getresponse()
        require(response.status == 200, "GRAPH_READBACK_HTTP_DENIED")
        body = response.read(262145)
        require(len(body) <= 262144, "GRAPH_READBACK_SIZE")
        result = json.loads(body)
        require(type(result) is dict, "GRAPH_READBACK_JSON")
        return result
    except (OSError, http.client.HTTPException, ValueError):
        require(False, "GRAPH_READBACK_TRANSPORT")
    finally:
        connection.close()


def _exact_message_text(body, expected):
    require(type(body) is dict and type(body.get("content")) is str,
            "GRAPH_MESSAGE_BODY")
    text = body["content"]
    kind = body.get("contentType")
    if kind == "html":
        # Accept only exact text with simple balanced, attribute-free Teams
        # wrappers; no hidden markup, images, mentions, entities or scripts.
        for _ in range(8):
            match = re.fullmatch(r"<(div|p|span)>(.*)</\1>", text, re.DOTALL)
            if not match:
                break
            text = match.group(2)
    require(kind in ("text", "html") and text == expected, "GRAPH_EXACT_MESSAGE_TEXT")
    return text


def _read_graph_decision(scope, token, message_id, uid, session):
    scope.validate()
    require(type(message_id) is str and re.fullmatch(r"[0-9]{1,24}", message_id),
            "GRAPH_MESSAGE_LOCATOR")
    # Delegated current identity and exact fixed chat/message. The caller
    # provides only a locator. Identity, body and timestamps come from Graph.
    actor = _graph_get("/v1.0/me?$select=id", token)
    require(actor.get("id") == scope.packet.owner_oid, "GRAPH_DELEGATED_OWNER_IDENTITY")
    path = "/v1.0/me/chats/" + quote(scope.conversation_id, safe="") + "/messages/" + message_id
    msg = _graph_get(path, token)
    sender = msg.get("from")
    require(type(sender) is dict and sender.get("application") is None
            and sender.get("device") is None and sender.get("conversation") is None,
            "GRAPH_HUMAN_SENDER")
    user = sender.get("user")
    require(type(user) is dict and user.get("id") == scope.packet.owner_oid
            and user.get("tenantId") == scope.actual_tenant
            and user.get("userIdentityType") == "aadUser", "GRAPH_OWNER_TENANT")
    require(msg.get("id") == message_id and msg.get("chatId") == scope.conversation_id
            and msg.get("messageType") == "message"
            and msg.get("onBehalfOf") is None and msg.get("replyToId") is None
            and "lastEditedDateTime" in msg and msg["lastEditedDateTime"] is None
            and "deletedDateTime" in msg and msg["deletedDateTime"] is None
            and not msg.get("attachments") and not msg.get("mentions")
            and type(msg.get("createdDateTime")) is str,
            "GRAPH_EXACT_UNEDITED_CHAT_MESSAGE")
    exact = _exact_message_text(msg.get("body"), scope.decision_text)
    evidence = AdministrativeReadback(
        user["tenantId"], msg["chatId"], scope.designated_local_admin, msg["id"],
        user["id"], None, exact, msg["createdDateTime"], msg["lastEditedDateTime"],
        msg["deletedDateTime"], int(time.time()), uid, session, "/dev/tty", ATTESTATION)
    return validate_session_evidence(scope, evidence)


def _read_hidden_token(fd: int):
    # Linux canonical tty input caps a single line at ~4095 bytes. Read a
    # bounded token in noncanonical mode while disabling echo and restoring
    # all original terminal attributes even on interruption or invalid input.
    old = termios.tcgetattr(fd)
    new = list(old)
    new[6] = list(old[6])
    new[3] &= ~(termios.ECHO | termios.ICANON | termios.ECHONL)
    new[6][termios.VMIN] = 1
    new[6][termios.VTIME] = 0
    raw = bytearray()
    termios.tcsetattr(fd, termios.TCSAFLUSH, new)
    try:
        while len(raw) <= 16384:
            chunk = os.read(fd, min(1024, 16385-len(raw)))
            require(bool(chunk), "GRAPH_READBACK_TOKEN")
            line, marker, tail = chunk.partition(b"\n")
            raw.extend(line)
            require(len(raw) <= 16384, "GRAPH_READBACK_TOKEN")
            if marker:
                require(not tail and re.fullmatch(rb"[!-~]{20,16384}",raw),
                        "GRAPH_READBACK_TOKEN")
                return raw.decode("ascii")
        require(False, "GRAPH_READBACK_TOKEN")
    finally:
        # Do not retain this mutable intermediate buffer.
        raw[:] = b"\0"*len(raw)
        termios.tcsetattr(fd, termios.TCSAFLUSH, old)


class LocalAdministratorTransport:
    """Fixed direct readback; no self-enrollment or interactive message fields."""

    def observe_direct(self, scope: TeamsScope) -> AdministrativeReadback:
        scope.validate()
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
        try:
            uid, session = _actual_session(scope, fd)
            with os.fdopen(os.dup(fd), "r", encoding="utf-8", errors="strict") as reader, \
                 os.fdopen(os.dup(fd), "w", encoding="utf-8", errors="strict", buffering=1) as writer:
                writer.write("Enter the original Teams message ID (locator only): "); writer.flush()
                locator = reader.readline(25)
                require(locator.endswith("\n"), "GRAPH_MESSAGE_LOCATOR")
                writer.write("Existing authorized Microsoft Graph delegated read token (hidden; never stored): ")
                writer.flush()
                try:
                    token = _read_hidden_token(fd)
                finally:
                    writer.write("\n"); writer.flush()
                try:
                    evidence = _read_graph_decision(scope, token,
                                                    locator.removesuffix("\n"), uid, session)
                finally:
                    del token
            require(_actual_session(scope, fd) == (uid, session), "ADMIN_AUDIT_SESSION_CHANGED")
            return evidence
        finally:
            os.close(fd)


# Source-only alternate authority for the exact administrative admission.
# This is NOT a Teams message, native approval, or general production grant.
LOCAL_AUTHORITY_KIND = "independent_local_administrator_invocation_v1"


@dataclass(frozen=True)
class LocalAdminScope:
    packet: Scope
    designated_local_admin: str
    decision_opened_at: int
    decision_expires_at: int

    def validate(self):
        self.packet.validate()
        require(type(self.designated_local_admin) is str
                and bool(self.designated_local_admin)
                and type(self.decision_opened_at) is int
                and type(self.decision_expires_at) is int
                and 0 < self.decision_expires_at - self.decision_opened_at <= 900,
                "EXACT_LOCAL_ADMIN_WINDOW")
        return self


@dataclass(frozen=True)
class VerifiedLocalDecision:
    scope_sha256: str
    administrator: str
    local_uid: int
    local_audit_session: int
    issued: int
    expires: int
    authority_kind: str
    evidence_sha256: str

    def material(self):
        return {k: v for k, v in asdict(self).items() if k != "evidence_sha256"}

    def require_exact(self, scope: Scope, consumed_at: int):
        require(self.scope_sha256 == scope.fingerprint
                and self.authority_kind == LOCAL_AUTHORITY_KIND
                and type(self.administrator) is str and bool(self.administrator)
                and type(self.local_uid) is int and 0 < self.local_uid < _UNSET
                and type(self.local_audit_session) is int and 0 < self.local_audit_session < _UNSET
                and type(self.issued) is int and type(self.expires) is int
                and type(consumed_at) is int
                and 0 < self.expires - self.issued <= 900
                and self.issued <= consumed_at < self.expires
                and self.evidence_sha256 == digest(canonical(self.material())),
                "EXACT_LOCAL_ADMIN_DECISION")


def validate_local_decision(scope, decision, *, now):
    scope.validate()
    require(type(decision) is VerifiedLocalDecision, "LOCAL_DECISION_TYPE")
    account = pwd.getpwnam(scope.designated_local_admin)
    require(account.pw_name == scope.designated_local_admin
            and decision.administrator == account.pw_name
            and decision.local_uid == account.pw_uid
            and scope.decision_opened_at <= decision.issued
            and decision.expires == scope.decision_expires_at,
            "EXACT_LOCAL_ADMIN_ACCOUNT")
    decision.require_exact(scope.packet, now)
    return decision


class ExactLocalAdministratorInvocation:
    """Independently admitted Root invocation; no Teams or caller assertion.

    OS-authenticated local admin identity is derived from kernel audit fields,
    not environment variables. Invocation of this fixed operation is the
    administrative decision, with no new chat, token or typed confirmation.
    """
    def observe(self, scope: LocalAdminScope):
        scope.validate()
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
        try:
            uid, session = _actual_session(scope, fd)
            material = dict(scope_sha256=scope.packet.fingerprint,
                            administrator=scope.designated_local_admin,
                            local_uid=uid, local_audit_session=session,
                            issued=int(time.time()), expires=scope.decision_expires_at,
                            authority_kind=LOCAL_AUTHORITY_KIND)
            proof = VerifiedLocalDecision(**material, evidence_sha256=digest(canonical(material)))
            require(_actual_session(scope, fd) == (uid, session), "LOCAL_ADMIN_SESSION_CHANGED")
            return validate_local_decision(scope, proof, now=int(time.time()))
        finally:
            os.close(fd)


def retained_local_material(scope, intent):
    require(type(intent.consumed_at) is int and intent.scope_sha256 == scope.packet.fingerprint,
            "LOCAL_INTENT_SCOPE")
    validate_local_decision(scope, intent.decision, now=intent.consumed_at)
    packet = asdict(scope.packet)
    for name in ("before_pins", "after_pins"):
        packet[name] = packet[name].decode("utf-8")
    return canonical(dict(authority_kind=LOCAL_AUTHORITY_KIND, record_version=1,
        packet=packet, local_scope=dict(designated_local_admin=scope.designated_local_admin,
            decision_opened_at=scope.decision_opened_at,
            decision_expires_at=scope.decision_expires_at), original_intent=asdict(intent)))


def verify_retained_local_material(scope, intent, raw):
    require(type(raw) is bytes and 0 < len(raw) <= 1_000_000
            and raw == retained_local_material(scope, intent), "LOCAL_INTENT_MATERIAL_CHANGED")
    return intent.decision
