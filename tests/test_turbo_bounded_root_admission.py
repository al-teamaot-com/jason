"""Pure Root-owned bounded-review admission, without receipt issuance or effects."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from copy import deepcopy

import pytest

from tools import pmv4_e_bounded_review_guard as g


def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(',',':')).encode()


def fixture():
    retirement=canonical({'state':'accepted','action':g.RETIREMENT_ACTION})
    pause=canonical({'status':'paused_by_owner',
                     'scope':{'action':'TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE'}})
    event=canonical({'action':'RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION',
                     'original_sha256':g.digest(pause),
                     'accepted_root_engineering_retirement_sha256':g.digest(retirement),
                     'engineering_services_activated':False,
                     'root_retirement_altered':False,
                     'production_release_performed':False})
    source_sha='a'*40
    scope_sha='b'*64
    proof=canonical({'schema_version':'1.0',
                     'authorization_kind':'verified_original_teams_plan',
                     'claim_consumed':True,
                     'source_sha':source_sha,
                     'scope_sha256':scope_sha,
                     'teams_claim_sha256':'c'*64,
                     'issuer_verifier_sha256':'d'*64,
                     'issued_at':datetime.now(timezone.utc).isoformat()})
    policy=canonical({
        'schema_version':'1.0','mode':'diagnosis_only',
        'allowed_support_items':['SUPPORT-OPS-054'],'max_active':1,
        'allowed_phases':['identified','diagnosing','bounded_readmission_waiting'],
        'max_scheduled_cycles':2,'source_publication_allowed':False,
        'source_merge_allowed':False,'production_release_allowed':False,
        'provider_writes_allowed':False,
    })
    worker=b'# changed, Root-installed worker bytes\n'
    units={
        g.BOUNDED_REVIEW_SERVICE:b'[Unit]\nDescription=synthetic\n',
        g.BOUNDED_REVIEW_TIMER:b'[Timer]\nOnCalendar=*:0/15\n',
    }
    receipt={
        'schema_version':'1.0','action':g.BOUNDED_REVIEW_ACTION,
        'state':'accepted','source_sha':source_sha,'scope_sha256':scope_sha,
        'retirement_sha256':g.digest(retirement),
        'historical_pause_sha256':g.digest(pause),
        'pause_retirement_record_sha256':g.digest(event),
        'teams_plan_proof_sha256':g.digest(proof),
        'root_policy_sha256':g.digest(policy),
        'worker_sha256':g.digest(worker),
        'bounded_guard_sha256':g.digest(b'fixed Root bounded guard'),
        'unit_sha256':{key:g.digest(v) for key,v in units.items()},
        'allowed_support_ids':['SUPPORT-OPS-054'],
        'required_scheduled_cycles':2,
        'teams_claim_consumed':True,
        'authorization_kind':'verified_original_teams_plan',
        'rollback_sha256':'e'*64,
        'accepted_at':datetime.now(timezone.utc).isoformat(),
        'provider_writes':False,'source_merge_allowed':False,
        'production_release_allowed':False,'legacy_timer_restoration':False,
    }
    return receipt,dict(
        retirement_raw=retirement,pause_raw=pause,
        retirement_event_raw=event,teams_proof_raw=proof,
        policy_raw=policy,installed_worker_raw=worker,unit_file_raw=units,
        bounded_guard_raw=b'fixed Root bounded guard',
    )


def test_exact_root_receipt_is_read_only_and_scope_restricted():
    receipt,kw=fixture()
    original=deepcopy(receipt),deepcopy(kw)
    out=g.verify_bounded_receipt_profile(receipt,**kw)
    assert (receipt,kw)==original
    assert out['status']=='accepted_for_exact_bounded_review'
    assert out['allowed_support_items']==['SUPPORT-OPS-054']
    assert out['cycle_limit']==2
    assert out['production_authority'] is False
    assert out['provider_writes'] is False
    assert out['owner_authority_issued'] is False


@pytest.mark.parametrize('key,bad',[
    ('schema_version','2.0'),('action','ACTIVATE-ALL'),
    ('state','staged'),('source_sha','x'*40),
    ('scope_sha256','f'*64),('retirement_sha256','f'*64),
    ('historical_pause_sha256','f'*64),
    ('pause_retirement_record_sha256','f'*64),
    ('teams_plan_proof_sha256','f'*64),('root_policy_sha256','f'*64),
    ('worker_sha256','f'*64),('teams_claim_consumed',False),
    ('authorization_kind','legacy_oauth_owner'),('required_scheduled_cycles',3),
    ('required_scheduled_cycles',True),
    ('allowed_support_ids',[]),
    ('allowed_support_ids',['SUPPORT-OPS-054','SUPPORT-OPS-055']),
    ('provider_writes',True),('source_merge_allowed',True),
    ('production_release_allowed',True),('legacy_timer_restoration',True),
    ('rollback_sha256','f'*63),
])
def test_receiver_cannot_widen_root_issued_bound_scope(key,bad):
    receipt,kw=fixture()
    receipt[key]=bad
    with pytest.raises((g.Denied,ValueError,TypeError,KeyError)):
        g.verify_bounded_receipt_profile(receipt,**kw)


@pytest.mark.parametrize('fault',[
    'root_changes','original_pause_changes','pause_event_changes',
    'owner_proof_changes','worker_changes','profile_changes',
    'timer_changes','source_unit_foreign','root_unknown','no_claim',
    'extra_proof_field','wrong_teams_scope','wrong_teams_source',
    'wrong_policy_target','wrong_policy_mode','scope_mismatch',
    'extra_root_field','invalid_owner_time',
])
def test_missing_or_forged_mutable_proof_denied(fault):
    receipt,kw=fixture()
    if fault=='root_changes':kw['retirement_raw']+=b' '
    elif fault=='original_pause_changes':kw['pause_raw']+=b' '
    elif fault=='pause_event_changes':kw['retirement_event_raw']+=b' '
    elif fault=='owner_proof_changes':kw['teams_proof_raw']+=b' '
    elif fault=='worker_changes':kw['installed_worker_raw']+=b' '
    elif fault=='profile_changes':kw['policy_raw']+=b' '
    elif fault=='timer_changes':kw['unit_file_raw'][g.BOUNDED_REVIEW_TIMER]+=b' '
    elif fault=='source_unit_foreign':kw['unit_file_raw']['foreign.timer']=b'bad'
    elif fault=='root_unknown':
        kw['retirement_raw']=canonical({'state':'untrusted','action':g.RETIREMENT_ACTION})
        receipt['retirement_sha256']=g.digest(kw['retirement_raw'])
    elif fault=='no_claim':
        proof=json.loads(kw['teams_proof_raw']);proof['claim_consumed']=False
        kw['teams_proof_raw']=canonical(proof)
        receipt['teams_plan_proof_sha256']=g.digest(kw['teams_proof_raw'])
    elif fault=='extra_proof_field':
        proof=json.loads(kw['teams_proof_raw']);proof['permission']='all'
        kw['teams_proof_raw']=canonical(proof)
        receipt['teams_plan_proof_sha256']=g.digest(kw['teams_proof_raw'])
    elif fault=='wrong_teams_scope':
        proof=json.loads(kw['teams_proof_raw']);proof['scope_sha256']='f'*64
        kw['teams_proof_raw']=canonical(proof)
        receipt['teams_plan_proof_sha256']=g.digest(kw['teams_proof_raw'])
    elif fault=='wrong_teams_source':
        proof=json.loads(kw['teams_proof_raw']);proof['source_sha']='f'*40
        kw['teams_proof_raw']=canonical(proof)
        receipt['teams_plan_proof_sha256']=g.digest(kw['teams_proof_raw'])
    elif fault=='wrong_policy_target':
        policy=json.loads(kw['policy_raw'])
        policy['allowed_support_items']=['SUPPORT-OPS-055']
        kw['policy_raw']=canonical(policy)
        receipt['root_policy_sha256']=g.digest(kw['policy_raw'])
    elif fault=='wrong_policy_mode':
        policy=json.loads(kw['policy_raw']);policy['mode']='execute'
        kw['policy_raw']=canonical(policy)
        receipt['root_policy_sha256']=g.digest(kw['policy_raw'])
    elif fault=='scope_mismatch':receipt['scope_sha256']='f'*64
    elif fault=='extra_root_field':receipt['unreviewed_capability']=True
    elif fault=='invalid_owner_time':receipt['accepted_at']='1995-01-01'
    elif fault=='guard_source_changes':kw['bounded_guard_raw']+=b' changed'
    with pytest.raises((g.Denied,ValueError,TypeError,KeyError)):
        g.verify_bounded_receipt_profile(receipt,**kw)


def test_actual_service_admission_requires_cgroup_and_inert_root_predecessor(monkeypatch):
    receipt,kw=fixture()
    previous={
        'status':'verified_system_manager',
        'engineering_retired':True,'operational_ready':True,
    }
    monkeypatch.setattr(g,'status',lambda:previous)
    monkeypatch.setattr(g,'__file__',str(g.ENTRY))
    monkeypatch.setattr(g.os,'geteuid',lambda:1000)
    monkeypatch.setattr(g,'__file__',str(g.ENTRY))
    monkeypatch.setattr(g.os,'getegid',lambda:1000)
    observed=[]
    monkeypatch.setattr(g,'root_directory',lambda p:observed.append(('root_dir',str(p))))
    image_map={
        g.BOUNDED_REVIEW_RECEIPT:canonical(receipt),
        g.RETIREMENT:kw['retirement_raw'],
        g.BOUNDED_REVIEW_ARCHIVED_PAUSE:kw['pause_raw'],
        g.BOUNDED_REVIEW_PAUSE_RECORD:kw['retirement_event_raw'],
        g.BOUNDED_REVIEW_OWNER_PROOF:kw['teams_proof_raw'],
        g.BOUNDED_REVIEW_POLICY:kw['policy_raw'],
        g.ENTRY:kw['bounded_guard_raw'],
        Path('/home/al/.local/lib/jason/support_repair_host_worker.py'):kw['installed_worker_raw'],
        **{Path('/etc/systemd/system')/name:raw for name,raw in kw['unit_file_raw'].items()},
    }
    monkeypatch.setattr(g,'read',lambda path,*args,**kwargs:image_map[path])
    monkeypatch.setattr(g.os.path,'lexists',lambda path:False)
    # Simulate the systemd InaccessiblePaths mount, not the privileged host view.
    monkeypatch.setattr(g.os,'access',lambda path,mode:False)
    original=Path.read_text
    monkeypatch.setattr(Path,'read_text',lambda p,*args,**kwargs:(
        '0::/system.slice/jason-bounded-engineering-review.service\n'
        if str(p)=='/proc/self/cgroup' else original(p,*args,**kwargs)))
    service={
        'LoadState':'loaded','FragmentPath':'/etc/systemd/system/'+g.BOUNDED_REVIEW_SERVICE,
        'ActiveState':'activating','User':'al','Group':'al',
        'NoNewPrivileges':'yes','ProtectSystem':'strict','ProtectHome':'read-only',
        'PrivateTmp':'yes','DropInPaths':'',
    }
    timer={
        'LoadState':'loaded','FragmentPath':'/etc/systemd/system/'+g.BOUNDED_REVIEW_TIMER,
        'ActiveState':'active','UnitFileState':'static','DropInPaths':'',
    }
    monkeypatch.setattr(g,'properties',lambda name,*,user:(
        service if name==g.BOUNDED_REVIEW_SERVICE else timer))
    assert g.require_bounded_review()['status']=='accepted_for_exact_bounded_review'
    assert observed
    monkeypatch.setattr(g.os,'access',lambda path,mode: path=='/run/docker.sock')
    with pytest.raises(g.Denied,match='PRODUCTION_DOCKER_SOCKET_ACCESS'):
        g.require_bounded_review()
    monkeypatch.setattr(g.os,'access',lambda path,mode:False)
    service['ActiveState']='inactive'
    with pytest.raises(g.Denied,match='SERVICE_CONTEXT'):
        g.require_bounded_review()
    service['ActiveState']='activating'
    timer['ActiveState']='inactive'
    with pytest.raises(g.Denied,match='TIMER_CONTEXT'):
        g.require_bounded_review()


def test_no_receipt_or_wrong_cgroup_may_not_authorize_bounded_service(monkeypatch):
    monkeypatch.setattr(g,'status',lambda:{
        'status':'verified_system_manager',
        'engineering_retired':True,'operational_ready':True,
    })
    monkeypatch.setattr(g.os,'geteuid',lambda:1000)
    monkeypatch.setattr(g,'__file__',str(g.ENTRY))
    monkeypatch.setattr(g.os,'getegid',lambda:1000)
    original=Path.read_text
    monkeypatch.setattr(Path,'read_text',lambda p,*args,**kwargs:(
        '0::/system.slice/jason-pmv4-engineering.service\n'
        if str(p)=='/proc/self/cgroup' else original(p,*args,**kwargs)))
    with pytest.raises(g.Denied,match='WRONG_SERVICE_CONTEXT'):
        g.require_bounded_review()
