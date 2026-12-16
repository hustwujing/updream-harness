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

Pre-release evidence: 31 catalog/model-health tests, 67 frontend unit tests,
production frontend build, model-health browser case, full frontend-recovery
browser case and the new automatic-clear browser case at 1280/390 CSS pixels
passed. Browser API responses are fixtures; they are not real Provider or PG
execution evidence. The broader Python suite is still running at the time of
this source commit. Deployment follows only after checks pass and this source
has been committed and pushed.

Operational verification at 14:40 CST confirmed all five GPT consumers loaded
the user-selected key and endpoint, comparing only booleans. At 14:44 both live
API catalogs reported GPT 6 available without an authorization blocking reason.
This config reload preceded these source changes; it does not prove the new
browser behavior is deployed.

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
