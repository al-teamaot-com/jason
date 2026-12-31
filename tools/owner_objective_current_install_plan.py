"""Exact initial activation of the native release contract, not a release.

All targets are fixed here. The existing canonical approval DB is never moved,
copied, replaced or reopened under another identity. Production ports must
use the existing host transaction and the exact authenticated Owner decision.
"""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
from functools import lru_cache
from pathlib import Path, PurePosixPath
import ast
import json
import re

from tools.owner_objective_current_scope import (
    OWNER, SERVICE, TENANT, UNITS, CAPABILITIES, desired_approval_policy, desired_host_policy, exact_grants,
    TRUSTED_FILES, TRUSTED_REFRESH_FILES, TRUSTED_REFRESH_EXTENSION_FILES,
    ANCHOR_ENTRY, ANCHOR_FILES, ANCHOR_DECLARATION_MAX_FILES,
    ANCHOR_SUCCESSOR_IMPLEMENTATION, ANCHOR_REQUIRED_ACTIONS, _anchor_declaration_need,
    _anchor_source_file_name, anchor_source_declarations,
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
# Historical signed targets always use the immutable bootstrap path.
ANCHOR = BASE / "anchor"
# Only the independent verified loader sets the executing generation.
_ACTIVE_ANCHOR = None


def active_anchor():
    return ANCHOR if _ACTIVE_ANCHOR is None else _ACTIVE_ANCHOR


ANCHOR_CONFIG = CONTROL / "owner-objective-maintenance-anchor.json"
ANCHOR_HANDOFF = PRIVATE / "maintenance-handoff.json"
ANCHOR_LOCK = PRIVATE / "maintenance-anchor.lock"


def registration_for(config):
    version = config.get("maintenance_contract_version", "1.0.0")
    need(version in ("1.0.0", "2.0.0") and
         (version == "1.0.0" or MAINTENANCE_COMPONENT in config["operations"]),
         "MAINTENANCE_CONTRACT_VERSION")
    production_version = config.get("production_release_contract_version", "1.0.0")
    need(production_version in ("1.0.0", "2.0.0") and
         (production_version == "1.0.0" or "coordinated-release" in config["operations"]),
         "PRODUCTION_CONTRACT_VERSION")
    controller_version = config.get("controller_contract_version", "1.0.0")
    need(controller_version in ("1.0.0", "2.0.0"), "CONTROLLER_CONTRACT_VERSION")
    if controller_version == "2.0.0":
        need("coordinated-controller" in config["operations"]
             and config.get("controller_reviewed_offers") is True
             and config.get("controller_contract_action") == FINANCE_LORI_ACTION
             and config.get("controller_contract_scope_schema") == FINANCE_LORI_SCOPE_SCHEMA
             and config.get("files_sha256", {}).get(FINANCE_LORI_WORKER) == FINANCE_LORI_WORKER_SHA256
             and config.get("files_sha256", {}).get(FINANCE_LORI_HANDLER) == FINANCE_LORI_HANDLER_SHA256,
             "CONTROLLER_V2_EXACT_LORI_SOURCE")
    else:
        need("controller_contract_action" not in config
             and "controller_contract_scope_schema" not in config,
             "CONTROLLER_V1_NO_EXTENSION")
    result = dict(schema_version="2.0", ready=True, source_sha=config["source_sha"],
                policy_digest=config["policy_digest"], requester_identity_id=SERVICE,
                contracts=[[CAPABILITIES[op], version if op == MAINTENANCE_COMPONENT else
                            production_version if op == "coordinated-release" else
                            controller_version if op == "coordinated-controller" else "1.0.0"]
                           for op in sorted(config["operations"])])
    if "release_components" in config:
        from implementation.kernel.native_release_selection import release_components, component_rows
        need(production_version == "2.0.0" and "coordinated-release" in config["operations"],
             "REGISTERED_RELEASE_PRODUCTION_ADMISSION")
        components = release_components(config["release_components"])
        result.update(schema_version="3.0", release_components=component_rows(components))
    return result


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


# Case-specific Lori-only v2 trust enrollment through the EXISTING signed
# native closure refresh. No generic Root policy patch or approval port.
FINANCE_LORI_ROOT_SOURCE_BEFORE = "7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa"
FINANCE_LORI_WORKER = "tools/owner_objective_root_worker.py"
FINANCE_LORI_HANDLER = "tools/pmv4_objective_controller_upgrade.py"
FINANCE_LORI_WORKER_SHA256 = "1f61ef6f3bee714d608178219e954449377807a13edaeaae4c8c804bbfe7c709"
FINANCE_LORI_HANDLER_SHA256 = "248200f20570ac6c715a06dec3233d42f12ec26b61c7acb3ad6eed1a65343aae"
FINANCE_LORI_ACTION = "ENABLE-EXACT-LORI-FINANCE-NATIVE-RELEASE-PROFILE"
FINANCE_LORI_SCOPE_SCHEMA = "finance-lori-controller-source-extension-v1"

REFRESH_ACTION = "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE"
REFRESH_TARGETS = {**{TRUSTED/name:(0,0o444) for name in TRUSTED_FILES},
                   CONFIG:(0,0o600), REGISTRATION:(0,0o444)}
EXTENDED_REFRESH_TARGETS = {**{TRUSTED/name:(0,0o444) for name in TRUSTED_REFRESH_FILES},
                            CONFIG:(0,0o600), REGISTRATION:(0,0o444)}
REFRESH_EXTENSION_DIRECTORIES = (TRUSTED / "implementation/kernel",)
RELEASE_COMPONENTS_SOURCE = "config/native-release-components.json"


def refresh_source_files(source):
    names = set(source)
    if names == set(TRUSTED_FILES):
        return TRUSTED_FILES
    need(names == set(TRUSTED_REFRESH_FILES), "REFRESH_EXACT_SOURCE_CLOSURE")
    return TRUSTED_REFRESH_FILES


def refresh_targets(paths):
    """Select only an exact retained legacy or fixed extended target inventory."""
    paths = tuple(paths)
    need(len(paths) == len(set(paths)), "REFRESH_DUPLICATE_TARGET")
    if set(paths) == set(REFRESH_TARGETS):
        return REFRESH_TARGETS
    need(set(paths) == set(EXTENDED_REFRESH_TARGETS), "REFRESH_EXACT_TARGETS")
    return EXTENDED_REFRESH_TARGETS


def refresh_trusted_files(config):
    need(isinstance(config.get("files_sha256"), dict), "REFRESH_PINNED_CLOSURE")
    return refresh_source_files(config["files_sha256"])


def reviewed_release_components(raw):
    from implementation.kernel.native_release_selection import release_components, component_rows
    need(isinstance(raw, bytes) and 0 < len(raw) <= 16384, "REFRESH_CONFIGURATION_BOUND")
    def unique(pairs):
        need(len(dict(pairs))==len(pairs),"REFRESH_CONFIGURATION_DUPLICATE_KEY")
        return dict(pairs)
    try:
        value = json.loads(raw,object_pairs_hook=unique)
    except (ValueError, TypeError) as exc:
        raise PermissionError("NATIVE_OBJECTIVE_INSTALL_REFRESH_CONFIGURATION_JSON") from exc
    need(isinstance(value, dict) and set(value) == {"release_components"},
         "REFRESH_CONFIGURATION_FIELDS")
    return component_rows(release_components(value["release_components"]))


@dataclass(frozen=True)
class RefreshPlan:
    source_sha: str
    reviewed_sha: str
    files: tuple[FileChange,...]
    grants: tuple[dict,...]
    evidence: dict
    created_directories: tuple[Path,...] = ()
    release_components_source: bytes | None = None

    @property
    def reloads_consumers(self):
        return {file.path for file in self.files}==set(EXTENDED_REFRESH_TARGETS)

    def scope(self):
        scope = dict(action=REFRESH_ACTION,source_sha=self.source_sha,reviewed_sha=self.reviewed_sha,
            files=[f.scope() for f in self.files],grants_preserved=list(self.grants),observed=self.evidence,
            canonical_database=str(APPROVAL_DB),activation_ledger=str(LEDGER),
            temporarily_paused_listeners=[UNITS[1]],
            production_container_replacement_allowed=False,provider_mutations_allowed=False,
            standing_authority=False,rollback="restore-exact-trusted-closure-and-original-registration")
        config = json.loads(next(f.before for f in self.files if f.path == CONFIG))
        if self.reloads_consumers:
            from tools.owner_objective_journal_admission import scope_effect
            scope.update(reload_same_containers=list(INITIAL_ANCHOR_CONSUMERS),
                governed_admission=scope_effect(self.evidence["journal_admission"]),
                production_image_or_configuration_changes_allowed=False)
        if self.created_directories:
            scope["created_directories"] = [dict(path=str(path), uid=0, mode="0o755")
                                            for path in self.created_directories]
        if self.release_components_source is not None:
            scope["release_components_configuration"] = dict(
                source_path=RELEASE_COMPONENTS_SOURCE,
                source_sha256=hash_bytes(self.release_components_source),
                before=config.get("release_components"),
                after=reviewed_release_components(self.release_components_source))
        if config.get("maintenance_contract_version") == "2.0.0":
            scope.update(scope_schema_id="native-approval-closure-v2",
                         capability_name="release.approval.maintenance.refresh", capability_version="2.0.0")
        return scope

    @property
    def digest(self):
        return hash_bytes(canonical(self.scope()))


def build_refresh_plan(*,source_sha,reviewed_sha,observed,source,grants,evidence,
                       created_directories=(),release_components_source=None):
    need(all(isinstance(x,str) and re.fullmatch("[0-9a-f]{40}",x)
             for x in (source_sha,reviewed_sha)),"REFRESH_SOURCE")
    names=refresh_source_files(source)
    targets=REFRESH_TARGETS if names==TRUSTED_FILES else EXTENDED_REFRESH_TARGETS
    extended=names!=TRUSTED_FILES
    need(set(observed)==set(targets)
         and all(isinstance(b,bytes) and 0<len(b)<=1_000_000 for b in source.values())
         and all((raw is None and path in {TRUSTED/n for n in TRUSTED_REFRESH_EXTENSION_FILES})
                 or (isinstance(raw,bytes) and 0<len(raw)<=1_000_000)
                 for path,raw in observed.items()),"REFRESH_EXACT_FILES")
    need(isinstance(created_directories,tuple)
         and created_directories==tuple(sorted(set(created_directories)))
         and set(created_directories)<=set(REFRESH_EXTENSION_DIRECTORIES)
         and (extended or not created_directories)
         and all(observed[path] is None for directory in created_directories
                 for path in targets if directory in path.parents),
         "REFRESH_EXACT_NEW_DIRECTORIES")
    before=json.loads(observed[CONFIG])
    prior_names=refresh_trusted_files(before)
    need(set(prior_names)<=set(names)
         and all((observed[TRUSTED/name] is not None) if name in prior_names
                 else (observed[TRUSTED/name] is None) for name in names),
         "REFRESH_EXISTING_CLOSURE")
    if extended:
        need(before.get("maintenance_contract_version")=="2.0.0"
             and MAINTENANCE_COMPONENT in before["operations"],
             "REFRESH_EXTENSION_INDEPENDENT_MAINTENANCE_REQUIRED")
        from tools.owner_objective_journal_admission import validate_before
        validate_before(evidence["journal_admission"])
        validate_bound_consumer_states(evidence, maintenance=True)
    need(release_components_source is None or extended,"REFRESH_CONFIGURATION_CLOSURE_REQUIRED")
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
         and before["files_sha256"]=={name:hash_bytes(observed[TRUSTED/name]) for name in prior_names}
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
                 files_sha256={name:hash_bytes(source[name]) for name in names})
    if release_components_source is not None:
        need(before.get("production_release_contract_version")=="2.0.0"
             and "coordinated-release" in before["operations"],
             "REFRESH_CONFIGURATION_PRODUCTION_ADMISSION_REQUIRED")
        updated["release_components"]=reviewed_release_components(release_components_source)
    # After independently signed first-trust admission, the exact Lori worker
    # and handler are ALREADY installed. Admit config-only enrollment only
    # with a later reviewed candidate SHA (native v2 refresh requires distinct
    # rollback and candidate SHAs), identical trusted bytes and maintenance-v2.
    # No code mutation or arbitrary configuration/policy expansion is admitted.
    post_anchor_lori = (
        not extended and before.get("maintenance_contract_version","1.0.0")=="2.0.0"
        and before.get("production_release_contract_version","1.0.0")=="2.0.0"
        and before["operations"]==list(MAINTENANCE_OPERATIONS)
        and before.get("controller_contract_version","1.0.0")=="1.0.0"
        and "controller_contract_action" not in before
        and "controller_contract_scope_schema" not in before
        and before["files_sha256"][FINANCE_LORI_WORKER]==FINANCE_LORI_WORKER_SHA256
        and before["files_sha256"][FINANCE_LORI_HANDLER]==FINANCE_LORI_HANDLER_SHA256
        and all(source[n]==observed[TRUSTED/n] for n in TRUSTED_FILES))
    # Preserve the older, separately admitted two-file transition if its
    # verified predecessor still exists. Never reinterpret a v1 repair.
    # One exact installed v1 predecessor and reviewed two-file source transition.
    # Other current refreshes retain v1. A new independent anchor generation
    # must first admit this typed, truthfully disclosed policy change.
    finance_files=(FINANCE_LORI_WORKER,FINANCE_LORI_HANDLER)
    finance_changed=any(source[n]!=observed[TRUSTED/n] for n in finance_files)
    if not extended and before["source_sha"]==FINANCE_LORI_ROOT_SOURCE_BEFORE and finance_changed:
        # A v1 maintenance/repair approval cannot enroll a new contract.
        # A separately enrolled independent maintenance v2 boundary must
        # already be live, signed and independently verified by Root.
        need(before.get("maintenance_contract_version","1.0.0")=="2.0.0"
             and MAINTENANCE_COMPONENT in before["operations"],
             "REFRESH_LORI_INDEPENDENT_MAINTENANCE_V2_REQUIRED")
        need(before.get("controller_contract_version","1.0.0")=="1.0.0"
             and "controller_contract_action" not in before
             and "controller_contract_scope_schema" not in before
             and all(source[n]==observed[TRUSTED/n] for n in TRUSTED_FILES
                     if n not in finance_files)
             and updated["files_sha256"][FINANCE_LORI_WORKER]==FINANCE_LORI_WORKER_SHA256
             and updated["files_sha256"][FINANCE_LORI_HANDLER]==FINANCE_LORI_HANDLER_SHA256,
             "REFRESH_EXACT_LORI_V2_BOUNDARY")
        updated.update(controller_contract_version="2.0.0",
                       controller_contract_action=FINANCE_LORI_ACTION,
                       controller_contract_scope_schema=FINANCE_LORI_SCOPE_SCHEMA)
    if post_anchor_lori:
        updated.update(controller_contract_version="2.0.0",
                       controller_contract_action=FINANCE_LORI_ACTION,
                       controller_contract_scope_schema=FINANCE_LORI_SCOPE_SCHEMA)
    after={**{TRUSTED/name:raw for name,raw in source.items()},
           CONFIG:canonical(updated),REGISTRATION:canonical(registration_for(updated))}
    need(any(after[TRUSTED/n]!=observed[TRUSTED/n] for n in names)
         or post_anchor_lori or before.get("release_components")!=updated.get("release_components"),
         "REFRESH_NO_CHANGE")
    files=tuple(FileChange(path,*targets[path],observed[path],after[path])
                for path in sorted(after) if path!=REGISTRATION)
    files+=(FileChange(REGISTRATION,*targets[REGISTRATION],observed[REGISTRATION],after[REGISTRATION]),)
    return RefreshPlan(source_sha,reviewed_sha,files,tuple(grants),evidence,
                       created_directories,release_components_source)


def refresh_profile(plan):
    """Exact typed review for the existing canonical native approval service.

    The maintenance profile is not registration or a grant. Its independent
    stable execution boundary must already be enrolled and authorized before
    a card can be issued or this transaction can run.
    """
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    need(isinstance(plan,RefreshPlan),"REFRESH_PLAN_TYPE")
    observed={f.path:f.before for f in plan.files}
    targets=refresh_targets(observed)
    source={str(path.relative_to(TRUSTED)):next(f.after for f in plan.files if f.path==path)
            for path in targets if path not in (CONFIG,REGISTRATION)}
    rebuilt=build_refresh_plan(source_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        observed=observed,source=source,grants=plan.grants,evidence=plan.evidence,
        created_directories=plan.created_directories,release_components_source=plan.release_components_source)
    need(rebuilt==plan,"REFRESH_PLAN_EXACT")
    cfg=json.loads(observed[CONFIG])
    version = cfg.get("maintenance_contract_version", "1.0.0")
    updated_cfg=json.loads(next(f.after for f in plan.files if f.path==CONFIG))
    enrolling_lori = (cfg.get("controller_contract_version","1.0.0")=="1.0.0"
                      and updated_cfg.get("controller_contract_version")=="2.0.0")
    config_only_lori = enrolling_lori and all(
        f.before==f.after for f in plan.files if f.path in
        {TRUSTED/name for name in TRUSTED_FILES})
    arguments = dict(component_id="approval-infrastructure",candidate_sha=plan.source_sha,
                     rollback_sha=cfg["source_sha"],scope_sha256=plan.digest,manifest_sha256=plan.digest)
    if version == "2.0.0":
        arguments.update(action_id=REFRESH_ACTION,scope_schema_id="native-approval-closure-v2")
    if set(targets)==set(EXTENDED_REFRESH_TARGETS):
        return ReviewedNativeProfile(
            "approval-infrastructure",cfg["policy_digest"],
            "Refresh the shared native release closure and configuration",
            "Install the exact reviewed shared approval-worker dependency closure and pins. "
            "Apply only the release component selections disclosed in the exact before/after scope "
            "when its reviewed configuration is present. Pause the existing listener and governed "
            "admission; drain original work, reload only the same Runtime/MCP containers, verify "
            "their loaded registration, and restore admission. Preserve signed decisions. On failure "
            "restore original Root bytes, reload those same containers and remove only new dependencies.",
            "Existing production and maintenance contract versions, grants, Owner identity, client "
            "authority and canonical databases remain unchanged. No provider write or production "
            "container replacement is authorized. Component selection uses only installed fixed primitives.",
            ({"capability_name":"release.approval.maintenance.refresh","capability_version":version,
              "arguments":arguments},),maximum_lifetime_seconds=900)
    return ReviewedNativeProfile(
        "approval-infrastructure",cfg["policy_digest"],
        ("Enroll the exact Lori-only Root controller v2 contract"
         if enrolling_lori else "Repair the existing Jason approval infrastructure"),
        ("Bind only the exact Lori-only v2 contract in the existing Root config and "
         "registration. The already-reviewed worker/handler bytes remain identical; "
         "pause and restore the existing native listener, retain signed decisions, "
         "and restore the original config/registration upon failed verification."
         if config_only_lori else
         "Replace only the two source-reviewed Root worker/handler bytes, bind the exact "
         "Lori-only v2 contract in the existing Root config and registration, pause and "
         "restore the existing native listener, retain signed decisions and restore "
         "original bytes upon failed verification. Other trusted files are unchanged."
         if enrolling_lori else
         "Update only the exact reviewed approval-worker files and their registration pins. "
         "Pause the existing listener, verify the new worker independently, restore the listener "
         "and preserve every existing decision. Restore exact previous bytes if verification fails."),
        ("The only admitted policy expansion is the one Lori-only controller release profile. "
         "This does not install the controller release, replace Runtime/MCP/Ticket Core, grant "
         "mail access, permit provider writes or add new approval infrastructure."
         if enrolling_lori else
         "No provider writes, production container replacements, new grants, standing authority, "
         "new approval channel, or policy expansion."),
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
            if plan.reloads_consumers:host.pause_refresh_consumers(plan)
            for directory in plan.created_directories:
                host.create_directory(directory,0,0o755)
            for file in plan.files:
                if file.before!=file.after:host.apply_file(file)
            if plan.reloads_consumers:
                host.start_consumers(plan)
                host.verify_refresh(plan,after=True,healthy=False)
            else:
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
        if plan.reloads_consumers:host.finish_refresh(plan)
        else:host.resume_refresh()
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


# Initial independent trust admission is deliberately outside ordinary refresh
# and the schema-3 successor. It consumes new exact Owner evidence; the old
# successful enrollment and all of its retained records remain unchanged.
INITIAL_ANCHOR_ACTION = "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
INITIAL_ANCHOR_SCHEMA = "initial-independent-anchor-admission-v1"
INITIAL_ANCHOR_BOOTSTRAP = CONTROL / "owner-objective-maintenance-bootstrap.json"
INITIAL_ANCHOR_GENERATIONS = BASE / "anchor-generations"
# The exact user timer and Root desired-policy directories are introduced by
# the separately signed first-trust release. These paths do not grant Root a
# general /home or /etc write exception, and an old approval cannot select them.
INITIAL_ANCHOR_TIMER_WRITE_PATHS = (
    Path("/home/al/.config/systemd/user"),
    HOST_POLICY.parent,
)
INITIAL_ANCHOR_CONSUMERS = ("jason-runtime", "jason-mcp-pilot")
INITIAL_ANCHOR_MAX_BYTES = 8_000_000


def initial_anchor_unit(before):
    """One signed exact unit delta: generation and bounded timer write roots.

    This is a *future reviewed after-image*, never a current permission grant.
    The installed original V1 executor cannot self-authorize this adjustment.
    """
    expected = ("ExecStart=/usr/bin/python3 -I -B " + str(ANCHOR / ANCHOR_ENTRY) + "\n").encode()
    retained = ("ReadWritePaths=" + str(TRUSTED) + "\n").encode()
    permitted = (INITIAL_ANCHOR_GENERATIONS, *INITIAL_ANCHOR_TIMER_WRITE_PATHS)
    added = b"".join(("ReadWritePaths=" + str(path) + "\n").encode()
                     for path in permitted)
    need(isinstance(before, bytes), "INITIAL_ANCHOR_FIXED_EXECUTOR")
    existing = [line.split(b"=", 1)[1].split()
                for line in before.splitlines() if line.startswith(b"ReadWritePaths=")]
    current_paths = [item for row in existing for item in row]
    need(before.count(expected) == 1
         and before.count(b"ExecStart=") == 1 and before.count(retained) == 1
         and before.count(b"ProtectHome=read-only\n") == 1
         and before.count(b"ProtectSystem=strict\n") == 1
         and before.count(b"NoNewPrivileges=yes\n") == 1
         and before.count(b"Restart=on-failure\n") == 1
         and all(str(path).encode() not in current_paths for path in permitted)
         and not {b"/", b"/etc", b"/home", b"/home/al"} & set(current_paths),
         "INITIAL_ANCHOR_FIXED_EXECUTOR")
    return before.replace(retained, retained + added, 1)


def initial_anchor_targets(anchor_source):
    return {**REFRESH_TARGETS, **{ANCHOR / name: (0, 0o444) for name in anchor_source},
            ANCHOR_CONFIG: (0, 0o400), INITIAL_ANCHOR_BOOTSTRAP: (0, 0o400),
            EXECUTOR_UNIT: (0, 0o644)}


def initial_anchor_directories(anchor_source):
    existing = set(ENROLLMENT_DIRS)
    requested = {parent for name in anchor_source for parent in (ANCHOR / name).parents
                 if parent.is_relative_to(ANCHOR)}
    return tuple(sorted((requested - existing) | {INITIAL_ANCHOR_GENERATIONS},
                        key=lambda path: (len(path.parts), str(path))))


@dataclass(frozen=True)
class InitialAnchorPlan:
    source_sha: str
    reviewed_sha: str
    files: tuple[FileChange, ...]
    grants: tuple[dict, ...]
    evidence: dict

    @property
    def anchor_source(self):
        return {str(file.path.relative_to(ANCHOR)): file.after for file in self.files
                if ANCHOR in file.path.parents}

    @property
    def directories(self):
        return initial_anchor_directories(self.anchor_source)

    def scope(self):
        from tools.owner_objective_journal_admission import scope_effect
        before = json.loads(next(file.before for file in self.files if file.path == CONFIG))
        after = json.loads(next(file.after for file in self.files if file.path == CONFIG))
        selected = json.loads(next(file.after for file in self.files if file.path == ANCHOR_CONFIG))
        governed = scope_effect(self.evidence["journal_admission"])
        # The original consumed c69 Teams Root claim signed the predecessor
        # journal descriptor. Preserve that exact historical scope for recovery;
        # new source reviews retain the current safe historical-unknown policy.
        if self.source_sha == self.reviewed_sha == "c69c4498547fd2e6922f5fef1211b58142a425bf":
            need(governed["admitted_work"] ==
                 "reconcile-durable-outcomes-and-retain-unchanged-original-30m-quiet-unknowns",
                 "ORIGINAL_SIGNED_JOURNAL_DESCRIPTOR_CHANGED")
            governed = dict(governed, admitted_work="finish-and-reconcile-original-durable-outcomes")
        return dict(action=INITIAL_ANCHOR_ACTION, scope_schema_id=INITIAL_ANCHOR_SCHEMA,
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
            files=[file.scope() for file in self.files],
            directories=[dict(path=str(path), uid=0, mode="0o755") for path in self.directories],
            independent_schema_before="1.0", independent_schema_after="3.0",
            admitted_actions=selected["admitted_actions"],
            native_contracts_before=registration_for(before)["contracts"],
            native_contracts_after=registration_for(after)["contracts"],
            grants_preserved=list(self.grants), observed=self.evidence,
            canonical_database=str(APPROVAL_DB), activation_ledger=str(LEDGER),
            temporarily_paused_listeners=[UNITS[1]],
            reload_same_containers=list(INITIAL_ANCHOR_CONSUMERS),
            governed_admission=governed,
            production_container_replacement_allowed=False,
            production_image_or_configuration_changes_allowed=False,
            provider_mutations_allowed=False, authority_grant_changes_allowed=False,
            approval_policy_changes_allowed=False, prior_enrollment_changes_allowed=False,
            standing_authority=False, consumed_enrollment_reuse_allowed=False,
            rollback="restore-exact-before-images-and-original-contracts-preserve-enrollment-history")

    @property
    def digest(self):
        return hash_bytes(canonical(self.scope()))


@lru_cache(maxsize=64)
def _initial_source_syntax(name, raw):
    # Exact immutable input bytes, at most 1 MB per entry. Only pure syntax
    # work is cached; scope, custody, signatures and current state are not.
    compile(raw, name, "exec")


# Exact commitment returned by the existing sealed administrator-history
# verifier for the independently reviewed original receipt bytes, ordered
# journal prefix and live readback. Historical provenance, not authority.
MAINTENANCE_HISTORY_COMMITMENT = "d5133d1ee87810637d025d21574ed77e812bf5d6ee27cc4e7be109cc5dbb8b1e"


def validate_bound_consumer_states(evidence, *, maintenance=False):
    """Same immutable native receipt and consumer identity proof for exact reloads."""
    consumers = evidence["consumer_states"]
    need(isinstance(consumers, dict) and set(consumers) == set(INITIAL_ANCHOR_CONSUMERS),
         "INITIAL_ANCHOR_CONSUMERS")
    # Each live consumer is independently pinned to its actual coordinated
    # release receipt. The first Root trust *source* is a separate revision;
    # an MCP-only release may legitimately differ from Runtime and new Root.
    # The host first verifies this protected native receipt against live
    # consumers. The pure plan must retain the same exact evidence binding.
    native = evidence["native"]
    effective = native.get("effective") if isinstance(native, dict) else None
    need(isinstance(effective, dict) and
         effective.get("schema_version") == "3.0" and
         effective.get("status") == "verified_component_release" and
         isinstance(effective.get("components"), dict) and
         set(effective["components"]) ==
             {"jason-runtime", "jason-mcp-pilot", "jason-teams-gateway"} and
         all(re.fullmatch(r"[0-9a-f]{64}", effective.get(key, ""))
             for key in ("manifest_sha256", "scope_sha256", "release_policy_sha256")),
         "INITIAL_ANCHOR_CURRENT_NATIVE_RELEASE_PROOF")
    release_matches = effective.get("release_id") in {
        "release-" + consumers[name]["source_sha"][:16]
        for name in INITIAL_ANCHOR_CONSUMERS
        if isinstance(consumers[name], dict) and
        re.fullmatch(r"[0-9a-f]{40}", consumers[name].get("source_sha", ""))
    }
    if not release_matches and maintenance:
        # The existing Root history verifier authenticates the exact private
        # receipts before exposing this commitment. A policy-only historical
        # release identifier need not be an application image source SHA.
        # Keep the initial-trust rule unchanged; admit only the exact known
        # pair and exact live readback, with the full proof bound to the scope.
        from tools.owner_objective_root_worker import maintenance_pair, _HISTORY_LIVE
        staged = native.get("staged_release")
        predecessor = native.get("administrator_history_predecessor", staged)
        separate_stage = "administrator_history_predecessor" in native
        release_matches = (
            (not separate_stage or (
                native.get("native_intent_present") is False
                and isinstance(staged, str) and re.fullmatch(r"release-[0-9a-f]{16}", staged)
                and staged not in (predecessor, effective.get("release_id"))))
            and maintenance_pair(predecessor, effective.get("release_id"))
            and hash_bytes(canonical(effective)) == _HISTORY_LIVE
            and native.get("administrator_history_sha256") == MAINTENANCE_HISTORY_COMMITMENT
        )
    need(release_matches, "INITIAL_ANCHOR_LIVE_COORDINATED_RELEASE_ID")
    for name, row in consumers.items():
        need(isinstance(row, dict) and set(row) == {"id", "image", "config_sha256", "source_sha", "running",
                                                    "started_at", "host_pid", "application_pid"}
             and isinstance(row["started_at"], str) and 1 <= len(row["started_at"]) <= 80
             and type(row["host_pid"]) is int and row["host_pid"] > 0
             and type(row["application_pid"]) is int and row["application_pid"] > 0
             and row["running"] is True
             and re.fullmatch(r"[0-9a-f]{40}", row.get("source_sha", ""))
             and all(isinstance(row[key], str) and re.fullmatch(r"[0-9a-f]{64}", row[key])
                     for key in ("id", "config_sha256"))
             and isinstance(row["image"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", row["image"])
             and isinstance(effective["components"][name], dict)
             and effective["components"][name].get("revision") == row["source_sha"]
             and effective["components"][name].get("container_id") == row["id"]
             and effective["components"][name].get("image_id") == row["image"],
             "INITIAL_ANCHOR_COMPATIBLE_CONSUMER")


def build_initial_anchor_plan(*, source_sha, reviewed_sha, observed, source, anchor_source, grants, evidence):
    """Construct a fixed source-and-registration delta, never approval evidence.

    This pure builder is shared by the existing sealed installer, retained
    recovery and private tests. It cannot admit itself through schema 1, change
    provider authority, or manufacture a first schema-3 successor receipt.
    """
    need(all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value)
             for value in (source_sha, reviewed_sha)), "INITIAL_ANCHOR_SOURCE")
    need(isinstance(anchor_source, dict) and ANCHOR_ENTRY in anchor_source,
         "INITIAL_ANCHOR_CLOSURE")
    actions, names = anchor_source_declarations(anchor_source[ANCHOR_ENTRY], ANCHOR_FILES)
    need(set(anchor_source) == set(names) and set(source) == set(TRUSTED_FILES)
         and all(isinstance(raw, bytes) and 0 < len(raw) <= 1_000_000
                 for raw in (*source.values(), *anchor_source.values()))
         and sum(map(len, anchor_source.values())) <= INITIAL_ANCHOR_MAX_BYTES,
         "INITIAL_ANCHOR_CLOSURE")
    for name, raw in {**source, **anchor_source}.items():
        _initial_source_syntax(name, raw)
    need(all(source[name] == anchor_source[name] for name in set(source) & set(anchor_source)),
         "INITIAL_ANCHOR_SPLIT_SOURCE")
    targets = initial_anchor_targets(anchor_source)
    need(set(observed) == set(targets), "INITIAL_ANCHOR_EXACT_TARGETS")
    required = set(REFRESH_TARGETS) | {ANCHOR / name for name in ANCHOR_FILES} | {ANCHOR_CONFIG, EXECUTOR_UNIT}
    need(all(isinstance(observed[path], bytes) and 0 < len(observed[path]) <= 1_000_000
             for path in required)
         and all(observed[path] is None for path in set(targets) - required),
         "INITIAL_ANCHOR_EXACT_BEFORE")
    pins = json.loads(observed[ANCHOR_CONFIG])
    need(isinstance(pins, dict) and set(pins) == {"schema_version", "source_sha", "files_sha256"}
         and pins["schema_version"] == "1.0"
         and isinstance(pins["source_sha"], str) and re.fullmatch(r"[0-9a-f]{40}", pins["source_sha"])
         and pins["files_sha256"] == {name: hash_bytes(observed[ANCHOR / name]) for name in ANCHOR_FILES},
         "INITIAL_ANCHOR_SCHEMA1_REQUIRED")
    before = json.loads(observed[CONFIG])
    need(before.get("schema_version") == "2.0" and before.get("enabled") is True
         and before.get("operations") == list(MAINTENANCE_OPERATIONS)
         and before.get("controller_reviewed_offers") is True
         and before.get("maintenance_contract_version", "1.0.0") == "1.0.0"
         and before.get("production_release_contract_version", "1.0.0") == "1.0.0"
         and before.get("policy_path") == str(APPROVAL_POLICY)
         and before.get("authority_db") == str(AUTHORITY) and before.get("bindings_db") == str(BINDINGS)
         and before.get("activation_path") == str(REGISTRATION)
         and before.get("requester_identity_id") == SERVICE and before.get("owner_identity_id") == OWNER
         and before.get("owner_oid") == OWNER_OID and before.get("tenant_id") == TENANT,
         "INITIAL_ANCHOR_CURRENT_REGISTRATION")
    need(json.loads(observed[REGISTRATION]) == registration_for(before)
         and before["files_sha256"] == {name: hash_bytes(observed[TRUSTED / name]) for name in TRUSTED_FILES}
         and before["required_grants_sha256"] == {grant["grant_id"]: hash_bytes(canonical(grant)) for grant in grants}
         and len(grants) == 2 * len(MAINTENANCE_OPERATIONS), "INITIAL_ANCHOR_CURRENT_PINS")
    need({(grant["subject_id"], grant["capability"]) for grant in grants} ==
         {(subject, CAPABILITIES[operation]) for subject in (OWNER, SERVICE) for operation in MAINTENANCE_OPERATIONS}
         and all(grant == dict(grant, organization_id="aot", client_id=None, permission="execute",
                               approval_required=grant["subject_id"] == SERVICE, effective_from=None,
                               effective_until=None, status="active") for grant in grants),
         "INITIAL_ANCHOR_EXISTING_GRANTS_ONLY")
    need(isinstance(evidence, dict) and set(evidence) == {
         "predecessor_scope", "policy_digest", "unchanged_files", "native", "gates",
         "enrollment_scope", "enrollment_records", "consumer_states", "journal_admission", "freeze_sha256", "prior_initial_results"}
         and all(isinstance(evidence[key], str) and re.fullmatch(r"[0-9a-f]{64}", evidence[key])
                 for key in ("predecessor_scope", "enrollment_scope", "policy_digest", "freeze_sha256"))
         and evidence["policy_digest"] == before["policy_digest"]
         and isinstance(evidence["enrollment_records"], dict) and evidence["enrollment_records"]
         and all(isinstance(name, str) and re.fullmatch(re.escape(evidence["enrollment_scope"]) +
                    r"\.(?:intent|phase1-ready|phase1-result|activation-started|activation-ready|result)\.json", name)
                 and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                 for name, value in evidence["enrollment_records"].items())
         and {evidence["enrollment_scope"] + suffix for suffix in (".intent.json", ".result.json", ".activation-ready.json")}
              <= set(evidence["enrollment_records"]), "INITIAL_ANCHOR_COMPLETED_ENROLLMENT")
    from tools.owner_objective_journal_admission import validate_before
    validate_before(evidence["journal_admission"])
    prior = evidence["prior_initial_results"]
    need(isinstance(prior, dict) and len(prior) <= 192
         and all(isinstance(name, str) and re.fullmatch(
             r"(?:[0-9a-f]{64}\.(?:intent|result)|owner-mcp-[0-9a-f]{32}\.initial-consumed)\.json", name)
             and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
             for name, digest in prior.items()), "INITIAL_PRIOR_ROLLBACK_RECORDS")
    validate_bound_consumer_states(evidence)
    updated = dict(before, source_sha=source_sha,
                   files_sha256={name: hash_bytes(source[name]) for name in TRUSTED_FILES},
                   maintenance_contract_version="2.0.0", production_release_contract_version="2.0.0")
    bootstrap = canonical(dict(schema_version="1.0", source_sha=source_sha,
                               files_sha256={name: hash_bytes(anchor_source[name]) for name in names}))
    selected = canonical(dict(schema_version="3.0", source_sha=source_sha,
                              files_sha256=json.loads(bootstrap)["files_sha256"], admitted_actions=list(actions),
                              generation_id="bootstrap", bootstrap_sha256=hash_bytes(bootstrap)))
    after = {**{TRUSTED / name: raw for name, raw in source.items()},
             **{ANCHOR / name: raw for name, raw in anchor_source.items()},
             INITIAL_ANCHOR_BOOTSTRAP: bootstrap, ANCHOR_CONFIG: selected,
             EXECUTOR_UNIT: initial_anchor_unit(observed[EXECUTOR_UNIT]),
             CONFIG: canonical(updated), REGISTRATION: canonical(registration_for(updated))}
    # The immutable bootstrap descriptor precedes selected schema-3 admission;
    # public registration is the final file publication while consumers are stopped.
    order = sorted(set(after) - {INITIAL_ANCHOR_BOOTSTRAP, ANCHOR_CONFIG, CONFIG, REGISTRATION})
    order += [INITIAL_ANCHOR_BOOTSTRAP, ANCHOR_CONFIG, CONFIG, REGISTRATION]
    files = tuple(FileChange(path, *targets[path], observed[path], after[path]) for path in order)
    return InitialAnchorPlan(source_sha, reviewed_sha, files, tuple(grants), evidence)


def validate_initial_anchor_plan(plan):
    need(isinstance(plan, InitialAnchorPlan), "INITIAL_ANCHOR_PLAN_TYPE")
    rebuilt = build_initial_anchor_plan(source_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha,
        observed={file.path: file.before for file in plan.files},
        source={str(file.path.relative_to(TRUSTED)): file.after for file in plan.files if TRUSTED in file.path.parents},
        anchor_source=plan.anchor_source, grants=plan.grants, evidence=plan.evidence)
    need(rebuilt == plan, "INITIAL_ANCHOR_EXACT_PLAN")
    return plan


def initial_anchor_reference(reference):
    """A distinct original Owner proof reference, never a fabricated Teams claim."""
    need(isinstance(reference, dict) and set(reference) == {
        "authority_kind", "approval_id", "action_id", "scope_schema_id",
        "scope_sha256", "manifest_sha256", "owner_evidence_sha256"}
        and reference["authority_kind"] == "authenticated_owner_exact_release"
        and isinstance(reference["approval_id"], str)
        and re.fullmatch(r"owner-mcp-[0-9a-f]{32}", reference["approval_id"])
        and reference["action_id"] == INITIAL_ANCHOR_ACTION and reference["scope_schema_id"] == INITIAL_ANCHOR_SCHEMA
        and all(isinstance(reference[key], str) and re.fullmatch(r"[0-9a-f]{64}", reference[key])
                for key in ("scope_sha256", "manifest_sha256", "owner_evidence_sha256")),
        "INITIAL_ANCHOR_ORIGINAL_OWNER_REFERENCE")
    return dict(reference)


INITIAL_ANCHOR_OFFER = PUBLIC / "initial-independent-anchor-offer.json"
INITIAL_ANCHOR_OFFER_MAX_BYTES = 262144


def initial_anchor_offer(plan):
    """Full material for the existing authenticated exact-Owner issuer."""
    validate_initial_anchor_plan(plan)
    before = json.loads(next(file.before for file in plan.files if file.path == CONFIG))
    owner_digest = plan.evidence["unchanged_files"].get(str(OWNER_POLICY))
    need(isinstance(owner_digest, str) and re.fullmatch(r"[0-9a-f]{64}", owner_digest),
         "INITIAL_ANCHOR_OWNER_POLICY_PIN")
    scope = plan.scope()
    digest = hash_bytes(canonical(scope))
    manifest = dict(schema_version="1.0", action_id=INITIAL_ANCHOR_ACTION,
        scope_schema_id=INITIAL_ANCHOR_SCHEMA, candidate_sha=plan.source_sha,
        reviewed_sha=plan.reviewed_sha, rollback_sha=before["source_sha"],
        scope_sha256=digest, owner_policy_sha256=owner_digest)
    offer = dict(schema_version="1.0", offer_kind="initial-independent-anchor-admission",
        action_id=INITIAL_ANCHOR_ACTION, scope_schema_id=INITIAL_ANCHOR_SCHEMA,
        release_id="release-" + plan.source_sha[:16], candidate_sha=plan.source_sha,
        reviewed_sha=plan.reviewed_sha, rollback_sha=before["source_sha"],
        scope_sha256=digest, manifest_sha256=hash_bytes(canonical(manifest)),
        freeze_sha256=plan.evidence["freeze_sha256"], owner_policy_sha256=owner_digest,
        scope=scope, manifest=manifest)
    need(len(canonical(offer)) <= INITIAL_ANCHOR_OFFER_MAX_BYTES, "INITIAL_ANCHOR_REVIEW_BOUND")
    return offer


def initial_anchor_intent(plan, *, issuer_receipt, accepted_at):
    """Serialize a proof that the independent installer has already verified."""
    import base64
    from datetime import datetime
    offer, signed_owner_proof = _initial_anchor_receipt(plan, issuer_receipt)
    need(isinstance(signed_owner_proof, dict) and set(signed_owner_proof) == {"payload", "signature_base64url"},
         "INITIAL_ANCHOR_SIGNED_OWNER_ENVELOPE")
    at = datetime.fromisoformat(accepted_at)
    need(at.tzinfo is not None, "INITIAL_ANCHOR_ACCEPTED_TIME")
    reference = initial_anchor_reference(dict(authority_kind="authenticated_owner_exact_release",
        approval_id=signed_owner_proof["payload"]["approval_id"], action_id=INITIAL_ANCHOR_ACTION,
        scope_schema_id=INITIAL_ANCHOR_SCHEMA, scope_sha256=offer["scope_sha256"],
        manifest_sha256=offer["manifest_sha256"], owner_evidence_sha256=hash_bytes(canonical(signed_owner_proof))))
    encode = lambda raw: None if raw is None else base64.b64encode(raw).decode()
    return dict(scope=plan.scope(), scope_sha256=offer["scope_sha256"], owner_oid=OWNER_OID,
        authority_kind="verified_initial_owner_exact_release", accepted_at=accepted_at,
        reference=reference, signed_owner_proof=signed_owner_proof, issuer_receipt=issuer_receipt, offer=offer,
        images=[dict(path=str(file.path), before=encode(file.before), after=encode(file.after)) for file in plan.files])


def restore_initial_anchor_intent(row):
    """Rebuild fixed targets and material; historical signature verification is separate."""
    import base64
    need(isinstance(row, dict) and set(row) == {"scope", "scope_sha256", "owner_oid", "authority_kind",
         "accepted_at", "reference", "signed_owner_proof", "issuer_receipt", "offer", "images"}
         and row["owner_oid"] == OWNER_OID and row["authority_kind"] == "verified_initial_owner_exact_release",
         "INITIAL_ANCHOR_RETAINED_AUTHORITY")
    scope = row["scope"]
    need(scope.get("action") == INITIAL_ANCHOR_ACTION and scope.get("scope_schema_id") == INITIAL_ANCHOR_SCHEMA
         and row["scope_sha256"] == hash_bytes(canonical(scope))
         and isinstance(row["images"], list) and 1 <= len(row["images"]) <= 96,
         "INITIAL_ANCHOR_RETAINED_SCOPE")
    images = {}
    for image in row["images"]:
        need(isinstance(image, dict) and set(image) == {"path", "before", "after"}
             and isinstance(image["path"], str) and image["path"] not in images,
             "INITIAL_ANCHOR_RETAINED_IMAGES")
        decode = lambda raw: None if raw is None else base64.b64decode(raw, validate=True)
        images[image["path"]] = (decode(image["before"]), decode(image["after"]))
    anchor = {str(Path(name).relative_to(ANCHOR)): after for name, (_, after) in images.items()
              if ANCHOR in Path(name).parents}
    plan = build_initial_anchor_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        observed={Path(name): before for name, (before, _) in images.items()},
        source={str(Path(name).relative_to(TRUSTED)): after for name, (_, after) in images.items()
                if TRUSTED in Path(name).parents}, anchor_source=anchor,
        grants=tuple(scope["grants_preserved"]), evidence=scope["observed"])
    need(plan.scope() == scope and row == initial_anchor_intent(plan,
         issuer_receipt=row["issuer_receipt"], accepted_at=row["accepted_at"]),
         "INITIAL_ANCHOR_RETAINED_EXACT")
    return plan, initial_anchor_reference(row["reference"])


INITIAL_ANCHOR_APPROVALS = AUTHORITY.parent / "scoped-backport-release" / "owner-approvals"


def initial_anchor_receipt_path(scope, approval_id):
    need(isinstance(scope, str) and re.fullmatch(r"[0-9a-f]{64}", scope)
         and isinstance(approval_id, str) and re.fullmatch(r"owner-mcp-[0-9a-f]{32}", approval_id),
         "INITIAL_EXACT_APPROVAL_REFERENCE")
    return INITIAL_ANCHOR_APPROVALS / ("initial-independent-anchor-" + scope + "-" + approval_id + ".json")


def validate_initial_anchor_receipt(plan, envelope):
    return _initial_anchor_receipt(plan, envelope)[1]


def _initial_anchor_receipt(plan, envelope):
    offer = initial_anchor_offer(plan)
    keys = {"schema_version", "offer_kind", "action_id", "scope_schema_id", "release_id", "candidate_sha",
            "reviewed_sha", "rollback_sha", "scope_sha256", "manifest_sha256", "freeze_sha256", "owner_policy_sha256"}
    need(isinstance(envelope, dict) and set(envelope) == keys | {
         "offer_sha256", "approved_by", "organization_id", "source", "signed_owner_proof"}
         and all(envelope[key] == offer[key] for key in keys)
         and envelope["offer_sha256"] == hash_bytes(canonical(offer))
         and envelope["approved_by"] == OWNER and envelope["organization_id"] == "aot"
         and isinstance(envelope["signed_owner_proof"], dict)
         and set(envelope["signed_owner_proof"]) == {"payload", "signature_base64url"}
         and isinstance(envelope["signed_owner_proof"]["payload"], dict), "INITIAL_EXACT_ISSUER_RECEIPT")
    proof = envelope["signed_owner_proof"]
    approval_id = proof["payload"].get("approval_id")
    initial_anchor_receipt_path(offer["scope_sha256"], approval_id)
    need(envelope["source"] == "authenticated_jason_mcp_owner:" + approval_id
         and len(canonical(envelope)) <= 32768, "INITIAL_EXACT_ISSUER_SOURCE")
    return offer, proof
