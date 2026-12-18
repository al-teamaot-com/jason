from __future__ import annotations

from connectors.autotask.dynamic_schema_read import DYNAMIC_READ_PROFILE
import os
from dataclasses import dataclass

from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService
from kernel.execution_providers import (
    ExecutionProviderRegistryService,
    ProviderApproval,
    ProviderHealth,
    ProviderLifecycle,
    ProviderType,
)
from orchestrator.provider_read_capability_catalog import (
    AUTOTASK_CAPABILITIES,
    AUTOTASK_PROVIDER,
    DOCUMENTATION_DOCUMENT_READ,
    DOCUMENTATION_DOCUMENT_SEARCH,
    DOCUMENTATION_ORGANIZATION_SEARCH,
    IT_GLUE_CAPABILITIES,
    IT_GLUE_PROVIDER,
    MICROSOFT_GRAPH_CAPABILITIES,
    COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
    MICROSOFT_GRAPH_DIRECTORY_CAPABILITIES,
    MICROSOFT_GRAPH_MAIL_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER,
    SERVICE_COMPANY_READ,
    SERVICE_ENTITY_SEARCH,
    SERVICE_ENTITY_READ,
    SERVICE_CONTRACT_READ,
    SERVICE_CONTRACT_SEARCH,
    SERVICE_TICKET_ATTACHMENT_SEARCH,
    SERVICE_TICKET_ATTACHMENT_READ,
    SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
    SERVICE_TICKET_SEARCH,
    SERVICE_RESOURCE_SEARCH,
    SERVICE_RESOURCE_READ,
    SERVICE_PRODUCT_SEARCH,
    SERVICE_PRODUCT_READ,
    SERVICE_PRODUCT_VENDOR_SEARCH,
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
)


PROVIDER_READ_ACTIVATION_ENV = "JASON_PROVIDER_READ_ACTIVATION_PROFILE"

# Immutable activation profiles retained for rollback and compatibility.
PROVIDER_READ_PRODUCTION_PROFILE = "itglue-autotask-initial-read-v1"
PROVIDER_READ_DOCUMENT_PROFILE = "itglue-autotask-document-read-v2"
PROVIDER_READ_GOVERNED_CATALOG_PROFILE = "itglue-autotask-governed-catalog-v3"

# v4 is deliberately a new explicit trust decision. It preserves every v3 provider and
# adds only the narrow Microsoft Graph directory-read catalog. Existing v3 deployments
# therefore do not gain Microsoft access merely because the source contains the provider.
PROVIDER_READ_ENTRA_GOVERNED_CATALOG_PROFILE = (
    "itglue-autotask-entra-governed-catalog-v4"
)
PROVIDER_READ_ENTRA_PROCUREMENT_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-catalog-v5"
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-mail-catalog-v6"
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-mail-contract-catalog-v7"
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-mail-contract-attachment-catalog-v8"
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_RESOURCE_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-mail-contract-attachment-resource-catalog-v9"
)
PROVIDER_READ_ENTRA_PROCUREMENT_BILLING_RECONCILIATION_CATALOG_PROFILE = (
    "itglue-autotask-entra-procurement-billing-reconciliation-catalog-v10"
)
PROVIDER_READ_AUTOTASK_COMPREHENSIVE_ENTITY_READ_PROFILE = (
    "itglue-autotask-entra-comprehensive-entity-read-catalog-v11"
)

PROVIDER_READ_PRODUCTION_CAPABILITIES = frozenset(
    {
        DOCUMENTATION_ORGANIZATION_SEARCH,
        SERVICE_COMPANY_READ,
        SERVICE_TICKET_SEARCH,
    }
)

PROVIDER_READ_DOCUMENT_CAPABILITIES = frozenset(
    {
        *PROVIDER_READ_PRODUCTION_CAPABILITIES,
        DOCUMENTATION_DOCUMENT_SEARCH,
        DOCUMENTATION_DOCUMENT_READ,
    }
)

PROVIDER_READ_AUTOTASK_PROCUREMENT_CAPABILITIES = frozenset({
    SERVICE_RESOURCE_SEARCH,
    SERVICE_RESOURCE_READ,
    SERVICE_PRODUCT_SEARCH,
    SERVICE_PRODUCT_READ,
    SERVICE_PRODUCT_VENDOR_SEARCH,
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
})

_V10_AUTOTASK_CAPABILITIES = AUTOTASK_CAPABILITIES - frozenset({
    SERVICE_ENTITY_SEARCH, SERVICE_ENTITY_READ,
})
_LEGACY_AUTOTASK_CAPABILITIES = _V10_AUTOTASK_CAPABILITIES - PROVIDER_READ_AUTOTASK_PROCUREMENT_CAPABILITIES

_V3_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _LEGACY_AUTOTASK_CAPABILITIES,
}

_V4_EXPECTED_PROVIDER_CATALOGS = {
    **_V3_EXPECTED_PROVIDER_CATALOGS,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_DIRECTORY_CAPABILITIES,
}

_AUTOTASK_PRE_CONTRACT_CAPABILITIES = _V10_AUTOTASK_CAPABILITIES - frozenset({
    SERVICE_CONTRACT_SEARCH, SERVICE_CONTRACT_READ
})

_V5_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _AUTOTASK_PRE_CONTRACT_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_DIRECTORY_CAPABILITIES,
}

_V6_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _AUTOTASK_PRE_CONTRACT_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}
_AUTOTASK_PRE_RESOURCE_CAPABILITIES = _V10_AUTOTASK_CAPABILITIES - frozenset({
    SERVICE_RESOURCE_SEARCH, SERVICE_RESOURCE_READ,
})
_AUTOTASK_PRE_ATTACHMENT_CAPABILITIES = _AUTOTASK_PRE_RESOURCE_CAPABILITIES - frozenset({
    SERVICE_TICKET_ATTACHMENT_SEARCH, SERVICE_TICKET_ATTACHMENT_READ,
    SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
})
_V7_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _AUTOTASK_PRE_ATTACHMENT_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}
_V8_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _AUTOTASK_PRE_RESOURCE_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}
_PROCUREMENT_BILLING_READ_CAPABILITIES = frozenset({
    SERVICE_INVOICE_SEARCH,
    SERVICE_INVOICE_READ,
    SERVICE_BILLING_ITEM_SEARCH,
    SERVICE_BILLING_ITEM_READ,
    SERVICE_QUOTE_SEARCH,
    SERVICE_QUOTE_READ,
    SERVICE_OPPORTUNITY_SEARCH,
    SERVICE_OPPORTUNITY_READ,
})
_V9_AUTOTASK_CAPABILITIES = _V10_AUTOTASK_CAPABILITIES - _PROCUREMENT_BILLING_READ_CAPABILITIES
_V9_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _V9_AUTOTASK_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}
_V10_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: _V10_AUTOTASK_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}
_V11_EXPECTED_PROVIDER_CATALOGS = {
    IT_GLUE_PROVIDER: IT_GLUE_CAPABILITIES,
    AUTOTASK_PROVIDER: AUTOTASK_CAPABILITIES,
    MICROSOFT_GRAPH_PROVIDER: MICROSOFT_GRAPH_CAPABILITIES - frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ}),
}

# Kept for compatibility with existing tests/importers that inspect the current v3
# governed catalog directly.
_EXPECTED_PROVIDER_CATALOGS = _V3_EXPECTED_PROVIDER_CATALOGS
_GOVERNED_CATALOG_PROVIDER_IDS = frozenset(_V3_EXPECTED_PROVIDER_CATALOGS)
PROVIDER_READ_GOVERNED_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V3_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_GOVERNED_CATALOG_PROVIDER_IDS)
    )
)

PROVIDER_READ_ENTRA_GOVERNED_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V4_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V4_EXPECTED_PROVIDER_CATALOGS)
    )
)

PROVIDER_READ_ENTRA_PROCUREMENT_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V5_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V5_EXPECTED_PROVIDER_CATALOGS)
    )
)

PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V6_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V6_EXPECTED_PROVIDER_CATALOGS)
    )
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V7_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V7_EXPECTED_PROVIDER_CATALOGS)
    )
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V8_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V8_EXPECTED_PROVIDER_CATALOGS)
    )
)
PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_RESOURCE_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V9_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V9_EXPECTED_PROVIDER_CATALOGS)
    )
)
PROVIDER_READ_ENTRA_PROCUREMENT_BILLING_RECONCILIATION_CATALOG_CAPABILITIES = frozenset().union(
    *(
        _V10_EXPECTED_PROVIDER_CATALOGS[provider_id]
        for provider_id in sorted(_V10_EXPECTED_PROVIDER_CATALOGS)
    )
)

# The v11 profile expands only the two new read-only PSA entity capabilities.
# Existing v1-v10 profile names retain their ORIGINAL authorized capability sets.
PROVIDER_READ_AUTOTASK_COMPREHENSIVE_ENTITY_READ_CAPABILITIES = frozenset().union(
    *(_V11_EXPECTED_PROVIDER_CATALOGS[p] for p in sorted(_V11_EXPECTED_PROVIDER_CATALOGS))
)

# v1 remains byte-for-byte equivalent in authority: one IT Glue organization read and
# two Autotask reads.
_PRODUCTION_PROVIDER_CAPABILITIES = {
    IT_GLUE_PROVIDER: frozenset({DOCUMENTATION_ORGANIZATION_SEARCH}),
    AUTOTASK_PROVIDER: frozenset({SERVICE_COMPANY_READ, SERVICE_TICKET_SEARCH}),
}

_DOCUMENT_PROVIDER_CAPABILITIES = {
    IT_GLUE_PROVIDER: frozenset(
        {
            DOCUMENTATION_ORGANIZATION_SEARCH,
            DOCUMENTATION_DOCUMENT_SEARCH,
            DOCUMENTATION_DOCUMENT_READ,
        }
    ),
    AUTOTASK_PROVIDER: frozenset({SERVICE_COMPANY_READ, SERVICE_TICKET_SEARCH}),
}

_ACTIVATION_PROFILES = {
    PROVIDER_READ_PRODUCTION_PROFILE: (
        PROVIDER_READ_PRODUCTION_CAPABILITIES,
        _PRODUCTION_PROVIDER_CAPABILITIES,
        _V3_EXPECTED_PROVIDER_CATALOGS,
    ),
    PROVIDER_READ_DOCUMENT_PROFILE: (
        PROVIDER_READ_DOCUMENT_CAPABILITIES,
        _DOCUMENT_PROVIDER_CAPABILITIES,
        _V3_EXPECTED_PROVIDER_CATALOGS,
    ),
}


class ProviderReadActivationError(RuntimeError):
    """Raised when provider-read activation cannot prove its exact safety contract."""


@dataclass(frozen=True, slots=True)
class ProviderReadActivationState:
    profile: str
    enabled: bool
    provider_ids: tuple[str, ...]
    capability_names: tuple[str, ...]


def _normalized_profile(profile: str | None) -> str:
    return str(profile or "").strip().casefold()


def _governed_catalog_contract(
    expected_provider_catalogs: dict[str, frozenset[str]],
) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    """Derive the read surface from an explicitly trusted provider catalog set."""

    provider_capabilities = {
        provider_id: frozenset(expected_provider_catalogs[provider_id])
        for provider_id in sorted(expected_provider_catalogs)
    }
    approved_capabilities = frozenset().union(*provider_capabilities.values())
    return approved_capabilities, provider_capabilities


def _validate_exact_provider_read_contract(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    approved_capabilities: frozenset[str],
    provider_capabilities: dict[str, frozenset[str]],
    expected_provider_catalogs: dict[str, frozenset[str]] | None = None,
) -> None:
    """Prove the selected catalog and profile before any lifecycle mutation."""

    expected_catalogs = expected_provider_catalogs or _V3_EXPECTED_PROVIDER_CATALOGS

    if set(expected_catalogs) != set(provider_capabilities):
        raise ProviderReadActivationError("provider activation catalog identity drifted")

    approved_union = frozenset().union(*provider_capabilities.values())
    if approved_union != approved_capabilities:
        raise ProviderReadActivationError("production capability allowlist drifted")

    for provider_id, expected_catalog in expected_catalogs.items():
        provider = providers.get(provider_id)
        provider_approved_capabilities = provider_capabilities[provider_id]

        if not provider_approved_capabilities:
            raise ProviderReadActivationError(
                f"provider {provider_id!r} has no approved production capability"
            )
        if not provider_approved_capabilities.issubset(expected_catalog):
            raise ProviderReadActivationError(
                f"provider {provider_id!r} production allowlist exceeds its catalog"
            )
        if provider.provider_type is not ProviderType.EXTERNAL_CONNECTOR:
            raise ProviderReadActivationError(
                f"provider {provider_id!r} is not an external connector"
            )
        if provider.lifecycle_status is not ProviderLifecycle.PLANNED:
            raise ProviderReadActivationError(
                f"provider {provider_id!r} is not in the planned pre-activation state"
            )
        if provider.health_status is not ProviderHealth.UNKNOWN:
            raise ProviderReadActivationError(
                f"provider {provider_id!r} health changed before activation"
            )
        if provider.approval_status is not ProviderApproval.PILOT:
            raise ProviderReadActivationError(
                f"provider {provider_id!r} approval changed before activation"
            )
        if provider.execution_modes != frozenset({"deterministic"}):
            raise ProviderReadActivationError(
                f"provider {provider_id!r} exposes a non-deterministic execution mode"
            )
        if not expected_catalog.issubset(provider.capabilities):
            raise ProviderReadActivationError(
                f"provider {provider_id!r} is missing required profile capabilities"
            )

        dormant_capabilities = provider.capabilities - expected_catalog
        for dormant_name in sorted(dormant_capabilities):
            dormant = capabilities.get(capability_name=dormant_name, version="1.0")
            if dormant.lifecycle_status is not CapabilityLifecycle.PILOT:
                raise ProviderReadActivationError(
                    f"dormant capability {dormant_name!r} is not pilot before profile activation"
                )
            dormant_metadata = dormant.metadata
            if dormant_metadata.get("read_only", "").strip().casefold() != "true":
                raise ProviderReadActivationError(
                    f"dormant capability {dormant_name!r} is not explicitly read-only"
                )
        if provider.pricing_profile_id != "zero-cost-foundation":
            raise ProviderReadActivationError(
                f"provider {provider_id!r} no longer has the zero-cost profile"
            )

        for capability_name in sorted(expected_catalog):
            capability = capabilities.get(
                capability_name=capability_name,
                version="1.0",
            )
            metadata = capability.metadata

            if capability.lifecycle_status is not CapabilityLifecycle.PILOT:
                raise ProviderReadActivationError(
                    f"capability {capability_name!r} is not in the pilot pre-activation state"
                )
            if metadata.get("provider_neutral", "").strip().casefold() != "true":
                raise ProviderReadActivationError(
                    f"capability {capability_name!r} is not provider-neutral"
                )
            if metadata.get("read_only", "").strip().casefold() != "true":
                raise ProviderReadActivationError(
                    f"capability {capability_name!r} is not explicitly read-only"
                )
            if capability.permitted_execution_modes != frozenset({"deterministic"}):
                raise ProviderReadActivationError(
                    f"capability {capability_name!r} is not deterministic-only"
                )
            if capability.approval.required:
                raise ProviderReadActivationError(
                    f"capability {capability_name!r} unexpectedly requires per-call approval"
                )


def apply_provider_read_activation_profile(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    profile: str | None,
    attachment_document_facts_enabled: bool = False,
) -> ProviderReadActivationState:
    """Activate a proven governed provider-read surface or remain fail-closed."""

    normalized = _normalized_profile(profile)
    if not normalized:
        return ProviderReadActivationState(
            profile="",
            enabled=False,
            provider_ids=(),
            capability_names=(),
        )

    if normalized == PROVIDER_READ_GOVERNED_CATALOG_PROFILE:
        expected_catalogs = _V3_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_GOVERNED_CATALOG_PROFILE:
        expected_catalogs = _V4_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_CATALOG_PROFILE:
        expected_catalogs = _V5_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CATALOG_PROFILE:
        expected_catalogs = _V6_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_CATALOG_PROFILE:
        expected_catalogs = _V7_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_CATALOG_PROFILE:
        expected_catalogs = _V8_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_MAIL_CONTRACT_ATTACHMENT_RESOURCE_CATALOG_PROFILE:
        expected_catalogs = _V9_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized == PROVIDER_READ_ENTRA_PROCUREMENT_BILLING_RECONCILIATION_CATALOG_PROFILE:
        expected_catalogs = _V10_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    elif normalized in {
        PROVIDER_READ_AUTOTASK_COMPREHENSIVE_ENTITY_READ_PROFILE,
        DYNAMIC_READ_PROFILE,
    }:
        # Same two governed service.entity.search/read capabilities, not one
        # function per entity. v13 changes only the live provider-schema
        # candidate gate; it never grants new mutations or output disclosure.
        expected_catalogs = _V11_EXPECTED_PROVIDER_CATALOGS
        approved_capabilities, provider_capabilities = _governed_catalog_contract(
            expected_catalogs
        )
    else:
        profile_contract = _ACTIVATION_PROFILES.get(normalized)
        if profile_contract is None:
            raise ProviderReadActivationError(
                "unsupported provider-read activation profile"
            )
        approved_capabilities, provider_capabilities, expected_catalogs = profile_contract

    if attachment_document_facts_enabled:
        # Configuration is an opt-in, never an observe grant. Legacy catalog
        # profiles remain unchanged unless the validated intake policy opts in.
        graph = provider_capabilities.get(MICROSOFT_GRAPH_PROVIDER, frozenset())
        if "communication.mail.attachment.hash.read" not in graph:
            raise ProviderReadActivationError("document facts require an active mailbox profile")
        extra = frozenset({COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ})
        expected_catalogs = {**expected_catalogs, MICROSOFT_GRAPH_PROVIDER:
                             expected_catalogs[MICROSOFT_GRAPH_PROVIDER] | extra}
        provider_capabilities = {**provider_capabilities, MICROSOFT_GRAPH_PROVIDER: graph | extra}
        approved_capabilities = approved_capabilities | extra

    _validate_exact_provider_read_contract(
        capabilities=capabilities,
        providers=providers,
        approved_capabilities=approved_capabilities,
        provider_capabilities=provider_capabilities,
        expected_provider_catalogs=expected_catalogs,
    )

    activated_capabilities = tuple(sorted(approved_capabilities))
    activated_providers = tuple(sorted(provider_capabilities))

    # Registry state is in-memory and rebuilt on process start. All validation occurs
    # before these mutations, and provider availability is changed last.
    for capability_name in activated_capabilities:
        capabilities.set_lifecycle(
            capability_name=capability_name,
            version="1.0",
            lifecycle_status=CapabilityLifecycle.ACTIVE,
        )

    for provider_id in activated_providers:
        providers.set_approval(
            provider_id=provider_id,
            approval_status=ProviderApproval.APPROVED,
        )
        providers.set_health(
            provider_id=provider_id,
            health_status=ProviderHealth.HEALTHY,
        )
        providers.set_lifecycle(
            provider_id=provider_id,
            lifecycle_status=ProviderLifecycle.AVAILABLE,
        )

    return ProviderReadActivationState(
        profile=normalized,
        enabled=True,
        provider_ids=activated_providers,
        capability_names=activated_capabilities,
    )


def apply_provider_read_activation_from_env(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    attachment_document_facts_enabled: bool = False,
) -> ProviderReadActivationState:
    return apply_provider_read_activation_profile(
        capabilities=capabilities,
        providers=providers,
        profile=os.getenv(PROVIDER_READ_ACTIVATION_ENV, ""),
        attachment_document_facts_enabled=attachment_document_facts_enabled,
    )
