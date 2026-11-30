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

A blocked preflight **still exits 3**, retaining the original
`DEVELOPMENT_DOCKER_ISOLATION=BLOCKED reason=IsolationError` signature, but
adds safe structured `code`, `next_action`, and `missing_components` fields.
Codes distinguish missing/untrusted user sockets, invalid endpoints, production
Docker aliases, unreachable daemons, malformed server attestation, absent
rootless server security mode, and untrusted data roots. These diagnostics
are read-only: missing tools are not installed, Docker is never redirected
to the production daemon, and failed attestation never becomes a PASS.

Privileged Docker/systemd integration tests use the existing GitHub-hosted
production-manager-disposable-lab.yml. The new
parallel-development-isolation.yml launches two independent GitHub-hosted
workstreams and verifies separate runner identities, Docker daemons, and
successful unprivileged disposable containers. Neither workflow is authorized
to use the Jason production host.

The source requires a separately approved, exact, governed rollout into the
pinned engineering worker before it is an operational production guard.
Do not relax the drift watchdog or bypass the protected release breaker.
The distinction between source merge, installed policy and end-to-end
operational acceptance must remain visible.

This protects governed engineering subprocesses against accidental Docker
access. It does not prohibit someone with direct shell and the production
Docker group from explicitly invoking that daemon; that broader interactive
access-control boundary requires its own governed deployment decision.
