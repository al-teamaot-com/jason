"""Native Root anchor rotation: schema, trust, transaction and recovery."""
import contextlib
import json
from pathlib import Path
import os
import stat
import subprocess
import sys
from unittest import mock
import pytest

from tools import owner_objective_anchor_rotation as r


@pytest.fixture()
def plan_state():
    old = "1" * 40
    candidate = "2" * 40
    names = ("tools/owner_objective_current_install.py",
             "tools/owner_objective_manual_revalidation.py")
    src = {names[0]: b"x = 3\n", names[1]: b"y = 2\n"}
    original = {r.ANCHOR / names[0]: b"x = 1\n",
                r.ANCHOR / names[1]: b"y = 2\n"}
    pins = {"schema_version": "1.0", "source_sha": old,
            "files_sha256": {n: r.digest(original[r.ANCHOR / n])
                             for n in names}}
    original[r.PINS] = r.canonical(pins)
    def read(path, mode):
        return original[path]
    def source(sha, filename):
        assert sha == candidate
        return src[filename]
    plan = r.build_plan(pins, candidate, names, source, read)
    return plan, original, pins, names, src


def test_plan_updates_only_installed_pinned_modules_and_pin_last(plan_state):
    p, before, pins, names, src = plan_state
    assert p.scope_sha256 == r.digest(r.canonical(p.scope()))
    assert len(p.images) == 2
    assert p.images[0].path == r.ANCHOR / names[0]
    assert p.images[1].path == r.PINS
    assert p.images[0].mode == 0o444 and p.images[1].mode == 0o400
    assert json.loads(p.images[-1].after)["source_sha"] == "2"*40
    assert p.scope()["production_application_mutations_allowed"] is False
    assert p.scope()["breaker_mutations_allowed"] is False
    assert p.scope()["new_files_allowed"] is False
    r.check_images(p, lambda path, mode: before[path])


def test_plan_rejects_foreign_source_pin_even_when_file_bytes_are_plausible(plan_state):
    _, before, pins, names, src = plan_state
    forged = json.loads(json.dumps(pins))
    forged["files_sha256"][names[0]] = "f"*64
    with pytest.raises(r.RotationDenied, match="PIN_CHANGED"):
        r.build_plan(forged,"2"*40,names,lambda sha,n:src[n],
                     lambda path, mode:before[path])


@pytest.mark.parametrize("bad", [
    "tools/../tools/owner_objective_current_install.py",
    "/etc/shadow",
    "docs/owner_objective_current_install.py",
    "tools/existing.txt",
    "other/owner_objective_current_install.py",
])
def test_plan_rejects_arbitrary_root_destinations(plan_state,bad):
    _, old, pins, names, src = plan_state
    pins = dict(pins,files_sha256={bad:r.digest(b"x = 1\n")})
    with pytest.raises(r.RotationDenied):
        r.build_plan(pins,"2"*40,(bad,),lambda *args:b"x = 2\n",
                     lambda path,mode:b"x = 1\n")


def test_plan_denies_unreviewed_extra_pinned_files(plan_state):
    _, old, pins, names, src = plan_state
    with pytest.raises(r.RotationDenied,match="EXISTING_PIN_CLOSURE"):
        r.build_plan(pins,"2"*40,names+("tools/foreign.py",),
                     lambda sha,n:b"z=1\n",lambda path,mode:old[path])


def test_plan_denies_invalid_python_before_any_effect(plan_state):
    _, old, pins, names, src = plan_state
    with pytest.raises(SyntaxError):
        r.build_plan(pins,"2"*40,names,
                     lambda sha,n:b"if True:\n",lambda path,mode:old[path])


def test_plan_denies_noop_rollover(plan_state):
    _, old, pins, names, src = plan_state
    with pytest.raises(r.RotationDenied,match="NO_SOURCE_CHANGE"):
        r.build_plan(pins,"2"*40,names,
                     lambda sha,n:old[r.ANCHOR/n],
                     lambda path,mode:old[path])


def test_plan_denies_mismatched_pin_document(plan_state):
    _, old, pins, names, src = plan_state
    old = dict(old)
    old[r.PINS] = b"{}"
    with pytest.raises(r.RotationDenied,match="PIN_RECORD_CHANGED"):
        r.build_plan(pins,"2"*40,names,
                     lambda sha,n:src[n],lambda path,mode:old[path])


def test_plan_denies_root_targets_added_after_source_review(plan_state):
    p, original, pins, names, src = plan_state
    original = dict(original)
    original[p.images[0].path] = b"tampered\n"
    with pytest.raises(r.RotationDenied,match="BEFORE_CHANGED"):
        r.check_images(p,lambda path,mode:original[path])


def test_root_bootstrap_is_never_executable_from_user_checkout():
    with pytest.raises(r.RotationDenied,match="UNTRUSTED_ENTRYPOINT"):
        r.verify_enrolled_entry()


def test_root_bootstrap_cli_from_source_fails_before_scope_or_network():
    path=Path(r.__file__)
    child=subprocess.run(["/usr/bin/python3","-I","-B",str(path),
                          "--candidate","a"*40,"--scope","b"*64],
                         capture_output=True,text=True,timeout=5)
    assert child.returncode != 0
    assert "UNTRUSTED_ENTRYPOINT" in child.stderr


def test_atomic_real_file_image_and_rollback_only_with_exact_bytes(tmp_path,monkeypatch):
    file=tmp_path/"config.py"
    file.write_bytes(b"old=1\n")
    file.chmod(0o444)
    img=r.Image(file,b"old=1\n",b"new=2\n",0o444)
    monkeypatch.setattr(r.os,"fchown",lambda fd,uid,gid:None)
    def exact(path,*,mode):
        assert stat.S_IMODE(path.stat().st_mode)==mode
        return path.read_bytes()
    r.replace_image(img,rollback=False,read_exact=exact)
    assert file.read_bytes()==img.after
    with pytest.raises(r.RotationDenied,match="REPLACEMENT_PRECONDITION"):
        r.replace_image(img,rollback=False,read_exact=exact)
    r.replace_image(img,rollback=True,read_exact=exact)
    assert file.read_bytes()==img.before


def fake_memory_ports(plan):
    current={x.path:x.before for x in plan.images}
    writes=[]
    def read(path,mode):
        return current[path]
    def replace(img,*,rollback):
        old,new=(img.after,img.before) if rollback else (img.before,img.after)
        assert current[img.path]==old
        current[img.path]=new
        writes.append((img.path,rollback))
    return current,read,replace,writes


def test_transaction_applies_all_images_pin_last(plan_state):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    assert r.rotate_images(plan,replace=replace,read_exact=read,
                           verify_new=lambda:all(
                               current[x.path]==x.after for x in plan.images),
                           verify_old=lambda:None)=="verified"
    assert [path for path,back in writes]==[x.path for x in plan.images]
    assert all(not back for path,back in writes)


def test_transaction_rolls_back_after_midway_failure(plan_state):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    def fail_on_manifest(img,*,rollback):
        if not rollback and img.path==r.PINS:
            raise OSError("crash after first module")
        return replace(img,rollback=rollback)
    with pytest.raises(OSError,match="crash"):
        r.rotate_images(plan,replace=fail_on_manifest,read_exact=read,
                        verify_new=lambda:None,
                        verify_old=lambda:all(current[x.path]==x.before
                                              for x in plan.images))
    assert all(current[x.path]==x.before for x in plan.images)
    assert (plan.images[0].path,True) in writes


def test_transaction_recovers_after_postinstall_verifier_failure(plan_state):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    with pytest.raises(ValueError,match="independent verifier"):
        r.rotate_images(plan,replace=replace,read_exact=read,
                        verify_new=lambda:(_ for _ in ()).throw(
                            ValueError("independent verifier")),
                        verify_old=lambda:all(current[x.path]==x.before
                                              for x in plan.images))
    assert all(current[x.path]==x.before for x in plan.images)
    assert len([flag for path,flag in writes if flag])==len(plan.images)


def test_transaction_cannot_roll_back_foreign_bytes(plan_state):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    def foreign_after_first(img,*,rollback):
        if not rollback and img.path==r.PINS:
            current[plan.images[0].path]=b"unknown=5\n"
            raise ValueError("unexpected third-party change")
        return replace(img,rollback=rollback)
    with pytest.raises(r.RotationDenied,match="ROLLBACK_UNVERIFIED"):
        r.rotate_images(plan,replace=foreign_after_first,read_exact=read,
                        verify_new=lambda:None,verify_old=lambda:None)
    assert current[plan.images[0].path]==b"unknown=5\n"


def test_durable_mutation_requires_root_owner_and_exact_scope(plan_state,tmp_path,monkeypatch):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    initial={"listener":"active","worker":"inactive"}
    events=[]
    def control(op,unit):
        if op=="is-active":return initial["listener" if unit==r.LISTENER else "worker"]
        assert unit==r.LISTENER
        events.append(op)
        initial["listener"]="inactive" if op=="stop" else "active"
        return ""
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    monkeypatch.setattr(r,"audit_intent",lambda p,o,**kw:events.append("durable-intent") or tmp_path/"intent")
    monkeypatch.setattr(r,"verify_intent",lambda *args,**kw:{"scope_sha256":plan.scope_sha256})
    monkeypatch.setattr(r,"root_ledger_result",lambda *args,**kw:"receipt")
    result=r.maintenance_transaction(plan,"owner",installed_bytes=read,
                verify_new=lambda:None,verify_old=lambda:None,
                control=control,replace=replace)
    assert result["status"]=="verified"
    assert events==["durable-intent","stop","start"]
    assert initial=={"listener":"active","worker":"inactive"}


def test_durable_mutation_preserves_initially_inactive_listener(plan_state,tmp_path,monkeypatch):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    state={"listener":"inactive","worker":"inactive"}
    def control(op,unit):
        if op=="is-active":return state["listener" if unit==r.LISTENER else "worker"]
        raise AssertionError("inactive listener must remain inactive")
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    monkeypatch.setattr(r,"audit_intent",lambda *args,**kw:tmp_path/"intent")
    monkeypatch.setattr(r,"verify_intent",lambda *args,**kw:{})
    monkeypatch.setattr(r,"root_ledger_result",lambda *args,**kw:"receipt")
    result=r.maintenance_transaction(plan,"owner",installed_bytes=read,
                verify_new=lambda:None,verify_old=lambda:None,
                control=control,replace=replace)
    assert result["status"]=="verified"


def test_durable_mutation_denies_active_native_executor(plan_state,monkeypatch):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    def control(op,unit):
        assert op=="is-active"
        return "active"
    with pytest.raises(r.RotationDenied,match="NATIVE_EXECUTOR_ACTIVE"):
        r.maintenance_transaction(plan,"owner",installed_bytes=read,
                verify_new=lambda:None,verify_old=lambda:None,control=control,
                replace=replace)
    assert not writes


def test_durable_mutation_refuses_repeated_approval(plan_state,monkeypatch,tmp_path):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    monkeypatch.setattr(r,"LEDGER",tmp_path)
    (tmp_path/(plan.scope_sha256+".intent.json")).write_text("{}")
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    with pytest.raises(r.RotationDenied,match="SCOPE_ALREADY_USED"):
        r.maintenance_transaction(plan,"owner",installed_bytes=read,
                verify_new=lambda:None,verify_old=lambda:None,replace=replace)
    assert not writes


def test_interrupted_recovery_preserves_original_listener(plan_state,monkeypatch,tmp_path):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    for x in plan.images:current[x.path]=x.after
    monkeypatch.setattr(r,"LEDGER",tmp_path)
    (tmp_path/(plan.scope_sha256+".intent.json")).write_text("{}")
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    monkeypatch.setattr(r,"verify_intent",lambda *args,**kw:{"listener_before":"inactive"})
    monkeypatch.setattr(r,"root_ledger_result",lambda *args,**kw:"recovered")
    states={"listener":"inactive","worker":"inactive"}
    def control(op,unit):
        if op=="is-active":return states["listener" if unit==r.LISTENER else "worker"]
        raise AssertionError("recovery must not start originally inactive listener")
    sha=r.recover_interrupted(plan,installed_bytes=read,replace=replace,
                verify_old=lambda:None,control=control)
    assert sha=="recovered"
    assert all(current[x.path]==x.before for x in plan.images)
    assert states["listener"]=="inactive"


@pytest.mark.parametrize("critical",sorted(r.PROTECTED_VERIFIER_FILES))
def test_independent_anchor_custody_cannot_change_own_verifier(critical):
    original=b"trusted = 1\n"
    proposed=b"trusted = 2\n"
    pins={"schema_version":"1.0","source_sha":"1"*40,
          "files_sha256":{critical:r.digest(original)}}
    before={r.ANCHOR/critical:original,r.PINS:r.canonical(pins)}
    with pytest.raises(r.RotationDenied,match="INDEPENDENT_TRUST_VERIFIER_CHANGE_REQUIRES_NEW_ENROLLMENT"):
        r.build_plan(pins,"2"*40,(critical,),
                     lambda sha,name:proposed,
                     lambda path,mode:before[path])


def test_intent_scope_tamper_rejected_before_recovery(plan_state,monkeypatch):
    plan,*_=plan_state
    data={"scope":plan.scope(),"scope_sha256":plan.scope_sha256,
          "images":[{"path":str(x.path),"mode":oct(x.mode),
                     "before":__import__("base64").b64encode(x.before).decode(),
                     "after":__import__("base64").b64encode(x.after).decode()}
                    for x in plan.images]}
    fake=Path("/var/lib/jason-owner-release/root-anchor-rotation/intent.json")
    monkeypatch.setattr(r,"root_file",
                        lambda path,mode,size=None:r.canonical(data))
    assert r.verify_intent(fake,plan.scope_sha256,allowed_images=plan.images)==data
    data["images"][0]["after"]="YQ=="
    with pytest.raises(r.RotationDenied,match="JOURNAL_IMAGE_DRIFT"):
        r.verify_intent(fake,plan.scope_sha256,allowed_images=plan.images)


def test_unverified_rollback_does_not_write_false_terminal_receipt(plan_state,tmp_path,monkeypatch):
    plan,*_=plan_state
    current,read,replace,writes=fake_memory_ports(plan)
    events=[]
    listener={"listener":"active","worker":"inactive"}
    def control(op,unit):
        if op=="is-active":return listener["listener" if unit==r.LISTENER else "worker"]
        assert unit==r.LISTENER
        listener["listener"]="inactive" if op=="stop" else "active"
        events.append(op)
        return ""
    monkeypatch.setattr(r,"LEDGER",tmp_path)
    monkeypatch.setattr(r,"exclusive_rotation",lambda:contextlib.nullcontext())
    monkeypatch.setattr(r,"audit_intent",lambda *args,**kw:tmp_path/"intent")
    monkeypatch.setattr(r,"verify_intent",lambda *args,**kw:{})
    def fail_apply(img,*,rollback):
        if not rollback and img.path==r.PINS:
            current[plan.images[0].path]=b"foreign=1\n"
            raise RuntimeError("failed with unknown bytes")
        return replace(img,rollback=rollback)
    def unexpected_result(*args,**kwargs):
        raise AssertionError("unverified rollback must not be terminal")
    monkeypatch.setattr(r,"root_ledger_result",unexpected_result)
    with pytest.raises(r.RotationDenied,match="ROLLBACK_UNVERIFIED"):
        r.maintenance_transaction(plan,"owner",installed_bytes=read,
                                  verify_new=lambda:None,verify_old=lambda:None,
                                  control=control,replace=fail_apply)
    assert (tmp_path/(plan.scope_sha256+".incident.json")).exists()
    assert not (tmp_path/(plan.scope_sha256+".result.json")).exists()
