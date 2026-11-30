"""Atomic receipt material for independently verified local administrative actions.

These records are evidence, not authorization. The Runtime invoker verifies
the original signed Owner decision and consumed execution claim before writing.
"""
from __future__ import annotations
import json
import re
from typing import Any, Mapping

PROOF_FIELDS = frozenset({
    "execution_id", "child_approval_id", "parent_approval_id",
    "plan_fingerprint", "execution_plan_fingerprint",
    "authentication_evidence_hash", "requester_id", "owner_id",
    "operation", "arguments_sha256",
})
DIGEST_FIELDS = frozenset({
    "plan_fingerprint", "execution_plan_fingerprint",
    "authentication_evidence_hash", "arguments_sha256",
})


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def verified_material(proof: Mapping[str, Any], *, operation: str, actor: str) -> dict[str, Any]:
    if not isinstance(proof, Mapping) or set(proof) != PROOF_FIELDS:
        raise ValueError("GOVERNED_LOCAL_PROOF_FIELDS_INVALID")
    if any(not isinstance(v, str) or v.strip() != v or not 0 < len(v) <= 512
           for v in proof.values()):
        raise ValueError("GOVERNED_LOCAL_PROOF_VALUE_INVALID")
    if any(re.fullmatch(r"[a-f0-9]{64}", proof[k]) is None for k in DIGEST_FIELDS):
        raise ValueError("GOVERNED_LOCAL_PROOF_DIGEST_INVALID")
    if proof["operation"] != operation or proof["owner_id"] != actor:
        raise ValueError("GOVERNED_LOCAL_PROOF_ACTION_OR_ACTOR_CHANGED")
    return dict(proof)
