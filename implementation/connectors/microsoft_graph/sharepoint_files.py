"""Bounded Microsoft Graph SharePoint file operations for governed workflows."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from time import sleep
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import quote, urlsplit

from connectors.core.contracts import ConnectorTransportError, HttpTransport


class FileCreateIndeterminate(ConnectorTransportError):
    """The upload was attempted. Inspect the target before any retry."""


class TenantTokenProvider(Protocol):
    def access_token_for_tenant(self, *, microsoft_tenant_id: str) -> str: ...


@dataclass(frozen=True, slots=True)
class SharePointFileClient:
    tokens: TenantTokenProvider
    transport: HttpTransport
    base_url: str = "https://graph.microsoft.com/v1.0"
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    max_retry_delay_seconds: float = 10.0
    max_download_bytes: int = 15 * 1024 * 1024
    sleeper: Callable[[float], None] = field(default=sleep, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.base_url.rstrip("/") != "https://graph.microsoft.com/v1.0":
            raise ValueError("SharePoint client must use Microsoft Graph v1.0")
        if not 1 <= self.max_attempts <= 5:
            raise ValueError("max_attempts must be between 1 and 5")
        if not 0 <= self.max_retry_delay_seconds <= 60:
            raise ValueError("max_retry_delay_seconds must be between 0 and 60")
        if not 1 <= self.max_download_bytes <= 32 * 1024 * 1024:
            raise ValueError("max_download_bytes exceeds governed bound")

    def _headers(self, tenant_id: str) -> Mapping[str, str]:
        token = self.tokens.access_token_for_tenant(microsoft_tenant_id=tenant_id)
        if not token or not str(token).strip():
            raise PermissionError("Microsoft Graph application token is unavailable")
        return {"Authorization": f"Bearer {str(token).strip()}"}

    def _request(self, *, tenant_id: str, method: str, url: str,
                 body: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com'
                or not parsed.path.startswith('/v1.0/drives/') or parsed.fragment):
            raise ValueError('untrusted Graph request URL')
        headers = self._headers(tenant_id)
        for attempt in range(1, self.max_attempts + 1):
            try:
                result = self.transport.request(method=method, url=url, headers=headers,
                                                json=body, timeout_seconds=self.timeout_seconds)
                if not isinstance(result, Mapping):
                    raise ConnectorTransportError("Microsoft Graph returned an unexpected shape")
                return dict(result)
            except ConnectorTransportError as error:
                if error.status_code != 429 or attempt >= self.max_attempts:
                    raise
                delay = error.retry_after_seconds
                if delay is None:
                    delay = float(2 ** (attempt - 1))
                delay = max(float(delay), 0.0)
                if delay > self.max_retry_delay_seconds:
                    raise ConnectorTransportError('SharePoint Retry-After exceeds bounded attempt window') from error
                if delay:
                    self.sleeper(delay)
        raise RuntimeError("unreachable SharePoint retry state")

    def _request_bytes(self, *, tenant_id: str, url: str) -> bytes:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com'
                or not parsed.path.startswith('/v1.0/drives/') or parsed.fragment):
            raise ValueError('untrusted Graph request URL')
        headers = self._headers(tenant_id)
        for attempt in range(1, self.max_attempts + 1):
            try:
                return self.transport.request_bytes(method="GET", url=url, headers=headers,
                                                    timeout_seconds=self.timeout_seconds,
                                                    max_bytes=self.max_download_bytes)
            except ConnectorTransportError as error:
                if error.status_code != 429 or attempt >= self.max_attempts:
                    raise
                delay = error.retry_after_seconds
                if delay is None:
                    delay = float(2 ** (attempt - 1))
                delay = max(float(delay), 0.0)
                if delay > self.max_retry_delay_seconds:
                    raise ConnectorTransportError('SharePoint Retry-After exceeds bounded attempt window') from error
                if delay:
                    self.sleeper(delay)
        raise RuntimeError("unreachable SharePoint retry state")

    def get_item_by_path(self, *, tenant_id: str, drive_id: str, path: str) -> Mapping[str, Any]:
        normalized = path.strip().strip("/")
        if not normalized or ".." in normalized.split("/"):
            raise ValueError("SharePoint path is invalid")
        encoded = quote(normalized, safe="/")
        return self._request(
            tenant_id=tenant_id, method="GET",
            url=f"{self.base_url}/drives/{quote(drive_id.strip(), safe='')}/root:/{encoded}",
        )

    def list_children(self, *, tenant_id: str, drive_id: str, item_id: str) -> tuple[Mapping[str, Any], ...]:
        drive = quote(drive_id.strip(), safe="")
        item = quote(item_id.strip(), safe="")
        if not drive or not item:
            raise ValueError("drive_id and item_id are required")
        url = f"{self.base_url}/drives/{drive}/items/{item}/children?$top=200"
        expected_path = urlsplit(url).path
        values: list[Mapping[str, Any]] = []
        pages = 0
        while url:
            pages += 1
            if pages > 50:
                raise ConnectorTransportError("SharePoint folder traversal exceeded page bound")
            data = self._request(tenant_id=tenant_id, method="GET", url=url)
            raw = data.get("value")
            if not isinstance(raw, list):
                raise ConnectorTransportError("SharePoint children response is invalid")
            for entry in raw:
                if not isinstance(entry, Mapping):
                    raise ConnectorTransportError("invalid SharePoint folder entry")
                values.append(dict(entry))
            nxt = data.get("@odata.nextLink")
            if nxt is not None and (not isinstance(nxt, str) or urlsplit(nxt).path != expected_path):
                raise ConnectorTransportError("SharePoint continuation changed folder")
            url = nxt or ""
        return tuple(values)

    def download_file(self, *, tenant_id: str, drive_id: str, item_id: str) -> bytes:
        return self._request_bytes(
            tenant_id=tenant_id,
            url=f"{self.base_url}/drives/{quote(drive_id.strip(), safe='')}/items/{quote(item_id.strip(), safe='')}/content",
        )

    def create_folder(self, *, tenant_id: str, drive_id: str, parent_id: str, name: str) -> Mapping[str, Any]:
        folder_name = name.strip()
        if not folder_name or "/" in folder_name or "\\" in folder_name:
            raise ValueError("folder name is invalid")
        return self._request(
            tenant_id=tenant_id, method="POST",
            url=f"{self.base_url}/drives/{quote(drive_id.strip(), safe='')}/items/{quote(parent_id.strip(), safe='')}/children",
            body={"name": folder_name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
        )

    def create_file(self, *, tenant_id: str, drive_id: str, parent_id: str,
                    name: str, content: bytes, upload_host: str) -> Mapping[str, Any]:
        """One bounded, create-only Graph session. Never PUT to an existing item."""
        if (not isinstance(content, bytes) or not 0 < len(content) <= 8 * 1024 * 1024
                or not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", upload_host)
                or not all(re.fullmatch(r"[\w!_-]+", part) for part in (drive_id, parent_id))
                or not 0 < len(name) <= 255 or name != name.strip(" .")
                or re.search(r'[\x00-\x1f"*:<>?/\\|#%]', name)):
            raise ValueError("invalid bounded SharePoint file create")
        session = self._request(
            tenant_id=tenant_id, method="POST",
            url=(f"{self.base_url}/drives/{quote(drive_id, safe='')}/items/"
                 f"{quote(parent_id, safe='')}:/{quote(name, safe='')}:/createUploadSession"),
            body={"item": {"name": name, "@microsoft.graph.conflictBehavior": "fail"}},
        )
        url = session.get("uploadUrl")
        if not isinstance(url, str) or any(c.isspace() for c in url):
            raise ConnectorTransportError("missing SharePoint upload URL")
        target = urlsplit(url)
        if (target.scheme != "https" or target.netloc.casefold() != upload_host
                or not target.path.startswith("/") or target.fragment):
            raise ConnectorTransportError("untrusted SharePoint upload URL")
        # Session URLs contain temporary credentials. Never log them or forward
        # the Graph bearer token. Reconcile ambiguous failures by readback.
        length = len(content)
        try:
            result = self.transport.request(
                method="PUT", url=url, binary_body=content, timeout_seconds=self.timeout_seconds,
                headers={"Content-Type": "application/octet-stream",
                         "Content-Range": f"bytes 0-{length - 1}/{length}"},
            )
        except ConnectorTransportError as error:
            raise FileCreateIndeterminate("SharePoint create requires readback",
                                          status_code=error.status_code) from None
        if not isinstance(result, Mapping) or not result.get("id") or result.get("name") != name:
            raise FileCreateIndeterminate("SharePoint create returned unexpected metadata")
        return {"id": result["id"], "name": name}

    def move_and_rename(self, *, tenant_id: str, drive_id: str, item_id: str,
                        destination_parent_id: str, new_name: str) -> Mapping[str, Any]:
        name = new_name.strip()
        if not name or "/" in name or "\\" in name:
            raise ValueError("destination filename is invalid")
        return self._request(
            tenant_id=tenant_id, method="PATCH",
            url=f"{self.base_url}/drives/{quote(drive_id.strip(), safe='')}/items/{quote(item_id.strip(), safe='')}",
            body={"name": name, "parentReference": {"id": destination_parent_id.strip()}},
        )

    def get_item(self, *, tenant_id: str, drive_id: str, item_id: str) -> Mapping[str, Any]:
        return self._request(
            tenant_id=tenant_id, method="GET",
            url=f"{self.base_url}/drives/{quote(drive_id.strip(), safe='')}/items/{quote(item_id.strip(), safe='')}",
        )
