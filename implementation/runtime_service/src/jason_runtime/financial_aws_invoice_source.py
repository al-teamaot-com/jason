"""Dormant AWS-origin original invoice evidence, not a filing action.

The eventual trusted finance adapter must obtain both expected evidence hashes
from authenticated, independently verified provider receipts, not requester
arguments. This module never requests credentials/URLs, calls AWS or SharePoint,
creates an email identity, writes an audit record or authorizes a transfer.
"""
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import json
import re

from .document_matching import find_duplicate_document
from .financial_document_discovery import _digest
from .financial_document_discovery_maintenance import (
    explicit_invoice_document_facts, reviewed_mapping_evidence,
)
from .financial_invoice_filing import InvoiceReview, _pdf_text


def _require(ok, code):
    if not ok:
        raise InvoiceReview(code)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _fingerprint(row):
    try:
        raw = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raw = None
    _require(raw is not None and len(raw) <= 16384, "aws_evidence_shape")
    return sha256(raw).hexdigest()


def _shape(row, fields):
    _require(type(row) is dict and set(row) == fields, "aws_evidence_shape")


def _stamp(value):
    try:
        result = datetime.fromisoformat(value)
        _require(result.tzinfo is not None and result.utcoffset().total_seconds() == 0,
                 "aws_evidence_time")
        return result
    except (TypeError, ValueError, AttributeError):
        pass
    raise InvoiceReview("aws_evidence_time")


@dataclass(frozen=True, slots=True)
class AwsInvoiceOriginal:
    source_kind: str
    source_key: str
    invoice_key: str
    sha256: str
    size_bytes: int
    invoice_date: str
    source_binding_sha256: str
    summary_sha256: str
    capture_sha256: str
    policy_sha256: str


def verify_aws_invoice_original(*, binding, expected_binding_sha256, policy_sha256,
                                summary, expected_summary_sha256, capture,
                                expected_capture_sha256, data, now, max_bytes):
    """Corroborate one fresh authenticated primary-document capture in memory.

    The summary is derived from a complete exact BUYER-account collection and
    carries its receipt digest and provider issue date. Capture binds the same
    summary, account/role mapping and exact request/response InvoiceId to the
    actual original primary PDF digest. Provider URL and bytes are never output.
    Only an independently reviewed actual PDF layout may be activated later;
    this narrow labeled-document profile fails closed on other layouts.
    """
    _shape(binding, {"account_id", "vendor_id", "vendor_name", "legal_owner",
                     "verification_status", "evidence_ref", "aws_role_binding_sha256"})
    _shape(summary, {"source", "account_id", "invoice_id", "invoice_type",
                     "receiver_role", "bill_source_accounts", "bill_source_count",
                     "year", "month", "issued_date", "inventory_sha256", "observed_at",
                     "aws_role_binding_sha256"})
    _shape(capture, {"source", "account_id", "requested_invoice_id", "returned_invoice_id",
                     "document_kind", "summary_sha256", "source_binding_sha256",
                     "aws_role_binding_sha256", "sha256", "size_bytes", "observed_at"})
    for material, expected in ((binding, expected_binding_sha256), (summary, expected_summary_sha256),
                               (capture, expected_capture_sha256)):
        _require(_hash(expected) and _fingerprint(material) == expected, "aws_evidence_changed")
    _require(_hash(policy_sha256) and _hash(binding["aws_role_binding_sha256"])
             and reviewed_mapping_evidence(binding)
             and all(type(binding[k]) is str and 0 < len(binding[k]) <= 120
                     and not re.search(r"[\x00-\x1f\x7f]", binding[k])
                     for k in ("vendor_id", "vendor_name", "legal_owner"))
             and type(binding["account_id"]) is str
             and re.fullmatch(r"[0-9]{12}", binding["account_id"]), "aws_binding")
    account, invoice = binding["account_id"], summary["invoice_id"]
    year, month = summary["year"], summary["month"]
    _require(summary["source"] == "aws.invoicing.ListInvoiceSummaries"
             and summary["account_id"] == account and summary["invoice_type"] == "INVOICE"
             and summary["receiver_role"] == "BUYER"
             and summary["bill_source_accounts"] == [account]
             and type(summary["bill_source_count"]) is int and summary["bill_source_count"] == 1
             and type(invoice) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,63}", invoice)
             and type(year) is type(month) is int and 2025 <= year <= 9999 and 1 <= month <= 12
             and (year, month) >= (2025, 6)
             and _hash(summary["inventory_sha256"])
             and summary["aws_role_binding_sha256"] == binding["aws_role_binding_sha256"],
             "aws_summary_scope")
    issued = summary["issued_date"]
    try:
        valid_date = type(issued) is str and date.fromisoformat(issued).isoformat() == issued
    except ValueError:
        valid_date = False
    _require(valid_date, "aws_issue_date")
    _require(capture["source"] == "aws.invoicing.GetInvoicePDF"
             and capture["account_id"] == account and capture["requested_invoice_id"] == invoice
             and capture["returned_invoice_id"] == invoice and capture["document_kind"] == "primary"
             and capture["summary_sha256"] == expected_summary_sha256
             and capture["source_binding_sha256"] == expected_binding_sha256
             and capture["aws_role_binding_sha256"] == binding["aws_role_binding_sha256"],
             "aws_capture_scope")
    summary_at, capture_at = _stamp(summary["observed_at"]), _stamp(capture["observed_at"])
    _require(type(now) is datetime and now.tzinfo is not None and now.utcoffset().total_seconds() == 0
             and 0 <= (now - capture_at).total_seconds() <= 300
             and 0 <= (capture_at - summary_at).total_seconds() <= 300, "aws_capture_stale")
    _require(date.fromisoformat(issued) <= now.date(), "aws_future_issue_date")
    _require(type(max_bytes) is int and 1 <= max_bytes <= 8388608 and type(data) is bytes
             and type(capture["size_bytes"]) is int and 0 < len(data) == capture["size_bytes"] <= max_bytes
             and _hash(capture["sha256"]) and sha256(data).hexdigest() == capture["sha256"],
             "aws_capture_bytes")
    # Reuse existing complete PDF reader and strict document identity, never a
    # PDF generated from summary metadata or a text-only/filename assertion.
    text = _pdf_text(data)
    facts = explicit_invoice_document_facts(text)
    _require(facts and facts["vendor_name"].casefold() == binding["vendor_name"].casefold()
             and facts["bill_to_legal_owner"].casefold() == binding["legal_owner"].casefold()
             and facts["invoice_number"] == invoice and facts["invoice_date"] == issued,
             "aws_pdf_identity")
    # The generic email facts parser intentionally recognizes valid labeled
    # fields only. In this AWS-only profile, account/date/period identity is
    # stronger: *every* recognizable identity prefix must be well formed and
    # agree. A malformed duplicate label cannot disappear from inspection.
    labels = (
        (r"(?:vendor|supplier|issued[ \t]*by)", {binding["vendor_name"].casefold()}, True),
        (r"(?:bill[ \t]*to|billed[ \t]*to|account[ \t]*holder|account[ \t]*name)",
         {binding["legal_owner"].casefold()}, True),
        (r"invoice[ \t]*(?:number|no\.?|#)", {invoice}, False),
        (r"invoice[ \t]*(?:issue[ \t]*)?date", {issued}, False),
        (r"(?:AWS[ \t]+)?account[ \t]*(?:ID|number)",
         {account, "-".join(account[i:i+4] for i in (0,4,8))}, False),
        (r"billing[ \t]+period", {f"{year:04d}-{month:02d}"}, False),
    )
    for label, allowed, folded in labels:
        prefix = re.compile(r"^[ \t]*"+label, re.I)
        valid = re.compile(r"^[ \t]*"+label+r"[ \t]*:[ \t]*([^\r\n]+)$", re.I)
        lines = [line for line in text.splitlines() if prefix.match(line)]
        _require(lines, "aws_pdf_label_missing")
        for line in lines:
            match = valid.fullmatch(line)
            _require(match is not None, "aws_pdf_label_malformed")
            value = match.group(1).strip()
            _require((value.casefold() if folded else value) in allowed,
                     "aws_pdf_label_conflict")
    # The canonical invoice key is identical to the existing mail writer's
    # business-key formula; source-specific identity stays namespaced.
    return AwsInvoiceOriginal("aws_invoice_primary_pdf_v1",
        _digest("aws_invoice_primary_pdf_v1", account, invoice, f"{year:04d}-{month:02d}"),
        _digest(binding["vendor_id"], invoice.casefold(), issued), capture["sha256"], len(data), issued,
        expected_binding_sha256, expected_summary_sha256, expected_capture_sha256, policy_sha256)


def aws_archive_disposition(original, *, data, site_id, drive_id, root_id,
                            list_children, read_content, max_items, max_depth, scopes_complete,
                            invoice_receipts, receipts_complete):
    """Recheck identical bytes with existing authorized root and receipt ports.

    The existing trusted finance reader must supply the configured root and
    governed bounded listing/content ports and complete relevant retained
    receipts. They are never request-selected. A classification of candidate
    is neither a filing plan nor execution authority. Same invoice identity
    with changed bytes requires review, even if extracted text agrees.
    """
    _require(type(original) is AwsInvoiceOriginal and original.source_kind == "aws_invoice_primary_pdf_v1"
             and type(data) is bytes and len(data) == original.size_bytes
             and sha256(data).hexdigest() == original.sha256
             and type(invoice_receipts) in (list, tuple)
             and receipts_complete is True and len(invoice_receipts) <= 10000
             and all(type(v) is str and v for v in (site_id, drive_id, root_id)),
             "aws_archive_evidence")
    # Compute a scan for these actual verified bytes; never accept a result
    # calculated for a different source, even if it claims completeness.
    try:
        duplicate = find_duplicate_document(source=data, roots=[(site_id, drive_id, root_id)],
            scopes_complete=scopes_complete, list_children=list_children, read_content=read_content,
            max_items=max_items, max_depth=max_depth)
    except Exception:
        duplicate = None
    _require(duplicate is not None and duplicate.status in ("duplicate", "not_found"),
             "aws_archive_incomplete")
    item = duplicate.item
    if duplicate.status == "duplicate":
        _require(type(item) is tuple and len(item) == 3 and item[:2] == (site_id, drive_id)
                 and type(item[2]) is str and item[2], "aws_archive_scope")
    else:
        _require(item is None, "aws_archive_scope")
    for row in invoice_receipts:
        _require(type(row) is dict and {"invoice_key", "source_key", "sha256", "drive_id", "item_id"} <= set(row)
                 and _hash(row["invoice_key"]) and _hash(row["source_key"]) and _hash(row["sha256"])
                 and row["invoice_key"] == original.invoice_key and row["drive_id"] == drive_id
                 and row.get("stored_sha256", row["sha256"]) == original.sha256
                 and row["sha256"] == original.sha256 and item is not None
                 and row["item_id"] == item[2], "aws_archive_receipt_conflict")
    return "reused_exact_bytes" if item is not None else "candidate_only"
