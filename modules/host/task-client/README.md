# Task Client

Independent example B-side backend and page for exercising the signed Ali task API.
It holds one provisioned app credential, signs every upstream request, injects the
required external user ID and serves the shared task-mode web bundle.
The page loads task history in bounded cursor pages and refreshes loaded active
statuses through one Redis-backed batch endpoint while it is visible.
Artifact preview stays on the signed task API path; the browser receives no
object-store URL or Ali browser Session.
Task attachments expose per-file upload state and use bounded three-way
concurrency; validation and request failures remain visible beside submission.
The task detail page also opens the original sanitized Execution Graph through
task-scoped signed proxy routes, loading it only while the developer modal is open.

- Entry: `updream_task_client.main:run`
- Databases: none
- Upstream: signed `/internal/v1/tasks` REST only
- Verification: signature, external-user isolation, polling, actions and responsive browser flow
