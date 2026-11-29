"""Initial metadata-only rebind: narrow consent and interruption-safe publication."""
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_enrollment_rebind as r
from test_owner_objective_current_install import enrollment_fixture


def fixture():
    old=p.build_enrollment_plan(**enrollment_fixture())
    release=dict(old.runtime_release,candidate_image="sha256:"+"1"*64,
        scope_sha256="2"*64,manifest_sha256="3"*64,review_source_sha="4"*40)
    before=dict(Id=old.runtime_release["candidate_image"],RootFS=dict(Type="layers",Layers=["sha256:"+"0"*64]),
        Architecture="amd64",Os="linux",Config=dict(Entrypoint=["python"],User="1000:1000",Env=["APP=1"],
        Labels={"org.opencontainers.image.revision":"c"*40,"com.teamaot.jason.source_revision":"c"*40,
                "com.aot.jason.source_revision":old.runtime_release["candidate_sha"]}))
    after=deepcopy(before);after["Id"]=release["candidate_image"]
    for label in r.REVISION_LABELS:after["Config"]["Labels"][label]=release["candidate_sha"]
    proof=r.image_metadata_proof(before,after,old.runtime_release,release)
    new=r.replacement_plan(p,old,release,"5"*40,"6"*40,proof)
    plan=r.RebindPlan(old,new,"5"*40,"6"*40,dict(native={"unchanged":"fixture"},image=proof))
    return plan,before,after


def test_only_revision_metadata_and_exact_scope_can_change():
    plan,before,after=fixture()
    old,new=plan.original,plan.replacement
    assert old.files==new.files and old.activation_files==new.activation_files
    assert old.new_grants==new.new_grants and old.source_sha==new.source_sha
    assert old.refresh.evidence.get("initial_runtime_rebind") is None
    assert new.refresh.evidence["initial_runtime_rebind"]["original_scope_sha256"]==old.digest
    assert plan.scope()["application_deployment_allowed"] is False
    assert plan.scope()["grant_changes_allowed"] is False
    assert new.digest!=old.digest and plan.digest not in (old.digest,new.digest)
    proof=r.image_metadata_proof(before,after,old.runtime_release,new.runtime_release)
    assert proof["rootfs_sha256"]==p.hash_bytes(p.canonical(before["RootFS"]))
    assert set(proof["corrected_labels"])==set(r.REVISION_LABELS)


@pytest.mark.parametrize("fault",["entrypoint","user","environment","unknown_label","rootfs","platform","candidate","rollback","original_id","image_id","missing_label","label_disagrees","already_correct"])
def test_metadata_rebind_rejects_every_scope_expansion(fault):
    plan,before,after=fixture();release=deepcopy(plan.replacement.runtime_release)
    if fault=="entrypoint":after["Config"]["Entrypoint"]=["sh"]
    elif fault=="user":after["Config"]["User"]="0"
    elif fault=="environment":after["Config"]["Env"]=["APP=2"]
    elif fault=="unknown_label":after["Config"]["Labels"]["extra"]="changed"
    elif fault=="rootfs":after["RootFS"]["Layers"].append("sha256:"+"f"*64)
    elif fault=="platform":after["Architecture"]="arm64"
    elif fault=="candidate":release["candidate_sha"]="a"*40
    elif fault=="rollback":release["rollback_sha"]="a"*40
    elif fault=="original_id":release["original_container_id"]="f"*64
    elif fault=="image_id":after["Id"]="sha256:"+"f"*64
    elif fault=="missing_label":after["Config"]["Labels"].pop(r.REVISION_LABELS[1])
    elif fault=="label_disagrees":after["Config"]["Labels"][r.REVISION_LABELS[1]]="f"*40
    else:before["Config"]=deepcopy(after["Config"])
    with pytest.raises(PermissionError):r.image_metadata_proof(before,after,plan.original.runtime_release,release)


def test_initial_rebind_cannot_become_repeated_enrollment_amendment():
    plan,_,_=fixture()
    with pytest.raises(PermissionError,match="ALREADY_REBOUND"):
        r.replacement_plan(p,plan.replacement,plan.replacement.runtime_release,"5"*40,"6"*40,plan.evidence["image"])


class PublicationPort(r.RebindHost):
    """Disposable immutable ledger; the production publication algorithm is real."""
    def __init__(self,plan,monkeypatch):
        super().__init__(p,plan.source_sha,plan.reviewed_sha)
        self.plan=plan;self.records={};self.writes=[];self.fail_after=None;self.validations=0;self.drift=False
        monkeypatch.setattr(r.os.path,"lexists",lambda path:str(path).startswith(str(p.LEDGER)+"/") and path.name in self.records)
        monkeypatch.setattr(install,"read",lambda path,*a,**kw:p.canonical(self.records[path.name]))
    def original(self,digest):
        assert digest==self.plan.original.digest
        host=install.EnrollmentHost(p,self.plan.original.source_sha,self.plan.original.reviewed_sha)
        host.lock=lambda:nullcontext()
        return host,self.plan.original
    def read_json(self,name):return deepcopy(self.records[name])
    def no_fork(self,original,allowed=None):
        for name,row in self.records.items():
            if name.endswith('.intent.json') and row.get('scope',{}).get('action')==r.ACTION:
                r.need(name==allowed,"EXISTING_DECISION_USE_RECOVERY")
    def inspect(self,digest):
        self.no_fork(self.plan.original)
        return self.plan
    def validate_live(self,plan,*,superseded=None):
        assert plan==self.plan
        self.validations+=1
        r.need(not self.drift,"LIVE_SCOPE_CHANGED")
        if plan.original.digest+'.result.json' in self.records:
            assert self.records[plan.original.digest+'.result.json']==superseded
        return self.original(plan.original.digest)[0]
    def append(self,name,value):
        if name in self.records:
            r.need(self.records[name]==value,"FOREIGN_LEDGER_RECORD")
            return
        self.records[name]=deepcopy(value);self.writes.append(name)
        if self.fail_after==len(self.writes):raise InterruptedError('power loss')


def test_fresh_owner_decision_is_required_and_ledger_only(monkeypatch):
    plan,_,_=fixture();host=PublicationPort(plan,monkeypatch)
    with pytest.raises(PermissionError,match="REBIND_OWNER"):host.apply(plan,"wrong-owner")
    assert not host.records
    result=host.apply(plan,p.OWNER_OID)
    assert result["status"]==r.COMPLETE
    assert len(host.writes)==6
    assert host.records[plan.original.digest+'.result.json']["status"]==r.SUPERSEDED
    assert host.records[plan.digest+'.intent.json']["owner_oid"]==p.OWNER_OID
    assert host.writes[-2]==plan.replacement.digest+'.intent.json'
    assert host.writes.index(plan.replacement.digest+'.phase1-ready.json')<host.writes.index(plan.replacement.digest+'.intent.json')
    with pytest.raises(PermissionError,match="EXISTING_DECISION_USE_RECOVERY"):host.apply(plan,p.OWNER_OID)
    before=deepcopy(host.records)
    assert host.recover(plan.digest)==result
    assert host.records==before


@pytest.mark.parametrize("cut",range(1,7))
def test_every_publication_power_loss_recovers_without_reauthorization_or_rollback(monkeypatch,cut):
    plan,_,_=fixture();host=PublicationPort(plan,monkeypatch);host.fail_after=cut
    with pytest.raises(InterruptedError):host.apply(plan,p.OWNER_OID)
    replacement=plan.replacement.digest+'.intent.json'
    if replacement in host.records:
        assert plan.replacement.digest+'.phase1-ready.json' in host.records
        assert plan.replacement.digest+'.phase1-result.json' in host.records
        assert plan.original.digest+'.result.json' in host.records
    decision=deepcopy(host.records[plan.digest+'.intent.json'])
    host.fail_after=None
    assert host.recover(plan.digest)["status"]==r.COMPLETE
    assert host.records[plan.digest+'.intent.json']==decision
    # Exercise the original, unchanged standard enrollment reconstruction port.
    original_loader=install.EnrollmentHost(p,plan.original.source_sha,plan.original.reviewed_sha)
    assert original_loader.retained_enrollment(plan.replacement.digest)==plan.replacement


@pytest.mark.parametrize("fault",["identity","scope","source","replacement","foreign_publication"])
def test_recovery_rejects_changed_authority_or_foreign_publication(monkeypatch,fault):
    plan,_,_=fixture();host=PublicationPort(plan,monkeypatch);host.fail_after=2
    with pytest.raises(InterruptedError):host.apply(plan,p.OWNER_OID)
    row=host.records[plan.digest+'.intent.json']
    if fault=="identity":row["owner_oid"]="wrong-owner"
    elif fault=="scope":row["scope_sha256"]="0"*64
    elif fault=="source":row["scope"]["source_sha"]="0"*40
    elif fault=="replacement":row["scope"]["replacement_scope"]["runtime_release"]["candidate_sha"]="0"*40
    else:host.records[plan.replacement.digest+'.phase1-ready.json']={"foreign":True}
    host.fail_after=None;before=deepcopy(host.records)
    with pytest.raises((PermissionError,AssertionError)):host.recover(plan.digest)
    assert host.records==before


def test_recovery_before_final_intent_rechecks_live_state(monkeypatch):
    plan,_,_=fixture();host=PublicationPort(plan,monkeypatch);host.fail_after=2
    with pytest.raises(InterruptedError):host.apply(plan,p.OWNER_OID)
    host.fail_after=None;host.drift=True;before=deepcopy(host.records)
    with pytest.raises(PermissionError,match="LIVE_SCOPE_CHANGED"):host.recover(plan.digest)
    assert host.records==before and plan.replacement.digest+'.intent.json' not in host.records


def test_recovery_after_final_intent_never_undoes_authorized_activation(monkeypatch):
    plan,_,_=fixture();host=PublicationPort(plan,monkeypatch);host.fail_after=5
    with pytest.raises(InterruptedError):host.apply(plan,p.OWNER_OID)
    host.fail_after=None;host.drift=True
    assert host.recover(plan.digest)["status"]==r.COMPLETE


def test_inherited_phase1_proof_allows_new_no_effect_receipt_but_no_installed_drift(monkeypatch):
    plan,_,_=fixture();old=plan.original;host=r.RebindHost(p,plan.source_sha,plan.reviewed_sha)
    files={f.path:f.after for f in old.files}
    files.update({f.path:f.before for f in old.activation_files})
    monkeypatch.setattr(install,"read",lambda path,*a,**kw:files[path])
    monkeypatch.setattr(r.os.path,"lexists",lambda path:False)
    monkeypatch.setattr(install,"run",lambda *a,**kw:b'{}')
    actual=dict(effective={"release_id":"baseline"},peers=old.refresh.evidence['native']['peers'],staged_release='old-release',
        staged_scope='a'*64,native_intent_present=False,retained_plans={'old':{'status':'verified_not_started'}})
    expected=dict(old.refresh.evidence['unchanged_files'])
    expected[str(p.EXECUTOR_UNIT)]=p.hash_bytes(files[p.EXECUTOR_UNIT])
    port=SimpleNamespace(enrollment_marker=lambda *a:True,preserved=lambda c:(expected,old.refresh.grants),
        verify_new_grants=lambda *a,**kw:(),native_observation=lambda:deepcopy(actual),gates=lambda:None)
    assert host.inherited_live(port,old)['retained_plans']==actual['retained_plans']
    one=next(f for f in old.files if f.path not in (p.CONFIG,p.REGISTRATION))
    files[one.path]+=b'foreign'
    with pytest.raises(PermissionError,match="PHASE1_CHANGED"):host.inherited_live(port,old)


@pytest.mark.parametrize('fault',['ready','activation_started','activation_file','peer','identity'])
def test_inherited_phase1_gates_fail_closed(monkeypatch,fault):
    plan,_,_=fixture();old=plan.original;host=r.RebindHost(p,plan.source_sha,plan.reviewed_sha)
    files={f.path:f.after for f in old.files};files.update({f.path:f.before for f in old.activation_files})
    expected=dict(old.refresh.evidence['unchanged_files']);expected[str(p.EXECUTOR_UNIT)]=p.hash_bytes(files[p.EXECUTOR_UNIT])
    actual=dict(effective={"release_id":"baseline"},peers=deepcopy(old.refresh.evidence['native']['peers']),staged_release='r',staged_scope='s',native_intent_present=False,retained_plans={})
    monkeypatch.setattr(install,'read',lambda path,*a,**kw:files[path])
    monkeypatch.setattr(install,'run',lambda *a,**kw:b'{}')
    monkeypatch.setattr(r.os.path,'lexists',lambda path:fault=='activation_started' and path.name.endswith('.activation-started.json'))
    def grants(*args,**kwargs):
        if fault=='identity':raise PermissionError('changed identity or grants')
        return ()
    port=SimpleNamespace(enrollment_marker=lambda *a:fault!='ready',preserved=lambda c:(expected,old.refresh.grants),
        verify_new_grants=grants,native_observation=lambda:actual,gates=lambda:None)
    if fault=='activation_file':files[p.APPROVAL_POLICY]+=b'changed'
    if fault=='peer':actual['peers']['jason-runtime']['id']='9'*64
    with pytest.raises(PermissionError):host.inherited_live(port,old)


def test_future_fixed_anchor_finds_only_completed_replacement_predecessor(monkeypatch,tmp_path):
    plan,_,_=fixture();at='2026-11-29T00:00:00+00:00'
    monkeypatch.setattr(p,'LEDGER',tmp_path)
    records=dict(r.publication_records(p,plan,p.OWNER_OID,at))
    records[plan.original.digest+'.intent.json']=r.intent_for(p,plan.original,p.OWNER_OID,at)
    records[plan.digest+'.intent.json']=dict(scope=plan.scope(),scope_sha256=plan.digest,owner_oid=p.OWNER_OID,authenticated_at=at)
    records[plan.replacement.digest+'.result.json']=dict(scope_sha256=plan.replacement.digest,status='maintenance_enrollment_verified')
    for name,row in records.items():(tmp_path/name).write_bytes(p.canonical(row))
    monkeypatch.setattr(install,'root_dir',lambda *a:None)
    monkeypatch.setattr(install,'read',lambda path,*a,**kw:path.read_bytes())
    observed={f.path:f.after for f in plan.replacement.files if f.path in p.REFRESH_TARGETS}
    observed.update({f.path:f.after for f in plan.replacement.activation_files if f.path in p.REFRESH_TARGETS})
    host=install.RefreshHost(p,'7'*40,'8'*40)
    assert host.predecessor(observed)==plan.replacement.digest
    (tmp_path/(plan.original.digest+'.result.json')).unlink()
    with pytest.raises(FileNotFoundError):host.predecessor(observed)
