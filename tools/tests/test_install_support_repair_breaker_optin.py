"""Preproduction installer contract; disposable files, mocked systemd, no live mutations."""
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from tools import install_support_repair_host_worker as installer

SOURCES = (
    "support_repair_host_worker", "engineering_pipeline", "pmv3_engineering_controller",
    "pmv3_integration_queue", "owner_approved_development_worker",
    "dependency_conflict_service", "isolated_service_common",
    "engineering_supervisor", "release_breaker_recovery_manager",
    "engineering_evidence_tools", "todo_engineering_intake", "todo_release_bridge",
    "operational_acceptance_reader", "release_manager_gate", "pmv3_worker_release_gate",
    "change_integration_gate", "documentation_impact_gate",
)
BASE_UNITS = ("jason-support-repair-worker.service", "jason-support-repair-worker.timer")
RECOVERY_UNITS = ("jason-release-breaker-recovery.service", "jason-release-breaker-recovery.timer")


@pytest.fixture
def environment(tmp_path):
    repo = tmp_path / "source"
    home = tmp_path / "home"
    spool = tmp_path / "spool"
    for name in SOURCES:
        src = repo / "tools" / (name + ".py")
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text(name, encoding="utf-8")
    scope_file = repo / 'config/development-concurrency-scopes.json'
    scope_file.parent.mkdir(parents=True, exist_ok=True)
    scope_file.write_text('{"schema_version":"1.0","workstreams":{}}', encoding='utf-8')
    for name in BASE_UNITS + RECOVERY_UNITS:
        src = repo / "infrastructure/openclaw-operations/systemd/user" / name
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("unit: " + name, encoding="utf-8")
    return repo, home, spool


def invoke(environment, args, *, fail_recovery=False):
    repo, home, spool = environment
    calls = []
    def systemctl(argv, **kwargs):
        calls.append((list(argv), kwargs))
        if (fail_recovery and "is-active" in argv
                and argv[-1] == "jason-release-breaker-recovery.timer"):
            raise subprocess.CalledProcessError(3, argv)
        return subprocess.CompletedProcess(argv, 0)
    with patch.object(sys, "argv", ["installer", "--repo", str(repo),
                                   "--spool", str(spool), *args]), \
         patch.object(Path, "home", return_value=home), \
         patch.object(installer.subprocess, "run", side_effect=systemctl):
        installer.main()
    return calls


def test_normal_release_does_not_stage_or_start_recovery(environment):
    _, home, _ = environment
    calls = invoke(environment, ["--activate"])
    unit_root = home / ".config/systemd/user"
    assert all((unit_root / u).is_file() for u in BASE_UNITS)
    assert all(not (unit_root / u).exists() for u in RECOVERY_UNITS)
    assert not any("jason-release-breaker-recovery.timer" in a
                   for a, _ in calls)


def test_installed_scope_registry_copied_with_worker(environment):
    repo, home, _ = environment
    invoke(environment, [])
    path = home / '.local/lib/jason/development-concurrency-scopes.json'
    assert path.read_bytes() == (repo / 'config/development-concurrency-scopes.json').read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600


def test_missing_scope_registry_denies_before_any_install(environment):
    repo, home, _ = environment
    (repo / 'config/development-concurrency-scopes.json').unlink()
    with pytest.raises(SystemExit):
        invoke(environment, [])
    assert not home.exists()


def test_recovery_requires_explicit_active_install(environment):
    _, home, _ = environment
    with pytest.raises(SystemExit):
        invoke(environment, ["--activate-breaker-recovery"])
    assert not home.exists()


def test_explicit_recovery_installs_two_units_and_checks_timer(environment):
    repo, home, _ = environment
    calls = invoke(environment, ["--activate", "--activate-breaker-recovery"])
    unit_root = home / ".config/systemd/user"
    for name in RECOVERY_UNITS:
        source = repo / "infrastructure/openclaw-operations/systemd/user" / name
        assert (unit_root / name).read_bytes() == source.read_bytes()
    commands = [a for a, _ in calls]
    assert ["systemctl", "--user", "enable", "--now",
            "jason-release-breaker-recovery.timer"] in commands
    assert ["systemctl", "--user", "is-active", "--quiet",
            "jason-release-breaker-recovery.timer"] in commands


def test_absent_unit_prevents_any_install(environment):
    repo, home, _ = environment
    (repo / "infrastructure/openclaw-operations/systemd/user"
     / "jason-release-breaker-recovery.service").unlink()
    with pytest.raises(SystemExit):
        invoke(environment, ["--activate", "--activate-breaker-recovery"])
    assert not home.exists()


def test_failed_recovery_readback_disables_timer(environment):
    repo, home, spool = environment
    calls = []
    def systemctl(argv, **kwargs):
        calls.append(list(argv))
        if "is-active" in argv and argv[-1] == "jason-release-breaker-recovery.timer":
            raise subprocess.CalledProcessError(3, argv)
        return subprocess.CompletedProcess(argv, 0)
    with patch.object(sys, "argv", ["installer", "--repo", str(repo),
                                   "--spool", str(spool), "--activate",
                                   "--activate-breaker-recovery"]), \
         patch.object(Path, "home", return_value=home), \
         patch.object(installer.subprocess, "run", side_effect=systemctl), \
         pytest.raises(subprocess.CalledProcessError):
        installer.main()
    assert ["systemctl", "--user", "disable", "--now",
            "jason-release-breaker-recovery.timer"] in calls


def _installed_recovery_manager(environment):
    repo, home, _ = environment
    source = repo / 'tools/release_breaker_recovery_manager.py'
    installed = home / '.local/lib/jason/release_breaker_recovery_manager.py'
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_bytes(source.read_bytes())
    installed.chmod(0o700)
    return installed


def test_recovery_pair_only_rejects_incomplete_flags_without_writes(environment):
    _, home, _ = environment
    for args in (['--recovery-units-only'],
                 ['--activate', '--recovery-units-only'],
                 ['--activate-breaker-recovery', '--recovery-units-only']):
        with pytest.raises(SystemExit):
            invoke(environment, args)
    assert not home.exists()


def test_recovery_pair_only_preserves_every_other_installed_worker(environment):
    repo, home, spool = environment
    _installed_recovery_manager(environment)
    existing = home / '.local/lib/jason/support_repair_host_worker.py'
    existing.write_text('preserve-this-installed-worker', encoding='utf-8')
    commands = [a for a, _ in invoke(
        environment, ['--activate', '--activate-breaker-recovery', '--recovery-units-only']
    )]
    assert existing.read_text(encoding='utf-8') == 'preserve-this-installed-worker'
    assert not (home / '.local/lib/jason/engineering-worker-source').exists()
    assert not (home / 'jason-worktrees').exists()
    assert not spool.exists()
    unit_root = home / '.config/systemd/user'
    assert all((unit_root / n).read_bytes() ==
               (repo / 'infrastructure/openclaw-operations/systemd/user' / n).read_bytes()
               for n in RECOVERY_UNITS)
    assert all(not (unit_root / n).exists() for n in BASE_UNITS)
    assert ['systemctl', '--user', 'daemon-reload'] in commands
    assert ['systemctl', '--user', 'enable', '--now',
            'jason-release-breaker-recovery.timer'] in commands
    assert ['systemctl', '--user', 'is-active', '--quiet',
            'jason-release-breaker-recovery.timer'] in commands
    assert all('jason-support-repair-worker.timer' not in a for a in commands)


def test_recovery_pair_only_requires_exact_private_installed_manager(environment):
    repo, home, _ = environment
    installed = _installed_recovery_manager(environment)
    for mutation in ('mismatched_bytes', 'unsafe_mode', 'missing'):
        if mutation == 'mismatched_bytes':
            installed.write_text('different source', encoding='utf-8')
            installed.chmod(0o700)
        elif mutation == 'unsafe_mode':
            installed.write_bytes((repo / 'tools/release_breaker_recovery_manager.py').read_bytes())
            installed.chmod(0o744)
        else:
            installed.unlink()
        with pytest.raises(SystemExit):
            invoke(environment, ['--activate', '--activate-breaker-recovery',
                                 '--recovery-units-only'])
        assert not (home / '.config/systemd/user').exists()
        _installed_recovery_manager(environment)


def test_recovery_pair_only_does_not_clobber_existing_unit(environment):
    _, home, _ = environment
    _installed_recovery_manager(environment)
    unit = home / '.config/systemd/user/jason-release-breaker-recovery.timer'
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text('do not overwrite this active unit', encoding='utf-8')
    with pytest.raises(SystemExit):
        invoke(environment, ['--activate', '--activate-breaker-recovery',
                             '--recovery-units-only'])
    assert unit.read_text(encoding='utf-8') == 'do not overwrite this active unit'
    assert not (unit.parent / 'jason-release-breaker-recovery.service').exists()


def test_recovery_pair_only_requires_both_unit_files_before_writes(environment):
    repo, home, _ = environment
    _installed_recovery_manager(environment)
    (repo / 'infrastructure/openclaw-operations/systemd/user' /
     'jason-release-breaker-recovery.service').unlink()
    with pytest.raises(SystemExit):
        invoke(environment, ['--activate', '--activate-breaker-recovery',
                             '--recovery-units-only'])
    assert not (home / '.config/systemd/user').exists()


def test_recovery_pair_only_disable_and_remove_only_new_units_on_failure(environment):
    repo, home, spool = environment
    _installed_recovery_manager(environment)
    existing = home / '.local/lib/jason/support_repair_host_worker.py'
    existing.write_text('preserved', encoding='utf-8')
    commands = []
    def systemctl(argv, **kwargs):
        commands.append(list(argv))
        if ('is-active' in argv
                and argv[-1] == 'jason-release-breaker-recovery.timer'):
            raise subprocess.CalledProcessError(3, argv)
        return subprocess.CompletedProcess(argv, 0)
    with patch.object(sys, 'argv', ['installer', '--repo', str(repo),
                                     '--spool', str(spool), '--activate',
                                     '--activate-breaker-recovery',
                                     '--recovery-units-only']), \
         patch.object(Path, 'home', return_value=home), \
         patch.object(installer.subprocess, 'run', side_effect=systemctl), \
         pytest.raises(subprocess.CalledProcessError):
        installer.main()
    assert ['systemctl', '--user', 'disable', '--now',
            'jason-release-breaker-recovery.timer'] in commands
    assert all(not (home / '.config/systemd/user' / n).exists() for n in RECOVERY_UNITS)
    assert existing.read_text(encoding='utf-8') == 'preserved'
    assert not (home / '.local/lib/jason/engineering-worker-source').exists()
