import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import dnsfilter_boot_controller_measurement as candidate


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "sbin").mkdir(mode=0o700)
        self.target = self.root / "sbin" / "controller"
        self.target.write_bytes(b"fixture controller")
        self.target.chmod(0o750)
        self.root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)

    def tearDown(self):
        os.close(self.root_fd)
        self.temp.cleanup()

    def measure(self):
        return candidate._measure_from_directory(
            self.root_fd, ("sbin", "controller"), uid=os.getuid(),
            gid=os.getgid(), target_mode=0o750)

    def test_valid_file_digest(self):
        result = self.measure()
        self.assertEqual(result["sha256"], hashlib.sha256(b"fixture controller").hexdigest())
        self.assertEqual(result["size"], len(b"fixture controller"))

    def test_rejects_symlink_and_hardlink(self):
        self.target.unlink()
        self.target.symlink_to("/etc/passwd")
        with self.assertRaises(candidate.InspectionDenied): self.measure()
        self.target.unlink()
        other = self.root / "other"
        other.write_bytes(b"fixture")
        other.chmod(0o750)
        os.link(other, self.target)
        with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_writable_directory_and_wrong_file_mode(self):
        (self.root / "sbin").chmod(0o777)
        with self.assertRaises(candidate.InspectionDenied): self.measure()
        (self.root / "sbin").chmod(0o700)
        self.target.chmod(0o777)
        with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_symlink_directory(self):
        self.target.unlink()
        (self.root / "sbin").rmdir()
        (self.root / "sbin").symlink_to("/usr/sbin", target_is_directory=True)
        with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_empty_or_oversized_file(self):
        self.target.write_bytes(b"")
        with self.assertRaises(candidate.InspectionDenied): self.measure()
        self.target.write_bytes(b"x" * (candidate._MAX_BYTES + 1))
        with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_changed_during_read(self):
        original = os.read
        changed = False
        def read(fd, count):
            nonlocal changed
            value = original(fd, count)
            if not changed:
                changed = True
                self.target.write_bytes(b"changed fixture length")
            return value
        with patch.object(candidate.os, "read", read):
            with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_parent_replacement_during_read(self):
        original = os.read
        changed = False
        def read(fd, count):
            nonlocal changed
            value = original(fd, count)
            if not changed:
                changed = True
                (self.root / "sbin").rename(self.root / "old-sbin")
                (self.root / "sbin").mkdir(mode=0o700)
            return value
        with patch.object(candidate.os, "read", read):
            with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_rejects_mutation_after_initial_path_check(self):
        original = os.stat
        changed = False
        def stat_wrapper(path, *args, **kwargs):
            nonlocal changed
            result = original(path, *args, **kwargs)
            if path == "controller" and kwargs.get("dir_fd") is not None and not changed:
                changed = True
                self.target.write_bytes(b"changed controller")
            return result
        with patch.object(candidate.os, "stat", stat_wrapper):
            with self.assertRaises(candidate.InspectionDenied): self.measure()

    def test_public_entry_fails_closed_for_nonroot(self):
        with patch.object(candidate.os, "geteuid", return_value=1000):
            with self.assertRaises(candidate.InspectionDenied):
                candidate.inspect_boot_controller()


if __name__ == "__main__": unittest.main()
