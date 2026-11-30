"""Deterministic interpreter for active JSON playbooks.

The interpreter emits instructions.  It never invokes providers directly and never
converts a playbook declaration into execution authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .playbook_document import PlaybookDocument


@dataclass(frozen=True, slots=True)
class PlaybookInstruction:
    playbook_id: str
    version: str
    step_id: str
    step_type: str
    capability: str | None
    arguments: Mapping[str, Any]
    approval_classification: str | None
    approval_required: bool
    terminal: bool = False


class JsonPlaybookInterpreter:
    def __init__(self, document: PlaybookDocument) -> None:
        self.document = document
        self._steps = {
            str(item["id"]): item
            for item in document.payload["steps"]
        }

    def instruction(
        self,
        *,
        step_id: str | None = None,
        facts: Mapping[str, Any] | None = None,
    ) -> PlaybookInstruction:
        current = str(step_id or self.document.entry_step)
        step = self._steps.get(current)
        if step is None:
            raise KeyError("PLAYBOOK_STEP_NOT_FOUND")
        step_type = str(step["type"]).strip().casefold()

        if step_type == "decision":
            target = self._decision_target(step, facts or {})
            return self.instruction(step_id=target, facts=facts)

        return PlaybookInstruction(
            playbook_id=self.document.playbook_id,
            version=self.document.version,
            step_id=current,
            step_type=step_type,
            capability=(str(step.get("capability") or "").strip() or None),
            arguments=self._bind_arguments(step.get("arguments") or {}, facts or {}),
            approval_classification=(
                str(step.get("approval_classification") or "").strip() or None
            ),
            approval_required=step.get("approval_required") is True,
            terminal=step_type in {"complete", "escalate", "human_review"},
        )

    def next_step(self, step_id: str, *, facts: Mapping[str, Any] | None = None) -> str | None:
        step = self._steps.get(str(step_id))
        if step is None:
            raise KeyError("PLAYBOOK_STEP_NOT_FOUND")
        kind = str(step["type"]).strip().casefold()
        if kind in {"complete", "escalate", "human_review"}:
            return None
        if kind == "decision":
            return self._decision_target(step, facts or {})
        if kind == "wait":
            return str(step["resume"])
        if kind == "remediation":
            return str(step["verification_step"])
        return str(step["next"])

    @staticmethod
    def _bind_arguments(
        arguments: Mapping[str, Any], facts: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Resolve explicit fact references, never arbitrary expressions.

        Only the existing governed caller may supply trusted facts. This
        interpreter does not grant provider authority or execute steps.
        """
        def resolve(value: Any, depth: int = 0) -> Any:
            if depth > 8:
                raise ValueError("PLAYBOOK_ARGUMENT_NESTING_EXCEEDED")
            if isinstance(value, Mapping):
                if "$fact" in value:
                    if set(value) != {"$fact"}:
                        raise ValueError("PLAYBOOK_FACT_REFERENCE_INVALID")
                    key = value["$fact"]
                    if not isinstance(key, str) or not key or len(key) > 128:
                        raise ValueError("PLAYBOOK_FACT_REFERENCE_INVALID")
                    if key not in facts:
                        raise KeyError("PLAYBOOK_REQUIRED_FACT_MISSING")
                    return facts[key]
                return {str(key): resolve(item, depth + 1)
                        for key, item in value.items()}
            if isinstance(value, list):
                return [resolve(item, depth + 1) for item in value]
            return value

        return resolve(arguments)

    @staticmethod
    def _boolean_compatible(actual: Any, expected: Any) -> bool:
        """A JSON Boolean is not a numeric status, counter or approval ID.

        Python considers ``True == 1`` and ``False == 0``. JSON runbook
        predicates must not promote numeric provider evidence to Boolean
        health, identity, completion or Owner-approval assertions.
        """
        # The coercion risk is limited to JSON number/Boolean pairs. Keep
        # historical nonnumeric negative comparisons (e.g. False != "approved")
        # intact while forbidding int/float impersonation of a Boolean.
        return not ((type(actual) is bool and type(expected) in {int, float})
                    or (type(expected) is bool and type(actual) in {int, float}))

    @staticmethod
    def _decision_target(step: Mapping[str, Any], facts: Mapping[str, Any]) -> str:
        for branch in step["branches"]:
            condition = branch["when"]
            fact_name = str(condition["fact"])
            operator = str(condition["operator"]).casefold()
            present = fact_name in facts
            actual = facts.get(fact_name)
            expected = condition.get("value")
            # Missing facts are unknown, never evidence of a negative result.
            # Without this guard, ne/not_in/falsy could route absent identity,
            # approval, or health evidence into a privileged branch.
            if not present and operator != "exists":
                continue
            matched = False
            if operator in {"eq", "ne"}:
                if not JsonPlaybookInterpreter._boolean_compatible(actual, expected):
                    continue
                matched = (actual == expected) if operator == "eq" else (actual != expected)
            elif operator in {"in", "not_in"}:
                choices = expected or ()
                # A mixed Boolean/numeric membership test must also fail
                # closed for negative predicates; 'not in' is not proof.
                if any(not JsonPlaybookInterpreter._boolean_compatible(actual, item)
                       for item in choices):
                    continue
                matched = (actual in choices) if operator == "in" else (actual not in choices)
            elif operator == "exists":
                matched = present
            elif operator == "truthy":
                matched = bool(actual)
            elif operator == "falsy":
                matched = not bool(actual)
            if matched:
                return str(branch["next"])
        return str(step["default"])
