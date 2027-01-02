"""Exact existing controller maintenance, with disposable file/provider ports."""
import ast
import base64
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace

import pytest

from tools import scoped_backport_controller_upgrade as upgrade
from tools import scoped_backport_controller_upgrade_root as native
from tools import scoped_backport_coordinated_host as host
from tools import scoped_backport_four_unit_drift_reconcile as atomic
from tools import pmv4_objective_controller_upgrade as binding


def dependency_plan(*, existing_dependencies=False):
    installed = {key: (b"prior-" + key.encode()) if key not in upgrade.DEPENDENCY_SOURCES
                 or existing_dependencies else None for key in upgrade.CLOSURE_SOURCES}
    candidate = {key: b"candidate-" + key.encode() for key in upgrade.CLOSURE_SOURCES}
    policy = {"schema_version": "3.0", "source_sha": "d"*40,
        "native_reader_migration_receipt_sha256": "e"*64,
        "allowed_targets": list(host.co.TARGET_ORDER), "per_release_review_required": True,
        "file_sha256": {key: "f"*64 for key in host.FILES}}
    policy["file_sha256"].update({key: sha256(raw).hexdigest()
                                for key, raw in installed.items() if raw is not None})
    return upgrade.plan_dependency_upgrade("a"*40, "b"*40, installed,
        {key: raw for key, raw in installed.items() if raw is not None}, candidate,
        (json.dumps(policy, indent=2)+"\n").encode())


def scope_for(plan):
    return dict(plan.scope(), installer_sha="c"*40, reviewed_sha="a"*40,
                prior_release_id="release-"+"9"*16, release_policy_sha256="8"*64)


def git_for_plan(plan):
    by_name = {name: file for name, file in zip(upgrade.CLOSURE_SOURCES.values(), plan.files)}
    def read(*args):
        assert args[0] == "show"
        revision, name = args[1].split(":", 1)
        file = by_name[name]
        if revision == plan.candidate_sha:
            return file.after
        assert revision == plan.rollback_sha and file.before is not None
        return file.before
    return read


def test_fixed_closure_changes_only_disclosed_executable_pins_and_retains_policy():
    plan = dependency_plan()
    before, after = map(json.loads, (plan.files[-1].before, plan.files[-1].after))
    assert {k: v for k, v in before.items() if k != "file_sha256"} == {
        k: v for k, v in after.items() if k != "file_sha256"}
    expected = dict(before["file_sha256"])
    expected.update({key: sha256(file.after).hexdigest()
                     for key, file in zip(upgrade.CLOSURE_SOURCES, plan.files)})
    assert after["file_sha256"] == expected
    assert plan.closure_schema == upgrade.DEPENDENCY_CLOSURE
    assert [f.path for f in plan.files] == [upgrade.NATIVE_ROOT/name
        for name in upgrade.CLOSURE_SOURCES.values()] + [upgrade.POLICY]
    assert [row["before_sha256"] for row in plan.scope()["files"][:2]] == [None, None]
    assert set(host.installed_file_closure(after)) == set(host.FILES) | set(host.RELEASE_LIFECYCLE_FILES)


@pytest.mark.parametrize("fault", ["extra", "missing", "rollback", "pin", "absent_host"])
def test_dependency_plan_rejects_any_unreviewed_or_foreign_file(fault):
    plan = dependency_plan()
    installed = {key: file.before for key, file in zip(upgrade.CLOSURE_SOURCES, plan.files)}
    rollback = {key: raw for key, raw in installed.items() if raw is not None}
    candidate = {key: file.after for key, file in zip(upgrade.CLOSURE_SOURCES, plan.files)}
    policy = json.loads(plan.files[-1].before)
    if fault == "extra": candidate["arbitrary"] = b"unreviewed"
    elif fault == "missing": candidate.pop("coordinator")
    elif fault == "rollback": rollback["coordinator"] = b"foreign"
    elif fault == "pin": policy["file_sha256"]["coordinator"] = "0"*64
    else:
        installed["host"] = None
        rollback.pop("host")
        policy["file_sha256"].pop("host")
    with pytest.raises(PermissionError):
        upgrade.plan_dependency_upgrade(plan.candidate_sha, plan.rollback_sha,
            installed, rollback, candidate, json.dumps(policy).encode())


@pytest.mark.parametrize("existing", [False, True])
def test_retained_scope_reconstructs_same_files_instead_of_reselecting(monkeypatch, existing):
    plan = dependency_plan(existing_dependencies=existing)
    monkeypatch.setattr(native, "git", git_for_plan(plan))
    before = [base64.b64encode(f.before).decode() if f.before is not None else None for f in plan.files]
    assert native.retained_plan(scope_for(plan), before) == plan
    changed = scope_for(plan)
    changed["closure_schema"] = "caller-selected-closure"
    with pytest.raises(PermissionError, match="CLOSURE_SCHEMA"):
        native.retained_plan(changed, before)
    with pytest.raises(PermissionError, match="BEFORE_IMAGES"):
        native.retained_plan(scope_for(plan), before[:-1])


def test_only_v1_controller_maintenance_accepts_fixed_tag_and_paths():
    scope = scope_for(dependency_plan())
    profile = binding.profile_for(scope, "7"*64)
    assert profile.expected_steps()[0]["capability_version"] == "1.0.0"
    assert profile.expected_steps()[0]["arguments"]["scope_sha256"] == native.digest(scope)
    with pytest.raises(PermissionError, match="CLOSURE_CONTRACT"):
        binding.profile_for(scope, "7"*64, contract_version="2.0.0")
    changed = deepcopy(scope)
    changed["files"][0]["path"] = "/tmp/caller.py"
    with pytest.raises(PermissionError, match="FIXED_FILES"):
        binding.profile_for(changed, "7"*64)


@pytest.mark.parametrize("retention", [False, True])
def test_new_native_closure_all_or_none_and_old_reader_fails_closed(retention):
    plan = dependency_plan()
    policy = json.loads(plan.files[-1].after)
    if retention:
        policy["file_sha256"].update(dict.fromkeys(host.RETENTION_REVIEW_FILES, "6"*64))
    assert set(host.installed_file_closure(policy)) == set(policy["file_sha256"])
    # Execute the actual original installed-reader declaration from its retained
    # historical source. No production file is imported or modified.
    root = Path(__file__).resolve().parents[2]
    source = subprocess.check_output(["git", "-C", str(root), "show",
        binding.FINANCE_ROLLBACK+":tools/scoped_backport_coordinated_host.py"])
    declaration = next(n for n in ast.parse(source).body
        if isinstance(n, ast.FunctionDef) and n.name == "installed_file_closure")
    namespace = {"FILES": host.FILES, "RETENTION_REVIEW_FILES": host.RETENTION_REVIEW_FILES,
                 "deny": host.deny}
    exec(compile(ast.Module(body=[declaration], type_ignores=[]), "retained-reader", "exec"), namespace)
    with pytest.raises(PermissionError, match="INSTALL_CLOSURE"):
        namespace["installed_file_closure"](policy)
    policy["file_sha256"].pop("source_admission")
    with pytest.raises(PermissionError, match="INSTALL_CLOSURE"):
        host.installed_file_closure(policy)


@pytest.mark.parametrize("fault_index", [0, 1, 2, 3, 4, None])
def test_partial_fixed_closure_rollback_restores_missing_helpers(tmp_path, fault_index):
    plan = dependency_plan()
    paths = {f.path: tmp_path/f.path.name for f in plan.files}
    for file in plan.files:
        if file.before is not None:
            paths[file.path].write_bytes(file.before)
    attempted = []
    claims = []
    def current(path):
        return path.read_bytes() if path.exists() else None
    def replace(path, before, after, mode):
        assert current(paths[path]) == before and claims == [plan.scope_sha256]
        attempted.append(path)
        if len(attempted)-1 == fault_index:
            raise OSError("disposable interruption")
        paths[path].write_bytes(after)
    def restore(changes):
        for path, before, after, mode in reversed(changes):
            actual = current(paths[path])
            assert actual in (before, after)
            if actual == after:
                if before is None: paths[path].unlink()
                else: paths[path].write_bytes(before)
    def verify(received, rolled_back):
        assert received == plan
        assert all(current(paths[f.path]) == (f.before if rolled_back else f.after) for f in plan.files)
    def run():
        upgrade.apply_under_held_transaction(plan, revalidate=lambda: plan,
            consume_and_record_rollback=lambda p: claims.append(p.scope_sha256),
            replace=replace, restore=restore, verify=verify)
    if fault_index is not None:
        with pytest.raises(OSError, match="interruption"):
            run()
        assert all(current(paths[f.path]) == f.before for f in plan.files)
    else:
        run()
    assert claims == [plan.scope_sha256]


def test_nullable_atomic_helper_never_overwrites_or_removes_foreign_bytes(tmp_path, monkeypatch):
    path = tmp_path/"fixed.py"
    # Exercise real POSIX atomic publication/removal as the unprivileged test
    # UID; only Root custody/chown are substituted on this disposable directory.
    monkeypatch.setattr(atomic, "_root_parent", lambda p: None)
    monkeypatch.setattr(atomic.os, "chown", lambda *a: None)
    def read(p, *, mode, **kw):
        meta = p.lstat()
        assert stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
        assert stat.S_IMODE(meta.st_mode) == mode
        return p.read_bytes()
    monkeypatch.setattr(atomic, "read_root", read)
    atomic.atomic_exact_root_file(path, None, b"reviewed", 0o444)
    assert path.read_bytes() == b"reviewed"
    with pytest.raises(PermissionError, match="CHANGED_UNDER_TRANSACTION"):
        atomic.atomic_exact_root_file(path, None, b"different", 0o444)
    atomic.restore_attempted_root_files([(path, None, b"reviewed", 0o444)])
    assert not path.exists()
    atomic.restore_attempted_root_files([(path, None, b"reviewed", 0o444)])
    path.write_bytes(b"foreign");path.chmod(0o444)
    with pytest.raises(PermissionError, match="FOREIGN_ROOT_CHANGE"):
        atomic.restore_attempted_root_files([(path, None, b"reviewed", 0o444)])
    assert path.read_bytes() == b"foreign"


def test_creation_race_cannot_replace_a_new_foreign_path(tmp_path, monkeypatch):
    path = tmp_path/"fixed.py"
    monkeypatch.setattr(atomic, "_root_parent", lambda p: None)
    monkeypatch.setattr(atomic.os, "chown", lambda *a: None)
    original = os.link
    def race(source, destination, **kw):
        path.write_bytes(b"foreign")
        return original(source, destination, **kw)
    monkeypatch.setattr(atomic.os, "link", race)
    with pytest.raises(FileExistsError):
        atomic.atomic_exact_root_file(path, None, b"reviewed", 0o444)
    assert path.read_bytes() == b"foreign"


def test_new_installed_policy_is_verified_with_fresh_reader_not_cached_host(monkeypatch):
    plan = dependency_plan()
    values = {f.path: f.after for f in plan.files}
    monkeypatch.setattr(native.live, "exact_file", lambda path, **kw: values[path])
    monkeypatch.setattr(native.live, "verify_installed_policy",
                        lambda: pytest.fail("former host must not reinterpret new policy"))
    calls = []
    def fresh(**kw):
        calls.append(kw)
        return {"status": "controller_installed_policy_verified",
                "policy_sha256": sha256(plan.files[-1].after).hexdigest()}
    monkeypatch.setattr(native, "fresh_installed_report", fresh)
    native.verify_files(plan, False)
    assert calls == [{}]
    values[plan.files[2].path] = b"foreign coordinator"
    with pytest.raises(PermissionError, match="FILE_READBACK"):
        native.verify_files(plan, False)
    assert calls == [{}]


def test_fresh_reader_uses_only_installed_fixed_entry_and_exact_scope(monkeypatch):
    monkeypatch.setattr(native, "__file__", str(native.VERIFY_ENTRY))
    monkeypatch.setattr(native.live, "trusted_bytes", lambda path: b"pinned-reader")
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=b'{"status":"read"}')
    monkeypatch.setattr(native.subprocess, "run", run)
    assert native.fresh_installed_report(maintenance_scope="1"*64) == {"status": "read"}
    assert calls[0][0] == ["/usr/bin/python3", "-I", "-B", str(native.VERIFY_ENTRY),
                          "--verify-installed", "--maintenance-scope", "1"*64]
    assert calls[0][1]["env"] == {"PATH": "/usr/bin:/bin"}
    with pytest.raises(PermissionError):
        native.fresh_installed_report(maintenance_scope="/tmp/caller.json")
    assert len(calls) == 1


@pytest.mark.parametrize("shadow", [False, True])
def test_fresh_namespace_uses_exact_worker_helpers_or_denies_shadow(tmp_path, shadow):
    import sys
    root = Path(__file__).resolve().parents[2]
    native_root = tmp_path/"native"
    (native_root/"tools").mkdir(parents=True)
    if shadow:
        old = subprocess.check_output(["git", "-C", str(root), "show",
            "HEAD:tools/scoped_backport_controller_upgrade.py"])
        (native_root/"tools/scoped_backport_controller_upgrade.py").write_bytes(old)
    code = '''import sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2], str(Path(sys.argv[2])/"implementation")]
from tools import scoped_backport_controller_upgrade_root as entry
entry.verify_installer_module_origins()
print("exact worker helpers verified")
'''
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code,
                             str(native_root), str(root)], capture_output=True)
    if shadow:
        assert result.returncode != 0 and b"INSTALLER_MODULE_ORIGIN" in result.stderr
    else:
        assert result.returncode == 0, result.stderr.decode()
        assert result.stdout == b"exact worker helpers verified\n"


@pytest.mark.parametrize("changed", ["new_source", "new_coordinator", "legacy_host", "installed_dependencies"])
def test_supported_plan_selection_depends_only_on_fixed_source_and_installed_bytes(monkeypatch, changed):
    plan = dependency_plan(existing_dependencies=changed == "installed_dependencies")
    policy = json.loads(plan.files[-1].before)
    values = {file.path: file.before for file in plan.files}
    calls = []
    monkeypatch.setattr(native.live, "verify_installed_policy", lambda: policy)
    monkeypatch.setattr(native.live, "exact_file", lambda path, **kw: values[path])
    monkeypatch.setattr(native, "make_plan", lambda *a: calls.append("original") or "original")
    monkeypatch.setattr(native, "make_dependency_plan", lambda *a: calls.append("fixed") or "fixed")
    def git(*args):
        if args[0] == "ls-tree":
            names = list(upgrade.DEPENDENCY_SOURCES.values())
            return ("\n".join(names if changed == "new_source" else names[1:])+"\n").encode()
        name = args[1].split(":", 1)[1]
        if changed == "new_coordinator" and name == upgrade.CLOSURE_SOURCES["coordinator"]:
            return b"changed coordinator"
        if changed == "installed_dependencies" and name in upgrade.DEPENDENCY_SOURCES.values():
            return b"changed fixed dependency"
        return values[native.NATIVE/name]
    monkeypatch.setattr(native, "git", git)
    expected = "original" if changed == "legacy_host" else "fixed"
    assert native.make_supported_plan(plan.candidate_sha, plan.rollback_sha) == expected
    assert calls == [expected]


def test_closure_cannot_hide_new_host_activation(monkeypatch):
    original = dependency_plan()
    installed = {k: f.before for k, f in zip(upgrade.CLOSURE_SOURCES, original.files)}
    repo = Path(__file__).resolve().parents[2]
    installed['host'] = subprocess.check_output(["git", "-C", str(repo), "show",
        "9801571003a8004ee37741b93f2f96d8adae6984:tools/scoped_backport_coordinated_host.py"])
    assert sha256(installed['host']).hexdigest() == upgrade.IT_GLUE_CONTROLLER_BEFORE_SHA256
    rollback = {k: v for k, v in installed.items() if v is not None}
    candidate = {k: f.after for k, f in zip(upgrade.CLOSURE_SOURCES, original.files)}
    candidate['host'] = (repo / 'tools/scoped_backport_coordinated_host.py').read_bytes()
    assert b'it_glue_release_bindings' in candidate['host']
    policy = json.loads(original.files[-1].before)
    policy['file_sha256']['host'] = sha256(installed['host']).hexdigest()
    plan = upgrade.plan_dependency_upgrade(original.candidate_sha, original.rollback_sha,
        installed, rollback, candidate, json.dumps(policy).encode())
    monkeypatch.setattr(native, 'read_retired_release_policy', lambda: 'e'*64)
    monkeypatch.setattr(native, 'require_normal_deployment_enabled', lambda *_: None)
    with pytest.raises(PermissionError):
        scope = native.maintenance_scope(plan, 'c'*40, 'd'*40, {'release_id': 'release-'+'a'*16})
        binding.profile_for(scope, '1'*64)
