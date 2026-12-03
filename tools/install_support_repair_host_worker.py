#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path


def _copy(source: Path, destination: Path, mode: int) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + '.tmp')
    shutil.copyfile(source, temp)
    os.chmod(temp, mode)
    os.replace(temp, destination)


def _install_recovery_pair_only(repo: Path, home: Path, unit_root: Path,
                                recovery_units: tuple[str, ...]) -> int:
    """Stage and start only the exact existing recovery pair after native release admission.

    The production Root release manager, not this CLI, supplies the exact
    signed Owner approval and immutable reviewed source/rollback transaction.
    This entrypoint must never be used as a substitute for that approval.
    """
    installed = home / '.local/lib/jason/release_breaker_recovery_manager.py'
    reviewed = repo / 'tools/release_breaker_recovery_manager.py'
    if (not installed.is_file() or installed.is_symlink()
            or not reviewed.is_file() or reviewed.is_symlink()
            or installed.stat().st_uid != os.geteuid()
            or installed.stat().st_mode & 0o077
            or installed.read_bytes() != reviewed.read_bytes()):
        raise SystemExit('recovery-only requires the existing matching, private installed manager')
    user_units = home / '.config/systemd/user'
    for unit in recovery_units:
        source = unit_root / unit
        destination = user_units / unit
        if (not source.is_file() or source.is_symlink()
                or destination.exists() or destination.is_symlink()):
            raise SystemExit('recovery-only requires both exact new, unoccupied recovery unit paths')
    env = os.environ.copy()
    uid = os.getuid()
    env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{uid}')
    env.setdefault('DBUS_SESSION_BUS_ADDRESS', f'unix:path=/run/user/{uid}/bus')
    installed_paths: list[Path] = []
    try:
        for unit in recovery_units:
            dest = user_units / unit
            _copy(unit_root / unit, dest, 0o600)
            installed_paths.append(dest)
        subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True, env=env)
        subprocess.run(
            ['systemctl', '--user', 'enable', '--now', 'jason-release-breaker-recovery.timer'],
            check=True, env=env,
        )
        subprocess.run(
            ['systemctl', '--user', 'is-active', '--quiet', 'jason-release-breaker-recovery.timer'],
            check=True, env=env,
        )
    except (OSError, subprocess.CalledProcessError):
        subprocess.run(
            ['systemctl', '--user', 'disable', '--now', 'jason-release-breaker-recovery.timer'],
            check=False, env=env,
        )
        for path in reversed(installed_paths):
            path.unlink(missing_ok=True)
        subprocess.run(['systemctl', '--user', 'daemon-reload'], check=False, env=env)
        raise
    print('RECOVERY_ONLY_SCOPE=two_existing_user_units')
    print('INDEPENDENT_BREAKER_RECOVERY=activated')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=Path('/home/al/projects/jason'))
    parser.add_argument('--spool', type=Path, default=Path('/var/lib/jason/openclaw/support-repair'))
    parser.add_argument('--activate', action='store_true')
    parser.add_argument(
        '--activate-breaker-recovery', action='store_true',
        help='Explicit opt-in to activate the independent, existing guarded recovery timer',
    )
    parser.add_argument(
        '--recovery-units-only', action='store_true',
        help='After separately governed Root release admission, install only the two recovery units',
    )
    args = parser.parse_args()
    if args.activate_breaker_recovery and not args.activate:
        parser.error('--activate-breaker-recovery requires --activate')
    if args.recovery_units_only and not (args.activate and args.activate_breaker_recovery):
        parser.error('--recovery-units-only requires --activate --activate-breaker-recovery')

    repo = args.repo.expanduser().resolve()
    spool = args.spool.expanduser().resolve()
    home = Path.home()
    runner = repo / 'tools' / 'support_repair_host_worker.py'
    pipeline_runner = repo / 'tools' / 'engineering_pipeline.py'
    pmv3_controller = repo / 'tools' / 'pmv3_engineering_controller.py'
    pmv3_integration_queue = repo / 'tools' / 'pmv3_integration_queue.py'
    development_runner = repo / 'tools' / 'owner_approved_development_worker.py'
    dependency_runner = repo / 'tools' / 'dependency_conflict_service.py'
    isolated_common = repo / 'tools' / 'isolated_service_common.py'
    concurrency_scopes = repo / 'config' / 'development-concurrency-scopes.json'
    supervisor_runner = repo / 'tools' / 'engineering_supervisor.py'
    breaker_recovery_runner = repo / 'tools' / 'release_breaker_recovery_manager.py'
    evidence_module = repo / 'tools' / 'engineering_evidence_tools.py'
    todo_intake_runner = repo / 'tools' / 'todo_engineering_intake.py'
    todo_release_bridge = repo / 'tools' / 'todo_release_bridge.py'
    operational_acceptance_reader = repo / 'tools' / 'operational_acceptance_reader.py'
    release_manager_gate = repo / 'tools' / 'release_manager_gate.py'
    worker_release_gate = repo / 'tools' / 'pmv3_worker_release_gate.py'
    change_integration_gate = repo / 'tools' / 'change_integration_gate.py'
    documentation_impact_gate = repo / 'tools' / 'documentation_impact_gate.py'
    unit_root = repo / 'infrastructure' / 'openclaw-operations' / 'systemd' / 'user'
    units = ('jason-support-repair-worker.service', 'jason-support-repair-worker.timer')
    recovery_units = ('jason-release-breaker-recovery.service', 'jason-release-breaker-recovery.timer')
    if args.recovery_units_only:
        return _install_recovery_pair_only(repo, home, unit_root, recovery_units)
    units_to_install = units + recovery_units if args.activate_breaker_recovery else units
    if not runner.is_file():
        raise SystemExit('support repair host worker source is missing')
    if not pipeline_runner.is_file():
        raise SystemExit('engineering pipeline coordinator source is missing')
    if not pmv3_controller.is_file():
        raise SystemExit('PMV3 engineering controller source is missing')
    if not pmv3_integration_queue.is_file():
        raise SystemExit('PMV3 integration queue source is missing')
    if not development_runner.is_file():
        raise SystemExit('owner-approved development worker source is missing')
    if not dependency_runner.is_file() or not isolated_common.is_file() or not concurrency_scopes.is_file():
        raise SystemExit('development claim controller dependency source is missing')
    if not supervisor_runner.is_file() or not evidence_module.is_file():
        raise SystemExit('governed engineering supervisor or evidence source is missing')
    if not breaker_recovery_runner.is_file():
        raise SystemExit('bounded release breaker recovery source is missing')
    if not todo_intake_runner.is_file():
        raise SystemExit('TODO engineering intake worker source is missing')
    if not todo_release_bridge.is_file():
        raise SystemExit('TODO release bridge source is missing')
    if not operational_acceptance_reader.is_file():
        raise SystemExit('operational acceptance reader source is missing')
    for dependency in (change_integration_gate, documentation_impact_gate):
        if not dependency.is_file():
            raise SystemExit('owner-approved worker dependency is missing: ' + dependency.name)
    if not release_manager_gate.is_file():
        raise SystemExit('release manager gate source is missing')
    if not worker_release_gate.is_file():
        raise SystemExit('PMV3 worker release admission gate source is missing')
    for unit in units_to_install:
        if not (unit_root / unit).is_file():
            raise SystemExit(f'systemd source unit is missing: {unit}')

    install_root = home / '.local' / 'lib' / 'jason'
    user_units = home / '.config' / 'systemd' / 'user'
    source_link = install_root / 'engineering-worker-source'
    if source_link.is_symlink() or source_link.exists():
        if source_link.is_dir() and not source_link.is_symlink():
            raise RuntimeError('engineering-worker-source exists and is not a symlink')
        source_link.unlink()
    source_link.parent.mkdir(parents=True, exist_ok=True)
    source_link.symlink_to(repo, target_is_directory=True)
    _copy(runner, install_root / 'support_repair_host_worker.py', 0o700)
    _copy(pipeline_runner, install_root / 'engineering_pipeline.py', 0o700)
    _copy(pmv3_controller, install_root / 'pmv3_engineering_controller.py', 0o700)
    _copy(pmv3_integration_queue, install_root / 'pmv3_integration_queue.py', 0o700)
    _copy(development_runner, install_root / 'owner_approved_development_worker.py', 0o700)
    _copy(dependency_runner, install_root / 'dependency_conflict_service.py', 0o600)
    _copy(isolated_common, install_root / 'isolated_service_common.py', 0o600)
    _copy(concurrency_scopes, install_root / 'development-concurrency-scopes.json', 0o600)
    _copy(supervisor_runner, install_root / 'engineering_supervisor.py', 0o700)
    _copy(breaker_recovery_runner, install_root / 'release_breaker_recovery_manager.py', 0o700)
    _copy(evidence_module, install_root / 'engineering_evidence_tools.py', 0o600)
    _copy(todo_intake_runner, install_root / 'todo_engineering_intake.py', 0o700)
    _copy(todo_release_bridge, install_root / 'todo_release_bridge.py', 0o700)
    _copy(operational_acceptance_reader, install_root / 'operational_acceptance_reader.py', 0o700)
    _copy(release_manager_gate, install_root / 'release_manager_gate.py', 0o700)
    _copy(worker_release_gate, install_root / 'pmv3_worker_release_gate.py', 0o700)
    _copy(change_integration_gate, install_root / 'change_integration_gate.py', 0o600)
    _copy(documentation_impact_gate, install_root / 'documentation_impact_gate.py', 0o600)
    for unit in units_to_install:
        _copy(unit_root / unit, user_units / unit, 0o600)

    for path in (
        home / 'jason-worktrees' / 'support-repair-closure',
        spool.parent / 'autonomous-repair' / 'lifecycle-events',
        spool,
        spool / 'reasoning',
        spool / 'reasoning' / 'requests',
        spool / 'reasoning' / 'responses',
    ):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)

    uid = os.getuid()
    systemd_env = os.environ.copy()
    systemd_env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{uid}')
    systemd_env.setdefault(
        'DBUS_SESSION_BUS_ADDRESS',
        f'unix:path=/run/user/{uid}/bus',
    )

    if args.activate:
        subprocess.run(
            ['systemctl', '--user', 'daemon-reload'],
            check=True,
            env=systemd_env,
        )
        subprocess.run(
            ['systemctl', '--user', 'enable', '--now', 'jason-support-repair-worker.timer'],
            check=True,
            env=systemd_env,
        )
        subprocess.run(
            ['systemctl', '--user', 'is-active', '--quiet', 'jason-support-repair-worker.timer'],
            check=True,
            env=systemd_env,
        )
        if args.activate_breaker_recovery:
            try:
                subprocess.run(
                    ['systemctl', '--user', 'enable', '--now', 'jason-release-breaker-recovery.timer'],
                    check=True, env=systemd_env,
                )
                subprocess.run(
                    ['systemctl', '--user', 'is-active', '--quiet', 'jason-release-breaker-recovery.timer'],
                    check=True, env=systemd_env,
                )
            except (OSError, subprocess.CalledProcessError):
                # Fail closed: do not leave a potentially unverified recovery timer active.
                subprocess.run(
                    ['systemctl', '--user', 'disable', '--now', 'jason-release-breaker-recovery.timer'],
                    check=False, env=systemd_env,
                )
                raise

    print(f"WORKER_PATH={install_root / 'support_repair_host_worker.py'}")
    print(f"SPOOL_PATH={spool}")
    print(f"ACTIVATED={'yes' if args.activate else 'no'}")
    print(f"INDEPENDENT_BREAKER_RECOVERY={'activated' if args.activate_breaker_recovery else 'unchanged'}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
