"""Durable trusted state for Jason-owned Autotask ticket work.

The store captures the pre-claim queue/status before Jason moves a ticket into its
working queue. A later handoff can therefore restore only provider state that
Jason itself previously recorded from an authoritative ticket read.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
import os
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


@dataclass(frozen=True, slots=True)
class TicketWorkClaim:
    ticket_id: int
    original_queue_id: int
    original_status_id: int
    state: str
    captured_at: str
    claimed_at: str = ""
    returned_at: str = ""
    completed_at: str = ""
    resolution_case_id: str = ""
    handoff_reason_class: str = ""
    blocker_fingerprint: str = ""
    completion_intent_sha256: str = ""
    transition_intent_sha256: str = ""
    transition_approval_id: str = ""

    @property
    def fingerprint(self) -> str:
        """Stable work epoch, without a caller credential or mutable closeout state."""
        material = {name: getattr(self, name) for name in (
            "ticket_id", "original_queue_id", "original_status_id", "captured_at", "claimed_at")}
        return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def from_ticket(cls, ticket: Mapping[str, Any]) -> "TicketWorkClaim":
        ticket_id = _positive_int(ticket.get("id"))
        queue_id = _positive_int(ticket.get("queueID"))
        status_id = _positive_int(ticket.get("status"))
        if ticket_id is None or queue_id is None or status_id is None:
            raise ValueError("AUTOTASK_TICKET_WORK_ORIGINAL_STATE_INCOMPLETE")
        return cls(
            ticket_id=ticket_id,
            original_queue_id=queue_id,
            original_status_id=status_id,
            state="pending",
            captured_at=_now(),
        )


def _locked(method):
    @wraps(method)
    def mutate(self, *args, **kwargs):
        with self._lock():
            return method(self, *args, **kwargs)
    return mutate


class TicketWorkClaimStore:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(
            path
            or os.environ.get(
                "JASON_TICKET_WORK_CLAIMS_PATH",
                "/var/lib/jason/openclaw/ticket-work-claims.json",
            )
        )

    @contextmanager
    def _lock(self):
        # Every writer uses the same lock; atomic replace alone loses concurrent
        # updates to different tickets. Never hold it across provider calls.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @contextmanager
    def operation_lock(self, ticket_id):
        """Serialize this ticket's provider edge without locking other tickets."""
        ticket_id = _positive_int(ticket_id)
        if ticket_id is None:
            raise ValueError("AUTOTASK_TICKET_WORK_TICKET_ID_INVALID")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path) + ".ticket-" + str(ticket_id) + ".lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _load_all(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STORE_INVALID")
        return {
            str(key): dict(value)
            for key, value in payload.items()
            if isinstance(value, Mapping)
        }

    def _write_all(self, payload: Mapping[str, Mapping[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=".ticket-work-claims.",
            suffix=".tmp",
            dir=self.path.parent,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_name, 0o600)
            os.replace(temp_name, self.path)
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def get(self, ticket_id: int) -> TicketWorkClaim | None:
        raw = self._load_all().get(str(int(ticket_id)))
        if raw is None:
            return None
        return TicketWorkClaim(**raw)

    @_locked
    def stage(self, ticket: Mapping[str, Any], *, blocker_fingerprint: str = "") -> TicketWorkClaim:
        candidate = TicketWorkClaim.from_ticket(ticket)
        payload = self._load_all()
        existing_raw = payload.get(str(candidate.ticket_id))
        if isinstance(existing_raw, Mapping):
            existing = TicketWorkClaim(**dict(existing_raw))
            if existing.state == "claimed" or (existing.state == "pending" and existing.transition_intent_sha256):
                return existing
            if existing.state == "returned":
                supplied = blocker_fingerprint.strip()
                if not supplied or supplied == existing.blocker_fingerprint:
                    raise ValueError("AUTOTASK_TICKET_WORK_BLOCKER_UNCHANGED")
        payload[str(candidate.ticket_id)] = asdict(candidate)
        self._write_all(payload)
        return candidate

    @_locked
    def mark_claimed(self, ticket_id: int, *, transition_intent_sha256: str = "") -> TicketWorkClaim:
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if not isinstance(raw, Mapping):
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**dict(raw))
        self._require_transition(claim, transition_intent_sha256)
        if claim.state == "claimed":
            if not claim.transition_intent_sha256:
                return claim
            updated = replace(claim, transition_intent_sha256="", transition_approval_id="")
            payload[str(updated.ticket_id)] = asdict(updated)
            self._write_all(payload)
            return updated
        if claim.state != "pending" or claim.completion_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_NOT_PENDING")
        updated = TicketWorkClaim(
            **{
                **asdict(claim),
                "state": "claimed",
                "transition_intent_sha256": "",
                "transition_approval_id": "",
                "claimed_at": _now(),
                "returned_at": "",
                "handoff_reason_class": "",
                "blocker_fingerprint": "",
            }
        )
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated

    @_locked
    def discard_pending(self, ticket_id: int) -> None:
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if not isinstance(raw, Mapping):
            return
        claim = TicketWorkClaim(**dict(raw))
        if claim.state != "pending":
            return
        payload.pop(str(claim.ticket_id), None)
        self._write_all(payload)

    @_locked
    def mark_completed(
        self,
        ticket_id: int,
        *,
        resolution_case_id: str,
        claim_sha256: str = "",
        completion_intent_sha256: str = "",
        transition_intent_sha256: str = "",
    ) -> TicketWorkClaim:
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if not isinstance(raw, Mapping):
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**dict(raw))
        self._require_transition(claim, transition_intent_sha256)
        if claim_sha256 or completion_intent_sha256 or claim.completion_intent_sha256:
            self._require_completion(claim, claim_sha256, completion_intent_sha256, reserved=True)
        if not resolution_case_id.strip():
            raise ValueError("AUTOTASK_TICKET_WORK_RESOLUTION_REQUIRED")
        if claim.state == "completed":
            if claim.resolution_case_id != resolution_case_id:
                raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_CONFLICT")
            if not claim.transition_intent_sha256:
                return claim
            updated = replace(claim, transition_intent_sha256="", transition_approval_id="")
            payload[str(updated.ticket_id)] = asdict(updated)
            self._write_all(payload)
            return updated
        if claim.state != "claimed":
            raise ValueError("AUTOTASK_TICKET_WORK_NOT_CLAIMED")
        updated = TicketWorkClaim(
            **{
                **asdict(claim),
                "state": "completed",
                "transition_intent_sha256": "",
                "transition_approval_id": "",
                "completed_at": _now(),
                "resolution_case_id": resolution_case_id.strip(),
                "returned_at": "",
                "handoff_reason_class": "",
                "blocker_fingerprint": "",
            }
        )
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated

    @_locked
    def mark_returned(
        self,
        ticket_id: int,
        *,
        reason_class: str,
        blocker_fingerprint: str,
        transition_intent_sha256: str = "",
    ) -> TicketWorkClaim:
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if not isinstance(raw, Mapping):
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**dict(raw))
        if claim.completion_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_RESERVED")
        self._require_transition(claim, transition_intent_sha256)
        if claim.state != "claimed":
            raise ValueError("AUTOTASK_TICKET_WORK_NOT_CLAIMED")
        updated = TicketWorkClaim(
            **{
                **asdict(claim),
                "state": "returned",
                "transition_intent_sha256": "",
                "transition_approval_id": "",
                "returned_at": _now(),
                "handoff_reason_class": reason_class.strip(),
                "blocker_fingerprint": blocker_fingerprint.strip(),
            }
        )
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated


    @staticmethod
    def _require_completion(claim, claim_sha256, completion_intent_sha256, *, reserved=False):
        if claim.transition_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_TRANSITION_RESERVED")
        if (not re.fullmatch(r"[0-9a-f]{64}", claim_sha256 or "")
                or not re.fullmatch(r"[0-9a-f]{64}", completion_intent_sha256 or "")
                or claim.fingerprint != claim_sha256):
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_CHANGED")
        if claim.state not in ("claimed", "completed"):
            raise ValueError("AUTOTASK_TICKET_WORK_NOT_CLAIMED")
        if ((claim.completion_intent_sha256 and claim.completion_intent_sha256 != completion_intent_sha256)
                or (reserved and claim.completion_intent_sha256 != completion_intent_sha256)
                or (claim.state == "completed" and not claim.completion_intent_sha256)):
            raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_CONFLICT")

    def require_completion(self, ticket_id, *, claim_sha256, completion_intent_sha256):
        claim = self.get(ticket_id)
        if claim is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        self._require_completion(claim, claim_sha256, completion_intent_sha256, reserved=True)
        return claim

    @_locked
    def reserve_completion(self, ticket_id, *, claim_sha256, completion_intent_sha256):
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if raw is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**raw)
        self._require_completion(claim, claim_sha256, completion_intent_sha256)
        if claim.completion_intent_sha256:
            return claim
        updated = replace(claim, completion_intent_sha256=completion_intent_sha256)
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated

    @_locked
    def release_unstarted_completion(self, ticket_id, *, claim_sha256, completion_intent_sha256):
        """Caller must first atomically cancel the exact unconsumed ledger child."""
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if raw is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**raw)
        self._require_completion(claim, claim_sha256, completion_intent_sha256, reserved=True)
        if claim.state != "claimed":
            raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_CONFLICT")
        updated = replace(claim, completion_intent_sha256="")
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated


    @staticmethod
    def _require_transition(claim, transition_intent_sha256):
        if claim.transition_intent_sha256 != transition_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_TRANSITION_RESERVED")

    @_locked
    def reserve_transition(self, ticket_id, *, intent_sha256, approval_id=""):
        if not re.fullmatch(r"[0-9a-f]{64}", intent_sha256 or ""):
            raise ValueError("AUTOTASK_TICKET_WORK_TRANSITION_INVALID")
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if raw is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**raw)
        if claim.completion_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_RESERVED")
        if claim.transition_intent_sha256:
            if claim.transition_intent_sha256 != intent_sha256 or claim.transition_approval_id != approval_id:
                raise ValueError("AUTOTASK_TICKET_WORK_TRANSITION_RESERVED")
            return claim
        updated = replace(claim, transition_intent_sha256=intent_sha256, transition_approval_id=approval_id)
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated

    @_locked
    def release_unstarted_transition(self, ticket_id, *, intent_sha256):
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if raw is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**raw)
        self._require_transition(claim, intent_sha256)
        updated = replace(claim, transition_intent_sha256="", transition_approval_id="")
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated


    @_locked
    def release_completed_completion(self, ticket_id, *, claim_sha256, completion_intent_sha256):
        """Called only after the immutable completed closeout receipt is durable."""
        payload = self._load_all()
        raw = payload.get(str(int(ticket_id)))
        if raw is None:
            raise ValueError("AUTOTASK_TICKET_WORK_CLAIM_STATE_MISSING")
        claim = TicketWorkClaim(**raw)
        if claim.state != "completed" or claim.fingerprint != claim_sha256 or claim.transition_intent_sha256:
            raise ValueError("AUTOTASK_TICKET_WORK_COMPLETION_CONFLICT")
        if not claim.completion_intent_sha256:
            return claim
        self._require_completion(claim, claim_sha256, completion_intent_sha256, reserved=True)
        updated = replace(claim, completion_intent_sha256="")
        payload[str(updated.ticket_id)] = asdict(updated)
        self._write_all(payload)
        return updated
