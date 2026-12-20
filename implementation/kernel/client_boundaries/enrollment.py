"""Stage one exact, whole-organization mapping using the existing boundary service.

This is a persistence/domain primitive, not a source of authority. Callers must
independently verify provider identity and the original governed approval before
committing the staged records. Importing this module does not grant or enroll
anything and does not open an authority store.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import secrets

from kernel.client_boundaries.contracts import ClientBoundary, OnboardingTransaction
from kernel.client_boundaries.repositories import (
    InMemoryClientBoundaryRepository, InMemoryOnboardingTransactionRepository,
)
from kernel.client_boundaries.service import ClientBoundaryService
from kernel.client_boundaries.state import OnboardingStateService


@dataclass(frozen=True)
class WholeOrganizationMapping:
    client_id: str
    provider: str
    external_tenant_id: str
    primary_domain: str
    profile: str
    application_id: str

    def __post_init__(self):
        for value in (self.client_id, self.provider, self.external_tenant_id,
                      self.primary_domain, self.profile, self.application_id):
            if (type(value) is not str or not 0 < len(value) <= 256
                    or value != value.strip() or any(c in value for c in "*?[]/\\")
                    or any(ord(c) < 32 for c in value)):
                raise ValueError("exact non-wildcard mapping identifiers required")
        if self.primary_domain != self.primary_domain.lower():
            raise ValueError("canonical primary domain required")
        if self.client_id == "0":
            raise ValueError("master/sentinel client may not be enrolled by this operation")


@dataclass(frozen=True)
class StagedEnrollment:
    boundary: ClientBoundary
    transaction: OnboardingTransaction


def stage_verified_mapping(mapping: WholeOrganizationMapping, *,
                           correlation_id: str, now: datetime) -> StagedEnrollment:
    # The ephemeral state is only the existing onboarding transaction protocol.
    # It is deliberately NOT the authentication or business approval evidence.
    boundaries = InMemoryClientBoundaryRepository()
    transactions = InMemoryOnboardingTransactionRepository()
    states = OnboardingStateService(signing_key=secrets.token_bytes(32),
                                    transactions=transactions, clock=lambda: now)
    service = ClientBoundaryService(boundaries=boundaries, transactions=transactions,
                                    state_service=states, clock=lambda: now)
    transaction, signed = service.begin_onboarding(
        client_id=mapping.client_id, provider=mapping.provider,
        primary_domain=mapping.primary_domain, profile=mapping.profile,
        application_id=mapping.application_id, correlation_id=correlation_id)
    pending = service.complete_onboarding(state=signed.value,
        external_tenant_id=mapping.external_tenant_id, consented_at=now)
    boundary = service.mark_validated(boundary_id=pending.id, validated_at=now)
    completed = transactions.get(transaction.id)
    if completed is None:
        raise RuntimeError("onboarding transaction missing after staging")
    return StagedEnrollment(boundary, replace(completed,
                            external_tenant_id=mapping.external_tenant_id))
