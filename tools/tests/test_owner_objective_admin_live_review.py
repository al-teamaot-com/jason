"""Negative tests for the read-only fixed host review runner; no live authority."""
from pathlib import Path
from dataclasses import replace
import json
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import owner_objective_admin_live_review as live
from test_owner_objective_admin_admission_contract import sample_scope


def fixture_map(files):
    return live.digest(live.canonical(live.file_map(files)))


class LiveReviewTests(unittest.TestCase):
    def test_ci_reference_is_protected_main_and_closure_review_is_separate(self):
        self.assertEqual(live.REVIEW, live.SOURCE)
        self.assertNotEqual(live.CLOSURE_REVIEW, live.SOURCE)

    def test_observer_uses_fixed_system_path_for_native_runuser(self):
        with patch.object(live, "project_observer", return_value={}), \
             patch.object(live, "root_directory"), \
             patch.object(live, "verify_tree"), \
             patch.object(live.tempfile, "TemporaryDirectory",
                          return_value=tempfile.TemporaryDirectory()), \
             patch.object(live.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(PermissionError, "INDEPENDENT_NATIVE_OBSERVATION"):
                live.observe(None)
            self.assertEqual(run.call_args.kwargs["env"], {
                "PATH": "/usr/bin:/bin:/usr/sbin", "HOME": "/root", "LANG": "C.UTF-8"})

    def test_exact_administrative_review_digest_matches_transaction_scope(self):
        owner = b"fixture-owner-policy"
        evidence = {"protected_files": {}, "native": {}, "gates": {}}
        sample = replace(sample_scope(), owner_policy_sha256=live.digest(owner),
                         protected_observation_sha256=live.digest(live.canonical(evidence)))
        cfg = {"tenant_id": sample.tenant, "owner_oid": sample.owner_oid}
        with patch.multiple(live, BASE=json.loads(sample.before_pins)["source_sha"],
                            SOURCE=sample.source_sha, REVIEW=sample.reviewed_sha,
                            BOOT_HASH=sample.bootstrap_sha256,
                            BEFORE_HASH=live.digest(sample.before_pins),
                            OBSERVER_MAP=sample.observer_map_sha256,
                            FINAL_MAP=sample.final_map_sha256):
            args = dict(before_pins=sample.before_pins, after_pins=sample.after_pins,
                        owner_raw=owner, cfg=cfg, evidence=evidence)
            self.assertEqual(live.administrative_scope_fingerprint(**args), sample.fingerprint)
            for change in ({"owner_raw": b"changed"}, {"cfg": dict(cfg, owner_oid="other")},
                           {"evidence": dict(evidence, gates={"different": True})}):
                self.assertNotEqual(live.administrative_scope_fingerprint(**dict(args, **change)),
                                    sample.fingerprint)
            # Native successor supports catalogue extensions; this specific
            # administrative migration does not grant any new actions.
            altered = json.loads(sample.after_pins)
            altered["admitted_actions"].append("foreign")
            with self.assertRaisesRegex(PermissionError, "EXACT_UNCHANGED_ACTIONS"):
                live.administrative_scope_fingerprint(**dict(
                    args, after_pins=live.canonical(altered)))
            with self.assertRaisesRegex(PermissionError, "EXACT_ADMIN_SCOPE"):
                live.administrative_scope_fingerprint(**dict(
                    args, before_pins=sample.before_pins.replace(b'"retained"', b'"changed"'),
                    after_pins=sample.after_pins.replace(b'"retained"', b'"changed"')))

    def test_existing_executor_admission_and_directory_custody_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            generations = Path(directory) / "generations"
            generations.mkdir(mode=0o755)
            generations.chmod(0o755)
            p = SimpleNamespace(EXECUTOR_UNIT=Path("/fixture/executor.service"))
            successor = SimpleNamespace(GENERATIONS=generations)
            unit = (f"ReadWritePaths={generations}\n"
                    f"ExecStart=/usr/bin/python3 -I -B {live.ROOT / live.ENTRY}\n"
                    "ProtectSystem=strict\nRestart=on-failure\n").encode()
            install = SimpleNamespace(read=lambda *args: unit, root_dir=lambda *args: None)
            self.assertEqual(live.verify_executor_custody(p, successor, install), live.digest(unit))
            for broken in (unit.replace(b"ProtectSystem=strict", b"ProtectSystem=false"),
                           unit.replace(b"Restart=on-failure", b"Restart=always"),
                           unit.replace(b"/usr/bin/python3", b"/tmp/python3"),
                           unit + f"ReadWritePaths={generations}\n".encode()):
                install.read = lambda *args, broken=broken: broken
                with self.assertRaisesRegex(PermissionError, "SERVICE_ADMISSION_REQUIRED"):
                    live.verify_executor_custody(p, successor, install)
            install.read = lambda *args: unit
            generations.chmod(0o777)
            with self.assertRaisesRegex(PermissionError, "DIRECTORY_REQUIRED"):
                live.verify_executor_custody(p, successor, install)

    def test_map_cannot_substitute_a_byte(self):
        files = {"tools/a.py": b"one", "implementation/b.py": b"two"}
        pin = fixture_map(files)
        live.require_map(files, pin, 2)
        for bad in (
            dict(files, **{"tools/a.py": b"changed"}),
            {**files, "tools/c.py": b"three"},
            {"tools/a.py": b"one"},
        ):
            with self.assertRaisesRegex(PermissionError, "INDEPENDENT_CLOSURE"):
                live.require_map(bad, pin, 2)

    def test_invalid_path_denied_even_with_matching_hash(self):
        for name in ("../tools/a.py", "tools/../a.py", "/tools/a.py",
                     "tools/a.txt", "other/a.py", "tools//a.py"):
            with self.subTest(name=name):
                files = {name: b"valid"}
                with self.assertRaisesRegex(PermissionError, "PATH"):
                    live.require_map(files, fixture_map(files), 1)

    def test_observer_never_imports_bytes_if_projector_pin_changed(self):
        class Git:
            @staticmethod
            def git(*args):
                return b"raise AssertionError('should not execute')"
        with self.assertRaisesRegex(PermissionError, "PROJECTOR_CHANGED"):
            live.project_observer(Git)

    def test_foreign_or_symlinked_observer_closure(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(live, "root_directory", lambda path: None), \
             patch.object(live, "read_root", lambda path, mode: path.read_bytes()):
            tmp = Path(directory)
            (tmp / "tools").mkdir()
            path = tmp / "tools/a.py"
            path.write_bytes(b"one")
            files = {"tools/a.py": b"one"}
            pins, pin = live.file_map(files), fixture_map(files)
            live.verify_tree(tmp, pins, pin, 1)
            (tmp / "other.py").write_bytes(b"foreign")
            with self.assertRaisesRegex(PermissionError, "FOREIGN_CLOSURE"):
                live.verify_tree(tmp, pins, pin, 1)
            (tmp / "other.py").unlink()
            path.unlink()
            path.symlink_to("/etc/passwd")
            with self.assertRaisesRegex(PermissionError, "FOREIGN_SYMLINK"):
                live.verify_tree(tmp, pins, pin, 1)

    def test_changed_before_selector_no_import_or_observation(self):
        with patch.object(live, "read_root", lambda path, mode: b"foreign"):
            with self.assertRaisesRegex(PermissionError, "EXACT_ORIGINAL_PINS"):
                live.check_original()

    def test_cli_does_not_accept_install_or_recovery_mode(self):
        for argument in ("apply", "recover", "/some/caller/input"):
            r = subprocess.run(["python3", "-I", "-B", str(Path(live.__file__)), argument],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("NO_ARGUMENTS", r.stderr)
            self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
