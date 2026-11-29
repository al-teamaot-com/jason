"""Exact Teams-authorized immutable successors of an independently admitted anchor.

The initial launcher/verification closure is never replaced here. An existing
signed native maintenance plan stages a fully reviewed immutable generation,
then atomically selects its pins. The original Root handoff and ledger own
recovery; no new approval service, queue, root shell or bootstrap exists here.
"""
from __future__ import annotations

import ast
import base64
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re

from tools import owner_objective_current_install_plan as p

ACTION = "UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR"
SCHEMA = "maintenance-anchor-successor-v1"
CONTRACT = ("release.approval.maintenance.refresh", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_anchor_successor.py"
BOOTSTRAP_ROOT = Path("/usr/local/lib/jason/owner-objective/anchor")
BOOTSTRAP_PINS = Path("/etc/jason-owner-release/owner-objective-maintenance-bootstrap.json")
GENERATIONS = Path("/usr/local/lib/jason/owner-objective/anchor-generations")
ENTRY = "tools/owner_objective_maintenance_anchor.py"
MAX_CLOSURE_BYTES = 8_000_000
MAX_FILES = 64
_REQUIRED = {
    ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
    ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    (ACTION, SCHEMA),
}


def need(value, code):
    if not value:
        raise PermissionError("ANCHOR_SUCCESSOR_" + code)


def _file_name(name):
    need(isinstance(name, str) and len(name) <= 240, "FILE_NAME")
    path = PurePosixPath(name)
    need(str(path) == name and not path.is_absolute() and ".." not in path.parts
         and path.suffix == ".py" and 2 <= len(path.parts) <= 8
         and path.parts[0] in ("tools", "implementation")
         and all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in path.parts), "FILE_NAME")
    return name


def source_declarations(entry_bytes):
    """Read only literal declarations; candidate source is never executed at review."""
    tree = ast.parse(entry_bytes)
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES"):
                need(name not in found, "DUPLICATE_SOURCE_DECLARATION")
                try: found[name] = ast.literal_eval(node.value)
                except (ValueError, TypeError) as exc:
                    raise PermissionError("ANCHOR_SUCCESSOR_LITERAL_DECLARATION_REQUIRED") from exc
    need(set(found) == {"MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES"}, "SOURCE_DECLARATIONS")
    actions = found["MAINTENANCE_ACTION_SCOPES"]
    extensions = found["ANCHOR_EXTENSION_FILES"]
    need(isinstance(actions, tuple) and 3 <= len(actions) <= 12, "ACTION_CATALOGUE")
    pairs = set()
    for row in actions:
        need(isinstance(row, dict) and set(row) in (
                 {"action_id", "scope_schema_id", "title"},
                 {"action_id", "scope_schema_id", "title", "component_id", "capability_name", "capability_version"})
             and re.fullmatch(r"[A-Z][A-Z0-9-]{2,95}", row["action_id"])
             and re.fullmatch(r"[a-z][a-z0-9-]{2,95}", row["scope_schema_id"])
             and isinstance(row["title"], str) and row["title"].strip() == row["title"]
             and 1 <= len(row["title"]) <= 64, "ACTION_DECLARATION")
        if "component_id" in row:
            need(isinstance(row["component_id"], str) and re.fullmatch(r"[a-z][a-z0-9-]{0,79}", row["component_id"])
                 and isinstance(row["capability_name"], str)
                 and re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,10}", row["capability_name"])
                 and isinstance(row["capability_version"], str)
                 and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", row["capability_version"]), "ACTION_CONTRACT")
        pair = row["action_id"], row["scope_schema_id"]
        need(pair not in pairs, "DUPLICATE_ACTION")
        pairs.add(pair)
    need(_REQUIRED <= pairs and isinstance(extensions, tuple) and len(set(extensions)) == len(extensions)
         and IMPLEMENTATION in extensions and len(extensions) <= 32, "REQUIRED_RECOVERY_ACTIONS")
    names = tuple(sorted(set(p.ANCHOR_FILES) | {_file_name(name) for name in extensions}))
    need(len(names) <= MAX_FILES, "CLOSURE_BOUND")
    return tuple(dict(row) for row in actions), names


def validate_bootstrap(document):
    need(isinstance(document, dict) and set(document) == {"schema_version", "source_sha", "files_sha256"}
         and document["schema_version"] == "1.0"
         and re.fullmatch(r"[0-9a-f]{40}", document["source_sha"])
         and isinstance(document["files_sha256"], dict)
         and 1 <= len(document["files_sha256"]) <= MAX_FILES
         and ENTRY in document["files_sha256"] and IMPLEMENTATION in document["files_sha256"], "BOOTSTRAP_PINS")
    for name, value in document["files_sha256"].items():
        _file_name(name)
        need(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "BOOTSTRAP_FILE_PIN")
    return document


def validate_generation(document, bootstrap_raw):
    bootstrap = validate_bootstrap(json.loads(bootstrap_raw))
    need(isinstance(document, dict) and set(document) == {"schema_version", "source_sha", "files_sha256",
         "admitted_actions", "generation_id", "bootstrap_sha256"} and document["schema_version"] == "3.0"
         and document["bootstrap_sha256"] == p.hash_bytes(bootstrap_raw)
         and re.fullmatch(r"[0-9a-f]{40}", document["source_sha"])
         and valid_generation_id(document["generation_id"], document["source_sha"]), "INDEPENDENT_GENERATION_ADMISSION")
    pins = document["files_sha256"]
    need(isinstance(pins, dict) and 1 <= len(pins) <= MAX_FILES and ENTRY in pins and IMPLEMENTATION in pins,
         "GENERATION_CLOSURE")
    for name, value in pins.items():
        _file_name(name)
        need(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "GENERATION_FILE_PIN")
    if document["generation_id"] == "bootstrap":
        need(document["source_sha"] == bootstrap["source_sha"] and pins == bootstrap["files_sha256"],
             "EXACT_BOOTSTRAP_GENERATION")
    need(isinstance(document["admitted_actions"], list)
         and len({(row.get("action_id"), row.get("scope_schema_id")) for row in document["admitted_actions"]})
             == len(document["admitted_actions"])
         and _REQUIRED <= {(row.get("action_id"), row.get("scope_schema_id")) for row in document["admitted_actions"]},
         "GENERATION_ACTIONS")
    return document


def generation_root(document):
    return BOOTSTRAP_ROOT if document["generation_id"] == "bootstrap" else GENERATIONS / document["generation_id"]


def valid_generation_id(value, source_sha):
    return value == "bootstrap" or (isinstance(value, str) and
        re.fullmatch(re.escape(source_sha) + r"-[0-9a-f]{24}", value) is not None)


def generation_id_for(source_sha, reviewed_sha, before_pins, source, evidence):
    # A distinct reviewed before-image gets a fresh immutable directory. No
    # caller nonce, tombstone deletion or overwrite of an abandoned generation.
    material = dict(source_sha=source_sha, reviewed_sha=reviewed_sha,
        before_sha256=p.hash_bytes(before_pins),
        files_sha256={name:p.hash_bytes(raw) for name,raw in sorted(source.items())}, evidence=evidence)
    return source_sha + "-" + p.hash_bytes(p.canonical(material))[:24]


@dataclass(frozen=True)
class AnchorSuccessorPlan:
    source_sha: str
    reviewed_sha: str
    before_pins: bytes
    after_pins: bytes
    bootstrap_pins: bytes
    owner_policy: bytes
    native_config: bytes
    source: dict[str, bytes]
    staged_before: dict[str, bytes | None]
    evidence: dict

    @property
    def target(self):
        return GENERATIONS / json.loads(self.after_pins)["generation_id"]

    def scope(self):
        before, after = json.loads(self.before_pins), json.loads(self.after_pins)
        return dict(action=ACTION, scope_schema_id=SCHEMA, capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
            active_pins_path=str(p.ANCHOR_CONFIG), active_pins_before_sha256=p.hash_bytes(self.before_pins),
            active_pins_after_sha256=p.hash_bytes(self.after_pins),
            immutable_bootstrap_path=str(BOOTSTRAP_PINS), immutable_bootstrap_sha256=p.hash_bytes(self.bootstrap_pins),
            old_generation=str(generation_root(before)), new_generation=str(self.target),
            files=[dict(path=str(self.target/name), mode="0o444", uid=0,
                        before_sha256=None if self.staged_before[name] is None else p.hash_bytes(self.staged_before[name]),
                        after_sha256=p.hash_bytes(raw)) for name,raw in sorted(self.source.items())],
            directories=[dict(path=str(path),uid=0,mode="0o755") for path in sorted({
                parent for name in self.source for parent in (self.target/name).parents
                if parent==self.target or self.target in parent.parents},key=str)],
            admitted_actions_before=before["admitted_actions"], admitted_actions_after=after["admitted_actions"],
            owner_policy_sha256=p.hash_bytes(self.owner_policy), native_config_sha256=p.hash_bytes(self.native_config),
            observed=self.evidence, activation_ledger=str(p.LEDGER),
            temporarily_paused_listeners=[p.UNITS[1]], immutable_bootstrap_replacement_allowed=False,
            provider_mutations_allowed=False, authority_grant_changes_allowed=False,
            application_container_changes_allowed=False, canonical_approval_database_changes_allowed=False,
            rollback="atomically-restore-exact-prior-generation-pins-retain-immutable-artifacts")

    @property
    def digest(self):
        return p.hash_bytes(p.canonical(self.scope()))


def build_plan(*, source_sha, reviewed_sha, before_pins, bootstrap_pins, owner_policy, native_config,
               source, staged_before, evidence):
    from tools.owner_objective_authority_enrollment import document, owner_from
    need(all(isinstance(value,str) and re.fullmatch(r"[0-9a-f]{40}",value)
             for value in (source_sha,reviewed_sha)), "REVIEWED_SOURCE")
    before = validate_generation(document(before_pins), bootstrap_pins)
    need(before["source_sha"] != source_sha, "SUCCESSOR_SOURCE_REQUIRED")
    actions, names = source_declarations(source[ENTRY])
    need(set(source) == set(names) == set(staged_before)
         and all(isinstance(raw,bytes) and 0 < len(raw) <= 1_000_000 for raw in source.values())
         and sum(map(len,source.values())) <= MAX_CLOSURE_BYTES
         and all(staged_before[name] in (None,raw) for name,raw in source.items()), "EXACT_IMMUTABLE_CLOSURE")
    for name, raw in source.items():compile(raw,name,"exec")
    old_actions = {(row["action_id"],row["scope_schema_id"]):row for row in before["admitted_actions"]}
    new_actions = {(row["action_id"],row["scope_schema_id"]):row for row in actions}
    need(all(new_actions.get(pair)==row for pair,row in old_actions.items()), "PRESERVE_EXISTING_ACTION_CONTRACTS")
    owner = owner_from(owner_policy);cfg = document(native_config)
    need(cfg.get("maintenance_contract_version")=="2.0.0" and cfg.get("owner_oid")==owner.owner_oid
         and cfg.get("owner_identity_id")==owner.owner_principal and cfg.get("tenant_id")==owner.tenant
         and cfg.get("policy_path")==str(p.APPROVAL_POLICY), "NATIVE_OWNER_REGISTRATION")
    need(isinstance(evidence,dict) and set(evidence)=={"protected_files","native","gates"}, "REVIEW_EVIDENCE")
    after = dict(before, source_sha=source_sha,
        generation_id=generation_id_for(source_sha,reviewed_sha,before_pins,source,evidence),
        files_sha256={name:p.hash_bytes(raw) for name,raw in sorted(source.items())},
        admitted_actions=list(actions))
    return AnchorSuccessorPlan(source_sha,reviewed_sha,before_pins,p.canonical(after),bootstrap_pins,
        owner_policy,native_config,dict(source),dict(staged_before),json.loads(p.canonical(evidence)))


def validate_plan(plan):
    need(type(plan) is AnchorSuccessorPlan,"PLAN_TYPE")
    rebuilt=build_plan(**{key:getattr(plan,key) for key in (
        "source_sha","reviewed_sha","before_pins","bootstrap_pins","owner_policy","native_config",
        "source","staged_before","evidence")})
    need(rebuilt==plan,"EXACT_REBUILT_PLAN")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    cfg=json.loads(plan.native_config);before=json.loads(plan.before_pins);after=json.loads(plan.after_pins)
    prior={(row["action_id"],row["scope_schema_id"]) for row in before["admitted_actions"]}
    added=[row["title"] + (" (" + row["component_id"] + "; " + row["capability_name"] + "@" + row["capability_version"] + ")"
           if "component_id" in row else "") for row in after["admitted_actions"]
           if (row["action_id"],row["scope_schema_id"]) not in prior]
    summary=", ".join(added) if added else "no additional administrative action types"
    return ReviewedNativeProfile("approval-infrastructure",cfg["policy_digest"],
        "Update the independently verified maintenance implementation",
        "Stage the exact reviewed Root maintenance code as an immutable generation and select it atomically. "
        "Retain the original launcher, verification code, signed decision and previous generation. "
        "Pause and restore only the existing native listener. Added reviewed action types: "+summary+".",
        "No provider writes, identity or grant changes, application container changes, approval-channel changes, "
        "or replacement of the independent bootstrap. Every later action still requires its own exact signed Teams scope.",
        ({"capability_name":CONTRACT[0],"capability_version":CONTRACT[1],"arguments":dict(
            component_id="approval-infrastructure",candidate_sha=plan.source_sha,rollback_sha=before["source_sha"],
            scope_sha256=plan.digest,manifest_sha256=plan.digest,action_id=ACTION,scope_schema_id=SCHEMA)},),
        maximum_lifetime_seconds=900)


def retained_intent(plan,reference):
    from tools.owner_objective_authority_enrollment import reference_fields,owner_from
    validate_plan(plan);reference_fields(reference)
    encode=lambda raw:None if raw is None else base64.b64encode(raw).decode()
    return dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=owner_from(plan.owner_policy).owner_oid,
        authority_kind="verified_original_teams_plan",teams_claim=reference,
        before_pins=encode(plan.before_pins),after_pins=encode(plan.after_pins),bootstrap_pins=encode(plan.bootstrap_pins),
        owner_policy=encode(plan.owner_policy),native_config=encode(plan.native_config),
        source={name:encode(raw) for name,raw in plan.source.items()},
        staged_before={name:encode(raw) for name,raw in plan.staged_before.items()})


def restore_intent(row):
    from tools.owner_objective_authority_enrollment import reference_fields
    need(isinstance(row,dict) and set(row)=={"scope","scope_sha256","owner_oid","authority_kind","teams_claim",
         "before_pins","after_pins","bootstrap_pins","owner_policy","native_config","source","staged_before"}
         and row["authority_kind"]=="verified_original_teams_plan", "RETAINED_INTENT")
    scope=row["scope"]
    need(scope.get("action")==ACTION and scope.get("scope_schema_id")==SCHEMA
         and row["scope_sha256"]==p.hash_bytes(p.canonical(scope)),"RETAINED_SCOPE")
    reference_fields(row["teams_claim"])
    decode=lambda raw:None if raw is None else base64.b64decode(raw,validate=True)
    plan=build_plan(source_sha=scope["source_sha"],reviewed_sha=scope["reviewed_sha"],
        before_pins=decode(row["before_pins"]),bootstrap_pins=decode(row["bootstrap_pins"]),
        owner_policy=decode(row["owner_policy"]),native_config=decode(row["native_config"]),
        source={name:decode(raw) for name,raw in row["source"].items()},
        staged_before={name:decode(raw) for name,raw in row["staged_before"].items()},evidence=scope["observed"])
    need(retained_intent(plan,row["teams_claim"])==row,"RETAINED_MATERIAL_CHANGED")
    return plan,row["teams_claim"]


def admitted_action(pins, action_id, scope_schema_id, *, contract=CONTRACT, component_id="approval-infrastructure"):
    """Exact structural admission after the independent launcher verifies bytes."""
    need(isinstance(pins,dict) and set(pins)=={"schema_version","source_sha","files_sha256",
        "admitted_actions","generation_id","bootstrap_sha256"} and pins["schema_version"]=="3.0"
        and re.fullmatch(r"[0-9a-f]{40}",pins["source_sha"])
        and valid_generation_id(pins["generation_id"],pins["source_sha"])
        and re.fullmatch(r"[0-9a-f]{64}",pins["bootstrap_sha256"]),"VERSIONED_INDEPENDENT_ADMISSION")
    matches=[row for row in pins["admitted_actions"] if (row.get("action_id"),row.get("scope_schema_id"))
             ==(action_id,scope_schema_id)]
    need(len(matches)==1,"ACTION_NOT_INDEPENDENTLY_ADMITTED")
    row = matches[0]
    actual = (row.get("capability_name", CONTRACT[0]), row.get("capability_version", CONTRACT[1]))
    need(actual == contract and row.get("component_id", "approval-infrastructure") == component_id,
         "ACTION_EXACT_COMPONENT_CONTRACT")
    return dict(action_id=action_id,scope_schema_id=scope_schema_id,
                capability_name=actual[0],capability_version=actual[1])


def catalogue(pins):
    admitted_action(pins,ACTION,SCHEMA)
    return dict(schema_version="1.0",capability_name=CONTRACT[0],capability_version=CONTRACT[1],
                anchor_source_sha=pins["source_sha"],actions=[row for row in pins["admitted_actions"]
                    if row.get("component_id", "approval-infrastructure") == "approval-infrastructure"
                    and (row.get("capability_name", CONTRACT[0]), row.get("capability_version", CONTRACT[1])) == CONTRACT])


def verified_bundle(root,pins,read_bytes):
    """Custody checks belong to the fixed launcher; this checks the exact closure."""
    need(root.is_dir() and not root.is_symlink(),"GENERATION_DIRECTORY")
    paths=tuple(root.rglob("*"))
    need(not any(path.is_symlink() for path in paths)
         and {str(path.relative_to(root)) for path in paths if not path.is_dir()}==set(pins["files_sha256"]),
         "UNLISTED_GENERATION_FILE")
    source={name:read_bytes(root/name) for name in pins["files_sha256"]}
    need(all(p.hash_bytes(raw)==pins["files_sha256"][name] for name,raw in source.items()),"CODE_PIN_CHANGED")
    actions,names=source_declarations(source[ENTRY])
    need(set(source)==set(names),"DECLARED_CLOSURE_CHANGED")
    if "admitted_actions" in pins:
        need(list(actions)==pins["admitted_actions"],"DECLARED_ACTIONS_CHANGED")
    need(sum(map(len,source.values()))<=MAX_CLOSURE_BYTES,"TOTAL_CODE_BOUND")
    return source


def retained_transition(read_bytes,active_raw):
    """Select only a Root-retained original generation during its own recovery.

    This chooses verified old code; the original signature is independently
    reauthenticated by that code before any rollback or native completion.
    """
    import os
    from tools.owner_objective_authority_enrollment import document
    if not os.path.lexists(p.ANCHOR_HANDOFF):return None
    body=document(read_bytes(p.ANCHOR_HANDOFF,0o400))
    need(set(body)=={"scope_sha256","reference"} and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]),"RECOVERY_HANDOFF")
    path=p.LEDGER/(body["scope_sha256"]+".intent.json")
    if not os.path.lexists(path):return None
    row=document(read_bytes(path,0o400,maximum=16_000_000),16_000_000)
    if row.get("scope",{}).get("action")!=ACTION:return None
    plan,reference=restore_intent(row)
    need(plan.digest==body["scope_sha256"] and reference==body["reference"],"RECOVERY_ORIGINAL_SCOPE")
    need(active_raw in (plan.before_pins,plan.after_pins),"RECOVERY_ACTIVE_GENERATION_DRIFT")
    return plan


def select_verified_generation(*,entry_path,active_raw,bootstrap_raw,read_bytes):
    """Determine the executing immutable closure without following caller paths."""
    from tools.owner_objective_authority_enrollment import document
    bootstrap=validate_bootstrap(document(bootstrap_raw))
    active=validate_generation(document(active_raw),bootstrap_raw)
    verified_bundle(BOOTSTRAP_ROOT,bootstrap,read_bytes)
    root=generation_root(active)
    if entry_path==BOOTSTRAP_ROOT/ENTRY:
        # The unchanged launcher remains a trusted recovery reader even while
        # a new generation is selected. Fresh work is forwarded to that generation.
        actions,_=source_declarations(read_bytes(BOOTSTRAP_ROOT/ENTRY))
        current=dict(schema_version="3.0",source_sha=bootstrap["source_sha"],
            files_sha256=bootstrap["files_sha256"],admitted_actions=list(actions),
            generation_id="bootstrap",bootstrap_sha256=p.hash_bytes(bootstrap_raw))
        return current,BOOTSTRAP_ROOT,active["generation_id"]!="bootstrap"
    if entry_path==root/ENTRY:
        verified_bundle(root,active,read_bytes)
        return active,root,False
    # The old running process may complete only its exact retained transition
    # after it has atomically selected the new generation.
    transition=retained_transition(read_bytes,active_raw)
    need(transition is not None,"EXECUTING_GENERATION_NOT_SELECTED")
    prior=validate_generation(document(transition.before_pins),bootstrap_raw)
    prior_root=generation_root(prior)
    need(entry_path==prior_root/ENTRY,"EXECUTING_GENERATION_NOT_RETAINED")
    verified_bundle(prior_root,prior,read_bytes)
    return prior,prior_root,True


from tools.owner_objective_authority_enrollment import SignedAuthorityEnrollmentDecision


class SignedAnchorSuccessorDecision(SignedAuthorityEnrollmentDecision):
    _profile=staticmethod(profile)

    def authorize(self,plan,*,boundary_pins,native_preflight):
        admitted_action(boundary_pins,ACTION,SCHEMA)
        return super().authorize(plan,boundary_pins=boundary_pins,native_preflight=native_preflight)


def transact(plan,*,host,decision):
    """Stage immutable bytes, switch once, and let the selected process close proof."""
    validate_plan(plan)
    need(type(decision) is SignedAnchorSuccessorDecision,"SIGNED_ORIGINAL_TEAMS_REQUIRED")
    with host.lock():
        reference=decision.authorize(plan,boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref:host.inspect_for_teams(plan,ref)==plan)
        host.retain_intent(retained_intent(plan,reference))
        try:
            host.pause_listener()
            host.stage_generation(plan)
            host.verify_generation(plan)
            host.select_generation(plan.before_pins,plan.after_pins)
            host.verify_selected_candidate(plan)
            host.retain_ready(plan,reference)
        except BaseException:
            if not host.ready_retained(plan,reference):
                host.restore_generation(plan)
                host.retain_result(plan,reference,"anchor_successor_rollback_verified")
                host.resume_listener()
            raise
        # The existing service already restarts on failure. Re-enable its
        # existing path before exec so a failed exec cannot strand reconciliation.
        host.resume_listener()
        return dict(status="anchor_successor_ready",scope_sha256=plan.digest)


def recover(row,*,host,decision):
    """Only rollback before ready, or verify the selected process after ready."""
    plan,reference=restore_intent(row)
    need(type(decision) is SignedAnchorSuccessorDecision,"SIGNED_ORIGINAL_TEAMS_REQUIRED")
    with host.lock():
        original,outcome=decision.retained(plan)
        need(original==reference and host.retained_intent(plan)==row,"RECOVERY_ORIGINAL_CLAIM")
        if outcome is not None:
            return outcome
        if not host.ready_retained(plan,reference):
            host.restore_generation(plan)
            host.retain_result(plan,reference,"anchor_successor_rollback_verified")
            host.resume_listener()
            return dict(status="anchor_successor_rollback_verified",scope_sha256=plan.digest)
        host.verify_generation(plan)
        if not host.executing_selected_generation(plan):
            host.resume_listener()
            return dict(status="anchor_successor_ready",scope_sha256=plan.digest)
        host.verify_selected_candidate(plan)
        host.retain_result(plan,reference,"anchor_successor_verified")
        outcome=decision.complete(plan,native_readback=lambda ref:host.readback(plan,ref))
        host.resume_listener()
        return outcome


from tools import owner_objective_current_install as install
from tools.owner_objective_authority_enrollment import document, native_receipt, reference_fields
from datetime import datetime, timezone
import os
import stat


class AnchorSuccessorHost(install.RefreshHost):
    """Fixed existing listener and ledger; no arbitrary target or process port."""
    def __init__(self,candidate,reviewed):
        super().__init__(p,candidate,reviewed)
        self.plan=None

    def boundary_pins(self):
        from tools import owner_objective_maintenance_anchor as anchor
        pins,_=anchor.verify_anchor()
        admitted_action(pins,ACTION,SCHEMA)
        return pins

    def mutation_boundary(self):
        from tools import owner_objective_maintenance_anchor as anchor
        pins=self.boundary_pins()
        need(anchor.state_is_own_executor(p) and self.plan is not None,"FIXED_EXECUTOR")
        active=install.read(p.ANCHOR_CONFIG,0,0o400)
        need(active in (self.plan.before_pins,self.plan.after_pins)
             and p.canonical(pins) in (self.plan.before_pins,self.plan.after_pins),"EXACT_EXECUTING_TRANSITION")
        if getattr(anchor,"RECOVERY_ONLY",False):
            row=document(install.read(self._path(self.plan,"intent"),0,0o400,maximum=16_000_000),16_000_000)
            need(row==retained_intent(self.plan,self._own_refresh["reference"]),"ONLY_RETAINED_RECOVERY")

    def _protected(self,cfg):
        hashes,grants=self.preserved(cfg)
        paths={p.CONFIG:(0,0o600),p.REGISTRATION:(0,0o444),BOOTSTRAP_PINS:(0,0o400),
               **{p.TRUSTED/name:(0,0o444) for name in p.TRUSTED_FILES}}
        hashes.update({str(path):p.hash_bytes(install.read(path,*mode)) for path,mode in paths.items()})
        hashes["canonical_native_grants_sha256"]=p.hash_bytes(p.canonical(grants))
        return hashes

    def _staged(self,target,names):
        if not os.path.lexists(target):return {name:None for name in names}
        install.root_dir(target)
        present=tuple(target.rglob("*"))
        need(not any(path.is_symlink() for path in present)
             and {str(path.relative_to(target)) for path in present if not path.is_dir()}<=set(names),
             "FOREIGN_STAGED_GENERATION")
        return {name:install.read(target/name,0,0o444) if os.path.lexists(target/name) else None for name in names}

    def inspect(self):
        from tools import owner_objective_maintenance_anchor as anchor
        pins=self.boundary_pins()
        need(not getattr(anchor,"RECOVERY_ONLY",False),"FRESH_WORK_REQUIRES_SELECTED_GENERATION")
        before=install.read(p.ANCHOR_CONFIG,0,0o400)
        bootstrap=install.read(BOOTSTRAP_PINS,0,0o400)
        need(document(before)==pins and install.state(p.UNITS[1])=="active","CURRENT_SELECTED_GENERATION")
        anchor.context(p,pins)
        unit=install.read(p.EXECUTOR_UNIT,0,0o644)
        need(unit.count(("ReadWritePaths="+str(GENERATIONS)+"\n").encode())==1
             and unit.count(("ExecStart=/usr/bin/python3 -I -B "+str(BOOTSTRAP_ROOT/ENTRY)+"\n").encode())==1
             and b"ProtectSystem=strict\n" in unit and b"Restart=on-failure\n" in unit,
             "INDEPENDENT_GENERATION_SERVICE_ADMISSION_REQUIRED")
        install.root_dir(GENERATIONS)
        need(stat.S_IMODE(GENERATIONS.stat().st_mode)==0o755,"INDEPENDENT_GENERATION_DIRECTORY_REQUIRED")
        anchor.verify_review_source(p,self.candidate,self.reviewed)
        install.git("merge-base","--is-ancestor",pins["source_sha"],self.candidate)
        entry=install.git("show",self.candidate+":"+ENTRY)
        _,names=source_declarations(entry)
        source={name:install.git("show",self.candidate+":"+name) for name in names}
        need(all(raw==install.git("show",self.reviewed+":"+name) for name,raw in source.items()),"EXACT_REVIEWED_SOURCE")
        cfg_raw=install.read(p.CONFIG,0,0o600);cfg=document(cfg_raw)
        evidence=dict(protected_files=self._protected(cfg),native=self.native_observation(),gates=self.gates())
        target=GENERATIONS/generation_id_for(self.candidate,self.reviewed,before,source,evidence)
        plan=build_plan(source_sha=self.candidate,reviewed_sha=self.reviewed,before_pins=before,
            bootstrap_pins=bootstrap,owner_policy=install.read(p.OWNER_POLICY,0,0o444),native_config=cfg_raw,
            source=source,staged_before=self._staged(target,names),evidence=evidence)
        need(not os.path.lexists(self._path(plan,"intent")),"RETAINED_TRANSACTION_REQUIRES_RECOVERY")
        self.plan=plan
        return plan

    def inspect_for_teams(self,plan,reference):
        self._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
        actual=self.inspect()
        need(actual==plan,"REVIEW_CHANGED")
        return actual

    def _path(self,plan,suffix):
        need(suffix in ("intent","ready","result"),"LEDGER_KIND")
        return p.LEDGER/(plan.digest+"."+suffix+".json")

    def _record(self,plan,suffix,row):
        self.mutation_boundary()
        path=self._path(plan,suffix);raw=p.canonical(row)
        need(len(raw)<=16_000_000,"LEDGER_BOUND")
        if os.path.lexists(path):
            need(install.read(path,0,0o400,maximum=16_000_000)==raw,"IMMUTABLE_LEDGER_CONFLICT")
        else:install.write_root(path,None,raw,0o400)

    def retain_intent(self,row):
        plan,reference=restore_intent(row)
        need(self.plan==plan and self._own_refresh==dict(reference=reference,scope_sha256=plan.digest),
             "HOST_ORIGINAL_CLAIM")
        self._record(plan,"intent",row)

    def retained_intent(self,plan):
        row=document(install.read(self._path(plan,"intent"),0,0o400,maximum=16_000_000),16_000_000)
        actual,_=restore_intent(row)
        need(actual==plan,"RETAINED_PLAN_CHANGED")
        return row

    def pause_listener(self):
        self.mutation_boundary();self.retained_intent(self.plan)
        if install.state(p.UNITS[1])=="active":install.systemctl("stop",p.UNITS[1])
        need(install.state(p.UNITS[1])=="inactive","LISTENER_NOT_PAUSED")

    def resume_listener(self):
        self.mutation_boundary()
        install.systemctl("start",p.UNITS[1])
        need(install.state(p.UNITS[1])=="active","LISTENER_NOT_RESTORED")

    def stage_generation(self,plan):
        self.mutation_boundary();self.retained_intent(plan)
        need(install.state(p.UNITS[1])=="inactive","LISTENER_NOT_PAUSED")
        # The separately admitted fixed service sandbox must already allow
        # this one directory. This transaction never changes its unit or mounts.
        install.root_dir(GENERATIONS)
        need(self._staged(plan.target,plan.source)==plan.staged_before,"STAGED_BEFORE_CHANGED")
        parents={parent for name in plan.source for parent in (plan.target/name).parents
                 if parent==plan.target or plan.target in parent.parents}
        for path in sorted(parents,key=lambda item:(len(item.parts),str(item))):
            if not os.path.lexists(path):
                path.mkdir(mode=0o755);os.chmod(path,0o755);install.sync(path.parent)
            install.root_dir(path)
            need(stat.S_IMODE(path.stat().st_mode)==0o755,"IMMUTABLE_GENERATION_DIRECTORY_MODE")
        for name,raw in sorted(plan.source.items()):
            if plan.staged_before[name] is None:install.write_root(plan.target/name,None,raw,0o444)
            else:need(install.read(plan.target/name,0,0o444)==raw,"IMMUTABLE_STAGED_FILE_CHANGED")

    def verify_generation(self,plan):
        from tools.owner_objective_maintenance_anchor import pinned_bytes
        need(install.read(BOOTSTRAP_PINS,0,0o400)==plan.bootstrap_pins,"BOOTSTRAP_CHANGED")
        verified_bundle(BOOTSTRAP_ROOT,validate_bootstrap(document(plan.bootstrap_pins)),pinned_bytes)
        verified_bundle(plan.target,validate_generation(document(plan.after_pins),plan.bootstrap_pins),pinned_bytes)

    def select_generation(self,before,after):
        self.mutation_boundary()
        need((before,after)==(self.plan.before_pins,self.plan.after_pins)
             and install.state(p.UNITS[1])=="inactive","EXACT_PIN_SELECTION")
        install.write_root(p.ANCHOR_CONFIG,before,after,0o400)

    def _unchanged(self,plan):
        need(self._protected(document(plan.native_config))==plan.evidence["protected_files"],"PROTECTED_STATE_CHANGED")
        need(self.native_observation()==plan.evidence["native"] and self.gates()==plan.evidence["gates"],
             "NATIVE_STATE_CHANGED")

    def verify_selected_candidate(self,plan):
        self.verify_generation(plan)
        need(install.read(p.ANCHOR_CONFIG,0,0o400)==plan.after_pins,"SELECTED_PINS_CHANGED")
        self._unchanged(plan)
        proof=document(install.run("/usr/bin/python3","-I","-B",str(plan.target/ENTRY),"generation-proof",timeout=180))
        need(proof==generation_proof(document(plan.after_pins)),"CANDIDATE_PROCESS_PROOF")

    def executing_selected_generation(self,plan):
        from tools import owner_objective_maintenance_anchor as anchor
        pins,_=anchor.verify_anchor()
        return (Path(anchor.__file__).resolve()==plan.target/ENTRY and p.canonical(pins)==plan.after_pins
                and not getattr(anchor,"RECOVERY_ONLY",False) and anchor.state_is_own_executor(p))

    def retain_ready(self,plan,reference):
        self._record(plan,"ready",dict(status="anchor_successor_ready_verified",scope_sha256=plan.digest,
                                       teams_claim=reference))

    def ready_retained(self,plan,reference):
        path=self._path(plan,"ready")
        if not os.path.lexists(path):return False
        need(document(install.read(path,0,0o400))==dict(status="anchor_successor_ready_verified",
            scope_sha256=plan.digest,teams_claim=reference),"READY_ORIGINAL_SCOPE")
        return True

    def restore_generation(self,plan):
        self.mutation_boundary()
        reference=self.retained_intent(plan)["teams_claim"]
        need(not self.ready_retained(plan,reference),"COMMITTED_GENERATION_CANNOT_ROLL_BACK")
        current=install.read(p.ANCHOR_CONFIG,0,0o400)
        need(current in (plan.before_pins,plan.after_pins),"FOREIGN_ACTIVE_PINS")
        # Keep every staged artifact for audit. Only the exact active selector
        # is restored; a crashed temporary file is never adopted or deleted.
        from tools.owner_objective_maintenance_anchor import pinned_bytes
        before=validate_generation(document(plan.before_pins),plan.bootstrap_pins)
        verified_bundle(generation_root(before),before,pinned_bytes)
        if current!=plan.before_pins:install.write_root(p.ANCHOR_CONFIG,current,plan.before_pins,0o400)
        self._unchanged(plan)

    def retain_result(self,plan,reference,status):
        need(status in ("anchor_successor_verified","anchor_successor_rollback_verified"),"RESULT_STATUS")
        self._record(plan,"result",dict(status=status,scope_sha256=plan.digest,teams_claim=reference))

    def readback(self,plan,reference):
        need(self.retained_intent(plan)["teams_claim"]==reference and self.ready_retained(plan,reference)
             and self.executing_selected_generation(plan),"ACTUAL_SELECTED_EXECUTOR_REQUIRED")
        need(document(install.read(self._path(plan,"result"),0,0o400))==dict(status="anchor_successor_verified",
             scope_sha256=plan.digest,teams_claim=reference),"EXACT_SUCCESS_RESULT")
        self.verify_selected_candidate(plan)
        return native_receipt(plan,reference)


def generation_proof(pins):
    admitted_action(pins,ACTION,SCHEMA)
    return dict(status="verified",source_sha=pins["source_sha"],generation_id=pins["generation_id"],
                active_pins_sha256=p.hash_bytes(p.canonical(pins)),bootstrap_sha256=pins["bootstrap_sha256"])


def review_successor(candidate,reviewed,rollback_sha):
    host=AnchorSuccessorHost(candidate,reviewed);plan=host.inspect()
    need(document(plan.before_pins)["source_sha"]==rollback_sha,"REVIEW_ROLLBACK_GENERATION")
    reviewed_profile=profile(plan)
    return dict(scope=plan.scope(),profile=reviewed_profile.material(),profile_sha256=reviewed_profile.sha256)


def exact_before_scope(scope,*,handoff_absent=True):
    from tools.owner_objective_maintenance_anchor import verify_anchor
    pins,_=verify_anchor();admitted_action(pins,ACTION,SCHEMA)
    need(scope.get("action")==ACTION and scope.get("scope_schema_id")==SCHEMA
         and scope.get("active_pins_path")==str(p.ANCHOR_CONFIG)
         and scope.get("immutable_bootstrap_path")==str(BOOTSTRAP_PINS),"PREFLIGHT_SCOPE")
    digest=p.hash_bytes(p.canonical(scope))
    if os.path.lexists(p.LEDGER/(digest+".intent.json")):return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):return False
    return (p.hash_bytes(install.read(p.ANCHOR_CONFIG,0,0o400))==scope["active_pins_before_sha256"]
            and p.hash_bytes(install.read(BOOTSTRAP_PINS,0,0o400))==scope["immutable_bootstrap_sha256"])


def _historical_context(plan,pins):
    from tools.owner_objective_maintenance_anchor import context
    cfg,store,ports=context(p,pins)
    need(p.canonical(cfg)==p.canonical(document(plan.native_config))
         and install.read(p.OWNER_POLICY,0,0o444)==plan.owner_policy,"HISTORICAL_PROTECTED_IDENTITY")
    ports.update(registered_profiles=(profile(plan),),allowed_components=frozenset({"approval-infrastructure"}))
    return store,ports


def dispatch_successor_handoff(pins,body,*,host_factory=None,context_factory=None):
    """Original queue/claim, including cold-start recovery by the retained generation."""
    admitted_action(pins,ACTION,SCHEMA)
    need(set(body)=={"scope_sha256","reference"} and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]),"HANDOFF")
    reference_fields(body["reference"])
    host_factory=AnchorSuccessorHost if host_factory is None else host_factory
    context_factory=_historical_context if context_factory is None else context_factory
    path=p.LEDGER/(body["scope_sha256"]+".intent.json")
    row=None
    if os.path.lexists(path):
        row=document(install.read(path,0,0o400,maximum=16_000_000),16_000_000)
        plan,reference=restore_intent(row)
        need(plan.digest==body["scope_sha256"] and reference==body["reference"],"RETAINED_HANDOFF")
        host=host_factory(plan.source_sha,plan.reviewed_sha);host.plan=plan
        host._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
        store,ports=context_factory(plan,pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _,store,_=context(p,pins)
        offer=store.reviewed_offer("approval-infrastructure")
        need(offer is not None and offer["scope"].get("action")==ACTION
             and p.hash_bytes(p.canonical(offer["scope"]))==body["scope_sha256"],"EXACT_REVIEWED_OFFER")
        host=host_factory(offer["scope"]["source_sha"],offer["scope"]["reviewed_sha"])
        host._own_refresh=dict(reference=body["reference"],scope_sha256=body["scope_sha256"])
        plan=host.inspect()
        need(plan.scope()==offer["scope"] and profile(plan).material()==offer["profile"]
             and profile(plan).sha256==offer["profile_sha256"],"REVIEW_CHANGED")
        store,ports=context_factory(plan,pins)
    offer=store.reviewed_offer("approval-infrastructure")
    need(offer is not None and offer["scope"]==plan.scope() and offer["profile_sha256"]==profile(plan).sha256,
         "ORIGINAL_REVIEW_RETAINED")
    envelope=store._read(store._plan(body["reference"]["approval_id"])/"verified-decision.json")["signed_envelope"]
    decision=SignedAnchorSuccessorDecision(store=store,approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope,verify_ports=ports,clock=lambda:datetime.now(timezone.utc))
    reference,outcome=decision.retained(plan)
    need(reference==body["reference"],"ORIGINAL_SIGNED_CLAIM")
    if outcome is None:
        if row is None:
            with host.lock():
                outcome=store.complete_expired_unattempted(approval_id=reference["approval_id"],step_index=0,
                    at=datetime.now(timezone.utc),native_proof=lambda claim:exact_before_scope(plan.scope(),handoff_absent=False))
            if outcome is None:
                try:outcome=transact(plan,host=host,decision=decision)
                except BaseException:
                    result_path=host._path(plan,"result")
                    if not os.path.lexists(result_path):raise
                    result=document(install.read(result_path,0,0o400))
                    if result.get("status")!="anchor_successor_rollback_verified":raise
                    outcome=dict(status="anchor_successor_rollback_verified",scope_sha256=plan.digest)
        else:outcome=recover(row,host=host,decision=decision)
        if outcome["status"]=="anchor_successor_ready":
            return outcome  # caller execs the selected generation, same fixed MainPID
        if outcome["status"]=="anchor_successor_rollback_verified":
            with host.lock():
                host.restore_generation(plan)
                need(install.state(p.UNITS[1])=="active","ROLLBACK_LISTENER")
                raw=install.read(host._path(plan,"result"),0,0o400)
                need(document(raw)==dict(status="anchor_successor_rollback_verified",scope_sha256=plan.digest,
                                         teams_claim=reference),"EXACT_ROLLBACK_RESULT")
                outcome=store.complete_verified_rollback(approval_id=reference["approval_id"],step_index=0,
                    at=datetime.now(timezone.utc),native_proof=lambda claim:
                        p.hash_bytes(raw) if claim["claim_id"]==reference["claim_id"] else None)
    need(outcome["status"] in ("verified","verified_not_started","verified_rolled_back"),"TERMINAL_RECEIPT")
    host.mutation_boundary()
    need(document(install.read(p.ANCHOR_HANDOFF,0,0o400))==body,"HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink();install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
