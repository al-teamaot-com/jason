"""Optional Phase 1 mail discovery in Jason's existing auxiliary maintenance loop.

Only previously governed observe reads. No independent provider client, scheduler,
worker process, database, notification, filing, or financial write capability.
Configuration and independently checked ownership evidence are required before
any AOT document enters the existing financial statement audit chain.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import json
from pathlib import Path
import re
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

from .financial_document_discovery import (
    discover_via_governed_reads, read_daily_business_discovery_report,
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
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.invoice_filing = invoice_filing
        self.reads = reads
        self.policy_path = Path(policy_path)
        self.state = state
        self.verify_mapping_evidence = verify_mapping_evidence
        self.verify_canonical_destination = verify_canonical_destination
        self.extract_identity = extract_identity
        self.now = now
        self._completed_day: str | None = None
        self._next_attempt_at: datetime | None = None

    def _policy(self) -> Mapping[str, Any]:
        return validate_policy(json.loads(self.policy_path.read_text()))

    def run_once(self, *, start: str, end: str) -> Mapping[str, Any]:
        policy = self._policy()
        if policy["enabled"] is not True:
            raise PermissionError("financial document discovery is disabled")
        service = policy.get("service_identity")
        if (not isinstance(service, Mapping)
                or service.get("mailbox") != policy["approved_mailboxes"][0]
                or getattr(self.reads, "client_id", None) != service.get("client_id")
                or getattr(getattr(self.reads, "request_factory", None), "principal", None) is None
                or self.reads.request_factory.principal.principal_id != service.get("subject_id")):
            raise PermissionError("financial mail service identity scope not installed")
        result = discover_via_governed_reads(
            reads=self.reads, policy=policy, mailbox=service["mailbox"],
            start=start, end=end, state=self.state,
            extract_identity=self.extract_identity,
            verify_mapping_evidence=self.verify_mapping_evidence,
            verify_canonical_destination=self.verify_canonical_destination,
        )
        if result["coverage_complete"] is not True:
            raise RuntimeError("financial discovery incomplete; no authoritative report")
        begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
        run_date = begin.astimezone(timezone.utc).date().isoformat()
        projection = read_daily_business_discovery_report(
            state=self.state, run_date=run_date, mailbox=service["mailbox"])
        summary = {
            "coverage_complete": True, "scanned": result["scanned"],
            "verified_business": projection["business_document_count"],
            "audit_chain_verified": projection["audit_chain_verified"],
            "complete_window_summaries": len(projection["complete_window_summaries"]),
        }

        # Optional governed consumer. Keep existing production composition
        # observe-only until independent transfer and create authority exists.
        filing = policy.get("invoice_filing", {})
        if filing.get("enabled") is True:
            if self.invoice_filing is None:
                raise PermissionError("governed invoice filing is unavailable")
            summary["invoice_filing"] = self.invoice_filing.file_window(
                state=self.state, policy=policy, run_date=run_date, report=result)
        return summary

    def tick(self) -> bool:
        policy = self._policy()
        if policy["enabled"] is not True:
            return False
        local = self.now().astimezone(ZoneInfo(policy["daily_scan"]["timezone"]))
        local_day = local.date().isoformat()
        if local.hour < policy["daily_scan"]["hour"] or self._completed_day == local_day:
            return False
        if self._next_attempt_at is not None and self.now() < self._next_attempt_at:
            return False
        # The existing auxiliary ticks every 0.5 seconds. A failed provider
        # read must not retry in a tight loop or suppress the entire next day.
        self._next_attempt_at = self.now() + timedelta(minutes=15)
        previous = local.date() - timedelta(days=1)
        tz = local.tzinfo
        begin = datetime(previous.year, previous.month, previous.day, tzinfo=tz)
        finish = begin + timedelta(days=1)
        self.run_once(start=begin.astimezone(timezone.utc).isoformat(),
                      end=finish.astimezone(timezone.utc).isoformat())
        self._completed_day = local_day
        return True
