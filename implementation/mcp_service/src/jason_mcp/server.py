from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from functools import lru_cache
from typing import Any, Mapping
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from decision_memory.resolution_ingestion import (
    ConfirmedResolutionIngestion,
    ResolutionIngestionError,
)
from decision_memory.resolution_memory import (
    ResolutionOutcome,
    ResolutionSignature,
    ResolutionSourceReference,
    ResolutionStep,
    ResolutionStepKind,
)
from decision_memory.resolution_service import ResolutionMemoryService
from decision_memory.resolution_sqlite import SQLiteResolutionMemoryStore
from kernel.identity_authority import (
    ApprovalRecord,
    AuthorityGrant,
    AuthorityOutcome,
    AuthorityRequest,
    ExecutionContext,
    IdentityRecord,
    PermissionMode,
)
import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWTError
from mcp.server import MCPServer
from mcp.types import BlobResourceContents, EmbeddedResource, ImageContent, TextContent, ToolAnnotations
from mcp.server.transport_security import (
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from orchestrator.microsoft_group_admin_catalog import (
    GROUP_ADMIN_CAPABILITIES, require_group_pilot_client_scope,
)
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from autonomous_remediation.autonomous_principal import (
    AutonomousPrincipal,
    AutonomousRequestFactory,
)
from autonomous_remediation.least_disruptive_policy import (
    assess_remediation, applies_to_remediation,
)
from autonomous_remediation.playbook_autonomy_approval import (
    SQLitePlaybookAutonomyApprovalStore,
)
from autonomous_remediation.datto_edr_av_playbook import (
    PLAYBOOK_VERSION as DATTO_EDR_AV_PLAYBOOK_VERSION,
)
from jason_runtime.autonomy_shadow_runtime import GovernedAutonomyReadPort
from jason_runtime.autonomy_execution_pilot import (
    AutonomyInternalNotePilotSpec,
    ControlledAutonomyInternalNotePilot,
)
from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
from connectors.datto_rmm.site_variables import sanitize_site_variables_for_principal
from connectors.core.contracts import ConnectorContext
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.dnsfilter.mcp_oauth import (
    DNSFILTER_MCP_OAUTH_DB_DEFAULT,
    DnsFilterMcpOAuthError,
    DnsFilterMcpOAuthStore,
    complete_dnsfilter_oauth,
)
from connectors.constant_contact.callback import complete_authorization as complete_constant_contact_oauth
from connectors.constant_contact.oauth_store import EncryptedOAuthStore
from connectors.quickbooks.connector import (
    QUICKBOOKS_LOGICAL_SECRET,
    QUICKBOOKS_PRODUCTION_LOGICAL_SECRET,
)
from connectors.quickbooks.oauth import (
    QUICKBOOKS_OAUTH_DB_DEFAULT,
    QUICKBOOKS_PRODUCTION_OAUTH_DB_DEFAULT,
    QuickBooksOAuthError,
    QuickBooksOAuthStore,
    complete_quickbooks_oauth,
)
from connectors.datto_edr.threat_correlation import (
    AmbiguousThreatCorrelationError,
    ThreatCorrelationError,
    correlate_drmm_threat_to_edr_detection,
)
from pydantic import AnyHttpUrl
from jason_mcp.release_approval_request import queue_release_approval_request
from jason_mcp.independent_component_release_approval import queue_component_release_approval
from jason_mcp.pmv4_entra_claims import verify_signed_entra_claims
from jason_mcp.production_read_acceptance import record_authenticated_owner_read
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse, RedirectResponse

from orchestrator.provider_health_canary_policy import (
    PROVIDER_HEALTH_CANARY_CAPABILITIES,
    PROVIDER_HEALTH_CANARY_POLICY_ID,
    PROVIDER_HEALTH_CANARY_PRINCIPAL,
    expected_canary_client_id,
)
from orchestrator.provider_read_capability_catalog import (
    SERVICE_COMPANY_READ,
    SERVICE_CONTRACT_READ,
    SERVICE_CONTRACT_SEARCH,
    SERVICE_TICKET_ATTACHMENT_SEARCH,
    SERVICE_TICKET_ATTACHMENT_READ,
    SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
)
from jason_runtime.autotask_internal_note import (
    SERVICE_TICKET_NOTE_CREATE,
    autotask_internal_note_mcp_surface_enabled,
)
from orchestrator.provider_mutation_capability_catalog import (
    SERVICE_ENTITY_MUTATE,
    SERVICE_PURCHASE_ORDER_ITEM_UPDATE,
    SERVICE_PURCHASE_ORDER_UPDATE,
    SERVICE_TICKET_ATTACHMENT_CREATE,
    SERVICE_TICKET_CHARGE_UPDATE,
)
from jason_runtime.composition import RuntimeSettings, build_runtime_application
from jason_runtime.resolution_memory_runtime import (
    RESOLUTION_MEMORY_READ,
    RESOLUTION_MEMORY_SEARCH,
)
from jason_runtime.datto_component_scope import (
    DATTO_AD_HOC_POWERSHELL_NAME,
    DATTO_AD_HOC_POWERSHELL_UID,
    DATTO_AD_HOC_LINUX_SHELL_NAME,
    DATTO_AD_HOC_LINUX_SHELL_UID,
    DATTO_JASON_ROOT_PROBE_DEVICE_UID,
    DATTO_JASON_ROOT_PROBE_ALLOWLIST,
    DATTO_JASON_ROOT_PROBE_DEVICE_CLASS,
    jason_root_probe_enabled,
    jason_root_probe_command_allowed,
    DATTO_EXECUTION_COMPONENTS_JSON_ENV,
    DATTO_APPROVAL_MODE_PER_RUN,
    DattoApprovedComponent,
    configured_datto_components,
    effective_datto_component_approval_mode,
    resolve_datto_component,
)
from jason_mcp.ticket_work_claim_store import TicketWorkClaimStore
from jason_mcp.json_playbook_admin import (
    open_registry as open_json_playbook_registry,
    parse_payload as parse_json_playbook_payload,
    validate_payload as validate_json_playbook_payload,
)
from autonomous_remediation.playbook_document import PlaybookValidationError
from jason_runtime.datto_component_approval_registry import (
    approval_owner_identities,
    approve_component as persist_component_approval,
    component_metadata_fingerprint,
    list_records as list_component_approval_records,
    revoke_component as persist_component_revocation,
)


JASON_ENTRA_TENANT_ID = os.environ.get(
    "JASON_MCP_ENTRA_TENANT_ID",
    "f7054323-d52b-4863-8c2f-1898f0b6077c",
).strip()

JASON_ENTRA_CLIENT_ID = os.environ.get(
    "JASON_MCP_ENTRA_CLIENT_ID",
    "9b9996e9-5c34-48b7-948c-f44f89352f89",
).strip()

JASON_REQUIRED_SCOPE = os.environ.get(
    "JASON_MCP_REQUIRED_SCOPE",
    "Jason.Read",
).strip()

JASON_RESOURCE_URL = os.environ.get(
    "JASON_MCP_RESOURCE_URL",
    "http://127.0.0.1:8000/mcp",
).strip()

JASON_OAUTH_REQUEST_SCOPE = os.environ.get(
    "JASON_MCP_OAUTH_REQUEST_SCOPE",
    JASON_RESOURCE_URL.rstrip("/") + "/" + JASON_REQUIRED_SCOPE,
).strip()

JASON_DNSFILTER_MCP_OAUTH_DB = Path(
    os.environ.get(
        "JASON_DNSFILTER_MCP_OAUTH_DB",
        str(DNSFILTER_MCP_OAUTH_DB_DEFAULT),
    )
)
JASON_QUICKBOOKS_DEVELOPMENT_OAUTH_DB = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_DEVELOPMENT_OAUTH_DB",
        os.environ.get(
            "JASON_QUICKBOOKS_OAUTH_DB",
            str(QUICKBOOKS_OAUTH_DB_DEFAULT),
        ),
    )
)
JASON_QUICKBOOKS_PRODUCTION_OAUTH_DB = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_PRODUCTION_OAUTH_DB",
        str(QUICKBOOKS_PRODUCTION_OAUTH_DB_DEFAULT),
    )
)
JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_ROLE_ID_PATH = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_ROLE_ID_PATH",
        "/run/jason-secrets/openbao/quickbooks-development/role_id",
    )
)
JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_SECRET_ID_PATH = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_SECRET_ID_PATH",
        "/run/jason-secrets/openbao/quickbooks-development/secret_id",
    )
)
JASON_QUICKBOOKS_PRODUCTION_OPENBAO_ROLE_ID_PATH = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_PRODUCTION_OPENBAO_ROLE_ID_PATH",
        "/run/jason-secrets/openbao/quickbooks-production/role_id",
    )
)
JASON_QUICKBOOKS_PRODUCTION_OPENBAO_SECRET_ID_PATH = Path(
    os.environ.get(
        "JASON_QUICKBOOKS_PRODUCTION_OPENBAO_SECRET_ID_PATH",
        "/run/jason-secrets/openbao/quickbooks-production/secret_id",
    )
)

JASON_CONSTANT_CONTACT_OAUTH_DB = Path(os.environ.get(
    "JASON_CONSTANT_CONTACT_OAUTH_DB",
    "/var/lib/jason/openclaw/constant-contact/oauth.sqlite3",
))
JASON_CONSTANT_CONTACT_OPENBAO_ROLE_ID_PATH = Path(os.environ.get(
    "JASON_CONSTANT_CONTACT_OPENBAO_ROLE_ID_PATH",
    "/run/jason-secrets/openbao/constant-contact/role_id",
))
JASON_CONSTANT_CONTACT_OPENBAO_SECRET_ID_PATH = Path(os.environ.get(
    "JASON_CONSTANT_CONTACT_OPENBAO_SECRET_ID_PATH",
    "/run/jason-secrets/openbao/constant-contact/secret_id",
))

JASON_AUTOENROLL_DOMAINS = frozenset(
    item.strip().casefold()
    for item in os.environ.get(
        "JASON_MCP_AUTOENROLL_DOMAINS",
        "teamaot.com,teamaom.com",
    ).split(",")
    if item.strip()
)

# OAuth discovery facade used by MCP clients.  The actual authorization
# and token endpoints remain Microsoft Entra.
JASON_OAUTH_ISSUER_URL = os.environ.get(
    "JASON_MCP_OAUTH_ISSUER_URL",
    "https://mcp-jason.teamaot.com/",
).strip()

JASON_ENTRA_OIDC_CONFIGURATION_URL = (
    "https://login.microsoftonline.com/"
    f"{JASON_ENTRA_TENANT_ID}/v2.0/.well-known/openid-configuration"
)

JASON_ENTRA_ISSUER = (
    "https://login.microsoftonline.com/"
    f"{JASON_ENTRA_TENANT_ID}/v2.0"
)

JASON_ENTRA_JWKS_URL = (
    "https://login.microsoftonline.com/"
    f"{JASON_ENTRA_TENANT_ID}/discovery/v2.0/keys"
)


class EntraTokenVerifier(TokenVerifier):
    """Validate AOT Entra access tokens for the Jason MCP resource."""

    def __init__(self) -> None:
        self._jwks = PyJWKClient(
            JASON_ENTRA_JWKS_URL,
            cache_keys=True,
        )

    def verify_signed_claims(self, token: str) -> Mapping[str, Any] | None:
        """Revalidate signature and full Entra claims for exact Owner decisions.

        Ordinary MCP AccessToken intentionally carries only tid/oid.
        The PMv4 Owner issuer needs fresh signed issuer/audience/time claims,
        not claims reconstructed from the minimized request context.
        """
        return verify_signed_entra_claims(
            token,
            signing_key_lookup=self._jwks.get_signing_key_from_jwt,
            audience=JASON_ENTRA_CLIENT_ID,
            issuer=JASON_ENTRA_ISSUER,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        claims = self.verify_signed_claims(token)
        if claims is None:
            return None
        tenant_id = str(
            claims.get("tid") or ""
        ).strip()

        object_id = str(
            claims.get("oid") or ""
        ).strip()

        if (
            tenant_id != JASON_ENTRA_TENANT_ID
            or not object_id
        ):
            return None

        raw_scopes = str(
            claims.get("scp") or ""
        ).strip()

        scopes = [
            item
            for item in raw_scopes.split()
            if item
        ]

        if JASON_REQUIRED_SCOPE not in scopes:
            return None

        mcp_scopes = list(scopes)

        if JASON_OAUTH_REQUEST_SCOPE not in mcp_scopes:
            mcp_scopes.append(JASON_OAUTH_REQUEST_SCOPE)

        authorized_client = str(
            claims.get("azp")
            or claims.get("appid")
            or "unknown-oauth-client"
        ).strip()

        try:
            expires_at = int(
                claims.get("exp")
            )
        except (
            TypeError,
            ValueError,
        ):
            return None

        # Minimize identity claims placed into MCP request context.
        safe_claims = {
            "tid": tenant_id,
            "oid": object_id,
        }

        return AccessToken(
            token=token,
            client_id=authorized_client,
            scopes=mcp_scopes,
            expires_at=expires_at,
            subject=object_id,
            claims=safe_claims,
        )


_MCP_INTERNAL_NOTE_SURFACE_ENABLED = (
    autotask_internal_note_mcp_surface_enabled()
)

logger = logging.getLogger("jason_mcp.server")


_entra_token_verifier = EntraTokenVerifier()

mcp = MCPServer(
    "Jason",
    instructions=(
        "Project Jason governed operational interface. "
        + (
            "This interface provides governed reads plus one narrowly "
            "scoped Autotask internal-note write capability. "
            if _MCP_INTERNAL_NOTE_SURFACE_ENABLED
            else "This interface is read-only. "
        )
        + "Microsoft Entra authenticates the caller. "
        "Jason identity, authority, policy and Central Orchestrator "
        "remain authoritative."
    ),
    token_verifier=_entra_token_verifier,
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(
            JASON_OAUTH_ISSUER_URL
        ),
        resource_server_url=AnyHttpUrl(
            JASON_RESOURCE_URL
        ),
        required_scopes=[
            JASON_OAUTH_REQUEST_SCOPE
        ],
        validate_token_resource=False,
    ),
)


@lru_cache(maxsize=1)
def _runtime():
    settings = RuntimeSettings.from_env()
    app = build_runtime_application(settings)

    if app.governed_orchestrator is None:
        raise RuntimeError("governed orchestrator unavailable")
    if app.identity_authority is None:
        raise RuntimeError("identity authority unavailable")

    return app


@lru_cache(maxsize=1)
def _governed_execution_ledger() -> SQLiteGovernedExecutionLedger:
    path = os.environ.get(
        "JASON_GOVERNED_EXECUTION_DB",
        "/var/lib/jason/openclaw/governed-execution.sqlite3",
    ).strip()
    ledger = SQLiteGovernedExecutionLedger(path)
    ledger.initialize()
    return ledger


@lru_cache(maxsize=1)
def _playbook_autonomy_store() -> SQLitePlaybookAutonomyApprovalStore:
    path = Path(
        os.environ.get(
            "JASON_AUTONOMY_PROMOTION_DB",
            "/var/lib/jason/openclaw/playbook-autonomy.sqlite3",
        ).strip()
    )
    return SQLitePlaybookAutonomyApprovalStore(path)


_AUTONOMY_ACCEPTANCE_PLAYBOOK_ID = "autonomy_execution_acceptance"
_AUTONOMY_ACCEPTANCE_PLAYBOOK_VERSION = "1.0.0"
_AUTONOMY_ACCEPTANCE_POLICY_ID = (
    "playbook-autonomy:autonomy_execution_acceptance"
)
_AUTONOMY_ACCEPTANCE_CAPABILITY = SERVICE_TICKET_NOTE_CREATE
_AUTONOMY_ACCEPTANCE_TICKET_ID = 8870
_AUTONOMY_ACCEPTANCE_TICKET_NUMBER = "T20191013.0001"
_AUTONOMY_ACCEPTANCE_COMPANY_ID = 1158
_AUTONOMY_ACCEPTANCE_COMPANY_NAME = "XYZ Test Company"
_AUTONOMY_ACCEPTANCE_NOTE_TITLE = "Jason - Autonomous Execution Acceptance"
_AUTONOMY_ACCEPTANCE_NOTE_BODY = (
    "Controlled autonomous service-principal acceptance test. "
    "No ticket fields or endpoint state changed."
)
_AUTONOMY_ACCEPTANCE_PROMOTION_TTL_MINUTES = 30

_AUTONOMOUS_TICKET_WORKER_PRINCIPAL = "jason-autonomy-worker"
_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_ID = "datto_edr_av"
_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_VERSION = DATTO_EDR_AV_PLAYBOOK_VERSION
_AUTONOMOUS_TICKET_WORKER_POLICY_ID = "playbook-autonomy:datto_edr_av"
_AUTONOMOUS_TICKET_WORKER_READ_GRANTS = (
    "service.configuration.read",
    "endpoint.device.read",
    "automation.job.read",
    "automation.job.output.read",
)
_AUTONOMOUS_TICKET_WORKER_ACTION_GRANTS = (
    "automation.component.execute",
    "service.ticket.note.create",
    "service.ticket.note.update",
    "service.ticket.update",
)
_AUTONOMOUS_TICKET_WORKER_REQUIRED_GRANTS = (
    *_AUTONOMOUS_TICKET_WORKER_READ_GRANTS,
    *_AUTONOMOUS_TICKET_WORKER_ACTION_GRANTS,
)


def _auto_enroll_aot_member(
    *,
    app: Any,
    bindings: Any,
    tenant_id: str,
    object_id: str,
) -> MicrosoftIdentityBinding:
    """Enroll one authenticated AOT employee as the default RO Jason role.

    ChatGPT Business publication controls who can invoke the custom app. Jason then
    independently verifies the Microsoft tenant/object against the AOT directory.
    A newly enrolled identity receives no individual grants; JKD-001 therefore limits
    it to the existing organization:aot observe grants until Tech/Admin/Owner authority
    is explicitly added.
    """

    directory = getattr(app, "microsoft_user_directory", None)
    if directory is None:
        raise PermissionError("MCP_IDENTITY_AUTOENROLL_UNAVAILABLE")

    try:
        user = directory.read_user(
            microsoft_tenant_id=tenant_id,
            microsoft_object_id=object_id,
        )
    except Exception as exc:
        raise PermissionError("MCP_IDENTITY_AUTOENROLL_DIRECTORY_REJECTED") from exc

    if user.get("accountEnabled") is False:
        raise PermissionError("MCP_IDENTITY_AUTOENROLL_ACCOUNT_DISABLED")

    upn = str(user.get("userPrincipalName") or "").strip().casefold()
    if "@" not in upn:
        raise PermissionError("MCP_IDENTITY_AUTOENROLL_UPN_REQUIRED")
    upn_domain = upn.rsplit("@", 1)[1]
    if upn_domain not in JASON_AUTOENROLL_DOMAINS:
        raise PermissionError("MCP_IDENTITY_DOMAIN_NOT_ALLOWED")

    mail = str(user.get("mail") or "").strip().casefold()
    email_address = upn
    if "@" in mail and mail.rsplit("@", 1)[1] in JASON_AUTOENROLL_DOMAINS:
        email_address = mail

    compact_oid = re.sub(r"[^a-f0-9]", "", object_id.casefold())
    if len(compact_oid) < 12:
        raise PermissionError("MCP_AUTHENTICATED_IDENTITY_INVALID")
    principal_id = f"person-entra-{compact_oid}"

    identities = app.identity_authority.identities
    existing_identity = identities.get(principal_id)
    if existing_identity is None:
        identities.put(
            IdentityRecord(
                identity_id=principal_id,
                identity_type="human",
                organization_id="aot",
                status="active",
            )
        )
    elif (
        existing_identity.status != "active"
        or existing_identity.organization_id != "aot"
        or existing_identity.identity_type != "human"
    ):
        raise PermissionError("MCP_JASON_IDENTITY_CONFLICT")

    binding = MicrosoftIdentityBinding(
        microsoft_tenant_id=tenant_id,
        microsoft_object_id=object_id,
        jason_identity_id=principal_id,
        client_id=None,
        email_address=email_address,
        status="active",
    )
    bindings.put(binding)
    logger.info(
        "JIT enrolled authenticated AOT MCP member principal=%s domain=%s role=RO",
        principal_id,
        upn_domain,
    )
    return binding


def _authenticated_identity() -> tuple[
    str,
    str,
    str,
    str | None,
]:
    """Resolve the authenticated Microsoft subject to Jason authority."""

    access_token = get_access_token()

    if access_token is None:
        raise PermissionError(
            "MCP_AUTHENTICATION_REQUIRED"
        )

    claims = access_token.claims or {}

    tenant_id = str(
        claims.get("tid") or ""
    ).strip()

    object_id = str(
        claims.get("oid") or ""
    ).strip()

    if (
        tenant_id != JASON_ENTRA_TENANT_ID
        or not object_id
    ):
        raise PermissionError(
            "MCP_AUTHENTICATED_IDENTITY_INVALID"
        )

    app = _runtime()

    bindings = (
        app.microsoft_identity_bindings
    )

    if bindings is None:
        raise PermissionError(
            "MCP_IDENTITY_BINDING_UNAVAILABLE"
        )

    binding = bindings.find(
        microsoft_tenant_id=tenant_id,
        microsoft_object_id=object_id,
    )

    if binding is None:
        binding = _auto_enroll_aot_member(
            app=app,
            bindings=bindings,
            tenant_id=tenant_id,
            object_id=object_id,
        )

    if binding.status != "active":
        raise PermissionError(
            "MCP_IDENTITY_NOT_BOUND"
        )

    identity = (
        app.identity_authority.identities.get(
            binding.jason_identity_id
        )
    )

    if (
        identity is None
        or identity.status != "active"
    ):
        raise PermissionError(
            "MCP_JASON_IDENTITY_INACTIVE"
        )

    return (
        identity.identity_id,
        identity.organization_id,
        "entra-oauth-bearer",
        binding.client_id,
    )


def _authenticated_write_identity() -> tuple[
    str,
    str,
    str,
    str | None,
]:
    """Reuse authenticated Entra identity; Jason authority grants writes."""

    return _authenticated_identity()


def _safe(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return "[depth-bounded]"

    if isinstance(value, Mapping):
        output = {}

        for index, (raw_key, raw_value) in enumerate(value.items()):
            if index >= 80:
                output["_bounded"] = True
                break

            key = str(raw_key)
            lowered = key.lower()

            if any(
                token in lowered
                for token in (
                    "password",
                    "secret",
                    "credential",
                    "access_token",
                    "refresh_token",
                    "api_key",
                    "private_key",
                    "authorization",
                )
            ):
                output[key] = "[redacted]"
            else:
                output[key] = _safe(
                    raw_value,
                    depth=depth + 1,
                )

        return output

    if isinstance(value, (list, tuple)):
        items = [
            _safe(item, depth=depth + 1)
            for item in value[:100]
        ]

        if len(value) > 100:
            items.append("[collection-bounded]")

        return items

    if value is None or isinstance(value, (bool, int, float)):
        return value

    text = str(value)

    if len(text) > 2000:
        return text[:2000] + "...[bounded]"

    return text



def _project_endpoint_search(output: Mapping[str, Any]) -> dict[str, Any]:
    """Return only model-useful endpoint search evidence.

    Full provider evidence remains inside Jason. MCP receives the resolved
    matches and deterministic discovery/completeness metadata only.
    """
    data = output.get("data")
    if not isinstance(data, Mapping):
        data = {}

    raw_matches = data.get("resource_matches")
    if not isinstance(raw_matches, (list, tuple)):
        raw_matches = []

    matches: list[dict[str, Any]] = []

    for item in raw_matches[:100]:
        if not isinstance(item, Mapping):
            continue

        match: dict[str, Any] = {}

        for key in (
            "resource_id",
            "hostname",
            "site",
            "site_id",
            "serial_number",
            "mac_address",
            "lan_ip",
            "wan_ip",
        ):
            value = item.get(key)
            if value is not None and str(value).strip():
                match[key] = _safe(value)

        if match:
            matches.append(match)

    provider_data = data.get("provider_data")
    if not isinstance(provider_data, Mapping):
        provider_data = {}

    pages = provider_data.get("pages")
    if not isinstance(pages, (list, tuple)):
        pages = []

    total_count = None

    for page in pages:
        if not isinstance(page, Mapping):
            continue

        details = page.get("pageDetails")
        if not isinstance(details, Mapping):
            continue

        try:
            value = int(details.get("totalCount"))
        except (TypeError, ValueError):
            continue

        if total_count is None or value > total_count:
            total_count = value

    discovery_complete = data.get("discovery_complete")
    incomplete_reason = data.get("incomplete_reason")

    return {
        "provider": _safe(output.get("provider")),
        "provider_capability": _safe(
            output.get("provider_capability")
        ),
        "resource_matches": matches,
        "match_count": len(matches),
        "discovery_complete": (
            True
            if discovery_complete is True
            else (
                False
                if discovery_complete is False
                else None
            )
        ),
        "search": {
            "discovery_mode": _safe(
                provider_data.get("discovery_mode")
            ),
            "hostname_reference": _safe(
                provider_data.get("hostname_reference")
            ),
            "site_reference": _safe(
                provider_data.get("site_reference")
            ),
            "provider_pages_examined": len(pages),
            "provider_total_count": total_count,
            "match_output_bounded": len(raw_matches) > 100,
            "incomplete_reason": (
                _safe(incomplete_reason)
                if discovery_complete is False
                else None
            ),
        },
    }


def _project_endpoint_read(output: Mapping[str, Any]) -> dict[str, Any]:
    """Project an exact endpoint read into a bounded technician-facing record."""

    data = output.get("data")
    if not isinstance(data, Mapping):
        data = {}

    provider_data = data.get("provider_data")

    if not isinstance(provider_data, Mapping):
        provider_data = data

    record: dict[str, Any] = {}

    aliases = (
        ("resource_id", ("resource_id", "uid", "deviceUid", "device_uid")),
        ("hostname", ("hostname", "name")),
        ("site", ("site", "siteName")),
        ("site_id", ("site_id", "siteUid", "siteId")),
        ("device_type", ("deviceType",)),
        ("serial_number", ("serialNumber", "serial_number", "serial")),
        ("mac_address", ("macAddress", "mac_address", "mac")),
        ("lan_ip", ("intIpAddress", "internalIpAddress", "lanIpAddress", "lan_ip")),
        ("wan_ip", ("extIpAddress", "externalIpAddress", "wanIpAddress", "wan_ip")),
        ("operating_system", ("operatingSystem", "operating_system")),
        ("last_logged_in_user", ("lastLoggedInUser", "last_logged_in_user")),
        ("domain", ("domain",)),
        ("online", ("online",)),
        ("suspended", ("suspended",)),
        ("deleted", ("deleted",)),
        ("reboot_required", ("rebootRequired", "reboot_required")),
        ("last_seen", ("lastSeen", "last_seen")),
        ("last_reboot", ("lastReboot", "last_reboot")),
        ("last_audit", ("lastAuditDate", "last_audit")),
        ("antivirus", ("antivirus",)),
        ("patch_management", ("patchManagement", "patch_management")),
        ("software_status", ("softwareStatus", "software_status")),
    )

    for target, candidates in aliases:
        for candidate in candidates:
            if candidate not in provider_data:
                continue

            value = provider_data.get(candidate)

            if value is None:
                continue

            if isinstance(value, str) and not value.strip():
                continue

            record[target] = _safe(value)
            break

    return {
        "provider": _safe(output.get("provider")),
        "provider_capability": _safe(
            output.get("provider_capability")
        ),
        "record": record,
        "field_count": len(record),
        "raw_provider_evidence_exposed": False,
    }


def _project_endpoint_audit(
    output: Mapping[str, Any],
) -> dict[str, Any]:
    """Project detailed endpoint audit evidence into a bounded MCP result.

    Audit data may contain nested hardware/inventory structures. Jason retains
    full provider evidence internally while MCP receives a recursively bounded
    governed representation suitable for reasoning.
    """

    data = output.get("data")

    if not isinstance(data, Mapping):
        data = {}

    provider_data = data.get("provider_data")

    if not isinstance(provider_data, Mapping):
        provider_data = data

    return {
        "provider": _safe(output.get("provider")),
        "provider_capability": _safe(
            output.get("provider_capability")
        ),
        "audit": _safe(provider_data),
        "raw_provider_evidence_exposed": False,
    }


def _project_endpoint_collection(
    output: Mapping[str, Any],
    *,
    collection_kind: str,
) -> dict[str, Any]:
    """Project governed endpoint collection evidence into a bounded MCP result."""

    data = output.get("data")
    if not isinstance(data, Mapping):
        data = {}

    provider_data = data.get("provider_data")
    if provider_data is None:
        provider_data = data

    result: dict[str, Any] = {
        "provider": _safe(output.get("provider")),
        "provider_capability": _safe(
            output.get("provider_capability")
        ),
        "collection_kind": collection_kind,
        "raw_provider_evidence_exposed": False,
    }

    if isinstance(provider_data, (list, tuple)):
        result["items"] = _safe(provider_data)
        result["item_count_returned"] = min(
            len(provider_data),
            100,
        )
        result["bounded"] = len(provider_data) > 100
        return result

    if not isinstance(provider_data, Mapping):
        result["items"] = _safe(provider_data)
        return result

    candidate_keys = (
        "alerts",
        "software",
        "patches",
        "applications",
        "items",
        "results",
        "devices",
        "data",
    )

    selected_key = None
    selected_value = None

    for key in candidate_keys:
        value = provider_data.get(key)

        if isinstance(value, (list, tuple)):
            selected_key = key
            selected_value = value
            break

    if selected_key is not None:
        result["collection_key"] = selected_key
        result["items"] = _safe(selected_value)
        result["item_count_returned"] = min(
            len(selected_value),
            100,
        )
        result["bounded"] = len(selected_value) > 100

        for metadata_key in (
            "pageDetails",
            "totalCount",
            "count",
            "page",
            "max",
            "match_count",
            "patch_selector",
            "exact_selector_match",
            "ambiguous",
        ):
            if metadata_key in provider_data:
                result[metadata_key] = _safe(
                    provider_data.get(metadata_key)
                )

        return result

    result["items"] = _safe(provider_data)
    return result

def _exact_company_evidence_matches(
    result: Mapping[str, Any],
    *,
    requested_company_id: int,
) -> bool:
    """Require a real provider record for the exact selected company.

    A successful HTTP/query response can legitimately carry data.item=None
    for an unknown ID; a successful status alone is not company-existence
    evidence and cannot authorize deriving a client-specific context.
    """
    if result.get("status") != "succeeded":
        return False
    evidence = result.get("evidence")
    if not isinstance(evidence, Mapping):
        return False
    data = evidence.get("data")
    if not isinstance(data, Mapping):
        return False
    item = data.get("item")
    if not isinstance(item, Mapping):
        return False
    actual = item.get("id")
    if isinstance(actual, bool) or not isinstance(actual, (str, int)):
        return False
    try:
        return int(actual) == requested_company_id
    except (TypeError, ValueError):
        return False


def _contract_client_context_for_identity(
    *,
    principal: str,
    organization: str,
    assurance: str,
    bound_client_id: str | None,
    capability_name: str,
    arguments: Mapping[str, Any],
) -> tuple[str | None, ExecutionContext | None]:
    scoped_reads = {
        SERVICE_CONTRACT_SEARCH,
        SERVICE_CONTRACT_READ,
        SERVICE_TICKET_ATTACHMENT_SEARCH,
        SERVICE_TICKET_ATTACHMENT_READ,
        SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
        RESOLUTION_MEMORY_SEARCH,
        RESOLUTION_MEMORY_READ,
    }
    if capability_name not in scoped_reads:
        return bound_client_id, None
    raw_company_id = arguments.get("company_id")
    if raw_company_id is None or isinstance(raw_company_id, bool):
        return bound_client_id, None
    try:
        company_id = str(int(raw_company_id))
    except (TypeError, ValueError):
        return bound_client_id, None
    if int(company_id) <= 0:
        return bound_client_id, None
    if bound_client_id is not None:
        return bound_client_id, None

    # Contract reads can be selected by a trusted AOT staff identity with an
    # existing exact observe grant; other sensitive client-scoped read families
    # retain their Owner-only selection rule.
    if (
        capability_name in {SERVICE_CONTRACT_SEARCH, SERVICE_CONTRACT_READ}
        and principal not in approval_owner_identities()
    ):
        app = _runtime()
        bindings = getattr(app, "microsoft_identity_bindings", None)
        trusted = (
            bindings.find_active_by_jason_identity(jason_identity_id=principal)
            if bindings is not None else None
        )
        if (
            organization != "aot"
            or trusted is None
            or getattr(trusted, "status", None) != "active"
            or getattr(trusted, "client_id", None) is not None
        ):
            return None, None
    elif principal not in approval_owner_identities():
        return None, None

    # Prove the selected Autotask company exists through the ordinary governed
    # organization-scoped read path before deriving any client-specific context.
    company = _governed_read_for_identity(
        principal=principal,
        organization=organization,
        assurance=assurance,
        client_id=None,
        capability_name=SERVICE_COMPANY_READ,
        arguments={"resource_id": int(company_id)},
    )
    if not _exact_company_evidence_matches(
        company, requested_company_id=int(company_id),
    ):
        return None, None

    app = _runtime()
    # Prove the owner already has the normal organization-scoped OBSERVE grant for
    # this exact contract capability. JKD-001 remains exact and unchanged.
    base = app.identity_authority.evaluate(
        AuthorityRequest(
            request_id=f"ctx_contract_base_{uuid4().hex}",
            correlation_id=f"corr_contract_base_{uuid4().hex}",
            principal_id=principal,
            organization_id=organization,
            client_id=None,
            capability=capability_name,
            requested_mode=PermissionMode.OBSERVE,
            authentication_assurance=assurance,
        )
    )
    if base.outcome is not AuthorityOutcome.ALLOWED or base.execution_context is None:
        return None, None

    now = datetime.now(timezone.utc)
    expires_at = min(
        base.execution_context.expires_at,
        now + timedelta(minutes=1),
    )
    derived = ExecutionContext(
        context_id=f"ctx_contract_client_{uuid4().hex}",
        correlation_id=f"corr_contract_client_{uuid4().hex}",
        principal_id=principal,
        organization_id=organization,
        client_id=company_id,
        capability=capability_name,
        requested_mode=PermissionMode.OBSERVE,
        maximum_mode=PermissionMode.OBSERVE,
        outcome=AuthorityOutcome.ALLOWED,
        approval_required=False,
        matched_grants=base.execution_context.matched_grants,
        authentication_assurance=assurance,
        issued_at=now,
        expires_at=expires_at,
    )
    contexts = app.identity_authority.contexts
    if contexts is None:
        return None, None
    contexts.put_context(derived)

    audit = app.identity_authority.audit
    if audit is not None:
        audit.append_authority_audit(
            event_type="authority.owner_client_context.derived",
            correlation_id=derived.correlation_id,
            principal_id=principal,
            organization_id=organization,
            capability=capability_name,
            outcome=AuthorityOutcome.ALLOWED.value,
            reason_codes=("OWNER_EXACT_COMPANY_SCOPE_DERIVED",),
        )
    return company_id, derived


def _governed_read(
    *,
    capability_name: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    (
        principal,
        organization,
        assurance,
        client_id,
    ) = _authenticated_identity()
    # Reject an explicit cross-client selector before issuing a governed read.
    # A pre-bound client identity must never use a different company_id,
    # including when the provider happens to return matching-looking rows.
    selected_company = arguments.get("company_id")
    if (
        client_id is not None
        and capability_name in {SERVICE_CONTRACT_SEARCH, SERVICE_CONTRACT_READ}
        and selected_company is not None
        and (
            isinstance(selected_company, bool)
            or str(selected_company).strip() != str(client_id)
        )
    ):
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": ["CLIENT_SCOPE_MISMATCH"],
        }
    client_id, derived_context = _contract_client_context_for_identity(
        principal=principal,
        organization=organization,
        assurance=assurance,
        bound_client_id=client_id,
        capability_name=capability_name,
        arguments=arguments,
    )
    return _governed_read_for_identity(
        principal=principal,
        organization=organization,
        assurance=assurance,
        client_id=client_id,
        capability_name=capability_name,
        arguments=arguments,
        preauthorized_context=derived_context,
    )


def _internal_note_arguments(
    *,
    ticket_id: int,
    note: str,
    title: str = "",
) -> dict[str, Any]:
    if isinstance(ticket_id, bool):
        raise ValueError("ticket_id must be a positive integer")

    try:
        durable_ticket_id = int(ticket_id)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "ticket_id must be a positive integer"
        ) from error

    if durable_ticket_id < 1:
        raise ValueError(
            "ticket_id must be a positive integer"
        )

    description = str(note or "").strip()
    if not description:
        raise ValueError(
            "internal note text is required"
        )
    if len(description) > 8000:
        raise ValueError(
            "internal note text exceeds the bounded MCP limit"
        )

    normalized_title = str(title or "").strip() or "Jason Internal Note"
    if len(normalized_title) > 250:
        raise ValueError(
            "internal note title exceeds the Autotask 250-character limit"
        )

    payload: dict[str, Any] = {
        "ticketID": durable_ticket_id,
        "description": description,
        "noteType": 3,
        "publish": 2,
    }

    payload["title"] = normalized_title

    return {
        "payload": payload,
    }


def _shared_teams_required(app=None):
    """Select the configured shared provider-request approval route.

    Handler failure cannot silently change that route. Independently verified
    exact Owner decisions retain their own existing authorization contracts.
    """
    from jason_runtime.universal_approval_pilot import settings_defaults
    mode, _ = settings_defaults(os.environ)
    if mode not in ("off", "enforced"):
        raise PermissionError("SHARED_TEAMS_APPROVAL_MODE_INVALID")
    return mode == "enforced" or getattr(app, "universal_approval_handler", None) is not None


def _retained_autotask_result(handler, pending, approval_id):
    """Read one exact completed step without issuing a new execution claim."""
    from dataclasses import replace

    proposal = handler.proposals.require(approval_id)
    handler.requests.verify_proposal(proposal)
    original, = handler.requests.steps(approval_id)
    if (proposal.approval_id != approval_id
            or original.capability_name != SERVICE_ENTITY_MUTATE
            or original.principal_id != pending.principal_id
            or original.organization_id != pending.organization_id
            or original.client_id is not None or pending.client_id is not None
            or original.arguments != pending.arguments):
        raise PermissionError("AUTOTASK_RETAINED_REQUEST_CHANGED")
    step = handler.requests.step_result(approval_id, original.execution_id)
    if not step or step.get("status") != "succeeded":
        raise PermissionError("AUTOTASK_RETAINED_STEP_UNPROVEN")
    digest = proposal.plan_fingerprint
    child_id = "planstep-" + hashlib.sha256(
        f"{approval_id}|{original.execution_id}|{digest}".encode()).hexdigest()
    ledger = handler.plan_runner.execution_ledger
    evidence = ledger.evidence(child_id)
    if not evidence or not evidence.get("idempotency_key"):
        raise PermissionError("AUTOTASK_RETAINED_RECEIPT_MISSING")
    # The ledger also checks the current caller's exact typed intent fingerprint.
    completed = ledger.completed_plan_result(
        replace(pending, approval_id=child_id, execution_id=original.execution_id,
                idempotency_key=evidence["idempotency_key"]),
        parent_approval_id=approval_id, plan_fingerprint=digest,
    )
    principal, org, _ = _verified_autotask_owner_principal()
    if (principal, org) != (pending.principal_id, pending.organization_id):
        raise PermissionError("AUTOTASK_RETAINED_IDENTITY_CHANGED")
    projected = _project_action_result(SERVICE_ENTITY_MUTATE, completed.output)
    if projected.get("readback_verified") is not True or projected.get("provider_response_denied"):
        raise PermissionError("AUTOTASK_RETAINED_PROOF_UNAVAILABLE")
    return projected


def _request_shared_teams_approval(
    app, *, capability_name, principal, organization, client_id,
    execution_id, correlation_id, arguments, risk, policy_ids, request_key=None,
):
    """Hand exact server-reviewed intent to the existing approval issuer.

    This path does not create a formal approval, run a provider, or accept
    any caller decision. Missing routes and unknown delivery fail closed.
    """
    from types import SimpleNamespace
    try:
        handler = getattr(app, "universal_approval_handler", None)
        if handler is None:
            raise PermissionError("SHARED_TEAMS_APPROVAL_HANDLER_UNAVAILABLE")
        tenant_id, object_id = _authenticated_microsoft_transport_identity()
        identity = SimpleNamespace(
            microsoft_tenant_id=tenant_id, microsoft_object_id=object_id,
            authentication_assurance="entra-oauth-bearer")
        pending = OrchestrationRequest(
            execution_id=execution_id, correlation_id=correlation_id,
            principal_id=principal, organization_id=organization,
            client_id=client_id, capability_name=capability_name,
            capability_version=None, requested_mode="deterministic",
            orchestration_mode=OrchestrationMode.EXECUTE,
            authority_allowed=False, approval_present=False, risk=risk,
            data_handling=DataHandlingPolicy(
                classification="internal", hosted_processing_allowed=False,
                retention_allowed=False),
            budget=ExecutionBudget(
                maximum_estimated_cost=Decimal("1.00"), maximum_attempts=1),
            arguments=arguments, requester_kind="human",
            permission_mode="execute", policy_ids=policy_ids,
        )
        result = handler.request_approval(request=pending, identity=identity,
                                          reuse_intent=True, request_key=request_key)
        if (not result.get("approval_id") or
                (not result.get("delivered") and result.get("retained") is not True)):
            raise RuntimeError("canonical approval delivery not verified")
    except (PermissionError, ValueError, LookupError, RuntimeError, OSError) as exc:
        reason = str(exc)
        reason_code = reason if re.fullmatch(r"REQUEST_[A-Z0-9_]{1,96}", reason) else type(exc).__name__
        return {
            "status": "blocked", "capability": capability_name,
            "error_code": "SHARED_TEAMS_APPROVAL_NOT_AVAILABLE",
            "reason_codes": [reason_code],
            "correlation_id": correlation_id, "executed": False,
        }
    state = result.get("status", "awaiting_approval")
    instruction = "Review the existing approval card in Teams. Do not resubmit the action."
    if state == "completed":
        instruction = "The retained plan completed. This request did not repeat the action."
    elif state in {"denied", "expired", "cancelled", "changes_requested"}:
        instruction = "This exact request is closed. A deliberately new operation needs a fresh request key and a new approval."
    elif state in {"blocked", "indeterminate"}:
        instruction = "The existing request is retained. Reconcile its recorded outcome before a new operation."
    response = {
        "status": state, "capability": capability_name,
        "approval_id": result["approval_id"], "channel": "microsoft_teams",
        "correlation_id": correlation_id, "executed": False, "request_only": True,
        "retained": result.get("retained") is True,
        "reason_codes": [result["reason_code"]] if result.get("reason_code") else [],
        "instruction": instruction,
    }
    if capability_name == SERVICE_ENTITY_MUTATE and state == "completed":
        try:
            if result.get("retained") is not True:
                raise PermissionError("AUTOTASK_RETAINED_RECEIPT_REQUIRED")
            response["result"] = _retained_autotask_result(handler, pending, result["approval_id"])
        except (AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError, sqlite3.Error):
            response.update(status="indeterminate", error_code="AUTOTASK_RETAINED_RESULT_UNAVAILABLE",
                            instruction="Verify the original receipt before any further action.")
    return response


def _governed_internal_note_create(
    *,
    ticket_id: int,
    note: str,
    title: str = "",
) -> dict[str, Any]:
    """Create one internal Autotask note through the governed write path."""

    if not autotask_internal_note_mcp_surface_enabled():
        return {
            "status": "rejected",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "error_code": "internal_note_write_surface_disabled",
        }

    app = _runtime()

    (
        principal,
        organization,
        assurance,
        client_id,
    ) = _authenticated_write_identity()

    # AOT Owner is intentionally organization-scoped in the first
    # internal-note pilot. Exact principal authority plus Autotask
    # requester impersonation remains mandatory. A later Tech scope
    # model can add client restrictions without redefining Owner.
    try:
        capability = app.capabilities.get_current(
            capability_name=SERVICE_TICKET_NOTE_CREATE
        )
    except LookupError:
        return {
            "status": "rejected",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "error_code": "internal_note_capability_not_active",
        }

    if (
        str(
            capability.metadata.get(
                "mcp_action_enabled",
                "",
            )
        ).casefold()
        != "true"
    ):
        return {
            "status": "rejected",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "error_code": "internal_note_mcp_not_approved",
        }

    arguments = _internal_note_arguments(
        ticket_id=ticket_id,
        note=note,
        title=title,
    )

    execution_id = f"exec_mcp_write_{uuid4().hex}"
    correlation_id = f"corr_mcp_write_{uuid4().hex}"

    authority_request = AuthorityRequest(
        request_id=execution_id,
        correlation_id=correlation_id,
        principal_id=principal,
        organization_id=organization,
        client_id=client_id,
        capability=SERVICE_TICKET_NOTE_CREATE,
        requested_mode=PermissionMode.EXECUTE,
        authentication_assurance=assurance,
    )

    decision = app.identity_authority.evaluate(
        authority_request
    )

    approval_present = False
    approval_id: str | None = None
    idempotency_key = f"idem_mcp_write_{uuid4().hex}"

    if decision.outcome is AuthorityOutcome.APPROVAL_REQUIRED:
        if _shared_teams_required(app):
            return _request_shared_teams_approval(
                app, capability_name=SERVICE_TICKET_NOTE_CREATE,
                principal=principal, organization=organization, client_id=client_id,
                execution_id=execution_id, correlation_id=correlation_id,
                arguments=arguments, risk="high",
                policy_ids=("mcp-autotask-internal-note-v1",))
        imperative_approval = (
            str(
                capability.metadata.get(
                    "conversation_authenticated_imperative_is_approval",
                    "",
                )
            ).casefold()
            == "true"
        )

        if not imperative_approval:
            return {
                "status": "approval_required",
                "capability": SERVICE_TICKET_NOTE_CREATE,
                "reason_codes": list(decision.reason_codes),
                "correlation_id": correlation_id,
            }

        approval_repository = getattr(
            app.identity_authority,
            "approvals",
            None,
        )
        approval_writer = getattr(
            approval_repository,
            "put",
            None,
        )

        if not callable(approval_writer):
            return {
                "status": "denied",
                "capability": SERVICE_TICKET_NOTE_CREATE,
                "reason_codes": [
                    "APPROVAL_PERSISTENCE_UNAVAILABLE",
                ],
                "correlation_id": correlation_id,
            }

        reservation = _governed_execution_ledger().reserve_approval(
            principal_id=principal,
            organization_id=organization,
            client_id=client_id,
            capability_name=SERVICE_TICKET_NOTE_CREATE,
            arguments=arguments,
            request_id=execution_id,
            ttl_seconds=300,
        )
        approval_id = reservation.approval_id
        idempotency_key = reservation.idempotency_key
        if reservation.created:
            now = datetime.now(timezone.utc)
            approval_writer(
                ApprovalRecord(
                    approval_id=approval_id,
                    request_id=execution_id,
                    capability=SERVICE_TICKET_NOTE_CREATE,
                    organization_id=organization,
                    client_id=client_id,
                    requested_by=principal,
                    status="approved",
                    decided_by=principal,
                    decided_at=now,
                    expires_at=reservation.expires_at,
                )
            )

        decision = app.identity_authority.evaluate(
            AuthorityRequest(
                request_id=reservation.request_id,
                correlation_id=correlation_id,
                principal_id=principal,
                organization_id=organization,
                client_id=client_id,
                capability=SERVICE_TICKET_NOTE_CREATE,
                requested_mode=PermissionMode.EXECUTE,
                authentication_assurance=assurance,
                approval_id=approval_id,
            )
        )

        approval_present = True

    if decision.outcome is not AuthorityOutcome.ALLOWED:
        return {
            "status": "denied",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "reason_codes": list(decision.reason_codes),
            "correlation_id": correlation_id,
        }

    context = decision.execution_context

    if context is None:
        return {
            "status": "denied",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "reason_codes": [
                "AUTHORITY_CONTEXT_MISSING",
            ],
            "correlation_id": correlation_id,
        }

    # A write grant that does not require explicit approval is a
    # configuration error for this MCP surface. Fail closed rather
    # than treating execute authority alone as sufficient.
    if not context.approval_required:
        return {
            "status": "denied",
            "capability": SERVICE_TICKET_NOTE_CREATE,
            "reason_codes": [
                "WRITE_GRANT_MUST_REQUIRE_APPROVAL",
            ],
            "correlation_id": correlation_id,
        }

    request = OrchestrationRequest(
        execution_id=execution_id,
        correlation_id=correlation_id,
        principal_id=principal,
        organization_id=organization,
        client_id=client_id,
        capability_name=SERVICE_TICKET_NOTE_CREATE,
        capability_version=None,
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,
        approval_present=(
            approval_present
            or context.approval_required
        ),
        risk="high",
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
            retention_allowed=False,
        ),
        budget=ExecutionBudget(
            maximum_estimated_cost=Decimal("1.00"),
            maximum_attempts=1,
        ),
        arguments=arguments,
        requester_kind="human",
        permission_mode="execute",
        policy_ids=(
            "mcp-autotask-internal-note-v1",
        ),
        authority_context_id=context.context_id,
        idempotency_key=idempotency_key,
        approval_id=approval_id,
    )

    result = app.governed_orchestrator.execute(
        request
    )

    output = result.output
    data = (
        output.get("data")
        if isinstance(output, Mapping)
        else None
    )

    note_id = None
    if isinstance(data, Mapping):
        for key in (
            "itemId",
            "itemID",
            "id",
        ):
            value = data.get(key)
            if value is not None:
                note_id = _safe(value)
                break

    return {
        "status": result.status.value,
        "stage": result.stage.value,
        "capability": result.capability_name,
        "provider": result.provider_id,
        "reason_codes": list(result.reason_codes),
        "error_code": result.error_code,
        "correlation_id": result.correlation_id,
        "note_id": note_id,
        "provider_write_attempts": result.attempts,
    }


def _governed_read_for_identity(
    *,
    principal: str,
    organization: str,
    assurance: str,
    client_id: str | None,
    capability_name: str,
    arguments: Mapping[str, Any],
    preauthorized_context: ExecutionContext | None = None,
) -> dict[str, Any]:
    app = _runtime()

    execution_id = f"exec_mcp_{uuid4().hex}"
    correlation_id = (
        preauthorized_context.correlation_id
        if preauthorized_context is not None
        else f"corr_mcp_{uuid4().hex}"
    )

    if preauthorized_context is None:
        decision = app.identity_authority.evaluate(
            AuthorityRequest(
                request_id=execution_id,
                correlation_id=correlation_id,
                principal_id=principal,
                organization_id=organization,
                client_id=client_id,
                capability=capability_name,
                requested_mode=PermissionMode.OBSERVE,
                authentication_assurance=assurance,
            )
        )
        if decision.outcome is not AuthorityOutcome.ALLOWED:
            return {
                "status": "denied",
                "capability": capability_name,
                "reason_codes": list(decision.reason_codes),
                "correlation_id": correlation_id,
            }
        context = decision.execution_context
    else:
        context = preauthorized_context
        exact = (
            context.outcome is AuthorityOutcome.ALLOWED
            and context.principal_id == principal
            and context.organization_id == organization
            and context.client_id == client_id
            and context.capability == capability_name
            and context.requested_mode is PermissionMode.OBSERVE
            and context.maximum_mode is PermissionMode.OBSERVE
            and context.authentication_assurance == assurance
        )
        if not exact:
            return {
                "status": "denied",
                "capability": capability_name,
                "reason_codes": ["DERIVED_AUTHORITY_CONTEXT_SCOPE_MISMATCH"],
                "correlation_id": correlation_id,
            }

    if context is None:
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": ["AUTHORITY_CONTEXT_MISSING"],
            "correlation_id": correlation_id,
        }

    request = OrchestrationRequest(
        execution_id=execution_id,
        correlation_id=correlation_id,
        principal_id=principal,
        organization_id=organization,
        client_id=client_id,
        capability_name=capability_name,
        capability_version=None,
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,
        approval_present=context.approval_required,
        risk="low",
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
            retention_allowed=False,
        ),
        budget=ExecutionBudget(
            maximum_estimated_cost=Decimal("1.00"),
            maximum_attempts=1,
        ),
        arguments=dict(arguments),
        requester_kind="human",
        permission_mode="observe",
        policy_ids=("mcp-read-pilot-v1",),
        authority_context_id=context.context_id,
    )

    result = app.governed_orchestrator.execute(request)

    return {
        "status": result.status.value,
        "stage": result.stage.value,
        "capability": result.capability_name,
        "provider": result.provider_id,
        "reason_codes": list(result.reason_codes),
        "error_code": result.error_code,
        "correlation_id": result.correlation_id,
        "evidence": (
            sanitize_site_variables_for_principal(
                result.output if isinstance(result.output, Mapping) else {},
                permission_mode=(
                    "administer"
                    if app.identity_authority.evaluate(
                        AuthorityRequest(
                            request_id=f"{execution_id}-disclosure",
                            correlation_id=correlation_id,
                            principal_id=principal,
                            organization_id=organization,
                            client_id=client_id,
                            capability=capability_name,
                            requested_mode=PermissionMode.ADMINISTER,
                            authentication_assurance=assurance,
                        )
                    ).outcome is AuthorityOutcome.ALLOWED
                    else "observe"
                ),
                requested_name=str(
                    arguments.get("variable_name")
                    or arguments.get("name")
                    or ""
                ).strip()
                or None,
            )
            if capability_name == "management.site.variable.list"
            else _project_endpoint_search(result.output)
            if capability_name == "endpoint.device.search"
            else _project_endpoint_read(result.output)
            if capability_name == "endpoint.device.read"
            else _project_endpoint_audit(result.output)
            if capability_name == "endpoint.audit.read"
            else _project_endpoint_collection(
                result.output,
                collection_kind="alerts",
            )
            if capability_name == "endpoint.alert.search"
            else _project_endpoint_collection(
                result.output,
                collection_kind="software",
            )
            if capability_name == "endpoint.software.search"
            else _project_endpoint_collection(
                result.output,
                collection_kind="patches",
            )
            if capability_name == "endpoint.patch.search"
            else _project_dynamic_evidence(
                capability_name,
                result.output,
            )
            if capability_name == "automation.component.search"
            else _project_print_meter_usage_search(result.output)
            if capability_name == "print.meter.usage.search"
            else _project_print_fleet_usage_report(result.output)
            if capability_name == "print.fleet.usage.rank"
            else _safe(dict(result.output))
        ),
    }


def _repair_kfs_device_projection_pagination(evidence: Any) -> Any:
    """Never mark a 100-entry MCP-bound KFS page as a complete larger fleet.

    The underlying KFS DeviceList contract supplies matched_count and an
    absolute zero-based offset. Generic evidence projection may cap rich
    device entries without updating next_offset/complete. Correct *metadata
    only*; do not widen disclosure or synthesize device records.
    """
    if not isinstance(evidence, Mapping):
        return evidence
    data = evidence.get("data")
    if not isinstance(data, Mapping):
        return evidence
    devices = data.get("devices")
    offset = data.get("offset")
    matched = data.get("matched_count")
    if (
        not isinstance(devices, list)
        or type(offset) is not int
        or type(matched) is not int
        or offset < 0 or matched < 0
    ):
        return evidence
    actual_count = len(devices)
    if devices and devices[-1] == "[collection-bounded]":
        actual_count -= 1
    next_offset = offset + actual_count
    if data.get("complete") is True and next_offset < matched:
        fixed_data = dict(data)
        fixed_data["complete"] = False
        fixed_data["next_offset"] = next_offset
        fixed_data["projection_bounded"] = True
        fixed_data["returned_device_count"] = actual_count
        fixed_evidence = dict(evidence)
        fixed_evidence["data"] = fixed_data
        return fixed_evidence
    return evidence


def _project_print_meter_usage_search(output: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve the governed fleet dataset without weakening global MCP bounds.

    Generic MCP projection intentionally bounds arbitrary lists to 100 items.
    ``print.meter.usage.search`` is different: its provider/runtime contract
    already validates a bounded ``limit`` of at most 1000 and the open-world
    analytics path requires the complete selected fleet before ranking. Keep
    that capability-specific collection intact up to the source contract while
    retaining normal recursive secret redaction for every record and all other
    fields.
    """
    root = dict(output or {})
    raw_data = root.pop("data", None)
    projected = _safe(root)
    if not isinstance(projected, Mapping):
        projected = {}
    result = dict(projected)

    if not isinstance(raw_data, Mapping):
        result["data"] = _safe(raw_data)
        return result

    data = dict(raw_data)
    raw_records = data.pop("records", None)
    safe_data = _safe(data)
    if not isinstance(safe_data, Mapping):
        safe_data = {}
    safe_data = dict(safe_data)

    if isinstance(raw_records, (list, tuple)):
        maximum = 1000
        safe_data["records"] = [
            _safe(item) for item in raw_records[:maximum]
        ]
        if len(raw_records) > maximum:
            safe_data["records_bounded"] = True
            safe_data["records_available"] = len(raw_records)
    else:
        safe_data["records"] = _safe(raw_records)

    result["data"] = safe_data
    return result


def _project_print_fleet_usage_report(output: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve complete, source-validated fleet lists with per-row redaction.

    Generic MCP projection truncates arbitrary lists to 100. A report must
    retain every source-reconciled device, or fail closed on impossible bounds.
    """
    root = dict(output or {})
    raw_data = root.pop("data", None)
    projected = _safe(root)
    result = dict(projected) if isinstance(projected, Mapping) else {}
    if not isinstance(raw_data, Mapping):
        result["data"] = _safe(raw_data)
        return result
    data = dict(raw_data)
    collections = {}
    for field in ("ranked_devices", "listed_devices", "exceptions"):
        if field not in data:
            continue
        records = data.pop(field)
        if not isinstance(records, (list, tuple)) or len(records) > 1000:
            raise ValueError("governed fleet report collection exceeds exact source bounds")
        collections[field] = [_safe(item) for item in records]
    safe_data = _safe(data)
    safe_data = dict(safe_data) if isinstance(safe_data, Mapping) else {}
    safe_data.update(collections)
    result["data"] = safe_data
    return result


def _is_canonical_uuid(value: object) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    try:
        return str(UUID(text)) == text.casefold()
    except ValueError:
        return False


def _correlation_collection(
    result: Mapping[str, Any],
    *keys: str,
) -> list[Mapping[str, Any]]:
    evidence = result.get("evidence")
    if not isinstance(evidence, Mapping):
        return []

    direct_items = evidence.get("items")
    if isinstance(direct_items, list):
        return [item for item in direct_items if isinstance(item, Mapping)]

    data = evidence.get("data")
    if not isinstance(data, Mapping):
        return []

    for key in keys:
        values = data.get(key)
        if isinstance(values, list):
            return [item for item in values if isinstance(item, Mapping)]

    provider_data = data.get("provider_data")
    if isinstance(provider_data, Mapping):
        for key in keys:
            values = provider_data.get(key)
            if isinstance(values, list):
                return [item for item in values if isinstance(item, Mapping)]

    return []


def _correlation_failure(
    *,
    error_code: str,
    reason: str,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return {
        "status": "failed",
        "stage": "failed",
        "capability": "endpoint.security.detection.read",
        "provider": None,
        "reason_codes": [reason],
        "error_code": error_code,
        "correlation_id": correlation_id or f"corr_mcp_{uuid4().hex}",
        "evidence": {},
    }


def _governed_datto_threat_correlation_read(
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    resource_id = str(
        arguments.get("resource_id")
        or arguments.get("device_uid")
        or ""
    ).strip()
    threat_reference = str(
        arguments.get("threat_reference")
        or (
            arguments.get("alert_id")
            if not _is_canonical_uuid(arguments.get("alert_id"))
            else ""
        )
        or ""
    ).strip()
    requested_drmm_alert_uid = str(
        arguments.get("drmm_alert_uid") or ""
    ).strip()

    if not resource_id:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_DEVICE_REQUIRED",
            reason="DATTO_THREAT_CORRELATION_DEVICE_REQUIRED",
        )
    if not threat_reference:
        return _correlation_failure(
            error_code="DATTO_THREAT_REFERENCE_REQUIRED",
            reason="DATTO_THREAT_REFERENCE_REQUIRED",
        )

    status_result = _governed_read(
        capability_name="endpoint.security.status.read",
        arguments={"resource_id": resource_id},
    )
    if status_result.get("status") != "succeeded":
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_STATUS_READ_FAILED",
            reason="DATTO_THREAT_CORRELATION_STATUS_READ_FAILED",
            correlation_id=str(status_result.get("correlation_id") or ""),
        )

    status_matches = _correlation_collection(
        status_result,
        "resource_matches",
    )
    exact_status = [
        item
        for item in status_matches
        if str(item.get("resource_id") or "").strip() == resource_id
        and str(item.get("agent_id") or "").strip()
    ]
    if len(exact_status) != 1:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_EDR_IDENTITY_AMBIGUOUS",
            reason="DATTO_THREAT_CORRELATION_EDR_IDENTITY_AMBIGUOUS",
        )
    agent_id = str(exact_status[0]["agent_id"]).strip()

    open_result = _governed_read(
        capability_name="endpoint.alert.search",
        arguments={"resource_id": resource_id},
    )
    open_alerts = (
        _correlation_collection(open_result, "alerts")
        if open_result.get("status") == "succeeded"
        else []
    )

    def matching_drmm(items: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        matches: list[Mapping[str, Any]] = []
        for item in items:
            context = item.get("alertContext")
            source = item.get("alertSourceInfo")
            if not isinstance(context, Mapping) or not isinstance(source, Mapping):
                continue
            if str(context.get("esAlertId") or "").strip() != threat_reference:
                continue
            if str(source.get("deviceUid") or "").strip() != resource_id:
                continue
            if requested_drmm_alert_uid and (
                str(item.get("alertUid") or "").strip()
                != requested_drmm_alert_uid
            ):
                continue
            matches.append(item)
        return matches

    drmm_matches = matching_drmm(open_alerts)
    history_result: Mapping[str, Any] | None = None
    if not drmm_matches:
        history_result = _governed_read(
            capability_name="endpoint.alert.history.search",
            arguments={"resource_id": resource_id},
        )
        if history_result.get("status") != "succeeded":
            return _correlation_failure(
                error_code="DATTO_THREAT_CORRELATION_ALERT_HISTORY_FAILED",
                reason="DATTO_THREAT_CORRELATION_ALERT_HISTORY_FAILED",
                correlation_id=str(history_result.get("correlation_id") or ""),
            )
        drmm_matches = matching_drmm(
            _correlation_collection(history_result, "alerts")
        )

    if len(drmm_matches) == 0:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_DRMM_ALERT_NOT_FOUND",
            reason="DATTO_THREAT_CORRELATION_DRMM_ALERT_NOT_FOUND",
        )
    if len(drmm_matches) != 1:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_DRMM_ALERT_AMBIGUOUS",
            reason="DATTO_THREAT_CORRELATION_DRMM_ALERT_AMBIGUOUS",
        )
    drmm_alert = drmm_matches[0]

    detections_result = _governed_read(
        capability_name="endpoint.security.detection.search",
        arguments={"agent_id": agent_id, "limit": 200},
    )
    if detections_result.get("status") != "succeeded":
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_DETECTION_SEARCH_FAILED",
            reason="DATTO_THREAT_CORRELATION_DETECTION_SEARCH_FAILED",
            correlation_id=str(detections_result.get("correlation_id") or ""),
        )
    detections = _correlation_collection(
        detections_result,
        "alerts",
    )

    try:
        correlated = correlate_drmm_threat_to_edr_detection(
            threat_reference=threat_reference,
            drmm_alert=drmm_alert,
            edr_detections=detections,
            device_uid=resource_id,
            agent_id=agent_id,
        )
    except AmbiguousThreatCorrelationError:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_EDR_ALERT_AMBIGUOUS",
            reason="DATTO_THREAT_CORRELATION_EDR_ALERT_AMBIGUOUS",
        )
    except ThreatCorrelationError:
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_EDR_ALERT_NOT_FOUND",
            reason="DATTO_THREAT_CORRELATION_EDR_ALERT_NOT_FOUND",
        )

    detail = _governed_read(
        capability_name="endpoint.security.detection.read",
        arguments={"alert_id": correlated.edr_alert_id},
    )
    if detail.get("status") != "succeeded":
        return _correlation_failure(
            error_code="DATTO_THREAT_CORRELATION_DETAIL_READ_FAILED",
            reason="DATTO_THREAT_CORRELATION_DETAIL_READ_FAILED",
            correlation_id=str(detail.get("correlation_id") or ""),
        )

    result = dict(detail)
    result["correlation"] = {
        "threat_reference": correlated.threat_reference,
        "drmm_alert_uid": correlated.drmm_alert_uid,
        "edr_alert_id": correlated.edr_alert_id,
        "device_uid": correlated.device_uid,
        "agent_id": correlated.agent_id,
        "event_delta_seconds": correlated.event_delta_seconds,
        "basis": correlated.basis,
        "fail_closed": True,
    }
    return result


_AUTOTASK_OWNER_PROTECTED_KEYS = frozenset({
    "password", "secret", "apikey", "accesstoken", "refreshtoken",
    "credential", "clientsecret", "privatekey", "authorization", "apiintegrationcode",
})


def _owner_authorized_provider_response(value: Any) -> tuple[Any, tuple[str, ...]]:
    """Preserve complete provider data; explicitly protect credential material.

    Unlike ordinary technician-safe projections, Owner API responses are not
    silently capped at 80 keys, 100 records, or eight nesting levels.
    """
    redacted: list[str] = []
    def clean(node, path):
        if isinstance(node, Mapping):
            output = {}
            for key, child in node.items():
                if not isinstance(key, str):
                    raise ValueError("AUTOTASK_OWNER_RESPONSE_KEY_INVALID")
                subpath = f"{path}.{key}" if path else key
                if key.casefold().replace("-", "").replace("_", "") in _AUTOTASK_OWNER_PROTECTED_KEYS:
                    redacted.append(subpath)
                    output[key] = "[protected credential]"
                else:
                    output[key] = clean(child, subpath)
            return output
        if isinstance(node, (list, tuple)):
            return [clean(child, f"{path}[{i}]") for i, child in enumerate(node)]
        if node is None or isinstance(node, (str, int, bool)):
            return node
        if isinstance(node, float):
            if node != node or node in (float("inf"), float("-inf")):
                raise ValueError("AUTOTASK_OWNER_RESPONSE_NUMBER_INVALID")
            return node
        raise ValueError("AUTOTASK_OWNER_RESPONSE_TYPE_INVALID")
    return clean(value, ""), tuple(redacted)


def _project_action_result(
    capability_name: str,
    output: Mapping[str, Any],
) -> dict[str, Any]:
    """Expose only capability-specific verified action evidence."""

    data = output.get("data")

    if not isinstance(data, Mapping):
        data = {}

    result: dict[str, Any] = {
        "raw_provider_evidence_exposed": False,
    }

    if capability_name == SERVICE_ENTITY_MUTATE:
        verification = data.get("jasonVerification")
        if not isinstance(verification, Mapping):
            result["verification_available"] = False
            return result
        result["verification_available"] = True
        result["readback_verified"] = verification.get("readbackVerified") is True
        result["resource_id"] = _safe(verification.get("resourceId"))
        result["entity"] = _safe(verification.get("entity"))
        result["operation"] = _safe(verification.get("operation"))
        result["fields_verified"] = _safe(verification.get("fieldsVerified"))
        result["fields_not_verified"] = _safe(verification.get("fieldsNotVerified"))
        result["provider_accepted"] = verification.get("providerAccepted") is True
        result["verification_kind"] = _safe(verification.get("verificationKind"))
        if isinstance(data.get("providerResponse"), (Mapping, list)):
            raw_data = data["providerResponse"]
        else:
            raw_data = {k: v for k, v in data.items() if k != "jasonVerification"}
        if raw_data or "providerResponse" in data:
            try:
                verified_owner, verified_org, _ = _verified_autotask_owner_principal()
                principal, organization, assurance, client_id = _authenticated_write_identity()
                if (principal != verified_owner or organization != verified_org or
                        assurance != "entra-oauth-bearer" or client_id is not None):
                    raise PermissionError("AUTOTASK_GENERIC_OWNER_DISCLOSURE_DENIED")
            except (PermissionError, ValueError, RuntimeError, LookupError, OSError, AttributeError):
                result["provider_response_denied"] = "owner_identity_not_verified"
                return result
            full_response, protected_fields = _owner_authorized_provider_response(raw_data)
            result["provider_response"] = full_response
            if verification.get("nextPage"):
                result["next_page"] = verification["nextPage"]
            result["protected_credential_fields"] = list(protected_fields)
            result["raw_provider_evidence_exposed"] = not bool(protected_fields)
        return result

    if capability_name == "service.ticket.create":
        verification = data.get("jasonVerification")

        if not isinstance(verification, Mapping):
            result["verification_available"] = False
            return result

        result["verification_available"] = True
        result["readback_verified"] = bool(verification.get("readbackVerified"))
        ticket_id = verification.get("ticketId")
        if ticket_id is not None:
            result["ticket_id"] = _safe(ticket_id)
        fields = verification.get("verifiedFields")
        if isinstance(fields, (list, tuple)):
            result["verified_fields"] = [str(value) for value in fields[:20]]
        return result

    if capability_name in {
        "service.ticket.note.create",
        "service.ticket.note.update",
    }:
        verification = data.get("jasonVerification")

        if not isinstance(verification, Mapping):
            result["verification_available"] = False
            return result

        result["verification_available"] = True
        result["readback_verified"] = bool(
            verification.get("readbackVerified")
        )

        note_id = verification.get("ticketNoteId")

        if note_id is not None:
            result["ticket_note_id"] = _safe(note_id)

        result["impersonator_recorded"] = bool(
            verification.get("impersonatorRecorded")
        )

        return result

    if capability_name == "service.ticket.update":
        verification = data.get("jasonVerification")

        if not isinstance(verification, Mapping):
            result["verification_available"] = False
            return result

        result["verification_available"] = True
        result["readback_verified"] = bool(
            verification.get("readbackVerified")
        )

        ticket_id = verification.get("ticketId")

        if ticket_id is not None:
            result["ticket_id"] = _safe(ticket_id)

        fields = verification.get("verifiedFields")

        if isinstance(fields, (list, tuple)):
            result["verified_fields"] = [
                str(value)
                for value in fields[:20]
            ]
            result["verified_fields_bounded"] = (
                len(fields) > 20
            )

        return result

    if capability_name in {
        "service.product.create",
        "service.product.update",
        "service.product.vendor.create",
        "service.product.vendor.update",
        "service.service.create",
        "service.service.update",
        "service.service.bundle.create",
        "service.service.bundle.update",
        "service.purchase.order.create",
        "service.purchase.order.update",
        "service.purchase.order.item.create",
        "service.purchase.order.item.update",
        "service.purchase.order.receive",
        "service.ticket.charge.create",
        "service.ticket.charge.update",
    }:
        verification = data.get("jasonVerification")
        if not isinstance(verification, Mapping):
            result["verification_available"] = False
            return result
        result["verification_available"] = True
        result["readback_verified"] = bool(verification.get("readbackVerified"))
        if verification.get("resourceId") is not None:
            result["resource_id"] = _safe(verification.get("resourceId"))
        if verification.get("entity") is not None:
            result["entity"] = _safe(verification.get("entity"))
        return result

    if capability_name == "endpoint.alert.resolve":
        for source in (
            "status",
            "alert_uid",
            "device_uid",
            "resolved",
            "already_resolved",
            "mutation_performed",
            "readback_verified",
        ):
            if source in data:
                result[source] = _safe(data.get(source))
        return result

    if capability_name == "endpoint.security.scan.start":
        for source in (
            "status",
            "resource_id",
            "agent_id",
            "scan_type",
            "task_name",
            "task_id",
            "provider_accepted",
            "readback_required",
        ):
            if source in data:
                result[source] = _safe(data.get(source))
        return result

    if capability_name == "automation.component.execute":
        for source, target in (
            ("status", "status"),
            ("job_status", "job_status"),
            ("readback_verified", "readback_verified"),
            ("completion_verified", "completion_verified"),
            ("allowlist_name", "allowlist_name"),
        ):
            if source in data:
                result[target] = _safe(data.get(source))

        job_uid = str(
            data.get("job_uid") or ""
        ).strip()
        device_uid = str(
            data.get("device_uid") or ""
        ).strip()
        component_uid = str(
            data.get("component_uid") or ""
        ).strip()
        component_name = str(
            data.get("component_name") or ""
        ).strip()

        if job_uid:
            result["job_uid"] = _safe(job_uid)
            result["job_read_arguments"] = {
                "resource_id": job_uid,
            }

        if device_uid:
            result["device_uid"] = _safe(device_uid)

        if component_uid:
            result["component_uid"] = _safe(
                component_uid
            )

        if component_name:
            result["component_name"] = _safe(
                component_name
            )

        if job_uid and device_uid and component_uid:
            result["output_read_arguments"] = {
                "resource_id": job_uid,
                "device_uid": device_uid,
                "component_uid": component_uid,
                "stream": "stdout",
            }
            result["follow_up_contract"] = {
                "poll_same_job": True,
                "read_output_after_terminal": True,
                "do_not_redispatch": True,
            }

        result["job_reference_present"] = bool(job_uid)

        return result

    result["result_exposed"] = False
    return result



def _canonical_datto_component_search_arguments(
    arguments: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Use one stable provider page size while Jason completes the catalog."""

    normalized = dict(arguments or {})

    # Provider page navigation is internal to Jason. Every conversational
    # component lookup begins at Datto page zero and Jason follows all pages
    # before applying the requested name filter.
    normalized["page"] = 0
    normalized["max"] = 100

    return normalized


def _resolve_live_datto_component_record(
    component_name: object,
) -> Mapping[str, Any]:
    """Resolve one exact component through complete governed catalog discovery."""

    requested_name = str(component_name or "").strip()
    if not requested_name:
        raise ValueError("DATTO_COMPONENT_NAME_REQUIRED")

    lookup = _governed_read(
        capability_name="automation.component.search",
        arguments=_canonical_datto_component_search_arguments(
            {"name": requested_name}
        ),
    )
    if lookup.get("status") != "succeeded":
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")
    evidence = lookup.get("evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")
    # automation.component.search is projected by the MCP read boundary with
    # normalized resource_matches at the evidence root. Older internal callers
    # expected those fields under evidence.data. Accept both governed shapes;
    # never fall back to raw provider pages.
    nested = evidence.get("data")
    catalog = nested if isinstance(nested, Mapping) else evidence
    if catalog.get("discovery_complete") is not True:
        raise ValueError("DATTO_COMPONENT_CATALOG_DISCOVERY_INCOMPLETE")
    matches = catalog.get("resource_matches")
    if not isinstance(matches, (list, tuple)):
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")

    exact: list[Mapping[str, Any]] = []
    for item in matches:
        if not isinstance(item, Mapping):
            continue
        live_name = str(item.get("name") or "").strip()
        if live_name.casefold() != requested_name.casefold():
            continue
        live_uid = str(item.get("resource_id") or "").strip()
        if not live_uid:
            raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")
        exact.append(dict(item))

    if not exact:
        raise ValueError("DATTO_COMPONENT_NAME_MISMATCH")
    unique = {
        (
            str(item.get("resource_id") or "").strip(),
            str(item.get("name") or "").strip().casefold(),
        )
        for item in exact
    }
    if len(unique) != 1:
        raise ValueError("DATTO_COMPONENT_CATALOG_AMBIGUOUS")
    return exact[0]


def _resolve_live_datto_component_name(
    component_name: object,
) -> tuple[str, str]:
    record = _resolve_live_datto_component_record(component_name)
    return (
        str(record.get("resource_id") or "").strip(),
        str(record.get("name") or "").strip(),
    )


def _resolve_live_datto_component_uid(
    component_uid: object,
) -> tuple[str, str]:
    """Resolve one exact component UID through complete governed catalog discovery."""

    requested_uid = str(component_uid or "").strip()
    if not requested_uid:
        raise ValueError("DATTO_COMPONENT_IDENTITY_REQUIRED")

    lookup = _governed_read(
        capability_name="automation.component.search",
        arguments=_canonical_datto_component_search_arguments({}),
    )
    if lookup.get("status") != "succeeded":
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")

    evidence = lookup.get("evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")

    nested = evidence.get("data")
    catalog = nested if isinstance(nested, Mapping) else evidence
    if catalog.get("discovery_complete") is not True:
        raise ValueError("DATTO_COMPONENT_CATALOG_DISCOVERY_INCOMPLETE")

    matches = catalog.get("resource_matches")
    if not isinstance(matches, (list, tuple)):
        raise ValueError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")

    exact: list[tuple[str, str]] = []
    for item in matches:
        if not isinstance(item, Mapping):
            continue
        live_uid = str(item.get("resource_id") or "").strip()
        if live_uid != requested_uid:
            continue
        live_name = str(item.get("name") or "").strip()
        if not live_name:
            raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")
        exact.append((live_uid, live_name))

    if not exact:
        raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")

    unique = {
        (uid, name.casefold())
        for uid, name in exact
    }
    if len(unique) != 1:
        raise ValueError("DATTO_COMPONENT_CATALOG_AMBIGUOUS")

    return exact[0]


def _verify_managed_datto_component_target(
    device_uid: object,
) -> str:
    """Verify one exact Datto target through Jason's governed read path."""

    requested = str(device_uid or "").strip()
    if not requested:
        raise ValueError("DATTO_COMPONENT_TARGET_REQUIRED")

    lookup = _governed_read(
        capability_name="endpoint.device.read",
        arguments={"resource_id": requested},
    )

    if lookup.get("status") != "succeeded":
        raise ValueError("DATTO_COMPONENT_TARGET_LOOKUP_FAILED")

    evidence = lookup.get("evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError("DATTO_COMPONENT_TARGET_LOOKUP_FAILED")

    record = evidence.get("record")
    if not isinstance(record, Mapping):
        raise ValueError("DATTO_COMPONENT_TARGET_LOOKUP_FAILED")

    observed = str(record.get("resource_id") or "").strip()
    if observed != requested:
        raise ValueError("DATTO_COMPONENT_TARGET_IDENTITY_MISMATCH")

    if record.get("deleted") is True or record.get("suspended") is True:
        raise ValueError("DATTO_COMPONENT_TARGET_NOT_ACTIVE")

    return observed


def _exact_ticket_record_for_work_start(ticket_id: int) -> Mapping[str, Any]:
    result = _governed_read(
        capability_name="service.ticket.read",
        arguments={"ticket_id": ticket_id},
    )
    if result.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_WORK_START_READ_FAILED")
    evidence = result.get("evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError("AUTOTASK_TICKET_WORK_START_READ_FAILED")
    data = evidence.get("data")
    if not isinstance(data, Mapping):
        raise ValueError("AUTOTASK_TICKET_WORK_START_READ_FAILED")
    items = data.get("items")
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("AUTOTASK_TICKET_WORK_START_IDENTITY_NOT_UNIQUE")
    record = items[0]
    if not isinstance(record, Mapping):
        raise ValueError("AUTOTASK_TICKET_WORK_START_READ_FAILED")
    try:
        observed = int(record.get("id"))
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_WORK_START_READ_FAILED") from error
    if observed != ticket_id:
        raise ValueError("AUTOTASK_TICKET_WORK_START_IDENTITY_MISMATCH")
    return record


def _ticket_context_device_name(record: Mapping[str, Any]) -> str | None:
    title = str(record.get("title") or "").strip()
    if not title:
        return None

    patterns = (
        r"\bfor\s+([A-Za-z0-9][A-Za-z0-9._-]{1,63})\s*$",
        r"\bon\s+([A-Za-z0-9][A-Za-z0-9._-]{1,63})\s*$",
        r"\bmachine\s+([A-Za-z0-9][A-Za-z0-9._-]{1,63})(?:\s|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, title, flags=re.IGNORECASE)
        if not match:
            continue
        candidate = match.group(1).strip()
        # Avoid treating ordinary trailing words as hostnames. AOT endpoint
        # names consistently contain a digit and/or a hyphen.
        if any(char.isdigit() for char in candidate) or "-" in candidate:
            return candidate
    return None


def _exact_configuration_for_ticket_device(
    *,
    ticket: Mapping[str, Any],
    device_name: str,
) -> int:
    """Resolve exactly one active Autotask configuration for one DRMM endpoint.

    This is a fail-closed identity gate. A known endpoint without exactly one
    same-company active Autotask configuration is an identification defect, not
    permission to continue ticket ownership without an asset association.
    """

    endpoint = _governed_read(
        capability_name="endpoint.device.search",
        arguments={"name": device_name},
    )
    if endpoint.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_DEVICE_SEARCH_FAILED")
    evidence = endpoint.get("evidence")
    if not isinstance(evidence, Mapping):
        raise ValueError("AUTOTASK_TICKET_DEVICE_SEARCH_FAILED")
    matches = evidence.get("resource_matches")
    if not isinstance(matches, list):
        raise ValueError("AUTOTASK_TICKET_DEVICE_SEARCH_FAILED")

    exact_endpoints = [
        item
        for item in matches
        if isinstance(item, Mapping)
        and str(item.get("hostname") or "").strip().casefold()
        == device_name.casefold()
        and str(item.get("resource_id") or "").strip()
    ]
    if not exact_endpoints:
        raise ValueError("AUTOTASK_TICKET_DEVICE_NOT_FOUND")
    if len(exact_endpoints) != 1:
        raise ValueError("AUTOTASK_TICKET_DEVICE_IDENTITY_NOT_UNIQUE")
    device_uid = str(exact_endpoints[0]["resource_id"]).strip()

    try:
        company_id = int(ticket.get("companyID"))
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_COMPANY_REQUIRED") from error
    if company_id < 0:
        raise ValueError("AUTOTASK_TICKET_COMPANY_REQUIRED")

    configuration = _governed_read(
        capability_name="service.configuration.search",
        arguments={
            "name": device_name,
            "company_id": company_id,
            "page_size": 50,
        },
    )
    if configuration.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_SEARCH_FAILED")
    config_evidence = configuration.get("evidence")
    if not isinstance(config_evidence, Mapping):
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_SEARCH_FAILED")
    data = config_evidence.get("data")
    if not isinstance(data, Mapping):
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_SEARCH_FAILED")
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_SEARCH_FAILED")

    exact_configs: list[int] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        if item.get("isActive") is not True:
            continue
        if str(item.get("referenceTitle") or "").strip().casefold() != device_name.casefold():
            continue
        if str(item.get("referenceNumber") or "").strip() != device_uid:
            continue
        try:
            observed_company = int(item.get("companyID"))
            config_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if observed_company != company_id or config_id < 1:
            continue
        exact_configs.append(config_id)

    unique = sorted(set(exact_configs))
    if not unique:
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_NOT_FOUND")
    if len(unique) != 1:
        raise ValueError("AUTOTASK_TICKET_CONFIGURATION_NOT_UNIQUE")
    return unique[0]

def _validate_existing_ticket_configuration(*, ticket: Mapping[str, Any], configuration_id: int) -> Mapping[str, Any]:
    try:
        ticket_company_id = int(ticket.get("companyID"))
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_WORK_START_COMPANY_REQUIRED") from error
    if ticket_company_id < 0:
        raise ValueError("AUTOTASK_TICKET_WORK_START_COMPANY_REQUIRED")

    result = _governed_read(
        capability_name="service.configuration.read",
        arguments={"resource_id": configuration_id},
    )
    if result.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_READ_FAILED")
    evidence = result.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    item = data.get("item") if isinstance(data, Mapping) else None
    if not isinstance(item, Mapping):
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_READ_FAILED")
    try:
        observed_id = int(item.get("id"))
        observed_company_id = int(item.get("companyID"))
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_READ_FAILED") from error
    if observed_id != configuration_id:
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_IDENTITY_MISMATCH")
    if observed_company_id != ticket_company_id:
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_COMPANY_MISMATCH")
    if item.get("isActive") is not True:
        raise ValueError("AUTOTASK_TICKET_WORK_START_CONFIGURATION_INACTIVE")
    return item


def _verified_online_endpoint_by_uid(device_uid: str) -> Mapping[str, Any]:
    uid = str(device_uid or "").strip()
    if not uid:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_REQUIRED")
    result = _governed_read(
        capability_name="endpoint.device.read",
        arguments={"resource_id": uid},
    )
    if result.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_READ_FAILED")
    evidence = result.get("evidence")
    record = evidence.get("record") if isinstance(evidence, Mapping) else None
    if not isinstance(record, Mapping):
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_READ_FAILED")
    if str(record.get("resource_id") or "").strip() != uid:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_MISMATCH")
    if record.get("online") is not True:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_OFFLINE")
    if record.get("suspended") is True or record.get("deleted") is True:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_NOT_MANAGED")
    return record


def _verified_online_endpoint_by_name(device_name: str) -> Mapping[str, Any]:
    name = str(device_name or "").strip()
    if not name:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_REQUIRED")
    result = _governed_read(
        capability_name="endpoint.device.search",
        arguments={"name": name},
    )
    if result.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_SEARCH_FAILED")
    evidence = result.get("evidence")
    matches = evidence.get("resource_matches") if isinstance(evidence, Mapping) else None
    if not isinstance(matches, list):
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_SEARCH_FAILED")
    exact = [
        item
        for item in matches
        if isinstance(item, Mapping)
        and str(item.get("hostname") or "").strip().casefold() == name.casefold()
        and str(item.get("resource_id") or "").strip()
    ]
    if len(exact) != 1:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_NOT_UNIQUE")
    return _verified_online_endpoint_by_uid(
        str(exact[0].get("resource_id") or "").strip()
    )


@lru_cache(maxsize=1)
def _ticket_work_claim_store() -> TicketWorkClaimStore:
    return TicketWorkClaimStore()


def _ticket_work_start_arguments(raw: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {
        "ticket_id",
        "ticketID",
        "resource_id",
        "begin_work",
        "device_name",
        "issue_type",
        "sub_issue_type",
        "ticket_type",
        "work_kind",
        "device_online",
        "blocker_fingerprint",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_START_UNSUPPORTED_ARGUMENTS:"
            + ",".join(sorted(unknown))
        )

    value = raw.get("ticket_id", raw.get("ticketID", raw.get("resource_id")))
    if isinstance(value, bool):
        raise ValueError("AUTOTASK_TICKET_WORK_START_TICKET_ID_REQUIRED")
    try:
        ticket_id = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_WORK_START_TICKET_ID_REQUIRED") from error
    if ticket_id < 1:
        raise ValueError("AUTOTASK_TICKET_WORK_START_TICKET_ID_REQUIRED")

    work_kind = str(raw.get("work_kind") or "").strip().casefold()
    if work_kind not in {"diagnostic", "remediation", "verification"}:
        raise ValueError("AUTOTASK_TICKET_WORK_START_SUBSTANTIVE_ACTION_REQUIRED")

    ticket = _exact_ticket_record_for_work_start(ticket_id)

    current_configuration = ticket.get("configurationItemID")
    try:
        current_configuration_id = int(current_configuration)
    except (TypeError, ValueError):
        current_configuration_id = 0

    requested_device = str(raw.get("device_name") or "").strip()
    candidate = requested_device or _ticket_context_device_name(ticket)
    if raw.get("device_online") is False:
        raise ValueError("AUTOTASK_TICKET_WORK_START_DEVICE_OFFLINE")

    blocker_fingerprint = str(raw.get("blocker_fingerprint") or "").strip()
    existing_claim = _ticket_work_claim_store().get(ticket_id)
    if existing_claim is not None and existing_claim.state == "returned":
        if (
            not blocker_fingerprint
            or blocker_fingerprint == existing_claim.blocker_fingerprint
        ):
            raise ValueError("AUTOTASK_TICKET_WORK_BLOCKER_UNCHANGED")

    if existing_claim is not None and existing_claim.state == "claimed":
        original_queue_id = existing_claim.original_queue_id
        original_status_id = existing_claim.original_status_id
    else:
        try:
            original_queue_id = int(ticket.get("queueID"))
            original_status_id = int(ticket.get("status"))
        except (TypeError, ValueError) as error:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_ORIGINAL_STATE_INCOMPLETE"
            ) from error
        if original_queue_id < 1 or original_status_id < 1:
            raise ValueError("AUTOTASK_TICKET_WORK_ORIGINAL_STATE_INCOMPLETE")

    payload: dict[str, Any] = {
        "id": ticket_id,
        "queueID": "Jason",
        "status": "In Progress",
        "billingCodeID": "Remote Support",
    }

    if current_configuration_id >= 1:
        configuration = _validate_existing_ticket_configuration(
            ticket=ticket, configuration_id=current_configuration_id
        )
        device_uid = str(configuration.get("referenceNumber") or "").strip()
        if device_uid:
            endpoint = _verified_online_endpoint_by_uid(device_uid)
            endpoint_name = str(endpoint.get("hostname") or "").strip()
            configuration_name = str(
                configuration.get("referenceTitle") or ""
            ).strip()
            if (
                configuration_name
                and endpoint_name
                and configuration_name.casefold() != endpoint_name.casefold()
            ):
                raise ValueError(
                    "AUTOTASK_TICKET_WORK_START_CONFIGURATION_DEVICE_MISMATCH"
                )
            if (
                candidate
                and endpoint_name.casefold() != candidate.casefold()
            ):
                raise ValueError(
                    "AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_MISMATCH"
                )
        elif candidate:
            endpoint = _verified_online_endpoint_by_name(candidate)
            configuration_name = str(
                configuration.get("referenceTitle") or ""
            ).strip()
            endpoint_name = str(endpoint.get("hostname") or "").strip()
            if (
                not configuration_name
                or configuration_name.casefold() != endpoint_name.casefold()
            ):
                raise ValueError(
                    "AUTOTASK_TICKET_WORK_START_CONFIGURATION_DEVICE_MISMATCH"
                )
        else:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_START_DEVICE_IDENTITY_REQUIRED"
            )
    elif candidate:
        _verified_online_endpoint_by_name(candidate)
        configuration_id = _exact_configuration_for_ticket_device(
            ticket=ticket,
            device_name=candidate,
        )
        payload["configurationItemID"] = configuration_id

    issue_type = str(raw.get("issue_type") or "").strip()
    sub_issue_type = str(raw.get("sub_issue_type") or "").strip()
    ticket_type = str(raw.get("ticket_type") or "").strip()

    if issue_type:
        payload["issueType"] = issue_type
    if sub_issue_type:
        if "issueType" not in payload:
            current_issue = ticket.get("issueType")
            try:
                current_issue_id = int(current_issue)
            except (TypeError, ValueError):
                current_issue_id = 0
            if current_issue_id < 1:
                raise ValueError(
                    "AUTOTASK_TICKET_WORK_START_SUBISSUE_REQUIRES_ISSUE"
                )
            payload["issueType"] = current_issue_id
        payload["subIssueType"] = sub_issue_type
    if ticket_type:
        payload["ticketType"] = ticket_type

    return {
        "payload": payload,
        "jason_policy_class": "ticket_work_start",
        "jason_original_queue_id": original_queue_id,
        "jason_original_status_id": original_status_id,
        "jason_blocker_fingerprint": blocker_fingerprint,
        "jason_work_kind": work_kind,
    }




@lru_cache(maxsize=1)
def _resolution_memory_ingestion_service() -> ResolutionMemoryService:
    database_path = os.environ.get(
        "JASON_RESOLUTION_MEMORY_DB",
        "/var/lib/jason/openclaw/resolution-memory.sqlite3",
    ).strip()
    service = ResolutionMemoryService(
        store=SQLiteResolutionMemoryStore(database_path)
    )
    service.initialize()
    return service


def _bounded_string_list(
    value: Any,
    *,
    field_name: str,
    maximum_items: int,
    maximum_length: int = 500,
) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{field_name} must be a list")
    if len(value) > maximum_items:
        raise ValueError(f"{field_name} exceeds bounded item limit")
    items = tuple(str(item).strip() for item in value if str(item).strip())
    if not items:
        raise ValueError(f"{field_name} must not be empty")
    if any(len(item) > maximum_length for item in items):
        raise ValueError(f"{field_name} contains an oversized value")
    return items


def _ticket_work_complete_arguments(raw: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {
        "ticket_id",
        "ticketID",
        "resource_id",
        "complete_work",
        "resolution",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_UNSUPPORTED_ARGUMENTS:"
            + ",".join(sorted(unknown))
        )

    value = raw.get("ticket_id", raw.get("ticketID", raw.get("resource_id")))
    if isinstance(value, bool):
        raise ValueError("AUTOTASK_TICKET_WORK_COMPLETE_TICKET_ID_REQUIRED")
    try:
        ticket_id = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_TICKET_ID_REQUIRED"
        ) from error
    if ticket_id < 1:
        raise ValueError("AUTOTASK_TICKET_WORK_COMPLETE_TICKET_ID_REQUIRED")

    claim = _ticket_work_claim_store().get(ticket_id)
    if claim is None or claim.state not in {"claimed", "completed"}:
        raise ValueError("AUTOTASK_TICKET_WORK_NOT_CLAIMED")

    ticket = _exact_ticket_record_for_work_start(ticket_id)
    try:
        company_id = int(ticket.get("companyID"))
    except (TypeError, ValueError) as error:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_COMPANY_REQUIRED"
        ) from error
    if company_id < 0:
        raise ValueError("AUTOTASK_TICKET_WORK_COMPLETE_COMPANY_REQUIRED")

    resolution = raw.get("resolution")
    if not isinstance(resolution, Mapping):
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_RESOLUTION_PACKAGE_REQUIRED"
        )
    allowed_resolution = {
        "category",
        "product",
        "device_role",
        "platform",
        "product_version",
        "symptoms",
        "attributes",
        "root_cause",
        "final_resolution",
        "outcome",
        "technician_confirmed",
        "terminal_verification_confirmed",
        "steps",
    }
    unknown_resolution = set(resolution) - allowed_resolution
    if unknown_resolution:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_RESOLUTION_FIELD_NOT_ALLOWED:"
            + ",".join(sorted(unknown_resolution))
        )

    required_text = {
        name: str(resolution.get(name) or "").strip()
        for name in (
            "category",
            "product",
            "device_role",
            "platform",
            "root_cause",
            "final_resolution",
        )
    }
    missing = [name for name, value in required_text.items() if not value]
    if missing:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_RESOLUTION_REQUIRED:"
            + ",".join(sorted(missing))
        )
    if any(len(value) > 4000 for value in required_text.values()):
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_RESOLUTION_TEXT_TOO_LONG"
        )

    outcome = str(resolution.get("outcome") or "").strip().casefold()
    if outcome != ResolutionOutcome.RESOLVED.value:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_REQUIRES_RESOLVED_OUTCOME"
        )
    if resolution.get("technician_confirmed") is not True:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_TECHNICIAN_CONFIRMATION_REQUIRED"
        )
    if resolution.get("terminal_verification_confirmed") is not True:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_TERMINAL_VERIFICATION_REQUIRED"
        )

    symptoms = _bounded_string_list(
        resolution.get("symptoms"),
        field_name="symptoms",
        maximum_items=25,
    )
    attributes_raw = resolution.get("attributes", {})
    if not isinstance(attributes_raw, Mapping):
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_ATTRIBUTES_INVALID"
        )
    if len(attributes_raw) > 32:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_ATTRIBUTES_TOO_MANY"
        )
    attributes = {
        str(key).strip(): str(value).strip()
        for key, value in attributes_raw.items()
        if str(key).strip() and str(value).strip()
    }
    if any(len(key) > 100 or len(value) > 500 for key, value in attributes.items()):
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_ATTRIBUTE_TOO_LONG"
        )

    steps_raw = resolution.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw or len(steps_raw) > 50:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_STEPS_REQUIRED"
        )
    normalized_steps: list[dict[str, Any]] = []
    has_terminal_verification_step = False
    for index, raw_step in enumerate(steps_raw, start=1):
        if not isinstance(raw_step, Mapping):
            raise ValueError(
                "AUTOTASK_TICKET_WORK_COMPLETE_STEP_INVALID"
            )
        allowed_step = {
            "kind",
            "action_key",
            "action_summary",
            "outcome",
            "evidence_summary",
            "read_only",
            "approval_required",
            "disruptive",
        }
        if set(raw_step) - allowed_step:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_COMPLETE_STEP_FIELD_NOT_ALLOWED"
            )
        try:
            kind = ResolutionStepKind(
                str(raw_step.get("kind") or "").strip().casefold()
            )
            step_outcome = ResolutionOutcome(
                str(raw_step.get("outcome") or "").strip().casefold()
            )
        except ValueError as error:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_COMPLETE_STEP_ENUM_INVALID"
            ) from error
        action_key = str(raw_step.get("action_key") or "").strip()
        action_summary = str(raw_step.get("action_summary") or "").strip()
        evidence_summary = str(raw_step.get("evidence_summary") or "").strip()
        if not action_key or not action_summary or not evidence_summary:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_COMPLETE_STEP_EVIDENCE_REQUIRED"
            )
        if max(len(action_key), len(action_summary), len(evidence_summary)) > 2000:
            raise ValueError(
                "AUTOTASK_TICKET_WORK_COMPLETE_STEP_TEXT_TOO_LONG"
            )
        step = ResolutionStep(
            step_id=f"autotask-{ticket_id}-step-{index}",
            ordinal=index,
            kind=kind,
            action_key=action_key,
            action_summary=action_summary,
            outcome=step_outcome,
            evidence_summary=evidence_summary,
            read_only=raw_step.get("read_only") is True,
            approval_required=raw_step.get("approval_required") is True,
            disruptive=raw_step.get("disruptive") is True,
        )
        step.validate()
        if (
            kind is ResolutionStepKind.VERIFICATION
            and step_outcome in {
                ResolutionOutcome.RESOLVED,
                ResolutionOutcome.IMPROVED,
            }
        ):
            has_terminal_verification_step = True
        normalized_steps.append(
            {
                "step_id": step.step_id,
                "ordinal": step.ordinal,
                "kind": step.kind.value,
                "action_key": step.action_key,
                "action_summary": step.action_summary,
                "outcome": step.outcome.value,
                "evidence_summary": step.evidence_summary,
                "read_only": step.read_only,
                "approval_required": step.approval_required,
                "disruptive": step.disruptive,
            }
        )

    if not has_terminal_verification_step:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_COMPLETE_VERIFICATION_STEP_REQUIRED"
        )

    return {
        "payload": {
            "id": ticket_id,
            "status": "Complete",
        },
        "expected_before": {"id": ticket_id, "companyID": company_id},
        "jason_policy_class": "ticket_work_complete",
        "jason_work_claim_sha256": claim.fingerprint,
        "jason_resolution_package": {
            "case_id": f"autotask-ticket-{ticket_id}-resolution-{claim.fingerprint}",
            "ticket_id": str(ticket_id),
            "company_id": str(company_id),
            "signature": {
                "category": required_text["category"],
                "product": required_text["product"],
                "device_role": required_text["device_role"],
                "platform": required_text["platform"],
                "product_version": str(
                    resolution.get("product_version") or ""
                ).strip(),
                "symptoms": list(symptoms),
                "attributes": attributes,
            },
            "root_cause": required_text["root_cause"],
            "final_resolution": required_text["final_resolution"],
            "outcome": ResolutionOutcome.RESOLVED.value,
            "technician_confirmed": True,
            "terminal_verification_confirmed": True,
            "steps": normalized_steps,
        },
    }


def _ingest_completed_ticket_resolution(
    *,
    package: Mapping[str, Any],
    principal: str,
    organization: str,
    correlation_id: str,
) -> str:
    from jason_runtime.ticket_work_closeout import resolution_candidate

    candidate = resolution_candidate(package=package, principal=principal,
        organization=organization, correlation_id=correlation_id, now=datetime.now(timezone.utc))
    return _resolution_memory_ingestion_service().ingest_confirmed_resolution(candidate).case_id



def _ticket_work_handoff_arguments(raw: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {
        "ticket_id",
        "ticketID",
        "resource_id",
        "return_work",
        "handoff_reason_class",
        "blocker_fingerprint",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(
            "AUTOTASK_TICKET_WORK_HANDOFF_UNSUPPORTED_ARGUMENTS:"
            + ",".join(sorted(unknown))
        )

    value = raw.get("ticket_id", raw.get("ticketID", raw.get("resource_id")))
    if isinstance(value, bool):
        raise ValueError("AUTOTASK_TICKET_WORK_HANDOFF_TICKET_ID_REQUIRED")
    try:
        ticket_id = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_WORK_HANDOFF_TICKET_ID_REQUIRED") from error
    if ticket_id < 1:
        raise ValueError("AUTOTASK_TICKET_WORK_HANDOFF_TICKET_ID_REQUIRED")

    reason_class = str(raw.get("handoff_reason_class") or "").strip().casefold()
    allowed_reasons = {
        "human_review",
        "human_intervention_required",
        "physical_intervention_required",
        "client_clarification_required",
        "capability_unavailable",
        "provider_blocked",
    }
    if reason_class not in allowed_reasons:
        raise ValueError("AUTOTASK_TICKET_WORK_HANDOFF_REASON_REQUIRED")
    if reason_class == "human_intervention_required":
        # Backward-compatible alias for the standardized technician-review handoff.
        reason_class = "human_review"

    blocker_fingerprint = str(raw.get("blocker_fingerprint") or "").strip()
    if not blocker_fingerprint:
        raise ValueError("AUTOTASK_TICKET_WORK_HANDOFF_BLOCKER_FINGERPRINT_REQUIRED")

    claim = _ticket_work_claim_store().get(ticket_id)
    if claim is None or claim.state != "claimed":
        raise ValueError("AUTOTASK_TICKET_WORK_NOT_CLAIMED")

    if reason_class == "human_review":
        payload = {
            "id": ticket_id,
            "queueID": "Help Desk I",
            "status": "Human Review",
        }
    else:
        payload = {
            "id": ticket_id,
            "queueID": claim.original_queue_id,
            "status": claim.original_status_id,
        }

    return {
        "payload": payload,
        "jason_policy_class": "ticket_work_handoff",
        "jason_work_claim_sha256": claim.fingerprint,
        "jason_handoff_reason_class": reason_class,
        "jason_blocker_fingerprint": blocker_fingerprint,
    }

def _authoritative_ticket_id_for_update(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED")
    try:
        requested = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED") from error
    if requested < 1:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED")

    result = _governed_read(
        capability_name="service.ticket.read",
        arguments={"ticket_id": requested},
    )
    if result.get("status") != "succeeded":
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_READ_FAILED")
    evidence = result.get("evidence")
    data = evidence.get("data") if isinstance(evidence, Mapping) else None
    items = data.get("items") if isinstance(data, Mapping) else None
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_IDENTITY_NOT_UNIQUE")
    record = items[0]
    if not isinstance(record, Mapping):
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_READ_FAILED")
    try:
        observed = int(record.get("id"))
    except (TypeError, ValueError) as error:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_READ_FAILED") from error
    if observed < 1 or observed != requested:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_IDENTITY_MISMATCH")
    return observed


def _direct_ticket_update_arguments(raw: Mapping[str, Any]) -> dict[str, Any]:
    mutable_fields = {
        "status",
        "priority",
        "queueID",
        "assignedResourceID",
        "dueDateTime",
        "configurationItemID",
        "billingCodeID",
        "issueType",
        "subIssueType",
        "ticketType",
        "resolution",
    }
    aliases = {
        "queue": "queueID",
        "queue_id": "queueID",
        "resolution_text": "resolution",
    }
    selectors = {"ticket_id", "ticketID", "id"}

    payload_raw = raw.get("payload")
    if payload_raw is not None:
        if not isinstance(payload_raw, Mapping):
            raise ValueError("AUTOTASK_TICKET_UPDATE_STRUCTURED_PAYLOAD_REQUIRED")
        unknown_top = set(raw) - {"payload", "ticket_id", "ticketID", "id"}
        if unknown_top:
            raise ValueError(
                "AUTOTASK_TICKET_UPDATE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown_top))
            )
        payload_input = dict(payload_raw)
        unknown_payload = set(payload_input) - mutable_fields - selectors - set(aliases)
        if unknown_payload:
            raise ValueError(
                "AUTOTASK_TICKET_UPDATE_FIELD_NOT_ALLOWED:"
                + ",".join(sorted(unknown_payload))
            )
        for alias, canonical in aliases.items():
            if alias not in payload_input:
                continue
            if canonical in payload_input and payload_input[canonical] != payload_input[alias]:
                raise ValueError(
                    "AUTOTASK_TICKET_UPDATE_ARGUMENT_CONFLICT:"
                    + alias
                    + ","
                    + canonical
                )
            payload_input[canonical] = payload_input.pop(alias)
    else:
        unknown = set(raw) - mutable_fields - selectors - set(aliases)
        if unknown:
            raise ValueError(
                "AUTOTASK_TICKET_UPDATE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        payload_input = {}
        for key, value in raw.items():
            canonical = aliases.get(key, key)
            if canonical not in mutable_fields:
                continue
            if canonical in payload_input and payload_input[canonical] != value:
                raise ValueError(
                    "AUTOTASK_TICKET_UPDATE_ARGUMENT_CONFLICT:"
                    + key
                    + ","
                    + canonical
                )
            payload_input[canonical] = value

    identity_values = []
    for container in (raw, payload_input):
        for key in ("ticket_id", "ticketID", "id"):
            if key in container and container[key] is not None:
                value = container[key]
                if isinstance(value, bool):
                    raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED")
                try:
                    identity_values.append(int(value))
                except (TypeError, ValueError) as error:
                    raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED") from error

    if not identity_values:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED")
    if any(value < 1 for value in identity_values):
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_ID_REQUIRED")
    if len(set(identity_values)) != 1:
        raise ValueError("AUTOTASK_TICKET_UPDATE_TICKET_IDENTITY_AMBIGUOUS")

    ticket_id = _authoritative_ticket_id_for_update(identity_values[0])
    payload = {
        key: value
        for key, value in payload_input.items()
        if key in mutable_fields
    }
    if not payload:
        raise ValueError("AUTOTASK_TICKET_UPDATE_MUTABLE_FIELD_REQUIRED")

    return {"payload": {"id": ticket_id, **payload}}


def _active_datto_execution_components():
    """Combine the existing catalog with one separately enrolled per-run worker.

    The worker enrollment is operator-managed; callers cannot supply it.
    This does not change the existing Desktop pilot or standing-safe catalog.
    """
    components = configured_datto_components()
    worker_uid = os.environ.get(
        "JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID", ""
    ).strip()
    if (worker_uid or jason_root_probe_enabled()) and not any(
        component.uid == DATTO_AD_HOC_LINUX_SHELL_UID
        or component.name.casefold() == DATTO_AD_HOC_LINUX_SHELL_NAME.casefold()
        for component in components
    ):
        components = (*components, DattoApprovedComponent(
            uid=DATTO_AD_HOC_LINUX_SHELL_UID,
            name=DATTO_AD_HOC_LINUX_SHELL_NAME,
            approval_mode=DATTO_APPROVAL_MODE_PER_RUN,
            approval_source="separate_worker_enrollment",
        ))
    return components


def _canonicalize_governed_action_arguments(
    capability_name: str,
    arguments: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Canonicalize server-controlled action arguments before approval/execution.

    ChatGPT may express the same governed action with slightly different
    argument shapes. Provider containment must not depend on the model
    remembering internal allowlist/profile fields.

    For bounded Datto component execution, Jason supplies its own
    server-controlled allowlist and policy class. The caller must identify the
    exact managed target and component. Jason verifies the target through the
    governed endpoint read path and resolves component identity through the live
    Datto catalog before approval or provider execution.
    """

    raw = dict(arguments or {})

    if capability_name in GROUP_ADMIN_CAPABILITIES:
        from connectors.microsoft_graph.governed_operations import operation
        return operation(capability_name).validate_arguments(raw)

    if capability_name == "service.ticket.create":
        if "payload" in raw:
            return raw
        aliases = {
            "company_id": "companyID",
            "configuration_item_id": "configurationItemID",
            "assigned_resource_id": "assignedResourceID",
            "contact_id": "contactID",
            "due_date_time": "dueDateTime",
            "billing_code_id": "billingCodeID",
            "issue_type": "issueType",
            "sub_issue_type": "subIssueType",
            "ticket_type": "ticketType",
            "queue_id": "queueID",
        }
        allowed = {
            "companyID", "company_id", "title", "description", "status",
            "priority", "queueID", "queue_id", "assignedResourceID",
            "assigned_resource_id", "dueDateTime", "due_date_time",
            "configurationItemID", "configuration_item_id", "billingCodeID",
            "billing_code_id", "issueType", "issue_type", "subIssueType",
            "sub_issue_type", "ticketType", "ticket_type", "contactID",
            "contact_id", "source",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "AUTOTASK_TICKET_CREATE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        payload = {}
        for key, value in raw.items():
            payload[aliases.get(key, key)] = value
        return {"payload": payload}

    if capability_name == "service.ticket.update":
        if raw.get("begin_work") is True:
            return _ticket_work_start_arguments(raw)
        if raw.get("return_work") is True:
            return _ticket_work_handoff_arguments(raw)
        if raw.get("complete_work") is True:
            return _ticket_work_complete_arguments(raw)
        return _direct_ticket_update_arguments(raw)

    if capability_name == SERVICE_TICKET_ATTACHMENT_CREATE:
        allowed = {
            "company_id", "ticket_id", "file_name", "title",
            "visibility", "data_base64",
        }
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "AUTOTASK_TICKET_ATTACHMENT_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        import base64 as _base64
        import binascii as _binascii
        for key in ("company_id", "ticket_id"):
            value = raw.get(key)
            if isinstance(value, bool):
                raise ValueError(f"AUTOTASK_TICKET_ATTACHMENT_{key.upper()}_REQUIRED")
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"AUTOTASK_TICKET_ATTACHMENT_{key.upper()}_REQUIRED") from exc
            if value < 1:
                raise ValueError(f"AUTOTASK_TICKET_ATTACHMENT_{key.upper()}_REQUIRED")
            raw[key] = value
        name = str(raw.get("file_name") or "").strip()
        if not name or len(name) > 255 or "/" in name or "\\" in name or "\x00" in name:
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_FILENAME_INVALID")
        title = str(raw.get("title") or "").strip() or name
        if len(title) > 250:
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_TITLE_INVALID")
        visibility = str(raw.get("visibility") or "internal").strip().casefold()
        if visibility != "internal":
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_VISIBILITY_INTERNAL_ONLY")
        encoded = str(raw.get("data_base64") or "").strip()
        if not encoded:
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_DATA_REQUIRED")
        try:
            decoded = _base64.b64decode(encoded, validate=True)
        except (_binascii.Error, ValueError) as exc:
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_DATA_INVALID") from exc
        if not decoded or len(decoded) > 6_000_000:
            raise ValueError("AUTOTASK_TICKET_ATTACHMENT_SIZE_INVALID")
        return {
            "company_id": raw["company_id"],
            "ticket_id": raw["ticket_id"],
            "file_name": name,
            "title": title,
            "visibility": visibility,
            "data_base64": _base64.b64encode(decoded).decode("ascii"),
        }

    if capability_name in {
        SERVICE_PURCHASE_ORDER_UPDATE,
        SERVICE_PURCHASE_ORDER_ITEM_UPDATE,
        SERVICE_TICKET_CHARGE_UPDATE,
    } and "payload" not in raw:
        payload = dict(raw)
        route = {}
        if "resource_id" in payload and "id" not in payload:
            payload["id"] = payload.pop("resource_id")
        if capability_name == SERVICE_TICKET_CHARGE_UPDATE:
            ticket_id = payload.pop("ticket_id", payload.pop("ticketID", None))
            if ticket_id is not None:
                route["ticketID"] = ticket_id
        return {**route, "payload": payload}

    if capability_name == SERVICE_TICKET_NOTE_CREATE:
        if "payload" in raw:
            return raw

        allowed = {"ticket_id", "ticketID", "note", "description", "title"}
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "AUTOTASK_INTERNAL_NOTE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )

        ticket_id = raw.get("ticket_id", raw.get("ticketID"))
        note = raw.get("note", raw.get("description"))
        title = raw.get("title", "")
        return _internal_note_arguments(
            ticket_id=ticket_id,
            note=note,
            title=title,
        )

    if capability_name == "service.product.vendor.create":
        if "payload" in raw:
            if set(raw) != {"payload"} or not isinstance(raw.get("payload"), Mapping):
                raise ValueError("AUTOTASK_PRODUCT_VENDOR_CREATE_ARGUMENTS_INVALID")
            payload_input = dict(raw["payload"])
        else:
            payload_input = raw
        allowed = {
            "productID", "vendorID", "isActive", "isDefault",
            "vendorCost", "vendorPartNumber",
        }
        unknown = set(payload_input) - allowed
        if unknown:
            raise ValueError(
                "AUTOTASK_PRODUCT_VENDOR_CREATE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        payload = dict(payload_input)
        for key in ("productID", "vendorID"):
            value = payload.get(key)
            if isinstance(value, bool):
                raise ValueError(f"AUTOTASK_PRODUCT_VENDOR_CREATE_{key.upper()}_REQUIRED")
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"AUTOTASK_PRODUCT_VENDOR_CREATE_{key.upper()}_REQUIRED") from exc
            if value < 1:
                raise ValueError(f"AUTOTASK_PRODUCT_VENDOR_CREATE_{key.upper()}_REQUIRED")
            payload[key] = value
        if "vendorCost" in payload:
            try:
                payload["vendorCost"] = float(payload["vendorCost"])
            except (TypeError, ValueError) as exc:
                raise ValueError("AUTOTASK_PRODUCT_VENDOR_CREATE_VENDORCOST_INVALID") from exc
            if payload["vendorCost"] < 0:
                raise ValueError("AUTOTASK_PRODUCT_VENDOR_CREATE_VENDORCOST_INVALID")
        if "vendorPartNumber" in payload:
            payload["vendorPartNumber"] = str(payload["vendorPartNumber"]).strip()
            if len(payload["vendorPartNumber"]) > 100:
                raise ValueError("AUTOTASK_PRODUCT_VENDOR_CREATE_PART_NUMBER_INVALID")
        for key in ("isActive", "isDefault"):
            if key in payload and not isinstance(payload[key], bool):
                raise ValueError(f"AUTOTASK_PRODUCT_VENDOR_CREATE_{key.upper()}_INVALID")
        return {"payload": payload}

    if capability_name == "endpoint.alert.resolve":
        allowed = {"alert_uid", "device_uid", "resource_id"}
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "DATTO_ALERT_RESOLVE_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        alert_uid = str(raw.get("alert_uid") or "").strip()
        device_uid = str(
            raw.get("device_uid")
            or raw.get("resource_id")
            or ""
        ).strip()
        if not alert_uid:
            raise ValueError("DATTO_ALERT_UID_REQUIRED")
        if not device_uid:
            raise ValueError("DATTO_ALERT_DEVICE_UID_REQUIRED")
        return {
            "alert_uid": alert_uid,
            "device_uid": device_uid,
        }

    if capability_name == "endpoint.security.scan.start":
        allowed = {"resource_id", "device_uid", "agent_id", "scan_type"}
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(
                "DATTO_EDR_SCAN_UNSUPPORTED_ARGUMENTS:"
                + ",".join(sorted(unknown))
            )
        resource_id = str(raw.get("resource_id") or "").strip()
        device_uid = str(raw.get("device_uid") or "").strip()
        if resource_id and device_uid and resource_id != device_uid:
            raise ValueError("DATTO_EDR_SCAN_RESOURCE_ID_CONFLICT")
        resource_id = resource_id or device_uid
        agent_id = str(raw.get("agent_id") or "").strip()
        scan_type = str(raw.get("scan_type") or "").strip().casefold()
        if not resource_id:
            raise ValueError("DATTO_EDR_SCAN_RESOURCE_REQUIRED")
        if not agent_id:
            raise ValueError("DATTO_EDR_SCAN_AGENT_REQUIRED")
        if scan_type not in {"quick", "full"}:
            raise ValueError("DATTO_EDR_SCAN_TYPE_INVALID")
        return {
            "resource_id": resource_id,
            "agent_id": agent_id,
            "scan_type": scan_type,
        }

    if capability_name != "automation.component.execute":
        return raw

    expected = {
        "allowlist_name": os.environ.get(
            "JASON_DATTO_COMPONENT_EXECUTION_ALLOWLIST_NAME",
            "",
        ).strip(),
        "device_uid": os.environ.get(
            "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_UID",
            "",
        ).strip(),
        "device_class": os.environ.get(
            "JASON_DATTO_COMPONENT_EXECUTION_DEVICE_CLASS",
            "",
        ).strip(),
    }

    components = _active_datto_execution_components()
    worker_uid = os.environ.get(
        "JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID", ""
    ).strip()

    if (not all(expected.values()) or not components) and not (
        worker_uid or jason_root_probe_enabled()
    ):
        raise ValueError(
            "DATTO_COMPONENT_EXECUTION_SERVER_SCOPE_INCOMPLETE"
        )

    requested_device = str(
        raw.get("device_uid")
        or raw.get("resource_id")
        or raw.get("target_device_uid")
        or ""
    ).strip()

    if not requested_device:
        raise ValueError(
            "DATTO_COMPONENT_TARGET_REQUIRED"
        )

    requested_device = _verify_managed_datto_component_target(
        requested_device
    )

    supplied_allowlist = str(
        raw.get("allowlist_name") or ""
    ).strip()

    # The effective allowlist and target class are derived below from the
    # exact live component and server-managed worker enrollment, never from
    # caller-supplied policy labels.

    supplied_component_uid = str(
        raw.get("component_uid")
        or raw.get("component_id")
        or ""
    ).strip()

    supplied_component_name = str(
        raw.get("component_name") or ""
    ).strip()

    # Human callers identify components by their Datto display name.
    # Jason resolves that name against the complete governed live catalog
    # before selecting approval policy or creating a provider mutation.
    if supplied_component_name:
        (
            live_component_uid,
            live_component_name,
        ) = _resolve_live_datto_component_name(
            supplied_component_name
        )

        # Exact live name resolution is authoritative. Some callers retain a
        # stale provider UID in conversation/tool state; that advisory hint must
        # not block an otherwise exact, uniquely resolved component name. Jason
        # always replaces any supplied UID with the current live Datto UID.
        supplied_component_uid = (
            live_component_uid
        )
        supplied_component_name = (
            live_component_name
        )
    elif supplied_component_uid:
        # UID-only callers are common when the component was selected from a
        # governed catalog result. Re-resolve that UID against the complete live
        # Datto catalog. Resolver lookup failures are normalized to the governed
        # identity-mismatch reason so implementation lookup details never escape
        # the fail-closed boundary.
        legacy_single_component_scope = (
            not os.environ.get(DATTO_EXECUTION_COMPONENTS_JSON_ENV, "").strip()
            and len(components) == 1
        )
        if (
            legacy_single_component_scope
            and supplied_component_uid != components[0].uid
        ):
            raise ValueError("DATTO_COMPONENT_IDENTITY_MISMATCH")
        try:
            (
                live_component_uid,
                live_component_name,
            ) = _resolve_live_datto_component_uid(
                supplied_component_uid
            )
        except ValueError:
            raise
        except (KeyError, LookupError) as exc:
            raise ValueError(
                "DATTO_COMPONENT_IDENTITY_MISMATCH"
            ) from exc
        supplied_component_uid = live_component_uid
        supplied_component_name = live_component_name

    selected_component = resolve_datto_component(
        components,
        component_uid=supplied_component_uid,
        component_name=supplied_component_name,
        catalog_verified=bool(supplied_component_name),
    )

    variables = raw.get("variables", {})
    if variables is None:
        variables = {}

    if not isinstance(variables, Mapping):
        raise ValueError(
            "DATTO_COMPONENT_VARIABLES_INVALID"
        )

    # Arbitrary Linux shell execution is a separately enrolled worker
    # capability, not a general permission on every managed endpoint.
    # The configured allowlist is operator-controlled, never caller-supplied.
    if (
        selected_component.uid == DATTO_AD_HOC_LINUX_SHELL_UID
        or selected_component.name.casefold()
        == DATTO_AD_HOC_LINUX_SHELL_NAME.casefold()
    ):
        if (
            selected_component.uid != DATTO_AD_HOC_LINUX_SHELL_UID
            or selected_component.name.casefold()
            != DATTO_AD_HOC_LINUX_SHELL_NAME.casefold()
        ):
            raise ValueError("DATTO_LINUX_SHELL_COMPONENT_IDENTITY_MISMATCH")
        if requested_device == DATTO_JASON_ROOT_PROBE_DEVICE_UID:
            if not jason_root_probe_enabled():
                raise ValueError("DATTO_JASON_ROOT_PROBE_NOT_ENROLLED")
            if not jason_root_probe_command_allowed(variables):
                raise ValueError("DATTO_JASON_ROOT_PROBE_COMMAND_NOT_APPROVED")
            effective_allowlist = DATTO_JASON_ROOT_PROBE_ALLOWLIST
            effective_class = DATTO_JASON_ROOT_PROBE_DEVICE_CLASS
        else:
            approved_worker = os.environ.get(
                "JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID", ""
            ).strip()
            if not approved_worker or requested_device != approved_worker:
                raise ValueError("DATTO_LINUX_SHELL_WORKER_TARGET_NOT_APPROVED")
            effective_allowlist = "aot-approved-linux-worker"
            effective_class = "Server"
    else:
        if not all(expected.values()) or not configured_datto_components():
            raise ValueError("DATTO_COMPONENT_EXECUTION_SERVER_SCOPE_INCOMPLETE")
        effective_allowlist = expected["allowlist_name"]
        effective_class = expected["device_class"]

    if supplied_allowlist and supplied_allowlist != effective_allowlist:
        raise ValueError("DATTO_COMPONENT_ALLOWLIST_MISMATCH")

    # Only exact server-resolved component identity and provider-neutral values
    # required by the runtime are forwarded. The model cannot widen the set.
    return {
        "allowlist_name": effective_allowlist,
        "device_uid": requested_device,
        "device_class": effective_class,
        "component_uid": selected_component.uid,
        "component_name": selected_component.name,
        "variables": dict(variables),
    }


def _close_direct_ticket_work(*, request, result, transition_intent):
    capability_name, canonical_arguments = request.capability_name, request.arguments
    principal, organization = request.principal_id, request.organization_id
    correlation_id = request.correlation_id
    resolution_memory_result: dict[str, Any] | None = None

    if (
        capability_name == "service.ticket.update"
        and result.status.value == "succeeded"
    ):
        policy_class = str(
            canonical_arguments.get("jason_policy_class") or ""
        ).strip()
        if policy_class == "ticket_work_start":
            ticket_id = int(canonical_arguments["payload"]["id"])
            _ticket_work_claim_store().stage(
                {
                    "id": ticket_id,
                    "queueID": canonical_arguments["jason_original_queue_id"],
                    "status": canonical_arguments["jason_original_status_id"],
                },
                blocker_fingerprint=str(
                    canonical_arguments.get("jason_blocker_fingerprint", "")
                ),
            )
            _ticket_work_claim_store().mark_claimed(ticket_id, transition_intent_sha256=transition_intent)
        elif policy_class == "ticket_work_handoff":
            ticket_id = int(canonical_arguments["payload"]["id"])
            _ticket_work_claim_store().mark_returned(
                ticket_id,
                transition_intent_sha256=transition_intent,
                reason_class=str(canonical_arguments["jason_handoff_reason_class"]),
                blocker_fingerprint=str(canonical_arguments["jason_blocker_fingerprint"]),
            )
        elif policy_class == "ticket_work_complete":
            ticket_id = int(canonical_arguments["payload"]["id"])
            package = canonical_arguments.get("jason_resolution_package")
            if not isinstance(package, Mapping):
                resolution_memory_result = {
                    "status": "failed",
                    "error_code": "resolution_package_missing",
                }
            else:
                try:
                    from jason_runtime.ticket_work_closeout import require_ticket_company_proof
                    require_ticket_company_proof(request, result)
                    case_id = _ingest_completed_ticket_resolution(
                        package=package,
                        principal=principal,
                        organization=organization,
                        correlation_id=result.correlation_id or correlation_id,
                    )
                    _ticket_work_claim_store().mark_completed(
                        ticket_id,
                        resolution_case_id=case_id,
                        transition_intent_sha256=transition_intent,
                    )
                    resolution_memory_result = {
                        "status": "succeeded",
                        "case_id": case_id,
                        "grants_authority": False,
                    }
                except (ResolutionIngestionError, PermissionError, ValueError, OSError) as error:
                    resolution_memory_result = {
                        "status": "failed",
                        "error_code": type(error).__name__,
                    }

    return resolution_memory_result


def _governed_action_response(result, resolution_memory_result, capability_name):
    response = {
        "status": result.status.value,
        "stage": result.stage.value,
        "capability": result.capability_name,
        "provider": result.provider_id,
        "reason_codes": list(result.reason_codes),
        "error_code": result.error_code,
        "correlation_id": result.correlation_id,
        "provider_attempts": result.attempts,
    }

    if isinstance(result.output, Mapping):
        response["result"] = _project_action_result(
            capability_name,
            result.output,
        )

    if resolution_memory_result is not None:
        response["resolution_memory"] = resolution_memory_result

    return response


def _recover_held_ticket_work(*, capability_name, arguments, principal, organization, client_id, risk):
    """Finish exact prior local effects before intake can replace expired evidence."""
    if (capability_name != "service.ticket.update" or arguments.get("jason_policy_class")
            not in ("ticket_work_start", "ticket_work_handoff", "ticket_work_complete")):
        return None
    claims = _ticket_work_claim_store()
    claim = claims.get(int(arguments["payload"]["id"]))
    if claim is None or not claim.transition_intent_sha256:
        return None
    request = OrchestrationRequest(
        execution_id="readback_" + uuid4().hex, correlation_id="readback_" + uuid4().hex,
        principal_id=principal, organization_id=organization, client_id=client_id,
        capability_name=capability_name, capability_version=None, requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE, authority_allowed=False, approval_present=False,
        risk=risk, data_handling=DataHandlingPolicy("internal", False, retention_allowed=False),
        budget=ExecutionBudget(Decimal("0")), arguments=arguments, permission_mode="execute",
        approval_id=claim.transition_approval_id or None)
    from jason_runtime.ticket_work_closeout import direct_ticket_work_guard
    try:
        with direct_ticket_work_guard(claims=claims, request=request,
                execution_ledger=_governed_execution_ledger()) as (intent, result):
            if result is None:
                raise PermissionError("AUTOTASK_TICKET_WORK_TRANSITION_OUTCOME_UNKNOWN")
            resolution = _close_direct_ticket_work(request=request, result=result, transition_intent=intent)
            return {**_governed_action_response(result, resolution, capability_name),
                    "executed": False, "historical_execution_id": result.execution_id}
    except (PermissionError, ValueError, OSError) as exc:
        return {"status": "blocked", "capability": capability_name,
                "error_code": str(exc), "executed": False}


def _governed_execute(
    *,
    capability_name: str,
    arguments: Mapping[str, Any],
    explicit_approval: bool = False,
) -> dict[str, Any]:
    """Execute one explicitly MCP-enabled mutation through Jason governance."""

    supplied = dict(arguments)
    request_key = supplied.pop("jason_request_key", None)
    if (request_key is not None and (not isinstance(request_key, str) or
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", request_key) is None)):
        return {"status": "rejected", "capability": capability_name,
                "error_code": "REQUEST_KEY_INVALID", "executed": False}
    app = _runtime()

    (
        principal,
        organization,
        assurance,
        client_id,
    ) = _authenticated_write_identity()

    # Only the verified AOT Owner can select the registered AOT internal pilot
    # tenant. No target/client selector comes from model/provider arguments.
    try:
        client_id = require_group_pilot_client_scope(
            capability_name=capability_name, principal_id=principal,
            organization_id=organization, bound_client_id=client_id,
        )
    except PermissionError:
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": ["M365_GROUP_PILOT_OWNER_OR_CLIENT_SCOPE_DENIED"],
        }

    try:
        capability = app.capabilities.get_current(
            capability_name=capability_name
        )
    except LookupError:
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": "capability_not_active",
        }

    metadata = dict(capability.metadata or {})

    if (
        str(metadata.get("mcp_action_enabled", "")).casefold()
        != "true"
    ):
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": "capability_not_mcp_action_enabled",
        }

    # Only a trusted registry declaration opts into explicit client selection.
    # Selection is request context, never a grant or a mutable identity binding.
    # The existing authority, approval and J-102 paths below bind this exact
    # client and independently reject missing execute permission for it.
    if "client_context_selector" in metadata:
        selector = metadata["client_context_selector"]
        if (selector != "jason_client_id"
                or getattr(capability, "client_isolation_required", False) is not True):
            return {"status": "rejected", "capability": capability_name,
                    "error_code": "CLIENT_CONTEXT_SELECTOR_NOT_SUPPORTED", "executed": False}
        selected_client = supplied.pop(selector, None)
        if (not isinstance(selected_client, str)
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", selected_client) is None):
            return {"status": "rejected", "capability": capability_name,
                    "error_code": "EXACT_CLIENT_CONTEXT_REQUIRED", "executed": False}
        if client_id is not None and client_id != selected_client:
            return {"status": "denied", "capability": capability_name,
                    "reason_codes": ["BOUND_CLIENT_CONTEXT_MISMATCH"], "executed": False}
        client_id = selected_client

    if capability_name == SERVICE_ENTITY_MUTATE:
        try:
            verified_principal, verified_org, _ = (
                _verified_autotask_owner_principal()
            )
            if (verified_principal != principal or verified_org != organization
                    or assurance != "entra-oauth-bearer" or client_id is not None):
                raise PermissionError("AUTOTASK_OWNER_GROUP_IDENTITY_DENIED")
        except (PermissionError, ValueError, RuntimeError, LookupError, OSError, AttributeError):
            return {"status": "denied", "capability": capability_name,
                    "error_code": "AUTOTASK_GENERIC_OWNER_IDENTITY_REQUIRED",
                    "executed": False}

    # Justification is control-plane material, never a provider argument. The
    # assessment supplies Jason's affirmative benefit judgment and comparison
    # to narrower fixes; it is NOT approval or source evidence verification.
    remediation_review = supplied.pop("jason_remediation_review", None)
    try:
        canonical_arguments = (
            _canonicalize_governed_action_arguments(
                capability_name,
                supplied,
            )
        )
    except ValueError as exc:
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": "invalid_action_arguments",
            "reason_codes": [str(exc)],
        }

    datto_approval_mode: str | None = None
    datto_approval_reason_code: str | None = None

    if capability_name == "automation.component.execute":
        try:
            selected_component = resolve_datto_component(
                _active_datto_execution_components(),
                component_uid=canonical_arguments.get("component_uid"),
                component_name=canonical_arguments.get("component_name"),
                catalog_verified=True,
            )
        except ValueError as exc:
            return {
                "status": "rejected",
                "capability": capability_name,
                "error_code": "invalid_action_arguments",
                "reason_codes": [str(exc)],
            }

        (
            datto_approval_mode,
            datto_approval_reason_code,
        ) = effective_datto_component_approval_mode(
            selected_component,
            canonical_arguments.get(
                "variables",
                {},
            ),
        )

        if (
            datto_approval_mode != DATTO_APPROVAL_MODE_PER_RUN
            and selected_component.approval_source == "durable_registry"
            and selected_component.metadata_fingerprint
        ):
            try:
                live_record = _resolve_live_datto_component_record(
                    selected_component.name
                )
                current_fingerprint = component_metadata_fingerprint(
                    live_record
                )
            except ValueError as exc:
                return {
                    "status": "rejected",
                    "capability": capability_name,
                    "error_code": "invalid_action_arguments",
                    "reason_codes": [str(exc)],
                }

            if current_fingerprint != selected_component.metadata_fingerprint:
                datto_approval_mode = DATTO_APPROVAL_MODE_PER_RUN
                datto_approval_reason_code = (
                    "DATTO_COMPONENT_STANDING_APPROVAL_STALE"
                )

    # Only the registered, client-isolated AV scan can use the approved
    # authenticated technician per-run route. No fallback from Teams failure.
    scan_session_approval = (
        capability_name == "endpoint.security.scan.start"
        and metadata.get("scan_approval_policy") == "authenticated_technician_per_run"
        and metadata.get("client_context_selector") == "jason_client_id"
        and capability.client_isolation_required is True
        and capability.approval.required is True
        and capability.risk_level.value == "medium"
        and capability.approval.approver_classes == ("technician",)
    )
    if scan_session_approval:
        identity = app.identity_authority.identities.get(principal)
        if (assurance != "entra-oauth-bearer" or organization != "aot"
                or identity is None or identity.status != "active"
                or identity.organization_id != organization
                or identity.identity_type not in ("human", "person")):
            return {"status": "denied", "capability": capability_name,
                    "reason_codes": ["DATTO_EDR_SCAN_AUTHENTICATED_TECHNICIAN_REQUIRED"],
                    "executed": False}
    shared_approval = _shared_teams_required(app) and not scan_session_approval
    remediation_policy_id: str | None = None
    remediation_impact: str | None = None
    pending_disruption_decision = False
    if applies_to_remediation(capability_name):
        # The current Datto PowerShell classifier is a bounded passive read;
        # it retains its existing standing authorization path. All actual
        # state-changing management commands require an affirmative assessment.
        passive_diagnostic = (
            capability_name == "automation.component.execute"
            and (
                datto_approval_reason_code == "DATTO_POWERSHELL_READ_ONLY_COMMAND"
                or (datto_approval_mode == "standing_safe"
                    and selected_component.name.casefold().startswith((
                        "check ", "get-", "get status ", "query status ",
                    )))
            )
        )
        if not passive_diagnostic:
            component = (selected_component.name if capability_name
                         == "automation.component.execute" else "")
            try:
                judgment = assess_remediation(
                    capability=capability_name,
                    arguments=canonical_arguments,
                    review=remediation_review,
                    component_name=component,
                    explicit_technician_approval=explicit_approval and not shared_approval,
                )
            except (TypeError, ValueError) as exc:
                return {
                    "status": "rejected", "capability": capability_name,
                    "error_code": "REMEDIATION_ASSESSMENT_INVALID",
                    "reason_codes": [type(exc).__name__],
                }
            remediation_impact = judgment.impact.value
            # Only defer the missing human decision, never a failed assessment.
            # Below, this proposal MUST enter the signed Teams approval path.
            pending_disruption_decision = (
                shared_approval and
                judgment.reasons == ("EXPLICIT_DISRUPTION_APPROVAL_REQUIRED",)
            )
            if not judgment.may_proceed_to_authority and not pending_disruption_decision:
                return {
                    "status": "rejected", "capability": capability_name,
                    "error_code": "REMEDIATION_ACTION_NOT_JUSTIFIED",
                    "reason_codes": list(judgment.reasons),
                    "impact": judgment.impact.value,
                    "action_fingerprint": judgment.action_fingerprint,
                }
            remediation_policy_id = (
                "least-disruptive-remediation-v1:" + judgment.action_fingerprint
            )

    execution_id = f"exec_mcp_action_{uuid4().hex}"
    correlation_id = f"corr_mcp_action_{uuid4().hex}"

    decision = app.identity_authority.evaluate(
        AuthorityRequest(
            request_id=execution_id,
            correlation_id=correlation_id,
            principal_id=principal,
            organization_id=organization,
            client_id=client_id,
            capability=capability_name,
            requested_mode=PermissionMode.EXECUTE,
            authentication_assurance=assurance,
        )
    )

    approval_present = False
    approval_id: str | None = None
    idempotency_key = f"idem_mcp_action_{uuid4().hex}"

    if decision.outcome in (AuthorityOutcome.ALLOWED, AuthorityOutcome.APPROVAL_REQUIRED):
        recovered = _recover_held_ticket_work(capability_name=capability_name,
            arguments=canonical_arguments, principal=principal, organization=organization,
            client_id=client_id, risk=capability.risk_level.value)
        if recovered is not None:
            return recovered

    standing_policy = (
        capability_name == "automation.component.execute"
        and datto_approval_mode == "standing_safe"
    ) or (
        capability_name == "service.ticket.update"
        and canonical_arguments.get("jason_policy_class")
        in {"ticket_work_start", "ticket_work_handoff"}
    )
    if scan_session_approval and decision.outcome is AuthorityOutcome.APPROVAL_REQUIRED:
        # No organization-wide, wildcard, service, inherited read or
        # mismatched-client grant can select this direct human route.
        exact_grants = (
            app.identity_authority.grants.get(grant_id)
            for grant_id in decision.matched_grants
        )
        if not any(grant is not None and grant.subject_id == principal
                and grant.capability == capability_name
                and grant.organization_id == organization
                and grant.client_id == client_id
                and grant.permission is PermissionMode.EXECUTE
                and grant.approval_required is True for grant in exact_grants):
            return {"status": "denied", "capability": capability_name,
                    "reason_codes": ["DATTO_EDR_SCAN_EXACT_TECHNICIAN_GRANT_REQUIRED"],
                    "executed": False, "correlation_id": correlation_id}
    if pending_disruption_decision and (
            decision.outcome is not AuthorityOutcome.APPROVAL_REQUIRED or standing_policy):
        return {
            "status": "denied", "capability": capability_name,
            "reason_codes": ["EXACT_SIGNED_DISRUPTION_APPROVAL_REQUIRED"],
            "correlation_id": correlation_id,
        }

    if decision.outcome is AuthorityOutcome.APPROVAL_REQUIRED:
        if shared_approval and not standing_policy:
            # A provider result alone cannot complete ticket work. The canonical
            # runner must own the durable resolution and exact claim closeout.
            if (capability_name == "service.ticket.update"
                    and canonical_arguments.get("jason_policy_class") == "ticket_work_complete"
                    and getattr(getattr(getattr(app, "universal_approval_handler", None),
                        "plan_runner", None), "ticket_closeout", None) is None):
                return {
                    "status": "blocked", "capability": capability_name,
                    "error_code": "SHARED_APPROVAL_CLOSEOUT_REQUIRED",
                    "correlation_id": correlation_id, "executed": False,
                }
            if (capability_name == "automation.component.execute"
                    and datto_approval_mode != DATTO_APPROVAL_MODE_PER_RUN):
                return {
                    "status": "denied", "capability": capability_name,
                    "reason_codes": ["DATTO_COMPONENT_APPROVAL_MODE_INVALID"],
                    "correlation_id": correlation_id,
                }
            policies = ("mcp-governed-execution-v1",)
            if remediation_policy_id:
                policies += (remediation_policy_id,)
            if remediation_impact:
                policies += ("reviewed-remediation-impact:" + remediation_impact,)
            return _request_shared_teams_approval(
                app, capability_name=capability_name,
                principal=principal, organization=organization, client_id=client_id,
                execution_id=execution_id, correlation_id=correlation_id,
                arguments=canonical_arguments, risk=capability.risk_level.value,
                policy_ids=policies, request_key=request_key)
        approval_decided_by = principal

        if capability_name in GROUP_ADMIN_CAPABILITIES:
            # Separate exact-action approval: never infer an approval merely
            # from discovery, a plan, or standing technician authority.
            imperative_approval = explicit_approval is True
        elif scan_session_approval:
            # The authenticated requester's explicit instruction is the exact
            # per-run decision, not authority or standing approval.
            imperative_approval = explicit_approval is True
            if not imperative_approval:
                return {
                    "status": "approval_required",
                    "capability": capability_name,
                    "reason_codes": ["DATTO_EDR_SCAN_EXPLICIT_APPROVAL_REQUIRED",
                                     *list(decision.reason_codes)],
                    "correlation_id": correlation_id,
                    "approval_signal": {
                        "argument": "explicit_approval",
                        "required_value": True,
                        "scope": "exact_execution",
                    },
                }
        elif capability_name == "automation.component.execute":
            if datto_approval_mode == "standing_safe":
                imperative_approval = True

                if (
                    datto_approval_reason_code
                    == "DATTO_POWERSHELL_READ_ONLY_COMMAND"
                ):
                    approval_decided_by = (
                        "policy:datto-powershell-readonly"
                    )
                else:
                    approval_decided_by = (
                        "policy:datto-standing-safe"
                    )
            elif datto_approval_mode == "per_run":
                imperative_approval = explicit_approval is True

                if not imperative_approval:
                    return {
                        "status": "approval_required",
                        "capability": capability_name,
                        "reason_codes": [
                            *(
                                [datto_approval_reason_code]
                                if datto_approval_reason_code
                                else []
                            ),
                            "DATTO_COMPONENT_EXPLICIT_APPROVAL_REQUIRED",
                            *list(decision.reason_codes),
                        ],
                        "correlation_id": correlation_id,
                        "approval_signal": {
                            "argument": "explicit_approval",
                            "required_value": True,
                            "scope": "exact_execution",
                        },
                    }
            else:
                return {
                    "status": "denied",
                    "capability": capability_name,
                    "reason_codes": [
                        "DATTO_COMPONENT_APPROVAL_MODE_INVALID",
                    ],
                    "correlation_id": correlation_id,
                }
        elif (
            capability_name == "service.ticket.update"
            and canonical_arguments.get("jason_policy_class")
            in {"ticket_work_start", "ticket_work_handoff"}
        ):
            # Owner-approved standing administrative lifecycle transition:
            # claiming a ticket that Jason has begun working is not a second
            # approval gate. The server, not the caller, fixes queue/status/
            # work-type defaults and all provider labels are resolved live.
            imperative_approval = True
            approval_decided_by = (
                "policy:ticket-work-handoff"
                if canonical_arguments.get("jason_policy_class")
                == "ticket_work_handoff"
                else "policy:ticket-work-start"
            )
        else:
            imperative_approval = (
                str(
                    metadata.get(
                        "conversation_authenticated_imperative_is_approval",
                        "",
                    )
                ).casefold()
                == "true"
            )

        if not imperative_approval:
            return {
                "status": "approval_required",
                "capability": capability_name,
                "reason_codes": list(decision.reason_codes),
                "correlation_id": correlation_id,
            }

        approval_repository = getattr(
            app.identity_authority,
            "approvals",
            None,
        )
        approval_writer = getattr(
            approval_repository,
            "put",
            None,
        )

        if not callable(approval_writer):
            return {
                "status": "denied",
                "capability": capability_name,
                "reason_codes": [
                    "APPROVAL_PERSISTENCE_UNAVAILABLE",
                ],
                "correlation_id": correlation_id,
            }

        reservation = _governed_execution_ledger().reserve_approval(
            principal_id=principal,
            organization_id=organization,
            client_id=client_id,
            capability_name=capability_name,
            arguments=canonical_arguments,
            request_id=execution_id,
            ttl_seconds=300,
        )
        approval_id = reservation.approval_id
        idempotency_key = reservation.idempotency_key
        if reservation.created:
            now = datetime.now(timezone.utc)
            approval_writer(
                ApprovalRecord(
                    approval_id=approval_id,
                    request_id=execution_id,
                    capability=capability_name,
                    organization_id=organization,
                    client_id=client_id,
                    requested_by=principal,
                    status="approved",
                    decided_by=approval_decided_by,
                    decided_at=now,
                    expires_at=reservation.expires_at,
                )
            )

        decision = app.identity_authority.evaluate(
            AuthorityRequest(
                request_id=reservation.request_id,
                correlation_id=correlation_id,
                principal_id=principal,
                organization_id=organization,
                client_id=client_id,
                capability=capability_name,
                requested_mode=PermissionMode.EXECUTE,
                authentication_assurance=assurance,
                approval_id=approval_id,
            )
        )

        approval_present = True

    if decision.outcome is not AuthorityOutcome.ALLOWED:
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": list(decision.reason_codes),
            "correlation_id": correlation_id,
        }

    context = decision.execution_context

    if context is None:
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": [
                "AUTHORITY_CONTEXT_MISSING",
            ],
            "correlation_id": correlation_id,
        }

    if capability.approval.required and not context.approval_required:
        return {
            "status": "denied",
            "capability": capability_name,
            "reason_codes": [
                "ACTION_GRANT_APPROVAL_POLICY_MISMATCH",
            ],
            "correlation_id": correlation_id,
        }

    request = OrchestrationRequest(
        execution_id=execution_id,
        correlation_id=correlation_id,
        principal_id=principal,
        organization_id=organization,
        client_id=client_id,
        capability_name=capability_name,
        capability_version=None,
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,
        approval_present=(
            approval_present
            or not capability.approval.required
            or context.approval_required
        ),
        risk=capability.risk_level.value,
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
            retention_allowed=False,
        ),
        budget=ExecutionBudget(
            maximum_estimated_cost=Decimal("1.00"),
            maximum_attempts=1,
        ),
        arguments=canonical_arguments,
        requester_kind="human",
        permission_mode="execute",
        policy_ids=(("mcp-governed-execution-v1",)
                    + ((remediation_policy_id,) if remediation_policy_id else ())
                    + (("datto-edr-authenticated-technician-per-run-v1",)
                       if scan_session_approval else ())),
        authority_context_id=context.context_id,
        idempotency_key=idempotency_key,
        approval_id=approval_id,
    )

    from contextlib import ExitStack
    from jason_runtime.ticket_work_closeout import direct_ticket_work_guard, is_ticket_work_mutation
    with ExitStack() as ticket_dispatch:
        transition_intent, replay = "", None
        ticket_work = is_ticket_work_mutation(request)
        if ticket_work:
            try:
                transition_intent, replay = ticket_dispatch.enter_context(direct_ticket_work_guard(
                    claims=_ticket_work_claim_store(), request=request,
                    execution_ledger=_governed_execution_ledger() if request.approval_id else None))
            except (PermissionError, ValueError, OSError) as exc:
                return {"status": "blocked", "capability": capability_name,
                        "error_code": str(exc), "correlation_id": correlation_id, "executed": False}
        result = replay or app.governed_orchestrator.execute(request)
        resolution_memory_result = _close_direct_ticket_work(
            request=request, result=result, transition_intent=transition_intent)
        if (ticket_work and result.status.value in ("denied", "blocked")
                and getattr(result, "attempts", None) == 0):
            _ticket_work_claim_store().release_unstarted_transition(
                int(canonical_arguments["payload"]["id"]), intent_sha256=transition_intent)

    return _governed_action_response(result, resolution_memory_result, capability_name)


def create_autotask_internal_note(
    ticket_id: int,
    note: str,
    title: str = "",
) -> dict[str, Any]:
    """Create one internal Autotask ticket note.

    This tool is registered only when the explicit internal-note MCP
    activation profile, mutation execution gate, and requester-native
    impersonation gate are all enabled. Microsoft Entra authenticates
    the caller; Jason's exact execute grant and per-execution approval
    determine mutation authority. noteType and publish are fixed
    server-side.
    """

    return _governed_internal_note_create(
        ticket_id=ticket_id,
        note=note,
        title=title,
    )


if _MCP_INTERNAL_NOTE_SURFACE_ENABLED:
    mcp.tool()(create_autotask_internal_note)


_UNSUPERVISED_COMPONENT_BLOCK_PATTERNS = (
    "reboot",
    "restart",
    "shutdown",
    "shut down",
    "logoff",
    "log off",
    "poweroff",
    "power off",
    "uninstall",
    "remove ",
    "delete ",
    "disable ",
    "stop service",
    "factory reset",
    "wipe",
    "format disk",
)


def _configured_jason_owner_policy():
    """Return the approved current policy, or None only for historical mode.

    A present but disabled, invalid or untrusted policy denies all human
    Owner entrypoints. Current deployment acceptance requires this file.
    Historical source remains available for separately governed rollback.
    """
    from jason_mcp.owner_policy import read_policy, OwnerPolicyError, CURRENT_ACTIVATION
    mode = os.environ.get("JASON_AOT_ADMIN_APPROVER_PROFILE", "").strip()
    try:
        policy = read_policy()
    except OwnerPolicyError as exc:
        if (str(exc) == "JASON_OWNER_POLICY_NOT_INSTALLED"
                and mode in {"", "admin-separated-v1"}
                and not os.path.lexists(CURRENT_ACTIVATION)):
            return None
        raise
    if not policy.enabled:
        raise OwnerPolicyError("JASON_OWNER_POLICY_DISABLED")
    if mode not in {"", "jason-owner-v1"}:
        raise OwnerPolicyError("JASON_OWNER_POLICY_CONFLICT")
    return policy


def _licensed_jason_owner(policy=None) -> tuple[str, str]:
    """Require a verified existing unscoped human identity; never JIT enroll."""
    from jason_mcp.owner_policy import OwnerPolicyError
    if policy is None:
        policy = _configured_jason_owner_policy()
    if policy is None:
        raise OwnerPolicyError("JASON_OWNER_POLICY_NOT_INSTALLED")
    token = get_access_token()
    claims = (getattr(token, "claims", None) or {}) if token is not None else {}
    if not policy.matches_claims(claims) or policy.tenant != JASON_ENTRA_TENANT_ID:
        raise PermissionError("JASON_LICENSED_OWNER_REQUIRED")
    app = _runtime()
    bindings = app.microsoft_identity_bindings
    binding = bindings.find(microsoft_tenant_id=policy.tenant,
                            microsoft_object_id=policy.owner_oid) if bindings is not None else None
    identity = app.identity_authority.identities.get(policy.owner_principal)
    if (binding is None or binding.status != "active" or binding.client_id is not None
            or binding.jason_identity_id != policy.owner_principal
            or identity is None or identity.status != "active"
            or identity.identity_id != policy.owner_principal
            or identity.identity_type != "human" or identity.organization_id != policy.organization):
        raise PermissionError("JASON_OWNER_BINDING_NOT_VERIFIED")
    return identity.identity_id, identity.organization_id


def _verified_autotask_owner_principal() -> tuple[str, str, tuple[str, ...]]:
    """Live-Entra verified canonical Owner or approved group member.

    The group is selected only by the installed Root-owned Owner policy, and
    membership is independently fetched using the consented Group.Read.All app.
    No token group claim, user-supplied group ID, email or role is authority.
    """
    from uuid import UUID
    from jason_mcp.owner_policy import OwnerPolicyError
    try:
        current, organization = _licensed_jason_owner()
    except (OwnerPolicyError, PermissionError):
        current = organization = None
    if current is not None:
        return current, organization, ()
    owner = _configured_jason_owner_policy()
    if owner is None or not owner.enabled:
        raise PermissionError("AUTOTASK_OWNER_GROUP_NOT_ACTIVATED")
    from jason_runtime.autotask_owner_group_policy import require_group_policy
    policy = require_group_policy(owner)
    principal, organization, assurance, client_id = _authenticated_write_identity()
    token = get_access_token()
    claims = getattr(token, "claims", None) or {}
    if not isinstance(claims, Mapping):
        raise PermissionError("AUTOTASK_OWNER_GROUP_CLAIMS_INVALID")
    try:
        oid = str(UUID(claims["oid"]))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise PermissionError("AUTOTASK_OWNER_GROUP_CLAIMS_INVALID") from exc
    if (claims.get("tid") != policy.tenant
            or policy.tenant != JASON_ENTRA_TENANT_ID
            or oid in {owner.microsoft_admin_oid, owner.owner_oid}
            or principal != "person-entra-" + UUID(oid).hex
            or organization != policy.organization
            or assurance != "entra-oauth-bearer" or client_id is not None):
        raise PermissionError("AUTOTASK_OWNER_GROUP_IDENTITY_DENIED")
    app = _runtime()
    bindings = getattr(app, "microsoft_identity_bindings", None)
    binding = bindings.find(
        microsoft_tenant_id=policy.tenant, microsoft_object_id=oid,
    ) if bindings is not None else None
    identities = getattr(getattr(app, "identity_authority", None), "identities", None)
    identity = identities.get(principal) if identities is not None else None
    if (binding is None or binding.status != "active"
            or binding.client_id is not None
            or binding.jason_identity_id != principal
            or identity is None or identity.status != "active"
            or identity.identity_type != "human"
            or identity.identity_id != principal
            or identity.organization_id != policy.organization):
        raise PermissionError("AUTOTASK_OWNER_GROUP_IDENTITY_NOT_BOUND")
    from jason_runtime.autotask_procurement import verify_aot_owner_group_member
    verify_aot_owner_group_member(
        reader=getattr(app, "microsoft_owner_group_reader", None),
        policy=policy, user_oid=oid,
    )
    return principal, organization, ("group:entra:" + policy.owner_group_oid,)


def _authority_admin_owner() -> tuple[str, str]:
    """Authorize exact Jason Owner controls with an explicit policy profile.

    `jason-owner-v1` binds only the licensed Jason Owner. Historical profiles
    stay available for reviewed rollback until separately retired; they are
    not silently promoted or used as evidence for a new production grant.

    V4/V4.1 is a distinct *opt-in* release policy. It does not remap the admin
    Entra identity into the routine technician account or write identity
    bindings. An enabled profile must be attested by source-controlled release
    input and the exact root-owned private policy; unknown profiles fail closed.
    """
    current = _configured_jason_owner_policy()
    if current is not None:
        return _licensed_jason_owner(current)
    principal, organization, assurance, client_id = _authenticated_write_identity()
    mode = os.environ.get("JASON_AOT_ADMIN_APPROVER_PROFILE", "").strip()
    if mode not in {"", "admin-separated-v1", "jason-owner-v1"}:
        raise PermissionError("AUTHORITY_GRANT_ADMIN_POLICY_INVALID")
    if mode == "jason-owner-v1":
        return _licensed_jason_owner()
    if mode == "admin-separated-v1":
        from uuid import UUID
        from jason_runtime.mobile_release_approval import read_mobile_release_policy

        policy = read_mobile_release_policy(Path(os.environ.get(
            "JASON_RELEASE_MOBILE_APPROVAL_POLICY",
            "/var/lib/jason/authority/mobile-release-approval-policy.json",
        )))
        if (
            policy.schema_version not in {"4.0", "4.1"}
            or policy.admin_approver_binding is None
            or policy.regular_requester_binding is None
        ):
            raise PermissionError("AUTHORITY_GRANT_ADMIN_ROLE_POLICY_REQUIRED")
        token = get_access_token()
        claims = getattr(token, "claims", None) or {}
        tenant_id = str(claims.get("tid") or "").strip()
        object_id = str(claims.get("oid") or "").strip()
        try:
            expected = "person-entra-" + UUID(object_id).hex
        except (TypeError, ValueError, AttributeError) as exc:
            raise PermissionError("AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED") from exc
        if (
            (tenant_id, object_id) != policy.admin_approver_binding
            or (tenant_id, object_id) == policy.regular_requester_binding
            or principal != expected
            or organization != policy.organization_id
            or assurance != "entra-oauth-bearer"
            or client_id is not None
        ):
            raise PermissionError("AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED")
        return principal, organization

    # Legacy profile remains unchanged until exact source and private V4
    # policy are independently reviewed and deliberately activated.
    owners = approval_owner_identities()
    if not owners or principal not in owners:
        raise PermissionError("AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED")
    return principal, organization



def _authority_admin_or_catalog_self(app: Any) -> tuple[str, str, bool]:
    """Existing Owner admin, or separately enabled four-capability self grant.

    The fallback never changes the shared Owner allowlist and cannot serve
    unrelated admin actions. It reuses the already authenticated Entra binder.
    """
    try:
        actor, organization = _authority_admin_owner()
        return actor, organization, False
    except PermissionError as exc:
        if str(exc) != "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED":
            raise
    from jason_mcp.catalog_grant_admin import verify_catalog_grant_admin_actor
    principal, organization, assurance, client_id = _authenticated_write_identity()
    token = get_access_token()
    actor, organization = verify_catalog_grant_admin_actor(
        principal=principal, organization=organization,
        assurance=assurance, client_id=client_id,
        claims=(getattr(token, "claims", None) or {}) if token is not None else {},
        admin_profile=os.environ.get("JASON_AOT_ADMIN_APPROVER_PROFILE", "").strip(),
    )
    _authority_grant_subject(app, actor, organization)
    return actor, organization, True


def _exact_authority_capability(app: Any, capability: str) -> str:
    requested = str(capability or "").strip()
    if not requested or any(token in requested for token in ("*", "?", "[", "]")):
        raise ValueError("AUTHORITY_GRANT_EXACT_CAPABILITY_REQUIRED")
    matches = [
        item for item in app.capabilities.list_all()
        if item.capability_name == requested and item.lifecycle_status.value == "active"
    ]
    if len(matches) != 1:
        raise ValueError("AUTHORITY_GRANT_ACTIVE_CAPABILITY_REQUIRED")
    return requested


def _authority_grant_subject(app: Any, subject_id: str, organization: str) -> str:
    subject = str(subject_id or "").strip()
    if not subject:
        raise ValueError("AUTHORITY_GRANT_SUBJECT_REQUIRED")
    identity = app.identity_authority.identities.get(subject)
    if identity is None or identity.status != "active":
        raise ValueError("AUTHORITY_GRANT_ACTIVE_SUBJECT_REQUIRED")
    if identity.organization_id != organization:
        raise PermissionError("AUTHORITY_GRANT_SUBJECT_ORGANIZATION_MISMATCH")
    return subject


def _authority_permission(value: str, approval_required: bool) -> PermissionMode:
    try:
        permission = PermissionMode(str(value or "").strip().casefold())
    except ValueError as exc:
        raise ValueError("AUTHORITY_GRANT_PERMISSION_INVALID") from exc
    if permission is PermissionMode.ADMINISTER:
        raise PermissionError("AUTHORITY_GRANT_ADMINISTER_NOT_ALLOWED")
    if permission is PermissionMode.EXECUTE and approval_required is not True:
        raise PermissionError("AUTHORITY_GRANT_EXECUTE_REQUIRES_APPROVAL")
    return permission


def _authority_grant_id(*, subject: str, capability: str, organization: str, client_id: str | None, permission: PermissionMode, approval_required: bool) -> str:
    material = "|".join((
        subject, capability, organization, client_id or "", permission.value,
        "approval" if approval_required else "no-approval",
    ))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"grant_exact_{digest}"


def _authority_grant_audit(*, app: Any, event_type: str, admin_principal: str, organization: str, capability: str, grant_id: str, catalog_scope: bool = False) -> None:
    audit = app.identity_authority.audit
    if audit is None:
        raise RuntimeError("AUTHORITY_GRANT_AUDIT_UNAVAILABLE")
    audit.append_authority_audit(
        event_type=event_type,
        correlation_id=f"authority-admin:{uuid4().hex}",
        principal_id=admin_principal,
        organization_id=organization,
        capability=capability,
        outcome="succeeded",
        reason_codes=("EXACT_GRANT_ADMIN",) + (
            ("CATALOG_SELF_GRANT_ADMIN",) if catalog_scope else ()
        ) + (f"GRANT_ID:{grant_id}",),
    )

def _provider_health_canary_grant_ids(
    *,
    app: Any,
    organization: str,
) -> dict[str, str]:
    return {
        capability: _authority_grant_id(
            subject=PROVIDER_HEALTH_CANARY_PRINCIPAL,
            capability=capability,
            organization=organization,
            client_id=expected_canary_client_id(capability),
            permission=PermissionMode.OBSERVE,
            approval_required=False,
        )
        for capability in sorted(PROVIDER_HEALTH_CANARY_CAPABILITIES)
    }


def _preprod_observe_status_owner() -> tuple[str, str]:
    """Exact AOT release Owner may OBSERVE preproduction readiness only.

    The existing `_release_approval_owner` verifies the Entra bearer,
    tenant, object ID, active Jason binding, and AOT organization. This
    helper additionally rejects client-scoped accounts. It never authorizes
    grant administration, promotions, provider writes, or JSON activation.
    """
    principal, organization = _release_approval_owner()
    bound_principal, bound_org, assurance, client_id = _authenticated_write_identity()
    if (principal != bound_principal or organization != bound_org
            or assurance != "entra-oauth-bearer" or client_id is not None):
        raise PermissionError("PREPROD_STATUS_EXACT_AOT_OWNER_REQUIRED")
    return principal, organization


@mcp.tool()
def provider_health_canary_status() -> dict[str, Any]:
    """Verified AOT Owner read-only provider canary readiness; no grant."""
    try:
        admin, organization = _preprod_observe_status_owner()
        app = _runtime()
        identity = app.identity_authority.identities.get(
            PROVIDER_HEALTH_CANARY_PRINCIPAL
        )
        expected = _provider_health_canary_grant_ids(
            app=app,
            organization=organization,
        )
        grants = {
            grant.capability: {
                "grant_id": grant.grant_id,
                "client_id": grant.client_id,
                "permission": grant.permission.value,
                "approval_required": grant.approval_required,
                "status": grant.status,
            }
            for grant in app.identity_authority.grants.list_for_subject(
                PROVIDER_HEALTH_CANARY_PRINCIPAL
            )
            if grant.grant_id in expected.values()
        }
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "principal": PROVIDER_HEALTH_CANARY_PRINCIPAL,
        "policy_id": PROVIDER_HEALTH_CANARY_POLICY_ID,
        "identity_active": bool(identity is not None and identity.status == "active"),
        "required_capabilities": sorted(PROVIDER_HEALTH_CANARY_CAPABILITIES),
        "grants": grants,
    }


@mcp.tool()
def approve_provider_health_canaries() -> dict[str, Any]:
    """Owner-only: grant exact observe-only authority for synthetic provider canaries."""
    try:
        admin, organization = _authority_admin_owner()
        if organization != "aot":
            raise PermissionError("PROVIDER_CANARY_ORGANIZATION_MISMATCH")
        app = _runtime()
        identity = app.identity_authority.identities.get(
            PROVIDER_HEALTH_CANARY_PRINCIPAL
        )
        if identity is None:
            app.identity_authority.identities.put(
                IdentityRecord(
                    PROVIDER_HEALTH_CANARY_PRINCIPAL,
                    "service",
                    organization,
                )
            )
        elif (
            identity.status != "active"
            or identity.organization_id != organization
            or identity.identity_type != "service"
        ):
            raise ValueError("PROVIDER_CANARY_IDENTITY_CONFLICT")

        created = []
        for capability in sorted(PROVIDER_HEALTH_CANARY_CAPABILITIES):
            exact_capability = _exact_authority_capability(app, capability)
            client_id = expected_canary_client_id(exact_capability)
            grant_id = _authority_grant_id(
                subject=PROVIDER_HEALTH_CANARY_PRINCIPAL,
                capability=exact_capability,
                organization=organization,
                client_id=client_id,
                permission=PermissionMode.OBSERVE,
                approval_required=False,
            )
            candidate = AuthorityGrant(
                grant_id=grant_id,
                subject_id=PROVIDER_HEALTH_CANARY_PRINCIPAL,
                capability=exact_capability,
                organization_id=organization,
                client_id=client_id,
                permission=PermissionMode.OBSERVE,
                approval_required=False,
                status="active",
            )
            existing = app.identity_authority.grants.get(grant_id)
            if existing is not None:
                if existing != candidate:
                    raise ValueError("PROVIDER_CANARY_GRANT_CONFLICT")
                created.append(grant_id)
                continue
            _authority_grant_audit(
                app=app,
                event_type="provider.canary.authority.create.requested",
                admin_principal=admin,
                organization=organization,
                capability=exact_capability,
                grant_id=grant_id,
            )
            app.identity_authority.grants.put(candidate)
            _authority_grant_audit(
                app=app,
                event_type="provider.canary.authority.created",
                admin_principal=admin,
                organization=organization,
                capability=exact_capability,
                grant_id=grant_id,
            )
            created.append(grant_id)
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "principal": PROVIDER_HEALTH_CANARY_PRINCIPAL,
        "policy_id": PROVIDER_HEALTH_CANARY_POLICY_ID,
        "grant_ids": created,
        "permission": "observe",
        "approval_required": False,
    }


@mcp.tool()
def revoke_provider_health_canaries() -> dict[str, Any]:
    """Owner-only: revoke only the exact provider-canary observe grants."""
    try:
        admin, organization = _authority_admin_owner()
        app = _runtime()
        expected = set(
            _provider_health_canary_grant_ids(
                app=app,
                organization=organization,
            ).values()
        )
        revoked = []
        for grant in app.identity_authority.grants.list_for_subject(
            PROVIDER_HEALTH_CANARY_PRINCIPAL
        ):
            if grant.grant_id not in expected or grant.status != "active":
                continue
            record = app.identity_authority.grants.revoke(grant.grant_id)
            if record is not None:
                revoked.append(record.grant_id)
                _authority_grant_audit(
                    app=app,
                    event_type="provider.canary.authority.revoked",
                    admin_principal=admin,
                    organization=organization,
                    capability=record.capability,
                    grant_id=record.grant_id,
                )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "principal": PROVIDER_HEALTH_CANARY_PRINCIPAL,
        "revoked_grant_ids": revoked,
    }



@mcp.tool()
def list_exact_authority_grants(subject_id: str = "") -> dict[str, Any]:
    """Owner-only: list exact Jason authority grants for one active AOT subject."""
    try:
        app = _runtime()
        admin, organization, catalog_only = _authority_admin_or_catalog_self(app)
        subject = _authority_grant_subject(app, subject_id or admin, organization)
        if catalog_only and subject != admin:
            raise PermissionError("CATALOG_GRANT_ADMIN_SCOPE_DENIED")
        grants = app.identity_authority.grants.list_for_subject(subject)
        if catalog_only:
            from jason_mcp.catalog_grant_admin import catalog_visible_grant
            grants = [grant for grant in grants if catalog_visible_grant(actor=admin, grant=grant)]
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status":"rejected","error_code":str(exc)}
    return {
        "status":"succeeded",
        "subject_id":subject,
        "grants":[{
            "grant_id":g.grant_id,"capability":g.capability,"organization_id":g.organization_id,
            "client_id":g.client_id,"permission":g.permission.value,
            "approval_required":g.approval_required,"status":g.status,
            "effective_from":g.effective_from.isoformat() if g.effective_from else None,
            "effective_until":g.effective_until.isoformat() if g.effective_until else None,
        } for g in grants],
    }


@mcp.tool()
def grant_exact_authority(
    subject_id: str,
    capability: str,
    permission: str = "execute",
    approval_required: bool = True,
    client_id: str | None = None,
    duration_seconds: int | None = None,
    additional_grants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Request signed Owner Teams approval for one exact finite client grant.

    Authenticated MCP ownership permits requesting a decision, never granting
    authority. The existing Teams plan worker performs the approved change.
    """
    try:
        app = _runtime()
        _authority_admin_owner()
        workflow = getattr(app, "authority_grant_workflow", None)
        if workflow is None:
            raise PermissionError("AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED")
        return workflow.create(subject_id=subject_id, capability=capability,
            permission=permission, approval_required=approval_required,
            client_id=client_id, duration_seconds=duration_seconds, additional_grants=additional_grants)
    except (PermissionError, ValueError, RuntimeError, KeyError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def request_exact_client_boundary_enrollment() -> dict[str, Any]:
    """Request the existing signed Owner plan for one independently admitted mapping.

    No arguments can select a client, provider, proof, database, or permission.
    Submitting the request never modifies a boundary or creates a grant.
    """
    try:
        from kernel.owner_authorization_policy import read_policy
        principal, organization = _authority_admin_owner()
        owner = read_policy()
        if not owner.enabled or principal != owner.owner_principal or organization != owner.organization:
            raise PermissionError("CANONICAL_JASON_OWNER_REQUIRED")
        workflow = getattr(_runtime(), "client_boundary_enrollment_workflow", None)
        if workflow is None:
            raise PermissionError("CLIENT_BOUNDARY_ENROLLMENT_NOT_INDEPENDENTLY_ADMITTED")
        return workflow.submit()
    except (PermissionError, ValueError, RuntimeError, KeyError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def revoke_exact_authority_grant(grant_id: str) -> dict[str, Any]:
    """Request signed Owner Teams approval to revoke one exact finite grant."""
    try:
        app = _runtime()
        _authority_admin_owner()
        workflow = getattr(app, "authority_grant_workflow", None)
        if workflow is None:
            raise PermissionError("AUTHORITY_TEAMS_ENROLLMENT_NOT_INSTALLED")
        return workflow.revoke(grant_id=grant_id)
    except (PermissionError, ValueError, RuntimeError, KeyError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


def _active_autonomous_ticket_worker_promotion():
    return _playbook_autonomy_store().find_scope_approved(
        playbook_id=_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_ID,
        playbook_version=_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_VERSION,
        policy_id=_AUTONOMOUS_TICKET_WORKER_POLICY_ID,
        required_capabilities=_AUTONOMOUS_TICKET_WORKER_ACTION_GRANTS,
    )


def _ensure_autonomous_ticket_worker_grant(
    *,
    app: Any,
    admin: str,
    organization: str,
    capability: str,
    permission: PermissionMode,
    approval_required: bool,
) -> AuthorityGrant:
    subject = _authority_grant_subject(
        app,
        _AUTONOMOUS_TICKET_WORKER_PRINCIPAL,
        organization,
    )
    exact_capability = _exact_authority_capability(app, capability)
    grant_id = _authority_grant_id(
        subject=subject,
        capability=exact_capability,
        organization=organization,
        client_id=None,
        permission=permission,
        approval_required=approval_required,
    )
    candidate = AuthorityGrant(
        grant_id=grant_id,
        subject_id=subject,
        capability=exact_capability,
        organization_id=organization,
        client_id=None,
        permission=permission,
        approval_required=approval_required,
        status="active",
    )
    repo = app.identity_authority.grants
    existing = repo.get(grant_id)
    if existing is not None:
        if existing != candidate:
            raise ValueError("AUTONOMOUS_TICKET_WORKER_GRANT_CONFLICT")
        return existing
    _authority_grant_audit(
        app=app,
        event_type="authority.grant.create.requested",
        admin_principal=admin,
        organization=organization,
        capability=exact_capability,
        grant_id=grant_id,
    )
    repo.put(candidate)
    _authority_grant_audit(
        app=app,
        event_type="authority.grant.created",
        admin_principal=admin,
        organization=organization,
        capability=exact_capability,
        grant_id=grant_id,
    )
    return candidate


@mcp.tool()
def autonomous_ticket_worker_status() -> dict[str, Any]:
    """Owner-only: report production autonomous ticket-worker authority."""
    try:
        admin, organization = _authority_admin_owner()
        app = _runtime()
        grants = app.identity_authority.grants.list_for_subject(
            _AUTONOMOUS_TICKET_WORKER_PRINCIPAL
        )
        exact = {
            grant.capability: {
                "grant_id": grant.grant_id,
                "permission": grant.permission.value,
                "approval_required": grant.approval_required,
                "status": grant.status,
                "client_id": grant.client_id,
            }
            for grant in grants
            if grant.capability in _AUTONOMOUS_TICKET_WORKER_REQUIRED_GRANTS
        }
        promotion = _active_autonomous_ticket_worker_promotion()
        app.identity_authority.audit.append_authority_audit(
            event_type="autonomy.ticket_worker.status.read",
            correlation_id=f"autonomy-ticket-worker:{uuid4().hex}",
            principal_id=admin,
            organization_id=organization,
            capability="autonomy.ticket_worker",
            outcome="succeeded",
            reason_codes=("OWNER_STATUS_READ",),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "workload_principal": _AUTONOMOUS_TICKET_WORKER_PRINCIPAL,
        "required_grants": exact,
        "promotion": None
        if promotion is None
        else {
            "approval_id": promotion.approval_id,
            "playbook_id": promotion.playbook_id,
            "playbook_version": promotion.playbook_version,
            "policy_id": promotion.policy_id,
            "allowed_capabilities": list(promotion.allowed_capabilities),
            "approved_by": promotion.approved_by,
            "approved_at": promotion.approved_at.isoformat(),
            "expires_at": (
                promotion.expires_at.isoformat()
                if promotion.expires_at
                else None
            ),
            "status": promotion.status,
        },
        "scope": {
            "queues": ["Help Desk I", "Help Desk II", "Monitoring Alert"],
            "playbook": "Datto EDR/AV health-only",
            "disruptive_actions": "approval_required",
        },
    }


@mcp.tool()
def approve_autonomous_ticket_worker() -> dict[str, Any]:
    """Owner-only: enable exact standing authority for the production ticket worker."""
    try:
        admin, organization = _authority_admin_owner()
        if organization != "aot":
            raise PermissionError("AUTONOMOUS_TICKET_WORKER_ORGANIZATION_MISMATCH")
        app = _runtime()

        created = []
        for capability in _AUTONOMOUS_TICKET_WORKER_READ_GRANTS:
            grant = _ensure_autonomous_ticket_worker_grant(
                app=app,
                admin=admin,
                organization=organization,
                capability=capability,
                permission=PermissionMode.OBSERVE,
                approval_required=False,
            )
            created.append(grant.grant_id)

        for capability in _AUTONOMOUS_TICKET_WORKER_ACTION_GRANTS:
            grant = _ensure_autonomous_ticket_worker_grant(
                app=app,
                admin=admin,
                organization=organization,
                capability=capability,
                permission=PermissionMode.EXECUTE,
                approval_required=True,
            )
            created.append(grant.grant_id)

        promotion = _active_autonomous_ticket_worker_promotion()
        if promotion is None:
            promotion = _playbook_autonomy_store().new(
                playbook_id=_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_ID,
                playbook_version=_AUTONOMOUS_TICKET_WORKER_PLAYBOOK_VERSION,
                policy_id=_AUTONOMOUS_TICKET_WORKER_POLICY_ID,
                allowed_capabilities=_AUTONOMOUS_TICKET_WORKER_ACTION_GRANTS,
                approved_by=admin,
                expires_at=None,
            )
            _playbook_autonomy_store().put(promotion)

        app.identity_authority.audit.append_authority_audit(
            event_type="autonomy.ticket_worker.enabled",
            correlation_id=f"autonomy-ticket-worker:{uuid4().hex}",
            principal_id=admin,
            organization_id=organization,
            capability="autonomy.ticket_worker",
            outcome="succeeded",
            reason_codes=(
                promotion.approval_id,
                "HEALTH_ONLY_EDR_AV",
                "NO_DISRUPTIVE_ACTIONS",
            ),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "workload_principal": _AUTONOMOUS_TICKET_WORKER_PRINCIPAL,
        "grant_ids": created,
        "promotion_id": promotion.approval_id,
        "playbook_id": promotion.playbook_id,
        "playbook_version": promotion.playbook_version,
        "allowed_capabilities": list(promotion.allowed_capabilities),
        "expires_at": None,
    }


@mcp.tool()
def revoke_autonomous_ticket_worker(
    reason: str = "owner_disabled",
) -> dict[str, Any]:
    """Owner-only: revoke standing ticket-worker execution authority."""
    try:
        admin, organization = _authority_admin_owner()
        app = _runtime()
        current = _active_autonomous_ticket_worker_promotion()
        revoked_promotion = None
        if current is not None:
            revoked_promotion = _playbook_autonomy_store().revoke(
                current.approval_id,
                revoked_by=admin,
                reason=str(reason or "owner_disabled").strip() or "owner_disabled",
            )

        revoked_grants = []
        for grant in app.identity_authority.grants.list_for_subject(
            _AUTONOMOUS_TICKET_WORKER_PRINCIPAL
        ):
            if (
                grant.capability not in _AUTONOMOUS_TICKET_WORKER_REQUIRED_GRANTS
                or grant.status != "active"
            ):
                continue
            revoked = app.identity_authority.grants.revoke(grant.grant_id)
            if revoked is not None:
                revoked_grants.append(revoked.grant_id)
                _authority_grant_audit(
                    app=app,
                    event_type="authority.grant.revoked",
                    admin_principal=admin,
                    organization=organization,
                    capability=revoked.capability,
                    grant_id=revoked.grant_id,
                )

        app.identity_authority.audit.append_authority_audit(
            event_type="autonomy.ticket_worker.disabled",
            correlation_id=f"autonomy-ticket-worker:{uuid4().hex}",
            principal_id=admin,
            organization_id=organization,
            capability="autonomy.ticket_worker",
            outcome="succeeded",
            reason_codes=(str(reason or "owner_disabled"),),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "revoked_promotion": (
            revoked_promotion.approval_id
            if revoked_promotion is not None
            else None
        ),
        "revoked_grant_ids": revoked_grants,
    }


def _autonomy_acceptance_audit(
    *,
    event_type: str,
    principal: str,
    outcome: str,
    reason_codes: tuple[str, ...],
) -> None:
    app = _runtime()
    audit = app.identity_authority.audit
    if audit is None:
        raise RuntimeError("AUTONOMY_ACCEPTANCE_AUDIT_UNAVAILABLE")
    audit.append_authority_audit(
        event_type=event_type,
        correlation_id=f"autonomy-acceptance:{uuid4().hex}",
        principal_id=principal,
        organization_id="aot",
        capability=_AUTONOMY_ACCEPTANCE_CAPABILITY,
        outcome=outcome,
        reason_codes=reason_codes,
    )


def _active_autonomy_acceptance_promotion():
    return _playbook_autonomy_store().find_approved(
        playbook_id=_AUTONOMY_ACCEPTANCE_PLAYBOOK_ID,
        playbook_version=_AUTONOMY_ACCEPTANCE_PLAYBOOK_VERSION,
        policy_id=_AUTONOMY_ACCEPTANCE_POLICY_ID,
        capability=_AUTONOMY_ACCEPTANCE_CAPABILITY,
    )


@mcp.tool()
def autonomy_execution_acceptance_status() -> dict[str, Any]:
    """Verified AOT Owner read-only first-acceptance readiness; no approval."""
    try:
        principal, _ = _preprod_observe_status_owner()
        app = _runtime()
        grants = app.identity_authority.grants.list_for_subject(
            "jason-autonomy-worker"
        )
        exact = {
            grant.capability: {
                "grant_id": grant.grant_id,
                "permission": grant.permission.value,
                "approval_required": grant.approval_required,
                "status": grant.status,
                "client_id": grant.client_id,
            }
            for grant in grants
            if grant.capability in {
                "service.ticket.read",
                "service.company.read",
                "service.ticket.notes.search",
                _AUTONOMY_ACCEPTANCE_CAPABILITY,
            }
        }
        promotion = _active_autonomy_acceptance_promotion()
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.status.read",
            principal=principal,
            outcome="succeeded",
            reason_codes=("ACCEPTANCE_STATUS",),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status":"rejected","error_code":str(exc)}
    return {
        "status":"succeeded",
        "workload_principal":"jason-autonomy-worker",
        "required_grants":exact,
        "promotion": None if promotion is None else {
            "approval_id":promotion.approval_id,
            "playbook_id":promotion.playbook_id,
            "playbook_version":promotion.playbook_version,
            "policy_id":promotion.policy_id,
            "allowed_capabilities":list(promotion.allowed_capabilities),
            "approved_by":promotion.approved_by,
            "approved_at":promotion.approved_at.isoformat(),
            "expires_at":promotion.expires_at.isoformat() if promotion.expires_at else None,
            "status":promotion.status,
        },
        "target":{
            "ticket_id":_AUTONOMY_ACCEPTANCE_TICKET_ID,
            "ticket_number":_AUTONOMY_ACCEPTANCE_TICKET_NUMBER,
            "company_id":_AUTONOMY_ACCEPTANCE_COMPANY_ID,
            "company_name":_AUTONOMY_ACCEPTANCE_COMPANY_NAME,
        },
    }


@mcp.tool()
def approve_autonomy_execution_acceptance() -> dict[str, Any]:
    """Owner-only: approve the exact 30-minute first autonomous-write acceptance policy."""
    try:
        principal, organization = _authority_admin_owner()
        if organization != "aot":
            raise PermissionError("AUTONOMY_ACCEPTANCE_ORGANIZATION_MISMATCH")
        existing = _active_autonomy_acceptance_promotion()
        if existing is not None:
            return {
                "status":"succeeded","idempotent":True,
                "approval_id":existing.approval_id,
                "expires_at":existing.expires_at.isoformat() if existing.expires_at else None,
            }
        store = _playbook_autonomy_store()
        expires_at = datetime.now(timezone.utc) + timedelta(
            minutes=_AUTONOMY_ACCEPTANCE_PROMOTION_TTL_MINUTES
        )
        record = store.new(
            playbook_id=_AUTONOMY_ACCEPTANCE_PLAYBOOK_ID,
            playbook_version=_AUTONOMY_ACCEPTANCE_PLAYBOOK_VERSION,
            policy_id=_AUTONOMY_ACCEPTANCE_POLICY_ID,
            allowed_capabilities=(_AUTONOMY_ACCEPTANCE_CAPABILITY,),
            approved_by=principal,
            expires_at=expires_at,
        )
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.promotion.requested",
            principal=principal,
            outcome="requested",
            reason_codes=(record.approval_id,),
        )
        store.put(record)
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.promotion.created",
            principal=principal,
            outcome="succeeded",
            reason_codes=(record.approval_id,),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status":"rejected","error_code":str(exc)}
    return {
        "status":"succeeded","idempotent":False,
        "approval_id":record.approval_id,
        "playbook_id":record.playbook_id,
        "playbook_version":record.playbook_version,
        "policy_id":record.policy_id,
        "allowed_capabilities":list(record.allowed_capabilities),
        "approved_by":record.approved_by,
        "expires_at":record.expires_at.isoformat() if record.expires_at else None,
    }


@mcp.tool()
def revoke_autonomy_execution_acceptance(
    reason: str = "acceptance_complete",
) -> dict[str, Any]:
    """Owner-only: revoke the exact first autonomous-write acceptance promotion."""
    try:
        principal, _ = _authority_admin_owner()
        current = _active_autonomy_acceptance_promotion()
        if current is None:
            return {"status":"succeeded","idempotent":True,"revoked":False}
        revoked = _playbook_autonomy_store().revoke(
            current.approval_id,
            revoked_by=principal,
            reason=str(reason or "acceptance_complete").strip() or "acceptance_complete",
        )
        if revoked is None:
            raise RuntimeError("AUTONOMY_ACCEPTANCE_PROMOTION_NOT_FOUND")
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.promotion.revoked",
            principal=principal,
            outcome="succeeded",
            reason_codes=(revoked.approval_id,),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status":"rejected","error_code":str(exc)}
    return {
        "status":"succeeded","idempotent":False,"revoked":True,
        "approval_id":revoked.approval_id,
        "revoked_by":revoked.revoked_by,
        "revoked_at":revoked.revoked_at.isoformat() if revoked.revoked_at else None,
        "reason":revoked.revoke_reason,
    }


@mcp.tool()
def run_autonomy_execution_acceptance() -> dict[str, Any]:
    """Owner-only: run the exact single-note XYZ autonomous execution acceptance once."""
    try:
        principal, organization = _authority_admin_owner()
        if organization != "aot":
            raise PermissionError("AUTONOMY_ACCEPTANCE_ORGANIZATION_MISMATCH")
        app = _runtime()
        store = _playbook_autonomy_store()
        request_factory = AutonomousRequestFactory(
            principal=AutonomousPrincipal(),
            authority=app.identity_authority,
            capabilities=app.capabilities,
            approvals=app.identity_authority.approvals,
            execution_ledger=_governed_execution_ledger(),
            promotion_store=store,
        )
        reads = GovernedAutonomyReadPort(
            request_factory=request_factory,
            orchestrator=app.governed_orchestrator,
            policy_id="autonomous-execution-acceptance-read-v1",
        )
        pilot = ControlledAutonomyInternalNotePilot(
            spec=AutonomyInternalNotePilotSpec(
                ticket_id=_AUTONOMY_ACCEPTANCE_TICKET_ID,
                expected_ticket_number=_AUTONOMY_ACCEPTANCE_TICKET_NUMBER,
                company_id=_AUTONOMY_ACCEPTANCE_COMPANY_ID,
                expected_company_name=_AUTONOMY_ACCEPTANCE_COMPANY_NAME,
                playbook_id=_AUTONOMY_ACCEPTANCE_PLAYBOOK_ID,
                playbook_version=_AUTONOMY_ACCEPTANCE_PLAYBOOK_VERSION,
                policy_id=_AUTONOMY_ACCEPTANCE_POLICY_ID,
                note_title=_AUTONOMY_ACCEPTANCE_NOTE_TITLE,
                note_body=_AUTONOMY_ACCEPTANCE_NOTE_BODY,
            ),
            reads=reads,
            request_factory=request_factory,
            orchestrator=app.governed_orchestrator,
            promotion_store=store,
        )
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.execution.requested",
            principal=principal,
            outcome="requested",
            reason_codes=(str(_AUTONOMY_ACCEPTANCE_TICKET_ID),),
        )
        result = pilot.run_once()
        _autonomy_acceptance_audit(
            event_type="autonomy.acceptance.execution.completed",
            principal=principal,
            outcome=result.status,
            reason_codes=(str(result.ticket_note_id or 0),),
        )
    except Exception as exc:
        try:
            _autonomy_acceptance_audit(
                event_type="autonomy.acceptance.execution.failed",
                principal=locals().get("principal","unknown"),
                outcome="failed",
                reason_codes=(type(exc).__name__,),
            )
        except Exception:
            pass
        return {
            "status":"rejected",
            "error_code":type(exc).__name__,
            "message":str(exc)[:500],
        }
    return {
        "status":"succeeded",
        "pilot_status":result.status,
        "ticket_id":result.ticket_id,
        "ticket_number":result.ticket_number,
        "company_id":result.company_id,
        "company_name":result.company_name,
        "note_title":result.note_title,
        "ticket_note_id":result.ticket_note_id,
        "provider":result.provider,
        "correlation_id":result.correlation_id,
        "approval_id":result.approval_id,
        "idempotency_key":result.idempotency_key,
        "readback_verified":result.readback_verified,
        "duplicate_write_avoided":result.duplicate_write_avoided,
    }


def _component_approval_owner() -> tuple[str, str]:
    current = _configured_jason_owner_policy()
    if current is not None:
        return _licensed_jason_owner(current)
    principal, organization, _, _ = _authenticated_write_identity()
    owners = approval_owner_identities()
    if not owners or principal not in owners:
        raise PermissionError("DATTO_COMPONENT_APPROVAL_OWNER_REQUIRED")
    return principal, organization


def _release_approval_owner() -> tuple[str, str]:
    current = _configured_jason_owner_policy()
    if current is not None:
        return _licensed_jason_owner(current)
    # Historical profiles remain rollback-compatible until independently retired.
    # Unlike global authority-grant administration, release approval may be
    # performed by the exact licensed Owner's active Entra OAuth subject. The
    # Entra/Jason identity middleware above independently verifies bearer
    # signature, tenant, expiry and active binding before this decision.
    from jason_mcp.release_owner_identity import authorized_release_owner

    principal, organization, assurance, _ = _authenticated_write_identity()
    token = get_access_token()
    claims = (token.claims or {}) if token is not None else None
    if not authorized_release_owner(
        principal=principal,
        organization_id=organization,
        assurance=assurance,
        verified_token_claims=claims,
        existing_owner_identities=approval_owner_identities(),
    ):
        raise PermissionError("RELEASE_APPROVAL_OWNER_REQUIRED")
    return principal, organization


@mcp.tool()
def approve_release_candidate(
    release_id: str,
    candidate_sha: str,
    reason: str = "",
    action_id: str | None = None,
    scope_schema_id: str | None = None,
    reviewed_sha: str | None = None,
    rollback_sha: str | None = None,
    scope_sha256: str | None = None,
    manifest_sha256: str | None = None,
    freeze_sha256: str | None = None,
    offer_sha256: str | None = None,
    approval_request_id: str | None = None,
    affirmative_decision: str | None = None,
) -> dict[str, Any]:
    """Owner-only: approve one exact production-eligible Jason release candidate.

    This records an exact-SHA approval request in shared governed state. It does
    not promote production directly; the host Release Manager independently
    validates and consumes the request before its normal promotion transaction.
    The explicit initial-anchor selector signs only the complete Root-reviewed
    offer. Root staging and invocation remain separately authorized; the signer
    cannot install its own trust. Review through jason_mcp_status first.

    Installed coordinated-release approval uses its existing native Teams
    proof contract. Otherwise the independently authenticated Owner route
    retains its exact signed release record and separately provisioned signer.
    No production mutation occurs at request time.
    """

    typed = dict(action_id=action_id, scope_schema_id=scope_schema_id,
        reviewed_sha=reviewed_sha, rollback_sha=rollback_sha, scope_sha256=scope_sha256,
        manifest_sha256=manifest_sha256, freeze_sha256=freeze_sha256, offer_sha256=offer_sha256,
        approval_request_id=approval_request_id, affirmative_decision=affirmative_decision)
    initial = any(value is not None for value in typed.values())
    try:
        if initial:
            from jason_mcp.initial_anchor_release_approval import require_selector
            require_selector(action_id, scope_schema_id)
            # No historical/admin allowlist or just-in-time identity fallback.
            principal, organization = _licensed_jason_owner()
        else:
            principal, organization = _release_approval_owner()
            from jason_runtime.native_objective_issuance import requires_native_release_approval
            if requires_native_release_approval(_runtime()):
                # The caller is authenticated only to select a reviewed release.
                # The canonical issuer uses its own configured service identity;
                # the human decision can come only from the original Teams card.
                if (organization != "aot" or not re.fullmatch(r"[0-9a-f]{40}",candidate_sha)
                        or release_id != "release-" + candidate_sha[:16]):
                    raise PermissionError("EXACT_REVIEWED_RELEASE_REQUIRED")
                from jason_runtime.native_objective_issuance import request_reviewed
                result = request_reviewed(_runtime(),component="coordinated-release",
                                          candidate=candidate_sha)
                return {**result,"release_id":release_id,"candidate_sha":candidate_sha,
                        "channel":"microsoft_teams","request_only":True,
                        "instruction":"Review the existing Teams card if awaiting approval."}
        state_root = Path(
            os.getenv(
                "JASON_RELEASE_MANAGER_STATE_ROOT",
                "/var/lib/jason/openclaw/release-manager",
            )
        )
        from kernel.signed_owner_release import read_service_owner_signing_key

        # The MCP OAuth middleware has authenticated and resolved this exact
        # Owner subject. No model/caller-supplied identity or private signing
        # key is accepted. Absence of the separately provisioned signer denies.
        signer_path = os.getenv("JASON_OWNER_RELEASE_ED25519_KEY_PATH", "").strip()
        if not signer_path or not signer_path.startswith("/"):
            raise PermissionError("RELEASE_APPROVAL_SIGNER_NOT_CONFIGURED")
        signer = read_service_owner_signing_key(Path(signer_path))
        token = get_access_token()
        if token is None:
            raise PermissionError("RELEASE_APPROVAL_AUTHENTICATED_SESSION_REQUIRED")
        request = queue_release_approval_request(
            state_root=state_root,
            release_id=release_id,
            candidate_sha=candidate_sha,
            approved_by=principal,
            organization_id=organization,
            reason=reason,
            verified_token_claims=token.claims or {},
            service_signer=signer,
            **(typed if initial else {}),
        )
    except (PermissionError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}

    if initial:
        proof = request["signed_owner_proof"]["payload"]
        return {"status": "succeeded", "approval_status": "signed_exact_offer_only",
            "approval_id": proof["approval_id"], "expires_at": proof["expires_at"],
            **{key: request[key] for key in ("release_id", "candidate_sha", "action_id", "scope_schema_id",
                "scope_sha256", "manifest_sha256", "offer_sha256", "approved_by")},
            "root_staging_and_invocation": "separate_independently_authorized_step", "production_effects": False}
    return {
        "status": "succeeded",
        "release_id": request["release_id"],
        "candidate_sha": request["candidate_sha"],
        "approved_by": request["approved_by"],
        "approval_source": request.get("source", "authenticated_jason_mcp_owner"),
        "promotion": "separate_release_manager_transaction",
    }


@mcp.tool()
def approve_catalog_scoped_runtime_mcp_release(
    release_id: str,
    candidate_sha: str,
    manifest_sha256: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Entra-verified Owner signs ONE exact catalog-only dual-image release.

    Returns approval metadata only; neither unfreezes nor promotes anything.
    Host root independently rechecks public-key signature and full manifest.
    """
    try:
        principal, organization = _release_approval_owner()
        token = get_access_token()
        if token is None:
            raise PermissionError("CATALOG_SCOPED_OWNER_OAUTH_REQUIRED")
        signer_path = os.getenv("JASON_OWNER_RELEASE_ED25519_KEY_PATH", "").strip()
        if not signer_path.startswith("/"):
            raise PermissionError("CATALOG_SCOPED_OWNER_SIGNER_REQUIRED")
        from kernel.signed_owner_release import read_service_owner_signing_key
        from jason_mcp.catalog_scoped_promotion_approval import (
            queue_catalog_scoped_approval,
        )
        signer = read_service_owner_signing_key(Path(signer_path))
        receipt = queue_catalog_scoped_approval(
            state_root=Path("/var/lib/jason/authority/catalog-scoped-release"),
            release_id=release_id,
            candidate_sha=candidate_sha,
            manifest_sha256=manifest_sha256,
            approved_by=principal,
            organization_id=organization,
            verified_token_claims=token.claims or {},
            service_signer=signer,
            affirmative_decision=affirmative_decision,
        )
        return dict(receipt)
    except (PermissionError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def approve_audit_journal_adoption(
    release_id: str,
    candidate_sha: str,
    scope_sha256: str,
    manifest_sha256: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Owner OAuth-signs ONE Root-preflighted daily audit archive adoption.

    Separate from a full Jason software release and administrative grants.
    No device-code flow, terminal prompt, provider writes, or Root execution.
    The independent native Root consumer validates the original signed offer,
    installed Root source, freeze, and the live migration scope before cutover.
    Disabled unless a separately governed installed Root consumer is enabled.
    """
    try:
        if os.getenv("JASON_AUDIT_JOURNAL_OWNER_ISSUER_ENABLED") != "true":
            raise PermissionError("AUDIT_JOURNAL_OWNER_ISSUER_NOT_ACTIVATED")
        principal, organization = _release_approval_owner()
        token = get_access_token()
        if token is None:
            raise PermissionError("AUDIT_JOURNAL_ENTRA_BEARER_REQUIRED")
        signer_path = os.getenv("JASON_OWNER_RELEASE_ED25519_KEY_PATH", "").strip()
        if not signer_path.startswith("/"):
            raise PermissionError("AUDIT_JOURNAL_SERVICE_SIGNER_NOT_CONFIGURED")
        from kernel.signed_owner_release import read_service_owner_signing_key
        from jason_mcp.audit_journal_adoption_approval import (
            queue_exact_archive_owner_approval,
        )
        signer = read_service_owner_signing_key(Path(signer_path))
        receipt = queue_exact_archive_owner_approval(
            state_root=Path("/var/lib/jason/authority/audit-journal-release"),
            release_id=release_id,
            candidate_sha=candidate_sha,
            scope_sha256=scope_sha256,
            manifest_sha256=manifest_sha256,
            approved_by=principal,
            organization_id=organization,
            verified_token_claims=token.claims or {},
            service_signer=signer,
            affirmative_decision=affirmative_decision,
        )
        return dict(receipt)
    except (PermissionError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def approve_independent_component_release(
    component_id: str,
    candidate_sha: str,
    image_digest: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Authenticated Owner: sign ONE prepared independent-component release.

    Approval is never an install, a PMV3/PMv4 promotion, a global unfreeze, or
    a standing permission. The root-installed component-only release controller
    must independently validate and consume the time-limited signed receipt.
    Disabled until a matching governed component offer and signer are present.
    """
    try:
        principal, organization = _release_approval_owner()
        signer_path = os.getenv("JASON_OWNER_RELEASE_ED25519_KEY_PATH", "").strip()
        if not signer_path.startswith("/"):
            raise PermissionError("COMPONENT_RELEASE_SIGNER_NOT_CONFIGURED")
        from kernel.signed_owner_release import read_service_owner_signing_key
        signer = read_service_owner_signing_key(Path(signer_path))
        token = get_access_token()
        if token is None:
            raise PermissionError("COMPONENT_RELEASE_AUTHENTICATED_SESSION_REQUIRED")
        result = queue_component_release_approval(
            state_root=Path(os.getenv(
                "JASON_RELEASE_MANAGER_STATE_ROOT",
                "/var/lib/jason/openclaw/release-manager",
            )),
            component_id=component_id,
            candidate_sha=candidate_sha,
            image_digest=image_digest,
            approved_by=principal,
            organization_id=organization,
            verified_token_claims=token.claims or {},
            service_signer=signer,
            confirmed_decision=affirmative_decision,
        )
    except (PermissionError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    return {
        "status": "succeeded",
        "release_id": result["release_id"],
        "component_id": result["component_id"],
        "candidate_sha": result["candidate_sha"],
        "approved_by": result["approved_by"],
        "approval_source": result["source"],
        "promotion": "separate_root_governed_component_transaction",
    }


@mcp.tool()
def authorize_pmv4_shadow_release(
    candidate_sha: str,
    rollback_sha: str,
    scope_sha256: str,
    manifest_sha256: str,
    freeze_sha256: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Owner-only, one-use exact PMv4 shadow release authorization.

    Requires active Entra OAuth and an explicit exact-action confirmation.
    Does not install controls, deploy, restart, alter the freeze, or bypass
    the independently privileged protected breaker / release transaction.
    Disabled until the separately governed host trust installation.
    """
    try:
        if os.environ.get("JASON_PMV4_OWNER_ISSUER_ENABLED") != "true":
            raise PermissionError("PMV4_OWNER_ISSUER_NOT_INSTALLED")
        principal, organization = _release_approval_owner()
        access_token = get_access_token()
        if access_token is None or not isinstance(access_token.token, str):
            raise PermissionError("PMV4_ENTRA_OWNER_BEARER_REQUIRED")
        from jason_mcp.pmv4_owner_bridge import authorize_exact_shadow_from_mcp
        response = authorize_exact_shadow_from_mcp(
            bearer_token=access_token.token,
            verified_owner_principal=principal,
            verified_organization=organization,
            verify_entra_bearer=_entra_token_verifier.verify_signed_claims,
            candidate_sha=candidate_sha,
            rollback_sha=rollback_sha,
            scope_sha256=scope_sha256,
            manifest_sha256=manifest_sha256,
            freeze_sha256=freeze_sha256,
            affirmative_decision=affirmative_decision,
        )
        return {
            "status": "succeeded", **response,
            "production_deployment": False,
            "next_stage": "separately_governed_host_release_transaction",
        }
    except (PermissionError, ValueError, RuntimeError, OSError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def authorize_pmv4_stage_a0_install(
    candidate_sha: str,
    scope_sha256: str,
    manifest_sha256: str,
    freeze_sha256: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Queue one exact authenticated Owner decision for PMv4 Stage A0.

    Does not install, restart, deploy, unfreeze, change breaker, or grant a
    standing release authority. This tool is disabled until its separately
    governed, exact-release source profile is enabled.
    """
    try:
        if os.environ.get("JASON_PMV4_STAGE_A0_ISSUER_ENABLED") != "true":
            raise PermissionError("PMV4_STAGE_A0_OWNER_ISSUER_NOT_INSTALLED")
        principal, organization = _release_approval_owner()
        access_token = get_access_token()
        if access_token is None or not isinstance(access_token.token, str):
            raise PermissionError("PMV4_STAGE_A0_ENTRA_BEARER_REQUIRED")
        from jason_mcp.pmv4_stage_a0_owner_issuer import issue_stage_a0_request
        from jason_mcp.pmv4_owner_bridge import public_protected_main_head
        exact_binding = {
            "service": "pmv4-stage-a0-host-bootstrap",
            "candidate_sha": candidate_sha,
            "rollback_sha": "0" * 40,
            "scope_sha256": scope_sha256,
            "manifest_sha256": manifest_sha256,
            "freeze_sha256": freeze_sha256,
            "owner_principal": principal,
        }
        def consent(binding: Mapping[str, Any]) -> bool:
            return isinstance(binding, Mapping) and dict(binding) == exact_binding
        response = issue_stage_a0_request(
            bearer_token=access_token.token,
            verified_principal=principal,
            verified_organization=organization,
            verify_entra_bearer=_entra_token_verifier.verify_signed_claims,
            exact_owner_consent=consent,
            protected_main_check=public_protected_main_head,
            candidate_sha=candidate_sha,
            reviewed_scope_sha256=scope_sha256,
            manifest_sha256=manifest_sha256,
            freeze_sha256=freeze_sha256,
            affirmative_decision=affirmative_decision,
        )
        return {
            **response, "root_execution": "separately_governed_exact_stage",
            "standing_authority": False, "production_deployment": False,
        }
    except (PermissionError, ValueError, RuntimeError, OSError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def authorize_pmv4_stage_e_cutover(
    candidate_sha: str,
    rollback_sha: str,
    scope_sha256: str,
    manifest_sha256: str,
    freeze_sha256: str,
    affirmative_decision: str = "",
) -> dict[str, Any]:
    """Queue one authenticated, exact Stage E Owner decision.

    If installed and enabled, the independent root worker may consume this
    request to perform the six-unit cutover after its own production gates.
    No standing authority is granted. Disabled by default.
    """
    try:
        if os.environ.get("JASON_PMV4_STAGE_E_ISSUER_ENABLED") != "true":
            raise PermissionError("PMV4_STAGE_E_OWNER_ISSUER_NOT_INSTALLED")
        principal, organization = _release_approval_owner()
        access_token = get_access_token()
        if access_token is None or not isinstance(access_token.token, str):
            raise PermissionError("PMV4_STAGE_E_ENTRA_BEARER_REQUIRED")
        from jason_mcp.pmv4_e_owner_bridge import issue_stage_e_request
        from jason_mcp.pmv4_owner_bridge import public_protected_main_head
        exact_binding = {
            "service": "pmv4-stage-e-six-unit-cutover",
            "candidate_sha": candidate_sha, "rollback_sha": rollback_sha,
            "scope_sha256": scope_sha256, "manifest_sha256": manifest_sha256,
            "freeze_sha256": freeze_sha256, "owner_principal": principal,
        }
        def consent(binding: Mapping[str, Any]) -> bool:
            return isinstance(binding, Mapping) and dict(binding) == exact_binding
        return issue_stage_e_request(
            bearer_token=access_token.token,
            verified_principal=principal, verified_organization=organization,
            verify_entra_bearer=_entra_token_verifier.verify_signed_claims,
            exact_owner_consent=consent,
            protected_main_check=public_protected_main_head,
            candidate_sha=candidate_sha, rollback_sha=rollback_sha,
            scope_sha256=scope_sha256, manifest_sha256=manifest_sha256,
            freeze_sha256=freeze_sha256,
            affirmative_decision=affirmative_decision,
        )
    except (PermissionError, ValueError, RuntimeError, OSError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


def _component_unsupervised_block_reason(
    record: Mapping[str, Any],
) -> str | None:
    uid = str(record.get("resource_id") or "").strip()
    name = str(record.get("name") or "").strip()
    if (
        uid == DATTO_AD_HOC_POWERSHELL_UID
        or name.casefold() == DATTO_AD_HOC_POWERSHELL_NAME.casefold()
    ):
        return "DATTO_COMPONENT_AD_HOC_SHELL_CANNOT_BE_UNSUPERVISED"

    review_text = " ".join(
        (
            name,
            str(record.get("description") or ""),
        )
    ).casefold()
    for pattern in _UNSUPERVISED_COMPONENT_BLOCK_PATTERNS:
        if pattern in review_text:
            return "DATTO_COMPONENT_DISRUPTIVE_OR_DESTRUCTIVE_REVIEW_REQUIRED"
    return None


@mcp.tool()
def list_datto_component_approvals() -> dict[str, Any]:
    """List server-controlled Datto component execution classifications.

    Standing-safe components may be selected by Jason without a per-run
    technician approval. Per-run components still require the exact technician
    instruction for the specific execution. Durable registry approvals and
    revocations are included without exposing provider credentials.
    """

    try:
        _component_approval_owner()
        configured = configured_datto_components()
        records = list_component_approval_records()
    except (PermissionError, ValueError) as exc:
        return {
            "status": "rejected",
            "error_code": str(exc),
        }

    return {
        "status": "succeeded",
        "standing_safe": [
            {
                "uid": item.uid,
                "name": item.name,
                "approval_mode": item.approval_mode,
                "approval_source": item.approval_source,
                "metadata_fingerprint_present": bool(
                    item.metadata_fingerprint
                ),
            }
            for item in configured
            if item.approval_mode == "standing_safe"
        ],
        "per_run": [
            {
                "uid": item.uid,
                "name": item.name,
                "approval_mode": item.approval_mode,
                "approval_source": item.approval_source,
            }
            for item in configured
            if item.approval_mode == "per_run"
        ],
        "durable_history": [
            {
                "uid": item.uid,
                "name": item.name,
                "status": item.status,
                "approved_by": item.approved_by,
                "approved_at": item.approved_at,
                "reason": item.reason,
                "revoked_by": item.revoked_by,
                "revoked_at": item.revoked_at,
                "revoke_reason": item.revoke_reason,
            }
            for item in records[-100:]
        ],
    }


@mcp.tool()
def approve_datto_component_for_unsupervised_use(
    component_name: str,
    reason: str = "",
) -> dict[str, Any]:
    """Owner-only: approve one exact live Datto component for standing use.

    The component is resolved from the complete governed Datto catalog. The
    durable approval binds to its UID/name and reviewable metadata fingerprint.
    Obvious disruptive/destructive components and the generic PowerShell runner
    cannot be promoted to unsupervised authority by this tool.
    """

    try:
        principal, _ = _component_approval_owner()
        live = _resolve_live_datto_component_record(component_name)
        blocked = _component_unsupervised_block_reason(live)
        if blocked:
            return {
                "status": "rejected",
                "error_code": blocked,
                "component_name": str(live.get("name") or ""),
            }
        fingerprint = component_metadata_fingerprint(live)
        record = persist_component_approval(
            uid=str(live.get("resource_id") or "").strip(),
            name=str(live.get("name") or "").strip(),
            approved_by=principal,
            metadata_fingerprint=fingerprint,
            reason=reason,
        )
        selected = resolve_datto_component(
            configured_datto_components(),
            component_uid=record.uid,
            component_name=record.name,
            catalog_verified=True,
        )
    except (PermissionError, ValueError) as exc:
        return {
            "status": "rejected",
            "error_code": str(exc),
        }

    if selected.approval_mode != "standing_safe":
        return {
            "status": "rejected",
            "error_code": "DATTO_COMPONENT_CANNOT_BE_STANDING_SAFE",
            "component_uid": record.uid,
            "component_name": record.name,
        }

    return {
        "status": "succeeded",
        "component_uid": record.uid,
        "component_name": record.name,
        "approval_mode": "standing_safe",
        "approved_by": record.approved_by,
        "approved_at": record.approved_at,
        "metadata_fingerprint": record.metadata_fingerprint,
        "scope": "verified_managed_endpoints",
        "variables": "empty_or_server-governed_only",
    }


@mcp.tool()
def revoke_datto_component_unsupervised_approval(
    component_name: str,
    reason: str = "",
) -> dict[str, Any]:
    """Owner-only: revoke standing approval and return the component to per-run."""

    try:
        principal, _ = _component_approval_owner()
        requested = str(component_name or "").strip()
        if not requested:
            raise ValueError("DATTO_COMPONENT_NAME_REQUIRED")

        configured = configured_datto_components()
        matches = [
            item
            for item in configured
            if item.name.casefold() == requested.casefold()
        ]
        if len(matches) == 1:
            uid = matches[0].uid
            name = matches[0].name
        else:
            live = _resolve_live_datto_component_record(requested)
            uid = str(live.get("resource_id") or "").strip()
            name = str(live.get("name") or "").strip()

        record = persist_component_revocation(
            uid=uid,
            name=name,
            revoked_by=principal,
            reason=reason,
        )
        selected = resolve_datto_component(
            configured_datto_components(),
            component_uid=uid,
            component_name=name,
            catalog_verified=True,
        )
    except (PermissionError, ValueError) as exc:
        return {
            "status": "rejected",
            "error_code": str(exc),
        }

    return {
        "status": "succeeded",
        "component_uid": record.uid,
        "component_name": record.name,
        "approval_mode": selected.approval_mode,
        "revoked_by": record.revoked_by,
        "revoked_at": record.revoked_at,
    }


def _component_bulk_names(
    component_names: list[str] | tuple[str, ...],
    *,
    allow_empty: bool = False,
) -> list[str]:
    if not isinstance(component_names, (list, tuple)):
        raise ValueError("DATTO_COMPONENT_BULK_SELECTION_INVALID")
    names: list[str] = []
    seen: set[str] = set()
    for raw in component_names:
        name = str(raw or "").strip()
        if not name:
            continue
        folded = name.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        names.append(name)
    if not names and not allow_empty:
        raise ValueError("DATTO_COMPONENT_BULK_SELECTION_EMPTY")
    if len(names) > 1000:
        raise ValueError("DATTO_COMPONENT_BULK_SELECTION_TOO_LARGE")
    return names


@mcp.tool()
def bulk_approve_datto_components_for_unsupervised_use(
    component_names: list[str],
    reason: str = "",
) -> dict[str, Any]:
    """Owner-only bulk standing approval for selected live Datto components."""

    try:
        principal, _ = _component_approval_owner()
        names = _component_bulk_names(component_names)
    except (PermissionError, ValueError) as exc:
        return {"status": "rejected", "error_code": str(exc)}

    approved: list[dict[str, Any]] = []
    ineligible: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for name in names:
        try:
            live = _resolve_live_datto_component_record(name)
            blocked = _component_unsupervised_block_reason(live)
            if blocked:
                ineligible.append({"name": name, "reason": blocked})
                continue
            fingerprint = component_metadata_fingerprint(live)
            record = persist_component_approval(
                uid=str(live.get("resource_id") or "").strip(),
                name=str(live.get("name") or "").strip(),
                approved_by=principal,
                metadata_fingerprint=fingerprint,
                reason=reason,
            )
            selected = resolve_datto_component(
                configured_datto_components(),
                component_uid=record.uid,
                component_name=record.name,
                catalog_verified=True,
            )
            if selected.approval_mode != "standing_safe":
                ineligible.append({
                    "name": record.name,
                    "reason": "DATTO_COMPONENT_CANNOT_BE_STANDING_SAFE",
                })
                continue
            approved.append({
                "uid": record.uid,
                "name": record.name,
                "approved_at": record.approved_at,
            })
        except Exception as exc:
            failed.append({"name": name, "reason": str(exc)})

    return {
        "status": "succeeded" if not failed else "partial",
        "selected_count": len(names),
        "approved_count": len(approved),
        "ineligible_count": len(ineligible),
        "failed_count": len(failed),
        "approved": approved,
        "ineligible": ineligible,
        "failed": failed,
    }


@mcp.tool()
def bulk_revoke_datto_component_unsupervised_approvals(
    component_names: list[str],
    reason: str = "",
) -> dict[str, Any]:
    """Owner-only bulk revoke of standing Datto component approvals."""

    try:
        principal, _ = _component_approval_owner()
        names = _component_bulk_names(component_names)
    except (PermissionError, ValueError) as exc:
        return {"status": "rejected", "error_code": str(exc)}

    revoked: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for name in names:
        try:
            configured = configured_datto_components()
            matches = [
                item for item in configured
                if item.name.casefold() == name.casefold()
            ]
            if len(matches) == 1:
                uid, live_name = matches[0].uid, matches[0].name
            else:
                live = _resolve_live_datto_component_record(name)
                uid = str(live.get("resource_id") or "").strip()
                live_name = str(live.get("name") or "").strip()
            record = persist_component_revocation(
                uid=uid,
                name=live_name,
                revoked_by=principal,
                reason=reason,
            )
            revoked.append({
                "uid": record.uid,
                "name": record.name,
                "revoked_at": record.revoked_at,
            })
        except Exception as exc:
            failed.append({"name": name, "reason": str(exc)})

    return {
        "status": "succeeded" if not failed else "partial",
        "selected_count": len(names),
        "revoked_count": len(revoked),
        "failed_count": len(failed),
        "revoked": revoked,
        "failed": failed,
    }


def _activity_time(value: str, *, field: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone offset")
    return parsed.astimezone(timezone.utc)


def _ticket_activity_rows(*, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    path = Path(
        os.getenv(
            "JASON_AUTONOMY_WORKER_DB",
            "/var/lib/jason/openclaw/autonomy-operational-work.sqlite3",
        )
    )
    if not path.exists():
        return []
    connection = sqlite3.connect(
        f"file:{path}?mode=ro", uri=True, timeout=2.0
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='autonomy_ticket_activity'"
        ).fetchone()
        if table is None:
            return []
        rows = connection.execute(
            """
            SELECT ticket_id,ticket_number,title,playbook_id,source_queue,
                   phase,reason,occurred_at
            FROM autonomy_ticket_activity
            WHERE occurred_at >= ? AND occurred_at <= ?
            ORDER BY occurred_at ASC, activity_id ASC
            LIMIT ?
            """,
            (start.isoformat(), end.isoformat(), int(limit) * 100),
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


@mcp.tool()
def jason_ticket_activity_report(
    start_time: str,
    end_time: str,
    limit: int = 100,
) -> dict[str, object]:
    """Report durable Jason autonomous ticket activity for an exact time window."""

    try:
        start = _activity_time(start_time, field="start_time")
        end = _activity_time(end_time, field="end_time")
    except ValueError as exc:
        return {"status": "rejected", "error": str(exc)}
    if end < start:
        return {"status": "rejected", "error": "end_time must not precede start_time"}
    if end - start > timedelta(days=31):
        return {"status": "rejected", "error": "activity window must not exceed 31 days"}
    if not 1 <= int(limit) <= 500:
        return {"status": "rejected", "error": "limit must be between 1 and 500"}

    try:
        rows = _ticket_activity_rows(start=start, end=end, limit=int(limit))
    except (OSError, sqlite3.Error) as exc:
        return {
            "status": "unavailable",
            "error": f"ticket activity ledger unavailable: {type(exc).__name__}",
        }

    grouped: dict[int, dict[str, Any]] = {}
    for row in rows:
        ticket_id = int(row["ticket_id"])
        item = grouped.get(ticket_id)
        if item is None:
            item = {
                "ticket_id": ticket_id,
                "ticket_number": str(row["ticket_number"] or ""),
                "title": str(row["title"] or ""),
                "playbook": str(row["playbook_id"] or ""),
                "first_activity_at": str(row["occurred_at"] or ""),
                "last_activity_at": str(row["occurred_at"] or ""),
                "initial_queue": str(row["source_queue"] or ""),
                "last_queue": str(row["source_queue"] or ""),
                "initial_phase": str(row["phase"] or ""),
                "last_phase": str(row["phase"] or ""),
                "last_reason": str(row["reason"] or ""),
                "activity_events": 0,
                "phases": [],
            }
            grouped[ticket_id] = item
        item["last_activity_at"] = str(row["occurred_at"] or "")
        item["last_queue"] = str(row["source_queue"] or "")
        item["last_phase"] = str(row["phase"] or "")
        item["last_reason"] = str(row["reason"] or "")
        item["activity_events"] = int(item["activity_events"]) + 1
        phase = str(row["phase"] or "")
        if phase and phase not in item["phases"]:
            item["phases"].append(phase)

    items = sorted(
        grouped.values(),
        key=lambda item: (str(item["last_activity_at"]), int(item["ticket_id"])),
        reverse=True,
    )[: int(limit)]
    return {
        "status": "succeeded",
        "source": "jason_durable_autonomy_ticket_activity",
        "provider_independent": True,
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "ticket_count": len(items),
        "tickets": items,
    }


def _autonomous_ticket_work_snapshot() -> dict[str, Any]:
    path = Path(
        os.getenv(
            "JASON_AUTONOMY_WORKER_DB",
            "/var/lib/jason/openclaw/autonomy-operational-work.sqlite3",
        )
    )
    if not path.exists():
        return {
            "status": "unavailable",
            "items": [],
            "reason": "work_db_missing",
            "processing_state": "UNKNOWN",
            "processing_state_reason": "work_db_missing",
        }

    connection = None
    try:
        connection = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            timeout=2.0,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")

        work_columns = {
            str(row["name"])
            for row in connection.execute(
                "PRAGMA table_info(autonomy_operational_work)"
            ).fetchall()
        }
        if not {"ticket_id", "ticket_number", "playbook_id", "phase", "updated_at"}.issubset(work_columns):
            raise sqlite3.DatabaseError("operational work schema incomplete")

        rows = connection.execute(
            """
            SELECT ticket_id,ticket_number,playbook_id,phase,updated_at
            FROM autonomy_operational_work
            WHERE phase NOT IN ('complete','escalated')
            ORDER BY
                CASE
                    WHEN phase NOT LIKE 'waiting_device_access:%'
                         AND phase NOT LIKE 'waiting_recheck:%'
                         AND phase NOT IN (
                             'approval_pending','blocked','waiting_patch_approval',
                             'waiting_patch_window','waiting_client_notification_authority'
                         ) THEN 0
                    WHEN phase LIKE 'waiting_device_access:%'
                         OR phase LIKE 'waiting_recheck:%'
                         OR phase IN (
                             'approval_pending','waiting_patch_approval',
                             'waiting_patch_window','waiting_client_notification_authority'
                         ) THEN 1
                    ELSE 2
                END,
                updated_at DESC,
                ticket_id DESC
            LIMIT 5
            """
        ).fetchall()

        counts = connection.execute(
            """
            SELECT
                SUM(CASE
                    WHEN phase NOT LIKE 'waiting_device_access:%'
                         AND phase NOT LIKE 'waiting_recheck:%'
                         AND phase NOT IN (
                             'approval_pending','blocked','complete','escalated',
                             'waiting_patch_approval','waiting_patch_window',
                             'waiting_client_notification_authority'
                         )
                    THEN 1 ELSE 0 END) AS active_count,
                SUM(CASE
                    WHEN phase LIKE 'waiting_device_access:%'
                         OR phase LIKE 'waiting_recheck:%'
                         OR phase IN (
                             'approval_pending','waiting_patch_approval',
                             'waiting_patch_window','waiting_client_notification_authority'
                         )
                    THEN 1 ELSE 0 END) AS waiting_count,
                SUM(CASE WHEN phase = 'blocked' THEN 1 ELSE 0 END) AS blocked_count,
                MAX(updated_at) AS last_work_update_at
            FROM autonomy_operational_work
            WHERE phase NOT IN ('complete','escalated')
            """
        ).fetchone()

        scan_columns = {
            str(row["name"])
            for row in connection.execute(
                "PRAGMA table_info(autonomy_ticket_scan_cycle)"
            ).fetchall()
        }
        required_scan = {"scanned_at", "eligible", "active_slots", "selected"}
        scan_history: list[dict[str, Any]] = []
        if required_scan.issubset(scan_columns):
            optional_scan = [
                name
                for name in (
                    "pages_traversed",
                    "provider_items",
                    "duplicate_items",
                    "evaluated",
                    "unsupported",
                    "governance_blocked",
                    "assigned_elsewhere",
                    "waiting_device",
                    "human_review",
                )
                if name in scan_columns
            ]
            scan_select = [
                "scanned_at",
                "eligible",
                "active_slots",
                "selected",
                *optional_scan,
            ]
            scan_rows = connection.execute(
                "SELECT " + ",".join(scan_select)
                + " FROM autonomy_ticket_scan_cycle "
                  "ORDER BY scanned_at DESC LIMIT 10"
            ).fetchall()
            scan_history = [
                {name: row[name] for name in scan_select}
                for row in scan_rows
            ]

        activity_columns = {
            str(row["name"])
            for row in connection.execute(
                "PRAGMA table_info(autonomy_ticket_activity)"
            ).fetchall()
        }
        last_activity_at = ""
        if "occurred_at" in activity_columns:
            activity = connection.execute(
                "SELECT MAX(occurred_at) AS last_activity_at "
                "FROM autonomy_ticket_activity"
            ).fetchone()
            last_activity_at = str(
                (activity["last_activity_at"] if activity is not None else "") or ""
            )

        heartbeat_columns = {
            str(row["name"])
            for row in connection.execute(
                "PRAGMA table_info(autonomy_ticket_worker_heartbeat)"
            ).fetchall()
        }
        heartbeat = None
        if {"last_started_at", "last_completed_at", "state"}.issubset(heartbeat_columns):
            heartbeat = connection.execute(
                "SELECT last_started_at,last_completed_at,state "
                "FROM autonomy_ticket_worker_heartbeat "
                "ORDER BY singleton_id LIMIT 1"
            ).fetchone()
    except (sqlite3.Error, OSError) as error:
        return {
            "status": "unavailable",
            "items": [],
            "reason": type(error).__name__,
            "processing_state": "UNKNOWN",
            "processing_state_reason": "ticket_processing_evidence_unavailable",
        }
    finally:
        if connection is not None:
            connection.close()

    items = []
    for row in rows:
        phase = str(row["phase"] or "")
        if (
            phase.startswith("waiting_device_access:")
            or phase.startswith("waiting_recheck:")
            or phase in {
                "approval_pending",
                "waiting_patch_approval",
                "waiting_patch_window",
                "waiting_client_notification_authority",
                "blocked",
            }
        ):
            item_state = "WAITING" if phase != "blocked" else "BLOCKED"
        else:
            item_state = "ACTIVE"
        items.append(
            {
                "ticket_id": int(row["ticket_id"]),
                "ticket_number": str(row["ticket_number"] or ""),
                "playbook": str(row["playbook_id"] or ""),
                "phase": phase,
                "state": item_state,
                "updated_at": str(row["updated_at"] or ""),
            }
        )

    active_count = int((counts["active_count"] if counts is not None else None) or 0)
    waiting_count = int((counts["waiting_count"] if counts is not None else None) or 0)
    blocked_count = int((counts["blocked_count"] if counts is not None else None) or 0)
    last_work_update_at = str(
        (counts["last_work_update_at"] if counts is not None else "") or ""
    )

    latest_scan = scan_history[0] if scan_history else None
    eligible_now = (
        int((latest_scan or {}).get("eligible") or 0)
        if latest_scan is not None
        else None
    )
    active_slots = (
        int((latest_scan or {}).get("active_slots") or 0)
        if latest_scan is not None
        else None
    )
    selected = (
        int((latest_scan or {}).get("selected") or 0)
        if latest_scan is not None
        else None
    )
    last_successful_scan_at = str(
        (latest_scan or {}).get("scanned_at") or ""
    )
    pages_traversed = (
        int((latest_scan or {}).get("pages_traversed") or 0)
        if latest_scan is not None
        else None
    )
    provider_items = (
        int((latest_scan or {}).get("provider_items") or 0)
        if latest_scan is not None
        else None
    )
    evaluated = (
        int((latest_scan or {}).get("evaluated") or 0)
        if latest_scan is not None
        else None
    )
    unsupported = (
        int((latest_scan or {}).get("unsupported") or 0)
        if latest_scan is not None
        else 0
    )
    governance_blocked = (
        int((latest_scan or {}).get("governance_blocked") or 0)
        if latest_scan is not None
        else 0
    )
    human_required = (
        int((latest_scan or {}).get("human_review") or 0)
        if latest_scan is not None
        else 0
    )
    waiting_device = (
        int((latest_scan or {}).get("waiting_device") or 0)
        if latest_scan is not None
        else 0
    )

    scan_stale = True
    scan_age_seconds = None
    if last_successful_scan_at:
        try:
            scanned = datetime.fromisoformat(
                last_successful_scan_at.replace("Z", "+00:00")
            )
            now = datetime.now(timezone.utc)
            scan_age_seconds = max(0, int((now - scanned).total_seconds()))
            interval = max(
                1,
                int(os.getenv("JASON_AUTONOMY_WORKER_INTERVAL_SECONDS", "60")),
            )
            max_age = max(
                120,
                int(
                    os.getenv(
                        "JASON_AUTONOMY_STATUS_MAX_SCAN_AGE_SECONDS",
                        str(interval * 2),
                    )
                ),
            )
            scan_stale = scan_age_seconds > max_age
        except (TypeError, ValueError, OverflowError):
            scan_stale = True

    meaningful_progress_at = last_activity_at or last_work_update_at
    consecutive_no_progress_cycles = 0
    if meaningful_progress_at:
        try:
            progress_time = datetime.fromisoformat(
                meaningful_progress_at.replace("Z", "+00:00")
            )
        except (TypeError, ValueError, OverflowError):
            progress_time = None
    else:
        progress_time = None

    # A scan timestamp marks completion, not the start of processing. An
    # activity recorded during that scan is evidence of progress even if it
    # precedes the completion timestamp. Count only fully bounded intervals.
    for historical, previous in zip(scan_history, scan_history[1:]):
        if int(historical.get("eligible") or 0) <= 0:
            break
        try:
            scan_time = datetime.fromisoformat(
                str(historical.get("scanned_at") or "").replace("Z", "+00:00")
            )
            previous_time = datetime.fromisoformat(
                str(previous.get("scanned_at") or "").replace("Z", "+00:00")
            )
            if scan_time <= previous_time:
                break
            if progress_time is not None and progress_time > previous_time:
                break
        except (TypeError, ValueError, OverflowError):
            break
        if int(historical.get("selected") or 0) > 0:
            break
        consecutive_no_progress_cycles += 1

    heartbeat_state = (
        str(heartbeat["state"] or "")
        if heartbeat is not None
        else ""
    )
    heartbeat_last_completed_at = (
        str(heartbeat["last_completed_at"] or "")
        if heartbeat is not None
        else ""
    )

    if latest_scan is None:
        processing_state = "UNKNOWN"
        state_reason = "complete_scan_evidence_unavailable"
    elif scan_stale:
        processing_state = "UNKNOWN"
        state_reason = "latest_complete_scan_is_stale"
    elif heartbeat is not None and heartbeat_state not in {"idle", "completed", "running"}:
        processing_state = "DEGRADED"
        state_reason = "ticket_worker_heartbeat_unhealthy"
    # active_slots is observed end-of-scan occupancy, not free capacity.
    # Require sustained lack of progress before declaring a stall.
    elif eligible_now is not None and eligible_now > 0 and consecutive_no_progress_cycles >= 2:
        processing_state = "STALLED"
        state_reason = "actionable_work_has_no_meaningful_progress_for_multiple_cycles"
    elif active_count > 0:
        if blocked_count > 0 or governance_blocked > 0 or unsupported > 0:
            processing_state = "DEGRADED"
            state_reason = "active_processing_with_blocked_or_unsupported_work"
        elif eligible_now is not None and eligible_now > active_count:
            processing_state = "BACKLOGGED"
            state_reason = "actionable_work_exceeds_current_active_processing"
        else:
            processing_state = "PROCESSING"
            state_reason = "actionable_work_is_actively_processing"
    elif eligible_now is not None and eligible_now > 0:
        processing_state = "BACKLOGGED"
        state_reason = "eligible_backlog_awaiting_next_scan_without_sustained_stall"
    elif blocked_count > 0 or governance_blocked > 0:
        processing_state = "BLOCKED"
        state_reason = "no_actionable_work_selected_but_blocked_work_remains"
    elif waiting_count > 0 or waiting_device > 0 or human_required > 0:
        processing_state = "WAITING_EXPECTED"
        state_reason = "fresh_complete_scan_reports_zero_actionable_work_with_validated_waiting_work"
    elif unsupported > 0:
        processing_state = "DEGRADED"
        state_reason = "fresh_complete_scan_reports_unsupported_work"
    else:
        processing_state = "CAUGHT_UP"
        state_reason = "fresh_complete_scan_reports_zero_actionable_or_unclassified_work"

    return {
        "status": "succeeded",
        "items": items,
        "items_bounded": True,
        "item_limit": 5,
        "processing_state": processing_state,
        "processing_state_reason": state_reason,
        "active_count": active_count,
        "waiting_count": waiting_count,
        "blocked_count": blocked_count,
        "eligible_now": eligible_now,
        "active_slots": active_slots,
        "selected_last_scan": selected,
        "last_successful_scan_at": last_successful_scan_at,
        "scan_age_seconds": scan_age_seconds,
        "scan_stale": scan_stale,
        "scan_evidence_present": latest_scan is not None,
        "scan_complete": latest_scan is not None and not scan_stale,
        "pages_traversed": pages_traversed,
        "provider_items": provider_items,
        "evaluated": evaluated,
        "unsupported_count": unsupported,
        "governance_blocked_count": governance_blocked,
        "human_required_count": human_required,
        "waiting_device_count": waiting_device,
        "last_meaningful_progress_at": meaningful_progress_at,
        "consecutive_no_progress_cycles": consecutive_no_progress_cycles,
        "worker_heartbeat_state": heartbeat_state,
        "worker_last_completed_at": heartbeat_last_completed_at,
    }


@mcp.tool()
def validate_json_playbook(payload_json: str) -> dict[str, Any]:
    """Validate a declarative JSON playbook without storing or activating it."""
    try:
        _authenticated_identity()
        app = _runtime()
        known = {item.capability_name for item in app.capabilities.list_all()}
        return validate_json_playbook_payload(payload_json, known_capabilities=known)
    except (PermissionError, ValueError, RuntimeError, PlaybookValidationError) as exc:
        errors = list(getattr(exc, "errors", ()) or ())
        return {
            "status": "rejected",
            "error_code": errors[0] if errors else str(exc),
            "errors": errors,
        }


@mcp.tool()
def stage_json_playbook(payload_json: str) -> dict[str, Any]:
    """Stage an immutable JSON playbook draft; staging creates no execution authority."""
    registry = None
    try:
        principal, organization, _, _ = _authenticated_write_identity()
        if organization != "aot":
            raise PermissionError("PLAYBOOK_STAGE_ORGANIZATION_MISMATCH")
        app = _runtime()
        known = {item.capability_name for item in app.capabilities.list_all()}
        registry = open_json_playbook_registry()
        stored = registry.stage(
            parse_json_playbook_payload(payload_json),
            actor=principal,
            known_capabilities=known,
        )
        return {"status": "succeeded", **registry.summary(stored), "authority_effect": "none"}
    except (PermissionError, ValueError, RuntimeError, PlaybookValidationError) as exc:
        errors = list(getattr(exc, "errors", ()) or ())
        return {
            "status": "rejected",
            "error_code": errors[0] if errors else str(exc),
            "errors": errors,
        }
    finally:
        if registry is not None:
            registry.close()


@mcp.tool()
def list_json_playbooks() -> dict[str, Any]:
    """Read existing JSON definitions without initializing or migrating schema."""
    registry = None
    try:
        _authenticated_identity()
        registry = open_json_playbook_registry(read_only=True)
        return {
            "status": "succeeded",
            "generation": registry.generation(),
            "playbooks": [registry.summary(item) for item in registry.list_all()],
        }
    except (PermissionError, ValueError, RuntimeError) as exc:
        return {"status": "rejected", "error_code": str(exc)}
    finally:
        if registry is not None:
            registry.close()


def _request_json_playbook_admin(arguments: dict[str, Any]) -> dict[str, Any]:
    """Authenticated request ingress only; the existing signed Teams plan owns all effects."""
    try:
        _, organization = _authority_admin_owner()
        if not isinstance(arguments, dict):
            raise ValueError("JSON_ADMIN_ARGUMENT_OBJECT_REQUIRED")
        operation = arguments.get("operation")
        fields = {
            "activate": ({"playbook_id", "version"}, {"expected_fingerprint"}),
            "retire": ({"playbook_id"}, set()),
            "promote": ({"playbook_id", "version"}, {"duration_seconds"}),
            "revoke_promotion": ({"approval_id"}, {"reason"}),
            "promote_and_activate": ({"playbook_id", "version"},
                                     {"duration_seconds", "expected_fingerprint"}),
        }
        if not isinstance(operation, str) or operation not in fields:
            raise ValueError("JSON_ADMIN_OPERATION_INVALID")
        required, optional = fields[operation]
        supplied = set(arguments) - {"operation"}
        if not required <= supplied or supplied - required - optional:
            raise ValueError("JSON_ADMIN_EXACT_INPUT_FIELDS_REQUIRED")
        material = {key: value for key, value in arguments.items() if key != "operation"}
        for name in required | ({"reason"} if "reason" in material else set()):
            value = material[name]
            if (type(value) is not str or not 0 < len(value) <= 256 or value != value.strip()
                    or any(ord(char) < 32 for char in value)
                    or any(char in value for char in ("*", "?", "[", "]"))):
                raise ValueError("JSON_ADMIN_EXACT_TEXT_REQUIRED")
        if "duration_seconds" in material:
            value = material["duration_seconds"]
            if type(value) is not int or not 60 <= value <= 86400:
                raise ValueError("JSON_ADMIN_FINITE_DURATION_REQUIRED")
        if "expected_fingerprint" in material:
            value = material["expected_fingerprint"]
            if value is None or value == "":
                material["expected_fingerprint"] = None
            elif (type(value) is not str or len(value) != 64
                    or any(char not in "0123456789abcdef" for char in value)):
                raise ValueError("JSON_ADMIN_EXACT_FINGERPRINT_REQUIRED")
        workflow = getattr(_runtime(), "json_playbook_admin_workflow", None)
        if workflow is None:
            raise PermissionError("JSON_ADMIN_TEAMS_ENROLLMENT_NOT_INSTALLED")
        if organization != workflow.principal.organization_id:
            raise PermissionError("JSON_ADMIN_OWNER_ORGANIZATION_MISMATCH")
        return dict(getattr(workflow, operation)(**material))
    except (PermissionError, ValueError, RuntimeError, KeyError, OSError) as exc:
        return {"status": "rejected", "error_code": str(exc)}


@mcp.tool()
def activate_json_playbook(
    playbook_id: str,
    version: str,
    expected_fingerprint: str = "",
) -> dict[str, Any]:
    """Request signed Owner review of one exact staged JSON version."""
    return _request_json_playbook_admin({"operation": "activate", "playbook_id": playbook_id,
        "version": version, "expected_fingerprint": expected_fingerprint})


@mcp.tool()
def retire_json_playbook(playbook_id: str) -> dict[str, Any]:
    """Request signed Owner review to retire the exact current JSON version."""
    return _request_json_playbook_admin({"operation": "retire", "playbook_id": playbook_id})


def _production_commitment_snapshot() -> dict[str, object]:
    path = Path(
        os.environ.get(
            "JASON_TODO_RELEASE_STATE",
            "/var/lib/jason/openclaw/support-repair/todo-release-state.json",
        )
    )
    if not path.exists():
        return {
            "status": "unavailable",
            "reason": "todo_release_state_missing",
            "outstanding_count": 0,
            "blocked_count": 0,
            "upstream_pending_count": 0,
            "release_pending_count": 0,
            "release_queue_empty_but_upstream_pending": False,
            "items": [],
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "status": "unavailable",
            "reason": f"todo_release_state_invalid:{type(exc).__name__}",
            "outstanding_count": 0,
            "blocked_count": 0,
            "upstream_pending_count": 0,
            "release_pending_count": 0,
            "release_queue_empty_but_upstream_pending": False,
            "items": [],
        }
    items = payload.get("items") if isinstance(payload, Mapping) else {}
    items = items if isinstance(items, Mapping) else {}
    summary = payload.get("summary") if isinstance(payload, Mapping) else {}
    summary = summary if isinstance(summary, Mapping) else {}
    visible: list[dict[str, object]] = []
    for todo_id, record in sorted(items.items()):
        if not isinstance(record, Mapping):
            continue
        phase = str(record.get("phase") or "unknown")
        if phase == "complete":
            continue
        visible.append({
            "todo_id": str(todo_id),
            "issue_number": record.get("issue_number"),
            "phase": phase,
            "reason": str(record.get("reason") or "")[:500],
            "development_pr": record.get("development_pr"),
            "release_id": record.get("release_id"),
        })
        if len(visible) >= 12:
            break
    return {
        "status": "succeeded",
        "updated_at": str(payload.get("updated_at") or ""),
        "approved_commitment_count": int(summary.get("approved_commitment_count", len(items)) or 0),
        "outstanding_count": int(summary.get("outstanding_count", len(visible)) or 0),
        "blocked_count": int(summary.get("blocked_count", 0) or 0),
        "upstream_pending_count": int(summary.get("upstream_pending_count", 0) or 0),
        "release_pending_count": int(summary.get("release_pending_count", 0) or 0),
        "release_queue_empty_but_upstream_pending": bool(
            summary.get("release_queue_empty_but_upstream_pending", False)
        ),
        "phases": dict(summary.get("phases") or {}),
        "items": visible,
        "items_bounded": len(visible) < len([
            value for value in items.values()
            if isinstance(value, Mapping) and str(value.get("phase") or "") != "complete"
        ]),
    }


def _current_release_approval_policy_snapshot() -> dict[str, object]:
    """Report the Root-enforced normal production release channel, not PMv3.

    The accepted LKG and revalidated breaker establish the running release
    lineage. The separate Root-custodied deployment setting is the actual
    normal-release approval gate. Never assume that the historic LKG's
    owner_reviewed mobile mode means Teams is optional today.

    This is a read-only status surface, not a release authorization issuer.
    Invalid/missing/foreign Root evidence must return UNKNOWN, not Teams-free.
    """
    root = Path(os.environ.get(
        "JASON_RELEASE_MANAGER_STATE_ROOT",
        "/var/lib/jason/openclaw/release-manager",
    ))
    try:
        report = json.loads(
            (root / "protected-readback/production-control-state.json").read_text(
                encoding="utf-8"
            )
        )
        manifest = report["last_known_good"]["manifest"]
        breaker = report["circuit_breaker"]
        revision = str(manifest["revision"]).lower()
        if (
            not re.fullmatch(r"[0-9a-f]{40}", revision)
            or breaker.get("state") != "closed"
            or breaker.get("revalidated_revision") != revision
        ):
            raise ValueError("production revision or breaker is unverified")
        mode = str(manifest.get("mobile_release_approval_mode") or "")
        if mode != "owner_reviewed":
            return {
                "status": "unknown",
                "reason": "production_release_mode_not_owner_reviewed",
                "mode": mode or None,
                "teams_required": None,
                "revision": revision,
                "source": "root_protected_last_known_good",
            }

        # The same source-reviewed Root-custody and schema-enforcing reader
        # used by the installed native release controller. No parallel parser,
        # environment-controlled Root path or caller-provided policy is trusted.
        from kernel.signed_owner_release_v2 import (
            read_normal_release_approval_channel,
        )
        channel = read_normal_release_approval_channel()
        if channel not in ("legacy_oauth_owner", "signed_teams_owner_only"):
            raise ValueError("normal release channel is unrecognized")
        return {
            "status": "current",
            "mode": ("signed_teams_owner_only" if channel == "signed_teams_owner_only"
                     else mode),
            "teams_required": channel == "signed_teams_owner_only",
            "release_channel": channel,
            "protected_lkg_mode": mode,
            "revision": revision,
            "source": "root_custodied_deployment_policy",
        }
    except (OSError, ValueError, PermissionError, TypeError, KeyError, AttributeError):
        return {
            "status": "unknown",
            "reason": "protected_production_approval_evidence_unavailable_or_mismatched",
            "mode": None,
            "teams_required": None,
            "source": "root_custodied_deployment_policy",
        }


def _pmv3_engineering_snapshot() -> dict[str, object]:
    path = Path(
        os.environ.get(
            "JASON_PMV3_ENGINEERING_STATE",
            "/var/lib/jason/openclaw/support-repair/pmv3-engineering-controller-state.json",
        )
    )
    if not path.exists():
        return {
            "status": "unavailable",
            "reason": "pmv3_controller_state_missing",
            "pass_count": 0,
            "teams_only_approval": None,
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "status": "unavailable",
            "reason": f"pmv3_controller_state_invalid:{type(exc).__name__}",
            "pass_count": 0,
            "teams_only_approval": None,
        }
    if not isinstance(payload, Mapping):
        return {
            "status": "unavailable",
            "reason": "pmv3_controller_state_invalid_shape",
            "pass_count": 0,
            "teams_only_approval": None,
        }
    passes = payload.get("passes")
    passes = passes if isinstance(passes, list) else []
    last_pass = passes[-1] if passes and isinstance(passes[-1], Mapping) else {}
    raw_queue = payload.get("integration_queue")
    if isinstance(raw_queue, Mapping):
        integration_queue = {
            key: raw_queue.get(key)
            for key in (
                "status", "gate_context", "main_sha", "production_lkg_sha",
                "release_lock_active", "release_candidate_sha", "train_id",
                "train_prs", "queue_depth", "last_action", "updated_at",
                "error_type", "reason",
            )
            if key in raw_queue
        }
    else:
        integration_queue = {"status": "unavailable", "reason": "pmv3_integration_queue_state_missing"}
    return {
        "status": str(payload.get("status") or "unknown"),
        "reason": str(payload.get("reason") or ""),
        "started_at": str(payload.get("started_at") or ""),
        "finished_at": str(payload.get("finished_at") or ""),
        "pass_count": int(payload.get("pass_count") or len(passes)),
        "last_disposition": str(last_pass.get("disposition") or ""),
        "last_progress_sha256": str(last_pass.get("progress_sha256") or ""),
        "unchanged_passes": int(last_pass.get("unchanged_passes") or 0),
        "teams_only_approval": (
            payload.get("teams_only_approval")
            if isinstance(payload.get("teams_only_approval"), bool)
            else None
        ),
        "integration_queue": integration_queue,
    }


def _owner_identity_policy_readback() -> dict[str, Any]:
    """Read-only effective policy and caller classification; no raw claims."""
    from jason_mcp.owner_policy import OwnerPolicyError, POLICY_ID
    result = {"policy_id": POLICY_ID, "readback_only": True}
    try:
        policy = _configured_jason_owner_policy()
    except OwnerPolicyError as exc:
        return {**result, "policy_status": str(exc), "caller_status": "not_evaluated"}
    if policy is None:
        return {**result, "policy_status": "legacy_policy_not_current",
                "caller_status": "not_evaluated"}
    result.update(policy_status="canonical", microsoft_admin_is_jason_owner=False)
    token = get_access_token()
    claims = (getattr(token, "claims", None) or {}) if token is not None else {}
    if claims.get("tid") != policy.tenant:
        result["caller_status"] = "authentication_unverified"
    elif claims.get("oid") == policy.microsoft_admin_oid:
        result["caller_status"] = "microsoft_admin_not_jason_owner"
    elif not policy.matches_claims(claims):
        result["caller_status"] = "not_jason_owner"
    else:
        try:
            _licensed_jason_owner(policy)
        except (PermissionError, LookupError, AttributeError, RuntimeError, OSError):
            result["caller_status"] = "licensed_owner_binding_not_verified"
        else:
            result["caller_status"] = "verified_licensed_jason_owner"
    return result


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, open_world_hint=False,
    ),
)
def jason_mcp_status(
    review_action_id: str | None = None,
    review_scope_schema_id: str | None = None,
) -> dict[str, object]:
    """Return governed state or inspect an exact Owner-only anchor review.

    Initial setup reads the existing offer. The maintenance selector reads
    an existing Root receipt only. It never starts the worker, refreshes
    a preflight, prepares a proposal or supplies approval arguments.
    """
    if review_action_id is not None or review_scope_schema_id is not None:
        from jason_runtime.native_approval_boundary import MAINTENANCE_ANCHOR_SUCCESSOR
        if (review_action_id, review_scope_schema_id) == MAINTENANCE_ANCHOR_SUCCESSOR:
            from jason_mcp.initial_anchor_release_approval import review_maintenance_anchor
            try:
                owner = _licensed_jason_owner()
                result = review_maintenance_anchor(_runtime())
                if _licensed_jason_owner() != owner:
                    raise PermissionError("JASON_OWNER_BINDING_NOT_VERIFIED")
                return result
            except (OSError, ValueError, LookupError, AttributeError, TypeError, RuntimeError) as exc:
                # Never expose native diagnostics, paths or another operation's profile.
                code = str(exc)
                if isinstance(exc, FileNotFoundError):
                    code = "MAINTENANCE_PROFILE_UNAVAILABLE"
                elif code not in {"JASON_LICENSED_OWNER_REQUIRED", "JASON_OWNER_BINDING_NOT_VERIFIED",
                                  "MAINTENANCE_V2_NOT_REGISTERED", "MAINTENANCE_V2_NOT_READY",
                                  "MAINTENANCE_ANCHOR_REVIEW_CHANGED"}:
                    code = "MAINTENANCE_ANCHOR_REVIEW_UNAVAILABLE"
                return {"status": "rejected", "error_code": code}
        try:
            from jason_mcp.initial_anchor_release_approval import require_selector, review_initial_anchor_offer
            require_selector(review_action_id, review_scope_schema_id)
            _licensed_jason_owner()
            return review_initial_anchor_offer(action_id=review_action_id,
                scope_schema_id=review_scope_schema_id)
        except (PermissionError, ValueError, OSError, json.JSONDecodeError) as exc:
            return {"status": "rejected", "error_code": str(exc)}

    actions = _active_action_capabilities()
    write_enabled = bool(actions)

    autonomy_work = _autonomous_ticket_work_snapshot()
    pmv3_engineering = _pmv3_engineering_snapshot()
    live_release_approval = _current_release_approval_policy_snapshot()
    pmv3_engineering["historical_teams_only_approval"] = (
        pmv3_engineering.get("teams_only_approval")
    )
    # Preserve the original historical value separately. This compatibility
    # field must reflect CURRENT authorization, not a November engineering
    # train that can never be the source of live Owner approval.
    pmv3_engineering["teams_only_approval"] = live_release_approval["teams_required"]
    pmv3_engineering["release_approval_policy"] = live_release_approval
    pmv3_engineering["ticket_processing"] = {
        key: autonomy_work.get(key)
        for key in (
            "processing_state",
            "processing_state_reason",
            "eligible_now",
            "active_count",
            "waiting_count",
            "blocked_count",
            "active_slots",
            "selected_last_scan",
            "last_successful_scan_at",
            "scan_age_seconds",
            "scan_stale",
            "scan_complete",
            "unsupported_count",
            "governance_blocked_count",
            "human_required_count",
            "last_meaningful_progress_at",
            "consecutive_no_progress_cycles",
        )
    }

    return {
        "status": "ok",
        "owner_identity_policy": _owner_identity_policy_readback(),
        "service": "jason-mcp",
        "mode": (
            "governed-read-plus-actions"
            if write_enabled
            else "read-only"
        ),
        "phase": (
            "governed-action-pilot"
            if write_enabled
            else "governed-read-pilot"
        ),
        "governed_execution": "central-orchestrator",
        "generic_execution_tool": True,
        "direct_provider_access": False,
        "write_tools_enabled": write_enabled,
        "write_capabilities": actions,
        "write_authority": (
            "jason_exact_grant_plus_server_governed_approval_policy"
            if write_enabled
            else None
        ),
        "datto_component_approval_policy": (
            "server_classified_standing_safe_or_per_run"
            if "automation.component.execute" in actions
            else None
        ),
        "autonomy_work": autonomy_work,
        "production_commitments": _production_commitment_snapshot(),
        "pmv3_engineering": pmv3_engineering,
        "release_approval_policy": live_release_approval,
    }












def _capability_metadata(capability: Any) -> dict[str, Any]:
    metadata = dict(capability.metadata or {})

    read_only = (
        str(metadata.get("read_only", "")).strip().lower()
        == "true"
    )
    write_capability = (
        str(metadata.get("write_capability", "")).strip().lower()
        == "true"
    )
    action_enabled = (
        str(metadata.get("mcp_action_enabled", "")).strip().lower()
        == "true"
    )

    return {
        "capability": capability.capability_name,
        "display_name": capability.display_name,
        "lifecycle": capability.lifecycle_status.value,
        "risk": capability.risk_level.value,
        "read_only": read_only,
        "write_capability": write_capability,
        "action_enabled": action_enabled,
        "classification": (
            "read"
            if read_only
            else "action"
            if write_capability
            else "operation"
        ),
        "resource_types": [
            value.strip()
            for value in str(
                metadata.get("resource_types", "")
            ).split(",")
            if value.strip()
        ],
        "operation": str(
            metadata.get("operation", "")
        ).strip(),
        "selector_keys": [
            value.strip()
            for value in str(
                metadata.get("selector_keys", "")
            ).split(",")
            if value.strip()
        ],
        "fact_hints": [
            value.strip()
            for value in str(
                metadata.get("fact_hints", "")
            ).split(",")
            if value.strip()
        ],
        "canonical_facts": [
            value.strip()
            for value in str(
                metadata.get("canonical_facts", "")
            ).split(",")
            if value.strip()
        ],
        "input_schema": capability.input_schema_reference,
        "output_schema": capability.output_schema_reference,
        "approval_required": capability.approval.required,
        "tenant_isolation_required": (
            capability.tenant_isolation_required
        ),
        "client_isolation_required": (
            capability.client_isolation_required
        ),
    }


def _discoverable_capabilities() -> list[dict[str, Any]]:
    app = _runtime()

    result = []

    for capability in app.capabilities.list_all():
        projected = _capability_metadata(capability)

        if projected["lifecycle"] != "active":
            continue

        if not projected["resource_types"]:
            continue

        # Reads are discoverable when active. Mutating capabilities require an
        # explicit MCP action activation flag in addition to ACTIVE lifecycle.
        # This prevents a provider/runtime activation from silently exposing a
        # new conversational write surface.
        if (
            not projected["read_only"]
            and not projected["action_enabled"]
        ):
            continue

        result.append(projected)

    return sorted(
        result,
        key=lambda item: item["capability"],
    )


def _active_action_capabilities() -> list[str]:
    return sorted(
        item["capability"]
        for item in _discoverable_capabilities()
        if (
            item["read_only"] is False
            and item["action_enabled"] is True
        )
    )


def _annotate_requester_eligibility(
    result: Mapping[str, Any],
) -> dict[str, Any]:
    """Add bounded requester-specific authority eligibility to discovery."""

    app = _runtime()

    (
        principal,
        organization,
        assurance,
        client_id,
    ) = _authenticated_identity()

    def annotate(
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        projected = dict(item)

        requested_mode = (
            PermissionMode.OBSERVE
            if projected.get("read_only") is True
            else PermissionMode.EXECUTE
        )

        try:
            scoped_client = require_group_pilot_client_scope(
                capability_name=str(projected.get("capability") or ""),
                principal_id=principal, organization_id=organization,
                bound_client_id=client_id,
            )
        except PermissionError:
            projected["permission_mode"] = requested_mode.value
            projected["authority_outcome"] = "denied"
            projected["potentially_eligible"] = False
            return projected
        decision = app.identity_authority.evaluate(
            AuthorityRequest(
                request_id=(
                    f"discover_{uuid4().hex}"
                ),
                correlation_id=(
                    f"corr_discover_{uuid4().hex}"
                ),
                principal_id=principal,
                organization_id=organization,
                client_id=scoped_client,
                capability=str(
                    projected.get("capability")
                    or ""
                ),
                requested_mode=requested_mode,
                authentication_assurance=assurance,
            )
        )

        projected["permission_mode"] = (
            requested_mode.value
        )

        projected["authority_outcome"] = (
            decision.outcome.value
        )

        projected["potentially_eligible"] = (
            decision.outcome
            in {
                AuthorityOutcome.ALLOWED,
                AuthorityOutcome.APPROVAL_REQUIRED,
            }
        )

        return projected

    output = dict(result)

    capabilities = output.get("capabilities")

    if isinstance(capabilities, list):
        output["capabilities"] = [
            annotate(item)
            for item in capabilities
            if isinstance(item, Mapping)
        ]

    alternatives = output.get("alternatives")

    if isinstance(alternatives, list):
        output["alternatives"] = [
            annotate(item)
            for item in alternatives
            if isinstance(item, Mapping)
        ]

    return output


def _dynamic_capability_allowed(
    capability_name: str,
) -> bool:
    target = str(capability_name).strip()

    return any(
        item["capability"] == target
        for item in _discoverable_capabilities()
    )


def _dynamic_read_capability_allowed(
    capability_name: str,
) -> bool:
    target = str(capability_name).strip()

    return any(
        item["capability"] == target
        and item["read_only"] is True
        for item in _discoverable_capabilities()
    )


def _discoverable_capability(
    capability_name: str,
) -> dict[str, Any] | None:
    target = str(capability_name).strip()

    for item in _discoverable_capabilities():
        if item["capability"] == target:
            return item

    return None



def _strip_dynamic_navigation(
    value: Any,
) -> Any:
    """Remove provider navigation/transport URLs from model evidence."""

    if isinstance(value, Mapping):
        clean = {}

        for key, item in value.items():
            normalized = str(key).casefold()

            if (
                normalized.endswith("url")
                or normalized in {
                    "href",
                    "link",
                    "links",
                }
            ):
                continue

            clean[str(key)] = (
                _strip_dynamic_navigation(item)
            )

        return clean

    if isinstance(value, (list, tuple)):
        return [
            _strip_dynamic_navigation(item)
            for item in value[:100]
        ]

    return value


def _project_dynamic_evidence(
    capability_name: str,
    output: Mapping[str, Any],
) -> Any:
    """Bound evidence without assuming a technician question.

    Existing normalized provider results are preferred. Provider-wide discovery
    pages are never projected through the generic MCP interface.
    """

    if capability_name == "endpoint.device.search":
        return _project_endpoint_search(output)

    if capability_name == "endpoint.device.read":
        return _project_endpoint_read(output)

    if capability_name == "endpoint.audit.read":
        return _project_endpoint_audit(output)

    if capability_name == "endpoint.alert.search":
        return _project_endpoint_collection(
            output,
            collection_kind="alerts",
        )

    if capability_name == "endpoint.software.search":
        return _project_endpoint_collection(
            output,
            collection_kind="software",
        )

    if capability_name == "endpoint.patch.search":
        return _project_endpoint_collection(
            output,
            collection_kind="patches",
        )

    data = output.get("data")

    if not isinstance(data, Mapping):
        return _safe(output)

    provider_data = data.get("provider_data")

    if capability_name == "automation.component.search":
        raw_matches = data.get("resource_matches")
        if not isinstance(raw_matches, (list, tuple)):
            raw_matches = []
        projected_matches: list[dict[str, Any]] = []
        for item in raw_matches[:5000]:
            if not isinstance(item, Mapping):
                continue
            projected_matches.append(
                {
                    str(key): _safe(value)
                    for key, value in item.items()
                    if str(key) in {
                        "resource_id",
                        "name",
                        "description",
                        "category",
                        "credentials_required",
                        "variables",
                    }
                }
            )
        return {
            "provider": _safe(output.get("provider")),
            "provider_capability": _safe(output.get("provider_capability")),
            "resource_matches": projected_matches,
            "match_count": len(raw_matches),
            "discovery_complete": data.get("discovery_complete") is True,
            "raw_provider_evidence_exposed": False,
        }

    # Never expose provider-wide raw discovery pages through the dynamic
    # interface. Prefer normalized resource matches when they exist.
    matches = data.get("resource_matches")

    if isinstance(matches, (list, tuple)):
        return {
            "provider": _safe(output.get("provider")),
            "provider_capability": _safe(
                output.get("provider_capability")
            ),
            "resource_matches": _safe(matches),
            "match_count": len(matches),
            "raw_provider_evidence_exposed": False,
        }

    if isinstance(provider_data, Mapping):
        provider_data = dict(provider_data)

        provider_data.pop("pages", None)

        return {
            "provider": _safe(output.get("provider")),
            "provider_capability": _safe(
                output.get("provider_capability")
            ),
            "data": _safe(
                _strip_dynamic_navigation(
                    provider_data
                )
            ),
            "raw_provider_evidence_exposed": False,
        }

    return _safe(output)



def _filter_discoverable_capabilities(
    resource_type: str = "",
    operation: str = "",
    facts: str = "",
) -> dict[str, Any]:
    """Apply strict registry filters and retain safe same-resource alternatives."""

    resource_filter = str(resource_type).strip().casefold()
    operation_filter = str(operation).strip().casefold()

    fact_terms = {
        term.strip().casefold()
        for term in str(facts).replace(",", " ").split()
        if term.strip()
    }

    available = _discoverable_capabilities()
    matches = []

    for item in available:
        if resource_filter:
            resource_types = {
                value.casefold()
                for value in item["resource_types"]
            }

            if resource_filter not in resource_types:
                continue

        if operation_filter:
            if item["operation"].casefold() != operation_filter:
                continue

        if fact_terms:
            phrases = [
                value.casefold()
                for value in (
                    item["fact_hints"]
                    + item["canonical_facts"]
                    + [item["display_name"]]
                )
            ]

            tokens = {
                token
                for phrase in phrases
                for token in phrase.replace(
                    "/",
                    " ",
                ).replace(
                    "-",
                    " ",
                ).split()
            }

            if not any(
                term in tokens
                or any(
                    term == phrase
                    for phrase in phrases
                )
                for term in fact_terms
            ):
                continue

        matches.append(item)

    result: dict[str, Any] = {
        "status": "succeeded",
        "capability_count": len(matches),
        "capabilities": matches,
        "source": "jason_live_capability_registry",
        "exact_filter_match": bool(matches),
        "filter_semantics": {
            "resource_type": "exact_when_supplied",
            "operation": "exact_registry_operation_when_supplied",
            "facts": "capability_hint_filter_when_supplied",
        },
    }

    if matches:
        if resource_filter:
            result["resource_capability_available"] = True
            # A named read may require narrower selectors than a generic
            # schema-proven read. Advertise the alternative for deliberate
            # selection, never automatic execution or authorization bypass.
            generic = [
                item for item in available
                if item["capability"] in {
                    "service.entity.search", "service.entity.read"
                }
                and resource_filter in {
                    v.casefold() for v in item["resource_types"]
                }
                and item["capability"] not in {
                    candidate["capability"] for candidate in matches
                }
            ]
            if generic:
                result["alternatives"] = generic
                result["alternative_count"] = len(generic)
                result["selection_guidance"] = (
                    "Schema-proven generic Autotask reads are candidate "
                    "alternatives when a named route lacks appropriate "
                    "selectors. Select explicitly and independently check "
                    "provider and requester authorization; never retry "
                    "a denied read as a generic query."
                )
        return result

    if not resource_filter:
        return result

    alternatives = []

    for item in available:
        resource_types = {
            value.casefold()
            for value in item["resource_types"]
        }

        if resource_filter in resource_types:
            alternatives.append(item)

    result["resource_capability_available"] = bool(alternatives)
    result["alternative_count"] = len(alternatives)
    result["alternatives"] = alternatives

    if alternatives:
        result["selection_guidance"] = (
            "No exact registry filter match was found, but active governed "
            "capabilities exist for this resource type. Evaluate the "
            "listed alternatives before concluding that the resource cannot "
            "be read. A search operation can be the supported lookup path "
            "for an exact identifier or number."
        )
    else:
        result["selection_guidance"] = (
            "No active governed capability is registered for this "
            "resource type."
        )

    return result


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, open_world_hint=False,
    ),
)
def discover_capabilities(
    resource_type: str = "",
    operation: str = "",
    facts: str = "",
) -> dict[str, Any]:
    """Discover Jason's currently active governed capabilities.

    resource_type, operation, and facts are registry filters. In particular,
    operation is an exact registry operation and must not be inferred directly
    from conversational verbs such as read, get, or show. A request to read a
    known object may be satisfiable through an active search capability.

    When exact filters produce no match, same-resource active governed read
    alternatives are returned when available. Evaluate those alternatives
    before concluding that Jason lacks a capability for the resource.
    """

    return _annotate_requester_eligibility(
        _filter_discoverable_capabilities(
            resource_type=resource_type,
            operation=operation,
            facts=facts,
        )
    )


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, open_world_hint=True,
    ),
)
def execute_read_capability(
    capability: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute one discovered Jason read capability through governance.

    The capability must currently be active, read-only, and present in Jason's
    live capability registry. Jason performs identity/authority evaluation and
    Central Orchestrator execution. Provider credentials are never exposed.

    For automation.job.output.read, use the exact output_read_arguments
    returned by automation.component.execute. Missing job/device/component
    selectors are a request-construction error, not evidence of a Datto or
    provider failure. Correct the selectors and retry the read-only operation;
    never redispatch a component because an output-read request was incomplete.
    """

    capability_name = str(capability).strip()

    if not capability_name:
        return {
            "status": "rejected",
            "error_code": "capability_required",
        }

    if not _dynamic_read_capability_allowed(
        capability_name
    ):
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": (
                "capability_not_active_read_only"
            ),
        }

    read_arguments = dict(arguments or {})

    if capability_name == "automation.job.output.read":
        selector_bundle = read_arguments.get(
            "output_read_arguments"
        )

        if isinstance(selector_bundle, Mapping):
            for key in (
                "resource_id",
                "device_uid",
                "component_uid",
                "stream",
            ):
                if (
                    not read_arguments.get(key)
                    and selector_bundle.get(key)
                ):
                    read_arguments[key] = (
                        selector_bundle.get(key)
                    )

        resource_id = str(
            read_arguments.get("resource_id")
            or read_arguments.get("job_uid")
            or ""
        ).strip()

        device_uid = str(
            read_arguments.get("device_uid")
            or read_arguments.get(
                "target_device_uid"
            )
            or ""
        ).strip()

        component_uid = str(
            read_arguments.get("component_uid")
            or read_arguments.get("component_id")
            or ""
        ).strip()

        stream = str(
            read_arguments.get("stream")
            or "stdout"
        ).strip().casefold()

        missing_arguments = []

        if not resource_id:
            missing_arguments.append(
                "resource_id"
            )

        if not device_uid:
            missing_arguments.append(
                "device_uid"
            )

        if not component_uid:
            missing_arguments.append(
                "component_uid"
            )

        if missing_arguments:
            return {
                "status": "rejected",
                "capability": capability_name,
                "error_code": (
                    "AUTOMATION_JOB_OUTPUT_SELECTORS_REQUIRED"
                ),
                "reason_codes": [
                    "AUTOMATION_JOB_OUTPUT_SELECTORS_REQUIRED",
                ],
                "failure_domain": (
                    "request_construction"
                ),
                "provider_called": False,
                "retryable": True,
                "missing_arguments": (
                    missing_arguments
                ),
                "required_arguments": [
                    "resource_id",
                    "device_uid",
                    "component_uid",
                ],
                "defaulted_arguments": {
                    "stream": "stdout",
                },
                "do_not_redispatch": True,
                "operator_message": (
                    "The output-read request is incomplete. "
                    "This is not evidence of a Datto/provider "
                    "failure. Supply the exact job, device, and "
                    "component selectors and retry this read-only "
                    "operation. Do not rerun the component."
                ),
            }

        if stream not in {
            "stdout",
            "stderr",
            "all",
        }:
            return {
                "status": "rejected",
                "capability": capability_name,
                "error_code": (
                    "AUTOMATION_JOB_OUTPUT_STREAM_INVALID"
                ),
                "reason_codes": [
                    "AUTOMATION_JOB_OUTPUT_STREAM_INVALID",
                ],
                "failure_domain": (
                    "request_construction"
                ),
                "provider_called": False,
                "retryable": True,
                "allowed_streams": [
                    "stdout",
                    "stderr",
                    "all",
                ],
                "do_not_redispatch": True,
            }

        # Only the exact provider-neutral selectors required by the governed
        # Datto read path are forwarded.
        read_arguments = {
            "resource_id": resource_id,
            "device_uid": device_uid,
            "component_uid": component_uid,
            "stream": stream,
        }

    if capability_name == "automation.component.search":
        read_arguments = (
            _canonical_datto_component_search_arguments(
                read_arguments
            )
        )

    if capability_name == "endpoint.security.detection.read":
        correlation_requested = bool(
            str(read_arguments.get("threat_reference") or "").strip()
        )
        supplied_alert_id = str(
            read_arguments.get("alert_id") or ""
        ).strip()
        if supplied_alert_id and not _is_canonical_uuid(supplied_alert_id):
            correlation_requested = True

        if correlation_requested:
            return _governed_datto_threat_correlation_read(
                read_arguments
            )

    result = _governed_read(
        capability_name=capability_name,
        arguments=read_arguments,
    )

    if result.get("status") != "succeeded":
        # These are classifications, not authorization shortcuts. Never
        # automatically retry a denied read through a different capability.
        reason_codes = result.get("reason_codes") or []
        if "client_context_required" in reason_codes:
            result["failure_domain"] = "requester_authorization"
            result["fallback_permitted"] = False
        elif result.get("error_code") == "INVALID_CAPABILITY_ARGUMENTS":
            result["failure_domain"] = "request_construction"
            result["fallback_permitted"] = False
            result["operator_message"] = (
                "Correct the selectors against the discovered capability "
                "schema before retrying. This is not a provider permission "
                "failure."
            )
        elif str(result.get("error_code") or "").startswith("PROVIDER_HTTP_STATUS_"):
            result["failure_domain"] = "provider_response"
            result["fallback_permitted"] = False
        return result

    evidence = result.get("evidence")

    # Existing _governed_read projections are already safe for known
    # capabilities. For every dynamically discovered capability that does not
    # have a dedicated projection, apply a provider-neutral evidence boundary.
    known_projected = {
        "endpoint.device.search",
        "endpoint.device.read",
        "endpoint.audit.read",
        "endpoint.alert.search",
        "endpoint.software.search",
        "endpoint.patch.search",
        # This capability has its own source-contract-bounded projector in
        # _governed_read_for_identity. Reapplying the generic dynamic evidence
        # boundary here would silently truncate its already-safe 1000-record
        # fleet dataset back to 100 and make fleet-wide analytics incomplete.
        "print.meter.usage.search",
        "print.fleet.usage.rank",
    }

    if capability_name not in known_projected:
        raw_output = result.pop(
            "_raw_output",
            None,
        )

        if isinstance(raw_output, Mapping):
            result["evidence"] = (
                _project_dynamic_evidence(
                    capability_name,
                    raw_output,
                )
            )
        else:
            # _governed_read currently returns its bounded evidence rather
            # than raw provider output. Re-bound that result here and strip
            # provider-wide page collections defensively.
            if isinstance(evidence, Mapping):
                clean = dict(evidence)

                clean.pop("pages", None)

                nested = clean.get("data")

                if isinstance(nested, Mapping):
                    nested = dict(nested)
                    nested.pop("pages", None)
                    clean["data"] = nested

                provider_data = clean.get(
                    "provider_data"
                )

                if isinstance(
                    provider_data,
                    Mapping,
                ):
                    provider_data = dict(
                        provider_data
                    )

                    provider_data.pop(
                        "pages",
                        None,
                    )

                    clean[
                        "provider_data"
                    ] = provider_data

                result["evidence"] = _safe(
                    _strip_dynamic_navigation(
                        clean
                    )
                )
            else:
                result["evidence"] = _safe(
                    evidence
                )

    # Generic safe projections can cap KFS's rich DeviceList to 100 entries.
    # Do not then claim the full 443+ device fleet was returned. Preserve a
    # deterministic continuation offset while retaining the existing bound.
    if capability_name == "print.device.search":
        result["evidence"] = _repair_kfs_device_projection_pagination(
            result.get("evidence")
        )

    # The native Production Manager cannot accept a read-surface release
    # based on HTTP 200 alone. Only a real Entra-authenticated owner request
    # that passed ordinary requester release authorization may furnish
    # non-sensitive external functional acceptance evidence. Never mint
    # evidence from service-only canaries or from failed/denied calls.
    if capability_name in {
        "service.ticket.count", "service.ticket.search",
        "service.ticket.read", "service.entity.search",
    }:
        try:
            owner_principal, owner_org, _, owner_client = _authenticated_identity()
            record_authenticated_owner_read(
                capability=capability_name, arguments=read_arguments,
                result=result, principal_id=owner_principal,
                organization_id=owner_org, client_id=owner_client,
                live_profile=os.getenv("JASON_PROVIDER_READ_ACTIVATION_PROFILE", ""),
            )
        except (PermissionError, OSError, ValueError):
            # A missing optional canary must never disrupt the authorized
            # requester read. It fails the separate deployment gate instead.
            pass

    return result


@mcp.tool()
def verify_release_ticket_read_canary(
    release_candidate_sha: str,
    phase: str,
    created_after: str,
    created_before: str,
    page_size: int = 50,
) -> dict[str, Any]:
    """Verify complete live Autotask reads under this MCP requester's own identity.

    This is a read-only functional probe, NOT a provider-access exception or
    an authorization to deploy. Every individual count, search and exact read
    goes through the existing execute_read_capability -> _governed_read path,
    which independently enforces the connected Microsoft identity, trusted
    Jason binding, JKD-001 grants and requester information-release rules.
    No ticket content or raw provider responses are ever returned.
    """
    from orchestrator.foundational_ticket_read_acceptance import (
        TicketReadCanaryError,
        run_ticket_read_canary,
    )

    try:
        # Fail before any provider call for an unbound/non-human requester.
        _authenticated_identity()
    except (PermissionError, ValueError, RuntimeError):
        return {
            "status": "denied",
            "error_code": "MCP_AUTHENTICATED_REQUESTER_REQUIRED",
            "customer_data_included": False,
        }

    # This revision is injected by the immutable native Docker release path.
    # Never trust a caller-supplied running revision for after-release proof.
    running_revision = str(os.environ.get("JASON_SOURCE_REVISION") or "").strip()
    profile = str(os.environ.get("JASON_PROVIDER_READ_ACTIVATION_PROFILE") or "").strip()
    v11_post_release = (
        phase == "after"
        and profile == "itglue-autotask-entra-comprehensive-entity-read-catalog-v11"
    )
    v13_post_release = (
        phase == "after"
        and profile == "itglue-autotask-entra-dynamic-schema-read-catalog-v13"
    )
    expanded_post_release = v11_post_release or v13_post_release
    if expanded_post_release and page_size != 50:
        # The independent PM gate requires proof of the actual first 50-page
        # plus the exact cursor continuation, rather than a synthetic or
        # separately-shaped paging smoke.
        return {
            "status": "failed",
            "error_code": (
                "v13_post_release_requires_page_size_50"
                if v13_post_release else "v11_post_release_requires_page_size_50"
            ),
            "provider": "autotask", "customer_data_included": False,
        }
    try:
        summary = run_ticket_read_canary(
            lambda capability, arguments: execute_read_capability(
                capability=capability,
                arguments=dict(arguments),
            ),
            release_candidate_sha=release_candidate_sha,
            running_revision=running_revision,
            phase=phase,
            created_after=created_after,
            created_before=created_before,
            page_size=page_size,
            now=datetime.now(timezone.utc),
        )
    except TicketReadCanaryError as exc:
        return {
            "status": "failed",
            "error_code": str(exc),
            "provider": "autotask",
            "customer_data_included": False,
        }

    if expanded_post_release:
        # The new generic read path is also mandatory. It must succeed for
        # the same already-authenticated requester; no service-level fallback
        # is permitted. This query emits its independent metadata-only receipt
        # through the normal execute_read_capability read path.
        try:
            project_result = execute_read_capability(
                capability="service.entity.search",
                arguments={"entity": "Projects", "page_size": 1},
            )
        except Exception:
            return {
                "status": "failed",
                "error_code": "governed_generic_project_read_exception",
                "provider": "autotask", "customer_data_included": False,
            }
        if (
            not isinstance(project_result, dict)
            or project_result.get("status") != "succeeded"
            or project_result.get("provider") != "autotask"
            or project_result.get("error_code") is not None
        ):
            return {
                "status": "failed",
                "error_code": "governed_generic_project_read_not_successful",
                "provider": "autotask", "customer_data_included": False,
            }
        project_evidence = project_result.get("evidence")
        project_data = (
            project_evidence.get("data")
            if isinstance(project_evidence, dict) else None
        )
        items = project_data.get("items") if isinstance(project_data, dict) else None
        if (
            not isinstance(items, list)
            or len(items) > 1
            or any(
                not isinstance(item, dict)
                or type(item.get("id")) is not int
                or item["id"] <= 0
                for item in items
            )
        ):
            return {
                "status": "failed",
                "error_code": "governed_generic_project_read_malformed",
                "provider": "autotask", "customer_data_included": False,
            }
        summary = {**summary, "generic_project_read_verified": True}

    if v13_post_release:
        # The v13 activation cannot be declared successful based solely on
        # v11 tickets/Projects. Use the SAME authenticated human and one
        # arbitrary ordinary entity outside the former fixed whitelist.
        # Any source, field permission or connector denial fails the release.
        try:
            dynamic_result = execute_read_capability(
                capability="service.entity.search",
                arguments={
                    "entity": "ActionTypes", "page_size": 1,
                    "select": ["id", "name"],
                },
            )
        except Exception:
            return {
                "status": "failed",
                "error_code": "governed_dynamic_schema_read_exception",
                "provider": "autotask", "customer_data_included": False,
            }
        if (
            not isinstance(dynamic_result, dict)
            or dynamic_result.get("status") != "succeeded"
            or dynamic_result.get("provider") != "autotask"
            or dynamic_result.get("error_code") is not None
        ):
            return {
                "status": "failed",
                "error_code": "governed_dynamic_schema_read_not_successful",
                "provider": "autotask", "customer_data_included": False,
            }
        evidence = dynamic_result.get("evidence")
        data = evidence.get("data") if isinstance(evidence, dict) else None
        items = data.get("items") if isinstance(data, dict) else None
        if (
            not isinstance(items, list)
            or len(items) > 1
            or any(
                not isinstance(item, dict)
                or type(item.get("id")) is not int
                # Autotask ActionTypes ID=0 is a genuine provider row.
                # This exception does NOT apply to ticket or project IDs.
                or item["id"] < 0
                or set(item) != {"id", "name"}
                or not isinstance(item.get("name"), str)
                or not item["name"].strip()
                for item in items
            )
        ):
            return {
                "status": "failed",
                "error_code": "governed_dynamic_schema_read_malformed",
                "provider": "autotask", "customer_data_included": False,
            }
        summary = {**summary, "dynamic_schema_read_verified": True}

    return {
        "status": "succeeded",
        "acceptance_status": "PASS",
        "summary": summary,
        "customer_data_included": False,
        "production_release_approval": False,
        "needs_independent_receipt_binding": True,
    }


@mcp.tool()
def view_documentation_attachment(
    document_id: int,
    attachment_id: int,
    max_bytes: int = 10 * 1024 * 1024,
) -> list[TextContent | ImageContent | EmbeddedResource]:
    """View one exact uploaded IT Glue document attachment through governance.

    The parent IT Glue document must pass Jason's normal requester authorization.
    Images are returned as MCP image content. PDFs and other bounded files are
    returned as embedded binary resources so the MCP client can hand the actual
    file to the model. Files are never executed.
    """
    capability_name = "documentation.attachment.content.read"
    if not _dynamic_read_capability_allowed(capability_name):
        return [TextContent(type="text", text="Attachment content read capability is not active.")]

    if isinstance(document_id, bool) or isinstance(attachment_id, bool):
        return [TextContent(type="text", text="document_id and attachment_id must be positive integers.")]
    try:
        document_id = int(document_id)
        attachment_id = int(attachment_id)
        max_bytes = int(max_bytes)
    except (TypeError, ValueError):
        return [TextContent(type="text", text="document_id, attachment_id, and max_bytes must be integers.")]
    if document_id < 1 or attachment_id < 1 or not 1 <= max_bytes <= 15 * 1024 * 1024:
        return [TextContent(type="text", text="Invalid attachment selector or max_bytes exceeds the 15 MiB bound.")]

    app = _runtime()
    principal, organization, assurance, client_id = _authenticated_identity()
    execution_id = f"exec_mcp_attachment_{uuid4().hex}"
    correlation_id = f"corr_mcp_attachment_{uuid4().hex}"
    decision = app.identity_authority.evaluate(
        AuthorityRequest(
            request_id=execution_id,
            correlation_id=correlation_id,
            principal_id=principal,
            organization_id=organization,
            client_id=client_id,
            capability=capability_name,
            requested_mode=PermissionMode.OBSERVE,
            authentication_assurance=assurance,
        )
    )
    if decision.outcome is not AuthorityOutcome.ALLOWED or decision.execution_context is None:
        return [TextContent(type="text", text="Jason authority denied attachment content access.")]

    request = OrchestrationRequest(
        execution_id=execution_id,
        correlation_id=correlation_id,
        principal_id=principal,
        organization_id=organization,
        client_id=client_id,
        capability_name=capability_name,
        capability_version=None,
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,
        approval_present=decision.execution_context.approval_required,
        risk="low",
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
            retention_allowed=False,
        ),
        budget=ExecutionBudget(
            maximum_estimated_cost=Decimal("1.00"),
            maximum_attempts=1,
        ),
        arguments={
            "document_id": document_id,
            "resource_id": attachment_id,
            "max_bytes": max_bytes,
        },
        requester_kind="human",
        permission_mode="observe",
        policy_ids=("mcp-read-pilot-v1", "it-glue-attachment-view-v1"),
        authority_context_id=decision.execution_context.context_id,
    )
    result = app.governed_orchestrator.execute(request)
    if result.status.value != "succeeded":
        return [
            TextContent(
                type="text",
                text=(
                    "Attachment retrieval failed through Jason governance: "
                    + (result.error_code or ",".join(result.reason_codes) or result.status.value)
                ),
            )
        ]

    output = result.output
    data = output.get("data") if isinstance(output, Mapping) else None
    if not isinstance(data, Mapping):
        return [TextContent(type="text", text="Attachment retrieval returned no binary content.")]

    attachment = data.get("attachment")
    attrs = attachment.get("attributes") if isinstance(attachment, Mapping) else None
    if not isinstance(attrs, Mapping):
        attrs = {}
    encoded = str(data.get("content_base64") or "")
    if not encoded:
        return [TextContent(type="text", text="Attachment retrieval returned empty content.")]

    filename = str(
        attrs.get("attachment-file-name")
        or attrs.get("name")
        or f"attachment-{attachment_id}"
    ).strip()
    mime_type = str(
        attrs.get("attachment-content-type")
        or "application/octet-stream"
    ).strip()
    sha256 = str(data.get("sha256") or "").strip()
    size = data.get("content_bytes")
    summary = (
        f"IT Glue attachment: {filename}; MIME: {mime_type}; "
        f"bytes: {size}; SHA-256: {sha256 or 'unavailable'}."
    )
    blocks: list[TextContent | ImageContent | EmbeddedResource] = [
        TextContent(type="text", text=summary)
    ]
    if mime_type.casefold().startswith("image/"):
        blocks.append(ImageContent(type="image", data=encoded, mimeType=mime_type))
    else:
        blocks.append(
            EmbeddedResource(
                type="resource",
                resource=BlobResourceContents(
                    uri=f"itglue://documents/{document_id}/attachments/{attachment_id}",
                    mimeType=mime_type,
                    blob=encoded,
                ),
            )
        )
    return blocks


def _runtime_procurement_flow():
    app = _runtime()
    outer = getattr(app, "ingress", None)
    governed = getattr(outer, "ingress", None)
    flow = getattr(governed, "procurement_flow", None)
    if flow is None:
        raise PermissionError("MCP_PROCUREMENT_FLOW_UNAVAILABLE")
    return flow



def _runtime_procurement_approval_flow():
    governed = getattr(getattr(_runtime(), "ingress", None), "ingress", None)
    handler = getattr(getattr(governed, "approval_flow", None), "procurement", None)
    if handler is None:
        raise PermissionError("MCP_PROCUREMENT_APPROVAL_UNAVAILABLE")
    return handler


def _audit_workflow_decision(token, claims, principal, organization, assurance, request,
                             decision, reviewed_scope_sha256):
    now = datetime.now(timezone.utc)
    approval_id = request.approval_id
    if not isinstance(getattr(token, "token", None), str) or not token.token:
        raise PermissionError("MCP_WORKFLOW_APPROVAL_BEARER_EVIDENCE_MISSING")
    response_id = "mcp-approval-" + uuid4().hex
    evidence = {"assurance": assurance, "principal": principal,
                "tenant": claims["tid"], "object": claims["oid"],
                "bearer_sha256": hashlib.sha256(token.token.encode()).hexdigest(),
                "approval_id": approval_id, "decision": decision,
                "reviewed_scope_sha256": reviewed_scope_sha256,
                "response_id": response_id, "at": now.isoformat()}
    evidence_hash = hashlib.sha256(json.dumps(evidence, sort_keys=True,
                                separators=(",", ":")).encode()).hexdigest()
    audit = _runtime().identity_authority.audit
    if audit is None:
        raise PermissionError("MCP_WORKFLOW_APPROVAL_AUDIT_UNAVAILABLE")
    audit.append_authority_audit(event_type="workflow.approval.authenticated",
        correlation_id=response_id, principal_id=principal, organization_id=organization,
        capability=request.capability, outcome="verified_identity_decision_attempt",
        reason_codes=(evidence_hash, json.dumps(evidence, sort_keys=True,
                                               separators=(",", ":"))))
    return now, response_id, evidence_hash


def _owner_uat_workflow_decision(approval_id, decision, reviewed_scope_sha256, token, claims,
                                 principal, organization, assurance):
    from jason_runtime.universal_interaction.owner_uat import APPROVAL_PREFIX, expected_owner_uat_decision

    governed = getattr(getattr(_runtime(), "ingress", None), "ingress", None)
    dispatcher = getattr(governed, "approval_flow", None)
    flow = (getattr(dispatcher, "workflow_routes", None) or {}).get(APPROVAL_PREFIX)
    if flow is None:
        raise PermissionError("MCP_OWNER_UAT_UNAVAILABLE")
    actor = {"principal_id": principal, "tenant_id": claims["tid"], "object_id": claims["oid"]}
    request, digest = flow.chatgpt_review(approval_id=approval_id, **actor)
    expected = expected_owner_uat_decision(request)
    if decision == "review":
        return {"status": "pending", "approval_id": approval_id, "test_only": True,
                "executed": False, "reviewed_scope_sha256": digest,
                "expires_at": request.expires_at.isoformat(), "expected_decision": expected,
                "review": {"title": request.presentation.title, "summary": request.presentation.summary,
                           "facts": dict(request.presentation.facts)}}
    if reviewed_scope_sha256 != digest or decision != expected:
        raise PermissionError("MCP_OWNER_UAT_EXACT_SCOPE_REQUIRED")
    _, response_id, evidence_hash = _audit_workflow_decision(
        token, claims, principal, organization, assurance, request, decision, reviewed_scope_sha256)
    return flow.handle_authenticated(
        approval_id=approval_id, decision=decision, reviewed_scope_sha256=reviewed_scope_sha256,
        channel_response_id=response_id, authentication_evidence_hash=evidence_hash, **actor)


@mcp.tool()
def workflow_approval(approval_id: str, decision: str = "review",
                      reviewed_scope_sha256: str = "") -> dict[str, Any]:
    """Review or decide an existing configured purchase or Owner acceptance test in Jason.

    Review first and show the actual purchase facts to the human. Decisions
    require independently validated Entra Owner identity and the exact reviewed
    scope, with the existing audit, expiry and replay checks in every mode.
    Identity never comes from input text.
    An Owner acceptance test records a decision without any execution. No
    release or role grant is authorized by this tool.
    """
    try:
        principal, organization, assurance, client_id = _authenticated_identity()
        token = get_access_token()
        claims = (token.claims or {}) if token is not None else {}
        if (assurance != "entra-oauth-bearer" or organization != "aot"
                or client_id is not None or token is None
                or claims.get("tid") != JASON_ENTRA_TENANT_ID
                or not isinstance(claims.get("oid"), str)
                or not re.fullmatch(r"(?:procapproval-[A-Za-z0-9-]{1,100}|owneruatapproval-[0-9a-f]{32})",
                                    approval_id)
                or decision not in {"review", "approve", "deny"}):
            raise PermissionError("MCP_WORKFLOW_APPROVAL_IDENTITY_OR_SCOPE_INVALID")
        if approval_id.startswith("owneruatapproval-"):
            return _owner_uat_workflow_decision(approval_id, decision, reviewed_scope_sha256, token, claims,
                                                principal, organization, assurance)
        handler = _runtime_procurement_approval_flow()
        request = handler.approval_service.repository.get(approval_id)
        if (request is None or request.organization_id != organization
                or request.client_id is not None
                or request.capability != "procurement.submission.execute"
                or request.requested_mode != "purchase"
                or principal not in (request.requested_by, *request.authorized_approver_ids)):
            raise PermissionError("MCP_WORKFLOW_APPROVAL_NOT_AUTHORIZED")
        configuration = handler.processor.workflow_configuration
        current = configuration.load() if configuration else None
        submission = handler.submissions.get(request.metadata["submission_id"])
        if (not submission or current is None or not current.enabled
                or not submission.get("workflow_configuration_digest")
                or current.approval_scope_digest != submission["workflow_configuration_digest"]
                or submission.get("approval_id") != approval_id
                or submission.get("digest") != request.metadata.get("submission_digest")):
            raise PermissionError("MCP_WORKFLOW_APPROVAL_STALE_OR_DISABLED")
        now = datetime.now(timezone.utc)
        if decision == "review":
            from connectors.microsoft_graph.teams_approval_channel import render_approval_card
            presentation = render_approval_card(request)
            # Shared configured labels and immutable facts, without callback buttons.
            if request.status.value in {'approved', 'denied'} and request.status.value in current.raw['events']:
                from jason_runtime.universal_interaction.teams import render_configured_event
                card = render_configured_event(current, presentation, event=request.status.value)
            else:
                card = current.render_approval(presentation, actionable=False)
            return {"status": request.status.value, "approval_id": approval_id,
                    "reviewed_scope_sha256": submission["digest"],
                    "expires_at": request.expires_at.isoformat(),
                    "can_decide": (principal in request.authorized_approver_ids
                        and principal != request.requested_by
                        and request.status.value == "pending" and now < request.expires_at),
                    "review": card}
        now, response_id, evidence_hash = _audit_workflow_decision(
            token, claims, principal, organization, assurance, request, decision, reviewed_scope_sha256)
        result = dict(handler.handle_authenticated(approval_id=approval_id, decision=decision,
            reviewed_scope_sha256=reviewed_scope_sha256, principal_id=principal,
            organization_id=organization, assurance=assurance,
            microsoft_tenant_id=claims["tid"], microsoft_object_id=claims["oid"],
            authentication_evidence_hash=evidence_hash, channel_response_id=response_id,
            decided_at=now))
        recorded = result.get('approval_decision')
        if recorded and recorded.get('card'):
            try:
                handler.processor.approval_sender.update_decision(request,
                    status=recorded['status'], card=recorded['card'])
                result['original_card_state'] = 'provider_updated'
            except (AttributeError, PermissionError, RuntimeError, OSError, ValueError):
                result['original_card_state'] = 'reconciliation_required'
        return result
    except PermissionError as exc:
        return {"status": "denied", "error_code": "workflow_approval_not_authorized",
                "reason": str(exc)[:240]}
    except Exception:
        # A decision may already be durable when provider execution fails.
        # Report uncertainty; never retry the decision or report it rejected.
        return {"status": "blocked", "error_code": "workflow_approval_reconciliation_required"}

def _authenticated_microsoft_transport_identity() -> tuple[str, str]:
    # _authenticated_identity performs tenant validation, JIT binding, and
    # active Jason identity checks. The Microsoft ids below are then used only
    # as transport evidence for the already-governed procurement flow.
    _authenticated_identity()
    access_token = get_access_token()
    if access_token is None:
        raise PermissionError("MCP_AUTHENTICATION_REQUIRED")
    claims = access_token.claims or {}
    tenant_id = str(claims.get("tid") or "").strip()
    object_id = str(claims.get("oid") or "").strip()
    if tenant_id != JASON_ENTRA_TENANT_ID or not object_id:
        raise PermissionError("MCP_AUTHENTICATED_IDENTITY_INVALID")
    return tenant_id, object_id


def _send_procurement_review_to_teams(
    *,
    tenant_id: str,
    object_id: str,
    result: Mapping[str, Any],
) -> tuple[str, ...]:
    reply = result.get("reply")
    if not isinstance(reply, Mapping):
        raise RuntimeError("procurement review reply missing")
    text = str(reply.get("text") or "Jason procurement review").strip()
    cards = reply.get("cards")
    if not isinstance(cards, list) or not cards:
        card = reply.get("card")
        cards = [card] if isinstance(card, Mapping) else []
    if not cards:
        raise RuntimeError("procurement review card missing")
    settings = RuntimeSettings.from_env()
    token = Path(settings.teams_proactive_token_file).read_text(encoding="utf-8").strip()
    if not token:
        raise PermissionError("Teams proactive token unavailable")
    message_ids: list[str] = []
    for raw_card in cards:
        if not isinstance(raw_card, Mapping) or raw_card.get("type") != "AdaptiveCard":
            raise RuntimeError("invalid procurement review card")
        payload = {
            "aadObjectId": object_id,
            "tenantId": tenant_id,
            "text": text,
            "card": dict(raw_card),
        }
        request = Request(
            str(settings.teams_gateway_internal_url).rstrip("/") + "/internal/proactive/send",
            data=json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        with urlopen(request, timeout=20) as response:
            sent = json.loads(response.read().decode("utf-8"))
        if sent.get("status") != "succeeded" or not sent.get("message_id"):
            raise RuntimeError("Teams procurement review delivery failed")
        message_ids.append(str(sent["message_id"]))
    return tuple(message_ids)


def _constant_contact_import_workflow():
    # Disabled unless the reviewed, separately opt-in pilot is activated.
    flow = getattr(_runtime(), "constant_contact_import_workflow", None)
    if flow is None:
        raise PermissionError("CONSTANT_CONTACT_IMPORT_PILOT_INACTIVE")
    return flow


def _constant_contact_mcp_identity():
    from types import SimpleNamespace
    tenant_id, object_id = _authenticated_microsoft_transport_identity()
    # Assurance is independently derived from validated MCP Entra bearer
    # evidence; no caller-supplied identity or approval is accepted.
    return SimpleNamespace(
        authentication_assurance="entra-oauth-bearer",
        microsoft_tenant_id=tenant_id,
        microsoft_object_id=object_id,
    )


@mcp.tool()
def constant_contact_excel_preview(
    workbook_base64: str,
    source_sha256: str,
    source_reference: str,
    filename: str,
    list_ids: list[str],
) -> dict[str, Any]:
    """Preview a SHA-verified XLSX attachment in the disabled-by-default pilot.

    Supply exact original XLSX bytes as base64, not reconstructed contact rows.
    This is a provider-read preview, NOT an upload or write authorization.
    """
    identity = _constant_contact_mcp_identity()
    try:
        flow = _constant_contact_import_workflow()
        return flow.preview_attachment(
            identity=identity,
            workbook_base64=workbook_base64,
            source_sha256=source_sha256,
            source_reference=source_reference,
            filename=filename,
            list_ids=tuple(list_ids),
        )
    except PermissionError:
        return {"status": "denied", "error_code": "constant_contact_not_authorized"}
    except Exception:
        return {"status": "rejected", "error_code": "constant_contact_preview_unavailable"}


@mcp.tool()
def constant_contact_excel_request_approval(work_id: str) -> dict[str, Any]:
    """Request existing canonical signed exact-plan approval; never import directly."""
    identity = _constant_contact_mcp_identity()
    try:
        return _constant_contact_import_workflow().submit_approval(
            identity=identity, work_id=work_id,
        )
    except PermissionError:
        return {"status": "denied", "error_code": "constant_contact_not_authorized"}
    except Exception:
        return {"status": "rejected", "error_code": "constant_contact_approval_unavailable"}


@mcp.tool()
def constant_contact_excel_readback(work_id: str) -> dict[str, Any]:
    """Read exact provider import activity and list membership; never POST."""
    identity = _constant_contact_mcp_identity()
    try:
        return _constant_contact_import_workflow().readback(
            identity=identity, work_id=work_id,
        )
    except PermissionError:
        return {"status": "denied", "error_code": "constant_contact_not_authorized"}
    except Exception:
        return {"status": "rejected", "error_code": "constant_contact_readback_unavailable"}


@mcp.tool()
def check_document_in_sharepoint(source_content_base64: str = "", mailbox: str = "",
                                 message_id: str = "", attachment_id: str = "") -> dict[str, Any]:
    """Check the exact original file bytes in SharePoint before processing any document.

    Supply the original attachment as base64; a filename or model-generated
    digest is insufficient. An incomplete search must never be treated as new.
    In separately configured Owner-only read-only validation, an exact governed
    mail attachment reference may be supplied instead of bytes. No mail or
    SharePoint contents, invoice details, or fingerprints are returned.
    """
    import base64
    import binascii
    try:
        app = _runtime()
        validation = getattr(app, "document_validation_checker", None)
        # Validate the pre-existing Owner before generic identity resolution;
        # a denied caller must not trigger generic JIT enrollment.
        owner = _licensed_jason_owner() if validation is not None else None
        principal, organization, _, client = _authenticated_identity()
        if organization != "aot" or client is not None:
            raise PermissionError("AOT document requester required")
        reference = {"mailbox": mailbox, "message_id": message_id, "attachment_id": attachment_id}
        by_reference = any(reference.values())
        if validation is not None:
            if owner != (principal, organization):
                raise PermissionError("verified AOT Owner required")
            if by_reference:
                if source_content_base64 or not all(isinstance(v, str) and v.strip() for v in reference.values()):
                    raise ValueError("supply exactly one document source")
                identified, checked = validation.check_mail_attachment(**reference)
                if not identified:
                    return {"status": "blocked", "invoice_identified": False,
                            "error_code": "attachment_identity_unconfirmed"}
            else:
                identified = None
                if not isinstance(source_content_base64, str) or len(source_content_base64) > 12 * 1024 * 1024:
                    raise ValueError("original document is required")
                source = base64.b64decode(source_content_base64, validate=True)
                if not 1 <= len(source) <= 8 * 1024 * 1024:
                    raise ValueError("original document is required")
                checked = validation.check_bytes(source)
            result = {"status": "blocked", "error_code": "duplicate_check_incomplete"}
            if checked.status == "duplicate":
                result = {"status": "completed", "document_status": "duplicate"}
            elif checked.status == "not_found":
                result = {"status": "completed", "document_status": "not_found_in_approved_scope",
                          "reply": {"text": "Not found within the approved SharePoint sites searched. "
                                            "Sites outside this scope were not checked."}}
            if identified is not None:
                result["invoice_identified"] = identified
            return result
        if by_reference:
            raise PermissionError("mail attachment validation not configured")
        if not isinstance(source_content_base64, str) or len(source_content_base64) > 12 * 1024 * 1024:
            raise ValueError("original document is required")
        source = base64.b64decode(source_content_base64, validate=True)
        if not 1 <= len(source) <= 8 * 1024 * 1024:
            raise ValueError("original document is required")
        governed = getattr(getattr(app, "ingress", None), "ingress", None)
        gate = getattr(governed, "document_duplicate_gate", None)
        if getattr(governed, "document_duplicate_check_required", False) is not True or gate is None:
            raise PermissionError("governed document duplicate check unavailable")
        checked = gate.duplicates.check_bytes(source)
        if checked.status == "duplicate":
            return {"status": "completed", "document_status": "duplicate",
                    "reply": {"text": "This document is already in SharePoint. No further processing is needed."}}
        if checked.status == "not_found":
            return {"status": "completed", "document_status": "not_found",
                    "reply": {"text": "I did not find this document in SharePoint."}}
    except (PermissionError, ValueError, TypeError, binascii.Error, OSError, RuntimeError, AttributeError):
        pass
    return {"status": "blocked", "error_code": "duplicate_check_incomplete",
            "reply": {"text": "I could not complete the SharePoint duplicate check. "
                              "The document has not been processed."}}


@mcp.tool()
def process_procurement_invoice(
    vendor_name: str,
    invoice_number: str,
    source_reference: str,
    lines: list[dict[str, Any]],
    invoice_total: str = "",
    vendor_order_reference: str = "",
    ship_to: str = "",
    freight: str = "0",
    tax: str = "0",
    fees: str = "0",
    source_capture_sha256: str = "",
    source_content_base64: str = "",
) -> dict[str, Any]:
    """Process a vendor invoice through AOT's fixed Jason procurement workflow.

    This is the only ChatGPT-Jason invoice intake path. Do not ask the requester
    which workflow, approval channel, or next step they want. Jason creates the
    canonical governed procurement draft and automatically sends the standard
    procurement review card to the authenticated requester's Microsoft Teams.
    Spending-limit and owner-approval policy are enforced later by that fixed
    workflow. Each line must contain a verified unit_cost and enough product
    identity to review. When duplicate checking is enabled, provide the exact
    original attachment bytes in source_content_base64 before processing.
    """
    tenant_id, object_id = _authenticated_microsoft_transport_identity()
    reference = str(source_reference or "").strip()
    vendor = str(vendor_name or "").strip()
    invoice = str(invoice_number or "").strip()
    flow = _runtime_procurement_flow()
    actual_digest = str(source_capture_sha256 or "").strip()
    if getattr(flow, "document_duplicate_check_required", False) is True:
        import base64
        import binascii
        try:
            _, organization, _, client = _authenticated_identity()
            if organization != "aot" or client is not None:
                raise PermissionError("AOT document requester required")
            if not isinstance(source_content_base64, str) or len(source_content_base64) > 12 * 1024 * 1024:
                raise ValueError("original document is required")
            source = base64.b64decode(source_content_base64, validate=True)
            if not 1 <= len(source) <= 8 * 1024 * 1024:
                raise ValueError("original document is required")
            actual_digest = hashlib.sha256(source).hexdigest()
            if source_capture_sha256 and source_capture_sha256.casefold() != actual_digest:
                raise ValueError("source fingerprint changed")
            checker = getattr(flow, "document_duplicate_checker", None)
            if checker is None:
                raise PermissionError("governed duplicate check unavailable")
            checked = checker.check_bytes(source)
        except (PermissionError, ValueError, TypeError, binascii.Error, OSError, RuntimeError):
            return {"status": "blocked", "error_code": "duplicate_check_incomplete",
                    "reply": {"text": "I could not complete the SharePoint duplicate check. "
                                      "The document has not been processed."}}
        if getattr(checked, "status", None) == "duplicate":
            return {"status": "completed", "document_status": "duplicate",
                    "reply": {"text": "This document is already in SharePoint. "
                                      "No further processing is needed."}}
        if getattr(checked, "status", None) != "not_found":
            return {"status": "blocked", "error_code": "duplicate_check_incomplete",
                    "reply": {"text": "I could not complete the SharePoint duplicate check. "
                                      "The document has not been processed."}}
    if not reference or not vendor or not invoice:
        return {"status": "rejected", "error_code": "procurement_invoice_identity_required"}
    if not isinstance(lines, list) or not lines or not all(isinstance(x, Mapping) for x in lines):
        return {"status": "rejected", "error_code": "procurement_invoice_lines_required"}
    normalized: dict[str, Any] = {
        "source_kind": "vendor_invoice",
        "source_reference": reference,
        "source_capture_sha256": actual_digest,
        "source_captured_at": datetime.now(timezone.utc).isoformat(),
        "source_acquisition": "document_extraction",
        "source_confidence": "document_verified",
        "source_evidence_mode": "chatgpt_attachment_normalized",
        "vendor": {"name": vendor},
        "lines": [dict(x) for x in lines],
        "invoice_number": invoice,
    }
    optional = {
        "invoice_total": invoice_total,
        "vendor_order_reference": vendor_order_reference,
        "ship_to": ship_to,
        "freight": freight,
        "tax": tax,
        "fees": fees,
    }
    for key, value in optional.items():
        if str(value or "").strip():
            normalized[key] = str(value).strip()
    try:
        result = flow.handle_vendor_document(
            normalized=normalized,
            microsoft_tenant_id=tenant_id,
            microsoft_object_id=object_id,
            conversation_id=f"mcp-chatgpt:{object_id}",
            message_id=f"mcp-invoice-{uuid4().hex}",
            occurred_at=datetime.now(timezone.utc),
        )
    except PermissionError as exc:
        return {"status": "denied", "error_code": str(exc)[:200]}
    except Exception as exc:
        return {
            "status": "failed",
            "error_code": "procurement_invoice_draft_failed",
            "error_type": type(exc).__name__,
            "detail": str(exc)[:500],
        }
    try:
        message_ids = _send_procurement_review_to_teams(
            tenant_id=tenant_id,
            object_id=object_id,
            result=result,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "error_code": "procurement_review_delivery_failed",
            "error_type": type(exc).__name__,
            "detail": str(exc)[:500],
            "submission_id": result.get("submission_id"),
        }
    return {
        "status": "completed",
        "submission_id": result.get("submission_id"),
        "review_delivery": "jason_teams",
        "review_message_ids": list(message_ids),
        "reply": {
            "text": (
                "Invoice received. Jason sent the standard procurement review "
                "card to Microsoft Teams. Follow the card; the workflow and "
                "approval path are fixed by AOT policy."
            )
        },
    }


def submit_procurement_draft(
    submission_id: str,
    selections: dict[str, Any],
) -> dict[str, Any]:
    """Internal test/helper for canonical procurement submission.

    This function is intentionally not exposed as an MCP tool. ChatGPT users do
    not choose or submit procurement workflow paths in free-form chat; Teams
    Adaptive Cards own the approved interaction.
    """
    tenant_id, object_id = _authenticated_microsoft_transport_identity()
    sid = str(submission_id or "").strip()
    if not sid:
        return {"status": "rejected", "error_code": "submission_id_required"}
    flow = _runtime_procurement_flow()
    try:
        result = flow.handle_submit(
            submission_id=sid,
            selections={str(k): str(v) for k, v in dict(selections or {}).items()},
            microsoft_tenant_id=tenant_id,
            microsoft_object_id=object_id,
            conversation_id=f"mcp-chatgpt:{object_id}",
            channel_response_id=f"mcp-submit-{uuid4().hex}",
            submitted_at=datetime.now(timezone.utc),
        )
    except PermissionError as exc:
        return {"status": "denied", "error_code": str(exc)[:200]}
    except Exception as exc:
        return {
            "status": "failed",
            "error_code": "procurement_submit_failed",
            "error_type": type(exc).__name__,
            "detail": str(exc)[:500],
        }
    return _safe(dict(result))


@mcp.tool()
def execute_governed_capability(
    capability: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute one active governed Jason capability.

    playbook.json.manage requests an exact signed Owner plan through this same
    surface; it never directly dispatches a registry or promotion change.
    Reads continue through Jason's governed read path. Mutating actions must be
    ACTIVE in the live capability registry and explicitly MCP-action-enabled.
    Microsoft Entra authenticates the caller; Jason authority, approval policy,
    Central Orchestrator routing, provider isolation, attempt limits and audit
    remain authoritative. For Datto component execution, Jason derives
    approval server-side. The exact reviewed ad-hoc PowerShell component may
    execute a narrowly classified deterministic read-only command under standing
    policy. With the shared Teams approval mode enforced, a per-run component
    requiring human approval enters the canonical Teams request path; chat
    text and explicit_approval flags never authorize execution. A missing
    approved route or unavailable handler blocks safely. The explicit_approval
    flag is retained for separately governed legacy-mode compatibility and
    the registered client-isolated Datto AV Quick/Full scan per-run route.
    That scan requires the authenticated AOT technician's exact client grant
    and explicit instruction; it never sends a Teams approval request.
    When the user directly requests one or more scans, resolve every endpoint
    and client and supply explicit_approval=true for each exact scan without
    asking the same user again. Never infer approval from an investigation.
    Classification is never accepted from action arguments. For a modifying
    device/client management action, include `jason_remediation_review` with
    Jason's evidence references, expected improvement, verification and review
    of less disruptive alternatives. The server classifies impact itself.
    Missing or negative justification is not overridden by technician approval.
    Shared approval retries retain one exact request. For a deliberately new
    identical operation, Jason may supply an opaque `arguments.jason_request_key`
    (1–128 letters, digits, dots, underscores, colons or hyphens). Reuse that key
    on retry; users need not enter it. It is request provenance, never approval,
    and is removed before provider arguments. A fresh key requires proved
    terminal completion, denial, or expired no-effect evidence for the prior
    operation, followed by the normal new approval and execution gates.
    When capability discovery lists `jason_client_id` as a required client
    selector, supply that exact client in the arguments. Jason consumes it as
    approval/execution context, independently checks the caller's permission
    for that client, and does not send the selector to the provider.
    """

    capability_name = str(capability).strip()

    if not capability_name:
        return {
            "status": "rejected",
            "error_code": "capability_required",
        }

    from jason_runtime.json_playbook_admin import CAPABILITY as JSON_ADMIN_CAPABILITY
    if capability_name == JSON_ADMIN_CAPABILITY:
        return _request_json_playbook_admin(arguments)

    execution_arguments = dict(arguments or {})

    # Group authority is independently verified against the installed Root
    # policy, current Graph membership and the bound human Entra identity.
    if capability_name == SERVICE_ENTITY_MUTATE:
        try:
            verified_owner, verified_org, _ = _verified_autotask_owner_principal()
            principal, organization, assurance, client_id = _authenticated_write_identity()
            if (principal != verified_owner or organization != verified_org
                    or assurance != "entra-oauth-bearer" or client_id is not None):
                raise PermissionError("AUTOTASK_GENERIC_OWNER_IDENTITY_REQUIRED")
        except (PermissionError, ValueError, RuntimeError, LookupError, OSError, AttributeError):
            return {
                "status": "denied",
                "capability": capability_name,
                "error_code": "AUTOTASK_GENERIC_OWNER_IDENTITY_REQUIRED",
                "executed": False,
            }

    procurement_raw_mutations = {
        "service.vendor.create",
        "service.product.create",
        "service.product.update",
        "service.product.vendor.create",
        "service.product.vendor.update",
        "service.purchase.order.create",
        "service.purchase.order.update",
        "service.purchase.order.item.create",
        "service.purchase.order.item.update",
        "service.purchase.order.receive",
        "service.quote.create",
        "service.quote.item.create",
        "service.quote.location.create",
        "service.opportunity.create",
        "service.ticket.charge.create",
        "service.ticket.charge.update",
    }
    if capability_name in procurement_raw_mutations:
        principal, _, _, _ = _authenticated_write_identity()
        owner_authorized = principal in approval_owner_identities()
        if not owner_authorized and capability_name == "service.product.update":
            # Use the existing exact Entra Owner verifier only for Product
            # updates. Do not enlarge the legacy Owner allowlist or bypass
            # the independent capability grant and per-action approval.
            try:
                verified_owner, _ = _licensed_jason_owner()
                owner_authorized = verified_owner == principal
            except (PermissionError, ValueError, RuntimeError):
                owner_authorized = False
        if not owner_authorized:
            return {
                "status": "rejected",
                "capability": capability_name,
                "error_code": "procurement_canonical_workflow_required",
                "instruction": (
                    "AOT staff invoice/procurement requests must use "
                    "process_procurement_invoice and the fixed Jason Teams workflow. "
                    "Only an AOT owner may authorize an exception."
                ),
            }

    # The live MCP contract intentionally exposes only capability + arguments.
    # Carry current conversational approval inside the governed argument
    # envelope so approval does not depend on an out-of-band tool parameter.
    #
    # This reserved control value is consumed by the MCP boundary and is never
    # forwarded to providers. Keeping it out of provider arguments prevents
    # otherwise-valid governed actions from failing schema/allowlist checks.
    explicit_approval = (
        execution_arguments.pop("explicit_approval", False) is True
    )

    projected = _discoverable_capability(
        capability_name
    )

    if projected is None:
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": "capability_not_active_or_exposed",
        }

    if projected["read_only"]:
        return execute_read_capability(
            capability=capability_name,
            arguments=execution_arguments,
        )

    if not projected["action_enabled"]:
        return {
            "status": "rejected",
            "capability": capability_name,
            "error_code": "capability_not_mcp_action_enabled",
        }

    return _governed_execute(
        capability_name=capability_name,
        arguments=execution_arguments,
        explicit_approval=explicit_approval,
    )


def _grafana_component_control_identity(request: StarletteRequest) -> tuple[str, str]:
    expected = os.environ.get(
        "JASON_GRAFANA_COMPONENT_CONTROL_TOKEN",
        "",
    ).strip()
    if not expected:
        token_file = os.environ.get(
            "JASON_GRAFANA_COMPONENT_CONTROL_TOKEN_FILE",
            "",
        ).strip()
        if token_file:
            try:
                expected = Path(token_file).read_text(encoding="utf-8").strip()
            except OSError:
                expected = ""
    principal = os.environ.get(
        "JASON_GRAFANA_COMPONENT_CONTROL_PRINCIPAL_ID",
        "",
    ).strip()
    organization = os.environ.get(
        "JASON_GRAFANA_COMPONENT_CONTROL_ORGANIZATION_ID",
        "",
    ).strip()
    if not expected or not principal or not organization:
        raise PermissionError("GRAFANA_COMPONENT_CONTROL_NOT_CONFIGURED")

    auth = str(request.headers.get("authorization") or "").strip()
    if not auth.lower().startswith("bearer "):
        raise PermissionError("GRAFANA_COMPONENT_CONTROL_AUTH_REQUIRED")
    supplied = auth.split(" ", 1)[1].strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise PermissionError("GRAFANA_COMPONENT_CONTROL_AUTH_INVALID")

    owners = approval_owner_identities()
    if principal not in owners:
        raise PermissionError("DATTO_COMPONENT_APPROVAL_OWNER_REQUIRED")
    return principal, organization


def _component_control_catalog(
    *,
    principal: str,
    organization: str,
) -> list[dict[str, Any]]:
    result = _governed_read_for_identity(
        principal=principal,
        organization=organization,
        assurance="grafana-component-control-token",
        client_id=None,
        capability_name="automation.component.search",
        arguments={},
    )
    if result.get("status") != "succeeded":
        raise RuntimeError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")
    evidence = result.get("evidence")
    if not isinstance(evidence, Mapping):
        raise RuntimeError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")
    matches = evidence.get("resource_matches")
    if not isinstance(matches, list):
        raise RuntimeError("DATTO_COMPONENT_CATALOG_LOOKUP_FAILED")

    configured = configured_datto_components()
    configured_by_uid = {item.uid: item for item in configured}
    configured_by_name = {item.name.casefold(): item for item in configured}
    latest = {
        (item.uid, item.name.casefold()): item
        for item in list_component_approval_records()
    }

    rows: list[dict[str, Any]] = []
    for raw in matches:
        if not isinstance(raw, Mapping):
            continue
        uid = str(raw.get("resource_id") or "").strip()
        name = str(raw.get("name") or "").strip()
        if not uid or not name:
            continue
        selected = configured_by_uid.get(uid) or configured_by_name.get(name.casefold())
        approval_mode = selected.approval_mode if selected else "per_run"
        approval_source = selected.approval_source if selected else "unclassified"
        blocked = _component_unsupervised_block_reason(raw)
        fingerprint = component_metadata_fingerprint(raw)
        stale = False
        history = latest.get((uid, name.casefold()))
        if (
            selected is not None
            and selected.approval_source == "durable_registry"
            and selected.metadata_fingerprint
            and selected.metadata_fingerprint != fingerprint
        ):
            stale = True
            approval_mode = "per_run"
            approval_source = "durable_registry_stale"
        rows.append({
            "uid": uid,
            "name": name,
            "description": str(raw.get("description") or ""),
            "category": str(raw.get("category") or ""),
            "metadata_fingerprint": fingerprint,
            "run_autonomously": approval_mode == "standing_safe" and not stale,
            "approval_mode": approval_mode,
            "approval_source": approval_source,
            "eligible": blocked is None,
            "blocked_reason": blocked,
            "approved_by": getattr(history, "approved_by", None),
            "approved_at": getattr(history, "approved_at", None),
            "revoked_by": getattr(history, "revoked_by", None),
            "revoked_at": getattr(history, "revoked_at", None),
            "metadata_stale": stale,
        })
    rows.sort(key=lambda item: item["name"].casefold())
    return rows


async def grafana_component_control_components(request: StarletteRequest):
    try:
        principal, organization = _grafana_component_control_identity(request)
        rows = _component_control_catalog(
            principal=principal,
            organization=organization,
        )
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except Exception:
        logger.exception("Grafana component-control catalog failed")
        return JSONResponse({"error": "component_catalog_unavailable"}, status_code=502)
    return JSONResponse({
        "status": "ok",
        "component_count": len(rows),
        "components": rows,
        "autonomous_names": [
            item["name"] for item in rows if item["run_autonomously"]
        ],
        "eligible_names": [
            item["name"] for item in rows if item["eligible"]
        ],
    })


async def grafana_component_control_bulk(request: StarletteRequest):
    try:
        principal, organization = _grafana_component_control_identity(request)
        body = await request.json()
        if not isinstance(body, Mapping):
            raise ValueError("COMPONENT_CONTROL_PAYLOAD_INVALID")
        approve_names = _component_bulk_names(
            body.get("approve_names") or [],
            allow_empty=True,
        )
        revoke_names = _component_bulk_names(
            body.get("revoke_names") or [],
            allow_empty=True,
        )
        if not approve_names and not revoke_names:
            raise ValueError("DATTO_COMPONENT_BULK_SELECTION_EMPTY")
        overlap = set(x.casefold() for x in approve_names) & set(x.casefold() for x in revoke_names)
        if overlap:
            raise ValueError("COMPONENT_CONTROL_SELECTION_CONFLICT")
        reason = str(body.get("reason") or "Grafana Component Control").strip()[:500]
        rows = _component_control_catalog(
            principal=principal,
            organization=organization,
        )
        by_name = {item["name"].casefold(): item for item in rows}
        approved = []
        revoked = []
        ineligible = []
        failed = []
        for name in approve_names:
            row = by_name.get(name.casefold())
            if row is None:
                failed.append({"name": name, "reason": "COMPONENT_NOT_FOUND"})
                continue
            if not row["eligible"]:
                ineligible.append({"name": name, "reason": row["blocked_reason"]})
                continue
            try:
                live = next(
                    item for item in rows
                    if item["name"].casefold() == name.casefold()
                )
                record = persist_component_approval(
                    uid=live["uid"],
                    name=live["name"],
                    approved_by=principal,
                    metadata_fingerprint=str(
                        live["metadata_fingerprint"]
                    ),
                    reason=reason,
                )
                approved.append({"uid": record.uid, "name": record.name})
            except Exception as exc:
                failed.append({"name": name, "reason": str(exc)})
        for name in revoke_names:
            row = by_name.get(name.casefold())
            if row is None:
                failed.append({"name": name, "reason": "COMPONENT_NOT_FOUND"})
                continue
            try:
                record = persist_component_revocation(
                    uid=row["uid"],
                    name=row["name"],
                    revoked_by=principal,
                    reason=reason,
                )
                revoked.append({"uid": record.uid, "name": record.name})
            except Exception as exc:
                failed.append({"name": name, "reason": str(exc)})
    except PermissionError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception:
        logger.exception("Grafana component-control bulk update failed")
        return JSONResponse({"error": "component_control_failed"}, status_code=500)
    return JSONResponse({
        "status": "ok" if not failed else "partial",
        "approved_count": len(approved),
        "revoked_count": len(revoked),
        "ineligible_count": len(ineligible),
        "failed_count": len(failed),
        "approved": approved,
        "revoked": revoked,
        "ineligible": ineligible,
        "failed": failed,
    })


async def healthz(_request):
    actions = _active_action_capabilities()
    runtime = _runtime()
    native_readback = getattr(runtime, "native_approval_readback", None)
    enrollment_readback = getattr(runtime, "authority_grant_enrollment_readback", None)
    json_admin_readback = getattr(runtime, "json_playbook_admin_enrollment_readback", None)

    return JSONResponse(
        {
            "status": "ok",
            "service": "jason-mcp",
            "mode": (
                "governed-read-plus-actions"
                if actions
                else "read-only"
            ),
            "write_tools_enabled": bool(actions),
            "write_capabilities": actions,
            "mcp_path": "/mcp",
            **({"native_approval": dict(native_readback())}
               if native_readback is not None else {}),
            **({"authority_grant_enrollment": dict(enrollment_readback())}
               if enrollment_readback is not None else {}),
            **({"json_playbook_admin_enrollment": dict(json_admin_readback())}
               if json_admin_readback is not None else {}),
        }
    )


async def oauth_protected_resource_metadata(_request):
    """RFC 9728 resource-server discovery for clients using Jason MCP."""
    return JSONResponse(
        {
            "resource": JASON_RESOURCE_URL,
            "authorization_servers": [JASON_OAUTH_ISSUER_URL],
            "scopes_supported": [JASON_OAUTH_REQUEST_SCOPE],
            "bearer_methods_supported": ["header"],
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


async def oauth_authorization_server_metadata(_request):
    return JSONResponse(
        {
            "issuer": JASON_OAUTH_ISSUER_URL,
            "authorization_endpoint": (
                "https://login.microsoftonline.com/"
                f"{JASON_ENTRA_TENANT_ID}/oauth2/v2.0/authorize"
            ),
            "token_endpoint": (
                "https://login.microsoftonline.com/"
                f"{JASON_ENTRA_TENANT_ID}/oauth2/v2.0/token"
            ),
            "jwks_uri": JASON_ENTRA_JWKS_URL,
            "response_types_supported": [
                "code"
            ],
            "grant_types_supported": [
                "authorization_code",
                "refresh_token",
            ],
            "token_endpoint_auth_methods_supported": [
                "client_secret_post",
                "client_secret_basic",
                "private_key_jwt",
            ],
            "code_challenge_methods_supported": [
                "S256"
            ],
            "scopes_supported": [
                JASON_OAUTH_REQUEST_SCOPE,
                "openid",
                "profile",
                "email",
                "offline_access",
            ],
        },
        headers={
            "Cache-Control": "public, max-age=300"
        },
    )


def _fetch_entra_oidc_metadata() -> dict[str, object]:
    request = Request(
        JASON_ENTRA_OIDC_CONFIGURATION_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "Jason-MCP-OIDC-Compatibility/1.0",
        },
    )

    with urlopen(request, timeout=10) as response:
        payload = json.loads(
            response.read().decode("utf-8")
        )

    if not isinstance(payload, dict):
        raise ValueError("OIDC metadata was not an object")

    if str(payload.get("issuer") or "").rstrip("/") != (
        JASON_ENTRA_ISSUER.rstrip("/")
    ):
        raise ValueError("OIDC issuer mismatch")

    payload["code_challenge_methods_supported"] = ["S256"]

    return payload


async def entra_oidc_configuration(_request):
    try:
        metadata = await asyncio.to_thread(
            _fetch_entra_oidc_metadata
        )
    except Exception:
        return JSONResponse(
            {"error": "oidc_metadata_unavailable"},
            status_code=502,
        )

    return JSONResponse(
        metadata,
        headers={
            "Cache-Control": "public, max-age=300"
        },
    )


# The ordinary host allowlist is unchanged. A separate pilot listener must
# instead prove its exact, time-bounded, Root-owned configuration at startup.
from jason_mcp.partner_activation import isolated_transport_origin
isolated_origin = isolated_transport_origin(JASON_RESOURCE_URL)
# Non-authorizing per-process observation marker. It only exists after the
# isolated pilot has activated, and is never a token or credential.
_isolated_pilot_instance = None
transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=([isolated_origin.removeprefix("https://")] if isolated_origin else [
        "mcp-jason.teamaot.com",
        "mcp-jason.teamaot.com:*",
    ]),
    allowed_origins=(["https://chatgpt.com", isolated_origin] if isolated_origin else [
        "https://chatgpt.com",
        "https://chatgpt.com:*",
        "https://mcp-jason.teamaot.com",
        "https://mcp-jason.teamaot.com:*",
    ]),
)


def _quickbooks_oauth_credentials(environment: str) -> Mapping[str, str]:
    is_production = str(environment).strip().casefold() == "production"
    resolver = OpenBaoSecretResolver(
        base_url=os.environ.get("JASON_OPENBAO_URL", "http://openbao:8200"),
        role_id_path=(
            JASON_QUICKBOOKS_PRODUCTION_OPENBAO_ROLE_ID_PATH
            if is_production
            else JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_ROLE_ID_PATH
        ),
        secret_id_path=(
            JASON_QUICKBOOKS_PRODUCTION_OPENBAO_SECRET_ID_PATH
            if is_production
            else JASON_QUICKBOOKS_DEVELOPMENT_OPENBAO_SECRET_ID_PATH
        ),
    )
    logical_secret = (
        QUICKBOOKS_PRODUCTION_LOGICAL_SECRET
        if is_production
        else QUICKBOOKS_LOGICAL_SECRET
    )
    return resolver.resolve(
        logical_secret,
        ConnectorContext(
            correlation_id=f"quickbooks-{environment}-oauth-callback",
            principal_id="svc-jason-mcp-oauth",
            organization_id="aot",
            client_id=None,
            capability="quickbooks.oauth.complete",
            mode="execute",
        ),
    )


async def _complete_quickbooks_oauth_callback(
    request: StarletteRequest,
    *,
    environment: str,
):
    """Complete one environment-bound Intuit OAuth callback without exposing tokens."""

    error = str(request.query_params.get("error") or "").strip()
    if error:
        return JSONResponse(
            {
                "status": "error",
                "message": "QuickBooks authorization was not completed.",
            },
            status_code=400,
        )
    code = str(request.query_params.get("code") or "").strip()
    state = str(request.query_params.get("state") or "").strip()
    realm_id = str(request.query_params.get("realmId") or "").strip()
    if not code or not state or not realm_id:
        return JSONResponse(
            {
                "status": "error",
                "message": "QuickBooks OAuth callback is missing required parameters.",
            },
            status_code=400,
        )
    store_path = (
        JASON_QUICKBOOKS_PRODUCTION_OAUTH_DB
        if environment == "production"
        else JASON_QUICKBOOKS_DEVELOPMENT_OAUTH_DB
    )
    try:
        status = await asyncio.to_thread(
            complete_quickbooks_oauth,
            QuickBooksOAuthStore(
                store_path,
                require_encryption=(environment == "production"),
            ),
            credentials=_quickbooks_oauth_credentials(environment),
            code=code,
            state=state,
            realm_id=realm_id,
        )
    except Exception as exc:
        if isinstance(exc, QuickBooksOAuthError):
            logger.warning(
                "QuickBooks %s OAuth callback failed without token disclosure",
                environment,
            )
        else:
            logger.exception(
                "QuickBooks %s OAuth callback failed without token disclosure",
                environment,
            )
        return JSONResponse(
            {
                "status": "error",
                "message": (
                    "QuickBooks authorization could not be completed. "
                    "Restart the governed connection flow."
                ),
            },
            status_code=400,
        )
    if status.environment != environment:
        logger.error(
            "QuickBooks OAuth environment mismatch; refusing connection status"
        )
        return JSONResponse(
            {
                "status": "error",
                "message": "QuickBooks OAuth environment mismatch.",
            },
            status_code=400,
        )
    return JSONResponse(
        {
            "status": "connected",
            "provider": "quickbooks",
            "connected": status.connected,
            "environment": status.environment,
            "realm_bound": bool(status.realm_id),
        }
    )


def _constant_contact_credentials() -> Mapping[str, str]:
    resolver = OpenBaoSecretResolver(
        base_url=os.environ.get("JASON_OPENBAO_URL", "http://openbao:8200"),
        role_id_path=JASON_CONSTANT_CONTACT_OPENBAO_ROLE_ID_PATH,
        secret_id_path=JASON_CONSTANT_CONTACT_OPENBAO_SECRET_ID_PATH,
    )
    return resolver.resolve(
        "constant_contact.oauth_client",
        ConnectorContext(
            correlation_id="constant-contact-oauth-callback",
            principal_id="svc-jason-mcp-oauth",
            organization_id="aot",
            client_id=None,
            capability="constant_contact.oauth.complete",
            mode="execute",
        ),
    )


def _complete_constant_contact_callback(query_string: str) -> dict[str, object]:
    import base64
    credentials = _constant_contact_credentials()
    try:
        key = base64.b64decode(credentials["token_key_b64"], validate=True)
    except (KeyError, ValueError):
        raise ValueError("Constant Contact OAuth token encryption key unavailable") from None
    return complete_constant_contact_oauth(
        query_string=query_string,
        store=EncryptedOAuthStore(JASON_CONSTANT_CONTACT_OAUTH_DB, key),
        credentials=credentials,
    )


async def constant_contact_oauth_callback(request: StarletteRequest):
    try:
        result = await asyncio.to_thread(
            _complete_constant_contact_callback, request.url.query,
        )
    except Exception:
        logger.warning("Constant Contact OAuth authorization rejected without credential disclosure")
        return JSONResponse(
            {"status": "error", "message": "Constant Contact authorization could not be completed."},
            status_code=400,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


async def quickbooks_oauth_callback(request: StarletteRequest):
    return await _complete_quickbooks_oauth_callback(
        request, environment="sandbox"
    )


async def quickbooks_production_oauth_callback(request: StarletteRequest):
    return await _complete_quickbooks_oauth_callback(
        request, environment="production"
    )


async def dnsfilter_oauth_callback(request: StarletteRequest):
    """Complete DNSFilter OAuth authorization-code + PKCE callback."""

    error = str(request.query_params.get("error") or "").strip()
    if error:
        return JSONResponse(
            {
                "status": "error",
                "message": "DNSFilter authorization was not completed.",
            },
            status_code=400,
        )
    code = str(request.query_params.get("code") or "").strip()
    state = str(request.query_params.get("state") or "").strip()
    iss = str(request.query_params.get("iss") or "").strip() or None
    if not code or not state:
        return JSONResponse(
            {
                "status": "error",
                "message": "DNSFilter OAuth callback is missing required parameters.",
            },
            status_code=400,
        )
    try:
        status = await asyncio.to_thread(
            complete_dnsfilter_oauth,
            DnsFilterMcpOAuthStore(JASON_DNSFILTER_MCP_OAUTH_DB),
            code=code,
            state=state,
            iss=iss,
        )
    except DnsFilterMcpOAuthError:
        logger.exception("DNSFilter OAuth callback failed without token disclosure")
        return JSONResponse(
            {
                "status": "error",
                "message": (
                    "DNSFilter authorization could not be completed. "
                    "Restart the governed connection flow."
                ),
            },
            status_code=400,
        )
    return JSONResponse(
        {
            "status": "connected",
            "provider": "dnsfilter_mcp",
            "connected": status.connected,
            "reauthentication": "DNSFilter requires periodic user re-authentication.",
        }
    )


class JasonMcpOuterTransportGuard:
    """Enforce MCP Host/Origin policy before authentication.

    MCP 2.2.0 places RequireAuthMiddleware outside its transport
    validator. This outer ASGI middleware reuses the SDK validator
    for Host/Origin checks before authentication while leaving
    Content-Type validation to the normal MCP transport path.
    """

    def __init__(
        self,
        app,
        settings: TransportSecuritySettings,
    ) -> None:
        self.app = app
        self.validator = TransportSecurityMiddleware(
            settings
        )

    async def __call__(
        self,
        scope,
        receive,
        send,
    ) -> None:
        if (
            scope.get("type") == "http"
            and str(scope.get("path") or "")
            in {"/mcp", "/mcp/"}
        ):
            request = StarletteRequest(scope)

            rejection = (
                await self.validator.validate_request(
                    request,
                    is_post=False,
                )
            )

            if rejection is not None:
                await rejection(
                    scope,
                    receive,
                    send,
                )
                return

        marker = (_isolated_pilot_instance if isolated_origin
                  and scope.get("type") == "http"
                  and scope.get("path") in {"/.well-known/oauth-protected-resource", "/mcp"}
                  else None)
        if marker:
            async def instance_send(event):
                if event.get("type") == "http.response.start":
                    headers = [(k,v) for k,v in event.get("headers", [])
                               if k.lower() not in (b"cache-control", b"x-jason-isolated-instance")]
                    event = dict(event, headers=headers + [
                        (b"cache-control", b"no-store"),
                        (b"x-jason-isolated-instance", marker.encode("ascii"))])
                await send(event)
            await self.app(scope, receive, instance_send)
        else:
            await self.app(scope, receive, send)



@lru_cache(maxsize=1)
def _owners_v2_source_runtime():
    """Never initialize V2 storage or secrets while Root authority is OFF."""
    from jason_runtime.owners_api_v2_authority import RootCustodiedOwnerV2Authority
    if RootCustodiedOwnerV2Authority()() is not True:
        raise PermissionError("OWNER_V2_STANDING_AUTHORITY_NOT_ADOPTED")
    from jason_mcp.owners_api_v2_runtime import build_owners_api_v2_runtime
    return build_owners_api_v2_runtime(
        settings=RuntimeSettings.from_env(),
        signed_entra_tokens=_entra_token_verifier,
        owner_groups=_runtime().microsoft_owner_group_reader,
        resource_id=JASON_ENTRA_CLIENT_ID,
        verify_id_token=lambda token, client: verify_signed_entra_claims(
            token, signing_key_lookup=_entra_token_verifier._jwks.get_signing_key_from_jwt,
            issuer=JASON_ENTRA_ISSUER, audience=client,
        ),
    )


def _owners_v2_signed_mcp_bearer() -> str:
    """Get actual signed Entra bearer from MCP's trusted OAuth middleware."""
    token = get_access_token()
    if token is None or not isinstance(token.token, str) or not token.token:
        raise PermissionError("OWNER_V2_MCP_ENTRA_AUTHENTICATION_REQUIRED")
    return token.token


@mcp.tool()
def owners_api_v2_signin_link() -> dict[str, Any]:
    """Offer interactive confirmation through the current Entra session.

    This is independent of Jason approvals. Opening the link alone does not
    activate Admin Mode, and it cannot be used until Root adopts the policy.
    """
    try:
        _owners_v2_source_runtime().gateway._require_authority()
        subject = _owners_v2_source_runtime().gateway._subject(
            _owners_v2_signed_mcp_bearer())
        runtime = _owners_v2_source_runtime()
        runtime.gateway._require_current_membership(subject)
        link = runtime.handoff.offer(subject)
    except (PermissionError, ValueError):
        return {"status": "unavailable", "reason": "owner_v2_not_authorized"}
    return {
        "status": "browser_signin_required",
        "url": link,
        "duration_minutes": 60,
    }


@mcp.tool()
def owners_api_v2_activate() -> dict[str, Any]:
    """Activate temporary Owner Admin Mode after verified browser confirmation.

    No proof, secret or user-supplied identity input. This is a human
    authenticated session, not a Jason capability grant or operation approval.
    """
    try:
        runtime = _owners_v2_source_runtime()
        return dict(runtime.bridge.activate_after_browser_signin(
            bearer_token=_owners_v2_signed_mcp_bearer(),
            handoff=runtime.handoff,
        ))
    except (PermissionError, ValueError):
        return {"status": "denied", "reason": "owner_v2_activation_not_verified"}


@mcp.tool()
def owners_api_v2_discover_operations(
    provider: str, query: str = "", offset: int = 0, limit: int = 100,
) -> dict[str, Any]:
    """Browse vendor-declared operations, not a Jason capability allowlist.

    The display page limit never restricts provider API operation execution.
    """
    try:
        if (type(offset) is not int or offset < 0
                or type(limit) is not int or limit < 1 or limit > 500
                or not isinstance(query, str)):
            raise ValueError("OWNER_V2_DISCOVERY_PRESENTATION_INVALID")
        entries = _owners_v2_source_runtime().bridge.discover(
            bearer_token=_owners_v2_signed_mcp_bearer(),
            provider_name=provider,
        )
        matching = [
            row for row in entries
            if not query or query.casefold() in str(row.get("operationId", "")).casefold()
               or query.casefold() in str(row.get("tag", "")).casefold()
        ]
        return {
            "status": "succeeded", "provider": provider,
            "total": len(matching), "offset": offset,
            "operations": matching[offset:offset + limit],
        }
    except (PermissionError, ValueError, TypeError):
        return {"status": "denied", "reason": "owner_v2_session_or_request_invalid"}


@mcp.tool()
def owners_api_v2_execute(
    provider: str, operation_id: str, arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute any supported vendor-declared API operation as the Owner.

    No Jason capability registry, Central Orchestrator or per-call Teams approval.
    Provider permission and independent authenticated Owner session apply.
    Sensitive provider token material is not copied into model-visible output.
    """
    try:
        from orchestrator.evidence_sanitization import sanitize_evidence_tree
        result = _owners_v2_source_runtime().bridge.execute(
            bearer_token=_owners_v2_signed_mcp_bearer(),
            provider_name=provider, operation_id=operation_id,
            arguments=arguments,
        )
        return {"status": "provider_responded",
                "data": sanitize_evidence_tree(result)}
    except (PermissionError, ValueError, TypeError):
        return {"status": "denied", "reason": "owner_v2_session_or_operation_invalid"}


@mcp.tool()
def owners_api_v2_deactivate() -> dict[str, str]:
    """Immediately end the independent Owner Admin Mode, without approvals."""
    try:
        runtime = _owners_v2_source_runtime()
        bearer = _owners_v2_signed_mcp_bearer()
        runtime.handoff.cancel(runtime.gateway._subject(bearer))
        return dict(runtime.bridge.deactivate(bearer_token=bearer))
    except (PermissionError, ValueError):
        return {"adminMode": "inactive"}


_V2_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin",
               "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
               "X-Content-Type-Options": "nosniff"}
_V2_COOKIE = "__Host-jason-owner-v2"


async def owners_api_v2_browser_start(request: StarletteRequest):
    """A link preview or unsolicited GET must never initiate elevation."""
    from starlette.responses import HTMLResponse
    from jason_runtime.owners_api_v2_oauth import ORIGIN
    try:
        ticket, = request.query_params.getlist("ticket")
        if request.method == "GET":
            await asyncio.to_thread(lambda: _owners_v2_source_runtime().gateway._require_authority())
            return HTMLResponse(
                "<title>Jason Owner verification</title><h1>Verify Owner access</h1>"
                "<p>Continue only if you requested Admin Mode in Jason. After verification, "
                "your current Jason session can activate provider access for up to 60 minutes.</p>"
                '<form method="post"><button>Verify with Microsoft</button></form>',
                headers=_V2_HEADERS,
            )
        if request.headers.get("origin") != ORIGIN:
            raise PermissionError
        url, cookie = await asyncio.to_thread(lambda: _owners_v2_source_runtime().handoff.start(ticket))
    except Exception:
        return JSONResponse({"error": "owner_v2_signin_unavailable"}, status_code=403,
                            headers=_V2_HEADERS)
    response = RedirectResponse(url, status_code=303, headers=_V2_HEADERS)
    response.set_cookie(_V2_COOKIE, cookie, secure=True, httponly=True, samesite="none",
                        path="/", max_age=300)
    return response


async def owners_api_v2_browser_callback(request: StarletteRequest):
    """Accept a bounded single-use form post, never a token in the URL."""
    from urllib.parse import parse_qsl
    try:
        if (request.url.query or request.headers.get("origin") != "https://login.microsoftonline.com"
                or request.headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/x-www-form-urlencoded"):
            raise PermissionError
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 24576:
                raise PermissionError
            body.extend(chunk)
        fields = parse_qsl(body.decode("ascii"), strict_parsing=True, keep_blank_values=True,
                           max_num_fields=3, errors="strict")
        if len(dict(fields)) != len(fields):
            raise PermissionError
        outcome = await asyncio.to_thread(
            lambda: _owners_v2_source_runtime().handoff.complete(
                callback=dict(fields), csrf_cookie=request.cookies.get(_V2_COOKIE, ""),
            ),
        )
        response = JSONResponse(dict(outcome), headers=_V2_HEADERS)
    except Exception:
        response = JSONResponse({"error": "owner_v2_signin_not_verified"},
                                status_code=403, headers=_V2_HEADERS)
    response.delete_cookie(_V2_COOKIE, path="/", secure=True, httponly=True, samesite="none")
    return response


app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=transport_security,
)

app.add_route(
    "/healthz",
    healthz,
    methods=["GET"],
)

# These routes are identity-only and source-inert until the Root-custodied
# standing Owner V2 authority has been independently adopted and installed.
app.add_route("/owner-api-v2/start", owners_api_v2_browser_start, methods=["GET", "POST"])
app.add_route("/owner-api-v2/callback", owners_api_v2_browser_callback, methods=["POST"])

app.add_route(
    "/component-control/components",
    grafana_component_control_components,
    methods=["GET"],
)

app.add_route(
    "/component-control/bulk",
    grafana_component_control_bulk,
    methods=["POST"],
)

app.add_route(
    "/oauth/entra-openid-configuration",
    entra_oidc_configuration,
    methods=["GET"],
)

app.add_route(
    "/oauth/dnsfilter/callback",
    dnsfilter_oauth_callback,
    methods=["GET"],
)
app.add_route(
    "/oauth/constant-contact/callback",
    constant_contact_oauth_callback,
    methods=["GET"],
)
app.add_route(
    "/oauth/quickbooks/callback",
    quickbooks_oauth_callback,
    methods=["GET"],
)
app.add_route(
    "/oauth/quickbooks/production/callback",
    quickbooks_production_oauth_callback,
    methods=["GET"],
)

app.add_route(
    "/.well-known/oauth-protected-resource",
    oauth_protected_resource_metadata,
    methods=["GET"],
)

app.add_route(
    "/.well-known/oauth-authorization-server",
    oauth_authorization_server_metadata,
    methods=["GET"],
)

# Some MCP clients probe authorization metadata at the resource path before
# falling back to the authorization server issuer root. Serve the same public
# metadata at both locations; the canonical issuer remains the root URL.
app.add_route(
    "/.well-known/oauth-authorization-server/mcp",
    oauth_authorization_server_metadata,
    methods=["GET"],
)

app.add_middleware(
    JasonMcpOuterTransportGuard,
    settings=transport_security,
)


def prepare_partner_pilot(**settings):
    """Explicit trusted startup hook only. No environment-triggered activation."""
    from jason_mcp.partner_pilot import HostedPilot
    from orchestrator.partner_callback import CALLBACK
    from urllib.parse import urlsplit

    url = urlsplit(JASON_RESOURCE_URL)
    if (url.scheme != "https" or url.netloc not in transport_security.allowed_hosts
            or url.path != "/mcp" or url.query or url.fragment
            or settings["application_id"].lower() == JASON_ENTRA_CLIENT_ID.lower()):
        raise ValueError("Partner pilot requires the dedicated application and approved MCP origin")
    return HostedPilot(app, home=JASON_ENTRA_TENANT_ID,
                       redirect="https://" + url.netloc + CALLBACK, **settings)


def main() -> None:
    import uvicorn

    import sys
    from secrets import token_hex
    from jason_mcp.partner_activation import activate
    global _isolated_pilot_instance
    _isolated_pilot_instance = None
    if isolated_origin is not None:
        # Never report a healthy isolated listener when the pilot is absent or
        # its boundary/credential validation failed. Preserve legacy behavior
        # only for the existing production/historical listener.
        if activate(sys.modules[__name__]) is not True:
            raise RuntimeError("Isolated partner pilot activation required")
        _isolated_pilot_instance = token_hex(32)
    else:
        try:
            activate(sys.modules[__name__])
        except Exception:
            logger.error("Partner pilot unavailable; existing host configuration retained")
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        log_level="info",
        access_log=False,
        timeout_keep_alive=30,
    )


if __name__ == "__main__":
    main()
