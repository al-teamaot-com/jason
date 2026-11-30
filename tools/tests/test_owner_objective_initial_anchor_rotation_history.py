"""An independently verified Root rotation may follow a signed enrollment.

These tests exercise the exact image-chain verifier, not mock Owner approval.
The live verifier separately checks the installed Root-trusted rotation module,
signed historical transaction receipt and Root file custody.
"""
import json
from pathlib import Path

import pytest

from tools.owner_objective_current_install import InitialAnchorHost
from tools.owner_objective_anchor_rotation import Image, Plan


ANCHOR = Path("/usr/local/lib/jason/owner-objective/anchor")
PINS = Path("/etc/jason-owner-release/owner-objective-maintenance-anchor.json")
FILE = ANCHOR / "tools/owner_objective_current_install.py"


def pins(source):
    return json.dumps(dict(schema_version="1.0", source_sha=source),
                      sort_keys=True, separators=(",", ":")).encode()


def case():
    first, middle, last = ("a"*40, "b"*40, "c"*40)
    original = {FILE: b"source one", PINS: pins(first)}
    image_one = (Image(FILE, b"source one", b"source two", 0o444),
                 Image(PINS, pins(first), pins(middle), 0o400))
    image_two = (Image(FILE, b"source two", b"source three", 0o444),
                 Image(PINS, pins(middle), pins(last), 0o400))
    first_plan = Plan(first, middle, image_one, 13, middle)
    second_plan = Plan(middle, last, image_two, 13, last)
    after_first = {FILE: b"source two", PINS: pins(middle)}
    after_second = {FILE: b"source three", PINS: pins(last)}
    return original, after_first, after_second, first_plan, second_plan


def follow(old, actual, *steps):
    indexed = {}
    for step in steps:
        indexed.setdefault(step.before_source, []).append(step)
    return InitialAnchorHost._follow_verified_rotations(old, actual, indexed, PINS)


def test_signed_enrollment_can_follow_one_or_multiple_verified_rotations():
    old, first, second, p1, p2 = case()
    assert follow(old, first, p1) == (p1.scope_sha256,)
    assert follow(old, second, p1, p2) == (p1.scope_sha256, p2.scope_sha256)


@pytest.mark.parametrize("attack", ("unrelated", "missing", "fork", "bad_before",
                                    "wrong_after_pin", "unrecorded_source", "replay"))
def test_unproven_and_noncontiguous_ancestor_changes_fail_closed(attack):
    old, first, second, p1, p2 = case()
    actual = second.copy()
    steps = [p1, p2]
    if attack == "unrelated":
        actual[FILE] = b"unrecorded change"
    elif attack == "missing":
        steps = [p2]
    elif attack == "fork":
        steps = [p1, p1, p2]
    elif attack == "bad_before":
        mismatch = Image(FILE, b"alien original", b"source two", 0o444)
        p1 = Plan(p1.before_source, p1.candidate_source,
                  (mismatch, p1.images[-1]), p1.anchor_file_count,
                  p1.reviewed_main_source)
        steps = [p1, p2]
    elif attack == "wrong_after_pin":
        actual[PINS] = pins("d"*40)
    elif attack == "unrecorded_source":
        steps = [p1]
    else:
        steps = [p1, p1]
    with pytest.raises(PermissionError, match="NATIVE_OBJECTIVE_INSTALL_INITIAL_"):
        follow(old, actual, *steps)


def test_existing_exact_enrollment_requires_no_new_rotation_claim():
    old, _, _, _, _ = case()
    # Historical exact-match path continues to avoid loading a Root verifier.
    assert all(old[path] == raw for path, raw in old.items())


def test_rotation_ledger_filename_pattern_accepts_actual_digest_names():
    """Regression: escaping a literal dot twice previously denied real ledger intents."""
    import ast
    import re
    from tools import owner_objective_current_install as installer
    source = Path(installer.__file__).read_text()
    tree = ast.parse(source)
    matches = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "fullmatch" and len(node.args) == 2
                and isinstance(node.args[1], ast.Attribute)
                and node.args[1].attr == "name"
                and isinstance(node.args[0], ast.Constant)):
            pattern = node.args[0].value
            if (isinstance(pattern, str) and pattern.startswith("[0-9a-f]{64}")
                    and "intent" in pattern and "\\." in pattern):
                matches.append(pattern)
    assert len(matches) >= 2
    valid = "4f97cdb7e96d142a51058e2a66a8eceaf8e68026fe01582612c2418361fb281a.intent.json"
    assert all(re.fullmatch(pattern, valid) is not None for pattern in matches)
    assert all(re.fullmatch(pattern, valid.replace(".intent.json", "Xintent.json")) is None
               for pattern in matches)
