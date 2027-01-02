from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from connectors.autotask.connector import AutotaskConnector
from connectors.autotask.dynamic_schema_mutation import (
    require_complete_replacement, validate_live_generic_mutation,
)
from connectors.autotask.swagger_operation import is_query, resolve_swagger_operation
from connectors.autotask.impersonating_connector import TrustedPrincipalBindingResolver
from connectors.autotask.mutation_connector import (
    AUTOTASK_MUTATION_ENABLED_ENV,
    AutotaskMutationConnector,
    autotask_mutation_execution_enabled,
)
from connectors.autotask.procurement_mutation_connector import (
    AutotaskProcurementMutationConnector,
)
from connectors.core.connector_base import PreparedRequest
from connectors.core.contracts import (
    AuditSink, ConnectorAuthorizationError, ConnectorRequest, ConnectorResult, ConnectorTransportError, HttpTransport,
)
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService
from kernel.identity_authority import AuthorityGrant, PermissionMode
from kernel.owner_authorization_policy import read_policy as read_owner_policy
from .autotask_owner_group_policy import require_group_policy
from kernel.execution_providers import (
    ExecutionProvider, ExecutionProviderRegistryService, ProviderApproval,
    ProviderFeatures, ProviderHealth, ProviderLifecycle, ProviderLimits,
    ProviderStewardship, ProviderType,
)
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker, ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.provider_mutation_capability_catalog import (
    AUTOTASK_MUTATION_CAPABILITIES,
    SERVICE_ENTITY_MUTATE,
    SERVICE_VENDOR_CREATE, SERVICE_PRODUCT_CREATE, SERVICE_PRODUCT_UPDATE,
    SERVICE_PRODUCT_VENDOR_CREATE, SERVICE_PRODUCT_VENDOR_UPDATE,
    SERVICE_SERVICE_CREATE, SERVICE_SERVICE_UPDATE,
    SERVICE_SERVICE_BUNDLE_CREATE, SERVICE_SERVICE_BUNDLE_UPDATE,
    SERVICE_SERVICE_BUNDLE_MEMBERSHIP_CREATE, SERVICE_SERVICE_BUNDLE_MEMBERSHIP_DELETE,
    SERVICE_OPPORTUNITY_CREATE, SERVICE_QUOTE_LOCATION_CREATE,
    SERVICE_QUOTE_CREATE, SERVICE_QUOTE_ITEM_CREATE,
    SERVICE_PURCHASE_ORDER_CREATE, SERVICE_PURCHASE_ORDER_UPDATE,
    SERVICE_PURCHASE_ORDER_ITEM_CREATE, SERVICE_PURCHASE_ORDER_ITEM_UPDATE,
    SERVICE_PURCHASE_ORDER_RECEIVE,
    SERVICE_TICKET_CHARGE_CREATE, SERVICE_TICKET_CHARGE_UPDATE,
    autotask_mutation_capability_definitions,
    owner_generic_mutation_capability_definition,
)
from orchestrator.service import CapabilityInvoker, ProviderOutcomeIndeterminate

# Catalog execution identity is deployment configuration, never caller input.
AUTOTASK_CATALOG_AUTH_MODE_ENV = "JASON_AUTOTASK_CATALOG_AUTH_MODE"
CATALOG_MUTATION_OPERATIONS = frozenset({
    "autotask.service.create", "autotask.service.update",
    "autotask.service.bundle.create", "autotask.service.bundle.update",
    "autotask.service.bundle.membership.create",
    "autotask.service.bundle.membership.delete",
})


def catalog_authorization_mode(operation: str) -> str:
    if operation not in CATALOG_MUTATION_OPERATIONS:
        return "impersonated"
    mode = os.getenv(AUTOTASK_CATALOG_AUTH_MODE_ENV, "impersonated").strip().casefold()
    if mode not in {"impersonated", "jason_managed"}:
        raise PermissionError("AUTOTASK_CATALOG_AUTH_MODE_INVALID")
    return mode


# A single provider-operation capability, not one registered capability per entity.
# It remains inactive unless an independently reviewed release selects its exact
# profile. The existing Owner approval/authority and release machinery applies.
OWNER_GENERIC_CAPABILITY = SERVICE_ENTITY_MUTATE
OWNER_GENERIC_PROVIDER_OPERATION = "autotask.entity.mutate"
OWNER_GENERIC_PROFILE_ENV = "JASON_AUTOTASK_OWNER_GENERIC_PROFILE"
OWNER_GENERIC_PROFILE = "owner-generic-api-v1"


class AutotaskReadbackPending(ProviderOutcomeIndeterminate):
    """Keep the original execution claim until the accepted write is proven."""
    error_code = "AUTOTASK_ACCEPTED_READBACK_PENDING"


def owner_generic_enabled() -> bool:
    return (
        os.getenv(OWNER_GENERIC_PROFILE_ENV, "").strip() == OWNER_GENERIC_PROFILE
        and autotask_mutation_execution_enabled()
    )


def verify_aot_owner_group_member(*, reader, policy, user_oid: str) -> None:
    """Require the exact live AOT security group and direct active membership."""
    if reader is None or not policy.owner_group_oid:
        raise PermissionError("AUTOTASK_OWNER_GROUP_READER_UNAVAILABLE")
    group = reader.read_group(
        tenant_id=policy.tenant, group_id=policy.owner_group_oid,
    )
    if (not isinstance(group, Mapping)
            or group.get("id") != policy.owner_group_oid
            or group.get("displayName") != policy.owner_group_name
            or group.get("securityEnabled") is not True
            or group.get("mailEnabled") is not False
            or group.get("isAssignableToRole") is not False
            or group.get("onPremisesSyncEnabled") is True
            or group.get("groupTypes") != []):
        raise PermissionError("AUTOTASK_OWNER_GROUP_ENTITY_NOT_VERIFIED")
    user = reader.read_user(
        tenant_id=policy.tenant, user_id=user_oid,
    )
    if (not isinstance(user, Mapping)
            or user.get("id") != user_oid
            or user.get("accountEnabled") is not True
            or reader.is_member(
                tenant_id=policy.tenant, group_id=policy.owner_group_oid,
                user_id=user_oid,
            ) is not True):
        raise PermissionError("AUTOTASK_OWNER_GROUP_MEMBERSHIP_DENIED")


@dataclass(frozen=True, slots=True)
class AutotaskOwnerGroupSubjectResolver:
    """Fresh Graph membership proof for every initial and resumed JKD-001 check.

    Only one explicitly approved Autotask capability is eligible. A signed
    Teams continuation re-evaluates the same user's current membership; an
    expired, deleted, or revoked group membership never survives as a grant.
    """
    reader: Any
    bindings: Any

    def subjects_for(self, *, request, identity) -> tuple[str, ...]:
        if request.capability != OWNER_GENERIC_CAPABILITY:
            return ()
        owner = read_owner_policy()
        if request.principal_id == owner.owner_principal:
            return ()
        policy = require_group_policy(owner)
        if (request.organization_id != policy.organization
                or request.client_id is not None
                or request.authentication_assurance != "entra-oauth-bearer"
                or identity.identity_type != "human"
                or identity.status != "active"
                or identity.organization_id != policy.organization
                or identity.identity_id != request.principal_id
                or not request.principal_id.startswith("person-entra-")):
            raise PermissionError("AUTOTASK_OWNER_GROUP_AUTHORITY_IDENTITY_INVALID")
        raw_oid = request.principal_id[len("person-entra-"):]
        try:
            user_oid = str(UUID(hex=raw_oid))
        except (ValueError, TypeError, AttributeError) as exc:
            raise PermissionError("AUTOTASK_OWNER_GROUP_PRINCIPAL_INVALID") from exc
        if (raw_oid != UUID(user_oid).hex
                or user_oid in {owner.owner_oid, owner.microsoft_admin_oid}):
            raise PermissionError("AUTOTASK_OWNER_GROUP_PRINCIPAL_EXCLUDED")
        binding = self.bindings.find(
            microsoft_tenant_id=policy.tenant, microsoft_object_id=user_oid,
        ) if self.bindings is not None else None
        if (binding is None or binding.status != "active"
                or binding.client_id is not None
                or binding.jason_identity_id != request.principal_id):
            raise PermissionError("AUTOTASK_OWNER_GROUP_BOUND_IDENTITY_REQUIRED")
        verify_aot_owner_group_member(
            reader=self.reader, policy=policy, user_oid=user_oid,
        )
        return ("group:entra:" + policy.owner_group_oid,)


def ensure_owner_group_autotask_authority(identity_authority, *, enabled: bool) -> bool:
    """Activate only the canonical Owner and installed AOT Owner-group grant.

    Called by the existing composition only under an explicitly enabled
    generic API profile and after Root's immutable Owner policy is deployed.
    No per-member grants, standing approvals or provider permissions created.
    """
    if not enabled:
        return False
    owner = read_owner_policy()
    policy = require_group_policy(owner)
    subjects = (
        ("owner", owner.owner_principal),
        ("group", "group:entra:" + policy.owner_group_oid),
    )
    records = [
        AuthorityGrant(
            grant_id="grant-autotask-generic-owner-v1-" + kind,
            subject_id=subject,
            capability=OWNER_GENERIC_CAPABILITY,
            organization_id=policy.organization,
            client_id=None,
            permission=PermissionMode.EXECUTE,
            approval_required=True,
        )
        for kind, subject in subjects
    ]
    # Fail closed on existing contradictory records; avoid half-enrollment.
    for record in records:
        existing = identity_authority.grants.get(record.grant_id)
        if existing is not None and existing != record:
            raise PermissionError("AUTOTASK_OWNER_GROUP_AUTHORITY_GRANT_DRIFT")
    changed = False
    for record in records:
        if identity_authority.grants.get(record.grant_id) is None:
            identity_authority.grants.put(record)
            changed = True
    return changed


AUTOTASK_PROCUREMENT_PROVIDER = "autotask_procurement"
AUTOTASK_PROCUREMENT_PROFILE_ENV = "JASON_AUTOTASK_PROCUREMENT_MCP_PROFILE"
AUTOTASK_PROCUREMENT_PROFILE = "owner-procurement-v1"
PROCUREMENT_WORKER_ID = "jason-procurement-worker"
PROCUREMENT_POLICY_ID = "aot-procurement-delegated-spend-v1"

PROCUREMENT_CAPABILITIES = frozenset({
    SERVICE_VENDOR_CREATE, SERVICE_PRODUCT_CREATE, SERVICE_PRODUCT_UPDATE,
    SERVICE_PRODUCT_VENDOR_CREATE, SERVICE_PRODUCT_VENDOR_UPDATE,
    SERVICE_SERVICE_CREATE, SERVICE_SERVICE_UPDATE,
    SERVICE_SERVICE_BUNDLE_CREATE, SERVICE_SERVICE_BUNDLE_UPDATE,
    SERVICE_SERVICE_BUNDLE_MEMBERSHIP_CREATE, SERVICE_SERVICE_BUNDLE_MEMBERSHIP_DELETE,
    SERVICE_OPPORTUNITY_CREATE, SERVICE_QUOTE_LOCATION_CREATE,
    SERVICE_QUOTE_CREATE, SERVICE_QUOTE_ITEM_CREATE,
    SERVICE_PURCHASE_ORDER_CREATE, SERVICE_PURCHASE_ORDER_UPDATE,
    SERVICE_PURCHASE_ORDER_ITEM_CREATE, SERVICE_PURCHASE_ORDER_ITEM_UPDATE,
    SERVICE_PURCHASE_ORDER_RECEIVE,
    SERVICE_TICKET_CHARGE_CREATE, SERVICE_TICKET_CHARGE_UPDATE,
})

PROVIDER_MAP = {
    (AUTOTASK_PROCUREMENT_PROVIDER, OWNER_GENERIC_CAPABILITY): OWNER_GENERIC_PROVIDER_OPERATION,
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_VENDOR_CREATE): "autotask.vendor.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PRODUCT_CREATE): "autotask.product.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PRODUCT_UPDATE): "autotask.product.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PRODUCT_VENDOR_CREATE): "autotask.product.vendor.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PRODUCT_VENDOR_UPDATE): "autotask.product.vendor.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_CREATE): "autotask.service.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_UPDATE): "autotask.service.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_BUNDLE_CREATE): "autotask.service.bundle.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_BUNDLE_UPDATE): "autotask.service.bundle.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_BUNDLE_MEMBERSHIP_CREATE): "autotask.service.bundle.membership.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_SERVICE_BUNDLE_MEMBERSHIP_DELETE): "autotask.service.bundle.membership.delete",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_OPPORTUNITY_CREATE): "autotask.opportunity.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_QUOTE_LOCATION_CREATE): "autotask.quote.location.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_QUOTE_CREATE): "autotask.quote.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_QUOTE_ITEM_CREATE): "autotask.quote.item.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PURCHASE_ORDER_CREATE): "autotask.purchase.order.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PURCHASE_ORDER_UPDATE): "autotask.purchase.order.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PURCHASE_ORDER_ITEM_CREATE): "autotask.purchase.order.item.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PURCHASE_ORDER_ITEM_UPDATE): "autotask.purchase.order.item.update",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_PURCHASE_ORDER_RECEIVE): "autotask.purchase.order.item.receiving.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_TICKET_CHARGE_CREATE): "autotask.ticket.charge.create",
    (AUTOTASK_PROCUREMENT_PROVIDER, SERVICE_TICKET_CHARGE_UPDATE): "autotask.ticket.charge.update",
}
PROVIDER_ENTITY = {
    "autotask.vendor.create": "Companies",
    "autotask.product.create": "Products",
    "autotask.product.update": "Products",
    "autotask.product.vendor.create": "ProductVendors",
    "autotask.product.vendor.update": "ProductVendors",
    "autotask.service.create": "Services",
    "autotask.service.update": "Services",
    "autotask.service.bundle.create": "ServiceBundles",
    "autotask.service.bundle.update": "ServiceBundles",
    "autotask.service.bundle.membership.create": "ServiceBundleServices",
    "autotask.service.bundle.membership.delete": "ServiceBundleServices",
    "autotask.opportunity.create": "Opportunities",
    "autotask.quote.location.create": "QuoteLocations",
    "autotask.quote.create": "Quotes",
    "autotask.quote.item.create": "QuoteItems",
    "autotask.purchase.order.create": "PurchaseOrders",
    "autotask.purchase.order.update": "PurchaseOrders",
    "autotask.purchase.order.item.create": "PurchaseOrderItems",
    "autotask.purchase.order.item.update": "PurchaseOrderItems",
    "autotask.purchase.order.item.receiving.create": "PurchaseOrderItemReceiving",
    "autotask.ticket.charge.create": "TicketCharges",
    "autotask.ticket.charge.update": "TicketCharges",
}

class ProcurementActivationError(RuntimeError):
    pass

@dataclass(frozen=True, slots=True)
class ProcurementActivationState:
    profile: str
    enabled: bool
    provider_ids: tuple[str, ...]
    capability_names: tuple[str, ...]

def _enabled() -> bool:
    return (
        os.getenv(AUTOTASK_PROCUREMENT_PROFILE_ENV, "").strip().casefold()
        == AUTOTASK_PROCUREMENT_PROFILE
        and os.getenv(AUTOTASK_MUTATION_ENABLED_ENV, "").strip().casefold() == "true"
    )

def _definitions(now: datetime):
    wanted = {
        d.capability_name: d
        for d in autotask_mutation_capability_definitions(now=now)
        if d.capability_name in PROCUREMENT_CAPABILITIES
    }
    if set(wanted) != set(PROCUREMENT_CAPABILITIES):
        raise ProcurementActivationError("procurement capability catalog incomplete")
    result = []
    for name in sorted(wanted):
        base = wanted[name]
        metadata = dict(base.metadata)
        metadata.update({
            "activation_state": "procurement_mcp_source_only_not_activated",
            "mcp_action_enabled": "true",
            "mcp_tool_name": "execute_governed_capability",
            "conversation_authenticated_imperative_is_approval": "true",
            "pilot_scope": "aot_owner_procurement",
            "provider_credential": "autotask.write",
        })
        result.append(replace(base, client_isolation_required=False, metadata=metadata))
    return tuple(result)

def _generic_definition(now: datetime):
    definition = owner_generic_mutation_capability_definition(now=now)
    metadata = dict(definition.metadata)
    metadata.update({
        "mcp_action_enabled": "true",
        "mcp_tool_name": "execute_governed_capability",
        "activation_state": "owner_generic_source_only_not_activated",
        "pilot_scope": "canonical_owner_only_group_membership_pending",
        "provider_credential": "autotask.write",
    })
    return replace(definition, client_isolation_required=False, metadata=metadata)


def _provider(now: datetime) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=AUTOTASK_PROCUREMENT_PROVIDER,
        display_name="Autotask Governed Procurement",
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=(
            PROCUREMENT_CAPABILITIES | (
                frozenset({OWNER_GENERIC_CAPABILITY}) if owner_generic_enabled()
                else frozenset()
            )
        ),
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(
            maximum_concurrent_executions=1,
            maximum_requests_per_minute=10,
            maximum_execution_seconds=60,
        ),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification="Govern approved AOT catalog and procurement mutations.",
            review_interval_days=30,
            last_reviewed_at=now,
            retirement_criteria=("Provider authorization cannot be proven.",),
            vendor_change_sources=("Autotask REST API documentation",),
            operational_owner="AOT IT Operations",
            approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "connector_id": "autotask",
            "write_capability": "true",
            "provider_native_impersonation_required": "operation_specific",
            "catalog_execution_auth_mode_env": AUTOTASK_CATALOG_AUTH_MODE_ENV,
            "activation_state": "procurement_mcp_source_only_not_activated",
        },
    )
@dataclass(frozen=True, slots=True)
class _PreparedAutotaskProcurement:
    request: ConnectorRequest
    entity: str
    resource_id: int | None
    prepared: PreparedRequest


class AutotaskProductionProcurementConnector(AutotaskProcurementMutationConnector):
    # Generic mutations cannot be discovered/used unless the governed registry
    # independently activates OWNER_GENERIC_CAPABILITY with an Owner grant.
    capabilities = AutotaskProcurementMutationConnector.capabilities | frozenset({
        OWNER_GENERIC_PROVIDER_OPERATION,
    })
    logical_secret = "autotask.write"

    def _prepare_execution_identity(
        self, request: ConnectorRequest, credentials: Mapping[str, str], *, mode: str,
    ) -> PreparedRequest:
        if mode == "jason_managed":
            if request.context.capability not in CATALOG_MUTATION_OPERATIONS:
                raise PermissionError("AUTOTASK_CATALOG_OPERATION_REQUIRED")
            # Jason authority and exact-action approval remain upstream. Provider
            # preflight now checks the dedicated API account's own permissions.
            prepared = AutotaskConnector.prepare_request(self, request, credentials)
            self._preflight_requester_access(
                prepared=prepared, headers=prepared.headers,
                operation=request.context.capability,
            )
            return prepared
        return AutotaskMutationConnector.prepare_request(self, request, credentials)

    @staticmethod
    def _catalog_identity_parameters(operation: str, prepared: PreparedRequest) -> dict[str, str]:
        if operation not in CATALOG_MUTATION_OPERATIONS:
            return {}
        resource_id = prepared.headers.get("ImpersonationResourceId", "")
        return {
            "execution_auth_mode": "impersonated" if resource_id else "jason_managed",
            "execution_account": prepared.headers["UserName"],
            "impersonation_resource_id": resource_id,
        }

    def _trusted_email(self, request: ConnectorRequest) -> str | None:
        if request.context.principal_id != PROCUREMENT_WORKER_ID:
            return super()._trusted_email(request)
        attributes = dict(request.context.principal_attributes)
        if attributes.get("workload") != PROCUREMENT_WORKER_ID:
            return None
        if PROCUREMENT_POLICY_ID not in request.context.policy_ids:
            return None
        if not attributes.get("procurement_submission_id") or not attributes.get("procurement_digest"):
            return None
        submitted_by = str(attributes.get("submitted_by") or "").strip()
        submitted_email = str(attributes.get("submitted_email") or "").strip().casefold()
        submitted_object_id = str(attributes.get("submitted_microsoft_object_id") or "").strip().casefold()
        if not submitted_by or submitted_by == PROCUREMENT_WORKER_ID:
            return None
        if not submitted_email or not submitted_object_id or self._bindings is None:
            return None
        binding = self._bindings.find_active_by_jason_identity(jason_identity_id=submitted_by)
        if binding is None:
            return None
        bound_object_id = str(getattr(binding, "microsoft_object_id", "") or "").strip().casefold()
        if not bound_object_id or bound_object_id != submitted_object_id:
            return None
        bound_email = str(getattr(binding, "email_address", "") or "").strip().casefold()
        if bound_email and bound_email != submitted_email:
            return None
        return submitted_email

    def _resolve_active_submitter_resource_id(
        self,
        *,
        prepared: PreparedRequest,
        email: str,
    ) -> int:
        parts = urlsplit(prepared.url)
        if not parts.scheme or not parts.netloc:
            raise ValueError("AUTOTASK_PROCUREMENT_RESOURCE_LOOKUP_URL_INVALID")
        api_prefix = parts.path.split("/V1.0/", 1)[0].rstrip("/")
        search = json.dumps(
            {
                "MaxRecords": 2,
                "filter": [
                    {"op": "eq", "field": "email", "value": email},
                ],
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        payload = self._transport.request(
            method="GET",
            url=f"{parts.scheme}://{parts.netloc}{api_prefix}/V1.0/Resources/query",
            headers=prepared.headers,
            params={"search": search},
            json=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        raw_items = payload.get("items") if isinstance(payload, Mapping) else None
        if not isinstance(raw_items, list):
            raise PermissionError("AUTOTASK_PROCUREMENT_OWNER_LOOKUP_INVALID")
        matches = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("email") or "").strip().casefold() != email:
                continue
            if item.get("isActive") is False or item.get("isActive") == 0:
                continue
            try:
                resource_id = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            if resource_id > 0:
                matches.append(resource_id)
        unique = sorted(set(matches))
        if len(unique) != 1:
            raise PermissionError("AUTOTASK_PROCUREMENT_OWNER_RESOURCE_NOT_UNIQUE")
        return unique[0]

    @staticmethod
    def _id(data: Mapping[str, Any]) -> int:
        for key in ("itemId", "itemID", "id"):
            raw = data.get(key)
            if raw is not None and not isinstance(raw, bool) and str(raw).isdigit() and int(raw) > 0:
                return int(raw)
        item = data.get("item")
        if isinstance(item, Mapping):
            raw = item.get("id")
            if raw is not None and not isinstance(raw, bool) and str(raw).isdigit() and int(raw) > 0:
                return int(raw)
        raise ValueError("AUTOTASK_PROCUREMENT_DURABLE_ID_MISSING")

    def _readback(
        self,
        prepared: PreparedRequest,
        entity: str,
        resource_id: int,
    ) -> Mapping[str, Any]:
        parts = urlsplit(prepared.url)
        if not parts.scheme or not parts.netloc:
            raise ValueError("AUTOTASK_PROCUREMENT_READBACK_URL_INVALID")
        api_prefix = parts.path.split("/V1.0/", 1)[0].rstrip("/")
        readback_url = (
            f"{parts.scheme}://{parts.netloc}{api_prefix}/V1.0/{entity}/{resource_id}"
        )
        observed = self._transport.request(
            method="GET",
            url=readback_url,
            headers=prepared.headers,
            params=None,
            json=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(observed, Mapping):
            raise ValueError("AUTOTASK_PROCUREMENT_READBACK_INVALID")
        item = observed.get("item")
        return item if isinstance(item, Mapping) else observed

    def _membership_rows(
        self, prepared: PreparedRequest, bundle_id: int
    ) -> list[Mapping[str, Any]]:
        """Read the bounded complete native child set before changing one link."""
        parts = urlsplit(prepared.url)
        root = parts.path.split("/V1.0/", 1)[0].rstrip("/")
        query = {"filter": [{"op": "eq", "field": "serviceBundleID", "value": bundle_id}]}
        result = self._transport.request(
            method="GET",
            url=f"{parts.scheme}://{parts.netloc}{root}/V1.0/ServiceBundleServices/query",
            headers=prepared.headers,
            params={"search": json.dumps(query, sort_keys=True)},
            json=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(result, Mapping) or not isinstance(result.get("items"), list):
            raise PermissionError("AUTOTASK_BUNDLE_LINK_QUERY_INCOMPLETE")
        rows = result["items"]
        page = result.get("pageDetails")
        if (not isinstance(page, Mapping)
                or bool(page.get("nextPageUrl"))
                or len(rows) >= 100
                or any(not isinstance(x, Mapping) for x in rows)
                or any(int(x.get("serviceBundleID", 0)) != bundle_id for x in rows)):
            raise PermissionError("AUTOTASK_BUNDLE_LINK_QUERY_INCOMPLETE")
        return rows

    def _membership_preflight(
        self,
        prepared: PreparedRequest,
        payload: Mapping[str, Any],
        operation: str,
    ) -> dict[str, Any]:
        """Bind exact parent, child and current links to the approval plan."""
        bundle_id = int(payload["serviceBundleID"])
        service_id = int(payload["serviceID"])
        bundle = self._readback(prepared, "ServiceBundles", bundle_id)
        if int(bundle.get("id", 0)) != bundle_id or bundle.get("unitPrice") is None:
            raise PermissionError("AUTOTASK_BUNDLE_PARENT_UNVERIFIED")
        service = self._readback(prepared, "Services", service_id)
        if int(service.get("id", 0)) != service_id:
            raise PermissionError("AUTOTASK_BUNDLE_COMPONENT_UNVERIFIED")
        if operation.endswith(".create") and service.get("isActive") is not True:
            raise PermissionError("AUTOTASK_BUNDLE_COMPONENT_NOT_ACTIVE")
        rows = self._membership_rows(prepared, bundle_id)
        matches = [x for x in rows if int(x.get("serviceID", 0)) == service_id]
        if operation.endswith(".create") and matches:
            raise PermissionError("AUTOTASK_BUNDLE_DUPLICATE_COMPONENT")
        if operation.endswith(".delete"):
            exact = [x for x in matches if int(x.get("id", 0)) == int(payload["id"])]
            if len(exact) != 1:
                raise PermissionError("AUTOTASK_BUNDLE_LINK_ID_MISMATCH")
            if len(rows) <= 1:
                raise PermissionError("AUTOTASK_BUNDLE_LAST_COMPONENT_DELETE_DENIED")
        return {
            "bundleID": bundle_id,
            "serviceID": service_id,
            "unitPrice": str(bundle["unitPrice"]),
            "parentLastModified": bundle.get("lastModifiedDate"),
            "existingLinkIDs": sorted(int(x["id"]) for x in rows),
        }

    def _normalized_request(self, request: ConnectorRequest) -> ConnectorRequest:
        if request.context.capability not in self.capabilities:
            raise ConnectorAuthorizationError(
                "Capability is not registered for procurement mutation."
            )
        payload = self._validated_payload(
            request.context.capability,
            request.arguments.get("payload"),
        )
        arguments = {**dict(request.arguments), "payload": payload}
        if request.context.capability == "autotask.service.bundle.membership.delete":
            arguments["membership_id"] = payload["id"]
        if request.context.capability == "autotask.quote.item.create":
            raw_quote_id = request.arguments.get("quoteID") or request.arguments.get("quote_id")
            if isinstance(raw_quote_id, bool) or not str(raw_quote_id or "").isdigit() or int(raw_quote_id) < 1:
                raise ValueError("quote item create requires positive quoteID route selector")
            arguments["quoteID"] = int(raw_quote_id)
        if request.context.capability == "autotask.ticket.charge.update":
            raw_ticket_id = request.arguments.get("ticketID") or request.arguments.get("ticket_id")
            if (
                isinstance(raw_ticket_id, bool)
                or not str(raw_ticket_id or "").isdigit()
                or int(raw_ticket_id) < 1
            ):
                raise ValueError(
                    "ticket charge update requires positive ticketID route selector"
                )
            arguments["ticketID"] = int(raw_ticket_id)
        return ConnectorRequest(context=request.context, arguments=arguments)

    def _generic_metadata(self, prepared: PreparedRequest, entity: str, payload=None):
        root = self._api_root(prepared)
        def get(suffix: str):
            response = self._transport.request(
                method="GET", url=f"{root}/V1.0/{entity}/{suffix}",
                headers=prepared.headers, params=None, json=None,
                timeout_seconds=prepared.timeout_seconds,
            )
            if not isinstance(response, Mapping):
                raise PermissionError("AUTOTASK_GENERIC_METADATA_UNVERIFIED")
            return response
        return (
            get("entityInformation"),
            get("entityInformation/fields"),
            get("entityInformation/userDefinedFields")
                if isinstance(payload, Mapping) and "userDefinedFields" in payload
                else None,
        )

    def _swagger_document(self, prepared: PreparedRequest) -> Mapping[str, Any]:
        """Retrieve exact vendor route contract from the account's discovered zone."""
        root = self._api_root(prepared)
        host = urlsplit(root)
        if (host.scheme != "https" or not host.hostname
                or not host.hostname.casefold().endswith(".autotask.net")
                or host.username or host.password or host.port is not None
                or host.query or host.fragment):
            raise PermissionError("AUTOTASK_SWAGGER_VENDOR_ZONE_REQUIRED")
        contract = self._transport.request(
            method="GET", url=f"{root}/swagger/docs/v1",
            headers={"Accept": "application/json"}, params=None, json=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(contract, Mapping):
            raise PermissionError("AUTOTASK_SWAGGER_PROVIDER_SCHEMA_UNAVAILABLE")
        return contract

    @staticmethod
    def _swagger_identity_probe(request: ConnectorRequest) -> ConnectorRequest:
        return ConnectorRequest(
            context=replace(request.context, capability="autotask.entity.describe"),
            arguments={"entity": "Tickets"},
        )

    def _prepare_swagger_execution(self, request: ConnectorRequest) -> ProviderPreparedExecution:
        if request.context.mode != "execute" or not owner_generic_enabled():
            raise PermissionError("AUTOTASK_OWNER_GENERIC_PROFILE_NOT_ACTIVATED")
        if (request.context.principal_id == PROCUREMENT_WORKER_ID
                or request.context.requester_kind != "human"
                or request.context.client_id is not None):
            raise PermissionError("AUTOTASK_OWNER_GENERIC_HUMAN_AUTHORITY_REQUIRED")
        credentials = self._secrets.resolve(self.logical_secret, request.context)
        base = AutotaskConnector.prepare_request(
            self, self._swagger_identity_probe(request), credentials,
        )
        root = self._api_root(base)
        contract = self._swagger_document(base)
        selected = resolve_swagger_operation(
            spec=contract, api_url=root, arguments=request.arguments,
        )
        prepared = PreparedRequest(
            method=selected.method, url=f"{root}{selected.path}",
            headers=base.headers, params=selected.query or None,
            json=selected.body, timeout_seconds=base.timeout_seconds,
            audit_operation=selected.path,
        )
        target = (selected.path_args.get("id") or
                  (selected.body or {}).get("id"))
        if isinstance(target, bool) or (
            type(target) is int and target <= 0
        ):
            raise ValueError("AUTOTASK_SWAGGER_TARGET_INVALID")
        return ProviderPreparedExecution(
            provider_capability=OWNER_GENERIC_PROVIDER_OPERATION,
            action_method=selected.method,
            resource_type=f"autotask_swagger_{selected.tag or 'operation'}",
            resource_identifier=str(target) if target is not None else None,
            normalized_path=selected.path,
            payload=dict(selected.body or {}),
            parameters={
                "operation_id": selected.operation_id,
                "template": selected.template,
                "path_arguments": selected.path_args,
                "query_arguments": selected.query,
                "swagger_signature": selected.signature,
                "execution_auth_mode": "jason_managed",
                "execution_account": prepared.headers["UserName"],
            },
            symbolic_resolutions={},
            opaque=_PreparedAutotaskProcurement(
                request=request, entity=selected.tag or "Swagger",
                resource_id=int(target) if isinstance(target, int) else None,
                prepared=prepared,
            ),
        )

    def _owner_call(self, request, prepared, *, entity, operation, verify=None):
        """Keep one consumed claim when a write may have taken effect."""
        self._audit_mutation_event("connector.mutation.requested", request)
        try:
            response = self._transport.request(
                method=prepared.method, url=prepared.url,
                headers=prepared.headers, params=prepared.params,
                json=prepared.json, timeout_seconds=prepared.timeout_seconds,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            if verify is not None and not (
                isinstance(status, int) and 400 <= status < 500 and status != 408
            ):
                raise ProviderOutcomeIndeterminate("Autotask write outcome unknown") from exc
            self._audit_mutation_event("connector.mutation.failed", request,
                                       error_type=type(exc).__name__)
            raise
        if response is None:
            response = {}
        if verify is None:
            if not isinstance(response, (Mapping, list)):
                raise ValueError("AUTOTASK_SWAGGER_PROVIDER_RESULT_INVALID")
            proof = {"readbackVerified": True, "verificationKind": "provider_read"}
            page = response.get("pageDetails") if isinstance(response, Mapping) else None
            if isinstance(page, Mapping) and page.get("nextPageUrl"):
                # Keep the original response intact. Only expose a reusable
                # cursor for a continuation of this same vendor query.
                original, nxt = urlsplit(prepared.url), urlsplit(page["nextPageUrl"])
                path = original.path.removesuffix("/next") + "/next"
                cursor = parse_qs(nxt.query).get("paging", ())
                if (nxt.scheme == original.scheme and nxt.netloc == original.netloc
                        and nxt.path.casefold() == path.casefold() and len(cursor) == 1):
                    proof["nextPage"] = cursor[0]
            self._audit_mutation_event("connector.mutation.completed", request)
        else:
            try:
                if not isinstance(response, Mapping):
                    raise ValueError("AUTOTASK_OWNER_INVALID_WRITE_RESPONSE")
                receipt = {"provider": self.provider_name, "capability": request.context.capability}
                if any(response.get(k) is not None for k in ("itemId", "itemID", "id")):
                    receipt["resourceId"] = self._id(response)
                self._audit.record("connector.mutation.accepted", request.context, receipt)
                proof = verify(response)
                if proof.get("readbackVerified") is not True:
                    raise ValueError("AUTOTASK_OWNER_READBACK_UNCONFIRMED")
                proof["verificationKind"] = "provider_write_verified"
                self._audit_mutation_event("connector.mutation.completed", request)
            except Exception as exc:
                raise AutotaskReadbackPending("Autotask accepted, verification pending") from exc
        proof.update(entity=entity, operation=operation, providerAccepted=True)
        return ConnectorResult(
            capability=OWNER_GENERIC_PROVIDER_OPERATION, provider=self.provider_name,
            data={"providerResponse": response, "jasonVerification": proof},
        )

    @staticmethod
    def _verify_fields(observed, body, target):
        if target is not None and (type(observed.get("id")) is not int or observed["id"] != target):
            raise ValueError("AUTOTASK_GENERIC_READBACK_ID_MISMATCH")
        checked = []
        for field, expected in body.items():
            if field == "id":
                continue
            if field not in observed:
                raise ValueError("AUTOTASK_GENERIC_READBACK_FIELD_MISSING")
            actual = observed[field]
            if field == "userDefinedFields" and isinstance(expected, list):
                by_name = {item["name"]: item["value"] for item in actual}
                if len(by_name) != len(actual) or not expected or any(
                    item["name"] not in by_name or by_name[item["name"]] != item["value"]
                    or isinstance(by_name[item["name"]], bool) != isinstance(item["value"], bool)
                    for item in expected
                ):
                    raise ValueError("AUTOTASK_GENERIC_UDF_READBACK_MISMATCH")
            elif actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
                raise ValueError("AUTOTASK_GENERIC_READBACK_FIELD_MISMATCH")
            checked.append(field)
        return {"readbackVerified": bool(checked), "resourceId": target,
                "fieldsVerified": checked, "fieldsNotVerified": []}

    @staticmethod
    def _verify_deleted(read, target):
        try:
            read()
        except ConnectorTransportError as exc:
            if exc.status_code == 404:
                return {"readbackVerified": True, "resourceId": target,
                        "reason": "target_absent_after_delete"}
            raise
        raise ValueError("AUTOTASK_GENERIC_DELETE_READBACK_STILL_PRESENT")

    def _swagger_item(self, contract, prepared, selected, target):
        """Use a documented item GET, retaining the complete parent path."""
        paths = contract["paths"]
        template, path = selected.template, selected.path
        if selected.member_field:
            levels = 2 if selected.method == "DELETE" else 1
            template, path = template.rsplit("/", levels)[0], path.rsplit("/", levels)[0]
        child = template.rstrip("/") + "/{id}"
        if ("id" not in selected.path_args and type(target) is int and target > 0
                and "get" in paths.get(child, {})):
            template, path = child, path.rstrip("/") + "/" + str(target)
        if not is_query("get", paths.get(template, {}).get("get", {})):
            raise PermissionError("AUTOTASK_NO_DOCUMENTED_EXACT_READ_ROUTE")
        observed = self._transport.request(
            method="GET", url=self._api_root(prepared) + path,
            headers=prepared.headers, params=None, json=None,
            timeout_seconds=prepared.timeout_seconds,
        )
        if not isinstance(observed, Mapping) or "items" in observed:
            raise ValueError("AUTOTASK_EXPECTED_ONE_ITEM")
        item = observed.get("item", observed)
        if not isinstance(item, Mapping):
            raise ValueError("AUTOTASK_EXPECTED_ONE_ITEM")
        return item

    def _change_members(self, request, prepared, contract, selected, target):
        """Verify the complete before/after membership under the same parent."""
        field = selected.member_field

        def ids(values):
            if (not isinstance(values, list) or any(type(i) is not int or i < 1 for i in values)
                    or len(values) != len(set(values))):
                raise ValueError("AUTOTASK_INVALID_MEMBER_IDS")
            return set(values)

        def members():
            return ids(self._swagger_item(contract, prepared, selected, target)[field])

        before = members()
        if selected.method == "DELETE":
            key = selected.template.rsplit("/", 1)[-1].strip("{}")
            removed = ids([selected.path_args[key]])
            if not removed <= before:
                raise PermissionError("AUTOTASK_MEMBER_NOT_PRESENT")
            expected = before - removed
        else:
            if set(selected.body or {}) != {"items"} or not selected.body["items"]:
                raise ValueError("AUTOTASK_MEMBER_IDS_REQUIRED")
            expected = before | ids(selected.body["items"])

        def verify(response):
            return {"readbackVerified": members() == expected, "resourceId": target,
                    "fieldsVerified": [field], "fieldsNotVerified": []}

        return self._owner_call(request, prepared, entity=selected.tag,
                                operation=selected.operation_id, verify=verify)

    def _execute_swagger(self, execution: ProviderPreparedExecution) -> ConnectorResult:
        opaque = execution.opaque
        if not isinstance(opaque, _PreparedAutotaskProcurement):
            raise PermissionError("AUTOTASK_SWAGGER_PLAN_INVALID")
        request, prepared = opaque.request, opaque.prepared
        if not owner_generic_enabled() or request.context.capability != OWNER_GENERIC_PROVIDER_OPERATION:
            raise PermissionError("AUTOTASK_OWNER_GENERIC_PROFILE_NOT_ACTIVATED")
        contract = self._swagger_document(prepared)
        selected = resolve_swagger_operation(
            spec=contract, api_url=self._api_root(prepared),
            arguments=request.arguments,
        )
        expected = {
            "operation_id": selected.operation_id,
            "template": selected.template,
            "path_arguments": selected.path_args,
            "query_arguments": selected.query,
            "swagger_signature": selected.signature,
            "execution_auth_mode": "jason_managed",
            "execution_account": prepared.headers["UserName"],
        }
        target = selected.path_args.get("id") or (selected.body or {}).get("id")
        if (execution.provider_capability != OWNER_GENERIC_PROVIDER_OPERATION
                or execution.action_method != selected.method
                or execution.normalized_path != selected.path
                or execution.normalized_path != normalize_provider_relative_path(prepared.audit_operation)
                or execution.resource_type != f"autotask_swagger_{selected.tag or 'operation'}"
                or execution.resource_identifier != (
                    str(target) if target is not None else None
                )
                or execution.payload != dict(selected.body or {})
                or execution.parameters != expected
                or prepared.method != selected.method
                or prepared.url != f"{self._api_root(prepared)}{selected.path}"
                or dict(prepared.params or {}) != selected.query
                or dict(prepared.json or {}) != dict(selected.body or {})):
            raise PermissionError("AUTOTASK_SWAGGER_EXECUTION_PLAN_DRIFT")
        if selected.is_read:
            return self._owner_call(request, prepared, entity=selected.tag,
                                    operation=selected.operation_id)
        if selected.member_field:
            return self._change_members(request, prepared, contract, selected, target)
        if selected.method in {"PUT", "DELETE"}:
            before = self._swagger_item(contract, prepared, selected, target)
            if (target is not None and not selected.singleton
                    and (type(before.get("id")) is not int or before["id"] != target)):
                raise PermissionError("AUTOTASK_REPLACEMENT_TARGET_UNVERIFIED")
            if selected.method == "PUT":
                require_complete_replacement(before, selected.body or {}, read_only=selected.read_only_fields)

        def verify(response):
            if selected.method == "GET":
                # Never invoke a GET command a second time as its own readback.
                raise ValueError("AUTOTASK_COMMAND_REQUIRES_INDEPENDENT_READBACK")
            resource_id = target
            if selected.method == "POST":
                resource_id = self._id(response)
            elif not selected.singleton and any(k in response for k in ("itemId", "itemID", "id")):
                returned = self._id(response)
                if target is not None and returned != target:
                    raise ValueError("AUTOTASK_SWAGGER_RESPONSE_ID_MISMATCH")
                resource_id = returned

            def read():
                return self._swagger_item(contract, prepared, selected, resource_id)
            if selected.method == "DELETE":
                return self._verify_deleted(read, resource_id)
            proof = self._verify_fields(read(), selected.body or {}, None if selected.singleton else resource_id)
            proof["resourceId"] = resource_id
            return proof

        return self._owner_call(request, prepared, entity=selected.tag,
                                operation=selected.operation_id, verify=verify)

    def _prepare_generic_execution(self, request: ConnectorRequest) -> ProviderPreparedExecution:
        if "operation_id" in request.arguments:
            return self._prepare_swagger_execution(request)
        if request.context.mode != "execute":
            raise ConnectorAuthorizationError("generic mutation requires execute mode")
        if not owner_generic_enabled():
            raise PermissionError("AUTOTASK_OWNER_GENERIC_PROFILE_NOT_ACTIVATED")
        # An internal procurement worker is not an Owner. The governing
        # capability still requires independently bound Owner-group authority.
        if (request.context.principal_id == PROCUREMENT_WORKER_ID
                or request.context.requester_kind != "human"
                or request.context.client_id is not None):
            raise PermissionError("AUTOTASK_OWNER_GENERIC_HUMAN_AUTHORITY_REQUIRED")
        entity = request.arguments.get("entity")
        operation = request.arguments.get("operation")
        credentials = self._secrets.resolve(self.logical_secret, request.context)
        prepared = AutotaskConnector.prepare_request(self, request, credentials)
        entity_metadata, field_metadata, udf_metadata = self._generic_metadata(prepared, entity, prepared.json)
        validate_live_generic_mutation(
            entity=entity, operation=operation, payload=prepared.json,
            entity_metadata=entity_metadata, field_metadata=field_metadata,
            udf_metadata=udf_metadata,
        )
        target = (request.arguments.get("resource_id")
                  if operation == "delete" else
                  (prepared.json or {}).get("id"))
        if target is not None:
            target = int(target)
        return ProviderPreparedExecution(
            provider_capability=OWNER_GENERIC_PROVIDER_OPERATION,
            action_method=prepared.method,
            resource_type=f"autotask_{entity}",
            resource_identifier=str(target) if target is not None else None,
            normalized_path=prepared.audit_operation or urlsplit(prepared.url).path,
            payload=dict(prepared.json or {}),
            parameters={
                "entity": entity, "operation": operation,
                "execution_auth_mode": "jason_managed",
                "execution_account": prepared.headers["UserName"],
            },
            symbolic_resolutions={},
            opaque=_PreparedAutotaskProcurement(
                request=request, entity=entity, resource_id=target,
                prepared=prepared,
            ),
        )

    def _execute_generic(self, execution: ProviderPreparedExecution) -> ConnectorResult:
        if isinstance(execution.opaque, _PreparedAutotaskProcurement) and (
            "operation_id" in execution.opaque.request.arguments
        ):
            return self._execute_swagger(execution)
        opaque = execution.opaque
        if not isinstance(opaque, _PreparedAutotaskProcurement):
            raise PermissionError("AUTOTASK_GENERIC_PREPARED_ENVELOPE_INVALID")
        request, prepared = opaque.request, opaque.prepared
        if request.context.capability != OWNER_GENERIC_PROVIDER_OPERATION or not owner_generic_enabled():
            raise PermissionError("AUTOTASK_OWNER_GENERIC_PROFILE_NOT_ACTIVATED")
        entity = request.arguments["entity"]
        operation = request.arguments["operation"]
        expected = {
            "entity": entity, "operation": operation,
            "execution_auth_mode": "jason_managed",
            "execution_account": prepared.headers["UserName"],
        }
        if (execution.provider_capability != OWNER_GENERIC_PROVIDER_OPERATION
                or execution.action_method != prepared.method
                or execution.normalized_path != normalize_provider_relative_path(prepared.audit_operation)
                or execution.resource_type != f"autotask_{entity}"
                or execution.resource_identifier != (
                    str(opaque.resource_id) if opaque.resource_id is not None else None
                )
                or dict(execution.payload) != dict(prepared.json or {})
                or dict(execution.parameters) != expected):
            raise PermissionError("AUTOTASK_GENERIC_EXECUTION_PLAN_DRIFT")
        # Check current account permissions, fields and record immediately before dispatch.
        entity_metadata, field_metadata, udf_metadata = self._generic_metadata(prepared, entity, prepared.json)
        fields = validate_live_generic_mutation(
            entity=entity, operation=operation, payload=prepared.json,
            entity_metadata=entity_metadata, field_metadata=field_metadata,
            udf_metadata=udf_metadata,
        )
        if operation in {"delete", "update", "replace"}:
            before = self._readback(prepared, entity, int(opaque.resource_id))
            if type(before.get("id")) is not int or before["id"] != opaque.resource_id:
                raise PermissionError("AUTOTASK_GENERIC_TARGET_NOT_FOUND")
            if operation == "replace":
                require_complete_replacement(
                    before, prepared.json,
                    read_only={name for name, f in fields.items() if f.get("isReadOnly") is True},
                )

        def verify(response):
            target = self._id(response) if operation == "create" else opaque.resource_id
            if any(k in response for k in ("itemId", "itemID", "id")) and self._id(response) != target:
                raise ValueError("AUTOTASK_GENERIC_RESPONSE_ID_MISMATCH")

            def read():
                return self._readback(prepared, entity, target)
            if operation == "delete":
                return self._verify_deleted(read, target)
            return self._verify_fields(read(), prepared.json, target)

        return self._owner_call(request, prepared, entity=entity, operation=operation, verify=verify)

    def prepare_governed_execution(
        self, request: ConnectorRequest
    ) -> ProviderPreparedExecution:
        if request.context.capability == OWNER_GENERIC_PROVIDER_OPERATION:
            return self._prepare_generic_execution(request)
        normalized = self._normalized_request(request)
        if normalized.context.mode != "execute":
            raise ConnectorAuthorizationError("Autotask mutation requires explicit execute mode.")
        if not autotask_mutation_execution_enabled():
            raise PermissionError("AUTOTASK_MUTATION_EXECUTION_DISABLED")

        mode = catalog_authorization_mode(normalized.context.capability)
        if (normalized.context.capability.startswith("autotask.service.bundle.membership.")
                and mode != "jason_managed"):
            raise PermissionError("AUTOTASK_BUNDLE_MEMBERSHIP_SERVICE_IDENTITY_REQUIRED")
        credentials = self._secrets.resolve(self.logical_secret, normalized.context)
        prepared = self._prepare_execution_identity(normalized, credentials, mode=mode)
        operation = normalized.context.capability
        if operation == "autotask.vendor.create":
            trusted_email = self._trusted_email(normalized)
            if trusted_email is None:
                raise PermissionError("AUTOTASK_PROCUREMENT_TRUSTED_SUBMITTER_REQUIRED")
            owner_resource_id = self._resolve_active_submitter_resource_id(
                prepared=prepared,
                email=trusted_email,
            )
            owner_payload = dict(normalized.arguments.get("payload") or {})
            owner_payload["ownerResourceID"] = owner_resource_id
            normalized = ConnectorRequest(
                context=normalized.context,
                arguments={**dict(normalized.arguments), "payload": owner_payload},
            )
            prepared = AutotaskMutationConnector.prepare_request(
                self,
                normalized,
                credentials,
            )
        entity = PROVIDER_ENTITY[operation]
        payload = dict(normalized.arguments.get("payload") or {})
        resource_id = (
            int(payload["id"])
            if operation.endswith((".update", ".membership.delete"))
            else None
        )
        membership_before = None
        if operation.startswith("autotask.service.bundle.membership."):
            membership_before = self._membership_preflight(
                prepared, payload, operation
            )
        relative_path = prepared.audit_operation or urlsplit(prepared.url).path
        route_parameters = {}
        if operation.startswith("autotask.ticket.charge."):
            raw_ticket = normalized.arguments.get("ticketID") or payload.get("ticketID")
            if raw_ticket is not None:
                route_parameters["ticketID"] = int(raw_ticket)
        if operation == "autotask.quote.item.create":
            route_parameters["quoteID"] = int(normalized.arguments["quoteID"])
        return ProviderPreparedExecution(
            provider_capability=operation,
            action_method=prepared.method,
            resource_type=f"autotask_{entity}",
            resource_identifier=str(resource_id) if resource_id is not None else None,
            normalized_path=relative_path,
            payload=dict(prepared.json or {}),
            parameters={
                "entity": entity,
                "operation": operation,
                **self._catalog_identity_parameters(operation, prepared),
                **({"membership_before": membership_before} if membership_before is not None else {}),
                **route_parameters,
                **dict(prepared.params or {}),
            },
            symbolic_resolutions={},
            opaque=_PreparedAutotaskProcurement(
                request=normalized,
                entity=entity,
                resource_id=resource_id,
                prepared=prepared,
            ),
        )

    def execute_governed_execution(
        self, prepared_execution: ProviderPreparedExecution
    ) -> ConnectorResult:
        if prepared_execution.provider_capability == OWNER_GENERIC_PROVIDER_OPERATION:
            return self._execute_generic(prepared_execution)
        opaque = prepared_execution.opaque
        if not isinstance(opaque, _PreparedAutotaskProcurement):
            raise PermissionError("invalid Autotask procurement prepared execution")
        request = opaque.request
        prepared = opaque.prepared
        operation = request.context.capability
        if prepared_execution.provider_capability != operation:
            raise PermissionError("prepared Autotask procurement capability changed")
        if str(prepared.method).strip().upper() != str(prepared_execution.action_method).strip().upper():
            raise PermissionError("prepared Autotask procurement method changed")
        observed_path = normalize_provider_relative_path(
            prepared.audit_operation or urlsplit(prepared.url).path
        )
        if observed_path != normalize_provider_relative_path(prepared_execution.normalized_path):
            raise PermissionError("prepared Autotask procurement path changed")
        expected_resource = str(opaque.resource_id) if opaque.resource_id is not None else None
        if expected_resource != prepared_execution.resource_identifier:
            raise PermissionError("prepared Autotask procurement target changed")
        if dict(prepared.json or {}) != dict(prepared_execution.payload):
            raise PermissionError("prepared Autotask procurement payload changed")
        expected_parameters = {
            "entity": opaque.entity,
            "operation": operation,
        }
        payload = dict(request.arguments.get("payload") or {})
        if operation.startswith("autotask.ticket.charge."):
            raw_ticket = request.arguments.get("ticketID") or payload.get("ticketID")
            if raw_ticket is not None:
                expected_parameters["ticketID"] = int(raw_ticket)
        if operation == "autotask.quote.item.create":
            expected_parameters["quoteID"] = int(request.arguments["quoteID"])
        identity_parameters = self._catalog_identity_parameters(operation, prepared)
        expected_parameters.update(identity_parameters)
        if operation.startswith("autotask.service.bundle.membership."):
            expected_parameters["membership_before"] = self._membership_preflight(
                prepared, payload, operation
            )
        expected_parameters.update(dict(prepared.params or {}))
        if expected_parameters != dict(prepared_execution.parameters):
            raise PermissionError("prepared Autotask procurement parameters changed")

        if identity_parameters and identity_parameters["execution_auth_mode"] != catalog_authorization_mode(operation):
            raise PermissionError("AUTOTASK_CATALOG_AUTH_MODE_CHANGED")

        self._audit_mutation_event("connector.mutation.requested", request)
        try:
            if not autotask_mutation_execution_enabled():
                raise PermissionError("AUTOTASK_MUTATION_EXECUTION_DISABLED")
            provider_data = self._transport.request(
                method=prepared.method,
                url=prepared.url,
                headers=prepared.headers,
                params=prepared.params,
                json=prepared.json,
                timeout_seconds=prepared.timeout_seconds,
            )
        except Exception as error:
            self._audit_mutation_event(
                "connector.mutation.failed", request, error_type=type(error).__name__
            )
            raise
        self._audit_mutation_event("connector.mutation.completed", request)
        result = ConnectorResult(
            capability=operation,
            provider=self.provider_name,
            data=provider_data,
        )

        if operation == "autotask.service.bundle.membership.delete":
            resource_id = int(payload["id"])
            remaining = self._membership_rows(prepared, int(payload["serviceBundleID"]))
            expected_ids = set(prepared_execution.parameters["membership_before"]["existingLinkIDs"])
            expected_ids.discard(resource_id)
            if {int(row.get("id", 0)) for row in remaining} != expected_ids:
                raise ValueError("AUTOTASK_MEMBERSHIP_DELETE_READBACK_FAILED")
        else:
            resource_id = (
                self._id(result.data)
                if operation.endswith(".create")
                else int(payload["id"])
            )
            observed = self._readback(prepared, opaque.entity, resource_id)
            if int(observed.get("id", 0)) != resource_id:
                raise ValueError("AUTOTASK_PROCUREMENT_READBACK_ID_MISMATCH")
            if operation == "autotask.service.bundle.membership.create":
                if (int(observed.get("serviceBundleID", 0)) != int(payload["serviceBundleID"])
                        or int(observed.get("serviceID", 0)) != int(payload["serviceID"])):
                    raise ValueError("AUTOTASK_MEMBERSHIP_CREATE_READBACK_MISMATCH")
                links = self._membership_rows(prepared, int(payload["serviceBundleID"]))
                expected_ids = set(prepared_execution.parameters["membership_before"]["existingLinkIDs"])
                expected_ids.add(resource_id)
                if {int(link.get("id", 0)) for link in links} != expected_ids:
                    raise ValueError("AUTOTASK_MEMBERSHIP_CREATE_READBACK_MISMATCH")
        if operation.startswith("autotask.service.bundle.membership."):
            parent = self._readback(prepared, "ServiceBundles", int(payload["serviceBundleID"]))
            expected_price = prepared_execution.parameters["membership_before"]["unitPrice"]
            from decimal import Decimal
            if (parent.get("unitPrice") is None
                    or Decimal(str(parent["unitPrice"])) != Decimal(str(expected_price))):
                raise ValueError("AUTOTASK_MEMBERSHIP_BUNDLE_PRICE_CHANGED")
        data = dict(result.data or {})
        data["jasonVerification"] = {
            "readbackVerified": True,
            "resourceId": resource_id,
            "entity": opaque.entity,
        }
        return ConnectorResult(
            capability=result.capability,
            provider=result.provider,
            data=data,
            evidence_ids=(*result.evidence_ids, f"autotask:{opaque.entity}:{resource_id}"),
            warnings=result.warnings,
        )

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        return self.execute_governed_execution(self.prepare_governed_execution(request))


def register_autotask_procurement_runtime_foundation(
    *, capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService, now: datetime,
) -> ProcurementActivationState:
    for definition in (*_definitions(now), _generic_definition(now)):
        capabilities.register(definition)
    providers.register(_provider(now))
    profile = os.getenv(AUTOTASK_PROCUREMENT_PROFILE_ENV, "").strip().casefold()
    owner_profile = os.getenv(OWNER_GENERIC_PROFILE_ENV, "").strip()
    if profile and (profile != AUTOTASK_PROCUREMENT_PROFILE or not _enabled()):
        raise ProcurementActivationError("unsupported or disabled procurement MCP profile")
    if owner_profile and (owner_profile != OWNER_GENERIC_PROFILE or not owner_generic_enabled()):
        raise ProcurementActivationError("unsupported generic Owner API activation profile")
    activated = set()
    if profile:
        for name in sorted(PROCUREMENT_CAPABILITIES):
            capabilities.set_lifecycle(
                capability_name=name, version="1.0",
                lifecycle_status=CapabilityLifecycle.ACTIVE,
            )
        activated.update(PROCUREMENT_CAPABILITIES)
    if owner_profile:
        capabilities.set_lifecycle(
            capability_name=OWNER_GENERIC_CAPABILITY, version="1.0",
            lifecycle_status=CapabilityLifecycle.ACTIVE,
        )
        activated.add(OWNER_GENERIC_CAPABILITY)
    if activated:
        providers.set_approval(
            provider_id=AUTOTASK_PROCUREMENT_PROVIDER,
            approval_status=ProviderApproval.APPROVED,
        )
        providers.set_health(
            provider_id=AUTOTASK_PROCUREMENT_PROVIDER,
            health_status=ProviderHealth.HEALTHY,
        )
        providers.set_lifecycle(
            provider_id=AUTOTASK_PROCUREMENT_PROVIDER,
            lifecycle_status=ProviderLifecycle.AVAILABLE,
        )
    return ProcurementActivationState(
        profile or owner_profile,
        bool(activated),
        (AUTOTASK_PROCUREMENT_PROVIDER,) if activated else (),
        tuple(sorted(activated)),
    )


def build_autotask_procurement_invoker(
    *, openbao_url: str, role_id_path: Path, secret_id_path: Path,
    transport: HttpTransport, audit: AuditSink,
    bindings: TrustedPrincipalBindingResolver,
) -> CapabilityInvoker:
    secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=role_id_path,
        secret_id_path=secret_id_path,
    )
    connector = AutotaskProductionProcurementConnector(
        secrets=secrets, transport=transport, audit=audit, bindings=bindings,
    )
    return GovernedConnectorCapabilityInvoker(
        connectors={AUTOTASK_PROCUREMENT_PROVIDER: connector},
        provider_capability_map=PROVIDER_MAP,
    )

def register_autotask_procurement_invoker(
    *, invokers: CapabilityInvokerRegistry, invoker: CapabilityInvoker,
) -> None:
    for name in sorted(PROCUREMENT_CAPABILITIES | frozenset({OWNER_GENERIC_CAPABILITY})):
        invokers.register(name, invoker)
