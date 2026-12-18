from __future__ import annotations

import json

from connectors.core.http_transport import (
    _bounded_text,
    _provider_error_fields,
    _redact_diagnostic_text,
)


def test_provider_error_fields_extract_nested_error_object() -> None:
    raw = json.dumps(
        {
            "error": {
                "type": "insufficient_quota",
                "code": "credit_balance_exhausted",
                "param": "model",
                "message": "No credits remain.",
            }
        }
    ).encode("utf-8")

    fields = _provider_error_fields(raw)

    assert fields == {
        "provider_error_type": "insufficient_quota",
        "provider_error_code": "credit_balance_exhausted",
        "provider_error_param": "model",
        "provider_error_message": "No credits remain.",
    }


def test_provider_error_fields_extract_top_level_generic_error_shape() -> None:
    raw = json.dumps(
        {
            "error_type": "authorization_failed",
            "error_code": "forbidden",
            "parameter": "scope",
            "detail": "Caller is not authorized.",
        }
    ).encode("utf-8")

    fields = _provider_error_fields(raw)

    assert fields == {
        "provider_error_type": "authorization_failed",
        "provider_error_code": "forbidden",
        "provider_error_param": "scope",
        "provider_error_message": "Caller is not authorized.",
    }


def test_non_json_provider_error_body_is_not_retained() -> None:
    fields = _provider_error_fields(
        b"<html><body>upstream proxy failed</body></html>"
    )

    assert fields == {
        "provider_error_type": None,
        "provider_error_code": None,
        "provider_error_param": None,
        "provider_error_message": None,
    }


def test_nested_or_collection_fields_are_not_promoted_to_diagnostics() -> None:
    raw = json.dumps(
        {
            "error": {
                "type": {"unexpected": "object"},
                "code": ["unexpected", "list"],
                "param": None,
                "message": "Safe scalar message",
            }
        }
    ).encode("utf-8")

    fields = _provider_error_fields(raw)

    assert fields["provider_error_type"] is None
    assert fields["provider_error_code"] is None
    assert fields["provider_error_param"] is None
    assert fields["provider_error_message"] == "Safe scalar message"


def test_provider_diagnostic_text_is_bounded() -> None:
    value = "x" * 800

    bounded = _bounded_text(value)

    assert bounded is not None
    assert len(bounded) == 503
    assert bounded.endswith("...")


def test_redaction_removes_bearer_tokens() -> None:
    value = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz"

    redacted = _redact_diagnostic_text(value)

    assert "abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "[REDACTED]" in redacted


def test_redaction_removes_openai_style_keys() -> None:
    value = "provider rejected api key sk-supersecretkey123456"

    redacted = _redact_diagnostic_text(value)

    assert "sk-supersecretkey123456" not in redacted
    assert "[REDACTED]" in redacted


def test_redaction_removes_named_secret_values() -> None:
    samples = (
        "api_key=abc123456789",
        "access_token: abc123456789",
        "refresh-token=abc123456789",
        "client secret: abc123456789",
        "secret_id=abc123456789",
        "password: abc123456789",
    )

    for value in samples:
        redacted = _redact_diagnostic_text(value)
        assert "abc123456789" not in redacted
        assert "[REDACTED]" in redacted


def test_http_transport_captures_only_allowlisted_intuit_trace_id(monkeypatch) -> None:
    from connectors.core import http_transport
    from connectors.core.http_transport import UrlLibJsonHttpTransport

    class Response:
        headers = {
            "intuit_tid": "intuit-trace-123",
            "X-Internal-Secret": "must-not-be-captured",
        }

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b'{"ok":true}'

    monkeypatch.setattr(http_transport, "urlopen", lambda request, timeout: Response())
    metadata: dict[str, str] = {}

    result = UrlLibJsonHttpTransport().request(
        method="GET",
        url="https://sandbox-quickbooks.api.intuit.com/v3/company/123/companyinfo/123",
        headers={"Authorization": "Bearer secret-token"},
        response_metadata=metadata,
    )

    assert result == {"ok": True}
    assert metadata == {"provider_trace_id": "intuit-trace-123"}
    assert "must-not-be-captured" not in str(metadata)
    assert "secret-token" not in str(metadata)


def test_http_transport_preserves_intuit_trace_id_on_http_error(monkeypatch) -> None:
    from io import BytesIO
    from urllib.error import HTTPError

    import pytest

    from connectors.core import http_transport
    from connectors.core.contracts import ConnectorTransportError
    from connectors.core.http_transport import UrlLibJsonHttpTransport

    error = HTTPError(
        url="https://sandbox-quickbooks.api.intuit.com/v3/company/123/query",
        code=400,
        msg="Bad Request",
        hdrs={
            "intuit_tid": "intuit-error-trace-456",
            "X-Internal-Secret": "must-not-be-captured",
        },
        fp=BytesIO(b'{"error":{"code":"4000","message":"Validation failed"}}'),
    )
    monkeypatch.setattr(
        http_transport,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(error),
    )
    metadata: dict[str, str] = {}

    with pytest.raises(ConnectorTransportError) as captured:
        UrlLibJsonHttpTransport().request(
            method="GET",
            url="https://sandbox-quickbooks.api.intuit.com/v3/company/123/query",
            headers={"Authorization": "Bearer secret-token"},
            response_metadata=metadata,
        )

    assert captured.value.provider_trace_id == "intuit-error-trace-456"
    assert metadata == {"provider_trace_id": "intuit-error-trace-456"}
    assert "must-not-be-captured" not in str(captured.value.__dict__)
    assert "secret-token" not in str(captured.value.__dict__)


def test_shared_binary_http_error_retains_bounded_graph_code_and_request_id(monkeypatch) -> None:
    from io import BytesIO
    from urllib.error import HTTPError
    import pytest
    from connectors.core import http_transport
    from connectors.core.contracts import ConnectorTransportError
    from connectors.core.http_transport import UrlLibJsonHttpTransport

    trace = "a1234567-1234-4567-89ab-0123456789ab"
    error = HTTPError(
        url="https://graph.microsoft.com/v1.0/synthetic",
        code=400,
        msg="Bad Request",
        hdrs={"request-id": trace, "X-Internal-Secret": "private-header"},
        fp=BytesIO(b'{"error":{"code":"ErrorInvalidIdMalformed","message":"private-message"}}'),
    )

    class Opener:
        def open(self, request, timeout):
            raise error

    monkeypatch.setattr(http_transport, "build_opener", lambda *handlers: Opener())
    with pytest.raises(ConnectorTransportError) as captured:
        UrlLibJsonHttpTransport().request_bytes(
            method="GET", url="https://graph.microsoft.com/v1.0/synthetic",
            headers={"Authorization": "Bearer private-token"}, max_bytes=1024,
        )

    failure = captured.value
    assert failure.error_code == "PROVIDER_HTTP_STATUS_400"
    assert failure.provider_error_code == "ErrorInvalidIdMalformed"
    assert failure.provider_trace_id == trace
    assert failure.request_kind == "binary"
    assert failure.provider_error_message is None
    assert "private-header" not in repr(failure.__dict__)
    assert "private-message" not in repr(failure.__dict__)
    assert "private-token" not in repr(failure.__dict__)


def test_json_graph_error_retains_request_kind_and_only_uuid_trace(monkeypatch) -> None:
    from io import BytesIO
    from urllib.error import HTTPError
    import pytest
    from connectors.core import http_transport
    from connectors.core.contracts import ConnectorTransportError
    from connectors.core.http_transport import UrlLibJsonHttpTransport, _provider_trace_id

    trace = "a1234567-1234-4567-89ab-0123456789ab"
    error = HTTPError(
        url="https://graph.microsoft.com/v1.0/synthetic", code=400, msg="Bad Request",
        hdrs={"request-id": trace}, fp=BytesIO(b'{"error":{"code":"BadRequest"}}'),
    )
    monkeypatch.setattr(http_transport, "urlopen", lambda request, timeout: (_ for _ in ()).throw(error))
    with pytest.raises(ConnectorTransportError) as captured:
        UrlLibJsonHttpTransport().request(
            method="GET", url="https://graph.microsoft.com/v1.0/synthetic",
            headers={"Authorization": "Bearer private-token"},
        )
    assert captured.value.request_kind == "json"
    assert captured.value.provider_trace_id == trace
    assert _provider_trace_id({"request-id": "private-token"}, "graph.microsoft.com") is None
    assert _provider_trace_id({"request-id": trace}, "other.invalid") is None


def test_other_binary_provider_error_path_is_unchanged(monkeypatch) -> None:
    from io import BytesIO
    from urllib.error import HTTPError
    import pytest
    from connectors.core import http_transport
    from connectors.core.contracts import ConnectorTransportError
    from connectors.core.http_transport import UrlLibJsonHttpTransport

    class UnreadableError(HTTPError):
        def read(self, *args):
            pytest.fail("non-Graph binary error body must not be read")

    class Opener:
        def open(self, request, timeout):
            raise UnreadableError("https://other.invalid/file", 400, "Bad Request",
                                  {"request-id": "a1234567-1234-4567-89ab-0123456789ab"},
                                  BytesIO(b'private body'))

    monkeypatch.setattr(http_transport, "build_opener", lambda *handlers: Opener())
    with pytest.raises(ConnectorTransportError) as captured:
        UrlLibJsonHttpTransport().request_bytes(
            method="GET", url="https://other.invalid/file",
            headers={"Authorization": "Bearer private-token"}, max_bytes=1024,
        )
    assert captured.value.error_code == "PROVIDER_HTTP_STATUS_400"
    assert captured.value.provider_trace_id is None
    assert captured.value.provider_error_code is None
    assert captured.value.request_kind is None
