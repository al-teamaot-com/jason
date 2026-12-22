"""Isolated licensing onboarding. No live routes, credential access or durable writes.

The host supplies authorized mappings, approved application configuration and
a trusted Graph probe. Never accept probe results or scope from a callback.
"""
from dataclasses import replace
from datetime import datetime, timezone
from secrets import token_bytes
from uuid import UUID

from connectors.microsoft_graph import MicrosoftOnboardingOrchestrator
from connectors.microsoft_graph.consent import parse_admin_consent_callback
from connectors.microsoft_graph.service_catalog import (
    MicrosoftService, endpoint_for, permission_profile, validate_profile_for_services,
)
from kernel.client_boundaries import (
    BoundaryStatus, ClientBoundaryService, InMemoryClientBoundaryRepository,
    InMemoryOnboardingTransactionRepository, OnboardingStateService,
)
from connectors.microsoft_graph.token import GRAPH_DEFAULT_SCOPE, MICROSOFT_AUTHORITY_HOST
from .license_reconciliation import Snapshot, directory_pages, graph, identifier, require


PROFILE = permission_profile("licensing-read")
PROVIDER = endpoint_for(MicrosoftService.LICENSING).provider_name


def _utc():
    return datetime.now(timezone.utc)


class LicensingPreflight:
    """Read-only consent proof, separate from normal validated-client tokens.

    The trusted host supplies an isolated certificate-backed MSAL client factory,
    current grant evidence and a no-redirect transport. No tokens leave this probe.
    The factory must return a fresh client with a private, empty token cache.
    """

    def __init__(self, new_client, grants, transport, *, clock=_utc):
        self._new_client = new_client
        self._grants = grants
        self._transport = transport
        self._clock = clock

    def __call__(self, row):
        require(row.provider == PROVIDER and row.profile == PROFILE.name
                and row.status is BoundaryStatus.PENDING and row.consented_at is not None)
        tenant, app = row.external_tenant_id, row.application_id
        require(str(UUID(tenant)) == tenant and str(UUID(app)) == app)
        # Read independent application grants before acquiring a new token.
        grant = self._grants(tenant, app)
        require(grant["tenant"] == tenant and grant["app"] == app
                and set(grant["roles"]) == set(PROFILE.application_permissions))
        client = self._new_client(client_id=app, authority=MICROSOFT_AUTHORITY_HOST + "/" + tenant)
        result = client.acquire_token_for_client(scopes=[GRAPH_DEFAULT_SCOPE])
        organization, snapshot = read_inventory(
            self._transport, result, tenant, row.primary_domain, self._clock)
        return dict(tenant=tenant, app=app, roles=grant["roles"],
                    organization=organization, snapshot=snapshot)


def verify_organization(tenant, domain, org):
    require(org["id"] == tenant and any(
        d["name"].lower() == domain for d in org["verifiedDomains"]))


def read_inventory(transport, result, tenant, domain, clock, *, include_groups=False):
    require("error" not in result and result.get("token_type", "").lower() == "bearer"
            and type(result.get("expires_in")) is int and result["expires_in"] > 0)
    bearer = identifier(result["access_token"])

    def fetch(source, resource, **params):
        require(source == "microsoft")
        if resource not in ("organization", "users", "subscribedSkus"):
            prefix, uid, relation = resource.split("/")
            require(include_groups and prefix == "users" and str(UUID(uid)) == uid
                    and relation in ("memberOf", "transitiveMemberOf"))
        base = "https://graph.microsoft.com/v1.0/" + resource
        url = params.pop("continuation", base)
        require(url == base or url.startswith(base + "?"))
        data = transport.request(method="GET", url=url, params=params or None,
                                 headers={"Authorization": "Bearer " + bearer},
                                 timeout_seconds=20.0)
        require(isinstance(data, dict) and "error" not in data)
        return data

    org = fetch("microsoft", "organization", **{"$select": "id,verifiedDomains"})
    require("@odata.nextLink" not in org and len(org["value"]) == 1)
    organization = org["value"][0]
    verify_organization(tenant, domain, organization)
    snapshot = Snapshot(tenant, clock().date(), True, directory_pages(fetch, include_groups=include_groups))
    return organization, snapshot


def verify_counts(snapshot):
    capacity, assigned, _ = graph(snapshot.data)
    require(set(assigned) <= set(capacity))
    for sku, (enabled, consumed, mixed) in capacity.items():
        require(not mixed and assigned[sku] == consumed <= enabled)


class LicensingPilot:
    """One isolated run. Pin each authorized client to one expected tenant."""

    def __init__(self, configuration, mappings, probe, *, clock=_utc):
        validate_profile_for_services(PROFILE, [MicrosoftService.LICENSING])
        self._targets = {}
        tenants, domains, companies = set(), set(), set()
        for scope, domain in mappings:
            domain = identifier(domain).lower()
            client = identifier(scope.client)
            require(str(UUID(scope.tenant)) == scope.tenant and UUID(scope.tenant).int)
            require(type(scope.company) is int and scope.company > 0)
            require(client not in self._targets and scope.tenant not in tenants
                    and domain not in domains and scope.company not in companies)
            self._targets[client] = (scope, domain)
            tenants.add(scope.tenant)
            domains.add(domain)
            companies.add(scope.company)
        self._clock = clock
        self._probe = probe
        self._app = configuration.application_id
        self._sessions = {}
        self._repo = InMemoryClientBoundaryRepository()
        tx = InMemoryOnboardingTransactionRepository()
        state = OnboardingStateService(signing_key=token_bytes(32), transactions=tx, clock=clock)
        self._service = ClientBoundaryService(
            boundaries=self._repo, transactions=tx, state_service=state, clock=clock)
        self._onboarding = MicrosoftOnboardingOrchestrator(
            configuration=configuration, boundaries=self._service,
            provider_name=PROVIDER, profile_name=PROFILE.name)

    def begin(self, client, correlation_id):
        scope, domain = self._targets[client]
        old = self._sessions.get(client)
        if old and old.transaction.expires_at > self._clock():
            return old
        session = self._onboarding.begin(client_id=scope.client, primary_domain=domain,
                                         correlation_id=correlation_id)
        self._sessions[client] = session
        return session

    def complete(self, client, callback):
        scope, _ = self._targets[client]
        session = self._sessions.get(client)
        require(session is not None)
        consent = parse_admin_consent_callback(callback, expected_state=session.signed_state)
        # Reject a different tenant before consuming signed state or storing a boundary.
        require(consent.tenant_id == scope.tenant)
        self._onboarding.complete(callback_parameters=callback,
                                  expected_state=session.signed_state, consented_at=self._clock())
        del self._sessions[client]
        return self.validate(client)

    def _current(self, client):
        scope, domain = self._targets[client]
        row = self._repo.find_active_for_client(client_id=client, provider=PROVIDER)
        require(row is not None and row.external_tenant_id == scope.tenant
                and row.primary_domain == domain and row.application_id == self._app
                and row.profile == PROFILE.name)
        reverse = self._repo.find_active_for_external_tenant(
            provider=PROVIDER, external_tenant_id=scope.tenant)
        require(reverse == row)
        return row

    def validate(self, client):
        """Retry a failed read against the same pending consent, without replay."""
        row = self._current(client)
        if row.status is BoundaryStatus.VALIDATED:
            # Fail closed before every recheck, including transport errors.
            row = replace(row, status=BoundaryStatus.PENDING, validated_at=None)
            self._repo.replace(row)
        require(row.status is BoundaryStatus.PENDING)
        proof = self._probe(row)
        require(proof["tenant"] == row.external_tenant_id and proof["app"] == self._app)
        require(set(proof["roles"]) == set(PROFILE.application_permissions))
        verify_organization(row.external_tenant_id, row.primary_domain, proof["organization"])
        snapshot = proof["snapshot"]
        require(snapshot.owner == row.external_tenant_id and snapshot.complete is True
                and snapshot.day == self._clock().date())
        verify_counts(snapshot)
        require(self._current(client) == row)
        return self._service.mark_validated(boundary_id=row.id, validated_at=self._clock())

    def resolve(self, client):
        row = self._current(client)
        require(row.status is BoundaryStatus.VALIDATED)
        self.validate(client)
        return self._targets[client][0]
