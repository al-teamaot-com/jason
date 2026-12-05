"""Source-only IT Glue writer release projection; no production/provider calls."""
from copy import deepcopy
from pathlib import Path
import json

import pytest

from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import ScopedBackportDenied
from tools.tests.test_scoped_backport_coordinated_host import container, host_fixture
from tools.tests.test_scoped_backport_coordinated import manifest


CONFIG = {
    "schema_version": "1.0", "provider": "it_glue_write",
    "profile": "governed-records-notes-v4", "enabled": True,
}


def scope():
    return {
        "schema_version": "3.0", "standing_authority": False,
        "provider_writes_allowed": False,
        "targets": [{"name": "jason-runtime"}],
        "projections": {"runtime": {
            "candidate_sha": "b" * 40,
            "changed_files": [host.IT_GLUE_WRITE_SOURCE],
        }},
    }


def configure(monkeypatch, tmp_path, values=None):
    binds = []
    for key in ("role_id", "secret_id"):
        credential = tmp_path / key
        credential.write_text("dummy-value-NEVER-PROVIDER")
        credential.chmod(0o600)
        binds.append(("bind", str(credential), host.IT_GLUE_WRITE_DEST + "/" + key, False))
    monkeypatch.setattr(host, "IT_GLUE_WRITE_BINDS", tuple(binds))
    monkeypatch.setattr(host, "trusted_directory", lambda _: None)
    monkeypatch.setattr(host.co, "_git", lambda *_: json.dumps(
        CONFIG if values is None else values).encode())
    return binds


def test_declared_writer_only_is_source_bound_and_readonly(monkeypatch, tmp_path):
    binds = configure(monkeypatch, tmp_path)
    env, mounts = host.it_glue_release_bindings(Path("/unused"), scope())
    assert env == {"jason-runtime": {"JASON_IT_GLUE_RECORDS_RW_PROFILE": "governed-records-notes-v4"}}
    assert mounts == {"jason-runtime": tuple(binds)}
    assert all(not mount[3] for mount in mounts["jason-runtime"])
    original = container("jason-runtime", "image", "revision", "cid")
    expected = host.config_fingerprint(original, environment=env["jason-runtime"],
                                       extra_mounts=mounts["jason-runtime"])
    actual = deepcopy(original)
    actual["Config"]["Env"].append(
        "JASON_IT_GLUE_RECORDS_RW_PROFILE=governed-records-notes-v4")
    for kind, src, dest, rw in mounts["jason-runtime"]:
        actual["Mounts"].append(
            {"Type": kind, "Source": src, "Destination": dest, "RW": rw})
    assert expected == host.config_fingerprint(actual)
    assert expected != host.config_fingerprint(original)


@pytest.mark.parametrize("bad", [
    {"schema_version": "1.0", "provider": "it_glue_write",
     "profile": "governed-records-v1", "enabled": True},
    {"schema_version": "1.0", "provider": "it_glue",
     "profile": "governed-records-notes-v4", "enabled": True},
    {"schema_version": "1.0", "provider": "it_glue_write",
     "profile": "governed-records-notes-v4", "enabled": False},
    {**CONFIG, "other": True},
])
def test_changed_activation_config_requires_exact_profile(monkeypatch, tmp_path, bad):
    configure(monkeypatch, tmp_path, bad)
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_CONFIG_DENIED"):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_unselected_config_does_nothing(monkeypatch):
    m = scope()
    m["projections"]["runtime"]["changed_files"] = []
    monkeypatch.setattr(host.co, "_git", lambda *_: pytest.fail("unselected source read"))
    assert host.it_glue_release_bindings(Path("/unused"), m) == ({}, {})


@pytest.mark.parametrize("change", [
    ("standing_authority", True),
    ("provider_writes_allowed", True),
    ("schema_version", "2.0"),
    ("targets", [{"name": "jason-mcp-pilot"}]),
])
def test_writer_release_must_be_exact_one_runtime_target(monkeypatch, tmp_path, change):
    configure(monkeypatch, tmp_path)
    m = scope()
    m[change[0]] = change[1]
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_RELEASE_SCOPE"):
        host.it_glue_release_bindings(Path("/unused"), m)


def test_missing_or_exposed_credentials_fail_closed(monkeypatch, tmp_path):
    binds = configure(monkeypatch, tmp_path)
    path = Path(binds[0][1])
    path.chmod(0o644)
    with pytest.raises(ScopedBackportDenied, match="CREDENTIAL_CUSTODY"):
        host.it_glue_release_bindings(Path("/unused"), scope())
    path.chmod(0o600)
    path.unlink()
    with pytest.raises((OSError, ScopedBackportDenied)):
        host.it_glue_release_bindings(Path("/unused"), scope())


def test_native_command_adds_only_two_expected_readonly_file_binds(monkeypatch, tmp_path):
    binds = configure(monkeypatch, tmp_path)
    m = manifest()
    h = host_fixture(monkeypatch, m)
    target = next(t for t in m["targets"] if t["name"] == "jason-runtime")
    obj = container(target["name"], target["rollback_image"],
                    target["rollback_revision"], target["rollback_container_id"])
    h.canary_environment = {"jason-runtime": {
        "JASON_IT_GLUE_RECORDS_RW_PROFILE": "governed-records-notes-v4"}}
    h.activation_mounts = {"jason-runtime": tuple(binds)}
    monkeypatch.setattr(host, "required_container", lambda _: obj)
    args = h._args(m, target)
    assert args.count("--add-readonly-bind") == 2
    assert args.count("--set-env") == 1
    assert all(src + ":" + dest in args for _, src, dest, _ in binds)
    obj["Mounts"].append({"Type": "bind", "Source": binds[0][1],
                          "Destination": binds[0][2], "RW": True})
    with pytest.raises(ScopedBackportDenied, match="IT_GLUE_WRITER_MOUNT_CONFLICT"):
        h._args(m, target)

def test_duplicate_config_keys_are_denied(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(host.co, "_git", lambda *_: (
        b'{"schema_version":"1.0","schema_version":"1.0",'
        b'"provider":"it_glue_write","profile":"governed-records-notes-v4","enabled":true}'))
    with pytest.raises(ScopedBackportDenied, match="CONFIG_DUPLICATE_KEY"):
        host.it_glue_release_bindings(Path("/unused"), scope())
