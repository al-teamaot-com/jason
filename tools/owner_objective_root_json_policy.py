"""Signed native objective for a registered, reviewed Root JSON policy.

A reviewed and independently signed plan travels through the existing canonical
Owner approval store, Root objective executor, shared release lock and ledger.
No new sender, token, approval channel, worker or standing policy writer exists.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as a
from tools import owner_objective_ticket_core_release as ticket
from tools import owner_objective_root_json_publication as root_json

ACTION = "PUBLISH-EXACT-ROOT-JSON-POLICY"
SCHEMA = "root-json-policy-publication-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_root_json_policy.py"
PRIMITIVE = "tools/owner_objective_root_json_publication.py"
REGISTRY = "config/root-json-policy-publication-registry.json"
RESULT = "root_json_policy_activation_verified"
ROLLED_BACK = "root_json_policy_disabled_rollback_verified"
BUNDLE_FIELDS = frozenset({"policy_id", "manifest_b64", "disabled_b64", "enabled_b64"})


def need(condition, code):
    if not condition:
        raise PermissionError("ROOT_JSON_OBJECTIVE_" + code)


def sha(raw):
    return sha256(raw).hexdigest()


def raw64(value, *, limit=131072):
    need(isinstance(value, str) and 0 < len(value) <= 180000, "ENCODED_BOUND")
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise PermissionError("ROOT_JSON_OBJECTIVE_BASE64") from exc
    need(0 < len(result) <= limit, "RAW_BOUND")
    return result


def exact_registry(raw, policy_id):
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise PermissionError("ROOT_JSON_OBJECTIVE_REGISTRY_JSON") from exc
    need(set(doc) == {"schema_version", "policies"} and doc["schema_version"] == "1.0"
         and isinstance(doc["policies"], list) and 1 <= len(doc["policies"]) <= 32,
         "REGISTRY")
    seen = set()
    for row in doc["policies"]:
        need(isinstance(row, dict) and set(row) == {"policy_id", "target", "consumer",
             "validator", "maximum_bytes", "protected_services"}, "REGISTRY_FIELDS")
        reg = root_json.RegisteredPolicy(row["policy_id"], Path(row["target"]),
                                         row["consumer"], row["maximum_bytes"])
        need(row["policy_id"] not in seen and row["validator"] in
             {"teams.workflow.v1", "autotask.owner.group.v1", "datto.owner.api.v1"}
             and isinstance(row["protected_services"], list)
             and 1 <= len(row["protected_services"]) <= 12
             and len(set(row["protected_services"])) == len(row["protected_services"])
             and row["consumer"] not in row["protected_services"]
             and all(isinstance(name, str) and re.fullmatch(r"jason-[a-z0-9-]+|openbao", name)
                     for name in row["protected_services"]), "REGISTRY_ENTRY")
        if row["validator"] == "autotask.owner.group.v1":
            need(row["policy_id"] == "aot-jason-autotask-owner-group-v1"
                 and row["target"] ==
                    "/etc/jason-owner-release/coordinated-readback/autotask-owner-group-authority.json"
                 and row["consumer"] == "jason-runtime"
                 and row["maximum_bytes"] <= 4096
                 and "jason-mcp-pilot" in row["protected_services"],
                 "AUTOTASK_OWNER_GROUP_EXACT_TARGET")
        if row["validator"] == "datto.owner.api.v1":
            need(row["policy_id"] == "aot-jason-datto-owner-api-v1"
                 and row["target"] ==
                    "/etc/jason-owner-release/coordinated-readback/datto-owner-api-policy.json"
                 and row["consumer"] == "jason-runtime"
                 and row["maximum_bytes"] <= 4096
                 and "jason-mcp-pilot" in row["protected_services"],
                 "DATTO_OWNER_API_EXACT_TARGET")
        seen.add(reg.policy_id)
    need(policy_id in seen, "UNREGISTERED_POLICY")
    return next(row for row in doc["policies"] if row["policy_id"] == policy_id)


def reviewed_bundle(entry, bundle):
    need(isinstance(bundle, dict) and set(bundle) == BUNDLE_FIELDS and
         bundle["policy_id"] == entry["policy_id"], "EXACT_BUNDLE")
    manifest, disabled, enabled = [raw64(bundle[k]) for k in
                                   ("manifest_b64", "disabled_b64", "enabled_b64")]
    meta = json.loads(manifest)
    need(isinstance(meta, dict), "MANIFEST_OBJECT")
    group_policy = entry["validator"] in {"autotask.owner.group.v1", "datto.owner.api.v1"}
    expected_manifest = (
        "jason-autotask-owner-group-activation-review-v1"
        if entry["validator"] == "autotask.owner.group.v1" else
        "jason-datto-owner-api-activation-review-v1"
        if entry["validator"] == "datto.owner.api.v1" else
        "jason-universal-teams-policy-activation-review-v1"
    )
    expected_hash_field = ("enabled_sha256" if group_policy else
                           "enabled_pilot_sha256")
    expected_internal = not group_policy
    settings = meta.get("policy") if isinstance(meta.get("policy"), dict) else {}
    need(isinstance(meta, dict) and meta.get("schema_version") ==
         expected_manifest and
         meta.get("execution_approval_required") is True and
         meta.get("independent_exact_signed_owner_evidence_required") is True and
         meta.get("standing_authority") is False and
         meta.get("provider_writes_prior_to_approval_allowed") is False and
         meta.get("allowed_running_service_to_restart_only_if_approved") ==
             entry["consumer"] and
         settings.get("destination") == entry["target"] and
         settings.get("required_uid") == 0 and
         settings.get("required_gid") == 0 and
         settings.get("required_mode") == "0444" and
         settings.get("internal_canary_only") is expected_internal and
         settings.get("approval_authority_is_not_modified") is True and
         settings.get("disabled_sha256") == sha(disabled) and
         settings.get(expected_hash_field) == sha(enabled),
         "EXACT_REVIEWED_MANIFEST")
    if group_policy:
        try:
            before, after = json.loads(disabled), json.loads(enabled)
        except (TypeError, ValueError) as exc:
            raise PermissionError("ROOT_JSON_OBJECTIVE_AUTOTASK_GROUP_JSON") from exc
        need(isinstance(before, dict) and isinstance(after, dict)
             and before.get("enabled") is False
             and after.get("enabled") is True
             and {k: v for k, v in before.items() if k != "enabled"} ==
                 {k: v for k, v in after.items() if k != "enabled"}
             and after.get("policy_id") == entry["policy_id"]
             and after.get("capability") ==
                 ("service.entity.mutate" if entry["validator"] == "autotask.owner.group.v1"
                  else "platform.api.operation")
             and after.get("approval_required") is True
             and after.get("provider_execution_uses_jason_service_identity") is True,
             "AUTOTASK_GROUP_EXACT_DISABLED_ENABLED_PAIR")
    review = root_json.ReviewedPolicy(
        root_json.RegisteredPolicy(entry["policy_id"], Path(entry["target"]),
                                   entry["consumer"], entry["maximum_bytes"]),
        sha(manifest), disabled, enabled, sha(disabled), sha(enabled))
    return review


def admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    need({IMPLEMENTATION, PRIMITIVE, "tools/pmv4_host_release_guard.py"}
         .issubset(pins.get("files_sha256", {})), "PINNED_SOURCE_REQUIRED")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT,
                           component_id=COMPONENT)


@dataclass(frozen=True)
class RootJsonPolicyPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    registry: dict
    bundle: dict
    owner_policy: bytes
    native_config: bytes
    observed: dict

    def review(self):
        return reviewed_bundle(self.registry, self.bundle)

    def scope(self):
        r = self.review()
        return dict(action=ACTION, scope_schema_id=SCHEMA,
                    component_id=COMPONENT, capability_name=CONTRACT[0],
                    capability_version=CONTRACT[1],
                    source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
                    rollback_sha=self.rollback_sha,
                    policy_id=r.registration.policy_id, target=str(r.registration.target),
                    consumer=r.registration.consumer,
                    policy_sha256=r.enabled_sha256,
                    selection_policy_sha256=sha(p.canonical(self.bundle)),
                    disabled_sha256=r.disabled_sha256,
                    manifest_sha256=r.manifest_sha256,
                    owner_policy_sha256=sha(self.owner_policy),
                    native_config_sha256=sha(self.native_config),
                    registry=self.registry, bundle=self.bundle,
                    observed=self.observed,
                    changes_provider_authority=False,
                    changes_client_authority=False,
                    changes_container_image=False,
                    changes_teams_gateway=False,
                    standing_permissions=False,
                    one_approved_runtime_restart_only=True,
                    rollback="exact-reviewed-disabled-policy-and-original-image")

    @property
    def digest(self):
        return sha(p.canonical(self.scope()))


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    r = plan.review()
    cfg = json.loads(plan.native_config)
    args = dict(component_id=COMPONENT,
                candidate_sha=plan.source_sha, rollback_sha=plan.rollback_sha,
                scope_sha256=plan.digest, manifest_sha256=plan.digest,
                action_id=ACTION, scope_schema_id=SCHEMA,
                selection_policy_sha256=sha(p.canonical(plan.bundle)))
    group = plan.registry["validator"] in {"autotask.owner.group.v1", "datto.owner.api.v1"}
    purpose = (
        "Activate approved AOT Datto Owner API eligibility policy"
        if plan.registry["validator"] == "datto.owner.api.v1" else
        "Activate approved AOT Autotask Owner-group eligibility policy"
        if group else "Activate reviewed Root JSON workflow policy"
    )
    explanation = (
        ("Install disabled Root group policy, restart only Runtime once, enable exact "
         + ("AOT_Jason_Owners member eligibility for governed Datto API actions, "
            if plan.registry["validator"] == "datto.owner.api.v1" else
            "AOT_Jason_Owners member eligibility for governed Autotask API actions, ")
         + "and verify the effective file and protected peers. Every provider mutation "
         + "still requires its own authorization. " if group else
         "Install disabled policy; restart only the existing Runtime once; activate exact "
         "reviewed internal pilot; verify live effective file and protected peers. ")
        + "Policy=" + r.registration.policy_id + "; manifest=" + r.manifest_sha256 + "."
    )
    risk = (
        (("Changes Owner-group eligibility, NOT Datto service-account permissions, "
          if plan.registry["validator"] == "datto.owner.api.v1" else
          "Changes Owner-group eligibility, NOT Autotask service-account permissions, ")
         + "customer rights or approval controls; no provider write or new service. "
         + "Restore reviewed disabled group policy on failure.") if group else
        "No new approval/sender, permission, provider write, client change, image "
        "release or Ticket Core mutation. Restore reviewed disabled policy on failure."
    )
    return ReviewedNativeProfile(
        COMPONENT, cfg["policy_digest"], purpose,
        explanation,
        risk,
        (dict(capability_name=CONTRACT[0], capability_version=CONTRACT[1],
              arguments=args),), maximum_lifetime_seconds=900)


class SignedRootJsonPolicyDecision(a.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)


def _policy_probe_script(registration):
    if registration["validator"] == "datto.owner.api.v1":
        path = repr(registration["target"])
        return (
            "import hashlib,json\n"
            "from pathlib import Path\n"
            "from kernel.owner_authorization_policy import read_policy\n"
            "from jason_runtime.datto_owner_authority import validate_policy\n"
            "raw=Path(" + path + ").read_bytes()\n"
            "doc=json.loads(raw)\n"
            "policy=validate_policy(doc,read_policy())\n"
            "print(json.dumps({'sha256':hashlib.sha256(raw).hexdigest(),"
            "'enabled':policy.enabled},sort_keys=True))\n"
        )
    if registration["validator"] == "autotask.owner.group.v1":
        path = repr(registration["target"])
        return (
            "import hashlib,json\n"
            "from pathlib import Path\n"
            "from jason_runtime.autotask_owner_group_policy import validate_group_policy\n"
            "raw=Path(" + path + ").read_bytes()\n"
            "doc=json.loads(raw)\n"
            "policy=validate_group_policy(doc)\n"
            "print(json.dumps({'sha256':hashlib.sha256(raw).hexdigest(),"
            "'enabled':policy.enabled},sort_keys=True))\n"
        )
    return (
        "import hashlib,json,sys\n"
        "from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration,"
        "select_teams_workflow_source\n"
        "source=select_teams_workflow_source('')\n"
        "assert source is not None\n"
        "config=source.load()\n"
        "raw=source.path.read_bytes()\n"
        "print(json.dumps({'sha256':hashlib.sha256(raw).hexdigest(),"
        "'enabled':config.enabled,'policy_version':config.raw['policy_version']},"
        "sort_keys=True))\n"
    )


class RootJsonPolicyHost(ticket.TicketCoreReleaseHost):
    """Actual production host ports under existing independent release lock."""

    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins, _ = anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY, "SELECTED_GENERATION_REQUIRED")
        if execution:
            need(anchor.state_is_own_executor(p), "FIXED_NATIVE_EXECUTOR_REQUIRED")
        return pins

    def _registry(self, policy_id):
        raw = install.git("show", self.candidate + ":" + REGISTRY)
        return exact_registry(raw, policy_id)

    def _services(self, registration):
        names = [registration["consumer"], *registration["protected_services"]]
        observed = {}
        for name in names:
            row = self._container(name)
            state = row["State"]
            need(state.get("Running") is True and
                 (state.get("Health") or {}).get("Status") in (None, "healthy"),
                 "UNHEALTHY_PROTECTED_SERVICE")
            observed[name] = dict(id=row["Id"], image=row["Image"],
                                  config=ticket.config_fingerprint(row),
                                  healthy=True)
        return observed

    def _validate_live_policy(self, raw, registration):
        need(registration["consumer"] == "jason-runtime",
             "REGISTERED_RUNTIME_PARSER")
        if registration["validator"] == "datto.owner.api.v1":
            script = (
                "import hashlib,json,sys\n"
                "from kernel.owner_authorization_policy import read_policy\n"
                "from jason_runtime.datto_owner_authority import validate_policy\n"
                "raw=sys.stdin.buffer.read(4097)\n"
                "assert 0<len(raw)<=4096\n"
                "policy=validate_policy(json.loads(raw),read_policy())\n"
                "print(json.dumps({'raw_sha256':hashlib.sha256(raw).hexdigest(),"
                "'enabled':policy.enabled}))\n"
            )
        elif registration["validator"] == "autotask.owner.group.v1":
            script = (
                "import hashlib,json,sys\n"
                "from jason_runtime.autotask_owner_group_policy import validate_group_policy\n"
                "raw=sys.stdin.buffer.read(4097)\n"
                "assert 0<len(raw)<=4096\n"
                "policy=validate_group_policy(json.loads(raw))\n"
                "print(json.dumps({'raw_sha256':hashlib.sha256(raw).hexdigest(),"
                "'enabled':policy.enabled}))\n"
            )
        else:
            need(registration["validator"] == "teams.workflow.v1",
                 "REGISTERED_RUNTIME_PARSER")
            script = (
            "import hashlib,json,sys\n"
            "from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration\n"
            "raw=sys.stdin.buffer.read(131073)\n"
            "assert 0<len(raw)<=131072\n"
            "doc=json.loads(raw)\n"
            "result=TeamsWorkflowConfiguration.parse(doc)\n"
            "print(json.dumps({'raw_sha256':hashlib.sha256(raw).hexdigest(),"
            "'enabled':result.enabled,'digest':result.digest}))\n"
        )
        reply = self._docker("exec", "-i", "--user", "1000:1000",
                             registration["consumer"], "python3", "-B", "-c",
                             script, input=raw, timeout=25)
        row = json.loads(reply)
        need(row.get("raw_sha256") == sha(raw) and
             isinstance(row.get("enabled"), bool), "LIVE_PARSER_REJECTED")

    def inspect(self, bundle):
        from tools import owner_objective_maintenance_anchor as anchor
        self.boundary_pins()
        anchor.context(p, self.boundary_pins())
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        need(isinstance(bundle, dict) and
             isinstance(bundle.get("policy_id"), str), "POLICY_SELECTION")
        entry = self._registry(bundle["policy_id"])
        review = reviewed_bundle(entry, bundle)
        if entry["validator"] == "datto.owner.api.v1":
            expected = json.loads(install.git(
                "show", self.candidate + ":config/datto-owner-api-policy.json"
            ))
            need(json.loads(review.enabled) == dict(expected, enabled=True)
                 and expected["enabled"] is False
                 and review.registration.target.name == "datto-owner-api-policy.json",
                 "DATTO_OWNER_API_BOUND_TO_REVIEWED_SOURCE")
        if entry["validator"] == "autotask.owner.group.v1":
            expected = json.loads(install.git(
                "show", self.candidate + ":config/autotask-owner-group-authority.json"
            ))
            need(json.loads(review.enabled) == expected and
                 review.registration.target.name ==
                    "autotask-owner-group-authority.json",
                 "AUTOTASK_OWNER_GROUP_BOUND_TO_REVIEWED_SOURCE")
        self._validate_live_policy(review.disabled, entry)
        self._validate_live_policy(review.enabled, entry)
        need(root_json._verified_existing(review.registration.target,
             maximum=review.registration.maximum_bytes) is None,
             "EXISTING_POLICY_REQUIRES_SEPARATE_CHANGE_PLAN")
        current = self._services(entry)
        runtime = self._container(entry["consumer"])
        mounts = ticket.mounts(runtime)
        public = "/etc/jason-owner-release/coordinated-readback"
        need(("bind", public, public, False) in mounts,
             "ACTUAL_READ_ONLY_ROOT_POLICY_MOUNT")
        observed = dict(services=current, registry_sha256=sha(
            install.git("show", self.candidate + ":" + REGISTRY)),
            freeze_sha256=self._freeze())
        plan = RootJsonPolicyPlan(
            self.candidate, self.reviewed,
            json.loads(install.read(p.CONFIG, 0, 0o600))["source_sha"],
            entry, bundle, install.read(p.OWNER_POLICY, 0, 0o444),
            install.read(p.CONFIG, 0, 0o600), observed)
        self.plan = plan
        return plan

    def _admission(self, plan, *, execution):
        self.boundary_pins(execution=execution)
        need(self.guard.host_mutation_quiescent(), "PROTECTED_RELEASE_BREAKER")
        need(self._freeze() == plan.observed["freeze_sha256"],
             "PROTECTED_FREEZE_CHANGED")
        need(sha(install.git("show", plan.source_sha + ":" + REGISTRY)) ==
             plan.observed["registry_sha256"], "REVIEWED_REGISTRY_CHANGED")

    def _snapshot(self, plan):
        current = self._services(plan.registry)
        need(current == plan.observed["services"],
             "PEER_OR_CONTAINER_DRIFT")
        return current

    def _restart(self, plan, name):
        need(name == plan.review().registration.consumer and
             not getattr(self, "_restarted", False), "SINGLE_RESTART_BOUND")
        self._restarted = True
        self._docker("restart", "--time", "20", name, timeout=85)
        from time import monotonic, sleep
        deadline = monotonic() + 90
        while monotonic() < deadline:
            row = self._container(name)
            if row["State"].get("Running") is True and (
                    row["State"].get("Health") or {}).get("Status") == "healthy":
                return
            sleep(2)
        raise PermissionError("ROOT_JSON_OBJECTIVE_RUNTIME_RESTART_NOT_HEALTHY")

    def _effective(self, plan, name):
        need(name == plan.review().registration.consumer, "REGISTERED_CONSUMER")
        response = json.loads(self._docker("exec", "--user", "1000:1000",
            name, "python3", "-B", "-c", _policy_probe_script(plan.registry), timeout=25))
        need(type(response.get("enabled")) is bool, "EFFECTIVE_POLICY_STATE")
        return response["sha256"]

    def _record_reviewed(self, plan, state, claim_id, payload):
        need(self._held and self._own_reference is not None and
             self._own_reference["claim_id"] == claim_id,
             "ROOT_EXACT_CLAIM_AND_LOCK")
        self._record(plan, state, dict(payload,
            original_signed_claim=self._own_reference,
            native_scope_sha256=plan.digest))

    def _intended(self, plan):
        path = self._path(plan, "intent")
        need(not os.path.lexists(path), "ORIGINAL_INTENT_ALREADY_PRESENT")
        self._record_reviewed(plan, "intent", self._own_reference["claim_id"],
                              dict(status="intent"))

    def _receipt(self, plan, state, claim_id, payload):
        self._record_reviewed(plan, "result", claim_id, payload)

    def _readback(self, plan, reference):
        current = root_json._verified_existing(
            plan.review().registration.target,
            maximum=plan.review().registration.maximum_bytes)
        need(current == plan.review().enabled and
             self._effective(plan, plan.registry["consumer"]) ==
             plan.review().enabled_sha256 and
             self._services(plan.registry) == plan.observed["services"],
             "ACTUAL_ENABLED_POLICY_AND_PEERS_REQUIRED")
        result = json.loads(install.read(self._path(plan, "result"),
                                          0, 0o400, maximum=2000000))
        need(result.get("status") == "activated_verified" and
             result.get("original_signed_claim") == reference and
             result.get("native_scope_sha256") == plan.digest,
             "EXACT_NATIVE_RESULT")
        return a.native_receipt(plan, reference)


def review_publication(candidate, reviewed, rollback, *, selection_policy):
    host = RootJsonPolicyHost(candidate, reviewed)
    plan = host.inspect(selection_policy)
    need(plan.rollback_sha == rollback, "REVIEWED_ROLLBACK_SOURCE")
    identity = profile(plan)
    return dict(scope=plan.scope(), profile=identity.material(),
                profile_sha256=identity.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    need(isinstance(scope, dict) and scope.get("action") == ACTION and
         scope.get("scope_schema_id") == SCHEMA, "EXACT_SCOPE_TYPE")
    if os.path.lexists(p.LEDGER / (sha(p.canonical(scope)) + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = RootJsonPolicyHost(scope["source_sha"], scope["reviewed_sha"])
    actual = host.inspect(scope["bundle"])
    return actual.scope() == scope


def _retained_plan(scope):
    """Rebuild retained approved bytes; no fresh install or source substitutions."""
    plan = RootJsonPolicyPlan(
        scope["source_sha"], scope["reviewed_sha"], scope["rollback_sha"],
        scope["registry"], scope["bundle"],
        install.read(p.OWNER_POLICY, 0, 0o444),
        install.read(p.CONFIG, 0, 0o600), scope["observed"])
    need(plan.scope() == scope, "RETAINED_SCOPE_AND_BYTES_CHANGED")
    return plan


def _recover_policy(plan, host, reference):
    """Recover an interrupted attempt without another runtime restart.

    This is exclusively for a previously signed and already claimed operation.
    No fresh grant, replay, second restart or replacement container is allowed.
    """
    need(host._held and host._own_reference == reference, "EXACT_RECOVERY_AUTHORITY")
    host._admission(plan, execution=True)
    item = json.loads(install.read(host._path(plan, "intent"), 0, 0o400))
    need(item.get("original_signed_claim") == reference
         and item.get("native_scope_sha256") == plan.digest
         and item.get("status") == "intent", "RETAINED_INTENT_CONFLICT")
    verified = plan.review()
    target = verified.registration.target
    result_path = host._path(plan, "result")
    if os.path.lexists(result_path):
        row = json.loads(install.read(result_path, 0, 0o400))
        need(row.get("original_signed_claim") == reference
             and row.get("native_scope_sha256") == plan.digest,
             "RETAINED_RESULT_CONFLICT")
        if row.get("status") == "activated_verified":
            return "activated_verified"
        need(row.get("status") == "disabled_rollback_verified",
             "RETAINED_RESULT_STATUS")
        need(row.get("policy_sha256") == verified.disabled_sha256,
             "RETAINED_RESULT_DISABLED_HASH")
    current = root_json._verified_existing(target, maximum=verified.registration.maximum_bytes)
    if current == verified.enabled:
        host._admission(plan, execution=True)
        root_json._atomic_root_file(target, before=current, after=verified.disabled,
                                   maximum=verified.registration.maximum_bytes)
        current = root_json._verified_existing(target, maximum=verified.registration.maximum_bytes)
    need(current in (None, verified.disabled), "UNSAFE_INTERRUPTED_POLICY")
    need(host._services(plan.registry) == plan.observed["services"],
         "INTERRUPTED_PEER_IDENTITY_CHANGED")
    if current == verified.disabled:
        need(host._effective(plan, verified.registration.consumer)
             == verified.disabled_sha256, "INTERRUPTED_DISABLED_READBACK")
    if not os.path.lexists(result_path):
        host._receipt(plan, "result", reference["claim_id"], {
            "status": "disabled_rollback_verified",
            "policy_sha256": verified.disabled_sha256})
    return "disabled_rollback_verified"


def _publication_schema_validator(registration):
    if registration["validator"] == "datto.owner.api.v1":
        # Root admission uses the exact reviewed source document; the existing
        # Runtime live-parser check separately applies the trusted Owner policy.
        expected = json.loads((Path(__file__).resolve().parents[1] /
                               "config/datto-owner-api-policy.json").read_text())
        def validate(row):
            need(isinstance(row, dict)
                 and type(row.get("enabled")) is bool
                 and {k: v for k, v in row.items() if k != "enabled"} ==
                     {k: v for k, v in expected.items() if k != "enabled"}
                 and expected["enabled"] is False,
                 "DATTO_OWNER_API_SCHEMA")
        return validate
    if registration["validator"] == "autotask.owner.group.v1":
        from uuid import UUID
        fields = {
            "schema_version", "policy_id", "enabled", "organization_id",
            "microsoft_tenant_id", "bound_owner_policy_id",
            "owner_group_name", "owner_group_object_id", "capability",
            "approval_required", "provider_execution_uses_jason_service_identity",
        }
        def validate(row):
            need(isinstance(row, dict) and set(row) == fields
                 and row["schema_version"] == "1.0"
                 and row["policy_id"] == registration["policy_id"]
                 and type(row["enabled"]) is bool
                 and row["organization_id"] == "aot"
                 and row["bound_owner_policy_id"] == "aot-jason-owner-exact-entra-v1"
                 and row["capability"] == "service.entity.mutate"
                 and row["approval_required"] is True
                 and row["provider_execution_uses_jason_service_identity"] is True
                 and isinstance(row["owner_group_name"], str)
                 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,79}",
                                  row["owner_group_name"]) is not None,
                 "AUTOTASK_OWNER_GROUP_SCHEMA")
            for name in ("microsoft_tenant_id", "owner_group_object_id"):
                value = row[name]
                try:
                    correct = isinstance(value, str) and str(UUID(value)) == value
                    correct = correct and UUID(value).int != 0
                except (ValueError, TypeError, AttributeError):
                    correct = False
                need(correct, "AUTOTASK_OWNER_GROUP_UUID")
        return validate
    return lambda row: root_json.need(
        set(row) == {"schema_version", "policy_version", "enabled",
                     "calendar", "reminder_business_minutes",
                     "escalation_business_minutes", "fallback_email",
                     "events", "templates"}, "TEAMS_WORKFLOW_SCHEMA")


def dispatch_publication_handoff(pins, body):
    """The unchanged root executor supplies a signed retained Teams claim.

    Caller scope alone cannot select the action; a separate independently
    admitted generation and production@2 grant must already exist.
    """
    admission(pins)
    need(set(body) == {"scope_sha256", "reference"}, "ORIGINAL_HANDOFF")
    a.reference_fields(body["reference"])
    from tools import owner_objective_maintenance_anchor as anchor
    _, store, _ = anchor.context(p, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"].get("action") == ACTION and
         sha(p.canonical(offer["scope"])) == body["scope_sha256"],
         "EXACT_REVIEWED_OFFER")
    scope = offer["scope"]
    host = RootJsonPolicyHost(scope["source_sha"], scope["reviewed_sha"])
    retained = os.path.lexists(p.LEDGER / (sha(p.canonical(scope)) + ".intent.json"))
    plan = _retained_plan(scope) if retained else host.inspect(scope["bundle"])
    host.plan = plan
    need(plan.scope() == scope and profile(plan).material() == offer["profile"]
         and profile(plan).sha256 == offer["profile_sha256"],
         "CURRENT_REVIEW_CHANGED")
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg = json.loads(plan.native_config)
    need(install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy,
         "ORIGINAL_OWNER_POLICY_CHANGED")
    worker.TRUSTED = Path(__file__).parents[1]
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    verify_installed_policy()
    ports = dict(authenticator=authenticator, allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"], registered_profiles=(profile(plan),),
        allowed_components=frozenset({COMPONENT}),
        current_owner_identity=lambda tenant, oid: worker.active_owner(cfg, tenant, oid,
            capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))
    retained_store = RootObjectiveStore()
    envelope = store._read(store._plan(body["reference"]["approval_id"]) /
                           "verified-decision.json")["signed_envelope"]
    decision = SignedRootJsonPolicyDecision(
        store=retained_store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports,
        clock=lambda: datetime.now(timezone.utc))
    with host.lock():
        if retained:
            reference, prior = decision.retained(plan)
            need(reference == body["reference"], "RETAINED_ORIGINAL_SIGNED_CLAIM")
            host._own_reference = reference
            state = _recover_policy(plan, host, reference)
            need(prior is None or prior.get("status") in (
                "verified", "verified_rolled_back"), "CONFLICTING_CANONICAL_OUTCOME")
        else:
            reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
                native_preflight=lambda ref: host.inspect(scope["bundle"]).scope() == scope)
            need(reference == body["reference"], "SIGNED_ORIGINAL_HANDOFF")
            host._own_reference = reference
            review = plan.review()
            outcome = root_json.apply_reviewed_policy(
            review,
            schema_validator=_publication_schema_validator(plan.registry),
            verify_signed_claim=lambda manifest: reference["claim_id"]
                if manifest == review.manifest_sha256 else
                (_ for _ in ()).throw(PermissionError("EXACT_MANIFEST_MISMATCH")),
            verify_admission=lambda: host._admission(plan, execution=True),
            observe_services=lambda: host._snapshot(plan),
            restart_one_consumer=lambda name: host._restart(plan, name),
            read_effective_policy_sha256=lambda name: host._effective(plan, name),
            write_immutable_intent=lambda scope, claim, payload:
                host._record_reviewed(plan, "intent", claim, payload),
            write_immutable_result=lambda scope, claim, payload:
                host._receipt(plan, "result", claim, payload))
            need(outcome["status"] == "activated_verified", "NATIVE_EFFECT")
            state = "activated_verified"
    if state == "activated_verified":
        decision.complete(plan, native_readback=lambda ref: host._readback(plan, ref))
    else:
        result_raw = install.read(host._path(plan, "result"), 0, 0o400)
        proof = sha(result_raw)
        store.complete_verified_rollback(approval_id=body["reference"]["approval_id"],
            step_index=0, at=datetime.now(timezone.utc),
            native_proof=lambda claim: proof if
                claim["claim_id"] == body["reference"]["claim_id"] else None)
    need(json.loads(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body,
         "RETAINED_HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return {"status": "verified", "scope_sha256": plan.digest}
