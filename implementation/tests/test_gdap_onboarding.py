"""Provider responses are synthetic. No tenant sessions or provider writes."""
from copy import deepcopy
from dataclasses import replace

import pytest

from orchestrator.gdap_onboarding import DIRECTORY_READERS as READ, RELATIONS, onboard
from test_partner_authorization import GRAPH, ROLE, NOW, TARGETS, Pilot
from test_partner_callback import Browser
from test_partner_directory import populate


def details(*roles):
    return {"unifiedRoles": [{"roleDefinitionId": role} for role in roles]}


def prepare(api, targets=TARGETS):
    rows = []
    for s, _ in targets:
        b = api.auth.bindings[s.client]
        path = RELATIONS + "/" + b.relationship_id
        row = api.graph[path]
        row.update(displayName="Example " + s.client, accessDetails=details(READ))
        api.graph[path + "/accessAssignments"]["value"][0]["accessDetails"] = details(READ)
        api.auth.bindings[s.client] = replace(b, relationship_id=None, reader_role_id=READ)
        rows.append(row)
    api.graph[RELATIONS] = {"value": rows}
    return rows


@pytest.fixture
def run(monkeypatch):
    api = Pilot()
    rows = prepare(api)
    for s, _ in TARGETS:
        table = api.records[s.tenant]
        populate(table, table["users"]["value"], s.client)
    browser = Browser(api, monkeypatch)
    reader = browser.login()
    first = TARGETS[0][0].client
    assignment = api.graph[RELATIONS + "/" + rows[0]["id"] + "/accessAssignments"]["value"]
    return api, first, rows, assignment, reader


def test_full_directory_by_tenant_across_pages(run):
    api, client, _, _, _ = run
    table = api.records[TARGETS[0][0].tenant]
    users = table["users"]["value"]
    guest = dict(users[0], userPrincipalName="guest@example.invalid", assignedLicenses=[],
                 userType="Guest", accountEnabled=False)
    populate(table, users + [guest], client)
    table["users"]["@odata.nextLink"] = GRAPH + "users?$skiptoken=2"
    table["users?$skiptoken=2"] = dict(value=[guest])
    for path in ("subscribedSkus", f'users/{guest["id"]}/memberOf',
                 f'users/{guest["id"]}/transitiveMemberOf'):
        key = path + "?$skiptoken=2"
        table[key] = table[path]
        table[path] = {"value": [], "@odata.nextLink": GRAPH + key}
    report = onboard(api.auth, client, include_users=True)
    assert report["status"] == "verified" and report["licensed_accounts"] == 5
    assert report["counts"] == dict(total=6, enabled=5, disabled=1, members=5, guests=1,
                                    other=0, licensed=5, unlicensed=1)
    assert report["pages"] == dict(users=2, subscribedSkus=2, memberOf=7, transitiveMemberOf=7)
    assert report["skus"] == {"sku": dict(part_number="EXAMPLE", assigned=5, consumed=5)}
    only, = report["unlicensed_users"]
    assert only["id"] == guest["id"] and not only["skus"]
    assert only["direct_groups"][0]["name"] == client and only["nested_groups"][0]["name"] == "Parent"
    other = onboard(api.auth, TARGETS[1][0].client, include_users=True)
    assert other["unlicensed_users"] == [] and other["counts"]["total"] == 5
    assert onboard(api.auth, client, include_users=True) == report
    assert api.codes == 1 and api.posts == [TARGETS[i][0].tenant for i in (0, 1, 0)]


def test_missing_sku_description_never_returns_verified_detail(run):
    api, client, _, _, _ = run
    del api.records[TARGETS[0][0].tenant]["subscribedSkus"]["value"][0]["skuPartNumber"]
    with pytest.raises(KeyError):
        onboard(api.auth, client, include_users=True)


def test_unbound_scoped_read(run):
    api, client, rows, _, reader = run
    with pytest.raises(PermissionError):
        reader.read(client)
    for scope, _ in TARGETS:
        result = onboard(api.auth, scope.client)
        assert result["status"] == "verified" and result["licensed_accounts"] == 5
        assert result["tenant"] == scope.tenant and not result["additional_group_roles"]
        assert api.auth.bindings[scope.client].relationship_id is None
        assert not {"licensed_users", "unlicensed_users", "skus", "counts", "pages"} & result.keys()
    assert api.codes == 1 and len(api.posts) == 2
    with pytest.raises(PermissionError):
        reader.read(client)


@pytest.mark.parametrize("case", ["new", "expired", "terminated", "timestamp", "missing_role"])
def test_draft_only(run, case):
    api, key, rows, _, _ = run
    if case == "new":
        rows.pop(0)
    elif case == "missing_role":
        rows[0]["accessDetails"] = details(ROLE)
    elif case == "timestamp":
        rows[0]["endDateTime"] = NOW.isoformat()
    else:
        rows[0]["status"] = case
    result = onboard(api.auth, key)
    assert result == onboard(api.auth, key)
    assert result["status"] == "request_relationship" and result["customer_approval_required"]
    assert result["reason"] == ({"new": "no_relationship", "missing_role": "missing_role"}
                                .get(case, "expired_or_terminated"))
    draft = result["draft"]
    assert draft["accessDetails"] == details(READ)
    assert draft["duration"] == "P730D" and draft["autoExtendDuration"] == "P180D"
    rows[-1]["displayName"] = draft["displayName"]
    assert onboard(api.auth, key)["draft"]["displayName"] != draft["displayName"]
    assert not api.posts and not api.reads


@pytest.mark.parametrize("state", ["created", "approvalPending", "approved", "activating"])
def test_wait_no_duplicate(run, state):
    api, key, rows, _, _ = run
    rows[0]["status"] = state
    result = onboard(api.auth, key)
    assert result["status"] == "await_relationship" and "draft" not in result and not api.posts


def test_recheck_complete_lifecycle(run):
    api, key, rows, assignments, _ = run
    def check(expected):
        assert onboard(api.auth, key)["status"] == expected

    row = rows.pop(0)
    check("request_relationship")
    rows.append(row)
    row["status"] = "approvalPending"
    check("await_relationship")
    row["status"] = "active"
    assignment = assignments.pop()
    check("assign_reader")
    assignments.append(assignment)
    assignment["status"] = "pending"
    check("await_assignment")
    assignment.update(status="active", accessDetails=details(ROLE))
    check("add_reader")
    assignment["accessDetails"] = details(READ)
    members = api.members["value"]
    member = members.pop()
    check("missing_group_membership")
    assert not api.posts
    members.append(member)
    ok = api.reply
    api.reply = {"error": "consent_required"}
    check("consent_required")
    api.reply = {"error": "interaction_required"}
    check("access_unverified")
    assert not api.reads
    api.reply = ok
    check("verified")
    row["status"] = "expired"
    check("request_relationship")
    assert len(api.posts) == 3


@pytest.mark.parametrize("change", ["unrelated", "pending", "ambiguous", "old", "error", "extra"])
def test_multiple_relationships(run, change):
    api, key, rows, assignments, _ = run
    alternate = deepcopy(rows[0])
    alternate.update(id="alternative", displayName="Another")
    rows.append(alternate)
    path = RELATIONS + "/alternative"
    api.graph[path] = alternate
    api.graph[path + "/accessAssignments"] = {"value": deepcopy(assignments)}
    if change == "unrelated":
        alternate["accessDetails"] = details(ROLE)
    if change == "pending":
        alternate["status"] = "approvalPending"
    if change == "old":
        alternate["status"] = "expired"
    if change == "extra":
        rows.pop()
        assignments[0]["accessDetails"] = details(ROLE, READ)
    if change == "error":
        rows.pop()
        assignments[0]["status"] = "error"
    result = onboard(api.auth, key)
    if change in ("ambiguous", "error"):
        assert result["status"] == ("review_binding" if change == "ambiguous" else "review_assignment")
        assert not api.posts
    else:
        assert result["status"] == "verified" and result["relationship"] == rows[0]["id"]
        assert result["additional_group_roles"] == (change == "extra")


def test_paging(run):
    api, key, rows, _, _ = run
    url = RELATIONS + "?$skiptoken=2"
    api.graph[url] = dict(value=[rows.pop(0)])
    api.graph[RELATIONS]["@odata.nextLink"] = url
    assert onboard(api.auth, key)["status"] == "verified"


@pytest.mark.parametrize("case", ["unknown", "pin", "role", "duplicate", "cross", "cycle", "malformed"])
def test_refuse_unsafe_evidence(run, case):
    api, key, rows, _, _ = run
    b = api.auth.bindings[key]
    if case == "unknown":
        key = "unregistered"
    if case == "pin":
        api.auth.bindings[key] = replace(b, relationship_id=rows[1]["id"])
    if case == "role":
        api.auth.bindings[key] = replace(b, reader_role_id=ROLE)
    if case == "duplicate":
        rows.append(rows[0])
    if case == "cross":
        api.graph[RELATIONS]["@odata.nextLink"] = "https://example.invalid"
    if case == "cycle":
        url = RELATIONS + "?$skiptoken=2"
        api.graph[RELATIONS]["@odata.nextLink"] = url
        api.graph[url] = {"value": [], "@odata.nextLink": url}
    if case == "malformed":
        rows[0]["endDateTime"] = "2031-01-01"
    with pytest.raises((PermissionError, ValueError)):
        onboard(api.auth, key)
    assert not api.posts and not api.reads


def test_unbound_draft(run):
    api, key, rows, _, _ = run
    row = rows.pop(0)
    draft = onboard(api.auth, key)["draft"]
    assert draft["customer"] == {"tenantId": TARGETS[0][0].tenant}
    row.update(status="approvalPending", customer=None)
    rows.append(row)
    assert onboard(api.auth, key)["draft"] == draft
    row.update(displayName=draft["displayName"])
    assert onboard(api.auth, key)["status"] == "review_unbound_request"
    assert not api.posts


def test_pinned_expired_replacement_requires_review(run):
    api, key, rows, _, _ = run
    api.auth.bindings[key] = replace(api.auth.bindings[key], relationship_id="expired-pin")
    assert onboard(api.auth, key)["status"] == "review_missing_binding"
    rows.append(dict(rows[0], id="expired-pin", status="expired"))
    assert onboard(api.auth, key)["status"] == "review_binding"
    assert not api.posts


def test_explicit_consent_error_code(run):
    api, key, _, _, _ = run
    api.reply = {"error": "invalid_grant", "error_codes": [65001]}
    assert onboard(api.auth, key)["status"] == "consent_required"
    assert not api.reads


def test_verification_requires_matching_domain(run):
    api, key, _, _, _ = run
    api.records[TARGETS[0][0].tenant]["organization"]["value"][0]["verifiedDomains"] = []
    with pytest.raises(ValueError):
        onboard(api.auth, key)
    assert api.reads == [(TARGETS[0][0].tenant, "organization")]
