"""Autotask queue discovery adapter for the autonomous work scheduler.

The adapter performs governed reads only. Queue/status/priority IDs are resolved
from live Autotask field metadata so ticket selection does not depend on stale
numeric constants.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

from .autonomous_queue_worker import QueueCandidate


SERVICE_ENTITY_FIELDS_DESCRIBE = "service.entity.fields.describe"
SERVICE_TICKET_SEARCH = "service.ticket.search"


class GovernedReadPort(Protocol):
    def execute(self, capability: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class TicketDiscoveryTrace:
    pages_traversed: int = 0
    provider_items: int = 0
    unique_candidates: int = 0
    duplicate_items: int = 0
    assigned_elsewhere: int = 0
    excluded_ticket_source: int = 0
    queue_pages: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class AutotaskQueueDiscoveryConfig:
    owned_queue_labels: tuple[str, ...] = ("Jason",)
    discovery_queue_labels: tuple[str, ...] = (
        "Help Desk I",
        "Help Desk II",
        "Monitoring Alert",
        "Client Portal",
    )
    owned_status_labels: tuple[str, ...] = (
        "New",
        "In Progress",
        "Updated by Email",
        "Updated by Email - Client",
        "Updated by AOT",
        "Emergency",
        "Waiting Device Access",
    )
    discovery_status_labels: tuple[str, ...] = ("New", "Emergency")
    page_size: int = 100
    allow_assigned_discovery: bool = False
    assessment_include_assigned: bool = False
    use_open_status_search: bool = False
    owned_resource_ids: tuple[int, ...] = ()
    excluded_ticket_source_labels: tuple[str, ...] = ("Recurring",)

    def __post_init__(self) -> None:
        if not 1 <= self.page_size <= 500:
            raise ValueError("page_size must be between 1 and 500")


class AutotaskQueueSource:
    def __init__(
        self,
        *,
        reads: GovernedReadPort,
        config: AutotaskQueueDiscoveryConfig | None = None,
    ) -> None:
        self.reads = reads
        self.config = config or AutotaskQueueDiscoveryConfig()
        self._queue_ids: dict[str, int] | None = None
        self._priority_scores: dict[int, int] | None = None
        self._critical_priority_ids: set[int] | None = None
        self._status_labels_by_id: dict[int, str] | None = None
        self._ticket_source_ids: set[int] | None = None
        self._ticket_source_labels_by_id: dict[int, str] | None = None
        self.last_trace = TicketDiscoveryTrace()

    def reconcile_candidates(self) -> Sequence[QueueCandidate]:
        self._ensure_metadata()
        assert self._queue_ids is not None
        assert self._priority_scores is not None
        assert self._critical_priority_ids is not None

        candidates: dict[str, QueueCandidate] = {}
        trace: dict[str, Any] = {
            "pages_traversed": 0,
            "provider_items": 0,
            "duplicate_items": 0,
            "assigned_elsewhere": 0,
            "excluded_ticket_source": 0,
            "queue_pages": {},
        }
        for queue_label in self.config.owned_queue_labels:
            queue_id = self._required_queue_id(queue_label)
            self._collect(
                candidates,
                queue_label=queue_label,
                queue_id=queue_id,
                status_labels=(
                    ("open",)
                    if self.config.use_open_status_search
                    else self.config.owned_status_labels
                ),
                owned=True,
                trace=trace,
            )

        for queue_label in self.config.discovery_queue_labels:
            queue_id = self._required_queue_id(queue_label)
            self._collect(
                candidates,
                queue_label=queue_label,
                queue_id=queue_id,
                status_labels=(
                    ("open",)
                    if self.config.use_open_status_search
                    else self.config.discovery_status_labels
                ),
                owned=False,
                trace=trace,
            )

        self.last_trace = TicketDiscoveryTrace(
            pages_traversed=int(trace["pages_traversed"]),
            provider_items=int(trace["provider_items"]),
            unique_candidates=len(candidates),
            duplicate_items=int(trace["duplicate_items"]),
            assigned_elsewhere=int(trace["assigned_elsewhere"]),
            excluded_ticket_source=int(trace["excluded_ticket_source"]),
            queue_pages=dict(trace["queue_pages"]),
        )
        return tuple(candidates[key] for key in sorted(candidates, key=lambda value: int(value)))

    def _collect(
        self,
        candidates: dict[str, QueueCandidate],
        *,
        queue_label: str,
        queue_id: int,
        status_labels: tuple[str, ...],
        owned: bool,
        trace: dict[str, Any],
    ) -> None:
        for status_label in status_labels:
            after_resource_id: int | None = None
            while True:
                arguments: dict[str, Any] = {
                    "status": status_label,
                    "filters": {"queueID": queue_id},
                    "page_size": self.config.page_size,
                }
                if after_resource_id is not None:
                    arguments["after_resource_id"] = after_resource_id
                result = self._ticket_search_with_retry(arguments)
                items = self._items(result)
                trace["pages_traversed"] += 1
                trace["provider_items"] += len(items)
                trace["queue_pages"][queue_label] = int(
                    trace["queue_pages"].get(queue_label, 0)
                ) + 1
                if not items:
                    break
                for ticket in items:
                    if self._is_excluded_ticket_source(ticket.get("source")):
                        trace["excluded_ticket_source"] += 1
                        continue
                    ticket_id = self._positive_int(ticket.get("id"), "ticket id")
                    assigned = self._assigned_resource_id(ticket.get("assignedResourceID"))
                    assigned_elsewhere = (
                        not owned
                        and assigned is not None
                        and assigned not in self.config.owned_resource_ids
                    )
                    if assigned_elsewhere:
                        trace["assigned_elsewhere"] += 1
                        if not (
                            self.config.allow_assigned_discovery
                            or self.config.assessment_include_assigned
                        ):
                            continue
                    priority_id = self._positive_int(ticket.get("priority"), "priority id")
                    priority_score = self._priority_scores.get(priority_id, 0)
                    source_version = str(
                        ticket.get("lastTrackedModificationDateTime")
                        or ticket.get("lastActivityDate")
                        or ""
                    ).strip() or None
                    source_status_label = status_label
                    if status_label.strip().casefold() in {"open", "unresolved"}:
                        raw_status = self._positive_int(ticket.get("status"), "status id")
                        source_status_label = (self._status_labels_by_id or {}).get(
                            raw_status, str(raw_status)
                        )
                    urgent = (
                        priority_id in self._critical_priority_ids
                        or source_status_label.strip().casefold() == "emergency"
                    )
                    context = dict(ticket)
                    context["_jason_source_status_label"] = source_status_label
                    context["_jason_source_label"] = self._ticket_source_label(ticket.get("source"))
                    context["_jason_assigned_elsewhere"] = assigned_elsewhere
                    candidate = QueueCandidate(
                        resource_id=str(ticket_id),
                        priority=priority_score,
                        source_queue=queue_label,
                        owned_by_jason=(owned or self._assigned_resource_id(ticket.get("assignedResourceID")) in self.config.owned_resource_ids),
                        urgent=urgent,
                        source_version=source_version,
                        context=context,
                    )
                    prior = candidates.get(candidate.resource_id)
                    if prior is not None:
                        trace["duplicate_items"] += 1
                    if prior is None or candidate.priority > prior.priority:
                        candidates[candidate.resource_id] = candidate
                if len(items) < self.config.page_size:
                    break
                next_after = max(
                    self._positive_int(ticket.get("id"), "ticket id") for ticket in items
                )
                if after_resource_id is not None and next_after <= after_resource_id:
                    raise RuntimeError("Autotask ticket search pagination did not advance")
                after_resource_id = next_after

    def _ticket_search_with_retry(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        last_error: Exception | None = None
        for _ in range(2):
            try:
                return self.reads.execute(SERVICE_TICKET_SEARCH, arguments)
            except Exception as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    def _ensure_metadata(self) -> None:
        if self._queue_ids is not None and self._priority_scores is not None:
            return
        result = self.reads.execute(
            SERVICE_ENTITY_FIELDS_DESCRIBE,
            {"entity": "Tickets"},
        )
        fields = self._fields(result)
        by_name = {
            str(item.get("name") or "").strip(): item
            for item in fields
            if isinstance(item, Mapping)
        }
        queue_field = by_name.get("queueID")
        priority_field = by_name.get("priority")
        status_field = by_name.get("status")
        source_field = by_name.get("source")
        if (
            not isinstance(queue_field, Mapping)
            or not isinstance(priority_field, Mapping)
            or not isinstance(status_field, Mapping)
            or not isinstance(source_field, Mapping)
        ):
            raise ValueError("Autotask ticket queue/priority/status/source metadata is incomplete")

        # Validate all live metadata before publishing any cached state.  Autotask
        # Ticket Source picklist IDs are provider-native signed integers (for
        # example, Insourced=-2), unlike queue/status/priority identifiers which
        # are positive IDs.  A failed source parse must not leave a partially
        # initialized cache that later skips metadata validation.
        queue_ids = self._active_picklist_map(queue_field)
        priority_scores = self._priority_score_map(priority_field)
        critical_priority_ids = self._priority_ids_for_label(priority_field, "Critical")
        status_labels_by_id = {
            value: label for label, value in self._active_picklist_map(status_field).items()
        }
        source_map = self._active_picklist_map(source_field, allow_signed_values=True)
        missing = [label for label in self.config.excluded_ticket_source_labels if label not in source_map]
        if missing:
            raise ValueError("Autotask ticket source is missing or inactive: " + ", ".join(missing))

        self._queue_ids = queue_ids
        self._priority_scores = priority_scores
        self._critical_priority_ids = critical_priority_ids
        self._status_labels_by_id = status_labels_by_id
        self._ticket_source_ids = {source_map[label] for label in self.config.excluded_ticket_source_labels}
        source_labels: dict[int, str] = {}
        for label, value in source_map.items():
            source_labels[value] = label if value not in source_labels else ""
        self._ticket_source_labels_by_id = source_labels

    def resolve_status_label(self, value: Any) -> str | None:
        """Resolve a provider-native status ID using verified active metadata."""
        if isinstance(value, bool):
            return None
        try:
            ident = self._positive_int(value, "status id")
        except (ValueError, TypeError):
            return None
        self._ensure_metadata()
        return (self._status_labels_by_id or {}).get(ident)

    def _ticket_source_label(self, value: Any) -> str:
        """Expose only a unique active provider source label to registered bindings."""
        try:
            ident = self._integer(value, "ticket source")
        except (TypeError, ValueError):
            return ""
        return (self._ticket_source_labels_by_id or {}).get(ident, "")

    def _is_excluded_ticket_source(self, value: Any) -> bool:
        if not self.config.excluded_ticket_source_labels:
            return False
        assert self._ticket_source_ids is not None
        if value is None or value == "":
            return False
        return self._integer(value, "ticket source") in self._ticket_source_ids

    def _required_queue_id(self, label: str) -> int:
        assert self._queue_ids is not None
        if label not in self._queue_ids:
            raise ValueError(f"Autotask queue is missing or inactive: {label}")
        return self._queue_ids[label]

    @staticmethod
    def _active_picklist_map(
        field: Mapping[str, Any],
        *,
        allow_signed_values: bool = False,
    ) -> dict[str, int]:
        values = field.get("picklistValues")
        if not isinstance(values, list):
            raise ValueError("Autotask picklist metadata is invalid")
        result: dict[str, int] = {}
        for item in values:
            if not isinstance(item, Mapping) or item.get("isActive") is False:
                continue
            label = str(item.get("label") or "").strip()
            if not label:
                continue
            value = (
                AutotaskQueueSource._integer(item.get("value"), "picklist value")
                if allow_signed_values
                else AutotaskQueueSource._positive_int(item.get("value"), "picklist value")
            )
            if label in result and result[label] != value:
                raise ValueError(f"Autotask picklist label is ambiguous: {label}")
            result[label] = value
        return result

    @staticmethod
    def _priority_ids_for_label(field: Mapping[str, Any], label: str) -> set[int]:
        values = field.get("picklistValues")
        if not isinstance(values, list):
            raise ValueError("Autotask priority metadata is invalid")
        matches = {
            AutotaskQueueSource._positive_int(item.get("value"), "priority value")
            for item in values
            if isinstance(item, Mapping)
            and item.get("isActive") is not False
            and str(item.get("label") or "").strip().casefold() == label.casefold()
        }
        if len(matches) != 1:
            raise ValueError(f"Autotask priority label is missing or ambiguous: {label}")
        return matches

    @staticmethod
    def _priority_score_map(field: Mapping[str, Any]) -> dict[int, int]:
        values = field.get("picklistValues")
        if not isinstance(values, list):
            raise ValueError("Autotask priority metadata is invalid")
        result: dict[int, int] = {}
        for item in values:
            if not isinstance(item, Mapping) or item.get("isActive") is False:
                continue
            value = AutotaskQueueSource._positive_int(item.get("value"), "priority value")
            sort_order = AutotaskQueueSource._positive_int(item.get("sortOrder"), "priority sort order")
            # Lower Autotask sort order is higher operational priority. Normalize
            # to a provider-neutral score where larger means more important.
            result[value] = 10_000 - sort_order
        return result

    @staticmethod
    def _assigned_resource_id(value: Any) -> int | None:
        if value is None or value == "" or isinstance(value, bool):
            return None
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("assignedResourceID must be a positive integer when present") from exc
        if parsed < 1:
            raise ValueError("assignedResourceID must be a positive integer when present")
        return parsed

    @staticmethod
    def _integer(value: Any, label: str) -> int:
        if isinstance(value, bool):
            raise ValueError(f"{label} must be an integer")
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be an integer") from exc


    @staticmethod
    def _positive_int(value: Any, label: str) -> int:
        if isinstance(value, bool):
            raise ValueError(f"{label} must be a positive integer")
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be a positive integer") from exc
        if parsed < 1:
            raise ValueError(f"{label} must be a positive integer")
        return parsed

    @staticmethod
    def _data(result: Mapping[str, Any]) -> Mapping[str, Any]:
        if str(result.get("status") or "") != "succeeded":
            raise RuntimeError(
                f"governed Autotask read failed: {result.get('error_code') or result.get('reason_codes')}"
            )
        evidence = result.get("evidence")
        data = evidence.get("data") if isinstance(evidence, Mapping) else None
        if not isinstance(data, Mapping):
            raise RuntimeError("governed Autotask read returned no structured data")
        return data

    @classmethod
    def _items(cls, result: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
        items = cls._data(result).get("items")
        if not isinstance(items, list):
            raise RuntimeError("Autotask ticket search returned invalid items")
        return tuple(item for item in items if isinstance(item, Mapping))

    @classmethod
    def _fields(cls, result: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
        fields = cls._data(result).get("fields")
        if not isinstance(fields, list):
            raise RuntimeError("Autotask entity fields read returned invalid fields")
        return tuple(item for item in fields if isinstance(item, Mapping))
