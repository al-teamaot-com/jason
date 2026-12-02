from copy import deepcopy
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import tarfile
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tools import rollback_retention_native as n, rollback_retention_plan as p

POLICY=json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-retention-v1.json").read_bytes())
NOW=datetime(2026,11,27,tzinfo=timezone.utc)

def row(index, day="10"):
    return {"Name":"/jason-runtime-rollback-202611"+day+"T120000Z",
            "Id":format(index,"064x"),"Image":"sha256:"+"a"*64,
             "State":{"Status":"exited","Running":False,"Pid":0,
                     "FinishedAt":"2026-11-"+day+"T12:00:00Z"},
            "Config":{"Labels":{"com.teamaot.jason.source_revision":"b"*40}},
            "HostConfig":{"AutoRemove":False},"Mounts":[{"Type":"bind","Source":"/test","Destination":"/data"}],
            "SizeRw":100,"SizeRootFs":1000}

@pytest.fixture
def fixture(monkeypatch):
    monkeypatch.setattr(n,"now",lambda:NOW)
    rows=[row(1),row(2,"12")]
    index={x["Name"][1:]:x for x in rows}
    plan=p.choose(rows,inventory=sorted(index),maximum=2,free_slots=1,now=NOW,policy=POLICY)
    plan["before_ids"]={k:v["Id"] for k,v in index.items()}
    return index,plan

def test_exact_inventory_only_approved_absence_and_id(fixture):
    rows,plan=fixture
    assert n.verify_inventory(plan,sorted(rows),rows,vars(p),POLICY)==[]
    target=plan["retirements"][0]["target"]["name"]
    sibling=plan["retirements"][0]["retained_siblings"][0]["name"]
    after={sibling:rows[sibling]}
    assert n.verify_inventory(plan,sorted(after),after,vars(p),POLICY)==[target]
    with pytest.raises(PermissionError):
        n.verify_inventory(plan,[target],{target:rows[target]},vars(p),POLICY)
    foreign=deepcopy(after);foreign[sibling]["Id"]="e"*64
    with pytest.raises(PermissionError,match="CONTAINER_ID_CHANGED"):
        n.verify_inventory(plan,sorted(foreign),foreign,vars(p),POLICY)
    changed=deepcopy(after);changed[sibling]["Config"]["Env"]=["OTHER=1"]
    with pytest.raises(PermissionError,match="METADATA_CHANGED"):
        n.verify_inventory(plan,sorted(changed),changed,vars(p),POLICY)

def test_reference_scan_rejects_new_dependencies_and_only_skips_current_record(tmp_path,fixture):
    _,plan=fixture;d=plan["retirements"][0]["target"]
    own=tmp_path/"active";own.mkdir()
    (own/"approval.json").write_text(json.dumps({"target":d["id"]}))
    assert n.scan_references(vars(p),[d],roots=(tmp_path,))=={d["id"]}
    assert n.scan_references(vars(p),[d],roots=(tmp_path,),current_record=own)==set()
    (tmp_path/"foreign.json").write_text(json.dumps({"rollback_id":d["id"]}))
    assert n.scan_references(vars(p),[d],roots=(tmp_path,),current_record=own)=={d["id"]}

def test_historical_exemption_never_exempts_active_rollback_id(tmp_path,fixture,monkeypatch):
    _,plan=fixture;d=plan["retirements"][0]["target"]
    audit=tmp_path/"audit";private=audit/"private";private.mkdir(parents=True)
    monkeypatch.setattr(n,"AUDIT",audit)
    x={"scope":{"rollback_container_capacity_before":{"existing_names":[d["name"]]}}}
    path=private/"plan.json";path.write_text(json.dumps(x))
    assert n.scan_references(vars(p),[d],roots=(private,),historical_audit_accepted=True)==set()
    assert n.scan_references(vars(p),[d],roots=(private,),historical_audit_accepted=False)=={d["id"]}
    x["rollback"]={"container_id":d["id"]};path.write_text(json.dumps(x))
    assert n.scan_references(vars(p),[d],roots=(private,),historical_audit_accepted=True)=={d["id"]}

def test_stopped_inventory_detects_duplicate_or_missing_rows():
    command=Mock(side_effect=[b"jason-runtime-rollback-20261110T120000Z\n",b"[]"])
    with pytest.raises(PermissionError,match="EXACT_INVENTORY"):
        n.all_stopped(command,["jason-runtime-rollback-"])
    command=Mock(return_value=b"jason-runtime-rollback-20261110T120000Z\njason-runtime-rollback-20261110T120000Z\n")
    with pytest.raises(PermissionError,match="STOPPED_INVENTORY"):
        n.all_stopped(command,["jason-runtime-rollback-"])

# The archive filesystem path is tested as root ONLY in a disposable fixture
# with no production mounts, no Docker socket and no network. The Docker export
# command itself is mocked; a valid synthetic tar is streamed to the actual
# private file and read back using the production verification code.
@pytest.mark.skipif(os.environ.get("JASON_DISPOSABLE_NATIVE_FIXTURE")!="1" or os.geteuid()!=0,
                    reason="requires isolated root filesystem fixture")
def test_real_private_archive_and_faults(tmp_path,fixture,monkeypatch):
    rows,plan=fixture;ret=plan["retirements"][0]
    def sync(d):
        fd=os.open(d,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    def write(path,raw,mode):
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
        sync(path.parent)
    native={"sync_dir":sync,"write":write}
    def export(args,stdout,**kwargs):
        assert args[-3:]==[n.DOCKER,"export",ret["target"]["id"]]
        with tarfile.open(fileobj=stdout,mode="w|") as t:
            raw=b"synthetic archive fixture"
            m=tarfile.TarInfo("fixture.txt");m.size=len(raw);t.addfile(m,io.BytesIO(raw))
        return SimpleNamespace(returncode=0)
    mock=Mock(side_effect=export);monkeypatch.setattr(n.subprocess,"run",mock)
    directory=tmp_path/"approved-target";scope="c"*64;maximum=POLICY["maximum_archive_bytes_per_container"]
    a=n.archive_exact(native,vars(p),directory,scope,ret,rows[ret["target"]["name"]],maximum)
    assert a["rootfs"]["members"]==1 and mock.call_count==1
    assert n.archive_exact(native,vars(p),directory,scope,ret,rows[ret["target"]["name"]],maximum)==a
    assert mock.call_count==1
    assert (directory/"rootfs.tar").stat().st_mode&0o777==0o400
    with pytest.raises(PermissionError):
        n.archive_proof(native,vars(p),directory,"d"*64,ret,maximum)
    path=directory/"container-inspect.json";path.chmod(0o600);path.write_bytes(b"{}");path.chmod(0o400)
    with pytest.raises(PermissionError):
        n.archive_proof(native,vars(p),directory,scope,ret,maximum)
    # Failed or malformed export cannot produce an archive approval receipt.
    monkeypatch.setattr(n.subprocess,"run",Mock(return_value=SimpleNamespace(returncode=1)))
    other=tmp_path/"failed"
    with pytest.raises(PermissionError,match="EXPORT_FAILED"):
        n.archive_exact(native,vars(p),other,scope,ret,rows[ret["target"]["name"]],maximum)
    assert not (other/"archive.json").exists()
    assert not (other/"rootfs.tar").exists()

def test_no_native_operation_without_root_and_isolation(monkeypatch):
    monkeypatch.setattr(n.os,"geteuid",lambda:1000)
    with pytest.raises(PermissionError,match="ROOT_ISOLATED_REQUIRED"):
        n.run_action(SimpleNamespace(),{}, {}, {}, {}, None,None,None)


@pytest.mark.parametrize("fault", ["approval", "archive", "references", "health", "identity", "source", None])
def test_removal_is_strictly_after_exact_approval_archive_and_fresh_identity(fixture,monkeypatch,tmp_path,fault):
    rows,plan=fixture
    plan["prefixes"]=["jason-runtime-rollback-"]
    retirement=plan["retirements"][0];d=retirement["target"]
    record=tmp_path/"record";record.mkdir()
    scope={"action":n.ACTION,"plan":plan}
    sha=n.digest(scope)
    approval={"scope":scope,"scope_sha256":sha,"approved_at":NOW.isoformat(),
              "owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f"}
    if fault=="approval":approval["owner_oid"]="wrong"
    monkeypatch.setattr(n,"read",lambda *a,**k:n.canonical(approval))
    events=[]
    def archive(*args):
        events.append("archive")
        if fault=="archive":raise PermissionError("bad archive")
        return {"scope_sha256":sha}
    monkeypatch.setattr(n,"archive_proof",archive)
    monkeypatch.setattr(n,"audit_accepted",lambda:True)
    def references(*a,**kw):
        events.append("refs")
        return {d["id"]} if fault=="references" else set()
    monkeypatch.setattr(n,"scan_references",references)
    active=deepcopy(rows)
    def inv(*args):
        events.append("inventory")
        if fault=="identity" and events.count("inventory")>=2:
            active[d["name"]]["Config"]["Env"]=["CHANGED=1"]
        return sorted(active),active
    monkeypatch.setattr(n,"all_stopped",inv)
    def current():
        events.append("source")
        if fault=="source":raise PermissionError("source advanced")
    def health():
        events.append("health");return fault!="health"
    def command(args):
        if args[1:3]==["image","inspect"]:
            events.append("image");return d["image"].encode()
        if args[1]=="rm":
            assert args==[n.DOCKER,"rm",d["id"]]
            assert events==["archive","inventory","source","health","refs","image","inventory"]
            events.append("remove");del active[d["name"]]
            return b""
        if args[1:3]==["ps","-a"]:
            events.append("readback")
            return "\n".join(x["Id"]+"|"+name for name,x in active.items()).encode()
        raise AssertionError("unexpected command")
    monkeypatch.setattr(n,"immutable_record",lambda *a,**k:events.append("receipt"))
    invoke=lambda:n.retire_archived_exact({},command,vars(p),POLICY,record,tmp_path/"archive",
                                         sha,plan,retirement,current,health)
    if fault is not None:
        with pytest.raises(PermissionError):invoke()
        assert "remove" not in events
        assert "receipt" not in events
    else:
        invoke()
        assert events[-3:]==["remove","readback","receipt"]
        assert d["name"] not in active
        # Exact continuation after interruption verifies archive/absence,
        # without issuing a second removal.
        events.clear();invoke()
        assert events==["archive","inventory","readback","receipt"]


def test_completed_active_offer_is_bound_without_removing_history(tmp_path):
    from types import SimpleNamespace
    from tools import rollback_retention_native as native

    prior = "release-" + "a" * 16
    next_release = "release-" + "b" * 16
    manifest = {"release_id": prior, "scope_sha256": "a" * 64}
    offer = {"manifest": manifest}
    location = tmp_path / "transactions"
    location.mkdir()
    journal_path = location / (prior + ".json")
    journal_path.write_text("{}")
    journal = {"release_id": prior, "scope_sha256": "a" * 64,
               "manifest_sha256": native.digest(manifest), "outcome": "production_components_verified"}
    host = SimpleNamespace(active_staged_offer=lambda: offer, PRIVATE=tmp_path, root_json=lambda _: journal)
    before = native.completed_active_offer(host, next_release)
    assert before["outcome"] == "production_components_verified"
    assert before["offer_sha256"] == native.digest(offer)
    assert journal_path.is_file()
    with pytest.raises(PermissionError, match="ACTIVE_OFFER_EXISTS"):
        native.completed_active_offer(host, prior)
    journal["outcome"] = "rollback_unverified"
    with pytest.raises(PermissionError, match="ACTIVE_OFFER_UNRESOLVED"):
        native.completed_active_offer(host, next_release)
    journal["outcome"] = "rollback_verified"
    journal["scope_sha256"] = "b" * 64
    with pytest.raises(PermissionError, match="ACTIVE_OFFER_UNRESOLVED"):
        native.completed_active_offer(host, next_release)

RESERVATION = json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-capacity-reservation-v1.json").read_bytes())

def test_reservation_prefers_existing_capacity_and_verified_duplicate_archival():
    rows=[row(1),row(2,"12")]; names=sorted(r["Name"][1:] for r in rows); mapping={r["Name"][1:]:r for r in rows}
    for limit in (2,3):
        with pytest.raises(PermissionError,match="USE_EXISTING_CAPACITY_OR_ARCHIVAL"):
            n.reservation_plan(vars(p),RESERVATION,POLICY,{"max_stopped_rollback_containers":limit},names,mapping,1,set())
    rows[1]["Image"]="sha256:"+"c"*64
    assert n.reservation_plan(vars(p),RESERVATION,POLICY,{"max_stopped_rollback_containers":2},names,mapping,1,set())=={"max_stopped_rollback_containers":3}

def test_reservation_inventory_digest_covers_configuration_without_exposing_values():
    r=row(1); name=r["Name"][1:]; rows={name:r}; first=n.inventory_digest(vars(p),[name],rows)
    r["Config"]["Env"]=["FIXTURE=changed"]
    second=n.inventory_digest(vars(p),[name],rows)
    assert first!=second and len(first)==len(second)==64

@pytest.mark.parametrize("fault",["none","scope","owner","source","inventory","drift","resume-before","resume-after","binding-failure"])
def test_reservation_reuses_exact_native_approval_and_atomic_policy_rollback(tmp_path,monkeypatch,capsys,fault):
    from contextlib import nullcontext
    monkeypatch.setattr(n,"now",lambda:NOW)
    ledger=tmp_path/"reservation"; policy_path=tmp_path/"desired.json"; binding_path=tmp_path/"binding.json"
    monkeypatch.setattr(n,"BINDING",binding_path)
    monkeypatch.setattr(n,"RESERVATION_LEDGER",ledger); monkeypatch.setattr(n,"DESIRED",policy_path)
    # These fixtures model root custody; root permission and atomic compare-and-replace
    # are covered by the existing native file/recovery fixtures. No Docker or network.
    monkeypatch.setattr(n,"private_directory",lambda path,native,create=False: path.mkdir(exist_ok=True) if create else None)
    monkeypatch.setattr(n,"read",lambda path,**kw:path.read_bytes())
    def write(path,raw,mode):
        assert not path.exists(); path.write_bytes(raw)
    monkeypatch.setattr(n,"reservation_space",lambda *a:None)
    monkeypatch.setattr(n,"scan_references",lambda *a,**kw:set())
    monkeypatch.setattr(n,"completed_active_offer",lambda *a:{"outcome":"production_components_verified"})
    desired={"schema_version":"1.0","rollback_container_prefixes":["jason-runtime-rollback-"],"max_stopped_rollback_containers":2,"unrelated":{"preserved":True}}
    before=n.canonical(desired); policy_path.write_bytes(before)
    pin_before=n.canonical({"schema_version":"3.0","per_release_review_required":True,"file_sha256":{"desired_state":n.digest(before),"host":"e"*64}})
    binding_path.write_bytes(pin_before)
    after=(json.dumps({**desired,"max_stopped_rollback_containers":4},sort_keys=True,indent=2)+"\n").encode()
    pin_after=n.capacity_binding_image(pin_before,n.digest(before),n.digest(after))
    rows=[row(1),row(2,"12")]; rows[1]["Image"]="sha256:"+"c"*64
    inv={r["Name"][1:]:r for r in rows}; names=sorted(inv)
    monkeypatch.setattr(n,"all_stopped",lambda *a:(names,inv))
    def state(*a):
        raw=policy_path.read_bytes();return json.loads(raw),{"desired_policy_sha256":n.digest(raw),"components":{"fixture":"same"}}
    monkeypatch.setattr(n,"state",state)
    m={"release_id":"release-"+"a"*16,"rollback_sha":"b"*40,"scope_sha256":"c"*64,"targets":[{},{}]}
    calls=[]
    def gate():calls.append("native_gate"); assert json.loads(policy_path.read_bytes())["max_stopped_rollback_containers"]==4
    host=SimpleNamespace(release_lock=lambda m:nullcontext(),ensure_breaker_closed_and_workers_quiescent=gate)
    args=SimpleNamespace(candidate="d"*40,release_id=m["release_id"],apply=False,resume=False,scope_sha=None)
    code={n.RESERVATION_CONFIG:n.canonical(RESERVATION)}; hashes={k:n.digest(v) for k,v in code.items()}
    def command(a):
        if "ls-remote" in a:return (args.candidate+" refs/heads/main\n").encode()
        assert "production_drift_guard.py" in a[-3]
        return n.canonical({"status":"drift_detected" if fault=="drift" else "pass","problems":[]})
    def owner(scope):
        calls.append("owner")
        if fault=="inventory": rows[0]["Config"]["Env"]=["CHANGED=1"]
        return "wrong" if fault=="owner" else "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
    def replace(old,new):
        assert policy_path.read_bytes()==old; calls.append("replace");policy_path.write_bytes(new)
    def replace_pin(old,new):
        assert binding_path.read_bytes()==old
        if fault=="binding-failure" and new==pin_after:raise PermissionError("injected binding failure")
        binding_path.write_bytes(new)
    def verify_pin():
        assert json.loads(binding_path.read_bytes())["file_sha256"]["desired_state"]==n.digest(policy_path.read_bytes())
    module=SimpleNamespace(verify_installed_policy=verify_pin)
    def run():
        return n.run_reservation(args,{"write":write,"owner":owner},
            {"read":lambda path,*a:path.read_bytes(),"command":command,"USER":[]},code,vars(p),None,
            lambda:({} if fault=="source" and args.apply else code),lambda:None,host,m,"e"*40,module,
            POLICY,hashes,replace,lambda *a:None,replace_binding=replace_pin,cleanup_binding=lambda *a:None)
    run(); offer=json.loads(capsys.readouterr().out); scope=offer["scope"]; args.scope_sha=offer["scope_sha256"]
    assert not ledger.exists() and policy_path.read_bytes()==before and not calls
    assert scope["plan"]["after_limit"]==4 and not scope["container_image_volume_removal_allowed"]
    args.apply=True
    if fault=="scope":args.scope_sha="f"*64
    record=ledger/args.candidate/args.release_id
    if fault.startswith("resume"):
        record.mkdir(parents=True); (record/"before-policy.json").write_bytes(before); (record/"before-binding.json").write_bytes(pin_before)
        (record/"approval.json").write_bytes(n.canonical({"scope":scope,"scope_sha256":args.scope_sha,"owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f","approved_at":NOW.isoformat()}))
        args.apply=False;args.resume=True
        if fault=="resume-after":policy_path.write_bytes(after);binding_path.write_bytes(pin_after)
    if fault in ("scope","owner","source","inventory","drift","binding-failure"):
        with pytest.raises(PermissionError):run()
        assert policy_path.read_bytes()==before and binding_path.read_bytes()==pin_before
        if fault in ("drift","binding-failure"):assert json.loads((record/"result.json").read_text())["status"]=="rollback_capacity_reservation_rolled_back"
        else:assert "replace" not in calls
    else:
        run(); result=json.loads(capsys.readouterr().out)
        assert result["status"]=="rollback_capacity_reservation_verified" and result["removed"]==0
        assert json.loads(policy_path.read_bytes())=={**desired,"max_stopped_rollback_containers":4}
        assert binding_path.read_bytes()==pin_after
        assert json.loads((record/"result.json").read_text())==result
        assert calls.count("owner")==int(fault=="none") and calls.count("replace")==int(fault!="resume-after")
        args.resume=True; args.apply=False
        with pytest.raises(PermissionError,match="ALREADY_RESOLVED"):run()

@pytest.mark.parametrize("limit,targets,duplicate,expected",[(3,1,False,"capacity_available"),(2,1,True,"duplicate_archival_available"),(2,2,False,"reservation_review_required"),(29,2,False,"capacity_available")])
def test_capacity_assessment_distinguishes_safe_options(limit,targets,duplicate,expected):
    rows=[row(1),row(2,"12")]
    if not duplicate:rows[1]["Image"]="sha256:"+"c"*64
    inv={r["Name"][1:]:r for r in rows}
    result=n.capacity_report(vars(p),POLICY,RESERVATION,{"max_stopped_rollback_containers":limit},sorted(inv),inv,targets,set())
    assert result["status"]==expected and result["available_slots"]==limit-2
    assert ("proposed_limit" in result)==(expected=="reservation_review_required")

def test_capacity_assessment_reports_ceiling_without_granting_more_slots():
    rows=[row(1),row(2,"12")];rows[1]["Image"]="sha256:"+"c"*64
    inv={r["Name"][1:]:r for r in rows}
    result=n.capacity_report(vars(p),POLICY,{**RESERVATION,"maximum_stopped_rollback_containers":2},{"max_stopped_rollback_containers":2},sorted(inv),inv,2,set())
    assert result["status"]=="capacity_policy_review_required" and "proposed_limit" not in result


def test_binding_image_replaces_only_exact_desired_policy_hash():
    before="a"*64;after="b"*64
    doc={"schema_version":"3.0","per_release_review_required":True,"file_sha256":{"desired_state":before,"host":"c"*64},"source_sha":"d"*40}
    raw=json.dumps(doc,indent=2).encode()
    assert json.loads(n.capacity_binding_image(raw,before,after))=={**doc,"file_sha256":{**doc["file_sha256"],"desired_state":after}}
    for bad in ({**doc,"per_release_review_required":False},{**doc,"file_sha256":{"desired_state":"c"*64}},{**doc,"duplicate":before}):
        with pytest.raises(PermissionError):n.capacity_binding_image(n.canonical(bad),before,after)


@pytest.mark.parametrize("fault",["none","wrong-scope","wrong-owner","foreign-pin","unrelated-drift","bad-result","stale-approval","changed-live","postflight-drift","resume-before","resume-after","recovery","recovery-native-fails","recovery-resume"])
def test_legacy_binding_requires_separate_exact_approval_and_preserves_capacity(tmp_path,monkeypatch,capsys,fault):
    from contextlib import nullcontext
    from datetime import timedelta
    monkeypatch.setattr(n,"now",lambda:NOW)
    prior=tmp_path/"reservation"; ledger=tmp_path/"binding-ledger"; desired_path=tmp_path/"desired.json"; binding_path=tmp_path/"binding.json"
    monkeypatch.setattr(n,"RESERVATION_LEDGER",prior); monkeypatch.setattr(n,"BINDING_LEDGER",ledger)
    monkeypatch.setattr(n,"DESIRED",desired_path); monkeypatch.setattr(n,"BINDING",binding_path)
    monkeypatch.setattr(n,"private_directory",lambda path,native,create=False:path.mkdir(exist_ok=True) if create else None)
    monkeypatch.setattr(n,"read",lambda path,**kw:path.read_bytes())
    def write(path,raw,mode):assert not path.exists();path.write_bytes(raw)
    m={"release_id":"release-"+"a"*16,"rollback_sha":"b"*40,"scope_sha256":"c"*64,"targets":[{},{}]}
    source="d"*40; current="e"*40; review="f"*40; record=prior/source/m["release_id"];record.mkdir(parents=True)
    before=n.canonical({"max_stopped_rollback_containers":27,"unrelated":{"preserved":True}})
    after=(json.dumps({**json.loads(before),"max_stopped_rollback_containers":29},sort_keys=True,indent=2)+"\n").encode(); desired_path.write_bytes(after)
    pin_before=n.canonical({"schema_version":"3.0","per_release_review_required":True,"file_sha256":{"desired_state":n.digest(before),"host":"9"*64}});binding_path.write_bytes(pin_before)
    pin_after=n.capacity_binding_image(pin_before,n.digest(before),n.digest(after))
    old={"action":n.RESERVATION_ACTION,"policy":{"candidate_sha":source,"rollback_sha":m["rollback_sha"]},"release_id":m["release_id"],"manifest_sha256":n.digest(m),"release_scope_sha256":m["scope_sha256"],"review_source_sha":review,"plan":{"before_policy_sha256":n.digest(before),"after_policy_sha256":n.digest(after),"before_limit":27,"after_limit":29,"required_slots":2,"count":27},"preserved":{"desired_policy_sha256":n.digest(before)},"installation_targets":[str(n.DESIRED),str(record)],"reservation_policy":RESERVATION,"queue_cutover":False,"provider_writes":False,"standing_authority":False,"container_image_volume_removal_allowed":False}
    a={"scope":old,"scope_sha256":n.digest(old),"owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f","approved_at":(NOW-timedelta(hours=9) if fault=="stale-approval" else NOW).isoformat()}
    r={"status":"rollback_capacity_reservation_verified","scope_sha256":n.digest(old),"release_id":m["release_id"],"before_limit":27,"capacity":29,"remaining":27,"removed":0,"provider_writes":False,"production_release_approved":False}
    if fault=="bad-result":r["removed"]=1
    write(record/"approval.json",n.canonical(a),0o400);write(record/"result.json",n.canonical(r),0o400);write(record/"before-policy.json",before,0o400)
    prior_bytes={p.name:p.read_bytes() for p in record.iterdir()};calls=[]
    def predecessor(h,pin,hashes):
        if fault=="unrelated-drift":raise PermissionError("unrelated hash mismatch")
        assert hashes=={n.digest(before),n.digest(after)}
    def live(*a,**kw):
        if fault=="changed-live" and "owner" in calls:raise PermissionError("live changed")
    monkeypatch.setattr(n,"verify_binding_predecessor",predecessor);monkeypatch.setattr(n,"verify_binding_live",live)
    def verify():assert binding_path.read_bytes()==pin_after and desired_path.read_bytes()==after
    h=SimpleNamespace(IndependentHostGuard=lambda:SimpleNamespace(host_release_transaction=lambda:nullcontext()),verify_installed_policy=lambda profile:verify())
    args=SimpleNamespace(candidate=current,reservation_source=source,release_id=m["release_id"],apply=False,resume=False,scope_sha=None)
    args.recover_binding_fault=fault.startswith("recovery")
    code={"fixture":b"source"}
    def owner(scope):calls.append("owner");return "wrong" if fault=="wrong-owner" else a["owner_oid"]
    def replace(old,new):assert binding_path.read_bytes()==old;calls.append("replace");binding_path.write_bytes(new)
    def command(a):return n.canonical({"status":"drift_detected" if fault=="postflight-drift" else "pass","problems":[]})
    def recover():
        assert binding_path.read_bytes()==pin_after
        calls.append("native-revalidation")
        if fault=="recovery-native-fails":raise PermissionError("native revalidation failed")
    def run():return n.reconcile_binding(args,{"owner":owner,"write":write},{"read":lambda path,*a:path.read_bytes(),"command":command},code,vars(p),None,lambda:code,lambda:None,h,m,{},review,replace,lambda *a:None,recover_native=recover,reporter_pins={"fixture":"pin"})
    if fault=="foreign-pin":binding_path.write_bytes(pin_before.replace(n.digest(before).encode(),b"8"*64))
    if fault in ("foreign-pin","unrelated-drift","bad-result","stale-approval"):
        with pytest.raises(PermissionError):run()
        assert not calls and not ledger.exists()
    else:
        run(); offer=json.loads(capsys.readouterr().out);scope=offer["scope"];args.scope_sha=offer["scope_sha256"];args.apply=True
        assert scope["approved_capacity"]==29 and scope["installation_targets"][0]==str(n.BINDING) and scope["reservation_scope_sha256"]==n.digest(old)
        assert not ledger.exists() and binding_path.read_bytes()==pin_before and not calls
        out=ledger/current/m["release_id"]
        if fault=="wrong-scope":args.scope_sha="0"*64
        if fault.startswith("resume") or fault=="recovery-resume":
            out.mkdir(parents=True);write(out/"before-binding.json",pin_before,0o400);write(out/"approval.json",n.canonical({"scope":scope,"scope_sha256":args.scope_sha,"owner_oid":a["owner_oid"],"approved_at":NOW.isoformat()}),0o400)
            args.apply=False;args.resume=True
            if fault in ("resume-after","recovery-resume"):binding_path.write_bytes(pin_after)
        if fault in ("wrong-scope","wrong-owner","changed-live","postflight-drift"):
            with pytest.raises(PermissionError):run()
            assert binding_path.read_bytes()==pin_before
            if fault=="postflight-drift":assert json.loads((out/"result.json").read_text())["status"]=="rollback_capacity_binding_rolled_back"
            else:assert "replace" not in calls
        elif fault=="recovery-native-fails":
            with pytest.raises(PermissionError,match="native revalidation failed"):run()
            assert binding_path.read_bytes()==pin_after and not (out/"result.json").exists()
            assert json.loads((out/"binding-verified.json").read_text())["status"]=="exact_binding_verified_native_revalidation_pending"
            assert calls==["owner","replace","native-revalidation"]
        else:
            run();result=json.loads(capsys.readouterr().out);assert result["status"]=="rollback_capacity_binding_verified" and result["capacity"]==29
            assert binding_path.read_bytes()==pin_after and calls.count("owner")==int(fault in ("none","recovery")) and calls.count("replace")==int(fault not in ("resume-after","recovery-resume"))
            assert calls.count("native-revalidation")==int(args.recover_binding_fault)
            if args.recover_binding_fault:assert result["native_breaker_revalidated"] is True
            args.apply=False;args.resume=True
            with pytest.raises(PermissionError,match="ALREADY_RESOLVED"):run()
    assert desired_path.read_bytes()==after and {p.name:p.read_bytes() for p in record.iterdir()}==prior_bytes


@pytest.mark.parametrize("pair",["both-before","both-after","desired-only","binding-only","foreign","no-scope","unrelated"])
def test_interrupted_capacity_pair_restores_only_approved_half(tmp_path,monkeypatch,pair):
    from contextlib import nullcontext
    desired=tmp_path/"desired";binding=tmp_path/"binding"
    monkeypatch.setattr(n,"DESIRED",desired);monkeypatch.setattr(n,"BINDING",binding)
    before=b"before";after=b"after";pin_before=b"pin-before";pin_after=b"pin-after"
    desired.write_bytes(after if pair in ("both-after","desired-only","unrelated") else before)
    binding.write_bytes(b"foreign" if pair=="foreign" else pin_after if pair in ("both-after","binding-only") else pin_before)
    start=(desired.read_bytes(),binding.read_bytes());calls=[]
    args=SimpleNamespace(candidate="a"*40,release_id="release-"+"b"*16,scope_sha=None if pair=="no-scope" else "c"*64)
    code={"fixture":b"source"};scope={"preserved":{}}
    def evidence(*a,**kw):assert kw["scope_sha"]==args.scope_sha and not kw["completed"];return scope,before,after,pin_before,pin_after
    def predecessor(*a):
        if pair=="unrelated":raise PermissionError("unrelated drift")
    monkeypatch.setattr(n,"reservation_evidence",evidence);monkeypatch.setattr(n,"verify_binding_predecessor",predecessor);monkeypatch.setattr(n,"verify_binding_live",lambda *a:None)
    def replace(path,old,new):assert path.read_bytes()==old;calls.append(path);path.write_bytes(new)
    h=SimpleNamespace(IndependentHostGuard=lambda:SimpleNamespace(host_release_transaction=lambda:nullcontext()),verify_installed_policy=lambda profile:None)
    def run():return n.restore_interrupted_pair(args,{}, {"read":lambda path,*a:path.read_bytes()},code,{},None,lambda:code,lambda:None,h,{}, {}, "d"*40,lambda old,new:replace(desired,old,new),lambda *a:None,lambda old,new:replace(binding,old,new),lambda *a:None)
    if pair in ("foreign","no-scope","unrelated"):
        with pytest.raises(PermissionError):run()
        assert not calls and (desired.read_bytes(),binding.read_bytes())==start
    else:
        run()
        assert calls==([desired] if pair=="desired-only" else [binding] if pair=="binding-only" else [])
        assert (desired.read_bytes(),binding.read_bytes())==((after,pin_after) if pair=="both-after" else (before,pin_before))

@pytest.mark.parametrize("case",["exact","derived-reporter","repaired-clean","repaired-reporter","wrong-breaker","wrong-lkg","unrelated-fault","recorded-reporter","stale","clean-before-repair"])
def test_binding_recovery_fault_is_exact_and_does_not_waive_unrelated_drift(monkeypatch,case):
    from datetime import timedelta
    monkeypatch.setattr(n,"now",lambda:NOW)
    anchor="a"*40; lkg={"complete":True,**{k:anchor for k in ("revision","host_revision","runtime_revision","mcp_revision")}}
    control={"last_known_good":{"manifest":lkg},"circuit_breaker":{"state":"open","source":"production_drift_watchdog","reason":"continuous_production_drift_detected","problem_count":1,"problem_kinds":["failed_system_unit"]}}
    recorded={"status":"drift_detected","problems":[n.RECOVERY_FAULT],"observed_at":NOW.isoformat()};evaluated=deepcopy(recorded)
    repaired=case.startswith("repaired-")
    if case=="derived-reporter":evaluated["problems"]=sorted([n.RECOVERY_FAULT,n.REPORTER_FAULT],key=lambda r:r["unit"])
    if case in ("repaired-clean","clean-before-repair"):evaluated.update(status="pass",problems=[])
    if case=="repaired-reporter":evaluated["problems"]=[n.REPORTER_FAULT]
    if case=="wrong-breaker":control["circuit_breaker"]["reason"]="unrelated"
    if case=="wrong-lkg":lkg["host_revision"]="b"*40
    if case=="unrelated-fault":evaluated["problems"].append({"kind":"failed_system_unit","unit":"ssh.service","state":"failed"})
    if case=="recorded-reporter":recorded["problems"].append(n.REPORTER_FAULT)
    if case=="stale":recorded["observed_at"]=(NOW-timedelta(seconds=181)).isoformat()
    if case in ("exact","derived-reporter","repaired-clean","repaired-reporter"):
        assert n.exact_binding_fault(control,recorded,evaluated,repaired=repaired,anchor=anchor)==evaluated["problems"]
    else:
        with pytest.raises(PermissionError):n.exact_binding_fault(control,recorded,evaluated,repaired=repaired,anchor=anchor)


V2=json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-retention-v2.json").read_bytes())


def test_verified_points_bind_successful_root_offer_and_journal(tmp_path):
    private=tmp_path/"private";private.mkdir()
    offers=private/"offers";offers.mkdir()
    transactions=private/"transactions";transactions.mkdir()
    target={"name":"jason-runtime","rollback_container_id":"a"*64,
            "rollback_image":"sha256:"+"b"*64,"rollback_revision":"c"*40}
    manifest={"release_id":"release-"+"d"*16,"scope_sha256":"e"*64,
              "targets":[target]}
    offer={"manifest":manifest}
    journal={"release_id":manifest["release_id"],"manifest_sha256":n.digest(manifest),
        "scope_sha256":manifest["scope_sha256"],"status":"outcome_recorded",
        "outcome":"production_components_verified","mutation_attempted":True,
        "original_components":{"jason-runtime":{"container_id":target["rollback_container_id"],
            "image_id":target["rollback_image"],"revision":target["rollback_revision"]}}}
    path=offers/(manifest["release_id"]+".json");path.write_text(json.dumps(offer))
    jpath=transactions/path.name;jpath.write_text(json.dumps(journal))
    host=SimpleNamespace(PRIVATE=private,trusted_directory=Mock(),
        root_json=lambda path,**kw:json.loads(path.read_bytes()),validate_staged_offer=lambda v:v)
    result=n.verified_rollback_points(host,V2)
    assert result[target["rollback_container_id"]]=={
        "role":"jason-runtime","image":target["rollback_image"],
        "revision":target["rollback_revision"],"receipt_sha256":n.digest({"offer":offer,"journal":journal})}
    journal["outcome"]="rollback_verified";jpath.write_text(json.dumps(journal))
    assert n.verified_rollback_points(host,V2)=={}
    journal["scope_sha256"]="f"*64;jpath.write_text(json.dumps(journal))
    with pytest.raises(PermissionError,match="VERIFIED_JOURNAL_SCOPE"):
        n.verified_rollback_points(host,V2)


def synthetic_tar(path, entries):
    with tarfile.open(path,"w") as archive:
        for name, data in entries:
            member=tarfile.TarInfo(name);member.size=len(data);member.mode=0o644
            archive.addfile(member,io.BytesIO(data))


def test_rootfs_fingerprint_binds_contents_and_rejects_traversal(tmp_path):
    first=tmp_path/"first.tar";second=tmp_path/"second.tar"
    synthetic_tar(first,[("etc/config",b"original"),("app/file",b"payload")])
    synthetic_tar(second,[("app/file",b"payload"),("etc/config",b"original")])
    assert n.rootfs_fingerprint(first,4096)==n.rootfs_fingerprint(second,4096)
    synthetic_tar(second,[("app/file",b"payload"),("etc/config",b"changed")])
    assert n.rootfs_fingerprint(first,4096)!=n.rootfs_fingerprint(second,4096)
    synthetic_tar(second,[("../escape",b"blocked")])
    with pytest.raises(PermissionError,match="RESTORE_TAR_PATH"):
        n.rootfs_fingerprint(second,4096)
    synthetic_tar(second,[("same",b"one"),("./same",b"two")])
    with pytest.raises(PermissionError,match="RESTORE_TAR_DUPLICATE"):
        n.rootfs_fingerprint(second,4096)


def test_saved_image_requires_original_config_id_and_all_layer_digests(tmp_path):
    import gzip
    layer=b"synthetic original filesystem layer"
    config=json.dumps({"rootfs":{"type":"layers","diff_ids":["sha256:"+n.digest(layer)]}}).encode()
    image="sha256:"+n.digest(config)
    manifest=json.dumps([{"Config":"config.json","Layers":["layer.tar.gz"]}]).encode()
    archive=tmp_path/"image.tar"
    synthetic_tar(archive,[("manifest.json",manifest),("config.json",config),
        ("layer.tar.gz",gzip.compress(layer))])
    result=n.image_archive_identity(archive,image,1024)
    assert result["image"]==image and result["layers"]==1
    with pytest.raises(PermissionError,match="IMAGE_ARCHIVE_IDENTITY"):
        n.image_archive_identity(archive,"sha256:"+"f"*64,1024)
    synthetic_tar(archive,[("manifest.json",manifest),("config.json",config),
        ("layer.tar.gz",gzip.compress(b"changed"))])
    with pytest.raises(PermissionError,match="IMAGE_ARCHIVE_LAYER_DIGEST"):
        n.image_archive_identity(archive,image,1024)


def test_v2_removal_refuses_missing_restore_or_changed_verified_points(monkeypatch,tmp_path):
    monkeypatch.setattr(n,"now",lambda:NOW)
    rows=[row(1,"10"),row(2,"11"),row(3,"12")]
    points={r["Id"]:{"role":"jason-runtime","image":r["Image"],
        "revision":r["Config"]["Labels"]["com.teamaot.jason.source_revision"],
        "receipt_sha256":"a"*64} for r in rows[1:]}
    index={r["Name"][1:]:r for r in rows}
    plan=p.choose(rows,inventory=sorted(index),maximum=3,free_slots=1,now=NOW,
                  policy=V2,verified_points=points)
    plan["before_ids"]={k:v["Id"] for k,v in index.items()}
    plan["prefixes"]=["jason-runtime-rollback-"]
    retirement=plan["retirements"][0];scope={"action":n.ACTION,"plan":plan};sha=n.digest(scope)
    approval={"scope":scope,"scope_sha256":sha,"approved_at":NOW.isoformat(),
              "owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f"}
    monkeypatch.setattr(n,"read",lambda *a,**kw:n.canonical(approval))
    monkeypatch.setattr(n,"archive_proof",lambda *a:{"rootfs":"verified"})
    command=Mock()
    monkeypatch.setattr(n,"cold_restore_proof",Mock(side_effect=PermissionError("missing cold proof")))
    with pytest.raises(PermissionError,match="missing cold proof"):
        n.retire_archived_exact({},command,vars(p),V2,tmp_path,tmp_path,
            sha,plan,retirement,lambda:None,lambda:True,verified_reader=lambda:points)
    command.assert_not_called()
    monkeypatch.setattr(n,"cold_restore_proof",Mock(return_value={"status":"verified"}))
    with pytest.raises(PermissionError,match="RETAINED_VERIFIED_EVIDENCE_CHANGED"):
        n.retire_archived_exact({},command,vars(p),V2,tmp_path,tmp_path,
            sha,plan,retirement,lambda:None,lambda:True,verified_reader=lambda:{})
    command.assert_not_called()


@pytest.mark.skipif(os.environ.get("JASON_COLD_RESTORE_DOCKER_FIXTURE")!="1",
                    reason="explicit isolated local Docker rehearsal only")
def test_actual_isolated_cold_archive_roundtrip(tmp_path):
    import subprocess,uuid
    # Use a preexisting public base image, never a production image or mounts.
    # This fixture does not start any container or contact a provider.
    command=lambda args:subprocess.check_output(args,stderr=subprocess.DEVNULL,timeout=240)
    image=command([n.DOCKER,"image","inspect","--format","{{.Id}}","python:3.12-slim"]).decode().strip()
    name="jason-cold-restore-fixture-"+uuid.uuid4().hex
    identity=None
    try:
        identity=command([n.DOCKER,"create","--name",name,"--network","none",
            "--read-only","--cap-drop","ALL","--security-opt","no-new-privileges:true",
            "--entrypoint","/bin/true",image]).decode().strip()
        info=json.loads(command([n.DOCKER,"inspect","--type","container",identity]))[0]
        assert info["Name"]=="/"+name and info["State"]["Status"]=="created"
        assert not info["Mounts"] and info["HostConfig"]["NetworkMode"]=="none"
        rootfs=tmp_path/"rootfs.tar";saved=tmp_path/"image.tar"
        n.bounded_docker_archive(["export",identity],rootfs,536870912)
        n.bounded_docker_archive(["image","save",image],saved,536870912)
        assert n.image_archive_identity(saved,image,536870912)["image"]==image
        proof=n.cold_rehearsal(rootfs,536870912,command=command,
            scope_sha=n.digest(name.encode()),target_id=identity,scratch=tmp_path)
        assert proof["status"]=="cold_filesystem_restored_verified"
        assert proof["container_started"] is False and proof["production_mounts"] is False
        print("COLD_IMAGE_AND_FILESYSTEM_ROUNDTRIP_VERIFIED",proof["filesystem"])
    finally:
        if identity:
            info=json.loads(command([n.DOCKER,"inspect","--type","container",identity]))[0]
            assert info["Id"]==identity and info["Name"]=="/"+name and info["State"]["Status"]=="created"
            command([n.DOCKER,"rm",identity])


def test_layer_bound_is_policy_and_all_layers_still_checked(tmp_path):
    import gzip
    layer=b"verified repeated historical Docker layer"
    diff="sha256:"+n.digest(layer)
    layers=["layer.tar.gz"]*151
    config=json.dumps({"rootfs":{"type":"layers","diff_ids":[diff]*151}}).encode()
    image="sha256:"+n.digest(config)
    manifest=json.dumps([{"Config":"config.json","Layers":layers}]).encode()
    archive=tmp_path/"image.tar"
    synthetic_tar(archive,[("manifest.json",manifest),("config.json",config),
        ("layer.tar.gz",gzip.compress(layer))])
    with pytest.raises(PermissionError,match="IMAGE_ARCHIVE_LAYER_COUNT"):
        n.image_archive_identity(archive,image,1024*1024)
    assert n.image_archive_identity(archive,image,1024*1024,
        maximum_layers=V2["maximum_image_layers"])["layers"]==151
    changed=json.dumps({"rootfs":{"type":"layers","diff_ids":[diff]*150+["sha256:"+"f"*64]}}).encode()
    synthetic_tar(archive,[("manifest.json",manifest),("config.json",changed),
        ("layer.tar.gz",gzip.compress(layer))])
    with pytest.raises(PermissionError,match="IMAGE_ARCHIVE_LAYER_DIGEST"):
        n.image_archive_identity(archive,"sha256:"+n.digest(changed),1024*1024,maximum_layers=512)


@pytest.fixture
def failed_retention_fixture(tmp_path,monkeypatch,fixture):
    rows,plan=fixture
    plan["prefixes"]=["jason-runtime-rollback-"]
    manifest={"release_id":"release-"+"b"*16}
    root=tmp_path/"ledger"
    prior=root/("a"*40)/manifest["release_id"]
    prior.mkdir(parents=True)
    scope={"action":n.ACTION,"plan":plan,"policy":{"candidate_sha":"a"*40},
           "release_id":manifest["release_id"],"manifest_sha256":n.digest(manifest),
           "retention_policy":POLICY,
           "installation_targets":[r["target"]["name"] for r in plan["retirements"]],
           "preserved":{}}
    approval={"scope":scope,"scope_sha256":n.digest(scope),
              "owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f","approved_at":NOW.isoformat()}
    (prior/"approval.json").write_bytes(n.canonical(approval))
    monkeypatch.setattr(n,"LEDGER",root)
    monkeypatch.setattr(n,"private_directory",lambda *a,**kw:None)
    read=n.read
    monkeypatch.setattr(n,"read",lambda path,**kw:read(path))
    def write(path,raw,mode):
        assert mode==0o400
        with path.open("xb") as stream:stream.write(raw)
    native={"write":write}
    def command(args):
        if args[1:3]==["ps","-a"] and "--filter" in args:
            return "\n".join(sorted(rows)).encode()
        if args[1]=="inspect":
            return n.canonical([rows[name] for name in args[5:]])
        if args[1:3]==["ps","-a"]:
            return "\n".join(sorted(rows)).encode()
        if args[1:3]==["image","ls"]:
            return b""
        raise AssertionError("unexpected mutation")
    return native,command,prior,manifest,rows,approval


def test_verified_failed_attempt_can_be_closed_without_removal_or_new_authority(failed_retention_fixture):
    native,command,prior,manifest,rows,approval=failed_retention_fixture
    d=approval["scope"]["plan"]["retirements"][0]["target"]
    assert n.scan_references(vars(p),[d],roots=(prior.parent,))=={d["id"]}
    result=n.reconcile_failed_retention(native,command,vars(p),prior,manifest)
    assert result["status"]=="historical_rollback_retention_aborted_before_removal"
    assert result["removed"]==0 and result["production_release_approved"] is False
    assert (prior/"approval.json").read_bytes()==n.canonical(approval)
    assert n.reconcile_failed_retention(native,command,vars(p),prior,manifest)==result
    assert n.scan_references(vars(p),[d],roots=(prior.parent,))==set()
    foreign=prior.parent/"foreign.json"
    foreign.write_bytes(n.canonical({"original_container_id":d["id"]}))
    assert n.scan_references(vars(p),[d],roots=(prior.parent,))=={d["id"]}
    result["approval_sha256"]="f"*64
    (prior/"result.json").write_bytes(n.canonical(result))
    with pytest.raises(PermissionError,match="ABORTED_RETENTION_RECEIPT"):
        n.scan_references(vars(p),[d],roots=(prior.parent,))


@pytest.mark.parametrize("fault",["missing","changed","removed_receipt","active_rehearsal"])
def test_failed_retention_reconciliation_does_not_abandon_mutated_or_unresolved_work(failed_retention_fixture,fault):
    native,command,prior,manifest,rows,approval=failed_retention_fixture
    d=approval["scope"]["plan"]["retirements"][0]["target"]
    if fault=="missing":
        rows.pop(d["name"])
    elif fault=="changed":
        rows[d["name"]]["Config"]["Env"]=["CHANGED=1"]
    elif fault=="removed_receipt":
        (prior/(d["id"]+".json")).write_text("{}")
    else:
        original=command
        def command(args):
            if args[1:3]==["image","ls"]:
                return ("jason-cold-restore-test:"+approval["scope_sha256"][:16]+"-unresolved").encode()
            return original(args)
    with pytest.raises(PermissionError):
        n.reconcile_failed_retention(native,command,vars(p),prior,manifest)
    assert not (prior/"result.json").exists()


def test_post_release_review_uses_same_verified_floor_and_references(monkeypatch,tmp_path):
    from contextlib import contextmanager
    monkeypatch.setattr(n,"now",lambda:NOW)
    monkeypatch.setattr(n,"audit_accepted",lambda:True)
    rows=[row(i,f"{day:02}") for i,day in enumerate((10,11,24,25),1)]
    names=sorted(r["Name"][1:] for r in rows)
    index={r["Name"][1:]:r for r in rows}
    manifest={"release_id":"release-"+"a"*16,"scope_sha256":"b"*64}
    actual={"release_id":manifest["release_id"]}
    journal={"status":"outcome_recorded","outcome":"production_components_verified",
             "manifest_sha256":n.digest(manifest),"scope_sha256":manifest["scope_sha256"],
             "proposed_readback":actual}
    root=tmp_path/"private";root.mkdir()
    (root/"transactions").mkdir()
    reviews=root/"retention-reviews"
    points={r["Id"]:{"role":"jason-runtime","image":r["Image"],
         "revision":r["Config"]["Labels"]["com.teamaot.jason.source_revision"],
         "receipt_sha256":"a"*64} for r in rows[2:]}
    events=[]
    @contextmanager
    def lock(m):
        assert m==manifest
        events.append("lock")
        yield
    host=SimpleNamespace(release_lock=lock,_require_current_staged_scope=lambda:None,
         _journal=lambda m:journal,guard=SimpleNamespace(host_mutation_quiescent=lambda:True))
    module=SimpleNamespace(PRIVATE=root,ROOT_STATE=root,
         root_json=lambda path:json.loads(path.read_bytes()) if path!=n.DESIRED else
         {"rollback_container_prefixes":["jason-runtime-rollback-"],"max_stopped_rollback_containers":4},
         trusted_directory=lambda path:None,root_directory=lambda path:None)
    monkeypatch.setattr(n,"all_stopped",lambda *a:(names,index))
    monkeypatch.setattr(n,"scan_references",lambda *a,**k:{rows[0]["Id"]})
    monkeypatch.setattr(n,"verified_rollback_points",lambda *a:points)
    readback=SimpleNamespace(verify_live=lambda:actual)
    def publish(path,report):
        events.append("publish")
        path.write_text(json.dumps(report))
    kw=dict(command=lambda args:pytest.fail("unexpected command"),
        readback=readback,publish=publish,review_root=reviews)
    result=n.post_release_review(host,manifest,V2,vars(p),module,**kw)
    assert result["status"]=="retention_review_required"
    assert result["proposed_batch"]==[rows[1]["Name"][1:]]
    assert result["retained"]==4 and result["retirement_authorized"] is False
    assert result["verified_retained_per_service"]=={"jason-runtime":2}
    assert result["owner_exact_approval_required"] is True
    assert n.post_release_review(host,manifest,V2,vars(p),module,**kw)["reused"] is True
    assert events==["lock","publish"]
    for path in reviews.iterdir():path.unlink()
    journal["outcome"]="recovery_required"
    with pytest.raises(PermissionError,match="TERMINAL_SCOPE"):
        n.post_release_review(host,manifest,V2,vars(p),module,**kw)
    assert not list(reviews.iterdir())
    journal["outcome"]="production_components_verified"
    host.guard.host_mutation_quiescent=lambda:False
    with pytest.raises(PermissionError,match="HEALTH"):
        n.post_release_review(host,manifest,V2,vars(p),module,**kw)
    assert not list(reviews.iterdir())


@pytest.fixture
def terminal_historical_sibling(tmp_path, monkeypatch, fixture):
    rows, original_plan = fixture
    # Synthetic IDs must have distinct 12-character prefixes, as real Docker
    # IDs do. The scanner intentionally searches both full and short IDs.
    old_ids = [item["id"] for item in original_plan["retirements"][0]["retained_siblings"]
               + [original_plan["retirements"][0]["target"]]]
    assert len(old_ids) == 2
    raw = json.dumps(original_plan)
    for old_id, prefix in zip(old_ids, ("19fdd2c3294f", "23ac4de8369b")):
        raw = raw.replace(old_id, prefix + old_id[12:])
    prior_plan = json.loads(raw)
    original = prior_plan["retirements"][0]
    sibling = original["retained_siblings"][0]
    root = tmp_path / "root-ledger"
    record = root / ("a" * 40) / ("release-" + "b" * 16)
    record.mkdir(parents=True)
    scope = {"action": n.ACTION,"policy":{"candidate_sha":"a"*40},
             "release_id":record.name,"plan":prior_plan,"retention_policy":POLICY}
    approval = {"scope":scope,"scope_sha256":n.digest(scope),
                "owner_oid":"bee80bdc-ffb0-4c50-b453-c09d4d411f5f"}
    receipt = {"status":"archived_and_retired","scope_sha256":n.digest(scope),
               "retirement":original,"archive_receipt_sha256":"d"*64}
    result = {"scope_sha256":n.digest(scope),
              "status":"historical_rollback_capacity_verified","removed":1}
    (record/"approval.json").write_bytes(n.canonical(approval))
    (record/(original["target"]["id"]+".json")).write_bytes(n.canonical(receipt))
    (record/"result.json").write_bytes(n.canonical(result))
    monkeypatch.setattr(n,"LEDGER",root)
    original_read=n.read
    # Disposable test files are owned by CI, not the Root user. Production
    # always applies native read(private=True) with Root-only custody.
    monkeypatch.setattr(n,"read",lambda path,**kwargs:original_read(path))
    return root,record,sibling,approval,result,receipt


def test_terminal_historical_sibling_remains_blocked_without_explicit_review(terminal_historical_sibling):
    root,record,sibling,approval,result,receipt=terminal_historical_sibling
    assert n.scan_references(vars(p),[sibling],roots=(root,))=={sibling["id"]}
    proof={}
    assert n.scan_references(vars(p),[sibling],roots=(root,),
                             historical_successor_review=proof)==set()
    assert len(proof[sibling["id"]])==2
    assert {Path(x["record"]).name for x in proof[sibling["id"]]}=={
        "approval.json",receipt["retirement"]["target"]["id"]+".json"}
    assert all(x["approval_sha256"]==n.digest(n.canonical(approval))
               and x["result_sha256"]==n.digest(n.canonical(result))
               for x in proof[sibling["id"]])


@pytest.mark.parametrize("fault",[
    "unresolved","wrong_owner","bad_scope","missing_archive_receipt",
    "foreign_receipt","unrelated_reference","same_container_predecessor"])
def test_historical_sibling_never_exempts_unverified_or_foreign_references(
        terminal_historical_sibling,fault):
    root,record,sibling,approval,result,receipt=terminal_historical_sibling
    old=receipt["retirement"]["target"]["id"]
    if fault=="unresolved":
        (record/"result.json").unlink()
    elif fault=="wrong_owner":
        approval["owner_oid"]="foreign"
        (record/"approval.json").write_bytes(n.canonical(approval))
    elif fault=="bad_scope":
        approval["scope_sha256"]="f"*64
        (record/"approval.json").write_bytes(n.canonical(approval))
    elif fault=="missing_archive_receipt":
        (record/(old+".json")).unlink()
    elif fault=="foreign_receipt":
        receipt["status"]="planned"
        (record/(old+".json")).write_bytes(n.canonical(receipt))
    elif fault=="unrelated_reference":
        (root/"external.json").write_bytes(n.canonical({"live_rollback_id":sibling["id"]}))
    elif fault=="same_container_predecessor":
        receipt["retirement"]["target"]["id"]=sibling["id"]
        (record/(old+".json")).write_bytes(n.canonical(receipt))
        approval["scope"]["plan"]["retirements"][0]["target"]["id"]=sibling["id"]
        approval["scope_sha256"]=n.digest(approval["scope"])
        (record/"approval.json").write_bytes(n.canonical(approval))
        result["scope_sha256"]=approval["scope_sha256"]
        (record/"result.json").write_bytes(n.canonical(result))
    review={}
    if fault in ("wrong_owner","bad_scope","missing_archive_receipt","foreign_receipt"):
        with pytest.raises(PermissionError):
            n.scan_references(vars(p),[sibling],roots=(root,),historical_successor_review=review)
    else:
        assert n.scan_references(vars(p),[sibling],roots=(root,),
                                 historical_successor_review=review)=={sibling["id"]}
        if fault == "same_container_predecessor":
            assert review=={}  # Never proposes retiring its own predecessor.


def test_retained_sibling_review_rejects_audit_and_active_reference(tmp_path,fixture):
    _,plan=fixture
    sibling=plan["retirements"][0]["retained_siblings"][0]
    root=tmp_path/"audit-journal"
    root.mkdir()
    (root/"approval.json").write_bytes(n.canonical({
        "historical_retained_sibling":sibling["id"]}))
    report={}
    assert n.scan_references(vars(p),[sibling],roots=(root,),
                             historical_successor_review=report)=={sibling["id"]}
    assert report=={}


@pytest.mark.parametrize("fault",["none","archived_bytes_changed","archive_unavailable"])
def test_historical_successor_requires_old_archive_independent_readback(
        terminal_historical_sibling,monkeypatch,fault):
    root,record,sibling,approval,result,receipt=terminal_historical_sibling
    proposals={}
    assert n.scan_references(vars(p),[sibling],roots=(root,),historical_successor_review=proposals)==set()
    bound=proposals[sibling["id"]]
    prior_archive={"metadata_sha256":"a"*64,"rootfs":{"sha256":"c"*64}}
    receipt["archive_receipt_sha256"]=n.digest(prior_archive)
    old=receipt["retirement"]["target"]["id"]
    (record/(old+".json")).write_bytes(n.canonical(receipt))
    proposals={}
    n.scan_references(vars(p),[sibling],roots=(root,),historical_successor_review=proposals)
    bound=proposals[sibling["id"]]
    monkeypatch.setattr(n,"ARCHIVE",root/"archives")
    old_archive_path=root/"archives"/record.relative_to(root)/old
    if fault=="archive_unavailable":
        def missing(*args,**kwargs):raise PermissionError("archived original missing")
        monkeypatch.setattr(n,"archive_proof",missing)
    else:
        observed=prior_archive if fault=="none" else {"metadata_sha256":"f"*64}
        monkeypatch.setattr(n,"archive_proof",lambda *args,**kwargs:observed)
    if fault=="none":
        n.verify_historical_predecessor_archives({},vars(p),bound)
    else:
        with pytest.raises(PermissionError):
            n.verify_historical_predecessor_archives({},vars(p),bound)


def test_historical_successor_recheck_rejects_additional_live_id_reference(
        terminal_historical_sibling,monkeypatch):
    root,record,sibling,approval,result,receipt=terminal_historical_sibling
    proof={}
    assert n.scan_references(vars(p),[sibling],roots=(root,),historical_successor_review=proof)==set()
    monkeypatch.setattr(n,"REFERENCE_ROOTS",(root,))
    bound=sorted(proof[sibling["id"]],key=lambda x:x["record"])
    n.verify_historical_successor_references(vars(p),sibling,root/"future-exact-approval",bound)
    (root/"live_dependency.json").write_bytes(n.canonical({"active_container_id":sibling["id"]}))
    with pytest.raises(PermissionError,match="HISTORICAL_SUCCESSOR_REFERENCES_CHANGED"):
        n.verify_historical_successor_references(vars(p),sibling,root/"future-exact-approval",bound)


@pytest.mark.parametrize("existing,capacity,requested,expected",[
    (3,3,1,1), (3,3,2,2), (3,4,2,1), (3,3,3,3)])
def test_successor_selection_retires_only_needed_slots(existing,capacity,requested,expected):
    names=[f"rollback-{i:02d}" for i in range(existing)]
    reviewed={"maximum":capacity,"before_names":names,
              "retirements":[{"target":{"name":name}} for name in names]}
    selected=n.restrict_to_required_retirements(reviewed,names,requested)
    assert len(selected["retirements"])==expected
    assert selected["after_names"]==names[expected:]
    assert len(selected["after_names"])+requested<=capacity
    assert reviewed["retirements"]!=selected["retirements"] or expected==existing


@pytest.mark.parametrize("existing,capacity,requested",[
    (2,3,1), (3,3,0), (3,3,7), (3,3,4)])
def test_successor_selection_cannot_overdelete_or_overallocate(existing,capacity,requested):
    names=[f"rollback-{i:02d}" for i in range(existing)]
    plan={"maximum":capacity,"before_names":names,"retirements":
          [{"target":{"name":names[0]}}]}
    with pytest.raises(PermissionError):
        n.restrict_to_required_retirements(plan,names,requested)


@pytest.fixture
def completed_retention_release(tmp_path):
    """Fake exact completed release: identity changes after promotion are normal."""
    old="1"*64;live="2"*64
    old_image="sha256:"+"3"*64; new_image="sha256:"+"4"*64
    old_revision="5"*40;new_revision="6"*40
    release="release-"+new_revision[:16]
    name="jason-mcp-pilot"
    target={"name":name,"projection":"pilot","candidate_image":new_image,
            "rollback_image":old_image,"rollback_revision":old_revision,
            "rollback_container_id":old}
    manifest={"schema_version":"3.0","release_id":release,
              "scope_sha256":"7"*64,"targets":[target],
              "projections":{"pilot":{"candidate_sha":new_revision}}}
    current={"container_id":live,"image_id":new_image,"revision":new_revision}
    other={"container_id":"8"*64,"image_id":"sha256:"+"9"*64,"revision":"a"*40}
    components={name:current,"jason-runtime":other}
    actual={"schema_version":"3.0","release_id":release,"components":components}
    previous={"container_id":old,"image_id":old_image,"revision":old_revision}
    journal={"status":"outcome_recorded","outcome":"production_components_verified",
             "release_id":release,"manifest_sha256":n.digest(manifest),
             "scope_sha256":manifest["scope_sha256"],"mutation_attempted":True,
             "proposed_readback":actual,"original_components":{name:previous},
             "candidate_configs":{name:"cfg-verified"}}
    root=tmp_path/"private"
    transactions=root/"coordinated"/"transactions"
    transactions.mkdir(parents=True)
    legacy=root/"transactions";legacy.mkdir()
    current_path=transactions/(release+".json")
    current_path.write_bytes(n.canonical(journal))
    profile={"review":"exact"};review="b"*40
    rollback_name="jason-mcp-pilot-rollback-scoped-"+new_revision[:12]
    retained={"Id":old,"Name":"/"+rollback_name,"Image":old_image,
              "State":{"Status":"exited"}}
    live_container={"Id":live,"fp":"cfg-verified"}
    host=SimpleNamespace(active_profile=profile,active_review_sha=review,
        _bound=lambda m:None, _locked=lambda:None,
        _require_current_staged_scope=lambda:None,
        _journal=lambda m:journal,
        _journal_path=lambda m:current_path,
        _rollback_name=lambda role,m:rollback_name,
        _frozen=lambda m:{"release_policy_sha256":"c"*64},
        previous_readback=None, original_components=None,original_configs=None,
        freeze_before=None)
    module=SimpleNamespace(PRIVATE=root/"coordinated",ROOT_STATE=root,
        active_staged_offer=lambda:{"manifest":manifest,"profile":profile,"review_source_sha":review},
        readback=SimpleNamespace(verify_live=lambda:actual,inspect_components=lambda:components),
        root_json=lambda path:json.loads(path.read_bytes()),
        required_container=lambda role:live_container,
        config_fingerprint=lambda row:row["fp"],
        inspect_container=lambda name:retained if name==rollback_name else None,
        RESOLVED={"production_components_verified","rollback_verified","failed_before_mutation"})
    return SimpleNamespace(host=host,module=module,manifest=manifest,journal=journal,
                           actual=actual,components=components,retained=retained,
                           live_container=live_container,current_path=current_path,root=root)


def test_terminal_retention_uses_completed_source_not_predeployment_identity(completed_retention_release):
    t=completed_retention_release
    result=n.verify_terminal_coordinated_release(t.host,t.manifest,t.module)
    assert result==t.actual
    assert t.host.previous_readback==t.actual
    assert t.host.original_components==t.components
    assert t.host.original_configs=={"jason-mcp-pilot":"cfg-verified"}
    assert t.host.freeze_before=={"release_policy_sha256":"c"*64}


@pytest.mark.parametrize("fault,expected",[
    ("outcome_pending","TERMINAL_APPROVED_RELEASE_NOT_VERIFIED"),
    ("wrong_manifest","TERMINAL_APPROVED_RELEASE_NOT_VERIFIED"),
    ("failed_mutation","TERMINAL_APPROVED_RELEASE_NOT_VERIFIED"),
    ("foreign_live_readback","TERMINAL_COMPONENT_READBACK_CHANGED"),
    ("changed_live_image","TERMINAL_TARGET_NOT_PROMOTED"),
    ("rollback_is_live","TERMINAL_TARGET_NOT_PROMOTED"),
    ("absent_release_rollback","TERMINAL_CURRENT_RELEASE_ROLLBACK_NOT_RETAINED"),
    ("changed_rollback_image","TERMINAL_CURRENT_RELEASE_ROLLBACK_NOT_RETAINED"),
    ("changed_live_config","TERMINAL_TARGET_CONFIG_CHANGED"),
    ("unresolved_parallel","TERMINAL_OTHER_RELEASE_UNRESOLVED"),
    ("tampered_sealed_journal","TERMINAL_ROOT_JOURNAL_CHANGED"),
    ("foreign_active_offer","TERMINAL_ACTIVE_OFFER_CHANGED")])
def test_terminal_retention_rejects_unverified_promotion_facts(completed_retention_release,fault,expected):
    t=completed_retention_release
    if fault=="outcome_pending": t.journal["outcome"]="recovery_required"
    elif fault=="wrong_manifest": t.journal["manifest_sha256"]="f"*64
    elif fault=="failed_mutation": t.journal["mutation_attempted"]=False
    elif fault=="foreign_live_readback":t.actual["release_id"]="release-"+"d"*16
    elif fault=="changed_live_image":
        t.components["jason-mcp-pilot"]["image_id"]="sha256:"+"e"*64
    elif fault=="rollback_is_live":
        t.components["jason-mcp-pilot"]["container_id"]=t.retained["Id"]
    elif fault=="absent_release_rollback":
        t.module.inspect_container=lambda name:None
    elif fault=="changed_rollback_image":t.retained["Image"]="sha256:"+"e"*64
    elif fault=="changed_live_config":t.live_container["fp"]="foreign"
    elif fault=="unresolved_parallel":
        other=t.root/"transactions"/('release-'+"f"*16+".json")
        other.write_bytes(n.canonical({"outcome":"pending"}))
    elif fault=="tampered_sealed_journal":
        t.current_path.write_bytes(n.canonical({"outcome":"fraud"}))
    elif fault=="foreign_active_offer":
        t.module.active_staged_offer=lambda:{"manifest":{}}
    with pytest.raises(PermissionError,match=expected):
        n.verify_terminal_coordinated_release(t.host,t.manifest,t.module)


def test_current_completed_active_offer_requires_terminal_live_identity(tmp_path):
    release="release-"+"a"*16
    manifest={"schema_version":"3.0","release_id":release,"scope_sha256":"b"*64}
    offer={"manifest":manifest,"profile":{"source":"reviewed"}}
    live={"schema_version":"3.0","release_id":release,"components":{"jason-mcp-pilot":{"image_id":"sha256:"+"c"*64}}}
    journal={"status":"outcome_recorded","release_id":release,
             "manifest_sha256":n.digest(manifest),"scope_sha256":manifest["scope_sha256"],
             "outcome":"production_components_verified","mutation_attempted":True,
             "proposed_readback":live}
    ledger=tmp_path/"transactions";ledger.mkdir()
    filename=ledger/(release+".json");filename.write_bytes(n.canonical(journal))
    host=SimpleNamespace(active_staged_offer=lambda:offer,PRIVATE=tmp_path,
                         root_json=lambda path:json.loads(path.read_bytes()),
                         readback=SimpleNamespace(verify_live=lambda:live))
    with pytest.raises(PermissionError,match="ACTIVE_OFFER_EXISTS"):
        n.completed_active_offer(host,release)
    good=n.completed_active_offer(host,release,allow_current_terminal=True)
    assert good=={"release_id":release,"offer_sha256":n.digest(offer),
                  "journal_sha256":n.digest(journal),"outcome":"production_components_verified"}
    assert filename.read_bytes()==n.canonical(journal)


@pytest.mark.parametrize("fault,expected",[
    ("pending","CURRENT_OFFER_NOT_VERIFIED_TERMINAL"),
    ("rollback_only","CURRENT_OFFER_NOT_VERIFIED_TERMINAL"),
    ("no_mutation","CURRENT_OFFER_NOT_VERIFIED_TERMINAL"),
    ("invalid_scope","ACTIVE_OFFER_UNRESOLVED"),
    ("wrong_candidate","CURRENT_OFFER_LIVE_READBACK_CHANGED"),
    ("changed_live_release","CURRENT_OFFER_LIVE_READBACK_CHANGED"),
    ("missing_record","ACTIVE_OFFER_UNRESOLVED")])
def test_current_offer_rejects_unverified_terminal_history(tmp_path,fault,expected):
    release="release-"+"b"*16
    manifest={"release_id":release,"scope_sha256":"c"*64}
    offer={"manifest":manifest}
    live={"release_id":release,"components":{"jason-mcp-pilot":{"image_id":"sha256:"+"d"*64}}}
    journal={"status":"outcome_recorded","release_id":release,
             "manifest_sha256":n.digest(manifest),"scope_sha256":manifest["scope_sha256"],
             "outcome":"production_components_verified","mutation_attempted":True,
             "proposed_readback":live}
    if fault=="pending":journal["status"]="attempt_started"
    elif fault=="rollback_only":journal["outcome"]="rollback_verified"
    elif fault=="no_mutation":journal["mutation_attempted"]=False
    elif fault=="invalid_scope":journal["scope_sha256"]="e"*64
    elif fault=="wrong_candidate":journal["proposed_readback"]={"release_id":release,"components":{}}
    elif fault=="changed_live_release":live={"release_id":"release-"+"f"*16,"components":live["components"]}
    path=tmp_path/"transactions";path.mkdir()
    f=path/(release+".json")
    if fault!="missing_record":f.write_bytes(n.canonical(journal))
    host=SimpleNamespace(active_staged_offer=lambda:offer,PRIVATE=tmp_path,
                         root_json=lambda p:json.loads(p.read_bytes()),
                         readback=SimpleNamespace(verify_live=lambda:live))
    with pytest.raises(PermissionError,match=expected):
        n.completed_active_offer(host,release,allow_current_terminal=True)


def test_current_terminal_offer_does_not_waive_foreign_active_offer(tmp_path):
    requested="release-"+"c"*16
    active="release-"+"d"*16
    manifest={"release_id":active,"scope_sha256":"e"*64}
    offer={"manifest":manifest};journal={"release_id":active,"manifest_sha256":n.digest(manifest),
            "scope_sha256":manifest["scope_sha256"],"outcome":"failed_before_mutation"}
    path=tmp_path/"transactions";path.mkdir();(path/(active+".json")).write_bytes(n.canonical(journal))
    host=SimpleNamespace(active_staged_offer=lambda:offer,PRIVATE=tmp_path,
                         root_json=lambda p:json.loads(p.read_bytes()))
    actual=n.completed_active_offer(host,requested,allow_current_terminal=True)
    assert actual["release_id"]==active and actual["outcome"]=="failed_before_mutation"
    with pytest.raises(PermissionError,match="ACTIVE_OFFER_EXISTS"):
        n.completed_active_offer(host,active)


def test_terminal_reconcile_cannot_abandon_unexpired_approval(failed_retention_fixture,monkeypatch):
    from datetime import timedelta
    native,command,prior,manifest,rows,approval=failed_retention_fixture
    original=(prior/'approval.json').read_bytes()
    with pytest.raises(PermissionError,match='FAILED_RETENTION_APPROVAL_NOT_EXPIRED'):
        n.reconcile_failed_retention(native,command,vars(p),prior,manifest,require_expired=True)
    assert not (prior/'result.json').exists()
    monkeypatch.setattr(n,'now',lambda:NOW+timedelta(hours=9))
    result=n.reconcile_failed_retention(native,command,vars(p),prior,manifest,require_expired=True)
    assert result['removed']==0 and (prior/'approval.json').read_bytes()==original
    assert n.reconcile_failed_retention(native,command,vars(p),prior,manifest,require_expired=True)==result


@pytest.mark.parametrize("doc", [
    {"schema_version": "1.0", "production_freeze": False},
    {"schema_version": "1.0", "production_freeze": False,
     "release_approval_channel": "signed_teams_owner_only"},
])
def test_retention_accepts_only_two_reviewed_unfrozen_release_channel_configs(doc):
    # Existing historic and new signed Teams channel both remain read-only
    # release states; neither creates a new promotion or retirement approval.
    assert n.validate_unfrozen_release_channel(json.dumps(doc).encode()) == doc


@pytest.mark.parametrize("invalid", [
    {"schema_version": "1.0", "production_freeze": True},
    {"schema_version": "1.0", "production_freeze": True,
     "release_approval_channel": "signed_teams_owner_only"},
    {"schema_version": "1.0", "production_freeze": False,
     "release_approval_channel": "legacy_oauth_owner"},
    {"schema_version": "1.0", "production_freeze": False,
     "release_approval_channel": "any_other_channel"},
    {"schema_version": "1.0", "production_freeze": False,
     "release_approval_channel": "signed_teams_owner_only", "extra": True},
    {"schema_version": "2.0", "production_freeze": False,
     "release_approval_channel": "signed_teams_owner_only"},
    {"schema_version": "1.0", "production_freeze": 0},
    {"schema_version": "1.0", "production_freeze": "false"},
    {"schema_version": "1.0", "release_approval_channel": "signed_teams_owner_only"},
    {"production_freeze": False},
    {}, [], True, None,
])
def test_retention_denies_foreign_or_mutating_release_channel_config(invalid):
    with pytest.raises(PermissionError, match="ROLLBACK_RETENTION_NATIVE_FREEZE_POLICY"):
        n.validate_unfrozen_release_channel(json.dumps(invalid).encode())


@pytest.mark.parametrize("bad", [b"", b"{", b"NaN", b"not-json"])
def test_retention_denies_unparseable_release_policy(bad):
    with pytest.raises(PermissionError, match="ROLLBACK_RETENTION_NATIVE_FREEZE_POLICY"):
        n.validate_unfrozen_release_channel(bad)


def test_retention_denies_duplicate_signed_channel_keys():
    for raw in (
        b'{"schema_version":"1.0","production_freeze":false,"production_freeze":false}',
        b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only","release_approval_channel":"legacy_oauth_owner"}',
    ):
        with pytest.raises(PermissionError, match="ROLLBACK_RETENTION_NATIVE_FREEZE_POLICY"):
            n.validate_unfrozen_release_channel(raw)
