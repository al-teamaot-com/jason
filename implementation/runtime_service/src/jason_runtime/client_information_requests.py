"""Round 1 source-controlled client information requests and durable lifecycle.

Source content approval is not notification authority. The sending engine requires
an exact activation profile, a promoted playbook scope, a proven missing fact, and
authoritative ticket and recipient reads. Uncertain writes are never retried.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .client_question_binding import (
    ClientQuestionJsonBinding, aware_timestamp, digest as binding_digest,
    recipient_digest,
)

CATALOG_PATH = (
    Path(__file__).resolve().parents[4]
    / "config" / "client_communications" / "information_requests_round1.json"
)
CLIENT_QUESTION_WORKFLOW_ID = "client_information_request"
CLIENT_QUESTION_PROFILE_ENV = "JASON_CLIENT_INFORMATION_REQUEST_PROFILE"
CLIENT_QUESTION_APPROVED_PROFILE = "approved-round1-v1"
TICKET_NUMBER_PATTERN = re.compile(r"\AT[0-9]{8}\.[0-9]{4,5}\Z")
SHA256_PATTERN = re.compile(r"\A[a-f0-9]{64}\Z")
CLIENT_QUESTION_READ_LIMIT = 100


def _provider_id(value: Any) -> int:
    """Accept exact provider identifiers without bool/float coercion."""
    if type(value) is int and 0 < value <= 2**63 - 1:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        result = int(value)
        if result <= 2**63 - 1:
            return result
    raise ClientQuestionError("CLIENT_QUESTION_PROVIDER_ID_INVALID")


def _complete_items(data: Mapping[str, Any], label: str) -> list[dict[str, Any]]:
    items = data.get("items")
    if (not isinstance(items, list) or len(items) > CLIENT_QUESTION_READ_LIMIT
            or not all(isinstance(item, Mapping) for item in items)):
        raise ClientQuestionError("CLIENT_QUESTION_" + label + "_INCOMPLETE")
    if any(data.get(key) for key in ("next_cursor", "nextCursor", "has_more")):
        raise ClientQuestionError("CLIENT_QUESTION_" + label + "_PAGINATION_UNVERIFIED")
    if "pageDetails" in data:
        page = data["pageDetails"]
        if (not isinstance(page, Mapping)
                or page.get("nextPageUrl") not in (None, "")):
            raise ClientQuestionError("CLIENT_QUESTION_" + label + "_PAGINATION_UNVERIFIED")
    if data.get("total_count") is not None:
        count = data["total_count"]
        if type(count) is not int or count != len(items):
            raise ClientQuestionError("CLIENT_QUESTION_" + label + "_PAGINATION_UNVERIFIED")
    # The connector caps aggregated items at MaxRecords. Reaching the cap is
    # not evidence that the whole timeline was read, even on its last page.
    if len(items) == CLIENT_QUESTION_READ_LIMIT:
        raise ClientQuestionError("CLIENT_QUESTION_" + label + "_PAGINATION_UNVERIFIED")
    return [dict(item) for item in items]

# Deterministic mapping from verified diagnostic gaps to approved questions.
# No free-form inference from ticket prose is permitted.
DIAGNOSTIC_GAP_QUESTIONS = {
    "problem_description_missing": "JQ-001",
    "issue_start_time_missing": "JQ-004",
    "affected_users_unknown": "JQ-009",
    "business_impact_unknown": "JQ-012",
    "error_text_missing": "JQ-017",
    "error_code_missing": "JQ-019",
    "device_identity_missing": "JQ-025",
    "account_identity_missing": "JQ-033",
    "mail_delivery_notice_missing": "JQ-045",
    "attachment_size_missing": "JQ-055",
    "printer_identity_missing": "JQ-057",
    "wireless_or_wired_unknown": "JQ-065",
    "application_identity_missing": "JQ-073",
    "storage_warning_unknown": "JQ-083",
    "missing_file_identity": "JQ-089",
    "suspicious_message_interaction_unknown": "JQ-097",
    "scheduling_availability_missing": "JQ-105",
    "resolution_retest_needed": "JQ-114",
}


class ClientQuestionError(RuntimeError):
    """A message or state transition did not meet the fail-closed contract."""


@dataclass(frozen=True, slots=True)
class ClientQuestion:
    question_id: str
    template_id: str
    category: str
    title: str
    body: str
    review_class: str
    gap_code: str


@dataclass(frozen=True, slots=True)
class ClientQuestionCatalog:
    questions: tuple[ClientQuestion, ...]
    footer: str

    def by_id(self, question_id: str) -> ClientQuestion:
        matches = [q for q in self.questions if q.question_id == question_id]
        if len(matches) != 1:
            raise ClientQuestionError("CLIENT_QUESTION_ID_NOT_APPROVED")
        return matches[0]

    def by_template_id(self, template_id: str) -> ClientQuestion:
        matches = [q for q in self.questions if q.template_id == template_id]
        if len(matches) != 1:
            raise ClientQuestionError("CLIENT_QUESTION_TEMPLATE_NOT_APPROVED")
        return matches[0]


def client_question_profile_enabled() -> bool:
    return os.getenv(CLIENT_QUESTION_PROFILE_ENV, "").strip() == CLIENT_QUESTION_APPROVED_PROFILE


def client_question_catalog_digest(catalog: ClientQuestionCatalog) -> str:
    return binding_digest(dict(questions=[asdict(question) for question in catalog.questions],
                               footer=catalog.footer))


def load_round1_catalog(path: Path | None = None) -> ClientQuestionCatalog:
    try:
        content = json.loads((path or CATALOG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClientQuestionError("CLIENT_QUESTION_CATALOG_UNREADABLE") from exc
    if not isinstance(content, Mapping):
        raise ClientQuestionError("CLIENT_QUESTION_CATALOG_INVALID")
    if (content.get("schema_version") != 1
            or content.get("catalog_id") != "aot-client-information-requests-round1-v1"
            or content.get("content_approval") != "owner-approved-2026-10-28"
            or content.get("production_activation") is not False
            or content.get("send_authority") != "none-from-catalog"):
        raise ClientQuestionError("CLIENT_QUESTION_CATALOG_AUTHORITY_INVALID")
    entries = content.get("questions")
    footer = content.get("footer")
    if not isinstance(entries, list) or len(entries) != 120 or not isinstance(footer, Mapping):
        raise ClientQuestionError("CLIENT_QUESTION_CATALOG_INCOMPLETE")
    if (footer.get("template_id") != "client-support-footer-v1"
            or footer.get("placeholders") != ["ticket_number"]
            or not isinstance(footer.get("body"), str)
            or footer["body"].count("{{ticket_number}}") != 1
            or "support@teamaot.com" not in footer["body"]
            or "757-466-8862" not in footer["body"]):
        raise ClientQuestionError("CLIENT_QUESTION_FOOTER_INVALID")
    questions: list[ClientQuestion] = []
    categories = set()
    gap_codes = set()
    for idx, raw in enumerate(entries, 1):
        if not isinstance(raw, Mapping):
            raise ClientQuestionError("CLIENT_QUESTION_ENTRY_INVALID")
        expected_id = f"JQ-{idx:03d}"
        expected_template = f"aot-client-question-jq-{idx:03d}-v1"
        if (raw.get("question_id") != expected_id
                or raw.get("template_id") != expected_template
                or raw.get("content_approved") is not True
                or raw.get("autonomous_send_enabled") is not False
                or raw.get("review_class") not in
                    {"routine", "context_controlled", "human_review"}):
            raise ClientQuestionError("CLIENT_QUESTION_ENTRY_AUTHORITY_INVALID")
        for key in ("category", "title", "body"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                raise ClientQuestionError("CLIENT_QUESTION_TEXT_INVALID")
        if "{{" in raw["body"] or "}}" in raw["body"]:
            raise ClientQuestionError("CLIENT_QUESTION_UNBOUNDED_PLACEHOLDER")
        gap_code = raw.get("gap_code")
        if (not isinstance(gap_code, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]{5,159}", gap_code)
                or gap_code in gap_codes):
            raise ClientQuestionError("CLIENT_QUESTION_GAP_CODE_INVALID")
        gap_codes.add(gap_code)
        categories.add(raw["category"])
        questions.append(ClientQuestion(
            question_id=expected_id,
            template_id=expected_template,
            category=raw["category"],
            title=raw["title"],
            body=raw["body"],
            review_class=raw["review_class"],
            gap_code=gap_code,
        ))
    if len(categories) != 15:
        raise ClientQuestionError("CLIENT_QUESTION_CATEGORIES_INCOMPLETE")
    return ClientQuestionCatalog(tuple(questions), footer["body"])


def render_question(question: ClientQuestion, ticket_number: str, *,
                    catalog: ClientQuestionCatalog | None = None) -> str:
    if not isinstance(ticket_number, str) or not TICKET_NUMBER_PATTERN.fullmatch(ticket_number):
        raise ClientQuestionError("CLIENT_QUESTION_TICKET_NUMBER_INVALID")
    source = catalog or load_round1_catalog()
    authoritative = source.by_id(question.question_id)
    if question != authoritative:
        raise ClientQuestionError("CLIENT_QUESTION_TEXT_CHANGED")
    return question.body + "\n\n" + source.footer.replace(
        "{{ticket_number}}", ticket_number
    )


def select_question_from_diagnostic(
    *, question_id: str | None = None, missing_fact_code: str, corroborated: bool,
    catalog: ClientQuestionCatalog | None = None,
) -> ClientQuestion:
    """Select only when a governed diagnostic supplies an exact missing fact.

    This method deliberately does not infer gaps from untrusted ticket prose.
    Every one of the 120 IDs is selectable; non-routine questions additionally
    require an exact technician review at the execution boundary.
    """
    if not isinstance(missing_fact_code, str) or not re.fullmatch(
        r"[a-z][a-z0-9_]{5,159}", missing_fact_code
    ):
        raise ClientQuestionError("CLIENT_QUESTION_MISSING_FACT_UNVERIFIED")
    if corroborated is not True:
        raise ClientQuestionError("CLIENT_QUESTION_MISSING_FACT_UNVERIFIED")
    source = catalog or load_round1_catalog()
    direct = [q for q in source.questions if q.gap_code == missing_fact_code]
    mapped_id = DIAGNOSTIC_GAP_QUESTIONS.get(missing_fact_code)
    if mapped_id is not None:
        direct.append(source.by_id(mapped_id))
    if len(direct) != 1:
        raise ClientQuestionError("CLIENT_QUESTION_GAP_BINDING_NOT_APPROVED")
    question = direct[0]
    if question_id is not None and question_id != question.question_id:
        raise ClientQuestionError("CLIENT_QUESTION_GAP_BINDING_NOT_APPROVED")
    return question


@dataclass(frozen=True, slots=True)
class ClientQuestionRecord:
    ticket_id: int
    ticket_number: str
    company_id: int
    contact_id: int
    contact_email: str
    question_id: str
    evidence_hash: str
    resume_phase: str
    state: str
    baseline_notification_id: int
    outbound_note_id: int
    reply_note_id: int
    resumed_at: str
    json_binding_json: str = ""
    recipient_sha256: str = ""
    catalog_sha256: str = ""
    body_sha256: str = ""
    created_at: str = ""

    @property
    def json_binding(self) -> ClientQuestionJsonBinding | None:
        return None if not self.json_binding_json else ClientQuestionJsonBinding.decode(self.json_binding_json)


class SQLiteClientQuestionLedger:
    """Single-writer transactional reservations prevent repeated client sends."""

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS client_question_requests (
        ticket_id INTEGER NOT NULL,
        ticket_number TEXT NOT NULL,
        company_id INTEGER NOT NULL,
        contact_id INTEGER NOT NULL,
        contact_email TEXT NOT NULL,
        question_id TEXT NOT NULL,
        evidence_hash TEXT NOT NULL,
        resume_phase TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL,
        baseline_notification_id INTEGER NOT NULL DEFAULT 0,
        outbound_note_id INTEGER NOT NULL DEFAULT 0,
        reply_note_id INTEGER NOT NULL DEFAULT 0,
        resumed_at TEXT NOT NULL DEFAULT '',
        json_binding_json TEXT NOT NULL DEFAULT '',
        recipient_sha256 TEXT NOT NULL DEFAULT '',
        catalog_sha256 TEXT NOT NULL DEFAULT '',
        body_sha256 TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        PRIMARY KEY (ticket_id, question_id, evidence_hash)
    );
    CREATE INDEX IF NOT EXISTS idx_client_question_wait
    ON client_question_requests(state, ticket_id);
    """

    def __init__(self, path: Path | str, *, clock=lambda: datetime.now(timezone.utc)) -> None:
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(self._SCHEMA)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(client_question_requests)")}
            for name in ("json_binding_json", "recipient_sha256", "catalog_sha256", "body_sha256", "created_at"):
                if name not in columns:
                    self.db.execute("ALTER TABLE client_question_requests ADD COLUMN " + name
                                    + " TEXT NOT NULL DEFAULT ''")
            # Legacy rows remain explicitly unbound. Migration cannot invent
            # an activation, recipient proof, original send time or JSON origin.
        os.chmod(self.path, 0o600)

    def close(self) -> None:
        self.db.close()

    def _timestamp(self) -> str:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ClientQuestionError("CLIENT_QUESTION_AWARE_CLOCK_REQUIRED")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _as_record(row: sqlite3.Row) -> ClientQuestionRecord:
        record = ClientQuestionRecord(**{
            key: row[key] for key in ClientQuestionRecord.__dataclass_fields__
        })
        binding = record.json_binding
        if binding is not None:
            if (binding.ticket_id != record.ticket_id or binding.client_id != record.company_id
                    or binding.catalog_sha256 != record.catalog_sha256
                    or not SHA256_PATTERN.fullmatch(record.body_sha256)
                    or record.recipient_sha256 != recipient_digest(ticket_id=record.ticket_id,
                        company_id=record.company_id, contact_id=record.contact_id,
                        contact_email=record.contact_email)):
                raise ClientQuestionError("CLIENT_QUESTION_RETAINED_BINDING_CHANGED")
            aware_timestamp(record.created_at)
        return record

    def reserve(self, *, ticket_id: int, ticket_number: str, company_id: int,
                contact_id: int, contact_email: str, question_id: str,
                evidence_hash: str, baseline_notification_id: int,
                resume_phase: str = "", json_binding: ClientQuestionJsonBinding | None = None,
                catalog_sha256: str = "", body_sha256: str = "") -> bool:
        if not SHA256_PATTERN.fullmatch(evidence_hash):
            raise ClientQuestionError("CLIENT_QUESTION_EVIDENCE_HASH_INVALID")
        if json_binding is not None and (
                type(json_binding) is not ClientQuestionJsonBinding
                or json_binding.ticket_id != ticket_id or json_binding.client_id != company_id
                or json_binding.catalog_sha256 != catalog_sha256
                or not SHA256_PATTERN.fullmatch(body_sha256)
                or resume_phase != (json_binding.origin_resume_step or "")):
            raise ClientQuestionError("CLIENT_QUESTION_RESERVATION_BINDING_CHANGED")
        recipient = recipient_digest(ticket_id=ticket_id, company_id=company_id,
            contact_id=contact_id, contact_email=contact_email)
        timestamp = self._timestamp()
        try:
            self.db.execute("BEGIN IMMEDIATE")
            if json_binding is not None:
                unresolved = self.db.execute(
                    "SELECT 1 FROM client_question_requests WHERE ticket_id=? "
                    "AND state NOT IN ('resumed','cancelled') LIMIT 1", (ticket_id,)).fetchone()
            else:
                unresolved = self.db.execute(
                    "SELECT 1 FROM client_question_requests WHERE ticket_id=? "
                    "AND json_binding_json!='' AND state NOT IN ('resumed','cancelled') LIMIT 1",
                    (ticket_id,)).fetchone()
            if unresolved:
                self.db.execute("ROLLBACK")
                return False
            active = self.db.execute(
                "SELECT 1 FROM client_question_requests WHERE ticket_id=? "
                "AND question_id=? AND state NOT IN ('resumed','cancelled') LIMIT 1",
                (ticket_id, question_id),
            ).fetchone()
            if active:
                self.db.execute("ROLLBACK")
                return False
            existing = self.db.execute(
                "SELECT 1 FROM client_question_requests WHERE ticket_id=? "
                "AND question_id=? AND evidence_hash=?",
                (ticket_id, question_id, evidence_hash),
            ).fetchone()
            if existing:
                self.db.execute("ROLLBACK")
                return False
            self.db.execute(
                "INSERT INTO client_question_requests "
                "(ticket_id,ticket_number,company_id,contact_id,contact_email,"
                "question_id,evidence_hash,resume_phase,state,baseline_notification_id,"
                "json_binding_json,recipient_sha256,catalog_sha256,body_sha256,created_at,"
                "updated_at) VALUES(?,?,?,?,?,?,?,?,'reserved',?,?,?,?,?,?,?)",
                (ticket_id, ticket_number, company_id, contact_id,
                 contact_email, question_id, evidence_hash, resume_phase,
                 baseline_notification_id,
                 "" if json_binding is None else json_binding.encoded(), recipient,
                 catalog_sha256, body_sha256, timestamp, timestamp),
            )
            self.db.execute("COMMIT")
            return True
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def transition(self, record: ClientQuestionRecord, state: str, *,
                   outbound_note_id: int | None = None,
                   reply_note_id: int | None = None) -> None:
        allowed = {
            "reserved": {"send_uncertain", "aging_review_required"},
            "send_uncertain": {"delivery_pending", "aging_review_required"},
            "delivery_pending": {"awaiting_reply", "aging_review_required"},
            "awaiting_reply": {"reply_verified", "aging_review_required"},
            "reply_verified": {"resumed"},
        }
        if state not in allowed.get(record.state, set()):
            raise ClientQuestionError("CLIENT_QUESTION_STATE_TRANSITION_INVALID")
        # No JSON origin continuation is currently implemented. In particular,
        # a legacy boolean callback or direct phase update cannot complete it.
        if state == "resumed" and record.json_binding is not None:
            raise ClientQuestionError("CLIENT_QUESTION_JSON_ORIGIN_RESUME_UNAVAILABLE")
        if state == "aging_review_required" and record.json_binding is None:
            raise ClientQuestionError("CLIENT_QUESTION_JSON_AGING_POLICY_REQUIRED")
        if self.find(record.ticket_id, record.question_id, record.evidence_hash) != record:
            raise ClientQuestionError("CLIENT_QUESTION_CONCURRENT_TRANSITION")
        timestamp = self._timestamp()
        changes = {"state": state, "updated_at": timestamp}
        if outbound_note_id is not None:
            changes["outbound_note_id"] = int(outbound_note_id)
        if reply_note_id is not None:
            changes["reply_note_id"] = int(reply_note_id)
        if state == "resumed":
            changes["resumed_at"] = timestamp
        keys = tuple(changes)
        original_fields = ("ticket_number", "company_id", "contact_id", "contact_email", "resume_phase",
            "baseline_notification_id", "outbound_note_id", "reply_note_id", "resumed_at",
            "json_binding_json", "recipient_sha256", "catalog_sha256", "body_sha256", "created_at")
        with self.db:
            cur = self.db.execute(
                "UPDATE client_question_requests SET "
                + ",".join(f"{key}=?" for key in keys)
                + " WHERE ticket_id=? AND question_id=? AND evidence_hash=? "
                  "AND state=? AND " + " AND ".join(name + "=?" for name in original_fields),
                # All original immutable JSON and recipient evidence is also
                # compared under the update; a concurrent rebinding is denied.
                tuple(changes[key] for key in keys)
                + (record.ticket_id, record.question_id, record.evidence_hash,
                   record.state) + tuple(getattr(record, name) for name in original_fields),
            )
            if cur.rowcount != 1:
                raise ClientQuestionError("CLIENT_QUESTION_CONCURRENT_TRANSITION")

    def has_question(self, ticket_id: int, question_id: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM client_question_requests WHERE ticket_id=? "
            "AND question_id=? LIMIT 1", (int(ticket_id), question_id)
        ).fetchone()
        return row is not None

    def waiting(self) -> tuple[ClientQuestionRecord, ...]:
        rows = self.db.execute(
            "SELECT * FROM client_question_requests WHERE state IN "
            "('send_uncertain','delivery_pending','awaiting_reply','reply_verified','aging_review_required') "
            "OR (state='reserved' AND json_binding_json!='') "
            "ORDER BY updated_at,ticket_id"
        ).fetchall()
        return tuple(self._as_record(row) for row in rows)

    def find(self, ticket_id: int, question_id: str, evidence_hash: str) -> ClientQuestionRecord:
        row = self.db.execute(
            "SELECT * FROM client_question_requests "
            "WHERE ticket_id=? AND question_id=? AND evidence_hash=?",
            (ticket_id, question_id, evidence_hash),
        ).fetchone()
        if row is None:
            raise ClientQuestionError("CLIENT_QUESTION_STATE_MISSING")
        return self._as_record(row)


class ClientQuestionWorkflow:
    """Governed, injection-safe handoff around the existing Autotask adapter."""

    def __init__(self, *, reads: Any, actions: Any, ledger: SQLiteClientQuestionLedger,
                 scope: Any, scope_is_promoted: Callable[[], bool],
                 catalog: ClientQuestionCatalog | None = None,
                 json_binding: ClientQuestionJsonBinding | None = None,
                 require_current_binding: Callable[[], None] | None = None) -> None:
        self.reads = reads
        self.actions = actions
        self.ledger = ledger
        self.scope = scope
        self.scope_is_promoted = scope_is_promoted
        self.catalog = catalog or load_round1_catalog()
        if json_binding is not None and (
                type(json_binding) is not ClientQuestionJsonBinding
                or not callable(require_current_binding)
                or getattr(scope, "playbook_id", None) != json_binding.run.playbook_id
                or getattr(scope, "playbook_version", None) != json_binding.run.version
                or getattr(scope, "policy_id", None) != "playbook-autonomy:client_information_request"
                or tuple(getattr(scope, "required_action_capabilities", ()))
                    != ("service.ticket.client.notification.create",)):
            raise ClientQuestionError("CLIENT_QUESTION_CURRENT_JSON_SCOPE_REQUIRED")
        self.json_binding = json_binding
        self.require_current_binding = require_current_binding

    def _assert_current(self) -> None:
        if self.json_binding is not None:
            self.require_current_binding()
            if self.json_binding.catalog_sha256 != client_question_catalog_digest(self.catalog):
                raise ClientQuestionError("CLIENT_QUESTION_JSON_CATALOG_CHANGED")

    def _assert_record(self, record: ClientQuestionRecord) -> None:
        self._assert_current()
        if record.json_binding != self.json_binding:
            raise ClientQuestionError("CLIENT_QUESTION_ORIGINAL_JSON_BINDING_CHANGED")
        if (record.catalog_sha256 and record.catalog_sha256 != client_question_catalog_digest(self.catalog)):
            raise ClientQuestionError("CLIENT_QUESTION_ORIGINAL_CATALOG_CHANGED")
        if (record.recipient_sha256 and record.recipient_sha256 != recipient_digest(
                ticket_id=record.ticket_id, company_id=record.company_id,
                contact_id=record.contact_id, contact_email=record.contact_email)):
            raise ClientQuestionError("CLIENT_QUESTION_ORIGINAL_RECIPIENT_CHANGED")
        if record.body_sha256:
            body = render_question(self.catalog.by_id(record.question_id), record.ticket_number, catalog=self.catalog)
            if hashlib.sha256(body.encode("utf-8")).hexdigest() != record.body_sha256:
                raise ClientQuestionError("CLIENT_QUESTION_ORIGINAL_BODY_CHANGED")

    def _transition(self, record, state, **values):
        self._assert_record(record)
        self.ledger.transition(record, state, **values)

    def _pending(self, row: ClientQuestionRecord, status: str) -> tuple[int, str, str]:
        self._assert_record(row)
        binding = row.json_binding
        if binding is not None and row.state in {"reserved", "send_uncertain", "delivery_pending", "awaiting_reply"}:
            created = aware_timestamp(row.created_at)
            now = aware_timestamp(self.ledger._timestamp())
            if now < created:
                raise ClientQuestionError("CLIENT_QUESTION_CLOCK_BEFORE_RESERVATION")
            if (now - created).total_seconds() >= binding.aging_review_seconds:
                self._transition(row, "aging_review_required")
                return row.ticket_id, row.question_id, "aging_review_required"
        return row.ticket_id, row.question_id, status

    def _assert_authorized(self) -> None:
        self._assert_current()
        if not client_question_profile_enabled():
            raise ClientQuestionError("CLIENT_QUESTION_PROFILE_DISABLED")
        if self.scope_is_promoted() is not True:
            raise ClientQuestionError("CLIENT_QUESTION_SCOPE_NOT_PROMOTED")

    def _read(self, capability: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        self._assert_current()
        result = self.reads.execute(capability, arguments)
        self._assert_current()
        if not isinstance(result, Mapping) or result.get("status") != "succeeded":
            raise ClientQuestionError("CLIENT_QUESTION_GOVERNED_READ_FAILED")
        evidence = result.get("evidence")
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        if not isinstance(data, Mapping):
            raise ClientQuestionError("CLIENT_QUESTION_READ_EVIDENCE_MISSING")
        return dict(data)

    def _ticket(self, ticket_id: int) -> dict[str, Any]:
        if self.json_binding is not None and ticket_id != self.json_binding.ticket_id:
            raise ClientQuestionError("CLIENT_QUESTION_SELECTED_TICKET_CHANGED")
        data = self._read("service.ticket.read", {"ticket_id": ticket_id})
        item = data.get("item", data.get("record", data))
        if not isinstance(item, Mapping) or int(item.get("id") or 0) != ticket_id:
            raise ClientQuestionError("CLIENT_QUESTION_TICKET_READBACK_MISMATCH")
        if self.json_binding is not None and str(item.get("companyID")) != str(self.json_binding.client_id):
            raise ClientQuestionError("CLIENT_QUESTION_SELECTED_CLIENT_CHANGED")
        return dict(item)

    def _contact(self, contact_id: int, company_id: int) -> dict[str, Any]:
        data = self._read("service.contact.read", {"resource_id": contact_id})
        item = data.get("item", data.get("record", data))
        if not isinstance(item, Mapping):
            raise ClientQuestionError("CLIENT_QUESTION_CONTACT_READ_INVALID")
        if (int(item.get("id") or 0) != contact_id
                or int(item.get("companyID") or 0) != company_id):
            raise ClientQuestionError("CLIENT_QUESTION_CONTACT_COMPANY_MISMATCH")
        email = str(item.get("emailAddress") or "").strip().casefold()
        if not email or "@" not in email or email.count("@") != 1:
            raise ClientQuestionError("CLIENT_QUESTION_CONTACT_EMAIL_INVALID")
        if item.get("receivesEmailNotifications") is not True:
            raise ClientQuestionError("CLIENT_QUESTION_CONTACT_NOTIFICTIONS_DISABLED")
        return dict(item)

    def _notes(self, ticket_id: int) -> list[dict[str, Any]]:
        data = self._read("service.ticket.notes.search",
                          {"ticket_id": ticket_id, "page_size": CLIENT_QUESTION_READ_LIMIT})
        items = _complete_items(data, "NOTES")
        identities = set()
        for item in items:
            identity = _provider_id(item.get("id"))
            if _provider_id(item.get("ticketID")) != ticket_id:
                raise ClientQuestionError("CLIENT_QUESTION_NOTES_TICKET_MISMATCH")
            if identity in identities:
                raise ClientQuestionError("CLIENT_QUESTION_NOTES_DUPLICATE_ID")
            identities.add(identity)
        return items

    def _history(self, *, ticket_id: int, company_id: int) -> list[dict[str, Any]]:
        data = self._read("service.notification.history.search",
                          {"company_id": company_id, "ticket_id": ticket_id,
                           "page_size": CLIENT_QUESTION_READ_LIMIT})
        items = _complete_items(data, "HISTORY")
        identities = set()
        for item in items:
            identity = _provider_id(item.get("id"))
            if (_provider_id(item.get("ticketID")) != ticket_id
                    or _provider_id(item.get("companyID")) != company_id):
                raise ClientQuestionError("CLIENT_QUESTION_HISTORY_SCOPE_MISMATCH")
            if identity in identities:
                raise ClientQuestionError("CLIENT_QUESTION_HISTORY_DUPLICATE_ID")
            identities.add(identity)
        return items

    @staticmethod
    def _max_id(items: Sequence[Mapping[str, Any]]) -> int:
        return max((int(item["id"]) for item in items if
                    str(item.get("id") or "").isdigit()), default=0)

    def _assert_ticket_identity(self, ticket: Mapping[str, Any],
                                record: ClientQuestionRecord) -> None:
        if (str(ticket.get("ticketNumber") or "") != record.ticket_number
                or int(ticket.get("companyID") or 0) != record.company_id
                or int(ticket.get("contactID") or 0) != record.contact_id):
            raise ClientQuestionError("CLIENT_QUESTION_TICKET_IDENTITY_CHANGED")

    def request(self, *, ticket_id: int, question_id: str | None = None,
                missing_fact_code: str, evidence_hash: str,
                corroborated: bool, technician_reviewed: bool = False,
                resume_phase: str = "") -> str:
        self._assert_authorized()
        question = select_question_from_diagnostic(
            question_id=question_id, missing_fact_code=missing_fact_code,
            corroborated=corroborated, catalog=self.catalog,
        )
        # Context-controlled and human-review questions require a separately
        # approved exact-argument path. A caller-supplied boolean is not proof.
        if question.review_class != "routine":
            raise ClientQuestionError("CLIENT_QUESTION_HUMAN_REVIEW_REQUIRED")
        if (self.json_binding is None and resume_phase
                and not re.fullmatch(r"[a-z][a-z0-9_]{2,79}", resume_phase)):
            raise ClientQuestionError("CLIENT_QUESTION_RESUME_PHASE_INVALID")
        if self.json_binding is not None and resume_phase != (self.json_binding.origin_resume_step or ""):
            raise ClientQuestionError("CLIENT_QUESTION_ORIGIN_STEP_CHANGED")
        if not SHA256_PATTERN.fullmatch(evidence_hash):
            raise ClientQuestionError("CLIENT_QUESTION_EVIDENCE_HASH_INVALID")
        ticket_id = int(ticket_id)
        ticket = self._ticket(ticket_id)
        ticket_number = str(ticket.get("ticketNumber") or "")
        if not TICKET_NUMBER_PATTERN.fullmatch(ticket_number):
            raise ClientQuestionError("CLIENT_QUESTION_TICKET_NUMBER_INVALID")
        company_id = int(ticket.get("companyID") or 0)
        contact_id = int(ticket.get("contactID") or 0)
        if company_id <= 0 or contact_id <= 0:
            raise ClientQuestionError("CLIENT_QUESTION_CONTACT_REQUIRED")
        if str(ticket.get("status") or "").casefold() in {"complete", "closed"}:
            raise ClientQuestionError("CLIENT_QUESTION_TICKET_ALREADY_CLOSED")
        # The connector independently re-reads the same company/contact and
        # validates the outbound recipient, email notification preference,
        # and exact reconstructed body before it permits provider mutation.
        contact = self._contact(contact_id, company_id)
        contact_email = str(contact["emailAddress"]).strip().casefold()
        notes = self._notes(ticket_id)
        # The narrow automatic intake case is valid only when the exact,
        # authoritative ticket still has no description and contains no
        # already-authored client explanation in its note timeline.
        if question.question_id == "JQ-001":
            if str(ticket.get("description") or "").strip():
                return "information_already_available"
            if any(
                int(note.get("createdByContactID") or 0) == contact_id
                and str(note.get("description") or "").strip()
                for note in notes
            ):
                return "information_already_available"
        expected_body = render_question(question, ticket_number, catalog=self.catalog)
        if any((str(note.get("description") or "") == expected_body
                and str(note.get("title") or "") == question.title)
               for note in notes):
            return "already_present"
        history_id = self._max_id(self._history(ticket_id=ticket_id, company_id=company_id))
        self._assert_authorized()
        # Retain the exact independently read contact and source catalog. This
        # is a reservation, not proof that any notification was delivered.
        if not self.ledger.reserve(
            ticket_id=ticket_id, ticket_number=ticket_number,
            company_id=company_id, contact_id=contact_id, contact_email=contact_email,
            question_id=question.question_id, evidence_hash=evidence_hash,
            baseline_notification_id=history_id,
            resume_phase=resume_phase,
            json_binding=self.json_binding,
            catalog_sha256=client_question_catalog_digest(self.catalog),
            body_sha256=hashlib.sha256(expected_body.encode("utf-8")).hexdigest(),
        ):
            return "already_reserved"
        row = self.ledger.find(ticket_id, question.question_id, evidence_hash)
        # Reservation becomes uncertain before the mutation, including on
        # timeout or readback failure. Never automatically issue the send twice.
        self._transition(row, "send_uncertain")
        self._assert_authorized()
        output = self.actions.execute(
            self.scope, "service.ticket.client.notification.create",
            {"workflow_id": CLIENT_QUESTION_WORKFLOW_ID,
             "template_id": question.template_id,
             "ticket_number": ticket_number,
             "payload": {"ticketID": ticket_id}},
        )
        self._assert_current()
        data = output.get("data") if isinstance(output, Mapping) else None
        verification = data.get("jasonVerification") if isinstance(data, Mapping) else None
        if not (isinstance(verification, Mapping)
                and verification.get("readbackVerified") is True):
            raise ClientQuestionError("CLIENT_QUESTION_SEND_READBACK_UNVERIFIED")
        # Resolve actual note ID from the authoritative ticket note timeline,
        # not from an untrusted caller-provided payload.
        matches = [n for n in self._notes(ticket_id)
                   if (n.get("title") == question.title
                       and n.get("description") == expected_body
                       and str(n.get("id") or "").isdigit())]
        if len(matches) != 1:
            raise ClientQuestionError("CLIENT_QUESTION_SENT_NOTE_UNVERIFIED")
        outbound_id = int(matches[0]["id"])
        row = self.ledger.find(ticket_id, question.question_id, evidence_hash)
        self._transition(row, "delivery_pending", outbound_note_id=outbound_id)
        return "delivery_pending"

    def reconcile(self, *, on_verified_reply: Callable[[ClientQuestionRecord], bool]
                  | None = None, excluded_ticket_ids: frozenset[int] = frozenset()
                  ) -> tuple[tuple[int, str, str], ...]:
        """Reconcile using provider reads only; the ledger records verified facts.

        The callback is retained for API compatibility. The current provider
        history contract cannot prove this question's delivery, so neither
        JSON nor legacy rows may reach a resume callback from that evidence.
        """
        outcomes = []
        for row in self.ledger.waiting():
            if row.ticket_id in excluded_ticket_ids:
                continue
            if self.json_binding is not None and row.ticket_id != self.json_binding.ticket_id:
                continue
            if row.json_binding is not None and self.json_binding is None:
                outcomes.append((row.ticket_id, row.question_id, "json_binding_required"))
                continue
            if row.json_binding != self.json_binding:
                outcomes.append((row.ticket_id, row.question_id, "original_json_binding_changed"))
                continue
            try:
                self._assert_record(row)
                if row.state == "aging_review_required":
                    outcomes.append((row.ticket_id, row.question_id, "aging_review_required"))
                    continue
                if row.state == "reserved":
                    # A crash before send_uncertain proves no provider attempt,
                    # but read-only recovery never creates the missing action.
                    outcomes.append(self._pending(row, "reserved_not_started"))
                    continue
                ticket = self._ticket(row.ticket_id)
                self._assert_ticket_identity(ticket, row)
                contact = self._contact(row.contact_id, row.company_id)
                if str(contact["emailAddress"]).strip().casefold() != row.contact_email:
                    raise ClientQuestionError("CLIENT_QUESTION_CONTACT_EMAIL_CHANGED")
                question = self.catalog.by_id(row.question_id)
                notes = self._notes(row.ticket_id)
                exact_body = render_question(question, row.ticket_number,
                                             catalog=self.catalog)
                outgoing = [n for n in notes
                            if str(n.get("description") or "") == exact_body
                            and str(n.get("title") or "") == question.title
                            and str(n.get("id") or "").isdigit()]
                if row.state == "send_uncertain":
                    if len(outgoing) != 1:
                        outcomes.append(self._pending(row, "send_uncertain"))
                        continue
                    self._transition(
                        row, "delivery_pending", outbound_note_id=int(outgoing[0]["id"])
                    )
                    row = self.ledger.find(row.ticket_id, row.question_id, row.evidence_hash)
                if row.state in {"delivery_pending", "awaiting_reply", "reply_verified"}:
                    history = self._history(ticket_id=row.ticket_id, company_id=row.company_id)
                    matching = [
                        h for h in history
                        if int(h.get("ticketID") or 0) == row.ticket_id
                        and int(h.get("id") or 0) > row.baseline_notification_id
                    ]
                    # A matching recipient is useful observation, not proof of
                    # this question's delivery. NotificationHistory exposes
                    # templateName and notificationSentTime, but no TicketNote
                    # or message/body correlation or delivery-success field:
                    # https://www.autotask.net/help/developerhelp/content/apis/REST/Entities/NotificationHistoryEntity.htm
                    # The catalog's internal template_id is not a verified
                    # Autotask notification templateName. Do not invent one.
                    recipient = [
                        h for h in matching
                        if (str(h.get("recipientEmailAddress") or "").strip().casefold()
                            == row.contact_email)
                    ]
                    reason = ("delivery_correlation_unavailable" if recipient
                              or row.state != "delivery_pending" else "delivery_pending")
                    # Older rows may already carry awaiting_reply or
                    # reply_verified from the previous weak history check.
                    # Their stored state is not an exact delivery receipt.
                    outcomes.append(self._pending(row, reason))
            except Exception:
                # No guessed recipient, no second send, no unverified resume.
                outcomes.append((row.ticket_id, row.question_id, "reconcile_blocked"))
        return tuple(outcomes)
