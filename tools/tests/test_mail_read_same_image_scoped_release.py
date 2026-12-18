"""AOT-only mail-read activation; no provider access, Docker or approvals."""
import hashlib
from copy import deepcopy
import pytest
from tools import scoped_backport_coordinated as co
from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import ScopedBackportDenied


def sample():
    emails = sorted(f"person{i:02}@teamaot.com" for i in range(19))
    digest = hashlib.sha256("\n".join(emails).encode()).hexdigest()
    live_image = "sha256:" + "1" * 64
    m = {
        "schema_version": "3.0", "profile": co.MAIL_PROFILE,
        "repository": "al-teamaot-com/jason",
        "protected_main_sha": "a" * 40, "reviewed_feature_sha": "a" * 40,
        "candidate_sha": "b" * 40, "rollback_sha": "a" * 40,
        "release_id": "release-" + "b" * 16,
        "release_policy_sha256": "2" * 64,
        "projections": {"mail": {
            "candidate_sha": "b" * 40, "rollback_sha": "a" * 40,
            "snapshot_ref": "refs/heads/prep/aot-mail-read-activation-20261207",
            "changed_files": [co.MAIL_SOURCE], "patch_sha256": "3" * 64,
        }},
        "targets": [{
            "name": "jason-runtime", "projection": "mail",
            "candidate_image": live_image, "rollback_image": live_image,
            "rollback_revision": "a" * 40, "rollback_container_id": "4" * 64,
        }],
        "protected_services": sorted(set(co.ALWAYS_PROTECTED)
                                     | (set(co.TARGET_ORDER) - {"jason-runtime"})),
        "provider_writes_allowed": False, "standing_authority": False,
        "mailbox_allowlist_sha256": digest,
    }
    m["scope_sha256"] = co.digest(co._scope(m))
    p = {
        "schema_version": "3.0", "profile": co.MAIL_PROFILE,
        "allowed_targets": ["jason-runtime"],
        "manifest_sha256": co.digest(m),
        "root_signed_approval_required": True,
        "preserve_release_policy": True,
        "approved_mailboxes": emails,
    }
    return m, p


def resign(m, p=None):
    m["scope_sha256"] = co.digest(co._scope(m))
    if p is not None:
        p["manifest_sha256"] = co.digest(m)


def test_exact_same_image_mail_release_uses_existing_typed_contract():
    m,p=sample()
    assert co.validate_manifest(m)==m
    assert co.validate_profile(p,m)==p
    assert co.expected_target_revision(m,m["targets"][0])=="a"*40
    assert co.source_environment(m,p)=={
        "jason-runtime": {co.MAIL_ENV_KEY: ",".join(p["approved_mailboxes"])}
    }
    mounts=co.mail_readonly_bindings(m)
    assert len(mounts)==2
    assert all(x[0]=="bind" and x[-1] is False for x in mounts)
    assert all(x[2].startswith("/run/jason-secrets/openbao/microsoft-mail/") for x in mounts)


def test_existing_mcp_container_can_receive_only_exact_same_image_mail_configuration(monkeypatch):
    # The MCP process handles ChatGPT reads independently of jason-runtime.
    # Reuse the existing one-target, same-image mail profile; do not extend
    # grants, alter protected peers, or introduce a second deployment path.
    m, p = sample()
    target = m["targets"][0]
    target["name"] = "jason-mcp-pilot"
    # Use the actual MCP image source revision as the immutable projection
    # rollback. This retains the original target/source-baseline equality.
    target["rollback_revision"] = "f" * 40
    m["rollback_sha"] = "f" * 40
    m["projections"]["mail"]["rollback_sha"] = "f" * 40
    target["candidate_image"] = "sha256:" + "5" * 64
    target["rollback_image"] = target["candidate_image"]
    m["protected_services"] = sorted(
        set(co.ALWAYS_PROTECTED)
        | (set(co.TARGET_ORDER) - {"jason-mcp-pilot"})
    )
    p["allowed_targets"] = ["jason-mcp-pilot"]
    resign(m, p)

    assert co.validate_manifest(m) == m
    assert co.validate_profile(p, m) == p
    assert co.source_environment(m, p) == {
        "jason-mcp-pilot": {
            co.MAIL_ENV_KEY: ",".join(p["approved_mailboxes"])
        }
    }
    assert co.expected_target_revision(m, target) == "f" * 40
    assert co.mail_readonly_bindings(m) == co.MAIL_MOUNTS
    assert len(co.MAIL_MOUNTS) == 2
    assert all(row[0] == "bind" and row[-1] is False for row in co.MAIL_MOUNTS)

    instance = object.__new__(host.CoordinatedHost)
    instance.canary_environment = co.source_environment(m, p)
    instance._target = lambda m, t: None
    instance._rollback_name = lambda name, m: "jason-mcp-pilot-rollback-test"
    monkeypatch.setattr(host, "required_container", lambda name: {"Mounts": []})
    args = instance._args(m, target)
    assert args.count("--set-env") == 1
    assert args.count("--add-readonly-bind") == 2
    assert args[args.index("--source-revision") + 1] == "f" * 40
    assert args[args.index("--image") + 1] == target["rollback_image"]
    assert "JASON_AUTOTASK_MUTATION_ENABLED=true" not in args


def test_mail_profile_cannot_expand_runtime_and_mcp_in_one_scope():
    m, p = sample()
    extra = deepcopy(m["targets"][0])
    extra["name"] = "jason-mcp-pilot"
    m["targets"].append(extra)
    m["protected_services"] = sorted(set(co.ALWAYS_PROTECTED)
                                    | (set(co.TARGET_ORDER) - {
                                        "jason-runtime", "jason-mcp-pilot"
                                    }))
    p["allowed_targets"] = ["jason-runtime", "jason-mcp-pilot"]
    resign(m, p)
    with pytest.raises(ScopedBackportDenied, match="MAIL_READ_TARGET_SCOPE"):
        co.validate_manifest(m)


def test_mcp_mail_target_preserves_original_source_baseline_rule():
    m, p = sample()
    m["targets"][0]["name"] = "jason-mcp-pilot"
    m["targets"][0]["rollback_revision"] = "f" * 40
    m["protected_services"] = sorted(
        set(co.ALWAYS_PROTECTED)
        | (set(co.TARGET_ORDER) - {"jason-mcp-pilot"})
    )
    p["allowed_targets"] = ["jason-mcp-pilot"]
    resign(m, p)
    # The MCP image label must match its own Git projection rollback;
    # a different but otherwise valid image label is not source evidence.
    with pytest.raises(ScopedBackportDenied, match="MAIL_READ_EXACT_IMAGE_OR_SOURCE_SCOPE"):
        co.validate_manifest(m)


def test_mcp_mail_target_rejects_changed_image_or_unapproved_profile():
    m, p = sample()
    target = m["targets"][0]
    target["name"] = "jason-mcp-pilot"
    target["rollback_revision"] = "f" * 40
    m["rollback_sha"] = "f" * 40
    m["projections"]["mail"]["rollback_sha"] = "f" * 40
    m["protected_services"] = sorted(
        set(co.ALWAYS_PROTECTED)
        | (set(co.TARGET_ORDER) - {"jason-mcp-pilot"})
    )
    p["allowed_targets"] = ["jason-mcp-pilot"]
    resign(m, p)
    assert co.validate_profile(p, m) == p
    target["candidate_image"] = "sha256:" + "a" * 64
    resign(m, p)
    with pytest.raises(ScopedBackportDenied, match="MAIL_READ_EXACT_IMAGE"):
        co.validate_manifest(m)


@pytest.mark.parametrize("mutation", [
    "duplicate", "uppercase", "foreign", "missing", "empty", "expanded",
])
def test_private_mailbox_list_rejects_unreviewed_values(mutation):
    m,p=sample()
    if mutation=="duplicate": p["approved_mailboxes"].append(p["approved_mailboxes"][0])
    if mutation=="uppercase": p["approved_mailboxes"][0]=p["approved_mailboxes"][0].upper()
    if mutation=="foreign": p["approved_mailboxes"][0]="other@foreign.invalid"
    if mutation=="missing": p["approved_mailboxes"].pop()
    if mutation=="empty": p["approved_mailboxes"]=[]
    if mutation=="expanded": p["new_env"]="JASON_AUTOTASK_MUTATION_ENABLED=true"
    with pytest.raises(ScopedBackportDenied):
        co.validate_profile(p,m)


@pytest.mark.parametrize("mutation", [
    "wrong-target", "different-image", "source-sprawl", "write",
    "standing", "wrong-hash", "extra",
])
def test_typed_mail_manifest_is_fail_closed(mutation):
    m,p=sample()
    t=m["targets"][0]
    if mutation=="wrong-target": t["name"]="jason-mcp-pilot"
    if mutation=="different-image": t["candidate_image"]="sha256:"+"f"*64
    if mutation=="source-sprawl": m["projections"]["mail"]["changed_files"].append("tools/debug.py")
    if mutation=="write": m["provider_writes_allowed"]=True
    if mutation=="standing": m["standing_authority"]=True
    if mutation=="wrong-hash": m["mailbox_allowlist_sha256"]="f"*64
    if mutation=="extra": m["arbitrary_env"]={"JASON_AUTOTASK_MUTATION_ENABLED":"true"}
    if mutation not in {"extra"}:
        resign(m,p)
    with pytest.raises(ScopedBackportDenied):
        if mutation=="wrong-hash":
            co.validate_profile(p,m)
        else:
            co.validate_manifest(m)


def test_no_other_profile_can_take_same_image_exception():
    m,p=sample()
    m["profile"]="generic-read-v1"
    del m["mailbox_allowlist_sha256"]
    resign(m)
    with pytest.raises(ScopedBackportDenied):
        co.validate_manifest(m)


def test_non_mail_profile_preserves_prior_source_revision_behavior():
    m,p=sample()
    m["profile"]="generic-read-v1"
    assert co.expected_target_revision(m,m["targets"][0])=="b"*40


def test_native_host_builds_exact_same_image_args_and_mounts(monkeypatch):
    m,p=sample()
    instance=object.__new__(host.CoordinatedHost)
    instance.canary_environment=co.source_environment(m,p)
    monkeypatch.setattr(instance,"_target",lambda m,t: None)
    monkeypatch.setattr(instance,"_rollback_name",lambda name,m: "jason-runtime-rollback-example")
    monkeypatch.setattr(host,"required_container",lambda name: {"Mounts":[]})
    args=instance._args(m,m["targets"][0])
    assert args.count("--add-readonly-bind")==2
    assert args.count("--set-env")==1
    assert args[args.index("--source-revision")+1]==m["targets"][0]["rollback_revision"]
    assert args[args.index("--image")+1]==m["targets"][0]["rollback_image"]
    assert "JASON_AUTOTASK_MUTATION_ENABLED=true" not in args


def test_native_config_fingerprint_binds_two_mounts():
    m,p=sample()
    container={
        "Config":{"Env":["JASON_SOURCE_REVISION="+"a"*40]},
        "HostConfig":{},
        "Mounts":[],
        "NetworkSettings":{"Networks":{}}
    }
    original=host.config_fingerprint(container)
    expected=host.config_fingerprint(
        container,
        environment=co.source_environment(m,p)["jason-runtime"],
        extra_mounts=co.mail_readonly_bindings(m),
    )
    assert original!=expected
    duplicate=deepcopy(container)
    duplicate["Mounts"]=[
        {"Type":v[0],"Source":v[1],"Destination":v[2],"RW":False}
        for v in co.mail_readonly_bindings(m)
    ]
    assert host.config_fingerprint(
        duplicate, environment=co.source_environment(m,p)["jason-runtime"],
        extra_mounts=co.mail_readonly_bindings(m),
    )==expected


def test_existing_conflicting_mail_credential_mount_fails_closed(monkeypatch):
    m,p=sample()
    instance=object.__new__(host.CoordinatedHost)
    instance.canary_environment=co.source_environment(m,p)
    monkeypatch.setattr(instance,"_target",lambda m,t: None)
    monkeypatch.setattr(instance,"_rollback_name",
                        lambda name,m: "jason-runtime-rollback-example")
    monkeypatch.setattr(host,"required_container", lambda name: {
        "Mounts":[{
            "Type":"bind", "Source":"/tmp/foreign-secret",
            "Destination":co.MAIL_MOUNTS[0][2], "RW":False,
        }]
    })
    with pytest.raises(ScopedBackportDenied, match="COORDINATED_MAIL_READ_MOUNT_CONFLICT"):
        instance._args(m,m["targets"][0])


@pytest.mark.parametrize("mismatch", [None, "tenant", "application", "count", "digest"])
def test_signed_mail_source_declaration_is_exact(monkeypatch, mismatch):
    """Native source admission must bind public source to the private signature."""
    import json
    from pathlib import Path

    m, p = sample()
    proof_diff = b"reviewed exact AOT mail declaration"
    m["projections"]["mail"]["patch_sha256"] = hashlib.sha256(proof_diff).hexdigest()
    resign(m, p)
    doc = {
        "schema_version": "1.0",
        "profile": co.MAIL_PROFILE,
        "tenant_id": co.MAIL_TENANT,
        "application_id": co.MAIL_APPLICATION,
        "approved_mailboxes_sha256": m["mailbox_allowlist_sha256"],
        "mailbox_count": len(p["approved_mailboxes"]),
    }
    if mismatch == "tenant":
        doc["tenant_id"] = "11111111-1111-1111-1111-111111111111"
    elif mismatch == "application":
        doc["application_id"] = "11111111-1111-1111-1111-111111111111"
    elif mismatch == "count":
        doc["mailbox_count"] = 18
    elif mismatch == "digest":
        doc["approved_mailboxes_sha256"] = "f" * 64

    def fake_git(_repo, *args):
        if args == ("remote", "get-url", "origin"):
            return b"https://github.com/al-teamaot-com/jason.git\n"
        if args == ("ls-remote", "origin", "refs/heads/main"):
            return (m["protected_main_sha"] + "\trefs/heads/main\n").encode()
        if args == ("ls-remote", "origin", "refs/heads/prep/aot-mail-read-activation-20261207"):
            return (m["candidate_sha"] + "\trefs/heads/prep/aot-mail-read-activation-20261207\n").encode()
        if args[:3] == ("diff", "--no-renames", "--name-only"):
            return (co.MAIL_SOURCE + "\n").encode()
        if args[:2] == ("diff", "--binary"):
            return proof_diff
        if len(args) == 2 and args[0] == "show" and args[1].endswith(":" + co.MAIL_SOURCE):
            return json.dumps(doc).encode()
        raise AssertionError("Unexpected read-only Git query: " + str(args))

    monkeypatch.setattr(co, "_git", fake_git)
    monkeypatch.setattr(co, "_ancestor", lambda *_args: True)
    if mismatch is None:
        assert co.source_admission(Path("."), m, p)["status"] == (
            "coordinated_source_admitted_not_production_eligible"
        )
    else:
        with pytest.raises(ScopedBackportDenied, match="MAIL_READ_PUBLIC_DECLARATION_DRIFT"):
            co.source_admission(Path("."), m, p)
