"""Run the reviewed JSON Activity projection in the existing ticket worker.

Selection, registry activation, exact-version promotion and client authority
remain independent gates. This adapter adds no scheduler or provider transport.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from .autonomy_shadow_runtime import GovernedAutonomyReadPort
from .autonomy_worker_runtime import GovernedAutonomyActionPort, SQLiteOperationalWorkStore
from .json_activity_projection import execute_activity_projection_batch
from .json_governed_mutation_bridge import SQLiteJsonMutationCheckpoint, _note_scope
from .json_playbook_readonly_preprod import _validate_shadow_document
from .json_registered_shadow import (
    ReviewedShadowPolicyFile, ReviewedShadowEntry, read_active_reviewed_document,
)


@dataclass(frozen=True)
class ReviewedActivitySelection:
    entry: ReviewedShadowEntry
    ticket_id: int
    company_id: int
    creator_resource_id: int
    max_actions: int


def _positive_id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", value)
            or int(value) > 2**63 - 1):
        raise JsonShadowBoundaryError("JSON_ACTIVITY_REVIEWED_IDENTITY_INVALID")
    return int(value)


class RegisteredJsonActivityProjection:
    """An opt-in adapter called on the worker's normal cadence."""

    def __init__(self, *, policy: ReviewedShadowPolicyFile, registry_path: Path,
                 request_factory, orchestrator, promotion_store):
        self.policy = policy
        self.registry_path = Path(registry_path)
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.promotion_store = promotion_store
        self.selections()  # Reject invalid configured scope before worker startup.

    def selections(self):
        selections = []
        # The existing hold validator also rejects conflicting company bindings.
        holds = self.policy.legacy_ticket_holds()
        for entry in self.policy.entries():
            selection = entry.selection
            if selection.playbook_id != "jason_activity_log":
                continue
            context = dict(entry.selector_context)
            if (set(context) != {
                    "target_type", "legacy_ticket_hold", "creator_resource_id", "max_actions"}
                    or context["target_type"] != "ticket"
                    or context["legacy_ticket_hold"] != "true"):
                raise JsonShadowBoundaryError("JSON_ACTIVITY_REVIEWED_CONTEXT_INVALID")
            ticket_id = _positive_id(selection.target_id)
            company_id = _positive_id(selection.client_id)
            creator = _positive_id(context["creator_resource_id"])
            limit = _positive_id(context["max_actions"])
            if limit > 20 or holds.get(ticket_id) != company_id:
                raise JsonShadowBoundaryError("JSON_ACTIVITY_REVIEWED_LIMIT_OR_HOLD_INVALID")
            if selection.allowed_read_capabilities not in (
                    frozenset({"service.ticket.read", "service.ticket.notes.search"}),
                    frozenset({"service.ticket.search", "service.ticket.notes.search"})):
                raise JsonShadowBoundaryError("JSON_ACTIVITY_REVIEWED_READ_SCOPE_INVALID")
            selections.append(ReviewedActivitySelection(
                entry, ticket_id, company_id, creator, limit))
        return tuple(selections)

    def ticket_holds(self):
        return {item.ticket_id: item.company_id for item in self.selections()}

    def sync(self, *, work_store, ticket_id: int):
        if (not isinstance(work_store, SQLiteOperationalWorkStore)
                or not work_store.path.is_absolute() or work_store.path.is_symlink()
                or work_store.path.resolve() == self.registry_path.resolve()):
            raise JsonShadowBoundaryError("JSON_ACTIVITY_WORK_STORE_REQUIRED")
        reviewed = next((item for item in self.selections()
                         if item.ticket_id == ticket_id), None)
        if reviewed is None:
            return None
        entry = reviewed.entry
        selection = entry.selection
        if not entry.enabled:
            return "disabled"
        row = read_active_reviewed_document(self.registry_path, selection)
        if row is None:
            return "inactive"
        document = row.document
        activation = (row.activated_by, row.activated_at)
        _validate_shadow_document(
            document, allowed_read_capabilities=selection.allowed_read_capabilities,
            allow_mutation_planning=True)
        writes = {step["capability"] for step in document.payload["steps"]
                  if step.get("type") in {"remediation", "document"}
                  and step.get("capability")}
        if writes != {"service.ticket.note.create", "service.ticket.note.update"}:
            raise JsonShadowBoundaryError("JSON_ACTIVITY_MUTATION_SCOPE_CHANGED")

        def require_current():
            current = next((item for item in self.selections()
                            if item.ticket_id == ticket_id), None)
            if current != reviewed or not current.entry.enabled:
                raise JsonShadowBoundaryError("JSON_ACTIVITY_POLICY_CHANGED")
            active = read_active_reviewed_document(self.registry_path, selection)
            if active is None or (active.activated_by, active.activated_at) != activation:
                raise JsonShadowBoundaryError("JSON_ACTIVITY_ACTIVATION_CHANGED")
            work = work_store.get(ticket_id)
            if (work is None or work.ticket_id != ticket_id
                    or work.company_id != reviewed.company_id):
                raise JsonShadowBoundaryError("JSON_ACTIVITY_WORK_SCOPE_CHANGED")

        reads = GovernedAutonomyReadPort(
            request_factory=self.request_factory, orchestrator=self.orchestrator,
            client_id=selection.client_id, policy_id="json-activity-projection-read-v1")
        actions = GovernedAutonomyActionPort(
            request_factory=self.request_factory, orchestrator=self.orchestrator,
            promotion_store=self.promotion_store, client_id=selection.client_id)

        class GuardedReads:
            client_id = selection.client_id

            def execute(self, capability, arguments):
                require_current()
                arguments = dict(arguments)
                key = "resource_id" if capability == "service.ticket.search" else "ticket_id"
                expected_keys = {key, "page_size"} if capability == "service.ticket.search" else {key}
                value = arguments.get(key)
                if (capability not in selection.allowed_read_capabilities
                        or set(arguments) != expected_keys
                        or type(value) not in {str, int} or str(value) != selection.target_id
                        or (capability == "service.ticket.search"
                            and (type(arguments["page_size"]) is not int
                                 or arguments["page_size"] != 2))):
                    raise JsonShadowBoundaryError("JSON_ACTIVITY_READ_SELECTOR_CHANGED")
                result = reads.execute(capability, arguments)
                require_current()
                return result

        class GuardedActions:
            client_id = selection.client_id

            def _standing_policy(self, scope, capability):
                require_current()
                if capability not in writes or scope != _note_scope(document, capability):
                    raise JsonShadowBoundaryError("JSON_ACTIVITY_PROMOTION_SCOPE_CHANGED")
                return actions._standing_policy(scope, capability)

            def execute(self, scope, capability, arguments):
                self._standing_policy(scope, capability)
                result = actions.execute(scope, capability, arguments)
                require_current()
                return result

        guarded_actions = GuardedActions()
        require_current()
        # Legacy v1 promotion cannot authorize this independently versioned JSON.
        for capability in sorted(writes):
            guarded_actions._standing_policy(_note_scope(document, capability), capability)
        # Reuse the worker's durable database and existing checkpoint tables.
        checkpoint = SQLiteJsonMutationCheckpoint(work_store.path)
        try:
            result = execute_activity_projection_batch(
                document=document, client_id=selection.client_id, ticket_id=ticket_id,
                work_store=work_store, read_port=GuardedReads(), actions=guarded_actions,
                checkpoint=checkpoint, jason_creator_resource_id=reviewed.creator_resource_id,
                max_actions=reviewed.max_actions)
            require_current()
            return result
        finally:
            checkpoint.close()
