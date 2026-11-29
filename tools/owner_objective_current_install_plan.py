"""Exact initial activation of the native release contract, not a release.

All targets are fixed here. The existing canonical approval DB is never moved,
copied, replaced or reopened under another identity. Production ports must
use the existing host transaction and the exact authenticated Owner decision.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import re

from tools.owner_objective_current_scope import (
    OWNER, SERVICE, TENANT, UNITS, desired_approval_policy, desired_host_policy, exact_grants,
)

ACTION = "INSTALL-EXACT-CURRENT-NATIVE-APPROVAL"
OPERATIONS = ("coordinated-release",)
BASE = Path("/usr/local/lib/jason/owner-objective")
TRUSTED = BASE / "trusted"
NATIVE = Path("/usr/local/lib/jason/scoped-backport")
CONTROL = Path("/etc/jason-owner-release")
PRIVATE = Path("/var/lib/jason-owner-release/objectives")
SPOOL = Path("/var/lib/jason/authority/owner-objective-inbox")
PUBLIC = CONTROL / "coordinated-readback"
RESULTS = PUBLIC / "owner-objective-results"
REGISTRATION = PUBLIC / "owner-objective-registration.json"
OWNER_POLICY_SOURCE = "config/jason-owner-authorization-profile.json"
OWNER_POLICY = PUBLIC / "jason-owner-authorization-profile.json"
CONFIG = CONTROL / "owner-objective.json"
NATIVE_POLICY = CONTROL / "scoped-backport-coordinated-installed.json"
HOST_POLICY = Path("/etc/jason/release-readback-recovery/production-desired-state.json")
APPROVAL_POLICY = SPOOL.parent / "universal-approval-policy.json"
AUTHORITY = SPOOL.parent / "authority.sqlite3"
BINDINGS = Path("/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3")
APPROVAL_DB = Path("/var/lib/jason/openclaw/universal-approvals.sqlite3")
GATEWAY_PEM = BASE / "gateway.pem"
LEDGER = CONTROL / "native-objective-current-install-ledger"
OWNER_OID = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
NATIVE_FILES = {
    "host": "tools/scoped_backport_coordinated_host.py",
    "coordinator": "tools/scoped_backport_coordinated.py",
}
TRUSTED_FILES = (
    "tools/owner_objective_root_worker.py",
    "tools/owner_objective_teams_delivery.py",
    "tools/pmv4_teams_objective_admission.py",
    "tools/pmv4_teams_objective_store.py",
    "tools/pmv4_objective_coordinated_release.py",
    "tools/pmv4_objective_controller_upgrade.py",
    "tools/scoped_backport_controller_upgrade_root.py",
    "tools/scoped_backport_controller_upgrade.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
    "implementation/connectors/openclaw/src/jason_openclaw/signed_transport.py",
)
UNIT_SOURCES = {Path("/etc/systemd/system") / u:
                "infrastructure/jason-owner-objective/current-mode/" + u for u in UNITS}
SOURCE_FILES = tuple(NATIVE_FILES.values()) + TRUSTED_FILES + tuple(UNIT_SOURCES.values()) + (OWNER_POLICY_SOURCE,)
EXISTING = {**{NATIVE / f: (0, 0o444) for f in NATIVE_FILES.values()},
            NATIVE_POLICY: (0, 0o600), HOST_POLICY: (0, 0o600),
            APPROVAL_POLICY: (1000, 0o600)}
NEW = {**{TRUSTED / f: (0, 0o444) for f in TRUSTED_FILES},
       **{p: (0, 0o644) for p in UNIT_SOURCES},
       GATEWAY_PEM: (0, 0o444), CONFIG: (0, 0o600), REGISTRATION: (0, 0o444), OWNER_POLICY: (0, 0o444)}
DIRS = {BASE: (0, 0o755), TRUSTED: (0, 0o755), PRIVATE: (0, 0o700),
        PRIVATE / "processed": (0, 0o700), SPOOL: (1000, 0o700),
        SPOOL / "requests": (1000, 0o700), SPOOL / "staging": (1000, 0o700),
        RESULTS: (0, 0o755)}
for name in TRUSTED_FILES:
    for parent in (TRUSTED / name).parents:
        if parent == TRUSTED:
            break
        DIRS[parent] = (0, 0o755)


def need(ok, code):
    if not ok:
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_" + code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def hash_bytes(raw):
    return sha256(raw).hexdigest()


@dataclass(frozen=True)
class FileChange:
    path: Path
    uid: int
    mode: int
    before: bytes | None
    after: bytes

    def scope(self):
        return dict(path=str(self.path), uid=self.uid, mode=oct(self.mode),
                    before_sha256=None if self.before is None else hash_bytes(self.before),
                    after_sha256=hash_bytes(self.after))


@dataclass(frozen=True)
class Plan:
    source_sha: str
    reviewed_sha: str
    files: tuple[FileChange, ...]
    grants: tuple[dict, ...]
    evidence: dict

    def scope(self):
        return dict(action=ACTION, source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
                    operations=list(OPERATIONS), files=[f.scope() for f in self.files],
                    directories=[dict(path=str(p), uid=u, mode=oct(m))
                                 for p,(u,m) in sorted(DIRS.items())],
                    grants=list(self.grants), observed=self.evidence,
                    canonical_database=str(APPROVAL_DB),
                    activation_ledger=str(LEDGER),
                    enable_path="/etc/systemd/system/multi-user.target.wants/"+UNITS[1],
                    temporarily_paused_listeners=["jason-scoped-backport-requests.path",
                                                  "jason-scoped-backport-recovery.timer"],
                    production_container_replacement_allowed=False,
                    provider_mutations_allowed=False, standing_authority=False,
                    rollback="restore-exact-before-images-and-revoke-only-created-grants")

    @property
    def digest(self):
        return hash_bytes(canonical(self.scope()))


def build_plan(*, source_sha, reviewed_sha, observed, source, gateway, token_digest, evidence):
    need(all(isinstance(x,str) and re.fullmatch("[0-9a-f]{40}",x)
             for x in (source_sha, reviewed_sha)), "SOURCE")
    need(set(observed) == set(EXISTING) and set(source) == set(SOURCE_FILES), "EXACT_FILES")
    need(all(isinstance(b,bytes) and 0 < len(b) <= 1_000_000 for b in
             (*observed.values(), *source.values())), "FILE_BOUNDS")
    need(set(gateway) == {"key_id","pem","fingerprint","machine_identity"}
         and re.fullmatch("[0-9a-f]{64}",gateway["fingerprint"])
         and re.fullmatch("[0-9a-f]{64}",token_digest), "GATEWAY")
    old = json.loads(observed[NATIVE_POLICY])
    need(old.get("schema_version") == "3.0" and old.get("per_release_review_required") is True,
         "NATIVE_POLICY")
    new_host = canonical(desired_host_policy(json.loads(observed[HOST_POLICY])))
    new_approval = canonical(desired_approval_policy(json.loads(observed[APPROVAL_POLICY]), OPERATIONS))
    for field,name in NATIVE_FILES.items():
        need(old["file_sha256"][field] == hash_bytes(observed[NATIVE / name]), "NATIVE_PIN")
        old["file_sha256"][field] = hash_bytes(source[name])
    need(old["file_sha256"]["desired_state"] == hash_bytes(observed[HOST_POLICY]), "HOST_PIN")
    old["file_sha256"]["desired_state"] = hash_bytes(new_host)
    # Preserve the existing native reader migration source identity and all
    # unrelated pins; the newly reviewed activation SHA is recorded separately.
    after = {**{NATIVE / n: source[n] for n in NATIVE_FILES.values()},
             HOST_POLICY:new_host, NATIVE_POLICY:canonical(old), APPROVAL_POLICY:new_approval,
             **{TRUSTED / n:source[n] for n in TRUSTED_FILES},
             **{p:source[n] for p,n in UNIT_SOURCES.items()}, GATEWAY_PEM:gateway["pem"].encode()}
    # The initial install must agree with the already reviewed canonical
    # Owner and Teams role; policy bytes are an exact, independently approved
    # file delta, not a new grant. Subsequent policy edits require their own
    # governed config transaction, not a rebuild of the consumer.
    try:
        owner_profile = json.loads(source[OWNER_POLICY_SOURCE])
        owner_org = json.loads(new_approval)["organizations"]["aot"]
        need(set(owner_profile) == {
            "schema_version", "policy_id", "organization_id", "microsoft_tenant_id",
            "jason_owner_object_id", "jason_owner_identity", "microsoft_admin_object_id",
            "microsoft_admin_jason_owner_authority", "provider_execution_uses_jason_service_identity",
            "preserve_production_freeze", "approval_per_exact_action", "enabled"},
            "OWNER_POLICY_SCHEMA")
        need(owner_profile["schema_version"] == "1.0"
             and owner_profile["policy_id"] == "aot-jason-owner-exact-entra-v1"
             and owner_profile["organization_id"] == "aot"
             and owner_profile["microsoft_tenant_id"] == TENANT
             and owner_profile["jason_owner_object_id"] == OWNER_OID
             and owner_profile["jason_owner_identity"] == OWNER
             and owner_org["role_members"]["owner"] == [OWNER]
             and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                              owner_profile["microsoft_admin_object_id"])
             and owner_profile["microsoft_admin_object_id"] != OWNER_OID
             and owner_profile["microsoft_admin_jason_owner_authority"] is False
             and all(owner_profile[k] is True for k in (
                 "enabled", "provider_execution_uses_jason_service_identity",
                 "preserve_production_freeze", "approval_per_exact_action")),
             "OWNER_POLICY_BINDING")
    except (TypeError, ValueError, KeyError) as exc:
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_OWNER_POLICY_INVALID") from exc
    after[OWNER_POLICY] = source[OWNER_POLICY_SOURCE]
    grants = exact_grants(OPERATIONS, evidence.get("prior_rollback_scope_sha256"))
    policy_digest = hash_bytes(new_approval)
    config = dict(schema_version="2.0",enabled=True,source_sha=source_sha,
                  operations=list(OPERATIONS),policy_path=str(APPROVAL_POLICY),policy_digest=policy_digest,
                  authority_db=str(AUTHORITY),bindings_db=str(BINDINGS),activation_path=str(REGISTRATION),
                  requester_identity_id=SERVICE,owner_identity_id=OWNER,tenant_id=TENANT,owner_oid=OWNER_OID,
                  gateway_keys=[dict(key_id=gateway["key_id"],machine_identity=gateway["machine_identity"],
                                    public_key_path=str(GATEWAY_PEM),sha256_fingerprint=gateway["fingerprint"])],
                  teams_gateway_url="http://127.0.0.1:3978",teams_token_sha256=token_digest,
                  files_sha256={n:hash_bytes(source[n]) for n in TRUSTED_FILES},
                  required_grants_sha256={g["grant_id"]:hash_bytes(canonical(g)) for g in grants})
    after[CONFIG] = canonical(config)
    after[REGISTRATION] = canonical(dict(schema_version="2.0",ready=True,source_sha=source_sha,
                    policy_digest=policy_digest,requester_identity_id=SERVICE,
                    contracts=[["release.production.native.promote","1.0.0"]]))
    need(set(after) == set(EXISTING) | set(NEW), "TARGETS")
    files = tuple(FileChange(p,*((EXISTING|NEW)[p]),observed.get(p),after[p])
                  for p in sorted(after) if p != REGISTRATION)
    files += (FileChange(REGISTRATION,*NEW[REGISTRATION],None,after[REGISTRATION]),)
    return Plan(source_sha,reviewed_sha,files,grants,evidence)


def transact(plan, actor, *, host):
    """One exact authenticated activation, with immutable intent before effects."""
    need(actor == OWNER_OID, "OWNER")
    with host.lock():
        need(host.inspect() == plan, "LIVE_SCOPE_CHANGED")
        host.record_intent(plan, actor)
        try:
            host.pause_existing()
            for path,(uid,mode) in sorted(DIRS.items(),key=lambda row:len(row[0].parts)):
                host.create_directory(path,uid,mode)
            for file in plan.files[:-1]:
                host.apply_file(file)
            host.install_grants(plan.grants)
            host.reload_units()
            host.resume_existing()
            host.apply_file(plan.files[-1])  # publish the ready marker last
            host.verify_and_enable(plan)
        except BaseException:
            host.rollback(plan)
            host.record_result(plan, "rollback_verified")
            raise
        host.record_result(plan, "activation_verified")
