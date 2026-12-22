"""Isolated partner-delegated read. No interactive login, app-only fallback or consent.

A trusted host supplies the existing partner MSAL client, its tenant-specific
factory, current authorized GDAP mappings and a no-redirect Graph transport.
Only a client key comes from the caller. No credential or roster is persisted.
"""
from dataclasses import dataclass
from datetime import datetime

from connectors.microsoft_graph.group_reader import canonical_uuid
from connectors.microsoft_graph.token import MICROSOFT_AUTHORITY_HOST
from .license_reconciliation import Scope, identifier, require
from .microsoft_license_binding import PROFILE, _utc, read_inventory, verify_counts


@dataclass(frozen=True)
class PartnerAccess:
    scope: Scope
    primary_domain: str
    partner_tenant: str
    home_account_id: str
    app_id: str
    relationship_status: str
    expires_at: datetime
    role_assigned: bool
    delegated_scopes: frozenset[str]


class ConsentRequired(PermissionError):
    """Explicit Microsoft consent challenge. No consent action is performed."""


class PartnerLicensing:
    """Resolve an authorized customer anew on every read, including revocations."""

    def __init__(self, partner, home_account_id, client_factory, access_for, transport, *, clock=_utc):
        self.partner = partner
        self.account = identifier(home_account_id)
        self.factory = client_factory
        self.access_for = access_for
        self.transport = transport
        self.clock = clock

    def read(self, client, *, include_groups=False):
        """Opt in to all users, visible direct/nested groups and per-SKU assignment states."""
        require(type(include_groups) is bool)
        access = self.access_for(identifier(client))
        if not isinstance(access, PartnerAccess):
            raise PermissionError("No approved partner mapping")
        scope = access.scope
        tenant = canonical_uuid(scope.tenant)
        home = canonical_uuid(access.partner_tenant)
        domain = identifier(access.primary_domain).lower()
        app_id = canonical_uuid(access.app_id)
        required = set(PROFILE.application_permissions)
        if not (scope.client == client and scope.tenant == tenant and home != tenant
                and access.relationship_status == "active" and access.role_assigned is True
                and access.expires_at > self.clock() and access.home_account_id == self.account
                and self.account.endswith("." + home)
                and self.partner.authority.tenant == home and self.partner.client_id == app_id
                and self.partner.authority.instance == "login.microsoftonline.com"
                and access.delegated_scopes == required):
            raise PermissionError("Partner relationship or delegated scope unavailable")
        accounts = [a for a in self.partner.get_accounts()
                    if a.get("home_account_id") == self.account and a.get("realm") == home
                    and a.get("environment") == self.partner.authority.instance]
        if len(accounts) != 1:
            raise PermissionError("Expected one existing partner account")
        # MSAL Python uses the authority on the client for silent acquisition.
        customer = self.factory(client_id=app_id, authority=MICROSOFT_AUTHORITY_HOST + "/" + tenant,
                                token_cache=self.partner.token_cache)
        require(customer.authority.tenant == tenant and customer.client_id == app_id
                and customer.authority.instance == self.partner.authority.instance
                and customer.token_cache is self.partner.token_cache)
        token = customer.acquire_token_silent_with_error(
            scopes=["https://graph.microsoft.com/" + s for s in sorted(required)],
            account=accounts[0], force_refresh=True)
        if token and (token.get("error") == "consent_required"
                      or token.get("suberror") == "consent_required"
                      or 65001 in (token.get("error_codes") or [])):
            raise ConsentRequired("Delegated consent required")
        if not token or "error" in token:
            raise PermissionError("Delegated token unavailable. No interactive fallback.")
        granted = {s.removeprefix("https://graph.microsoft.com/")
                   for s in token.get("scope", "").split()}
        if granted - {"email", "openid", "profile", "offline_access"} != required:
            raise PermissionError("Unexpected delegated Graph scopes")
        _, snapshot = read_inventory(self.transport, token, tenant, domain, self.clock,
                                     include_groups=include_groups)
        verify_counts(snapshot)
        require(self.clock() < access.expires_at and self.access_for(client) == access)
        return snapshot
