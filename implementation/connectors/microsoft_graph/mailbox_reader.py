from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import hashlib
import re
from time import sleep
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from connectors.core.contracts import ConnectorTransportError, HttpTransport


def _exchange_sender_verified(message: Mapping[str, Any], address: str, *,
                              microsoft_arc: Mapping[str, Any] | None = None) -> bool:
    """Accept direct EOP delivery or a policy-bound Microsoft ARC override.

    Called on a direct Graph result, never a caller-supplied verdict. Deployment
    requires a tenant-verified Exchange header firewall and some routing chains
    will be deferred. Never release raw transport headers to the caller.
    """
    headers = message.get("internetMessageHeaders")
    if (message.get("isDraft") is not False or not isinstance(headers, list)
            or not 1 <= len(headers) <= 512 or not isinstance(address, str)
            or not re.fullmatch(r"[^\s@]+@[A-Za-z0-9.-]+", address)):
        return False
    sender = message.get("sender")
    sender = sender.get("emailAddress") if isinstance(sender, Mapping) else None
    if (not isinstance(sender, Mapping)
            or str(sender.get("address", "")).casefold() != address.casefold()):
        return False
    domain = address.casefold().split("@")[1]
    fields = {}
    ingress = []
    size = 0
    for index, row in enumerate(headers):
        if not isinstance(row, Mapping):
            return False
        name, value = row.get("name"), row.get("value")
        if (not isinstance(name, str) or not isinstance(value, str)
                or not re.fullmatch(r"[!-9;-~]{1,128}", name)):
            return False
        size += len(name) + len(value)
        if size > 256 * 1024 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)|\n(?![ \t])", value):
            return False
        name = name.lower()
        value = " ".join(value.lower().split())
        if name == "received":
            edge = re.search(r"\bby ([a-z0-9.-]+\.mail\.protection\.outlook\.com) ", value)
            if edge:
                ingress.append((index, edge[1]))
        if name in {"authentication-results", "x-ms-exchange-organization-authsource",
                    "x-ms-exchange-organization-authas", "x-ms-exchange-organization-messagedirectionality"}:
            if name in fields:
                return False
            fields[name] = (index, value)
    position, verdict = fields.get("authentication-results", (-1, ""))
    source = fields.get("x-ms-exchange-organization-authsource", (0, ""))[1]
    if (not ingress or not source or not 0 <= position < ingress[0][0]
            or fields.get("x-ms-exchange-organization-authas", (0, ""))[1] != "anonymous"
            or fields.get("x-ms-exchange-organization-messagedirectionality", (0, ""))[1] != "incoming"):
        return False
    if len(ingress) == 2 and microsoft_arc is not None:
        from .microsoft_arc import verified_override
        return verified_override(message, address, microsoft_arc, ingress, position, source)
    if (len(ingress) != 1 or source != ingress[0][1]
            or re.search(r"\breason\s*=\s*130\b", verdict)):
        return False
    # Do not accept pass tokens embedded in comments, quoted data, repeated
    # methods or different domains. Fail closed on a nonstandard result.
    verdict = re.sub(r"\([^()]*\)", " ", verdict)
    if any(char in verdict for char in '()"\\'):
        return False
    parts = [" ".join(x.split()) for x in verdict.split(";") if x.strip()]
    def passes(method, prop, expected):
        rows = [r for r in parts if r.startswith(method + "=")]
        return (len(rows) == 1 and rows[0].startswith(method + "=pass ")
                and re.findall(r"(?:^| )" + re.escape(prop) + r"=([^ ]+)", rows[0]) == [expected]
                and len(re.findall(r"(?:^| )" + method + "=", " ".join(parts))) == 1)
    return (passes("dkim", "header.d", domain) and passes("dmarc", "header.from", domain)
            and [r.split(" ", 1)[0] for r in parts if r.startswith("compauth=")] == ["compauth=pass"]
            and len(re.findall(r"(?:^| )compauth=", " ".join(parts))) == 1)


class TenantApplicationTokenProvider(Protocol):
    def access_token_for_tenant(self, *, microsoft_tenant_id: str) -> str: ...


def _odata_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True, slots=True)
class MicrosoftGraphMailboxReader:
    """Bounded read-only mailbox evidence reader for explicitly approved mailboxes."""

    tokens: TenantApplicationTokenProvider
    transport: HttpTransport
    base_url: str = "https://graph.microsoft.com/v1.0"
    timeout_seconds: float = 20.0
    max_attempts: int = 3
    max_retry_delay_seconds: float = 5.0
    sleeper: Callable[[float], None] = field(default=sleep, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.base_url.rstrip("/") != "https://graph.microsoft.com/v1.0":
            raise ValueError("Microsoft mailbox reader must use Graph v1.0 public cloud")

    def search_messages(
        self,
        *,
        microsoft_tenant_id: str,
        mailbox: str,
        maximum_records: int = 25,
        sender: str | None = None,
        received_after: str | None = None,
        received_before: str | None = None,
        search_text: str | None = None,
        page_cursor: str | None = None,
        exclusive_end: bool = False,
    ) -> Mapping[str, Any]:
        tenant = microsoft_tenant_id.strip()
        mailbox_address = mailbox.strip()
        if not tenant or not mailbox_address or "@" not in mailbox_address:
            raise ValueError("tenant and exact mailbox address are required")
        if isinstance(maximum_records, bool):
            raise ValueError("page_size must be between 1 and 50")
        maximum = int(maximum_records)
        if not 1 <= maximum <= 50:
            raise ValueError("page_size must be between 1 and 50")

        filters: list[str] = []
        if sender:
            sender_value = sender.strip()
            if not sender_value or "@" not in sender_value:
                raise ValueError("sender must be a valid exact email address")
            filters.append(
                "from/emailAddress/address eq " + _odata_string(sender_value)
            )
        if received_after:
            filters.append(f"receivedDateTime ge {received_after.strip()}")
        if received_before:
            op = "lt" if exclusive_end else "le"
            filters.append(f"receivedDateTime {op} {received_before.strip()}")

        params: dict[str, Any] = {
            "$top": maximum,
            "$select": (
                "id,subject,from,toRecipients,receivedDateTime,sentDateTime,"
                "hasAttachments,internetMessageId,conversationId,parentFolderId"
            ),
            "$orderby": "receivedDateTime desc",
        }
        if search_text is not None:
            term = search_text.strip()
            if not term or len(term) > 512 or any(ord(ch) < 32 for ch in term):
                raise ValueError("search_text must be 1-512 printable characters")
            terms = [term]
            if sender:
                terms.append(f"from:{sender.strip()}")
            for name, value, op in (
                ("received_after", received_after, ">="),
                ("received_before", received_before, "<="),
            ):
                if value:
                    day = value.strip()[:10]
                    try:
                        day = date.fromisoformat(day).isoformat()
                    except ValueError as error:
                        raise ValueError(
                            f"{name} must be an ISO date or timestamp"
                        ) from error
                    terms.append(f"received{op}{day}")
            params.pop("$orderby")
            params["$search"] = " ".join(terms)
        elif filters:
            params["$filter"] = " and ".join(filters)

        if page_cursor is not None:
            params = self._validate_page_cursor(
                page_cursor, mailbox_address, params
            )

        response = self._get(
            tenant_id=tenant,
            path=f"/users/{quote(mailbox_address, safe='')}/messages",
            params=params,
        )
        values = response.get("value")
        if not isinstance(values, list):
            raise ConnectorTransportError(
                "Microsoft mailbox search returned an unexpected shape"
            )
        if len(values) > maximum:
            raise ConnectorTransportError(
                "Microsoft mailbox search exceeded the requested bound"
            )

        items: list[Mapping[str, Any]] = []
        for item in values:
            if not isinstance(item, Mapping):
                raise ConnectorTransportError(
                    "Microsoft mailbox search returned an invalid record"
                )
            items.append(self._project_message(item, include_body=False))
        next_link = response.get("@odata.nextLink")
        if next_link is not None and not isinstance(next_link, str):
            raise ConnectorTransportError("Invalid Microsoft mail continuation")
        return {
            "mailbox": mailbox_address.casefold(),
            "items": items,
            "count": len(items),
            "next_page_cursor": next_link,
            "coverage_complete": next_link is None and len(items) < maximum,
        }

    @staticmethod
    def _validate_page_cursor(
        cursor: str,
        mailbox: str,
        expected: Mapping[str, Any],
        *,
        expected_path: str | None = None,
    ) -> dict[str, Any]:
        parsed = urlsplit(cursor)
        path = f"/v1.0/users/{mailbox.casefold()}/messages"
        path_matches = (unquote(parsed.path).casefold() == path if expected_path is None
                        else unquote(parsed.path) == expected_path)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "graph.microsoft.com"
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or not path_matches
            or parsed.fragment
        ):
            raise ValueError("mail continuation must stay in the same approved mailbox")
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate mail continuation query parameter")
        values = dict(pairs)
        allowed = set(expected) | {"$skip", "$skiptoken", "$skipToken"}
        if not values or set(values) - allowed:
            raise ValueError("unrecognized mail continuation query parameter")
        if not any(key in values for key in ("$skip", "$skiptoken", "$skipToken")):
            raise ValueError("mail continuation is missing its page token")
        if "$skip" in values:
            try:
                if int(values["$skip"]) <= 0:
                    raise ValueError("mail continuation must advance")
            except (TypeError, ValueError) as error:
                raise ValueError("mail continuation has an invalid offset") from error
        for key, value in expected.items():
            if key in values and str(values[key]) != str(value):
                raise ValueError("mail continuation changed the original search scope")
        for key in ("$search", "$filter"):
            if key in values and key not in expected:
                raise ValueError("mail continuation changed the original search scope")
        return {**expected, **values}

    def read_message(
        self,
        *,
        microsoft_tenant_id: str,
        mailbox: str,
        message_id: str,
        verify_sender: bool = False,
        microsoft_arc: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        tenant = microsoft_tenant_id.strip()
        mailbox_address = mailbox.strip()
        durable_id = message_id.strip()
        if not tenant or not mailbox_address or "@" not in mailbox_address:
            raise ValueError("tenant and exact mailbox address are required")
        if not durable_id:
            raise ValueError("message_id is required")

        response = self._get(
            tenant_id=tenant,
            path=(
                f"/users/{quote(mailbox_address, safe='')}/messages/"
                f"{quote(durable_id, safe='')}"
            ),
            params={
                "$select": (
                    ("sender,isDraft,internetMessageHeaders," if verify_sender else "")
                    + "id,subject,from,toRecipients,ccRecipients,receivedDateTime,"
                    "sentDateTime,hasAttachments,internetMessageId,conversationId,"
                    "body,bodyPreview,parentFolderId"
                )
            },
        )
        item = dict(self._project_message(response, include_body=True))
        if verify_sender:
            item["sender_verified"] = (
                durable_id == response.get("id")
                and _exchange_sender_verified(response, item.get("sender"), microsoft_arc=microsoft_arc)
            )
        folder_id = item.get("folder_id")
        if folder_id:
            folder = self._get(
                tenant_id=tenant,
                path=(
                    f"/users/{quote(mailbox_address, safe='')}/mailFolders/"
                    f"{quote(folder_id, safe='')}"
                ),
                params={"$select": "id,displayName,parentFolderId"},
            )
            if str(folder.get("id") or "").strip() != folder_id:
                raise ConnectorTransportError(
                    "Microsoft mail folder response does not match message location"
                )
            item["folder_name"] = folder.get("displayName")
        return {
            "mailbox": mailbox_address.casefold(),
            "item": item,
        }

    def attachment_metadata(
        self,
        *,
        microsoft_tenant_id: str,
        mailbox: str,
        message_id: str,
        maximum_records: int = 25,
    ) -> Mapping[str, Any]:
        maximum = int(maximum_records)
        if not 1 <= maximum <= 25:
            raise ValueError("attachment page_size must be between 1 and 25")
        response = self._attachment_page(
            tenant_id=microsoft_tenant_id.strip(), mailbox=mailbox.strip(),
            message_id=message_id.strip(), maximum=maximum,
        )
        values = response.get("value")
        if not isinstance(values, list):
            raise ConnectorTransportError(
                "Microsoft attachment metadata returned an unexpected shape"
            )
        items = []
        for item in values[:maximum]:
            if not isinstance(item, Mapping):
                raise ConnectorTransportError(
                    "Microsoft attachment metadata returned an invalid record"
                )
            items.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "content_type": item.get("contentType"),
                    "size": item.get("size"),
                    "is_inline": item.get("isInline"),
                    "modified_at": item.get("lastModifiedDateTime"),
                }
            )
        return {
            "mailbox": mailbox.strip().casefold(),
            "message_id": message_id.strip(),
            **({"has_more": True} if response.get("@odata.nextLink") else {}),
            "items": items,
            "count": len(items),
            "content_exposed": False,
        }

    def _attachment_page(self, *, tenant_id: str, mailbox: str,
                         message_id: str, maximum: int,
                         cursor: str | None = None) -> Mapping[str, Any]:
        path = (f"/users/{quote(mailbox, safe='')}/messages/"
                f"{quote(message_id, safe='')}/attachments")
        params = {"$top": maximum,
                  "$select": "id,name,contentType,size,isInline,lastModifiedDateTime"}
        if cursor is not None:
            params = self._validate_page_cursor(
                cursor, mailbox, params, expected_path=f"/v1.0{unquote(path)}",
            )
        return self._get(tenant_id=tenant_id, path=path, params=params)

    def _exact_attachment_metadata(self, *, tenant_id: str, mailbox: str,
                                   message_id: str, attachment_id: str) -> Mapping[str, Any]:
        # Collection metadata is the existing bounded, working Graph read.
        # Never follow a cursor outside this exact message or scan indefinitely.
        cursor = None
        seen = set()
        for _ in range(4):
            response = self._attachment_page(
                tenant_id=tenant_id, mailbox=mailbox, message_id=message_id,
                maximum=25, cursor=cursor,
            )
            rows = response.get("value")
            if (not isinstance(rows, list) or len(rows) > 25
                    or any(not isinstance(row, Mapping) for row in rows)):
                raise ConnectorTransportError("invalid attachment metadata page")
            matches = [row for row in rows if row.get("id") == attachment_id]
            if len(matches) > 1:
                raise ConnectorTransportError("duplicate attachment identity")
            if matches:
                return {key: matches[0].get(key) for key in
                        ("id", "@odata.type", "name", "contentType", "size",
                         "isInline", "lastModifiedDateTime")}
            cursor = response.get("@odata.nextLink")
            if cursor is None:
                break
            if not isinstance(cursor, str) or cursor in seen:
                raise ConnectorTransportError("invalid attachment continuation")
            seen.add(cursor)
        raise ConnectorTransportError("exact attachment not found in bounded metadata")

    def attachment_hash(
        self,
        *,
        microsoft_tenant_id: str,
        mailbox: str,
        message_id: str,
        attachment_id: str,
        max_bytes: int = 4 * 1024 * 1024,
    ) -> Mapping[str, Any]:
        """Return SHA-256 only, for one exact embedded file attachment.

        Never return or persist content bytes; oversized, linked and malformed
        attachments fail closed. The existing tenant-bound token is reused.
        """
        data = self._embedded_file(
            microsoft_tenant_id=microsoft_tenant_id, mailbox=mailbox,
            message_id=message_id, attachment_id=attachment_id, max_bytes=max_bytes,
        )
        return {
            "mailbox": mailbox.strip().casefold(),
            "message_id": message_id.strip(),
            "attachment_id": attachment_id.strip(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
            "content_exposed": False,
        }

    def _embedded_file(self, *, microsoft_tenant_id: str, mailbox: str,
                       message_id: str, attachment_id: str, max_bytes: int) -> bytes:
        """Connector-internal bytes only. Never include in a read projection."""
        if message_id.strip() in {".", ".."} or attachment_id.strip() in {".", ".."}:
            raise ValueError("invalid Graph item reference")
        if not 1 <= max_bytes <= 8 * 1024 * 1024 or isinstance(max_bytes, bool):
            raise ValueError("attachment hash max_bytes must be 1-8388608")
        if not microsoft_tenant_id.strip() or not mailbox.strip() or "@" not in mailbox:
            raise ValueError("tenant and exact mailbox required")
        if not message_id.strip() or not attachment_id.strip():
            raise ValueError("exact message and attachment IDs required")
        tenant, address, message, attachment = (
            microsoft_tenant_id.strip(), mailbox.strip(), message_id.strip(), attachment_id.strip(),
        )
        selectors = dict(tenant_id=tenant, mailbox=address, message_id=message,
                         attachment_id=attachment)
        meta = self._exact_attachment_metadata(**selectors)
        if meta.get("@odata.type") != "#microsoft.graph.fileAttachment":
            raise ConnectorTransportError("only embedded file attachments can be hashed")
        if meta.get("isInline") is not False:
            raise ConnectorTransportError("inline or unknown attachment is not eligible")
        size = meta.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size > max_bytes or size < 0:
            raise ConnectorTransportError("attachment exceeds hashing limit or lacks valid size")
        # Graph's documented raw file endpoint avoids exact-item JSON $select
        # and base64. The shared bounded binary transport never returns content
        # through this connector's read projection.
        path = (f"/users/{quote(address, safe='')}/messages/{quote(message, safe='')}"
                f"/attachments/{quote(attachment, safe='')}/$value")
        data = self._get_response(tenant_id=tenant, path=path, params={},
                                  max_bytes=min(max_bytes, max(1, size)))
        if not isinstance(data, bytes) or len(data) > max_bytes or len(data) > size:
            raise ConnectorTransportError("raw attachment exceeds verified size or is invalid")
        # Graph metadata size can include overhead; compare the same metadata
        # snapshot before/after rather than requiring byte length == Graph size.
        if self._exact_attachment_metadata(**selectors) != meta:
            raise ConnectorTransportError("attachment changed during hashing")
        return data

    def _get(
        self,
        *,
        tenant_id: str,
        path: str,
        params: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        return self._get_response(tenant_id=tenant_id, path=path, params=params)

    def _get_response(
        self, *, tenant_id: str, path: str, params: Mapping[str, Any],
        max_bytes: int | None = None,
    ) -> Any:
        if not tenant_id:
            raise ValueError("Microsoft tenant identifier is required")
        token = self.tokens.access_token_for_tenant(
            microsoft_tenant_id=tenant_id
        )
        if not isinstance(token, str) or not token.strip():
            raise PermissionError("Microsoft Graph application token is unavailable")

        for attempt in range(1, self.max_attempts + 1):
            try:
                request = dict(
                    method="GET", url=f"{self.base_url.rstrip('/')}{path}",
                    headers={"Authorization": f"Bearer {token.strip()}"},
                    params=params, timeout_seconds=self.timeout_seconds,
                )
                if max_bytes is not None:
                    return self.transport.request_bytes(**request, max_bytes=max_bytes)
                return self.transport.request(**request)
            except ConnectorTransportError as error:
                if error.status_code != 429 or attempt >= self.max_attempts:
                    raise
                delay = (
                    error.retry_after_seconds
                    if error.retry_after_seconds is not None
                    else float(2 ** (attempt - 1))
                )
                delay = min(max(delay, 0.0), self.max_retry_delay_seconds)
                if delay:
                    self.sleeper(delay)
        raise RuntimeError("unreachable Microsoft mailbox retry state")

    @staticmethod
    def _project_message(
        item: Mapping[str, Any],
        *,
        include_body: bool,
    ) -> Mapping[str, Any]:
        message_id = str(item.get("id") or "").strip()
        if not message_id:
            raise ConnectorTransportError("Microsoft message did not include an id")

        sender = item.get("from")
        sender_address = None
        if isinstance(sender, Mapping):
            email = sender.get("emailAddress")
            if isinstance(email, Mapping):
                sender_address = email.get("address")

        projected: dict[str, Any] = {
            "id": message_id,
            "subject": item.get("subject"),
            "sender": sender_address,
            "received_at": item.get("receivedDateTime"),
            "sent_at": item.get("sentDateTime"),
            "has_attachments": bool(item.get("hasAttachments")),
            "internet_message_id": item.get("internetMessageId"),
            "conversation_id": item.get("conversationId"),
            "folder_id": item.get("parentFolderId"),
        }
        if include_body:
            body = item.get("body")
            if isinstance(body, Mapping):
                projected["body_type"] = body.get("contentType")
                projected["body"] = body.get("content")
            projected["body_preview"] = item.get("bodyPreview")
            # Only expose recipient addresses returned on the exact message
            # read. A search result is not sufficient to select a human
            # recipient, and display names are never identity evidence.
            for graph_name, field in (("toRecipients", "to_recipients"),
                                      ("ccRecipients", "cc_recipients")):
                recipients = item.get(graph_name)
                if isinstance(recipients, list):
                    projected[field] = [
                        address
                        for entry in recipients if isinstance(entry, Mapping)
                        for email in [entry.get("emailAddress")]
                        if isinstance(email, Mapping)
                        for address in [email.get("address")]
                        if isinstance(address, str) and address.strip()
                    ]
        return projected
