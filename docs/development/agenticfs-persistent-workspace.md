# AgenticFS Persistent Workspace

## Status And Scope

**Status: implemented and enabled in the isolated Ali deployment.** AgenticFS
is optional per-user persistent workspace acceleration. PostgreSQL and CAS
remain authoritative; a Sandbox provider without this capability continues on
the same CAS protocol.

Read this document when changing persistent workspace provisioning, Sandbox
mounts, checkpoint acceleration, per-user storage quotas, AgenticFS garbage
collection or provider-specific storage lifecycle. Also read
[State and data contracts](state-and-data-contracts.md),
[Recovery and observability](recovery-and-observability.md),
[Adding a Sandbox Provider](add-sandbox-provider.md),
[Database migration](database-migration.md) and
[Testing and real cases](testing-and-real-cases.md).

The current committed authority remains PostgreSQL plus BOSS/CAS checkpoint,
Artifact and Project File objects. AgenticFS is an optional acceleration layer;
its absence, delayed provisioning, full quota or provider outage must not make a
Turn incorrect or prevent the CAS path from running.

## Verified Prerequisites

The following facts were observed read-only or through isolated canaries on
2026-12-01. They are deployment inputs, not source-code defaults:

| Resource | Observed value |
| --- | --- |
| AgenticFS | `03210bn3qsr9c4ih9zs`, `Running`, `Agentic`, NFS, Shanghai |
| Agent Sandbox Team | `3464a337-0bd0-4874-846d-0bc3ef00859c` |
| Template VPC | `vpc-uf6vyypwp2gwxeyz9zg8q` |
| Template vSwitch | `vsw-uf61eit3xy63ge7rzpmdn`, Shanghai zone G |
| Template security group | `sg-uf68z63kpqcjike1dx9f` |
| Execution role | `acs:ram::1364542976939899:role/agenticfs` |
| Runtime UID/GID | `10002/10002` |
| Template storage clients | enabled on the selected second-generation templates |

Canaries proved create, observe and reverse deletion for AgenticSpace, Access
Point and Agent Sandbox Volume. Access Point activation took approximately
60-75 seconds. Real Ali Sandboxes mounted `/mnt/updream` with UID/GID
`10002/10002`; read/write, keep-memory pause/resume, cross-Sandbox reuse,
maintenance cleanup and quota expansion all passed. The development OpenAPI
principal still cannot inspect the execution Role with `ram:GetRole`; the mount
test is therefore the effective permission proof.

Official behavior and parameter constraints are documented in
[AgenticFS](https://help.aliyun.com/zh/nas/product-overview/agenticfs-overview),
[AgenticSpace management](https://help.aliyun.com/en/nas/user-guide/manage-agenticspace),
[CreateAccessPoint](https://www.alibabacloud.com/help/en/nas/developer-reference/api-nas-2017-06-26-createaccesspoint),
[AgenticFS Volume](https://help.aliyun.com/zh/agent-sandbox/create-an-agenticfs-volume)
and [Sandbox mounting](https://help.aliyun.com/zh/functioncompute/mount-agenticfs-volume).

## Goals

- Allocate one isolated AgenticSpace and Access Point per authenticated owner.
- Hide the 60-75 second control-plane provisioning delay from user Turns.
- Mount a ready user Volume at one stable Sandbox path.
- Preserve OpenSandbox and any future provider through a capability-based CAS
  fallback, without provider branches in Broker or JobWorker.
- Reconcile unknown provider outcomes by stable identity before another create.
- Bound user capacity and file count with configurable expansion and GC policy.
- Delete only data proven unreferenced and durably recoverable.
- Reuse AllocationWorker; do not add another deployable service.

## Non-Goals

- AgenticFS is not the sole checkpoint, Artifact or Project File authority.
- The Host does not mount every user's filesystem.
- Native Harnesses and LLMs never decide what user data to delete.
- Child, Reviewer and business Operation Sandboxes never mount the user's
  persistent workspace; their frozen Artifact/Project File grants remain the
  only input boundary.
- A running Sandbox is not switched from CAS to AgenticFS mid-execution.
- Anonymous browser identities do not receive persistent cloud storage by
  default.
- NAS last-access lifecycle policies are not a substitute for reference-aware
  GC. Cold-tier migration does not free an AgenticSpace quota.

## Resource And Trust Model

```text
one configured AgenticFS
  -> one AgenticSpace per authenticated owner
      -> one AgenticSpace-scoped Access Point
          -> one Agent Sandbox Volume in the selected Team
              -> /mnt/updream in each new Sandbox for that owner
```

The AgenticSpace and Access Point are the user isolation boundary. Resource
names use an opaque digest of `owner_id`; usernames, Thread titles and prompts
must never enter cloud resource names, tags or logs. Multiple Threads owned by
the same user use separate subdirectories under the same AgenticSpace. A future
strict same-owner Thread-isolation mode requires separate Access Points; a
directory name alone is not a new credential boundary.

The execution role must trust Function Compute and permit only the required
NAS client actions. Sandboxes receive neither Alibaba Cloud AccessKeys nor
Agent Sandbox API keys. Volume creation and mount credentials remain in the
Host/provider control plane.

## Durable Core Model

Core owns the operational projection because AllocationWorker has only Core
database authority and Sandbox creation consumes the binding. Accounts remains
the identity authority. Registration emits a durable `workspace.ensure`
handoff; it does not open a Core transaction from an Accounts transaction.

Implemented table `persistent_workspace_bindings`:

| Field group | Required values |
| --- | --- |
| identity | deterministic ID, `owner_id`, provider, storage authority ID |
| policy | policy digest, configured mount path, quota and GC policy revision |
| state | state, generation, retry eligibility, stable error code |
| AgenticSpace | path, ID, observed status |
| Access Point | ID, domain, observed status |
| Volume | ID, name, Team, observed status |
| quota | configured bytes/files, last observed usage, observation time |
| claims | claim owner, generation, expiry, next attempt, attempt count |
| lifecycle | created, ready, degraded, deleting and deleted timestamps |

Implemented table `persistent_workspace_operations` records immutable operations
for `provision`, `expand`, `gc` and `delete`. Operation identity includes the
binding ID, binding generation, operation kind and policy digest. It persists
the phase before each provider RPC, the exact external identity after a known
acceptance, independent reconciliation scheduling and a bounded public error
code. Raw SDK exceptions and credentials are not persisted.

Only one current binding may exist for `(owner_id, provider,
storage_authority_id)`. Generation fences every Worker write. Schema creation
and upgrades follow the explicit migration rules; repository startup must not
silently add these tables.

## Provisioning Triggers

Three configurable triggers converge on the same idempotent `ensure` method:

1. **Registration:** after an authenticated principal commits, Accounts emits a
   durable handoff to Core.
2. **Sandbox demand:** authenticated Primary Turn admission, Primary restore
   and Primary takeover ensure a binding before Sandbox allocation. This covers
   old users.
3. **Backfill:** an optional bounded operator job ensures existing authenticated
   users. It is disabled by default.

Thread list, history, health and other read-only browser traffic never trigger
cloud provisioning. Anonymous owners remain on CAS unless a future product
policy explicitly opts them in.

The access trigger performs only a short Core transaction:

```text
READY       -> freeze binding generation into a new Sandbox request
absent      -> insert one PROVISIONING intent, notify AllocationWorker, use CAS
PROVISIONING-> use CAS; do not create or wait
retry due   -> atomically make the same intent eligible, use CAS
disabled    -> use CAS
```

The Turn that first triggers provisioning never waits for AgenticFS. A binding
that becomes ready affects only a subsequently created Sandbox. Existing or
retained Sandboxes are not append-mounted in the first release.

## Provisioning State Machine

```text
UNPROVISIONED
  -> CREATING_SPACE
  -> WAITING_SPACE
  -> CREATING_ACCESS_POINT
  -> WAITING_ACCESS_POINT_ACTIVE
  -> CREATING_VOLUME
  -> WAITING_VOLUME_AVAILABLE
  -> READY

any nonterminal phase
  -> RETRY_WAIT
  -> same reconciliation phase

READY -> DEGRADED_QUOTA | DEGRADED_PROVIDER
READY | DEGRADED_* -> DELETING_VOLUME -> DELETING_ACCESS_POINT
                    -> DELETING_SPACE -> DELETED
```

AllocationWorker owns provider RPCs and reconciliation. A create timeout is an
unknown outcome. It queries the exact AgenticSpace path, Access Point identity
or Team/Volume name before retrying. Empty inventory after one observation does
not prove absence. Definite validation or authorization rejection may fail the
operation without inventing an external identity.

Operations are single-flight per binding in creation order. When deletion is
requested, an older provision, expand or GC operation is durably superseded
before the delete operation can run. Provider completion rechecks binding
generation and state in the same transaction; it cannot change a DELETING or
DELETED binding back to READY. Opaque external state already checkpointed by
the older operation remains available to the following delete operation.

The provider-neutral adapter contract exposes `advance`, `expand`, `gc` and
`delete`. Each operation persists its provider phase and opaque external state
before another side effect. Ali maps the contract to NAS AgenticSpace, Access
Point and Agent Sandbox Volume operations. The generic policy selects supported
Sandbox providers through `sandbox_providers`; an unlisted provider receives no
mount and continues on CAS without constructing the storage adapter.

## Sandbox Mount Contract

`SandboxCreateRequest` has an optional frozen workspace binding for Primary
or maintenance profiles, containing only provider, binding ID/generation,
Volume name and mount path. It contains no credential. The encoded request and
request digest include this binding so recovery cannot silently mount another
user's Volume. Child, Reviewer and ordinary Operation requests reject a
workspace binding before provider submission.

Ali maps the frozen binding to:

```python
volume_mounts = {"/mnt/updream": volume_name}
metadata["fc.sandbox.network.vpc"] = configured_vpc_json
metadata["fc.sandbox.auth.role"] = configured_role_arn
```

The configured VPC, vSwitch and security group must match the selected
template's `runtimeConfig.vpcConfig`. Deployment validation queries every
selected Ali template and rejects a mismatch before any Volume-backed Sandbox
create. Host-machine VPC identity is not a substitute for template identity;
an isolated canary proved that overriding the template onto another VPC can
select a nonexistent provider micro-sandbox function.

Provider inventory and `SandboxHandle` recovery retain the binding identity in
PostgreSQL. Mutable provider metadata is not required. A mount rejection is a
pre-execution infrastructure failure: release the Sandbox, mark the binding
degraded and continue through CAS on a replacement Sandbox. Once Harness
execution starts, storage changes never trigger automatic message replay.

## Workspace And Checkpoint Layout

AgenticFS is mounted beside `/workspace`, never over it. Runtime owns all
copies between the two roots.

```text
/mnt/updream/
  threads/<thread-id>/
    snapshots/<checkpoint-version>/
      project-work/
      harness-state/
      manifest.json
    ACTIVE
  cache/sha256/<digest>
  gc-trash/<operation-id>/
```

Disposable `/workspace/tmp`, input staging, output staging and Runtime journals
never enter AgenticFS. Managed assets and artifacts remain object-backed and
may be cached only by verified digest.

CAS checkpoint publication remains authoritative:

1. Runtime creates and verifies the normal checkpoint.
2. Host persists the content-addressed object and activates
   `checkpoint_versions` under its existing fence.
3. AgenticFS publishes an incremental acceleration generation only after its
   manifest identifies that exact ACTIVE checkpoint version and digest.
4. Restore uses AgenticFS only when the binding generation, Thread, checkpoint
   version, size and digest all match. Any miss or error restores from CAS.

This ordering prevents a partial or stale AgenticFS tree from replacing the
last good Thread pointer. A later design may avoid a full CAS archive upload by
publishing per-file CAS blobs and a manifest, but that is a separate checkpoint
protocol change and is not implied by mounting AgenticFS.

## Quota, Expansion And Dynamic GC

AgenticSpace capacity and file-count limits are both enforced. The initial
quota, growth step, automatic expansion ceiling and usage thresholds are
configuration, not constants.

```text
usage >= gc_start_ratio       -> enqueue ordinary GC
usage >= emergency_ratio      -> stop optional cache writes, enqueue urgent GC
ENOSPC / file quota exceeded  -> mark DEGRADED_QUOTA, use CAS immediately
GC insufficient              -> resize if policy permits
resize unavailable/failed    -> remain on CAS without failing the Turn
```

PlatformWorker's fenced leader computes deletion candidates from Core
checkpoint, Thread and object references. AllocationWorker executes the
persisted GC operation. If no user Sandbox is attached, it creates a bounded
maintenance Sandbox with the exact user Volume, no Harness/model credentials
and no public network. Runtime receives a signed deletion manifest and deletes
only exact path/size/digest/generation matches.

Deletion order is:

1. expired staging and interrupted transfers;
2. unreferenced cache bytes already verified in CAS;
3. SUPERSEDED acceleration generations beyond configured retention;
4. directories belonging to durably deleted Threads;
5. acceleration copies older than the configured grace period and verified in
   CAS.

ACTIVE checkpoints, active/recovering Threads, editable files without a CAS
receipt and the only known copy of data are never GC candidates. GC first moves
files atomically into `gc-trash/<operation-id>`, commits its receipt, then
deletes them asynchronously. A stale lease cannot delete through a newer
generation. If cleanup and resize cannot recover capacity, CAS remains the
serving path.

## Configuration Contract

The policy lives in a validated YAML file selected by
`SANDBOX_HARNESS_PERSISTENT_WORKSPACE_POLICY_PATH`. Secrets remain in existing
host credential settings. Every binding freezes the canonical policy digest.

```yaml
schema_version: 1
enabled: true
provider: aliyun-agenticfs
fallback: cas
provision_for: authenticated_users
mount_dir: /mnt/updream

provisioning:
  registration_trigger: true
  sandbox_access_trigger: true
  background_backfill_enabled: false
  concurrency: 2
  retry_attempts: 10
  retry_initial_seconds: 30
  retry_backoff_multiplier: 2
  retry_max_seconds: 3600

authority_id: 03210bn3qsr9c4ih9zs
sandbox_providers: [aliyun]

provider_options:
  team_id: 3464a337-0bd0-4874-846d-0bc3ef00859c
  region: cn-shanghai
  azone: cn-shanghai-f
  vpc_id: vpc-uf6vyypwp2gwxeyz9zg8q
  vswitch_id: vsw-uf61eit3xy63ge7rzpmdn
  security_group_id: sg-uf68z63kpqcjike1dx9f
  role_arn: acs:ram::1364542976939899:role/agenticfs
  uid: 10002
  gid: 10002
  resource_prefix: updream-user
  maintenance_template_id: zu5vy269mmlpga8vro7b
  nas_endpoint: nas.cn-shanghai.aliyuncs.com
  sandbox_endpoint: sandbox.cn-shanghai.aliyuncs.com

quota:
  initial_bytes: 10737418240
  initial_files: 100000
  auto_expand: true
  expand_ratio: 1.5
  expand_min_bytes: 10737418240
  maximum_bytes: 107374182400

gc:
  interval_seconds: 3600
  start_ratio: 0.80
  emergency_ratio: 0.95
  staging_ttl_seconds: 3600
  superseded_generations: 2
  acceleration_grace_seconds: 604800
  delete_batch_size: 1000
  concurrency: 2

maintenance:
  sandbox_timeout_seconds: 600
  concurrency: 2
```

Validation rejects overlapping thresholds, an expansion ceiling below the
initial quota, unsafe mount paths, missing Ali identities, retry intervals that
can hot-loop, or a policy enabling persistent storage without CAS fallback.
Deployment environment examples contain placeholders rather than these
deployment-specific values.

## Errors And Observability

Program decisions use stable internal codes:

```text
persistent_workspace_provisioning
persistent_workspace_unavailable
persistent_workspace_mount_failed
persistent_workspace_quota_exceeded
persistent_workspace_reconciliation_pending
persistent_workspace_cleanup_pending
```

Provisioning and GC failures are infrastructure state, not Harness failures.
When CAS succeeds, the user sees at most a bounded warning that acceleration is
unavailable and execution continues on standard storage. Raw endpoints, role
details, SDK messages and resource URLs remain internal.

Required metrics include binding counts by state, provisioning phase latency,
unknown outcome count, mount latency/success, used and quota bytes/files, GC
candidate/deleted bytes, resize outcomes, ENOSPC, CAS fallback and maintenance
Sandbox duration. Logs contain only binding ID, operation ID, stable phase,
attempt, provider and bounded error code.

## Deletion And Rollback

Account deletion or configured inactivity retention starts one fenced reverse
lifecycle:

```text
block new mounts
  -> confirm no active Sandbox owns the binding
  -> verify required data in CAS
  -> delete Agent Sandbox Volume
  -> delete Access Point and confirm absence
  -> delete AgenticSpace and confirm absence
  -> mark binding DELETED
```

An unresolved dependency retains its external identity, quota and retry state.
It never releases a binding for reuse. Disabling the feature stops new
provisioning and mounting but does not immediately delete existing user data.
Rollback selects CAS, drains mounted Sandboxes normally, then runs explicit
retention-aware cleanup.

## Implemented Rollout

Policy parsing, the explicit Core migration, provider-neutral lifecycle,
registration/demand triggers, real mount, GC, expansion and CAS fallback are
implemented. The isolated Ali deployment enables registration and demand
triggers. Bounded background backfill remains disabled; enabling it is an
operator rollout decision rather than a prerequisite for old users, because
their first Primary access already creates the idempotent intent.

## Real Cases

The following cases are frozen in `tests/real_cases/cases.json`. Together with
the prior 213 cases, they form the 225-case catalog. The runner is
`tests/run_real_agenticfs_workspace.py`; each case emits an independent report.

| ID | Contract |
| --- | --- |
| AFS01 | AgenticSpace, Access Point and Volume provision to READY and clean deletion |
| AFS02 | real mount, UID/GID, read/write and exact Volume identity |
| AFS03 | pause/resume restores the same mount and bytes |
| AFS04 | second Sandbox reads the first Sandbox's committed bytes |
| AFS05 | old authenticated user access creates one async intent while the Turn uses CAS |
| AFS06 | concurrent registration/access triggers create one binding and one external resource set |
| AFS07 | lost create response reconciles the original Space/AP/Volume without duplicate create |
| AFS08 | quota exhaustion performs bounded GC then CAS fallback without failing the Turn |
| AFS09 | GC deletes obsolete acceleration data and preserves ACTIVE/editable bytes |
| AFS10 | configured quota expansion is fenced, idempotent and bounded by the maximum |
| AFS11 | OpenSandbox and disabled policy use CAS with no Ali resource call |
| AFS12 | account deletion drains mounts and deletes Volume, AP and Space in reverse order |

Affected existing gates include sandbox provider contracts, allocation
dispatcher recovery, Pool reuse, checkpoint versions, PF01-PF05, CV01-CV05,
P18/P30/P31, RC allocation/capacity cases and real Ali provider lifecycle.
Unrelated Provider/media cases retain their prior evidence unless a shared
contract changes.

## Completion Criteria

- The real mount canary passes with complete resource cleanup.
- Provider-neutral common code contains no Ali, AgenticFS or case-specific
  state-machine branch.
- All policy fields above are validated and configurable.
- Registration and legacy-user access triggers are idempotent and nonblocking.
- Worker replacement at every external RPC boundary creates no duplicate cloud
  resource.
- Quota exhaustion, GC, resize and CAS fallback have deterministic fault tests.
- No Sandbox receives a long-lived cloud, database, Redis or object credential.
- Focused unit/PostgreSQL tests, real cases, affected historical cases,
  full Python/frontend/module gates and deployment recovery all pass before the
  document status changes to implemented.

The binding lock is also required at provider checkpoints, failure and deferral.
When deletion wins during an older RPC, preserve the opaque receipt needed
by cleanup, complete the older operation as superseded and stop before the next
provider call. A failed delete must retain the deleting state. Exercise both
the transaction and service races in test_persistent_workspace_store.py and
test_persistent_workspace_service.py.
