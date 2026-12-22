"""Offline full partner flow, using synthetic customer users and groups."""
from dataclasses import replace
from uuid import UUID

import pytest

from orchestrator.license_reconciliation import Mapping, reconcile
from test_partner_callback import Browser
from test_partner_authorization import GRAPH, NOW, Pilot, TARGETS

DIRECT, INDIRECT, UNNAMED = [str(UUID(int=n)) for n in (21, 22, 23)]


def group(key, name):
    return {"id": key, "displayName": name, "@odata.type": "#microsoft.graph.group"}


def source(sku, via=None, state="Active"):
    return dict(skuId=sku, assignedByGroup=via, state=state,
                error="CountViolation" if state == "Error" else None)


def populate(table, users, label):
    for index, user in enumerate(users):
        uid = user["id"] = str(UUID(int=1000+index))
        direct = [group(DIRECT, label), group(UNNAMED, None)]
        role = {"id": str(UUID(int=99)), "@odata.type": "#microsoft.graph.directoryRole"}
        prefix = f"users/{uid}/"
        table[prefix + "memberOf"] = dict(value=direct + [role])
        table[prefix + "transitiveMemberOf"] = dict(value=direct + [group(INDIRECT, "Parent"), role])
        states = user["licenseAssignmentStates"] = []
        for item in user["assignedLicenses"]:
            sku = item["skuId"]
            states.append(source(sku, DIRECT if index % 2 else None))
            if index == 0:
                states.extend([source(sku, DIRECT), source(sku, UNNAMED, "ActiveWithError")])


@pytest.fixture
def run(monkeypatch):
    api = Pilot()
    for scope, _ in TARGETS:
        table = api.records[scope.tenant]
        users = table["users"]["value"]
        users.append(dict(users[0], assignedLicenses=[], userPrincipalName="other@example.invalid"))
        populate(table, users, scope.client)
    reader = Browser(api, monkeypatch).login()

    def report(scope=TARGETS[0][0]):
        snap = reader.read(scope.client, include_groups=True)
        line = Mapping("sku", "monthly", "monthly", 1, (("s", "p"),), "purchased")
        return reconcile(replace(scope, lines=(line,)), NOW.date(), microsoft=snap)
    return api, report, api.records[TARGETS[0][0].tenant]


def test_groups_and_sources(run):
    api, report, table = run
    for scope, _ in TARGETS:
        r = report(scope)
        assert len(r["directory"]) == 6 and r["directory"][-1]["skus"] == []
        assert len(r["directory"][-1]["direct_groups"]) == 2
        assert r["licensed_accounts"] == r["inventory"]["sku"]["assigned"] == 5
        first = r["accounts"][0]
        assert first["direct_groups"] == [dict(id=DIRECT, name=scope.client), dict(id=UNNAMED, name=None)]
        assert first["nested_groups"] == [dict(id=INDIRECT, name="Parent")]
        states = first["license_sources"]
        assert [s["source"] for s in states] == ["direct", "group", "group"]
        assert states[1]["group_name"] == scope.client and states[2]["state"] == "ActiveWithError"
        assert not first["unknown_source_skus"]
        assert r["accounts"][1]["license_sources"][0]["group_id"] == DIRECT
    assert api.codes == 1


@pytest.mark.parametrize("field", ["memberOf", "transitiveMemberOf"])
def test_paged_memberships(run, field):
    _, report, table = run
    path = "users/" + table["users"]["value"][0]["id"] + "/" + field
    key = path + "?$skiptoken=2"
    table[key] = table[path]
    table[path] = {"value": [], "@odata.nextLink": GRAPH + key}
    assert report()["accounts"][0]["nested_groups"][0]["id"] == INDIRECT


@pytest.mark.parametrize("case", ["missing", "empty", "error", "unknown_group"])
def test_no_inference(run, case):
    _, report, table = run
    user = table["users"]["value"][0]
    if case == "missing":
        del user["licenseAssignmentStates"]
    elif case == "empty":
        user["licenseAssignmentStates"] = []
    else:
        user["licenseAssignmentStates"] = [source("sku", str(UUID(int=444)),
                                                  "Error" if case == "error" else "Active")]
    account = report()["accounts"][0]
    assert account["unknown_source_skus"] == ([] if case == "unknown_group" else ["sku"])
    if case == "missing":
        assert account["license_sources"] is None
    elif case == "empty":
        assert account["license_sources"] == []
    else:
        detail = account["license_sources"][0]
        assert detail["source"] == "group" and detail["group_name"] is None
        if case == "error":
            assert detail["error"] == "CountViolation"


@pytest.mark.parametrize("case", ["host", "user", "relation", "loop", "duplicate", "inconsistent",
                                   "group_id", "user_id", "denied", "source_id", "source_missing"])
def test_reject_invalid_evidence(run, case):
    api, report, table = run
    user = table["users"]["value"][0]
    path = "users/" + user["id"] + "/memberOf"
    page = table[path]
    if case == "host":
        page["@odata.nextLink"] = "https://example.invalid"
    elif case == "user":
        page["@odata.nextLink"] = GRAPH + "users/" + str(UUID(int=1001)) + "/memberOf?x"
    elif case == "relation":
        page["@odata.nextLink"] = GRAPH + path.replace("memberOf", "transitiveMemberOf") + "?x"
    elif case == "loop":
        page["@odata.nextLink"] = GRAPH + path + "?x"
        table[path + "?x"] = page
    elif case == "duplicate":
        page["value"].append(page["value"][0])
    elif case == "inconsistent":
        table[path.replace("memberOf", "transitiveMemberOf")]["value"] = []
    elif case == "group_id":
        page["value"][0]["id"] = "invalid"
    elif case == "user_id":
        user["id"] = "../me"
    elif case == "denied":
        table[path] = dict(error={"code": "Forbidden"})
    elif case == "source_id":
        user["licenseAssignmentStates"][0]["assignedByGroup"] = ""
    else:
        del user["licenseAssignmentStates"][0]["assignedByGroup"]
    with pytest.raises((ValueError, KeyError)):
        report()
    assert all("../" not in url for _, url in api.reads)


def test_requested_fields_and_lightweight_default(monkeypatch):
    api = Pilot()
    scope = TARGETS[0][0]
    table = api.records[scope.tenant]
    populate(table, table["users"]["value"], scope.client)
    browser = Browser(api, monkeypatch)
    reader = browser.login()
    reader.read(scope.client)
    assert not any("licenseAssignmentStates" in url or "/users/" in url for url in browser.sent)
    browser.sent.clear()
    reader.read(scope.client, include_groups=True)
    assert any(url.startswith(GRAPH + "users?") and "licenseAssignmentStates" in url
               for url in browser.sent)
    links = [url for url in browser.sent if url.startswith(GRAPH + "users/")]
    assert len(links) == 10 and all(url.endswith("?%24select=id%2CdisplayName") for url in links)
