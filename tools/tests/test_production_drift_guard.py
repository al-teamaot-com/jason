import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "production_drift_guard.py"
SPEC = importlib.util.spec_from_file_location("production_drift_guard", MODULE_PATH)
guard = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = guard
SPEC.loader.exec_module(guard)


def config():
    return {
        "forbidden_execution_prefixes": ["/home/al/projects/jason", "/home/al/jason-worktrees/", "/tmp/"],
        "required_containers": ["jason-runtime", "jason-mcp-pilot"],
        "allowed_running_containers": ["jason-runtime", "jason-mcp-pilot"],
        "required_system_units": ["jason-core.service"],
        "allowed_system_units": [],
        "required_user_units": ["jason-release-manager.timer"],
        "allowed_user_units": ["jason-release-manager.service"],
        "rollback_container_prefixes": ["jason-runtime-rollback-"],
        "max_stopped_rollback_containers": 20,
    }


class ProductionDriftGuardTests(unittest.TestCase):
    def _synthetic_system_failure(self, *, failed, allowed=(), required=(), forbidden_unit=None):
        policy = config()
        policy["allowed_system_units"] = list(allowed)
        policy["required_system_units"] += list(required)
        system_units = {"jason-core.service"} | set(failed)
        user_units = {"jason-release-manager.timer", "jason-release-manager.service"}

        def properties(unit, user):
            if unit == forbidden_unit:
                return {"ExecStart": "/tmp/untrusted.py", "WorkingDirectory": "/tmp"}
            return {"ExecStart": "/opt/jason/current/tool.py",
                    "WorkingDirectory": "/opt/jason/current"}

        with (
            patch.object(guard, "unit_names", side_effect=[system_units, user_units]),
            patch.object(guard, "active_state",
                         side_effect=lambda unit, user: "failed" if unit in failed else "active"),
            patch.object(guard, "unit_properties", side_effect=properties),
            patch.object(guard, "running_containers",
                         return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            return guard.evaluate(policy)

    def test_declared_optional_sql_full_scan_failure_is_nonblocking_advisory(self):
        scan = "jason-openclaw-authority-full-integrity.service"
        result = self._synthetic_system_failure(failed={scan}, allowed={scan})
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["advisories"], [{
            "kind": "independent_optional_system_unit_failed",
            "unit": scan, "state": "failed",
        }])

    def test_required_or_undeclared_full_scan_failure_is_still_drift(self):
        scan = "jason-openclaw-authority-full-integrity.service"
        required = self._synthetic_system_failure(failed={scan}, required={scan})
        undeclared = self._synthetic_system_failure(failed={scan})
        self.assertEqual(required["status"], "drift_detected")
        self.assertEqual(undeclared["status"], "drift_detected")
        self.assertIn("required_system_unit_not_active", {
            item["kind"] for item in required["problems"]
        })
        self.assertIn("undeclared_installed_system_unit", {
            item["kind"] for item in undeclared["problems"]
        })

    def test_declared_optional_documentation_failure_is_visible_advisory(self):
        docs = "jason-documentation-reconciliation.service"
        result = self._synthetic_system_failure(failed={docs}, allowed={docs})
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["advisories"], [{
            "kind": "independent_optional_system_unit_failed", "unit": docs, "state": "failed"
        }])

    def test_optional_grafana_assurance_failure_is_visible_not_blocking(self):
        assurance = "jason-grafana-assurance.service"
        result = self._synthetic_system_failure(
            failed={assurance}, allowed={assurance})
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["advisories"], [{
            "kind": "independent_optional_system_unit_failed",
            "unit": assurance, "state": "failed",
        }])

    def test_other_known_optional_observers_are_nonblocking(self):
        # These are explicitly allowed, non-required reporting/health probes,
        # not safety-critical release workers. Their failed result is visible.
        for name in (
            "jason-grafana-assurance-exporter.service",
            "jason-grafana-assurance.timer",
            "jason-isolated-provider-health.service",
            "jason-isolated-provider-health.timer",
            "jason-provider-health-canary.service",
        ):
            with self.subTest(name=name):
                result=self._synthetic_system_failure(
                    failed={name},allowed={name})
                self.assertEqual(result["status"],"pass")
                self.assertEqual(result["problems"],[])
                self.assertEqual(result["advisories"],[{
                    "kind":"independent_optional_system_unit_failed",
                    "unit":name,"state":"failed",
                }])

    def test_critical_release_and_security_services_never_become_advisories(self):
        # Allowed is not equivalent to optional: the explicit static
        # observer allowlist must never catch core authority/release services.
        for name in (
            "jason-openclaw-authority-health.service",
            "jason-production-drift-watchdog.service",
            "jason-release-control-transition.service",
            "jason-runtime.service",
            "jason-openbao-backup.service",
        ):
            with self.subTest(name=name):
                result=self._synthetic_system_failure(
                    failed={name},allowed={name})
                self.assertEqual(result["status"],"drift_detected")
                self.assertEqual(result["advisories"],[])
                self.assertTrue(any(problem["kind"]=="failed_system_unit"
                                    and problem["unit"]==name
                                    for problem in result["problems"]))

    def test_grafana_assurance_still_blocks_if_undeclared_or_required(self):
        assurance = "jason-grafana-assurance.service"
        undeclared = self._synthetic_system_failure(failed={assurance})
        required = self._synthetic_system_failure(
            failed={assurance}, required={assurance})
        self.assertEqual(undeclared["status"], "drift_detected")
        self.assertEqual(required["status"], "drift_detected")
        self.assertEqual(undeclared["advisories"], [])
        self.assertEqual(required["advisories"], [])
        self.assertIn("undeclared_installed_system_unit",
                      {p["kind"] for p in undeclared["problems"]})
        self.assertIn("required_system_unit_not_active",
                      {p["kind"] for p in required["problems"]})

    def test_grafana_assurance_warning_cannot_hide_real_health_failure(self):
        assurance = "jason-grafana-assurance.service"
        health = "jason-openclaw-authority-health.service"
        result = self._synthetic_system_failure(
            failed={assurance, health}, allowed={assurance, health})
        self.assertEqual(result["status"], "drift_detected")
        self.assertEqual(len(result["advisories"]), 1)
        self.assertEqual(result["advisories"][0]["unit"], assurance)
        self.assertTrue(any(p["kind"] == "failed_system_unit"
                            and p["unit"] == health
                            for p in result["problems"]))

    def test_grafana_assurance_forbidden_path_still_blocks(self):
        assurance = "jason-grafana-assurance.service"
        result = self._synthetic_system_failure(
            failed={assurance}, allowed={assurance},
            forbidden_unit=assurance)
        self.assertEqual(result["status"], "drift_detected")
        self.assertEqual(len(result["advisories"]), 1)
        self.assertTrue(any(p["kind"] == "forbidden_execution_path"
                            and p["unit"] == assurance
                            for p in result["problems"]))

    def test_undeclared_documentation_failure_is_still_production_drift(self):
        docs = "jason-documentation-reconciliation.service"
        result = self._synthetic_system_failure(failed={docs})
        self.assertEqual(result["status"], "drift_detected")
        self.assertEqual(result["advisories"], [])
        self.assertEqual({p["kind"] for p in result["problems"]}, {
            "failed_system_unit", "undeclared_installed_system_unit"
        })

    def test_required_documentation_failure_is_still_production_drift(self):
        docs = "jason-documentation-reconciliation.service"
        result = self._synthetic_system_failure(failed={docs}, required={docs})
        self.assertEqual(result["status"], "drift_detected")
        self.assertEqual(result["advisories"], [])
        self.assertEqual({p["kind"] for p in result["problems"]}, {
            "failed_system_unit", "required_system_unit_not_active"
        })

    def test_other_allowed_unit_failure_is_still_critical(self):
        health = "jason-openclaw-authority-health.service"
        result = self._synthetic_system_failure(failed={health}, allowed={health})
        self.assertEqual(result["status"], "drift_detected")
        self.assertTrue(any(p["kind"] == "failed_system_unit" and p["unit"] == health
                            for p in result["problems"]))

    def test_documentation_advisory_cannot_hide_required_core_failure(self):
        docs = "jason-documentation-reconciliation.service"
        result = self._synthetic_system_failure(
            failed={docs, "jason-core.service"}, allowed={docs})
        self.assertEqual(result["status"], "drift_detected")
        self.assertEqual(len(result["advisories"]), 1)
        self.assertTrue(any(p["kind"] == "required_system_unit_not_active"
                            and p["unit"] == "jason-core.service"
                            for p in result["problems"]))

    def test_documentation_advisory_cannot_hide_forbidden_execution_path(self):
        docs = "jason-documentation-reconciliation.service"
        result = self._synthetic_system_failure(
            failed={docs}, allowed={docs}, forbidden_unit=docs)
        self.assertEqual(result["status"], "drift_detected")
        self.assertTrue(any(p["kind"] == "forbidden_execution_path"
                            and p["unit"] == docs for p in result["problems"]))

    def test_root_user_systemd_queries_switch_to_al_context(self):
        outputs = [
            "jason-release-manager.timer loaded active waiting\n",
            "jason-release-manager.timer enabled enabled\n",
        ]
        with (
            patch.object(guard.os, "geteuid", return_value=0),
            patch.object(guard, "run", side_effect=outputs) as run_call,
        ):
            names = guard.unit_names(user=True)
        self.assertIn("jason-release-manager.timer", names)
        self.assertEqual(run_call.call_count, 2)
        for call in run_call.call_args_list:
            args = call.args[0]
            self.assertEqual(args[:4], ["runuser", "-u", "al", "--"])
            self.assertIn("systemctl", args)
            self.assertIn("--user", args)
            self.assertIsNone(call.kwargs.get("env"))

    def test_nonroot_user_systemd_queries_use_user_bus_environment(self):
        with (
            patch.object(guard.os, "geteuid", return_value=1000),
            patch.object(guard, "run", return_value="active") as run_call,
        ):
            state = guard.active_state("jason-release-manager.timer", user=True)
        self.assertEqual(state, "active")
        args = run_call.call_args.args[0]
        self.assertEqual(args[:2], ["systemctl", "--user"])
        env = run_call.call_args.kwargs["env"]
        self.assertEqual(env["HOME"], "/home/al")
        self.assertEqual(env["XDG_RUNTIME_DIR"], "/run/user/1000")

    def test_clean_declared_state_passes(self):
        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", return_value={"ExecStart": "/opt/jason/current/tool.py", "WorkingDirectory": "/opt/jason/current"}),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            result = guard.evaluate(config())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["problems"], [])

    def test_forbidden_developer_path_fails_closed(self):
        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", side_effect=lambda unit, user: {
                "ExecStart": "/usr/bin/python3 /home/al/projects/jason/tool.py" if unit == "jason-release-manager.service" else "/opt/jason/current/tool.py",
                "WorkingDirectory": "/home/al/projects/jason" if unit == "jason-release-manager.service" else "/opt/jason/current",
            }),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            result = guard.evaluate(config())
        self.assertEqual(result["status"], "drift_detected")
        self.assertTrue(any(p["kind"] == "forbidden_execution_path" for p in result["problems"]))

    def test_undeclared_running_container_fails_closed(self):
        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", return_value={"ExecStart": "/opt/jason/current/tool.py", "WorkingDirectory": "/opt/jason/current"}),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot", "jason-rogue"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            result = guard.evaluate(config())
        self.assertTrue(any(p["kind"] == "undeclared_running_container" and p["container"] == "jason-rogue" for p in result["problems"]))

    def test_undeclared_active_unit_fails_closed(self):
        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service", "jason-rogue.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", return_value={"ExecStart": "/opt/jason/current/tool.py", "WorkingDirectory": "/opt/jason/current"}),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            result = guard.evaluate(config())
        self.assertTrue(any(p["kind"] == "undeclared_installed_system_unit" and p["unit"] == "jason-rogue.service" for p in result["problems"]))

    def test_failed_allowlisted_user_unit_still_fails_closed(self):
        def state(unit, user):
            if user and unit == "jason-release-manager.service":
                return "failed"
            return "active"

        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", side_effect=state),
            patch.object(guard, "unit_properties", return_value={"ExecStart": "/opt/jason/current/tool.py", "WorkingDirectory": "/opt/jason/current"}),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            result = guard.evaluate(config())
        self.assertTrue(any(p["kind"] == "failed_user_unit" and p["unit"] == "jason-release-manager.service" for p in result["problems"]))

    def test_breaker_recovery_pair_is_exact_optional_allowlist_not_blanket_exception(self):
        policy = json.loads(
            (ROOT / "config" / "production-desired-state.json").read_text(encoding="utf-8")
        )
        pair = {
            "jason-release-breaker-recovery.service",
            "jason-release-breaker-recovery.timer",
        }
        self.assertTrue(pair.issubset(set(policy["allowed_user_units"])))
        self.assertFalse(pair.intersection(policy["required_user_units"]))
        self.assertEqual(len(policy["allowed_user_units"]),
                         len(set(policy["allowed_user_units"])))

        system_units = set(policy["required_system_units"]) | set(policy["allowed_system_units"])
        core_user_units = (
            set(policy["required_user_units"]) | set(policy["allowed_user_units"])
        ) - pair
        for installed in (set(), pair):
            for unreviewed in (set(), {"jason-unreviewed-worker.timer"}):
                with self.subTest(installed=sorted(installed),
                                  unreviewed=sorted(unreviewed)):
                    with (
                        patch.object(guard, "unit_names",
                                     side_effect=[system_units,
                                                  core_user_units | installed | unreviewed]),
                        patch.object(guard, "active_state", return_value="active"),
                        patch.object(guard, "unit_properties", return_value={
                            "ExecStart": "/opt/jason/current/tools/approved.py",
                            "WorkingDirectory": "/opt/jason/current",
                        }),
                        patch.object(guard, "running_containers",
                                     return_value=set(policy["required_containers"])),
                        patch.object(guard, "stopped_rollback_containers", return_value=[]),
                    ):
                        result = guard.evaluate(policy)
                    unexpected = {item["unit"] for item in result["problems"]
                                  if item["kind"] == "undeclared_installed_user_unit"}
                    self.assertEqual(unexpected, unreviewed)
                    self.assertEqual(result["status"],
                                     "drift_detected" if unreviewed else "pass")
                    self.assertFalse(unexpected.intersection(pair))

        with (
            patch.object(guard, "unit_names",
                         side_effect=[system_units, core_user_units | pair]),
            patch.object(guard, "active_state",
                         side_effect=lambda unit, user:
                             "failed" if unit == "jason-release-breaker-recovery.timer"
                             else "active"),
            patch.object(guard, "unit_properties", return_value={
                "ExecStart": "/opt/jason/current/tools/approved.py",
                "WorkingDirectory": "/opt/jason/current",
            }),
            patch.object(guard, "running_containers",
                         return_value=set(policy["required_containers"])),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            failed = guard.evaluate(policy)
        self.assertEqual(failed["status"], "drift_detected")
        self.assertIn("failed_user_unit",
                      {problem["kind"] for problem in failed["problems"]})

    def test_openclaw_recovery_bridge_is_allowed_without_global_user_unit_exemption(self):
        policy = json.loads(
            (ROOT / "config" / "production-desired-state.json").read_text(encoding="utf-8")
        )
        bridge_units = {
            "jason-openclaw-recovery-source-bridge.service",
            "jason-openclaw-recovery-source-bridge.timer",
        }
        self.assertTrue(bridge_units.issubset(set(policy["allowed_user_units"])))
        self.assertFalse(bridge_units.intersection(policy["required_user_units"]))

        system_units = set(policy["required_system_units"]) | set(policy["allowed_system_units"])
        user_units = (
            set(policy["required_user_units"])
            | set(policy["allowed_user_units"])
            | {"jason-unreviewed-worker.service"}
        )
        with (
            patch.object(guard, "unit_names", side_effect=[system_units, user_units]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", return_value={
                "ExecStart": "/opt/jason/current/tools/approved.py",
                "WorkingDirectory": "/opt/jason/current",
            }),
            patch.object(guard, "running_containers", return_value=set(policy["required_containers"])),
            patch.object(guard, "stopped_rollback_containers", return_value=[]),
        ):
            report = guard.evaluate(policy)
        self.assertEqual(report["status"], "drift_detected")
        unexpected = {
            item["unit"]
            for item in report["problems"]
            if item["kind"] == "undeclared_installed_user_unit"
        }
        self.assertEqual(unexpected, {"jason-unreviewed-worker.service"})
        self.assertFalse(unexpected.intersection(bridge_units))

    def test_rollback_retention_excess_fails_closed(self):
        with (
            patch.object(guard, "unit_names", side_effect=[{"jason-core.service"}, {"jason-release-manager.timer", "jason-release-manager.service"}]),
            patch.object(guard, "active_state", return_value="active"),
            patch.object(guard, "unit_properties", return_value={"ExecStart": "/opt/jason/current/tool.py", "WorkingDirectory": "/opt/jason/current"}),
            patch.object(guard, "running_containers", return_value={"jason-runtime", "jason-mcp-pilot"}),
            patch.object(guard, "stopped_rollback_containers", return_value=[f"jason-runtime-rollback-{i}" for i in range(21)]),
        ):
            result = guard.evaluate(config())
        self.assertTrue(any(p["kind"] == "rollback_container_retention_exceeded" for p in result["problems"]))


if __name__ == "__main__":
    unittest.main()


def test_failed_optional_full_integrity_scan_is_advisory_not_release_drift():
    from tools import production_drift_guard as g
    assert "jason-openclaw-authority-full-integrity.service" in g.INDEPENDENT_OPTIONAL_OBSERVERS
    assert "jason-runtime.service" not in g.INDEPENDENT_OPTIONAL_OBSERVERS
