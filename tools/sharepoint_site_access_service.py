#!/usr/bin/env python3
"""Dedicated Jason SharePoint site discovery/control component.

No delegated user token, no provider mutation, no direct access to other Jason
components. Release Manager must provision exact app boundary and control token
before scheduling/serving this component.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
from http.server import ThreadingHTTPServer
from pathlib import Path

from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.microsoft_graph.site_access_admin import GovernedSiteAccessAdministration
from connectors.microsoft_graph.site_access_registry import SharePointSiteAccess
from connectors.microsoft_graph.site_control_http import make_handler
from jason_runtime.microsoft_sharepoint import (
    build_microsoft_sharepoint_runtime,
    build_sharepoint_site_management,
    require_validated_sharepoint_service_boundary,
)
from kernel.client_boundaries import SQLiteClientBoundaryRepository


class OwnerSiteAuthority:
    def __init__(self, approved_owners: frozenset[str]):
        self.owners = approved_owners

    def can_change_site_access(self, *, authenticated_principal, tenant_id,
                               site_id, desired_enabled, approval_reference):
        # Grafana identity alone cannot authorize a financial site toggle.
        # No signed per-site Owner decision is connected to this sidecar yet.
        # Keep the existing read/list path usable; deny all site mutations.
        return False

    def verify_signed_site_change(self, actor, site_id, enabled,
                                  expected_revision, approval_reference):
        # Never treat an HTTP reason field as a cryptographic approval.
        return False


# Root already owns the existing read-only control mount. This is transport
# for its original verified Teams claim, not a second signer or approval store.
ROOT_CONTROL = Path("/run/jason-secrets/sharepoint-control")
ROOT_SITE_RECEIPT = ROOT_CONTROL / "original-site-decision.json"
READER_CONFIG = Path("/app/infrastructure/sharepoint-site-control/accounting-reader.json")
ROOT_SITE_ACTOR = "jason-native-root-verified-owner"
ROOT_ACTION = "INSTALL-EXACT-SHAREPOINT-READER"


def _need(condition, code):
    if not condition:
        raise PermissionError("ROOT_SHAREPOINT_SITE_" + code)


def read_root_site_receipt():
    """Only a root-owned regular immutable-by-consumer file on the exact RO mount."""
    mountinfo = Path("/proc/self/mountinfo").read_text()
    mount = str(ROOT_CONTROL)
    entries = [line.split() for line in mountinfo.splitlines()]
    matches = [fields for fields in entries
               if len(fields) >= 7 and fields[4] == mount]
    _need(len(matches) == 1 and "ro" in matches[0][5].split(",")
          and not any(len(fields) >= 7 and fields[4].startswith(mount + "/")
                      for fields in entries), "CONTROL_MOUNT_NOT_READ_ONLY")
    parent = ROOT_CONTROL.lstat()
    _need(stat.S_ISDIR(parent.st_mode) and parent.st_uid == parent.st_gid == 0
          and not parent.st_mode & 0o022 and not ROOT_CONTROL.is_symlink(),
          "CONTROL_MOUNT_CUSTODY")
    fd = os.open(ROOT_SITE_RECEIPT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0
              and stat.S_IMODE(info.st_mode) == 0o444 and info.st_nlink == 1
              and 0 < info.st_size <= 16384, "RECEIPT_CUSTODY")
        raw = source.read(16385)
    _need(len(raw) == info.st_size, "RECEIPT_CHANGED")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _need(key not in result, "DUPLICATE_RECEIPT_KEY")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def exact_root_site_status(registry, reader):
    """Redacted readback: only the configured site's identity and revision."""
    _need(registry.tenant_id == reader["tenant_id"], "TENANT")
    sites = registry.sites()
    matches = [site for site in sites if site["site_id"] == reader["site_id"]]
    _need(len(matches) == 1 and matches[0]["web_url"] == reader["site_url"],
          "EXACT_DISCOVERED_SITE")
    match = matches[0]
    discovery = registry.last_discovery()
    _need(discovery is not None and discovery["success"] == 1
          and discovery["sites_seen"] > 0 and match["last_seen"] == discovery["at"],
          "COMPLETE_CURRENT_DISCOVERY")
    return {"site_id": match["site_id"], "site_url": match["web_url"],
            "revision": match["revision"], "enabled": bool(match["enabled"]),
            "enabled_site_count": sum(bool(site["enabled"]) for site in sites)}


class RootSiteDecisionAuthority:
    """Consume one exact original Root-verified claim through the existing CAS API.

    The installed trusted Root controller must independently verify the signed
    Teams claim before publishing this read-only receipt. No HTTP request,
    caller supplied approval phrase, or Grafana identity can mint this file.
    """
    def __init__(self, reader, receipt):
        expected = {"schema_version", "action", "scope_sha256", "source_sha",
                    "original_claim", "tenant_id", "site_id", "site_url",
                    "enabled", "expected_revision"}
        _need(type(receipt) is dict and set(receipt) == expected
              and receipt["schema_version"] == "1.0"
              and receipt["action"] == ROOT_ACTION
              and reader["activation_mode"] == "manual"
              and receipt["tenant_id"] == reader["tenant_id"]
              and receipt["site_id"] == reader["site_id"]
              and receipt["site_url"] == reader["site_url"]
              and type(receipt["enabled"]) is bool
              and type(receipt["expected_revision"]) is int
              and receipt["expected_revision"] > 0, "EXACT_SITE_RECEIPT")
        _need(re.fullmatch(r"[0-9a-f]{40}", receipt["source_sha"] or "")
              and re.fullmatch(r"[0-9a-f]{64}", receipt["scope_sha256"] or ""),
              "SOURCE_SCOPE_PIN")
        claim = receipt["original_claim"]
        _need(type(claim) is dict and set(claim) == {
            "approval_id", "plan_fingerprint", "step_index", "claim_id", "owner_evidence_sha256"}
            and re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", claim["approval_id"] or "")
            and type(claim["step_index"]) is int and claim["step_index"] == 0
            and all(re.fullmatch(r"[0-9a-f]{64}", claim[k] or "") for k in
                    ("plan_fingerprint", "claim_id", "owner_evidence_sha256")),
            "EXACT_ORIGINAL_CLAIM")
        self.receipt = receipt
        self.reference = (claim["approval_id"] + ":" + claim["claim_id"] + ":"
                          + receipt["scope_sha256"])

    def can_change_site_access(self, *, authenticated_principal, tenant_id,
                               site_id, desired_enabled, approval_reference):
        r = self.receipt
        return (authenticated_principal == ROOT_SITE_ACTOR
                and tenant_id == r["tenant_id"] and site_id == r["site_id"]
                and desired_enabled is r["enabled"]
                and approval_reference == self.reference)

    def apply(self, registry, reader):
        r = self.receipt
        before = exact_root_site_status(registry, reader)
        _need(before["revision"] == r["expected_revision"]
              and before["enabled"] is not r["enabled"]
              and before["enabled_site_count"] == (0 if r["enabled"] else 1),
              "EXACT_SITE_BEFORE")
        if not r["enabled"]:
            # Never undo some later Owner's site decision or prior enabled site.
            audit = registry.last_site_access_change(r["site_id"])
            _need(audit == {"actor": ROOT_SITE_ACTOR + " [" + self.reference + "]",
                            "old_enabled": 0, "new_enabled": 1,
                            "revision": r["expected_revision"]}, "ORIGINAL_ENABLE_AUDIT")
        administration = GovernedSiteAccessAdministration(registry=registry, authorization=self)
        administration.change_site_access(authenticated_principal=ROOT_SITE_ACTOR,
            site_id=r["site_id"], enabled=r["enabled"], approval_reference=self.reference,
            expected_revision=r["expected_revision"])
        after = exact_root_site_status(registry, reader)
        _need(after["revision"] == before["revision"] + 1
              and after["enabled"] is r["enabled"]
              and after["enabled_site_count"] == (1 if r["enabled"] else 0),
              "EXACT_SITE_READBACK")
        return after


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("discover", "serve", "root-site-status", "apply-root-site-decision"))
    args = parser.parse_args()
    tenant = os.environ["JASON_SHAREPOINT_AOT_TENANT_ID"].strip()
    boundary_db = Path(os.environ["JASON_SHAREPOINT_BOUNDARY_DB"])
    state_db = Path(os.environ["JASON_SHAREPOINT_SITE_ACCESS_DB"])
    transport = UrlLibJsonHttpTransport()
    runtime = build_microsoft_sharepoint_runtime(
        boundary_db=boundary_db,
        boundary_read_only=True,
        openbao_url=os.environ["JASON_OPENBAO_URL"],
        role_id_path=Path(os.environ["JASON_SHAREPOINT_OPENBAO_ROLE_ID_PATH"]),
        secret_id_path=Path(os.environ["JASON_SHAREPOINT_OPENBAO_SECRET_ID_PATH"]),
        transport=transport,
    )
    require_validated_sharepoint_service_boundary(
        boundaries=SQLiteClientBoundaryRepository(runtime.store),
        tenant_id=tenant,
        expected_client_id="client-aot-internal",
        expected_domain="teamaot.com",
    )
    manager = build_sharepoint_site_management(
        runtime=runtime, tenant_id=tenant, state_db=state_db, transport=transport,
        allowed_sharepoint_hosts=frozenset(
            h.strip().casefold() for h in
            os.environ['JASON_SHAREPOINT_AOT_HOSTNAMES'].split(',') if h.strip()
        ),
    )
    if args.action == "discover":
        count = manager.daily_discovery.run()
        print("SHAREPOINT_DISCOVERY_SUCCEEDED sites_seen=" + str(count))
        return 0

    if args.action in ("root-site-status", "apply-root-site-decision"):
        reader = json.loads(READER_CONFIG.read_bytes())
        _need(reader["tenant_id"] == tenant and reader["activation_mode"] == "manual",
              "EXACT_MANUAL_READER")
        if args.action == "root-site-status":
            result = exact_root_site_status(manager.site_access, reader)
        else:
            receipt = read_root_site_receipt()
            _need(receipt.get("source_sha") == os.environ.get("JASON_SHAREPOINT_SOURCE_REVISION"),
                  "EXACT_LOADED_SOURCE")
            result = RootSiteDecisionAuthority(reader, receipt).apply(manager.site_access, reader)
        print(json.dumps(result, sort_keys=True))
        return 0

    owners = frozenset(
        value.strip().casefold() for value in
        os.environ["JASON_SHAREPOINT_GRAFANA_OWNER_USERS"].split(",")
        if value.strip()
    )
    # Secret never logged; service startup fails closed if it is missing/short.
    token = Path(os.environ["JASON_SHAREPOINT_GRAFANA_TOKEN_FILE"]).read_text(
        encoding="utf-8").strip()
    authority = OwnerSiteAuthority(owners)
    administration = GovernedSiteAccessAdministration(
        registry=manager.site_access, authorization=authority,
    )
    handler = make_handler(
        administration=administration, service_token=token,
        allowed_grafana_owners=owners,
        approval_verifier=authority.verify_signed_site_change,
    )
    bind = os.environ.get("JASON_SHAREPOINT_CONTROL_BIND", "127.0.0.1")
    port = int(os.environ.get("JASON_SHAREPOINT_CONTROL_PORT", "9582"))
    ThreadingHTTPServer((bind, port), handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
