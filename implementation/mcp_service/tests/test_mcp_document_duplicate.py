"""Direct invoice intake never processes a proven or uncertain duplicate."""
import base64
from hashlib import sha256
from types import SimpleNamespace

from jason_mcp import server


def test_duplicate_and_incomplete_search_stop_before_procurement_or_teams(monkeypatch):
    source = b"synthetic document bytes"
    calls = []
    flow = SimpleNamespace(document_duplicate_check_required=True,
                           document_duplicate_checker=None,
                           handle_vendor_document=lambda **kw: calls.append(kw))
    monkeypatch.setattr(server, "_authenticated_microsoft_transport_identity", lambda: ("tenant", "user"))
    monkeypatch.setattr(server, "_authenticated_identity", lambda: ("person", "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "_runtime_procurement_flow", lambda: flow)
    monkeypatch.setattr(server, "_send_procurement_review_to_teams", lambda **kw: calls.append(kw))
    for outcome in ("duplicate", "incomplete"):
        flow.document_duplicate_checker = SimpleNamespace(check_bytes=lambda value: SimpleNamespace(status=outcome))
        result = server.process_procurement_invoice(
            vendor_name="", invoice_number="", source_reference="", lines=[],
            source_content_base64=base64.b64encode(source).decode())
        assert result["status"] == ("completed" if outcome == "duplicate" else "blocked")
        assert not calls
    assert server.process_procurement_invoice(vendor_name="Vendor", invoice_number="1", source_reference="test",
        lines=[{"name": "Item"}], source_capture_sha256=sha256(source).hexdigest())["status"] == "blocked"
    assert not calls


def test_new_document_continues_with_actual_byte_fingerprint(monkeypatch):
    source = b"synthetic invoice"
    seen = []
    flow = SimpleNamespace(document_duplicate_check_required=True,
        document_duplicate_checker=SimpleNamespace(check_bytes=lambda value: SimpleNamespace(status="not_found")),
        handle_vendor_document=lambda **kw: seen.append(kw) or {"submission_id": "test", "reply": {}})
    monkeypatch.setattr(server, "_authenticated_microsoft_transport_identity", lambda: ("tenant", "user"))
    monkeypatch.setattr(server, "_authenticated_identity", lambda: ("person", "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "_runtime_procurement_flow", lambda: flow)
    monkeypatch.setattr(server, "_send_procurement_review_to_teams", lambda **kw: ("test-message",))
    result = server.process_procurement_invoice(vendor_name="Vendor", invoice_number="1", source_reference="test",
        lines=[{"name": "Item"}], source_content_base64=base64.b64encode(source).decode())
    assert result["status"] == "completed"
    assert seen[0]["normalized"]["source_capture_sha256"] == sha256(source).hexdigest()


def test_any_uploaded_file_can_be_checked_without_procurement_flow(monkeypatch):
    source = b"synthetic purchase order"
    seen = []
    checker = SimpleNamespace(check_bytes=lambda value: seen.append(value) or SimpleNamespace(status="duplicate"))
    ingress = SimpleNamespace(document_duplicate_check_required=True,
                              document_duplicate_gate=SimpleNamespace(duplicates=checker))
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(ingress=SimpleNamespace(ingress=ingress)))
    monkeypatch.setattr(server, "_authenticated_identity", lambda: ("person", "aot", "entra-oauth-bearer", None))
    encoded = base64.b64encode(source).decode()
    assert server.check_document_in_sharepoint(encoded)["document_status"] == "duplicate"
    assert seen == [source]
    ingress.document_duplicate_gate = None
    assert server.check_document_in_sharepoint(encoded)["status"] == "blocked"
    assert server.check_document_in_sharepoint("invalid base64!")["status"] == "blocked"


def test_owner_scoped_validation_never_reports_global_absence_or_exports_facts(monkeypatch):
    checker = SimpleNamespace(
        check_mail_attachment=lambda **kw: (True, SimpleNamespace(status="not_found")),
        check_bytes=lambda value: SimpleNamespace(status="not_found"))
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(document_validation_checker=checker))
    monkeypatch.setattr(server, "_authenticated_identity", lambda: ("person", "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("person", "aot"))
    reference = dict(mailbox="user@example.invalid", message_id="m", attachment_id="a")
    result = server.check_document_in_sharepoint(**reference)
    assert result["status"] == "completed" and result["invoice_identified"] is True
    assert result["document_status"] == "not_found_in_approved_scope"
    assert not {"document_facts", "sha256", "source_content_base64"} & set(result)
    assert server.check_document_in_sharepoint("YWJj", **reference)["status"] == "blocked"
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: ("other", "aot"))
    assert server.check_document_in_sharepoint(**reference)["status"] == "blocked"
