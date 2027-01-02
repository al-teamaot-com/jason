"""Dormant finance transformations. No transport, credential, grant or registry.

Only an authenticated finance adapter may supply the account and receipts.
Never derive the expected evidence hashes from untrusted caller data.
"""
from datetime import date, timedelta
from decimal import Decimal, localcontext
import re

from connectors.aws.read_inventory import AwsInventoryResult
from connectors.aws.service_catalog import AwsService
from .financial_aws_invoice_source import _fingerprint, _require, verify_aws_invoice_original


def verify_inventory_original(*, inventory, evidence):
    """Check the complete INF-015 result before accepting the original PDF."""
    _require(type(inventory) is AwsInventoryResult
             and inventory.service is AwsService.INVOICING
             and inventory.action == "ListInvoiceSummaries"
             and inventory.region is None and type(inventory.pages) is int
             and 1 <= inventory.pages <= 100 and inventory.selection == ()
             and type(inventory.records) is tuple and 1 <= len(inventory.records) <= 10000,
             "aws_inventory_scope")
    original = verify_aws_invoice_original(**evidence)
    summary = evidence["summary"]
    _require(inventory.account_id == summary["account_id"], "aws_inventory_account")
    rows = []
    seen = set()
    for row in inventory.records:
        _require(type(row) is dict and set(row) == {"id", "type", "year", "month"}
                 and type(row["id"]) is str and row["id"] not in seen
                 and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", row["id"])
                 and row["type"] in ("INVOICE", "CREDIT_MEMO", "PAYMENT_RECEIPT",
                                    "SETTLEMENT_STATEMENT", "SETTLEMENT_STATEMENT_CREDIT")
                 and type(row["year"]) is type(row["month"]) is int
                 and (row["year"], row["month"]) == (summary["year"], summary["month"]),
                 "aws_inventory_record")
        seen.add(row["id"])
        rows.append(row)
    _require({"id": summary["invoice_id"], "type": "INVOICE",
              "year": summary["year"], "month": summary["month"]} in rows,
             "aws_inventory_invoice")
    # Match the existing small evidence envelope limit. Oversized inventories
    # require review. Never truncate the evidence to make it fit.
    receipt = dict(account_id=inventory.account_id, organization_id=inventory.organization_id,
                   pages=inventory.pages, records=rows, source=summary["source"],
                   aws_role_binding_sha256=summary["aws_role_binding_sha256"])
    _require(_fingerprint(receipt) == summary["inventory_sha256"], "aws_inventory_receipt")
    return original


def monthly_cost_request(account, start, *, as_of_utc):
    """Build data only. A binding, finance decision and spend gate precede any call."""
    _require(type(account) is str and re.fullmatch(r"[0-9]{12}", account)
             and type(start) is date and start.day == 1 and start < date(9999, 12, 1),
             "aws_cost_scope")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    _require(type(as_of_utc) is date and end <= as_of_utc, "aws_cost_open_month")
    return dict(TimePeriod={"Start": start.isoformat(), "End": end.isoformat()},
                Granularity="MONTHLY", Metrics=["UnblendedCost"],
                Filter={"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account]}},
                GroupBy=[{"Type": "DIMENSION", "Key": key}
                         for key in ("LINKED_ACCOUNT", "SERVICE")])


def monthly_costs(*, account, start, pages, as_of_utc, page_limit=0):
    """Verify ordered (request, response) pairs already held in memory.

    No lazy iterators, SDK calls, automatic retries, extrapolation or filing.
    The limit here bounds evidence processing, not a live spending authorization.
    """
    _require(type(page_limit) is int and 1 <= page_limit <= 100
             and type(pages) is tuple and 1 <= len(pages) <= page_limit,
             "aws_cost_limit")
    base = monthly_cost_request(account, start, as_of_utc=as_of_utc)
    expected, seen, charges, currency = base, set(), {}, None
    for index, pair in enumerate(pages):
        _require(type(pair) is tuple and len(pair) == 2, "aws_cost_page")
        request, response = pair
        _require(request == expected and type(response) is dict
                 and response.get("GroupDefinitions") == base["GroupBy"],
                 "aws_cost_page")
        rows = response.get("ResultsByTime")
        _require(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict
                 and rows[0].get("TimePeriod") == base["TimePeriod"]
                 and rows[0].get("Estimated") is False, "aws_cost_period")
        groups = rows[0].get("Groups")
        _require(type(groups) is list and 0 < len(groups) <= 10000 - len(charges),
                 "aws_cost_groups")
        for group in groups:
            _require(type(group) is dict, "aws_cost_group")
            keys, metrics = group.get("Keys"), group.get("Metrics")
            _require(type(keys) is list and len(keys) == 2 and keys[0] == account
                     and type(keys[1]) is str and re.fullmatch(r"[ -~]{1,160}", keys[1])
                     and keys[1].strip() == keys[1] and keys[1] not in charges
                     and type(metrics) is dict and set(metrics) == {"UnblendedCost"},
                     "aws_cost_group")
            money = metrics["UnblendedCost"]
            _require(type(money) is dict and set(money) == {"Amount", "Unit"}
                     and type(money["Unit"]) is str and re.fullmatch("[A-Z]{3}", money["Unit"])
                     and currency in (None, money["Unit"]) and type(money["Amount"]) is str
                     and re.fullmatch(r"-?[0-9]{1,18}(?:\.[0-9]{1,18})?", money["Amount"]),
                     "aws_cost_money")
            currency = money["Unit"]
            charges[keys[1]] = Decimal(money["Amount"])
        if index + 1 == len(pages):
            _require("NextPageToken" not in response, "aws_cost_incomplete")
        else:
            token = response.get("NextPageToken")
            _require(type(token) is str and 0 < len(token) <= 8192 and token not in seen,
                     "aws_cost_cursor")
            seen.add(token)
            expected = dict(base, NextPageToken=token)
    with localcontext() as ctx:
        ctx.prec = 44
        return {"month": start.isoformat()[:7], "currency": currency,
                "unblended_cost": format(sum(charges.values()), "f"),
                "service_count": len(charges), "pages": len(pages)}
