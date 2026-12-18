from pathlib import Path

from jason_mcp import server


class FakeFlow:
    def __init__(self):
        self.draft_call = None
        self.submit_call = None

    def handle_vendor_document(self, **kwargs):
        self.draft_call = kwargs
        return {
            "status": "completed",
            "submission_id": "proc-123",
            "reply": {
                "text": "Review the standard Jason procurement card.",
                "cards": [
                    {"type": "AdaptiveCard", "version": "1.4", "body": []},
                    {"type": "AdaptiveCard", "version": "1.4", "body": []},
                ],
            },
        }

    def handle_submit(self, **kwargs):
        self.submit_call = kwargs
        return {
            "status": "completed",
            "submission_id": kwargs["submission_id"],
            "reply": {"text": "Submitted; owner approval was sent."},
        }


def _wire(monkeypatch, flow):
    monkeypatch.setattr(
        server,
        "_authenticated_microsoft_transport_identity",
        lambda: ("tenant-a", "object-a"),
    )
    monkeypatch.setattr(server, "_runtime_procurement_flow", lambda: flow)
    monkeypatch.setattr(
        server,
        "_send_procurement_review_to_teams",
        lambda **kwargs: ("teams-msg-1", "teams-msg-2"),
    )


def test_process_procurement_invoice_routes_to_canonical_flow_and_teams(monkeypatch):
    flow = FakeFlow()
    _wire(monkeypatch, flow)

    result = server.process_procurement_invoice(
        vendor_name="National AZON Inc.",
        invoice_number="PSI393904",
        source_reference="NationalAZON-PSI393904.pdf",
        lines=[
            {
                "name": "Print supply",
                "quantity": 1,
                "unit_cost": "207.59",
                "billing_frequency": "one_time",
            }
        ],
        invoice_total="207.59",
        vendor_order_reference="DS-1382-09302026",
        ship_to="DPR Construction",
    )

    assert result == {
        "status": "completed",
        "submission_id": "proc-123",
        "review_delivery": "jason_teams",
        "review_message_ids": ["teams-msg-1", "teams-msg-2"],
        "reply": {
            "text": (
                "Invoice received. Jason sent the standard procurement review "
                "card to Microsoft Teams. Follow the card; the workflow and "
                "approval path are fixed by AOT policy."
            )
        },
    }
    normalized = flow.draft_call["normalized"]
    assert normalized["source_kind"] == "vendor_invoice"
    assert normalized["vendor"]["name"] == "National AZON Inc."
    assert normalized["invoice_number"] == "PSI393904"
    assert normalized["invoice_total"] == "207.59"
    assert normalized["vendor_order_reference"] == "DS-1382-09302026"
    assert flow.draft_call["microsoft_tenant_id"] == "tenant-a"
    assert flow.draft_call["microsoft_object_id"] == "object-a"


def test_process_procurement_quote_uses_same_canonical_flow_without_invoice_number(monkeypatch):
    flow = FakeFlow()
    _wire(monkeypatch, flow)

    result = server.process_procurement_invoice(
        vendor_name="Ingram Micro",
        source_reference="Ingram-QUOTE-1001.pdf",
        lines=[
            {
                "name": "Laptop",
                "quantity": 2,
                "unit_cost": "900.00",
                "billing_frequency": "one_time",
            }
        ],
        document_kind="vendor_quote",
        document_number="QUOTE-1001",
        invoice_total="1800.00",
        ship_to="XYZ Test Company",
    )

    assert result["status"] == "completed"
    normalized = flow.draft_call["normalized"]
    assert normalized["source_kind"] == "vendor_quote"
    assert normalized["document_number"] == "QUOTE-1001"
    assert normalized["vendor_order_reference"] == "QUOTE-1001"
    assert "invoice_number" not in normalized
    assert normalized["invoice_total"] == "1800.00"


def test_process_procurement_document_rejects_unknown_kind(monkeypatch):
    flow = FakeFlow()
    _wire(monkeypatch, flow)

    result = server.process_procurement_invoice(
        vendor_name="Ingram Micro",
        source_reference="bad.pdf",
        lines=[{"name": "Laptop", "quantity": 1, "unit_cost": "1.00"}],
        document_kind="purchase_receipt",
        document_number="BAD-1",
    )

    assert result == {
        "status": "rejected",
        "error_code": "procurement_document_kind_invalid",
    }
    assert flow.draft_call is None


def test_process_procurement_invoice_rejects_summary_without_lines(monkeypatch):
    flow = FakeFlow()
    _wire(monkeypatch, flow)

    result = server.process_procurement_invoice(
        vendor_name="National AZON Inc.",
        invoice_number="PSI393904",
        source_reference="NationalAZON-PSI393904.pdf",
        lines=[],
    )

    assert result == {
        "status": "rejected",
        "error_code": "procurement_invoice_lines_required",
    }
    assert flow.draft_call is None


def test_non_owner_raw_procurement_mutation_is_rejected(monkeypatch):
    monkeypatch.setattr(
        server,
        "_authenticated_write_identity",
        lambda: ("person-arnold", "aot", "entra-oauth-bearer", None),
    )
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))

    result = server.execute_governed_capability(
        capability="service.purchase.order.create",
        arguments={"vendor_id": 759},
    )

    assert result["status"] == "rejected"
    assert result["error_code"] == "procurement_canonical_workflow_required"
    assert "process_procurement_invoice" in result["instruction"]


def test_submit_helper_is_not_mcp_exposed():
    source = Path(server.__file__).read_text(encoding="utf-8")
    assert "@mcp.tool()\ndef submit_procurement_draft(" not in source
    assert "@mcp.tool()\ndef process_procurement_invoice(" in source


def test_exact_licensed_owner_product_update_keeps_governed_execution(monkeypatch):
    owner = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: (owner, "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))
    monkeypatch.setattr(server, "_licensed_jason_owner", lambda: (owner, "aot"))
    monkeypatch.setattr(server, "_discoverable_capability",
                        lambda capability: {"read_only": False, "action_enabled": True})
    calls = []
    def governed_execute(**kwargs):
        calls.append(kwargs)
        return {"status": "approval_required", "capability": kwargs["capability_name"]}
    monkeypatch.setattr(server, "_governed_execute", governed_execute)

    result = server.execute_governed_capability(
        capability="service.product.update",
        arguments={"payload": {"id": 29686385, "name": "Datto - AP440 - Wireless Access Point"}},
    )
    assert result["status"] == "approval_required"
    assert len(calls) == 1
    assert calls[0]["explicit_approval"] is False
    assert calls[0]["arguments"]["payload"]["id"] == 29686385


def test_product_owner_exception_rejects_mismatched_identity(monkeypatch):
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: ("person-arnold", "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))
    monkeypatch.setattr(server, "_licensed_jason_owner",
                        lambda: ("person-entra-bee80bdcffb04c50b453c09d4d411f5f", "aot"))
    result = server.execute_governed_capability(
        capability="service.product.update", arguments={"payload": {"id": 29686385}})
    assert result["status"] == "rejected"
    assert result["error_code"] == "procurement_canonical_workflow_required"


def test_product_owner_exception_does_not_authorize_other_procurement(monkeypatch):
    owner = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: (owner, "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))
    def forbidden(*args, **kwargs):
        raise AssertionError("No Owner exception for other procurement capabilities")
    monkeypatch.setattr(server, "_licensed_jason_owner", forbidden)
    result = server.execute_governed_capability(
        capability="service.purchase.order.create", arguments={"vendor_id": 759})
    assert result["error_code"] == "procurement_canonical_workflow_required"


def test_product_owner_exception_fails_closed_on_verification_denial(monkeypatch):
    owner = "person-entra-bee80bdcffb04c50b453c09d4d411f5f"
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: (owner, "aot", "entra-oauth-bearer", None))
    monkeypatch.setattr(server, "approval_owner_identities", lambda: frozenset({"person-al"}))
    def deny_owner():
        raise PermissionError("JASON_LICENSED_OWNER_REQUIRED")
    monkeypatch.setattr(server, "_licensed_jason_owner", deny_owner)
    result = server.execute_governed_capability(
        capability="service.product.update", arguments={"payload": {"id": 29686385}})
    assert result["status"] == "rejected"
    assert result["error_code"] == "procurement_canonical_workflow_required"
