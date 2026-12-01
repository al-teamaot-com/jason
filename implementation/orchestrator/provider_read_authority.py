"""Governed standing authority matching for approved provider reads and
a narrowly opt-in subset of routine Autotask ticket writes.

This module does not authenticate users and does not grant authority by itself.

It interprets an explicitly persisted JKD-001 policy grant of the form:

    provider-read:<provider_id>

The grant is usable only when:
- the request is observe-only;
- the requested capability is registered;
- capability metadata explicitly marks it read_only=true;
- capability metadata explicitly marks it provider_neutral=true; and
- the named approved execution provider advertises that capability.

An independently opt-in AOT human technician ticket-write grant matches only
three active, MCP-enabled Autotask ticket capabilities with approved providers
and their established authenticated-imperative approval behavior. No direct
provider access, provider permissions, or autonomous write grants are added.

All identity, organization, client, permission ceiling, approval, effective-time,
status, audit, and execution-context controls remain inside JKD-001.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
from typing import Protocol

from kernel.capabilities import CapabilityRegistryService, CapabilityLifecycle
from kernel.capabilities.repository import CapabilityNotFoundError
from kernel.execution_providers import ExecutionProviderRegistryService
from kernel.execution_providers.repository import ProviderNotFoundError
from kernel.execution_providers.contracts import ProviderApproval, ProviderLifecycle, ProviderType
from kernel.identity_authority import AuthorityGrant, AuthorityRequest, IdentityRecord, PermissionMode


PROVIDER_READ_POLICY_PREFIX = "provider-read:"
AOT_TECHNICIAN_OPERATIONAL_READ_POLICY = "provider-read:aot-technician-operational-v1"

# Only existing Autotask service-ticket capabilities qualify for the first
# standing technician RW rollout. This is not a provider-wide permission.
AOT_TECHNICIAN_ROUTINE_AUTOTASK_WRITE_POLICY = (
    "routine-write:aot-technician-autotask-ticket-v1"
)
AOT_ROUTINE_AUTOTASK_WRITE_PROVIDERS = {
    "service.ticket.create": "autotask_ticket_create",
    "service.ticket.update": "autotask_ticket_update",
    "service.ticket.note.create": "autotask_internal_note",
}
AOT_ROUTINE_AUTOTASK_WRITE_CAPABILITIES = frozenset(
    AOT_ROUTINE_AUTOTASK_WRITE_PROVIDERS
)

# Separate opt-in standing policy for human-requested INTERNAL notes only.
# No ticket creation/update or autonomous principal inherits this permission.
AOT_STAFF_INTERNAL_NOTE_POLICY = "routine-write:aot-staff-internal-note-v1"
AOT_STAFF_INTERNAL_NOTE_CAPABILITY = "service.ticket.note.create"

# Some operational reads launch a provider-side diagnostic job rather than
# only retrieving stored information. AOT technicians may OBSERVE through these
# capabilities only if the approved catalog explicitly certifies the bounded,
# non-mutating provider execution path. Unknown active-execution reads do not
# inherit standing authority by presenting a generic read_only flag.
ACTIVE_EXECUTION_READ_CERTIFICATION_REQUIRED = frozenset({"endpoint.powershell.read"})


class ActiveIdentityReader(Protocol):
    def get(self, identity_id: str) -> IdentityRecord | None: ...


@dataclass(frozen=True, slots=True)
class GovernedProviderReadAuthorityMatcher:
    capabilities: CapabilityRegistryService
    providers: ExecutionProviderRegistryService
    identities: ActiveIdentityReader | None = None
    routine_write_enabled: bool = False
    internal_note_write_enabled: bool = False
    # Endpoint diagnostics launch a SYSTEM-context provider job; the ordinary
    # AOT human identity grant is not proof of technician membership. This
    # attester must be backed by a trusted, fresh source of technician roles;
    # it defaults to absent/deny rather than admitting every AOT employee.
    technician_diagnostic_member: Callable[[str], bool] | None = None
    # In a separately activated V4 approval policy, the privileged signer is
    # never an ordinary technician under the broad organization ticket-write
    # grant. The signed admin is still free to use specifically approved and
    # recorded *exact* grants under JKD-001, never by inheriting this policy.
    privileged_admin_principal_ids: frozenset[str] = frozenset()

    def matches(
        self,
        *,
        grant: AuthorityGrant,
        request: AuthorityRequest,
    ) -> bool:
        expression = grant.capability.strip()

        if expression == AOT_TECHNICIAN_ROUTINE_AUTOTASK_WRITE_POLICY:
            return self._matches_routine_autotask_write(grant=grant, request=request)
        if expression == AOT_STAFF_INTERNAL_NOTE_POLICY:
            return self._matches_routine_autotask_write(
                grant=grant, request=request, note_only=True,
            )

        if not expression.startswith(PROVIDER_READ_POLICY_PREFIX):
            return False

        provider_id = expression[len(PROVIDER_READ_POLICY_PREFIX):].strip()

        if not provider_id or request.requested_mode is not PermissionMode.OBSERVE:
            return False

        try:
            capability = self.capabilities.get_current(
                capability_name=request.capability
            )
        except CapabilityNotFoundError:
            return False

        if capability.metadata.get("read_only", "false").lower() != "true":
            return False
        if capability.metadata.get("provider_neutral", "false").lower() != "true":
            return False

        if expression == AOT_TECHNICIAN_OPERATIONAL_READ_POLICY:
            # AOT's standing technician-read policy follows newly registered
            # provider reads without another one-off grant. Active diagnostics
            # require an additional independently reviewed catalog certificate,
            # enforced again by the provider's command classifier before launch.
            if request.organization_id != "aot" or self.identities is None:
                return False
            active_diagnostic = (
                request.capability in ACTIVE_EXECUTION_READ_CERTIFICATION_REQUIRED
            )
            if active_diagnostic and (
                capability.lifecycle_status is not CapabilityLifecycle.ACTIVE
                or capability.metadata.get("standing_observe_certified") != "true"
                or capability.metadata.get("endpoint_state_mutation_allowed") != "false"
                or not capability.metadata.get("component_uid_fixed_server_side")
            ):
                return False
            principal = self.identities.get(request.principal_id)
            if (principal is None or principal.status != "active"
                    or principal.organization_id != "aot"
                    or principal.identity_type not in ("human", "person")):
                return False
            if active_diagnostic:
                if self.technician_diagnostic_member is None:
                    return False
                try:
                    if self.technician_diagnostic_member(request.principal_id) is not True:
                        return False
                except Exception:
                    # Directory outage, stale membership or untrusted input
                    # must not increase access to remote SYSTEM-context jobs.
                    return False
            return any(
                request.capability in provider.capabilities
                and provider.provider_type is ProviderType.EXTERNAL_CONNECTOR
                and provider.lifecycle_status is ProviderLifecycle.AVAILABLE
                and provider.approval_status in (
                    ProviderApproval.APPROVED, ProviderApproval.PILOT
                )
                and (
                    not active_diagnostic
                    or (
                        provider.metadata.get("standing_observe_certified") == "true"
                        and provider.metadata.get("endpoint_state_read_only") == "true"
                    )
                )
                for provider in self.providers.list_all()
            )

        # Historical explicit per-provider grants are unaffected.
        try:
            provider = self.providers.get(provider_id)
        except ProviderNotFoundError:
            return False
        return request.capability in provider.capabilities

    def _matches_routine_autotask_write(
        self, *, grant: AuthorityGrant, request: AuthorityRequest,
        note_only: bool = False,
    ) -> bool:
        """Standing AOT ticket writes, retaining exact JKD-001 approval checks.

        The MCP path interprets a direct authenticated imperative only for
        capabilities that explicitly declare that behavior. It still creates
        an exact, short-lived, auditable approval and binds the provider plan.
        No autonomous/service principal inherits this standing write grant.
        """
        if (
            not (self.internal_note_write_enabled if note_only else self.routine_write_enabled)
            or request.organization_id != "aot"
            or request.client_id is not None
            or request.principal_id in self.privileged_admin_principal_ids
            or request.requested_mode is not PermissionMode.EXECUTE
            or (request.capability != AOT_STAFF_INTERNAL_NOTE_CAPABILITY if note_only
                else request.capability not in AOT_ROUTINE_AUTOTASK_WRITE_CAPABILITIES)
            or grant.subject_id != "organization:aot"
            or grant.organization_id != "aot"
            or grant.client_id is not None
            or grant.permission is not PermissionMode.EXECUTE
            or grant.approval_required is not True
            or self.identities is None
        ):
            return False

        principal = self.identities.get(request.principal_id)
        if (
            principal is None or principal.status != "active"
            or principal.organization_id != "aot"
            or principal.identity_type not in ("human", "person")
        ):
            return False
        try:
            capability = self.capabilities.get_current(
                capability_name=request.capability
            )
        except CapabilityNotFoundError:
            return False
        if (
            capability.lifecycle_status.value != "active"
            or capability.approval.required is not True
            or capability.metadata.get("write_capability") != "true"
            or capability.metadata.get("mcp_action_enabled") != "true"
            or capability.metadata.get(
                "conversation_authenticated_imperative_is_approval"
            ) != "true"
        ):
            return False
        return any(
            request.capability in provider.capabilities
            and provider.provider_type is ProviderType.EXTERNAL_CONNECTOR
            and provider.lifecycle_status is ProviderLifecycle.AVAILABLE
            and provider.approval_status in (
                ProviderApproval.APPROVED, ProviderApproval.PILOT
            )
            and provider.provider_id == AOT_ROUTINE_AUTOTASK_WRITE_PROVIDERS[
                request.capability
            ]
            for provider in self.providers.list_all()
        )
