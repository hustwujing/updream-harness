# Ali upload progress and image-profile convergence evidence

Date: 2026-12-15 (Asia/Shanghai)

Selected releases:

- API: `fc65018392983ccfe17671ec0ab0ccdc463b8f825b39af3cc29be598b36a55a2`
- PlatformWorker: `c942e7c4ae82b303c2adc80590c044e49567755392b88ed3ed69872cfdadd3b2`
- JobWorker: `122bdd2c737a51101089e0689269d4094135c162160d4e50e9981915da5c6273`
- TaskClient: `ec369f41d814fa437316ce22022781a8e7e60b1ce7cc5ec1f3bb262eb0e3f796`
- Runtime Code Bundle: `f8bd8c6148ae3762afd04ef9191ed805edd360fe307f7518a540db40a8800c56`
- Web distribution: `c1d011947d214c5fd3edb86d1516f846b12645f383e8068e33ddfadea31b9ba5`

## User-visible transfer progress

The chat composer and B-side Task page now show per-file percentage and
sent/total bytes for browser-to-platform upload. After submission, the existing
lease-fenced `materializing_input` phase reports aggregate file and byte
progress while Host transfers immutable attachments to Runtime. Durable updates
are bounded to at most roughly twenty byte thresholds per Turn rather than one
write per 4 MiB transport chunk.

## Image rollout incident

Thread `b2dece0b4e0e4aeab89d3b9111da98c0` froze two Child Jobs against obsolete
`media-cpu/codex` digest `c189c91b…`, while the live scheduler node advertised
`a6773a36…`. The Primary model had completed; both Children remained in
`INFRASTRUCTURE_WAIT/no_compatible_node_capacity`, which the UI incorrectly
described as waiting for model output.

Gateway was restarted on selected Profile Catalog `f3a892b0…`. Scheduler now
distinguishes resource exhaustion from a retired exact image identity. A
pre-accept mismatch terminates as `execution_profile_unavailable` with no side
effect, allowing the durable continuation to re-delegate under the current
catalog. The affected Thread did so: both replacements were accepted on
`a6773a36…`; one completed and the other continued real Child execution.

Execution Graph now projects pre-accept capacity wait as `WAITING_CAPACITY`,
normalizes accepted Child `WAITING_EXTERNAL` to user-facing `RUNNING`, and does
not label either as waiting for a Primary model. Its default activity loader no
longer passes `thread_id` as the `view` query parameter, eliminating the
observed 422 requests.

Wide-screen graph layout now caps dependency ranks at four columns and folds
later ranks into alternating vertical bands. Parallel siblings remain grouped,
while long multi-Turn chains return to the bounded snake layout instead of
becoming one horizontal strip.
Large media batches retain automatic collapse, but now expose the same expand
control as ordinary JobGroups; users can reveal every Draft and Media Job node.

## Gates

- 113 focused projection, Broker and persistence tests passed.
- 24 focused frontend tests and the production build passed.
- Task-mode and Execution Graph desktop/mobile browser cases passed.
- `tools/verify_profile_convergence.py` compared the selected Provider overlay,
  signed Profile Catalog and live node inventory: 18 identities on one node
  converged.
- The Runtime image rollout standard now requires complete matrix convergence,
  full consumer restart, Primary/Child/Reviewer/Operation canaries, deterministic
  stale pre-accept handling, rollback and delayed old-template cleanup.
