"""Dormant fixed IAM Roles Anywhere inventory worker. No live activation or user credentials."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import fcntl
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import time

from connectors.core.contracts import (
    ConnectorContext, ConnectorRequest, ConnectorResult, SecretResolver,
    bounded_transport_timeout,
)
from .credential_binding import AwsCredentialBinding
from .platform import AwsCloudRequest
from .read_inventory import read_complete_inventory
from .service_catalog import AwsService

HELPER = Path("/usr/local/bin/aws_signing_helper")
# Linux UAPI: verify actual seals even when a Python build omits symbolic names.
F_ADD_SEALS = getattr(fcntl,"F_ADD_SEALS",1033)
F_GET_SEALS = getattr(fcntl,"F_GET_SEALS",1034)
REQUIRED_SEALS = 0x000f

LOGICAL_SECRET = "aws.readonly.assume_role"
SECRET_FIELDS = frozenset({"certificate_pem", "private_key_pem", "certificate_sha256"})
INVOICE_SUMMARY = "aws.invoicing.summaries.list"
CAPABILITIES = {
    INVOICE_SUMMARY: (AwsService.INVOICING, "ListInvoiceSummaries"),
    "aws.ec2.instances.list": (AwsService.EC2, "DescribeInstances"),
    "aws.ec2.volumes.list": (AwsService.EC2, "DescribeVolumes"),
    "aws.route53.zones.list": (AwsService.ROUTE53, "ListHostedZones"),
    "aws.route53.records.list": (AwsService.ROUTE53, "ListResourceRecordSets"),
    "aws.workspaces.list": (AwsService.WORKSPACES, "DescribeWorkspaces"),
    "aws.cloudwatch.alarms.list": (AwsService.CLOUDWATCH, "DescribeAlarms"),
    "aws.backup.vaults.list": (AwsService.BACKUP, "ListBackupVaults"),
    "aws.backup.jobs.list": (AwsService.BACKUP, "ListBackupJobs"),
}
_METHODS = {
    (AwsService.INVOICING, "ListInvoiceSummaries"): "list_invoice_summaries",
    (AwsService.STS, "GetCallerIdentity"): "get_caller_identity",
    (AwsService.EC2, "DescribeInstances"): "describe_instances",
    (AwsService.EC2, "DescribeVolumes"): "describe_volumes",
    (AwsService.ROUTE53, "ListHostedZones"): "list_hosted_zones",
    (AwsService.ROUTE53, "ListResourceRecordSets"): "list_resource_record_sets",
    (AwsService.ROUTE53, "GetHostedZone"): "get_hosted_zone",
    (AwsService.WORKSPACES, "DescribeWorkspaces"): "describe_workspaces",
    (AwsService.CLOUDWATCH, "DescribeAlarms"): "describe_alarms",
    (AwsService.BACKUP, "ListBackupVaults"): "list_backup_vaults",
    (AwsService.BACKUP, "ListBackupJobs"): "list_backup_jobs",
}
_REGION = r"[a-z]{2}-[a-z]+-[0-9]+"
_SHA = r"[a-f0-9]{64}"
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


class RolesAnywhereDenied(PermissionError):
    """Fixed diagnostics only; no provider errors, credentials or URLs."""


def _need(ok, code):
    if not ok:
        raise RolesAnywhereDenied(code)


@dataclass(frozen=True, slots=True)
class WorkerReadProfile:
    enabled: bool
    binding: AwsCredentialBinding
    trust_anchor_arn: str
    profile_arn: str
    roles_region: str
    expected_session_name: str
    worker_certificate_sha256: str
    helper_sha256: str
    client_id: str
    policy_id: str
    capabilities: frozenset[str]
    allowed_regions: frozenset[str]
    allowed_hosted_zones: frozenset[str] = frozenset()
    invoice_period: tuple[int, int] | None = None

    def validate(self):
        _need(type(self.enabled) is bool and type(self.binding) is AwsCredentialBinding
              and all(type(x) is str for x in (self.trust_anchor_arn,self.profile_arn,
                  self.roles_region,self.expected_session_name,self.worker_certificate_sha256,
                  self.helper_sha256,self.client_id,self.policy_id)), "AWS_WORKER_PROFILE_INVALID")
        b = self.binding
        r = b.role
        prefix = f"arn:aws:rolesanywhere:{self.roles_region}:{b.account_id}:"
        _need(re.fullmatch(_REGION,self.roles_region)
              and re.fullmatch(re.escape(prefix)+"trust-anchor/"+_UUID,self.trust_anchor_arn)
              and re.fullmatch(re.escape(prefix)+"profile/"+_UUID,self.profile_arn)
              and r.logical_name == LOGICAL_SECRET and r.external_id_logical_name is None
              and type(r.duration_seconds) is int and r.duration_seconds == 900
              and re.fullmatch(r"[a-f0-9]{2,64}",self.expected_session_name)
              and self.expected_session_name == r.session_name_prefix
              and re.fullmatch(_SHA,self.worker_certificate_sha256)
              and re.fullmatch(_SHA,self.helper_sha256)
              and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}",self.client_id)
              and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}",self.policy_id),
              "AWS_WORKER_PROFILE_INVALID")
        _need(type(self.capabilities) is frozenset and bool(self.capabilities)
              and self.capabilities <= CAPABILITIES.keys()
              and type(self.allowed_regions) is frozenset and 0 < len(self.allowed_regions) <= 10
              and all(type(x) is str and re.fullmatch(_REGION,x) for x in self.allowed_regions)
              and b.home_region in self.allowed_regions and self.roles_region in self.allowed_regions
              and type(self.allowed_hosted_zones) is frozenset and len(self.allowed_hosted_zones) <= 100
              and all(type(x) is str and re.fullmatch(r"Z[A-Z0-9]{1,31}",x)
                      for x in self.allowed_hosted_zones)
              and (bool(self.allowed_hosted_zones) ==
                   ("aws.route53.records.list" in self.capabilities)), "AWS_WORKER_PROFILE_INVALID")
        if INVOICE_SUMMARY in self.capabilities:
            period = self.invoice_period
            _need(self.capabilities == {INVOICE_SUMMARY}
                  and self.allowed_regions == {"us-east-1"}
                  and type(period) is tuple and len(period) == 2
                  and all(type(v) is int for v in period)
                  and 1 <= period[1] <= 12 and (2025, 6) <= period <= (9999, 12),
                  "AWS_BILLING_PROFILE_INVALID")
        else:
            _need(self.invoice_period is None, "AWS_WORKER_PROFILE_INVALID")
        return self

    @property
    def operations(self):
        self.validate()
        result = {CAPABILITIES[x] for x in self.capabilities}
        if "aws.route53.records.list" in self.capabilities:
            result.add((AwsService.ROUTE53, "GetHostedZone"))
        return frozenset(result)

    @property
    def digest(self):
        self.validate()
        value = asdict(self)
        if self.invoice_period is None:  # Preserve existing inventory profile digests.
            del value["invoice_period"]
        for k in ("capabilities","allowed_regions","allowed_hosted_zones"):
            value[k] = sorted(value[k])
        return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),
                                 allow_nan=False).encode()).hexdigest()


def _worker_pem(values, expected_sha256, expected_session_name, now):
    """Exactly one reviewed certificate and its matching unencrypted private key."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    try:
        _need(isinstance(values,dict) and set(values)==SECRET_FIELDS
              and all(type(v) is str and 0 < len(v) <= 32768 for v in values.values())
              and values["certificate_sha256"]==expected_sha256,"AWS_WORKER_CERTIFICATE")
        cert_pem = values["certificate_pem"].encode("ascii")
        key_pem = values["private_key_pem"].encode("ascii")
        _need(re.fullmatch(rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\r?\n?",cert_pem)
              and re.fullmatch(rb"-----BEGIN ((?:RSA |EC )?PRIVATE KEY)-----\r?\n[A-Za-z0-9+/=\r\n]+-----END \1-----\r?\n?",key_pem),
              "AWS_WORKER_CERTIFICATE")
        cert=x509.load_pem_x509_certificate(cert_pem)
        key=serialization.load_pem_private_key(key_pem,password=None)
        pub=lambda k:k.public_bytes(serialization.Encoding.DER,
                                    serialization.PublicFormat.SubjectPublicKeyInfo)
        _need(cert.fingerprint(hashes.SHA256()).hex()==expected_sha256
              and format(cert.serial_number,"x")==expected_session_name
              and cert.not_valid_before_utc <= now
              and now + timedelta(seconds=900) < cert.not_valid_after_utc
              and pub(cert.public_key())==pub(key.public_key()),"AWS_WORKER_CERTIFICATE")
        return cert_pem,key_pem
    except Exception:
        pass
    raise RolesAnywhereDenied("AWS_WORKER_CERTIFICATE")


def _root_path(path, *, file=False):
    path=Path(path)
    _need(path.is_absolute() and path.resolve()==path,"AWS_ROOT_PATH")
    for p in (*path.parents,path):
        st=p.lstat()
        _need(st.st_uid==st.st_gid==0 and not st.st_mode&0o022
              and (stat.S_ISREG(st.st_mode) if file and p==path else stat.S_ISDIR(st.st_mode)),
              "AWS_ROOT_PATH_CUSTODY")
    return path


def _open_verified_helper(expected_sha256):
    fd=None
    try:
        path=_root_path(HELPER,file=True)
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
        st=os.fstat(fd);link=path.lstat()
        _need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0
              and st.st_nlink==1 and stat.S_IMODE(st.st_mode) == 0o755
              and (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)==
                  (link.st_dev,link.st_ino,link.st_mode,link.st_uid,link.st_gid,link.st_nlink,link.st_size,link.st_mtime_ns,link.st_ctime_ns)
              and 0<st.st_size<=128*1024*1024,"AWS_HELPER_CUSTODY")
        h=sha256(); count=0
        while True:
            block=os.read(fd,1024*1024)
            if not block:break
            count+=len(block);_need(count<=st.st_size,"AWS_HELPER_CHANGED");h.update(block)
        after=os.fstat(fd)
        _need(count==st.st_size and h.hexdigest()==expected_sha256
              and (after.st_dev,after.st_ino,after.st_mode,after.st_uid,after.st_gid,after.st_nlink,after.st_size,after.st_mtime_ns,after.st_ctime_ns)==
                  (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns),"AWS_HELPER_CHANGED")
        os.lseek(fd,0,os.SEEK_SET)
        return fd
    except Exception:
        if fd is not None:os.close(fd)
        raise RolesAnywhereDenied("AWS_HELPER_NOT_VERIFIED") from None


def _sealed_pem(data):
    _need(sys.platform == "linux","AWS_PEM_PLATFORM")
    fd=os.memfd_create("jason-aws-worker-pem",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    try:
        _need(type(data) is bytes and 0<len(data)<=32768,"AWS_PEM_BOUND")
        os.fchmod(fd,0o400)
        remaining=memoryview(data)
        while remaining:
            n=os.write(fd,remaining);_need(n>0,"AWS_PEM_WRITE");remaining=remaining[n:]
        fcntl.fcntl(fd,F_ADD_SEALS,REQUIRED_SEALS)
        _need(fcntl.fcntl(fd,F_GET_SEALS)==REQUIRED_SEALS,"AWS_PEM_SEALS")
        os.lseek(fd,0,os.SEEK_SET)
        return fd
    except Exception:
        os.close(fd)
        raise RolesAnywhereDenied("AWS_PEM_NOT_SEALED") from None


def _fixed_argv(p,helper,cert,key):
    return (f"/proc/self/fd/{helper}","credential-process",
            "--certificate",f"/proc/self/fd/{cert}",
            "--private-key",f"/proc/self/fd/{key}",
            "--trust-anchor-arn",p.trust_anchor_arn,"--profile-arn",p.profile_arn,
            "--role-arn",p.binding.role.role_arn,"--region",p.roles_region,
            "--session-duration","900")


def _collect_process(process, timeout=20):
    deadline=time.monotonic()+timeout; out=bytearray()
    try:
        while True:
            left=deadline-time.monotonic()
            _need(left>0 and select.select([process.stdout],[],[],left)[0],"AWS_HELPER_TIMEOUT")
            block=os.read(process.stdout.fileno(),4096)
            if not block:break
            out.extend(block);_need(len(out)<=65536,"AWS_HELPER_OUTPUT")
        _need(process.wait(timeout=max(0.001,deadline-time.monotonic()))==0,"AWS_HELPER_FAILED")
        return bytes(out)
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=2)


def _credential_process(p,cert,key,authority_check=None):
    files=[]
    try:
        h=_open_verified_helper(p.helper_sha256);files.append(h)
        c=_sealed_pem(cert);files.append(c)
        k=_sealed_pem(key);files.append(k)
        if authority_check is not None:authority_check()
        # Final deadline after local custody/sealing/current grant, before Popen.
        deadline=time.monotonic()+bounded_transport_timeout(20)
        with subprocess.Popen(_fixed_argv(p,h,c,k),cwd="/",
                env={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LANG":"C",
                     "AWS_EC2_METADATA_DISABLED":"true"},
                pass_fds=tuple(files),stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
            return _collect_process(proc,timeout=max(0.001,deadline-time.monotonic()))
    except Exception:
        pass
    finally:
        for fd in files:os.close(fd)
    raise RolesAnywhereDenied("AWS_CREDENTIAL_PROCESS_FAILED")


class _Session:
    __slots__=("access","secret","token","expires")
    def __init__(self,access,secret,token,expires):
        self.access=access;self.secret=secret;self.token=token;self.expires=expires
    def __repr__(self):return "<temporary AWS worker session>"


def _parse_session(raw,now):
    def unique(items):
        row={}
        for k,v in items:
            _need(k not in row,"AWS_SESSION_SHAPE");row[k]=v
        return row
    try:
        _need(type(raw) is bytes and 0<len(raw)<=65536,"AWS_SESSION_SHAPE")
        row=json.loads(raw,object_pairs_hook=unique)
        _need(type(row) is dict and set(row)=={"Version","AccessKeyId","SecretAccessKey",
              "SessionToken","Expiration"} and type(row["Version"]) is int and row["Version"]==1
              and all(type(row[k]) is str for k in ("AccessKeyId","SecretAccessKey","SessionToken","Expiration"))
              and re.fullmatch(r"ASIA[A-Z0-9]{16}",row["AccessKeyId"])
              and re.fullmatch(r"[A-Za-z0-9/+=]{40}",row["SecretAccessKey"])
              and re.fullmatch(r"[A-Za-z0-9/+=_.-]{20,16384}",row["SessionToken"]),
              "AWS_SESSION_SHAPE")
        expires=datetime.fromisoformat(row["Expiration"].replace("Z","+00:00"))
        _need(expires.tzinfo is not None and now+timedelta(seconds=30)<expires
              <=now+timedelta(seconds=930),"AWS_SESSION_EXPIRY")
        return _Session(row["AccessKeyId"],row["SecretAccessKey"],row["SessionToken"],expires)
    except Exception:
        pass
    raise RolesAnywhereDenied("AWS_SESSION_INVALID")


def _builtin_model_loader(botocore,Loader):
    origin=Path(botocore.__file__)
    _need(origin.is_absolute() and origin.name=="__init__.py" and origin.parent.name=="botocore",
          "AWS_SDK_PACKAGE")
    root=_root_path(origin.parent/"data")
    _need(Path(Loader.BUILTIN_DATA_PATH)==root,"AWS_SDK_MODEL_SEARCH")
    count=0
    def failed_walk(_error):
        raise RolesAnywhereDenied("AWS_SDK_MODEL_CUSTODY")
    for dirpath,dirs,files in os.walk(root,followlinks=False,onerror=failed_walk):
        for name in (*dirs,*files):
            p=Path(dirpath)/name;st=p.lstat();count+=1
            _need(count<=30000 and not p.is_symlink()
                  and st.st_uid==st.st_gid==0 and not st.st_mode&0o022
                  and (stat.S_ISREG(st.st_mode) if name in files else stat.S_ISDIR(st.st_mode)),
                  "AWS_SDK_MODEL_CUSTODY")
    _need(count>0,"AWS_SDK_MODEL_CUSTODY")
    loader=Loader(extra_search_paths=[str(root)],include_default_search_paths=False)
    _need(list(loader.search_paths)==[str(root)],"AWS_SDK_MODEL_SEARCH")
    return loader


def _sdk_client(session,service,region):
    spec=importlib.util.find_spec("botocore")
    _need(spec is not None and isinstance(spec.origin,str),"AWS_SDK_PACKAGE")
    discovered=Path(spec.origin)
    _need(discovered.is_absolute() and discovered.name=="__init__.py" and discovered.parent.name=="botocore",
          "AWS_SDK_PACKAGE")
    origin=_root_path(discovered,file=True)
    import botocore.session
    from botocore.config import Config
    from botocore.loaders import Loader
    _need(Path(botocore.__file__)==origin,"AWS_SDK_PACKAGE")
    endpoint=("https://route53.amazonaws.com" if service is AwsService.ROUTE53 else
              f"https://{'monitoring' if service is AwsService.CLOUDWATCH else service.value}.{region}.amazonaws.com")
    names=("botocore","boto3","urllib3")
    names=(*names,*(n for n in logging.Logger.manager.loggerDict
                     if n.startswith(("botocore.","boto3.","urllib3."))))
    _need(not any(logging.getLogger(n).isEnabledFor(logging.DEBUG) for n in names)
          and not any(os.environ.get(k) for k in ("AWS_DATA_PATH","AWS_PROFILE","AWS_DEFAULT_PROFILE",
              "AWS_CONFIG_FILE","AWS_SHARED_CREDENTIALS_FILE","AWS_CA_BUNDLE")),"AWS_SDK_UNSAFE_ENVIRONMENT")
    sdk=botocore.session.Session()
    sdk.register_component("data_loader",_builtin_model_loader(botocore,Loader))
    sdk.set_config_variable("config_file","/dev/null")
    sdk.set_config_variable("credentials_file","/dev/null")
    return sdk.create_client(service.value,region_name=region,endpoint_url=endpoint,verify=True,
        aws_access_key_id=session.access,aws_secret_access_key=session.secret,aws_session_token=session.token,
        config=Config(connect_timeout=5,read_timeout=10,retries={"total_max_attempts":1},
            proxies={},ignore_configured_endpoint_urls=True))


class _BoundTransport:
    def __init__(self,p,secrets,context,authority_check=None):
        self.p=p;self.secrets=secrets;self.context=context;self.session=None;self.clients={}
        self.identity_verified=False;self.authority_check=authority_check
    def _check(self):
        if self.authority_check is not None:self.authority_check()
    def read(self,service,action,region,arguments):
        op=(service,action);p=self.p
        if service is AwsService.INVOICING:
            _need("NextToken" not in arguments, "AWS_SINGLE_PAGE_REQUIRED")
        _need(op in _METHODS and (op in p.operations or op==(AwsService.STS,"GetCallerIdentity"))
              and region in p.allowed_regions
              and (op==(AwsService.STS,"GetCallerIdentity") or self.identity_verified),
              "AWS_WORKER_OPERATION")
        try:
            self._check()
            if self.session is None:
                _need(bounded_transport_timeout(45)>=45,"AWS_WORKER_DEADLINE")
                values=self.secrets.resolve(LOGICAL_SECRET,self.context)
                self._check()
                cert,key=_worker_pem(values,p.worker_certificate_sha256,p.expected_session_name,
                                     datetime.now(timezone.utc))
                _need(bounded_transport_timeout(1)>=1,"AWS_WORKER_DEADLINE")
                self._check()
                raw=(_credential_process(p,cert,key) if self.authority_check is None else
                     _credential_process(p,cert,key,self.authority_check))
                self._check()
                self.session=_parse_session(raw,datetime.now(timezone.utc))
            _need(datetime.now(timezone.utc)+timedelta(seconds=30)<self.session.expires,
                  "AWS_SESSION_EXPIRED")
            _need(bounded_transport_timeout(15)>=15,"AWS_WORKER_DEADLINE")
            name=(service,region)
            if name not in self.clients:self.clients[name]=_sdk_client(self.session,service,region)
            self._check()
            _need(bounded_transport_timeout(15)>=15 and
                  datetime.now(timezone.utc)+timedelta(seconds=30)<self.session.expires,
                  "AWS_WORKER_DEADLINE")
            row=getattr(self.clients[name],_METHODS[op])(**arguments)
            self.require_current_result()
            if service is AwsService.STS:
                role=p.binding.role.role_arn.rsplit("/",1)[-1]
                expected=f"arn:aws:sts::{p.binding.account_id}:assumed-role/{role}/{p.expected_session_name}"
                _need(row.get("Account")==p.binding.account_id and row.get("Arn")==expected,
                      "AWS_EXACT_WORKER_SESSION")
                self.identity_verified=True
            return row
        except Exception:
            pass
        raise RolesAnywhereDenied("AWS_WORKER_READ_FAILED")
    def require_current_result(self):
        self._check()
        _need(self.session is not None and datetime.now(timezone.utc)<self.session.expires
              and bounded_transport_timeout(0.001)>0,"AWS_WORKER_RESULT_EXPIRED")
    def close(self):
        for client in self.clients.values():
            try:client.close()
            except Exception:pass
        self.clients.clear();self.session=None;self.identity_verified=False


class WorkerAwsInventoryConnector:
    provider_name="aws"
    def __init__(self,profile,expected_profile_sha256,secrets:SecretResolver,*,authority_check=None):
        _need(type(profile) is WorkerReadProfile and profile.enabled and
              profile.digest==expected_profile_sha256,"AWS_WORKER_NOT_ADMITTED")
        self.profile=profile;self.secrets=secrets;self.capabilities=profile.capabilities
        self.expected_profile_sha256=expected_profile_sha256;self.authority_check=authority_check
    def execute(self,request:ConnectorRequest):
        p=self.profile
        _need(p.enabled and p.digest==self.expected_profile_sha256 and type(request) is ConnectorRequest,
              "AWS_WORKER_SCOPE")
        ctx=request.context;args=request.arguments
        _need(type(ctx) is ConnectorContext and ctx.capability in self.capabilities
              and ctx.mode=="observe" and ctx.organization_id=="aot" and ctx.client_id==p.client_id
              and p.policy_id in ctx.policy_ids and bool(ctx.correlation_id)
              and type(args) is dict and "region" in args,"AWS_WORKER_SCOPE")
        service,action=CAPABILITIES[ctx.capability]
        _need(args["region"] is None or type(args["region"]) is str,"AWS_WORKER_SCOPE")
        region = args["region"]
        if service is AwsService.INVOICING:
            now = datetime.now(timezone.utc)
            _need(callable(self.authority_check) and region == "us-east-1"
                  and set(args) == {"region", "year", "month"}
                  and type(args["year"]) is int and type(args["month"]) is int
                  and (args["year"], args["month"]) == p.invoice_period < (now.year, now.month),
                  "AWS_BILLING_SCOPE")
            region = None  # Global service, fixed endpoint in read_complete_inventory.
        try:
            cloud=AwsCloudRequest(service,action,p.binding.account_id,p.binding.organization_id,
                region,parameters={k:v for k,v in args.items() if k!="region"})
        except (TypeError,ValueError):cloud=None
        _need(cloud is not None,"AWS_WORKER_SCOPE")
        transport=_BoundTransport(p,self.secrets,ctx,self.authority_check)
        try:
            result=read_complete_inventory(cloud,binding=p.binding,allowed_regions=p.allowed_regions,
                allowed_operations=p.operations,allowed_hosted_zones=p.allowed_hosted_zones,transport=transport)
            transport.require_current_result()
            if service is AwsService.INVOICING:
                # Only an aggregate leaves the worker. No invoice IDs, URLs or amounts.
                year, month = p.invoice_period
                return ConnectorResult(capability=ctx.capability, provider=self.provider_name,
                    data={"year": year, "month": month, "summary_count": len(result.records)},
                    coverage_complete=True)
            return ConnectorResult(capability=ctx.capability,provider=self.provider_name,
                data={"account_id":result.account_id,"region":result.region,"pages":result.pages,
                      "selection":dict(result.selection),"records":result.records},coverage_complete=True)
        finally:transport.close()


def dormant_worker_connector(profile,*,expected_profile_sha256,secrets):
    if profile is None or type(profile) is WorkerReadProfile and profile.enabled is False:return None
    return WorkerAwsInventoryConnector(profile,expected_profile_sha256,secrets)
