"""Network-free CSV/XLSX intake and configuration contract acceptance."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO

import pytest

from connectors.constant_contact.intake_handoff import verify_excel_handoff
from connectors.constant_contact.structured_contact_preflight import (
    ContactFilePreflightError, normalize_headers, preview_contact_file,
)
from connectors.constant_contact.xlsx_preflight import WorkbookPreflightError


MAPPING = {
    "E-mail Address": "email",
    "Opt-in Status": "marketing_consent",
    "Opt-in Proof": "consent_evidence",
    "Given Name": "first_name",
}


def csv_bytes(data):
    return data.encode("utf-8")


def handoff(raw, *, filename="contacts.csv", column_mapping=None):
    return verify_excel_handoff(
        workbook_base64=b64encode(raw).decode(),
        source_sha256=sha256(raw).hexdigest(),
        source_reference="chatgpt:attachment:csv-1", filename=filename,
        column_mapping=column_mapping,
    )


def test_csv_mapped_and_original_attachment_hash_preserved():
    raw = csv_bytes(
        "E-mail Address,Opt-in Status,Opt-in Proof,Given Name\n"
        "ONE@example.com,explicit,consent receipt,One\n"
    )
    evidence = handoff(raw, column_mapping=MAPPING)
    assert evidence.workbook == raw
    assert evidence.source_sha256 == sha256(raw).hexdigest()
    assert evidence.contact_count == 1
    preview = preview_contact_file(raw, filename="contacts.csv", column_mapping=MAPPING)
    assert preview.accepted[0] == {"email": "one@example.com", "first_name": "One"}
    assert preview.executable is False


def test_csv_default_canonical_headers_no_mapping():
    raw = csv_bytes("email,marketing_consent,consent_evidence\n"
                    "one@example.com,explicit,receipt\n")
    assert handoff(raw).contact_count == 1


@pytest.mark.parametrize("raw", [
    b"email,marketing_consent,consent_evidence\nfirst@example.com,explicit\n",
    b"email,marketing_consent,consent_evidence\nfirst@example.com,explicit,receipt,extra\n",
    b"email,marketing_consent,consent_evidence\nfirst@example.com,explicit,\"bad\n",
    b"email,marketing_consent,consent_evidence\nfirst@example.com,explicit,receipt\x00\n",
    b"\xff\xfe",
])
def test_csv_corrupt_structure_or_encoding_denied(raw):
    with pytest.raises((ContactFilePreflightError, WorkbookPreflightError)):
        handoff(raw)


@pytest.mark.parametrize("mapping", [
    {"E-mail Address": "unknown"},
    {"E-mail Address": "email", "Opt-in Status": "email"},
    {"E-mail Address": "email", "Other": "first_name"},
    {"E-mail Address": "email", "e-mail address": "email"},
])
def test_invalid_mapping_never_reaches_import(mapping):
    with pytest.raises(ContactFilePreflightError):
        normalize_headers(
            ["E-mail Address", "Opt-in Status", "Opt-in Proof"], mapping,
        )


def test_mapping_cannot_manufacture_missing_consent_evidence():
    raw = csv_bytes("E-mail Address,Opt-in Status,Opt-in Proof\n"
                    "one@example.com,explicit,\n")
    with pytest.raises(WorkbookPreflightError, match="25-contact pilot"):
        handoff(raw, column_mapping={
            "E-mail Address": "email",
            "Opt-in Status": "marketing_consent",
            "Opt-in Proof": "consent_evidence",
        })


def test_csv_duplicates_rejected_and_no_pilot_approval():
    raw = csv_bytes("email,marketing_consent,consent_evidence\n"
                    "ONE@example.com,explicit,receipt\n"
                    "one@example.com,explicit,receipt\n")
    with pytest.raises(WorkbookPreflightError):
        handoff(raw)


def test_csv_over_25_cannot_bypass_pilot_limit():
    raw = csv_bytes("email,marketing_consent,consent_evidence\n" +
                    "".join(f"person{i}@example.com,explicit,receipt\n"
                            for i in range(26)))
    with pytest.raises(WorkbookPreflightError, match="25-contact pilot"):
        handoff(raw)


def test_xlsx_uses_identical_mapping_and_consent_rules():
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["E-mail Address", "Opt-in Status", "Opt-in Proof", "Given Name"])
    ws.append(["one@example.com", "explicit", "receipt", "One"])
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    evidence = handoff(stream.getvalue(), filename="contacts.xlsx",
                       column_mapping=MAPPING)
    assert evidence.contact_count == 1
    preview = preview_contact_file(stream.getvalue(), filename="contacts.xlsx",
                                   column_mapping=MAPPING)
    assert preview.accepted[0]["first_name"] == "One"


def test_xlsx_header_mapping_must_not_bypass_formula_denial():
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["E-mail Address", "Opt-in Status", "Opt-in Proof"])
    ws.append(["one@example.com", "explicit", "=2+2"])
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    with pytest.raises(WorkbookPreflightError):
        handoff(stream.getvalue(), filename="contacts.xlsx",
                column_mapping={k: v for k, v in MAPPING.items()
                                if v != "first_name"})
