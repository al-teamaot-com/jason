from dataclasses import replace
from types import SimpleNamespace

import pytest

from orchestrator.information_authorization import InformationAction
from orchestrator.microsoft_graph_information_authorizer import MicrosoftMailboxPurposeInformationAuthorizer
from orchestrator.tests.test_microsoft_graph_information_authorizer import request as base_request, resolution as base_resolution
from orchestrator.service import InvocationResult


CAPABILITY = "identity.mailbox.purpose.read"
PROVIDER = "microsoft_graph_group_read"


class Binding:
    status = "active"
    jason_identity_id = "person-al"
    client_id = None


class Bindings:
    def __init__(self, binding=None):
        self.binding = binding if binding is not None else Binding()

    def find_active_by_jason_identity(self, *, jason_identity_id):
        return self.binding


class Authority:
    def __init__(self, results=None):
        self.results = list(results or [None, None])

    def validate(self, request):
        return self.results.pop(0)


class Delegate:
    def __init__(self):
        self.calls = 0

    def invoke(self, *, request, resolution):
        self.calls += 1
        return InvocationResult(output={"provider": PROVIDER, "data": {"user_purpose": "shared"}})


def request():
    return replace(base_request(CAPABILITY), client_id="client-1")


def resolution():
    return replace(base_resolution(CAPABILITY), selected_provider_id=PROVIDER,
                   eligible_provider_ids=(PROVIDER,))


def test_validated_scoped_request_can_release_result():
    delegate, authority = Delegate(), Authority()
    result = MicrosoftMailboxPurposeInformationAuthorizer(delegate, Bindings(), authority).invoke(
        request=request(), resolution=resolution()
    )
    assert delegate.calls == 1
    assert result.information_authorization.source_scope == "client-1"
    assert result.information_authorization.source_provider == PROVIDER
    assert result.information_authorization.require_allowed(InformationAction.RELEASE).allowed


@pytest.mark.parametrize("changed", [
    {"client_id": None}, {"authority_allowed": False}, {"authority_context_id": None},
    {"permission_mode": "execute"}, {"requester_kind": "service"}, {"organization_id": "other"},
])
def test_unproven_request_is_denied_before_provider_io(changed):
    delegate = Delegate()
    with pytest.raises(PermissionError):
        MicrosoftMailboxPurposeInformationAuthorizer(delegate, Bindings(), Authority()).invoke(
            request=replace(request(), **changed), resolution=resolution()
        )
    assert delegate.calls == 0


def test_denied_context_or_other_client_binding_stops_before_provider_io():
    for bindings, authority in (
        (Bindings(), Authority(["SCOPE_MISMATCH"])),
        (Bindings(SimpleNamespace(status="active", jason_identity_id="person-al", client_id="other")),
         Authority()),
    ):
        delegate = Delegate()
        with pytest.raises(PermissionError):
            MicrosoftMailboxPurposeInformationAuthorizer(delegate, bindings, authority).invoke(
                request=request(), resolution=resolution()
            )
        assert delegate.calls == 0


def test_revoked_context_does_not_release_fetched_data():
    delegate = Delegate()
    with pytest.raises(PermissionError, match="REVOKED"):
        MicrosoftMailboxPurposeInformationAuthorizer(delegate, Bindings(), Authority([None, "REVOKED"])).invoke(
            request=request(), resolution=resolution()
        )
    assert delegate.calls == 1