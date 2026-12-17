from dataclasses import dataclass

import pytest

from connectors.core.contracts import ConnectorContext, ConnectorRequest
from connectors.microsoft_graph.mailbox_connector import MicrosoftGraphMailboxConnector
from connectors.microsoft_graph.mailbox_reader import MicrosoftGraphMailboxReader


class Tokens:
    def access_token_for_tenant(self, *, microsoft_tenant_id: str) -> str:
        assert microsoft_tenant_id == "tenant-1"
        return "token"


class Transport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class Audit:
    def record(self, *args, **kwargs):
        pass


@dataclass
class Binding:
    microsoft_tenant_id: str = "tenant-1"
    status: str = "active"


class Bindings:
    def find_active_by_jason_identity(self, *, jason_identity_id: str):
        assert jason_identity_id == "person-al"
        return Binding()


def context(capability: str) -> ConnectorContext:
    return ConnectorContext(
        correlation_id="corr-1",
        principal_id="person-al",
        organization_id="aot",
        client_id=None,
        capability=capability,
        mode="observe",
    )


def test_search_messages_is_bounded_and_projects_safe_metadata():
    transport = Transport({
        "value": [{
            "id": "msg-1",
            "subject": "PO 123 shipped",
            "from": {"emailAddress": {"address": "vendor@example.com"}},
            "receivedDateTime": "2026-09-20T12:00:00Z",
            "sentDateTime": "2026-09-20T11:59:00Z",
            "hasAttachments": True,
            "internetMessageId": "<x@example.com>",
            "conversationId": "conv-1",
            "parentFolderId": "folder-1",
        }]
    })
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.search_messages(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        maximum_records=10,
        sender="vendor@example.com",
        received_after="2026-09-19T00:00:00Z",
    )
    assert result["count"] == 1
    assert result["items"][0]["subject"] == "PO 123 shipped"
    assert result["items"][0]["folder_id"] == "folder-1"
    assert "parentFolderId" in transport.calls[0]["params"]["$select"]
    call = transport.calls[0]
    assert call["method"] == "GET"
    assert "/users/buyer%40teamaot.com/messages" in call["url"]
    assert call["params"]["$top"] == 10
    assert "from/emailAddress/address eq" in call["params"]["$filter"]


def test_read_message_requires_exact_durable_message():
    transport = Transport({
        "id": "msg-1",
        "subject": "ETA update",
        "from": {"emailAddress": {"address": "vendor@example.com"}},
        "body": {"contentType": "text", "content": "ETA is Sep 30"},
        "bodyPreview": "ETA is Sep 30",
    })
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.read_message(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        message_id="msg-1",
    )
    assert result["item"]["id"] == "msg-1"
    assert result["item"]["body"] == "ETA is Sep 30"


def test_exact_message_read_preserves_recipient_addresses():
    transport = Transport({
        "id": "msg-1",
        "from": {"emailAddress": {"address": "vendor@example.com"}},
        "toRecipients": [{"emailAddress": {"name": "Buyer", "address": "buyer@teamaot.com"}}],
        "ccRecipients": [{"emailAddress": {"address": "accounting@teamaot.com"}}],
    })
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    item = reader.read_message(microsoft_tenant_id="tenant-1", mailbox="buyer@teamaot.com",
                               message_id="msg-1")["item"]
    assert item["to_recipients"] == ["buyer@teamaot.com"]
    assert item["cc_recipients"] == ["accounting@teamaot.com"]
    assert "toRecipients" in transport.calls[0]["params"]["$select"]


def test_attachment_search_exposes_metadata_not_content():
    transport = Transport({
        "value": [{
            "id": "att-1",
            "name": "packing-slip.pdf",
            "contentType": "application/pdf",
            "size": 1200,
            "isInline": False,
        }]
    })
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.attachment_metadata(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        message_id="msg-1",
    )
    assert result["content_exposed"] is False
    assert result["items"][0]["name"] == "packing-slip.pdf"


def test_connector_fails_closed_for_unapproved_mailbox():
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=Transport({"value": []}))
    connector = MicrosoftGraphMailboxConnector(
        reader=reader,
        bindings=Bindings(),
        approved_mailboxes=frozenset({"buyer@teamaot.com"}),
        audit=Audit(),
    )
    with pytest.raises(Exception, match="not approved"):
        connector.execute(ConnectorRequest(
            context=context("microsoft_graph.mail.message.search"),
            arguments={"mailbox": "other@teamaot.com"},
        ))


def test_connector_allows_exact_approved_mailbox():
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=Transport({"value": []}))
    connector = MicrosoftGraphMailboxConnector(
        reader=reader,
        bindings=Bindings(),
        approved_mailboxes=frozenset({"buyer@teamaot.com"}),
        audit=Audit(),
    )
    result = connector.execute(ConnectorRequest(
        context=context("microsoft_graph.mail.message.search"),
        arguments={"mailbox": "buyer@teamaot.com", "page_size": 5},
    ))
    assert result.data["mailbox"] == "buyer@teamaot.com"
    assert result.data["count"] == 0


def test_exact_message_folder_resolution_uses_existing_mailbox_scope():
    class FolderTransport:
        def __init__(self):
            self.calls = []

        def request(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs["url"].endswith("/messages/msg-1"):
                return {"id": "msg-1", "subject": "Bank statement",
                        "parentFolderId": "folder-1"}
            if kwargs["url"].endswith("/mailFolders/folder-1"):
                return {"id": "folder-1", "displayName": "Other"}
            raise AssertionError("unexpected Graph path")

    transport = FolderTransport()
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.read_message(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        message_id="msg-1",
    )
    assert result["item"]["folder_id"] == "folder-1"
    assert result["item"]["folder_name"] == "Other"
    assert len(transport.calls) == 2
    assert all(call["method"] == "GET" for call in transport.calls)


def test_folder_resolution_rejects_mismatched_graph_folder_identity():
    class WrongFolderTransport:
        def request(self, **kwargs):
            if "/messages/" in kwargs["url"]:
                return {"id": "msg-1", "parentFolderId": "folder-1"}
            return {"id": "unexpected-folder", "displayName": "Bank Statements"}

    from connectors.core.contracts import ConnectorTransportError
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=WrongFolderTransport())
    with pytest.raises(ConnectorTransportError, match="does not match"):
        reader.read_message(
            microsoft_tenant_id="tenant-1",
            mailbox="buyer@teamaot.com",
            message_id="msg-1",
        )



def test_search_text_uses_provider_full_text_without_silent_filter_loss():
    transport = Transport({"value": [
        {"id": "msg-1", "subject": "Invoice for consulting"}
    ]})
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.search_messages(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        search_text="1,012.19",
        sender="vendor@example.com",
        received_after="2026-01-01T00:00:00Z",
        received_before="2026-12-08T00:00:00Z",
    )
    params = transport.calls[0]["params"]
    assert params["$search"] == (
        "1,012.19 from:vendor@example.com "
        "received>=2026-01-01 received<=2026-12-08"
    )
    assert "$filter" not in params and "$orderby" not in params
    assert result["items"][0]["id"] == "msg-1"
    assert result["coverage_complete"] is True
    assert result["next_page_cursor"] is None


def test_search_pagination_follows_provider_cursor_without_restarting_at_page_one():
    link = (
        "https://graph.microsoft.com/v1.0/users/buyer%40teamaot.com/messages"
        "?%24top=1&%24search=invoice&%24skip=1"
    )

    class PagedTransport:
        def __init__(self):
            self.calls = []

        def request(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return {"value": [{"id": "first"}], "@odata.nextLink": link}
            return {"value": [{"id": "second"}]}

    transport = PagedTransport()
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    first = reader.search_messages(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        maximum_records=1,
        search_text="invoice",
    )
    assert first["next_page_cursor"] == link
    assert first["coverage_complete"] is False
    second = reader.search_messages(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        maximum_records=1,
        search_text="invoice",
        page_cursor=first["next_page_cursor"],
    )
    assert [a["id"] for a in second["items"]] == ["second"]
    assert transport.calls[1]["params"]["$skip"] == "1"
    assert second["coverage_complete"] is False  # exact page size: conservative


def test_search_cursor_cannot_switch_mailboxes_or_change_query():
    transport = Transport({"value": []})
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    for url in (
        "https://graph.microsoft.com/v1.0/users/other%40teamaot.com/messages"
        "?%24top=1&%24search=invoice&%24skip=1",
        "https://evil.example/v1.0/users/buyer%40teamaot.com/messages"
        "?%24top=1&%24search=invoice&%24skip=1",
        "https://graph.microsoft.com/v1.0/users/buyer%40teamaot.com/messages"
        "?%24top=1&%24search=other&%24skip=1",
    ):
        with pytest.raises(ValueError, match="continuation"):
            reader.search_messages(
                microsoft_tenant_id="tenant-1",
                mailbox="buyer@teamaot.com",
                maximum_records=1,
                search_text="invoice",
                page_cursor=url,
            )
    assert transport.calls == []


def test_connector_search_text_still_requires_exact_mailbox_allowlist():
    transport = Transport({"value": [{"id": "found"}]})
    connector = MicrosoftGraphMailboxConnector(
        reader=MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport),
        bindings=Bindings(),
        approved_mailboxes=frozenset({"buyer@teamaot.com"}),
        audit=Audit(),
    )
    result = connector.execute(ConnectorRequest(
        context=context("microsoft_graph.mail.message.search"),
        arguments={"mailbox": "buyer@teamaot.com", "search_text": "invoice"},
    ))
    assert result.data["items"][0]["id"] == "found"
    assert transport.calls[0]["params"]["$search"] == "invoice"
    with pytest.raises(Exception, match="not approved"):
        connector.execute(ConnectorRequest(
            context=context("microsoft_graph.mail.message.search"),
            arguments={"mailbox": "other@teamaot.com", "search_text": "invoice"},
        ))


def test_sparse_provider_cursor_keeps_full_text_filter_on_every_page():
    transport = Transport({"value": []})
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    cursor = (
        "https://graph.microsoft.com/v1.0/users/buyer%40teamaot.com/messages"
        "?%24skip=10"
    )
    reader.search_messages(
        microsoft_tenant_id="tenant-1",
        mailbox="buyer@teamaot.com",
        search_text="vendor renewal",
        page_cursor=cursor,
    )
    assert transport.calls[0]["params"]["$search"] == "vendor renewal"
    assert transport.calls[0]["params"]["$skip"] == "10"


def test_orchestrator_preserves_full_text_and_page_cursor_arguments():
    from orchestrator.provider_read_argument_adapter import (
        adapt_microsoft_graph_arguments,
    )
    from orchestrator.provider_read_capability_catalog import (
        COMMUNICATION_MAIL_MESSAGE_SEARCH,
    )

    supplied = {
        "mailbox": "Buyer@TeamAOT.com",
        "search_text": "quoted proposal",
        "page_cursor": "opaque-cursor",
        "page_size": 20,
        "received_after": "2025-01-01T00:00:00Z",
    }
    adapted = adapt_microsoft_graph_arguments(
        COMMUNICATION_MAIL_MESSAGE_SEARCH, supplied
    )
    assert adapted["mailbox"] == "buyer@teamaot.com"
    assert adapted["search_text"] == supplied["search_text"]
    assert adapted["page_cursor"] == supplied["page_cursor"]
    assert adapted["page_size"] == 20
    assert adapted["received_after"] == supplied["received_after"]


def test_manifest_declares_all_full_text_search_selectors():
    from connectors.microsoft_graph.capability_manifest import (
        build_microsoft_graph_manifest,
    )
    manifest = build_microsoft_graph_manifest()
    mail = next(
        r for r in manifest.resources
        if r.resource_type == "communication_mail_message"
    )
    selectors = {selector.name for selector in mail.selectors}
    search = next(
        operation for operation in mail.operations
        if operation.operation_id == "communication.mail.message.search"
    )
    assert set(search.selector_names) <= selectors
    assert {"search_text", "page_cursor"} <= selectors


def test_attachment_sha256_reads_bounded_embedded_file_only():
    import base64
    import hashlib

    payload = b"an original business test invoice"
    transport = Transport({
        "@odata.type": "#microsoft.graph.fileAttachment",
        "id": "attachment-1", "name": "test.pdf", "size": len(payload),
        "isInline": False,
        "contentBytes": base64.b64encode(payload).decode("ascii"),
    })
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport)
    result = reader.attachment_hash(
        microsoft_tenant_id="tenant-1", mailbox="buyer@teamaot.com",
        message_id="msg-1", attachment_id="attachment-1",
    )
    assert result["sha256"] == hashlib.sha256(payload).hexdigest()
    assert result["content_exposed"] is False
    assert "contentBytes" not in str(result) and "an original" not in str(result)
    assert transport.calls[0]["url"].endswith("/messages/msg-1/attachments/attachment-1")
    assert len(transport.calls) == 2
    assert "contentBytes" not in transport.calls[0]["params"]["$select"]
    assert transport.calls[1]["params"] == {}


def test_attachment_hash_uses_documented_exact_item_get_without_selecting_derived_content():
    import base64
    import hashlib

    payload = b"synthetic attachment"
    class GraphTransport(Transport):
        def request(self, **kwargs):
            params = kwargs.get("params") or {}
            if "contentBytes" in params.get("$select", ""):
                raise AssertionError("Graph base attachment cannot select a derived property")
            return super().request(**kwargs)
    transport = GraphTransport({"@odata.type": "#microsoft.graph.fileAttachment",
        "id": "attachment-1", "name": "synthetic.pdf", "size": len(payload), "isInline": False,
        "contentBytes": base64.b64encode(payload).decode("ascii")})
    result = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport).attachment_hash(
        microsoft_tenant_id="tenant-1", mailbox="buyer@example.invalid",
        message_id="msg-1", attachment_id="attachment-1")
    assert result["sha256"] == hashlib.sha256(payload).hexdigest()
    assert result["content_exposed"] is False
    # Both reads must refer to the same exact attachment, not a list or another file.
    assert len(transport.calls) == 2
    assert transport.calls[0]["url"] == transport.calls[1]["url"]
    assert transport.calls[1]["params"] == {}


@pytest.mark.parametrize("response", [
    {"@odata.type": "#microsoft.graph.referenceAttachment", "id": "att", "size": 2, "isInline": False, "contentBytes": "YWI="},
    {"@odata.type": "#microsoft.graph.fileAttachment", "id": "other", "size": 2, "isInline": False, "contentBytes": "YWI="},
    {"@odata.type": "#microsoft.graph.fileAttachment", "id": "att", "size": 100, "isInline": False, "contentBytes": "YWI="},
    {"@odata.type": "#microsoft.graph.fileAttachment", "id": "att", "size": 2, "isInline": True, "contentBytes": "YWI="},
    {"@odata.type": "#microsoft.graph.fileAttachment", "id": "att", "size": 2, "isInline": False, "contentBytes": "NOT_BASE64!!"},
])
def test_attachment_hash_fails_closed_on_untrusted_provider_content(response):
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=Transport(response))
    with pytest.raises(Exception):
        reader.attachment_hash(
            microsoft_tenant_id="tenant-1", mailbox="buyer@teamaot.com",
            message_id="msg-1", attachment_id="att", max_bytes=20
        )


def test_attachment_hash_connector_keeps_original_approved_mailbox_boundary():
    import base64
    t = Transport({"@odata.type": "#microsoft.graph.fileAttachment",
                   "id": "att-1", "name": "test.pdf", "isInline": False,
                   "size": 2, "contentBytes": base64.b64encode(b"AB").decode()})
    c = MicrosoftGraphMailboxConnector(
        reader=MicrosoftGraphMailboxReader(tokens=Tokens(), transport=t),
        bindings=Bindings(), approved_mailboxes=frozenset({"buyer@teamaot.com"}), audit=Audit()
    )
    with pytest.raises(Exception, match="not approved"):
        c.execute(ConnectorRequest(
            context=context("microsoft_graph.mail.attachment.hash.read"),
            arguments={"mailbox": "other@teamaot.com", "message_id": "msg-1", "attachment_id": "att-1"},
        ))
    assert t.calls == []
    response = c.execute(ConnectorRequest(
        context=context("microsoft_graph.mail.attachment.hash.read"),
        arguments={"mailbox": "buyer@teamaot.com", "message_id": "msg-1", "attachment_id": "att-1"},
    ))
    assert response.data["sha256"]
    assert response.data["content_exposed"] is False


def test_service_mail_read_never_fetches_nonapproved_mailbox_or_missing_scope():
    from dataclasses import replace
    from types import SimpleNamespace

    class ServiceBindings:
        def find_active_by_jason_identity(self, *, jason_identity_id):
            assert jason_identity_id == "jason-financial-mail-intake"
            return SimpleNamespace(
                microsoft_tenant_id="tenant-1", microsoft_object_id="service-principal-1",
                client_id="client-aot-internal", status="active",
            )

    scope = {"jason-financial-mail-intake": {
        "enabled": True, "microsoft_tenant_id": "tenant-1",
        "microsoft_object_id": "service-principal-1",
        "client_id": "client-aot-internal", "mailbox": "buyer@teamaot.com",
    }}
    t = Transport({"value": []})
    reader = MicrosoftGraphMailboxReader(tokens=Tokens(), transport=t)
    def connector(allowed):
        return MicrosoftGraphMailboxConnector(
            reader=reader, bindings=ServiceBindings(), audit=Audit(),
            approved_mailboxes=frozenset({"buyer@teamaot.com", "other@teamaot.com"}),
            service_scopes=lambda: allowed,
        )
    def req(mailbox):
        ctx = replace(context("microsoft_graph.mail.message.search"),
                      principal_id="jason-financial-mail-intake",
                      client_id="client-aot-internal", requester_kind="service")
        return ConnectorRequest(context=ctx, arguments={"mailbox": mailbox})
    for scopes, mailbox in ((scope,"other@teamaot.com"), ({}, "buyer@teamaot.com"),
                            ({"jason-financial-mail-intake":{**scope["jason-financial-mail-intake"],"enabled":False}},
                             "buyer@teamaot.com")):
        with pytest.raises(Exception):
            connector(scopes).execute(req(mailbox))
    assert t.calls == []
    allowed = connector(scope).execute(req("buyer@teamaot.com"))
    assert allowed.data["mailbox"] == "buyer@teamaot.com"
    assert len(t.calls) == 1


def test_service_mail_bind_identity_and_client_must_match_before_graph_call():
    from dataclasses import replace
    from types import SimpleNamespace
    class ServiceBindings:
        def find_active_by_jason_identity(self, *, jason_identity_id):
            return SimpleNamespace(microsoft_tenant_id="tenant-1",
                                   microsoft_object_id="other-principal",
                                   client_id="client-aot-internal", status="active")
    transport = Transport({"value":[]})
    connector = MicrosoftGraphMailboxConnector(
        reader=MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport),
        bindings=ServiceBindings(), audit=Audit(),
        approved_mailboxes=frozenset({"buyer@teamaot.com"}),
        service_scopes=lambda: {"jason-financial-mail-intake":{
            "enabled":True, "microsoft_tenant_id":"tenant-1",
            "microsoft_object_id":"service-principal-1",
            "client_id":"client-aot-internal", "mailbox":"buyer@teamaot.com",
        }},
    )
    ctx = replace(context("microsoft_graph.mail.message.search"),
                  principal_id="jason-financial-mail-intake",
                  client_id="client-aot-internal", requester_kind="service")
    with pytest.raises(Exception, match="binding or scope"):
        connector.execute(ConnectorRequest(context=ctx,arguments={"mailbox":"buyer@teamaot.com"}))
    assert transport.calls == []


@pytest.mark.parametrize("claimed_kind", ["human", "agent", "unknown"])
def test_service_principal_cannot_claim_other_requester_kind_to_fetch_mail(claimed_kind):
    """A configured service identity must not fetch before a kind mismatch is denied."""
    from dataclasses import replace
    from types import SimpleNamespace

    class ServiceBindings:
        def find_active_by_jason_identity(self, *, jason_identity_id):
            assert jason_identity_id == "jason-financial-mail-intake"
            return SimpleNamespace(
                status="active", microsoft_tenant_id="tenant-1",
                microsoft_object_id="service-principal-1",
                client_id="client-aot-internal",
            )
    transport = Transport({"value": []})
    connector = MicrosoftGraphMailboxConnector(
        reader=MicrosoftGraphMailboxReader(tokens=Tokens(), transport=transport),
        bindings=ServiceBindings(), audit=Audit(),
        approved_mailboxes=frozenset({"buyer@teamaot.com"}),
        service_scopes=lambda: {"jason-financial-mail-intake": {
            "enabled": True, "microsoft_tenant_id": "tenant-1",
            "microsoft_object_id": "service-principal-1",
            "client_id": "client-aot-internal", "mailbox": "buyer@teamaot.com",
        }},
    )
    ctx = replace(context("microsoft_graph.mail.message.search"),
                  principal_id="jason-financial-mail-intake",
                  requester_kind=claimed_kind, client_id="client-aot-internal")
    with pytest.raises(Exception, match="service requester kind"):
        connector.execute(ConnectorRequest(context=ctx,arguments={"mailbox":"buyer@teamaot.com"}))
    assert transport.calls == []
