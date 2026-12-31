import importlib.util
import contextlib
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "tools" / "release_manager_gate.py"
RUNNER_PATH = ROOT / "tools" / "release_manager_host_runner.py"

gate_spec = importlib.util.spec_from_file_location("release_manager_gate", GATE_PATH)
gate_module = importlib.util.module_from_spec(gate_spec)
assert gate_spec.loader is not None
sys.modules["release_manager_gate"] = gate_module
gate_spec.loader.exec_module(gate_module)

runner_spec = importlib.util.spec_from_file_location("release_manager_host_runner", RUNNER_PATH)
runner = importlib.util.module_from_spec(runner_spec)
assert runner_spec.loader is not None
sys.modules["release_manager_host_runner"] = runner
runner_spec.loader.exec_module(runner)

SHA_A = "a" * 40
SHA_B = "b" * 40


# Never allow the giant release-manager unit suite to reload a LIVE user
# systemd manager. The actual guard is tested separately below with a fake bus.
REAL_WORKER_ADMISSION_GUARD = runner.temporary_worker_admission_gate


# Legacy unittest CI imports this module without pytest installed. The
# simulated release tests must not contact the live user-systemd bus.
runner.temporary_worker_admission_gate = lambda: contextlib.nullcontext()


def test_native_worker_admission_guard_installs_and_removes_runtime_only_dropin(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace
    runtime = tmp_path / 'run'
    user_unit_root = runtime / 'systemd' / 'user'
    user_unit_root.mkdir(parents=True)
    calls = []
    monkeypatch.setattr(runner, 'user_systemd_env',
                        lambda: {'XDG_RUNTIME_DIR': str(runtime),
                                 'DBUS_SESSION_BUS_ADDRESS': 'unit-test:offline'})

    def fake_run(args, **kwargs):
        assert args == ['systemctl', '--user', 'daemon-reload']
        assert kwargs['env']['XDG_RUNTIME_DIR'] == str(runtime)
        calls.append(args)
        return SimpleNamespace(returncode=0, stderr='')

    monkeypatch.setattr(runner.subprocess, 'run', fake_run)
    dropin = (user_unit_root / 'jason-support-repair-worker.service.d'
              / '90-pmv3-locked-transaction-admission.conf')
    with REAL_WORKER_ADMISSION_GUARD():
        assert dropin.is_file()
        content = dropin.read_text()
        assert '[Service]\nExecCondition=/usr/bin/python3 ' in content
        assert 'tools/pmv3_worker_release_gate.py' in content
        assert dropin.stat().st_mode & 0o777 == 0o600
    assert not dropin.exists()
    assert len(calls) == 2


def test_native_worker_admission_guard_restores_on_deploy_exception(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace
    runtime = tmp_path / 'run'
    (runtime / 'systemd' / 'user').mkdir(parents=True)
    monkeypatch.setattr(runner, 'user_systemd_env',
                        lambda: {'XDG_RUNTIME_DIR':str(runtime)})
    reloads = []
    monkeypatch.setattr(runner.subprocess, 'run',
                        lambda args, **kw: (reloads.append(args),
                                            SimpleNamespace(returncode=0,stderr=''))[1])
    with pytest.raises(RuntimeError, match='deployment failed'):
        with REAL_WORKER_ADMISSION_GUARD():
            raise RuntimeError('deployment failed')
    assert not (runtime / 'systemd/user/jason-support-repair-worker.service.d').exists()
    assert len(reloads) == 2



# The unit tests below use synthetic releases. Only the retention tests
# supply container listings, and no fixture needs access to a Docker host.
empty_rollback_inventory = patch.object(runner, "reconcile_stopped_rollback_retention", new=lambda: 0)


class ReleaseManagerHostRunnerTests(unittest.TestCase):
    def test_manual_scope_reviewer_is_protected_production_control_core(self):
        import fnmatch
        import json
        path = "tools/manual_release_scope.py"
        policy = json.loads((ROOT / "config/release-manager-policy.json").read_text())
        for change_class in ("feature", "support", "todo", "release_blocker"):
            self.assertEqual(runner.classify_change_risk(change_class, [path]),
                             "production_control_core")
        self.assertTrue(any(fnmatch.fnmatch(path, pattern)
                            for pattern in policy["protected_core_globs"]))

    def test_root_host_reconciliation_is_always_production_control_core(self):
        for path in (
            "tools/reconcile_production_host_services.sh",
            "tools/reconcile_managed_unit_delta.py",
            "tools/release_exporter_port_guard.py",
        ):
            for change_class in ("support", "release_blocker", "todo", "feature"):
                self.assertEqual(
                    runner.classify_change_risk(change_class, [path]),
                    "production_control_core",
                )

    def test_integration_queue_controller_is_production_control_core(self):
        import fnmatch
        import json
        policy = json.loads((ROOT / "config/release-manager-policy.json").read_text())
        path = "tools/pmv3_integration_queue.py"
        for change_class in ("feature", "support", "todo", "release_blocker"):
            self.assertEqual(runner.classify_change_risk(change_class, [path]),
                             "production_control_core")
        self.assertTrue(any(fnmatch.fnmatch(path, pattern)
                            for pattern in policy["protected_core_globs"]))

    def test_runtime_image_and_build_context_are_protected_core(self):
        import fnmatch
        import json
        policy = json.loads((ROOT / "config/release-manager-policy.json").read_text())
        for path in ("infrastructure/jason-runtime/Dockerfile", ".dockerignore"):
            self.assertEqual(
                runner.classify_change_risk("feature", [path]),
                "production_control_core",
            )
            self.assertTrue(
                any(fnmatch.fnmatch(path, pattern)
                    for pattern in policy["protected_core_globs"])
            )

    def test_owner_release_approval_code_is_protected_control_core(self):
        import json
        policy = json.loads((ROOT / "config/release-manager-policy.json").read_text())
        import fnmatch
        names = (
            "implementation/runtime_service/src/jason_runtime/mobile_release_approval.py",
            "implementation/runtime_service/src/jason_runtime/universal_teams_approval.py",
            "tools/release_mobile_approval_consumer.py",
            "implementation/runtime_service/src/jason_runtime/playbook_autonomy_review.py",
            "implementation/connectors/microsoft_graph/teams_approval_channel.py",
        )
        for name in names:
            self.assertEqual(runner.classify_change_risk("feature", [name]), "production_control_core")
            self.assertTrue(any(fnmatch.fnmatch(name, pat) for pat in policy["protected_core_globs"]))

    def test_owner_approval_status_notice_does_not_imply_teams_card_or_release(self):
        import inspect
        source = inspect.getsource(runner.promote_eligible)
        self.assertIn("STATUS ONLY - NOT AN APPROVAL CARD", source)
        self.assertIn("BLOCKED: no actionable Teams approval is enabled", source)
        self.assertIn("Only a separate", source)
        self.assertIn("authenticated owner Approve click", source)
        self.assertIn("this notice", source.casefold())
        self.assertIn("owner_action=owner_instruction", source)
        self.assertIn("if owner_teams_eligible:", source)

    def test_live_owner_release_mode_does_not_trust_policy_file_alone(self):
        expected = {"inspect": {"Config": {"Env": [
            "SAFE_CONSOLE=silent",
            "JASON_RELEASE_MOBILE_APPROVAL_MODE=owner_reviewed",
        ]}}}
        self.assertEqual(runner.live_release_mobile_approval_mode(expected), "owner_reviewed")
        expected["inspect"]["Config"]["Env"][-1] = "JASON_RELEASE_MOBILE_APPROVAL_MODE=owner_only_pilot"
        self.assertEqual(runner.live_release_mobile_approval_mode(expected), "owner_only_pilot")
        for values in (
            [], ["JASON_RELEASE_MOBILE_APPROVAL_MODE=off"],
            ["JASON_RELEASE_MOBILE_APPROVAL_MODE=unexpected"],
            ["JASON_RELEASE_MOBILE_APPROVAL_MODE=owner_reviewed"] * 2,
        ):
            self.assertEqual(
                runner.live_release_mobile_approval_mode({"inspect": {"Config": {"Env": values}}}),
                "off",
            )

    def test_runtime_candidate_build_requires_nonroot_offline_import_smoke(self):
        from unittest.mock import call
        repo = Path("/tmp/jason-source")
        state = Path("/tmp/jason-preproduction")
        checkout = state / "private-git-worktree"
        tag = "jason-runtime:release-" + SHA_A[:12] + "-a1b2c3d4e5f6"
        with (patch.object(runner.secrets, "token_hex", return_value="a1b2c3d4e5f6"),
              patch.object(runner, "worktree", return_value=checkout) as worktree,
              patch.object(runner, "run") as invoke,
              patch.object(runner, "image_id", return_value="sha256:verified") as image,
              patch.object(runner, "remove_worktree") as cleanup):
            actual = runner.build_candidate(repo, state, SHA_A)
        self.assertEqual(actual, (tag, "sha256:verified"))
        worktree.assert_called_once_with(repo, state, SHA_A)
        cleanup.assert_called_once_with(repo, checkout)
        image.assert_called_once_with(tag)
        commands = [entry.args[0] for entry in invoke.call_args_list]
        self.assertEqual(len(commands), 2)
        self.assertEqual(commands[0][:2], ["docker", "build"])
        self.assertEqual(commands[0][-1], str(checkout))
        smoke = commands[1]
        self.assertEqual(smoke[:5], ["timeout", "--signal=TERM", "--kill-after=5s",
                                     "45s", "docker"])
        self.assertIn("--network", smoke)
        self.assertEqual(smoke[smoke.index("--network") + 1], "none")
        self.assertIn("--read-only", smoke)
        self.assertIn("--cap-drop", smoke)
        self.assertEqual(smoke[smoke.index("--cap-drop") + 1], "ALL")
        self.assertEqual(smoke[smoke.index("--user") + 1], "1000:1000")
        self.assertEqual(smoke[smoke.index("--entrypoint") + 1], "python")
        self.assertIn("from usage_ledger.ledger import SQLiteUsageLedger", smoke[-1])
        self.assertIn("import jason_runtime.main", smoke[-1])
        self.assertEqual(smoke[-2], "-c")
        self.assertEqual(smoke[-3], tag)

    def test_separate_build_attempts_cannot_overwrite_prior_runtime_or_mcp_tags(self):
        repo = Path("/tmp/jason-source")
        state = Path("/tmp/jason-preproduction")
        checkout = state / "private-git-worktree"
        with (patch.object(runner.secrets, "token_hex", side_effect=[
                  "111111111111", "222222222222", "333333333333", "444444444444"]),
              patch.object(runner, "worktree", return_value=checkout),
              patch.object(runner, "run"),
              patch.object(runner, "image_id", side_effect=lambda ref: (
                  "sha256:d709ca54b66d41e22bd1f67782cd5f6d681c4337bffb359b632523762a27788a"
                  if ref == "jason-mcp:generic-governed-8f1e864947a2" else "sha256:verified")),
              patch.object(runner, "remove_worktree")):
            runtime1, _ = runner.build_candidate(repo, state, SHA_A)
            runtime2, _ = runner.build_candidate(repo, state, SHA_A)
            mcp1, _, _ = runner.build_mcp_candidate(repo, state, SHA_A)
            mcp2, _, _ = runner.build_mcp_candidate(repo, state, SHA_A)
        self.assertNotEqual(runtime1, runtime2)
        self.assertNotEqual(mcp1, mcp2)
        self.assertTrue(runtime1.startswith("jason-runtime:release-" + SHA_A[:12] + "-"))
        self.assertTrue(mcp1.startswith("jason-mcp:release-" + SHA_A[:12] + "-"))

    def test_failed_runtime_import_smoke_cannot_admit_candidate(self):
        repo = Path("/tmp/jason-source")
        state = Path("/tmp/jason-preproduction")
        checkout = state / "private-git-worktree"
        build = None
        with (patch.object(runner, "worktree", return_value=checkout),
              patch.object(runner, "run") as invoke,
              patch.object(runner, "image_id") as image,
              patch.object(runner, "remove_worktree") as cleanup):
            invoke.side_effect = [
                None,
                subprocess.CalledProcessError(1, ["docker", "run"]),
            ]
            with self.assertRaises(subprocess.CalledProcessError):
                runner.build_candidate(repo, state, SHA_A)
        self.assertEqual(invoke.call_count, 2)
        image.assert_not_called()
        cleanup.assert_called_once_with(repo, checkout)

    def test_release_id_is_deterministic(self):
        self.assertEqual(runner.record_id(SHA_A), "release-" + "a" * 16)

    def test_production_window_is_continuous_24x7(self):
        for observed in (
            datetime(2026, 10, 5, 13, 0, tzinfo=timezone.utc),
            datetime(2026, 10, 5, 21, 0, tzinfo=timezone.utc),
            datetime(2026, 10, 6, 9, 0, tzinfo=timezone.utc),
            datetime(2026, 10, 6, 20, 59, tzinfo=timezone.utc),
            datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc),
        ):
            self.assertTrue(runner.production_window_open(observed))

    def test_production_window_rejects_naive_time(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            runner.production_window_open(datetime(2026, 10, 5, 12, 0))

    def test_preprod_mutation_guards_disable_known_write_paths(self):
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_AUTOTASK_MUTATION_ENABLED"], "false")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_AUTOTASK_TICKET_CREATE_MCP_PROFILE"], "")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_AUTONOMY_WORKER_ENABLED"], "false")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED"], "false")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_SUPPORT_REPAIR_AUTONOMY_ENABLED"], "false")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_UNIVERSAL_APPROVAL_MODE"], "off")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_UNIVERSAL_APPROVAL_WORKER_ENABLED"], "false")
        self.assertEqual(runner.MUTATION_ENV_OVERRIDES["JASON_AUTOTASK_PROCUREMENT_MCP_PROFILE"], "")

    def test_github_checks_reads_required_check_beyond_first_page(self):
        import io
        import json

        first_page = {
            "check_runs": [
                {
                    "id": index + 1000,
                    "name": f"noise-{index}",
                    "status": "completed",
                    "conclusion": "success",
                }
                for index in range(100)
            ]
        }
        second_page = {
            "check_runs": [
                {
                    "id": 5000,
                    "name": "runtime-service",
                    "status": "completed",
                    "conclusion": "success",
                }
            ]
        }
        responses = [json.dumps(first_page), json.dumps(second_page)]
        with patch.object(runner, "output", side_effect=responses) as gh_output:
            result = runner.github_checks(SHA_A, ["runtime-service"])
        self.assertTrue(result["passed"])
        self.assertEqual(result["failures"], [])
        self.assertEqual(gh_output.call_count, 2)
        self.assertEqual(gh_output.call_args_list[1].args[0][:2], ["gh", "api"])
        self.assertIn("per_page=100&page=2", gh_output.call_args_list[1].args[0][-1])

    def test_support_repair_state_context_classifies_active_and_blocked(self):
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_root = root / "release-manager"
            support_root = root / "support-repair"
            support_root.mkdir(parents=True)
            (support_root / "state.json").write_text(
                json.dumps(
                    {
                        "items": {
                            "SUPPORT-AUTO-A": {"phase": "blocked"},
                            "SUPPORT-AUTO-B": {"phase": "implementing"},
                            "SUPPORT-AUTO-C": {"phase": "identified"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            active, blocked = runner.support_repair_state_context(state_root)
            self.assertEqual(active, ["SUPPORT-AUTO-B"])
            self.assertEqual(blocked, ["SUPPORT-AUTO-A"])

    def test_feature_gate_ignores_support_rows_without_open_repair_issue(self):
        with tempfile.TemporaryDirectory() as td:
            record = {
                "state": "requested",
                "change_class": "feature",
                "active_support_repairs": [],
            }
            with (
                patch.object(runner, "open_support_issue_ids", return_value=set()),
                patch.object(
                    runner,
                    "support_repair_state_context",
                    return_value=([], []),
                ),
            ):
                runner.gate_transition(
                    ROOT,
                    Path(td),
                    record,
                    "development",
                )
            self.assertEqual(record["state"], "development")
            self.assertEqual(record["eligible_support_items"], [])

    def test_create_record_builds_once_after_protected_checks(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            with (
                patch.object(
                    runner,
                    "live_production_alignment",
                    return_value={
                        "runtime_revision": SHA_B,
                        "mcp_revision": SHA_B,
                        "host_revision": SHA_B,
                    },
                ),
                patch.object(runner, "verify_candidate_on_main"),
                patch.object(runner, "changed_files", return_value=["docs/operations/example.md"]),
                patch.object(runner, "required_checks", return_value=["runtime-service"]),
                patch.object(runner, "github_checks", return_value={"passed": True, "required": ["runtime-service"], "failures": []}),
                patch.object(
                    runner,
                    "build_candidate",
                    return_value=("jason-runtime:release-test", "sha256:new"),
                ),
                patch.object(
                    runner,
                    "build_mcp_candidate",
                    return_value=(
                        "jason-mcp:release-test",
                        "sha256:mcp-new",
                        "sha256:mcp-base",
                    ),
                ),
            ):
                record = runner.create_record(
                    repo=ROOT,
                    state_root=state_root,
                    candidate_sha=SHA_A,
                    rollback_sha=SHA_B,
                    change_class="release_blocker",
                    owner_approved=False,
                )
            self.assertEqual(record["state"], "release_candidate")
            self.assertEqual(record["release_candidate"]["candidate_sha"], SHA_A)
            self.assertEqual(record["release_candidate"]["artifact_digest"], "sha256:new")
            self.assertEqual(
                record["release_candidate"]["mcp_artifact_digest"],
                "sha256:mcp-new",
            )
            self.assertTrue((state_root / "records" / f"{record['release_id']}.json").exists())
            self.assertEqual(record["risk_profile"], "production_repair")
            self.assertEqual(record["release_manifest"]["candidate_sha"], SHA_A)
            self.assertEqual(record["release_manifest"]["rollback_sha"], SHA_B)
            self.assertEqual(record["release_candidate"]["provenance"]["source_sha"], SHA_A)

    def test_create_record_prefers_reviewed_recovery_context_while_breaker_open(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            recovery = {
                "profile_id": "provider_identity_and_authority_recovery",
                "alignment": {
                    "runtime_revision": SHA_B,
                    "mcp_revision": SHA_B,
                    "host_revision": SHA_B,
                },
            }
            declaration = {
                "purpose": "provider identity recovery",
                "rollback_sha": SHA_B,
            }
            with (
                patch.object(
                    runner,
                    "live_production_alignment",
                    return_value={
                        "runtime_revision": SHA_B,
                        "mcp_revision": SHA_B,
                        "host_revision": SHA_B,
                    },
                ),
                patch.object(runner, "verify_candidate_on_main"),
                patch.object(runner, "changed_files", return_value=["tools/release_manager_host_runner.py"]),
                patch.object(runner, "required_checks", return_value=["runtime-service"]),
                patch.object(runner, "github_checks", return_value={"passed": True, "required": ["runtime-service"], "failures": []}),
                patch.object(runner, "classify_change_risk", return_value="production_control_core"),
                patch.object(runner, "declared_one_transaction_freeze_exception", return_value=declaration),
                patch.object(runner, "precreate_open_breaker_recovery_alignment", return_value=recovery) as precreate,
                patch.object(runner, "build_candidate", return_value=("jason-runtime:release-test", "sha256:new")),
                patch.object(
                    runner,
                    "build_mcp_candidate",
                    return_value=("jason-mcp:release-test", "sha256:mcp-new", "sha256:mcp-base"),
                ),
            ):
                record = runner.create_record(
                    repo=ROOT,
                    state_root=state_root,
                    candidate_sha=SHA_A,
                    rollback_sha=SHA_B,
                    change_class="release_blocker",
                    owner_approved=False,
                )
            precreate.assert_called_once()
            self.assertEqual(record["precreate_open_breaker_recovery"], recovery)
            self.assertEqual(record["release_candidate"]["candidate_sha"], SHA_A)
            # Never discard the exact-source freeze exception while building
            # a record: the signed Teams decision must bind the same declaration
            # in both the release record and immutable release manifest.
            self.assertEqual(record["one_transaction_freeze_exception"], declaration)
            self.assertEqual(record["release_manifest"]["one_transaction_freeze_exception"], declaration)
            self.assertEqual(record["description"], declaration["purpose"])
            self.assertIs(record["owner_approval"]["approved"], False)


    def test_create_record_rejects_required_check_failure(self):
        with tempfile.TemporaryDirectory() as td:
            with (
                patch.object(
                    runner,
                    "live_production_alignment",
                    return_value={
                        "runtime_revision": SHA_B,
                        "mcp_revision": SHA_B,
                        "host_revision": SHA_B,
                    },
                ),
                patch.object(runner, "verify_candidate_on_main"),
                patch.object(runner, "changed_files", return_value=[]),
                patch.object(runner, "required_checks", return_value=["runtime-service"]),
                patch.object(runner, "github_checks", return_value={"passed": False, "required": ["runtime-service"], "failures": ["runtime-service:failure"]}),
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "required protected checks"):
                    runner.create_record(
                        repo=ROOT,
                        state_root=Path(td),
                        candidate_sha=SHA_A,
                        rollback_sha=SHA_B,
                        change_class="release_blocker",
                        owner_approved=False,
                    )

    def test_create_record_fails_closed_on_divergent_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            with (
                patch.object(
                    runner,
                    "live_production_alignment",
                    side_effect=runner.ReleaseManagerError(
                        "production alignment mismatch"
                    ),
                ),
                patch.object(runner, "build_candidate") as build_runtime,
                patch.object(runner, "build_mcp_candidate") as build_mcp,
            ):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError,
                    "production alignment mismatch",
                ):
                    runner.create_record(
                        repo=ROOT,
                        state_root=Path(td),
                        candidate_sha=SHA_A,
                        rollback_sha=SHA_B,
                        change_class="release_blocker",
                        owner_approved=True,
                    )
            build_runtime.assert_not_called()
            build_mcp.assert_not_called()



    def test_approve_release_records_exact_sha_and_is_auditable(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            record = {
                "state": "production_eligible",
                "release_candidate": {
                    "candidate_sha": SHA_A,
                    "image": "jason-runtime:test",
                    "artifact_digest": "sha256:runtime",
                    "mcp_image": "jason-mcp:test",
                    "mcp_artifact_digest": "sha256:mcp",
                },
                "owner_approval": {"approved": False},
                "history": [],
            }
            with (
                patch.object(runner, "load_record", return_value=record),
                patch.object(runner, "verify_candidate_on_main"),
                patch.object(
                    runner,
                    "image_id",
                    side_effect=lambda image: {
                        "jason-runtime:test": "sha256:runtime",
                        "jason-mcp:test": "sha256:mcp",
                    }[image],
                ),
                patch.object(runner, "save_record") as save_record,
            ):
                approved = runner.approve_release(
                    ROOT,
                    state_root,
                    release_id="release-test",
                    candidate_sha=SHA_A,
                )
            self.assertTrue(approved["owner_approval"]["approved"])
            self.assertEqual(approved["owner_approval"]["candidate_sha"], SHA_A)
            self.assertEqual(
                approved["owner_approval"]["source"],
                "explicit_owner_instruction",
            )
            self.assertEqual(
                approved["history"][-1]["gate"],
                "owner_approval_recorded",
            )
            save_record.assert_called_once_with(state_root, record)

    def test_approve_release_materializes_same_owner_decision_as_exact_ccc_review(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td) / "release-manager"
            ccc_root = Path(td) / "ccc"
            state_root.mkdir()
            ccc_root.mkdir()
            release_id = runner.record_id(SHA_A)
            scope_sha = "1" * 64
            record = {
                "release_id": release_id,
                "state": "production_eligible",
                "risk_profile": "production_control_core",
                "release_manifest": {
                    "candidate_sha": SHA_A,
                    "rollback_sha": SHA_B,
                },
                "manual_scope_review": {
                    "schema_version": "1.0",
                    "candidate_sha": SHA_A,
                    "baseline_sha": SHA_B,
                    "scope_sha256": scope_sha,
                    "included_prs": [],
                    "included_commits": [],
                    "acknowledged_prs": [],
                    "acknowledged_worktrees": [],
                },
                "release_candidate": {
                    "candidate_sha": SHA_A,
                    "image": "jason-runtime:test",
                    "artifact_digest": "sha256:runtime",
                    "mcp_image": "jason-mcp:test",
                    "mcp_artifact_digest": "sha256:mcp",
                },
                "owner_approval": {"approved": False},
                "history": [],
            }
            review_path = ccc_root / "material-review.json"
            with (
                patch.object(runner, "load_record", return_value=record),
                patch.object(runner, "verify_candidate_on_main"),
                patch.object(runner, "require_current_manual_scope_review") as recheck,
                patch.object(runner, "DEFAULT_STATE", state_root),
                patch.object(runner, "CCC_MATERIAL_REVIEW", review_path),
                patch.object(
                    runner,
                    "image_id",
                    side_effect=lambda image: {
                        "jason-runtime:test": "sha256:runtime",
                        "jason-mcp:test": "sha256:mcp",
                    }[image],
                ),
                patch.object(runner, "save_record") as save_record,
            ):
                approved = runner.approve_release(
                    ROOT,
                    state_root,
                    release_id=release_id,
                    candidate_sha=SHA_A,
                )
            # The single Owner approval remains bound to the native reviewed
            # scope without minting a duplicate CCC human approval.
            self.assertFalse(review_path.exists())
            self.assertFalse(
                (ccc_root / ("material-review-" + SHA_A[:16] + ".json")).exists()
            )
            self.assertTrue(approved["owner_approval"]["approved"])
            self.assertEqual(approved["owner_approval"]["candidate_sha"], SHA_A)
            self.assertEqual(approved["manual_scope_review"]["scope_sha256"], scope_sha)
            self.assertEqual(approved["history"][-1]["gate"], "owner_approval_recorded")
            recheck.assert_called_once_with(ROOT, state_root, record)
            save_record.assert_called_once_with(state_root, record)

    def test_protected_core_approval_refuses_to_create_human_authority_without_scope(self):
        record = {
            "state": "production_eligible",
            "risk_profile": "production_control_core",
            "release_candidate": {
                "candidate_sha": SHA_A,
                "image": "jason-runtime:test",
                "artifact_digest": "sha256:runtime",
                "mcp_image": "jason-mcp:test",
                "mcp_artifact_digest": "sha256:mcp",
            },
            "owner_approval": {"approved": False},
            "history": [],
        }
        with (
            patch.object(runner, "load_record", return_value=record),
            patch.object(runner, "verify_candidate_on_main"),
            patch.object(
                runner,
                "image_id",
                side_effect=lambda image: {
                    "jason-runtime:test": "sha256:runtime",
                    "jason-mcp:test": "sha256:mcp",
                }[image],
            ),
        ):
            with self.assertRaisesRegex(
                runner.ReleaseManagerError,
                "manual release blocked: full change/parallel-work review is missing",
            ):
                runner.approve_release(
                    ROOT,
                    Path("/tmp"),
                    release_id="release-test",
                    candidate_sha=SHA_A,
                )

    def test_approve_release_is_idempotent_for_same_exact_sha(self):
        record = {
            "state": "production_eligible",
            "release_candidate": {
                "candidate_sha": SHA_A,
                "image": "jason-runtime:test",
                "artifact_digest": "sha256:runtime",
                "mcp_image": "jason-mcp:test",
                "mcp_artifact_digest": "sha256:mcp",
            },
            "owner_approval": {
                "approved": True,
                "candidate_sha": SHA_A,
                "source": "explicit_owner_instruction",
                "recorded_at": "2026-10-07T18:56:58+00:00",
            },
            "history": [],
        }
        with (
            patch.object(runner, "load_record", return_value=record),
            patch.object(runner, "verify_candidate_on_main"),
            patch.object(
                runner,
                "image_id",
                side_effect=lambda image: {
                    "jason-runtime:test": "sha256:runtime",
                    "jason-mcp:test": "sha256:mcp",
                }[image],
            ),
            patch.object(runner, "save_record") as save_record,
        ):
            approved = runner.approve_release(
                ROOT,
                Path("/tmp"),
                release_id="release-test",
                candidate_sha=SHA_A,
            )
        self.assertIs(approved, record)
        save_record.assert_not_called()

    def test_approve_release_rejects_sha_mismatch(self):
        record = {
            "state": "production_eligible",
            "release_candidate": {"candidate_sha": SHA_A},
            "owner_approval": {"approved": False},
        }
        with patch.object(runner, "load_record", return_value=record):
            with self.assertRaisesRegex(
                runner.ReleaseManagerError,
                "candidate SHA does not match",
            ):
                runner.approve_release(
                    ROOT,
                    Path("/tmp"),
                    release_id="release-test",
                    candidate_sha=SHA_B,
                )

    def test_approve_release_rejects_noneligible_state(self):
        record = {
            "state": "release_candidate",
            "release_candidate": {"candidate_sha": SHA_A},
        }
        with patch.object(runner, "load_record", return_value=record):
            with self.assertRaisesRegex(
                runner.ReleaseManagerError,
                "production_eligible",
            ):
                runner.approve_release(
                    ROOT,
                    Path("/tmp"),
                    release_id="release-test",
                    candidate_sha=SHA_A,
                )

    def test_consume_owner_approval_request_calls_exact_release_approval_and_archives(self):
        import json

        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            release_id = runner.record_id(SHA_A)
            request_root = state_root / "owner-approval-requests"
            request_root.mkdir(parents=True)
            request = {
                "schema_version": "1.0",
                "release_id": release_id,
                "candidate_sha": SHA_A,
                "approved_by": "owner-al",
                "organization_id": "aot",
                "reason": "approved in chat",
                "recorded_at": "2026-10-07T19:00:00+00:00",
                "source": "authenticated_jason_mcp_owner",
            }
            request_path = request_root / f"{release_id}.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            # Historical unsigned owner-al JSON is deliberately no longer
            # sufficient production authorization. Even if the claimed Owner
            # is named, the root-pinned independent signed OAuth proof is
            # mandatory and no untrusted approval may reach approve_release.
            with patch.object(runner, "approve_release") as approve:
                with self.assertRaises((PermissionError, runner.ReleaseManagerError)):
                    runner.consume_owner_approval_requests(ROOT, state_root)
            approve.assert_not_called()
            self.assertTrue(request_path.exists())

    def test_consume_owner_approval_request_rejects_release_sha_mismatch(self):
        import json

        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            release_id = runner.record_id(SHA_A)
            request_root = state_root / "owner-approval-requests"
            request_root.mkdir(parents=True)
            (request_root / f"{release_id}.json").write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "release_id": release_id,
                        "candidate_sha": SHA_B,
                        "approved_by": "owner-al",
                        "organization_id": "aot",
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(runner, "approve_release") as approve,
                self.assertRaisesRegex(
                    runner.ReleaseManagerError,
                    "release ID does not match candidate SHA",
                ),
            ):
                runner.consume_owner_approval_requests(ROOT, state_root)
            approve.assert_not_called()

    def test_production_transaction_lock_blocks_second_promoter(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            first_record = {
                "release_id": "release-first",
                "release_candidate": {"candidate_sha": SHA_A},
            }
            second_record = {
                "release_id": "release-second",
                "release_candidate": {"candidate_sha": SHA_B},
            }
            first = runner.acquire_production_transaction_lock(ROOT, root, first_record)
            try:
                with self.assertRaisesRegex(
                    runner.ReleaseManagerBusy,
                    "another production release transaction is already active",
                ):
                    runner.acquire_production_transaction_lock(ROOT, root, second_record)
                metadata = (root / "production-transaction.lock").read_text(encoding="utf-8")
                self.assertIn("release-first", metadata)
                self.assertIn(SHA_A, metadata)
            finally:
                runner.release_production_transaction_lock(first)

            second = runner.acquire_production_transaction_lock(ROOT, root, second_record)
            runner.release_production_transaction_lock(second)

    def test_deploy_releases_transaction_lock_after_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = {
                "release_id": "release-failing",
                "release_candidate": {"candidate_sha": SHA_A},
            }
            with patch.object(
                runner,
                "_deploy_production_locked",
                side_effect=runner.ReleaseManagerError("forced failure"),
            ), patch.object(runner, 'require_pmv3_engineering_quiescent'), \
               patch.object(runner, 'require_current_manual_scope_review'), \
               patch.object(runner, 'require_current_protected_release_source'), \
               patch.object(runner, 'require_host_reconciler_ready'), \
               patch.object(runner, 'require_retired_mode_approval'), \
               patch.object(runner, 'reconcile_stopped_rollback_retention', return_value=16):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "forced failure"):
                    runner.deploy_production(ROOT, root, release)

            followup = runner.acquire_production_transaction_lock(
                ROOT,
                root,
                {
                    "release_id": "release-followup",
                    "release_candidate": {"candidate_sha": SHA_B},
                },
            )
            runner.release_production_transaction_lock(followup)

    def test_repository_policy_owner_approved_automatic_release_mode(self):
        policy = runner.gate.load_json(ROOT / "config" / "release-manager-policy.json")
        self.assertTrue(policy["schedule"]["automatic_promotion_enabled"])
        self.assertTrue(policy["production"]["normal_release_auto_promote_when_eligible"])
        self.assertTrue(policy["production"]["require_owner_approval_for_all"])

    def test_production_drift_timer_is_faster_than_release_evaluation(self):
        timer = (ROOT / "infrastructure/openclaw-operations/systemd/jason-production-drift-watchdog.timer").read_text(encoding="utf-8")
        policy = runner.gate.load_json(ROOT / "config/release-manager-policy.json")
        self.assertIn("OnUnitActiveSec=1min", timer)
        self.assertIn("AccuracySec=10s", timer)
        self.assertEqual(policy["schedule"]["reconcile_interval_minutes"], 5)
        self.assertTrue(policy["production"]["fresh_pre_mutation_health_required"])

    def test_unattended_promotion_is_inert_when_manual_mode_enabled(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch.object(
                    runner.gate,
                    "load_json",
                    return_value={"schedule": {"automatic_promotion_enabled": False}},
                ),
                patch.object(runner, "consume_owner_approval_requests") as approvals,
                patch.object(runner, "production_window_open") as window,
                patch.object(runner, "deploy_production") as deploy,
            ):
                self.assertFalse(runner.promote_eligible(ROOT, root))
            approvals.assert_not_called()
            window.assert_not_called()
            deploy.assert_not_called()

    @empty_rollback_inventory
    def test_promote_eligible_treats_busy_transaction_as_queued(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            records = root / "records"
            records.mkdir()
            payload = {
                "release_id": runner.record_id(SHA_A),
                "state": "production_eligible",
                "created_at": "2026-10-07T17:00:00+00:00",
                "rollback_sha": SHA_B,
                "release_candidate": {"candidate_sha": SHA_A},
            }
            runner.atomic_json(records / f"{payload['release_id']}.json", payload)
            with (
                patch.object(runner.gate, "load_json", return_value={"schedule": {"automatic_promotion_enabled": True}}),
                patch.object(runner, "production_window_open", return_value=True),
                patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
                patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
                patch.object(runner, "live_production_alignment", return_value={}),
                patch.object(
                    runner,
                    "production_gate_result",
                    return_value={"allowed": True, "protected_core": False, "reasons": []},
                ),
                patch.object(
                    runner,
                    "deploy_production",
                    side_effect=runner.ReleaseManagerBusy("busy"),
                ),
            ):
                self.assertFalse(runner.promote_eligible(ROOT, root))

    @empty_rollback_inventory
    def test_promote_eligible_serializes_to_one_release(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            records = root / "records"
            records.mkdir()
            for index, sha in enumerate((SHA_A, "c" * 40), start=1):
                payload = {
                    "release_id": runner.record_id(sha),
                    "state": "production_eligible",
                    "created_at": f"2026-10-02T0{index}:00:00+00:00",
                    "rollback_sha": SHA_B,
                    "release_candidate": {"candidate_sha": sha},
                }
                runner.atomic_json(records / f"{payload['release_id']}.json", payload)

            promoted = []
            def fake_deploy(repo, state_root, record):
                promoted.append(record["release_id"])
                return record

            with (
                patch.object(runner.gate, "load_json", return_value={"schedule": {"automatic_promotion_enabled": True}}),
                patch.object(runner, "production_window_open", return_value=True),
                patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
                patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
                patch.object(runner, "live_production_alignment", return_value={}),
                patch.object(
                    runner,
                    "production_gate_result",
                    return_value={"allowed": True, "protected_core": False, "reasons": []},
                ),
                patch.object(runner, "deploy_production", side_effect=fake_deploy),
            ):
                self.assertTrue(runner.promote_eligible(ROOT, root))
            self.assertEqual(len(promoted), 1)

    def test_promote_eligible_demotes_stale_baseline_without_deploying(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            records = root / "records"
            records.mkdir()
            release_id = runner.record_id(SHA_A)
            runner.atomic_json(
                records / f"{release_id}.json",
                {
                    "release_id": release_id,
                    "state": "production_eligible",
                    "rollback_sha": SHA_B,
                    "release_candidate": {"candidate_sha": SHA_A},
                    "history": [],
                },
            )
            with (
                patch.object(runner.gate, "load_json", return_value={"schedule": {"automatic_promotion_enabled": True}}),
                patch.object(runner, "production_window_open", return_value=True),
                patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
                patch.object(runner, "live_runtime", return_value={"revision": "c" * 40}),
                patch.object(runner, "live_production_alignment", return_value={}),
                patch.object(runner, "deploy_production") as deploy,
            ):
                result = runner.promote_eligible(ROOT, root)
            self.assertFalse(result)
            deploy.assert_not_called()
            record = runner.load_record(root, release_id)
            self.assertEqual(record["state"], "development")
            self.assertEqual(
                record["revalidation_required"]["reason"],
                "production_baseline_advanced",
            )
            self.assertEqual(
                record["revalidation_required"]["previous_rollback_sha"],
                SHA_B,
            )
            self.assertEqual(
                record["revalidation_required"]["current_production_sha"],
                "c" * 40,
            )

    @empty_rollback_inventory
    def test_prepare_release_rebuilds_stale_demoted_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            release_id = runner.record_id(SHA_A)
            runner.atomic_json(
                state_root / "records" / f"{release_id}.json",
                {
                    "release_id": release_id,
                    "state": "development",
                    "change_class": "release_blocker",
                    "rollback_sha": SHA_B,
                    "owner_approval": {"approved": True},
                    "release_candidate": {"candidate_sha": SHA_A},
                    "revalidation_required": {
                        "reason": "production_baseline_advanced",
                    },
                    "history": [],
                },
            )
            rebuilt = {
                "release_id": release_id,
                "state": "release_candidate",
                "release_candidate": {"candidate_sha": SHA_A},
            }
            with (
                patch.object(runner, "revalidate_circuit_breaker"),
                patch.object(runner, "live_runtime", return_value={"revision": "c" * 40}),
                patch.object(runner, "create_record", return_value=rebuilt) as create,
                patch.object(
                    runner,
                    "run_preproduction",
                    return_value={**rebuilt, "state": "production_eligible"},
                ) as preprod,
            ):
                result = runner.prepare_release(
                    ROOT,
                    state_root,
                    SHA_A,
                    "release_blocker",
                    owner_approved=True,
                )
            self.assertEqual(result["state"], "production_eligible")
            self.assertEqual(create.call_args.kwargs["rollback_sha"], "c" * 40)
            self.assertTrue(create.call_args.kwargs["owner_approved"])
            preprod.assert_called_once()

    @empty_rollback_inventory
    def test_promote_eligible_skips_superseded_and_selects_only_main(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            records = root / "records"
            records.mkdir()
            first_sha = SHA_A
            second_sha = "c" * 40
            for index, sha in enumerate((first_sha, second_sha), start=1):
                payload = {
                    "release_id": runner.record_id(sha),
                    "state": "production_eligible",
                    "created_at": f"2026-10-02T0{index}:00:00+00:00",
                    "rollback_sha": SHA_B,
                    "release_candidate": {"candidate_sha": sha},
                }
                runner.atomic_json(records / f"{payload['release_id']}.json", payload)

            def gate_result(repo, record):
                if record["release_id"] == runner.record_id(first_sha):
                    return {
                        "allowed": False,
                        "protected_core": True,
                        "reasons": [
                            "protected-core release requires explicit owner approval",
                            "owner approval is not bound to the exact candidate SHA",
                        ],
                    }
                return {"allowed": True, "protected_core": False, "reasons": []}

            promoted = []
            with (
                patch.object(runner.gate, "load_json", return_value={"schedule": {"automatic_promotion_enabled": True}}),
                patch.object(runner, "production_window_open", return_value=True),
                patch.object(runner, "authoritative_auto_promotion_head", return_value=second_sha),
                patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
                patch.object(runner, "live_production_alignment", return_value={}),
                patch.object(runner, "production_gate_result", side_effect=gate_result),
                patch.object(
                    runner,
                    "deploy_production",
                    side_effect=lambda repo, state_root, record: promoted.append(
                        record["release_id"]
                    ),
                ),
            ):
                self.assertTrue(runner.promote_eligible(ROOT, root))

            self.assertEqual(promoted, [runner.record_id(second_sha)])


    @empty_rollback_inventory
    def test_worktree_failure_does_not_strand_false_production_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            record = {
                "release_id": runner.record_id(SHA_A),
                "state": "production_eligible",
                "rollback_sha": SHA_B,
                "risk_profile": {"change_risk": "low"},
                "release_manifest": {
                    "candidate_sha": SHA_A, "rollback_sha": SHA_B,
                    "risk_profile": {"change_risk": "low"},
                },
                "release_candidate": {
                    "candidate_sha": SHA_A,
                    "image": "jason-runtime:test",
                    "artifact_digest": "sha256:runtime",
                    "mcp_image": "jason-mcp:test",
                    "mcp_artifact_digest": "sha256:mcp",
                },
            }
            def image(value):
                return "sha256:runtime" if value == "jason-runtime:test" else "sha256:mcp"
            with (
                patch.object(runner, "image_id", side_effect=image),
                patch.object(runner, "require_pmv3_engineering_quiescent"),
                patch.object(runner, "require_current_manual_scope_review"),
                patch.object(runner, "require_current_protected_release_source"),
                patch.object(runner, "require_host_reconciler_ready"),
                patch.object(runner, "require_retired_mode_approval"),
                patch.object(runner, "ensure_managed_host_source_revision"),
                patch.object(runner, "live_production_alignment", return_value={}),
                patch.object(runner, "worktree", side_effect=runner.ReleaseManagerError("repo unavailable")),
                patch.object(runner, "save_record") as save_record,
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "repo unavailable"):
                    runner.deploy_production(ROOT, root, record)
            self.assertEqual(record["state"], "production_eligible")
            save_record.assert_not_called()

    def test_production_preflight_uses_exact_candidate_worktree_for_runtime_and_mcp(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            candidate_tree = state_root / "candidate-tree"
            runtime_script = (
                candidate_tree
                / "infrastructure"
                / "jason-runtime"
                / "production-deploy.sh"
            )
            mcp_script = (
                candidate_tree
                / "infrastructure"
                / "jason-mcp"
                / "production-deploy.sh"
            )
            runtime_script.parent.mkdir(parents=True)
            mcp_script.parent.mkdir(parents=True)
            runtime_script.write_text("#!/bin/sh\n", encoding="utf-8")
            mcp_script.write_text("#!/bin/sh\n", encoding="utf-8")
            policy = candidate_tree / "config/mobile-release-approval-policy.json"
            policy.parent.mkdir(parents=True, exist_ok=True)
            policy.write_bytes((ROOT / "config/mobile-release-approval-policy.json").read_bytes())
            with (
                patch.object(runner, "require_host_reconciler_ready") as host_ready,
                patch.object(runner, "worktree", return_value=candidate_tree) as make_tree,
                patch.object(runner, "remove_worktree") as remove_tree,
                patch.object(runner, "run", return_value="PREFLIGHT=PASS") as run_command,
            ):
                runner.production_preflight(
                    ROOT,
                    state_root,
                    "jason-runtime:test",
                    "jason-mcp:test",
                    SHA_A,
                )
            host_ready.assert_called_once_with(state_root)
            make_tree.assert_called_once_with(ROOT, state_root, SHA_A)
            self.assertEqual(run_command.call_count, 2)
            self.assertEqual(
                run_command.call_args_list[0].args[0][0],
                str(runtime_script),
            )
            self.assertEqual(
                run_command.call_args_list[1].args[0][0],
                str(mcp_script),
            )
            self.assertEqual(
                run_command.call_args_list[0].kwargs["env"][
                    "JASON_RUNTIME_PRODUCTION_IMAGE"
                ],
                "jason-runtime:test",
            )
            self.assertEqual(
                run_command.call_args_list[1].kwargs["env"][
                    "JASON_MCP_PRODUCTION_IMAGE"
                ],
                "jason-mcp:test",
            )
            remove_tree.assert_called_once_with(ROOT, candidate_tree)

    def test_installer_source_contains_non_login_user_bus_binding(self):
        installer = (ROOT / "tools" / "install_release_manager.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("XDG_RUNTIME_DIR", installer)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", installer)
        self.assertIn("unix:path=/run/user/{uid}/bus", installer)

    def test_service_uses_managed_git_source_for_candidate_evidence(self):
        service = (
            ROOT
            / "infrastructure"
            / "openclaw-operations"
            / "systemd"
            / "user"
            / "jason-release-manager.service"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "--repo /home/al/.local/lib/jason/engineering-worker-source",
            service,
        )
        self.assertIn(
            "WorkingDirectory=/home/al/.local/lib/jason/engineering-worker-source",
            service,
        )
        self.assertIn(
            "/home/al/.local/lib/jason/release_manager_host_runner.py",
            service,
        )
        self.assertNotIn("/home/al/projects/jason", service)

    def test_preprod_health_failure_records_safe_status_without_secret_logs(self):
        from unittest.mock import Mock
        inspect = {
            "Status": "exited", "ExitCode": 17, "OOMKilled": False,
            "Health": {"Status": "unhealthy"},
            "SensitiveToken": "should_not_appear_in_exception",
            "Config": {"Env": ["SENSITIVE=secret"]},
        }
        calls = []
        def fake_exec(cmd, **kwargs):
            calls.append(cmd)
            if cmd[:2] == ["docker", "exec"]:
                return Mock(returncode=1)
            if cmd[:3] == ["docker", "inspect", "--format"]:
                import json
                return Mock(returncode=0, stdout=json.dumps(inspect))
            raise AssertionError("unexpected command")
        with (patch.object(runner.subprocess, "run", side_effect=fake_exec),
              patch.object(runner.time, "sleep", return_value=None)):
            with self.assertRaises(runner.ReleaseManagerError) as context:
                runner.wait_health("jason-runtime-preprod-example", attempts=2)
        message = str(context.exception)
        self.assertIn("container_state=exited", message)
        self.assertIn("exit_code=17", message)
        self.assertIn("oom_killed=False", message)
        self.assertIn("health=unhealthy", message)
        self.assertNotIn("secret", message.lower())
        self.assertEqual(len([x for x in calls if x[:2] == ["docker", "exec"]]), 2)

    def test_preprod_health_failed_inspect_retains_failure_and_no_secrets(self):
        from unittest.mock import Mock
        def fake_exec(cmd, **kwargs):
            if cmd[:2] == ["docker", "exec"]:
                return Mock(returncode=1)
            if cmd[:3] == ["docker", "inspect", "--format"]:
                return Mock(returncode=1, stdout="sensitive-error-do-not-print")
            raise AssertionError("unexpected command")
        with (patch.object(runner.subprocess, "run", side_effect=fake_exec),
              patch.object(runner.time, "sleep", return_value=None)):
            with self.assertRaisesRegex(
                runner.ReleaseManagerError,
                "container_state=unavailable",
            ) as context:
                runner.wait_health("jason-runtime-preprod-example", attempts=1)
        self.assertNotIn("sensitive", str(context.exception))

    def test_bounded_preprod_filters_only_event_history(self):
        names = (
            "orchestration-events.sqlite3\n"
            "orchestration-events.sqlite3-wal\n"
            "orchestration-events.sqlite3-shm\n"
            "authority.sqlite3\n"
            "governed-execution.sqlite3\n"
            "support-repair\n"
        )
        self.assertEqual(
            runner.bounded_preprod_openclaw_entries(names),
            ["authority.sqlite3", "governed-execution.sqlite3", "support-repair"],
        )

    def test_preprod_lists_sqlite_data_but_excludes_volatile_sidecars(self):
        names = (
            "governed-execution.sqlite3\n"
            "governed-execution.sqlite3-wal\n"
            "governed-execution.sqlite3-shm\n"
            "governed-execution.sqlite3-journal\n"
            "authority.sqlite3\n"
            "authority.sqlite3-shm\n"
            "authority.sqlite3-wal\n"
            "not-sqlite-shm\n"
            "governed-execution.sqlite3-shm-other\n"
        )
        self.assertEqual(
            runner.bounded_preprod_openclaw_entries(names),
            ["governed-execution.sqlite3", "authority.sqlite3", "not-sqlite-shm",
             "governed-execution.sqlite3-shm-other"],
        )

    def test_preprod_never_copies_sqlite_or_volatiles_with_docker_cp(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "clone"
            commands = []
            def fake_run(cmd):
                commands.append(cmd)
                if cmd[:3] == ["docker", "exec", "jason-runtime"]:
                    return (
                        "governed-execution.sqlite3\n"
                        "governed-execution.sqlite3-shm\n"
                        "governed-execution.sqlite3-wal\n"
                        "authority.sqlite3\n"
                        "authority.sqlite3-shm"
                    )
                return ""
            with (
                patch.object(runner.shutil, "disk_usage", return_value=Mock(free=12 * 1024**3)),
                patch.object(runner, "run", side_effect=fake_run),
                patch.object(runner, "verified_live_openclaw_bind", return_value=Path(td)) as bind,
                patch.object(runner, "transactional_preprod_sqlite_backup") as snapshot,
            ):
                runner.copy_state_from_live_container("/var/lib/jason/openclaw", clone)
            copied = [cmd[2] for cmd in commands if cmd[:2] == ["docker", "cp"]]
            self.assertEqual(copied, [])
            self.assertEqual(snapshot.call_count, 2)
            self.assertEqual({c.args[0].name for c in snapshot.call_args_list},
                             {"governed-execution.sqlite3", "authority.sqlite3"})
            bind.assert_called_once_with()

    def test_preprod_missing_sqlite_wal_is_included_in_transactional_snapshot(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "clone"
            commands = []
            def fake_run(cmd):
                commands.append(cmd)
                if cmd[:3] == ["docker", "exec", "jason-runtime"]:
                    return "governed-execution.sqlite3\ngoverned-execution.sqlite3-wal"
                if cmd[:2] == ["docker", "cp"] and str(cmd[2]).endswith("-wal"):
                    raise subprocess.CalledProcessError(1, cmd)
                return ""
            with (
                patch.object(runner.shutil, "disk_usage", return_value=Mock(free=12 * 1024**3)),
                patch.object(runner, "run", side_effect=fake_run),
                patch.object(runner, "verified_live_openclaw_bind", return_value=Path(td)),
                patch.object(runner, "transactional_preprod_sqlite_backup") as snapshot,
            ):
                runner.copy_state_from_live_container("/var/lib/jason/openclaw", clone)
            snapshot.assert_called_once()
            self.assertFalse(any(c[:2] == ["docker", "cp"] for c in commands))

    def test_bounded_preprod_refuses_unsafe_or_oversized_listing(self):
        for value in ("", "../escape\n", "a/b\n", "dup\ndup\n", "entry\n" * 257):
            with self.subTest(value=value[:25]):
                with self.assertRaises(runner.ReleaseManagerError):
                    runner.bounded_preprod_openclaw_entries(value)

    def test_bounded_preprod_rejects_low_disk_before_provider_io(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "clone"
            from unittest.mock import Mock
            with (
                patch.object(runner.shutil, "disk_usage", return_value=Mock(free=5 * 1024**3)),
                patch.object(runner, "run") as command,
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "disk headroom"):
                    runner.copy_state_from_live_container(
                        "/var/lib/jason/openclaw", target,
                    )
            command.assert_not_called()

    def test_bounded_preprod_snapshots_authority_but_skips_event_history(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "clone"
            commands = []
            def record(command):
                commands.append(command)
                if command[:3] == ["docker", "exec", "jason-runtime"]:
                    return "orchestration-events.sqlite3\nauthority.sqlite3\nsupport-repair"
                return ""
            with (
                patch.object(runner.shutil, "disk_usage", return_value=Mock(free=12 * 1024**3)),
                patch.object(runner, "run", side_effect=record),
                patch.object(runner, "verified_live_openclaw_bind", return_value=Path(td)),
                patch.object(runner, "transactional_preprod_sqlite_backup") as snapshot,
            ):
                runner.copy_state_from_live_container("/var/lib/jason/openclaw", target)
            copied = [str(v[2]) for v in commands if v[:2] == ["docker", "cp"]]
            self.assertEqual(len(copied), 1)
            self.assertTrue(copied[0].endswith("/support-repair"))
            snapshot.assert_called_once()
            self.assertEqual(snapshot.call_args.args[0].name, "authority.sqlite3")
            self.assertFalse(any("orchestration-events" in name for name in copied))

    def test_bounded_preprod_refuses_growth_after_transactional_snapshot(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "clone"
            seen = []
            def record(command):
                seen.append(command)
                if command[:3] == ["docker", "exec", "jason-runtime"]:
                    return "governed-execution.sqlite3"
                return ""
            with (
                patch.object(runner.shutil, "disk_usage",
                             side_effect=[Mock(free=8 * 1024**3), Mock(free=2 * 1024**3)]),
                patch.object(runner, "run", side_effect=record),
                patch.object(runner, "verified_live_openclaw_bind", return_value=Path(td)),
                patch.object(runner, "transactional_preprod_sqlite_backup") as snapshot,
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "bounded disk capacity"):
                    runner.copy_state_from_live_container("/var/lib/jason/openclaw", target)
            self.assertEqual(len([c for c in seen if c[:2] == ["docker", "cp"]]), 0)
            snapshot.assert_called_once()

    def test_release_manager_defaults_to_managed_source_not_developer_checkout(self):
        self.assertEqual(
            runner.DEFAULT_REPO,
            Path("/home/al/.local/lib/jason/engineering-worker-source"),
        )

    def test_preprod_state_clone_uses_live_container_not_host_cp(self):
        source = (ROOT / "tools" / "release_manager_host_runner.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"docker",\n            "cp"', source)
        self.assertIn('f"jason-runtime:{container_path}/."', source)
        self.assertNotIn('run(["cp", "-a", source', source)

    def test_live_production_alignment_requires_runtime_mcp_and_host_same_sha(self):
        mcp = {
            "Config": {"Labels": {"com.teamaot.jason.source_revision": SHA_A}},
            "State": {"Status": "running"},
            "Image": "sha256:mcp",
        }
        with (
            patch.object(runner, "live_runtime", return_value={"revision": SHA_A}),
            patch.object(runner, "output", return_value=__import__("json").dumps([mcp])),
            patch.object(runner.Path, "resolve", return_value=Path("/opt/jason/releases") / SHA_A),
        ):
            result = runner.live_production_alignment(SHA_A)
        self.assertEqual(result["runtime_revision"], SHA_A)
        self.assertEqual(result["mcp_revision"], SHA_A)
        self.assertEqual(result["host_revision"], SHA_A)

    def test_live_production_alignment_fails_closed_on_mcp_or_host_drift(self):
        mcp = {
            "Config": {"Labels": {"com.teamaot.jason.source_revision": SHA_B}},
            "State": {"Status": "running"},
            "Image": "sha256:mcp",
        }
        with (
            patch.object(runner, "live_runtime", return_value={"revision": SHA_A}),
            patch.object(runner, "output", return_value=__import__("json").dumps([mcp])),
            patch.object(runner.Path, "resolve", return_value=Path("/opt/jason/releases") / SHA_A),
        ):
            with self.assertRaisesRegex(runner.ReleaseManagerError, "production alignment mismatch"):
                runner.live_production_alignment(SHA_A)

    def test_preprod_partial_clone_failure_cleans_only_isolated_scratch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state_root = root / "openclaw" / "release-manager"
            state_root.mkdir(parents=True)
            live_source = root / "live-openclaw"
            live_source.mkdir()
            release_id = "release-" + "a" * 16
            live = {
                "inspect": {
                    "Config": {"Env": [], "Labels": {}},
                    "HostConfig": {"NetworkMode": "bridge", "Tmpfs": {}},
                    "Mounts": [{
                        "Type": "bind",
                        "Source": str(live_source),
                        "Destination": "/var/lib/jason/openclaw",
                        "RW": True,
                    }],
                    "NetworkSettings": {"Networks": {}},
                },
            }
            with (
                patch.object(runner.subprocess, "run"),
                patch.object(
                    runner, "copy_state_from_live_container",
                    side_effect=OSError("simulated test copy failure"),
                ),
            ):
                with self.assertRaisesRegex(OSError, "simulated test copy failure"):
                    runner.create_preprod_container(
                        live=live, candidate_image="jason-runtime:test",
                        candidate_sha=SHA_A, state_root=state_root,
                        release_id=release_id,
                    )
            scratch = runner.preprod_scratch_path(state_root, release_id)
            self.assertFalse(scratch.exists())
            self.assertTrue(live_source.is_dir())

    def test_preprod_scratch_is_outside_live_openclaw_tree(self):
        state_root = Path("/var/lib/jason/openclaw/release-manager")
        scratch = runner.preprod_scratch_path(state_root, "release-test")
        self.assertEqual(scratch, Path("/var/lib/jason/release-manager-preprod/release-test"))
        self.assertFalse(str(scratch).startswith("/var/lib/jason/openclaw/"))

    def test_preprod_clone_rejects_destination_nested_under_live_source(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td)
            state_root = source / "openclaw" / "release-manager"
            state_root.mkdir(parents=True)
            live = {
                "inspect": {
                    "Config": {"Env": [], "Labels": {}},
                    "HostConfig": {"NetworkMode": "bridge", "Tmpfs": {}},
                    "Mounts": [
                        {
                            "Type": "bind",
                            "Source": str(source),
                            "Destination": "/var/lib/jason/openclaw",
                            "RW": True,
                        }
                    ],
                    "NetworkSettings": {"Networks": {}},
                }
            }
            # Exercise the actual path guard without removing a host container.
            with patch.object(runner.subprocess, "run") as cleanup, self.assertRaisesRegex(
                runner.ReleaseManagerError, "nested under live state source"
            ):
                runner.create_preprod_container(
                    live=live,
                    candidate_image="jason-runtime:test",
                    candidate_sha=SHA_A,
                    state_root=state_root,
                    release_id="release-test",
                )

            cleanup.assert_called_once()
            self.assertEqual(cleanup.call_args.args[0], [
                "docker", "rm", "-f", "jason-runtime-preprod-" + SHA_A[:12],
            ])

    def test_postcutover_verifier_waits_for_healthy_runtime(self):
        with patch.object(
            runner,
            "output",
            side_effect=[
                '[{"State":{"Health":{"Status":"starting"}}}]',
                '[{"State":{"Health":{"Status":"healthy"}},"Config":{"Labels":{"com.teamaot.jason.source_revision":"'
                + SHA_A
                + '"}},"Image":"sha256:test"}]',
                '[{"State":{"Health":{"Status":"healthy"}},"Config":{"Labels":{"com.teamaot.jason.source_revision":"'
                + SHA_A
                + '"}},"Image":"sha256:test"}]',
            ],
        ), patch.object(runner.time, "sleep"):
            result = runner.wait_live_runtime(attempts=2, interval_seconds=0)
        self.assertEqual(result["revision"], SHA_A)

    @empty_rollback_inventory
    def test_prepare_release_discovers_live_rollback_and_runs_preprod(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            created = {
                "release_id": runner.record_id(SHA_A),
                "state": "release_candidate",
                "release_candidate": {
                    "candidate_sha": SHA_A,
                    "artifact_digest": "sha256:test",
                    "image": "jason-runtime:test",
                    "immutable": True,
                },
            }
            with (
                patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
                patch.object(runner, "create_record", return_value=created) as create_record,
                patch.object(runner, "run_preproduction", return_value={**created, "state": "production_eligible"}) as preprod,
            ):
                result = runner.prepare_release(
                    ROOT,
                    state_root,
                    SHA_A,
                    "todo",
                )
            self.assertEqual(result["state"], "production_eligible")
            self.assertEqual(create_record.call_args.kwargs["rollback_sha"], SHA_B)
            self.assertFalse(create_record.call_args.kwargs["owner_approved"])
            preprod.assert_called_once()

    def test_prepare_release_admits_fresh_reviewed_open_breaker_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            recovery = {
                "profile_id": "provider_identity_and_authority_recovery",
                "candidate_sha": SHA_A,
                "rollback_sha": SHA_B,
                "alignment": {
                    "runtime_revision": SHA_B,
                    "mcp_revision": SHA_B,
                    "host_revision": SHA_B,
                },
            }
            created = {
                "release_id": runner.record_id(SHA_A),
                "state": "release_candidate",
                "release_candidate": {"candidate_sha": SHA_A},
            }
            with (
                patch.object(runner, "reconcile_stopped_rollback_retention"),
                patch.object(
                    runner,
                    "prepare_open_breaker_recovery_alignment",
                    return_value=recovery,
                ) as recovery_check,
                patch.object(runner, "revalidate_circuit_breaker") as breaker,
                patch.object(runner, "live_runtime") as live,
                patch.object(runner, "create_record", return_value=created) as create_record,
                patch.object(
                    runner,
                    "run_preproduction",
                    return_value={**created, "state": "production_eligible"},
                ),
            ):
                result = runner.prepare_release(
                    ROOT, state_root, SHA_A, "release_blocker"
                )
            self.assertEqual(result["state"], "production_eligible")
            recovery_check.assert_called_once()
            breaker.assert_not_called()
            live.assert_not_called()
            self.assertEqual(create_record.call_args.kwargs["rollback_sha"], SHA_B)

    @empty_rollback_inventory
    def test_prepare_release_is_idempotent_after_production_eligible(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            release_id = runner.record_id(SHA_A)
            runner.atomic_json(
                state_root / "records" / f"{release_id}.json",
                {
                    "release_id": release_id,
                    "state": "production_eligible",
                    "change_class": "todo",
                    "release_candidate": {"candidate_sha": SHA_A},
                },
            )
            with patch.object(runner, "live_runtime") as live:
                result = runner.prepare_release(
                    ROOT,
                    state_root,
                    SHA_A,
                    "todo",
                )
            self.assertEqual(result["state"], "production_eligible")
            live.assert_not_called()

    def test_exact_sha_rejects_symbolic_ref(self):
        with self.assertRaises(runner.ReleaseManagerError):
            runner.exact_sha("main", "candidate_sha")


    def test_publish_production_closeout_requires_documentation_and_board_success(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            script = repo / "tools" / "publish_documentation_reconciliation.sh"
            script.parent.mkdir(parents=True)
            script.write_text("#!/bin/sh\n", encoding="utf-8")
            with patch.object(
                runner,
                "run",
                return_value=(
                    "DOCUMENTATION_SUCCESS_RECONCILIATION=PASS mode=production\n"
                    "CONTROL_BOARD_PUBLICATION=PASS"
                ),
            ) as execute:
                result = runner.publish_production_closeout(repo, SHA_A)
            self.assertEqual(result, {"documentation": "pass", "control_board": "pass"})
            self.assertEqual(execute.call_args.args[0][1:], ["production", SHA_A])

    def test_control_state_circuit_breaker_revalidates_only_against_last_known_good(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            manifest = {"revision": SHA_B, "complete": True, "observed_at": "2026-10-07T19:00:00+00:00"}
            runner.set_last_known_good(state_root, manifest, release_id="release-baseline")
            record = {
                "release_id": runner.record_id(SHA_A),
                "release_candidate": {"candidate_sha": SHA_A},
            }
            runner.open_circuit_breaker(
                state_root,
                record,
                reason="synthetic failure",
                rollback_verified=True,
            )
            self.assertEqual(
                runner.load_control_state(state_root)["circuit_breaker"]["state"],
                "open",
            )
            with patch.object(runner, "capture_production_manifest", return_value=manifest) as capture:
                state = runner.revalidate_circuit_breaker(state_root)
            capture.assert_called_once_with(SHA_B)
            self.assertEqual(state["circuit_breaker"]["state"], "closed")
            self.assertEqual(
                state["circuit_breaker"]["reason"],
                "authoritative_health_revalidated",
            )

    def test_open_circuit_breaker_fails_closed_without_valid_lkg(self):
        with tempfile.TemporaryDirectory() as td:
            state_root = Path(td)
            runner.save_control_state(
                state_root,
                {
                    "circuit_breaker": {"state": "open", "reason": "test"},
                    "last_known_good": None,
                },
            )
            with self.assertRaisesRegex(runner.ReleaseManagerError, "no valid last-known-good"):
                runner.revalidate_circuit_breaker(state_root)

    def test_controller_identity_pin_rejects_policy_change(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            policy = repo / "config" / "release-manager-policy.json"
            policy.parent.mkdir(parents=True)
            policy.write_text('{"version":1}\n', encoding="utf-8")
            candidate = repo / "tools" / "release_manager_host_runner.py"
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(b"candidate")
            pin = runner.controller_identity(repo)
            policy.write_text('{"version":2}\n', encoding="utf-8")
            with self.assertRaisesRegex(runner.ReleaseManagerError, "changed mid-transaction: policy_digest"):
                runner.verify_controller_identity(pin, repo)

    def test_operator_recovery_requires_owner_review_backup_and_git_main(self):
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_root = root / SHA_B
            new_root = root / SHA_A
            old = old_root / "tools" / "release_manager_host_runner.py"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"root-owned-original-runner")
            new = new_root / "tools" / "release_manager_host_runner.py"
            new.parent.mkdir(parents=True)
            new.write_bytes(b"reviewed-fixed-runner")
            policy = new_root / "config" / "release-manager-policy.json"
            policy.parent.mkdir(parents=True)
            policy.write_text("{}", encoding="utf-8")
            installed = root / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(new.read_bytes())
            installed.chmod(0o755)
            source_link = installed.parent / "release-manager-source"
            source_link.symlink_to(old_root, target_is_directory=True)
            backup = installed.with_name(
                installed.name + ".recovery-backup-"
                + runner.file_digest(old)[len("sha256:"):][:16]
            )
            backup.write_bytes(old.read_bytes())
            backup.chmod(0o600)
            review_path = root / "material-review.json"
            review = {
                "schema_version": "1.0", "status": "approved",
                "source_revision": SHA_A, "recorded_by": "person-al",
            }
            review_path.write_text(json.dumps(review), encoding="utf-8")

            def git_result(args, **kwargs):
                if "show" in args:
                    return new.read_bytes()
                if "refs/remotes/origin/main" in args:
                    return SHA_A
                if "rev-parse" in args:
                    return SHA_A
                raise AssertionError("unreviewed git operation: " + str(args))

            with (
                patch.object(runner, "CONTROLLER_SOURCE", installed),
                patch.object(runner.Path, "home", return_value=root),
                patch.object(runner, "CONTROLLER_RECOVERY_MANAGED_REPO", root / "managed"),
                patch.object(runner, "CONTROLLER_RECOVERY_OWNER_REVIEW", review_path),
                patch.object(runner, "_controller_recovery_old_source_verified", return_value=True),
                patch.object(runner, "accepted_engineering_manager_routing", return_value=None),
                patch.object(runner.subprocess, "check_output", side_effect=git_result),
            ):
                pin = runner.controller_identity(new_root)
                self.assertEqual(pin["controller_recovery_mode"], "canonical_owner_recovery")
                self.assertEqual(pin["executing_controller_revision"], SHA_A)
                self.assertEqual(pin["controller_recovery_old_source"], str(old))
                # The privileged host reconciliation changes the source link
                # from old N to new N+1. Immutable old provenance is pinned.
                source_link.unlink()
                source_link.symlink_to(new_root, target_is_directory=True)
                attested = runner.verify_controller_identity(
                    pin, new_root, installed_candidate=True,
                    installed_runner=installed,
                )
                self.assertEqual(attested["controller_handoff"], "staged_for_next_transaction")
                self.assertEqual(attested["executing_controller_digest"], pin["executing_controller_digest"])

                review["status"] = "denied"
                review_path.write_text(json.dumps(review), encoding="utf-8")
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "owner review does not match"
                ):
                    runner.verify_controller_identity(
                        pin, new_root, installed_candidate=True,
                        installed_runner=installed,
                    )
                review["status"] = "approved"
                review["source_revision"] = SHA_B
                review_path.write_text(json.dumps(review), encoding="utf-8")
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "owner review does not match"
                ):
                    runner.verify_controller_identity(
                        pin, new_root, installed_candidate=True,
                        installed_runner=installed,
                    )
                review["source_revision"] = SHA_A
                review_path.write_text(json.dumps(review), encoding="utf-8")
                backup.write_bytes(b"altered-backup")
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "backup missing or altered"
                ):
                    runner.verify_controller_identity(
                        pin, new_root, installed_candidate=True,
                        installed_runner=installed,
                    )
                backup.write_bytes(old.read_bytes())
                new.write_bytes(b"unreviewed-candidate")
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "installed candidate differs"
                ):
                    runner.verify_controller_identity(
                        pin, new_root, installed_candidate=True,
                        installed_runner=installed,
                    )

    def test_operator_recovery_missing_review_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / SHA_A
            old = root / SHA_B / "tools" / "release_manager_host_runner.py"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"old")
            installed = root / "release_manager_host_runner.py"
            installed.write_bytes(b"new")
            backup = installed.with_name(
                installed.name + ".recovery-backup-"
                + runner.file_digest(old)[len("sha256:"):][:16]
            )
            backup.write_bytes(b"old")
            backup.chmod(0o600)
            (repo / "tools").mkdir(parents=True)
            (repo / "tools" / "release_manager_host_runner.py").write_bytes(b"new")
            with (
                patch.object(runner, "_controller_recovery_old_source_verified", return_value=True),
                patch.object(runner, "CONTROLLER_RECOVERY_OWNER_REVIEW", root / "missing-review.json"),
                patch.object(runner.subprocess, "check_output", side_effect=[
                    SHA_A, SHA_A, b"new",
                ]),
            ):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "exact owner review missing"
                ):
                    runner._operator_recovery_identity(repo, installed, old)

    def test_controller_self_update_pins_old_runner_and_attests_installed_new_runner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "candidate"
            policy = repo / "config" / "release-manager-policy.json"
            policy.parent.mkdir(parents=True)
            policy.write_text("{}", encoding="utf-8")
            candidate = repo / "tools" / "release_manager_host_runner.py"
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(b"reviewed-new-controller")
            old = root / SHA_B / "tools" / "release_manager_host_runner.py"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"immutable-old-controller")
            installed = root / "installed" / "release_manager_host_runner.py"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(candidate.read_bytes())
            with patch.object(runner, "CONTROLLER_SOURCE", old):
                pin = runner.controller_identity(repo)
                self.assertNotEqual(pin["executing_controller_digest"], pin["candidate_controller_digest"])
                verified = runner.verify_controller_identity(
                    pin, repo, installed_candidate=True, installed_runner=installed
                )
                self.assertEqual(verified["executing_controller_revision"], SHA_B)
                self.assertEqual(verified["executing_controller_digest"], pin["executing_controller_digest"])
                self.assertEqual(verified["installed_controller_digest"], pin["candidate_controller_digest"])
                self.assertEqual(verified["controller_handoff"], "staged_for_next_transaction")

                # Reject a compromised installed N+1, a compromised immutable
                # candidate, a replaced running N, and policy changes.
                installed.write_bytes(b"unexpected-new-controller")
                with self.assertRaisesRegex(runner.ReleaseManagerError, "installed Production Manager controller differs"):
                    runner.verify_controller_identity(pin, repo, installed_candidate=True, installed_runner=installed)
                installed.write_bytes(candidate.read_bytes())
                candidate.write_bytes(b"tampered-candidate")
                with self.assertRaisesRegex(runner.ReleaseManagerError, "candidate_controller_digest"):
                    runner.verify_controller_identity(pin, repo, installed_candidate=True, installed_runner=installed)
                candidate.write_bytes(b"reviewed-new-controller")
                old.write_bytes(b"tampered-active-controller")
                with self.assertRaisesRegex(runner.ReleaseManagerError, "executing_controller_digest"):
                    runner.verify_controller_identity(pin, repo, installed_candidate=True, installed_runner=installed)
                old.write_bytes(b"immutable-old-controller")
                policy.write_text("changed", encoding="utf-8")
                with self.assertRaisesRegex(runner.ReleaseManagerError, "policy_digest"):
                    runner.verify_controller_identity(pin, repo, installed_candidate=True, installed_runner=installed)

    def test_scheduled_installed_controller_copy_changes_only_for_next_transaction(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_root = root / SHA_B
            new_root = root / SHA_A
            old = old_root / "tools" / "release_manager_host_runner.py"
            new = new_root / "tools" / "release_manager_host_runner.py"
            old.parent.mkdir(parents=True)
            new.parent.mkdir(parents=True)
            old.write_bytes(b"immutable-old-version")
            new.write_bytes(b"reviewed-new-version")
            (new_root / "config").mkdir()
            (new_root / "config" / "release-manager-policy.json").write_text("{}")
            installed = root / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(old.read_bytes())
            active_source = installed.parent / "release-manager-source"
            active_source.symlink_to(old_root, target_is_directory=True)

            # Simulate the actual user-systemd ExecStart path, not a command
            # launched directly from /opt/jason/releases/<old SHA>/tools.
            with patch.object(runner, "CONTROLLER_SOURCE", installed), patch.object(
                runner.Path, "home", return_value=root
            ):
                pin = runner.controller_identity(new_root)
                self.assertEqual(pin["executing_controller_revision"], SHA_B)
                self.assertEqual(
                    pin["executing_controller_immutable_path"], str(old)
                )
                installed.write_bytes(new.read_bytes())
                active_source.unlink()
                active_source.symlink_to(new_root, target_is_directory=True)

                verified = runner.verify_controller_identity(
                    pin, new_root, installed_candidate=True
                )
                self.assertEqual(verified["executing_controller_revision"], SHA_B)
                self.assertEqual(
                    verified["executing_controller_digest"], runner.file_digest(old)
                )
                self.assertEqual(
                    verified["installed_controller_digest"], runner.file_digest(new)
                )
                # A fresh future invocation resolves N+1 as active, only
                # AFTER old transaction returns and releases its flock.
                successor = runner.controller_identity(new_root)
                self.assertEqual(successor["executing_controller_revision"], SHA_A)
                self.assertNotEqual(
                    successor["executing_controller_digest"],
                    verified["executing_controller_digest"],
                )
                old.write_bytes(b"modified-immutable-old")
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "executing_controller_digest"
                ):
                    runner.verify_controller_identity(
                        pin, new_root, installed_candidate=True
                    )

    def test_scheduled_controller_requires_immutable_source_match_at_entry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = root / SHA_B
            old = release / "tools" / "release_manager_host_runner.py"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"immutable-old")
            new = root / SHA_A
            c = new / "tools" / "release_manager_host_runner.py"
            c.parent.mkdir(parents=True)
            c.write_bytes(b"reviewed-new")
            (new / "config").mkdir()
            (new / "config" / "release-manager-policy.json").write_text("{}")
            installed = root / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(b"untrusted-installed-runner")
            (installed.parent / "release-manager-source").symlink_to(
                release, target_is_directory=True
            )
            with patch.object(runner, "CONTROLLER_SOURCE", installed), patch.object(
                runner.Path, "home", return_value=root
            ), patch.object(runner, "accepted_engineering_manager_routing", return_value=None):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "controller recovery old source is not root immutable"
                ):
                    runner.controller_identity(new)

    def test_scheduled_controller_refuses_missing_immutable_source_link(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / SHA_A
            c = candidate / "tools" / "release_manager_host_runner.py"
            c.parent.mkdir(parents=True)
            c.write_bytes(b"reviewed-candidate")
            (candidate / "config").mkdir()
            (candidate / "config" / "release-manager-policy.json").write_text("{}")
            installed = root / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(b"old-controller")
            with patch.object(runner, "CONTROLLER_SOURCE", installed), patch.object(
                runner.Path, "home", return_value=root
            ):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "immutable source link missing"
                ):
                    runner.controller_identity(candidate)

    def test_closeout_records_both_controller_digests_and_staged_handoff(self):
        source = (ROOT / "tools" / "release_manager_host_runner.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            '"executing_controller_digest": controller_verified["executing_controller_digest"]',
            source,
        )
        self.assertIn(
            '"installed_controller_digest": controller_verified["installed_controller_digest"]',
            source,
        )
        self.assertIn(
            '"controller_handoff": controller_verified["controller_handoff"]',
            source,
        )

    def test_controller_self_update_rejects_missing_installed_controller(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "candidate"
            p = repo / "config" / "release-manager-policy.json"
            p.parent.mkdir(parents=True)
            p.write_text("{}", encoding="utf-8")
            c = repo / "tools" / "release_manager_host_runner.py"
            c.parent.mkdir(parents=True)
            c.write_bytes(b"candidate")
            pin = runner.controller_identity(repo)
            with self.assertRaisesRegex(runner.ReleaseManagerError, "installed Production Manager controller differs"):
                runner.verify_controller_identity(
                    pin, repo, installed_candidate=True,
                    installed_runner=root / "nonexistent" / "runner.py"
                )

    def test_change_risk_classifies_release_manager_as_production_control_core(self):
        self.assertEqual(
            runner.classify_change_risk(
                "release_blocker",
                ["tools/release_manager_host_runner.py"],
            ),
            "production_control_core",
        )
        self.assertEqual(
            runner.classify_change_risk("todo", ["docs/operations/example.md"]),
            "normal",
        )

    def test_functional_smoke_requires_runtime_mcp_host_alignment_and_http_health(self):
        with (
            patch.object(
                runner,
                "live_production_alignment",
                return_value={
                    "runtime_revision": SHA_A,
                    "mcp_revision": SHA_A,
                    "host_revision": SHA_A,
                },
            ),
            patch.object(runner, "live_mcp", return_value={"revision": SHA_A}),
            patch.object(runner, "output", return_value="200\n") as output,
        ):
            result = runner.run_functional_smoke_tests(SHA_A)
        self.assertTrue(result["passed"])
        self.assertEqual(output.call_args.args[0][:3], ["docker", "exec", "jason-runtime"])
        self.assertEqual(result["runtime_healthz_http_status"], 200)
        self.assertTrue(result["runtime_mcp_host_alignment"])

    def test_release_policy_requires_hardening_production_evidence(self):
        import json

        policy = json.loads((ROOT / "config" / "release-manager-policy.json").read_text(encoding="utf-8"))
        production = policy["production"]
        self.assertTrue(production["circuit_breaker_required"])
        self.assertTrue(production["last_known_good_manifest_required"])
        self.assertTrue(production["controller_identity_pinning_required"])
        self.assertTrue(production["functional_smoke_test_required"])
        required = set(policy["required_production_verification_evidence"])
        self.assertTrue(
            {
                "functional_smoke_tests_passed",
                "controller_identity_verified",
                "last_known_good_manifest_captured",
                "pre_mutation_health_passed",
                "production_manifest_complete",
                "desired_state_converged",
            }.issubset(required)
        )

    def test_publish_production_closeout_fails_closed_without_board_publication(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            script = repo / "tools" / "publish_documentation_reconciliation.sh"
            script.parent.mkdir(parents=True)
            script.write_text("#!/bin/sh\n", encoding="utf-8")
            with patch.object(
                runner,
                "run",
                return_value="DOCUMENTATION_SUCCESS_RECONCILIATION=PASS mode=production",
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "control-board publication"):
                    runner.publish_production_closeout(repo, SHA_A)


if __name__ == "__main__":
    unittest.main()


def test_release_manager_preflights_managed_host_reconciliation_contract():
    text = (ROOT / "tools" / "release_manager_host_runner.py").read_text(encoding="utf-8")
    assert "verify_candidate_host_reconciliation_contract" in text
    assert "verify_host_reconciliation_evidence" in text
    assert "host_reconciliation_candidate_script_verified" in text
    assert "managed_engineering_source_verified" in text
    assert "managed_documentation_source_verified" in text
    assert "developer_checkout_dependency_absent" in text
    assert "host_reconciliation_preflight_passed" in text


def test_missing_lkg_recovery_requires_approval_and_clean_drift(tmp_path):
    import json
    state = tmp_path
    sha = SHA_A
    record = {"state": "closed", "production": {"verified_at": "2026-10-09T13:11:56+00:00", "live_sha": sha}}
    (state / 'records').mkdir()
    (state / 'records' / f'release-{sha[:16]}.json').write_text(json.dumps(record))
    control = {"schema_version": "1.0", "circuit_breaker": {"state": "open"}, "last_known_good": None}
    (state / 'production-control-state.json').write_text(json.dumps(control))
    (state / 'production-drift.json').write_text(json.dumps({"schema_version": "1.0", "status": "drift_detected", "problems": [{"kind": "failed_user_unit"}]}))
    with __import__('pytest').raises(runner.ReleaseManagerError, match='explicit owner'):
        runner.recover_missing_last_known_good(state, sha, owner_approved=False)
    with patch.object(runner, 'capture_production_manifest') as manifest:
        with __import__('pytest').raises(runner.ReleaseManagerError, match='drift remains'):
            runner.recover_missing_last_known_good(state, sha, owner_approved=True)
        manifest.assert_not_called()
    assert json.loads((state / 'production-control-state.json').read_text()) == control
    (state / 'production-drift.json').write_text(json.dumps({"schema_version": "1.0", "status": "pass", "observed_at": datetime.now(timezone.utc).isoformat(), "problems": []}))
    with patch.object(runner, 'capture_production_manifest', return_value={"complete": True, "revision": sha, "observed_at": "now"}):
        result = runner.recover_missing_last_known_good(state, sha, owner_approved=True)
    assert result['recovered'] is True
    assert json.loads((state / 'production-control-state.json').read_text())['last_known_good']['manifest']['revision'] == sha


def test_missing_lkg_recovery_rejects_stale_clean_drift(tmp_path):
    import json
    sha = SHA_A
    (tmp_path / 'records').mkdir()
    (tmp_path / 'records' / f'release-{sha[:16]}.json').write_text(json.dumps({'state': 'closed', 'production': {'verified_at': 'now', 'live_sha': sha}}))
    original = {'schema_version': '1.0', 'circuit_breaker': {'state': 'open'}, 'last_known_good': None}
    (tmp_path / 'production-control-state.json').write_text(json.dumps(original))
    (tmp_path / 'production-drift.json').write_text(json.dumps({'schema_version': '1.0', 'status': 'pass', 'observed_at': '2025-01-01T00:00:00+00:00', 'problems': []}))
    with patch.object(runner, 'capture_production_manifest') as capture:
        with __import__('pytest').raises(runner.ReleaseManagerError, match='not fresh'):
            runner.recover_missing_last_known_good(tmp_path, sha, owner_approved=True)
        capture.assert_not_called()
    selfcheck = json.loads((tmp_path / 'production-control-state.json').read_text())
    assert selfcheck == original

@empty_rollback_inventory
class GovernedReleaseReissueTests(unittest.TestCase):
    def test_verified_rollback_creates_new_attempt_and_preserves_history(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            historical = {'release_id': runner.record_id(SHA_A), 'state': 'rolled_back',
                'failure': {'rollback_verified': True},
                'release_candidate': {'candidate_sha': SHA_A}}
            runner.atomic_json(runner.record_path(root, runner.record_id(SHA_A)), historical)
            def create(**kw):
                return {'release_id': kw['release_id_override'], 'state': 'release_candidate'}
            with patch.object(runner, 'revalidate_circuit_breaker'), \
                 patch.object(runner, 'live_runtime', return_value={'revision': SHA_B}), \
                 patch.object(runner, 'create_record', side_effect=create), \
                 patch.object(runner, 'run_preproduction', side_effect=lambda repo, state_root, record: record):
                result = runner.prepare_release(ROOT, root, SHA_A, 'release_blocker', reissue_rolled_back=True)
            self.assertEqual(result['release_id'], runner.record_id(SHA_A) + '-retry-1')
            self.assertEqual(result['reissued_from'], runner.record_id(SHA_A))
            self.assertEqual(runner.load_record(root, runner.record_id(SHA_A)), historical)

    def test_verified_recovery_rollback_reissues_under_open_breaker(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = runner.record_id(SHA_A)
            historical = {
                "release_id": base,
                "state": "rolled_back",
                "failure": {"rollback_verified": True},
                "rollback_sha": SHA_B,
                "release_candidate": {"candidate_sha": SHA_A},
                "precreate_open_breaker_recovery": {
                    "profile_id": "provider_identity_and_authority_recovery",
                    "rollback_sha": SHA_B,
                },
            }
            runner.atomic_json(runner.record_path(root, base), historical)

            def create(**kw):
                return {"release_id": kw["release_id_override"], "state": "release_candidate"}

            with patch.object(
                    runner, "governed_open_breaker_recovery_context",
                    return_value={"rollback_sha": SHA_B, "profile_id": "provider_identity_and_authority_recovery"},
                 ), \
                 patch.object(
                    runner, "revalidate_circuit_breaker",
                    side_effect=AssertionError("ordinary breaker revalidation used"),
                 ), \
                 patch.object(
                    runner, "live_runtime",
                    side_effect=AssertionError("live runtime used for recovery retry"),
                 ), \
                 patch.object(runner, "create_record", side_effect=create), \
                 patch.object(runner, "run_preproduction", side_effect=lambda repo, state_root, record: record):
                result = runner.prepare_release(
                    ROOT, root, SHA_A, "release_blocker", reissue_rolled_back=True
                )
            self.assertEqual(result["release_id"], base + "-retry-1")
            self.assertEqual(result["reissued_from"], base)
            self.assertEqual(runner.load_record(root, base), historical)

    def test_reconstructed_failed_attempt_with_restored_receipt_can_reissue(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = runner.record_id(SHA_A)
            scope_sha = "c" * 64
            declaration_sha = "sha256:" + "d" * 64
            original = {
                "release_id": base,
                "state": "failed",
                "rollback_sha": SHA_B,
                "manual_scope_review": {"scope_sha256": scope_sha},
                "one_transaction_freeze_exception": {
                    "declaration_sha256": declaration_sha,
                },
                "release_candidate": {"candidate_sha": SHA_A},
            }
            runner.atomic_json(runner.record_path(root, base), original)
            freeze = root / runner.PRODUCTION_FREEZE_MARKER
            freeze.write_bytes(b"frozen\n")
            freeze.chmod(0o600)
            freeze_sha = __import__("hashlib").sha256(freeze.read_bytes()).hexdigest()
            receipt = {
                "schema_version": "2.0",
                "authorization": "signed_teams_one_transaction_unfreeze",
                "release_id": base,
                "candidate_sha": SHA_A,
                "rollback_sha": SHA_B,
                "scope_sha256": scope_sha,
                "declaration_sha256": declaration_sha,
                "freeze_restored": True,
                "status": "deployment_returned",
                "release_state_after": "failed",
                "standing_authority": False,
                "additional_provider_or_endpoint_authority": False,
                "freeze_sha256_before": freeze_sha,
                "freeze_sha256_after": freeze_sha,
            }
            receipt_path = root / "owner-unfreeze-receipts" / (base + ".json")
            runner.atomic_json(receipt_path, receipt)

            def create(**kw):
                return {"release_id": kw["release_id_override"], "state": "release_candidate"}

            def recovery_context(*args, **kwargs):
                self.assertEqual(args[2]["state"], "failed")
                self.assertEqual(
                    kwargs.get("allowed_record_states"),
                    frozenset({"failed", "rolled_back", "production_eligible"}),
                )
                return {"rollback_sha": SHA_B, "profile_id": "provider_identity_and_authority_recovery"}

            with patch.object(
                    runner, "governed_open_breaker_recovery_context",
                    side_effect=recovery_context,
                 ), \
                 patch.object(
                    runner, "revalidate_circuit_breaker",
                    side_effect=AssertionError("ordinary breaker revalidation used"),
                 ), \
                 patch.object(
                    runner, "live_runtime",
                    side_effect=AssertionError("live runtime used for recovery reissue"),
                 ), \
                 patch.object(runner, "create_record", side_effect=create), \
                 patch.object(runner, "run_preproduction", side_effect=lambda repo, state_root, record: record):
                result = runner.prepare_release(
                    ROOT, root, SHA_A, "release_blocker", reissue_rolled_back=True
                )
            self.assertEqual(result["release_id"], base + "-retry-1")
            self.assertEqual(result["reissued_from"], base)
            self.assertEqual(runner.load_record(root, base), original)

    def test_reconstructed_pre_mutation_attempt_with_restored_receipt_can_reissue(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base = runner.record_id(SHA_A)
            scope_sha = "c" * 64
            declaration_sha = "sha256:" + "d" * 64
            original = {
                "release_id": base,
                "state": "production_eligible",
                "rollback_sha": SHA_B,
                "manual_scope_review": {"scope_sha256": scope_sha},
                "one_transaction_freeze_exception": {
                    "declaration_sha256": declaration_sha,
                },
                "release_candidate": {"candidate_sha": SHA_A},
                "owner_approval": {
                    "approved": True,
                    "candidate_sha": SHA_A,
                },
                "precreate_open_breaker_recovery": {
                    "alignment": {
                        "runtime_image_id": "runtime-lkg",
                        "mcp_image_id": "mcp-lkg",
                    },
                },
                "production": None,
                "failure": None,
            }
            runner.atomic_json(runner.record_path(root, base), original)
            freeze = root / runner.PRODUCTION_FREEZE_MARKER
            freeze.write_bytes(b"frozen\n")
            freeze.chmod(0o600)
            freeze_sha = __import__("hashlib").sha256(freeze.read_bytes()).hexdigest()
            receipt = {
                "schema_version": "2.0",
                "authorization": "signed_teams_one_transaction_unfreeze",
                "release_id": base,
                "candidate_sha": SHA_A,
                "rollback_sha": SHA_B,
                "scope_sha256": scope_sha,
                "declaration_sha256": declaration_sha,
                "freeze_restored": True,
                "status": "deployment_returned",
                "release_state_after": "production_eligible",
                "standing_authority": False,
                "additional_provider_or_endpoint_authority": False,
                "freeze_sha256_before": freeze_sha,
                "freeze_sha256_after": freeze_sha,
            }
            receipt_path = root / "owner-unfreeze-receipts" / (base + ".json")
            runner.atomic_json(receipt_path, receipt)

            with patch.object(
                    runner, "live_runtime_unchecked_health",
                    return_value={"revision": SHA_B, "image_id": "runtime-lkg"},
                 ), patch.object(
                    runner, "live_mcp",
                    return_value={"revision": SHA_B, "image_id": "mcp-lkg"},
                 ), patch.object(
                    runner.Path, "resolve",
                    return_value=Path("/opt/jason/releases") / SHA_B,
                 ):
                self.assertTrue(
                    runner.restored_failed_freeze_receipt_allows_reissue(
                        root, original, SHA_A
                    )
                )

            # Any observed runtime revision change proves production moved and must fail closed.
            with patch.object(
                    runner, "live_runtime_unchecked_health",
                    return_value={"revision": SHA_A, "image_id": "runtime-lkg"},
                 ), patch.object(
                    runner, "live_mcp",
                    return_value={"revision": SHA_B, "image_id": "mcp-lkg"},
                 ), patch.object(
                    runner.Path, "resolve",
                    return_value=Path("/opt/jason/releases") / SHA_B,
                 ):
                self.assertFalse(
                    runner.restored_failed_freeze_receipt_allows_reissue(
                        root, original, SHA_A
                    )
                )

    def test_unverified_rollback_cannot_reissue(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            runner.atomic_json(runner.record_path(root, runner.record_id(SHA_A)),
                {'release_id': runner.record_id(SHA_A), 'state': 'rolled_back',
                 'failure': {'rollback_verified': False},
                 'release_candidate': {'candidate_sha': SHA_A}})
            with patch.object(runner, 'revalidate_circuit_breaker'):
                with self.assertRaisesRegex(runner.ReleaseManagerError, 'verified rolled-back'):
                    runner.prepare_release(ROOT, root, SHA_A, 'release_blocker', reissue_rolled_back=True)


@empty_rollback_inventory
def test_governed_reissue_rejects_concurrent_pending_attempt():
    import pytest
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        base = runner.record_id(SHA_A)
        runner.atomic_json(runner.record_path(root, base), {
            'release_id': base, 'state': 'rolled_back', 'failure': {'rollback_verified': True},
            'release_candidate': {'candidate_sha': SHA_A}})
        runner.atomic_json(runner.record_path(root, base + '-retry-1'), {
            'release_id': base + '-retry-1', 'state': 'production_eligible',
            'release_candidate': {'candidate_sha': SHA_A}})
        with patch.object(runner, 'revalidate_circuit_breaker'):
            with pytest.raises(runner.ReleaseManagerError, match='existing retry attempt'):
                runner.prepare_release(ROOT, root, SHA_A, 'release_blocker', reissue_rolled_back=True)



class ManagedHostSourceMirrorContractTests(unittest.TestCase):
    """A missing candidate is fetched BEFORE the root reconciliation spool."""

    def _repo(self, root: Path) -> Path:
        p = root / "managed-git-source"
        p.mkdir()
        return p

    def test_lkg_local_source_uses_no_remote_network(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo(Path(td))
            calls = []
            def git(argv, **kwargs):
                operation = argv[5:]
                calls.append(operation)
                if operation[:1] in (["remote"], ["fetch"]):
                    self.fail("known local LKG must not depend on network")
                return subprocess.CompletedProcess(argv, 0)
            with patch.object(runner.subprocess, "run", side_effect=git):
                runner.ensure_managed_host_source_revision(SHA_A, managed_repo=repo)
            self.assertEqual(
                [c[0] for c in calls], ["cat-file", "merge-base"]
            )

    def test_missing_exact_source_refreshes_only_managed_protected_main(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo(Path(td))
            present = [False]
            calls = []
            def git(argv, **kwargs):
                op = argv[5:]
                calls.append(op)
                if op[:2] == ["cat-file", "-e"]:
                    return subprocess.CompletedProcess(argv, 0 if present[0] else 1)
                if op[:1] == ["merge-base"]:
                    return subprocess.CompletedProcess(argv, 0 if present[0] else 1)
                if op[:3] == ["remote", "get-url", "origin"]:
                    return subprocess.CompletedProcess(
                        argv, 0, stdout="https://github.com/al-teamaot-com/jason.git\n"
                    )
                if op[:1] == ["fetch"]:
                    present[0] = True
                    return subprocess.CompletedProcess(argv, 0)
                self.fail(f"unexpected git action: {op}")
            with patch.object(runner.subprocess, "run", side_effect=git):
                runner.ensure_managed_host_source_revision(SHA_A, managed_repo=repo)
            fetches = [c for c in calls if c[0] == "fetch"]
            self.assertEqual(fetches, [
                ["fetch", "--no-tags", "origin",
                 "refs/heads/main:refs/remotes/origin/main"]
            ])
            self.assertEqual(calls[-1][:1], ["merge-base"])

    def test_unknown_remote_cannot_satisfy_release_root(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo(Path(td))
            def git(argv, **kwargs):
                op = argv[5:]
                if op[:1] == ["fetch"]:
                    self.fail("untrusted origin cannot be fetched")
                if op[:1] == ["remote"]:
                    return subprocess.CompletedProcess(
                        argv, 0, stdout="https://example.invalid/not-authoritative.git\n"
                    )
                return subprocess.CompletedProcess(argv, 1)
            with patch.object(runner.subprocess, "run", side_effect=git):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "not authoritative"
                ):
                    runner.ensure_managed_host_source_revision(SHA_A, managed_repo=repo)

    def test_network_timeout_never_allows_root_source_request(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo(Path(td))
            def git(argv, **kwargs):
                op = argv[5:]
                if op[:1] == ["remote"]:
                    return subprocess.CompletedProcess(
                        argv, 0, stdout="https://github.com/al-teamaot-com/jason.git"
                    )
                if op[:1] == ["fetch"]:
                    raise subprocess.TimeoutExpired(argv, timeout=120)
                return subprocess.CompletedProcess(argv, 1)
            with patch.object(runner.subprocess, "run", side_effect=git):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "mirror refresh unavailable"
                ):
                    runner.ensure_managed_host_source_revision(SHA_A, managed_repo=repo)

    def test_missing_after_fetch_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo(Path(td))
            def git(argv, **kwargs):
                op = argv[5:]
                if op[:1] == ["remote"]:
                    return subprocess.CompletedProcess(
                        argv, 0, stdout="https://github.com/al-teamaot-com/jason.git\n"
                    )
                if op[:1] == ["fetch"]:
                    return subprocess.CompletedProcess(argv, 0)
                return subprocess.CompletedProcess(argv, 1)
            with patch.object(runner.subprocess, "run", side_effect=git):
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, "lacks the exact candidate"
                ):
                    runner.ensure_managed_host_source_revision(SHA_A, managed_repo=repo)

    def test_no_spool_request_when_source_preflight_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "host-reconcile" / "requests").mkdir(parents=True)
            (root / "host-reconcile" / "results").mkdir(parents=True)
            with patch.object(runner, "require_host_reconciler_ready"), patch.object(
                runner, "ensure_managed_host_source_revision",
                side_effect=runner.ReleaseManagerError("source not synchronized"),
            ):
                with self.assertRaisesRegex(runner.ReleaseManagerError, "source not synchronized"):
                    runner.request_host_reconcile(root, SHA_A)
            self.assertFalse(list((root / "host-reconcile" / "requests").iterdir()))


def test_root_source_sync_is_before_any_live_production_mutation():
    import inspect
    source = inspect.getsource(runner._deploy_production_locked)
    preflight = source.index("ensure_managed_host_source_revision(candidate_sha)")
    production = source.index('gate_transition(repo, state_root, record, "production")')
    runtime = source.index("runtime_attempted = True")
    mcp = source.index("mcp_attempted = True")
    host = source.index("host_result = request_host_reconcile(")
    assert preflight < production < runtime < mcp < host


class HostReconciliationTimeoutContractTests(unittest.TestCase):
    def test_bound_covers_observed_service_activation_and_exporter(self):
        import inspect
        default = inspect.signature(runner.request_host_reconcile).parameters['timeout_seconds'].default
        self.assertGreater(default, 202 + 17 + 60)
        self.assertGreaterEqual(default, 4200)
        self.assertLessEqual(default, 4500)

    def test_absent_host_result_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'host-reconcile' / 'requests').mkdir(parents=True)
            (root / 'host-reconcile' / 'results').mkdir(parents=True)
            with patch.object(runner, 'require_host_reconciler_ready'), patch.object(runner, 'ensure_managed_host_source_revision'), patch.object(runner.time, 'monotonic', side_effect=[0.0, 2.0]):
                with self.assertRaisesRegex(runner.ReleaseManagerError, 'host reconciliation result timed out'):
                    runner.request_host_reconcile(root, SHA_A, timeout_seconds=1.0)


def test_explicit_promotion_reserves_retention_before_breaker_and_deploy():
    from unittest.mock import patch
    calls = []
    handle = object()
    with patch.object(runner, 'acquire_production_transaction_lock', return_value=handle), \
         patch.object(runner, 'require_pmv3_engineering_quiescent'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'require_current_protected_release_source'), \
         patch.object(runner, 'require_host_reconciler_ready'), \
         patch.object(runner, 'require_retired_mode_approval'), \
         patch.object(runner, 'release_production_transaction_lock', side_effect=lambda h: calls.append('unlock')), \
         patch.object(runner, 'reconcile_stopped_rollback_retention', side_effect=lambda: calls.append('retention')), \
         patch.object(runner, 'revalidate_circuit_breaker', side_effect=lambda root: calls.append('breaker')), \
         patch.object(runner, '_deploy_production_locked', side_effect=lambda *args: calls.append('deploy') or {'state':'closed'}):
        assert runner.deploy_production(ROOT, Path('/tmp/nonexistent'), {'state':'production_eligible'}) == {'state':'closed'}
    assert calls == ['retention', 'breaker', 'deploy', 'unlock']


def test_explicit_promotion_missing_root_reconciler_denies_cleanup():
    from unittest.mock import patch
    import pytest
    unlocked = []
    with patch.object(runner, 'acquire_production_transaction_lock', return_value=object()), \
         patch.object(runner, 'release_production_transaction_lock', side_effect=lambda h: unlocked.append(True)), \
         patch.object(runner, 'require_pmv3_engineering_quiescent'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'require_current_protected_release_source'), \
         patch.object(runner, 'require_host_reconciler_ready', side_effect=runner.ReleaseManagerError('root reconciler not ready')), \
         patch.object(runner, 'reconcile_stopped_rollback_retention') as cleanup, \
         patch.object(runner, 'revalidate_circuit_breaker') as breaker, \
         patch.object(runner, '_deploy_production_locked') as deploy:
        with pytest.raises(runner.ReleaseManagerError, match='root reconciler not ready'):
            runner.deploy_production(ROOT, Path('/tmp/nonexistent'), {'state':'production_eligible'})
        cleanup.assert_not_called()
        breaker.assert_not_called()
        deploy.assert_not_called()
    assert unlocked == [True]


def test_explicit_promotion_retention_failure_blocks_mutation():
    from unittest.mock import patch
    import pytest
    calls = []
    with patch.object(runner, 'acquire_production_transaction_lock', return_value=object()), \
         patch.object(runner, 'require_pmv3_engineering_quiescent'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'require_current_protected_release_source'), \
         patch.object(runner, 'require_host_reconciler_ready'), \
         patch.object(runner, 'require_retired_mode_approval'), \
         patch.object(runner, 'release_production_transaction_lock', side_effect=lambda h: calls.append('unlock')), \
         patch.object(runner, 'reconcile_stopped_rollback_retention', side_effect=runner.ReleaseManagerError('historical cleanup failed')), \
         patch.object(runner, 'revalidate_circuit_breaker') as breaker, \
         patch.object(runner, '_deploy_production_locked') as deploy:
        with pytest.raises(runner.ReleaseManagerError, match='historical cleanup failed'):
            runner.deploy_production(ROOT, Path('/tmp/nonexistent'), {'state':'production_eligible'})
        breaker.assert_not_called()
        deploy.assert_not_called()
    assert calls == ['unlock']


def test_rollback_retention_reports_inventory_without_unarchived_removal():
    from unittest.mock import patch
    names = [f'jason-runtime-rollback-20261011T{i:06d}Z' for i in range(22)]
    rows = '\n'.join(f'2026-10-11 {i:06d}|{name}' for i, name in enumerate(names))
    calls = []
    def fake_run(args, **kwargs):
        calls.append(args)
        return rows if args[1] == 'ps' else ''
    with patch.object(runner, 'run', side_effect=fake_run):
        assert runner.reconcile_stopped_rollback_retention() == 22
    assert calls == [['docker','ps','-a','--filter','status=exited','--format','{{.CreatedAt}}|{{.Names}}']]


def test_explicit_prepare_reconciles_retention_before_breaker_revalidation():
    """Both automatic and owner-triggered releases reserve rollback headroom."""
    from unittest.mock import patch
    order = []
    def cleanup():
        order.append('retention')
        return 16
    def breaker(state_root):
        order.append('breaker')
        raise runner.ReleaseManagerError('controlled stop before release mutation')
    with patch.object(runner, 'reconcile_stopped_rollback_retention', side_effect=cleanup), \
         patch.object(runner, 'revalidate_circuit_breaker', side_effect=breaker):
        with __import__('pytest').raises(runner.ReleaseManagerError,
                                         match='controlled stop before release mutation'):
            runner.prepare_release(Path('/tmp/nonexistent'), Path('/tmp/nonexistent'),
                                   SHA_A, 'release_blocker', owner_approved=True)
    assert order == ['retention', 'breaker']
    # No release record or production mutation was reached.


def test_retention_failure_prevents_breaker_revalidation_and_mutation():
    from unittest.mock import patch
    with patch.object(runner, 'reconcile_stopped_rollback_retention',
                      side_effect=runner.ReleaseManagerError('docker unavailable')), \
         patch.object(runner, 'revalidate_circuit_breaker') as breaker:
        with __import__('pytest').raises(runner.ReleaseManagerError, match='docker unavailable'):
            runner.prepare_release(Path('/tmp/nonexistent'), Path('/tmp/nonexistent'),
                                   SHA_A, 'release_blocker', owner_approved=True)
        breaker.assert_not_called()


def test_release_contract_fails_before_mutation_on_legacy_missing_manifest(tmp_path):
    import pytest
    record = {'state': 'production_eligible', 'rollback_sha': SHA_B,
              'release_candidate': {'candidate_sha': SHA_A}}
    with patch.object(runner, 'require_host_reconciler_ready') as ready:
        with pytest.raises(runner.ReleaseManagerError, match='release_manifest or risk_profile'):
            runner._deploy_production_locked(ROOT, tmp_path, record)
        ready.assert_not_called()
    assert record['state'] == 'production_eligible'
    assert not list(tmp_path.glob('records/*.json'))


def test_release_contract_rejects_mismatched_release_sha_and_risk():
    import pytest
    record = {'state': 'production_eligible', 'rollback_sha': SHA_B,
              'release_candidate': {'candidate_sha': SHA_A},
              'risk_profile': {'score': 1},
              'release_manifest': {'candidate_sha': SHA_B, 'rollback_sha': SHA_B,
                                   'risk_profile': {'score': 1}}}
    with pytest.raises(runner.ReleaseManagerError, match='identities do not match'):
        runner.validate_release_record_contract(record)
    record['release_manifest']['candidate_sha'] = SHA_A
    record['release_manifest']['risk_profile'] = {'score': 9}
    with pytest.raises(runner.ReleaseManagerError, match='risk classification differs'):
        runner.validate_release_record_contract(record)
    record['release_manifest']['risk_profile'] = record['risk_profile']
    runner.validate_release_record_contract(record)


def test_nonprotected_release_waits_for_owner_without_failing_systemd(tmp_path):
    from unittest.mock import patch
    records = tmp_path / 'records';records.mkdir()
    record = {'release_id': runner.record_id(SHA_A), 'state': 'production_eligible',
              'rollback_sha': SHA_B, 'release_candidate': {'candidate_sha': SHA_A}, 'owner_approval': {'approved': False}}
    runner.atomic_json(records / (record['release_id'] + '.json'), record)
    with (patch.object(runner.gate, 'load_json', return_value={'schedule': {'automatic_promotion_enabled': True}}),
          patch.object(runner, 'consume_owner_approval_requests'),
          patch.object(runner, 'production_window_open', return_value=True),
          patch.object(runner, 'authoritative_auto_promotion_head', return_value=SHA_A),
          patch.object(runner, 'live_runtime', return_value={'revision': SHA_B}),
          patch.object(runner, 'live_production_alignment', return_value={}),
          patch.object(runner, 'reconcile_stopped_rollback_retention'),
          patch.object(runner, 'production_gate_result', return_value={
              'allowed': False, 'protected_core': False,
              'reasons': ['production release requires explicit owner approval',
                          'owner approval is not bound to the exact candidate SHA']}),
          patch.object(runner, 'write_owner_notification_event') as notify,
          patch.object(runner, 'deploy_production') as deploy):
        assert runner.promote_eligible(ROOT, tmp_path) is False
        notify.assert_called_once()
        deploy.assert_not_called()
    assert runner.load_record(tmp_path, record['release_id'])['state'] == 'production_eligible'


def test_unapproved_release_with_other_denials_fails_closed(tmp_path):
    import pytest
    records = tmp_path / 'records';records.mkdir()
    record = {'release_id': runner.record_id(SHA_A), 'state': 'production_eligible',
              'rollback_sha': SHA_B, 'release_candidate': {'candidate_sha': SHA_A}}
    runner.atomic_json(records / (record['release_id'] + '.json'), record)
    with (patch.object(runner.gate, 'load_json', return_value={'schedule': {'automatic_promotion_enabled': True}}),
          patch.object(runner, 'consume_owner_approval_requests'),
          patch.object(runner, 'production_window_open', return_value=True),
          patch.object(runner, 'authoritative_auto_promotion_head', return_value=SHA_A),
          patch.object(runner, 'live_runtime', return_value={'revision': SHA_B}),
          patch.object(runner, 'live_production_alignment', return_value={}),
          patch.object(runner, 'reconcile_stopped_rollback_retention'),
          patch.object(runner, 'production_gate_result', return_value={
              'allowed': False, 'protected_core': False,
              'reasons': ['production release requires explicit owner approval',
                          'candidate policy signature missing']}),
          patch.object(runner, 'write_owner_notification_event') as notify,
          patch.object(runner, 'deploy_production') as deploy):
        with pytest.raises(runner.ReleaseManagerError, match='candidate policy signature missing'):
            runner.promote_eligible(ROOT, tmp_path)
        notify.assert_not_called()
        deploy.assert_not_called()


def test_evidence_bundle_is_built_before_reporting_production_verified():
    import inspect
    source = inspect.getsource(runner._deploy_production_locked)
    assert source.index('record["evidence_bundle"] = {') < source.index(
        'gate_transition(repo, state_root, record, "production_verified")'
    )


def test_release_contract_rejects_missing_risk_profile_with_manifest_present():
    import pytest
    record = {'state': 'production_eligible', 'rollback_sha': SHA_B,
              'release_candidate': {'candidate_sha': SHA_A},
              'release_manifest': {'candidate_sha': SHA_A, 'rollback_sha': SHA_B}}
    with pytest.raises(runner.ReleaseManagerError, match='release_manifest or risk_profile'):
        runner.validate_release_record_contract(record)


def _ccc_test_report(candidate=SHA_A, runtime=SHA_B, *, mode='transition'):
    ids = sorted(runner.CCC_REQUIRED_CHECKS | {'material-change-owner-review'})
    checks = [
        {'check_id': key, 'status': 'NOT_PROVEN' if key == 'runtime-source-alignment' and mode == 'transition' else 'PASS'}
        for key in ids
    ]
    return {
        'schema_version': '1.0', 'source_revision': candidate,
        'runtime_revision': runtime, 'status': 'NOT_PROVEN' if mode == 'transition' else 'PASS',
        'trigger': 'material_change', 'run_id': 'ccc-test-123',
        'finished_at': datetime.now(timezone.utc).isoformat(),
        'material_changes': ['implementation/runtime_service/src/jason_runtime/autonomy_worker_runtime.py'],
        'checks': checks,
    }


def test_ccc_preflight_permits_exactly_one_expected_runtime_alignment_gap():
    report = _ccc_test_report()
    evidence = runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_B, before_mutation=True,
    )
    assert evidence['status'] == 'NOT_PROVEN'
    assert evidence['mode'] == 'candidate_transition'
    assert evidence['source_revision'] == SHA_A
    report['runtime_revision'] = SHA_A
    report['status'] = 'PASS'
    for item in report['checks']:
        item['status'] = 'PASS'
    assert runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_A, before_mutation=True,
    )['mode'] == 'aligned'


def test_ccc_preflight_rejects_any_other_not_proven_or_failure():
    import pytest
    for check, status in [
        ('checker-currentness', 'NOT_PROVEN'),
        ('material-change-owner-review', 'NOT_PROVEN'),
        ('j900-release-validation', 'FAIL'),
        ('systemd-failed-units', 'FAIL'),
        ('governed-provider-boundary-canaries', 'NOT_PROVEN'),
    ]:
        report = _ccc_test_report()
        for item in report['checks']:
            if item['check_id'] == check:
                item['status'] = status
        error_type = (runner.CCCCheckerUpgradeRequired
                      if check == 'checker-currentness'
                      else runner.ReleaseManagerError)
        error_message = ('checker upgrade'
                         if check == 'checker-currentness'
                         else 'pre-mutation CCC denied')
        with pytest.raises(error_type, match=error_message):
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B, before_mutation=True,
            )


def test_ccc_preflight_rejects_unsafe_evidence_shapes():
    import pytest
    base = _ccc_test_report()
    for mutation in ['wrong_source', 'wrong_runtime', 'missing', 'duplicate', 'unknown', 'wrong_status', 'unreviewed_material']:
        import copy
        report = copy.deepcopy(base)
        if mutation == 'wrong_source':
            report['source_revision'] = SHA_B
        elif mutation == 'wrong_runtime':
            report['runtime_revision'] = SHA_A
        elif mutation == 'missing':
            report['checks'] = report['checks'][1:]
        elif mutation == 'duplicate':
            report['checks'].append(report['checks'][0])
        elif mutation == 'unknown':
            report['checks'].append({'check_id': 'unanticipated-required-gate', 'status': 'NOT_PROVEN'})
        elif mutation == 'wrong_status':
            report['status'] = 'PASS'
        elif mutation == 'unreviewed_material':
            report['checks'] = [v for v in report['checks'] if v['check_id'] != 'material-change-owner-review']
        with pytest.raises(runner.ReleaseManagerError):
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B, before_mutation=True,
            )


def test_ccc_post_deploy_requires_exact_live_revision_and_unanimous_pass():
    import pytest
    report = _ccc_test_report(runtime=SHA_A, mode='pass')
    assert runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_A, before_mutation=False,
    )['mode'] == 'live_certified'
    for field, value in [('status', 'NOT_PROVEN'), ('source_revision', SHA_B), ('runtime_revision', SHA_B)]:
        altered = dict(report)
        altered[field] = value
        with pytest.raises(runner.ReleaseManagerError):
            runner.verify_release_ccc_report(
                altered, candidate_sha=SHA_A, runtime_sha=SHA_A, before_mutation=False,
            )
    report['checks'][0]['status'] = 'FAIL'
    with pytest.raises(runner.ReleaseManagerError, match='post-mutation CCC'):
        runner.verify_release_ccc_report(
            report, candidate_sha=SHA_A, runtime_sha=SHA_A, before_mutation=False,
        )


def test_ccc_gate_execution_requires_fresh_report_and_matching_process_result(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace
    ccc = tmp_path / 'run_ccc.py';ccc.write_text('')
    config = tmp_path / 'ccc.json';config.write_text('{}')
    latest = tmp_path / 'latest.json'
    fresh = _ccc_test_report(runtime=SHA_A, mode='pass')
    with patch.object(runner.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
        with pytest.raises(runner.ReleaseManagerError, match='did not persist'):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False, ccc_runner=ccc, ccc_config=config, latest=latest)
        latest.write_text(json.dumps(fresh))
        assert runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False, ccc_runner=ccc, ccc_config=config, latest=latest)['mode'] == 'live_certified'
        fresh['finished_at'] = '2020-01-01T00:00:00+00:00'
        latest.write_text(json.dumps(fresh))
        with pytest.raises(runner.ReleaseManagerError, match='stale'):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False, ccc_runner=ccc, ccc_config=config, latest=latest)
        fresh['finished_at'] = '2031-01-01T00:00:00+00:00'
        latest.write_text(json.dumps(fresh))
        with pytest.raises(runner.ReleaseManagerError, match='future-dated'):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False, ccc_runner=ccc, ccc_config=config, latest=latest)
    fresh['finished_at'] = datetime.now(timezone.utc).isoformat()
    latest.write_text(json.dumps(fresh))
    with patch.object(runner.subprocess, 'run', return_value=SimpleNamespace(returncode=2)):
        with pytest.raises(runner.ReleaseManagerError, match='process failed'):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False, ccc_runner=ccc, ccc_config=config, latest=latest)


def test_single_native_release_checks_preserve_mutation_rollback_order():
    import inspect
    source = inspect.getsource(runner._deploy_production_locked)
    assert source.index('record["native_pre_mutation_gate"] = native_preflight') < source.index('gate_transition(repo, state_root, record, "production")')
    # Native postflight retains the same rollback boundary and validates smoke,
    # exact runtime/MCP images, protected drift and a complete host manifest.
    assert source.index('record["native_post_mutation_gate"] = native_postflight') > source.index('runtime_attempted = True')
    assert source.index('record["native_post_mutation_gate"] = native_postflight') > source.index('mcp_attempted = True')
    assert source.index('record["native_post_mutation_gate"] = native_postflight') > source.index('host_result = request_host_reconcile(')
    assert source.index('record["native_post_mutation_gate"] = native_postflight') > source.index('manager_result = install_release_manager_from_current(')
    assert source.index('record["native_post_mutation_gate"] = native_postflight') < source.index('gate_transition(repo, state_root, record, "production_verified")')
    assert 'ccc_preflight = run_release_ccc_gate(' not in source
    assert 'ccc_postflight = run_release_ccc_gate(' not in source
    assert source.index('record["native_post_mutation_gate"] = native_postflight') < source.index('set_last_known_good(\n            state_root,\n            production_manifest')


def test_post_verification_publication_is_not_a_rollback_gate():
    import inspect
    source = inspect.getsource(runner._deploy_production_locked)
    commit = source.index('set_last_known_good(\n            state_root,\n            production_manifest')
    verified = source.index('gate_transition(repo, state_root, record, "production_verified")')
    closed = source.index('gate_transition(repo, state_root, record, "closed")')
    persisted = source.index('save_record(state_root, record)', closed)
    queued = source.index('pending_administrative_closeout(record)')
    separated = source.index('return record', source.index('else:', persisted))
    assert queued < commit < verified < closed < persisted < separated
    assert source.index('except Exception as error:') < separated
    assert 'publish_production_closeout(' not in source
    assert '"production_queue_completed"' in inspect.getsource(runner.run_administrative_closeout)


def test_release_contract_accepts_emitted_string_risk_enum_with_exact_manifest():
    for classification in ('normal', 'production_repair', 'production_control_core', 'schema_or_contract'):
        record = {'state': 'production_eligible', 'rollback_sha': SHA_B,
                  'release_candidate': {'candidate_sha': SHA_A},
                  'risk_profile': classification,
                  'release_manifest': {'candidate_sha': SHA_A, 'rollback_sha': SHA_B,
                                       'risk_profile': classification}}
        runner.validate_release_record_contract(record)


def test_release_contract_rejects_missing_unknown_or_mismatched_risk():
    import pytest
    record = {'rollback_sha': SHA_B, 'release_candidate': {'candidate_sha': SHA_A},
              'risk_profile': 'production_control_core',
              'release_manifest': {'candidate_sha': SHA_A, 'rollback_sha': SHA_B,
                                   'risk_profile': 'production_control_core'}}
    for invalid in ('', 'unknown', None, {}, []):
        record['risk_profile'] = invalid
        with pytest.raises(runner.ReleaseManagerError, match='risk_profile'):
            runner.validate_release_record_contract(record)
    record['risk_profile'] = 'production_control_core'
    record['release_manifest']['risk_profile'] = 'normal'
    with pytest.raises(runner.ReleaseManagerError, match='risk classification differs'):
        runner.validate_release_record_contract(record)


def test_ccc_postflight_transient_prometheus_rechecks_fresh_report_and_audits_runs(tmp_path):
    from types import SimpleNamespace
    import json

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def ccc_check(*args, **kwargs):
        calls.append(len(calls) + 1)
        report = _ccc_test_report(runtime=SHA_A, mode="pass")
        report["run_id"] = f"independent-check-{calls[-1]}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        failed = calls[-1] <= 2
        if failed:
            report["status"] = "FAIL"
            next(x for x in report["checks"] if x["check_id"] == "prometheus-targets")["status"] = "FAIL"
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1 if failed else 0)

    with patch.object(runner.subprocess, "run", side_effect=ccc_check), patch.object(runner.time, "sleep") as sleep:
        evidence = runner.run_release_ccc_gate(
            SHA_A, SHA_A, before_mutation=False,
            ccc_runner=ccc, ccc_config=config, latest=latest,
        )
    assert evidence["mode"] == "live_certified"
    assert evidence["checks"]["prometheus-targets"] == "PASS"
    assert evidence["transient_monitoring_retries"] == 2
    assert evidence["failed_monitoring_run_ids"] == [
        "independent-check-1", "independent-check-2",
    ]
    assert len(calls) == 3
    assert [x.args for x in sleep.call_args_list] == [(15,), (20,)]


def test_ccc_postflight_persistent_monitoring_failure_remains_fatal(tmp_path):
    from types import SimpleNamespace
    import json
    import pytest

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    runs = []

    def ccc_check(*args, **kwargs):
        runs.append(len(runs) + 1)
        report = _ccc_test_report(runtime=SHA_A, mode="pass")
        report["status"] = "FAIL"
        report["run_id"] = f"independent-check-{runs[-1]}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        next(x for x in report["checks"] if x["check_id"] == "prometheus-targets")["status"] = "FAIL"
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    with patch.object(runner.subprocess, "run", side_effect=ccc_check), patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="post-mutation CCC did not certify"):
            runner.run_release_ccc_gate(
                SHA_A, SHA_A, before_mutation=False,
                ccc_runner=ccc, ccc_config=config, latest=latest,
            )
    assert len(runs) == 4
    assert [x.args for x in sleep.call_args_list] == [(15,), (20,), (25,)]


def test_ccc_postflight_other_failures_and_wrong_identity_do_not_retry(tmp_path):
    from types import SimpleNamespace
    import json
    import pytest

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"

    for check, source in [
        ("systemd-failed-units", SHA_A),
        ("openclaw-authority-health", SHA_A),
        ("prometheus-targets", SHA_B),
    ]:
        report = _ccc_test_report(runtime=SHA_A, mode="pass")
        report["status"] = "FAIL"
        report["source_revision"] = source
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        next(x for x in report["checks"] if x["check_id"] == check)["status"] = "FAIL"
        latest.write_text(json.dumps(report))
        with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as proc, patch.object(runner.time, "sleep") as sleep:
            with pytest.raises(runner.ReleaseManagerError):
                runner.run_release_ccc_gate(
                    SHA_A, SHA_A, before_mutation=False,
                    ccc_runner=ccc, ccc_config=config, latest=latest,
                )
        assert proc.call_count == 1
        sleep.assert_not_called()


def test_ccc_postflight_reused_failed_run_id_fails_closed(tmp_path):
    from types import SimpleNamespace
    import json
    import pytest

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    report = _ccc_test_report(runtime=SHA_A, mode="pass")
    report["status"] = "FAIL"
    report["run_id"] = "reused-ccc-run"
    next(x for x in report["checks"] if x["check_id"] == "prometheus-targets")["status"] = "FAIL"

    def ccc_check(*args, **kwargs):
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    with patch.object(runner.subprocess, "run", side_effect=ccc_check) as proc, patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="repeated a prior monitoring report"):
            runner.run_release_ccc_gate(
                SHA_A, SHA_A, before_mutation=False,
                ccc_runner=ccc, ccc_config=config, latest=latest,
            )
    assert proc.call_count == 2
    assert sleep.call_count == 1


def _transient_provider_ccc_report(*, name="datto_edr"):
    report = _ccc_test_report(runtime=SHA_A, mode="pass")
    report["status"] = "FAIL"
    item = next(x for x in report["checks"]
                if x["check_id"] == "governed-provider-boundary-canaries")
    item["status"] = "FAIL"
    failure = {
        "name": name,
        "status": "exception",
        "expected_status": "succeeded",
        "expected": {"name": name, "expected_status": "succeeded",
                     "expected_provider": name,
                     "capability": runner.CCC_RETRYABLE_READ_CANARIES[name]},
    }
    canary_names = [
        "autotask", "datto_rmm", "datto_edr", "dnsfilter",
        "backup_net", "kyocera_kfs", "microsoft_graph", "system_registry",
    ]
    item["evidence"] = {
        "failures": [failure],
        "results": [
            {"name": entry,
             "status": "exception" if entry == name else "succeeded",
             "expected_status": "succeeded"}
            for entry in canary_names
        ],
        "expected_canary_count": len(canary_names),
    }
    return report




def _dual_datto_provider_ccc_report():
    """The two precise, read-only canary failures seen in the Oct 22 CCC."""
    report = _transient_provider_ccc_report(name="datto_rmm")
    check = next(x for x in report["checks"]
                 if x["check_id"] == "governed-provider-boundary-canaries")
    evidence = check["evidence"]
    evidence["failures"].append({
        "name": "datto_edr",
        "status": "exception",
        "exception_type": "OperationalError",
        "expected_status": "succeeded",
        "expected": {
            "name": "datto_edr",
            "expected_status": "succeeded",
            "expected_provider": "datto_edr",
            "capability": "endpoint.security.status.read",
        },
    })
    evidence["failures"][0]["exception_type"] = "OperationalError"
    next(x for x in evidence["results"] if x["name"] == "datto_edr")["status"] = "exception"
    return report


def test_ccc_oct22_dual_datto_read_exceptions_are_retryable_but_never_pass():
    import copy

    report = _dual_datto_provider_ccc_report()
    # Qualification means *retry*, not certification of this failed report.
    assert report["status"] == "FAIL"
    assert runner.retryable_ccc_provider_exceptions(report) is True

    bad = copy.deepcopy(report)
    bad["checks"][-1]["status"] = "FAIL"
    assert runner.retryable_ccc_provider_exceptions(bad) is False

    bad = copy.deepcopy(report)
    bad["checks"][-1]["status"] = "NOT_PROVEN"
    assert runner.retryable_ccc_provider_exceptions(bad) is False

    bad = copy.deepcopy(report)
    check = next(x for x in bad["checks"]
                 if x["check_id"] == "governed-provider-boundary-canaries")
    check["evidence"]["failures"][0]["expected"]["capability"] = "endpoint.device.delete"
    assert runner.retryable_ccc_provider_exceptions(bad) is False

    bad = copy.deepcopy(report)
    check = next(x for x in bad["checks"]
                 if x["check_id"] == "governed-provider-boundary-canaries")
    check["evidence"]["failures"][0]["status"] = "denied"
    assert runner.retryable_ccc_provider_exceptions(bad) is False

    bad = copy.deepcopy(report)
    check = next(x for x in bad["checks"]
                 if x["check_id"] == "governed-provider-boundary-canaries")
    check["evidence"]["failures"].append(copy.deepcopy(check["evidence"]["failures"][0]))
    assert runner.retryable_ccc_provider_exceptions(bad) is False


def test_ccc_oct22_dual_datto_preflight_never_uses_postflight_retry(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    report = _dual_datto_provider_ccc_report()
    report["run_id"] = "datto-preflight-still-fail-closed"
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    latest.write_text(json.dumps(report))

    with patch.object(
        runner.subprocess, "run", return_value=SimpleNamespace(returncode=1)
    ) as proc, patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="pre-mutation CCC denied"):
            runner.run_release_ccc_gate(
                SHA_A, SHA_A, before_mutation=True,
                ccc_runner=ccc, ccc_config=config, latest=latest,
            )
    assert proc.call_count == 1
    sleep.assert_not_called()


def test_ccc_oct22_dual_datto_reads_need_fresh_pass_not_first_failed_report(tmp_path):
    import json
    from types import SimpleNamespace

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def checker(*args, **kwargs):
        calls.append(len(calls) + 1)
        report = (_dual_datto_provider_ccc_report() if len(calls) == 1
                  else _ccc_test_report(runtime=SHA_A, mode="pass"))
        report["run_id"] = f"distinct-datto-ccc-{len(calls)}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1 if len(calls) == 1 else 0)

    with patch.object(runner.subprocess, "run", side_effect=checker), patch.object(runner.time, "sleep") as sleep:
        proof = runner.run_release_ccc_gate(
            SHA_A, SHA_A, before_mutation=False,
            ccc_runner=ccc, ccc_config=config, latest=latest,
        )
    assert proof["mode"] == "live_certified"
    assert proof["transient_provider_exception_retries"] == 1
    assert proof["failed_provider_exception_run_ids"] == ["distinct-datto-ccc-1"]
    assert len(calls) == 2
    assert [x.args for x in sleep.call_args_list] == [(10,)]


def test_ccc_oct22_dual_datto_repeated_failure_still_denies_release(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace

    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def checker(*args, **kwargs):
        calls.append(len(calls) + 1)
        report = _dual_datto_provider_ccc_report()
        report["run_id"] = f"persistent-datto-ccc-{len(calls)}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    with patch.object(runner.subprocess, "run", side_effect=checker), patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="post-mutation CCC did not certify"):
            runner.run_release_ccc_gate(
                SHA_A, SHA_A, before_mutation=False,
                ccc_runner=ccc, ccc_config=config, latest=latest,
            )
    assert len(calls) == 3
    assert [x.args for x in sleep.call_args_list] == [(10,), (15,)]



def test_ccc_provider_exception_only_classifier_never_broadens():
    import copy
    correct = _transient_provider_ccc_report()
    assert runner.retryable_ccc_provider_exceptions(correct)
    changes = []
    bad = copy.deepcopy(correct)
    bad["status"] = "NOT_PROVEN"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    bad["checks"][-1]["status"] = "FAIL"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    bad["checks"][-1]["status"] = "NOT_PROVEN"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    next(x for x in bad["checks"] if x["check_id"] == "systemd-failed-units")["status"] = "FAIL"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"][0]["status"] = "denied"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"][0]["expected_status"] = "denied"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"][0]["name"] = "microsoft_graph"
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"] = []
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"] = x["evidence"]["failures"] * 3
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["expected_canary_count"] = 9
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["results"] = x["evidence"]["results"][:-1]
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["results"][1]["name"] = x["evidence"]["results"][0]["name"]
    changes.append(bad)
    bad = copy.deepcopy(correct)
    x = next(x for x in bad["checks"] if x["check_id"] == "governed-provider-boundary-canaries")
    x["evidence"]["failures"][0]["expected"]["capability"] = "service.ticket.delete"
    changes.append(bad)
    for bad in changes:
        assert not runner.retryable_ccc_provider_exceptions(bad)


def test_ccc_postflight_provider_exceptions_require_new_full_pass_and_audit(tmp_path):
    import json
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def checker(*args, **kwargs):
        calls.append(len(calls) + 1)
        report = (_transient_provider_ccc_report(name="datto_edr") if len(calls) == 1
                  else _transient_provider_ccc_report(name="dnsfilter") if len(calls) == 2
                  else _ccc_test_report(runtime=SHA_A, mode="pass"))
        report["run_id"] = f"fresh-provider-check-{len(calls)}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1 if len(calls) < 3 else 0)

    with patch.object(runner.subprocess, "run", side_effect=checker), patch.object(runner.time, "sleep") as sleep:
        evidence = runner.run_release_ccc_gate(
            SHA_A, SHA_A, before_mutation=False,
            ccc_runner=ccc, ccc_config=config, latest=latest,
        )
    assert evidence["mode"] == "live_certified"
    assert evidence["checks"]["governed-provider-boundary-canaries"] == "PASS"
    assert evidence["transient_provider_exception_retries"] == 2
    assert evidence["failed_provider_exception_run_ids"] == [
        "fresh-provider-check-1", "fresh-provider-check-2"]
    assert len(calls) == 3
    assert [x.args for x in sleep.call_args_list] == [(10,), (15,)]


def test_ccc_persistent_provider_exceptions_remain_hard_failure(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def checker(*args, **kwargs):
        calls.append(len(calls) + 1)
        report = _transient_provider_ccc_report()
        report["run_id"] = f"provider-constant-failure-{len(calls)}"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    with patch.object(runner.subprocess, "run", side_effect=checker), patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="post-mutation CCC did not certify"):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False,
                                        ccc_runner=ccc, ccc_config=config, latest=latest)
    assert len(calls) == 3
    assert [x.args for x in sleep.call_args_list] == [(10,), (15,)]


def test_ccc_provider_exception_wrong_sha_and_preflight_never_retry(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    for wrong_sha, before_mutation in [(True, False), (False, True)]:
        report = _transient_provider_ccc_report()
        report["source_revision"] = SHA_B if wrong_sha else SHA_A
        report["run_id"] = "provider-identity-check"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as proc, patch.object(runner.time, "sleep") as sleep:
            with pytest.raises(runner.ReleaseManagerError):
                runner.run_release_ccc_gate(SHA_A, SHA_A if not before_mutation else SHA_B,
                                            before_mutation=before_mutation,
                                            ccc_runner=ccc, ccc_config=config, latest=latest)
        assert proc.call_count == 1
        sleep.assert_not_called()


def test_ccc_provider_retry_requires_distinct_checker_run_ids(tmp_path):
    import json
    import pytest
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"
    ccc.write_text("")
    config = tmp_path / "ccc.json"
    config.write_text("{}")
    latest = tmp_path / "latest.json"
    calls = []

    def checker(*args, **kwargs):
        calls.append(1)
        report = _transient_provider_ccc_report()
        report["run_id"] = "reused-provider-ccc-run"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        latest.write_text(json.dumps(report))
        return SimpleNamespace(returncode=1)

    with patch.object(runner.subprocess, "run", side_effect=checker) as proc, patch.object(runner.time, "sleep") as sleep:
        with pytest.raises(runner.ReleaseManagerError, match="repeated a prior provider canary report"):
            runner.run_release_ccc_gate(SHA_A, SHA_A, before_mutation=False,
                                        ccc_runner=ccc, ccc_config=config, latest=latest)
    assert proc.call_count == 2
    assert sleep.call_count == 1


def test_preflight_exact_outdated_checker_is_a_distinct_upgrade_prerequisite():
    import pytest
    for alignment_unproven in (True, False):
        report = _ccc_test_report()
        report["status"] = "NOT_PROVEN"
        for check in report["checks"]:
            if check["check_id"] == "checker-currentness":
                check["status"] = "NOT_PROVEN"
            if check["check_id"] == "runtime-source-alignment":
                check["status"] = "NOT_PROVEN" if alignment_unproven else "PASS"
        with pytest.raises(runner.CCCCheckerUpgradeRequired, match="checker upgrade"):
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B,
                before_mutation=True,
            )


def test_preflight_checker_deferral_never_masks_other_ccc_failures():
    import copy
    import pytest
    original = _ccc_test_report()
    for entry in original["checks"]:
        if entry["check_id"] == "checker-currentness":
            entry["status"] = "NOT_PROVEN"
    variants = []
    other_failure = copy.deepcopy(original)
    for check in other_failure["checks"]:
        if check["check_id"] == "systemd-failed-units":
            check["status"] = "FAIL"
    variants.append(other_failure)
    owner_gap = copy.deepcopy(original)
    for check in owner_gap["checks"]:
        if check["check_id"] == "material-change-owner-review":
            check["status"] = "NOT_PROVEN"
    variants.append(owner_gap)
    unexpected = copy.deepcopy(original)
    for check in unexpected["checks"]:
        if check["check_id"] == "governed-provider-boundary-canaries":
            check["status"] = "NOT_PROVEN"
    variants.append(unexpected)
    false_pass = copy.deepcopy(original)
    false_pass["status"] = "PASS"
    variants.append(false_pass)
    wrong_sha = copy.deepcopy(original)
    wrong_sha["source_revision"] = SHA_B
    variants.append(wrong_sha)
    for report in variants:
        with pytest.raises(runner.ReleaseManagerError) as error:
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B,
                before_mutation=True,
            )
        assert not isinstance(error.value, runner.CCCCheckerUpgradeRequired)
    with pytest.raises(runner.ReleaseManagerError) as error:
        runner.verify_release_ccc_report(
            original, candidate_sha=SHA_A, runtime_sha=SHA_B,
            before_mutation=False,
        )
    assert not isinstance(error.value, runner.CCCCheckerUpgradeRequired)


def test_automatic_promotion_defers_checker_upgrade_without_failing_service(tmp_path, capsys):
    record = {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible",
        "rollback_sha": SHA_B,
        "risk_profile": "production_control_core",
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {"approved": True, "candidate_sha": SHA_A},
    }
    (tmp_path / "records").mkdir()
    runner.atomic_json(tmp_path / "records" / (record["release_id"] + ".json"), record)
    with (
        patch.object(runner.gate, "load_json", return_value={
            "schedule": {"automatic_promotion_enabled": True},
        }),
        patch.object(runner, "consume_owner_approval_requests"),
        patch.object(runner, "production_window_open", return_value=True),
        patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
        patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
        patch.object(runner, "live_production_alignment", return_value={}),
        patch.object(runner, "reconcile_stopped_rollback_retention"),
        patch.object(runner, "production_gate_result", return_value={
            "allowed": True, "protected_core": True, "reasons": [],
        }),
        patch.object(runner, "deploy_production",
                     side_effect=runner.CCCCheckerUpgradeRequired(
                         "independently certified checker upgrade required"
                     )) as deploy,
    ):
        assert runner.promote_eligible(ROOT, tmp_path) is False
    deploy.assert_called_once()
    log = capsys.readouterr().out
    assert "RELEASE_MANAGER_AUTO_DEFERRED=ccc_checker_upgrade_required" in log
    assert SHA_A in log
    saved = runner.load_record(tmp_path, record["release_id"])
    assert saved["state"] == "production_eligible"
    assert saved["owner_approval"] == record["owner_approval"]
    assert saved["rollback_sha"] == SHA_B


def test_automatic_promotion_does_not_swallow_other_release_denials(tmp_path):
    import pytest
    record = {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible", "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
    }
    (tmp_path / "records").mkdir()
    runner.atomic_json(tmp_path / "records" / (record["release_id"] + ".json"), record)
    with (
        patch.object(runner.gate, "load_json", return_value={
            "schedule": {"automatic_promotion_enabled": True},
        }),
        patch.object(runner, "consume_owner_approval_requests"),
        patch.object(runner, "production_window_open", return_value=True),
        patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
        patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
        patch.object(runner, "live_production_alignment", return_value={}),
        patch.object(runner, "reconcile_stopped_rollback_retention"),
        patch.object(runner, "production_gate_result", return_value={
            "allowed": True, "protected_core": True, "reasons": [],
        }),
        patch.object(runner, "deploy_production",
                     side_effect=runner.ReleaseManagerError(
                         "pre-mutation CCC denied: systemd-failed-units"
                     )),
    ):
        with pytest.raises(runner.ReleaseManagerError, match="systemd-failed-units"):
            runner.promote_eligible(ROOT, tmp_path)


def test_preprod_release_manager_clone_keeps_critical_records_and_excludes_build_caches():
    names = (
        "preprod\nworktrees\nrecords\nprotected-readback\n"
        "production-control-state.json\nowner-notification-events\n"
        "mobile-release-decisions-processed\nproduction-drift.json\n"
    )
    result = runner.bounded_preprod_release_manager_entries(names)
    assert "preprod" not in result
    assert "worktrees" not in result
    for required in (
        "records", "protected-readback", "production-control-state.json",
        "owner-notification-events", "mobile-release-decisions-processed",
        "production-drift.json",
    ):
        assert required in result


def test_preprod_release_manager_clone_refuses_missing_or_unsafe_evidence():
    import pytest
    for listing in (
        "preprod\nworktrees\nrecords\nproduction-control-state.json",
        "preprod\nworktrees\nprotected-readback\nproduction-control-state.json",
        "records\nprotected-readback\nbad/escape\nproduction-control-state.json",
        "records\nprotected-readback\nproduction-control-state.json\n../unsafe",
        "records\nprotected-readback\nproduction-control-state.json\nrecords",
    ):
        with pytest.raises(runner.ReleaseManagerError):
            runner.bounded_preprod_release_manager_entries(listing)


def test_preprod_copy_excludes_recursive_scratch_only_from_operational_records(tmp_path):
    from unittest.mock import Mock
    calls = []
    def fake_run(command):
        calls.append(command)
        if command[:3] == ["docker", "exec", "jason-runtime"]:
            if "/openclaw/release-manager" in command[-1]:
                return (
                    "preprod\nworktrees\nrecords\nprotected-readback\n"
                    "production-control-state.json\nowner-notification-events\n"
                    "mobile-release-decisions-processed\n"
                )
            return "release-manager\nreflection.sqlite3\nsupport-repair\n"
        return ""
    with (
        patch.object(runner.shutil, "disk_usage",
                     return_value=Mock(free=12 * 1024**3)),
        patch.object(runner, "run", side_effect=fake_run),
        patch.object(runner, "verified_live_openclaw_bind", return_value=tmp_path),
        patch.object(runner, "transactional_preprod_sqlite_backup") as snapshot,
    ):
        runner.copy_state_from_live_container(
            "/var/lib/jason/openclaw", tmp_path / "clone",
        )
    copied = [command[2] for command in calls if command[:2] == ["docker", "cp"]]
    assert any(path.endswith("/release-manager/records") for path in copied)
    assert any(path.endswith("/release-manager/protected-readback") for path in copied)
    assert any(path.endswith("/release-manager/production-control-state.json")
               for path in copied)
    assert any(path.endswith("/release-manager/owner-notification-events")
               for path in copied)
    assert any(path.endswith("/release-manager/mobile-release-decisions-processed")
               for path in copied)
    assert not any(path.endswith("/reflection.sqlite3") for path in copied)
    assert any(path.endswith("/support-repair") for path in copied)
    snapshot.assert_called_once()
    assert snapshot.call_args.args[0].name == "reflection.sqlite3"
    assert not any(path.endswith("/release-manager/preprod") for path in copied)
    assert not any(path.endswith("/release-manager/worktrees") for path in copied)
    assert not (tmp_path / "clone/release-manager/preprod").exists()
    assert not (tmp_path / "clone/release-manager/worktrees").exists()


def test_preprod_nested_copy_enforces_original_size_and_reserve_limits(tmp_path):
    from unittest.mock import Mock
    import pytest
    copied = []
    def fake_run(command):
        if command[:3] == ["docker", "exec", "jason-runtime"]:
            if "/openclaw/release-manager" in command[-1]:
                return "records\nprotected-readback\nproduction-control-state.json"
            return "release-manager"
        if command[:2] == ["docker", "cp"]:
            copied.append(command[2])
        return ""
    with (
        patch.object(runner.shutil, "disk_usage",
                     side_effect=[Mock(free=8 * 1024**3),
                                  Mock(free=2 * 1024**3)]),
        patch.object(runner, "run", side_effect=fake_run),
    ):
        with pytest.raises(runner.ReleaseManagerError,
                               match="bounded disk capacity"):
            runner.copy_state_from_live_container(
                "/var/lib/jason/openclaw", tmp_path / "clone",
            )
    assert len(copied) == 1
    assert copied[0].endswith("/release-manager/records")


def test_preprod_nested_bad_listing_never_copies_any_release_state(tmp_path):
    from unittest.mock import Mock
    import pytest
    copied = []
    def fake_run(command):
        if command[:3] == ["docker", "exec", "jason-runtime"]:
            if "/openclaw/release-manager" in command[-1]:
                return "records\nprotected-readback\nproduction-control-state.json\n../escape"
            return "release-manager"
        if command[:2] == ["docker", "cp"]:
            copied.append(command[2])
        return ""
    with (
        patch.object(runner.shutil, "disk_usage",
                     return_value=Mock(free=12 * 1024**3)),
        patch.object(runner, "run", side_effect=fake_run),
    ):
        with pytest.raises(runner.ReleaseManagerError):
            runner.copy_state_from_live_container(
                "/var/lib/jason/openclaw", tmp_path / "clone",
            )
    assert copied == []


def test_scheduled_release_mobile_sqlite_busy_defers_without_failures_or_approvals(
    tmp_path, capsys
):
    """Only typed contention is a retryable deferral; no production work happens."""
    from types import SimpleNamespace
    from release_mobile_approval_consumer import MobileReleaseEvidenceBusy
    root = tmp_path
    (root / "records").mkdir()
    with (
        patch.object(runner, "DEFAULT_STATE", root),
        patch.object(runner.gate, "load_json", return_value={
            "schedule": {"automatic_promotion_enabled": True},
        }),
        patch(
            "jason_runtime.owner_release_approval_containment.read_release_approval_containment",
            return_value=SimpleNamespace(active=False),
        ),
        patch(
            "release_mobile_approval_consumer.consume_mobile_release_decisions",
            side_effect=MobileReleaseEvidenceBusy("owner identity evidence database busy"),
        ),
        patch.object(runner, "consume_owner_approval_requests") as consume_other,
        patch.object(runner, "deploy_production") as deploy,
    ):
        assert runner.promote_eligible(ROOT, root) is False
    assert "RELEASE_MANAGER_AUTO_DEFERRED=signed_owner_evidence_busy" in capsys.readouterr().out
    consume_other.assert_not_called()
    deploy.assert_not_called()


def _ccc_exact_missing_owner_review_report():
    report = _ccc_test_report()
    for check in report["checks"]:
        if check["check_id"] == "material-change-owner-review":
            check["status"] = "NOT_PROVEN"
            check["detail"] = (
                "Material change requires an exact owner review record for this source revision."
            )
            check["evidence"] = {"paths": list(report["material_changes"])}
    return report


def test_ccc_attested_missing_material_review_is_a_typed_predeploy_wait():
    import pytest
    report = _ccc_exact_missing_owner_review_report()
    with pytest.raises(runner.CCCMaterialReviewRequired, match="exact-owner material review"):
        runner.verify_release_ccc_report(
            report, candidate_sha=SHA_A, runtime_sha=SHA_B, before_mutation=True,
        )
    # Explicit/manual postflight never treats the missing approval as certified.
    with pytest.raises(runner.ReleaseManagerError, match="post-mutation CCC"):
        runner.verify_release_ccc_report(
            report, candidate_sha=SHA_A, runtime_sha=SHA_B, before_mutation=False,
        )


def test_missing_material_review_must_be_exact_checker_attested_and_no_other_failure():
    import copy
    import pytest
    base = _ccc_exact_missing_owner_review_report()
    variants = []
    tampered_detail = copy.deepcopy(base)
    for check in tampered_detail["checks"]:
        if check["check_id"] == "material-change-owner-review":
            check["detail"] = "review was rejected or different reason"
    variants.append(tampered_detail)
    tampered_paths = copy.deepcopy(base)
    for check in tampered_paths["checks"]:
        if check["check_id"] == "material-change-owner-review":
            check["evidence"]["paths"] = ["other.py"]
    variants.append(tampered_paths)
    missing_paths = copy.deepcopy(base)
    missing_paths["material_changes"] = []
    variants.append(missing_paths)
    another_failed = copy.deepcopy(base)
    for check in another_failed["checks"]:
        if check["check_id"] == "systemd-failed-units":
            check["status"] = "FAIL"
    variants.append(another_failed)
    malformed_status = copy.deepcopy(base)
    malformed_status["status"] = "PASS"
    variants.append(malformed_status)
    for report in variants:
        with pytest.raises(runner.ReleaseManagerError) as exc:
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B,
                before_mutation=True,
            )
        assert not isinstance(exc.value, runner.CCCMaterialReviewRequired)


def test_scheduled_promotion_defers_exact_material_owner_review_without_deploying(
    tmp_path, capsys
):
    record = {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible",
        "rollback_sha": SHA_B,
        "risk_profile": "production_control_core",
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {"approved": True, "candidate_sha": SHA_A},
    }
    (tmp_path / "records").mkdir()
    runner.atomic_json(tmp_path / "records" / (record["release_id"] + ".json"), record)
    with (
        patch.object(runner.gate, "load_json", return_value={
            "schedule": {"automatic_promotion_enabled": True},
        }),
        patch.object(runner, "consume_owner_approval_requests"),
        patch.object(runner, "production_window_open", return_value=True),
        patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
        patch.object(runner, "live_runtime", return_value={"revision": SHA_B}),
        patch.object(runner, "live_production_alignment", return_value={}),
        patch.object(runner, "reconcile_stopped_rollback_retention"),
        patch.object(runner, "production_gate_result", return_value={
            "allowed": True, "protected_core": True, "reasons": [],
        }),
        patch.object(
            runner, "deploy_production",
            side_effect=runner.CCCMaterialReviewRequired(
                "pre-mutation CCC requires independently recorded exact-owner material review"
            ),
        ) as deploy,
    ):
        assert runner.promote_eligible(ROOT, tmp_path) is False
    deploy.assert_called_once()
    assert "RELEASE_MANAGER_AUTO_DEFERRED=ccc_exact_material_owner_review_required" in capsys.readouterr().out
    saved = runner.load_record(tmp_path, record["release_id"])
    assert saved["state"] == "production_eligible"
    assert saved["owner_approval"] == record["owner_approval"]
    assert saved["rollback_sha"] == SHA_B

def test_reviewed_owner_offer_needs_no_separate_ccc_review(tmp_path):
    from types import SimpleNamespace
    import json
    policy = SimpleNamespace(
        schema_version="2.0",
        allowed_risk_profiles=frozenset({"normal", "production_control_core"}),
    )
    approved = {
        "risk_profile": "production_control_core",
        "owner_approval": {
            "approved": True, "candidate_sha": SHA_A,
            "source": "explicit_owner_instruction",
        },
    }
    assert runner.signed_owner_offer_purpose(
        approved, SHA_A, policy, "owner_reviewed", ccc_root=tmp_path,
    ) is None
    # The exact already-approved release needs no second release grant.
    original_approval = dict(approved["owner_approval"])
    assert approved["owner_approval"] == original_approval
    # A valid separately recorded review suppresses duplicate cards.
    (tmp_path / ("material-review-" + SHA_A[:16] + ".json")).write_text(
        json.dumps({"status": "approved", "source_revision": SHA_A,
                    "recorded_by": "person-al"})
    )
    assert runner.signed_owner_offer_purpose(
        approved, SHA_A, policy, "owner_reviewed", ccc_root=tmp_path,
    ) is None


def test_reviewed_offer_policy_mode_risk_and_identity_do_not_widen(tmp_path):
    from types import SimpleNamespace
    v1 = SimpleNamespace(schema_version="1.0", allowed_risk_profiles=frozenset({"normal"}))
    v2 = SimpleNamespace(schema_version="2.0", allowed_risk_profiles=frozenset({
        "normal", "production_control_core",
    }))
    approved = {
        "risk_profile": "production_control_core",
        "owner_approval": {"approved": True, "candidate_sha": SHA_A},
    }
    for policy, mode in (
        (v1, "owner_only_pilot"), (v1, "owner_reviewed"),
        (v2, "owner_only_pilot"), (v2, "off"),
    ):
        assert runner.signed_owner_offer_purpose(
            approved, SHA_A, policy, mode, ccc_root=tmp_path,
        ) is None
    missing_approval = {"risk_profile": "normal", "owner_approval": {"approved": False}}
    assert runner.signed_owner_offer_purpose(
        missing_approval, SHA_A, v1, "owner_only_pilot", ccc_root=tmp_path,
    ) == "release_and_ccc"
    changed_sha = {
        **approved, "owner_approval": {"approved": True, "candidate_sha": SHA_B},
    }
    assert runner.signed_owner_offer_purpose(
        changed_sha, SHA_A, v2, "owner_reviewed", ccc_root=tmp_path,
    ) is None
    unsupported_risk = {**approved, "risk_profile": "schema_or_contract"}
    assert runner.signed_owner_offer_purpose(
        unsupported_risk, SHA_A, v2, "owner_reviewed", ccc_root=tmp_path,
    ) is None


def test_reviewed_offer_ignores_legacy_ccc_evidence_for_release_authority(tmp_path):
    from types import SimpleNamespace
    import json
    import pytest
    policy = SimpleNamespace(schema_version="2.0", allowed_risk_profiles=frozenset({
        "normal", "production_control_core",
    }))
    approved = {
        "risk_profile": "production_control_core",
        "owner_approval": {"approved": True, "candidate_sha": SHA_A},
    }
    named = tmp_path / ("material-review-" + SHA_A[:16] + ".json")
    for bad in (
        {"status": "denied", "source_revision": SHA_A, "recorded_by": "person-al"},
        {"status": "approved", "source_revision": SHA_B, "recorded_by": "person-al"},
        {"status": "approved", "source_revision": SHA_A, "recorded_by": "person-other"},
    ):
        named.write_text(json.dumps(bad))
        assert runner.signed_owner_offer_purpose(
            approved, SHA_A, policy, "owner_reviewed", ccc_root=tmp_path,
        ) is None
        assert json.loads(named.read_text()) == bad


def _exercise_serialized_preprod(monkeypatch, tmp_path, *, fail_health=False):
    """Exercise the real preprod transaction layout without Docker or providers."""
    import pytest
    record = {
        "release_id": "release-" + SHA_A[:16],
        "state": "release_candidate",
        "release_candidate": {
            "candidate_sha": SHA_A,
            "image": "jason-runtime:test",
            "artifact_digest": "sha256:fixture",
            "mcp_image": "jason-mcp:test",
            "mcp_artifact_digest": "sha256:fixture",
        },
    }
    events = []
    lock = object()
    held = {"active": False}
    scratch = tmp_path / "isolated-scratch"
    scratch.mkdir()

    def acquire(repo, state_root, entry):
        assert entry is record and not held["active"]
        held["active"] = True
        events.append("acquired")
        return lock

    def release(handle):
        assert handle is lock and held["active"]
        events.append("released")
        held["active"] = False

    def create(**kwargs):
        assert held["active"]
        events.append("created")
        return "jason-runtime-preprod-" + SHA_A[:12], scratch

    def guarded_run(argv, **kwargs):
        assert held["active"]
        assert argv[:2] == ["docker", "start"]
        events.append("started")
        return ""

    def wait(name):
        assert held["active"]
        events.append("health_checked")
        if fail_health:
            raise runner.ReleaseManagerError("mock isolated health failure")

    def transition(repo, state_root, entry, target):
        entry["state"] = target
        events.append("stage:" + target)

    def cleanup(argv, **kwargs):
        assert held["active"]
        assert argv[:3] == ["docker", "rm", "-f"]
        events.append("container_removed")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(runner, "gate_transition", transition)
    monkeypatch.setattr(runner, "require_candidate_controller_for_preproduction", lambda *a: None)
    monkeypatch.setattr(runner, "image_id", lambda _: "sha256:fixture")
    monkeypatch.setattr(runner, "acquire_production_transaction_lock", acquire)
    monkeypatch.setattr(runner, "release_production_transaction_lock", release)
    monkeypatch.setattr(runner, "live_runtime", lambda: {"revision": SHA_B})
    monkeypatch.setattr(runner, "create_preprod_container", create)
    monkeypatch.setattr(runner, "run", guarded_run)
    monkeypatch.setattr(runner, "wait_health", wait)
    monkeypatch.setattr(runner, "verify_preprod_env",
                        lambda *args: events.append("env_verified"))
    def accepted_preflight(*args):
        events.append("preflight")
        return "sha256:" + "c" * 64
    monkeypatch.setattr(runner, "production_preflight", accepted_preflight)
    monkeypatch.setattr(runner, "write_owner_notification_event",
                        lambda *args: events.append("notice"))
    monkeypatch.setattr(runner, "save_record",
                        lambda *args: events.append("record_saved"))
    monkeypatch.setattr(runner.subprocess, "run", cleanup)

    if fail_health:
        with pytest.raises(runner.ReleaseManagerError, match="mock isolated health failure"):
            runner.run_preproduction(tmp_path, tmp_path / "release-state", record)
        assert "preproduction" not in record
    else:
        result = runner.run_preproduction(tmp_path, tmp_path / "release-state", record)
        assert result["state"] == "production_eligible"
        assert result["preproduction"]["acceptance_passed"] is True

    assert events.index("acquired") < events.index("created")
    assert events.index("started") < events.index("container_removed")
    assert events.index("container_removed") < events.index("released")
    assert events[-1] == "released"
    assert not held["active"]
    assert not scratch.exists()




def test_preproduction_revalidates_open_breaker_recovery_before_using_degraded_live_runtime(monkeypatch, tmp_path):
    record = {
        "release_id": "release-" + SHA_A[:16],
        "state": "release_candidate",
        "rollback_sha": SHA_B,
        "precreate_open_breaker_recovery": {"profile_id": "provider_identity_and_authority_recovery"},
        "release_candidate": {
            "candidate_sha": SHA_A,
            "image": "candidate-runtime",
            "artifact_digest": "sha256:fixture",
            "mcp_image": "candidate-mcp",
            "mcp_artifact_digest": "sha256:fixture",
        },
    }
    monkeypatch.setattr(runner, "require_candidate_controller_for_preproduction", lambda *a: None)
    monkeypatch.setattr(runner, "gate_transition", lambda *a: None)
    monkeypatch.setattr(runner, "image_id", lambda image: "sha256:fixture" if "candidate" in image else "sha256:rollback")
    monkeypatch.setattr(runner, "acquire_production_transaction_lock", lambda *a: object())
    monkeypatch.setattr(runner, "release_production_transaction_lock", lambda *a: None)
    monkeypatch.setattr(runner, "_read_protected_snapshot", lambda *a: {})
    recovery_kwargs = {}
    def recovery_context(*args, **kwargs):
        recovery_kwargs.update(kwargs)
        return {"profile_id": "provider_identity_and_authority_recovery"}
    monkeypatch.setattr(runner, "governed_open_breaker_recovery_context", recovery_context)
    monkeypatch.setattr(runner, "live_runtime", lambda: (_ for _ in ()).throw(AssertionError("ordinary health gate used")))
    monkeypatch.setattr(runner, "live_runtime_unchecked_health", lambda: {"revision": SHA_B})
    monkeypatch.setattr(runner, "create_preprod_container", lambda **k: ("preprod", tmp_path / "scratch"))
    monkeypatch.setattr(runner, "run", lambda *a, **k: None)
    monkeypatch.setattr(runner, "wait_health", lambda *a: None)
    monkeypatch.setattr(runner, "verify_preprod_env", lambda *a: None)
    monkeypatch.setattr(runner, "production_preflight", lambda *a: "sha256:" + "c" * 64)
    monkeypatch.setattr(runner, "write_owner_notification_event", lambda *a: None)
    monkeypatch.setattr(runner, "save_record", lambda *a: None)
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: None)
    result = runner.run_preproduction(tmp_path, tmp_path / "state", record)
    assert result["preproduction"]["acceptance_passed"] is True
    assert recovery_kwargs["allowed_record_states"] == frozenset({"release_candidate", "preproduction"})
    assert recovery_kwargs["require_preproduction_evidence"] is False
    assert recovery_kwargs["require_manual_scope_review"] is False


def test_preproduction_recovery_fails_closed_when_live_context_changed(monkeypatch, tmp_path):
    import pytest
    record = {
        "release_id": "release-" + SHA_A[:16],
        "state": "release_candidate",
        "precreate_open_breaker_recovery": {"profile_id": "provider_identity_and_authority_recovery"},
        "release_candidate": {"candidate_sha": SHA_A, "image": "candidate-runtime", "artifact_digest": "sha256:fixture", "mcp_image": "candidate-mcp", "mcp_artifact_digest": "sha256:fixture"},
    }
    monkeypatch.setattr(runner, "require_candidate_controller_for_preproduction", lambda *a: None)
    monkeypatch.setattr(runner, "gate_transition", lambda *a: None)
    monkeypatch.setattr(runner, "image_id", lambda *a: "sha256:fixture")
    monkeypatch.setattr(runner, "acquire_production_transaction_lock", lambda *a: object())
    monkeypatch.setattr(runner, "release_production_transaction_lock", lambda *a: None)
    monkeypatch.setattr(runner, "_read_protected_snapshot", lambda *a: {})
    monkeypatch.setattr(runner, "governed_open_breaker_recovery_context", lambda *a, **k: None)
    with pytest.raises(runner.ReleaseManagerError, match="preproduction recovery context no longer matches"):
        runner.run_preproduction(tmp_path, tmp_path / "state", record)

def test_preprod_ephemeral_container_is_guarded_by_serialized_release_lock(
        monkeypatch, tmp_path):
    _exercise_serialized_preprod(monkeypatch, tmp_path)


def test_preprod_health_failure_still_removes_container_and_releases_lock(
        monkeypatch, tmp_path):
    _exercise_serialized_preprod(monkeypatch, tmp_path, fail_health=True)



def test_held_owner_approval_only_publishes_once_never_promotes(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "_normal_owner_proof", lambda _: SimpleNamespace(read_retired_release_policy=lambda: None))
    import json
    from types import SimpleNamespace
    from unittest.mock import patch
    import pytest
    import release_mobile_approval_consumer as mobile_consumer
    mobile_consumer._install_repo_modules(ROOT)
    import jason_runtime.mobile_release_approval as mobile_policy
    import jason_runtime.owner_release_approval_containment as containment
    hold=tmp_path / "auto-promotion-incident-hold"
    hold.touch()
    policy=tmp_path / "mobile-approval-policy.json"
    policy.write_text("{}")
    (tmp_path / "records").mkdir()
    record_id=runner.record_id(SHA_A)
    record={
        "release_id":record_id,"state":"production_eligible",
        "risk_profile":"normal","rollback_sha":SHA_B,
        "release_candidate":{"candidate_sha":SHA_A},
        "release_manifest":{"candidate_sha":SHA_A,"rollback_sha":SHA_B},
        "preproduction":{"acceptance_passed":True,"rollback_readiness_passed":True},
        "development":{"required_checks_passed":True},
        "owner_approval":{"approved":False},
    }
    runner.atomic_json(tmp_path / "records" / (record_id+".json"),record)
    reviewed=SimpleNamespace(schema_version="1.0",
                              allowed_risk_profiles=frozenset({"normal"}))
    live={"revision":SHA_B,
          "inspect":{"Config":{"Env":["JASON_RELEASE_MOBILE_APPROVAL_MODE=owner_only_pilot"]}}}
    control={"schema_version":"1.0","circuit_breaker":{"state":"closed"},
             "last_known_good":{"manifest":{"revision":SHA_B}}}
    drift={"schema_version":"1.0","status":"pass","problems":[]}
    def snapshot(state,filename):
        return control if filename=="production-control-state.json" else drift
    with (
        patch.object(runner,"DEFAULT_STATE",tmp_path),
        patch.object(runner,"MOBILE_APPROVAL_POLICY",policy),
        patch.object(runner,"_read_protected_snapshot",side_effect=snapshot),
        patch.object(runner,"live_runtime",return_value=live),
        patch.object(runner,"live_production_alignment",return_value={}),
        patch.object(runner,"authoritative_auto_promotion_head",return_value=SHA_A),
        patch.object(mobile_consumer,"_install_repo_modules"),
        patch.object(mobile_consumer,"consume_mobile_release_decisions") as consume,
        patch.object(mobile_policy,"read_mobile_release_policy",return_value=reviewed),
        patch.object(containment,"read_release_approval_containment",return_value=SimpleNamespace(active=False)),
        patch.object(runner,"deploy_production") as deploy,
        patch.object(runner,"approve_release") as manual_approve,
    ):
        assert runner.approval_only_while_promotion_held(ROOT,tmp_path)
        published=(tmp_path/"mobile-release-offers"/(record_id+".json"))
        first=published.read_bytes()
        assert json.loads(first)["live_rollback_sha"]==SHA_B
        assert json.loads(first)["protected_main_sha"]==SHA_A
        assert not runner.approval_only_while_promotion_held(ROOT,tmp_path)
        assert published.read_bytes()==first
        assert consume.call_count==2
        deploy.assert_not_called()
        manual_approve.assert_not_called()
        hold.unlink()
        assert not runner.approval_only_while_promotion_held(ROOT,tmp_path)
        assert consume.call_count==2
        deploy.assert_not_called()


def test_held_owner_approval_only_rejects_unsafe_state_before_any_signed_consumption(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "_normal_owner_proof", lambda _: SimpleNamespace(read_retired_release_policy=lambda: None))
    from types import SimpleNamespace
    from unittest.mock import patch
    import pytest
    import release_mobile_approval_consumer as mobile_consumer
    hold=tmp_path/"auto-promotion-incident-hold"
    hold.touch()
    healthy={"schema_version":"1.0","circuit_breaker":{"state":"closed"},
             "last_known_good":{"manifest":{"revision":SHA_B}}}
    drift={"schema_version":"1.0","status":"pass","problems":[]}
    for unsafe_control,unsafe_drift in [
        ({**healthy,"circuit_breaker":{"state":"open"}},drift),
        (healthy,{**drift,"status":"fail","problems":["drift"]}),
        ({**healthy,"last_known_good":{"manifest":{"revision":SHA_A}}},drift),
    ]:
        def snapshot(state,filename):
            return (unsafe_control if filename=="production-control-state.json"
                    else unsafe_drift)
        with (
            patch.object(runner,"DEFAULT_STATE",tmp_path),
            patch.object(runner,"_read_protected_snapshot",side_effect=snapshot),
            patch.object(runner,"live_runtime",return_value={"revision":SHA_B}),
            patch.object(runner,"live_production_alignment",return_value={}),
            patch.object(mobile_consumer,"consume_mobile_release_decisions") as consume,
            patch.object(runner,"deploy_production") as deploy,
        ):
            if unsafe_control["circuit_breaker"]["state"] == "open" or unsafe_drift["status"] != "pass":
                # Root breaker/drift is a deliberate no-op. It must not be
                # reported as a failed systemd unit that trips that breaker.
                assert runner.approval_only_while_promotion_held(ROOT,tmp_path) is False
            else:
                with pytest.raises(runner.ReleaseManagerError):
                    runner.approval_only_while_promotion_held(ROOT,tmp_path)
        consume.assert_not_called()
        deploy.assert_not_called()
        assert not (tmp_path / "mobile-release-offers").exists()


def test_approval_only_held_unit_does_not_disable_or_invoke_promotion():
    service=(ROOT / "infrastructure/openclaw-operations/systemd/user/jason-release-approval-only.service").read_text()
    promotion=(ROOT / "infrastructure/openclaw-operations/systemd/user/jason-release-manager.service").read_text()
    timer=(ROOT / "infrastructure/openclaw-operations/systemd/user/jason-release-approval-only.timer").read_text()
    assert "ConditionPathExists=/var/lib/jason/openclaw/release-manager/auto-promotion-incident-hold" in service
    assert "approval-only-held" in service
    assert "promote-eligible" not in next(
        line for line in service.splitlines() if line.startswith("ExecStart="))
    assert "Unit=jason-release-approval-only.service" in timer
    assert "promote-eligible" in promotion
    assert "approval-only-held" not in promotion
    desired=runner.gate.load_json(ROOT/"config/production-desired-state.json")
    # Stage B is a separately reviewed exact-SHA release. The approved
    # required timer and allowed service must appear together, or no install.
    # Stage A has neither unit; the reviewed Stage B declares both together.
    # Never let one release-stage unit be configured without the other.
    timer_present = "jason-release-approval-only.timer" in desired["required_user_units"]
    service_present = "jason-release-approval-only.service" in desired["allowed_user_units"]
    assert timer_present == service_present
    installer=(ROOT/"tools/install_release_manager.py").read_text()
    assert "approval_timer_declared" in installer
    assert "if approval_timer_declared:" in installer
    assert 'timers.append("jason-release-approval-only.timer")' in installer


def test_held_offer_absent_owner_policy_never_reads_signed_decisions(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "_normal_owner_proof", lambda _: SimpleNamespace(read_retired_release_policy=lambda: None))
    from unittest.mock import patch
    import release_mobile_approval_consumer as mobile_consumer
    (tmp_path / "auto-promotion-incident-hold").touch()
    control={"schema_version":"1.0","circuit_breaker":{"state":"closed"},
             "last_known_good":{"manifest":{"revision":SHA_B}}}
    drift={"schema_version":"1.0","status":"pass","problems":[]}
    with (
        patch.object(runner,"DEFAULT_STATE",tmp_path),
        patch.object(runner,"MOBILE_APPROVAL_POLICY",tmp_path / "missing-policy.json"),
        patch.object(runner,"_read_protected_snapshot",
                     side_effect=lambda root,name: (
                         control if name=="production-control-state.json" else drift)),
        patch.object(runner,"live_runtime",return_value={"revision":SHA_B}),
        patch.object(runner,"live_production_alignment",return_value={}),
        patch.object(mobile_consumer,"consume_mobile_release_decisions") as consume,
        patch.object(runner,"deploy_production") as deploy,
    ):
        assert runner.approval_only_while_promotion_held(ROOT,tmp_path) is False
        assert not (tmp_path/"mobile-release-offers").exists()
        consume.assert_not_called()
        deploy.assert_not_called()

def test_root_policy_and_host_install_are_always_protected_core_risk():
    """No normal-risk Teams offer for a root/approval unit-policy change."""
    protected = (
        "config/production-desired-state.json",
        "tools/install_release_host_reconciler.py",
        "tools/install_release_control_transition.py",
        "tools/protected_root_policy_migration.py",
    )
    for path in protected:
        assert runner.classify_change_risk("feature", [path]) == "production_control_core"
        assert runner.classify_change_risk("support", [path]) == "production_control_core"
    assert runner.classify_change_risk("feature", ["docs/operations/readme.md"]) == "normal"



def _owner_expired_console_case(tmp_path, monkeypatch, *, previous_status="expired"):
    import json
    from dataclasses import replace
    from datetime import timedelta
    from types import SimpleNamespace
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        SHA, ROLLBACK, RELEASE, policy_file, release_record,
    )
    from jason_runtime.mobile_release_approval import (
        read_mobile_release_policy, read_eligible_release,
        create_mobile_release_request, MobileReleaseOwnerAuthority,
    )
    from connectors.src.jason_connectors.approval_requests import (
        ApprovalRequestService, ApprovalRequestStatus, SQLiteApprovalRequestRepository,
    )
    policy_path = policy_file(tmp_path)
    policy = read_mobile_release_policy(policy_path)
    root, record = release_record(tmp_path)
    (root / "auto-promotion-incident-hold").write_text("held")
    evidence = read_eligible_release(root, RELEASE, policy)
    now = datetime.now(timezone.utc)
    previous = create_mobile_release_request(
        evidence, policy, now=now - timedelta(minutes=20),
    )
    db = tmp_path / "owner-approvals.sqlite3"
    repo = SQLiteApprovalRequestRepository(db)
    service = ApprovalRequestService(repo, MobileReleaseOwnerAuthority(policy_path))
    service.create(previous, now=now - timedelta(minutes=20))
    repo.put(replace(previous, status=ApprovalRequestStatus(previous_status)))
    monkeypatch.setattr(runner, "DEFAULT_STATE", root)
    monkeypatch.setattr(runner, "MOBILE_APPROVAL_POLICY", policy_path)
    monkeypatch.setattr(runner, "_read_protected_snapshot",
                        lambda root, name: ({
                            "circuit_breaker": {"state": "closed"},
                            "last_known_good": {"manifest": {"revision": ROLLBACK}},
                        } if name == "production-control-state.json"
                            else {"status": "pass", "problems": []}))
    monkeypatch.setattr(runner, "live_runtime",
                        lambda: {"revision": ROLLBACK, "inspect": {}})
    monkeypatch.setattr(runner, "live_production_alignment", lambda sha: None)
    monkeypatch.setattr(runner, "authoritative_auto_promotion_head",
                        lambda repo: SHA)
    monkeypatch.setattr(runner, "live_release_mobile_approval_mode",
                        lambda live: "owner_only_pilot")
    monkeypatch.setattr(runner.pwd, "getpwuid",
                        lambda uid: SimpleNamespace(pw_name="al"))
    return SimpleNamespace(
        root=root, path=tmp_path, db=db, policy_path=policy_path,
        original=previous, repo=repo, service=service,
        evidence=evidence, SHA=SHA, RELEASE=RELEASE, ROLLBACK=ROLLBACK,
        policy=policy, record=record,
    )


def _owner_console_renewal(case, monkeypatch):
    from types import SimpleNamespace
    with monkeypatch.context() as isolated:
        isolated.setattr(runner.sys, "stdin", SimpleNamespace(isatty=lambda: True))
        return runner.request_expired_owner_card_renewal(
            case.path, case.root, release_id=case.RELEASE,
            candidate_sha=case.SHA, mobile_db=case.db,
        )


def test_owner_console_mints_one_renewal_marker_without_grant(tmp_path, monkeypatch):
    import json
    import stat
    case = _owner_expired_console_case(tmp_path, monkeypatch)
    original_release = case.record.read_bytes()
    issued = _owner_console_renewal(case, monkeypatch)
    assert issued["status"] == "fresh_card_requested_not_authorized"
    assert issued["previous_approval_id"] == case.original.approval_id
    folder = case.root / "mobile-release-renewals"
    files = list(folder.glob("*.json"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    marker = json.loads(files[0].read_text())
    assert marker["candidate_sha"] == case.SHA
    assert marker["renewal_nonce"] in files[0].name
    assert case.repo.accepted_decision(case.original.approval_id) is None
    assert case.record.read_bytes() == original_release
    with __import__("pytest").raises(runner.ReleaseManagerError, match="already exists"):
        _owner_console_renewal(case, monkeypatch)
    assert len(list(folder.glob("*.json"))) == 1


def test_owner_console_does_not_mint_from_noninteractive_session(tmp_path, monkeypatch):
    from types import SimpleNamespace
    case = _owner_expired_console_case(tmp_path, monkeypatch)
    monkeypatch.setattr(runner.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with __import__("pytest").raises(runner.ReleaseManagerError, match="interactive"):
        runner.request_expired_owner_card_renewal(
            case.path, case.root, release_id=case.RELEASE,
            candidate_sha=case.SHA, mobile_db=case.db,
        )
    assert not (case.root / "mobile-release-renewals").exists()


def test_owner_console_denies_replayed_or_unsafe_renewal(tmp_path, monkeypatch):
    from implementation.runtime_service.tests.test_mobile_release_approval import policy_file
    cases = (
        "not_expired", "denied", "wrong_main", "wrong_baseline",
        "open_breaker", "wrong_mode", "unsafe_policy", "missing_hold",
    )
    for mode in cases:
        with monkeypatch.context() as local:
            root = tmp_path / mode
            root.mkdir()
            case = _owner_expired_console_case(
                root, local,
                previous_status=("pending" if mode == "not_expired"
                                 else "denied" if mode == "denied" else "expired"),
            )
            if mode == "wrong_main":
                local.setattr(runner, "authoritative_auto_promotion_head",
                              lambda repo: "a" * 40)
            elif mode == "wrong_baseline":
                local.setattr(runner, "live_production_alignment",
                              lambda revision: (_ for _ in ()).throw(
                                  runner.ReleaseManagerError("unaligned")))
            elif mode == "open_breaker":
                local.setattr(runner, "_read_protected_snapshot",
                              lambda root, name: (
                                  {"circuit_breaker": {"state": "open"}}
                                  if name == "production-control-state.json"
                                  else {"status": "pass", "problems": []}))
            elif mode == "wrong_mode":
                local.setattr(runner, "live_release_mobile_approval_mode",
                              lambda live: "off")
            elif mode == "unsafe_policy":
                policy_file(root, allowed_risk_profiles=["production_control_core"])
            elif mode == "missing_hold":
                (case.root / "auto-promotion-incident-hold").unlink()
            with unittest.TestCase().assertRaises((
                runner.ReleaseManagerError, PermissionError,
            )):
                _owner_console_renewal(case, local)
            assert not (case.root / "mobile-release-renewals").exists()


class BoundSupportReleaseIdentityTests(unittest.TestCase):
    """Support release eligibility is not a free-form source/issue ID claim."""

    @staticmethod
    def positive_pr():
        return {
            'number': 2018, 'state': 'MERGED',
            'mergedAt': '2026-10-24T19:39:00Z',
            'mergeCommit': {'oid': SHA_A},
            'body': '## SUPPORT-OPS-059 / #1099\n\nVerified P0 corrective patch.',
        }

    @staticmethod
    def positive_issue():
        return {
            'number': 1099, 'state': 'OPEN',
            'title': 'SUPPORT-OPS-059: TODO release bridge control-state corruption',
        }

    def assert_binding(self, *, pr=None, issue=None, rows=None, item='SUPPORT-OPS-059',
                       pr_number=2018, sha=SHA_A, expected=True):
        import json
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / 'SUPPORT.md').write_text('Bounded Support List')
            merged = self.positive_pr() if pr is None else pr
            support_issue = self.positive_issue() if issue is None else issue
            def gh(argv, **kwargs):
                if argv[:3] == ['gh', 'pr', 'view']:
                    return json.dumps(merged)
                if argv[:3] == ['gh', 'issue', 'view']:
                    return json.dumps(support_issue)
                raise AssertionError('unapproved GitHub action: ' + str(argv))
            with patch.object(runner, 'run', side_effect=gh) as calls, \
                 patch.object(runner.gate, 'parse_support', return_value=(
                     [{'id': 'SUPPORT-OPS-059'}] if rows is None else rows
                 )):
                if expected:
                    proof = runner.verify_support_release_binding(
                        repo, sha, item, pr_number,
                    )
                    self.assertEqual(proof, {
                        'support_item': 'SUPPORT-OPS-059',
                        'support_pr_number': 2018,
                        'support_issue_number': 1099,
                        'support_merge_sha': SHA_A,
                    })
                    self.assertEqual(calls.call_count, 2)
                else:
                    with self.assertRaises(runner.ReleaseManagerError):
                        runner.verify_support_release_binding(
                            repo, sha, item, pr_number,
                        )

    def test_support_issue_title_regex_uses_actual_word_boundaries(self):
        matches = runner.SUPPORT_ID_IN_TITLE.findall(
            "SUPPORT-OPS-059: Phase corruption Support item."
        )
        self.assertEqual(matches, ['SUPPORT-OPS-059'])
        self.assertIsNone(
            runner.SUPPORT_ID_IN_TITLE.search("XSUPPORT-OPS-059")
        )

    def test_support_release_accepts_exact_merged_pr_open_issue_and_support_row(self):
        self.assert_binding()

    def test_support_release_rejects_mismatched_unmerged_or_fake_evidence(self):
        import copy
        pr = self.positive_pr()
        p = copy.deepcopy(pr)
        p['mergeCommit']['oid'] = SHA_B
        self.assert_binding(pr=p, expected=False)
        p = copy.deepcopy(pr)
        p['state'] = 'OPEN'
        self.assert_binding(pr=p, expected=False)
        p = copy.deepcopy(pr)
        p['mergedAt'] = None
        self.assert_binding(pr=p, expected=False)
        p = copy.deepcopy(pr)
        p['body'] = 'Unrelated title mentions SUPPORT-OPS-059 but no explicit issue header'
        self.assert_binding(pr=p, expected=False)
        p = copy.deepcopy(pr)
        p['body'] = '## SUPPORT-OPS-059 / #1099\n## SUPPORT-OPS-059 / #1098'
        self.assert_binding(pr=p, expected=False)
        p = copy.deepcopy(pr)
        p['number'] = 2017
        self.assert_binding(pr=p, expected=False)
        self.assert_binding(
            issue={**self.positive_issue(), 'state': 'CLOSED'}, expected=False,
        )
        self.assert_binding(
            issue={**self.positive_issue(), 'title': 'Other Support item'},
            expected=False,
        )
        self.assert_binding(rows=[], expected=False)
        self.assert_binding(item='SUPPORT-OPS-060', expected=False)
        self.assert_binding(pr_number=0, expected=False)
        self.assert_binding(sha=SHA_B, expected=False)

    def test_support_class_requires_binding_before_any_release_artifact_build(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            state = repo / 'release-state'
            state.mkdir()
            with patch.object(runner, 'live_production_alignment',
                              return_value={'runtime_revision': SHA_B}), \
                 patch.object(runner, 'verify_candidate_on_main'), \
                 patch.object(runner, 'verify_support_release_binding',
                              side_effect=runner.ReleaseManagerError(
                                  'missing Support PR')), \
                 patch.object(runner, 'build_candidate') as build:
                with self.assertRaisesRegex(
                    runner.ReleaseManagerError, 'missing Support PR',
                ):
                    runner.create_record(
                        repo=repo, state_root=state, candidate_sha=SHA_A,
                        rollback_sha=SHA_B, change_class='support',
                        owner_approved=False,
                    )
                build.assert_not_called()

    def test_non_support_class_rejects_support_metadata_before_build(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            with patch.object(runner, 'live_production_alignment',
                              return_value={'runtime_revision': SHA_B}), \
                 patch.object(runner, 'verify_candidate_on_main'), \
                 patch.object(runner, 'build_candidate') as build:
                with self.assertRaisesRegex(runner.ReleaseManagerError, 'non-Support'):
                    runner.create_record(
                        repo=repo, state_root=repo,
                        candidate_sha=SHA_A, rollback_sha=SHA_B,
                        change_class='feature', owner_approved=False,
                        support_item='SUPPORT-OPS-059',
                        support_pr_number=2018,
                    )
                build.assert_not_called()

    def test_prepare_support_fails_before_retention_or_root_transitions(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            with patch.object(runner, 'verify_support_release_binding',
                              side_effect=runner.ReleaseManagerError(
                                  'missing Support issue')), \
                 patch.object(runner, 'reconcile_stopped_rollback_retention') as retention:
                with self.assertRaisesRegex(runner.ReleaseManagerError, 'missing Support'):
                    runner.prepare_release(
                        repo, repo, SHA_A, 'support',
                        support_item='SUPPORT-OPS-059', support_pr_number=2018,
                    )
                retention.assert_not_called()


def test_native_preflight_rejects_lkg_declaration_mismatch(tmp_path):
    from unittest.mock import patch
    with (patch.object(runner, "declared_autotask_read_profiles",
                       return_value=("v13", "v10")),
          patch.object(runner, "live_autotask_read_profile", return_value="v13"),
          patch.object(runner, "declared_quickbooks_read_profile", return_value=None),
          patch.object(runner, "declared_mobile_release_approval_policy",
                       return_value={"mode": "owner_reviewed"})):
        with __import__("pytest").raises(runner.ReleaseManagerError,
                                        match="rollback profile disagrees"):
            runner.native_deploy_environment(tmp_path, "runtime", "mcp", SHA_A)


def test_native_preflight_passes_same_bound_env_to_both_scripts(tmp_path):
    from unittest.mock import patch
    with (patch.object(runner, "declared_autotask_read_profiles",
                       return_value=("v13", "v13")),
          patch.object(runner, "live_autotask_read_profile", return_value="v13"),
          patch.object(runner, "declared_quickbooks_read_profile", return_value=None),
          patch.object(runner, "declared_mobile_release_approval_policy",
                       return_value={"mode": "owner_reviewed"})):
        env = runner.native_deploy_environment(tmp_path, "runtime", "mcp", SHA_A)
    assert env["JASON_PROVIDER_READ_ACTIVATION_PROFILE"] == "v13"
    assert env["JASON_PROVIDER_READ_ROLLBACK_PROFILE"] == "v13"
    assert env["JASON_RUNTIME_PRODUCTION_IMAGE"] == "runtime"
    assert env["JASON_MCP_PRODUCTION_IMAGE"] == "mcp"
    assert env["JASON_SOURCE_REVISION_OVERRIDE"] == SHA_A


def test_preprod_disables_inherited_playbook_review_child_and_rejects_reactivation(tmp_path):
    import json

    state_root = tmp_path / "openclaw" / "release-manager"
    state_root.mkdir(parents=True)
    live = {
        "inspect": {
            "Config": {
                "Env": [
                    "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED=true",
                    "JASON_SUPPORT_REPAIR_AUTONOMY_ENABLED=true",
                ],
                "Labels": {},
            },
            "HostConfig": {"NetworkMode": "bridge", "Tmpfs": {}},
            "Mounts": [],
            "NetworkSettings": {"Networks": {}},
        },
    }
    with patch.object(runner.subprocess, "run"), patch.object(runner, "run") as docker:
        name, scratch = runner.create_preprod_container(
            live=live, candidate_image="jason-runtime:test",
            candidate_sha=SHA_A, state_root=state_root,
            release_id="release-" + SHA_A[:16],
        )
    try:
        create_args = docker.call_args.args[0]
        projected = [
            create_args[i + 1] for i, arg in enumerate(create_args[:-1])
            if arg == "--env"
        ]
        assert "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED=false" in projected
        assert "JASON_AUTONOMY_WORKER_ENABLED=false" in projected
        assert "JASON_AUTONOMY_SHADOW_ENABLED=false" in projected
        assert "JASON_SUPPORT_REPAIR_AUTONOMY_ENABLED=false" in projected

        def inspected_env(review_enabled: bool) -> str:
            values = [
                item.replace("JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED=false",
                             "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED=true")
                if review_enabled else item
                for item in projected
            ]
            return json.dumps([{
                "Config": {
                    "Labels": {"com.teamaot.jason.source_revision": SHA_A},
                    "Env": values,
                },
            }])

        with patch.object(runner, "output", return_value=inspected_env(False)):
            runner.verify_preprod_env(name, SHA_A)
        with patch.object(runner, "output", return_value=inspected_env(True)):
            with unittest.TestCase().assertRaisesRegex(
                runner.ReleaseManagerError,
                "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED",
            ):
                runner.verify_preprod_env(name, SHA_A)
    finally:
        import shutil
        shutil.rmtree(scratch, ignore_errors=True)


def test_transactional_sqlite_snapshot_includes_uncheckpointed_commits(tmp_path):
    import sqlite3
    live = tmp_path / "live"
    live.mkdir()
    database = live / "governed-execution.sqlite3"
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO evidence(value) VALUES ('committed-wal-row')")
        connection.commit()
        assert (live / "governed-execution.sqlite3-wal").exists()
        clone = tmp_path / "isolated.sqlite3"
        runner.transactional_preprod_sqlite_backup(database, clone)
        from contextlib import closing
        with closing(sqlite3.connect(f"file:{clone}?mode=ro", uri=True)) as copied:
            assert copied.execute("SELECT value FROM evidence").fetchone()[0] == "committed-wal-row"
        assert not (tmp_path / "isolated.sqlite3-wal").exists()
        assert clone.stat().st_mode & 0o077 == 0
        assert connection.execute("SELECT count(*) FROM evidence").fetchone()[0] == 1
    finally:
        connection.close()


def test_transactional_sqlite_snapshot_fails_closed_if_main_disappeared(tmp_path):
    import pytest
    with pytest.raises(runner.ReleaseManagerError, match="unsafe"):
        runner.transactional_preprod_sqlite_backup(
            tmp_path / "gone.sqlite3", tmp_path / "isolated.sqlite3",
        )
    assert not (tmp_path / "isolated.sqlite3").exists()


def test_verified_live_bind_fails_closed_on_wrong_mount(tmp_path):
    import json
    from unittest.mock import patch
    wrong = [{"Mounts": [{"Type": "bind", "Destination": "/tmp", "Source": str(tmp_path), "RW": True}]}]
    with patch.object(runner, "output", return_value=json.dumps(wrong)):
        with __import__("pytest").raises(runner.ReleaseManagerError,
                                         match="ambiguous"):
            runner.verified_live_openclaw_bind()
    valid = [{"Mounts": [{"Type": "bind", "Destination": "/var/lib/jason/openclaw", "Source": str(tmp_path), "RW": True}]}]
    with patch.object(runner, "output", return_value=json.dumps(valid)):
        assert runner.verified_live_openclaw_bind() == tmp_path


def test_preproduction_fails_on_live_rollback_profile_mismatch_before_scripts(tmp_path):
    import json
    import pytest
    candidate = tmp_path / 'candidate'
    (candidate / 'config').mkdir(parents=True)
    (candidate / 'config/autotask-entity-read-profile.json').write_text(
        json.dumps({'schema_version':'1.0','read_profile':
                    'itglue-autotask-entra-dynamic-schema-read-catalog-v13',
                    'rollback_read_profile':
                    'itglue-autotask-entra-procurement-billing-reconciliation-catalog-v10'}))
    with (patch.object(runner, 'require_host_reconciler_ready'),
          patch.object(runner, 'worktree', return_value=candidate),
          patch.object(runner, 'remove_worktree'),
          patch.object(runner, 'live_autotask_read_profile',
                       return_value='itglue-autotask-entra-dynamic-schema-read-catalog-v13'),
          patch.object(runner, 'declared_quickbooks_read_profile', return_value=None),
          patch.object(runner, 'run') as script):
        with pytest.raises(runner.ReleaseManagerError,
                           match='rollback profile disagrees'):
            runner.production_preflight(tmp_path,tmp_path,'runtime:real','mcp:real',SHA_A)
    script.assert_not_called()


def test_native_contract_digest_changes_with_rollback_profile_not_worker_uid(tmp_path):
    base = {
        'JASON_RUNTIME_PRODUCTION_IMAGE': 'runtime:candidate',
        'JASON_MCP_PRODUCTION_IMAGE': 'mcp:candidate',
        'JASON_SOURCE_REVISION_OVERRIDE': SHA_A,
        'JASON_PROVIDER_READ_ACTIVATION_PROFILE': 'v13',
        'JASON_PROVIDER_READ_ROLLBACK_PROFILE': 'v13',
    }
    digest = runner.native_deploy_contract_digest(base)
    assert digest.startswith('sha256:')
    assert len(digest) == 71
    assert runner.native_deploy_contract_digest({**base,
        'JASON_DIAGNOSTIC_WORKER_DEVICE_UID': 'different'}) == digest
    assert runner.native_deploy_contract_digest({**base,
        'JASON_PROVIDER_READ_ROLLBACK_PROFILE': 'v10'}) != digest
    assert runner.native_deploy_contract_digest({**base,
        'JASON_MCP_PRODUCTION_IMAGE': 'mcp:changed'}) != digest


def test_transactional_sqlite_snapshot_rejects_disk_budget_before_copy(tmp_path):
    import sqlite3
    from unittest.mock import Mock
    import pytest
    source = tmp_path / 'real.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.execute('CREATE TABLE operational_evidence(v TEXT)')
    target = tmp_path / 'isolated.sqlite3'
    with patch.object(runner.shutil, 'disk_usage', return_value=Mock(free=128)):
        with pytest.raises(runner.ReleaseManagerError, match='isolated capacity'):
            runner.transactional_preprod_sqlite_backup(source,target)
    assert not target.exists()


def test_preproduction_refuses_old_controller_for_new_candidate(tmp_path):
    import hashlib
    import pytest
    candidate=b"#!/usr/bin/env python3\n# candidate controller revision\n"
    with (patch.object(runner.subprocess, "check_output", return_value=candidate) as source,
          patch.object(runner, "file_digest", return_value="sha256:" + "0" * 64)):
        with pytest.raises(runner.ReleaseManagerError, match="exact candidate Production Manager"):
            runner.require_candidate_controller_for_preproduction(tmp_path, SHA_A)
    assert source.call_args.args[0][-1] == SHA_A + ":tools/release_manager_host_runner.py"


def test_preproduction_accepts_only_exact_immutable_candidate_controller(tmp_path):
    import hashlib
    candidate=b"#!/usr/bin/env python3\n# candidate controller revision\n"
    expected="sha256:"+hashlib.sha256(candidate).hexdigest()
    with (patch.object(runner.subprocess, "check_output", return_value=candidate),
          patch.object(runner, "file_digest", return_value=expected)):
        runner.require_candidate_controller_for_preproduction(tmp_path, SHA_A)


def test_preproduction_controller_gate_runs_before_state_transition(tmp_path):
    import pytest
    release={"state":"release_candidate", "release_candidate":{"candidate_sha":SHA_A}}
    with (patch.object(runner, "require_candidate_controller_for_preproduction",
                       side_effect=runner.ReleaseManagerError("old controller refused")),
          patch.object(runner,"gate_transition") as transition):
        with pytest.raises(runner.ReleaseManagerError, match="old controller refused"):
            runner.run_preproduction(tmp_path,tmp_path,release)
    transition.assert_not_called()
    assert release["state"]=="release_candidate"


def test_restricted_sqlite_uses_confined_snapshot_not_raw_copy(tmp_path):
    import sqlite3
    from unittest.mock import patch
    live=tmp_path/'live'
    live.mkdir(mode=0o700)
    source=live/'root-owned.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.execute('CREATE TABLE state(k TEXT)')
    out=tmp_path/'copy.sqlite3'
    real_access=runner.os.access
    with (patch.object(runner.os, 'access',
                       side_effect=lambda p, mode: False if str(p)==str(source)
                                   else real_access(p,mode)),
          patch.object(runner, 'confined_readonly_preprod_sqlite_backup') as helper):
        runner.transactional_preprod_sqlite_backup(source,out)
    helper.assert_called_once_with(source,out)


def test_confined_sqlite_helper_is_readonly_cap_bounded_and_cleans_up(tmp_path):
    import sqlite3
    import os
    from unittest.mock import patch
    import subprocess
    live=tmp_path/'live';live.mkdir(mode=0o700)
    source=live/'root-owned.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.execute('CREATE TABLE evidence(k TEXT)')
    clone_dir=tmp_path/'clone';clone_dir.mkdir(mode=0o700)
    target=clone_dir/source.name
    commands=[]
    def fake_docker(argv,**kwargs):
        commands.append(list(argv))
        action=argv[1]
        if action=='cp':
            with sqlite3.connect(target) as copied:
                copied.execute('CREATE TABLE evidence(k TEXT)')
            target.chmod(0o600)
        return subprocess.CompletedProcess(argv,0,
            stdout=b'CONFINED_SQLITE_SNAPSHOT_OK\n' if action=='start' else b'ok\n')
    with (patch.object(runner, 'verified_live_openclaw_bind',return_value=live),
          patch.object(runner.subprocess,'run',side_effect=fake_docker)):
        runner.confined_readonly_preprod_sqlite_backup(source,target)
    assert [cmd[1] for cmd in commands]==['create','start','cp','rm']
    create=commands[0]
    for option,value in (('--network','none'),('--cap-drop','ALL'),
                         ('--cap-add','DAC_READ_SEARCH'),('--user','0:0')):
        assert create[create.index(option)+1]==value
    assert '--read-only' in create
    assert 'no-new-privileges' in create
    assert any('target=/live,readonly' in value for value in create)
    assert not any('target=/live,' in value and 'readonly' not in value
                   for value in create)
    assert target.is_file() and target.stat().st_uid==os.getuid()
    assert not any(clone_dir.glob('.jason-sqlite-snapshot-*'))


def test_confined_sqlite_helper_failure_removes_container_and_partial_clone(tmp_path):
    import sqlite3,subprocess
    import pytest
    from unittest.mock import patch
    live=tmp_path/'live';live.mkdir(mode=0o700)
    source=live/'restricted.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.execute('CREATE TABLE test(k TEXT)')
    clone_dir=tmp_path/'clone';clone_dir.mkdir(mode=0o700)
    target=clone_dir/source.name
    actions=[]
    def fail_start(argv,**kwargs):
        actions.append(argv[1])
        if argv[1]=='start':
            raise subprocess.CalledProcessError(1,argv)
        return subprocess.CompletedProcess(argv,0,stdout=b'created')
    with (patch.object(runner,'verified_live_openclaw_bind',return_value=live),
          patch.object(runner.subprocess,'run',side_effect=fail_start)):
        with pytest.raises(runner.ReleaseManagerError,match='confined readonly SQLite backup failed'):
            runner.confined_readonly_preprod_sqlite_backup(source,target)
    assert actions==['create','start','rm']
    assert not target.exists()
    assert not any(clone_dir.glob('.jason-sqlite-snapshot-*'))


def test_confined_sqlite_helper_rejects_wrong_live_bind_before_container(tmp_path):
    import sqlite3,pytest
    from unittest.mock import patch
    live=tmp_path/'live';live.mkdir(mode=0o700)
    source=live/'readonly.sqlite3'
    with sqlite3.connect(source) as conn:
        conn.execute('CREATE TABLE evidence(x TEXT)')
    clone_dir=tmp_path/'clone';clone_dir.mkdir(mode=0o700)
    with (patch.object(runner,'verified_live_openclaw_bind',return_value=tmp_path),
          patch.object(runner.subprocess,'run') as invocation):
        with pytest.raises(runner.ReleaseManagerError,match='not the live runtime bind'):
            runner.confined_readonly_preprod_sqlite_backup(source,clone_dir/source.name)
    invocation.assert_not_called()


def test_secondary_closeout_records_failed_publication_but_notifies_and_retries(tmp_path):
    from unittest.mock import patch
    candidate = SHA_A
    record = {
        'release_id': runner.record_id(candidate), 'state': 'closed',
        'release_candidate': {'candidate_sha': candidate},
        'production': {'live_sha': candidate, 'verified_at': runner.now()},
    }
    runner.pending_administrative_closeout(record)
    with (patch.object(runner, 'publish_production_closeout',
                       side_effect=runner.ReleaseManagerError('secret GitHub URL in exception')) as publish,
          patch.object(runner, 'write_owner_notification_event') as notification):
        result = runner.run_administrative_closeout(tmp_path, tmp_path, record)
    assert result['state'] == 'closed'
    assert result['production']['documentation_reconciliation'] == 'pending'
    assert result['production']['control_board_publication'] == 'pending'
    assert result['production']['owner_notification'] == 'pass'
    assert result['administrative_closeout']['needs_retry'] is True
    assert result['administrative_closeout']['documentation_control_board']['attempts'] == 1
    assert 'secret GitHub URL' not in str(result)
    publish.assert_called_once()
    notification.assert_called_once()
    reread = runner.load_record(tmp_path, result['release_id'])
    assert reread['state'] == 'closed'
    assert reread['administrative_closeout']['needs_retry'] is True
    with (patch.object(runner, 'publish_production_closeout',
                       return_value={'documentation':'pass','control_board':'pass'}) as publish,
          patch.object(runner, 'write_owner_notification_event') as notification):
        finished = runner.run_administrative_closeout(tmp_path, tmp_path, reread)
    assert finished['state'] == 'closed'
    assert finished['administrative_closeout']['needs_retry'] is False
    assert finished['production']['documentation_reconciliation'] == 'pass'
    assert finished['production']['control_board_publication'] == 'pass'
    assert finished['administrative_closeout']['documentation_control_board']['attempts'] == 2
    publish.assert_called_once()
    notification.assert_not_called()  # idempotent, already posted


def test_secondary_closeout_notification_failure_preserves_retry_even_after_documentation_pass(tmp_path):
    record = {
        'release_id': runner.record_id(SHA_A), 'state': 'closed',
        'release_candidate': {'candidate_sha': SHA_A},
        'production': {'live_sha': SHA_A, 'verified_at': runner.now()},
    }
    runner.pending_administrative_closeout(record)
    with (patch.object(runner, 'publish_production_closeout',
                       return_value={'documentation':'pass','control_board':'pass'}),
          patch.object(runner, 'write_owner_notification_event',
                       side_effect=OSError('synthetic unavailable channel'))):
        result = runner.run_administrative_closeout(tmp_path, tmp_path, record)
    assert result['state'] == 'closed'
    assert result['production']['documentation_reconciliation'] == 'pass'
    assert result['production']['owner_notification'] == 'pending'
    assert result['administrative_closeout']['needs_retry'] is True
    with (patch.object(runner, 'publish_production_closeout') as publish,
          patch.object(runner, 'write_owner_notification_event') as notify):
        updated = runner.run_administrative_closeout(tmp_path, tmp_path, result)
    assert updated['administrative_closeout']['needs_retry'] is False
    assert updated['production']['owner_notification'] == 'pass'
    publish.assert_not_called()  # do not republish completed work
    notify.assert_called_once()


def test_automatic_closeout_retry_uses_existing_timer_without_auto_promotion(tmp_path):
    from unittest.mock import patch
    record = {
        'release_id': runner.record_id(SHA_A), 'state': 'closed',
        'release_candidate': {'candidate_sha': SHA_A},
        'production': {'live_sha': SHA_A, 'verified_at': runner.now()},
    }
    runner.pending_administrative_closeout(record)
    runner.save_record(tmp_path, record)
    with (patch.object(runner, 'live_production_alignment', return_value={'runtime_revision':SHA_A}) as live,
          patch.object(runner, 'acquire_production_transaction_lock', return_value=object()) as acquire,
          patch.object(runner, 'release_production_transaction_lock') as release,
          patch.object(runner, 'worktree', return_value=tmp_path) as wt,
          patch.object(runner, 'remove_worktree') as cleanup,
          patch.object(runner, 'publish_production_closeout',
                       return_value={'documentation':'pass','control_board':'pass'}),
          patch.object(runner, 'write_owner_notification_event') as notify,
          patch.object(runner.gate, 'load_json',
                       return_value={'schedule':{'automatic_promotion_enabled':False}})):
        assert runner.promote_eligible(tmp_path, tmp_path) is False
    live.assert_called_once_with(SHA_A)
    acquire.assert_called_once()
    release.assert_called_once()
    wt.assert_called_once_with(tmp_path, tmp_path, SHA_A)
    cleanup.assert_called_once_with(tmp_path, tmp_path)
    notify.assert_called_once()
    reread = runner.load_record(tmp_path, record['release_id'])
    assert reread['state'] == 'closed'
    assert reread['administrative_closeout']['needs_retry'] is False


def test_automatic_closeout_does_not_retry_before_interval_or_for_stale_live_release(tmp_path):
    record = {
        'release_id': runner.record_id(SHA_A), 'state': 'closed',
        'release_candidate': {'candidate_sha': SHA_A},
        'production': {'live_sha': SHA_A, 'verified_at': runner.now()},
    }
    runner.pending_administrative_closeout(record)
    record['administrative_closeout']['last_attempt_at'] = runner.now()
    runner.save_record(tmp_path, record)
    with (patch.object(runner, 'live_production_alignment') as live,
          patch.object(runner, 'publish_production_closeout') as publish):
        assert runner.retry_due_administrative_closeouts(tmp_path,tmp_path) == 0
    live.assert_not_called()
    publish.assert_not_called()
    record['administrative_closeout']['last_attempt_at'] = '2020-01-01T00:00:00+00:00'
    runner.save_record(tmp_path, record)
    with (patch.object(runner, 'acquire_production_transaction_lock', return_value=object()),
          patch.object(runner, 'release_production_transaction_lock'),
          patch.object(runner, 'live_production_alignment',
                       side_effect=runner.ReleaseManagerError('live SHA superseded')),
          patch.object(runner, 'worktree') as checkout,
          patch.object(runner, 'publish_production_closeout') as publish):
        assert runner.retry_due_administrative_closeouts(tmp_path,tmp_path) == 0
    checkout.assert_not_called()
    publish.assert_not_called()
    assert runner.load_record(tmp_path, record['release_id'])['administrative_closeout']['needs_retry'] is True


def test_secondary_closeout_cannot_run_before_release_is_closed(tmp_path):
    import pytest
    for state in ('production', 'production_verified', 'production_eligible', 'rolled_back'):
        record = {
            'release_id': runner.record_id(SHA_A), 'state': state,
            'release_candidate': {'candidate_sha': SHA_A},
            'production': {'live_sha': SHA_A, 'verified_at': runner.now()},
        }
        runner.pending_administrative_closeout(record)
        with (patch.object(runner, 'publish_production_closeout') as publish,
              pytest.raises(runner.ReleaseManagerError, match='fully verified closed')):
            runner.run_administrative_closeout(tmp_path, tmp_path, record)
        publish.assert_not_called()


def test_release_manager_timer_runs_post_deploy_retry_when_auto_promotion_disabled():
    source = (ROOT / 'tools/release_manager_host_runner.py').read_text()
    retry = source.index('retry_due_administrative_closeouts(repo, state_root)',
                         source.index('def promote_eligible('))
    disabled = source.index('automatic_promotion_enabled', retry)
    assert retry < disabled
    service = (ROOT / 'infrastructure/openclaw-operations/systemd/user/jason-release-manager.service').read_text()
    timer = (ROOT / 'infrastructure/openclaw-operations/systemd/user/jason-release-manager.timer').read_text()
    assert 'promote-eligible' in service
    assert 'OnCalendar=*-*-* *:00/5:00' in timer


def _exact_owner_material_review_waiver(candidate=SHA_A, scope="d" * 64):
    return {
        "schema_version": "1.0",
        "status": "waived_by_owner",
        "one_time": True,
        "candidate_sha": candidate,
        "scope_sha256": scope,
        "recorded_by": "person-al",
        "source": "explicit_owner_instruction",
        "reason": "one-time bootstrap owner override",
        "recorded_at": "2026-10-31T12:00:00+00:00",
    }


def test_owner_material_review_waiver_accepts_only_missing_human_review_predeploy():
    report = _ccc_exact_missing_owner_review_report()
    waiver = _exact_owner_material_review_waiver()
    evidence = runner.verify_release_ccc_report(
        report,
        candidate_sha=SHA_A,
        runtime_sha=SHA_B,
        before_mutation=True,
        owner_material_review_waiver=waiver,
    )
    assert evidence["status"] == "NOT_PROVEN"
    assert evidence["mode"] == "candidate_transition_owner_material_review_waiver"
    assert evidence["technical_checks_passed"] is True
    assert evidence["owner_material_review_waiver"] == waiver


def test_owner_material_review_waiver_allows_postdeploy_only_when_all_technical_checks_pass():
    import copy
    import pytest

    report = _ccc_exact_missing_owner_review_report()
    report["runtime_revision"] = SHA_A
    for check in report["checks"]:
        if check["check_id"] == "runtime-source-alignment":
            check["status"] = "PASS"
    waiver = _exact_owner_material_review_waiver()
    evidence = runner.verify_release_ccc_report(
        report,
        candidate_sha=SHA_A,
        runtime_sha=SHA_A,
        before_mutation=False,
        owner_material_review_waiver=waiver,
    )
    assert evidence["status"] == "NOT_PROVEN"
    assert evidence["mode"] == "live_certified_owner_material_review_waiver"
    assert evidence["technical_checks_passed"] is True

    extra_failure = copy.deepcopy(report)
    next(x for x in extra_failure["checks"]
         if x["check_id"] == "systemd-failed-units")["status"] = "FAIL"
    extra_failure["status"] = "FAIL"
    with pytest.raises(runner.ReleaseManagerError, match="post-mutation CCC"):
        runner.verify_release_ccc_report(
            extra_failure,
            candidate_sha=SHA_A,
            runtime_sha=SHA_A,
            before_mutation=False,
            owner_material_review_waiver=waiver,
        )


def test_owner_material_review_waiver_never_matches_other_candidate():
    import pytest
    report = _ccc_exact_missing_owner_review_report()
    with pytest.raises(runner.ReleaseManagerError, match="does not match CCC candidate"):
        runner.verify_release_ccc_report(
            report,
            candidate_sha=SHA_A,
            runtime_sha=SHA_B,
            before_mutation=True,
            owner_material_review_waiver=_exact_owner_material_review_waiver(SHA_B),
        )


def test_verified_owner_material_review_waiver_binds_owner_risk_and_scope():
    import copy
    import pytest
    waiver = _exact_owner_material_review_waiver()
    record = {
        "risk_profile": "production_control_core",
        "owner_approval": {"approved": True, "candidate_sha": SHA_A},
        "manual_scope_review": {
            "schema_version": "1.0", "candidate_sha": SHA_A,
            "scope_sha256": "d" * 64,
        },
        "owner_material_review_waiver": waiver,
    }
    assert runner.verified_owner_material_review_waiver(record, SHA_A) == waiver

    mutations = []
    bad = copy.deepcopy(record); bad["risk_profile"] = "normal"; mutations.append(bad)
    bad = copy.deepcopy(record); bad["owner_approval"]["candidate_sha"] = SHA_B; mutations.append(bad)
    bad = copy.deepcopy(record); bad["manual_scope_review"]["scope_sha256"] = "e" * 64; mutations.append(bad)
    bad = copy.deepcopy(record); bad["owner_material_review_waiver"]["recorded_by"] = "person-other"; mutations.append(bad)
    bad = copy.deepcopy(record); bad["owner_material_review_waiver"]["one_time"] = False; mutations.append(bad)
    for candidate in mutations:
        with pytest.raises(runner.ReleaseManagerError):
            runner.verified_owner_material_review_waiver(candidate, SHA_A)


def test_explicit_owner_approve_can_record_one_time_material_review_waiver():
    import pytest

    record = {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible",
        "risk_profile": "production_control_core",
        "release_candidate": {
            "candidate_sha": SHA_A,
            "image": "jason-runtime:test",
            "artifact_digest": "sha256:" + "a" * 64,
            "mcp_image": "jason-mcp:test",
            "mcp_artifact_digest": "sha256:" + "b" * 64,
        },
        "manual_scope_review": {
            "schema_version": "1.0",
            "candidate_sha": SHA_A,
            "scope_sha256": "d" * 64,
        },
        "history": [],
    }
    with (
        patch.object(runner, "load_record", return_value=record),
        patch.object(runner, "verify_candidate_on_main"),
        patch.object(runner, "image_id", side_effect=[
            "sha256:" + "a" * 64, "sha256:" + "b" * 64,
        ]),
        patch.object(runner, "require_current_manual_scope_review") as recheck,
        patch.object(runner, "save_record") as save,
    ):
        result = runner.approve_release(
            ROOT,
            Path("/tmp"),
            release_id=record["release_id"],
            candidate_sha=SHA_A,
            source="explicit_owner_instruction",
            waive_ccc_material_review=True,
            waiver_reason="one-time bootstrap override",
        )
    assert result["owner_approval"]["approved"] is True
    waiver = result["owner_material_review_waiver"]
    assert waiver["status"] == "waived_by_owner"
    assert waiver["candidate_sha"] == SHA_A
    assert waiver["scope_sha256"] == "d" * 64
    assert waiver["recorded_by"] == "person-al"
    assert waiver["one_time"] is True
    recheck.assert_called_once_with(ROOT, Path("/tmp"), record)
    save.assert_called_once()

    # Existing decisions never excuse a stale scope, even on an exact retry.
    with (
        patch.object(runner, "load_record", return_value=record),
        patch.object(runner, "verify_candidate_on_main"),
        patch.object(runner, "image_id", side_effect=["sha256:" + "a"*64, "sha256:" + "b"*64]),
        patch.object(runner, "require_current_manual_scope_review",
                     side_effect=runner.ReleaseManagerError("scope changed")) as recheck,
        patch.object(runner, "save_record") as save,
        pytest.raises(runner.ReleaseManagerError, match="scope changed"),
    ):
        runner.approve_release(ROOT, Path("/tmp"), release_id=record["release_id"],
                               candidate_sha=SHA_A, waive_ccc_material_review=True,
                               waiver_reason="one-time bootstrap override")
    recheck.assert_called_once()
    save.assert_not_called()


def test_owner_material_review_waiver_requires_protected_core_exact_scope_and_reason():
    import copy
    import pytest
    base = {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible",
        "risk_profile": "production_control_core",
        "release_candidate": {
            "candidate_sha": SHA_A,
            "image": "jason-runtime:test",
            "artifact_digest": "sha256:" + "a" * 64,
            "mcp_image": "jason-mcp:test",
            "mcp_artifact_digest": "sha256:" + "b" * 64,
        },
        "manual_scope_review": {
            "schema_version": "1.0", "candidate_sha": SHA_A,
            "scope_sha256": "d" * 64,
        },
        "history": [],
    }
    cases = []
    bad = copy.deepcopy(base); bad["risk_profile"] = "normal"; cases.append((bad, "reason"))
    bad = copy.deepcopy(base); bad.pop("manual_scope_review"); cases.append((bad, "reason"))
    cases.append((copy.deepcopy(base), ""))
    for record, reason in cases:
        with (
            patch.object(runner, "load_record", return_value=record),
            patch.object(runner, "verify_candidate_on_main"),
            patch.object(runner, "image_id", side_effect=[
                "sha256:" + "a" * 64, "sha256:" + "b" * 64,
            ]),
            patch.object(runner, "require_current_manual_scope_review"),
            patch.object(runner, "save_record"),
        ):
            with pytest.raises(runner.ReleaseManagerError):
                runner.approve_release(
                    ROOT,
                    Path("/tmp"),
                    release_id=record["release_id"],
                    candidate_sha=SHA_A,
                    source="explicit_owner_instruction",
                    waive_ccc_material_review=True,
                    waiver_reason=reason,
                )


def test_run_release_ccc_gate_accepts_nonzero_for_expected_candidate_transition(tmp_path):
    import json
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"; ccc.write_text("")
    config = tmp_path / "ccc.json"; config.write_text("{}")
    latest = tmp_path / "latest.json"
    report = _ccc_test_report()
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    latest.write_text(json.dumps(report))
    with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(returncode=1)):
        evidence = runner.run_release_ccc_gate(
            SHA_A, SHA_B, before_mutation=True,
            ccc_runner=ccc, ccc_config=config, latest=latest,
        )
    assert evidence["mode"] == "candidate_transition"
    assert evidence["technical_checks_passed"] is True


def test_run_release_ccc_gate_accepts_nonzero_only_for_exact_owner_waiver(tmp_path):
    import json
    from types import SimpleNamespace
    ccc = tmp_path / "run_ccc.py"; ccc.write_text("")
    config = tmp_path / "ccc.json"; config.write_text("{}")
    latest = tmp_path / "latest.json"
    report = _ccc_exact_missing_owner_review_report()
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    latest.write_text(json.dumps(report))
    with patch.object(runner.subprocess, "run", return_value=SimpleNamespace(returncode=1)):
        evidence = runner.run_release_ccc_gate(
            SHA_A, SHA_B, before_mutation=True,
            owner_material_review_waiver=_exact_owner_material_review_waiver(),
            ccc_runner=ccc, ccc_config=config, latest=latest,
        )
    assert evidence["mode"] == "candidate_transition_owner_material_review_waiver"
    assert evidence["technical_checks_passed"] is True


def _freeze_exception_doc():
    return {
        "schema_version": "1.0",
        "status": "requested",
        "purpose": (
            "ONE-TIME PRODUCTION FREEZE EXCEPTION + provider identity and authority recovery. "
            "Approve authorizes exactly one deployment transaction for this SHA; the production "
            "freeze is restored automatically afterward."
        ),
        "required_recovery_profile_id": "provider_identity_and_authority_recovery",
        "rollback_sha": SHA_B,
        "expires_at": "2099-11-02T06:00:00+00:00",
        "standing_authority": False,
        "restore_freeze_after_transaction": True,
        "signed_teams_release_approval_required": True,
        "declaration_sha256": "sha256:" + "f" * 64,
    }


def _freeze_recovery_context():
    return {
        "profile_id": "provider_identity_and_authority_recovery",
        "candidate_sha": SHA_A,
        "rollback_sha": SHA_B,
    }


def _freeze_release_record():
    declaration = _freeze_exception_doc()
    return {
        "release_id": runner.record_id(SHA_A),
        "state": "production_eligible",
        "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "release_manifest": {
            "candidate_sha": SHA_A,
            "rollback_sha": SHA_B,
            "one_transaction_freeze_exception": declaration,
        },
        "one_transaction_freeze_exception": declaration,
        "manual_scope_review": {
            "schema_version": "1.0",
            "candidate_sha": SHA_A,
            "baseline_sha": SHA_B,
            "scope_sha256": "d" * 64,
        },
        "owner_approval": {
            "approved": True,
            "candidate_sha": SHA_A,
            "source": "authenticated_mobile_teams_owner:relapproval-" + "a" * 32,
        },
    }


def test_one_transaction_freeze_context_requires_signed_teams_exact_recovery():
    import copy
    record = _freeze_release_record()
    with patch.object(
        runner, "declared_one_transaction_freeze_exception",
        return_value=_freeze_exception_doc(),
    ):
        context = runner.one_transaction_freeze_exception_context(
            ROOT, Path("/tmp"), record, _freeze_recovery_context()
        )
        assert context is not None
        assert context["candidate_sha"] == SHA_A
        assert context["scope_sha256"] == "d" * 64
        assert context["standing_authority"] is False

        bad = copy.deepcopy(record)
        bad["owner_approval"]["source"] = "explicit_owner_instruction"
        assert runner.one_transaction_freeze_exception_context(
            ROOT, Path("/tmp"), bad, _freeze_recovery_context()
        ) is None

        wrong_profile = dict(_freeze_recovery_context(), profile_id="authority_integrity_timeout")
        assert runner.one_transaction_freeze_exception_context(
            ROOT, Path("/tmp"), record, wrong_profile
        ) is None



def test_owner_unfreeze_release_requires_exact_owner_scope_and_writes_audit(tmp_path):
    from unittest.mock import patch
    release_id = runner.record_id(SHA_A)
    (tmp_path / "records").mkdir()
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    marker.write_text(
        '{"reason":"owner freeze","remove_only_after":"new explicit exact-SHA owner unfreeze decision",'
        '"schema_version":"1.0","scope":"manual-and-automatic-production-promotions","status":"active"}\n'
    )
    marker.chmod(0o600)
    record = {
        "release_id": release_id,
        "state": "production_eligible",
        "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {
            "approved": True, "candidate_sha": SHA_A,
            "source": "explicit_owner_instruction", "recorded_at": "now",
        },
        "manual_scope_review": {
            "schema_version": "1.0", "candidate_sha": SHA_A,
            "baseline_sha": SHA_B, "scope_sha256": "d" * 64,
        },
        "history": [],
    }
    runner.atomic_json(tmp_path / "records" / (release_id + ".json"), record)
    with patch.object(runner, "verify_candidate_on_main"), \
         patch.object(runner, "require_current_manual_scope_review"), \
         patch.object(runner, "live_production_alignment"):
        receipt = runner.owner_unfreeze_release(
            ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A
        )
    assert receipt["authorization"] == "explicit_exact_sha_owner_unfreeze"
    assert receipt["automatic_publish_authority"] is False
    assert receipt["standing_authority"] is False
    assert receipt["status"] == "authorized_pending"
    assert receipt["freeze_remains_active"] is True
    assert receipt["restore_freeze_after_transaction"] is True
    assert marker.exists()
    saved = __import__("json").loads(
        (tmp_path / "owner-explicit-unfreeze-receipts" / (release_id + ".json")).read_text()
    )
    assert saved["candidate_sha"] == SHA_A
    assert saved["rollback_sha"] == SHA_B


def test_owner_unfreeze_release_rejects_non_exact_owner_approval(tmp_path):
    from unittest.mock import patch
    release_id = runner.record_id(SHA_A)
    (tmp_path / "records").mkdir()
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    marker.write_text(
        '{"remove_only_after":"new explicit exact-SHA owner unfreeze decision",'
        '"scope":"manual-and-automatic-production-promotions","status":"active"}\n'
    )
    marker.chmod(0o600)
    runner.atomic_json(tmp_path / "records" / (release_id + ".json"), {
        "release_id": release_id, "state": "production_eligible", "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {"approved": False},
        "manual_scope_review": {"schema_version": "1.0", "candidate_sha": SHA_A,
                                "baseline_sha": SHA_B, "scope_sha256": "d" * 64},
    })
    with patch.object(runner, "verify_candidate_on_main"):
        with __import__("pytest").raises(runner.ReleaseManagerError, match="exact-SHA explicit Owner approval"):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A
            )
    assert marker.exists()


def test_one_transaction_freeze_begin_and_restore_are_byte_identical(tmp_path):
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    backup = tmp_path / runner.PRODUCTION_FREEZE_BACKUP
    raw = b'{"schema_version":"1.0","status":"active"}\n'
    marker.write_bytes(raw); marker.chmod(0o600)
    backup.write_bytes(raw); backup.chmod(0o600)
    context = {
        "release_id": runner.record_id(SHA_A),
        "candidate_sha": SHA_A,
        "rollback_sha": SHA_B,
        "scope_sha256": "d" * 64,
        "recovery_profile_id": "provider_identity_and_authority_recovery",
        "declaration_sha256": "sha256:" + "f" * 64,
        "owner_approval_source": "authenticated_mobile_teams_owner:relapproval-" + "a" * 32,
    }
    opened = runner.begin_one_transaction_freeze_exception(tmp_path, context)
    assert not marker.exists()
    receipt = __import__("json").loads(Path(opened["receipt_path"]).read_text())
    assert receipt["status"] == "unfrozen_active"
    assert receipt["standing_authority"] is False
    assert receipt["additional_provider_or_endpoint_authority"] is False
    runner.restore_one_transaction_freeze_exception(
        tmp_path, opened, release_state="closed"
    )
    assert marker.read_bytes() == raw
    assert marker.stat().st_mode & 0o777 == 0o600
    receipt = __import__("json").loads(Path(opened["receipt_path"]).read_text())
    assert receipt["freeze_restored"] is True
    assert receipt["freeze_sha256_before"] == receipt["freeze_sha256_after"]
    assert receipt["release_state_after"] == "closed"


def test_stranded_one_transaction_freeze_is_restored_before_retry(tmp_path):
    import pytest
    backup = tmp_path / runner.PRODUCTION_FREEZE_BACKUP
    raw = b'{"schema_version":"1.0","status":"active"}\n'
    backup.write_bytes(raw); backup.chmod(0o600)
    receipt_path = tmp_path / "owner-unfreeze-receipts" / (runner.record_id(SHA_A) + ".json")
    runner.atomic_json(receipt_path, {
        "schema_version": "2.0",
        "authorization": "signed_teams_one_transaction_unfreeze",
        "release_id": runner.record_id(SHA_A),
        "freeze_restored": False,
        "status": "unfrozen_active",
        "freeze_mode_before": 0o600,
        "freeze_uid_before": backup.stat().st_uid,
        "freeze_gid_before": backup.stat().st_gid,
        "freeze_sha256_before": __import__('hashlib').sha256(raw).hexdigest(),
    })
    with pytest.raises(runner.ReleaseManagerError, match="restored production freeze"):
        runner.restore_stranded_one_transaction_freeze_under_lock(tmp_path)
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    assert marker.read_bytes() == raw
    receipt = __import__("json").loads(receipt_path.read_text())
    assert receipt["freeze_restored"] is True
    assert receipt["status"] == "stranded_transaction_restored"


def test_freeze_exception_policy_is_production_control_core():
    assert runner.classify_change_risk(
        "release_blocker", ["config/production-deployment-freeze-exception.json"]
    ) == "production_control_core"

def test_approval_only_republishes_same_release_offer_when_manifest_changes(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "_normal_owner_proof", lambda _: SimpleNamespace(read_retired_release_policy=lambda: None))
    from types import SimpleNamespace
    from unittest.mock import patch
    import json
    import release_mobile_approval_consumer as mobile_consumer
    import jason_runtime.mobile_release_approval as mobile_policy
    import jason_runtime.owner_release_approval_containment as containment

    hold = tmp_path / "auto-promotion-incident-hold"
    hold.touch()
    policy = tmp_path / "mobile-approval-policy.json"
    policy.write_text("{}")
    (tmp_path / "records").mkdir()
    release_id = runner.record_id(SHA_A)
    record = {
        "release_id": release_id, "state": "production_eligible",
        "risk_profile": "normal", "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "release_manifest": {"candidate_sha": SHA_A, "rollback_sha": SHA_B},
        "preproduction": {"acceptance_passed": True, "rollback_readiness_passed": True},
        "development": {"required_checks_passed": True},
        "owner_approval": {"approved": False},
    }
    record_path = tmp_path / "records" / (release_id + ".json")
    runner.atomic_json(record_path, record)
    reviewed = SimpleNamespace(schema_version="1.0",
                               allowed_risk_profiles=frozenset({"normal"}))
    live = {"revision": SHA_B,
            "inspect": {"Config": {"Env": ["JASON_RELEASE_MOBILE_APPROVAL_MODE=owner_only_pilot"]}}}
    control = {"schema_version": "1.0", "circuit_breaker": {"state": "closed"},
               "last_known_good": {"manifest": {"revision": SHA_B}}}
    drift = {"schema_version": "1.0", "status": "pass", "problems": []}

    def snapshot(state, filename):
        return control if filename == "production-control-state.json" else drift

    with (
        patch.object(runner, "DEFAULT_STATE", tmp_path),
        patch.object(runner, "MOBILE_APPROVAL_POLICY", policy),
        patch.object(runner, "_read_protected_snapshot", side_effect=snapshot),
        patch.object(runner, "live_runtime", return_value=live),
        patch.object(runner, "live_production_alignment", return_value={}),
        patch.object(runner, "authoritative_auto_promotion_head", return_value=SHA_A),
        patch.object(mobile_consumer, "_install_repo_modules"),
        patch.object(mobile_consumer, "consume_mobile_release_decisions"),
        patch.object(mobile_policy, "read_mobile_release_policy", return_value=reviewed),
        patch.object(containment, "read_release_approval_containment",
                     return_value=SimpleNamespace(active=False)),
    ):
        assert runner.approval_only_while_promotion_held(ROOT, tmp_path)
        offer_path = tmp_path / "mobile-release-offers" / (release_id + ".json")
        first = json.loads(offer_path.read_text())

        changed = json.loads(record_path.read_text())
        changed["release_manifest"]["changed_files"] = ["rebuilt-artifact.py"]
        runner.atomic_json(record_path, changed)

        assert runner.approval_only_while_promotion_held(ROOT, tmp_path)
        second = json.loads(offer_path.read_text())
        assert second["release_id"] == first["release_id"]
        assert second["candidate_sha"] == first["candidate_sha"]
        assert second["live_rollback_sha"] == first["live_rollback_sha"]
        assert second["manifest_sha256"] != first["manifest_sha256"]


def _provider_identity_recovery_ccc_report():
    report = _ccc_test_report()
    report['status'] = 'FAIL'
    for row in report['checks']:
        if row['check_id'] == 'runtime-source-alignment':
            row['status'] = 'NOT_PROVEN'
        elif row['check_id'] == 'systemd-failed-units':
            row['status'] = 'FAIL'
            row['evidence'] = {'failed_units': [
                'jason-openclaw-authority-full-integrity.service loaded failed failed',
                'jason-openclaw-authority-health.service loaded failed failed',
                'jason-production-drift-watchdog.service loaded failed failed',
            ]}
        elif row['check_id'] == 'openclaw-authority-health':
            row['status'] = 'FAIL'
        elif row['check_id'] == 'governed-provider-boundary-canaries':
            row['status'] = 'FAIL'
            row['evidence'] = {
                'expected_canary_count': 8,
                'failures': [{
                    'name': 'autotask',
                    'provider': 'autotask',
                    'status': 'failed',
                    'error_code': 'OPENBAO_AUTH_FAILED',
                    'expected_status': 'denied',
                }],
                'results': [{
                    'name': 'autotask',
                    'provider': 'autotask',
                    'status': 'failed',
                    'error_code': 'OPENBAO_AUTH_FAILED',
                    'expected_status': 'denied',
                }],
            }
    return report


def _provider_identity_recovery_context():
    return {
        'schema_version': '1.0',
        'profile_id': 'provider_identity_and_authority_recovery',
        'candidate_sha': SHA_A,
        'rollback_sha': SHA_B,
        'owner_approval_required': True,
    }


def test_recovery_ccc_preflight_allows_only_exact_provider_identity_signature():
    report = _provider_identity_recovery_ccc_report()
    evidence = runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_B,
        before_mutation=True,
        recovery_context=_provider_identity_recovery_context(),
    )
    assert evidence['status'] == 'FAIL'
    assert evidence['mode'] == 'approved_provider_identity_recovery_preflight'
    assert evidence['recovery_preflight_exception'] is True


def test_recovery_ccc_preflight_allows_healed_provider_with_known_authority_failures():
    report = _provider_identity_recovery_ccc_report()
    canary = next(
        x for x in report['checks']
        if x['check_id'] == 'governed-provider-boundary-canaries'
    )
    canary['status'] = 'PASS'
    canary['evidence'] = {
        'expected_canary_count': 8,
        'failures': [],
        'results': [{'name': 'autotask', 'status': 'denied'}],
    }
    evidence = runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_B,
        before_mutation=True,
        recovery_context=_provider_identity_recovery_context(),
    )
    assert evidence['status'] == 'FAIL'
    assert evidence['mode'] == 'approved_provider_identity_recovery_preflight'
    assert evidence['recovery_preflight_exception'] is True


def test_recovery_ccc_preflight_healed_provider_still_rejects_unrelated_unit():
    import pytest
    report = _provider_identity_recovery_ccc_report()
    canary = next(
        x for x in report['checks']
        if x['check_id'] == 'governed-provider-boundary-canaries'
    )
    canary['status'] = 'PASS'
    canary['evidence'] = {'expected_canary_count': 8, 'failures': [], 'results': []}
    systemd = next(x for x in report['checks'] if x['check_id'] == 'systemd-failed-units')
    systemd['evidence']['failed_units'].append('jason-unrelated.service loaded failed failed')
    with pytest.raises(runner.ReleaseManagerError, match='pre-mutation CCC denied'):
        runner.verify_release_ccc_report(
            report, candidate_sha=SHA_A, runtime_sha=SHA_B,
            before_mutation=True,
            recovery_context=_provider_identity_recovery_context(),
        )


def test_recovery_ccc_preflight_allows_healed_optional_authority_failures():
    report = _provider_identity_recovery_ccc_report()
    for row in report['checks']:
        if row['check_id'] in {'systemd-failed-units', 'openclaw-authority-health'}:
            row['status'] = 'PASS'
            row.pop('evidence', None)
    evidence = runner.verify_release_ccc_report(
        report, candidate_sha=SHA_A, runtime_sha=SHA_B,
        before_mutation=True,
        recovery_context=_provider_identity_recovery_context(),
    )
    assert evidence['status'] == 'FAIL'
    assert evidence['mode'] == 'approved_provider_identity_recovery_preflight'
    assert evidence['recovery_preflight_exception'] is True


def test_recovery_ccc_preflight_exception_fails_closed_on_drift():
    import copy
    import pytest
    cases = []
    wrong_profile = _provider_identity_recovery_context()
    wrong_profile['profile_id'] = 'authority_integrity_timeout'
    cases.append((_provider_identity_recovery_ccc_report(), wrong_profile))

    unrelated = _provider_identity_recovery_ccc_report()
    check = next(x for x in unrelated['checks'] if x['check_id'] == 'systemd-failed-units')
    check['evidence']['failed_units'].append('jason-unrelated.service loaded failed failed')
    cases.append((unrelated, _provider_identity_recovery_context()))

    wrong_error = _provider_identity_recovery_ccc_report()
    canary = next(x for x in wrong_error['checks'] if x['check_id'] == 'governed-provider-boundary-canaries')
    canary['evidence']['failures'][0]['error_code'] = 'DIFFERENT_ERROR'
    canary['evidence']['results'][0]['error_code'] = 'DIFFERENT_ERROR'
    cases.append((wrong_error, _provider_identity_recovery_context()))

    extra = _provider_identity_recovery_ccc_report()
    next(x for x in extra['checks'] if x['check_id'] == 'j900-release-validation')['status'] = 'FAIL'
    cases.append((extra, _provider_identity_recovery_context()))

    for report, context in cases:
        with pytest.raises(runner.ReleaseManagerError, match='pre-mutation CCC denied'):
            runner.verify_release_ccc_report(
                report, candidate_sha=SHA_A, runtime_sha=SHA_B,
                before_mutation=True, recovery_context=context,
            )


def test_recovery_ccc_exception_is_never_valid_post_mutation():
    import pytest
    report = _provider_identity_recovery_ccc_report()
    report['runtime_revision'] = SHA_A
    with pytest.raises(runner.ReleaseManagerError, match='post-mutation CCC'):
        runner.verify_release_ccc_report(
            report, candidate_sha=SHA_A, runtime_sha=SHA_A,
            before_mutation=False,
            recovery_context=_provider_identity_recovery_context(),
        )


def test_eligible_release_record_prefers_latest_valid_retry(tmp_path):
    import release_manager_host_runner as runner
    sha = 'a' * 40
    root = tmp_path / 'state'
    (root / 'records').mkdir(parents=True)
    base = runner.record_id(sha)
    runner.atomic_json(runner.record_path(root, base), {
        'release_id': base, 'state': 'failed',
        'release_candidate': {'candidate_sha': sha},
        'release_manifest': {'candidate_sha': sha},
    })
    for n, state in [(1, 'production_eligible'), (2, 'production_eligible')]:
        rid = f'{base}-retry-{n}'
        runner.atomic_json(runner.record_path(root, rid), {
            'release_id': rid, 'state': state,
            'release_candidate': {'candidate_sha': sha},
            'release_manifest': {'candidate_sha': sha},
        })
    rid, record = runner._eligible_release_record_for_sha(root, sha)
    assert rid == base + '-retry-2'
    assert record['state'] == 'production_eligible'


def test_live_provider_recovery_profile_binds_current_reliability_repair():
    policy = __import__("json").loads(
        (ROOT / "config/open-breaker-recovery-policy.json").read_text()
    )
    profile = next(
        item for item in policy["profiles"]
        if item["id"] == "provider_identity_and_authority_recovery"
    )
    required = set(profile["required_changed_files"])
    assert profile["max_changed_files"] == 40
    assert {
        "implementation/orchestrator/governed_execution_ledger.py",
        "implementation/runtime_service/src/jason_runtime/autonomy_worker_runtime.py",
        "implementation/runtime_service/src/jason_runtime/autonomy_worker_supervisor.py",
        "implementation/runtime_service/src/jason_runtime/composition.py",
        "implementation/runtime_service/src/jason_runtime/teams_message_send.py",
        "tools/engineering_pipeline.py",
        "tools/reconcile_production_host_services.sh",
        "tools/release_manager_host_runner.py",
    }.issubset(required)
    assert not {
        "tools/openbao_identity_lifecycle.py",
        "tools/openbao_identity_lifecycle_worker.py",
        "tools/install_openbao_identity_lifecycle.py",
    } & required


def test_open_breaker_recovery_preflight_requires_live_root_forward_contract():
    control = {
        'circuit_breaker': {
            'state': 'open',
            'source': 'production_drift_watchdog',
            'reason': 'continuous_production_drift_detected',
        }
    }
    drift = {'schema_version': '1.0', 'status': 'drift_detected'}
    with patch.object(
        runner,
        'installed_root_reconciler_supports_open_breaker_forward_recovery',
        return_value=False,
    ):
        assert runner.governed_open_breaker_recovery_context(
            Path('/unused'), Path('/unused'), {},
            require_owner_approval=False, control=control, drift=drift,
        ) is None


def test_live_root_forward_contract_detector_requires_all_reviewed_markers():
    class FakePath:
        def __init__(self, text):
            self.text = text
        def lstat(self):
            class Info:
                st_mode = 0o100755
                st_uid = 0
                st_size = 4096
            return Info()
        def is_symlink(self):
            return False
        def read_text(self, encoding='utf-8'):
            return self.text
    complete = '\n'.join((
        'def _forward_recovery_release_authorized(',
        'PREVIOUS_MIGRATION_FORWARD_DESCENDANT_VERIFIED',
        'authenticated_mobile_teams_owner:relapproval-',
        'provider_identity_and_authority_recovery',
    ))
    with patch.object(runner, 'INSTALLED_ROOT_HOST_RECONCILER', FakePath(complete)):
        assert runner.installed_root_reconciler_supports_open_breaker_forward_recovery() is True
    with patch.object(runner, 'INSTALLED_ROOT_HOST_RECONCILER', FakePath(complete.replace('PREVIOUS_MIGRATION_FORWARD_DESCENDANT_VERIFIED', ''))):
        assert runner.installed_root_reconciler_supports_open_breaker_forward_recovery() is False

def test_legacy_root_stage_a_requires_exact_desired_state_blob_identity():
    record = {
        'release_candidate': {'candidate_sha': SHA_A},
        'rollback_sha': SHA_B,
    }
    identical = b'{"schema_version":"1.0","required_system_units":[]}\n'
    with patch.object(runner.subprocess, 'check_output', side_effect=[identical, identical]) as checked:
        assert runner.legacy_root_reconciler_stage_a_candidate(Path('/repo'), record) is True
    assert checked.call_count == 2

    with patch.object(
        runner.subprocess,
        'check_output',
        side_effect=[identical, identical + b' '],
    ):
        assert runner.legacy_root_reconciler_stage_a_candidate(Path('/repo'), record) is False


def test_legacy_root_stage_a_fails_closed_on_missing_or_invalid_source():
    record = {
        'release_candidate': {'candidate_sha': SHA_A},
        'rollback_sha': SHA_B,
    }
    with patch.object(runner.subprocess, 'check_output', side_effect=runner.subprocess.CalledProcessError(1, ['git'])):
        assert runner.legacy_root_reconciler_stage_a_candidate(Path('/repo'), record) is False
    assert runner.legacy_root_reconciler_stage_a_candidate(Path('/repo'), {}) is False


def test_deploy_defers_before_any_mutation_when_pmv3_worker_active(tmp_path):
    import pytest
    record = {
        "release_id": "release-" + SHA_A[:16],
        "state": "production_eligible",
        "release_candidate": {"candidate_sha": SHA_A},
    }
    lock = object()
    with (
        patch.object(runner, "acquire_production_transaction_lock", return_value=lock),
        patch.object(runner, "release_production_transaction_lock") as release_lock,
        patch.object(
            runner, "require_pmv3_engineering_quiescent",
            side_effect=runner.ReleaseManagerBusy("PMV3 engineering worker is active"),
        ),
        patch.object(runner, "restore_stranded_one_transaction_freeze_under_lock") as restore,
        patch.object(runner, "reconcile_stopped_rollback_retention") as retention,
        patch.object(runner, "_deploy_production_locked") as deploy,
    ):
        with pytest.raises(runner.ReleaseManagerBusy, match="PMV3 engineering worker"):
            runner.deploy_production(ROOT, tmp_path, record)
    restore.assert_not_called()
    retention.assert_not_called()
    deploy.assert_not_called()
    release_lock.assert_called_once_with(lock)


def test_pmv3_quiescence_accepts_inactive_and_rejects_activating():
    import pytest
    with patch.object(
        runner.subprocess, "run",
        return_value=subprocess.CompletedProcess([], 0, stdout="inactive\n"),
    ):
        runner.require_pmv3_engineering_quiescent()
    with patch.object(
        runner.subprocess, "run",
        return_value=subprocess.CompletedProcess([], 0, stdout="activating\n"),
    ):
        with pytest.raises(runner.ReleaseManagerBusy, match="deferred before mutation"):
            runner.require_pmv3_engineering_quiescent()


def test_distinct_owner_unfreeze_preserves_existing_signed_teams_approval(tmp_path):
    """An explicit later unfreeze must not rewrite authenticated Teams provenance."""
    from unittest.mock import patch
    release_id = runner.record_id(SHA_A)
    (tmp_path / "records").mkdir()
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    marker.write_text(
        '{"reason":"owner freeze","remove_only_after":"new explicit exact-SHA owner unfreeze decision",'
        '"schema_version":"1.0","scope":"manual-and-automatic-production-promotions",'
        '"status":"active"}\n'
    )
    marker.chmod(0o600)
    original_source = "authenticated_mobile_teams_owner:relapproval-" + "a" * 32
    record = {
        "release_id": release_id,
        "state": "production_eligible",
        "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {
            "approved": True, "candidate_sha": SHA_A,
            "source": original_source, "recorded_at": "earlier-signed-decision",
        },
        "manual_scope_review": {
            "schema_version": "1.0", "candidate_sha": SHA_A,
            "baseline_sha": SHA_B, "scope_sha256": "d" * 64,
        },
        "history": [],
    }
    runner.atomic_json(tmp_path / "records" / (release_id + ".json"), record)
    with patch.object(runner, "verify_candidate_on_main"), \
         patch.object(runner, "require_current_manual_scope_review"), \
         patch.object(runner, "live_production_alignment"):
        with __import__("pytest").raises(runner.ReleaseManagerError, match="distinct exact-SHA Owner unfreeze"):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
            )
        assert marker.exists()
        with __import__("pytest").raises(runner.ReleaseManagerError, match="current scope and rollback"):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
                explicit_unfreeze_scope_sha256="e" * 64,
                explicit_unfreeze_rollback_sha=SHA_B,
            )
        assert marker.exists()
        with __import__("pytest").raises(runner.ReleaseManagerError, match="current scope and rollback"):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
                explicit_unfreeze_scope_sha256="d" * 64,
                explicit_unfreeze_rollback_sha=SHA_A,
            )
        assert marker.exists()
        receipt = runner.owner_unfreeze_release(
            ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
            explicit_unfreeze_scope_sha256="d" * 64,
            explicit_unfreeze_rollback_sha=SHA_B,
        )
    assert receipt["status"] == "authorized_pending"
    assert receipt["freeze_remains_active"] is True
    assert receipt["restore_freeze_after_transaction"] is True
    assert receipt["owner_approval_source"] == "explicit_owner_instruction"
    assert receipt["prior_release_approval_source"] == original_source
    assert receipt["separate_exact_owner_unfreeze"] is True
    assert receipt["scope_sha256"] == "d" * 64
    assert marker.exists()
    saved = __import__("json").loads((tmp_path / "records" / (release_id + ".json")).read_text())
    assert saved["owner_approval"] == record["owner_approval"]
    assert saved["owner_approval"]["source"] == original_source
    assert saved["manual_scope_review"] == record["manual_scope_review"]


def test_unfreeze_rejects_untrusted_approval_source_even_with_exact_explicit_decision(tmp_path):
    from unittest.mock import patch
    release_id = runner.record_id(SHA_A)
    (tmp_path / "records").mkdir()
    record = {
        "release_id": release_id, "state": "production_eligible", "rollback_sha": SHA_B,
        "release_candidate": {"candidate_sha": SHA_A},
        "owner_approval": {"approved": True, "candidate_sha": SHA_A, "source": "imported_untrusted"},
        "manual_scope_review": {"schema_version": "1.0", "candidate_sha": SHA_A,
                                "baseline_sha": SHA_B, "scope_sha256": "d" * 64},
    }
    runner.atomic_json(tmp_path / "records" / (release_id + ".json"), record)
    with patch.object(runner, "verify_candidate_on_main"):
        with __import__("pytest").raises(runner.ReleaseManagerError, match="source is not trusted"):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
                explicit_unfreeze_scope_sha256="d" * 64,
                explicit_unfreeze_rollback_sha=SHA_B,
            )
    assert not (tmp_path / "owner-explicit-unfreeze-receipts").exists()


def test_distinct_owner_unfreeze_one_transaction_restores_freeze_and_preserves_signed_approval(tmp_path):
    import json
    from unittest.mock import patch
    release_id = runner.record_id(SHA_A)
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    original_raw = (
        '{"schema_version":"1.0","status":"active",'
        '"scope":"manual-and-automatic-production-promotions",'
        '"remove_only_after":"new explicit exact-SHA owner unfreeze decision"}\n'
    ).encode()
    marker.write_bytes(original_raw);marker.chmod(0o600)
    (tmp_path / "records").mkdir()
    signed_source = "authenticated_mobile_teams_owner:relapproval-" + "a" * 32
    record = {
        'release_id': release_id, 'state':'production_eligible',
        'rollback_sha': SHA_B, 'release_candidate':{'candidate_sha':SHA_A},
        'owner_approval':{'approved':True,'candidate_sha':SHA_A,'source':signed_source},
        'manual_scope_review':{'schema_version':'1.0','candidate_sha':SHA_A,
                               'baseline_sha':SHA_B,'scope_sha256':'d'*64},'history':[]}
    runner.atomic_json(tmp_path / 'records' / (release_id+'.json'), record)
    with patch.object(runner,'verify_candidate_on_main'), \
         patch.object(runner,'require_current_manual_scope_review'), \
         patch.object(runner,'live_production_alignment'):
        receipt = runner.owner_unfreeze_release(ROOT,tmp_path,release_id=release_id,
           candidate_sha=SHA_A,explicit_unfreeze_scope_sha256='d'*64,
           explicit_unfreeze_rollback_sha=SHA_B)
    assert marker.read_bytes()==original_raw
    assert receipt['status']=='authorized_pending'
    loaded=json.loads((tmp_path/'records'/(release_id+'.json')).read_text())
    context=runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded)
    assert context is not None
    assert context['authorization']=='explicit_owner_one_transaction_unfreeze'
    assert context['restore_freeze_after_transaction'] is True
    opened=runner.begin_one_transaction_freeze_exception(tmp_path,context)
    assert not marker.exists()
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded) is None
    tx_receipt=json.loads(opened['receipt_path'].read_text())
    assert tx_receipt['authorization']=='explicit_owner_one_transaction_unfreeze'
    assert tx_receipt['explicit_unfreeze_receipt_sha256']==context['explicit_unfreeze_receipt_sha256']
    runner.restore_one_transaction_freeze_exception(tmp_path,opened,release_state='closed')
    assert marker.read_bytes()==original_raw
    tx_receipt=json.loads(opened['receipt_path'].read_text())
    assert tx_receipt['freeze_restored'] is True
    assert tx_receipt['freeze_sha256_after']==tx_receipt['freeze_sha256_before']
    source_receipt=json.loads((tmp_path/'owner-explicit-unfreeze-receipts'/(release_id+'.json')).read_text())
    assert source_receipt['status']=='consumed'
    assert source_receipt['freeze_restored'] is True
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded) is None
    assert json.loads((tmp_path/'records'/(release_id+'.json')).read_text())['owner_approval']==record['owner_approval']


def test_explicit_unfreeze_rejects_stale_or_tampered_receipts_without_mutating_freeze(tmp_path):
    import json
    from unittest.mock import patch
    release_id=runner.record_id(SHA_A)
    (tmp_path/'records').mkdir()
    marker=tmp_path/runner.PRODUCTION_FREEZE_MARKER
    marker.write_text('{"scope":"manual-and-automatic-production-promotions","status":"active",'
                      '"remove_only_after":"new explicit exact-SHA owner unfreeze decision"}\n')
    marker.chmod(0o600)
    record={
      'release_id':release_id,'state':'production_eligible','rollback_sha':SHA_B,
      'release_candidate':{'candidate_sha':SHA_A},
      'owner_approval':{'approved':True,'candidate_sha':SHA_A,
            'source':'authenticated_mobile_teams_owner:relapproval-'+'a'*32},
      'manual_scope_review':{'scope_sha256':'d'*64,'candidate_sha':SHA_A,'baseline_sha':SHA_B},'history':[]}
    runner.atomic_json(tmp_path/'records'/(release_id+'.json'),record)
    with patch.object(runner,'verify_candidate_on_main'), \
         patch.object(runner,'require_current_manual_scope_review'), \
         patch.object(runner,'live_production_alignment'):
      runner.owner_unfreeze_release(ROOT,tmp_path,release_id=release_id,candidate_sha=SHA_A,
          explicit_unfreeze_scope_sha256='d'*64,explicit_unfreeze_rollback_sha=SHA_B)
    receipt_path=tmp_path/'owner-explicit-unfreeze-receipts'/(release_id+'.json')
    valid=receipt_path.read_bytes()
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,record) is not None
    altered=json.loads(valid);altered['scope_sha256']='e'*64
    runner.atomic_json(receipt_path,altered)
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,record) is None
    altered=json.loads(valid);altered['recorded_at']='2020-01-01T00:00:00Z'
    runner.atomic_json(receipt_path,altered)
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,record) is None
    altered=json.loads(valid);altered['status']='consumed'
    runner.atomic_json(receipt_path,altered)
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,record) is None
    receipt_path.unlink()
    receipt_path.symlink_to(marker)
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,record) is None
    assert marker.exists()
    assert not (tmp_path/'owner-unfreeze-receipts').exists()


def test_stranded_explicit_owner_unfreeze_restores_original_freeze(tmp_path):
    import json,hashlib
    marker=tmp_path/runner.PRODUCTION_FREEZE_MARKER
    raw=b'{"schema_version":"1.0","status":"active"}\n'
    backup=tmp_path/runner.PRODUCTION_FREEZE_BACKUP
    backup.write_bytes(raw);backup.chmod(0o600)
    release_id=runner.record_id(SHA_A)
    receipt_path=tmp_path/'owner-unfreeze-receipts'/(release_id+'.json')
    runner.atomic_json(receipt_path,{
     'schema_version':'2.0','authorization':'explicit_owner_one_transaction_unfreeze',
     'release_id':release_id,'status':'unfrozen_active','freeze_restored':False,
     'freeze_mode_before':0o600,'freeze_uid_before':backup.stat().st_uid,
     'freeze_gid_before':backup.stat().st_gid,
     'freeze_sha256_before':hashlib.sha256(raw).hexdigest()})
    with __import__('pytest').raises(runner.ReleaseManagerError,match='restored production freeze'):
       runner.restore_stranded_one_transaction_freeze_under_lock(tmp_path)
    assert marker.read_bytes()==raw
    assert json.loads(receipt_path.read_text())['freeze_restored'] is True


def test_explicit_transaction_rechecks_owner_receipt_before_any_freeze_mutation(tmp_path):
    import json,hashlib
    marker=tmp_path/runner.PRODUCTION_FREEZE_MARKER
    raw=b'{"status":"active","scope":"manual-and-automatic-production-promotions"}\n'
    marker.write_bytes(raw);marker.chmod(0o600)
    release_id=runner.record_id(SHA_A)
    path=tmp_path/'owner-explicit-unfreeze-receipts'/(release_id+'.json')
    original={'status':'authorized_pending','candidate_sha':SHA_A,'rollback_sha':SHA_B,
        'scope_sha256':'d'*64,'freeze_sha256_before':hashlib.sha256(raw).hexdigest()}
    runner.atomic_json(path,original)
    digest='sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()
    context={'authorization':'explicit_owner_one_transaction_unfreeze',
        'release_id':release_id,'candidate_sha':SHA_A,'rollback_sha':SHA_B,'scope_sha256':'d'*64,
        'owner_approval_source':'authenticated_mobile_teams_owner:relapproval-'+'a'*32,
        'recovery_profile_id':'explicit_exact_sha_owner_unfreeze','declaration_sha256':digest,
        'explicit_unfreeze_receipt_sha256':digest}
    original['scope_sha256']='e'*64
    runner.atomic_json(path,original)
    with __import__('pytest').raises(runner.ReleaseManagerError,match='receipt changed'):
        runner.begin_one_transaction_freeze_exception(tmp_path,context)
    assert marker.read_bytes()==raw
    assert not (tmp_path/runner.PRODUCTION_FREEZE_BACKUP).exists()
    assert not (tmp_path/'owner-unfreeze-receipts').exists()


def test_staff_note_source_activation_profile_contract(tmp_path):
    import json
    import pytest
    path = tmp_path / "config" / "aot-staff-internal-note-profile.json"
    path.parent.mkdir()
    assert runner.declared_aot_staff_note_profile(tmp_path) == ""
    path.write_text(json.dumps({"schema_version":"1.0","profile":"off"}))
    assert runner.declared_aot_staff_note_profile(tmp_path) == ""
    path.write_text(json.dumps({"schema_version":"1.0","profile":"internal-note-v1"}))
    assert runner.declared_aot_staff_note_profile(tmp_path) == "internal-note-v1"
    for malformed in ({"schema_version":"1.0","profile":"all-writes"},
                      {"schema_version":"1.0","profile":"internal-note-v1","extra":1}):
        path.write_text(json.dumps(malformed))
        with pytest.raises(runner.ReleaseManagerError, match="declaration invalid"):
            runner.declared_aot_staff_note_profile(tmp_path)
    path.unlink()
    path.symlink_to(tmp_path / "outside")
    with pytest.raises(runner.ReleaseManagerError, match="symlink"):
        runner.declared_aot_staff_note_profile(tmp_path)


def test_staff_note_profile_in_native_preprod_and_source_bound_release_contract(tmp_path,monkeypatch):
    import json,pytest
    from unittest.mock import patch
    path=tmp_path / "config" / "aot-staff-internal-note-profile.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"schema_version":"1.0","profile":"internal-note-v1"}))
    monkeypatch.delenv("JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE",raising=False)
    with (patch.object(runner, "declared_autotask_read_profiles",return_value=None),
          patch.object(runner,"declared_quickbooks_read_profile",return_value=None),
          patch.object(runner,"declared_mobile_release_approval_policy",return_value={"mode":"owner_reviewed"})):
        env=runner.native_deploy_environment(tmp_path,"runtime","mcp",SHA_A)
        assert env["JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE"]=="internal-note-v1"
        assert runner.MUTATION_ENV_OVERRIDES["JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE"]==""
        assert runner.native_deploy_contract_digest({**env,"JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE":""})!=runner.native_deploy_contract_digest(env)
        monkeypatch.setenv("JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE","admin-unreviewed")
        with pytest.raises(runner.ReleaseManagerError,match="immutable source"):
            runner.native_deploy_environment(tmp_path,"runtime","mcp",SHA_A)


def test_issue_2339_consumed_unfreeze_cannot_be_silently_reused(tmp_path):
    """Regression baseline: a failed pre-mutation attempt preserves receipts.

    Future replacement authorization must be recorded as a new independent,
    authenticated attempt. The old consumed receipt is never rewritten.
    """
    import json
    import pytest
    from unittest.mock import patch

    release_id = runner.record_id(SHA_A)
    (tmp_path / "records").mkdir()
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    original = ('{"reason":"owner freeze",'
                '"remove_only_after":"new explicit exact-SHA owner unfreeze decision",'
                '"schema_version":"1.0",'
                '"scope":"manual-and-automatic-production-promotions",'
                '"status":"active"}\n').encode()
    marker.write_bytes(original)
    marker.chmod(0o600)
    source = 'authenticated_mobile_teams_owner:relapproval-' + 'a' * 32
    record = {
        'release_id': release_id,
        'state': 'production_eligible',
        'rollback_sha': SHA_B,
        'release_candidate': {'candidate_sha': SHA_A},
        'owner_approval': {'approved': True, 'candidate_sha': SHA_A,
                           'source': source},
        'manual_scope_review': {'schema_version': '1.0',
                                'candidate_sha': SHA_A,
                                'baseline_sha': SHA_B,
                                'scope_sha256': 'd' * 64},
        'history': [],
    }
    runner.atomic_json(tmp_path / 'records' / (release_id + '.json'), record)
    with patch.object(runner, 'verify_candidate_on_main'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'live_production_alignment'):
        runner.owner_unfreeze_release(
            ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
            explicit_unfreeze_scope_sha256='d' * 64,
            explicit_unfreeze_rollback_sha=SHA_B)
    loaded = json.loads((tmp_path / 'records' / (release_id + '.json')).read_text())
    context = runner.explicit_owner_one_transaction_freeze_context(tmp_path, loaded)
    assert context is not None
    opened = runner.begin_one_transaction_freeze_exception(tmp_path, context)
    # Reproduce the historical pre-mutation failure: release state unchanged.
    runner.restore_one_transaction_freeze_exception(
        tmp_path, opened, release_state='production_eligible')
    assert marker.read_bytes() == original
    previous = tmp_path / 'owner-explicit-unfreeze-receipts' / (release_id + '.json')
    prior_bytes = previous.read_bytes()
    assert json.loads(prior_bytes)['status'] == 'consumed'
    # The new read-only predecessor attestation proves a fresh signed Owner
    # decision could be evaluated later, but creates no executable grant.
    with patch.object(runner, 'live_production_alignment') as verify_live:
        proof = runner.attest_consumed_pre_mutation_unfreeze_for_replacement(
            tmp_path, loaded)
    verify_live.assert_called_once_with(SHA_B)
    assert proof['candidate_sha'] == SHA_A
    assert proof['rollback_sha'] == SHA_B
    assert proof['scope_sha256'] == 'd' * 64
    assert proof['freeze_sha256'] == __import__('hashlib').sha256(original).hexdigest()
    assert proof['predecessor_source_receipt_sha256'].startswith('sha256:')
    assert proof['predecessor_transaction_receipt_sha256'].startswith('sha256:')
    assert previous.read_bytes() == prior_bytes
    # A post-mutation record must never be eligible for same-SHA replacement.
    mutating = dict(loaded, native_pre_mutation_gate={'status': 'pass'})
    with pytest.raises(runner.ReleaseManagerError, match='pre-mutation'):
        runner.attest_consumed_pre_mutation_unfreeze_for_replacement(
            tmp_path, mutating)
    # An altered historical receipt must fail independent predecessor proof.
    tx_doc = json.loads(opened['receipt_path'].read_text())
    tx_doc['freeze_sha256_after'] = '0' * 64
    with patch.object(runner, 'live_production_alignment'):
        runner.atomic_json(opened['receipt_path'], tx_doc)
        with pytest.raises(runner.ReleaseManagerError, match='freeze was not exactly restored'):
            runner.attest_consumed_pre_mutation_unfreeze_for_replacement(
                tmp_path, loaded)
    with patch.object(runner, 'verify_candidate_on_main'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'live_production_alignment'):
        with pytest.raises(runner.ReleaseManagerError, match='not a safely pending'):
            runner.owner_unfreeze_release(
                ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
                explicit_unfreeze_scope_sha256='d' * 64,
                explicit_unfreeze_rollback_sha=SHA_B)
    assert previous.read_bytes() == prior_bytes
    assert marker.read_bytes() == original
    assert runner.explicit_owner_one_transaction_freeze_context(tmp_path, loaded) is None


def _fixture_issue_2339_consumed_release(tmp_path):
    """Private simulated state containing one fully consumed pre-mutation attempt."""
    from unittest.mock import patch
    import json
    release_id = runner.record_id(SHA_A)
    (tmp_path / 'records').mkdir()
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    original = ('{"reason":"owner freeze",'
                '"remove_only_after":"new explicit exact-SHA owner unfreeze decision",'
                '"schema_version":"1.0",'
                '"scope":"manual-and-automatic-production-promotions",'
                '"status":"active"}\n').encode()
    marker.write_bytes(original)
    marker.chmod(0o600)
    manifest = {'candidate_sha': SHA_A, 'rollback_sha': SHA_B,
                'changed_files': ['tools/release_manager_host_runner.py']}
    record = {
        'release_id': release_id, 'state': 'production_eligible',
        'rollback_sha': SHA_B, 'release_candidate': {'candidate_sha': SHA_A},
        'release_manifest': manifest,
        'owner_approval': {'approved': True, 'candidate_sha': SHA_A,
                           'source': 'authenticated_mobile_teams_owner:relapproval-' + 'a'*32},
        'manual_scope_review': {'candidate_sha': SHA_A, 'baseline_sha': SHA_B,
                                'scope_sha256': 'd'*64},
        'preproduction': {'acceptance_passed': True, 'rollback_readiness_passed': True},
        'history': [],
    }
    runner.atomic_json(tmp_path / 'records' / (release_id+'.json'), record)
    with patch.object(runner, 'verify_candidate_on_main'), \
         patch.object(runner, 'require_current_manual_scope_review'), \
         patch.object(runner, 'live_production_alignment'):
        runner.owner_unfreeze_release(ROOT,tmp_path,release_id=release_id,
            candidate_sha=SHA_A,explicit_unfreeze_scope_sha256='d'*64,
            explicit_unfreeze_rollback_sha=SHA_B)
    ctx = runner.explicit_owner_one_transaction_freeze_context(tmp_path, record)
    opened = runner.begin_one_transaction_freeze_exception(tmp_path, ctx)
    runner.restore_one_transaction_freeze_exception(
        tmp_path, opened, release_state='production_eligible')
    source = tmp_path / 'owner-explicit-unfreeze-receipts' / (release_id+'.json')
    transaction = tmp_path / 'owner-unfreeze-receipts' / (release_id+'.json')
    assert json.loads(source.read_text())['status'] == 'consumed'
    return record, marker, original, source, transaction


def test_issue_2339_signed_replacement_has_distinct_one_shot_transaction(tmp_path):
    import hashlib, json, pytest
    from datetime import timedelta
    from unittest.mock import patch
    record, marker, original, source, prior_transaction = _fixture_issue_2339_consumed_release(tmp_path)
    prior_source_bytes = source.read_bytes()
    prior_tx_bytes = prior_transaction.read_bytes()
    with patch.object(runner, 'live_production_alignment'):
        lineage = runner.attest_consumed_pre_mutation_unfreeze_for_replacement(tmp_path, record)
    lineage = {k:(v.removeprefix('sha256:') if k.endswith('_receipt_sha256') else v)
               for k,v in lineage.items()}
    metadata = {
        'replacement_unfreeze_only':True, 'replacement_lineage':lineage,
        'release_id':record['release_id'], 'candidate_sha':SHA_A, 'rollback_sha':SHA_B,
        'manifest_sha256':hashlib.sha256(json.dumps(
            record['release_manifest'], sort_keys=True, separators=(',',':'),
            ensure_ascii=False).encode()).hexdigest(),
    }
    approval_id = 'relapproval-' + 'e'*32
    instant = datetime.now(timezone.utc)
    with patch.object(runner, 'live_production_alignment'), \
         patch.object(runner, 'verify_candidate_on_main'), \
         patch.object(runner, 'require_current_manual_scope_review'):
        grant = runner.record_signed_replacement_unfreeze(
            ROOT,tmp_path, release_id=record['release_id'],candidate_sha=SHA_A,
            approval_id=approval_id,signed_evidence_sha256='f'*64,
            request_metadata=metadata,decided_at=instant,
            expires_at=instant+timedelta(minutes=5))
    assert grant['authorization']=='signed_teams_replacement_unfreeze'
    assert grant['status']=='authorized_pending'
    assert source.read_bytes()==prior_source_bytes
    assert prior_transaction.read_bytes()==prior_tx_bytes
    loaded=runner.load_record(tmp_path,record['release_id'])
    with patch.object(runner,'live_production_alignment'):
        new_ctx=runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded)
    assert new_ctx is not None
    assert new_ctx['replacement_approval_id']==approval_id
    opened=runner.begin_one_transaction_freeze_exception(tmp_path,new_ctx)
    assert not marker.exists()
    assert opened['receipt_path'] != prior_transaction
    assert approval_id in opened['receipt_path'].name
    assert json.loads(prior_transaction.read_text())['freeze_restored'] is True
    runner.restore_one_transaction_freeze_exception(
        tmp_path,opened,release_state='production_eligible')
    assert marker.read_bytes()==original
    assert source.read_bytes()==prior_source_bytes
    assert prior_transaction.read_bytes()==prior_tx_bytes
    new_grant=tmp_path/'owner-replacement-unfreeze-receipts'/(
        record['release_id']+'--'+approval_id+'.json')
    assert json.loads(new_grant.read_text())['status']=='consumed'
    with patch.object(runner,'live_production_alignment'):
        assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded) is None
    with pytest.raises(runner.ReleaseManagerError,match='receipt changed before transaction'):
        runner.begin_one_transaction_freeze_exception(tmp_path,new_ctx)


def test_issue_2339_replacement_crash_restores_freeze_and_consumes_grant(tmp_path):
    import json, hashlib, pytest
    from datetime import timedelta
    from unittest.mock import patch
    record, marker, original, source, prior_transaction = _fixture_issue_2339_consumed_release(tmp_path)
    old_bytes = (source.read_bytes(), prior_transaction.read_bytes())
    with patch.object(runner,'live_production_alignment'):
        proof=runner.attest_consumed_pre_mutation_unfreeze_for_replacement(tmp_path, record)
    lineage={k:(v.removeprefix('sha256:') if k.endswith('_receipt_sha256') else v)
             for k,v in proof.items()}
    metadata={'replacement_unfreeze_only':True,'replacement_lineage':lineage,
              'release_id':record['release_id'],'candidate_sha':SHA_A,'rollback_sha':SHA_B,
              'manifest_sha256':hashlib.sha256(json.dumps(record['release_manifest'],
                  sort_keys=True,separators=(',',':')).encode()).hexdigest()}
    approval_id='relapproval-'+'f'*32
    instant=datetime.now(timezone.utc)
    with patch.object(runner,'live_production_alignment'), \
         patch.object(runner,'verify_candidate_on_main'), \
         patch.object(runner,'require_current_manual_scope_review'):
        runner.record_signed_replacement_unfreeze(ROOT,tmp_path,release_id=record['release_id'],
            candidate_sha=SHA_A,approval_id=approval_id,signed_evidence_sha256='1'*64,
            request_metadata=metadata,decided_at=instant,
            expires_at=instant+timedelta(minutes=5))
    loaded=runner.load_record(tmp_path,record['release_id'])
    with patch.object(runner,'live_production_alignment'):
        ctx=runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded)
    assert ctx
    opened=runner.begin_one_transaction_freeze_exception(tmp_path,ctx)
    assert not marker.exists()
    with pytest.raises(runner.ReleaseManagerError,match='restored production freeze'):
        runner.restore_stranded_one_transaction_freeze_under_lock(tmp_path)
    assert marker.read_bytes()==original
    assert source.read_bytes()==old_bytes[0]
    assert prior_transaction.read_bytes()==old_bytes[1]
    signed=tmp_path/'owner-replacement-unfreeze-receipts'/(
        record['release_id']+'--'+approval_id+'.json')
    assert json.loads(signed.read_text())['status']=='consumed'
    assert json.loads(opened['receipt_path'].read_text())['status']=='stranded_transaction_restored'
    with patch.object(runner,'live_production_alignment'):
        assert runner.explicit_owner_one_transaction_freeze_context(tmp_path,loaded) is None


def _closed_postacceptance_release_fixture(tmp_path):
    import hashlib
    release_id = runner.record_id(SHA_A)
    (tmp_path / 'records').mkdir(parents=True, exist_ok=True)
    freeze_raw = b'{"schema_version":"1.0","status":"active","scope":"manual-and-automatic-production-promotions"}\n'
    marker = tmp_path / runner.PRODUCTION_FREEZE_MARKER
    marker.write_bytes(freeze_raw)
    marker.chmod(0o600)
    backup = tmp_path / runner.PRODUCTION_FREEZE_BACKUP
    backup.write_bytes(freeze_raw)
    backup.chmod(0o600)
    baseline = {
        'complete': True,
        'revision': SHA_B,
        'runtime_image_id': 'sha256:' + '1' * 64,
        'mcp_image_id': 'sha256:' + '2' * 64,
        'mobile_release_approval_mode': 'owner_reviewed',
    }
    record = {
        'release_id': release_id,
        'state': 'closed',
        'rollback_sha': SHA_B,
        'release_candidate': {'candidate_sha': SHA_A},
        'release_manifest': {'candidate_sha': SHA_A, 'rollback_sha': SHA_B},
        'owner_approval': {
            'approved': True,
            'candidate_sha': SHA_A,
            'source': 'authenticated_mobile_teams_owner:relapproval-' + 'a' * 32,
        },
        'manual_scope_review': {
            'schema_version': '1.0',
            'candidate_sha': SHA_A,
            'baseline_sha': SHA_B,
            'scope_sha256': 'd' * 64,
        },
        'last_known_good_manifest': baseline,
        'production': {'live_sha': SHA_A, 'verified_at': '2026-11-05T21:35:46+00:00'},
        'history': [],
    }
    runner.atomic_json(tmp_path / 'records' / (release_id + '.json'), record)
    runner.atomic_json(
        tmp_path / 'owner-explicit-unfreeze-receipts' / (release_id + '.json'),
        {
            'schema_version': '1.0',
            'authorization': 'explicit_exact_sha_owner_unfreeze',
            'status': 'consumed',
            'release_id': release_id,
            'candidate_sha': SHA_A,
            'rollback_sha': SHA_B,
            'scope_sha256': 'd' * 64,
            'freeze_sha256_before': hashlib.sha256(freeze_raw).hexdigest(),
            'freeze_sha256_after': hashlib.sha256(freeze_raw).hexdigest(),
            'freeze_restored': True,
            'standing_authority': False,
        },
    )
    return release_id, record, baseline, marker


def test_postacceptance_rollback_restores_exact_recorded_lkg_in_dependency_order(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    release_id, record, baseline, marker = _closed_postacceptance_release_fixture(tmp_path)
    candidate_tree = tmp_path / 'candidate'
    rollback_tree = tmp_path / 'rollback'
    for tree in (candidate_tree, rollback_tree):
        (tree / 'infrastructure/jason-runtime').mkdir(parents=True)
        (tree / 'infrastructure/jason-mcp').mkdir(parents=True)
    (candidate_tree / 'infrastructure/jason-runtime/production-deploy.sh').write_text('#!/bin/sh\n')
    (candidate_tree / 'infrastructure/jason-mcp/production-deploy.sh').write_text('#!/bin/sh\n')

    calls = []
    lock = SimpleNamespace()
    monkeypatch.setattr(runner, 'acquire_production_transaction_lock', lambda *a, **k: (calls.append('lock'), lock)[1])
    monkeypatch.setattr(runner, 'release_production_transaction_lock', lambda value: calls.append('unlock'))
    monkeypatch.setattr(runner, 'require_pmv3_engineering_quiescent', lambda: calls.append('quiescent'))
    monkeypatch.setattr(runner, 'live_production_alignment', lambda sha: (calls.append('align:' + sha), {'runtime_revision': sha, 'mcp_revision': sha, 'host_revision': sha}))
    monkeypatch.setattr(runner, 'worktree', lambda repo, state, sha: candidate_tree if sha == SHA_A else rollback_tree)
    monkeypatch.setattr(runner, 'remove_worktree', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'declared_quickbooks_read_profile', lambda tree: 'quickbooks-production-read-v1')
    monkeypatch.setattr(runner, 'declared_autotask_read_profile', lambda tree: 'itglue-autotask-entra-dynamic-schema-read-catalog-v13')
    monkeypatch.setattr(runner.worker_enrollment, 'approved_diagnostic_uid', lambda tree: 'worker-uid')
    monkeypatch.setattr(runner, 'open_circuit_breaker', lambda *a, **k: calls.append('breaker:' + str(k.get('rollback_verified'))))
    monkeypatch.setattr(runner, 'pin_exact_rollback_image', lambda surface, manifest: calls.append('pin:' + surface))
    monkeypatch.setattr(runner, 'run', lambda argv, **kw: (calls.append('run:' + Path(argv[0]).parts[-3]), 'DEPLOYMENT=PASS')[1])
    monkeypatch.setattr(runner, 'rollback_surface_is_verified', lambda surface, sha, manifest: (calls.append('verify:' + surface), True)[1])
    monkeypatch.setattr(runner, 'request_host_reconcile', lambda state, sha: (calls.append('host:' + sha), {'success': True})[1])
    monkeypatch.setattr(runner, 'verify_host_reconciliation_evidence', lambda result, sha: calls.append('host-verified:' + sha))
    monkeypatch.setattr(runner, 'install_release_manager_from_current', lambda sha: (calls.append('manager:' + sha), {'source_revision': sha, 'timer_active': True})[1])
    monkeypatch.setattr(runner, 'restore_mobile_release_approval_policy', lambda state, rec: (calls.append('policy'), {'status': 'restored', 'mode': 'owner_reviewed'})[1])
    monkeypatch.setattr(runner, 'wait_live_runtime', lambda: calls.append('runtime-health'))
    verified = dict(baseline, observed_at='2026-11-05T21:40:00+00:00')
    monkeypatch.setattr(runner, 'capture_production_manifest', lambda sha: (calls.append('manifest:' + sha), verified)[1])
    monkeypatch.setattr(runner, 'set_last_known_good', lambda state, manifest, release_id: calls.append('lkg:' + manifest['revision']))

    result = runner.rollback_closed_release(
        ROOT, tmp_path,
        release_id=release_id,
        candidate_sha=SHA_A,
        scope_sha256='d' * 64,
        rollback_sha=SHA_B,
        reason='fleet-wide acceptance exposed only 100 of 436 selected records',
    )

    assert result['status'] == 'rolled_back'
    assert result['rollback_verified'] is True
    assert result['rollback_sha'] == SHA_B
    assert marker.is_file()
    assert calls.index('breaker:False') < calls.index('pin:mcp')
    assert calls.index('verify:mcp') < calls.index('host:' + SHA_B)
    assert calls.index('host-verified:' + SHA_B) < calls.index('manager:' + SHA_B)
    assert calls.index('manager:' + SHA_B) < calls.index('policy')
    assert calls.index('policy') < calls.index('pin:runtime')
    assert calls.index('verify:runtime') < calls.index('align:' + SHA_B)
    assert calls.index('manifest:' + SHA_B) < calls.index('lkg:' + SHA_B)
    assert calls[-2] == 'breaker:True'
    assert calls[-1] == 'unlock'

    saved = json.loads((tmp_path / 'records' / (release_id + '.json')).read_text())
    assert saved['state'] == 'rolled_back'
    assert saved['failure']['rollback_verified'] is True
    receipt = json.loads((tmp_path / 'owner-postacceptance-rollback-receipts' / (release_id + '.json')).read_text())
    assert receipt['status'] == 'consumed'
    assert receipt['standing_authority'] is False
    assert receipt['rollback_verified'] is True


def test_postacceptance_rollback_rejects_wrong_candidate_scope_or_rollback_before_lock(tmp_path, monkeypatch):
    import pytest
    release_id, _record, _baseline, _marker = _closed_postacceptance_release_fixture(tmp_path)
    touched = []
    monkeypatch.setattr(runner, 'acquire_production_transaction_lock', lambda *a, **k: touched.append('lock'))

    cases = (
        (SHA_B, 'd' * 64, SHA_B, 'arguments differ'),
        (SHA_A, 'e' * 64, SHA_B, 'scope differs'),
        (SHA_A, 'd' * 64, SHA_A, 'arguments differ'),
    )
    for candidate, scope, rollback, message in cases:
        with pytest.raises(runner.ReleaseManagerError, match=message):
            runner.rollback_closed_release(
                ROOT, tmp_path, release_id=release_id,
                candidate_sha=candidate, scope_sha256=scope,
                rollback_sha=rollback, reason='acceptance failed',
            )
    assert touched == []
    assert not (tmp_path / 'owner-postacceptance-rollback-receipts').exists()


def test_postacceptance_rollback_requires_consumed_exact_unfreeze_and_restored_freeze(tmp_path, monkeypatch):
    import json, pytest
    release_id, _record, _baseline, marker = _closed_postacceptance_release_fixture(tmp_path)
    touched = []
    monkeypatch.setattr(runner, 'acquire_production_transaction_lock', lambda *a, **k: touched.append('lock'))
    receipt_path = tmp_path / 'owner-explicit-unfreeze-receipts' / (release_id + '.json')

    receipt = json.loads(receipt_path.read_text())
    receipt['status'] = 'authorized_pending'
    runner.atomic_json(receipt_path, receipt)
    with pytest.raises(runner.ReleaseManagerError, match='does not authorize'):
        runner.rollback_closed_release(
            ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
            scope_sha256='d' * 64, rollback_sha=SHA_B, reason='acceptance failed')

    receipt['status'] = 'consumed'
    runner.atomic_json(receipt_path, receipt)
    marker.unlink()
    with pytest.raises((runner.ReleaseManagerError, FileNotFoundError), match='freeze'):
        runner.rollback_closed_release(
            ROOT, tmp_path, release_id=release_id, candidate_sha=SHA_A,
            scope_sha256='d' * 64, rollback_sha=SHA_B, reason='acceptance failed')
    assert touched == []


def test_postacceptance_rollback_failure_restores_freeze_and_fails_receipt(tmp_path, monkeypatch):
    import json, pytest
    from types import SimpleNamespace

    release_id, _record, _baseline, marker = _closed_postacceptance_release_fixture(tmp_path)
    original = marker.read_bytes()
    candidate_tree = tmp_path / 'candidate-fail'
    rollback_tree = tmp_path / 'rollback-fail'
    for tree in (candidate_tree, rollback_tree):
        (tree / 'infrastructure/jason-runtime').mkdir(parents=True)
        (tree / 'infrastructure/jason-mcp').mkdir(parents=True)
    (candidate_tree / 'infrastructure/jason-runtime/production-deploy.sh').write_text('#!/bin/sh\n')
    (candidate_tree / 'infrastructure/jason-mcp/production-deploy.sh').write_text('#!/bin/sh\n')

    monkeypatch.setattr(runner, 'acquire_production_transaction_lock', lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(runner, 'release_production_transaction_lock', lambda value: None)
    monkeypatch.setattr(runner, 'require_pmv3_engineering_quiescent', lambda: None)
    monkeypatch.setattr(runner, 'live_production_alignment', lambda sha: {'runtime_revision': sha})
    monkeypatch.setattr(runner, 'worktree', lambda repo, state, sha: candidate_tree if sha == SHA_A else rollback_tree)
    monkeypatch.setattr(runner, 'remove_worktree', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'declared_quickbooks_read_profile', lambda tree: 'quickbooks-production-read-v1')
    monkeypatch.setattr(runner, 'declared_autotask_read_profile', lambda tree: 'itglue-autotask-entra-dynamic-schema-read-catalog-v13')
    monkeypatch.setattr(runner.worker_enrollment, 'approved_diagnostic_uid', lambda tree: 'worker-uid')
    monkeypatch.setattr(runner, 'open_circuit_breaker', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'pin_exact_rollback_image', lambda surface, manifest: None)
    monkeypatch.setattr(runner, 'run', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('simulated rollback helper failure')))

    with pytest.raises(RuntimeError, match='simulated rollback helper failure'):
        runner.rollback_closed_release(
            ROOT, tmp_path, release_id=release_id,
            candidate_sha=SHA_A, scope_sha256='d' * 64,
            rollback_sha=SHA_B, reason='acceptance failed',
        )

    assert marker.read_bytes() == original
    receipt = json.loads((tmp_path / 'owner-postacceptance-rollback-receipts' / (release_id + '.json')).read_text())
    assert receipt['status'] == 'failed'
    assert receipt['freeze_restored'] is True
    assert receipt['freeze_sha256_before'] == receipt['freeze_sha256_after']
    assert receipt['standing_authority'] is False



def test_v31_owner_release_mode_is_not_treated_as_legacy_teams_pilot():
    import pytest
    from types import SimpleNamespace
    assert runner._reviewed_mobile_release_mode(
        SimpleNamespace(schema_version="3.1")
    ) == "owner_reviewed"
    assert runner._reviewed_mobile_release_mode(
        SimpleNamespace(schema_version="4.1")
    ) == "admin_approver_separated"
    with pytest.raises(runner.ReleaseManagerError):
        runner._reviewed_mobile_release_mode(SimpleNamespace(schema_version="9.0"))


def test_retired_mode_exact_mcp_decision_required_before_mutation(tmp_path, monkeypatch):
    import json
    import pytest
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from kernel import signed_owner_release_v2 as owner
    from jason_mcp.release_approval_request import queue_release_approval_request
    from jason_mcp import release_approval_request as issuer
    policy="9"*64
    sha,rollback,scope="a"*40,"b"*40,"c"*64
    rid=runner.record_id(sha)
    record={"state":"production_eligible","release_id":rid,
            "release_candidate":{"candidate_sha":sha},"rollback_sha":rollback,
            "manual_scope_review":{"candidate_sha":sha,"baseline_sha":rollback,"scope_sha256":scope},
            "release_manifest":{"candidate_sha":sha,"rollback_sha":rollback},
            "owner_approval":{"approved":False}}
    path=tmp_path/"records"/(rid+".json")
    path.parent.mkdir()
    path.write_text(json.dumps(record))
    signer=Ed25519PrivateKey.generate()
    monkeypatch.setattr(owner,"read_retired_release_policy",lambda:policy)
    monkeypatch.setattr(owner,"read_normal_deployment_freeze",lambda:False)
    monkeypatch.setattr(owner,"read_normal_release_approval_channel",lambda:"legacy_oauth_owner")
    # The issuer imported this native reader directly; mock both bindings.
    monkeypatch.setattr(issuer,"read_normal_release_approval_channel",lambda:"legacy_oauth_owner")
    monkeypatch.setattr(issuer,"read_retired_release_policy",lambda:policy)
    monkeypatch.setattr(owner,"read_pinned_root_owner_public_key",lambda _:signer.public_key())
    receipt=queue_release_approval_request(
        state_root=tmp_path,release_id=rid,candidate_sha=sha,
        approved_by=owner.OWNER_PRINCIPAL,organization_id="aot",
        verified_token_claims={"tid":owner.TID,"oid":owner.OWNER_OID},service_signer=signer)
    pending=tmp_path/"owner-approval-requests"/(rid+".json")
    processed=tmp_path/"owner-approval-requests-processed"/(rid+".json")
    processed.parent.mkdir()
    pending.rename(processed)
    record["owner_approval"]={"approved":True,"candidate_sha":sha,
        "source":"authenticated_signed_mcp_owner:"+receipt["signed_owner_proof"]["payload"]["approval_id"]}
    runner.require_retired_mode_approval(tmp_path,record)
    # No historical MCP signature is valid once the same Root setting
    # requires a signed Teams Owner decision.
    monkeypatch.setattr(owner,"read_normal_release_approval_channel",lambda:"signed_teams_owner_only")
    with pytest.raises(runner.ReleaseManagerError,match="Root-verified signed Teams"):
        runner.require_retired_mode_approval(tmp_path,record)
    monkeypatch.setattr(owner,"read_normal_release_approval_channel",lambda:"legacy_oauth_owner")
    record["owner_approval"]["source"]="explicit_owner_instruction"
    with pytest.raises(runner.ReleaseManagerError,match="fresh exact Owner"):
        runner.require_retired_mode_approval(tmp_path,record)
    monkeypatch.setattr(owner,"read_retired_release_policy",lambda:None)
    with pytest.raises(runner.ReleaseManagerError,match="root-attested retirement"):
        runner.require_retired_mode_approval(tmp_path,record)


def test_retired_policy_never_restores_legacy_freeze(tmp_path,monkeypatch):
    import json
    import pytest
    from kernel import signed_owner_release_v2 as signed_owner_release
    folder=tmp_path/"owner-unfreeze-receipts"
    folder.mkdir()
    p=folder/("release-"+"a"*16+".json")
    p.write_text(json.dumps({"schema_version":"2.0",
        "authorization":"authenticated_signed_mcp_owner_one_transaction_unfreeze",
        "freeze_restored":False,"status":"unfrozen_active"}))
    monkeypatch.setattr(signed_owner_release,"read_retired_release_policy",lambda:"9"*64)
    with pytest.raises(runner.ReleaseManagerError,match="unfinished legacy freeze"):
        runner.restore_stranded_one_transaction_freeze_under_lock(tmp_path)
    assert not (tmp_path/"production-deployment-freeze").exists()
    assert json.loads(p.read_text())["freeze_restored"] is False


def test_live_normal_owner_verifier_uses_only_native_pinned_module(tmp_path, monkeypatch):
    from types import SimpleNamespace
    sentinel = SimpleNamespace()
    monkeypatch.setattr(runner, "DEFAULT_STATE", tmp_path / "live")
    monkeypatch.setattr(runner, "_load_native_normal_owner_proof", lambda: sentinel)
    assert runner._normal_owner_proof(tmp_path / "live") is sentinel
    monkeypatch.setattr(runner, "CONTROLLER_SOURCE",
                        Path("/home/al/.local/lib/jason/release_manager_host_runner.py"))
    assert runner._normal_owner_proof(tmp_path / "fixture") is sentinel


def test_native_normal_owner_verifier_pin_matches_reviewed_source():
    from hashlib import sha256
    root = Path(runner.__file__).resolve().parents[1]
    source = root / "implementation/kernel/signed_owner_release_v2.py"
    assert sha256(source.read_bytes()).hexdigest() == runner.NATIVE_NORMAL_OWNER_PROOF_SHA256


def test_retired_mode_legacy_approval_timer_idles_without_whole_host_gate(monkeypatch):
    import pytest
    from types import SimpleNamespace
    monkeypatch.setattr(runner, "_normal_owner_proof", lambda _: SimpleNamespace(
        read_retired_release_policy=lambda: "a"*64))
    monkeypatch.setattr(runner, "approval_only_production_transaction_gate",
                        lambda *_: pytest.fail("legacy gate invoked"))
    assert runner.approval_only_while_promotion_held(
        runner.DEFAULT_STATE, runner.DEFAULT_STATE) is False
