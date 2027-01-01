"""Disconnected real private-engine Unix peer/PIDFD rehearsal (CI only)."""
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path, PurePosixPath
import select
import shutil
import socket
import subprocess
import sys
import sysconfig
import tarfile
import time
from types import SimpleNamespace as NS

import pytest

from tools import owner_objective_current_install as root
from tools import partner_preprod_native_launch as pilot

REFERENCE = dict(approval_id="planapproval-"+"a"*32, plan_fingerprint="b"*64,
                 step_index=0, claim_id="c"*64, owner_evidence_sha256="d"*64)
PROGRAM = b"""
import json,sys,time
from pathlib import Path
if sys.argv[1]=="idle":
    time.sleep(60)
    raise SystemExit(0)
from partner_bao_relay import isolated_opener,ORIGIN
from connectors.core.openbao_secrets import partner_preprod_secret_resolver
from connectors.core.contracts import ConnectorContext
config=json.loads(Path('/etc/jason-owner-release/coordinated-readback/partner-validation.json').read_text())
with isolated_opener(config,80) as opener:
    resolver=partner_preprod_secret_resolver(base_url=ORIGIN,logical_name='microsoft_graph.group_read',opener=opener)
    result=resolver.resolve('microsoft_graph.group_read',ConnectorContext('fixture','fixture','aot',None,'fixture'))
    assert result=={'private_key_pem':'fixture-key','certificate_pem':'fixture-cert','certificate_thumbprint':'fixture-thumb','generation':'fixture-generation'}
print('verified',flush=True)
"""


def _python_rootfs():
    """Local runner Python + stdlib only; never pull an image or use real creds."""
    executable = Path(sys.executable).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    libdir = stdlib/"lib-dynload"
    modules = {"_socket","_struct","_json","_hashlib","_ssl","math","select",
               "binascii","_datetime","zlib","_bz2","_lzma","_sha2","_random",
               "array","_decimal","fcntl","_contextvars","_posixsubprocess"}
    binaries = [executable]+[x for x in libdir.glob("*.so") if x.name.split(".")[0] in modules]
    libs=set()
    for binary in binaries:
        out=subprocess.check_output(["/usr/bin/ldd",str(binary)],timeout=5,text=True)
        for line in out.splitlines():
            for word in line.split():
                if word.startswith("/") and Path(word).is_file():
                    libs.add(word)
    project=Path(__file__).resolve().parents[2]
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w:gz",compresslevel=1,dereference=True) as archive:
        excluded={"site-packages","__pycache__","test","tests","ensurepip","idlelib","tkinter"}
        def minimal(info):
            return None if excluded.intersection(PurePosixPath(info.name).parts) else info
        archive.add(executable,arcname="fixture-python/bin/python")
        archive.add(stdlib,arcname="fixture-python/lib/"+version,filter=minimal)
        for name in sorted(libs):
            archive.add(name,arcname=name.lstrip("/"))
            if Path(name).name.startswith("libpython"):
                archive.add(name,arcname="fixture-python/lib/"+Path(name).name)
        for source,target in (
            ("implementation/mcp_service/src/jason_mcp/partner_bao_relay.py","fixture/partner_bao_relay.py"),
            ("implementation/connectors/__init__.py","fixture/connectors/__init__.py"),
            ("implementation/connectors/core/__init__.py","fixture/connectors/core/__init__.py"),
            ("implementation/connectors/core/contracts.py","fixture/connectors/core/contracts.py"),
            ("implementation/connectors/core/openbao_secrets.py","fixture/connectors/core/openbao_secrets.py"),
            ("implementation/kernel/__init__.py","fixture/kernel/__init__.py"),
            ("implementation/kernel/execution_deadline.py","fixture/kernel/execution_deadline.py")):
            archive.add(project/source,arcname=target)
        script=tarfile.TarInfo("fixture/program.py");script.size=len(PROGRAM);script.mode=0o444
        archive.addfile(script,io.BytesIO(PROGRAM))
    return buf.getvalue()


def exercise_peer_relay(run, engine_pin):
    assert os.geteuid()==0 and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
    assert os.environ.get("JASON_DISPOSABLE_GRAPH_TEST")=="github-hosted"
    assert not run([*pilot.ENGINE_PREFIX,"ps","-aq"]).strip()
    lab=Path("/run/jason-graph-relay-fixture")
    assert not os.path.lexists(lab)
    lab.mkdir(mode=0o755)
    state=lab/"state";state.mkdir(mode=0o700);os.chown(state,1000,1000)
    projection=lab/"projection";projection.mkdir(mode=0o700);os.chown(projection,1000,1000)
    lifecycle=lab/"lifecycle";lifecycle.mkdir(mode=0o700)
    image=None
    try:
        for key,value in (("role_id",b"fixture-role"),("secret_id",b"fixture-secret")):
            source=lifecycle/key.replace("_","-");source.write_bytes(value);source.chmod(0o600)
            target=projection/key;target.write_bytes(value);target.chmod(0o600);os.chown(target,1000,1000)
        now=datetime.now(timezone.utc)
        cfg={"credential_profile":"isolated-preproduction","openbao_transport":pilot.BAO_RELAY_PROFILE,
             "start":now.isoformat(),"end":(now+timedelta(minutes=10)).isoformat()}
        config=lab/"partner-validation.json";config.write_bytes(pilot.canonical(cfg));config.chmod(0o444)
        owner=lab/"jason-owner-authorization-profile.json";owner.write_bytes(b"synthetic");owner.chmod(0o444)
        # Private isolated engine only. The tar is built locally from the
        # runner's Python and the exact source modules, no network/image pull.
        # Reproduce the actual deployed dual EXPOSE image shape. Metadata
        # only; never bind/expose 8080 on the host or contact a public IP.
        image=run([*pilot.ENGINE_PREFIX,"image","import","--change","EXPOSE 8000/tcp",
                   "--change","EXPOSE 8080/tcp","-"],_python_rootfs()).decode().strip()
        pins={"graph.microsoft.com":["1.1.1.1","8.8.8.8"],
              "login.microsoftonline.com":["1.0.0.1","9.9.9.9"]}
        mounts=[dict(source=str(config),target=pilot.POLICY_DIR+"/partner-validation.json",read_only=True),
                dict(source=str(owner),target=pilot.POLICY_DIR+"/jason-owner-authorization-profile.json",read_only=True),
                dict(source=str(state),target="/var/lib/jason",read_only=False),
                dict(source=str(projection),target=pilot.SECRET_ROOT+"/microsoft-group-read",read_only=True)]
        manifest=dict(container=pilot.CONTAINER,image=image,network=pilot.NETWORK,host_bind="172.30.81.2",
            host_port=18000,container_port=8000,engine_sha256=engine_pin,mounts=mounts,
            pilot_config_sha256=pilot.digest(pilot.canonical(cfg)),openbao_transport=pilot.BAO_RELAY_PROFILE,
            action=pilot.ACTION,scope_schema_id=pilot.SCHEMA,microsoft_ipv4=pins,
            expires_at=cfg["end"],runtime_max_seconds=600)
        plan=pilot.NativeLaunchPlan("a"*40,"a"*40,"b"*40,b"fixture-owner",b"fixture-config",
                                   pilot.canonical(manifest))
        lease=pilot.ExactDockerLease(plan,REFERENCE)
        sock=state/"partner-openbao.sock"
        host=object.__new__(pilot.RootPartnerHost)
        host.install=root
        host.verify_intent=lambda p,r: (p==plan and r==REFERENCE) or pytest.fail("foreign synthetic claim")
        events=[]
        def transport(path,method,payload,token,*,deadline):
            assert time.monotonic()<deadline
            events.append(path)
            if path==pilot.BAO_LOGIN:
                assert payload=={"role_id":"fixture-role","secret_id":"fixture-secret"} and token is None
                return 200,{"auth":{"client_token":"fixture-token"}}
            assert payload is None and token=="fixture-token"
            if path==pilot.BAO_READ:
                return 200,{"data":{"data":{"private_key_pem":"fixture-key","certificate_pem":"fixture-cert",
                    "certificate_thumbprint":"fixture-thumb","generation":"fixture-generation"}}}
            assert path==pilot.BAO_REVOKE
            return 204,None
        def start(mode):
            args=[*pilot.ENGINE_PREFIX,"create","--init","--pull=never","--name",pilot.CONTAINER,
                "--label","com.teamaot.jason.isolated-claim="+REFERENCE["claim_id"],
                "--label","com.teamaot.jason.isolated-scope="+plan.digest,"--network",pilot.NETWORK,
                "--publish","172.30.81.2:18000:8000","--user","1000:1000","--read-only","--cap-drop","ALL",
                "--security-opt","no-new-privileges","--env","PYTHONHOME=/fixture-python",
                "--env","LD_LIBRARY_PATH=/fixture-python/lib"]
            for entry in pilot.microsoft_hosts(pins):
                args.extend(["--add-host",entry])
            for mount in mounts:
                args.extend(["--mount","type=bind,src="+mount["source"]+",dst="+mount["target"]+
                             (",readonly" if mount["read_only"] else "")])
            cid=run(args+["--entrypoint","/fixture-python/bin/python",image,"-B","/fixture/program.py",mode]).decode().strip()
            assert lease._owned_id(cid,verify_binding=True)==cid
            run([*pilot.ENGINE_PREFIX,"start",cid])
            row=lease._owned_id(cid,verify_binding=True,return_row=True)
            binding={"8000/tcp":[{"HostIp":"172.30.81.2","HostPort":"18000"}]}
            assert row["State"]["Running"] is True
            assert row["Config"]["ExposedPorts"]=={"8000/tcp":{},"8080/tcp":{}}
            assert row["NetworkSettings"]["Ports"]=={**binding,"8080/tcp":None}
            assert row["HostConfig"]["PortBindings"]==binding
            assert sorted(row["HostConfig"]["ExtraHosts"])==sorted(pilot.microsoft_hosts(pins))
            assert row["Config"]["User"]=="1000:1000" and row["HostConfig"]["Init"] is True
            assert row["HostConfig"]["ReadonlyRootfs"] is True
            assert row["HostConfig"]["CapDrop"]==["ALL"]
            assert row["HostConfig"]["SecurityOpt"] in (["no-new-privileges"],["no-new-privileges:true"])
            return cid
        def wait_socket():
            deadline=time.monotonic()+20
            while not os.path.lexists(sock):
                assert time.monotonic()<deadline;time.sleep(.05)
            return time.monotonic()+60
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(pilot,"BAO_RELAY_SOCKET",sock)
            patch.setattr(pilot,"BAO_LIFECYCLE_SOURCE",lifecycle)
            patch.setattr(pilot,"GRAPH_PROJECTION",projection)
            patch.setattr(pilot,"_bao_relay_http",transport)
            try:
                cid=start("resolve")
                deadline=wait_socket()
                while not pilot._run_claim_bao_relay(host,plan,REFERENCE,lease,cid,deadline):
                    assert time.monotonic()<deadline;time.sleep(.05)
                assert run([*pilot.ENGINE_PREFIX,"wait",cid]).strip()==b"0"
                assert run([*pilot.ENGINE_PREFIX,"logs",cid]).strip()==b"verified"
                assert events==[pilot.BAO_LOGIN,pilot.BAO_READ,pilot.BAO_REVOKE] and not sock.exists()
            finally:
                assert lease.cleanup()
            before=list(events)
            try:
                cid=start("idle")
                # Same UID but a process outside the exact Docker claim.
                script=("import socket,sys,time; s=socket.socket(socket.AF_UNIX);"
                        "s.bind(sys.argv[1]);s.listen(1);print('ready',flush=True);"
                        "p,_=s.accept();time.sleep(20)")
                def as_fixture_user():
                    os.setgroups([]);os.setgid(1000);os.setuid(1000);os.umask(0o177)
                with subprocess.Popen([sys.executable,"-I","-B","-c",script,str(sock)],cwd="/",
                    env=pilot.ENGINE_ENV,stdout=subprocess.PIPE,preexec_fn=as_fixture_user) as foreign:
                    try:
                        assert select.select([foreign.stdout],[],[],5)[0] and foreign.stdout.readline().strip()==b"ready"
                        with pytest.raises(PermissionError,match="BAO_RELAY_PEER_OUTSIDE_CLAIM"):
                            pilot._run_claim_bao_relay(host,plan,REFERENCE,lease,cid,time.monotonic()+10)
                    finally:
                        foreign.kill()
                assert events==before
                # Known disposable foreign fixture socket is now stale; an
                # exact refused connect never authorizes credential transport.
                assert pilot._run_claim_bao_relay(host,plan,REFERENCE,lease,cid,time.monotonic()+10) is False
                assert events==before
            finally:
                assert lease.cleanup()
        assert not run([*pilot.ENGINE_PREFIX,"ps","-aq"]).strip()
    finally:
        if image is not None:
            run([*pilot.ENGINE_PREFIX,"image","rm",image])
        assert not any(lab in Path(row.split()[4]).parents for row in Path("/proc/self/mountinfo").read_text().splitlines())
        assert shutil.rmtree.avoids_symlink_attacks
        shutil.rmtree(lab)
