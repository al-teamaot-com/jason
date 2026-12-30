"""Synthetic same-day Graph and Autotask reconciliation; no provider access."""
from dataclasses import replace
from datetime import date
from uuid import UUID
from copy import deepcopy
import pytest

from orchestrator.license_reconciliation import ManagedUserScope, Snapshot, reconcile_managed_users

DAY = date(2030, 12, 21)
TENANT = "11111111-1111-4111-8111-111111111111"
SCOPE = ManagedUserScope("sample", TENANT, 2, 3, 11, 12)


@pytest.fixture
def evidence():
    people = [dict(id=str(i), displayName="Synthetic", userPrincipalName=f"u{i}@example.invalid",
                   accountEnabled=True, userType="Member", assignedLicenses=[dict(skuId="sku")])
              for i in range(5)]
    people[-1]["accountEnabled"] = False
    graph = dict(users=[dict(value=people)],
                 subscribedSkus=[dict(value=[dict(id="sku-item", skuId="sku", consumedUnits=5,
                   capabilityStatus="Enabled", prepaidUnits=dict(enabled=8, warning=0,
                   suspended=0, lockedOut=0))])])
    at = dict(parent=dict(companyID=2, id=3, startDate="2030-01-01", endDate="2031-12-31"),
              contacts=[dict(contact_id=i, company_id=2, active=True) for i in (10, 20, 30)],
              associations=[dict(association_id=i, contact_id=i, company_id=2, product_id=11,
                                 start="2030-12-01", end=None) for i in (10, 20)],
              bundles=[dict(id=40, contractID=3, serviceBundleID=12)],
              bundle_units=[dict(contractID=3, contractServiceBundleID=40, serviceBundleID=12,
                                 units=3, startDate="2030-12-01", endDate="2030-12-31")])
    return dict(microsoft=Snapshot(TENANT, DAY, True, graph),
                autotask=Snapshot(2, DAY, True, at))


def test_optional_contact_review_never_infers_billing_or_exposes_addresses(evidence):
    contacts = evidence["autotask"].data["contacts"]
    contacts[0]["email"] = "U4@EXAMPLE.INVALID"
    contacts[1]["email"] = "absent@example.invalid"
    contacts[2]["email"] = "u1@example.invalid"
    users = evidence["microsoft"].data["users"][0]["value"]
    for index, user in enumerate(users, start=1):
        user["id"] = str(UUID(int=index))
    users[4]["assignedLicenses"] = []
    evidence["microsoft"].data["subscribedSkus"][0]["value"][0]["consumedUnits"] = 4
    summary = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert "contact_review" not in summary
    r = reconcile_managed_users(SCOPE, DAY, compare_contacts=True, **evidence)
    review = r.pop("contact_review")
    assert summary == r and r["desired_units"] == 2 and r["write_authority"] is False
    assert "@example" not in repr(review)
    assert dict(user_ids=[users[4]["id"]], contact_ids=[10], supported_ids=[10],
                flags=["disabled", "unlicensed"]) in review
    assert dict(user_ids=[], contact_ids=[20], supported_ids=[20], flags=["no_matching_upn"]) in review
    assert any(x["user_ids"] == [users[1]["id"]] and "licensed_member_without_support_link" in x["flags"]
               for x in review)
    contacts[1]["email"] = contacts[0]["email"].lower()
    ambiguous = reconcile_managed_users(SCOPE, DAY, compare_contacts=True, **evidence)["contact_review"]
    assert dict(user_ids=[users[4]["id"]], contact_ids=[10, 20], supported_ids=[10, 20],
                flags=["ambiguous_address"]) in ambiguous
    contacts[0]["company_id"] = 99
    assert reconcile_managed_users(SCOPE, DAY, compare_contacts=True, **evidence)["contact_review"] is None
    contacts[0]["company_id"] = SCOPE.company
    users[0]["id"] = "invalid@example.invalid"
    denied = reconcile_managed_users(SCOPE, DAY, compare_contacts=True, **evidence)
    assert denied["contact_review"] is None and denied["desired_units"] is None
    assert "@example" not in repr(denied)


def test_contact_association_drives_proposal_not_licensed_seats(evidence):
    r = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert (r["licensed_accounts"], r["enabled_licensed_members"]) == (5, 4)
    assert (r["supported_contacts"], r["current_units"], r["desired_units"], r["variance"]) == (2, 3, 2, 1)
    assert r["write_authority"] is False and "directory comparison" in [x[0] for x in r["issues"]]
    assert "u0@example.invalid" not in repr(r)


@pytest.mark.parametrize("source,change", [
    ("microsoft", dict(owner="22222222-2222-4222-8222-222222222222")),
    ("microsoft", dict(complete=False)), ("autotask", dict(owner=99)),
    ("autotask", dict(day=date(2030, 12, 20))), ("autotask", dict(complete=False)),
])
def test_incomplete_or_wrong_owner_never_proposes_quantity(evidence, source, change):
    evidence[source] = replace(evidence[source], **change)
    r = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert r["desired_units"] is None and r["variance"] is None and r["issues"]


@pytest.mark.parametrize("fault", ["duplicate", "foreign_contact", "foreign_bundle",
                                  "no_contact", "inactive", "wrong_product", "overlap", "missing_link", "bad_id"])
def test_ambiguous_provider_data_never_proposes_quantity(evidence, fault):
    d = evidence["autotask"].data
    if fault == "duplicate":
        d["associations"].append(dict(d["associations"][0], association_id=99))
    elif fault == "foreign_contact":
        d["contacts"][0]["company_id"] = 99
    elif fault == "foreign_bundle":
        d["bundle_units"][0]["contractID"] = 99
    elif fault == "no_contact":
        d["contacts"].pop(0)
    elif fault == "inactive":
        d["contacts"][0]["active"] = False
    elif fault == "wrong_product":
        d["associations"][0]["product_id"] = 99
    elif fault == "overlap":
        d["bundle_units"].append(deepcopy(d["bundle_units"][0]))
    elif fault == "missing_link":
        d["bundle_units"][0]["contractServiceBundleID"] = None
    else:
        d["contacts"][0]["contact_id"] = True
    r = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert r["desired_units"] is None and r["variance"] is None and r["issues"]
    assert r["write_authority"] is False


def test_effective_dates_and_future_bundle_changes(evidence):
    d = evidence["autotask"].data
    d["associations"][1]["start"] = "2031-01-01"
    d["bundle_units"].append(dict(d["bundle_units"][0], units=5,
                                  startDate="2031-01-01", endDate="2031-01-31"))
    r = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert (r["supported_contacts"], r["desired_units"]) == (1, 1)
    assert r["future_units"] == [("2031-01-01", 5)]


def test_complete_zero_contacts_is_not_missing_data(evidence):
    evidence["autotask"].data["associations"] = []
    r = reconcile_managed_users(SCOPE, DAY, **evidence)
    assert r["desired_units"] == 0 and r["variance"] == 3


def test_missing_graph_keeps_supported_observation_but_no_proposal(evidence):
    r = reconcile_managed_users(SCOPE, DAY, autotask=evidence["autotask"])
    assert r["supported_contacts"] == 2 and r["desired_units"] is None


def test_collect_existing_read_adapter_never_infers_or_writes(evidence):
    from orchestrator.license_reconciliation import collect_managed_users
    calls = []
    def read(scope, source, resource, selectors):
        assert scope == SCOPE
        calls.append((source, resource, selectors))
        snapshot = evidence[source]
        if source == "microsoft":
            assert resource in ("users", "subscribedSkus")
            value = snapshot.data[resource][0]
        else:
            if resource == "ContactBillingProductAssociations":
                assert selectors == dict(company_id=2, contact_ids=(10, 20, 30), product_id=11)
            value = snapshot.data[{"Contracts":"parent", "Contacts":"contacts",
                                   "ContactBillingProductAssociations":"associations",
                                   "ContractServiceBundles":"bundles",
                                   "ContractServiceBundleUnits":"bundle_units"}[resource]]
        return replace(snapshot, data=value)
    r = collect_managed_users(SCOPE, DAY, read)
    assert r["desired_units"] == 2 and r["read_errors"] == [] and r["write_authority"] is False
    assert [r for _, r, _ in calls] == [
        "users", "subscribedSkus", "Contracts", "Contacts",
        "ContactBillingProductAssociations", "ContractServiceBundles", "ContractServiceBundleUnits"]


def test_collect_rejects_cross_company_before_association_query(evidence):
    from orchestrator.license_reconciliation import collect_managed_users
    calls = []
    def read(scope, source, resource, selectors):
        calls.append(resource)
        snapshot = evidence[source]
        if resource == "Contacts":
            return replace(snapshot, data=[dict(contact_id=10, company_id=99, active=True)])
        value = snapshot.data[resource][0] if source == "microsoft" else snapshot.data["parent"]
        return replace(snapshot, data=value)
    r = collect_managed_users(SCOPE, DAY, read)
    assert r["desired_units"] is None and r["read_errors"] == [("autotask", "ValueError")]
    assert "ContactBillingProductAssociations" not in calls and "ContractServiceBundles" not in calls
