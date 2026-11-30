"""Actual deploy control flow plus private retained journal and simulated Docker."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tools import deploy_live_container as d
from test_owner_objective_journal_admission import private


@pytest.fixture
def docker(monkeypatch):
    original = dict(Id="a"*64, Image="sha256:"+"b"*64,
        Config=dict(Env=[], Labels={}), State={"Running": True}, Mounts=[])
    candidate = dict(Id="c"*64, Image="sha256:"+"d"*64,
        Config=dict(Env=[], Labels={"com.teamaot.jason.source_revision": "e"*40}),
        State={"Running": False})
    rows = {"private-live": deepcopy(original)}
    calls = []
    fault = [None]
    def key(value):
        return value if value in rows else next(k for k,v in rows.items() if v["Id"] == value)
    def run(argv, **kwargs):
        calls.append(tuple(argv))
        op = argv[1]
        if fault[0] == op:
            raise RuntimeError("private Docker " + op + " fault")
        if op in ("stop", "start"):
            rows[key(argv[-1])]["State"]["Running"] = op == "start"
        elif op == "rename":
            rows[argv[3]] = rows.pop(key(argv[2]))
        elif op == "create":
            rows["private-live"] = deepcopy(candidate)
        elif op == "rm":
            del rows[key(argv[-1])]
        else:
            pytest.fail("unexpected Docker effect")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(d, "_container_exists", lambda name: name in rows)
    monkeypatch.setattr(d, "_inspect", lambda name: deepcopy(rows[name]))
    monkeypatch.setattr(d, "_image_id", lambda _: candidate["Image"])
    monkeypatch.setattr(d, "_build_create_command", lambda **kw:
        (["docker", "create", "private-live"], {}, [], deepcopy(rows["private-live"])))
    monkeypatch.setattr(d, "_run", run)
    monkeypatch.setattr(d.subprocess, "run", run)
    monkeypatch.setattr(d, "_health", lambda *args: calls.append(("health", args[0])))
    args = ["--live", "private-live", "--image", "private-image", "--rollback", "private-original",
            "--source-revision", "e"*40, "--health-url", "docker-health://configured",
            "--health-runtime", "docker"]
    return SimpleNamespace(rows=rows, calls=calls, fault=fault, args=args,
                           original=original, candidate=candidate)


def lifecycle(adapter, calls, *, group=False):
    def drain():
        adapter.arm_and_drain()
        calls.append(("drained",))
    def resume():
        adapter.resume()
        calls.append(("resumed",))
    return d.DeploymentLifecycle(drain, (lambda: None) if group else resume,
        drain, resume, caller_owns_rollback=group, caller_owns_readiness=group)


def test_successful_cutover_drains_before_stop_and_restores_before_scan(private, docker, monkeypatch):
    host, adapter, before, _ = private
    host.admitted()
    host.on_wait = lambda: (host.append(host.event("orchestration.capability.completed")),
                            setattr(host, "on_wait", None))
    def health(*args):
        assert adapter.assert_restored()["barriers"] == before["barriers"]
        assert docker.rows["private-live"]["State"]["Running"]
        docker.calls.append(("actual_new_worker_scan",))
    monkeypatch.setattr(d, "_health", health)
    assert d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls)) == 0
    assert docker.calls.index(("drained",)) < docker.calls.index(("docker", "stop", "private-live"))
    assert docker.calls.index(("resumed",)) < docker.calls.index(("actual_new_worker_scan",))
    assert docker.rows["private-original"]["Id"] == docker.original["Id"]


def test_failed_new_scan_rearms_and_drains_before_rollback_stop(private, docker, monkeypatch):
    host, adapter, _, _ = private
    def failed_health(*args):
        adapter.assert_restored()
        host.admitted()
        host.on_wait = lambda: (host.append(host.event("orchestration.capability.completed")),
                                setattr(host, "on_wait", None))
        docker.calls.append(("new_scan_failed",))
        raise RuntimeError("actual worker scan failed")
    monkeypatch.setattr(d, "_health", failed_health)
    with pytest.raises(RuntimeError, match="actual worker scan"):
        d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls))
    assert host.events == ["pause", "resume", "pause", "resume"]
    second_drain = [i for i,item in enumerate(docker.calls) if item == ("drained",)][1]
    removal = next(i for i,item in enumerate(docker.calls) if item[:2] == ("docker", "rm"))
    assert second_drain < removal
    assert docker.rows["private-live"]["Id"] == docker.original["Id"]
    assert docker.rows["private-live"]["State"]["Running"]
    assert adapter.assert_restored()["cycle"] == 2


def test_incomplete_drain_prevents_original_stop(private, docker):
    host, adapter, _, _ = private
    host.admitted()
    with pytest.raises(PermissionError, match="DRAIN_NOT_COMPLETE"):
        d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls))
    assert not any(item[:2] in (("docker", "stop"), ("docker", "rm")) for item in docker.calls)
    assert docker.rows["private-live"]["Id"] == docker.original["Id"]
    adapter.assert_restored()


def test_incomplete_rollback_drain_leaves_exact_candidate_running(private, docker, monkeypatch):
    host, adapter, _, _ = private
    def failed_health(*args):
        host.admitted()
        raise RuntimeError("candidate readback unavailable")
    monkeypatch.setattr(d, "_health", failed_health)
    with pytest.raises(PermissionError, match="DRAIN_NOT_COMPLETE"):
        d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls))
    assert docker.rows["private-live"]["Id"] == docker.candidate["Id"]
    assert docker.rows["private-live"]["State"]["Running"]
    assert not any(item[:2] == ("docker", "rm") for item in docker.calls)
    assert host.saved["phase"] == "armed"


def test_group_deployment_leaves_admission_paused_and_reports_no_verified_success(private, docker, capsys):
    _, adapter, _, _ = private
    adapter.arm_and_drain()
    docker.rows["private-live"]["State"]["Running"] = False
    assert d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls, group=True)) == 0
    output = capsys.readouterr().out
    assert "DEPLOYMENT=STARTED_AWAITING_CALLER_READBACK" in output
    assert "DEPLOYMENT=PASS" not in output
    assert not any(item[0] == "health" for item in docker.calls)
    with pytest.raises(PermissionError, match="NOT_RESTORED"):
        adapter.assert_restored()
    adapter.resume()  # the retained group does this only after all clones


def test_group_failure_never_restarts_a_writer_into_half_restored_state(private, docker):
    _, adapter, _, _ = private
    docker.rows["private-live"]["State"]["Running"] = False
    docker.fault[0] = "create"
    with pytest.raises(RuntimeError, match="create fault"):
        d.main(docker.args, lifecycle=lifecycle(adapter, docker.calls, group=True))
    assert docker.rows["private-original"]["Id"] == docker.original["Id"]
    assert docker.rows["private-original"]["State"]["Running"] is False
    assert not any(item[:2] in (("docker", "start"), ("docker", "rm")) for item in docker.calls)


def test_readiness_deferral_requires_group_ownership_and_has_no_cli_option(private, docker):
    _, adapter, _, _ = private
    with pytest.raises(ValueError, match="group rollback"):
        d.main(docker.args, lifecycle=lifecycle(adapter, [])._replace(caller_owns_readiness=True))
    with pytest.raises(SystemExit):
        d.main(docker.args + ["--caller-owns-readiness"])
    assert docker.calls == []


def test_group_cannot_promote_image_alias_before_its_readiness(private, docker):
    _, adapter, _, _ = private
    with pytest.raises(SystemExit):
        d.main(docker.args + ["--promote-image-tag", "private:current"],
               lifecycle=lifecycle(adapter, [], group=True))
    assert docker.calls == []
