from __future__ import annotations

import json

from connectors.core.http_transport import (
    _bounded_text,
    _provider_error_fields,
    _redact_diagnostic_text,
    transport_error_diagnostics,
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


def test_autotask_error_array_is_bounded_redacted_and_scalar_only():
    fields = _provider_error_fields(json.dumps({"errors": [
        "Invalid UDF", {"password": "never-retain-object"},
        "password: secret-value", "x" * 800, "last", "excluded",
    ]}).encode())
    message = fields["provider_error_message"]
    assert message.startswith("Invalid UDF; password: [REDACTED]; ")
    assert len(message) <= 503
    assert "secret-value" not in message
    assert "never-retain-object" not in message
    assert "excluded" not in message


def test_transport_audit_diagnostics_never_copy_raw_exception_or_extra_fields():
    from connectors.core.contracts import ConnectorTransportError

    error = ConnectorTransportError(
        "raw private exception", status_code=500,
        provider_error_message="password: secret-value",
        provider_error_code="Validation", provider_trace_id="trace-123",
    )
    error.raw_body = "never-retain-body"
    assert transport_error_diagnostics(error) == {
        "http_status": 500, "provider_error_code": "Validation",
        "provider_error_message": "password: [REDACTED]",
        "provider_trace_id": "trace-123",
    }
    assert transport_error_diagnostics(ValueError("private")) == {}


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
