# Parallel development Docker execution isolation

Status: engineering candidate; source and CI testing do not constitute a
production-installed change.

The engineering pipeline has a shared ceiling of three slots across critical
support and authorized development. Development and support stages receive a
pinned per-user Docker endpoint at unix:///run/user/<uid>/docker.sock. They
never inherit DOCKER_HOST=unix:///run/docker.sock, DOCKER_CONTEXT, Docker TLS
variables, or release-controller daemon access. A missing rootless endpoint
fails Docker-backed tests closed; ordinary Python/Git tests can still proceed.
The separately governed release bridge, supervisor, and breaker-recovery
stages retain their existing environment and production controls.

Local Docker-backed tests must first run:
python3 tools/ci/require_isolated_docker.py --check-only

The preflight verifies socket ownership, type, absence of a production socket
alias, effective Docker endpoint, and server-side rootless security mode. A
renamed production Docker context is not an isolated development daemon.
Even after the rootless daemon is installed, **local acceptance must fail** if
its engineering service identity has **write permission** on the rootful
production Docker socket (sufficient for a Unix-socket connection). The check is metadata/permission-only and never connects to
that socket. The existing release-control stages remain under their separate
governed installation, not the ordinary development identity.

A blocked preflight **still exits 3**, retaining the original
`DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=IsolationError` signature, but
adds safe structured `code`, `next_action`, and `missing_components` fields.
Codes distinguish missing/untrusted user sockets, invalid endpoints, production
Docker aliases, unreachable daemons, malformed server attestation, absent
rootless server security mode, and untrusted data roots. These diagnostics
are read-only: missing tools are not installed, Docker is never redirected
to the production daemon, and failed attestation never becomes a PASS.

To inspect **all local prerequisites in one pass**, without contacting either
Docker daemon, use:

```shell
python3 tools/ci/require_isolated_docker.py --inspect-local
```

The machine-readable `DEVELOPMENT_DOCKER_READINESS` result includes
`status=blocked` or `status=attestation_required`, `blockers` with stable
`code`/`next_action`, `missing_components`, `effective_uid`, and
`expected_endpoint`. It always sets `backend_verified=false`. The inspection
returns exit **3** for blocked prerequisites and exit **4** when those
prerequisites are present but daemon attestation remains outstanding. It never
returns zero: only the existing `--check-only` server attestation may produce
`DEVELOPMENT_DOCKER_ISOLATION=PASS`. The aggregate check independently
assesses the user socket **and** production socket accessibility even if the
former is absent. Its scope is the effective Unix identity of the calling
process; run it as the actual engineering service identity when verifying
an installed service. Never infer a safe production identity from a developer
shell run as a different user.

Privileged Docker/systemd integration tests use the existing GitHub-hosted
production-manager-disposable-lab.yml. The new
parallel-development-isolation.yml launches two independent GitHub-hosted
workstreams and verifies separate runner boot identities, **local Unix Docker
sockets**, and successful unprivileged disposable containers. Hosted VM images
may carry identical `docker info .ID` identifiers even on distinct runners;
engine IDs alone are not reliable daemon-isolation proof. The shared receipt
validator rejects identical boot identities, remote Docker endpoints,
unverified local sockets or source mismatches. Neither workflow is authorized
to use the Jason production host.

On the November 30 draft-review workflow run `46434255200`, both separate
hosted Docker workloads passed, but the old final verifier incorrectly
rejected their matching image-derived Docker IDs. The source revision after
this finding replaces that test with boot identity plus local socket
attestation. The corrected hosted run `46436742314` on draft #2852 was
verified PASS across both workstream jobs and their independent comparison;
current-run receipt pairs were independently validated on Jason. Source
passing these checks is not evidence of a completed native manager rollout.

The source requires a separately approved, exact, governed rollout into the
pinned engineering worker before it is an operational production guard.
Do not relax the drift watchdog or bypass the protected release breaker.
The distinction between source merge, installed policy and end-to-end
operational acceptance must remain visible.

This protects governed engineering subprocesses against accidental Docker
access **and prevents claiming rootless acceptance** while the ordinary
engineering identity retains direct production Docker socket access. A
preflight test alone cannot sandbox arbitrary shell code: actual service
isolation requires a separately approved, enforced identity or operating-system
boundary. The host's currently shared operator account must not lose Docker
group access or have service privileges changed just to satisfy this gate while
Teams and release-control work remain in progress.
