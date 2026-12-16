"""Independent Owners API V2 runtime composition for the existing Jason MCP host.

No new service or secret store. The Root authority stays default-OFF; this
factory is lazy and resolves no provider credential until an authorized call.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from connectors.autotask.owners_api_v2_adapter import AutotaskOwnersApiV2
from connectors.core.contracts import ConnectorContext
from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from jason_runtime.owners_api_v2 import AOT_TENANT, OwnerAdminModeGateway
from jason_runtime.owners_api_v2_audit import OwnerV2DurableAudit, OwnerV2SerializedEvents
from jason_runtime.owners_api_v2_authority import RootCustodiedOwnerV2Authority
from jason_runtime.owners_api_v2_bridge import OwnerV2SessionBridge
from jason_runtime.owners_api_v2_handoff import OwnerV2MfaBrowserHandoff
from jason_runtime.owners_api_v2_step_up import FreshEntraMfaStepUp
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
    authority: RootCustodiedOwnerV2Authority
    gateway: OwnerAdminModeGateway
    bridge: OwnerV2SessionBridge
    handoff: OwnerV2MfaBrowserHandoff
    events: Any


def build_owners_api_v2_runtime(
    *, settings, signed_entra_tokens, owner_groups,
) -> OwnersApiV2Runtime:
    authority = RootCustodiedOwnerV2Authority()
    # The shared event-store module is Root-integrity-pinned. Wrap its one V2
    # connection instead of modifying the journal or introducing new storage.
    events = OwnerV2SerializedEvents(
        SQLiteOrchestrationEventStore(settings.orchestration_events_db))
    audit = OwnerV2DurableAudit(events)
    fresh_mfa = FreshEntraMfaStepUp(
        signed_tokens=signed_entra_tokens, spent_proofs=events,
    )
    handoff = OwnerV2MfaBrowserHandoff(
        signed_tokens=signed_entra_tokens, fresh_mfa=fresh_mfa,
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


def _browser_approle_paths(settings) -> tuple[Path, Path]:
    """Require an existing scoped OAuth reader. No shared Graph fallback."""
    directory = Path(os.getenv("JASON_OWNER_V2_BROWSER_OPENBAO_DIR", ""))
    if not directory.is_absolute():
        raise PermissionError("OWNER_V2_BROWSER_APPROLE_NOT_CONFIGURED")

    role, secret = directory / "role_id", directory / "secret_id"
    graph_role = settings.microsoft_openbao_role_id_path
    graph_secret = settings.microsoft_openbao_secret_id_path
    try:
        for path in (role, secret):
            if (not path.is_file() or path.resolve(strict=True) != path
                    or path.samefile(graph_role) or path.samefile(graph_secret)):
                raise ValueError
        # Separate mounts can still project the very same AppRole. Compare
        # public RoleIDs only. The shared SecretID must never be read here.
        browser_id = role.read_bytes().strip()
        graph_id = graph_role.read_bytes().strip()
        if (role.samefile(secret) or not browser_id or not graph_id
                or browser_id == graph_id):
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        raise PermissionError("OWNER_V2_BROWSER_APPROLE_NOT_ISOLATED") from None
    return role, secret


def build_owner_v2_msal_browser_flow(
    *, runtime: OwnersApiV2Runtime, settings, signed_entra_tokens,
    oauth_client_id: str, oauth_scope: str,
):
    """Use only the existing ChatGPT confidential client and its approved KV reference."""
    if runtime.authority() is not True:
        raise PermissionError("OWNER_V2_BROWSER_NOT_ADOPTED")
    from connectors.microsoft_graph.token import default_msal_application_factory
    from jason_runtime.owners_api_v2_oauth import OwnerV2BrowserOAuth

    try:
        client = UUID(oauth_client_id)
        if not client.int or str(client) != oauth_client_id:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise PermissionError("OWNER_V2_BROWSER_CLIENT_INVALID") from None
    role, secret = _browser_approle_paths(settings)
    # A reviewed reference only. Never accept a raw secret, search KV, create
    # a credential, or try a different identity after a denial.
    path = os.environ.get("JASON_OWNER_V2_BROWSER_OAUTH_KV_PATH", "")
    if not re.fullmatch(
        r"secret/data/connectors/[a-z0-9_-]{1,64}/production/[a-z0-9_-]{1,96}", path,
    ):
        raise PermissionError("OWNER_V2_BROWSER_OAUTH_REFERENCE_INVALID")
    alias = "owner_v2.browser_oauth"
    source = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=role, secret_id_path=secret,
        mappings={alias: path},
        allowed_fields={alias: frozenset({"client_id", "client_secret"})},
    )
    try:
        credential = source.resolve(alias, ConnectorContext(
            correlation_id=uuid4().hex, principal_id="jason-mcp",
            organization_id="aot", client_id=None,
            capability=alias, requester_kind="service",
        ))
        value = credential["client_secret"]
        if (credential["client_id"] != oauth_client_id
                or not value or value != value.strip() or not value.isprintable()
                or value in {"None", "True", "False"}):
            raise ValueError
        app = default_msal_application_factory(
            client_id=oauth_client_id,
            authority=f"https://login.microsoftonline.com/{AOT_TENANT}",
            client_credential=value,
        )
    except Exception:
        raise PermissionError("OWNER_V2_BROWSER_OAUTH_UNAVAILABLE") from None
    return OwnerV2BrowserOAuth(
        client=app, client_id=oauth_client_id,
        scopes=(oauth_scope,),
        redirect_uri="https://mcp-jason.teamaot.com/owner-api-v2/callback",
        verifier=signed_entra_tokens,
        handoff=runtime.handoff,
        authority_enabled=runtime.authority,
    )
