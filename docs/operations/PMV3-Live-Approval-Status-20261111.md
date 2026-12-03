# PMV3 live release-approval status: never infer from stale engineering history

On November 11, 2026, the verified Teams-free release
`ee46ef631e04678a16f2543c76a8ee08ec974265` closed with
`mobile_release_approval_mode=owner_reviewed`, healthy runtime and MCP,
closed root circuit breaker, clean drift, and original production freeze
restored byte-for-byte.

The earlier PMV3 engineering controller report was last written November 4,
before the Teams-free cutover. It contained a hardcoded
`teams_only_approval=true`, which MCP mistakenly displayed as a live
policy fact. It was **historic run metadata**, not a current release gate.

The reporting fix:
- Removes the hardcoded approval-mode field from future PMV3 engineering
  controller state/output. That controller never issues Owner approval.
- Preserves any old value under
  `pmv3_engineering.historical_teams_only_approval` for audits.
- Uses `release_approval_policy` as the authoritative live status field,
  reading only root's protected last-known-good manifest and matching
  closed circuit breaker. When schema is `owner_reviewed`, it reports
  `teams_required=false`; missing, unexpected, open-breaker, or
  mismatched state returns **unknown**, never a guessed all-clear.
- Mirrors the current Teams requirement into the legacy
  `pmv3_engineering.teams_only_approval` compatibility field so older
  callers no longer confuse the November 4 result with today's production.
- Does not change the actual release policy, authentication,
  exact-action authorization, rollback, providers, ticket worker,
  notifications, production freeze, or circuit-breaker enforcement.

### Acceptance evidence and deployment boundary

The source regression tests exercise an old November PMV3 state with a
current Owner-reviewed LKG, missing PMV3 state, mismatched revisions, open
breaker, and unexpected approval modes. An isolated, read-only MCP image
loaded the live protected production readback and returned
`status=current,mode=owner_reviewed,teams_required=false` at the exact
deployed SHA. These tests do **not** mean this status-reporting change has
been deployed.

Only a separate governed release with its own exact authenticated Owner
authorization may replace the production MCP/status code. Do not hotpatch
containers, edit original historical state files, or disturb the verified
Teams-free release merely to change an indicator.

Operationally: **the release manager's protected LKG and current MCP
`release_approval_policy` field are the sources of truth for present
approvals; dated engineering artifacts are historical context.**

### Concurrent-change review

Reviewed overlap with #2384 (Constant Contact callback), #2343
(procurement quote/invoice), #2333 (gated security assessment), and #2305
(passive diagnostics) in the large MCP server module. Their source hunks
do not intersect this read-only PMV3 approval status function. Reviewed
#2296, which changes only PMV3 recoverable-failure classification and
does not touch the historical status field. This fix does not import,
reimplement or authorize any of those independent features.

Integration coordination: #2384 #2343 #2333 #2296 #2305 #2427 #2428 #2404 #2395 #2393 #2382 #2373

## December 2, 2026 — release-channel status follows Root, not historical LKG

The accepted protected last-known-good manifest continues to carry its
historical `mobile_release_approval_mode=owner_reviewed`; that field describes
its signed release history, **not** the current normal production-release
approval channel. A separately authenticated, bounded Root transaction was
verified on December 2 and activated
`/etc/jason-owner-release/normal-release-policy/deployment.json` with the
`release_approval_channel=signed_teams_owner_only` setting. The existing Root
native controller independently reads and enforces it for normal production
releases, requiring an original, authenticated, one-use Microsoft Teams Owner
approval over the exact manifest and release scope.

MCP's `jason_mcp_status.release_approval_policy` now reports the effective
Root-custodied normal release channel using the **same shared, fail-closed**
`kernel.signed_owner_release_v2.read_normal_release_approval_channel()`
reader used by the Root controller. This read-only diagnostic also requires
the current protected LKG and a closed, exactly revalidated breaker. A bad
channel, unreadable or foreign Root configuration, missing installed reader,
or unhealthy release lineage reports `status=unknown` and
`teams_required=null`, never incorrectly `false`. It preserves the historical
LKG mode separately as `protected_lkg_mode`. For the legacy channel the
existing `owner_reviewed` compatibility label remains, now paired with the
actual `release_channel=legacy_oauth_owner`; for the new policy the output
reports `mode=signed_teams_owner_only`, `teams_required=true`, with the
source labeled `root_custodied_deployment_policy`.

As defense in depth, the older normal-release MCP Owner-OAuth issuer checks
that same Root setting before signing or spooling a legacy approval. When
Teams-only is active or the policy reader is unavailable/foreign, it denies
with `RELEASE_APPROVAL_SIGNED_TEAMS_PLAN_REQUIRED` (or the precise Root
custody error). A legacy Owner approval cannot strand a genuine signed Teams
offer. This is limited to normal/retired releases; independent non-release
authorization categories are not expanded or modified.

**Deployment boundary:** The source fix is not effective in the running MCP
container until it is promoted through a separate exact, signed Teams
release with independent Root verification. The old running MCP image
`sha256:8b6524c401e6f89cd09aeee2936b33ba22714b40cec7218c678a73ff86b5d2b4`
still contains a proof reader without the new release-channel function; the
Root policy remains authoritative despite that stale status. Do not run a
development test in the production container or edit its mounted Root policy.

A prior real historical original Teams plan and Root release receipt were
independently matched (`release-665d376d1927fa54`, original signed Teams
claim consumed, outcome `production_components_verified`); this verifies
historical integration, **not** one new production release after activating
the policy. The earlier canary `release-51ac2fb902ae1346` is terminal
`rollback_verified` and may not be reauthorized or replayed. Finish issue
#2878 only after a **fresh** release ID, exact source/artifact/rollback scope,
new genuine original signed Teams decision (including Deny, expiry, wrong
identity, changed scope and replay negative evidence), Root consumption,
component readback, canary/nonregression and rollback checks. No source PR
merge or status update alone establishes operational release completion.
