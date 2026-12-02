"""Exact terminal-release reconciliation admission; no Root execution or provider writes."""
import sys

import pytest

from tools import pmv4_e_engineering_manager_install as manager


class RootReached(Exception):
    """The CLI accepted the scoped request and reached the existing Root boundary."""


@pytest.mark.parametrize(
    ("extra", "denial"),
    [
        ((), None),
        (("--apply",), "FAILED_RETENTION_RECONCILIATION_NO_REMOVAL"),
        (("--resume",), "FAILED_RETENTION_RECONCILIATION_NO_REMOVAL"),
        (("--scope-sha", "a" * 64), "FAILED_RETENTION_RECONCILIATION_NO_REMOVAL"),
        (("--verify-activation",), "FAILED_RETENTION_RECONCILIATION_NO_REMOVAL"),
        (("--reserve-capacity",), "ARGPARSE_EXCLUSIVE"),
        (("--assess-capacity",), "ARGPARSE_EXCLUSIVE"),
        (("--recover",), "HISTORICAL_SUCCESSOR_EXACT_RETENTION_PROFILE_ONLY"),
        (("--retention-resume-source", "d" * 40), "RETENTION_RECOVERY_EXACT_OLD_APPROVAL_ONLY"),
    ],
)
def test_terminal_successor_failed_retention_reconcile_only_no_removal(monkeypatch, extra, denial):
    def stop_at_root():
        raise RootReached()

    monkeypatch.setattr(manager, "native", stop_at_root)
    monkeypatch.setattr(sys, "argv", [
        "pmv4_e_engineering_manager_install.py",
        "--candidate", "a" * 40,
        "--rollback-retention",
        "--release-id", "release-" + "b" * 16,
        "--retained-sibling-successor",
        "--reconcile-failed-retention-source", "c" * 40,
        *extra,
    ])
    if denial is None:
        with pytest.raises(RootReached):
            manager.main()
    elif denial == "ARGPARSE_EXCLUSIVE":
        with pytest.raises(SystemExit) as error:
            manager.main()
        assert error.value.code == 2
    else:
        with pytest.raises(PermissionError, match=denial):
            manager.main()
