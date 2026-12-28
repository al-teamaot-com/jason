"""Synthetic metadata-only tests; no runtime, network or privilege."""
import copy
import unittest
from datetime import datetime, timezone, timedelta

from tools import owner_objective_root_runtime_remount as c


class RuntimeRemountContractTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.rev = "a"*40
        self.manifest = "b"*64
        self.control = {"last_known_good": {"manifest": {
            "revision": self.rev, "runtime_revision": self.rev,
            "mcp_revision": self.rev, "complete": True}},
            "circuit_breaker": {"state": "open", "source": "production_drift_watchdog",
               "reason": "continuous_production_drift_detected",
               "opened_at": self.now.isoformat(),
               "problem_count": 1, "problem_kinds": ["failed_user_unit"]}}
        self.drift = {"status": "drift_detected", "problems": [dict(c.PROBLEM)],
                      "observed_at": self.now.isoformat()}
        identity = {"id": "c"*64, "image": "sha256:"+"d"*64,
                    "config_sha256": "e"*64, "started_at": "old"}
        self.before = {"protected": self.protected(), "runtime": identity,
                       "peers": {n: copy.deepcopy(identity) for n in c.PEERS},
                       "host_inode": [1, 2, 3, 4, 5], "mounted_inode": [1, 3, 3, 4, 5]}
        self.after = copy.deepcopy(self.before)
        self.after["runtime"]["started_at"] = "new"
        self.after["mounted_inode"] = list(self.before["host_inode"])

    def protected(self):
        return c.protected_state(self.control, self.drift, rollback_sha=self.rev,
                                 manifest_sha256=self.manifest, now=self.now)

    def test_exact_recovery(self):
        self.assertTrue(c.verify_after(self.before, self.after))

    def test_additional_drift_denied(self):
        self.drift["problems"].append({"kind": "unexpected"})
        with self.assertRaises(PermissionError):
            self.protected()

    def test_other_failed_unit_denied(self):
        self.drift["problems"][0]["unit"] = "other.service"
        with self.assertRaises(PermissionError):
            self.protected()

    def test_closed_breaker_denied(self):
        self.control["circuit_breaker"]["state"] = "closed"
        with self.assertRaises(PermissionError):
            self.protected()

    def test_release_failure_breaker_denied(self):
        self.control["circuit_breaker"]["source"] = "failed_release"
        with self.assertRaises(PermissionError):
            self.protected()

    def test_wrong_source_denied(self):
        self.control["last_known_good"]["manifest"]["runtime_revision"] = "b"*40
        with self.assertRaises(PermissionError):
            self.protected()

    def test_stale_drift_denied(self):
        self.drift["observed_at"] = (self.now-timedelta(seconds=121)).isoformat()
        with self.assertRaises(PermissionError):
            self.protected()

    def test_future_drift_denied(self):
        self.drift["observed_at"] = (self.now+timedelta(seconds=1)).isoformat()
        with self.assertRaises(PermissionError):
            self.protected()

    def test_mount_already_current_denied(self):
        self.before["mounted_inode"] = list(self.before["host_inode"])
        with self.assertRaises(PermissionError):
            c.verify_before(self.before)

    def test_in_place_modified_inode_not_stale_mount(self):
        self.before["mounted_inode"] = list(self.before["host_inode"])
        self.before["mounted_inode"][2] += 1
        with self.assertRaises(PermissionError):
            c.verify_before(self.before)

    def test_runtime_replaced_denied(self):
        self.after["runtime"]["id"] = "f"*64
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_image_changed_denied(self):
        self.after["runtime"]["image"] = "sha256:"+"f"*64
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_config_changed_denied(self):
        self.after["runtime"]["config_sha256"] = "f"*64
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_mount_not_restored_denied(self):
        self.after["mounted_inode"] = list(self.before["mounted_inode"])
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_source_changed_denied(self):
        self.after["host_inode"][2] += 1
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_peer_restart_denied(self):
        self.after["peers"][c.PEERS[0]]["started_at"] = "new"
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_no_restart_denied(self):
        self.after["runtime"]["started_at"] = "old"
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_different_incident_denied(self):
        self.after["protected"]["opened_at"] = "different"
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)

    def test_breaker_mutation_denied(self):
        self.after["protected"]["state"] = "closed"
        with self.assertRaises(PermissionError):
            c.verify_after(self.before, self.after)


if __name__ == "__main__":
    unittest.main()
