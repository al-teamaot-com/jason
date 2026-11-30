"""Private exact JSON selection publication and local-admin enrollment boundaries."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_authority_enrollment import plan_args as authority_plan_args
from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
from jason_runtime.json_playbook_admin_readback import build_json_admin_readback
from tools import owner_objective_json_policy as j
from tools import owner_objective_current_install_plan as p
from tools.pmv4_teams_objective_store import RootObjectiveStore

REPO = Path(__file__).resolve().parents[2]


def selection_fixture():
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
    doc = validate_playbook_document(payload)
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": doc.playbook_id, "version": doc.version, "fingerprint": doc.fingerprint,
        "client_id": "10", "target_id": "99",
        "allowed_read_capabilities": ["service.ticket.search", "service.ticket.notes.search"],
        "enabled": False, "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true",
            "creator_resource_id": "123", "max_actions": "8"}}]}
    records = [dict(playbook_id=doc.playbook_id, version=doc.version, fingerprint=doc.fingerprint,
                    created_by="private-registry-stage", created_at=NOW.isoformat())]
    return policy, records


def semantic_bindings(policy):
    """Expected digest matches actual consumer semantics, independent of publisher."""
    entries = ReviewedShadowPolicyFile.parse_bytes(json.dumps(policy).encode())
    ReviewedShadowPolicyFile.ticket_holds(entries)
    rows = [dict(playbook_id=row.selection.playbook_id, version=row.selection.version,
        fingerprint=row.selection.fingerprint, client_id=row.selection.client_id,
        target_id=row.selection.target_id, allowed_read_capabilities=sorted(row.selection.allowed_read_capabilities),
        enabled=row.enabled, selector_context=dict(row.selector_context)) for row in entries]
    rows.sort(key=lambda row: (row["playbook_id"], row["client_id"], row["target_id"]))
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return rows, hashlib.sha256(raw).hexdigest()


def inactive_readback(policy, policy_digest):
    """Use the actual running-consumer builder without composing an application."""
    entries = () if policy is None else ReviewedShadowPolicyFile.parse_bytes(json.dumps(policy).encode())
    issuer = SimpleNamespace(policy=SimpleNamespace(digest=lambda: policy_digest),
        native_boundary=SimpleNamespace(policy_digest=policy_digest))
    probe = build_json_admin_readback(policy=None, workflow=None, capabilities=None,
        handler=SimpleNamespace(issuer=issuer),
        selection_path=None if policy is None else j.SELECTION_POLICY,
        selection_loader=lambda: entries, policy_loader=lambda: None)
    return probe()


def selection_args(*, initial=True):
    prior = authority_plan_args()
    policy, records = selection_fixture()
    before = None if initial else deepcopy(policy)
    if before is not None:
        before["entries"][0]["selector_context"]["max_actions"] = "4"
    observed = {path: prior["observed"][path] for path in (p.CONFIG, p.REGISTRATION, p.APPROVAL_POLICY)}
    observed[j.SELECTION_POLICY] = None if before is None else p.canonical(before)
    cfg = json.loads(observed[p.CONFIG])
    after = j.selection_validation(policy, records)
    before_proof = None if before is None else j.selection_validation(before, records)
    evidence = {key: deepcopy(prior["evidence"][key]) for key in
                ("predecessor_scope", "consumers", "protected_files", "native", "gates")}
    evidence.update(action_grants_absent=False, action_contracts=[],
        selection_environment={name: {"present": False, "value": None} for name in evidence["consumers"]},
        selection_before=before_proof, selection_after=after,
        consumer_baselines={name: inactive_readback(before, cfg["policy_digest"])
                            for name in evidence["consumers"]})
    return dict(source_sha=prior["source_sha"], reviewed_sha=prior["reviewed_sha"], observed=observed,
        selection_policy=policy, owner_policy=prior["owner_policy"], subject=prior["subject"],
        grants=prior["grants"], evidence=evidence)


def admin_args():
    selection = selection_args(initial=False)
    observed = {path: raw for path, raw in selection["observed"].items() if path != j.SELECTION_POLICY}
    observed[j.ADMIN_POLICY] = None
    evidence = deepcopy(selection["evidence"])
    evidence["selection_before"] = deepcopy(evidence["selection_after"])
    digest = json.loads(observed[p.CONFIG])["policy_digest"]
    evidence["consumer_baselines"] = {name: inactive_readback(selection["selection_policy"], digest)
                                      for name in evidence["consumers"]}
    evidence["action_grants_absent"] = True
    evidence["action_contracts"] = [dict(name="playbook.json.manage", version="1.0.0",
        contract_token="approval-contract-sha256:" + "7" * 64)]
    return {key: value for key, value in selection.items() if key not in ("selection_policy", "observed", "evidence")} | dict(
        observed=observed, evidence=evidence, source={name: (REPO / name).read_bytes() for name in (
            "config/json-playbook-admin-actions.example.json", "config/json-playbook-admin-approval-route.example.json")})


def test_selection_proof_matches_actual_runtime_parser_and_unenrolled_readback():
    policy, records = selection_fixture()
    proof = j.selection_validation(policy, records)
    bindings, digest = semantic_bindings(policy)
    assert proof["bindings"] == bindings and proof["bindings_sha256"] == digest
    assert proof["policy_sha256"] == p.hash_bytes(p.canonical(policy))
    readback = inactive_readback(policy, "7" * 64)
    assert readback["status"] == "inactive" and not readback["workflow_ready"]
    assert readback["selection_status"] == "ready" and readback["selection_bindings_sha256"] == digest
    assert readback["contracts"] == [] and readback["loaded_policy_sha256"] is None


def test_publication_validation_uses_real_immutable_staged_registry_identity(tmp_path):
    policy, _ = selection_fixture()
    registry = SQLitePlaybookRegistry(tmp_path / "staged.sqlite")
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
    saved = registry.stage(payload, actor="private-stage-proof")
    record = dict(playbook_id=saved.document.playbook_id, version=saved.document.version,
        fingerprint=saved.document.fingerprint, created_by=saved.created_by, created_at=saved.created_at)
    proof = j.selection_validation(policy, [record])
    assert proof["versions"] == [record]
    assert registry.get(record["playbook_id"], record["version"]).state == "draft"
    registry.close()


def test_semantic_digest_is_order_independent_and_matches_unicode_consumer_encoding():
    policy, records = selection_fixture()
    other = deepcopy(policy["entries"][0]); other["target_id"] = "100"
    policy["entries"].append(other)
    policy["entries"][0]["selector_context"]["review_note"] = "révision"
    original = j.selection_validation(policy, records)
    policy["entries"].reverse()
    for row in policy["entries"]: row["allowed_read_capabilities"].reverse()
    reordered = j.selection_validation(policy, records)
    assert original["bindings_sha256"] == reordered["bindings_sha256"] == semantic_bindings(policy)[1]
    assert original["policy_sha256"] != reordered["policy_sha256"]


@pytest.mark.parametrize("defect", ["missing_version", "wrong_version", "wrong_fingerprint", "conflicting_duplicate"])
def test_unstaged_or_inexact_document_identity_cannot_be_published(defect):
    policy, records = selection_fixture()
    if defect == "missing_version": records = []
    elif defect == "wrong_version": records[0]["version"] = "0.0.0"
    elif defect == "wrong_fingerprint": records[0]["fingerprint"] = "f" * 64
    else: records.append(dict(records[0], fingerprint="f" * 64))
    with pytest.raises((PermissionError, RuntimeError, ValueError)):
        j.selection_validation(policy, records)


def test_initial_disabled_held_selection_is_publishable_before_admin_enrollment():
    args = selection_args(); plan = j.build_selection_plan(**args)
    assert type(plan) is j.JsonSelectionPublicationPlan
    assert len(plan.files) == 1 and plan.files[0].path == j.SELECTION_POLICY
    assert plan.files[0].before is None and plan.files[0].mode == 0o444
    assert json.loads(plan.files[0].after) == args["selection_policy"]
    assert not plan.grants and tuple(plan.preserved_grants) == tuple(args["grants"])
    assert all(row["status"] == "inactive" and row["selection_status"] == "not_loaded"
               for row in args["evidence"]["consumer_baselines"].values())
    assert plan.scope()["source_sha"] == args["source_sha"]
    assert j.profile(plan).steps[0]["arguments"]["scope_sha256"] == plan.digest


@pytest.mark.parametrize("defect", ["enabled", "missing_hold"])
def test_initial_selection_requires_disabled_entries_and_ticket_holds(defect):
    args = selection_args(); policy = args["selection_policy"]
    if defect == "enabled": policy["entries"][0]["enabled"] = True
    else: del policy["entries"][0]["selector_context"]["legacy_ticket_hold"]
    _, records = selection_fixture()
    args["evidence"]["selection_after"] = j.selection_validation(policy, records)
    with pytest.raises(PermissionError): j.build_selection_plan(**args)


@pytest.mark.parametrize("builder", ["selection", "admin"])
@pytest.mark.parametrize("value", ["", "/other/selection.json", "relative-selection.json"])
def test_explicit_empty_or_conflicting_consumer_environment_is_denied(builder, value):
    args = selection_args() if builder == "selection" else admin_args()
    consumer = next(iter(args["evidence"]["consumers"]))
    args["evidence"]["selection_environment"][consumer] = dict(present=True, value=value)
    with pytest.raises(PermissionError):
        (j.build_selection_plan if builder == "selection" else j.build_admin_plan)(**args)


@pytest.mark.parametrize("builder", ["selection", "admin"])
def test_exact_fixed_consumer_environment_is_admitted(builder):
    args = selection_args(initial=False) if builder == "selection" else admin_args()
    args["evidence"]["selection_environment"] = {
        name: dict(present=True, value=str(j.SELECTION_POLICY)) for name in args["evidence"]["consumers"]}
    (j.build_selection_plan if builder == "selection" else j.build_admin_plan)(**args)


@pytest.mark.parametrize("field", ["policy_sha256", "bindings_sha256"])
def test_changed_selection_proof_is_denied_even_with_same_visible_target(field):
    args = selection_args(initial=False)
    args["evidence"]["selection_after"][field] = "f" * 64
    with pytest.raises(PermissionError): j.build_selection_plan(**args)


def test_admin_enrollment_adds_only_the_exact_owner_and_service_local_manage_grants():
    args = admin_args(); plan = j.build_admin_plan(**args)
    assert type(plan) is j.JsonAdminEnrollmentPlan
    assert {item.path for item in plan.files} == {j.ADMIN_POLICY, p.CONFIG, p.REGISTRATION, p.APPROVAL_POLICY}
    assert j.SELECTION_POLICY not in {item.path for item in plan.files}
    assert len(plan.grants) == 2 and {row["subject_id"] for row in plan.grants} == {p.OWNER, p.SERVICE}
    assert {row["capability"] for row in plan.grants} == {"playbook.json.manage"}
    assert all(row["approval_required"] is (row["subject_id"] == p.SERVICE) for row in plan.grants)
    assert tuple(plan.preserved_grants) == tuple(args["grants"])
    for item in plan.files:
        if item.path in (p.CONFIG, p.REGISTRATION):
            before, after = json.loads(item.before), json.loads(item.after)
            assert {key: value for key, value in before.items() if key != "policy_digest"} == {
                key: value for key, value in after.items() if key != "policy_digest"}
    policy = json.loads(next(item.after for item in plan.files if item.path == j.ADMIN_POLICY))
    assert policy["enabled"] is True and policy["maximum_promotion_seconds"] == 1800


@pytest.mark.parametrize("defect", ["not_loaded", "wrong_digest", "changed_selection", "provider_contract"])
def test_admin_enrollment_requires_loaded_exact_selection_and_only_local_contract(defect):
    args = admin_args(); evidence = args["evidence"]
    consumer = next(iter(evidence["consumers"]))
    if defect == "not_loaded": evidence["consumer_baselines"][consumer]["selection_status"] = "not_loaded"
    elif defect == "wrong_digest": evidence["consumer_baselines"][consumer]["selection_bindings_sha256"] = "f" * 64
    elif defect == "changed_selection": evidence["selection_before"] = None
    else: evidence["action_contracts"][0]["name"] = "service.ticket.note.create"
    with pytest.raises(PermissionError): j.build_admin_plan(**args)


def make_signed(case, tmp_path, plan):
    prof = j.profile(plan)
    original, envelope, sign, verify = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **prof.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest, allowed_capabilities=[j.CONTRACT[0]],
                             expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = {**verify.ports, "policy_digest": prof.policy_digest,
        "allowed_components": frozenset({prof.component_id}), "registered_profiles": (prof,)}
    registry = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path / "root"; root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(), profile=prof, at=NOW)
    staged = store.stage(approval_id=aid, material=material, at=NOW - timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope, at=NOW,
                verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = j.SignedJsonPolicyDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return decision, clock, ports


def pins():
    from tools import owner_objective_anchor_successor as successor
    from tools import owner_objective_authority_enrollment as authority
    actions = [(p.REFRESH_ACTION, "native-approval-closure-v2"),
        (authority.ACTION, authority.SCHEMA), (successor.ACTION, successor.SCHEMA),
        (j.SELECTION_ACTION, j.SELECTION_SCHEMA), (j.ADMIN_ACTION, j.ADMIN_SCHEMA)]
    return dict(schema_version="3.0", source_sha="3" * 40, generation_id="bootstrap",
        bootstrap_sha256="5" * 64,
        files_sha256={name: "4" * 64 for name in set(p.ANCHOR_FILES) | {
            authority.IMPLEMENTATION, authority.OWNER_READER, successor.IMPLEMENTATION, j.IMPLEMENTATION}},
        admitted_actions=[dict(action_id=action, scope_schema_id=schema, title=action) for action, schema in actions])


@pytest.mark.parametrize("kind", ["selection", "admin"])
def test_original_signed_plan_is_exact_for_only_one_administrative_effect(case, tmp_path, kind):
    selection = j.build_selection_plan(**selection_args())
    admin = j.build_admin_plan(**admin_args())
    plan, other = (selection, admin) if kind == "selection" else (admin, selection)
    decision, _, _ = make_signed(case, tmp_path, plan)
    original, outcome = decision.retained(plan)
    assert outcome is None
    assert decision.authorize(plan, boundary_pins=pins(), native_preflight=lambda ref: ref == original) == original
    with pytest.raises(PermissionError, match="SIGNED_EXACT_V2_SCOPE"): decision.retained(other)
    args = j.profile(plan).steps[0]["arguments"]
    assert args["action_id"] == j.action_for(plan)[0] and args["scope_schema_id"] == j.action_for(plan)[1]
    if kind == "selection":
        assert args["selection_policy_sha256"] == p.hash_bytes(plan.files[0].after)


@pytest.mark.parametrize("kind", ["selection", "admin"])
@pytest.mark.parametrize("defect", ["legacy", "missing_code", "missing_action", "wrong_schema"])
def test_each_policy_effect_requires_its_own_independent_named_admission(case, tmp_path, kind, defect):
    plan = j.build_selection_plan(**selection_args()) if kind == "selection" else j.build_admin_plan(**admin_args())
    decision, _, _ = make_signed(case, tmp_path, plan)
    boundary = pins(); action, _ = j.action_for(plan)
    if defect == "legacy": boundary["schema_version"] = "2.0"
    elif defect == "missing_code": boundary["files_sha256"].pop(j.IMPLEMENTATION)
    elif defect == "missing_action": boundary["admitted_actions"] = [row for row in boundary["admitted_actions"] if row["action_id"] != action]
    else:
        next(row for row in boundary["admitted_actions"] if row["action_id"] == action)["scope_schema_id"] = "other-schema-v1"
    called = []
    with pytest.raises(PermissionError):
        decision.authorize(plan, boundary_pins=boundary, native_preflight=lambda ref: called.append(ref) or True)
    assert called == [] and decision.retained(plan)[1] is None


@pytest.mark.parametrize("kind", ["selection", "admin"])
def test_retained_exact_policy_scope_cannot_be_replaced_or_crossed(kind):
    from test_owner_objective_authority_enrollment import reference
    plan = j.build_selection_plan(**selection_args()) if kind == "selection" else j.build_admin_plan(**admin_args())
    ref = reference(); row = j.retained_intent(plan, ref)
    assert j.restore_intent(row) == (plan, ref)
    row["scope"]["selection_after"]["bindings_sha256"] = "f" * 64
    with pytest.raises(PermissionError): j.restore_intent(row)


@pytest.mark.parametrize("kind", ["selection", "admin"])
def test_scope_explicitly_excludes_provider_effects_and_operational_acceptance(kind):
    plan = j.build_selection_plan(**selection_args()) if kind == "selection" else j.build_admin_plan(**admin_args())
    scope = plan.scope()
    for name in ("provider_mutations_allowed", "provider_grants_created", "playbook_activation_allowed",
                 "version_promotion_allowed", "operational_acceptance_allowed", "independent_boundary_update_allowed"):
        assert scope[name] is False
    assert scope["standing_local_manage_grants"] is (kind == "admin")
    assert scope["selection_before"] == plan.evidence["selection_before"]
    assert scope["selection_after"] == plan.evidence["selection_after"]


@pytest.fixture(params=["selection", "admin"])
def integrated_host(case, tmp_path, monkeypatch, request):
    """Real fixed host, original queue/store, private files/SQLite, bounded native ports.

    The exact parser/registry and capability-contract probe programs run in
    disposable subprocesses. Container start/stop and health transport are
    supplied locally; health comes from the actual Runtime readback builder.
    No production application, service, container or database is opened.
    """
    import base64
    import os
    import sqlite3
    import subprocess
    import sys
    from kernel.identity_authority.durable import SQLiteIdentityAuthorityStore
    from jason_runtime import json_playbook_admin as admin
    from jason_runtime import json_playbook_admin_readback as readback_module
    from tools import owner_objective_authority_enrollment as authority
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    from tools import scoped_backport_coordinated_host as native_host
    from tools import scoped_backport_four_unit_drift_reconcile as drift
    empty_foundation = request.param == "empty-selection"
    kind = "selection" if empty_foundation else request.param
    ledger = tmp_path / "ledger"; ledger.mkdir(mode=0o700)
    queue = tmp_path / "queue"; queue.mkdir(mode=0o700)
    files = tmp_path / "files"; files.mkdir(mode=0o700)
    monkeypatch.setattr(p, "LEDGER", ledger)
    monkeypatch.setattr(p, "ANCHOR_HANDOFF", queue / "maintenance-handoff.json")
    monkeypatch.setattr(worker, "PRIVATE", queue)
    monkeypatch.setattr(worker, "TRUSTED", worker.TRUSTED)
    monkeypatch.setattr(p, "AUTHORITY", tmp_path / "authority.sqlite")
    monkeypatch.setattr(j, "SELECTION_POLICY", files / "registered-json-selection-policy.json")
    monkeypatch.setattr(j, "ADMIN_POLICY", files / "json-playbook-admin-actions.json")
    monkeypatch.setattr(admin, "SELECTION_POLICY_PATH", j.SELECTION_POLICY)
    monkeypatch.setattr(readback_module, "SELECTION_POLICY_PATH", j.SELECTION_POLICY)
    args = selection_args() if kind == "selection" else admin_args()
    cfg = json.loads(args["observed"][p.CONFIG])
    selected_policy, _ = selection_fixture()
    if empty_foundation:
        selected_policy = {"schema_version": "1.0", "organization_id": "aot", "entries": []}
        args["selection_policy"] = deepcopy(selected_policy)
        args["evidence"]["selection_after"] = j.selection_validation(selected_policy, [])
        monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    registry_path = tmp_path / "json-registry.sqlite"
    registry = SQLitePlaybookRegistry(registry_path)
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
    registry.stage(payload, actor="private-registry-stage"); registry.close()
    canonical = SQLiteIdentityAuthorityStore(p.AUTHORITY)
    for grant in args["grants"]:
        canonical.connection.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
            (grant["grant_id"], grant["subject_id"], p.canonical(grant).decode()))
    canonical.connection.execute("INSERT INTO identities(identity_id,payload) VALUES (?,?)",
        (args["subject"]["identity_id"], p.canonical(args["subject"]).decode()))
    canonical.connection.commit(); canonical.connection.close(); p.AUTHORITY.chmod(0o600)
    log = []; reads = []; fault = [None]; locked = [False]
    states = {p.UNITS[1]: "active"}
    native = {"retained_plans": {}, "peers": {name: {"started_at": "before"} for name in j.CONSUMERS}}
    mapping = {}
    protected_paths = authority.AuthorityEnrollmentHost(args["source_sha"], args["reviewed_sha"])._protected_paths()
    seed_data = {path: (b"private protected native evidence\n", mode) for path, (_, mode) in protected_paths.items()}
    seed_data.update({path: (raw, j.COMMON_TARGETS[path][1]) for path, raw in args["observed"].items()
                      if path in j.COMMON_TARGETS})
    seed_data[p.OWNER_POLICY] = (args["owner_policy"], 0o444)
    seed_data[p.ANCHOR_CONFIG] = (p.canonical(pins()), 0o400)
    def seed(path, raw, mode):
        path.parent.mkdir(parents=True, exist_ok=True)
        for parent in path.parents:
            if parent == tmp_path: break
            parent.chmod(0o755)
        path.write_bytes(raw); path.chmod(mode)
    for i, (logical, (raw, mode)) in enumerate(seed_data.items()):
        physical = files / (str(i) + "-" + logical.name)
        seed(physical, raw, mode); mapping[logical] = physical
    if kind == "admin": seed(j.SELECTION_POLICY, j.policy_bytes(selected_policy), 0o444)
    def local(path):
        target = mapping.get(Path(path), Path(path))
        assert target == tmp_path or tmp_path in target.parents
        assert target.is_absolute() and ".." not in target.parts
        return target
    def root_dir(path):
        target = local(path)
        for parent in (target, *target.parents):
            if parent == tmp_path.parent: break
            assert parent.is_dir() and not parent.is_symlink() and not parent.stat().st_mode & 0o022
    def read(path, uid, mode, maximum=1_000_000, empty=False, **kwargs):
        target = local(path); root_dir(target.parent)
        assert target.is_file() and not target.is_symlink() and target.resolve() == target
        info = target.stat()
        assert info.st_nlink == 1 and info.st_mode & 0o777 == mode
        assert (0 if empty else 1) <= info.st_size <= maximum
        return target.read_bytes()
    def event(name):
        log.append(name)
        if fault[0] == name:
            fault[0] = None
            raise RuntimeError("lost response: " + name)
    original_write = j.install.write_root
    def write(path, before, after, mode):
        target = local(path)
        assert locked[0]
        original_write(target, before, after, mode)
        event("write:" + Path(path).name)
    monkeypatch.setattr(j.install, "root_dir", root_dir)
    monkeypatch.setattr(j.install, "read", read)
    monkeypatch.setattr(j.install, "write_root", write)
    monkeypatch.setattr(j.install, "state", lambda unit: states.get(unit, "inactive"))
    def systemctl(operation, unit, *extra):
        assert unit == p.UNITS[1] and operation in ("start", "stop") and not extra
        assert locked[0] or operation == "start"
        states[unit] = "active" if operation == "start" else "inactive"
        event(operation + ":listener"); return b""
    monkeypatch.setattr(j.install, "systemctl", systemctl)
    monkeypatch.setattr(anchor, "authority_boundary_pins", lambda **kwargs: pins())
    monkeypatch.setattr(anchor, "pinned_bytes", lambda path, mode=0o444, maximum=2_000_000: read(path, 0, mode, maximum=maximum))
    monkeypatch.setattr(anchor, "verify_review_source", lambda value, candidate, reviewed:
        None if value is p and (candidate, reviewed) == (args["source_sha"], args["reviewed_sha"]) else pytest.fail("foreign source"))
    shared = {"store": None, "ports": {}}
    monkeypatch.setattr(anchor, "context", lambda *a, **kw:
        (kw.get("retained_config", json.loads(read(p.CONFIG, 0, 0o600))), shared["store"], shared["ports"]))
    monkeypatch.setattr(worker, "gateway_verifier", lambda *a:
        (shared["ports"]["authenticator"], shared["ports"]["allowed_machine_identities"]))
    monkeypatch.setattr(worker, "active_owner", lambda config, tenant, oid, **kw:
        shared["ports"]["current_owner_identity"](tenant, oid))
    monkeypatch.setattr(native_host, "verify_installed_policy", lambda: None)
    monkeypatch.setattr(drift, "eval_guard", lambda path: dict(status="pass", problems=[]))
    def git(*argv):
        assert len(argv) == 2 and argv[0] == "show"
        sha, name = argv[1].split(":", 1)
        assert sha in (args["source_sha"], args["reviewed_sha"]) and name in j.ADMIN_SOURCE_FILES
        return (REPO / name).read_bytes()
    monkeypatch.setattr(j.install, "git", git)
    hosts = []
    class PrivatePorts:
        def __init__(self, *values):
            super().__init__(*values); hosts.append(self)
        @contextmanager
        def lock(self):
            assert not locked[0]; locked[0] = True
            try: yield
            finally: locked[0] = False
        def preserved(self, value):
            assert value == cfg
            return {}, tuple(deepcopy(args["grants"]))
        def native_observation(self): return deepcopy(native)
        def gates(self): return deepcopy(args["evidence"]["gates"])
        def _db(self):
            assert p.AUTHORITY == tmp_path / "authority.sqlite"
            assert p.AUTHORITY.stat().st_mode & 0o777 == 0o600
            db = sqlite3.connect("file:" + str(p.AUTHORITY) + "?mode=ro", uri=True)
            db.execute("PRAGMA query_only=ON")
            return db
    class SelectionHost(PrivatePorts, j.SelectionPublicationHost): pass
    class AdminHost(PrivatePorts, j.JsonAdminEnrollmentHost): pass
    monkeypatch.setattr(j, "SelectionPublicationHost", SelectionHost)
    monkeypatch.setattr(j, "JsonAdminEnrollmentHost", AdminHost)
    class Registry:
        def __init__(self): self.items = []
        def list_all(self): return self.items
        def register(self, value): self.items.append(value)
        def get_current(self, *, capability_name, allow_pilot=False):
            return next(value for value in self.items if value.capability_name == capability_name)
    def policy_loader():
        return None if not j.ADMIN_POLICY.exists() else admin.validate_policy(json.loads(read(j.ADMIN_POLICY, 0, 0o444)))
    def consumer_probe(environment):
        policy = policy_loader(); caps = Registry(); providers = Registry()
        if policy is not None and policy.enabled:
            admin.register_actions(capabilities=caps, providers=providers, now=NOW, policy=policy)
        shared_raw = read(p.APPROVAL_POLICY, 1000, 0o600)
        shared_document = json.loads(shared_raw); digest = p.hash_bytes(shared_raw)
        issuer = SimpleNamespace(policy=SimpleNamespace(digest=lambda: p.hash_bytes(read(p.APPROVAL_POLICY, 1000, 0o600)),
            for_organization=lambda organization: shared_document["organizations"][organization]),
            native_boundary=SimpleNamespace(policy_digest=digest))
        handler = SimpleNamespace(issuer=issuer)
        workflow = None if policy is None else SimpleNamespace(issuer=issuer,
            invoker=SimpleNamespace(handler=lambda: handler, capabilities=caps,
                registry=SimpleNamespace(path=tmp_path / "private-registry.sqlite3"),
                autonomy_store=SimpleNamespace(path=tmp_path / "private-promotions.sqlite3")),
            principal=SimpleNamespace(organization_id="aot", principal_id=p.SERVICE))
        selected = next((value.split("=", 1)[1] for value in environment if value.startswith(j.SELECTION_ENV + "=")), None)
        selected_path = (j.SELECTION_POLICY if j.SELECTION_POLICY.exists() else None) if selected is None else (Path(selected) if selected else None)
        return build_json_admin_readback(policy=policy, workflow=workflow, capabilities=caps, handler=handler,
            registry_path=tmp_path / "private-registry.sqlite3",
            promotion_db=tmp_path / "private-promotions.sqlite3", selection_path=selected_path,
            selection_loader=lambda: ReviewedShadowPolicyFile(j.SELECTION_POLICY, trusted_uid=os.geteuid()).entries(),
            policy_loader=policy_loader)
    containers = {}
    for name, identity in args["evidence"]["consumers"].items():
        environment = ["JASON_TICKET_WORKER_HOSTING=external"] if empty_foundation and name == "jason-runtime" else []
        containers[name] = dict(Name="/" + name, Id=identity["container_id"], Image=identity["image_id"],
            Config={"Labels": {"org.opencontainers.image.revision": identity["revision_sha"]}, "Env": environment}, HostConfig={},
            State={"Running": True, "Health": None if name=="jason-mcp-pilot" else {"Status":"healthy"},
                   "Pid":101,"StartedAt":"before"}, probe=consumer_probe(environment))
    def run(*argv, **kwargs):
        if argv[:3] == ("/usr/bin/docker", "inspect", "--type"):
            assert argv[3] == "container" and argv[4] in j.CONSUMERS
            row = containers[argv[4]]
            return json.dumps([{key: value for key, value in row.items() if key != "probe"}]).encode()
        if argv[:2] in (("/usr/bin/docker", "stop"), ("/usr/bin/docker", "start")):
            assert locked[0]
            name = next(name for name, row in containers.items() if row["Id"] == argv[-1])
            if argv[1] == "stop":
                assert argv[2:4] == ("--time", "30"); containers[name]["State"]["Running"] = False
            else:
                containers[name]["State"].update(Running=True,Pid=102,StartedAt="after")
                containers[name]["probe"] = consumer_probe(containers[name]["Config"]["Env"])
                native["peers"][name]["started_at"] = "after"
            event(argv[1] + ":" + name); return b""
        if argv[:2] == ("/usr/bin/docker", "exec"):
            if argv[-1] == authority.MCP_HEALTH_PROGRAM:
                from test_owner_objective_authority_enrollment import mcp_health
                assert argv[2:4] == ("--user", "1000:1000")
                assert argv[4] == containers["jason-mcp-pilot"]["Id"]
                assert argv[5:9] == ("python3", "-I", "-B", "-c")
                return p.canonical(mcp_health())
            if argv[2] == "--user":
                assert argv[3] == "1000:1000" and argv[4] in j.CONSUMERS
                assert argv[5:10] == ("python3", "-I", "-B", "-c", j._HEALTH_CODE)
                assert argv[10] == str(authority._HEALTH_PORTS[argv[4]])
                reads.append("health:" + argv[4]); return p.canonical(containers[argv[4]]["probe"]())
            assert argv[2:5] == ("-i", "--user", "1000:1000") and argv[5] in j.CONSUMERS
            assert argv[6:9] == ("python3", "-B", "-c") and argv[9] in (j._SELECTION_CODE, j._ADMIN_CONTRACT_CODE)
            code = argv[9]
            probe_args = argv[10:]
            assert probe_args == ((argv[5],) if code == j._SELECTION_CODE else ())
            result = subprocess.run([sys.executable, "-B", "-c", code, *probe_args], input=kwargs["input"], capture_output=True,
                check=True, cwd=tmp_path, env={**os.environ, "JASON_JSON_PLAYBOOK_DB": str(registry_path)})
            reads.append(("selection:" if code == j._SELECTION_CODE else "contract:") + argv[5])
            return result.stdout
        assert argv[:4] == j.install.AL
        if argv[-1] == j._JSON_GRANT_CODE.replace("__PINNED_AUTHORITY_ANCHOR__", repr(str(p.ANCHOR))):
            assert locked[0] and all(not row["State"]["Running"] for row in containers.values())
            row = json.loads(kwargs["input"]); actual, ref = j.restore_intent(row["intent"])
            with sqlite3.connect(p.AUTHORITY) as db:
                count = j.grant_transition(db, actual, ref, rollback=row["rollback"])
            event("cas:rollback" if row["rollback"] else "cas:create"); return str(count).encode()
        assert j.install.USER_FILE_CODE in argv
        path, before, after = argv[-3:]
        write(Path(path), base64.b64decode(before), base64.b64decode(after), 0o600)
        return b""
    monkeypatch.setattr(j.install, "run", run)
    cls = SelectionHost if kind == "selection" else AdminHost
    host = cls(args["source_sha"], args["reviewed_sha"])
    plan = host.inspect(selected_policy) if kind == "selection" else host.inspect()
    decision, clock, ports = make_signed(case, tmp_path, plan)
    store = decision.store; shared.update(store=store, ports=ports)
    monkeypatch.setattr(worker, "admitted_maintenance_pairs", lambda: frozenset(
        (row["action_id"], row["scope_schema_id"]) for row in pins()["admitted_actions"]))
    original_init = RootObjectiveStore.__init__
    monkeypatch.setattr(RootObjectiveStore, "__init__", lambda self, **kw: original_init(self, root=store.root, production=False))
    class Clock:
        @staticmethod
        def now(tz): return clock[0]
    monkeypatch.setattr(j, "datetime", Clock)
    claim, _ = store.historical_native_claim(approval_id=decision.approval_id, step_index=0,
        signed_envelope=decision.signed_envelope, authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    adapter = worker.ApprovalInfrastructureObjective(store.reviewed_offer(j.COMPONENT), cfg)
    with pytest.raises(PermissionError, match="HANDOFF_PENDING"):
        adapter.execute(claim, reauthorize=lambda: claim)
    return SimpleNamespace(kind=kind, args=args, plan=plan, decision=decision, clock=clock, ports=ports,
        store=store, hosts=hosts, containers=containers, states=states, log=log, reads=reads, fault=fault,
        read=read, local=local, registry_path=registry_path, anchor=anchor,
        dispatch=lambda: anchor.handle_handoff(p, pins()))


def test_actual_fixed_host_review_uses_both_consumers_shared_parser_and_existing_registry(integrated_host):
    x = integrated_host
    assert x.log == [] and p.ANCHOR_HANDOFF.exists()
    assert {name for name in x.reads if name.startswith("selection:")} == {
        "selection:" + name for name in j.CONSUMERS}
    if x.kind == "admin":
        assert {name for name in x.reads if name.startswith("contract:")} == {"contract:" + name for name in j.CONSUMERS}
        assert len(x.plan.grants) == 2
    else:
        assert not any(name.startswith("contract:") for name in x.reads)
        assert x.plan.grants == ()
    assert x.plan.evidence["selection_after"]["bindings_sha256"] == semantic_bindings(selection_fixture()[0])[1]
    assert x.decision.retained(x.plan)[1] is None
    assert list(p.LEDGER.iterdir()) == []


def grant_rows(path):
    import sqlite3
    with sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True) as db:
        return {ident: json.loads(raw) for ident, raw in db.execute("SELECT grant_id,payload FROM authority_grants")}


def test_actual_worker_queue_commits_only_exact_local_effect_and_loaded_readiness(integrated_host):
    x = integrated_host; plan = x.plan
    original = x.decision.retained(plan)[0]
    before_grants = grant_rows(p.AUTHORITY)
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert not p.ANCHOR_HANDOFF.exists() and x.states[p.UNITS[1]] == "active"
    assert x.store.status(approval_id=x.decision.approval_id)["state"] == "verified_complete"
    assert all(x.read(file.path, file.uid, file.mode) == file.after for file in plan.files)
    for name, identity in plan.evidence["consumers"].items():
        assert x.containers[name]["Id"] == identity["container_id"]
        assert x.containers[name]["Image"] == identity["image_id"]
        assert x.log.count("stop:" + name) == x.log.count("start:" + name) == 1
        health = x.containers[name]["probe"]()
        assert health["selection_status"] == "ready"
        assert health["selection_bindings_sha256"] == plan.evidence["selection_after"]["bindings_sha256"]
        assert health["workflow_ready"] is (x.kind == "admin")
        assert x.log.index("stop:" + name) < x.log.index("write:" + plan.files[-1].path.name)
        assert x.log.index("write:" + plan.digest + ".ready.json") < x.log.index("start:" + name)
    after_grants = grant_rows(p.AUTHORITY)
    assert {key: after_grants[key] for key in before_grants} == before_grants
    assert set(after_grants) - set(before_grants) == {row["grant_id"] for row in plan.grants}
    assert x.log.count("cas:create") == (1 if x.kind == "admin" else 0)
    before = list(x.log)
    assert x.dispatch() is None and x.log == before


def test_partial_native_effect_rolls_back_original_claim_without_reapproval(integrated_host):
    x = integrated_host; plan = x.plan
    before_grants = grant_rows(p.AUTHORITY); original = x.decision.retained(plan)[0]
    x.fault[0] = "write:" + plan.files[-1].path.name
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == original["claim_id"]
    assert not p.ANCHOR_HANDOFF.exists() and x.states[p.UNITS[1]] == "active"
    for file in plan.files:
        assert (x.local(file.path).read_bytes() if x.local(file.path).exists() else None) == file.before
    after = grant_rows(p.AUTHORITY)
    assert {key: after[key] for key in before_grants} == before_grants
    assert set(after) - set(before_grants) == {row["grant_id"] for row in plan.grants}
    for grant in plan.grants: assert after[grant["grant_id"]] == dict(grant, status="revoked")
    assert x.log.count("cas:create") == x.log.count("cas:rollback") == (1 if x.kind == "admin" else 0)
    assert all(row["State"]["Running"] and row["probe"]()["status"] == "inactive" for row in x.containers.values())
    assert x.dispatch() is None


def test_durable_ready_recovers_after_original_expiry_without_replaying_effect(integrated_host):
    x = integrated_host; plan = x.plan; original = x.decision.retained(plan)[0]
    x.fault[0] = "write:" + plan.digest + ".ready.json"
    with pytest.raises(RuntimeError, match="lost response"): x.dispatch()
    assert p.ANCHOR_HANDOFF.exists() and x.decision.retained(plan)[1] is None
    before = [value for value in x.log if value.startswith(("write:", "cas:"))]
    assert all(not row["State"]["Running"] for row in x.containers.values())
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert [value for value in x.log if value.startswith(("write:", "cas:"))] == before + ["write:" + plan.digest + ".result.json"]
    assert not p.ANCHOR_HANDOFF.exists() and x.states[p.UNITS[1]] == "active"


def test_retained_intent_without_effect_recovers_rollback_after_original_expiry(integrated_host):
    x = integrated_host; plan = x.plan; original = x.decision.retained(plan)[0]
    before_grants = grant_rows(p.AUTHORITY)
    x.fault[0] = "write:" + plan.digest + ".intent.json"
    with pytest.raises(RuntimeError, match="lost response"): x.dispatch()
    assert x.log == ["write:" + plan.digest + ".intent.json"]
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == original["claim_id"]
    assert grant_rows(p.AUTHORITY) == before_grants
    assert not p.ANCHOR_HANDOFF.exists() and x.states[p.UNITS[1]] == "active"
    assert not any(value.startswith("write:") and value.endswith(plan.files[-1].path.name) for value in x.log)


@pytest.mark.parametrize("defect", ["empty_environment", "different_container", "registry_identity"])
def test_actual_review_drift_cannot_cross_first_native_write(integrated_host, defect):
    import sqlite3
    x = integrated_host; name = j.CONSUMERS[0]
    if defect == "empty_environment":
        x.containers[name]["Config"]["Env"] = [j.SELECTION_ENV + "="]
    elif defect == "different_container":
        x.containers[name]["Id"] = "f" * 64
    else:
        with sqlite3.connect(x.registry_path) as db:
            db.execute("UPDATE json_playbooks SET created_by='foreign-new-stage'")
    with pytest.raises(PermissionError): x.dispatch()
    assert x.log == [] and list(p.LEDGER.iterdir()) == []
    assert p.ANCHOR_HANDOFF.exists() and x.decision.retained(x.plan)[1] is None


@pytest.mark.parametrize("defect", ["wrong_loaded_selection", "replacement_image", "registry_identity"])
def test_pending_success_needs_current_exact_same_consumer_and_selection_proof(integrated_host, defect):
    import sqlite3
    x = integrated_host; plan = x.plan
    x.fault[0] = "write:" + plan.digest + ".result.json"
    with pytest.raises(RuntimeError, match="lost response"): x.dispatch()
    assert x.decision.retained(plan)[1] is None and p.ANCHOR_HANDOFF.exists()
    writes = [value for value in x.log if value.startswith(("write:", "cas:"))]
    name = j.CONSUMERS[0]
    if defect == "wrong_loaded_selection":
        old = x.containers[name]["probe"]
        x.containers[name]["probe"] = lambda: dict(old(), selection_bindings_sha256="f" * 64)
    elif defect == "replacement_image":
        x.containers[name]["Image"] = "sha256:" + "f" * 64
    else:
        with sqlite3.connect(x.registry_path) as db:
            db.execute("UPDATE json_playbooks SET created_by='foreign-new-stage'")
    with pytest.raises(PermissionError): x.dispatch()
    assert x.decision.retained(plan)[1] is None and p.ANCHOR_HANDOFF.exists()
    assert [value for value in x.log if value.startswith(("write:", "cas:"))] == writes


def test_expired_unattempted_policy_claim_never_writes_or_creates_authority(integrated_host):
    x = integrated_host; before = grant_rows(p.AUTHORITY)
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified_not_started"
    assert x.log == [] and grant_rows(p.AUTHORITY) == before
    assert list(p.LEDGER.iterdir()) == [] and not p.ANCHOR_HANDOFF.exists()


def test_admin_grant_pair_and_audit_are_atomic_and_revocation_is_final(tmp_path):
    import sqlite3
    from kernel.identity_authority.durable import SQLiteIdentityAuthorityStore
    from test_owner_objective_authority_enrollment import reference
    plan = j.build_admin_plan(**admin_args()); ref = reference()
    store = SQLiteIdentityAuthorityStore(tmp_path / "canonical.sqlite"); db = store.connection
    for grant in plan.preserved_grants:
        db.execute("INSERT INTO authority_grants(grant_id,subject_id,payload) VALUES (?,?,?)",
            (grant["grant_id"], grant["subject_id"], p.canonical(grant).decode()))
    db.commit()
    db.execute("CREATE TRIGGER private_reject_audit BEFORE INSERT ON authority_audit "
        "WHEN NEW.event_type='json_playbook_admin_enrollment_create' "
        "BEGIN SELECT RAISE(ABORT,'private audit unavailable'); END")
    db.commit()
    with pytest.raises(sqlite3.IntegrityError, match="private audit unavailable"):
        j.grant_transition(db, plan, ref)
    assert db.execute("SELECT COUNT(*) FROM authority_grants").fetchone()[0] == len(plan.preserved_grants)
    assert db.execute("SELECT COUNT(*) FROM authority_audit").fetchone()[0] == 0
    db.execute("DROP TRIGGER private_reject_audit"); db.commit()
    assert j.grant_transition(db, plan, ref) == 2
    assert j.grant_transition(db, plan, ref) == 0
    assert db.execute("SELECT COUNT(*) FROM authority_audit").fetchone()[0] == 2
    assert j.grant_transition(db, plan, ref, rollback=True) == 2
    assert j.grant_transition(db, plan, ref, rollback=True) == 0
    with pytest.raises(PermissionError): j.grant_transition(db, plan, ref)
    j.verify_grants(db, plan, ref, after=False)
    assert db.execute("SELECT COUNT(*) FROM authority_audit").fetchone()[0] == 4
    db.close()


def test_publication_cannot_use_admin_grant_mutation_primitive():
    from test_owner_objective_authority_enrollment import reference
    plan = j.build_selection_plan(**selection_args())
    with pytest.raises(PermissionError, match="PUBLICATION_CANNOT_MUTATE_GRANTS"):
        j.grant_transition(object(), plan, reference())


def test_fixed_transaction_itself_requires_and_verifies_actual_loaded_consumers(integrated_host):
    x = integrated_host
    result = j.transact(x.plan, host=x.hosts[0], decision=x.decision)
    assert result["status"] == "verified"
    assert x.decision.retained(x.plan)[1] == result
    assert all(row["State"]["Running"] for row in x.containers.values())
    # Dispatcher owns the final listener/handoff cleanup; the local transaction
    # may not create another queue or consume a substituted original claim.
    assert p.ANCHOR_HANDOFF.exists()
    assert x.states[p.UNITS[1]] == "inactive"
    assert x.log.count("cas:create") == (1 if x.kind == "admin" else 0)


@pytest.mark.parametrize("enabled", [False, True])
def test_actual_consumer_probe_can_stage_disabled_endpoint_but_never_enable_unsupported_mutation(tmp_path, enabled):
    import os
    import subprocess
    import sys
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/backupiq_endpoint_backup.v1.json").read_bytes())
    registry_path = tmp_path / "endpoint-registry.sqlite"
    store = SQLitePlaybookRegistry(registry_path); record = store.stage(payload, actor="private-endpoint-stage")
    doc = record.document
    assert doc.target_type == "endpoint"
    allowed = next(step["capability"] for step in doc.payload["steps"] if step.get("type") == "diagnostic")
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": doc.playbook_id, "version": doc.version, "fingerprint": doc.fingerprint,
        "client_id": "10", "target_id": "device-1", "allowed_read_capabilities": [allowed],
        "enabled": enabled, "selector_context": {"target_type": "endpoint"}}]}
    store.close()
    result = subprocess.run([sys.executable, "-B", "-c", j._SELECTION_CODE, "jason-runtime"], input=j.policy_bytes(policy),
        capture_output=True, cwd=tmp_path,
        env={**os.environ, "JASON_JSON_PLAYBOOK_DB": str(registry_path)})
    if enabled:
        assert result.returncode != 0 and result.stdout == b""
    else:
        assert result.returncode == 0, result.stderr.decode()
        proof = json.loads(result.stdout)
        assert proof["ticket_holds"] == {} and proof["bindings"][0]["enabled"] is False
        args = selection_args(); args["selection_policy"] = policy
        args["evidence"]["selection_after"] = proof
        plan = j.build_selection_plan(**args)
        assert not plan.grants and json.loads(plan.files[0].after) == policy


def run_selection_probe(tmp_path, payload, policy, *, consumer="jason-runtime", worker=False, time_lane=False):
    import os
    import subprocess
    import sys
    path = tmp_path / "probe-registry.sqlite"
    store = SQLitePlaybookRegistry(path)
    store.stage(payload, actor="private-selected-source"); store.close()
    return subprocess.run([sys.executable, "-B", "-c", j._SELECTION_CODE, consumer],
        input=j.policy_bytes(policy), capture_output=True, cwd=tmp_path,
        env={**os.environ, "JASON_JSON_PLAYBOOK_DB": str(path),
             "JASON_AUTONOMY_WORKER_ENABLED": "true" if worker else "false",
             "JASON_WINDOWS_TIME_SOURCE_SHADOW_ENABLED": "true" if time_lane else "false"})


@pytest.mark.parametrize("consumer,worker,accepted", [
    ("jason-runtime", True, True), ("jason-runtime", False, False),
    ("jason-mcp-pilot", False, True),
])
def test_enabled_activity_uses_real_worker_selector_and_runtime_enable_gate(tmp_path, consumer, worker, accepted):
    policy, _ = selection_fixture(); policy["entries"][0]["enabled"] = True
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
    result = run_selection_probe(tmp_path, payload, policy, consumer=consumer, worker=worker)
    if accepted:
        assert result.returncode == 0, result.stderr.decode()
        assert json.loads(result.stdout)["bindings_sha256"] == semantic_bindings(policy)[1]
    else:
        assert result.returncode != 0 and result.stdout == b""


@pytest.mark.parametrize("enabled", [False, True])
def test_unsupported_readonly_definition_cannot_claim_enabled_normal_worker_path(tmp_path, enabled):
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/drmm_recent_alert_readonly_shadow_pilot.v1.json").read_bytes())
    doc = validate_playbook_document(payload)
    assert doc.target_type == "provider_object"
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": doc.playbook_id, "version": doc.version, "fingerprint": doc.fingerprint,
        "client_id": "10", "target_id": "alert-1", "allowed_read_capabilities": sorted(doc.capabilities),
        "enabled": enabled, "selector_context": {}}]}
    result = run_selection_probe(tmp_path, payload, policy, worker=True, time_lane=True)
    if enabled:
        assert result.returncode != 0 and result.stdout == b""
    else:
        assert result.returncode == 0, result.stderr.decode()
        args = selection_args(); args["selection_policy"] = policy
        args["evidence"]["selection_after"] = json.loads(result.stdout)
        assert j.build_selection_plan(**args).grants == ()


@pytest.mark.parametrize("time_lane", [False, True])
def test_existing_windows_time_scope_keeps_its_exact_context_and_runtime_enable_gate(tmp_path, time_lane):
    from jason_runtime.json_windows_time_preprod import READ_CAPABILITIES
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/windows_time_source.v1.json").read_bytes())
    doc = validate_playbook_document(payload)
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": doc.playbook_id, "version": doc.version, "fingerprint": doc.fingerprint,
        "client_id": "10", "target_id": "alert-1", "allowed_read_capabilities": sorted(READ_CAPABILITIES),
        "enabled": True, "selector_context": {"site_name": "Example Site", "device_uid": "device-1", "hostname": "PC-1"}}]}
    result = run_selection_probe(tmp_path, payload, policy, time_lane=time_lane)
    if time_lane:
        assert result.returncode == 0, result.stderr.decode()
        assert json.loads(result.stdout)["bindings_sha256"] == semantic_bindings(policy)[1]
    else:
        assert result.returncode != 0 and result.stdout == b""


def empty_foundation_args():
    args = selection_args()
    args["selection_policy"] = {"schema_version": "1.0", "organization_id": "aot", "entries": []}
    args["evidence"]["selection_after"] = j.selection_validation(args["selection_policy"], [])
    return args


def test_initial_empty_foundation_has_exact_zero_effect_scope_and_explicit_owner_review():
    from jason_runtime.native_objective_issuance import _selection_policy_material
    args = empty_foundation_args()
    plan = j.build_selection_plan(**args)
    policy, digest = _selection_policy_material(args["selection_policy"])
    assert policy == args["selection_policy"] and digest == p.hash_bytes(plan.files[0].after)
    proof = plan.evidence["selection_after"]
    assert proof["bindings"] == [] and proof["ticket_holds"] == {} and proof["versions"] == []
    assert len(plan.files) == 1 and plan.files[0].before is None
    assert plan.files[0].path == j.SELECTION_POLICY and plan.files[0].uid == 0 and plan.files[0].mode == 0o444
    assert plan.grants == () and plan.preserved_grants == args["grants"]
    scope = plan.scope()
    assert scope["selection_before"] is None and scope["selection_policy"] == policy
    for key in ("provider_mutations_allowed", "provider_grants_created", "playbook_activation_allowed",
                "version_promotion_allowed", "operational_acceptance_allowed", "independent_boundary_update_allowed"):
        assert scope[key] is False
    profile = j.profile(plan)
    assert "absent -> empty" in profile.impact
    assert "selected entries=0" in profile.impact and "legacy ticket holds=0" in profile.impact
    assert profile.steps[0]["arguments"]["selection_policy_sha256"] == digest
    assert profile.steps[0]["arguments"]["scope_sha256"] == plan.digest


@pytest.mark.parametrize("defect", ["extra_policy_field", "nonempty_holds", "invented_version", "prior_proof", "already_loaded"])
def test_initial_empty_foundation_cannot_hide_other_material_or_existing_state(defect):
    args = empty_foundation_args(); evidence = args["evidence"]; proof = evidence["selection_after"]
    if defect == "extra_policy_field":
        args["selection_policy"]["enabled"] = True
        proof["policy_sha256"] = p.hash_bytes(j.policy_bytes(args["selection_policy"]))
    elif defect == "nonempty_holds":
        proof["ticket_holds"] = {"99": 10}
    elif defect == "invented_version":
        proof["versions"] = selection_fixture()[1]
    elif defect == "prior_proof":
        evidence["selection_before"] = deepcopy(proof)
    else:
        for health in evidence["consumer_baselines"].values():
            health.update(selection_status="ready", effective_selection_path=str(j.SELECTION_POLICY),
                          selection_bindings_sha256=proof["bindings_sha256"])
    with pytest.raises(PermissionError):
        j.build_selection_plan(**args)


def test_existing_empty_policy_formatting_change_is_not_new_initial_foundation():
    args = empty_foundation_args()
    policy = args["selection_policy"]; proof = deepcopy(args["evidence"]["selection_after"])
    # Different bytes with unchanged semantics may not borrow the absent-file exception.
    args["observed"][j.SELECTION_POLICY] = json.dumps(policy, indent=2).encode()
    args["evidence"]["selection_before"] = proof
    digest = json.loads(args["observed"][p.CONFIG])["policy_digest"]
    args["evidence"]["consumer_baselines"] = {
        name: inactive_readback(policy, digest) for name in j.CONSUMERS}
    plan = j.build_selection_plan(**args)
    with pytest.raises(PermissionError, match="SEMANTIC_SELECTION_CHANGE_REQUIRED"):
        j.profile(plan)


def test_admin_enrollment_can_follow_loaded_empty_foundation_without_a_ticket_claim():
    args = admin_args()
    policy = empty_foundation_args()["selection_policy"]
    proof = j.selection_validation(policy, [])
    args["evidence"]["selection_before"] = deepcopy(proof)
    args["evidence"]["selection_after"] = deepcopy(proof)
    digest = json.loads(args["observed"][p.CONFIG])["policy_digest"]
    args["evidence"]["consumer_baselines"] = {
        name: inactive_readback(policy, digest) for name in j.CONSUMERS}
    plan = j.build_admin_plan(**args)
    assert len(plan.grants) == 2 and {row["capability"] for row in plan.grants} == {"playbook.json.manage"}
    assert j.SELECTION_POLICY not in {file.path for file in plan.files}
    assert plan.evidence["selection_before"] == plan.evidence["selection_after"] == proof
    assert all(health["selection_status"] == "ready" and health["status"] == "inactive"
               for health in args["evidence"]["consumer_baselines"].values())


@pytest.mark.parametrize("integrated_host", ["empty-selection"], indirect=True)
def test_actual_signed_empty_foundation_publishes_and_loads_without_registry_or_grant_mutation(integrated_host):
    x = integrated_host
    before_registry = x.registry_path.read_bytes()
    before_grants = grant_rows(p.AUTHORITY)
    original = x.decision.retained(x.plan)[0]
    assert x.plan.evidence["selection_after"]["bindings"] == []
    assert "JASON_TICKET_WORKER_HOSTING=external" in x.containers["jason-runtime"]["Config"]["Env"]
    assert all(row["probe"]()["selection_status"] == "not_loaded" for row in x.containers.values())
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert json.loads(j.SELECTION_POLICY.read_bytes()) == {"schema_version": "1.0", "organization_id": "aot", "entries": []}
    assert x.registry_path.read_bytes() == before_registry and grant_rows(p.AUTHORITY) == before_grants
    assert x.plan.grants == () and not any(event.startswith("cas:") for event in x.log)
    expected_digest = hashlib.sha256(b"[]").hexdigest()
    for name, identity in x.plan.evidence["consumers"].items():
        row = x.containers[name]; health = row["probe"]()
        assert row["Id"] == identity["container_id"] and row["Image"] == identity["image_id"]
        assert health["selection_status"] == "ready" and health["selection_bindings_sha256"] == expected_digest
        assert health["effective_selection_path"] == str(j.SELECTION_POLICY)
        assert health["status"] == "inactive" and health["workflow_ready"] is False and health["contracts"] == []
        assert x.log.count("stop:" + name) == x.log.count("start:" + name) == 1
    assert not p.ANCHOR_HANDOFF.exists()
    before_log = list(x.log)
    assert x.dispatch() is None and x.log == before_log


@pytest.mark.parametrize("integrated_host", ["empty-selection"], indirect=True)
def test_actual_empty_foundation_failure_restores_absence_and_unloaded_consumer_state(integrated_host):
    x = integrated_host
    original = x.decision.retained(x.plan)[0]
    before_grants = grant_rows(p.AUTHORITY); before_registry = x.registry_path.read_bytes()
    x.fault[0] = "write:" + j.SELECTION_POLICY.name
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == original["claim_id"]
    assert not j.SELECTION_POLICY.exists() and not p.ANCHOR_HANDOFF.exists()
    assert x.registry_path.read_bytes() == before_registry and grant_rows(p.AUTHORITY) == before_grants
    assert all(row["probe"]()["selection_status"] == "not_loaded" and row["probe"]()["status"] == "inactive"
               for row in x.containers.values())


@pytest.mark.parametrize("integrated_host", ["empty-selection"], indirect=True)
def test_actual_empty_foundation_ready_loss_recovers_expired_original_claim_without_republication(integrated_host):
    x = integrated_host
    original = x.decision.retained(x.plan)[0]
    x.fault[0] = "write:" + x.plan.digest + ".ready.json"
    with pytest.raises(RuntimeError, match="lost response"):
        x.dispatch()
    assert j.SELECTION_POLICY.exists() and p.ANCHOR_HANDOFF.exists()
    x.clock[0] += timedelta(hours=1)
    result = x.dispatch()
    assert result["status"] == "verified" and result["claim_id"] == original["claim_id"]
    assert x.log.count("write:" + j.SELECTION_POLICY.name) == 1
    assert not any(event.startswith("cas:") for event in x.log)
    assert not p.ANCHOR_HANDOFF.exists()
