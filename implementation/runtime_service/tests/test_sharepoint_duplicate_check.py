"""Synthetic tests of the existing governed SharePoint read boundary."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256

from jason_runtime.sharepoint_duplicate_check import GovernedSharePointDuplicateCheck, TeamsDocumentDuplicateGate
from types import SimpleNamespace
import pytest

NOW = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
STAMP = (NOW - timedelta(minutes=1)).isoformat()


class Registry:
    def __init__(self):
        self.rows = [{"site_id": "site-a", "enabled": 1, "last_seen": STAMP, "revision": 1},
                     {"site_id": "site-b", "enabled": 1, "last_seen": STAMP, "revision": 1}]
        self.run = {"at": STAMP, "success": 1, "sites_seen": 2, "error": None}

    def sites(self):
        return [dict(row) for row in self.rows]

    def last_discovery(self):
        return dict(self.run)


class Reads:
    def __init__(self):
        self.calls = []
        self.file = b"synthetic-purchase-order"
        self.deny = None
        self.continuation = False

    def execute(self, capability, args):
        self.calls.append((capability, dict(args)))
        if capability == self.deny:
            raise PermissionError("no test grant")
        site = args["site_id"]
        if capability == "knowledge.library.search":
            data = {"site_id": site, "items": [{"id": site + "-drive", "driveType": "documentLibrary"}], "count": 1}
        elif capability == "knowledge.document.search":
            items = ([{"id": "file", "name": "renamed.docx", "file": {}, "size": len(self.file)}]
                     if site == "site-b" else [])
            data = {"site_id": site, "drive_id": args["drive_id"], "items": items, "count": len(items)}
            if self.continuation:
                data["next_page_cursor"] = "another-page"
        else:
            data = {"site_id": site, "drive_id": args["drive_id"], "item_id": args["item_id"],
                    "byte_length": len(self.file), "sha256": sha256(self.file).hexdigest()}
        return {"status": "succeeded", "evidence": {"data": data}}


def checker(registry=None, reads=None):
    return GovernedSharePointDuplicateCheck(
        registry or Registry(), reads or Reads(), max_discovery_age_seconds=3600,
        max_items=100, max_depth=10, now=lambda: NOW)


def test_finds_document_in_another_site_without_relying_on_filename():
    reads = Reads()
    result = checker(reads=reads).check_bytes(reads.file)
    assert result.status == "duplicate"
    assert result.item == ("site-b", "site-b-drive", "file")
    assert {cap for cap, _ in reads.calls} == {
        "knowledge.library.search", "knowledge.document.search", "knowledge.document.hash.read"}


def test_absence_requires_all_sites_and_fresh_complete_discovery():
    registry = Registry()
    reads = Reads()
    assert checker(registry, reads).check_bytes(b"new").status == "not_found"
    registry.rows[0]["enabled"] = 0
    assert checker(registry, reads).check_bytes(b"new").status == "incomplete"
    registry.rows[0]["enabled"] = 1
    registry.run["sites_seen"] = 3
    assert checker(registry, reads).check_bytes(b"new").status == "incomplete"
    registry.run["sites_seen"] = 2
    registry.run["at"] = (NOW - timedelta(hours=2)).isoformat()
    assert checker(registry, reads).check_bytes(b"new").status == "incomplete"


def test_denied_content_and_unread_pages_never_mean_new():
    reads = Reads()
    reads.deny = "knowledge.document.hash.read"
    assert checker(reads=reads).check_bytes(reads.file).status == "incomplete"
    reads.deny = None
    reads.continuation = True
    assert checker(reads=reads).check_bytes(b"new").status == "incomplete"


def test_site_policy_change_during_scan_prevents_a_negative():
    registry = Registry()
    reads = Reads()
    original = reads.execute
    def changing(capability, args):
        result = original(capability, args)
        if capability == "knowledge.document.search":
            registry.rows[0]["revision"] = 2
        return result
    reads.execute = changing
    assert checker(registry, reads).check_bytes(b"new").status == "incomplete"


def test_positive_in_enabled_site_can_stop_even_when_another_site_is_disabled():
    registry = Registry()
    registry.rows[0]["enabled"] = 0
    reads = Reads()
    assert checker(registry, reads).check_bytes(reads.file).status == "duplicate"


def test_teams_gate_checks_authenticated_aot_requester_before_search():
    reads = Reads()
    binding = SimpleNamespace(bind=lambda evidence: SimpleNamespace(organization_id="aot", client_id=None))
    gate = TeamsDocumentDuplicateGate(binding, checker(reads=reads))
    args = {"microsoft_tenant_id": "test-tenant", "microsoft_object_id": "test-user",
            "conversation_id": "test-chat", "message_id": "test-message",
            "document": {"sha256": sha256(reads.file).hexdigest(), "size": len(reads.file)}}
    assert gate.check(**args).status == "duplicate"
    bad = TeamsDocumentDuplicateGate(SimpleNamespace(bind=lambda evidence: None), checker(reads=Reads()))
    with pytest.raises(PermissionError):
        bad.check(**args)


def test_scoped_absence_searches_only_approved_enabled_sites():
    from dataclasses import replace
    registry, reads = Registry(), Reads()
    registry.rows[0]["enabled"] = 0
    scoped = replace(checker(registry, reads), approved_site_ids=frozenset({"site-b"}))
    assert scoped.check_bytes(b"not found").status == "not_found"
    assert scoped.check_bytes(reads.file).status == "duplicate"
    assert {args["site_id"] for _, args in reads.calls} == {"site-b"}
    registry.rows[1]["enabled"] = 0
    reads.calls.clear()
    assert scoped.check_bytes(b"not found").status == "incomplete"
    assert not reads.calls
    assert replace(scoped, approved_site_ids=frozenset({"never-discovered"})).check_bytes(b"new").status == "incomplete"
    registry.rows[1]["enabled"] = 1
    reads.continuation = True
    assert scoped.check_bytes(b"new").status == "incomplete"


def test_attachment_validation_uses_only_trusted_provider_fingerprint():
    from dataclasses import replace
    reads = Reads()
    reference = {"mailbox": "user@example.invalid", "message_id": "m", "attachment_id": "a"}
    data = dict(reference, content_exposed=False, sha256=sha256(reads.file).hexdigest(),
                size_bytes=len(reads.file),
                document_facts={"document_type": "invoice", "vendor_name": "Vendor",
                                "bill_to_legal_owner": "Business", "invoice_number": "INV-1",
                                "invoice_date": "2026-01-02"})
    def mail_read(capability, arguments):
        assert capability == "communication.mail.attachment.document.facts.read"
        assert arguments == reference
        return {"status": "succeeded", "stage": "completed", "capability": capability,
                "provider": "microsoft_graph",
                "evidence": {"provider": "microsoft_graph",
                             "provider_capability": "microsoft_graph.mail.attachment.document.facts.read",
                             "data": data}}
    scoped = replace(checker(reads=reads), approved_site_ids=frozenset({"site-b"}),
                     attachment_reads=SimpleNamespace(execute=mail_read))
    identified, result = scoped.check_mail_attachment(**reference)
    assert identified and result.status == "duplicate"
    data["content_exposed"] = True
    with pytest.raises(PermissionError):
        scoped.check_mail_attachment(**reference)
    data.clear()
    data.update(reference, content_exposed=False)
    identified, result = scoped.check_mail_attachment(**reference)
    assert not identified and result.status == "incomplete"
