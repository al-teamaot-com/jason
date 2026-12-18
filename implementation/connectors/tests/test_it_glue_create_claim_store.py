"""Durable IT Glue create-claim tests: no automatic duplicate POST on retry."""
import os
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore

K = "a" * 64
V = "b" * 64


def test_claim_survives_reopen_and_marks_verified(tmp_path):
    path = tmp_path / "claims.sqlite3"
    a = SQLiteItGlueCreationClaimStore(path)
    assert a.claim_once(key=K, payload_sha256=V) is True
    assert a.status(key=K) == "claimed"
    assert SQLiteItGlueCreationClaimStore(path).claim_once(
        key=K, payload_sha256=V) is False
    a.mark_verified(key=K, payload_sha256=V)
    assert SQLiteItGlueCreationClaimStore(path).status(key=K) == "verified"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert SQLiteItGlueCreationClaimStore(path).claim_once(
        key=K, payload_sha256="c" * 64) is False


def test_concurrent_exact_claim_only_one_winner(tmp_path):
    path = tmp_path / "claims.sqlite3"
    def claim(_):
        return SQLiteItGlueCreationClaimStore(path).claim_once(
            key=K, payload_sha256=V)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(claim, range(6)))
    assert results.count(True) == 1
    assert results.count(False) == 5


def test_claim_checks_digest_and_preexisting_file_permissions(tmp_path):
    store = SQLiteItGlueCreationClaimStore(tmp_path / "claims.sqlite3")
    with pytest.raises(ValueError, match="DIGEST"):
        store.claim_once(key="not-a-digest", payload_sha256=V)
    store.path.write_bytes(b"")
    os.chmod(store.path, 0o644)
    with pytest.raises(PermissionError, match="PERMISSIONS"):
        store.claim_once(key=K, payload_sha256=V)


def test_claim_rejects_symlinks(tmp_path):
    actual = tmp_path / "target"
    actual.write_bytes(b"")
    link = tmp_path / "claim.sqlite3"
    link.symlink_to(actual)
    store = SQLiteItGlueCreationClaimStore(link)
    with pytest.raises(PermissionError, match="SYMLINK"):
        store.claim_once(key=K, payload_sha256=V)


def test_claim_cannot_mark_wrong_payload_as_verified(tmp_path):
    store = SQLiteItGlueCreationClaimStore(tmp_path / "claims.sqlite3")
    assert store.claim_once(key=K, payload_sha256=V)
    with pytest.raises(PermissionError, match="VERIFICATION_MISMATCH"):
        store.mark_verified(key=K, payload_sha256="c" * 64)
    assert store.status(key=K) == "claimed"


def test_mutation_guard_uses_same_inode_and_database(tmp_path):
    path = tmp_path / "claims.sqlite3"
    store = SQLiteItGlueCreationClaimStore(path)
    assert store.claim_once(key=K, payload_sha256=V)
    original = path.stat().st_ino
    with store.mutation_guard():
        assert path.stat().st_ino == original
        assert store.status(key=K) == "claimed"
        store.mark_verified(key=K, payload_sha256=V)
    assert store.status(key=K) == "verified"
    assert {item.name for item in tmp_path.iterdir()} == {"claims.sqlite3"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_mutation_guard_denies_competing_store_instances_nonblocking(tmp_path):
    from connectors.core.contracts import ConnectorAuthorizationError

    path = tmp_path / "claims.sqlite3"
    first, second = SQLiteItGlueCreationClaimStore(path), SQLiteItGlueCreationClaimStore(path)
    with first.mutation_guard():
        with pytest.raises(ConnectorAuthorizationError, match="IT_GLUE_MUTATION_BUSY"):
            with second.mutation_guard():
                pytest.fail("Competing mutation was admitted")
        with pytest.raises(ConnectorAuthorizationError, match="IT_GLUE_MUTATION_BUSY"):
            with first.mutation_guard():
                pytest.fail("A second guard on the same instance was admitted")
    with second.mutation_guard():
        assert second.claim_once(key=K, payload_sha256=V)


def test_mutation_guard_denies_competing_process(tmp_path):
    import subprocess
    import sys

    store = SQLiteItGlueCreationClaimStore(tmp_path / "claims.sqlite3")
    child = """
import sys
from connectors.core.contracts import ConnectorAuthorizationError
from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore
try:
    with SQLiteItGlueCreationClaimStore(sys.argv[1]).mutation_guard():
        print("unexpectedly acquired")
except ConnectorAuthorizationError as exc:
    print(str(exc))
"""
    with store.mutation_guard():
        result = subprocess.run(
            [sys.executable, "-c", child, str(store.path)],
            capture_output=True, text=True, timeout=10, check=True,
        )
        assert result.stdout.strip() == "IT_GLUE_MUTATION_BUSY"
    assert {item.name for item in tmp_path.iterdir()} == {"claims.sqlite3"}


def test_mutation_guard_releases_after_exception(tmp_path):
    path = tmp_path / "claims.sqlite3"
    store = SQLiteItGlueCreationClaimStore(path)
    with pytest.raises(RuntimeError, match="simulated provider failure"):
        with store.mutation_guard():
            assert store.claim_once(key=K, payload_sha256=V)
            raise RuntimeError("simulated provider failure")
    with SQLiteItGlueCreationClaimStore(path).mutation_guard():
        assert store.status(key=K) == "claimed"
        assert store.claim_once(key=K, payload_sha256=V) is False


def test_mutation_guard_os_releases_after_process_crash(tmp_path):
    import subprocess
    import sys

    path = tmp_path / "claims.sqlite3"
    child = """
import os
import sys
from connectors.it_glue.create_claim_store import SQLiteItGlueCreationClaimStore
store = SQLiteItGlueCreationClaimStore(sys.argv[1])
with store.mutation_guard():
    assert store.claim_once(key="a" * 64, payload_sha256="b" * 64)
    os._exit(23)
"""
    result = subprocess.run(
        [sys.executable, "-c", child, str(path)], capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 23
    store = SQLiteItGlueCreationClaimStore(path)
    with store.mutation_guard():
        assert store.status(key=K) == "claimed"
        assert store.claim_once(key=K, payload_sha256=V) is False
    assert {item.name for item in tmp_path.iterdir()} == {"claims.sqlite3"}


@pytest.mark.parametrize("unsafe", ["symlink", "permissions", "directory", "owner"])
def test_mutation_guard_rejects_unsafe_custody(tmp_path, monkeypatch, unsafe):
    path = tmp_path / "claims.sqlite3"
    if unsafe == "symlink":
        target = tmp_path / "other.sqlite3"
        target.touch(mode=0o600)
        path.symlink_to(target)
    elif unsafe == "directory":
        path.mkdir(mode=0o700)
    else:
        path.touch(mode=0o600)
        if unsafe == "permissions":
            os.chmod(path, 0o644)
        else:
            owner = path.stat().st_uid
            monkeypatch.setattr(os, "geteuid", lambda: owner + 1)
    with pytest.raises(PermissionError, match="IT_GLUE_CLAIM_"):
        with SQLiteItGlueCreationClaimStore(path).mutation_guard():
            pytest.fail("Unsafe claim inode was admitted")


def test_mutation_guard_detects_replaced_inode_and_releases(tmp_path):
    path = tmp_path / "claims.sqlite3"
    store = SQLiteItGlueCreationClaimStore(path)
    with pytest.raises(PermissionError, match="IT_GLUE_CLAIM_PATH_CHANGED"):
        with store.mutation_guard():
            path.rename(tmp_path / "original.sqlite3")
            path.touch(mode=0o600)
    # Neither the old descriptor nor the replacement is left locked.
    with SQLiteItGlueCreationClaimStore(tmp_path / "original.sqlite3").mutation_guard():
        pass
    with store.mutation_guard():
        pass
