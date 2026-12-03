"""Native Root Teams action: exact bounded support, no source-only authority."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import owner_objective_bounded_engineering_release as native
from tools.tests.test_turbo_bounded_native_root_transaction_scope import exact as exact_scope


def sample(monkeypatch):
    monkeypatch.setattr(native.owner, 'owner_from',
                        lambda raw: SimpleNamespace(owner_oid='owner123',
                        owner_principal='person-owner123',tenant='tenant123'))
    monkeypatch.setattr(native.owner, 'document',lambda raw:{
        'production_release_contract_version':'2.0.0',
        'operations':['coordinated-release'],
        'owner_oid':'owner123',
        'owner_identity_id':'person-owner123',
        'tenant_id':'tenant123',
        'policy_digest':'a'*64,
    })
    kwargs=exact_scope()
    scope=native.manager.build_bounded_root_transaction_scope(**kwargs)
    result={
        'source_sha':kwargs['source_sha'],
        'reviewed_sha':'c'*40,
        'rollback_sha':kwargs['rollback_sha'],
        'owner_policy':b'root policy',
        'native_config':b'root config',
        'root_scope':scope,
    }
    return result


def test_native_signed_plan_pins_target_policy_and_original_owner_contract(monkeypatch):
    kwargs=sample(monkeypatch)
    prior=copy.deepcopy(kwargs)
    plan=native.build_plan(**kwargs)
    assert kwargs==prior
    assert plan.source_sha=='a'*40
    assert plan.root_scope['target_support_items']==['SUPPORT-OPS-054']
    assert len(plan.scope()['allowed_targets'])==7
    assert plan.scope()['production_authority_granted'] is False
    assert plan.scope()['original_teams_signed_plan_required'] is True
    assert plan.digest==native.digest(native.canonical(plan.scope()))
    owner_profile=native.profile(plan)
    assert owner_profile.component_id=='coordinated-release'
    assert owner_profile.maximum_lifetime_seconds==900
    assert len(owner_profile.steps)==1
    step=owner_profile.steps[0]
    assert (step['capability_name'],step['capability_version'])==native.CONTRACT
    assert (step['arguments']['action_id'],step['arguments']['scope_schema_id'])==(
        native.ACTION,native.SCHEMA)
    assert step['arguments']['scope_sha256']==plan.digest
    assert owner_profile.sha256


@pytest.mark.parametrize('fault',[
    'unknown_action','foreign_schema','wrong_component','different_source',
    'different_rollback','uncontented_hash','forged_hash_after_extra_field',
    'extra_seventh_target','removed_one_target','new_target_only_after',
    'bad_configured_item','extra_item','unverified_teams_flag','preactivated_root',
    'root_provider_write','root_scope_merge_allowed','wrong_license_oid',
    'wrong_contract','same_revision','bad_source_revision',
])
def test_edited_root_source_cannot_bypass_exact_typed_scope(monkeypatch,fault):
    kw=sample(monkeypatch)
    root=kw['root_scope']
    if fault=='unknown_action':root['action']='ACTIVATE_EVERYTHING'
    elif fault=='foreign_schema':root['scope_schema_id']='untrusted-v1'
    elif fault=='wrong_component':root['component_id']='approval-infrastructure'
    elif fault=='different_source':root['source_sha']='d'*40
    elif fault=='different_rollback':root['rollback_sha']='d'*40
    elif fault=='uncontented_hash':root['scope_sha256']='f'*64
    elif fault=='forged_hash_after_extra_field':root['unreviewed_production_authority']=True
    elif fault=='extra_seventh_target':
        root['installed_target_before']['/etc/untrusted']=None
    elif fault=='removed_one_target':
        root['installed_target_before'].pop(str(native.manager.BOUNDED_REVIEW_GUARD))
    elif fault=='new_target_only_after':
        root['reviewed_target_after']['/etc/untrusted']='danger'
    elif fault=='bad_configured_item':root['target_support_items']=['not-a-support-ID']
    elif fault=='extra_item':root['target_support_items'].append('SUPPORT-OPS-055')
    elif fault=='unverified_teams_flag':root['requires_original_teams_signed_claim']=False
    elif fault=='preactivated_root':root['root_activation_performed']=True
    elif fault=='root_provider_write':root['provider_writes']=True
    elif fault=='root_scope_merge_allowed':root['source_merge_allowed']=True
    elif fault=='wrong_license_oid':
        monkeypatch.setattr(native.owner,'document',lambda raw:{
            'production_release_contract_version':'2.0.0',
            'operations':['coordinated-release'],
            'owner_oid':'WRONG',
            'owner_identity_id':'person-owner123',
            'tenant_id':'tenant123',
            'policy_digest':'a'*64,
        })
    elif fault=='wrong_contract':monkeypatch.setattr(native.owner,'document',lambda raw:{
        'production_release_contract_version':'1.0.0',
        'operations':['coordinated-release'],
        'owner_oid':'owner123',
        'owner_identity_id':'person-owner123',
        'tenant_id':'tenant123',
        'policy_digest':'a'*64,
    })
    elif fault=='same_revision':kw['rollback_sha']=kw['source_sha']
    elif fault=='bad_source_revision':kw['source_sha']='not-a-sha'
    if fault not in ('uncontented_hash','wrong_license_oid','wrong_contract',
                     'same_revision','bad_source_revision'):
        root['scope_sha256']=native.digest(native.canonical({
            key:value for key,value in root.items() if key!='scope_sha256'
        }))
    with pytest.raises((PermissionError,KeyError,TypeError,ValueError)):
        native.build_plan(**kw)


def test_uninstalled_native_action_denies_generic_and_mismatched_pins():
    assert native.IMPLEMENTATION in native.REVIEW_SOURCES
    with pytest.raises(PermissionError):
        native.admission({'files_sha256':{}})
    from tools import owner_objective_anchor_successor as anchor
    gen={
        'schema_version':'3.0','source_sha':'a'*40,
        'generation_id':'a'*40+'-'+'c'*24,'bootstrap_sha256':'b'*64,
        'files_sha256':{name:'d'*64 for name in native.REVIEW_SOURCES},
        'admitted_actions':[
            {'action_id':'SOME-OTHER-ACTION','scope_schema_id':native.SCHEMA,
             'component_id':native.COMPONENT,
             'capability_name':native.CONTRACT[0],
             'capability_version':native.CONTRACT[1]},
        ],
    }
    with pytest.raises(PermissionError):
        native.admission(gen)
    gen['admitted_actions'][0]['action_id']=native.ACTION
    assert native.admission(gen)=={
        'action_id':native.ACTION,'scope_schema_id':native.SCHEMA,
        'capability_name':native.CONTRACT[0],
        'capability_version':native.CONTRACT[1]}
    gen['admitted_actions'][0]['component_id']='approval-infrastructure'
    with pytest.raises(PermissionError):
        native.admission(gen)


def valid_signed_images(monkeypatch):
    """Real source bytes in a fake fully pinned immutable Root release."""
    from datetime import datetime,timezone
    import hashlib
    from tools.tests.test_turbo_bounded_native_root_transaction_scope import exact as exact_inert
    inputs=exact_inert()
    source_images={name:(Path(__file__).resolve().parents[2]/name).read_bytes()
                   for name in native.BUNDLE_ASSETS+(
                   'tools/pmv4_e_bounded_review_guard.py',
                   'tools/support_repair_host_worker.py')}
    config=json.loads(source_images[native.SOURCE_PROFILE])
    inert=native.manager.build_inert_bounded_engineering_unit_plan(
        postpause_review={
            'status':'source_only_postpause_review_not_production_eligible',
            'root_engineering_retirement_preserved':True,
            'original_owner_pause_retired':True,
            'native_installation_route_available':False,
            'production_authority':False,'provider_writes':False,
        },
        bounded_profile=config,
        unit_sources={name:source_images[name]
                      for name in native.manager.BOUNDED_REVIEW_UNITS.values()},
        existing_units={name:None for name in native.manager.BOUNDED_REVIEW_UNITS},
        worker_before=inputs['observed_worker_before'],
        worker_after=source_images['tools/support_repair_host_worker.py'],
        bounded_guard_source=source_images['tools/pmv4_e_bounded_review_guard.py'],
        bounded_guard_before=None,
    )
    inputs['inert_plan']=inert
    scope=native.manager.build_bounded_root_transaction_scope(**inputs)
    monkeypatch.setattr(native.owner,'owner_from',lambda raw:SimpleNamespace(
        owner_oid='owner123',owner_principal='person-owner123',tenant='tenant123'))
    monkeypatch.setattr(native.owner,'document',lambda raw,maximum=None:json.loads(raw))
    cfg=json.dumps({
        'production_release_contract_version':'2.0.0',
        'operations':['coordinated-release'],'owner_oid':'owner123',
        'owner_identity_id':'person-owner123','tenant_id':'tenant123',
        'policy_digest':'a'*64,
    }).encode()
    plan=native.build_plan(source_sha=inputs['source_sha'],reviewed_sha='c'*40,
        rollback_sha=inputs['rollback_sha'],owner_policy=b'non-secret',
        native_config=cfg,root_scope=scope)
    ref={
        'approval_id':'planapproval-'+'a'*32,
        'plan_fingerprint':'b'*64,'step_index':0,
        'claim_id':'c'*64,'owner_evidence_sha256':'d'*64,
    }
    args=dict(signed_reference=ref,
        independently_pinned_issuer_sha='e'*64,
        current_worker=inputs['observed_worker_before'],
        source_images=source_images,
        retirement_raw=inputs['root_retirement_raw'],
        original_pause_raw=inputs['pause_escrow_raw'],
        pause_retirement_event_raw=inputs['pause_retirement_raw'],
        accepted_at=datetime.now(timezone.utc).isoformat())
    return plan,args


def test_source_images_must_match_original_root_signed_teams_receipt(monkeypatch):
    plan,args=valid_signed_images(monkeypatch)
    images=native.derive_exact_approved_images(plan,**args)
    assert len(images)==7
    proof=json.loads(images[native.manager.BOUNDED_REVIEW_PROOF][0])
    receipt=json.loads(images[native.manager.BOUNDED_REVIEW_RECEIPT][0])
    assert proof['authorization_kind']=='verified_original_teams_plan'
    assert proof['claim_consumed'] is True
    assert proof['teams_claim_sha256']==native.digest(native.canonical(
        args['signed_reference']))
    assert receipt['source_sha']==plan.source_sha
    assert receipt['retirement_sha256']==plan.root_scope['retirement_sha256']
    assert receipt['scope_sha256']==plan.digest
    assert receipt['teams_plan_proof_sha256']==native.digest(
        images[native.manager.BOUNDED_REVIEW_PROOF][0])
    assert all(receipt[flag] is False for flag in (
        'provider_writes','source_merge_allowed','production_release_allowed',
        'legacy_timer_restoration'))
    assert images[native.manager.BOUNDED_REVIEW_WORKER][1:]==(1000,1000,0o700)
    assert images[native.manager.BOUNDED_REVIEW_GUARD][1:]==(0,0,0o444)


@pytest.mark.parametrize('fault',[
    'changed_signed_owner_reference','missing_signed_owner_evidence',
    'untrusted_issuer_pin','modified_original_worker','modified_candidate_worker',
    'modified_candidate_guard','modified_unit','modified_profile','extra_source_image',
    'original_retirement_changed','original_pause_changed','historical_event_changed',
    'future_acceptance',
])
def test_signed_images_refuse_changed_teams_or_unapproved_root_sources(monkeypatch,fault):
    from datetime import datetime,timedelta,timezone
    plan,args=valid_signed_images(monkeypatch)
    if fault=='changed_signed_owner_reference':
        args['signed_reference']['claim_id']='not-content-addressed'
    elif fault=='missing_signed_owner_evidence':
        args['signed_reference'].pop('owner_evidence_sha256')
    elif fault=='untrusted_issuer_pin':
        args['independently_pinned_issuer_sha']='not-a-valid-pin'
    elif fault=='modified_original_worker':args['current_worker']+=b'extra'
    elif fault=='modified_candidate_worker':
        args['source_images']['tools/support_repair_host_worker.py']+=b'extra'
    elif fault=='modified_candidate_guard':
        args['source_images']['tools/pmv4_e_bounded_review_guard.py']+=b'extra'
    elif fault=='modified_unit':
        unit=next(iter(native.manager.BOUNDED_REVIEW_UNITS.values()))
        args['source_images'][unit]+=b'extra'
    elif fault=='modified_profile':
        record=json.loads(args['source_images'][native.SOURCE_PROFILE])
        record['allowed_support_items']=['SUPPORT-OPS-055']
        args['source_images'][native.SOURCE_PROFILE]=json.dumps(record).encode()

    elif fault=='extra_source_image':args['source_images']['/etc/foreign']=b'extra'
    elif fault=='original_retirement_changed':args['retirement_raw']+=b' '
    elif fault=='original_pause_changed':args['original_pause_raw']+=b' '
    elif fault=='historical_event_changed':args['pause_retirement_event_raw']+=b' '
    elif fault=='future_acceptance':
        args['accepted_at']=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()
    with pytest.raises((PermissionError,ValueError,TypeError,KeyError)):
        native.derive_exact_approved_images(plan,**args)


def test_signed_root_exact_before_images_roundtrip_and_no_forged_rollback(monkeypatch):
    plan,args=valid_signed_images(monkeypatch)
    images=native.derive_exact_approved_images(plan,**args)
    originals={path:None for path in images}
    originals[native.manager.BOUNDED_REVIEW_WORKER]=native.manager.image(
        args['current_worker'],1000,0o700)
    encoded=native.encode_before_images(originals)
    assert native.decode_before_images(encoded,set(images))==originals
    encoded[str(native.manager.BOUNDED_REVIEW_WORKER)]['sha256']='0'*64
    with pytest.raises(PermissionError):
        native.decode_before_images(encoded,set(images))
    encoded[str(native.manager.BOUNDED_REVIEW_WORKER)]['sha256']=native.digest(
        args['current_worker'])
    encoded['/etc/untrusted']=None
    with pytest.raises(PermissionError):
        native.decode_before_images(encoded,set(images))
