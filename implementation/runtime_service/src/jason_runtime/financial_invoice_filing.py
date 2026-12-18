"""Consume complete financial discovery windows in the existing governed worker.

No scheduler, provider identity, grants or approval decisions are created here.
The trusted action dispatcher must bind the service, exact source, policy digest
and destinations. Only file references and digests leave this process.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

from connectors.core.contracts import ConnectorRequest, ConnectorResult, ConnectorTransportError
from connectors.microsoft_graph.sharepoint_files import FileCreateIndeterminate
from .document_matching import find_duplicate_document
from .financial_document_discovery import (
    _digest, finance_service_scope, read_daily_business_discovery_report, validate_policy, resolve_business_vendor,
)
from .financial_document_discovery_maintenance import (
    _FIELD_RE, account_invoice_facts, explicit_message_document_facts, reviewed_mapping_evidence,
)
from .financial_statement_maintenance import extract_pdf_text


class InvoiceReview(ValueError):
    """Fixed codes only. No original message, document text or provider URL."""


def _check(ok, code):
    if not ok:
        raise InvoiceReview(code)


def _segment(value):
    _check(isinstance(value, str) and 0 < len(value) <= 255
           and value == value.strip(" .") and not value.startswith("~$")
           and not re.search(r'[\x00-\x1f"*:<>?/\\|#%\x7f]', value)
           and not re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9]|desktop\.ini|forms)", value),
           "unsafe_name")
    return value


def _identifier(value):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9!_-]{1,256}", value),
           "invalid_item_id")
    return value


def _filename(template, vendor, issued, number):
    tokens = {"Vendor": vendor, "YYYY-MM-DD": issued, "InvoiceNumber": number, ".ext": ".pdf"}
    _check(all(template.count(k) == 1 for k in tokens) and template.endswith(".ext"),
           "naming_policy")
    return _segment(re.sub("|".join(map(re.escape, tokens)),
                           lambda m: tokens[m.group()], template))


def _pdf_text(data):
    _check(data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"), "invalid_pdf")
    try:
        return extract_pdf_text(data, require_complete=True)
    except ImportError:
        raise RuntimeError("PDF reader not installed") from None
    except Exception:
        raise InvoiceReview("unreadable_pdf") from None


def _pdf_matches(data, handoff, mapping=None):
    text = _pdf_text(data)
    _check(not re.search(r"(?i)\b(?:credit memo|credit note|pro forma|quotation|estimate|"
                         r"packing slip|purchase order only|not an invoice)\b", text), "document_type")
    if mapping and mapping.get("billing_account_sha256"):
        facts = account_invoice_facts(text, mapping, pdf=True)
        _check(facts, "ambiguous_pdf")
    else:
        for key in ("vendor", "bill_to", "invoice_number", "invoice_date"):
            values = {v.strip().casefold() for v in _FIELD_RE[key].findall(text)}
            _check(len(values) == 1, "ambiguous_pdf")
        facts = explicit_message_document_facts({"body": text}, [])
    for k in ("vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date"):
        _check(facts.get(k, "").casefold() == handoff[k].casefold(), "pdf_mismatch")
    return text


@dataclass(frozen=True)
class InvoiceFiling:
    """Service adapter for the existing action port and Central Orchestrator.

    Only the service may request a transfer from the verified audit. An
    approved plan binds the invoice, mailbox, folder and exact policy bytes.
    """
    mail: Any
    mail_context: Any
    files: Any
    policy_sha256: str
    actions: Any
    scope: Any
    audit: Any
    policy_path: Path
    state: Any
    vendor_review: Any | None = None
    document_duplicate_checker: Any | None = None
    attachment_verifier: Any | None = None

    capability = "documentation.invoice.file"
    capabilities = frozenset({capability})
    provider_name = "microsoft_graph_sharepoint_write"

    def invoker(self):
        from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker

        return GovernedConnectorCapabilityInvoker(
            connectors={self.provider_name: self},
            provider_capability_map={(self.provider_name, self.capability): self.capability},
        )

    def execute(self, request):
        raise PermissionError("invoice filing requires a prepared execution plan")

    def _verified_window(self, policy, run_date, report):
        state = self.state
        policy = validate_policy(policy)
        digest = sha256(state._canonical_event_bytes(policy)).hexdigest()
        config = policy["invoice_filing"]
        service = policy["service_identity"]
        ctx = self.mail_context
        finance_service_scope(policy)
        boxes = policy["approved_mailboxes"]
        dest = policy["canonical_invoice"]
        drive = _identifier(config["drive_id"])
        root_id = _identifier(config["root_id"])
        if (not policy["enabled"] or config.get("enabled") is not True
                or config.get("schema_version") != 1 or digest != self.policy_sha256
                or service["subject_id"] != ctx.principal_id or service["client_id"] != ctx.client_id
                or ctx.requester_kind != "service" or ctx.organization_id != "aot"
                or (report.get("mailboxes") != boxes and report.get("mailbox") not in boxes)
                or dest.get("provider_readback_ref") != f"sharepoint:drive:{drive}:folder:{root_id}"
                or dest["year_folder_strategy"] != "invoice_issue_year"
                or ctx.mode != "observe" or ctx.capability != "microsoft_graph.mail.attachment.hash.read"
                or not callable(getattr(self.actions, "execute", None)) or not callable(getattr(self.audit, "append", None))):
            raise PermissionError("invoice filing scope is not installed or has changed")
        for field in ("business_owners", "excluded_vendors"):
            values = config.get(field)
            _check(isinstance(values, list) and values
                   and all(isinstance(v, str) and v.strip() for v in values), "missing_restrictions")
        saved = read_daily_business_discovery_report(state=state, run_date=run_date)
        covered = {s["mailbox"] for s in saved["complete_window_summaries"]
                   if all(s.get(k) == report[k] for k in ("window_start", "window_end"))}
        _check(set(boxes) <= covered, "missing_window")
        return {d["source_key"]: d for d in saved["business_documents"]
                if d["mailbox"] in boxes and (d.get("canonical_invoice_handoff") or {}).get("window_key")
                == _digest(d["mailbox"], report["window_start"], report["window_end"])}

    def file_window(self, *, state, policy, run_date, report):
        if report.get("coverage_complete") is not True or report.get("report_status") != "complete":
            raise PermissionError("verified complete discovery required")
        if self.state is not state:
            raise PermissionError("invoice audit store changed")
        evidence = self._verified_window(policy, run_date, report)
        # A conflicting pair in one window must be reviewed before either
        # version becomes canonical. Do not choose the first email by order.
        versions = {}
        fresh = [d for d in report["business_documents"] if d["document_type"] == "invoice"]
        mismatched = {d["source_key"] for d in fresh if evidence.get(d["source_key"]) != d}
        for row in [*evidence.values(), *fresh]:
            invoice = (row["vendor_id"], row["invoice_number"].casefold(), row["document_date"])
            versions.setdefault(invoice, set()).add(tuple(a.get("sha256") for a in row["attachment_metadata"]))
        outcome = {"filed": 0, "reused": 0, "review": 0, "exceptions": []}
        for doc in report["business_documents"]:
            if doc["document_type"] != "invoice":
                continue
            key = doc["source_key"]
            try:
                _check(key not in mismatched, "discovery_changed")
                invoice = (doc["vendor_id"], doc["invoice_number"].casefold(), doc["document_date"])
                _check(len(versions[invoice]) == 1, "conflicting_attachments")
                plan, _ = self._prepare(doc, policy, run_date, report)
                output = self.actions.execute(self.scope, self.capability, dict(plan))
                data = output.get("data") or {}
                result = data.get("result")
                if data.get("source_key") != key or data.get("sha256") != plan["sha256"]:
                    raise PermissionError("invoice receipt changed")
                if result == "review":
                    code = str(data.get("reason", ""))
                    raise InvoiceReview(code if re.fullmatch("[a-z_]{1,40}", code) else "provider_review")
                if result == "duplicate":
                    receipt = state.db.execute(
                        "SELECT 1 FROM financial_statement_events WHERE event_type='invoice_duplicate' "
                        "AND json_extract(metadata_json,'$.source_key')=? "
                        "AND json_extract(metadata_json,'$.sha256')=? "
                        "AND json_extract(metadata_json,'$.policy_sha256')=?",
                        (key, plan["sha256"], self.policy_sha256)).fetchone()
                    if not receipt or not state.verify_event_chain():
                        raise PermissionError("verified duplicate receipt is missing")
                    outcome["duplicate"] = outcome.get("duplicate", 0) + 1
                    continue
                if result not in ("filed", "reused"):
                    raise PermissionError("invoice execution not confirmed")
                receipt = state.db.execute(
                    "SELECT 1 FROM financial_statement_events WHERE event_type='invoice_verified' "
                    "AND json_extract(metadata_json,'$.source_key')=? "
                    "AND json_extract(metadata_json,'$.invoice_key')=? "
                    "AND json_extract(metadata_json,'$.sha256')=? "
                    "AND json_extract(metadata_json,'$.drive_id')=?",
                    (key, plan["invoice_key"], plan["sha256"], plan["drive_id"])).fetchone()
                if not receipt or not state.verify_event_chain():
                    raise PermissionError("verified SharePoint receipt is missing")
                outcome[result] += 1
            except InvoiceReview as exc:
                reason = str(exc)
                outcome["review"] += 1
                outcome["exceptions"].append({"source_key": key, "reason": reason})
                state.event_once(run_date, datetime.now(timezone.utc), "invoice_filing_review",
                                 {"source_key": _digest(key, reason), "source": key, "reason": reason})
        return outcome

    def _bound_execution(self, request: ConnectorRequest):
        from orchestrator.connector_invoker import ProviderPreparedExecution

        ctx, args = request.context, request.arguments
        if (ctx.mode != "execute" or ctx.capability != self.capability
                or ctx.requester_kind != "service" or ctx.organization_id != "aot"
                or ctx.principal_id != self.mail_context.principal_id
                or ctx.client_id != self.mail_context.client_id
                or self.scope.policy_id not in ctx.policy_ids):
            raise PermissionError("exact financial service required")
        policy = json.loads(self.policy_path.read_text())
        # Re-read the verified evidence. Caller-supplied document facts,
        # source identifiers and paths can never substitute for this record.
        docs = self._verified_window(policy, args["run_date"], args)
        doc = docs.get(args["source_key"])
        if not doc or doc["document_type"] != "invoice" or doc["mailbox"] != args.get("mailbox"):
            raise PermissionError("verified invoice evidence required")
        plan, transfer = self._prepare(doc, policy, args["run_date"], args)
        if plan != args:
            raise PermissionError("invoice plan changed")
        path = f"/drives/{quote(plan['drive_id'], safe='')}/root:/{quote(plan['destination'])}"
        return ProviderPreparedExecution(
            provider_capability=self.capability, action_method="CREATE", resource_type="driveItem",
            resource_identifier=plan["invoice_key"], normalized_path=path,
            payload=plan, opaque=ConnectorRequest(ctx, plan),
        ), transfer

    def prepare_governed_execution(self, request: ConnectorRequest):
        return self._bound_execution(request)[0]

    def execute_governed_execution(self, prepared):
        request = prepared.opaque
        if not isinstance(request, ConnectorRequest):
            raise PermissionError("invoice request missing")
        current, transfer = self._bound_execution(request)
        if current != prepared:
            raise PermissionError("invoice execution plan changed")
        plan = current.payload
        receipt = {"sha256": plan["sha256"], "source_key": plan["source_key"]}
        try:
            receipt["result"] = transfer(request)
        except InvoiceReview as exc:
            receipt.update(result="review", reason=str(exc))
        return ConnectorResult(capability=self.capability, provider=self.provider_name, data=receipt)

    def _prepare(self, doc, policy, run_date, window):
        state = self.state
        cfg, dest = policy["invoice_filing"], policy["canonical_invoice"]
        service = policy["service_identity"]
        h = doc["canonical_invoice_handoff"]
        approved = (getattr(self.vendor_review, "approved_mapping", None)
                    if policy.get("vendor_review", {}).get("enabled") is True else None)
        mapping = resolve_business_vendor(h, str(doc.get("sender") or "").casefold(), policy, approved)
        evidence_ok = (mapping and (reviewed_mapping_evidence(mapping) or
                       (callable(getattr(self.vendor_review, "verify_mapping", None))
                        and self.vendor_review.verify_mapping(mapping, policy))))
        _check(mapping and evidence_ok
               and mapping["vendor_id"] == doc["vendor_id"] == h["vendor_id"]
               and mapping["evidence_ref"] == doc["mapping_evidence"]
               and h["destination"] == dest and h["source_message_id"] == doc["provider_message_id"]
               and h["invoice_date"] == doc["document_date"] and h["invoice_number"] == doc["invoice_number"]
               and mapping["legal_owner"] in cfg["business_owners"], "unverified_invoice")
        vendor = _segment(mapping["vendor_name"])
        folder = _segment(mapping.get("folder_name", vendor))
        _check(not any(x.strip().casefold() in v.casefold()
                       for x in cfg["excluded_vendors"] for v in (vendor, folder)), "excluded_vendor")
        _check(h.get("sender_verified") is True
               and isinstance(mapping.get("billing_senders"), list) and doc["sender"]
               and doc["sender"].casefold() in [s.casefold() for s in mapping["billing_senders"]],
               "unverified_sender")
        issued, number = h["invoice_date"], _segment(h["invoice_number"])
        try:
            _check(date.fromisoformat(issued).isoformat() == issued, "invalid_issue_date")
        except ValueError:
            raise InvoiceReview("invalid_issue_date") from None
        name = _filename(dest["filename_template"], folder, issued, number)
        attachments = doc["attachment_metadata"]
        _check(len(attachments) == 1, "ambiguous_attachment")
        att = attachments[0]
        limit = policy["detection_rules"].get("max_attachment_hash_bytes", 4194304)
        size, digest = att.get("size_bytes"), att.get("sha256")
        _check(att.get("hash_status") == "verified" and att.get("attachment_id")
               and str(att["name"]).casefold().endswith(".pdf")
               and type(size) is int and 0 < size <= limit and isinstance(digest, str)
               and re.fullmatch("[a-f0-9]{64}", digest), "unverified_pdf")
        tenant, drive = service["microsoft_tenant_id"], cfg["drive_id"]
        scope = {"tenant_id": tenant, "drive_id": drive}
        source = {"mailbox": doc["mailbox"], "message_id": doc["provider_message_id"],
                  "attachment_id": att["attachment_id"], "max_bytes": limit}
        identity = _digest(mapping["vendor_id"], number.casefold(), issued)
        ref = {"source_key": doc["source_key"], "invoice_key": identity, "sha256": digest,
               "drive_id": drive, "root_id": cfg["root_id"], "policy_sha256": self.policy_sha256}
        root_path = _segment(dest["invoice_root"])
        year_path = root_path + "/" + issued[:4]
        vendor_path = year_path + "/" + folder
        file_path = vendor_path + "/" + name
        host = urlsplit(dest["site_url"])
        _check(host.scheme == "https" and re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", host.netloc)
               and not host.query and not host.fragment, "invalid_site")

        def at(path, parent, kind, expected=None):
            item = self.files.get_item_by_path(**scope, path=path)
            parent_ref = item.get("parentReference") or {}
            item_id = _identifier(item.get("id"))
            _check(isinstance(item.get(kind), Mapping) and "remoteItem" not in item
                   and item.get("name") == path.split("/")[-1]
                   and parent_ref.get("driveId") == drive
                   and (parent is None or parent_ref.get("id") == parent)
                   and (expected is None or item_id == expected), "destination_mismatch")
            return item_id

        def children(parent):
            items = self.files.list_children(**scope, item_id=parent)
            for child in items:
                link = child.get("parentReference") or {}
                _check("remoteItem" not in child and link.get("driveId") == drive
                       and link.get("id") == parent and child.get("name"), "unexpected_child")
                _identifier(child.get("id"))
            return items

        plan = MappingProxyType({
            **ref, **scope, **source, "destination": file_path, "client_id": service["client_id"],
            "principal": service["subject_id"], "create_vendor_folder_if_missing": True,
            "conflict_behavior": "fail", "run_date": run_date,
            "window_start": window["window_start"], "window_end": window["window_end"],
        })

        def transfer(action: ConnectorRequest):
            if not isinstance(action, ConnectorRequest) or action.arguments != plan:
                raise PermissionError("exact invoice transfer required")

            def event(kind, **details):
                payload = {**ref, **details}
                signature = state.event(run_date, datetime.now(timezone.utc), kind, payload)
                self.audit.append("financial.invoice." + kind, {
                    "execution_id": "invoice-" + signature[:32], "event_sha256": signature,
                    "organization_id": self.mail_context.organization_id,
                    "principal_id": service["subject_id"], "correlation_id": action.context.correlation_id,
                    "capability_name": "documentation.invoice.file",
                    "stage": "invoking" if kind.endswith("_intent") else "completed", "details": payload,
                })

            data = self.mail.verified_file_for_transfer(
                ConnectorRequest(context=self.mail_context, arguments=source),
                action=action, tenant_id=tenant, expected_sha256=digest)
            _check(len(data) == size and sha256(data).hexdigest() == digest, "source_changed")
            if (policy.get("vendor_review", {}).get("enabled") is True
                    or cfg.get("require_sharepoint_duplicate_check") is True):
                verifier = self.attachment_verifier
                _check(callable(getattr(verifier, "verify", None)) and verifier.verify(
                    mailbox=source["mailbox"], message_id=source["message_id"],
                    attachment_id=source["attachment_id"], expected_sha256=digest, max_bytes=limit) is True,
                    "source_authentication_unverified")
            if cfg.get("require_sharepoint_duplicate_check") is True:
                checker = self.document_duplicate_checker
                _check(callable(getattr(checker, "check_bytes", None)), "duplicate_check_unavailable")
                checked = checker.check_bytes(data)
                _check(getattr(checked, "status", None) in {"duplicate", "not_found"},
                       "duplicate_check_incomplete")
                if checked.status == "duplicate":
                    _check(isinstance(checked.item, tuple) and len(checked.item) == 3
                           and all(isinstance(v, str) and v for v in checked.item),
                           "duplicate_check_incomplete")
                    site_id, duplicate_drive, duplicate_item = checked.item
                    event("duplicate_verified", site_id=site_id, duplicate_drive_id=duplicate_drive,
                          item_id=duplicate_item)
                    state.event_once(run_date, datetime.now(timezone.utc), "invoice_duplicate",
                                     {**ref, "site_id": site_id, "duplicate_drive_id": duplicate_drive,
                                      "item_id": duplicate_item})
                    return "duplicate"
            root = at(root_path, None, "folder", cfg["root_id"])

            # Search the entire authorized invoice root before creating any
            # folder or file. This finds an exact copy even in another year or
            # vendor folder and regardless of filename. Other SharePoint sites
            # require their own independently authorized roots.
            scanned_items = {}

            def list_scoped(*, site_id, drive_id, folder_id):
                if site_id != dest["site_url"] or drive_id != drive or folder_id is None:
                    raise PermissionError("duplicate check scope changed")
                values = children(folder_id)
                for value in values:
                    scanned_items[value["id"]] = (folder_id, value)
                return {"site_id": site_id, "drive_id": drive_id,
                        "items": values, "coverage_complete": True}

            def read_scoped(*, site_id, drive_id, item_id):
                if site_id != dest["site_url"] or drive_id != drive or item_id not in scanned_items:
                    raise PermissionError("duplicate check item is outside the authorized root")
                return self.files.download_file(**scope, item_id=item_id)

            duplicate = find_duplicate_document(
                source=data, roots=[(dest["site_url"], drive, root)], scopes_complete=True,
                list_children=list_scoped, read_content=read_scoped,
                max_items=cfg.get("duplicate_check_max_items", 10000),
                max_depth=cfg.get("duplicate_check_max_depth", 12),
            )
            _check(duplicate.status != "incomplete", "duplicate_check_incomplete")
            if duplicate.status == "duplicate":
                item_id = duplicate.item[2]
                parent, entry = scanned_items[item_id]
                existing = [json.loads(r[0]) for r in state.db.execute(
                    "SELECT metadata_json FROM financial_statement_events "
                    "WHERE event_type='invoice_verified' AND (json_extract(metadata_json,'$.invoice_key')=? "
                    "OR json_extract(metadata_json,'$.sha256')=?)", (identity, digest))]
                _check(all(row["invoice_key"] == identity and row["drive_id"] == drive
                           and row["item_id"] == item_id
                           and row.get("stored_sha256", row["sha256"]) == digest
                           for row in existing), "conflicting_receipt")
                if not any(row["source_key"] == doc["source_key"] for row in existing):
                    event("readback_verified", item_id=item_id, parent_id=parent, name=entry["name"])
                    state.event_once(run_date, datetime.now(timezone.utc), "invoice_verified",
                                     {**ref, "item_id": item_id, "parent_id": parent,
                                      "name": entry["name"], "stored_sha256": digest})
                return "reused"

            source_text = _pdf_matches(data, h, mapping)
            year = at(year_path, root, "folder")
            year_items = children(year)
            _check(not any("file" in x and (number.casefold() in x["name"].casefold()
                       or x["name"].casefold() in {name.casefold(), str(att["name"]).casefold()})
                       for x in year_items), "invoice_in_year_folder")
            folders = [x for x in year_items if x["name"].casefold() == folder.casefold()]
            _check(len(folders) <= 1, "ambiguous_folder")
            previous = [json.loads(r[0]) for r in state.db.execute(
                "SELECT metadata_json FROM financial_statement_events "
                "WHERE event_type='invoice_verified' AND (json_extract(metadata_json,'$.invoice_key')=? "
                "OR json_extract(metadata_json,'$.sha256')=?)", (identity, digest))]
            _check(all(row["invoice_key"] == identity and row["drive_id"] == drive
                       for row in previous), "conflicting_receipt")
            if not folders:
                _check(not previous, "missing_filed_folder")
                at(year_path, root, "folder", year)
                event("folder_intent", parent_id=year, name=folder)
                try:
                    created = self.files.create_folder(**scope, parent_id=year, name=folder)
                    expected = _identifier(created.get("id"))
                except ConnectorTransportError as exc:
                    if exc.status_code != 409:
                        raise
                    expected = None
                parent = at(vendor_path, year, "folder", expected)
                event("folder_verified", item_id=parent)
            else:
                parent = at(vendor_path, year, "folder", folders[0]["id"])
            matches = []
            for entry in children(parent):
                _check("file" in entry and type(entry.get("size")) is int, "ambiguous_archive")
                # Filenames can differ for the same invoice. Inspect the
                # existing PDF rather than assuming a different name is new.
                is_pdf = entry["name"].casefold().endswith(".pdf")
                stored = (self.files.download_file(**scope, item_id=entry["id"])
                          if is_pdf or entry["size"] == size else None)
                if stored is not None:
                    _check(len(stored) == entry["size"], "archive_changed")
                same = stored is not None and sha256(stored).hexdigest() == digest
                if is_pdf and not same:
                    try:
                        archived_text = _pdf_text(stored)
                    except InvoiceReview:
                        raise InvoiceReview("archive_unreadable") from None
                    numbers = {v.strip().casefold() for v in _FIELD_RE["invoice_number"].findall(archived_text)}
                    _check(numbers, "archive_unreadable")
                    if number.casefold() in numbers:
                        _check(len(numbers) == 1, "invoice_collision")
                        try:
                            _pdf_matches(stored, h, mapping)
                        except InvoiceReview:
                            raise InvoiceReview("invoice_collision") from None
                        # Different PDF encodings are equivalent only when
                        # all extracted document text agrees. Similar line
                        # items alone are common on recurring invoices.
                        _check(" ".join(source_text.split()) == " ".join(archived_text.split()),
                               "invoice_collision")
                        same = True
                if same:
                    matches.append((entry, sha256(stored).hexdigest()))
                else:
                    legacy = entry["name"].casefold()
                    _check(legacy not in {name.casefold(), str(att["name"]).casefold()}
                           and number.casefold() not in legacy, "invoice_collision")
            _check(len(matches) <= 1, "duplicate_archive")
            if matches:
                item, stored_digest = matches[0]
                item_id, stored_name = item["id"], _segment(item["name"])
                _check(all(row["item_id"] == item_id
                           and row.get("stored_sha256", row["sha256"]) == stored_digest
                           for row in previous), "item_changed")
                result = "reused"
            else:
                _check(not previous, "missing_or_changed_file")
                at(vendor_path, year, "folder", parent)
                event("upload_intent", parent_id=parent, name=name)
                try:
                    created = self.files.create_file(**scope, parent_id=parent, name=name,
                                                     content=data, upload_host=host.netloc)
                    item_id = _identifier(created.get("id"))
                except ConnectorTransportError as exc:
                    if not isinstance(exc, FileCreateIndeterminate) and exc.status_code not in (409, 412):
                        raise
                    # Never retry a PUT blindly. Confirm a racing or lost response
                    # by exact path and full content before accepting it.
                    item_id = at(file_path, parent, "file")
                result, stored_name, stored_digest = "filed", name, digest
            at(vendor_path, year, "folder", parent)
            at(vendor_path + "/" + stored_name, parent, "file", item_id)
            saved = self.files.download_file(**scope, item_id=item_id)
            _check(sha256(saved).hexdigest() == stored_digest, "readback_mismatch")
            if not any(r["source_key"] == doc["source_key"] for r in previous):
                # Confirm canonical sink delivery before marking local success.
                event("readback_verified", item_id=item_id, parent_id=parent, name=stored_name)
                state.event_once(run_date, datetime.now(timezone.utc), "invoice_verified",
                                 {**ref, "item_id": item_id, "parent_id": parent,
                                  "name": stored_name, "stored_sha256": stored_digest})
            return result

        return plan, transfer
