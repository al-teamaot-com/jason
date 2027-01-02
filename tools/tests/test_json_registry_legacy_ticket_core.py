"""Exact old Ticket Core source compatibility; private storage and signed claims."""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from test_owner_objective_json_registry_alignment import (
    host_case, private_registry, signed_plan, dispatch, begin, latest_write,
)
from test_pmv4_teams_objective_admission import case
from tools import owner_objective_json_registry_alignment as m
from tools import owner_objective_maintenance_anchor as anchor

ROOT = Path(__file__).resolve().parents[2]
# The repository source admission uses the real frozen aggregate, not a test pin.
SOURCE = "214159d247c1fbcead2ea5a5996a724e414325ab"
FIXED_MODULE = "/app/" + m.LEGACY_TICKET_MODULE


@pytest.fixture(scope="module")
def old_source():
    raw = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", m.LEGACY_TICKET_SOURCE + ":" + m.LEGACY_TICKET_MODULE],
        timeout=20,
    )
    assert sha256(raw).hexdigest() == m.LEGACY_TICKET_MODULE_SHA256
    subprocess.run(
        ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", m.LEGACY_TICKET_SOURCE, SOURCE],
        check=True, capture_output=True, timeout=20,
    )
    return raw


@pytest.fixture
def source_probe(tmp_path, old_source):
    """Map the one fixed /app file into a private mount for stdlib-only probing."""
    path = tmp_path / "composition.py"
    path.write_bytes(old_source)
    fixed = "path=Path(" + repr(FIXED_MODULE) + ")"
    assert m._LEGACY_TICKET_SETTINGS_PROGRAM.count(fixed) == 1
    program = m._LEGACY_TICKET_SETTINGS_PROGRAM.replace(fixed, "path=Path(" + repr(str(path)) + ")")
    # Preserve the logical container mount name while using the private file.
    program = program.replace("'module_path':str(path)", "'module_path':" + repr(FIXED_MODULE))
    def read(*, revision=m.LEGACY_TICKET_SOURCE, raw=None):
        path.write_bytes(old_source if raw is None else raw)
        environment = {"PATH": "/usr/bin:/bin", m.REGISTRY_ENV: str(m.DESTINATION),
                       "JASON_SOURCE_REVISION": revision, "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-I", "-B", "-c", program, m.ticket.CONTAINER],
            cwd=tmp_path, env=environment, capture_output=True, timeout=20, check=True)
        return result.stdout
    return read


def source_ports(c, monkeypatch, source_probe, *, raw=None, after=None):
    calls = []
    existing_docker = c.host._docker
    def git(*args):
        assert args in (
            ("merge-base", "--is-ancestor", m.LEGACY_TICKET_SOURCE, SOURCE),
            ("show", m.LEGACY_TICKET_SOURCE + ":" + m.LEGACY_TICKET_MODULE),
        )
        return subprocess.check_output(["git", "-C", str(ROOT), *args], timeout=20)
    monkeypatch.setattr(m.install, "git", git)
    def docker(*args, **kwargs):
        if args and args[0] == "exec":
            row = c.containers[m.ticket.CONTAINER]
            assert args == ("exec", "--user", "1000:1000", "-e",
                m.REGISTRY_ENV + "=" + str(m.DESTINATION), row["Id"], "python", "-B", "-c",
                m._LEGACY_TICKET_SETTINGS_PROGRAM, m.ticket.CONTAINER)
            assert kwargs == {"timeout": 20}
            calls.append(args)
            value = source_probe(raw=raw)
            if after:
                after(row)
            return value
        return existing_docker(*args, **kwargs)
    c.host._docker = docker
    return calls


@pytest.fixture
def legacy_case(host_case, case, monkeypatch, source_probe):
    c = host_case
    row = c.containers[m.ticket.CONTAINER]
    env = m.ticket.environment(row)
    env["JASON_SOURCE_REVISION"] = m.LEGACY_TICKET_SOURCE
    row["Config"]["Env"] = [key + "=" + value for key, value in env.items()]
    c.args.update(source_sha=SOURCE, reviewed_sha=SOURCE)
    saved = c.args["evidence"]["consumers"][m.ticket.CONTAINER]
    saved.update(source_revision=m.LEGACY_TICKET_SOURCE,
        before_config_sha256=m.ticket.config_fingerprint(row),
        after_config_sha256=m.ticket.config_fingerprint(row, env_delta={m.REGISTRY_ENV: str(c.destination)}),
        configuration_contract=m._legacy_ticket_contract())
    producer = c.args["evidence"]["journal_admission"]["producer_before"][m.ticket.CONTAINER]
    producer["configuration_sha256"] = m.ticket.config_fingerprint(row)
    c.plan = m.build_plan(**c.args)
    c.holder.plan = c.plan
    c.decision, c.clock, c.ports = signed_plan(case, c.root / "legacy-signed-root", c.plan)
    c.ref, outcome = c.decision.retained(c.plan)
    assert outcome is None
    c.host.plan = c.plan
    c.host.candidate = SOURCE
    c.host.reviewed = SOURCE
    c.host._own_reference = c.ref
    c.host.inspect = lambda: c.plan
    c.host.inspect_for_teams = lambda plan, ref: c.plan if plan == c.plan and ref == c.ref else None
    monkeypatch.setattr(anchor, "context",
        lambda *args, **kwargs: (json.loads(c.plan.native_config), c.decision.store, c.ports))
    monkeypatch.setattr(m, "_historical_context", lambda *args: (c.decision.store, c.ports))
    original_process_proof = c.host._process_proof
    def process_proof(name, row, path, *, original=False):
        result = original_process_proof(name, row, path, original=original)
        if name == m.ticket.CONTAINER:
            contract = c.host._configuration_contract(name, row=row)
            assert contract == c.plan.evidence["consumers"][name]["configuration_contract"]
            result.update(configuration_contract=contract, establishes_registry_consumption=False)
        return result
    c.host._process_proof = process_proof
    c.calls = source_ports(c, monkeypatch, source_probe)
    return c


def test_actual_immutable_old_source_has_no_parser_and_no_application_is_composed(old_source, source_probe):
    value = json.loads(source_probe())
    assert value == m._legacy_ticket_contract()
    assert b"registered_json_shadow_registry" not in old_source
    assert value["parsed_fixed_destination"] is None
    assert value["establishes_registry_consumption"] is False


def test_exact_legacy_host_probe_uses_current_id_and_retains_source_identity(legacy_case):
    c = legacy_case
    proof = c.host._configuration_contract(m.ticket.CONTAINER)
    assert proof == m._legacy_ticket_contract()
    assert c.calls[-1][5] == c.containers[m.ticket.CONTAINER]["Id"]
    assert c.plan.scope()["registry_nonconsumers"] == [m.ticket.CONTAINER]


@pytest.mark.parametrize("change", [
    lambda row: row["State"].update(Pid=9876),
    lambda row: row["State"].update(StartedAt="2026-11-29T13:00:00Z"),
    lambda row: row.update(Id="f"*64),
    lambda row: row.update(Image="sha256:"+"f"*64),
    lambda row: row["Config"]["Env"].append("UNREVIEWED_SETTING=true"),
    lambda row: row["State"].update(Running=False),
])
def test_source_proof_rejects_process_image_and_configuration_drift(
        legacy_case, monkeypatch, source_probe, change):
    c = legacy_case
    source_ports(c, monkeypatch, source_probe, after=change)
    with pytest.raises(PermissionError, match="SETTINGS_PROOF|SETTINGS_PROCESS"):
        c.host._configuration_contract(m.ticket.CONTAINER)


def test_changed_installed_source_without_parser_is_not_the_legacy_contract(
        legacy_case, old_source, monkeypatch, source_probe):
    c = legacy_case
    source_ports(c, monkeypatch, source_probe, raw=old_source+b"\n# unexpected local change\n")
    with pytest.raises(PermissionError, match="EXACT_SETTINGS_CONTRACT"):
        c.host._configuration_contract(m.ticket.CONTAINER)


@pytest.mark.parametrize("fault", ["not_ancestor", "different_source_bytes"])
def test_original_source_admission_is_required_before_the_legacy_probe(legacy_case, monkeypatch, fault):
    c = legacy_case
    def git(*args):
        if fault == "not_ancestor":
            raise subprocess.CalledProcessError(1, ["git", *args])
        return b"" if args[0] == "merge-base" else b"unreviewed source"
    monkeypatch.setattr(m.install, "git", git)
    with pytest.raises((PermissionError, subprocess.CalledProcessError)):
        c.host._configuration_contract(m.ticket.CONTAINER)
    assert c.calls == []


@pytest.mark.parametrize("name", m.CONSUMERS)
def test_missing_parser_has_no_generic_legacy_fallback(host_case, monkeypatch, name):
    c = host_case
    calls = []
    def docker(*args, **kwargs):
        calls.append(args)
        assert args[-2] == m._SETTINGS_PROGRAM
        raise subprocess.CalledProcessError(1, ["python", "-c", "missing parser"])
    c.host._docker = docker
    with pytest.raises(subprocess.CalledProcessError):
        c.host._configuration_contract(name)
    assert len(calls) == 1


@pytest.mark.parametrize("alter", [
    lambda args: args["evidence"]["consumers"][m.ticket.CONTAINER].update(source_revision="e"*40),
    lambda args: args["evidence"]["consumers"][m.ticket.CONTAINER]["configuration_contract"].update(
        parsed_fixed_destination=str(m.DESTINATION)),
    lambda args: args["evidence"]["consumers"][m.ticket.CONTAINER]["configuration_contract"].update(
        establishes_registry_consumption=True),
    lambda args: args["evidence"]["consumers"][m.ticket.CONTAINER]["configuration_contract"].update(
        has_registry_field=True),
    lambda args: args["evidence"]["consumers"][m.ticket.CONTAINER]["configuration_contract"].update(
        module_sha256="e"*64),
    lambda args: args["evidence"]["consumers"]["jason-runtime"].update(
        source_revision=m.LEGACY_TICKET_SOURCE, configuration_contract=m._legacy_ticket_contract()),
])
def test_reviewed_plan_rejects_forged_or_misapplied_nonconsumer_contract(legacy_case, alter):
    args = deepcopy(legacy_case.args)
    alter(args)
    with pytest.raises(PermissionError, match="UNCHANGED_IMAGE_EXACT_CONFIG_DELTA"):
        m.build_plan(**args)


def test_known_old_source_cannot_be_presented_as_a_parsing_consumer(legacy_case):
    args = deepcopy(legacy_case.args)
    args["evidence"]["consumers"][m.ticket.CONTAINER]["configuration_contract"] = {
        "registry_setting": m.REGISTRY_ENV, "parsed_fixed_destination": str(m.DESTINATION),
        "application_composed": False}
    with pytest.raises(PermissionError, match="UNCHANGED_IMAGE_EXACT_CONFIG_DELTA"):
        m.build_plan(**args)


def test_signed_queue_preserves_all_data_and_proves_legacy_storage_only(legacy_case, monkeypatch):
    c = legacy_case
    result = dispatch(c, monkeypatch)
    assert result["status"] == "verified"
    assert m.database_evidence(c.destination)["logical"] == c.plan.evidence["source_registry"]["logical"]
    assert m.restore_intent(m.retained_intent(c.plan, c.ref)) == (c.plan, c.ref)
    receipt = c.host._read_record(c.plan, "result")
    proof = receipt["readback"]["consumers"][m.ticket.CONTAINER]
    assert proof["configuration_contract"] == m._legacy_ticket_contract()
    assert proof["registry_file"]["inode"] == c.destination.stat().st_ino
    assert proof["establishes_registry_consumption"] is False
    assert receipt["readback"]["establishes_worker_policy_readiness"] is False
    assert c.events.count("clone:"+m.ticket.CONTAINER) == 1
    assert all(c.containers[name]["Image"] == c.plan.evidence["consumers"][name]["image_id"]
               for name in m.CONSUMERS)


def test_latest_write_survives_original_image_rollback_with_legacy_limitation(legacy_case):
    c = legacy_case
    begin(c)
    with c.host.lock():
        c.host.align(c.plan, c.ref)
    latest_write(c)
    latest = m.database_evidence(c.destination)["logical"]
    with c.host.lock():
        c.host.rollback(c.plan, c.ref)
        c.host.verify_original(c.plan, c.ref)
        c.host.record_result(c.plan, c.ref, "json_registry_alignment_rollback_verified")
    assert m.database_evidence(c.source)["logical"] == latest
    assert not c.destination.exists()
    proof = c.host._read_record(c.plan, "result")["readback"]["consumers"][m.ticket.CONTAINER]
    assert proof["registry_file"] is None
    assert proof["configuration_contract"] == m._legacy_ticket_contract()
    assert proof["establishes_registry_consumption"] is False


def test_completed_cutover_recovery_after_expiry_does_not_reclone(legacy_case):
    c = legacy_case
    begin(c)
    with c.host.lock():
        c.host.align(c.plan, c.ref)
        c.host.verify_aligned(c.plan, c.ref)
        c.host.record_result(c.plan, c.ref, "json_registry_alignment_verified")
    c.clock[0] += timedelta(hours=2)
    before = list(c.events)
    result = m.recover(m.retained_intent(c.plan, c.ref), host=c.host, decision=c.decision)
    assert result["status"] == "verified"
    assert not any(event.startswith("clone:") or event in {"publish", "restore", "docker:stop"}
                   for event in c.events[len(before):])


@pytest.mark.parametrize("fault", ["missing_contract", "false_consumption", "changed_source"])
def test_historical_receipt_cannot_hide_or_change_legacy_nonconsumption(legacy_case, monkeypatch, fault):
    c = legacy_case
    dispatch(c, monkeypatch)
    path = c.host._path(c.plan, "result")
    receipt = json.loads(path.read_bytes())
    proof = receipt["readback"]["consumers"][m.ticket.CONTAINER]
    if fault == "missing_contract":
        proof.pop("configuration_contract")
    elif fault == "false_consumption":
        proof["establishes_registry_consumption"] = True
    else:
        proof["configuration_contract"]["module_sha256"] = "e"*64
    path.chmod(0o600)
    path.write_bytes(m.p.canonical(receipt))
    path.chmod(0o400)
    with pytest.raises(PermissionError, match="RETAINED_LEGACY_NONCONSUMER_RECEIPT"):
        c.host.terminal_result(c.plan, c.ref)


def test_production_length_owner_review_discloses_old_nonconsumer_within_existing_budget(
        legacy_case, monkeypatch):
    args = deepcopy(legacy_case.args)
    monkeypatch.setattr(m, "SOURCE", Path("/var/lib/jason/openclaw/json-playbooks.sqlite3"))
    monkeypatch.setattr(m, "DESTINATION", Path("/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3"))
    for name, row in args["evidence"]["consumers"].items():
        row["configuration_contract"] = (m._legacy_ticket_contract() if name == m.ticket.CONTAINER else {
            "registry_setting": m.REGISTRY_ENV, "parsed_fixed_destination": str(m.DESTINATION),
            "application_composed": False})
    plan = m.build_plan(**args)
    profile = m.profile(plan)
    material = profile.material()
    text = material["impact"]
    assert len(text) <= 800
    assert m.LEGACY_TICKET_SOURCE in text
    assert "registry nonconsumer" in text and "separate reviewed image release" in text
    assert str(m.SOURCE) in text and str(m.DESTINATION) in text
    assert "Runtime/MCP parsers" in text and "every later canonical write" in text
    assert plan.scope()["unchanged_images"] is True
    assert plan.scope()["establishes_worker_policy_readiness"] is False


def test_real_original_process_and_canonical_inode_remain_required_for_legacy_proof(
        legacy_case, monkeypatch):
    c = legacy_case
    before = m.database_evidence(c.source)
    image = c.root / "legacy-process-proof.sqlite3"
    snapshot = m.capture_snapshot(c.source, image, expected_source=before)
    m.publish_snapshot(image, c.destination, expected_snapshot=snapshot)
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
           m.REGISTRY_ENV: str(c.destination), "JASON_SOURCE_REVISION": m.LEGACY_TICKET_SOURCE}
    child = subprocess.Popen([sys.executable, "-B", "-c", "import sys;sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    try:
        row = c.containers[m.ticket.CONTAINER]
        row["State"]["Pid"] = child.pid
        c.host._owner = lambda: dict(container_id=row["Id"], lock_inode=500, lock_owner_pid=child.pid)
        proof = m.RegistryAlignmentHost._process_proof(c.host, m.ticket.CONTAINER, deepcopy(row), c.destination)
        assert proof["process_id"] == child.pid
        assert proof["registry_file"]["inode"] == c.destination.stat().st_ino
        assert proof["configuration_contract"] == m._legacy_ticket_contract()
        assert proof["establishes_registry_consumption"] is False
    finally:
        child.communicate(b"x", timeout=10)

# The immutable repair branch was never merged, so the isolated protected-main
# shallow fixture exposes remotely verified ancestry and the identical composition
# blob through the Git port. The protected review bytes remain real.
def repaired_ports(c, monkeypatch, source_probe, old_source, *, fault=None):
    revision = m.LEGACY_REPAIRED_TICKET_SOURCE
    c.host.candidate = "b2d01815228535911069f39a08b63141afa9339e"
    row = c.containers[m.ticket.CONTAINER]
    env = m.ticket.environment(row)
    env["JASON_SOURCE_REVISION"] = revision
    row["Config"]["Env"] = [key + "=" + value for key, value in env.items()]
    review_path = m.LEGACY_REPAIRED_TICKET_REVIEW + ":" + m.LEGACY_REPAIRED_TICKET_REVIEW_PATH
    calls, probes = [], []
    def git(*args):
        calls.append(args)
        if args == ("merge-base", "--is-ancestor", m.LEGACY_TICKET_SOURCE, revision):
            if fault == "projection_lineage":
                raise subprocess.CalledProcessError(1, ["git", *args])
            return b""
        if args == ("show", revision + ":" + m.LEGACY_TICKET_MODULE):
            return b"unreviewed composition" if fault == "projection_hash" else old_source
        if args == ("merge-base", "--is-ancestor", m.LEGACY_REPAIRED_TICKET_REVIEW, c.host.candidate):
            if fault == "review_lineage":
                raise subprocess.CalledProcessError(1, ["git", *args])
            return b""
        if args == ("merge-base", "--is-ancestor", m.LEGACY_TICKET_SOURCE, c.host.candidate):
            if fault == "main_lineage":
                raise subprocess.CalledProcessError(1, ["git", *args])
            return b""
        result = subprocess.check_output(["git", "-C", str(ROOT), *args], timeout=20)
        if args == ("show", review_path) and fault == "review_hash":
            return result + b" "
        return result
    monkeypatch.setattr(m.install, "git", git)
    def docker(*args, **kwargs):
        assert args == ("exec", "--user", "1000:1000", "-e", m.REGISTRY_ENV + "=" +
                        str(m.DESTINATION), row["Id"], "python", "-B", "-c",
                        m._LEGACY_TICKET_SETTINGS_PROGRAM, m.ticket.CONTAINER)
        probes.append(args)
        return source_probe(revision=revision, raw=old_source+b"\n# changed" if fault == "installed_hash" else None)
    c.host._docker = docker
    return calls, probes


def test_exact_repaired_core_is_verified_only_as_legacy_nonconsumer(legacy_case, monkeypatch, source_probe, old_source):
    c = legacy_case
    calls, probes = repaired_ports(c, monkeypatch, source_probe, old_source)
    proof = c.host._configuration_contract(m.ticket.CONTAINER)
    assert proof == m._legacy_ticket_contract(m.LEGACY_REPAIRED_TICKET_SOURCE)
    assert not proof["establishes_registry_consumption"] and proof["parsed_fixed_destination"] is None
    assert len(calls) == 5 and len(probes) == 1
    args = deepcopy(c.args)
    args.update(source_sha=c.host.candidate, reviewed_sha=c.host.candidate)
    row = c.containers[m.ticket.CONTAINER]
    args["evidence"]["consumers"][m.ticket.CONTAINER].update(
        source_revision=m.LEGACY_REPAIRED_TICKET_SOURCE,
        before_config_sha256=m.ticket.config_fingerprint(row),
        after_config_sha256=m.ticket.config_fingerprint(row, env_delta={m.REGISTRY_ENV: str(c.destination)}),
        configuration_contract=proof)
    args["evidence"]["journal_admission"]["producer_before"][m.ticket.CONTAINER]["configuration_sha256"] = m.ticket.config_fingerprint(row)
    plan = m.build_plan(**args)
    assert plan.scope()["registry_nonconsumers"] == [m.ticket.CONTAINER]


@pytest.mark.parametrize("fault", ["main_lineage", "projection_lineage", "projection_hash", "review_lineage", "review_hash", "installed_hash"])
def test_repaired_core_requires_exact_review_source_and_installed_bytes(legacy_case, monkeypatch, source_probe, old_source, fault):
    c = legacy_case
    _, probes = repaired_ports(c, monkeypatch, source_probe, old_source, fault=fault)
    with pytest.raises((PermissionError, subprocess.CalledProcessError)):
        c.host._configuration_contract(m.ticket.CONTAINER)
    assert len(probes) == (1 if fault == "installed_hash" else 0)


def test_repaired_contract_rejects_unreviewed_source_and_claims_of_readiness():
    contract = m._legacy_ticket_contract(m.LEGACY_REPAIRED_TICKET_SOURCE)
    row = dict(source_revision=m.LEGACY_REPAIRED_TICKET_SOURCE, configuration_contract=contract)
    assert m._configuration_contract_valid(m.ticket.CONTAINER, row)
    assert not m._configuration_contract_valid("jason-runtime", row)
    assert not m._configuration_contract_valid(m.ticket.CONTAINER, dict(row, source_revision="e"*40))
    assert not m._configuration_contract_valid(m.ticket.CONTAINER, dict(row, configuration_contract={
        "registry_setting": m.REGISTRY_ENV, "parsed_fixed_destination": str(m.DESTINATION),
        "application_composed": False}))
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_LEGACY_SOURCE"):
        m._legacy_ticket_contract("e"*40)
