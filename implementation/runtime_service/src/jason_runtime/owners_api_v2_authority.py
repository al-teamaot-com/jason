"""Independent Owner V2 authority is OFF until Root installs an approved policy.

One Root-custodied policy file establishes standing Owner V2 authority; this
module does not consult Jason's capability registry, Central Orchestrator,
Teams workflow or Root release pipeline for ordinary provider API requests.
Installing/changing the file is a separate formally authenticated Root release.
No environment variable, user request, chat text or source-tree draft enables it.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID
from typing import Any, Mapping

from .owners_api_v2 import AOT_OWNERS_GROUP, AOT_OWNERS_NAME, AOT_TENANT

POLICY_PATH = Path(
    "/etc/jason-owner-release/coordinated-readback/"
    "owners-api-v2-independent-authority.json"
)
POLICY_ID = "aot-owners-api-v2-independent-v1"
_FIELDS = frozenset({
    "schema_version", "policy_id", "mode", "organization_id",
    "microsoft_tenant_id", "owner_group_name", "owner_group_object_id",
    "oauth_client_id", "mfa_context",
    "max_session_seconds", "approval_reference", "amendment_sha256",
})


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("OWNER_V2_AUTHORITY_DUPLICATE_FIELD")
        result[key] = value
    return result


def validate_authority_document(document: Mapping[str, Any]) -> bool:
    """Only exact approved content may enable standing independent authority."""
    if (not isinstance(document, Mapping)
            or set(document) != _FIELDS
            or document.get("schema_version") != "1.0"
            or document.get("policy_id") != POLICY_ID
            or document.get("organization_id") != "aot"
            or document.get("microsoft_tenant_id") != AOT_TENANT
            or document.get("owner_group_name") != AOT_OWNERS_NAME
            or document.get("owner_group_object_id") != AOT_OWNERS_GROUP
            or type(document.get("max_session_seconds")) is not int
            or document["max_session_seconds"] != 3600):
        raise PermissionError("OWNER_V2_AUTHORITY_POLICY_INVALID")
    mode = document.get("mode")
    if mode == "disabled":
        return False
    if mode != "adopted":
        raise PermissionError("OWNER_V2_AUTHORITY_ADOPTION_INVALID")
    reference = document.get("approval_reference")
    amendment_sha = document.get("amendment_sha256")
    if (not isinstance(reference, str)
            or not re.fullmatch(r"[A-Za-z0-9_.:/-]{10,240}", reference)
            or not isinstance(amendment_sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", amendment_sha)):
        raise PermissionError("OWNER_V2_AUTHORITY_APPROVAL_EVIDENCE_INVALID")
    try:
        client = document["oauth_client_id"]
        context = document["mfa_context"]
        if (not UUID(client).int or str(UUID(client)) != client
                or not isinstance(context, str)
                or not re.fullmatch(r"c[1-9][0-9]?", context)):
            raise ValueError
    except (ValueError, AttributeError, TypeError):
        raise PermissionError("OWNER_V2_AUTHORITY_MFA_BINDING_INVALID") from None
    return True


@dataclass(frozen=True, slots=True)
class RootCustodiedOwnerV2Authority:
    """Fixed Root proof; passing this as gateway authority_enabled is opt-in."""

    def __call__(self) -> bool:
        return self.adopted() is not None

    def adopted(self) -> Mapping[str, Any] | None:
        try:
            for parent in POLICY_PATH.parents:
                meta = parent.lstat()
                if (not stat.S_ISDIR(meta.st_mode)
                        or meta.st_uid != 0
                        or meta.st_mode & 0o022):
                    raise PermissionError("OWNER_V2_AUTHORITY_PATH_UNTRUSTED")
            fd = os.open(POLICY_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                meta = os.fstat(stream.fileno())
                actual = POLICY_PATH.lstat()
                if (not stat.S_ISREG(meta.st_mode)
                        or meta.st_uid != 0 or meta.st_gid != 0
                        or meta.st_nlink != 1
                        or stat.S_IMODE(meta.st_mode) != 0o444
                        or (meta.st_dev, meta.st_ino) !=
                           (actual.st_dev, actual.st_ino)
                        or not 0 < meta.st_size <= 4096):
                    raise PermissionError("OWNER_V2_AUTHORITY_FILE_UNTRUSTED")
                data = stream.read(4097)
            if len(data) != meta.st_size:
                raise PermissionError("OWNER_V2_AUTHORITY_FILE_CHANGED")
            document = json.loads(data, object_pairs_hook=_reject_duplicate_keys)
            return document if validate_authority_document(document) else None
        except FileNotFoundError:
            # Missing policy is the normal, intentional OFF state.
            return None
        except PermissionError:
            raise
        except (OSError, ValueError, UnicodeError, TypeError) as exc:
            raise PermissionError("OWNER_V2_AUTHORITY_UNAVAILABLE") from exc
