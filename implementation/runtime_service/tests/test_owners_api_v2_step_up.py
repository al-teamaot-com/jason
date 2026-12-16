"""Fresh Entra MFA proof, replay and credential-leak negatives for Owner V2."""
import sqlite3

import pytest

from orchestrator.event_store import SQLiteOrchestrationEventStore
from jason_runtime.owners_api_v2_step_up import FreshEntraMfaStepUp
from test_owners_api_v2 import AL, OTHER, AOT_TENANT

NOW = 2000
CLIENT = "jason-entra-client"
PROOF = "signed-mfa-proof-only-from-trusted-ui"


class VerifiedEntra:
    def __init__(self):
        self.claims = {
            "tid": AOT_TENANT,
            "oid": AL,
            "aud": CLIENT, "acrs": ["c2"],
            "amr": ["pwd", "mfa"],
            "auth_time": 1900,
            "iat": 1950,
            "exp": 2300,
        }


def use_proof(step, verifier):
    return step.consume_verified(
        claims=verifier.claims, tenant_id=AOT_TENANT, user_oid=AL,
        oauth_client_id=CLIENT, now=NOW,
    )


def test_signed_mfa_proof_consumed_once_even_across_process_restart(tmp_path):
    path = tmp_path / "owners-v2-evidence.sqlite3"
    store = SQLiteOrchestrationEventStore(path)
    verifier = VerifiedEntra()
    step_up = FreshEntraMfaStepUp(
        mfa_context="c2", spent_proofs=store,
    )
    assert use_proof(step_up, verifier) == 2200
    verifier.claims["iat"] += 10
    assert use_proof(step_up, verifier) == 0
    raw = store._connection.execute(
        "SELECT payload FROM orchestration_events LIMIT 1"
    ).fetchone()["payload"]
    assert PROOF not in raw
    assert '"proof_sha256"' in raw
    store.close()
    restarted = SQLiteOrchestrationEventStore(path)
    next_step_up = FreshEntraMfaStepUp(
        mfa_context="c2", spent_proofs=restarted,
    )
    assert use_proof(next_step_up, verifier) == 0
    restarted.close()


@pytest.mark.parametrize("field,value", [
    ("tid", OTHER),
    ("oid", OTHER),
    ("azp", "other-client"), ("aud", OTHER), ("acrs", ["c3"]),
    ("acrs", "c2"), ("amr", None), ("auth_time", 1700),
    ("amr", ["pwd"]),
    ("amr", "mfa"),
    ("auth_time", 1600),
    ("auth_time", 2040),
    ("auth_time", None),
    ("iat", 1850),
    ("iat", None),
    ("exp", 2000),
])
def test_wrong_client_group_identity_stale_or_absent_mfa_claims_fail_closed(
    tmp_path, field, value
):
    store = SQLiteOrchestrationEventStore(tmp_path / "proof.sqlite3")
    verifier = VerifiedEntra()
    verifier.claims[field] = value
    assert use_proof(FreshEntraMfaStepUp(
        mfa_context="c2", spent_proofs=store,
    ), verifier) == 0
    assert not store._connection.execute(
        "SELECT event_id FROM orchestration_events"
    ).fetchone()
    store.close()


def test_replay_store_failure_blocks_elevation():
    class FailedStore:
        def append_event(self, event):
            raise sqlite3.OperationalError("read-only file")
        def get(self, event_id):
            return None
    verifier = VerifiedEntra()
    step = FreshEntraMfaStepUp(
        mfa_context="c2", spent_proofs=FailedStore(),
    )
    with pytest.raises(PermissionError, match="STORE_UNAVAILABLE"):
        use_proof(step, verifier)
