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

### Engineered source (not yet active in production)

- `AOTTechnicianDiagnosticGroupEntitlement` calls the already-governed `MicrosoftGraphGroupReader` using the existing independent `microsoft_graph_group_read` application and validated AOT internal boundary. It reads the current group identity and security type, current enabled Entra user, and *direct* group membership for the exact canonical Entra identity derived from the signed in `person-entra-*` principal. No group-membership cache is used; a revoked membership denies the next diagnostic. No matching group or an error denies; the AOT passive-read policy remains independent.
- Configuration is source-controlled and **off by default** in `config/microsoft_graph/technician-diagnostic-read-release.json`. An exact separately reviewed ON revision must set `schema_version=1.0`, `service=aot-technician-diagnostic-read`, `profile=aot-entra-group-observe-v1`, `client_id=client-aot-internal`, and canonical `tenant_id` plus actual `group_id`. The existing release-profile validator rejects partial, unknown, mismatched, symlinked, or malformed input.
- Both existing `production-deploy.sh` wrappers read this source declaration, clear the two diagnostic environment identifiers on rollback, and add **only** the existing Microsoft group-read AppRole files when the read-only profile is active. The credential source requires the established root-owned `0:1000:640` files in `/opt/jason/bootstrap/secrets/openbao/microsoft-graph-group-read-approle/{role-id,secret-id}`, mounted read-only as `/run/jason-secrets/openbao/microsoft-group-read/{role_id,secret_id}`. No group-write AppRole is needed or enabled. These changes do not activate the separate M365 group-admin pilot.
- Runtime composition accepts only the reviewed diagnostic profile's tenant and group as environment identifiers; its independent Graph reader validates the `client-aot-internal` boundary on every read. Role membership must be direct in the designated security group; nested group composition requires separate validation before use.

### Verified live preflight, December 1, 2026

- Existing `microsoft_graph_group_read` / `group-read` client boundary is **validated**, as is the separate `microsoft_graph_group_write` / `group-write` boundary (the write identity is unrelated and must not be enabled for this goal).
- The actual group-read AppRole files were **not visible inside** `jason-runtime`, `jason-mcp-pilot`, or `jason-pmv4-ticket-core` at inspection. Production injection/release is needed; source changes alone do not create or mount secrets.
- No authoritative AOT technician security-group identifier was found in the available source/configuration. No group identity has been guessed, no memberships created, and no authorization expanded.
- The protected release policy readback was `unknown` at the start of this continuation, so separate exact-revision production authority and a known-good rollback are essential before any live change.

**Outstanding prerequisites:** Owner-governed selection/verification of the actual AOT technician security group and membership roster; exact release-profile ON revision; read AppRole mount readiness; live tests under two different AOT Entra technician identities with real terminal command outputs and denial cases; source-native permissions/disclosure verification; exact AVMAC-1067 blocked command audit correlation; and governed exact-SHA production release/readback. Without a verified group and credential mount, diagnostic requests deny rather than inheriting ordinary staff read privileges. No protected Core, running service, production registry, privileged provider permission, or live Datto endpoint has been changed by this source-only branch.
