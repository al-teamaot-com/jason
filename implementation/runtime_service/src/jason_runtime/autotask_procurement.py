from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from connectors.autotask.connector import AutotaskConnector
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
    AuditSink, ConnectorAuthorizationError, ConnectorRequest, ConnectorResult, HttpTransport,
)
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from kernel.capabilities import CapabilityLifecycle, CapabilityRegistryService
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
)
from orchestrator.service import CapabilityInvoker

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

def _provider(now: datetime) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=AUTOTASK_PROCUREMENT_PROVIDER,
        display_name="Autotask Governed Procurement",
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=PROCUREMENT_CAPABILITIES,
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

    def prepare_governed_execution(
        self, request: ConnectorRequest
    ) -> ProviderPreparedExecution:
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
    for definition in _definitions(now):
        capabilities.register(definition)
    providers.register(_provider(now))
    profile = os.getenv(AUTOTASK_PROCUREMENT_PROFILE_ENV, "").strip().casefold()
    if not profile:
        return ProcurementActivationState("", False, (), ())
    if profile != AUTOTASK_PROCUREMENT_PROFILE or not _enabled():
        raise ProcurementActivationError("unsupported or disabled procurement MCP profile")
    for name in sorted(PROCUREMENT_CAPABILITIES):
        capabilities.set_lifecycle(
            capability_name=name, version="1.0",
            lifecycle_status=CapabilityLifecycle.ACTIVE,
        )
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
        profile, True, (AUTOTASK_PROCUREMENT_PROVIDER,),
        tuple(sorted(PROCUREMENT_CAPABILITIES)),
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
    for name in sorted(PROCUREMENT_CAPABILITIES):
        invokers.register(name, invoker)
