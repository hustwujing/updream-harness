# Ali live watch, 2026-12-16

The user authorized continuous production observation, immediate repairs,
tests, Git publication and deployment while accepted executions remain active.
Uncertain or architectural changes are recorded instead of guessed.

## Workspace dispatcher saturation

Commit `06507cf` prevents a full persistent-workspace dispatcher from claiming
with `limit=0`, and isolates transient claim errors from the independent
sandbox allocation TaskGroup. A regression covers a failed first claim followed
by sustained full concurrency. Workspace/store/allocation tests: 26 passed.

AllocationWorker release `843d8f89` was selected and SIGKILLed into recovery.
Real Ali QW01 completed after leaving the queue in 41ms; its Thread was cleaned.
No further dispatcher crashes were observed during the subsequent rollout.
The production Turn that timed out during the original incident separately
reported an unknown Provider create outcome; this does not prove the dispatcher
crash caused that Provider outcome. Its unresolved ownership remains retained.

## Accepted media late-result reconciliation

Commit `d7d26a4` fixes accepted media executions that became permanently stale
after the normal poll window. Persisted leases schedule same-ID observation at
`MEDIA_RECONCILIATION_INTERVAL_SECONDS` (default 3600; 0 disables automatic late
reconciliation). Unknown submissions without an ID are never resubmitted.
Late success uses the ordinary download, validation and immutable output commit.
An already continued direct batch uses a result-revision continuation identity,
and execution-graph relationships recognize these late continuations.

The same release registers the missing `updream.domain_receipt.rows` metric.
Previously its validation failure interrupted the four-authority receipt-retention
loop after Accounts. Real post-release telemetry confirms the loop completes.

Verification: full Python gate 1986 passed, 29 skipped; focused media/config
gate 147 passed; supplemental late-output/graph gate 118 passed; frontend
production build passed. The final full gate used an isolated temporary root
and removed production settings from its environment. Earlier diagnostic runs
with shared temporary directories or inherited production settings were rejected
as release evidence and their failures were separately reproduced or eliminated.

API release `f75fd76a`, PlatformWorker `285d3779`, and MediaWorker `8b43a118`
were selected and restarted with SIGKILL while media executions were active.
Both API instances and workers loaded interval 3600. Existing active Provider
IDs survived, with Worker claim generations increasing normally.

Two historical UNKNOWN Jobs automatically reached SUCCEEDED without a new
Provider submission: `d965708800bd4f168eb6ce31ffb8be93` collected 88,852,473
bytes and `e5ecba8da8c3424bb1bd0a919322d5e3` collected 119,826,011 bytes.
Both outputs have Core ProjectFile bindings. Their two result-revision
continuations completed and the Agent treated the old results as backup media,
citing the existing final delivery rather than regenerating it.

Detailed ongoing observations and per-change records remain under
`.data/monitoring/20261216/ledger.md` and `snapshots.jsonl`. This report records
the verified repairs above; it does not claim the continuous watch has stopped.

## Credential rotation and browser recovery

Model health snapshots now bind each model to a private route/credential
context. A changed key or endpoint invalidates inherited authorization failures
and probe backoff, becomes unknown and waits for native observations. Public
catalog responses contain neither the context tag nor credentials. The
`origin/claude-opus-5-5` choice is hidden from the public catalog, including after
rediscovery; ordinary Claude choices and already accepted execution identities
are preserved.

Connection and model-directory warnings require 30 seconds of continuous
failure. Visibility-aware automatic retries use one request at a time with
jittered 2–30 second exponential backoff. Success clears the warning immediately,
including for an idle Thread whose durable revision has not changed. Existing
data, confirmation cards, uploads and model selection remain intact. Failed
workspace polling hands recovery to the same bounded retry loop.

Source revision `1683d744c03ef67a5b6df7342ee071040d0fccef` was committed and
pushed before publication. Pre-release evidence: 31 catalog/model-health tests, 67 frontend unit tests,
production frontend build, model-health browser case, full frontend-recovery
browser case and the new automatic-clear browser case at 1280/390 CSS pixels
passed. Browser API responses are fixtures; they are not real Provider or PG
execution evidence. The broader Python run finished with 1995 passed, 30
skipped and 9 path-boundary failures because its invocation used `/data3`
instead of the prescribed `/data` checkout path. Rerunning the entire affected
boundary file from `/data` passed all 14 checks, including all 9 failures;
no product code was changed to bypass those assertions.

Operational verification at 14:40 CST confirmed all five GPT consumers loaded
the user-selected key and endpoint, comparing only booleans. At 14:44 both live
API catalogs reported GPT 6 available without an authorization blocking reason.
This config reload preceded these source changes; it does not prove the new
browser behavior is deployed.

At 14:50:58 CST API 0/1, PlatformWorker, JobWorker and Gateway were SIGKILLed
after selecting their immutable releases. All five recovered automatically.
Selected releases: API `fba98ef14f83`, PlatformWorker `badbc5b99668`,
JobWorker `8f5dcc54c065`, Gateway `6f057d3addcc`. Both API health checks returned
OK and web digest
`9565a744a6a82174dff8bbd69bc055ab40b07d73f1e18a4f388db0ac027adc65`.
Both catalogs hid the original Claude choice; GPT initially became unknown
without inheriting an authorization error, then native observation restored
available. There were no active user Turns at this restart, so it is service
restart evidence rather than an accepted-execution takeover test.

The same 1280/390 automatic-clear browser cases passed against the actual
published static distribution (API responses still fixtures). Separately, a
real GPT 6/Ali Sandbox artifact smoke passed in 49.777 seconds: Thread
`5a43350b40b2416fb48864a4fcf0a6c4`, Turn
`e18514da853a4807b9b33f1c083a7ed6`, two completed tools, completed Turn and
downloaded `model-smoke.json` matching the requested JSON exactly. This is
real model, sandbox and artifact evidence for the deployed source revision.

## Subsequent user execution and unknown allocation cleanup

The next observed user Turn `f858d2f66982414bb624ee5142315e2b` on Thread
`e59bfc0f880e4d65805cc2b687034bf2` started at 15:05:34 CST and completed at
15:09:26. Dispatch took about 37 ms, sandbox acquisition 1.105 seconds and
Runtime configuration 2.913 seconds. All nine tools completed, with no new
Media Provider submission. Delivery Artifact
`ae6e3ae7effc4bdd87b8581a0c933904` was read completely from object storage:
156,597,735 bytes and SHA-256 matched PostgreSQL. Unprivileged ffprobe read its
1920x978 H.264 video and AAC audio tracks, duration 125.802667 seconds. This
verifies structure, readability and integrity, not creative quality. The
temporary verification copy was removed.

A separate allocation begun during the earlier 14:07 maintenance window had
been cancelled before its create receipt was known. Thread
`f3d2a9c04dbb41f995e373a3c131d2ce` ended with `sandbox_allocation_timeout` at
14:09:36 without Harness execution. Cleanup retained its unknown ownership,
observed at roughly 60-second intervals and never recreated it. Its absence
bound used the later of ownership creation and Turn terminalization, plus the
frozen 3600-second maximum lifetime and 300-second safety window. Provider
absence was confirmed at 15:15:31, followed by capacity release in the same
second. All 96 recorded ownerships were then RELEASED, including the subsequent
successful user execution. Moving Primary creation outside the PlatformWorker
lifecycle remains a recorded architecture consideration; this watch did not
change that contract or replay the failed Turn.

## Background API provider failure boundary

At 15:39:44 a browser `GET /api/turns/{turn_id}/background-jobs` encountered
`SandboxProviderUnavailable` in the provider lookup. The exception escaped the
API handler, producing a generic failure and Uvicorn diagnostic. The user
execution continued normally: Child Job `6da12b7e916a4b65bfa58c82bd0e1e15`
succeeded at 15:39:08, its group continued in under one second, and continuation
Turn `74e2412351ed48e9a17e67559644eb6a` completed without tool failures.

List/cancel/stop now share a bounded error boundary. Retryable provider errors
return 503, their stable code and `Retry-After: 1`; Runtime HTTP failures return
502 with `background_runtime_unavailable`. Nonretryable provider errors retain
their stable code. No SDK text is exposed and a failed read never becomes an
authoritative empty list. The existing browser recovery retains the previous
data and retries. Owner checks still precede any provider access.

Pre-release validation: 111 API/Broker/public-error tests and 67 frontend tests
passed, and the current production frontend build passed. Fault tests use fake
provider/Runtime errors. Source commit `5748b50` was pushed and remote-verified
before the 15:46:53 dual-API SIGKILL/restart. Both processes report API release
`f525c6a89718` and health OK, web digest
`a3187b3618001eef5c7176697ad0374de53bec3ba7a546f67db2fff529613764`.
Real catalog case `PV01` then passed in 59.325 seconds: service startup,
owner-scoped list, port grant, preview HTTP 200, user confirmation, exactly one
stopped receipt, completed Turn and cleanup. Thread
`574277013ac74c29add60319d7d6c095`, Turn
`cebc912bc6f44d8bad529c47f478256b`. Its Runtime Code Bundle receipt remained
`723e22b03e611c1caa69059dc682020cda4e4b41b80ec3b3c5d9a96999a504da`.
This is a real Ali/native-model success-path test; provider failures were
covered by fault tests, not injected into a user's live execution. The monitor
also now checks Child tool failures using the existing activity records,
without writing product state.

## Video model selection for an editing batch

Thread `e12740ebab2f4240a055926c2995883b` exposed a hidden model selector.
Its four pending video-edit drafts referenced clips of 30.36–33.32 seconds.
The browser considered only HappyWan/PixVerse, removed PixVerse because it
lacks `edit_video`, then hid the entire control when fewer than two choices
remained. Seedance was omitted by that frontend allowlist; its reference limit
is 15 seconds, so it also cannot accept these particular clips unchanged.

The control now shows all catalog models and explains incompatible modes and
reference duration limits. Seedance's numeric per-video/total limit is
published from its existing validator constant. The browser requests the shared
catalog once for the four cards; it adds no background database polling.
Compatible choices use the catalog parameter schema, retain the original
references and save before confirmation becomes available. A failed save keeps
the previous committed model, and selecting a model never starts generation.

Pre-release evidence: 170 media/Provider/API tests, 79 affected consumer/module
tests, 69 frontend tests and the production build passed. Browser fixtures
matching the current four-card editing shape passed at 1280 and 390 CSS pixels,
including visible explanations, a compatible short-video switch, confirmation
blocking, failed-save retention, one catalog request and zero generation
submissions. Screenshots were inspected for phone layout; these browser tests
use fake APIs and do not claim new real Provider generation. The user's four
drafts were independently confirmed at 16:29 and were already accepted before
this UI rollout; their frozen execution continues unchanged.

Source `b94f4d5` was pushed and remote-verified before the 16:35:36 dual-API
restart. Both API processes report release `de828be63950`, health OK and web
digest `462b134884ca778e39c3af1db5bd6599db3544c37052e34130576bc5d85cf3f2`.
Both live catalogs publish Seedance's 15-second numeric limits. The same
desktop/phone browser tests then passed against the published static assets
(API responses still fixtures). No generation was issued by these tests;
the seven already accepted real media tasks remained in provider polling.

The user's four HappyWan edit tasks subsequently all succeeded without new
submission. Their output sizes were 99,266,544; 91,686,644; 115,970,605; and
115,023,136 bytes. The last result committed at 17:43:47 CST and immediately
created continuation Turn `2eff85bf1f434284a5754a93db8b05a9`. It completed at
17:48:59 with all sixteen tools completed. Final Artifact
`f9722937a542410eb0cd5eb41518fe1c` was read completely from object storage:
143,576,017 bytes and SHA-256 matched Core. Unprivileged ffprobe read H.264
1920x978 video lasting 125.8 seconds and AAC audio lasting 125.802667 seconds;
the temporary verification copy was removed. This verifies file integrity and
structure, not creative correctness. Its sandbox ownership was released after
completion. The other observed three-item batch still had two upstream tasks
running at 17:51, so this does not claim the entire watch workload completed.

Those last two tasks committed successfully at 17:58:46, producing
212,330,232-byte and 237,425,277-byte videos. The three-item batch immediately
created continuation `9a89d55c8b9c4d9e8520025f3f1ffef3` on Thread
`e59bfc0f880e4d65805cc2b687034bf2`, which completed at 18:02:52 with seven
successful tools. Artifact `1014babfbb794321a65e3f2175a35262` was read completely
from storage: 223,913,197 bytes and SHA-256 matched PostgreSQL; ffprobe read
1920x978 H.264 video lasting 125.8 seconds and AAC audio lasting 125.802667
seconds. Its temporary verification copy was removed. All seven observed real
generations thus succeeded, both batches continued and produced structurally
valid final videos. This does not end the continuous watch or assert a visual
creative review.

## Provider policy refusal detail

Commit `3244d2a` preserves HappyWan's terminal HTTP-200 task refusal
`IPInfringementSuspect` as `provider_content_policy_rejected`. The Provider's
JSON-wrapped reason is extracted and passed through the existing bounded public
error envelope, so API, graph and Agent do not receive an unexplained generic
processing failure. Deterministic refusal never triggers automatic generation.
Focused Provider/Worker/graph tests: 115 passed; public-error projection: 9 passed.

MediaWorker release `09319a4c` recovered after SIGKILL with the original two
in-flight Provider IDs. Four already failed Jobs in Thread
`a142c4249e9e4228b04060d38caffe9e` were checked against their exact Provider
IDs. A state/generation/Provider-ID-checked transaction corrected only their
error category and sanitized reason. Their FAILED status and conversation
history were preserved; no generation request or continuation was replayed.

## Completed media waiting for its original model

At 13:19 all three Jobs in Thread `e59bfc0f880e4d65805cc2b687034bf2`
succeeded and received Core ProjectFile identities. The selected `gpt-6` route
was unavailable, so automatic continuation could not be submitted. A same-route
minimal diagnostic returned 429 (group RPM limit), then 503 (server overloaded).
Configured and running-process credentials matched; no credential, model or
health-policy override was performed.

Commit `ab39338` introduces a typed unavailable-model refusal and prechecks the
same Thread model before continuation submission. The durable batch remains
pending with `model_unavailable` and a 15-300 second retry based on the existing
model-refresh cadence. It retains the original continuation identity and never
regenerates the completed media. Focused tests: 75 passed; durable retry timing
passed; full Python gate: 2000 passed, 30 skipped; frontend build passed.

PlatformWorker release `d1158e45` recovered after SIGKILL at 13:42. The real
batch was retained as sealed with `model_unavailable` and a next due time exactly
300 seconds later. Upstream recovery remains an external dependency; this repair
does not claim the user's final assembly has completed.
