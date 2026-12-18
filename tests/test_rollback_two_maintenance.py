import json
import re
from pathlib import Path

import pytest

from tools import rollback_retention_native as native
from tools import rollback_retention_plan as planner


CONFIG = {
    "schema_version": "1.0",
    "retain_newest_per_category": 2,
    "exact_removals": 29,
    "minimum_stopped_age_days": 0,
    "maximum_archive_bytes_per_container": 1073741824,
    "archive_and_cold_restore_required": True,
    "exact_authenticated_owner_approval_required": True,
    "preserve_images_and_volumes": True,
    "original_container_id_recreation_supported": False,
}
NORMAL = {
    "schema_version": "2.0",
    "exact_authenticated_owner_approval_required": True,
    "archive_and_readback_before_removal_required": True,
    "cold_restore_required": True,
    "preserve_native_capacity_limit": True,
}


def fake_inventory():
    counts = {
        "jason-mcp-pilot": 15,
        "jason-runtime": 17,
        "jason-pmv4-ticket-core": 3,
        "jason-mcp": 2,
        "jason-teams-gateway": 1,
    }
    rows = []
    ordinal = 1
    for role, count in counts.items():
        for index in range(count):
            identifier = f"{ordinal:064x}"
            ordinal += 1
            state = "created" if role == "jason-pmv4-ticket-core" and index == count - 1 else "exited"
            rows.append({
                "Name": f"/{role}-rollback-{index:04d}",
                "Id": identifier,
                "Image": "sha256:" + f"{ordinal:064x}",
                "Created": f"2026-11-{index + 1:02d}T12:00:00Z",
                "State": {"Running": False, "Status": state},
                "HostConfig": {"AutoRemove": False},
                "Mounts": [],
                "SizeRootFs": 567000000 if role == "jason-mcp-pilot" else 255000000,
                "SizeRw": 5000,
            })
    def command(cmd):
        if "ps" in cmd:
            return ("\n".join(r["Name"][1:] for r in rows) + "\n").encode()
        if "inspect" in cmd:
            selected = set(cmd[cmd.index("--size") + 1:])
            return json.dumps([r for r in rows if r["Name"][1:] in selected]).encode()
        raise AssertionError(cmd)
    return rows, command


def test_maintenance_config_separate_29_scope():
    value = native.maintenance_configuration(
        {native.MAINT_CONFIG: json.dumps(CONFIG).encode()}, NORMAL)
    assert value["exact_removals"] == 29
    assert value["minimum_stopped_age_days"] == 0
    assert value["retain_newest_per_category"] == 2
    for field, changed in [
        ("exact_removals", 30),
        ("retain_newest_per_category", 1),
        ("original_container_id_recreation_supported", True),
        ("exact_authenticated_owner_approval_required", False),
    ]:
        with pytest.raises(PermissionError):
            native.maintenance_configuration({
                native.MAINT_CONFIG: json.dumps({**CONFIG, field: changed}).encode()
            }, NORMAL)


def test_inventory_exact_29_and_keep_two_by_creation():
    rows, command = fake_inventory()
    plan, by_name = native.maintenance_inventory(command, vars(planner), CONFIG)
    assert len(rows) == 38
    assert len(plan["retirements"]) == 29
    assert len(plan["keepers"]) == 9
    assert len(plan["after_names"]) == 9
    assert plan["categories"]["jason-runtime"] == {"before": 17, "keep": 2, "remove": 15}
    assert plan["categories"]["jason-pmv4-ticket-core"] == {"before": 3, "keep": 2, "remove": 1}
    assert any(d["state"] == "created" for d in plan["keepers"])
    assert not any(d["state"] == "created" for d in (r["target"] for r in plan["retirements"]))
    assert all(r["target"]["rootfs_bytes"] > 0 for r in plan["retirements"])


def test_never_retire_running_or_created_target():
    rows, command = fake_inventory()
    row = next(r for r in rows if r["Name"].endswith("jason-runtime-rollback-0000"))
    row["State"]["Running"] = True
    row["State"]["Status"] = "running"
    with pytest.raises(PermissionError, match="CONTAINER_NOT_COLD"):
        native.maintenance_inventory(command, vars(planner), CONFIG)


def test_never_select_oversized_or_unknown_rollback():
    rows, command = fake_inventory()
    row = next(r for r in rows if r["Name"].endswith("jason-mcp-pilot-rollback-0000"))
    row["SizeRootFs"] = CONFIG["maximum_archive_bytes_per_container"] + 1
    with pytest.raises(PermissionError, match="TARGET_NOT_ELIGIBLE"):
        native.maintenance_inventory(command, vars(planner), CONFIG)
    row["SizeRootFs"] = 500000000
    row["Name"] = "/jason-mcp-pilot-rollback-unnamed/x"
    with pytest.raises(PermissionError, match="DOCKER_INVENTORY|ROLLBACK_NAME"):
        native.maintenance_inventory(command, vars(planner), CONFIG)


def test_exact_container_identity_and_metadata_fails_closed():
    rows, command = fake_inventory()
    plan, _ = native.maintenance_inventory(command, vars(planner), CONFIG)
    native.maintenance_verify_present(command, vars(planner), plan, set(), CONFIG)
    rows[0]["Image"] = "sha256:" + "e" * 64
    with pytest.raises(PermissionError, match="METADATA_CHANGED"):
        native.maintenance_verify_present(command, vars(planner), plan, set(), CONFIG)


def test_only_bound_historical_reference_sha(tmp_path, monkeypatch):
    root = tmp_path / "refs"
    root.mkdir()
    target = {"name": "jason-runtime-rollback-0000", "id": "a" * 64}
    file = root / "receipt.json"
    file.write_text(json.dumps({"past": target["id"]}))
    monkeypatch.setattr(native, "REFERENCE_ROOTS", (root,))
    monkeypatch.setattr(native, "MAINT_LEDGER", tmp_path / "other-ledger")
    before = native.maintenance_reference_fingerprints([{"target": target}])
    assert len(before) == 1
    file.write_text(json.dumps({"past": target["id"], "changed": True}))
    after = native.maintenance_reference_fingerprints([{"target": target}])
    assert before != after
