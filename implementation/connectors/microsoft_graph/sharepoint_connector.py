"""Reusable, unactivated Jason-governed SharePoint read adapter.

Owner-wide Graph consent is *not* requester-wide document access.
Every request must be bound to an authenticated Jason identity, a validated
Microsoft tenant/client and an independent exact resource authorization policy.
Do not register this class as a live MCP capability without approval.
"""
from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from connectors.core.contracts import (
    AuditSink,
    ConnectorAuthorizationError,
    ConnectorContext,
    ConnectorRequest,
    ConnectorResult,
    require_capability,
)

from .sharepoint_reader import MicrosoftGraphSharePointReader
from .site_access_registry import SharePointSiteAccess


class TrustedIdentityBindings(Protocol):
    def find_active_by_jason_identity(self, *, jason_identity_id: str) -> object: ...


class TrustedOrganizationServiceBindings(Protocol):
    """Trusted registry of active, separately approved AOT workload identities."""

    def find_active_by_jason_service_identity(
        self, *, jason_identity_id: str, organization_id: str,
    ) -> object: ...


class SharePointDocumentAuthorizer(Protocol):
    def authorized(
        self,
        *,
        principal_id: str,
        organization_id: str,
        client_id: str | None,
        tenant_id: str,
        operation: str,
        site_id: str,
        drive_id: str | None,
        item_id: str | None,
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class GovernedSharePointConnector:
    reader: MicrosoftGraphSharePointReader
    bindings: TrustedIdentityBindings
    authorizer: SharePointDocumentAuthorizer
    audit: AuditSink
    # An optional trusted AOT-only service identity; absent by default.
    organization_bindings: TrustedOrganizationServiceBindings | None = None
    site_access: SharePointSiteAccess | None = None

    provider_name = "microsoft_graph"
    capabilities = frozenset({
        "knowledge.library.search",
        "knowledge.document.search",
        "knowledge.document.metadata.read",
        "knowledge.document.content.read",
        "knowledge.document.hash.read",
    })

    _required = {
        "knowledge.library.search": frozenset({"site_id"}),
        "knowledge.document.search": frozenset({"site_id", "drive_id"}),
        "knowledge.document.metadata.read": frozenset({"site_id", "drive_id", "item_id"}),
        "knowledge.document.content.read": frozenset({"site_id", "drive_id", "item_id"}),
        "knowledge.document.hash.read": frozenset({"site_id", "drive_id", "item_id"}),
    }

    def _tenant(self, context: ConnectorContext) -> str:
        if not context.principal_id or not context.organization_id:
            raise ConnectorAuthorizationError("An authenticated Jason identity is required")
        if context.client_id:
            # Existing client/tenant isolation remains unchanged.
            binding = self.bindings.find_active_by_jason_identity(
                jason_identity_id=context.principal_id
            )
            if binding is None or getattr(binding, "status", None) != "active":
                raise ConnectorAuthorizationError(
                    "An active validated Microsoft identity binding is required"
                )
            tenant_id = str(getattr(binding, "microsoft_tenant_id", "") or "").strip()
            client_id = str(getattr(binding, "client_id", "") or "").strip()
            if not tenant_id or client_id != context.client_id:
                raise ConnectorAuthorizationError("Microsoft identity/client binding mismatch")
            return tenant_id

        # Separate internal AOT workload identity; never infer a client ID or
        # reuse delegated owner tokens. It may only read explicitly approved
        # document IDs, not enumerate AOT's libraries or arbitrary files.
        if context.organization_id != "aot" or self.organization_bindings is None:
            raise ConnectorAuthorizationError(
                "Organization-scoped SharePoint reads require an approved AOT service binding"
            )
        needs_site_search = context.capability in {
            "knowledge.library.search", "knowledge.document.search",
        }
        if needs_site_search and self.site_access is None:
            raise ConnectorAuthorizationError(
                "Organization-scoped reader may not enumerate document libraries"
            )
        binding = self.organization_bindings.find_active_by_jason_service_identity(
            jason_identity_id=context.principal_id,
            organization_id=context.organization_id,
        )
        if (
            binding is None
            or getattr(binding, "status", None) != "active"
            or getattr(binding, "organization_id", None) != "aot"
            or getattr(binding, "jason_identity_id", None) != context.principal_id
            or getattr(binding, "profile", None) not in {
                "aot-approved-document-read", "aot-approved-site-read"
            }
        ):
            raise ConnectorAuthorizationError("AOT document service identity is not validated")
        tenant_id = str(getattr(binding, "microsoft_tenant_id", "") or "").strip()
        if not tenant_id:
            raise ConnectorAuthorizationError("AOT document tenant binding is missing")
        if needs_site_search and getattr(binding, "profile", None) != "aot-approved-site-read":
            raise ConnectorAuthorizationError(
                "Organization-scoped reader may not enumerate document libraries"
            )
        return tenant_id

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        require_capability(request, self.capabilities)
        operation = request.context.capability
        args = request.arguments
        allowed = self._required[operation]
        optional = frozenset({"folder_id"}) if operation == "knowledge.document.search" else frozenset()
        if operation in {"knowledge.library.search", "knowledge.document.search"}:
            optional |= {"_complete_listing"}
        if not isinstance(args, Mapping) or set(args) - (allowed | optional) or not allowed.issubset(args):
            raise ValueError("Exact document selectors required; arbitrary Graph arguments are prohibited")
        full_listing = args.get("_complete_listing", False)
        if "_complete_listing" in args and (full_listing is not True
                or request.context.requester_kind != "service"
                or "aot-document-duplicate-check-v1" not in request.context.policy_ids):
            raise PermissionError("complete listing is restricted to the approved duplicate workload")
        for key in (allowed | optional) - {"_complete_listing"}:
            if key in args and (not isinstance(args[key], str) or not args[key]):
                raise ValueError("Document selector must be a nonempty string")

        tenant_id = self._tenant(request.context)
        site_id = args["site_id"]
        drive_id = args.get("drive_id")
        item_id = args.get("item_id")
        if self.site_access is not None:
            # Mandatory runtime site switch. This is a second independent
            # authorization boundary, not a substitute for document policy.
            self.site_access.require_site_access(tenant_id=tenant_id, site_id=site_id)
        allowed_result = self.authorizer.authorized(
            principal_id=request.context.principal_id,
            organization_id=request.context.organization_id,
            client_id=request.context.client_id,
            tenant_id=tenant_id,
            operation=operation,
            site_id=site_id,
            drive_id=drive_id,
            item_id=item_id,
        )
        if allowed_result is not True:
            raise ConnectorAuthorizationError("Document access is not authorized by Jason release policy")

        self.audit.record("connector.requested", request.context, {
            "provider": self.provider_name, "operation": operation,
            "site_id": site_id, "client_id": request.context.client_id,
        })
        if operation == "knowledge.library.search":
            data: Mapping[str, Any] = self.reader.list_libraries(
                tenant_id=tenant_id, site_id=site_id, **({"all_pages": True} if full_listing else {}))
        elif operation == "knowledge.document.search":
            data = self.reader.list_children(
                tenant_id=tenant_id, site_id=site_id, drive_id=drive_id,
                folder_id=args.get("folder_id"), **({"all_pages": True} if full_listing else {}))
        elif operation == "knowledge.document.metadata.read":
            data = {"item": self.reader.read_metadata(
                tenant_id=tenant_id, site_id=site_id, drive_id=drive_id, item_id=item_id)}
        elif operation == "knowledge.document.hash.read":
            # Hash inside the existing bounded provider adapter. No document
            # contents are returned or released to an agent or requester.
            contents = self.reader.read_bytes(
                tenant_id=tenant_id, site_id=site_id, drive_id=drive_id, item_id=item_id, all_pages=True)
            data = {"sha256": hashlib.sha256(contents).hexdigest(), "byte_length": len(contents),
                    "site_id": site_id, "drive_id": drive_id, "item_id": item_id}
        else:
            # This can only be activated with an explicit document-content release
            # classification and bounded evidence handling in the orchestrator.
            contents = self.reader.read_bytes(
                tenant_id=tenant_id, site_id=site_id, drive_id=drive_id, item_id=item_id)
            data = {
                "content_b64": base64.b64encode(contents).decode("ascii"),
                "sha256": hashlib.sha256(contents).hexdigest(),
                "byte_length": len(contents),
                "encoding": "base64",
            }

        self.audit.record("connector.completed", request.context, {
            "provider": self.provider_name, "operation": operation,
            "site_id": site_id, "client_id": request.context.client_id,
        })
        return ConnectorResult(capability=operation, provider=self.provider_name, data=data)
