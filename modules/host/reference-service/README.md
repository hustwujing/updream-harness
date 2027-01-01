# Reference Service

Independent Vela host service for authorized creative materials and research.
See [design](../../../docs/superpowers/specs/2027-01-01-reference-service-design.md),
[contracts](../../../docs/superpowers/specs/2027-01-01-reference-service-code.md)
and [acceptance cases](../../../docs/superpowers/specs/2027-01-01-reference-service-cases.md).

For an operator-supplied v1 export, use
`python -m sandbox_harness.services.reference_service.packages PATH`.
The inspector reports aggregate counts only. It never writes to the input,
publishes a catalog or executes archive contents. A selected export needs
dependency validation against its base before activation.

## Runtime and rollout

The implemented surface is private catalog search. The object directory must
be service-owned and private. Use a dedicated PostgreSQL database. The migration
role runs `python -m sandbox_harness.services.reference_service.sync migrate`
with `SANDBOX_HARNESS_REFERENCE_MIGRATION_DATABASE_URL`. The importer uses
`SANDBOX_HARNESS_REFERENCE_IMPORT_DATABASE_URL` and
`SANDBOX_HARNESS_REFERENCE_OBJECT_ROOT` with
`python -m sandbox_harness.services.reference_service.sync publish PATH`.
Publish only approved shared-library exports. A complete snapshot seeds the
catalog. A selected snapshot overlays its named items. Neither command reads
another service's database.

Start the independent process with
`python -m sandbox_harness.services.reference_service.main`. Provision only
the read role, replay Redis URL and separate API and Gateway signing identities
to this process. Callers get their respective signing identity only. Use the
same operator-controlled switch path and exact owner list in each caller.
Restrict the loopback listener to the host. An enabled instance uses up to
two PostgreSQL connections, plus one independent importer connection during
publication. Check connection headroom before deployment.

The health endpoint reports liveness. Readiness also checks an active snapshot
and the nonce service. The default configuration is off. Both enablement and
an operator file containing exactly `on` with optional trailing newline are
required. Replace the file atomically with `off` to stop new operations.
Use the standard signed bundles as the deployment defaults. Independently
build each optional bundle with `--with-reference` and configure the pair
and emitted seven Skill digests together before enabling a scoped canary.
Drain pending executions before changing the current bundle identities.
Never treat an old package as the current protocol.

The current release contains no autonomous provider calls or new billing
authority. Registry search returns descriptions, not authorization to use
a source as an input to generation.
