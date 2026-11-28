"""Reviewed operator acceptance caller, not an installed service or approval port.

Run only inside the exact already reviewed Runtime image, with the exact
source-reviewed acceptance manifest. No provider invocation, policy mutation,
identity/grant modification, decision fabrication, or new endpoint. Existing
issue_case, Teams signed callback and ordinary continuation own the lifecycle.
The older bundled pilot CLI retains its distinct legacy policy gate.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from jason_runtime.universal_approval_pilot import DEFAULT_POLICY, issue_case
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile

REVIEWED_CAMPAIGN_SHA256 = "3f5f438b248de00d34f3dae31e5046dc664e4a298043b722052a3ba297a02c9a"


def load_reviewed_acceptance(raw: bytes, settings, environ, *, now=None):
    """Check exact source, current persistent configuration and campaign custody."""
    if not isinstance(raw, bytes) or len(raw) > 16384 or (
            hashlib.sha256(raw).hexdigest() != REVIEWED_CAMPAIGN_SHA256):
        raise PermissionError("acceptance campaign digest is not source-reviewed")
    doc = json.loads(raw)
    if set(doc) != {"schema_version", "required_runtime_revision",
                    "required_policy_sha256", "expires_at", "campaign"} or doc["schema_version"] != "1.0":
        raise PermissionError("invalid reviewed acceptance manifest")
    if (environ.get("JASON_SOURCE_REVISION") != doc["required_runtime_revision"]
            or "JASON_MCP_RESOURCE_URL" in environ
            or settings.universal_approval_mode != "enforced"
            or not settings.universal_approval_worker_enabled
            or settings.universal_approval_policy != Path(DEFAULT_POLICY)):
        raise PermissionError("acceptance requires exact deployed registry Runtime and worker")
    expires = datetime.fromisoformat(doc["expires_at"].replace("Z", "+00:00"))
    now = now or datetime.now(timezone.utc)
    if expires.tzinfo is None or now.tzinfo is None or now >= expires:
        raise PermissionError("reviewed acceptance campaign expired")
    path = settings.universal_approval_policy
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise PermissionError("acceptance requires private persistent policy")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    policy = UniversalApprovalPolicyFile(path).document()
    if (before != doc["required_policy_sha256"] or policy["schema_version"] != "2.0"
            or policy["enabled"] is not True
            or hashlib.sha256(path.read_bytes()).hexdigest() != before):
        raise PermissionError("persistent policy differs from reviewed acceptance scope")
    campaign = doc["campaign"]
    if (campaign["schema_version"] != "2.0" or set(campaign["cases"]) != {"approve"}
            or campaign["organization_id"] not in policy["organizations"]
            or campaign["requester_id"] not in policy["organizations"][campaign["organization_id"]]["service_requesters"]):
        raise PermissionError("acceptance requester is outside reviewed configuration")
    return campaign


def run_acceptance(raw, settings, environ, *, build, now=None):
    campaign = load_reviewed_acceptance(raw, settings, environ, now=now)
    # Compose precisely the existing trusted runtime service caller. There is
    # no alternate policy/authority, no direct execution, no simulated vote.
    app = build(settings)
    # Re-read policy after construction; issuer additionally binds its
    # current policy digest and registry contracts and rechecks before send.
    if load_reviewed_acceptance(raw, settings, environ, now=now) != campaign:
        raise PermissionError("acceptance scope changed before issuance")
    handler = app.universal_approval_handler
    if handler is None or handler.issuer is None or not handler.policy.is_registry_policy():
        raise PermissionError("canonical persistent approval issuer unavailable")
    return issue_case(app, campaign, "approve")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign-json", required=True)
    args = parser.parse_args()
    from jason_runtime.composition import RuntimeSettings, build_runtime_application
    result = run_acceptance(args.campaign_json.encode(), RuntimeSettings.from_env(), os.environ,
                            build=build_runtime_application)
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
