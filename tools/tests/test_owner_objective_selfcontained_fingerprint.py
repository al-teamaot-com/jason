"""Sealed Root bootstrap fingerprint must match the installed legacy formula.

This comparison is test-only: production function imports no unlisted module.
No production configuration, credentials or Docker writes.
"""
from copy import deepcopy

import pytest

from tools import owner_objective_ticket_core_release as subject
from tools.scoped_backport_coordinated_host import config_fingerprint as original


def inspected():
    return {
        "Config": {
            "Env": ["JASON_SOURCE_REVISION=" + "a" * 40, "PROBE=local-only", "CUSTOM=z"],
            "Entrypoint": None,
            "Cmd": ["python", "-m", "jason_runtime.ticket_worker_service"],
            "Healthcheck": {"Test": ["CMD", "python", "-m",
                                     "jason_runtime.ticket_worker_health"]},
            "User": "1000:1000", "WorkingDir": "/app",
        },
        "HostConfig": {
            "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
            "NetworkMode": "jason-core", "Memory": 2147483648,
            "NanoCpus": 1000000000, "PidsLimit": 256,
            "SecurityOpt": ["no-new-privileges:true"],
        },
        "Mounts": [
            {"Type": "bind", "Source": "/var/lib/jason/record",
             "Destination": "/var/lib/jason/record", "RW": False},
        ],
        "NetworkSettings": {"Networks": {"jason-core": {}}},
    }


@pytest.mark.parametrize("with_public", (False, True))
@pytest.mark.parametrize("env_delta", (None, {"NON_SECRET_FLAG": "checked"}))
@pytest.mark.parametrize("existing_public", (False, True))
def test_exact_digest_compatibility(with_public, env_delta, existing_public):
    row = inspected()
    if existing_public:
        row["Mounts"].append({
            "Type": "bind", "Source": str(subject.PUBLIC),
            "Destination": str(subject.PUBLIC), "RW": False,
        })
    reference = deepcopy(row)
    reference["Config"]["Entrypoint"] = []
    reference["Config"]["Healthcheck"]["Test"] = [
        "CMD-SHELL", "python -m jason_runtime.ticket_worker_health"]
    before = deepcopy(row)
    expected = original(reference, environment=env_delta,
                        extra_mount=subject.READBACK_MOUNT if with_public else None)
    actual = subject.config_fingerprint(
        row, env_delta=env_delta, with_public=with_public)
    assert actual == expected
    assert row == before  # no mutation of Docker's inspected metadata


def test_denies_duplicate_environment_and_conflicting_root_mount():
    row = inspected()
    row["Config"]["Env"].append("PROBE=duplicate")
    with pytest.raises(PermissionError, match="EXACT_ENVIRONMENT"):
        subject.config_fingerprint(row)
    row = inspected()
    row["Mounts"].append({
        "Type": "bind", "Source": "/tmp/foreign",
        "Destination": str(subject.PUBLIC), "RW": True,
    })
    with pytest.raises(PermissionError, match="ROOT_PUBLIC_READBACK_MOUNT_CONFLICT"):
        subject.config_fingerprint(row, with_public=True)


def test_source_has_no_untrusted_legacy_module_import():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(subject.__file__).read_text())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef)
                    and node.name == "config_fingerprint")
    found = [node for node in ast.walk(function)
             if isinstance(node, ast.ImportFrom) and
             node.module == "tools.scoped_backport_coordinated_host"]
    assert found == []
