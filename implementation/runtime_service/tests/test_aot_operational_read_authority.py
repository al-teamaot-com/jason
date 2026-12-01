import pytest
from kernel.identity_authority import (
    AuthorityGrant, IdentityAuthorityService, InMemoryIdentityRepository,
    InMemoryAuthorityGrantRepository, InMemoryApprovalRepository, PermissionMode,
)
from jason_runtime.aot_operational_read_authority import (
    AOT_TECHNICIAN_READ_GRANT_ID,
    AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV,
    AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE,
    configured_aot_technician_diagnostic_read,
    ensure_aot_technician_read_authority,
)
from orchestrator.provider_read_authority import AOT_TECHNICIAN_OPERATIONAL_READ_POLICY


def authority():
    return IdentityAuthorityService(
        identities=InMemoryIdentityRepository(),
        grants=InMemoryAuthorityGrantRepository(),
        approvals=InMemoryApprovalRepository(),
    )


def test_new_standing_read_grant_is_idempotent_and_observe_only():
    service = authority()
    assert ensure_aot_technician_read_authority(service)
    assert not ensure_aot_technician_read_authority(service)
    grant = service.grants.get(AOT_TECHNICIAN_READ_GRANT_ID)
    assert grant.subject_id == "organization:aot"
    assert grant.capability == AOT_TECHNICIAN_OPERATIONAL_READ_POLICY
    assert grant.organization_id == "aot"
    assert grant.client_id is None
    assert grant.permission is PermissionMode.OBSERVE
    assert grant.approval_required is False


def test_conflicting_authority_grant_fails_closed_without_overwrite():
    service = authority()
    conflict = AuthorityGrant(
        grant_id=AOT_TECHNICIAN_READ_GRANT_ID,
        subject_id="organization:aot",capability="different.read",organization_id="aot",
        client_id=None,permission=PermissionMode.EXECUTE,approval_required=True,
    )
    service.grants.put(conflict)
    with pytest.raises(RuntimeError, match="conflicts"):
        ensure_aot_technician_read_authority(service)
    assert service.grants.get(AOT_TECHNICIAN_READ_GRANT_ID) == conflict


def test_readonly_diagnostic_profile_is_opt_in_and_unknown_version_fails_closed(monkeypatch):
    monkeypatch.delenv(AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV, raising=False)
    assert configured_aot_technician_diagnostic_read() is False
    monkeypatch.setenv(AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV,
                       AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE)
    assert configured_aot_technician_diagnostic_read() is True
    monkeypatch.setenv(AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV, "arbitrary-shell")
    with pytest.raises(ValueError, match="unknown AOT"):
        configured_aot_technician_diagnostic_read()


def test_two_aot_human_technicians_get_bounded_read_without_per_run_approval(monkeypatch):
    from datetime import datetime, timezone
    from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
    from kernel.execution_providers import (
        ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
        ProviderApproval,
    )
    from kernel.identity_authority import (
        AuthorityOutcome, AuthorityRequest, IdentityRecord,
    )
    from orchestrator.provider_read_authority import GovernedProviderReadAuthorityMatcher
    from jason_runtime import datto_powershell_read as component

    monkeypatch.setenv(component.DATTO_POWERSHELL_READ_PROFILE_ENV,
                       component.DATTO_POWERSHELL_READ_PROFILE)
    monkeypatch.setattr(component, "_component_is_configured", lambda: True)
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    component.register_datto_powershell_read_runtime_foundation(
        capabilities=capabilities, providers=providers, now=datetime.now(timezone.utc),
    )
    identities = InMemoryIdentityRepository()
    for principal, kind, org, status in (
        ("person-aot-tech-one", "human", "aot", "active"),
        ("person-aot-tech-two", "person", "aot", "active"),
        ("person-aot-disabled", "human", "aot", "disabled"),
        ("worker-aot", "service", "aot", "active"),
        ("person-foreign", "human", "other", "active"),
    ):
        identities.put(IdentityRecord(principal, kind, org, status))

    authority = IdentityAuthorityService(
        identities=identities, grants=InMemoryAuthorityGrantRepository(),
        approvals=InMemoryApprovalRepository(),
        capability_matcher=GovernedProviderReadAuthorityMatcher(
            capabilities=capabilities, providers=providers, identities=identities,
            technician_diagnostic_read_enabled=True,
        ),
    )
    ensure_aot_technician_read_authority(authority)

    def check(principal, *, mode=PermissionMode.OBSERVE, org="aot", client=None):
        return authority.evaluate(AuthorityRequest(
            "r-"+principal, "corr-"+principal, principal, org, client,
            component.ENDPOINT_POWERSHELL_READ, mode, "microsoft_entra",
        ))

    for human in ("person-aot-tech-one", "person-aot-tech-two"):
        decision = check(human)
        assert decision.outcome is AuthorityOutcome.ALLOWED
        assert decision.execution_context.approval_required is False
        assert decision.execution_context.maximum_mode is PermissionMode.OBSERVE

    for principal in ("person-aot-disabled", "worker-aot", "person-foreign", "unknown"):
        assert check(principal).outcome is not AuthorityOutcome.ALLOWED
    assert check("person-aot-tech-one", mode=PermissionMode.EXECUTE).outcome is not AuthorityOutcome.ALLOWED
    assert check("person-aot-tech-one", client="client-foreign").outcome is not AuthorityOutcome.ALLOWED
    assert check("person-aot-tech-one", org="other").outcome is not AuthorityOutcome.ALLOWED

    # The same existing group grant remains passive unless a separately
    # reviewed host profile enables this exact safe diagnostic transport.
    from dataclasses import replace
    inactive_matcher = replace(
        authority.capability_matcher, technician_diagnostic_read_enabled=False,
    )
    assert not inactive_matcher.matches(
        grant=authority.grants.get(AOT_TECHNICIAN_READ_GRANT_ID),
        request=AuthorityRequest(
            "r-inactive", "corr-inactive", "person-aot-tech-one", "aot", None,
            component.ENDPOINT_POWERSHELL_READ, PermissionMode.OBSERVE,
            "microsoft_entra",
        ),
    )
