"""Synthetic, signed Teams approval through the existing shared boundaries."""
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from connectors.microsoft_graph.teams_approval_channel import render_approval_card
from connectors.src.jason_connectors.approval_requests import (
    ApprovalPresentation, ApprovalRequest, ApprovalRequestService,
    InMemoryApprovalRequestRepository,
)
from jason_openclaw.conversation_ingress import GovernedOpenClawTeamsConversationIngress
from jason_openclaw.signed_transport import Ed25519TransportAuthenticator, canonical_signed_payload
from jason_runtime.procurement_teams_flow import ApprovalInteractionDispatcher
from jason_runtime.teams_communication_service import ExistingTeamsApprovalReceiptHandler
from jason_runtime.universal_teams_approval import SignedTeamsApprovalEvidenceVerifier

TENANT = "11111111-1111-4111-8111-111111111111"
ACTOR = "22222222-2222-4222-8222-222222222222"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
CHALLENGE = "a" * 48


@pytest.fixture(autouse=True)
def refresh_signed_fixture_time():
    # Full-suite collection can precede these tests by several minutes.
    # Keep the synthetic envelope fresh without altering production expiry.
    global NOW
    NOW = datetime.now(timezone.utc).replace(microsecond=0)


def setup():
    repo = InMemoryApprovalRequestRepository()
    approvals = ApprovalRequestService(repo, SimpleNamespace(can_approve=lambda **kw: True))
    request = ApprovalRequest(
        approval_id="vendorapproval-test", request_id="vendor-request-1", correlation_id="vendor-corr-1",
        organization_id="aot", client_id=None, requested_by="service-mail",
        capability="finance.vendor.confirm", requested_mode="vendor:confirm-for-filing",
        requested_at=NOW - timedelta(minutes=1), expires_at=NOW + timedelta(hours=1),
        authorized_approver_ids=("recipient-1",),
        presentation=ApprovalPresentation("Confirm vendor", "Confirm the invoice vendor", (("Vendor", "Example"),)),
        metadata={"card_instance_challenge": CHALLENGE,
                  "card_instance_challenge_sha256": sha256(CHALLENGE.encode()).hexdigest()},
    )
    approvals.create(request, now=NOW)
    key = Ed25519PrivateKey.generate()
    pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    authenticator = Ed25519TransportAuthenticator({"test-key": pem}, {"test-key": "test-gateway"})
    verifier = SignedTeamsApprovalEvidenceVerifier(
        authenticator=authenticator, allowed_machine_identities=frozenset({"test-gateway"}),
        allowed_approval_prefixes=("vendorapproval-",),
        allowed_selection_keys=frozenset({"card_challenge"}), clock=lambda: NOW)
    binding = SimpleNamespace(status="active", jason_identity_id="recipient-1",
                              microsoft_tenant_id=TENANT, microsoft_object_id=ACTOR)
    receipt = ExistingTeamsApprovalReceiptHandler(
        bindings=SimpleNamespace(find=lambda **kw: binding if kw == {
            "microsoft_tenant_id": TENANT, "microsoft_object_id": ACTOR} else None),
        identities=SimpleNamespace(get=lambda key: SimpleNamespace(
            identity_id=key, status="active", organization_id="aot")),
        approval_service=approvals, allowed_capabilities=frozenset({"finance.vendor.confirm"}),
        approval_prefix="vendorapproval-", signed_verifier=verifier)
    dispatcher = ApprovalInteractionDispatcher(None, None, workflow_routes={"vendorapproval-": receipt})
    events = []
    claimed = set()
    ingress = GovernedOpenClawTeamsConversationIngress(
        authenticator=authenticator,
        replay=SimpleNamespace(claim=lambda key: False if key in claimed else (claimed.add(key) or True)),
        audit=SimpleNamespace(append=lambda event, value: events.append((event, value))),
        flow=SimpleNamespace(handle=lambda request: pytest.fail("unexpected conversation")),
        allowed_machine_identities=frozenset({"test-gateway"}), approval_flow=dispatcher)
    return repo, request, key, ingress


def envelope(key, *, challenge=CHALLENGE, actor=ACTOR, decision="approve"):
    data = {
        "kind": "conversation.turn", "request_id": "test-request", "correlation_id": "test-correlation",
        "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(minutes=2)).isoformat(),
        "nonce": "test-nonce", "channel": "msteams", "text": "Approve vendor",
        "transport_identity": {"microsoft_tenant_id": TENANT, "microsoft_object_id": actor,
                               "authentication_assurance": "botframework-authenticated"},
        "conversation_id": "test-conversation", "message_id": "test-response", "key_id": "test-key",
        "interaction": {"kind": "approval.submit", "approval_id": "vendorapproval-test", "decision": decision,
                        "channel_response_id": "test-response", "selections": {"card_challenge": challenge}},
    }
    data["signature"] = base64.b64encode(key.sign(canonical_signed_payload(data))).decode()
    return data


def test_recipient_decision_records_signed_evidence_once():
    repo, request, key, ingress = setup()
    assert render_approval_card(request).card_instance_challenge == CHALLENGE
    payload = envelope(key)
    result = ingress.handle(payload)
    assert result["status"] == "completed"
    assert result["approval_status"] == "approved" and result["executed"] is False
    assert repo.accepted_decision(request.approval_id).authentication_evidence_hash
    assert ingress.handle(payload)["error_code"] == "replay_detected"


@pytest.mark.parametrize("changed", ["actor", "challenge", "signature"])
def test_wrong_recipient_or_unbound_card_cannot_approve(changed):
    repo, request, key, ingress = setup()
    payload = envelope(key, actor="33333333-3333-4333-8333-333333333333" if changed == "actor" else ACTOR,
                       challenge="b" * 48 if changed == "challenge" else CHALLENGE)
    if changed == "signature":
        payload["interaction"]["decision"] = "deny"
    assert ingress.handle(payload)["status"] != "completed"
    assert repo.accepted_decision(request.approval_id) is None


def test_real_interaction_adapter_sends_vendor_details_and_accepts_signed_recipient():
    import json
    from pathlib import Path
    from communication.audience.engine import AudiencePolicyEngine
    from jason_runtime.financial_vendor_review import (
        RecipientApprovalAuthority, RecipientVendorReview, RecipientVendorRouteAuthority, RecipientVendorSendAuthority,
    )
    from jason_runtime.teams_communication_service import JasonTeamsCommunicationService, TeamsDeliveryReceipt
    from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration
    from jason_runtime.universal_interaction.service import (
        ExistingApprovalGuard, OrchestrationInteractionJournal, UniversalInteractionService,
    )
    from jason_runtime.universal_interaction.teams import ExistingTeamsInteractionAdapter
    from orchestrator.event_store import SQLiteOrchestrationEventStore

    recipient = "recipient@example.invalid"
    policy = {"enabled": True, "vendor_review": {"enabled": True}, "approved_mailboxes": [recipient],
              "service_identity": {"subject_id": "service-mail", "microsoft_tenant_id": TENANT},
              "invoice_filing": {"business_owners": ["Sample Company"], "excluded_vendors": []},
              "canonical_invoice": {"provider_readback_ref": "example-root"}}
    candidate = {"mailbox": recipient, "message_id": "message-1", "attachment_id": "attachment-1",
                 "sender": "billing@example.invalid", "vendor_name": "Example Vendor",
                 "bill_to_legal_owner": "Sample Company", "invoice_number": "TEST-42",
                 "invoice_date": "2026-01-01", "window_start": "2026-01-01T00:00:00Z",
                 "window_end": "2026-01-02T00:00:00Z"}
    binding = SimpleNamespace(status="active", client_id=None, microsoft_tenant_id=TENANT,
                              microsoft_object_id=ACTOR, email_address=recipient,
                              jason_identity_id="recipient-1")
    bindings = SimpleNamespace(find_active_by_email=lambda **kw: binding,
                               find_active_by_jason_identity=lambda **kw: binding,
                               find=lambda **kw: binding if kw == {
                                   "microsoft_tenant_id": TENANT, "microsoft_object_id": ACTOR} else None)
    identities = SimpleNamespace(get=lambda key: SimpleNamespace(
        identity_id=key, status="active", organization_id="aot", identity_type="human"))
    repo = InMemoryApprovalRequestRepository()
    approvals = ApprovalRequestService(repo, RecipientApprovalAuthority(identities))
    sent = []
    transport = SimpleNamespace(send=lambda **kw: sent.append(kw) or
                                TeamsDeliveryReceipt("message", "conversation", "recipient-1"))
    sender = JasonTeamsCommunicationService(transport=transport, bindings=bindings, identities=identities,
        workflow_authority=RecipientVendorSendAuthority(lambda: policy), approval_requests=repo,
        audience=AudiencePolicyEngine())
    core = UniversalInteractionService(authority=RecipientVendorRouteAuthority(approvals, lambda: policy),
        channels={"teams": ExistingTeamsInteractionAdapter(sender=sender, approval_callbacks_registered=True)},
        audit=OrchestrationInteractionJournal(SQLiteOrchestrationEventStore()), approvals=ExistingApprovalGuard(repo),
        approval_dispatch_enabled=True)
    raw = json.loads((Path(__file__).resolve().parents[3] / "config/communications/teams-workflow-policy-v1.json").read_text())
    raw["enabled"] = True
    review = RecipientVendorReview(approvals, core, bindings, identities,
        SimpleNamespace(load=lambda: TeamsWorkflowConfiguration.parse(raw)), lambda *_: True, clock=lambda: NOW)
    assert review.issue_candidates(policy=policy, candidates=(candidate,))["requested"] == 1
    request, = repo.list_all()
    assert len(sent) == 1 and "TEST-42" in str(sent[0]["card"])
    key = Ed25519PrivateKey.generate()
    pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    authenticator = Ed25519TransportAuthenticator({"test-key": pem}, {"test-key": "test-gateway"})
    verifier = SignedTeamsApprovalEvidenceVerifier(authenticator=authenticator,
        allowed_machine_identities=frozenset({"test-gateway"}), allowed_approval_prefixes=("vendorapproval-",),
        allowed_selection_keys=frozenset({"card_challenge"}), clock=lambda: NOW)
    receipt = ExistingTeamsApprovalReceiptHandler(bindings=bindings, identities=identities, approval_service=approvals,
        allowed_capabilities=frozenset({"finance.vendor.confirm"}), approval_prefix="vendorapproval-",
        signed_verifier=verifier)
    dispatcher = ApprovalInteractionDispatcher(None, None, workflow_routes={"vendorapproval-": receipt})
    ingress = GovernedOpenClawTeamsConversationIngress(authenticator=authenticator,
        replay=SimpleNamespace(claim=lambda key: True), audit=SimpleNamespace(append=lambda *args: None),
        flow=SimpleNamespace(handle=lambda request: pytest.fail("unexpected conversation")),
        allowed_machine_identities=frozenset({"test-gateway"}), approval_flow=dispatcher)
    payload = envelope(key, challenge=request.metadata["card_instance_challenge"])
    payload["interaction"]["approval_id"] = request.approval_id
    payload["signature"] = base64.b64encode(key.sign(canonical_signed_payload(payload))).decode()
    assert ingress.handle(payload)["approval_status"] == "approved"
    assert review.approved_mapping(facts=candidate, sender=candidate["sender"], policy=policy)["vendor_name"] == "Example Vendor"
