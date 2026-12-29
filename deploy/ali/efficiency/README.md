# Ali efficiency checks

Run `bash deploy/ali/efficiency/install.sh` from the Ali checkout after committing and validating the reports. The two timers use the existing service account and a read-only Core connection with a one-second lock timeout. Disable both with `systemctl disable --now sandbox-harness-parallel-ali-efficiency@{0,1}.timer`. For rollback reinstall the previous reviewed revision.

Inspect aggregate alerts and daily snapshots in `journalctl -u sandbox-harness-parallel-ali-efficiency@0.service -u sandbox-harness-parallel-ali-efficiency@1.service`. The minute check emits a report only on anomalies. Thresholds are operational starting points. They do not change scheduling, billing or user tasks. It checks 80% consumed budget, 250k tokens per minute, 100k without visible progress in that minute, repeated tool failures, startup exceeding 90 seconds from creation, and a current unaccepted capacity wait on an attempt older than five minutes. A model can legitimately be thinking during a quiet interval.

The daily check at midnight Shanghai time covers the preceding rolling 24 hours. Use `PYTHONPATH=src .venv/bin/python tools/efficiency_watch.py --env-file .data/config/platform.env --days 30` for a retrospective. Verify missing Turn joins against lifecycle retention before attributing a model. Estimated budget units and zero-usage records require investigation before any adjustment. No historical records are modified.

Stage durations use state-event boundaries and group repeated progress by Turn. First public text includes any preceding tool work. Tool timing prefers Runtime receipts and counts event-pair fallback separately. Grouped results cover durable tool completions only. The next successful call of the same operation in the same execution is a recovery proxy. Repeated failure counts use Runtime's bounded identical-failure signal when available. Native calls without registered operations share one bucket. Result bytes measure stored result fields, not exact model context consumption.

## Release verification

Run `bash tests/efficiency_release.sh` against the served UI for the isolated and browser gates. Add `--live` after rollout for real Ali model calls in one temporary guest Thread. The live gate requires Python assertions, runtime telemetry and read access to the service environment. It verifies active bundle selection, a single child correction and saved candidate, native recall across Turns, cancellation and lifecycle cleanup. A first-pass delivery without the correction event does not satisfy the correction gate.

### First response

Use the reported sample counts. Admission measures creation to admission. The following boundaries use the first RUNNING state, first gateway model request, first reported streaming event, and first durable public text. A retry before first output can span multiple requests. The stream-to-text metric excludes browser painting. Tool-before-text covers only Turns with a tool start before the first text and can include later model time. Missing or reversed boundaries contribute no measurement. Percentiles across different stages cannot be added.

### Model requests and admission

The daily report includes the 32 most frequent model and effort combinations for the first non-child request of each retained Turn, including internal continuations. Timing samples use the gateway's recorded first output and response header clocks. Cache percentage weights the recorded cache reads by input tokens with available counters. Later output after an initial failed request is a recovery indicator, not proof of automatic replay.

For admission waits of 30 seconds or longer, compare the preceding Turn's last update to admission with a one-second tolerance. Same-thread overlap takes precedence over other same-owner work. This is historical correlation and cannot prove a scheduling decision. Verify owner concurrency and lease history before tuning capacity.

The first and followup subgroups exclude internal continuations. A followup has an earlier retained Turn in the same Thread, regardless of reporting window. This classification does not assert that a sandbox was reused. Compare cache-read shares and first-output P95 within the same model and effort. Missing counters stay null. Different model routes are not interchangeable observations of a single upstream node.

For first user Turns, the report also groups the first model request by whether another retained request for the same model started within the preceding 30 minutes. The timeline includes child calls and reads an additional 30 minutes before the reporting window. No recent observation may mean missing history. These are arrival intervals, not verified cache expiry or routing affinity. Compare latency and token-weighted cache reads separately.

### Per-Turn investigation

Run `PYTHONPATH=src .venv/bin/python tools/high_usage_audit.py --env-file .data/config/platform.env --days 7 --threshold 1000000 --until 2026-12-28T11:04:00+08:00` to reproduce the cohort window. Omit --until for a rolling report. Cases are re-numbered by total usage. The report omits user text, identifiers, file paths and tool arguments. Usage is windowed, job and tool facts describe retained Turn history. A shared binding is a repeated artifact reference, not a redundant transfer. Job lifetime overlap does not prove parallel CPU use. Input deltas are compared inside one execution only. A fall of over 40% from 10k or more is a review signal, not a confirmed compaction event.

For new events, the live watch counts three consecutive tool errors or three identical commands with the same nonempty output in a rolling observation window. Comparisons use at most twelve recent tools and 120 seconds. No command, fingerprint, or result body is added to telemetry. No tool is skipped, retried or cancelled by the watch. Existing CLI callers retain full receipts. Use --auto for bounded discovery in sandbox-job catalog, sandbox-media catalog, sandbox-job group and sandbox-job job. Select --summary --offset N or remove --auto to retrieve the full receipt.

### Cost coverage

Optional local file `.data/config/model-rates.json` maps each exact model name to nonnegative prices per million tokens in a single currency for `ordinary_input`, `cache_read`, `cache_write`, `output`. The daily report and high_usage_audit read this file when present. For ad hoc estimates provide --rates to model_usage_report or either operations report. Never infer prices, currencies or historical discounts. A missing price or incomplete group leaves the total unpriced. Failed cost is a subset. Compare estimates against Provider billing separately.

The daily report uses retained Gateway telemetry to supplement missing ledger classifications with exact matching Turn, request, input component and total counts. Conflicting receipts are discarded. For a manual report pass `--logs .data/logs` to model_usage_report. These joins never update the authoritative ledger or restore deleted user content.

### Delivery correction

In high_usage_audit, input_snapshots are frozen input records, artifacts counts
non-partial non-input records, and visible_outputs counts distinct artifacts
linked to the Turn's transcript. Missing retained Turns have null counts.
These metrics do not prove download or user acceptance. Earlier reports
including input records in delivery counts should not be used to infer
redundant transfers. Stage percentiles now include output collection,
checkpoint assembly, verification, total workspace save and cleanup.

### Operations patrol

The daily service compares the latest rolling day with the prior day using
retained state and receipt metadata. Look for unclassified failures, completed
Turns exceeding ten minutes, million-token Turns, repeated failure bursts and
changes in first-text P95. Model or tool mix can change. The patrol does not
tune quotas, terminate work, scale pools, send external messages or identify
users. Rates require at least 20 samples per period. The revision comparison
is by Runtime code digest, not the host release. In the acquisition telemetry,
cold, warm, attached and retained are separate execution paths. A repeated
sandbox ID in historical Turn rows is only a same-thread reuse proxy.

Run `PYTHONPATH=src .venv/bin/python tools/storage_preview.py --env-file .data/config/platform.env`
on the Ali host for a standalone read-only inventory. This joins the existing
cross-domain reference loader with the managed S3 prefix, using read-only SQL
sessions. Outputs contain aggregate counts and bytes only. The single-scan
candidate set is not deletion authorization. Concurrent writes or reference
changes require rechecking. Uncompleted multipart uploads, external Provider
storage and live filesystem mounts are outside this CAS listing.

The isolated release gate is `bash tests/operations_release.sh`. It enforces
switch P95 under 100 ms and API P95 under 300 ms, checks bounded heap/listener
growth across 180 switches and advances a virtual clock in minute steps for
two hours by default. This is an accelerated idle-timer test, not a wall-clock
soak or a production SLA. Browser smoke uses an isolated API and disables models.

### Tool recovery report

The daily `tool_recovery` section groups primary Turns, internal continuations
and child Jobs by operator-recorded smoke, acceptance and fault traffic.
Only local privileged launchers append SHA-256 Thread IDs to
`.data/tool-traffic.tsv`. Missing labels stay unattributed. Legacy totals
still cover all traffic. Do not infer user traffic from titles or prompts.

`first_observed` counts identifiable commands without a matching command
in the previous 12 calls and 120 seconds of this execution. Recovery measures
elapsed time from a known failed result to the next successful identical
command started afterwards. It does not prove the underlying issue was fixed.
Repeated write candidates need independent receipt checks to confirm duplicate
effects. Token counts cover ledger entries after the first failure per Turn
or Job within the reporting window, including unrelated work. A later delivery
requires a visible nonpartial artifact in that scope. Older clients without
repeat or recovery fields cannot contribute to those measurements.

### Sandbox inventory

The sandbox-health timer compares the configured provider's scoped inventory
with Core every ten minutes. The service only lists objects and opens a
read-only database transaction. It emits counts without identifiers.
A failed inventory produces a failed service and an unavailable alert, never
a zero count. Inspect the sandbox-health systemd journal. Compare consecutive
reports before investigating mismatches since inventory and database snapshots
are separate. Unmatched provider objects are candidates only, including any
warm sandboxes that do not yet have an owner. No deletion or quota release is
performed. Reservation and cleanup totals cover Core. Seven-day figures only
include retained rows and cannot reconstruct deleted Threads.

### Application failover

The application-health timer runs every minute and reports 24 systemd unit
states, HTTP readiness, the inference listener, elected coordinator, Job node
heartbeat and overdue claims. The ten-minute Platform Worker and Job Worker log summary counts distinct
affected Turns and Jobs, measuring lease expiry to successful takeover in ms.
It excludes time before expiry and subsequent execution. The 24-hour Turn
figures count retained rows with multiple generations and can include planned
restarts. A listener probe does not exercise model inference. Read the current
result with `journalctl -u sandbox-harness-parallel-ali-application-health.service`.
Missing reports and unavailable checks are not evidence of healthy services.

API and task client use two endpoints. Linux Gateway replicas share the model
and public proxy ports using SO_REUSEPORT. Existing streams cannot migrate.
Each replica reconciles its local live connections against durable revocations
every second, including parent grants. Credential failures stop affected streams.
Unknown external submissions must never be replayed solely on connection loss.

Platform, Job, Allocation, Media and Site workers run two peers. Only the elected
Platform coordinator runs singleton cleanup and inventory work. Job registrars
use a separate node-scoped lease, with inventory generation fenced inside the
write transaction. Each Job worker allows two concurrent dedicated recoveries
unless overridden. Task Projector divides the existing process indices between
two supervisors. Keep their process count and global concurrency settings equal.

GPU Scheduler, Controlled Worker and Image Inference each have two launchers
and one active application. A Linux abstract socket elects the local process
before loading the service environment. A waiting launcher starts the current
selected release after the active process exits. This is a cold standby on
the same host. It does not allocate GPU devices. All GPU use still requires a
scheduler reservation. Inspect both units before rotating these pairs. Never
mix an unguarded older launcher with an active standby. During initial upgrade,
restart the original exclusive process with the new launcher first.

Keep the HTTP SIGKILL rollout and validate recovery with the isolated
`tests/test_application_failover.py` cases. For a fresh deployment use
`deploy/ali/start.sh`. For an upgrade select and verify each release, restart
one peer at a time, check both HTTP and worker claims, and reload the approved
Nginx login routes only after all API replicas enforce shared admission.
