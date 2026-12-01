"""No standing SYSTEM-context observation without a fresh AOT technician proof."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from kernel.client_boundaries import BoundaryStatus
from jason_runtime.aot_technician_diagnostic_entitlement import (
    AOTTechnicianDiagnosticGroupEntitlement,
)

TENANT = "eae249c9-74cf-448c-9a29-30e5c3d5feaa"
GROUP = "d13b19cf-72ea-4a98-b77c-ecb333f68b43"
PERSON = "5cb69b3e-e327-40da-8bb4-06d7de1d827c"
PRINCIPAL = "person-entra-" + UUID(PERSON).hex


class Boundaries:
    def __init__(self):
        self.boundary = SimpleNamespace(
            status=BoundaryStatus.VALIDATED,
            client_id="client-aot-internal", external_tenant_id=TENANT,
            profile="group-read", consented_at="2026-12-01T15:00:00Z",
            validated_at="2026-12-01T15:00:00Z",
        )
        self.calls = []

    def find_active_for_external_tenant(self, *, provider, external_tenant_id):
        self.calls.append((provider, external_tenant_id))
        return self.boundary


class Reader:
    def __init__(self):
        self.group = {"id": GROUP, "securityEnabled": True,
                      "groupTypes": [], "isAssignableToRole": False}
        self.user = {"id": PERSON, "accountEnabled": True}
        self.member = True
        self.calls = []

    def read_group(self, *, tenant_id, group_id):
        self.calls.append(("group", tenant_id, group_id))
        return self.group

    def read_user(self, *, tenant_id, user_id):
        self.calls.append(("user", tenant_id, user_id))
        return self.user

    def is_member(self, *, tenant_id, group_id, user_id):
        self.calls.append(("member", tenant_id, group_id, user_id))
        return self.member


def setup():
    boundaries, reader = Boundaries(), Reader()
    checker = AOTTechnicianDiagnosticGroupEntitlement(
        tenant_id=TENANT, group_id=GROUP, boundaries=boundaries, reader=reader,
    )
    return checker, boundaries, reader


def test_exact_active_member_of_validated_aot_security_group():
    checker, boundaries, reader = setup()
    assert checker(PRINCIPAL) is True
    assert boundaries.calls == [("microsoft_graph_group_read", TENANT)]
    assert reader.calls == [("group", TENANT, GROUP),
                            ("user", TENANT, PERSON),
                            ("member", TENANT, GROUP, PERSON)]


def test_role_revocation_is_checked_again_not_cached():
    checker, _, reader = setup()
    assert checker(PRINCIPAL)
    reader.member = False
    assert checker(PRINCIPAL) is False
    assert len([x for x in reader.calls if x[0] == "member"]) == 2


@pytest.mark.parametrize("identity", [
    "", "person-al", "jason-autonomy-worker", "person-entra-abc", None,
    "person-entra-" + UUID(PERSON).hex + "-spoofed",
])
def test_unverified_principal_cannot_query_group(identity):
    checker, boundaries, reader = setup()
    assert checker(identity) is False
    assert not boundaries.calls
    assert not reader.calls


@pytest.mark.parametrize("override", [
    {"status": BoundaryStatus.REVOKED},
    {"client_id": "client-other"},
    {"profile": "directory-read"},
    {"consented_at": None},
    {"validated_at": None},
    {"external_tenant_id": "other"},
])
def test_wrong_or_unvalidated_client_scope_denies_before_graph(override):
    checker, boundaries, reader = setup()
    for key, value in override.items():
        setattr(boundaries.boundary, key, value)
    assert checker(PRINCIPAL) is False
    assert reader.calls == []


@pytest.mark.parametrize("override", [
    {"id": "other"}, {"securityEnabled": False},
    {"groupTypes": ["Unified"]}, {"isAssignableToRole": True},
    {"securityEnabled": None},
])
def test_wrong_group_type_or_identity_denies(override):
    checker, _, reader = setup()
    reader.group.update(override)
    assert checker(PRINCIPAL) is False
    assert not any(x[0] == "member" for x in reader.calls)


@pytest.mark.parametrize("override", [
    {"id": "other"}, {"accountEnabled": False}, {"accountEnabled": None},
])
def test_inactive_or_mismatched_user_denied(override):
    checker, _, reader = setup()
    reader.user.update(override)
    assert checker(PRINCIPAL) is False
    assert not any(x[0] == "member" for x in reader.calls)


def test_graph_failure_propagates_to_outer_fail_closed_matcher():
    checker, _, reader = setup()
    def unavailable(**_):
        raise PermissionError("Graph temporarily unavailable")
    reader.read_group = unavailable
    with pytest.raises(PermissionError, match="Graph temporarily unavailable"):
        checker(PRINCIPAL)


@pytest.mark.parametrize("bad", ["", "*", "not-a-guid", "d13b19cf-72ea-4a98-b77c-ecb333f68b43 extra"])
def test_invalid_group_id_is_rejected_before_reader_construction(bad):
    _, boundaries, reader = setup()
    with pytest.raises(ValueError):
        AOTTechnicianDiagnosticGroupEntitlement(
            tenant_id=TENANT, group_id=bad, boundaries=boundaries, reader=reader,
        )


def test_optional_config_does_not_enable_remote_jobs_by_default(monkeypatch):
    from jason_runtime import aot_technician_diagnostic_entitlement as module
    calls = []
    monkeypatch.setattr(module, "build_aot_technician_diagnostic_entitlement",
                        lambda **kw: calls.append(kw))
    result = module.configured_aot_technician_diagnostic_entitlement(
        environment={}, boundaries=Boundaries(), transport=object(),
        openbao_url="http://openbao:8200",
    )
    assert result is None
    assert calls == []


@pytest.mark.parametrize("environment", [
    {"JASON_AOT_TECHNICIAN_DIAGNOSTIC_GROUP_ID": GROUP},
    {"JASON_AOT_TECHNICIAN_DIAGNOSTIC_TENANT_ID": TENANT},
    {"JASON_AOT_TECHNICIAN_DIAGNOSTIC_GROUP_ID": GROUP,
     "JASON_AOT_TECHNICIAN_DIAGNOSTIC_TENANT_ID": TENANT,
     "JASON_MCP_ENTRA_TENANT_ID": "b32abce3-b095-4812-8d31-1cfa975c205d"},
])
def test_incomplete_or_wrong_tenant_configuration_denies_source_activation(monkeypatch, environment):
    from jason_runtime import aot_technician_diagnostic_entitlement as module
    calls = []
    monkeypatch.setattr(module, "build_aot_technician_diagnostic_entitlement",
                        lambda **kw: calls.append(kw))
    result = module.configured_aot_technician_diagnostic_entitlement(
        environment=environment, boundaries=Boundaries(),
        transport=object(), openbao_url="http://openbao:8200",
    )
    assert result is None
    assert calls == []


def test_complete_config_reuses_approved_group_read_appprofile(monkeypatch):
    from jason_runtime import aot_technician_diagnostic_entitlement as module
    calls = []
    sentinel = object()
    def checked_build(**kwargs):
        calls.append(kwargs)
        return sentinel
    monkeypatch.setattr(module, "build_aot_technician_diagnostic_entitlement", checked_build)
    result = module.configured_aot_technician_diagnostic_entitlement(
        environment={
            "JASON_AOT_TECHNICIAN_DIAGNOSTIC_GROUP_ID": GROUP,
            "JASON_AOT_TECHNICIAN_DIAGNOSTIC_TENANT_ID": TENANT,
            "JASON_MCP_ENTRA_TENANT_ID": TENANT,
        },
        boundaries=Boundaries(), transport=object(),
        openbao_url="http://openbao:8200",
    )
    assert result is sentinel
    assert len(calls) == 1
    assert calls[0]["group_id"] == GROUP
    assert calls[0]["tenant_id"] == TENANT
    assert calls[0]["role_id_path"].as_posix().endswith("/microsoft-group-read/role_id")
    assert calls[0]["secret_id_path"].as_posix().endswith("/microsoft-group-read/secret_id")


def test_invalid_config_uuid_cannot_activate(monkeypatch):
    from jason_runtime import aot_technician_diagnostic_entitlement as module
    result = module.configured_aot_technician_diagnostic_entitlement(
        environment={
            "JASON_AOT_TECHNICIAN_DIAGNOSTIC_GROUP_ID": "not-a-guid",
            "JASON_AOT_TECHNICIAN_DIAGNOSTIC_TENANT_ID": TENANT,
        },
        boundaries=Boundaries(), transport=object(),
        openbao_url="http://openbao:8200",
    )
    assert result is None
