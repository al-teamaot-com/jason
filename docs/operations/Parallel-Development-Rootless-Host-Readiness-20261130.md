# Parallel development: Jason host rootless Docker readiness (2026-11-30)

Status: **non-production readiness evidence**. This document does not authorize
installation, Docker startup, Root mutation, Teams changes, or a release.

## Purpose and protected boundary

Complete the already reviewed parallel engineering isolation without touching
Teams development, the currently installed engineering manager, the production
Docker daemon, protected release controls, or shared source worktrees. Existing
Python/Git engineering may run in independent source checkouts while Docker
backed development tests fail closed. Do not make a Root or production change
on the strength of source tests alone.

## Read-only host facts (Jason, user `al`)

- Ubuntu 24.04.4 LTS; rootless extras, rootlesskit, and the Docker client exist.
- UID 1000 has `/etc/subuid` and `/etc/subgid` ranges of 65,536 each;
  unprivileged user namespaces are enabled and lingering is enabled.
- The `default` Docker context targets `unix:///run/user/1000/docker.sock`;
  `/home/al/.profile` has SHA256
  `78e0b9667db5ba687411bf6a7767ede7b64b902ee960a90b58e7938153d5ed0e`.
- `/run/user/1000/docker.sock` is absent and user `docker.service` is not
  installed. `newuidmap`, `newgidmap`, `slirp4netns` and `fuse-overlayfs` are absent.
- **Independent isolation blocker**: `al` belongs to the `docker` group,
  and the existing production `/run/docker.sock` is root:docker, mode 0660.
  The current user **can** read and write that socket. The reviewed source
  preflight now refuses a local rootless PASS under this condition, even after
  a separate rootless socket appears. This does not justify removing the
  existing operator account's group access while Teams is active. Establish
  an independent engineering execution identity or another governed,
  demonstrably enforced OS boundary that retains the Root release controller
  on its own authorized path, then verify the actual service identity cannot
  access the rootful socket.
- AppArmor's `kernel.apparmor_restrict_unprivileged_userns=1`; a RootlessKit
  profile file is present with `userns,`, but its **loaded** status is not
  readable from this unprivileged session. A nonpersistent
  `unshare --user --map-root-user /usr/bin/true` test fails with
  `write failed /proc/self/uid_map: Operation not permitted` before installing
  `uidmap`. Do not attribute this uniquely to AppArmor or weaken kernel policy.
  Revalidate UID/GID mapping and the installed profile after the separately
  approved prerequisite installation, before daemon promotion.
  No external `pasta` or `vpnkit` network driver binary is installed.
  However RootlessKit **3.0.2 advertises a built-in `gvisor-tap-vsock`
  network driver**, and Docker's documented default is that driver when
  external drivers are absent. Its functional readiness still requires a
  separately approved live rootless-daemon test; do not label the missing
  `slirp4netns` package itself as a blocker.
- Docker's vendor setup tool (`dockerd-rootless-setuptool.sh --force check`)
  fails on missing `uidmap`. The `--force` flag in a *check* only skips the
  rootful-daemon coexistence veto; this observation is not an approval to
  install or start anything.
- Read-only `apt-get -s install uidmap` proposes exactly `uidmap` and
  `libsubid4`, with **0 upgrades and 0 removals**. A broader recommended
  rootless networking/storage simulation adds `slirp4netns`, `libslirp0`,
  and `fuse-overlayfs`, still with **0 upgrades and 0 removals**.
  Both are optional choices pending supported runtime networking/storage
  acceptance; `uidmap` is the only vendor-check-confirmed missing package.
  Re-run the
  package simulation before an approved actual installation.
- Existing development Docker preflight exits 3 and reports
  `DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=IsolationError` (exit 3).
  The updated candidate also identifies `code=rootless_socket_missing`,
  `next_action=review_rootless_user_backend_setup`, and
  `missing_components=uidmap`. This is the expected
  safety outcome while rootless Docker is unavailable; it grants no setup
  or release authority.
- The current candidate's new `--inspect-local` read-only inspection reports
  **both** `rootless_socket_missing` and `production_socket_accessible` for
  effective UID 1000, plus `missing_components=["uidmap"]`. It does not
  contact production/rootless Docker and is never an authorization.
- The installed `jason-pmv4-engineering.service` is `User=al`, `Group=al`
  with `PrivateUsers=no` and no `InaccessiblePaths`; its existing path and
  spool bindings depend on `/home/al`. Existing account `jason` does not
  have the required subordinate ID allocation or installed worktree access,
  while account `jason-admin` has separate administrative authority. Neither
  can be assumed an approved drop-in engineering substitute. Develop an
  explicitly reviewed **configuration-first isolated execution identity**
  and filesystem/approval mapping, while retaining the independent protected
  release controller. No account/group/unit modification is authorized here.

## Work that can proceed without changing production

1. Review protected Main and any independent Teams release state read-only.
2. Run Python/Git-only isolated engineering tests, and use the existing
   GitHub-hosted disposable-Docker acceptance workflow for container tests.
3. Preserve the existing pinned manager, Root breaker/attempt ledger, and
   immutable production Docker, drift, approval and service states.
4. Keep this preparation in an independent engineering branch; do not merge
   merely to publish a readiness note or invalidate current release source pins.

The detailed, verified service identity/source/spool custody matrix and
configuration-first split-release gates are in
[Parallel-Development-Execution-Identity-Boundary-20261130.md](Parallel-Development-Execution-Identity-Boundary-20261130.md).
It is **source release preparation**, not a request to rewrite the protected
engineering systemd unit while Teams is processing.

## Ordered future activation (each existing governance gate applies)

1. After determining that production changes can occur without disrupting
   Teams, obtain exact-action approval for a reversible **host prerequisite**
   change. Review an up-to-date package simulation including a supported
   rootless networking backend selection (including the built-in fallback)
   and the retained Root, systemd and Docker states. Install only the approved missing dependencies.
   Do not run apt autoremove or upgrade unrelated packages.
2. Re-run the vendor rootless prerequisites check **read-only**. Fix any
   remaining prerequisite through its own reviewed scope rather than silently
   choosing a privileged daemon or context alias.
3. Under a separate, appropriate exact installation approval, establish the
   non-root engineering Docker service and pinned per-user socket at
   `unix:///run/user/<engineering-uid>/docker.sock`. The existing rootful
   production Docker daemon, contexts, containers and networks must not be
   changed. **Do not use an engineering account that retains direct access
   to the rootful Docker socket.** The current reviewed default happens to
   be UID 1000, but adoption requires an approved identity separation plan
   before calling it safe. Require working unprivileged UID/GID mapping,
   enforced user namespace policy, server-side rootless attestation, and
   documented Root release-controller separation.
4. Resolve the independently governed Root breaker and engineering-manager
   successor path using its approved separate exact scopes. No manual breaker
   edit or retry reset; no modifications to Teams/Gateway/Runtime/MCP.
5. On the actually installed worker, run
   `python3 tools/ci/require_isolated_docker.py --check-only` in a correctly
   pinned non-root engineering environment. Require
   `DEVELOPMENT_DOCKER_ISOLATION=PASS mode=local_rootless`, then verify
   development stages use only that socket, while release bridge and breaker
   recovery retain their unchanged independently governed environment.
6. Verify two real independently admitted engineering workstreams and their
   separate source workspaces, and independently compare the existing hosted
   disposable-Docker receipts. Require no undeclared production Docker
   containers and no newly triggered production drift.
7. Verify protected Root readback is healthy, current drift is PASS with zero
   new problems, no changed Teams Gateway/container identity or service
   interruption, and existing ticket processing is not regressed. Do not
   declare operational completion from CI checks or a successful process
   start alone.

## Stop/recovery conditions

- Any unexpected Teams heartbeat, Gateway, or ticket-processing impact:
  **stop work immediately**, preserve immutable evidence and restore only
  changes authorized in the exact installation rollback.
- Any rootless-to-rootful socket alias, wrong UID ownership, absence of
  `name=rootless`, untrusted Docker data root, or stale Root drift: fail closed.
- Any container/image/network or systemd change outside the exact scope:
  fail the acceptance and use approved rollback, with readback verification.
- Never remove system packages blindly as rollback; first verify dependency
  impact and use the governed before-image/restore plan for actual changes.

## Existing accepted source evidence

- #2845: isolated development Docker source and GitHub two-workstream hosted
  acceptance succeeded; run `46416010803` reports both workstreams and the
  independent daemon/runner comparison PASS.
- #2846-#2848: reviewed engineering-manager successor source merged, not
  installed. #2850/#2851: Root recovery/anchor-rotation source merged.
  The independent Root rotation runner is installed at reviewed SHA256
  `65f95bdae5397b073aa9e8fa6926a8be5d6242d6f8cc1ec2faf5f9d5724e666e`,
  with Root-owned mode-0400 trust policy. Owner-recorded protected Root repair
  scope `4f97cdb7e96d142a51058e2a66a8eceaf8e68026fe01582612c2418361fb281a`
  is **verified** in issue #2849; 14/14 installed Root anchor files also
  independently match the reviewed after-images with Root ownership/mode
  0444, and the Owner approval listener is active. Only the subsequent
  breaker scope `76261f96d59a768c52420d788fbca003ac94a92cc3747a2ab142987c21008241`
  remains unexecuted and requires a separately authenticated exact approval;
  manager promotion remains independent. Unprivileged readback does not
  expose the protected Root-only transaction ledger.
- Reproduced from exact `0d014ea6b3638559ddf2f756ab3176a012765405`
  isolated checkout: 10/10 `test_development_docker_isolation.py` tests PASS;
  source worktree clean; host rootless preflight BLOCKED as expected.

This is a reviewable preparation record, not operational activation.

## Fresh host-level source acceptance (same day, no shared-service changes)

On Jason, two **actual independent local test processes** ran concurrently
from detached, clean worktrees of exact Main
`64f6a0b2bae57e0c07c810938cebbc1ef247e6fc`:

- `teams-simulation`: `tools/tests/test_development_docker_isolation.py`,
  **10/10 passed**, clean isolated checkout.
- `operations-simulation`: `tools/tests/test_engineering_pipeline.py`,
  **24/24 passed**, clean isolated checkout.
- Both ran as non-root user `al`, without production Docker contact, and their
  observed test intervals **overlapped by 208.27 ms**. The 2 independent
  checkout paths were different, both remained clean, and the baseline
  uncommitted Teams procurement source SHA256 remained
  `f707a297c67e842d6e6a40aa981253ceb822eb7d7e53cfcb2e33ff23d14a22e6`.
- Private local test receipt:
  `/home/al/.jason-parallel-review.lCd0WlpD/parallel-local-acceptance-20261130.json`.
  This is an engineering-lab receipt, **not** a Root-signed production audit.
- Independent native Root anchor rotation source regression:
  `python3 -m pytest -q -p no:cacheprovider
  tools/tests/test_owner_objective_anchor_rotation.py` = **31 passed**.
  No Root activation, anchor installation or service mutation occurred.

These results independently verify local source-checkout and unit-test
parallelism, not installed engineering-manager concurrency or production
Docker isolation. The next required verification remains the real authorized
host implementation with separate rootless Docker and live governance readback.
