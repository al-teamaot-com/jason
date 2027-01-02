"""Bounded advisory telemetry settings and shared output contract.

No paths, query targets, SQL, credentials or authority are configurable here.
"""
from __future__ import annotations

from hashlib import sha256
import json

POLICY_BOUNDS = {
    "scan_max_age_seconds": (60, 300),
    "report_max_age_seconds": (300, 600),
    "query_budget_seconds": (5, 25),
    "max_unique_queries": (32, 256),
}
PANEL_STATES = (
    "data", "empty", "nonfinite", "error", "constant", "not_checked",
    "non_prometheus", "datasource_missing", "invalid_source",
)


def telemetry_policy(manifest):
    policy = manifest.get("telemetry_policy") if isinstance(manifest, dict) else None
    if not isinstance(policy, dict) or set(policy) != set(POLICY_BOUNDS):
        raise ValueError("telemetry policy missing or invalid")
    if any(type(policy[k]) is not int or not lo <= policy[k] <= hi
           for k, (lo, hi) in POLICY_BOUNDS.items()):
        raise ValueError("telemetry policy outside reviewed bounds")
    return dict(policy)


def manifest_digest(manifest):
    return sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
