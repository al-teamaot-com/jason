"""Exact source-only review of previously retired Owner pause evidence."""
import json

import pytest

from tools import pmv4_e_engineering_manager_install as m
from tools import pmv4_e_engineering_manager_guard as guard
from tests.test_pmv4_e_retired_engineering_resume_review import reviewed_inputs


def sources(tmp_path, monkeypatch):
    i = reviewed_inputs(tmp_path, monkeypatch)
    old_profile = i.pop("profile")
    old_pause = i.pop("pause_image")
    pause_doc = json.loads(old_pause[0])
    pause_doc["scope"]["owner_identity"] = "verified_licensed_jason_owner"
    pause_doc["recovery"] = (
        "Only the exact matching Owner pause receipt may be removed after "
        "coordinated Teams completion or approved rollback; preserve native timers"
    )
    old_pause = m.image(m.canon(pause_doc), 1000, 0o600)
    old_profile["owner_pause_sha256"] = m.digest(old_pause[0])
    root_doc = m.canon({
        "schema_version": "3.0",
        "status": "verified_component_release",
        "release_id": "release-0b7a3a2b2b68c56a",
    })
    current_root_retirement = i["retirement_image"][0]
    active_path = "/var/lib/jason/openclaw/support-repair/pmv3-engineering-owner-pause.json"
    archive = "/var/lib/jason/openclaw/support-repair/owner-pause-retired/" + m.digest(old_pause[0]) + ".json"
    retired_event = m.canon({
        "action": "RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION",
        "original_sha256": m.digest(old_pause[0]),
        "pause_scope_sha256": pause_doc["scope_sha256"],
        "original_pause_path": active_path,
        "preserved_original_path": archive,
        "completion_release_id": "release-0b7a3a2b2b68c56a",
        "accepted_root_engineering_retirement_sha256": m.digest(current_root_retirement),
        "root_release_status": "verified_component_release",
        "root_retirement_altered": False,
        "engineering_services_activated": False,
        "production_release_performed": False,
    })
    profile={
        "schema_version": "1.0",
        "mode": "retired_owner_pause_review_only",
        "original_pause_sha256": m.digest(old_pause[0]),
        "pause_retirement_record_sha256": m.digest(retired_event),
        "accepted_retirement_sha256": m.digest(current_root_retirement),
        "verified_release_readback_sha256": m.digest(root_doc),
        "verified_release_id": "release-0b7a3a2b2b68c56a",
        "active_pause_path": active_path,
        "escrow_original_path": archive,
        "escrow_record_path": archive[:-5] + ".retirement-receipt.json",
        "require_active_pause_absent": True,
        "production_authority": False,
        "provider_writes": False,
    }
    i.update(
        active_review_profile=old_profile,
        escrow_review_profile=profile,
        archived_pause_image=old_pause,
        retire_event_image=m.image(retired_event,1000,0o600),
        root_component_image=m.image(root_doc,0,0o644),
        live_pause_snapshot=None,
    )
    return i


def test_positive_review_reuses_old_worker_and_root_proof(tmp_path, monkeypatch):
    i=sources(tmp_path,monkeypatch)
    monkeypatch.setattr(m,"native",lambda:pytest.fail("No privileged native execution"))
    result=m.build_postpause_resume_review(**i)
    assert result["status"]=="source_only_postpause_review_not_production_eligible"
    assert result["original_owner_pause_retired"] is True
    assert result["root_engineering_retirement_preserved"] is True
    assert result["apply_authorized"] is False
    assert result["native_installation_route_available"] is False
    assert result["review_sha256"]==m.digest(m.canon({k:v for k,v in result.items() if k!="review_sha256"}))


@pytest.mark.parametrize("bad",[
    "active_pause_present","wrong_original","wrong_record","wrong_root_receipt",
    "wrong_release","wrong_mode","extra_permission","bad_root_mode","bad_record_owner",
    "bad_pause_owner","retirement_drift","worker_image_drift","bad_record_path",
    "bad_escrow_path","extra_policy","reinstalled_units","changed_source_sha",
])
def test_negative_postpause_rejects_unsafe_evidence(tmp_path, monkeypatch, bad):
    i=sources(tmp_path,monkeypatch)
    p=i["escrow_review_profile"]
    if bad=="active_pause_present":i["live_pause_snapshot"]=b"still active"
    elif bad=="wrong_original":
        orig=i["archived_pause_image"];i["archived_pause_image"]=m.image(orig[0]+b"x",1000,0o600)
    elif bad=="wrong_record":
        orig=i["retire_event_image"];i["retire_event_image"]=m.image(orig[0]+b"x",1000,0o600)
    elif bad=="wrong_root_receipt":
        orig=i["root_component_image"];i["root_component_image"]=m.image(orig[0]+b"x",0,0o644)
    elif bad=="wrong_release":p["verified_release_id"]="release-"+"b"*40
    elif bad=="wrong_mode":p["mode"]="apply"
    elif bad=="extra_permission":p["production_authority"]=True
    elif bad=="bad_root_mode":
        orig=i["root_component_image"];i["root_component_image"]=m.image(orig[0],0,0o666)
    elif bad=="bad_record_owner":
        orig=i["retire_event_image"];i["retire_event_image"]=m.image(orig[0],0,0o600)
    elif bad=="bad_pause_owner":
        orig=i["archived_pause_image"];i["archived_pause_image"]=m.image(orig[0],0,0o600)
    elif bad=="retirement_drift":
        orig=i["retirement_image"];i["retirement_image"]=m.image(orig[0]+b"x",0,0o444)
    elif bad=="worker_image_drift":
        i["source_files"]["tools/engineering_supervisor.py"]+=b"# bad"
    elif bad=="bad_record_path":p["escrow_record_path"]="/var/lib/jason/openclaw/support-repair/other.json"
    elif bad=="bad_escrow_path":p["escrow_original_path"]=p["active_pause_path"]
    elif bad=="extra_policy":p["release_auth"]=True
    elif bad=="reinstalled_units":p["require_active_pause_absent"]=False
    elif bad=="changed_source_sha":i["source_sha"]="f"*40
    with pytest.raises((PermissionError,ValueError,TypeError,KeyError)):
        m.build_postpause_resume_review(**i)
