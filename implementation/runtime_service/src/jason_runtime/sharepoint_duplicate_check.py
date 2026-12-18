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
    approved_site_ids: frozenset[str] | None = None
    attachment_reads: Any = None
    validation_scope_current: Any = None

    def _scope_current(self) -> bool:
        return (self.validation_scope_current is None or self.validation_scope_current())

    def check_mail_attachment(self, **reference: str) -> tuple[bool, DocumentDuplicateResult]:
        """Use authenticated, derived Graph facts and a trusted byte fingerprint."""
        import re
        if (not self.approved_site_ids or not self._scope_current() or self.attachment_reads is None
                or set(reference) != {"mailbox", "message_id", "attachment_id"}
                or any(not isinstance(v, str) or not v.strip() for v in reference.values())):
            raise PermissionError("exact governed attachment reference required")
        capability = "communication.mail.attachment.document.facts.read"
        outcome = self.attachment_reads.execute(capability, reference)
        if not self._scope_current():
            raise PermissionError("document validation configuration changed")
        evidence = outcome.get("evidence") if isinstance(outcome, Mapping) else None
        if (not isinstance(evidence, Mapping) or outcome.get("status") != "succeeded"
                or outcome.get("stage") != "completed" or outcome.get("capability") != capability
                or outcome.get("provider") != "microsoft_graph" or evidence.get("provider") != "microsoft_graph"
                or evidence.get("provider_capability") != "microsoft_graph.mail.attachment.document.facts.read"):
            raise PermissionError("governed attachment identification unavailable")
        data = evidence.get("data")
        if (not isinstance(data, Mapping) or data.get("content_exposed") is not False
                or any(data.get(k) != v for k, v in reference.items())):
            raise PermissionError("attachment identification scope mismatch")
        if set(data) == {*reference, "content_exposed"}:
            return False, DocumentDuplicateResult("incomplete")
        facts, digest, size = data.get("document_facts"), data.get("sha256"), data.get("size_bytes")
        if (set(data) != {*reference, "content_exposed", "document_facts", "sha256", "size_bytes"}
                or not isinstance(facts, Mapping) or facts.get("document_type") != "invoice"
                or set(facts) != {"document_type", "vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date"}
                or any(not isinstance(v, str) or not v.strip() or len(v) > 120 for v in facts.values())
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or type(size) is not int or not 1 <= size <= 8 * 1024 * 1024):
            raise ValueError("invalid governed attachment identity evidence")
        return True, self.check_verified_capture(source_sha256=digest, source_size=size)

    def _read(self, capability: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self._scope_current():
            raise PermissionError("document validation configuration changed")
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
        if not self._scope_current():
            return DocumentDuplicateResult("incomplete")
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
        scope = self.approved_site_ids
        if scope is not None and not scope:
            return DocumentDuplicateResult("incomplete")
        complete = scope is None or scope <= {row[0] for row in snapshot}
        for site_id, enabled, _, _ in snapshot:
            if scope is not None and site_id not in scope:
                continue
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
        if not self._scope_current():
            return DocumentDuplicateResult("incomplete")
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
