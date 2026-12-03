"""Identity reads fail closed under SQLite contention without a new authority path."""
from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from kernel.identity_authority import IdentityRecord, SQLiteIdentityAuthorityStore


def _setup(tmp_path):
    path = tmp_path / 'authority.db'
    store = SQLiteIdentityAuthorityStore(path)
    expected = IdentityRecord('technician-1', 'person', 'aot')
    store.put_identity(expected)
    store.connection.execute('PRAGMA busy_timeout = 30')
    writer = sqlite3.connect(path, check_same_thread=False)
    writer.execute('BEGIN EXCLUSIVE')
    return store, writer, expected


def test_identity_lookup_recovers_after_short_exclusive_lock(tmp_path):
    store, writer, expected = _setup(tmp_path)
    thread = threading.Thread(target=lambda: (time.sleep(0.13), writer.rollback()))
    thread.start()
    try:
        assert store.get_identity(expected.identity_id) == expected
    finally:
        thread.join(timeout=2)
        writer.close()
        store.close()
    assert not thread.is_alive()


def test_identity_lookup_stays_fail_closed_when_busy_persists(tmp_path):
    store, writer, expected = _setup(tmp_path)
    try:
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError) as caught:
            store.get_identity(expected.identity_id)
        assert (caught.value.sqlite_errorcode & 0xff) == sqlite3.SQLITE_BUSY
        assert time.monotonic() - started < 2
    finally:
        writer.rollback()
        writer.close()
        store.close()


def test_nonbusy_identity_store_failure_does_not_retry(tmp_path, monkeypatch):
    store = SQLiteIdentityAuthorityStore(tmp_path / 'authority.db')
    store.connection.execute('DROP TABLE identities')
    store.connection.commit()

    def forbidden_sleep(seconds):
        raise AssertionError('non-contention errors must not retry')

    monkeypatch.setattr('kernel.identity_authority.durable.time.sleep', forbidden_sleep)
    try:
        with pytest.raises(sqlite3.OperationalError, match='no such table'):
            store.get_identity('anyone')
    finally:
        store.close()
