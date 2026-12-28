import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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


class LifecycleMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.identity = self.root / "identity"
        self.identity.mkdir(mode=0o700)
        for name in ("role-id", "secret-id"):
            path = self.identity / name
            path.write_bytes(b"synthetic credential")
            path.chmod(0o600)
        self.root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)

    def tearDown(self):
        os.close(self.root_fd)
        self.temp.cleanup()

    def inspect(self):
        return candidate._inspect_lifecycle_metadata_from_directory(
            self.root_fd, ("identity",), uid=os.getuid(), gid=os.getgid())

    def test_checks_metadata_without_opening_or_reading_credential_files(self):
        original_open = candidate.os.open
        def restricted_open(path, *args, **kwargs):
            if path in ("role-id", "secret-id"):
                raise AssertionError("credential file was opened")
            return original_open(path, *args, **kwargs)
        with patch.object(candidate.os, "open", restricted_open), patch.object(candidate.os, "read", side_effect=AssertionError("credential content was read")):
            self.assertEqual(self.inspect(), {"identity_files_protected": True})

    def test_rejects_missing_symlink_hardlink_and_permissive_files(self):
        secret = self.identity / "secret-id"
        secret.unlink()
        with self.assertRaises(candidate.InspectionDenied): self.inspect()
        secret.symlink_to(self.identity / "role-id")
        with self.assertRaises(candidate.InspectionDenied): self.inspect()
        secret.unlink()
        os.link(self.identity / "role-id", secret)
        with self.assertRaises(candidate.InspectionDenied): self.inspect()
        secret.unlink()
        secret.write_bytes(b"synthetic")
        secret.chmod(0o644)
        with self.assertRaises(candidate.InspectionDenied): self.inspect()

    def test_rejects_directory_replacement_during_inspection(self):
        original = candidate.os.stat
        replaced = False
        def swapping_stat(path, *args, **kwargs):
            nonlocal replaced
            result = original(path, *args, **kwargs)
            if path == "secret-id" and not replaced:
                replaced = True
                self.identity.rename(self.root / "old")
                self.identity.mkdir(mode=0o700)
            return result
        with patch.object(candidate.os, "stat", swapping_stat):
            with self.assertRaises(candidate.InspectionDenied): self.inspect()

    def test_rejects_parent_not_owned_by_trusted_identity(self):
        original = candidate.os.fstat
        root = original(self.root_fd)
        def untrusted_parent(fd):
            st = original(fd)
            if (st.st_dev, st.st_ino) != (root.st_dev, root.st_ino):
                return st
            names = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
            values = {name: getattr(st, name) for name in names}
            values["st_uid"] = os.getuid() + 1
            return SimpleNamespace(**values)
        with patch.object(candidate.os, "fstat", untrusted_parent):
            with self.assertRaisesRegex(candidate.InspectionDenied, "untrusted identity directory"):
                self.inspect()

    def test_metadata_only_result_does_not_distinguish_substituted_identity(self):
        first = self.inspect()
        self.identity.rename(self.root / "first")
        self.identity.mkdir(mode=0o700)
        for name in ("role-id", "secret-id"):
            path = self.identity / name
            path.write_bytes(b"different synthetic identity")
            path.chmod(0o600)
        second = self.inspect()
        self.assertEqual(first, {"identity_files_protected": True})
        self.assertEqual(second, first)

    def test_public_entry_fails_closed_for_nonroot(self):
        with patch.object(candidate.os, "geteuid", return_value=1000):
            with self.assertRaises(candidate.InspectionDenied):
                candidate.inspect_lifecycle_identity_metadata()


if __name__ == "__main__": unittest.main()
