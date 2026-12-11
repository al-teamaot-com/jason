"""Datto Owner authority using existing JKD-001, Entra and Root boundaries.

No separate grant database or approval framework. Source is dormant until an
exact Root-controlled policy and separately approved release are activated.
"""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID

from connectors.core.contracts import ConnectorContext
from kernel.identity_authority import AuthorityGrant, PermissionMode
from kernel.owner_authorization_policy import OwnerPolicy, read_policy

CAPABILITY = "platform.api.operation"
PROVIDER_CAPABILITY = "datto_rmm.owner.operation"
POLICY_ID = "aot-jason-datto-owner-api-v1"
POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/datto-owner-api-policy.json")
# These have established specialist containment or disruptive effects. A
# generic route must not silently bypass their separately governed controls.
_MANDATORY_SPECIALIST_EXCLUSIONS = frozenset({
    "resetApiKeys", "createQuickJob", "updateProxy", "deleteProxy",
})
_FIELDS = frozenset({
    "schema_version", "policy_id", "enabled", "organization_id",
    "microsoft_tenant_id", "bound_owner_policy_id", "owner_group_name",
    "owner_group_object_id", "capability", "provider", "approval_required",
    "provider_execution_uses_jason_service_identity", "denied_operations",
})


def _uuid(value: object) -> str:
    if not isinstance(value, str):
        raise PermissionError("DATTO_OWNER_POLICY_INVALID_UUID")
    try:
        item = UUID(value)
        if not item.int or str(item) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError) as exc:
        raise PermissionError("DATTO_OWNER_POLICY_INVALID_UUID") from exc
    return str(item)


@dataclass(frozen=True, slots=True)
class DattoOwnerPolicy:
    tenant: str
    organization: str
    group_name: str
    group_oid: str
    denied_operations: frozenset[str]
    enabled: bool


def validate_policy(value: object, owner: OwnerPolicy) -> DattoOwnerPolicy:
    if (not isinstance(value, dict) or set(value) != _FIELDS
        or value["schema_version"] != "1.0" or value["policy_id"] != POLICY_ID
        or type(value["enabled"]) is not bool
        or value["organization_id"] != owner.organization
        or value["bound_owner_policy_id"] != "aot-jason-owner-exact-entra-v1"
        or value["capability"] != CAPABILITY or value["provider"] != "datto_rmm"
        or value["approval_required"] is not True
        or value["provider_execution_uses_jason_service_identity"] is not True
        or not isinstance(value["owner_group_name"], str)
        or value["owner_group_name"] != "AOT_Jason_Owners"
        or not isinstance(value["denied_operations"], list)
        or not all(isinstance(i, str) and i and len(i) <= 128
                   for i in value["denied_operations"])
        or len(value["denied_operations"]) != len(set(value["denied_operations"]))):
        raise PermissionError("DATTO_OWNER_POLICY_INVALID")
    tenant, group_oid = _uuid(value["microsoft_tenant_id"]), _uuid(value["owner_group_object_id"])
    if (tenant != owner.tenant
        or group_oid in {owner.owner_oid, owner.microsoft_admin_oid}
        or not _MANDATORY_SPECIALIST_EXCLUSIONS.issubset(value["denied_operations"])):
        raise PermissionError("DATTO_OWNER_POLICY_MISMATCH")
    return DattoOwnerPolicy(
        tenant=tenant, organization=owner.organization,
        group_name=value["owner_group_name"], group_oid=group_oid,
        denied_operations=frozenset(value["denied_operations"]),
        enabled=value["enabled"],
    )


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise PermissionError("DATTO_OWNER_POLICY_DUPLICATE_KEY")
        result[name] = value
    return result


def read_datto_policy(owner: OwnerPolicy | None = None) -> DattoOwnerPolicy:
    """Read one fixed trusted Root-managed policy; no environment path override."""
    chosen = POLICY_PATH
    owner = owner or read_policy()
    try:
        for parent in chosen.parents:
            m = parent.lstat()
            if not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
                raise PermissionError("DATTO_OWNER_POLICY_UNTRUSTED_PATH")
        fd = os.open(chosen, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            m = os.fstat(stream.fileno())
            link = chosen.lstat()
            if (not stat.S_ISREG(m.st_mode) or m.st_uid != 0 or m.st_gid != 0
                or m.st_nlink != 1 or stat.S_IMODE(m.st_mode) != 0o444
                or (m.st_dev, m.st_ino) != (link.st_dev, link.st_ino)
                or not 0 < m.st_size <= 4096):
                raise PermissionError("DATTO_OWNER_POLICY_UNTRUSTED_FILE")
            raw = stream.read(4097)
        if len(raw) != m.st_size:
            raise PermissionError("DATTO_OWNER_POLICY_CHANGED")
        value = validate_policy(json.loads(raw, object_pairs_hook=_object), owner)
        if not owner.enabled or not value.enabled:
            raise PermissionError("DATTO_OWNER_POLICY_NOT_ACTIVATED")
        return value
    except FileNotFoundError as exc:
        raise PermissionError("DATTO_OWNER_POLICY_NOT_INSTALLED") from exc
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise PermissionError("DATTO_OWNER_POLICY_INVALID") from exc


def _verified_user_oid(principal: str) -> str:
    if not isinstance(principal, str) or not principal.startswith("person-entra-"):
        raise PermissionError("DATTO_OWNER_PRINCIPAL_INVALID")
    raw = principal[len("person-entra-"):]
    try:
        item = UUID(hex=raw)
    except (ValueError, AttributeError, TypeError) as exc:
        raise PermissionError("DATTO_OWNER_PRINCIPAL_INVALID") from exc
    if raw != item.hex or not item.int:
        raise PermissionError("DATTO_OWNER_PRINCIPAL_INVALID")
    return str(item)


@dataclass(frozen=True, slots=True)
class DattoOwnerGroupVerifier:
    reader: Any
    bindings: Any
    identities: Any
    policy_reader: Any = read_datto_policy
    owner_reader: Any = read_policy

    def verify(self, *, principal: str, organization: str, client_id: str | None) -> str:
        owner = self.owner_reader()
        policy = self.policy_reader(owner)
        oid = _verified_user_oid(principal)
        identity = self.identities.get(principal) if self.identities is not None else None
        if (not owner.enabled or organization != owner.organization
            or client_id is not None or identity is None
            or identity.identity_id != principal or identity.organization_id != organization
            or identity.identity_type != "human" or identity.status != "active"
            or oid == owner.microsoft_admin_oid):
            raise PermissionError("DATTO_OWNER_IDENTITY_NOT_VERIFIED")
        binding = self.bindings.find(
            microsoft_tenant_id=policy.tenant, microsoft_object_id=oid,
        ) if self.bindings is not None else None
        if (binding is None or binding.status != "active"
            or binding.client_id is not None or binding.jason_identity_id != principal):
            raise PermissionError("DATTO_OWNER_BINDING_NOT_VERIFIED")
        if oid == owner.owner_oid and principal == owner.owner_principal:
            return "owner"
        if self.reader is None:
            raise PermissionError("DATTO_OWNER_GRAPH_READER_UNAVAILABLE")
        group = self.reader.read_group(tenant_id=policy.tenant, group_id=policy.group_oid)
        if (not isinstance(group, Mapping) or group.get("id") != policy.group_oid
            or group.get("displayName") != policy.group_name
            or group.get("securityEnabled") is not True
            or group.get("mailEnabled") is not False
            or group.get("isAssignableToRole") is not False
            or group.get("onPremisesSyncEnabled") is True
            or group.get("groupTypes") != []):
            raise PermissionError("DATTO_OWNER_GROUP_NOT_VERIFIED")
        user = self.reader.read_user(tenant_id=policy.tenant, user_id=oid)
        if (not isinstance(user, Mapping) or user.get("id") != oid
            or user.get("accountEnabled") is not True
            or self.reader.is_member(
                tenant_id=policy.tenant, group_id=policy.group_oid, user_id=oid,
            ) is not True):
            raise PermissionError("DATTO_OWNER_DIRECT_MEMBERSHIP_NOT_VERIFIED")
        return "group:entra:" + policy.group_oid

    def operation_authority(self, context: ConnectorContext, operation: Any) -> bool:
        try:
            policy = self.policy_reader(self.owner_reader())
            return (policy.enabled and operation.operation_id not in policy.denied_operations
                    and operation.method in {"GET", "PUT", "POST", "PATCH", "DELETE"})
        except (PermissionError, ValueError, TypeError, AttributeError):
            return False

    def connector_authority(self, context: ConnectorContext) -> bool:
        try:
            return (context.requester_kind == "human"
                    and self.verify(principal=context.principal_id,
                                    organization=context.organization_id,
                                    client_id=context.client_id) in {
                        "owner", "group:entra:" + self.policy_reader(self.owner_reader()).group_oid,
                    })
        except (PermissionError, ValueError, TypeError, AttributeError):
            return False

    def subjects_for(self, *, request: Any, identity: Any) -> tuple[str, ...]:
        if request.capability != CAPABILITY:
            return ()
        if request.authentication_assurance != "entra-oauth-bearer":
            raise PermissionError("DATTO_OWNER_ENTRA_ASSURANCE_REQUIRED")
        subject = self.verify(principal=request.principal_id,
                              organization=request.organization_id,
                              client_id=request.client_id)
        return () if subject == "owner" else (subject,)


@dataclass(frozen=True, slots=True)
class ScopedOwnerGroupResolver:
    """Multiplex the existing Autotask group resolver without changing its behavior."""
    previous: Any
    datto: DattoOwnerGroupVerifier

    def subjects_for(self, *, request: Any, identity: Any) -> tuple[str, ...]:
        if request.capability == CAPABILITY:
            return self.datto.subjects_for(request=request, identity=identity)
        return self.previous.subjects_for(request=request, identity=identity)


def ensure_datto_owner_grants(identity_authority: Any) -> bool:
    owner = read_policy()
    policy = read_datto_policy(owner)
    records = [
        AuthorityGrant(
            grant_id="grant-datto-owner-api-v1-" + kind,
            subject_id=subject, capability=CAPABILITY,
            organization_id=policy.organization, client_id=None,
            permission=PermissionMode.EXECUTE, approval_required=True,
        )
        for kind, subject in (
            ("owner", owner.owner_principal),
            ("group", "group:entra:" + policy.group_oid),
        )
    ]
    for grant in records:
        old = identity_authority.grants.get(grant.grant_id)
        if old is not None and old != grant:
            raise PermissionError("DATTO_OWNER_GRANT_DRIFT")
    changed = False
    for grant in records:
        if identity_authority.grants.get(grant.grant_id) is None:
            identity_authority.grants.put(grant)
            changed = True
    return changed
