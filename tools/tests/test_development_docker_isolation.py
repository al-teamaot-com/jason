"""Fail-closed, provider-neutral development Docker isolation contracts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
import io
import importlib.util
import os
import pwd
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[2]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


isolation = load("development_docker_isolation_contract", "tools/ci/require_isolated_docker.py")
pipeline = load("engineering_pipeline_isolation_contract", "tools/engineering_pipeline.py")


class DockerBoundaryTests(unittest.TestCase):
    def test_engineering_stage_forces_rootless_without_inheriting_prod_context(self):
        base = {"DOCKER_HOST": "unix:///run/docker.sock", "DOCKER_CONTEXT": "production",
                "DOCKER_TLS_VERIFY": "1", "DOCKER_CERT_PATH": "/home/al/.docker/certs",
                "SENTINEL": "keep"}
        new = pipeline.development_docker_environment(base, uid=1000)
        self.assertEqual(new["DOCKER_HOST"], "unix:///run/user/1000/docker.sock")
        self.assertEqual(new["JASON_DEVELOPMENT_DOCKER_ISOLATION"], "rootless_required")
        self.assertNotIn("DOCKER_CONTEXT", new)
        self.assertNotIn("DOCKER_TLS_VERIFY", new)
        self.assertNotIn("DOCKER_CERT_PATH", new)
        self.assertEqual(new["SENTINEL"], "keep")
        self.assertEqual(base["DOCKER_HOST"], "unix:///run/docker.sock")

    def test_root_uid_not_allowed_for_ordinary_development(self):
        with self.assertRaises(ValueError):
            pipeline.development_docker_environment({}, uid=0)

    def test_denied_development_environment_does_not_crash_control_pipeline(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            calls = []
            def fake(argv, **kwargs):
                calls.append(Path(argv[1]).stem)
                return subprocess.CompletedProcess(argv, 0)
            with patch.object(pipeline, "development_docker_environment",
                              side_effect=ValueError("untrusted effective UID")):
                result = pipeline.run_pipeline(
                    scripts=base / "tools", repo=base / "repo",
                    spool=base / "spool", release_state=base / "releases",
                    runner=fake,
                )
            self.assertEqual(result["status"], "degraded")
            self.assertEqual(result["failure_domain"], "engineering_operations")
            self.assertEqual(result["stages"]["support_repair"]["reason"],
                             "development_isolation_denied")
            self.assertEqual(result["stages"]["development"]["status"],
                             "skipped_dependency")
            self.assertIn("release_breaker_recovery_manager", calls)
            self.assertEqual(pipeline.service_exit_code(result), 0)

    def test_no_production_daemon_or_context_even_with_forged_actions(self):
        for bad in (
            {"DOCKER_HOST": "unix:///run/docker.sock"},
            {"DOCKER_HOST": "tcp://127.0.0.1:2375"},
            {"DOCKER_HOST": "unix:///run/user/1000/docker.sock",
             "DOCKER_CONTEXT": "production"},
            {"GITHUB_ACTIONS": "true", "GITHUB_WORKSPACE": "/tmp/forge",
             "RUNNER_OS": "Linux", "DOCKER_HOST": "unix:///run/docker.sock"},
        ):
            with self.subTest(bad=bad), self.assertRaises(isolation.IsolationError):
                isolation.safe_endpoint(bad, uid=1000, markers_present=True)

    def test_missing_rootless_socket_blocks_before_daemon_contact(self):
        with self.assertRaises(isolation.IsolationError):
            isolation.safe_endpoint(
                {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"},
                uid=1000, markers_present=True,
                socket_stat=lambda _: (_ for _ in ()).throw(FileNotFoundError()),
            )

    def test_missing_socket_returns_stable_diagnostic_without_daemon_contact(self):
        with self.assertRaises(isolation.IsolationError) as caught:
            isolation.safe_endpoint(
                {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"},
                uid=1000, markers_present=True,
                socket_stat=lambda _: (_ for _ in ()).throw(FileNotFoundError()),
            )
        self.assertEqual(caught.exception.code, "rootless_socket_missing")
        result = isolation.blocker_diagnostics(
            caught.exception,
            find=lambda tool: "/usr/bin/docker" if tool == "docker" else None,
        )
        self.assertEqual(result["code"], "rootless_socket_missing")
        self.assertEqual(result["next_action"], "review_rootless_user_backend_setup")
        self.assertEqual(result["missing_components"], "uidmap")

    def test_no_external_network_binary_does_not_imply_missing_backend(self):
        # RootlessKit can supply gvisor-tap-vsock without a separate binary.
        details = isolation.blocker_diagnostics(
            isolation.IsolationError("rootless_socket_missing", "not running"),
            find=lambda tool: "/usr/bin/" + tool if tool in (
                "docker", "newuidmap", "newgidmap", "rootlesskit"
            ) else None,
        )
        self.assertEqual(details["missing_components"], "none")

    def test_rootless_diagnostic_does_not_demand_uidmap_if_tools_are_present(self):
        detail = isolation.blocker_diagnostics(
            isolation.IsolationError("rootless_socket_missing", "not running"),
            find=lambda tool: "/usr/bin/" + tool if tool in (
                "docker", "newuidmap", "newgidmap", "slirp4netns"
            ) else None,
        )
        self.assertEqual(detail["missing_components"], "none")

    def test_check_only_reports_stable_denial_code_and_still_exits_three(self):
        from unittest.mock import patch
        with patch.object(isolation, "verify_backend", side_effect=isolation.IsolationError(
            "rootless_socket_untrusted", "unsafe socket")), patch.object(
                isolation.sys, "argv", ["require_isolated_docker.py", "--check-only"]):
            buffer = io.StringIO()
            with redirect_stderr(buffer):
                code = isolation.main()
        self.assertEqual(code, 3)
        self.assertIn("DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=IsolationError",
                      buffer.getvalue())
        self.assertIn("code=rootless_socket_untrusted", buffer.getvalue())
        self.assertIn("next_action=investigate_socket_identity", buffer.getvalue())
        self.assertNotIn("unsafe socket", buffer.getvalue())

    def test_backend_probe_timeout_keeps_fail_closed(self):
        from unittest.mock import patch
        with patch.object(isolation, "verify_backend", side_effect=subprocess.TimeoutExpired(
            ["docker", "info"], 12)), patch.object(
                isolation.sys, "argv", ["require_isolated_docker.py", "--check-only"]):
            buffer = io.StringIO()
            with redirect_stderr(buffer):
                code = isolation.main()
        self.assertEqual(code, 3)
        self.assertIn("code=backend_probe_failed", buffer.getvalue())

    def test_symlink_or_foreign_socket_refused(self):
        good = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
        p = Path("/run/user/1000/docker.sock")
        for metadata, resolved in (
            (SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=1000), p),
            (SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=0), p),
            (SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=1000), Path("/run/docker.sock")),
        ):
            with self.subTest(metadata=metadata, resolved=resolved):
                with self.assertRaises(isolation.IsolationError):
                    isolation.safe_endpoint(
                        good, uid=1000, markers_present=True,
                        socket_stat=lambda _: metadata,
                        socket_resolve=lambda _: resolved,
                    )

    def test_rootless_host_attestation_mandatory(self):
        good = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock", "USER": "al"}
        metadata = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=1000)
        p = Path("/run/user/1000/docker.sock")
        old_stat, old_resolve = isolation.Path.lstat, isolation.Path.resolve
        def mock_stat(obj):
            if obj == p: return metadata
            return old_stat(obj)
        def mock_resolve(obj, *args, **kwargs):
            if obj == p: return p
            return old_resolve(obj, *args, **kwargs)
        from unittest.mock import patch
        with patch.object(isolation.Path, "lstat", mock_stat), patch.object(
            isolation.Path, "resolve", mock_resolve
        ), patch.object(isolation, "production_socket_accessible", return_value=False):
            def runner(argv, **kwargs):
                self.assertEqual(argv[:3], ["docker", "--host", good["DOCKER_HOST"]])
                self.assertEqual(kwargs["env"]["DOCKER_HOST"], good["DOCKER_HOST"])
                return subprocess.CompletedProcess(
                    argv, 0, '["name=seccomp,profile=builtin","name=rootless"]\n' +
                    pwd.getpwuid(1000).pw_dir + '/.local/share/docker\n', ""
                )
            result = isolation.verify_backend(
                good, uid=1000, marker_test=True, runner=runner
            )
            self.assertEqual(result["mode"], "local_rootless")
            def rootful(argv, **kwargs):
                return subprocess.CompletedProcess(argv, 0, '["name=seccomp"]\n/var/lib/docker\n', "")
            with self.assertRaises(isolation.IsolationError) as caught:
                isolation.verify_backend(good, uid=1000, marker_test=True, runner=rootful)
            self.assertEqual(caught.exception.code, "rootless_attestation_failed")

    def test_production_socket_access_never_admitted_as_rootless(self):
        from unittest.mock import patch
        good = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
        metadata = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=1000)
        with patch.object(isolation, "safe_endpoint", return_value=good["DOCKER_HOST"]), \
             patch.object(isolation, "production_socket_accessible", return_value=True):
            def prohibited_docker_call(*args, **kwargs):
                self.fail("must reject unsafe host before contacting Docker daemon")
            with self.assertRaises(isolation.IsolationError) as caught:
                isolation.verify_backend(good, uid=1000, marker_test=True,
                                         runner=prohibited_docker_call)
            self.assertEqual(caught.exception.code, "production_socket_accessible")
        detail = isolation.blocker_diagnostics(caught.exception)
        self.assertEqual(detail["next_action"],
                         "isolate_engineering_service_identity_from_production_docker")

    def test_production_socket_probe_does_not_contact_daemon(self):
        from unittest.mock import patch
        with patch.object(isolation.Path, "stat", return_value=SimpleNamespace(
            st_mode=stat.S_IFSOCK | 0o660)), patch.object(
                isolation, "PRODUCTION_DOCKER_SOCKETS", (Path("/run/docker.sock"),)):
            checks = []
            def access(path, mode):
                checks.append((path, mode))
                return True
            self.assertTrue(isolation.production_socket_accessible(socket_access=access))
            self.assertEqual(checks, [(Path("/run/docker.sock"), os.W_OK)])

    def test_readiness_reports_independent_blockers_without_contacting_daemon(self):
        env = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
        report = isolation.inspect_local_prerequisites(
            env, uid=1000,
            socket_stat=lambda _: (_ for _ in ()).throw(FileNotFoundError()),
            production_access_check=lambda: True,
            binary_lookup=lambda name: "/usr/bin/docker" if name == "docker" else None,
        )
        self.assertEqual(report["status"], "blocked")
        self.assertIs(report["backend_verified"], False)
        self.assertEqual(report["missing_components"], ["uidmap"])
        self.assertEqual([x["code"] for x in report["blockers"]],
                         ["rootless_socket_missing", "production_socket_accessible"])
        self.assertEqual(report["effective_uid"], 1000)

    def test_readiness_all_prerequisites_never_claims_backend_pass(self):
        env = {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}
        path = Path("/run/user/1000/docker.sock")
        socket = SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=1000)
        report = isolation.inspect_local_prerequisites(
            env, uid=1000, socket_stat=lambda _: socket,
            socket_resolve=lambda _: path,
            production_access_check=lambda: False,
            binary_lookup=lambda _: "/usr/bin/expected-tool",
        )
        self.assertEqual(report["status"], "attestation_required")
        self.assertIs(report["backend_verified"], False)
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["missing_components"], [])

    def test_readiness_probe_denial_fails_closed_without_changing_endpoint(self):
        report = isolation.inspect_local_prerequisites(
            {"DOCKER_HOST": "unix:///run/docker.sock"}, uid=1000,
            production_access_check=lambda: (_ for _ in ()).throw(PermissionError()),
            binary_lookup=lambda _: "/usr/bin/expected-tool",
        )
        self.assertEqual([x["code"] for x in report["blockers"]],
                         ["invalid_endpoint", "production_socket_probe_denied"])
        self.assertEqual(report["status"], "blocked")

    def test_cli_local_readiness_never_returns_success_when_unverified(self):
        from unittest.mock import patch
        report = {"status": "blocked", "backend_verified": False,
                  "blockers": [{"code": "production_socket_accessible"}],
                  "missing_components": ["uidmap"]}
        with patch.object(isolation, "inspect_local_prerequisites", return_value=report), \
             patch.object(isolation, "verify_backend", side_effect=AssertionError(
                 "readiness inspection must not probe a Docker daemon")), \
             patch.object(isolation.sys, "argv", ["require_isolated_docker.py", "--inspect-local"]):
            capture = io.StringIO()
            from contextlib import redirect_stdout
            with redirect_stdout(capture):
                result = isolation.main()
        self.assertEqual(result, 3)
        self.assertIn('"backend_verified":false', capture.getvalue())
        self.assertNotIn("ISOLATION=PASS", capture.getvalue())
        with patch.object(isolation, "inspect_local_prerequisites", return_value={
            "status": "attestation_required", "backend_verified": False,
            "blockers": [], "missing_components": [],
        }), patch.object(isolation.sys, "argv", ["require_isolated_docker.py", "--inspect-local"]):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(isolation.main(), 4)

    def test_disposable_host_accepts_only_explicit_hosted_runner(self):
        def fake(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, '["name=seccomp"]\n/var/lib/docker\n', "")
        ci = {"GITHUB_ACTIONS": "true", "GITHUB_WORKSPACE": "/home/runner/work/jason",
              "RUNNER_OS": "Linux"}
        self.assertEqual(
            isolation.verify_backend(ci, uid=1001, marker_test=False, runner=fake)["mode"],
            "github_disposable"
        )
        with self.assertRaises(isolation.IsolationError):
            isolation.verify_backend(ci, uid=1001, marker_test=True, runner=fake)

    def test_independent_hosted_runners_may_share_cloned_docker_id(self):
        def receipt(workstream, runner, boot):
            return {
                "schema_version": "2.0", "workstream": workstream,
                "runner_name": runner, "runner_boot_id_sha256": boot * 64,
                "runner_os": "Linux", "docker_endpoint": "unix:///var/run/docker.sock",
                "local_docker_socket_verified": True,
                "production_host_markers_absent": True,
                "disposable_container_verified": True,
                "docker_id": "same-image-cloned-daemon-id",
                "github_sha": "a" * 40,
            }
        rows = [receipt("teams", "hosted-a", "1"),
                receipt("operations", "hosted-b", "2")]
        expected = frozenset({"teams", "operations"})
        # A fixed VM image can carry the same Docker ID on different hosts.
        self.assertIsNone(isolation.verify_independent_workstream_receipts(
            rows, expected_workstreams=expected))
        from copy import deepcopy
        for change in (
            {"runner_boot_id_sha256": "1" * 64},
            {"docker_endpoint": "tcp://remote:2375"},
            {"local_docker_socket_verified": False},
            {"production_host_markers_absent": False},
            {"github_sha": "b" * 40},
        ):
            forged = deepcopy(rows)
            forged[1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                isolation.verify_independent_workstream_receipts(
                    forged, expected_workstreams=expected)

    def test_stage_scoping_preserves_independent_root_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            calls = {}
            def fake(argv, **kwargs):
                name = Path(argv[1]).stem
                calls[name] = kwargs
                return subprocess.CompletedProcess(argv, 0)
            pipeline.run_pipeline(
                scripts=base / "tools", repo=base / "repo",
                spool=base / "spool", release_state=base / "release",
                runner=fake,
            )
            mapping = {s.script.replace(".py", ""): s.name for s in pipeline.STAGES}
            for script, opts in calls.items():
                if mapping[script] in pipeline.ISOLATABLE_WORK_STAGES:
                    self.assertIn("env", opts, script)
                    self.assertEqual(
                        opts["env"]["DOCKER_HOST"],
                        f"unix:///run/user/{os.getuid()}/docker.sock"
                    )
                else:
                    self.assertNotIn("env", opts, script)

    def test_parallel_worktrees_have_independent_file_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(repo), *args],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()
            git("init", "-b", "main")
            (repo / "readme.txt").write_text("trusted baseline\n")
            git("add", ".")
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test",
                            "-c", "user.email=test@example.invalid",
                            "commit", "-m", "baseline"], check=True, capture_output=True)
            before = git("rev-parse", "HEAD")
            dirs = [base / "team-a", base / "team-b"]
            for i, path in enumerate(dirs):
                git("worktree", "add", "-b", f"dev-{i}", str(path))
            def work(i):
                path = dirs[i]
                (path / f"change-{i}.txt").write_text(f"workstream-{i}\n")
                return (
                    (path / "readme.txt").read_text(),
                    (path / f"change-{i}.txt").read_text(),
                    (path / f"change-{1-i}.txt").exists(),
                )
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(work, range(2)))
            self.assertEqual([row[0] for row in outcomes], ["trusted baseline\n"] * 2)
            self.assertEqual([row[1] for row in outcomes], ["workstream-0\n", "workstream-1\n"])
            self.assertFalse(any(row[2] for row in outcomes))
            self.assertEqual(git("rev-parse", "HEAD"), before)
            self.assertEqual(git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
