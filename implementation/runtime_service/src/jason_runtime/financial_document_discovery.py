"""Phase 1 financial evidence discovery over existing governed mail reads.

No provider access, scheduler, new database, or financial mutation lives here.
Unknown ownership is never promoted to AOT finance; personal documents are not
persisted. Callers supply established governed read functions and audit state.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Callable, Mapping

_REQUIRED = {"issuer", "account_type", "last4", "legal_owner", "ledger_account_id",
             "evidence_ref", "verification_status"}
_VENDOR_REQUIRED = {"vendor_name", "vendor_id", "legal_owner", "evidence_ref",
                    "verification_status"}
_CANONICAL_REQUIRED = {"site_url", "library", "invoice_root", "year_folder_strategy",
                       "filename_template"}


def attachment_identification_scope(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Narrow, separately reviewed business-intake configuration, off by default."""
    cfg = policy.get("attachment_identification")
    if cfg is None:
        return {}
    if (not isinstance(cfg, Mapping) or set(cfg) != {"enabled", "mailboxes", "invoice_keywords"}
            or type(cfg["enabled"]) is not bool):
        raise ValueError("invalid attachment identification policy")
    boxes, keywords = cfg["mailboxes"], cfg["invoice_keywords"]
    if (not isinstance(boxes, list) or any(not isinstance(b, str) for b in boxes)
            or len(boxes) != len(set(boxes)) or not set(boxes) <= set(policy["approved_mailboxes"])
            or not isinstance(keywords, list) or any(not isinstance(k, str) or not k.strip()
                or k != k.strip().casefold() or len(k) > 64 for k in keywords)):
        raise ValueError("invalid attachment identification intake selectors")
    if not cfg["enabled"]:
        return {}
    filing, rules = policy.get("invoice_filing", {}), policy["detection_rules"]
    owners, excluded = filing.get("business_owners"), filing.get("excluded_vendors")
    limit = rules.get("max_attachment_hash_bytes", 4194304)
    if (not boxes or not keywords or not isinstance(owners, list) or not owners
            or not isinstance(excluded, list)
            or any(not isinstance(v, str) or not v.strip() for v in [*owners, *excluded])
            or len({v.strip().casefold() for v in owners}) != len(owners)
            or "invoice" not in rules["document_types"] or ".pdf" not in rules["allowed_extensions"]
            or type(limit) is not int or not 1 <= limit <= 8388608):
        raise ValueError("attachment identification requires bounded invoice intake and business owners")
    return {"mailboxes": tuple(boxes), "invoice_keywords": tuple(keywords),
            "business_owners": tuple(owners), "excluded_vendors": tuple(excluded), "max_bytes": limit,
            "account_mappings": tuple(dict(m) for m in policy.get("vendor_mappings", [])
                                      if isinstance(m, Mapping) and m.get("billing_account_sha256"))}


def document_validation_sites(policy: Mapping[str, Any]) -> frozenset[str] | None:
    """An explicit, non-enforcing search scope; never infer sites from grants."""
    cfg = policy.get("document_duplicate_check")
    if cfg is None:
        return None
    if not isinstance(cfg, Mapping):
        raise ValueError("invalid document duplicate-check policy")
    mode = cfg.get("validation_only", False)
    if type(mode) is not bool:
        raise ValueError("validation_only must be boolean")
    if not mode:
        if "approved_site_ids" in cfg:
            raise ValueError("approved site IDs are only for read-only validation")
        return None
    sites = cfg.get("approved_site_ids")
    if (not isinstance(sites, list) or not sites or len(sites) > 100
            or any(not isinstance(s, str) or not s or s != s.strip()
                   or any(c.isspace() or c in "*?" for c in s) for s in sites)
            or len(set(sites)) != len(sites)):
        raise ValueError("exact distinct approved site IDs required")
    if cfg.get("enabled") is not True:
        return None
    return frozenset(sites)


def finance_service_scope(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Accept the original single mailbox or an exact manifest-bound list."""
    service = policy.get("service_identity")
    boxes = policy.get("approved_mailboxes")
    if (not isinstance(service, dict) or "mailboxes" in service or "attachment_identification" in service or "facts_only" in service
            or not isinstance(boxes, list) or not 1 <= len(boxes) <= 100
            or any(not isinstance(m, str) or m != m.strip().casefold()
                   or not re.fullmatch(r"[^@\s,*?]+@[^@\s,*?]+", m) for m in boxes)):
        raise ValueError("exact approved finance mailboxes required")
    # The existing service binding and invoice promotion digest cover these
    # trust anchors. Request arguments cannot select a sealer or a public key.
    if "microsoft_arc" in service:
        from connectors.microsoft_graph.microsoft_arc import validate_arc_policy
        validate_arc_policy(service["microsoft_arc"])
    identification = attachment_identification_scope(policy)
    extra = {"attachment_identification": identification} if identification else {}
    # A manual validation with financial discovery disabled permits only the
    # already governed derived attachment facts operation, not mailbox reads.
    facts_only = not policy["enabled"] and bool(document_validation_sites(policy)) and bool(identification)
    if facts_only:
        extra["facts_only"] = True
    if "approved_mailboxes_sha256" not in service:
        if boxes != [service.get("mailbox")]:
            raise ValueError("one exact approved finance mailbox required")
        return dict(service, enabled=policy["enabled"] or facts_only, **extra)
    digest = hashlib.sha256("\n".join(boxes).encode("utf-8")).hexdigest()
    if ("mailbox" in service or boxes != sorted(set(boxes))
            or service["approved_mailboxes_sha256"] != digest):
        raise ValueError("exact approved finance mailbox list changed")
    return dict(service, enabled=policy["enabled"] or facts_only, mailboxes=tuple(boxes), **extra)


def validate_policy(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Reject unverified identity claims and invalid operational configuration."""
    if policy.get("schema_version") != 1 or type(policy.get("enabled")) is not bool:
        raise ValueError("Phase 1 policy must be schema 1 and disabled until governed activation")
    mailboxes = policy.get("approved_mailboxes")
    if not isinstance(mailboxes, list) or not mailboxes or any(
        not isinstance(m, str) or "@" not in m or m != m.strip().lower() for m in mailboxes
    ) or len(mailboxes) != len(set(mailboxes)):
        raise ValueError("exact distinct approved mailbox addresses required")
    rules = policy.get("detection_rules")
    if not isinstance(rules, dict) or any(not isinstance(rules.get(k), list) or not rules[k] or
       any(not isinstance(v, str) or not v.strip() or len(v) > 64 for v in rules[k])
       for k in ("subject_keywords", "allowed_extensions", "document_types")):
        raise ValueError("detection rules require configured nonempty string lists")
    if any(not ext.startswith(".") for ext in rules["allowed_extensions"]):
        raise ValueError("file extensions require leading dot")
    review = policy.get("vendor_review")
    if review is not None and (not isinstance(review, dict) or type(review.get("enabled")) is not bool):
        raise ValueError("vendor review must be explicitly enabled or disabled")
    filing = policy.get("invoice_filing", {})
    if (isinstance(filing, Mapping) and "require_sharepoint_duplicate_check" in filing
            and type(filing["require_sharepoint_duplicate_check"]) is not bool):
        raise ValueError("SharePoint duplicate check must be explicitly enabled or disabled")
    document_check = policy.get("document_duplicate_check")
    if document_check is not None:
        if (not isinstance(document_check, Mapping)
                or not {"enabled", "max_discovery_age_seconds", "max_items", "max_depth"} <= set(document_check)
                or set(document_check) - {"enabled", "max_discovery_age_seconds", "max_items", "max_depth",
                                           "validation_only", "approved_site_ids"}
                or type(document_check["enabled"]) is not bool
                or type(document_check["max_discovery_age_seconds"]) is not int
                or not 1 <= document_check["max_discovery_age_seconds"] <= 604800
                or type(document_check["max_items"]) is not int or not 1 <= document_check["max_items"] <= 100000
                or type(document_check["max_depth"]) is not int or not 0 <= document_check["max_depth"] <= 128):
            raise ValueError("invalid bounded document duplicate-check policy")
        validation_sites = document_validation_sites(policy)
        if validation_sites and (policy["enabled"] or
                (isinstance(filing, Mapping) and filing.get("enabled") is True)):
            raise ValueError("read-only document validation requires discovery and filing disabled")
        if (document_check["enabled"] and isinstance(filing, Mapping)
                and filing.get("enabled") is True
                and filing.get("require_sharepoint_duplicate_check") is not True):
            raise ValueError("invoice filing must use the enabled SharePoint duplicate check")
    hash_limit = rules.get("max_attachment_hash_bytes", 4 * 1024 * 1024)
    if (isinstance(hash_limit, bool) or not isinstance(hash_limit, int)
            or not 1 <= hash_limit <= 8 * 1024 * 1024):
        raise ValueError("attachment hash limit must be 1-8388608 bytes")
    mappings = policy.get("account_mappings")
    if not isinstance(mappings, list):
        raise ValueError("account_mappings must be a list")
    seen = set()
    for entry in mappings:
        if not isinstance(entry, dict) or not _REQUIRED <= set(entry):
            raise ValueError("incomplete account mapping")
        if entry["verification_status"] not in ("verified", "candidate", "rejected"):
            raise ValueError("invalid account mapping status")
        if not isinstance(entry["last4"], str) or not re.fullmatch(r"[0-9]{4}", entry["last4"]):
            raise ValueError("account last4 must be four digits")
        if entry["verification_status"] == "verified" and not all(
            isinstance(entry[k], str) and entry[k].strip() for k in _REQUIRED - {"verification_status"}
        ):
            raise ValueError("verified mapping needs independent owner/account/ledger evidence")
        key = tuple(str(entry[k]).strip().casefold() for k in ("issuer", "account_type", "last4"))
        if key in seen:
            raise ValueError("colliding account identities must be resolved before activation")
        seen.add(key)
    vendors = policy.get("vendor_mappings", [])
    if not isinstance(vendors, list):
        raise ValueError("vendor_mappings must be a list")
    vendor_keys = set()
    for entry in vendors:
        if not isinstance(entry, dict) or not _VENDOR_REQUIRED <= set(entry):
            raise ValueError("incomplete vendor mapping")
        if entry["verification_status"] not in ("verified", "candidate", "rejected"):
            raise ValueError("invalid vendor verification status")
        if entry["verification_status"] == "verified" and not all(
            isinstance(entry[k], str) and entry[k].strip()
            for k in _VENDOR_REQUIRED - {"verification_status"}
        ):
            raise ValueError("verified vendor mapping needs independent evidence")
        key = (str(entry["vendor_name"]).strip().casefold(),
               str(entry["legal_owner"]).strip().casefold())
        if key in vendor_keys:
            raise ValueError("colliding vendor mapping identity")
        vendor_keys.add(key)
    dest = policy.get("canonical_invoice")
    if not isinstance(dest, dict) or not _CANONICAL_REQUIRED <= set(dest):
        raise ValueError("canonical invoice location must be configured")
    if not all(isinstance(dest[k], str) and dest[k].strip() for k in _CANONICAL_REQUIRED):
        raise ValueError("canonical invoice destination fields must be nonempty")
    attachment_identification_scope(policy)
    # Config changes remain subject to existing reviewed/authorized policy.
    # Never freeze a mutable filename template in application source.
    return dict(policy)


def verified_business_vendor(facts: Mapping[str, Any], policy: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Invoice ownership is established by corroborated billing entity and vendor evidence."""
    required = ("vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date")
    if not all(isinstance(facts.get(k), str) and facts[k].strip() for k in required):
        return None
    matches = [
        m for m in policy.get("vendor_mappings", [])
        if m["verification_status"] == "verified"
        and m["vendor_name"].strip().casefold() == facts["vendor_name"].strip().casefold()
        and m["legal_owner"].strip().casefold() == facts["bill_to_legal_owner"].strip().casefold()
    ]
    return matches[0] if len(matches) == 1 else None


def resolve_business_vendor(facts: Mapping[str, Any], sender: str, policy: Mapping[str, Any],
                            approved_lookup: Callable[..., Mapping[str, Any] | None] | None = None):
    """Preserve reviewed mappings; consult signed recipient decisions only when unknown."""
    mapping = verified_business_vendor(facts, policy)
    if mapping is not None or approved_lookup is None:
        return mapping
    # A rejected or candidate record is not an unknown vendor. Do not silently
    # override an existing explicit decision through the recipient workflow.
    if any(str(row.get("vendor_name", "")).casefold() == str(facts.get("vendor_name", "")).casefold()
           and str(row.get("legal_owner", "")).casefold() == str(facts.get("bill_to_legal_owner", "")).casefold()
           for row in policy.get("vendor_mappings", [])):
        return None
    if not sender:
        return None
    return approved_lookup(facts=facts, sender=sender, policy=policy)


def verified_business_account(facts: Mapping[str, Any], policy: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Match independently extracted document identity, never mailbox or issuer alone."""
    required = ("issuer", "account_type", "last4", "legal_owner")
    if not all(isinstance(facts.get(k), str) and facts[k].strip() for k in required):
        return None
    hits = [
        mapping for mapping in policy["account_mappings"]
        if mapping["verification_status"] == "verified"
        and all(str(mapping[k]).strip().casefold() == facts[k].strip().casefold() for k in required)
    ]
    return hits[0] if len(hits) == 1 else None


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode("utf-8")).hexdigest()


def read_attachment_identity(*, invoke, policy, mailbox, message, files):
    """Accept only the exact governed, minimized projection for an intake candidate."""
    from .financial_document_discovery_maintenance import attachment_body_allows_fallback
    cfg = attachment_identification_scope(policy)
    if (mailbox not in cfg.get("mailboxes", ()) or len(files) != 1
            or not attachment_body_allows_fallback(message)
            or message.get("sender_verified") is not True or not message.get("sender")
            or not isinstance(message.get("id"), str) or not message["id"]
            or not isinstance(message.get("to_recipients"), list)
            or not isinstance(message.get("cc_recipients"), list)
            or mailbox not in {str(v).strip().casefold() for v in
                               [*message["to_recipients"], *message["cc_recipients"]]}):
        return None
    att = files[0]
    name = str(att.get("name") or "").casefold()
    if (not name.endswith(".pdf") or att.get("is_inline") is not False
            or not isinstance(att.get("id"), str) or not att["id"]
            or str(att.get("content_type") or "").casefold() != "application/pdf"
            or type(att.get("size")) is not int or not 0 < att["size"] <= cfg["max_bytes"]
            or not any(k in name or k in str(message.get("subject") or "").casefold()
                       for k in cfg["invoice_keywords"])):
        return None
    args = {"mailbox": mailbox, "message_id": message["id"], "attachment_id": att["id"]}
    result = invoke("communication.mail.attachment.document.facts.read", **args)
    if (not isinstance(result, Mapping) or any(result.get(k) != v for k, v in args.items())
            or result.get("content_exposed") is not False):
        raise ValueError("governed attachment identity scope mismatch")
    if set(result) == {*args, "content_exposed"}:
        return None
    facts, digest, size = result.get("document_facts"), result.get("sha256"), result.get("size_bytes")
    keys = {"document_type", "vendor_name", "bill_to_legal_owner", "invoice_number", "invoice_date"}
    if (set(result) != {*args, "content_exposed", "document_facts", "sha256", "size_bytes"}
            or not isinstance(facts, Mapping) or set(facts) != keys or facts["document_type"] != "invoice"
            or any(not isinstance(v, str) or not v.strip() or len(v) > 120 for v in facts.values())
            or sum(o.strip().casefold() == facts["bill_to_legal_owner"].casefold()
                   for o in cfg["business_owners"]) != 1
            or any(v.strip().casefold() in facts["vendor_name"].casefold() for v in cfg["excluded_vendors"])
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or type(size) is not int or not 0 < size <= min(cfg["max_bytes"], att["size"])
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-/]{1,63}", facts["invoice_number"])):
        raise ValueError("invalid governed document identity projection")
    try:
        if datetime.strptime(facts["invoice_date"], "%Y-%m-%d").date().isoformat() != facts["invoice_date"]:
            raise ValueError
    except ValueError:
        raise ValueError("invalid governed invoice date") from None
    return dict(facts), digest


def discover(
    *, policy: Mapping[str, Any], mailbox: str, start: str, end: str,
    search: Callable[..., Mapping[str, Any]],
    read: Callable[..., Mapping[str, Any]],
    attachments: Callable[..., Mapping[str, Any]],
    extract_identity: Callable[[Mapping[str, Any], list[Mapping[str, Any]]], Mapping[str, Any]],
    state: Any | None = None, page_size: int = 50, max_pages: int = 40,
    verify_mapping_evidence: Callable[[Mapping[str, Any]], bool] | None = None,
    verify_canonical_destination: Callable[[Mapping[str, Any]], bool] | None = None,
    hash_attachment: Callable[..., Mapping[str, Any]] | None = None,
    vendor_review_candidates: list[dict[str, Any]] | None = None,
    approved_vendor_lookup: Callable[..., Mapping[str, Any] | None] | None = None,
    attachment_identity: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Produce bounded, privacy-safe report; audit only positively verified business items.

    Production orchestration must inject already-governed provider calls.
    No unapproved mailbox, link follow, attachment download, or financial writes.
    """
    p = validate_policy(policy)
    if not p["enabled"]:
        raise ValueError("financial discovery is disabled by configuration")
    if mailbox not in p["approved_mailboxes"]:
        raise ValueError("mailbox not approved by financial intake configuration")
    if not 1 <= page_size <= 50 or not 1 <= max_pages <= 200:
        raise ValueError("invalid bounded discovery limits")
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    finish = datetime.fromisoformat(end.replace("Z", "+00:00"))
    if begin.tzinfo is None or finish.tzinfo is None or not begin < finish:
        raise ValueError("bounded timezone-aware interval required")
    rules = p["detection_rules"]
    keywords = tuple(v.casefold() for v in rules["subject_keywords"])
    extensions = tuple(v.casefold() for v in rules["allowed_extensions"])
    types = set(rules["document_types"])
    scanned = eligible = deferred = hashed_documents = 0
    items: list[dict[str, Any]] = []
    pending_vendor_reviews: list[dict[str, Any]] = []
    seen_messages: set[str] = set()
    visited_pages: set[str] = set()
    cursor = None
    complete = False
    run_date = begin.astimezone(timezone.utc).date().isoformat()
    for _ in range(max_pages):
        result = search(mailbox=mailbox, received_after=start, received_before=end,
                        page_size=page_size, **({"page_cursor": cursor} if cursor else {}))
        if result.get("mailbox") != mailbox or not isinstance(result.get("items"), list):
            raise ValueError("provider message response violated mailbox boundary")
        for msg in result["items"]:
            mid = str(msg.get("id") or "")
            if not mid or mid in seen_messages:
                continue
            seen_messages.add(mid)
            scanned += 1
            if not msg.get("has_attachments") and not any(k in str(msg.get("subject") or "").casefold() for k in keywords):
                continue
            detailed = read(mailbox=mailbox, message_id=mid)
            if (detailed.get("mailbox") != mailbox or not isinstance(detailed.get("item"), dict)
                    or detailed["item"].get("id", mid) != mid):
                raise ValueError("provider exact message read violated mailbox boundary")
            attachment_data = attachments(mailbox=mailbox, message_id=mid, page_size=25)
            if (attachment_data.get("mailbox") != mailbox or attachment_data.get("message_id", mid) != mid
                    or not isinstance(attachment_data.get("items"), list)):
                raise ValueError("provider attachment metadata violated mailbox boundary")
            if len(attachment_data["items"]) >= 25 or attachment_data.get("has_more"):
                deferred += 1  # bounded attachment metadata may be incomplete
                continue
            files = [a for a in attachment_data["items"] if not a.get("is_inline") and
                     any(str(a.get("name") or "").casefold().endswith(ext) for ext in extensions)]
            # The extractor must provide independently corroborated identity facts.
            # No business/personal document contents or unknown candidates enter audit.
            facts = extract_identity(detailed["item"], files)
            identity_hash = None
            if not facts and attachment_identity is not None and mailbox in attachment_identification_scope(p).get("mailboxes", ()):
                item = detailed["item"]
                if (item.get("sender_verified") is True and item.get("sender")
                        and str(item["sender"]).casefold() == str(msg.get("sender") or "").casefold()
                        and all(isinstance(a, Mapping) and type(a.get("is_inline")) is bool
                                for a in attachment_data["items"])
                        and len([a for a in attachment_data["items"] if a["is_inline"] is False]) == 1):
                    derived = attachment_identity(policy=p, mailbox=mailbox, message=item, files=files)
                    if derived is not None:
                        facts, identity_hash = derived
                        if hash_attachment is None:
                            raise PermissionError("attachment identification requires governed independent hash verification")
            doc_type = facts.get("document_type")
            if doc_type not in types:
                deferred += 1
                continue
            is_invoice = doc_type == "invoice"
            verified_sender = (str(detailed["item"].get("sender") or "").casefold()
                               if detailed["item"].get("sender_verified") is True
                               and str(detailed["item"].get("sender") or "").casefold()
                               == str(msg.get("sender") or "").casefold() else "")
            mapping = (resolve_business_vendor(facts, verified_sender, p, approved_vendor_lookup) if is_invoice
                       else verified_business_account(facts, p))
            if (mapping is None or verify_mapping_evidence is None
                    or not verify_mapping_evidence(mapping)):
                # Unknown documents remain unfiled and out of the financial
                # audit. A narrowly scoped, in-memory review candidate may be
                # handed to the existing confirmation flow only when the
                # email explicitly identifies an approved AOT billing entity.
                review = p.get("vendor_review", {})
                owners = p.get("invoice_filing", {}).get("business_owners", [])
                item = detailed["item"]
                sender = str(msg.get("sender") or "").strip().casefold()
                to = item.get("to_recipients")
                cc = item.get("cc_recipients")
                if (vendor_review_candidates is not None and is_invoice and mapping is None
                        and isinstance(review, Mapping) and review.get("enabled") is True
                        and isinstance(owners, list)
                        and sum(isinstance(owner, str) and bool(owner.strip()) and owner.strip().casefold()
                                == str(facts.get("bill_to_legal_owner") or "").strip().casefold()
                                for owner in owners) == 1
                        and all(isinstance(facts.get(k), str) and facts[k].strip()
                                for k in ("vendor_name", "invoice_number", "invoice_date"))
                        and item.get("sender_verified") is True and sender
                        and sender == str(item.get("sender") or "").strip().casefold()
                        and isinstance(to, list) and isinstance(cc, list)
                        and mailbox.casefold() in {str(v).strip().casefold() for v in [*to, *cc]}
                        and len(files) == 1 and str(files[0].get("name") or "").casefold().endswith(".pdf")
                        and isinstance(files[0].get("id"), str) and files[0]["id"].strip()):
                    pending_vendor_reviews.append({
                        "mailbox": mailbox, "message_id": mid,
                        "attachment_id": files[0]["id"], "sender": sender,
                        "vendor_name": facts["vendor_name"],
                        "bill_to_legal_owner": facts["bill_to_legal_owner"],
                        "invoice_number": facts["invoice_number"],
                        "invoice_date": facts["invoice_date"],
                        "window_start": start, "window_end": end,
                        **({"attachment_sha256": identity_hash} if identity_hash else {}),
                    })
                deferred += 1
                continue
            filing = is_invoice and p.get("invoice_filing", {}).get("enabled") is True
            if filing and detailed["item"].get("sender_verified") is not True:
                deferred += 1
                continue
            if is_invoice and (filing or mapping.get("billing_account_sha256")):
                sender = str(msg.get("sender") or "").casefold()
                if (not sender or sender != str(detailed["item"].get("sender") or "").casefold()
                        or sender not in {s.casefold() for s in mapping.get("billing_senders", [])}):
                    deferred += 1
                    continue
            if is_invoice and (verify_canonical_destination is None
                    or not verify_canonical_destination(p["canonical_invoice"])):
                deferred += 1
                continue
            # Existing hash reads still require independently verified ownership.
            # Attachment-derived identity uses a separate opt-in business intake
            # read; its exact fingerprint must match the independent hash.
            verified_files = []
            for att in files:
                entry = {"name": att.get("name"), "size": att.get("size"),
                         "sha256": None, "hash_status": "not_available"}
                if hash_attachment is not None:
                    aid = str(att.get("id") or "")
                    if not aid:
                        raise ValueError("eligible file attachment lacks provider ID")
                    digest = hash_attachment(
                        mailbox=mailbox, message_id=mid, attachment_id=aid,
                        max_bytes=rules.get("max_attachment_hash_bytes", 4 * 1024 * 1024),
                    )
                    if (digest.get("mailbox") != mailbox
                            or digest.get("message_id") != mid
                            or digest.get("attachment_id") != aid
                            or digest.get("content_exposed") is not False
                            or not isinstance(digest.get("sha256"), str)
                            or not re.fullmatch(r"[0-9a-f]{64}", digest["sha256"])):
                        raise ValueError("governed attachment hash mismatch")
                    if identity_hash is not None and digest["sha256"] != identity_hash:
                        raise ValueError("attachment changed after governed document identification")
                    entry.update(sha256=digest["sha256"], hash_status="verified")
                    if is_invoice and p.get("invoice_filing", {}).get("enabled") is True:
                        entry["attachment_id"] = aid
                        entry["size_bytes"] = digest.get("size_bytes")
                verified_files.append(entry)
            if files and all(f["hash_status"] == "verified" for f in verified_files):
                hashed_documents += 1
            eligible += 1
            business_ref = (mapping["vendor_id"] if is_invoice
                            else mapping["ledger_account_id"])
            # Distinct deliveries may share an Internet Message-ID. Retain
            # both provider identities for the all-mailbox conflict check.
            key = _digest(mailbox, mid if filing else str(msg.get("internet_message_id") or mid), business_ref)
            record = {
                "source_key": key, "mailbox": mailbox, "provider_message_id": mid,
                "internet_message_id": str(msg.get("internet_message_id") or ""),
                "received_at": str(msg.get("received_at") or ""),
                "sender": str(msg.get("sender") or ""),
                "subject": str(msg.get("subject") or ""),
                "to_recipients": detailed["item"].get("to_recipients") or [],
                "cc_recipients": detailed["item"].get("cc_recipients") or [],
                "reply_to": detailed["item"].get("reply_to") or [],
                "document_type": facts.get("document_type"),
                "vendor": facts.get("vendor_name") if is_invoice else facts.get("vendor"),
                "invoice_number": facts.get("invoice_number"),
                "po_reference": facts.get("po_reference"),
                "document_date": facts.get("invoice_date") if is_invoice else facts.get("document_date"),
                "amount": facts.get("amount"),
                "ledger_account_id": None if is_invoice else mapping["ledger_account_id"],
                "vendor_id": mapping["vendor_id"] if is_invoice else None,
                "mapping_evidence": mapping["evidence_ref"],
                "canonical_invoice_handoff": ({
                    "destination": dict(p["canonical_invoice"]),
                    "vendor_name": facts["vendor_name"],
                    "vendor_id": mapping["vendor_id"],
                    "invoice_number": facts["invoice_number"],
                    "invoice_date": facts["invoice_date"],
                    "amount": facts.get("amount"),
                    "source_message_id": mid,
                    "attachment_hash_status": (
                        "verified" if files and all(f["hash_status"] == "verified"
                            for f in verified_files) else "not_available"
                    ),
                    "filing_status": "not_filed_phase1",
                } if is_invoice else None),
                "attachment_metadata": verified_files,
            }
            if is_invoice and p.get("invoice_filing", {}).get("enabled") is True:
                record["canonical_invoice_handoff"].update(
                    bill_to_legal_owner=facts["bill_to_legal_owner"],
                    sender_verified=True,
                    window_key=_digest(mailbox, start, end),
                )
            items.append(record)
        next_cursor = result.get("next_page_cursor")
        if next_cursor:
            if not isinstance(next_cursor, str) or next_cursor in visited_pages:
                raise ValueError("invalid or cyclic provider continuation")
            visited_pages.add(next_cursor)
            cursor = next_cursor
            continue
        # Conservative: legacy deployed reader has no explicit completeness signal.
        complete = result.get("coverage_complete") is True
        break
    # Never commit an incomplete or unverified scan as the daily audit report.
    if complete and vendor_review_candidates is not None:
        vendor_review_candidates.extend(pending_vendor_reviews)
    if state is not None and complete:
        for record in items:
            state.event_once(
                run_date, datetime.now(timezone.utc),
                "business_document_discovered", record,
            )
        # The aggregate contains no message IDs, sender, subject, personal
        # owner, document content or bank/transaction fields.
        summary = {
            "source_key": _digest("financial_discovery_summary", mailbox, start, end),
            "mailbox": mailbox, "window_start": start, "window_end": end,
            "scanned": scanned, "verified_business": eligible,
            "unclassified_candidates": deferred,
            "attachment_hashes_verified": (
                eligible > 0 and hashed_documents == eligible
            ),
        }
        state.event_once(
            run_date, datetime.now(timezone.utc),
            "financial_discovery_summary", summary,
        )
    return {
        "mailbox": mailbox, "window_start": start, "window_end": end,
        "coverage_complete": complete, "scanned": scanned, "verified_business": eligible,
        "unclassified_suppressed": deferred,
        "business_documents": items if complete else [],
        "report_status": "complete" if complete else "incomplete",
        "attachment_hashes_verified": (
            complete and eligible > 0 and hashed_documents == eligible
        ),
        "read_only": True,
    }


def read_daily_business_discovery_report(
    *, state: Any, run_date: str, mailbox: str | None = None,
) -> dict[str, Any]:
    """Read a reproducible daily business-only audit projection; no new storage.

    This is a read interface over the existing financial statement event chain.
    Private/ambiguous records are never queried into this report.
    """
    from datetime import date

    date.fromisoformat(run_date)
    if not state.verify_event_chain():
        raise ValueError("financial audit chain integrity check failed")
    rows = state.db.execute(
        "SELECT metadata_json FROM financial_statement_events "
        "WHERE event_type='business_document_discovered' AND run_date=? "
        "ORDER BY event_id", (run_date,)
    ).fetchall()
    docs = []
    keys = set()
    for (metadata_json,) in rows:
        row = json.loads(metadata_json)
        if mailbox is not None and row.get("mailbox") != mailbox:
            continue
        key = row.get("source_key")
        if not key or key in keys:
            continue
        keys.add(key)
        docs.append(row)
    summary_rows = state.db.execute(
        "SELECT metadata_json FROM financial_statement_events "
        "WHERE event_type='financial_discovery_summary' AND run_date=? "
        "ORDER BY event_id", (run_date,),
    ).fetchall()
    summaries = [json.loads(row[0]) for row in summary_rows]
    if mailbox is not None:
        summaries = [row for row in summaries if row.get("mailbox") == mailbox]
    return {"run_date": run_date, "mailbox": mailbox,
            "business_document_count": len(docs),
            "business_documents": docs, "audit_chain_verified": True,
            "complete_window_summaries": summaries,
            "unclassified_candidate_count": sum(
                row.get("unclassified_candidates", 0) for row in summaries
            )}



def discover_via_governed_reads(
    *, reads: Any, policy: Mapping[str, Any], mailbox: str, start: str, end: str,
    extract_identity: Callable[[Mapping[str, Any], list[Mapping[str, Any]]], Mapping[str, Any]],
    verify_mapping_evidence: Callable[[Mapping[str, Any]], bool],
    verify_canonical_destination: Callable[[Mapping[str, Any]], bool],
    state: Any | None = None,
    vendor_review_candidates: list[dict[str, Any]] | None = None,
    approved_vendor_lookup: Callable[..., Mapping[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Use Jason's existing Central Orchestrator read port, never direct Graph.

    Callers own independent authority, account evidence, and scheduling.
    """
    def invoke(capability: str, **arguments: Any) -> Mapping[str, Any]:
        outcome = reads.execute(capability, arguments)
        if not isinstance(outcome, Mapping) or outcome.get("status") != "succeeded":
            raise PermissionError("governed financial mailbox read not authorized")
        evidence = outcome.get("evidence")
        if capability == "communication.mail.attachment.document.facts.read" and (
                outcome.get("stage") != "completed" or outcome.get("capability") != capability
                or outcome.get("provider") != "microsoft_graph" or not isinstance(evidence, Mapping)
                or evidence.get("provider") != "microsoft_graph"
                or evidence.get("provider_capability") != "microsoft_graph.mail.attachment.document.facts.read"):
            raise PermissionError("attachment identification did not return governed Graph evidence")
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        if not isinstance(data, Mapping):
            raise ValueError("governed mail read did not return a data mapping")
        return data

    rules = validate_policy(policy)
    if not rules["enabled"]:
        raise ValueError("financial discovery is disabled by configuration")
    return discover(
        policy=rules, mailbox=mailbox, start=start, end=end,
        search=lambda **kw: invoke("communication.mail.message.search", **kw),
        read=lambda **kw: invoke("communication.mail.message.read", **kw),
        attachments=lambda **kw: invoke("communication.mail.attachment.search", **kw),
        hash_attachment=lambda **kw: invoke("communication.mail.attachment.hash.read", **kw),
        extract_identity=extract_identity,
        attachment_identity=lambda **kw: read_attachment_identity(invoke=invoke, **kw),
        verify_mapping_evidence=verify_mapping_evidence,
        verify_canonical_destination=verify_canonical_destination,
        vendor_review_candidates=vendor_review_candidates,
        approved_vendor_lookup=approved_vendor_lookup,
        state=state,
        page_size=rules.get("daily_scan", {}).get("page_size", 50),
        max_pages=rules.get("daily_scan", {}).get("max_pages", 40),
    )
