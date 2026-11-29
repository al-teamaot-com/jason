"""Trusted append-only internal-note projections for registered augmentations.

Historical notes sharing a canonical title remain separate records. The exact
bounded baseline prevents an uncertain create from being confused with a prior
identical body or a concurrent insertion. This module grants no authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any, Mapping, Sequence

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError

MAX_BASELINE_NOTES = 500
_NOTE_FIELDS = frozenset({
    "id", "ticketID", "creatorResourceID", "title", "description", "noteType", "publish",
})


def _need(condition, reason):
    if not condition:
        raise JsonShadowBoundaryError("APPEND_NOTE_" + reason)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def validate_append_state(value):
    _need(isinstance(value, Mapping) and set(value) == {
        "classification", "material_fingerprint", "source_version"}, "STATE_INVALID")
    _need(isinstance(value["classification"], str) and
          0 < len(value["classification"]) <= 128, "CLASSIFICATION_INVALID")
    _need(isinstance(value["material_fingerprint"], str) and
          re.fullmatch(r"[0-9a-f]{64}", value["material_fingerprint"]), "MATERIAL_HASH_INVALID")
    _need(value["source_version"] is None or (
        isinstance(value["source_version"], str) and
        0 < len(value["source_version"]) <= 256), "SOURCE_VERSION_INVALID")
    return dict(value)


def validate_append_baseline(value):
    _need(isinstance(value, (list, tuple)) and len(value) <= MAX_BASELINE_NOTES,
          "BASELINE_UNBOUNDED")
    ids = []
    for row in value:
        _need(isinstance(row, Mapping) and set(row) == {"note_id", "record_sha256"}
              and type(row["note_id"]) is int and 0 < row["note_id"] <= 2**63-1
              and isinstance(row["record_sha256"], str)
              and re.fullmatch(r"[0-9a-f]{64}", row["record_sha256"]), "BASELINE_INVALID")
        ids.append(row["note_id"])
    _need(ids == sorted(set(ids)), "BASELINE_IDS_INVALID")
    return tuple(dict(row) for row in value)


def append_note_baseline(notes: Sequence[Mapping[str, Any]], *, ticket_id: int, title: str):
    """Hash the exact same-title records from a separately proven complete read."""
    _need(isinstance(notes, (list, tuple)) and len(notes) <= MAX_BASELINE_NOTES,
          "NOTE_COLLECTION_UNBOUNDED")
    seen, baseline = set(), []
    for note in notes:
        _need(isinstance(note, Mapping), "NOTE_RECORD_INVALID")
        ident = note.get("id")
        _need(type(ident) in {int, str} and re.fullmatch(r"[1-9][0-9]{0,18}", str(ident))
              and int(ident) <= 2**63-1 and int(ident) not in seen,
              "NOTE_ID_INVALID")
        seen.add(int(ident))
        _need(str(note.get("ticketID")) == str(ticket_id), "NOTE_TICKET_CHANGED")
        if note.get("title") != title:
            continue
        _need(_NOTE_FIELDS <= set(note) and isinstance(note["description"], str),
              "BASELINE_RECORD_INCOMPLETE")
        baseline.append({"note_id":int(ident),
                         "record_sha256":_digest({key:note[key] for key in _NOTE_FIELDS})})
    baseline.sort(key=lambda item:item["note_id"])
    return validate_append_baseline(baseline)


@dataclass(frozen=True)
class AppendInternalNoteProjection:
    disposition: str
    capability: str
    arguments: Mapping[str, Any]
    prior_sha256: None
    revised_sha256: str
    baseline: tuple[Mapping[str, Any], ...]
    state_binding: Mapping[str, Any]


def plan_append_internal_note(
    *, ticket_id: int, title: str, body: str, notes_response: Mapping[str, Any],
    classification: str, material_fingerprint: str, source_version: str | None,
):
    from .json_governed_mutation_bridge import _note_records

    _need(type(ticket_id) is int and 0 < ticket_id <= 2**63-1, "TICKET_ID_INVALID")
    _need(isinstance(title, str) and 0 < len(title.strip()) <= 200, "TITLE_INVALID")
    _need(isinstance(body, str) and 0 < len(body.strip()) <= 16000, "BODY_UNBOUNDED")
    baseline = append_note_baseline(_note_records(notes_response), ticket_id=ticket_id, title=title)
    state = validate_append_state({"classification":classification,
        "material_fingerprint":material_fingerprint, "source_version":source_version})
    payload = {"ticketID":ticket_id, "title":title, "description":body, "noteType":3, "publish":2}
    return AppendInternalNoteProjection(disposition="create",
        capability="service.ticket.note.create", arguments={"payload":payload},
        prior_sha256=None, revised_sha256=sha256(body.encode()).hexdigest(),
        baseline=baseline, state_binding=state)
