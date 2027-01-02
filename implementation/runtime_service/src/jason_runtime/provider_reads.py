from __future__ import annotations

import os
from typing import Callable
from datetime import datetime
from pathlib import Path

from connectors.autotask.capability_manifest import build_autotask_manifest
from connectors.autotask.impersonating_connector import AutotaskImpersonatingConnector
from connectors.core.contracts import AuditSink, HttpTransport, SecretResolver
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.datto_rmm.automation_reads import DattoRmmAutomationReadConnector
from connectors.datto_rmm.connector import DattoRmmConnector
from connectors.it_glue.capability_manifest import build_it_glue_manifest
from connectors.it_glue.connector import ItGlueConnector
from connectors.microsoft_graph.capability_manifest import build_microsoft_graph_manifest
from connectors.microsoft_graph.directory_connector import MicrosoftGraphDirectoryConnector
from connectors.microsoft_graph.mailbox_connector import MicrosoftGraphMailboxConnector
from connectors.microsoft_graph.security_posture import MicrosoftGraphSecurityPostureReader
from connectors.microsoft_graph.security_posture_connector import MicrosoftGraphSecurityPostureConnector
from kernel.client_boundaries import SQLiteClientBoundaryRepository
from kernel.capabilities import CapabilityRegistryService
from kernel.execution_providers import ExecutionProviderRegistryService
from orchestrator.autotask_information_authorizer import (
    AutotaskImpersonationInformationAuthorizer,
)
from orchestrator.capability_routing_invoker import CanonicalCapabilityRoutingInvoker
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker
from orchestrator.integration_broker import IntegrationBroker
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.microsoft_graph_information_authorizer import (
    MicrosoftGraphInformationAuthorizer,
)
from orchestrator.provider_read_argument_adapter import GovernedProviderReadConnectorInvoker
from orchestrator.provider_read_information_authorizer import (
    ProviderReadInformationAuthorizingInvoker,
    TrustedPrincipalBindingResolver,
)
from orchestrator.provider_read_capability_catalog import (
    AUTOTASK_CAPABILITIES,
    AUTOTASK_PROVIDER,
    DOCUMENTATION_CONFIGURATION_READ,
    DOCUMENTATION_CONFIGURATION_SEARCH,
    DOCUMENTATION_CONTACT_READ,
    DOCUMENTATION_CONTACT_SEARCH,
    DOCUMENTATION_DOCUMENT_READ,
    DOCUMENTATION_ATTACHMENT_SEARCH,
    DOCUMENTATION_ATTACHMENT_READ,
    DOCUMENTATION_ATTACHMENT_CONTENT_READ,
    DOCUMENTATION_DOCUMENT_SEARCH,
    DOCUMENTATION_FLEXIBLE_ASSET_READ,
    DOCUMENTATION_FLEXIBLE_ASSET_SEARCH,
    DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ,
    DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH,
    DOCUMENTATION_LOCATION_READ,
    DOCUMENTATION_LOCATION_SEARCH,
    DOCUMENTATION_ORGANIZATION_READ,
    DOCUMENTATION_ORGANIZATION_SEARCH,
    IDENTITY_USER_READ,
    IDENTITY_AUTHENTICATION_METHODS_READ,
    IDENTITY_CONDITIONAL_ACCESS_SEARCH,
    IDENTITY_DIRECTORY_ROLE_SEARCH,
    IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH,
    IDENTITY_USER_SEARCH,
    COMMUNICATION_MAIL_MESSAGE_SEARCH,
    COMMUNICATION_MAIL_MESSAGE_READ,
    COMMUNICATION_MAIL_ATTACHMENT_SEARCH,
    COMMUNICATION_MAIL_ATTACHMENT_HASH_READ,
    COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
    IT_GLUE_CAPABILITIES,
    IT_GLUE_PROVIDER,
    MICROSOFT_GRAPH_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER,
    SERVICE_COMPANY_READ,
    SERVICE_COMPANY_SEARCH,
    SERVICE_CONFIGURATION_READ,
    SERVICE_CONFIGURATION_SEARCH,
    SERVICE_CONTRACT_READ,
    SERVICE_CONTRACT_SEARCH,
    SERVICE_CONTACT_READ,
    SERVICE_CONTACT_SEARCH,
    SERVICE_RESOURCE_READ,
    SERVICE_RESOURCE_SEARCH,
    SERVICE_ENTITY_SEARCH,
    SERVICE_ENTITY_READ,
    SERVICE_ENTITY_DESCRIBE,
    SERVICE_ENTITY_FIELDS_DESCRIBE,
    SERVICE_ENTITY_UDF_FIELDS_DESCRIBE,
    SERVICE_NOTIFICATION_HISTORY_SEARCH,
    SERVICE_PRODUCT_SEARCH,
    SERVICE_PRODUCT_READ,
    SERVICE_PRODUCT_VENDOR_SEARCH,
    SERVICE_INVENTORY_ITEM_SEARCH,
    SERVICE_SERVICE_SEARCH,
    SERVICE_SERVICE_READ,
    SERVICE_SERVICE_BUNDLE_SEARCH,
    SERVICE_SERVICE_BUNDLE_READ,
    SERVICE_PURCHASE_ORDER_SEARCH,
    SERVICE_PURCHASE_ORDER_READ,
    SERVICE_PURCHASE_ORDER_ITEM_SEARCH,
    SERVICE_TICKET_CHARGE_SEARCH,
    SERVICE_TICKET_CHARGE_READ,
    SERVICE_INVOICE_SEARCH,
    SERVICE_INVOICE_READ,
    SERVICE_BILLING_ITEM_SEARCH,
    SERVICE_BILLING_ITEM_READ,
    SERVICE_QUOTE_SEARCH,
    SERVICE_QUOTE_READ,
    SERVICE_OPPORTUNITY_SEARCH,
    SERVICE_OPPORTUNITY_READ,
    SERVICE_TICKET_COUNT,
    SERVICE_TICKET_NOTES_SEARCH,
    SERVICE_TICKET_TIME_ENTRY_SEARCH,
    SERVICE_TICKET_ATTACHMENT_SEARCH,
    SERVICE_TICKET_ATTACHMENT_READ,
    SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
    SERVICE_TICKET_READ,
    SERVICE_TICKET_SEARCH,
    register_provider_read_foundation,
)
from orchestrator.resource_capability_catalog import (
    AUTOMATION_COMPONENT_SEARCH,
    AUTOMATION_JOB_READ,
    AUTOMATION_JOB_OUTPUT_READ,
    DATTO_RMM_PROVIDER,
    SITE_VARIABLE_LIST,
)
from orchestrator.service import CapabilityInvoker
from orchestrator.teams_identity_binding_sqlite import (
    DirectoryEnrichedMicrosoftIdentityBindingResolver,
    SQLiteMicrosoftIdentityBindingStore,
)

from .provider_read_activation import apply_provider_read_activation_from_env


_PROVIDER_CAPABILITY_MAP = {
    (IT_GLUE_PROVIDER, DOCUMENTATION_ORGANIZATION_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_ORGANIZATION_READ): "it_glue.organization.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_CONTACT_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_CONTACT_READ): "it_glue.entity.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_LOCATION_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_LOCATION_READ): "it_glue.entity.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_CONFIGURATION_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_CONFIGURATION_READ): "it_glue.entity.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_DOCUMENT_SEARCH): "it_glue.document.search",
    (IT_GLUE_PROVIDER, DOCUMENTATION_DOCUMENT_READ): "it_glue.document.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_ATTACHMENT_SEARCH): "it_glue.document.attachment.search",
    (IT_GLUE_PROVIDER, DOCUMENTATION_ATTACHMENT_READ): "it_glue.document.attachment.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_ATTACHMENT_CONTENT_READ): "it_glue.document.attachment.content.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_FLEXIBLE_ASSET_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_FLEXIBLE_ASSET_READ): "it_glue.entity.get",
    (IT_GLUE_PROVIDER, DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH): "it_glue.entity.query",
    (IT_GLUE_PROVIDER, DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ): "it_glue.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_COMPANY_SEARCH): "autotask.company.search",
    (AUTOTASK_PROVIDER, SERVICE_COMPANY_READ): "autotask.company.get",
    (AUTOTASK_PROVIDER, SERVICE_CONTACT_SEARCH): "autotask.contact.search",
    (AUTOTASK_PROVIDER, SERVICE_CONTACT_READ): "autotask.contact.get",
    (AUTOTASK_PROVIDER, SERVICE_RESOURCE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_RESOURCE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_SEARCH): "autotask.ticket.search",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_COUNT): "autotask.ticket.count",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_READ): "autotask.ticket.get",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_NOTES_SEARCH): "autotask.ticket.notes.list",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_TIME_ENTRY_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_ATTACHMENT_SEARCH): "autotask.ticket.attachments.list",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_ATTACHMENT_READ): "autotask.ticket.attachment.get",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_ATTACHMENT_CONTENT_READ): "autotask.ticket.attachment.content.get",
    (AUTOTASK_PROVIDER, SERVICE_CONFIGURATION_SEARCH): "autotask.configuration.search",
    (AUTOTASK_PROVIDER, SERVICE_CONFIGURATION_READ): "autotask.configuration.get",
    (AUTOTASK_PROVIDER, SERVICE_CONTRACT_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_CONTRACT_READ): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_ENTITY_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_ENTITY_READ): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_ENTITY_DESCRIBE): "autotask.entity.describe",
    (AUTOTASK_PROVIDER, SERVICE_ENTITY_FIELDS_DESCRIBE): "autotask.entity.fields.describe",
    (AUTOTASK_PROVIDER, SERVICE_ENTITY_UDF_FIELDS_DESCRIBE): "autotask.entity.udf.fields.describe",
    (AUTOTASK_PROVIDER, SERVICE_NOTIFICATION_HISTORY_SEARCH): "autotask.notification_history.search",
    (AUTOTASK_PROVIDER, SERVICE_PRODUCT_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_PRODUCT_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_PRODUCT_VENDOR_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_INVENTORY_ITEM_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_SERVICE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_SERVICE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_SERVICE_BUNDLE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_SERVICE_BUNDLE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_PURCHASE_ORDER_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_PURCHASE_ORDER_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_PURCHASE_ORDER_ITEM_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_CHARGE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_TICKET_CHARGE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_INVOICE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_INVOICE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_BILLING_ITEM_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_BILLING_ITEM_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_QUOTE_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_QUOTE_READ): "autotask.entity.get",
    (AUTOTASK_PROVIDER, SERVICE_OPPORTUNITY_SEARCH): "autotask.entity.query",
    (AUTOTASK_PROVIDER, SERVICE_OPPORTUNITY_READ): "autotask.entity.get",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_USER_SEARCH): "microsoft_graph.user.search",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_USER_READ): "microsoft_graph.user.get",
    (MICROSOFT_GRAPH_PROVIDER, COMMUNICATION_MAIL_MESSAGE_SEARCH): "microsoft_graph.mail.message.search",
    (MICROSOFT_GRAPH_PROVIDER, COMMUNICATION_MAIL_MESSAGE_READ): "microsoft_graph.mail.message.read",
    (MICROSOFT_GRAPH_PROVIDER, COMMUNICATION_MAIL_ATTACHMENT_SEARCH): "microsoft_graph.mail.attachment.search",
    (MICROSOFT_GRAPH_PROVIDER, COMMUNICATION_MAIL_ATTACHMENT_HASH_READ): "microsoft_graph.mail.attachment.hash.read",
    (MICROSOFT_GRAPH_PROVIDER, COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ): "microsoft_graph.mail.attachment.document.facts.read",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_AUTHENTICATION_METHODS_READ): "microsoft_graph.authentication_methods.list",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_CONDITIONAL_ACCESS_SEARCH): "microsoft_graph.conditional_access.list",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_DIRECTORY_ROLE_SEARCH): "microsoft_graph.directory_roles.list",
    (MICROSOFT_GRAPH_PROVIDER, IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH): "microsoft_graph.directory_role_members.list",
}

_DATTO_AUTOMATION_CAPABILITIES = frozenset(
    {
        AUTOMATION_COMPONENT_SEARCH,
        AUTOMATION_JOB_READ,
        AUTOMATION_JOB_OUTPUT_READ,
    }
)

_DATTO_AUTOMATION_PROVIDER_CAPABILITY_MAP = {
    (DATTO_RMM_PROVIDER, AUTOMATION_COMPONENT_SEARCH): "datto_rmm.component.search",
    (DATTO_RMM_PROVIDER, AUTOMATION_JOB_READ): "datto_rmm.job.read",
    (DATTO_RMM_PROVIDER, AUTOMATION_JOB_OUTPUT_READ): "datto_rmm.job.output.read",
}
_DATTO_SITE_VARIABLE_PROVIDER_CAPABILITY_MAP = {
    (DATTO_RMM_PROVIDER, SITE_VARIABLE_LIST): "datto_rmm.site.variables.list",
}

_RUNTIME_OPENBAO_ROOT = Path("/run/jason-secrets/openbao")
_RUNTIME_ROLE_ID = _RUNTIME_OPENBAO_ROOT / "role_id"
_RUNTIME_SECRET_ID = _RUNTIME_OPENBAO_ROOT / "secret_id"
_RUNTIME_PROVIDER_CREDENTIALS = {
    IT_GLUE_PROVIDER: _RUNTIME_OPENBAO_ROOT / "it-glue",
    AUTOTASK_PROVIDER: _RUNTIME_OPENBAO_ROOT / "autotask",
}
_RUNTIME_BINDINGS_ENV = "JASON_TEAMS_IDENTITY_BINDINGS_DB"
_RUNTIME_MICROSOFT_BOUNDARY_ENV = "JASON_MICROSOFT_BOUNDARY_DB"
_RUNTIME_MICROSOFT_ROLE_ENV = "JASON_MICROSOFT_OPENBAO_ROLE_ID_PATH"
_RUNTIME_MICROSOFT_SECRET_ENV = "JASON_MICROSOFT_OPENBAO_SECRET_ID_PATH"
_RUNTIME_MICROSOFT_MAIL_ROLE_ENV = "JASON_MICROSOFT_MAIL_OPENBAO_ROLE_ID_PATH"
_RUNTIME_MICROSOFT_MAIL_SECRET_ENV = "JASON_MICROSOFT_MAIL_OPENBAO_SECRET_ID_PATH"
_RUNTIME_MICROSOFT_MAILBOXES_ENV = "JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES"


def register_provider_read_runtime_foundation(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    integration_broker: IntegrationBroker,
    now: datetime,
    attachment_document_facts_enabled: bool = False,
) -> None:
    """Register provider-read contracts and apply only an explicit activation profile."""

    register_provider_read_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    integration_broker.register(build_it_glue_manifest())
    integration_broker.register(build_autotask_manifest())
    integration_broker.register(build_microsoft_graph_manifest())
    apply_provider_read_activation_from_env(
        capabilities=capabilities,
        providers=providers,
        attachment_document_facts_enabled=attachment_document_facts_enabled,
    )


def scope_runtime_provider_secret_resolvers(
    secrets: SecretResolver,
) -> tuple[SecretResolver, SecretResolver]:
    """Split the known runtime OpenBao bootstrap into provider AppRoles.

    The runtime historically passes its DRMM/general OpenBao resolver into this
    composition seam. When, and only when, that resolver uses the canonical
    generic runtime bootstrap paths, clone its non-secret configuration onto
    provider-specific AppRole file paths. This preserves separate IT Glue and
    Autotask policies without changing DRMM or broadening an AppRole.

    Acceptance harnesses deliberately use provider-specific paths under /opt;
    those remain unchanged and continue to use the supplied compatibility
    resolver for their single selected provider.
    """

    if not isinstance(secrets, OpenBaoSecretResolver):
        return secrets, secrets
    if (
        secrets.role_id_path != _RUNTIME_ROLE_ID
        or secrets.secret_id_path != _RUNTIME_SECRET_ID
    ):
        return secrets, secrets

    it_glue_root = _RUNTIME_PROVIDER_CREDENTIALS[IT_GLUE_PROVIDER]
    autotask_root = _RUNTIME_PROVIDER_CREDENTIALS[AUTOTASK_PROVIDER]
    return (
        secrets.with_credential_paths(
            role_id_path=it_glue_root / "role_id",
            secret_id_path=it_glue_root / "secret_id",
        ),
        secrets.with_credential_paths(
            role_id_path=autotask_root / "role_id",
            secret_id_path=autotask_root / "secret_id",
        ),
    )


def runtime_principal_bindings_from_env() -> SQLiteMicrosoftIdentityBindingStore | None:
    """Open the canonical durable Microsoft -> Jason identity binding store."""

    configured = os.getenv(_RUNTIME_BINDINGS_ENV, "").strip()
    if not configured:
        return None
    return SQLiteMicrosoftIdentityBindingStore(Path(configured))


def runtime_microsoft_directory_from_env(*, transport: HttpTransport):
    from .microsoft_directory import build_microsoft_directory_runtime

    boundary_db = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_BOUNDARY_ENV,
            "/var/lib/jason/authority/client-boundaries.sqlite3",
        )
    )
    openbao_url = os.getenv("JASON_OPENBAO_URL", "http://openbao:8200").strip()
    microsoft_role = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_ROLE_ENV,
            "/run/jason-secrets/openbao/microsoft-graph/role_id",
        )
    )
    microsoft_secret = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_SECRET_ENV,
            "/run/jason-secrets/openbao/microsoft-graph/secret_id",
        )
    )
    return build_microsoft_directory_runtime(
        boundary_db=boundary_db,
        openbao_url=openbao_url,
        role_id_path=microsoft_role,
        secret_id_path=microsoft_secret,
        transport=transport,
    )


def runtime_microsoft_mail_from_env(*, transport: HttpTransport):
    from .microsoft_mail import build_microsoft_mail_runtime

    boundary_db = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_BOUNDARY_ENV,
            "/var/lib/jason/authority/client-boundaries.sqlite3",
        )
    )
    openbao_url = os.getenv("JASON_OPENBAO_URL", "http://openbao:8200").strip()
    role_id_path = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_MAIL_ROLE_ENV,
            "/run/jason-secrets/openbao/microsoft-mail/role_id",
        )
    )
    secret_id_path = Path(
        os.getenv(
            _RUNTIME_MICROSOFT_MAIL_SECRET_ENV,
            "/run/jason-secrets/openbao/microsoft-mail/secret_id",
        )
    )
    return build_microsoft_mail_runtime(
        boundary_db=boundary_db,
        openbao_url=openbao_url,
        role_id_path=role_id_path,
        secret_id_path=secret_id_path,
        transport=transport,
    )


def runtime_finance_mail_service_scopes_from_env():
    """Existing finance configuration narrows service mail access; never grants it.

    Re-read versioned config per operation. A live JKD-001 identity and exact
    observe grant are independent, required authority. Missing config denies
    service information release.
    """
    path = os.getenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", "").strip()
    if not path:
        return {}
    import json
    from .financial_document_discovery import finance_service_scope

    value = json.loads(Path(path).read_text())
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("invalid finance mailbox policy schema")
    enabled = value.get("enabled")
    if type(enabled) is not bool:
        raise ValueError("financial discovery policy must explicitly enable/disable")
    identity = value.get("service_identity")
    if not isinstance(identity, dict):
        raise ValueError("financial mail service identity policy missing")
    required = ("subject_id", "microsoft_tenant_id", "microsoft_object_id",
                "client_id")
    if any(not isinstance(identity.get(k), str) or not identity[k].strip()
           for k in required):
        raise ValueError("incomplete financial mail service identity policy")
    # The manual-only scope may not activate an invalid policy or scheduling.
    if isinstance(value.get("document_duplicate_check"), dict) and value["document_duplicate_check"].get("validation_only") is True:
        from .financial_document_discovery import validate_policy
        validate_policy(value)
    scope = finance_service_scope(value)
    if (not identity["subject_id"].startswith("jason-")
            or any(c in identity["subject_id"] for c in ("*", "?", " "))):
        raise ValueError("exact approved finance service identity required")
    approved = runtime_approved_mailboxes_from_env()
    if not set(value["approved_mailboxes"]).issubset(approved):
        raise ValueError("finance mailbox not in existing Graph approved-mailbox scope")
    return {identity["subject_id"]: scope}


def runtime_approved_mailboxes_from_env() -> frozenset[str]:
    raw = os.getenv(_RUNTIME_MICROSOFT_MAILBOXES_ENV, "")
    return frozenset(
        item.strip().casefold()
        for item in raw.split(",")
        if item.strip() and "@" in item
    )


def runtime_source_authorization_bindings_from_env(
    *,
    transport: HttpTransport,
) -> TrustedPrincipalBindingResolver | None:
    """Resolve current requester profile data from the authenticated Microsoft binding.

    The durable binding establishes identity using Microsoft tenant/object IDs and the
    Jason principal. Email is mutable profile data used only to map that already-bound
    identity into provider-native authorization systems such as Autotask Resources and
    IT Glue authorized users. Resolve it live through the governed Microsoft Graph
    directory path and fail closed on ambiguity, disabled identities, missing email, or
    directory failure. Caller-supplied email is never used by this runtime path.
    """

    bindings = runtime_principal_bindings_from_env()
    if bindings is None:
        return None

    directory_runtime = runtime_microsoft_directory_from_env(transport=transport)
    return DirectoryEnrichedMicrosoftIdentityBindingResolver(
        bindings=bindings,
        directory=directory_runtime.directory,
    )


def build_provider_read_invoker(
    *,
    transport: HttpTransport,
    audit: AuditSink,
    secrets: SecretResolver | None = None,
    it_glue_secrets: SecretResolver | None = None,
    autotask_secrets: SecretResolver | None = None,
    bindings: TrustedPrincipalBindingResolver | None = None,
    on_mailbox_ready: Callable[[MicrosoftGraphMailboxConnector], None] | None = None,
) -> CapabilityInvoker:
    """Compose governed provider reads plus Datto automation evidence reads.

    Microsoft Entra user reads use the existing validated Microsoft tenant boundary and
    dedicated directory-read credential profile. The target tenant is derived only from
    the durable Microsoft/Jason binding; conversation input never chooses a tenant.

    Datto automation component/job reads are routed separately through the existing
    read-only Datto credential when the shared runtime resolver is supplied. They do not
    inherit IT Glue/Autotask requester-impersonation behavior and expose no write action.
    """

    shared_secrets = secrets

    if secrets is not None and it_glue_secrets is None and autotask_secrets is None:
        it_glue_secrets, autotask_secrets = scope_runtime_provider_secret_resolvers(
            secrets
        )

    it_glue_resolver = it_glue_secrets or secrets
    autotask_resolver = autotask_secrets or secrets
    if it_glue_resolver is None or autotask_resolver is None:
        raise ValueError(
            "IT Glue and Autotask secret resolvers are required for provider reads"
        )

    raw_microsoft_bindings = runtime_principal_bindings_from_env()
    effective_bindings = (
        bindings
        if bindings is not None
        else runtime_source_authorization_bindings_from_env(transport=transport)
    )
    connectors = {
        IT_GLUE_PROVIDER: ItGlueConnector(
            secrets=it_glue_resolver,
            transport=transport,
            audit=audit,
        ),
        AUTOTASK_PROVIDER: AutotaskImpersonatingConnector(
            secrets=autotask_resolver,
            transport=transport,
            audit=audit,
            bindings=effective_bindings,
        ),
    }

    if raw_microsoft_bindings is not None:
        microsoft_directory = runtime_microsoft_directory_from_env(transport=transport)
        directory_connector = MicrosoftGraphDirectoryConnector(
            directory=microsoft_directory.directory, bindings=raw_microsoft_bindings, audit=audit,
            canary_boundaries=SQLiteClientBoundaryRepository(microsoft_directory.store),
        )
        posture_connector = MicrosoftGraphSecurityPostureConnector(
            reader=MicrosoftGraphSecurityPostureReader(tokens=microsoft_directory.directory.tokens, transport=transport),
            bindings=raw_microsoft_bindings, audit=audit,
        )
        microsoft_mail = runtime_microsoft_mail_from_env(transport=transport)
        from .financial_document_discovery_maintenance import attachment_document_facts
        mailbox_connector = MicrosoftGraphMailboxConnector(
            reader=microsoft_mail.reader,
            bindings=raw_microsoft_bindings,
            approved_mailboxes=runtime_approved_mailboxes_from_env(),
            service_scopes=runtime_finance_mail_service_scopes_from_env,
            document_facts=attachment_document_facts,
            audit=audit,
        )
        if on_mailbox_ready is not None:
            on_mailbox_ready(mailbox_connector)

        class _MicrosoftCompositeConnector:
            provider_name = MICROSOFT_GRAPH_PROVIDER
            capabilities = (
                directory_connector.capabilities
                | posture_connector.capabilities
                | mailbox_connector.capabilities
            )
            def execute(self, request):
                if request.context.capability in mailbox_connector.capabilities:
                    return mailbox_connector.execute(request)
                if request.context.capability in posture_connector.capabilities:
                    return posture_connector.execute(request)
                return directory_connector.execute(request)
        connectors[MICROSOFT_GRAPH_PROVIDER] = _MicrosoftCompositeConnector()

    delegate = GovernedConnectorCapabilityInvoker(
        connectors=connectors,
        provider_capability_map=_PROVIDER_CAPABILITY_MAP,
    )
    canonical = GovernedProviderReadConnectorInvoker(delegate=delegate)
    from connectors.it_glue.requester_authorization import ItGlueRequesterAuthorization
    source_authorized = ProviderReadInformationAuthorizingInvoker(
        delegate=canonical,
        bindings=effective_bindings,
        requester_access=ItGlueRequesterAuthorization(connectors[IT_GLUE_PROVIDER]),
    )
    from .client_boundary_enrollment_policy import enrollment_company_scope
    autotask_authorized = AutotaskImpersonationInformationAuthorizer(
        delegate=source_authorized,
        bindings=effective_bindings,
        enrollment_company=enrollment_company_scope,
    )
    governed_provider_reads: CapabilityInvoker = MicrosoftGraphInformationAuthorizer(
        delegate=autotask_authorized,
        bindings=effective_bindings,
        service_bindings=raw_microsoft_bindings,
        service_scopes=runtime_finance_mail_service_scopes_from_env,
    )

    standard_capabilities = (
        IT_GLUE_CAPABILITIES
        | AUTOTASK_CAPABILITIES
        | MICROSOFT_GRAPH_CAPABILITIES
    )
    routes: dict[str, CapabilityInvoker] = {
        capability: governed_provider_reads
        for capability in standard_capabilities
    }

    if shared_secrets is not None:
        datto_automation = DattoRmmAutomationReadConnector(
            secrets=shared_secrets,
            transport=transport,
            audit=audit,
        )
        datto_automation_invoker = GovernedConnectorCapabilityInvoker(
            connectors={DATTO_RMM_PROVIDER: datto_automation},
            provider_capability_map=_DATTO_AUTOMATION_PROVIDER_CAPABILITY_MAP,
        )
        for capability in _DATTO_AUTOMATION_CAPABILITIES:
            routes[capability] = datto_automation_invoker

        datto_site_variables = DattoRmmConnector(
            secrets=shared_secrets,
            transport=transport,
            audit=audit,
        )
        datto_site_variable_invoker = GovernedConnectorCapabilityInvoker(
            connectors={DATTO_RMM_PROVIDER: datto_site_variables},
            provider_capability_map=_DATTO_SITE_VARIABLE_PROVIDER_CAPABILITY_MAP,
        )
        routes[SITE_VARIABLE_LIST] = datto_site_variable_invoker

    return CanonicalCapabilityRoutingInvoker(routes=routes)


def register_provider_read_invokers(
    *,
    invokers: CapabilityInvokerRegistry,
    invoker: CapabilityInvoker,
) -> None:
    capabilities = set(
        IT_GLUE_CAPABILITIES
        | AUTOTASK_CAPABILITIES
        | MICROSOFT_GRAPH_CAPABILITIES
    )

    if isinstance(invoker, CanonicalCapabilityRoutingInvoker):
        capabilities.update(invoker.routes)

    for capability in sorted(capabilities):
        invokers.register(capability, invoker)
