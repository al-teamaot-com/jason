"""Read-only reference catalog for owner-authorized Autotask template snapshots.

No browser access, provider dispatch, approval, database, or live writer occurs
here. A trusted existing communications configuration supplies a versioned JSON
snapshot and exact digest. Presence/active status is never send authorization.
"""
from __future__ import annotations

import hashlib
import json
import copy
import re
from pathlib import Path
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence

REFERENCE_POLICY_FILE = "autotask_reference_catalog_policy.json"
REFERENCE_CATALOG_FILE = "autotask_notification_reference.json"
MAX_REFERENCE_BYTES = 8 * 1024 * 1024



class NotificationCatalogError(ValueError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise NotificationCatalogError(message)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CatalogDelta:
    added: tuple[int, ...]
    changed: tuple[int, ...]
    removed: tuple[int, ...]
    unchanged: tuple[int, ...]


def _validated_snapshot(snapshot: Mapping[str, Any], expected_categories: Sequence[str]) -> dict[int, dict[str, Any]]:
    _require(isinstance(snapshot, Mapping) and snapshot.get("schemaVersion") == "1.0", "unsupported snapshot")
    categories = set(expected_categories)
    _require(bool(categories) and all(isinstance(x, str) and x for x in categories), "expected source categories required")
    try:
        date.fromisoformat(snapshot["captureDate"])
        summary = snapshot["summary"]
        raw = snapshot["templates"]
        source_categories = summary["categories"]
    except (KeyError, TypeError, ValueError) as exc:
        raise NotificationCatalogError("missing snapshot identity or coverage") from exc
    _require(isinstance(raw, list) and bool(raw) and isinstance(source_categories, Mapping), "complete inventory required")
    _require(set(source_categories) == categories, "incomplete category coverage")
    _require(summary.get("unresolvedRecordReads") == 0, "unresolved record reads")
    records: dict[int, dict[str, Any]] = {}
    rows: dict[str, set[int]] = {g: set() for g in categories}
    for entry in raw:
        _require(isinstance(entry, dict), "bad template record")
        key = entry.get("id")
        group = entry.get("group")
        meta = entry.get("metadata")
        _require(type(key) is int and key > 0 and key not in records, "duplicate or invalid template ID")
        _require(group in categories and isinstance(meta, dict), "invalid category or metadata")
        _require(type(meta.get("active")) is bool, "invalid active status")
        _require(all(isinstance(meta.get(k), str) and meta[k].strip() for k in ("name", "updated")), "missing name or modification timestamp")
        _require(isinstance(entry.get("subject"), str) and bool(entry["subject"].strip()), "missing subject")
        _require(isinstance(meta.get("rules"), str) and meta["rules"].isdigit(), "invalid workflow association count")
        events = entry.get("associatedEventCandidates")
        _require(isinstance(events, list) and all(isinstance(e, str) and e.strip() for e in events), "invalid event metadata")
        status = entry.get("bodyStatus")
        _require(status in {"html_extracted", "masked_plain_text", "html_unavailable"}, "unknown body status")
        if status == "html_extracted":
            _require(isinstance(entry.get("html"), str) and bool(entry["html"].strip()), "missing HTML body")
        else:
            _require(entry.get("html") is None, "unexpected HTML for unavailable body")
        occurrences = entry.get("sourceOccurrences")
        _require(isinstance(occurrences, list) and bool(occurrences), "missing source occurrence")
        for occurrence in occurrences:
            _require(isinstance(occurrence, dict) and occurrence.get("group") == group, "ambiguous source entity category")
            index = occurrence.get("sourceRowIndex")
            _require(type(index) is int and index >= 0 and index not in rows[group], "duplicate or invalid source row")
            rows[group].add(index)
        # Source content is data only. Never accept imported dispatch or approval claims.
        record = copy.deepcopy(entry)
        record["dispatchVerified"] = False
        records[key] = record
    _require(summary.get("uniqueTemplateIds") == len(records), "unique ID count mismatch")
    _require(summary.get("listedOccurrences") == sum(map(len, rows.values())), "listed row count mismatch")
    for group, indices in rows.items():
        count = source_categories[group].get("listedOccurrences")
        _require(type(count) is int and count >= 0 and indices == set(range(count)), "incomplete category rows")
    return records


def _record_digest(record: Mapping[str, Any]) -> str:
    # Ordinal row positions are not semantic changes; source group and metadata are.
    material = {k: v for k, v in record.items() if k not in {"sourceOccurrences", "dispatchVerified"}}
    material["sourceOccurrenceMetadata"] = sorted(
        {_canonical({"group": x["group"], "metadata": x["metadata"], "checkedControls": x.get("checkedControls", [])}) for x in record["sourceOccurrences"]}
    )
    return _digest(material)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _read_json_bytes(path: Path, *, limit: int) -> tuple[dict[str, Any], bytes]:
    try:
        _require(path.is_file() and not path.is_symlink(), "invalid reference configuration file")
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        _require(len(raw) <= limit, "reference configuration exceeds size limit")
        payload = json.loads(raw, object_pairs_hook=_unique_object)
    except (OSError, ValueError, UnicodeError) as exc:
        raise NotificationCatalogError("reference configuration could not be read") from exc
    _require(isinstance(payload, dict), "configuration root must be an object")
    return payload, raw


class AutotaskNotificationCatalog:
    """Validated in-memory view of a JSON snapshot; no persistence side effects."""

    def __init__(self):
        self._records: dict[int, dict[str, Any]] = {}
        self._capture_date: str | None = None
        self.snapshot_sha256: str | None = None

    def import_snapshot(self, snapshot: Mapping[str, Any], *, expected_categories: Sequence[str]) -> CatalogDelta:
        records = _validated_snapshot(snapshot, expected_categories)
        capture_date = snapshot["captureDate"]
        _require(self._capture_date is None or capture_date >= self._capture_date, "older snapshot rejected")
        old = self._records
        added = sorted(records.keys() - old.keys())
        removed = sorted(old.keys() - records.keys())
        changed = []
        unchanged = []
        for key in sorted(records.keys() & old.keys()):
            (unchanged if _record_digest(records[key]) == _record_digest(old[key]) else changed).append(key)
        # Atomic replacement after complete validation; missing IDs have no
        # candidate visibility. The original reviewed JSON remains the archive.
        self._records = records
        self._capture_date = capture_date
        self.snapshot_sha256 = None
        return CatalogDelta(tuple(added), tuple(changed), tuple(removed), tuple(unchanged))

    @property
    def record_count(self) -> int:
        return len(self._records)

    def reload_config(self, policy_path: Path) -> CatalogDelta:
        """Load a reviewed existing communications config/digest pair, fail closed.

        The policy path must be injected by trusted runtime composition, never
        supplied by a caller's query. Disabled, missing, malformed or changed
        bytes reject; there is no database or provider side effect. Each caller
        must discard a previous view on a failed reload and must not send.
        """
        try:
            policy_path = Path(policy_path)
            policy, _ = _read_json_bytes(policy_path, limit=65536)
            _require(type(policy.get("version")) is int and policy.get("version") == 1 and policy.get("enabled") is True, "reference catalog disabled or unsupported")
            _require(policy.get("catalog_filename") == REFERENCE_CATALOG_FILE, "unexpected reference catalog filename")
            expected = policy.get("snapshot_sha256")
            _require(isinstance(expected, str) and re.fullmatch(r"[a-f0-9]{64}", expected) is not None, "exact snapshot digest required")
            categories = policy.get("expected_categories")
            _require(isinstance(categories, list) and all(isinstance(g, str) for g in categories) and len(set(categories)) == len(categories), "expected categories required")
            snapshot, raw = _read_json_bytes(policy_path.parent / REFERENCE_CATALOG_FILE, limit=MAX_REFERENCE_BYTES)
            _require(hashlib.sha256(raw).hexdigest() == expected, "snapshot digest mismatch")
            delta = self.import_snapshot(snapshot, expected_categories=categories)
            self.snapshot_sha256 = expected
            return delta
        except (NotificationCatalogError, TypeError, KeyError, AttributeError):
            self._records = {}
            self.snapshot_sha256 = None
            raise NotificationCatalogError("reference catalog unavailable or untrusted")

    def candidates(self, *, entity_group: str, event: str | None, query: str = "") -> tuple[dict[str, Any], ...]:
        _require(isinstance(entity_group, str) and bool(entity_group.strip()), "exact entity group required")
        _require(event is None or isinstance(event, str) and bool(event.strip()), "event must be explicit or unassociated")
        _require(isinstance(query, str), "invalid query")
        matches = []
        for _, r in sorted(self._records.items()):
            if r["group"] != entity_group or r["metadata"]["active"] is not True:
                continue
            if r["bodyStatus"] != "html_extracted":
                continue
            events = r["associatedEventCandidates"]
            if (event is None and events) or (event is not None and event not in events):
                continue
            m = r["metadata"]
            if query.casefold() not in (m["name"] + " " + str(m.get("description", ""))).casefold():
                continue
            matches.append({"template_id": r["id"], "entity_group": r["group"], "name": m["name"],
                            "description": m.get("description", ""), "events": list(events),
                            "workflow_rule_count": int(m["rules"]), "updated": m["updated"],
                            "reference_only": True, "send_authorized": False})
        return tuple(matches)

    def plan_listing_refresh(self, listings: Mapping[str, Sequence[Mapping[str, Any]]], *, expected_categories: Sequence[str]) -> dict[str, Any]:
        """Compare visible listing metadata before reading any individual bodies.

        Autotask listing rows may omit stable IDs. Match group/name only when
        unique and exact listing metadata agrees; otherwise require detail reads.
        Missing entries are review candidates, never automatically retired here.
        """
        _require(isinstance(listings, Mapping) and set(listings) == set(expected_categories) and bool(listings), "incomplete listing categories")
        known: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in self._records.values():
            known.setdefault((r["group"], r["metadata"]["name"]), []).append(r)
        incoming: dict[tuple[str, str], list[tuple[int, Mapping[str, Any]]]] = {}
        for group, rows in listings.items():
            _require(isinstance(rows, (list, tuple)), "invalid listing rows")
            for i, row in enumerate(rows):
                _require(isinstance(row, Mapping) and isinstance(row.get("name"), str) and bool(row["name"].strip()), "invalid listing identity")
                incoming.setdefault((group, row["name"]), []).append((i, row))
        detail_reads, unchanged = [], []
        for key, entries in sorted(incoming.items()):
            existing = known.get(key, [])
            # Repeated same-name rows can represent different IDs. Only skip if
            # a unique old ID has the same complete multiset of listing metadata.
            same = False
            if len(existing) == 1:
                before = [_canonical(s["metadata"]) for s in existing[0]["sourceOccurrences"]]
                after = [_canonical(dict(r)) for _, r in entries]
                same = sorted(before) == sorted(after)
            if same:
                unchanged.append(existing[0]["id"])
            else:
                detail_reads.extend({"group": key[0], "row_index": i, "name": key[1]} for i, _ in entries)
        return {"detail_reads": tuple(detail_reads), "unchanged_template_ids": tuple(sorted(unchanged)),
                "missing_candidate_ids": tuple(sorted(r["id"] for k, values in known.items() if k not in incoming for r in values)),
                "retire_authorized": False}
