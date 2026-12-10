"""Non-mutating manual release review regressions for concurrent MSP work."""
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "manual_release_scope.py"
spec = importlib.util.spec_from_file_location("manual_release_scope", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(bare))
    root = tmp_path / "source"
    git(tmp_path, "clone", str(bare), str(root))
    git(root, "checkout", "-b", "main")
    git(root, "config", "user.name", "Isolated Reviewer")
    git(root, "config", "user.email", "reviewer@example.invalid")
    (root / "shared.py").write_text("baseline\n")
    (root / "config").mkdir()
    (root / "config/release-manager-policy.json").write_text(json.dumps({
        "protected_core_globs": ["tools/release_manager*.py", "tools/manual_release_scope.py",
                                 "config/release-manager-policy.json"]}))
    (root / "tools").mkdir()
    (root / "tools/manual_release_scope.py").write_bytes(SOURCE.read_bytes())
    git(root, "add", ".")
    git(root, "commit", "-m", "baseline")
    git(root, "push", "-u", "origin", "main")
    base = git(root, "rev-parse", "HEAD")
    (root / "shared.py").write_text("approved change\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "Fix one controlled issue (#101)")
    git(root, "push", "origin", "main")
    candidate = git(root, "rev-parse", "HEAD")
    return root, base, candidate, tmp_path


def reader(prs):
    return lambda unused: json.dumps(prs)


def test_single_selected_fix_is_ready_without_mutation(repo):
    root, base, candidate, _ = repo
    first = m.review(root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]))
    again = m.review(root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]))
    assert first["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
    assert first["deployment_authorized"] is False
    assert first["changed_files"] == ["shared.py"]
    assert first["scope_sha256"] == again["scope_sha256"]
    assert git(root, "status", "--porcelain") == ""


def test_any_extra_merged_fix_must_be_acknowledged(repo):
    root, base, candidate, _ = repo
    plan = m.review(root, "test/repo", base, candidate, pr_reader=reader([]))
    assert plan["status"] == "BLOCKED_SCOPE"
    assert plan["unreviewed_commit_shas"] == [candidate]


def test_dirty_concurrent_developer_worktree_is_preserved_and_blocks(repo):
    root, base, candidate, tmp = repo
    worktree = tmp / "dev-worktree"
    git(root, "worktree", "add", "-b", "feature/unfinished", str(worktree), candidate)
    original = b"UNFINISHED LOCAL WORK DO NOT TOUCH\n"
    (worktree / "shared.py").write_bytes(original)
    blocked = m.review(root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]))
    assert blocked["status"] == "BLOCKED_SCOPE"
    assert blocked["unreviewed_worktrees"] == [str(worktree)]
    assert (worktree / "shared.py").read_bytes() == original
    acknowledged = m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                            acknowledged_worktrees=[str(worktree)], pr_reader=reader([]))
    assert acknowledged["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
    assert (worktree / "shared.py").read_bytes() == original


def test_open_pull_request_overlap_requires_explicit_acknowledgement(repo):
    root, base, candidate, _ = repo
    prs = [{"number": 209, "headRefName": "fix/another-developer",
            "files": [{"path": "shared.py"}]}]
    blocked = m.review(root, "test/repo", base, candidate,
                       allowed_prs=[101], pr_reader=reader(prs))
    assert blocked["unreviewed_open_prs"] == [209]
    assert blocked["status"] == "BLOCKED_SCOPE"
    independent = m.review(root, "test/repo", base, candidate,
                           allowed_prs=[101], pr_reader=reader([]))
    assert blocked["scope_projection_sha256"] != independent["scope_projection_sha256"]
    assert blocked["scope_projection_authoritative"] is False
    approved = m.review(root, "test/repo", base, candidate,
                        allowed_prs=[101], acknowledged_prs=[209],
                        pr_reader=reader(prs))
    assert approved["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"


def test_protected_ancestor_remains_reviewable_without_bundling_newer_main(repo):
    root, base, candidate, _ = repo
    before = m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                      pr_reader=reader([]))
    (root / "another.py").write_text("not selected for release\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "Another change (#102)")
    git(root, "push", "origin", "main")
    tip = git(root, "rev-parse", "HEAD")
    after = m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                     pr_reader=reader([]))
    assert after["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
    assert after["deployment_authorized"] is False
    assert after["scope_sha256"] == before["scope_sha256"]
    assert after["scope_projection_sha256"] == before["scope_projection_sha256"]
    assert after["changed_files"] == ["shared.py"]
    assert git(root, "rev-parse", "HEAD") == tip
    assert git(root, "status", "--porcelain") == ""
    assert git(root, "ls-remote", "origin", "refs/heads/main").split()[0] == tip
    blocked = m.review(root, "test/repo", base, candidate, pr_reader=reader([]))
    assert blocked["status"] == "BLOCKED_SCOPE"
    assert blocked["unreviewed_commit_shas"] == [candidate]


def test_unmerged_side_branch_is_not_a_protected_ancestor(repo):
    root, base, candidate, _ = repo
    git(root, "checkout", "--detach", base)
    (root / "unmerged.py").write_text("unmerged\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "Unmerged local change (#103)")
    unmerged = git(root, "rev-parse", "HEAD")
    with pytest.raises(m.ScopeBlocked):
        m.review(root, "test/repo", base, unmerged, allowed_prs=[103],
                 pr_reader=reader([]))


def test_remote_history_removal_invalidates_protected_ancestor(repo):
    root, base, candidate, _ = repo
    git(root, "push", "--force", "origin", base + ":refs/heads/main")
    # A stale local remote-tracking ref must not conceal removal from origin.
    git(root, "update-ref", "refs/remotes/origin/main", candidate)
    with pytest.raises(m.ScopeBlocked):
        m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                 pr_reader=reader([]))


def test_unrelated_baseline_is_not_accepted(repo):
    root, base, candidate, _ = repo
    git(root, "checkout", "--detach", base)
    (root / "unrelated.py").write_text("unrelated\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "Different lineage")
    other = git(root, "rev-parse", "HEAD")
    with pytest.raises(m.ScopeBlocked):
        m.review(root, "test/repo", other, candidate, allowed_prs=[101],
                 pr_reader=reader([]))


@pytest.mark.parametrize("remote", ["", "not-a-sha refs/heads/main",
    "a" * 40 + " refs/heads/other",
    "a" * 40 + " refs/heads/main\n" + "b" * 40 + " refs/heads/main"])
def test_malformed_or_ambiguous_main_advertisement_fails_closed(repo, monkeypatch, remote):
    root, base, candidate, _ = repo
    original = m.command
    def read(args, cwd=None):
        if args[:3] == ["git", "ls-remote", "origin"]:
            return remote
        return original(args, cwd)
    monkeypatch.setattr(m, "command", read)
    with pytest.raises(m.ScopeBlocked):
        m.source_scope(root, base, candidate)


def test_missing_advertised_main_object_fails_without_fetch(repo, monkeypatch):
    root, base, candidate, _ = repo
    original = m.command
    def read(args, cwd=None):
        assert "fetch" not in args
        if args[:3] == ["git", "ls-remote", "origin"]:
            return "f" * 40 + " refs/heads/main"
        return original(args, cwd)
    monkeypatch.setattr(m, "command", read)
    with pytest.raises(m.ScopeBlocked):
        m.source_scope(root, base, candidate)


def test_unknown_or_false_acknowledgements_never_authorize_release(repo):
    root, base, candidate, _ = repo
    invalid = m.review(root, "test/repo", base, candidate,
                       allowed_prs=[101, 9999], pr_reader=reader([]))
    assert invalid["status"] == "BLOCKED_SCOPE"
    assert invalid["acknowledgments_valid"] is False


def test_truncated_pr_list_fails_closed_if_pagination_fails(repo, monkeypatch):
    prs = [{"number": 209, "headRefName": "large", "files": [
        {"path": "other.py"} for i in range(100)
    ]}]
    def fail(_args, cwd=None):
        raise m.ScopeBlocked("required read-only evidence incomplete")
    monkeypatch.setattr(m, "command", fail)
    with pytest.raises(m.ScopeBlocked, match="evidence"):
        m.open_pr_overlaps("test/repo", {"shared.py"}, reader=reader(prs))


def test_paged_pr_file_list_detects_overlap(repo, monkeypatch):
    prs = [{"number": 209, "headRefName": "large", "files": [
        {"path": "other.py"} for i in range(100)
    ]}]
    paged = [[{"filename": "other.py"} for i in range(100)],
             [{"filename": "shared.py"}]]
    monkeypatch.setattr(m, "command", lambda _args, cwd=None: json.dumps(paged))
    items, count = m.open_pr_overlaps("test/repo", {"shared.py"}, reader=reader(prs))
    assert count == 1
    assert items[0]["changed_files"] == ["shared.py"]


def test_all_1020_registered_worktrees_including_last_dirty_overlap_are_checked(
    tmp_path, monkeypatch,
):
    """Real host has >1,000 worktrees; don't silently skip later developers."""
    count = 1020
    paths = [tmp_path / f"reviewed-{i:04d}" for i in range(count)]
    for path in paths:
        path.mkdir()
    target = paths[-1]
    inspected = []

    def fake_command(args, cwd=None):
        if args[:3] == ["git", "worktree", "list"]:
            return "\n\n".join(f"worktree {p}" for p in paths)
        assert args[:3] == ["git", "status", "--porcelain=v1"]
        inspected.append(cwd)
        assert args[-1] == "shared.py"
        return " M shared.py\n" if cwd == target else ""

    monkeypatch.setattr(m, "command", fake_command)
    overlaps, n, stale, registered = m.dirty_worktrees(tmp_path, {"shared.py"})
    assert n == count and registered == count and stale == []
    assert len(inspected) == count
    assert len(set(inspected)) == count
    assert overlaps == [{
        "path": str(target),
        "changed_files": ["shared.py"],
    }]


def test_more_than_2000_registered_worktrees_still_fails_closed(monkeypatch, tmp_path):
    paths = [tmp_path / f"registry-{i:05d}" for i in range(2001)]
    def fake_command(args, cwd=None):
        assert args[:3] == ["git", "worktree", "list"]
        return "\n\n".join(f"worktree {p}" for p in paths)
    monkeypatch.setattr(m, "command", fake_command)
    with pytest.raises(m.ScopeBlocked, match="incomplete registered worktree set"):
        m.dirty_worktrees(tmp_path, {"shared.py"})


def test_missing_registered_worktree_still_refuses_scope_review(monkeypatch, tmp_path):
    paths = [tmp_path / f"present-{i}" for i in range(3)]
    for path in paths[:2]:
        path.mkdir()
    def fake_command(args, cwd=None):
        if args[:3] == ["git", "worktree", "list"]:
            return "\n\n".join(f"worktree {p}" for p in paths)
        return ""
    monkeypatch.setattr(m, "command", fake_command)
    with pytest.raises(m.ScopeBlocked, match="worktree unavailable"):
        m.dirty_worktrees(tmp_path, {"shared.py"})



def test_verified_stale_git_registrations_skipped_without_modifying_worktrees(
    tmp_path, monkeypatch,
):
    existing = [tmp_path / f"present-{i}" for i in range(1020)]
    stale = [tmp_path / f"missing-{i}" for i in range(26)]
    for path in existing:
        path.mkdir()
    inspected = []
    parts = [f"worktree {p}\nHEAD {'a' * 40}" for p in existing]
    parts += [
        f"worktree {p}\nHEAD {'a' * 40}\nprunable gitdir file points to non-existent location"
        for p in stale
    ]
    def fake_command(args, cwd=None):
        if args[:3] == ["git", "worktree", "list"]:
            return "\n\n".join(parts)
        assert args[:3] == ["git", "status", "--porcelain=v1"]
        inspected.append(cwd)
        return " M shared.py\n" if cwd == existing[-1] else ""
    monkeypatch.setattr(m, "command", fake_command)
    overlaps, checked, ignored, registered = m.dirty_worktrees(tmp_path, {"shared.py"})
    assert checked == 1020 and registered == 1046
    assert len(inspected) == 1020 and set(inspected) == set(existing)
    assert set(ignored) == {str(p) for p in stale}
    assert overlaps == [{"path": str(existing[-1]), "changed_files": ["shared.py"]}]
    assert all(x.is_dir() for x in existing)
    assert all(not x.exists() for x in stale)


def test_prunable_marker_cannot_hide_a_real_worktree(tmp_path, monkeypatch):
    present = tmp_path / "still-present"
    present.mkdir()
    monkeypatch.setattr(
        m, "command",
        lambda args, cwd=None: (
            f"worktree {present}\nHEAD {'a' * 40}\nprunable gitdir file points to non-existent location"
        ),
    )
    with pytest.raises(m.ScopeBlocked, match="marked prunable while present"):
        m.dirty_worktrees(tmp_path, {"shared.py"})


def test_unverified_absent_git_registration_is_never_silently_skipped(tmp_path, monkeypatch):
    missing = tmp_path / "missing-unverified"
    monkeypatch.setattr(m, "command", lambda args, cwd=None: f"worktree {missing}")
    with pytest.raises(m.ScopeBlocked, match="worktree unavailable"):
        m.dirty_worktrees(tmp_path, {"shared.py"})


def test_scope_digest_includes_verified_missing_git_registry_evidence(tmp_path, monkeypatch):
    """Cannot reuse a release receipt after the Git worktree inventory changes."""
    sha = "a" * 40
    commits = [{"sha": sha, "subject": "Reviewed feature (#101)", "prs": [101]}]
    monkeypatch.setattr(m, "source_scope", lambda *_: (commits, ["shared.py"]))
    monkeypatch.setattr(m, "open_pr_overlaps", lambda *_args, **_kwargs: ([], 0))
    monkeypatch.setattr(
        m, "dirty_worktrees",
        lambda *_: ([], 1020, ["/tmp/stale-Git-entry"], 1046),
    )
    initial = m.review(
        tmp_path, "test/repo", "1" * 40, "2" * 40,
        allowed_prs=[101], pr_reader=reader([]),
    )
    assert initial["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
    assert initial["registered_worktrees"] == 1046
    assert initial["worktrees_inspected"] == 1020
    assert initial["git_verified_stale_registrations"] == ["/tmp/stale-Git-entry"]
    monkeypatch.setattr(
        m, "dirty_worktrees",
        lambda *_: ([], 1020, ["/tmp/a-different-stale-Git-entry"], 1046),
    )
    changed = m.review(
        tmp_path, "test/repo", "1" * 40, "2" * 40,
        allowed_prs=[101], pr_reader=reader([]),
    )
    assert changed["scope_sha256"] != initial["scope_sha256"]
    assert changed["scope_projection_sha256"] == initial["scope_projection_sha256"]
    assert changed["scope_projection_authoritative"] is False


def test_exact_clean_native_release_worktree_does_not_invalidate_manual_review(
    repo, monkeypatch,
):
    """Regression: runner created its own detached worktree before final scope gate."""
    root, base, candidate, tmp = repo
    native_root = tmp / "private-release-manager" / "worktrees"
    native_root.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(m, "INTERNAL_RELEASE_WORKTREE_ROOT", native_root)
    original = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    internal = native_root / (candidate + "-" + "a" * 12)
    git(root, "worktree", "add", "--detach", str(internal), candidate)
    reviewed = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    assert reviewed["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
    assert reviewed["scope_sha256"] == original["scope_sha256"]
    assert reviewed["registered_worktrees"] == original["registered_worktrees"]
    assert reviewed["worktrees_inspected"] == original["worktrees_inspected"]
    assert git(internal, "rev-parse", "HEAD") == candidate


def test_native_release_worktree_with_any_uncommitted_change_fails_closed(
    repo, monkeypatch,
):
    root, base, candidate, tmp = repo
    native_root = tmp / "private-release-manager" / "worktrees"
    native_root.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(m, "INTERNAL_RELEASE_WORKTREE_ROOT", native_root)
    internal = native_root / (candidate + "-" + "b" * 12)
    git(root, "worktree", "add", "--detach", str(internal), candidate)
    # Even an unrelated untracked file must not hide behind the exception.
    (internal / "unrelated-private-note.txt").write_text("DO NOT DISCARD\n")
    with pytest.raises(m.ScopeBlocked, match="native release worktree has local modifications"):
        m.review(
            root, "test/repo", base, candidate, allowed_prs=[101],
            pr_reader=reader([]),
        )
    assert (internal / "unrelated-private-note.txt").read_text() == "DO NOT DISCARD\n"


def test_native_release_worktree_path_cannot_hide_wrong_sha_or_branch(
    repo, monkeypatch,
):
    root, base, candidate, tmp = repo
    native_root = tmp / "private-release-manager" / "worktrees"
    native_root.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(m, "INTERNAL_RELEASE_WORKTREE_ROOT", native_root)
    internal = native_root / (candidate + "-" + "c" * 12)
    git(root, "worktree", "add", "--detach", str(internal), base)
    with pytest.raises(m.ScopeBlocked, match="not detached at reviewed SHA"):
        m.review(
            root, "test/repo", base, candidate, allowed_prs=[101],
            pr_reader=reader([]),
        )


def test_unrelated_clean_developer_worktree_still_changes_scope_digest(
    repo, monkeypatch,
):
    root, base, candidate, tmp = repo
    native_root = tmp / "private-release-manager" / "worktrees"
    native_root.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(m, "INTERNAL_RELEASE_WORKTREE_ROOT", native_root)
    prior = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    developer = tmp / "unrelated-developer-worktree"
    git(root, "worktree", "add", "-b", "feature/new-developer", str(developer), candidate)
    after = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    assert after["scope_sha256"] != prior["scope_sha256"]
    assert after["registered_worktrees"] == prior["registered_worktrees"] + 1
    assert after["worktrees_inspected"] == prior["worktrees_inspected"] + 1
    assert after["scope_projection_sha256"] == prior["scope_projection_sha256"]
    assert after["scope_projection_authoritative"] is False
    assert after["deployment_authorized"] is False
    (developer / "unrelated.py").write_text("independent local work\n")
    unrelated = m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                         pr_reader=reader([]))
    assert unrelated["scope_projection_sha256"] == prior["scope_projection_sha256"]
    (developer / "shared.py").write_text("overlapping local work\n")
    overlap = m.review(root, "test/repo", base, candidate, allowed_prs=[101],
                       pr_reader=reader([]))
    assert overlap["status"] == "BLOCKED_SCOPE"
    assert overlap["scope_projection_sha256"] != prior["scope_projection_sha256"]
    assert overlap["deployment_authorized"] is False
    assert (developer / "unrelated.py").read_text() == "independent local work\n"
    assert (developer / "shared.py").read_text() == "overlapping local work\n"


def test_prunable_missing_native_exact_sha_worktree_does_not_invalidate_review(
    repo, monkeypatch,
):
    """A failed pre-mutation native attempt may leave a Git registry entry."""
    import shutil
    root, base, candidate, tmp = repo
    native_root = tmp / "private-release-manager" / "worktrees"
    native_root.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(m, "INTERNAL_RELEASE_WORKTREE_ROOT", native_root)
    original = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    internal = native_root / (candidate + "-" + "d" * 12)
    git(root, "worktree", "add", "--detach", str(internal), candidate)
    shutil.rmtree(internal)
    assert not internal.exists()
    raw = git(root, "worktree", "list", "--porcelain")
    assert "prunable gitdir file points to non-existent location" in raw
    following = m.review(
        root, "test/repo", base, candidate, allowed_prs=[101], pr_reader=reader([]),
    )
    assert following["scope_sha256"] == original["scope_sha256"]
    assert following["registered_worktrees"] == original["registered_worktrees"]
    # The orphaned registry evidence remains intact and can be audited in Git.
    assert "worktree " + str(internal) in git(root, "worktree", "list", "--porcelain")


def test_newer_candidate_path_change_blocks_even_when_reverted(repo):
    root, base, candidate, _ = repo
    (root / "shared.py").write_text("newer edit\n")
    git(root, "commit", "-am", "Conflicting edit (#102)")
    (root / "shared.py").write_text("approved change\n")
    git(root, "commit", "-am", "Revert conflicting edit (#103)")
    git(root, "push", "origin", "main")
    with pytest.raises(m.ScopeBlocked, match="pinned scope or controls"):
        m.source_scope(root, base, candidate)


def test_newer_protected_control_change_blocks_pinned_release(repo):
    root, base, candidate, _ = repo
    (root / "tools/release_manager_new.py").write_text("new protected control\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "New release control (#102)")
    git(root, "push", "origin", "main")
    with pytest.raises(m.ScopeBlocked, match="pinned scope or controls"):
        m.source_scope(root, base, candidate)


def test_root_review_port_preserves_all_original_controls_and_extra_closure(repo):
    root,base,candidate,_=repo
    seen=[]
    def read(argv,cwd=None):
        assert cwd==root and argv[0]=="git"
        seen.append(argv)
        return git(root,*argv[1:])
    extra=("tools/native_approval_anchor.py",)
    (root/"independent.txt").write_text("independent\n")
    git(root,"add",".")
    git(root,"commit","-m","Independent work")
    tip=git(root,"rev-parse","HEAD")
    m.verify_pinned_candidate_against_main(root,base,candidate,tip,
        read_command=read,additional_protected_paths=extra)
    assert any(a[1]=="log" for a in seen)
    (root/"tools/native_approval_anchor.py").write_text("changed dependency\n")
    git(root,"add",".")
    git(root,"commit","-m","Change protected dependency")
    git(root,"rm","tools/native_approval_anchor.py")
    git(root,"commit","-m","Revert dependency")
    with pytest.raises(m.ScopeBlocked,match="native_approval_anchor"):
        m.verify_pinned_candidate_against_main(root,base,candidate,
            git(root,"rev-parse","HEAD"),read_command=read,additional_protected_paths=extra)


def test_protected_change_introduced_only_in_merge_is_not_hidden(repo):
    root,base,candidate,_=repo
    git(root,"checkout","-b","feature/unrelated")
    (root/"unrelated.txt").write_text("unrelated work\n")
    git(root,"add",".")
    git(root,"commit","-m","Unrelated feature")
    git(root,"checkout","main")
    git(root,"merge","--no-ff","--no-commit","feature/unrelated")
    (root/"tools/release_manager_guard.py").write_text("merge-only control change\n")
    git(root,"add",".")
    git(root,"commit","-m","Merge with protected control delta")
    with pytest.raises(m.ScopeBlocked,match="release_manager_guard"):
        m.verify_pinned_candidate_against_main(root,base,candidate,git(root,"rev-parse","HEAD"))


def test_reviewed_candidate_imported_as_second_merge_parent_is_not_new_change(repo):
    root,base,candidate,_=repo
    git(root,"checkout","-b","docs/reviewed-import",base)
    (root/"README.md").write_text("documentation only\n")
    git(root,"add",".");git(root,"commit","-m","Documentation")
    git(root,"merge","--no-ff","-m","Merge reviewed main into docs",candidate)
    imported=git(root,"rev-parse","HEAD")
    assert git(root,"rev-parse",imported+"^2")==candidate
    git(root,"checkout","main")
    git(root,"merge","--no-ff","-m","Merge documentation","docs/reviewed-import")
    head=git(root,"rev-parse","HEAD")
    assert git(root,"diff","--name-only",candidate,head)=="README.md"
    m.verify_pinned_candidate_against_main(root,base,candidate,head)
    assert git(root,"status","--porcelain")==""


def test_protected_side_branch_edit_and_revert_remain_visible_after_merge(repo):
    root,base,candidate,_=repo
    git(root,"checkout","-b","feature/protected-revert")
    (root/"shared.py").write_text("unreviewed protected edit\n")
    git(root,"commit","-am","Protected edit")
    (root/"shared.py").write_text("approved change\n")
    git(root,"commit","-am","Revert protected edit")
    git(root,"checkout","main")
    git(root,"merge","--no-ff","-m","Merge reverted branch","feature/protected-revert")
    head=git(root,"rev-parse","HEAD")
    assert git(root,"diff","--name-only",candidate,head)==""
    with pytest.raises(m.ScopeBlocked,match="shared.py"):
        m.verify_pinned_candidate_against_main(root,base,candidate,head)


def test_merge_only_rollback_then_restore_is_not_hidden_by_combined_or_net_diff(repo):
    root,base,candidate,_=repo
    git(root,"checkout","-b","docs/old-parent",base)
    (root/"README.md").write_text("docs branch\n")
    git(root,"add",".");git(root,"commit","-m","Docs from older source")
    git(root,"merge","--no-ff","--no-commit",candidate)
    (root/"shared.py").write_text("baseline\n")
    git(root,"commit","-am","Merge selects old parent protected bytes")
    rollback_merge=git(root,"rev-parse","HEAD")
    git(root,"checkout","-b","docs/restore-parent",candidate)
    (root/"guide.md").write_text("independent documentation\n")
    git(root,"add",".");git(root,"commit","-m","Reviewed parent documentation")
    git(root,"checkout","docs/old-parent")
    git(root,"merge","--no-ff","--no-commit","docs/restore-parent")
    (root/"shared.py").write_text("approved change\n")
    git(root,"commit","-am","Merge restores reviewed parent protected bytes")
    head=git(root,"rev-parse","HEAD")
    assert git(root,"diff","--name-only",candidate,head,"--","shared.py")==""
    assert "shared.py" not in git(root,"log","--format=","--name-only","--full-history",
        "--diff-merges=combined",candidate+".."+head).splitlines()
    assert git(root,"rev-parse",rollback_merge+"^2")==candidate
    with pytest.raises(m.ScopeBlocked,match="shared.py"):
        m.verify_pinned_candidate_against_main(root,base,candidate,head)
