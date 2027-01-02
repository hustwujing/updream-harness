# Media Generation Design and Provider Integration Standard

## Boundary

All image, video, audio and 3D generation is an asynchronous platform Job, even
when a Provider exposes a synchronous HTTP request. Harness submits an intent
and returns; the independent `sandbox-harness-media-worker.service` owns
Provider execution, persistence, polling and result download. API owns Job
creation, query and cancel requests. Broker owns SSE and model continuation;
PostgreSQL is the authoritative state shared across services.

Provider credentials remain in the host environment; Sandboxes receive only a
short-lived capability token.

## Provider catalog

Each model is configured with `provider`, `adapter`, `route`, `execution`
(`sync|async`), `cancellation` (`supported|unsupported`), `progress`
(`provider|worker|none`) and a parameter schema. `sync + supported` is invalid.
The resolved provider, adapter, model, capabilities and config version are
snapshotted on Job creation. Only models that pass a real minimal request and
result validation may be enabled.

`MediaCatalog` contains only generic model descriptors and resolves the
registered contract by exact `adapter`. Provider-specific public schema,
parameter/reference validation and request normalization live in
`src/sandbox_harness/common/providers/`. Every enabled Adapter must register a
contract; missing registration is a startup error and has no kind-based or
legacy fallback. A new Kling integration therefore adds a Kling contract and
executor without changing Ark, MiniMax, Tripo, JobWorker or the durable state
machine.

The Sandbox CLI, API confirmation path, durable Provider preflight and Media
Worker use the same registered contract. Validation is side-effect free. A
real minimal Provider request remains the release proof because local
validation cannot execute proprietary Provider source code.

### PixVerse V7 through the China OpenAPI

The `pixverse-v7` model uses `SANDBOX_HARNESS_PIXVERSE_BASE_URL` set to
`https://app-api.pixverseai.cn` and the host-only
`SANDBOX_HARNESS_PIXVERSE_API_KEY`. The model is independent of HappyWan's
DashScope route and credential. Its contract is `common/providers/pixverse.py`;
its Media Worker Adapter is `services/media_worker/pixverse_video.py`.
The supported modes are `text_to_video`, `first_frame` (one uploaded image),
and `multimodal_reference` (uploaded image, video and audio IDs). The first and
last frame, edit and extend modes are unavailable for V7. The browser offers
model switching only for supported modes, and API preflight validates the
frozen model, parameters and references before confirmation.

Both media and job catalog summaries expose a bounded public `selection_hint`
from model guidance. Respect explicit choices. For compatible video generation
and source edits, prefer Seedance 2.0 to reduce waiting. Consider HappyWan when
the required continuous duration or reference set exceeds Seedance limits.
This guidance changes neither admission nor model identity. Seedance editing
uses the source as the first video reference with a preservation instruction.
Check the actual result for unintended changes.

Video model choices come from the public catalog, never a frontend model-ID
allowlist. Keep the control visible when only one model is compatible and show
why the other choices are disabled. `MediaModelChoice.jsx` uses the advertised
generation modes and numeric reference limits. Ark publishes
`parameter_schema.limits.max_reference_video_duration_seconds` and
`max_total_reference_video_duration_seconds` from the same constant used by
validation. Browser hints are advisory; the registered API contract still
validates every saved choice. A model change preserves the reference snapshot,
saves only accepted parameter fields, and blocks confirmation until its save
finishes. Cards share one in-flight catalog request. Cover the long-edit case,
short compatible edit, failed save and confirmation race at desktop/mobile
widths with `tests/browser_media_model_choices.cjs`.

Validate the measured file duration when reusing a generated video. A requested
15-second clip can contain 361 frames at 24 fps and measure 15.042 seconds.
Keep the Provider limit intact. For Ark single or combined video overflow,
`POST /v1/media/drafts` returns HTTP 422 before writing a Draft. Its `detail`
contains `code=media_reference_video_duration_exceeded`, `scope` (`single` or
`total`), `actual_seconds` and `max_seconds`. Keep these numeric diagnostics
in the registered Provider contract and exclude paths, prompts and raw exceptions.
Verify the exact limit, one extra frame and aggregate overflow in
`test_media_catalog.py` and `test_gateway.py`.

The authoritative China API references are [text](https://docs.platform.pai.video/510867418e0),
[single image](https://docs.platform.pai.video/510867419e0),
[references](https://docs.platform.pai.video/510867421e0),
[image upload](https://docs.platform.pai.video/510867411e0),
[media upload](https://docs.platform.pai.video/510867412e0) and
[task status](https://docs.platform.pai.video/510867417e0).
V7 uses `model=v7`, integer duration 3–60 seconds, `quality` equal to `480p`,
`720p`, `1080p` or lowercase `2k`, optional output audio and a fixed aspect
ratio for text generation. Image generation uses one `img_id` and omits
`aspect_ratio`. Reference generation accepts up to 30 images, five videos and
five audio clips; audio-only input requires a fixed aspect ratio. Reference
video and audio clips each last 3–30 seconds and each type totals at most 30
seconds. A reference image is at most 20 MB. The contract conservatively
limits video and audio bytes and checks the uploaded media before creating the
video task. Only uploaded PixVerse IDs from the same account and region are
sent to the generation endpoint. Each request uses a new `Ai-trace-id`; it is
not an idempotency key. Generation accepts `Resp.video_id`; only `Resp.status=1`
and a nonempty `Resp.url` establish a successful result. Output downloads use
the existing public-address and host allowlist checks.

On 2026-12-16, the China API key passed the read-only usage query. Minimal
3-second 480p text, one-image, image-reference and combined image/video/audio
reference requests all completed with downloadable MP4 URLs. Image, video and
audio uploads by public URL each returned a valid provider asset ID. The
Adapter polled all four accepted tasks successfully. A fifth real task used
the Adapter's three URL uploads, generation submission and status polling and
also succeeded. The shared media download path verified an actual MP4's MIME,
size and SHA-256. The China key
is stored only in the ignored, mode-0600 deployment environment; do not copy
it into source or Runtime. Enable the catalog entry only after the browser
selector and release gates pass for the exact deployed revision.

Limits apply to one Provider Job, not to the final production. Seedance 2.0
clips are 4-15 seconds. Longer videos are storyboarded into clips and assembled
locally. MiniMax text must be shorter than 10,000 characters; this product also
caps one audio draft at an estimated 180 seconds and requires longer narration
to be split at sentence boundaries.

HappyWan is the sole Alibaba video contract. It supports text, first-frame,
last-frame, first/last-frame, multimodal reference, edit and extend modes at
480P, 720P or 1080P for 2-45 seconds (or `-1` smart duration). One request may
contain at most 50 images, 10 videos and 10 audio files, with at most 70 total
references; aggregate video and aggregate audio duration are each capped at 45
seconds. Edit fixes ratio to `adaptive` and duration to `-1`; extend accepts one
`extend_source` video and an explicit forward, backward or bidirectional intent.
The contract rejects unsupported format, codec, dimension, frame-rate, duration,
count, output-format and mode combinations before Draft creation.

MiniMax speech exposes two discriminated modes: `text_to_audio` accepts no
reference and may use a system `voice_id`; `reference_voice` requires exactly
one `reference_audio` with `usage=audio` and forbids `voice_id`. Voice cloning
references are frozen ProjectFile versions in MP3,
M4A or WAV format, 10-300 seconds and at most 20 MB. The confirmation card
states that confirmation asserts the user's right to use the referenced voice.
Worker uploads the frozen bytes with `purpose=voice_clone`, creates a
deterministic owner-scoped voice ID, and then submits the normal async TTS Job.
The Sandbox never receives Provider file IDs, cloned voice IDs or credentials.

Reference modes are `reference_image` for Seedream and `first_frame`,
`first_last_frame`, `multimodal_reference`, `edit_video` and `extend_video` for
Seedance. A reference is always a frozen ProjectFile version and object digest;
the Harness supplies a managed project path, role and usage, never a URL.

Tripo modes are `text_to_model`, `image_to_model`, `multiview_to_model`,
`texture_model`, `decimate_model` and `convert_model`. Image inputs use the
same immutable public BOSS publication as Seedream. Post-processing accepts
only an `input_job_id` for a successful Tripo Job owned by the same user and
Thread; the host resolves it to the Provider task ID. Harness code cannot pass
a Provider task ID, URL or local path through this field.

The public catalog gives every 3D mode its own `allowed_parameters`; the
top-level `optional` map is only a cross-mode type dictionary. CLI and server
validate the same mode whitelist. Current generation support intentionally
keeps the verified H3.1 subset: `image_seed`, `model_seed`, `texture_seed`, UV
export and export orientation are supported, while segmented parts, meshopt
compression and alternate texture-model versions remain unavailable until
their output and browser compatibility are tested. `quad=true` declares FBX
output. `texture=false` deterministically sets `pbr=false` and rejects texture
quality/alignment/seed fields instead of letting the Provider silently change
the request. Tripo references accept only PNG, JPEG and WebP up to 20 MB.

## Reference publication

The internal content store remains on `http://shjd-boss.bilibili.co` and is
never visible to a Provider. Confirmed Jobs publish a content-addressed copy
through a presigned PUT generated for `https://boss-shjd.biliapi.net`:

```text
aniforge/image/<sha-prefix>/<sha256>.<ext>
aniforge/video/<sha-prefix>/<sha256>.<ext>
aniforge/audio/<sha-prefix>/<sha256>.<ext>
```

The stable model-facing URL is
`https://boss-shjd.biliapi.net/updream/<object-key>`. It is HTTPS, has no Cookie
or query signature, and is verified by size, SHA-256, MIME and BOSS metadata.
The PUT URL is never persisted as a model input. `If-None-Match: *` makes a
content-addressed publication immutable.

Seedream receives the stable BOSS URL. Seedance never receives that URL: the
Media Worker calls Ark `CreateAsset`, resumes `GetAsset` until `Active`, and
submits `asset://<ark_asset_id>`. `media_reference_assets` caches the stable URL
to Asset ID mapping. A deterministic Asset name derived from SHA-256 lets a
replacement Worker reconcile a lost CreateAsset response with `ListAssets`
instead of creating a duplicate.

When Ark returns `AccountFlowLimitExceeded` or HTTP 429 during reference
preparation, release the asset claim and defer the same Media Job by 15–30
seconds with jitter. A BOSS reference PUT returning 429 uses the same path.
Persist the retry deadline on the job lease and bound retries by
`SANDBOX_HARNESS_ARK_ASSET_MAX_WAIT_SECONDS` from job creation. Stop with
`provider_rate_limited` when the next retry would exceed that window.
Only defer before generation submission. An accepted video resumes polling
by its durable ID without repeating reference preparation. Cover this with
the Worker replacement test in `tests/test_media_reference_publisher.py`.

The Harness never performs this publication and never supplies a URL. Ark
content-policy rejection during Asset activation is classified as
`media_reference_policy_rejected`, distinct from transport or storage failure.
It is deterministic for the same bytes and must not be retried unchanged;
browser and continuation surfaces preserve this category so the next Agent can
choose a different authorized input or a local editing path.

## Stable failure contract

Provider response text is diagnostic data, not orchestration control. Worker
maps image, video and speech failures to stable categories and persists the
sanitized detail separately. Job API, browser details and Agent continuation
all expose the same `error_code` and `error_guidance`:

- platform retry: `provider_rate_limited`, `provider_service_unavailable`,
  `provider_output_unavailable`;
- change input or method: `provider_input_invalid`,
  `provider_content_policy_rejected`, `media_reference_policy_rejected`,
  `provider_processing_failed`, `voice_clone_input_invalid`;
- operator action: `provider_authentication_failed`,
  `provider_permission_denied`, `voice_clone_permission_denied`;
- reconcile the original request without resubmission:
  `provider_submission_outcome_unknown`, `provider_result_unresolved`;
- terminal protocol/result defects: `provider_job_expired`,
  `provider_result_invalid`, `voice_clone_failed`.

Adapters store internal diagnostics in `error_detail`. Only
`external_error_detail()` may mark a bounded, URL/request-ID/credential-redacted
reason as public. API views, execution graph, user task details and model
continuations project the same `error_reason`; raw detail is never public.
Recovery decisions still use only the stable category. New Provider codes
require a classifier regression test before changing retry behavior.

The deployed Ark image contract accepts explicit `WIDTHxHEIGHT` values. It
rejects `2K`/`3K` aliases and enforces the real endpoint area ceiling of
4,624,220 pixels before confirmation. MiniMax clone status `2039` is a
deterministic voice-ID collision: after confirming the old identity is not
visible, the Worker rotates the owner/reference revision once and retries the
same frozen bytes. A second collision is terminal.

Direct clients may use:

```text
POST /api/threads/{thread_id}/media/reference-uploads
PUT  <returned presigned BOSS URL>
POST /api/media/reference-uploads/{upload_id}/complete
```

Completion validates ownership, expiry, metadata and full content digest,
copies the immutable object into the existing content-addressed namespace and
registers an `assets/...` ProjectFile.

## Confirmation gate

Generation is two-phase: `prepare intent -> user confirms/edits -> create Job ->
Worker executes`. Before confirmation there is no Provider request or external
side effect. Draft APIs are owner-scoped and idempotent:

```text
POST/PATCH /api/media/drafts
POST       /api/media/drafts/{draft_id}/confirm
POST       /api/media/drafts/{draft_id}/cancel
POST       /api/turns/{turn_id}/media/drafts/confirm
POST       /api/turns/{turn_id}/media/drafts/cancel
```

The confirmation card has media-specific fields (image ratio/quality,
video duration/resolution/references, audio voice/format) and a Details modal.
The modal is dismissible, stays over the conversation, and never shows keys,
private URLs or raw upstream responses. The server revalidates every parameter
and creates exactly one Job on confirm.

Drafts prepared and sealed by one Agent Turn form one authorization batch. The
browser presents one confirm/cancel action for the complete batch; the server
revalidates every member before one transaction creates any Jobs. An expired,
invalid or foreign member rejects the entire batch. Replaying the same batch
confirmation returns the existing ordered Jobs and never duplicates Provider
work. Individual Draft endpoints remain available only for an explicitly
separate item decision.

One Agent Turn may prepare any number of image, video, audio and 3D drafts. It then
calls `sandbox-media commit` once to seal that Turn's media batch. A sealed
batch rejects new drafts. Turn finalization also seals an open batch as a
recovery fallback when the model omits `commit`.
Open batches are never projected as user-confirmable actions. `sandbox-media
prepare` derives its default idempotency key from the canonical request, so an
identical retry converges on the same Draft after an ambiguous handoff result;
the Draft view exposes authoritative `confirmable=false` until the batch is
sealed. A stale direct request during that short window returns
`media_confirmation_not_ready` and performs no Provider submission.
an intentionally identical second output requires an explicit distinct key.

## Job and recovery

### Accepted execution exceeds the normal polling window

Completed media does not authorize changing the parent model. If its selected
model route is unavailable, persist `model_unavailable` on the pending batch
and defer continuation at the existing model-refresh cadence (bounded 15-300
seconds). Do not create another generation or replay an old continuation.
Recheck the same model and use the original continuation identity once healthy;
an upstream outage is an expected wait, not a permanent batch failure.

External generation admission uses
`SANDBOX_HARNESS_MEDIA_PROVIDER_GLOBAL_INFLIGHT_LIMIT` (default 30) across Media
Worker replicas. Before a new Provider submit, Media atomically counts existing
admitted executions and freezes the requesting intent under its transaction
admission lock. Never call a Provider from a new adapter before that shared
boundary. UNKNOWN executions release their generation slots and remain UNKNOWN
while observed, even when the worker is actively querying the accepted handle.
Success collection, status queries and cleanup bypass new-generation admission.
Saturation queues unsubmitted tasks without converting them into running
generation; a retry or process replacement must recheck the same database gate.

An HTTP 200 task lookup can contain a terminal `FAILED`. Preserve the wire
error code and extract its bounded reason (including a JSON-wrapped message)
through `external_error_detail`; do not replace it with a generic processing
failure. Cover actual policy refusals such as `IPInfringementSuspect` in the
classifier and same-ID polling tests, and verify API, graph and continuation
expose the same sanitized reason. A deterministic refusal must not cause an
automatic unchanged resubmission or a different-model fallback.

Local timeout is not an authoritative Provider failure. An accepted task with
`provider_result_unresolved` retains its exact Provider ID and uses the durable
lease due time for slow reconciliation. Configure
`SANDBOX_HARNESS_MEDIA_RECONCILIATION_INTERVAL_SECONDS`: default `3600`, `0`
disables automatic reconciliation, and positive N queries the same task every
N seconds after the normal polling window. Never submit generation again to
discover the old result. Persisted due time and generation fencing must survive
Worker restart; lease renewal cannot authorize another external submission.

Late success must download, validate and commit outputs through normal staging
and immutable object publication. A previously continued direct-media batch
receives a continuation identity derived from its updated result revision,
preserving original continuation idempotency and subsequent user inputs. A
retry must not publish duplicate outputs or launch duplicate generation.

After acceptance the polling path must work with only the durable provider ID
and polling metadata. Never rebuild the submit payload, publish references,
resolve temporary input URLs or prepare a voice clone while polling. Test a
replacement worker with an accepted ID and an original input snapshot that
contains no public URL. Fail the test if submission or input preparation runs.

Every new asynchronous Provider must exercise late success after local timeout,
poll transport failure, `UNKNOWN` with and without an accepted ID, Worker death
during reconciliation, and late output collection. Cover interval `0`, a small
positive N and the production default. Verify authority state, exact output
identity, browser-visible status and continuation behavior together. A minimal
successful generation is necessary but insufficient for enabling a new model.
Current regression entry points: `tests/test_media_repository.py`,
`tests/test_media_worker.py`, and `tests/test_service_health_review14.py`.

```text
CREATED -> SUBMITTED -> RUNNING -> SUCCEEDED
                         |          |
                         v          v
                      FAILED     UNKNOWN
RUNNING -> CANCEL_REQUESTED -> CANCELLED
```

Sync execution persists `PREPARED`, `REQUESTING`, `RESPONSE_RECEIVED`,
`DOWNLOADING` and `COMMITTED`. A lease-expired `PREPARED` request may retry;
after `REQUESTING`, recovery must reconcile by idempotency key or mark
`UNKNOWN`, never blindly resubmit. Async jobs resume by `provider_job_id`.

Tripo create responses are persisted before polling. A lost create response
without a task ID becomes `UNKNOWN` and is never automatically resubmitted.
Unknown Provider states are polled for a bounded interval and then release the
lease for later reconciliation. Tripo has separate concurrency through
`SANDBOX_HARNESS_TRIPO_WORKER_CONCURRENCY` and advertises cancellation as
unsupported because its public API has no cancellation endpoint.
HTTP 429 creation responses are safe to retry because no task ID was issued;
the Worker honors `Retry-After`/`X-RateLimit-Reset` with bounded backoff. A
transport timeout or 5xx without a task ID remains `UNKNOWN` because the
Provider may have accepted the request.

API and Media Worker are separate processes. Every Worker instance has a
unique lease owner and persists an async Provider ID before polling. After a
restart it may resume only that ID. A `REQUESTING` Job without a Provider ID
has an ambiguous submission outcome and becomes `UNKNOWN`. Artifact
registration, terminal Job state and Outbox creation use one transaction.

Long-running MiniMax audio Jobs use bounded polling slices. One Worker claim
performs one Provider query, then releases the lease with a short retry delay
while the Provider still reports processing. The number of submitted,
nonterminal MiniMax tasks is capped independently from total Worker
concurrency, so a large batch cannot flood the Provider queue. Once the
configured reconciliation window expires, a still-processing task becomes
`UNKNOWN`; its existing Provider ID is retained and the request is never
resubmitted.

Voice clones are cached by `(owner_id, reference_sha256)` and fenced by a
separate lease, so concurrent drafts do not purchase the same clone twice. The
clone request includes a short preview synthesis, which makes its deterministic
voice ID reconcilable through `get_voice` if the clone response is lost. Cached
voices are checked before reuse after six days because MiniMax deletes a clone
that remains unused for seven days. A missing voice is recreated from the
frozen ProjectFile; an unavailable lookup defers the Job without submitting
TTS or cloning a second voice.

`POST /api/media/jobs/{job_id}/refresh` is an owner-scoped scheduling hint, not
a Provider proxy. It may make the next poll immediately eligible only when no
Worker holds an active lease. For a recoverable `UNKNOWN` audio Job, and for
legacy false `audio_timeout` failures that retain a Provider ID, it permits one
more Worker query. Success and explicit Provider failure become terminal;
continued processing or a transient query failure returns to `UNKNOWN` after
that bounded check. The browser never calls the Provider directly.

Reference preparation uses `PREPARING_REFERENCES`, `WAITING_REFERENCE_ASSET`
and `REGISTERING_ASSETS` before `REQUESTING`. These phases are safe to reclaim.
Only a crash after the Provider request boundary becomes an unknown submission.
Ark `Processing` resumes the same Asset ID; `Failed`, timeout, missing
credentials and invalid media terminate before Seedance submission.

Only `async + cancellation=supported` is cancellable. Other cancel requests
return `media_cancel_not_supported` and leave the Job unchanged. Ambiguous
Provider cancellation becomes `CANCEL_UNKNOWN`.

## Harness, UI and progress

The model-facing CLI is a thin client: `sandbox-media catalog`, `prepare`,
`commit`, `status`, `cancel`, `fetch` and `promote`. It does not persist state,
confirm a draft or call Providers directly. Prose and `sandbox-interact` also
cannot authorize a Provider call that has a media card; semantic outline/style
questions remain separate from Provider authorization. Draft editing and
confirmation remain owner-scoped API/UI actions.
Draft confirmation defaults to 24 hours and is configurable through
`SANDBOX_HARNESS_MEDIA_DRAFT_TTL_SECONDS`. Generic Harness approval cannot
confirm media drafts. When confirmation creates an asynchronous Job, the
conversation task panel opens automatically once for that batch; a user's
manual collapse remains respected during later refreshes.
Status and cancel use the Turn Capability through Gateway and are restricted to
Jobs in that Capability's Thread. Progress travels
through durable events and SSE; the model is resumed only at terminal state.

In-progress cards use distinct animation: image skeleton/shimmer, video
film-frame/scan, audio waveform/level. Real percentages include their source;
otherwise show phase plus indeterminate animation. Details opens a modal with
type, task ID, safe Provider/model, phase, progress source, timestamps,
cancelability, timeline, artifact metadata and actionable errors.

## Outbox and continuation

Worker writes terminal `media_jobs` state, Artifact and a `media_job_outbox`
row in one PostgreSQL transaction. Redis/Event Bus is advisory. Broker polls
durable sealed `media_batches`; an expired batch lease returns to `sealed`, and
the continuation uses `media-continuation-{origin_turn_id}` as its idempotency
key.
For delegated Provider Jobs, JobWorker consumes that terminal row through
`MediaAuthorityClient` and marks it delivered only after the matching Core Job
is terminal. A crash before the Core commit leaves the receipt pending; a
replacement JobWorker claims it after the bounded lease. Direct Media rows are
acknowledged by the existing sealed-batch continuation transaction.

A batch may continue only after the origin Turn is terminal, every draft is
confirmed, cancelled or expired, and every confirmed Job is terminal. The
continuation contains one result per draft, so mixed success/failure and an
all-cancelled batch both converge. It never replays the original prompt.
An all-expired batch creates a visible, idempotent Agent continuation that
recreates confirmation drafts; it is not silently marked as delivered. An
all-cancelled batch closes without another Agent invocation.

Generated bytes always become an immutable per-Turn Artifact. A successful 3D
Job commits the model, optional rendered preview, terminal state, Artifact
items, ProjectFiles and Outbox in one transaction. GLB outputs are validated by
signature and open in the Three.js browser viewer; converted formats remain
downloadable. `workspace` and
`delivery` outputs are also registered in the persistent project manifest in
the same terminal transaction. A `candidate` stays out of that manifest. The
successor Agent can inspect it with `sandbox-media fetch` and retain it only by
calling `sandbox-media promote --output-role workspace|delivery`; promotion is
thread-scoped and idempotent.

## Delegated external Operations

`image.decompose` retains its Operation descriptor, Artifact input and JobGroup
confirmation. `ImageDecomposeAdapter` creates one MediaJob through
`Store.enqueue_job_media_execution`; it sends no HTTP request. The transaction
locks the source Job and lease, verifies generation/request digest and resolves
input Artifacts within the same owner/Thread. A unique nullable `source_job_id`
allows recovery after database handoff but before Job acceptance is recorded.
Its internal confirmed draft has no origin Turn batch. Only the source Durable
Job publishes through ArtifactGateway and creates the Primary continuation.

MediaWorker dispatches `image_layered_http` through the registered
`ExternalMediaProvider` transport contract. The independent HTTP service keeps
its model, GPU queue and process lifecycle. Do not move its inference into
ControlledWorker or add Operation/provider checks to shared Store state logic.
Register another external transport with prepare/submit/poll/cancel/download
methods while retaining the common lease and receipt transitions.

For these transports, `provider_started_at` is committed before POST. It
remains evidence of possible acceptance even when the phase becomes
`recovery_required` or cancellation is requested. Only an explicit rejection
before acceptance clears it. Definite busy/rate-limit/connect refusal can wait;
lost create responses stay UNKNOWN. Empty inventory and a sole active native
task are never correlation evidence. A known native ID is persisted before
polling and survives SIGKILL. Cancellation must confirm native quiescence;
missing identity after a possible submit cannot become confirmed cancellation.

Provider result manifests and completed downloads use the existing immutable
MediaExecution receipts. Authenticated downloads are bounded, content MIME is
checked, and excluded formats are discarded before object storage. The frozen
single-item bound applies after MIME selection; the platform transport and
total-byte bounds still cover all candidate downloads. Selected outputs use
dense Artifact positions, preserve existing matching Artifact identities during
legacy recovery, and retain the original collection cardinality/Review rules.
Internal delegated MediaJobs stay out of ordinary media lists, and media
fetch/promote cannot bypass source-Job publication.

Legacy native handles may be imported only from the source Job's recorded
acceptance or its exact historical receipt file. The old direct HTTP adapter,
active-task adoption heuristic and temporary output cache are superseded.
`tests/test_image_decompose_media.py`, `tests/test_media_handoff_postgres.py` and
`tests/run_real_image_decompose_media.py` cover the handoff, cancellation races,
response loss, old collections, staging retries and real inference recovery.

## Controlled segmentation selection

`image.segment` uses SAM3 and treats `no_target_found` as a semantic terminal
result for one frozen selector. It must not retry the same selector. A successor
may create a replacement Job using a broader model-native category or inspected
box/points. Compound marks and text wordmarks are not reliable prompt-only
targets. Use inspected geometry when semantic matting is required; use a scoped
Child Harness with `media-processing` for geometric crop or uniform-background
removal, then validate alpha bounds and excluded content. Never silently replace
an explicitly requested named segmentation method with another algorithm.

## Provider integration checklist

1. Add a typed adapter, route, credential environment reference and capability
   catalog.
2. Define canonical translation, limits, idempotency and reconciliation.
3. Run a real minimal request per enabled model; validate MIME, size and media
   metadata; record only sanitized evidence.
4. Add tests for schema, route, auth, timeout, unknown outcome, recovery,
   cancellation refusal and confirmation idempotency.
5. Add real OpenSandbox and browser cases for confirmation, progress, restart,
   artifact export, cleanup and continuation.

## Confirmed local probes

The local `ai-tool` catalog was inspected. These minimal probes succeeded and
are eligible for the first remote catalog:

| kind | model | adapter | capability |
| --- | --- | --- | --- |
| image | `seedream-5.0` | Ark image | platform async |
| video | `sed2` | Ark video v2 | async Provider |
| video | `happywan` | Alibaba Model Studio HappyWan | async Provider; all seven video modes |
| audio | `speech-2.8-turbo` | MiniMax T2A | async Provider |
| 3D | `v3.1-20260211` | Tripo v3 | async Provider |

HappyWan release probes cover a real edit, first/last-frame generation and a
mixed image/video/audio reference request. A release probe is successful only
after the returned object is downloaded and its container, codec, duration,
resolution and requested audio-track behavior are inspected. Provider task
acceptance alone is not release evidence.

Other local models remain disabled until individually probed. Reports include
revision, model, route/config mode, elapsed time, result validation and cleanup
state, never keys, signed URLs or raw prompts.

Reference probes additionally passed with a stable BOSS Seedream input, an
Active Ark image Asset, an Active two-second H.264 video Asset, and Seedance 2.0
image/video `asset://` generations. Provider limits are enforced before Draft
creation: role combinations, 14 Seedream images, 9 Seedance images, 3 videos,
3 audio files, 15-second aggregate video/audio duration, MIME, dimensions,
pixel count, FPS, codec and per-file size.

Tripo host configuration is:

```dotenv
SANDBOX_HARNESS_TRIPO_BASE_URL=https://openapi.tripo3d.com/v3
SANDBOX_HARNESS_TRIPO_API_KEY=<secret>
SANDBOX_HARNESS_TRIPO_WORKER_CONCURRENCY=2
SANDBOX_HARNESS_TRIPO_POLL_SECONDS=2
SANDBOX_HARNESS_TRIPO_SUBMIT_MAX_RETRIES=5
SANDBOX_HARNESS_TRIPO_TASK_TIMEOUT_SECONDS=1800
```

The key is absent from Runtime images, catalog responses, logs and raw error
details. Shared BOSS configuration remains: upload endpoint
`https://boss-shjd.biliapi.net`, model-facing public URL
`https://boss-shjd.biliapi.net/updream/aniforge/...`, server-only endpoint
`http://shjd-boss.bilibili.co`, region/bucket `updream`. Never pass the
server-only endpoint or a presigned PUT URL to a Provider.

## Durable Provider output boundary

Media execution is generation-fenced and heartbeats its lease across Provider
submission, polling, download, validation, object storage and terminal commit.
Every Worker-owned phase, Provider ID, error, lease release and terminal write
must carry the claimed generation; owner identity alone is never a fence.
Heartbeat rejection or database failure cancels the business coroutine before
it can issue another external call or write. The same rule applies inside
reference publication and voice-clone preparation.
Synchronous and asynchronous success follows the persisted sequence
`requesting -> response_received -> downloading -> object_staged -> committed`.
The immutable Provider result receipt is committed before download. Each
content-addressed staged output is committed before the terminal transaction.
A replacement Worker therefore reuses the receipt/object and never resubmits
after response receipt, download failure or object-write crash.

Provider-controlled output URLs use HTTPS/443 only and must match
`provider_output_allowlist`. MiniMax speech uses the exact download host
`speechres.cdn.minimax.cn`. A custom allowlist replaces the default. Test
the host, TLS SNI and rejection of sibling domains with
`tests/test_media_durability_review11.py`. Every redirect is revalidated. DNS resolution
rejects any non-public answer and the validated numeric address is pinned while
preserving Host/TLS SNI, preventing DNS rebinding. Credentials, fragments,
loopback/private/link-local/reserved addresses and alternate ports are rejected
before a request is sent. Responses stream into process-owned bounded staging
files; Content-Length and chunk limits are enforced before object binding, and
SHA-256 is computed before staging the result. For identity-encoded files
of at least 8 MiB with a strong ETag and byte ranges, each download uses four
disjoint spans under a per-worker semaphore capped at 12 and the configured
worker concurrency. Resume only within the current lease and use If-Match.
Validate every range response, including total length, bounds and ETag.
A server that ignores Range must restart the full stream with a fresh file.
Each span request has a 90-second deadline. After 16 consecutive no-progress
attempts or two hours for the transfer, discard temporary data and defer to
the durable receipt retry. On process loss discard partial files, reuse the
accepted result, and skip generation. Reference publication streams from the
object store under the same bounded identity contract.

Catalog entries may advertise cancellation only when a real Provider cancel
adapter exists. The current catalog has no such adapter, so `supported` entries
are rejected at startup and the API never exposes a false cancel action.
Archival/deletion is blocked by active Media Jobs, unexpired pending reference
uploads and sealed/delivering continuation batches. Expired upload tickets stay
auditable but are not active obligations. Reference creation/completion and
archive/delete share the Thread lock, so no pending ticket can appear behind an
archive decision. Archived batches are blocked rather than retried; unarchive
returns them to sealed for delivery. Voice preparation is owned by its active
Media Job; voice rows have no independent Thread identity.

## Contradictory receipts

Review tests/test_receipt_faults.py when changing the native media adapters.
A malformed creation reply, conflicting success and error, or upstream 5xx
must not authorize a fresh creation. Keep a usable provider handle for
reconciliation. Check echoed identities before consuming output, including
the audio file lookup. A malformed clone inventory cannot establish absence.
A pre-accept provider_rate_limited deferral stops at lease generation six
in the common worker. Generation counts claims, including recovery claims.
This threshold does not terminate a poll for an accepted handle.

Ark video and Tripo derive their remaining observation window from the persisted
provider start time. A takeover after that window performs one status query,
accepts an authoritative terminal result or returns provider_result_unresolved
with the original handle for slow reconciliation. The configured polling
intervals are unchanged. The late observation tests in test_receipt_faults.py
assert the number of GET and POST requests.

## Declared downstream preflight

A Harness planning direct handoffs can append up to eight ordered
`--downstream` JSON objects to `sandbox-media prepare`. For example, the next
argument declares that the image being prepared will be a video first frame.

```text
--downstream '{"kind":"video","model":"sed2","generation_mode":"first_frame","role":"first_frame","parameters":{"prompt":"slow pan","duration":5}}'
```

Gateway checks each declared edge before looking up references or creating
the draft. The previous output's kind, the enabled catalog, reference roles,
registered parameter validation, declared duration limits and optional
provider hook `validate_declared_reference` determine compatibility. A
rejection returns HTTP 422 and a stable code. The response describes unchecked
conditions. This preview does not schedule or authorize later work, change
the current draft idempotency key or persist downstream prompts. An identical
retry still rechecks the preview. Recheck after changing a stage. Multiple
references, actual bytes, future availability and acceptance still require
the real stage's own preflight and confirmation. The host never infers a plan.

For durable groups, JobCoordinator resolves declared Child Operations and
their required capabilities before provider preflight, including draft updates
and confirmation. Missing or ambiguous IDs fail closed. Only registered
readiness probes can prove reachability. Allowed but unused operations are
outside this check.

### Reference video dimensions at draft preparation

The local `sandbox-media prepare --validate` checks the request contract.
For a request with references, `reference_files_checked: false` makes the
scope explicit. The Gateway reads the registered inputs and applies the
model contract. The Seedance catalog exposes its existing bounds under
`parameter_schema.limits.reference_video_dimensions`. A dimensions rejection
on either sandbox preparation route returns HTTP 422 with
`media_reference_video_dimensions_invalid`. The CLI exposes measured width,
height, the one-based video ordinal and numeric limits under `reference`.
The original input remains untouched. A replacement must be registered and
available to the Turn before use. No confirmation or generation is implicit.
