"""Exact duplicate checks using existing governed SharePoint read operations.

No provider credentials, permission grants, site activation, or document content
release is created here. A missing/disabled site, partial listing, stale registry,
or denied content read prevents a negative result.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Mapping

from orchestrator.teams_conversation_flow import TeamsConversationPrincipalEvidence
from .document_matching import DocumentDuplicateResult, find_duplicate_fingerprint


@dataclass(frozen=True)
class GovernedSharePointDuplicateCheck:
    registry: Any
    reads: Any
    max_discovery_age_seconds: int
    max_items: int
    max_depth: int
    now: Any = lambda: datetime.now(timezone.utc)

    def _read(self, capability: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        response = self.reads.execute(capability, dict(arguments))
        if (not isinstance(response, Mapping) or response.get("status") != "succeeded"
                or not isinstance(response.get("evidence"), Mapping)
                or not isinstance(response["evidence"].get("data"), Mapping)):
            raise PermissionError("governed SharePoint read did not succeed")
        return response["evidence"]["data"]

    def check_bytes(self, source: bytes) -> DocumentDuplicateResult:
        if not isinstance(source, bytes):
            raise ValueError("original document bytes required")
        return self.check_verified_capture(source_sha256=sha256(source).hexdigest(),
                                           source_size=len(source))

    def check_verified_capture(self, *, source_sha256: str, source_size: int) -> DocumentDuplicateResult:
        """Call only with a digest captured by a trusted authenticated ingress.

        A hash supplied directly by a user or language model is not evidence.
        """
        if type(self.max_discovery_age_seconds) is not int or self.max_discovery_age_seconds < 1:
            raise ValueError("bounded discovery freshness is required")
        try:
            run = self.registry.last_discovery()
            sites = self.registry.sites()
            if (not isinstance(run, Mapping) or run.get("success") != 1
                    or not isinstance(sites, list) or not sites
                    or type(run.get("sites_seen")) is not int
                    or run["sites_seen"] != len(sites)):
                return DocumentDuplicateResult("incomplete")
            stamp = datetime.fromisoformat(str(run["at"]).replace("Z", "+00:00"))
            current = self.now()
            if (stamp.tzinfo is None or current.tzinfo is None or current < stamp
                    or (current - stamp).total_seconds() > self.max_discovery_age_seconds):
                return DocumentDuplicateResult("incomplete")
            snapshot = tuple(sorted((row["site_id"], row["enabled"], row["last_seen"], row["revision"])
                                    for row in sites))
            if (len({row[0] for row in snapshot}) != len(snapshot)
                    or any(not isinstance(row[0], str) or not row[0] or row[2] != run["at"]
                           for row in snapshot)):
                return DocumentDuplicateResult("incomplete")
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            return DocumentDuplicateResult("incomplete")

        roots = []
        complete = True
        for site_id, enabled, _, _ in snapshot:
            if enabled != 1:
                complete = False
                continue
            try:
                data = self._read("knowledge.library.search", {"site_id": site_id})
                libraries = data.get("items")
                if (data.get("site_id") != site_id or not isinstance(libraries, list)
                        or data.get("count") != len(libraries)
                        or data.get("next_page_cursor") or data.get("@odata.nextLink")):
                    raise ValueError("incomplete SharePoint library listing")
                for library in libraries:
                    if (not isinstance(library, Mapping) or not isinstance(library.get("id"), str)
                            or not library["id"].strip() or library.get("driveType") != "documentLibrary"):
                        raise ValueError("unknown SharePoint library")
                    roots.append((site_id, library["id"], None))
                    if len(roots) > self.max_items:
                        raise ValueError("SharePoint library bound exceeded")
            except (PermissionError, LookupError, OSError, ValueError, RuntimeError):
                complete = False

        def list_children(*, site_id, drive_id, folder_id):
            args = {"site_id": site_id, "drive_id": drive_id}
            if folder_id is not None:
                args["folder_id"] = folder_id
            data = self._read("knowledge.document.search", args)
            if (data.get("site_id") != site_id or data.get("drive_id") != drive_id
                    or not isinstance(data.get("items"), list)
                    or data.get("count") != len(data["items"])):
                raise ValueError("incomplete SharePoint folder listing")
            # Existing reader rejects paged Graph responses. A future paged
            # provider must explicitly report a complete listing here.
            return {**data, "coverage_complete": not bool(
                data.get("next_page_cursor") or data.get("@odata.nextLink"))}

        def read_fingerprint(*, site_id, drive_id, item_id):
            return self._read("knowledge.document.hash.read", {
                "site_id": site_id, "drive_id": drive_id, "item_id": item_id})

        result = find_duplicate_fingerprint(
            source_sha256=source_sha256, source_size=source_size,
            roots=roots, scopes_complete=complete, list_children=list_children,
            read_content=None, read_fingerprint=read_fingerprint,
            max_items=self.max_items, max_depth=self.max_depth)
        if result.status != "not_found":
            return result
        # Do not report a negative if discovery or any site switch changed
        # while provider reads were in progress.
        try:
            current_sites = self.registry.sites()
            current_snapshot = tuple(sorted((row["site_id"], row["enabled"], row["last_seen"], row["revision"])
                                            for row in current_sites))
            if self.registry.last_discovery() != run or current_snapshot != snapshot:
                return DocumentDuplicateResult("incomplete")
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            return DocumentDuplicateResult("incomplete")
        return result


@dataclass(frozen=True)
class TeamsDocumentDuplicateGate:
    """Use only document fingerprints from the signed Teams gateway ingress."""
    identity_binder: Any
    duplicates: GovernedSharePointDuplicateCheck

    def check(self, *, microsoft_tenant_id: str, microsoft_object_id: str,
              conversation_id: str, message_id: str,
              document: Mapping[str, Any]) -> DocumentDuplicateResult:
        evidence = TeamsConversationPrincipalEvidence(
            microsoft_tenant_id=microsoft_tenant_id, microsoft_object_id=microsoft_object_id,
            authentication_assurance="botframework-authenticated",
            conversation_id=conversation_id, message_id=message_id)
        principal = self.identity_binder.bind(evidence)
        if (principal is None or principal.organization_id != "aot"
                or getattr(principal, "client_id", None) is not None):
            raise PermissionError("AOT document requester is not authorized")
        return self.duplicates.check_verified_capture(
            source_sha256=document.get("sha256"), source_size=document.get("size"))
