"""Exact existing audit-state bind, not a generic mount or new finance service."""
from pathlib import Path
import os
import sqlite3

import pytest

from tools import deploy_live_container as deploy
from tools.tests.test_deploy_live_container_extensions import _live
from jason_runtime.financial_statement_maintenance import SQLiteFinancialStatementState


def stage(monkeypatch, tmp_path):
    root = tmp_path / "financial-statements"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    db = root / "maintenance.sqlite3"
    state = SQLiteFinancialStatementState(db)
    state.db.close()
    os.chmod(db, 0o600)
    monkeypatch.setattr(deploy, "FINANCIAL_AUDIT_DIR", root)
    monkeypatch.setattr(deploy, "FINANCIAL_AUDIT_DB", db)
    monkeypatch.setattr(deploy, "FINANCIAL_AUDIT_UID", os.getuid())
    monkeypatch.setattr(deploy, "FINANCIAL_AUDIT_GID", os.getgid())
    existing = tmp_path / "existing"
    existing.write_text("existing")
    live = _live(existing)
    monkeypatch.setattr(deploy, "_inspect", lambda name: live)
    return root, db, live


def build(*, live="jason-runtime", db, profile=True, **kw):
    env = [f"JASON_FINANCIAL_STATEMENT_STATE_DB={db}"]
    if profile:
        env.append(
            "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH="
            + deploy.FINANCIAL_AUDIT_POLICY
        )
    return deploy._build_create_command(
        live=live,
        image="jason-runtime:reviewed",
        source_revision="reviewed-sha",
        harden=True,
        set_env=tuple(env),
        financial_audit_state_bind=True,
        **kw,
    )


def test_exact_financial_audit_mount_reuses_existing_schema_and_uid(monkeypatch, tmp_path):
    root, db, _ = stage(monkeypatch, tmp_path)
    command, env, _, _ = build(db=db)
    mount = f"type=bind,src={root},dst={root}"
    assert command.count(mount) == 1
    assert mount + ",readonly" not in command
    assert env["JASON_FINANCIAL_STATEMENT_STATE_DB"] == str(db)
    assert env["JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH"] == deploy.FINANCIAL_AUDIT_POLICY


def test_exact_finance_mount_is_idempotent_when_already_present(monkeypatch, tmp_path):
    root, db, live = stage(monkeypatch, tmp_path)
    live["Mounts"].append(dict(Type="bind", Source=str(root), Destination=str(root), RW=True))
    cmd, _, _, _ = build(db=db)
    assert cmd.count(f"type=bind,src={root},dst={root}") == 1


@pytest.mark.parametrize("case", [
    "wrong_runtime", "missing_policy", "wrong_state_path", "missing_state",
    "wrong_file_mode", "missing_schema", "wrong_columns", "symlink_state", "mount_conflict",
    "duplicate_destination",
])
def test_finance_audit_bind_fails_closed(monkeypatch, tmp_path, case):
    root, db, live = stage(monkeypatch, tmp_path)
    options = {}
    if case == "wrong_runtime":
        options["live"] = "jason-mcp-pilot"
    elif case == "missing_policy":
        options["profile"] = False
    elif case == "wrong_state_path":
        options["db"] = str(db) + "-foreign"
    elif case == "missing_state":
        db.unlink()
    elif case == "wrong_file_mode":
        os.chmod(db, 0o644)
    elif case == "missing_schema":
        db.unlink()
        sqlite3.connect(db).close()
        os.chmod(db, 0o600)
    elif case == "wrong_columns":
        db.unlink()
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE financial_statement_events (event_id INTEGER)")
            conn.execute("CREATE TABLE financial_statement_runs (run_date TEXT)")
        os.chmod(db, 0o600)
    elif case == "symlink_state":
        copy = root / "other.sqlite3"
        db.rename(copy)
        db.symlink_to(copy)
    elif case == "mount_conflict":
        live["Mounts"].append(
            dict(Type="bind", Source=str(root), Destination=str(root), RW=False)
        )
    elif case == "duplicate_destination":
        options["additional_readonly_binds"] = (f"{db}:{root}",)
    with pytest.raises((ValueError, FileNotFoundError)):
        build(db=options.pop("db", db), **options)


def test_finance_dir_and_state_reuses_maintenance_contract(monkeypatch, tmp_path):
    root, db, _ = stage(monkeypatch, tmp_path)
    assert deploy._verify_financial_audit_state() is None
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert {"financial_statement_events", "financial_statement_runs"} <= tables
    assert root.stat().st_uid == db.stat().st_uid == os.getuid()
