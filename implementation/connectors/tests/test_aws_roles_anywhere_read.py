"""Synthetic dormant worker tests; no AWS, OpenBao, actual secret or helper process."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from connectors.core.contracts import ConnectorContext, ConnectorRequest
from connectors.aws.credential_binding import AwsCredentialBinding, AwsRoleBinding
from connectors.aws import roles_anywhere_read as worker

ACCOUNT="123456789012"
REGION="us-east-1"
CAP="aws.ec2.instances.list"
CLIENT="synthetic-client"
POLICY="synthetic-read"
UID="12345678-1234-1234-1234-123456789abc"


def profile(cert_sha="a"*64):
    binding=AwsCredentialBinding(ACCOUNT,None,AwsRoleBinding(
        worker.LOGICAL_SECRET,f"arn:aws:iam::{ACCOUNT}:role/JasonReadOnly",
        session_name_prefix="7b",duration_seconds=900),home_region=REGION)
    return worker.WorkerReadProfile(True,binding,
        f"arn:aws:rolesanywhere:{REGION}:{ACCOUNT}:trust-anchor/{UID}",
        f"arn:aws:rolesanywhere:{REGION}:{ACCOUNT}:profile/{UID}",REGION,
        "7b",cert_sha,"b"*64,CLIENT,POLICY,frozenset({CAP}),frozenset({REGION}))


def materials(valid_seconds=86400):
    now=datetime.now(timezone.utc)
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"synthetic-worker")])
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
          .public_key(key.public_key()).serial_number(123)
          .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(seconds=valid_seconds))
          .sign(key,hashes.SHA256()))
    return {"certificate_pem":cert.public_bytes(serialization.Encoding.PEM).decode(),
            "private_key_pem":key.private_bytes(serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode(),
            "certificate_sha256":cert.fingerprint(hashes.SHA256()).hex()}


def response(**changes):
    row=dict(Version=1,AccessKeyId="ASIA"+"A"*16,SecretAccessKey="a"*40,
             SessionToken="synthetic-temporary-session-token",
             Expiration=(datetime.now(timezone.utc)+timedelta(seconds=900)).isoformat())
    row.update(changes)
    return json.dumps(row).encode()


def request(**arguments):
    ctx=ConnectorContext("correlation","principal","aot",CLIENT,CAP,policy_ids=(POLICY,))
    return ConnectorRequest(ctx,{"region":REGION,**arguments})


def test_disabled_no_secret_or_sdk():
    assert worker.dormant_worker_connector(None,expected_profile_sha256=None,secrets=None) is None
    assert worker.dormant_worker_connector(replace(profile(),enabled=False),
        expected_profile_sha256=None,secrets=None) is None


@pytest.mark.parametrize("changes",[
    {"trust_anchor_arn":"arn:aws:rolesanywhere:us-east-1:999999999999:trust-anchor/"+UID},
    {"profile_arn":"arn:aws:rolesanywhere:us-west-2:"+ACCOUNT+":profile/"+UID},
    {"expected_session_name":"foreign"},{"helper_sha256":"bad"},
    {"capabilities":frozenset({"aws.iam.create"})},{"allowed_regions":frozenset({"us-west-2"})},
    {"allowed_hosted_zones":frozenset({"ZFOREIGN"})},
])
def test_profile_denies_changed_scope(changes):
    with pytest.raises(worker.RolesAnywhereDenied):
        _=replace(profile(),**changes).digest


def test_certificate_exact_key_and_serial():
    values=materials()
    p=profile(values["certificate_sha256"])
    cert,key=worker._worker_pem(values,p.worker_certificate_sha256,p.expected_session_name,
                                datetime.now(timezone.utc))
    assert cert.startswith(b"-----BEGIN CERTIFICATE-----")
    assert key.startswith(b"-----BEGIN PRIVATE KEY-----")
    for v,d,s in [(values,"b"*64,"7b"),(values,p.worker_certificate_sha256,"7c"),
            ({**values,"private_key_pem":materials()["private_key_pem"]},p.worker_certificate_sha256,"7b"),
            ({**values,"access_key":"bad"},p.worker_certificate_sha256,"7b")]:
        with pytest.raises(worker.RolesAnywhereDenied):
            worker._worker_pem(v,d,s,datetime.now(timezone.utc))


def test_session_exact_temporariness_and_no_raw_repr():
    now=datetime.now(timezone.utc)
    session=worker._parse_session(response(),now)
    assert "ASIA" not in repr(session) and "synthetic" not in repr(session)
    for raw in [response(Version=True),response(AccessKeyId="AKIA"+"A"*16),
                response(Expiration=(now+timedelta(hours=2)).isoformat()),
                response(Expiration=(now-timedelta(seconds=1)).isoformat()),
                response(Extra="forbidden"),b'{"Version":1,"Version":1}']:
        with pytest.raises(worker.RolesAnywhereDenied):
            worker._parse_session(raw,now)


def test_sealed_fd_actual_no_write():
    fd=worker._sealed_pem(b"synthetic")
    try:
        assert os.read(fd,9)==b"synthetic"
        assert fcntl.fcntl(fd,worker.F_GET_SEALS)==worker.REQUIRED_SEALS
        os.lseek(fd,0,os.SEEK_SET)
        child=subprocess.check_output([sys.executable,"-B","-c",
            "import os,sys; fd=int(sys.argv[1]); assert os.read(fd,9)==b'synthetic'; "
            "\ntry: os.write(fd,b'x')\nexcept OSError: pass\nelse: raise AssertionError('write allowed')",str(fd)],pass_fds=(fd,))
        assert child==b""
        with pytest.raises(OSError):os.write(fd,b"x")
    finally:os.close(fd)


def test_helper_exact_argv_sealed_fds_and_no_ambient_environment(monkeypatch):
    fd=os.open("/usr/bin/true",os.O_RDONLY|os.O_CLOEXEC)
    monkeypatch.setattr(worker,"_open_verified_helper",lambda _:fd)
    calls=[]
    class Process:
        def __enter__(self):return self
        def __exit__(self,*_):pass
    def popen(args,**kw):
        calls.append((args,kw))
        fds=kw["pass_fds"]
        assert fds[0]==fd and args[0]==f"/proc/self/fd/{fd}" and args[1]=="credential-process"
        assert args[2:6]==("--certificate",f"/proc/self/fd/{fds[1]}","--private-key",f"/proc/self/fd/{fds[2]}")
        assert "--session-duration" in args and args[-1]=="900"
        assert kw["cwd"]=="/" and kw["env"]=={"PATH":"/usr/bin:/bin","HOME":"/nonexistent",
            "LANG":"C","AWS_EC2_METADATA_DISABLED":"true"}
        assert b"synthetic cert"==os.read(fds[1],14) and b"synthetic key"==os.read(fds[2],13)
        assert fcntl.fcntl(fds[1],worker.F_GET_SEALS)==worker.REQUIRED_SEALS
        return Process()
    monkeypatch.setattr(worker.subprocess,"Popen",popen)
    monkeypatch.setattr(worker,"_collect_process",lambda p,timeout:response())
    assert worker._credential_process(profile(),b"synthetic cert",b"synthetic key")
    assert len(calls)==1
    for f in calls[0][1]["pass_fds"]:
        with pytest.raises(OSError):os.fstat(f)


def test_helper_current_authority_after_local_seal_stops_popen(monkeypatch):
    fd=os.open("/usr/bin/true",os.O_RDONLY|os.O_CLOEXEC)
    monkeypatch.setattr(worker,"_open_verified_helper",lambda _:fd)
    monkeypatch.setattr(worker.subprocess,"Popen",lambda *_a,**_k:pytest.fail("unexpected process"))
    def deny():raise PermissionError("synthetic revoked")
    with pytest.raises(worker.RolesAnywhereDenied):
        worker._credential_process(profile(),b"synthetic cert",b"synthetic key",deny)
    with pytest.raises(OSError):os.fstat(fd)


@pytest.fixture
def setup(monkeypatch):
    values=materials();p=profile(values["certificate_sha256"]);calls=[]
    controller={"deny":False,"identity":ACCOUNT,"revoke_at":None}
    def note(stage):
        calls.append(stage)
        if controller["revoke_at"]==stage:controller["deny"]=True
    class Resolver:
        def resolve(self,name,context):
            assert name==worker.LOGICAL_SECRET and context.client_id==CLIENT
            note("resolve");return values
    def helper(*args):note("helper");return response()
    class SDK:
        def get_caller_identity(self):
            note("sts");a=controller["identity"]
            return {"Account":a,"Arn":f"arn:aws:sts::{a}:assumed-role/JasonReadOnly/7b"}
        def describe_instances(self,**kwargs):
            note("read")
            return {"Reservations":[{"OwnerId":ACCOUNT,"Instances":[{"InstanceId":"i-12345678","State":{"Name":"running"}}]}]}
        def close(self):pass
    def authority():
        if controller["deny"]:raise PermissionError("synthetic revoked")
    monkeypatch.setattr(worker,"_credential_process",helper)
    monkeypatch.setattr(worker,"_sdk_client",lambda *_:SDK())
    return p,Resolver(),calls,controller,authority


def test_exact_bound_worker_reads(setup):
    p,r,calls,_,authority=setup
    got=worker.WorkerAwsInventoryConnector(p,p.digest,r,authority_check=authority).execute(request())
    assert calls==["resolve","helper","sts","read"]
    assert got.coverage_complete is True and got.data["account_id"]==ACCOUNT
    assert got.data["records"]==({"id":"i-12345678","state":"running"},)
    assert "synthetic-temporary-session-token" not in repr(got)


def test_wrong_identity_and_unapproved_scope_never_calls_provider_read(setup):
    p,r,calls,controller,authority=setup
    conn=worker.WorkerAwsInventoryConnector(p,p.digest,r,authority_check=authority)
    with pytest.raises(PermissionError):conn.execute(request(unknown="bad"))
    assert calls==[]
    controller["identity"]="999999999999"
    with pytest.raises(PermissionError):conn.execute(request())
    assert calls==["resolve","helper","sts"]


@pytest.mark.parametrize("stage,expected",[
    ("resolve",["resolve"]),("helper",["resolve","helper"]),
    ("sts",["resolve","helper","sts"]),("read",["resolve","helper","sts","read"]),
])
def test_current_authority_revoked_during_effect_discards_and_stops(setup,stage,expected):
    p,r,calls,controller,authority=setup
    controller["revoke_at"]=stage
    with pytest.raises(PermissionError):
        worker.WorkerAwsInventoryConnector(p,p.digest,r,authority_check=authority).execute(request())
    assert calls==expected


def test_helper_actual_custody_digest_denies_foreign_bytes(monkeypatch):
    path=Path("/usr/bin/true")
    if path.resolve()!=path or path.stat().st_uid!=0:pytest.skip("no root-owned fixture")
    monkeypatch.setattr(worker,"HELPER",path)
    with pytest.raises(worker.RolesAnywhereDenied):worker._open_verified_helper("a"*64)



def test_builtin_models_only_and_reject_unreadable_subtree(monkeypatch,tmp_path):
    package=tmp_path/'botocore';package.mkdir()
    root=package/'data';root.mkdir()
    class RootLoader: BUILTIN_DATA_PATH=str(root)
    monkeypatch.setattr(worker,'_root_path',lambda p,**kw:root)
    monkeypatch.setattr(worker.os,'walk',lambda *a,**kw: [(root,[],[])])
    with pytest.raises(PermissionError):worker._builtin_model_loader(SimpleNamespace(__file__=str(package/'__init__.py')),RootLoader)
    def unreadable(*args,**kw):kw['onerror'](PermissionError('synthetic secret-like path'));return []
    monkeypatch.setattr(worker.os,'walk',unreadable)
    with pytest.raises(PermissionError,match='AWS_SDK_MODEL_CUSTODY') as err:
        worker._builtin_model_loader(SimpleNamespace(__file__=str(package/'__init__.py')),RootLoader)
    assert 'synthetic secret' not in str(err.value)
    monkeypatch.setattr(worker.os,'walk',lambda *a,**kw: [(root,[],['model.json'])])
    original=Path.lstat
    monkeypatch.setattr(Path,'lstat',lambda self:SimpleNamespace(st_uid=0,st_gid=0,st_mode=0o100644) if self==root/'model.json' else original(self))
    (root/'model.json').write_text('{}')
    class Loader(RootLoader):
        def __init__(self,*,extra_search_paths,include_default_search_paths):
            assert extra_search_paths==[str(root)] and include_default_search_paths is False
            self.search_paths=extra_search_paths
    assert worker._builtin_model_loader(SimpleNamespace(__file__=str(package/'__init__.py')),Loader).search_paths==[str(root)]
    class Bad(Loader):
        def __init__(self,**kw):super().__init__(**kw);self.search_paths.append('/foreign')
    with pytest.raises(PermissionError):worker._builtin_model_loader(SimpleNamespace(__file__=str(package/'__init__.py')),Bad)


def test_final_deadline_denies_helper_popen(monkeypatch):
    fd=os.open('/usr/bin/true',os.O_RDONLY|os.O_CLOEXEC)
    monkeypatch.setattr(worker,'_open_verified_helper',lambda _:fd)
    monkeypatch.setattr(worker,'_sealed_pem',lambda _:os.dup(fd))
    monkeypatch.setattr(worker,'bounded_transport_timeout',lambda _:(_ for _ in ()).throw(PermissionError('synthetic expired')))
    monkeypatch.setattr(worker.subprocess,'Popen',lambda *a,**kw:pytest.fail('helper started after deadline'))
    with pytest.raises(worker.RolesAnywhereDenied):worker._credential_process(profile(),b'cert',b'key')


def test_session_role_binding_exact_not_prefix():
    p=profile()
    with pytest.raises(PermissionError):
        _=replace(p,expected_session_name='7b123').digest


def test_certificate_session_window_and_930s_max():
    v=materials(valid_seconds=899)
    with pytest.raises(PermissionError):worker._worker_pem(v,v['certificate_sha256'],'7b',datetime.now(timezone.utc))
    now=datetime.now(timezone.utc)
    with pytest.raises(PermissionError):worker._parse_session(response(Expiration=(now+timedelta(seconds=931)).isoformat()),now)


def test_builtin_loader_path_and_package_name_exact(monkeypatch,tmp_path):
    root=tmp_path/'botocore'/'data'
    monkeypatch.setattr(worker,'_root_path',lambda *a,**kw:root)
    class Loader:
        BUILTIN_DATA_PATH='/foreign/home/data'
    with pytest.raises(PermissionError):worker._builtin_model_loader(SimpleNamespace(__file__=str(root.parent/'__init__.py')),Loader)
    with pytest.raises(PermissionError):worker._builtin_model_loader(SimpleNamespace(__file__=str(tmp_path/'foreign'/'__init__.py')),Loader)


def test_exact_pem_envelope_rejects_trailing_text():
    v=materials()
    for name in ('certificate_pem','private_key_pem'):
        extra={**v,name:v[name]+'foreign trailing text'}
        with pytest.raises(PermissionError):worker._worker_pem(extra,v['certificate_sha256'],'7b',datetime.now(timezone.utc))


def test_sdk_client_explicit_endpoint_credentials_no_proxy_or_ambient_models(monkeypatch):
    import botocore
    from botocore.loaders import Loader
    for k in ('AWS_DATA_PATH','AWS_PROFILE','AWS_DEFAULT_PROFILE','AWS_CONFIG_FILE','AWS_SHARED_CREDENTIALS_FILE','AWS_CA_BUNDLE'):
        monkeypatch.delenv(k,raising=False)
    # No AWS requests: fake custody only (the disposable venv is user-owned),
    # use actual botocore model loading and client construction with fake credentials.
    monkeypatch.setattr(worker,'_root_path',lambda p,**kw:Path(p))
    root=Path(botocore.__file__).parent/'data'
    monkeypatch.setattr(worker,'_builtin_model_loader',lambda mod,loader:loader(extra_search_paths=[str(root)],include_default_search_paths=False))
    session=worker._parse_session(response(),datetime.now(timezone.utc))
    client=worker._sdk_client(session,worker.AwsService.EC2,REGION)
    try:
        assert client.meta.endpoint_url=='https://ec2.us-east-1.amazonaws.com'
        assert client.meta.config.proxies=={}
        assert client.meta.config.retries['total_max_attempts']==1
        assert client._request_signer._credentials.access_key==session.access
        assert client._request_signer._credentials.token==session.token
    finally:client.close()
    monkeypatch.setenv('AWS_DATA_PATH','/untrusted')
    with pytest.raises(PermissionError):worker._sdk_client(session,worker.AwsService.EC2,REGION)


@pytest.mark.parametrize('stage,expected',[('resolve',['resolve']),('sdk',['resolve','helper','sdk']),('response',['resolve','helper','sdk','sts'])])
def test_deadline_after_each_external_effect_discards_late_response(setup,monkeypatch,stage,expected):
    p,r,calls,controller,auth=setup; calls.clear(); elapsed={'expired':False}
    original_resolve=r.resolve; original_helper=worker._credential_process
    def resolve(*args):
        row=original_resolve(*args)
        if stage=='resolve':elapsed['expired']=True
        return row
    monkeypatch.setattr(r,'resolve',resolve)
    def timeout(seconds):
        if elapsed['expired']:raise PermissionError('synthetic elapsed')
        return seconds
    monkeypatch.setattr(worker,'bounded_transport_timeout',timeout)
    class Client:
        def get_caller_identity(self):
            calls.append('sts')
            if stage=='response':elapsed['expired']=True
            return {'Account':ACCOUNT,'Arn':f'arn:aws:sts::{ACCOUNT}:assumed-role/JasonReadOnly/7b'}
        def describe_instances(self):pytest.fail('provider call after expiry')
        def close(self):pass
    def sdk(*args):
        calls.append('sdk')
        if stage=='sdk':elapsed['expired']=True
        return Client()
    monkeypatch.setattr(worker,'_sdk_client',sdk)
    with pytest.raises(PermissionError):worker.WorkerAwsInventoryConnector(p,p.digest,r,authority_check=auth).execute(request())
    assert calls==expected


@pytest.mark.parametrize('mode,mutate,ok',[(0o100755,False,True),(0o100555,False,False),(0o100755,True,False)])
def test_helper_exact_mode_and_retained_metadata_synthetic(monkeypatch,tmp_path,mode,mutate,ok):
    from stat import S_IFREG
    payload=b'synthetic fixed binary identity'; target=tmp_path/'helper';target.write_bytes(payload)
    monkeypatch.setattr(worker,'HELPER',target)
    monkeypatch.setattr(worker,'_root_path',lambda p,**kw:p)
    actual=target.stat();attrs={n:getattr(actual,n) for n in ('st_dev','st_ino','st_nlink','st_size','st_mtime_ns','st_ctime_ns')}
    attrs.update(st_uid=0,st_gid=0,st_mode=mode)
    orig_lstat=Path.lstat;orig_fstat=os.fstat; snapshots=[]
    monkeypatch.setattr(Path,'lstat',lambda p:SimpleNamespace(**attrs) if p==target else orig_lstat(p))
    def fstat(fd):
        real=orig_fstat(fd)
        if (real.st_dev,real.st_ino)!=(actual.st_dev,actual.st_ino):return real
        snapshots.append(1)
        m=0o100555 if mutate and len(snapshots)>1 else mode
        return SimpleNamespace(**{**attrs,'st_mode':m})
    monkeypatch.setattr(worker.os,'fstat',fstat)
    if ok:
        fd=worker._open_verified_helper(sha256(payload).hexdigest())
        try:assert os.read(fd,len(payload))==payload
        finally:os.close(fd)
    else:
        with pytest.raises(PermissionError):worker._open_verified_helper(sha256(payload).hexdigest())


def test_final_inventory_session_expiry_discards_completed_collection(setup,monkeypatch):
    p,r,calls,controller,auth=setup
    original=worker.read_complete_inventory
    def late(*args,**kwargs):
        result=original(*args,**kwargs)
        kwargs['transport'].session.expires=datetime.now(timezone.utc)-timedelta(seconds=1)
        return result
    monkeypatch.setattr(worker,'read_complete_inventory',late)
    with pytest.raises(PermissionError):worker.WorkerAwsInventoryConnector(p,p.digest,r,authority_check=auth).execute(request())
    assert calls==['resolve','helper','sts','read']
