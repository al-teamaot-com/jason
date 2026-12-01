"""Fresh AOT technician group attestation for governed endpoint observation.

Uses Jason's existing validated Microsoft group-read boundary, certificate
AppRole and Graph reader. No arbitrary provider query, new principal grants,
or persisted group-membership cache. Disabled until an exact AOT group/tenant
is configured; directory failure denies the individual diagnostic command.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Protocol
from uuid import UUID

from connectors.core.contracts import HttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.microsoft_graph.group_executor import READ_PROFILE, READ_PROVIDER
from connectors.microsoft_graph.group_reader import MicrosoftGraphGroupReader, canonical_uuid
from connectors.microsoft_graph.openbao_credentials import OpenBaoMicrosoftCredentialSource
from connectors.microsoft_graph.tenant_tokens import GovernedTenantApplicationTokenProvider
from connectors.microsoft_graph.token import MsalCertificateTokenProvider, default_msal_application_factory
from connectors.microsoft_graph.user_directory import MicrosoftGraphUserDirectoryReader
from kernel.client_boundaries import BoundaryStatus, ClientBoundaryRepository


_PRINCIPAL = re.compile(r"person-entra-([a-f0-9]{32})\Z")
_AOT_CLIENT_ID = "client-aot-internal"


class GraphTechnicianGroupReader(Protocol):
    def read_group(self, *, tenant_id: str, group_id: str): ...
    def read_user(self, *, tenant_id: str, user_id: str): ...
    def is_member(self, *, tenant_id: str, group_id: str, user_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class AOTTechnicianDiagnosticGroupEntitlement:
    """Verify each requester's live direct Entra security-group membership."""

    tenant_id: str
    group_id: str
    boundaries: ClientBoundaryRepository
    reader: GraphTechnicianGroupReader

    def __post_init__(self):
        object.__setattr__(self, "tenant_id", canonical_uuid(self.tenant_id))
        object.__setattr__(self, "group_id", canonical_uuid(self.group_id))

    def __call__(self, principal_id: str) -> bool:
        if not isinstance(principal_id, str):
            return False
        match = _PRINCIPAL.fullmatch(principal_id)
        if match is None:
            return False
        user_id = str(UUID(hex=match.group(1)))
        # A valid AOT human login is not a technician role. Prove a validated
        # AOT internal tenant and a specifically approved group on EVERY read;
        # revocation must not require a runtime restart or an expired cache.
        boundary = self.boundaries.find_active_for_external_tenant(
            provider=READ_PROVIDER,
            external_tenant_id=self.tenant_id,
        )
        if (boundary is None
                or boundary.status is not BoundaryStatus.VALIDATED
                or boundary.client_id != _AOT_CLIENT_ID
                or boundary.external_tenant_id != self.tenant_id
                or boundary.profile != READ_PROFILE
                or not boundary.consented_at or not boundary.validated_at):
            return False
        group = self.reader.read_group(tenant_id=self.tenant_id, group_id=self.group_id)
        if (group.get("id") != self.group_id
                or group.get("securityEnabled") is not True
                or group.get("isAssignableToRole") is not False
                or group.get("groupTypes") != []):
            return False
        user = self.reader.read_user(tenant_id=self.tenant_id, user_id=user_id)
        if (str(user.get("id", "")).lower() != user_id
                or user.get("accountEnabled") is not True):
            return False
        return self.reader.is_member(
            tenant_id=self.tenant_id, group_id=self.group_id, user_id=user_id,
        ) is True


def build_aot_technician_diagnostic_entitlement(
    *,
    tenant_id: str,
    group_id: str,
    boundaries: ClientBoundaryRepository,
    transport: HttpTransport,
    openbao_url: str,
    role_id_path: Path,
    secret_id_path: Path,
) -> AOTTechnicianDiagnosticGroupEntitlement:
    """Assemble the already-governed group-read app, never a write app."""
    tenant_id = canonical_uuid(tenant_id)
    group_id = canonical_uuid(group_id)
    if role_id_path == secret_id_path or not openbao_url:
        raise ValueError("validated read-only Microsoft AppRole paths required")
    secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=role_id_path,
        secret_id_path=secret_id_path,
    )
    app = MsalCertificateTokenProvider(
        boundaries=boundaries,
        credentials=OpenBaoMicrosoftCredentialSource(secrets=secrets),
        application_factory=default_msal_application_factory,
        logical_secret="microsoft_graph.group_read",
        provider_name=READ_PROVIDER,
        profile_name=READ_PROFILE,
    )
    tokens = GovernedTenantApplicationTokenProvider(
        boundaries=boundaries,
        tokens=app,
        provider_name=READ_PROVIDER,
        profile_name=READ_PROFILE,
    )
    reader = MicrosoftGraphGroupReader(
        tokens=tokens,
        transport=transport,
        users=MicrosoftGraphUserDirectoryReader(tokens=tokens, transport=transport),
    )
    return AOTTechnicianDiagnosticGroupEntitlement(
        tenant_id=tenant_id, group_id=group_id, boundaries=boundaries, reader=reader,
    )


AOT_TECHNICIAN_GROUP_ID_ENV = "JASON_AOT_TECHNICIAN_DIAGNOSTIC_GROUP_ID"
AOT_TECHNICIAN_TENANT_ID_ENV = "JASON_AOT_TECHNICIAN_DIAGNOSTIC_TENANT_ID"
READ_APPROLE_ROLE_PATH = Path("/run/jason-secrets/openbao/microsoft-group-read/role_id")
READ_APPROLE_SECRET_PATH = Path("/run/jason-secrets/openbao/microsoft-group-read/secret_id")


def configured_aot_technician_diagnostic_entitlement(
    *,
    environment: Mapping[str, str],
    boundaries: ClientBoundaryRepository,
    transport: HttpTransport,
    openbao_url: str,
) -> AOTTechnicianDiagnosticGroupEntitlement | None:
    """Configuration-first activation; missing or inconsistent config is inert.

    The existing governed group-read app and exact AppRole mount are required.
    No live rights check occurs at startup; every request obtains fresh
    proof through the bound Microsoft Graph reader, or is denied.
    """
    group_id = environment.get(AOT_TECHNICIAN_GROUP_ID_ENV, "").strip()
    tenant_id = environment.get(AOT_TECHNICIAN_TENANT_ID_ENV, "").strip()
    if not group_id and not tenant_id:
        return None
    logger = logging.getLogger(__name__)
    if not group_id or not tenant_id:
        logger.warning("AOT technician diagnostic group configuration incomplete; deny standing execution")
        return None
    mcp_tenant = environment.get("JASON_MCP_ENTRA_TENANT_ID", "").strip()
    if mcp_tenant and mcp_tenant.lower() != tenant_id.lower():
        logger.error("AOT technician diagnostic tenant does not match MCP Entra tenant")
        return None
    try:
        return build_aot_technician_diagnostic_entitlement(
            tenant_id=tenant_id, group_id=group_id,
            boundaries=boundaries, transport=transport, openbao_url=openbao_url,
            role_id_path=READ_APPROLE_ROLE_PATH,
            secret_id_path=READ_APPROLE_SECRET_PATH,
        )
    except (ValueError, TypeError) as exc:
        logger.error("AOT technician diagnostic read entitlement unavailable: %s", type(exc).__name__)
        return None
