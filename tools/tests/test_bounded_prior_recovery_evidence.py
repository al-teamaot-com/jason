"""Read exact already-issued evidence under one configured support objective."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

SCRIPT=Path(__file__).resolve().parents[1]/'support_repair_host_worker.py'
SPEC=importlib.util.spec_from_file_location('bounded_original_evidence',SCRIPT)
worker=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker)


class Gate:
    def path_denial_reason(self,path,policy):
        return 'not authorized' if path!='tools/support_repair_host_worker.py' else None


def inputs(tmp_path,monkeypatch):
    original='a'*64
    context={
        'evidence_starvation_recovery':{
            'previous_request_id':original,
            'corrected_source_revision':'b'*40,
            'previous_source_revision':'c'*40,
            'retry_limit':1,
            'missed_exact_reads':['tools/support_repair_host_worker.py'],
        }
    }
    request={
        'kind':'edit_plan','support_item':'SUPPORT-OPS-054',
        'title':'P0 source evidence','evidence':'e','acceptance':'a',
        'context':context,
    }
    rid=worker.request_id(request)
    request['request_id']=rid
    response={
        'kind':'edit_plan','request_id':rid,
        'support_item':'SUPPORT-OPS-054','status':'succeeded',
        'result':{
            'blocked_reason':None,'edits':[],
            'evidence_requests':[
                {'tool':'read_source','path':'tools/support_repair_host_worker.py'},
                {'tool':'read_source','path':'tools/support_repair_host_worker.py'},
                {'tool':'search_source','query':'not a file'},
            ],
        },
    }
    root=tmp_path/'reasoning'
    for name,body in (('requests',request),('responses',response)):
        directory=root/name
        directory.mkdir(parents=True,exist_ok=True)
        p=directory/(rid+'.json')
        p.write_text(json.dumps(body))
        p.chmod(0o600)
    record={
        'phase':'blocked',
        'reason':'EvidenceToolError: source evidence turn budget exhausted',
        'evidence_upgrade_recovery_request_id':rid,
        'evidence_upgrade_original_request_id':original,
        'evidence_upgrade_source_revision':'b'*40,
    }
    calls=[]
    src=b'# existing approved source\n'
    monkeypatch.setattr(worker,'run',lambda argv,**kwargs:(
        calls.append(('git',argv[1],argv[-1])) or str(len(src))
    ))
    monkeypatch.setattr(worker.subprocess,'run',lambda argv,**kwargs:(
        calls.append(('read',argv[1],argv[-1])) or
        SimpleNamespace(returncode=0,stdout=src,stderr=b'')
    ))
    return {'repo':tmp_path,'spool':tmp_path,
            'item':{'id':'SUPPORT-OPS-054','title':'P0 source evidence'},
            'record':record,'gate':Gate(),'policy':{'source_only':True}},root,request,response,calls


def test_prior_verified_exact_request_is_reused_without_new_request(tmp_path,monkeypatch):
    kw,root,request,response,calls=inputs(tmp_path,monkeypatch)
    monkeypatch.setattr(worker,'queue_reasoning',
                        lambda *a,**k:pytest.fail('duplicate reasoning request'))
    monkeypatch.setattr(worker,'commit_and_pr',
                        lambda *a,**k:pytest.fail('PR creation prohibited'))
    assert worker.bounded_review_existing_verified_evidence(**kw) is True
    assert kw['record']['phase']=='bounded_review_complete'
    row=kw['record']['bounded_review']
    assert row['status']=='previously_requested_source_evidence_verified'
    assert row['original_request_id']==request['request_id']
    assert row['current_source_count']==1
    assert len(row['read_source_receipts'])==1
    assert row['read_source_receipts'][0]['current_source_sha256']==hashlib.sha256(
        b'# existing approved source\n').hexdigest()
    assert row['new_reasoning_requests_issued']==0
    assert row['provider_writes_allowed'] is False
    assert row['source_merge_allowed'] is False
    assert calls==[
        ('git','cat-file','origin/main:tools/support_repair_host_worker.py'),
        ('read','show','origin/main:tools/support_repair_host_worker.py'),
    ]


@pytest.mark.parametrize('fault',[
    'wrong_phase','no_recovery_marker','wrong_original_id',
    'missing_request','missing_response','changed_original_request',
    'changed_response_id','wrong_response_item','failed_response',
    'edit_present','blocked_reason','changed_corrected_sha',
    'path_traversal','root_scope_denial','symbolic_response',
])
def test_prior_recovery_cannot_replay_or_expand_scope(tmp_path,monkeypatch,fault):
    kw,root,req,resp,calls=inputs(tmp_path,monkeypatch)
    original=kw['record'].copy()
    request_path=root/'requests'/(req['request_id']+'.json')
    response_path=root/'responses'/(req['request_id']+'.json')
    if fault=='wrong_phase':kw['record']['phase']='implementing'
    elif fault=='no_recovery_marker':
        kw['record'].pop('evidence_upgrade_recovery_request_id')
    elif fault=='wrong_original_id':
        kw['record']['evidence_upgrade_original_request_id']='d'*64
    elif fault=='missing_request':request_path.unlink()
    elif fault=='missing_response':response_path.unlink()
    elif fault=='changed_original_request':
        req['title']='injected';
        request_path.write_text(json.dumps(req))
    elif fault=='changed_response_id':
        resp['request_id']='d'*64;
        response_path.write_text(json.dumps(resp))
    elif fault=='wrong_response_item':
        resp['support_item']='SUPPORT-OPS-055';
        response_path.write_text(json.dumps(resp))
    elif fault=='failed_response':
        resp['status']='failed';
        response_path.write_text(json.dumps(resp))
    elif fault=='edit_present':
        resp['result']['edits']=[{'path':'tools/support_repair_host_worker.py'}]
        response_path.write_text(json.dumps(resp))
    elif fault=='blocked_reason':
        resp['result']['blocked_reason']='missing owner'
        response_path.write_text(json.dumps(resp))
    elif fault=='changed_corrected_sha':
        req['context']['evidence_starvation_recovery']['corrected_source_revision']='d'*40
        request_path.write_text(json.dumps(req))
    elif fault=='path_traversal':
        resp['result']['evidence_requests']=[{'tool':'read_source','path':'../../etc/shadow'}]
        response_path.write_text(json.dumps(resp))
    elif fault=='root_scope_denial':
        kw['gate']=SimpleNamespace(path_denial_reason=lambda *args:'deny all')
    elif fault=='symbolic_response':
        response_path.unlink()
        response_path.symlink_to(request_path)
    assert worker.bounded_review_existing_verified_evidence(**kw) is False
    assert kw['record'].get('phase')==original['phase'] if fault!='wrong_phase' else True
    assert 'bounded_review' not in kw['record']
    assert not calls
