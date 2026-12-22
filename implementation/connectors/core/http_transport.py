from __future__ import annotations

import json as json_module
import errno
import ssl
import socket
from socket import timeout as SocketTimeout
from typing import Any, Mapping, MutableMapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from .contracts import (
    ConnectorExecutionDeadlineExceeded,
    ConnectorTransportError,
    bounded_transport_timeout,
)



def _safe_network_failure_code(exc: BaseException) -> str:
    """Return fixed transport diagnostics without exposing exception text or secrets."""
    cause = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(cause, (TimeoutError, SocketTimeout)):
        return "NETWORK_TIMEOUT"
    if isinstance(cause, socket.gaierror):
        return "DNS_RESOLUTION"
    if isinstance(cause, (ssl.SSLError, ssl.CertificateError)):
        return "TLS_FAILURE"
    if isinstance(cause, ConnectionRefusedError) or getattr(cause, "errno", None) == errno.ECONNREFUSED:
        return "CONNECTION_REFUSED"
    if isinstance(cause, OSError) and getattr(cause, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        return "NETWORK_UNREACHABLE"
    return "NETWORK_IO_FAILURE"


_MAX_PROVIDER_ERROR_BODY_BYTES = 16384
_MAX_PROVIDER_ERROR_FIELD_CHARS = 500


def _bounded_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > _MAX_PROVIDER_ERROR_FIELD_CHARS:
        text = text[:_MAX_PROVIDER_ERROR_FIELD_CHARS] + "..."
    return _redact_diagnostic_text(text)


def _redact_diagnostic_text(text: str) -> str:
    """Remove common credential/token forms from bounded diagnostic text."""

    import re

    patterns = (
        (
            re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;]+"),
            r"\1[REDACTED]",
        ),
        (
            re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
            r"\1[REDACTED]",
        ),
        (
            re.compile(
                r"(?i)((?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|"
                r"client[_ -]?secret|secret[_ -]?id|password)\s*[:=]\s*)"
                r"[^\s,;]+"
            ),
            r"\1[REDACTED]",
        ),
        (
            re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
            "[REDACTED]",
        ),
    )

    result = text
    for pattern, replacement in patterns:
        result = pattern.sub(replacement, result)
    return result


def _provider_error_fields(raw: bytes) -> dict[str, str | None]:
    """Extract a small provider-neutral diagnostic envelope from JSON errors."""

    import json

    try:
        decoded = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {
            "provider_error_type": None,
            "provider_error_code": None,
            "provider_error_param": None,
            "provider_error_message": None,
        }

    candidate = decoded
    if isinstance(decoded, dict) and isinstance(decoded.get("error"), dict):
        candidate = decoded["error"]

    if not isinstance(candidate, dict):
        return {
            "provider_error_type": None,
            "provider_error_code": None,
            "provider_error_param": None,
            "provider_error_message": None,
        }

    return {
        "provider_error_type": _bounded_text(
            candidate.get("type") or candidate.get("error_type")
        ),
        "provider_error_code": _bounded_text(
            candidate.get("code") or candidate.get("error_code")
        ),
        "provider_error_param": _bounded_text(
            candidate.get("param") or candidate.get("parameter")
        ),
        "provider_error_message": _bounded_text(
            candidate.get("message")
            or candidate.get("detail")
            or candidate.get("error_description")
            or candidate.get("description")
        ),
    }


def _provider_trace_id(headers: Any, service: str | None = None) -> str | None:
    """Return only an allowlisted provider trace identifier from response headers."""

    if headers is None:
        return None
    try:
        if service == "graph.microsoft.com":
            import re
            raw = headers.get("request-id")
            if isinstance(raw, str) and re.fullmatch(
                r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", raw
            ):
                return raw.lower()
            return None
        raw = headers.get("intuit_tid")
    except AttributeError:
        return None
    value = _bounded_text(raw)
    return value if value else None


def _http_service(url: str) -> str | None:
    from urllib.parse import urlsplit

    try:
        hostname = urlsplit(url).hostname
    except Exception:
        return None
    return hostname.strip().lower() if hostname else None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        return None


class UrlLibJsonHttpTransport:
    """Small reusable JSON HTTP transport for governed connectors.

    Provider credentials remain in caller-supplied headers and are never included
    in raised errors. HTTP response bodies are decoded only as JSON objects.
    """

    follow_json_redirects = True

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None = None,
        json: Mapping[str, Any] | None = None,
        binary_body: bytes | None = None,
        timeout_seconds: float = 30.0,
        response_metadata: MutableMapping[str, str] | None = None,
    ) -> Any:
        target = url
        if params:
            query = urlencode(
                [(str(key), str(value)) for key, value in params.items() if value is not None],
                doseq=True,
            )
            target = f"{target}{'&' if '?' in target else '?'}{query}"

        if binary_body is not None and (
            json is not None or method.upper().strip() != "PUT"
            or not isinstance(binary_body, bytes) or not 0 < len(binary_body) <= 8 * 1024 * 1024
        ):
            raise ValueError("expected one bounded binary PUT body")
        payload = binary_body
        request_headers = {str(key): str(value) for key, value in headers.items()}
        if json is not None:
            payload = json_module.dumps(dict(json), separators=(",", ":")).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request_headers.setdefault("Accept", "application/json")

        request = Request(
            target,
            data=payload,
            headers=request_headers,
            method=method.upper().strip(),
        )
        effective_timeout = bounded_transport_timeout(timeout_seconds)
        deadline_limited = effective_timeout < timeout_seconds
        try:
            # A preauthenticated binary upload must never follow a redirect.
            open_request = urlopen if binary_body is None and self.follow_json_redirects else build_opener(_NoRedirect).open
            with open_request(request, timeout=effective_timeout) as response:
                if binary_body is not None and response.status != 201:
                    raise ConnectorTransportError("binary create was not confirmed")
                provider_trace_id = _provider_trace_id(response.headers, _http_service(url))
                if provider_trace_id and response_metadata is not None:
                    response_metadata["provider_trace_id"] = provider_trace_id
                raw = response.read()
        except HTTPError as exc:
            try:
                raw_error = exc.read(_MAX_PROVIDER_ERROR_BODY_BYTES)
            except Exception:
                raw_error = b""

            provider_fields = _provider_error_fields(raw_error)
            provider_trace_id = _provider_trace_id(exc.headers, _http_service(url))
            if provider_trace_id and response_metadata is not None:
                response_metadata["provider_trace_id"] = provider_trace_id

            raise ConnectorTransportError(
                f"HTTP transport failed with status {exc.code}",
                status_code=int(exc.code),
                retry_after_seconds=_retry_after_seconds(exc.headers),
                service=_http_service(url),
                provider_trace_id=provider_trace_id,
                request_kind="json",
                **provider_fields,
            ) from exc
        except (TimeoutError, SocketTimeout) as exc:
            if deadline_limited:
                raise ConnectorExecutionDeadlineExceeded(
                    "governed provider execution deadline exceeded"
                ) from exc
            raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc
        except URLError as exc:
            if deadline_limited and isinstance(exc.reason, (TimeoutError, SocketTimeout)):
                raise ConnectorExecutionDeadlineExceeded(
                    "governed provider execution deadline exceeded"
                ) from exc
            raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc
        except OSError as exc:
            raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc

        if not raw:
            return {}
        try:
            decoded = json_module.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json_module.JSONDecodeError) as exc:
            raise ConnectorTransportError("HTTP response was not valid JSON") from exc
        if isinstance(decoded, Mapping):
            return dict(decoded)
        if isinstance(decoded, list):
            return decoded
        raise ConnectorTransportError(
            "HTTP response must be a JSON object or array"
        )

    def request_bytes(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None = None,
        timeout_seconds: float = 30.0,
        max_bytes: int,
    ) -> bytes:
        if not 1 <= int(max_bytes) <= 15 * 1024 * 1024:
            raise ValueError("max_bytes must be between 1 and 15728640")
        target = url
        if params:
            query = urlencode(
                [(str(key), str(value)) for key, value in params.items() if value is not None],
                doseq=True,
            )
            target = f"{target}{'&' if '?' in target else '?'}{query}"

        opener = build_opener(_NoRedirect)
        original_host = (_http_service(target) or "").casefold()
        current = target
        current_headers = {str(key): str(value) for key, value in headers.items()}
        effective_timeout = bounded_transport_timeout(timeout_seconds)
        deadline_limited = effective_timeout < timeout_seconds

        for _ in range(6):
            request = Request(
                current,
                headers=current_headers,
                method=method.upper().strip(),
            )
            try:
                response = opener.open(request, timeout=effective_timeout)
            except HTTPError as exc:
                if int(exc.code) in {301, 302, 303, 307, 308}:
                    location = exc.headers.get("Location") if exc.headers is not None else None
                    if not location:
                        raise ConnectorTransportError(
                            "HTTP redirect omitted Location header",
                            status_code=int(exc.code),
                            service=_http_service(current),
                        ) from exc
                    from urllib.parse import urljoin, urlsplit
                    next_url = urljoin(current, str(location))
                    next_parts = urlsplit(next_url)
                    if next_parts.scheme not in {"https", "http"} or not next_parts.hostname:
                        raise ConnectorTransportError("HTTP redirect target is invalid") from exc
                    next_host = next_parts.hostname.casefold()
                    current_headers = (
                        current_headers
                        if next_host == original_host
                        else {}
                    )
                    current = next_url
                    continue
                service = _http_service(current)
                diagnostics = {}
                if service == "graph.microsoft.com":
                    # Reuse the bounded JSON error-code extractor for Graph.
                    # Do not retain error text, headers, or the response body.
                    # Preserve existing non-Graph binary failure handling.
                    try:
                        raw_error = exc.read(_MAX_PROVIDER_ERROR_BODY_BYTES)
                    except Exception:
                        raw_error = b""
                    diagnostics = {
                        "provider_error_code": _provider_error_fields(raw_error)["provider_error_code"],
                        "provider_trace_id": _provider_trace_id(exc.headers, service),
                        "request_kind": "binary",
                    }
                raise ConnectorTransportError(
                    f"HTTP transport failed with status {exc.code}",
                    status_code=int(exc.code),
                    retry_after_seconds=_retry_after_seconds(exc.headers),
                    service=service,
                    **diagnostics,
                ) from exc
            except (TimeoutError, SocketTimeout) as exc:
                if deadline_limited:
                    raise ConnectorExecutionDeadlineExceeded(
                        "governed provider execution deadline exceeded"
                    ) from exc
                raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc
            except URLError as exc:
                raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc
            except OSError as exc:
                raise ConnectorTransportError("HTTP transport failed", provider_error_code=_safe_network_failure_code(exc)) from exc

            with response:
                length = response.headers.get("Content-Length")
                if length is not None:
                    try:
                        if int(length) > max_bytes:
                            raise ConnectorTransportError("HTTP binary response exceeded bounded size")
                    except ValueError:
                        pass
                raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ConnectorTransportError("HTTP binary response exceeded bounded size")
            return raw

        raise ConnectorTransportError("HTTP redirect limit exceeded")


def _retry_after_seconds(headers: Any) -> float | None:
    """Return a numeric Retry-After delay without retaining provider headers."""

    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After")
    except AttributeError:
        return None
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if value >= 0 else None
