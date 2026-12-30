"""Typed initial-anchor offer in the existing authenticated release issuer.

This module only reviews a Root-retained offer or writes a signed decision into
an existing spool. It never installs Root source, admits a capability, grants
permission, changes a freeze or invokes an executable.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Mapping
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from kernel import owner_authorization_policy as owner_policy
from kernel import signed_owner_release as signing
from jason_mcp.pmv4_stage_a0_owner_issuer import _rename_noreplace, StageA0OwnerIssuerDenied

ACTION = "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
SCHEMA = "initial-independent-anchor-admission-v1"
KIND = "initial-independent-anchor-admission"
AFFIRMATIVE = "APPROVE_EXACT_INITIAL_INDEPENDENT_ANCHOR_ADMISSION"
OFFER = Path("/etc/jason-owner-release/coordinated-readback/initial-independent-anchor-offer.json")
OWNER_POLICY = owner_policy.POLICY_PATH
PROOFS = Path("/var/lib/jason/authority/scoped-backport-release/owner-approvals")
MAX_OFFER_BYTES = 262144
MAX_RECEIPT_BYTES = 16384
SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
OFFER_FIELDS = frozenset({"schema_version", "offer_kind", "action_id", "scope_schema_id",
    "release_id", "candidate_sha", "reviewed_sha", "rollback_sha", "scope_sha256",
    "manifest_sha256", "freeze_sha256", "owner_policy_sha256", "scope", "manifest"})
BINDINGS = ("release_id", "candidate_sha", "reviewed_sha", "rollback_sha", "scope_sha256",
    "manifest_sha256", "freeze_sha256", "owner_policy_sha256")
SCOPE_FIELDS = frozenset({"action", "scope_schema_id", "source_sha", "reviewed_sha", "files", "directories",
    "independent_schema_before", "independent_schema_after", "admitted_actions", "native_contracts_before",
    "native_contracts_after", "grants_preserved", "observed", "canonical_database", "activation_ledger",
    "temporarily_paused_listeners", "reload_same_containers", "governed_admission",
    "production_container_replacement_allowed", "production_image_or_configuration_changes_allowed",
    "provider_mutations_allowed", "authority_grant_changes_allowed", "approval_policy_changes_allowed",
    "prior_enrollment_changes_allowed", "standing_authority", "consumed_enrollment_reuse_allowed", "rollback"})
FALSE_EFFECTS = ("production_container_replacement_allowed", "production_image_or_configuration_changes_allowed",
    "provider_mutations_allowed", "authority_grant_changes_allowed", "approval_policy_changes_allowed",
    "prior_enrollment_changes_allowed", "standing_authority", "consumed_enrollment_reuse_allowed")
RECEIPT_FIELDS = frozenset({"schema_version", "offer_kind", "action_id", "scope_schema_id", *BINDINGS,
    "offer_sha256", "approved_by", "organization_id", "source", "signed_owner_proof"})


def need(ok: bool, code: str) -> None:
    if not ok:
        raise PermissionError("INITIAL_ANCHOR_APPROVAL_" + code)


def canonical(value: Any) -> bytes:
    # Match the independently retained Root plan/manifest, including Unicode.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return sha256(canonical(value)).hexdigest()


def _pairs(items):
    result = {}
    for key, value in items:
        need(key not in result, "DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _document(raw: bytes) -> dict:
    def reject_constant(value):
        raise ValueError("non-finite JSON")
    try:
        value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=reject_constant)
        need(type(value) is dict, "JSON_OBJECT_REQUIRED")
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise PermissionError("INITIAL_ANCHOR_APPROVAL_INVALID_JSON") from exc


def _identity(meta):
    return (meta.st_dev, meta.st_ino, meta.st_uid, meta.st_gid, meta.st_mode,
            meta.st_nlink, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns)


def _read_file(path: Path, *, uid: int, mode: int, maximum: int, root_parents: bool) -> bytes:
    if root_parents:
        for parent in path.parents:
            value = parent.lstat()
            need(stat.S_ISDIR(value.st_mode) and value.st_uid == value.st_gid == 0
                 and not value.st_mode & 0o022, "ROOT_PARENT_CUSTODY")
    before = path.lstat()
    need(stat.S_ISREG(before.st_mode) and before.st_uid == before.st_gid == uid
         and stat.S_IMODE(before.st_mode) == mode and before.st_nlink == 1
         and 0 < before.st_size <= maximum, "FILE_CUSTODY")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        need(_identity(os.fstat(fd)) == _identity(before), "FILE_CHANGED")
        raw = os.read(fd, maximum + 1)
        need(len(raw) == before.st_size and _identity(os.fstat(fd)) == _identity(before)
             and _identity(path.lstat()) == _identity(before), "FILE_CHANGED")
        return raw
    finally:
        os.close(fd)


def review_maintenance_anchor(app):
    """Read one indexed Root receipt. No queue, directory search or live preflight."""
    from jason_runtime.native_approval_boundary import (
        MAINTENANCE_ANCHOR_SUCCESSOR, MAINTENANCE_V2, RESULTS, admitted_component_contract,
    )
    from jason_runtime.native_objective_issuance import validate_native_review

    component = "approval-infrastructure"
    handler = getattr(app, "universal_approval_handler", None)
    boundary = getattr(getattr(handler, "issuer", None), "native_boundary", None)
    readback = getattr(app, "native_approval_readback", None)
    if (boundary is None or not callable(readback)
            or boundary.requester_identity_id != "jason-autonomy-worker"
            or admitted_component_contract(boundary, component) != MAINTENANCE_V2):
        raise PermissionError("MAINTENANCE_V2_NOT_REGISTERED")
    before = readback()
    if before.get("status") != "ready" or before.get("workflow_ready") is not True:
        raise PermissionError("MAINTENANCE_V2_NOT_READY")

    def read(name, limit):
        return _document(_read_file(RESULTS / name, uid=0, mode=0o444, maximum=limit, root_parents=True))

    index = read("maintenance-review.json", 1024)
    if (set(index) != {"source_sha", "request_id", "profile_sha256"}
            or not DIGEST.fullmatch(index["request_id"])
            or index["source_sha"] != before["current_source_sha"]):
        raise PermissionError("MAINTENANCE_ANCHOR_REVIEW_CHANGED")
    record = read(index["request_id"] + ".json", 196608)
    result = record["result"]
    if (record["status"] != "succeeded" or record["request_id"] != index["request_id"]
            or result["profile_sha256"] != index["profile_sha256"]):
        raise PermissionError("MAINTENANCE_ANCHOR_REVIEW_CHANGED")
    step, = result["profile"]["steps"]
    args = step["arguments"]
    scope = args["scope_sha256"]
    _, digest, _ = validate_native_review(boundary, component, MAINTENANCE_V2, scope, result)
    if ((args["action_id"], args["scope_schema_id"]) != MAINTENANCE_ANCHOR_SUCCESSOR
            or args["manifest_sha256"] != scope
            or read("maintenance-review.json", 1024) != index or readback() != before):
        raise PermissionError("MAINTENANCE_ANCHOR_REVIEW_CHANGED")
    return {"status": "recorded_review", "read_only": True, "live_preflight_verified": False,
            "profile_sha256": digest, **{key: args[key] for key in ("action_id", "scope_schema_id",
                "component_id", "candidate_sha", "rollback_sha", "scope_sha256", "manifest_sha256")}}


def _owner():
    policy = owner_policy.read_policy(OWNER_POLICY)
    raw = _read_file(OWNER_POLICY, uid=0, mode=0o444, maximum=4096, root_parents=True)
    need(owner_policy.validate_policy(_document(raw)) == policy and policy.enabled
         and policy.organization == "aot" and policy.tenant == signing.TID
         and policy.owner_oid == signing.OWNER_OID and policy.owner_principal == signing.OWNER_PRINCIPAL
         and policy.owner_oid != policy.microsoft_admin_oid, "CURRENT_REGULAR_OWNER_PROFILE_REQUIRED")
    return policy, sha256(raw).hexdigest()


def require_selector(action_id, scope_schema_id):
    need(action_id == ACTION and scope_schema_id == SCHEMA, "EXACT_SELECTOR_REQUIRED")


def validate_offer(offer: Mapping[str, Any], *, owner_policy_sha256: str) -> dict:
    need(type(offer) is dict and set(offer) == OFFER_FIELDS
         and offer["schema_version"] == "1.0" and offer["offer_kind"] == KIND, "OFFER_SCHEMA")
    require_selector(offer["action_id"], offer["scope_schema_id"])
    need(all(type(offer[k]) is str and SHA.fullmatch(offer[k]) for k in
             ("candidate_sha", "reviewed_sha", "rollback_sha"))
         and offer["release_id"] == "release-" + offer["candidate_sha"][:16]
         and all(type(offer[k]) is str and DIGEST.fullmatch(offer[k]) for k in
             ("scope_sha256", "manifest_sha256", "freeze_sha256", "owner_policy_sha256"))
         and offer["owner_policy_sha256"] == owner_policy_sha256, "OFFER_IDENTITIES")
    scope = offer["scope"]
    need(type(scope) is dict and set(scope) == SCOPE_FIELDS
         and scope["action"] == ACTION and scope["scope_schema_id"] == SCHEMA
         and scope["source_sha"] == offer["candidate_sha"] and scope["reviewed_sha"] == offer["reviewed_sha"]
         and scope["independent_schema_before"] == "1.0" and scope["independent_schema_after"] == "3.0"
         and scope["reload_same_containers"] == ["jason-runtime", "jason-mcp-pilot"]
         and all(scope[k] is False for k in FALSE_EFFECTS)
         and all(type(scope[k]) is list for k in ("files", "directories", "admitted_actions",
             "native_contracts_before", "native_contracts_after", "grants_preserved"))
         and type(scope["observed"]) is dict and type(scope["governed_admission"]) is dict,
         "EXACT_INITIAL_SCOPE")
    observed = scope["observed"]
    need(observed.get("freeze_sha256") == offer["freeze_sha256"]
         and isinstance(observed.get("unchanged_files"), dict)
         and observed["unchanged_files"].get(str(owner_policy.POLICY_PATH)) == owner_policy_sha256,
         "SCOPE_FREEZE_AND_OWNER_BINDING")
    manifest = dict(schema_version="1.0", action_id=ACTION, scope_schema_id=SCHEMA,
        candidate_sha=offer["candidate_sha"], reviewed_sha=offer["reviewed_sha"], rollback_sha=offer["rollback_sha"],
        scope_sha256=offer["scope_sha256"], owner_policy_sha256=owner_policy_sha256)
    need(offer["manifest"] == manifest and digest(scope) == offer["scope_sha256"]
         and digest(manifest) == offer["manifest_sha256"] and len(canonical(offer)) <= MAX_OFFER_BYTES,
         "COMPLETE_OFFER_HASH_BINDING")
    return dict(offer)


def _offer(owner_digest):
    try:
        raw = _read_file(OFFER, uid=0, mode=0o444, maximum=MAX_OFFER_BYTES, root_parents=True)
    except OSError as exc:
        raise PermissionError("INITIAL_ANCHOR_APPROVAL_ROOT_OFFER_UNAVAILABLE") from exc
    return validate_offer(_document(raw), owner_policy_sha256=owner_digest), raw


def review_initial_anchor_offer(*, action_id, scope_schema_id) -> dict:
    require_selector(action_id, scope_schema_id)
    _, owner_digest = _owner()
    offer, raw = _offer(owner_digest)
    need(_owner()[1] == owner_digest and _offer(owner_digest)[1] == raw, "REVIEW_CHANGED")
    arguments = {k: offer[k] for k in BINDINGS if k != "owner_policy_sha256"}
    arguments.update(action_id=ACTION, scope_schema_id=SCHEMA, offer_sha256=digest(offer),
        approval_request_id=uuid4().hex, affirmative_decision=AFFIRMATIVE)
    return dict(status="reviewed_not_approved", read_only=True, offer=offer, offer_sha256=digest(offer),
        approval_arguments=arguments, approval_tool="approve_release_candidate",
        root_staging_and_invocation="separate_independently_authorized_step", production_effects=False)


def _spool() -> None:
    info = PROOFS.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == os.geteuid()
         and stat.S_IMODE(info.st_mode) == 0o700, "EXISTING_SPOOL_CUSTODY")
    for parent in PROOFS.parents:
        value = parent.lstat()
        need(stat.S_ISDIR(value.st_mode) and value.st_uid in (0, os.geteuid())
             and not value.st_mode & 0o002, "SPOOL_PARENT_CUSTODY")


def _receipt(path, *, expected, owner, key, at):
    row = _document(_read_file(path, uid=os.geteuid(), mode=0o600,
                              maximum=MAX_RECEIPT_BYTES, root_parents=False))
    need(set(row) == RECEIPT_FIELDS and all(row.get(k) == value for k, value in expected.items()),
         "ORIGINAL_RECEIPT_CHANGED")
    proof = signing.verify_exact_owner_release(row["signed_owner_proof"], public_key=key.public_key(),
        expected_release_id=row["release_id"], expected_candidate_sha=row["candidate_sha"],
        expected_rollback_sha=row["rollback_sha"], expected_scope_sha256=row["scope_sha256"],
        expected_manifest_sha256=row["manifest_sha256"], expected_freeze_sha256=row["freeze_sha256"], at=at)
    need(proof["owner_oid"] == owner.owner_oid and proof["owner_principal"] == owner.owner_principal
         and proof["tenant_id"] == owner.tenant and proof["organization_id"] == owner.organization
         and row["source"] == "authenticated_jason_mcp_owner:" + proof["approval_id"]
         and path.name == "initial-independent-anchor-" + row["scope_sha256"] + "-" + proof["approval_id"] + ".json",
         "ORIGINAL_REGULAR_OWNER_PROOF_REQUIRED")
    return row


def _durable_receipt(path, *, expected, owner, key):
    # Concurrent publishers may have signed after this call first began. Verify
    # the winner at readback time, and make a lost directory-sync response
    # durable before reporting the unchanged original proof on a retry.
    row = _receipt(path, expected=expected, owner=owner, key=key, at=datetime.now(timezone.utc))
    directory = os.open(PROOFS, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return row


def queue_initial_anchor_approval(*, release_id, candidate_sha, reviewed_sha, rollback_sha, scope_sha256,
        manifest_sha256, freeze_sha256, offer_sha256, action_id, scope_schema_id, approval_request_id,
        affirmative_decision, approved_by, organization_id, verified_token_claims, service_signer):
    require_selector(action_id, scope_schema_id)
    need(affirmative_decision == AFFIRMATIVE and type(approval_request_id) is str
         and REQUEST_ID.fullmatch(approval_request_id), "EXPLICIT_EXACT_DECISION_REQUIRED")
    need(all(type(value) is str and SHA.fullmatch(value) for value in (candidate_sha, reviewed_sha, rollback_sha))
         and release_id == "release-" + candidate_sha[:16]
         and all(type(value) is str and DIGEST.fullmatch(value) for value in
             (scope_sha256, manifest_sha256, freeze_sha256, offer_sha256)), "EXACT_HASHES_REQUIRED")
    owner, owner_digest = _owner()
    need(isinstance(verified_token_claims, Mapping) and owner.matches_claims(verified_token_claims)
         and approved_by == owner.owner_principal and organization_id == owner.organization
         and isinstance(service_signer, Ed25519PrivateKey), "VERIFIED_REGULAR_OWNER_REQUIRED")
    _spool()
    approval_id = "owner-mcp-" + approval_request_id
    expected = dict(schema_version="1.0", offer_kind=KIND, action_id=ACTION, scope_schema_id=SCHEMA,
        release_id=release_id, candidate_sha=candidate_sha, reviewed_sha=reviewed_sha, rollback_sha=rollback_sha,
        scope_sha256=scope_sha256, manifest_sha256=manifest_sha256, freeze_sha256=freeze_sha256,
        owner_policy_sha256=owner_digest, offer_sha256=offer_sha256, approved_by=approved_by,
        organization_id=organization_id, source="authenticated_jason_mcp_owner:" + approval_id)
    path = PROOFS / ("initial-independent-anchor-" + scope_sha256 + "-" + approval_id + ".json")
    at = datetime.now(timezone.utc)
    if os.path.lexists(path):
        # Return original evidence only. Expiry is an explicit rejection, never renewal.
        return _durable_receipt(path, expected=expected, owner=owner, key=service_signer)
    offer, raw = _offer(owner_digest)
    need(all(offer[k] == expected[k] for k in BINDINGS) and digest(offer) == offer_sha256,
         "CURRENT_OFFER_MISMATCH")
    signed = signing.issue_exact_owner_release(approval_id=approval_id, release_id=release_id,
        candidate_sha=candidate_sha, rollback_sha=rollback_sha, scope_sha256=scope_sha256,
        manifest_sha256=manifest_sha256, freeze_sha256=freeze_sha256, verified_tenant_id=owner.tenant,
        verified_owner_oid=owner.owner_oid, verified_principal=approved_by,
        verified_organization_id=organization_id, confirmed_decision="approve", at=at, private_key=service_signer)
    need(_owner()[1] == owner_digest and _offer(owner_digest)[1] == raw, "OFFER_CHANGED_BEFORE_RECORDING")
    payload = {**expected, "signed_owner_proof": signed}
    encoded = canonical(payload) + b"\n"
    need(len(encoded) <= MAX_RECEIPT_BYTES, "RECEIPT_BOUND")
    _spool()
    temporary = PROOFS / (".initial-anchor-approval-" + uuid4().hex + ".tmp")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            need(stream.write(encoded) == len(encoded), "RECEIPT_SHORT_WRITE")
            stream.flush()
            os.fsync(stream.fileno())
        need(_read_file(temporary, uid=os.geteuid(), mode=0o600,
                        maximum=MAX_RECEIPT_BYTES, root_parents=False) == encoded,
             "STAGED_RECEIPT_CHANGED")
        _spool()
        try:
            # Reuse only the existing atomic filesystem primitive. A complete
            # durable private file becomes visible once, without a hardlink
            # window or any Stage A0 authority/approval routing.
            _rename_noreplace(temporary, path)
        except StageA0OwnerIssuerDenied as exc:
            if str(exc) != "STAGE_A0_ONE_SOURCE_REQUEST_ALREADY_EXISTS":
                raise PermissionError("INITIAL_ANCHOR_APPROVAL_ATOMIC_PUBLICATION_FAILED") from exc
            # A concurrent same-ID publisher won. Its original proof, including
            # expiry, is verified below; it is never replaced or renewed.
        return _durable_receipt(path, expected=expected, owner=owner, key=service_signer)
    finally:
        temporary.unlink(missing_ok=True)
