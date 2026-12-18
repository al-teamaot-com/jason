"""Catalog-only controller admission through the EXISTING signed Root transaction.

All I/O is substituted; these tests neither grant approval nor use Root.
"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest

from tools import scoped_backport_controller_upgrade_root as native
from tools import pmv4_objective_controller_upgrade as binding
from tools.scoped_backport_release import ScopedBackportDenied

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = "a" * 40
ROLLBACK = native.CATALOG_ROLLBACK_SHA


def _known_bytes():
    original = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", ROLLBACK + ":" + native.SOURCE])
    image = (ROOT / native.CATALOG_IMAGE).read_bytes()
    assert sha256(original).hexdigest() == native.CATALOG_BEFORE_SHA256
    assert sha256(image).hexdigest() == native.CATALOG_AFTER_SHA256
    assert b"FINANCE_LORI_PROFILE" not in image
    assert b"IT_GLUE_WRITE_PROFILE" not in image
    assert b"JASON_AUTOTASK_CATALOG_AUTH_MODE" in image
    assert b"CATALOG_IDENTITY_PROFILE" in image
    return original, image


def _policy(before):
    policy = dict.fromkeys(native.upgrade.REUSABLE_POLICY_FIELDS)
    policy.update(
        schema_version="3.0", per_release_review_required=True,
        file_sha256={"host": sha256(before).hexdigest(), "peer": "preserve"},
    )
    return json.dumps(policy, sort_keys=True).encode()


def _fake_git(monkeypatch, original, image, *, mode="100644", has_blob=True, tamper=None):
    seen = []
    def fake(*args):
        seen.append(args)
        if args[:1] == ("ls-tree",):
            rev = args[1]
            assert args[2:] == ("--", native.CATALOG_IMAGE)
            if not has_blob:
                return b""
            return (f"{mode} blob {'1'*40}\t{native.CATALOG_IMAGE}\n").encode()
        if args == ("show", CANDIDATE + ":" + native.CATALOG_IMAGE):
            return image if tamper is None else tamper
        if args == ("show", ROLLBACK + ":" + native.CATALOG_IMAGE):
            return image if tamper is None else tamper
        if args == ("show", ROLLBACK + ":" + native.SOURCE):
            return original
        if args == ("show", CANDIDATE + ":" + native.SOURCE):
            return b"unrelated full main controller, NOT catalog-only image"
        raise AssertionError(args)
    monkeypatch.setattr(native, "git", fake)
    return seen


def test_exact_catalog_git_image_and_before_fingerprint_are_pinned():
    before, image = _known_bytes()
    assert before != image
    # Exact clean append-only controller delta; unrelated controller behavior
    # cannot disappear to make the catalog admission pass.
    import difflib
    matcher = difflib.SequenceMatcher(None, before.splitlines(True), image.splitlines(True), autojunk=False)
    assert all(op == "equal" or op == "insert"
               for op, _, _, _, _ in matcher.get_opcodes())
    assert len(image.splitlines()) - len(before.splitlines()) == 82


def test_catalog_image_selected_in_existing_two_file_plan(monkeypatch):
    before, image = _known_bytes()
    seen = _fake_git(monkeypatch, before, image)
    monkeypatch.setattr(native.live, "exact_file", lambda path, **kw:
                        before if path == native.live.INSTALLED else _policy(before))
    monkeypatch.setattr(native.live, "verify_installed_policy", lambda: None)
    plan = native.make_plan(CANDIDATE, ROLLBACK)
    assert len(plan.files) == 2
    assert plan.files[0].before == before and plan.files[0].after == image
    assert plan.files[1].path == native.upgrade.POLICY
    old, new = map(json.loads, (plan.files[1].before, plan.files[1].after))
    assert new == dict(old, file_sha256={**old["file_sha256"], "host": sha256(image).hexdigest()})
    assert ("show", CANDIDATE + ":" + native.SOURCE) not in seen
    scope = dict(plan.scope(), installer_sha="b" * 40, reviewed_sha=CANDIDATE,
                 prior_release_id="release-5117cf9c61035df7", release_policy_sha256="e" * 64)
    profile = binding.profile_for(scope, "f" * 64)
    assert "catalog-only" in profile.title.lower() if hasattr(profile, "title") else \
           "catalog-only" in str(profile.material()).lower()
    step = profile.expected_steps()[0]
    assert step["capability_name"] == binding.CAPABILITY
    assert step["capability_version"] == binding.VERSION
    assert step["arguments"]["scope_sha256"] == native.digest(scope)


@pytest.mark.parametrize("mode", ["120000", "100755", "160000"])
def test_nonregular_catalog_git_tree_denied(monkeypatch, mode):
    before, image = _known_bytes()
    _fake_git(monkeypatch, before, image, mode=mode)
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IMAGE_TREE"):
        native.catalog_controller_image(CANDIDATE)


def test_tampered_catalog_source_denied_not_fallback(monkeypatch):
    before, image = _known_bytes()
    seen = _fake_git(monkeypatch, before, image, tamper=image+b"FINANCE")
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IMAGE_CHANGED"):
        native.catalog_source_images(CANDIDATE, ROLLBACK, before)
    assert ("show", CANDIDATE+":"+native.SOURCE) not in seen


def test_catalog_image_wrong_rollback_denied(monkeypatch):
    before, image = _known_bytes()
    _fake_git(monkeypatch, before, image)
    with pytest.raises(ScopedBackportDenied, match="CATALOG_ROLLBACK"):
        native.catalog_source_images(CANDIDATE, "f"*40, before)


def test_prior_catalog_release_can_roll_back_without_unrelated_source(monkeypatch):
    before, image = _known_bytes()
    seen = _fake_git(monkeypatch, before, image)
    changed, rollback = native.catalog_source_images(CANDIDATE, ROLLBACK, image)
    assert rollback == image
    assert changed == b"unrelated full main controller, NOT catalog-only image"
    assert ("show", ROLLBACK + ":" + native.SOURCE) not in seen


def test_historical_generic_source_path_unchanged(monkeypatch):
    before, image = _known_bytes()
    _fake_git(monkeypatch, before, image, has_blob=False)
    current, prior = native.catalog_source_images(CANDIDATE, ROLLBACK, before)
    assert prior == before
    assert current == b"unrelated full main controller, NOT catalog-only image"


def test_catalog_approval_denies_wrong_signed_scope():
    before, image = _known_bytes()
    scope = {
        "action": native.upgrade.ACTION,
        "candidate_sha": CANDIDATE,
        "rollback_sha": ROLLBACK,
        "files": [
            {"path": str(native.upgrade.INSTALLED), "mode": "0444",
             "before_sha256": sha256(before).hexdigest(),
             "after_sha256": sha256(image).hexdigest()},
            {"path": str(native.upgrade.POLICY), "mode": "0600",
             "before_sha256": "1"*64, "after_sha256": "2"*64}],
        "installer_sha": "b"*40, "reviewed_sha": CANDIDATE,
        "prior_release_id": "release-5117cf9c61035df7",
        "release_policy_sha256": "e"*64,
    }
    assert binding._catalog_only_scope(scope) is True
    for delta in [
        {"rollback_sha": "9"*40},
        {"prior_release_id": "release-unknown"},
        {"files": [dict(scope["files"][0], before_sha256="9"*64), scope["files"][1]]},
    ]:
        bad = dict(scope, **delta)
        with pytest.raises(PermissionError, match="CATALOG_ONLY_CONTROLLER_SCOPE"):
            binding.profile_for(bad, "f"*64)


def test_source_history_rejection_preserves_old_source_and_ci_checks(monkeypatch):
    installer, reviewed, candidate, rollback, main = ("a"*40, "b"*40, "c"*40, "d"*40, "e"*40)
    calls=[]
    def fake(*args):
        calls.append(args)
        if args == ("remote", "get-url", "origin"):
            return b"https://github.com/al-teamaot-com/jason.git\n"
        if args == ("ls-remote", "origin", "refs/heads/main"):
            return (main+" refs/heads/main\n").encode()
        if args[0] == "merge-base":
            return b""
        if args[0] == "rev-parse":
            return b"same-reviewed-tree\n"
        if args[0] == "log":
            return b"tamper\n" if native.CATALOG_IMAGE in args else b""
        if args[0] == "ls-tree":
            return (f"100644 blob {'1'*40}\t{native.CATALOG_IMAGE}\n").encode()
        if args == ("show", candidate+":"+native.CATALOG_IMAGE):
            return _known_bytes()[1]
        if args[0] == "show":
            return b"pinned installer"
        raise AssertionError(args)
    monkeypatch.setattr(native, "git", fake)
    monkeypatch.setattr(native.live, "trusted_directory", lambda _:None)
    monkeypatch.setattr(native.live, "trusted_bytes", lambda _:b"pinned installer")
    monkeypatch.setattr(native, "require_ci_green", lambda _:pytest.fail("CI may not approve tampered artifact"))
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IMAGE_HISTORY_CHANGED"):
        native.verified_teams_source(installer, reviewed, candidate, rollback)
    assert ("merge-base", "--is-ancestor", candidate, main) in calls
    assert ("merge-base", "--is-ancestor", installer, main) in calls
