# AOT technician standing diagnostic reads — proposed policy amendment

**Owner direction:** December 1, 2026. **Engineering status:** source candidate; not production-active.
**Tracked objective:** #2904. **Previously effective policy:** `AOT-Technician-Standing-Read-Access-Policy-20261028.md`.

## Policy decision and exact conflict

Every authenticated, active AOT **technician** should be able to obtain legitimate read-only diagnostic results without seeking individual Owner approval for each command, device, or incident. This includes Datto RMM event logs, AD account state, system, processes, services, registry, network, and other observational provider reads. Jason should produce the verified result rather than hand the technician a command.

The October 28 approved standing passive-read policy explicitly excludes *all remotely executed PowerShell* and *all component launches*. That blanket restriction conflicts with this new Owner direction when the actual work is a certified, non-mutating read. This amendment proposes **a separate certified observational diagnostic path**, not a relaxation of arbitrary remote script execution and not unbounded disclosure. The old restriction remains effective until the new policy and exact release are governed and operationally verified.

## Intended behavior

1. Use the existing centrally audited AOT standing OBSERVE grant and dedicated `endpoint.powershell.read` capability for bounded, classifier-certified observations. The provider selects its fixed diagnostic component; the requester cannot choose an executable, component, device other than the exact authorized target, or approval class.
2. Require an independently authenticated AOT human **and independently verified technician entitlement** at decision time. Verified AOT domain membership alone is insufficient: the current JIT Entra enrollment explicitly registers non-Owner AOT humans as a default read-only role, not as confirmed technicians. An absent, stale, revoked, or unavailable technician-membership verifier must DENY new remote execution. An authoritative Entra group or equivalent current identity/role source is required to activate this entitlement.
3. The existing passive read-only capabilities are unaffected. No AOT provider write, network change, service restart, reboot, approval bypass, arbitrary native executable, or unclassified PowerShell becomes authorized by this amendment.
4. Prefer semantic queries and safe reformulation over syntactic denial and per-run ad-hoc fallback. Bounded `wevtutil qe System/Application/Setup /c:N` is translated to a canonical `Get-WinEvent` read, with a digest of the original command in audit. Unknown native executable forms remain blocked.
5. Preserve tenant/client/endpoint identity, provider-native limits, source permissions, data sensitivity and disclosure policy, audit correlation, bounded output and timeout, single dispatch with terminal stdout/stderr readback. A read request cannot be promoted into an action simply because its name begins with `Get-`.
6. All behavioral parameters and role entitlements must come from versioned policy/configuration backed by authenticated sources, not hardcoded per-technician grants or device exceptions. Configuration cannot mint new authority.

## Verification and release hold

Source tests must cover at least two distinct verified technician principals, revoked membership, disabled/foreign/service users, false role claims, provider-disabled status, unknown PowerShell syntax, command substitution, file/credential-sensitive reads, unauthorized remote targets, event-log read forms, and bounded output. Provider-backed preproduction must demonstrate both successful real diagnostic reads and redaction/denial at disclosure boundaries. Test exact asynchronous job output, not just dispatch.

**Known outstanding prerequisites:** No verified technician group/role attester is wired into production composition as of this source candidate; live tests under two different AOT technician Entra identities, source native permissions/disclosure controls, exact AVMAC-1067 reproduction, and governed production release/readback remain pending. The matcher fails closed without the independently verified technician entitlement. No protected Core, running service, production registry, privileged provider permission, or live Datto device has been changed by the source-only branch.
