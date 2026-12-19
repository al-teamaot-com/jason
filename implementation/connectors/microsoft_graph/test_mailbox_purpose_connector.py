from dataclasses import dataclass, replace
from datetime import datetime, timezone

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext, ConnectorRequest
from connectors.microsoft_graph.mailbox_purpose_connector import MicrosoftGraphMailboxPurposeConnector
from kernel.client_boundaries import BoundaryStatus
from connectors.microsoft_graph.tenant_tokens import GovernedTenantApplicationTokenProvider


TENANT = "11111111-1111-4111-8111-111111111111"
APP = "22222222-2222-4222-8222-222222222222"
USER = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Boundary:
    id: str = "boundary"
    client_id: str = "test-client"
    provider: str = "microsoft_graph_group_read"
    external_tenant_id: str = TENANT
    application_id: str = APP
    status: BoundaryStatus = BoundaryStatus.VALIDATED
    profile: str = "group-read"
    consented_at: object = NOW
    validated_at: object = NOW


class Boundaries:
    def __init__(self, boundary=Boundary(), mirror=True):
        self.boundary, self.mirror = boundary, mirror

    def find_active_for_client(self, **kwargs):
        return self.boundary

    def find_active_for_external_tenant(self, **kwargs):
        return self.boundary if self.mirror else None


class Directory:
    def __init__(self, boundaries):
        self.calls = []
        self.tokens = GovernedTenantApplicationTokenProvider(
            boundaries=boundaries, tokens=object(),
            provider_name="microsoft_graph_group_read", profile_name="group-read")

    def read_mailbox_purpose(self, **kwargs):
        self.calls.append(kwargs)
        return "shared"


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, context, details):
        self.events.append(event)


class Entitlement:
    def require_entitled(self, *, context, client_id):
        if context.principal_id != "person" or client_id != "test-client":
            raise ConnectorAuthorizationError("CLIENT_ENTITLEMENT_DENIED")


def setup(boundary=Boundary(), mirror=True):
    boundaries = Boundaries(boundary, mirror)
    directory, audit = Directory(boundaries), Audit()
    return MicrosoftGraphMailboxPurposeConnector(directory, boundaries, audit, Entitlement()), directory, audit


def request(client_id="test-client", args=None, mode="observe"):
    return ConnectorRequest(
        context=ConnectorContext(correlation_id="test", principal_id="person", organization_id="aot",
                                 client_id=client_id, capability="microsoft_graph.mailbox.purpose.get", mode=mode),
        arguments={"resource_id": USER} if args is None else args,
    )


def test_uses_only_validated_client_tenant_and_returns_purpose():
    connector, directory, audit = setup()
    result = connector.execute(request())
    assert result.data == {"resource_id": USER, "user_purpose": "shared"}
    assert directory.calls == [{"microsoft_tenant_id": TENANT, "microsoft_object_id": USER}]
    assert audit.events == ["connector.requested", "connector.completed"]


@pytest.mark.parametrize("boundary", [
    None, replace(Boundary(), client_id="other"), replace(Boundary(), profile="group-write"),
    replace(Boundary(), status=BoundaryStatus.PENDING),
    replace(Boundary(), consented_at=None), replace(Boundary(), validated_at=None),
    replace(Boundary(), external_tenant_id="invalid"), replace(Boundary(), application_id="invalid"),
])
def test_rejects_unvalidated_or_wrong_customer_before_read(boundary):
    connector, directory, _ = setup(boundary)
    with pytest.raises(ConnectorAuthorizationError):
        connector.execute(request())
    assert directory.calls == []


@pytest.mark.parametrize("req", [
    request(client_id=None), request(client_id=" test-client"),
    request(args={"resource_id": USER, "tenant_id": TENANT}),
    request(args={"resource_id": "../mail"}), request(mode="execute"),
])
def test_rejects_invalid_scope_before_read(req):
    connector, directory, _ = setup()
    with pytest.raises(ConnectorAuthorizationError):
        connector.execute(req)
    assert directory.calls == []


def test_rejects_tenant_alias_conflicts_before_read():
    connector, directory, _ = setup(mirror=False)
    with pytest.raises(ConnectorAuthorizationError):
        connector.execute(request())
    assert directory.calls == []


def test_rejects_directory_token_provider_with_wrong_profile():
    connector, directory, _ = setup()
    object.__setattr__(directory.tokens, "profile_name", "directory-read")
    with pytest.raises(ConnectorAuthorizationError, match="TOKEN_PROVIDER_MISMATCH"):
        connector.execute(request())
    assert directory.calls == []


def test_rejects_principal_not_authorized_for_client_before_read():
    connector, directory, _ = setup()
    req = request()
    req = ConnectorRequest(context=replace(req.context, principal_id="other"), arguments=req.arguments)
    with pytest.raises(ConnectorAuthorizationError, match="CLIENT_ENTITLEMENT_DENIED"):
        connector.execute(req)
    assert directory.calls == []