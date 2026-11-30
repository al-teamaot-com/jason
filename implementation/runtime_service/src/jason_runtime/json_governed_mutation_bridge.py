"""Source-only JSON mutation planning through the existing governed action port.

No production composition imports this component. No provider credentials or
new action authority exist here. The existing Central Orchestrator action
gateway enforces exact Owner promotion; this bridge only protects a replay
boundary around one immutable interpreter-produced instruction. Synthetic
tests exclusively use mocked provider output, never live provider writes.

No automatic retry of an indeterminate mutation is allowed. When a prior
attempt may have reached a provider, the exact state must be reconciled from
authoritative readback rather than dispatching again.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import os
import re
import sqlite3
from typing import Any, Mapping

from autonomous_remediation.playbook_document import PlaybookDocument
from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from autonomous_remediation.playbook_ticket_evidence import (
    handoff_identity_facts, exact_ticket_search_record, UntrustedTicketEvidence,
)
from .autonomy_worker_runtime import GovernedAutonomyActionPort, PlaybookScope


class JsonGovernedMutationBoundaryError(RuntimeError):
    pass


@dataclass(frozen=True)
class JsonMutationPlan:
    run_id: str
    client_id: str
    target_id: str
    document_fingerprint: str
    playbook_id: str
    playbook_version: str
    step_id: str
    capability: str
    arguments: Mapping[str, Any]
    intent_fingerprint: str
    approval_classification: str
    expected_verified_fields: frozenset[str]
    evidence_binding: Mapping[str, Any] | None = None


_COMPLETION_SCOPE_KEYS = (
    "run_id", "step_id", "client_id", "target_id", "playbook_id", "playbook_version",
    "document_fingerprint", "intent_fingerprint", "capability",
)


def verified_completion_scope_sha256(row: Mapping[str, Any]) -> str:
    """Bind the exact original claim and verifier receipt without retaining note text."""
    material = {key: row[key] for key in (*_COMPLETION_SCOPE_KEYS, "state",
        "evidence_sha256", "verification_step_id", "terminal_step_id")}
    return sha256(json.dumps({"schema": "json_mutation_completion_scope_v1", **material},
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class SQLiteJsonMutationCheckpoint:
    """One-shot mutation claim receipts, not a playbook/approval registry."""

    def __init__(self, db_path: Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        os.chmod(self.path, 0o600)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS json_mutation_checkpoints (
            run_id TEXT NOT NULL, step_id TEXT NOT NULL,
            client_id TEXT NOT NULL, target_id TEXT NOT NULL,
            playbook_id TEXT NOT NULL, playbook_version TEXT NOT NULL,
            document_fingerprint TEXT NOT NULL,
            intent_fingerprint TEXT NOT NULL,
            capability TEXT NOT NULL, state TEXT NOT NULL,
            evidence_sha256 TEXT,
            verification_step_id TEXT, terminal_step_id TEXT,
            pending_note_intent_json TEXT, verified_note_receipt_json TEXT,
            pending_handoff_intent_json TEXT,
            verified_scope_sha256 TEXT,
            PRIMARY KEY(run_id,step_id)
        );
        """)
        # Historical private checkpoints remain valid and non-replayable.
        # A historical verified action is not retroactively a verified JSON
        # terminal. Only a new exact readback may supply that proof.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in self.db.execute(
                "PRAGMA table_info(json_mutation_checkpoints)")}
            for name in ("verification_step_id", "terminal_step_id", "pending_note_intent_json",
                         "verified_note_receipt_json", "pending_handoff_intent_json", "verified_scope_sha256"):
                if name not in columns:
                    self.db.execute(
                        "ALTER TABLE json_mutation_checkpoints ADD COLUMN " + name + " TEXT")

    def claim(self, plan: JsonMutationPlan) -> tuple[str, bool]:
        with self.db:
            # BEGIN IMMEDIATE is safe with the default autocommit connection;
            # no write-side effects occur before a durable receipt is stored.
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT * FROM json_mutation_checkpoints "
                "WHERE run_id=? AND step_id=?",
                (plan.run_id, plan.step_id),
            ).fetchone()
            if row is not None:
                required = {
                    "client_id": plan.client_id, "target_id": plan.target_id,
                    "playbook_id": plan.playbook_id,
                    "playbook_version": plan.playbook_version,
                    "document_fingerprint": plan.document_fingerprint,
                    "intent_fingerprint": plan.intent_fingerprint,
                    "capability": plan.capability,
                }
                if any(row[key] != value for key, value in required.items()):
                    raise JsonGovernedMutationBoundaryError("MUTATION_INTENT_SCOPE_CHANGED")
                return str(row["state"]), False
            # All unresolved actions for the same exact playbook/target must
            # be reconciled before a new action can be claimed. In particular,
            # a changed source activity fingerprint cannot bypass an uncertain
            # provider write by constructing a different run identifier.
            pending = self.db.execute(
                "SELECT 1 FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
                " AND playbook_id=? AND state='indeterminate' LIMIT 1",
                (plan.client_id, plan.target_id, plan.playbook_id),
            ).fetchone()
            if pending is not None:
                raise JsonGovernedMutationBoundaryError("MUTATION_PRIOR_TARGET_ACTION_UNRESOLVED")
            note_material = None
            if (isinstance(plan.evidence_binding, Mapping)
                    and plan.evidence_binding.get("kind") == "managed_internal_note_v1"):
                # Persist only the exact already-projected internal-note intent
                # needed to settle uncertain effects. No raw provider record,
                # credential or approval token is retained here.
                note_material = _canonical({
                    **{key: getattr(plan, key) for key in (
                        "run_id", "client_id", "target_id", "document_fingerprint",
                        "playbook_id", "playbook_version", "step_id", "capability",
                        "arguments", "intent_fingerprint", "approval_classification",
                        "evidence_binding")},
                    "expected_verified_fields": sorted(plan.expected_verified_fields),
                })
            handoff_material = None
            if plan.capability == "service.ticket.update":
                # Persist the same bounded original intent atomically with the
                # existing claim. Recovery never rebuilds it from changed facts.
                handoff_material = _canonical({
                    **{key: getattr(plan, key) for key in (
                        "run_id", "client_id", "target_id", "document_fingerprint",
                        "playbook_id", "playbook_version", "step_id", "capability",
                        "arguments", "intent_fingerprint", "approval_classification",
                        "evidence_binding")},
                    "expected_verified_fields": sorted(plan.expected_verified_fields),
                })
            self.db.execute(
                "INSERT INTO json_mutation_checkpoints("
                "run_id,step_id,client_id,target_id,playbook_id,"
                "playbook_version,document_fingerprint,intent_fingerprint,"
                "capability,state,pending_note_intent_json,pending_handoff_intent_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    plan.run_id, plan.step_id, plan.client_id, plan.target_id,
                    plan.playbook_id, plan.playbook_version,
                    plan.document_fingerprint, plan.intent_fingerprint,
                    plan.capability, "indeterminate", note_material, handoff_material,
                ),
            )
            return "indeterminate", True

    def complete(self, plan: JsonMutationPlan, *, document: PlaybookDocument,
                 evidence: Mapping[str, Any]) -> None:
        """Commit the actual verifier's evidence and the declared JSON terminal together.

        This internal method is used only after the existing action-specific
        governed readback has checked the authoritative state. A prior action
        receipt or a caller's success flag is not an input to the interpreter.
        """
        verification, fact_name, terminal = _verification_contract(plan, document)
        digest = sha256(_canonical({
            "intent_fingerprint": plan.intent_fingerprint,
            "verification_step_id": verification.step_id,
            "verified_fact": fact_name,
            "terminal_step_id": terminal,
            "observed": evidence,
        }).encode()).hexdigest()
        scope_digest = verified_completion_scope_sha256({
            **{key: getattr(plan, key) for key in _COMPLETION_SCOPE_KEYS},
            "state": "verified", "evidence_sha256": digest,
            "verification_step_id": verification.step_id, "terminal_step_id": terminal,
        })
        note_receipt = None
        if (isinstance(plan.evidence_binding, Mapping)
                and plan.evidence_binding.get("kind") == "managed_internal_note_v1"):
            # Retain only non-secret verified identity/body hashes after the
            # exact pending note payload has been reconciled.
            note_receipt = _canonical(evidence)
        with self.db:
            updated = self.db.execute(
                "UPDATE json_mutation_checkpoints SET state='verified',"
                "evidence_sha256=?, verification_step_id=?, terminal_step_id=?,"
                " pending_note_intent_json=NULL, pending_handoff_intent_json=NULL,"
                " verified_note_receipt_json=?, verified_scope_sha256=?"
                " WHERE run_id=? AND step_id=? AND client_id=? AND target_id=?"
                " AND playbook_id=? AND playbook_version=? AND document_fingerprint=?"
                " AND intent_fingerprint=? AND capability=? AND state='indeterminate'",
                (digest, verification.step_id, terminal, note_receipt, scope_digest, plan.run_id, plan.step_id,
                 plan.client_id, plan.target_id, plan.playbook_id, plan.playbook_version,
                 plan.document_fingerprint, plan.intent_fingerprint, plan.capability),
            )
            if updated.rowcount != 1:
                raise JsonGovernedMutationBoundaryError("MUTATION_COMPLETION_RECEIPT_MISSING")

    def read(self, plan: JsonMutationPlan) -> Mapping[str, Any] | None:
        record = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints "
            "WHERE run_id=? AND step_id=?",
            (plan.run_id, plan.step_id),
        ).fetchone()
        return dict(record) if record is not None else None

    def existing_claim(self, plan: JsonMutationPlan, *, document: PlaybookDocument):
        """Validate a retained claim or terminal receipt without inserting state."""
        if (isinstance(plan.evidence_binding, Mapping)
                and plan.evidence_binding.get("kind") == "managed_internal_note_v1"):
            _assert_projected_note_intent(plan, document)
        else:
            _assert_exact_mutation_intent(plan, document)
        verification, _, terminal = _verification_contract(plan, document)
        row = self.read(plan)
        if (row is None or row["state"] not in {"indeterminate", "verified"}
                or any(row[key] != getattr(plan, key) for key in (
                    "run_id", "step_id", "client_id", "target_id", "playbook_id",
                    "playbook_version", "document_fingerprint", "intent_fingerprint",
                    "capability"))):
            raise JsonGovernedMutationBoundaryError("MUTATION_EXISTING_CLAIM_UNVERIFIED")
        if row["state"] == "verified" and (
                re.fullmatch(r"[0-9a-f]{64}", str(row["evidence_sha256"] or "")) is None
                or row["verification_step_id"] != verification.step_id
                or row["terminal_step_id"] != terminal
                or (row.get("verified_scope_sha256") is not None
                    and row["verified_scope_sha256"] != verified_completion_scope_sha256(row))):
            raise JsonGovernedMutationBoundaryError("MUTATION_TERMINAL_RECEIPT_UNVERIFIED")
        return row

    def latest_activity_note_receipts(self, *, client_id: str,
                                     target_id: str) -> Mapping[str, Mapping[str, Any]]:
        """Previously verified note identity/hashes from the existing ledger."""
        rows = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id='jason_activity_log' AND state='verified'"
            " AND verified_note_receipt_json IS NOT NULL ORDER BY rowid LIMIT 10001",
            (client_id, target_id),
        ).fetchall()
        if len(rows) > 10000:
            raise JsonGovernedMutationBoundaryError("ACTIVITY_NOTE_RECEIPT_LIMIT")
        latest = {}
        for row in rows:
            try:
                receipt = json.loads(row["verified_note_receipt_json"])
                if (not isinstance(receipt, dict) or set(receipt) != {
                        "ticket_id", "client_id", "note_id", "creator_resource_id",
                        "body_sha256", "ticket_lifecycle_sha256", "title"}
                        or receipt["ticket_id"] != target_id or receipt["client_id"] != client_id
                        or type(receipt["note_id"]) is not int or receipt["note_id"] < 1
                        or type(receipt["creator_resource_id"]) is not int
                        or receipt["creator_resource_id"] < 1
                        or not isinstance(receipt["title"], str)
                        or not re.fullmatch(r"Jason Activity(?: [2-9][0-9]*| 1[0-9]+)?",
                                            receipt["title"])
                        or not all(isinstance(receipt[k], str) and re.fullmatch(
                            r"[0-9a-f]{64}", receipt[k]) for k in
                            ("body_sha256", "ticket_lifecycle_sha256"))):
                    raise ValueError("invalid activity receipt")
                if (row["verification_step_id"] != "verify_note"
                        or row["terminal_step_id"] != "verified_complete"
                        or _digest({
                            "intent_fingerprint": row["intent_fingerprint"],
                            "verification_step_id": row["verification_step_id"],
                            "verified_fact": "exact_creator_visibility_note_body_and_sha_readback",
                            "terminal_step_id": row["terminal_step_id"],
                            "observed": receipt,
                        }) != row["evidence_sha256"]):
                    raise ValueError("changed activity receipt")
            except (ValueError, TypeError, KeyError) as exc:
                raise JsonGovernedMutationBoundaryError("ACTIVITY_NOTE_RECEIPT_UNTRUSTED") from exc
            latest[receipt["title"]] = receipt
        if len({r["note_id"] for r in latest.values()}) != len(latest):
            raise JsonGovernedMutationBoundaryError("ACTIVITY_NOTE_RECEIPT_ID_AMBIGUOUS")
        return latest


    def latest_gpt_note_receipt(self, *, client_id: str,
                                target_id: str) -> Mapping[str, Any] | None:
        """Latest independently verified GPT note identity/body, never authority."""
        rows = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id='gpt_insights_tech_assist' AND state='verified'"
            " AND verified_note_receipt_json IS NOT NULL ORDER BY rowid LIMIT 10001",
            (client_id, target_id),
        ).fetchall()
        if len(rows) > 10000:
            raise JsonGovernedMutationBoundaryError("GPT_NOTE_RECEIPT_LIMIT")
        latest = None
        for row in rows:
            try:
                receipt = json.loads(row["verified_note_receipt_json"])
                if (not isinstance(receipt, dict) or set(receipt) != {
                        "ticket_id", "client_id", "note_id", "creator_resource_id",
                        "body_sha256", "ticket_lifecycle_sha256", "title"}
                        or receipt["ticket_id"] != target_id or receipt["client_id"] != client_id
                        or type(receipt["note_id"]) is not int or receipt["note_id"] < 1
                        or type(receipt["creator_resource_id"]) is not int
                        or receipt["creator_resource_id"] < 1 or receipt["title"] != "GPT Insights"
                        or not all(isinstance(receipt[k], str) and re.fullmatch(
                            r"[0-9a-f]{64}", receipt[k]) for k in
                            ("body_sha256", "ticket_lifecycle_sha256"))):
                    raise ValueError("invalid GPT receipt")
                if (row["verification_step_id"] != "verify_note"
                        or row["terminal_step_id"] != "verified"
                        or _digest({
                            "intent_fingerprint": row["intent_fingerprint"],
                            "verification_step_id": row["verification_step_id"],
                            "verified_fact": "exact_note_creator_body_and_fingerprint_readback",
                            "terminal_step_id": row["terminal_step_id"],
                            "observed": receipt,
                        }) != row["evidence_sha256"]):
                    raise ValueError("changed GPT receipt")
            except (ValueError, TypeError, KeyError) as exc:
                raise JsonGovernedMutationBoundaryError("GPT_NOTE_RECEIPT_UNTRUSTED") from exc
            latest = receipt
        return latest

    def latest_append_note_receipt(self, *, document: PlaybookDocument,
                                   client_id: str, target_id: str) -> Mapping[str, Any] | None:
        """Verified historical append evidence for cache repair; never authority."""
        from .json_internal_note_projection import validate_append_state
        _note_need(document.payload.get("expected_state", {}).get("note_mode") == "append_history",
                   "NOTE_APPEND_DOCUMENT_REQUIRED")
        row = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id=? AND state='verified'"
            " AND verified_note_receipt_json IS NOT NULL ORDER BY rowid DESC LIMIT 1",
            (client_id, target_id, document.playbook_id),
        ).fetchone()
        if row is None:
            return None
        try:
            receipt = json.loads(row["verified_note_receipt_json"])
            if (not isinstance(receipt, dict) or set(receipt) != {
                    "ticket_id", "client_id", "note_id", "creator_resource_id", "title",
                    "body_sha256", "ticket_lifecycle_sha256", "append_state"}
                    or receipt["ticket_id"] != target_id or receipt["client_id"] != client_id
                    or type(receipt["note_id"]) is not int or receipt["note_id"] < 1
                    or type(receipt["creator_resource_id"]) is not int
                    or receipt["creator_resource_id"] < 1
                    or receipt["title"] != document.payload["expected_state"].get("append_note_title")
                    or not all(isinstance(receipt[k], str) and re.fullmatch(
                        r"[0-9a-f]{64}", receipt[k]) for k in
                        ("body_sha256", "ticket_lifecycle_sha256"))):
                raise ValueError("invalid append receipt")
            validate_append_state(receipt["append_state"])
            if (row["verification_step_id"] != "verify_note"
                    or row["terminal_step_id"] != "verified_complete"
                    or _digest({
                        "intent_fingerprint": row["intent_fingerprint"],
                        "verification_step_id": row["verification_step_id"],
                        "verified_fact": "exact_appended_note_creator_body_and_baseline_readback",
                        "terminal_step_id": row["terminal_step_id"],
                        "observed": receipt,
                    }) != row["evidence_sha256"]):
                raise ValueError("changed append receipt")
        except (ValueError, TypeError, KeyError) as exc:
            raise JsonGovernedMutationBoundaryError("NOTE_APPEND_RECEIPT_UNTRUSTED") from exc
        return receipt

    def latest_managed_note_receipt(self, *, document: PlaybookDocument,
                                    client_id: str, target_id: str):
        """Exact completed managed-note proof for cache repair and dependencies.

        This SELECT-only read uses the original immutable completion scope and
        declared verification graph. Historical incomplete receipts cannot
        silently become provenance for a new dependent action.
        """
        row = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id=? AND state='verified' AND verified_note_receipt_json IS NOT NULL"
            " ORDER BY rowid DESC LIMIT 1",
            (client_id, target_id, document.playbook_id)).fetchone()
        if row is None:
            return None
        record = dict(row)
        receipt = verified_managed_note_receipt(record, document=document)
        return {"receipt": receipt, "run_id": record["run_id"],
                "intent_fingerprint": record["intent_fingerprint"]}

    def pending_managed_note(self, *, document: PlaybookDocument,
                             client_id: str, target_id: str) -> JsonMutationPlan | None:
        """Recover the original exact pending intent; never mint a retry."""
        rows = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id=? AND state='indeterminate'"
            " AND capability IN ('service.ticket.note.create','service.ticket.note.update')",
            (client_id, target_id, document.playbook_id),
        ).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise JsonGovernedMutationBoundaryError("NOTE_PENDING_TARGET_AMBIGUOUS")
        row = rows[0]
        try:
            raw = row["pending_note_intent_json"]
            if not isinstance(raw, str) or not 0 < len(raw) <= 100000:
                raise ValueError("missing or oversized exact pending intent")
            data = json.loads(raw)
            data["expected_verified_fields"] = frozenset(data["expected_verified_fields"])
            plan = JsonMutationPlan(**data)
        except (ValueError, TypeError, KeyError) as exc:
            raise JsonGovernedMutationBoundaryError("NOTE_PENDING_INTENT_UNAVAILABLE") from exc
        _assert_projected_note_intent(plan, document)
        if any(row[k] != getattr(plan, k) for k in (
                "run_id", "step_id", "client_id", "target_id", "playbook_id",
                "playbook_version", "document_fingerprint", "intent_fingerprint",
                "capability")) or plan.client_id != client_id or plan.target_id != target_id:
            raise JsonGovernedMutationBoundaryError("NOTE_PENDING_INTENT_SCOPE_CHANGED")
        return plan

    def pending_handoff(self, *, document: PlaybookDocument,
                        client_id: str, target_id: str) -> JsonMutationPlan | None:
        """Read the original claim for bounded handoff recovery, never dispatch."""
        rows = self.db.execute(
            "SELECT * FROM json_mutation_checkpoints WHERE client_id=? AND target_id=?"
            " AND playbook_id=? AND state='indeterminate' AND capability='service.ticket.update'",
            (client_id, target_id, document.playbook_id),
        ).fetchall()
        if not rows:
            return None
        if len(rows) != 1 or (document.playbook_id != "unsupported_triage_human_review"
                and not _declared_note_handoff(document)):
            raise JsonGovernedMutationBoundaryError("HANDOFF_PENDING_TARGET_AMBIGUOUS")
        row = rows[0]
        try:
            raw = row["pending_handoff_intent_json"]
            if not isinstance(raw, str) or not 0 < len(raw) <= 32768:
                raise ValueError("exact original handoff intent unavailable")
            data = json.loads(raw)
            data["expected_verified_fields"] = frozenset(data["expected_verified_fields"])
            plan = JsonMutationPlan(**data)
        except (ValueError, TypeError, KeyError) as exc:
            raise JsonGovernedMutationBoundaryError("HANDOFF_PENDING_INTENT_UNAVAILABLE") from exc
        _assert_exact_mutation_intent(plan, document)
        _verification_contract(plan, document)
        if (plan.client_id != client_id or plan.target_id != target_id
                or any(row[key] != getattr(plan, key) for key in (
                    "run_id", "step_id", "client_id", "target_id", "playbook_id",
                    "playbook_version", "document_fingerprint", "intent_fingerprint",
                    "capability"))):
            raise JsonGovernedMutationBoundaryError("HANDOFF_PENDING_INTENT_SCOPE_CHANGED")
        return plan

    def close(self) -> None:
        self.db.close()


def _declared_note_handoff(document):
    return document.payload.get("expected_state", {}).get("ticket_transition") == "verified_note_to_human_review_v1"


def _source_bound_note(document):
    expected = document.payload.get("expected_state", {})
    return (expected.get("note_mode") == "managed_internal" or
            expected.get("note_mode") == "append_history" and _declared_note_handoff(document))


def _source_note_title(document):
    expected = document.payload["expected_state"]
    return expected.get("managed_note_title") if expected.get("note_mode") == "managed_internal" else expected.get("append_note_title")


def verified_managed_note_receipt(record: Mapping[str, Any], *,
                                  document: PlaybookDocument) -> Mapping[str, Any]:
    """Validate existing immutable managed-note completion without opening a DB.

    Both worker recovery and the SELECT-only hold-release reader use the same
    receipt, original scope and declared verifier checks. No historical record
    is migrated or backfilled by this pure reader.
    """
    from types import SimpleNamespace
    try:
        _note_need(record["state"] == "verified"
            and record.get("pending_note_intent_json") is None
            and record.get("pending_handoff_intent_json") is None
            and record["capability"] in {"service.ticket.note.create", "service.ticket.note.update"}
            and _source_bound_note(document), "MANAGED_RECEIPT_NOT_COMPLETE")
        verification, fact, terminal = _verification_contract(SimpleNamespace(**record), document)
        raw = record["verified_note_receipt_json"]
        _note_need(isinstance(raw, str) and 0 < len(raw) <= 100000,
                   "MANAGED_RECEIPT_UNAVAILABLE")
        receipt = json.loads(raw)
        appended = document.payload["expected_state"].get("note_mode") == "append_history"
        fields = {"ticket_id", "client_id", "note_id", "creator_resource_id", "title",
                  "body_sha256", "ticket_lifecycle_sha256", "source_identity_sha256",
                  "stable_source_sha256", "source_version"}
        if appended:
            fields.add("append_state")
        allowed_fields = (fields, fields | {"verified_source_version"}) if appended else (fields,)
        _note_need(isinstance(receipt, dict) and set(receipt) in allowed_fields,
                   "MANAGED_RECEIPT_FIELDS_INVALID")
        if "verified_source_version" in receipt:
            _note_need(isinstance(receipt["verified_source_version"], str)
                and 0 < len(receipt["verified_source_version"]) <= 256,
                "MANAGED_RECEIPT_VERIFIED_REVISION_INVALID")
        if appended:
            from .json_internal_note_projection import validate_append_state
            state = validate_append_state(receipt["append_state"])
            _note_need(state["source_version"] == receipt["source_version"],
                       "MANAGED_RECEIPT_APPEND_SOURCE_CHANGED")
        _note_need(receipt["ticket_id"] == record["target_id"]
            and receipt["client_id"] == record["client_id"]
            and type(receipt["note_id"]) is int and receipt["note_id"] > 0
            and type(receipt["creator_resource_id"]) is int and receipt["creator_resource_id"] > 0
            and receipt["title"] == _source_note_title(document)
            and all(isinstance(receipt[k], str) and re.fullmatch(r"[0-9a-f]{64}", receipt[k])
                    for k in ("body_sha256", "ticket_lifecycle_sha256",
                              "source_identity_sha256", "stable_source_sha256"))
            and isinstance(receipt["source_version"], str) and 0 < len(receipt["source_version"]) <= 256
            and record["verification_step_id"] == verification.step_id
            and record["terminal_step_id"] == terminal
            and record["verified_scope_sha256"] == verified_completion_scope_sha256(record)
            and record["evidence_sha256"] == _digest({
                "intent_fingerprint": record["intent_fingerprint"],
                "verification_step_id": verification.step_id, "verified_fact": fact,
                "terminal_step_id": terminal, "observed": receipt}),
            "MANAGED_RECEIPT_UNTRUSTED")
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise JsonGovernedMutationBoundaryError("MANAGED_RECEIPT_UNTRUSTED") from exc
    return receipt


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def build_json_mutation_plan(
    *,
    document: PlaybookDocument,
    run_id: str,
    client_id: str,
    target_id: str,
    step_id: str,
    trusted_facts: Mapping[str, Any],
    expected_verified_fields: frozenset[str],
    evidence_binding: Mapping[str, Any] | None = None,
) -> JsonMutationPlan:
    if not all(isinstance(v, str) and v.strip() and len(v) <= 128
               for v in (run_id, client_id, target_id, step_id)):
        raise JsonGovernedMutationBoundaryError("MUTATION_EXACT_IDENTITY_REQUIRED")
    if document.autonomy_activation != "shadow" or (
        document.payload.get("scope", {}).get("direct_provider_access") is not False
    ):
        raise JsonGovernedMutationBoundaryError("MUTATION_SOURCE_BOUNDARY_UNVERIFIED")
    if not isinstance(expected_verified_fields, frozenset) or not expected_verified_fields:
        raise JsonGovernedMutationBoundaryError("MUTATION_EXACT_VERIFICATION_FIELDS_REQUIRED")
    if not isinstance(trusted_facts, Mapping) or (
        str(trusted_facts.get("client_id") or "") != client_id or
        str(trusted_facts.get("target_id") or "") != target_id
    ):
        raise JsonGovernedMutationBoundaryError("MUTATION_TRUSTED_SCOPE_MISMATCH")
    interpreter = JsonPlaybookInterpreter(document)
    instruction = interpreter.instruction(step_id=step_id, facts=trusted_facts)
    if (instruction.step_type != "remediation" or
            not instruction.approval_required or
            instruction.approval_classification != "modifying" or
            not instruction.capability or
            instruction.capability not in document.capabilities):
        raise JsonGovernedMutationBoundaryError("MUTATION_NOT_EXACT_APPROVAL_BOUND")
    intent = {
        "run_id": run_id, "client_id": client_id, "target_id": target_id,
        "source_fingerprint": document.fingerprint,
        "step_id": instruction.step_id,
        "capability": instruction.capability,
        "arguments": dict(instruction.arguments),
        "approval_classification": instruction.approval_classification,
        "required_readback_fields": sorted(expected_verified_fields),
    }
    if evidence_binding is not None:
        evidence_binding = json.loads(_canonical(evidence_binding))
        intent["evidence_binding"] = evidence_binding
    digest = sha256(_canonical(intent).encode()).hexdigest()
    return JsonMutationPlan(
        run_id=run_id, client_id=client_id, target_id=target_id,
        document_fingerprint=document.fingerprint,
        playbook_id=document.playbook_id, playbook_version=document.version,
        step_id=instruction.step_id, capability=instruction.capability,
        arguments=dict(instruction.arguments),
        intent_fingerprint=digest,
        approval_classification="modifying",
        expected_verified_fields=expected_verified_fields,
        evidence_binding=evidence_binding,
    )


def _readback_verified(plan: JsonMutationPlan, response: Mapping[str, Any]) -> bool:
    data = response.get("data") if isinstance(response, Mapping) else None
    fields = data.get("jasonVerification") if isinstance(data, Mapping) else None
    if not isinstance(fields, Mapping):
        return False
    verified = fields.get("verifiedFields")
    if not isinstance(verified, list):
        return False
    return (fields.get("readbackVerified") is True and
            plan.expected_verified_fields.issubset(set(map(str, verified))))



def _verification_contract(plan: JsonMutationPlan, document: PlaybookDocument):
    """Validate the reviewed verifier and terminal graph, not provider success.

    Follow the existing interpreter's remediation -> verification -> decision
    -> terminal graph. The hypothetical true value below checks the shape of
    the declared success branch only; it never becomes a persisted run fact or
    authorization. The actual readback must succeed before complete() records
    a verified terminal.
    """
    from autonomous_remediation.playbook_document import validate_playbook_document
    if (validate_playbook_document(document.payload).fingerprint != document.fingerprint
            or document.fingerprint != plan.document_fingerprint
            or document.playbook_id != plan.playbook_id
            or document.version != plan.playbook_version):
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_DOCUMENT_CHANGED")
    try:
        target_id = int(plan.target_id)
    except (TypeError, ValueError) as exc:
        raise JsonGovernedMutationBoundaryError("MUTATION_TARGET_NOT_TICKET") from exc
    if target_id <= 0 or str(target_id) != plan.target_id:
        raise JsonGovernedMutationBoundaryError("MUTATION_TARGET_NOT_TICKET")
    profiles = {
        "unsupported_triage_human_review": (
            "service.ticket.search", {"resource_id": target_id, "page_size": 2},
            "exact_handoff_readback_verified", "handoff_complete"),
        "gpt_insights_tech_assist": (
            "service.ticket.notes.search", {"ticket_id": plan.target_id},
            "exact_note_creator_body_and_fingerprint_readback", "verified"),
        "jason_activity_log": (
            "service.ticket.notes.search", {"ticket_id": plan.target_id},
            "exact_creator_visibility_note_body_and_sha_readback", "verified_complete"),
    }
    if plan.capability == "service.ticket.update" and _declared_note_handoff(document):
        profiles[plan.playbook_id] = (
            "service.ticket.search", {"resource_id": target_id, "page_size": 2},
            "exact_handoff_readback_verified", "handoff_complete")
    if (plan.playbook_id not in profiles and
            document.payload.get("expected_state", {}).get("note_mode") == "append_history"):
        profiles[plan.playbook_id] = (
            "service.ticket.notes.search", {"ticket_id": plan.target_id},
            "exact_appended_note_creator_body_and_baseline_readback", "verified_complete")
    if (plan.playbook_id not in profiles and
            document.payload.get("expected_state", {}).get("note_mode") == "managed_internal"):
        profiles[plan.playbook_id] = (
            "service.ticket.notes.search", {"ticket_id": plan.target_id},
            "exact_managed_note_creator_body_and_fingerprint_readback", "verified_complete")
    if plan.playbook_id not in profiles:
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_PROFILE_UNSUPPORTED")
    capability, arguments, fact_name, terminal = profiles[plan.playbook_id]
    engine = JsonPlaybookInterpreter(document)
    facts = {"ticket_id": target_id, "target_id": plan.target_id, "client_id": plan.client_id}
    action = engine._steps.get(plan.step_id)
    if (not isinstance(action, Mapping) or action.get("type") != "remediation"
            or action.get("capability") != plan.capability
            or action.get("approval_required") is not True
            or action.get("approval_classification") != "modifying"):
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_ACTION_CHANGED")
    verification_id = engine.next_step(plan.step_id)
    raw = engine._steps.get(verification_id)
    if not isinstance(raw, Mapping) or raw.get("type") != "verification":
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_STEP_CHANGED")
    verification = engine.instruction(step_id=verification_id, facts=facts)
    if (verification.capability != capability or verification.arguments != arguments
            or verification.approval_required or capability not in document.capabilities):
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_SELECTOR_CHANGED")
    gate_id = engine.next_step(verification_id)
    gate = engine._steps.get(gate_id)
    if (not isinstance(gate, Mapping) or gate.get("type") != "decision"
            or gate.get("branches") != [{"when": {"fact": fact_name, "operator": "eq",
                                               "value": True}, "next": terminal}]):
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_GATE_CHANGED")
    positive = engine.instruction(step_id=gate_id, facts={**facts, fact_name: True})
    negative = engine.instruction(step_id=gate_id, facts=facts)
    if (positive.step_type != "complete" or positive.step_id != terminal
            or negative.step_type not in {"human_review", "escalate"}):
        raise JsonGovernedMutationBoundaryError("MUTATION_VERIFICATION_TERMINAL_CHANGED")
    return verification, fact_name, terminal


def _bounded_ticket_read(
    read_port: Any,
    *,
    plan: JsonMutationPlan,
    document: PlaybookDocument,
    checkpoint=None,
) -> Mapping[str, Any]:
    """Independent exact PSA readback; never trust action result alone."""
    if (str(getattr(read_port, "client_id", "") or
            getattr(read_port, "bound_client_id", "")) != plan.client_id):
        raise JsonGovernedMutationBoundaryError("MUTATION_READ_PORT_CLIENT_UNBOUND")
    if plan.capability != "service.ticket.update":
        raise JsonGovernedMutationBoundaryError("MUTATION_READBACK_CAPABILITY_UNSUPPORTED")
    try:
        ticket_id = int(plan.target_id)
    except (TypeError, ValueError) as exc:
        raise JsonGovernedMutationBoundaryError("MUTATION_TARGET_NOT_TICKET") from exc
    verification, _, _ = _verification_contract(plan, document)
    response = read_port.execute(verification.capability, dict(verification.arguments))
    if response.get("status") != "succeeded":
        raise JsonGovernedMutationBoundaryError("MUTATION_READBACK_UNAVAILABLE")
    # The existing search path provides a bounded collection, not a
    # single-resource response. Reuse the completeness guard also used
    # for exact managed-note searches.
    items = _note_records(response)
    if len(items) != 1:
        raise JsonGovernedMutationBoundaryError("MUTATION_READBACK_NOT_UNIQUE")
    ticket = items[0]
    expected = document.payload.get("expected_state", {})
    if (str(ticket.get("id")) != str(ticket_id)
            or str(ticket.get("companyID")) != plan.client_id
            or ticket.get("queueID") != expected.get("queue_id")
            or ticket.get("status") != expected.get("status_id")):
        raise JsonGovernedMutationBoundaryError("MUTATION_READBACK_STATE_MISMATCH")
    if _declared_note_handoff(document):
        receipt = read_declared_note_dependency(checkpoint=checkpoint, document=document, plan=plan)
        _note_need(_digest(_managed_note_stable_source(ticket)) == receipt["stable_source_sha256"],
                   "MUTATION_READBACK_SOURCE_CHANGED")
        verify_note_receipt_present(receipt, _note_records(read_port.execute(
            "service.ticket.notes.search", {"ticket_id": plan.target_id})))
    return dict(ticket)


def _validate_managed_note_dependency(value, client_id, target_id):
    keys = {"kind", "run_id", "playbook_id", "version", "fingerprint", "client_id", "target_id",
            "note_run_id", "note_proof_kind", "note_proof_id", "note_proof_sha256", "note_id", "note_creator_id", "body_sha256", "source_version",
            "source_identity_sha256", "stable_source_sha256"}
    if (not isinstance(value, Mapping) or set(value) != keys
            or value["kind"] != "verified_managed_note_dependency_v1"
            or value["client_id"] != client_id or value["target_id"] != target_id
            or value["note_proof_kind"] not in {"mutation", "observation"}
            or not isinstance(value["note_proof_id"], str)
            or re.fullmatch(r"[0-9a-f]{64}" if value["note_proof_kind"] == "mutation" else
                            r"managed-note-observation:[0-9a-f]{64}", value["note_proof_id"]) is None
            or type(value["note_id"]) is not int or value["note_id"] <= 0
            or type(value["note_creator_id"]) is not int or value["note_creator_id"] <= 0
            or not all(isinstance(value[k], str) and 0 < len(value[k]) <= 256 for k in
                       ("run_id", "note_run_id", "playbook_id", "version", "source_version"))
            or not all(isinstance(value[k], str) and re.fullmatch(r"[0-9a-f]{64}", value[k]) for k in
                       ("fingerprint", "note_proof_sha256", "body_sha256", "source_identity_sha256", "stable_source_sha256"))):
        raise JsonGovernedMutationBoundaryError("MUTATION_MANAGED_NOTE_DEPENDENCY_INVALID")


def _assert_exact_mutation_intent(
    plan: JsonMutationPlan, document: PlaybookDocument,
) -> None:
    """Recalculate immutable source/target/argument intent before any claim."""
    if plan.evidence_binding is not None:
        _validate_managed_note_dependency(plan.evidence_binding, plan.client_id, plan.target_id)
    if _declared_note_handoff(document):
        binding = plan.evidence_binding
        _note_need(isinstance(binding, Mapping) and binding["run_id"] == plan.run_id
            and binding["playbook_id"] == document.playbook_id
            and binding["version"] == document.version and binding["fingerprint"] == document.fingerprint,
            "MUTATION_NOTE_PRODUCER_REQUIRED")
    if (plan.playbook_id != document.playbook_id or
        plan.playbook_version != document.version or
        plan.document_fingerprint != document.fingerprint or
        plan.capability != "service.ticket.update" or
        plan.step_id != "handoff_update" or
        plan.expected_verified_fields != frozenset({"queueID", "status"})):
        raise JsonGovernedMutationBoundaryError("MUTATION_EXACT_SOURCE_INTENT_REQUIRED")
    try:
        ticket_id = int(plan.target_id)
    except (TypeError, ValueError) as exc:
        raise JsonGovernedMutationBoundaryError("MUTATION_EXACT_TARGET_REQUIRED") from exc
    if plan.arguments != {"payload": {
        "id": ticket_id, "queueID": "Help Desk I", "status": "Human Review"
    }}:
        raise JsonGovernedMutationBoundaryError("MUTATION_ACTION_TARGET_OR_FIELDS_CHANGED")
    intent = {
        "run_id": plan.run_id, "client_id": plan.client_id,
        "target_id": plan.target_id,
        "source_fingerprint": document.fingerprint,
        "step_id": plan.step_id, "capability": plan.capability,
        "arguments": dict(plan.arguments),
        "approval_classification": plan.approval_classification,
        "required_readback_fields": sorted(plan.expected_verified_fields),
        **({"evidence_binding": dict(plan.evidence_binding)} if plan.evidence_binding is not None else {}),
    }
    if (plan.approval_classification != "modifying" or
        sha256(_canonical(intent).encode()).hexdigest() != plan.intent_fingerprint):
        raise JsonGovernedMutationBoundaryError("MUTATION_INTENT_FINGERPRINT_CHANGED")


def _preflight_handoff(
    *,
    plan: JsonMutationPlan,
    document: PlaybookDocument,
    read_port: Any,
    source_snapshot: Mapping[str, Any],
    expected_note_body: str,
    source_status_label: str,
    review_reason: str,
    owned_by_jason: bool,
    checkpoint=None,
) -> None:
    """Build exact current ticket/managed-note facts from existing governed reads."""
    if (str(getattr(read_port, "client_id", "") or
            getattr(read_port, "bound_client_id", "")) != plan.client_id):
        raise JsonGovernedMutationBoundaryError("MUTATION_READ_PORT_CLIENT_UNBOUND")
    if _declared_note_handoff(document):
        receipt = read_declared_note_dependency(checkpoint=checkpoint, document=document, plan=plan)
        _note_need(owned_by_jason is True and source_status_label.casefold() in {"new", "in progress"},
                   "MUTATION_SOURCE_OWNERSHIP_REQUIRED")
        current = _note_read_ticket(read_port, selector=_note_ticket_selector(
            document, client_id=plan.client_id, target_id=plan.target_id),
            client_id=plan.client_id, target_id=plan.target_id)
        _note_need(_managed_note_source(current) == _managed_note_source(source_snapshot)
            and _digest(_managed_note_source(current)) == receipt["source_identity_sha256"]
            and (current.get("lastTrackedModificationDateTime") or current.get("lastActivityDate")) == verified_note_source_version(receipt)
            and _note_text_digest(expected_note_body) == receipt["body_sha256"],
            "MUTATION_NOTE_SOURCE_CHANGED")
        verify_note_receipt_present(receipt, _note_records(read_port.execute(
            "service.ticket.notes.search", {"ticket_id": plan.target_id})))
        return
    if plan.playbook_id != "unsupported_triage_human_review":
        raise JsonGovernedMutationBoundaryError("MUTATION_PREFLIGHT_NOT_IMPLEMENTED")
    if plan.capability != "service.ticket.update":
        raise JsonGovernedMutationBoundaryError("MUTATION_CAPABILITY_NOT_ALLOWED")
    try:
        ticket_id = int(plan.target_id)
    except (ValueError, TypeError) as exc:
        raise JsonGovernedMutationBoundaryError("MUTATION_INVALID_TICKET_ID") from exc
    allowlist = frozenset(document.payload.get("trigger", {}).get("exact_ticket_ids", ()))
    if ticket_id not in allowlist:
        raise JsonGovernedMutationBoundaryError("MUTATION_NOT_IN_SOURCE_PILOT")
    if str(source_snapshot.get("companyID")) != plan.client_id:
        raise JsonGovernedMutationBoundaryError("MUTATION_CLIENT_SCOPE_CHANGED")
    result = read_port.execute(
        "service.ticket.search", {"resource_id": ticket_id, "page_size": 2})
    notes = read_port.execute(
        "service.ticket.notes.search", {"ticket_id": ticket_id})
    try:
        evidence = handoff_identity_facts(
            source_snapshot=source_snapshot,
            source_queue="Jason",
            owned_by_jason=owned_by_jason,
            source_status_label=source_status_label,
            review_reason=review_reason,
            ticket_search_result=result,
            notes_search_result=notes,
            expected_note_body=expected_note_body,
            permitted_ticket_ids=allowlist,
        )
    except UntrustedTicketEvidence as exc:
        raise JsonGovernedMutationBoundaryError(
            "MUTATION_CURRENT_EVIDENCE_INCONCLUSIVE"
        ) from exc
    if evidence["ticket_id"] != ticket_id:
        raise JsonGovernedMutationBoundaryError("MUTATION_TARGET_CHANGED")


def dispatch_json_mutation_once(
    *,
    plan: JsonMutationPlan,
    document: PlaybookDocument,
    checkpoint: SQLiteJsonMutationCheckpoint,
    actions: GovernedAutonomyActionPort,
    read_port: Any,
    source_snapshot: Mapping[str, Any],
    expected_note_body: str,
    source_status_label: str,
    review_reason: str,
    owned_by_jason: bool,
) -> Mapping[str, Any]:
    """One-shot exact handoff, no automatic retry; existing authority required."""
    if (plan.document_fingerprint != document.fingerprint or
        plan.playbook_id != document.playbook_id or
        plan.playbook_version != document.version):
        raise JsonGovernedMutationBoundaryError("MUTATION_SOURCE_VERSION_CHANGED")
    _assert_exact_mutation_intent(plan, document)
    _verification_contract(plan, document)
    if getattr(actions, "client_id", None) != plan.client_id:
        raise JsonGovernedMutationBoundaryError("MUTATION_ACTION_PORT_CLIENT_UNBOUND")
    existing = checkpoint.read(plan)
    if existing is not None:
        state, new_claim = checkpoint.claim(plan)
        assert not new_claim
        return {
            "state": state, "provider_call_attempted": False,
            "requires_readback_reconciliation": state != "verified",
        }
    _preflight_handoff(
        plan=plan, document=document, read_port=read_port,
        source_snapshot=source_snapshot,
        expected_note_body=expected_note_body,
        source_status_label=source_status_label,
        review_reason=review_reason,
        owned_by_jason=owned_by_jason, checkpoint=checkpoint,
    )
    state, first = checkpoint.claim(plan)
    if not first:
        return {
            "state": state, "provider_call_attempted": False,
            "requires_readback_reconciliation": state != "verified",
        }
    scope = PlaybookScope(
        playbook_id=plan.playbook_id, playbook_version=plan.playbook_version,
        policy_id=f"playbook-autonomy:{plan.playbook_id}",
        required_action_capabilities=(plan.capability,),
    )
    try:
        response = actions.execute(scope, plan.capability, plan.arguments)
    except Exception:
        # Provider may have committed before a transport error. No retry.
        return {
            "state": "indeterminate", "provider_call_attempted": True,
            "requires_readback_reconciliation": True,
        }
    try:
        if not _readback_verified(plan, response):
            raise JsonGovernedMutationBoundaryError("MUTATION_ACTION_PROOF_INCOMPLETE")
        observed = _bounded_ticket_read(read_port, plan=plan, document=document, checkpoint=checkpoint)
    except Exception:
        return {
            "state": "indeterminate", "provider_call_attempted": True,
            "requires_readback_reconciliation": True,
        }
    checkpoint.complete(plan, document=document, evidence=observed)
    return {
        "state": "verified", "provider_call_attempted": True,
        "requires_readback_reconciliation": False,
    }


def reconcile_indeterminate_json_mutation(
    *,
    plan: JsonMutationPlan,
    document: PlaybookDocument,
    checkpoint: SQLiteJsonMutationCheckpoint,
    read_port: Any,
) -> bool:
    """Fresh independent governed PSA read; no caller-supplied success flags."""
    _assert_exact_mutation_intent(plan, document)
    _verification_contract(plan, document)
    existing = checkpoint.read(plan)
    if not existing or existing["state"] != "indeterminate":
        return False
    if (existing["intent_fingerprint"] != plan.intent_fingerprint or
        existing["client_id"] != plan.client_id or
        existing["target_id"] != plan.target_id or
        existing["document_fingerprint"] != document.fingerprint):
        raise JsonGovernedMutationBoundaryError("MUTATION_RECONCILE_SCOPE_CHANGED")
    try:
        observed = _bounded_ticket_read(
            read_port, plan=plan, document=document, checkpoint=checkpoint,
        )
    except JsonGovernedMutationBoundaryError:
        return False
    checkpoint.complete(plan, document=document, evidence=observed)
    return True


# Reuse the existing governed action gateway and one-shot checkpoint for
# internal-note projections. This is an internal, isolated source composition;
# it is not an MCP operation, approval issuer, or production dispatcher.
_NOTE_FIELDS = frozenset({
    "id", "ticketID", "creatorResourceID", "title", "description",
    "noteType", "publish",
})
_NOTE_CAPS = frozenset({"service.ticket.note.create", "service.ticket.note.update"})
_LIFECYCLE_FIELDS = (
    "id", "companyID", "queueID", "status", "assignedResourceID",
    "configurationItemID", "title", "description", "source",
)


def _digest(value: Any) -> str:
    return sha256(_canonical(value).encode()).hexdigest()


def _note_text_digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _note_need(value: bool, reason: str) -> None:
    if not value:
        raise JsonGovernedMutationBoundaryError(reason)


def _positive_id(value: Any) -> int:
    _note_need(type(value) in (int, str) and
               re.fullmatch(r"[1-9][0-9]{0,18}", str(value)) is not None,
               "NOTE_EXACT_ID_REQUIRED")
    return int(value)


def _note_lifecycle(ticket: Mapping[str, Any]) -> Mapping[str, Any]:
    _note_need(all(k in ticket for k in _LIFECYCLE_FIELDS),
               "NOTE_TICKET_SOURCE_FIELDS_MISSING")
    return {k: ticket[k] for k in _LIFECYCLE_FIELDS}


def _managed_note_source(ticket: Mapping[str, Any]):
    return {**_note_lifecycle(ticket), "ticketNumber": ticket.get("ticketNumber"),
            "contactID": ticket.get("contactID")}


def _managed_note_stable_source(ticket: Mapping[str, Any]):
    return {key: value for key, value in _managed_note_source(ticket).items()
            if key not in {"queueID", "status"}}


def _note_records(response: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    _note_need(isinstance(response, Mapping), "NOTE_GOVERNED_READ_INCOMPLETE")
    evidence = response.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    _note_need(response.get("status") == "succeeded" and isinstance(data, Mapping)
               and isinstance(data.get("items"), list),
               "NOTE_GOVERNED_READ_INCOMPLETE")
    items = data["items"]
    for part in (data, data.get("pageDetails", {}), data.get("jasonPagination", {})):
        _note_need(isinstance(part, Mapping) and not any(part.get(key) for key in
            ("has_more", "hasMore", "next_cursor", "nextCursor", "nextPageUrl", "next_page_url")),
            "NOTE_GOVERNED_READ_TRUNCATED")
        for key in ("total_count", "totalCount"):
            if key in part:
                _note_need(type(part[key]) is int and part[key] == len(items),
                           "NOTE_GOVERNED_READ_TRUNCATED")
    pagination = data.get("jasonPagination")
    page = data.get("pageDetails")
    if pagination is not None:
        _note_need(isinstance(pagination, Mapping) and not any(
            pagination.get(k) for k in ("has_more", "hasMore", "next_cursor",
                "nextCursor", "nextPageUrl", "next_page_url", "requestedLimitSatisfied")),
            "NOTE_GOVERNED_READ_TRUNCATED")
        if "itemCount" in pagination:
            _note_need(type(pagination["itemCount"]) is int
                       and pagination["itemCount"] == len(items),
                       "NOTE_GOVERNED_READ_TRUNCATED")
    if page is not None:
        _note_need(isinstance(page, Mapping) and not any(
            page.get(k) for k in ("nextPageUrl", "next_page_url", "nextCursor", "hasMore")),
            "NOTE_GOVERNED_READ_TRUNCATED")
        if "count" in page:
            _note_need(type(page["count"]) is int and page["count"] == len(items),
                       "NOTE_GOVERNED_READ_TRUNCATED")
        if "requestCount" in page:
            _note_need(type(page["requestCount"]) is int and page["requestCount"] > len(items),
                       "NOTE_GOVERNED_READ_TRUNCATED")
    _note_need(not any(data.get(k) for k in (
        "has_more", "hasMore", "next_cursor", "nextCursor", "nextPageUrl",
    )), "NOTE_GOVERNED_READ_TRUNCATED")
    for k in ("total_count", "totalCount"):
        if data.get(k) is not None:
            try:
                count = int(data[k])
            except (ValueError, TypeError) as exc:
                raise JsonGovernedMutationBoundaryError("NOTE_READ_COUNT_INVALID") from exc
            _note_need(count == len(items), "NOTE_GOVERNED_READ_TRUNCATED")
    _note_need(all(isinstance(x, Mapping) for x in items), "NOTE_READ_ITEM_INVALID")
    return items


def _note_ticket_selector(document: PlaybookDocument, *, client_id: str,
                          target_id: str) -> Mapping[str, Any]:
    """Resolve the exact reviewed ticket read, including recovery selectors."""
    ticket_id = _positive_id(target_id)
    first = JsonPlaybookInterpreter(document).instruction(facts={
        "client_id": client_id, "target_id": target_id, "ticket_id": ticket_id})
    allowed = {
        "service.ticket.read": {"ticket_id": target_id},
        "service.ticket.search": {"resource_id": ticket_id, "page_size": 2},
    }
    _note_need(first.step_id == "read_ticket" and first.step_type == "diagnostic"
               and not first.approval_required and first.capability in document.capabilities
               and first.capability in allowed
               and _canonical(dict(first.arguments)) == _canonical(allowed[first.capability]),
               "NOTE_REVIEWED_TICKET_SELECTOR_CHANGED")
    return {"step_id": first.step_id, "capability": first.capability,
            "arguments": dict(first.arguments)}


def _note_read_ticket(reads: Any, *, selector: Mapping[str, Any],
                      client_id: str, target_id: str) -> Mapping[str, Any]:
    _note_need(getattr(reads, "client_id", None) == client_id,
               "NOTE_READ_PORT_CLIENT_UNBOUND")
    response = reads.execute(selector["capability"], selector["arguments"])
    if selector["capability"] == "service.ticket.search":
        _note_need(isinstance(response, Mapping), "NOTE_GOVERNED_READ_INCOMPLETE")
        try:
            return exact_ticket_search_record(response, ticket_id=target_id,
                                              client_id=client_id)
        except UntrustedTicketEvidence as exc:
            raise JsonGovernedMutationBoundaryError("NOTE_" + str(exc)) from exc
    items = _note_records(response)
    _note_need(len(items) == 1 and str(items[0].get("id")) == target_id
               and str(items[0].get("companyID")) == client_id,
               "NOTE_CURRENT_TICKET_SCOPE_CHANGED")
    return items[0]


def _note_current_ticket(reads: Any, *, plan: JsonMutationPlan,
                         document: PlaybookDocument) -> Mapping[str, Any]:
    selector = _note_ticket_selector(document, client_id=plan.client_id,
                                    target_id=plan.target_id)
    return _note_read_ticket(reads, selector=selector, client_id=plan.client_id,
                             target_id=plan.target_id)


def _note_current_title(reads: Any, *, plan: JsonMutationPlan,
                        verification=None) -> Mapping[str, Any] | None:
    from .managed_ticket_notes import exact_named_note, ManagedTicketNoteError
    _note_need(getattr(reads, "client_id", None) == plan.client_id,
               "NOTE_READ_PORT_CLIENT_UNBOUND")
    if verification is None:
        capability, arguments = "service.ticket.notes.search", {
            "ticket_id": _positive_id(plan.target_id)}
    else:
        capability, arguments = verification.capability, dict(verification.arguments)
    items = _note_records(reads.execute(capability, arguments))
    try:
        return exact_named_note(items, title=plan.arguments["payload"]["title"])
    except ManagedTicketNoteError as exc:
        raise JsonGovernedMutationBoundaryError("NOTE_MANAGED_TITLE_NOT_UNIQUE") from exc


def _note_payload(document: PlaybookDocument, arguments: Mapping[str, Any],
                  capability: str, target_id: str) -> Mapping[str, Any]:
    _note_need(capability in _NOTE_CAPS and isinstance(arguments, Mapping)
               and set(arguments) == {"payload"} and isinstance(arguments["payload"], Mapping),
               "NOTE_EXACT_INTERNAL_PAYLOAD_REQUIRED")
    payload = arguments["payload"]
    keys = {"ticketID", "title", "description", "noteType", "publish"}
    if capability == "service.ticket.note.update":
        keys.add("id")
    _note_need(set(payload) == keys and type(payload.get("ticketID")) is int
               and str(payload["ticketID"]) == target_id
               and type(payload.get("noteType")) is int and payload["noteType"] == 3
               and type(payload.get("publish")) is int and payload["publish"] == 2
               and isinstance(payload.get("description"), str) and bool(payload["description"].strip())
               and isinstance(payload.get("title"), str),
               "NOTE_EXACT_INTERNAL_PAYLOAD_REQUIRED")
    if "id" in keys:
        _positive_id(payload["id"])
    expected = document.payload["expected_state"]
    if document.playbook_id == "gpt_insights_tech_assist":
        _note_need(payload["title"] == expected["base_note_title"],
                   "NOTE_REVIEWED_TITLE_CHANGED")
    elif document.playbook_id == "jason_activity_log":
        base = expected["activity_note_title"]
        _note_need(payload["title"] == base or re.fullmatch(
            re.escape(base) + r" (?:[2-9]|[1-9][0-9]+)", payload["title"]) is not None,
            "NOTE_REVIEWED_TITLE_CHANGED")
    elif expected.get("note_mode") == "managed_internal":
        _note_need(payload["title"] == expected.get("managed_note_title")
                   and expected.get("internal_note_type") == 3 and expected.get("publish") == 2,
                   "NOTE_REVIEWED_MANAGED_CONTRACT_CHANGED")
    elif expected.get("note_mode") == "append_history":
        _note_need(capability == "service.ticket.note.create"
                   and payload["title"] == expected.get("append_note_title")
                   and expected.get("internal_note_type") == 3 and expected.get("publish") == 2,
                   "NOTE_REVIEWED_APPEND_CONTRACT_CHANGED")
    else:
        raise JsonGovernedMutationBoundaryError("NOTE_PROJECTION_SOURCE_UNSUPPORTED")
    return payload


def _note_projection_contract(document: PlaybookDocument, projection: Any):
    from .json_activity_projection import ActivityProjectionIntent
    from .json_gpt_insights_projection import GptInsightProjection
    from .json_internal_note_projection import AppendInternalNoteProjection, ManagedInternalNoteProjection
    if (type(projection) is ManagedInternalNoteProjection and
            document.payload["expected_state"].get("note_mode") == "managed_internal"):
        return (projection.prior_sha256, projection.revised_sha256, "projection_gate",
                "verified_managed_note_disposition", "verified_exact_note_mutation_arguments",
                "exact_promoted_internal_note_create", "exact_promoted_owned_internal_note_update")
    if (type(projection) is AppendInternalNoteProjection and
            document.payload["expected_state"].get("note_mode") == "append_history"):
        return (None, projection.revised_sha256, "append_gate",
                "verified_append_disposition", "verified_exact_note_mutation_arguments",
                "exact_promoted_internal_note_append", "append_update_forbidden")
    if (document.playbook_id == "gpt_insights_tech_assist"
        and type(projection) is GptInsightProjection):
        return (projection.previous_sha256, projection.revised_sha256, "classify",
                "verified_material_disposition", "trusted_exact_note_mutation_arguments",
                "exact_promoted_jason_internal_note_create",
                "exact_promoted_jason_owned_internal_note_update")
    if (document.playbook_id == "jason_activity_log"
        and type(projection) is ActivityProjectionIntent):
        return (projection.prior_sha256, projection.revised_sha256, "projection_gate",
                "verified_projection_disposition", "verified_exact_note_mutation_arguments",
                "exact_owner_promotion_and_intent_bound",
                "exact_jason_internal_note_owned_and_promotion_bound")
    raise JsonGovernedMutationBoundaryError("NOTE_TRUSTED_PROJECTION_REQUIRED")


def _note_scope(plan_or_doc, capability: str) -> PlaybookScope:
    return PlaybookScope(
        playbook_id=plan_or_doc.playbook_id,
        playbook_version=(plan_or_doc.version if isinstance(plan_or_doc, PlaybookDocument)
                          else plan_or_doc.playbook_version),
        policy_id=f"playbook-autonomy:{plan_or_doc.playbook_id}",
        required_action_capabilities=(capability,),
    )


def build_projected_managed_note_plan(
    *, document: PlaybookDocument, projection: Any, run_id: str,
    client_id: str, target_id: str, source_snapshot: Mapping[str, Any],
    creator_resource_id: int, actions: GovernedAutonomyActionPort,
) -> JsonMutationPlan:
    """Bind an existing server-owned projection to an exact JSON instruction.

    Call only with the existing trusted GPT Insights/Activity projector's
    output and source snapshot. No caller-supplied approval facts are accepted.
    A fresh same-client ticket/notes read is still required before dispatch.
    """
    from autonomous_remediation.playbook_document import validate_playbook_document
    _note_need(validate_playbook_document(document.payload).fingerprint == document.fingerprint,
               "NOTE_DOCUMENT_CHANGED")
    _note_need(getattr(actions, "client_id", None) == client_id,
               "NOTE_ACTION_PORT_CLIENT_UNBOUND")
    _note_need(str(source_snapshot.get("id")) == target_id
               and str(source_snapshot.get("companyID")) == client_id,
               "NOTE_SOURCE_TICKET_SCOPE_CHANGED")
    creator = _positive_id(creator_resource_id)
    prior, revised, gate, disposition_fact, args_fact, create_fact, update_fact = (
        _note_projection_contract(document, projection))
    disposition = projection.disposition
    _note_need(disposition in {"create", "update"}
               and projection.capability == f"service.ticket.note.{disposition}",
               "NOTE_PROJECTION_NOT_MUTATING")
    payload = _note_payload(document, projection.arguments, projection.capability, target_id)
    _note_need(revised == _note_text_digest(payload["description"])
               and ((disposition == "create" and prior is None) or (
                   disposition == "update" and isinstance(prior, str)
                   and re.fullmatch(r"[0-9a-f]{64}", prior) is not None
                   and prior != revised)), "NOTE_PROJECTION_HASH_CHANGED")
    # The existing gateway checks the exact current version/capability
    # promotion. It checks again at actual dispatch. No approval is minted.
    actions._standing_policy(_note_scope(document, projection.capability), projection.capability)
    binding = {
        "kind": "managed_internal_note_v1", "creator_resource_id": creator,
        "prior_sha256": prior, "revised_sha256": revised,
        "ticket_snapshot_sha256": _digest(source_snapshot),
        "ticket_lifecycle_sha256": _digest(_note_lifecycle(source_snapshot)),
        "ticket_read": _note_ticket_selector(document, client_id=client_id,
                                             target_id=target_id),
    }
    if _source_bound_note(document):
        binding["source_identity_sha256"] = _digest(_managed_note_source(source_snapshot))
        binding["stable_source_sha256"] = _digest(_managed_note_stable_source(source_snapshot))
        binding["source_version"] = source_snapshot.get("lastTrackedModificationDateTime") or source_snapshot.get("lastActivityDate")
    if document.payload["expected_state"].get("note_mode") == "append_history":
        from .json_internal_note_projection import validate_append_baseline, validate_append_state
        binding["append_baseline"] = list(validate_append_baseline(projection.baseline))
        binding["append_state"] = validate_append_state(projection.state_binding)
    facts = {
        "client_id": client_id, "target_id": target_id,
        disposition_fact: disposition, args_fact: dict(projection.arguments),
        create_fact if disposition == "create" else update_fact: True,
    }
    plan = build_json_mutation_plan(
        document=document, run_id=run_id, client_id=client_id, target_id=target_id,
        step_id=gate, trusted_facts=facts, expected_verified_fields=_NOTE_FIELDS,
        evidence_binding=binding,
    )
    _assert_projected_note_intent(plan, document)
    return plan


def _assert_projected_note_intent(plan: JsonMutationPlan, document: PlaybookDocument) -> None:
    from autonomous_remediation.playbook_document import validate_playbook_document
    _note_need(validate_playbook_document(document.payload).fingerprint == document.fingerprint
               and plan.playbook_id == document.playbook_id
               and plan.playbook_version == document.version
               and plan.document_fingerprint == document.fingerprint
               and document.autonomy_activation == "shadow"
               and document.payload.get("scope", {}).get("direct_provider_access") is False
               and plan.approval_classification == "modifying"
               and plan.expected_verified_fields == _NOTE_FIELDS
               and plan.capability in document.capabilities,
               "NOTE_EXACT_DOCUMENT_INTENT_REQUIRED")
    _note_need(all(isinstance(x, str) and x.strip() and len(x) <= 128 for x in (
        plan.run_id, plan.client_id, plan.target_id, plan.step_id)),
        "NOTE_EXACT_IDENTITY_REQUIRED")
    payload = _note_payload(document, plan.arguments, plan.capability, plan.target_id)
    step = next((s for s in document.payload["steps"] if s["id"] == plan.step_id), None)
    _note_need(isinstance(step, Mapping) and step.get("type") == "remediation"
               and step.get("capability") == plan.capability
               and step.get("approval_required") is True
               and step.get("approval_classification") == "modifying",
               "NOTE_EXACT_STEP_REQUIRED")
    expected_arg = ("trusted_exact_note_mutation_arguments"
                    if document.playbook_id == "gpt_insights_tech_assist"
                    else "verified_exact_note_mutation_arguments")
    _note_need(step.get("arguments") == {"$fact": expected_arg},
               "NOTE_REVIEWED_STEP_ARGUMENTS_CHANGED")
    binding = plan.evidence_binding
    binding_keys = {
        "kind", "creator_resource_id", "prior_sha256", "revised_sha256",
        "ticket_snapshot_sha256", "ticket_lifecycle_sha256",
    }
    append_mode = document.payload["expected_state"].get("note_mode") == "append_history"
    managed_mode = _source_bound_note(document)
    source_keys = {"source_identity_sha256", "stable_source_sha256", "source_version"} if managed_mode else set()
    allowed_keys = ((binding_keys | {"ticket_read", "append_baseline", "append_state"} | source_keys,)
        if append_mode else (binding_keys | {"ticket_read"} | source_keys,) if managed_mode else
        (binding_keys, binding_keys | {"ticket_read"}))
    _note_need(isinstance(binding, Mapping) and set(binding) in allowed_keys
        and binding["kind"] == "managed_internal_note_v1",
        "NOTE_EVIDENCE_BINDING_REQUIRED")
    if managed_mode:
        _note_need(isinstance(binding["source_version"], str) and 0 < len(binding["source_version"]) <= 256
                   and isinstance(binding["stable_source_sha256"], str)
                   and re.fullmatch(r"[0-9a-f]{64}", binding["stable_source_sha256"])
                   and isinstance(binding["source_identity_sha256"], str) and
                   re.fullmatch(r"[0-9a-f]{64}", binding["source_identity_sha256"]),
                   "NOTE_SOURCE_IDENTITY_HASH_CHANGED")
    if append_mode:
        from .json_internal_note_projection import validate_append_baseline, validate_append_state
        validate_append_baseline(binding["append_baseline"])
        validate_append_state(binding["append_state"])
        _note_need(plan.capability == "service.ticket.note.create", "NOTE_APPEND_UPDATE_FORBIDDEN")
    selector = _note_ticket_selector(document, client_id=plan.client_id,
                                    target_id=plan.target_id)
    # Historical persisted plans predate the selector field and used only the
    # original exact ticket-read document. Never infer a successor search for
    # those plans or allow a search document to omit its durable selector.
    _note_need(("ticket_read" in binding
                and _canonical(binding["ticket_read"]) == _canonical(selector))
               or ("ticket_read" not in binding
                   and selector["capability"] == "service.ticket.read"),
               "NOTE_TICKET_SELECTOR_BINDING_CHANGED")
    _positive_id(binding["creator_resource_id"])
    _note_need(all(isinstance(binding[k], str) and re.fullmatch(r"[0-9a-f]{64}", binding[k])
                   for k in ("revised_sha256", "ticket_snapshot_sha256", "ticket_lifecycle_sha256"))
               and binding["revised_sha256"] == _note_text_digest(payload["description"]),
               "NOTE_EVIDENCE_HASH_CHANGED")
    prior = binding["prior_sha256"]
    _note_need((plan.capability == "service.ticket.note.create" and prior is None) or (
        plan.capability == "service.ticket.note.update" and isinstance(prior, str)
        and re.fullmatch(r"[0-9a-f]{64}", prior) is not None and prior != binding["revised_sha256"]),
        "NOTE_PRIOR_BINDING_CHANGED")
    intent = {
        "run_id": plan.run_id, "client_id": plan.client_id, "target_id": plan.target_id,
        "source_fingerprint": document.fingerprint, "step_id": plan.step_id,
        "capability": plan.capability, "arguments": dict(plan.arguments),
        "approval_classification": plan.approval_classification,
        "required_readback_fields": sorted(plan.expected_verified_fields),
        "evidence_binding": dict(binding),
    }
    _note_need(_digest(intent) == plan.intent_fingerprint, "NOTE_INTENT_FINGERPRINT_CHANGED")


def _note_check_owned(note: Mapping[str, Any], plan: JsonMutationPlan) -> int:
    payload = plan.arguments["payload"]
    binding = plan.evidence_binding
    note_id = _positive_id(note.get("id"))
    _note_need(str(note.get("ticketID")) == plan.target_id
               and str(note.get("creatorResourceID")) == str(binding["creator_resource_id"])
               and note.get("title") == payload["title"]
               and type(note.get("noteType")) is int and note["noteType"] == 3
               and type(note.get("publish")) is int and note["publish"] == 2
               and isinstance(note.get("description"), str)
               and ("id" not in payload or note_id == payload["id"]),
               "NOTE_OWNER_VISIBILITY_OR_ID_CHANGED")
    return note_id


def _note_append_records(reads: Any, *, plan: JsonMutationPlan, verification=None):
    from .json_internal_note_projection import append_note_baseline
    arguments = (verification.arguments if verification is not None
                 else {"ticket_id": plan.target_id})
    notes = _note_records(reads.execute("service.ticket.notes.search", arguments))
    baseline = append_note_baseline(notes, ticket_id=int(plan.target_id),
                                    title=plan.arguments["payload"]["title"])
    return notes, baseline


def _note_preflight(reads: Any, plan: JsonMutationPlan,
                    document: PlaybookDocument) -> None:
    current = _note_current_ticket(reads, plan=plan, document=document)
    _note_need(_digest(current) == plan.evidence_binding["ticket_snapshot_sha256"],
               "NOTE_TICKET_SNAPSHOT_CHANGED")
    if "append_baseline" in plan.evidence_binding:
        _, current_baseline = _note_append_records(reads, plan=plan)
        _note_need(_canonical(list(current_baseline)) == _canonical(plan.evidence_binding["append_baseline"]),
                   "NOTE_APPEND_BASELINE_CHANGED")
        return
    prior = _note_current_title(reads, plan=plan)
    if plan.capability == "service.ticket.note.create":
        _note_need(prior is None, "NOTE_CREATE_TITLE_ALREADY_EXISTS")
    else:
        _note_need(prior is not None, "NOTE_UPDATE_TARGET_MISSING")
        _note_check_owned(prior, plan)
        _note_need(_note_text_digest(prior["description"]) == plan.evidence_binding["prior_sha256"],
                   "NOTE_PRIOR_BODY_CHANGED")
        if plan.playbook_id == "jason_activity_log":
            _note_need(bool(prior["description"]) and
                       plan.arguments["payload"]["description"].startswith(prior["description"]),
                       "NOTE_ACTIVITY_APPEND_ONLY_REQUIRED")


def _note_after(reads: Any, plan: JsonMutationPlan,
                document: PlaybookDocument) -> Mapping[str, Any]:
    current = _note_current_ticket(reads, plan=plan, document=document)
    _note_need(_digest(_note_lifecycle(current)) == plan.evidence_binding["ticket_lifecycle_sha256"],
               "NOTE_TICKET_LIFECYCLE_CHANGED")
    if "source_identity_sha256" in plan.evidence_binding:
        _note_need(_digest(_managed_note_source(current)) == plan.evidence_binding["source_identity_sha256"],
                   "NOTE_SOURCE_IDENTITY_CHANGED")
    verification, _, _ = _verification_contract(plan, document)
    if "append_baseline" in plan.evidence_binding:
        notes, current_baseline = _note_append_records(reads, plan=plan, verification=verification)
        before = {row["note_id"]: row["record_sha256"] for row in plan.evidence_binding["append_baseline"]}
        after = {row["note_id"]: row["record_sha256"] for row in current_baseline}
        _note_need(all(after.get(ident) == digest for ident, digest in before.items()),
                   "NOTE_APPEND_BASELINE_CHANGED")
        added = set(after) - set(before)
        _note_need(len(added) == 1, "NOTE_APPEND_NEW_ID_NOT_UNIQUE")
        note_id = next(iter(added))
        note = next(note for note in notes if str(note["id"]) == str(note_id))
    else:
        note = _note_current_title(reads, plan=plan, verification=verification)
    _note_need(note is not None, "NOTE_READBACK_MISSING")
    note_id = _note_check_owned(note, plan)
    _note_need(note["description"] == plan.arguments["payload"]["description"]
               and _note_text_digest(note["description"]) == plan.evidence_binding["revised_sha256"],
               "NOTE_READBACK_BODY_MISMATCH")
    verified_revision = current.get("lastTrackedModificationDateTime") or current.get("lastActivityDate")
    dependent_append = _declared_note_handoff(document) and "append_baseline" in plan.evidence_binding
    if dependent_append:
        _note_need(isinstance(verified_revision, str) and 0 < len(verified_revision) <= 256,
                   "NOTE_VERIFIED_SOURCE_REVISION_MISSING")
    return {"ticket_id": plan.target_id, "client_id": plan.client_id, "note_id": note_id,
            "title": plan.arguments["payload"]["title"],
            "creator_resource_id": plan.evidence_binding["creator_resource_id"],
            "body_sha256": plan.evidence_binding["revised_sha256"],
            "ticket_lifecycle_sha256": plan.evidence_binding["ticket_lifecycle_sha256"],
            **({"source_identity_sha256": plan.evidence_binding["source_identity_sha256"],
                "source_version": plan.evidence_binding["source_version"],
                "stable_source_sha256": plan.evidence_binding["stable_source_sha256"]}
               if "source_identity_sha256" in plan.evidence_binding else {}),
            **({"append_state": dict(plan.evidence_binding["append_state"])}
               if "append_baseline" in plan.evidence_binding else {}),
            # Observed at the first exact original-effect verification, not a
            # claim that the note alone caused a provider timestamp change.
            **({"verified_source_version": verified_revision} if dependent_append else {})}


def _note_connector_receipt(response: Mapping[str, Any], plan: JsonMutationPlan,
                            observed: Mapping[str, Any]) -> None:
    data = response.get("data")
    v = data.get("jasonVerification") if isinstance(data, Mapping) else None
    _note_need(isinstance(v, Mapping) and v.get("readbackVerified") is True
               and _positive_id(v.get("ticketNoteId")) == observed["note_id"],
               "NOTE_CONNECTOR_READBACK_MISSING")
    if plan.capability == "service.ticket.note.create":
        _note_need(str(v.get("creatorResourceId")) == str(observed["creator_resource_id"])
                   and v.get("impersonatorRecorded") is False,
                   "NOTE_CONNECTOR_CREATOR_MISMATCH")
    else:
        _note_need(str(v.get("ticketId")) == plan.target_id
                   and str(v.get("ownerResourceId")) == str(observed["creator_resource_id"])
                   and v.get("priorSha256") == plan.evidence_binding["prior_sha256"]
                   and v.get("revisedSha256") == observed["body_sha256"],
                   "NOTE_CONNECTOR_UPDATE_PROOF_MISMATCH")


def dispatch_projected_managed_note_once(
    *, plan: JsonMutationPlan, document: PlaybookDocument,
    checkpoint: SQLiteJsonMutationCheckpoint, actions: GovernedAutonomyActionPort,
    read_port: Any,
) -> Mapping[str, Any]:
    """Reuse one exact governed action and independent provider readback."""
    _assert_projected_note_intent(plan, document)
    _verification_contract(plan, document)
    _note_need(getattr(actions, "client_id", None) == plan.client_id
               and getattr(read_port, "client_id", None) == plan.client_id,
               "NOTE_GOVERNED_PORT_CLIENT_UNBOUND")
    if checkpoint.read(plan) is not None:
        state, first = checkpoint.claim(plan)
        assert not first
        return {"state": state, "provider_call_attempted": False}
    scope = _note_scope(plan, plan.capability)
    actions._standing_policy(scope, plan.capability)
    _note_preflight(read_port, plan, document)
    state, first = checkpoint.claim(plan)
    if not first:
        return {"state": state, "provider_call_attempted": False}
    try:
        response = actions.execute(scope, plan.capability, plan.arguments)
        observed = _note_after(read_port, plan, document)
        _note_connector_receipt(response, plan, observed)
    except Exception:
        # A committed provider change may be hidden by a transport failure.
        # Recovery is independent readback only, never another dispatch.
        return {"state": "indeterminate", "provider_call_attempted": True}
    checkpoint.complete(plan, document=document, evidence=observed)
    return {"state": "verified", "provider_call_attempted": True}


def reconcile_projected_managed_note(
    *, plan: JsonMutationPlan, document: PlaybookDocument,
    checkpoint: SQLiteJsonMutationCheckpoint, read_port: Any,
) -> bool:
    _assert_projected_note_intent(plan, document)
    _verification_contract(plan, document)
    row = checkpoint.read(plan)
    if not row or row["state"] != "indeterminate":
        return False
    existing = checkpoint.existing_claim(plan, document=document)
    if existing["state"] != "indeterminate":
        return False
    try:
        observed = _note_after(read_port, plan, document)
    except Exception:
        return False
    checkpoint.complete(plan, document=document, evidence=observed)
    return True


def observe_current_managed_note(
    *, document, producer_run_id, client_id, target_id, source_version,
    source_snapshot, body, creator_resource_id, last_owned_sha256, read_port, state_path,
):
    """Record fresh read-only adoption of an already verified owned note.

    This is an immutable observation in the existing JSON run store. It creates
    no mutation claim, approval, provider action or manufactured write receipt.
    """
    from autonomous_remediation.json_shadow_integration import SQLiteJsonShadowState
    from .json_internal_note_projection import plan_managed_internal_note
    from .managed_ticket_notes import exact_named_note
    from autonomous_remediation.playbook_document import validate_playbook_document
    _note_need(validate_playbook_document(document.payload).fingerprint == document.fingerprint
               and document.autonomy_activation == "shadow"
               and document.payload.get("scope", {}).get("direct_provider_access") is False,
               "NOTE_OBSERVATION_DOCUMENT_CHANGED")
    expected = document.payload.get("expected_state", {})
    _note_need(source_version == (source_snapshot.get("lastTrackedModificationDateTime") or source_snapshot.get("lastActivityDate"))
               and _source_bound_note(document)
               and isinstance(source_version, str) and 0 < len(source_version) <= 256,
               "NOTE_OBSERVATION_SCOPE_INVALID")
    _note_need(isinstance(producer_run_id, str) and
               re.fullmatch(r"registered-ticket:[0-9a-f]{64}", producer_run_id),
               "NOTE_OBSERVATION_PRODUCER_INVALID")
    selector = _note_ticket_selector(document, client_id=client_id, target_id=target_id)
    history = []

    class ObservedReads:
        client_id = read_port.client_id
        def execute(self, capability, arguments):
            result = read_port.execute(capability, arguments)
            _note_need(result.get("status") == "succeeded"
                       and result.get("capability") == capability
                       and isinstance(result.get("correlation_id"), str)
                       and 0 < len(result["correlation_id"]) <= 256,
                       "NOTE_OBSERVATION_READ_IDENTITY_MISSING")
            history.append({"capability": capability, "arguments": dict(arguments),
                "correlation_id": result["correlation_id"], "response_sha256": _digest(result)})
            return result

    reads = ObservedReads()
    current = _note_read_ticket(reads, selector=selector, client_id=client_id, target_id=target_id)
    _note_need(current == source_snapshot, "NOTE_OBSERVATION_SOURCE_CHANGED")
    response = reads.execute("service.ticket.notes.search", {"ticket_id": target_id})
    title = _source_note_title(document)
    revised = _note_text_digest(body)
    if expected.get("note_mode") == "append_history":
        from .json_internal_note_projection import append_note_baseline
        notes = _note_records(response)
        append_note_baseline(notes, ticket_id=int(target_id), title=title)
        matching = [n for n in notes if n.get("title") == title and n.get("description") == body]
        _note_need(last_owned_sha256 == revised and len(matching) == 1,
                   "NOTE_OBSERVATION_NOT_CURRENT")
        note = matching[0]
        _note_need(str(note.get("creatorResourceID")) == str(creator_resource_id)
            and type(note.get("noteType")) is int and note["noteType"] == 3
            and type(note.get("publish")) is int and note["publish"] == 2,
            "NOTE_OBSERVATION_OWNER_CHANGED")
    else:
        projection = plan_managed_internal_note(ticket_id=int(target_id),
            title=title, body=body, notes_response=response,
            creator_resource_id=creator_resource_id, last_owned_sha256=last_owned_sha256)
        _note_need(projection.disposition == "current", "NOTE_OBSERVATION_NOT_CURRENT")
        note = exact_named_note(_note_records(response), title=title)
    _note_need(_note_read_ticket(reads, selector=selector, client_id=client_id, target_id=target_id) == current,
               "NOTE_OBSERVATION_SOURCE_CHANGED")
    terminal = _current_note_terminal(document)
    _note_need(terminal.step_type == "complete" and terminal.step_id == "current",
               "NOTE_OBSERVATION_TERMINAL_CHANGED")
    receipt = {"ticket_id": target_id, "client_id": client_id, "note_id": _positive_id(note["id"]),
        "creator_resource_id": creator_resource_id, "title": title,
        "body_sha256": revised, "ticket_lifecycle_sha256": _digest(_note_lifecycle(current)),
        "source_identity_sha256": _digest(_managed_note_source(current)),
        "stable_source_sha256": _digest(_managed_note_stable_source(current)), "source_version": source_version}
    facts = {"kind": "managed_internal_note_observation_v1", "producer_run_id": producer_run_id,
        "playbook_version": document.version, "source_version": source_version,
        "source_snapshot_sha256": _digest(current), "receipt": receipt}
    row = {"playbook_id": document.playbook_id, "fingerprint": document.fingerprint,
        "client_id": client_id, "target_id": target_id, "status": "observation_complete",
        "step_id": terminal.step_id, "facts_json": _canonical(facts), "history_json": _canonical(history),
        "due_at": None}
    observation_id = "managed-note-observation:" + _digest(row)
    state = SQLiteJsonShadowState(state_path)
    try:
        state.put_observation_once({"run_id": observation_id, **row})
    finally:
        state.close()
    return {"kind": "observation", "observation_id": observation_id,
        "producer_run_id": producer_run_id, "source_version": source_version, "receipt": receipt}


def read_managed_note_observation(*, checkpoint, observation_id, document,
                                 producer_run_id, client_id, target_id):
    """Validate one original observation without initializing or migrating state."""
    _note_need(isinstance(observation_id, str) and
        re.fullmatch(r"managed-note-observation:[0-9a-f]{64}", observation_id),
        "NOTE_OBSERVATION_ID_INVALID")
    row = checkpoint.db.execute("SELECT * FROM json_shadow_runs WHERE run_id=?",
                                (observation_id,)).fetchone()
    _note_need(row is not None, "NOTE_OBSERVATION_MISSING")
    row = dict(row)
    ident = row.pop("run_id")
    _note_need(ident == "managed-note-observation:" + _digest(row)
        and row["playbook_id"] == document.playbook_id and row["fingerprint"] == document.fingerprint
        and row["client_id"] == client_id and row["target_id"] == target_id
        and row["status"] == "observation_complete" and row["step_id"] == "current"
        and row["due_at"] is None, "NOTE_OBSERVATION_SCOPE_CHANGED")
    facts, history = json.loads(row["facts_json"]), json.loads(row["history_json"])
    _note_need(isinstance(facts, dict) and set(facts) == {"kind", "producer_run_id",
        "playbook_version", "source_version", "source_snapshot_sha256", "receipt"}
        and facts["kind"] == "managed_internal_note_observation_v1"
        and facts["producer_run_id"] == producer_run_id and facts["playbook_version"] == document.version
        and isinstance(facts["source_version"], str) and 0 < len(facts["source_version"]) <= 256
        and re.fullmatch(r"[0-9a-f]{64}", str(facts["source_snapshot_sha256"])),
        "NOTE_OBSERVATION_FACTS_CHANGED")
    selector = _note_ticket_selector(document, client_id=client_id, target_id=target_id)
    expected_reads = [(selector["capability"], selector["arguments"]),
                      ("service.ticket.notes.search", {"ticket_id": target_id}),
                      (selector["capability"], selector["arguments"])]
    _note_need(isinstance(history, list) and len(history) == 3, "NOTE_OBSERVATION_READS_CHANGED")
    for entry, (cap, args) in zip(history, expected_reads):
        _note_need(isinstance(entry, dict) and set(entry) == {
            "capability", "arguments", "correlation_id", "response_sha256"}
            and entry["capability"] == cap and entry["arguments"] == args
            and isinstance(entry["correlation_id"], str) and 0 < len(entry["correlation_id"]) <= 256
            and re.fullmatch(r"[0-9a-f]{64}", str(entry["response_sha256"])),
            "NOTE_OBSERVATION_READS_CHANGED")
    receipt = facts["receipt"]
    _note_need(isinstance(receipt, dict) and set(receipt) == {
        "ticket_id", "client_id", "note_id", "creator_resource_id", "title",
        "body_sha256", "ticket_lifecycle_sha256", "source_identity_sha256", "stable_source_sha256", "source_version"}
        and receipt["ticket_id"] == target_id and receipt["client_id"] == client_id
        and type(receipt["note_id"]) is int and receipt["note_id"] > 0
        and type(receipt["creator_resource_id"]) is int and receipt["creator_resource_id"] > 0
        and receipt["source_version"] == facts["source_version"]
        and receipt["title"] == _source_note_title(document)
        and all(re.fullmatch(r"[0-9a-f]{64}", str(receipt[key])) for key in
            ("body_sha256", "ticket_lifecycle_sha256", "source_identity_sha256", "stable_source_sha256")),
        "NOTE_OBSERVATION_RECEIPT_CHANGED")
    terminal = _current_note_terminal(document)
    _note_need(terminal.step_type == "complete" and terminal.step_id == "current",
               "NOTE_OBSERVATION_TERMINAL_CHANGED")
    return {"kind": "observation", "observation_id": observation_id,
        "producer_run_id": producer_run_id, "source_version": facts["source_version"], "receipt": receipt}


def _current_note_terminal(document):
    appended = document.payload["expected_state"].get("note_mode") == "append_history"
    return JsonPlaybookInterpreter(document).instruction(
        step_id="append_gate" if appended else "projection_gate",
        facts={"verified_append_disposition" if appended else "verified_managed_note_disposition": "current"})


def verified_note_source_version(receipt):
    """Revision atomically retained at effect verification; old receipts stay strict."""
    return receipt.get("verified_source_version", receipt["source_version"])


def managed_note_dependency(*, document, producer_run_id, proof, client_id, target_id):
    """Exact prerequisite identity from a retained mutation or read observation."""
    receipt = proof["receipt"]
    observation = proof.get("kind") == "observation"
    return {"kind": "verified_managed_note_dependency_v1", "run_id": producer_run_id,
        "playbook_id": document.playbook_id, "version": document.version,
        "fingerprint": document.fingerprint, "client_id": client_id, "target_id": target_id,
        "note_run_id": producer_run_id if observation else proof["run_id"],
        "note_proof_kind": "observation" if observation else "mutation",
        "note_proof_id": proof["observation_id"] if observation else proof["intent_fingerprint"],
        "note_proof_sha256": _digest(proof), "note_id": receipt["note_id"],
        "note_creator_id": receipt["creator_resource_id"], "body_sha256": receipt["body_sha256"],
        "source_version": verified_note_source_version(receipt),
        "source_identity_sha256": receipt["source_identity_sha256"],
        "stable_source_sha256": receipt["stable_source_sha256"]}


def read_declared_note_dependency(*, checkpoint, document, plan):
    """Verify the original same-document note proof; no new read/authority claim."""
    _note_need(checkpoint is not None and _declared_note_handoff(document),
               "MUTATION_NOTE_CHECKPOINT_REQUIRED")
    value = plan.evidence_binding
    _validate_managed_note_dependency(value, plan.client_id, plan.target_id)
    if value["note_proof_kind"] == "observation":
        proof = read_managed_note_observation(checkpoint=checkpoint,
            observation_id=value["note_proof_id"], document=document,
            producer_run_id=plan.run_id, client_id=plan.client_id, target_id=plan.target_id)
    else:
        row = checkpoint.db.execute("SELECT * FROM json_mutation_checkpoints WHERE "
            "run_id=? AND intent_fingerprint=? AND client_id=? AND target_id=?",
            (value["note_run_id"], value["note_proof_id"], plan.client_id, plan.target_id)).fetchone()
        _note_need(row is not None, "MUTATION_NOTE_PROOF_MISSING")
        receipt = verified_managed_note_receipt(dict(row), document=document)
        proof = {"receipt": receipt, "run_id": row["run_id"],
                 "intent_fingerprint": row["intent_fingerprint"]}
    _note_need(value == managed_note_dependency(document=document, producer_run_id=plan.run_id,
        proof=proof, client_id=plan.client_id, target_id=plan.target_id)
        and value["note_run_id"] == plan.run_id, "MUTATION_NOTE_PROOF_CHANGED")
    return proof["receipt"]


def verify_note_receipt_present(receipt, notes):
    """Fresh exact original note; later same-title or replaced records cannot substitute."""
    from .json_internal_note_projection import append_note_baseline
    append_note_baseline(notes, ticket_id=int(receipt["ticket_id"]), title=receipt["title"])
    matches = [n for n in notes if str(n.get("id")) == str(receipt["note_id"])]
    _note_need(len(matches) == 1, "MUTATION_NOTE_PROOF_NOT_CURRENT")
    note = matches[0]
    _note_need(str(note.get("ticketID")) == receipt["ticket_id"]
        and str(note.get("creatorResourceID")) == str(receipt["creator_resource_id"])
        and note.get("title") == receipt["title"]
        and type(note.get("noteType")) is int and note["noteType"] == 3
        and type(note.get("publish")) is int and note["publish"] == 2
        and isinstance(note.get("description"), str)
        and _note_text_digest(note["description"]) == receipt["body_sha256"],
        "MUTATION_NOTE_PROOF_NOT_CURRENT")
    return note
