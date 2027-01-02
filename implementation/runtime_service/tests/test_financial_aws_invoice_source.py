"""Synthetic original PDF bytes through actual pypdf and existing dedup code."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import pytest

from jason_runtime.financial_document_discovery import _digest
from jason_runtime.financial_aws_invoice_source import (
    verify_aws_invoice_original, aws_archive_disposition, _fingerprint,
)
from jason_runtime.financial_invoice_filing import InvoiceReview

ACCOUNT = "123456789012"
OTHER = "210987654321"
NOW = datetime(2027,1,2,12,tzinfo=timezone.utc)
LINES = ["Vendor: Amazon Web Services", "Bill To: Example Owner",
         "Invoice Number: INV-001", "Invoice Date: 2027-01-01",
         "AWS Account ID: 1234-5678-9012", "Billing Period: 2026-12"]


def pdf(lines):
    # Minimal actual PDF, no new report-generation dependency in runtime.
    def esc(v):return v.replace("\\","\\\\").replace("(","\\(").replace(")","\\)")
    stream=("BT /F1 11 Tf 50 740 Td 16 TL\n"+"\n".join(
        f"({esc(v)}) Tj T*" for v in lines)+"\nET").encode()
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream"]
    data=b"%PDF-1.4\n"; offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(data));data+=f"{i} 0 obj\n".encode()+obj+b"\nendobj\n"
    xref=len(data)
    data+=b"xref\n0 6\n0000000000 65535 f \n"+b"".join(f"{n:010d} 00000 n \n".encode() for n in offsets[1:])
    return data+f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def fixture(lines=LINES):
    body=pdf(lines)
    binding=dict(account_id=ACCOUNT,vendor_id="v-aws",vendor_name="Amazon Web Services",
        legal_owner="Example Owner",verification_status="verified",
        evidence_ref="qbo:vendor:v-aws+autotask:vendor:v-aws",aws_role_binding_sha256="a"*64)
    summary=dict(source="aws.invoicing.ListInvoiceSummaries",account_id=ACCOUNT,invoice_id="INV-001",
        invoice_type="INVOICE",receiver_role="BUYER",bill_source_accounts=[ACCOUNT],bill_source_count=1,
        year=2026,month=12,issued_date="2027-01-01",inventory_sha256="b"*64,
        observed_at=(NOW-timedelta(seconds=45)).isoformat(),aws_role_binding_sha256="a"*64)
    capture=dict(source="aws.invoicing.GetInvoicePDF",account_id=ACCOUNT,requested_invoice_id="INV-001",
        returned_invoice_id="INV-001",document_kind="primary",summary_sha256=_fingerprint(summary),
        source_binding_sha256=_fingerprint(binding),aws_role_binding_sha256="a"*64,
        sha256=sha256(body).hexdigest(),size_bytes=len(body),observed_at=(NOW-timedelta(seconds=10)).isoformat())
    return dict(binding=binding,expected_binding_sha256=_fingerprint(binding),policy_sha256="c"*64,
        summary=summary,expected_summary_sha256=_fingerprint(summary),capture=capture,
        expected_capture_sha256=_fingerprint(capture),data=body,now=NOW,max_bytes=4194304)


def rehash(a):
    # Synthetic trusted hashes solely to exercise field gates beyond digest.
    a["expected_binding_sha256"]=_fingerprint(a["binding"])
    a["expected_summary_sha256"]=_fingerprint(a["summary"])
    a["capture"]["summary_sha256"]=a["expected_summary_sha256"]
    a["capture"]["source_binding_sha256"]=a["expected_binding_sha256"]
    a["expected_capture_sha256"]=_fingerprint(a["capture"])


def test_actual_primary_pdf_and_canonical_mail_key():
    a=fixture()
    result=verify_aws_invoice_original(**a)
    assert result.invoice_key==_digest("v-aws","inv-001","2027-01-01")
    assert result.source_kind=="aws_invoice_primary_pdf_v1"
    assert result.source_key==_digest("aws_invoice_primary_pdf_v1",ACCOUNT,"INV-001","2026-12")
    assert result.sha256==sha256(a["data"]).hexdigest()
    assert result.size_bytes==len(a["data"])
    public=json.dumps(asdict(result))
    assert all(s not in public for s in (ACCOUNT,"INV-001","Example Owner","mailbox","attachment_id","message_id","https://"))


@pytest.mark.parametrize("field,value",[
    ("account_id",OTHER), ("receiver_role","SELLER"), ("invoice_type","CREDIT_MEMO"),
    ("bill_source_count",2), ("bill_source_count",True), ("bill_source_accounts",[OTHER]),
    ("year",2027), ("month",11), ("invoice_id","INV-002"), ("issued_date","2027-01-02"),
    ("aws_role_binding_sha256","d"*64), ("observed_at","2020-01-01T00:00:00+00:00"),
])
def test_wrong_summary_denied_even_with_synthetic_authentic_digest(field,value):
    a=fixture();a["summary"][field]=value;rehash(a)
    with pytest.raises(InvoiceReview): verify_aws_invoice_original(**a)


@pytest.mark.parametrize("field,value",[
    ("account_id",OTHER),("requested_invoice_id","INV-002"),("returned_invoice_id","INV-002"),
    ("document_kind","supplemental"),("aws_role_binding_sha256","d"*64),
    ("observed_at","2020-01-01T00:00:00+00:00"),("sha256","f"*64),("size_bytes",0),
    ("DocumentUrl","https://example.invalid/signed?secret=synthetic"),
])
def test_wrong_capture_denied_without_echo(field,value):
    a=fixture();a["capture"][field]=value;rehash(a)
    with pytest.raises(InvoiceReview) as exc: verify_aws_invoice_original(**a)
    assert "https://" not in str(exc.value) and "secret" not in str(exc.value)


@pytest.mark.parametrize("lines",[
    LINES[:-2]+["AWS Account ID: 210987654321","Billing Period: 2026-12"],
    LINES[:-1]+["Billing Period: 2026-11"],
    LINES+["AWS Account ID: invalid"],
    LINES+["Billing Period: 2026-11"],
    [x.replace("Example Owner","Other Owner") for x in LINES],
    [x.replace("INV-001","INV-002") for x in LINES],
    LINES+["Credit memo"],
    LINES+["AWS Account ID 210987654321"],
    LINES+["AWS Account ID210987654321"],
    LINES+["Billing Period - 2026-11"],
    LINES+["Invoice Date: invalid"],
    LINES+["Invoice Number - INV-002"],
    LINES+["Bill To Other Owner"],
    LINES+["Vendor - Other Vendor"],
    LINES[:-2], ["No recognized actual invoice layout"],
])
def test_actual_pdf_conflict_or_unknown_layout_denies(lines):
    with pytest.raises(InvoiceReview): verify_aws_invoice_original(**fixture(lines))


def test_changed_original_or_evidence_or_unverified_mapping_denied():
    for which in ("bytes","digest","mapping","bound"):
        a=fixture()
        if which=="bytes": a["data"]+=b"x"
        elif which=="digest":a["expected_capture_sha256"]="0"*64
        elif which=="mapping":a["binding"]["verification_status"]="candidate";rehash(a)
        else:a["max_bytes"]=10
        with pytest.raises(InvoiceReview):verify_aws_invoice_original(**a)


def test_existing_complete_duplicate_scanner_and_mail_receipt_reuse():
    a=fixture();r=verify_aws_invoice_original(**a)
    def matching(**scope):
        assert scope=={"site_id":"site","drive_id":"drive","folder_id":"root"}
        return {"coverage_complete":True,"site_id":"site","drive_id":"drive",
                "items":[{"id":"saved","file":{},"size":len(a["data"])}]}
    def empty(**_):
        return {"coverage_complete":True,"site_id":"site","drive_id":"drive","items":[]}
    def read(**scope):
        assert scope=={"site_id":"site","drive_id":"drive","item_id":"saved"}
        return a["data"]
    # Existing email source key is distinct; identical canonical key and
    # verified old original bytes converge without a new upload.
    old=dict(invoice_key=r.invoice_key,source_key=_digest("mail-existing"),sha256=r.sha256,
             stored_sha256=r.sha256,drive_id="drive",item_id="saved")
    ports=dict(data=a["data"],site_id="site",drive_id="drive",root_id="root",
        list_children=matching,read_content=read,max_items=10,max_depth=2,
        scopes_complete=True,invoice_receipts=[old],receipts_complete=True)
    assert aws_archive_disposition(r,**ports)=="reused_exact_bytes"
    assert aws_archive_disposition(r,**{**ports,"list_children":empty,"invoice_receipts":[]})=="candidate_only"
    for changed in ({**old,"sha256":"0"*64},{**old,"invoice_key":"f"*64},{**old,"item_id":"other"}):
        with pytest.raises(InvoiceReview):aws_archive_disposition(r,**{**ports,"invoice_receipts":[changed]})
    for override in ({"list_children":empty},{"receipts_complete":False},
        {"list_children":lambda **_:{"coverage_complete":False,"items":[]}},
        {"list_children":lambda **_:{"coverage_complete":True,"site_id":"other","drive_id":"drive","items":[]}},
        {"data":a["data"]+b"x"}):
        with pytest.raises(InvoiceReview):aws_archive_disposition(r,**{**ports,**override})
    # No scope completeness, no negative claim; positive exact-byte match
    # is safe, because it cannot introduce a write.
    with pytest.raises(InvoiceReview):aws_archive_disposition(r,**{**ports,"scopes_complete":False,
        "list_children":empty,"invoice_receipts":[]})

    def unknown_failure(**_):raise Exception("https://example.invalid/signed?secret=synthetic")
    with pytest.raises(InvoiceReview) as exc:
        aws_archive_disposition(r,**{**ports,"list_children":unknown_failure})
    assert str(exc.value)=="aws_archive_incomplete" and exc.value.__context__ is None


def test_matching_future_issue_date_still_denies():
    a=fixture([x.replace("2027-01-01","2027-02-01") for x in LINES])
    a["summary"]["issued_date"]="2027-02-01";rehash(a)
    with pytest.raises(InvoiceReview,match="aws_future_issue_date"):
        verify_aws_invoice_original(**a)
