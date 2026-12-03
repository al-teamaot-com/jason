"""Compatibility import of the shared, Root-custodied Owner policy reader."""
from kernel.owner_authorization_policy import (
    POLICY_PATH, POLICY_ID, CURRENT_ACTIVATION, REQUIRED, OwnerPolicyError,
    OwnerPolicy, validate_policy, _deny, _uuid, _object,
)
from kernel.owner_authorization_policy import read_policy as _read_shared_policy


def read_policy(path=None):
    # Preserve callers/tests overriding this module's historical constant.
    return _read_shared_policy(POLICY_PATH if path is None else path)
