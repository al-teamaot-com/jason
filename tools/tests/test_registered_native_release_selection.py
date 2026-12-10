"""Reusable release selection uses enrolled data and original exact signed claims."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kernel.native_release_selection import RELEASE_OPERATIONS, release_components
from jason_runtime.native_approval_boundary import (
    NativeApprovalBoundary, PRODUCTION_V2, admitted_component_contract, parse_registration,
)
from jason_runtime.native_objective_issuance import review
from tools import owner_objective_root_worker as worker
from tools.owner_objective_current_install_plan import registration_for
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools import pmv4_objective_coordinated_release as binding
from tools import scoped_backport_coordinated as co
from tools.scoped_backport_release import digest, ScopedBackportDenied
from test_pmv4_teams_objective_admission import case, NOW
from test_scoped_backport_coordinated import normal_manifest, normal_profile
from test_pmv4_objective_coordinated_release import TeamsHost

ROWS = [
    {"component_id": "financial-statements", "operation_type": "independent-component"},
    {"component_id": "runtime-delivery", "operation_type": "coordinated-components"},
]


def config():
    return dict(operations=["coordinated-release"],
        requester_identity_id="jason-autonomy-worker",
        policy_path="/var/lib/jason/authority/universal-approval-policy.json",
        authority_db="/var/lib/jason/authority/authority.sqlite3",
        bindings_db="/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3",
        activation_path="/etc/jason-owner-release/coordinated-readback/owner-objective-registration.json",
        source_sha="a"*40, policy_digest="b"*64,
        production_release_contract_version="2.0.0", release_components=deepcopy(ROWS))


def anchor(*args):
    assert args == ("production-admission",)
    return {"action_id": "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER",
            "scope_schema_id": "ticket-core-policy-consumer-release-v1",
            "capability_name": PRODUCTION_V2[0], "capability_version": PRODUCTION_V2[1]}


def test_root_installer_and_runtime_project_same_enrolled_components(monkeypatch):
    monkeypatch.setattr(worker, "anchor_call", anchor)
    cfg = config()
    observed = worker.current_registration(cfg)
    assert observed == registration_for(cfg)
    assert parse_registration(json.dumps(observed)) == observed
    assert observed["schema_version"] == "3.0"
    assert observed["contracts"] == [list(PRODUCTION_V2)]
    assert observed["release_components"] == ROWS
    boundary = NativeApprovalBoundary(None, None, contracts=(PRODUCTION_V2,),
                                     release_components=release_components(ROWS))
    assert admitted_component_contract(boundary, "financial-statements") == PRODUCTION_V2
    assert admitted_component_contract(boundary, "runtime-delivery") == PRODUCTION_V2
    with pytest.raises(PermissionError, match="NOT_ENROLLED"):
        admitted_component_contract(boundary, "unreviewed-component")
    legacy = config()
    legacy.pop("release_components")
    assert worker.current_registration(legacy)["schema_version"] == "2.0"


@pytest.mark.parametrize("value", [[], ROWS + [ROWS[0]], list(reversed(ROWS)),
    [{"component_id":"runtime-delivery", "operation_type":"shell"}],
    [{"component_id":"coordinated-controller", "operation_type":"coordinated-components"}],
    [{"component_id":"runtime-delivery", "operation_type":"coordinated-components", "path":"/bin/sh"}],
    [{"component_id":"../runtime", "operation_type":"coordinated-components"}],
])
def test_unknown_duplicate_unsorted_or_executable_selection_denied(value):
    with pytest.raises(PermissionError):
        release_components(value)


def test_selector_cannot_enroll_itself_through_legacy_registration():
    cfg = config()
    cfg["production_release_contract_version"] = "1.0.0"
    with pytest.raises(PermissionError, match="ADMISSION"):
        worker.registered_release_components(cfg)
    public = dict(schema_version="2.0", ready=True, source_sha="a"*40,
                  policy_digest="b"*64, requester_identity_id="jason-autonomy-worker",
                  contracts=[list(PRODUCTION_V2)], release_components=ROWS)
    with pytest.raises(PermissionError):
        parse_registration(json.dumps(public))


def test_original_claim_contract_is_exact_not_a_version_fallback():
    m = normal_manifest()
    args = co.teams_release_arguments(m, component_id="runtime-delivery", version="2.0.0")
    claim = dict(approval_id="planapproval-objective-"+"a"*32, step_index=0,
                 plan_fingerprint="b"*64, claim_id="c"*64, owner_evidence_sha256="d"*64,
                 step_material=dict(capability_name=PRODUCTION_V2[0],capability_version="2.0.0",
                     arguments=dict(args, native_profile_sha256="e"*64)))
    assert co.teams_claim_contract(m, claim) == ("2.0.0", args)
    changed = deepcopy(claim)
    changed["step_material"]["arguments"]["action_id"] = RELEASE_OPERATIONS["independent-component"][0]
    with pytest.raises(ScopedBackportDenied):
        co.teams_claim_contract(m, changed)
    changed = deepcopy(claim)
    changed["step_material"]["capability_version"] = "1.0.0"
    with pytest.raises(ScopedBackportDenied):
        co.teams_claim_contract(m, changed)


def test_current_review_rejects_component_operation_substitution():
    m = normal_manifest()
    profile = binding.profile_for(m, normal_profile(m), "b"*64,
                                  component_id="runtime-delivery", contract_version="2.0.0")
    payload = {"profile": profile.material(), "profile_sha256": profile.sha256,
               "expected_steps": list(profile.expected_steps())}
    boundary = NativeApprovalBoundary(SimpleNamespace(call=lambda *a,**kw:payload), None,
        contracts=(PRODUCTION_V2,), policy_digest="b"*64, release_components=release_components(ROWS))
    assert review(boundary, "runtime-delivery", m["scope_sha256"])[0] == profile.material()
    wrong = NativeApprovalBoundary(boundary.client, None, contracts=(PRODUCTION_V2,), policy_digest="b"*64,
        release_components=(("runtime-delivery", "independent-component"),))
    with pytest.raises(PermissionError, match="differs from enrolled"):
        review(wrong, "runtime-delivery", m["scope_sha256"])


class EnrolledTeamsHost(TeamsHost):
    def verify_teams_claim(self, manifest, reference):
        assert self.locked
        record = json.loads((self.directory / ("claim-"+str(reference["step_index"])+".json")).read_text())
        version, args = co.teams_claim_contract(manifest, record)
        return co.retained_teams_claim(reference,
            read_record=lambda name: json.loads((self.directory/name).read_text()),
            capability=co.TEAMS_RELEASE_CAPABILITY, arguments=args, version=version)


def test_configured_coordinated_release_uses_one_original_signed_claim(case, tmp_path, monkeypatch):
    original, envelope, sign, verify = case
    m = normal_manifest()
    p = normal_profile(m)
    action = binding.CoordinatedReleaseObjective(m,p,"b"*64,
        component_id="runtime-delivery", contract_version="2.0.0")
    profile = action.profile
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0]}]
    material["scope"]["allowed_capabilities"] = [co.TEAMS_RELEASE_CAPABILITY]
    material["scope"]["expires_at"] = (NOW+timedelta(minutes=10)).isoformat()
    ports = {**verify.ports, "allowed_components": frozenset({"runtime-delivery"}),
             "registered_profiles": (profile,)}
    registry = {key:ports[key] for key in ("policy_digest","allowed_components","registered_profiles")}
    store = RootObjectiveStore(root=tmp_path, production=False)
    aid = original["approval_id"]
    retained = store.retain_reviewed_offer(scope=co._scope(m),profile=profile,at=NOW)
    assert digest(retained["scope"]) == m["scope_sha256"]
    staged = store.stage(approval_id=aid,material=material,at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({"jason-release-manager"}),native_preflight=lambda _:True,**registry)
    store.record_delivery(approval_id=aid,provider_message_id=original["provider_message_id"],**registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    claim_args = dict(approval_id=aid,step_index=0,signed_envelope=envelope,at=NOW,
                      verify_ports=ports,native_preflight=lambda *a:True)
    claim = store.claim(**claim_args)
    host = EnrolledTeamsHost(store,m,claim)
    monkeypatch.setattr(action,"_offer",lambda **kw:(host,m,p))
    def reauthorize():
        assert host.locked
        return store.claim(**claim_args,readback_only=True)
    action.execute(claim,reauthorize=reauthorize)
    assert host.events.count("teams_consume") == 1
    assert host.outcomes == ["production_components_verified"]
    monkeypatch.setattr(binding.maintenance,"verify_successful_predecessor",lambda *a:None)
    monkeypatch.setattr(binding.live,"active_staged_offer",lambda:None)
    with pytest.raises(PermissionError, match="UNRESOLVED_NATIVE_CLAIM"):
        worker.registered_release_action(config(), "runtime-delivery", "coordinated-components",
            retained, store=store, authenticator=None, machines=frozenset())
    store.complete_from_native_readback(approval_id=aid,step_index=0,native_readback=action.readback)
    for _ in range(3):
        assert action.readback(claim)["status"] == "verified"
    assert host.events.count("teams_consume") == 1
    assert store.status(approval_id=aid)["state"] == "verified_complete"
    assert worker.registered_release_action(config(), "runtime-delivery", "coordinated-components",
        retained, store=store, authenticator=None, machines=frozenset()) is None
    assert store.reviewed_offer("runtime-delivery") == retained


def test_existing_json_workflow_configuration_reaches_typed_review_with_same_source():
    """Private readiness proof only; it does not publish policy or approve a schedule."""
    import base64
    from hashlib import sha256
    from jason_runtime.teams_workflow_configuration import TeamsWorkflowConfiguration
    from jason_runtime.native_approval_boundary import validate_reviewed_contract_arguments
    from jason_runtime.native_objective_issuance import _root_policy_material
    from tools import owner_objective_root_json_policy as domain

    root = Path(__file__).resolve().parents[2]
    raw = json.loads((root / "config/communications/teams-workflow-policy-v1.json").read_bytes())
    # A routine calendar exception is represented only in already supported
    # data. Existing hourly reminders, routing and mandatory purchase facts stay.
    candidate = deepcopy(raw)
    candidate["calendar"]["holidays"] = ["2026-12-25"]
    disabled = json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
    candidate["enabled"] = True
    enabled = json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
    parsed = TeamsWorkflowConfiguration.parse(candidate)
    assert parsed.raw["reminder_business_minutes"] == raw["reminder_business_minutes"] == 60
    registry = domain.exact_registry(
        (root / domain.REGISTRY).read_bytes(), "teams.workflow")
    manifest = dict(schema_version="jason-universal-teams-policy-activation-review-v1",
        execution_approval_required=True, independent_exact_signed_owner_evidence_required=True,
        standing_authority=False, provider_writes_prior_to_approval_allowed=False,
        allowed_running_service_to_restart_only_if_approved=registry["consumer"],
        policy=dict(destination=registry["target"], required_uid=0, required_gid=0,
            required_mode="0444", internal_canary_only=True, approval_authority_is_not_modified=True,
            disabled_sha256=sha256(disabled).hexdigest(),
            enabled_pilot_sha256=sha256(enabled).hexdigest()))
    bundle = dict(policy_id=registry["policy_id"],
                  manifest_b64=base64.b64encode(json.dumps(manifest).encode()).decode(),
                  disabled_b64=base64.b64encode(disabled).decode(),
                  enabled_b64=base64.b64encode(enabled).decode())
    assert _root_policy_material(bundle)[0] == bundle
    plan = domain.RootJsonPolicyPlan("a"*40,"a"*40,"a"*40,registry,bundle,
        b'{"owner":true}',b'{"policy_digest":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}',{})
    plan.review().validate(schema_validator=TeamsWorkflowConfiguration.parse)
    profile = domain.profile(plan)
    validate_reviewed_contract_arguments(PRODUCTION_V2,profile.steps[0]["arguments"])
    assert profile.steps[0]["arguments"]["candidate_sha"] == profile.steps[0]["arguments"]["rollback_sha"]
    assert plan.scope()["changes_container_image"] is False
    assert plan.scope()["changes_provider_authority"] is False


def test_trusted_refresh_keeps_installed_legacy_coordinator_abi(monkeypatch):
    manifest = normal_manifest()
    native_profile = normal_profile(manifest)
    original = co.teams_release_arguments
    observed = []
    def installed_v1_arguments(value):
        observed.append(value)
        return original(value)
    monkeypatch.setattr(co, "teams_release_arguments", installed_v1_arguments)
    monkeypatch.delattr(co, "teams_claim_contract")
    legacy = binding.CoordinatedReleaseObjective(manifest,native_profile,"b"*64)
    assert legacy.profile.steps[0]["capability_version"] == "1.0.0"
    assert observed == [manifest]
    with pytest.raises(PermissionError, match="REGISTERED_NATIVE_CLOSURE_REQUIRED"):
        binding.CoordinatedReleaseObjective(manifest,native_profile,"b"*64,
            component_id="runtime-delivery",contract_version="2.0.0")


@pytest.mark.parametrize("registered", [False, True])
def test_actual_once_resolves_native_kernel_before_optional_worker_selector(tmp_path, registered):
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    trusted, native = tmp_path/"worker", tmp_path/"native"
    for folder in (trusted/"tools", trusted/"implementation/kernel",
                   native/"tools", native/"implementation/kernel"):
        folder.mkdir(parents=True, exist_ok=True)
    entry = trusted/"tools/owner_objective_root_worker.py"
    entry.write_bytes(Path(worker.__file__).read_bytes())
    selector = (root/"implementation/kernel/native_release_selection.py").read_bytes()
    for install in (trusted, native):
        (install/"implementation/kernel/native_release_selection.py").write_bytes(selector)
    # Exact installed package shape: native has a regular kernel package;
    # worker has only the separately admitted selector namespace file.
    (native/"implementation/kernel/__init__.py").write_text("")
    (native/"implementation/kernel/signed_owner_release.py").write_text("NATIVE_SIGNER = True\n")
    cfg = config()
    cfg.update(schema_version="2.0", enabled=True, tenant_id="tenant", owner_oid="owner",
               owner_identity_id="owner-id")
    if not registered:
        cfg.pop("release_components")
    code = '''import importlib.util,json,sys
from pathlib import Path
from types import SimpleNamespace
entry, native = Path(sys.argv[1]), Path(sys.argv[2])
spec=importlib.util.spec_from_file_location("isolated_worker",entry)
w=importlib.util.module_from_spec(spec);sys.modules[spec.name]=w;spec.loader.exec_module(w)
w.ENTRY=entry;w.TRUSTED=entry.parents[1];w.NATIVE_INSTALL=native
config=json.loads(sys.argv[3]);w.root_read=lambda *a,**kw:json.dumps(config).encode()
w.os.geteuid=lambda:0
original=Path.lstat
def custody(path,*args,**kw):
    st=original(path,*args,**kw)
    return SimpleNamespace(st_uid=0,st_mode=st.st_mode & ~0o022)
Path.lstat=custody
w.anchor_call=lambda *a:{"action_id":"RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER",
"scope_schema_id":"ticket-core-policy-consumer-release-v1",
"capability_name":"release.production.native.promote","capability_version":"2.0.0"}
def runtime(config,**kw):
    from implementation.kernel import signed_owner_release
    assert signed_owner_release.NATIVE_SIGNER is True
    assert Path(signed_owner_release.__file__)==native/"implementation/kernel/signed_owner_release.py"
    result=w.current_registration(config)
    assert result["schema_version"] == ("3.0" if "release_components" in config else "2.0")
    return (None,None,{"current_owner_identity":lambda *a:"owner-id"})
w.runtime=runtime
w.once(verify_only=True)
'''
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code,
                             str(entry), str(native), json.dumps(cfg)], capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    assert json.loads(result.stdout)["status"] == "native_approval_worker_verified"
