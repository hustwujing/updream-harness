# Runtime Image Upgrade And Rollout

## Applies to

Required for every Runtime foundation, dependency Profile, Harness client,
Bootstrap or Provider template upgrade. It also applies when republishing an
unchanged image under a new Provider template identity.

## Release identity

Treat the following as one rollout unit, never as independent settings:

- immutable `Profile x Harness` image artifact digests;
- Provider template refs and revisions in the Provider overlay;
- the signed Profile Catalog digest;
- Gateway's in-memory execution catalog;
- API, PlatformWorker and JobWorker frozen catalog views;
- every live scheduler node's advertised `image_ref/image_digest` inventory.

A rollout is not selected merely because the templates are ready or the
environment file points at the new catalog. Completion requires every live
consumer and node inventory to report the same identity matrix.

## Required sequence

1. Build every affected `Profile x Harness` image from a clean revision using
   domestic mirrors and project-local caches. Never mutate an existing tag.
2. Run image, toolchain, native Harness, UID 10001, FUSE and representative
   artifact probes on every affected final image. Browser profiles must launch
   Playwright through the installed Chromium proxy wrapper and render a local
   fixture. Check that descriptors 3 and 4 survive the DevTools pipe launch
   and the proxy bridge remains enabled. A version check cannot exercise this.
3. Publish all new Provider templates without deleting the selected or previous
   templates. Wait for Provider readiness and run one create/health/delete
   canary per affected Profile and Harness.
4. Generate the complete Provider overlay and signed Profile Catalog. Merge
   unchanged rows; partial matrices are invalid.
5. Run `tools/verify_profile_convergence.py` against the catalog, Provider
   overlay and a fresh scheduler node-inventory snapshot. Do not continue on a
   missing or stale identity.
6. Atomically select the catalog configuration. Restart every long-lived
   catalog consumer: API replicas, Sandbox Gateway, PlatformWorker, JobWorker,
   AllocationWorker and the node/inventory publisher. Verify each process
   loaded the selected catalog path and digest; reading the env file alone is
   not evidence.
7. Wait for fresh node heartbeats, rerun the convergence tool and require zero
   old digests in live inventories.
8. Run fresh real canaries for Primary, Child, Reviewer and Operation paths.
   The Child canary must create a durable Job and prove its frozen
   `resource_requirements.image_digest` equals the live node profile before
   Runtime acceptance.
9. Scan nonterminal Job attempts. A pre-accept Job whose frozen image is no
   longer advertised must terminate as `execution_profile_unavailable` with
   `side_effect_state=none`; its continuation may re-delegate under the new
   catalog. It must not remain in `infrastructure_capacity_wait`. Accepted work
   retains its original identity and is never rewritten.
10. Observe a bounded window covering new Turns, retained-sandbox reuse,
    replacement and Worker SIGKILL recovery. Only then may old templates or
    images be considered for cleanup.

## Rollback

Keep the previous complete overlay, catalog, service descriptors and Provider
templates. If any convergence or canary gate fails:

1. stop admitting new work if mixed identities could be frozen;
2. reselect the previous complete catalog and service descriptors;
3. restart the same full consumer set;
4. wait for node inventory convergence and rerun Primary/Child canaries;
5. preserve accepted Jobs and ownership handles under their frozen identities.

Never repair a mixed rollout by editing a persisted accepted Job, changing its
image digest, or deleting a Provider object whose durable ownership is active.

## Completion evidence

Record source revision, image digests, Provider refs, overlay/catalog digests,
service releases, process PIDs after SIGKILL, convergence output, all canary
results, affected pre-accept Job outcomes, rollback selection and the earliest
time old templates may be cleaned.
