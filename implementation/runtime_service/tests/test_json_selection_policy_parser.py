"""The fixed publisher and live file reader share one exact selection validator."""
import json
import os
from dataclasses import replace

import pytest

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile


def payload():
    return {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": "test_playbook", "version": "1.0.0", "fingerprint": "a" * 64,
        "client_id": "10", "target_id": "99", "allowed_read_capabilities": ["service.ticket.search"],
        "enabled": False, "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true"}}]}


def encoded(value=None):
    return json.dumps(payload() if value is None else value, sort_keys=True).encode()


def test_pure_candidate_validation_matches_root_custody_file_consumer(tmp_path):
    raw = encoded()
    path = tmp_path / "selection.json"
    path.write_bytes(raw)
    path.chmod(0o444)
    consumer = ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid())
    entries = consumer.parse_bytes(raw)
    assert entries == consumer.entries()
    assert consumer.ticket_holds(entries) == consumer.legacy_ticket_holds() == {99: 10}
    before = path.stat()
    assert consumer.parse_bytes(raw) == entries
    after = path.stat()
    assert (before.st_mtime_ns, before.st_ctime_ns, before.st_mode) == (
        after.st_mtime_ns, after.st_ctime_ns, after.st_mode)


def test_pure_parser_never_opens_or_publishes_a_file(monkeypatch):
    monkeypatch.setattr(os, "open", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("opened a file")))
    entries = ReviewedShadowPolicyFile.parse_bytes(encoded())
    assert ReviewedShadowPolicyFile.ticket_holds(entries) == {99: 10}


@pytest.mark.parametrize("raw", [
    b"", b"{", b"\xff", "not bytes",
    b"x" * (ReviewedShadowPolicyFile.MAX_BYTES + 1),
    b'{"schema_version":"1.0","organization_id":"aot","entries":[],"entries":[]}',
])
def test_candidate_cannot_bypass_size_encoding_or_duplicate_key_boundary(raw):
    with pytest.raises(JsonShadowBoundaryError):
        ReviewedShadowPolicyFile.parse_bytes(raw)


@pytest.mark.parametrize("change", ["organization", "extra_field", "duplicate_target", "bad_fingerprint", "bad_hold"])
def test_candidate_and_file_validation_reject_same_scope_defect(tmp_path, change):
    value = payload()
    if change == "organization":
        value["organization_id"] = "other"
    elif change == "extra_field":
        value["caller_approved"] = True
    elif change == "duplicate_target":
        value["entries"].append(dict(value["entries"][0]))
    elif change == "bad_fingerprint":
        value["entries"][0]["fingerprint"] = "not-exact"
    else:
        value["entries"][0]["selector_context"]["legacy_ticket_hold"] = "false"
    raw = encoded(value)
    path = tmp_path / "selection.json"
    path.write_bytes(raw)
    path.chmod(0o444)
    consumer = ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid())
    for load in (lambda: consumer.parse_bytes(raw), consumer.entries):
        with pytest.raises(JsonShadowBoundaryError):
            consumer.ticket_holds(load())


def test_semantically_valid_bytes_do_not_bypass_file_custody(tmp_path):
    raw = encoded()
    assert ReviewedShadowPolicyFile.parse_bytes(raw)
    path = tmp_path / "selection.json"
    path.write_bytes(raw)
    path.chmod(0o644)
    with pytest.raises(JsonShadowBoundaryError, match="UNTRUSTED"):
        ReviewedShadowPolicyFile(path, trusted_uid=os.geteuid()).entries()


def test_cross_playbook_company_conflict_is_rejected_by_the_same_pure_hold_validator():
    entries = ReviewedShadowPolicyFile.parse_bytes(encoded())
    conflicting = replace(entries[0], selection=replace(entries[0].selection,
        playbook_id="other_playbook", client_id="11"))
    with pytest.raises(JsonShadowBoundaryError, match="CLIENT_CONFLICT"):
        ReviewedShadowPolicyFile.ticket_holds((*entries, conflicting))
