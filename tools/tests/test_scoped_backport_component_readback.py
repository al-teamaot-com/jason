"""Effective component state is not a waiver of native host convergence."""
from copy import deepcopy
import sys
from types import SimpleNamespace
import pytest
from tools import scoped_backport_component_readback as r


def state():
    return {"schema_version":"2.0","status":"verified_component_release",
            "host_revision":"a"*40,"release_id":"release-"+"b"*16,
            "manifest_sha256":"c"*64,"scope_sha256":"d"*64,"freeze_sha256":"e"*64,
            "components":{name:{"revision":str(i+1)*40,"image_id":"sha256:"+str(i+1)*64,
                               "container_id":str(i+4)*64} for i,name in enumerate(r.COMPONENTS)}}


def inspect_rows(s):
    return [{"Name":"/"+name,"Image":row["image_id"],"Id":row["container_id"],
             "Config":{"Labels":{"com.teamaot.jason.source_revision":row["revision"]}},
             "State":{"Running":True,"Status":"running","Health":{"Status":"healthy"}}}
            for name,row in s["components"].items()]


def test_exact_mixed_component_state():
    s=state()
    actual=r.observed(inspect_rows(s))
    assert r.verify(s,actual,host_revision=s["host_revision"],freeze_sha256=s["freeze_sha256"])==s


@pytest.mark.parametrize("bad",["revision","image_id","container_id"])
def test_independent_component_drift_denied(bad):
    s=state();actual=deepcopy(s["components"])
    actual["jason-mcp-pilot"][bad]="sha256:"+"f"*64 if bad=="image_id" else "f"*(40 if bad=="revision" else 64)
    with pytest.raises(r.ComponentReadbackDenied,match="COMPONENT_IDENTITY_DRIFT"):
        r.verify(s,actual,host_revision=s["host_revision"],freeze_sha256=s["freeze_sha256"])


def test_host_or_freeze_change_denied():
    s=state()
    for host,freeze in [("f"*40,s["freeze_sha256"]),(s["host_revision"],"f"*64)]:
        with pytest.raises(r.ComponentReadbackDenied):
            r.verify(s,s["components"],host_revision=host,freeze_sha256=freeze)


@pytest.mark.parametrize("field,value",[("Running",False),("Status","exited"),("Health",{"Status":"unhealthy"})])
def test_no_production_health_waiver(field,value):
    rows=inspect_rows(state());rows[0]["State"][field]=value
    with pytest.raises(r.ComponentReadbackDenied):r.observed(rows)


def test_no_arbitrary_component_or_extra_authority():
    s=state();s["components"]["openbao"]=s["components"].pop("jason-runtime")
    with pytest.raises(r.ComponentReadbackDenied):r.validate(s)
    s=state();s["root_authority"]=True
    with pytest.raises(r.ComponentReadbackDenied):r.validate(s)


def test_native_host_revalidation_does_not_claim_common_revision():
    s=state()
    keys=("host_release","release_manager_source_revision","desired_state_policy_digest",
          "mobile_release_approval_policy_digest","mobile_release_approval_mode","scheduled_control_units")
    legacy={k:"unchanged" for k in keys}
    legacy.update(complete=True,revision=s["host_revision"],host_revision=s["host_revision"],
                  runtime_revision=s["host_revision"],mcp_revision=s["host_revision"])
    current=deepcopy(legacy)
    for name,prefix in (("jason-runtime","runtime"),("jason-mcp-pilot","mcp")):
        current[prefix+"_revision"]=s["components"][name]["revision"]
        current[prefix+"_image_id"]=s["components"][name]["image_id"]
    current["coordinated_readback_sha256"]=r.digest(s)
    r.verify_host_fingerprint(legacy,current,s)
    for field in keys:
        changed=deepcopy(current);changed[field]="foreign"
        with pytest.raises(r.ComponentReadbackDenied,match="HOST_FINGERPRINT_DRIFT"):
            r.verify_host_fingerprint(legacy,changed,s)


def test_normal_readback_cannot_accept_freeze_binding_or_policy_drift():
    s=state(); s["schema_version"]="3.0"
    s["release_policy_sha256"]=s.pop("freeze_sha256")
    actual=r.observed(inspect_rows(s))
    assert r.verify(s,actual,host_revision=s["host_revision"],release_policy_sha256=s["release_policy_sha256"])==s
    with pytest.raises(r.ComponentReadbackDenied,match="NORMAL_POLICY_DRIFT"):
        r.verify(s,actual,host_revision=s["host_revision"],freeze_sha256=s["release_policy_sha256"])
    with pytest.raises(r.ComponentReadbackDenied,match="NORMAL_POLICY_DRIFT"):
        r.verify(s,actual,host_revision=s["host_revision"],release_policy_sha256="f"*64)


def test_exact_root_verified_engineering_retirement_only(monkeypatch):
    s=state()
    legacy={key:"unchanged" for key in (
        "host_release", "release_manager_source_revision",
        "desired_state_policy_digest", "mobile_release_approval_policy_digest",
        "mobile_release_approval_mode")}
    legacy.update(complete=True, revision=s["host_revision"],
                  host_revision=s["host_revision"], runtime_revision=s["host_revision"],
                  mcp_revision=s["host_revision"], scheduled_control_units={
                      "jason-pmv4-engineering.timer":"active", "watchdog.timer":"active"})
    current=deepcopy(legacy)
    current["scheduled_control_units"]={"watchdog.timer":"active"}
    for name,prefix in (("jason-runtime","runtime"),("jason-mcp-pilot","mcp")):
        current[prefix+"_revision"]=s["components"][name]["revision"]
        current[prefix+"_image_id"]=s["components"][name]["image_id"]
    current["coordinated_readback_sha256"]=r.digest(s)
    proof={"status":"verified_system_manager","engineering_retired":True,
           "operational_ready":True}
    monkeypatch.setitem(sys.modules,"release_manager_host_runner",SimpleNamespace(
        accepted_engineering_manager_routing=lambda:proof))
    r.verify_host_fingerprint(legacy,current,s)
    for invalid in (None,{}, {**proof,"operational_ready":False},
                    {**proof,"engineering_retired":False}):
        monkeypatch.setitem(sys.modules,"release_manager_host_runner",SimpleNamespace(
            accepted_engineering_manager_routing=lambda invalid=invalid:invalid))
        with pytest.raises(r.ComponentReadbackDenied,match="HOST_FINGERPRINT_DRIFT"):
            r.verify_host_fingerprint(legacy,current,s)
    monkeypatch.setitem(sys.modules,"release_manager_host_runner",SimpleNamespace(
        accepted_engineering_manager_routing=lambda:proof))
    for unexpected in ({}, {"watchdog.timer":"inactive"},
                       {"watchdog.timer":"active","foreign.timer":"active"}):
        altered=deepcopy(current)
        altered["scheduled_control_units"]=unexpected
        with pytest.raises(r.ComponentReadbackDenied,match="HOST_FINGERPRINT_DRIFT"):
            r.verify_host_fingerprint(legacy,altered,s)
    altered=deepcopy(current);altered["host_release"]="wrong"
    with pytest.raises(r.ComponentReadbackDenied,match="HOST_FINGERPRINT_DRIFT"):
        r.verify_host_fingerprint(legacy,altered,s)


@pytest.mark.parametrize("mode",["accepted","receipt_rejected","root_policy_denied","foreign_path"])
def test_root_isolated_retirement_uses_existing_pinned_native_guard(monkeypatch,mode):
    """The native Root worker must never import the writable user observer."""
    import json
    from pathlib import Path
    import tools
    checked=[]
    def verify_installed():
        checked.append("verified_pinned_root_closure")
        if mode=="root_policy_denied":raise PermissionError("native guard denied")
    proof={"state":"accepted","action":"RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG"}
    if mode=="receipt_rejected":proof["state"]="unsigned"
    fake=SimpleNamespace(
        verify_installed_policy=verify_installed,
        MANAGER_RETIREMENT=Path("/etc/jason-owner-release/pmv4-e/engineering-timer-retirement-accepted.json"),
        trusted_bytes=lambda p:json.dumps(proof).encode())
    monkeypatch.setattr(tools,"scoped_backport_coordinated_host",fake,raising=False)
    monkeypatch.setitem(sys.modules,"tools.scoped_backport_coordinated_host",fake)
    monkeypatch.setitem(sys.modules,"release_manager_host_runner",None)
    monkeypatch.setattr(r.os,"geteuid",lambda:0)
    monkeypatch.setattr(sys,"path",list(sys.path))
    if mode=="foreign_path":
        monkeypatch.setattr(r,"__file__","/home/al/untrusted/scoped_backport_component_readback.py")
    else:
        # GitHub runners have no Root installation; only the scoped native
        # custody inspector is mocked, never the Owner or proof validation.
        monkeypatch.setattr(r,"root_attested_reader_install",lambda:
                            Path("/usr/local/lib/jason/scoped-backport"))
    if mode!="accepted":
        with pytest.raises((r.ComponentReadbackDenied,PermissionError)):
            r.accepted_retirement_proof()
    else:
        verified=r.accepted_retirement_proof()
        assert verified=={"status":"verified_system_manager",
                          "engineering_retired":True,"operational_ready":True}
        assert checked==["verified_pinned_root_closure"]
        assert "release_manager_host_runner" in sys.modules
        assert sys.modules["release_manager_host_runner"] is None


def test_root_attested_reader_denies_foreign_source_before_loading_modules(monkeypatch):
    monkeypatch.setattr(r,"__file__","/home/al/untrusted/scoped_backport_component_readback.py")
    with pytest.raises(r.ComponentReadbackDenied,match="HOST_FINGERPRINT_DRIFT"):
        r.root_attested_reader_install()


def test_installed_observer_does_not_inherit_foreign_docker_endpoint(monkeypatch):
    import json
    s = state()
    seen = []
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1000/missing-rootless.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "foreign-container-context")
    monkeypatch.setenv("JASON_UNRELATED_NONSECRET", "preserved")
    def inspect(argv, **kwargs):
        seen.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps(inspect_rows(s)).encode())
    monkeypatch.setattr(r.subprocess, "run", inspect)
    assert r.inspect_components() == s["components"]
    assert len(seen) == 1
    argv, options = seen[0]
    assert argv == ["/usr/bin/docker", "inspect", "--type", "container", *r.COMPONENTS]
    assert options["capture_output"] is True and options["check"] is False
    assert options["timeout"] == 25
    assert "DOCKER_HOST" not in options["env"]
    assert "DOCKER_CONTEXT" not in options["env"]
    assert options["env"]["JASON_UNRELATED_NONSECRET"] == "preserved"


@pytest.mark.parametrize("unhealthy", [True, False])
def test_fixed_docker_observer_still_fails_closed_on_invalid_health(monkeypatch, unhealthy):
    import json
    rows = inspect_rows(state())
    if unhealthy:
        rows[0]["State"]["Health"]["Status"] = "unhealthy"
        result = SimpleNamespace(returncode=0, stdout=json.dumps(rows).encode())
    else:
        result = SimpleNamespace(returncode=1, stdout=b"")
    monkeypatch.setattr(r.subprocess, "run", lambda *args, **kwargs: result)
    with pytest.raises(r.ComponentReadbackDenied):
        r.inspect_components()


def test_native_capture_cli_does_not_forward_builder_endpoint_to_nested_observer(monkeypatch, capsys):
    import json
    monkeypatch.setattr(r.sys, "argv", ["scoped_backport_component_readback.py", "--capture-native-health"])
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1000/unavailable-builder.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "unrelated-builder")
    monkeypatch.setenv("JASON_UNRELATED_NONSECRET", "preserved")
    def verified_capture():
        assert "DOCKER_HOST" not in r.os.environ
        assert "DOCKER_CONTEXT" not in r.os.environ
        assert r.os.environ.get("JASON_UNRELATED_NONSECRET") == "preserved"
        return {"schema_version": "1.0", "complete": True}
    monkeypatch.setattr(r, "capture_native_host", verified_capture)
    assert r.main() == 0
    assert json.loads(capsys.readouterr().out) == {"schema_version": "1.0", "complete": True}


def test_ordinary_readback_cli_does_not_mutate_developer_docker_environment(monkeypatch, capsys):
    import json
    monkeypatch.setattr(r.sys, "argv", ["scoped_backport_component_readback.py"])
    monkeypatch.setenv("DOCKER_HOST", "unix:///run/user/1000/unavailable-builder.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "unrelated-builder")
    monkeypatch.setattr(r, "verify_live", lambda: None)
    assert r.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "legacy"
    assert r.os.environ["DOCKER_HOST"].endswith("unavailable-builder.sock")
    assert r.os.environ["DOCKER_CONTEXT"] == "unrelated-builder"
