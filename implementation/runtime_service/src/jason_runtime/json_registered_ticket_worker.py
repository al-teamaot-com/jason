"""Registered ticket bindings on the existing worker cadence.

A binding supplies trusted domain evidence/execution, not authority. Reviewed
selection, immutable activation, exact promotion and existing governed ports
remain independent gates. Unknown selections stay held and unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_document import PlaybookDocument
from .autonomy_shadow_runtime import GovernedAutonomyReadPort
from .autonomy_worker_runtime import (
    GovernedAutonomyActionPort, PlaybookScope, SQLiteOperationalWorkStore,
)
from .json_governed_mutation_bridge import (
    JsonMutationPlan, SQLiteJsonMutationCheckpoint,
    _assert_exact_mutation_intent, _assert_projected_note_intent,
)
from .json_playbook_readonly_preprod import _validate_shadow_document
from .json_registered_shadow import (
    RegisteredJsonSelectionGuard, ReviewedShadowEntry, ReviewedShadowPolicyFile,
    read_active_reviewed_document,
)


@dataclass(frozen=True)
class RegisteredTicketBinding:
    playbook_id: str
    read_capabilities: frozenset[str]
    action_capabilities: frozenset[str]
    validate_context: Callable[[ReviewedShadowEntry], None]
    execute: Callable[["RegisteredTicketContext"], Mapping[str, Any]]
    verify_read: Callable[["RegisteredTicketContext", str, Mapping[str, Any]], bool]
    reads_require_action_promotion: bool = True
    read_policy_requirements: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class RegisteredTicketContext:
    entry: ReviewedShadowEntry
    document: PlaybookDocument
    activation_identity: tuple[str, str]
    work_store: SQLiteOperationalWorkStore
    checkpoint: SQLiteJsonMutationCheckpoint
    run_id: str
    now: datetime
    require_current: Callable[[], None]
    candidate: Any = None
    facts: dict[str, Any] = field(default_factory=dict)
    reads: Any = None
    actions: Any = None
    recovery_reads: Any = None
    can_start_action: Any = None
    source_admission: Any = None
    prerequisite: Any = None


def _positive_id(value):
    if type(value) not in {str, int} or not str(value).isdigit():
        raise JsonShadowBoundaryError("REGISTERED_TICKET_EXACT_ID_REQUIRED")
    number = int(value)
    if number <= 0 or str(number) != str(value):
        raise JsonShadowBoundaryError("REGISTERED_TICKET_EXACT_ID_REQUIRED")
    return number


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


@dataclass(frozen=True)
class RegisteredTicketPrerequisite:
    entry: ReviewedShadowEntry
    document: PlaybookDocument
    run_id: str
    require_current: Callable[[], None]


def _registered_run_id(entry, active):
    selection, document = entry.selection, active.document
    material = {
        "playbook_id": selection.playbook_id, "version": selection.version,
        "fingerprint": selection.fingerprint, "client_id": selection.client_id,
        "target_id": selection.target_id, "reads": sorted(selection.allowed_read_capabilities),
        "selector_context": dict(entry.selector_context),
        "activation": [active.activated_by, active.activated_at],
    }
    return "registered-ticket:" + sha256(_canonical(material).encode()).hexdigest()


class RegisteredJsonTicketDispatcher:
    """Use current reviewed bindings without a new scheduler or approval path."""

    def __init__(self, *, policy: ReviewedShadowPolicyFile, registry_path: Path,
                 request_factory, orchestrator, promotion_store,
                 bindings: tuple[RegisteredTicketBinding, ...],
                 delegated_playbook_ids: frozenset[str] = frozenset(),
                 read_policy_bindings: Mapping[str, str] | None = None,
                 clock=lambda: datetime.now(timezone.utc)):
        if type(bindings) is not tuple or not bindings:
            raise JsonShadowBoundaryError("REGISTERED_TICKET_BINDINGS_REQUIRED")
        self.bindings = {}
        for binding in bindings:
            if (type(binding) is not RegisteredTicketBinding
                    or not binding.playbook_id
                    or type(binding.read_capabilities) is not frozenset
                    or type(binding.action_capabilities) is not frozenset
                    or type(binding.reads_require_action_promotion) is not bool
                    or not binding.read_capabilities
                    or binding.read_capabilities & binding.action_capabilities
                    or not all(callable(x) for x in (
                        binding.validate_context, binding.execute, binding.verify_read))
                    or binding.playbook_id in self.bindings):
                raise JsonShadowBoundaryError("REGISTERED_TICKET_BINDING_INVALID")
            requirements = binding.read_policy_requirements
            if (type(requirements) is not tuple or any(type(item) is not tuple or len(item) != 2
                    or item[0] not in binding.read_capabilities
                    or not isinstance(item[1], str) or not item[1] for item in requirements)
                    or len(dict(requirements)) != len(requirements)):
                raise JsonShadowBoundaryError("REGISTERED_TICKET_READ_POLICY_INVALID")
            self.bindings[binding.playbook_id] = binding
        if (type(delegated_playbook_ids) is not frozenset
                or delegated_playbook_ids & self.bindings.keys()):
            raise JsonShadowBoundaryError("REGISTERED_TICKET_DELEGATION_CONFLICT")
        self.read_policy_bindings = dict(read_policy_bindings or {})
        self.policy = policy
        self.registry_path = Path(registry_path)
        self.request_factory = request_factory
        self.orchestrator = orchestrator
        self.promotion_store = promotion_store
        self.delegated_playbook_ids = delegated_playbook_ids
        self.clock = clock
        self.selections()

    def selections(self):
        holds = self.policy.legacy_ticket_holds()
        selected = []
        for entry in self.policy.entries():
            context = dict(entry.selector_context)
            if context.get("target_type") != "ticket":
                continue
            selection = entry.selection
            ticket_id = _positive_id(selection.target_id)
            client_id = _positive_id(selection.client_id)
            if (context.get("legacy_ticket_hold") != "true"
                    or holds.get(ticket_id) != client_id):
                raise JsonShadowBoundaryError("REGISTERED_TICKET_REVIEWED_HOLD_REQUIRED")
            if selection.playbook_id not in self.delegated_playbook_ids:
                selected.append(entry)
        return tuple(selected)

    def ticket_holds(self):
        # Disabled and unknown bindings remain excluded from legacy execution.
        return self.policy.legacy_ticket_holds()

    def sync(self, *, work_store, ticket_id, candidate=None, max_actions=1, source_admission=None):
        if (not isinstance(work_store, SQLiteOperationalWorkStore)
                or not work_store.path.is_absolute() or work_store.path.is_symlink()
                or work_store.path.resolve() == self.registry_path.resolve()):
            raise JsonShadowBoundaryError("REGISTERED_TICKET_WORK_STORE_REQUIRED")
        if type(max_actions) is not int or max_actions < 0:
            raise JsonShadowBoundaryError("REGISTERED_TICKET_ACTION_BUDGET_INVALID")
        budget = {"remaining": max_actions, "attempts": 0}
        selected = [entry for entry in self.selections()
                    if entry.selection.target_id == str(ticket_id)]
        if not selected:
            return None
        results = []
        for entry in selected:
            binding = self.bindings.get(entry.selection.playbook_id)
            if binding is None:
                result = {"status": "binding_unavailable"}
            elif not entry.enabled:
                result = {"status": "disabled"}
            else:
                try:
                    result = self._execute(entry, binding, work_store, candidate, budget, source_admission)
                except Exception as exc:
                    # A failed binding cannot enable another legacy path or
                    # publish raw provider exception material into the audit.
                    result = {"status": (
                        "waiting_action_budget" if isinstance(exc, JsonShadowBoundaryError)
                        and str(exc) == "REGISTERED_TICKET_ACTION_BUDGET_EXHAUSTED"
                        else "failed_closed"), "error_type": type(exc).__name__}
            results.append({"playbook_id": entry.selection.playbook_id, **result})
        return {"status": results[0]["status"] if len(results) == 1 else "bindings_checked",
                "bindings": results, "action_attempts": budget["attempts"]}

    def _execute(self, entry, binding, work_store, candidate, budget, source_admission=None):
        binding.validate_context(entry)
        selection = entry.selection
        if selection.allowed_read_capabilities != binding.read_capabilities:
            raise JsonShadowBoundaryError("REGISTERED_TICKET_READ_SCOPE_CHANGED")
        active = read_active_reviewed_document(self.registry_path, selection)
        if active is None:
            return {"status": "inactive"}
        document = active.document
        _validate_shadow_document(document, allowed_read_capabilities=binding.read_capabilities,
                                  allow_mutation_planning=True)
        declared_reads = frozenset(step["capability"] for step in document.payload["steps"]
                                  if step.get("type") in {"diagnostic", "verification"}
                                  and step.get("capability"))
        declared_writes = frozenset(step["capability"] for step in document.payload["steps"]
                                   if step.get("type") in {"remediation", "document"}
                                   and step.get("capability"))
        if (declared_reads != binding.read_capabilities
                or declared_writes != binding.action_capabilities
                or set(document.capabilities) != declared_reads | declared_writes
                or document.payload["playbook"].get("target_type") != "ticket"):
            raise JsonShadowBoundaryError("REGISTERED_TICKET_DOCUMENT_SCOPE_CHANGED")
        guard = RegisteredJsonSelectionGuard(policy=self.policy,
            registry_path=self.registry_path, entry=entry, active_row=active)
        raw_reads = GovernedAutonomyReadPort(request_factory=self.request_factory,
            orchestrator=self.orchestrator, client_id=selection.client_id,
            policy_id="registered-json-ticket-read-v1")
        policy_reads = {cap: GovernedAutonomyReadPort(request_factory=self.request_factory,
            orchestrator=self.orchestrator, client_id=selection.client_id, policy_id=policy)
            for cap, policy in binding.read_policy_requirements
            if self.read_policy_bindings.get(cap) == policy}
        required_read_policies = dict(binding.read_policy_requirements)
        raw_actions = GovernedAutonomyActionPort(request_factory=self.request_factory,
            orchestrator=self.orchestrator, promotion_store=self.promotion_store,
            client_id=selection.client_id)

        def scope(capability):
            return PlaybookScope(document.playbook_id, document.version,
                "playbook-autonomy:" + document.playbook_id, (capability,))

        promotion_ids = {}
        read_promotion_scope = None
        if not binding.reads_require_action_promotion:
            read_promotion_scope = _canonical(self.promotion_store.scope_binding(
                playbook_id=document.playbook_id, playbook_version=document.version,
                policy_id="playbook-autonomy:" + document.playbook_id))

        def require_read_scope():
            require_current()
            if read_promotion_scope is not None and _canonical(self.promotion_store.scope_binding(
                    playbook_id=document.playbook_id, playbook_version=document.version,
                    policy_id="playbook-autonomy:" + document.playbook_id)) != read_promotion_scope:
                raise JsonShadowBoundaryError("REGISTERED_TICKET_PROMOTION_CHANGED")

        def require_current():
            guard.require_current()
            work = work_store.get(_positive_id(selection.target_id))
            if work is not None and (
                    work.company_id != _positive_id(selection.client_id)
                    or work.job_uid is not None
                    or work.phase not in {"complete", "escalated", "blocked"}):
                raise JsonShadowBoundaryError("REGISTERED_TICKET_LEGACY_WORK_NOT_QUIESCENT")
        def require_authority():
            require_read_scope()
            current = {name: raw_actions._standing_policy(scope(name), name).promotion_approval_id
                       for name in sorted(binding.action_capabilities)}
            if promotion_ids and current != promotion_ids:
                raise JsonShadowBoundaryError("REGISTERED_TICKET_PROMOTION_CHANGED")
            if not promotion_ids:
                promotion_ids.update(current)

        require_current()
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise JsonShadowBoundaryError("REGISTERED_TICKET_AWARE_CLOCK_REQUIRED")
        run_id = _registered_run_id(entry, active)
        checkpoint = SQLiteJsonMutationCheckpoint(work_store.path)
        try:
            context = RegisteredTicketContext(entry=entry, document=document,
                activation_identity=(active.activated_by, active.activated_at),
                work_store=work_store, checkpoint=checkpoint, run_id=run_id,
                now=now, require_current=require_current, candidate=candidate,
                source_admission=source_admission)

            class GuardedReads:
                client_id = selection.client_id

                def __init__(self, *, recovery_plan=None):
                    self.recovery_plan = recovery_plan

                def _check(self):
                    if self.recovery_plan is None:
                        require_authority() if binding.reads_require_action_promotion else require_read_scope()
                    else:
                        require_current()
                        original = self.recovery_plan
                        checkpoint.existing_claim(original, document=document)

                def execute(self, capability, arguments):
                    self._check()
                    arguments = json.loads(_canonical(dict(arguments)))
                    if (capability not in binding.read_capabilities
                            or binding.verify_read(context, capability, arguments) is not True):
                        raise JsonShadowBoundaryError("REGISTERED_TICKET_READ_SELECTOR_CHANGED")
                    if capability in required_read_policies and capability not in policy_reads:
                        raise PermissionError("REGISTERED_TICKET_READ_PROFILE_NOT_ENABLED")
                    result = policy_reads.get(capability, raw_reads).execute(capability, arguments)
                    self._check()
                    if binding.verify_read(context, capability, arguments) is not True:
                        raise JsonShadowBoundaryError("REGISTERED_TICKET_READ_SELECTOR_CHANGED")
                    return result

            class GuardedActions:
                client_id = selection.client_id

                def _standing_policy(self, requested_scope, capability):
                    require_authority()
                    if budget["remaining"] <= 0:
                        raise JsonShadowBoundaryError("REGISTERED_TICKET_ACTION_BUDGET_EXHAUSTED")
                    if (capability not in binding.action_capabilities
                            or requested_scope != scope(capability)):
                        raise JsonShadowBoundaryError("REGISTERED_TICKET_ACTION_SCOPE_CHANGED")
                    return raw_actions._standing_policy(requested_scope, capability)

                def execute(self, requested_scope, capability, arguments):
                    self._standing_policy(requested_scope, capability)
                    budget["remaining"] -= 1
                    budget["attempts"] += 1
                    result = raw_actions.execute(requested_scope, capability, arguments)
                    require_authority()
                    return result

            def recovery_reads(original):
                # This port grants no execution. Exact durable claim proof and
                # present Observe authority permit independent recovery even
                # after the finite Execute promotion expires or is revoked.
                require_current()
                if type(original) is not JsonMutationPlan:
                    raise JsonShadowBoundaryError("REGISTERED_TICKET_RECOVERY_PLAN_INVALID")
                if (isinstance(original.evidence_binding, Mapping)
                        and original.evidence_binding.get("kind") == "managed_internal_note_v1"):
                    _assert_projected_note_intent(original, document)
                else:
                    _assert_exact_mutation_intent(original, document)
                if (original.client_id != selection.client_id
                        or original.target_id != selection.target_id
                        or original.playbook_id != document.playbook_id
                        or original.playbook_version != document.version
                        or original.document_fingerprint != document.fingerprint
                        or original.capability not in binding.action_capabilities):
                    raise JsonShadowBoundaryError("REGISTERED_TICKET_RECOVERY_SCOPE_CHANGED")
                port = GuardedReads(recovery_plan=original)
                port._check()
                return port

            def prerequisite(playbook_id):
                # Resolve a same-ticket dependency from the current reviewed
                # selections, never from a mutable cache or a caller's facts.
                require_current()
                matches = [item for item in self.selections()
                    if item.selection.playbook_id == playbook_id
                    and item.selection.target_id == selection.target_id]
                if not matches:
                    return None
                if len(matches) != 1 or not matches[0].enabled:
                    raise JsonShadowBoundaryError("REGISTERED_TICKET_PREREQUISITE_DISABLED")
                item = matches[0]
                dependency = self.bindings.get(playbook_id)
                if dependency is None or item.selection.client_id != selection.client_id:
                    raise JsonShadowBoundaryError("REGISTERED_TICKET_PREREQUISITE_SCOPE_CHANGED")
                dependency.validate_context(item)
                selected = read_active_reviewed_document(self.registry_path, item.selection)
                if selected is None:
                    raise JsonShadowBoundaryError("REGISTERED_TICKET_PREREQUISITE_INACTIVE")
                dependency_guard = RegisteredJsonSelectionGuard(policy=self.policy,
                    registry_path=self.registry_path, entry=item, active_row=selected)
                dependency_guard.require_current()
                return RegisteredTicketPrerequisite(item, selected.document,
                    _registered_run_id(item, selected), dependency_guard.require_current)

            object.__setattr__(context, "prerequisite", prerequisite)
            object.__setattr__(context, "reads", GuardedReads())
            object.__setattr__(context, "actions", GuardedActions())
            object.__setattr__(context, "recovery_reads", recovery_reads)
            object.__setattr__(context, "can_start_action", lambda: budget["remaining"] > 0)
            result = binding.execute(context)
            require_current()
            if not isinstance(result, Mapping) or not isinstance(result.get("status"), str):
                raise JsonShadowBoundaryError("REGISTERED_TICKET_BINDING_RESULT_INVALID")
            return dict(result)
        finally:
            checkpoint.close()


def default_registered_ticket_bindings():
    """The same finite installed bindings serve composition and Root review."""
    from .json_handoff_worker import unsupported_handoff_binding
    from .json_gpt_insights_worker import gpt_insights_binding
    from .json_offline_context_worker import offline_context_binding
    from .json_triage_note_worker import triage_note_binding
    from .json_hardware_worker import hardware_ticket_bindings
    return (unsupported_handoff_binding(), gpt_insights_binding(), offline_context_binding(),
            triage_note_binding(), *hardware_ticket_bindings())
