# Isolated Graph engine review

These files are inputs for a separate, signed deployment. The launcher cannot create or start the engine. The CI fixture uses a disposable runner without a tenant, provider credentials or an uplink.

## Before deployment

- Check the exact reviewed unit and configuration. The installed watchdog monitors installed and transient Jason units. Require normal governed declaration of the engine unit before staging it on Jason. No container exception, watchdog deferral or change to production Docker is part of this proposal.
- Use a fresh Root-owned network namespace at `/run/netns/jason-graph-preprod`. Verify its network identity differs from the host before starting Docker. Keep containerd, Docker state, bridges, forwarding and firewall rules separate. Do not reuse the production engine's bridge. Reserve an unused private subnet for the empty dedicated bridge named `jason-graph-usercount-preprod` inside the isolated engine.
- Require a private address in that namespace reachable from both the authorized relay and the local Root probe. Verify relay-only ingress plus that probe, restricted DNS and outbound access to Microsoft sign-in, Graph and the isolated OpenBao path. Host loopback cannot supply these routes. If the reviewed upstream changes, obtain a new exact relay decision and effective readback. Disallow other workloads and production credentials.
- Stage the reviewed daemon configuration at `/opt/jason-preprod/engine/daemon.json` with Root ownership and mode 0400, private parents, and dedicated empty storage. Keep the engine socket under a Root-only 0700 directory. Plan room for startup, decision and cleanup within the engine's one-hour limit. The launcher requires the approved pilot window plus more than four minutes for cleanup.
- Verify the dedicated image's exact local ID and provenance. Bind the protected `engine_fingerprint()` readback in `launch.engine_sha256` before computing the reviewed configuration fingerprint. The signed manifest pins this value. Changing the process, socket, namespace or engine identity requires fresh review. Never reuse an earlier claim.
- Preserve the isolated Owner, client, certificate and AppRole admission checks. Verify the actual callback and repeat customer reads through the authenticated interface. An HTTP probe alone proves no customer access.

## Expiry and rollback

Let the original signed executor remove only its verified claim-owned container. If engine identity changes, stop and preserve the intent for authorized recovery. Never retry cleanup against another endpoint. Confirm the dedicated container is absent, the relay has returned to its closed state, and the production breaker and fresh independent drift sample remain healthy. Stop only the dedicated engine cleanly under the approved teardown before its hard timeout. Reaching the timeout can mark the unit failed and reopen the production breaker. Retire only the separately approved pilot resources under the deployment rollback plan. Do not redeploy the older shared-socket launcher for acceptance.
