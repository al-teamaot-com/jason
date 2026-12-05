"""Existing Release Manager: rootless MCP artifact handoff, without release authority."""
import io
import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import release_manager_host_runner as m

SHA = "a" * 40
BASE = "sha256:" + "b" * 64
IMAGE = "sha256:" + "c" * 64
OTHER = "sha256:" + "d" * 64
SOCK = "unix:///run/user/1000/mcp-builder.sock"
SOURCE = "jason-mcp:attested-base"
TAG = "jason-mcp:release-" + SHA[:12] + "-0123456789ab"


def test_isolated_builder_refuses_root_and_production_docker():
    with patch.object(m.os, "geteuid", return_value=0):
        with pytest.raises(m.ReleaseManagerError, match="unprivileged"):
            m._checked_isolated_mcp_builder(SOCK)
    with patch.object(m.os, "geteuid", return_value=1000), patch.object(m, "run") as commands:
        with pytest.raises(m.ReleaseManagerError, match="unprivileged|user runtime"):
            m._checked_isolated_mcp_builder("unix:///var/run/docker.sock")
        with pytest.raises(m.ReleaseManagerError, match="unprivileged"):
            m._checked_isolated_mcp_builder("tcp://remote:2375")
    commands.assert_not_called()


@pytest.mark.parametrize("security,root,permitted", [
    (["name=rootless", "name=cgroupns"], "/home/owner/.local/share/docker", True),
    (["name=seccomp"], "/home/owner/.local/share/docker", False),
    (["name=rootless"], "/var/lib/docker", False),
])
def test_isolated_builder_requires_matching_unprivileged_socket_and_daemon(
    security, root, permitted,
):
    uri = "unix:///run/user/1000/mcp-builder.sock"
    sock = SimpleNamespace(st_uid=1000, st_mode=stat.S_IFSOCK | 0o660)
    runtime = SimpleNamespace(st_uid=1000, st_mode=stat.S_IFDIR | 0o700)
    def fake_stat(path):
        return runtime if str(path) == "/run/user/1000" else sock
    with patch.object(m.os, "getuid", return_value=1000), \
         patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(Path, "lstat", fake_stat), \
         patch.object(Path, "is_symlink", return_value=False), \
         patch.object(Path, "home", return_value=Path("/home/owner")), \
         patch.object(m, "run", return_value=json.dumps({
             "SecurityOptions": security, "DockerRootDir": root,
         })) as run:
        if permitted:
            assert m._checked_isolated_mcp_builder(uri) == uri
        else:
            with pytest.raises(m.ReleaseManagerError, match="not a verified rootless"):
                m._checked_isolated_mcp_builder(uri)
    run.assert_called_once()


def test_image_transfer_denies_substituted_source_or_destination_before_copy():
    with patch.object(m, "_docker_image_digest", side_effect=[OTHER]) as digest, \
         patch.object(m.subprocess, "Popen") as popen:
        with pytest.raises(m.ReleaseManagerError, match="source image identity"):
            m._transfer_verified_mcp_image("prod", "builder", SOURCE, BASE)
    popen.assert_not_called()
    with patch.object(m, "_docker_image_digest", side_effect=[BASE, OTHER]), \
         patch.object(m.subprocess, "Popen") as popen:
        with pytest.raises(m.ReleaseManagerError, match="destination tag"):
            m._transfer_verified_mcp_image("prod", "builder", SOURCE, BASE)
    popen.assert_not_called()


def test_image_transfer_streams_exact_docker_save_load_without_shell():
    producer = Mock()
    producer.stdout = io.BytesIO(b"immutable-layer-bytes")
    producer.returncode = 0
    producer.wait.return_value = 0
    consumer = Mock()
    consumer.returncode = 0
    consumer.communicate.return_value = (b"Loaded image", None)
    with patch.object(m, "_docker_image_digest", side_effect=[BASE, subprocess.CalledProcessError(1, ["docker", "inspect"]), BASE]), \
         patch.object(m.subprocess, "Popen", side_effect=[producer, consumer]) as pipes:
        m._transfer_verified_mcp_image("prod", "builder", SOURCE, BASE)
    assert pipes.call_count == 2
    assert pipes.call_args_list[0].args[0] == [
        "docker", "--host", "prod", "image", "save", SOURCE,
    ]
    assert pipes.call_args_list[1].args[0] == [
        "docker", "--host", "builder", "image", "load",
    ]
    assert pipes.call_args_list[1].kwargs["stdin"] is producer.stdout
    assert not any("shell" in x.kwargs for x in pipes.call_args_list)


def _prepare_mocks(*, labels=True, smoke_fails=False):
    calls = []
    def identify(host, ref):
        if ref == TAG and len([x for x in calls if x and "build" in x]) == 0:
            raise subprocess.CalledProcessError(1, ["docker", "inspect"])
        if ref == TAG:
            return IMAGE
        raise AssertionError((host, ref))
    def run(args, **kwargs):
        calls.append(args)
        if "run" in args and smoke_fails:
            raise subprocess.CalledProcessError(1, args)
        if "image" in args and "inspect" in args:
            sha = SHA if labels else "0"*40
            return json.dumps({"org.opencontainers.image.revision": sha,
                               "com.teamaot.jason.source_revision": sha})
        return ""
    return calls, identify, run


def test_isolated_build_emits_only_staged_artifact_and_still_requires_root():
    calls, identify, run = _prepare_mocks()
    repo, state = Path("/tmp/repo"), m.DEFAULT_STATE
    with patch.object(m, "_checked_isolated_mcp_builder", return_value=SOCK), \
         patch.object(m, "worktree", return_value=repo), \
         patch.object(m, "remove_worktree") as cleanup, \
         patch.object(m, "verified_mcp_preproduction_base", return_value=(SOURCE, BASE)), \
         patch.object(m, "_transfer_verified_mcp_image") as transfer, \
         patch.object(m, "_docker_image_digest", side_effect=identify), \
         patch.object(m, "run", side_effect=run), \
         patch.object(m.secrets, "token_hex", return_value="0123456789ab"), \
         patch.dict(m.os.environ, {"DOCKER_HOST": m.PRODUCTION_DOCKER_HOST}):
        result = m.prepare_isolated_mcp_artifact(repo, state, SHA, SOCK)
    assert result["status"] == "isolated_mcp_artifact_staged_not_release_eligible"
    assert result["candidate_image_digest"] == IMAGE
    assert result["root_stage_required"] and result["signed_teams_approval_required"]
    assert not result["production_container_modified"]
    assert transfer.call_count == 2
    assert transfer.call_args_list[0].args == (m.PRODUCTION_DOCKER_HOST, SOCK, SOURCE, BASE)
    assert transfer.call_args_list[1].args == (SOCK, m.PRODUCTION_DOCKER_HOST, TAG, IMAGE)
    assert any("build" in x and x[2] == SOCK for x in calls)
    assert any("run" in x and "--network" in x and x[x.index("--network")+1] == "none" for x in calls)
    assert not any("create" in x or "start" in x or "restart" in x for x in calls)
    cleanup.assert_called_once_with(repo, repo)


@pytest.mark.parametrize("labels,smoke_fails", [(False, False), (True, True)])
def test_failed_artifact_test_or_label_refuses_production_copy(labels, smoke_fails):
    calls, identify, run = _prepare_mocks(labels=labels, smoke_fails=smoke_fails)
    with patch.object(m, "_checked_isolated_mcp_builder", return_value=SOCK), \
         patch.object(m, "worktree", return_value=Path("/tmp/repo")), \
         patch.object(m, "remove_worktree") as cleanup, \
         patch.object(m, "verified_mcp_preproduction_base", return_value=(SOURCE, BASE)), \
         patch.object(m, "_transfer_verified_mcp_image") as transfer, \
         patch.object(m, "_docker_image_digest", side_effect=identify), \
         patch.object(m, "run", side_effect=run), \
         patch.object(m.secrets, "token_hex", return_value="0123456789ab"), \
         patch.dict(m.os.environ, {"DOCKER_HOST": m.PRODUCTION_DOCKER_HOST}):
        with pytest.raises((m.ReleaseManagerError, subprocess.CalledProcessError)):
            m.prepare_isolated_mcp_artifact(Path("/tmp/repo"), m.DEFAULT_STATE, SHA, SOCK)
    assert transfer.call_count == 1
    cleanup.assert_called_once()


def test_foreign_ambient_docker_host_fails_before_checkout_or_transfer():
    with patch.object(m, "_checked_isolated_mcp_builder", return_value=SOCK), \
         patch.object(m, "worktree") as checkout, \
         patch.object(m, "_transfer_verified_mcp_image") as transfer, \
         patch.dict(m.os.environ, {"DOCKER_HOST": SOCK}):
        with pytest.raises(m.ReleaseManagerError, match="ambient Docker"):
            m.prepare_isolated_mcp_artifact(Path("/tmp/repo"), m.DEFAULT_STATE, SHA, SOCK)
    checkout.assert_not_called()
    transfer.assert_not_called()



def test_existing_release_manager_mcp_build_reuses_configured_isolated_handoff():
    repo = Path("/tmp/reviewed-repo")
    state = m.DEFAULT_STATE
    ready = {
        "candidate_image_tag": TAG,
        "candidate_image_digest": IMAGE,
        "base_image_digest": BASE,
    }
    with patch.dict(m.os.environ, {"JASON_MCP_BUILDER_DOCKER_HOST": SOCK}), \
         patch.object(m, "prepare_isolated_mcp_artifact", return_value=ready) as prepare, \
         patch.object(m, "worktree") as legacy:
        result = m.build_mcp_candidate(repo, state, SHA)
    assert result == (TAG, IMAGE, BASE)
    prepare.assert_called_once_with(repo, state, SHA, SOCK)
    legacy.assert_not_called()
