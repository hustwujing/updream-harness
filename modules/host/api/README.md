# API

Browser-facing FastAPI request plane. It owns identity middleware, Thread/Turn
request APIs, inspector proxy routes, SSE, uploads, public projections and web assets.
It does not run Turn execution, recovery or singleton supervisors.

The signed internal task API maps each `(appid, extern_user_id)` to one Core
owner. Its browser task page uses the same task projection through the current
Session and remains separate from chat Threads and SSE.

- Entry: `sandbox_harness.services.api.main:run`
- Databases: accounts, core, media and sites through `ApiRepositories`
- Runtime state: `.data`; immutable code/resources: selected service release
- Verification: API/auth/inspector tests, browser tests, request-only health and EVO01

Cross-domain writes must use `CrossDomainCommands` or the lifecycle coordinator.
Transcript SSE combines durable PostgreSQL batches with owner-checked, bounded
Redis live deltas. Browser overlays deduplicate by Runtime execution and sequence.
Execution Graph snapshots additionally overlay request-matched character totals
from the isolated `model-turn` and `model-job` Redis streams; PostgreSQL remains
the durable five-second model-progress baseline.
