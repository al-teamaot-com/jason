"""Owners API V2 standing policy can only be adopted through a trusted Root file."""
from copy import deepcopy
import json

import pytest

from jason_runtime.owners_api_v2_authority import (
    RootCustodiedOwnerV2Authority, validate_authority_document,
    _reject_duplicate_keys,
)
from jason_runtime.owners_api_v2 import AOT_TENANT, AOT_OWNERS_GROUP, AOT_OWNERS_NAME


DRAFT = {
    "schema_version": "1.0",
    "policy_id": "aot-owners-api-v2-independent-v1",
    "mode": "disabled",
    "organization_id": "aot",
    "microsoft_tenant_id": AOT_TENANT,
    "owner_group_name": AOT_OWNERS_NAME,
    "owner_group_object_id": AOT_OWNERS_GROUP,
    "max_session_seconds": 3600,
    "oauth_client_id": "",
    "mfa_context": "",
    "approval_reference": "",
    "amendment_sha256": "",
}


def test_default_policy_remains_disabled_without_formal_adoption():
    assert validate_authority_document(DRAFT) is False
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    source = root / "config/owners-api-v2-independent-authority.DRAFT.json"
    assert json.loads(source.read_text()) == DRAFT


def test_exact_provenance_is_required_when_policy_is_adopted():
    amended = {**DRAFT, "mode": "adopted"}
    with pytest.raises(PermissionError, match="APPROVAL_EVIDENCE_INVALID"):
        validate_authority_document(amended)
    amended["approval_reference"] = "teams:trusted-review-record"
    amended["amendment_sha256"] = "a" * 64
    with pytest.raises(PermissionError, match="MFA_BINDING"):
        validate_authority_document(amended)
    amended.update(oauth_client_id="11111111-2222-4333-8444-555555555555", mfa_context="c12")
    assert validate_authority_document(amended) is True
    for change in ({"mfa_context": "c0"}, {"mfa_context": "c100"},
                   {"oauth_client_id": "any"}, {"mfa_context": None}):
        with pytest.raises(PermissionError, match="MFA_BINDING"):
            validate_authority_document({**amended, **change})


@pytest.mark.parametrize("change", [
    {"max_session_seconds": 1800},
    {"max_session_seconds": 7200},
    {"max_session_seconds": True},
    {"microsoft_tenant_id": "other"},
    {"owner_group_object_id": "other"},
    {"organization_id": "other"},
    {"policy_id": "owner-v2-other"},
    {"owner_group_name": "Other"},
    {"mode": "source_only"},
    {"schema_version": "2.0"},
    {"unknown": "ignored"},
])
def test_bad_policy_can_never_enable_root_authority(change):
    amended = {**DRAFT, **change}
    with pytest.raises(PermissionError):
        validate_authority_document(amended)


def test_duplicate_fields_cannot_sneak_in_an_approved_mode():
    with pytest.raises(ValueError, match="DUPLICATE_FIELD"):
        json.loads('{"mode":"disabled","mode":"adopted"}',
                   object_pairs_hook=_reject_duplicate_keys)


def test_no_request_or_environment_switch_can_enable_root_authority(monkeypatch):
    from pathlib import Path
    from jason_runtime import owners_api_v2_authority as module
    monkeypatch.setattr(module, "POLICY_PATH",
                        Path("/path-never-installed-by-approved-root/authority.json"))
    monkeypatch.setenv("JASON_OWNER_V2_ACTIVE", "true")
    assert RootCustodiedOwnerV2Authority()() is False
