"""Root-custodied Autotask Owner-group binding; no provider permission grant.

This extends the existing immutable individual-Owner authorization WITHOUT
changing the version 1.0 Owner profile or its release SHA pins.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from kernel.owner_authorization_policy import OwnerPolicy, POLICY_ID

POLICY_PATH = Path(
    "/etc/jason-owner-release/coordinated-readback/autotask-owner-group-authority.json"
)
POLICY_ID_GROUP = "aot-jason-autotask-owner-group-v1"
CAPABILITY = "service.entity.mutate"
_FIELDS = frozenset({
    "schema_version", "policy_id", "enabled", "organization_id",
    "microsoft_tenant_id", "bound_owner_policy_id",
    "owner_group_name", "owner_group_object_id", "capability",
    "approval_required", "provider_execution_uses_jason_service_identity",
})


def _canonical_uuid(value: str) -> str:
    if not isinstance(value, str):
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_INVALID_UUID")
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_INVALID_UUID") from exc
    if value != canonical or not UUID(value).int:
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_INVALID_UUID")
    return canonical


@dataclass(frozen=True, slots=True)
class OwnerGroupPolicy:
    organization: str
    tenant: str
    owner_group_oid: str
    owner_group_name: str
    bound_owner_policy_id: str
    capability: str
    enabled: bool


def validate_group_policy(document: object) -> OwnerGroupPolicy:
    if (not isinstance(document, dict)
            or set(document) != _FIELDS
            or document.get("schema_version") != "1.0"
            or document.get("policy_id") != POLICY_ID_GROUP
            or document.get("bound_owner_policy_id") != POLICY_ID
            or document.get("capability") != CAPABILITY
            or document.get("organization_id") != "aot"
            or type(document.get("enabled")) is not bool
            or document.get("approval_required") is not True
            or document.get("provider_execution_uses_jason_service_identity") is not True
            or not isinstance(document.get("owner_group_name"), str)
            or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,79}",
                            document["owner_group_name"]) is None):
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_INVALID")
    return OwnerGroupPolicy(
        organization="aot",
        tenant=_canonical_uuid(document["microsoft_tenant_id"]),
        owner_group_oid=_canonical_uuid(document["owner_group_object_id"]),
        owner_group_name=document["owner_group_name"],
        bound_owner_policy_id=POLICY_ID,
        capability=CAPABILITY,
        enabled=document["enabled"],
    )


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_DUPLICATE_KEY")
        obj[key] = value
    return obj


def _read_trusted_policy(chosen: Path) -> dict:
    """Read one immutably installed Root file; no request or env override."""
    try:
        for parent in chosen.parents:
            mode = parent.lstat()
            if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != 0 or mode.st_mode & 0o022:
                raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_UNTRUSTED_PATH")
        fd = os.open(chosen, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            link = chosen.lstat()
            if (not stat.S_ISREG(metadata.st_mode)
                    or metadata.st_uid != 0 or metadata.st_gid != 0
                    or metadata.st_nlink != 1 or stat.S_IMODE(metadata.st_mode) != 0o444
                    or (metadata.st_dev, metadata.st_ino) != (link.st_dev, link.st_ino)
                    or not 0 < metadata.st_size <= 4096):
                raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_UNTRUSTED_FILE")
            data = stream.read(4097)
        if len(data) != metadata.st_size:
            raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_CHANGED")
        return json.loads(data, object_pairs_hook=_no_duplicate_keys)
    except FileNotFoundError as exc:
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_NOT_INSTALLED") from exc
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_INVALID") from exc


def read_group_policy(path: Path | None = None) -> OwnerGroupPolicy:
    return validate_group_policy(_read_trusted_policy(POLICY_PATH if path is None else Path(path)))


@dataclass(frozen=True, slots=True)
class TechnicianGroup:
    tenant: str
    organization: str
    group_id: str
    group_name: str


def read_technician_group(owner: OwnerPolicy) -> TechnicianGroup | None:
    # An independently installed identity binding only. Never create a grant here.
    path = POLICY_PATH.with_name("technician-group.json")
    try:
        doc = _read_trusted_policy(path)
    except PermissionError as exc:
        if isinstance(exc.__cause__, FileNotFoundError) and exc.__cause__.filename == str(path):
            return None
        raise
    if (not isinstance(doc, dict) or set(doc) != {
            "schema_version", "organization_id", "microsoft_tenant_id", "group_id", "group_name"}
            or doc["schema_version"] != "1.0" or not owner.enabled
            or doc["organization_id"] != owner.organization or doc["microsoft_tenant_id"] != owner.tenant
            or not isinstance(doc["group_name"], str) or not doc["group_name"].strip()
            or _canonical_uuid(doc["group_id"]) in {owner.owner_oid, owner.microsoft_admin_oid}):
        raise PermissionError("TECHNICIAN_GROUP_INVALID")
    return TechnicianGroup(owner.tenant, owner.organization, doc["group_id"], doc["group_name"])


def require_group_policy(owner: OwnerPolicy) -> OwnerGroupPolicy:
    """Bind this new group to the independently trusted canonical Owner role."""
    group = read_group_policy()
    if (not owner.enabled or not group.enabled
            or owner.organization != group.organization
            or owner.tenant != group.tenant
            or group.bound_owner_policy_id != POLICY_ID
            or group.owner_group_oid in {
                owner.owner_oid, owner.microsoft_admin_oid
            }):
        raise PermissionError("AUTOTASK_OWNER_GROUP_POLICY_OWNER_MISMATCH")
    return group
