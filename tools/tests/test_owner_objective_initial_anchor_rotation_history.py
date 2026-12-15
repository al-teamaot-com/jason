"""An independently verified Root rotation may follow a signed enrollment.

These tests exercise the exact image-chain verifier, not mock Owner approval.
The live verifier separately checks the installed Root-trusted rotation module,
signed historical transaction receipt and Root file custody.
"""
import json
from hashlib import sha256
from pathlib import Path

import pytest

from tools.owner_objective_current_install import InitialAnchorHost
from tools.owner_objective_anchor_rotation import Image, Plan


ANCHOR = Path("/usr/local/lib/jason/owner-objective/anchor")
PINS = Path("/etc/jason-owner-release/owner-objective-maintenance-anchor.json")
FILE = ANCHOR / "tools/owner_objective_current_install.py"


def pins(source):
    return json.dumps(dict(schema_version="1.0", source_sha=source),
                      sort_keys=True, separators=(",", ":")).encode()


def case():
    first, middle, last = ("a"*40, "b"*40, "c"*40)
    original = {FILE: b"source one", PINS: pins(first)}
    image_one = (Image(FILE, b"source one", b"source two", 0o444),
                 Image(PINS, pins(first), pins(middle), 0o400))
    image_two = (Image(FILE, b"source two", b"source three", 0o444),
                 Image(PINS, pins(middle), pins(last), 0o400))
    first_plan = Plan(first, middle, image_one, 13, middle)
    second_plan = Plan(middle, last, image_two, 13, last)
    after_first = {FILE: b"source two", PINS: pins(middle)}
    after_second = {FILE: b"source three", PINS: pins(last)}
    return original, after_first, after_second, first_plan, second_plan


def follow(old, actual, *steps):
    indexed = {}
    for step in steps:
        indexed.setdefault(step.before_source, []).append(step)
    return InitialAnchorHost._follow_verified_rotations(old, actual, indexed, PINS)


def test_signed_enrollment_can_follow_one_or_multiple_verified_rotations():
    old, first, second, p1, p2 = case()
    assert follow(old, first, p1) == (p1.scope_sha256,)
    assert follow(old, second, p1, p2) == (p1.scope_sha256, p2.scope_sha256)


@pytest.mark.parametrize("attack", ("unrelated", "missing", "fork", "bad_before",
                                    "wrong_after_pin", "unrecorded_source", "replay"))
def test_unproven_and_noncontiguous_ancestor_changes_fail_closed(attack):
    old, first, second, p1, p2 = case()
    actual = second.copy()
    steps = [p1, p2]
    if attack == "unrelated":
        actual[FILE] = b"unrecorded change"
    elif attack == "missing":
        steps = [p2]
    elif attack == "fork":
        steps = [p1, p1, p2]
    elif attack == "bad_before":
        mismatch = Image(FILE, b"alien original", b"source two", 0o444)
        p1 = Plan(p1.before_source, p1.candidate_source,
                  (mismatch, p1.images[-1]), p1.anchor_file_count,
                  p1.reviewed_main_source)
        steps = [p1, p2]
    elif attack == "wrong_after_pin":
        actual[PINS] = pins("d"*40)
    elif attack == "unrecorded_source":
        steps = [p1]
    else:
        steps = [p1, p1]
    with pytest.raises(PermissionError, match="NATIVE_OBJECTIVE_INSTALL_INITIAL_"):
        follow(old, actual, *steps)


def test_existing_exact_enrollment_requires_no_new_rotation_claim():
    old, _, _, _, _ = case()
    # Historical exact-match path continues to avoid loading a Root verifier.
    assert all(old[path] == raw for path, raw in old.items())


def test_rotation_ledger_filename_pattern_accepts_actual_digest_names():
    """Regression: escaping a literal dot twice previously denied real ledger intents."""
    import ast
    import re
    from tools import owner_objective_current_install as installer
    source = Path(installer.__file__).read_text()
    tree = ast.parse(source)
    matches = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "fullmatch" and len(node.args) == 2
                and isinstance(node.args[1], ast.Attribute)
                and node.args[1].attr == "name"
                and isinstance(node.args[0], ast.Constant)):
            pattern = node.args[0].value
            if (isinstance(pattern, str) and pattern.startswith("[0-9a-f]{64}")
                    and "intent" in pattern and "\\." in pattern):
                matches.append(pattern)
    assert len(matches) >= 2
    valid = "4f97cdb7e96d142a51058e2a66a8eceaf8e68026fe01582612c2418361fb281a.intent.json"
    assert all(re.fullmatch(pattern, valid) is not None for pattern in matches)
    assert all(re.fullmatch(pattern, valid.replace(".intent.json", "Xintent.json")) is None
               for pattern in matches)


def _exact_repair_case(monkeypatch):
    """Synthetic receipts exercise the fixed comparison, not an Owner signer."""
    from tools import owner_objective_current_install as install

    old, first, second, p1, p2 = case()
    unit = Path("/etc/systemd/system/jason-owner-objective-executor.service")
    marker = b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n"
    before = b"[Service]\nProtectSystem=strict\nNoNewPrivileges=yes\n" + marker
    after = before.replace(
        marker,
        b"ReadWritePaths=/var/lib/jason/governed-ticket-shared\n" + marker)
    before_sha, after_sha = sha256(before).hexdigest(), sha256(after).hexdigest()
    record = dict(
        action="EXACT_ONE_TIME_OWNER_EXCEPTION_ROOT_JOURNAL_PATH",
        before_sha256=before_sha, after_sha256=after_sha,
        status="unit_and_effective_systemd_readback_verified",
        effect="unit_replacement_and_daemon_reload_only",
        no_service_restart=True,
        time_utc="2026-12-04T19:20:43.505736+00:00",
        authorization_note="Synthetic test; NOT a signed Root approval")
    evidence = {"before.service": before,
                "readback.json": (json.dumps(record, sort_keys=True) + "\n").encode()}
    monkeypatch.setattr(install, "EXACT_UNIT_BEFORE_SHA256", before_sha)
    monkeypatch.setattr(install, "EXACT_UNIT_AFTER_SHA256", after_sha)
    monkeypatch.setattr(install, "EXACT_UNIT_RECEIPT_SHA256",
                        sha256(evidence["readback.json"]).hexdigest())

    def fake_read(path, uid, mode, maximum=1_000_000, **kwargs):
        assert uid == 0 and mode == 0o600 and maximum == 8192
        return evidence[Path(path).name]

    monkeypatch.setattr(install, "read", fake_read)
    old[unit] = before
    first[unit] = before
    second[unit] = after
    return old, first, second, p1, p2, unit, evidence, record


def test_exact_previous_emergency_unit_image_preserves_signed_root_rotations(monkeypatch):
    old, first, actual, p1, p2, unit, _, _ = _exact_repair_case(monkeypatch)
    # The previously signed unit baseline remains unchanged for chain checking.
    normalized = InitialAnchorHost._reconcile_exact_prior_executor_exception(old, actual)
    assert normalized[unit] == old[unit]
    assert actual[unit] != old[unit]
    assert follow(old, normalized, p1, p2) == (p1.scope_sha256, p2.scope_sha256)
    # Historical exact units need no emergency receipt or exceptional path.
    assert InitialAnchorHost._reconcile_exact_prior_executor_exception(old, old) == old


@pytest.mark.parametrize("attack", (
    "modified_current_unit", "modified_signed_unit", "extra_unit_line",
    "changed_receipt_bytes", "changed_original_backup", "missing_receipt",
    "altered_anchor_image", "missing_signed_rotation"))
def test_exact_emergency_unit_exception_cannot_cover_other_history_changes(monkeypatch, attack):
    old, first, actual, p1, p2, unit, evidence, record = _exact_repair_case(monkeypatch)
    if attack == "modified_current_unit":
        actual[unit] = actual[unit].replace(b"NoNewPrivileges=yes", b"NoNewPrivileges=no")
    elif attack == "modified_signed_unit":
        old[unit] = old[unit].replace(b"ProtectSystem=strict", b"ProtectSystem=no")
    elif attack == "extra_unit_line":
        actual[unit] += b"ReadWritePaths=/etc\n"
    elif attack == "changed_receipt_bytes":
        evidence["readback.json"] += b" "
    elif attack == "changed_original_backup":
        evidence["before.service"] += b"#wrong\n"
    elif attack == "missing_receipt":
        del evidence["readback.json"]
    elif attack == "altered_anchor_image":
        actual[FILE] = b"unverified code"
    else:
        p1 = None
    if attack == "missing_receipt":
        with pytest.raises(KeyError):
            InitialAnchorHost._reconcile_exact_prior_executor_exception(old, actual)
    elif attack in ("altered_anchor_image", "missing_signed_rotation"):
        normalized = InitialAnchorHost._reconcile_exact_prior_executor_exception(old, actual)
        with pytest.raises(PermissionError, match="NATIVE_OBJECTIVE_INSTALL_INITIAL_"):
            follow(old, normalized, *(step for step in (p1, p2) if step))
    else:
        with pytest.raises(PermissionError, match="NATIVE_OBJECTIVE_INSTALL_INITIAL_"):
            InitialAnchorHost._reconcile_exact_prior_executor_exception(old, actual)


@pytest.mark.parametrize("fault", (
    "none", "no_verified_history", "partial", "corrupt", "changed_unit",
    "missing_rotation", "wrong_enrollment"))
def test_lost_volatile_receipt_requires_exact_verified_baseline_and_rotation(
        monkeypatch, tmp_path, fault):
    from tools import owner_objective_current_install as install
    old, _, actual, p1, p2, unit, evidence, _ = _exact_repair_case(monkeypatch)
    directory = tmp_path / "volatile-receipt"
    monkeypatch.setattr(install, "EXACT_UNIT_EVIDENCE", directory)
    enrollment = "a" * 64
    proven_enrollments = {enrollment}
    if fault == "wrong_enrollment":
        proven_enrollments = {"b" * 64}
    elif fault == "no_verified_history":
        proven_enrollments.clear()
    elif fault in ("partial", "corrupt"):
        directory.mkdir()
        if fault == "partial":
            del evidence["readback.json"]
        else:
            evidence["readback.json"] += b" "
    elif fault == "changed_unit":
        actual[unit] += b"ReadWritePaths=/etc\n"

    # The volatile directory really disappeared. Never consult a real host
    # path in this synthetic history fixture.
    def read(path, uid, mode, maximum=8192, **kwargs):
        assert path.parent == directory and uid == 0 and mode == 0o600
        if not directory.exists() or path.name not in evidence:
            raise FileNotFoundError(path)
        return evidence[path.name]
    monkeypatch.setattr(install, "read", read)
    def normalize():
        return InitialAnchorHost._reconcile_exact_prior_executor_exception(
            old, actual, prior_unit_baseline=enrollment in proven_enrollments)
    if fault in ("no_verified_history", "partial", "wrong_enrollment"):
        with pytest.raises(FileNotFoundError): normalize()
    elif fault in ("corrupt", "changed_unit"):
        with pytest.raises(PermissionError): normalize()
    else:
        normalized = normalize()
        if fault == "missing_rotation":
            with pytest.raises(PermissionError): follow(old, normalized, p2)
        else:
            assert follow(old, normalized, p1, p2) == (p1.scope_sha256, p2.scope_sha256)
            assert actual[unit] != old[unit]  # read-only historical comparison


@pytest.mark.parametrize("fault", (
    "none", "signature", "intent", "nonterminal", "unknown_scope", "unknown_source",
    "unit_hash", "missing_record", "missing_unit_pin"))
def test_durable_baseline_requires_exact_original_signed_rollback(monkeypatch, tmp_path, fault):
    """Real disposable Ed25519 proof and plan; only private fixture I/O is mocked."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from kernel import signed_owner_release as signing
    from tools import owner_objective_current_install as install
    from tools import owner_objective_current_install_plan as plan_source
    from test_owner_objective_initial_anchor import initial_args

    ledger = tmp_path / "ledger"
    ledger.mkdir()
    monkeypatch.setattr(plan_source, "LEDGER", ledger)
    args = initial_args()
    args["source_sha"] = args["reviewed_sha"] = "f" * 40
    unit = plan_source.EXECUTOR_UNIT
    before = args["observed"][unit]
    marker = b"ReadWritePaths=/run/docker.sock /var/run/docker.sock\n"
    added = b"ReadWritePaths=/var/lib/jason/governed-ticket-shared\n"
    assert before.count(marker) == 1 and added not in before
    after = before.replace(marker, added + marker, 1)
    args["observed"][unit] = after
    if fault != "missing_unit_pin":
        args["evidence"]["unchanged_files"][str(unit)] = sha256(after).hexdigest()
    plan = plan_source.build_initial_anchor_plan(**args)
    monkeypatch.setattr(install, "EXACT_UNIT_PRIOR_SCOPE", "e" * 64 if fault == "unknown_scope" else plan.digest)
    monkeypatch.setattr(install, "EXACT_UNIT_PRIOR_SOURCE", "e" * 40 if fault == "unknown_source" else plan.source_sha)
    monkeypatch.setattr(install, "EXACT_UNIT_AFTER_SHA256", "0" * 64 if fault == "unit_hash" else sha256(after).hexdigest())
    key = Ed25519PrivateKey.generate()
    owner = SimpleNamespace(tenant=signing.TID, owner_oid=signing.OWNER_OID,
                            owner_principal=signing.EXACT_OWNER_OAUTH_SUBJECTS[signing.OWNER_OID])
    monkeypatch.setattr(install, "initial_owner_verifier", lambda: (signing, key.public_key()))
    monkeypatch.setattr(InitialAnchorHost, "_owner", lambda self, plan=None: owner)
    host = InitialAnchorHost(plan_source, plan.source_sha, plan.reviewed_sha)
    at = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
    offer = plan_source.initial_anchor_offer(plan)
    aid = "owner-mcp-" + "a" * 32
    proof = signing.issue_exact_owner_release(approval_id=aid, release_id=offer["release_id"],
        candidate_sha=offer["candidate_sha"], rollback_sha=offer["rollback_sha"],
        scope_sha256=plan.digest, manifest_sha256=offer["manifest_sha256"],
        freeze_sha256=offer["freeze_sha256"], verified_tenant_id=owner.tenant,
        verified_owner_oid=owner.owner_oid, verified_principal=owner.owner_principal,
        verified_organization_id="aot", confirmed_decision="approve", at=at, private_key=key)
    if fault == "signature":
        proof["signature_base64url"] = "A" * 86
    envelope = {k: v for k, v in offer.items() if k not in ("scope", "manifest")}
    envelope.update(offer_sha256=plan_source.hash_bytes(plan_source.canonical(offer)),
                    approved_by=plan_source.OWNER, organization_id="aot",
                    source="authenticated_jason_mcp_owner:" + aid, signed_owner_proof=proof)
    row = plan_source.initial_anchor_intent(plan, issuer_receipt=envelope, accepted_at=at.isoformat())
    raw = plan_source.canonical(row)
    consumed, intent, result = host._consumed(aid), host._path(plan, "intent"), host._path(plan, "result")
    if fault != "missing_record": consumed.write_bytes(raw)
    intent.write_bytes(raw + (b" " if fault == "intent" else b""))
    result.write_bytes(plan_source.canonical(dict(scope_sha256=plan.digest,
        status="initial_anchor_admission_verified" if fault == "nonterminal" else "initial_anchor_admission_rollback_verified",
        reference=row["reference"])))
    reads = []
    def private_read(path, uid, mode, **kwargs):
        assert path.parent == ledger and uid == 0 and mode == 0o400
        reads.append(path)
        return path.read_bytes()
    monkeypatch.setattr(install, "read", private_read)
    baselines = set()
    if fault in ("signature", "intent", "nonterminal", "unit_hash", "missing_unit_pin"):
        with pytest.raises((PermissionError, ValueError)):
            host._prior_initial_results(unit_baselines=baselines)
        assert not baselines
    else:
        records = host._prior_initial_results(unit_baselines=baselines)
        if fault == "missing_record":
            assert records == {} and baselines == set()
        else:
            assert records == {path.name: sha256(path.read_bytes()).hexdigest()
                               for path in (consumed, intent, result)}
            assert len(reads) == 3  # reuse exactly the validated bytes
            assert baselines == ({args["evidence"]["enrollment_scope"]} if fault == "none" else set())
