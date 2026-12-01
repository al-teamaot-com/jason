"""AOT standing read-only endpoint diagnostics require no one-off tech grants."""

from datetime import datetime, timezone

import pytest
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry, ProviderApproval,
)
from kernel.identity_authority import (
    AuthorityOutcome, AuthorityRequest, IdentityAuthorityService, IdentityRecord,
    InMemoryIdentityRepository, InMemoryAuthorityGrantRepository,
    InMemoryApprovalRepository, PermissionMode,
)
from jason_runtime.aot_operational_read_authority import ensure_aot_technician_read_authority
from jason_runtime import datto_powershell_read as powershell
from orchestrator.provider_read_authority import GovernedProviderReadAuthorityMatcher


def setup_technicians(monkeypatch, *, enabled=True, technician_member=None):
    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    identities = InMemoryIdentityRepository()
    for principal, kind, org, status in (
        ("tech-a", "human", "aot", "active"),
        ("tech-b", "human", "aot", "active"),
        ("inactive-tech", "human", "aot", "disabled"),
        ("foreign-tech", "human", "other", "active"),
        ("jason-worker", "service", "aot", "active"),
    ):
        identities.put(IdentityRecord(principal, kind, org, status))
    if enabled:
        monkeypatch.setenv(powershell.DATTO_POWERSHELL_READ_PROFILE_ENV,
                           powershell.DATTO_POWERSHELL_READ_PROFILE)
        monkeypatch.setattr(powershell, "_component_is_configured", lambda: True)
    else:
        monkeypatch.delenv(powershell.DATTO_POWERSHELL_READ_PROFILE_ENV, raising=False)
    powershell.register_datto_powershell_read_runtime_foundation(
        capabilities=capabilities, providers=providers, now=datetime.now(timezone.utc))
    if technician_member is None:
        technician_member = lambda principal: principal in ("tech-a", "tech-b")
    matcher = GovernedProviderReadAuthorityMatcher(
        capabilities, providers, identities,
        technician_diagnostic_member=technician_member,
    )
    authority = IdentityAuthorityService(
        identities=identities, grants=InMemoryAuthorityGrantRepository(),
        approvals=InMemoryApprovalRepository(), capability_matcher=matcher,
    )
    assert ensure_aot_technician_read_authority(authority)
    return authority, providers, capabilities


def decision(authority, principal, *, capability="endpoint.powershell.read",
             mode=PermissionMode.OBSERVE, client_id=None, org="aot"):
    return authority.evaluate(AuthorityRequest(
        request_id="tech-read-1", correlation_id="tech-read-corr-1", principal_id=principal,
        organization_id=org, client_id=client_id, capability=capability,
        requested_mode=mode, authentication_assurance="microsoft_entra",
    ))


@pytest.mark.parametrize("principal", ("tech-a", "tech-b"))
def test_authenticated_technicians_can_observe_classified_endpoint_state(monkeypatch, principal):
    authority, _, _ = setup_technicians(monkeypatch)
    result = decision(authority, principal)
    assert result.outcome is AuthorityOutcome.ALLOWED
    assert result.execution_context is not None
    assert result.execution_context.maximum_mode is PermissionMode.OBSERVE
    assert result.execution_context.approval_required is False


@pytest.mark.parametrize("principal", ("inactive-tech", "foreign-tech", "jason-worker", "unknown"))
def test_untrusted_identity_does_not_inherit_technician_powershell(monkeypatch, principal):
    authority, _, _ = setup_technicians(monkeypatch)
    assert decision(authority, principal).outcome in (
        AuthorityOutcome.DENIED, AuthorityOutcome.INDETERMINATE)


def test_standing_read_never_grants_write_or_cross_client_scope(monkeypatch):
    authority, _, _ = setup_technicians(monkeypatch)
    assert decision(authority, "tech-a", mode=PermissionMode.EXECUTE).outcome is AuthorityOutcome.DENIED
    assert decision(authority, "tech-a", client_id="client-without-grant").outcome is AuthorityOutcome.DENIED
    assert decision(authority, "tech-a", org="other").outcome is AuthorityOutcome.DENIED


def test_disabled_provider_cannot_receive_new_standing_authority(monkeypatch):
    authority, providers, _ = setup_technicians(monkeypatch)
    providers.set_approval(provider_id=powershell.DATTO_RMM_POWERSHELL_READ_PROVIDER,
                           approval_status=ProviderApproval.BLOCKED)
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_profile_not_active_cannot_receive_new_standing_authority(monkeypatch):
    authority, _, _ = setup_technicians(monkeypatch, enabled=False)
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_missing_certification_does_not_get_standing_read(monkeypatch):
    from dataclasses import replace
    authority, _, capabilities = setup_technicians(monkeypatch)
    current = capabilities.get_current(capability_name=powershell.ENDPOINT_POWERSHELL_READ)
    monkeypatch.setattr(capabilities, "get_current", lambda capability_name: replace(
        current, metadata={**current.metadata, "standing_observe_certified": "false"},
    ))
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_no_verified_technician_attestation_denies_remote_diagnostics(monkeypatch):
    authority, _, _ = setup_technicians(monkeypatch, technician_member=lambda _: False)
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_revoked_technician_membership_immediately_denies_new_reads(monkeypatch):
    eligible = {"tech-a", "tech-b"}
    authority, _, _ = setup_technicians(
        monkeypatch, technician_member=lambda principal: principal in eligible,
    )
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.ALLOWED
    eligible.remove("tech-a")
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED
    assert decision(authority, "tech-b").outcome is AuthorityOutcome.ALLOWED


def test_technician_entitlement_provider_error_fails_closed(monkeypatch):
    def unavailable(_):
        raise RuntimeError("directory unavailable")
    authority, _, _ = setup_technicians(monkeypatch, technician_member=unavailable)
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_default_runtime_matcher_cannot_authorize_without_role_source(monkeypatch):
    authority, providers, capabilities = setup_technicians(monkeypatch)
    authority.capability_matcher = GovernedProviderReadAuthorityMatcher(
        capabilities, providers, authority.identities,
    )
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED


def test_inactive_capability_cannot_use_certified_diagnostic_grant(monkeypatch):
    from dataclasses import replace
    from kernel.capabilities import CapabilityLifecycle
    authority, _, capabilities = setup_technicians(monkeypatch)
    current = capabilities.get_current(capability_name=powershell.ENDPOINT_POWERSHELL_READ)
    monkeypatch.setattr(capabilities, "get_current", lambda capability_name: replace(
        current, lifecycle_status=CapabilityLifecycle.BUILDING,
    ))
    assert decision(authority, "tech-a").outcome is AuthorityOutcome.DENIED
