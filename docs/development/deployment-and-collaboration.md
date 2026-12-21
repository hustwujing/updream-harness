# Deployment and Collaboration

## Applies to

Read this for releases, service restarts, provider switching, database
initialization, Runtime images, environment changes and Git publication.

## Isolation

Work only in `/data/wujing02/sandbox-harness-platform-parallel-ali` on branch
`sandbox-harness-platform-parallel-ali`. All generated data, dependencies,
caches, logs, databases and temporary files stay below this checkout's `.data`
tree or another explicit `/data/wujing02` path.

The deployment owns five PostgreSQL databases and roles. `run-service.sh`
removes the cluster administrator credential and exposes only the databases
required by the selected service. Do not add a shared application database or
cross-domain SQL session.

Runtime database logins do not own schemas or tables and have no CREATE/ALTER/
DROP authority. Explicit migration tools use the per-domain owner URLs from the
root-only `database-migration.env`; provisioning uses the root-only
`database-admin.env`. Never copy either file into a service environment or make
it readable by the `sandbox-harness` account.

## Releases

1. Inspect the working tree and preserve concurrent edits.
2. Run focused tests and the broader checks required by the changed contract.
3. Commit and push the tested source; verify the remote revision before
   publishing. Never publish uncommitted source or include concurrent edits.
4. Build an immutable service release from that committed revision with
   `tools/service_release.py`, or an
   external image-inference release with `tools/image_inference_release.py`.
5. Atomically select the manifest under `.data/service-current/`.
6. Check active Turns, leases and reconciliations.
7. For API and TaskClient, run `python3 deploy/ali/roll-replicas.py api`
   or `python3 deploy/ali/roll-replicas.py task-client` after selecting the
   release. Each replica restarts under systemd after SIGKILL. Check its PID,
   selected digest and direct health continuously for the Nginx upstream
   failure window plus one second. Require the local Nginx health route to
   return that replica's index before restarting its peer. Direct health
   alone can precede proxy reentry by several seconds. Use `--check-only`
   to verify both replicas without restarting them. On failure, investigate
   the failed check before proceeding. For other services use SIGKILL and
   recover through systemd or `deploy/ali/start.sh`.
8. Verify service health and rerun the failed or affected real cases. Record
   actual revision and evidence separately for unit, browser and real execution.

Credential reloads follow the same short restart path. Network probes run while
dispatch remains available; do not hold PlatformWorker stopped awaiting an
upstream response.

For an API release with new web assets, compute `SANDBOX_HARNESS_WEB_DIST_DIGEST`
from the selected release's bundled distribution using
`services.api.app.web_distribution_digest`. Update the pinned deployment value
before restarting API and verify the reported digest at `/api/health`.

`deploy/ali/start.sh` starts missing services. Use `deploy/ali/stop.sh` before a
sandbox provider switch. Do not start both provider gateways together.

## Runtime Bundle Rollout

A Bundle digest is frozen when API creates a Turn. After building and signing a
new Runtime Code or Content Bundle:

1. Update the selected deployment configuration and verify both bundle files.
2. Restart API so newly created Turns freeze the new digest.
3. Restart PlatformWorker and JobWorker so every Runtime creator reloads the
   same configuration. Restart other Runtime creators when their manifest
   declares that dependency.
4. Create a fresh real Turn and verify Runtime telemetry
   `resource.service.version` equals the selected Code Bundle digest.

Reading the new digest from an environment file or Host health endpoint is not
deployment evidence. A Turn created by an API process that still holds the old
settings will intentionally continue using the old frozen Bundle.

Runtime image/template changes additionally follow
[Runtime Image Upgrade And Rollout](runtime-image-rollout.md). Restarting only
the scheduler or only the Gateway creates a mixed catalog and is forbidden.

## Database Changes

Follow [Database migration](database-migration.md). The four business-domain
databases plus the GPU scheduling database are the only application
authorities. The `postgres` maintenance database is used only by
initialization/provisioning and its administrator URL must never reach an
application process.

Never delete production rows or reset a database without explicit user scope.
Test databases and stale predecessor databases may be removed only after their
processes and references are proven absent.

## Git

- Commit coherent changes with explicit paths.
- Do not reset, checkout or rewrite another process's work.
- Push only the tested branch and verify the remote head.
- Keep credentials and ignored `.data` artifacts out of Git.

## Cleanup

After verification, retain only selected service descriptors, the configured
Runtime/Code Bundle, current Controlled Runtime, all five production databases,
current object data and the final case report. Remove unselected releases,
historical test databases, caches, logs and build metadata after confirming no
active process references them.
