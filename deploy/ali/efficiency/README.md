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
