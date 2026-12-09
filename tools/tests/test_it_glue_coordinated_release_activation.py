"""Reconciled #2955 writer projection; disposable files, no provider/Docker I/O."""
from copy import deepcopy
from pathlib import Path
import json
import os

import pytest

from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import ScopedBackportDenied
from tools.tests.test_scoped_backport_coordinated_host import container, host_fixture
from tools.tests.test_scoped_backport_coordinated import manifest


CONFIG = {
    "schema_version": "1.0", "provider": "it_glue_write",
    "profile": "governed-records-crud-v5", "enabled": True,
}


def scope(profile=CONFIG["profile"]):
    components = (("runtime", "jason-runtime"), ("mcp", "jason-mcp-pilot"))
    if profile == "governed-records-notes-v4":
        components = components[:1]
    return {
        "schema_version": "3.0", "standing_authority": False,
        "provider_writes_allowed": False,
        "targets": [{"name": name} for _, name in components],
        "projections": {key: {
            "candidate_sha": "b" * 40,
            "changed_files": [host.IT_GLUE_WRITE_SOURCE],
        } for key, _ in components},
    }


def configure(monkeypatch, tmp_path, values=None, *, credential_owner=0):
    binds = []
    for key in ("role_id", "secret_id"):
        credential = tmp_path / key
        credential.write_text("dummy-value-NEVER-PROVIDER")
        credential.chmod(0o600)
        binds.append(("bind", str(credential), host.IT_GLUE_WRITE_DEST + "/" + key, False))
    # Model exact credential custody independently of the CI runner's UID.
    # Keep real type, permissions, links, size and inode; change no host owners.
    credential_paths = {Path(binding[1]) for binding in binds}
    real_lstat = Path.lstat

    def credential_lstat(path, *args, **kwargs):
        info = real_lstat(path, *args, **kwargs)
        if path not in credential_paths:
            return info
        fields = list(info)
        fields[4] = credential_owner
        return os.stat_result(fields)

    monkeypatch.setattr(Path, "lstat", credential_lstat)
    monkeypatch.setattr(host, "IT_GLUE_WRITE_BINDS", tuple(binds))
    monkeypatch.setattr(host, "trusted_directory", lambda _: None)
    monkeypatch.setattr(host.co, "_git", lambda *_: json.dumps(
        CONFIG if values is None else values).encode())
    return binds


@pytest.mark.parametrize("profile", sorted(host.IT_GLUE_WRITE_PROFILES))
def test_exact_profile_is_preserved_and_mounts_remain_readonly(monkeypatch, tmp_path, profile):
    binds = configure(monkeypatch, tmp_path, {**CONFIG, "profile": profile})
    selected = scope(profile)
    names = tuple(t["name"] for t in selected["targets"])
    env, mounts = host.it_glue_release_bindings(Path("/unused"), selected)
    assert names == (("jason-runtime",) if profile.endswith("v4") else host.IT_GLUE_CRUD_COMPONENTS)
    assert env == {name: {"JASON_IT_GLUE_RECORDS_RW_PROFILE": profile} for name in names}
    assert mounts == {name: tuple(binds) for name in names}
    original = container("jason-runtime", "image", "revision", "cid")
    expected = host.config_fingerprint(original, environment=env["jason-runtime"],
                                       extra_mounts=mounts["jason-runtime"])
    actual = deepcopy(original)
    actual["Config"]["Env"].append("JASON_IT_GLUE_RECORDS_RW_PROFILE=" + profile)
    for kind, src, dest, rw in mounts["jason-runtime"]:
        assert rw is False
        actual["Mounts"].append({"Type": kind, "Source": src, "Destination": dest, "RW": rw})
    assert expected == host.config_fingerprint(actual)
    assert expected != host.config_fingerprint(original)


def test_v5_selection_changes_exact_candidate_configuration_fingerprint():
    original = container("jason-runtime", "image", "revision", "cid")
    old = host.config_fingerprint(original, environment={
        "JASON_IT_GLUE_RECORDS_RW_PROFILE": "governed-records-notes-v4"})
    new = host.config_fingerprint(original, environment={
        "JASON_IT_GLUE_RECORDS_RW_PROFILE": "governed-records-crud-v5"})
    assert old != new


@pytest.mark.parametrize("change", [
    {"profile": "governed-records-v1"}, {"profile": "arbitrary"}, {"profile": []},
    {"provider": "it_glue"}, {"enabled": False}, {"enabled": 1},
    {"schema_version": "2.0"}, {"other": True},
])
def test_invalid_activation_config_cannot_select_a_writer(monkeypatch, tmp_path, change):
    configure(monkeypatch, tmp_path, {**CONFIG, **change})
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_CONFIG_DENIED"):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_unselected_config_cannot_activate_or_read_credentials(monkeypatch):
    m = scope()
    for projection in m["projections"].values():
        projection["changed_files"] = []
    monkeypatch.setattr(host.co, "_git", lambda *_: pytest.fail("unselected source read"))
    monkeypatch.setattr(host, "trusted_directory", lambda *_: pytest.fail("credential access"))
    assert host.it_glue_release_bindings(Path("/unused"), m) == ({}, {})


@pytest.mark.parametrize("change", [
    ("standing_authority", True), ("provider_writes_allowed", True),
    ("schema_version", "2.0"), ("targets", [{"name": "jason-mcp-pilot"}]),
    ("targets", [{"name": "jason-runtime"}]),
    ("targets", [{"name": "jason-runtime"}, {"name": "jason-teams-gateway"}]),
])
def test_writer_release_rejects_scope_expansion(monkeypatch, tmp_path, change):
    configure(monkeypatch, tmp_path)
    m = scope()
    m[change[0]] = change[1]
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_RELEASE_SCOPE"):
        host.it_glue_release_bindings(Path("/unused"), m)


@pytest.mark.parametrize("activation", ["mail", "owner_uat"])
def test_other_activations_are_not_combined(monkeypatch, tmp_path, activation):
    configure(monkeypatch, tmp_path)
    m = scope()
    if activation == "mail":
        m["profile"] = host.co.MAIL_PROFILE
    else:
        m["projections"]["runtime"]["changed_files"].append(host.OWNER_UAT_SOURCE)
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_OTHER_ACTIVATION"):
        host.it_glue_release_bindings(Path("/unused"), m)


@pytest.mark.parametrize("defect", ["permissions", "empty", "symlink", "hardlink", "missing"])
def test_missing_or_unsafe_credential_custody_denied(monkeypatch, tmp_path, defect):
    binds = configure(monkeypatch, tmp_path)
    path = Path(binds[0][1])
    if defect == "permissions":
        path.chmod(0o644)
    elif defect == "empty":
        path.write_text("")
    elif defect == "symlink":
        path.unlink()
        path.symlink_to(tmp_path / "secret_id")
    elif defect == "hardlink":
        (tmp_path / "alias").hardlink_to(path)
    else:
        path.unlink()
    with pytest.raises((OSError, ScopedBackportDenied)):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_wrong_credential_owner_is_denied(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path, credential_owner=1001)
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_CREDENTIAL_CUSTODY"):
        host.it_glue_release_bindings(Path("/unused"), scope())


@pytest.mark.parametrize("target_name", host.IT_GLUE_CRUD_COMPONENTS)
def test_native_command_adds_only_exact_binds_and_preserves_existing(monkeypatch, tmp_path, target_name):
    binds = configure(monkeypatch, tmp_path)
    m = manifest()
    h = host_fixture(monkeypatch, m)
    target = next(t for t in m["targets"] if t["name"] == target_name)
    obj = container(target["name"], target["rollback_image"],
                    target["rollback_revision"], target["rollback_container_id"])
    h.canary_environment = {target_name: {
        "JASON_IT_GLUE_RECORDS_RW_PROFILE": CONFIG["profile"]}}
    h.activation_mounts = {target_name: tuple(binds)}
    monkeypatch.setattr(host, "required_container", lambda _: obj)
    args = h._args(m, target)
    assert args.count("--add-readonly-bind") == 2
    assert args.count("--set-env") == 1
    assert all(src + ":" + dest in args for _, src, dest, _ in binds)
    obj["Mounts"] = [{"Type": kind, "Source": src, "Destination": dest, "RW": rw}
                     for kind, src, dest, rw in binds]
    assert "--add-readonly-bind" not in h._args(m, target)
    obj["Mounts"][0]["RW"] = True
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_MOUNT_CONFLICT"):
        h._args(m, target)


def test_duplicate_config_keys_are_denied(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(host.co, "_git", lambda *_: (
        b'{"schema_version":"1.0","schema_version":"1.0",'
        b'"provider":"it_glue_write","profile":"governed-records-crud-v5","enabled":true}'))
    with pytest.raises(ScopedBackportDenied, match="CONFIG_DUPLICATE_KEY"):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_v5_requires_descriptor_in_each_reviewed_projection(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    m = scope()
    m["projections"]["mcp"]["changed_files"] = []
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_RELEASE_SCOPE"):
        host.it_glue_release_bindings(Path("/unused"), m)


def test_v5_rejects_different_projection_configuration_bytes(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    values = iter((json.dumps(CONFIG).encode(), json.dumps({**CONFIG, "profile": "governed-records-notes-v4"}).encode()))
    monkeypatch.setattr(host.co, "_git", lambda *_: next(values))
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_SOURCE_DIFFERS"):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_v4_cannot_expand_to_mcp_even_with_matching_descriptors(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path, {**CONFIG, "profile": "governed-records-notes-v4"})
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_RELEASE_SCOPE"):
        host.it_glue_release_bindings(Path("/unused"), scope())


def claim_containers(tmp_path):
    shared = tmp_path / "authority"
    shared.mkdir()
    return {name: {"Mounts": [{"Type": "bind", "Source": str(shared),
        "Destination": str(host.IT_GLUE_CLAIMS_PATH.parent), "RW": True}]}
        for name in host.IT_GLUE_CRUD_COMPONENTS}


def test_claim_storage_uses_same_rw_host_backing_before_database_creation(tmp_path):
    containers = claim_containers(tmp_path)
    assert not (tmp_path / "authority" / host.IT_GLUE_CLAIMS_PATH.name).exists()
    host.require_shared_it_glue_claim_storage(containers)
    # The same authority directory can be covered at different bind depths.
    containers["jason-mcp-pilot"]["Mounts"] = [{"Type": "bind", "Source": str(tmp_path),
        "Destination": str(host.IT_GLUE_CLAIMS_PATH.parent.parent), "RW": True}]
    host.require_shared_it_glue_claim_storage(containers)
    assert not (tmp_path / "authority" / host.IT_GLUE_CLAIMS_PATH.name).exists()


@pytest.mark.parametrize("defect,reason", [
    ("missing", "MOUNT_MISSING"), ("readonly", "MOUNT_INVALID"),
    ("duplicate", "MOUNT_AMBIGUOUS"), ("different", "STORAGE_DIFFERS"),
    ("missing_directory", "MOUNT_MISSING"), ("file_only", "MOUNT_INVALID"),
    ("shadowed_readonly", "MOUNT_INVALID"), ("shadowed_tmpfs", "MOUNT_INVALID"),
])
def test_claim_storage_rejects_nonshared_or_ambiguous_backing(tmp_path, defect, reason):
    containers = claim_containers(tmp_path)
    mounts = containers["jason-mcp-pilot"]["Mounts"]
    if defect == "missing":
        mounts.clear()
    elif defect == "readonly":
        mounts[0]["RW"] = False
    elif defect == "duplicate":
        mounts.append(dict(mounts[0]))
    elif defect == "different":
        other = tmp_path / "separate-authority"
        other.mkdir()
        mounts[0]["Source"] = str(other)
    elif defect == "missing_directory":
        mounts[0]["Source"] = str(tmp_path / "missing")
    elif defect == "file_only":
        mounts[0]["Destination"] = str(host.IT_GLUE_CLAIMS_PATH)
    else:
        mounts[0]["Destination"] = str(host.IT_GLUE_CLAIMS_PATH.parent.parent)
        mounts[0]["Source"] = str(tmp_path)
        mounts.append({"Type": "bind" if defect == "shadowed_readonly" else "tmpfs",
            "Source": str(tmp_path / "authority"),
            "Destination": str(host.IT_GLUE_CLAIMS_PATH.parent),
            "RW": defect != "shadowed_readonly"})
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_CLAIM_" + reason):
        host.require_shared_it_glue_claim_storage(containers)
