"""Exact Lori-only activation through existing native Root release host.

These tests create no identity/grant, provider request, Root file or live image.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tools import scoped_backport_coordinated as co
from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import ScopedBackportDenied, digest
from tools.tests.test_scoped_backport_coordinated import manifest as make_manifest


def _manifest():
    m = make_manifest(("jason-runtime",))
    m["schema_version"] = "3.0"
    m["profile"] = host.FINANCE_LORI_PROFILE
    m.pop("freeze_sha256")
    m["release_policy_sha256"] = "a" * 64
    m["projections"]["shared-core"]["changed_files"] = [host.FINANCE_LORI_SOURCE]
    m["scope_sha256"] = digest(co._scope(m))
    assert co.validate_manifest(m) == m
    return m


def _policy_pair():
    new = json.loads(Path("config/financial-document-discovery-v1.json").read_text())
    assert new["enabled"] is True
    old = dict(new, enabled=False)
    return old, new


def _git(monkeypatch, m, old, new, reviewed=None):
    def show(_repo, *args):
        assert args[0] == "show" and args[1].endswith(":" + host.FINANCE_LORI_SOURCE)
        commit = args[1].split(":")[0]
        if commit == m["projections"]["shared-core"]["rollback_sha"]:
            value = old
        elif commit == m["projections"]["shared-core"]["candidate_sha"]:
            value = new
        elif commit == m["protected_main_sha"]:
            value = new if reviewed is None else reviewed
        else:
            raise AssertionError("unreviewed source")
        return json.dumps(value, sort_keys=True).encode()
    monkeypatch.setattr(host.co, "_git", show)


def test_lori_policy_only_one_reviewed_change_and_exact_existing_audit_bind(monkeypatch):
    m = _manifest()
    old, new = _policy_pair()
    _git(monkeypatch, m, old, new)
    result = host.finance_lori_policy_environment(Path("/unused"), m)
    assert result == {"jason-runtime": {
        "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH":
            "/app/config/financial-document-discovery-v1.json",
        "JASON_FINANCIAL_STATEMENT_STATE_DB":
            "/var/lib/jason/financial-statements/maintenance.sqlite3",
    }}
    h = host.CoordinatedHost()
    h.active_offer = m
    h.canary_environment = result
    monkeypatch.setattr(h, "_require_root_trust", lambda: None)
    monkeypatch.setattr(h, "_locked", lambda: None)
    args = h._args(m, m["targets"][0])
    assert args.count("--set-env") == 2
    assert "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH=/app/config/financial-document-discovery-v1.json" in args
    assert "JASON_FINANCIAL_STATEMENT_STATE_DB=/var/lib/jason/financial-statements/maintenance.sqlite3" in args
    assert args.count("--add-financial-audit-state-bind") == 1
    assert "--add-readonly-bind" not in args
    # Config fingerprint includes only the exact preexisting dedicated audit mount and two env entries.
    from tools.tests.test_scoped_backport_coordinated_host import container
    target = m["targets"][0]
    snapshot = container("jason-runtime", target["rollback_image"],
                         target["rollback_revision"], target["rollback_container_id"])
    assert host.config_fingerprint(snapshot, environment=result["jason-runtime"],
        extra_mount=host.FINANCE_AUDIT_BIND) != host.config_fingerprint(snapshot)


@pytest.mark.parametrize("change", [
    "wrong_mailbox", "enabled_false", "vendor_mapping", "account_mapping",
    "identity_subject", "tenant_mutation", "principal_mutation", "client_mutation", "detection_mutation",
    "different_reviewed_main",
])
def test_lori_activation_denies_expansion_or_unreviewed_policy(monkeypatch, change):
    m = _manifest()
    old, new = _policy_pair()
    after = deepcopy(new)
    reviewed = None
    if change == "wrong_mailbox":
        after["approved_mailboxes"] = ["someone-else@teamaot.com"]
    elif change == "enabled_false":
        after["enabled"] = False
    elif change == "vendor_mapping":
        after["vendor_mappings"] = [{"vendor_name": "not-reviewed"}]
    elif change == "account_mapping":
        after["account_mappings"] = [{"issuer": "not-reviewed"}]
    elif change == "identity_subject":
        after["service_identity"]["subject_id"] = "jason-other-service"
    elif change == "tenant_mutation":
        after["service_identity"]["microsoft_tenant_id"] = "foreign-tenant"
    elif change == "principal_mutation":
        after["service_identity"]["microsoft_object_id"] = "foreign-object"
    elif change == "client_mutation":
        after["service_identity"]["client_id"] = "client-other"
    elif change == "detection_mutation":
        after["detection_rules"]["subject_keywords"] = ["other"]
    elif change == "different_reviewed_main":
        reviewed = dict(after, daily_scan={"hour": 1})
    _git(monkeypatch, m, old, after, reviewed=reviewed)
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_(BYTES_NOT_EXACT|IDENTITY_OR_CONTENT_DRIFT)"):
        host.finance_lori_policy_environment(Path("/unused"), m)


@pytest.mark.parametrize("change", [
    "wrong_profile", "multi_target", "other_changed_paths", "standing_authority",
    "provider_writes",
])
def test_lori_activation_denies_other_profile_target_or_authority(monkeypatch, change):
    m = _manifest()
    if change == "wrong_profile":
        m["profile"] = "other-profile"
    elif change == "multi_target":
        m["targets"].append(dict(m["targets"][0], name="jason-mcp-pilot"))
    elif change == "other_changed_paths":
        m["projections"]["shared-core"]["changed_files"] = [
            host.FINANCE_LORI_SOURCE, "implementation/runtime_service/src/jason_runtime/provider_reads.py"
        ]
    elif change == "standing_authority":
        m["standing_authority"] = True
    elif change == "provider_writes":
        m["provider_writes_allowed"] = True
    m["scope_sha256"] = digest(co._scope(m))
    with pytest.raises(ScopedBackportDenied):
        host.finance_lori_policy_environment(Path("/unused"), m)


def test_no_new_policy_bytes_are_accepted_when_source_is_missing(monkeypatch):
    m = _manifest()
    monkeypatch.setattr(host.co, "_git", lambda *args: b"")
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_SOURCE_NOT_PINNED"):
        host.finance_lori_policy_environment(Path("/unused"), m)


def test_finance_policy_is_already_valid_and_no_mappings_activated():
    from jason_runtime.financial_document_discovery import validate_policy
    policy = json.loads(Path("config/financial-document-discovery-v1.json").read_text())
    assert validate_policy(policy)["enabled"] is True
    assert policy["approved_mailboxes"] == ["lori@teamaot.com"]
    assert policy["account_mappings"] == policy["vendor_mappings"] == []


def test_lori_policy_denies_equivalent_json_with_extra_bytes(monkeypatch):
    m = _manifest()
    old, new = _policy_pair()
    def foreign_bytes(_repo,*args):
        assert args[0] == "show"
        revision = args[1].split(":")[0]
        raw = json.dumps(old if revision == m["projections"]["shared-core"]["rollback_sha"]
                         else new, sort_keys=True).encode()
        if revision == m["projections"]["shared-core"]["candidate_sha"]:
            raw += b" "
        return raw
    monkeypatch.setattr(host.co, "_git", foreign_bytes)
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_BYTES_NOT_EXACT"):
        host.finance_lori_policy_environment(Path("/unused"), m)


def test_duplicate_json_keys_fail_closed_before_root_release(monkeypatch):
    m = _manifest()
    old, new = _policy_pair()

    def source(_repo, *args):
        revision = args[1].split(":")[0]
        if revision == m["projections"]["shared-core"]["rollback_sha"]:
            return json.dumps(old).encode()
        raw = json.dumps(new).encode()
        return raw.replace(b'"enabled": true', b'"enabled": true, "enabled": true', 1)
    monkeypatch.setattr(host.co, "_git", source)
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_SOURCE_NOT_PINNED"):
        host.finance_lori_policy_environment(Path("/unused"), m)


@pytest.mark.parametrize("mode", ["nested_only", "both", "already_on", "other_mailbox"])
def test_discovery_does_not_activate_attachment_identification(monkeypatch, mode):
    m = _manifest()
    old, new = _policy_pair()
    old, new = deepcopy(old), deepcopy(new)
    if mode == "other_mailbox":
        for policy in (old, new):
            policy["attachment_identification"]["mailboxes"] = ["someone-else@teamaot.com"]
    else:
        new["attachment_identification"]["enabled"] = True
        if mode == "nested_only":
            new["enabled"] = False
        if mode == "already_on":
            old["attachment_identification"]["enabled"] = True
    _git(monkeypatch, m, old, new)
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_"):
        host.finance_lori_policy_environment(Path("/unused"), m)


def _legacy_exact_policy_pair():
    current = Path(host.FINANCE_LORI_SOURCE).read_bytes()
    disabled_block = (b'  "attachment_identification": {\n'
                      b'    "enabled": false,\n'
                      b'    "mailboxes": [],\n'
                      b'    "invoice_keywords": ["invoice"]\n'
                      b'  },\n')
    assert current.count(disabled_block) == 1
    prior = current.replace(b'"enabled": true', b'"enabled": false', 1).replace(disabled_block, b"", 1)
    return prior, current


def _raw_git(monkeypatch, m, old, new, reviewed):
    def show(_repo, *args):
        assert args[0] == "show" and args[1].endswith(":" + host.FINANCE_LORI_SOURCE)
        revision = args[1].split(":")[0]
        return {
            m["projections"]["shared-core"]["rollback_sha"]: old,
            m["projections"]["shared-core"]["candidate_sha"]: new,
            m["protected_main_sha"]: reviewed,
        }[revision]
    monkeypatch.setattr(host.co, "_git", show)


def test_legacy_rollback_admits_only_exact_disabled_attachment_block(monkeypatch):
    m = _manifest()
    old, new = _legacy_exact_policy_pair()
    assert "attachment_identification" not in json.loads(old)
    assert json.loads(new)["attachment_identification"]["enabled"] is False
    _raw_git(monkeypatch, m, old, new, new)
    result = host.finance_lori_policy_environment(Path("/unused"), m)
    assert result == {"jason-runtime": {
        host.FINANCE_LORI_ENV_KEY: host.FINANCE_LORI_IMAGE_PATH,
        host.FINANCE_AUDIT_ENV_KEY: host.FINANCE_AUDIT_DB,
    }}


@pytest.mark.parametrize("change", [
    "active_attachment", "attachment_mailbox", "different_attachment_keyword",
    "other_mailbox", "schedule", "extra_key", "whitespace", "different_review",
])
def test_legacy_rollback_denies_any_other_difference(monkeypatch, change):
    m = _manifest()
    old, current = _legacy_exact_policy_pair()
    replacements = {
        "active_attachment": (b'    "enabled": false,', b'    "enabled": true,'),
        "attachment_mailbox": (b'"mailboxes": []', b'"mailboxes": ["other@teamaot.com"]'),
        "different_attachment_keyword": (b'["invoice"]', b'["statement"]'),
        "other_mailbox": (b'lori@teamaot.com', b'al@teamaot.com'),
        "schedule": (b'"hour": 17', b'"hour": 5'),
        "extra_key": (b'"schema_version": 1,', b'"schema_version": 1, "extra": false,'),
        "whitespace": (b'    "enabled": false,', b'     "enabled": false,'),
    }
    if change == "different_review":
        new, reviewed = current, current + b" "
    else:
        before, after = replacements[change]
        assert before in current
        new = current.replace(before, after)
        reviewed = new
    _raw_git(monkeypatch, m, old, new, reviewed)
    with pytest.raises(ScopedBackportDenied, match="FINANCE_LORI_POLICY_"):
        host.finance_lori_policy_environment(Path("/unused"), m)
