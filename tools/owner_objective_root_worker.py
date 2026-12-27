#!/usr/bin/env python3
"""Root entrypoint for typed, exact objective operations; no shell interface."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import base64
import binascii
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import secrets

TRUSTED = Path("/usr/local/lib/jason/owner-objective/trusted")
ENTRY = TRUSTED / "tools/owner_objective_root_worker.py"
CONFIG = Path("/etc/jason-owner-release/owner-objective.json")
SPOOL = Path("/var/lib/jason-owner-release/owner-objective-inbox")
PRIVATE = Path("/var/lib/jason-owner-release/objectives")
NATIVE_INSTALL = Path("/usr/local/lib/jason/scoped-backport")
CURRENT_POLICY = Path("/var/lib/jason/authority/universal-approval-policy.json")
CURRENT_AUTHORITY = Path("/var/lib/jason/authority/authority.sqlite3")
CURRENT_BINDINGS = Path("/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3")
CURRENT_SPOOL = Path("/var/lib/jason/authority/owner-objective-inbox")
CURRENT_RESULTS = Path("/etc/jason-owner-release/coordinated-readback/owner-objective-results")
CURRENT_REGISTRATION = CURRENT_RESULTS.parent / "owner-objective-registration.json"
CURRENT_PROCESSED = PRIVATE / "processed"
CURRENT_CONTRACTS = {
    "coordinated-release": ("release.production.native.promote", "1.0.0"),
    "coordinated-controller": ("release.controller.maintenance.upgrade", "1.0.0"),
    "approval-infrastructure": ("release.approval.maintenance.refresh", "1.0.0"),
}
_ID = re.compile(r"[0-9a-f]{64}\Z")


class NativeFirstAttemptNotStarted(PermissionError):
    """Only the registered native handler's independent proof can raise this."""
    def __init__(self):
        super().__init__("OBJECTIVE_NATIVE_FIRST_ATTEMPT_NOT_STARTED")


def root_read(path: Path, mode=0o444, maximum=2000000, empty_ok=False, *, uid=0) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        m, link = os.fstat(stream.fileno()), path.lstat()
        if (not stat.S_ISREG(m.st_mode) or stat.S_ISLNK(link.st_mode)
                or (m.st_dev, m.st_ino) != (link.st_dev, link.st_ino)
                or m.st_uid != uid or m.st_gid != uid or m.st_nlink != 1
                or stat.S_IMODE(m.st_mode) != mode or not (0 if empty_ok else 1) <= m.st_size <= maximum):
            raise PermissionError("OBJECTIVE_ROOT_FILE_IDENTITY")
        raw = stream.read(maximum + 1)
    if len(raw) != m.st_size:
        raise PermissionError("OBJECTIVE_ROOT_FILE_CHANGED")
    return raw


# Historical evidence only. The first three receipts are bound by the original
# journal + audit byte commitment. The fourth binds the independently checked
# Teams decision (including the exact packet), policies and both readbacks.
# These commitments identify one past transition, never authority to deploy.
_HISTORY_ROOT = Path("/var/lib/jason/openclaw/release-manager/root-operator-approvals")
_HISTORY_PREFIX = "de92aba695e9f4b3a58bb5deb60710c0bc2c10339e68c419bbff4b123dd871ea"
_HISTORY_DECISION = "ade5c7fb76419a54bfeec8f17cce4d6bafce5c86d8d9c60d90a7e38db972b8f2"
_HISTORY_POLICY = "2bf7e6f853a907f052c2086422adf532ca265de0b0d44926bb88b37125510215"
_HISTORY_LIVE = "ddad11c6a362a37bde0a9226000d8562cd22edd4b279c8930ce3ac1c8fa4fd02"


_HISTORY_PAIR = "a7faee61f15337c3bd8115c31737d70e6aa09271f580a59522e92315f3959d9a"
_HISTORY_IDS = ("release-53dc118dd77b76ac", "release-d81b7d2c66974408", "release-449ddb77c7ff9521")


def maintenance_pair(native_id, live_id):
    return (all(isinstance(v, str) and re.fullmatch(r"release-[0-9a-f]{16}", v) for v in (native_id, live_id))
            and sha256((native_id + ":" + live_id).encode()).hexdigest() == _HISTORY_PAIR)


def verified_maintenance_history(native_id, journal_sha256, current):
    """Read only fixed Root receipts. Never infer completion from a public mirror."""
    try:
        return _check_maintenance_history(native_id, journal_sha256, current)
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RuntimeError) as exc:
        raise PermissionError("MAINTENANCE_COMPONENT_HISTORY_MISMATCH") from exc


def _check_maintenance_history(native_id, journal_sha256, current):
    def require(condition):
        if not condition:
            raise PermissionError("MAINTENANCE_COMPONENT_HISTORY_MISMATCH")

    def digest(value):
        return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                 allow_nan=False).encode()).hexdigest()

    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs))
        return result

    def receipt(rid):
        raw = root_read(_HISTORY_ROOT / (rid + "-administrator-led.json"), 0o600, maximum=262144)
        row = json.loads(raw, object_pairs_hook=unique)
        require(row["release_id"] == rid and row["native_eligibility_not_claimed"] is True)
        return row, sha256(raw).hexdigest()

    require(maintenance_pair(native_id, current["release_id"]) and digest(current) == _HISTORY_LIVE)
    info = _HISTORY_ROOT.lstat()
    require(_HISTORY_ROOT.resolve(strict=True) == _HISTORY_ROOT and stat.S_ISDIR(info.st_mode)
            and info.st_uid == info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o700)
    rows = []
    for rid in _HISTORY_IDS:
        row, raw_hash = receipt(rid)
        if not rows:
            require(row["previous_release_id"] == native_id)
            previous, packet, message = (row["previous_readback_sha256"], row["packet_sha256"],
                                          row["owner_message_id"])
            first = row["root_component_readback_sha256"]
        else:
            previous, packet, message = (row["original_readback_sha256"], row["review_packet_sha256"],
                                          row["owner_teams_message_id"])
            if len(rows) == 1:
                require(previous == first)
            else:
                prior = row["original_component_readback"]
                require(prior["release_id"] == rows[-1][0] and prior["manifest_sha256"] == rows[-1][-1]
                        and digest(prior) == previous)
        rows.append([rid, raw_hash, packet, str(message), previous, row["manifest_sha256"]])
    last_hash = row["new_readback_sha256"]
    require(digest([native_id, journal_sha256, rows, last_hash]) == _HISTORY_PREFIX)
    final, fingerprint = receipt(current["release_id"])
    decision = {k: final[k] for k in ("owner_entra_id", "owner_message_url", "owner_message_id",
        "owner_message_time", "owner_decision_channel", "packet_sha256", "release_id", "content")}
    policies = {k: dict(before=final["original_policy_hashes"][k], after=v)
                for k, v in final["replacement_policy_hashes"].items()}
    require(digest(decision) == _HISTORY_DECISION
            and policies.keys() == final["original_policy_hashes"].keys()
            and digest([policies, final["protected_source_prs"]]) == _HISTORY_POLICY)
    previous = final["original_component_readback"]
    gateway = final["protected_peers"]["jason-teams-gateway"]
    peer = current["components"]["jason-teams-gateway"]
    require(peer == previous["components"]["jason-teams-gateway"]
            and gateway["id"] == peer["container_id"] and gateway["image"] == peer["image_id"]
            and gateway["running"] is True and gateway["oom"] is False and gateway["status"] == "running")
    require(final["schema_version"] == "1.0" and final["kind"] == "administrator-led"
            and final["native_approval_registration_verified"] is True
            and final["status"] == "deployed_pending_provider_write_canary"
            and final["previous_release_id"] == previous["release_id"] == rows[-1][0]
            and previous["manifest_sha256"] == rows[-1][-1]
            and digest(previous) == final["previous_readback_sha256"] == last_hash
            and final["original_components"] == previous["components"]
            and final["root_component_readback_sha256"] == _HISTORY_LIVE
            and current == dict(previous, release_id=final["release_id"],
                                manifest_sha256=final["manifest_sha256"], scope_sha256=final["manifest_sha256"],
                                components=final["new_components"]))
    return digest([_HISTORY_PREFIX, fingerprint, _HISTORY_LIVE])


def load_verified(path: Path, name: str, expected: str):
    raw = root_read(path)
    if sha256(raw).hexdigest() != expected:
        raise PermissionError("OBJECTIVE_TRUSTED_CODE_CHANGED")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


def active_owner(config, tenant, oid, *, capabilities=None):
    if tenant != config["tenant_id"] or oid != config["owner_oid"]:
        return None
    binding = sqlite3.connect("file:" + config["bindings_db"] + "?mode=ro", uri=True, timeout=2)
    try:
        row = binding.execute(
            "SELECT jason_identity_id,client_id,status FROM microsoft_identity_bindings "
            "WHERE microsoft_tenant_id=? AND microsoft_object_id=?", (tenant, oid)).fetchone()
    finally:
        binding.close()
    expected = config["owner_identity_id"]
    if row != (expected, None, "active"):
        return None
    authority = sqlite3.connect("file:" + config["authority_db"] + "?mode=ro", uri=True, timeout=2)
    try:
        row = authority.execute("SELECT payload FROM identities WHERE identity_id=?", (expected,)).fetchone()
        service = authority.execute("SELECT payload FROM identities WHERE identity_id=?",
                                    (config["requester_identity_id"],)).fetchone()
        required = config["required_grants_sha256"]
        caps = ({"release.documentation.publisher.restore", "release.documentation.publisher.verify",
                 "interaction.owner.acceptance.record"} if capabilities is None else set(capabilities))
        if not caps or not isinstance(required, dict) or len(required) != 2 * len(caps):
            return None
        needed = {(subject, capability) for subject in (expected, config["requester_identity_id"])
                  for capability in caps}
        found = set()
        for grant_id, digest in required.items():
            record = authority.execute("SELECT payload FROM authority_grants WHERE grant_id=?", (grant_id,)).fetchone()
            if record is None:
                return None
            grant = json.loads(record[0])
            raw = json.dumps(grant, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            if (sha256(raw).hexdigest() != digest or grant.get("status") != "active"
                    or grant.get("organization_id") != "aot" or grant.get("client_id") is not None
                    or grant.get("permission") != "execute"
                    or (capabilities is not None and grant.get("approval_required") is not
                        (grant.get("subject_id") == config["requester_identity_id"]))
                    or grant.get("effective_from") is not None or grant.get("effective_until") is not None):
                return None
            found.add((grant.get("subject_id"), grant.get("capability")))
        if found != needed:
            return None
    finally:
        authority.close()
    if row is None:
        return None
    identity = json.loads(row[0])
    if service is None:
        return None
    requester = json.loads(service[0])
    if (requester.get("identity_id") != config["requester_identity_id"]
            or requester.get("identity_type") != "service"
            or requester.get("organization_id") != "aot" or requester.get("status") != "active"):
        return None
    if (identity.get("identity_id") != expected or identity.get("organization_id") != "aot"
            or identity.get("identity_type") not in ("human", "person")
            or identity.get("status") != "active"):
        return None
    return expected


def verify_code_closure(config):
    files = config["files_sha256"]
    if not isinstance(files, dict) or not 1 <= len(files) <= 512:
        raise PermissionError("OBJECTIVE_INSTALLED_CODE_CLOSURE_REQUIRED")
    for name, expected in files.items():
        path = Path(name)
        if (path.is_absolute() or ".." in path.parts or (config.get("schema_version") == "2.0" and path.suffix != ".py")
                or path.parts[0] not in ("tools", "implementation")
                or not isinstance(expected, str) or not _ID.fullmatch(expected)):
            raise PermissionError("OBJECTIVE_INSTALLED_CODE_PATH")
        if sha256(root_read(TRUSTED / name, empty_ok=True)).hexdigest() != expected:
            raise PermissionError("OBJECTIVE_INSTALLED_CODE_CLOSURE_CHANGED")
    return files


def gateway_verifier(config, files):
    signed_path = "implementation/connectors/openclaw/src/jason_openclaw/signed_transport.py"
    signed = load_verified(TRUSTED / signed_path, "objective_existing_signed_transport", files[signed_path])
    from cryptography.hazmat.primitives.serialization import load_pem_public_key, Encoding, PublicFormat
    public = {}
    for row in config["gateway_keys"]:
        raw = root_read(Path(row["public_key_path"]))
        fingerprint = sha256(load_pem_public_key(raw).public_bytes(
            Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).hexdigest()
        if fingerprint != row["sha256_fingerprint"] or row["key_id"] in public:
            raise PermissionError("OBJECTIVE_GATEWAY_PUBLIC_KEY_CHANGED")
        public[row["key_id"]] = raw
    if not 1 <= len(public) <= 4:
        raise PermissionError("OBJECTIVE_GATEWAY_KEY_SET_REQUIRED")
    machines = {row["key_id"]: row["machine_identity"] for row in config["gateway_keys"]}
    authenticator = signed.Ed25519TransportAuthenticator(public, machines)
    return authenticator, frozenset(machines.values())


def registered_release_components(config):
    """Select installed primitive types only from separately admitted Root config."""
    if "release_components" not in config:
        return ()
    from implementation.kernel.native_release_selection import release_components
    if (config.get("production_release_contract_version") != "2.0.0"
            or "coordinated-release" not in config.get("operations", ())):
        raise PermissionError("OBJECTIVE_RELEASE_COMPONENTS_REQUIRE_PRODUCTION_ADMISSION")
    return release_components(config["release_components"])


def load_independent_native_sources(config, files):
    """Reuse fixed existing native modules without changing their immutable files.

    The normal adapter and shared guard belong to this reviewed worker/native
    closure. Only the original independent controller/host and unchanged signer
    load from their preexisting native installation. No request supplies a path.
    """
    if not any(kind == "independent-component" for _, kind in registered_release_components(config)):
        return
    root = Path("/opt/jason/independent-component-release/trusted")
    for path in (root, root / "tools", root / "implementation", root / "implementation/kernel", *root.parents):
        info = path.lstat()
        if (path.is_symlink() or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != 0 or info.st_mode & 0o022):
            raise PermissionError("OBJECTIVE_INDEPENDENT_NATIVE_CUSTODY")
    source = "tools/independent_component_control_install_root.py"
    if source not in files or "tools/independent_component_normal_release.py" not in files:
        raise PermissionError("OBJECTIVE_INDEPENDENT_NATIVE_CLOSURE_REQUIRED")
    pins = load_verified(TRUSTED / source, "objective_existing_independent_pins", files[source]).PINNED
    # Preserve the current separately verified shared safety guard; the old
    # standalone install retains its old guard for immutable historical use.
    names = ("implementation/kernel/signed_owner_release.py",
             "tools/independent_component_release.py", "tools/independent_component_host_adapter.py")
    for name in names:
        module_name = name[:-3].replace("/", ".")
        expected = pins[name]
        existing = sys.modules.get(module_name)
        if existing is not None:
            path = Path(existing.__file__).resolve()
            if path not in (root / name, TRUSTED / name, NATIVE_INSTALL / name):
                raise PermissionError("OBJECTIVE_INDEPENDENT_NATIVE_MODULE_ORIGIN")
            if sha256(root_read(path)).hexdigest() != expected:
                raise PermissionError("OBJECTIVE_INDEPENDENT_NATIVE_MODULE_CHANGED")
            # The immutable controller/host enforce their original __file__.
            if name.startswith("tools/") and path != root / name:
                raise PermissionError("OBJECTIVE_INDEPENDENT_NATIVE_MODULE_IDENTITY")
        else:
            load_verified(root / name, module_name, expected)


def registered_release_action(config, component, kind, offer, *, store, authenticator, machines):
    """Compose a fixed typed handler from independently retained native material."""
    from tools.scoped_backport_release import digest
    if kind == "coordinated-components":
        from tools import scoped_backport_coordinated as co
        from tools import scoped_backport_coordinated_host as live
        from tools.pmv4_objective_coordinated_release import CoordinatedReleaseObjective
        scope = offer["scope"]
        manifest = co.validate_manifest(dict(scope, scope_sha256=digest(scope)))
        staged = live.active_staged_offer()
        if staged is None or staged.get("manifest") != manifest:
            # A completed or unclaimed expired review must not block another
            # independent component after the native staged offer advances.
            # Preserve every original record; unresolved claims/cards still deny.
            store.require_review_replaceable(offer, at=datetime.now(timezone.utc))
            return None
        action = CoordinatedReleaseObjective(manifest, staged["profile"], config["policy_digest"],
                                             component_id=component, contract_version="2.0.0")
    elif kind == "independent-component":
        from tools.independent_component_normal_release import load_reviewed_offer
        action = load_reviewed_offer(offer, config["policy_digest"], store=store,
            authenticator=authenticator, allowed_machine_identities=machines)
    else:
        raise PermissionError("OBJECTIVE_UNREGISTERED_RELEASE_PRIMITIVE")
    if (action.profile.component_id != component or action.profile.policy_digest != config["policy_digest"]
            or action.profile.material() != offer["profile"]
            or action.profile.sha256 != offer["profile_sha256"]):
        raise PermissionError("OBJECTIVE_REGISTERED_RELEASE_PROFILE_CHANGED")
    return action


def prepare_registered_release(config, message, *, store, ports, now):
    from implementation.kernel.native_release_selection import release_selector
    from tools.scoped_backport_release import digest
    components = registered_release_components(config)
    component = message["component_id"]
    selector = release_selector(components, component)
    if ((message.get("action_id"), message.get("scope_schema_id")) != selector
            or set(message) != {"schema_version", "operation", "component_id", "candidate_sha",
                                "reviewed_sha", "rollback_sha", "action_id", "scope_schema_id"}
            or any(not isinstance(message[k], str) or re.fullmatch(r"[0-9a-f]{40}", message[k]) is None
                   for k in ("candidate_sha", "reviewed_sha", "rollback_sha"))
            or ports["current_owner_identity"](config["tenant_id"], config["owner_oid"]) != config["owner_identity_id"]):
        raise PermissionError("OBJECTIVE_EXACT_REGISTERED_RELEASE_REVIEW_REQUIRED")
    kind = dict(components)[component]
    if kind == "coordinated-components":
        from tools import scoped_backport_coordinated as co
        from tools import scoped_backport_coordinated_root as native
        from tools.pmv4_objective_coordinated_release import CoordinatedReleaseObjective
        host, manifest, native_profile = native.load_installed()
        if (manifest["candidate_sha"] != message["candidate_sha"]
                or manifest["rollback_sha"] != message["rollback_sha"]
                or host.active_review_sha != message["reviewed_sha"]):
            raise PermissionError("OBJECTIVE_REGISTERED_COORDINATED_SOURCE_CHANGED")
        action = CoordinatedReleaseObjective(manifest, native_profile, config["policy_digest"],
                                             component_id=component, contract_version="2.0.0")
        if action.preflight(step_index=0, after_attempt=False) is not True:
            raise PermissionError("OBJECTIVE_REGISTERED_RELEASE_PREFLIGHT")
        scope, profile = co._scope(manifest), action.profile
    else:
        from tools.independent_component_normal_release import prepare_reviewed_scope
        scope, profile = prepare_reviewed_scope(component_id=component,
            candidate_sha=message["candidate_sha"], reviewed_sha=message["reviewed_sha"],
            rollback_sha=message["rollback_sha"], policy_digest=config["policy_digest"], store=store,
            authenticator=ports["authenticator"], allowed_machine_identities=ports["allowed_machine_identities"])
    args = profile.steps[0]["arguments"]
    if (profile.component_id != component or args["scope_sha256"] != digest(scope)
            or (args["action_id"], args["scope_schema_id"]) != selector
            or args["candidate_sha"] != message["candidate_sha"]
            or args["rollback_sha"] != message["rollback_sha"]):
        raise PermissionError("OBJECTIVE_REGISTERED_RELEASE_SCOPE_CHANGED")
    row = store.retain_reviewed_offer(scope=scope, profile=profile, at=now)
    return {"profile": row["profile"], "profile_sha256": row["profile_sha256"],
            "expected_steps": list(profile.expected_steps())}


def current_registration(config):
    operations = config.get("operations")
    if (not isinstance(operations, list) or not operations
            or len(set(operations)) != len(operations)
            or not set(operations) <= CURRENT_CONTRACTS.keys()
            or config.get("requester_identity_id") != "jason-autonomy-worker"
            or config.get("policy_path") != str(CURRENT_POLICY)
            or config.get("authority_db") != str(CURRENT_AUTHORITY)
            or config.get("bindings_db") != str(CURRENT_BINDINGS)
            or config.get("activation_path") != str(CURRENT_REGISTRATION)
            or not re.fullmatch(r"[0-9a-f]{40}", config.get("source_sha", ""))
            or not _ID.fullmatch(config.get("policy_digest", ""))
            or ("controller_reviewed_offers" in config and config["controller_reviewed_offers"] is not True)
            or (("coordinated-controller" in operations) !=
                (isinstance(config.get("controller_scope"), dict)
                 or config.get("controller_reviewed_offers") is True))
            or (isinstance(config.get("controller_scope"), dict)
                and config.get("controller_reviewed_offers") is True)):
        raise PermissionError("OBJECTIVE_CURRENT_REGISTRATION")
    contracts = dict(CURRENT_CONTRACTS)
    controller_version = config.get("controller_contract_version", "1.0.0")
    if controller_version not in ("1.0.0", "2.0.0"):
        raise PermissionError("OBJECTIVE_CONTROLLER_CONTRACT_VERSION")
    if controller_version == "2.0.0":
        # Exact-source case-specific extension, no generic new approval route.
        from tools import pmv4_objective_controller_upgrade as controller
        if ("coordinated-controller" not in operations
                or config.get("controller_reviewed_offers") is not True
                or config.get("controller_contract_action") != controller.FINANCE_ACTION
                or config.get("controller_contract_scope_schema") != controller.FINANCE_SCOPE_SCHEMA):
            raise PermissionError("OBJECTIVE_CONTROLLER_V2_LORI_ONLY")
        contracts["coordinated-controller"] = (controller.CAPABILITY, controller_version)
    elif ("controller_contract_action" in config
          or "controller_contract_scope_schema" in config):
        raise PermissionError("OBJECTIVE_CONTROLLER_V1_NO_EXTENSION")
    version = config.get("maintenance_contract_version", "1.0.0")
    if version not in ("1.0.0", "2.0.0"):
        raise PermissionError("OBJECTIVE_MAINTENANCE_CONTRACT_VERSION")
    if version == "2.0.0":
        if "approval-infrastructure" not in operations or anchor_call("authority-admission") != {
                "action_id": "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY",
                "scope_schema_id": "authority-enrollment-v1",
                "capability_name": "release.approval.maintenance.refresh", "capability_version": "2.0.0"}:
            raise PermissionError("OBJECTIVE_INDEPENDENT_V2_ADMISSION_REQUIRED")
        contracts["approval-infrastructure"] = ("release.approval.maintenance.refresh", "2.0.0")
    production_version = config.get("production_release_contract_version", "1.0.0")
    if production_version not in ("1.0.0", "2.0.0"):
        raise PermissionError("OBJECTIVE_PRODUCTION_CONTRACT_VERSION")
    if production_version == "2.0.0":
        if ("coordinated-release" not in operations or anchor_call("production-admission") != {
                "action_id": "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER",
                "scope_schema_id": "ticket-core-policy-consumer-release-v1",
                "capability_name": "release.production.native.promote", "capability_version": "2.0.0"}):
            raise PermissionError("OBJECTIVE_INDEPENDENT_PRODUCTION_V2_ADMISSION_REQUIRED")
        contracts["coordinated-release"] = ("release.production.native.promote", "2.0.0")
    registration = {"schema_version": "2.0", "ready": True, "source_sha": config["source_sha"],
            "policy_digest": config["policy_digest"],
            "requester_identity_id": config["requester_identity_id"],
            "contracts": [list(contracts[name]) for name in sorted(operations)]}
    components = registered_release_components(config)
    if components:
        from implementation.kernel.native_release_selection import component_rows
        registration.update(schema_version="3.0", release_components=component_rows(components))
    return registration


def current_policy(config, plan_digest):
    # Re-read the actual existing canonical policy, not a stale private copy.
    policy = json.loads(root_read(CURRENT_POLICY, 0o600, maximum=65536, uid=1000))
    if plan_digest(policy) != config["policy_digest"]:
        raise PermissionError("OBJECTIVE_POLICY_CHANGED")
    return policy


def _require_completed_finance_review(offered, config, store, authenticator, machines):
    """Keep one completed finance review as history after exact v1 selection.

    This verifies the original v2 evidence without registering it for fresh
    execution. The normal prepare path alone may replace its active pointer.
    """
    from tools import pmv4_objective_controller_upgrade as controller
    from tools import scoped_backport_controller_upgrade_root as native
    scope = offered["scope"]
    profile = controller.profile_for(scope, config["policy_digest"],
                                     contract_version=controller.FINANCE_VERSION)
    if (offered["profile"] != profile.material()
            or offered["profile_sha256"] != profile.sha256):
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_PROFILE")
    store.require_review_replaceable(offered, at=datetime.now(timezone.utc))
    scope_hash = profile.steps[0]["arguments"]["scope_sha256"]
    intent, result = native.attempt_paths(scope_hash)
    row = native.live.root_json(intent, max_size=2_000_000)
    if native.live.root_json(result) != {
            "status": "controller_installed_verified", "scope_sha256": scope_hash}:
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_NATIVE_RESULT")
    directory = store._plan(row.get("approval_id"))
    signed = store._read(directory / "verified-decision.json")["signed_envelope"]
    claim, outcome = store.historical_native_claim(
        approval_id=directory.name, step_index=0, signed_envelope=signed,
        authenticator=authenticator, allowed_machine_identities=machines)
    reference = controller.claim_reference(claim, profile)
    if (row.get("authority_kind") != "verified_original_teams_plan"
            or row.get("teams_claim") != reference
            or row.get("approval_id") != reference["approval_id"]
            or row.get("scope") != scope or row.get("scope_sha256") != scope_hash
            or store.status(approval_id=directory.name)["state"] != "verified_complete"
            or outcome != dict(status="verified",
                **{name: reference[name] for name in (
                    "approval_id", "plan_fingerprint", "step_index", "claim_id")},
                candidate_sha=scope["candidate_sha"], scope_sha256=scope_hash,
                manifest_sha256=scope_hash)):
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_TERMINAL_PROOF")
    # Verify the current reader's installed closure and the original immutable
    # candidate/reviewed/rollback sources. Do not relabel the original installer
    # or run its consumed claim against the successor implementation.
    native.verified_teams_source(config["source_sha"], scope["reviewed_sha"],
        scope["candidate_sha"], scope["rollback_sha"], historical=True)
    native.git("merge-base", "--is-ancestor", scope["installer_sha"], config["source_sha"])
    images = row.get("before_images")
    if not isinstance(images, list) or len(images) != 2:
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_BEFORE_IMAGES")
    before_host, before_policy = [base64.b64decode(raw, validate=True) for raw in images]
    plan = native.upgrade.plan_upgrade(scope["candidate_sha"], scope["rollback_sha"],
        before_host, native.git("show", scope["rollback_sha"] + ":" + native.SOURCE),
        native.git("show", scope["candidate_sha"] + ":" + native.SOURCE), before_policy)
    if dict(plan.scope(), **{name: scope[name] for name in (
            "installer_sha", "reviewed_sha", "prior_release_id", "release_policy_sha256")}) != scope:
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_NATIVE_SCOPE")
    if any(native.live.exact_file(item.path, uid=0, mode=item.mode) != item.after
           for item in plan.files):
        raise PermissionError("OBJECTIVE_RETAINED_FINANCE_AFTER_IMAGES")


def current_runtime(config, files, authenticator, machines, *, recover_interrupted=True):
    from tools.pmv4_teams_objective_admission import canonical, plan_digest
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools import scoped_backport_coordinated_host as live
    from tools.pmv4_objective_coordinated_release import CoordinatedReleaseObjective
    from tools.pmv4_objective_controller_upgrade import ControllerUpgradeObjective
    expected = current_registration(config)
    activation = json.loads(root_read(CURRENT_REGISTRATION))
    if activation != expected:
        raise PermissionError("OBJECTIVE_CURRENT_ACTIVATION_CHANGED")
    bindings = []
    store = RootObjectiveStore()
    # Recover an interrupted, already-authorized maintenance before checking a
    # potentially half-written controller/pin. No new effect or vote is issued.
    if "coordinated-controller" in config["operations"]:
        offered = (store.reviewed_offer("coordinated-controller")
                   if config.get("controller_reviewed_offers") is True else None)
        scope = (offered["scope"] if offered is not None else config.get("controller_scope"))
        if scope is not None:
            version = config.get("controller_contract_version", "1.0.0")
            retained_steps = offered["profile"].get("steps") if offered is not None else None
            if (offered is not None and
                    offered["profile"]["policy_digest"] != config["policy_digest"]):
                # A separately approved policy update cannot reuse an old vote.
                # Preserve the old review and its receipts; permit fresh review
                # only when no original card or unresolved claim would be lost.
                store.require_review_replaceable(offered, at=datetime.now(timezone.utc))
            elif (version == "1.0.0" and isinstance(retained_steps, list)
                    and len(retained_steps) == 1
                    and retained_steps[0].get("capability_version") == "2.0.0"):
                _require_completed_finance_review(offered, config, store, authenticator, machines)
            else:
                options = ({"contract_version": version} if version == "2.0.0" else {})
                action = ControllerUpgradeObjective(scope, config["policy_digest"], **options)
                if offered is not None and action.profile.sha256 != offered["profile_sha256"]:
                    raise PermissionError("OBJECTIVE_REVIEWED_CONTROLLER_POLICY_CHANGED")
                if recover_interrupted:
                    action.recover_interrupted()
                bindings.append(NativeOperationBinding(action.profile, action))
    live.verify_installed_policy()
    if registered_release_components(config):
        name = "implementation/kernel/native_release_selection.py"
        if name not in files:
            raise PermissionError("OBJECTIVE_REGISTERED_RELEASE_VALIDATOR_NOT_PINNED")
        from implementation.kernel import native_release_selection as selection
        if (Path(selection.__file__).resolve() != NATIVE_INSTALL / name
                or sha256(root_read(NATIVE_INSTALL / name)).hexdigest() != files[name]):
            raise PermissionError("OBJECTIVE_REGISTERED_RELEASE_VALIDATOR_CLOSURE_CHANGED")
    load_independent_native_sources(config, files)
    current_policy(config, plan_digest)
    if "approval-infrastructure" in config["operations"]:
        offer = store.reviewed_offer("approval-infrastructure")
        if offer is not None:
            if offer["profile"]["policy_digest"] != config["policy_digest"]:
                store.require_review_replaceable(offer,at=datetime.now(timezone.utc))
            else:
                action = ApprovalInfrastructureObjective(offer,config)
                bindings.append(NativeOperationBinding(action.profile,action))
    if "coordinated-release" in config["operations"]:
        if config.get("production_release_contract_version", "1.0.0") == "2.0.0":
            offer = store.reviewed_offer("coordinated-release")
            if offer is not None:
                if offer["profile"]["policy_digest"] != config["policy_digest"]:
                    store.require_review_replaceable(offer, at=datetime.now(timezone.utc))
                else:
                    action = TicketCoreProductionObjective(offer, config)
                    bindings.append(NativeOperationBinding(action.profile, action))
        else:
            offer = live.active_staged_offer()
            if offer is not None:
                action = CoordinatedReleaseObjective(offer["manifest"], offer["profile"], config["policy_digest"])
                bindings.append(NativeOperationBinding(action.profile, action))
    for component, kind in registered_release_components(config):
        offer = store.reviewed_offer(component)
        if offer is None:
            continue
        if offer["profile"]["policy_digest"] != config["policy_digest"]:
            store.require_review_replaceable(offer, at=datetime.now(timezone.utc))
            continue
        action = registered_release_action(config, component, kind, offer, store=store,
                                           authenticator=authenticator, machines=machines)
        if action is None:
            continue
        if recover_interrupted and callable(getattr(action, "recover_interrupted", None)):
            action.recover_interrupted()
        bindings.append(NativeOperationBinding(action.profile, action))
    actions = RegisteredNativeOperations(tuple(bindings), allow_empty=True)
    caps = tuple(name for name, version in expected["contracts"])

    def current_owner(tenant, oid):
        current_policy(config, plan_digest)
        return active_owner(config, tenant, oid, capabilities=caps)

    ports = dict(authenticator=authenticator, allowed_machine_identities=machines,
        policy_digest=config["policy_digest"], registered_profiles=actions.profiles,
        allowed_components=frozenset(p.component_id for p in actions.profiles),
        current_owner_identity=current_owner)
    native = {"read": lambda path, uid, mode: live.exact_file(path, uid=uid, mode=mode)}
    return store, actions, ports, native, canonical


def runtime(config, *, recover_interrupted=True):
    files = verify_code_closure(config)
    authenticator, machines = gateway_verifier(config, files)
    if config.get("schema_version") == "2.0":
        return current_runtime(config, files, authenticator, machines, recover_interrupted=recover_interrupted)
    from tools.pmv4_teams_objective_admission import canonical, plan_digest
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.pmv4_objective_documentation import DocumentationObjectiveActions
    from tools import owner_objective_source_verifier
    original_path = TRUSTED / "tools/documentation_publisher_install.py"
    raw = root_read(original_path)
    if sha256(raw).hexdigest() != "31af4fcfa40e6e976c10dc2bef8709f32e542358f89929b232dc18b8295f027a":
        raise PermissionError("OBJECTIVE_REVIEWED_NATIVE_PRIMITIVES_CHANGED")
    original = {"__name__": "objective_existing_native_primitives", "__file__": str(original_path)}
    exec(compile(raw, str(original_path), "exec"), original)
    native, namespace = original["primitives"]()
    native["objective_host_transaction"] = namespace["locks"]
    policy = json.loads(root_read(Path(config["policy_path"])))
    store = RootObjectiveStore()
    native_manifest = json.loads(root_read(Path(config["documentation_manifest"])))
    policy_digest = plan_digest(policy)
    if policy_digest != config["policy_digest"]:
        raise PermissionError("OBJECTIVE_POLICY_CHANGED")
    actions = DocumentationObjectiveActions(
        manifest=native_manifest, native=native,
        verify_source=lambda candidate: owner_objective_source_verifier.verify(config, candidate),
        receipt_directory=PRIVATE / "native-receipts")
    ports = dict(authenticator=authenticator,
        allowed_machine_identities=machines,
        policy_digest=policy_digest, allowed_components=frozenset({"documentation-publisher"}),
        current_owner_identity=lambda tenant, oid: active_owner(config, tenant, oid))
    return store, actions, ports, native, canonical


ANCHOR_ENTRY = Path("/usr/local/lib/jason/owner-objective/anchor/tools/owner_objective_maintenance_anchor.py")
INITIAL_SOURCE_REPO = Path("/var/lib/jason-scoped-backport/coordinated/source.git")


def verified_first_trust_review_stage(candidate):
    """Installed, pinned V1 worker attests candidate bytes BEFORE running any stage.

    A Git SHA alone is not an execution permission. Only protected main at
    the exact immutable SHA, 51 Root-owned read-only source files and no
    unreviewed modules may run as the isolated Root reviewer.
    """
    import subprocess
    if not isinstance(candidate,str) or re.fullmatch(r"[0-9a-f]{40}",candidate) is None:
        raise PermissionError("OBJECTIVE_INITIAL_CANDIDATE_SHA")
    stage=TRUSTED.parent/("first-trust-stage-"+candidate[:12])
    env=dict(PATH="/usr/bin:/bin",GIT_CONFIG_GLOBAL="/dev/null",
             GIT_CONFIG_NOSYSTEM="1",GIT_NO_REPLACE_OBJECTS="1",
             GIT_TERMINAL_PROMPT="0")
    def git(*args):
        result=subprocess.run(
            ["/usr/bin/git","-C",str(INITIAL_SOURCE_REPO),*args],
            cwd="/",capture_output=True,env=env,timeout=30)
        if result.returncode!=0 or len(result.stdout)>1_000_000:
            raise PermissionError("OBJECTIVE_INITIAL_VERIFIED_GIT_SOURCE")
        return result.stdout
    if git("remote","get-url","origin").strip()!=b"https://github.com/al-teamaot-com/jason.git":
        raise PermissionError("OBJECTIVE_INITIAL_ORIGIN_CHANGED")
    if git("ls-remote","origin","refs/heads/main")!=(
            candidate+"\trefs/heads/main\n").encode():
        raise PermissionError("OBJECTIVE_INITIAL_PROTECTED_MAIN_CHANGED")
    for directory in (stage,*stage.parents):
        if directory==Path("/"):
            break
        meta=directory.lstat()
        if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid!=0
                or meta.st_gid!=0 or meta.st_mode & 0o022):
            raise PermissionError("OBJECTIVE_INITIAL_ROOT_STAGE_DIRECTORY")
    nodes=tuple(stage.rglob("*"))
    if any(path.is_symlink() or not (path.is_file() or path.is_dir()) for path in nodes):
        raise PermissionError("OBJECTIVE_INITIAL_STAGE_NODE")
    selected=sorted(path for path in nodes if path.is_file())
    if (len(selected)!=51 or
            sum(path.relative_to(stage).parts[0]=="tools" for path in selected)!=45 or
            sum(path.relative_to(stage).parts[0]=="implementation" for path in selected)!=6 or
            any(path.suffix!=".py" or "__init__.py" in path.parts
                or not all(part not in ("..",".") for part in path.relative_to(stage).parts)
                for path in selected)):
        raise PermissionError("OBJECTIVE_INITIAL_FIXED_STAGE_INVENTORY")
    for directory in (node for node in nodes if node.is_dir()):
        meta=directory.lstat()
        if (meta.st_uid!=0 or meta.st_gid!=0 or
                stat.S_IMODE(meta.st_mode) & 0o022):
            raise PermissionError("OBJECTIVE_INITIAL_STAGE_SUBDIRECTORY")
    for file in selected:
        name=file.relative_to(stage).as_posix()
        if root_read(file,0o444,1_000_000)!=git("cat-file","blob",candidate+":"+name):
            raise PermissionError("OBJECTIVE_INITIAL_STAGE_BLOB_CHANGED")
    return stage/"tools/owner_objective_current_install.py"


def anchor_call(operation,*args,selection_policy=None):
    import subprocess
    if operation not in ("review","review-authority","review-action",
                         "review-initial-teams","preflight-initial-teams",
                         "preflight","authority-admission","maintenance-catalogue",
                         "production-admission","review-production","production-preflight"):
        raise PermissionError("OBJECTIVE_MAINTENANCE_ANCHOR_OPERATION")
    payload=None
    if selection_policy is not None:
        allowed = (
            operation == "review-action" and tuple(args[:2]) ==
                ("PUBLISH-EXACT-REGISTERED-JSON-SELECTION", "registered-json-selection-v1")
        ) or (
            operation == "review-production" and tuple(args[:2]) in PRODUCTION_PUBLICATIONS
        )
        if not allowed or not isinstance(selection_policy,dict):
            raise PermissionError("OBJECTIVE_TYPED_SELECTION_PAYLOAD")
        payload=json.dumps(selection_policy,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
        if not 0<len(payload)<=131072:raise PermissionError("OBJECTIVE_SELECTION_PAYLOAD_BOUND")
    argv=["/usr/bin/python3","-I","-B",str(ANCHOR_ENTRY),operation,*args]
    if operation in ("review-initial-teams","preflight-initial-teams"):
        # A schema-1 Root anchor cannot admit this first-trust action. The
        # signed V1 trusted worker may only *review* its separately sealed
        # candidate, never execute the uninstalled anchor or grant privileges.
        if operation=="review-initial-teams":
            if len(args)!=3 or any(re.fullmatch(r"[0-9a-f]{40}",v) is None for v in args):
                raise PermissionError("OBJECTIVE_INITIAL_EXACT_REVIEW_SOURCE")
            candidate,reviewed,rollback=args
            verified=verified_first_trust_review_stage(candidate)
            argv=["/usr/bin/python3","-I","-B",str(verified),
                  "--candidate",candidate,"--reviewed",reviewed,
                  "--review-initial-teams","--rollback",rollback]
        else:
            from tools.pmv4_teams_objective_store import RootObjectiveStore
            from tools.scoped_backport_release import digest
            if len(args)!=1 or re.fullmatch(r"[0-9a-f]{64}",args[0]) is None:
                raise PermissionError("OBJECTIVE_INITIAL_EXACT_PREFLIGHT_SCOPE")
            row=RootObjectiveStore().reviewed_offer("approval-infrastructure")
            if (not isinstance(row,dict) or
                    row["scope"].get("action")!="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR" or
                    row["scope"].get("scope_schema_id")!="initial-independent-anchor-admission-v1" or
                    digest(row["scope"])!=args[0]):
                raise PermissionError("OBJECTIVE_INITIAL_EXACT_ROOT_REVIEW")
            candidate,reviewed=(row["scope"][k] for k in ("source_sha","reviewed_sha"))
            if any(re.fullmatch(r"[0-9a-f]{40}",v) is None
                   for v in (candidate,reviewed)):
                raise PermissionError("OBJECTIVE_INITIAL_SOURCE_REF_CHANGED")
            verified=verified_first_trust_review_stage(candidate)
            argv=["/usr/bin/python3","-I","-B",str(verified),
                  "--candidate",candidate,"--reviewed",reviewed,
                  "--preflight-initial-teams","--scope",args[0]]
    result=subprocess.run(argv,cwd="/",capture_output=True,timeout=180,input=payload)
    if result.returncode!=0 or len(result.stdout)>196608:
        raise PermissionError("OBJECTIVE_MAINTENANCE_ANCHOR_DENIED")
    return json.loads(result.stdout)


def admitted_maintenance_pairs():
    """The independently verified Root closure owns this catalogue, not callers."""
    value=anchor_call("maintenance-catalogue")
    if (not isinstance(value,dict) or set(value)!={"schema_version","capability_name","capability_version","anchor_source_sha","actions"}
            or value["schema_version"]!="1.0" or value["capability_name"]!="release.approval.maintenance.refresh"
            or value["capability_version"]!="2.0.0" or not re.fullmatch(r"[0-9a-f]{40}",value["anchor_source_sha"])
            or not isinstance(value["actions"],list) or not 2<=len(value["actions"])<=12):
        raise PermissionError("OBJECTIVE_MAINTENANCE_CATALOGUE")
    pairs=set()
    for row in value["actions"]:
        if (not isinstance(row,dict) or set(row)!={"action_id","scope_schema_id","title"}
                or not isinstance(row["action_id"],str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{2,95}",row["action_id"])
                or not isinstance(row["scope_schema_id"],str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,95}",row["scope_schema_id"])
                or not isinstance(row["title"],str) or not 1<=len(row["title"])<=64):
            raise PermissionError("OBJECTIVE_MAINTENANCE_CATALOGUE_ACTION")
        pairs.add((row["action_id"],row["scope_schema_id"]))
    if len(pairs)!=len(value["actions"]) or not {
            ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE","native-approval-closure-v2"),
            ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY","authority-enrollment-v1")}<=pairs:
        raise PermissionError("OBJECTIVE_MAINTENANCE_CATALOGUE_CONTRACTS")
    return frozenset(pairs)


# Historical V1 first-trust no-effect proof. This is a readback of the
# existing signed, Root-owned scope, not a second execution/release route.
_INITIAL_FIRST_TRUST_OFFER = Path(
    "/etc/jason-owner-release/coordinated-readback/initial-independent-anchor-offer.json")
_INITIAL_FIRST_TRUST_LEDGER = Path(
    "/etc/jason-owner-release/native-objective-current-install-ledger")
_INITIAL_ROTATION_LEDGER = Path("/var/lib/jason-owner-release/root-anchor-rotation")



def _verified_later_root_rotation(changed, intent, terminal, signed_expires_at):
    """Only the sealed before-images of a verified, later Root rotation count.

    This is historical evidence, not authority to execute the expired claim.
    Its native intent was committed before any Root trust mutation.
    """
    try:
        scope = intent["scope"]
        source = "existing_owner_identity_and_native_source_verifier"
        owner = json.loads(root_read(CONFIG, 0o600))["owner_oid"]
        if (intent.get("owner_oid") != owner or
                intent.get("source") != source or
                intent.get("phase") != "intent_before_any_root_mutation" or
                intent.get("listener_before") != "active" or
                scope.get("action") != "ROTATE-EXACT-ROOT-ANCHOR-CLOSURE" or
                scope.get("effects") != "rotate-only-current-pinned-anchor-closure" or
                any(scope.get(key) is not False for key in (
                    "new_files_allowed", "standing_authority",
                    "breaker_mutations_allowed",
                    "production_application_mutations_allowed",
                    "new_capabilities_or_grants_allowed",
                    "automatic_retry_budget_reset_allowed"))):
            return False
        scope_sha = sha256(json.dumps(scope, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        if (intent.get("scope_sha256") != scope_sha or
                terminal.get("scope_sha256") != scope_sha or
                terminal.get("scope") != scope or
                terminal.get("status") != "verified" or
                datetime.fromisoformat(intent["authenticated_at"]) <
                    datetime.fromisoformat(signed_expires_at) or
                datetime.fromisoformat(terminal["at"]) <
                    datetime.fromisoformat(intent["authenticated_at"])):
            return False
        images, targets = intent["images"], scope["root_targets"]
        if (type(images) is not list or type(targets) is not list or
                len(images) != len(targets) or
                len(images) != len(changed) or not 1 <= len(changed) <= 16):
            return False
        actual_paths = set()
        for item, target in zip(images, targets):
            path = item["path"]
            if (path in actual_paths or path not in changed or
                    set(item) != {"path", "before", "after", "mode"} or
                    set(target) != {"path", "before_sha256", "after_sha256",
                                     "uid", "gid", "mode"} or
                    target["path"] != path or target["uid"] != 0 or
                    target["gid"] != 0 or
                    target["mode"] != item["mode"]):
                return False
            original_sha, current_sha, original_mode = changed[path]
            if item["mode"] != original_mode:
                return False
            before = base64.b64decode(item["before"], validate=True)
            after = base64.b64decode(item["after"], validate=True)
            if (sha256(before).hexdigest() != original_sha or
                    sha256(after).hexdigest() != current_sha or
                    sha256(before).hexdigest() != target["before_sha256"] or
                    sha256(after).hexdigest() != target["after_sha256"]):
                return False
            if root_read(Path(path), int(original_mode, 8),
                         maximum=16_000_000) != after:
                return False
            actual_paths.add(path)
        return actual_paths == set(changed)
    except (KeyError, TypeError, ValueError, OSError, binascii.Error):
        return False


def _later_rotation_preserves_original_before(changed, claim):
    """Fail closed unless one already-verified Root-owned transaction matches."""
    try:
        # The later maintenance must have been authenticated after the
        # original signed claim's expiry, not merely at some arbitrary time.
        enrolled = json.loads(root_read(
            PRIVATE / claim["approval_id"] / "enrollment.json", 0o600))
        signed_expires_at = enrolled["material"]["scope"]["expires_at"]
        meta = _INITIAL_ROTATION_LEDGER.lstat()
        if (_INITIAL_ROTATION_LEDGER.is_symlink() or
                not stat.S_ISDIR(meta.st_mode) or
                meta.st_uid != 0 or meta.st_gid != 0 or
                stat.S_IMODE(meta.st_mode) != 0o700):
            return False
        results = sorted(_INITIAL_ROTATION_LEDGER.glob("*.result.json"))
        if not 1 <= len(results) <= 32:
            return False
        matches = 0
        for result in results:
            identifier = result.name[:-len(".result.json")]
            if not _ID.fullmatch(identifier):
                return False
            raw = root_read(result, 0o400, maximum=65536)
            terminal = json.loads(raw)
            if terminal.get("status") != "verified":
                continue
            intent_path = _INITIAL_ROTATION_LEDGER / (identifier + ".intent.json")
            intent = json.loads(root_read(intent_path, 0o400,
                                          maximum=2_000_000))
            if (intent.get("scope_sha256") != identifier or
                    terminal.get("scope_sha256") != identifier):
                return False
            if _verified_later_root_rotation(changed, intent, terminal, signed_expires_at):
                matches += 1
        return matches == 1
    except (KeyError, TypeError, ValueError, OSError, binascii.Error):
        return False


def original_initial_no_effect(claim, offer):
    """Return True only for the original first-trust scope with no native effect."""
    args = offer["profile"]["steps"][0]["arguments"]
    signed_args = claim.get("step_material", {}).get("arguments", {})
    if (claim.get("step_index") != 0 or type(signed_args) is not dict
            or signed_args.get("native_profile_sha256") != offer["profile_sha256"]
            or {key: value for key, value in signed_args.items()
                if key != "native_profile_sha256"} != args):
        return False
    retained = json.loads(root_read(_INITIAL_FIRST_TRUST_OFFER, 0o444, maximum=16_000_000))
    scope = offer["scope"]
    digest = sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode()).hexdigest()
    if (retained.get("scope") != scope or retained.get("scope_sha256") != digest
            or args.get("scope_sha256") != digest
            or args.get("action_id") != "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
            or args.get("scope_schema_id") != "initial-independent-anchor-admission-v1"
            or args.get("candidate_sha") != retained.get("candidate_sha")
            or args.get("rollback_sha") != retained.get("rollback_sha")
            or args.get("manifest_sha256") != retained.get("manifest_sha256")):
        return False
    files = scope.get("files")
    directories = scope.get("directories")
    # The already signed initial V1 scope contained 28 retained files, 32
    # absent target files and three absent target directories. Fail closed
    # for any different scope instead of expanding this recovery authority.
    if (not isinstance(files, list) or len(files) != 60 or
            sum(row.get("before_sha256") is None for row in files) != 32 or
            not isinstance(directories, list) or len(directories) != 3 or
            len({row.get("path") for row in files}) != 60):
        return False
    if any(os.path.lexists(path) for path in (
            PRIVATE / "maintenance-handoff.json",
            *(_INITIAL_FIRST_TRUST_LEDGER / (digest + ext) for ext in
              (".intent.json", ".result.json", ".initial-ready.json")))):
        return False
    changed = {}
    for row in files:
        if set(row) != {"path", "uid", "mode", "before_sha256", "after_sha256"}:
            return False
        path = Path(row["path"])
        if (not path.is_absolute() or ".." in path.parts or
                row["uid"] != 0 or row["mode"] not in
                ("0o400", "0o444", "0o600", "0o644")):
            return False
        if row["before_sha256"] is None:
            if os.path.lexists(path):
                return False
        else:
            if not os.path.lexists(path) or path.resolve(strict=True) != path:
                return False
            current = sha256(root_read(path, int(row["mode"], 8),
                                       maximum=16_000_000)).hexdigest()
            if current != row["before_sha256"]:
                changed[str(path)] = (row["before_sha256"], current, row["mode"])
    for row in directories:
        if (set(row) != {"path", "uid", "mode"} or
                row["uid"] != 0 or row["mode"] != "0o755" or
                not Path(row["path"]).is_absolute() or
                os.path.lexists(row["path"])):
            return False
    return not changed or _later_rotation_preserves_original_before(changed, claim)


class ApprovalInfrastructureObjective:
    """The existing worker only reviews/claims; the fixed launcher executes.

    No file write to the trusted closure and no caller-selected root command
    is possible through this adapter.
    """
    def __init__(self,offer,config):
        from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
        from tools.scoped_backport_release import digest
        self.offer=offer
        self.profile=ReviewedNativeProfile(**{**offer["profile"],"steps":tuple(offer["profile"]["steps"])})
        if (self.profile.sha256!=offer["profile_sha256"] or
                self.profile.component_id!="approval-infrastructure" or
                self.profile.policy_digest!=config["policy_digest"] or
                self.profile.steps[0]["arguments"]["scope_sha256"]!=digest(offer["scope"])):
            raise PermissionError("OBJECTIVE_MAINTENANCE_OFFER_CHANGED")
        version=config.get("maintenance_contract_version","1.0.0")
        if (len(self.profile.steps)!=1 or self.profile.steps[0]["capability_name"]!=CURRENT_CONTRACTS["approval-infrastructure"][0]
                or self.profile.steps[0]["capability_version"]!=version):
            raise PermissionError("OBJECTIVE_MAINTENANCE_EXACT_CONTRACT")
        args=self.profile.steps[0]["arguments"]
        self._initial_teams_first_root=False
        if version=="1.0.0":
            pair=(args.get("action_id"),args.get("scope_schema_id"))
            first=(pair==("ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                          "initial-independent-anchor-admission-v1")
                   and offer["scope"].get("action")==pair[0]
                   and offer["scope"].get("scope_schema_id")==pair[1]
                   and set(args)=={
                       "component_id","candidate_sha","rollback_sha",
                       "scope_sha256","manifest_sha256",
                       "action_id","scope_schema_id"})
            if first:
                # The separately reviewed source adds only ONE fixed,
                # original signed Teams first-trust Root action. Installed
                # schema1 without this independently pinned source cannot
                # register or execute it, and the original Root fixed
                # installer independently re-verifies source and claim.
                self._initial_teams_first_root=True
            elif offer["scope"].get("action")!="REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE" or any(
                    key in args for key in ("action_id","scope_schema_id")):
                raise PermissionError("OBJECTIVE_V1_CLOSURE_ONLY")
        elif (args.get("action_id"),args.get("scope_schema_id")) not in admitted_maintenance_pairs() or (
                args["action_id"]!=offer["scope"].get("action") or
                args["scope_schema_id"]!=offer["scope"].get("scope_schema_id")):
            raise PermissionError("OBJECTIVE_V2_EXACT_TYPED_ACTION")
        publication=(args.get("action_id"),args.get("scope_schema_id"))==(
            "PUBLISH-EXACT-REGISTERED-JSON-SELECTION","registered-json-selection-v1")
        if publication:
            raw=json.dumps(offer["scope"].get("selection_policy"),sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
            from hashlib import sha256
            if (not isinstance(offer["scope"].get("selection_policy"),dict) or len(raw)>131072
                    or args.get("selection_policy_sha256")!=sha256(raw).hexdigest()):
                raise PermissionError("OBJECTIVE_PUBLICATION_EXACT_POLICY")
        elif "selection_policy_sha256" in args or "selection_policy" in offer["scope"]:
            raise PermissionError("OBJECTIVE_SELECTION_BINDING_ONLY_PUBLICATION")

    def preflight(self,*,step_index,after_attempt):
        if step_index!=0:
            return False
        if after_attempt:
            # The independent anchor owns recovery. Do not demand the old
            # bytes after a retained native effect crossed the write boundary.
            return True
        operation=("preflight-initial-teams" if self._initial_teams_first_root
                   else "preflight")
        return anchor_call(operation,self.profile.steps[0]["arguments"]["scope_sha256"])=={"ready":True}

    def execute(self,claim,*,reauthorize):
        from tools.scoped_backport_coordinated import teams_reference
        args=self.profile.steps[0]["arguments"]
        ref=teams_reference(reauthorize(),capability=self.profile.steps[0]["capability_name"],
                            version=self.profile.steps[0]["capability_version"],arguments=args)
        if ref["claim_id"]!=claim["claim_id"]:
            raise PermissionError("OBJECTIVE_MAINTENANCE_CLAIM_CHANGED")
        if self._initial_teams_first_root:
            # The signed Teams decision and exact immutable native claim are
            # retained by the ORIGINAL Root store above. No ordinary V1
            # maintenance handoff may be created for first trust: the pinned
            # V1 anchor only accepts refresh scopes, and its automatic
            # consumer would otherwise fail/retry on this unrelated action.
            # The independently authenticated, one-use Root bootstrap alone
            # writes the exact first-trust handoff under its own lock after
            # rechecking the original signed claim and current before-state.
            raise PermissionError("OBJECTIVE_INITIAL_SIGNED_TEAMS_ROOT_PENDING")
        handoff=PRIVATE/"maintenance-handoff.json"
        body={"scope_sha256":args["scope_sha256"],"reference":ref}
        # Immutable, exact handoff in the existing private Root store. The
        # stable launcher reads it only after this worker has exited.
        fd=open_directory_no_links(PRIVATE)
        try:
            try:put_at(fd,handoff.name,json.dumps(body,sort_keys=True,separators=(",",":")).encode(),0o400)
            except FileExistsError:
                if json.loads(root_read(handoff,0o400))!=body:
                    raise PermissionError("OBJECTIVE_MAINTENANCE_OTHER_HANDOFF")
        finally:os.close(fd)
        raise PermissionError("OBJECTIVE_MAINTENANCE_HANDOFF_PENDING")

    def prove_unattempted(self,claim):
        # A claim alone is not a native write. A handoff or native intent
        # belongs exclusively to the stable consumer, including recovery.
        if self._initial_teams_first_root:
            return original_initial_no_effect(claim, self.offer)
        return anchor_call("preflight",
                           self.profile.steps[0]["arguments"]["scope_sha256"])=={"ready":True}

    def readback(self,claim):
        path=PRIVATE/claim["approval_id"]/("outcome-"+str(claim["step_index"])+".json")
        result=json.loads(root_read(path,0o600))
        if (result.get("status")!="verified" or result.get("claim_id")!=claim["claim_id"]
                or result.get("scope_sha256")!=self.profile.steps[0]["arguments"]["scope_sha256"]):
            raise PermissionError("OBJECTIVE_MAINTENANCE_READBACK_PENDING")
        return result


PRODUCTION_ACTION_SCOPES = {
    "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER": "ticket-core-policy-consumer-release-v1",
    "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS": "json-registry-consumer-alignment-v1",
    "PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION": "external-ticket-json-selection-v1",
    "PUBLISH-EXACT-ROOT-JSON-POLICY": "root-json-policy-publication-v1",
    "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW":
        "bounded-engineering-activation-v1",
    "RESTORE-EXACT-ROOT-BREAKER-RECOVERY-TIMER":
        "root-breaker-recovery-timer-release-v1",
    "INSTALL-EXACT-SHAREPOINT-READER":
        "sharepoint-reader-native-release-v1",
}
PRODUCTION_PUBLICATION = (
    "PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION", "external-ticket-json-selection-v1")
ROOT_JSON_PUBLICATION = ("PUBLISH-EXACT-ROOT-JSON-POLICY", "root-json-policy-publication-v1")
PRODUCTION_PUBLICATIONS = frozenset({PRODUCTION_PUBLICATION, ROOT_JSON_PUBLICATION})


class TicketCoreProductionObjective(ApprovalInfrastructureObjective):
    """Original-claim handoff for one exactly admitted production profile."""

    def __init__(self, offer, config):
        from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
        from tools.scoped_backport_release import digest
        self.offer = offer
        self.profile = ReviewedNativeProfile(**{**offer["profile"], "steps": tuple(offer["profile"]["steps"])})
        pair = (offer["scope"].get("action"), offer["scope"].get("scope_schema_id"))
        if (not isinstance(pair[0], str) or PRODUCTION_ACTION_SCOPES.get(pair[0]) != pair[1]
                or config.get("production_release_contract_version") != "2.0.0"
                or self.profile.component_id != "coordinated-release"
                or self.profile.policy_digest != config["policy_digest"]
                or self.profile.sha256 != offer["profile_sha256"] or len(self.profile.steps) != 1):
            raise PermissionError("OBJECTIVE_EXACT_PRODUCTION_V2_OFFER")
        expected = {"action_id": pair[0], "scope_schema_id": pair[1],
                    "capability_name": "release.production.native.promote", "capability_version": "2.0.0"}
        admission_args = () if pair[0] == "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER" else pair
        if anchor_call("production-admission", *admission_args) != expected:
            raise PermissionError("OBJECTIVE_INDEPENDENT_PRODUCTION_ACTION_REQUIRED")
        step = self.profile.steps[0]
        args = step["arguments"]
        fields = {"component_id", "candidate_sha", "rollback_sha", "scope_sha256",
                  "manifest_sha256", "action_id", "scope_schema_id"}
        if pair in PRODUCTION_PUBLICATIONS:
            fields.add("selection_policy_sha256")
        if (step["capability_name"] != expected["capability_name"]
                or step["capability_version"] != expected["capability_version"]
                or not isinstance(args, dict) or set(args) != fields
                or not all(isinstance(value, str) for value in args.values())
                or args["component_id"] != "coordinated-release"
                or (args["action_id"], args["scope_schema_id"]) != pair
                or any(re.fullmatch(r"[0-9a-f]{40}", args[key]) is None
                       for key in ("candidate_sha", "rollback_sha"))
                or (pair[0] == "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER"
                    and args["candidate_sha"] == args["rollback_sha"])
                or args["scope_sha256"] != digest(offer["scope"])
                or args["manifest_sha256"] != args["scope_sha256"]
                or (pair in PRODUCTION_PUBLICATIONS and
                    (re.fullmatch(r"[0-9a-f]{64}", args["selection_policy_sha256"]) is None
                     or args["selection_policy_sha256"] != offer["scope"].get("selection_policy_sha256")))):
            raise PermissionError("OBJECTIVE_EXACT_PRODUCTION_ACTION")

    def preflight(self, *, step_index, after_attempt):
        return step_index == 0 and (after_attempt or anchor_call("production-preflight",
            self.profile.steps[0]["arguments"]["scope_sha256"]) == {"ready": True})

    def prove_unattempted(self, claim):
        return anchor_call("production-preflight", self.profile.steps[0]["arguments"]["scope_sha256"]) == {"ready": True}


@dataclass(frozen=True)
class NativeOperationBinding:
    """Internal installed binding. Neither a spool request nor config names a callable.

    The typed handler owns live manifest/rollback/host preflight, exact mutation
    and independent readback. It must call reauthorize inside its native
    transaction before mutation. Only the trusted installed composition creates
    these bindings from reviewed native manifests.
    """
    profile: object
    handler: object


class RegisteredNativeOperations:
    def __init__(self, bindings, *, allow_empty=False):
        from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
        if (not isinstance(bindings, tuple) or not (0 if allow_empty else 1) <= len(bindings) <= 32
                or any(not isinstance(b, NativeOperationBinding)
                    or not isinstance(b.profile, ReviewedNativeProfile)
                    or not all(callable(getattr(b.handler, method, None))
                        for method in ("preflight", "execute", "readback"))
                    for b in bindings)):
            raise PermissionError("OBJECTIVE_TYPED_NATIVE_REGISTRATION_REQUIRED")
        digests = {b.profile.sha256 for b in bindings}
        if len(digests) != len(bindings):
            raise PermissionError("OBJECTIVE_DUPLICATE_NATIVE_PROFILE")
        self.bindings = bindings

    @property
    def profiles(self):
        return tuple(binding.profile for binding in self.bindings)

    def select(self, enrollment, ports):
        from tools.pmv4_teams_objective_admission import resolve_registered_profile
        if ports.get("registered_profiles") != self.profiles:
            raise PermissionError("OBJECTIVE_NATIVE_PROFILE_REGISTRY_CHANGED")
        profile = resolve_registered_profile(enrollment["material"]["requests"],
            profiles=self.profiles, policy_digest=ports["policy_digest"],
            allowed_components=ports["allowed_components"])
        return next(binding.handler for binding in self.bindings
                    if binding.profile.sha256 == profile.sha256)


def process(message: dict, config: dict, context) -> dict:
    store, actions, ports, native, canonical = context
    registered = isinstance(actions, RegisteredNativeOperations)
    profiles = actions.profiles if registered else None
    if ports.get("registered_profiles") != profiles:
        raise PermissionError("OBJECTIVE_NATIVE_PROFILE_REGISTRY_CHANGED")
    registry_args = ({"registered_profiles": profiles} if registered else {})
    def selected(enrollment):
        return actions.select(enrollment, ports) if registered else actions
    op = message.get("operation")
    activation = json.loads(root_read(Path(config["activation_path"])))
    if (op != "status" and (activation.get("ready") is not True
            or activation.get("source_sha") != config["source_sha"])):
        raise PermissionError("OBJECTIVE_INSTALLATION_ACCEPTANCE_PENDING")
    if op in ("readback", "status", "execute", "review", "receipt", "prepare"):
        observation = message.get("observation_id")
        if not isinstance(observation, str) or not re.fullmatch(r"[0-9a-f]{32}", observation):
            raise PermissionError("OBJECTIVE_READBACK_OBSERVATION_ID")
        message = {k: v for k, v in message.items() if k != "observation_id"}
    if message.get("schema_version") != "1.0":
        raise PermissionError("OBJECTIVE_REQUEST_SCHEMA")
    now = datetime.now(timezone.utc)
    prepare_fields={"schema_version", "operation", "component_id", "candidate_sha", "reviewed_sha", "rollback_sha"}
    prepare_selectors={"action_id","scope_schema_id"}
    if op == "prepare" and set(message) in (prepare_fields,prepare_fields|prepare_selectors,
            prepare_fields|prepare_selectors|{"selection_policy"}) and registered:
        if "selection_policy" in message and not (
                message["component_id"] == "approval-infrastructure"
                or (message["component_id"] == "coordinated-release" and
                    (message.get("action_id"), message.get("scope_schema_id")) in PRODUCTION_PUBLICATIONS)):
            raise PermissionError("OBJECTIVE_PREPARE_SELECTION_COMPONENT")
        if message["component_id"] in dict(registered_release_components(config)):
            return prepare_registered_release(config, message, store=store, ports=ports, now=now)
        if message["component_id"] == "approval-infrastructure":
            if ("approval-infrastructure" not in config["operations"]
                    or ports["current_owner_identity"](config["tenant_id"],config["owner_oid"])
                        != config["owner_identity_id"]):
                raise PermissionError("OBJECTIVE_MAINTENANCE_NOT_REGISTERED")
            version=config.get("maintenance_contract_version","1.0.0")
            pair=(message.get("action_id"),message.get("scope_schema_id"))
            publication=pair==("PUBLISH-EXACT-REGISTERED-JSON-SELECTION","registered-json-selection-v1")
            if (publication and (version!="2.0.0" or not isinstance(message.get("selection_policy"),dict))) or (
                    not publication and "selection_policy" in message):
                raise PermissionError("OBJECTIVE_PREPARE_EXACT_SELECTION_PAYLOAD")
            operation="review"
            if set(message)&prepare_selectors:
                if version=="1.0.0" and pair==(
                        "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                        "initial-independent-anchor-admission-v1"):
                    # Only this fixed original signed Teams first trust can
                    # be reviewed under V1. The independent Root-only
                    # preflight still controls acceptance of the actual card.
                    operation="review-initial-teams"
                elif version=="2.0.0" and pair in admitted_maintenance_pairs():
                    operation="review-action"
                else:
                    raise PermissionError("OBJECTIVE_PREPARE_EXPLICIT_TYPED_ACTION_REQUIRED")
            selector=pair if operation=="review-action" else ()
            extra={"selection_policy":message["selection_policy"]} if publication else {}
            row=anchor_call(operation,*selector,message["candidate_sha"],message["reviewed_sha"],message["rollback_sha"],**extra)
            from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
            profile=ReviewedNativeProfile(**{**row["profile"],"steps":tuple(row["profile"]["steps"])})
            if (profile.sha256!=row["profile_sha256"] or profile.policy_digest!=ports["policy_digest"]
                    or profile.component_id!="approval-infrastructure"):
                raise PermissionError("OBJECTIVE_MAINTENANCE_PROFILE")
            ApprovalInfrastructureObjective(row,config)
            expected_pair=pair if set(message)&prepare_selectors else (
                ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE","native-approval-closure-v2") if version=="2.0.0" else (None,None))
            actual_args=profile.steps[0]["arguments"]
            if (actual_args.get("action_id"),actual_args.get("scope_schema_id"))!=expected_pair:
                raise PermissionError("OBJECTIVE_PREPARE_SELECTED_ACTION_CHANGED")
            if publication:
                from hashlib import sha256
                raw=json.dumps(message["selection_policy"],sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
                if actual_args.get("selection_policy_sha256")!=sha256(raw).hexdigest():
                    raise PermissionError("OBJECTIVE_PREPARE_SELECTION_CHANGED")
            retained=store.retain_reviewed_offer(scope=row["scope"],profile=profile,at=now)
            return {"profile":retained["profile"],"profile_sha256":retained["profile_sha256"],
                    "expected_steps":list(profile.expected_steps())}
        if message["component_id"] == "coordinated-release":
            pair = (message.get("action_id"), message.get("scope_schema_id"))
            publication = pair in PRODUCTION_PUBLICATIONS
            expected_fields = prepare_fields | prepare_selectors | ({"selection_policy"} if publication else set())
            if (set(message) != expected_fields
                    or config.get("production_release_contract_version") != "2.0.0"
                    or "coordinated-release" not in config.get("operations", [])
                    or not isinstance(pair[0], str) or PRODUCTION_ACTION_SCOPES.get(pair[0]) != pair[1]
                    or (publication and not isinstance(message.get("selection_policy"), dict))
                    or ports["current_owner_identity"](config["tenant_id"], config["owner_oid"]) != config["owner_identity_id"]):
                raise PermissionError("OBJECTIVE_EXPLICIT_PRODUCTION_V2_REVIEW_REQUIRED")
            selectors = () if pair[0] == "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER" else pair
            extra = {"selection_policy": message["selection_policy"]} if publication else {}
            row = anchor_call("review-production", *selectors,
                message["candidate_sha"], message["reviewed_sha"], message["rollback_sha"], **extra)
            action = TicketCoreProductionObjective(row, config)
            args = action.profile.steps[0]["arguments"]
            if (args["candidate_sha"] != message["candidate_sha"]
                    or args["rollback_sha"] != message["rollback_sha"]
                    or (args["action_id"], args["scope_schema_id"]) != pair):
                raise PermissionError("OBJECTIVE_PRODUCTION_ARTIFACT_CHANGED")
            if publication:
                from hashlib import sha256
                raw = json.dumps(message["selection_policy"], sort_keys=True, separators=(",", ":"),
                                 ensure_ascii=False, allow_nan=False).encode()
                if args["selection_policy_sha256"] != sha256(raw).hexdigest():
                    raise PermissionError("OBJECTIVE_PRODUCTION_SELECTION_CHANGED")
            retained = store.retain_reviewed_offer(scope=row["scope"], profile=action.profile, at=now)
            return {"profile": retained["profile"], "profile_sha256": retained["profile_sha256"],
                    "expected_steps": list(action.profile.expected_steps())}
        # Staging a typed, independently reviewed offer is non-mutating with
        # respect to application/authority policy. No request selects code,
        # file paths, grants, scope bytes or an approval decision.
        controller_version = config.get("controller_contract_version", "1.0.0")
        helper = controller_version == "1.0.0" and (
            message.get("action_id"), message.get("scope_schema_id")) == (
            "UPGRADE-COORDINATED-DEPLOY-HELPER", "coordinated-deploy-helper-v1")
        exact_v2 = (message.get("action_id"), message.get("scope_schema_id")) == (
            "ENABLE-EXACT-LORI-FINANCE-NATIVE-RELEASE-PROFILE",
            "finance-lori-controller-source-extension-v1")
        if ((set(message)&prepare_selectors != prepare_selectors
             if controller_version == "2.0.0"
             else bool(set(message)&prepare_selectors) and not helper)
                or (controller_version == "2.0.0" and not exact_v2)
                or message["component_id"] != "coordinated-controller"
                or config.get("controller_reviewed_offers") is not True
                or "coordinated-controller" not in config.get("operations", [])
                or ports["current_owner_identity"](config["tenant_id"], config["owner_oid"]) !=
                   config["owner_identity_id"]):
            raise PermissionError("OBJECTIVE_PREPARE_NOT_REGISTERED")
        from tools.pmv4_objective_controller_upgrade import prepare_reviewed_scope
        options = ({"contract_version": controller_version}
                   if controller_version == "2.0.0" else {})
        if helper:
            options["helper"] = True
        scope, profile = prepare_reviewed_scope(installer_sha=config["source_sha"],
            candidate_sha=message["candidate_sha"], reviewed_sha=message["reviewed_sha"],
            rollback_sha=message["rollback_sha"], policy_digest=ports["policy_digest"],
            **options)
        row = store.retain_reviewed_offer(scope=scope, profile=profile, at=now)
        return {"profile": row["profile"], "profile_sha256": row["profile_sha256"],
                "expected_steps": list(profile.expected_steps())}
    if op == "review" and set(message) == {"schema_version", "operation", "component_id"} and registered:
        matches = [b for b in actions.bindings if b.profile.component_id == message["component_id"]]
        if (len(matches) != 1
                or ports["current_owner_identity"](config["tenant_id"], config["owner_oid"]) != config["owner_identity_id"]
                or matches[0].handler.preflight(step_index=0, after_attempt=False) is not True):
            raise PermissionError("OBJECTIVE_CURRENT_PROFILE_UNAVAILABLE")
        profile = matches[0].profile
        return {"profile": profile.material(), "profile_sha256": profile.sha256,
                "expected_steps": list(profile.expected_steps())}
    approval_id = message.get("approval_id")
    if op == "stage" and set(message) == {"schema_version", "operation", "approval_id", "material"}:
        # Every Root argument must equal the separately prepared native manifest;
        # a valid-looking arbitrary hash or caller projection cannot stage a card.
        def preflight(candidate):
            if registered:
                handler = selected(candidate)
                return handler.preflight(step_index=0, after_attempt=False)
            steps = candidate["material"]["requests"]
            if ([step.get("capability_name") for step in steps] != [
                    "release.documentation.publisher.restore", "release.documentation.publisher.verify"]):
                return False
            for step in steps:
                if step["arguments"] != actions.manifest["step_arguments"]:
                    return False
            return actions.preflight()
        staged = store.stage(approval_id=approval_id, material=message["material"], at=now,
            policy_digest=ports["policy_digest"], allowed_components=ports["allowed_components"],
            allowed_requesters=frozenset({config["requester_identity_id"]}),
            native_preflight=preflight, **registry_args)
        return {k: staged[k] for k in ("approval_id", "plan_fingerprint", "card_instance_challenge")}
    if op == "deliver" and set(message) == {"schema_version", "operation", "approval_id"}:
        from tools.owner_objective_teams_delivery import send
        if registered:
            enrolled = store._read(store._plan(approval_id) / "enrollment.json")
            handler = selected(enrolled)
            owner = ports["current_owner_identity"](config["tenant_id"], config["owner_oid"])
            ready = handler.preflight(step_index=0, after_attempt=False)
        else:
            owner = active_owner(config, config["tenant_id"], config["owner_oid"])
            ready = actions.preflight()
        if owner != config["owner_identity_id"] or ready is not True:
            raise PermissionError("OBJECTIVE_DELIVERY_LIVE_PREFLIGHT")
        def deliver(enrolled):
            if registered:
                return send(enrolled, config, native, registered_profiles=profiles,
                    policy_digest=ports["policy_digest"], allowed_components=ports["allowed_components"])
            return send(enrolled, config, native)
        provider_id = store.deliver(approval_id=approval_id, at=now,
            policy_digest=ports["policy_digest"], allowed_components=ports["allowed_components"],
            native_delivery=deliver, **registry_args)
        return {"approval_id": approval_id, "provider_message_id": provider_id}
    if op == "delivery" and set(message) == {"schema_version", "operation", "approval_id", "provider_message_id"}:
        try:
            enrolled = store._enrollment(store._plan(approval_id))
        except FileNotFoundError as exc:
            raise PermissionError("OBJECTIVE_ROOT_DELIVERY_NOT_CONFIRMED") from exc
        if (not isinstance(enrolled["provider_message_id"], str)
                or not enrolled["provider_message_id"]
                or enrolled["provider_message_id"] != message["provider_message_id"]):
            raise PermissionError("OBJECTIVE_ROOT_DELIVERY_NOT_CONFIRMED")
        return {"approval_id": approval_id, "delivery_recorded": True}
    if op == "admit" and set(message) == {"schema_version", "operation", "approval_id", "signed_envelope"}:
        return store.admit(approval_id=approval_id, signed_envelope=message["signed_envelope"],
                           at=now, verify_ports=ports)
    if op == "receipt" and registered and set(message) == {
            "schema_version", "operation", "approval_id", "step_index", "signed_envelope"}:
        index = message["step_index"]
        claim, outcome = store.historical_native_claim(approval_id=approval_id, step_index=index,
            signed_envelope=message["signed_envelope"], authenticator=ports["authenticator"],
            allowed_machine_identities=ports["allowed_machine_identities"])
        if outcome is not None:
            return outcome
        # Only an already existing native claim can reach this read-only port.
        # Its handler cannot execute or reauthorize a mutation.
        handler = selected(store._enrollment(store._plan(approval_id)))
        prove = getattr(handler, "prove_unattempted", None)
        if callable(prove):
            expired = store.complete_expired_unattempted(approval_id=approval_id,
                step_index=index,at=now,native_proof=prove)
            if expired is not None:
                return expired
        return store.complete_from_native_readback(approval_id=approval_id,
            step_index=index,native_readback=handler.readback)
    if op in ("execute", "readback") and set(message) == {
            "schema_version", "operation", "approval_id", "step_index", "signed_envelope"}:
        index = message["step_index"]
        if type(index) is not int or not 0 <= index < 12:
            raise PermissionError("OBJECTIVE_ROOT_STEP_INDEX")
        existing_claim = store._plan(approval_id) / ("claim-" + str(index) + ".json")
        after_attempt = existing_claim.exists()
        after_restore = index > 0 or after_attempt
        handler = selected(store._enrollment(store._plan(approval_id))) if registered else actions
        def preflight(enrolled, step):
            if registered:
                return (selected(enrolled) is handler and
                        handler.preflight(step_index=index, after_attempt=after_attempt))
            return (step["arguments"] == actions.manifest["step_arguments"]
                    and actions.preflight(after_restore=after_restore))
        # A Root claim reserves an exact signed step, but is not itself
        # evidence of a native mutation. Only a registered handler that can
        # independently prove absence of its write-ahead intent AND the
        # original live state may resume a first, unattempted transaction.
        prove = getattr(handler, "prove_unattempted", None) if registered else None
        recoverable = after_attempt and callable(prove)
        claim = store.claim(approval_id=approval_id, step_index=index,
            signed_envelope=message["signed_envelope"], at=now, verify_ports=ports,
            native_preflight=preflight,
            readback_only=op == "readback" or recoverable)
        if recoverable and not claim["already_verified"]:
            unattempted = prove(claim) is True
            if op == "readback" and unattempted:
                # Preserve the original claim and signed decision. This is
                # the existing canonical continuation's first-attempt signal,
                # not an execution receipt or a new grant.
                raise NativeFirstAttemptNotStarted()
            if op == "execute" and not unattempted:
                raise PermissionError("OBJECTIVE_INDETERMINATE_NATIVE_CLAIM_REQUIRES_READBACK")
        if op == "execute" and not claim["already_verified"]:
            if registered:
                reauthorized = False
                def reauthorize():
                    nonlocal reauthorized
                    # Read the original signed decision, exact stored claim and
                    # live authority again while the typed native host holds
                    # its independent mutation lock. Never mint another vote.
                    current = store.claim(approval_id=approval_id, step_index=index,
                        signed_envelope=message["signed_envelope"], at=datetime.now(timezone.utc),
                        verify_ports=ports, native_preflight=preflight, readback_only=True)
                    if (current["claim_id"] != claim["claim_id"]
                            or current["already_verified"] is True):
                        raise PermissionError("OBJECTIVE_NATIVE_CLAIM_CHANGED")
                    reauthorized = True
                    return current
                handler.execute(claim, reauthorize=reauthorize)
                if not reauthorized:
                    raise PermissionError("OBJECTIVE_NATIVE_TRANSACTION_AUTHORIZATION_REQUIRED")
            else:
                actions.execute(claim)
        return store.complete_from_native_readback(
            approval_id=approval_id, step_index=index, native_readback=handler.readback)
    if op == "status" and set(message) == {"schema_version", "operation", "approval_id"}:
        return store.status(approval_id=approval_id)
    raise PermissionError("OBJECTIVE_UNREGISTERED_ROOT_OPERATION")


def once(*, verify_only=False):
    if os.geteuid() != 0 or sys.flags.isolated != 1 or Path(__file__).resolve() != ENTRY:
        raise PermissionError("OBJECTIVE_ISOLATED_INSTALLED_ROOT_REQUIRED")
    config = json.loads(root_read(CONFIG, 0o600))
    if config.get("schema_version") not in ("1.0", "2.0") or config.get("enabled") is not True:
        raise PermissionError("OBJECTIVE_ROOT_POLICY_NOT_ACTIVE")
    # Imports are allowed only from this separately reviewed Root-owned bundle.
    sys.path.insert(0, str(TRUSTED))
    if config["schema_version"] == "2.0":
        # Current native modules must load from their own independently
        # installed root closure, never from an operator checkout or copy.
        for path in (TRUSTED, TRUSTED / "tools", *TRUSTED.parents,
                     NATIVE_INSTALL, NATIVE_INSTALL / "tools", *NATIVE_INSTALL.parents):
            meta = path.lstat()
            if path.is_symlink() or meta.st_uid != 0 or meta.st_mode & 0o022 or not stat.S_ISDIR(meta.st_mode):
                raise PermissionError("OBJECTIVE_CURRENT_NATIVE_CUSTODY")
        # Resolve the native regular kernel package before any optional shared
        # selector import; a worker-only namespace must not shadow its signer.
        sys.path.insert(0, str(NATIVE_INSTALL))
        current_registration(config)
    if verify_only:
        if config["schema_version"] != "2.0":
            raise PermissionError("OBJECTIVE_CURRENT_VERIFICATION_REQUIRED")
        context = runtime(config, recover_interrupted=False)
        if context[2]["current_owner_identity"](config["tenant_id"], config["owner_oid"]) != config["owner_identity_id"]:
            raise PermissionError("OBJECTIVE_CURRENT_OWNER_INACTIVE")
        print(json.dumps({"status":"native_approval_worker_verified",
                          "source_sha":config["source_sha"],"policy_digest":config["policy_digest"]}))
        return
    context = runtime(config)
    if config["schema_version"] == "2.0":
        drain_one(config, context, spool=CURRENT_SPOOL,
                  results_directory=CURRENT_RESULTS, processed_directory=CURRENT_PROCESSED)
    else:
        drain_one(config, context)


def read_at(directory_fd, name, *, uid, mode, maximum):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != uid or meta.st_gid != uid
                or meta.st_nlink != 1 or stat.S_IMODE(meta.st_mode) != mode
                or not 0 < meta.st_size <= maximum):
            raise PermissionError("OBJECTIVE_SPOOL_FILE_IDENTITY")
        raw = stream.read(maximum + 1)
    if len(raw) != meta.st_size:
        raise PermissionError("OBJECTIVE_SPOOL_FILE_CHANGED")
    return raw


def open_directory_no_links(path):
    """Anchor input traversal; an operator-owned ancestor cannot redirect Root."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise PermissionError("OBJECTIVE_ROOT_DIRECTORY_PATH")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in path.parts[1:]:
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def drain_one(config, context, *, spool=SPOOL, private=PRIVATE,
              request_uid=1000, result_uid=0, results_directory=None,
              processed_directory=None, receipt=None):
    """Drain a bounded queue snapshot through existing validation and audit.

    The native first-trust transaction may select only an already signed
    claim's exact read-only receipt. That internal selector processes only
    one matching packet; it is never accepted from a spool message or CLI.
    """
    import fcntl
    dispatch = process
    if receipt is not None:
        # A separately sealed first-trust host may use this exact queue after-
        # image before installation. Approval authority remains the ORIGINAL
        # canonical worker pinned by its fixed bootstrap, never this alias.
        from tools import owner_objective_root_worker as original_worker
        dispatch = original_worker.process
        if (type(receipt) is not dict or set(receipt) != {
                "approval_id", "step_index", "signed_envelope"}
                or not isinstance(receipt["approval_id"], str)
                or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", receipt["approval_id"])
                or type(receipt["step_index"]) is not int
                or not 0 <= receipt["step_index"] < 12
                or type(receipt["signed_envelope"]) is not dict):
            raise PermissionError("OBJECTIVE_EXACT_RECEIPT_SELECTOR")
        context[0].historical_native_claim(**receipt,
            authenticator=context[2]["authenticator"],
            allowed_machine_identities=context[2]["allowed_machine_identities"])
    lock = os.open(private / "worker.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        meta = os.fstat(lock)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1
                or meta.st_uid != result_uid or stat.S_IMODE(meta.st_mode) != 0o600):
            raise PermissionError("OBJECTIVE_WORKER_LOCK_IDENTITY")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        handles = {}
        try:
            for name, uid, mode in (("requests", request_uid, 0o700), ("results", result_uid, 0o755),
                                    ("processed", result_uid, 0o700)):
                location = (results_directory if name == "results" else
                            processed_directory if name == "processed" else None)
                fd = open_directory_no_links(location or spool / name)
                meta = os.fstat(fd)
                if meta.st_uid != uid or meta.st_gid != uid or stat.S_IMODE(meta.st_mode) != mode:
                    os.close(fd)
                    raise PermissionError("OBJECTIVE_ROOT_SPOOL_DIRECTORY_IDENTITY")
                handles[name] = fd
            requests, results, processed = (handles[n] for n in ("requests", "results", "processed"))
            files = sorted(os.listdir(requests))
            if len(files) > 128:
                raise PermissionError("OBJECTIVE_ROOT_QUEUE_OVER_LIMIT")
            processed_any = False
            for name in files:
                identifier = name.removesuffix(".json")
                if name != identifier + ".json" or not _ID.fullmatch(identifier):
                    raise PermissionError("OBJECTIVE_ROOT_REQUEST_ID")
                raw = read_at(requests, name, uid=request_uid, mode=0o600, maximum=196608)
                if sha256(raw).hexdigest() != identifier:
                    raise PermissionError("OBJECTIVE_ROOT_REQUEST_CHANGED")
                if receipt is not None:
                    try:
                        selected = json.loads(raw)
                    except (ValueError, UnicodeError):
                        continue
                    if (type(selected) is not dict or set(selected) != {
                            "schema_version", "operation", "approval_id",
                            "step_index", "signed_envelope", "observation_id"}
                            or selected.get("schema_version") != "1.0"
                            or selected.get("operation") != "receipt"
                            or any(selected.get(key) != value for key, value in receipt.items())
                            or type(selected.get("step_index")) is not int
                            or not isinstance(selected.get("observation_id"), str)
                            or not re.fullmatch(r"[0-9a-f]{32}", selected["observation_id"])):
                        continue
                try:
                    prior = json.loads(read_at(results, name, uid=result_uid, mode=0o444, maximum=196608))
                except FileNotFoundError:
                    prior = None
                if prior is not None:
                    if (not isinstance(prior, dict) or prior.get("request_id") != identifier
                            or prior.get("status") not in ("succeeded", "denied")):
                        raise PermissionError("OBJECTIVE_ROOT_PRIOR_RESULT_IDENTITY")
                else:
                    message = None
                    try:
                        message = json.loads(raw)
                        if not isinstance(message, dict):
                            raise PermissionError("OBJECTIVE_REQUEST_OBJECT_REQUIRED")
                        result = dispatch(message, config, context)
                        record = {"request_id": identifier, "status": "succeeded", "result": result}
                    except Exception as exc:
                        raw_reason = str(exc).split(":", 1)[0]
                        reason = (raw_reason if re.fullmatch(r"[A-Z][A-Z0-9_]{2,120}", raw_reason)
                                  else type(exc).__name__)
                        claimed = False
                        if (isinstance(message, dict) and message.get("operation") in ("execute", "readback", "receipt")
                                and type(message.get("step_index")) is int
                                and 0 <= message["step_index"] < 12):
                            try:
                                plan = context[0]._plan(message.get("approval_id"))
                                claimed = os.path.lexists(plan / ("claim-" + str(message["step_index"]) + ".json"))
                            except (PermissionError, OSError):
                                claimed = True
                        # A claimed operation normally remains indeterminate.
                        # The typed handler can prove a retained claim never
                        # crossed the native intent boundary; a generic error
                        # or caller-supplied reason string cannot do so.
                        first_attempt = isinstance(exc, NativeFirstAttemptNotStarted)
                        record = {"request_id": identifier, "status": "denied", "reason_code": reason,
                                  "execution_state": "indeterminate" if claimed and not first_attempt else "not_started"}
                    put_at(results, name, context[4](record), 0o444)
                try:
                    put_at(processed, name, raw, 0o400)
                except FileExistsError:
                    if read_at(processed, name, uid=result_uid, mode=0o400, maximum=196608) != raw:
                        raise PermissionError("OBJECTIVE_ROOT_ARCHIVE_CHANGED")
                os.unlink(name, dir_fd=requests)
                os.fsync(requests)
                print(json.dumps({"request_id": identifier, "status": "processed"}))
                processed_any = True
                if receipt is not None:
                    return True
            return processed_any
        finally:
            for fd in handles.values():
                os.close(fd)
    finally:
        os.close(lock)


def put_at(directory_fd, name, raw, mode):
    try:
        os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("immutable Root result already exists")
    temporary = ".objective-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 mode, dir_fd=directory_fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        # This Root-owned directory has exactly one writer under worker.lock.
        # Publish completed bytes atomically; readers never see a partial result.
        os.rename(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        try: os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError: pass


if __name__ == "__main__":
    try:
        if sys.argv[1:] not in ([],["--verify-only"]):
            raise PermissionError("OBJECTIVE_ROOT_COMMAND")
        once(verify_only=bool(sys.argv[1:]))
    except Exception as exc:
        raise SystemExit("DENIED:OBJECTIVE_ROOT:" + type(exc).__name__)
