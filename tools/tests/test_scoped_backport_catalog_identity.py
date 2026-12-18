"""Bounded catalog configuration admission; no provider, Docker or Root effects."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from tools import scoped_backport_coordinated as co
from tools import scoped_backport_coordinated_host as host
from tools.scoped_backport_release import ScopedBackportDenied, digest
from tools.tests.test_scoped_backport_coordinated import manifest as make_manifest, normal_profile
from tools.tests.test_scoped_backport_coordinated_host import container, host_fixture


def _manifest():
    m = make_manifest(("jason-runtime",))
    m.update(schema_version="3.0", profile=host.CATALOG_IDENTITY_PROFILE,
             release_policy_sha256="a" * 64)
    m.pop("freeze_sha256")
    m["projections"]["shared-core"]["changed_files"] = sorted(host.CATALOG_IDENTITY_PATHS)
    m["scope_sha256"] = digest(co._scope(m))
    return co.validate_manifest(m)


def _declaration():
    return Path(host.CATALOG_IDENTITY_SOURCE).read_bytes()


def _source(monkeypatch, m, *, declaration=None, reviewed=None, runtime_drift=False):
    candidate = m["projections"]["shared-core"]["candidate_sha"]
    raw = _declaration() if declaration is None else declaration
    def show(_repo, *args):
        assert args[0] == "show"
        revision, path = args[1].split(":", 1)
        assert revision in {candidate, m["protected_main_sha"]}
        if path == host.CATALOG_IDENTITY_SOURCE:
            return raw if revision == candidate or reviewed is None else reviewed
        assert path == host.CATALOG_IDENTITY_RUNTIME
        return b"reviewed connector\n" + (b"drift" if runtime_drift and revision == candidate else b"")
    monkeypatch.setattr(co, "_git", show)
    return show


def test_exact_catalog_declaration_only_sets_one_runtime_value(monkeypatch):
    m = _manifest()
    _source(monkeypatch, m)
    values = host.catalog_identity_environment(Path("/unused"), m)
    assert values == {"jason-runtime": {"JASON_AUTOTASK_CATALOG_AUTH_MODE": "jason_managed"}}
    h = host_fixture(monkeypatch, m)
    h.canary_environment = values
    args = h._args(m, m["targets"][0])
    assert args.count("--set-env") == 1
    assert args[args.index("--set-env") + 1] == "JASON_AUTOTASK_CATALOG_AUTH_MODE=jason_managed"
    assert "--add-readonly-bind" not in args


@pytest.mark.parametrize("change", [
    "profile", "schema", "target", "multiple_targets", "unrelated_path",
    "missing_declaration_delta", "standing_authority", "provider_authority",
])
def test_catalog_scope_cannot_expand(monkeypatch, change):
    m = _manifest()
    if change == "profile":
        m["profile"] = "ordinary-release"
    elif change == "schema":
        m["schema_version"] = "2.0"
        m["freeze_sha256"] = m.pop("release_policy_sha256")
    elif change == "target":
        m["targets"][0]["name"] = "jason-mcp-pilot"
        m["protected_services"] = sorted(set(co.ALWAYS_PROTECTED) | (set(co.TARGET_ORDER) - {"jason-mcp-pilot"}))
    elif change == "multiple_targets":
        m["targets"].append(dict(m["targets"][0], name="jason-mcp-pilot"))
        m["protected_services"] = sorted(set(co.ALWAYS_PROTECTED) | {"jason-teams-gateway"})
    elif change == "unrelated_path":
        m["projections"]["shared-core"]["changed_files"].append("tools/unreviewed.py")
    elif change == "missing_declaration_delta":
        m["projections"]["shared-core"]["changed_files"].remove(host.CATALOG_IDENTITY_SOURCE)
    elif change == "standing_authority":
        m["standing_authority"] = True
    else:
        m["provider_writes_allowed"] = True
    m["scope_sha256"] = digest(co._scope(m))
    monkeypatch.setattr(co, "_git", lambda *args: pytest.fail("source read before scope rejection"))
    with pytest.raises(ScopedBackportDenied):
        host.catalog_identity_environment(Path("/unused"), m)


@pytest.mark.parametrize("change", [
    {"catalog_auth_mode": "impersonated"}, {"catalog_auth_mode": "unknown"},
    {"catalog_auth_mode": True}, {"component": "jason-mcp-pilot"},
    {"schema_version": "2.0"}, {"profile": "other-profile"},
    {"environment": {"UNREVIEWED_KEY": "true"}}, {"provider_writes_allowed": True},
])
def test_catalog_configuration_rejects_other_values_or_fields(monkeypatch, change):
    m = _manifest()
    value = json.loads(_declaration())
    value.update(change)
    _source(monkeypatch, m, declaration=json.dumps(value).encode())
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IDENTITY_CONFIGURATION"):
        host.catalog_identity_environment(Path("/unused"), m)


@pytest.mark.parametrize("raw", [b"{}", b"[]", b"{", b"null", b"\xff",
    b'{"schema_version":"1.0","schema_version":"1.0","profile":"aot-autotask-catalog-service-identity-v1","component":"jason-runtime","catalog_auth_mode":"jason_managed"}',
])
def test_malformed_missing_or_duplicate_configuration_fails_closed(monkeypatch, raw):
    m = _manifest()
    _source(monkeypatch, m, declaration=raw)
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IDENTITY_CONFIGURATION"):
        host.catalog_identity_environment(Path("/unused"), m)


@pytest.mark.parametrize("fault", ["empty", "oversize", "git_failure", "review_drift", "implementation_drift"])
def test_catalog_requires_available_exact_reviewed_source(monkeypatch, fault):
    m = _manifest()
    options = {}
    if fault == "empty": options["declaration"] = b""
    if fault == "oversize": options["declaration"] = b" " * 4097
    if fault == "review_drift": options["reviewed"] = _declaration() + b" "
    if fault == "implementation_drift": options["runtime_drift"] = True
    _source(monkeypatch, m, **options)
    if fault == "git_failure":
        def missing(*args):
            raise subprocess.CalledProcessError(128, ["git", "show"])
        monkeypatch.setattr(co, "_git", missing)
    with pytest.raises(ScopedBackportDenied, match="CATALOG_IDENTITY_(SOURCE_NOT_PINNED|DECLARATION_DRIFT|IMPLEMENTATION_DRIFT)"):
        host.catalog_identity_environment(Path("/unused"), m)


@pytest.mark.parametrize("selected", [True, False])
def test_native_stage_selects_only_explicit_catalog_profile_and_records_exact_fingerprints(monkeypatch, selected):
    m = _manifest()
    if not selected:
        m["profile"] = "ordinary-release"
        m["scope_sha256"] = digest(co._scope(m))
    source = _source(monkeypatch, m)
    h = host_fixture(monkeypatch, m)
    h.active_profile = normal_profile(m)
    h.active_review_sha = "b" * 40
    h.policy = {"source_sha": "c" * 40}
    monkeypatch.setattr(h, "_require_current_staged_scope", lambda: None)
    monkeypatch.setattr(h, "_frozen", lambda _: None)
    monkeypatch.setattr(host, "trusted_directory", lambda _: None)
    monkeypatch.setattr(host, "require_normal_deployment_enabled", lambda *args: None)
    monkeypatch.setattr(host.readback, "verify_live", lambda: {"previous": "unchanged"})
    monkeypatch.setattr(host.readback, "inspect_components", lambda: {"protected": "unchanged"})
    monkeypatch.setattr(co, "source_admission", lambda *args: None)
    monkeypatch.setattr(co, "_ancestor", lambda *args: True)
    review = {"manifest_sha256": digest(m), "scope_sha256": m["scope_sha256"],
              "profile": m["profile"], "candidate_sha": m["candidate_sha"],
              "schema_version": "3.0", "production_authority": False}
    def git(repo, *args):
        if args == ("remote", "get-url", "origin"): return b"https://github.com/al-teamaot-com/jason.git\n"
        if args == ("rev-parse", "--is-bare-repository"): return b"true\n"
        if args[0] == "ls-remote": return (m["protected_main_sha"] + " refs/heads/main\n").encode()
        if args[0] == "show" and args[1].endswith(":config/coordinated-scoped-release-review.json"):
            return json.dumps(review).encode()
        return source(repo, *args)
    monkeypatch.setattr(co, "_git", git)
    target = m["targets"][0]
    original = container("jason-runtime", target["rollback_image"], target["rollback_revision"], target["rollback_container_id"])
    before = deepcopy(original)
    monkeypatch.setattr(host, "required_container", lambda _: original)
    monkeypatch.setattr(host, "inspect_container", lambda _: None)
    calls = []
    def run(*args, **kwargs):
        calls.append(args)
        if args[:3] == ("docker", "image", "inspect"):
            image = args[3]
            revision = m["candidate_sha"] if image == target["candidate_image"] else target["rollback_revision"]
            data = [{"Id": image, "Config": {"Labels": {"org.opencontainers.image.revision": revision}}}]
            return SimpleNamespace(returncode=0, stdout=json.dumps(data).encode())
        return SimpleNamespace(returncode=0, stdout=b"PREFLIGHT=PASS")
    monkeypatch.setattr(host, "run", run)
    h.freshly_validate_live_scope(m)
    assert original == before
    assert h.original_configs["jason-runtime"] == host.config_fingerprint(before)
    expected = {host.CATALOG_IDENTITY_ENV_KEY: "jason_managed"} if selected else None
    assert h.candidate_configs["jason-runtime"] == host.config_fingerprint(before, environment=expected)
    assert h.canary_environment == ({"jason-runtime": expected} if selected else {})
    preflight = next(args for args in calls if "--preflight" in args)
    assert preflight.count("--set-env") == int(selected)
    assert "--add-readonly-bind" not in preflight
    assert not any(args[:2] in (("docker", "run"), ("docker", "stop"), ("docker", "restart")) for args in calls)


@pytest.mark.parametrize("previous_mode", [None, "impersonated"])
def test_rollback_requires_original_catalog_configuration_not_candidate_setting(monkeypatch, previous_mode):
    m = _manifest()
    target = m["targets"][0]
    original = container("jason-runtime", target["rollback_image"], target["rollback_revision"], target["rollback_container_id"])
    if previous_mode is not None:
        original["Config"]["Env"].append(host.CATALOG_IDENTITY_ENV_KEY + "=" + previous_mode)
    fingerprint = host.config_fingerprint(original)
    h = host_fixture(monkeypatch, m)
    monkeypatch.setattr(h, "_journal", lambda _: {"original_configs": {"jason-runtime": fingerprint}})
    monkeypatch.setattr(host, "required_container", lambda _: original)
    calls = []
    monkeypatch.setattr(host, "run", lambda *args, **kwargs: (calls.append(args) or SimpleNamespace(returncode=0)))
    h.verify_rollback(m)
    assert len(calls) == 1
    original["Config"]["Env"] = [entry for entry in original["Config"]["Env"] if not entry.startswith(host.CATALOG_IDENTITY_ENV_KEY + "=")]
    original["Config"]["Env"].append(host.CATALOG_IDENTITY_ENV_KEY + "=jason_managed")
    with pytest.raises(ScopedBackportDenied, match="COORDINATED_ROLLBACK_IDENTITY_DRIFT"):
        h.verify_rollback(m)
    assert len(calls) == 1
