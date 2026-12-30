# Vela · Client API

See [Internal Task API](internal-task-api.md) for signed application requests
and the standalone task mode.

Authenticated browser users manage owner-private Skills through
`/api/user-skills`: create, edit draft files, import files/ZIP/public HTTPS,
publish immutable versions, activate history, enable, disable, delete and
restore. Disabled Skills remain visible and editable but are excluded from new
Turns; deleted Skills leave normal lists. Turn creation
accepts optional `user_skill_ids`; omission resolves the user's default-enabled
set, while an explicit list freezes required bindings. See
[Private user Skills](development/private-user-skills.md).

`POST /api/artifacts/{artifact_id}/install-user-skill` accepts only an
owner-scoped `.skill.zip` Artifact, revalidates its bounded content and creates
v1 or the next immutable version for the same slug. Exact retry is idempotent.

## Durable Thread Pause

- `GET /api/threads/{thread_id}/pause` returns the Thread control generation and all pause participants.
- `POST /api/threads/{thread_id}/pause` durably closes the scheduling fence and begins safe-point checkpointing.
- `POST /api/threads/{thread_id}/resume` requeues only paused Harness Jobs and re-enables continuation delivery.
- `POST /api/threads/{thread_id}/stop-all` remains destructive hard cancellation and is not resumable.

While a Thread is `PAUSING`, `PAUSED`, or `RESUMING`, new business Turns are rejected with `thread_paused`. The UI resumes the Thread before submitting the user's next message.

The routes below are implemented by `src/sandbox_harness/app.py`. Every resource
route is scoped to the signed browser owner; foreign resources return 404.

## Service and catalog

```text
GET /api/health
GET /api/session
GET /api/catalog/harnesses
```

`GET /api/session` reports ingress, whether account authentication is required,
and the current account when present. WJ ingress requires login; direct
ingress may continue with its signed anonymous browser owner.

## Account authentication

```text
POST /api/auth/login
POST /api/auth/logout
POST /api/auth/register
POST /api/auth/profile
POST /api/auth/change-username
POST /api/auth/change-password
```

Direct ingress supports registration and migration of anonymous work. WJ
requires an existing account and forbids registration and username changes.
Usernames are 3–64 characters and start with an ASCII letter or digit. After
normalization, only ASCII letters, digits, dot, underscore and hyphen are
allowed. Email addresses are unsupported. Registration and authorized edits
return HTTP 422 with `invalid_username` on normalization failure. Login keeps
the generic credentials error. Username and password changes require the
current password. A password change revokes other account sessions.

Registration and new passwords accept 8–256 Unicode code points. Login and
current passwords accept 1–256. Passwords are neither trimmed nor normalized.
Length violations return HTTP 422 with `invalid_password`,
`invalid_login_password` or `invalid_current_password`. An authenticated edit
with the wrong current password returns HTTP 401 with `current_password_incorrect`.
Account validation responses contain a stable code and never echo submitted data.

## Threads

```text
POST   /api/threads
GET    /api/threads?archived=false|true
GET    /api/threads/{thread_id}
POST   /api/threads/{thread_id}/read
POST   /api/threads/{thread_id}/archive
POST   /api/threads/{thread_id}/unarchive
DELETE /api/threads/{thread_id}
```

Creating a Thread freezes its Harness. A Turn may choose another configured
model/reasoning level for that Harness, but switching Harness requires a new
Thread. Deletion rejects nonterminal work. Once the deletion decision commits,
the Thread disappears from both lists and from the Thread detail endpoint.
The delete endpoint and lifecycle polling expose `deletion_committed: true`
on the pending operation while cleanup finishes. Retrying the delete during
that period returns the same operation. Durable records are removed after
sandbox cleanup has confirmed absence.

The read endpoint acknowledges only the exact latest `COMPLETED` Turn shown to
the browser; a stale request cannot consume a newer unread marker.

Archiving rejects a Thread with nonterminal work and removes any retained
sandbox before returning. Archived Threads are excluded from the default list,
remain owner-scoped and readable, and reject creation of a new Turn until they
are unarchived.

## Turns, inputs and transcript

```text
POST /api/threads/{thread_id}/turns
GET  /api/threads/{thread_id}/turns
GET  /api/threads/{thread_id}/items?after=&limit=
GET  /api/turns/{turn_id}
POST /api/turns/{turn_id}/cancel
POST /api/turns/{turn_id}/inputs
GET  /api/turns/{turn_id}/inputs
```

Turn creation accepts `start`, `queue` and `steer` in the request model, but an
actual steer is delivered through the active Turn's `/inputs` endpoint;
`steer` on the creation endpoint is rejected. Each create/input request has an
idempotency key. A transport loss after input submission records `unknown`
instead of automatically replaying it.

The API derives `network_access` from the authenticated principal rather than
the request body. A valid account Session freezes `public`; an anonymous direct
submission freezes `restricted`. The returned Turn exposes the frozen
value, and an idempotency-key replay through a different ingress is rejected.

## Events

```text
GET /api/turns/{turn_id}/events?after=       # SSE
GET /api/turns/{turn_id}/events/history?after=&limit=
```

SSE event names are the values of `domain.EventKind`, including text, step,
tool, artifact, warning/error, waiting, done and state events. The server honors
both `after` and `Last-Event-ID`, reads PostgreSQL first, uses Redis only to wait
for new data and closes after terminal state once rows are drained.

## Interactions and background jobs

```text
GET  /api/threads/{thread_id}/interactions
POST /api/interactions/{interaction_id}/respond
GET  /api/turns/{turn_id}/background-jobs
POST /api/turns/{turn_id}/background-jobs/{job_id}/cancel
```

Interaction responses are execution-bound and idempotent. Background jobs are
Runtime-supervised processes belonging to the active execution.

## Uploads, artifacts and project files

```text
POST   /api/uploads?name=&mime=
POST   /api/uploads/{prepare,part,complete}?digest=&size=&name=&mime=
GET    /api/threads/{thread_id}/items/{item_id}/attachments/{position}?inline=&preview=
GET    /api/artifacts/{artifact_id}?inline=
GET    /api/threads/{thread_id}/project-files
POST   /api/threads/{thread_id}/project-files?path=&mime=
GET    /api/threads/{thread_id}/project-files/history?path=
GET    /api/turns/{turn_id}/project-files
GET    /api/project-files/{file_id}?inline=
POST   /api/project-files/{file_id}/rename
POST   /api/project-files/{file_id}/restore
GET    /api/project-file-versions/compare?left_id=&right_id=
DELETE /api/project-files/{file_id}
```

The browser and signed task upload routes accept opt-in `reuse=1` on
`prepare` and `complete`. If preparation returns `{"reusable":true}`, send
an empty completion with the same parameters. It rechecks the authenticated
owner and returns the usual attachment or project file. On
`{"reusable":false}` at completion, restart without reuse. Ordinary multipart
completion must omit the flag. A preparation response with `fallback:true`
uses the full body upload route. File names may change across receipts.

Uploads and downloads enforce ownership, safe names/paths, byte limits and
content-addressed integrity. Inline rendering is limited to approved media/text
types and uses a sandboxing Content-Security-Policy.

The chat attachment route uses the zero-based position in the user message's
`payload.attachments` array. It works for original and appended messages before
sandbox execution. The default response downloads the original. Use `inline=true`
for an inline stream or `preview=true` for a presentation converted to PDF.
Unknown, internal or foreign messages and invalid positions return 404.

## Media generation and reference uploads

```text
GET    /api/catalog/media
POST   /api/threads/{thread_id}/media/reference-uploads
POST   /api/media/reference-uploads/{upload_id}/complete
POST   /api/threads/{thread_id}/media/drafts
GET    /api/threads/{thread_id}/media/drafts
PATCH  /api/media/drafts/{draft_id}
POST   /api/media/drafts/{draft_id}/confirm
POST   /api/media/drafts/{draft_id}/cancel
GET    /api/threads/{thread_id}/media/jobs
GET    /api/media/jobs/{job_id}
POST   /api/media/jobs/{job_id}/cancel
```

Reference upload creation accepts `name`, `kind`, `mime`, `size` and `sha256`.
It returns a 15-minute `PUT` URL plus required headers, a stable `object_key`
and public URL. The caller uploads exactly once and then calls `complete`.
Completion checks the owner, ticket expiry, BOSS metadata, byte count, SHA-256,
actual media type and decodability before registering a ProjectFile. A repeated
PUT may return 412 because reference object keys are immutable; completion may
still succeed when the existing object matches the ticket.

Draft `generation_mode` and `references` are validated before confirmation.

### Approval version

Browser confirmation requests require an `X-Draft-Version` header with the
64-character lowercase hex version of the content displayed to the owner.

| POST route | Version source |
| --- | --- |
| `/api/job-group-drafts/{draft_id}/confirm` | Job draft `request_digest` |
| `/api/media/drafts/{draft_id}/confirm` | Media draft `request_digest` |
| `/api/turns/{turn_id}/media/drafts/confirm` | Shared `batch_digest` from the thread media draft list |

Any member edit invalidates approval for the entire batch. Missing, malformed
or stale versions return HTTP 409 `draft_digest_conflict`. Reload the card and
ask the owner to review again. Never retry automatically with the new version.
Signed task actions retain their existing body version and do not use this
header. The repository compares the version under row locks before creating
jobs. The UI and API must roll out together. A cached old client needs a page
refresh before confirming. Previous batch versions may expire once on upgrade
because membership now uses stable ID order.
References identify a managed ProjectFile by ID or path and provide only a
role/usage. Callers cannot provide Provider URLs or Ark Asset IDs.

## Static interactive sites

```text
GET  /api/threads/{thread_id}/sites/drafts
POST /api/sites/drafts/{draft_id}/confirm
POST /api/sites/drafts/{draft_id}/cancel
GET  /api/threads/{thread_id}/sites/jobs
GET  /api/sites/jobs/{job_id}
POST /api/sites/jobs/{job_id}/retry
GET  /api/threads/{thread_id}/sites
POST /api/sites/{project_id}/versions/{version_id}/activate
POST /api/sites/{project_id}/unpublish
GET  /sites/{slug}/{path}
```

The Runtime prepares a tar through the Turn-scoped `POST /v1/sites/drafts`
Gateway capability. Preparation validates and stores a draft only. Browser
confirmation creates the asynchronous Job. Public reads resolve only the
current active immutable version, support byte ranges and ETags, set no
application Cookie and sandbox HTML scripts away from the application origin.
Transient deployment failures retry automatically. After bounded exhaustion,
the Job exposes `retryable=true`, an actionable `error_detail`, and the
owner-scoped retry endpoint resumes the same immutable draft.

## Sandbox inspector

```text
GET    /api/threads/{thread_id}/sandbox
POST   /api/threads/{thread_id}/sandbox/restore
GET    /api/threads/{thread_id}/sandbox/files
GET    /api/threads/{thread_id}/sandbox/file
PUT    /api/threads/{thread_id}/sandbox/file
GET    /api/threads/{thread_id}/sandbox/processes
POST   /api/threads/{thread_id}/sandbox/processes/{pid}/stop
GET    /api/threads/{thread_id}/sandbox/ports
GET    /api/threads/{thread_id}/sandbox/audit
GET    /api/threads/{thread_id}/sandbox/managed-changes
POST   /api/threads/{thread_id}/sandbox/takeover
POST   /api/threads/{thread_id}/sandbox/release
POST   /api/threads/{thread_id}/sandbox/terminal-ticket
WS     /api/threads/{thread_id}/sandbox/terminal
POST   /api/threads/{thread_id}/sandbox/ports/{port}/grant
ANY/WS /api/sandbox-preview/{grant_id}/{path}
```

Release accepts `managed_action` as `discard`, `preserve_work` or
`save_versions`. When managed files differ and no action is supplied, it returns
`409 managed_files_modified` while retaining exclusive control.

## Runtime API

The in-sandbox Runtime API is private to `RuntimeClient`; it includes configure,
checkpoint restore/save, attachment/project materialization, Turn start/resume,
input, interaction, background job, cancel, diagnostics and artifact endpoints.
It is not a browser API and must not be exposed through nginx.

## Conversation overview

GET `/api/threads/{thread_id}/turns` remains a list by default. With
`overview=true`, it returns `turns`, a compact latest transcript `page`
(rows and revisions using X-Transcript-Base), and nullable `resume`
(turn_id and after for event replay). The item limit defaults to 121 and
is clamped to 1–240. Replay may overlap the page.

GET `/api/threads/{thread_id}/workspace/controls` groups interactions, pause
and files. GET `/api/threads/{thread_id}/workspace/panels` returns groups,
waits, mediaDrafts, mediaJobs, siteDrafts, siteJobs and sites. Both require
owner visibility. Missing keys indicate failed reads. Keep previous values
and block input while any control is unavailable.
