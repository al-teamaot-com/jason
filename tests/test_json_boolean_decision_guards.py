"""Global JSON decision safety: numeric evidence never impersonates a Boolean.

This is a generic interpreter gate, not an individual playbook or execution path.
"""
from pathlib import Path
import json

import pytest

from implementation.autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter


def decision(operator, expected, actual, fact="promotion_verified"):
    step = {
        "branches": [{"when": {"fact": fact, "operator": operator,
                                "value": expected}, "next": "approved_action"}],
        "default": "human_review",
    }
    return JsonPlaybookInterpreter._decision_target(step, {fact: actual})


@pytest.mark.parametrize("operator,expected,actual", [
    ("eq", True, 1), ("eq", False, 0),
    ("eq", True, 1.0), ("eq", False, 0.0),
    ("eq", 1, True), ("eq", 0, False),
    ("ne", True, 0), ("ne", False, 1),
    ("ne", True, 0.0), ("ne", False, 1.0),
    ("ne", 0, True), ("ne", 1, False),
    ("in", [True], 1), ("in", [False], 0),
    ("in", [True], 1.0), ("in", [False], 0.0),
    ("in", [1], True), ("in", [0], False),
    ("not_in", [True], 0), ("not_in", [False], 1),
    ("not_in", [True], 0.0), ("not_in", [False], 1.0),
    ("not_in", [0], True), ("not_in", [1], False),
])
def test_numeric_boolean_type_confusion_never_selects_action(operator, expected, actual):
    assert decision(operator, expected, actual) == "human_review"


@pytest.mark.parametrize("operator,expected,actual", [
    ("eq", True, True), ("eq", False, False),
    ("eq", 1, 1), ("eq", 0, 0),
    ("ne", True, False), ("ne", 0, 1),
    ("in", [True], True), ("in", [1], 1),
    ("not_in", [True], False), ("not_in", [1], 0),
])
def test_valid_exact_typed_conditions_preserve_existing_behavior(operator, expected, actual):
    assert decision(operator, expected, actual) == "approved_action"


def test_all_current_json_candidates_reject_numeric_evidence_for_boolean_gate():
    root = Path(__file__).resolve().parents[1]
    candidate_dir = root / "docs/playbooks/json/migration/candidates"
    candidates = tuple(candidate_dir.glob("*.json"))
    assert len(candidates) >= 19
    verified = 0
    for path in candidates:
        obj = json.loads(path.read_text())
        for step in obj["steps"]:
            if step["type"] != "decision":
                continue
            for branch in step["branches"]:
                condition = branch["when"]
                if condition["operator"] != "eq" or type(condition.get("value")) is not bool:
                    continue
                fact = condition["fact"]
                # Do not reject an intentionally numeric branch for the same
                # field when the graph explicitly declares a numeric option.
                if any(other["when"]["fact"] == fact
                       and type(other["when"].get("value")) is int
                       for other in step["branches"]):
                    continue
                expected = JsonPlaybookInterpreter._decision_target(step, {})
                result = JsonPlaybookInterpreter._decision_target(step, {
                    fact: int(condition["value"]),
                })
                assert result == expected, (path.name, step["id"], fact)
                verified += 1
    assert verified >= 100


def test_historical_nonnumeric_negative_comparison_remains_compatible():
    assert decision("ne", "approved", False) == "approved_action"
    assert decision("not_in", ["approved"], False) == "approved_action"
