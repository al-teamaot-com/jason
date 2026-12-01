"""Source-only safety checks for the existing native two-file adoption route."""
from copy import deepcopy
import json
import pytest
from tools import pmv4_e_engineering_manager_install as native


def case(monkeypatch):
    original = b"original-reader"
    monkeypatch.setattr(native, "READBACK_ADOPTION_BEFORE_SHA", native.digest(original))
    previous = (original, 0, 0, 0o644)
    policy = {"schema_version":"3.0","per_release_review_required":True,
              "source_sha":"a" * 40,
              "file_sha256":{"readback":native.digest(original),
                             "host":"b" * 64,"desired_state":"c" * 64},
              "allowed_targets":["jason-mcp-pilot"]}
    pinned=(native.canon(policy),0,0,0o600)
    candidate=b"import os\n"+b"# evaluated new reader\n"*60
    return previous,pinned,candidate,policy


def test_exact_two_file_adoption_preserves_every_unrelated_policy_field(monkeypatch):
    before,pinned,source,policy=case(monkeypatch)
    new_reader,new_policy=native.native_readback_adoption_images(before,pinned,source)
    assert new_reader==(source,0,0,0o644)
    assert new_policy[1:]==(0,0,0o600)
    expected=deepcopy(policy)
    expected["file_sha256"]["readback"]=native.digest(source)
    assert json.loads(new_policy[0])==expected
    assert json.loads(pinned[0])==policy


@pytest.mark.parametrize("tamper",["reader_hash","reader_mode","policy_hash",
                                    "policy_mode","policy_schema","policy_authority",
                                    "candidate_same","candidate_empty"])
def test_invalid_source_or_original_custody_fails_closed(monkeypatch,tamper):
    before,pinned,source,policy=case(monkeypatch)
    if tamper=="reader_hash":before=(b"foreign",*before[1:])
    elif tamper=="reader_mode":before=(before[0],0,0,0o666)
    elif tamper=="policy_hash":
        policy["file_sha256"]["readback"]="f"*64
        pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="policy_mode":pinned=(pinned[0],0,0,0o644)
    elif tamper=="policy_schema":
        policy["schema_version"]="2.0";pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="policy_authority":
        policy["per_release_review_required"]=False
        pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="candidate_same":source=before[0]
    elif tamper=="candidate_empty":source=b""
    with pytest.raises(PermissionError,match="READBACK_ADOPTION"):
        native.native_readback_adoption_images(before,pinned,source)
