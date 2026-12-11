# Private User Skills

## Applies to

Use this guide for owner-authored Skill CRUD, file/ZIP/URL import, immutable
publication, Turn binding, Runtime materialization, `sandbox-skill`, deletion or
private-Skill UI changes. Repository-owned signed Skills continue to follow
[Skill and Runtime Image Lifecycle](skill-and-image-lifecycle.md).

## Authority and isolation

Core PostgreSQL owns `user_skills`, drafts, immutable versions, files, durable
imports, Turn bindings and usage receipts. Every public lookup starts with the
authenticated `owner_id`; foreign identities return 404. Browsers and sandboxes
never receive object-store references or credentials. Content-addressed bytes
may be physically deduplicated, but authorization is always through an
owner-scoped Skill/File identity.

Published versions are immutable. Editing clones the active version into one
mutable draft. Publication verifies `SKILL.md`, paths, syntax, counts, sizes and
content digests before atomically switching `active_version_id`. A normal new
Turn on the same Thread freezes the user's current active versions. Internal
Job/Media/task continuations copy their source Turn bindings so a running task
cannot change workflow halfway through.

Deletion immediately hides the Skill and prevents new bindings. Existing Turns
retain the frozen version. A late URL-import result cannot reactivate or mutate
a deleted or generation-changed draft. Physical rows and objects are removed
only after the recovery window and after no Turn binding remains.

## Import boundary

- Direct files and ZIP bodies use bounded API admission and immutable object
  storage. ZIP parsing rejects traversal, absolute paths, links, devices,
  encrypted members, nested archives, duplicate/case-conflicting paths, extreme
  compression ratios and configured count/size limits.
- Public URL import is a durable `user_skill_operations` row. PlatformWorker
  claims it with `SKIP LOCKED` and a lease. Every redirect is HTTPS-only and
  every DNS result must be public; no cookies, authorization headers or user
  credentials are forwarded. Process loss retries the same operation identity.
- Python is parsed and compiled but never executed during import/publication.
  Startup hooks, package archives and native binaries are forbidden. Runtime
  package installation is not a private-Skill capability.

## Runtime effect

Host computes one canonical manifest digest before reading object bytes. A
reused Runtime with the same digest is a cache hit: no object-store read and no
file transfer. A changed digest streams bounded files, verifies every SHA-256
and atomically replaces only the private `user--<slug>` overlay. Global signed
Skills remain separately managed and cannot be shadowed.

Every Turn receives a structured private-Skill binding frame, including active
and revoked versions, so a resumed native Harness cannot rely on an older
version remembered from the same sandbox. `sandbox-skill use` verifies the
complete frozen directory and persists `user_skill_used`; `sandbox-skill run`
does the same before starting one `.py` script in an isolated Python process
group. Scripts run as the ordinary sandbox user and inherit only that Turn's
short-lived capabilities. They cannot grant network, Provider, secret or
dependency authority.

Explicitly selected bindings use mode `required`. A standalone Task cannot
complete without their usage receipts; an ordinary chat Turn fails with stable
code `required_user_skill_not_used`. Default-enabled bindings use mode `auto`:
the Primary Harness may decide they are irrelevant.

## UI and progress

Private Skill management lives inside the existing account panel and reuses the
main product's type scale, neutral palette, controls, borders and responsive
breakpoints. The editor becomes a full-width account subpage. At 390 CSS pixels
the file tree and editor stack vertically, remain within the viewport and use
safe-area padding. Browser actions always surface success or a recoverable
error.

Environment progress uses the durable `restoring_user_skills` phase with exact
file and byte counts. It appears before model output in both chat and task mode.
No Skill content, source URL, script arguments or object identity is projected.

## Completion checks

- Owner isolation, immutable versioning, registration owner migration and
  delete/restore tests.
- ZIP traversal/link/bomb/startup-hook rejection and public-HTTPS SSRF tests.
- Runtime global/private coexistence, digest cache hit, tamper rejection,
  usage receipt and required-Skill completion gates.
- PostgreSQL schema and concurrent import claim/recovery tests.
- Frontend unit/build plus desktop and 390px browser screenshots.
- `USK01` real Codex/Ali execution and `USK02` PlatformWorker SIGKILL URL-import
  recovery. Preserve actual revision, Runtime Bundle and cleanup evidence.
