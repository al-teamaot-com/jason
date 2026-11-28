"""The reviewed acceptance launcher cannot widen deployed authority."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import hashlib
import importlib.util
import json

import pytest

ROOT=Path(__file__).resolve().parents[3]
SPEC=importlib.util.spec_from_file_location("registry_acceptance",ROOT/"tools/registry_approval_acceptance.py")
a=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(a)
RAW=(ROOT/"config/universal-approval-registry-acceptance-v1.json").read_bytes()
DOC=json.loads(RAW)
NOW=datetime(2026,11,28,tzinfo=timezone.utc)
ENV={"JASON_SOURCE_REVISION":DOC["required_runtime_revision"]}


@pytest.fixture
def live(tmp_path,monkeypatch):
    path=tmp_path/"universal-approval-policy.json"
    path.write_bytes((ROOT/"config/universal-approval-policy-v2.json").read_bytes())
    path.chmod(0o600)
    monkeypatch.setattr(a,"DEFAULT_POLICY",str(path))
    return SimpleNamespace(universal_approval_policy=path,universal_approval_mode="enforced",
                           universal_approval_worker_enabled=True)


def test_reviewed_exact_reversible_acceptance(live):
    campaign=a.load_reviewed_acceptance(RAW,live,ENV,now=NOW)
    plan=campaign["cases"]["approve"]
    assert plan["approval_id"]=="planapproval-aot-registry-20261128-acceptance"
    steps=plan["steps"]
    assert len(steps)==2
    for step in steps:
        assert step["capability"]=="service.ticket.update"
        args=step["arguments"]
        assert set(args)=={"payload","expected_before"}
        assert set(args["payload"])=={"id","resolution"}
        assert args["payload"]["id"]==args["expected_before"]["id"]==8870
        assert args["expected_before"]["companyID"]==1158
        assert args["expected_before"]["status"]==5
    assert steps[0]["arguments"]["payload"]["resolution"]==steps[1]["arguments"]["expected_before"]["resolution"]
    assert steps[1]["arguments"]["payload"]["resolution"]==steps[0]["arguments"]["expected_before"]["resolution"]
    assert campaign["requester_id"]=="jason-autonomy-worker"
    assert campaign["organization_id"]=="aot"


@pytest.mark.parametrize("fault",["manifest","runtime","mcp","mode","worker","policy","permissions","expiry","path"])
def test_fault_blocks_before_composition(live,fault):
    raw=RAW;env=dict(ENV);now=NOW
    if fault=="manifest":raw+=b" "
    elif fault=="runtime":env["JASON_SOURCE_REVISION"]="f"*40
    elif fault=="mcp":env["JASON_MCP_RESOURCE_URL"]="local"
    elif fault=="mode":live.universal_approval_mode="off"
    elif fault=="worker":live.universal_approval_worker_enabled=False
    elif fault=="policy":live.universal_approval_policy.write_bytes(b"{}")
    elif fault=="permissions":live.universal_approval_policy.chmod(0o644)
    elif fault=="expiry":now=datetime(2026,12,1,tzinfo=timezone.utc)
    else:live.universal_approval_policy=live.universal_approval_policy.with_name("other")
    with pytest.raises((PermissionError,ValueError)):
        a.run_acceptance(raw,live,env,now=now,build=lambda _:pytest.fail("composition not allowed"))


def test_uses_existing_issuer_only_and_preserves_result(live,monkeypatch):
    calls=[]
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=object(),
        policy=SimpleNamespace(is_registry_policy=lambda:True)))
    def issue(current,campaign,case):
        assert current is app and campaign==DOC["campaign"] and case=="approve"
        calls.append(case)
        return {"status":"awaiting_approval","delivered":True}
    monkeypatch.setattr(a,"issue_case",issue)
    assert a.run_acceptance(RAW,live,ENV,now=NOW,build=lambda _:app)["status"]=="awaiting_approval"
    assert calls==["approve"]
    def changed(_):
        live.universal_approval_policy.write_bytes(b"{}")
        return app
    with pytest.raises((ValueError,PermissionError)):
        a.run_acceptance(RAW,live,ENV,now=NOW,build=changed)
    assert calls==["approve"]
