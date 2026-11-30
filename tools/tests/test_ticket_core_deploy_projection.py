"""Preserve the non-HTTP worker's actual command, resources and health contract."""
from copy import deepcopy

import pytest

from tools import deploy_live_container as deploy
from test_deploy_live_container_extensions import _live


def row(tmp_path):
    value = _live(tmp_path / "state")
    value["Config"].update(Entrypoint=None,
        Cmd=["python", "-m", "jason_runtime.ticket_worker_service"])
    value["HostConfig"].update(Memory=2147483648, NanoCpus=1000000000, PidsLimit=256,
                               PidMode="", IpcMode="private")
    return value


def test_exact_clone_preserves_worker_not_runtime_http_default(monkeypatch, tmp_path):
    original = row(tmp_path)
    monkeypatch.setattr(deploy, "_inspect", lambda name: deepcopy(original))
    command, env, _, source = deploy._build_create_command(live="jason-pmv4-ticket-core",
        image="sha256:" + "a" * 64, source_revision="b" * 40, harden=False,
        preserve_exact_process=True, release_scope_sha256="c" * 64)
    assert command[-4:] == ["sha256:" + "a" * 64, "python", "-m", "jason_runtime.ticket_worker_service"]
    assert command[command.index("--entrypoint") + 1] == ""
    for key, expected in (("--memory", "2147483648"), ("--cpus", "1"), ("--pids-limit", "256"), ("--ipc", "private")):
        assert command[command.index(key) + 1] == expected
    assert "com.teamaot.jason.release-scope=" + "c" * 64 in command
    assert source == original and env["JASON_SOURCE_REVISION"] == "b" * 40


def test_existing_callers_do_not_change_process_contract(monkeypatch, tmp_path):
    original = row(tmp_path)
    monkeypatch.setattr(deploy, "_inspect", lambda name: deepcopy(original))
    command, _, _, _ = deploy._build_create_command(live="jason-runtime", image="candidate",
        source_revision="b" * 40, harden=False)
    assert command[-1] == "candidate"
    assert "--entrypoint" not in command and "--memory" not in command


@pytest.mark.parametrize("damage", ["command_string", "empty", "cpu", "pid", "scope"])
def test_invalid_exact_clone_inputs_fail_before_creation(monkeypatch, tmp_path, damage):
    original = row(tmp_path)
    scope = "c" * 64
    if damage == "command_string": original["Config"]["Cmd"] = "python -m caller.command"
    elif damage == "empty": original["Config"]["Cmd"] = []
    elif damage == "cpu": original["HostConfig"]["NanoCpus"] = -1
    elif damage == "pid": original["HostConfig"]["PidsLimit"] = -20
    else: scope = "unbound"
    monkeypatch.setattr(deploy, "_inspect", lambda name: original)
    with pytest.raises(ValueError):
        deploy._build_create_command(live="jason-pmv4-ticket-core", image="candidate",
            source_revision="b" * 40, harden=False, preserve_exact_process=True,
            release_scope_sha256=scope)


def test_configured_docker_health_waits_for_real_health_not_running(monkeypatch):
    states = iter([{"State": {"Running": True, "Health": {"Status": "starting"}}},
                   {"State": {"Running": True, "Health": {"Status": "healthy"}}}])
    reads = []
    def inspect(name):
        reads.append(name)
        return next(states)
    monkeypatch.setattr(deploy, "_inspect", inspect)
    monkeypatch.setattr(deploy.time, "sleep", lambda _: None)
    deploy._health("private-fixture", "docker-health://configured", 2, 0, "docker")
    assert reads == ["private-fixture", "private-fixture"]


def test_docker_health_without_a_configured_probe_or_with_http_selector_denies(monkeypatch):
    monkeypatch.setattr(deploy, "_inspect", lambda _: {"State": {"Running": True}})
    monkeypatch.setattr(deploy.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError):
        deploy._health("private-fixture", "docker-health://configured", 1, 0, "docker")
    with pytest.raises(ValueError):
        deploy._health("private-fixture", "http://caller/", 1, 0, "docker")


@pytest.mark.parametrize("failure", ["stop", "rename"])
def test_failure_before_original_rename_never_deletes_the_original(monkeypatch, tmp_path, failure):
    original = row(tmp_path)
    original.update(Id="a"*64, Image="sha256:"+"b"*64)
    monkeypatch.setattr(deploy, "_container_exists", lambda name: name == "private-original")
    monkeypatch.setattr(deploy, "_image_id", lambda image: "sha256:"+"c"*64)
    monkeypatch.setattr(deploy, "_inspect", lambda name: deepcopy(original))
    monkeypatch.setattr(deploy, "_build_create_command",
        lambda **kwargs: (["docker", "create", "private-new"], {}, [], deepcopy(original)))
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if command[:2] == ["docker", failure]:
            raise RuntimeError("private pre-replacement fault")
    monkeypatch.setattr(deploy, "_run", run)
    monkeypatch.setattr(deploy.subprocess, "run", lambda command, **kwargs: calls.append(command))
    with pytest.raises(RuntimeError, match="private pre-replacement"):
        deploy.main(["--live", "private-original", "--image", "private-candidate",
            "--rollback", "private-retained", "--source-revision", "d"*40,
            "--health-url", "docker-health://configured", "--health-runtime", "docker"])
    assert not any(command[:2] == ["docker", "rm"] for command in calls)
    assert ["docker", "start", original["Id"]] in calls
