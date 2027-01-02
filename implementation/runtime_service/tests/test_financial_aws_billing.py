"""Offline only. Synthetic invoices, primary PDFs and closed-month costs."""
from dataclasses import replace
from datetime import date
import pytest

from connectors.aws.credential_binding import AwsCredentialBinding, AwsRoleBinding
from connectors.aws.platform import AwsCloudRequest
from connectors.aws.read_inventory import AwsInventoryError, read_complete_inventory
from connectors.aws.service_catalog import AwsService
from jason_runtime.financial_aws_billing import (
    monthly_cost_request, monthly_costs, verify_inventory_original,
)
from jason_runtime.financial_aws_invoice_source import _fingerprint
from jason_runtime.financial_invoice_filing import InvoiceReview
from test_financial_aws_invoice_source import ACCOUNT, OTHER, fixture, rehash

AS_OF = date(2027, 1, 1)
START = date(2026, 12, 1)
TOKEN = "synthetic-never-print"


def bundle(account=ACCOUNT, count=1):
    role = AwsRoleBinding("synthetic.billing", f"arn:aws:iam::{ACCOUNT}:role/FixtureBilling")
    binding = AwsCredentialBinding(ACCOUNT, None, role)
    action = "ListInvoiceSummaries"
    service = AwsService.INVOICING

    class Stub:
        def read(self, svc, op, region, args):
            assert region == "us-east-1"
            if svc == AwsService.STS:
                assert op == "GetCallerIdentity"
                return dict(Account=ACCOUNT, Arn=f"arn:aws:sts::{ACCOUNT}:assumed-role/FixtureBilling/jason-test")
            assert (svc, op) == (service, action)
            assert args["Selector"] == dict(ResourceType="ACCOUNT_ID", Value=ACCOUNT)
            assert args["Filter"] == dict(BillingPeriod={"Year": 2026, "Month": 12}, ReceiverRole="BUYER")
            second = args.get("NextToken") == TOKEN
            row = dict(InvoiceId="INV-001" if second else "CR-001",
                       InvoiceType="INVOICE" if second else "CREDIT_MEMO",
                       AccountId=account, BillSourceAccounts=[account], ReceiverRole="BUYER",
                       BillSourceAccountsTotalCount=count, BillingPeriod=args["Filter"]["BillingPeriod"])
            return {"InvoiceSummaries": [row], **({} if second else {"NextToken": TOKEN})}

    inv = read_complete_inventory(AwsCloudRequest(service, action, ACCOUNT, None,
        parameters={"year": 2026, "month": 12}), binding=binding, transport=Stub(),
        allowed_regions=frozenset({"us-east-1"}), allowed_operations=frozenset({(service, action)}))
    a = fixture()
    # Synthetic authenticated receipt only. Production receipts must be independent.
    a["summary"]["inventory_sha256"] = _fingerprint(dict(account_id=ACCOUNT, organization_id=None,
        pages=inv.pages, records=list(inv.records), source=a["summary"]["source"],
        aws_role_binding_sha256=a["summary"]["aws_role_binding_sha256"]))
    rehash(a)
    return inv, a


def test_billing_inventory_to_pdf():
    inv, evidence = bundle()
    assert inv.pages == 2
    result = verify_inventory_original(inventory=inv, evidence=evidence)
    assert result.sha256 == evidence["capture"]["sha256"]
    assert all(item not in repr(result) for item in [TOKEN, ACCOUNT, "INV-001", "Example Owner"])


@pytest.mark.parametrize("account,count", [(OTHER, 1), (ACCOUNT, 2)])
def test_consolidated_or_foreign_denied(account, count):
    with pytest.raises(AwsInventoryError):
        bundle(account, count)


@pytest.mark.parametrize("change", ["missing", "changed", "other", "duplicate", "wrong_period", "credit"])
def test_inventory_mismatch(change):
    inv, evidence = bundle()
    rows = inv.records
    damaged = {"missing": replace(inv, records=rows[:1]), "changed": replace(inv, pages=3),
               "other": replace(inv, account_id=OTHER), "duplicate": replace(inv, records=rows*2),
               "wrong_period": replace(inv, records=(dict(rows[0], month=11), rows[1])),
               "credit": replace(inv, records=(rows[0], dict(rows[1], type="CREDIT_MEMO")))}
    with pytest.raises(InvoiceReview):
        verify_inventory_original(inventory=damaged[change], evidence=evidence)


def costs():
    req = monthly_cost_request(ACCOUNT, START, as_of_utc=AS_OF)
    assert req["TimePeriod"] == {"Start": "2026-12-01", "End": "2027-01-01"}
    def page(service, amount):
        group = dict(Keys=[ACCOUNT, service], Metrics={"UnblendedCost": dict(Amount=amount, Unit="USD")})
        return dict(GroupDefinitions=req["GroupBy"], ResultsByTime=[
            dict(TimePeriod=dict(req["TimePeriod"]), Estimated=False, Groups=[group])])
    return ((req, dict(page("Compute", "101.375"), NextPageToken=TOKEN)),
            (dict(req, NextPageToken=TOKEN), page("Storage", "-1.125")))


def test_monthly_precision_and_no_raw_output():
    assert monthly_costs(account=ACCOUNT, start=START, as_of_utc=AS_OF, pages=costs(), page_limit=2) == {
        "month": "2026-12", "currency": "USD", "unblended_cost": "100.250",
        "service_count": 2, "pages": 2}
    assert monthly_cost_request(ACCOUNT, date(2024, 2, 1), as_of_utc=AS_OF)["TimePeriod"]["End"] == "2024-03-01"


@pytest.mark.parametrize("change", ["zero", "limit", "truncated", "cursor", "foreign", "duplicate",
    "unit", "nan", "wrong_period", "estimate", "empty", "custom_view", "no_filter", "sequence"])
def test_no_partial_or_outside_costs(change):
    pages = costs()
    req, resp = pages[-1]
    row = resp["ResultsByTime"][0]
    group = row["Groups"][0]
    money = group["Metrics"]["UnblendedCost"]
    if change == "foreign": group["Keys"][0] = OTHER
    if change == "duplicate": group["Keys"][1] = "Compute"
    if change == "unit": money["Unit"] = "EUR"
    if change == "nan": money["Amount"] = "NaN"
    if change == "wrong_period": row["TimePeriod"]["Start"] = "2025-01-01"
    if change == "estimate": row["Estimated"] = True
    if change == "empty": row["Groups"] = []
    if change == "custom_view": req["BillingViewArn"] = "unapproved"
    if change == "no_filter": del req["Filter"]
    if change == "truncated": pages = pages[:1]
    if change == "cursor": req["NextPageToken"] = "other"
    if change == "sequence": pages = pages[::-1]
    with pytest.raises(InvoiceReview) as exc:
        monthly_costs(account=ACCOUNT, start=START, as_of_utc=AS_OF, pages=pages,
                      **({} if change == "zero" else dict(page_limit=1 if change == "limit" else 2)))
    assert TOKEN not in str(exc.value)


@pytest.mark.parametrize("start", [date(2027,1,1), date(2099,1,1)])
def test_no_current_or_future_month(start):
    with pytest.raises(InvoiceReview, match="aws_cost_open_month"):
        monthly_cost_request(ACCOUNT, start, as_of_utc=AS_OF)
    with pytest.raises(InvoiceReview, match="aws_cost_open_month"):
        monthly_costs(account=ACCOUNT, start=start, as_of_utc=AS_OF, pages=costs(), page_limit=2)
