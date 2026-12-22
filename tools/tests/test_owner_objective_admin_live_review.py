"""Negative tests for the read-only fixed host review runner; no live authority."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import owner_objective_admin_live_review as live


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
