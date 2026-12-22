"""Exact read-only Teams first-anchor review; no standalone Root authority."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_initial_anchor_teams as bridge
from tools.owner_objective_authority_enrollment import owner_from
from tools.pmv4_teams_objective_store import RootObjectiveStore
from test_owner_objective_initial_anchor import initial_args
from test_pmv4_teams_objective_admission import case as gateway_case


ORIGINAL_SIGNED_ROOT_HISTORY = RootObjectiveStore.historical_native_claim


@pytest.fixture
def case(tmp_path,monkeypatch):
    args=initial_args()
    raw=(Path(__file__).resolve().parents[2] /
         'config/jason-owner-authorization-profile.json').read_bytes()
    args['evidence']['unchanged_files'][str(p.OWNER_POLICY)]=p.hash_bytes(raw)
    plan=p.build_initial_anchor_plan(**args)
    profile=bridge.reviewed_profile(plan)
    assert profile.material()
    root=tmp_path/'root-store';root.mkdir(mode=0o700)
    store=RootObjectiveStore(root=root,production=False)
    # Only the already-verified exact Root file is admitted, never an arbitrary
    # transient source JSON or a signed release receipt on another channel.
    monkeypatch.setattr(bridge.installed_reader,"read",lambda path,uid,mode,maximum=0:
        b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}'
        if (path,uid,mode,maximum)==(bridge.RELEASE_POLICY,0,0o644,4096)
        else pytest.fail("wrong Root policy file or custody"))
    step=profile.expected_steps()[0]
    claim={
        'approval_id':'planapproval-'+'a'*32,
        'plan_fingerprint':'a'*64,'step_index':0,
        'claim_id':'b'*64,'owner_evidence_sha256':'c'*64,
        'step_material':deepcopy(step),
    }
    observed=[]
    def history(self,**kwargs):
        observed.append(kwargs)
        return deepcopy(claim),None
    monkeypatch.setattr(RootObjectiveStore,'historical_native_claim',history)
    signer=SimpleNamespace(authenticate=lambda envelope:'licensed-gateway')
    licensed=owner_from(raw)
    options=dict(plan=plan,store=store,approval_id=claim['approval_id'],
         signed_envelope={'uninterpreted_by_this_adapter':True},
         authenticator=signer,allowed_machine_identities=frozenset({'licensed-gateway'}),
         owner_policy_bytes=raw,
         current_owner_identity=lambda tenant,oid:
            licensed.owner_principal if (tenant,oid)==(licensed.tenant,licensed.owner_oid) else None,
         registered_profiles=(profile,))
    return plan,profile,store,claim,observed,options


def test_bridge_displays_one_exact_current_v1_original_teams_action(case):
    plan,profile,store,claim,observed,options=case
    before=next(file.before for file in plan.files if file.path==p.CONFIG)
    previous=p.json.loads(before)
    assert profile.component_id=='approval-infrastructure'
    assert profile.maximum_lifetime_seconds==900
    assert profile.policy_digest==previous['policy_digest']
    assert len(profile.steps)==1
    assert (profile.steps[0]['capability_name'],profile.steps[0]['capability_version'])==bridge.CONTRACT
    args=profile.steps[0]['arguments']
    assert args==dict(component_id='approval-infrastructure',
        candidate_sha=plan.source_sha,rollback_sha=previous['source_sha'],
        scope_sha256=plan.digest,
        manifest_sha256=p.initial_anchor_offer(plan)['manifest_sha256'],
        action_id=p.INITIAL_ANCHOR_ACTION,scope_schema_id=p.INITIAL_ANCHOR_SCHEMA)
    assert 'owner-mcp' not in str(profile.material())
    assert 'grant' not in args and 'provider' not in args
    assert bridge.reviewed_profile(plan)==profile


def test_retained_claim_requires_canonical_root_signed_gateway_and_live_owner(case):
    _,_,store,claim,seen,options=case
    ref=bridge.retained_original_claim(**options)
    assert ref=={k:claim[k] for k in ('approval_id','plan_fingerprint','step_index','claim_id','owner_evidence_sha256')}
    assert len(seen)==1
    assert seen[0]['approval_id']==options['approval_id']
    assert seen[0]['signed_envelope']==options['signed_envelope']
    assert seen[0]['authenticator'] is options['authenticator']
    assert seen[0]['allowed_machine_identities']==options['allowed_machine_identities']


@pytest.mark.parametrize('fault',[
    'missing_registered_profile','wrong_policy_profile','wrong_owner',
    'wrong_hash','wrong_action','wrong_schema','wrong_capability',
    'wrong_version','wrong_manifest','wrong_scope',
    'old_mcp_reference','terminal_claim','wrong_signed_gateway',
])
def test_original_teams_claim_denies_unbound_or_consumed_authority(case,monkeypatch,fault):
    plan,profile,store,claim,seen,options=case
    if fault=='missing_registered_profile':options['registered_profiles']=()
    elif fault=='wrong_policy_profile':options['registered_profiles']=(SimpleNamespace(policy_digest='0'*64),)
    elif fault=='wrong_owner':options['current_owner_identity']=lambda *args:'admin'
    elif fault=='wrong_hash':options['owner_policy_bytes']=options['owner_policy_bytes']+b'\n'
    elif fault=='wrong_action':claim['step_material']['arguments']['action_id']='SOME-OTHER-ACTION'
    elif fault=='wrong_schema':claim['step_material']['arguments']['scope_schema_id']='unknown-v1'
    elif fault=='wrong_capability':claim['step_material']['capability_name']='release.production.native.promote'
    elif fault=='wrong_version':claim['step_material']['capability_version']='2.0.0'
    elif fault=='wrong_manifest':claim['step_material']['arguments']['manifest_sha256']='e'*64
    elif fault=='wrong_scope':claim['step_material']['arguments']['scope_sha256']='e'*64
    elif fault=='old_mcp_reference':claim['approval_id']='owner-mcp-'+'a'*32
    elif fault=='terminal_claim':
        monkeypatch.setattr(RootObjectiveStore,'historical_native_claim',
            lambda *args,**kwargs:(deepcopy(claim),{'status':'verified'}))
    elif fault=='wrong_signed_gateway':options['authenticator']=object()
    with pytest.raises((PermissionError,ValueError,TypeError,KeyError,AttributeError)):
        bridge.retained_original_claim(**options)


def test_no_root_staging_native_claim_issue_or_production_operation(case,monkeypatch):
    _,_,_,_,_,options=case
    forbidden=('claim','stage','deliver','admit','complete_from_native_readback',
               'complete_verified_rollback')
    for name in forbidden:
        monkeypatch.setattr(RootObjectiveStore,name,
            lambda *args,**kwargs:pytest.fail('read-only bridge attempted Root mutation: '+name))
    assert bridge.retained_original_claim(**options)


def test_same_card_cannot_be_repurposed_to_another_initial_target(case):
    plan,profile,store,claim,seen,options=case
    changed=deepcopy(plan)
    changed.evidence['consumer_states']['jason-runtime']['id']='f'*64
    # Rebuilds exact source scope on each use. A changed before-image invalidates
    # the registered original card before the canonical Root claim is consulted.
    with pytest.raises(PermissionError):
        bridge.retained_original_claim(**dict(options,plan=changed))


def test_source_only_adapter_does_not_add_an_installed_native_operation():
    from tools.owner_objective_root_worker import current_registration
    from tools import owner_objective_current_install_plan as p
    # The bridge intentionally defines NO Root registration method or command.
    assert not hasattr(bridge,'activate')
    assert not hasattr(bridge,'dispatch')
    assert not hasattr(bridge,'apply')
    assert not hasattr(bridge,'issue')
    assert bridge.COMPONENT=='approval-infrastructure'
    assert p.INITIAL_ANCHOR_ACTION.startswith('ADMIT-EXACT-')


@pytest.mark.parametrize('raw',[
    b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"legacy_oauth_owner"}',
    b'{"schema_version":"1.0","production_freeze":true,"release_approval_channel":"signed_teams_owner_only"}',
    b'{"schema_version":"1.0","production_freeze":0,"release_approval_channel":"signed_teams_owner_only"}',
    b'{"schema_version":"2.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}',
    b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only","owner_override":true}',
    b'{"schema_version":"1.0","schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}',
    b'not-json',
])
def test_live_root_policy_drift_denied_before_original_claim(case,monkeypatch,raw):
    _,_,_,_,seen,options=case
    monkeypatch.setattr(bridge.installed_reader,'read',lambda *args,**kwargs:raw)
    with pytest.raises((PermissionError,ValueError)):
        bridge.retained_original_claim(**options)
    assert seen==[]


def test_unreadable_root_policy_fails_closed_before_claim(case,monkeypatch):
    _,_,_,_,seen,options=case
    monkeypatch.setattr(bridge.installed_reader,'read',lambda *args,**kwargs:
        (_ for _ in ()).throw(PermissionError('FILE_IDENTITY')))
    with pytest.raises(PermissionError,match='FILE_IDENTITY'):
        bridge.retained_original_claim(**options)
    assert seen==[]


def test_actual_original_signed_gateway_claim_from_disposable_root_store(
    case, gateway_case, tmp_path, monkeypatch,
):
    """Cryptographic Ed25519 signature, real Root records and exact source."""
    from datetime import timedelta
    from test_pmv4_teams_objective_admission import NOW
    from tools.pmv4_teams_objective_admission import plan_digest, TeamsObjectiveDenied
    _, profile, _, _, _, options = case
    signed_original, envelope, sign, gateway_verify = gateway_case
    row = deepcopy(signed_original['material']['requests'][0])
    row.update(profile.expected_steps()[0])
    row['execution_id'] = 'initial-anchor-native-claim'
    material = deepcopy(signed_original['material'])
    material['requests'] = [row]
    material['scope']['policy_digest'] = profile.policy_digest
    material['scope']['allowed_capabilities'] = [bridge.CONTRACT[0]]
    material['scope']['expires_at'] = (NOW+timedelta(minutes=4)).isoformat()

    # Earlier unit fixture replaces this method with a contract-level stub.
    # This test restores the REAL original Root implementation to verify the
    # full Ed25519/signed-card/retained-ledger evidence path.
    monkeypatch.setattr(RootObjectiveStore,'historical_native_claim',
                        ORIGINAL_SIGNED_ROOT_HISTORY)
    root = tmp_path/'real-signed-store'
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root,production=False)
    staged = store.stage(
        approval_id=signed_original['approval_id'],material=material,
        at=NOW-timedelta(seconds=10),policy_digest=profile.policy_digest,
        allowed_components=frozenset({bridge.COMPONENT}),
        allowed_requesters=frozenset({row['principal_id']}),
        registered_profiles=(profile,),native_preflight=lambda _candidate:True)
    store.record_delivery(
        approval_id=staged['approval_id'],
        provider_message_id=signed_original['provider_message_id'],
        policy_digest=profile.policy_digest,
        allowed_components=frozenset({bridge.COMPONENT}),
        registered_profiles=(profile,))
    envelope['interaction']['selections']['card_challenge']=staged['card_instance_challenge']
    sign()  # The gateway case signs the real updated envelope with Ed25519.
    ports=dict(gateway_verify.ports,
        policy_digest=profile.policy_digest,
        allowed_components=frozenset({bridge.COMPONENT}),
        registered_profiles=(profile,))
    signed_claim=store.claim(
        approval_id=staged['approval_id'],step_index=0,
        signed_envelope=envelope,at=NOW,verify_ports=ports,
        native_preflight=lambda *_: True)
    assert signed_claim['already_verified'] is False
    original=bridge.retained_original_claim(**dict(options,store=store,
        approval_id=staged['approval_id'],signed_envelope=envelope,
        authenticator=ports['authenticator'],
        allowed_machine_identities=ports['allowed_machine_identities']))
    assert original=={k:signed_claim[k] for k in (
        'approval_id','plan_fingerprint','step_index',
        'claim_id','owner_evidence_sha256')}
    assert store.status(approval_id=staged['approval_id'])['state']=='indeterminate'

    corrupt=deepcopy(envelope)
    corrupt['interaction']['selections']['card_challenge']='0'*48
    with pytest.raises((TeamsObjectiveDenied,PermissionError)):
        bridge.retained_original_claim(**dict(options,store=store,
            approval_id=staged['approval_id'],signed_envelope=corrupt,
            authenticator=ports['authenticator'],
            allowed_machine_identities=ports['allowed_machine_identities']))
    # Now the *real* canonical test ledger has completed the original action;
    # the original signed claim MUST NOT give another fresh release.
    def exact_native_readback(claim):
        args=claim['step_material']['arguments']
        return dict(status='verified',approval_id=claim['approval_id'],
            plan_fingerprint=claim['plan_fingerprint'],
            step_index=claim['step_index'],claim_id=claim['claim_id'],
            candidate_sha=args['candidate_sha'],scope_sha256=args['scope_sha256'],
            manifest_sha256=args['manifest_sha256'])
    store.complete_from_native_readback(
        approval_id=staged['approval_id'],step_index=0,
        native_readback=exact_native_readback)
    with pytest.raises(PermissionError,match='ALREADY_TERMINAL'):
        bridge.retained_original_claim(**dict(options,store=store,
            approval_id=staged['approval_id'],signed_envelope=envelope,
            authenticator=ports['authenticator'],
            allowed_machine_identities=ports['allowed_machine_identities']))


def test_read_only_first_trust_review_ignores_only_its_exact_immutable_prepare(tmp_path, monkeypatch):
    """The original V1 worker retains the current packet until review returns."""
    import hashlib
    import json
    import sqlite3
    from types import SimpleNamespace
    from tools import owner_objective_current_install as install

    inbox = tmp_path / "inbox"
    requests = inbox / "requests"
    staging = inbox / "staging"
    requests.mkdir(parents=True)
    staging.mkdir()
    database = tmp_path / "approvals.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE universal_plan_requests(approval_id TEXT, material_json TEXT)")
        db.execute("CREATE TABLE universal_plan_progress(approval_id TEXT, state TEXT, progress_json TEXT)")
        db.execute("CREATE TABLE plan_proposals(approval_id TEXT, proposal_json TEXT)")

    candidate = "d" * 40
    rollback = "c" * 40
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(
        SPOOL=inbox, APPROVAL_DB=database, CAPABILITIES={"other":"release.test.capability"},
        INITIAL_ANCHOR_ACTION="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
        INITIAL_ANCHOR_SCHEMA="initial-independent-anchor-admission-v1")
    host.candidate = host.reviewed = candidate
    host._initial_review_rollback = rollback
    host._native_teams_review = True
    monkeypatch.setattr(install, "run", lambda *args, **kw: b"{}")

    def guarded_read(path, uid, mode, **kw):
        assert uid == 1000 and mode == 0o600
        assert kw == {"maximum": 196608, "fixed_read": True}
        return path.read_bytes()
    monkeypatch.setattr(install, "read", guarded_read)

    payload = dict(schema_version="1.0", operation="prepare",
                   component_id="approval-infrastructure", candidate_sha=candidate,
                   reviewed_sha=candidate, rollback_sha=rollback,
                   action_id=host.p.INITIAL_ANCHOR_ACTION,
                   scope_schema_id=host.p.INITIAL_ANCHOR_SCHEMA,
                   observation_id="a" * 32)
    def place(data, *, wrong_name=False):
        raw=json.dumps(data, sort_keys=True).encode()
        digest=hashlib.sha256(raw).hexdigest()
        file=requests/(("f" * 64 if wrong_name else digest)+".json")
        file.write_bytes(raw)
        return file

    # Before the correction, this exact current worker request was always
    # rejected by INITIAL_NATIVE_QUEUE_BUSY.
    own = place(payload)
    assert host._settled({}) == {}
    del host._initial_review_rollback
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    host._initial_review_rollback = rollback

    own.unlink()
    for corrupted in (
        dict(payload,action_id="OTHER-ACTION"),
        dict(payload,rollback_sha="a" * 40),
        dict(payload,component_id="coordinated-release"),
        dict(payload,observation_id="incorrect"),
        dict(payload,extra_field=True),
    ):
        bad=place(corrupted)
        with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
            host._settled({})
        bad.unlink()
    bad=place(payload, wrong_name=True)
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    bad.unlink()

    own=place(payload)
    extra=place(dict(payload,observation_id="b" * 32))
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    extra.unlink()
    (staging / "unrelated.json").write_text("{}")
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    (staging / "unrelated.json").unlink()
    assert host._settled({}) == {}
    own.unlink()
    assert host._settled({}) == {}

    # Its own read-only profile lookup may be pending in the canonical queue.
    # No modifying request, second packet or ordinary installer may pass.
    host._initial_review_rollback = None
    host._native_teams_review = True
    lookup = dict(schema_version="1.0", operation="review",
                  component_id="approval-infrastructure", observation_id="a" * 32)
    own = place(lookup)
    assert host._settled({}) == {}
    host._native_teams_review = False
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    host._native_teams_review = True
    own.unlink()
    for altered in (dict(lookup,operation="execute"),
                    dict(lookup,component_id="coordinated-release"),
                    dict(lookup,extra=True),
                    dict(lookup,observation_id="invalid")):
        bad = place(altered)
        with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
            host._settled({})
        bad.unlink()
    own = place(lookup)
    extra = place(dict(lookup,observation_id="b" * 32))
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled({})
    extra.unlink()
    own.unlink()


def test_first_trust_stage_and_delivery_preflight_only_for_current_unsigned_offer(tmp_path, monkeypatch):
    """The V1 worker may inspect its own exact staging/delivery, never another plan."""
    import hashlib
    import json
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from tools import owner_objective_current_install as install

    inbox = tmp_path / "inbox"
    requests = inbox / "requests"
    requests.mkdir(parents=True)
    (inbox / "staging").mkdir()
    private = tmp_path / "private"
    private.mkdir()
    offer_path = tmp_path / "first-trust-offer.json"
    database = tmp_path / "approvals.sqlite3"
    candidate, rollback = "d" * 40, "c" * 40
    scope_digest, manifest_digest, profile_digest = "f" * 64, "e" * 64, "a" * 64
    action = "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
    schema = "initial-independent-anchor-admission-v1"
    approval_id = "planapproval-objective-" + "b" * 32
    offer_path.write_text(json.dumps(dict(
        action_id=action, scope_schema_id=schema, candidate_sha=candidate,
        reviewed_sha=candidate, rollback_sha=rollback, scope_sha256=scope_digest,
        manifest_sha256=manifest_digest)))
    (private / "review-approval-infrastructure.json").write_text(json.dumps({
        "component_id": "approval-infrastructure", "profile_sha256": profile_digest}))
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    args = dict(action_id=action, scope_schema_id=schema,
                component_id="approval-infrastructure", candidate_sha=candidate,
                rollback_sha=rollback, scope_sha256=scope_digest,
                manifest_sha256=manifest_digest, native_profile_sha256=profile_digest)
    material = dict(
        requests=[dict(capability_name="release.approval.maintenance.refresh",
                       capability_version="1.0.0", arguments=args)],
        scope=dict(plan_id="plan-" + approval_id,
                   allowed_capabilities=["release.approval.maintenance.refresh"],
                   expires_at=expiry))
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(
        SPOOL=inbox, PRIVATE=private, APPROVAL_DB=database,
        INITIAL_ANCHOR_OFFER=offer_path, INITIAL_ANCHOR_OFFER_MAX_BYTES=262144,
        INITIAL_ANCHOR_ACTION=action, INITIAL_ANCHOR_SCHEMA=schema,
        CAPABILITIES={"maintenance": "release.approval.maintenance.refresh"})
    host.candidate = host.reviewed = candidate
    host._native_teams_review = True
    snapshots = {}
    monkeypatch.setattr(install, "run", lambda *a, **kw: json.dumps(snapshots).encode())
    monkeypatch.setattr(install, "read", lambda path, *a, **kw: Path(path).read_bytes())
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT);
            CREATE TABLE plan_grants(approval_id TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT);
        """)

    def place(packet):
        raw = json.dumps(packet, sort_keys=True).encode()
        path = requests / (hashlib.sha256(raw).hexdigest() + ".json")
        path.write_bytes(raw)
        return path

    stage = dict(schema_version="1.0", operation="stage",
                 approval_id=approval_id, material=material)
    own = place(stage)
    assert host._settled({}) == {}
    assert host._initial_own_delivery_id is None
    own.unlink()
    for changed in (
        dict(stage, extra=True),
        dict(stage, material={**material, "requests": [
            {**material["requests"][0], "arguments": {**args, "scope_sha256": "0" * 64}}]}),
        dict(stage, approval_id="not-an-original-plan"),
    ):
        bad = place(changed)
        with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
            host._settled({})
        bad.unlink()

    plan_dir = private / approval_id
    plan_dir.mkdir()
    (plan_dir / "enrollment.json").write_text(json.dumps({
        "approval_id": approval_id, "material": material}))
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (approval_id, json.dumps(material)))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (approval_id, "awaiting_approval", "{}"))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (approval_id, json.dumps({"approval_id": approval_id, "scope": {
                       "allowed_capabilities": ["release.approval.maintenance.refresh"],
                       "expires_at": expiry}})))
    snapshots[approval_id] = {"status": "awaiting_step",
                              "records": {"enrollment.json": "0" * 64}}
    deliver = dict(schema_version="1.0", operation="deliver", approval_id=approval_id)
    own = place(deliver)
    assert host._settled(snapshots) == snapshots
    assert host._initial_own_delivery_id == approval_id
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO approval_decision_receipts VALUES(?)", (approval_id,))
    with pytest.raises(PermissionError, match="INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE"):
        host._settled(snapshots)
    with sqlite3.connect(database) as db:
        db.execute("DELETE FROM approval_decision_receipts")
    snapshots[approval_id]["records"]["delivery.json"] = "1" * 64
    with pytest.raises(PermissionError, match="INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE"):
        host._settled(snapshots)
    snapshots[approval_id]["records"].pop("delivery.json")
    host._native_teams_review = False
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_QUEUE_BUSY"):
        host._settled(snapshots)
    own.unlink()


def test_exact_signed_root_claim_does_not_change_original_published_scope():
    """Exclude only the independently verified, unconsumed own Root claim."""
    from tools import owner_objective_current_install as install

    own = "planapproval-objective-" + "b" * 32
    predecessor = "planapproval-objective-" + "a" * 32
    before = {"effective": {"release_id": "release-prior"},
              "retained_plans": {
                  predecessor: {"status": "verified_complete",
                                "records": {"outcome-0.json": "f" * 64}}}}
    own_record = {"status": "indeterminate", "records": {
        "enrollment.json": "1" * 64,
        "delivery-claim.json": "2" * 64,
        "delivery.json": "3" * 64,
        "verified-decision.json": "4" * 64,
        "claim-0.json": "5" * 64}}
    observed = deepcopy(before)
    observed["retained_plans"][own] = deepcopy(own_record)
    host = object.__new__(install.InitialAnchorHost)
    host._native_teams_review = True
    host._initial_lock = object()
    host._initial_review_rollback = None
    host._initial_own_delivery_id = None
    host._initial_preflight_own_id = None
    host._initial_root_claim = {"reference": {"approval_id": own},
                                "scope_sha256": "6" * 64,
                                "manifest_sha256": "7" * 64}
    host._initial_root_claim_record = deepcopy(own_record)
    assert host._native_before_own_delivery(observed) == before
    # This is the actual fixed-bootstrap mode, not the Teams review endpoint:
    # a fully verified Root claim must not require the transient review flag.
    host._native_teams_review = False
    assert host._native_before_own_delivery(observed) == before
    host._native_teams_review = True
    assert observed["retained_plans"][own] == own_record
    # The signed, immutable own plan is absent from the published BEFORE
    # image; every other retained plan remains, including any foreign drift.
    foreign = deepcopy(observed)
    foreign["retained_plans"][predecessor]["records"]["outcome-0.json"] = "8" * 64
    projected = host._native_before_own_delivery(foreign)
    assert projected["retained_plans"][predecessor] == foreign["retained_plans"][predecessor]
    assert projected != before
    for change in ("missing", "status", "new_outcome", "changed_hash", "stale_proof"):
        candidate = deepcopy(observed)
        if change == "missing":
            del candidate["retained_plans"][own]
        elif change == "status":
            candidate["retained_plans"][own]["status"] = "verified_complete"
        elif change == "new_outcome":
            candidate["retained_plans"][own]["records"]["outcome-0.json"] = "9" * 64
        elif change == "changed_hash":
            candidate["retained_plans"][own]["records"]["claim-0.json"] = "9" * 64
        elif change == "stale_proof":
            host._initial_root_claim_record = {"status": "awaiting_step"}
        with pytest.raises(PermissionError, match="INITIAL_OWN_CLAIM_CHANGED"):
            host._native_before_own_delivery(candidate)
        host._initial_root_claim_record = deepcopy(own_record)
    for attr, value in (
        ("_initial_preflight_own_id", own),
        ("_initial_own_delivery_id", own),
        ("_initial_root_claim", {"reference": {"approval_id": "not-a-plan"},
                                 "scope_sha256": "6" * 64,
                                 "manifest_sha256": "7" * 64}),
    ):
        prior = getattr(host, attr)
        setattr(host, attr, value)
        with pytest.raises(PermissionError, match="INITIAL_OWN_CLAIM_SCOPE"):
            host._native_before_own_delivery(observed)
        setattr(host, attr, prior)
    for mode in (False, True):
        host._native_teams_review = mode
        for attr, value in (
            ("_initial_lock", None),
            ("_initial_review_rollback", "c" * 40),
        ):
            prior = getattr(host, attr)
            setattr(host, attr, value)
            with pytest.raises(PermissionError, match="INITIAL_OWN_DELIVERY_READ_ONLY"):
                host._native_before_own_delivery(observed)
            setattr(host, attr, prior)
    host._native_teams_review = False
    host._initial_root_claim = None
    host._initial_own_delivery_id = own
    with pytest.raises(PermissionError, match="INITIAL_OWN_DELIVERY_READ_ONLY"):
        host._native_before_own_delivery(observed)


def test_exact_unsigned_self_delivery_does_not_change_published_before_state():
    """Validate the live self-plan first; exclude only its frozen-scope echo."""
    from copy import deepcopy
    from tools import owner_objective_current_install as install

    own = "planapproval-objective-" + "b" * 32
    predecessor = "planapproval-objective-" + "a" * 32
    current = {"effective": {"release_id": "release-prior"},
               "retained_plans": {
                   predecessor: {"status": "verified_complete",
                                 "records": {"outcome-0.json": "f" * 64}},
                   own: {"status": "awaiting_step",
                         "records": {"enrollment.json": "e" * 64}}}}
    original = deepcopy(current)
    host = object.__new__(install.InitialAnchorHost)
    host._native_teams_review = True
    host._initial_lock = object()
    host._initial_review_rollback = None
    host._initial_own_delivery_id = None
    assert host._native_before_own_delivery(current) is current
    host._initial_own_delivery_id = own
    frozen = host._native_before_own_delivery(current)
    assert frozen == {"effective": current["effective"],
                      "retained_plans": {predecessor: current["retained_plans"][predecessor]}}
    assert current == original
    assert frozen is not current and frozen["retained_plans"] is not current["retained_plans"]
    for replacement in (
        {"status": "indeterminate", "records": {"enrollment.json": "e" * 64}},
        {"status": "verified_complete", "records": {"enrollment.json": "e" * 64}},
        {"status": "awaiting_step", "records": {"enrollment.json": "e" * 64,
                                              "delivery.json": "f" * 64}},
        {"status": "awaiting_step", "records": {"verified-decision.json": "f" * 64}},
    ):
        changed = deepcopy(current)
        changed["retained_plans"][own] = replacement
        with pytest.raises(PermissionError, match="INITIAL_OWN_UNSIGNED_SCOPE"):
            host._native_before_own_delivery(changed)
    missing = deepcopy(current)
    del missing["retained_plans"][own]
    with pytest.raises(PermissionError, match="INITIAL_OWN_UNSIGNED_SCOPE"):
        host._native_before_own_delivery(missing)
    for attr, value in (
        ("_native_teams_review", False),
        ("_initial_lock", None),
        ("_initial_review_rollback", "c" * 40),
    ):
        setattr(host, attr, value)
        with pytest.raises(PermissionError, match="INITIAL_OWN_DELIVERY_READ_ONLY"):
            host._native_before_own_delivery(current)
        setattr(host, attr, { "_native_teams_review": True,
                              "_initial_lock": object(),
                              "_initial_review_rollback": None}[attr])


def test_original_root_claim_probe_restores_only_verified_self_record(monkeypatch):
    """Regression: separate native own_plan_records must rejoin pre-scope verification."""
    import json
    from tools import owner_objective_current_install as install

    own = "planapproval-objective-" + "b" * 32
    other = "planapproval-objective-" + "a" * 32
    proof = {"status": "indeterminate", "records": {
        "enrollment.json": "1" * 64, "delivery-claim.json": "2" * 64,
        "delivery.json": "3" * 64, "verified-decision.json": "4" * 64,
        "claim-0.json": "5" * 64}}
    baseline = {other: {"status": "verified_complete",
                        "records": {"outcome-0.json": "f" * 64}}}
    observed = {"retained_plans": deepcopy(baseline),
                "own_plan_records": deepcopy(proof)}
    host = object.__new__(install.InitialAnchorHost)
    host._initial_root_claim = {"reference": {"approval_id": own},
                                "scope_sha256": "6" * 64,
                                "manifest_sha256": "7" * 64}
    host._initial_preflight_own_id = None
    host._initial_own_delivery_id = None
    host._native_teams_review = False
    host._initial_lock = object()
    host._initial_review_rollback = None
    monkeypatch.setattr(install, "run", lambda *args, **kwargs: json.dumps(observed))
    full = host.native_observation()
    assert full["retained_plans"] == {**baseline, own: proof}
    assert "own_plan_records" not in full
    projected = host._native_before_own_delivery(full)
    assert projected["retained_plans"] == baseline
    assert full["retained_plans"][own] == proof

    duplicate = deepcopy(observed)
    duplicate["retained_plans"][own] = deepcopy(proof)
    monkeypatch.setattr(install, "run", lambda *args, **kwargs: json.dumps(duplicate))
    with pytest.raises(PermissionError, match="INITIAL_SIGNED_ROOT_CLAIM_DUPLICATE"):
        host.native_observation()


def test_signed_root_claim_settled_probe_excludes_only_verified_self(tmp_path, monkeypatch):
    """The settled probe excludes the claim, but never a foreign Root plan."""
    import json
    import sqlite3
    from tools import owner_objective_current_install as install

    own = "planapproval-objective-" + "b" * 32
    claim = {"reference": {"approval_id": own}, "scope_sha256": "6" * 64,
             "manifest_sha256": "7" * 64}
    original = {"status": "indeterminate", "records": {
        "enrollment.json": "1" * 64, "delivery-claim.json": "2" * 64,
        "delivery.json": "3" * 64, "verified-decision.json": "4" * 64,
        "claim-0.json": "5" * 64}}
    (tmp_path / "requests").mkdir()
    (tmp_path / "staging").mkdir()
    database = tmp_path / "canonical.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT, material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT, state TEXT, progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT, proposal_json TEXT);
        """)
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(SPOOL=tmp_path, APPROVAL_DB=database, CAPABILITIES={})
    host._initial_own_delivery_id = None
    host._initial_preflight_own_id = None
    host._initial_root_claim = claim
    host._initial_root_claim_record = deepcopy(original)
    host._native_teams_review = False
    host._initial_lock = object()
    host._initial_review_rollback = None

    def settled_read(*args, **kwargs):
        assert args[:5] == ("/usr/bin/python3", "-I", "-B", "-c",
                            install.INITIAL_SETTLED_NATIVE_PROBE)
        assert json.loads(args[5]) == claim
        return "{}"  # Independent probe omits the separately verified self.

    monkeypatch.setattr(install, "run", settled_read)
    assert host._settled({own: deepcopy(original)}) == {}
    altered = deepcopy(original)
    altered["records"]["claim-0.json"] = "9" * 64
    # The independent settled probe intentionally excludes the original
    # self-claim. Its exact Root record is checked at the subsequent scope
    # projection, not by an earlier foreign-record comparison.
    assert host._settled({own: altered}) == {}
    with pytest.raises(PermissionError, match="INITIAL_OWN_CLAIM_CHANGED"):
        host._native_before_own_delivery({"retained_plans": {own: altered}})
    # The earlier read-only observation also accepts a previously projected
    # before-scope; exact self custody is checked by the later projection.
    assert host._settled({}) == {}
    foreign = {"status": "verified_complete", "records": {"outcome-0.json": "f" * 64}}
    with pytest.raises(PermissionError, match="INITIAL_NATIVE_CLAIM_OR_OUTCOME_CHANGED"):
        host._settled({own: deepcopy(original), "other": foreign})


@pytest.mark.parametrize("alteration,accepted", [
    ("unchanged", True),
    ("wrong_reason", False),
    ("active_phase", False),
    ("missing_failed_step", False),
    ("successful_step", False),
    ("foreign_receipt", False),
    ("mismatched_grant", False),
    ("outstanding_continuation", False),
    ("missing_root_rollback", False),
    ("conflicting_root_outcome", False),
    ("canonical_material_changed", False),
    ("future_expiry", False),
    ("wrong_root_state", False),
])
def test_initial_anchor_historical_verified_rollback_requires_matching_terminal_proof(
    tmp_path, monkeypatch, alteration, accepted,
):
    """An authenticated Root rollback is terminal, never reusable consent."""
    import json
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from pathlib import Path
    from types import SimpleNamespace
    from tools import owner_objective_current_install as install

    approval_id = "planapproval-objective-" + "a" * 32
    expiry = (datetime.now(timezone.utc) + timedelta(
        hours=1 if alteration == "future_expiry" else -1)).isoformat()
    decided_at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    scope = dict(plan_id="plan-" + approval_id,
                 expires_at=expiry,
                 allowed_capabilities=["release.approval.maintenance.refresh"])
    material = dict(scope=scope, requests=[dict(
        capability_name="release.approval.maintenance.refresh",
        arguments=dict(scope_sha256="b" * 64))])
    canonical = dict(material)
    if alteration == "canonical_material_changed":
        canonical["extra"] = "foreign"
    root = tmp_path / "root"
    directory = root / approval_id
    directory.mkdir(parents=True)
    enrollment = dict(approval_id=approval_id, material=material,
                      plan_fingerprint="c" * 64)
    (directory / "enrollment.json").write_text(json.dumps(enrollment))
    (directory / "verified-decision.json").write_text(json.dumps(dict(
        evidence_sha256="d" * 64, signed_envelope=dict(message_id="signed-1"))))
    spool = tmp_path / "spool"
    for name in ("requests", "staging"):
        (spool / name).mkdir(parents=True)
    database = tmp_path / "canonical.sqlite3"
    progress = dict(reason_code="native_verified_rolled_back", completed_steps=0,
                    current_execution_id=approval_id + "-0")
    if alteration == "wrong_reason":
        progress["reason_code"] = "native_expired_verified_not_started"
    phase = "running" if alteration == "active_phase" else "blocked"
    receipt = dict(approval_id=approval_id, decision="approve",
                   channel="microsoft_teams", approver_identity_id="owner",
                   authentication_evidence_hash="d" * 64,
                   channel_response_id="signed-1", decided_at=decided_at)
    if alteration == "foreign_receipt":
        receipt["channel"] = "chat"
    execution = approval_id + "-0"
    failed = dict(execution_id=execution, status="failed", stage="failed")
    if alteration == "successful_step":
        failed["status"] = "completed"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT);
            CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT);
            CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT);
            CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT);
            CREATE TABLE plan_grants(plan_id TEXT,approval_id TEXT,approver TEXT,
                fingerprint TEXT,scope_json TEXT,decided_at TEXT);
            CREATE TABLE approval_continuation_claims(approval_id TEXT);
            CREATE TABLE universal_plan_step_results(approval_id TEXT,execution_id TEXT,result_json TEXT);
        """)
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)",
                   (approval_id, json.dumps(canonical)))
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)",
                   (approval_id, phase, json.dumps(progress)))
        db.execute("INSERT INTO plan_proposals VALUES(?,?)",
                   (approval_id, json.dumps(dict(approval_id=approval_id, scope=scope))))
        db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)",
                   (approval_id, json.dumps(receipt)))
        db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
                   ("plan-" + approval_id,approval_id,"owner",
                    "e" * 64 if alteration == "mismatched_grant" else "c" * 64,
                    json.dumps(scope),decided_at))
        if alteration != "missing_failed_step":
            db.execute("INSERT INTO universal_plan_step_results VALUES(?,?,?)",
                       (approval_id, execution, json.dumps(failed)))
        if alteration == "outstanding_continuation":
            db.execute("INSERT INTO approval_continuation_claims VALUES(?)",
                       (approval_id,))
    names = {name: "f" * 64 for name in (
        "enrollment.json", "delivery-claim.json", "delivery.json",
        "verified-decision.json", "claim-0.json", "rolled-back-0.json")}
    if alteration == "missing_root_rollback":
        names.pop("rolled-back-0.json")
    if alteration == "conflicting_root_outcome":
        names["outcome-0.json"] = "f" * 64
    native = {approval_id: dict(status=("verified_not_started"
              if alteration == "wrong_root_state" else "verified_rolled_back"),
              records=names)}
    host = object.__new__(install.InitialAnchorHost)
    host.p = SimpleNamespace(SPOOL=spool, PRIVATE=root, APPROVAL_DB=database,
                             CAPABILITIES={"maintenance": "release.approval.maintenance.refresh"})
    host._native_teams_review = False
    monkeypatch.setattr(install, "run", lambda *args, **kwargs: json.dumps(native).encode())
    monkeypatch.setattr(install, "read", lambda path, *args, **kwargs: Path(path).read_bytes())
    if accepted:
        assert host._settled(native) == native
    else:
        with pytest.raises(PermissionError, match=
                           "INITIAL_ROLLBACK_CANONICAL_TERMINAL|INITIAL_ORIGINAL_APPROVAL_STILL_ACTIVE"):
            host._settled(native)
