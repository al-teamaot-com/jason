"""Offline tests for the opt-in engineering budget; no provider calls."""
import json
import sys
import time
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from jason_runtime.configured_reasoning import (
    CodexSubscriptionClient, ConfiguredReasoningClient, WeeklyAllowanceReservation,
    _codex_allowance_readback, compose_engineering_reasoner,
)
from jason_runtime.support_repair_reasoning import (
    ReasoningDeferred, SupportRepairReasoningMaintenance, _request_id,
)


class WeeklyReasoningBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "config.json"
        self.now = 1000
        self.local, self.subscription, self.api = Mock(), Mock(), Mock()
        self.subscription.complete.return_value = {"ok": True}
        self.local.complete.return_value = {"ok": True}
        self.evidence = WeeklyAllowanceReservation(
            observed_at=1000, weekly_resets_at=5000, short_resets_at=2000,
            autonomous_committed_bps=3000, weekly_committed_bps=9000,
            short_committed_bps=10000, daily_resets_at=3000, daily_autonomous_committed_bps=428, request_weekly_bps=100,
            request_short_bps=100, included_only=True,
        )
        self.reserve = Mock(return_value=self.evidence)
        self.settings = {"enabled": True, "backend": "codex_subscription", "retry_seconds": 60,
                         "weekly_budget": {"autonomous_percent": 30,
                                           "emergency_reserve_percent": 10}}
        self.write_config()

    def write_config(self):
        self.path.write_text(json.dumps(self.settings))

    def route(self, reserve=True):
        return ConfiguredReasoningClient(
            self.path, self.root / "pause",
            {"local": self.local, "codex_subscription": self.subscription,
             "openai_api": self.api}, now=lambda: self.now,
            reserve_subscription=self.reserve if reserve else None,
        )

    def test_exact_limit_authorizes_one_reserved_request_and_audits(self):
        route = self.route()
        self.assertEqual(route.complete(system="fixture"), {"ok": True})
        self.reserve.assert_called_once_with(
            self.subscription, {"system": "fixture"}, {**self.settings["weekly_budget"], "daily_autonomous_bps": 428})
        self.subscription.complete.assert_called_once_with(system="fixture")
        self.assertEqual(route.completion_evidence()["weekly_allowance"]["weekly_committed_bps"], 9000)
        self.api.complete.assert_not_called()

    def test_daily_boundary_reset_and_configuration(self):
        route = self.route()
        self.assertEqual(route.complete(), {"ok": True})
        self.reserve.return_value = replace(self.evidence, daily_autonomous_committed_bps=429)
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.settings["weekly_budget"]["daily_autonomous_bps"] = 500
        self.write_config()
        self.assertEqual(route.complete(), {"ok": True})
        self.reserve.return_value = replace(self.evidence, daily_resets_at=self.now)
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.assertEqual(self.subscription.complete.call_count, 2)

    def test_unbudgeted_subscription_and_paid_api_are_denied(self):
        for backend in ("codex_subscription", "openai_api"):
            self.settings.pop("weekly_budget", None)
            self.settings["backend"] = backend
            self.write_config()
            with self.assertRaises(ReasoningDeferred):
                self.route().complete()
        self.reserve.assert_not_called()
        self.subscription.complete.assert_not_called()
        self.api.complete.assert_not_called()

    def test_missing_reservation_blocks_without_provider_call(self):
        route = self.route(reserve=False)
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.assertIsNone(route.completion_evidence())
        self.subscription.complete.assert_not_called()
        self.api.complete.assert_not_called()

    def test_missing_protection_and_each_limit_denies_before_dispatch(self):
        cases = [
            {"included_only": False}, {"included_only": 1},
            {"autonomous_committed_bps": 3001}, {"weekly_committed_bps": 9001},
            {"short_committed_bps": 10001}, {"observed_at": 939},
            {"observed_at": 1001}, {"weekly_resets_at": 1000},
            {"weekly_resets_at": self.now + 7 * 86400 + 1},
            {"short_resets_at": self.now + 5 * 3600 + 1},
            {"daily_resets_at": self.now + 86400 + 1},
            {"short_resets_at": 1000}, {"request_weekly_bps": 0},
            {"request_short_bps": 0}, {"request_weekly_bps": True},
            {"request_short_bps": 10001}, {"weekly_committed_bps": 2999},
            {"autonomous_committed_bps": 3000.0}, {"request_weekly_bps": 3001},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.reserve.return_value = replace(self.evidence, **case)
                route = self.route()
                with self.assertRaises(ReasoningDeferred):
                    route.complete()
                self.assertIsNone(route.completion_evidence())
        self.subscription.complete.assert_not_called()
        self.api.complete.assert_not_called()

    def test_unavailable_reserver_and_untrusted_mapping_deny(self):
        route = self.route()
        self.reserve.side_effect = OSError("offline")
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.reserve.side_effect = None
        self.reserve.return_value = {"included_only": True}
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.subscription.complete.assert_not_called()

    def test_config_cannot_raise_ceiling_lower_reserve_or_select_paid_api(self):
        cases = [(31, 10, "codex_subscription"), (30, 9, "codex_subscription"),
                 (True, 10, "codex_subscription"), (30, 71, "codex_subscription"),
                 (30, 10, "openai_api"), (30.0, 10, "codex_subscription")]
        for cap, reserve, backend in cases:
            with self.subTest(cap=cap, reserve=reserve, backend=backend):
                self.settings["weekly_budget"] = {"autonomous_percent": cap,
                                                   "emergency_reserve_percent": reserve}
                self.settings["backend"] = backend
                self.write_config()
                with self.assertRaises(ReasoningDeferred):
                    self.route().complete()
        self.reserve.assert_not_called()
        self.subscription.complete.assert_not_called()
        self.api.complete.assert_not_called()

    def test_local_work_continues_without_subscription_evidence(self):
        self.settings["backend"] = "local"
        self.write_config()
        route = self.route(reserve=False)
        self.assertEqual(route.complete(), {"ok": True})
        self.local.complete.assert_called_once()
        self.subscription.complete.assert_not_called()
        self.assertNotIn("weekly_allowance", route.completion_evidence())

    def test_budget_changes_reload_and_clear_previous_completion(self):
        route = self.route()
        route.complete()
        self.settings["weekly_budget"]["autonomous_percent"] = 29
        self.write_config()
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.subscription.complete.assert_called_once()
        self.assertIsNone(route.completion_evidence())

    def test_fresh_reservation_required_per_attempt_even_after_success(self):
        route = self.route()
        route.complete()
        self.reserve.return_value = replace(self.evidence, autonomous_committed_bps=3001)
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.assertEqual(self.reserve.call_count, 2)
        self.subscription.complete.assert_called_once()

    def test_existing_worker_preserves_pending_work_then_resumes(self):
        spool = self.root / "spool"
        request = {"kind": "search_plan", "support_item": "SUPPORT-OPS-999",
                   "title": "Fixture", "evidence": "Observed failure",
                   "acceptance": "Regression passes", "context": {}}
        request["request_id"] = _request_id(request)
        requests = spool / "reasoning" / "requests"
        requests.mkdir(parents=True)
        filename = request["request_id"] + ".json"
        (requests / filename).write_text(json.dumps(request))
        response = spool / "reasoning" / "responses" / filename
        route = self.route()
        self.reserve.return_value = replace(self.evidence, autonomous_committed_bps=3001)
        self.subscription.complete.return_value = {
            "diagnosis": "fixture", "search_terms": ["fixture"], "blocked_reason": None}
        worker = SupportRepairReasoningMaintenance(
            structured_client=route, spool=spool, interval_seconds=1,
            now=lambda: datetime.fromtimestamp(self.now, tz=timezone.utc))
        self.assertFalse(worker.tick())
        self.assertFalse(response.exists())
        self.subscription.complete.assert_not_called()
        self.now += 1
        self.reserve.return_value = self.evidence
        self.assertTrue(worker.tick())
        receipt = json.loads(response.read_text())
        self.assertEqual(receipt["status"], "succeeded", receipt)
        self.assertEqual(receipt["reasoning_route"]["weekly_allowance"]["autonomous_committed_bps"], 3000)
        self.assertFalse(worker.tick())
        self.subscription.complete.assert_called_once()

    def test_composition_default_unprovisioned_does_not_dispatch(self):
        route = compose_engineering_reasoner(
            self.local, spool=self.root,
            environment={"JASON_ENGINEERING_REASONING_CONFIG": str(self.path)})
        with self.assertRaises(ReasoningDeferred):
            route.complete()
        self.local.complete.assert_not_called()


class CodexAllowanceReadTests(unittest.TestCase):
    def snapshot(self, now=1000):
        return {"rateLimits": {"limitId": "codex",
                "primary": {"usedPercent": 20, "windowDurationMins": 300,
                            "resetsAt": now + 120},
                "secondary": {"usedPercent": 35, "windowDurationMins": 10080,
                              "resetsAt": now + 3600},
                "credits": {"hasCredits": False, "unlimited": False}}}

    def test_provider_read_is_diagnostic_not_reservation(self):
        result = self.snapshot()
        result["rateLimitsByLimitId"] = {"codex": result["rateLimits"]}
        read = _codex_allowance_readback(result, now=1000)
        self.assertEqual(read["weekly_used_percent"], 35)
        self.assertEqual(read["short_used_percent"], 20)
        self.assertEqual(read["workspace_credit_status"], "none_reported")
        self.assertIs(read["dispatch_authorized"], False)
        result["rateLimits"]["credits"] = None
        self.assertEqual(_codex_allowance_readback(result, now=1000)["workspace_credit_status"], "unknown")
        result["rateLimits"]["credits"] = {"hasCredits": True, "unlimited": False}
        self.assertEqual(_codex_allowance_readback(result, now=1000)["workspace_credit_status"], "available")

    def test_windows_identified_by_duration_not_position(self):
        result = self.snapshot()
        bucket = result["rateLimits"]
        bucket["primary"], bucket["secondary"] = bucket["secondary"], bucket["primary"]
        bucket["rateLimitReachedType"] = "workspaceMemberUsageLimitReached"
        read = _codex_allowance_readback(result, now=1000)
        self.assertEqual(read["weekly_used_percent"], 35)
        self.assertTrue(read["provider_limit_reached"])
        self.assertFalse(read["dispatch_authorized"])

    def test_ambiguous_missing_or_expired_windows_defer(self):
        for key, value in (("windowDurationMins", 300), ("usedPercent", True),
                           ("usedPercent", 101), ("resetsAt", 1000),
                           ("resetsAt", 1000 + 10080 * 60 + 1)):
            with self.subTest(key=key, value=value):
                result = self.snapshot()
                result["rateLimits"]["secondary"][key] = value
                with self.assertRaises(ReasoningDeferred):
                    _codex_allowance_readback(result, now=1000)
        result = self.snapshot()
        result["rateLimitsByLimitId"] = {"codex": {}}
        with self.assertRaises(ReasoningDeferred):
            _codex_allowance_readback(result, now=1000)

    def run_fixture(self, account_type="chatgpt", bad_result=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "method-log.json"
            exe = root / "codex"
            auth = root / "auth"
            auth.mkdir()
            snapshot = self.snapshot(int(time.time()))
            if bad_result:
                del snapshot["rateLimits"]["secondary"]
            script = f"""
import json, os, sys
from pathlib import Path
assert sys.argv[1:4] == ["app-server", "--listen", "stdio://"]
assert "OPENAI_API_KEY" not in os.environ
assert os.environ["CODEX_HOME"] == {str(auth)!r}
log = Path({str(log)!r})
expected = ["initialize", "initialized", "account/read", "account/rateLimits/read"]
seen = []
for line in sys.stdin:
    m = json.loads(line)
    method = m["method"]
    assert method == expected[len(seen)]
    seen.append(method)
    log.write_text(json.dumps(seen))
    if method == "initialized":
        continue
    if method == "account/read":
        assert m["params"] == {{"refreshToken": False}}
        result = {{"account": {{"type": {account_type!r}, "email": "not-for-output"}}}}
    elif method == "account/rateLimits/read":
        result = {snapshot!r}
    else:
        result = {{}}
    print(json.dumps({{"id": m["id"], "result": result}}), flush=True)
"""
            exe.write_text("#!" + sys.executable + "\n" + script)
            exe.chmod(0o700)
            client = CodexSubscriptionClient(
                executable=exe, auth_home=auth, scratch=root, timeout_seconds=10)
            if account_type != "chatgpt" or bad_result:
                with self.assertRaises(ReasoningDeferred):
                    client.read_allowance()
                result = None
            else:
                result = client.read_allowance()
            return result, json.loads(log.read_text())

    def test_real_subprocess_sends_only_read_methods(self):
        result, seen = self.run_fixture()
        self.assertEqual(seen, ["initialize", "initialized", "account/read", "account/rateLimits/read"])
        self.assertEqual(result["weekly_used_percent"], 35)
        self.assertFalse(result["dispatch_authorized"])
        self.assertNotIn("email", result)

    def test_non_subscription_account_stops_before_quota_read(self):
        result, seen = self.run_fixture(account_type="apiKey")
        self.assertIsNone(result)
        self.assertEqual(seen, ["initialize", "initialized", "account/read"])

    def test_bad_provider_result_does_not_authorize(self):
        result, seen = self.run_fixture(bad_result=True)
        self.assertIsNone(result)
        self.assertEqual(seen[-1], "account/rateLimits/read")


if __name__ == "__main__":
    unittest.main()
