# Parallel engineering: non-production execution identity release boundary

Status: **reviewable engineering release preparation only** (2026-11-30).
Not an identity grant, installed systemd unit, privileged installer, Root
release scope, or permission to merge/deploy. This analysis explicitly keeps
existing Teams development and the shared Root-controlled release system intact.

## Why a Docker endpoint variable is not sufficient

Jason's installed `jason-pmv4-engineering.service` uses `User=al`, `Group=al`,
`PrivateUsers=no` and no `InaccessiblePaths`. The `al` account belongs to the
production `docker` group. `/run/docker.sock` is root:docker mode 0660;
read-only `os.access(/run/docker.sock, os.W_OK)` returns **True** when evaluated
as `al`. Therefore any untrusted development subprocess using that identity
could explicitly connect to the production daemon, even if its `DOCKER_HOST`
environment points to a separate rootless Docker daemon. A path-only mask or
renamed Docker context cannot be assumed to remove this authority across
other filesystem/procfs paths. The existing shared preflight correctly vetoes
local attestation while the effective development identity retains that access.

The native pipeline also runs seven ordered stages under one account:

- Ordinary work: `support_repair`, `todo_intake`, `development`, `integration`.
- Independently governed control: `release_bridge`,
  `engineering_supervisor`, `release_breaker_recovery`.

Do **not** change the latter stages' Root trust, accepted provider writes,
source integration, breaker retries or release ownership merely to give
ordinary development a safer Docker daemon.

## Current filesystem custody (verified read-only on Jason)

| Path / identity | Current custody | Implication of splitting work identity |
| --- | --- | --- |
| Installed unit `jason-pmv4-engineering.service` | systemd system unit, `User=al`, `Group=al` | Cannot simply replace `User=` without a reviewed manager/authority transaction |
| `/home/al` and `/home/al/.local` | `al:al` modes `0750` / `0700` | New user cannot traverse installed source path by default |
| `/home/al/.local/lib/jason/engineering-worker-source` | symlink into `/srv/jason/archive/engineering-artifacts/...` | Follow symlink and verify trusted source/candidate custody, not just link access |
| `/srv/jason/archive/engineering-artifacts` and target checkout | `al:jason` mode `2700`; target `al:al` mode `0700` | Existing release source not accessible to a new user; do not relax archive tree globally |
| `/var/lib/jason/openclaw` | `al:al` mode `0700` | Shared engineering admission/state is inaccessible to unrelated UID |
| `/var/lib/jason/openclaw/support-repair` | `al:al` mode `0700` | Existing durable claims must not be moved/re-owned blindly |
| `/var/lib/jason/openclaw/release-manager` | `al:al` mode `0700` | Keep privileged release/reconciliation journal under existing governed custody |
| `/home/al/jason-worktrees/owner-approved-development`, `/home/al/jason-worktrees/support-repair` | `al:al` mode `0700` | New work UID needs its **own** bounded workspaces, not broad access to old claims |
| `jason` (UID 997) | service account for separate runtime | Do not repurpose; unrelated trust, source and workspace boundaries |
| `jason-admin` (UID 1001) | separate administrative account | Do not repurpose an admin identity for untrusted development work |

These observations do not authorize chmod, chown, ACL changes, group changes,
new user creation, package installation, unit override, rootless daemon startup,
or any protected Root action.

## Configuration-first target (design, not installed)

A governed engineering execution policy should select the execution profile
for **work stage vs control stage** from typed configuration, rather than
hard-coding vendor/user/tool decisions into individual playbooks. The policy
must bind the intended effective UID, worktree root, durable state mediation,
rootless Docker endpoint derived from that UID, forbidden production socket,
and exact installed source/release scope. Policy identity, file custody and
release stage routing must be attested together; a free-form JSON switch or
shell environment override cannot itself grant OS authority.

Separate *ordinary engineering execution* under a dedicated non-admin,
non-`docker` identity with its own user-owned rootless daemon and isolated
worktrees. Preserve release-control and Root-approved integration under their
current independently approved identities. Durable claim/approval exchange
needs a purpose-scoped filesystem/API boundary with no direct read/write access
to protected release ledgers or provider credentials. Review the split against
the current native manager's source-closure and unit pin requirements before
releasing; do not edit the protected installed unit independently.

A systemd path mask can add defense in depth, but is **not** acceptance proof
for a same-UID worker that retains the ability to reach production Docker via
other mount/procfs or IPC paths. A new account without inherited Docker rights
(or equivalently enforced and adversarially verified isolation) is the
required authority boundary. Avoid altering `al`'s active groups, existing
Teams process credentials, home access, or Root manager ownership in place.

## Ordered future release scopes and go/no-go checks

1. **Source closure / safe review**: independently pin the current manager,
   Root-anchor receipt/rotation status, source predecessor and approved
   rollback. Review existing managed-worker metadata and all cross-stage
   dependencies. Fail if a target overlaps another active Teams release.
2. **Identity and workspace boundary (distinct exact approval)**: authorize
   a dedicated least-privilege engineering execution identity and isolated
   source/worktree/state mediation. Review exact before-images, allowed
   traversal/ACLs, grants, rollback and no exposure of existing release
   secrets. Never chmod a shared parent recursively or reuse `jason-admin`.
3. **Rootless prerequisites (distinct host change)**: revalidate APT index
   and exact package simulation for `uidmap`/`libsubid4`; verify subordinate
   UID/GID ranges, userns/AppArmor policy and rootless daemon data directory.
   Never disable AppArmor or connect to rootful Docker to make a test pass.
4. **Native manager successor (distinct release approval)**: only through
   the current reviewed Root transaction and its actual authoritative
   install path, bind a separately executed work-stage profile to its
   verified UID; leave release bridge, supervisor and breaker control on
   their native trusted path. Existing breaker and production freeze must
   pass unchanged; no direct service unit overwrite or independent restart.
5. **Identity-negative acceptance**: run `--inspect-local` in the actual work
   execution context. Require `production_socket_accessible` absent and no
   missing packages. The inspect command must still return **4** if merely
   ready for rootless backend attestation; it never authorizes work. Check
   actual systemd UID/groups and local source/worktree paths, not an unrelated
   interactive shell UID.
6. **Backend-positive acceptance**: require `--check-only` to return 0 with
   `DEVELOPMENT_DOCKER_ISOLATION=PASS mode=local_rootless`, correct RootlessKit
   security option, nonproduction Docker data root, and no remote Docker
   endpoint or production socket alias. Fail closed on all other outcomes.
7. **Operational acceptance**: run two **real** governed workstreams with
   separate worktrees and recorded independent activity; confirm dependency
   admission, release-control owner isolation, no new production container,
   fresh Root drift/health and unchanged Teams Gateway/runtime/ticket state.
   Preserve immutable evidence and verify rollback if a gate fails.

## Current source-only results and remaining boundary

Draft PR #2852 adds reusable, multi-blocker `--inspect-local` and retains the
strict fail-closed `--check-only`. On current host UID 1000, the inspection
returns both `rootless_socket_missing` and `production_socket_accessible`,
with `uidmap` missing. The independently installed Root rotation entry matches
its reviewed SHA, but this does **not** establish a completed anchor rotation,
closed breaker, accepted manager successor, or a safe production deployment.

No source-only test or hosted disposable Docker CI receipt can substitute for
a governed, enforced production execution identity and live operational
readback. **Do not publish this design as an installed control.**
