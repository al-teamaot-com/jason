"""Recipient confirmation uses synthetic vendor and identity facts only."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import json

from connectors.src.jason_connectors.approval_requests import (
    ApprovalDecision, ApprovalRequestService, ApprovalResponse, InMemoryApprovalRequestRepository,
)
from jason_runtime.financial_vendor_review import RecipientApprovalAuthority, RecipientVendorReview, revalidate_vendor_source
from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration

NOW = datetime.now(timezone.utc).replace(microsecond=0)
POLICY_FILE = Path(__file__).resolve().parents[3] / "config/communications/teams-workflow-policy-v1.json"


def setup():
    email = "recipient@example.invalid"
    policy = {"enabled": True, "vendor_review": {"enabled": True},
              "approved_mailboxes": [email],
              "service_identity": {"subject_id": "service-mail", "microsoft_tenant_id": "tenant-test"},
              "invoice_filing": {"business_owners": ["Sample Company"], "excluded_vendors": []},
              "canonical_invoice": {"provider_readback_ref": "example-root"}}
    candidate = {"mailbox": email, "message_id": "message-1", "attachment_id": "attachment-1",
                 "sender": "billing@example.invalid", "vendor_name": "Example Vendor",
                 "bill_to_legal_owner": "Sample Company", "invoice_number": "TEST-42",
                 "invoice_date": "2026-01-01", "window_start": "2026-01-01T00:00:00Z",
                 "window_end": "2026-01-02T00:00:00Z"}
    binding = SimpleNamespace(status="active", client_id=None, microsoft_tenant_id="tenant-test",
                              microsoft_object_id="object-test", email_address=email,
                              jason_identity_id="person-recipient")
    bindings = SimpleNamespace(find_active_by_email=lambda **kw: binding,
                               find=lambda **kw: binding)
    identities = SimpleNamespace(get=lambda key: SimpleNamespace(
        identity_id=key, status="active", organization_id="aot", identity_type="human"))
    approvals = ApprovalRequestService(InMemoryApprovalRequestRepository(), RecipientApprovalAuthority(identities))
    raw = json.loads(POLICY_FILE.read_text()); raw["enabled"] = True
    configuration = SimpleNamespace(load=lambda: TeamsWorkflowConfiguration.parse(raw))
    calls = []
    review = RecipientVendorReview(approvals, SimpleNamespace(dispatch=lambda spec: calls.append(spec)),
                                   bindings, identities, configuration, lambda source, policy: True,
                                   clock=lambda: NOW)
    return review, policy, candidate, calls


def approve(review, request, decision=ApprovalDecision.APPROVE, who="person-recipient"):
    return review.approvals.accept_response(ApprovalResponse(
        approval_id=request.approval_id, organization_id="aot", approver_identity_id=who,
        decision=decision, decided_at=NOW, channel="microsoft_teams", channel_response_id="test-response",
        authentication_evidence_hash="f" * 64), now=NOW)


def test_original_recipient_must_approve_before_vendor_mapping_exists():
    review, policy, candidate, calls = setup()
    assert review.issue_candidates(policy=policy, candidates=(candidate,))["requested"] == 1
    request, = review.approvals.repository.list_all()
    assert request.authorized_approver_ids == ("person-recipient",)
    assert dict(request.presentation.facts)["Invoice"] == "TEST-42"
    assert len(calls) == 1
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy) is None
    approve(review, request)
    mapping = review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy)
    assert mapping["vendor_name"] == "Example Vendor"
    assert mapping["billing_senders"] == ["billing@example.invalid"]
    assert review.approved_mapping(facts=candidate, sender="other@example.invalid", policy=policy) is None
    assert review.issue_candidates(policy=policy, candidates=(candidate,))["already_requested"] == 1
    assert len(calls) == 1


def test_denied_changed_or_unverified_candidate_never_creates_a_vendor():
    review, policy, candidate, calls = setup()
    review.revalidate_source = lambda source, policy: False
    assert review.issue_candidates(policy=policy, candidates=(candidate,))["needs_review"] == 1
    assert not calls
    review.revalidate_source = lambda source, policy: True
    review.issue_candidates(policy=policy, candidates=(candidate,))
    request, = review.approvals.repository.list_all()
    approve(review, request, ApprovalDecision.DENY)
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy) is None


def test_changed_safety_scope_invalidates_existing_confirmation():
    review, policy, candidate, _ = setup()
    review.issue_candidates(policy=policy, candidates=(candidate,))
    request, = review.approvals.repository.list_all()
    approve(review, request)
    policy["canonical_invoice"]["provider_readback_ref"] = "different-root"
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy) is None


def test_revalidation_reads_original_recipient_and_exact_attachment():
    _, policy, candidate, _ = setup()
    item = {"id": candidate["message_id"], "sender": candidate["sender"], "sender_verified": True,
            "to_recipients": [candidate["mailbox"]], "cc_recipients": [],
            "body": "Vendor: Example Vendor\nBill To: Sample Company\nInvoice Number: TEST-42\nInvoice Date: 2026-01-01"}
    files = [{"id": candidate["attachment_id"], "name": "invoice.pdf", "is_inline": False}]
    def execute(capability, arguments):
        if capability == "communication.mail.attachment.hash.read":
            assert arguments == {k: candidate[k] for k in ("mailbox", "message_id", "attachment_id")} | {"max_bytes": 4 * 1024 * 1024}
            return {"status":"succeeded", "stage":"completed", "capability":capability,
                    "provider":"microsoft_graph", "evidence":{"provider":"microsoft_graph",
                    "provider_capability":"microsoft_graph.mail.attachment.hash.read",
                    "data":{**{k: candidate[k] for k in ("mailbox","message_id","attachment_id")},
                            "sha256":"a"*64,"size_bytes":123,"content_exposed":False}}}
        data = ({"mailbox": candidate["mailbox"], "item": item}
                if capability.endswith("message.read") else
                {"mailbox": candidate["mailbox"], "message_id": candidate["message_id"], "items": files})
        return {"status": "succeeded", "evidence": {"data": data}}
    reads = SimpleNamespace(execute=execute)
    from jason_runtime.autonomy_shadow_runtime import GovernedMailboxAttachmentVerifier
    verifier = GovernedMailboxAttachmentVerifier(reads)
    assert revalidate_vendor_source(reads, candidate, policy) is False
    assert revalidate_vendor_source(reads, candidate, policy, verifier) is True
    files[0]["id"] = "different-file"
    assert revalidate_vendor_source(reads, candidate, policy, verifier) is False
    files[0]["id"] = candidate["attachment_id"]
    item["to_recipients"] = ["different@example.invalid"]
    assert revalidate_vendor_source(reads, candidate, policy, verifier) is False


def test_attachment_review_is_bound_to_digest_and_remains_separate_from_filing():
    review, policy, candidate, calls = setup()
    policy["attachment_identification"] = {"enabled": True, "mailboxes": [candidate["mailbox"]],
                                           "invoice_keywords": ["invoice"]}
    policy["detection_rules"] = {"document_types": ["invoice"], "allowed_extensions": [".pdf"]}
    candidate["attachment_sha256"] = "a" * 64
    assert review.issue_candidates(policy=policy, candidates=(candidate,))["requested"] == 1
    request, = review.approvals.repository.list_all()
    assert request.metadata["attachment_sha256"] == "a" * 64
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy) is None
    approve(review, request)
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy)
    changed = dict(candidate, attachment_sha256="b" * 64)
    assert review.issue_candidates(policy=policy, candidates=(changed,))["requested"] == 1
    assert len(calls) == 2
    policy["attachment_identification"]["enabled"] = False
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy) is None
