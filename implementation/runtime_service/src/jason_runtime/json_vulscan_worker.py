"""Select the existing durable JSON split flow on the normal ticket-worker cadence."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import re

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_ticket_evidence import exact_ticket_search_record
from .autonomy_shadow_runtime import GovernedAutonomyReadPort
from .autonomy_worker_runtime import GovernedAutonomyActionPort, PlaybookScope, SQLiteOperationalWorkStore
from .json_playbook_readonly_preprod import _validate_shadow_document
from .json_registered_shadow import (
    ReviewedShadowEntry, RegisteredJsonSelectionGuard, read_active_reviewed_document,
)
from .json_vulscan_split_plan import (
    ReviewedVulscanSplitScope, execute_json_vulscan_split, observe_exact_split_child,
)
from .ticket_split_runtime import SQLiteTicketSplitStore, TicketSplitExecutor, TicketSplitRequest, TicketSplitTarget


READS = frozenset({"service.ticket.search", "service.configuration.search",
                   "endpoint.device.read", "service.ticket.notes.search"})
WRITES = frozenset({"service.ticket.create", "service.ticket.note.create", "service.ticket.update"})


def _positive(value):
    if (not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None
            or int(value) > 2**63 - 1):
        raise JsonShadowBoundaryError("JSON_SPLIT_REVIEWED_IDENTITY_INVALID")
    return int(value)


@dataclass(frozen=True)
class ReviewedSplitSelection:
    entry: ReviewedShadowEntry
    review: ReviewedVulscanSplitScope
    source_ticket_number: str


class RegisteredJsonVulscanSplit:
    """Reuse the current policy, worker, split store and governed execution ports."""

    def __init__(self, *, policy, registry_path, request_factory, orchestrator,
                 promotion_store, split_store):
        self.policy = policy
        self.registry_path = Path(registry_path)
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.promotion_store = promotion_store
        if (not isinstance(split_store, SQLiteTicketSplitStore)
                or not split_store.path.is_absolute() or split_store.path.is_symlink()
                or split_store.path.resolve() == self.registry_path.resolve()):
            raise JsonShadowBoundaryError("JSON_SPLIT_EXISTING_STORE_REQUIRED")
        self.split_store = split_store
        self.selections()

    def selections(self):
        holds = self.policy.legacy_ticket_holds()
        result = []
        numeric = {"jason_queue_id", "new_status_id", "in_progress_status_id",
                   "complete_status_id", "remote_support_billing_id", "jason_creator_id"}
        arrays = {"site_uids", "source_queue_ids", "allowed_assignees"}
        for entry in self.policy.entries():
            selection = entry.selection
            if selection.playbook_id != "vulscan_multi_device_split":
                continue
            context = dict(entry.selector_context)
            if (set(context) != numeric | arrays | {
                    "target_type", "legacy_ticket_hold", "source_ticket_number"}
                    or context["target_type"] != "ticket"
                    or context["legacy_ticket_hold"] != "true"
                    or selection.allowed_read_capabilities != READS
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}",
                                        context["source_ticket_number"])):
                raise JsonShadowBoundaryError("JSON_SPLIT_REVIEWED_CONTEXT_INVALID")
            ticket_id, company_id = _positive(selection.target_id), _positive(selection.client_id)
            if holds.get(ticket_id) != company_id:
                raise JsonShadowBoundaryError("JSON_SPLIT_SOURCE_HOLD_REQUIRED")
            values = {name: _positive(context[name]) for name in numeric}
            for name in arrays:
                try:
                    value = json.loads(context[name])
                except (ValueError, TypeError) as exc:
                    raise JsonShadowBoundaryError("JSON_SPLIT_REVIEWED_LIST_INVALID") from exc
                if not isinstance(value, list):
                    raise JsonShadowBoundaryError("JSON_SPLIT_REVIEWED_LIST_INVALID")
                values[name] = tuple(value)
            review = ReviewedVulscanSplitScope(
                ticket_id=ticket_id, client_id=selection.client_id,
                document_fingerprint=selection.fingerprint, **values)
            result.append(ReviewedSplitSelection(entry, review, context["source_ticket_number"]))
        if len({item.source_ticket_number for item in result}) != len(result):
            raise JsonShadowBoundaryError("JSON_SPLIT_SOURCE_NUMBER_AMBIGUOUS")
        return tuple(result)

    @staticmethod
    def _binding(item, active):
        entry, review = item.entry, item.review
        return TicketSplitExecutor.digest({
            "version": entry.selection.version, "fingerprint": entry.selection.fingerprint,
            "client_id": review.client_id, "ticket_id": review.ticket_id,
            "context": entry.selector_context,
            "activation": (active.activated_by, active.activated_at),
        })

    def _retained_request(self, item, active):
        plan = self.split_store.source_plan(item.review.ticket_id)
        if (not isinstance(plan, dict) or plan.get("selection_binding") != self._binding(item, active)
                or not isinstance(plan.get("request"), dict)
                or plan.get("scope") != [item.entry.selection.playbook_id, item.entry.selection.version,
                    "playbook-autonomy:" + item.entry.selection.playbook_id, sorted(WRITES)]):
            raise JsonShadowBoundaryError("JSON_SPLIT_RETAINED_SELECTION_CHANGED")
        values = dict(plan["request"])
        targets = values.get("targets")
        if not isinstance(targets, list) or not 2 <= len(targets) <= 40:
            raise JsonShadowBoundaryError("JSON_SPLIT_RETAINED_TARGETS_INVALID")
        values["targets"] = tuple(TicketSplitTarget(**target) for target in targets)
        request = TicketSplitRequest(**values)
        if (request.source_ticket_id != item.review.ticket_id
                or str(request.company_id) != item.review.client_id
                or request.source_ticket_number != item.source_ticket_number):
            raise JsonShadowBoundaryError("JSON_SPLIT_RETAINED_SOURCE_CHANGED")
        return request

    def _completed(self, item):
        review = item.review
        try:
            active = read_active_reviewed_document(self.registry_path, item.entry.selection)
            if active is None or not item.entry.enabled:
                return False
            self._retained_request(item, active)
        except (ValueError, LookupError, RuntimeError, TypeError):
            return False
        intent = TicketSplitExecutor.digest({
            "capability": "service.ticket.update",
            "arguments": {"payload": {"id": review.ticket_id, "status": review.complete_status_id}},
        })
        receipt = self.split_store.operation(review.ticket_id, "source-completion", intent)
        return bool(receipt and receipt["state"] == "verified"
                    and receipt["verified_id"] == review.ticket_id)

    def ticket_holds(self):
        holds = {}
        for item in self.selections():
            review = item.review
            holds[review.ticket_id] = int(review.client_id)
            if not self._completed(item):
                for child in self.split_store.list_for_source(review.ticket_id):
                    holds[child.child_ticket_id] = int(review.client_id)
        return holds

    def resolve_ticket_holds(self):
        """Read exact planned children before wake/question/notification admission."""
        from autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
        holds = self.ticket_holds()
        for item in self.selections():
            if self._completed(item) or not self.split_store.has_plan(item.review.ticket_id):
                continue
            active = read_active_reviewed_document(self.registry_path, item.entry.selection)
            if active is None:
                raise JsonShadowBoundaryError("JSON_SPLIT_HOLD_ACTIVATION_UNAVAILABLE")
            guard = RegisteredJsonSelectionGuard(
                policy=self.policy, registry_path=self.registry_path, entry=item.entry, active_row=active)
            guard.require_current()
            request = self._retained_request(item, active)
            known = self.split_store.list_for_source(item.review.ticket_id)
            if {child.target_key for child in known} == {target.target_key.casefold() for target in request.targets}:
                continue
            document = active.document
            _validate_shadow_document(document, allowed_read_capabilities=READS,
                                      allow_mutation_planning=True)
            engine = JsonPlaybookInterpreter(document)
            reads = GovernedAutonomyReadPort(
                request_factory=self.request_factory, orchestrator=self.orchestrator,
                client_id=item.review.client_id, policy_id="json-vulscan-split-read-v1")
            facts = {"ticket_id":item.review.ticket_id, "target_id":str(item.review.ticket_id),
                     "company_id":int(item.review.client_id), "client_id":item.review.client_id}

            def read(step, capability, arguments, extra=None):
                guard.require_current()
                instruction = engine.instruction(step_id=step, facts={**facts, **(extra or {})})
                if (step not in {"find_existing_child", "verify_child"}
                        or capability != "service.ticket.search"
                        or instruction.capability != capability
                        or dict(instruction.arguments) != arguments
                        or instruction.step_type not in {"diagnostic", "verification"}
                        or instruction.approval_required):
                    raise JsonShadowBoundaryError("JSON_SPLIT_CHILD_HOLD_SELECTOR_CHANGED")
                result = reads.execute(capability, arguments)
                guard.require_current()
                return result

            known_keys = {child.target_key for child in known}
            pending = []
            for target in request.targets:
                if target.target_key.casefold() in known_keys:
                    continue
                intent = TicketSplitExecutor.digest({"capability":"service.ticket.create",
                    "payload":TicketSplitExecutor.child_payload(request,target)})
                if self.split_store.operation(request.source_ticket_id,
                        "child:" + target.target_key.casefold(), intent) is not None:
                    pending.append(target)
            # The existing sequential executor stops at its first uncertain child.
            # Unclaimed children cannot have been dispatched by this plan.
            if len(pending) > 1:
                raise JsonShadowBoundaryError("JSON_SPLIT_MULTIPLE_UNKNOWN_CHILDREN")
            for target in pending:
                ident = observe_exact_split_child(request=request, target=target, read=read)
                if ident is None:
                    # A provider create may still be in flight after its response
                    # was lost; an absent child is not proof that it cannot appear.
                    raise JsonShadowBoundaryError("JSON_SPLIT_CHILD_HOLD_UNRESOLVED")
                if ident in holds and holds[ident] != request.company_id:
                    raise JsonShadowBoundaryError("JSON_SPLIT_CHILD_HOLD_CLIENT_CONFLICT")
                holds[ident] = request.company_id
        return holds

    def discovered_child_holds(self, candidates):
        """Catch a committed child whose create response was lost before local receipt."""
        sources = {item.source_ticket_number: int(item.review.client_id)
                   for item in self.selections() if not self._completed(item)}
        holds = {}
        for candidate in candidates:
            description = str(candidate.context.get("description") or "")
            if not TicketSplitExecutor.is_split_child_description(description):
                continue
            match = re.search(r"\nSource ticket: ([^\r\n]+)\r?\nSplit target:", description)
            if match and match[1] in sources:
                holds[int(candidate.resource_id)] = sources[match[1]]
        return holds

    def sync(self, *, work_store, ticket_id):
        if (not isinstance(work_store, SQLiteOperationalWorkStore)
                or work_store.path.resolve() in {
                    self.registry_path.resolve(), self.split_store.path.resolve()}):
            raise JsonShadowBoundaryError("JSON_SPLIT_WORK_STORE_REQUIRED")
        item = next((row for row in self.selections() if row.review.ticket_id == ticket_id), None)
        if item is None:
            return None
        entry, review = item.entry, item.review
        if not entry.enabled:
            return "disabled"
        active = read_active_reviewed_document(self.registry_path, entry.selection)
        if active is None:
            return "inactive"
        document = active.document
        _validate_shadow_document(document, allowed_read_capabilities=READS,
                                  allow_mutation_planning=True)
        guard = RegisteredJsonSelectionGuard(
            policy=self.policy, registry_path=self.registry_path, entry=entry, active_row=active)
        scope = PlaybookScope(document.playbook_id, document.version,
                              "playbook-autonomy:" + document.playbook_id, tuple(sorted(WRITES)))

        def require_current():
            guard.require_current()
            work = work_store.get(ticket_id)
            if work is not None and (work.company_id != int(review.client_id)
                    or work.job_uid is not None
                    or work.phase not in {"complete", "escalated", "blocked"}):
                raise JsonShadowBoundaryError("JSON_SPLIT_LEGACY_WORK_NOT_QUIESCENT")

        reads = GovernedAutonomyReadPort(
            request_factory=self.request_factory, orchestrator=self.orchestrator,
            client_id=review.client_id, policy_id="json-vulscan-split-read-v1")
        actions = GovernedAutonomyActionPort(
            request_factory=self.request_factory, orchestrator=self.orchestrator,
            promotion_store=self.promotion_store, client_id=review.client_id)

        class GuardedReads:
            client_id = review.client_id

            def execute(self, capability, arguments):
                require_current()
                if capability not in READS:
                    raise JsonShadowBoundaryError("JSON_SPLIT_READ_SCOPE_CHANGED")
                result = reads.execute(capability, arguments)
                require_current()
                if (capability == "service.ticket.search"
                        and arguments.get("resource_id") == ticket_id):
                    source = exact_ticket_search_record(
                        result, ticket_id=ticket_id, client_id=review.client_id)
                    if source.get("ticketNumber") != item.source_ticket_number:
                        raise JsonShadowBoundaryError("JSON_SPLIT_SOURCE_NUMBER_CHANGED")
                return result

        class GuardedActions:
            client_id = review.client_id

            def _standing_policy(self, requested_scope, capability):
                require_current()
                if requested_scope != scope or capability not in WRITES:
                    raise JsonShadowBoundaryError("JSON_SPLIT_PROMOTION_SCOPE_CHANGED")
                return actions._standing_policy(requested_scope, capability)

            def execute(self, requested_scope, capability, arguments):
                self._standing_policy(requested_scope, capability)
                result = actions.execute(requested_scope, capability, arguments)
                require_current()
                return result

        guarded_actions = GuardedActions()
        for capability in sorted(WRITES):
            guarded_actions._standing_policy(scope, capability)
        binding = self._binding(item, active)
        result = execute_json_vulscan_split(
            document=document, review=review, reads=GuardedReads(),
            executor=TicketSplitExecutor(actions=guarded_actions, store=self.split_store),
            selection_binding=binding)
        require_current()
        return result
