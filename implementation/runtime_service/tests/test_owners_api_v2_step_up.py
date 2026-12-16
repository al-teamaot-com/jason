"""Fresh Entra MFA proof, replay and credential-leak negatives for Owner V2."""
from copy import deepcopy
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
            "azp": CLIENT,
            "amr": ["pwd", "mfa"],
            "auth_time": 1900,
            "iat": 1950,
            "exp": 2300,
        }

    def verify_signed_claims(self, token):
        if token == PROOF:
            return deepcopy(self.claims)
        return None


def use_proof(step):
    return step.consume(
        proof=PROOF, tenant_id=AOT_TENANT, user_oid=AL,
        oauth_client_id=CLIENT, now=NOW,
    )


def test_signed_mfa_proof_consumed_once_even_across_process_restart(tmp_path):
    path = tmp_path / "owners-v2-evidence.sqlite3"
    store = SQLiteOrchestrationEventStore(path)
    verifier = VerifiedEntra()
    step_up = FreshEntraMfaStepUp(
        signed_tokens=verifier, spent_proofs=store,
    )
    assert use_proof(step_up) is True
    assert use_proof(step_up) is False
    raw = store._connection.execute(
        "SELECT payload FROM orchestration_events LIMIT 1"
    ).fetchone()["payload"]
    assert PROOF not in raw
    assert '"proof_sha256"' in raw
    store.close()
    restarted = SQLiteOrchestrationEventStore(path)
    next_step_up = FreshEntraMfaStepUp(
        signed_tokens=verifier, spent_proofs=restarted,
    )
    assert use_proof(next_step_up) is False
    restarted.close()


@pytest.mark.parametrize("field,value", [
    ("tid", OTHER),
    ("oid", OTHER),
    ("azp", "other-client"),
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
        signed_tokens=verifier, spent_proofs=store,
    )) is False
    assert not store._connection.execute(
        "SELECT event_id FROM orchestration_events"
    ).fetchone()
    store.close()


def test_unsigned_or_untrusted_proof_never_passes(tmp_path):
    store = SQLiteOrchestrationEventStore(tmp_path / "proof.sqlite3")
    step = FreshEntraMfaStepUp(
        signed_tokens=VerifiedEntra(), spent_proofs=store,
    )
    assert step.consume(
        proof='{"oid":"spoof","amr":["mfa"]}',
        tenant_id=AOT_TENANT, user_oid=AL,
        oauth_client_id=CLIENT, now=NOW,
    ) is False
    store.close()


def test_replay_store_failure_blocks_elevation():
    class FailedStore:
        def append_event(self, event):
            raise sqlite3.OperationalError("read-only file")
        def get(self, event_id):
            return None
    step = FreshEntraMfaStepUp(
        signed_tokens=VerifiedEntra(), spent_proofs=FailedStore(),
    )
    with pytest.raises(PermissionError, match="STORE_UNAVAILABLE"):
        use_proof(step)


def test_absent_fresh_mfa_proof_is_never_equivalent_to_owner_group_membership(tmp_path):
    store = SQLiteOrchestrationEventStore(tmp_path / "proof.sqlite3")
    step = FreshEntraMfaStepUp(
        signed_tokens=VerifiedEntra(), spent_proofs=store,
    )
    assert step.consume(
        proof="", tenant_id=AOT_TENANT, user_oid=AL,
        oauth_client_id=CLIENT, now=NOW,
    ) is False
    store.close()
