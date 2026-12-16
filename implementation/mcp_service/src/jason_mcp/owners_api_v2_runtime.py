"""Independent Owners API V2 runtime composition for the existing Jason MCP host.

No new service or secret store. The Root authority stays default-OFF; this
factory is lazy and resolves no provider credential until an authorized call.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from connectors.autotask.owners_api_v2_adapter import AutotaskOwnersApiV2
from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from jason_runtime.owners_api_v2 import OwnerAdminModeGateway
from jason_runtime.owners_api_v2_audit import OwnerV2DurableAudit, OwnerV2SerializedEvents
from jason_runtime.owners_api_v2_authority import RootCustodiedOwnerV2Authority
from jason_runtime.owners_api_v2_bridge import OwnerV2SessionBridge
from jason_runtime.owners_api_v2_oauth import OwnerV2BrowserOAuth
from orchestrator.event_store import SQLiteOrchestrationEventStore


class _ExistingProviderAudit:
    """Reuse the existing event sink schema without a second approval system."""

    def __init__(self, durable: OwnerV2DurableAudit):
        self.durable = durable

    def record(self, event_type, context, details):
        from uuid import uuid4
        # All provider operation events are also audited by the gateway.
        self.durable.record("owner_v2.provider." + event_type.replace(".", "_"), {
            "request_id": uuid4().hex,
            "user_oid": _uuid_for_principal(context.principal_id),
            "provider": "autotask",
        })


def _uuid_for_principal(principal: str) -> str:
    from uuid import UUID
    if not isinstance(principal, str) or not principal.startswith("person-entra-"):
        raise PermissionError("OWNER_V2_PRINCIPAL_INVALID")
    return str(UUID(hex=principal.removeprefix("person-entra-")))


@dataclass(frozen=True)
class OwnersApiV2Runtime:
    authority: Callable[[], bool]
    gateway: OwnerAdminModeGateway
    bridge: OwnerV2SessionBridge
    handoff: OwnerV2BrowserOAuth
    events: Any


def build_owners_api_v2_runtime(
    *, settings, signed_entra_tokens, owner_groups, resource_id: str, verify_id_token,
) -> OwnersApiV2Runtime:
    policy = RootCustodiedOwnerV2Authority()
    bindings = policy.adopted()
    if not bindings or bindings["oauth_client_id"] == resource_id:
        raise PermissionError("OWNER_V2_AUTHORITY_OR_CLIENT_INVALID")
    client = bindings["oauth_client_id"]

    def authority():
        # A policy change invalidates the existing process's session bindings.
        return policy.adopted() == bindings

    # The shared event-store module is Root-integrity-pinned. Wrap its one V2
    # connection instead of modifying the journal or introducing new storage.
    events = OwnerV2SerializedEvents(
        SQLiteOrchestrationEventStore(settings.orchestration_events_db))
    audit = OwnerV2DurableAudit(events)
    handoff = OwnerV2BrowserOAuth(
        client_id=client, mfa_context=bindings["mfa_context"],
        verify_id_token=lambda token: verify_id_token(token, client),
        authority_enabled=authority, events=events,
    )
    from jason_runtime.autotask_procurement import (
        AutotaskProductionProcurementConnector,
    )
    autotask_secrets = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
    )
    transport = UrlLibJsonHttpTransport()
    connector_audit = _ExistingProviderAudit(audit)
    # Reuse the proven exact-readback helper without calling any governed
    # mutation, Jason capability registry or approval entry point.
    existing_connector = AutotaskProductionProcurementConnector(
        secrets=autotask_secrets, transport=transport,
        audit=connector_audit, bindings=None,
    )
    autotask = AutotaskOwnersApiV2(
        secrets=autotask_secrets, transport=transport,
        audit=connector_audit,
        readback=existing_connector._swagger_write_readback,
        preflight=existing_connector._swagger_write_preflight,
    )
    gateway = OwnerAdminModeGateway(
        signed_tokens=signed_entra_tokens,
        step_up=handoff,
        directory=owner_groups,
        providers={"autotask": autotask},
        audit=audit,
        authority_enabled=authority,
    )
    return OwnersApiV2Runtime(
        authority=authority, gateway=gateway,
        bridge=OwnerV2SessionBridge(gateway),
        handoff=handoff, events=events,
    )
