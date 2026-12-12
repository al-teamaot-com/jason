"""Root spool security with disposable paths; never access production state."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest
from tools import owner_objective_root_worker as worker


@pytest.fixture
def queue(tmp_path, monkeypatch):
    spool, private = tmp_path / "spool", tmp_path / "private"
    spool.mkdir(mode=0o755); private.mkdir(mode=0o700)
    for name, mode in (("requests",0o700), ("results",0o755), ("processed",0o700)):
        (spool/name).mkdir(mode=mode)
    calls = []
    monkeypatch.setattr(worker, "process", lambda m,c,p: calls.append(m) or {"verified": True})
    context = (None,None,None,None,lambda x:json.dumps(x).encode())
    def submit(raw):
        identifier=sha256(raw).hexdigest()
        path=spool/"requests"/(identifier+".json")
        path.write_bytes(raw); path.chmod(0o600)
        return path
    def drain():
        return worker.drain_one({}, context, spool=spool, private=private,
            request_uid=os.geteuid(), result_uid=os.geteuid())
    return spool, private, calls, submit, drain


def test_one_request_is_archived_and_exact_replay_does_not_execute_again(queue):
    spool,_,calls,submit,drain=queue
    path=submit(b'{"operation":"test"}')
    assert drain() and not path.exists()
    assert (spool/"processed"/path.name).read_bytes()==b'{"operation":"test"}'
    submit(b'{"operation":"test"}')
    assert drain() and len(calls)==1
    assert not drain()


def test_bounded_root_spool_drains_63_signed_receipts_in_one_service_start(queue):
    # A DirectoryNotEmpty path unit has a five-start rate limit. A one-packet
    # worker previously left a large receipt backlog and disabled the watcher.
    spool, _, calls, submit, drain = queue
    originals = [json.dumps({"operation": "receipt", "observation_id": i}).encode()
                 for i in range(63)]
    names = [submit(raw).name for raw in originals]
    assert drain() is True
    assert len(calls) == 63
    assert not list((spool / "requests").iterdir())
    assert {p.name for p in (spool / "results").iterdir()} == set(names)
    assert {p.name for p in (spool / "processed").iterdir()} == set(names)
    assert drain() is False
    submit(originals[0])
    assert drain() is True
    assert len(calls) == 63  # duplicate signed packet is result-readback, not replay


def test_root_spool_over_128_still_fails_closed_before_processing(queue):
    spool, _, calls, submit, drain = queue
    for i in range(129):
        submit(json.dumps({"operation": "receipt", "observation_id": i}).encode())
    with pytest.raises(PermissionError, match="QUEUE_OVER_LIMIT"):
        drain()
    assert not calls and len(list((spool / "requests").iterdir())) == 129


@pytest.mark.parametrize("raw",[b'{bad-json',b'[]',b'null'])
def test_malformed_packet_is_bounded_denial_and_does_not_poison_queue(queue,raw):
    spool,_,calls,submit,drain=queue
    path=submit(raw)
    assert drain() and not calls
    result=json.loads((spool/"results"/path.name).read_bytes())
    assert result["status"]=="denied" and result["execution_state"]=="not_started"
    assert not path.exists()


def test_prior_result_wrong_permissions_cannot_suppress_execution(queue):
    spool,_,calls,submit,drain=queue
    path=submit(b'{"operation":"test"}')
    prior=spool/"results"/path.name
    prior.write_text("{}");prior.chmod(0o666)
    with pytest.raises(PermissionError,match="FILE_IDENTITY"):
        drain()
    assert not calls and path.exists()


def test_result_symlink_cannot_write_outside_held_root_directory(queue,tmp_path):
    spool,_,calls,submit,drain=queue
    path=submit(b'{"operation":"test"}')
    victim=tmp_path/"victim";victim.write_text("preserve")
    (spool/"results"/path.name).symlink_to(victim)
    with pytest.raises(OSError):
        drain()
    assert victim.read_text()=="preserve" and not calls


def test_hardlinked_packet_is_rejected_before_processing(queue):
    spool,private,calls,submit,drain=queue
    path=submit(b'{"operation":"test"}')
    os.link(path, private/"hardlink")
    with pytest.raises(PermissionError,match="FILE_IDENTITY"):
        drain()
    assert not calls


def test_foreign_archive_is_not_accepted_as_exact_replay(queue):
    spool,_,calls,submit,drain=queue
    path=submit(b'{"operation":"test"}')
    prior=spool/"processed"/path.name
    prior.write_text("different");prior.chmod(0o400)
    with pytest.raises(PermissionError,match="ARCHIVE_CHANGED"):
        drain()
    assert path.exists()


def test_dirfd_writer_stays_with_original_directory_after_parent_rename(tmp_path):
    parent=tmp_path/"parent"; parent.mkdir()
    directory=parent/"results";directory.mkdir()
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        parent.rename(tmp_path/"before")
        parent.mkdir();(parent/"results").mkdir()
        worker.put_at(fd,"receipt.json",b"bound",0o444)
        assert (tmp_path/"before/results/receipt.json").read_bytes()==b"bound"
        assert not (parent/"results/receipt.json").exists()
    finally:
        os.close(fd)


@pytest.mark.parametrize("altered", [False, True])
def test_root_staging_accepts_later_parent_only_for_registered_exact_template(monkeypatch,altered):
    from types import SimpleNamespace
    approval="planapproval-objective-"+"2"*32
    args={"component_id":"documentation-publisher","candidate_sha":"a"*40}
    material={"requests":[{"capability_name":name,"arguments":dict(args)}
        for name in ("release.documentation.publisher.restore","release.documentation.publisher.verify")]}
    if altered:material["requests"][1]["arguments"]["candidate_sha"]="b"*40
    preflights=[]
    class Store:
        def stage(self,**kwargs):
            assert kwargs["approval_id"]==approval
            candidate={"approval_id":approval,"material":kwargs["material"]}
            if not kwargs["native_preflight"](candidate):raise PermissionError("REGISTERED_TEMPLATE_CHANGED")
            return {"approval_id":approval,"plan_fingerprint":"c"*64,"card_instance_challenge":"d"*48}
    actions=SimpleNamespace(manifest={"step_arguments":args},
                            preflight=lambda:preflights.append(True) or True)
    monkeypatch.setattr(worker,"root_read",lambda *a:b'{"ready":true,"source_sha":"source"}')
    config={"activation_path":"/unused","source_sha":"source","requester_identity_id":"jason-service",
            "campaign_approval_id":"planapproval-objective-"+"1"*32}
    ports={"policy_digest":"e"*64,"allowed_components":frozenset({"documentation-publisher"})}
    message={"schema_version":"1.0","operation":"stage","approval_id":approval,"material":material}
    if altered:
        with pytest.raises(PermissionError,match="TEMPLATE_CHANGED"):
            worker.process(message,config,(Store(),actions,ports,None,None))
        assert not preflights
    else:
        assert worker.process(message,config,(Store(),actions,ports,None,None))["approval_id"]==approval
        assert preflights==[True]


@pytest.fixture
def receipt_queue(queue):
    """I/O selector unit fixture; composed tests use the real signed Root store."""
    from types import SimpleNamespace
    spool, private, calls, submit, _ = queue
    receipt = dict(approval_id="planapproval-objective-" + "a" * 32,
                   step_index=0, signed_envelope={"original": "signed-envelope"})
    verified = []
    store = SimpleNamespace(historical_native_claim=lambda **kw:
        verified.append(kw) or ({"approval_id": receipt["approval_id"]}, None))
    ports = dict(authenticator=object(), allowed_machine_identities=frozenset({"gateway"}))
    context = (store, None, ports, None, lambda row: json.dumps(row).encode())
    packet = dict(schema_version="1.0", operation="receipt", observation_id="b" * 32, **receipt)
    def drain(selector=receipt):
        return worker.drain_one({}, context, spool=spool, private=private,
            request_uid=os.geteuid(), result_uid=os.geteuid(), receipt=selector)
    return spool, calls, submit, drain, receipt, packet, verified


def test_exact_receipt_uses_normal_result_archive_and_replay(receipt_queue):
    spool, calls, submit, drain, receipt, packet, verified = receipt_queue
    raw = json.dumps(packet).encode()
    path = submit(raw)
    assert drain()
    assert calls == [packet]
    assert (spool / "processed" / path.name).read_bytes() == raw
    result = json.loads((spool / "results" / path.name).read_bytes())
    assert result == {"request_id": path.stem, "status": "succeeded", "result": {"verified": True}}
    assert verified[0]["approval_id"] == receipt["approval_id"]
    assert verified[0]["signed_envelope"] == receipt["signed_envelope"]
    submit(raw)
    assert drain() and calls == [packet]


@pytest.mark.parametrize("fault", ["approval", "step", "execute", "readback", "envelope", "extra", "malformed"])
def test_selective_receipt_preserves_every_foreign_packet(receipt_queue, fault):
    from copy import deepcopy
    spool, calls, submit, drain, receipt, packet, _ = receipt_queue
    foreign = deepcopy(packet)
    if fault == "approval": foreign["approval_id"] = "planapproval-objective-" + "c" * 32
    elif fault == "step": foreign["step_index"] = 1
    elif fault in ("execute", "readback"): foreign["operation"] = fault
    elif fault == "envelope": foreign["signed_envelope"]["original"] = "different"
    elif fault == "extra": foreign["caller_allowed"] = True
    raw = b"invalid-json" if fault == "malformed" else json.dumps(foreign).encode()
    path = submit(raw)
    assert drain() is False and calls == []
    assert path.read_bytes() == raw
    assert not list((spool / "results").iterdir())
    assert not list((spool / "processed").iterdir())


def test_foreign_insert_at_dispatcher_listing_cannot_replace_selected_receipt(receipt_queue, monkeypatch):
    spool, calls, submit, drain, receipt, packet, _ = receipt_queue
    own = submit(json.dumps(packet).encode())
    original = worker.os.listdir
    inserted = []
    def listing(fd):
        if isinstance(fd, int) and not inserted:
            # This packet did not exist when the native caller selected its
            # original receipt. Selection is checked again on the read bytes.
            foreign = dict(packet, operation="execute")
            inserted.append(submit(json.dumps(foreign).encode()))
        return original(fd)
    monkeypatch.setattr(worker.os, "listdir", listing)
    assert drain() and calls == [packet]
    assert not own.exists() and inserted[0].exists()
    assert not (spool / "processed" / inserted[0].name).exists()
    assert not (spool / "results" / inserted[0].name).exists()


@pytest.mark.parametrize("selector", [{}, {"approval_id": "foreign", "step_index": 0, "signed_envelope": {}},
    {"approval_id": "planapproval-" + "a" * 32, "step_index": True, "signed_envelope": {}},
    {"approval_id": "planapproval-" + "a" * 32, "step_index": 0, "signed_envelope": {}, "operation": "execute"}])
def test_selective_receipt_rejects_unbounded_selector_before_queue(receipt_queue, selector):
    spool, calls, submit, drain, *_ = receipt_queue
    path = submit(b'{"operation":"foreign"}')
    with pytest.raises(PermissionError, match="EXACT_RECEIPT_SELECTOR"):
        drain(selector)
    assert path.exists() and calls == []
    assert not list((spool / "results").iterdir())
