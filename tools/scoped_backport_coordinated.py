#!/usr/bin/env python3
"""Versioned coordinated profile extension of the native scoped-backport controller.

No CLI or production host implementation lives here. The root-installed
controller must independently pin the profile and manifest, attest its own
immutable source, and provide the existing durable native transaction ports.
The legacy M365 v1 source, policy, and dispatch remain unchanged.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Protocol

from implementation.kernel.signed_owner_release_v2 import (
    OwnerReleaseProofDenied, verify_exact_owner_release,
)
from tools.scoped_backport_release import (
    REPO, _ORIGIN, _git, _ancestor, canonical, digest, require_sha,
    require_hash, require_image, deny,
)

# Fixed native container identities, not a caller-selected shell/command API.
# Additional environment or mount operations need a separately reviewed typed
# operation profile. They are intentionally NOT accepted by this first profile.
TARGET_ORDER = ("jason-runtime", "jason-mcp-pilot", "jason-teams-gateway")
ALWAYS_PROTECTED = ("jason-pmv4-ticket-core", "jason-pmv4-shadow-gateway", "openbao")
SHADOW = "jason-pmv4-shadow-gateway"
TARGET_FIELDS = {
    "name", "projection", "candidate_image", "rollback_image",
    "rollback_revision", "rollback_container_id",
}
PROJECTION_FIELDS = {
    "candidate_sha", "rollback_sha", "snapshot_ref", "changed_files",
    "patch_sha256",
}
MANIFEST_FIELDS = {
    "schema_version", "profile", "repository", "protected_main_sha",
    "reviewed_feature_sha", "candidate_sha", "rollback_sha", "release_id",
    "freeze_sha256", "projections", "targets", "protected_services",
    "provider_writes_allowed", "standing_authority", "scope_sha256",
}
PROFILE_FIELDS = {
    "schema_version", "profile", "allowed_targets", "manifest_sha256",
    "root_signed_approval_required", "preserve_freeze",
}
NORMAL_MANIFEST_FIELDS = (MANIFEST_FIELDS - {"freeze_sha256"}) | {"release_policy_sha256"}
NORMAL_PROFILE_FIELDS = (PROFILE_FIELDS - {"preserve_freeze"}) | {"preserve_release_policy"}

# One typed, source-reviewed AOT mail-read configuration-only activation.
# The mailbox addresses stay in the root-private profile; public Git stores
# only their canonical SHA-256. All other profiles still require distinct images.
AWS_INVOICE_PROFILE = "aws-invoice-summary-runtime-v1"
AWS_INVOICE_FIELDS = NORMAL_MANIFEST_FIELDS | {"aws_admission_sha256", "aws_profile_sha256"}
AWS_INVOICE_FILES = {
    "implementation/connectors/aws/roles_anywhere_read.py",
    "implementation/connectors/tests/test_aws_roles_anywhere_read.py",
    "implementation/runtime_service/src/jason_runtime/aws_read_activation.py",
    "implementation/runtime_service/src/jason_runtime/composition.py",
    "implementation/runtime_service/src/jason_runtime/main.py",
    "implementation/runtime_service/tests/test_aws_read_activation.py",
}
MAIL_PROFILE = "aot-mail-read-config-only-v1"
MAIL_SOURCE = "config/aot-mail-read-activation.json"
MAIL_TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
MAIL_APPLICATION = "e2d95e8d-ff6b-4d51-b2f0-290cdbc42864"
MAIL_ENV_KEY = "JASON_MICROSOFT_MAIL_APPROVED_MAILBOXES"
MAIL_MANIFEST_FIELDS = NORMAL_MANIFEST_FIELDS | {"mailbox_allowlist_sha256"}
MAIL_PROFILE_FIELDS = NORMAL_PROFILE_FIELDS | {"approved_mailboxes"}
MAIL_MOUNTS = (
    ("bind",
     "/opt/jason/bootstrap/secrets/openbao/microsoft-graph-mail-read-approle/role-id",
     "/run/jason-secrets/openbao/microsoft-mail/role_id", False),
    ("bind",
     "/opt/jason/bootstrap/secrets/openbao/microsoft-graph-mail-read-approle/secret-id",
     "/run/jason-secrets/openbao/microsoft-mail/secret_id", False),
)
_REF = re.compile(r"refs/heads/prep/[a-z0-9-]{5,100}\Z")
_SLUG = re.compile(r"[a-z][a-z0-9-]{2,63}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")

# Typed, source-bound authority expansion, never a generic new script grant.
PROFILE = "aot-standing-endpoint-observe-v1"
ACTIVATION = "bounded-endpoint-observe-v1"
PROFILE_SOURCE = "config/aot-technician-diagnostic-read-profile.json"
ENVIRONMENT_KEY = "JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE"
TARGETS = ("jason-runtime", "jason-mcp-pilot")

# Exact bounded scope from merged #2906 + #2909, as reviewed. Historical
# projection scripts can retain their baseline-specific unrelated code. These
# paths cannot become a generic release API or arbitrary host mutation input.
REVIEWED_CHANGED_PATHS = frozenset({
    PROFILE_SOURCE,
    "docs/operations/AOT-Technician-Standing-Read-Access-Policy-20261028.md",
    "implementation/connectors/datto_rmm/readonly_powershell.py",
    "implementation/connectors/tests/test_datto_rmm_readonly_powershell.py",
    "implementation/orchestrator/provider_read_authority.py",
    "implementation/runtime_service/src/jason_runtime/aot_operational_read_authority.py",
    "implementation/runtime_service/src/jason_runtime/composition.py",
    "implementation/runtime_service/src/jason_runtime/datto_component_scope.py",
    "implementation/runtime_service/tests/test_aot_operational_read_authority.py",
    "implementation/runtime_service/tests/test_datto_powershell_read.py",
    "implementation/runtime_service/tests/test_datto_powershell_readonly_classification.py",
    "infrastructure/jason-runtime/production-deploy.sh",
    "infrastructure/jason-mcp/production-deploy.sh",
    "tools/aot_technician_diagnostic_read_profile.py",
    "tools/tests/test_aot_technician_diagnostic_release_profile.py",
})
MCP_ISSUER_PATH = "implementation/mcp_service/src/jason_mcp/release_approval_request.py"
REVIEWED_TARGET_PATHS = {
    "jason-runtime": REVIEWED_CHANGED_PATHS,
    "jason-mcp-pilot": REVIEWED_CHANGED_PATHS | {MCP_ISSUER_PATH},
}


# Exact reviewed local reader only. Reuse the existing signed coordinated
# transaction; there is no caller-selected environment override or grant.
READER_PROFILE = "aot-local-universal-reader-v1"
READER_ROLLBACK = "1c9533d52d93e343628d7f77cc0437778c9e5e08"
READER_TREE = "aa0fdea97368995588167121f883a05c01ea2083"
READER_PATCH = "dc0c716a0b0c34b0b8adabd76515fd3675574803e147f6eaa1250d58d3ebcd4c"
READER_FEATURES = (
    "9771ba7948d44937eee4acf07929d23037a03df7",
    "052e49746d8cd5762f7ae6b4f8a999902439f6ee",
)
READER_SOURCE = "config/universal-query-activation.json"
READER_ENV_KEY = "JASON_UNIVERSAL_QUERY_ENABLED"
READER_CHANGED_PATHS = frozenset({
    '.github/workflows/conversation-experience.yml',
    'config/universal-query-activation.json',
    'implementation/orchestrator/dynamic_conversation_intent.py',
    'implementation/orchestrator/model_runtime_adapter.py',
    'implementation/orchestrator/ollama_reasoning.py',
    'implementation/orchestrator/open_world_discovery.py',
    'implementation/orchestrator/open_world_enrichment.py',
    'implementation/orchestrator/open_world_evidence_materialization.py',
    'implementation/orchestrator/open_world_execution.py',
    'implementation/orchestrator/open_world_query_planning.py',
    'implementation/orchestrator/open_world_schema.py',
    'implementation/orchestrator/open_world_selector_grounding.py',
    'implementation/orchestrator/open_world_semantic_mapping.py',
    'implementation/orchestrator/open_world_teams_query_flow.py',
    'implementation/orchestrator/provider_read_capability_catalog.py',
    'implementation/orchestrator/resource_capability_catalog.py',
    'implementation/orchestrator/tests/test_model_runtime_adapter.py',
    'implementation/orchestrator/tests/test_ollama_reasoning.py',
    'implementation/runtime_service/src/jason_runtime/composition.py',
    'implementation/runtime_service/src/jason_runtime/conversation_experience_cutover.py',
    'implementation/runtime_service/tests/test_conversation_experience_cutover.py',
    'implementation/runtime_service/tests/test_local_reader_routing.py',
    'infrastructure/jason-runtime/production-deploy.sh',
    'tools/tests/test_autotask_release_deploy_profile.py',
})
READER_DECLARATION = {
    "schema_version": "1.1", "profile": "aot-internal-read-v1",
    "provider_ids": ["autotask", "datto_rmm"],
}


def require_reader_scope(manifest: Mapping) -> None:
    if (manifest.get("schema_version") != "3.0"
            or manifest.get("profile") != READER_PROFILE
            or manifest.get("standing_authority") is not False
            or manifest.get("provider_writes_allowed") is not False
            or manifest.get("reviewed_feature_sha") != READER_FEATURES[-1]
            or manifest.get("rollback_sha") != READER_ROLLBACK
            or len(manifest.get("targets", ())) != 1
            or manifest["targets"][0].get("name") != "jason-runtime"
            or manifest["targets"][0].get("rollback_revision") != READER_ROLLBACK
            or len(manifest.get("projections", {})) != 1):
        deny("LOCAL_READER_EXACT_SCOPE")
    projection = manifest["projections"].get(manifest["targets"][0].get("projection"))
    if (not isinstance(projection, Mapping)
            or projection.get("rollback_sha") != READER_ROLLBACK
            or set(projection.get("changed_files", ())) != READER_CHANGED_PATHS):
        deny("LOCAL_READER_EXACT_PROJECTION")


def require_reader_source(repo: Path, manifest: Mapping) -> None:
    require_reader_scope(manifest)
    if not all(_ancestor(repo, feature, manifest["protected_main_sha"])
               for feature in READER_FEATURES):
        deny("LOCAL_READER_REVIEWED_FEATURE_NOT_PROTECTED")
    candidate = manifest["candidate_sha"]
    if _git(repo, "rev-parse", candidate + "^{tree}").decode().strip() != READER_TREE:
        deny("LOCAL_READER_SOURCE_TREE")
    patch = _git(repo, "diff", "--binary", "--full-index", READER_ROLLBACK, candidate)
    if sha256(patch).hexdigest() != READER_PATCH:
        deny("LOCAL_READER_SOURCE_PATCH")
    for revision in (candidate, manifest["protected_main_sha"]):
        try:
            doc = json.loads(_git(repo, "show", revision + ":" + READER_SOURCE))
        except (ValueError, UnicodeError):
            deny("LOCAL_READER_SOURCE_DECLARATION")
        if doc != READER_DECLARATION:
            deny("LOCAL_READER_SOURCE_DECLARATION")


def reader_environment(manifest: Mapping) -> dict[str, dict[str, str]]:
    require_reader_scope(manifest)
    return {"jason-runtime": {READER_ENV_KEY: "true"}}


def require_observe_scope(manifest: Mapping) -> None:
    """Fail closed on every new standing-authority profile except this one.

    Reject identity expansion outside existing AOT authenticated-human OBSERVE,
    writes, extra services, changed scope paths, or unsolicited grants. The
    actual Root controller separately verifies private manifest, signed Owner
    decision, source exactness, candidate images and rollback containers.
    """
    if (
        manifest.get("schema_version") != "3.0"
        or manifest.get("profile") != PROFILE
        or manifest.get("standing_authority") is not True
        or manifest.get("provider_writes_allowed") is not False
        or tuple(t.get("name") for t in manifest.get("targets", ())) != TARGETS
        or not isinstance(manifest.get("projections"), dict)
        or len(manifest["projections"]) != len(TARGETS)
    ):
        deny("STANDING_OBSERVE_RELEASE_SCOPE_NOT_APPROVED")
    for target in manifest["targets"]:
        projection = manifest["projections"].get(target.get("projection"))
        expected = REVIEWED_TARGET_PATHS[target["name"]]
        if not isinstance(projection, dict) or set(projection.get("changed_files", ())) != expected:
            deny("STANDING_OBSERVE_PROJECTION_NOT_EXACT")


def source_activated(doc: Mapping) -> None:
    if (not isinstance(doc, Mapping) or set(doc) != {"schema_version", "profile"}
            or doc.get("schema_version") != "1.0" or doc.get("profile") != ACTIVATION):
        deny("STANDING_OBSERVE_SOURCE_NOT_ACTIVATED")


def _mail_scope(manifest: Mapping) -> None:
    if (manifest.get("schema_version") != "3.0"
            or manifest.get("profile") != MAIL_PROFILE
            or manifest.get("standing_authority") is not False
            or manifest.get("provider_writes_allowed") is not False
            or len(manifest.get("targets", ())) != 1
            or manifest["targets"][0].get("name")
                not in ("jason-runtime", "jason-mcp-pilot")
            or len(manifest.get("projections", {})) != 1):
        deny("MAIL_READ_TARGET_SCOPE")
    target = manifest["targets"][0]
    projection = manifest["projections"].get(target.get("projection"))
    if (not isinstance(projection, Mapping)
            or projection.get("changed_files") != [MAIL_SOURCE]
            or target.get("candidate_image") != target.get("rollback_image")
            or target.get("rollback_revision") != projection.get("rollback_sha")
            or not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get("mailbox_allowlist_sha256", "")))):
        deny("MAIL_READ_EXACT_IMAGE_OR_SOURCE_SCOPE")


def _mailbox_addresses(profile: Mapping) -> list[str]:
    addresses = profile.get("approved_mailboxes")
    if (not isinstance(addresses, list) or not 1 <= len(addresses) <= 100
            or any(not isinstance(x, str) or not x
                   or x != x.strip().lower() or x.count("@") != 1
                   or any(ch in x for ch in ("\r", "\n", ",", " ", "\x00"))
                   or not x.split("@")[0] or "." not in x.split("@")[1]
                   for x in addresses)
            or addresses != sorted(set(addresses))):
        deny("MAIL_READ_APPROVED_MAILBOX_LIST")
    return addresses


def mail_readonly_bindings(manifest: Mapping) -> tuple[tuple, ...]:
    _mail_scope(manifest)
    return MAIL_MOUNTS


def expected_target_revision(manifest: Mapping, target: Mapping) -> str:
    if manifest.get("profile") == MAIL_PROFILE:
        _mail_scope(manifest)
        return target["rollback_revision"]
    return manifest["projections"][target["projection"]]["candidate_sha"]


def source_environment(manifest: Mapping,
                       profile: Mapping | None = None) -> dict[str, dict[str, str]]:
    if manifest.get("profile") == MAIL_PROFILE:
        validate_profile(profile, manifest)
        return {manifest["targets"][0]["name"]:
                {MAIL_ENV_KEY: ",".join(_mailbox_addresses(profile))}}
    require_observe_scope(manifest)
    return {name: {ENVIRONMENT_KEY: ACTIVATION} for name in TARGETS}



def _exact(obj: Any, fields: set[str], code: str) -> None:
    if not isinstance(obj, Mapping) or set(obj) != fields:
        deny(code)


def binding_field(m: Mapping[str, Any]) -> str:
    if m.get("schema_version") == "2.0":
        return "freeze_sha256"
    if m.get("schema_version") == "3.0":
        return "release_policy_sha256"
    deny("COORDINATED_BINDING_VERSION")


def binding(m: Mapping[str, Any]) -> dict[str, str]:
    field = binding_field(m)
    return {field: m[field]}


def proof_binding(m: Mapping[str, Any]) -> dict[str, str]:
    field = binding_field(m)
    return {"expected_" + field: m[field]}


def _scope(m: Mapping[str, Any]) -> dict[str, Any]:
    fields = (AWS_INVOICE_FIELDS if m.get("profile") == AWS_INVOICE_PROFILE
              else MAIL_MANIFEST_FIELDS if m.get("profile") == MAIL_PROFILE
              else NORMAL_MANIFEST_FIELDS if m.get("schema_version") == "3.0"
              else MANIFEST_FIELDS)
    return {k: m[k] for k in fields - {"scope_sha256"}}


def _names(names: Any) -> tuple[str, ...]:
    if not isinstance(names, list) or not names or not all(isinstance(x, str) for x in names):
        deny("COORDINATED_TARGET_LIST")
    result = tuple(names)
    if result != tuple(n for n in TARGET_ORDER if n in result):
        deny("COORDINATED_TARGET_ORDER_OR_SCOPE")
    return result


def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    fields = (AWS_INVOICE_FIELDS if isinstance(manifest, Mapping) and manifest.get("profile") == AWS_INVOICE_PROFILE
              else MAIL_MANIFEST_FIELDS if isinstance(manifest, Mapping) and manifest.get("profile") == MAIL_PROFILE
              else NORMAL_MANIFEST_FIELDS if isinstance(manifest, Mapping) and manifest.get("schema_version") == "3.0"
              else MANIFEST_FIELDS)
    _exact(manifest, fields, "COORDINATED_MANIFEST_SCHEMA")
    m = dict(manifest)
    if (
        m["schema_version"] not in ("2.0", "3.0") or m["repository"] != REPO
        or not isinstance(m["profile"], str) or not _SLUG.fullmatch(m["profile"])
        or m["provider_writes_allowed"] is not False
        or type(m["standing_authority"]) is not bool
    ):
        deny("COORDINATED_MANIFEST_AUTHORITY")
    for key in ("protected_main_sha", "reviewed_feature_sha", "candidate_sha", "rollback_sha"):
        require_sha(m[key], key.upper())
    if m["candidate_sha"] == m["rollback_sha"]:
        deny("COORDINATED_SAME_REVISION")
    if m["release_id"] != "release-" + m["candidate_sha"][:16]:
        deny("COORDINATED_RELEASE_ID")
    if m["profile"] == AWS_INVOICE_PROFILE and m["schema_version"] != "3.0":
        deny("AWS_INVOICE_RELEASE_VERSION")
    require_hash(m[binding_field(m)], "EXACT_RELEASE_POLICY_BINDING")
    require_hash(m["scope_sha256"], "SCOPE")
    projections = m["projections"]
    if not isinstance(projections, dict) or not 1 <= len(projections) <= len(TARGET_ORDER):
        deny("COORDINATED_PROJECTIONS")
    for name, p in projections.items():
        if not isinstance(name, str) or not _SLUG.fullmatch(name):
            deny("COORDINATED_PROJECTION_ID")
        _exact(p, PROJECTION_FIELDS, "COORDINATED_PROJECTION_SCHEMA")
        require_sha(p["candidate_sha"], "PROJECTION_CANDIDATE")
        require_sha(p["rollback_sha"], "PROJECTION_ROLLBACK")
        require_hash(p["patch_sha256"], "PROJECTION_PATCH")
        if (p["candidate_sha"] == p["rollback_sha"]
                or not isinstance(p["snapshot_ref"], str)
                or not _REF.fullmatch(p["snapshot_ref"])):
            deny("COORDINATED_PROJECTION_LINEAGE")
        paths = p["changed_files"]
        if (not isinstance(paths, list) or not 1 <= len(paths) <= 2000
                or not all(isinstance(x, str) and x and "\x00" not in x
                           and "\\" not in x and "\n" not in x
                           and not PurePosixPath(x).is_absolute()
                           and ".." not in PurePosixPath(x).parts
                           and str(PurePosixPath(x)) == x for x in paths)
                or paths != sorted(set(paths))):
            deny("COORDINATED_CHANGED_PATHS")
    if not isinstance(m["targets"], list) or not m["targets"]:
        deny("COORDINATED_TARGETS")
    for t in m["targets"]:
        _exact(t, TARGET_FIELDS, "COORDINATED_TARGET_SCHEMA")
        if t["name"] not in TARGET_ORDER or t["projection"] not in projections:
            deny("COORDINATED_UNKNOWN_TARGET")
        require_image(t["candidate_image"], "CANDIDATE")
        require_image(t["rollback_image"], "ROLLBACK")
        require_sha(t["rollback_revision"], "TARGET_ROLLBACK")
        if ((t["candidate_image"] == t["rollback_image"] and m["profile"] != MAIL_PROFILE)
                or not isinstance(t["rollback_container_id"], str)
                or not _HEX.fullmatch(t["rollback_container_id"])):
            deny("COORDINATED_ROLLBACK_IDENTITY")
    names = _names([t["name"] for t in m["targets"]])
    if set(projections) != {t["projection"] for t in m["targets"]}:
        deny("COORDINATED_UNUSED_PROJECTION")
    anchor = projections[m["targets"][0]["projection"]]
    if (m["candidate_sha"], m["rollback_sha"]) != (anchor["candidate_sha"], anchor["rollback_sha"]):
        deny("COORDINATED_SIGNED_ANCHOR")
    if m["profile"] == AWS_INVOICE_PROFILE:
        require_hash(m["aws_admission_sha256"], "AWS_ADMISSION")
        require_hash(m["aws_profile_sha256"], "AWS_PROFILE")
        if (m["standing_authority"] or m["targets"][0]["rollback_revision"] != m["rollback_sha"]
                or names != ("jason-runtime",) or set(projections) != {"runtime"}
                or anchor["changed_files"] != sorted(AWS_INVOICE_FILES)):
            deny("AWS_INVOICE_RELEASE_SCOPE")
    elif m["profile"] == MAIL_PROFILE:
        _mail_scope(m)
    elif m["profile"] == READER_PROFILE:
        require_reader_scope(m)
    elif m["standing_authority"] is True:
        require_observe_scope(m)
    elif m["profile"] == PROFILE:
        deny("STANDING_OBSERVE_PROFILE_REQUIRES_AUTHORITY_DISCLOSURE")
    protected = sorted(set(ALWAYS_PROTECTED) | (set(TARGET_ORDER) - set(names)))
    if m["protected_services"] != protected:
        deny("COORDINATED_PROTECTED_PEER_SCOPE")
    if digest(_scope(m)) != m["scope_sha256"]:
        deny("COORDINATED_SCOPE_DIGEST")
    return m


def validate_profile(profile: Mapping[str, Any], manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Profile is independently root-pinned, never sourced from a request."""
    m = validate_manifest(manifest)
    normal = m["schema_version"] == "3.0"
    _exact(profile, MAIL_PROFILE_FIELDS if m["profile"] == MAIL_PROFILE
           else NORMAL_PROFILE_FIELDS if normal else PROFILE_FIELDS,
           "COORDINATED_PROFILE_SCHEMA")
    p = dict(profile)
    if (p["schema_version"] != m["schema_version"] or p["profile"] != m["profile"]
            or _names(p["allowed_targets"]) != tuple(t["name"] for t in m["targets"])
            or p["root_signed_approval_required"] is not True
            or p["preserve_release_policy" if normal else "preserve_freeze"] is not True
            or p["manifest_sha256"] != digest(m)):
        deny("COORDINATED_ROOT_PROFILE_SCOPE")
    if m["profile"] == MAIL_PROFILE:
        _mail_scope(m)
        values = _mailbox_addresses(p)
        if sha256("\n".join(values).encode("utf-8")).hexdigest() != m["mailbox_allowlist_sha256"]:
            deny("MAIL_READ_APPROVED_LIST_HASH_DRIFT")
    return p


def source_admission(repo: Path, manifest: Mapping[str, Any],
                     profile: Mapping[str, Any]) -> dict[str, Any]:
    """Repeat immutable source evidence checks; cannot stage or authorize."""
    m = validate_manifest(manifest)
    validate_profile(profile, m)
    if _git(repo, "remote", "get-url", "origin").decode().strip() not in _ORIGIN:
        deny("COORDINATED_ORIGIN")
    remote = _git(repo, "ls-remote", "origin", "refs/heads/main").decode().strip().split()
    if (len(remote) != 2 or remote[1] != "refs/heads/main"
            or not re.fullmatch(r"[0-9a-f]{40}", remote[0])):
        deny("COORDINATED_PROTECTED_MAIN_MOVED")
    # An unrelated main merge must not invalidate an independently reviewed
    # component. Deny rewritten history or changes to the exact source scope.
    if remote[0] != m["protected_main_sha"]:
        if not _ancestor(repo, m["protected_main_sha"], remote[0]):
            deny("COORDINATED_PROTECTED_MAIN_REWRITTEN")
        affected = set().union(*(set(p["changed_files"]) for p in m["projections"].values()))
        # Reuse the existing source-impact policy for every admission phase.
        # It covers intervening/reverted edits, shared controls and configured
        # build/dependency inputs, in addition to this exact projection delta.
        from tools.manual_release_scope import (
            ScopeBlocked, verify_pinned_candidate_against_main,
        )

        def read_source(args, cwd):
            if not args or args[0] != "git" or Path(cwd) != Path(repo):
                raise ScopeBlocked("unexpected source evidence command")
            return _git(repo, *args[1:]).decode()

        try:
            verify_pinned_candidate_against_main(
                repo, m["protected_main_sha"], m["protected_main_sha"],
                current_main=remote[0], read_command=read_source,
                additional_protected_paths=affected,
            )
        except ScopeBlocked:
            deny("COORDINATED_REVIEWED_SOURCE_CHANGED_ON_MAIN")
    if not _ancestor(repo, m["reviewed_feature_sha"], m["protected_main_sha"]):
        deny("COORDINATED_FEATURE_NOT_MAIN")
    for p in m["projections"].values():
        if (_git(repo, "ls-remote", "origin", p["snapshot_ref"]).decode().strip().split()
                != [p["candidate_sha"], p["snapshot_ref"]]):
            deny("COORDINATED_PROJECTION_REF_MOVED")
        if not _ancestor(repo, p["rollback_sha"], p["candidate_sha"]):
            deny("COORDINATED_PROJECTION_NOT_DESCENDANT")
        paths = _git(repo, "diff", "--no-renames", "--name-only",
                     p["rollback_sha"], p["candidate_sha"]).decode().splitlines()
        patch = _git(repo, "diff", "--binary", p["rollback_sha"], p["candidate_sha"])
        if sorted(paths) != p["changed_files"] or sha256(patch).hexdigest() != p["patch_sha256"]:
            deny("COORDINATED_PROJECTION_SCOPE_DRIFT")
    if m["profile"] == MAIL_PROFILE:
        # The root-private mailbox list is bound to the exact immutable
        # approved source hash. Never embed addresses in the public review.
        expected = {
            "schema_version": "1.0", "profile": MAIL_PROFILE,
            "tenant_id": MAIL_TENANT, "application_id": MAIL_APPLICATION,
            "approved_mailboxes_sha256": m["mailbox_allowlist_sha256"],
            "mailbox_count": len(profile["approved_mailboxes"]),
        }
        versions = [m["protected_main_sha"], m["reviewed_feature_sha"]]
        versions += [p["candidate_sha"] for p in m["projections"].values()]
        for revision in versions:
            try:
                doc = json.loads(_git(repo, "show", revision + ":" + MAIL_SOURCE))
            except (ValueError, UnicodeError):
                deny("MAIL_READ_PUBLIC_DECLARATION_MISSING")
            if doc != expected:
                deny("MAIL_READ_PUBLIC_DECLARATION_DRIFT")
    if m["profile"] == READER_PROFILE:
        require_reader_source(repo, m)
    if m["standing_authority"] is True:
        # Every projected image must carry the exact reviewed ON declaration;
        # an arbitrary environment flag is never accepted as source authority.
        for projection in m["projections"].values():
            try:
                doc = json.loads(_git(repo, "show", projection["candidate_sha"] + ":" + PROFILE_SOURCE))
            except (ValueError, UnicodeError, KeyError):
                deny("STANDING_OBSERVE_PROJECTED_CONFIG_INVALID")
            source_activated(doc)
        source_activated(json.loads(_git(repo, "show", m["protected_main_sha"] + ":" + PROFILE_SOURCE)))
    # Different image labels are valid only when the baseline's actual
    # build-input closure is identical. The only such alternate baseline
    # currently reviewed is the Teams Gateway; arbitrary equivalence is denied.
    for t in m["targets"]:
        p = m["projections"][t["projection"]]
        if t["rollback_revision"] != p["rollback_sha"]:
            if t["name"] != "jason-teams-gateway":
                deny("COORDINATED_TARGET_SOURCE_BASELINE")
            delta = _git(repo, "diff", "--name-only", t["rollback_revision"],
                         p["rollback_sha"], "--", "infrastructure/jason-teams-gateway",
                         "infrastructure/openclaw-jason-bridge")
            if delta.strip():
                deny("COORDINATED_GATEWAY_BUILD_INPUT_DRIFT")
    return {
        "status": "coordinated_source_admitted_not_production_eligible",
        "release_id": m["release_id"], "manifest_sha256": digest(m),
        "scope_sha256": m["scope_sha256"], "targets": [t["name"] for t in m["targets"]],
        "production_mutations": False, "owner_approval_recorded": False,
    }


TEAMS_RELEASE_CAPABILITY = "release.production.native.promote"
TEAMS_RELEASE_COMPONENT = "coordinated-release"
TEAMS_REFERENCE_FIELDS = frozenset({"approval_id", "plan_fingerprint", "step_index",
                                    "claim_id", "owner_evidence_sha256"})


def teams_release_arguments(manifest, *, component_id=TEAMS_RELEASE_COMPONENT, version="1.0.0"):
    m = validate_manifest(manifest)
    if m["schema_version"] != "3.0":
        deny("COORDINATED_TEAMS_NORMAL_MODE_REQUIRED")
    if version == "1.0.0":
        if component_id != TEAMS_RELEASE_COMPONENT:
            deny("COORDINATED_TEAMS_LEGACY_COMPONENT")
        selectors = {}
    elif version == "2.0.0":
        from implementation.kernel.native_release_selection import RELEASE_OPERATIONS, RESERVED_COMPONENTS
        if (not isinstance(component_id, str) or not _SLUG.fullmatch(component_id)
                or component_id in RESERVED_COMPONENTS):
            deny("COORDINATED_TEAMS_REGISTERED_COMPONENT")
        action, schema = RELEASE_OPERATIONS["coordinated-components"]
        selectors = {"action_id": action, "scope_schema_id": schema}
    else:
        deny("COORDINATED_TEAMS_CONTRACT_VERSION")
    return {"component_id": component_id,
            "candidate_sha": m["candidate_sha"], "rollback_sha": m["rollback_sha"],
            "scope_sha256": m["scope_sha256"], "manifest_sha256": digest(m),
            "release_policy_sha256": m["release_policy_sha256"], **selectors}


def teams_claim_contract(manifest, claim):
    """Interpret only the original immutable claim's known historical contract.

    New execution still needs Root's current enrolled component and original
    signed reauthorization under the native lock. This only maps exact schemas.
    """
    step = claim.get("step_material") if isinstance(claim, Mapping) else None
    args = step.get("arguments") if isinstance(step, Mapping) else None
    if not isinstance(args, Mapping):
        deny("COORDINATED_TEAMS_ARGUMENTS")
    version = step.get("capability_version")
    expected = teams_release_arguments(manifest, component_id=args.get("component_id"), version=version)
    teams_reference(claim, capability=TEAMS_RELEASE_CAPABILITY, arguments=expected, version=version)
    return version, expected


def teams_reference(claim, *, capability, arguments, version="1.0.0"):
    """Reduce an already verified Root claim, never create a human decision."""
    if not isinstance(claim, Mapping):
        deny("COORDINATED_TEAMS_CLAIM")
    approval_id = claim.get("approval_id")
    if (type(approval_id) is not str or not re.fullmatch(
            r"planapproval-(?:objective-)?[0-9a-f]{32}", approval_id)
            or type(claim.get("step_index")) is not int
            or not 0 <= claim["step_index"] < 12):
        deny("COORDINATED_TEAMS_REFERENCE")
    for key in ("plan_fingerprint", "claim_id", "owner_evidence_sha256"):
        require_hash(claim.get(key), "COORDINATED_TEAMS_" + key.upper())
    step = claim.get("step_material")
    if not isinstance(step, Mapping) or step.get("capability_name") != capability or step.get("capability_version") != version:
        deny("COORDINATED_TEAMS_CAPABILITY")
    args = step.get("arguments")
    if not isinstance(args, Mapping):
        deny("COORDINATED_TEAMS_ARGUMENTS")
    require_hash(args.get("native_profile_sha256"), "COORDINATED_TEAMS_PROFILE")
    if dict(args) != dict(arguments, native_profile_sha256=args["native_profile_sha256"]):
        deny("COORDINATED_TEAMS_EXACT_ARGUMENTS")
    return {key: claim[key] for key in TEAMS_REFERENCE_FIELDS}


def retained_teams_claim(reference, *, read_record, capability, arguments, version="1.0.0"):
    """Validate Root-custodied historical claim evidence for native readback/rollback.

    This is not a live authority grant. The Root approval worker independently
    verified the original gateway signature and exact active plan at claim time.
    Fresh mutation additionally requires that worker's current reauthorization
    while the native host holds its transaction lock. Historical readback and
    rollback must remain possible after the original approval expires.
    """
    _exact(reference, TEAMS_REFERENCE_FIELDS, "COORDINATED_TEAMS_REFERENCE_FIELDS")
    index = reference["step_index"]
    aid = reference["approval_id"]
    if (type(index) is not int or not 0 <= index < 12 or type(aid) is not str
            or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", aid)):
        deny("COORDINATED_TEAMS_REFERENCE")
    claim = read_record("claim-" + str(index) + ".json")
    if teams_reference(claim, capability=capability, arguments=arguments, version=version) != reference:
        deny("COORDINATED_TEAMS_RETAINED_CLAIM")
    enrollment = read_record("enrollment.json")
    delivery = read_record("delivery.json")
    decision = read_record("verified-decision.json")
    material = enrollment.get("material")
    if not isinstance(material, dict) or set(material) != {"requests", "scope"}:
        deny("COORDINATED_TEAMS_RETAINED_PLAN")
    fp = sha256(json.dumps(material, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True, allow_nan=False).encode()).hexdigest()
    steps, scope = material["requests"], material["scope"]
    if (enrollment.get("approval_id") != aid or fp != reference["plan_fingerprint"]
            or enrollment.get("plan_fingerprint") != fp
            or delivery.get("plan_fingerprint") != fp or decision.get("plan_fingerprint") != fp
            or not isinstance(steps, list) or not index < len(steps) <= 12
            or steps[index] != claim.get("step_material")
            or not isinstance(scope, dict) or scope.get("organization_id") != "aot"
            or scope.get("production_allowed") is not True
            or scope.get("plan_id") != "plan-" + aid):
        deny("COORDINATED_TEAMS_RETAINED_PLAN")
    expected_id = sha256(canonical({"approval_id": aid, "plan_fingerprint": fp,
                                    "step_index": index, "step_material": steps[index]})).hexdigest()
    if expected_id != reference["claim_id"]:
        deny("COORDINATED_TEAMS_RETAINED_CLAIM_ID")
    signed = decision.get("signed_envelope")
    if not isinstance(signed, dict) or not isinstance(signed.get("signature"), str) or not signed["signature"]:
        deny("COORDINATED_TEAMS_ORIGINAL_EVIDENCE")
    evidence = sha256(canonical({k: v for k, v in signed.items() if k != "signature"})).hexdigest()
    interaction, identity = signed.get("interaction"), signed.get("transport_identity")
    from implementation.kernel.signed_owner_release_v2 import TID, OWNER_OID
    if (evidence != reference["owner_evidence_sha256"] or decision.get("evidence_sha256") != evidence
            or signed.get("kind") != "conversation.turn" or signed.get("channel") != "msteams"
            or not isinstance(identity, dict) or identity.get("microsoft_tenant_id") != TID
            or identity.get("microsoft_object_id") != OWNER_OID
            or identity.get("authentication_assurance") != "botframework-authenticated"
            or not isinstance(interaction, dict) or interaction.get("kind") != "approval.submit"
            or interaction.get("decision") != "approve" or interaction.get("approval_id") != aid
            or interaction.get("callback_reply_to_id") != delivery.get("provider_message_id")
            or interaction.get("channel_response_id") != signed.get("message_id")
            or type(signed.get("message_id")) is not str or not signed["message_id"]
            or type(delivery.get("provider_message_id")) is not str
            or not delivery["provider_message_id"]
            or delivery["provider_message_id"].startswith("accepted:")
            or not re.fullmatch(r"[0-9a-f]{48}", enrollment.get("card_instance_challenge", ""))
            or interaction.get("selections") != {"card_challenge": enrollment.get("card_instance_challenge")}):
        deny("COORDINATED_TEAMS_ORIGINAL_EVIDENCE")
    try:
        staged, issued, verified, expires, deadline = (datetime.fromisoformat(x) for x in
            (enrollment["staged_at"], signed["issued_at"], decision["verified_at"],
             signed["expires_at"], scope["expires_at"]))
        if (any(t.tzinfo is None or t.utcoffset() is None for t in
                (staged, issued, verified, expires, deadline))
                or not staged <= issued <= verified < min(expires, deadline)
                or not 0 < (expires - issued).total_seconds() <= 180
                or not 0 <= (verified - issued).total_seconds() <= 120):
            deny("COORDINATED_TEAMS_HISTORICAL_TIME")
    except (KeyError, TypeError, ValueError) as exc:
        deny("COORDINATED_TEAMS_HISTORICAL_TIME")
    return dict(reference)


class CoordinatedNativeHost(Protocol):
    """Ports on the existing root-native controller, not request callbacks."""
    def enforce_installed_root_trust(self, profile: Mapping[str, Any]) -> None: ...
    def release_lock(self, manifest: Mapping[str, Any]) -> AbstractContextManager[Any]: ...
    def freshly_validate_live_scope(self, manifest: Mapping[str, Any]) -> None: ...
    def ensure_breaker_closed_and_workers_quiescent(self) -> None: ...
    def deny_unresolved_attempt(self, manifest: Mapping[str, Any]) -> None: ...
    def owner_public_key(self) -> Any: ...
    def consumed_approvals(self) -> frozenset[str]: ...
    def snapshot_protected(self) -> Mapping[str, Any]: ...
    def record_intent(self, manifest: Mapping[str, Any], decision: Mapping[str, Any],
                      protected: Mapping[str, Any]) -> None: ...
    def consume_owner_proof(self, approval_id: str) -> None: ...
    def frozen_transaction(self, manifest: Mapping[str, Any],
                           decision: Mapping[str, Any]) -> AbstractContextManager[Any]: ...
    def promote_exact_target(self, manifest: Mapping[str, Any], target: Mapping[str, Any]) -> None: ...
    def verify_protected_unchanged(self, before: Mapping[str, Any]) -> None: ...
    def verify_candidate_targets(self, manifest: Mapping[str, Any]) -> None: ...
    def publish_component_readback(self, manifest: Mapping[str, Any],
                                   decision: Mapping[str, Any]) -> None: ...
    def verify_component_readback(self, manifest: Mapping[str, Any], *, frozen: bool) -> None: ...
    def restore_exact_target(self, manifest: Mapping[str, Any], target: Mapping[str, Any]) -> None: ...
    def verify_rollback(self, manifest: Mapping[str, Any]) -> None: ...
    def clear_component_readback(self, manifest: Mapping[str, Any]) -> None: ...
    def verify_freeze_restored(self, manifest: Mapping[str, Any]) -> None: ...
    def record_outcome(self, manifest: Mapping[str, Any], outcome: str, error: str = "") -> None: ...
    def open_breaker(self, reason: str) -> None: ...


def _rollback(host: CoordinatedNativeHost, m: Mapping[str, Any],
              before: Mapping[str, Any]) -> None:
    # Always restore in reverse order. The native port must be idempotent and
    # check the original container ID, image and source before removing a
    # candidate. It must refuse a foreign live or rollback container.
    for t in reversed(m["targets"]):
        host.restore_exact_target(m, t)
    host.verify_rollback(m)
    host.clear_component_readback(m)
    host.verify_protected_unchanged(before)


def governed_promote(manifest: Mapping[str, Any], profile: Mapping[str, Any],
                     signed_owner_proof: Mapping[str, Any], *,
                     host: CoordinatedNativeHost) -> dict[str, Any]:
    """Generalized exact, serialized, one-use native scoped transaction.

    The root host independently verifies source, profile, signed intent,
    baseline, every image, capacity, all native control readers and release mode.
    Nothing here grants authority or changes the current v1 release path.
    """
    def authorize(m):
        try:
            return verify_exact_owner_release(
                signed_owner_proof, public_key=host.owner_public_key(),
                expected_candidate_sha=m["candidate_sha"],
                expected_rollback_sha=m["rollback_sha"],
                expected_release_id=m["release_id"],
                expected_scope_sha256=m["scope_sha256"],
                expected_manifest_sha256=digest(m),
                **proof_binding(m),
                at=datetime.now(timezone.utc), consumed_ids=host.consumed_approvals(),
            )
        except OwnerReleaseProofDenied:
            deny("COORDINATED_OWNER_PROOF_REJECTED")
    return _governed_promote(manifest, profile, host=host, authorize=authorize,
        consume=lambda m, decision: host.consume_owner_proof(decision["approval_id"]))


def governed_promote_teams(manifest, profile, *, host, original_claim, reauthorize):
    """Typed installed Root-worker route; never issue a legacy bearer proof.

    The original signed decision is reverified by the Root worker under the
    native lock; the native host also independently reads its durable claim.
    This route is not exposed by the legacy CLI or request dispatcher.
    """
    version, expected_args = teams_claim_contract(manifest, original_claim)
    if original_claim.get("already_verified") is not False:
        deny("COORDINATED_TEAMS_FRESH_NATIVE_CLAIM_REQUIRED")
    reference = teams_reference(original_claim, capability=TEAMS_RELEASE_CAPABILITY,
                                arguments=expected_args, version=version)
    def authorize(m):
        current = reauthorize()
        if (current.get("already_verified") is True
                or teams_claim_contract(m, current) != (version, expected_args)
                or teams_reference(current, capability=TEAMS_RELEASE_CAPABILITY,
                                   arguments=expected_args, version=version) != reference):
            deny("COORDINATED_TEAMS_CURRENT_CLAIM_CHANGED")
        host.verify_teams_claim(m, reference)
        return {"approval_id": reference["approval_id"],
                "authority_kind": "verified_original_teams_plan", "teams_claim": reference}
    return _governed_promote(manifest, profile, host=host, authorize=authorize,
        consume=lambda m, decision: host.consume_teams_claim(m, decision["teams_claim"]))


def _governed_promote(manifest, profile, *, host, authorize, consume):
    m = validate_manifest(manifest)
    p = validate_profile(profile, m)
    host.enforce_installed_root_trust(p)
    with host.release_lock(m):
        host.freshly_validate_live_scope(m)
        host.ensure_breaker_closed_and_workers_quiescent()
        host.deny_unresolved_attempt(m)
        decision = authorize(m)
        before = host.snapshot_protected()
        if set(before) != set(m["protected_services"]):
            deny("COORDINATED_PROTECTED_SNAPSHOT")
        host.record_intent(m, decision, before)
        consume(m, decision)
        mutation_attempted = False
        rolled_back = False
        try:
            with host.frozen_transaction(m, decision):
                try:
                    for t in m["targets"]:
                        mutation_attempted = True
                        host.promote_exact_target(m, t)
                        host.verify_protected_unchanged(before)
                    host.verify_candidate_targets(m)
                    host.publish_component_readback(m, decision)
                    host.verify_component_readback(m, frozen=False)
                    host.verify_protected_unchanged(before)
                except BaseException:
                    try:
                        _rollback(host, m, before)
                        rolled_back = True
                    except BaseException as exc:
                        host.open_breaker("SCOPED_BACKPORT_COORDINATED_ROLLBACK_UNVERIFIED")
                        host.record_outcome(m, "rollback_unverified", type(exc).__name__)
                        raise
                    raise
            # Commit success only after the exact release mode has been
            # independently reverified and the steady-state readers agree.
            host.verify_freeze_restored(m)
            host.verify_component_readback(m, frozen=True)
            host.verify_protected_unchanged(before)
            host.record_outcome(m, "production_components_verified")
        except BaseException as exc:
            # After exiting the frozen window, a postflight or freeze
            # failure is an unresolved transaction. Preserve evidence and
            # let the existing root crash-recovery worker restore under lock;
            # never silently reopen the freeze or manufacture a second grant.
            if mutation_attempted and not rolled_back:
                host.open_breaker("SCOPED_BACKPORT_COORDINATED_POSTFLIGHT_UNVERIFIED")
                host.record_outcome(m, "recovery_required", type(exc).__name__)
            elif rolled_back:
                try:
                    host.verify_freeze_restored(m)
                    host.record_outcome(m, "rollback_verified", type(exc).__name__)
                except BaseException:
                    host.open_breaker("SCOPED_BACKPORT_COORDINATED_FREEZE_UNVERIFIED")
                    host.record_outcome(m, "recovery_required", type(exc).__name__)
                    raise
            else:
                try:
                    host.verify_freeze_restored(m)
                    host.record_outcome(m, "failed_before_mutation", type(exc).__name__)
                except BaseException:
                    host.open_breaker("SCOPED_BACKPORT_COORDINATED_FREEZE_UNVERIFIED")
                    host.record_outcome(m, "recovery_required", type(exc).__name__)
                    raise
            raise
        return {
            "status": "production_components_verified", "release_id": m["release_id"],
            "manifest_sha256": digest(m), "approval_id": decision["approval_id"],
            "targets": [t["name"] for t in m["targets"]],
            "protected_services_unchanged": True, "provider_writes_authorized": False,
        }
