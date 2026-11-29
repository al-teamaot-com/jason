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
    OWNER, SERVICE, TENANT, UNITS, CAPABILITIES, desired_approval_policy, desired_host_policy, exact_grants,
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


# A successor reuses the original exact activation ledger, grants repository,
# signed Owner authentication, and host transaction. It never overwrites the
# initial activation receipt or moves an existing approval database.
SUCCESSOR_ACTION = "EXTEND-EXACT-NATIVE-APPROVAL-REGISTRATION"
SUCCESSOR_OPERATIONS = ("coordinated-controller", "coordinated-release")
CONSUMERS = ("jason-runtime",)
EXECUTOR_UNIT = Path("/etc/systemd/system") / UNITS[0]
SUCCESSOR_TARGETS = {
    **{TRUSTED / name: (0, 0o444) for name in TRUSTED_FILES},
    EXECUTOR_UNIT: (0, 0o644),
    APPROVAL_POLICY: (1000, 0o600),
    CONFIG: (0, 0o600),
    REGISTRATION: (0, 0o444),
}


def maintenance_unit(before):
    # Atomic replace/rollback needs write access to the containing directories.
    # Only the installed, byte-pinned typed transaction selects the two files;
    # retain every other sandbox setting and the existing fixed entry point.
    line = b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n"
    addition = b"ReadWritePaths=/usr/local/lib/jason/scoped-backport/tools /etc/jason-owner-release\n"
    need(before.count(line) == 1 and addition not in before, "SUCCESSOR_SANDBOX")
    return before.replace(line, addition + line, 1)


MAINTENANCE_COMPONENT = "approval-infrastructure"
MAINTENANCE_OPERATIONS = tuple(sorted((*SUCCESSOR_OPERATIONS,MAINTENANCE_COMPONENT)))
ANCHOR = BASE / "anchor"
ANCHOR_CONFIG = CONTROL / "owner-objective-maintenance-anchor.json"
ANCHOR_ENTRY = "tools/owner_objective_maintenance_anchor.py"
ANCHOR_HANDOFF = PRIVATE / "maintenance-handoff.json"
ANCHOR_LOCK = PRIVATE / "maintenance-anchor.lock"
ANCHOR_FILES = tuple(sorted({
    ANCHOR_ENTRY,
    "tools/owner_objective_current_install.py",
    "tools/owner_objective_current_install_plan.py",
    "tools/owner_objective_current_scope.py",
    "tools/owner_objective_ci.py",
    "tools/manual_release_scope.py",
    "tools/pmv4_e_ci_refresh.py",
    "tools/scoped_backport_four_unit_drift_reconcile.py",
    "tools/release_breaker_recovery_manager.py",
    "tools/owner_objective_manual_revalidation.py",
    "tools/owner_objective_root_worker.py",
    "tools/pmv4_teams_objective_admission.py",
    "tools/pmv4_teams_objective_store.py",
    "implementation/connectors/openclaw/src/jason_openclaw/signed_transport.py",
}))


def registration_for(config):
    version = config.get("maintenance_contract_version", "1.0.0")
    need(version in ("1.0.0", "2.0.0") and
         (version == "1.0.0" or MAINTENANCE_COMPONENT in config["operations"]),
         "MAINTENANCE_CONTRACT_VERSION")
    production_version = config.get("production_release_contract_version", "1.0.0")
    need(production_version in ("1.0.0", "2.0.0") and
         (production_version == "1.0.0" or "coordinated-release" in config["operations"]),
         "PRODUCTION_CONTRACT_VERSION")
    # Version 2 is a separately admitted independent boundary, not a setting
    # this installer/ordinary refresh is allowed to turn on.
    return dict(schema_version="2.0", ready=True, source_sha=config["source_sha"],
                policy_digest=config["policy_digest"], requester_identity_id=SERVICE,
                contracts=[[CAPABILITIES[op], version if op == MAINTENANCE_COMPONENT else
                            production_version if op == "coordinated-release" else "1.0.0"]
                           for op in sorted(config["operations"])])


def maintenance_policy(raw):
    # Enroll precisely the additional typed maintenance route under the
    # same owner/service identity and existing critical approval class.
    original=json.loads(raw)
    after=json.loads(raw)
    org=after["organizations"]["aot"]
    routes=[r for r in org["routes"] if r["id"]=="native-owner-objectives"]
    need(len(routes)==1 and org["role_members"]["owner"]==[OWNER]
         and org["max_risk"]==3 and org["production_allowed"] is True
         and routes[0]["registry_metadata"]["operation"]==["promote","upgrade"]
         and org["service_requesters"][SERVICE]["route_ids"].count("native-owner-objectives")==1,
         "MAINTENANCE_POLICY_BASELINE")
    routes[0]["registry_metadata"]["operation"]=["promote","refresh","upgrade"]
    after["policy_version"]=original["policy_version"]+"+approval-infrastructure-v1"
    return canonical(after)


def extend_policy(raw):
    before = json.loads(raw)
    # Reconstruct and independently validate the exact original native route,
    # rather than accepting a caller-supplied route or widening other roles.
    base = json.loads(raw)
    org = base["organizations"]["aot"]
    service = org["service_requesters"][SERVICE]
    suffix = "+native-owner-v1"
    need(base["policy_version"].endswith(suffix) and org["max_risk"] == 3,
         "SUCCESSOR_INITIAL_POLICY")
    base["policy_version"] = base["policy_version"][:-len(suffix)]
    org["max_risk"] = 2
    service["route_ids"].remove("native-owner-objectives")
    org["routes"] = [r for r in org["routes"] if r["id"] != "native-owner-objectives"]
    need(desired_approval_policy(base, OPERATIONS) == before, "SUCCESSOR_POLICY_DELTA")
    after = desired_approval_policy(base, SUCCESSOR_OPERATIONS)
    after["policy_version"] = before["policy_version"] + "+controller-maintenance-v1"
    return canonical(after)


@dataclass(frozen=True)
class SuccessorPlan:
    source_sha: str
    reviewed_sha: str
    files: tuple[FileChange, ...]
    prior_grants: tuple[dict, ...]
    grants: tuple[dict, ...]
    evidence: dict

    def scope(self):
        return dict(action=SUCCESSOR_ACTION, source_sha=self.source_sha,
                    reviewed_sha=self.reviewed_sha, operations=list(SUCCESSOR_OPERATIONS),
                    files=[f.scope() for f in self.files], prior_grants=list(self.prior_grants),
                    grants=list(self.grants), observed=self.evidence,
                    canonical_database=str(APPROVAL_DB), activation_ledger=str(LEDGER),
                    temporarily_paused_listeners=[UNITS[1], "jason-scoped-backport-requests.path",
                                                 "jason-scoped-backport-recovery.timer"],
                    reload_same_containers=list(CONSUMERS),
                    production_container_replacement_allowed=False,
                    provider_mutations_allowed=False, standing_authority=False,
                    rollback="restore-exact-before-images-revoke-only-new-grants-and-reload-original-consumers")

    @property
    def digest(self):
        return hash_bytes(canonical(self.scope()))


def build_successor_plan(*, source_sha, reviewed_sha, observed, source, prior_grants, evidence):
    need(all(isinstance(x,str) and re.fullmatch("[0-9a-f]{40}",x)
             for x in (source_sha, reviewed_sha)), "SUCCESSOR_SOURCE")
    need(set(observed) == set(SUCCESSOR_TARGETS) and set(source) == set(TRUSTED_FILES),
         "SUCCESSOR_EXACT_FILES")
    need(all(isinstance(raw, bytes) and 0 < len(raw) <= 1_000_000
             for raw in (*observed.values(), *source.values())), "SUCCESSOR_FILE_BOUNDS")
    before = json.loads(observed[CONFIG])
    need(before["schema_version"] == "2.0" and before["enabled"] is True
         and before["operations"] == list(OPERATIONS)
         and before["requester_identity_id"] == SERVICE
         and before["owner_identity_id"] == OWNER
         and before["owner_oid"] == OWNER_OID and before["tenant_id"] == TENANT
         and before["policy_path"] == str(APPROVAL_POLICY)
         and before["authority_db"] == str(AUTHORITY) and before["bindings_db"] == str(BINDINGS)
         and before["activation_path"] == str(REGISTRATION)
         and before["source_sha"] != source_sha
         and "controller_scope" not in before and "controller_reviewed_offers" not in before,
         "SUCCESSOR_INITIAL_REGISTRATION")
    need(json.loads(observed[REGISTRATION]) == registration_for(before)
         and before["policy_digest"] == hash_bytes(observed[APPROVAL_POLICY])
         and before["files_sha256"] == {
             name:hash_bytes(observed[TRUSTED / name]) for name in TRUSTED_FILES},
         "SUCCESSOR_INITIAL_PINS")
    need(len(prior_grants) == 2 and
         before["required_grants_sha256"] == {
             g["grant_id"]:hash_bytes(canonical(g)) for g in prior_grants}
         and {(g["subject_id"],g["capability"]) for g in prior_grants} ==
             {(subject,"release.production.native.promote") for subject in (OWNER,SERVICE)}
         and all(g == dict(g,organization_id="aot",client_id=None,permission="execute",
                          approval_required=g["subject_id"]==SERVICE,effective_from=None,
                          effective_until=None,status="active") for g in prior_grants),
         "SUCCESSOR_PRIOR_GRANTS")
    need(re.fullmatch("[0-9a-f]{64}",evidence.get("prior_activation_scope","")) is not None,
         "SUCCESSOR_PREDECESSOR")
    grants = exact_grants(("coordinated-controller",), evidence.get("prior_successor_rollback_scope"))
    policy = extend_policy(observed[APPROVAL_POLICY])
    after_config = dict(before, source_sha=source_sha, operations=list(SUCCESSOR_OPERATIONS),
        controller_reviewed_offers=True, policy_digest=hash_bytes(policy),
        files_sha256={name:hash_bytes(source[name]) for name in TRUSTED_FILES},
        required_grants_sha256={**before["required_grants_sha256"],
            **{g["grant_id"]:hash_bytes(canonical(g)) for g in grants}})
    after = {**{TRUSTED / name:raw for name,raw in source.items()},
             EXECUTOR_UNIT:maintenance_unit(observed[EXECUTOR_UNIT]),
             APPROVAL_POLICY:policy, CONFIG:canonical(after_config),
             REGISTRATION:canonical(registration_for(after_config))}
    need(set(after) == set(SUCCESSOR_TARGETS), "SUCCESSOR_TARGETS")
    files = tuple(FileChange(path,*SUCCESSOR_TARGETS[path],observed[path],after[path])
                  for path in sorted(after) if path != REGISTRATION)
    files += (FileChange(REGISTRATION,*SUCCESSOR_TARGETS[REGISTRATION],
                         observed[REGISTRATION],after[REGISTRATION]),)
    return SuccessorPlan(source_sha,reviewed_sha,files,tuple(prior_grants),grants,evidence)


def transact_successor(plan, actor, *, host):
    need(actor == OWNER_OID, "SUCCESSOR_OWNER")
    with host.lock():
        need(host.inspect() == plan, "SUCCESSOR_LIVE_SCOPE_CHANGED")
        host.record_intent(plan,actor)
        try:
            host.pause_successor()
            # Canonical grant repository is hosted by the existing runtime.
            # Install the exact inactive-route grants before quiescing both
            # consumers; no new contract is visible until publication.
            host.install_successor_grants(plan)
            host.stop_consumers(plan)
            for file in plan.files[:-1]:
                if file.before != file.after:
                    host.apply_file(file)
            host.reload_units()
            host.resume_existing()
            host.apply_file(plan.files[-1])
            host.verify_successor(plan)
        except BaseException:
            host.rollback_successor(plan)
            host.record_result(plan,"successor_rollback_verified")
            raise
        host.record_result(plan,"successor_activation_verified")


REFRESH_ACTION = "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE"
REFRESH_TARGETS = {**{TRUSTED/name:(0,0o444) for name in TRUSTED_FILES},
                   CONFIG:(0,0o600), REGISTRATION:(0,0o444)}


@dataclass(frozen=True)
class RefreshPlan:
    source_sha: str
    reviewed_sha: str
    files: tuple[FileChange,...]
    grants: tuple[dict,...]
    evidence: dict

    def scope(self):
        scope = dict(action=REFRESH_ACTION,source_sha=self.source_sha,reviewed_sha=self.reviewed_sha,
            files=[f.scope() for f in self.files],grants_preserved=list(self.grants),observed=self.evidence,
            canonical_database=str(APPROVAL_DB),activation_ledger=str(LEDGER),
            temporarily_paused_listeners=[UNITS[1]],
            production_container_replacement_allowed=False,provider_mutations_allowed=False,
            standing_authority=False,rollback="restore-exact-trusted-closure-and-original-registration")
        config = json.loads(next(f.before for f in self.files if f.path == CONFIG))
        if config.get("maintenance_contract_version") == "2.0.0":
            scope.update(scope_schema_id="native-approval-closure-v2",
                         capability_name="release.approval.maintenance.refresh", capability_version="2.0.0")
        return scope

    @property
    def digest(self):
        return hash_bytes(canonical(self.scope()))


def build_refresh_plan(*,source_sha,reviewed_sha,observed,source,grants,evidence):
    need(all(isinstance(x,str) and re.fullmatch("[0-9a-f]{40}",x)
             for x in (source_sha,reviewed_sha)),"REFRESH_SOURCE")
    need(set(observed)==set(REFRESH_TARGETS) and set(source)==set(TRUSTED_FILES)
         and all(isinstance(b,bytes) and 0<len(b)<=1_000_000
                 for b in (*observed.values(),*source.values())),"REFRESH_EXACT_FILES")
    before=json.loads(observed[CONFIG])
    need(before["schema_version"]=="2.0" and before["enabled"] is True
         and before["operations"] in (list(SUCCESSOR_OPERATIONS),list(MAINTENANCE_OPERATIONS))
         and before.get("controller_reviewed_offers") is True
         and before["source_sha"]!=source_sha
         and before["policy_path"]==str(APPROVAL_POLICY)
         and before["authority_db"]==str(AUTHORITY) and before["bindings_db"]==str(BINDINGS)
         and before["activation_path"]==str(REGISTRATION)
         and before["requester_identity_id"]==SERVICE and before["owner_identity_id"]==OWNER
         and before["owner_oid"]==OWNER_OID and before["tenant_id"]==TENANT,
         "REFRESH_EXISTING_REGISTRATION")
    need(json.loads(observed[REGISTRATION])==registration_for(before)
         and before["files_sha256"]=={name:hash_bytes(observed[TRUSTED/name]) for name in TRUSTED_FILES}
         and before["required_grants_sha256"]=={g["grant_id"]:hash_bytes(canonical(g)) for g in grants}
         and len(grants)==2*len(before["operations"]) and evidence.get("policy_digest")==before["policy_digest"]
         and re.fullmatch("[0-9a-f]{64}",evidence.get("predecessor_scope","")) is not None,
         "REFRESH_EXISTING_PINS")
    need({(g["subject_id"],g["capability"]) for g in grants}==
         {(subject,CAPABILITIES[op]) for subject in (OWNER,SERVICE) for op in before["operations"]}
         and all(g==dict(g,organization_id="aot",client_id=None,permission="execute",
                        approval_required=g["subject_id"]==SERVICE,effective_from=None,effective_until=None,
                        status="active") for g in grants),"REFRESH_GRANTS_PRESERVED")
    updated=dict(before,source_sha=source_sha,
                 files_sha256={name:hash_bytes(source[name]) for name in TRUSTED_FILES})
    after={**{TRUSTED/name:raw for name,raw in source.items()},
           CONFIG:canonical(updated),REGISTRATION:canonical(registration_for(updated))}
    need(any(after[TRUSTED/n]!=observed[TRUSTED/n] for n in TRUSTED_FILES),"REFRESH_NO_CHANGE")
    files=tuple(FileChange(path,*REFRESH_TARGETS[path],observed[path],after[path])
                for path in sorted(after) if path!=REGISTRATION)
    files+=(FileChange(REGISTRATION,*REFRESH_TARGETS[REGISTRATION],observed[REGISTRATION],after[REGISTRATION]),)
    return RefreshPlan(source_sha,reviewed_sha,files,tuple(grants),evidence)


def refresh_profile(plan):
    """Exact typed review for the existing canonical native approval service.

    The maintenance profile is not registration or a grant. Its independent
    stable execution boundary must already be enrolled and authorized before
    a card can be issued or this transaction can run.
    """
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    need(isinstance(plan,RefreshPlan),"REFRESH_PLAN_TYPE")
    observed={f.path:f.before for f in plan.files}
    source={name:next(f.after for f in plan.files if f.path==TRUSTED/name)
            for name in TRUSTED_FILES}
    rebuilt=build_refresh_plan(source_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        observed=observed,source=source,grants=plan.grants,evidence=plan.evidence)
    need(rebuilt==plan,"REFRESH_PLAN_EXACT")
    cfg=json.loads(observed[CONFIG])
    version = cfg.get("maintenance_contract_version", "1.0.0")
    arguments = dict(component_id="approval-infrastructure",candidate_sha=plan.source_sha,
                     rollback_sha=cfg["source_sha"],scope_sha256=plan.digest,manifest_sha256=plan.digest)
    if version == "2.0.0":
        arguments.update(action_id=REFRESH_ACTION,scope_schema_id="native-approval-closure-v2")
    return ReviewedNativeProfile(
        "approval-infrastructure",cfg["policy_digest"],
        "Repair the existing Jason approval infrastructure",
        "Update only the exact reviewed approval-worker files and their registration pins. "
        "Pause the existing listener, verify the new worker independently, restore the listener "
        "and preserve every existing decision. Restore exact previous bytes if verification fails.",
        "No provider writes, production container replacements, new grants, standing authority, "
        "new approval channel, or policy expansion.",
        ({"capability_name":"release.approval.maintenance.refresh","capability_version":version,
          "arguments":arguments},),maximum_lifetime_seconds=900)


class SignedRefreshDecision:
    """Reauthenticate a retained original Teams claim at the native write boundary.

    Only a separately enrolled stable Root consumer can compose the real
    store and live verification ports. A caller cannot supply an actor name,
    boolean approval, alternate capability, or another transport as proof.
    No production endpoint or authority is installed by this source.
    """
    def __init__(self,*,store,approval_id,signed_envelope,verify_ports,clock):
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        need(isinstance(store,RootObjectiveStore),"REFRESH_CANONICAL_STORE")
        self.store=store
        self.approval_id=approval_id
        self.signed_envelope=signed_envelope
        self.verify_ports=verify_ports
        self.clock=clock

    def authorize(self,plan,*,native_preflight):
        from tools.scoped_backport_coordinated import teams_reference
        profile=refresh_profile(plan)
        ports=self.verify_ports
        need(profile in ports.get("registered_profiles",())
             and profile.component_id in ports.get("allowed_components",())
             and profile.policy_digest==ports.get("policy_digest"),
             "REFRESH_NOT_INDEPENDENTLY_REGISTERED")
        need(ports["current_owner_identity"](TENANT,OWNER_OID)==OWNER,
             "REFRESH_CURRENT_OWNER")
        retained,outcome=self.store.historical_native_claim(
            approval_id=self.approval_id,step_index=0,signed_envelope=self.signed_envelope,
            authenticator=ports["authenticator"],
            allowed_machine_identities=ports["allowed_machine_identities"])
        need(outcome is None,"REFRESH_CLAIM_ALREADY_RESOLVED")
        # Inspect the exact live host under the native transaction lock,
        # before acquiring the plan lock. Its readback may inspect the plan
        # store itself; doing that from claim() would invert the lock order.
        expected=profile.expected_steps()[0]
        need({k:retained["step_material"].get(k) for k in expected}==expected,
             "REFRESH_ORIGINAL_CLAIM_SCOPE")
        args=profile.material()["steps"][0]["arguments"]
        reference=teams_reference(retained,capability=profile.steps[0]["capability_name"],
                                  version=profile.steps[0]["capability_version"],arguments=args)
        need(native_preflight(reference) is True,"REFRESH_LIVE_SCOPE_CHANGED")
        def preflight(enrollment,step):
            return (len(enrollment["material"]["requests"])==1
                    and {k:step.get(k) for k in expected}==expected)
        claim=self.store.claim(approval_id=self.approval_id,step_index=0,
            signed_envelope=self.signed_envelope,at=self.clock(),verify_ports=ports,
            native_preflight=preflight,readback_only=True)
        need(claim["already_verified"] is False,"REFRESH_CLAIM_ALREADY_RESOLVED")
        need(reference==teams_reference(claim,capability=profile.steps[0]["capability_name"],
                                         version=profile.steps[0]["capability_version"],arguments=args),
             "REFRESH_ORIGINAL_CLAIM_CHANGED")
        return reference

    def complete(self,plan,*,native_readback):
        """Retain only independently verified historical native success.

        This may finish after expiry because no additional mutation is
        authorized. Read the native result before acquiring the plan lock;
        the independent observer may itself inspect the canonical store.
        """
        from tools.scoped_backport_coordinated import teams_reference
        profile=refresh_profile(plan)
        ports=self.verify_ports
        retained,outcome=self.store.historical_native_claim(
            approval_id=self.approval_id,step_index=0,signed_envelope=self.signed_envelope,
            authenticator=ports["authenticator"],
            allowed_machine_identities=ports["allowed_machine_identities"])
        expected=profile.expected_steps()[0]
        need({k:retained["step_material"].get(k) for k in expected}==expected,
             "REFRESH_READBACK_ORIGINAL_SCOPE")
        args=profile.material()["steps"][0]["arguments"]
        reference=teams_reference(retained,capability=profile.steps[0]["capability_name"],
                                  version=profile.steps[0]["capability_version"],arguments=args)
        receipt=dict(status="verified",
            **{k:reference[k] for k in ("approval_id","plan_fingerprint","step_index","claim_id")},
            **{k:args[k] for k in ("candidate_sha","scope_sha256","manifest_sha256")})
        if outcome is not None:
            need(outcome==receipt,"REFRESH_READBACK_TERMINAL_OUTCOME")
            return outcome
        actual=native_readback(reference)
        need(actual==receipt,"REFRESH_NATIVE_READBACK_REQUIRED")
        def exact(claim):
            need(teams_reference(claim,capability=profile.steps[0]["capability_name"],
                                 version=profile.steps[0]["capability_version"],arguments=args)==reference,"REFRESH_READBACK_CLAIM_CHANGED")
            return actual
        return self.store.complete_from_native_readback(approval_id=self.approval_id,
                    step_index=0,native_readback=exact)


def transact_refresh(plan,*,host,decision):
    """Run only after independent current signed Teams admission.

    This is the shared native transaction port, not a CLI approval path.
    Its host must run outside the listener being replaced. The complete
    transaction and its rollback remain independently verified.
    """
    need(isinstance(decision,SignedRefreshDecision),"REFRESH_SIGNED_TEAMS_REQUIRED")
    with host.lock():
        reference=decision.authorize(plan,native_preflight=lambda ref:host.inspect_for_teams(plan,ref)==plan)
        host.record_teams_refresh_intent(plan,reference)
        try:
            host.pause_refresh()
            for file in plan.files:
                if file.before!=file.after:host.apply_file(file)
            host.verify_refresh(plan,after=True)
            host.record_refresh_ready(plan)
        except BaseException:
            # Atomic publication may have succeeded before the response was lost.
            # Never reverse a retained verified-ready commit.
            if not host.refresh_ready_retained(plan):
                host.rollback_refresh(plan)
                host.record_result(plan,"refresh_rollback_verified")
            raise
        # The verified immutable ready receipt precedes re-enabling the path.
        # After publication, an already authorized effect could proceed; an
        # interrupted listener restore resumes, never rolls back verified code.
        host.resume_refresh()
        host.record_result(plan,"refresh_verified")
        return decision.complete(plan,native_readback=lambda ref:host.readback_teams_refresh(plan,ref))


# One-time initial trust enrollment. Phase two is a retained subordinate
# step, not a second human decision. No application release is authorized
# by this plan: the exact compatibility release must have its own Teams vote.
ENROLLMENT_ACTION="ENROLL-EXACT-INDEPENDENT-TEAMS-MAINTENANCE"
ENROLLMENT_DIRS=tuple(sorted({parent for n in ANCHOR_FILES for parent in (ANCHOR/n).parents
                            if parent==ANCHOR or ANCHOR in parent.parents},key=lambda v:(len(v.parts),str(v))))


def anchor_unit(before):
    old=b"ExecStart=/usr/bin/python3 -I -B /usr/local/lib/jason/owner-objective/trusted/tools/owner_objective_root_worker.py\n"
    new=("ExecStart=/usr/bin/python3 -I -B "+str(ANCHOR/ANCHOR_ENTRY)+"\n").encode()
    need(before.count(old)==1 and before.count(b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n")==1 and b"ProtectSystem=strict\n" in before
         and b"NoNewPrivileges=yes\n" in before
         and b"Restart=" not in before,"ENROLLMENT_UNIT_BASELINE")
    return before.replace(old,new,1).replace(
        b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n",
        ("ReadWritePaths="+str(TRUSTED)+"\nReadWritePaths=/run/docker.sock /var/run/docker.sock\n").encode(),1
    )+b"Restart=on-failure\nRestartSec=5s\n"


@dataclass(frozen=True)
class EnrollmentPlan:
    refresh: RefreshPlan
    files: tuple[FileChange,...]
    activation_files: tuple[FileChange,...]
    new_grants: tuple[dict,...]
    runtime_release: dict

    @property
    def source_sha(self):return self.refresh.source_sha
    @property
    def reviewed_sha(self):return self.refresh.reviewed_sha

    def scope(self):
        return dict(action=ENROLLMENT_ACTION,source_sha=self.source_sha,reviewed_sha=self.reviewed_sha,
            refresh_scope=self.refresh.scope(),files=[f.scope() for f in self.files],
            activation_files=[f.scope() for f in self.activation_files],
            new_grants=list(self.new_grants),prior_grants=list(self.refresh.grants),
            directories=[str(x) for x in ENROLLMENT_DIRS],
            runtime_release=self.runtime_release,operations=list(MAINTENANCE_OPERATIONS),
            canonical_database=str(APPROVAL_DB),activation_ledger=str(LEDGER),
            phase1="install-fixed-anchor-and-repair-existing-worker",
            phase2="activate-only-after-exact-verified-signed-teams-runtime-release",
            reload_same_containers=["jason-runtime"],production_container_replacement_allowed=False,
            provider_mutations_allowed=False,standing_authority=False,
            subsequent_human_decisions="signed-teams-only",
            rollback="restore-exact-before-images-revoke-only-new-grants")

    @property
    def digest(self):return hash_bytes(canonical(self.scope()))


def build_enrollment_plan(*,refresh,anchor_source,unit_before,policy_before,runtime_release):
    need(isinstance(refresh,RefreshPlan) and set(anchor_source)==set(ANCHOR_FILES)
         and all(isinstance(v,bytes) and 0<len(v)<=1_000_000 for v in anchor_source.values()),
         "ENROLLMENT_ANCHOR_SOURCE")
    before=next(f.before for f in refresh.files if f.path==CONFIG)
    cfg=json.loads(before)
    need(cfg["operations"]==list(SUCCESSOR_OPERATIONS),"ENROLLMENT_ALREADY_ENROLLED")
    need(hash_bytes(policy_before)==cfg["policy_digest"],"ENROLLMENT_POLICY_PIN")
    keys={"release_id","candidate_sha","rollback_sha","scope_sha256","manifest_sha256",
          "candidate_image","original_image","original_container_id","review_source_sha"}
    need(set(runtime_release)==keys and all(re.fullmatch("[0-9a-f]{40}",runtime_release[k])
         for k in ("candidate_sha","rollback_sha","review_source_sha"))
         and runtime_release["release_id"]=="release-"+runtime_release["candidate_sha"][:16]
         and all(re.fullmatch("[0-9a-f]{64}",runtime_release[k])
                 for k in ("scope_sha256","manifest_sha256","original_container_id"))
         and all(re.fullmatch("sha256:[0-9a-f]{64}",runtime_release[k])
                 for k in ("candidate_image","original_image")),"ENROLLMENT_RUNTIME_RELEASE")
    old=refresh.evidence["native"]["peers"]["jason-runtime"]
    need(runtime_release["original_image"]==old["image"]
         and runtime_release["original_container_id"]==old["id"]
         and runtime_release["candidate_image"]!=old["image"],"ENROLLMENT_RUNTIME_BASELINE")
    # Stable bundle and mutable worker originate in the same protected
    # reviewed tree; the anchor cannot be replaced through ordinary refresh.
    for name in set(anchor_source)&set(TRUSTED_FILES):
        need(anchor_source[name]==next(f.after for f in refresh.files if f.path==TRUSTED/name),
             "ENROLLMENT_SPLIT_SOURCE")
    anchor_pins=canonical(dict(schema_version="1.0",source_sha=refresh.source_sha,
                     files_sha256={n:hash_bytes(v) for n,v in anchor_source.items()}))
    files=tuple(f for f in refresh.files if f.path!=REGISTRATION)+tuple(
        FileChange(ANCHOR/n,0,0o444,None,anchor_source[n]) for n in ANCHOR_FILES)+(
        FileChange(ANCHOR_CONFIG,0,0o400,None,anchor_pins),
        FileChange(EXECUTOR_UNIT,0,0o644,unit_before,anchor_unit(unit_before)),
        next(f for f in refresh.files if f.path==REGISTRATION))
    old_config=next(f.after for f in refresh.files if f.path==CONFIG)
    old_registration=next(f.after for f in refresh.files if f.path==REGISTRATION)
    grants=exact_grants((MAINTENANCE_COMPONENT,),refresh.evidence.get("prior_maintenance_rollback_scope"))
    policy=maintenance_policy(policy_before)
    updated=json.loads(old_config)
    updated.update(operations=list(MAINTENANCE_OPERATIONS),policy_digest=hash_bytes(policy),
                   required_grants_sha256={**updated["required_grants_sha256"],
                       **{g["grant_id"]:hash_bytes(canonical(g)) for g in grants}})
    activation=(FileChange(APPROVAL_POLICY,1000,0o600,policy_before,policy),
                FileChange(CONFIG,0,0o600,old_config,canonical(updated)),
                FileChange(REGISTRATION,0,0o444,old_registration,canonical(registration_for(updated))))
    return EnrollmentPlan(refresh,files,activation,grants,runtime_release)


def transact_enrollment_phase1(plan,actor,*,host):
    need(actor==OWNER_OID,"ENROLLMENT_OWNER")
    with host.lock():
        need(host.inspect()==plan,"ENROLLMENT_LIVE_SCOPE_CHANGED")
        host.record_enrollment_intent(plan,actor)
        try:
            host.pause_refresh()
            for path in ENROLLMENT_DIRS:host.create_directory(path,0,0o755)
            for file in plan.files:
                if file.before!=file.after:host.apply_file(file)
            host.reload_units()
            host.verify_enrollment_phase1(plan)
            host.record_enrollment_marker(plan,"phase1-ready","maintenance_anchor_ready_verified")
        except BaseException:
            if not host.enrollment_marker(plan,"phase1-ready","maintenance_anchor_ready_verified"):
                host.rollback_enrollment_phase1(plan)
                host.record_result(plan,"maintenance_enrollment_rollback_verified")
            raise
        host.resume_refresh()
        host.record_enrollment_marker(plan,"phase1-result","maintenance_anchor_installed_waiting_for_teams_runtime")
