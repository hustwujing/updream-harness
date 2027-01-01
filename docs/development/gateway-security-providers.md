# Gateway, Security and Providers

## Applies to

Read this for capabilities, upstream routing, model discovery, Provider routes,
public networking, budgets or credentials.

## Capability boundary

`CapabilityCodec` signs versioned claims containing Thread, Turn, sandbox,
Harness, model, route prefixes, expiry, request limits, public-request limit and
token budget. Gateway verifies the route prefix on every request. The token is
written under `/run/harness`, excluded from checkpoints and revoked during
cleanup. Active model and public-proxy connections are closed on revocation.

Job grants remain subsets of their Turn/Group parent. `GrantAuthority.issue_job`
samples time once for remaining-lifetime validation and signing. An explicit
positive TTL must fit within that remaining lifetime; `ttl_seconds=None`
inherits the parent's deadline. `JobGrantFactory` uses inheritance so crossing
a clock second between parent and child issuance cannot reject an otherwise
valid grant. Expired parents and every scope/budget expansion remain rejected.
See `tests/test_grants.py` and the Child/Reviewer factory clock regressions in
`tests/test_harness_job.py`.

The current Gateway authenticates possession of that signed token. It records
the signed `sandbox_id` but does not independently attest the caller's network
identity against OpenSandbox. Do not describe the field as source-sandbox
verification. Protect the token file, keep its lifetime scoped to the Turn and
revoke it before sandbox reuse/deletion.

Never send upstream credentials into a sandbox. `ModelRoutes` stores only a base
URL and the name of a host environment variable. Gateway resolves that variable
when forwarding the request.

Use [Gateway capability guidance](add-gateway-capability.md) when the new route
is not an existing model protocol. A generic route prefix is not a substitute
for operation-specific ownership, budget and idempotency rules.

## Job preparation

Keep `HarnessCatalog.public_execution_metadata` aligned with `JobCoordinator`.
Durable operations and providers expose `job_template` with the registered
descriptor identity. Inline operations cannot be submitted as jobs. A provider
that accepts references exposes the binding rule alongside its parameter schema.
For each input artifact, bind its ID to the role and usage from the selected mode
in `parameters.reference_bindings`. The host must never guess a binding.

For child delegation, the parent catalog projects `compatible_skill_sets`
from the active provider and inherited Harness. Pick a subset of one entry
per child. Combining individually allowed Skills can leave no compatible
runtime. Return `delegation_guidance` before the rest of the catalog so
the Primary sees it even with truncated tool output. Independent work
can share a group as separate children. For dependent stages, wait for
the continuation, verify the first output and pass a bound artifact to
the next stage. Keep the final resolver check authoritative and report
`job_incompatible_runtime_requirements` with a fixed correction hint.
Never grant more capabilities or remove a Skill on the caller's behalf.

Delegated work runs in an isolated workspace. A link or Primary-local path
cannot supply an input file. Tell the Primary to obtain authorized external
sources first and send frozen artifact IDs or a small non-secret excerpt.
When the required source cannot be transferred, keep that dependent step
in the Primary. The child prompt describes missing public HTTP grants based
on the same frozen network origins used by `JobGrantFactory`.

Use stable public codes for invalid job adapters and preflight failures.
Gateway prepare and edit may add a fixed correction hint. Never reflect request
values or arbitrary exception text. Verify catalog visibility, owner scoping,
failure before draft creation and successful correction with the original key
in `test_job_catalog.py`, `test_gateway.py` and `test_job_api.py`.

## Model usage and compaction

Do not treat model protocols as sharing one usage shape. Normalize every model
response into ordinary input, cache-read input, cache-write input and output:

- Responses/OpenAI-style usage reports total `input_tokens` and nested cached
  details;
- Claude reports ordinary `input_tokens` separately from
  `cache_read_input_tokens` and `cache_creation_input_tokens`;
- DeepSeek may use either Responses cached details or prompt cache hit/miss.

Logical input is the sum of all input dimensions. The durable Turn budget uses
configured cache-read/write policy percentages; these are not a pricing claim.
Missing usage provisionally consumes the full reservation. Gateway preflight checks estimated
input plus requested output against the remaining budget. PostgreSQL fences
concurrent reservations. Settlement applies the cache weights to actual usage.

Gateway compares the full input estimate with the previous successful logical
input count plus 5% rounded up, 512 tokens and the increase in the full estimate.
Use `services/sandbox_gateway/input_estimate.py` only on an exact history prefix
with new items, identical context-bearing options and the same grant, route
and model. Normalize JSON object key order. Only top-level `metadata` and
`client_metadata` may vary, up to 4096 bytes combined. Add any decrease in
their encoded byte size to the estimate to avoid masking new content.
Claude may move a plain ephemeral cache breakpoint across message content
blocks. Ignore only that exact marker for prefix comparison, adding 64 tokens
per old marker as headroom. Keep TTLs, nested tool input and content strict.
Codex adds one visual estimate to the candidate as headroom and keeps the full
estimate if the adjusted candidate plus 5% reaches it. An invalid context meter disables calibration.
Record only a bounded reason code for a miss, never a digest or payload. A process
keeps up to 4096 digest records for 15 minutes. The records contain counts and
keyed digests only. Compaction, changed history, missing usage, overlapping
calls without a completed predecessor, process restart, inputs above 16 MiB
or more than 4096 history items use the full estimate. Requests of 128 KiB
or larger or with over 128 items compute digests off the event loop with
two slots per process. Saturation skips calibration without waiting.
Never use the cache
read discount to guess a future cache hit.

Before enabling a route, compare `model.budget.reserved` with
`model.request.finished` by request ID. Measure underestimates separately
for each model and check history rewrites, images and interrupted streams.
Run `tests/test_gateway_input_estimate.py` and `tests/test_gateway_security.py`.
Check both observation and enabled modes, including no additional upstream
calls and identical forwarded input.

The existing Core reservation row records an unconfirmed charge as `estimated`.
Only a trusted usage receipt for that exact request can replace it with
`finalized`. Never release tokens twice or revive a `released` reservation.
When actual weighted usage exceeds the reservation, charge the reported
amount against both ledgers and clamp available tokens to zero. Further
admission remains fenced. No background request to a model is made to
reconstruct missing usage.

A confirmed pre-dispatch connection or pool failure settles at zero. On model
header timeout the Gateway still returns 504 immediately. A dispatched request
may finish on its original connection for up to 15 additional seconds within
the existing total deadline and grant lifetime. Recheck authority, observe
revocation and accept at most 1 MiB of response for late settlement. Claude and DeepSeek SSE
require terminal completion and output usage in a message delta. Codex requires
a completed Responses receipt with consistent input and output counters. Only the original
reservation is reconciled. Failed or missing confirmation keeps the estimate.

For implicit generation output limits, select the exact signed Harness/model
from `SANDBOX_HARNESS_MODEL_DEFAULT_OUTPUT_TOKENS`. Check the forwarded limit
against the reserved output amount. Preserve explicit limits and leave
standalone compaction and token-count requests unchanged. A Responses
`incomplete_details.reason` of `max_output_tokens` on an incomplete response
marks the model activity as `model_output_limit_reached`. Settle the usage
receipt and preserve the accepted execution. Never replay a tool call from
an incomplete response. Check streaming and JSON responses, unknown reasons
and cross-route isolation in the Gateway and model activity tests.

When an identical request cannot fit even after releasing every outstanding
reservation, return HTTP 400 with `model_token_budget_exhausted`. Use HTTP 429
with `model_token_budget_busy` only for temporary reservation contention.
Apply both limits to parent and child grants under the existing ledger locks.
Never rewrite upstream 429 responses. Check preflight and transaction races
in `tests/test_gateway_security.py`. The `model.budget.reserved` event records
estimated input, reserved output and their sum without retaining model content.

Compaction remains Harness-native. Codex freezes an explicit local auto-compact
threshold and marks remote compaction unsupported because the current upstream
returns 502 for `/responses/compact`. Claude Code owns its automatic
compaction with a 160,000-token window and a 75% threshold. This is a
context threshold, independent of remaining weighted Turn credit. A permanent
local budget refusal uses the Claude billing_error envelope and the stable
model_token_budget_exhausted code so the CLI stops retrying. Temporary
contention remains HTTP 429. For `deepseek-v4.1-flash` only, the SDK invocation
sets the native compaction threshold to 16% of the context window (about 160k)
and retains a 48k token tail. Fresh and resumed sessions use the same temporary
profile patch. DeepSeek owns its Session state and must not receive unsupported
Responses `context_management` fields.

Model ingress uses `gateway_model_request_max_bytes` (64 MiB default/maximum)
independently from general capability and public HTTP request limits (16 MiB
defaults). Both declared size and streamed bytes are bounded; authentication,
idle/total timeouts and token budgets still apply. Do not rewrite image content
to fit the transport budget.

After capability and model-route validation, generation/compaction ingress
starts and terminalizes the same durable model activity as an upstream request,
including malformed bodies, size rejection, timeout and cancellation. Oversize
ingress uses `model_request_too_large` with no upstream call/token reservation.
Broker restores local budget/size errors only from the latest Gateway-origin
model activity and a corresponding ambiguous native failure. A later pending,
successful or upstream-failed request fences older local errors; native steps
and Child timeline data cannot supply this authority. Never rewrite a genuine
upstream 429/413. Tests: `test_gateway_model_ingress.py`,
`test_model_activity.py`, `test_broker.py`.

## Model routes and discovery

- Defaults come from `upstream_{harness}` plus the corresponding
  `SANDBOX_HARNESS_UPSTREAM_*_KEY`.
- Every non-empty default and override is canonicalized and validated at
  startup: HTTP(S) origin/path only, no userinfo, query or fragment. Empty
  defaults are explicitly unconfigured, not temporarily busy.
- `model_routes_json` overrides an exact `harness/model` pair.
- Discovery fetches each default `/models` endpoint and filters IDs by native
  protocol family.
- Explicit route/default models are protected during a successful inventory
  replacement. The previous full inventory is retained only as stale fallback
  when discovery fails, so removed models leave and new models can enter a full
  capped catalog.
- Inventory is capped per Harness before probes. Exact configured routes and
  current/default models have deterministic priority; truncation is visible in
  inventory status.
- Keep `model_probe_enabled` off by default. Inventory-only refresh uses GET
  and sends no synthetic inference traffic, including after restart, credential
  rotation or catalog failure. Keep same-context unavailable results and discard
  stale positive and busy observations. New models are selectable with unknown
  health. Count only visible, selectable options. Test both refresh and snapshot
  reload, including context changes, in `tests/test_model_health.py`.
- When enabled, health probes use the same resolved route and protocol shape as execution.
  Busy/transient states remain selectable; explicit unsupported/auth failures
  become unavailable through the health reducer.
- Persisted health is scoped to the resolved endpoint and host credential.
  `ModelRoutes.health_context` produces a private keyed context tag; snapshots
  never contain the credential. A context change invalidates old health and
  unavailable-probe backoff and starts at unknown. Only enabled probing can
  produce fresh scheduled observations. Never copy the tag into API responses or telemetry. Cover
  credential rotation, endpoint changes and unchanged-context backoff in
  `tests/test_model_health.py`. Operational key changes reload every consumer
  without stopping task dispatch for network probes.
- When probing is enabled, skip hidden options, including exact overrides.
  Preserve their frozen execution mapping. For `model_not_supported` and
  `model_route_missing` (including `model_protocol_not_supported`), consult
  the stable `blocking_reason` even when the latest observation was transient.
  `model_probe_unsupported_retry_seconds` defaults to zero, suppressing periodic
  probes across refreshes and restarts. Retain inventory discovery. Recheck
  after a route or credential change or after removal and re-entry in the
  effective inventory. Operators may set a positive interval for routes that
  recover in place. Access denials retain `model_probe_unavailable_retry_seconds`
  (one hour by default). Transient failures alone retain the ordinary cadence.
- Catalog and health snapshots are versioned under `data_root` and never freeze
  a different choice into an already created Turn.
- Snapshot/refresh parses and probes a complete candidate before one atomic
  catalog swap. Invalid data, probe exceptions or snapshot-write failure leave
  the live catalog unchanged. Snapshot metadata restores counts, last success,
  last attempt and per-Harness stale/error state after restart.
- HTTP 404/405 and stable endpoint/protocol rejection are
  `unavailable/model_route_missing`; 429, 5xx and timeouts remain selectable
  transient busy evidence. The browser retains choices while showing stale
  inventory/API state and clears it after recovery.

## Public HTTP/S proxy

Runtime injects the Turn token into `HTTP_PROXY` and `HTTPS_PROXY`. The public
proxy accepts only ports 80/443, resolves destinations itself, rejects every
non-public answer, then applies domain/IP/CIDR allow and deny rules. Deny rules
take precedence. Restricted Turns use the configured allowlist. Public Turns
are issued only for authenticated-account submissions and skip the allowlist while
retaining deny rules, public-address validation, port limits, budgets and revocation.

The same path is used by curl, Requests, the Chromium wrapper, arbitrary
Playwright scripts and `sandbox-browser-screenshot`. Browser loopback bridges
only supply proxy authorization. Raw sandbox egress remains blocked by the host
firewall.

HTTPS CONNECT exposes only host and port; path filtering is not implemented and
must not be claimed. A domain rule alone does not authorize private resolved
addresses. Redirects and subresources create new proxy checks.

## Security review

- Route scope matches the active Harness and model.
- Budgets are consumed atomically in Redis and fail closed when revoked or
  exhausted.
- User-controlled URLs, headers and exceptions are not copied into logs.
- Direct IP, mixed DNS answers, wildcard boundaries and private-address results
  are tested.
- Model calls use `trust_env=False`; they do not accidentally inherit the
  sandbox public proxy.

## Required checks

`test_capability.py`, `test_gateway.py`, `test_public_proxy.py`,
`test_model_activity.py`, `test_model_health.py`, `test_catalog.py` and
`test_config.py`. Provider changes also require a real minimal request through
the deployed Gateway, reported separately from protocol fixtures.

### Model connection timing

The model-only HTTPX pool keeps at most 20 idle connections per existing route client for 30 seconds with a 100-connection ceiling. Host authorization, per-request headers, budgets and timeouts still apply to every request. No automatic replay is enabled. On direct traced requests, `upstream.response.headers` reports dispatch time to the start of header transmission, optional new TCP/TLS establishment time (included in dispatch), and connection reuse. Unsupported trace paths omit measurements. Do not inspect trace payloads. Validate real idle reuse and peer closure with `tests/test_model_transport.py`.
