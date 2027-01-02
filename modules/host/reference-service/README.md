# Reference Service

Independent Vela host service for authorized creative materials and research.
See [design](../../../docs/superpowers/specs/2027-01-01-reference-service-design.md),
[contracts](../../../docs/superpowers/specs/2027-01-01-reference-service-code.md)
and [acceptance cases](../../../docs/superpowers/specs/2027-01-01-reference-service-cases.md).

For an operator-supplied v1 export, use
`python -m sandbox_harness.services.reference_service.packages PATH`.
The inspector reports aggregate counts only. It never writes to the input,
publishes a catalog or executes archive contents. Selected exports require an active base. Missing linked characters are reported as facts and do not prevent browsing.

## Runtime and rollout

The service exposes signed search, details, previews, authorized member streaming and source discovery. The object directory must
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
the read role, replay Redis URL and separate API, Gateway and Job Worker signing identities
to this process. Callers get their respective signing identity only. Use the
same operator-controlled switch path and exact owner list in each caller.
Restrict the loopback listener to the host. An enabled instance uses up to
two PostgreSQL connections, plus one independent importer connection during
publication. Check connection headroom before deployment.

The health endpoint reports liveness. Readiness also checks an active snapshot
and the nonce service. The default configuration is off. Keep the same exact pilot owner list and
operator file across all callers and the service. With deployment enablement
set, replace the operator file atomically using one of these exact values.
A single trailing newline is allowed.

- `on` admits the configured pilot owners only.
- `authenticated` admits logged-in browser accounts. The API checks the
  current session at each entry point, including confirmation. New Turns use
  that account identity. Guest sessions and signed task callers gain no grant.
  Authorized internal continuations use the original Turn's frozen bundle pair.
- `everyone` also admits direct browser guests with a valid owner. It does not
  bypass WJ sign-in or expand network access. Restricted Turns cannot reuse
  this grant after narrowing to `authenticated`.
- `off` stops new work. Unknown values fail closed. Use `on` to return to
  the pilot list. Never edit the operator file in place.

Before widening access, verify the service, API, both worker types and gateways
all run the same audience policy. Check a logged-out session and a non-pilot
account, then verify a new Turn's bundle and an isolated import. Check the
existing per-thread search limit and ensure that completed operations no
longer reserve capacity. These counts are operational only.
Use the standard signed bundles as the deployment defaults. Independently
build each optional bundle with `--with-reference` and configure the pair
and emitted seven Skill digests together before enabling a scoped canary.
Drain pending executions before changing the current bundle identities.
Never treat an old package as the current protocol.

External discovery requires explicit enablement, a positive per-thread
query limit, a confirmed Core Job and the approved service identity for the
chosen source. Only the Job Worker may request original media bytes or run
external discovery. Registry hits and preview images never authorize generation.

## Isolated checks

Run `PYTHONPATH=src:tests:. python tests/run_reference_checks.py` with the project
Python environment and PostgreSQL and Redis binaries installed. The runner uses
disposable local databases. No live upstream credentials are needed. Set TMPDIR
under the checkout's .data directory. Browser coverage lives in
`tests/browser_reference_catalog.cjs`. Browser fixtures use mocked API responses.
`tests/test_reference_http.py` exercises real signed loopback HTTP, replay
protection, SQL, a local Job Worker, file registration and media preflight.

Do not issue production builds or deploy components until full acceptance.
Check the seven optional Skill digests, both bundle identities and the disabled
control path for all three Harnesses in isolation before the maintenance window.

## Ali rollout inputs

The private configuration directory is `.data/config/reference`. The directory belongs to root with mode 0700. Its files must be root-owned, private regular files without extra links. Use the `SANDBOX_HARNESS_REFERENCE_` prefix in every environment file. Do not put these values into platform.env.

| File | Fields |
|---|---|
| common.env | ENABLED, SWITCH_FILE, OWNERS, PORT, SEARCH_LIMIT, SEARCH_BACKENDS, CODE_DIGEST, CONTENT_DIGEST, SKILL_DIGESTS |
| api.env | API_KEY |
| gateway.env | GATEWAY_KEY |
| job-worker.env | WORKER_KEY |
| service.env | API_KEY, GATEWAY_KEY, WORKER_KEY, OBJECT_ROOT, DATABASE_URL, NONCE_REDIS_URL and optional SOURCE_CONCURRENCY |
| sync.env | OBJECT_ROOT, IMPORT_DATABASE_URL |

Use one line per field. Enclose the JSON map in single quotes. Use independent random service signing keys, each at least 32 characters. The same three values must be bound to the read service. Only this unit receives search credential mounts. The launcher validates role separation before enabling the feature. With a positive search budget, set SEARCH_BACKENDS to web (WEB_KEY), bilibili (BILI_KEY, BILI_SECRET, BILI_SOURCE), or web,bilibili (all four). The deployment check validates the chosen subset and the service only loads that subset. With a zero budget no mounts are needed. Reload all consumers on a backend change. Bilibili station and web-index sources have distinct approval labels. The Douyin web-index source returns public video page citations only. An image_link is an unverified URL and a page is a potential source page.

Provision the dedicated sandbox_harness_ali_reference database on the Vela PostgreSQL instance with the _owner role as owner. The three login roles are sandbox_harness_ali_reference_owner, sandbox_harness_ali_reference_import and sandbox_harness_ali_reference. They have no cluster administration privileges. Revoke public database privileges, grant CONNECT to importer and reader, run migrate as owner and apply deploy/ali/reference_grants.sql as owner. Migration credentials stay outside service environments. Confirm the importer can run receive and the read service cannot insert or create tables. Keep the private object directory separate from platform objects and writable only by the service account. Configure absolute physical paths without symlinks.

Use `python -B deploy/ali/reference_config.py check` as the deployment operator. The startup capacity check includes two read connections and one import connection. The first enablement requires creating new transient units with their EnvironmentFile settings. Restarting existing processes under old unit definitions does not attach new properties. Verify both API instances, both platform and job workers and the active Gateway replicas before enabling a canary owner. The service listens on loopback. The operator flag contains exactly on or off, optionally followed by a newline. Replace it atomically.

## Delivery and withdrawal

The scheduled receiver inspects the private `.data/reference-inbox` directory every minute. Provision that directory for the service account. Transfer a completed, approved export under a temporary name and atomically rename it to `<revision>-<lowercase-archive-sha256>.zip`. Never infer a catalog from process caches. Only named, verified deliveries are considered. New deliveries advance the revision, with a full initial export. A receiver invocation imports at most 32 archives. Retain or archive processed files through the operator workflow. An invalid delivery blocks progression until corrected. The current snapshot remains available on failure.

The operator CLI uses the importer identity. Run `python -m sandbox_harness.services.reference_service.sync receive DIRECTORY` for one bounded pass. Use `python -m sandbox_harness.services.reference_service.sync revoke SOURCE_ID THROUGH_VERSION` for an explicit authorized source withdrawal. Withdrawals are monotone and include derived members. Newer versions require a new verified export. With the flag off, receive skips all work and revoke remains available. Withdrawal cannot remove an already delivered project file.

## Isolated release checks

From the repository root, run `tests/run_reference_release_probe.py --environment MANIFEST` and `tests/run_reference_systemd_probe.py --environment MANIFEST` with the project Python, PYTHONPATH including src, tests and the repository, and bytecode generation disabled. The first uses disposable PostgreSQL, Redis and object data and runs the candidate as the service account. The second uses temporary systemd units with synthetic credentials. Neither selects a production service. Keep the real release and frozen bundle checks separate.

Confirmed Bilibili analysis windows read the selected CID using the resolved video page as the source. The service pins the approved CDN address and validates byte ranges, size and source validators. The isolated PyAV reader requests numbered blocks and sees only the temporary MP4 or DASH video file. FFmpeg renders a silent preview, and ffprobe validates its duration. This requires the declared PyAV dependency in the service environment. No source URL is issued to the sandbox.

For a confirmed Douyin lookup, the service checks public mobile share metadata for a bounded pool of distinct cited video IDs before ranking. A cited Douyin topic page may contribute descriptions only from links to individual videos. The service checks up to three topic pages first. If all three can be read and none match, it can inspect up to three further citations within the same seven-second deadline. No topic heading substitutes for a work description. Only canonical video URLs are returned. Both fixed metadata endpoints receive the ID only. It uses no credentials, redirects or media requests. The first topic in the query anchors matches, and multi-term searches need evidence for at least one additional term before ranking. One paid discovery, its query reservation and the original RPC deadline cover the operation. An empty list means no eligible citations or no relevant verified descriptions. Failure to verify any submitted candidate is reported as an incomplete lookup.

## Revision-pinned catalog deliveries

The private operator command below packages a complete set of authorized downloads without requiring a server-side bulk export. The operator lists every page of the library at one release revision before and after acquisition. Each receipt is a JSON object with integer `revision`, `total`, per-kind `counts` and `items`. Keep only `id`, `kind`, `revision`, `readiness`, `file_count` and `size_bytes` for each item. Download each archive from the item endpoint with its exact revision and name it `<id>.zip`. Never send the login session to a redirected object origin. Keep these directories private and use their physical absolute paths.

```sh
python -m sandbox_harness.services.reference_service.delivery BEFORE AFTER ORIGINALS STAGING
```

The command seals a `vela.library-catalog/v1` delivery. Its item versions are public item release revisions. The service will not mix these with the internal versions used by `updream.material-export/v1` in a single schema. Run the explicit migration before switching to this release. Supply `--previous RECEIPT` with the prior complete receipt and its confirmed active `snapshot_id` for a changed release. Only changed archives are needed when no ID disappeared. Supply all files if any item disappeared. The receiver checks the base snapshot while holding the activation lock. Atomically deliver the resulting file to the existing private inbox after approval. The receiver watches the inbox, not the upstream user's account.

Character views and speech references absent from a package require a pinned digest and a permitted HTTPS origin. Only the import process may retrieve them. It verifies bytes, format, dimensions or audio properties and stores each original in the private object store. Existing objects are reverified. A mismatch aborts the candidate. Public details contain only scoped member identifiers and user-facing labels. Supported shared descriptors without bytes remain descriptive entries. Template placeholders are labeled and team members resolve against the active snapshot.

### Name index

Search keeps NFKC and case-folded originals, and adds a compact form of names
and aliases with separators. For existing catalogs run
`python -m sandbox_harness.services.reference_service.sync index-names` once
with the import role and the switch enabled. This additive, idempotent operation
uses the publication lock and derives terms from active full names and aliases.
New versions add these terms during staging. The reader never writes terms.
Pre-change cursors are invalid after the ranking change. Restart pagination on
a stale cursor. Rolling back the reader leaves the derived terms in place.
