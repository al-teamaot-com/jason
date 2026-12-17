"""Read-only reference catalog for owner-authorized Autotask template snapshots.

No browser access, provider dispatch, approval, or production DB selection occurs
here. The caller supplies an existing, authorized SQLite connection. Catalog
presence/active status is never message or recipient authorization.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence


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
        record = dict(entry)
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


class AutotaskNotificationCatalog:
    """Transactional import and candidate lookup, not a sending interface."""

    def __init__(self, connection: sqlite3.Connection):
        self._db = connection
        # Caller must explicitly supply the existing authorized store. No path,
        # connection factory, scheduler, env, production startup, or live writer.
        self._db.execute("""CREATE TABLE IF NOT EXISTS autotask_notification_catalog (
            template_id INTEGER PRIMARY KEY, entity_group TEXT NOT NULL,
            active INTEGER NOT NULL CHECK(active IN (0,1)), present INTEGER NOT NULL CHECK(present IN (0,1)),
            record_digest TEXT NOT NULL, record_json TEXT NOT NULL, capture_date TEXT NOT NULL)""")

    def import_snapshot(self, snapshot: Mapping[str, Any], *, expected_categories: Sequence[str]) -> CatalogDelta:
        records = _validated_snapshot(snapshot, expected_categories)
        capture_date = snapshot["captureDate"]
        self._db.execute("SAVEPOINT autotask_catalog_import")
        try:
            old = {r[0]: (r[1], r[2], r[3]) for r in self._db.execute("SELECT template_id, present, record_digest, capture_date FROM autotask_notification_catalog")}
            _require(not old or capture_date >= max(v[2] for v in old.values()), "older snapshot rejected")
            added, changed, removed, unchanged = [], [], [], []
            for key, record in sorted(records.items()):
                fingerprint = _record_digest(record)
                prior = old.get(key)
                if prior is None or prior[0] == 0:
                    added.append(key)
                elif prior[1] == fingerprint:
                    unchanged.append(key)
                    continue
                else:
                    changed.append(key)
                self._db.execute("""INSERT INTO autotask_notification_catalog VALUES (?, ?, ?, 1, ?, ?, ?)
                    ON CONFLICT(template_id) DO UPDATE SET entity_group=excluded.entity_group, active=excluded.active,
                    present=1, record_digest=excluded.record_digest, record_json=excluded.record_json,
                    capture_date=excluded.capture_date""", (key, record["group"], int(record["metadata"]["active"]), fingerprint, _canonical(record), capture_date))
            for key, prior in sorted(old.items()):
                if prior[0] and key not in records:
                    removed.append(key)
                    self._db.execute("UPDATE autotask_notification_catalog SET present=0, capture_date=? WHERE template_id=?", (capture_date, key))
            # Monotonic capture date also advances unchanged historical rows.
            self._db.execute("UPDATE autotask_notification_catalog SET capture_date=? WHERE capture_date<?", (capture_date, capture_date))
            self._db.execute("RELEASE autotask_catalog_import")
        except BaseException:
            self._db.execute("ROLLBACK TO autotask_catalog_import")
            self._db.execute("RELEASE autotask_catalog_import")
            raise
        return CatalogDelta(tuple(added), tuple(changed), tuple(removed), tuple(unchanged))

    def candidates(self, *, entity_group: str, event: str | None, query: str = "") -> tuple[dict[str, Any], ...]:
        _require(isinstance(entity_group, str) and bool(entity_group.strip()), "exact entity group required")
        _require(event is None or isinstance(event, str) and bool(event.strip()), "event must be explicit or unassociated")
        _require(isinstance(query, str), "invalid query")
        matches = []
        for (raw,) in self._db.execute("SELECT record_json FROM autotask_notification_catalog WHERE entity_group=? AND present=1 AND active=1 ORDER BY template_id", (entity_group,)):
            r = json.loads(raw)
            if r["bodyStatus"] != "html_extracted":
                continue
            events = r["associatedEventCandidates"]
            if (event is None and events) or (event is not None and event not in events):
                continue
            m = r["metadata"]
            if query.casefold() not in (m["name"] + " " + str(m.get("description", ""))).casefold():
                continue
            matches.append({"template_id": r["id"], "entity_group": r["group"], "name": m["name"],
                            "description": m.get("description", ""), "events": events,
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
        for (raw,) in self._db.execute("SELECT record_json FROM autotask_notification_catalog WHERE present=1"):
            r = json.loads(raw)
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
