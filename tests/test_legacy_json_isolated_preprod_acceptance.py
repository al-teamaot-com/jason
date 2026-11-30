"""No production JSON registry touched, immutable isolated 19-draft rehearsal."""
from copy import deepcopy
from hashlib import sha256

import pytest

from implementation.autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from tools import legacy_json_isolated_preprod_acceptance as rehearsal


@pytest.fixture
def rehearsal_root(tmp_path, monkeypatch):
    # A source checkout can acquire successor versions between pytest runs.
    # Tests must not reuse its persistent CLI rehearsal database. Retain the
    # fixed-output guard, but give each test one private approved output path.
    target = tmp_path / "draft-only-rehearsal"
    monkeypatch.setattr(rehearsal, "ISOLATED", target)
    return target


def test_exact_isolated_source_rehearsal_never_activates_or_dispatches(rehearsal_root):
    result = rehearsal.run(output_root=rehearsal_root)
    assert result["candidate_count"] == 19
    assert result["generation"] == 19
    assert result["active_json_versions"] == 0
    assert result["provider_calls"] == result["provider_writes"] == 0
    assert result["production_registry_modified"] is False
    assert result["production_core_modified"] is False
    assert result["live_provider_preproduction_acceptance"] is False
    assert all(row["state"] == "draft" and
               row["live_preprod_accepted"] is False and
               row["governed_action_approved"] is False
               for row in result["versions"])
    assert len({row["fingerprint"] for row in result["versions"]}) == 19
    assert (rehearsal_root / "isolated-preprod-evidence.json").is_file()


def test_other_or_production_output_path_fails_closed_without_write(tmp_path, rehearsal_root):
    denied = tmp_path / "production-json-registry"
    with pytest.raises(ValueError, match="OUTPUT_DIRECTORY_FIXED"):
        rehearsal.run(output_root=denied)
    assert not denied.exists()
    assert not rehearsal_root.exists()


def test_repeated_rehearsal_is_idempotent_and_does_not_activate(rehearsal_root):
    first = rehearsal.run(output_root=rehearsal_root)
    second = rehearsal.run(output_root=rehearsal_root)
    assert first == second
    assert second["generation"] == 19
    assert second["active_json_versions"] == 0


@pytest.mark.parametrize("contamination", ["historical_draft", "active_version"])
def test_existing_nonexact_registry_is_rejected_without_resetting_it(rehearsal_root, contamination):
    result = rehearsal.run(output_root=rehearsal_root)
    database = rehearsal_root / "draft-only-json-playbook-registry.sqlite3"
    report = rehearsal_root / "isolated-preprod-evidence.json"
    row = result["versions"][0]
    store = SQLitePlaybookRegistry(database)
    try:
        if contamination == "historical_draft":
            document = deepcopy(dict(store.get(row["id"], row["version"]).document.payload))
            document["playbook"]["version"] = "0.0.0-isolated-history"
            store.stage(document, actor="synthetic-isolation-regression")
        else:
            store.activate(row["id"], row["version"], actor="synthetic-isolation-regression",
                           expected_fingerprint=row["fingerprint"])
        assert store.generation() == 20
        expected_active = 0 if contamination == "historical_draft" else 1
        assert len(store.active_snapshot()[1]) == expected_active
    finally:
        store.close()
    before = {path: sha256(path.read_bytes()).hexdigest() for path in (database, report)}
    reason = ("ACTIVE_VERSION_FORBIDDEN" if contamination == "historical_draft"
              else "SOURCE_FINGERPRINT_MISMATCH")
    with pytest.raises(ValueError, match=reason):
        rehearsal.run(output_root=rehearsal_root)
    assert before == {path: sha256(path.read_bytes()).hexdigest() for path in before}
    checked = SQLitePlaybookRegistry(database, read_only=True)
    try:
        assert checked.generation() == 20
        assert len(checked.active_snapshot()[1]) == expected_active
    finally:
        checked.close()
