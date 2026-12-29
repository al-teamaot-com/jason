"""Dormant, exact authority-action enrollment at an independent Root boundary.

This is NOT an extension of maintenance refresh 1.0.0. An independently
installed anchor must explicitly admit the version-2 action before review or
execution. No CLI, mutable-helper dispatch, grant, or production admission is
installed by importing this source. The canonical Teams store remains the
only decision authority; the existing native ledger retains transaction proof.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import importlib.util
import sys
import json
from pathlib import Path
import re

from tools import owner_objective_current_install_plan as p

ACTION = "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY"
SCHEMA = "authority-enrollment-v1"
CONTRACT = ("release.approval.maintenance.refresh", "2.0.0")
COMPONENT = "approval-infrastructure"
POLICY = p.PUBLIC / "authority-grant-actions.json"
POLICY_SOURCE = "config/authority-grant-actions.example.json"
ROUTE_SOURCE = "config/authority-grant-approval-route.example.json"
SOURCE_FILES = (POLICY_SOURCE, ROUTE_SOURCE)
IMPLEMENTATION = "tools/owner_objective_authority_enrollment.py"
OWNER_READER = "implementation/kernel/owner_authorization_policy.py"
ACTION_CAPABILITIES = ("authority.grant.create", "authority.grant.revoke")
TARGETS = {p.APPROVAL_POLICY: (1000, 0o600), p.CONFIG: (0, 0o600),
           p.REGISTRATION: (0, 0o444), POLICY: (0, 0o444)}
ROUTE_ID = "finite-client-authority"
EXPECTED_ROUTE = dict(id=ROUTE_ID, approval_classes=["owner"],
    risk_levels=["critical"], data_classifications=["internal"],
    permission_modes=["execute"], requester_kinds=["service"],
    registry_metadata=dict(resource_types=["authority_grant"],
                           authority_enrollment=["true"], operation=["create", "revoke"]))
# Container names are a fixed part of the existing composition, never request input.
CONSUMERS = ("jason-runtime", "jason-mcp-pilot")
GRANT_FIELDS = {"grant_id", "subject_id", "capability", "organization_id", "client_id",
                "permission", "approval_required", "effective_from", "effective_until", "status"}


def need(ok, code):
    if not ok:
        raise PermissionError("AUTHORITY_ENROLLMENT_" + code)


def document(raw, maximum=1_000_000):
    need(isinstance(raw, bytes) and 0 < len(raw) <= maximum, "DOCUMENT_BYTES")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            need(key not in result, "DUPLICATE_KEY")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError) as exc:
        raise PermissionError("AUTHORITY_ENROLLMENT_DOCUMENT") from exc
    need(isinstance(value, dict), "DOCUMENT_OBJECT")
    return value


@lru_cache(maxsize=1)
def _shared_owner_validator():
    # Import exactly the reader in this independently pinned closure. A regular
    # kernel package elsewhere on sys.path must not hide this namespace file.
    # The same shared source is used; there is no second identity parser.
    path = Path(__file__).resolve().parents[1] / OWNER_READER
    spec = importlib.util.spec_from_file_location("_jason_independent_owner_policy", path)
    need(spec is not None and spec.loader is not None, "PINNED_OWNER_READER")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.validate_policy


def owner_from(raw):
    owner = _shared_owner_validator()(document(raw, 4096))
    need(owner.enabled, "OWNER_DISABLED")
    return owner


def enabled_policy(raw):
    value = document(raw, 32768)
    need(set(value) == {"schema_version", "policy_version", "enabled", "maximum_grant_seconds",
                       "subject_kinds", "target_routes"}
         and value["schema_version"] == "1.0" and value["enabled"] is False
         and isinstance(value["policy_version"], str) and 0 < len(value["policy_version"]) <= 128
         and type(value["maximum_grant_seconds"]) is int
         and 60 <= value["maximum_grant_seconds"] <= 86400
         and value["subject_kinds"] == ["service"]
         and isinstance(value["target_routes"], list) and 1 <= len(value["target_routes"]) <= 32,
         "FINITE_SERVICE_POLICY")
    for rule in value["target_routes"]:
        need(isinstance(rule, dict) and set(rule) == {"permission", "risk_levels", "registry_metadata"}
             and rule["permission"] in ("observe", "execute")
             and isinstance(rule["risk_levels"], list) and rule["risk_levels"]
             and set(rule["risk_levels"]) <= {"low", "medium", "high"}
             and isinstance(rule["registry_metadata"], dict) and 1 <= len(rule["registry_metadata"]) <= 32,
             "TARGET_ROUTE")
        metadata = rule["registry_metadata"]
        for key, values in metadata.items():
            need(isinstance(key, str) and key.strip() == key and key
                 and isinstance(values, list) and values
                 and all(isinstance(v, str) and v.strip() == v and v for v in values), "TARGET_METADATA")
        selector = "read_only" if rule["permission"] == "observe" else "write_capability"
        need(metadata.get(selector) == ["true"]
             and not {"native_objective", "authority_enrollment"} & set(metadata), "TARGET_PRIVILEGE")
    value["enabled"] = True
    return p.canonical(value)


def merge_route(before, route, owner, requester):
    prior = document(before)
    need(document(route, 8192) == EXPECTED_ROUTE, "EXACT_ROUTE")
    after = deepcopy(prior)
    need(prior.get("schema_version") == "2.0" and prior.get("enabled") is True, "SHARED_POLICY")
    org = after["organizations"][owner.organization]
    service = org["service_requesters"][requester]
    need(org["class_roles"]["owner"] == ["owner"]
         and org["role_members"]["owner"] == [owner.owner_principal]
         and org["max_risk"] == 3 and org["production_allowed"] is True
         and org["request_retention_allowed"] is True
         and owner.owner_principal not in org["disabled_principals"]
         and requester not in org["disabled_principals"]
         and service["microsoft_tenant_id"] == owner.tenant and service["client_ids"] == [None]
         and ROUTE_ID not in service["route_ids"]
         and all(row["id"] != ROUTE_ID for row in org["routes"]), "EXISTING_OWNER_SERVICE_ROUTE")
    org["routes"].append(deepcopy(EXPECTED_ROUTE))
    service["route_ids"].append(ROUTE_ID)
    after["policy_version"] += "+finite-client-authority-v1"
    return p.canonical(after)


@dataclass(frozen=True)
class AuthorityEnrollmentPlan:
    source_sha: str
    reviewed_sha: str
    files: tuple[p.FileChange, ...]
    grants: tuple[dict, ...]
    preserved_grants: tuple[dict, ...]
    owner_policy: bytes
    subject: dict
    source: dict
    evidence: dict

    def scope(self):
        owner = owner_from(self.owner_policy)
        return dict(action=ACTION, scope_schema_id=SCHEMA,
            capability_name=CONTRACT[0], capability_version=CONTRACT[1],
            source_sha=self.source_sha, reviewed_sha=self.reviewed_sha,
            files=[file.scope() for file in self.files], grants=list(self.grants),
            grants_preserved=list(self.preserved_grants),
            source_files_sha256={name: p.hash_bytes(raw) for name, raw in self.source.items()},
            owner_policy_sha256=p.hash_bytes(self.owner_policy),
            owner_principal=owner.owner_principal, owner_oid=owner.owner_oid,
            tenant_id=owner.tenant, organization_id=owner.organization,
            requester_identity_id=self.subject["identity_id"], requester=self.subject,
            observed=self.evidence, authority_database=str(p.AUTHORITY),
            canonical_database=str(p.APPROVAL_DB), activation_ledger=str(p.LEDGER),
            temporarily_paused_listeners=[p.UNITS[1]],
            same_container_reload=self.evidence["consumers"],
            stop_timeout_seconds=30, readiness_timeout_seconds=180,
            production_container_replacement_allowed=False, provider_mutations_allowed=False,
            provider_grants_created=False, standing_local_action_grants=True,
            target_grants_require_original_signed_teams_decision=True,
            target_grants_require_exact_client_and_finite_expiry=True,
            independent_boundary_update_allowed=False,
            rollback="restore-exact-files-and-revoke-only-this-transaction-grants")

    @property
    def digest(self):
        return p.hash_bytes(p.canonical(self.scope()))


def build_plan(*, source_sha, reviewed_sha, observed, source, owner_policy, subject, grants, evidence):
    need(all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{40}", x)
             for x in (source_sha, reviewed_sha)), "SOURCE")
    need(set(observed) == set(TARGETS) and observed[POLICY] is None
         and all(isinstance(raw, bytes) and raw for path, raw in observed.items() if path != POLICY)
         and set(source) == set(SOURCE_FILES), "INITIAL_EXACT_FILES")
    owner = owner_from(owner_policy)
    cfg = document(observed[p.CONFIG])
    registration = document(observed[p.REGISTRATION])
    need(cfg.get("schema_version") == "2.0" and cfg.get("enabled") is True
         and cfg.get("operations") == list(p.MAINTENANCE_OPERATIONS)
         and cfg.get("owner_identity_id") == owner.owner_principal
         and cfg.get("owner_oid") == owner.owner_oid and cfg.get("tenant_id") == owner.tenant
         and cfg.get("policy_path") == str(p.APPROVAL_POLICY)
         and cfg.get("authority_db") == str(p.AUTHORITY) and cfg.get("bindings_db") == str(p.BINDINGS)
         and cfg.get("activation_path") == str(p.REGISTRATION)
         and cfg.get("policy_digest") == p.hash_bytes(observed[p.APPROVAL_POLICY]), "REGISTERED_BASELINE")
    # The separately admitted v2 contract must already be published. This plan
    # cannot add it to registration, grant itself native authority, or update its anchor.
    expected_registration = p.registration_for(cfg)
    need(cfg.get("maintenance_contract_version") == "2.0.0"
         and registration == expected_registration, "V2_INDEPENDENT_REGISTRATION_REQUIRED")
    need(isinstance(subject, dict) and subject.get("identity_id") == cfg["requester_identity_id"]
         and subject.get("identity_type") == "service" and subject.get("organization_id") == owner.organization
         and subject.get("status") == "active" and subject.get("client_id") is None
         and subject["identity_id"] != owner.owner_principal, "SERVICE_IDENTITY")
    need(isinstance(grants, tuple) and len(grants) == len(cfg["required_grants_sha256"])
         and {row["grant_id"]: p.hash_bytes(p.canonical(row)) for row in grants}
             == cfg["required_grants_sha256"]
         and all(row.get("status") == "active" and row.get("capability") not in ACTION_CAPABILITIES
                 for row in grants), "PRESERVED_NATIVE_GRANTS")
    need(isinstance(evidence, dict) and set(evidence) == {
        "predecessor_scope", "consumers", "protected_files", "native", "gates", "action_grants_absent", "action_contracts"}
         and re.fullmatch(r"[0-9a-f]{64}", evidence.get("predecessor_scope", ""))
         and evidence["action_grants_absent"] is True
         and set(evidence["consumers"]) == set(CONSUMERS), "READONLY_REVIEW_EVIDENCE")
    contracts = evidence["action_contracts"]
    need(isinstance(contracts, list) and len(contracts) == 2
         and [row.get("name") for row in contracts] == list(ACTION_CAPABILITIES)
         and all(set(row) == {"name", "version", "contract_token"} and row["version"] == "1.0.0"
                 and re.fullmatch(r"approval-contract-sha256:[0-9a-f]{64}", row["contract_token"])
                 for row in contracts), "EXACT_REVIEWED_LOCAL_CONTRACTS")
    for name, consumer in evidence["consumers"].items():
        need(set(consumer) == {"container_id", "image_id", "revision_sha"}
             and re.fullmatch(r"[0-9a-f]{64}", consumer["container_id"])
             and re.fullmatch(r"sha256:[0-9a-f]{64}", consumer["image_id"])
             and consumer["revision_sha"] == source_sha, "EXACT_REVIEWED_CONSUMER")
    after_policy = enabled_policy(source[POLICY_SOURCE])
    after_shared = merge_route(observed[p.APPROVAL_POLICY], source[ROUTE_SOURCE], owner, subject["identity_id"])
    after_cfg = dict(cfg, policy_digest=p.hash_bytes(after_shared))
    after_registration = dict(registration, policy_digest=after_cfg["policy_digest"])
    after = {p.APPROVAL_POLICY: after_shared, p.CONFIG: p.canonical(after_cfg),
             p.REGISTRATION: p.canonical(after_registration), POLICY: after_policy}
    files = tuple(p.FileChange(path, *TARGETS[path], observed[path], after[path]) for path in TARGETS)
    seed = p.hash_bytes(p.canonical(dict(schema=SCHEMA, source_sha=source_sha,
        policy_sha256=p.hash_bytes(after_policy), before_config_sha256=p.hash_bytes(observed[p.CONFIG]),
        predecessor=evidence["predecessor_scope"], review_evidence_sha256=p.hash_bytes(p.canonical(evidence)),
        owner=owner.owner_principal, requester=subject["identity_id"])))
    new = tuple(dict(grant_id="authority-action-v1-" + p.hash_bytes((seed+"|"+cap+"|"+principal).encode())[:32],
        subject_id=principal, capability=cap, organization_id=owner.organization, client_id=None,
        permission="execute", approval_required=principal == subject["identity_id"],
        effective_from=None, effective_until=None, status="active")
        for cap in ACTION_CAPABILITIES for principal in (owner.owner_principal, subject["identity_id"]))
    return AuthorityEnrollmentPlan(source_sha, reviewed_sha, files, new, deepcopy(grants),
        owner_policy, deepcopy(subject), dict(source), deepcopy(evidence))


def validate_plan(plan):
    need(type(plan) is AuthorityEnrollmentPlan, "PLAN_TYPE")
    rebuilt = build_plan(source_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha,
        observed={f.path: f.before for f in plan.files}, source=plan.source,
        owner_policy=plan.owner_policy, subject=plan.subject, grants=plan.preserved_grants, evidence=plan.evidence)
    need(rebuilt == plan, "EXACT_RECONSTRUCTED_PLAN")
    return plan


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    validate_plan(plan)
    cfg = document(next(f.before for f in plan.files if f.path == p.CONFIG))
    return ReviewedNativeProfile(COMPONENT, cfg["policy_digest"],
        "Enable approved finite client authority requests",
        "Enroll the exact reviewed finite client authority policy, one shared Owner route, and four "
        "local create/revoke action grants. Update only the corresponding native policy-digest pins. "
        "Pause the existing listener and restart the same reviewed Runtime and MCP containers, "
        "verify their loaded policy and registry, and retain the original signed decision and audit.",
        "No provider or client grant is created, no existing grant is reactivated, no image or container "
        "is replaced, and no independent Root boundary is updated. Every later target grant needs "
        "its own exact finite client scope and original signed Owner Teams decision.",
        ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1], "arguments": dict(
            component_id=COMPONENT, candidate_sha=plan.source_sha, rollback_sha=cfg["source_sha"],
            scope_sha256=plan.digest, manifest_sha256=plan.digest,
            action_id=ACTION, scope_schema_id=SCHEMA)},), maximum_lifetime_seconds=900)


def admission(pins):
    """Pure exact predicate called only after the independent anchor verifies pins.

    Schema 1 and ordinary refresh deliberately cannot admit this action. The
    schema-2 pin record itself must be installed by a separately reviewed trust
    transition; this transaction cannot write that path or those bytes.
    """
    if isinstance(pins, dict) and pins.get("schema_version") == "3.0":
        from tools.owner_objective_anchor_successor import admitted_action
        return admitted_action(pins, ACTION, SCHEMA)
    need(isinstance(pins, dict) and pins.get("schema_version") == "2.0"
         and set(pins) == {"schema_version", "source_sha", "files_sha256", "admitted_actions"},
         "INDEPENDENT_V2_BOUNDARY_REQUIRED")
    expected = dict(action_id=ACTION, scope_schema_id=SCHEMA,
                    capability_name=CONTRACT[0], capability_version=CONTRACT[1])
    need(pins["admitted_actions"] == [expected]
         and set(pins["files_sha256"]) == set(p.ANCHOR_FILES) | {IMPLEMENTATION, OWNER_READER}
         and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in pins["files_sha256"].values()),
         "INDEPENDENT_ACTION_NOT_ADMITTED")
    return expected


def reference_fields(reference):
    need(isinstance(reference, dict) and set(reference) == {
        "approval_id", "plan_fingerprint", "step_index", "claim_id", "owner_evidence_sha256"}
         and re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", reference["approval_id"])
         and type(reference["step_index"]) is int and reference["step_index"] == 0
         and all(re.fullmatch(r"[0-9a-f]{64}", reference[k]) for k in
                 ("plan_fingerprint", "claim_id", "owner_evidence_sha256")), "ORIGINAL_TEAMS_REFERENCE")
    return dict(reference)


class SignedAuthorityEnrollmentDecision:
    """Original signed Teams claim, independently reverified; no actor/boolean approval."""
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)
    def __init__(self, *, store, approval_id, signed_envelope, verify_ports, clock):
        from tools.pmv4_teams_objective_store import RootObjectiveStore
        need(isinstance(store, RootObjectiveStore), "CANONICAL_STORE")
        self.store, self.approval_id, self.signed_envelope = store, approval_id, signed_envelope
        self.verify_ports, self.clock = verify_ports, clock

    def retained(self, plan):
        from tools.scoped_backport_coordinated import teams_reference
        expected = self._profile(plan)
        claim, outcome = self.store.historical_native_claim(
            approval_id=self.approval_id, step_index=0, signed_envelope=self.signed_envelope,
            authenticator=self.verify_ports["authenticator"],
            allowed_machine_identities=self.verify_ports["allowed_machine_identities"])
        step = expected.expected_steps()[0]
        need({k: claim["step_material"].get(k) for k in step} == step, "SIGNED_EXACT_V2_SCOPE")
        reference = teams_reference(claim, capability=self._contract[0], version=self._contract[1], arguments=expected.steps[0]["arguments"])
        return reference_fields(reference), outcome

    def authorize(self, plan, *, boundary_pins, native_preflight):
        self._admission(boundary_pins)
        expected, ports = self._profile(plan), self.verify_ports
        owner = owner_from(plan.owner_policy)
        need(expected in ports.get("registered_profiles", ())
             and expected.component_id in ports.get("allowed_components", ())
             and expected.policy_digest == ports.get("policy_digest")
             and ports["current_owner_identity"](owner.tenant, owner.owner_oid) == owner.owner_principal,
             "CURRENT_INDEPENDENT_REGISTRATION_AND_OWNER")
        reference, outcome = self.retained(plan)
        need(outcome is None and native_preflight(reference) is True, "CURRENT_EXACT_BEFORE")
        step = expected.expected_steps()[0]
        def preflight(enrollment, material):
            return len(enrollment["material"]["requests"]) == 1 and {k: material.get(k) for k in step} == step
        claim = self.store.claim(approval_id=self.approval_id, step_index=0,
            signed_envelope=self.signed_envelope, at=self.clock(), verify_ports=ports,
            native_preflight=preflight, readback_only=True)
        from tools.scoped_backport_coordinated import teams_reference
        need(claim["already_verified"] is False and teams_reference(claim, capability=self._contract[0], version=self._contract[1],
             arguments=expected.steps[0]["arguments"]) == reference, "ORIGINAL_UNRESOLVED_CLAIM")
        return reference

    def complete(self, plan, *, native_readback):
        reference, outcome = self.retained(plan)
        receipt = native_receipt(plan, reference)
        if outcome is not None:
            need(outcome == receipt, "TERMINAL_RESULT_CONFLICT")
            return outcome
        actual = native_readback(reference)
        need(actual == receipt, "INDEPENDENT_LOADED_READBACK_REQUIRED")
        def exact(claim):
            from tools.scoped_backport_coordinated import teams_reference
            need(teams_reference(claim, capability=self._contract[0], version=self._contract[1], arguments=self._profile(plan).steps[0]["arguments"])
                 == reference, "READBACK_CLAIM_CHANGED")
            return actual
        return self.store.complete_from_native_readback(approval_id=self.approval_id, step_index=0,
                                                        native_readback=exact)


def native_receipt(plan, reference):
    reference_fields(reference)
    return dict(status="verified", **{k: reference[k] for k in
        ("approval_id", "plan_fingerprint", "step_index", "claim_id")},
        candidate_sha=plan.source_sha, scope_sha256=plan.digest, manifest_sha256=plan.digest)


def audit_event(plan, reference, grant, operation):
    reference_fields(reference)
    need(operation in ("create", "rollback"), "GRANT_OPERATION")
    owner = owner_from(plan.owner_policy)
    return dict(event_type="authority_action_enrollment_" + operation,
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
    """One transaction for all four fixed grants and their existing canonical audit.

    The independently authorized host supplies this same canonical DB connection
    under its existing UID. This primitive is not an approval or a dispatch path.
    A rollback retains revocation tombstones; no grant can ever be reactivated.
    """
    validate_plan(plan); reference_fields(reference)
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
        # A successful atomic four-row transaction cannot leave a mixed batch.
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


def verify_loaded_readbacks(plan, readbacks):
    """Validate health of the already-running cached processes, never a new composition."""
    validate_plan(plan)
    need(isinstance(readbacks, dict) and set(readbacks) == set(CONSUMERS), "LOADED_CONSUMERS")
    policy = next(file.after for file in plan.files if file.path == POLICY)
    shared = next(file.after for file in plan.files if file.path == p.APPROVAL_POLICY)
    for name, proof in readbacks.items():
        need(isinstance(proof, dict) and set(proof) == {
             "container_id", "image_id", "revision_sha", "healthy", "authority_grant_enrollment"}
             and {key: proof[key] for key in ("container_id", "image_id", "revision_sha")}
                 == plan.evidence["consumers"][name] and proof["healthy"] is True,
             "ACTUAL_CONSUMER_IDENTITY")
        state = proof["authority_grant_enrollment"]
        need(isinstance(state, dict) and set(state) == {"schema_version", "status", "loaded_policy_sha256",
            "current_policy_sha256", "loaded_approval_policy_sha256", "current_approval_policy_sha256",
            "native_policy_sha256", "contracts", "workflow_ready", "process_id"}
             and state["schema_version"] == "1.0" and state["status"] == "ready"
             and state["loaded_policy_sha256"] == state["current_policy_sha256"] == p.hash_bytes(policy)
             and state["loaded_approval_policy_sha256"] == state["current_approval_policy_sha256"]
                 == state["native_policy_sha256"] == p.hash_bytes(shared)
             and state["contracts"] == plan.evidence["action_contracts"]
             and state["workflow_ready"] is True and type(state["process_id"]) is int
             and state["process_id"] > 0, "ACTUAL_LOADED_POLICY_AND_REGISTRY")
    return deepcopy(readbacks)


def retained_intent(plan, reference):
    validate_plan(plan); reference_fields(reference)
    encode = lambda raw: None if raw is None else base64.b64encode(raw).decode()
    return dict(scope=plan.scope(), scope_sha256=plan.digest, owner_oid=owner_from(plan.owner_policy).owner_oid,
        authority_kind="verified_original_teams_plan", teams_claim=reference,
        owner_policy=encode(plan.owner_policy),
        source={name: encode(raw) for name, raw in plan.source.items()},
        images=[dict(path=str(f.path), before=encode(f.before), after=encode(f.after)) for f in plan.files])


def restore_intent(row):
    need(isinstance(row, dict) and set(row) == {"scope", "scope_sha256", "owner_oid", "authority_kind", "teams_claim",
         "owner_policy", "source", "images"} and row["authority_kind"] == "verified_original_teams_plan",
         "RETAINED_INTENT")
    scope = row["scope"]
    need(scope.get("action") == ACTION and scope.get("scope_schema_id") == SCHEMA
         and row["scope_sha256"] == p.hash_bytes(p.canonical(scope)), "RETAINED_SCOPE")
    reference_fields(row["teams_claim"])
    decode = lambda value: None if value is None else base64.b64decode(value, validate=True)
    need(len(row["images"]) == len(TARGETS)
         and {item["path"] for item in row["images"]} == {str(path) for path in TARGETS}, "RETAINED_TARGETS")
    plan = build_plan(source_sha=scope["source_sha"], reviewed_sha=scope["reviewed_sha"],
        observed={Path(item["path"]): decode(item["before"]) for item in row["images"]},
        source={name: decode(raw) for name, raw in row["source"].items()},
        owner_policy=decode(row["owner_policy"]), subject=scope["requester"],
        grants=tuple(scope["grants_preserved"]), evidence=scope["observed"])
    need(retained_intent(plan, row["teams_claim"]) == row, "RETAINED_EXACT_IMAGES")
    return plan, row["teams_claim"]


def transact(plan, *, host, decision):
    """Narrow host transaction; source ports do not themselves grant live authority.

    `boundary_pins` must come from verify_anchor(), never mutable worker config.
    `inspect_for_teams` verifies protected source, current Owner/binding, exact
    before images, native locks/gates, unchanged consumers and no pending peer
    plan. `verify_loaded` must query each running process's actual composition.
    A filesystem-only probe or newly constructed registry cannot satisfy it.
    """
    validate_plan(plan)
    need(type(decision) is SignedAuthorityEnrollmentDecision, "SIGNED_TEAMS_REQUIRED")
    with host.lock():
        admission(host.boundary_pins())
        reference = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda ref: host.inspect_for_teams(plan, ref) == plan)
        host.retain_intent(retained_intent(plan, reference))
        try:
            host.pause_consumers(plan)
            host.verify_quiescent(plan)
            host.compare_and_set_grants(plan, reference, rollback=False)
            for file in plan.files:  # enabled Root policy is deliberately last
                host.apply_file(file)
            host.verify_images_and_grants(plan, reference, after=True)
            host.retain_ready(plan, reference)
        except BaseException:
            # Once ready is durable, a resumed process might have accepted a
            # subsequent signed action. Never erase committed policy/grants.
            if not host.ready_retained(plan, reference):
                rollback(plan, host=host, reference=reference)
            raise
        host.resume_consumers(plan)
        verify_loaded_readbacks(plan, host.verify_loaded(plan, reference))
        host.retain_result(plan, reference, "authority_enrollment_verified")
        return decision.complete(plan, native_readback=lambda ref: host.readback(plan, ref))


def rollback(plan, *, host, reference):
    need(not host.ready_retained(plan, reference), "COMMITTED_CANNOT_ROLL_BACK")
    host.pause_consumers(plan)
    host.verify_quiescent(plan)
    # Validate every current image before restoring any of them. A foreign
    # edit or grant produces a held transaction, never destructive guessing.
    host.verify_recoverable_images(plan)
    host.compare_and_set_grants(plan, reference, rollback=True)
    for file in reversed(plan.files):
        host.restore_file(file)
    host.verify_images_and_grants(plan, reference, after=False)
    host.resume_consumers(plan)
    host.verify_restored_consumers(plan)
    host.retain_result(plan, reference, "authority_enrollment_rollback_verified")


def recover(row, *, host, decision):
    """Recovery reads the original claim; it never creates another grant effect.

    Missing ready means exact rollback, including after original approval
    expiry. Durable ready means only same-container restore and independent
    loaded-state readback. No TTL extension, re-approval or grant reactivation.
    """
    plan, reference = restore_intent(row)
    need(type(decision) is SignedAuthorityEnrollmentDecision, "SIGNED_TEAMS_REQUIRED")
    with host.lock():
        admission(host.boundary_pins())
        retained, outcome = decision.retained(plan)
        need(retained == reference and host.retained_intent(plan) == row, "RECOVERY_ORIGINAL_CLAIM")
        if outcome is not None:
            need(outcome == native_receipt(plan, reference), "RECOVERY_TERMINAL_OUTCOME")
            verify_loaded_readbacks(plan, host.verify_loaded(plan, reference))
            return outcome
        if not host.ready_retained(plan, reference):
            rollback(plan, host=host, reference=reference)
            # The caller closes this as verified rollback through the existing
            # Root store complete_verified_rollback port, never as success.
            return {"status": "authority_enrollment_rollback_verified", "scope_sha256": plan.digest}
        host.verify_images_and_grants(plan, reference, after=True)
        host.resume_consumers(plan)
        verify_loaded_readbacks(plan, host.verify_loaded(plan, reference))
        host.retain_result(plan, reference, "authority_enrollment_verified")
        return decision.complete(plan, native_readback=lambda ref: host.readback(plan, ref))


# Fixed adapter for the existing independently pinned anchor and queue. It is
# unreachable under schema 1; there is no bootstrap or independent service.
from tools import owner_objective_current_install as install
from contextlib import contextmanager
from datetime import datetime, timezone
import os
import sqlite3
import stat
import subprocess
import time

_HEALTH_PORTS = {"jason-runtime": 8080, "jason-mcp-pilot": 8000}
# The deployed MCP process has no Docker HEALTHCHECK. Its fixed loopback
# endpoint is the existing readiness authority; this does not alter its config.
MCP_HEALTH_PROGRAM = """import sys,urllib.request
with urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=5) as response:
 assert response.status==200
 raw=response.read(65537);assert 0<len(raw)<=65536
 sys.stdout.buffer.write(raw)
"""


def validate_mcp_readiness(raw):
    try:
        value = document(raw, 65536)
    except (PermissionError, ValueError, TypeError) as exc:
        raise PermissionError("AUTHORITY_ENROLLMENT_MCP_READINESS_RESPONSE") from exc
    capabilities = value.get("write_capabilities")
    enabled = value.get("write_tools_enabled")
    need(value.get("status") == "ok" and value.get("service") == "jason-mcp"
         and value.get("mcp_path") == "/mcp"
         and isinstance(capabilities, list)
         and all(isinstance(item, str) and item and item.strip() == item for item in capabilities)
         and len(capabilities) == len(set(capabilities))
         and type(enabled) is bool and enabled == bool(capabilities)
         and value.get("mode") == ("governed-read-plus-actions" if enabled else "read-only"),
         "MCP_READINESS_RESPONSE")
    return value


def mcp_process_identity(row):
    # This is the existing canonical configuration projection. A local import
    # avoids the authority/domain module cycle and never imports an application.
    from tools.owner_objective_ticket_core_release import config_fingerprint
    state = row.get("State", {}) if isinstance(row, dict) else {}
    need(isinstance(row, dict) and row.get("Name") == "/jason-mcp-pilot"
         and isinstance(row.get("Id"), str) and re.fullmatch(r"[0-9a-f]{64}", row["Id"])
         and isinstance(row.get("Image"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", row["Image"])
         and isinstance(row.get("Config"), dict) and isinstance(row.get("HostConfig"), dict)
         and isinstance(state, dict) and state.get("Running") is True
         and type(state.get("Pid")) is int and state["Pid"] > 0
         and isinstance(state.get("StartedAt"), str) and state["StartedAt"],
         "ACTUAL_MCP_PROCESS_REQUIRED")
    return dict(container_id=row["Id"], image_id=row["Image"],
        configuration_sha256=config_fingerprint(row), running=True,
        pid=state["Pid"], started_at=state["StartedAt"])


def mcp_readiness(row, *, docker, read_container):
    """Read the fixed endpoint of one unchanged, actually running MCP process."""
    need(callable(docker) and callable(read_container), "FIXED_MCP_READINESS_PORTS")
    before = mcp_process_identity(row)
    raw = docker("exec", "--user", "1000:1000", before["container_id"],
                 "python3", "-I", "-B", "-c", MCP_HEALTH_PROGRAM, timeout=15)
    validate_mcp_readiness(raw)
    current = read_container()
    need(mcp_process_identity(current) == before, "MCP_PROCESS_CHANGED_DURING_READINESS")
    return current


_HEALTH_CODE = """import json,sys,urllib.request
port=int(sys.argv[1]);assert port in (8080,8000)
with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/healthz',timeout=5) as response:
 assert response.status==200
 data=response.read(65537);assert len(data)<=65536
 value=json.loads(data)
 print(json.dumps(value['authority_grant_enrollment'],sort_keys=True))
"""
_CONTRACT_CODE = """import json,sys
from datetime import datetime,timezone
from jason_runtime.authority_grant_actions import register_actions,validate_policy
from jason_runtime.registry_approval_policy import contract_token
class Registry:
 def __init__(self):self.items=[]
 def list_all(self):return self.items
 def register(self,value):self.items.append(value)
caps=Registry();providers=Registry()
assert register_actions(capabilities=caps,providers=providers,now=datetime.now(timezone.utc),
 policy=validate_policy(json.loads(sys.stdin.read(32769))))
print(json.dumps([dict(name=c.capability_name,version=c.version,contract_token=contract_token(c))
 for c in caps.items],sort_keys=True))
"""
# This fixed UID1000 port uses the canonical authority schema after both
# consumers are paused. It accepts no DB path, executable or arbitrary query.
_GRANT_CODE = """import json,os,sqlite3,stat,sys
from pathlib import Path
assert os.geteuid()==1000
sys.path[:0]=[__PINNED_AUTHORITY_ANCHOR__]
from tools.owner_objective_authority_enrollment import restore_intent,grant_transition
from tools.owner_objective_current_install_plan import AUTHORITY
row=json.loads(sys.stdin.read(2_000_001));assert set(row)=={'intent','rollback'}
assert type(row['rollback']) is bool
info=AUTHORITY.lstat();assert stat.S_ISREG(info.st_mode) and info.st_uid==info.st_gid==1000
assert info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600 and AUTHORITY.resolve()==AUTHORITY
plan,reference=restore_intent(row['intent'])
with sqlite3.connect(str(AUTHORITY),timeout=10) as db:
 print(grant_transition(db,plan,reference,rollback=row['rollback']))
"""


class AuthorityEnrollmentHost(install.RefreshHost):
    """Only fixed existing consumers, files, locks, ledger and canonical grants."""
    def __init__(self, candidate, reviewed):
        super().__init__(p, candidate, reviewed)
        self.plan = None

    def boundary_pins(self):
        from tools.owner_objective_maintenance_anchor import authority_boundary_pins
        return authority_boundary_pins()

    def mutation_boundary(self):
        from tools.owner_objective_maintenance_anchor import authority_boundary_pins
        authority_boundary_pins(execution=True)
        need(self.plan is not None, "HOST_EXACT_PLAN_REQUIRED")

    def _read_optional(self, path):
        if path == POLICY and not os.path.lexists(path):
            return None
        return install.read(path, *TARGETS[path])

    def _container(self, name, expected=None):
        need(name in CONSUMERS, "FIXED_CONSUMER")
        rows = json.loads(install.run("/usr/bin/docker", "inspect", "--type", "container", name, timeout=20))
        need(isinstance(rows, list) and len(rows) == 1, "CONSUMER_EXISTS")
        row = rows[0]
        need(row["Name"] == "/" + name, "CONSUMER_NAME")
        identity = dict(container_id=row["Id"], image_id=row["Image"],
                        revision_sha=row["Config"]["Labels"].get("org.opencontainers.image.revision"))
        if expected is not None:
            need(identity == expected, "SAME_CONSUMER_IMAGE_REQUIRED")
        return row, identity

    def _consumer_healthy(self, name, row):
        need(name in CONSUMERS, "FIXED_CONSUMER")
        if name == "jason-mcp-pilot":
            mcp_readiness(row,
                docker=lambda *args, **kwargs: install.run("/usr/bin/docker", *args, **kwargs),
                read_container=lambda: self._container(name)[0])
            return True
        return row["State"]["Running"] is True and (row["State"].get("Health") or {}).get("Status") == "healthy"

    def _db(self):
        # Read-only observers never instantiate or migrate the canonical store.
        info = p.AUTHORITY.lstat()
        need(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 1000
             and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
             and p.AUTHORITY.resolve() == p.AUTHORITY, "CANONICAL_DB_CUSTODY")
        db = sqlite3.connect("file:" + str(p.AUTHORITY) + "?mode=ro", uri=True, timeout=3)
        db.execute("PRAGMA query_only=ON")
        return db

    def _protected_paths(self):
        return {p.OWNER_POLICY: (0, 0o444), p.NATIVE_POLICY: (0, 0o600), p.HOST_POLICY: (0, 0o600),
            p.GATEWAY_PEM: (0, 0o444), p.ANCHOR_CONFIG: (0, 0o400),
            **{path: (0, 0o644) for path in p.UNIT_SOURCES},
            **{p.TRUSTED / name: (0, 0o444) for name in p.TRUSTED_FILES},
            **{p.NATIVE / name: (0, 0o444) for name in p.NATIVE_FILES.values()}}

    def _protected(self):
        return {str(path): p.hash_bytes(install.read(path, *mode))
                for path, mode in self._protected_paths().items()}

    def inspect(self):
        from tools.owner_objective_maintenance_anchor import verify_review_source, context
        pins = self.boundary_pins()
        cfg, _, ports = context(p, pins)
        need(cfg.get("maintenance_contract_version") == CONTRACT[1], "V2_REGISTRATION_REQUIRED")
        verify_review_source(p, self.candidate, self.reviewed)
        observed = {path: self._read_optional(path) for path in TARGETS}
        source = {name: install.git("show", self.candidate + ":" + name) for name in SOURCE_FILES}
        need(all(raw == install.git("show", self.reviewed + ":" + name) for name, raw in source.items()),
             "PROTECTED_REVIEWED_POLICY_BYTES")
        owner_raw = install.read(p.OWNER_POLICY, 0, 0o444)
        owner = owner_from(owner_raw)
        need(ports["current_owner_identity"](owner.tenant, owner.owner_oid) == owner.owner_principal,
             "CURRENT_OWNER_BINDING")
        # Reuse the existing key/token/native-grant custody verification.
        _, grants = self.preserved(cfg)
        db = self._db()
        try:
            saved = db.execute("SELECT payload FROM identities WHERE identity_id=?", (cfg["requester_identity_id"],)).fetchone()
            need(saved is not None, "REQUESTER_IDENTITY")
            subject = json.loads(saved[0])
            for principal in (owner.owner_principal, subject["identity_id"]):
                for raw, in db.execute("SELECT payload FROM authority_grants WHERE subject_id=?", (principal,)):
                    grant = json.loads(raw)
                    need(not (grant.get("capability") in ACTION_CAPABILITIES and grant.get("status") == "active"),
                         "ACTION_AUTHORITY_ALREADY_EXISTS")
        finally:
            db.close()
        consumers = {}; contracts = None
        for name in CONSUMERS:
            row, identity = self._container(name)
            need(self._consumer_healthy(name, row), "HEALTHY_EXISTING_CONSUMER")
            consumers[name] = identity
            # Pure candidate contract construction, not application composition
            # or loaded-state proof. Actual readiness uses the running HTTP process.
            actual = json.loads(install.run("/usr/bin/docker", "exec", "-i", "--user", "1000:1000", name,
                "python3", "-B", "-c", _CONTRACT_CODE, input=enabled_policy(source[POLICY_SOURCE]), timeout=30))
            need(contracts is None or actual == contracts, "CONSUMER_CONTRACT_PARITY")
            contracts = actual
        evidence = dict(predecessor_scope=p.hash_bytes(p.canonical(pins)), consumers=consumers,
            protected_files=self._protected(), native=self.native_observation(), gates=self.gates(),
            action_grants_absent=True, action_contracts=contracts)
        plan = build_plan(source_sha=self.candidate, reviewed_sha=self.reviewed, observed=observed,
            source=source, owner_policy=owner_raw, subject=subject, grants=grants, evidence=evidence)
        db = self._db()
        try:
            need(all(db.execute("SELECT 1 FROM authority_grants WHERE grant_id=?", (g["grant_id"],)).fetchone() is None
                     for g in plan.grants), "FRESH_GRANT_IDS_REQUIRED")
        finally:
            db.close()
        self.plan = plan
        return plan

    def inspect_for_teams(self, plan, reference):
        self._own_refresh = dict(reference=reference, scope_sha256=plan.digest)
        actual = self.inspect()
        need(actual == plan, "HOST_REVIEW_CHANGED")
        return actual

    def _path(self, plan, suffix):
        need(re.fullmatch(r"[0-9a-f]{64}", plan.digest), "LEDGER_SCOPE")
        return p.LEDGER / (plan.digest + "." + suffix + ".json")

    def _record(self, plan, suffix, value):
        self.mutation_boundary()
        path = self._path(plan, suffix)
        raw = p.canonical(value)
        if os.path.lexists(path):
            need(install.read(path, 0, 0o400, maximum=2_000_000) == raw, "IMMUTABLE_LEDGER_CONFLICT")
        else:
            install.write_root(path, None, raw, 0o400)

    def retain_intent(self, row):
        plan, reference = restore_intent(row)
        need(self.plan == plan and getattr(self, "_own_refresh", None) ==
             dict(reference=reference, scope_sha256=plan.digest), "HOST_ORIGINAL_CLAIM")
        self._record(plan, "intent", row)

    def retained_intent(self, plan):
        row = document(install.read(self._path(plan, "intent"), 0, 0o400, maximum=2_000_000), 2_000_000)
        actual, _ = restore_intent(row)
        need(actual == plan, "HOST_RETAINED_PLAN")
        return row

    def pause_consumers(self, plan):
        self.mutation_boundary(); self.retained_intent(plan)
        if install.state(p.UNITS[1]) == "active":
            install.systemctl("stop", p.UNITS[1])
        need(install.state(p.UNITS[1]) == "inactive", "LISTENER_PAUSED")
        for name in reversed(CONSUMERS):
            row, _ = self._container(name, plan.evidence["consumers"][name])
            if row["State"]["Running"]:
                install.run("/usr/bin/docker", "stop", "--time", "30", row["Id"], timeout=90)
        self.verify_quiescent(plan)

    def verify_quiescent(self, plan):
        need(install.state(p.UNITS[1]) == "inactive"
             and all(not self._container(name, plan.evidence["consumers"][name])[0]["State"]["Running"]
                     for name in CONSUMERS), "EXACT_CONSUMERS_QUIESCENT")
        need(self._protected() == plan.evidence["protected_files"], "PROTECTED_BOUNDARY_CHANGED")

    def compare_and_set_grants(self, plan, reference, *, rollback):
        self.mutation_boundary(); self.verify_quiescent(plan)
        row = self.retained_intent(plan)
        need(row["teams_claim"] == reference, "GRANT_ORIGINAL_CLAIM")
        code = _GRANT_CODE.replace("__PINNED_AUTHORITY_ANCHOR__", repr(str(p.active_anchor())))
        install.run(*install.AL, "/usr/bin/python3", "-I", "-B", "-c", code,
            input=p.canonical(dict(intent=row, rollback=rollback)), timeout=30)

    def apply_file(self, file):
        self.mutation_boundary(); self.verify_quiescent(self.plan)
        need(file in self.plan.files and (file.uid, file.mode) == TARGETS.get(file.path), "EXACT_FILE_WRITE")
        super().apply_file(file)

    def verify_images_and_grants(self, plan, reference, *, after):
        need(all(self._read_optional(f.path) == (f.after if after else f.before) for f in plan.files),
             "EXACT_FILE_READBACK")
        need(self._protected() == plan.evidence["protected_files"], "PROTECTED_READBACK_CHANGED")
        db = self._db()
        try: verify_grants(db, plan, reference, after=after)
        finally: db.close()

    def retain_ready(self, plan, reference):
        self.verify_quiescent(plan); self.verify_images_and_grants(plan, reference, after=True)
        self._record(plan, "ready", dict(status="authority_enrollment_ready_verified",
                     scope_sha256=plan.digest, teams_claim=reference))

    def ready_retained(self, plan, reference):
        path = self._path(plan, "ready")
        if not os.path.lexists(path): return False
        need(document(install.read(path, 0, 0o400)) == dict(status="authority_enrollment_ready_verified",
             scope_sha256=plan.digest, teams_claim=reference), "READY_ORIGINAL_SCOPE")
        return True

    def resume_consumers(self, plan):
        self.mutation_boundary(); self.retained_intent(plan)
        for name in CONSUMERS:
            row, _ = self._container(name, plan.evidence["consumers"][name])
            if not row["State"]["Running"]:
                install.run("/usr/bin/docker", "start", row["Id"], timeout=90)
        deadline = time.monotonic() + 180
        while True:
            try:
                ready = all(self._consumer_healthy(name,
                    self._container(name, plan.evidence["consumers"][name])[0]) for name in CONSUMERS)
                if ready: return
            except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
                pass  # The same bounded wait covers a process still starting.
            need(time.monotonic() < deadline, "CONSUMER_READINESS_TIMEOUT")
            time.sleep(1)

    def resume_listener(self):
        self.mutation_boundary()
        install.systemctl("start", p.UNITS[1])
        need(install.state(p.UNITS[1]) == "active", "LISTENER_RESTORED")

    def _health(self, name):
        return json.loads(install.run("/usr/bin/docker", "exec", "--user", "1000:1000", name,
            "python3", "-I", "-B", "-c", _HEALTH_CODE, str(_HEALTH_PORTS[name]), timeout=15))

    def _native_after_reload(self, plan):
        current = self.native_observation()
        before = deepcopy(plan.evidence["native"])
        for name in CONSUMERS:
            before["peers"][name]["started_at"] = current["peers"][name]["started_at"]
        need(current == before, "PROTECTED_PEERS_AND_DECISIONS_CHANGED")
        from tools.scoped_backport_four_unit_drift_reconcile import eval_guard
        drift = eval_guard(p.HOST_POLICY)
        need(drift["status"] == "pass" and drift["problems"] == [], "INDEPENDENT_DRIFT")

    def verify_loaded(self, plan, reference):
        self.verify_images_and_grants(plan, reference, after=True)
        self._native_after_reload(plan)
        results = {}
        for name in CONSUMERS:
            row, identity = self._container(name, plan.evidence["consumers"][name])
            results[name] = dict(identity, healthy=self._consumer_healthy(name, row),
                authority_grant_enrollment=self._health(name))
        return verify_loaded_readbacks(plan, results)

    def retain_result(self, plan, reference, status):
        need(status in ("authority_enrollment_verified", "authority_enrollment_rollback_verified"), "RESULT_STATUS")
        self._record(plan, "result", dict(status=status, scope_sha256=plan.digest, teams_claim=reference))

    def readback(self, plan, reference):
        need(self.retained_intent(plan)["teams_claim"] == reference and self.ready_retained(plan, reference),
             "SUCCESS_ORIGINAL_READY")
        need(document(install.read(self._path(plan, "result"), 0, 0o400)) == dict(
            status="authority_enrollment_verified", scope_sha256=plan.digest, teams_claim=reference), "SUCCESS_RESULT")
        self.verify_loaded(plan, reference)
        return native_receipt(plan, reference)

    def verify_recoverable_images(self, plan):
        need(all(self._read_optional(f.path) in (f.before, f.after) for f in plan.files), "FOREIGN_RECOVERY_IMAGE")

    def restore_file(self, file):
        self.mutation_boundary(); self.verify_quiescent(self.plan)
        need(file in self.plan.files, "RESTORE_EXACT_FILE")
        current = self._read_optional(file.path)
        need(current in (file.before, file.after), "RESTORE_FOREIGN_IMAGE")
        if current == file.before: return
        if file.before is None:
            need(file.path == POLICY and file.uid == 0 and current == file.after, "EXACT_CREATED_POLICY_ONLY")
            file.path.unlink(); install.sync(file.path.parent)
        else:
            install.Host.apply_file(self, p.FileChange(file.path, file.uid, file.mode, file.after, file.before))

    def verify_restored_consumers(self, plan):
        self._native_after_reload(plan)
        cfg = document(next(f.before for f in plan.files if f.path == p.CONFIG))
        for name in CONSUMERS:
            row, _ = self._container(name, plan.evidence["consumers"][name])
            state = self._health(name)
            need(self._consumer_healthy(name, row)
                 and state["status"] == "inactive" and state["loaded_policy_sha256"] is None
                 and state["current_policy_sha256"] is None and state["contracts"] == []
                 and state["workflow_ready"] is False
                 and state["loaded_approval_policy_sha256"] == state["current_approval_policy_sha256"]
                     == state["native_policy_sha256"] == cfg["policy_digest"], "RESTORED_LOADED_CONSUMERS")


def review_authority(candidate, reviewed, rollback_sha):
    host = AuthorityEnrollmentHost(candidate, reviewed)
    plan = host.inspect()
    cfg = document(next(f.before for f in plan.files if f.path == p.CONFIG))
    need(cfg["source_sha"] == rollback_sha, "REVIEW_ROLLBACK_SOURCE")
    reviewed_profile = profile(plan)
    return dict(scope=plan.scope(), profile=reviewed_profile.material(), profile_sha256=reviewed_profile.sha256)


def exact_before_scope(scope, *, handoff_absent=True):
    """Read-only no-effect proof for this fixed action; never import a mutable helper."""
    from tools.owner_objective_maintenance_anchor import authority_boundary_pins
    authority_boundary_pins()
    need(scope.get("action") == ACTION and scope.get("scope_schema_id") == SCHEMA
         and scope.get("capability_version") == CONTRACT[1]
         and len(scope["files"]) == len(TARGETS)
         and {row["path"] for row in scope["files"]} == {str(path) for path in TARGETS}, "PREFLIGHT_EXACT_SCOPE")
    digest = p.hash_bytes(p.canonical(scope))
    if os.path.lexists(p.LEDGER / (digest + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = AuthorityEnrollmentHost(scope["source_sha"], scope["reviewed_sha"])
    for row in scope["files"]:
        path = Path(row["path"]); uid, mode = TARGETS[path]
        need((row["uid"], row["mode"]) == (uid, oct(mode)), "PREFLIGHT_TARGET_MODE")
        raw = host._read_optional(path)
        if (None if raw is None else p.hash_bytes(raw)) != row["before_sha256"]:
            return False
    db = host._db()
    try:
        return all(db.execute("SELECT 1 FROM authority_grants WHERE grant_id=?", (row["grant_id"],)).fetchone() is None
                   for row in scope["grants"])
    finally:
        db.close()


def _historical_context(plan, pins):
    """Reauthenticate original evidence without requiring old policy after commit."""
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    cfg = document(next(file.before for file in plan.files if file.path == p.CONFIG))
    need(install.read(p.OWNER_POLICY, 0, 0o444) == plan.owner_policy, "HISTORICAL_OWNER_POLICY_CHANGED")
    policy_file = next(file for file in plan.files if file.path == p.APPROVAL_POLICY)
    need(install.read(p.APPROVAL_POLICY, 1000, 0o600) in (policy_file.before, policy_file.after),
         "HISTORICAL_POLICY_OUTSIDE_EXACT_SCOPE")
    worker.TRUSTED = p.active_anchor()
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    verify_installed_policy()
    reviewed_profile = profile(plan)
    ports = dict(authenticator=authenticator, allowed_machine_identities=machines,
        policy_digest=cfg["policy_digest"], registered_profiles=(reviewed_profile,),
        allowed_components=frozenset({COMPONENT}), current_owner_identity=lambda tenant, oid:
            worker.active_owner(cfg, tenant, oid, capabilities=tuple(p.CAPABILITIES[op] for op in cfg["operations"])))
    return RootObjectiveStore(), ports


def dispatch_authority_handoff(pins, body, *, host_factory=None, context_factory=None):
    """Existing anchor handoff consumer; no second queue, service or approval engine.

    The optional factories are isolated-test dependency seams, never transported
    request fields or configured callables. Production anchor passes neither.
    """
    admission(pins)
    host_factory = AuthorityEnrollmentHost if host_factory is None else host_factory
    context_factory = _historical_context if context_factory is None else context_factory
    need(set(body) == {"scope_sha256", "reference"}
         and re.fullmatch(r"[0-9a-f]{64}", body["scope_sha256"]), "HANDOFF_FIELDS")
    reference_fields(body["reference"])
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    # Obtain the canonical Root store through a verified installed context.
    intent_path = p.LEDGER / (body["scope_sha256"] + ".intent.json")
    retained = None
    if os.path.lexists(intent_path):
        retained = document(install.read(intent_path, 0, 0o400, maximum=2_000_000), 2_000_000)
        plan, reference = restore_intent(retained)
        need(reference == body["reference"] and plan.digest == body["scope_sha256"], "HANDOFF_RETAINED_SCOPE")
        host = host_factory(plan.source_sha, plan.reviewed_sha)
        host.plan = plan
        host._own_refresh = dict(reference=reference, scope_sha256=plan.digest)
        store, ports = context_factory(plan, pins)
    else:
        from tools.owner_objective_maintenance_anchor import context
        _, store, _ = context(p, pins)
        offer = store.reviewed_offer(COMPONENT)
        need(offer is not None and p.hash_bytes(p.canonical(offer["scope"])) == body["scope_sha256"]
             and offer["scope"].get("action") == ACTION, "HANDOFF_OFFER")
        host = host_factory(offer["scope"]["source_sha"], offer["scope"]["reviewed_sha"])
        host._own_refresh = dict(reference=body["reference"], scope_sha256=body["scope_sha256"])
        plan = host.inspect()
        need(plan.scope() == offer["scope"] and profile(plan).material() == offer["profile"]
             and profile(plan).sha256 == offer["profile_sha256"], "HANDOFF_CURRENT_REVIEW")
        store, ports = context_factory(plan, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(offer is not None and offer["scope"] == plan.scope() and offer["profile_sha256"] == profile(plan).sha256,
         "ORIGINAL_REVIEW_RETAINED")
    envelope = store._read(store._plan(body["reference"]["approval_id"]) / "verified-decision.json")["signed_envelope"]
    decision = SignedAuthorityEnrollmentDecision(store=store, approval_id=body["reference"]["approval_id"],
        signed_envelope=envelope, verify_ports=ports, clock=lambda: datetime.now(timezone.utc))
    reference, outcome = decision.retained(plan)
    need(reference == body["reference"], "HANDOFF_ORIGINAL_SIGNED_CLAIM")
    if outcome is None:
        if retained is None:
            with host.lock():
                outcome = store.complete_expired_unattempted(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc), native_proof=lambda claim:
                        exact_before_scope(plan.scope(), handoff_absent=False))
            if outcome is None:
                try:
                    outcome = transact(plan, host=host, decision=decision)
                except BaseException:
                    # A completed rollback has exact native proof and is closed
                    # from the same original claim, without waiting for another vote.
                    result_path = p.LEDGER / (plan.digest + ".result.json")
                    if not os.path.lexists(result_path): raise
                    result = document(install.read(result_path, 0, 0o400))
                    if result.get("status") != "authority_enrollment_rollback_verified": raise
                    outcome = {"status": "authority_enrollment_rollback_verified"}
        else:
            outcome = recover(retained, host=host, decision=decision)
        if outcome["status"] == "authority_enrollment_rollback_verified":
            with host.lock():
                host.verify_images_and_grants(plan, reference, after=False)
                host.verify_restored_consumers(plan)
                result_raw = install.read(p.LEDGER / (plan.digest + ".result.json"), 0, 0o400)
                result = document(result_raw)
                need(result == dict(status="authority_enrollment_rollback_verified", scope_sha256=plan.digest,
                                    teams_claim=reference), "ROLLBACK_TERMINAL_RESULT")
                outcome = store.complete_verified_rollback(approval_id=reference["approval_id"], step_index=0,
                    at=datetime.now(timezone.utc), native_proof=lambda claim:
                        p.hash_bytes(result_raw) if claim["claim_id"] == reference["claim_id"] else None)
    need(outcome["status"] in ("verified", "verified_not_started", "verified_rolled_back"), "HANDOFF_TERMINAL")
    if retained is not None or outcome["status"] != "verified_not_started":
        host.resume_listener()
    need(document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body, "HANDOFF_UNCHANGED")
    from tools.owner_objective_maintenance_anchor import authority_boundary_pins
    authority_boundary_pins(execution=True)
    p.ANCHOR_HANDOFF.unlink(); install.sync(p.ANCHOR_HANDOFF.parent)
    return outcome
