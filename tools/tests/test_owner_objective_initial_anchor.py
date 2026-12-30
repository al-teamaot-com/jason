"""Initial trust is a new exact transaction, never a consumed enrollment retry."""
import ast
from copy import deepcopy
import json
from pathlib import Path

import pytest

from kernel.signed_owner_release import ADMIN_OWNER_OID

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_anchor_successor as successor
from test_owner_objective_current_install import enrollment_fixture
from test_owner_objective_journal_admission import before_material


def v1_enrollment_fixture():
    # The current repository template includes the later unsigned timer-path
    # proposal; it was NOT installed in the original V1 Root enrollment.
    # Use one consistent historical V1 unit and ledger scope in all isolated
    # first-trust tests, never a source template mistaken for live readback.
    args = enrollment_fixture()
    future = b"ReadWritePaths=/home/al/.config/systemd/user /etc/jason/release-readback-recovery\n"
    assert args["unit_before"].count(future) == 1
    args["unit_before"] = args["unit_before"].replace(future, b"", 1)
    return args


def initial_args():
    old = p.build_enrollment_plan(**v1_enrollment_fixture())
    original = {file.path: file.after for file in old.files}
    original.update({file.path: file.after for file in old.activation_files})
    repo = Path(__file__).resolve().parents[2]
    entry = (repo / p.ANCHOR_ENTRY).read_bytes()
    _, names = p.anchor_source_declarations(entry, p.ANCHOR_FILES)
    anchor = {name: (repo / name).read_bytes() for name in names}
    source = {name: (repo / name).read_bytes() for name in p.TRUSTED_FILES}
    observed = {path: original.get(path) for path in p.initial_anchor_targets(anchor)}
    config = json.loads(observed[p.CONFIG])
    evidence = dict(predecessor_scope=old.digest, policy_digest=config["policy_digest"],
        unchanged_files={str(p.APPROVAL_POLICY): p.hash_bytes(original[p.APPROVAL_POLICY]),
                         str(p.OWNER_POLICY): "8" * 64},
        native={"retained_plans": {}, "native_intent_present": False,
                "effective": {"schema_version": "3.0", "status": "verified_component_release",
                              "manifest_sha256": "1" * 64, "scope_sha256": "2" * 64,
                              "release_policy_sha256": "3" * 64,
                              "release_id": "release-" + "f" * 16,
                              "components": {
                                  **{name: {"revision": "f" * 40,
                                            "container_id": ("a" if name == "jason-runtime" else "b") * 64,
                                            "image_id": "sha256:" + "c" * 64}
                                     for name in p.INITIAL_ANCHOR_CONSUMERS},
                                  "jason-teams-gateway": {"revision": "f" * 40,
                                      "container_id": "d" * 64, "image_id": "sha256:" + "e" * 64}}}},
        gates={"breaker_state": "closed"},
        enrollment_scope=old.digest, journal_admission=before_material(), freeze_sha256="7" * 64, prior_initial_results={},
        enrollment_records={old.digest + suffix: p.hash_bytes(suffix.encode())
                            for suffix in (".intent.json", ".result.json", ".activation-ready.json")},
        consumer_states={name: dict(id=("a" if name == "jason-runtime" else "b") * 64,
            image="sha256:" + "c" * 64, config_sha256="d" * 64, source_sha="f" * 40, running=True,
            started_at="2026-11-30T01:00:00+00:00", host_pid=101, application_pid=1)
            for name in p.INITIAL_ANCHOR_CONSUMERS})
    return dict(source_sha="f" * 40, reviewed_sha="9" * 40, observed=observed, source=source,
                anchor_source=anchor, grants=old.refresh.grants + old.new_grants, evidence=evidence)


def test_initial_first_trust_fixture_binds_original_enrollment_unit_to_original_ledger():
    args = initial_args()
    predecessor = p.build_enrollment_plan(**v1_enrollment_fixture())
    old_unit = next(file.after for file in predecessor.files if file.path == p.EXECUTOR_UNIT)
    assert old_unit == args["observed"][p.EXECUTOR_UNIT]
    assert predecessor.digest == args["evidence"]["enrollment_scope"]
    assert args["evidence"]["predecessor_scope"] == predecessor.digest
    selected = {file.path: file.after for file in predecessor.files
                if file.path in {p.ANCHOR / name for name in p.ANCHOR_FILES}
                | {p.ANCHOR_CONFIG, p.EXECUTOR_UNIT}}
    assert {path: args["observed"][path] for path in selected} == selected
    assert b"ReadWritePaths=/home/al/.config/systemd/user" not in old_unit


def test_initial_plan_has_exact_new_trust_and_preserves_existing_authority():
    args = initial_args()
    plan = p.build_initial_anchor_plan(**args)
    p.validate_initial_anchor_plan(plan)
    scope = plan.scope()
    assert scope["action"] == p.INITIAL_ANCHOR_ACTION != p.ENROLLMENT_ACTION
    assert scope["scope_schema_id"] == p.INITIAL_ANCHOR_SCHEMA
    assert scope["independent_schema_before"] == "1.0"
    assert scope["independent_schema_after"] == "3.0"
    assert scope["grants_preserved"] == list(args["grants"])
    assert scope["consumed_enrollment_reuse_allowed"] is False
    assert scope["prior_enrollment_changes_allowed"] is False
    assert scope["authority_grant_changes_allowed"] is False
    assert scope["approval_policy_changes_allowed"] is False
    assert scope["reload_same_containers"] == ["jason-runtime", "jason-mcp-pilot"]
    assert scope["production_image_or_configuration_changes_allowed"] is False
    assert {file.path for file in plan.files} == set(p.initial_anchor_targets(args["anchor_source"]))
    assert not {p.APPROVAL_POLICY, p.AUTHORITY, p.APPROVAL_DB, p.OWNER_POLICY} & {file.path for file in plan.files}
    assert all(p.LEDGER not in file.path.parents for file in plan.files)
    before = json.loads(args["observed"][p.CONFIG])
    after = json.loads(next(file.after for file in plan.files if file.path == p.CONFIG))
    assert {key for key in set(before) | set(after) if before.get(key) != after.get(key)} == {
        "source_sha", "files_sha256", "maintenance_contract_version", "production_release_contract_version"}
    assert after["maintenance_contract_version"] == after["production_release_contract_version"] == "2.0.0"
    bootstrap = next(file.after for file in plan.files if file.path == p.INITIAL_ANCHOR_BOOTSTRAP)
    selected = json.loads(next(file.after for file in plan.files if file.path == p.ANCHOR_CONFIG))
    assert successor.validate_generation(selected, bootstrap) == selected
    assert selected["generation_id"] == "bootstrap"
    assert plan.files[-1].path == p.REGISTRATION
    assert p.INITIAL_ANCHOR_GENERATIONS in plan.directories
    assert not set(plan.directories) & set(p.ENROLLMENT_DIRS)


@pytest.mark.parametrize("fault", ["schema2", "schema3", "bootstrap_exists", "new_file_exists", "missing_target",
    "old_pin_changed", "owner", "admin", "maintenance_already_v2", "production_already_v2", "registration_changed",
    "grant_missing", "grant_client", "grant_owner_approval", "old_worker_pin", "policy_digest", "missing_history",
    "different_history", "consumer_missing", "consumer_stopped", "consumer_source", "consumer_image", "consumer_extra"])
def test_initial_plan_denies_foreign_or_incomplete_before_state(fault):
    args = initial_args()
    observed, evidence = args["observed"], args["evidence"]
    cfg = json.loads(observed[p.CONFIG])
    pins = json.loads(observed[p.ANCHOR_CONFIG])
    if fault in ("schema2", "schema3"):
        pins["schema_version"] = "2.0" if fault == "schema2" else "3.0"
        observed[p.ANCHOR_CONFIG] = p.canonical(pins)
    elif fault == "bootstrap_exists": observed[p.INITIAL_ANCHOR_BOOTSTRAP] = b"{}"
    elif fault == "new_file_exists":
        name = next(name for name in args["anchor_source"] if name not in p.ANCHOR_FILES)
        observed[p.ANCHOR / name] = args["anchor_source"][name]
    elif fault == "missing_target": observed.pop(p.REGISTRATION)
    elif fault == "old_pin_changed": observed[p.ANCHOR / p.ANCHOR_ENTRY] += b"\n# foreign\n"
    elif fault in ("owner", "admin"):
        cfg["owner_oid"] = "foreign" if fault == "owner" else ADMIN_OWNER_OID
    elif fault == "maintenance_already_v2": cfg["maintenance_contract_version"] = "2.0.0"
    elif fault == "production_already_v2": cfg["production_release_contract_version"] = "2.0.0"
    elif fault == "registration_changed": observed[p.REGISTRATION] = b"{}"
    elif fault == "grant_missing": args["grants"] = args["grants"][:-1]
    elif fault in ("grant_client", "grant_owner_approval"):
        grants = deepcopy(args["grants"])
        row = next(row for row in grants if row["subject_id"] == p.OWNER)
        row["client_id" if fault == "grant_client" else "approval_required"] = "any" if fault == "grant_client" else True
        args["grants"] = grants
        cfg["required_grants_sha256"] = {row["grant_id"]: p.hash_bytes(p.canonical(row)) for row in grants}
    elif fault == "old_worker_pin": observed[p.TRUSTED / p.TRUSTED_FILES[0]] += b"\n# changed\n"
    elif fault == "policy_digest": evidence["policy_digest"] = "0" * 64
    elif fault == "missing_history": evidence["enrollment_records"].pop(evidence["enrollment_scope"] + ".result.json")
    elif fault == "different_history": evidence["enrollment_scope"] = "1" * 64
    elif fault == "consumer_missing": evidence["consumer_states"].pop("jason-mcp-pilot")
    elif fault == "consumer_stopped": evidence["consumer_states"]["jason-mcp-pilot"]["running"] = False
    elif fault == "consumer_source": evidence["consumer_states"]["jason-runtime"]["source_sha"] = "0" * 40
    elif fault == "consumer_image": evidence["consumer_states"]["jason-runtime"]["image"] = "latest"
    elif fault == "consumer_extra": evidence["consumer_states"]["jason-runtime"]["caller_restart"] = True
    if cfg != json.loads(observed[p.CONFIG]):
        observed[p.CONFIG] = p.canonical(cfg)
        observed[p.REGISTRATION] = p.canonical(p.registration_for(cfg))
    with pytest.raises(PermissionError): p.build_initial_anchor_plan(**args)


def test_new_trust_can_follow_application_and_worker_refresh_from_same_reviewed_source():
    args = initial_args()
    cfg = json.loads(args["observed"][p.CONFIG])
    cfg["source_sha"] = args["source_sha"]
    cfg["files_sha256"] = {name: p.hash_bytes(raw) for name, raw in args["source"].items()}
    args["observed"].update({p.TRUSTED / name: raw for name, raw in args["source"].items()})
    args["observed"][p.CONFIG] = p.canonical(cfg)
    args["observed"][p.REGISTRATION] = p.canonical(p.registration_for(cfg))
    plan = p.build_initial_anchor_plan(**args)
    assert json.loads(next(file.after for file in plan.files if file.path == p.CONFIG))["source_sha"] == cfg["source_sha"]
    assert plan.digest != args["evidence"]["enrollment_scope"]


@pytest.mark.parametrize("fault", ["extra", "missing", "split", "syntax", "escape"])
def test_initial_closure_is_exact_compiled_source_without_candidate_execution(fault):
    args = initial_args()
    anchor = args["anchor_source"]
    if fault == "extra": anchor["tools/arbitrary.py"] = b"raise RuntimeError('never execute')"
    if fault == "missing": anchor.pop("tools/owner_objective_authority_enrollment.py")
    if fault == "split": args["source"][p.TRUSTED_FILES[0]] += b"\n# split\n"
    if fault == "syntax": anchor["tools/owner_objective_authority_enrollment.py"] = b"invalid source @"
    if fault == "escape": anchor[p.ANCHOR_ENTRY] = anchor[p.ANCHOR_ENTRY].replace(
        b'"tools/owner_objective_anchor_successor.py"', b'"tools/../owner_objective_anchor_successor.py"')
    with pytest.raises((PermissionError, SyntaxError)): p.build_initial_anchor_plan(**args)


def test_shared_declaration_parser_preserves_successor_validation_exactly():
    args = initial_args()
    raw = args["anchor_source"][p.ANCHOR_ENTRY]
    assert successor.source_declarations(raw) == p.anchor_source_declarations(raw, p.ANCHOR_FILES)
    with pytest.raises(PermissionError, match="ANCHOR_SUCCESSOR_REQUIRED_RECOVERY_ACTIONS"):
        successor.source_declarations(raw.replace(b"UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR", b"UNREVIEWED-OTHER-ACTION"))


def test_shared_parser_accepts_only_one_bounded_successor_action_and_planner_extension():
    raw = (Path(__file__).resolve().parents[2] / p.ANCHOR_ENTRY).read_bytes()
    declarations = {node.targets[0].id: ast.literal_eval(node.value)
                    for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                    and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id in ("MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES")}
    original_actions, original_extensions = (declarations[key] for key in
                                             ("MAINTENANCE_ACTION_SCOPES", "ANCHOR_EXTENSION_FILES"))
    # Only the declaration envelope grows. Actual actions and permissions are
    # still selected by the exact signed generation and its pinned source.
    actions = original_actions + tuple({"action_id": f"TEST-EXACT-ACTION-{i}",
        "scope_schema_id": f"test-exact-action-{i}", "title": "Isolated test"}
        for i in range(13 - len(original_actions)))
    extensions = original_extensions + tuple(f"tools/isolated_test_planner_{i}.py"
        for i in range(33 - len(original_extensions)))
    def source(a, e):
        return (f"MAINTENANCE_ACTION_SCOPES = {a!r}\n"
                f"ANCHOR_EXTENSION_FILES = {e!r}\n").encode()
    declared, names = successor.source_declarations(source(actions, extensions))
    assert declared == actions and len(declared) == 13
    assert len(extensions) == 33 and set(extensions) <= set(names)
    assert len(names) <= p.ANCHOR_DECLARATION_MAX_FILES
    with pytest.raises(PermissionError, match="ANCHOR_SUCCESSOR_ACTION_CATALOGUE"):
        successor.source_declarations(source(actions + ({"action_id": "TEST-OVER-LIMIT",
            "scope_schema_id": "test-over-limit", "title": "Over bound"},), extensions))
    with pytest.raises(PermissionError, match="ANCHOR_SUCCESSOR_REQUIRED_RECOVERY_ACTIONS"):
        successor.source_declarations(source(actions, extensions + ("tools/over_bound.py",)))
    with pytest.raises(PermissionError, match="ANCHOR_SUCCESSOR_DUPLICATE_ACTION"):
        successor.source_declarations(source(actions[:-1] + (actions[0],), extensions))


@pytest.mark.parametrize("fault", ["launcher", "sandbox", "privileges", "restart", "duplicate", "generation_present"])
def test_initial_unit_delta_preserves_fixed_executor_and_sandbox(fault):
    args = initial_args()
    before = args["observed"][p.EXECUTOR_UNIT]
    if fault == "launcher": before = before.replace(b"ExecStart=", b"ExecStart=/bin/sh ")
    if fault == "sandbox": before = before.replace(b"ProtectSystem=strict", b"ProtectSystem=false")
    if fault == "privileges": before = before.replace(b"NoNewPrivileges=yes", b"NoNewPrivileges=no")
    if fault == "restart": before = before.replace(b"Restart=on-failure", b"Restart=always")
    if fault == "duplicate": before += b"ExecStart=/bin/true\n"
    if fault == "generation_present": before += ("ReadWritePaths=" + str(p.INITIAL_ANCHOR_GENERATIONS) + "\n").encode()
    args["observed"][p.EXECUTOR_UNIT] = before
    with pytest.raises(PermissionError, match="INITIAL_ANCHOR_FIXED_EXECUTOR"):
        p.build_initial_anchor_plan(**args)


def test_first_trust_binds_only_exact_timer_restore_write_directories():
    args = initial_args()
    original = args['observed'][p.EXECUTOR_UNIT]
    plan = p.build_initial_anchor_plan(**args)
    after = next(file.after for file in plan.files if file.path == p.EXECUTOR_UNIT)
    addition = b''.join(('ReadWritePaths=' + str(path) + '\n').encode()
                        for path in (p.INITIAL_ANCHOR_GENERATIONS,
                                     *p.INITIAL_ANCHOR_TIMER_WRITE_PATHS))
    retained = ('ReadWritePaths=' + str(p.TRUSTED) + '\n').encode()
    assert original.count(retained) == 1
    assert after == original.replace(retained, retained + addition, 1)
    assert len(p.INITIAL_ANCHOR_TIMER_WRITE_PATHS) == 2
    assert p.HOST_POLICY.parent in p.INITIAL_ANCHOR_TIMER_WRITE_PATHS
    assert b'ReadWritePaths=/home\n' not in after
    assert b'ReadWritePaths=/etc\n' not in after
    assert b'ProtectHome=read-only\n' in after
    assert b'ProtectSystem=strict\n' in after
    assert b'NoNewPrivileges=yes\n' in after
    assert plan.scope()['files'] != []
    assert next(file.before for file in plan.files
                if file.path == p.EXECUTOR_UNIT) == original
    assert next(file.after for file in plan.files
                if file.path == p.EXECUTOR_UNIT) == after


@pytest.mark.parametrize('value', [
    b'ReadWritePaths=/home\n',
    b'ReadWritePaths=/home/al\n',
    b'ReadWritePaths=/etc\n',
    b'ReadWritePaths=/\n',
    b'ReadWritePaths=/home/al/.config/systemd/user\n',
    b'ReadWritePaths=/etc/jason/release-readback-recovery\n',
])
def test_first_trust_fails_closed_on_preexisting_broad_or_duplicate_grant(value):
    args = initial_args()
    args['observed'][p.EXECUTOR_UNIT] += value
    with pytest.raises(PermissionError, match='INITIAL_ANCHOR_FIXED_EXECUTOR'):
        p.build_initial_anchor_plan(**args)


def test_initial_trust_accepts_independently_verified_distinct_runtime_and_mcp_sources():
    args = initial_args()
    consumer = args['evidence']['consumer_states']
    native = args['evidence']['native']['effective']
    # A new reviewed Root trust candidate may follow a separately verified
    # Runtime release and a newer MCP-only release without replacing either.
    consumer['jason-runtime']['source_sha'] = '1' * 40
    consumer['jason-mcp-pilot']['source_sha'] = '2' * 40
    native['components']['jason-runtime']['revision'] = '1' * 40
    native['components']['jason-mcp-pilot']['revision'] = '2' * 40
    native['release_id'] = 'release-' + '2' * 16
    plan = p.build_initial_anchor_plan(**args)
    p.validate_initial_anchor_plan(plan)
    assert plan.source_sha == args['source_sha'] == 'f' * 40
    assert plan.evidence['consumer_states'] == consumer
    assert plan.evidence['native']['effective'] == native
    assert plan.scope()['production_container_replacement_allowed'] is False


@pytest.mark.parametrize('mutation', ['missing_effective', 'wrong_release', 'wrong_image',
                                      'wrong_container', 'wrong_source', 'missing_mcp',
                                      'foreign_status', 'invalid_digest'])
def test_distinct_native_release_receipt_denied_when_not_exactly_bound(mutation):
    args = initial_args()
    effective = args['evidence']['native']['effective']
    if mutation == 'missing_effective':
        args['evidence']['native'].pop('effective')
    elif mutation == 'wrong_release':
        effective['release_id'] = 'release-' + '3' * 16
    elif mutation == 'wrong_image':
        effective['components']['jason-mcp-pilot']['image_id'] = 'sha256:' + '9' * 64
    elif mutation == 'wrong_container':
        effective['components']['jason-runtime']['container_id'] = '9' * 64
    elif mutation == 'wrong_source':
        effective['components']['jason-mcp-pilot']['revision'] = '9' * 40
    elif mutation == 'missing_mcp':
        effective['components'].pop('jason-mcp-pilot')
    elif mutation == 'foreign_status':
        effective['status'] = 'unverified'
    elif mutation == 'invalid_digest':
        effective['manifest_sha256'] = 'bad'
    with pytest.raises(PermissionError):
        p.build_initial_anchor_plan(**args)


def test_successor_reuses_only_identical_syntax_and_rebuilds_current_evidence():
    from test_owner_objective_anchor_successor import plan_args
    args = plan_args()
    first = successor.build_plan(**args)
    prior = p._initial_source_syntax.cache_info()
    args["evidence"]["native"]["service_started_at"] = "2026-12-01T10:00:00+00:00"
    changed = successor.build_plan(**args)
    assert p._initial_source_syntax.cache_info().hits > prior.hits
    assert changed.digest != first.digest and changed.target != first.target
    args["source"][successor.IMPLEMENTATION] += b"\nmalformed = (\n"
    with pytest.raises(SyntaxError):
        successor.build_plan(**args)
