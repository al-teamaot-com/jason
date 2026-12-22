"""Disposable evidence only. No real identities, issuer, provider, Docker or Root operations."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tools import owner_objective_root_worker as worker

NATIVE = "release-" + "0"*16
IDS = ["release-" + str(i)*16 for i in range(1, 5)]


@pytest.fixture(autouse=True)
def synthetic_pair(monkeypatch):
    monkeypatch.setattr(worker, "_HISTORY_PAIR", fingerprint((NATIVE + ":" + IDS[-1]).encode()))
    monkeypatch.setattr(worker, "_HISTORY_IDS", tuple(IDS[:-1]))


def raw(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return fingerprint(raw(value))


def fingerprint(data):
    return sha256(data).hexdigest()


@pytest.fixture
def history(monkeypatch):
    folder = MagicMock()
    folder.resolve.return_value = folder
    folder.lstat.return_value = SimpleNamespace(st_mode=0o40700, st_uid=0, st_gid=0)
    folder.__truediv__.side_effect = str
    monkeypatch.setattr(worker, "_HISTORY_ROOT", folder)
    journal = dict(release_id=NATIVE, outcome="production_components_verified", mutation_attempted=True)
    states = [dict(release_id=i, manifest_sha256=digest([i]), scope_sha256=digest([i]),
                   components={"runtime": {"container_id": str(n)}}) for n,i in enumerate([NATIVE]+IDS)]
    for state in states:
        state["components"]["jason-teams-gateway"] = dict(container_id="same", image_id="same")
    files, rows = {}, []
    paths = [i + "-administrator-led.json" for i in IDS]
    for i, rid in enumerate(IDS):
        prior, active = states[i:i+2]
        record = dict(release_id=rid, manifest_sha256=active["manifest_sha256"],
                      native_eligibility_not_claimed=True)
        packet, message = digest([i]), str(i)
        if i in (0, 3):
            record.update(previous_release_id=prior["release_id"], previous_readback_sha256=digest(prior),
                          packet_sha256=packet, owner_message_id=message,
                          root_component_readback_sha256=digest(active))
        else:
            record.update(original_readback_sha256=digest(prior), review_packet_sha256=packet,
                          owner_teams_message_id=message, original_component_readback=prior,
                          new_readback_sha256=digest(active))
        if i == 3:
            decision = dict(owner_entra_id="test", owner_message_url="test", owner_message_id=message,
                            owner_message_time="test", owner_decision_channel="Microsoft Teams",
                            packet_sha256=packet, release_id=rid, content="test decision")
            record.update(decision)
            record.update(kind="administrator-led", schema_version="1.0",
                status="deployed_pending_provider_write_canary", native_approval_registration_verified=True,
                original_component_readback=prior, original_components=prior["components"],
                protected_peers={"jason-teams-gateway": dict(id="same", image="same", running=True,
                                                            oom=False, status="running")},
                new_components=active["components"], original_policy_hashes={"policy":"old"},
                replacement_policy_hashes={"policy":"new"}, protected_source_prs=[1])
        files[paths[i]] = raw(record)
        rows.append([rid, fingerprint(files[paths[i]]), packet, message, digest(prior), record["manifest_sha256"]])
    def read(path, mode, maximum):
        assert mode == 0o600 and maximum == 262144
        if path not in files:
            raise FileNotFoundError
        return files[path]
    monkeypatch.setattr(worker, "root_read", read)
    journal_hash = digest(journal)
    monkeypatch.setattr(worker, "_HISTORY_PREFIX", digest([NATIVE, journal_hash, rows[:3], digest(states[3])]))
    monkeypatch.setattr(worker, "_HISTORY_DECISION", digest(decision))
    monkeypatch.setattr(worker, "_HISTORY_POLICY", digest([{"policy":{"before":"old","after":"new"}},[1]]))
    monkeypatch.setattr(worker, "_HISTORY_LIVE", digest(states[-1]))
    return SimpleNamespace(current=states[-1], paths=paths, files=files, root=folder,
                           journal_hash=journal_hash, final=record)
