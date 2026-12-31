# API and Frontend Development

## Applies to

Read this for FastAPI routes, ownership behavior, SSE, transcript Items, browser
navigation, composer controls, interactions or file preview.

## API rules

`app.py` is the route authority; `docs/api.md` is descriptive. Every Thread,
Turn, Item, interaction, artifact and project-file operation is owner-scoped by
the signed browser identity. Return 404 rather than revealing a foreign object.

Write endpoints require idempotency where retry ambiguity exists. Attachment
ownership and aggregate byte limits are checked before scheduling. Object reads
verify size and digest. Inline preview is limited to approved MIME families and
returns a sandboxing Content-Security-Policy.

Static-site Artifact preview resolves sibling files only within the immutable
owning Turn and directory selected by an owner-scoped `index.html` Artifact.
Path traversal and foreign Artifact IDs return 404. Generated HTML uses both a
response CSP sandbox and an iframe sandbox without `allow-same-origin`.

SSE reads authoritative transcript/event batches from PostgreSQL. During an
active Turn it may also project bounded `live_text_delta` entries from the
owner-scoped Redis Stream. Honor `Last-Event-ID`, preserve durable event
sequence, filter live Runtime parts at or below the committed cursor, and close
only after a terminal Turn has no remaining rows. Reconnect first reconciles
the PostgreSQL Item and then overlays only higher Runtime sequences; correctness
must not depend on Redis.

## Browser rules

- OpenRaster, PSD and TIFF remain downloadable files; do not route their MIME
  types into a browser `<img>` preview. A separately published PNG preview uses
  the normal image path (`web/src/file-preview.js`).

- `api.js` is the API/error mapping layer; do not scatter raw fetch contracts
  through components.
- After a background process list read fails, transcript events must not
  repeat the failed read during backoff. Keep the last good list and retry it
  independently of workspace refresh, scoped to the selected Turn and view.
  Exercise a 503 followed by a burst of SSE updates and automatic recovery in
  `tests/browser_recovery_autoclear.cjs`.
- Background process list/cancel/stop share the API's `background_api` error
  boundary. Retryable SandboxBackend failures return 503 with a stable provider
  code and `Retry-After: 1`; Runtime HTTP failures return 502. Preserve owner
  checks, do not convert failed observations into an empty list, and never
  expose SDK messages. Cover transport recovery and foreign owners with
  `tests/test_background_api_errors.py`; `PV01` exercises the real success path.
- The Thread ID lives in the query string and browser history.
- Thread navigation commits the selection and URL only after the target's
  primary workspace payload loads. Failure preserves the previous Thread and
  URL and presents a retryable sidebar error.
- Thread deletion leaves the list and selection intact during prepare. Once the
  DELETE response or lifecycle status carries `deletion_committed: true`, the
  browser removes the Thread and clears its selection. The API omits it on
  subsequent list requests while cleanup continues.
- Refresh uses last-known-good state per data slice. A failed or malformed
  optional response marks that slice stale; it never becomes an authoritative
  empty list. Primary message/interaction/file/pause failures gate dependent
  controls until retry converges. Background polling and SSE schedule the same
  refresh path and clear the stale banner only after success.
- A connection/catalog warning appears only after 30 seconds of continuous
  failure, and disappears as soon as a successful automatic retry clears that
  failure. Preserve the last good state and model selection throughout.
  `web/src/recovery-refresh.js` owns visibility-aware, single-flight recovery
  with jittered 2–30 second exponential retry; normal catalog refresh is 60
  seconds. Idle Threads need recovery even when their summary revision is
  unchanged. Verify desktop/mobile with
  `tests/browser_recovery_autoclear.cjs` and the existing model-health and
  frontend-recovery browser cases; browser routes in these cases are fixtures.
- Sidebar convergence uses one self-scheduled request at a time: two seconds
  while any summary is nonterminal and five seconds while idle. Hidden pages do
  not issue the request and refresh immediately when visible. An unchanged
  server snapshot must retain the current React array reference so polling does
  not rerender Transcript, Composer or the account workspace.
- Large optional surfaces are code-split. Execution Graph loads on browser idle
  for an existing Thread or immediately on its first click; Markdown parsing and
  private-Skill management load only when rendered. Long offscreen Turn blocks
  use browser `content-visibility` containment without changing durable data or
  scroll ownership.
- Inside one Turn, render the ordered public message exchanges from
  [the transcript](../../web/src/live-transcript.js). Each visible user message
  keeps its attachments. Continue updating a streaming response above a newer
  user message until a native assistant boundary. Keep one activity history and
  graph per Turn. A delivery receipt does not establish that the model has
  applied the request. Replay the same order after reload with
  [the browser regression](../../tests/browser_input_timeline.cjs).
- The composer remains available during active work for appended input. A
  Harness is fixed per Thread; model and reasoning behavior follows the current
  product controls and frozen Turn record.
- When an active Turn accepts input, default to immediate append. The user can
  choose to wait for this submission only. Persist a follower with
  `delivery_mode=queue` immediately, including attachment receipts. It runs
  after the active Turn advances, even if the page closes. Label the follower
  from `queue_reason=previous_turn` and keep the header on the current Turn.
  Reset the choice after submission and restore it on failure for the same
  Turn. A retry must keep its original idempotency key and target. Check the
  [loopback browser journey](../../tests/browser_wait_send.cjs).
- During DRAINING_INPUTS, CHECKPOINTING and CLEANING send new messages directly
  to the next queued Turn. Keep following the active Turn until it finishes.
  When state races with submission, only an explicit turn_not_accepting_input
  may switch an append to queue. Never resend an ambiguous delivery. A terminal
  server snapshot supersedes an earlier nonterminal event for the same Turn.
- Composer submission clears the accepted local draft before awaiting network
  admission, while preventing a second concurrent submit. The user may type the
  next draft during that wait. A failed request restores the original text,
  uploaded-file receipts and selected private Skills without overwriting text
  typed meanwhile. IME protection covers only the same composition event chain;
  it must not impose a perceptible post-composition Enter delay.
- Keep the transcript at the newest edge by using a bottom scroll origin
  with one chronological content block. Preserve that position through
  backgrounding, the first foreground paint, viewport changes and streaming
  into an existing message. When the reader has scrolled up, preserve the
  reading position instead. The latest button must not change content height.
  Verify phone touch scrolling, desktop scrolling and the fallback without
  native scroll anchoring in `tests/browser_transcript_follow.cjs`.
- Live transcript overlays deduplicate by execution and Runtime sequence. A
  durable refresh may replace their base text but may not duplicate or regress
  higher uncommitted fragments. Overlays bind to the server-provided Item ID so
  text after a tool cannot be appended to an earlier message from the same
  execution. Runtime text is coalesced at the configured live interval and the
  browser applies each received envelope atomically in sequence; the current
  product does not interpolate message-body characters between envelopes. While
  a Turn is active, its transcript exposes stable cumulative received-response
  and public-text character counters. Both remain mounted across tool boundaries
  and animate only toward observed values. Render only public text.
  Use one animation-frame clock for start and elapsed time. Clamp the
  interpolation fraction to [0, 1] and preserve the largest observed cumulative
  count for the same identity. Never use estimated or billed tokens for
  character display. Verify delayed frames, rapid updates, tab resume and
  reduced motion with `tests/browser_character_progress.cjs`.
- During primary public output the chat status chip rolls the Turn's cumulative
  `output_characters`. Preserve the counter across tools, hide it during other
  stages, and exclude child jobs and response-only characters. For a full latest
  compact page, `items_after` supplies the current request's earlier Turn total
  in `_prior_output_characters`. Use that baseline plus the current request or
  the visible total, whichever is larger, to avoid double-counting history.
  Verify carry, stage changes and stable geometry with `tests/browser_status_chip.cjs`.
- Gateway model-round progress publishes content-free response and public-text
  character totals to the
  owner-scoped Redis live stream at the configured live interval. Execution
  Graph polling overlays a matching active request ID on its PostgreSQL baseline;
  it never infers a count from logs. Reasoning and tool-argument content never
  leave Gateway; only their cumulative contribution to the response total does. The durable progress
  interval remains independently configurable, Redis loss falls back to that
  database baseline, and neither path may delay or fail a model response.
- Keep the header and workspace aligned with the Turn projection. Use
  [queue and environment labels](../../web/src/environment-stage.js) with
  [admission reasons](../../src/sandbox_harness/common/db/turn_admission.py).
  Distinguish a previous Turn, owner or global limits, sandbox capacity,
  cleanup, pause and dispatch. Display the supplied owner limit when present.
  A position or elapsed time cannot establish the cause. Reconcile on the
  existing refresh cycle even when the state remains QUEUED. After admission,
  use recorded preparation phases and observed character counts.
- A title update is Thread metadata. Apply `thread_title` from the matching
  `item.updated` event to the correct Thread without creating a transcript
  message. Check fallback, search, reload and stale updates with
  [title fixtures](../../tests/browser_thread_title.cjs) and the PostgreSQL
  [owner and lease test](../../tests/test_store.py).
- Durable `state` SSE payloads update the matching Turn immediately, fenced by
  monotonically increasing Event IDs. The ordinary multi-slice refresh still
  reconciles PostgreSQL state, but merges the newest state overlay so an older
  in-flight response cannot leave `restoring_checkpoint` visible after Project
  File preparation, Harness start or a terminal state. Other SSE event kinds
  retain their existing refresh/overlay paths.
- Only active Items animate. Terminal Items retain a fixed elapsed duration.
- Task mode is served by the independent example B-side service. That service
  injects `extern_user_id`, signs `/internal/v1/tasks` with its server-held
  appkey and exposes its own page API. The browser never calls `/api/tasks` on
  Ali directly. Ali task SSE and Webhook are unsupported; conditional REST
  polling reads the bounded Redis projection and uses `202`, `200` and `304`.
  The projection uses committed Agent messages, model character totals, semantic
  tool states and Operation Job states; PostgreSQL remains authoritative.
  Ordinary chat retains its existing live transcript and character progress.
- Task mode reuses the chat application's font stack, neutral palette, control
  density, radii and responsive breakpoints. Do not introduce a second visual
  system or expose the browser's native English file-input label. At 390 CSS
  pixels it remains a single column with no horizontal overflow.
- Private Skill management is a section of the account workspace, not a
  separate design system. Desktop keeps profile/scheduling/Skill navigation;
  mobile uses a compact top navigation. The editor is a second-level page. At
  390 CSS pixels the file tree and editor stack vertically, use safe-area
  padding and never widen the document. Conversation `.skill.zip` cards expose
  one save/update action, and the composer may freeze an exact Skill for the
  next Turn. File, ZIP and URL import each expose visible
  pending/success/failure state; a rejected Promise may not be left unhandled.
- The task list uses a new keyset-paginated `{items,next_cursor,has_more}`
  contract with a default page of twenty and a hard maximum of fifty. Scrolling
  to the sentinel loads the next page. Loaded nonterminal rows refresh through
  one bounded Redis-only batch status request; they never poll PostgreSQL per
  row or reload the complete history.
- Task creation accepts an optional trimmed public `title` of at most 80
  characters. When absent, Core stores the first 72 characters of `message`
  and appends `…` exactly when additional characters were truncated.
- Signed B-side creation may set a one-task `priority`. Core persists it on the
  task's Thread and never changes the mapped external user's default priority.
  The value must not exceed either the platform priority levels or that App's
  configured `max_priority`; omission defaults signed B-side work to level 1.
- `RUNNING`, `PAUSING` and `CANCELLING` must be visibly active without implying
  a fabricated percentage. The running badge combines a compact spinner with a
  clearly visible breathing treatment. All task animations stop under
  `prefers-reduced-motion: reduce`; terminal states never animate.
- Queue position, stage, activity, subtask totals, latest public message and
  recent steps come only from the committed task projection. Polling failure
  preserves the last known state and presents a retryable error; elapsed time
  must not invent progress, and an unbounded loading spinner must not replace a
  durable queued, waiting-for-confirmation, paused or terminal status.
- The task overview includes a bounded `work_summary` derived by TaskProjector
  from committed Core Jobs, media batches/Jobs and site drafts/Jobs. It exposes
  only public category counts and normalized states; it never invents dependency
  edges, queue positions or percentages. The browser shows at most three groups
  before an explicit expansion, while Redis retains at most twelve groups under
  the existing 16 KiB projection limit. B-side polling remains Redis-only.
- A task-mode Primary Runtime may publish at most 32 changed structured
  `public_activity` values per execution. The overview uses their public title
  and detail ahead of generic tool/stage labels. Ordinary chat and Child
  Runtimes reject this event. JobGroup rows use the persisted `public_title`
  supplied at preparation time; the projector never derives a business title
  from prompts, objectives, commands or tool arguments.
- B-side `latest_message` selects only a completed public Agent Message. A
  durable but still-growing stream Item never enters the Redis projection as a
  partial sentence; `public_activity` carries the live task phase until the
  complete message is committed.
- B-side task Artifacts reuse the shared owner-checked preview UI for images,
  audio, video, PDF, text, Word, Excel and GLB. Presentation preview uses a
  task-scoped owner-checked conversion endpoint. Raw HTML Artifacts are never
  framed directly; interactive output requires the isolated site protocol.
- Chat and task mode share SANDBOX_HARNESS_MAX_ATTACHMENT_COUNT (1–64, default 64)
  via session and task catalog. Mobile offers mixed files, photos and confirmed
  local ZIP import (64 MiB compressed and expanded). Repeated selections append.
  Task mode numbers NFC-equivalent filenames before upload and
  displays per-file pending/uploading/succeeded/failed state beside the submit
  controls. Submission uploads at most three files concurrently; successful
  uploads are retained when a failed item is retried.
- B-side developers open the same sanitized Execution Graph component used by
  the main product. Task-scoped signed graph and display-activity endpoints
  enforce `(appid, extern_user_id, task_id)` ownership. The graph is lazy and
  polls only while its modal is open; raw activity view remains unavailable.
  On touch devices, dragging either the canvas background or a node pans the
  viewport; mouse users retain independent node positioning. Mobile layout is
  full-screen with a bounded details pane and safe-area padding.
- The recent milestone list is collapsed by default, while the completed
  processing explanation is expanded by default. Users may toggle either with
  native accessible disclosure controls.
- Turn execution stage distinguishes `sandbox_wait` (provider allocation) from
  `environment_restore` (Runtime configuration, checkpoint restore and managed
  Project File materialization). Do not label the latter as provider capacity
  waiting.
- `environment_restore` details come from lease-fenced PostgreSQL state events,
  never elapsed-time inference. The supported phases are sandbox allocation,
  Runtime configuration, checkpoint restore, Project File materialization,
  current-input materialization and Harness start. Checkpoint detail exposes
  total bytes; Project Files distinguish verification, reuse, update, add and
  delete with bounded completed/total counts and bytes.
- Domain-specific terminal sets drive elapsed timers. Site retry exhaustion is
  terminal even though the Job remains manually recoverable.
- Failed tool steps show a localized reason from recognized error codes or
  the process exit code. Keep the masked command collapsed and never render
  arbitrary tool output as a diagnostic. A later successful exit of the same
  command within the same Turn is not proof of overall task recovery.
- Activity rows summarize model waits and tools; agent public output belongs in
  the transcript.
- Child Job activity APIs return the semantic display projection by default.
  `view=raw` is an explicit diagnostic surface. Display updates merge by stable
  activity `id`; polling advances with `cursor_sequence`, not the first raw
  sequence. The default UI groups projected tools into expandable phases using
  structured native tool metadata, never command-text or model-text matching.
  Failed tools, warnings, errors and user waits remain independent rows. The
  browser never requests or exposes the raw view. Clicking a Primary or Child
  Harness shows objective, current stage, elapsed time, child progress, semantic
  timeline and outputs in one continuous panel. Never render native JSON,
  internal absolute paths or transport field names directly into the product UI.
- Execution Graph nodes carry a stable `visual_role`; role icons are distinct
  from their status badge. Frontend code must not infer a role icon from a
  translated display label.
- Every Harness node appends a compact aggregate token count to its status line.
  Its selected details expose ordinary input, cache-read input, cache-write
  input and output separately. The same panel shows one ordered round per
  unique `model_request_id`, including waiting, streaming, completed, failed
  and restart-interrupted states. A Child round is owned by its persisted
  `job_id`; product state never reads logs or OTLP. Updates to the same selected Harness animate
  from the currently rendered values; switching Harness identity and reduced
  motion update immediately. Animation is presentation-only and never changes
  persisted accounting.
- A terminal Turn with pending media Drafts is displayed as `等待确认 N 项媒体生成`,
  not as completed. Drafts sharing the same origin Turn use one batch decision;
  an open batch is invisible until `sandbox-media commit` seals its membership.
  pending confirmation does not animate the execution graph as active work.
  Expired confirmation returns `media_confirmation_expired`; a cancelled,
  already-handled or otherwise changed confirmation returns
  `media_confirmation_state_changed`. An open batch returns
  `media_confirmation_not_ready` and remains hidden from confirmation UI until
  `confirmable=true`. None of these codes permits a Provider submit.
  Natural-language continuation may prepare a new Draft but never authorizes it.
- Markdown renders no raw HTML. Sandbox paths become links only after resolving
  to owner-checked artifact/project-file APIs.
- Preview and download use API URLs, never object-store URLs.
- `index.html` Artifacts are interactive sites, not source-text previews. A
  successful output directory creates one digest-deduplicated deployment draft
  even when the Harness omitted `sandbox-site prepare`; partial/failed Turn
  publication must not create one.

## Error behavior

For account forms, keep `web/src/account-fields.js` consistent with
`common/security/auth.py` and `common/contracts/domain.py`. Count Unicode
code points and preserve password whitespace. Show actionable field errors
on submission, focus the first invalid field and clear stale messages on edit.
Keep the API authoritative. Map validation errors under `/api/auth/` to bounded
codes before sending a response. Never return validation inputs or distinguish
a missing login account from an incorrect password. Cover the direct and WJ
paths in `tests/test_auth.py` and `tests/browser_auth.cjs`, including phone widths.

Public errors are stable and actionable. The browser includes the API request ID
when available. Do not expose raw Provider messages, credentials, internal URLs
or stack traces. A failed input receipt remains visible as failed/unknown rather
than silently creating a duplicate Turn.

Every user action owns busy and error state. Archive/delete/navigation,
confirmation, media refresh/cancel, site retry/rollback/unpublish and Workspace
file actions must resolve to visible success or visible recoverable failure;
never leave a rejected Promise in an event handler. Attachment and Workspace
batch uploads track each file independently, retain committed successes, and
offer retry/removal for failures. Open detail panels store an identity and
derive current data from refreshed props rather than freezing an old object.
An interaction response locks synchronously before the request starts and shows
the submitted action/answers as a read-only receipt. Only a definite POST
failure restores the editable controls. A successful POST followed by a refresh
failure remains locked until durable interaction state is observed, preventing
an ambiguous duplicate decision.
Generic Job filenames use persisted `local_job_id` only for presentation, so
multiple `foreground.png` outputs are distinguishable without renaming their
immutable Artifact objects. Explicit deliverable filenames remain unchanged.

## Required checks

- Build: `npm --prefix web run build`.
- API ownership/state tests relevant to the route.
- Browser scripts for navigation, IME, input status, interactions, unread
  markers, Markdown, project files and responsive layout as applicable.
- Desktop and mobile screenshots when layout or preview behavior changes.
- Verify no page errors, duplicate SSE streams or terminal animation loops.

## Admission and task reads

A zero admission wait permits immediate acquisition of an available slot.
Reject saturation before business execution and preserve the retry delay.
A task projection HTTP 202 reserves a generation. Only send If-None-Match
after receiving an actual snapshot of that generation. A terminal snapshot
without a result still needs a separate read. Bound transient result retries,
offer manual reread and ignore late actions after switching tasks.
Check tests/test_request_admission.py and tests/browser_task_result_recovery.cjs.

In the task proxy, only fail over before sending a request. Close the upload
spool on every exit. Verify the complete JSON receipt for task mutations before
sending success headers downstream. A broken or missing creation receipt means
task_delivery_unconfirmed. Keep the original request ID when present, avoid an
automatic second POST and allow the user to check task history. Artifact reads
must remain streamed. See tests/test_task_client.py.

Thread stop-all and internal task cancellation tolerate a Turn that reached
terminal state during the request. Any other RuntimeError from cancellation
must surface as turn_cancel_unconfirmed. A task with uncancellable accepted
media stops its primary Turn and waits for external completion. Do not report
the provider as cancelled or send an unsupported cancellation command.

## Reviewable confirmation snapshots

For JobGroup, media and batch approvals, preserve the displayed
[approval version](../api.md#approval-version) through the last transaction.
A stale decision must not auto-confirm the refreshed draft. Fetch the fresh
snapshot and wait for a new click. Compare the signed task version independently
of any HTTP version header. Batch membership order must not affect the version.

Run tests/test_confirmation_versions.py under SQLite and a disposable test
PostgreSQL database. After building the web distribution, use
`PYTHONPATH=src .venv/bin/python tests/run_browser_approval_race.py`.
The runner serves the current built UI and API on a temporary loopback port.
It uses a fake execution backend, creates a synthetic draft via REST, edits it
through a second Chromium tab and checks the stale click, HTTP conflict,
visible message and absence of a confirmed group. It never contacts a Provider.

## Switching conversations

The browser selects the newest 120 transcript items plus one look-ahead
record in the Turn overview. Sample the active Turn event sequence before
reading stages and read items last. Only skip the first SSE open refresh
when the cursor matches the active Turn and the page was applied. Reopen
after a disconnect must refresh the snapshot. Keep controls and panels
separate so a slow panel cannot hold input or message rendering. Older records remain available from
the history button. GET items defaults to ascending forward reads. With
latest=true it reads backward on the thread and sequence index and returns
chronological rows. The before cursor is exclusive. compact=true defers
completed tool payloads over 16 KiB on PostgreSQL. Full reads verify the
owner, sequence and item ID. Messages and failures remain intact.

Switching invalidates the previous read epoch, closes its event stream and
aborts obsolete workspace reads. Keep writes independent. Approval,
pause and project file state gate input. Slow site or media panels may
not delay the conversation. Preserve the stale banner during retries.
Verify with tests/test_thread_navigation.py, browser_navigation_latency.cjs,
browser_thread_navigation.cjs and browser_frontend_recovery.cjs. The latency
fixture holds site jobs for two seconds and checks that the latest message
is already visible before that request returns.

## Incremental transcript reads

For the visible conversation only, recentItems keeps immutable server rows separate from
live text overlays. Send X-Transcript-Delta=1 on latest compact pages of at most 240 rows.
X-Transcript-Base contains up to 240 comma-separated 22-character base64url revisions,
in previous-page order. The server authorizes and reads the current page before comparing
revisions. Each response contains parallel rows and revisions arrays. An integer row is
a zero-based reference into the exact previous page. An object replaces or inserts a
row. Rows omitted from the new window must leave it. Reject out-of-order, foreign or
unmatched references and reset the local base on failure. Old servers may return the
ordinary array. This reduces response traffic, while DB reads and serialization still
cover the current page. Never use these revisions as permissions or mutation tokens.

An SSE progress burst can refresh just Turns and Items. Any state, approval, lifecycle
or completion boundary in the burst requires all slices. Give in-flight SSE DB reads a
bounded opportunity to close on disconnect without shielding client writes or waits.

Run tests/test_thread_navigation.py, web/src/api.test.js and
tests/run_browser_approval_race.py with a fresh web build. The runner also exercises
tests/browser_workspace_journey.cjs against an isolated loopback service with a disposable
data directory. It uses browser interactions for account, attachment, history, offline
recovery and project-file workflows. Only the local test runner may serve the fixture ID.

## On-demand execution graph

Keep the closed graph trigger independent of topology polling. The conversation
uses known active Turn, job wait, media and site states for the activity indicator.
Only the open graph shows a count derived from graph nodes. Key the graph by the
current thread or task so a delayed module import cannot reopen another session.

Pause graph and selected-job reads when hidden or closed, cancel in-flight reads
on scope changes and schedule the next poll after the response. The current
graph cursor is a request value, never a dependency that restarts polling. Keep
the history pagination cursor separate. Observe the viewport after nodes mount.

Within a rapid series of sidebar clicks, auxiliary reads can wait until 160 ms
from selection. Do not delay transcript, Turn, interaction, pause or project-file
reads. Discard superseded epochs before starting auxiliary reads. Never cancel
writes on this path.

Run browser_execution_graph.cjs for controlled cursor, visibility, pan, history
and close checks. After building the UI run
`PYTHONPATH=src .venv/bin/python tests/run_browser_approval_race.py --switch-stress`.
The extra isolated Chromium journey alternates between two synthetic active
conversations 180 times. It checks content ownership, no unopened graph reads,
one-click opening and no polling after closing. Compare request counts, timing
and memory on equivalent hardware. Do not infer public network latency.

History expansion uses a separate cancellable compact read before the first
visible sequence. Never queue it behind optional panels. Keep live rows intact
when prepending older messages and reject an obsolete cursor. Render the
older execution step list only while expanded. The navigation latency test
checks both the request count and expansion of all hidden rows.

## Conversation rendering and timing

Selecting a Thread starts the Markdown module request alongside the overview.
Keep every message searchable in chronological order. ViewportMarkdown mounts
rich content within 480 px of the scroll viewport in batches of at most two
messages per frame. Outside that region it keeps escaped public text, reserves
measured height and preserves selection and focus. Do not replace selected
text during Find or Copy. The lightweight fallback still scales with the
number of loaded messages.

After expanding history, progress-only refreshes may reuse a finished prefix
only with the same active Turn, identical Turn IDs and states, a matching
boundary row and overlap with the latest page. Use durable rows before live
overlays. Reopen, state transitions and uncertain joins read the full window.

The browser User Timing entries conversation.open and conversation.markdown
estimate time from selection to the first committed conversation frame and
first formatted response respectively using two animation frames. Inspect
conversation.scroll-frame and, on supporting browsers, conversation.longtask
for stalls. Each local series resets after 100 entries and carries no content
or identifiers. No measurements are uploaded. Run browser_conversation_render.cjs
and browser_transcript_frames.cjs on the built UI. Exercise search, selection,
return to latest and mobile layout as well as the initial load.

GET and HEAD of flat public distribution files under /assets/ skip identity
resolution. Preserve admission, StaticFiles checks and response security
headers. Application routes and owner-scoped downloads still resolve identity.

### Turn windows and timing

`GET /api/threads/{id}/turns?overview=true&window=32` includes the active Turn,
recent metadata and a next_before cursor. Older metadata is available through
`?window=120&before_turn=ID` (exclusive, same visible Thread, maximum 240).
Without window, existing callers retain their response. Use the transcript
cursor independently, preserving the SSE high-water ordering and checking the
view epoch after each asynchronous read. Missing dynamic states are projected
from owner-scoped Job, Media and Site stage columns only. The direct Turn route
does not rebuild the full thread. Stage durations in the graph use durable
event boundaries; no open interval gets a fabricated end. Model and associated
job durations are unions within each group and can overlap the main execution.

### Long replies and concurrent typing

While following the newest message, keep the formatted prefix mounted and
paint appended text as escaped text. Foreground bursts adapt to the time since
the previous visible text. Updates less than 60 ms apart appear immediately.
After gaps of at least 240 ms, small bursts use up to three frames at grapheme
boundaries. A 48 ms fallback cuts off the animation. Reduced motion, hidden tabs, catch-up
chunks over 512 characters and terminal snapshots skip smoothing. Reparse
Markdown after a 320 ms pause, after 1.5 to 6 seconds of sustained appends
depending on message length, or on completion. Replacements must display
immediately. Scrub the full public text before comparing prefixes so split
references and preview URLs cannot bypass filtering. Sidebar row callbacks
must use the latest committed selection and archive state.

Run `tests/browser_stream_typing.cjs` against a built UI with
`TEST_BASE_URL`. It uses synthetic SSE and a fourfold CPU slowdown. The
two-frame timing is a local rendering proxy, not end-user network latency.
Verify final rich text and draft retention alongside scroll and switch tests.

### SSE delivery

Runtime public text and model counters target 100 ms live publication.
Durable text aggregation remains five seconds with first-fragment and boundary
commits. Live notification failure must not block terminal persistence.
A terminal reader drains PostgreSQL until empty before closing. Only durable
events carry the reconnect cursor. Durable text events also identify the
transcript item, allowing the browser to skip a redundant fetch when the exact
sequence, text and visible item agree. Allow at most one skip per eight seconds.
Missing items, gaps and reconnects reconcile from the API.

Live text and model counts share a browser frame batch, with a 120 ms timer
fallback for suspended frames. User Timing measures under `conversation.sse.`
record first-text from the connection attempt, text-gap, max-gap, reconnect
downtime (one sample per successful reconnect) and commit from batch arrival
to React layout. These local bounded metrics carry no content or IDs. Gaps
can include model and tool waits. They are not network-only measurements.
Run browser_sse_delivery.cjs, browser_stream_typing.cjs, browser_turn_state_sse.cjs
and test_sse_delivery.py when changing these paths.
