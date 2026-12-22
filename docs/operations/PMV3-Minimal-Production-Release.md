# PMv3.1 — Minimal Production Release

This document replaces the retired duplicate CCC operational instructions. It is an engineering simplification, not permission to bypass the Project Jason Governance Handbook.

## One release contract

1. **Build** one immutable runtime/MCP artifact for an exact protected-main SHA. Inventory its complete change scope.
2. **Validate** targeted and foundational regression, applicable protected security checks, a production-equivalent isolated preproduction test, image digests, current production health, and the verified rollback SHA. Apply the risk-based independent-review policy only when the candidate materially changes a protected authority/security boundary. A failed required check is a stop.
3. **Approve once** with the exact SHA, reviewed scope, rollback SHA, manifest fingerprint, approver identity and timestamp. The same exact Owner decision is the one-transaction release authority. No second unfreeze decision and no second CCC human review.
4. **Deploy** through the existing locked Production Manager transaction when it supports the reviewed scope, or the administrator-led maintenance procedure below when it does not. No separate unfreeze decision. The currently effective production policy remains binding.
5. **Verify** live runtime/MCP/host alignment and immutable image identity, functional smoke, ticket-processing continuity, protected drift, and complete production manifest. Restore freeze automatically; use the pinned rollback on failure and verify rollback before clearing the breaker.

## Administrator-led maintenance

An ordinary reviewed configuration change or scoped component replacement must not require a new integration-specific privileged action, controller, or approval system solely because the native coordinator does not encode that configuration. The designated existing administrator may perform one exact maintenance release using the existing deployment helpers and administrative access. This is an administrative execution mode of the same release contract, not a new autonomous release lane.

- Use immutable protected source or exact independently reviewed component projections, a complete explicit change inventory, verified artifact hashes, the original rollback images/configuration, and applicable preproduction and risk-based independent review. The review identifies every environment assignment, credential reference/mount and policy file affected; do not disclose secret contents.
- Obtain one authenticated exact Owner decision through the existing approved Owner channel. For administrator-led maintenance that the native issuer cannot represent, the licensed Owner's explicit decision in existing Microsoft Teams may be read back independently from Microsoft using the existing authorized identity and conversation access. Bind the decision to the exact immutable review packet digest, affected scope, candidate and rollback identities, approval time and authenticated message identity. Record and consume the decision once under the existing shared production release lock. A generic chat instruction, administrator access, a draft review packet or an approval for a different native scope is not execution authority. Do not mint a substitute native receipt.
- Use only the existing authorized administrator identity and installed deployment operations. Acquire the existing exclusive release locks, verify current production health, unchanged original state and scope, no unresolved release, approved policy and rollback readiness before mutation. Keep independent monitoring and provider, tenant, identity and endpoint-safety controls in force. A real safety denial is a stop, not grounds for switching execution modes.
- Retain the actual previous components/configuration and durable administrative audit evidence. Verify the complete replacement configuration, image identities, protected peers, actual authorized application/provider behavior and continuity. Reconcile the existing authoritative component readback only from actual independently verified observations, preserving historical native receipts and the original host rollback anchor. Never fabricate eligibility, approval, success, drift or historical transaction evidence. If correct reconciliation or recovery cannot be established with existing tools, stop before mutation. On failure restore the exact previous state and verify rollback before normal operations resume.
- No new persistent controller, credential grant, additional approval layer, per-integration release programming, or standing production authority is introduced. This procedure becomes governing on protected adoption of this amendment; it does not itself authorize a particular deployment or disable installed native protections.

## Risk-based independent review

Separate independent review is required only when the candidate materially changes authority/identity, cryptographic trust, root/credential privilege, tenant/client or information-release isolation, release break-glass/protection, or provider-write/autonomy scope. Merely touching PMV3/release files or receiving a `production_control_core` classification does not itself create another human review requirement. See `docs/operations/Jason-Risk-Based-Independent-Review-20261110.md`. Protected security CI and the normal exact release evidence remain mandatory for every applicable release.

## Removed complexity

The PMv3.1 release path no longer runs separate CCC certification preflight/postflight, creates duplicate CCC material-review approval, or requires a second Owner unfreeze decision. New normal releases also do not issue replacement-unfreeze or initial-unfreeze-renewal approval cards. Grafana assurance and dashboard installation are independent monitoring operations, not required release admission or rollback decisions. PR documentation-impact declarations and strict site-build warnings are not production gates; essential architecture and release facts remain in canonical Git documentation. Provider identity recovery still verifies runtime/MCP health and actual provider canaries. The native SHA, scope, approval, preproduction, protected drift, transaction lock, technical quiescence, and rollback gates remain mandatory. Historical CCC/unfreeze documents and evidence remain recoverable for audit and migration compatibility.

## Stop conditions

No production transaction if the prior rollback is unverified, circuit breaker is open without a separately approved recovery path, candidate identity or signed Owner approval is stale, release scope changed, foundational health failed, or rollback is unverified. Never silently convert an unhealthy state to PASS.

The eight-service workstream remains separate until it is actually integrated and independently accepted. Source-only fixes and CI success do not authorize production deployment.
