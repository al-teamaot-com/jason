from types import SimpleNamespace

import pytest

from connectors.it_glue.requester_authorization import ItGlueRequesterAuthorization


class Connector:
    def __init__(self):
        self.found = {"data": [{"id": "7", "type": "users"}], "meta": {"total-count": 1}}
        self.details = {"data": {"id": "7", "type": "users", "attributes": {
            "email": "person@example.com", "role-name": "Administrator", "my-glue": False,
            "active": True, "resource-authorizations": {"document": True},
        }}}
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return SimpleNamespace(data=self.found if len(self.calls) == 1 else self.details)


def check(connector, attributes=None):
    request = SimpleNamespace(correlation_id="c", principal_id="p", organization_id="o",
                              client_id="i", policy_ids=(), requester_kind="human")
    return ItGlueRequesterAuthorization(connector).permits_admin_document(
        request=request, email="person@example.com", attributes=attributes or {"my-glue": False})


def test_exact_active_administrator_and_document_permission():
    c = Connector()
    assert check(c)
    assert [x.context.capability for x in c.calls] == [
        "it_glue.user.search", "it_glue.user.document_authorization.get"]
    assert c.calls[0].arguments == {"email": "person@example.com"}
    assert c.calls[1].arguments == {"user_id": "7"}


@pytest.mark.parametrize("key,value", [
    ("role-name", "Editor"), ("my-glue", True), ("email", "other@example.com"),
    ("active", False), ("active", None), ("resource-authorizations", {"document": False}),
    ("resource-authorizations", {}), ("status", "disabled"),
])
def test_user_must_have_positive_authorization(key, value):
    c = Connector()
    c.details["data"]["attributes"][key] = value
    assert not check(c)


def test_duplicate_unbound_myglue_and_failed_provider_deny():
    c = Connector()
    c.found["meta"]["total-count"] = 2
    assert not check(c)
    assert len(c.calls) == 1
    assert not check(Connector(), {"my-glue": True})
    assert not check(Connector(), {"my-glue": None})
    c = Connector()
    c.details["data"]["id"] = "8"
    assert not check(c)
    c = Connector()
    c.execute = lambda request: (_ for _ in ()).throw(RuntimeError("unavailable"))
    assert not check(c)


def test_conflicting_or_malformed_active_state_denies():
    c = Connector()
    attrs = c.details["data"]["attributes"]
    attrs.update({"active": "false", "status": "active"})
    assert not check(c)


def test_access_check_uses_existing_connector_and_read_only_routes():
    from connectors.it_glue.connector import ItGlueConnector

    fixture = Connector()

    class Secrets:
        def resolve(self, logical_name, context):
            assert logical_name == "it_glue.readonly"
            return {"api_key": "fixture"}

    class Transport:
        def __init__(self):
            self.calls = []
        def request(self, **kwargs):
            self.calls.append(kwargs)
            return fixture.found if len(self.calls) == 1 else fixture.details

    class Audit:
        def record(self, *args):
            pass

    transport = Transport()
    connector = ItGlueConnector(secrets=Secrets(), transport=transport, audit=Audit())
    assert check(connector)
    assert [(c["method"], c["url"], c["params"]) for c in transport.calls] == [
        ("GET", "https://api.itglue.com/users", {"filter[email]": "person@example.com"}),
        ("GET", "https://api.itglue.com/users/7", {"check_authorization": "Document"}),
    ]


def test_requester_group_membership_is_not_document_authorization():
    c = Connector()
    initial = c.execute
    def execute(request):
        if request.context.capability == "it_glue.group.membership.get":
            c.calls.append(request)
            return SimpleNamespace(data={"data": {"id": "8", "type": "groups",
                "attributes": {"my-glue": False}, "relationships": {"users": {"data": [
                    {"id": "7", "type": "users"}]}}}})
        return initial(request)
    c.execute = execute
    request = SimpleNamespace(correlation_id="c", principal_id="p", organization_id="o",
                              client_id=None, policy_ids=(), requester_kind="human")
    verifier = ItGlueRequesterAuthorization(c)
    assert verifier.requester_in_group(request=request, email="person@example.com", group_id=8)
    assert [x.context.capability for x in c.calls] == ["it_glue.user.search",
        "it_glue.user.document_authorization.get", "it_glue.group.membership.get"]


@pytest.mark.parametrize("group_id", [None, True, 0, -1, "invalid"])
def test_bad_group_id_never_invokes_provider(group_id):
    c = Connector()
    assert not ItGlueRequesterAuthorization(c).requester_in_group(
        request=None, email="person@example.com", group_id=group_id)
    assert not c.calls


@pytest.mark.parametrize("group", [
    {"id": "9", "type": "groups", "attributes": {"my-glue": False},
     "relationships": {"users": {"data": [{"id": "7", "type": "users"}]}}},
    {"id": "8", "type": "groups", "attributes": {"my-glue": True},
     "relationships": {"users": {"data": [{"id": "7", "type": "users"}]}}},
    {"id": "8", "type": "groups", "attributes": {"my-glue": False},
     "relationships": {"users": {"data": [{"id": "99", "type": "users"}]}}},
    {"id": "8", "type": "groups", "attributes": {"my-glue": False}},
])
def test_group_mismatch_or_missing_membership_does_not_match(group):
    c = Connector()
    initial = c.execute
    def execute(request):
        if request.context.capability == "it_glue.group.membership.get":
            return SimpleNamespace(data={"data": group})
        return initial(request)
    c.execute = execute
    request = SimpleNamespace(correlation_id="c", principal_id="p", organization_id="o",
                              client_id=None, policy_ids=(), requester_kind="human")
    assert not ItGlueRequesterAuthorization(c).requester_in_group(
        request=request, email="person@example.com", group_id=8)


def test_non_admin_can_match_group_but_matching_does_not_create_document_grant():
    c = Connector()
    c.details["data"]["attributes"]["role-name"] = "Read-only"
    initial = c.execute
    def execute(request):
        if request.context.capability == "it_glue.group.membership.get":
            return SimpleNamespace(data={"data": {"id": "8", "type": "groups",
                "attributes": {"my-glue": False}, "relationships": {"users": {"data": [
                    {"id": "7", "type": "users"}]}}}})
        return initial(request)
    c.execute = execute
    request = SimpleNamespace(correlation_id="c", principal_id="p", organization_id="o",
                              client_id=None, policy_ids=(), requester_kind="human")
    assert ItGlueRequesterAuthorization(c).requester_in_group(
        request=request, email="person@example.com", group_id=8)
    c.calls.clear()
    assert not ItGlueRequesterAuthorization(c).permits_admin_document(
        request=request, email="person@example.com", attributes={"my-glue": False})


def test_inactive_requester_never_queries_group():
    c = Connector()
    c.details["data"]["attributes"]["active"] = False
    request = SimpleNamespace(correlation_id="c", principal_id="p", organization_id="o",
                              client_id=None, policy_ids=(), requester_kind="human")
    assert not ItGlueRequesterAuthorization(c).requester_in_group(
        request=request, email="person@example.com", group_id=8)
    assert [x.context.capability for x in c.calls] == [
        "it_glue.user.search", "it_glue.user.document_authorization.get"]
