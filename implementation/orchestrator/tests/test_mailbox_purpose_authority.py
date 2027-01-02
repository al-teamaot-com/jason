from dataclasses import replace
from types import SimpleNamespace

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext
from orchestrator.authority import JKD001MailboxPurposeEntitlement


class Validator:
    def __init__(self, valid=True):
        self.valid = valid
        self.calls = []

    def validate(self, request):
        self.calls.append(request)
        return SimpleNamespace(valid=self.valid)


def context():
    return ConnectorContext(
        correlation_id="corr-1", principal_id="person-1", organization_id="aot",
        client_id="client-1", capability="microsoft_graph.mailbox.purpose.get",
        mode="observe", requester_kind="human", authority_context_id="context-1",
    )


def test_validates_existing_exact_client_capability_context():
    validator = Validator()
    JKD001MailboxPurposeEntitlement(validator).require_entitled(context=context(), client_id="client-1")
    req = validator.calls[0]
    assert (req.context_id, req.principal_id, req.client_id, req.capability) == (
        "context-1", "person-1", "client-1", "identity.mailbox.purpose.read")
    assert req.requested_mode.value == "observe"


@pytest.mark.parametrize("changes", [
    {"authority_context_id": None}, {"client_id": "other"}, {"requester_kind": "service"},
    {"mode": "execute"}, {"capability": "microsoft_graph.user.get"},
])
def test_rejects_wrong_scope_before_context_lookup(changes):
    validator = Validator()
    with pytest.raises(ConnectorAuthorizationError):
        JKD001MailboxPurposeEntitlement(validator).require_entitled(
            context=replace(context(), **changes), client_id="client-1")
    assert validator.calls == []


def test_rejects_revoked_or_mismatched_context():
    validator = Validator(valid=False)
    with pytest.raises(ConnectorAuthorizationError):
        JKD001MailboxPurposeEntitlement(validator).require_entitled(context=context(), client_id="client-1")
    assert len(validator.calls) == 1