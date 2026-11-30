"""Read the existing governed Owner profile, with no mutable environment authority."""
from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

# Existing Root-owned read-only directory mounted in the live MCP container.
POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/jason-owner-authorization-profile.json")
POLICY_ID = "aot-jason-owner-exact-entra-v1"
CURRENT_ACTIVATION = POLICY_PATH.parent / "owner-objective-registration.json"
REQUIRED = {
    "schema_version", "policy_id", "organization_id", "microsoft_tenant_id",
    "jason_owner_object_id", "jason_owner_identity", "microsoft_admin_object_id",
    "microsoft_admin_jason_owner_authority", "provider_execution_uses_jason_service_identity",
    "preserve_production_freeze", "approval_per_exact_action", "enabled",
}


class OwnerPolicyError(PermissionError):
    """A missing or invalid installed policy is not a caller-login defect."""


def _deny(code):
    raise OwnerPolicyError(code)


def _uuid(value):
    if not isinstance(value, str):
        _deny("JASON_OWNER_POLICY_INVALID")
    try:
        item = UUID(value)
    except (TypeError, ValueError, AttributeError):
        _deny("JASON_OWNER_POLICY_INVALID")
    if str(item) != value or not item.int:
        _deny("JASON_OWNER_POLICY_INVALID")
    return item


@dataclass(frozen=True)
class OwnerPolicy:
    enabled: bool
    organization: str
    tenant: str
    owner_oid: str
    owner_principal: str
    microsoft_admin_oid: str

    def matches_claims(self, claims):
        return bool(self.enabled and isinstance(claims, Mapping)
                    and claims.get("tid") == self.tenant
                    and claims.get("oid") == self.owner_oid)

    def permits(self, *, principal, organization, assurance, client_id, claims):
        return bool(self.matches_claims(claims)
                    and principal == self.owner_principal
                    and organization == self.organization
                    and assurance == "entra-oauth-bearer" and client_id is None)


def validate_policy(value):
    if (not isinstance(value, dict) or set(value) != REQUIRED
            or value["schema_version"] != "1.0" or value["policy_id"] != POLICY_ID
            or type(value["enabled"]) is not bool
            or value["microsoft_admin_jason_owner_authority"] is not False
            or any(value[k] is not True for k in (
                "provider_execution_uses_jason_service_identity",
                "preserve_production_freeze", "approval_per_exact_action"))
            or not isinstance(value["organization_id"], str)
            or not value["organization_id"].strip()
            or value["organization_id"] != value["organization_id"].strip()):
        _deny("JASON_OWNER_POLICY_INVALID")
    tenant = _uuid(value["microsoft_tenant_id"])
    owner = _uuid(value["jason_owner_object_id"])
    admin = _uuid(value["microsoft_admin_object_id"])
    if owner == admin or value["jason_owner_identity"] != "person-entra-" + owner.hex:
        _deny("JASON_OWNER_POLICY_BINDING_CONFLICT")
    return OwnerPolicy(value["enabled"], value["organization_id"], str(tenant),
                       str(owner), value["jason_owner_identity"], str(admin))


def _object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            _deny("JASON_OWNER_POLICY_DUPLICATE_KEY")
        out[k] = v
    return out


def read_policy(path=None):
    """Fixed Root-custodied policy; no caller-supplied path or env override.

    The directory is an existing read-only container mount. The host installer
    verifies the exact reviewed source and scope before creating/replacing it.
    """
    path = POLICY_PATH if path is None else Path(path)
    try:
        for parent in path.parents:
            m = parent.lstat()
            if not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
                _deny("JASON_OWNER_POLICY_UNTRUSTED")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            m = os.fstat(stream.fileno())
            link = path.lstat()
            if (not stat.S_ISREG(m.st_mode) or m.st_uid != 0 or m.st_gid != 0
                    or m.st_nlink != 1 or stat.S_IMODE(m.st_mode) != 0o444
                    or (m.st_dev,m.st_ino) != (link.st_dev,link.st_ino)
                    or not 0 < m.st_size <= 4096):
                _deny("JASON_OWNER_POLICY_UNTRUSTED")
            raw = stream.read(4097)
        if len(raw) != m.st_size:
            _deny("JASON_OWNER_POLICY_CHANGED")
        return validate_policy(json.loads(raw, object_pairs_hook=_object))
    except FileNotFoundError as exc:
        raise OwnerPolicyError("JASON_OWNER_POLICY_NOT_INSTALLED") from exc
    except OwnerPolicyError:
        raise
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise OwnerPolicyError("JASON_OWNER_POLICY_INVALID") from exc
