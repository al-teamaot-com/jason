"""Pure Root source-image/Teams-release scope. No installer or approval is issued."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import pytest
from tools import pmv4_e_engineering_manager_install as m

REPO=Path(__file__).resolve().parents[2]


def canon(x):
    return json.dumps(x,sort_keys=True,separators=(',',':')).encode()


def exact():
    base=json.loads((REPO/'config/operations/engineering-bounded-admission-v1.json').read_text())
    original_worker=b'X'*3500
    future_worker=b'Y'*5300
    guard_source=(REPO/'tools/pmv4_e_bounded_review_guard.py').read_bytes()
    unit_sources={file:(REPO/file).read_bytes() for file in m.BOUNDED_REVIEW_UNITS.values()}
    review={
        'status':'source_only_postpause_review_not_production_eligible',
        'root_engineering_retirement_preserved':True,
        'original_owner_pause_retired':True,
        'native_installation_route_available':False,
        'production_authority':False,'provider_writes':False,
    }
    inert=m.build_inert_bounded_engineering_unit_plan(
        postpause_review=review,bounded_profile=base,unit_sources=unit_sources,
        existing_units={name:None for name in m.BOUNDED_REVIEW_UNITS},
        worker_before=original_worker,worker_after=future_worker,
        bounded_guard_source=guard_source,bounded_guard_before=None)
    root_guard_sha='1'*64
    retired=canon({
        'schema_version':'1.0','action':m.RETIRE_ACTION,'state':'accepted',
        'guard_sha256':'2'*64,
    })
    pause=canon({
        'schema_version':'1.0','status':'paused_by_owner',
        'scope':{'action':'TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE'},
    })
    event=canon({
        'action':'RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION',
        'original_sha256':sha256(pause).hexdigest(),
        'accepted_root_engineering_retirement_sha256':sha256(retired).hexdigest(),
        'engineering_services_activated':False,
        'root_retirement_altered':False,'production_release_performed':False,
    })
    teams_policy=canon({
        'schema_version':'1.0','release_approval_channel':'signed_teams_owner_only',
        'production_freeze':False,
    })
    return {
        'inert_plan':inert,
        'source_sha':'a'*40,'rollback_sha':'b'*40,
        'root_retirement_raw':retired,
        'pause_escrow_raw':pause,
        'pause_retirement_raw':event,
        'signed_release_policy_raw':teams_policy,
        'observed_worker_before':original_worker,
        'observed_root_manager_guard_sha256':root_guard_sha,
    }


def test_fixed_seven_target_root_scope_with_no_production_authority():
    values=exact()
    pristine=deepcopy(values)
    row=m.build_bounded_root_transaction_scope(**values)
    assert values==pristine
    assert row['action']==m.BOUNDED_REVIEW_ACTION
    assert row['scope_schema_id']==m.BOUNDED_REVIEW_SCHEMA
    assert row['component_id']=='coordinated-release'
    assert row['capability']=='release.production.native.promote@2.0.0'
    assert row['target_support_items']==['SUPPORT-OPS-054']
    assert row['requires_original_teams_signed_claim'] is True
    assert row['requires_exact_protected_main_ci'] is True
    assert row['requires_rollback_and_native_revalidation'] is True
    assert row['root_activation_performed'] is False
    assert row['actual_scheduled_cycles_verified']==0
    assert row['restarts_existing_services'] is False
    assert row['standing_authority'] is False
    assert row['production_authority'] is False
    assert row['provider_writes'] is False
    assert row['restores_retired_engineering_units'] is False
    assert row['scope_sha256']==m.digest(m.canon({
        k:v for k,v in row.items() if k!='scope_sha256'}))
    before=row['installed_target_before']
    after=row['reviewed_target_after']
    assert set(before)==set(after)
    assert len(before)==7
    assert row['new_root_policy_directory']=={
        'path':str(m.BOUNDED_REVIEW_POLICY.parent),
        'uid':0,'gid':0,'mode':'0o755','before':'absent',
        'rollback':'remove_only_if_empty',
    }
    assert before[str(m.BOUNDED_REVIEW_GUARD)] is None
    assert before[str(m.BOUNDED_REVIEW_RECEIPT)] is None
    assert before[str(m.BOUNDED_REVIEW_PROOF)] is None
    assert before[str(m.BOUNDED_REVIEW_WORKER)]['sha256']==sha256(
        values['observed_worker_before']).hexdigest()
    assert after[str(m.BOUNDED_REVIEW_WORKER)]['sha256']==values[
        'inert_plan']['worker_after_sha256']
    assert all('jason-pmv4-engineering.timer' not in key for key in before)


@pytest.mark.parametrize('mutation',[
    'source_same','bad_source','bad_rollback','root_unsigned',
    'production_freeze','root_retirement_action','root_retirement_state',
    'pause_status','pause_action','escrow_event_action',
    'escrow_root_link','escrow_original_link','escrow_restored_old_timer',
    'escrow_changed_retirement','escrow_released_prod',
    'older_manager_guard_differs_from_immutable','worker_before_changed',
    'foreign_target','extra_target','prior_guard','bad_inert_hash',
    'extra_scope_key','no_teams_requirement','service_restart_allowed',
    'source_publication_allowed','different_cycles','different_id',
    'empty_original_worker','bool_freeze','extra_field_rehashed',
    'altered_guard_sha_rehashed','newly_allowed_merge_rehashed',
])
def test_bounded_native_root_scope_denies_unauthorized_or_stale_material(mutation):
    data=exact()
    if mutation=='source_same':data['rollback_sha']=data['source_sha']
    elif mutation=='bad_source':data['source_sha']='not a source SHA'
    elif mutation=='bad_rollback':data['rollback_sha']='not a rollback SHA'
    elif mutation in ('root_unsigned','production_freeze','bool_freeze'):
        obj=json.loads(data['signed_release_policy_raw'])
        if mutation=='root_unsigned':obj['release_approval_channel']='legacy_oauth_owner'
        elif mutation=='production_freeze':obj['production_freeze']=True
        else:obj['production_freeze']=0
        data['signed_release_policy_raw']=canon(obj)
    elif mutation in ('root_retirement_action','root_retirement_state',
                      'older_manager_guard_differs_from_immutable'):
        obj=json.loads(data['root_retirement_raw'])
        if mutation=='root_retirement_action':obj['action']='RESTORE_OLD'
        elif mutation=='root_retirement_state':obj['state']='staged'
        else:obj['guard_sha256']='invalid'
        data['root_retirement_raw']=canon(obj)
    elif mutation in ('pause_status','pause_action'):
        obj=json.loads(data['pause_escrow_raw'])
        if mutation=='pause_status':obj['status']='unpaused'
        else:obj['scope']['action']='DANGEROUS'
        data['pause_escrow_raw']=canon(obj)
    elif mutation.startswith('escrow_'):
        obj=json.loads(data['pause_retirement_raw'])
        if mutation=='escrow_event_action':obj['action']='DANGEROUS'
        elif mutation=='escrow_root_link':obj['accepted_root_engineering_retirement_sha256']='0'*64
        elif mutation=='escrow_original_link':obj['original_sha256']='0'*64
        elif mutation=='escrow_restored_old_timer':obj['engineering_services_activated']=True
        elif mutation=='escrow_changed_retirement':obj['root_retirement_altered']=True
        else:obj['production_release_performed']=True
        data['pause_retirement_raw']=canon(obj)
    elif mutation=='worker_before_changed':data['observed_worker_before']+=b' '
    elif mutation=='foreign_target':data['inert_plan']['before']['/etc/systemd/system/surprise']=None
    elif mutation=='extra_target':data['inert_plan']['after']['/tmp/unsafe']={'sha256':'a'*64,'uid':0,'gid':0}
    elif mutation=='prior_guard':data['inert_plan']['before'][str(m.BOUNDED_REVIEW_GUARD)]={
        'sha256':'a'*64,'uid':0,'gid':0}
    elif mutation=='bad_inert_hash':data['inert_plan']['scope_sha256']='f'*64
    elif mutation=='extra_scope_key':data['inert_plan']['unknown_owner_authority']=True
    elif mutation=='no_teams_requirement':data['inert_plan']['root_signed_owner_release_required']=False
    elif mutation=='service_restart_allowed':data['inert_plan']['restart_services']=True
    elif mutation=='source_publication_allowed':data['inert_plan']['source_merge_allowed']=True
    elif mutation=='different_cycles':data['inert_plan']['actual_scheduled_cycles_verified']=1
    elif mutation=='different_id':
        data['inert_plan']['allowed_support_items']=['SUPPORT-OPS-055']
    elif mutation=='empty_original_worker':data['observed_worker_before']=b''
    elif mutation in ('extra_field_rehashed','altered_guard_sha_rehashed',
                      'newly_allowed_merge_rehashed'):
        row=data['inert_plan']
        if mutation=='extra_field_rehashed':row['extra_target_authority']=True
        elif mutation=='altered_guard_sha_rehashed':
            row['separate_bounded_guard_sha256']='f'*64
        else:row['source_merge_allowed']=True
        row['scope_sha256']=m.digest(m.canon({
            k:v for k,v in row.items() if k!='scope_sha256'}))
    with pytest.raises((PermissionError,TypeError,KeyError,ValueError,AttributeError)):
        m.build_bounded_root_transaction_scope(**data)
