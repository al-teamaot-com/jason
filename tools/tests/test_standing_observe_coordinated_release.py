"""No generic standing authority: only exact active-AOT-human OBSERVE release."""
from copy import deepcopy

import pytest

from tools import scoped_backport_coordinated as co
from tools import scoped_backport_coordinated_root as root
from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import digest, ScopedBackportDenied


def reviewed_manifest():
    sha, baseline = "a" * 40, "b" * 40
    m = {
        "schema_version": "3.0", "profile": co.PROFILE,
        "repository": co.REPO, "protected_main_sha": "c" * 40,
        "reviewed_feature_sha": "c" * 40, "candidate_sha": sha,
        "rollback_sha": baseline, "release_id": "release-" + sha[:16],
        "release_policy_sha256": "d" * 64,
        "projections": {
            name: {"candidate_sha": sha if i == 0 else "e" * 40,
                   "rollback_sha": baseline if i == 0 else "f" * 40,
                   "snapshot_ref": "refs/heads/prep/aot-observe-" + name,
                   "changed_files": sorted(co.REVIEWED_CHANGED_PATHS | ({co.MCP_ISSUER_PATH} if name == "mcp" else set())),
                   "patch_sha256": "1" * 64}
            for i, name in enumerate(("runtime", "mcp"))
        },
        "targets": [
            {"name": target, "projection": projection,
             "candidate_image": "sha256:" + str(i+1) * 64,
             "rollback_image": "sha256:" + str(i+4) * 64,
             "rollback_revision": baseline if i == 0 else "f" * 40,
             "rollback_container_id": str(i+7) * 64}
            for i, (target, projection) in enumerate(zip(co.TARGETS, ("runtime", "mcp")))
        ],
        "protected_services": sorted(set(co.ALWAYS_PROTECTED) | (set(co.TARGET_ORDER) - set(co.TARGETS))),
        "provider_writes_allowed": False, "standing_authority": True,
    }
    m["scope_sha256"] = digest(co._scope(m))
    return m


def rewrite(m):
    m["scope_sha256"] = digest(co._scope(m))
    return m


def test_exact_two_component_source_bound_observe_profile_and_readonly_environment():
    m = reviewed_manifest()
    assert co.validate_manifest(m) == m
    assert co.source_environment(m) == {
        "jason-runtime": {co.ENVIRONMENT_KEY: co.ACTIVATION},
        "jason-mcp-pilot": {co.ENVIRONMENT_KEY: co.ACTIVATION},
    }
    e = root.eligibility_record(m)
    assert e["standing_authority"] is True
    assert e["provider_writes"] is False and e["owner_approval_recorded"] is False
    record = {
        "schema_version": "3.0", "manifest": m,
        "profile": {"schema_version": "3.0", "profile": m["profile"],
                    "allowed_targets": list(co.TARGETS),
                    "manifest_sha256": digest(m), "root_signed_approval_required": True,
                    "preserve_release_policy": True},
        "review_source_sha": "c" * 40, "eligibility": e,
    }
    assert host.validate_staged_offer(record)["eligibility"]["standing_authority"] is True


@pytest.mark.parametrize("change", (
    lambda m: m.update(profile="coordinated-core-release"),
    lambda m: m.update(provider_writes_allowed=True),
    lambda m: m.update(standing_authority=False),
    lambda m: m["targets"].append({**m["targets"][1], "name": "jason-teams-gateway"}),
    lambda m: m["targets"].pop(),
    lambda m: m["projections"]["runtime"]["changed_files"].append("tools/privileged.py"),
    lambda m: m["projections"]["runtime"]["changed_files"].remove(co.PROFILE_SOURCE),
    lambda m: m["projections"]["runtime"]["changed_files"].remove("implementation/connectors/datto_rmm/readonly_powershell.py"),
    lambda m: m["projections"]["mcp"]["changed_files"].remove(co.MCP_ISSUER_PATH),
    lambda m: m["projections"]["runtime"]["changed_files"].append(co.MCP_ISSUER_PATH),
    lambda m: m["projections"].update(extra=deepcopy(m["projections"]["runtime"])),
    lambda m: m.update(schema_version="2.0"),
))
def test_other_authority_or_scope_fails_closed(change):
    m = reviewed_manifest()
    change(m)
    if m["schema_version"] == "3.0":
        rewrite(m)
    with pytest.raises(ScopedBackportDenied):
        co.validate_manifest(m)


@pytest.mark.parametrize("doc", [
    {"schema_version": "1.0", "profile": "off"},
    {"schema_version": "1.0", "profile": "bounded-endpoint-observe-v1", "other": True},
    {"schema_version": "2.0", "profile": "bounded-endpoint-observe-v1"},
    {"schema_version": "1.0", "profile": "arbitrary-shell"},
    {}, None,
])
def test_no_unreviewed_activation_value(doc):
    with pytest.raises(ScopedBackportDenied):
        co.source_activated(doc)


def test_exact_approved_source_value():
    co.source_activated({"schema_version": "1.0", "profile": co.ACTIVATION})


def test_legacy_eligibility_has_no_new_authority_key():
    m = reviewed_manifest()
    m["standing_authority"] = False
    m["profile"] = "coordinated-core-release"
    rewrite(m)
    assert "standing_authority" not in root.eligibility_record(m)


def test_native_container_projection_sets_only_reviewed_env_and_no_uat_mount(monkeypatch):
    m = reviewed_manifest()
    instance = host.CoordinatedHost()
    instance.canary_environment = co.source_environment(m)
    monkeypatch.setattr(instance, "_target", lambda *args: None)
    monkeypatch.setattr(host, "required_container", lambda name: {"Mounts": []})
    for target in m["targets"]:
        argv = instance._args(m, target)
        env_value = co.ENVIRONMENT_KEY + "=" + co.ACTIVATION
        assert argv.count(env_value) == 1
        assert argv[argv.index(env_value) - 1] == "--set-env"
        assert argv.count("--set-env") == 1
        assert "--add-readonly-bind" not in argv
        assert argv[argv.index("--live") + 1] == target["name"]
        assert argv[argv.index("--source-revision") + 1] == m["projections"][target["projection"]]["candidate_sha"]


def test_source_config_validation_is_required_even_if_signed_scope_looks_valid(monkeypatch):
    """The profile must be ON inside both image sources and protected main."""
    from pathlib import Path
    import json
    m=reviewed_manifest()
    p={"schema_version":"3.0","profile":m["profile"],
       "allowed_targets":list(co.TARGETS),"manifest_sha256":digest(m),
       "root_signed_approval_required":True,"preserve_release_policy":True}
    def fake_git(_repo,*args):
        if args[:2] == ("remote","get-url"):
            return b"https://github.com/al-teamaot-com/jason.git"
        if args[:2] == ("ls-remote","origin"):
            return (m["protected_main_sha"] + "\trefs/heads/main\n").encode() if args[-1] == "refs/heads/main" else (
                m["projections"]["runtime"]["candidate_sha"]+"\t"+args[-1]+"\n").encode()
        if args[0] == "diff":
            if args[1] == "--no-renames":
                return ("\n".join(sorted(co.REVIEWED_CHANGED_PATHS))+"\n").encode()
            if args[1] == "--binary":
                return b"scope-patch"
        if args[0] == "show" and args[1].endswith(":"+co.PROFILE_SOURCE):
            return json.dumps({"schema_version":"1.0","profile":"off"}).encode()
        raise AssertionError(args)
    monkeypatch.setattr(co,"_git",fake_git)
    monkeypatch.setattr(co,"_ancestor",lambda *_:True)
    with pytest.raises(ScopedBackportDenied):
        co.source_admission(Path("/nonexistent-test-repo"),m,p)
