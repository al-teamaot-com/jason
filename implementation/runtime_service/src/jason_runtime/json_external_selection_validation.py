"""Read-only validation for the fixed three-consumer ticket selection publisher.

This is the same parser, registered bindings and document validator used by the
normal worker. It neither constructs an application nor creates authority/state.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore
from .json_registered_shadow import ReviewedShadowPolicyFile
from .json_registered_ticket_worker import RegisteredTicketBinding, default_registered_ticket_bindings
from .json_playbook_readonly_preprod import _validate_shadow_document
from . import json_activity_worker as activity, json_vulscan_worker as split

REGISTRY = Path("/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3")
PROMOTIONS = Path("/var/lib/jason/ticket-core/playbook-autonomy.sqlite3")
WORK = Path("/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3")
QUESTIONS = WORK.with_name("client-questions.sqlite3")
POLICY = Path("/etc/jason-owner-release/coordinated-readback/registered-json-selection-policy.json")
CONSUMERS = ("jason-runtime", "jason-mcp-pilot", "jason-pmv4-ticket-core")


def need(value, code):
    if not value:
        raise PermissionError("EXTERNAL_JSON_SELECTION_" + code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


@contextmanager
def readonly(path):
    path = Path(path)
    info = path.lstat()
    need(path.is_absolute() and path.resolve(strict=True) == path
         and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
         and info.st_uid == os.getuid() and not info.st_mode & 0o022, "STORE_CUSTODY")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


class ParsedPolicy:
    def __init__(self, raw):
        self.rows = ReviewedShadowPolicyFile.parse_bytes(raw)
        self.holds = ReviewedShadowPolicyFile.ticket_holds(self.rows)

    def entries(self):
        return self.rows

    def legacy_ticket_holds(self):
        return self.holds


def binding_rows(policy):
    return sorted([dict(playbook_id=r.selection.playbook_id, version=r.selection.version,
        fingerprint=r.selection.fingerprint, client_id=r.selection.client_id,
        target_id=r.selection.target_id, allowed_read_capabilities=sorted(r.selection.allowed_read_capabilities),
        enabled=r.enabled, selector_context=dict(r.selector_context)) for r in policy.entries()],
        key=lambda r: (r["playbook_id"], r["client_id"], r["target_id"]))


def selection_proof(policy, registry):
    rows = binding_rows(policy)
    versions = []
    for playbook_id, version in sorted({(r["playbook_id"], r["version"]) for r in rows}):
        record = registry.get(playbook_id, version)
        need(record is not None, "STAGED_VERSION_MISSING")
        need(all(r["fingerprint"] == record.document.fingerprint for r in rows
            if (r["playbook_id"], r["version"]) == (playbook_id, version)), "IMMUTABLE_FINGERPRINT")
        for row in [r for r in rows if (r["playbook_id"], r["version"]) == (playbook_id, version)]:
            context = row["selector_context"]
            need("target_type" not in context or context["target_type"] == record.document.target_type,
                 "DOCUMENT_TARGET_TYPE")
            if record.document.target_type == "ticket":
                need(context.get("target_type") == "ticket" and context.get("legacy_ticket_hold") == "true",
                     "TICKET_HOLD_REQUIRED")
        versions.append(dict(playbook_id=playbook_id, version=version,
            fingerprint=record.document.fingerprint, created_by=record.created_by, created_at=record.created_at))
    # Raw policy hashing is supplied by the caller; this describes parsed semantics.
    return dict(bindings_sha256=digest(rows), bindings=rows,
        ticket_holds={str(k): v for k, v in sorted(policy.holds.items())}, versions=versions)


def _supported(policy):
    factory = default_registered_ticket_bindings()
    need(type(factory) is tuple and all(type(item) is RegisteredTicketBinding for item in factory),
         "ACTUAL_BINDING_FACTORY")
    bindings = {item.playbook_id: item for item in factory}
    need(len(bindings) == len(factory), "DUPLICATE_BINDING")
    selector = SimpleNamespace(policy=policy)
    delegated = {}
    for item in activity.RegisteredJsonActivityProjection.selections(selector):
        key = item.entry.selection
        delegated[(key.playbook_id, key.client_id, key.target_id)] = activity.WRITES
    for item in split.RegisteredJsonVulscanSplit.selections(selector):
        key = item.entry.selection
        delegated[(key.playbook_id, key.client_id, key.target_id)] = split.WRITES
    for row in policy.entries():
        binding = bindings.get(row.selection.playbook_id)
        if binding:
            binding.validate_context(row)
    return bindings, delegated


def _finite_promotion(db, row, writes, now):
    sel = row.selection
    values = db.execute("SELECT payload FROM playbook_autonomy_approvals WHERE playbook_id=? "
        "AND playbook_version=? AND policy_id=? LIMIT 1001",
        (sel.playbook_id, sel.version, "playbook-autonomy:" + sel.playbook_id)).fetchall()
    need(len(values) <= 1000, "PROMOTION_SCOPE_UNBOUNDED")
    # Invoke the normal store's SELECT-only matching methods on this already
    # query-only connection. Its ambiguity semantics include wider/subset and
    # indefinite records; an exact-looking record cannot hide those conflicts.
    reader = SimpleNamespace(_connection=db, _decode=SQLitePlaybookAutonomyApprovalStore._decode)
    scope = dict(playbook_id=sel.playbook_id, playbook_version=sel.version,
                 policy_id="playbook-autonomy:" + sel.playbook_id, now=now)
    try:
        matches = [SQLitePlaybookAutonomyApprovalStore.find_approved(reader, capability=cap, **scope)
                   for cap in sorted(writes)]
        record = SQLitePlaybookAutonomyApprovalStore.find_scope_approved(
            reader, required_capabilities=writes, **scope)
    except ValueError as exc:
        raise PermissionError("EXTERNAL_JSON_SELECTION_PROMOTION_AMBIGUOUS") from exc
    need(record is not None and matches and all(item == record for item in matches)
         and record.expires_at is not None and record.approved_at <= now < record.expires_at
         and set(record.allowed_capabilities) == set(writes), "EXACT_FINITE_PROMOTION_REQUIRED")
    return dict(approval_id=record.approval_id, approved_at=record.approved_at.isoformat(),
        expires_at=record.expires_at.isoformat(),
        record_sha256=sha256(SQLitePlaybookAutonomyApprovalStore._encode(record).encode()).hexdigest())


def _rows(db, query, parameters):
    values = db.execute(query + " LIMIT 10001", parameters).fetchall()
    need(len(values) <= 10000, "CLAIM_HISTORY_UNBOUNDED")
    return [dict(value) for value in values]


def _settled_mutation(row, registry):
    """Validate the immutable graph and the retained observed receipt, SELECT only.

    Old hash-only terminals cannot reconstruct their observation. They remain a
    hold until the original governed flow supplies sufficient evidence.
    """
    from .json_governed_mutation_bridge import (
        _verification_contract, _digest, verified_completion_scope_sha256,
    )
    from .json_internal_note_projection import validate_append_state
    try:
        if (row["state"] != "verified" or registry is None
                or row.get("pending_note_intent_json") is not None
                or row.get("pending_handoff_intent_json") is not None
                or not all(isinstance(row.get(k), str) and re.fullmatch(r"[0-9a-f]{64}", row[k])
                           for k in ("document_fingerprint", "intent_fingerprint", "evidence_sha256"))
                or not isinstance(row.get("run_id"), str) or not 0 < len(row["run_id"]) <= 128
                or row.get("verified_scope_sha256") != verified_completion_scope_sha256(row)):
            return False
        record = registry.get(row["playbook_id"], row["playbook_version"])
        if record is None:
            return False
        verification, fact, terminal = _verification_contract(SimpleNamespace(**row), record.document)
        if row["verification_step_id"] != verification.step_id or row["terminal_step_id"] != terminal:
            return False
        raw = row.get("verified_note_receipt_json")
        from .json_governed_mutation_bridge import _declared_note_handoff, _source_bound_note
        if row["capability"] in {"service.ticket.note.create", "service.ticket.note.update"} and _source_bound_note(record.document):
            from .json_governed_mutation_bridge import verified_managed_note_receipt
            verified_managed_note_receipt(row, document=record.document)
            return True
        if (record.document.playbook_id == "unsupported_triage_human_review"
                or row["capability"] == "service.ticket.update" and _declared_note_handoff(record.document)):
            # Its original exact action/verifier/evidence was atomically bound
            # at completion; this branch does not infer an observation from a flag.
            return raw is None
        if not isinstance(raw, str) or not 0 < len(raw) <= 100000:
            return False
        receipt = json.loads(raw)
        fields = {"ticket_id", "client_id", "note_id", "creator_resource_id", "title",
                  "body_sha256", "ticket_lifecycle_sha256"}
        expected = record.document.payload["expected_state"]
        appended = expected.get("note_mode") == "append_history"
        if appended:
            fields.add("append_state")
        if (not isinstance(receipt, dict) or set(receipt) != fields
                or receipt["ticket_id"] != row["target_id"] or receipt["client_id"] != row["client_id"]
                or type(receipt["note_id"]) is not int or receipt["note_id"] <= 0
                or type(receipt["creator_resource_id"]) is not int or receipt["creator_resource_id"] <= 0
                or not all(isinstance(receipt[k], str) and re.fullmatch(r"[0-9a-f]{64}", receipt[k])
                           for k in ("body_sha256", "ticket_lifecycle_sha256"))):
            return False
        title = receipt["title"]
        if appended:
            if title != expected.get("append_note_title") or row["capability"] != "service.ticket.note.create":
                return False
            validate_append_state(receipt["append_state"])
        elif record.document.playbook_id == "jason_activity_log":
            base = expected["activity_note_title"]
            if not isinstance(title, str) or re.fullmatch(re.escape(base) + r"(?: (?:[2-9]|[1-9][0-9]+))?", title) is None:
                return False
        elif record.document.playbook_id == "gpt_insights_tech_assist":
            if title != expected["base_note_title"]:
                return False
        else:
            return False
        return _digest(dict(intent_fingerprint=row["intent_fingerprint"], verification_step_id=verification.step_id,
            verified_fact=fact, terminal_step_id=terminal, observed=receipt)) == row["evidence_sha256"]
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return False


def claim_guard(work_db, question_db, targets, *, registry=None):
    """Inspect only existing target receipts. Never migrate or create a DB."""
    result = {}
    with readonly(work_db) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for ticket, client in sorted(targets.items()):
            material = {}
            pending = False
            if "json_mutation_checkpoints" in tables:
                rows = _rows(db, "SELECT * FROM json_mutation_checkpoints WHERE target_id=? ORDER BY run_id,step_id",
                             (str(ticket),))
                material["mutations"] = rows
                for row in rows:
                    need(str(row["client_id"]) == str(client), "CLAIM_CLIENT_CHANGED")
                    pending |= not _settled_mutation(row, registry)
            if "ticket_split_source_plans" in tables:
                # A retained source plan without a completed exact split remains
                # a hold. Provider-committed children may have no local ID yet.
                rows = _rows(db, "SELECT * FROM ticket_split_source_plans WHERE source_ticket_id=?",
                             (ticket,))
                material["split_plans"] = rows
                if rows:
                    intents = _rows(db, "SELECT * FROM ticket_split_intents WHERE source_ticket_id=? ORDER BY operation_key",
                                    (ticket,))
                    material["split_intents"] = intents
                    completion = [r for r in intents if r["operation_key"] == "source-completion"]
                    pending |= (len(completion) != 1 or completion[0]["state"] != "verified"
                                or completion[0]["verified_id"] != ticket
                                or any(r["state"] != "verified" for r in intents))
                    # Matching selection/activation proof is checked below by
                    # the caller before a completed split can release its hold.
            result[str(ticket)] = dict(client_id=client, pending=bool(pending),
                                       evidence_sha256=digest(material), split=bool(material.get("split_plans")))
    if question_db is not None and os.path.lexists(question_db):
        with readonly(question_db) as db:
            for ticket, client in sorted(targets.items()):
                rows = _rows(db, "SELECT ticket_id,company_id,question_id,evidence_hash,state,json_binding_json,"
                    "outbound_note_id,reply_note_id,resumed_at FROM client_question_requests "
                    "WHERE ticket_id=? AND json_binding_json!='' ORDER BY question_id,evidence_hash", (ticket,))
                need(all(r["company_id"] == client for r in rows), "QUESTION_CLIENT_CHANGED")
                prior = result[str(ticket)]
                # The current provider contract cannot prove question-specific
                # delivery and original JSON continuation. A historical state
                # label/timestamp is not an exact completion receipt.
                prior["pending"] |= bool(rows)
                prior["evidence_sha256"] = digest([prior["evidence_sha256"], rows])
    return result


def validate_transition(before_raw, after_raw, *, registry, promotion_db, work_db,
                        question_db=None, now=None):
    now = now or datetime.now(timezone.utc)
    need(now.tzinfo is not None, "AWARE_CLOCK")
    before, after = ParsedPolicy(before_raw), ParsedPolicy(after_raw)
    left, right = selection_proof(before, registry), selection_proof(after, registry)
    left["policy_sha256"] = digest(json.loads(before_raw))
    right["policy_sha256"] = digest(json.loads(after_raw))
    bindings, supported = _supported(after)
    old = {(r["playbook_id"], r["client_id"], r["target_id"]): r for r in left["bindings"]}
    new = {(r["playbook_id"], r["client_id"], r["target_id"]): r for r in right["bindings"]}
    changed = [key for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
    need(bool(changed), "SEMANTIC_CHANGE_REQUIRED")
    targets = {}
    for key in changed:
        prior, proposed = old.get(key), new.get(key)
        for row in (prior, proposed):
            if row is not None:
                need(row["selector_context"].get("target_type") == "ticket"
                     and row["selector_context"].get("legacy_ticket_hold") == "true", "EXACT_TICKET_DOMAIN")
                ticket, client = int(row["target_id"]), int(row["client_id"])
                need(ticket not in targets or targets[ticket] == client, "CLIENT_REBIND_FORBIDDEN")
                targets[ticket] = client
        if prior is None:
            need(proposed["enabled"] is False, "NEW_HOLD_MUST_BE_DISABLED")
        elif proposed is None:
            need(prior["enabled"] is False, "DISABLE_BEFORE_HOLD_REMOVAL")
        elif proposed["enabled"]:
            need(prior == dict(proposed, enabled=prior["enabled"]), "DISABLED_EXACT_BASELINE_REQUIRED")
    # A hold belongs to the ticket/client, not to an arbitrary one of several
    # entries. Every material edit still binds pending intents to its old scope.
    claims = claim_guard(work_db, question_db, targets, registry=registry)
    for key in changed:
        prior, proposed = old.get(key), new.get(key)
        ticket = key[2]
        enable_only = prior is not None and proposed is not None and prior == dict(proposed, enabled=prior["enabled"])
        need(not claims[ticket]["pending"] or enable_only and str(ticket) in right["ticket_holds"],
             "ORIGINAL_JSON_CLAIM_UNRESOLVED")
        if str(ticket) not in right["ticket_holds"] and claims[ticket]["split"]:
            # Read the existing retained verifier, including the exact original
            # activation and source request; a payload intent alone cannot release.
            from .ticket_split_runtime import SQLiteTicketSplitStore, TicketSplitExecutor
            store = SQLiteTicketSplitStore(work_db, read_only=True)
            try:
                selector = SimpleNamespace(policy=before)
                candidates = [item for item in split.RegisteredJsonVulscanSplit.selections(selector)
                              if str(item.review.ticket_id) == ticket]
                need(len(candidates) == 1, "RETAINED_SPLIT_SELECTION_REQUIRED")
                item = candidates[0]
                active = registry.active(item.entry.selection.playbook_id)
                need(active is not None and active.document.version == item.entry.selection.version
                     and active.document.fingerprint == item.entry.selection.fingerprint, "RETAINED_SPLIT_ACTIVATION")
                checker = SimpleNamespace(split_store=store, _binding=split.RegisteredJsonVulscanSplit._binding)
                split.RegisteredJsonVulscanSplit._retained_request(checker, item, active)
                intent = TicketSplitExecutor.digest({"capability": "service.ticket.update",
                    "arguments": {"payload": {"id": item.review.ticket_id, "status": item.review.complete_status_id}}})
                receipt = store.operation(item.review.ticket_id, "source-completion", intent)
                need(receipt and receipt["state"] == "verified" and receipt["verified_id"] == item.review.ticket_id,
                     "RETAINED_SPLIT_COMPLETION")
            finally:
                store.close()
    authority = []
    with readonly(promotion_db) as promotions:
        for row in after.entries():
            sel = row.selection
            if not row.enabled or dict(row.selector_context).get("target_type") != "ticket":
                continue
            record = registry.get(sel.playbook_id, sel.version)
            active = registry.active(sel.playbook_id)
            need(active is not None and active.document.version == sel.version
                 and active.document.fingerprint == sel.fingerprint, "EXACT_ACTIVE_VERSION")
            document = record.document
            reads = frozenset(s["capability"] for s in document.payload["steps"]
                if s.get("type") in ("diagnostic", "verification") and s.get("capability"))
            writes = frozenset(s["capability"] for s in document.payload["steps"]
                if s.get("type") in ("remediation", "document") and s.get("capability"))
            binding = bindings.get(sel.playbook_id)
            expected = binding.action_capabilities if binding else supported.get((sel.playbook_id, sel.client_id, sel.target_id))
            need(expected is not None and writes == expected and reads == sel.allowed_read_capabilities
                 and set(document.capabilities) == reads | writes, "ACTUAL_WORKER_BINDING")
            if binding:
                need(reads == binding.read_capabilities, "EXACT_REGISTERED_READS")
            _validate_shadow_document(document, allowed_read_capabilities=reads, allow_mutation_planning=True)
            promotion = _finite_promotion(promotions, row, writes, now)
            authority.append(dict(playbook_id=sel.playbook_id, version=sel.version,
                client_id=sel.client_id, target_id=sel.target_id, fingerprint=sel.fingerprint,
                activated_by=active.activated_by, activated_at=active.activated_at, promotion=promotion))
    return dict(selection_before=left, selection_after=right, authority_bindings=authority,
        claim_guard=claims, registered_bindings=[dict(playbook_id=name,
            read_capabilities=sorted(binding.read_capabilities), action_capabilities=sorted(binding.action_capabilities))
            for name, binding in sorted(bindings.items())],
        delegated_playbook_ids=["jason_activity_log", "vulscan_multi_device_split"])
