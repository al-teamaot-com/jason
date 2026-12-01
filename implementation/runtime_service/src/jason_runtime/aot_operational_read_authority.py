"""Standing observe-only provider reads for authenticated AOT human staff.

Owner policy (2026-10-28): operational information/status from Datto RMM,
Datto EDR/AV, BackupIQ, Autotask, IT Glue, Microsoft 365 and other approved
read-only external providers must be available without individual read grants.
This policy never grants mutation, remote script execution, credentials, or
access beyond source-side data authorization and logged-in organization scope.
"""

import os

from kernel.identity_authority import AuthorityGrant, PermissionMode
from orchestrator.provider_read_authority import AOT_TECHNICIAN_OPERATIONAL_READ_POLICY


AOT_TECHNICIAN_READ_GRANT_ID = "grant-aot-human-operational-provider-observe-v1"

# An active endpoint shell has side effects (a Datto diagnostic job) even when
# its reviewed command is observational. This host-only release-selected profile
# is opt-in; there is no caller-supplied role, flag or per-command override.
AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV = (
    "JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE"
)
AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE = "bounded-endpoint-observe-v1"


def configured_aot_technician_diagnostic_read() -> bool:
    profile = os.environ.get(AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE_ENV, "").strip().casefold()
    if not profile:
        return False
    if profile != AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE:
        raise ValueError("unknown AOT bounded technician diagnostic read profile")
    return True



def ensure_aot_technician_read_authority(identity_authority) -> bool:
    """Create the single standing AOT policy idempotently; conflicts fail closed."""
    grant = AuthorityGrant(
        grant_id=AOT_TECHNICIAN_READ_GRANT_ID,
        subject_id="organization:aot",
        capability=AOT_TECHNICIAN_OPERATIONAL_READ_POLICY,
        organization_id="aot",
        client_id=None,
        permission=PermissionMode.OBSERVE,
        approval_required=False,
        status="active",
    )
    existing = identity_authority.grants.get(grant.grant_id)
    if existing is None:
        identity_authority.grants.put(grant)
        return True
    if existing != grant:
        raise RuntimeError("AOT technician read-only grant conflicts with immutable policy")
    return False
