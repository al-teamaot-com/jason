"""Existing adopted producer projection; no alternate-path or direct fallback."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tools import owner_objective_journal_admission as j
from tools import owner_objective_ticket_core_release as t
from tools import pmv4_e_ticket_owner_readback as owner
from test_owner_objective_journal_admission import before_material, private


def producer(role="jason-pmv4-ticket-core"):
    return dict(Name="/"+role, Id="a"*64, Image="sha256:"+"b"*64,
        Config=dict(User="1000:1000", Env=[
            "JASON_ORCHESTRATION_EVENTS_DB="+str(j.JOURNAL),
            "JASON_ORCHESTRATION_EVENT_JOURNAL_PROFILE="+str(j.PROFILE)]),
        HostConfig=dict(ReadonlyRootfs=True, Privileged=False),
        Mounts=[dict(Type="bind", Source=str(j.JOURNAL.parent), Destination=str(j.JOURNAL.parent), RW=True)]
            + [dict(Type=item["Type"], Source=item["Source"], Destination=item["Target"], RW=False)
               for item in j.consumers.readonly_binds(role)])


@pytest.mark.parametrize("role", tuple(j.consumers.ROLES))
def test_existing_adopted_projection_is_reused_for_every_producer(role):
    assert len(j.producer_configuration(producer(role), role)) == 64


@pytest.mark.parametrize("role", tuple(j.consumers.ROLES))
def test_same_producer_mounts_are_order_independent_but_exact_options_remain_pinned(role):
    row = producer(role)
    baseline = j.producer_configuration(row, role)
    row["Mounts"].reverse()
    assert j.producer_configuration(row, role) == baseline
    row["Mounts"].sort(key=lambda mount: mount["Destination"])
    assert j.producer_configuration(row, role) == baseline
    # The hash must retain unrelated mounts and all their fields, rather than
    # dropping them to obtain order invariance.
    row["Mounts"].append({"Type":"bind", "Source":"/approved/extra",
                          "Destination":"/app/extra", "RW":False})
    extra = j.producer_configuration(row, role)
    assert extra != baseline
    row["Mounts"][-1]["Source"] = "/changed/extra"
    assert j.producer_configuration(row, role) != extra
    row["Mounts"][-1]["RW"] = True
    assert j.producer_configuration(row, role) != extra


@pytest.mark.parametrize("damage", ["alternate_db", "legacy_factory", "duplicate_env", "writable_source",
    "unrelated_source", "missing_control", "wrong_data_mount", "file_override", "mutable_image"])
def test_bad_producer_configuration_denies_before_factory_or_admission(damage):
    row = producer()
    if damage == "alternate_db":
        row["Config"]["Env"][0] = "JASON_ORCHESTRATION_EVENTS_DB=/caller.sqlite3"
    elif damage == "legacy_factory":
        row["Config"]["Env"].pop()
    elif damage == "duplicate_env":
        row["Config"]["Env"].append(row["Config"]["Env"][0])
    elif damage == "writable_source":
        row["Mounts"][1]["RW"] = True
    elif damage == "unrelated_source":
        row["Mounts"][1]["Source"] = "/caller.py"
    elif damage == "missing_control":
        row["Mounts"].pop()
    elif damage == "wrong_data_mount":
        row["Mounts"][0]["Source"] = "/another-state"
    elif damage == "file_override":
        row["Mounts"].append(dict(Type="bind", Source="/other.sqlite", Destination=str(j.JOURNAL), RW=True))
    else:
        row["HostConfig"]["ReadonlyRootfs"] = False
    with pytest.raises(PermissionError):
        j.producer_configuration(row, "jason-pmv4-ticket-core")


@pytest.mark.parametrize("damage", ["missing_role", "direct_factory", "wrong_inode", "wrong_profile",
                                    "unknown_modules", "no_process_proof", "stopped"])
def test_review_before_requires_all_actual_canonical_segmented_producers(damage):
    before = before_material()
    row = before["producer_before"]["jason-runtime"]
    if damage == "missing_role": before["producer_before"].pop("jason-runtime")
    elif damage == "direct_factory": row["factory"] = "SQLiteOrchestrationEventStore"
    elif damage == "wrong_inode": row["canonical_file"]["inode"] += 1
    elif damage == "wrong_profile": row["profile_sha256"] = "f"*64
    elif damage == "unknown_modules": row["modules_sha256"]["segmented_journal.py"] = "f"*64
    elif damage == "no_process_proof": row["process_environment_verified"] = False
    else: row["running"] = False
    with pytest.raises(PermissionError):
        j.validate_before(before)


def test_first_arm_binds_reviewed_producer_identity_but_original_claim_can_restore_its_replacements(private):
    host, adapter, _, _ = private
    real = host.producers
    def changed(before, **kwargs):
        result = real(before, **kwargs)
        result["jason-runtime"]["container_id"] = "9"*64
        result["jason-runtime"]["configuration_sha256"] = "8"*64
        return result
    host.producers = changed
    with pytest.raises(PermissionError, match="PRODUCER_BEFORE_CHANGED"):
        adapter.arm_and_drain()
    assert host.events == []
    host.producers = real
    adapter.arm_and_drain()
    host.producers = changed  # exact replacements already checked by domain original-claim callback
    adapter.resume()
    assert adapter.assert_restored()["status"] == "original_admission_restored"


def test_restarted_same_container_is_reprobed_before_admission_restore(monkeypatch):
    host = j._JournalHost()
    before = before_material()
    wanted = before["producer_before"]["jason-runtime"]["modules_sha256"]
    host.policy = {"trusted_source_sha256":{"implementation/orchestrator/"+name:value
                                          for name,value in wanted.items()}}
    monkeypatch.setattr(j.install, "read", lambda path,*a,**kw: (j.ROOT/"implementation/orchestrator"/path.name).read_bytes())
    rows = {}
    for i,role in enumerate(j.consumers.ROLES):
        row = producer(role)
        row["Id"] = str(i+1)*64
        row["State"] = dict(Running=True, StartedAt="2026-11-29T10:00:00+00:00")
        rows[role] = row
    monkeypatch.setattr(j.subprocess, "run", lambda argv,**kw:
        SimpleNamespace(returncode=0, stdout=j.p.canonical([rows[argv[-1]]]), stderr=b""))
    probes = []
    def read(*argv, **kw):
        probes.append(argv[5])
        return j.p.canonical(dict(modules_sha256=wanted, canonical_file=before["pin"]["file"],
            profile_sha256=before["profile_sha256"],
            factory="orchestrator.segmented_journal.SegmentedOrchestrationEventStore",
            process_environment_verified=True))
    monkeypatch.setattr(j.install, "run", read)
    host.producers(before)
    assert len(probes) == 3
    host.producers(before)
    assert len(probes) == 3
    rows["jason-runtime"]["State"]["StartedAt"] = "2026-11-29T11:00:00+00:00"
    host.producers(before)
    assert len(probes) == 4


def test_historical_source_environment_is_accepted_only_when_all_present_labels_agree():
    row = producer()
    row["Config"]["Env"].append("JASON_SOURCE_REVISION="+"a"*40)
    row["Config"]["Labels"] = {}
    assert t.source_revision(row) == "a"*40
    row["Config"]["Labels"]["org.opencontainers.image.revision"] = "b"*40
    with pytest.raises(PermissionError, match="SOURCE_IDENTITY"):
        t.source_revision(row)


def test_paused_owner_readback_never_weakens_default_healthy_requirement():
    def run(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout="a"*64+"|100|true|unhealthy\n")
    with pytest.raises(owner.TicketOwnerReadbackDenied, match="NOT_HEALTHY"):
        owner.docker_state(runner=run)
    assert owner.docker_state(runner=run, require_healthy=False) == ("a"*64, 100)
