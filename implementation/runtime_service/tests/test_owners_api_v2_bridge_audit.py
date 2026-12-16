"""Owner V2 server-held leases and reuse of existing durable audit event store."""
from __future__ import annotations

import pytest

from orchestrator.event_store import SQLiteOrchestrationEventStore
from jason_runtime.owners_api_v2 import OwnerAdminModeGateway
from jason_runtime.owners_api_v2_audit import OwnerV2DurableAudit
from jason_runtime.owners_api_v2_bridge import OwnerV2SessionBridge
from test_owners_api_v2 import (
    AL, FakeSignedEntra, FakeStepUp, FakeDirectory, FakeProvider, new_gateway,
)


def test_server_side_bridge_never_returns_or_requires_model_visible_lease():
    gateway, directory, _, audit, provider, now, _ = new_gateway()
    bridge = OwnerV2SessionBridge(gateway)
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Read", arguments={})
    result = bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof="mfa-once",
    )
    assert result == {"adminMode": "active", "expiresInSeconds": 3600}
    assert "lease" not in str(result).lower()
    assert "mfa-once" not in str(result)
    got = bridge.execute(
        bearer_token="signed-al", provider_name="autotask",
        operation_id="Company_Read", arguments={"path_arguments": {"id": 1}},
    )
    assert got["providerResponse"] == {"verified": "provider only"}
    assert len(provider.calls) == 1
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.discover(bearer_token="signed-other", provider_name="autotask")
    now[0] = 4599.0
    assert bridge.discover(bearer_token="signed-al", provider_name="autotask")
    now[0] = 4600.0
    with pytest.raises(PermissionError, match="EXPIRED"):
        bridge.discover(bearer_token="signed-al", provider_name="autotask")
    assert not any("mfa-once" in str(x) for x in audit.events)
    assert len(directory.calls) >= 3


def test_revocation_and_policy_disable_cannot_revive_opaque_bridge_session():
    gateway, directory, _, _, provider, _, policy = new_gateway()
    bridge = OwnerV2SessionBridge(gateway)
    bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof="mfa-once")
    directory.member = False
    with pytest.raises(PermissionError, match="GROUP_DENIED"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Update", arguments={})
    directory.member = True
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Update", arguments={})
    assert not provider.calls
    policy[0] = False
    with pytest.raises(PermissionError, match="NOT_ADOPTED"):
        bridge.discover(bearer_token="signed-al", provider_name="autotask")
    policy[0] = True
    with pytest.raises(PermissionError, match="NOT_ACTIVE"):
        bridge.discover(bearer_token="signed-al", provider_name="autotask")


def test_bridge_deactivation_clears_server_side_token_even_if_audit_fails():
    gateway, _, _, audit, provider, _, _ = new_gateway()
    bridge = OwnerV2SessionBridge(gateway)
    bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof="mfa-once")
    audit.fail_on = "owner_v2.session.deactivated"
    with pytest.raises(RuntimeError, match="audit offline"):
        bridge.deactivate(bearer_token="signed-al")
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Read", arguments={})
    assert not provider.calls


def test_durable_audit_reuses_existing_event_store_and_links_call_evidence(tmp_path):
    path = tmp_path / "independent-owner-audit.sqlite3"
    events = SQLiteOrchestrationEventStore(path)
    audit = OwnerV2DurableAudit(events)
    provider = FakeProvider()
    gateway = OwnerAdminModeGateway(
        signed_tokens=FakeSignedEntra(),
        step_up=FakeStepUp(), directory=FakeDirectory(),
        providers={"autotask": provider}, audit=audit,
        authority_enabled=lambda: True,
        clock=lambda: 1000.0,
    )
    lease = gateway.activate(
        bearer_token="signed-al", activation_proof="mfa-once")
    from uuid import uuid4
    synthetic_password = uuid4().hex
    gateway.execute(
        bearer_token="signed-al", lease_secret=lease,
        provider_name="autotask", operation_id="Company_Update",
        arguments={"payload": {"clientPassword": synthetic_password}},
    )
    events.close()
    reopened = SQLiteOrchestrationEventStore(path)
    # The audit writes only minimal metadata, not the provider argument body.
    cursor = reopened._connection.execute(
        "SELECT event_type, correlation_id, payload FROM orchestration_events "
        "ORDER BY occurred_at, event_id"
    ).fetchall()
    assert len(cursor) == 3
    assert {r["event_type"] for r in cursor} == {
        "owner_v2.session.activated",
        "owner_v2.operation.requested",
        "owner_v2.operation.response_received",
    }
    requested = next(x for x in cursor
                     if x["event_type"] == "owner_v2.operation.requested")
    response = next(x for x in cursor
                    if x["event_type"] == "owner_v2.operation.response_received")
    assert requested["correlation_id"] == response["correlation_id"]
    assert all(synthetic_password not in row["payload"] and "mfa-once" not in row["payload"]
               and lease not in row["payload"] for row in cursor)
    assert "person-entra-" + AL.replace("-", "") == (
        reopened.list_by_correlation(requested["correlation_id"])[0].principal_id
    )
    reopened.close()


def test_durable_audit_rejects_extra_secret_fields_and_other_tenants(tmp_path):
    events = SQLiteOrchestrationEventStore(tmp_path / "safe.sqlite3")
    audit = OwnerV2DurableAudit(events)
    with pytest.raises(ValueError, match="EVENT_INVALID"):
        audit.record("owner_v2.operation.requested", {
            "user_oid": AL, "secret": "must-not-store",
        })
    with pytest.raises(ValueError, match="TENANT_INVALID"):
        audit.record("owner_v2.operation.requested", {
            "user_oid": AL, "tenant_id": "malicious",
        })
    assert not events._connection.execute(
        "SELECT 1 FROM orchestration_events LIMIT 1").fetchone()
    events.close()


def test_unavailable_durable_audit_prevents_provider_execution():
    class BadStore:
        def append_event(self, event):
            raise RuntimeError("durable sink unavailable")
    gateway = OwnerAdminModeGateway(
        signed_tokens=FakeSignedEntra(),
        step_up=FakeStepUp(), directory=FakeDirectory(),
        providers={"autotask": FakeProvider()},
        audit=OwnerV2DurableAudit(BadStore()),
        authority_enabled=lambda: True,
    )
    with pytest.raises(RuntimeError, match="durable sink unavailable"):
        gateway.activate(bearer_token="signed-al", activation_proof="mfa-once")
    assert gateway._leases == {}


def test_integrated_signed_step_up_server_lease_and_durable_audit(tmp_path):
    from jason_runtime.owners_api_v2_step_up import FreshEntraMfaStepUp
    from test_owners_api_v2_step_up import VerifiedEntra, PROOF
    from test_owners_api_v2 import FakeSignedEntra

    now = [2000.0]
    store = SQLiteOrchestrationEventStore(tmp_path / "owner-v2.sqlite3")
    proof_verifier = VerifiedEntra()
    proof_verifier.claims["azp"] = "trusted-entra-client"
    gateway = OwnerAdminModeGateway(
        signed_tokens=FakeSignedEntra(),
        step_up=FreshEntraMfaStepUp(
            signed_tokens=proof_verifier, spent_proofs=store),
        directory=FakeDirectory(),
        providers={"autotask": FakeProvider()},
        audit=OwnerV2DurableAudit(store),
        authority_enabled=lambda: True,
        clock=lambda: now[0],
    )
    bridge = OwnerV2SessionBridge(gateway)
    activation = bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof=PROOF)
    assert activation == {"adminMode": "active", "expiresInSeconds": 3600}
    response = bridge.execute(
        bearer_token="signed-al", provider_name="autotask",
        operation_id="Company_Read", arguments={"path_arguments": {"id": 1}})
    assert response == {"providerResponse": {"verified": "provider only"}}
    assert bridge.deactivate(bearer_token="signed-al") == {
        "adminMode": "inactive"}
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.execute(
            bearer_token="signed-al", provider_name="autotask",
            operation_id="Company_Read", arguments={})
    with pytest.raises(PermissionError, match="PROOF_DENIED"):
        bridge.activate_from_trusted_interactive_callback(
            bearer_token="signed-al", activation_proof=PROOF)
    events = store._connection.execute(
        "SELECT event_type, payload FROM orchestration_events"
    ).fetchall()
    assert {r["event_type"] for r in events} == {
        "owner_v2.mfa.proof_consumed", "owner_v2.session.activated",
        "owner_v2.operation.requested", "owner_v2.operation.response_received",
        "owner_v2.session.deactivated",
    }
    assert all(PROOF not in r["payload"] for r in events)
    store.close()


def test_interactive_reactivation_never_leaves_two_live_owner_sessions():
    gateway, _, step_up, _, _, _, _ = new_gateway()
    bridge = OwnerV2SessionBridge(gateway)
    bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof="mfa-once")
    assert len(gateway._leases) == 1
    step_up.valid.add("fresh-mfa-proof")
    bridge.activate_from_trusted_interactive_callback(
        bearer_token="signed-al", activation_proof="fresh-mfa-proof")
    assert len(gateway._leases) == 1
    assert bridge.discover(
        bearer_token="signed-al", provider_name="autotask")
    with pytest.raises(PermissionError, match="PROOF_DENIED"):
        bridge.activate_from_trusted_interactive_callback(
            bearer_token="signed-al", activation_proof="fresh-mfa-proof")
    assert len(gateway._leases) == 0
    with pytest.raises(PermissionError, match="ACTIVATION_REQUIRED"):
        bridge.discover(bearer_token="signed-al", provider_name="autotask")

def test_owner_v2_serialized_events_survive_concurrent_mcp_workers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from orchestrator.event_store import OrchestrationEvent
    from jason_runtime.owners_api_v2_audit import OwnerV2SerializedEvents

    underlying = SQLiteOrchestrationEventStore(tmp_path / "v2-workers.sqlite3")
    events = OwnerV2SerializedEvents(underlying)
    barrier = Barrier(8)

    def write(i):
        barrier.wait(timeout=5)
        events.append_event(OrchestrationEvent(
            event_type="owner_v2.audit.requested",
            execution_id="owner-v2-worker-test",
            correlation_id=str(i),
            organization_id="aot",
            principal_id="owner-test",
            capability_name="owners-api-v2",
            stage="test",
        ))

    try:
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = [workers.submit(write, i) for i in range(8)]
            for result in results:
                result.result(timeout=10)
        assert len(events.list_by_execution("owner-v2-worker-test")) == 8
    finally:
        underlying.close()
