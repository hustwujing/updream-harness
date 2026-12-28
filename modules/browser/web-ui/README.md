# Web UI

React browser application for conversations, confirmations, execution graph, files,
media/site progress, account settings and the sandbox inspector.

Task mode opens as a separate page with selectable complex fixtures, committed
progress polling, approvals, pause/resume/cancel controls and result downloads.
Its overview renders the projection's bounded task composition summary: media,
parallel/fixed work and site publication with factual counts and normalized
states. It does not infer dependencies or progress from elapsed time.

The progress tab keeps one Turn-scoped cumulative public-character
counter mounted across tool calls while visible. Harness round details animate content-free
character totals received from the API's live model-progress projection.

The top bar renders durable environment preparation phases: sandbox allocation,
Runtime configuration, checkpoint restore, and managed-file verification,
reuse, update, add and delete with bounded file/byte progress. It does not infer
these phases from elapsed time. Durable `state` SSE events update the matching
Turn immediately under a monotonic event-ID fence; background refresh merges
that overlay so a slower stale response cannot regress the visible phase.

- Build: `npm --prefix web run build`
- Artifact: `web/dist` with a configured distribution digest
- Verification: Vitest, production build and desktop/mobile Playwright checks

The active chat card times queueing from creation and execution from the
first scheduler admission (`admitted_at`). Missing admission data never
implies that execution started. The graph navigator searches the selected
component including folded children. It preserves backend dependencies,
uses a vertical layout on narrow canvases and reads from the existing graph
snapshot without a separate polling loop.
