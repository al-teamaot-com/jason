from datetime import datetime, timezone
from copy import deepcopy
import json
import subprocess
from pathlib import Path
import pytest
from tools import rollback_retention_plan as p

NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
POLICY = json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-retention-v1.json").read_text())

def row(role, date, index, image="a", revision="b"):
    return {"Name": f"/jason-{role}-rollback-{date}T120000Z",
            "Id": f"{index:064x}", "Image": "sha256:" + image*64,
             "State": {"Status": "exited", "Running": False, "Pid": 0,
                      "FinishedAt": f"{date[:4]}-{date[4:6]}-{date[6:]}T12:00:00Z"},
            "Config": {"Labels": {"com.teamaot.jason.source_revision": revision*40}},
            "HostConfig": {"AutoRemove": False}, "Mounts": [{"Type": "bind"}],
            "SizeRw": 100, "SizeRootFs": 1000}

def select(rows, free=2, cap=None):
    return p.choose(rows, inventory=sorted(x["Name"][1:] for x in rows),
                    maximum=len(rows) if cap is None else cap, free_slots=free, now=NOW,policy=POLICY)

def test_oldest_same_role_image_revision_and_retained_sibling():
    rows = [row("mcp-pilot", "20261110", 1), row("mcp-pilot", "20261111", 2),
            row("mcp-pilot", "20261112", 3), row("runtime", "20261113", 4)]
    a = select(rows)
    assert [x["target"]["id"] for x in a["retirements"]] == [rows[0]["Id"], rows[1]["Id"]]
    assert all(x["retained_siblings"][0]["id"] == rows[2]["Id"] for x in a["retirements"])
    assert len(a["after_names"]) == 2
    assert not a["original_docker_id_recreation_supported"]

@pytest.mark.parametrize("change", ["different_image", "different_revision", "running", "named_volume", "recent", "special", "auto_remove", "too_large"])
def test_no_unsafe_selection(change):
    a = row("runtime", "20261110", 1)
    b = row("runtime", "20261112", 2)
    if change == "different_image": b["Image"] = "sha256:"+"c"*64
    if change == "different_revision": b["Config"]["Labels"]["com.teamaot.jason.source_revision"] = "d"*40
    if change == "running": a["State"]["Running"] = True
    if change == "named_volume": a["Mounts"][0]["Type"] = "volume"
    if change == "recent": a["Name"] = "/jason-runtime-rollback-20261126T120000Z"
    if change == "special": a["Name"] = "/jason-runtime-rollback-audit-before-111"
    if change == "auto_remove": a["HostConfig"]["AutoRemove"] = True
    if change == "too_large": a["SizeRootFs"] = p.HARD_MAX_ARCHIVE_BYTES
    with pytest.raises(PermissionError, match="INSUFFICIENT_HISTORICAL_DUPLICATES"):
        select([a,b],free=1)

def test_inventory_mismatch_and_existing_capacity():
    a = row("runtime", "20261110", 1)
    with pytest.raises(PermissionError, match="INVENTORY_CHANGED"):
        p.choose([a], inventory=[], maximum=2, free_slots=1, now=NOW,policy=POLICY)
    assert select([a],free=1,cap=2)["retirements"] == []

def test_reference_exceptions_only_exact_historical_inventory():
    d = p.descriptor(row("runtime","20261110",1),now=NOW,policy=POLICY)
    value = {"scope":{"rollback_container_capacity_before":{"existing_names":[d["name"]]}}}
    assert p.unexpected_references(value,d,allow_historical_inventory=True) == []
    assert p.unexpected_references(value,d,allow_historical_inventory=False)
    for reference in [d["name"],d["id"],d["id"][:12]]:
        assert p.unexpected_references({"original_container": reference},d,allow_historical_inventory=True)
        assert p.unexpected_references({reference: "other"},d,allow_historical_inventory=True)
    assert p.unexpected_references({"scope":{"rollback_container_capacity_before":{"existing_names":["other "+d["name"]]}}},d,allow_historical_inventory=True)

def test_normalized_mount_order_but_no_config_equivalence_assumed():
    a = row("runtime","20261110",1)
    a["Mounts"].append({"Type":"bind","Source":"/two"})
    b = deepcopy(a); b["Mounts"].reverse()
    assert p.descriptor(a,now=NOW,policy=POLICY)==p.descriptor(b,now=NOW,policy=POLICY)
    b["Mounts"][0]["Source"]="/changed"
    assert p.descriptor(a,now=NOW,policy=POLICY)!=p.descriptor(b,now=NOW,policy=POLICY)

@pytest.mark.parametrize("key,value", [
    ("minimum_stopped_age_days", 0),
    ("minimum_retained_per_equivalent_group", 0),
    ("maximum_retirements_per_approved_transaction", 99),
    ("maximum_archive_bytes_per_container", p.HARD_MAX_ARCHIVE_BYTES+1),
    ("minimum_archive_free_bytes_after_reservation", 0),
    ("exact_authenticated_owner_approval_required", False),
    ("archive_and_readback_before_removal_required", False),
    ("preserve_native_capacity_limit", False),
    ("schema_version", "2.0"), ("unknown", True),
])
def test_invalid_policy_cannot_widen_safety(key,value):
    with pytest.raises(PermissionError):
        p.validate_policy({**POLICY,key:value})

def test_policy_values_control_retention_without_code_changes():
    rows = [row("runtime","20261110",1),row("runtime","20261111",2),row("runtime","20261112",3)]
    a = p.choose(rows,inventory=sorted(x["Name"][1:] for x in rows),
                 maximum=3,free_slots=1,now=NOW,
                 policy={**POLICY,"minimum_retained_per_equivalent_group":2})
    assert len(a["retirements"][0]["retained_siblings"]) == 2
    with pytest.raises(PermissionError):
        p.choose(rows,inventory=sorted(x["Name"][1:] for x in rows),
                 maximum=3,free_slots=2,now=NOW,
                 policy={**POLICY,"minimum_retained_per_equivalent_group":2})

def test_reference_exclusion_preserves_other_eligible_candidates():
    rows = [row("runtime","20261110",1),row("runtime","20261111",2),row("runtime","20261112",3)]
    a = p.choose(rows,inventory=sorted(x["Name"][1:] for x in rows),maximum=3,free_slots=1,
                 now=NOW,policy=POLICY,excluded_ids={rows[0]["Id"]})
    assert a["retirements"][0]["target"]["id"] == rows[1]["Id"]

def test_same_image_different_configuration_is_not_equivalent():
    a = row("runtime","20261110",1)
    b = row("runtime","20261112",2)
    b["HostConfig"]["ReadonlyRootfs"] = True
    with pytest.raises(PermissionError, match="INSUFFICIENT_HISTORICAL_DUPLICATES"):
        select([a,b],free=1)


def test_archived_environment_mode_requires_separate_exact_configuration_evidence():
    a = row("runtime","20261110",1)
    b = row("runtime","20261112",2)
    a["Config"].update(Env=["FEATURE_FLAG=old"], Image="test:old")
    b["Config"].update(Env=["FEATURE_FLAG=new"], Image="test:new")
    a["HostConfig"]["Mounts"] = [{"Type":"bind","Target":"/a"},{"Type":"bind","Target":"/b"}]
    b["HostConfig"]["Mounts"] = list(reversed(a["HostConfig"]["Mounts"]))
    r = select([a,b],free=1)["retirements"][0]
    assert r["target"]["configuration_sha256"] != r["retained_siblings"][0]["configuration_sha256"]
    assert r["target"]["equivalence_sha256"] == r["retained_siblings"][0]["equivalence_sha256"]
    with pytest.raises(PermissionError):
        p.choose([a,b],inventory=sorted(x["Name"][1:] for x in [a,b]),maximum=2,free_slots=1,
                 now=NOW,policy={**POLICY,"configuration_equivalence":"exact_effective_configuration"})
    b["Mounts"][0]["Source"] = "/different"
    with pytest.raises(PermissionError):
        select([a,b],free=1)

def test_equivalence_policy_rejects_unbounded_mode():
    with pytest.raises(PermissionError):
        p.validate_policy({**POLICY,"configuration_equivalence":"arbitrary"})

def test_recently_restarted_or_unknown_stop_time_is_not_historical():
    for finished in ("2026-11-26T12:00:00Z", "0001-01-01T00:00:00Z", "not-a-date"):
        a = row("runtime","20261110",1)
        b = row("runtime","20261112",2)
        a["State"]["FinishedAt"] = finished
        with pytest.raises(PermissionError,match="INSUFFICIENT_HISTORICAL_DUPLICATES"):
            select([a,b],free=1)

RESERVATION = json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-capacity-reservation-v1.json").read_text())

def test_reservation_is_minimum_delta_and_preserves_every_other_setting():
    before = {"schema_version":"1.0", "max_stopped_rollback_containers":27,
              "rollback_container_prefixes":["jason-runtime-rollback-"], "other":{"unchanged":True}}
    assert p.reserve_capacity(before,inventory_count=27,free_slots=2,policy=RESERVATION)=={
        **before,"max_stopped_rollback_containers":29}
    assert before["max_stopped_rollback_containers"]==27
    assert p.reserve_capacity(before,inventory_count=26,free_slots=2,policy=RESERVATION)["max_stopped_rollback_containers"]==28

@pytest.mark.parametrize("limit,count,slots",[(38,38,1),(37,37,2),(36,36,3),(35,35,3),(33,33,4),(27,27,3),(27,25,2),(27,28,1),(27,27,True),(27,-1,2)])
def test_reservation_cannot_exceed_ceiling_or_reserve_unnecessary_slots(limit,count,slots):
    with pytest.raises(PermissionError):
        p.reserve_capacity({"max_stopped_rollback_containers":limit},inventory_count=count,free_slots=slots,policy=RESERVATION)

def test_configured_canary_one_slot_maintains_native_limit_until_separate_exact_owner_approval():
    # The reviewed configuration is a ceiling, not a change to Root's live
    # desired policy, an Owner consent, or permission to remove a container.
    assert RESERVATION["maximum_stopped_rollback_containers"] == 38
    assert RESERVATION["maximum_increase_per_transaction"] == 2
    assert p.reserve_capacity({"max_stopped_rollback_containers":33},inventory_count=33,free_slots=2,policy=RESERVATION)["max_stopped_rollback_containers"] == 35
    assert RESERVATION["exact_authenticated_owner_approval_required"] is True
    assert RESERVATION["preserve_all_containers_images_volumes"] is True
    assert RESERVATION["prefer_existing_duplicate_archival"] is True
    live = {"schema_version":"1.0","max_stopped_rollback_containers":34,
            "rollback_container_prefixes":["jason-runtime-rollback-"],
            "required_containers":["jason-runtime"]}
    proposed = p.reserve_capacity(live, inventory_count=34, free_slots=1,
                                  policy=RESERVATION)
    assert proposed == {**live,"max_stopped_rollback_containers":35}
    assert live["max_stopped_rollback_containers"] == 34
    # One separately authorized slot is allowed by configuration, never applied here.
    current = {**live, "max_stopped_rollback_containers": 35}
    assert p.reserve_capacity(current, inventory_count=35, free_slots=1,
                              policy=RESERVATION) == {**current, "max_stopped_rollback_containers": 36}
    assert current["max_stopped_rollback_containers"] == 35
    # The separately approved MCP-only release permits one more slot, never more.
    current_36 = {**live, "max_stopped_rollback_containers": 36}
    assert p.reserve_capacity(current_36, inventory_count=36, free_slots=1,
                              policy=RESERVATION) == {**current_36, "max_stopped_rollback_containers": 37}
    assert current_36["max_stopped_rollback_containers"] == 36
    with pytest.raises(PermissionError, match="RESERVATION_CEILING_OR_UNNEEDED"):
        p.reserve_capacity(live, inventory_count=34, free_slots=3,
                           policy=RESERVATION)


def test_reviewed_capacity_ceiling_only_allows_existing_37_plus_one_after_owner_approval():
    # Source configuration bounds the separately signed native Root
    # reservation. It changes no live desired state or Docker identity.
    before = {"schema_version": "1.0", "max_stopped_rollback_containers": 37,
              "rollback_container_prefixes": ["jason-runtime-rollback-"],
              "unrelated": {"preserved": True}}
    original = json.loads(json.dumps(before))
    proposal = p.reserve_capacity(before, inventory_count=37, free_slots=1,
                                  policy=RESERVATION)
    assert proposal == {**before, "max_stopped_rollback_containers": 38}
    # Existing two-slot per-transaction limit is preserved, but no
    # transaction may take the live effective capacity beyond 38.
    from_36 = {**before, "max_stopped_rollback_containers": 36}
    assert p.reserve_capacity(from_36, inventory_count=36, free_slots=2,
                              policy=RESERVATION) == {**from_36, "max_stopped_rollback_containers": 38}
    assert before == original
    assert p.validate_reservation_policy(RESERVATION)["maximum_stopped_rollback_containers"] == 38
    assert RESERVATION["exact_authenticated_owner_approval_required"] is True
    assert RESERVATION["preserve_all_containers_images_volumes"] is True
    assert RESERVATION["prefer_existing_duplicate_archival"] is True
    with pytest.raises(PermissionError, match="RESERVATION_CEILING_OR_UNNEEDED"):
        p.reserve_capacity(before, inventory_count=37, free_slots=2,
                           policy=RESERVATION)
    with pytest.raises(PermissionError, match="RESERVATION_CEILING_OR_UNNEEDED"):
        p.reserve_capacity({**before, "max_stopped_rollback_containers": 38},
                           inventory_count=38, free_slots=1, policy=RESERVATION)


@pytest.mark.parametrize("key,value",[("preserve_all_containers_images_volumes",False),
    ("exact_authenticated_owner_approval_required",False),("prefer_existing_duplicate_archival",False),
    ("maximum_stopped_rollback_containers",101),("maximum_increase_per_transaction",7),
    ("minimum_docker_free_bytes",0),("minimum_archive_free_bytes",False),("unknown",True)])
def test_reservation_configuration_cannot_disable_safety(key,value):
    with pytest.raises(PermissionError):p.validate_reservation_policy({**RESERVATION,key:value})

def test_assessment_reports_actual_capacity_and_unique_historical_evidence():
    rows=[row("runtime","20261110",1),row("runtime","20261111",2,image="c")]
    result=p.assess(rows,inventory=sorted(r["Name"][1:] for r in rows),maximum=2,free_slots=2,now=NOW,policy=POLICY)
    assert result=={"required_retirements":2,"eligible_retirements":[],"historical_equivalence_groups":2,
                    "historical_candidates":2,"available_slots":0}
    with pytest.raises(PermissionError,match="INSUFFICIENT_HISTORICAL_DUPLICATES"):select(rows)


def test_reviewed_single_runtime_slot_reservation():
    historical_policy={**RESERVATION,"maximum_stopped_rollback_containers":30}
    assert p.reserve_capacity({"max_stopped_rollback_containers":29},inventory_count=29,free_slots=1,policy=historical_policy)=={"max_stopped_rollback_containers":30}
    with pytest.raises(PermissionError):
        p.reserve_capacity({"max_stopped_rollback_containers":29},inventory_count=29,free_slots=2,policy=historical_policy)

def test_reviewed_registry_approval_runtime_slot_reservation():
    assert p.reserve_capacity({"max_stopped_rollback_containers":30},inventory_count=30,free_slots=1,policy=RESERVATION)=={"max_stopped_rollback_containers":31}
    assert p.reserve_capacity({"max_stopped_rollback_containers":30},inventory_count=30,free_slots=2,policy=RESERVATION)=={"max_stopped_rollback_containers":32}
    with pytest.raises(PermissionError):
        p.reserve_capacity({"max_stopped_rollback_containers":30},inventory_count=30,free_slots=3,policy=RESERVATION)


V2=json.loads((Path(__file__).resolve().parents[2]/"config/operations/rollback-retention-v2.json").read_text())


def verified(row):
    return {"role":row["Name"][1:].split("-rollback-",1)[0],
            "image":row["Image"],"revision":row["Config"]["Labels"]["com.teamaot.jason.source_revision"],
            "receipt_sha256":"e"*64}


def verified_plan(rows, proof, **kwargs):
    return p.choose(rows,inventory=sorted(r["Name"][1:] for r in rows),
        maximum=kwargs.pop("maximum",len(rows)),free_slots=kwargs.pop("free_slots",1),
        now=NOW,policy=V2,verified_points=proof,**kwargs)


def test_verified_per_service_retention_can_select_unique_old_images():
    old=[row("runtime","20261110",1,image="a"),row("runtime","20261111",2,image="b")]
    latest=[row("runtime","20261126",3,image="c"),row("runtime","20261125",4,image="d")]
    proof={r["Id"]:verified(r) for r in latest}
    result=verified_plan(old+latest,proof)
    assert [r["target"]["id"] for r in result["retirements"]]==[r["Id"] for r in old]
    assert all(set(r["retained_verified_receipts"])==set(proof) for r in result["retirements"])
    assert all(r["cold_restore_required"] for r in result["retirements"])
    assert set(result["after_names"])=={r["Name"][1:] for r in latest}


def test_verified_service_floor_preserves_active_references_and_recent_points():
    old=[row("mcp-pilot","20261110",1,image="a"),row("mcp-pilot","20261111",2,image="b")]
    recent=[row("mcp-pilot","20261126",3,image="c"),row("mcp-pilot","20261125",4,image="d")]
    proof={r["Id"]:verified(r) for r in recent}
    other=row("runtime","20261110",5)
    result=verified_plan(old+recent+[other],proof,excluded_ids={old[0]["Id"]})
    assert [r["target"]["id"] for r in result["retirements"]]==[old[1]["Id"]]
    assert other["Name"][1:] in result["after_names"]


def test_two_independently_verified_points_required_even_if_two_recent_exist():
    rows=[row("runtime","20261110",1),row("runtime","20261125",2),row("runtime","20261126",3)]
    wrong={**verified(rows[1]),"image":"sha256:"+"f"*64}
    with pytest.raises(PermissionError,match="INSUFFICIENT_VERIFIED"):
        verified_plan(rows,{rows[1]["Id"]:wrong,rows[2]["Id"]:verified(rows[2])})
    with pytest.raises(PermissionError,match="EVIDENCE_REQUIRED"):
        verified_plan(rows,None)


def test_scoped_recent_points_are_protected_but_special_names_not_retired():
    rows=[row("runtime","20261110",1),row("runtime","20261125",2),row("runtime","20261126",3)]
    for r in rows[1:]:
        r["Created"]=r["State"]["FinishedAt"]
        r["Name"]="/jason-runtime-rollback-scoped-"+r["Id"][-12:]
    result=verified_plan(rows,{r["Id"]:verified(r) for r in rows[1:]})
    assert len(result["retirements"])==1
    assert result["retirements"][0]["target"]["id"]==rows[0]["Id"]


def test_bounded_cleanup_even_with_available_capacity_and_no_delete_of_protected():
    rows=[row("runtime",f"202611{i:02}",i) for i in range(10,16)]
    proof={r["Id"]:verified(r) for r in rows[-2:]}
    result=verified_plan(rows,proof,maximum=30)
    assert len(result["retirements"])==V2["maximum_retirements_per_approved_transaction"]
    assert {r["Id"] for r in rows[-2:]}.isdisjoint({r["target"]["id"] for r in result["retirements"]})


@pytest.mark.parametrize("key,value",[("minimum_verified_retained_per_service",1),
    ("cold_restore_required",False),("automatic_assessment_required",False)])
def test_v2_requires_verified_floor_and_restoration(key,value):
    with pytest.raises(PermissionError):
        p.validate_policy({**V2,key:value})


@pytest.mark.parametrize("value",[True,0,127,1025,"512"])
def test_historical_layer_limit_is_bounded_reviewed_configuration(value):
    with pytest.raises(PermissionError,match="IMAGE_LAYER_POLICY_BOUNDS"):
        p.validate_policy({**V2,"maximum_image_layers":value})
    legacy=dict(V2);legacy.pop("maximum_image_layers")
    assert p.validate_policy(legacy)==legacy


# New source verification uses the same shared deterministic planner across
# the native scheduler, archive retirement and capacity reservation pathways.
# Calls below mock Git/CI only; no production path or protected ref is changed.
CANDIDATE = "a"*40
DESCENDANT = "b"*40

def source_continuity_fixture(*, changed="docs/unrelated.md", history="4", ci=True,
                              ancestor=True, latest=DESCENDANT):
    commands=[]
    def git(*args):
        commands.append(args)
        if args[0] == 'merge-base':
            if not ancestor:
                raise PermissionError('NOT_ANCESTOR')
            return b''
        if args[0]=='rev-list':
            return history.encode()
        if args[0]=='log':
            return (changed+'\n').encode()
        raise AssertionError('Unexpected Git command: '+repr(args))
    def verify_ci(revision):
        assert revision==DESCENDANT
        return {'candidate_sha':revision,'protected_main':revision,
                'protected_main_ancestor':True,'required_ci_passed':ci}
    return {'git':git,'verify_ci':verify_ci,'checked_remote':lambda:latest,
            'protected_paths':{'tools/rollback_retention_native.py',
                              'tools/rollback_retention_plan.py',
                              'tools/rollback_retention_schedule_install.py'}},commands


def test_exact_source_continuity_does_not_require_new_ci_or_git():
    args,cmds=source_continuity_fixture(latest=CANDIDATE)
    args['verify_ci']=lambda *_: pytest.fail('Extra CI on exact same source')
    result=p.verify_source_continuity(CANDIDATE,CANDIDATE,**args)
    assert result['original']==CANDIDATE
    assert result['verified_main']==CANDIDATE
    assert not cmds


def test_unrelated_signed_descendant_does_not_invalidate_exact_retention():
    args,cmds=source_continuity_fixture()
    result=p.verify_source_continuity(CANDIDATE,DESCENDANT,**args)
    assert result['reviewed_source_unchanged'] is True
    assert [a[0] for a in cmds]==['merge-base','rev-list','log']
    assert '--first-parent' in cmds[-1]
    assert '--full-history' not in cmds[-1]


def test_merged_feature_branch_churn_not_misclassified_as_integrated_drift(tmp_path):
    """Only protected-main effective history counts; integrated reverts still deny."""
    repo = tmp_path / 'git'
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(
            ['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL
        )

    def run(*args):
        subprocess.run(
            ['git', '-C', str(repo), *args], check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    run('init', '-b', 'main')
    run('config', 'user.name', 'Source Continuity Test')
    run('config', 'user.email', 'source-test@example.invalid')
    protected = repo / 'tools' / 'rollback_retention_native.py'
    protected.parent.mkdir()
    protected.write_text('reviewed bytes\n')
    run('add', '.')
    run('commit', '-m', 'reviewed baseline')
    baseline = git('rev-parse', 'HEAD').decode().strip()

    run('checkout', '-b', 'feature')
    protected.write_text('temporary branch-only edit\n')
    run('commit', '-am', 'branch edit')
    protected.write_text('reviewed bytes\n')
    run('commit', '-am', 'branch revert')
    run('checkout', 'main')
    run('merge', '--no-ff', 'feature', '-m', 'integrate unchanged feature')
    unchanged_main = git('rev-parse', 'HEAD').decode().strip()
    assert git('diff', '--name-only', baseline, unchanged_main).strip() == b''
    branch_history = git(
        'log', '--format=', '--name-only', '--no-renames',
        '--full-history', '--diff-merges=first-parent',
        baseline + '..' + unchanged_main,
    )
    assert b'tools/rollback_retention_native.py' in branch_history

    def verify_ci(revision):
        return {'candidate_sha': revision, 'protected_main': revision,
                'protected_main_ancestor': True, 'required_ci_passed': True}

    def observe(revision):
        return p.verify_source_continuity(
            baseline, revision, git=git,
            checked_remote=lambda: git('rev-parse', 'HEAD').decode().strip(),
            protected_paths={'tools/rollback_retention_native.py'},
            verify_ci=verify_ci,
        )

    assert observe(unchanged_main)['status'] == 'exact_source_continuity_verified'

    protected.write_text('integrated mainline edit\n')
    run('commit', '-am', 'integrated protected edit')
    protected.write_text('reviewed bytes\n')
    run('commit', '-am', 'integrated protected revert')
    with pytest.raises(PermissionError, match='SOURCE_CONTINUITY_REVIEWED_FILES_CHANGED'):
        observe(git('rev-parse', 'HEAD').decode().strip())


@pytest.mark.parametrize('changed', [
    'tools/rollback_retention_native.py',
    'tools/rollback_retention_schedule_install.py',
    'tools/rollback_retention_plan.py',
    '.github/workflows/validate.yml',
    'config/release-manager-policy.json',
    'config/production-desired-state.json',
    'tools/parallel_development_install.py',
    'tools/manual_release_scope.py',
])
def test_retention_continuity_rejects_protected_changes_or_reverts(changed):
    args,_=source_continuity_fixture(changed=changed+'\n'+changed)
    with pytest.raises(PermissionError,match='SOURCE_CONTINUITY_REVIEWED_FILES_CHANGED'):
        p.verify_source_continuity(CANDIDATE,DESCENDANT,**args)


@pytest.mark.parametrize('mutate,match',[('nonancestor','NOT_ANCESTOR'),
                                       ('bad_history','SOURCE_CONTINUITY_HISTORY_BOUND'),
                                       ('too_long','SOURCE_CONTINUITY_HISTORY_BOUND'),
                                       ('bad_path','SOURCE_CONTINUITY_PATH_BOUNDS'),
                                       ('failed_ci','SOURCE_CONTINUITY_PROTECTED_CI'),
                                       ('changed_main','SOURCE_CONTINUITY_MAIN_CHANGED')])
def test_retention_continuity_fails_closed_on_untrusted_source(mutate,match):
    params={}
    if mutate=='nonancestor':params['ancestor']=False
    elif mutate=='bad_history':params['history']='nonsense'
    elif mutate=='too_long':params['history']='2000'
    elif mutate=='bad_path':params['changed']='../secrets'
    elif mutate=='failed_ci':params['ci']=False
    elif mutate=='changed_main':params['latest']='c'*40
    args,_=source_continuity_fixture(**params)
    with pytest.raises(PermissionError,match=match):
        p.verify_source_continuity(CANDIDATE,DESCENDANT,**args)


def test_continuity_invalid_source_identifiers_rejected_before_git():
    args,cmds=source_continuity_fixture()
    with pytest.raises(PermissionError,match='SOURCE_CONTINUITY_INPUTS'):
        p.verify_source_continuity('not-sha',DESCENDANT,**args)
    assert not cmds


def test_reviewed_native_operations_share_source_continuity_guard():
    repo=Path(__file__).resolve().parents[2]
    schedule=(repo/'tools/rollback_retention_schedule_install.py').read_text()
    native=(repo/'tools/rollback_retention_native.py').read_text()
    assert schedule.count('planner["verify_source_continuity"]')==1
    assert native.count('planner["verify_source_continuity"]')==2
    assert 'PROTECTED_SOURCE_ADVANCED' not in schedule
    assert 'PROTECTED_SOURCE_ADVANCED' in native  # unrelated older modes stay strict


def _v2_scoped_row(date, index, *, role="runtime", stopped=None):
    r = row(role, date, index, image=format(index % 16, "x"))
    r["Name"] = f"/jason-{role}-rollback-scoped-pmv4c-{index:012x}"
    r["Created"] = f"{date[:4]}-{date[4:6]}-{date[6:]}T12:00:00Z"
    if stopped is not None:
        r["State"]["FinishedAt"] = stopped
    return r


def test_v2_scoped_historical_names_preserve_verified_service_floor():
    old = [_v2_scoped_row("20261110", 51), _v2_scoped_row("20261111", 52)]
    survivors = [_v2_scoped_row("20261125", 53), _v2_scoped_row("20261126", 54)]
    proofs = {r["Id"]: verified(r) for r in survivors}
    result = verified_plan(old + survivors, proofs, free_slots=2)
    assert [item["target"]["id"] for item in result["retirements"]] == [r["Id"] for r in old]
    assert all(item["cold_restore_required"] is True for item in result["retirements"])
    assert all(set(item["retained_verified_receipts"]) == set(proofs) for item in result["retirements"])
    assert set(result["after_names"]) == {r["Name"][1:] for r in survivors}
    assert result["original_docker_id_recreation_supported"] is False
    # V1 remains unchanged: a newer scoped spelling is not a V1 retirement target.
    assert p.descriptor(old[0], now=NOW, policy=POLICY) is None


def test_v2_scoped_reference_denial_does_not_retire_foreign_target():
    old = [_v2_scoped_row("20261110", 61), _v2_scoped_row("20261111", 62)]
    survivors = [_v2_scoped_row("20261125", 63), _v2_scoped_row("20261126", 64)]
    proofs = {r["Id"]: verified(r) for r in survivors}
    first = p.descriptor(old[0], now=NOW, policy=V2)
    assert first is not None and p.unexpected_references(
        {"active_rollback_plan": first["id"]}, first, allow_historical_inventory=True)
    with pytest.raises(PermissionError, match="INSUFFICIENT_VERIFIED_HISTORICAL_POINTS"):
        verified_plan(old + survivors, proofs, free_slots=2, excluded_ids={old[0]["Id"]})
    allowed = verified_plan(old + survivors, proofs, free_slots=1, excluded_ids={old[0]["Id"]})
    assert [x["target"]["id"] for x in allowed["retirements"]] == [old[1]["Id"]]


@pytest.mark.parametrize("change", ["recent_created", "recent_stopped", "malformed_created",
    "source_missing", "running", "named_volume", "auto_remove", "archive_oversize", "malformed_name"])
def test_v2_scoped_target_fail_closed_for_unsafe_evidence(change):
    r = _v2_scoped_row("20261110", 71)
    if change == "recent_created": r["Created"] = "2026-11-26T12:00:00Z"
    elif change == "recent_stopped": r["State"]["FinishedAt"] = "2026-11-26T12:00:00Z"
    elif change == "malformed_created": r.pop("Created")
    elif change == "source_missing": r["Config"]["Labels"].clear()
    elif change == "running": r["State"]["Running"] = True
    elif change == "named_volume": r["Mounts"] = [{"Type": "volume"}]
    elif change == "auto_remove": r["HostConfig"]["AutoRemove"] = True
    elif change == "archive_oversize": r["SizeRootFs"] = V2["maximum_archive_bytes_per_container"]
    elif change == "malformed_name": r["Name"] = "/jason-runtime-rollback-../foreign"
    assert p.descriptor(r, now=NOW, policy=V2) is None


def test_v2_scoped_missing_second_verified_recovery_point_denies_retirement():
    old = [_v2_scoped_row("20261110", 81), _v2_scoped_row("20261111", 82)]
    survivors = [_v2_scoped_row("20261125", 83), _v2_scoped_row("20261126", 84)]
    with pytest.raises(PermissionError, match="INSUFFICIENT_VERIFIED_HISTORICAL_POINTS"):
        verified_plan(old + survivors, {survivors[0]["Id"]: verified(survivors[0])}, free_slots=2)
