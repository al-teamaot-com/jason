"""Two exact, dormant JSON policy transactions in the existing Root queue.

Publication writes one fixed selection file and grants nothing. Administration
enrollment writes its fixed policy/route/digest pins and two local manage grants.
Both require independently admitted named scopes and the original signed Owner
claim. Neither installs its own trust, activates a definition, promotes a
version, accepts a playbook, dispatches a provider, or selects arbitrary paths.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import re

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_authority_enrollment as a

CONTRACT=a.CONTRACT
COMPONENT=a.COMPONENT
CONSUMERS=a.CONSUMERS
SELECTION_ACTION="PUBLISH-EXACT-REGISTERED-JSON-SELECTION"
SELECTION_SCHEMA="registered-json-selection-v1"
ADMIN_ACTION="ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION"
ADMIN_SCHEMA="json-playbook-admin-enrollment-v1"
SELECTION_POLICY=p.PUBLIC/"registered-json-selection-policy.json"
ADMIN_POLICY=p.PUBLIC/"json-playbook-admin-actions.json"
SELECTION_ENV="JASON_REGISTERED_JSON_SHADOW_POLICY"
ADMIN_CAPABILITY="playbook.json.manage"
ADMIN_POLICY_SOURCE="config/json-playbook-admin-actions.example.json"
ADMIN_ROUTE_SOURCE="config/json-playbook-admin-approval-route.example.json"
ADMIN_SOURCE_FILES=(ADMIN_POLICY_SOURCE,ADMIN_ROUTE_SOURCE)
IMPLEMENTATION="tools/owner_objective_json_policy.py"
ROUTE_ID="json-playbook-administration-v1"
EXPECTED_ROUTE=dict(id=ROUTE_ID,approval_classes=["owner"],risk_levels=["critical"],
    data_classifications=["internal"],permission_modes=["execute"],requester_kinds=["service"],
    registry_metadata=dict(resource_types=["json_playbook"],operation=["manage"],json_playbook_admin=["true"]))
COMMON_TARGETS={p.APPROVAL_POLICY:(1000,0o600),p.CONFIG:(0,0o600),p.REGISTRATION:(0,0o444)}
EVIDENCE_FIELDS={"predecessor_scope","consumers","protected_files","native","gates","action_grants_absent",
    "action_contracts","selection_environment","selection_before","selection_after","consumer_baselines"}
HEALTH_FIELDS={"schema_version","status","loaded_policy_sha256","current_policy_sha256",
    "loaded_approval_policy_sha256","current_approval_policy_sha256","native_policy_sha256","contracts",
    "workflow_ready","process_id","effective_selection_path","required_selection_path","selection_status",
    "selection_bindings_sha256","registry_path","promotion_db"}


def need(value,code):
    if not value:raise PermissionError("JSON_POLICY_"+code)


def policy_bytes(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")


def selection_validation(policy,registry_records):
    """Shared consumer parser; also used by private fixtures, never a second schema."""
    from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
    raw=policy_bytes(policy)
    entries=ReviewedShadowPolicyFile.parse_bytes(raw)
    holds=ReviewedShadowPolicyFile.ticket_holds(entries)
    bindings=[dict(playbook_id=row.selection.playbook_id,version=row.selection.version,
        fingerprint=row.selection.fingerprint,client_id=row.selection.client_id,target_id=row.selection.target_id,
        allowed_read_capabilities=sorted(row.selection.allowed_read_capabilities),enabled=row.enabled,
        selector_context=dict(row.selector_context)) for row in entries]
    bindings.sort(key=lambda row:(row["playbook_id"],row["client_id"],row["target_id"]))
    result=dict(policy_sha256=p.hash_bytes(raw),bindings_sha256=p.hash_bytes(policy_bytes(bindings)),
        bindings=bindings,ticket_holds={str(key):value for key,value in sorted(holds.items())},
        versions=sorted(deepcopy(list(registry_records)),key=lambda row:(row["playbook_id"],row["version"])))
    _validate_selection_proof(policy,result)
    return result


def _validate_selection_proof(policy,proof):
    # Fresh production callers obtain this proof by running the one installed
    # shared parser in BOTH exact reviewed consumers. Recovery reads the same
    # immutable, originally signed Root observation without composing an app.
    need(isinstance(policy,dict) and isinstance(proof,dict) and set(proof)=={
        "policy_sha256","bindings_sha256","bindings","ticket_holds","versions"}
        and proof["policy_sha256"]==p.hash_bytes(policy_bytes(policy))
        and proof["bindings_sha256"]==p.hash_bytes(policy_bytes(proof["bindings"]))
        and isinstance(proof["bindings"],list) and isinstance(proof["versions"],list),"SHARED_SELECTION_PROOF")
    expected=[dict(row,allowed_read_capabilities=sorted(row["allowed_read_capabilities"])) for row in policy["entries"]]
    expected.sort(key=lambda row:(row["playbook_id"],row["client_id"],row["target_id"]))
    need(proof["bindings"]==expected,"EXACT_PARSED_SELECTION")
    need(all(isinstance(row[key],str) and row[key] and row[key].strip()==row[key]
        and not any(char in row[key] for char in ("*","?","[","]"))
        and not any(ord(char)<32 for char in row[key])
        for row in expected for key in ("playbook_id","version","client_id","target_id")),"EXACT_SELECTION_IDENTIFIERS")
    versions={}
    for row in proof["versions"]:
        need(isinstance(row,dict) and set(row)=={"playbook_id","version","fingerprint","created_by","created_at"}
             and all(isinstance(value,str) and value for value in row.values())
             and re.fullmatch(r"[0-9a-f]{64}",row["fingerprint"]),"IMMUTABLE_STAGED_VERSION")
        key=row["playbook_id"],row["version"]
        need(key not in versions,"DUPLICATE_STAGED_VERSION")
        versions[key]=row
    needed={(row["playbook_id"],row["version"]) for row in expected}
    need(set(versions)==needed and all(versions[(row["playbook_id"],row["version"])]["fingerprint"]==row["fingerprint"]
        for row in expected),"EXACT_STAGED_FINGERPRINT")
    holds={}
    for row in expected:
        context=row["selector_context"]
        if context.get("legacy_ticket_hold")=="true":
            need(context.get("target_type")=="ticket","EXACT_TICKET_HOLD")
            key=row["target_id"];value=int(row["client_id"])
            need(key not in holds or holds[key]==value,"HOLD_CLIENT_CONFLICT")
            holds[key]=value
    need(proof["ticket_holds"]==holds,"SHARED_HOLD_PROOF")
    return proof


def selection_environment(values):
    need(isinstance(values,dict) and set(values)==set(CONSUMERS),"EXACT_CONSUMER_ENVIRONMENT")
    for value in values.values():
        need(isinstance(value,dict) and set(value)=={"present","value"} and type(value["present"]) is bool
             and ((value["present"] and value["value"]==str(SELECTION_POLICY))
                  or (not value["present"] and value["value"] is None)),"FIXED_SELECTION_ENVIRONMENT")


@dataclass(frozen=True)
class _JsonPolicyPlan:
    source_sha:str
    reviewed_sha:str
    baselines:dict
    files:tuple[p.FileChange,...]
    grants:tuple[dict,...]
    preserved_grants:tuple[dict,...]
    owner_policy:bytes
    subject:dict
    source:dict
    evidence:dict

    def scope(self):
        action,schema=action_for(self);owner=a.owner_from(self.owner_policy)
        value=dict(action=action,scope_schema_id=schema,capability_name=CONTRACT[0],capability_version=CONTRACT[1],
            source_sha=self.source_sha,reviewed_sha=self.reviewed_sha,files=[file.scope() for file in self.files],
            baseline_sha256={str(path):None if raw is None else p.hash_bytes(raw) for path,raw in self.baselines.items()},
            grants=list(self.grants),grants_preserved=list(self.preserved_grants),
            source_sha256={name:p.hash_bytes(raw) for name,raw in self.source.items()},
            selection_before=self.evidence["selection_before"],selection_after=self.evidence["selection_after"],
            owner_policy_sha256=p.hash_bytes(self.owner_policy),owner_principal=owner.owner_principal,
            owner_oid=owner.owner_oid,organization_id=owner.organization,tenant_id=owner.tenant,
            requester=self.subject,observed=self.evidence,authority_database=str(p.AUTHORITY),
            activation_ledger=str(p.LEDGER),temporarily_paused_listeners=[p.UNITS[1]],
            same_container_reload=self.evidence["consumers"],stop_timeout_seconds=30,readiness_timeout_seconds=180,
            provider_mutations_allowed=False,provider_grants_created=False,playbook_activation_allowed=False,
            version_promotion_allowed=False,operational_acceptance_allowed=False,independent_boundary_update_allowed=False,
            standing_local_manage_grants=type(self) is JsonAdminEnrollmentPlan,
            rollback="restore-exact-files-and-revoke-only-this-transaction-local-grants")
        if type(self) is JsonSelectionPublicationPlan:
            value["selection_policy"]=a.document(self.source["selection_policy"],131072)
        return value

    @property
    def digest(self):return p.hash_bytes(p.canonical(self.scope()))


@dataclass(frozen=True)
class JsonSelectionPublicationPlan(_JsonPolicyPlan):pass


@dataclass(frozen=True)
class JsonAdminEnrollmentPlan(_JsonPolicyPlan):pass


def action_for(plan):
    if type(plan) is JsonSelectionPublicationPlan:return SELECTION_ACTION,SELECTION_SCHEMA
    if type(plan) is JsonAdminEnrollmentPlan:return ADMIN_ACTION,ADMIN_SCHEMA
    raise PermissionError("JSON_POLICY_EXACT_PLAN_TYPE")


def targets(plan):
    action_for(plan)
    return ({SELECTION_POLICY:(0,0o444)} if type(plan) is JsonSelectionPublicationPlan
            else {**COMMON_TARGETS,ADMIN_POLICY:(0,0o444)})


def _baseline(*,source_sha,reviewed_sha,observed,owner_policy,subject,grants,evidence,policy_path):
    need(all(isinstance(value,str) and re.fullmatch(r"[0-9a-f]{40}",value)
             for value in (source_sha,reviewed_sha)),"EXACT_REVIEWED_SOURCE")
    need(set(observed)==set(COMMON_TARGETS)|{policy_path},"EXACT_BASELINE_PATHS")
    owner=a.owner_from(owner_policy);cfg=a.document(observed[p.CONFIG]);reg=a.document(observed[p.REGISTRATION])
    need(cfg.get("enabled") is True and cfg.get("schema_version")=="2.0"
         and cfg.get("operations")==list(p.MAINTENANCE_OPERATIONS)
         and cfg.get("maintenance_contract_version")=="2.0.0" and reg==p.registration_for(cfg)
         and cfg.get("policy_digest")==p.hash_bytes(observed[p.APPROVAL_POLICY])
         and cfg.get("owner_identity_id")==owner.owner_principal and cfg.get("owner_oid")==owner.owner_oid
         and cfg.get("tenant_id")==owner.tenant and cfg.get("policy_path")==str(p.APPROVAL_POLICY)
         and cfg.get("authority_db")==str(p.AUTHORITY) and cfg.get("bindings_db")==str(p.BINDINGS)
         and cfg.get("activation_path")==str(p.REGISTRATION),"REGISTERED_V2_BASELINE")
    need(isinstance(subject,dict) and subject.get("identity_id")==cfg["requester_identity_id"]
         and subject.get("identity_type")=="service" and subject.get("organization_id")==owner.organization
         and subject.get("status")=="active" and subject.get("client_id") is None
         and subject["identity_id"]!=owner.owner_principal,"NONSELF_SERVICE_REQUESTER")
    need(isinstance(grants,tuple) and len(grants)==len(cfg["required_grants_sha256"])
         and {row["grant_id"]:p.hash_bytes(p.canonical(row)) for row in grants}==cfg["required_grants_sha256"]
         and all(row["status"]=="active" and row["capability"]!=ADMIN_CAPABILITY for row in grants),"PRESERVED_NATIVE_GRANTS")
    need(isinstance(evidence,dict) and set(evidence)==EVIDENCE_FIELDS
         and re.fullmatch(r"[0-9a-f]{64}",evidence["predecessor_scope"])
         and set(evidence["consumers"])==set(evidence["consumer_baselines"])==set(CONSUMERS),"EXACT_REVIEW_EVIDENCE")
    selection_environment(evidence["selection_environment"])
    for name,row in evidence["consumers"].items():
        need(set(row)=={"container_id","image_id","revision_sha"}
             and re.fullmatch(r"[0-9a-f]{64}",row["container_id"])
             and re.fullmatch(r"sha256:[0-9a-f]{64}",row["image_id"])
             and row["revision_sha"]==source_sha,"SAME_REVIEWED_CONSUMERS")
        health=evidence["consumer_baselines"][name]
        need(isinstance(health,dict) and set(health)==HEALTH_FIELDS
             and health["schema_version"]=="1.0" and health["status"] in ("ready","inactive")
             and health["loaded_approval_policy_sha256"]==health["current_approval_policy_sha256"]
                 ==health["native_policy_sha256"]==cfg["policy_digest"]
             and health["required_selection_path"]==str(SELECTION_POLICY)
             and type(health["process_id"]) is int and health["process_id"]>0,"CURRENT_ACTUAL_CONSUMER_BASELINE")
    return owner,cfg,reg


def build_selection_plan(*,source_sha,reviewed_sha,observed,selection_policy,owner_policy,subject,grants,evidence):
    _baseline(source_sha=source_sha,reviewed_sha=reviewed_sha,observed=observed,owner_policy=owner_policy,
        subject=subject,grants=grants,evidence=evidence,policy_path=SELECTION_POLICY)
    raw=policy_bytes(selection_policy)
    need(0<len(raw)<=131072 and evidence["action_grants_absent"] is False and evidence["action_contracts"]==[],
         "PUBLICATION_HAS_NO_GRANT_SCOPE")
    after=_validate_selection_proof(selection_policy,evidence["selection_after"])
    before=observed[SELECTION_POLICY]
    need(before!=raw,"SELECTION_CHANGE_REQUIRED")
    if before is None:
        need(evidence["selection_before"] is None and all(
            row["enabled"] is False and (row["selector_context"].get("target_type")!="ticket"
                or row["selector_context"].get("legacy_ticket_hold")=="true") for row in after["bindings"]),
            "INITIAL_SELECTION_DISABLED_AND_HELD")
        if not after["bindings"]:
            need(selection_policy=={"schema_version":"1.0","organization_id":"aot","entries":[]}
                 and after["ticket_holds"]=={} and after["versions"]==[], "EXACT_INITIAL_EMPTY_FOUNDATION")
        need(all(row["status"]=="inactive" and row["selection_bindings_sha256"] is None and (
            (row["selection_status"]=="not_loaded" and row["effective_selection_path"] is None)
            or (row["selection_status"]=="unavailable" and row["effective_selection_path"]==str(SELECTION_POLICY)))
                 for row in evidence["consumer_baselines"].values()),
             "INITIAL_SELECTION_NOT_PRELOADED")
    else:
        _validate_selection_proof(a.document(before,131072),evidence["selection_before"])
        for row in evidence["consumer_baselines"].values():
            need(row["selection_status"]=="ready" and row["effective_selection_path"]==str(SELECTION_POLICY)
                 and row["selection_bindings_sha256"]==evidence["selection_before"]["bindings_sha256"],
                 "EXISTING_SELECTION_ACTUALLY_LOADED")
    return JsonSelectionPublicationPlan(source_sha,reviewed_sha,deepcopy(observed),
        (p.FileChange(SELECTION_POLICY,0,0o444,before,raw),),(),deepcopy(grants),owner_policy,deepcopy(subject),
        {"selection_policy":raw},deepcopy(evidence))


def _enabled_admin_policy(raw):
    value=a.document(raw,32768)
    need(set(value)=={"schema_version","policy_version","enabled","organization_id","maximum_promotion_seconds","allowed_lifecycles"}
         and value["schema_version"]=="1.0" and value["enabled"] is False and value["organization_id"]=="aot"
         and isinstance(value["policy_version"],str) and 0<len(value["policy_version"])<=128
         and type(value["maximum_promotion_seconds"]) is int and 60<=value["maximum_promotion_seconds"]<=86400
         and isinstance(value["allowed_lifecycles"],list) and value["allowed_lifecycles"]
         and len(set(value["allowed_lifecycles"]))==len(value["allowed_lifecycles"])
         and set(value["allowed_lifecycles"])<={"pilot","production"},"EXACT_FINITE_ADMIN_POLICY")
    return policy_bytes(dict(value,enabled=True))


def build_admin_plan(*,source_sha,reviewed_sha,observed,source,owner_policy,subject,grants,evidence):
    owner,cfg,reg=_baseline(source_sha=source_sha,reviewed_sha=reviewed_sha,observed=observed,owner_policy=owner_policy,
        subject=subject,grants=grants,evidence=evidence,policy_path=ADMIN_POLICY)
    need(observed[ADMIN_POLICY] is None and set(source)==set(ADMIN_SOURCE_FILES)
         and a.document(source[ADMIN_ROUTE_SOURCE],8192)==EXPECTED_ROUTE
         and evidence["action_grants_absent"] is True,"INITIAL_FIXED_ADMIN_ENROLLMENT")
    contracts=evidence["action_contracts"]
    need(isinstance(contracts,list) and len(contracts)==1 and set(contracts[0])=={"name","version","contract_token"}
         and contracts[0]["name"]==ADMIN_CAPABILITY and contracts[0]["version"]=="1.0.0"
         and re.fullmatch(r"approval-contract-sha256:[0-9a-f]{64}",contracts[0]["contract_token"]),"EXACT_LOCAL_MANAGE_CONTRACT")
    selection=evidence["selection_before"]
    need(selection is not None and selection==evidence["selection_after"],"PREPUBLISHED_SELECTION_REQUIRED")
    for health in evidence["consumer_baselines"].values():
        need(health["status"]=="inactive" and health["contracts"]==[] and health["workflow_ready"] is False
             and health["loaded_policy_sha256"] is None and health["current_policy_sha256"] is None
             and health["selection_status"]=="ready" and health["effective_selection_path"]==str(SELECTION_POLICY)
             and health["selection_bindings_sha256"]==selection["bindings_sha256"],"INACTIVE_ADMIN_READY_SELECTION")
    after_policy=_enabled_admin_policy(source[ADMIN_POLICY_SOURCE])
    shared=a.document(observed[p.APPROVAL_POLICY]);org=shared["organizations"][owner.organization]
    service=org["service_requesters"][subject["identity_id"]]
    need(shared.get("schema_version")=="2.0" and shared.get("enabled") is True
         and org["class_roles"]["owner"]==["owner"] and org["role_members"]["owner"]==[owner.owner_principal]
         and org["max_risk"]==3 and org["production_allowed"] is True and org["request_retention_allowed"] is True
         and owner.owner_principal not in org["disabled_principals"] and subject["identity_id"] not in org["disabled_principals"]
         and service["microsoft_tenant_id"]==owner.tenant and service["client_ids"]==[None]
         and ROUTE_ID not in service["route_ids"] and all(row["id"]!=ROUTE_ID for row in org["routes"]),"EXACT_OWNER_SERVICE_ROUTE")
    org["routes"].append(deepcopy(EXPECTED_ROUTE));service["route_ids"].append(ROUTE_ID)
    shared["policy_version"]+="+json-playbook-administration-v1"
    after_shared=p.canonical(shared);after_cfg=dict(cfg,policy_digest=p.hash_bytes(after_shared))
    after={p.APPROVAL_POLICY:after_shared,p.CONFIG:p.canonical(after_cfg),
           p.REGISTRATION:p.canonical(dict(reg,policy_digest=after_cfg["policy_digest"])),ADMIN_POLICY:after_policy}
    files=tuple(p.FileChange(path,*mode,observed[path],after[path]) for path,mode in {**COMMON_TARGETS,ADMIN_POLICY:(0,0o444)}.items())
    seed=p.hash_bytes(p.canonical(dict(schema=ADMIN_SCHEMA,source_sha=source_sha,policy_sha256=p.hash_bytes(after_policy),
        before_config_sha256=p.hash_bytes(observed[p.CONFIG]),review_evidence=evidence,owner=owner.owner_principal,
        requester=subject["identity_id"])))
    new=tuple(dict(grant_id="json-admin-v1-"+p.hash_bytes((seed+"|"+principal).encode())[:32],subject_id=principal,
        capability=ADMIN_CAPABILITY,organization_id=owner.organization,client_id=None,permission="execute",
        approval_required=principal==subject["identity_id"],effective_from=None,effective_until=None,status="active")
        for principal in (owner.owner_principal,subject["identity_id"]))
    return JsonAdminEnrollmentPlan(source_sha,reviewed_sha,deepcopy(observed),files,new,deepcopy(grants),
        owner_policy,deepcopy(subject),dict(source),deepcopy(evidence))


def validate_plan(plan):
    action_for(plan)
    common=dict(source_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,observed=plan.baselines,
        owner_policy=plan.owner_policy,subject=plan.subject,grants=plan.preserved_grants,evidence=plan.evidence)
    rebuilt=(build_selection_plan(**common,selection_policy=a.document(plan.source["selection_policy"],131072))
        if type(plan) is JsonSelectionPublicationPlan else build_admin_plan(**common,source=plan.source))
    need(rebuilt==plan,"EXACT_REBUILT_PLAN")
    return plan


def _selection_diff(plan):
    before=plan.evidence["selection_before"]
    old={(row["playbook_id"],row["client_id"],row["target_id"]):row for row in ([] if before is None else before["bindings"])}
    new={(row["playbook_id"],row["client_id"],row["target_id"]):row for row in plan.evidence["selection_after"]["bindings"]}
    lines=[]
    show=lambda value:policy_bytes(value).decode()
    def transition(left,right):return show(left) if left==right else show(left)+" -> "+show(right)
    def context_transition(left,right):
        if not isinstance(left,dict) or not isinstance(right,dict) or left==right:
            return transition(left,right)
        # Keep every named field, rendering only its changed value twice.
        # Context values are strings under the shared selection parser.
        fields=[]
        for name in sorted(set(left)|set(right)):
            before="ABSENT" if name not in left else show(left[name])
            after="ABSENT" if name not in right else show(right[name])
            fields.append(show(name)+":"+(before if before==after else before+" -> "+after))
        return "{"+",".join(fields)+"}"
    for key in sorted(set(old)|set(new)):
        left,right=old.get(key),new.get(key)
        if left==right:continue
        verb="ADD" if left is None else "REMOVE" if right is None else "CHANGE"
        values=[]
        for name in ("version","fingerprint","enabled","allowed_read_capabilities","selector_context"):
            x=None if left is None else left[name];y=None if right is None else right[name]
            label={"allowed_read_capabilities":"reads","selector_context":"context"}.get(name,name)
            rendered=(show(y) if left is None else show(x) if right is None else
                      context_transition(x,y) if name=="selector_context" else transition(x,y))
            values.append(label+"="+rendered)
        lines.append(verb+" playbook="+key[0]+" client="+key[1]+" target="+key[2]+": "+"; ".join(values))
    if before is None and not new:
        return "CREATE policy: absent -> empty; selected entries=0; legacy ticket holds=0."
    need(bool(lines),"SEMANTIC_SELECTION_CHANGE_REQUIRED")
    return ". ".join(lines)


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan);action,schema=action_for(plan);cfg=a.document(plan.baselines[p.CONFIG])
    args=dict(component_id=COMPONENT,candidate_sha=plan.source_sha,rollback_sha=cfg["source_sha"],
        scope_sha256=plan.digest,manifest_sha256=plan.digest,action_id=action,scope_schema_id=schema)
    if type(plan) is JsonSelectionPublicationPlan:
        args["selection_policy_sha256"]=p.hash_bytes(plan.files[0].after)
        title="Publish the exact JSON worker selection"
        impact="Publish selection; reload the same Runtime/MCP containers. "+_selection_diff(plan)
        exclusions="No grants, provider calls, activation, promotion or acceptance. Enabled selection remains subject to existing per-operation authority; disabled ticket selections retain their explicit legacy holds."
    else:
        title="Enable approved JSON lifecycle and promotion requests"
        impact="Install the exact JSON administration policy and Owner route, two local playbook.json.manage grants, and matching native policy-digest pins. Reload the same Runtime and MCP containers and verify the actually loaded workflow and prepublished selection."
        exclusions="No provider grants, activation, promotion, acceptance or selection change. Each later lifecycle or finite version promotion requires its own exact original signed Owner decision."
    need(len(impact)<=800 and len(p.canonical(plan.scope()))<=160000,"OWNER_REVIEW_TOO_LARGE")
    return ReviewedNativeProfile(COMPONENT,cfg["policy_digest"],title,impact,exclusions,
        ({"capability_name":CONTRACT[0],"capability_version":CONTRACT[1],"arguments":args},),maximum_lifetime_seconds=900)


def admission(pins,plan_or_pair):
    from tools.owner_objective_anchor_successor import admitted_action
    pair=plan_or_pair if isinstance(plan_or_pair,tuple) else action_for(plan_or_pair)
    need(pair in ((SELECTION_ACTION,SELECTION_SCHEMA),(ADMIN_ACTION,ADMIN_SCHEMA)),"FIXED_TYPED_ACTION")
    need(IMPLEMENTATION in pins.get("files_sha256",{}),"INDEPENDENT_TYPED_IMPLEMENTATION_REQUIRED")
    return admitted_action(pins,*pair)


class SignedJsonPolicyDecision(a.SignedAuthorityEnrollmentDecision):
    _profile=staticmethod(profile)
    def authorize(self,plan,*,boundary_pins,native_preflight):
        admission(boundary_pins,plan)
        return super().authorize(plan,boundary_pins=boundary_pins,native_preflight=native_preflight)


def retained_intent(plan,reference):
    validate_plan(plan);a.reference_fields(reference)
    encode=lambda raw:None if raw is None else base64.b64encode(raw).decode()
    return dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=a.owner_from(plan.owner_policy).owner_oid,
        authority_kind="verified_original_teams_plan",teams_claim=reference,owner_policy=encode(plan.owner_policy),
        baselines={str(path):encode(raw) for path,raw in plan.baselines.items()},
        source={name:encode(raw) for name,raw in plan.source.items()})


def restore_intent(row):
    need(isinstance(row,dict) and set(row)=={"scope","scope_sha256","owner_oid","authority_kind","teams_claim",
        "owner_policy","baselines","source"} and row["authority_kind"]=="verified_original_teams_plan","RETAINED_INTENT")
    scope=row["scope"];pair=scope.get("action"),scope.get("scope_schema_id")
    need(pair in ((SELECTION_ACTION,SELECTION_SCHEMA),(ADMIN_ACTION,ADMIN_SCHEMA))
         and row["scope_sha256"]==p.hash_bytes(p.canonical(scope)),"RETAINED_EXACT_SCOPE")
    decode=lambda raw:None if raw is None else base64.b64decode(raw,validate=True)
    source={key:decode(raw) for key,raw in row["source"].items()}
    common=dict(source_sha=scope["source_sha"],reviewed_sha=scope["reviewed_sha"],
        observed={Path(path):decode(raw) for path,raw in row["baselines"].items()},owner_policy=decode(row["owner_policy"]),
        subject=scope["requester"],grants=tuple(scope["grants_preserved"]),evidence=scope["observed"])
    plan=(build_selection_plan(**common,selection_policy=a.document(source["selection_policy"],131072))
        if pair==(SELECTION_ACTION,SELECTION_SCHEMA) else build_admin_plan(**common,source=source))
    need(retained_intent(plan,row["teams_claim"])==row,"RETAINED_MATERIAL_CHANGED")
    return plan,row["teams_claim"]


def audit_event(plan, reference, grant, operation):
    a.reference_fields(reference)
    need(operation in ("create", "rollback"), "GRANT_OPERATION")
    owner = a.owner_from(plan.owner_policy)
    return dict(event_type="json_playbook_admin_enrollment_" + operation,
        correlation_id=reference["claim_id"], principal_id=owner.owner_principal,
        organization_id=owner.organization, capability=grant["capability"], outcome="succeeded",
        reason_codes=[plan.digest, reference["approval_id"], reference["plan_fingerprint"],
                      reference["owner_evidence_sha256"], grant["grant_id"], p.hash_bytes(p.canonical(grant))])


def audit_present(db, event):
    columns = ("event_type", "correlation_id", "principal_id", "organization_id", "capability", "outcome")
    rows = db.execute("SELECT reason_codes FROM authority_audit WHERE " +
                      " AND ".join(k + "=?" for k in columns), tuple(event[k] for k in columns)).fetchall()
    return any(json.loads(row[0]) == event["reason_codes"] for row in rows)


def grant_transition(db, plan, reference, *, rollback=False):
    """One transaction for both fixed manage grants and their existing canonical audit.

    The independently authorized host supplies this same canonical DB connection
    under its existing UID. This primitive is not an approval or a dispatch path.
    A rollback retains revocation tombstones; no grant can ever be reactivated.
    """
    validate_plan(plan); a.reference_fields(reference)
    need(type(plan) is JsonAdminEnrollmentPlan, "PUBLICATION_CANNOT_MUTATE_GRANTS")
    need(type(rollback) is bool and not db.in_transaction
         and db.execute("PRAGMA query_only").fetchone()[0] == 0, "WRITABLE_IDLE_CANONICAL_DB")
    db.execute("BEGIN IMMEDIATE")
    try:
        rows = []; states = []
        for grant in plan.preserved_grants:
            saved = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?", (grant["grant_id"],)).fetchone()
            need(saved is not None and json.loads(saved[0]) == grant, "PRESERVED_GRANT_CHANGED")
        for grant in plan.grants:
            row = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?", (grant["grant_id"],)).fetchone()
            current = None if row is None else json.loads(row[0])
            created = audit_event(plan, reference, grant, "create")
            create_proof = audit_present(db, created)
            rollback_proof = audit_present(db, audit_event(plan, reference, grant, "rollback"))
            states.append("absent" if current is None else current.get("status"))
            if rollback:
                need(current in (None, grant, dict(grant, status="revoked")), "FOREIGN_GRANT_ROLLBACK")
                need((current is None and not create_proof) or (current is not None and create_proof),
                     "ROLLBACK_EXACT_CREATE_AUDIT")
                event = audit_event(plan, reference, grant, "rollback")
                if current is None:
                    need(not audit_present(db, event), "ABSENT_ROLLBACK_CONFLICT")
                    continue
                if current["status"] == "revoked":
                    need(audit_present(db, event), "FOREIGN_REVOCATION")
                    continue
                desired = dict(grant, status="revoked")
            else:
                need(((current is None and not create_proof) or (current == grant and create_proof))
                     and not rollback_proof, "ABSENT_OR_EXACT_COMMITTED_GRANT")
                if current is not None:
                    continue
                # No preexisting active authority on either local action may be
                # adopted, widened, or relabeled as this original decision.
                for raw, in db.execute("SELECT payload FROM authority_grants WHERE subject_id=?", (grant["subject_id"],)):
                    other = json.loads(raw)
                    need(not (other.get("capability") == grant["capability"]
                              and other.get("status") == "active"), "EXISTING_ACTION_AUTHORITY")
                event, desired = created, grant
            rows.append((grant, desired, event, current))
        # A successful atomic two-row transaction cannot leave a mixed batch.
        # Never repair foreign deletion/partial evidence by recreating grants.
        need(len(set(states)) == 1, "ATOMIC_GRANT_BATCH_CHANGED")
        # Validate the entire batch before its first INSERT/UPDATE.
        for grant, desired, event, current in rows:
            if current is None:
                db.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
                           (grant["grant_id"], grant["subject_id"], p.canonical(desired).decode()))
            else:
                db.execute("UPDATE authority_grants SET payload=? WHERE grant_id=?",
                           (p.canonical(desired).decode(), grant["grant_id"]))
            cols = ("event_type", "correlation_id", "principal_id", "organization_id", "capability", "outcome")
            db.execute("INSERT INTO authority_audit(" + ",".join(cols) + ",reason_codes) VALUES (?,?,?,?,?,?,?)",
                       tuple(event[k] for k in cols) + (json.dumps(event["reason_codes"]),))
        db.commit()
        return len(rows)
    except BaseException:
        db.rollback()
        raise


def verify_grants(db, plan, reference, *, after):
    for grant in plan.grants:
        row = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?", (grant["grant_id"],)).fetchone()
        value = None if row is None else json.loads(row[0])
        if after:
            need(value == grant and audit_present(db, audit_event(plan, reference, grant, "create"))
                 and not audit_present(db, audit_event(plan, reference, grant, "rollback")),
                 "COMMITTED_GRANT_AND_AUDIT")
        else:
            need((value is None and not audit_present(db, audit_event(plan, reference, grant, "create"))
                  and not audit_present(db, audit_event(plan, reference, grant, "rollback")))
                 or (value == dict(grant, status="revoked")
                 and audit_present(db, audit_event(plan, reference, grant, "create"))
                 and audit_present(db, audit_event(plan, reference, grant, "rollback"))), "ROLLBACK_GRANT_PROOF")
    for grant in plan.preserved_grants:
        row = db.execute("SELECT payload FROM authority_grants WHERE grant_id=?", (grant["grant_id"],)).fetchone()
        need(row is not None and json.loads(row[0]) == grant, "PRESERVED_GRANT_CHANGED")


def verify_loaded_readbacks(plan,readbacks,*,after=True):
    validate_plan(plan)
    need(isinstance(readbacks,dict) and set(readbacks)==set(CONSUMERS),"ACTUAL_LOADED_CONSUMERS")
    proof=plan.evidence["selection_after"] if after else plan.evidence["selection_before"]
    shared=next((f.after if after else f.before for f in plan.files if f.path==p.APPROVAL_POLICY),
                plan.baselines[p.APPROVAL_POLICY])
    for name,row in readbacks.items():
        need(isinstance(row,dict) and set(row)=={"container_id","image_id","revision_sha","healthy","json_playbook_admin_enrollment"}
             and {key:row[key] for key in ("container_id","image_id","revision_sha")}==plan.evidence["consumers"][name]
             and row["healthy"] is True,"EXACT_RUNNING_CONSUMER")
        health=row["json_playbook_admin_enrollment"]
        need(isinstance(health,dict) and set(health)==HEALTH_FIELDS and health["schema_version"]=="1.0"
             and type(health["process_id"]) is int and health["process_id"]>0
             and health["required_selection_path"]==str(SELECTION_POLICY)
             and health["loaded_approval_policy_sha256"]==health["current_approval_policy_sha256"]
                 ==health["native_policy_sha256"]==p.hash_bytes(shared),"ACTUAL_LOADED_POLICY_PINS")
        if proof is None:
            baseline=plan.evidence["consumer_baselines"][name]
            need(health["selection_status"]==baseline["selection_status"]
                 and health["effective_selection_path"]==baseline["effective_selection_path"]
                 and health["selection_bindings_sha256"] is None,"RESTORED_ABSENT_SELECTION")
        else:
            need(health["selection_status"]=="ready" and health["effective_selection_path"]==str(SELECTION_POLICY)
                 and health["selection_bindings_sha256"]==proof["bindings_sha256"],"ACTUAL_LOADED_SELECTION")
        if type(plan) is JsonAdminEnrollmentPlan and after:
            raw=next(file.after for file in plan.files if file.path==ADMIN_POLICY)
            need(health["status"]=="ready" and health["workflow_ready"] is True
                 and health["loaded_policy_sha256"]==health["current_policy_sha256"]==p.hash_bytes(raw)
                 and health["contracts"]==plan.evidence["action_contracts"],"ACTUAL_LOADED_MANAGE_WORKFLOW")
        else:
            baseline=plan.evidence["consumer_baselines"][name]
            keys=("status","loaded_policy_sha256","current_policy_sha256","contracts","workflow_ready")
            need({key:health[key] for key in keys}=={key:baseline[key] for key in keys},"UNCHANGED_LOCAL_ADMINISTRATION")
    return deepcopy(readbacks)


def transact(plan,*,host,decision):
    validate_plan(plan)
    need(type(decision) is SignedJsonPolicyDecision,"ORIGINAL_SIGNED_OWNER_REQUIRED")
    with host.lock():
        reference=decision.authorize(plan,boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref:host.inspect_for_teams(plan,ref)==plan)
        host.retain_intent(retained_intent(plan,reference))
        try:
            host.pause_consumers(plan);host.verify_quiescent(plan)
            if type(plan) is JsonAdminEnrollmentPlan:host.compare_and_set_grants(plan,reference,rollback=False)
            for file in plan.files:host.apply_file(file)
            host.verify_images_and_grants(plan,reference,after=True)
            host.retain_ready(plan,reference)
        except BaseException:
            if not host.ready_retained(plan,reference):rollback(plan,host=host,reference=reference)
            raise
        host.resume_consumers(plan)
        verify_loaded_readbacks(plan,host.verify_loaded(plan,reference))
        host.retain_result(plan,reference,"json_policy_verified")
        return decision.complete(plan,native_readback=lambda ref:host.readback(plan,ref))


def rollback(plan,*,host,reference):
    need(not host.ready_retained(plan,reference),"READY_CANNOT_ROLL_BACK")
    host.pause_consumers(plan);host.verify_quiescent(plan);host.verify_recoverable_images(plan)
    if type(plan) is JsonAdminEnrollmentPlan:host.compare_and_set_grants(plan,reference,rollback=True)
    for file in reversed(plan.files):host.restore_file(file)
    host.verify_images_and_grants(plan,reference,after=False)
    host.resume_consumers(plan);host.verify_restored_consumers(plan)
    host.retain_result(plan,reference,"json_policy_rollback_verified")


def recover(row,*,host,decision):
    plan,reference=restore_intent(row)
    need(type(decision) is SignedJsonPolicyDecision,"ORIGINAL_SIGNED_OWNER_REQUIRED")
    with host.lock():
        admission(host.boundary_pins(),plan)
        original,outcome=decision.retained(plan)
        need(original==reference and host.retained_intent(plan)==row,"ORIGINAL_RECOVERY_SCOPE")
        if outcome is not None:
            need(outcome==a.native_receipt(plan,reference),"TERMINAL_ORIGINAL_RECEIPT")
            return outcome
        if not host.ready_retained(plan,reference):
            rollback(plan,host=host,reference=reference)
            return dict(status="json_policy_rollback_verified",scope_sha256=plan.digest)
        host.verify_images_and_grants(plan,reference,after=True)
        host.resume_consumers(plan)
        verify_loaded_readbacks(plan,host.verify_loaded(plan,reference))
        host.retain_result(plan,reference,"json_policy_verified")
        return decision.complete(plan,native_readback=lambda ref:host.readback(plan,ref))


from tools import owner_objective_current_install as install
from datetime import datetime,timezone
import os
from contextlib import closing

_HEALTH_CODE=a._HEALTH_CODE.replace("['authority_grant_enrollment']","['json_playbook_admin_enrollment']")
_JSON_GRANT_CODE=a._GRANT_CODE.replace("tools.owner_objective_authority_enrollment","tools.owner_objective_json_policy")
_ADMIN_CONTRACT_CODE=a._CONTRACT_CODE.replace("jason_runtime.authority_grant_actions","jason_runtime.json_playbook_admin")

# Fixed read-only consumer code. No fresh application, registry migration,
# caller path, SQL, capability dispatch or policy/grant write is performed.
_SELECTION_CODE="""import hashlib,json,os,sys
from pathlib import Path
from types import SimpleNamespace
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from jason_runtime import json_activity_worker as activity,json_vulscan_worker as split
from jason_runtime.json_registered_ticket_worker import RegisteredTicketBinding,default_registered_ticket_bindings
from jason_runtime.json_playbook_readonly_preprod import _validate_shadow_document
from jason_runtime.json_windows_time_sweep import reviewed_time_scope_from_policy
from jason_runtime.json_windows_time_preprod import PLAYBOOK_ID as TIME_PLAYBOOK,READ_CAPABILITIES as TIME_READS
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
assert len(sys.argv)==2 and sys.argv[1] in ('jason-runtime','jason-mcp-pilot')
is_worker_consumer=sys.argv[1]=='jason-runtime'
enabled_flag=lambda key:os.environ.get(key,'false').strip().casefold() in ('1','true','yes','on')
raw=sys.stdin.buffer.read(131073);assert 0<len(raw)<=131072
entries=ReviewedShadowPolicyFile.parse_bytes(raw)
holds=ReviewedShadowPolicyFile.ticket_holds(entries)
# This exact transaction reloads Runtime/MCP only. A disabled ticket selection
# still promises a legacy hold, and removing a prior hold also affects the real
# dispatcher. The host probes BOTH old and proposed policy, so an external
# Ticket Core can never be represented by Runtime's flag or HTTP readback.
hosting=os.environ.get('JASON_TICKET_WORKER_HOSTING','embedded').strip().casefold()
if is_worker_consumer and holds and hosting!='embedded':
 raise PermissionError('JSON_POLICY_TICKET_CONSUMER_OUTSIDE_RELOAD_SCOPE')
class ParsedPolicy:
 def entries(self):return entries
 def legacy_ticket_holds(self):return holds
 def select(self,playbook_id,target_id):
  return next((row for row in entries if row.selection.playbook_id==playbook_id and row.selection.target_id==target_id),None)
selector=SimpleNamespace(policy=ParsedPolicy())
installed_bindings=default_registered_ticket_bindings()
assert type(installed_bindings) is tuple and all(type(binding) is RegisteredTicketBinding for binding in installed_bindings)
ticket_bindings={binding.playbook_id:binding for binding in installed_bindings}
assert len(ticket_bindings)==len(installed_bindings)
supported={}
for row in activity.RegisteredJsonActivityProjection.selections(selector):
 selected=row.entry.selection
 supported[(selected.playbook_id,selected.client_id,selected.target_id)]=getattr(activity,'WRITES',None)
for row in split.RegisteredJsonVulscanSplit.selections(selector):
 selected=row.entry.selection
 supported[(selected.playbook_id,selected.client_id,selected.target_id)]=split.WRITES
bindings=[dict(playbook_id=r.selection.playbook_id,version=r.selection.version,
 fingerprint=r.selection.fingerprint,client_id=r.selection.client_id,target_id=r.selection.target_id,
 allowed_read_capabilities=sorted(r.selection.allowed_read_capabilities),enabled=r.enabled,
 selector_context=dict(r.selector_context)) for r in entries]
bindings.sort(key=lambda r:(r['playbook_id'],r['client_id'],r['target_id']))
db=SQLitePlaybookRegistry(Path(os.environ.get('JASON_JSON_PLAYBOOK_DB','/var/lib/jason/openclaw/json-playbooks.sqlite3')),read_only=True)
versions=[]
try:
 for playbook_id,version in sorted({(r.selection.playbook_id,r.selection.version) for r in entries}):
  record=db.get(playbook_id,version);assert record is not None
  assert all(r.selection.fingerprint==record.document.fingerprint for r in entries
   if (r.selection.playbook_id,r.selection.version)==(playbook_id,version))
  for row in entries:
   if (row.selection.playbook_id,row.selection.version)!=(playbook_id,version):continue
   context=dict(row.selector_context)
   if 'target_type' in context:assert context['target_type']==record.document.target_type
   if record.document.target_type=='ticket':assert context.get('target_type')=='ticket' and context.get('legacy_ticket_hold')=='true'
   if not row.enabled:continue
   writes=frozenset(step['capability'] for step in record.document.payload['steps']
    if step.get('type') in ('remediation','document') and step.get('capability'))
   key=(playbook_id,row.selection.client_id,row.selection.target_id)
   binding=ticket_bindings.get(playbook_id)
   if binding is not None:
    assert key not in supported
    binding.validate_context(row)
    reads=frozenset(step['capability'] for step in record.document.payload['steps']
     if step.get('type') in ('diagnostic','verification') and step.get('capability'))
    assert row.selection.allowed_read_capabilities==binding.read_capabilities==reads
    assert writes==binding.action_capabilities and set(record.document.capabilities)==reads|writes
   if binding is not None or writes or key in supported:
    expected=binding.action_capabilities if binding is not None else supported.get(key)
    assert expected is not None and writes==expected and context.get('target_type')=='ticket'
    assert holds.get(int(row.selection.target_id))==int(row.selection.client_id)
    assert not is_worker_consumer or enabled_flag('JASON_AUTONOMY_WORKER_ENABLED')
    _validate_shadow_document(record.document,allowed_read_capabilities=row.selection.allowed_read_capabilities,allow_mutation_planning=True)
   else:
    assert playbook_id==TIME_PLAYBOOK and row.selection.allowed_read_capabilities==TIME_READS
    assert reviewed_time_scope_from_policy(selector.policy,row.selection.target_id) is not None
    assert not is_worker_consumer or enabled_flag('JASON_WINDOWS_TIME_SOURCE_SHADOW_ENABLED')
    _validate_shadow_document(record.document,allowed_read_capabilities=row.selection.allowed_read_capabilities)
  versions.append(dict(playbook_id=playbook_id,version=version,fingerprint=record.document.fingerprint,
   created_by=record.created_by,created_at=record.created_at))
finally:db.close()
canonical=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
value=json.loads(raw,object_pairs_hook=ReviewedShadowPolicyFile._strict_object)
print(json.dumps(dict(policy_sha256=hashlib.sha256(canonical(value)).hexdigest(),
 bindings_sha256=hashlib.sha256(canonical(bindings)).hexdigest(),bindings=bindings,
 ticket_holds={str(k):v for k,v in sorted(holds.items())},versions=versions),sort_keys=True))
"""


class _FixedJsonPolicyHost(a.AuthorityEnrollmentHost):
    pair=None

    def boundary_pins(self):
        from tools.owner_objective_maintenance_anchor import authority_boundary_pins
        pins=authority_boundary_pins();admission(pins,self.pair)
        return pins

    def mutation_boundary(self):
        from tools.owner_objective_maintenance_anchor import authority_boundary_pins
        pins=authority_boundary_pins(execution=True)
        need(self.plan is not None and action_for(self.plan)==self.pair,"EXACT_FIXED_HOST_PLAN")
        admission(pins,self.plan)

    @property
    def policy_path(self):
        return SELECTION_POLICY if self.pair==(SELECTION_ACTION,SELECTION_SCHEMA) else ADMIN_POLICY

    def _read_optional(self,path):
        if path==self.policy_path and not os.path.lexists(path):return None
        modes={**COMMON_TARGETS,self.policy_path:(0,0o444)}
        need(path in modes,"FIXED_READ_PATH")
        return install.read(path,*modes[path])

    def _protected_paths(self):
        values=super()._protected_paths()
        if self.policy_path==SELECTION_POLICY:values.update(COMMON_TARGETS)
        else:values[SELECTION_POLICY]=(0,0o444)
        return values

    def _protected(self):
        values=super()._protected()
        if self.policy_path==SELECTION_POLICY:
            values[str(ADMIN_POLICY)]=(p.hash_bytes(install.read(ADMIN_POLICY,0,0o444,maximum=32768))
                if os.path.lexists(ADMIN_POLICY) else None)
        return values

    def _health(self,name):
        return json.loads(install.run("/usr/bin/docker","exec","--user","1000:1000",name,
            "python3","-I","-B","-c",_HEALTH_CODE,str(a._HEALTH_PORTS[name]),timeout=15))

    def _environment(self,row):
        values=[value.split("=",1)[1] for value in row["Config"].get("Env",[])
                if value.startswith(SELECTION_ENV+"=")]
        need(len(values)<=1,"DUPLICATE_SELECTION_ENVIRONMENT")
        return dict(present=bool(values),value=values[0] if values else None)

    def _selection(self,raw):
        results=[]
        for name in CONSUMERS:
            proof=a.document(install.run("/usr/bin/docker","exec","-i","--user","1000:1000",name,
                "python3","-B","-c",_SELECTION_CODE,name,input=raw,timeout=30),196608)
            _validate_selection_proof(a.document(raw,131072),proof);results.append(proof)
        need(results[0]==results[1],"CONSUMER_STAGED_VERSION_PARITY")
        return results[0]

    def _inspect(self,payload=None):
        from tools import owner_objective_maintenance_anchor as anchor
        pins=self.boundary_pins();anchor.context(p,pins)
        anchor.verify_review_source(p,self.candidate,self.reviewed)
        need(install.state(p.UNITS[1])=="active","CURRENT_LISTENER")
        observed={path:self._read_optional(path) for path in {**COMMON_TARGETS,self.policy_path:(0,0o444)}}
        cfg=a.document(observed[p.CONFIG]);owner_raw=install.read(p.OWNER_POLICY,0,0o444)
        owner=a.owner_from(owner_raw);_,grants=self.preserved(cfg)
        with closing(self._db()) as db:
            row=db.execute("SELECT payload FROM identities WHERE identity_id=?",(cfg["requester_identity_id"],)).fetchone()
            need(row is not None,"CURRENT_REQUESTER");subject=json.loads(row[0])
            if self.policy_path==ADMIN_POLICY:
                for principal in (owner.owner_principal,subject["identity_id"]):
                    for raw, in db.execute("SELECT payload FROM authority_grants WHERE subject_id=?",(principal,)):
                        grant=json.loads(raw)
                        need(not (grant.get("capability")==ADMIN_CAPABILITY and grant.get("status")=="active"),
                             "EXISTING_MANAGE_AUTHORITY")
        consumers={};environment={};baselines={}
        for name in CONSUMERS:
            row,identity=self._container(name)
            need(self._consumer_healthy(name,row),"CURRENT_HEALTHY_CONSUMER")
            consumers[name]=identity;environment[name]=self._environment(row);baselines[name]=self._health(name)
        selection_environment(environment)
        prior_raw=(observed[SELECTION_POLICY] if self.policy_path==SELECTION_POLICY
                   else install.read(SELECTION_POLICY,0,0o444,maximum=131072))
        prior=None if prior_raw is None else self._selection(prior_raw)
        source={};contracts=[]
        if self.policy_path==SELECTION_POLICY:
            need(isinstance(payload,dict),"EXACT_SELECTION_PAYLOAD_REQUIRED")
            current=self._selection(policy_bytes(payload))
        else:
            need(payload is None,"ADMIN_HAS_NO_SELECTION_PAYLOAD")
            source={name:install.git("show",self.candidate+":"+name) for name in ADMIN_SOURCE_FILES}
            need(all(raw==install.git("show",self.reviewed+":"+name) for name,raw in source.items()),"EXACT_ADMIN_SOURCE")
            for name in CONSUMERS:
                actual=json.loads(install.run("/usr/bin/docker","exec","-i","--user","1000:1000",name,
                    "python3","-B","-c",_ADMIN_CONTRACT_CODE,input=_enabled_admin_policy(source[ADMIN_POLICY_SOURCE]),timeout=30))
                need(not contracts or contracts==actual,"CONSUMER_MANAGE_CONTRACT_PARITY");contracts=actual
            current=prior
        evidence=dict(predecessor_scope=p.hash_bytes(p.canonical(pins)),consumers=consumers,
            protected_files=self._protected(),native=self.native_observation(),gates=self.gates(),
            action_grants_absent=self.policy_path==ADMIN_POLICY,action_contracts=contracts,
            selection_environment=environment,selection_before=prior,selection_after=current,consumer_baselines=baselines)
        common=dict(source_sha=self.candidate,reviewed_sha=self.reviewed,observed=observed,
            owner_policy=owner_raw,subject=subject,grants=grants,evidence=evidence)
        plan=(build_selection_plan(**common,selection_policy=payload) if self.policy_path==SELECTION_POLICY
              else build_admin_plan(**common,source=source))
        with closing(self._db()) as db:
            need(all(db.execute("SELECT 1 FROM authority_grants WHERE grant_id=?",(grant["grant_id"],)).fetchone() is None
                     for grant in plan.grants),"FRESH_MANAGE_GRANT_IDS")
        self.plan=plan
        profile(plan).material()  # complete bounded Owner review before retaining any offer
        return plan

    def inspect_for_teams(self,plan,reference):
        self._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
        payload=(a.document(plan.source["selection_policy"],131072) if type(plan) is JsonSelectionPublicationPlan else None)
        actual=self._inspect(payload)
        need(actual==plan,"CURRENT_EXACT_REVIEW_CHANGED")
        return actual

    def retain_intent(self,row):
        plan,reference=restore_intent(row)
        need(self.plan==plan and self._own_refresh==dict(reference=reference,scope_sha256=plan.digest),"ORIGINAL_HOST_CLAIM")
        self._record(plan,"intent",row)

    def retained_intent(self,plan):
        row=a.document(install.read(self._path(plan,"intent"),0,0o400,maximum=2_000_000),2_000_000)
        actual,_=restore_intent(row);need(actual==plan,"RETAINED_PLAN_CHANGED")
        return row

    def compare_and_set_grants(self,plan,reference,*,rollback):
        self.mutation_boundary();self.verify_quiescent(plan)
        need(type(plan) is JsonAdminEnrollmentPlan,"PUBLICATION_NEVER_WRITES_GRANTS")
        row=self.retained_intent(plan);need(row["teams_claim"]==reference,"ORIGINAL_GRANT_CLAIM")
        code=_JSON_GRANT_CODE.replace("__PINNED_AUTHORITY_ANCHOR__",repr(str(p.active_anchor())))
        install.run(*install.AL,"/usr/bin/python3","-I","-B","-c",code,
            input=p.canonical(dict(intent=row,rollback=rollback)),timeout=30)

    def apply_file(self,file):
        self.mutation_boundary();self.verify_quiescent(self.plan)
        need(file in self.plan.files and (file.uid,file.mode)==targets(self.plan).get(file.path),"EXACT_TYPED_FILE")
        install.Host.apply_file(self,file)

    def verify_images_and_grants(self,plan,reference,*,after):
        need(all(self._read_optional(file.path)==(file.after if after else file.before) for file in plan.files),"EXACT_POLICY_IMAGES")
        need(self._protected()==plan.evidence["protected_files"],"PROTECTED_BASELINE_CHANGED")
        with closing(self._db()) as db:verify_grants(db,plan,reference,after=after)

    def retain_ready(self,plan,reference):
        self.verify_quiescent(plan);self.verify_images_and_grants(plan,reference,after=True)
        self._record(plan,"ready",dict(status="json_policy_ready_verified",scope_sha256=plan.digest,teams_claim=reference))

    def ready_retained(self,plan,reference):
        path=self._path(plan,"ready")
        if not os.path.lexists(path):return False
        need(a.document(install.read(path,0,0o400))==dict(status="json_policy_ready_verified",scope_sha256=plan.digest,
            teams_claim=reference),"ORIGINAL_READY_PROOF")
        return True

    def _actual_readbacks(self,plan):
        result={}
        for name in CONSUMERS:
            row,identity=self._container(name,plan.evidence["consumers"][name])
            need(self._environment(row)==plan.evidence["selection_environment"][name],"CONSUMER_ENVIRONMENT_CHANGED")
            result[name]=dict(identity,healthy=self._consumer_healthy(name,row),
                json_playbook_admin_enrollment=self._health(name))
        return result

    def verify_loaded(self,plan,reference):
        self.verify_images_and_grants(plan,reference,after=True);self._native_after_reload(plan)
        proof=self._selection(install.read(SELECTION_POLICY,0,0o444,maximum=131072))
        need(proof==plan.evidence["selection_after"],"ORIGINAL_IMMUTABLE_SELECTED_VERSION")
        return verify_loaded_readbacks(plan,self._actual_readbacks(plan))

    def verify_restored_consumers(self,plan):
        self._native_after_reload(plan)
        return verify_loaded_readbacks(plan,self._actual_readbacks(plan),after=False)

    def retain_result(self,plan,reference,status):
        need(status in ("json_policy_verified","json_policy_rollback_verified"),"RESULT_STATUS")
        self._record(plan,"result",dict(status=status,scope_sha256=plan.digest,teams_claim=reference))

    def readback(self,plan,reference):
        need(self.retained_intent(plan)["teams_claim"]==reference and self.ready_retained(plan,reference),"ORIGINAL_READY_CLAIM")
        need(a.document(install.read(self._path(plan,"result"),0,0o400))==dict(status="json_policy_verified",
            scope_sha256=plan.digest,teams_claim=reference),"EXACT_SUCCESS_RESULT")
        self.verify_loaded(plan,reference)
        return a.native_receipt(plan,reference)

    def restore_file(self,file):
        self.mutation_boundary();self.verify_quiescent(self.plan)
        need(file in self.plan.files,"RESTORE_EXACT_FILE")
        current=self._read_optional(file.path)
        need(current in (file.before,file.after),"FOREIGN_RECOVERY_IMAGE")
        if current==file.before:return
        if file.before is None:
            need(file.path==self.policy_path and file.uid==0,"CREATED_FIXED_POLICY_ONLY")
            file.path.unlink();install.sync(file.path.parent)
        else:install.Host.apply_file(self,p.FileChange(file.path,file.uid,file.mode,file.after,file.before))


class SelectionPublicationHost(_FixedJsonPolicyHost):
    pair=(SELECTION_ACTION,SELECTION_SCHEMA)
    def inspect(self,selection_policy):return self._inspect(selection_policy)


class JsonAdminEnrollmentHost(_FixedJsonPolicyHost):
    pair=(ADMIN_ACTION,ADMIN_SCHEMA)
    def inspect(self):return self._inspect()


def host_for(pair,candidate,reviewed):
    if pair==(SELECTION_ACTION,SELECTION_SCHEMA):return SelectionPublicationHost(candidate,reviewed)
    if pair==(ADMIN_ACTION,ADMIN_SCHEMA):return JsonAdminEnrollmentHost(candidate,reviewed)
    raise PermissionError("JSON_POLICY_UNRECOGNIZED_HOST")


def review_selection(candidate,reviewed,rollback_sha,selection_policy):
    plan=SelectionPublicationHost(candidate,reviewed).inspect(selection_policy)
    need(a.document(plan.baselines[p.CONFIG])["source_sha"]==rollback_sha,"EXACT_REVIEW_ROLLBACK_SOURCE")
    result=profile(plan)
    return dict(scope=plan.scope(),profile=result.material(),profile_sha256=result.sha256)


def review_admin(candidate,reviewed,rollback_sha):
    plan=JsonAdminEnrollmentHost(candidate,reviewed).inspect()
    need(a.document(plan.baselines[p.CONFIG])["source_sha"]==rollback_sha,"EXACT_REVIEW_ROLLBACK_SOURCE")
    result=profile(plan)
    return dict(scope=plan.scope(),profile=result.material(),profile_sha256=result.sha256)


def exact_before_scope(scope,*,handoff_absent=True):
    from tools.owner_objective_maintenance_anchor import authority_boundary_pins
    pair=scope.get("action"),scope.get("scope_schema_id")
    admission(authority_boundary_pins(),pair)
    allowed=({SELECTION_POLICY:(0,0o444)} if pair==(SELECTION_ACTION,SELECTION_SCHEMA)
             else {**COMMON_TARGETS,ADMIN_POLICY:(0,0o444)})
    need(len(scope["files"])==len(allowed) and {row["path"] for row in scope["files"]}=={str(path) for path in allowed},
         "PREFLIGHT_FIXED_SCOPE")
    digest=p.hash_bytes(p.canonical(scope))
    if os.path.lexists(p.LEDGER/(digest+".intent.json")):return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):return False
    host=host_for(pair,scope["source_sha"],scope["reviewed_sha"])
    for row in scope["files"]:
        path=Path(row["path"]);uid,mode=allowed[path]
        need((row["uid"],row["mode"])==(uid,oct(mode)),"PREFLIGHT_FIXED_MODE")
        raw=host._read_optional(path)
        if (None if raw is None else p.hash_bytes(raw))!=row["before_sha256"]:return False
    if pair==(SELECTION_ACTION,SELECTION_SCHEMA):
        need(scope["grants"]==[],"PUBLICATION_NO_GRANTS")
        return True
    with closing(host._db()) as db:
        return all(db.execute("SELECT 1 FROM authority_grants WHERE grant_id=?",(row["grant_id"],)).fetchone() is None
                   for row in scope["grants"])


def _historical_context(plan,pins):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    cfg=a.document(plan.baselines[p.CONFIG])
    need(install.read(p.OWNER_POLICY,0,0o444)==plan.owner_policy,"HISTORICAL_OWNER_POLICY_CHANGED")
    shared=next((file for file in plan.files if file.path==p.APPROVAL_POLICY),None)
    allowed=(plan.baselines[p.APPROVAL_POLICY],) if shared is None else (shared.before,shared.after)
    need(install.read(p.APPROVAL_POLICY,1000,0o600) in allowed,"HISTORICAL_POLICY_OUTSIDE_ORIGINAL_SCOPE")
    worker.TRUSTED=p.active_anchor()
    authenticator,machines=worker.gateway_verifier(cfg,pins["files_sha256"])
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    verify_installed_policy()
    ports=dict(authenticator=authenticator,allowed_machine_identities=machines,policy_digest=cfg["policy_digest"],
        registered_profiles=(profile(plan),),allowed_components=frozenset({COMPONENT}),
        current_owner_identity=lambda tenant,oid:worker.active_owner(cfg,tenant,oid,
            capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))
    return RootObjectiveStore(),ports


def dispatch_json_policy_handoff(pins,body,*,host_factory=None,context_factory=None):
    """Existing Root handoff and original receipt; no new queue or approval service."""
    need(set(body)=={"scope_sha256","reference"} and re.fullmatch(r"[0-9a-f]{64}",body["scope_sha256"]),"HANDOFF_SCHEMA")
    a.reference_fields(body["reference"])
    host_factory=host_for if host_factory is None else host_factory
    context_factory=_historical_context if context_factory is None else context_factory
    path=p.LEDGER/(body["scope_sha256"]+".intent.json");row=None
    if os.path.lexists(path):
        row=a.document(install.read(path,0,0o400,maximum=2_000_000),2_000_000)
        plan,reference=restore_intent(row)
        need(plan.digest==body["scope_sha256"] and reference==body["reference"],"EXACT_RETAINED_HANDOFF")
        admission(pins,plan)
        host=host_factory(action_for(plan),plan.source_sha,plan.reviewed_sha);host.plan=plan
        host._own_refresh=dict(reference=reference,scope_sha256=plan.digest)
        store,ports=context_factory(plan,pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _,store,_=context(p,pins)
        offer=store.reviewed_offer(COMPONENT)
        need(offer is not None and p.hash_bytes(p.canonical(offer["scope"]))==body["scope_sha256"],"EXACT_REVIEWED_SCOPE")
        pair=offer["scope"].get("action"),offer["scope"].get("scope_schema_id")
        admission(pins,pair)
        host=host_factory(pair,offer["scope"]["source_sha"],offer["scope"]["reviewed_sha"])
        host._own_refresh=dict(reference=body["reference"],scope_sha256=body["scope_sha256"])
        plan=(host.inspect(offer["scope"]["selection_policy"]) if pair==(SELECTION_ACTION,SELECTION_SCHEMA) else host.inspect())
        need(plan.scope()==offer["scope"] and profile(plan).material()==offer["profile"]
             and profile(plan).sha256==offer["profile_sha256"],"CURRENT_REVIEW_CHANGED")
        store,ports=context_factory(plan,pins)
    offer=store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"]==plan.scope() and offer["profile_sha256"]==profile(plan).sha256,"ORIGINAL_REVIEW_RETAINED")
    envelope=store._read(store._plan(body["reference"]["approval_id"])/"verified-decision.json")["signed_envelope"]
    decision=SignedJsonPolicyDecision(store=store,approval_id=body["reference"]["approval_id"],signed_envelope=envelope,
        verify_ports=ports,clock=lambda:datetime.now(timezone.utc))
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
                    terminal=a.document(install.read(result_path,0,0o400))
                    if terminal.get("status")!="json_policy_rollback_verified":raise
                    outcome=dict(status="json_policy_rollback_verified",scope_sha256=plan.digest)
        else:outcome=recover(row,host=host,decision=decision)
        if outcome["status"]=="json_policy_rollback_verified":
            with host.lock():
                host.verify_images_and_grants(plan,reference,after=False);host.verify_restored_consumers(plan)
                raw=install.read(host._path(plan,"result"),0,0o400)
                need(a.document(raw)==dict(status="json_policy_rollback_verified",scope_sha256=plan.digest,
                    teams_claim=reference),"EXACT_ROLLBACK_RESULT")
                outcome=store.complete_verified_rollback(approval_id=reference["approval_id"],step_index=0,
                    at=datetime.now(timezone.utc),native_proof=lambda claim:
                        p.hash_bytes(raw) if claim["claim_id"]==reference["claim_id"] else None)
    need(outcome["status"] in ("verified","verified_not_started","verified_rolled_back"),"ORIGINAL_TERMINAL_RECEIPT")
    if row is not None or outcome["status"]!="verified_not_started":host.resume_listener()
    host.mutation_boundary()
    need(a.document(install.read(p.ANCHOR_HANDOFF,0,0o400))==body,"HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink();install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
