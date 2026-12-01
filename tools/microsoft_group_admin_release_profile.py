#!/usr/bin/env python3
"""Read only exact source-bound Microsoft 365 group admin activation declaration."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from uuid import UUID

ALLOWED = {
    "schema_version": "1.0",
    "service": "aot-microsoft-group-admin",
    "profile": "aot-group-admin-exact-pilot-v1",
    "client_id": "client-aot-internal",
    "tenant_id": "f7054323-d52b-4863-8c2f-1898f0b6077c",
}

# A complete, minimal OFF profile permits independent Project Jason core
# releases without accidentally activating this separately governed pilot.
# A future ON release must restore ALLOWED exactly and obtain new Owner
# authorization. Unknown/partial documents must still fail closed.
ALLOWED_OFF = {
    "schema_version": "1.0",
    "service": "aot-microsoft-group-admin",
    "profile": "off",
}


def read_profile(source: Path) -> str:
    if source.is_symlink() or not source.is_file():
        raise PermissionError("M365_RELEASE_PROFILE_NOT_REGULAR")
    doc = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise PermissionError("M365_RELEASE_PROFILE_NOT_APPROVED")
    if doc == ALLOWED_OFF:
        return ""
    if doc != ALLOWED:
        raise PermissionError("M365_RELEASE_PROFILE_NOT_APPROVED")
    return str(doc["profile"])


def read_technician_diagnostic_profile(source: Path) -> tuple[str, str]:
    """Resolve a versioned, reviewed OBSERVE-only Entra technician group.

    No group/tenant may be supplied by the deployment shell or requester.
    Only exact source configuration can activate this separate read path.
    """
    if source.is_symlink() or not source.is_file():
        raise PermissionError("AOT_TECH_DIAGNOSTIC_PROFILE_NOT_REGULAR")
    doc = json.loads(source.read_text(encoding="utf-8"))
    off = {
        "schema_version": "1.0",
        "service": "aot-technician-diagnostic-read",
        "profile": "off",
    }
    if doc == off:
        return "", ""
    if (not isinstance(doc, dict) or set(doc) != {
        "schema_version", "service", "profile", "client_id", "tenant_id", "group_id"
    } or doc.get("schema_version") != "1.0"
        or doc.get("service") != "aot-technician-diagnostic-read"
        or doc.get("profile") != "aot-entra-group-observe-v1"
        or doc.get("client_id") != "client-aot-internal"):
        raise PermissionError("AOT_TECH_DIAGNOSTIC_PROFILE_NOT_APPROVED")
    try:
        tenant, group = (str(UUID(doc[field])) for field in ("tenant_id", "group_id"))
        if any(doc[field] != canonical for field, canonical in (
            ("tenant_id", tenant), ("group_id", group)
        )) or group == str(UUID(int=0)):
            raise ValueError("invalid canonical Microsoft group identity")
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        raise PermissionError("AOT_TECH_DIAGNOSTIC_PROFILE_NOT_APPROVED") from exc
    return tenant, group


def main() -> int:
    parser=argparse.ArgumentParser()
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--source",type=Path)
    source_group.add_argument("--diagnostic-source",type=Path)
    args=parser.parse_args()
    if args.diagnostic_source is not None:
        tenant, group = read_technician_diagnostic_profile(args.diagnostic_source)
        print(tenant + "|" + group)
    else:
        print(read_profile(args.source))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
