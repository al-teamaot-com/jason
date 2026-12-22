"""Synthetic records only. No client identifiers, provider calls or credentials."""
from dataclasses import replace
from datetime import date
import unittest

from orchestrator.license_reconciliation import Mapping, Scope, Snapshot, collect, reconcile


class Pilot(unittest.TestCase):
    def setUp(self):
        self.date = date(2030, 12, 21)
        self.line = Mapping("sku", "monthly", "monthly", 11, (("sub", "product"),), "purchased")
        self.scope = Scope("sample", "tenant", "customer", 2, 3, (self.line,))
        self.users = [dict(id=str(i), displayName="Example", userPrincipalName=f"u{i}@example.invalid",
                           accountEnabled=True, userType="Member", assignedLicenses=[dict(skuId="sku")])
                      for i in range(5)]
        self.sku = dict(id="item", skuId="sku", consumedUnits=5, capabilityStatus="Enabled",
                        prepaidUnits=dict(enabled=8, warning=0, suspended=0, lockedOut=0))
        self.ms = dict(users=[dict(value=self.users)], subscribedSkus=[dict(value=[self.sku])])
        self.product = dict(mpn="product", quantity="8.0")
        sub = dict(customerId="customer", id="sub", status="active")
        self.im = dict(pages=[dict(data=[sub], pagination=dict(offset=0, total=1))],
                       details={"sub": dict(sub, products=[self.product])})
        self.period = dict(contractID=3, contractServiceID=4, serviceID=11, units=8,
                           startDate="2030-12-01", endDate="2030-12-31")
        self.at = dict(parent=dict(companyID=2, id=3, startDate="2030-01-01", endDate="2031-12-31"),
                       services=[dict(id=4, contractID=3, serviceID=11)], units=[self.period])
        self.inputs = dict(microsoft=Snapshot("tenant", self.date, True, self.ms),
                           ingram=Snapshot("customer", self.date, True, self.im),
                           autotask=Snapshot(2, self.date, True, self.at))

    def report(self):
        return reconcile(self.scope, self.date, **self.inputs)

    def test_spare_and_scheduled_change(self):
        self.at["units"].append(dict(self.period, startDate="2031-01-01", endDate="2031-01-31", units=5))
        r = self.report()
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["lines"][0]["variance"], 0)
        self.assertEqual(r["inventory"]["sku"]["spare"], 3)
        self.assertEqual(r["lines"][0]["upcoming"], [("2031-01-01", 5)])
        self.date = date(2031, 1, 1)
        self.inputs["autotask"] = replace(self.inputs["autotask"], day=self.date)
        row = self.report()["lines"][0]
        self.assertEqual(row["units"], 5)
        self.assertIsNone(row["variance"])

    def test_short_without_graph(self):
        self.inputs.pop("microsoft")
        self.product["quantity"] = "6.0"
        self.period["units"] = 4
        r = self.report()
        self.assertIsNone(r["licensed_accounts"])
        self.assertEqual(r["lines"][0]["variance"], -2)

    def test_excess(self):
        self.period["units"] = 9
        self.assertIn((11, "excess", 1), self.report()["issues"])

    def test_other_supplier(self):
        self.sku["prepaidUnits"]["enabled"] = 10
        self.assertIn(("sku", "check other suppliers or mappings"), self.report()["issues"])

    def test_unavailable_sources(self):
        for source in self.inputs:
            for changes in [dict(owner="other"), dict(complete=False), dict(day=date(2029, 1, 1))]:
                copy = dict(self.inputs)
                copy[source] = replace(copy[source], **changes)
                r = reconcile(self.scope, self.date, **copy)
                if source == "microsoft":
                    self.assertIsNone(r["accounts"])
                    self.assertEqual(r["lines"][0]["variance"], 0)
                else:
                    self.assertIsNone(r["lines"][0]["variance"])

    def test_wrong_inner_owners(self):
        self.at["parent"]["companyID"] = 99
        self.im["details"]["sub"]["customerId"] = "other"
        row = self.report()["lines"][0]
        self.assertIsNone(row["purchased"])
        self.assertIsNone(row["units"])

    def test_incomplete_pages(self):
        self.ms["users"][0]["@odata.nextLink"] = "more"
        self.im["pages"][0]["pagination"]["total"] = 2
        r = self.report()
        self.assertIsNone(r["licensed_accounts"])
        self.assertIsNone(r["lines"][0]["variance"])

    def test_user_in_multiple_products(self):
        self.users[0].update(accountEnabled=False, userType="Guest")
        self.users[0]["assignedLicenses"].extend([dict(skuId="sku"), dict(skuId="other")])
        self.ms["users"] = [{"value": self.users[:2], "@odata.nextLink": "more"},
                            {"value": self.users[2:]}]
        r = self.report()
        self.assertEqual(r["licensed_accounts"], 5)
        self.assertEqual(r["inventory"]["sku"]["assigned"], 5)
        self.assertEqual(r["inventory"]["other"]["assigned"], 1)
        self.assertFalse(r["accounts"][0]["enabled"])

    def test_duplicate_assignment_page(self):
        self.users.append(self.users[0])
        self.assertIsNone(self.report()["accounts"])

    def test_bad_units(self):
        for value in ("1.5", -1, True, "NaN", None):
            self.product["quantity"] = value
            self.assertIsNone(self.report()["lines"][0]["variance"])

    def test_missing_or_overlapping_units(self):
        for periods in [[], [self.period, self.period]]:
            self.at["units"] = periods
            self.assertIsNone(self.report()["lines"][0]["units"])

    def test_multiple_contract_lines(self):
        self.at["services"].append(dict(id=6, contractID=3, serviceID=11))
        self.assertIsNone(self.report()["lines"][0]["variance"])

    def test_duplicate_mapping(self):
        self.scope = replace(self.scope, lines=(self.line, replace(self.line, service=12)))
        with self.assertRaises(ValueError):
            self.report()

    def test_fixed_agreement(self):
        self.scope = replace(self.scope, lines=(replace(self.line, basis="fixed"),))
        self.assertIsNone(self.report()["lines"][0]["variance"])

    def test_mixed_capacity(self):
        self.sku["prepaidUnits"]["warning"] = 1
        self.assertIsNone(self.report()["inventory"]["sku"]["spare"])

    def test_shared_line(self):
        self.im["details"]["sub"]["products"].append(dict(mpn="another", quantity=2))
        self.scope = replace(self.scope, lines=(replace(self.line,
                             products=self.line.products + (("sub", "another"),)),))
        self.assertEqual(self.report()["lines"][0]["purchased"], 10)

    def adapter(self, scope, source, resource, params):
        self.assertEqual(scope, self.scope)
        self.calls.append((source, resource, params))
        if source == "microsoft":
            data = self.ms[resource][int("continuation" in params)]
        elif source == "ingram":
            if resource == "subscriptions":
                data = self.im["pages"][params["offset"]]
            else:
                data = self.im["details"][params["subscriptionId"]]
        else:
            data = self.at[{"Contracts": "parent", "ContractServices": "services",
                            "ContractServiceUnits": "units"}[resource]]
        return replace(self.inputs[source], data=data)

    def test_full_read(self):
        self.calls = []
        self.ms["users"] = [{"value": self.users[:2],
                             "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=x"},
                            {"value": self.users[2:]}]
        self.im["pages"][0]["pagination"]["total"] = 2
        self.im["pages"].append(dict(data=[dict(id="expired", customerId="customer", status="expired")],
                                     pagination=dict(total=2, offset=1)))
        r = collect(self.scope, self.date, self.adapter)
        self.assertEqual(r["issues"], [])
        self.assertEqual(len(self.calls), 9)
        self.assertEqual(r["licensed_accounts"], 5)
        self.assertEqual(self.calls[-1][-1], {"contractID": 3})

    def test_denied_graph(self):
        self.calls = []

        def read(scope, source, resource, params):
            if source == "microsoft":
                raise PermissionError("sensitive text")
            return self.adapter(scope, source, resource, params)

        r = collect(self.scope, self.date, read)
        self.assertNotIn("sensitive text", str(r))
        self.assertEqual(r["read_errors"], [("microsoft", "PermissionError")])
        self.assertIsNone(r["accounts"])
        self.assertEqual(r["lines"][0]["variance"], 0)

    def test_no_followup_out_of_scope(self):
        self.calls = []
        self.ms["users"][0]["@odata.nextLink"] = "https://example.invalid/"
        self.at["parent"]["companyID"] = 8
        self.im["pages"][0]["data"][0]["customerId"] = "outside"
        r = collect(self.scope, self.date, self.adapter)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(r["read_errors"]), 3)
        self.assertIsNone(r["lines"][0]["variance"])
        self.assertIsNone(r["accounts"])

    def test_unmapped_products_do_not_hide(self):
        self.im["details"]["sub"]["products"].append(dict(mpn="unmapped", quantity="2"))
        self.assertIn(("Ingram", "unmapped products", 1), self.report()["issues"])
