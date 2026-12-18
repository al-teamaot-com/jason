from dataclasses import dataclass

import pytest

from connectors.microsoft_graph.user_directory import MicrosoftGraphUserDirectoryReader


@dataclass
class Tokens:
    token: str = "token-value"
    tenant_seen: str | None = None

    def access_token_for_tenant(self, *, microsoft_tenant_id: str) -> str:
        self.tenant_seen = microsoft_tenant_id
        return self.token


@dataclass
class Transport:
    response: dict
    call: dict | None = None

    def request(self, **kwargs):
        self.call = kwargs
        return dict(self.response)


def reader(response):
    tokens = Tokens()
    transport = Transport(response)
    return MicrosoftGraphUserDirectoryReader(tokens=tokens, transport=transport), tokens, transport


def test_resolves_mail_for_exact_authenticated_object():
    directory, tokens, transport = reader({
        "id": "object-1",
        "mail": "al@example.test",
        "userPrincipalName": "al@example.test",
        "accountEnabled": True,
    })

    email = directory.resolve_email(
        microsoft_tenant_id="tenant-1",
        microsoft_object_id="object-1",
    )

    assert email == "al@example.test"
    assert tokens.tenant_seen == "tenant-1"
    assert transport.call["method"] == "GET"
    assert transport.call["url"] == "https://graph.microsoft.com/v1.0/users/object-1"
    assert transport.call["params"] == {"$select": "id,displayName,mail,userPrincipalName,accountEnabled"}
    assert transport.call["headers"]["Authorization"] == "Bearer token-value"


def test_falls_back_to_upn_when_mail_is_empty():
    directory, _, _ = reader({
        "id": "object-1",
        "mail": None,
        "userPrincipalName": "user@example.test",
        "accountEnabled": True,
    })
    assert directory.resolve_email(
        microsoft_tenant_id="tenant-1",
        microsoft_object_id="object-1",
    ) == "user@example.test"


def test_identity_mismatch_fails_closed():
    directory, _, _ = reader({
        "id": "different-object",
        "mail": "other@example.test",
        "accountEnabled": True,
    })
    with pytest.raises(PermissionError):
        directory.resolve_email(
            microsoft_tenant_id="tenant-1",
            microsoft_object_id="object-1",
        )


def test_disabled_account_fails_closed():
    directory, _, _ = reader({
        "id": "object-1",
        "mail": "user@example.test",
        "accountEnabled": False,
    })
    with pytest.raises(PermissionError):
        directory.resolve_email(
            microsoft_tenant_id="tenant-1",
            microsoft_object_id="object-1",
        )


def test_missing_address_returns_none():
    directory, _, _ = reader({
        "id": "object-1",
        "mail": None,
        "userPrincipalName": None,
        "accountEnabled": True,
    })
    assert directory.resolve_email(
        microsoft_tenant_id="tenant-1",
        microsoft_object_id="object-1",
    ) is None


@pytest.mark.parametrize("purpose", ["user", "linked", "shared", "room", "equipment", "others", "unknownFutureValue"])
def test_reads_only_mailbox_purpose_for_resolved_object(purpose):
    directory, tokens, transport = reader({"value": purpose})
    object_id = "33333333-3333-4333-8333-333333333333"
    assert directory.read_mailbox_purpose(microsoft_tenant_id="tenant-1", microsoft_object_id=object_id) == purpose
    assert tokens.tenant_seen == "tenant-1"
    assert transport.call["method"] == "GET"
    assert transport.call["url"] == f"https://graph.microsoft.com/v1.0/users/{object_id}/mailboxSettings/userPurpose"
    assert transport.call["params"] == {}


@pytest.mark.parametrize("bad_id", ["", "user@example.com", "../other", "123?x=1"])
def test_mailbox_purpose_rejects_non_object_identifiers_before_token_request(bad_id):
    directory, tokens, transport = reader({"value": "shared"})
    with pytest.raises(ValueError):
        directory.read_mailbox_purpose(microsoft_tenant_id="tenant-1", microsoft_object_id=bad_id)
    assert tokens.tenant_seen is None
    assert transport.call is None


@pytest.mark.parametrize("response", [{}, {"value": "newUnrecognizedValue"}, {"value": None}])
def test_mailbox_purpose_unexpected_response_fails_closed(response):
    from connectors.core.contracts import ConnectorTransportError
    directory, _, _ = reader(response)
    with pytest.raises(ConnectorTransportError):
        directory.read_mailbox_purpose(microsoft_tenant_id="tenant-1", microsoft_object_id="33333333-3333-4333-8333-333333333333")