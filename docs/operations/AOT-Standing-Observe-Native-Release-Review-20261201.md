# AOT standing OBSERVE diagnostics — native release review

**Status:** Source-only bounded release admission candidate. No Root installation,
no signed exact production approval, no deployed component image, and no staff-wide
production activation are claimed by this document.

## Owner-approved access population

The Owner selected **Option A** on December 1, 2026: all **active,
independently authenticated AOT human staff** (not just independently verified
Tech group members). The existing AOT organization-level OBSERVE identity grant
and JIT user identity binding supply the principal boundary. Inactive, disabled,
foreign-tenant, external, service, anonymous, impersonated, unverified and
conflicting identities do not inherit the grant. This decision accepted the
wider *population*; it was not an exact production release or a security-review
certificate. Issue #2904 holds the Owner decision and end-to-end acceptance.

## Previous and proposed authority

Before release, live Runtime and MCP do **not** have
`JASON_AOT_TECHNICIAN_DIAGNOSTIC_READ_PROFILE=bounded-endpoint-observe-v1`.
The `endpoint.powershell.read` capability may already work for the Owner, but
staff-wide bounded SYSTEM-context diagnostic admission is not proved active.

After a separately governed exact release, the active AOT human OBSERVE policy
may dispatch a single Datto endpoint read diagnostic using the dedicated,
registered `endpoint.powershell.read` path, subject to independent client,
provider and device authorization, strict read-only command classification,
finite event result counts, output caps, audit correlation, and terminal job
readback. No generic PowerShell or ad-hoc component execution becomes standing
safe. Arbitrary file contents, registry values, process command lines,
secrets, high-risk channels, cross-target sessions, writes, service changes,
reboots and other disruptive operations remain disallowed or independently
controlled by existing governance.

## Reviewed release type and exact projections

Only source profile `aot-standing-endpoint-observe-v1`, normal schema 3, with
`standing_authority=true` and `provider_writes_allowed=false` may use the
source-bound standing-OBSERVE exception. The exact two targets are
`jason-runtime` and `jason-mcp-pilot`. Both projections must carry exactly the
bounded diagnostic source paths, including their versioned ON profile and
classifier/security tests. The source reads the exact ON declaration at
both projected candidate commits and protected main. The private exact
manifest, signer, release policy, reviewed source SHA, image digests, rollback
container identities and provider/client restrictions remain independently
verified by the existing coordinated native Root host.

- Protected diagnostic source merge: `101608927318fe7b8e3bc479b5b67976662ceb1d`.
- Runtime source baseline `675385a0c0330470eb2b8dd9ee9709020048fa46` to
  source-only projection `8d27120b41e0a0d0f3b14b764e5dc56c0a16e9fe`.
  Patch SHA256 `2443165c69022f38056249fb11280fda3ff8e8fde6173d891dad2e9b83e300ea`.
- MCP source baseline `86a7c1c37db0603beaa8f8c39e0622343b1b03c1` to
  source-only projection `65502a63884484540b80e61621392b34da2a4af0`.
  Patch SHA256 `c5e080fee879f7892f87f36ed32a63470323337c83f84246aa3d7fb9df445a74`.
- Existing rollback-current Runtime image:
  `sha256:186977467897e6944f5c5f0d51c0d465b3515174c44fda1e390ccd5d2b18bff7`.
- Existing rollback-current MCP image:
  `sha256:5ef62c30c35e98ca631b2fc8ea2a38a8b574a38e21f3423f4fe1f2ff09e0c16d`.

Source-only admission using those actual immutable Git refs passed. That test
used **synthetic image identifiers** to exercise source validation, so it
cannot serve as an actual Root image, preprod, receipt or production approval.

## Native transaction constraints

This change extends the **existing** coordinated release implementation; no
new builder, approval engine, root service or queue is created. The previous
schema 2/3 non-standing release envelope remains valid unchanged. The new
risk class binds `standing_authority=true` to the exact signed manifest and
to Root's public eligibility readback; its signed Owner approval envelope
must match this flag exactly, never silently claim `false`. The only
candidate environment override allowed for the two targets is the single
validated diagnostic-profile key; no owner-UAT bind mount or credential mount
is introduced. The native controller preserves its source/approval/circuit
breaker gates, exact image and configuration fingerprints, serialized
one-attempt promotion, protected Ticket Core, immutable originals and
reverse rollback.

The signed existing **Root controller successor** from #2913 is source-merged,
not evidence that this later native risk-profile revision is installed. A
new exact, independently authorized Root-installed code/policy successor
must pin all changed controller/host/issuer modules and update their existing
code hash closures atomically. Do not replay an accepted one-use receipt.

## Independent review and release acceptance still required

Under `docs/operations/Jason-Risk-Based-Independent-Review-20261110.md`,
this is a **material standing authority/information-release change**.
An independently performed review must examine the exact candidate and
record accepted/denied boundary cases, including foreign client, revoked
staff, arbitrary shell, sensitive credentials, event oversize, wrong signed
scope, altered image, wrong Owner, stale/replayed receipt and rollback.
The implementation author and CI cannot certify their own independent review.

After independent review and current protected CI: verify the installed
Root controller successor, immutable component build images and exact
production configuration, production-equivalent preprod and rollback;
request **one authenticated Owner production release decision** bound to
both component digests and rollback; then execute the existing native
serialized release. Postflight requires two separate independently
signed-in actual AOT staff users, representative workstation/server reads,
recorded Datto terminal stdout/stderr, negative denied requests, audit,
Ticket Core continuity, Runtime/MCP health, breaker/drift and rollback
readiness. Do not mark #2904 complete until live acceptance succeeds.

## December 1 — exact MCP issuer closure correction

The original two fifteen-file projections passed their local diagnostic tests,
but the MCP baseline also requires the coordinated approval issuer's new
`standing_authority=true` envelope acceptance from the merged native source.
Retain the original Runtime projection unchanged. Replace only the MCP projection
with immutable, published source `93956a71cead824da5af062bc4a5f13432c50044`
under `refs/heads/prep/aot-observe-mcp-issuer-20261201`; it descends from the
same signed MCP rollback baseline and changes exactly **16** paths. Exact
binary patch SHA256:
`b41551dbabe5223d2cfd1ecb29612374cd5e39e1d317b6c20796b9e76af8fd20`.
The extra MCP source file is exactly
`implementation/mcp_service/src/jason_mcp/release_approval_request.py`,
identical by Git blob to merged protected main. The native manifest must prove
that MCP path is present and is forbidden in the Runtime projection. No new
provider operation or production activation is implied.
