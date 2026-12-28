"""Optional Phase 1 mail discovery in Jason's existing auxiliary maintenance loop.

Only previously governed observe reads. No independent provider client, scheduler,
worker process, database, notification, filing, or financial write capability.
Configuration and independently checked ownership evidence are required before
any AOT document enters the existing financial statement audit chain.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

from .financial_document_discovery import (
    discover_via_governed_reads, finance_service_scope, read_daily_business_discovery_report,
    validate_policy,
)
from .financial_statement_maintenance import classify_statement


_FIELD_RE = {
    "bill_to": re.compile(r"(?im)^\s*(?:bill\s*to|billed\s*to|account\s*holder|account\s*name)\s*[:\-]\s*([^\r\n]{3,120})"),
    "vendor": re.compile(r"(?im)^\s*(?:vendor|supplier|issued\s*by)\s*[:\-]\s*([^\r\n]{3,120})"),
    "invoice_number": re.compile(r"(?im)^\s*invoice\s*(?:number|no\.?|#)\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9_.\-/]{1,63})\s*$"),
    "invoice_date": re.compile(r"(?im)^\s*invoice\s*(?:issue\s*)?date\s*[:\-]\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})\s*$"),
    "account_type": re.compile(r"(?im)^\s*account\s*type\s*[:\-]\s*(checking|credit\s*card|line\s*of\s*credit)\s*$"),
}


def explicit_message_document_facts(message: Mapping[str, Any], _attachments: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Parse only clearly labeled *email-body* facts; never infer PDF content.

    Attached-only messages and missing ownership details are deferred, not
    elevated to AOT finance from sender, mailbox, filename or subject alone.
    """
    body = message.get("body")
    if isinstance(body, Mapping):
        raw = body.get("content") or ""
    elif isinstance(body, str):
        raw = body
    else:
        raw = ""
    text = html.unescape(re.sub(r"<[^>]*>", "\n", str(raw)))[:64000]
    if not text.strip():
        return {}
    fields = {name: (m.group(1).strip() if (m := pattern.search(text)) else "")
              for name, pattern in _FIELD_RE.items()}
    owner = fields["bill_to"]
    if not owner:
        return {}
    if (fields["invoice_number"] and fields["invoice_date"] and fields["vendor"]):
        raw_date = fields["invoice_date"]
        try:
            issue_date = (
                datetime.strptime(raw_date, "%m/%d/%Y").date().isoformat()
                if "/" in raw_date else datetime.strptime(raw_date, "%Y-%m-%d").date().isoformat()
            )
        except ValueError:
            return {}
        return {"document_type": "invoice", "vendor_name": fields["vendor"],
                "bill_to_legal_owner": owner, "invoice_number": fields["invoice_number"],
                "invoice_date": issue_date}
    # Reuse the existing deterministic statement classifier for issuer/last4/
    # statement-period evidence. Require an independently explicit account type
    # and account-holder label in this *same message body*; no folder-name proof.
    identity = classify_statement(text)
    if identity is None or not fields["account_type"]:
        return {}
    account_type = re.sub(r"\s+", "_", fields["account_type"].casefold())
    doc_type = {"checking": "bank_statement", "credit_card": "credit_card_statement",
                "line_of_credit": "line_of_credit_statement"}.get(account_type)
    if not doc_type:
        return {}
    return {"document_type": doc_type, "issuer": identity.institution,
            "account_type": account_type, "last4": identity.last4,
            "legal_owner": owner, "document_date": f"{identity.year:04d}-{identity.month:02d}"}


def explicit_invoice_document_facts(text: str) -> dict[str, Any]:
    """Shared strict labeled invoice identity for discovery and filing."""
    if (not text or len(text) > 64000 or re.search(
            r"(?i)\b(?:credit memo|credit note|pro forma|quotation|estimate|"
            r"packing slip|purchase order only|not an invoice)\b", text)):
        return {}
    for key in ("vendor", "bill_to", "invoice_number", "invoice_date"):
        if len({v.strip().casefold() for v in _FIELD_RE[key].findall(text)}) != 1:
            return {}
    facts = explicit_message_document_facts({"body": html.escape(text)}, [])
    return facts if facts.get("document_type") == "invoice" else {}


def attachment_document_facts(data: bytes, scope: Mapping[str, Any]) -> dict[str, Any]:
    """In-memory derivation through the existing bounded PDF reader only."""
    from .financial_statement_maintenance import extract_pdf_text
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        return {}
    try:
        text = extract_pdf_text(data, require_complete=True)
        if re.search(r"(?i)\b(?:credit memo|credit note|pro forma|quotation|estimate|"
                     r"packing slip|purchase order only|not an invoice)\b", text):
            return {}
        rules = [m for m in scope.get("account_mappings", ()) if scope.get("verified_sender") in
                 {str(s).casefold() for s in m.get("billing_senders", [])}]
        if rules:
            # Do not bypass account-specific proof just because a PDF also has
            # generic labels. Reuse configured, independently verified rules.
            matches = [v for m in rules if (v := account_invoice_facts(text, m, pdf=True))]
            facts = matches[0] if len(matches) == 1 else {}
        else:
            facts = explicit_invoice_document_facts(text)
    except ImportError:
        # Missing infrastructure is not a negative classification.
        raise RuntimeError("PDF reader not installed") from None
    except Exception:
        # Never surface PDF/parser messages which may include document content.
        return {}
    if (not facts or any(not v.strip() or any(ord(c) < 32 or ord(c) == 127 for c in v)
                         for v in facts.values())
            or sum(v.strip().casefold() == facts["bill_to_legal_owner"].casefold()
                   for v in scope["business_owners"]) != 1
            or any(v.strip().casefold() in facts["vendor_name"].casefold()
                   for v in scope["excluded_vendors"])):
        return {}
    return facts


def attachment_body_allows_fallback(message: Mapping[str, Any]) -> bool:
    """Do not override incomplete or conflicting labeled identity in a message."""
    body = message.get("body")
    raw = body.get("content") if isinstance(body, Mapping) else body
    text = html.unescape(re.sub(r"<[^>]*>", "\n", str(raw or "")))
    return len(text) <= 64000 and not any(pattern.search(text) for pattern in _FIELD_RE.values())


def account_invoice_facts(text, mapping, *, pdf=False):
    """Corroborate tabular notices with an independently reviewed billing account.

    The sender alone never identifies the account. Return only invoice identity,
    never the account number, raw message or PDF text.
    """
    digest = mapping.get("billing_account_sha256")
    label = mapping.get("billing_name")
    if (not isinstance(text, str) or len(text) > 64000 or not isinstance(label, str)
            or not label.strip() or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest) or not reviewed_mapping_evidence(mapping)):
        return {}
    owner, vendor = mapping["legal_owner"], mapping["vendor_name"]
    if pdf:
        lines = {" ".join(line.split()).casefold() for line in text.splitlines()}
        if vendor.casefold() not in lines:
            return {}
        accounts = re.findall(r"(?im)^\s*customer\s*#:\s*([A-Za-z0-9-]+)\s*$", text)
        owners = re.findall(r"(?im)^\s*sold to:\s*([^\r\n]+)", text)
        if {s.strip().casefold() for s in owners} != {owner.casefold()}:
            return {}
        numbers = re.findall(r"(?im)^\s*invoice\s*#:\s*([A-Za-z0-9-]{2,64})\s*$", text)
        dates = re.findall(r"(?im)^\s*invoice date:\s*([^\r\n]+)", text)
        fmt = "%d-%b-%Y"
    else:
        plain = html.unescape(re.sub(r"<[^>]*>", " ", text)).translate(str.maketrans("*_|", "   "))
        plain = " ".join(plain.split())
        if (not re.search(r"\bDear " + re.escape(owner) + r"\s*,", plain, re.I)
                or not re.search(r"\binvoice from " + re.escape(label) + r"(?=\. | |$)", plain, re.I)
                or re.search(r"\b(?:credit note|credit memo|quotation|not an invoice|pro forma)\b", plain, re.I)):
            return {}
        accounts = re.findall(r"\bAccount Number\s*:\s*([A-Za-z0-9-]+)(?=\s|$)", plain, re.I)
        tables = re.split(r"\bInvoice Number Invoice Date (?:PO Number )?Amount ", plain, flags=re.I)
        if len(tables) < 2:
            return {}
        # Some notices repeat a one-row table in the preview and body.
        # Require one unambiguous row per copy and identical identifiers.
        rows = []
        for table in tables[1:]:
            matches = re.findall(r"\b([A-Za-z0-9-]{2,64}) (\d{1,2}/\d{1,2}/\d{4})\b", table)
            if len(matches) != 1 or not table.startswith(" ".join(matches[0])):
                return {}
            rows.append(matches[0])
        numbers, dates = [a for a, _ in rows], [b for _, b in rows]
        fmt = "%m/%d/%Y"
    if ({sha256(a.encode()).hexdigest() for a in accounts} != {digest}
            or len(set(numbers)) != 1 or len(set(dates)) != 1):
        return {}
    try:
        issued = datetime.strptime(dates[0].strip(), fmt).date().isoformat()
    except ValueError:
        return {}
    return {"document_type": "invoice", "vendor_name": vendor, "bill_to_legal_owner": owner,
            "invoice_number": numbers[0], "invoice_date": issued}


def _message_facts(message, files, policy, default):
    """Account-bound rules apply only to the exact configured billing sender."""
    sender = message.get("sender")
    if not sender or policy.get("invoice_filing", {}).get("enabled") is not True:
        return default(message, files)
    rules = [m for m in policy.get("vendor_mappings", []) if m.get("billing_account_sha256")
             and sender.casefold() in {s.casefold() for s in m.get("billing_senders", [])}]
    if not rules:
        return default(message, files)
    if len(files) != 1 or not str(files[0].get("name", "")).lower().endswith(".pdf"):
        return {}
    matches = [facts for rule in rules if (facts := account_invoice_facts(message.get("body"), rule))]
    return matches[0] if len(matches) == 1 else {}


def reviewed_mapping_evidence(mapping: Mapping[str, Any]) -> bool:
    """Accept only mappings backed by two independently checked sources.

    AOT's protected versioned policy carries provider evidence references after
    independent preflight and governed activation. This check cannot approve
    mappings; an unapproved/candidate entry is never eligible.
    """
    if mapping.get("verification_status") != "verified":
        return False
    ref = mapping.get("evidence_ref")
    if not isinstance(ref, str):
        return False
    ledger = mapping.get("ledger_account_id")
    if isinstance(ledger, str):
        return (ref.startswith("qbo:account:" + ledger + "+sharepoint:")
                and bool(ref.partition("+sharepoint:")[2].strip()))
    # Vendor evidence must separately corroborate the Autotask/QBO vendor and
    # billing obligation; a generic vendor name is never enough.
    vendor = mapping.get("vendor_id")
    return (isinstance(vendor, str)
            and ref.startswith("qbo:vendor:" + vendor + "+autotask:")
            and bool(ref.partition("+autotask:")[2].strip()))


def verified_canonical_invoice_destination(destination: Mapping[str, Any]) -> bool:
    """Require existing delegated SharePoint provider readback in approved config."""
    ref = destination.get("provider_readback_ref")
    return (isinstance(ref, str) and ref.startswith("sharepoint:drive:")
            and ":folder:" in ref and len(ref) > 40)


class FinancialDocumentDiscoveryMaintenance:
    """One bounded daily mail scan; disabled config means zero provider calls.

    The existing owning auxiliary loop invokes tick(). All identity, read,
    mapping-evidence, destination and audit ports are caller-injected. It
    never creates an independent service identity or grants permissions.
    """

    def __init__(self, *, reads: Any, policy_path: Path, state: Any,
                 verify_mapping_evidence: Callable[[Mapping[str, Any]], bool],
                 verify_canonical_destination: Callable[[Mapping[str, Any]], bool],
                 extract_identity: Callable[[Mapping[str, Any], list[Mapping[str, Any]]], Mapping[str, Any]] = explicit_message_document_facts,
                 invoice_filing: Any | None = None,
                 vendor_review: Any | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.invoice_filing = invoice_filing
        self.vendor_review = vendor_review
        self.reads = reads
        self.policy_path = Path(policy_path)
        self.state = state
        self.verify_mapping_evidence = verify_mapping_evidence
        self.verify_canonical_destination = verify_canonical_destination
        self.extract_identity = extract_identity
        self.now = now
        self._completed_day: str | None = None
        self._next_attempt_at: datetime | None = None
        self._vendor_retry_at: dict[str, datetime] = {}
        self._next_vendor_poll_at: datetime | None = None

    def _policy(self) -> Mapping[str, Any]:
        return validate_policy(json.loads(self.policy_path.read_text()))

    def run_once(self, *, start: str, end: str) -> Mapping[str, Any]:
        policy = self._policy()
        if policy["enabled"] is not True:
            raise PermissionError("financial document discovery is disabled")
        review_enabled = policy.get("vendor_review", {}).get("enabled") is True
        if review_enabled and not callable(getattr(self.vendor_review, "issue_candidates", None)):
            raise PermissionError("governed vendor confirmation is unavailable")
        service = policy.get("service_identity")
        if (not isinstance(service, Mapping)
                or getattr(self.reads, "client_id", None) != service.get("client_id")
                or getattr(getattr(self.reads, "request_factory", None), "principal", None) is None
                or self.reads.request_factory.principal.principal_id != service.get("subject_id")):
            raise PermissionError("financial mail service identity scope not installed")
        finance_service_scope(policy)
        boxes = policy["approved_mailboxes"]
        begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
        run_date = begin.astimezone(timezone.utc).date().isoformat()
        results = []
        candidates: list[dict[str, Any]] | None = [] if review_enabled else None
        failure = None
        for mailbox in boxes:
            try:
                report = discover_via_governed_reads(
                    reads=self.reads, policy=policy, mailbox=mailbox,
                    start=start, end=end, state=self.state,
                    extract_identity=lambda message, files: _message_facts(
                        message, files, policy, self.extract_identity),
                    verify_mapping_evidence=lambda mapping: (
                        self.verify_mapping_evidence(mapping) or
                        (review_enabled and callable(getattr(self.vendor_review, "verify_mapping", None))
                         and self.vendor_review.verify_mapping(mapping, policy))),
                    verify_canonical_destination=self.verify_canonical_destination,
                    vendor_review_candidates=candidates,
                    approved_vendor_lookup=(getattr(self.vendor_review, "approved_mapping", None)
                                            if review_enabled else None),
                )
                if report["coverage_complete"] is not True:
                    raise RuntimeError("financial discovery incomplete; no authoritative report")
                results.append(report)
            except Exception as exc:
                # Keep checking the other approved mailboxes. No writes until
                # every source in this window has returned a complete result.
                failure = failure or exc
        if failure is not None:
            raise failure
        projection = read_daily_business_discovery_report(
            state=self.state, run_date=run_date, mailbox=boxes[0] if len(boxes) == 1 else None)
        summary = {
            "coverage_complete": True, "scanned": sum(r["scanned"] for r in results),
            "verified_business": sum(d["mailbox"] in boxes for d in projection["business_documents"]),
            "audit_chain_verified": projection["audit_chain_verified"],
            "complete_window_summaries": sum(
                row["mailbox"] in boxes for row in projection["complete_window_summaries"]),
        }
        if review_enabled:
            # Do not notify anyone until the entire configured mailbox window
            # completed. Unknown and personal content is not written to audit.
            summary["vendor_review"] = self.vendor_review.issue_candidates(
                policy=policy, candidates=tuple(candidates))
        # One decision across the entire window. Never let inbox order pick
        # the winner when two versions of one invoice disagree.
        result = {"window_start": start, "window_end": end, "mailboxes": boxes,
                  "coverage_complete": True, "report_status": "complete",
                  "business_documents": [d for r in results for d in r["business_documents"]]}
        filing = policy.get("invoice_filing", {})
        if filing.get("enabled") is True:
            if self.invoice_filing is None:
                raise PermissionError("governed invoice filing is unavailable")
            summary["invoice_filing"] = self.invoice_filing.file_window(
                state=self.state, policy=policy, run_date=run_date, report=result)
        return summary

    def _resume_approved_vendor(self, policy: Mapping[str, Any]) -> bool:
        windows = getattr(self.vendor_review, "approved_windows", None)
        if (not callable(windows) or self.invoice_filing is None
                or policy.get("invoice_filing", {}).get("enabled") is not True):
            return False
        now = self.now()
        # The shared auxiliary loop runs twice per second. Polling approvals
        # and walking the financial audit chain on every tick would compete
        # with unrelated production work.
        if self._next_vendor_poll_at is not None and now < self._next_vendor_poll_at:
            return False
        self._next_vendor_poll_at = now + timedelta(seconds=30)
        approved = windows(policy=policy)
        if not approved:
            return False
        if not self.state.verify_event_chain():
            raise PermissionError("financial audit chain changed")
        for window in approved:
            approval_id, source_key = window["approval_id"], window["source_key"]
            resume_key = sha256(("vendor-resume:" + approval_id).encode()).hexdigest()
            complete = self.state.db.execute(
                "SELECT 1 FROM financial_statement_events WHERE event_type='vendor_review_resumed' "
                "AND json_extract(metadata_json, '$.source_key')=?", (resume_key,)).fetchone()
            if complete or (approval_id in self._vendor_retry_at and now < self._vendor_retry_at[approval_id]):
                continue
            # Bound retries per approval while allowing other approvals and
            # the ordinary daily scan to make independent progress.
            self._vendor_retry_at[approval_id] = now + timedelta(minutes=15)
            self.run_once(start=window["window_start"], end=window["window_end"])
            receipt = self.state.db.execute(
                "SELECT 1 FROM financial_statement_events "
                "WHERE event_type IN ('invoice_verified','invoice_duplicate') "
                "AND json_extract(metadata_json, '$.source_key')=? "
                "AND json_extract(metadata_json, '$.policy_sha256')=? LIMIT 1",
                (source_key, self.invoice_filing.policy_sha256)).fetchone()
            if receipt and self.state.verify_event_chain():
                self.state.event_once(now.astimezone(timezone.utc).date().isoformat(), now,
                                      "vendor_review_resumed", {"source_key": resume_key})
                self._vendor_retry_at.pop(approval_id, None)
            return True
        return False

    def tick(self) -> bool:
        policy = self._policy()
        if policy["enabled"] is not True:
            return False
        if self._resume_approved_vendor(policy):
            return True
        return self._run_due(policy, immediate=False) is not None

    def run_now(self) -> Mapping[str, Any] | None:
        """Run the usual complete prior-local-day scan without waiting for 5 PM.

        This is a worker entrypoint, not an authorization or remote API.
        All provider reads still pass through the existing governed port.
        """
        policy = self._policy()
        if policy["enabled"] is not True:
            raise PermissionError("financial document discovery is disabled")
        return self._run_due(policy, immediate=True)

    def _run_due(self, policy: Mapping[str, Any], *, immediate: bool) -> Mapping[str, Any] | None:
        now = self.now()
        local = now.astimezone(ZoneInfo(policy["daily_scan"]["timezone"]))
        local_day = local.date().isoformat()
        if (not immediate and local.hour < policy["daily_scan"]["hour"]) or self._completed_day == local_day:
            return None
        if self._next_attempt_at is not None and now < self._next_attempt_at:
            return None
        # Preserve the shared daily window and retry throttle for both callers.
        self._next_attempt_at = now + timedelta(minutes=15)
        previous = local.date() - timedelta(days=1)
        tz = local.tzinfo
        begin = datetime(previous.year, previous.month, previous.day, tzinfo=tz)
        finish = begin + timedelta(days=1)
        report = self.run_once(start=begin.astimezone(timezone.utc).isoformat(),
                               end=finish.astimezone(timezone.utc).isoformat())
        self._completed_day = local_day
        return report
