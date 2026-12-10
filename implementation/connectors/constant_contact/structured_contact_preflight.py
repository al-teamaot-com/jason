"""Shared bounded CSV/XLSX row intake before governed contact validation.

Column mapping is request configuration, never consent, authority or a provider grant.
The existing preflight and immutable specification remain the only record validation
and execution input. No additional transport, store or scheduler is introduced.
"""
from __future__ import annotations

import csv
from io import StringIO
from typing import Mapping, Sequence

from .import_preflight import ImportPreflight, preflight

MAX_FILE_BYTES = 4_000_000
MAX_COLUMNS = 30
MAX_ROWS = 39999
CANONICAL_COLUMNS = frozenset({
    "email", "first_name", "last_name", "company_name", "job_title",
    "marketing_consent", "consent_evidence",
})
REQUIRED_COLUMNS = frozenset({"email", "marketing_consent", "consent_evidence"})


class ContactFilePreflightError(ValueError):
    """Contact file or mapping invalid; no original contact data in message."""


def _label(value: str) -> str:
    if not isinstance(value, str):
        raise ContactFilePreflightError("Column names must be text")
    return " ".join(value.strip().casefold().split())


def normalize_headers(
    headers: Sequence[str], column_mapping: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Validate source-to-canonical mapping with no inference or unknown fields."""
    if (not 1 <= len(headers) <= MAX_COLUMNS
            or not isinstance(column_mapping, (Mapping, type(None)))):
        raise ContactFilePreflightError("Invalid bounded column mapping")
    mapping = {}
    for source, target in (column_mapping or {}).items():
        raw = _label(source)
        if (not raw or len(raw) > 128 or raw in mapping
                or not isinstance(target, str)
                or target not in CANONICAL_COLUMNS):
            raise ContactFilePreflightError("Invalid or ambiguous column mapping")
        mapping[raw] = target
    if len(mapping) > MAX_COLUMNS:
        raise ContactFilePreflightError("Column mapping exceeds supported limit")
    seen_source, seen_target = set(), set()
    canonical = []
    for header in headers:
        source = _label(header)
        target = mapping.get(source, source)
        if (not source or len(source) > 128 or source in seen_source
                or target not in CANONICAL_COLUMNS or target in seen_target):
            raise ContactFilePreflightError("Unknown or ambiguous contact headers")
        seen_source.add(source)
        seen_target.add(target)
        canonical.append(target)
    if set(mapping) - seen_source:
        raise ContactFilePreflightError("Column mapping refers to missing source headers")
    if not REQUIRED_COLUMNS.issubset(seen_target):
        raise ContactFilePreflightError("Required contact and consent columns missing")
    return tuple(canonical)


def preview_csv(
    data: bytes, *, column_mapping: Mapping[str, str] | None = None,
    known_suppressed: set[str] | None = None,
    suppression_inventory_complete: bool = False,
) -> ImportPreflight:
    """Read UTF-8 CSV with strict structure and the shared consent validator."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_FILE_BYTES:
        raise ContactFilePreflightError("Contact file size invalid")
    try:
        decoded = data.decode("utf-8-sig", errors="strict")
        if "\x00" in decoded:
            raise ContactFilePreflightError("CSV contains invalid content")
        reader = csv.reader(StringIO(decoded, newline=""), strict=True)
        original_headers = next(reader, None)
        if original_headers is None:
            raise ContactFilePreflightError("CSV has no header")
        headers = normalize_headers(original_headers, column_mapping)
        rows = []
        for row in reader:
            if not row or all(not item.strip() for item in row):
                continue
            if len(row) != len(headers):
                raise ContactFilePreflightError("CSV row width does not match headers")
            if len(rows) >= MAX_ROWS:
                raise ContactFilePreflightError("Contact row limit exceeded")
            rows.append(dict(zip(headers, row)))
    except (UnicodeError, csv.Error):
        raise ContactFilePreflightError("CSV encoding or structure invalid") from None
    return preflight(rows, known_suppressed=known_suppressed,
                     suppression_inventory_complete=suppression_inventory_complete)


def preview_contact_file(
    data: bytes, *, filename: str,
    column_mapping: Mapping[str, str] | None = None,
    known_suppressed: set[str] | None = None,
    suppression_inventory_complete: bool = False,
) -> ImportPreflight:
    if not isinstance(filename, str):
        raise ContactFilePreflightError("Unsupported contact file type")
    if filename.casefold().endswith(".csv"):
        return preview_csv(data, column_mapping=column_mapping,
                           known_suppressed=known_suppressed,
                           suppression_inventory_complete=suppression_inventory_complete)
    if filename.casefold().endswith(".xlsx"):
        from .xlsx_preflight import preview_xlsx
        return preview_xlsx(data, column_mapping=column_mapping,
                            known_suppressed=known_suppressed,
                            suppression_inventory_complete=suppression_inventory_complete)
    raise ContactFilePreflightError("Unsupported contact file type")
