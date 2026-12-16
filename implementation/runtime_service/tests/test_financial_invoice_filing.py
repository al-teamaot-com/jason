"""No provider, mailbox, or live database. Exercise the existing worker and real connectors."""
from base64 import b64encode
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
        if "/attachments/" in url:
            assert method == "GET" and url.endswith("/attachments/a1")
            return {"id": "a1", "name": "original.pdf", "@odata.type": "#microsoft.graph.fileAttachment",
                    "size": len(self.attachment), "isInline": False,
                    "contentBytes": b64encode(self.attachment).decode()}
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
        assert method == "GET" and url.endswith("/content")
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
                                   digest, SimpleNamespace(execute=self.execute), "approved-test-scope",
                                   SimpleNamespace(append=lambda *v: self.events.append(v)), self.path, self.state)

    def execute(self, scope, capability, plan):
        # Simulate the approved action port, exercise the real shared invoker,
        # plan digest, re-preparation, and provider response projection.
        assert scope == "approved-test-scope" and capability == "documentation.invoice.file"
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
            result = {"item": {"id": args["message_id"], "body": self.body}}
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
        self.assertEqual(self.run_window()["review"], 1)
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
        ctx = replace(self.context, mode="execute", capability=self.filer.capability)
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
        self.assertEqual(self.run_window()["review"], 1)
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
