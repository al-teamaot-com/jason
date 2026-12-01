"""Source-only activation and rollback acceptance for bounded diagnostics."""

import json
from pathlib import Path

import pytest
from tools.aot_technician_diagnostic_read_profile import read_profile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "config/aot-technician-diagnostic-read-profile.json"
SCRIPTS = (
    ROOT / "infrastructure/jason-mcp/production-deploy.sh",
    ROOT / "infrastructure/jason-runtime/production-deploy.sh",
)


def test_exact_source_activation_and_no_host_shortcut():
    assert read_profile(SOURCE) == "bounded-endpoint-observe-v1"
    assert json.loads(SOURCE.read_text()) == {
        "schema_version": "1.0", "profile": "bounded-endpoint-observe-v1"
    }
    for script in SCRIPTS:
        text = script.read_text()
        assert 'aot_technician_diagnostic_read_profile.py' in text
        assert 'JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE=$AOT_DIAGNOSTIC_READ_PROFILE' in text
        assert 'AOT_DIAGNOSTIC_READ_PROFILE=""' in text
        assert 'DENIED: unreviewed AOT diagnostic read profile override' in text


def test_off_profile_is_valid_and_has_no_diagnostic_authority(tmp_path):
    off = tmp_path / "rollback-off.json"
    off.write_text(json.dumps({"schema_version": "1.0", "profile": "off"}))
    assert read_profile(off) == ""


def test_exact_reviewed_on_source_candidate(tmp_path):
    file = tmp_path / "review.json"
    file.write_text(json.dumps({"schema_version": "1.0", "profile": "bounded-endpoint-observe-v1"}))
    assert read_profile(file) == "bounded-endpoint-observe-v1"


@pytest.mark.parametrize("mutation", [
    {"schema_version": "2.0"},
    {"profile": "owner-bypass"},
    {"profile": "bounded-endpoint-observe-v1", "extra": True},
    {"schema_version": "1.0", "profile": None},
])
def test_unknown_activation_fails_closed(tmp_path, mutation):
    file = tmp_path / "unknown.json"
    obj = {"schema_version": "1.0", "profile": "off"}
    obj.update(mutation)
    file.write_text(json.dumps(obj))
    with pytest.raises(PermissionError):
        read_profile(file)


def test_symlink_and_missing_source_cannot_authorize(tmp_path):
    alias = tmp_path / "alias.json"
    alias.symlink_to(SOURCE)
    with pytest.raises(PermissionError):
        read_profile(alias)
    with pytest.raises(PermissionError):
        read_profile(tmp_path / "missing.json")
