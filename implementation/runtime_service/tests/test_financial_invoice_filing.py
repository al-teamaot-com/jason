"""No provider, mailbox, or live database. Exercise the existing worker and real connectors."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import unquote

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext, ConnectorRequest, ConnectorTransportError
from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.microsoft_graph.mailbox_connector import MicrosoftGraphMailboxConnector
from connectors.microsoft_graph.mailbox_reader import MicrosoftGraphMailboxReader
from connectors.microsoft_graph.sharepoint_files import SharePointFileClient
from jason_runtime.financial_document_discovery_maintenance import (
    FinancialDocumentDiscoveryMaintenance, reviewed_mapping_evidence, verified_canonical_invoice_destination,
)
from jason_runtime.financial_invoice_filing import InvoiceFiling
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


MAIL = "finance@example.invalid"
TEXT = "Vendor: Example Inc\nBill To: Example Owner\nInvoice Number: A-001\nInvoice Date: 2026-01-12"
PDF = b"%PDF-1.7\nsynthetic\n%%EOF"
FILE = "Example Inc_2026-01-12_INV-A-001.pdf"
PATH = "Invoices/2026/Example Inc"
WINDOW = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-15T05:00:00Z"}


def config():
    return {
        "enabled": True, "schema_version": 1, "approved_mailboxes": [MAIL], "account_mappings": [],
        "service_identity": {"mailbox": MAIL, "client_id": "internal", "subject_id": "service",
                             "microsoft_tenant_id": "tenant", "microsoft_object_id": "object"},
        "detection_rules": {"allowed_extensions": [".pdf"], "document_types": ["invoice"],
                            "subject_keywords": ["invoice"]},
        "vendor_mappings": [{"vendor_id": "V1", "vendor_name": "Example Inc",
                             "billing_senders": ["billing@example.invalid"],
                             "legal_owner": "Example Owner", "verification_status": "verified",
                             "evidence_ref": "qbo:vendor:V1+autotask:vendor:V1"}],
        "canonical_invoice": {"site_url": "https://example.sharepoint.com/sites/Accounting",
                              "library": "Documents", "invoice_root": "Invoices",
                              "year_folder_strategy": "invoice_issue_year",
                              "filename_template": "Vendor_YYYY-MM-DD_INV-InvoiceNumber.ext",
                              "provider_readback_ref": "sharepoint:drive:drive:folder:invoice-root-id-123456"},
        "invoice_filing": {"enabled": True, "schema_version": 1, "drive_id": "drive",
                           "root_id": "invoice-root-id-123456", "business_owners": ["Example Owner"],
                           "excluded_vendors": ["Xcitium"]},
    }


class Graph:
    def __init__(self):
        self.writes, self.items, self.content = [], {}, {}
        self.add("Invoices", "invoice-root-id-123456", "root")
        self.add("Invoices/2026", "year", "invoice-root-id-123456")
        self.lost, self.corrupt, self.race = False, False, False
        self.upload_host = "example.sharepoint.com"
        self.attachment = PDF

    def add(self, path, item_id, parent, data=None):
        item = {"name": path.split("/")[-1], "id": item_id,
                "parentReference": {"id": parent, "driveId": "drive"}}
        if data is None:
            item["folder"] = {}
        else:
            item.update(file={}, size=len(data))
            self.content[item_id] = data
        self.items[path] = item
        return item

    def access_token_for_tenant(self, *, microsoft_tenant_id):
        assert microsoft_tenant_id == "tenant"
        return "fake"

    def request(self, *, method, url, headers, **kw):
        if method == "PUT":
            assert url == "https://example.sharepoint.com/upload?temporary"
            assert "Authorization" not in headers
            data = kw["binary_body"]
            assert headers["Content-Range"] == f"bytes 0-{len(data)-1}/{len(data)}"
            assert data == self.attachment and PATH + "/" + FILE not in self.items
            self.writes.append("upload")
            item = self.add(PATH + "/" + FILE, "saved", "folder", data)
            if self.lost:
                raise ConnectorTransportError("ambiguous")
            return item
        assert headers["Authorization"] == "Bearer fake"
        if url.endswith("/attachments"):
            assert method == "GET" and "contentBytes" not in kw["params"]["$select"]
            return {"value": [{"id": "a1", "name": "original.pdf",
                               "@odata.type": "#microsoft.graph.fileAttachment",
                               "size": len(self.attachment) + 8, "isInline": False}]}
        assert "/drives/drive/" in url
        if "/root:/" in url:
            return self.items[unquote(url.split("/root:/")[1])]
        if method == "GET":
            parent = url.split("/items/")[1].split("/")[0]
            return {"value": [x for x in self.items.values() if x["parentReference"]["id"] == parent]}
        assert method == "POST"
        if url.endswith("/createUploadSession"):
            assert unquote(url).endswith("/folder:/" + FILE + ":/createUploadSession")
            assert kw["json"]["item"]["@microsoft.graph.conflictBehavior"] == "fail"
            return {"uploadUrl": "https://" + self.upload_host + "/upload?temporary"}
        assert url.endswith("/year/children")
        assert kw["json"] == {"name": "Example Inc", "folder": {}, "@microsoft.graph.conflictBehavior": "fail"}
        assert PATH not in self.items
        item = self.add(PATH, "folder", "year")
        if self.race:
            raise ConnectorTransportError("race", status_code=409)
        self.writes.append("folder")
        return item

    def request_bytes(self, *, method, url, **kw):
        assert method == "GET"
        if url.endswith("/attachments/a1/$value"):
            assert kw["max_bytes"] <= len(self.attachment) + 8
            return self.attachment
        assert url.endswith("/content")
        assert kw["max_bytes"] <= 15 * 1024**2
        return b"corrupt" if self.corrupt else self.content[url.split("/")[-2]]


class FilingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cfg = config()
        self.path = Path(temporary.name) / "policy.json"
        self.state = SQLiteFinancialStatementState(Path(temporary.name) / "audit.db")
        self.addCleanup(self.state.db.close)
        self.events, self.plans = [], []
        self.graph = Graph()
        self.context = ConnectorContext("correlation", "service", "aot", "internal",
                                        "microsoft_graph.mail.attachment.hash.read", requester_kind="service")
        self.reader = MicrosoftGraphMailboxReader(self.graph, self.graph)
        binding = SimpleNamespace(status="active", client_id="internal", microsoft_object_id="object",
                                  microsoft_tenant_id="tenant")
        self.mail = MicrosoftGraphMailboxConnector(
            self.reader, SimpleNamespace(find_active_by_jason_identity=lambda **_: binding),
            frozenset([MAIL]), MagicMock(),
            service_scopes=lambda: {"service": dict(self.cfg["service_identity"], enabled=True)})
        self.approve_fixture()
        reads = SimpleNamespace(execute=self.read, client_id="internal",
                                request_factory=SimpleNamespace(principal=SimpleNamespace(principal_id="service")))
        self.worker = FinancialDocumentDiscoveryMaintenance(
            reads=reads, policy_path=self.path, state=self.state,
            verify_mapping_evidence=reviewed_mapping_evidence,
            verify_canonical_destination=verified_canonical_invoice_destination,
            invoice_filing=self.filer)
        self.mid, self.sender, self.body = "message", "billing@example.invalid", TEXT
        self.complete, self.count = True, 1
        parser = patch("jason_runtime.financial_invoice_filing.extract_pdf_text", return_value=TEXT)
        self.parse = parser.start()
        self.addCleanup(parser.stop)

    def approve_fixture(self):
        digest = sha256(self.state._canonical_event_bytes(self.cfg)).hexdigest()
        self.filer = InvoiceFiling(self.mail, self.context, SharePointFileClient(self.graph, self.graph),
                                   digest, SimpleNamespace(execute=self.execute), SimpleNamespace(policy_id="reviewed"),
                                   SimpleNamespace(append=lambda *v: self.events.append(v)), self.path, self.state)

    def execute(self, scope, capability, plan):
        # Simulate the approved action port, exercise the real shared invoker,
        # plan digest, re-preparation, and provider response projection.
        assert scope.policy_id == "reviewed" and capability == "documentation.invoice.file"
        assert plan["mailbox"] == MAIL and plan["attachment_id"] == "a1"
        assert plan["destination"] == PATH + "/" + FILE and plan["conflict_behavior"] == "fail"
        self.plans.append(plan)
        filing = self.worker.invoice_filing
        invoker = filing.invoker()
        request = SimpleNamespace(
            correlation_id="correlation", principal_id="service", organization_id="aot",
            client_id="internal", permission_mode="execute", requester_kind="service",
            policy_ids=("reviewed",), principal_attributes={}, arguments=plan)
        resolution = SimpleNamespace(selected_provider_id=filing.provider_name, capability_name=capability)
        prepared = invoker.prepare_execution_plan(request=request, resolution=resolution)
        rebound = invoker.prepare_execution_plan(request=request, resolution=resolution)
        assert prepared.plan.fingerprint == rebound.plan.fingerprint
        return invoker.invoke_execution_plan(request=request, resolution=resolution, prepared=rebound).output

    def read(self, capability, args):
        assert args["mailbox"] == MAIL
        if capability.endswith("message.search"):
            result = {"coverage_complete": self.complete, "items": [
                {"id": self.mid, "sender": self.sender, "has_attachments": True, "subject": "Invoice"}]}
        elif capability.endswith("message.read"):
            result = {"item": {"id": args["message_id"], "body": self.body, "sender": self.sender,
                               "sender_verified": True}}
        elif capability.endswith("attachment.search"):
            result = {"message_id": args["message_id"], "items": [
                {"id": "a1", "name": "original.pdf", "is_inline": False, "size": len(PDF)}] * self.count}
        else:
            assert capability == "communication.mail.attachment.hash.read"
            result = self.reader.attachment_hash(microsoft_tenant_id="tenant", **args)
            assert result["content_exposed"] is False and "contentBytes" not in result
        return {"status": "succeeded", "evidence": {"data": dict(result, mailbox=MAIL)}}

    def run_window(self):
        self.path.write_text(json.dumps(self.cfg))
        return self.worker.run_once(**WINDOW).get("invoice_filing")

    def use_table(self):
        self.cfg["vendor_mappings"][0].update(
            billing_name="Example US", billing_account_sha256=sha256(b"SYN-123").hexdigest())
        self.body = ("Dear Example Owner, attached is your invoice from Example US. "
                     "Account Number : SYN-123 INVOICE NUMBER INVOICE DATE PO NUMBER AMOUNT "
                     "A-001 01/12/2026")
        self.parse.return_value = ("Invoice\nInvoice #: A-001\nInvoice Date: 12-Jan-2026\n"
                                   "Customer #: SYN-123\nExample Inc\nSold To: Example Owner")
        self.approve_fixture()
        self.worker.invoice_filing = self.filer

    def test_verified_billing_table_compares_pdf_independently(self):
        self.use_table()
        self.assertEqual(self.run_window()["filed"], 1)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertNotIn("SYN-123", repr(self.events) + repr(self.plans))

    def test_different_customer_table_excluded_before_hash(self):
        self.use_table()
        self.body = self.body.replace("SYN-123", "OTHER")
        with patch.object(self.graph, "request", side_effect=AssertionError):
            self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)

    def test_account_pdf_mismatch_held(self):
        self.use_table()
        self.parse.return_value = self.parse.return_value.replace("SYN-123", "OTHER")
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_two_distinct_rows_never_pick_the_first(self):
        self.use_table()
        self.body += " INVOICE NUMBER INVOICE DATE AMOUNT A-002 01/12/2026"
        self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)

    def test_one_header_multiple_rows_rejected_before_hash(self):
        self.use_table()
        self.body += " PO123 $5.00 A-002 01/13/2026 PO124 $6.00"
        with patch.object(type(self.reader), "attachment_hash", side_effect=AssertionError):
            self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)

    def test_repeated_preview_with_identical_single_row(self):
        self.use_table()
        self.body += " INVOICE NUMBER INVOICE DATE AMOUNT A-001 01/12/2026"
        self.assertEqual(self.run_window()["filed"], 1)

    def test_create_and_idempotent_repeat_and_resend(self):
        self.assertEqual(self.run_window()["filed"], 1)
        self.assertEqual(self.run_window()["reused"], 1)
        self.mid = "other"
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertEqual(self.graph.writes, ["folder", "upload"])
        self.assertEqual(self.graph.content, {"saved": PDF})
        self.assertEqual(sum(k.endswith("readback_verified") for k, _ in self.events), 2)
        self.assertNotIn("synthetic", repr(self.events))
        self.assertTrue(self.state.verify_event_chain())

    def test_previous_filename(self):
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/other.pdf", "legacy", "folder", PDF)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertFalse(self.graph.writes)

    def test_different_pdf_encoding_with_same_invoice_text_reuses_existing(self):
        archived = b"%PDF-1.7\nre-exported\n%%EOF"
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/unrelated-name.pdf", "legacy", "folder", archived)
        self.parse.side_effect = lambda data, **_: TEXT + "\nItem: monthly service\nTotal: $15.00"

        self.assertEqual(self.run_window()["reused"], 1)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertFalse(self.graph.writes)
        stored = self.state.db.execute(
            "SELECT metadata_json FROM financial_statement_events WHERE event_type='invoice_verified'"
        ).fetchone()
        receipt = json.loads(stored[0])
        self.assertEqual(receipt["sha256"], sha256(PDF).hexdigest())
        self.assertEqual(receipt["stored_sha256"], sha256(archived).hexdigest())

    def test_same_invoice_number_with_different_details_is_held(self):
        archived = b"%PDF-1.7\ndifferent\n%%EOF"
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/old-name.pdf", "legacy", "folder", archived)
        self.parse.side_effect = lambda data, **_: TEXT + (
            "\nItem: service\nTotal: $20.00" if data == archived else "\nItem: service\nTotal: $15.00")

        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_matching_items_with_a_different_invoice_number_are_not_duplicates(self):
        archived = b"%PDF-1.7\nother-invoice\n%%EOF"
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/old-name.pdf", "legacy", "folder", archived)
        self.parse.side_effect = lambda data, **_: (
            TEXT.replace("A-001", "A-002") if data == archived else TEXT
        ) + "\nItem: monthly service\nTotal: $15.00"

        self.assertEqual(self.run_window()["filed"], 1)
        self.assertEqual(self.graph.writes, ["upload"])

    def test_unreadable_existing_pdf_does_not_allow_a_duplicate_upload(self):
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/unknown-name.pdf", "legacy", "folder", b"unreadable")
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_collision_preserves_existing(self):
        self.graph.add(PATH, "folder", "year")
        self.graph.add(PATH + "/invoice_A-001.pdf", "legacy", "folder", b"other")
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_ambiguous_response_and_concurrent_folder(self):
        self.graph.race = self.graph.lost = True
        self.assertEqual(self.run_window()["filed"], 1)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertEqual(self.graph.writes, ["upload"])

    def test_unverified_readback(self):
        self.graph.corrupt = True
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(any(k.endswith("readback_verified") for k, _ in self.events))
        self.graph.corrupt = False
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertEqual(self.graph.writes.count("upload"), 1)

    def test_policy_drift(self):
        self.cfg["invoice_filing"]["drive_id"] = "other"
        with self.assertRaises(PermissionError):
            self.run_window()
        self.assertFalse(self.plans)

    def test_incomplete(self):
        self.complete = False
        with self.assertRaises(RuntimeError):
            self.run_window()
        self.assertFalse(self.plans)

    def test_no_runtime_binding(self):
        self.worker.invoice_filing = None
        with self.assertRaises(PermissionError):
            self.run_window()
        self.assertFalse(self.graph.writes)

    def test_incomplete_attachment_list(self):
        def paged(capability, args):
            response = self.read(capability, args)
            if capability.endswith("attachment.search"):
                response["evidence"]["data"]["has_more"] = True
            return response
        self.worker.reads.execute = paged
        self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)

    def test_conflicting_versions_are_both_held(self):
        def conflicting(capability, args):
            response = self.read(capability, args)
            result = response["evidence"]["data"]
            if capability.endswith("message.search"):
                result["items"].append(dict(result["items"][0], id="other"))
            elif capability.endswith("attachment.hash.read") and args["message_id"] == "other":
                result["sha256"] = "e" * 64
            return response
        self.worker.reads.execute = conflicting
        self.assertEqual(self.run_window()["review"], 2)
        self.assertFalse(self.graph.writes)
        self.assertFalse(self.plans)

    def _assert_conflicting_message_ids(self, reverse):
        def conflicting(capability, args):
            response = self.read(capability, args)
            result = response["evidence"]["data"]
            if capability.endswith("message.search"):
                result["items"][0]["internet_message_id"] = "<same@example.invalid>"
                result["items"].append(dict(result["items"][0], id="other"))
                if reverse:
                    result["items"].reverse()
            elif capability.endswith("attachment.hash.read") and args["message_id"] == "other":
                result["sha256"] = "e" * 64
            return response
        self.worker.reads.execute = conflicting
        self.assertEqual(self.run_window()["review"], 2)
        self.assertFalse(self.graph.writes)
        self.assertFalse(self.plans)

    def test_same_internet_id_neither_copy_filed(self):
        self._assert_conflicting_message_ids(False)

    def test_same_internet_id_neither_copy_filed_reversed(self):
        self._assert_conflicting_message_ids(True)

    def test_missing_receipt_cannot_be_counted(self):
        self.filer.actions.execute = lambda scope, cap, plan: {"data": dict(plan, result="filed")}
        with self.assertRaisesRegex(PermissionError, "receipt"):
            self.run_window()
        self.assertFalse(self.graph.writes)

    def test_malformed_or_cross_folder_page(self):
        for page in ({"value": [None]}, {"value": [], "@odata.nextLink":
                         "https://graph.microsoft.com/v1.0/drives/other/items/year/children?$skip=1"}):
            with patch.object(self.graph, "request", return_value=page) as request:
                with self.assertRaises(ConnectorTransportError):
                    self.filer.files.list_children(tenant_id="tenant", drive_id="drive", item_id="year")
                self.assertEqual(request.call_count, 1)

    def test_no_new_folder_for_file_in_year_root(self):
        self.graph.add("Invoices/2026/old_A-001.pdf", "old", "year", PDF)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertFalse(self.graph.writes)

    def test_identical_file_elsewhere_in_invoice_archive_is_not_filed_again(self):
        self.graph.add("Invoices/2024", "older", "invoice-root-id-123456")
        self.graph.add("Invoices/2024/other-name.pdf", "already-filed", "older", PDF)
        self.assertEqual(self.run_window()["reused"], 1)
        self.assertFalse(self.graph.writes)

    def test_global_duplicate_holds_before_any_sharepoint_write(self):
        self.cfg["invoice_filing"]["require_sharepoint_duplicate_check"] = True
        self.approve_fixture()
        checker = SimpleNamespace(check_bytes=lambda data: SimpleNamespace(
            status="duplicate", item=("other-site", "other-drive", "already-filed")))
        self.worker.invoice_filing = replace(self.filer, document_duplicate_checker=checker,
            attachment_verifier=SimpleNamespace(verify=lambda **kw: True))
        result = self.run_window()
        self.assertEqual(result["duplicate"], 1)
        self.assertEqual(result["filed"], 0)
        self.assertFalse(self.graph.writes)
        self.assertTrue(self.state.verify_event_chain())

    def test_incomplete_global_duplicate_check_never_files(self):
        self.cfg["invoice_filing"]["require_sharepoint_duplicate_check"] = True
        self.approve_fixture()
        self.worker.invoice_filing = replace(
            self.filer, document_duplicate_checker=SimpleNamespace(
                check_bytes=lambda data: SimpleNamespace(status="incomplete", item=None)),
            attachment_verifier=SimpleNamespace(verify=lambda **kw: True))
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_missing_microsoft_attachment_evidence_never_files(self):
        self.cfg["invoice_filing"]["require_sharepoint_duplicate_check"] = True
        self.approve_fixture()
        checker = SimpleNamespace(check_bytes=lambda data: SimpleNamespace(status="not_found"))
        self.worker.invoice_filing = replace(self.filer, document_duplicate_checker=checker)
        result = self.run_window()
        self.assertEqual(result["review"], 1)
        self.assertEqual(result["exceptions"][0]["reason"], "source_authentication_unverified")
        self.assertFalse(self.graph.writes)

    def test_disabled(self):
        self.cfg["invoice_filing"]["enabled"] = False
        self.assertIsNone(self.run_window())
        self.assertFalse(self.plans)

    def test_observe_authority_cannot_transfer(self):
        self.run_window()
        self.graph.writes.clear()
        with self.assertRaises(PermissionError):
            self.filer.prepare_governed_execution(ConnectorRequest(self.context, self.plans[0]))
        with self.assertRaises(PermissionError):
            self.filer.execute(ConnectorRequest(self.context, self.plans[0]))
        self.assertFalse(self.graph.writes)

    def test_changed_action_rejected(self):
        self.run_window()
        self.graph.writes.clear()
        ctx = replace(self.context, mode="execute", capability=self.filer.capability, policy_ids=("reviewed",))
        plan = self.plans[0]
        prepared = self.filer.prepare_governed_execution(ConnectorRequest(ctx, plan))
        with self.assertRaises(PermissionError):
            self.filer.prepare_governed_execution(ConnectorRequest(ctx, dict(plan, destination="elsewhere")))
        with self.assertRaises(PermissionError):
            self.filer.execute_governed_execution(replace(prepared, normalized_path="/other"))
        self.cfg["invoice_filing"]["enabled"] = False
        self.path.write_text(json.dumps(self.cfg))
        with self.assertRaises(PermissionError):
            self.filer.execute_governed_execution(prepared)
        self.assertFalse(self.graph.writes)

    def test_denied(self):
        self.filer.actions.execute = MagicMock(side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            self.run_window()
        self.assertFalse(self.graph.writes)

    def test_bad_scope(self):
        self.worker.invoice_filing = replace(self.filer, mail=replace(self.mail, approved_mailboxes=frozenset()))
        with self.assertRaises(ConnectorAuthorizationError):
            self.run_window()
        self.assertFalse(self.graph.writes)

    def test_sender_and_multiple_attachments(self):
        self.sender = "unknown@example.invalid"
        with patch.object(type(self.reader), "attachment_hash", side_effect=AssertionError):
            self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)
        self.mid, self.sender, self.count = "second", "billing@example.invalid", 2
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.plans)

    def test_private_or_ambiguous(self):
        self.body = self.body.replace("Example Owner", "Private Individual")
        self.assertEqual(self.run_window()["filed"], 0)
        self.assertFalse(self.plans)
        self.assertNotIn("Private Individual", str(list(self.state.db.iterdump())))

    def test_mismatch_or_ambiguous_pdf(self):
        for text in ("", TEXT.replace("A-001", "A-002"), TEXT + "\nBill To: Personal",
                     TEXT + "\nCredit Memo", TEXT.replace("Example Owner", "Other")):
            self.parse.return_value = text
            self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_exclusion_and_unsafe_folder(self):
        for folder in ("Xcitium", "../escape", "folder%2Fbad", "con", "name."):
            self.cfg["vendor_mappings"][0]["folder_name"] = folder
            self.approve_fixture()
            self.worker.invoice_filing = self.filer
            self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_misdirected_upload(self):
        self.graph.upload_host = "example.sharepoint.com.evil.invalid"
        with self.assertRaises(ConnectorTransportError):
            self.run_window()
        self.assertNotIn("upload", self.graph.writes)

    def test_no_audit_no_create(self):
        self.worker.invoice_filing = replace(self.filer, audit=MagicMock())
        self.worker.invoice_filing.audit.append.side_effect = RuntimeError("audit unavailable")
        with self.assertRaises(RuntimeError):
            self.run_window()
        self.assertFalse(self.graph.writes)

    def test_changed_file_is_never_recreated(self):
        self.run_window()
        del self.graph.items[PATH + "/" + FILE]
        self.assertEqual(self.run_window()["review"], 1)
        self.assertEqual(self.graph.writes, ["folder", "upload"])

    def test_wrong_folder(self):
        self.graph.items["Invoices/2026"]["parentReference"]["driveId"] = "unrelated"
        self.assertEqual(self.run_window()["review"], 1)
        self.assertFalse(self.graph.writes)

    def test_binary_transport(self):
        client = UrlLibJsonHttpTransport()
        with patch("connectors.core.http_transport.build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.status, response.headers = 201, {}
            response.read.return_value = b'{"id":"created"}'
            kw = {"method": "PUT", "url": "https://example.sharepoint.com/upload",
                  "headers": {}, "binary_body": PDF}
            self.assertEqual(client.request(**kw), {"id": "created"})
            self.assertEqual(build.return_value.open.call_args.args[0].data, PDF)
            response.status = 200
            with self.assertRaises(ConnectorTransportError):
                client.request(**kw)
            with self.assertRaises(ValueError):
                client.request(**kw, json={})


TENANT = "00000000-0000-4000-8000-000000000001"
SUBJECT = "jason-test-finance"


def ingress_headers():
    return [
        {"name": "Authentication-Results", "value":
            "spf=pass; dkim=pass (signature was verified) header.d=example.invalid; "
            "dmarc=pass action=none header.from=example.invalid; compauth=pass reason=100"},
        {"name": "Received", "value": "from mx.example.invalid by edge.mail.protection.outlook.com with ESMTP"},
        {"name": "X-MS-Exchange-Organization-AuthSource", "value": "edge.mail.protection.outlook.com"},
        {"name": "X-MS-Exchange-Organization-AuthAs", "value": "Anonymous"},
        {"name": "X-MS-Exchange-Organization-MessageDirectionality", "value": "Incoming"},
    ]


class SenderTests(unittest.TestCase):
    def test_external_routing_and_domain_proof(self):
        from connectors.microsoft_graph.mailbox_reader import _exchange_sender_verified
        def verify(rows):
            message = dict(sender={"emailAddress": {"address": "billing@example.invalid"}},
                           isDraft=False, internetMessageHeaders=rows)
            return _exchange_sender_verified(message, "billing@example.invalid")
        h = ingress_headers()
        self.assertTrue(verify(h))
        for rows in ([], [h[0]], h[1:], h+[h[0]], [h[1],h[0],*h[2:]], h[:-1],
                     [*h[:2], dict(h[2], value="arbitrary.invalid"), *h[3:]]):
            self.assertFalse(verify(rows))
        for bad in ("dkim", "dmarc", "compauth", "header.d", "header.from"):
            verdict = h[0]["value"].replace(bad+"=", bad+"=bad.")
            self.assertFalse(verify([dict(h[0], value=verdict), *h[1:]]))


class ScheduledGraph(Graph):
    """Only the HTTP layer and token acquisition are simulated for Graph."""
    def access_token_for_tenant(self, *, microsoft_tenant_id):
        assert microsoft_tenant_id == TENANT
        return "fake"

    def request(self, *, method, url, headers, **kw):
        if "/users/" in url:
            mailbox = unquote(url.split("/users/")[1].split("/")[0])
            assert method == "GET" and mailbox in getattr(self, "mailboxes", [MAIL])
            if url.endswith("/messages") and hasattr(self, "searched"):
                self.searched.append(mailbox)
                if mailbox == getattr(self, "failed_mailbox", None):
                    raise PermissionError("mailbox unavailable")
                if mailbox not in self.with_invoice:
                    return {"value": []}
            if mailbox == getattr(self, "changed_mailbox", None):
                self.attachment = PDF.replace(b"synthetic", b"different")
            assert headers["Authorization"] == "Bearer fake"
            message = {"id": "message", "subject": "Invoice", "hasAttachments": True,
                       "receivedDateTime": "2026-12-14T14:00:00Z",
                       "from": {"emailAddress": {"address": "billing@example.invalid"}}}
            if url.endswith("/messages"):
                assert kw["params"]["$filter"].replace("Z", "+00:00") == (
                    "receivedDateTime ge 2026-12-14T05:00:00+00:00 and "
                    "receivedDateTime lt 2026-12-15T05:00:00+00:00")
                return {"value": [message]}
            if url.endswith("/message"):
                assert "internetMessageHeaders" in kw["params"]["$select"]
                return dict(message, body={"contentType": "text", "content": getattr(self, "message_body", TEXT)},
                            toRecipients=[{"emailAddress": {"address": mailbox}}], ccRecipients=[],
                            internetMessageId=getattr(self, "internet_id", None),
                            isDraft=False, sender=message["from"],
                            internetMessageHeaders=getattr(self, "transport_headers", ingress_headers()))
            if url.endswith("/message/attachments"):
                return {"value": [{"id": "a1", "name": "original.pdf", "isInline": False,
                                    "@odata.type": "#microsoft.graph.fileAttachment", "contentType": "application/pdf",
                                    "size": len(self.attachment) + 8}]}
        return super().request(method=method, url=url, headers=headers, **kw)


class ScheduledInvoiceTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone, timedelta
        import os
        from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore
        from kernel.client_boundaries import SQLiteClientBoundaryStore, SQLiteClientBoundaryRepository
        from kernel.client_boundaries.contracts import ClientBoundary, BoundaryStatus
        from kernel.identity_authority import (
            AuthorityGrant, IdentityRecord, PermissionMode, SQLiteIdentityAuthorityStore,
            SQLiteIdentityRepository, SQLiteAuthorityGrantRepository,
        )
        from orchestrator.provider_read_capability_catalog import MICROSOFT_GRAPH_MAIL_CAPABILITIES
        from jason_runtime import financial_invoice_runtime as runtime, provider_reads as providers
        from jason_runtime.provider_read_activation import PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CATALOG_PROFILE
        from test_composition import _settings

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        now = datetime.now(timezone.utc)
        self.settings = replace(_settings(root), autonomy_promotion_db=root / "promotions.db",
            autonomy_worker_db=root / "worker.db", autonomy_targeted_wake_db=root / "wake.db")
        self.graph = ScheduledGraph()
        self.state = SQLiteFinancialStatementState(root / "audit.db")
        self.addCleanup(self.state.db.close)
        self.policy = config()
        self.policy["daily_scan"] = {"timezone": "America/New_York", "hour": 17}
        self.policy["service_identity"].update(subject_id=SUBJECT, microsoft_tenant_id=TENANT)
        self.path = root / "policy.json"
        boundary_db = root / "writer.db"
        store = SQLiteClientBoundaryStore(boundary_db)
        self.boundaries = SQLiteClientBoundaryRepository(store)
        self.addCleanup(store.close)
        self.boundary = ClientBoundary(
            "binding", "internal", "microsoft_sharepoint", TENANT, "example.invalid",
            "sharepoint-write", "application", BoundaryStatus.VALIDATED, "consent", now,
            consented_at=now, validated_at=now, service_principal_id="writer",
            external_scope_ids=("accounting-site",))
        self.boundaries.add(self.boundary)
        writer = {"enabled": False, "tenant_id": TENANT, "drive_id": "drive",
                  "root_path": "Bank Checking Accounts Register", "run_hour": 17,
                  "timezone": "America/New_York", "openbao_url": self.settings.openbao_url,
                  "role_id_path": str(root / "role"), "secret_id_path": str(root / "secret"),
                  "boundary_snapshot": str(boundary_db)}
        for key in ("role_id_path", "secret_id_path"):
            Path(writer[key]).touch()
        self.writer = root / "writer.json"
        self.writer.write_text(json.dumps(writer))
        self.policy["invoice_filing"].update(site_id="accounting-site", writer_application_id="application")
        self.policy["invoice_filing"]["writer_config_sha256"] = sha256(
            self.state._canonical_event_bytes(writer)).hexdigest()
        self.path.write_text(json.dumps(self.policy))
        self.promotions = SQLitePlaybookAutonomyApprovalStore(root / "promotions.db")
        self.addCleanup(self.promotions.close)
        digest = sha256(self.state._canonical_event_bytes(self.policy)).hexdigest()
        self.approval = self.promotions.new(
            playbook_id="financial_invoice_filing", playbook_version="1.0",
            policy_id="invoice-filing:" + digest, allowed_capabilities=[InvoiceFiling.capability],
            approved_by="fixture-owner", expires_at=now + timedelta(hours=1))
        self.promotions.put(self.approval)
        self.enterContext(patch.dict(os.environ, {
            "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH": str(self.path),
            "JASON_FINANCIAL_STATEMENT_STATE_DB": str(root / "audit.db"),
            "JASON_PROVIDER_READ_ACTIVATION_PROFILE": PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CATALOG_PROFILE,
            "JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES": MAIL}))
        self.enterContext(patch.object(UrlLibJsonHttpTransport, "request", self.graph.request))
        self.enterContext(patch.object(UrlLibJsonHttpTransport, "request_bytes", self.graph.request_bytes))
        self.enterContext(patch.object(runtime, "CONFIG", self.writer))
        self.pdf_available = self.enterContext(patch.object(runtime, "find_spec", return_value=object()))
        self.enterContext(patch("jason_runtime.financial_invoice_filing.extract_pdf_text", return_value=TEXT))
        self.enterContext(patch("connectors.microsoft_graph.token.MsalCertificateTokenProvider.acquire_for_client",
            return_value=SimpleNamespace(application_id="application", tenant_id=TENANT, access_token="fake")))
        binding = SimpleNamespace(jason_identity_id=SUBJECT, status="active", client_id="internal",
                                  microsoft_object_id="object", microsoft_tenant_id=TENANT)
        bindings = SimpleNamespace(find_active_by_jason_identity=lambda **kw: binding)
        self.enterContext(patch.object(providers, "runtime_principal_bindings_from_env", return_value=bindings))
        self.enterContext(patch.object(providers, "runtime_microsoft_directory_from_env", return_value=MagicMock()))
        self.enterContext(patch.object(providers, "runtime_microsoft_mail_from_env",
            return_value=SimpleNamespace(reader=MicrosoftGraphMailboxReader(self.graph, self.graph))))
        identities = SQLiteIdentityAuthorityStore(self.settings.authority_db)
        self.addCleanup(identities.close)
        self.grants = SQLiteAuthorityGrantRepository(identities)
        service = SQLiteIdentityRepository(identities)
        service.put(IdentityRecord(SUBJECT, "service", "aot"))
        for name in (*(MICROSOFT_GRAPH_MAIL_CAPABILITIES - {"communication.mail.attachment.document.facts.read"}), InvoiceFiling.capability):
            write = name == InvoiceFiling.capability
            self.grants.put(AuthorityGrant(grant_id=name, subject_id=SUBJECT, capability=name,
                organization_id="aot", client_id="internal", approval_required=write,
                permission=PermissionMode.EXECUTE if write else PermissionMode.OBSERVE))
        self.clock = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)

    def worker(self):
        from jason_runtime.composition import build_runtime_application
        from jason_runtime.maintenance_process import auxiliary_maintenance_runtime_settings
        self.path.write_text(json.dumps(self.policy))
        self.app = build_runtime_application(
            auxiliary_maintenance_runtime_settings(self.settings), maintenance_profile="auxiliary")
        worker, = [s for s in self.app.maintenance.services
                   if isinstance(s, FinancialDocumentDiscoveryMaintenance)]
        self.addCleanup(worker.state.db.close)
        worker.now = lambda: self.clock
        if worker.invoice_filing:
            self.addCleanup(worker.invoice_filing.actions.promotion_store.close)
            self.addCleanup(worker.invoice_filing.files.tokens.boundaries._store.close)
        return worker

    def assert_inactive(self):
        self.assertIsNone(self.worker().invoice_filing)
        self.assertNotIn(InvoiceFiling.capability, {c.capability_name for c in self.app.capabilities.list_all()})
        self.assertNotIn(InvoiceFiling.capability, self.app.governed_orchestrator._invoker.registered_capabilities())
        self.assertFalse(self.graph.writes)

    def use_mailboxes(self, count=19):
        import os
        boxes = [f"billing{n:02d}@example.invalid" for n in range(count)]
        self.graph.mailboxes, self.graph.searched = boxes, []
        self.graph.with_invoice = (boxes[0], boxes[-1])
        self.policy["approved_mailboxes"] = boxes
        service = self.policy["service_identity"]
        del service["mailbox"]
        service["approved_mailboxes_sha256"] = sha256("\n".join(boxes).encode()).hexdigest()
        digest = sha256(self.state._canonical_event_bytes(self.policy)).hexdigest()
        self.promotions.put(replace(self.approval, approval_id="test-mailboxes",
                                    policy_id="invoice-filing:" + digest))
        os.environ["JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES"] = ",".join(boxes)
        return boxes

    def test_matching_from_without_transport_proof_cannot_file(self):
        self.graph.transport_headers = []
        with patch.object(self.graph, "request_bytes", side_effect=AssertionError):
            result = self.worker().run_once(**WINDOW)
        self.assertEqual(result["verified_business"], 0)
        self.assertFalse(self.graph.writes)

    def arc_window(self):
        from test_microsoft_arc import MSGID, example, keypair
        key, trust = keypair()
        self.policy["service_identity"]["microsoft_arc"] = trust
        self.graph.internet_id = MSGID
        self.graph.transport_headers = example(key)
        return self.use_mailboxes()

    def test_verified_arc_uses_existing_19_mailbox_filing_path(self):
        boxes = self.arc_window()
        result = self.worker().run_once(**WINDOW)
        self.assertEqual(self.graph.searched, boxes)
        self.assertEqual(result["complete_window_summaries"], 19)
        self.assertEqual(result["invoice_filing"]["filed"], 1)
        self.assertEqual(result["invoice_filing"]["reused"], 1)
        self.assertEqual(self.graph.writes, ["folder", "upload"])
        self.assertEqual(self.graph.content, {"saved": PDF})
        self.assertTrue(self.state.verify_event_chain())

    def test_bad_arc_stops_before_attachment_bytes_and_writes(self):
        boxes = self.arc_window()
        self.graph.transport_headers[1]["value"] += "AAAA"
        with patch.object(self.graph, "request_bytes", side_effect=AssertionError):
            result = self.worker().run_once(**WINDOW)
        self.assertEqual(self.graph.searched, boxes)
        self.assertEqual(result["verified_business"], 0)
        self.assertFalse(self.graph.writes)

    def test_changing_arc_trust_invalidates_promotion(self):
        self.arc_window()
        self.policy["service_identity"]["microsoft_arc"]["trusted_sealers"] = ["other.invalid"]
        self.assert_inactive()

    def test_every_approved_mailbox_and_only_one_upload(self):
        boxes = self.use_mailboxes()
        result = self.worker().run_once(**WINDOW)
        self.assertEqual(self.graph.searched, boxes)
        self.assertEqual(result["complete_window_summaries"], 19)
        self.assertEqual(result["invoice_filing"]["filed"], 1)
        self.assertEqual(result["invoice_filing"]["reused"], 1)
        self.assertEqual(self.graph.writes, ["folder", "upload"])

    def test_one_unavailable_mailbox_does_not_hide_others_or_allow_uploads(self):
        boxes = self.use_mailboxes(3)
        self.graph.failed_mailbox = boxes[1]
        with self.assertRaises(PermissionError):
            self.worker().tick()
        self.assertEqual(self.graph.searched, boxes)
        self.assertFalse(self.graph.writes)

    def test_conflicting_copies_in_two_mailboxes_require_review_before_upload(self):
        boxes = self.use_mailboxes(2)
        self.graph.changed_mailbox = boxes[1]
        result = self.worker().run_once(**WINDOW)
        self.assertEqual(result["invoice_filing"]["review"], 2)
        self.assertFalse(self.graph.writes)

    def test_mailbox_digest_and_graph_scope_must_both_match(self):
        import os
        from jason_runtime.provider_reads import runtime_finance_mail_service_scopes_from_env
        boxes = self.use_mailboxes(2)
        self.path.write_text(json.dumps(self.policy))
        os.environ["JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES"] = boxes[0]
        with self.assertRaises(ValueError):
            runtime_finance_mail_service_scopes_from_env()
        boxes.append("elsewhere@example.invalid")
        os.environ["JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES"] = ",".join(boxes)
        self.path.write_text(json.dumps(self.policy))
        with self.assertRaises(ValueError):
            runtime_finance_mail_service_scopes_from_env()

    def test_attachment_identification_through_real_authority_resolution_and_runtime(self):
        import pytest
        pytest.importorskip("pypdf")
        from kernel.identity_authority import AuthorityGrant, PermissionMode
        from test_financial_document_discovery import _synthetic_pdf
        self.policy["attachment_identification"] = {
            "enabled": True, "mailboxes": [MAIL], "invoice_keywords": ["invoice"]}
        self.policy["invoice_filing"]["enabled"] = False
        self.graph.message_body = "Please see attached."
        self.graph.attachment = _synthetic_pdf(TEXT.splitlines() + ["PRIVATE DETAILS"])
        capability = "communication.mail.attachment.document.facts.read"
        args = {"mailbox": MAIL, "message_id": "message", "attachment_id": "a1"}
        worker = self.worker()
        # An activated catalog and existing hashes do not grant content inspection.
        from autonomous_remediation.autonomous_principal import AutonomousAuthorityError
        with patch.object(self.graph, "request_bytes", side_effect=AssertionError), self.assertRaisesRegex(AutonomousAuthorityError, "NO_MATCHING_AUTHORITY_GRANT"):
            worker.reads.execute(capability, args)
        self.grants.put(AuthorityGrant(grant_id=capability, subject_id=SUBJECT, capability=capability,
            organization_id="aot", client_id="internal", approval_required=False, permission=PermissionMode.OBSERVE))
        worker = self.worker()
        verified = worker.reads.execute(capability, args)
        self.assertEqual(verified["status"], "succeeded", (verified["stage"], verified["reason_codes"]))
        facts = verified["evidence"]["data"]
        self.assertEqual(facts["document_facts"]["invoice_number"], "A-001")
        self.assertEqual(facts["sha256"], sha256(self.graph.attachment).hexdigest())
        self.assertNotIn("PRIVATE DETAILS", json.dumps(verified))
        self.assertFalse(facts["content_exposed"])
        result = worker.run_once(**WINDOW)
        self.assertEqual(result["verified_business"], 1)
        self.assertFalse(self.graph.writes)
        self.assertTrue(self.state.verify_event_chain())

    def test_tick_through_authority_resolution_and_readback(self):
        from datetime import timedelta
        worker = self.worker()
        self.assertIsNotNone(worker.invoice_filing)
        self.assertIs(worker.invoice_filing.actions.orchestrator, self.app.governed_orchestrator)
        self.assertIsNone(worker.reads.request_factory.promotion_store)
        self.clock -= timedelta(seconds=1)
        self.assertFalse(worker.tick())
        self.clock += timedelta(seconds=1)
        self.assertTrue(worker.tick())
        self.assertFalse(worker.tick())
        # A restarted auxiliary process has no in-memory daily checkpoint.
        # Reopen the same durable ledger, authority and finance audit.
        self.assertTrue(self.worker().tick())
        self.assertEqual(self.graph.writes, ["folder", "upload"])
        self.assertEqual(self.graph.content, {"saved": PDF})
        self.assertTrue(self.state.verify_event_chain())
        self.assertEqual(self.state.db.execute(
            "SELECT count(*) FROM financial_statement_events WHERE event_type='invoice_verified'").fetchone()[0], 1)

    def test_absent_config_does_not_register_or_load_writer(self):
        self.policy.pop("invoice_filing")
        self.writer.unlink()
        self.assert_inactive()

    def test_no_promotion_file_never_provisions_a_new_store(self):
        path = self.promotions.path.with_name("absent.db")
        self.settings = replace(self.settings, autonomy_promotion_db=path)
        self.assert_inactive()
        self.assertFalse(path.exists())

    def test_promotion_is_pinned_to_every_policy_field(self):
        self.policy["vendor_mappings"][0]["billing_senders"] = ["different@example.invalid"]
        self.assert_inactive()

    def test_writer_config_and_profile_must_match(self):
        original = self.writer.read_text()
        self.writer.write_text(original.replace('"drive"', '"other"'))
        self.assert_inactive()

    def test_reader_profile_cannot_replace_the_dedicated_writer(self):
        self.boundaries.replace(replace(self.boundary, profile="sharepoint-read"))
        self.assert_inactive()

    def test_same_writer_for_another_site_fails_closed(self):
        self.boundaries.replace(replace(self.boundary, external_scope_ids=("other-site",)))
        self.assert_inactive()

    def test_missing_pdf_reader_cannot_consume_approval(self):
        self.pdf_available.return_value = None
        self.assert_inactive()

    def test_revocation_reaches_the_bound_worker(self):
        from jason_runtime.autonomy_worker_runtime import OperationalAutonomyError
        worker = self.worker()
        self.promotions.revoke(self.approval.approval_id, revoked_by="fixture-owner")
        with self.assertRaises(OperationalAutonomyError):
            worker.tick()
        self.assertFalse(self.graph.writes)

    def test_missing_execute_grant_stops_before_sharepoint(self):
        worker = self.worker()
        self.grants.revoke(InvoiceFiling.capability)
        with self.assertRaises(PermissionError):
            worker.tick()
        self.assertFalse(self.graph.writes)

    def test_missing_observe_grant_stops_before_filing(self):
        worker = self.worker()
        self.grants.revoke("communication.mail.attachment.hash.read")
        with self.assertRaises(PermissionError):
            worker.tick()
        self.assertFalse(self.graph.writes)
