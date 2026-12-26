import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import optimization_probe as probe
import resource_watchdog as watchdog


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.base = probe.load_policy()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'policy.json'
        self.patch = patch.object(probe, 'POLICY_PATH', self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def write(self, value):
        self.path.write_text(json.dumps(value))

    def test_missing_malformed_and_unexpected_fields_fail_closed(self):
        with self.assertRaises(RuntimeError): probe.load_policy()
        self.path.write_text('{')
        with self.assertRaises(RuntimeError): probe.load_policy()
        for change in ({'schema_version':'2.0'}, {'extra':1}, {'gate_available_mib':True}):
            with self.subTest(change=change):
                value = dict(self.base, **change); self.write(value)
                with self.assertRaises(RuntimeError): probe.load_policy()

    def test_lower_safety_envelope_and_short_baseline_are_rejected(self):
        for change in ({'gate_available_mib':3499}, {'gate_swap_free_mib':4089},
                       {'runtime_swap_floor_mib':4089}, {'max_swap_drop_mib':17},
                       {'baseline_samples':59}, {'sample_interval_ms':500},
                       {'sample_interval_ms':1001}):
            with self.subTest(change=change):
                value = dict(self.base, **change); self.write(value)
                with self.assertRaises(RuntimeError): probe.load_policy()

    def test_changed_valid_policy_changes_effective_threshold_without_restart(self):
        self.write(self.base)
        current=(13000, 4100, 1, 2, 0)
        self.assertTrue(watchdog.precheck(current, current))
        stricter=dict(self.base, baseline_available_mib=14000)
        self.write(stricter)
        self.assertFalse(watchdog.precheck(current, current))
        self.write(self.base)
        self.assertTrue(watchdog.precheck(current, current))

    def test_watchdog_aborts_if_policy_disappears(self):
        self.write(self.base)
        self.path.unlink()
        aborted=[]
        with self.assertRaises(RuntimeError):
            watchdog.watch((13000,4100,1,2,0), threading.Event(), lambda:aborted.append(True), self.base)
        self.assertEqual(aborted, [True])

    def test_policy_change_during_baseline_or_run_fails_closed(self):
        self.write(self.base)
        changed=dict(self.base, baseline_available_mib=14000)
        current=(15000, 4120, 1, 2, 0)
        with patch.object(watchdog, 'sample', return_value=current), \
             patch.object(watchdog.time, 'sleep', side_effect=lambda _:self.write(changed)):
            with self.assertRaisesRegex(RuntimeError, 'changed during baseline'):
                watchdog.baseline()
        aborted=[]
        with self.assertRaisesRegex(RuntimeError, 'changed during run'):
            watchdog.watch(current, threading.Event(), lambda:aborted.append(True), self.base)
        self.assertEqual(aborted, [True])
        with self.assertRaisesRegex(RuntimeError, 'changed during run'):
            probe.gate(self.base)

    def test_pressure_and_swap_failures_remain_independent(self):
        self.write(self.base)
        baseline=(13000, 4120, 1, 2, 0)
        self.assertTrue(watchdog.precheck(baseline, baseline))
        self.assertTrue(watchdog.safe(baseline, baseline))
        for current in ((3499,4120,1,2,0), (13000,4103,1,2,0),
                        (13000,4120,1,3,0), (13000,4120,1,2,.01)):
            with self.subTest(current=current):
                self.assertFalse(watchdog.safe(baseline, current))
        self.assertFalse(watchdog.precheck(baseline, (13000,4120,2,2,0)))


if __name__ == '__main__': unittest.main()
