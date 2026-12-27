# Adding a Runtime Tool

## Applies to

Required for a new sandbox CLI, browser/media helper, supervised background
operation or image dependency exposed to a Harness.

## Placement

Tool implementation and dependencies belong in Runtime source and images, not
the host API process. The host may expose a narrow Runtime control endpoint when
the tool needs durable interaction, cancellation or status; arbitrary command
execution endpoints are not allowed.

Existing patterns:

- `sandbox-background`: explicit argv, constrained cwd, process-group ownership,
  bounded log and durable Turn hold-open behavior.
- `sandbox-interact`: execution-bound approval/question request and response.
  A shell that yields a session ID is still running. Keep waiting on that
  session until the user response arrives. An unanswered question or approval
  prevents successful Runtime completion, including when the Harness exits
  cleanly. Preserve cancellation and existing failures. Test a delayed answer,
  an unanswered clean exit and a cancelled execution in
  `tests/test_runtime_boundaries.py`. Verify delayed delivery on a real
  sandbox before publishing a success report.
- `sandbox-browser-screenshot`: authenticated public proxy bridge and bounded
  browser arguments.
- browser render/media probes: deterministic image contract validation.
- `sandbox-job delegate`: compact metadata-independent Child Harness tasks
  compiled through the frozen execution catalog into the existing durable
  `JobGroupCreate`; `sandbox-job prepare` remains the exact low-level interface.
- Both `prepare` and `delegate` accept `--example` or `--schema` for local
  inspection without a capability or network request. Only `--request` submits
  work. The prepare example uses placeholder identities. Use the current
  `sandbox-job catalog` descriptor and artifact IDs and choose fresh idempotency
  keys for a new operation. Keep the original keys on a retry.
- `sandbox-file`: deterministic temporary/editable/delivery path allocation and
  deferred work-source cleanup after durable Artifact receipt.

## Requirements

- Accept structured arguments; avoid a host shell and ambiguous string parsing.
- For JSON-or-file arguments, recognize inline objects/arrays before filesystem
  inspection; a long rubric or task must not be passed to `Path.is_file` as a
  filename. Preserve file input and the tool's object/array validation. See
  `job_cli._json_value`, `review_cli.main` and `tests/test_job_api.py`.
- Validate paths under approved workspace roots and reject links/special files
  where files cross the host boundary.
- Bound input size, output size, concurrency, duration and retained logs.
- Join the active execution's cancellation and process group.
- Emit stable tool IDs and normalized start/finish/error events.
- Put user-deliverable results in `/workspace/outputs`; working files stay in
  `/workspace/project`.
- A file cleanup flag is intent, not deletion authority. Persist and verify the
  user-visible object first, require an exact digest-bound Host receipt, preserve
  a changed source, and make a lost cleanup response idempotent.
- Network access uses the capability proxy and destination policy.
- Add dependencies to the correct immutable image layer and update probes/lock
  evidence.

## Completion

Contract/unit tests cover invalid arguments, path escape, timeout, cancellation
and cleanup. Image contract tests prove installation. A real sandbox case runs
the tool, verifies output, cancels or fails it once, checkpoints the workspace
and confirms sandbox cleanup.

## CLI receipts and recovery

Use sandbox_runtime/tool_io.py for handled failures, JSON validation and
verified binary downloads. Mark a write before dispatch. A timeout, connection
loss or invalid success receipt on a write requires checking the original
operation. Do not automatically replay it. Keep stdout for successful results.
Usage errors exit 2, handled remote failures normally exit 1. Background and
preview preserve their existing status/error forms and Skill scripts keep
their process return codes. Handle bounded, registered fields only. Do not
pass exception messages, response bodies, credentials, input values or arbitrary
commands to diagnostics.

Generate default draft keys from the Turn and normalized intent. Only the
first request creates a deadline. Reuse it under the Thread lock on an exact
retry. Preserve full handoff identity checks and do not extend expiry. A new
intent with identical input in the same Turn needs its own explicit key.

The Runtime consumes normalize_many in source order. Preserve native call IDs,
execution identity, the durable cursor and the original error state. A process
exit and a business outcome are separate. Tool output is untrusted data and
must never authorize a retry, confirmation, charge or state change. Register
each CLI command, receipt shape, read semantics and public error labels in
src/sandbox_harness/common/contracts/tool_registry.py. Generate the frontend
copy using `PYTHONPATH=src .venv/bin/python tools/export_tool_contracts.py`.
Never display
arbitrary error bodies or use them as actions.

Check tests/test_tool_receipts.py, tests/test_cross_domain_commands.py,
tests/test_observability.py, tests/test_runtime_code_bundle.py and the
affected browser tests. For an isolated PostgreSQL run set
SCOPE_TEST_POSTGRES_URL only to an empty disposable database. Verify the
packaged CLI on a real Runtime before declaring rollout.

For a local operational summary use
`PYTHONPATH=src .venv/bin/python tools/tool_call_report.py --logs .data/logs`.
Use --since with an ISO 8601 timestamp. It counts finished spans, including
interrupted calls, and reports P50/P95 and errors per directly recognized CLI.
Unrecognized shell wrappers are grouped as native. Missing telemetry cannot
prove success. The report does not include command arguments or tool output.

For JobGroup confirmation drafts, compare retries under the original group
lock with the first stored deadline. Preserve owner, authorization, request
digest and all business fields. Never extend expiry or create another paid Job
because a receipt was lost.

The execution graph shows loaded tool rows only. Tool time is the sum of
measured call durations, including overlapping work. Use --turn with the local
report for one Turn. Failure time and repeated failure time are subsets of
total duration. They are not monetary costs. Count a repeated failure only on
consecutive failed completions with the same registered error, execution and
direct CLI command in the same working directory. Keep comparison data in
memory only. Never block, retry or authorize a call from diagnostics.

## Compact discovery and recovery

Use `sandbox-job catalog --summary` for discovery and `--summary --offset N`
to continue at next_offset. `sandbox-job catalog --section operations --id ID`
selects one full authorized entry. Other sections are capabilities, skills,
child_execution_profiles, input_artifacts and media_models. Use
`sandbox-media catalog --summary` and `sandbox-media catalog --kind KIND --model MODEL`
for media. The original commands without selectors still emit full responses.
Summaries interleave sections and bound each JSON page to 8192 UTF-8 bytes.
Only apply parameter checks and execute against the full current contract.
Never infer availability, scope or approval from omission in a summary.
No command cache crosses Turn boundaries. The Gateway response is unchanged.

Runtime recognizes a repeated command failure even if a different operation
intervenes. It retains at most 12 prior completion identities for up to 120
seconds in memory. Success of the same command clears its failure history.
These counts support diagnosis only. They cannot authorize execution, retry,
cancellation or charges. Verify with tests/test_agent_efficiency.py and
the execution graph and tool failure browser cases.
