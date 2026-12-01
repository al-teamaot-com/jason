"""Source-only Root/native channel-restriction tests; never send Teams or deploy."""
import json
from pathlib import Path

import pytest

from implementation.kernel import signed_owner_release_v2 as policy
from tools import scoped_backport_coordinated_host as host
from tools import scoped_backport_coordinated_root as root
from tools import release_manager_host_runner as legacy


def deployment(*, channel=None, freeze=False):
    row = {"schema_version": "1.0", "production_freeze": freeze}
    if channel is not None:
        row["release_approval_channel"] = channel
    return json.dumps(row).encode()


def test_existing_root_deployment_policy_is_backward_compatible():
    assert policy._configured_deployment(deployment()) == {
        "schema_version": "1.0", "production_freeze": False}
    assert policy._configured_freeze(deployment(freeze=True)) is True


def test_teams_only_is_data_driven_without_disabling_freeze():
    active = policy._configured_deployment(deployment(channel="signed_teams_owner_only"))
    assert active["production_freeze"] is False
    assert active["release_approval_channel"] == "signed_teams_owner_only"
    assert policy._configured_deployment(deployment(
        channel="signed_teams_owner_only", freeze=True))["production_freeze"] is True


@pytest.mark.parametrize("bad", ["microsoft_teams", "", "any", 1, True, None, {}, []])
def test_unknown_or_ambiguous_channel_denied(bad):
    with pytest.raises(policy.OwnerReleaseProofDenied, match="DEPLOYMENT_CONFIG_INVALID"):
        row = json.loads(deployment())
        row["release_approval_channel"] = bad
        policy._configured_deployment(json.dumps(row).encode())


def test_new_unreviewed_deployment_keys_denied():
    raw = {"schema_version":"1.0","production_freeze":False,
           "release_approval_channel":"signed_teams_owner_only",
           "override_root_authority":True}
    with pytest.raises(policy.OwnerReleaseProofDenied, match="DEPLOYMENT_CONFIG_INVALID"):
        policy._configured_deployment(json.dumps(raw).encode())


def test_root_legacy_promote_is_blocked_before_evidence_read(monkeypatch):
    monkeypatch.setattr(root,"read_normal_release_approval_channel",
                        lambda:"signed_teams_owner_only")
    m={"schema_version":"3.0"}
    with pytest.raises(PermissionError,match="COORDINATED_LEGACY_OWNER_CHANNEL_RETIRED"):
        root.promote(None,m,{})


def test_root_intent_rejects_mcp_approval_when_signed_teams_only(monkeypatch):
    monkeypatch.setattr(host,"read_normal_release_approval_channel",
                        lambda:"signed_teams_owner_only")
    h=host.CoordinatedHost.__new__(host.CoordinatedHost)
    monkeypatch.setattr(h,"_bound",lambda manifest:None)
    monkeypatch.setattr(h,"_locked",lambda:None)
    monkeypatch.setattr(host,"atomic_root_json",
                        lambda *args:pytest.fail("Root journal written without Teams"))
    with pytest.raises(PermissionError,match="TEAMS_ONLY_PRODUCTION_RELEASE_REQUIRED"):
        h.record_intent({"schema_version":"3.0"},
                        {"approval_id":"owner-mcp-"+"a"*32}, {})


def test_root_intent_requires_original_claim_verification_not_marker(monkeypatch):
    monkeypatch.setattr(host,"read_normal_release_approval_channel",
                        lambda:"signed_teams_owner_only")
    h=host.CoordinatedHost.__new__(host.CoordinatedHost)
    monkeypatch.setattr(h,"_bound",lambda manifest:None)
    monkeypatch.setattr(h,"_locked",lambda:None)
    monkeypatch.setattr(h,"verify_teams_claim",
                        lambda manifest,reference:pytest.fail("verified claim cannot be forged"))
    monkeypatch.setattr(host,"atomic_root_json",
                        lambda *args:pytest.fail("Root journal must not materialize"))
    with pytest.raises(pytest.fail.Exception,match="verified claim cannot be forged"):
        h.record_intent({"schema_version":"3.0"},
                        {"approval_id":"planapproval-"+"a"*32,
                         "authority_kind":"verified_original_teams_plan",
                         "teams_claim":{"approval_id":"planapproval-"+"a"*32}}, {})


def test_existing_normal_mode_retains_its_original_root_gates(monkeypatch):
    # Never bypass Owner signature checks: the new mode check is additive.
    monkeypatch.setattr(host,"read_normal_release_approval_channel",
                        lambda:"legacy_oauth_owner")
    h=host.CoordinatedHost.__new__(host.CoordinatedHost)
    monkeypatch.setattr(h,"_bound",lambda manifest:None)
    monkeypatch.setattr(h,"_locked",lambda:None)
    monkeypatch.setattr(h,"_journal_path",lambda manifest:Path("/tmp/nonexistent"))
    monkeypatch.setattr(host,"atomic_root_json",lambda *args,**kw:None)
    h.original_configs=h.original_components=h.candidate_configs={}
    h.previous_readback={}; h.host_anchor={}
    h.record_intent({"schema_version":"3.0","release_id":"release-"+"a"*16,
                     "scope_sha256":"a"*64},
                    {"approval_id":"owner-mcp-"+"b"*32}, {})


def test_root_intent_accepts_only_independently_verified_teams_claim(monkeypatch):
    monkeypatch.setattr(host,"read_normal_release_approval_channel",
                        lambda:"signed_teams_owner_only")
    h=host.CoordinatedHost.__new__(host.CoordinatedHost)
    monkeypatch.setattr(h,"_bound",lambda manifest:None)
    monkeypatch.setattr(h,"_locked",lambda:None)
    captured={}
    reference={"approval_id":"planapproval-"+"a"*32,
               "plan_fingerprint":"b"*64,"step_index":0,
               "claim_id":"c"*64,"owner_evidence_sha256":"d"*64}
    monkeypatch.setattr(h,"verify_teams_claim",
                        lambda manifest,ref:reference if ref == reference
                        else pytest.fail("unsigned/changed Teams claim"))
    monkeypatch.setattr(h,"_journal_path",lambda manifest:Path("/tmp/not-written"))
    monkeypatch.setattr(host,"atomic_root_json",
                        lambda path,row:captured.update(row))
    h.original_configs=h.original_components=h.candidate_configs={}
    h.previous_readback={};h.host_anchor={}
    decision={"approval_id":reference["approval_id"],
              "authority_kind":"verified_original_teams_plan",
              "teams_claim":reference}
    h.record_intent({"schema_version":"3.0","release_id":"release-"+"a"*16,
                     "scope_sha256":"a"*64},decision,{})
    assert captured["authority_kind"] == "verified_original_teams_plan"
    assert captured["teams_claim"] == reference
    assert captured["teams_claim_consumed"] is False
    assert captured["mutation_attempted"] is False


def test_inert_candidate_matches_shared_root_parser():
    candidate = (Path(__file__).resolve().parents[2]/"config"/
                 "production-release-channel-teams-only-candidate.json")
    parsed = policy._configured_deployment(candidate.read_bytes())
    assert parsed["release_approval_channel"] == "signed_teams_owner_only"
    assert parsed["production_freeze"] is False
