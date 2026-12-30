"""Offline licensing integration. All organizations and identities are fictional."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from connectors.microsoft_graph import (
    MicrosoftConsentConfiguration, MicrosoftConsentDeniedError, MicrosoftConsentValidationError,
)
from kernel.client_boundaries import BoundaryConflictError, BoundaryStatus, OnboardingStateError
from orchestrator.license_reconciliation import Scope, Snapshot
from orchestrator.microsoft_license_binding import LicensingPilot, LicensingPreflight


APP = MicrosoftConsentConfiguration(application_id="11111111-2222-3333-4444-555555555555",
                                    redirect_uri="https://example.test/consent")
A = Scope("one", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "a", 1, 10, ())
B = Scope("two", "bbbbbbbb-cccc-dddd-eeee-ffffffffffff", "b", 2, 20, ())
TARGETS = [(A, "one.example.test"), (B, "two.example.test")]
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


def proof_for(scope, domain, now):
    return dict(tenant=scope.tenant, app=APP.application_id,
                roles=["User.Read.All", "Organization.Read.All"],
                organization=dict(id=scope.tenant, verifiedDomains=[dict(name=domain)]),
                snapshot=Snapshot(scope.tenant, now.date(), True,
                                  dict(users=[dict(value=[])], subscribedSkus=[dict(value=[])])))


def callback(session, scope):
    return dict(tenant=scope.tenant, state=session.signed_state, admin_consent="True")


@pytest.fixture
def run():
    proofs = {s.client: proof_for(s, domain, NOW) for s, domain in TARGETS}
    pilot = LicensingPilot(APP, TARGETS, lambda row: proofs[row.client_id], clock=lambda: NOW)
    return pilot, proofs


def test_concurrent_clients_round_trip(run):
    pilot, _ = run
    first, second = [pilot.begin(s.client, "corr-" + s.client) for s in (A, B)]
    assert first == pilot.begin(A.client, "retry")
    assert first.signed_state != second.signed_state
    for s, session in ((B, second), (A, first)):
        url = urlsplit(session.consent_request.url)
        assert parse_qs(url.query)["client_id"] == [APP.application_id]
        assert url.path == f"/{s.client}.example.test/v2.0/adminconsent"
        result = pilot.complete(s.client, callback(session, s))
        assert result.status is BoundaryStatus.VALIDATED
        assert result.profile == "licensing-read"
        assert result.provider == "microsoft_licensing"
        assert pilot.resolve(s.client) == s
        with pytest.raises(ValueError):
            pilot.complete(s.client, callback(session, s))
        with pytest.raises(BoundaryConflictError):
            pilot.begin(s.client, "again")


@pytest.mark.parametrize("other", [A, replace(B, tenant=A.tenant), replace(B, company=A.company)])
def test_duplicate_mapping(other):
    with pytest.raises(ValueError):
        LicensingPilot(APP, [TARGETS[0], (other, TARGETS[1][1])], None)


def test_callback_swaps_and_denial(run):
    pilot, _ = run
    first = pilot.begin(A.client, "one")
    second = pilot.begin(B.client, "two")
    with pytest.raises(MicrosoftConsentValidationError):
        pilot.complete(A.client, callback(second, A))
    with pytest.raises(ValueError):
        pilot.complete(A.client, callback(first, B))
    with pytest.raises(MicrosoftConsentDeniedError):
        pilot.complete(A.client, dict(callback(first, A), error="access_denied"))
    with pytest.raises(ValueError):
        pilot.resolve(A.client)
    assert pilot.complete(A.client, callback(first, A)).external_tenant_id == A.tenant


def test_expiry():
    now = NOW
    pilot = LicensingPilot(APP, TARGETS, lambda row: pytest.fail("unexpected probe"), clock=lambda: now)
    session = pilot.begin(A.client, "one")
    now += timedelta(minutes=16)
    with pytest.raises(OnboardingStateError):
        pilot.complete(A.client, callback(session, A))
    assert pilot.begin(A.client, "new").signed_state != session.signed_state


@pytest.mark.parametrize("problem", ["tenant", "app", "missing", "write", "domain", "organization",
                                      "owner", "partial", "stale", "users", "subscribedSkus"])
def test_unverified_consent_stays_pending_and_can_retry(run, problem):
    pilot, proofs = run
    p = proofs[A.client]
    snap = p["snapshot"]
    if problem in ("tenant", "app"):
        p[problem] = B.tenant
    elif problem == "missing":
        p["roles"].pop()
    elif problem == "write":
        p["roles"].append("User.ReadWrite.All")
    elif problem == "domain":
        p["organization"]["verifiedDomains"] = [dict(name="two.example.test")]
    elif problem == "organization":
        p["organization"]["id"] = B.tenant
    elif problem == "owner":
        p["snapshot"] = replace(snap, owner=B.tenant)
    elif problem == "partial":
        p["snapshot"] = replace(snap, complete=False)
    elif problem == "stale":
        p["snapshot"] = replace(snap, day=NOW.date() - timedelta(days=1))
    else:
        snap.data[problem][0]["@odata.nextLink"] = "unfinished"
    session = pilot.begin(A.client, "one")
    with pytest.raises(ValueError):
        pilot.complete(A.client, callback(session, A))
    with pytest.raises(ValueError):
        pilot.resolve(A.client)
    proofs[A.client] = proof_for(A, TARGETS[0][1], NOW)
    assert pilot.validate(A.client).status is BoundaryStatus.VALIDATED
    assert pilot.resolve(A.client) == A
    with pytest.raises(ValueError):
        pilot.resolve(B.client)

def test_revocation_blocks_resolution_and_requires_fresh_proof(run):
    pilot, proofs = run
    pilot.complete(A.client, callback(pilot.begin(A.client, "consent"), A))
    proofs[A.client]["roles"].clear()
    with pytest.raises(ValueError):
        pilot.resolve(A.client)
    assert pilot._current(A.client).status is BoundaryStatus.PENDING
    assert pilot._current(A.client).validated_at is None
    proofs[A.client] = proof_for(A, TARGETS[0][1], NOW)
    pilot.validate(A.client)
    assert pilot.resolve(A.client) == A


def test_previous_day_cannot_be_reused():
    now = NOW
    proof = proof_for(A, TARGETS[0][1], now)
    pilot = LicensingPilot(APP, TARGETS, lambda row: proof, clock=lambda: now)
    pilot.complete(A.client, callback(pilot.begin(A.client, "consent"), A))
    now += timedelta(days=1)
    with pytest.raises(ValueError):
        pilot.validate(A.client)
    assert pilot._current(A.client).status is BoundaryStatus.PENDING


def example_graph(scope, domain, enabled=8, assigned=5):
    users = [dict(id=str(i), displayName="Example", userPrincipalName=f"u{i}@example.invalid",
                  accountEnabled=True, userType="Member", assignedLicenses=[dict(skuId="sku")])
             for i in range(assigned)]
    sku = dict(id="item", skuId="sku", skuPartNumber="EXAMPLE", consumedUnits=assigned, capabilityStatus="Enabled",
               prepaidUnits=dict(enabled=enabled, warning=0, suspended=0, lockedOut=0))
    return dict(organization=dict(value=[dict(id=scope.tenant, verifiedDomains=[dict(name=domain)])]),
                users=dict(value=users), subscribedSkus=dict(value=[sku]))


@pytest.mark.parametrize("problem", ["too_many", "too_few", "overallocated", "missing_sku",
                                      "warning", "suspended", "mixed", "no_users"])
def test_quantity_contradictions_never_validate(run, problem):
    pilot, proofs = run
    data = example_graph(A, TARGETS[0][1])
    sku = data["subscribedSkus"]["value"][0]
    if problem == "too_many":
        sku["consumedUnits"] = 6
    elif problem == "too_few":
        sku["consumedUnits"] = 4
    elif problem == "overallocated":
        sku["prepaidUnits"]["enabled"] = 4
    elif problem == "missing_sku":
        data["subscribedSkus"]["value"].clear()
    elif problem == "mixed":
        sku["capabilityStatus"] = "Suspended"
    elif problem == "no_users":
        data["users"]["value"].clear()
    else:
        sku["prepaidUnits"][problem] = 1
    snapshot = proofs[A.client]["snapshot"]
    snapshot.data.update(users=[data["users"]], subscribedSkus=[data["subscribedSkus"]])
    with pytest.raises(ValueError):
        pilot.complete(A.client, callback(pilot.begin(A.client, "consent"), A))
    assert pilot._current(A.client).status is BoundaryStatus.PENDING


class OfflineGraph:
    """Simulated grant authority, fresh MSAL clients, and GET-only Graph transport."""

    def __init__(self, scope, domain, enabled=8, assigned=5):
        self.scope = scope
        self.resources = example_graph(scope, domain, enabled, assigned)
        self.roles = ["User.Read.All", "Organization.Read.All"]
        self.requests = []
        self.issued = 0

    def grants(self, tenant, app):
        assert tenant == self.scope.tenant and app == APP.application_id
        return dict(tenant=tenant, app=app, roles=list(self.roles))

    def new_client(self, *, client_id, authority):
        assert client_id == APP.application_id
        assert authority == "https://login.microsoftonline.com/" + self.scope.tenant
        owner = self

        class Client:
            def acquire_token_for_client(self, *, scopes):
                assert scopes == ["https://graph.microsoft.com/.default"]
                owner.issued += 1
                return dict(access_token=f"synthetic-{owner.issued}", token_type="Bearer", expires_in=60)
        return Client()

    def request(self, *, method, url, params, headers, timeout_seconds):
        assert method == "GET" and timeout_seconds == 20
        assert headers["Authorization"] == f"Bearer synthetic-{self.issued}"
        assert url.startswith("https://graph.microsoft.com/v1.0/")
        resource = url.split("/")[-1]
        self.requests.append(resource)
        return self.resources[resource]

    def probe(self):
        return LicensingPreflight(self.new_client, self.grants, self, clock=lambda: NOW)


@pytest.mark.parametrize("scope,domain", TARGETS)
def test_pending_can_verify_without_normal_runtime_token(scope, domain):
    fake = OfflineGraph(scope, domain)
    pilot = LicensingPilot(APP, TARGETS, fake.probe(), clock=lambda: NOW)
    row = pilot.complete(scope.client, callback(pilot.begin(scope.client, "check"), scope))
    assert row.status is BoundaryStatus.VALIDATED
    assert fake.requests == ["organization", "users", "subscribedSkus"]
    assert pilot.resolve(scope.client) == scope and fake.issued == 2
    fake.roles.clear()
    with pytest.raises(ValueError):
        pilot.resolve(scope.client)
    assert fake.issued == 2
    assert pilot._current(scope.client).status is BoundaryStatus.PENDING


@pytest.mark.parametrize("problem", ["tenant", "domain", "denied", "foreign_page", "unavailable"])
def test_preflight_rejects_invalid_reads(problem):
    fake = OfflineGraph(A, TARGETS[0][1])
    org = fake.resources["organization"]["value"][0]
    if problem == "tenant":
        org["id"] = B.tenant
    elif problem == "domain":
        org["verifiedDomains"] = []
    elif problem == "denied":
        fake.resources["users"] = {"error": "forbidden"}
    elif problem == "unavailable":
        def offline(**kwargs):
            raise TimeoutError
        fake.request = offline
    else:
        fake.resources["users"]["@odata.nextLink"] = "https://example.invalid/"
    pilot = LicensingPilot(APP, TARGETS, fake.probe(), clock=lambda: NOW)
    with pytest.raises((ValueError, TimeoutError)):
        pilot.complete(A.client, callback(pilot.begin(A.client, "test"), A))
    assert pilot._current(A.client).status is BoundaryStatus.PENDING
    assert "subscribedSkus" not in fake.requests
    if problem in ("domain", "tenant"):
        assert fake.requests == ["organization"]
