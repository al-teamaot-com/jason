from datetime import datetime, timedelta, timezone
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest

from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext, ConnectorRequest
from kernel.client_boundaries import BoundaryStatus
from jason_runtime.datto_edr_scan_execution import (
    DATTO_EDR_PROVIDER_CAPABILITY,
    DATTO_EDR_TECHNICIAN_SCAN_PROFILE,
    DATTO_EDR_SCAN_PROFILE_ENV,
    _capability_definition,
    _configured_scan_profile,
    DattoEdrScanConnector,
    DattoEdrScanRateLimitedError,
    DattoEdrScanVerificationError,
)

RESOURCE_ID = "69571572-83f7-1e33-9cdf-01717d4e74a4"
AGENT_ID = "0cf9b495-879b-4b6c-8c60-ac229e01d136"


class Secrets:
    def resolve(self, logical_name, context):
        assert logical_name == "datto_edr.execution"
        return {
            "api_url": "https://tenant.example/api",
            "api_token": "synthetic-token",
        }


class Audit:
    def record(self, *args):
        pass


class Transport:
    def __init__(self, agent):
        self.agent = dict(agent)
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["method"] == "GET":
            return [dict(self.agent)]
        if kwargs["method"] == "POST":
            return {"id": "task-123"}
        raise AssertionError(kwargs["method"])


def request(scan_type="quick", client_id=None):
    return ConnectorRequest(
        context=ConnectorContext(
            correlation_id="corr",
            principal_id="person-al",
            organization_id="aot",
            client_id=client_id,
            capability=DATTO_EDR_PROVIDER_CAPABILITY,
            mode="execute",
        ),
        arguments={
            "resource_id": RESOURCE_ID,
            "agent_id": AGENT_ID,
            "scan_type": scan_type,
        },
    )


def healthy_agent(**overrides):
    data = {
        "id": AGENT_ID,
        "deviceId": RESOURCE_ID,
        "hasAvLicense": True,
        "dattoAvEnabled": True,
        "scanStatus": "completed",
        "lastAvScanTime": (
            datetime.now(timezone.utc) - timedelta(hours=2)
        ).isoformat(),
    }
    data.update(overrides)
    return data


def test_quick_scan_uses_exact_datto_payload():
    transport = Transport(healthy_agent())
    connector = DattoEdrScanConnector(
        secrets=Secrets(),
        transport=transport,
        audit=Audit(),
    )

    result = connector.execute(request("quick"))

    assert [c["method"] for c in transport.calls] == ["GET", "POST"]
    payload = transport.calls[1]["json"]
    assert payload["where"] == {"and": [{"id": [AGENT_ID]}]}
    assert payload["taskName"] == "Scan - AV Quick"
    assert payload["options"]["diskScan"] is True
    assert payload["options"]["quickScan"] is True
    assert payload["options"]["fullScan"] is False
    assert payload["options"]["forensicScan"] is False
    assert payload["options"]["installed"] is True
    assert result.data["task_id"] == "task-123"


def test_full_scan_is_mutually_exclusive():
    transport = Transport(healthy_agent())
    connector = DattoEdrScanConnector(
        secrets=Secrets(),
        transport=transport,
        audit=Audit(),
    )
    connector.execute(request("full"))
    payload = transport.calls[1]["json"]
    assert payload["taskName"] == "Scan - AV Full"
    assert payload["options"]["quickScan"] is False
    assert payload["options"]["fullScan"] is True


def test_scan_fails_closed_on_device_mismatch():
    transport = Transport(healthy_agent(deviceId="different"))
    connector = DattoEdrScanConnector(
        secrets=Secrets(),
        transport=transport,
        audit=Audit(),
    )
    with pytest.raises(DattoEdrScanVerificationError, match="device UID"):
        connector.execute(request())
    assert [c["method"] for c in transport.calls] == ["GET"]


def test_scan_enforces_one_hour_guard():
    transport = Transport(
        healthy_agent(
            lastAvScanTime=(
                datetime.now(timezone.utc) - timedelta(minutes=20)
            ).isoformat()
        )
    )
    connector = DattoEdrScanConnector(
        secrets=Secrets(),
        transport=transport,
        audit=Audit(),
    )
    with pytest.raises(DattoEdrScanRateLimitedError):
        connector.execute(request())
    assert [c["method"] for c in transport.calls] == ["GET"]


def test_scan_refuses_when_provider_reports_in_progress():
    transport = Transport(healthy_agent(scanStatus="in-progress"))
    connector = DattoEdrScanConnector(
        secrets=Secrets(),
        transport=transport,
        audit=Audit(),
    )
    with pytest.raises(DattoEdrScanVerificationError, match="already in progress"):
        connector.execute(request())
    assert [c["method"] for c in transport.calls] == ["GET"]

CLIENT = "test-client"
PROVIDER_ORG = "test-edr-org"


class Boundaries:
    def __init__(self):
        self.boundary = SimpleNamespace(
            id="test-boundary", client_id=CLIENT, provider="datto_edr",
            external_tenant_id=PROVIDER_ORG, external_scope_ids=(),
            status=BoundaryStatus.VALIDATED, validated_at=datetime.now(timezone.utc),
        )
        self.reverse = self.boundary

    def find_active_for_client(self, *, client_id, provider):
        if self.boundary and client_id == self.boundary.client_id and provider == self.boundary.provider:
            return self.boundary
        return None

    def find_active_for_external_tenant(self, *, provider, external_tenant_id):
        if self.reverse and provider == self.reverse.provider and external_tenant_id == self.reverse.external_tenant_id:
            return self.reverse
        return None


def scoped_scan(transport, boundaries):
    return DattoEdrScanConnector(secrets=Secrets(), transport=transport, audit=Audit(),
                                 boundaries=boundaries, scoped=True)


def test_technician_profile_preserves_legacy_until_explicitly_selected(monkeypatch):
    monkeypatch.delenv(DATTO_EDR_SCAN_PROFILE_ENV, raising=False)
    assert _configured_scan_profile() == ""
    legacy = _capability_definition(now=datetime.now(timezone.utc))
    assert legacy.approval.approver_classes == ("owner",)
    assert not legacy.client_isolation_required
    monkeypatch.setenv(DATTO_EDR_SCAN_PROFILE_ENV, DATTO_EDR_TECHNICIAN_SCAN_PROFILE)
    assert _configured_scan_profile() == DATTO_EDR_TECHNICIAN_SCAN_PROFILE
    scoped = _capability_definition(now=datetime.now(timezone.utc), scoped=True)
    assert scoped.approval.required and scoped.client_isolation_required
    assert scoped.tenant_isolation_required
    assert scoped.approval.approver_classes == ("technician",)
    assert scoped.metadata["client_context_selector"] == "jason_client_id"
    assert scoped.metadata["scan_approval_policy"] == "authenticated_technician_per_run"
    assert scoped.metadata["conversation_authenticated_imperative_is_approval"] == "false"


def test_scoped_full_scan_binds_client_organization_before_provider_mutation():
    transport = Transport(healthy_agent(organizationId=PROVIDER_ORG))
    connector = scoped_scan(transport, Boundaries())
    prepared = connector.prepare_governed_execution(request("full", CLIENT))
    assert prepared.parameters["client_id"] == CLIENT
    assert prepared.parameters["edr_organization_id"] == PROVIDER_ORG
    assert json.loads(transport.calls[0]["params"]["filter"])["where"] == {
        "id": AGENT_ID, "organizationId": PROVIDER_ORG,
    }
    result = connector.execute_governed_execution(prepared)
    assert [c["method"] for c in transport.calls] == ["GET", "POST"]
    assert transport.calls[-1]["json"]["options"]["fullScan"] is True
    assert result.data["provider_accepted"] is True


@pytest.mark.parametrize("client_id", [None, "different-client"])
def test_scoped_scan_denies_unmapped_client_before_provider_access(client_id):
    transport = Transport(healthy_agent(organizationId=PROVIDER_ORG))
    with pytest.raises(ConnectorAuthorizationError):
        scoped_scan(transport, Boundaries()).execute(request("full", client_id))
    assert transport.calls == []


@pytest.mark.parametrize("bad_organization", [None, "", "different-org"])
def test_scoped_scan_denies_wrong_provider_organization(bad_organization):
    transport = Transport(healthy_agent(organizationId=bad_organization))
    with pytest.raises(DattoEdrScanVerificationError, match="client organization"):
        scoped_scan(transport, Boundaries()).execute(request("full", CLIENT))
    assert [c["method"] for c in transport.calls] == ["GET"]


@pytest.mark.parametrize("bad_state", [BoundaryStatus.PENDING, BoundaryStatus.REVOKED,
                                      BoundaryStatus.OFFBOARDED])
def test_scoped_scan_denies_nonvalidated_boundary(bad_state):
    boundaries = Boundaries()
    boundaries.boundary.status = bad_state
    transport = Transport(healthy_agent(organizationId=PROVIDER_ORG))
    with pytest.raises(ConnectorAuthorizationError):
        scoped_scan(transport, boundaries).execute(request("full", CLIENT))
    assert transport.calls == []


def test_scoped_scan_denies_location_only_boundary_and_reverse_conflict():
    transport = Transport(healthy_agent(organizationId=PROVIDER_ORG))
    boundaries = Boundaries()
    boundaries.boundary.external_scope_ids = ("specific-location",)
    with pytest.raises(ConnectorAuthorizationError):
        scoped_scan(transport, boundaries).execute(request("full", CLIENT))
    boundaries.boundary.external_scope_ids = ()
    boundaries.reverse = SimpleNamespace(**{**vars(boundaries.boundary), "client_id": "another-client"})
    with pytest.raises(ConnectorAuthorizationError):
        scoped_scan(transport, boundaries).execute(request("full", CLIENT))
    assert transport.calls == []


def test_scoped_scan_rechecks_boundary_and_bound_plan_immediately_before_post():
    transport = Transport(healthy_agent(organizationId=PROVIDER_ORG))
    boundaries = Boundaries()
    connector = scoped_scan(transport, boundaries)
    prepared = connector.prepare_governed_execution(request("full", CLIENT))
    with pytest.raises(PermissionError, match="parameters changed"):
        connector.execute_governed_execution(replace(prepared, parameters={
            **prepared.parameters, "edr_organization_id": "different-org"}))
    boundaries.boundary.status = BoundaryStatus.REVOKED
    with pytest.raises(ConnectorAuthorizationError):
        connector.execute_governed_execution(prepared)
    assert [c["method"] for c in transport.calls] == ["GET"]
