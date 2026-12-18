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


# Native v3 scoped Root/Teams handoff; all provider and Docker calls below are
# mocked. The live Root authority remains installed and separately governed.
RELEASE = "release-" + SHA[:16]
OLD_MCP_SHA = "b" * 40
OLD_MCP_ID = "c" * 64


def _reviewed_mcp_intent():
    return {
        "schema_version": "1.0",
        "builder_host": SOCK,
        "review_source_sha": "d" * 40,
        "manifest": {
            "schema_version": "3.0",
            "profile": "mcp-routine-review-v1",
            "repository": "al-teamaot-com/jason",
            "protected_main_sha": "d" * 40,
            "reviewed_feature_sha": SHA,
            "candidate_sha": SHA,
            "rollback_sha": OLD_MCP_SHA,
            "release_id": RELEASE,
            "release_policy_sha256": "f" * 64,
            "projections": {
                "mcp-routine": {
                    "candidate_sha": SHA,
                    "rollback_sha": OLD_MCP_SHA,
                    "snapshot_ref": "refs/heads/prep/mcp-verified-review-20261205",
                    "changed_files": [
                        "implementation/mcp_service/src/jason_mcp/server.py",
                    ],
                    "patch_sha256": "e" * 64,
                },
            },
            "targets": [{
                "name": "jason-mcp-pilot",
                "projection": "mcp-routine",
                "candidate_image": None,
                "rollback_image": BASE,
                "rollback_revision": OLD_MCP_SHA,
                "rollback_container_id": OLD_MCP_ID,
            }],
            "standing_authority": False,
            "provider_writes_allowed": False,
            "protected_services": [
                "jason-pmv4-shadow-gateway", "jason-pmv4-ticket-core",
                "jason-runtime", "jason-teams-gateway", "openbao",
            ],
            "scope_sha256": None,
        },
        "profile": {
            "schema_version": "3.0",
            "profile": "mcp-routine-review-v1",
            "allowed_targets": ["jason-mcp-pilot"],
            "root_signed_approval_required": True,
            "preserve_release_policy": True,
            "manifest_sha256": None,
        },
    }


def _private_intent_dir(tmp_path, monkeypatch, spec=None):
    base = tmp_path / "offers"
    base.mkdir(mode=0o700)
    base.chmod(0o700)
    spec = spec or _reviewed_mcp_intent()
    file = base / (RELEASE + ".intent.json")
    file.write_text(json.dumps(spec))
    file.chmod(0o600)
    monkeypatch.setattr(m, "COORDINATED_OFFER_DIRECTORY", base)
    return base, file


def _verified_live_mcp():
    return {"revision": OLD_MCP_SHA, "image_id": BASE,
            "container_id": OLD_MCP_ID}


def _review_accepted(_repo, manifest, _profile):
    return {"status": "coordinated_source_admitted_not_production_eligible",
            "scope_sha256": manifest["scope_sha256"],
            "manifest_sha256": m._coordinated_digest(manifest)}


def _root_and_issuer(args, **_):
    if args[:2] == ["/usr/bin/sudo", "-n"]:
        offer = json.loads((m.COORDINATED_OFFER_DIRECTORY / (RELEASE + ".json")).read_text())
        manifest = offer["manifest"]
        return json.dumps({
            "status": "native_coordinated_eligible_not_approved",
            "scope_sha256": manifest["scope_sha256"],
            "candidate_sha": SHA,
            "owner_approval_recorded": False,
        })
    if args[:3] == ["docker", "--host", m.PRODUCTION_DOCKER_HOST]:
        approval = args[args.index("--request-id") + 1]
        return json.dumps({
            "approval_id": "planapproval-objective-" + approval,
            "status": "awaiting_approval", "delivered": True,
        })
    raise AssertionError("unexpected native action: " + repr(args))


def test_existing_native_root_offer_handoff_from_reviewed_intent(tmp_path, monkeypatch):
    base, file = _private_intent_dir(tmp_path, monkeypatch)
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "_review_mcp_offer_source", side_effect=_review_accepted) as review, \
         patch.object(m, "_coordinated_current_mcp", return_value=_verified_live_mcp()), \
         patch.object(m, "_checked_isolated_mcp_builder", return_value=SOCK), \
         patch.object(m, "prepare_isolated_mcp_artifact", return_value={
             "candidate_image_digest": IMAGE,
         }) as build, \
         patch.object(m, "run", side_effect=_root_and_issuer) as actions:
        result = m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
        assert result["status"] == "root_staged_waiting_for_original_signed_teams"
        assert result["candidate_image_digest"] == IMAGE
        assert result["production_container_modified"] is False
        assert result["provider_writes"] is False
        assert result["host_image_cache_staged"] is True
        assert result["owner_approval_recorded"] is False
        assert result["approval_id"].startswith("planapproval-objective-")
        assert build.call_count == 1
        assert review.call_count == 2  # before build and before Root stage
        offerfile = base / (RELEASE + ".json")
        assert offerfile.is_file()
        assert stat.S_IMODE(offerfile.stat().st_mode) == 0o600
        offer = json.loads(offerfile.read_text())
        assert offer["manifest"]["targets"][0]["candidate_image"] == IMAGE
        assert offer["profile"]["manifest_sha256"] == m._coordinated_digest(offer["manifest"])
        assert result["scope_sha256"] == offer["manifest"]["scope_sha256"]
        # Re-invoking is idempotent for build: the immutable offer is used,
        # original Teams issuer sees the same deterministic request ID.
        again = m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
        assert again == result
        assert build.call_count == 1
        assert actions.call_count == 4


@pytest.mark.parametrize("mutation,error", [
    ("source", "MCP reviewed source identity changed"),
    ("target", "MCP-only reviewed intent scope invalid"),
    ("profile", "MCP-only reviewed intent scope invalid"),
    ("writes", "MCP-only reviewed intent scope invalid"),
    ("premature_digest", "MCP-only reviewed intent scope invalid"),
])
def test_mcp_intent_invalid_scope_denied_before_any_builder(
    tmp_path, monkeypatch, mutation, error,
):
    spec = _reviewed_mcp_intent()
    if mutation == "source":
        spec["manifest"]["release_id"] = "release-" + "0" * 16
    elif mutation == "target":
        spec["manifest"]["targets"][0]["name"] = "jason-runtime"
    elif mutation == "profile":
        spec["profile"]["root_signed_approval_required"] = False
    elif mutation == "writes":
        spec["manifest"]["provider_writes_allowed"] = True
    else:
        spec["manifest"]["targets"][0]["candidate_image"] = IMAGE
    _private_intent_dir(tmp_path, monkeypatch, spec)
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "_review_mcp_offer_source") as review, \
         patch.object(m, "prepare_isolated_mcp_artifact") as build, \
         patch.object(m, "run") as actions:
        with pytest.raises(m.ReleaseManagerError, match=error):
            m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
    review.assert_not_called()
    build.assert_not_called()
    actions.assert_not_called()


def test_mcp_intent_source_rejected_before_builder_cache_or_root(tmp_path, monkeypatch):
    _private_intent_dir(tmp_path, monkeypatch)
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "_review_mcp_offer_source",
                      side_effect=m.ReleaseManagerError("source not reviewed")), \
         patch.object(m, "prepare_isolated_mcp_artifact") as build, \
         patch.object(m, "run") as actions:
        with pytest.raises(m.ReleaseManagerError, match="source not reviewed"):
            m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
    build.assert_not_called()
    actions.assert_not_called()


def test_mcp_intent_stale_baseline_denied_before_build(tmp_path, monkeypatch):
    _private_intent_dir(tmp_path, monkeypatch)
    stale = _verified_live_mcp()
    stale["revision"] = SHA
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "_review_mcp_offer_source", side_effect=_review_accepted), \
         patch.object(m, "_coordinated_current_mcp", return_value=stale), \
         patch.object(m, "prepare_isolated_mcp_artifact") as build, \
         patch.object(m, "run") as actions:
        with pytest.raises(m.ReleaseManagerError, match="rollback baseline"):
            m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
    build.assert_not_called()
    actions.assert_not_called()


def test_mcp_reviewed_intent_custody_refuses_symlinks(tmp_path, monkeypatch):
    base, file = _private_intent_dir(tmp_path, monkeypatch)
    file.rename(base / "original.json")
    file.symlink_to(base / "original.json")
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "prepare_isolated_mcp_artifact") as build:
        with pytest.raises(m.ReleaseManagerError, match="custody"):
            m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
    build.assert_not_called()


@pytest.mark.parametrize("kind", ["root_wrong_scope", "issuer_denied"])
def test_mcp_root_or_original_teams_decision_failure_never_claims_complete(
    tmp_path, monkeypatch, kind,
):
    _private_intent_dir(tmp_path, monkeypatch)
    def fail(args, **kwargs):
        value = json.loads(_root_and_issuer(args, **kwargs))
        if kind == "root_wrong_scope" and args[0] == "/usr/bin/sudo":
            value["scope_sha256"] = "0" * 64
        if kind == "issuer_denied" and args[0] == "docker":
            value["delivered"] = False
        return json.dumps(value)
    with patch.object(m.os, "geteuid", return_value=1000), \
         patch.object(m, "_review_mcp_offer_source", side_effect=_review_accepted), \
         patch.object(m, "_coordinated_current_mcp", return_value=_verified_live_mcp()), \
         patch.object(m, "_checked_isolated_mcp_builder", return_value=SOCK), \
         patch.object(m, "prepare_isolated_mcp_artifact",
                      return_value={"candidate_image_digest": IMAGE}), \
         patch.object(m, "run", side_effect=fail):
        with pytest.raises(m.ReleaseManagerError, match=(
            "Root did not stage|original signed Teams issuer")):
            m.stage_reviewed_mcp_intent(Path("/tmp/repo"), tmp_path, RELEASE, SOCK)
