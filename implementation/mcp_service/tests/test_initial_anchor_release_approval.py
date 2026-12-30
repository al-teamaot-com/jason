"""Existing MCP SDK issuer, private Root offers and real exact-release signatures."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from kernel import owner_authorization_policy as shared_owner
from kernel import signed_owner_release as signing
from jason_mcp import initial_anchor_release_approval as initial
from jason_mcp import owner_policy, release_approval_request as queue, server

REPO = Path(__file__).resolve().parents[3]


def replace_readonly_fixture(path, value):
    """Model an owner's atomic fixture update without writing a 0444 inode."""
    replacement = path.with_name(path.name + ".fixture-update")
    replacement.write_bytes(initial.canonical(value))
    replacement.chmod(0o444)
    replacement.replace(path)
    assert path.stat().st_mode & 0o777 == 0o444


def offer_for(owner_digest):
    scope = dict(action=initial.ACTION, scope_schema_id=initial.SCHEMA,
        source_sha="a"*40, reviewed_sha="a"*40, files=[dict(path="/fixed/anchor.py",
            uid=0, mode="0o444", before_sha256="1"*64, after_sha256="2"*64)],
        directories=[dict(path="/fixed/generations", uid=0, mode="0o755")],
        independent_schema_before="1.0", independent_schema_after="3.0",
        admitted_actions=[dict(action_id=initial.ACTION, scope_schema_id=initial.SCHEMA)],
        native_contracts_before=[dict(capability_name="release.production.native.promote", capability_version="1.0.0")],
        native_contracts_after=[dict(capability_name="release.production.native.promote", capability_version="2.0.0")],
        grants_preserved=[dict(grant_id="existing-private-native-grant")],
        observed=dict(freeze_sha256="f"*64,
            unchanged_files={str(shared_owner.POLICY_PATH):owner_digest}),
        canonical_database="/fixed/original-approved-store.sqlite3", activation_ledger="/fixed/original-ledger",
        temporarily_paused_listeners=["jason-owner-objective.path"],
        reload_same_containers=["jason-runtime", "jason-mcp-pilot"],
        governed_admission=dict(action="pause-drain-restore-existing-provider-journal"),
        **dict.fromkeys(initial.FALSE_EFFECTS, False),
        rollback="restore-exact-before-images-and-original-contracts-preserve-enrollment-history")
    assert set(scope) == initial.SCOPE_FIELDS
    manifest = dict(schema_version="1.0", action_id=initial.ACTION, scope_schema_id=initial.SCHEMA,
        candidate_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"], rollback_sha="b"*40,
        scope_sha256=initial.digest(scope), owner_policy_sha256=owner_digest)
    return dict(schema_version="1.0", offer_kind=initial.KIND, action_id=initial.ACTION,
        scope_schema_id=initial.SCHEMA, release_id="release-"+"a"*16, candidate_sha="a"*40,
        reviewed_sha="a"*40, rollback_sha="b"*40, scope_sha256=initial.digest(scope),
        manifest_sha256=initial.digest(manifest), freeze_sha256="f"*64, owner_policy_sha256=owner_digest,
        scope=scope, manifest=manifest)


def rehash(offer):
    offer["scope_sha256"] = initial.digest(offer["scope"])
    offer["manifest"]["scope_sha256"] = offer["scope_sha256"]
    offer["manifest_sha256"] = initial.digest(offer["manifest"])
    return offer


@pytest.fixture
def case(tmp_path, monkeypatch):
    policy = json.loads((REPO / "config/jason-owner-authorization-profile.json").read_bytes())
    raw = initial.canonical(policy)
    owner = shared_owner.validate_policy(policy)
    owner_file = tmp_path / "owner.json"; owner_file.write_bytes(raw); owner_file.chmod(0o444)
    offer = offer_for(sha256(raw).hexdigest())
    offer_file = tmp_path / "offer.json"; offer_file.write_bytes(initial.canonical(offer)); offer_file.chmod(0o444)
    proofs = tmp_path / "proofs"; proofs.mkdir(mode=0o700)
    signer = Ed25519PrivateKey.generate()
    key = tmp_path / "service-key"; key.write_bytes(signer.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())); key.chmod(0o400)
    monkeypatch.setattr(initial, "OFFER", offer_file)
    monkeypatch.setattr(initial, "OWNER_POLICY", owner_file)
    monkeypatch.setattr(initial, "PROOFS", proofs)
    monkeypatch.setattr(owner_policy, "POLICY_PATH", owner_file)
    monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE", "")
    monkeypatch.setenv("JASON_OWNER_RELEASE_ED25519_KEY_PATH", str(key))
    monkeypatch.setenv("JASON_RELEASE_MANAGER_STATE_ROOT", str(tmp_path / "legacy"))
    monkeypatch.setattr(server, "JASON_ENTRA_TENANT_ID", owner.tenant)
    token = SimpleNamespace(claims=dict(tid=owner.tenant, oid=owner.owner_oid))
    binding = SimpleNamespace(status="active", client_id=None, jason_identity_id=owner.owner_principal)
    identity = SimpleNamespace(status="active", identity_type="human", organization_id=owner.organization,
                               identity_id=owner.owner_principal)
    app = SimpleNamespace(microsoft_identity_bindings=SimpleNamespace(find=lambda **kw:binding),
        identity_authority=SimpleNamespace(identities=SimpleNamespace(get=lambda key:identity)))
    monkeypatch.setattr(server, "get_access_token", lambda:token)
    monkeypatch.setattr(server, "_runtime", lambda:app)
    monkeypatch.setattr(server, "_release_approval_owner", lambda:pytest.fail("historical Owner fallback"))
    monkeypatch.setattr(server, "_authenticated_write_identity", lambda:pytest.fail("legacy/JIT identity path"))
    monkeypatch.setattr(server, "approval_owner_identities", lambda:pytest.fail("legacy Owner allowlist"))
    # Non-Root unit runners use private custody seams. The actual SDK gate runs
    # UID0 with a Root-owned private /tmp and exercises the real readers below.
    if os.geteuid() != 0:
        original_read = initial._read_file
        monkeypatch.setattr(initial, "_read_file", lambda path, **kw:
            original_read(path, **{**kw, "uid":os.geteuid(), "root_parents":False}))
        monkeypatch.setattr(shared_owner, "read_policy", lambda path=None:
            shared_owner.validate_policy(initial._document(owner_file.read_bytes())))
        monkeypatch.setattr(owner_policy, "read_policy", lambda:
            shared_owner.validate_policy(initial._document(owner_file.read_bytes())))
        monkeypatch.setattr(initial, "_spool", lambda:None)
    def arguments(offer_value=None, request_id="1"*32):
        value = offer if offer_value is None else offer_value
        return dict({k:value[k] for k in initial.BINDINGS if k != "owner_policy_sha256"},
            action_id=initial.ACTION, scope_schema_id=initial.SCHEMA,
            offer_sha256=initial.digest(value), approval_request_id=request_id,
            affirmative_decision=initial.AFFIRMATIVE)
    def issue(**changes):
        return server.approve_release_candidate(**{**arguments(), **changes})
    def receipt(request_id="1"*32, scope=None):
        return proofs / ("initial-independent-anchor-" + (scope or offer["scope_sha256"])
            + "-owner-mcp-" + request_id + ".json")
    return SimpleNamespace(offer=offer, offer_file=offer_file, owner=owner, owner_file=owner_file,
        policy=policy, signer=signer, key=key, proofs=proofs, token=token, binding=binding,
        identity=identity, arguments=arguments, issue=issue, receipt=receipt, root=tmp_path)


def test_real_sdk_review_then_exact_authenticated_approval(case, monkeypatch):
    review_tool = server.mcp._tool_manager.get_tool("jason_mcp_status")
    approve_tool = server.mcp._tool_manager.get_tool("approve_release_candidate")
    assert type(approve_tool).__module__.startswith("mcp.server.")
    async def run():
        review = await review_tool.run(dict(review_action_id=initial.ACTION,
            review_scope_schema_id=initial.SCHEMA), context=None)
        assert review["status"] == "reviewed_not_approved" and review["read_only"] is True
        assert review["offer"] == case.offer and review["offer"]["scope"]["files"]
        assert review["offer"]["scope"]["native_contracts_before"] != review["offer"]["scope"]["native_contracts_after"]
        assert not list(case.proofs.iterdir())
        result = await approve_tool.run(review["approval_arguments"], context=None)
        return review, result
    review, result = asyncio.run(run())
    assert result["status"] == "succeeded" and result["approval_status"] == "signed_exact_offer_only"
    assert result["production_effects"] is False
    assert result["root_staging_and_invocation"] == "separate_independently_authorized_step"
    path = case.receipt(review["approval_arguments"]["approval_request_id"])
    stored = json.loads(path.read_bytes())
    assert set(stored) == initial.RECEIPT_FIELDS and stored["offer_sha256"] == initial.digest(case.offer)
    proof = signing.verify_exact_owner_release(stored["signed_owner_proof"], public_key=case.signer.public_key(),
        expected_candidate_sha=case.offer["candidate_sha"], expected_rollback_sha=case.offer["rollback_sha"],
        expected_release_id=case.offer["release_id"], expected_scope_sha256=case.offer["scope_sha256"],
        expected_manifest_sha256=case.offer["manifest_sha256"], expected_freeze_sha256=case.offer["freeze_sha256"],
        at=datetime.now(timezone.utc))
    assert proof["owner_oid"] == case.owner.owner_oid and proof["owner_principal"] == case.owner.owner_principal
    assert proof["standing_authority"] is False and proof["one_release_only"] is True
    assert path.stat().st_mode & 0o777 == 0o600 and len(list(case.proofs.iterdir())) == 1
    assert case.offer_file.read_bytes() == initial.canonical(case.offer)


def test_explicit_review_never_reads_signing_key_or_issues_evidence(case, monkeypatch):
    monkeypatch.setattr(signing, "read_service_owner_signing_key", lambda *a:pytest.fail("review read signer"))
    result = server.jason_mcp_status(review_action_id=initial.ACTION, review_scope_schema_id=initial.SCHEMA)
    assert result["status"] == "reviewed_not_approved" and result["offer"] == case.offer
    assert not list(case.proofs.iterdir())


@pytest.mark.parametrize("field", ["action_id", "scope_schema_id", "reviewed_sha", "rollback_sha",
    "scope_sha256", "manifest_sha256", "freeze_sha256", "offer_sha256", "affirmative_decision", "approval_request_id"])
def test_missing_or_changed_explicit_binding_is_not_approval(case, field):
    value = "0"*len(case.arguments()[field]) if field not in ("action_id", "scope_schema_id", "affirmative_decision") else "wrong"
    if field == "approval_request_id":
        # A well-formed request ID is not scope or authority; malformed IDs deny.
        value = "../not-a-request"
    result = case.issue(**{field:value})
    assert result["status"] == "rejected" and not list(case.proofs.iterdir())


@pytest.mark.parametrize("defect", ["admin", "legacy_alias", "scoped_binding", "revoked_binding", "disabled_identity",
    "service_identity", "foreign_organization", "missing_token", "disabled_policy", "legacy_profile"])
def test_affirmative_flag_cannot_replace_current_regular_owner_identity(case, monkeypatch, defect):
    if defect == "admin":
        case.token.claims["oid"] = case.owner.microsoft_admin_oid
        case.identity.identity_id = signing.ADMIN_OWNER_PRINCIPAL
        case.binding.jason_identity_id = signing.ADMIN_OWNER_PRINCIPAL
    elif defect == "legacy_alias": case.binding.jason_identity_id = "person-al"
    elif defect == "scoped_binding": case.binding.client_id = "private-client"
    elif defect == "revoked_binding": case.binding.status = "revoked"
    elif defect == "disabled_identity": case.identity.status = "disabled"
    elif defect == "service_identity": case.identity.identity_type = "service"
    elif defect == "foreign_organization": case.identity.organization_id = "foreign"
    elif defect == "missing_token": monkeypatch.setattr(server, "get_access_token", lambda:None)
    elif defect == "disabled_policy": replace_readonly_fixture(case.owner_file, {**case.policy, "enabled": False})
    else: monkeypatch.setenv("JASON_AOT_ADMIN_APPROVER_PROFILE", "admin-separated-v1")
    assert case.issue()["status"] == "rejected" and not list(case.proofs.iterdir())
    assert server.jason_mcp_status(review_action_id=initial.ACTION,
        review_scope_schema_id=initial.SCHEMA)["status"] == "rejected"


def test_same_id_retry_returns_original_without_renewal_even_when_public_offer_retired(case):
    first = case.issue(); raw = case.receipt().read_bytes(); inode = case.receipt().stat().st_ino
    case.offer_file.unlink()  # private fixture: model Root's consumption/retirement
    assert case.issue() == first
    assert case.receipt().read_bytes() == raw and case.receipt().stat().st_ino == inode
    assert case.issue(approval_request_id="2"*32)["status"] == "rejected"
    assert len(list(case.proofs.iterdir())) == 1


def test_expired_same_id_is_explicitly_denied_and_never_resigned(case, monkeypatch):
    assert case.issue()["status"] == "succeeded"
    raw = case.receipt().read_bytes()
    proof = json.loads(raw)["signed_owner_proof"]["payload"]
    expired = datetime.fromisoformat(proof["expires_at"]) + timedelta(seconds=1)
    class Clock:
        @staticmethod
        def now(tz): return expired
    monkeypatch.setattr(initial, "datetime", Clock)
    result = case.issue()
    assert result["status"] == "rejected" and "EXPIRED" in result["error_code"]
    assert case.receipt().read_bytes() == raw and len(list(case.proofs.iterdir())) == 1


def test_same_id_cannot_substitute_another_scope_or_regular_owner_proof(case):
    assert case.issue()["status"] == "succeeded"
    row = json.loads(case.receipt().read_bytes())
    payload = row["signed_owner_proof"]["payload"]
    row["signed_owner_proof"] = signing.issue_exact_owner_release(
        approval_id=payload["approval_id"], release_id=payload["release_id"], candidate_sha=payload["candidate_sha"],
        rollback_sha=payload["rollback_sha"], scope_sha256=payload["scope_sha256"],
        manifest_sha256=payload["manifest_sha256"], freeze_sha256=payload["freeze_sha256"],
        verified_tenant_id=signing.TID, verified_owner_oid=signing.ADMIN_OWNER_OID,
        verified_principal=signing.ADMIN_OWNER_PRINCIPAL, verified_organization_id="aot",
        confirmed_decision="approve", at=datetime.now(timezone.utc), private_key=case.signer)
    case.receipt().write_bytes(initial.canonical(row))
    result = case.issue()
    assert result["status"] == "rejected" and "REGULAR_OWNER" in result["error_code"]


def test_release_id_alone_keeps_the_existing_normal_route(case, monkeypatch):
    from test_release_approval_request import _record
    root = case.root / "ordinary"; root.mkdir()
    _record(root)
    monkeypatch.setattr(queue, "_coordinated_eligibility", lambda _:None)
    monkeypatch.setattr(queue, "read_retired_release_policy", lambda:None)
    monkeypatch.setattr(initial, "_offer", lambda *a:pytest.fail("ordinary approval read initial offer"))
    request = queue.queue_release_approval_request(state_root=root, release_id=case.offer["release_id"],
        candidate_sha=case.offer["candidate_sha"], approved_by=case.owner.owner_principal,
        organization_id="aot", verified_token_claims=case.token.claims, service_signer=case.signer)
    assert (root / "owner-approval-requests" / (request["release_id"]+".json")).exists()
    assert "offer_kind" not in request and not list(case.proofs.iterdir())


@pytest.mark.parametrize("defect", ["extra_offer_key", "crossed_action", "changed_hash", "changed_freeze",
    "widened_effect", "owner_pin", "different_reload", "extra_manifest_key", "unknown_scope_key"])
def test_root_offer_must_be_exact_complete_typed_material(case, defect):
    offer = deepcopy(case.offer)
    if defect == "extra_offer_key": offer["approved"] = True
    elif defect == "crossed_action": offer["action_id"] = "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE"
    elif defect == "changed_hash": offer["scope"]["files"][0]["after_sha256"] = "9"*64
    elif defect == "changed_freeze": offer["freeze_sha256"] = "0"*64
    elif defect == "widened_effect": offer["scope"]["provider_mutations_allowed"] = True; rehash(offer)
    elif defect == "owner_pin": offer["owner_policy_sha256"] = "0"*64
    elif defect == "different_reload": offer["scope"]["reload_same_containers"].append("unrelated"); rehash(offer)
    elif defect == "extra_manifest_key": offer["manifest"]["execute"] = "anything"; offer["manifest_sha256"] = initial.digest(offer["manifest"])
    else: offer["scope"]["new_permission"] = True; rehash(offer)
    replace_readonly_fixture(case.offer_file, offer)
    result = server.approve_release_candidate(**case.arguments(offer))
    assert result["status"] == "rejected" and not list(case.proofs.iterdir())


@pytest.mark.skipif(os.geteuid()!=0, reason="Real Root-custody cases run in the isolated SDK container")
@pytest.mark.parametrize("defect", ["symlink", "hardlink", "wrong_mode", "writable_parent", "oversized", "duplicate_key"])
def test_actual_root_offer_custody_and_bounded_read(case, defect):
    if defect == "symlink":
        original = case.offer_file.with_name("original.json"); case.offer_file.rename(original); case.offer_file.symlink_to(original)
    elif defect == "hardlink": os.link(case.offer_file, case.offer_file.with_name("alias.json"))
    elif defect == "wrong_mode": case.offer_file.chmod(0o644)
    elif defect == "writable_parent": case.offer_file.parent.chmod(0o777)
    elif defect == "oversized": case.offer_file.write_bytes(b" "*(initial.MAX_OFFER_BYTES+1))
    else: case.offer_file.write_bytes(initial.canonical(case.offer)[:-1]+b',"schema_version":"1.0"}')
    result = server.jason_mcp_status(review_action_id=initial.ACTION, review_scope_schema_id=initial.SCHEMA)
    assert result["status"] == "rejected" and not list(case.proofs.iterdir())


def test_root_offer_change_before_recording_never_leaves_a_signature(case, monkeypatch):
    original = signing.issue_exact_owner_release
    def sign(**kwargs):
        result = original(**kwargs)
        case.offer_file.unlink()
        return result
    monkeypatch.setattr(signing, "issue_exact_owner_release", sign)
    assert case.issue()["status"] == "rejected" and not list(case.proofs.iterdir())


def test_pinned_root_plan_canonical_hash_convention_includes_unicode():
    from tools.owner_objective_current_install_plan import canonical
    value = {"review": "café", "scope": {"label": "\u03b1"}}
    assert initial.canonical(value) == canonical(value)
    assert initial.canonical(value) != signing.canonical(value)


@pytest.mark.parametrize("boundary", ["short_write", "write_error", "file_fsync"])
def test_interrupted_private_write_never_publishes_partial_receipt(case, monkeypatch, boundary):
    original_fdopen = initial.os.fdopen
    class InterruptedWriter:
        def __init__(self, stream): self.stream = stream
        def __enter__(self): return self
        def __exit__(self, *exc): return self.stream.__exit__(*exc)
        def write(self, value):
            count = self.stream.write(value[:31])
            self.stream.flush()
            if boundary == "write_error": raise OSError("interrupted private write")
            return count
        def flush(self): return self.stream.flush()
        def fileno(self): return self.stream.fileno()
    def fdopen(fd, mode, *args, **kwargs):
        stream = original_fdopen(fd, mode, *args, **kwargs)
        return InterruptedWriter(stream) if mode == "wb" else stream
    with monkeypatch.context() as patch:
        if boundary == "file_fsync":
            patch.setattr(initial.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("interrupted private fsync")))
        else:
            patch.setattr(initial.os, "fdopen", fdopen)
        assert case.issue()["status"] == "rejected"
    assert not case.receipt().exists() and not list(case.proofs.iterdir())
    assert case.issue()["status"] == "succeeded"
    assert case.receipt().stat().st_nlink == 1 and len(list(case.proofs.iterdir())) == 1


@pytest.mark.parametrize("boundary", ["rename_response", "directory_fsync"])
def test_complete_publication_loss_preserves_original_same_id_proof(case, monkeypatch, boundary):
    import stat
    original_rename, original_fsync = initial._rename_noreplace, initial.os.fsync
    def rename_then_lose(source, target):
        original_rename(source, target)
        raise OSError("lost publication response")
    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("lost directory sync response")
        return original_fsync(fd)
    with monkeypatch.context() as patch:
        if boundary == "rename_response": patch.setattr(initial, "_rename_noreplace", rename_then_lose)
        else: patch.setattr(initial.os, "fsync", fsync)
        assert case.issue()["status"] == "rejected"
    raw = case.receipt().read_bytes(); original = json.loads(raw)
    inode = case.receipt().stat().st_ino
    monkeypatch.setattr(signing, "issue_exact_owner_release", lambda **kw:pytest.fail("retry renewed original signature"))
    synced = []
    def record_sync(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        return original_fsync(fd)
    monkeypatch.setattr(initial.os, "fsync", record_sync)
    result = case.issue()
    assert synced == [True]  # retry also completes a lost durable-publication acknowledgement
    assert result["status"] == "succeeded"
    assert result["expires_at"] == original["signed_owner_proof"]["payload"]["expires_at"]
    assert case.receipt().read_bytes() == raw and case.receipt().stat().st_ino == inode
    assert case.receipt().stat().st_nlink == 1 and len(list(case.proofs.iterdir())) == 1


def test_concurrent_same_id_decisions_publish_one_complete_original(case, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    gate = Barrier(2)
    original = initial._rename_noreplace
    def simultaneous(source, target):
        staged = json.loads(source.read_bytes())
        assert staged["signed_owner_proof"]["payload"]["approval_id"] == "owner-mcp-"+"1"*32
        assert source.stat().st_nlink == 1
        gate.wait(timeout=10)
        return original(source, target)
    monkeypatch.setattr(initial, "_rename_noreplace", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _:case.issue(), range(2)))
    assert all(row["status"] == "succeeded" for row in results) and results[0] == results[1], results
    stored = json.loads(case.receipt().read_bytes())
    assert results[0]["expires_at"] == stored["signed_owner_proof"]["payload"]["expires_at"]
    assert case.receipt().stat().st_nlink == 1 and len(list(case.proofs.iterdir())) == 1


def test_atomic_no_overwrite_unavailable_has_no_unsafe_fallback(case, monkeypatch):
    def unavailable(*args):
        raise initial.StageA0OwnerIssuerDenied("STAGE_A0_ATOMIC_PUBLISH_UNAVAILABLE")
    monkeypatch.setattr(initial, "_rename_noreplace", unavailable)
    result = case.issue()
    assert result["status"] == "rejected" and "ATOMIC_PUBLICATION_FAILED" in result["error_code"]
    assert not case.receipt().exists() and not list(case.proofs.iterdir())


@pytest.mark.parametrize("fault", [
    None, "partial", "admin", "client", "revoked", "inactive", "v1", "drift", "unavailable",
    "other_action", "wrong_schema", "rollback", "manifest", "digest", "steps", "extra", "multiple",
    "missing", "no_receipt", "denied", "wrong_id", "wrong_profile", "older_source", "moved",
    "path", "link", "writable", "duplicate",
])
def test_retained_maintenance_review_is_owner_only_and_never_issues(case, monkeypatch, fault):
    from jason_runtime.native_approval_boundary import MAINTENANCE_ANCHOR_SUCCESSOR, MAINTENANCE_V2

    from jason_runtime import native_approval_boundary as native

    action, schema = MAINTENANCE_ANCHOR_SUCCESSOR
    app = server._runtime()
    component = "approval-infrastructure"
    calls = []
    args = dict(action_id=action, scope_schema_id=schema, component_id=component,
                candidate_sha="a"*40, rollback_sha="b"*40, scope_sha256="c"*64, manifest_sha256="c"*64)
    if fault == "admin": case.token.claims["oid"] = case.owner.microsoft_admin_oid
    if fault == "client": case.binding.client_id = "client"
    if fault == "other_action":
        args.update(action_id="REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", scope_schema_id="native-approval-closure-v2")
    if fault == "wrong_schema": args["scope_schema_id"] = initial.SCHEMA
    if fault == "rollback": args["rollback_sha"] = args["candidate_sha"]
    if fault == "manifest": args["manifest_sha256"] = "f"*64
    if fault == "extra": args["other"] = "private"
    step = dict(capability_name=MAINTENANCE_V2[0], capability_version=MAINTENANCE_V2[1], arguments=args)
    profile = dict(component_id=component, policy_digest="d"*64, maximum_lifetime_seconds=900,
                   title="Private fixture", steps=[step] * (2 if fault == "multiple" else 1))
    digest = initial.digest(profile)

    result = dict(profile=profile, profile_sha256="0"*64 if fault == "digest" else digest,
        expected_steps=[] if fault == "steps" else [
            {**s, "arguments": {**args, "native_profile_sha256": digest}} for s in profile["steps"]])
    source, request_id = "e"*40, "f"*64
    index = dict(source_sha=source, request_id=request_id, profile_sha256=result["profile_sha256"])
    if fault == "path": index["request_id"] = "../private"
    if fault == "older_source": index["source_sha"] = "9"*40
    if fault == "wrong_profile": index["profile_sha256"] = "8"*64
    record = dict(request_id="0"*64 if fault == "wrong_id" else request_id, result=result,
                  status="denied" if fault == "denied" else "succeeded")
    monkeypatch.setattr(native, "RESULTS", case.root)
    pointer, receipt = case.root / "maintenance-review.json", case.root / (request_id + ".json")
    if fault != "missing": replace_readonly_fixture(pointer, index)
    if fault == "link": receipt.symlink_to(pointer)
    elif fault != "no_receipt": replace_readonly_fixture(receipt, record)
    if fault == "writable": receipt.chmod(0o644)
    if fault == "duplicate":
        pointer.chmod(0o600)
        pointer.write_bytes(b'{"source_sha":"bad",' + initial.canonical(index)[1:])
        pointer.chmod(0o444)
    read = initial._read_file
    def observe(path, **kw):
        calls.append(path)
        assert path in (pointer, receipt) and kw["uid"] == 0 and kw["root_parents"]
        if fault == "unavailable": raise PermissionError("private native details")
        if path == receipt and fault == "revoked": case.binding.status = "disabled"
        if path == receipt and fault == "moved":
            replace_readonly_fixture(pointer, {**index, "request_id": "4"*64})
        return read(path, **kw)
    monkeypatch.setattr(initial, "_read_file", observe)

    def readiness():
        ready = fault != "inactive" and not (fault == "drift" and calls)
        return dict(status="ready" if ready else "drifted", workflow_ready=ready, current_source_sha=source)

    contract = (MAINTENANCE_V2[0], "1.0.0") if fault == "v1" else MAINTENANCE_V2
    client = SimpleNamespace(call=lambda *a, **kw: pytest.fail("started the shared worker"))
    boundary = SimpleNamespace(client=client, policy_digest=profile["policy_digest"],
        contracts=(contract,), requester_identity_id="jason-autonomy-worker")
    app.universal_approval_handler = SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary))
    app.native_approval_readback = readiness
    monkeypatch.setattr(signing, "read_service_owner_signing_key", lambda *a: pytest.fail("read signer"))
    monkeypatch.setattr(initial, "_offer", lambda *a: pytest.fail("initial offer fallback"))
    selector = dict(review_action_id=action, review_scope_schema_id=None if fault == "partial" else schema)
    tool = server.mcp._tool_manager.get_tool("jason_mcp_status")
    result = asyncio.run(tool.run(selector, context=None))
    if fault is None:
        assert result == dict(status="recorded_review", read_only=True, live_preflight_verified=False,
                              profile_sha256=digest, **args)
        assert calls == [pointer, receipt, pointer]
        assert case.issue(action_id=action, scope_schema_id=schema)["status"] == "rejected"
    else:
        assert result["status"] == "rejected"
        assert set(result) == {"status", "error_code"} and "private" not in str(result)
        if fault in {"missing", "no_receipt"}: assert result["error_code"] == "MAINTENANCE_PROFILE_UNAVAILABLE"
    blocked = fault in {"partial", "admin", "client", "inactive", "v1"}
    assert (not calls) == blocked
    assert not list(case.proofs.iterdir())
