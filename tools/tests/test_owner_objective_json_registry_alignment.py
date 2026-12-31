"""Signed queue and concrete registry host using private SQLite/Docker boundaries."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace

import pytest

from test_json_registry_preservation import registry
from test_owner_objective_ticket_core_release import plan_args as ticket_args, pins
from test_owner_objective_journal_admission import PrivateJournal, producer_material
from test_pmv4_teams_objective_admission import case, NOW
from test_deploy_live_container_extensions import _live
from tools import owner_objective_json_registry_alignment as m
from tools import owner_objective_journal_admission as journal
from tools import owner_objective_maintenance_anchor as anchor
from tools import owner_objective_current_install_plan as p
from tools import deploy_live_container as clone
from tools.pmv4_teams_objective_store import RootObjectiveStore


def signed_plan(case, root, plan):
    prof = m.profile(plan)
    original, envelope, sign, verifier = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **prof.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=prof.policy_digest, allowed_capabilities=[m.CONTRACT[0]],
                              expires_at=(NOW + timedelta(minutes=10)).isoformat())
    ports = {**verifier.ports, "policy_digest": prof.policy_digest,
             "allowed_components": frozenset({m.COMPONENT}), "registered_profiles": (prof,)}
    admission = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(), profile=prof, at=NOW-timedelta(seconds=20))
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **admission)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **admission)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope, at=NOW,
                verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = m.SignedRegistryAlignmentDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return decision, clock, ports


@pytest.fixture
def private_registry(monkeypatch):
    # Bounded short fixture paths keep the real Owner-card length constraint.
    with tempfile.TemporaryDirectory(prefix="reg-host-",dir="/tmp") as name:
        generator = registry.__wrapped__(Path(name),monkeypatch)
        value = next(generator)
        try:
            yield value
        finally:
            try: next(generator)
            except StopIteration: pass


@pytest.fixture
def host_case(private_registry, case, monkeypatch, request):
    source, source_store, root = private_registry
    seed = ticket_args()
    native = json.loads(seed["native_config"]); native["source_sha"] = "3"*40
    seed["native_config"] = p.canonical(native)
    ledger = root / "ledger"; ledger.mkdir(mode=0o700)
    destination_dir = root / "shared"; destination_dir.mkdir(mode=0o700)
    destination = destination_dir / "json-playbooks.sqlite3"
    monkeypatch.setattr(m, "SOURCE", source)
    monkeypatch.setattr(m, "DESTINATION", destination)
    monkeypatch.setattr(p, "LEDGER", ledger)
    monkeypatch.setattr(p, "ANCHOR_HANDOFF", root / "handoff.json")
    for key, filename, content, mode in (
        ("CONFIG", "native.json", seed["native_config"], 0o600),
        ("OWNER_POLICY", "owner.json", seed["owner_policy"], 0o444)):
        path = root / filename; path.write_bytes(content); path.chmod(mode)
        monkeypatch.setattr(p, key, path)
    for key, filename in (("WORK_DB", "work.sqlite3"), ("PROMOTION_DB", "promotions.sqlite3")):
        path = root / filename
        db = sqlite3.connect(path); db.execute("CREATE TABLE preserved(value)"); db.close(); path.chmod(0o600)
        monkeypatch.setattr(m.ticket, key, path)
    def private_read(path, uid, mode, maximum=1_000_000, **kwargs):
        path = Path(path)
        assert path.is_relative_to(root) and path.resolve() == path and not path.is_symlink()
        assert path.stat().st_mode & 0o777 == mode
        raw = path.read_bytes()
        assert len(raw) <= maximum
        return raw
    def private_write(path, before, raw, mode):
        path = Path(path)
        assert path.is_relative_to(root) and path.resolve() == path and not path.is_symlink()
        actual = path.read_bytes() if path.exists() else None
        assert actual == before
        if before is None:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        else:
            path.write_bytes(raw); path.chmod(mode)
    monkeypatch.setattr(m.install, "read", private_read)
    monkeypatch.setattr(m.install, "write_root", private_write)
    monkeypatch.setattr(m.install, "root_dir", lambda path: (
        Path(path).is_relative_to(root) and Path(path).is_dir()) or pytest.fail("nonprivate Root directory"))
    boundary = pins()
    boundary["files_sha256"].update({"tools/owner_objective_journal_admission.py": "e"*64,
                                     "implementation/orchestrator/journal_sql.py": "e"*64,
                                     "tools/deploy_live_container.py": "e"*64})
    containers = {}
    events = []
    for index, name in enumerate(m.CONSUMERS, 1):
        row = _live(root / ("private-config-" + str(index)))
        row.update(Id=str(index)*64, Image="sha256:"+str(index+3)*64, Name="/"+name,
                   State=dict(Running=True, Health={"Status": "healthy"}, Pid=100+index, StartedAt="2026-11-29T10:00:00+00:00"))
        row["Config"]["Labels"] = {} if name == m.ticket.CONTAINER else {"fixture": name}
        env = m.ticket.environment(row)
        env.update(JASON_SOURCE_REVISION=str(index)*40,
            JASON_AUTONOMY_WORKER_DB=str(m.ticket.WORK_DB),
            JASON_AUTONOMY_PROMOTION_DB=str(m.ticket.PROMOTION_DB))
        env.pop(m.REGISTRY_ENV, None)
        row["Config"]["Env"] = [key+"="+value for key, value in env.items()]
        row["Mounts"] = [dict(Type="bind", Source=str(path), Destination=str(path), RW=True)
                         for path in (root,)]
        containers[name] = row

    private_journal = PrivateJournal(root / "journal")
    monkeypatch.setattr(journal, "_JournalHost", lambda: private_journal)
    def producers(before, *, require_running=False):
        values = producer_material(before)
        for name in journal.consumers.ROLES:
            row = containers.get(name)
            if row is None:
                values[name] = {"running":False,"absent":True}
                continue
            values[name].update(container_id=row["Id"],image_id=row["Image"],
                started_at=row["State"]["StartedAt"],running=row["State"]["Running"],
                configuration_sha256=m.ticket.config_fingerprint(row),
                process_environment_verified=row["State"]["Running"])
        return journal.validate_producers(values,before,require_running=require_running)
    private_journal.producers = producers
    before = journal.inspect_before()
    holder = SimpleNamespace(plan=None, interrupted=None, fail_once=None)
    # Constructor-time guard discovery must stay inside this private fixture.
    from tools import pmv4_host_release_guard
    private_guard = SimpleNamespace(host_mutation_quiescent=lambda: True)
    monkeypatch.setattr(pmv4_host_release_guard, "IndependentHostGuard", lambda: private_guard)
    host = m.RegistryAlignmentHost("1"*40, "2"*40)
    assert host.guard is private_guard
    @contextmanager
    def locked():
        assert not host._held
        host._held = True; events.append("lock")
        try:
            yield
        finally:
            if host._barrier is not None:
                host._barrier.close(); host._barrier = None
            host._held = False; events.append("unlock")
    host.lock = locked
    host.boundary_pins = lambda **kw: deepcopy(boundary)
    host._container = lambda name=m.ticket.CONTAINER: deepcopy(containers[name])
    host._optional_container = lambda name: deepcopy(containers.get(name))
    host._freeze = lambda: "a"*64
    host._protected = lambda: {"fixed-private-policy": "b"*64}
    host._peers = lambda: {name: dict(container_id=str(i+5)*64, image_id="sha256:"+str(i+5)*64,
                                    config_sha256="c"*64, running=name!="jason-pmv4-shadow-gateway")
                                for i, name in enumerate(m.PEERS)}
    def data(operation, value=None, *, working=False):
        events.append(operation)
        previous = Path.cwd()
        try:
            if working:
                os.chdir(host._workdir(host.plan))
            result = m.owner_data_port(dict(operation=operation, value=value))
            if holder.fail_once == operation:
                holder.fail_once = None
                raise RuntimeError("lost response after " + operation)
            return result
        finally:
            os.chdir(previous)
    host._data = data
    def docker(operation, *values, **kwargs):
        events.append("docker:"+operation)
        if operation in ("start", "stop"):
            ident = values[-1]
            row = next(value for key, value in containers.items() if key == ident or value["Id"] == ident)
            row["State"]["Running"] = operation == "start"
            if holder.fail_once == "docker:"+operation+":"+row["Name"].lstrip("/"):
                holder.fail_once = None
                raise RuntimeError("lost response after partial group pause")
            if operation == "start":
                row["State"]["StartedAt"] = (NOW+timedelta(seconds=len(events))).isoformat()
            # Simulate the actual final writer close/checkpoint at pause.
            if operation == "stop" and all(not item["State"]["Running"] for item in containers.values()):
                source_store.close()
        elif operation == "rm":
            key = next(key for key, value in containers.items() if value["Id"] == values[0])
            del containers[key]
        elif operation == "rename":
            containers[values[1]] = containers.pop(values[0])
            containers[values[1]]["Name"] = "/"+values[1]
        else:
            pytest.fail("unexpected Docker effect: "+operation)
        return b""
    host._docker = docker

    def process_proof(name, row, path, *, original=False):
        env = m.ticket.environment(row)
        setting = env.get(m.REGISTRY_ENV)
        expected = holder.plan.evidence["consumers"][name]["original_registry_setting"] if original else str(destination)
        assert setting == expected
        assert row["State"]["Running"]
        file_identity = None if original and name == m.ticket.CONTAINER else m._identity(m._file(path))
        owner = None
        if name == m.ticket.CONTAINER:
            owner = dict(container_id=row["Id"], lock_inode=500, lock_owner_pid=400)
        return dict(container_id=row["Id"], image_id=row["Image"], process_id=400, start_ticks=2000,
            boot_id="private-boot", registry_setting=setting, registry_file=file_identity,
            exclusive_owner=owner, proves_configuration_and_storage_only=True)
    host._process_proof = process_proof
    host._healthy = lambda name: deepcopy(containers[name])
    private_journal.ticket_owner = lambda: dict(container_id=containers[m.ticket.CONTAINER]["Id"],
        lock_owner_pid=400, container_init_pid=300, lock_inode=500, start_ticks=2000, boot_id="fixture-boot")
    def clone_main(args, *, lifecycle):
        assert lifecycle.caller_owns_rollback and lifecycle.caller_owns_readiness
        name = args[args.index("--live")+1]
        assert args[args.index("--image")+1] == containers[name]["Image"]
        assert args[args.index("--source-revision")+1] == m._source_revision(containers[name])
        assert args[args.index("--set-env")+1] == m.REGISTRY_ENV+"="+str(destination)
        assert "--add-readonly-bind" not in args and "--promote-image-tag" not in args
        assert private_journal.state()["barriers"] != before["barriers"]
        lifecycle.before_original_stop()
        old = containers.pop(name)
        rollback = args[args.index("--rollback")+1]
        old["Name"] = "/"+rollback; containers[rollback] = old
        current = deepcopy(old)
        current.update(Id=chr(ord("a")+m.CONSUMERS.index(name))*64, Name="/"+name)
        current["State"].update(Running=True, StartedAt="2026-11-29T10:01:00+00:00")
        env = m.ticket.environment(current); env[m.REGISTRY_ENV] = str(destination)
        current["Config"]["Env"] = [key+"="+value for key, value in env.items()]
        current["Config"]["Labels"] = m._after_labels(old["Config"]["Labels"],
            m._source_revision(old), holder.plan.digest)
        containers[name] = current
        events.append("clone:"+name)
        lifecycle.after_candidate_start()
        if holder.fail_once == "startup:"+name:
            holder.fail_once = None
            current["State"]["Running"] = False
            raise RuntimeError("candidate stopped during first startup")
        if holder.fail_once == "clone:"+name:
            holder.fail_once = None
            raise RuntimeError("lost clone response")
        print("DEPLOYMENT=STARTED_AWAITING_CALLER_READBACK")
        return 0
    monkeypatch.setattr(clone, "main", clone_main)
    consumers = {name: dict(container_id=row["Id"], image_id=row["Image"],
        source_revision=m._source_revision(row),
        before_config_sha256=m.ticket.config_fingerprint(row),
        after_config_sha256=m.ticket.config_fingerprint(row, env_delta={m.REGISTRY_ENV: str(destination)}),
        labels_sha256=m._hash(row["Config"]["Labels"]), original_registry_setting=None,
        configuration_contract={"registry_setting":m.REGISTRY_ENV,
            "parsed_fixed_destination":str(destination), "application_composed":False})
        for name, row in containers.items()}
    args = dict(source_sha="1"*40, reviewed_sha="2"*40, rollback_sha="3"*40,
        owner_policy=seed["owner_policy"], native_config=seed["native_config"],
        evidence=dict(source_registry=data("source-evidence"),
            destination_directory=m._directory(destination.parent), destination_absent=True,
            consumers=consumers, canonical_files=host._canonical(), protected_peers=host._peers(),
            protected_files=host._protected(), freeze_sha256=host._freeze(), owner_lock_inode=500,
            journal_admission=before, boundary_sha256=m._hash(boundary), root_ledger_device=ledger.stat().st_dev))
    retired = None
    if getattr(request, "param", False):
        from test_owner_objective_ticket_core_release import private_retired_boundary
        retired = private_retired_boundary(monkeypatch, root)
        args["evidence"].pop("freeze_sha256")
        args["evidence"]["release_policy_sha256"] = "d"*64
    plan = m.build_plan(**args); holder.plan = plan
    decision, clock, ports = signed_plan(case, root / "signed-root", plan)
    monkeypatch.setattr(m,"datetime",SimpleNamespace(now=lambda tz:clock[0]))
    ref, outcome = decision.retained(plan); assert outcome is None
    host.plan = plan; host._own_reference = ref
    host.inspect = lambda: plan
    host.inspect_for_teams = lambda current, claim: plan if current == plan and claim == ref else None
    monkeypatch.setattr(anchor, "context", lambda *a, **k: (json.loads(plan.native_config), decision.store, ports))
    monkeypatch.setattr(m, "_historical_context", lambda current, boundary: (decision.store, ports))
    yield SimpleNamespace(host=host, plan=plan, args=args, decision=decision, clock=clock,
        ports=ports, ref=ref, root=root, source=source, destination=destination,
        containers=containers, events=events, journal=private_journal, boundary=boundary,
        holder=holder, store=source_store, retired=retired)
    private_journal.close()


def dispatch(c, monkeypatch):
    body = dict(scope_sha256=c.plan.digest, reference=c.ref)
    p.ANCHOR_HANDOFF.write_bytes(p.canonical(body)); p.ANCHOR_HANDOFF.chmod(0o400)
    return m.dispatch_alignment_handoff(c.boundary, body,
        host_factory=lambda *args: c.host, context_factory=lambda *args: (c.decision.store,c.ports))


def begin(c):
    c.host._decision = c.decision
    with c.host.lock():
        c.host.retain_intent(m.retained_intent(c.plan,c.ref))


def latest_write(c, text="post-cutover-lifecycle"):
    with sqlite3.connect(c.destination) as db:
        db.execute("INSERT INTO retained_extra(text_value,bytes_value,real_value) VALUES(?,?,?)",
                   (text,b"must-survive",9.5))
        db.commit()


def test_signed_queue_clones_same_images_and_proves_shared_storage(host_case, monkeypatch):
    c = host_case
    result = dispatch(c, monkeypatch)
    assert result["status"] == "verified"
    assert not p.ANCHOR_HANDOFF.exists()
    assert c.destination.exists() and c.source.exists()
    before = c.plan.evidence["source_registry"]["logical"]
    assert m.database_evidence(c.destination)["logical"] == before
    assert c.journal.events == ["pause","resume"]
    assert all(c.containers[name]["Image"] == c.plan.evidence["consumers"][name]["image_id"] for name in m.CONSUMERS)
    pause = c.events.index("docker:stop")
    assert c.events.index("capture-before") > pause
    assert c.events.index("publish") < c.events.index("clone:jason-runtime")
    result_record = c.host._read_record(c.plan,"result")
    assert result_record["readback"]["establishes_worker_policy_readiness"] is False


def test_real_profile_exposes_full_data_and_global_pause_scope(host_case):
    c = host_case; value = m.profile(c.plan).material()
    assert value["steps"][0]["arguments"]["action_id"] == m.ACTION
    assert "all 2 versions" in value["impact"]
    assert "Rollback" in value["impact"] and "every later canonical write" in value["impact"]
    assert c.plan.scope()["changes_authority"] is False
    assert c.plan.scope()["unchanged_images"] is True
    assert c.plan.scope()["journal_effect"]["provider_replay"] is False


@pytest.mark.parametrize("failure", ["publish","clone:jason-runtime","clone:jason-mcp-pilot","clone:jason-pmv4-ticket-core"])
def test_effect_response_loss_rolls_back_exact_originals_without_losing_registry(host_case, failure):
    c = host_case; c.holder.fail_once = failure
    with pytest.raises(RuntimeError):
        m.transact(c.plan,host=c.host,decision=c.decision)
    assert not c.destination.exists()
    assert m.database_evidence(c.source)["logical"] == c.plan.evidence["source_registry"]["logical"]
    assert all(c.containers[name]["Id"] == c.plan.evidence["consumers"][name]["container_id"] for name in m.CONSUMERS)
    assert c.host.terminal_result(c.plan,c.ref) == "json_registry_alignment_rollback_verified"
    assert c.journal.events[-1] == "resume"


def test_recovery_preserves_committed_post_cutover_write(host_case):
    c = host_case; begin(c)
    with c.host.lock():
        c.host.align(c.plan,c.ref)
    latest_write(c)
    # An interrupted cutover with an unavailable current consumer proof rolls
    # back through the retained original claim, preserving latest destination data.
    original_verify = c.host.verify_aligned
    c.host.verify_aligned = lambda *args: (_ for _ in ()).throw(PermissionError("lost readiness"))
    c.clock[0] += timedelta(days=1)
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    assert result["status"] == "json_registry_alignment_rollback_verified"
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "post-cutover-lifecycle"
    assert not c.destination.exists()
    assert c.host._snapshot_path(c.plan,"latest").exists()
    assert c.events.count("publish") == 1
    c.host.verify_aligned = original_verify


def test_success_receipt_loss_recovers_expired_original_without_reclone(host_case):
    c = host_case; begin(c)
    with c.host.lock():
        c.host.align(c.plan,c.ref)
        c.host.verify_aligned(c.plan,c.ref)
        c.host.record_result(c.plan,c.ref,"json_registry_alignment_verified")
    before = list(c.events); c.clock[0] += timedelta(days=1)
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    assert result["status"] == "verified"
    assert [event for event in c.events[len(before):] if event.startswith("clone:")] == []
    assert c.events.count("publish") == 1


def test_lost_restore_response_reconciles_then_preserves_later_original_writes(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    latest_write(c)
    c.holder.fail_once = "restore"
    with c.host.lock(), pytest.raises(RuntimeError,match="lost response"):
        c.host.rollback(c.plan,c.ref)
    c.clock[0] += timedelta(days=1)
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    assert result["status"] == "json_registry_alignment_rollback_verified"
    with sqlite3.connect(c.source) as db:
        db.execute("INSERT INTO retained_extra(text_value) VALUES('later-original-write')")
        db.commit()
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "later-original-write"
    assert c.events.count("publish") == 1


def test_inactive_original_drift_is_never_overwritten_by_rollback(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    with sqlite3.connect(c.source) as db:
        db.execute("INSERT INTO retained_extra(text_value) VALUES('foreign-original-write')")
        db.commit()
    with c.host.lock(), pytest.raises(PermissionError,match="INACTIVE_SOURCE_DRIFT"):
        c.host.rollback(c.plan,c.ref)
    assert c.destination.exists()
    assert "restore" not in c.events


@pytest.mark.parametrize("damage", ["foreign_image","foreign_config","foreign_labels"])
def test_unrelated_consumer_cannot_be_removed_during_recovery(host_case,damage):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    row = c.containers["jason-mcp-pilot"]
    if damage == "foreign_image": row["Image"] = "sha256:"+"f"*64
    elif damage == "foreign_config": row["Config"]["Env"].append("FOREIGN_SETTING=true")
    else: row["Config"]["Labels"]["foreign"] = "replacement"
    start = len(c.events)
    with c.host.lock(), pytest.raises(PermissionError):
        c.host.rollback(c.plan,c.ref)
    assert "docker:rm" not in c.events[start:]


def test_legacy_admission_and_wrong_original_claim_deny_before_effects(host_case):
    c = host_case
    wrong = deepcopy(c.boundary); wrong["admitted_actions"] = []
    with pytest.raises(PermissionError): m.admission(wrong)
    row = m.retained_intent(c.plan,c.ref)
    row["teams_claim"]["claim_id"] = "f"*64
    before = list(c.events)
    with pytest.raises(PermissionError):
        m.recover(row,host=c.host,decision=c.decision)
    assert c.events[len(before):] == ["lock","unlock"]


def test_same_source_config_alignment_is_explicit_but_no_arbitrary_path_or_image_delta(host_case):
    c = host_case; args = deepcopy(c.args)
    args["source_sha"] = args["rollback_sha"]
    assert m.profile(m.build_plan(**args)).expected_steps()[0]["arguments"]["action_id"] == m.ACTION
    args["evidence"]["consumers"]["jason-runtime"]["original_registry_setting"] = "/unreviewed.sqlite3"
    with pytest.raises(PermissionError): m.build_plan(**args)


def test_partial_private_latest_snapshot_is_recovered_from_canonical_data(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    latest_write(c)
    working = c.host._workdir(c.plan) / "latest.sqlite3"
    working.write_bytes(b"incomplete private backup"); working.chmod(0o600)
    with c.host.lock():
        c.host.rollback(c.plan,c.ref)
        c.host.verify_original(c.plan,c.ref)
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "post-cutover-lifecycle"


@pytest.mark.parametrize("setting", ["exact","absent","foreign"])
def test_actual_process_environment_and_filesystem_proof(host_case,monkeypatch,setting):
    import subprocess
    import sys
    c = host_case
    before = m.database_evidence(c.source)
    snapshot = c.root / "process-proof.sqlite3"
    evidence = m.capture_snapshot(c.source,snapshot,expected_source=before)
    m.publish_snapshot(snapshot,c.destination,expected_snapshot=evidence)
    env = {"PATH":"/usr/bin:/bin","PYTHONDONTWRITEBYTECODE":"1"}
    if setting != "absent":
        env[m.REGISTRY_ENV] = str(c.destination) if setting == "exact" else "/foreign/registry.sqlite3"
    child = subprocess.Popen([sys.executable,"-B","-c",
                              "import sys;sys.stdout.buffer.write(b\"R\");sys.stdout.buffer.flush();sys.stdin.buffer.read(1)"],
                             stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    try:
        import select
        assert select.select([child.stdout], [], [], 10)[0] and child.stdout.read(1) == b"R"
        row = deepcopy(c.containers["jason-runtime"])
        row["State"]["Pid"] = child.pid
        c.host._container = lambda name: deepcopy(row)
        def settings_transport(*args, **kwargs):
            assert args == ("exec", "--user", "1000:1000", "-e", m.REGISTRY_ENV+"="+str(c.destination),
                row["Id"], "python", "-B", "-c", m._SETTINGS_PROGRAM, "jason-runtime")
            assert kwargs == {"timeout": 20}
            return m.p.canonical(c.plan.evidence["consumers"]["jason-runtime"]["configuration_contract"])
        c.host._docker = settings_transport
        method = m.RegistryAlignmentHost._process_proof
        if setting == "exact":
            proof = method(c.host,"jason-runtime",row,c.destination)
            assert proof["process_id"] == child.pid
            assert proof["registry_file"]["inode"] == c.destination.stat().st_ino
            assert proof["proves_configuration_and_storage_only"] is True
        else:
            with pytest.raises(PermissionError,match="ACTUAL_PROCESS_REGISTRY_SETTING"):
                method(c.host,"jason-runtime",row,c.destination)
    finally:
        child.communicate(b"x",timeout=10)


@pytest.mark.parametrize("data_request", [
    {"operation":"source-evidence","value":{"path":"/foreign.sqlite3"}},
    {"operation":"arbitrary-sql","value":"DELETE FROM json_playbooks"},
    {"operation":"source-evidence","value":None,"path":"/foreign.sqlite3"},
])
def test_fixed_data_port_rejects_arbitrary_path_query_and_operation(registry,data_request):
    with pytest.raises(PermissionError):
        m.owner_data_port(data_request)


def test_current_owner_policy_drift_blocks_even_recovery_effects(host_case):
    c = host_case; begin(c)
    p.OWNER_POLICY.chmod(0o644); p.OWNER_POLICY.write_text("{}"); p.OWNER_POLICY.chmod(0o444)
    start = len(c.events)
    with c.host.lock(), pytest.raises(PermissionError,match="NATIVE_OWNER_REGISTRATION_CHANGED"):
        c.host.rollback(c.plan,c.ref)
    assert not any(event.startswith("docker:") or event in ("restore","publish") for event in c.events[start:])


@pytest.mark.parametrize("name", ["jason-pmv4-ticket-core", "jason-runtime"])
def test_partial_group_stop_response_loss_restores_all_originals(host_case,name):
    c = host_case; c.holder.fail_once = "docker:stop:"+name
    with pytest.raises(RuntimeError,match="partial group pause"):
        m.transact(c.plan,host=c.host,decision=c.decision)
    assert not c.destination.exists()
    assert all(c.containers[item]["State"]["Running"] for item in m.CONSUMERS)
    assert all(c.containers[item]["Id"] == c.plan.evidence["consumers"][item]["container_id"] for item in m.CONSUMERS)
    assert c.host.terminal_result(c.plan,c.ref) == "json_registry_alignment_rollback_verified"


def test_recovery_after_originals_resumed_never_recopies_stale_snapshot(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    latest_write(c)
    with c.host.lock(): c.host.rollback(c.plan,c.ref)
    assert c.host.terminal_result(c.plan,c.ref) is None
    with sqlite3.connect(c.source) as db:
        db.execute("INSERT INTO retained_extra(text_value) VALUES('new-write-after-original-resume')")
        db.commit()
    before = c.events.count("restore")
    c.clock[0] += timedelta(days=1)
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    assert result["status"] == "json_registry_alignment_rollback_verified"
    assert c.events.count("restore") == before
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "new-write-after-original-resume"


def test_cleanup_response_loss_uses_retained_latest_data_without_second_restore(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    latest_write(c)
    c.holder.fail_once = "remove-destination"
    with c.host.lock(), pytest.raises(RuntimeError,match="lost response"):
        c.host.rollback(c.plan,c.ref)
    assert not c.destination.exists()
    before = c.events.count("restore")
    result = m.recover(m.retained_intent(c.plan,c.ref),host=c.host,decision=c.decision)
    assert result["status"] == "json_registry_alignment_rollback_verified"
    assert c.events.count("restore") == before
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "post-cutover-lifecycle"


def test_protected_peer_running_state_is_preserved_without_starting_shadow(host_case):
    c = host_case
    assert c.plan.evidence["protected_peers"]["jason-pmv4-shadow-gateway"]["running"] is False
    begin(c)
    before = c.host._peers()
    c.host._peers = lambda: {name: dict(value,running=True) for name,value in before.items()}
    start = len(c.events)
    with c.host.lock(), pytest.raises(PermissionError,match="PROTECTED_STATE_CHANGED"):
        c.host.rollback(c.plan,c.ref)
    assert not any(event.startswith("docker:") for event in c.events[start:])


def test_failed_new_ticket_core_start_can_restore_continuously_fenced_original(host_case):
    c = host_case; c.holder.fail_once = "startup:"+m.ticket.CONTAINER
    with pytest.raises(RuntimeError,match="first startup"):
        m.transact(c.plan,host=c.host,decision=c.decision)
    assert all(c.containers[name]["Id"] == c.plan.evidence["consumers"][name]["container_id"] for name in m.CONSUMERS)
    assert not c.destination.exists()
    assert c.host.terminal_result(c.plan,c.ref) == "json_registry_alignment_rollback_verified"


def test_stopped_candidate_after_admission_resumed_cannot_use_startup_exception(host_case):
    c = host_case; begin(c)
    with c.host.lock(): c.host.align(c.plan,c.ref)
    c.containers[m.ticket.CONTAINER]["State"]["Running"] = False
    start = len(c.events)
    with c.host.lock(), pytest.raises(PermissionError):
        c.host.rollback(c.plan,c.ref)
    assert not any(event in ("restore","remove-destination","docker:rm") for event in c.events[start:])
    assert c.destination.exists()


@pytest.mark.parametrize("name", m.CONSUMERS)
def test_pure_installed_settings_contract_uses_the_fixed_registry_variable(tmp_path,name):
    import subprocess
    import sys
    env = os.environ.copy()
    env.update(JASON_JSON_PLAYBOOK_DB="/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3",
               JASON_OLLAMA_MODEL="qwen3:1.7b",PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable,"-B","-c",m._SETTINGS_PROGRAM,name],
                            env=env,cwd=tmp_path,capture_output=True,text=True,timeout=20)
    assert result.returncode == 0,result.stderr
    assert json.loads(result.stdout) == {
        "registry_setting":"JASON_JSON_PLAYBOOK_DB",
        "parsed_fixed_destination":"/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3",
        "application_composed":False}


def _mcp_health_fixture(c, monkeypatch, *, raw=None):
    row = c.containers["jason-mcp-pilot"]
    row["State"].pop("Health", None)
    row["Config"].pop("Healthcheck", None)
    value = dict(status="ok", service="jason-mcp", mode="read-only",
                 write_tools_enabled=False, write_capabilities=[], mcp_path="/mcp")
    calls = []
    def docker(*args, **kwargs):
        assert args == ("exec", "--user", "1000:1000", row["Id"], "python3", "-I", "-B", "-c",
                        m.a.MCP_HEALTH_PROGRAM)
        assert kwargs == {"timeout": 15}
        calls.append(args)
        return json.dumps(value).encode() if raw is None else raw
    monkeypatch.setattr(c.host, "_docker", docker)
    return row, value, calls


@pytest.mark.parametrize("actions", [[], ["private.existing.action"]])
def test_realistic_mcp_without_docker_health_uses_fixed_bound_readiness(host_case, monkeypatch, actions):
    c = host_case
    row, value, calls = _mcp_health_fixture(c, monkeypatch)
    value.update(write_capabilities=actions, write_tools_enabled=bool(actions),
                 mode="governed-read-plus-actions" if actions else "read-only")
    original = deepcopy(row)
    assert m.RegistryAlignmentHost._consumer_ready(c.host, "jason-mcp-pilot", deepcopy(row)) == original
    polling = []
    monkeypatch.setattr(clone, "_health", lambda *args: polling.append(args))
    assert m.RegistryAlignmentHost._healthy(c.host, "jason-mcp-pilot") == original
    assert polling == [(row["Id"], "http://127.0.0.1:8000/healthz", 60, 2.0, "python")]
    assert len(calls) == 2 and row == original
    assert "Health" not in row["State"] and "Healthcheck" not in row["Config"]


@pytest.mark.parametrize("delta", [
    {"status": "error"}, {"service": "another-service"}, {"mcp_path": "/other"},
    {"mode": "governed-read-plus-actions"}, {"write_tools_enabled": 1},
    {"write_capabilities": ["exact.action", "exact.action"], "write_tools_enabled": True,
     "mode": "governed-read-plus-actions"},
    {"write_capabilities": [None]}, {"write_capabilities": "exact.action"},
])
def test_mcp_readiness_rejects_unready_or_inconsistent_response(host_case, monkeypatch, delta):
    row, value, _ = _mcp_health_fixture(host_case, monkeypatch)
    value.update(delta)
    with pytest.raises(PermissionError, match="MCP_READINESS_RESPONSE"):
        m.RegistryAlignmentHost._consumer_ready(host_case.host, "jason-mcp-pilot", deepcopy(row))


@pytest.mark.parametrize("raw", [
    b"not JSON", b'{"status":"ok","status":"error"}', b"[]", b" " * 65537,
])
def test_mcp_readiness_rejects_malformed_duplicate_or_oversized_payload(host_case, monkeypatch, raw):
    row, _, _ = _mcp_health_fixture(host_case, monkeypatch, raw=raw)
    with pytest.raises(PermissionError):
        m.RegistryAlignmentHost._consumer_ready(host_case.host, "jason-mcp-pilot", deepcopy(row))


@pytest.mark.parametrize("field", ["container", "image", "pid", "started_at", "configuration"])
def test_mcp_readiness_rejects_current_container_or_process_drift(host_case, monkeypatch, field):
    c = host_case
    row, _, _ = _mcp_health_fixture(c, monkeypatch)
    original = deepcopy(row)
    docker = c.host._docker
    def drift(*args, **kwargs):
        result = docker(*args, **kwargs)
        if field == "container":
            row["Id"] = "f" * 64
        elif field == "image":
            row["Image"] = "sha256:" + "f" * 64
        elif field == "pid":
            row["State"]["Pid"] += 1
        elif field == "started_at":
            row["State"]["StartedAt"] = "2026-11-29T10:03:00+00:00"
        else:
            row["Config"]["Env"].append("UNREVIEWED_CHANGE=1")
        return result
    monkeypatch.setattr(c.host, "_docker", drift)
    with pytest.raises(PermissionError, match="MCP_PROCESS_CHANGED"):
        m.RegistryAlignmentHost._consumer_ready(c.host, "jason-mcp-pilot", original)


@pytest.mark.parametrize("name", ["jason-runtime", "jason-pmv4-ticket-core"])
def test_runtime_and_ticket_core_still_require_docker_health(host_case, monkeypatch, name):
    row = deepcopy(host_case.containers[name])
    row["State"].pop("Health")
    monkeypatch.setattr(host_case.host, "_docker", lambda *a, **k: pytest.fail("MCP health port used for another consumer"))
    with pytest.raises(PermissionError, match="EXISTING_CONSUMER_HEALTH"):
        m.RegistryAlignmentHost._consumer_ready(host_case.host, name, row)


@pytest.mark.parametrize("status,body,allowed", [
    (200, b'{"status":"ok"}', True), (503, b'{"status":"error"}', False),
    (200, b"", False), (200, b"x" * 65537, False),
])
def test_mcp_fixed_http_probe_checks_status_and_bounded_body(monkeypatch, status, body, allowed):
    import io
    import sys
    import urllib.request
    output = io.BytesIO()
    calls = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size):
            assert size == 65537
            return body
    Response.status = status
    def opened(url, *, timeout):
        assert url == "http://127.0.0.1:8000/healthz" and timeout == 5
        calls.append(url)
        return Response()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
        patch.setattr(urllib.request, "urlopen", opened)
        if allowed:
            exec(m.a.MCP_HEALTH_PROGRAM, {})
        else:
            with pytest.raises(AssertionError):
                exec(m.a.MCP_HEALTH_PROGRAM, {})
    assert calls == ["http://127.0.0.1:8000/healthz"]
    assert output.getvalue() == (body if allowed else b"")


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_alignment_uses_same_signed_storage_transaction(host_case, monkeypatch):
    c = host_case
    assert c.plan.scope()["global_freeze"] == "retired-normal-release-policy-preserved"
    assert "freeze_sha256" not in c.plan.evidence
    assert dispatch(c, monkeypatch)["status"] == "verified"
    assert m.database_evidence(c.destination)["logical"] == c.plan.evidence["source_registry"]["logical"]
    assert m.restore_intent(m.retained_intent(c.plan, c.ref)) == (c.plan, c.ref)


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_alignment_policy_drift_fails_before_mutation(host_case, monkeypatch):
    c = host_case
    begin(c)
    c.retired["digest"] = "e"*64
    prior = list(c.events)
    with c.host.lock(), pytest.raises(PermissionError, match="PROTECTED_STATE_CHANGED"):
        c.host.align(c.plan, c.ref)
    assert not c.destination.exists()
    assert c.events == prior + ["lock", "unlock"]


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_alignment_recovers_latest_writes_under_configured_emergency_freeze(host_case):
    c = host_case
    begin(c)
    with c.host.lock():
        c.host.align(c.plan, c.ref)
    latest_write(c)
    c.retired["frozen"] = True
    c.host.verify_aligned = lambda *args: (_ for _ in ()).throw(PermissionError("lost readiness"))
    c.clock[0] += timedelta(days=1)
    result = m.recover(m.retained_intent(c.plan, c.ref), host=c.host, decision=c.decision)
    assert result["status"] == "json_registry_alignment_rollback_verified"
    with sqlite3.connect(c.source) as db:
        assert db.execute("SELECT text_value FROM retained_extra ORDER BY id DESC LIMIT 1").fetchone()[0] == "post-cutover-lifecycle"
    assert c.retired["frozen"] is True and not c.destination.exists()
    assert all(c.containers[name]["Id"] == c.plan.evidence["consumers"][name]["container_id"] for name in m.CONSUMERS)


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_alignment_freeze_blocks_new_forward_cutover(host_case):
    c = host_case
    begin(c)
    c.retired["frozen"] = True
    prior = list(c.events)
    with c.host.lock(), pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
        c.host.align(c.plan, c.ref)
    assert not c.destination.exists() and c.events == prior + ["lock", "unlock"]
