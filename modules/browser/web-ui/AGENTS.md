# Web UI Module Rules

- Use API public contracts and stable error codes; never infer database state.
- Base lifecycle navigation on durable API status. Thread deletion can clear the
  selection when the API returns `deletion_committed: true` or completion.
- Preserve responsive layout, accessibility labels and inspector workflow ergonomics.
- Sending must optimistically clear the accepted draft and keep the textarea
  editable while admission is pending; restore the complete draft on failure.
  Keep IME candidate confirmation distinct from a later explicit Enter.
- Polling must be visibility-aware, non-overlapping and reference-stable for an
  unchanged snapshot. Keep large optional panels out of the critical bundle
  and verify the one-click lazy-load path in browser tests.
- Private Skill management lives in the profile/scheduling/Skill account
  workspace. The editor must stack file navigation and content on phone widths,
  retain visible import/publish errors and never overflow the viewport.
  Conversation Skill packages require one explicit owner action; exact Skill
  selection applies only to the next new Turn, never an appended active input.
- Keep task mode on its separate polling page. Case selection fills local input
  and attachments and does not submit until the user acts.
- Render preparation only from API phase codes and numeric progress. Never infer
  provider waiting, checkpoint work or Project File synchronization from time or
  local browser state.
- Apply durable Turn `state` SSE payloads immediately with monotonic event-ID
  fencing. Background refresh remains authoritative convergence and must merge
  the latest overlay so an older in-flight response cannot regress the phase.
- Animate only observed cumulative model response/public character totals. Render
  public text normally and never infer or expose non-public model content.
- Show durable queue/environment phase text before the first model character;
  never render a long-lived zero-character generation placeholder.
- Preview links must come from owner-scoped port grants. Keep open/stop controls
  visible outside the Sandbox inspector while a preview service is active.
- Keep generated assets and browser caches under `.data`.
- Complete with focused Vitest, build and desktop/mobile browser evidence.
