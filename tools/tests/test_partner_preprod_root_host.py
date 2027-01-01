"""Offline checks of fixed isolated partner host ports and dispatcher scope."""
from copy import deepcopy
import json
import pytest
from tools import partner_preprod_native_launch as launch
from tools import owner_objective_maintenance_anchor as anchor


def dedicated_network():
    return dict(Name=launch.NETWORK, Id="a"*64, Driver="bridge", Scope="local",
                Internal=False, Attachable=False, Ingress=False, Containers={},
                IPAM={"Config":[{"Subnet":"172.30.80.0/24","Gateway":"172.30.80.1"}]},
                Options={}, Labels={})


def test_exact_dedicated_egress_fingerprint():
    row=dedicated_network()
    evidence=launch.network_fingerprint(row)
    assert len(evidence)==64
    other=deepcopy(row)
    other["Id"]="b"*64
    assert launch.network_fingerprint(other)!=evidence


@pytest.mark.parametrize("change", [
    {"Internal":True}, {"Attachable":True}, {"Driver":"host"},
    {"Name":"jason-runtime"}, {"Containers":{"a":{"Name":"foreign"}}},
    {"IPAM":{"Config":[{"Subnet":"8.8.8.0/24"}]}},
])
def test_foreign_or_non_egress_network_denied(change):
    with pytest.raises(PermissionError):
        launch.network_fingerprint(dict(dedicated_network(),**change))


def test_reviewed_fingerprint_binds_host_material():
    review=dict(schema_version="1.0",origin=launch.PILOT_ORIGIN,
                approved_clients={"bds":"a","hrrad":"b"},
                launch={"runtime_config_sha256":"a"*64,"image":"sha256:"+"b"*64},
                network_sha256="c"*64,image_acceptance={"source_sha":"d"*40})
    observed=launch.reviewed_config_fingerprint(b"config",b"owner",review)
    review["launch"]["runtime_config_sha256"]=observed
    assert launch.reviewed_config_fingerprint(b"config",b"owner",review)==observed
    assert launch.reviewed_config_fingerprint(b"changed",b"owner",review)!=observed
    review["network_sha256"]="e"*64
    assert launch.reviewed_config_fingerprint(b"config",b"owner",review)!=observed


def test_runtime_projection_checks_the_files_runtime_consumes(monkeypatch, tmp_path):
    from pathlib import PurePosixPath
    from types import SimpleNamespace
    import stat

    checked = []
    files = []

    class SyntheticPath(PurePosixPath):
        def resolve(self, strict=False):
            return self

        def is_symlink(self):
            return False

        def lstat(self):
            if self.name in {"role-id", "secret-id", "role_id", "secret_id"}:
                files.append(self.name)
                assert self.name in {"role_id", "secret_id"}
                mode = stat.S_IFREG | 0o600
            else:
                mode = stat.S_IFDIR | 0o700
            return SimpleNamespace(st_mode=mode, st_uid=1000, st_gid=1000, st_nlink=1)

    root = SyntheticPath(str(tmp_path))
    graph = root / "projection" / "graph"
    monkeypatch.setattr(launch, "ROOT_CONFIG", root / "config")
    monkeypatch.setattr(launch, "STATE_ROOT", root / "state")
    monkeypatch.setattr(launch, "GRAPH_PROJECTION", graph)
    monkeypatch.setattr(launch, "BOUNDARY_DB", root / "state" / "authority" / "boundaries.sqlite3")

    def check_projection(path, *, lifecycle_artifacts=False):
        checked.append((path, lifecycle_artifacts))
        return {"ready": not lifecycle_artifacts}

    monkeypatch.setattr(launch, "check", check_projection)
    host = object.__new__(launch.RootPartnerHost)
    host.install = SimpleNamespace(root_dir=lambda _path: None)
    host._metadata_custody()
    assert checked == [(graph, False)]
    assert files == ["role_id", "secret_id"]


def test_route_requires_isolated_resource_and_auth_challenge(monkeypatch):
    host=object.__new__(launch.RootPartnerHost)
    env={"JASON_MCP_RESOURCE_URL":launch.PILOT_ORIGIN+"/mcp",
         "JASON_MCP_OAUTH_ISSUER_URL":launch.PILOT_ORIGIN+"/",
         "JASON_MCP_OAUTH_REQUEST_SCOPE":"https://example.test/Jason.Read"}
    row=dict(resource=env["JASON_MCP_RESOURCE_URL"],
             authorization_servers=[env["JASON_MCP_OAUTH_ISSUER_URL"]],
             scopes_supported=[env["JASON_MCP_OAUTH_REQUEST_SCOPE"]])
    marker = "a"*64
    def public(suffix):
        return (200,json.dumps(row).encode(),marker) if suffix.startswith("/.well-known") else (401,b"",marker)
    monkeypatch.setattr(host,"_public",public)
    monkeypatch.setattr(host,"_local",lambda _manifest,suffix: public(suffix))
    assert host.observe_route({"environment":env})
    # Matching metadata alone never proves the relay reached this instance.
    monkeypatch.setattr(host,"_local",lambda _manifest,suffix: (
        public(suffix)[0],public(suffix)[1],"b"*64))
    assert not host.observe_route({"environment":env})
    monkeypatch.setattr(host,"_local",lambda _manifest,suffix: public(suffix))
    monkeypatch.setattr(host,"_public",lambda suffix: public(suffix) if suffix.startswith("/.well-known")
                        else (401,b"",None))
    assert not host.observe_route({"environment":env})
    monkeypatch.setattr(host,"_public",public)
    row["resource"]="https://mcp-jason.teamaot.com/mcp"
    assert not host.observe_route({"environment":env})
    monkeypatch.setattr(host,"_public",lambda _: (503,b"",None))
    assert not host.observe_route({"environment":env})


def test_relay_readback_requires_exact_fresh_effective_upstream():
    from datetime import datetime,timezone,timedelta
    now=datetime.now(timezone.utc)
    launch_row=dict(bind_ipv4="10.1.2.3",port=18000)
    row=dict(source="aws-ssm-caddy-effective-config",command_id="10000000-0000-4000-8000-000000000001",
             status="Success",origin=launch.PILOT_ORIGIN,upstream="http://10.1.2.3:18000",
             route_count=1,effective_config_sha256="c"*64,observed_at=now.isoformat())
    launch.verify_relay_readback(row,launch_row,now)
    for change in ({"upstream":"http://10.1.2.4:18000"},{"route_count":2},
                   {"observed_at":(now-timedelta(minutes=16)).isoformat()},
                   {"status":"Failed"},{"origin":"https://mcp-jason.teamaot.com"}):
        with pytest.raises(PermissionError):
            launch.verify_relay_readback(dict(row,**change),launch_row,now)


def test_image_requires_exact_source_timeout_and_no_ambient_credential(monkeypatch):
    host=object.__new__(launch.RootPartnerHost)
    source="a"*40
    image="sha256:"+"b"*64
    acceptance=dict(source_sha=source,image=image,timeout_path="/usr/bin/timeout",timeout_sha256="c"*64)
    row={"Id":image,"Config":{"Labels":{"com.aot.jason.release_sha":source,
        "com.teamaot.jason.timeout_sha256":"c"*64},"Env":["PATH=/usr/bin"]}}
    monkeypatch.setattr(host,"_docker_rows",lambda *args:row)
    host._image({"image":image},acceptance,source)
    row["Config"]["Labels"].pop("com.teamaot.jason.timeout_sha256")
    with pytest.raises(PermissionError,match="TIMEOUT_PROVENANCE"):
        host._image({"image":image},acceptance,source)
    row["Config"]["Labels"]["com.teamaot.jason.timeout_sha256"]="c"*64
    row["Config"]["Env"].append("PROVIDER_API_KEY=synthetic")
    with pytest.raises(PermissionError,match="AMBIENT_IMAGE_CREDENTIAL"):
        host._image({"image":image},acceptance,source)


def test_typed_review_cannot_skip_independent_admission(monkeypatch):
    called=[]
    monkeypatch.setattr(anchor,"maintenance_catalogue",lambda _:{"actions":[]})
    monkeypatch.setattr(launch,"review_partner",lambda *args:called.append(args))
    with pytest.raises(PermissionError,match="ACTION_NOT_INDEPENDENTLY_ADMITTED"):
        anchor.review_action(None,{},launch.ACTION,launch.SCHEMA,"a"*40,"b"*40,"c"*40)
    assert not called
    monkeypatch.setattr(anchor,"maintenance_catalogue",lambda _:{"actions":[
        {"action_id":launch.ACTION,"scope_schema_id":launch.SCHEMA}]})
    with pytest.raises(PermissionError,match="EXACT_PUBLICATION_PAYLOAD_ONLY"):
        anchor.review_action(None,{},launch.ACTION,launch.SCHEMA,"a"*40,"b"*40,"c"*40,
                            selection_policy={"unreviewed":"payload"})
    assert not called
    anchor.review_action(None,{},launch.ACTION,launch.SCHEMA,"a"*40,"b"*40,"c"*40)
    assert called==[({},"a"*40,"b"*40,"c"*40)]


def test_absent_protected_host_material_is_not_ready(monkeypatch):
    class Absent:
        def __init__(self,pins):
            pass
        def inspect(self,*args):
            raise FileNotFoundError("synthetic isolated config absent")
    monkeypatch.setattr(launch,"RootPartnerHost",Absent)
    assert launch.exact_before_scope({},dict(source_sha="a"*40,reviewed_sha="b"*40,
                                           rollback_sha="c"*40)) is False


def _unit_host(writable=None, **changes):
    from pathlib import Path
    from types import SimpleNamespace
    host=object.__new__(launch.RootPartnerHost)
    host.p=SimpleNamespace(UNITS=("jason-owner-objective-executor.service",),
        LEDGER=Path("/etc/jason-owner-release/native-objective-current-install-ledger"))
    properties={"ReadWritePaths": writable if writable is not None else
        "/etc/jason-owner-release /run/docker.sock /var/run/docker.sock /var/lib/jason-owner-release/objectives",
        "ProtectSystem":"strict", "ProtectHome":"read-only", "NoNewPrivileges":"yes"}
    properties.update(changes)
    host.install=SimpleNamespace(systemctl=lambda *args: (properties[args[3]]+"\n").encode())
    return host


def test_fixed_executor_keeps_isolated_inputs_host_read_only():
    _unit_host()._unit()
    _unit_host("/etc/jason-owner-release")._unit()


@pytest.mark.parametrize("extra", ["/", "/opt", "/opt/jason-preprod",
    str(launch.RUNTIME_ROOT), str(launch.RUNTIME_ROOT / "runtime-state"),
    str(launch.RUNTIME_ROOT / "../isolated-auth"), "/opt/jason",
    "/opt/jason/current"])
def test_executor_denies_writable_pilot_ancestor_or_descendant(extra):
    with pytest.raises(PermissionError):
        _unit_host("/etc/jason-owner-release /run/docker.sock "+extra)._unit()


@pytest.mark.parametrize("properties", [{"ProtectSystem":"full"},
    {"ProtectHome":"no"}, {"NoNewPrivileges":"no"}])
def test_executor_keeps_existing_sandbox_protections(properties):
    with pytest.raises(PermissionError):
        _unit_host(**properties)._unit()


@pytest.mark.parametrize("paths", ["/etc/jason-owner-release /run/jason-graph-engine",
    "/etc/jason-owner-release /opt/jason-preprod/engine", "/run/docker.sock",
    "etc/jason-owner-release /run/docker.sock"])
def test_executor_requires_ledger_and_no_engine_writes(paths):
    with pytest.raises(PermissionError):
        _unit_host(paths)._unit()


def test_executor_denies_symlink_alias_to_isolated_root(monkeypatch,tmp_path):
    isolated=tmp_path/"isolated"; isolated.mkdir()
    alias=tmp_path/"alias"; alias.symlink_to(isolated,target_is_directory=True)
    monkeypatch.setattr(launch,"RUNTIME_ROOT",isolated)
    with pytest.raises(PermissionError,match="HOST_READ_ONLY"):
        _unit_host("/etc/jason-owner-release /run/docker.sock "+str(alias))._unit()


@pytest.mark.parametrize("fault,phase,code", [
    ("binding","container_binding","EXACT_CONTAINER_PUBLISHED_BINDING"),
    ("network","container_binding","EXACT_CONTAINER_NETWORK"),
    ("foreign_socket","relay_socket","FOREIGN_BAO_RELAY_SOCKET"),
    ("peer","relay_exchange","BAO_RELAY_PEER_PIDFD"),
    ("role","relay_exchange","BAO_RELAY_APPROLE_PROJECTION_CHANGED"),
    ("private_error","relay_exchange","PERMISSION_DENIED"),
])
def test_immediate_native_failure_diagnostic_before_forced_cleanup(monkeypatch, tmp_path, fault, phase, code):
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace as NS
    from threading import Event
    from pathlib import Path
    import stat
    import time
    now=datetime.now(timezone.utc)
    plan=NS(digest="a"*64,manifest={"openbao_transport":launch.BAO_RELAY_PROFILE,
        "expires_at":(now+timedelta(seconds=60)).isoformat(),"runtime_max_seconds":60})
    host=object.__new__(launch.RootPartnerHost)
    host.verify_intent=lambda *_:None
    host.observe_route=lambda *_:pytest.fail("route probe before relay completion")
    host._ids=lambda _: []
    path=tmp_path/"socket"
    path.write_bytes(b"synthetic")
    monkeypatch.setattr(launch,"BAO_RELAY_SOCKET",path)
    real_lstat=Path.lstat
    monkeypatch.setattr(Path,"lstat",lambda q:NS(st_mode=(stat.S_IFREG if fault=="foreign_socket" else stat.S_IFSOCK)|0o600,
        st_uid=1000,st_gid=1000) if q==path else real_lstat(q))
    def relay(*_):
        if fault=="private_error":
            raise PermissionError("private bearer secret synthetic-do-not-record")
        launch.need(False,"BAO_RELAY_APPROLE_PROJECTION_CHANGED" if fault=="role" else "BAO_RELAY_PEER_PIDFD")
    monkeypatch.setattr(launch,"_run_claim_bao_relay",relay)
    stopped=Event()
    calls=[]
    class Process:
        def run(self,_):
            assert stopped.wait(5)
            # This 137 is explicitly caused by our forced cleanup, not a
            # known natural application exit at the first failed gate.
            return {"process_exit_code":137,"host_expiry":False}
        def _ids(self):return ["b"*64]
        def _owned_id(self,*_,**__):
            if fault=="binding":launch.need(False,"EXACT_CONTAINER_PUBLISHED_BINDING")
            if fault=="network":launch.need(False,"EXACT_CONTAINER_NETWORK")
            return "b"*64
        def cleanup(self):
            assert host._launch_failure["phase"]==phase and host._launch_failure["code"]==code
            calls.append("cleanup");stopped.set();return True
    with pytest.raises(PermissionError):
        host.run_lease(plan,{"synthetic":"claim"},Process(),now)
    assert calls==["cleanup"]
    failure=host._launch_failure
    assert failure["phase"]==phase and failure["code"]==code
    assert type(failure["elapsed_ms"]) is int and 0<=failure["elapsed_ms"]<5000
    assert failure["process_exit_code"] is None and failure["host_expiry"] is None
    assert "synthetic-do-not-record" not in json.dumps(failure)
    records={}
    host._record=lambda p,k,v: records.setdefault(k,v)
    ref={"synthetic":"claim"}
    host.retain_terminal(plan,ref,None)
    assert records["result"]=={"scope_sha256":plan.digest,"reference":ref,
        "status":"launch_rollback_verified","observed_id":None}
    assert records["diagnostic"]=={"scope_sha256":plan.digest,"reference":ref,
        "status":"launch_failure_diagnostic","terminal_verified":True,"cleanup_error_code":None,**failure}


@pytest.mark.parametrize("code,expired,transport,wanted",[
    (1,False,True,"PROCESS_EXIT_NOT_VERIFIED"),
    (124,False,True,"RELAY_NOT_COMPLETED"),
    (0,False,False,"ROUTE_NOT_VERIFIED"),
    (None,True,False,"ROUTE_NOT_VERIFIED"),
])
def test_early_foreground_exit_diagnostic(monkeypatch,code,expired,transport,wanted):
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace as NS
    now=datetime.now(timezone.utc)
    manifest={"expires_at":(now+timedelta(seconds=60)).isoformat(),"runtime_max_seconds":60}
    if transport:manifest["openbao_transport"]=launch.BAO_RELAY_PROFILE
    plan=NS(digest="a"*64,manifest=manifest)
    host=object.__new__(launch.RootPartnerHost);host.verify_intent=lambda *_:None
    host.observe_route=lambda *_:pytest.fail("no container")
    class Process:
        def run(self,_):return {"process_exit_code":code,"host_expiry":expired}
        def _ids(self):return []
        def cleanup(self):pytest.fail("run_lease should not itself clean a natural exit")
    result=host.run_lease(plan,{},Process(),now)
    assert not result["route_verified"] and result["process_exit_code"]==code
    assert host._launch_failure["code"]==wanted and host._launch_failure["phase"]=="foreground_result"
    assert host._launch_failure["process_exit_code"]==code and host._launch_failure["host_expiry"] is expired


def test_diagnostic_write_cannot_block_verified_rollback_or_change_existing_result(tmp_path):
    from types import SimpleNamespace as NS
    host=object.__new__(launch.RootPartnerHost);host.verify_intent=lambda *_:None;host._ids=lambda _: []
    host.p=NS(LEDGER=tmp_path)
    p=NS(digest="a"*64);ref={"synthetic":"claim"};records={}
    def record(plan,part,row):
        if part=="diagnostic":raise PermissionError("simulated disk read denial")
        records[part]=row
    host._record=record
    host.retain_terminal(p,ref,None)
    assert records=={"result":{"scope_sha256":p.digest,"reference":ref,
        "status":"launch_rollback_verified","observed_id":None}}
    raw=launch.canonical(records["result"])
    host.install=NS(read=lambda *_args,**_kw:raw)
    assert host.terminal(p,ref)==(records["result"],launch.digest(raw))
    assert host._path(p,"diagnostic")==tmp_path/(p.digest+".partner-diagnostic.json")
    with pytest.raises(PermissionError):host._path(p,"../other")


def test_historical_recovery_fallback_never_invents_failure_or_process_exit():
    from types import SimpleNamespace as NS
    host=object.__new__(launch.RootPartnerHost);host.verify_intent=lambda *_:None;host._ids=lambda _: []
    records={};host._record=lambda p,k,v:records.setdefault(k,v)
    p=NS(digest="b"*64);ref={"synthetic":"historical"}
    host.retain_terminal(p,ref,None)
    assert records["diagnostic"]==dict(scope_sha256=p.digest,reference=ref,status="launch_failure_diagnostic",
        terminal_verified=True,cleanup_error_code=None,phase="recovery",code="RETAINED_FAILURE_UNKNOWN",elapsed_ms=None,process_exit_code=None,host_expiry=None)


def test_successful_terminal_does_not_add_advisory_failure_or_change_bytes():
    from types import SimpleNamespace as NS
    host=object.__new__(launch.RootPartnerHost);host.verify_intent=lambda *_:None;host._ids=lambda _: []
    records={};host._record=lambda p,k,v:records.setdefault(k,v)
    p=NS(digest="b"*64);ref={"synthetic":"success"}
    host.retain_terminal(p,ref,dict(route_verified=True,observed_id="c"*64,process_exit_code=0,host_expiry=False))
    assert records=={"result":dict(scope_sha256=p.digest,reference=ref,status="launch_verified",observed_id="c"*64)}


def test_diagnostic_unknown_args_are_never_rendered():
    from subprocess import TimeoutExpired
    assert launch._launch_error_code(PermissionError("private /credential secret"))=="PERMISSION_DENIED"
    assert launch._launch_error_code(PermissionError("BAO_RELAY_PEER_PIDFD malicious secret"))=="PERMISSION_DENIED"
    assert launch._launch_error_code(TimeoutExpired(["private-token"],1))=="TIMEOUT"
    assert launch._launch_error_code(ValueError("private payload"))=="INVALID_VALUE"
    assert launch._launch_diagnostic({"private":"data"},"rogue",elapsed_ms=99999999,
        result={"process_exit_code":"credential","host_expiry":"private","private":"secret"})=={
            "phase":"recovery","code":"RETAINED_FAILURE_UNKNOWN","elapsed_ms":3700000,
            "process_exit_code":None,"host_expiry":None}
