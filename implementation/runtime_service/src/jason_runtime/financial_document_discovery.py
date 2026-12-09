"""Phase 1 financial evidence discovery over existing governed mail reads.

No provider access, scheduler, new database, or financial mutation lives here.
Unknown ownership is never promoted to AOT finance; personal documents are not
persisted. Callers supply established governed read functions and audit state.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Callable, Mapping

_REQUIRED = {"issuer", "account_type", "last4", "legal_owner", "ledger_account_id",
             "evidence_ref", "verification_status"}


def validate_policy(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Reject unverified identity claims and invalid operational configuration."""
    if policy.get("schema_version") != 1 or type(policy.get("enabled")) is not bool:
        raise ValueError("Phase 1 policy must be schema 1 and disabled until governed activation")
    mailboxes = policy.get("approved_mailboxes")
    if not isinstance(mailboxes, list) or not mailboxes or any(
        not isinstance(m, str) or "@" not in m or m != m.strip().lower() for m in mailboxes
    ) or len(mailboxes) != len(set(mailboxes)):
        raise ValueError("exact distinct approved mailbox addresses required")
    rules = policy.get("detection_rules")
    if not isinstance(rules, dict) or any(not isinstance(rules.get(k), list) or not rules[k] or
       any(not isinstance(v, str) or not v.strip() or len(v) > 64 for v in rules[k])
       for k in ("subject_keywords", "allowed_extensions", "document_types")):
        raise ValueError("detection rules require configured nonempty string lists")
    if any(not ext.startswith(".") for ext in rules["allowed_extensions"]):
        raise ValueError("file extensions require leading dot")
    mappings = policy.get("account_mappings")
    if not isinstance(mappings, list):
        raise ValueError("account_mappings must be a list")
    seen = set()
    for entry in mappings:
        if not isinstance(entry, dict) or not _REQUIRED <= set(entry):
            raise ValueError("incomplete account mapping")
        if entry["verification_status"] not in ("verified", "candidate", "rejected"):
            raise ValueError("invalid account mapping status")
        if not isinstance(entry["last4"], str) or not re.fullmatch(r"[0-9]{4}", entry["last4"]):
            raise ValueError("account last4 must be four digits")
        if entry["verification_status"] == "verified" and not all(
            isinstance(entry[k], str) and entry[k].strip() for k in _REQUIRED - {"verification_status"}
        ):
            raise ValueError("verified mapping needs independent owner/account/ledger evidence")
        key = tuple(str(entry[k]).strip().casefold() for k in ("issuer", "account_type", "last4"))
        if key in seen:
            raise ValueError("colliding account identities must be resolved before activation")
        seen.add(key)
    return dict(policy)


def verified_business_account(facts: Mapping[str, Any], policy: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Match independently extracted document identity, never mailbox or issuer alone."""
    required = ("issuer", "account_type", "last4", "legal_owner")
    if not all(isinstance(facts.get(k), str) and facts[k].strip() for k in required):
        return None
    hits = [
        mapping for mapping in policy["account_mappings"]
        if mapping["verification_status"] == "verified"
        and all(str(mapping[k]).strip().casefold() == facts[k].strip().casefold() for k in required)
    ]
    return hits[0] if len(hits) == 1 else None


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode("utf-8")).hexdigest()


def discover(
    *, policy: Mapping[str, Any], mailbox: str, start: str, end: str,
    search: Callable[..., Mapping[str, Any]],
    read: Callable[..., Mapping[str, Any]],
    attachments: Callable[..., Mapping[str, Any]],
    extract_identity: Callable[[Mapping[str, Any], list[Mapping[str, Any]]], Mapping[str, Any]],
    state: Any | None = None, page_size: int = 50, max_pages: int = 40,
    verify_mapping_evidence: Callable[[Mapping[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Produce bounded, privacy-safe report; audit only positively verified business items.

    Production orchestration must inject already-governed provider calls.
    No unapproved mailbox, link follow, attachment download, or financial writes.
    """
    p = validate_policy(policy)
    if not p["enabled"]:
        raise ValueError("financial discovery is disabled by configuration")
    if mailbox not in p["approved_mailboxes"]:
        raise ValueError("mailbox not approved by financial intake configuration")
    if not 1 <= page_size <= 50 or not 1 <= max_pages <= 200:
        raise ValueError("invalid bounded discovery limits")
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    finish = datetime.fromisoformat(end.replace("Z", "+00:00"))
    if begin.tzinfo is None or finish.tzinfo is None or not begin < finish:
        raise ValueError("bounded timezone-aware interval required")
    rules = p["detection_rules"]
    keywords = tuple(v.casefold() for v in rules["subject_keywords"])
    extensions = tuple(v.casefold() for v in rules["allowed_extensions"])
    types = set(rules["document_types"])
    scanned = eligible = deferred = 0
    items: list[dict[str, Any]] = []
    seen_messages: set[str] = set()
    visited_pages: set[str] = set()
    cursor = None
    complete = False
    run_date = begin.astimezone(timezone.utc).date().isoformat()
    for _ in range(max_pages):
        result = search(mailbox=mailbox, received_after=start, received_before=end,
                        page_size=page_size, **({"page_cursor": cursor} if cursor else {}))
        if result.get("mailbox") != mailbox or not isinstance(result.get("items"), list):
            raise ValueError("provider message response violated mailbox boundary")
        for msg in result["items"]:
            mid = str(msg.get("id") or "")
            if not mid or mid in seen_messages:
                continue
            seen_messages.add(mid)
            scanned += 1
            if not msg.get("has_attachments") and not any(k in str(msg.get("subject") or "").casefold() for k in keywords):
                continue
            detailed = read(mailbox=mailbox, message_id=mid)
            if detailed.get("mailbox") != mailbox or not isinstance(detailed.get("item"), dict):
                raise ValueError("provider exact message read violated mailbox boundary")
            attachment_data = attachments(mailbox=mailbox, message_id=mid, page_size=25)
            if attachment_data.get("mailbox") != mailbox or not isinstance(attachment_data.get("items"), list):
                raise ValueError("provider attachment metadata violated mailbox boundary")
            if len(attachment_data["items"]) >= 25:
                deferred += 1  # bounded attachment metadata may be incomplete
                continue
            files = [a for a in attachment_data["items"] if not a.get("is_inline") and
                     any(str(a.get("name") or "").casefold().endswith(ext) for ext in extensions)]
            # The extractor must provide independently corroborated identity facts.
            # No business/personal document contents or unknown candidates enter audit.
            facts = extract_identity(detailed["item"], files)
            mapping = verified_business_account(facts, p)
            if (mapping is None or facts.get("document_type") not in types
                    or verify_mapping_evidence is None or not verify_mapping_evidence(mapping)):
                deferred += 1
                continue
            eligible += 1
            key = _digest(mailbox, str(msg.get("internet_message_id") or mid),
                          mapping["ledger_account_id"])
            record = {
                "source_key": key, "mailbox": mailbox, "provider_message_id": mid,
                "internet_message_id": str(msg.get("internet_message_id") or ""),
                "received_at": str(msg.get("received_at") or ""),
                "sender": str(msg.get("sender") or ""),
                "subject": str(msg.get("subject") or ""),
                "to_recipients": detailed["item"].get("to_recipients") or [],
                "cc_recipients": detailed["item"].get("cc_recipients") or [],
                "reply_to": detailed["item"].get("reply_to") or [],
                "document_type": facts.get("document_type"),
                "vendor": facts.get("vendor"),
                "invoice_number": facts.get("invoice_number"),
                "po_reference": facts.get("po_reference"),
                "document_date": facts.get("document_date"),
                "amount": facts.get("amount"),
                "ledger_account_id": mapping["ledger_account_id"],
                "account_mapping_evidence": mapping["evidence_ref"],
                "attachment_metadata": [
                    {"name": a.get("name"), "size": a.get("size"),
                     "sha256": None, "hash_status": "content_not_authorized"}
                    for a in files
                ],
            }
            items.append(record)
        next_cursor = result.get("next_page_cursor")
        if next_cursor:
            if not isinstance(next_cursor, str) or next_cursor in visited_pages:
                raise ValueError("invalid or cyclic provider continuation")
            visited_pages.add(next_cursor)
            cursor = next_cursor
            continue
        # Conservative: legacy deployed reader has no explicit completeness signal.
        complete = result.get("coverage_complete") is True
        break
    # Never commit an incomplete or unverified scan as the daily audit report.
    if state is not None and complete:
        for record in items:
            key = record["source_key"]
            found = state.db.execute(
                "SELECT 1 FROM financial_statement_events WHERE event_type=? "
                "AND json_extract(metadata_json,'$.source_key')=? LIMIT 1",
                ("business_document_discovered", key),
            ).fetchone()
            if not found:
                state.event(run_date, datetime.now(timezone.utc),
                            "business_document_discovered", record)
    return {
        "mailbox": mailbox, "window_start": start, "window_end": end,
        "coverage_complete": complete, "scanned": scanned, "verified_business": eligible,
        "unclassified_suppressed": deferred, "business_documents": items,
        "attachment_hashes_verified": False,
        "read_only": True,
    }
