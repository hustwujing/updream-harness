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

Disabling keeps the Skill manageable but excludes it from new Turn bindings;
re-enabling restores availability without creating a version. Deletion immediately
hides the Skill and prevents new bindings. Existing Turns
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
  package installation is not a private-Skill capability. Safe arbitrary
  resource suffixes and nested folders are retained so `assets/`, `references/`,
  `scripts/` and domain-specific directories do not need a central MIME list.

## Conversation creation and updates

The ordinary chat surface is the lightweight authoring entry point. A user may
ask the Primary Harness to create a personal Skill or attach source files. The
signed global `skill-creator` builds the standard folder and Runtime's
`sandbox-skill audit` checks Python for sandbox-incompatible interactive input,
developer-machine paths and runtime package installation. The Harness adapts
source Python into argument-driven `scripts/` entries, verifies it, and uses
`sandbox-skill pack` to publish one `.skill.zip` Artifact.

The Artifact card has one explicit **保存到我的 Skill** action. Host revalidates
the bounded archive, frontmatter, paths, syntax and object digests; the Sandbox
cannot write the owner library directly. A new slug creates v1. Saving a changed
package with the same slug atomically creates and activates the next immutable
version, while exact retry is idempotent. Prior versions remain available for
rollback in the personal center.

The composer can freeze selected private Skills into the next Turn. This is the
path for conversational edits of a non-default Skill: the Agent sees only that
selected immutable version, not the owner's entire library. A running Turn
cannot change its Skill set through appended input.

The chat composer also lists the owner's published Skills and drafts with a
delete action. The browser asks for confirmation and calls the authenticated
authenticated `DELETE /api/user-skills/{skill_id}` route. API derives the owner
from the account Session, and Core checks the same owner under the Skill row
lock before marking it deleted. Foreign Skill IDs return 404; deletion removes
the Skill from future selections while existing Turns keep their frozen version.

Natural-language enable, disable and deletion use the signed `sandbox-skill
enable-request SLUG`, `disable-request SLUG` and `delete-request SLUG` Runtime
tools. They publish an approval interaction for the exact action and slug; the
chat card renders both from the structured request instead of the Harness prompt.
When the authenticated owner approves, Core checks the Thread owner, Skill owner,
and Skill identity/generation frozen when the interaction was recorded. The
approval and state transition commit in one Core transaction. Rejecting the card
preserves the Skill. A stale generation refuses the operation so an updated Skill
is not changed by an old approval. Runtime receives
the approved response through the existing idempotent interaction protocol.
If the deleted Skill was explicitly selected for this Turn, its approved delete
interaction satisfies the Turn's required-Skill gate without recording a false
usage receipt. The current Turn may complete while its frozen files remain
available until Runtime cleanup.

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

Private Skill management is one section of the account workspace beside account
profile and scheduling. Desktop uses persistent section navigation and an
independent content pane; mobile uses a compact three-section top navigation.
The Skill editor is a second-level page. At 390 CSS pixels the file tree and
editor stack vertically, remain within the viewport and use safe-area padding.
Browser actions always surface success or a recoverable error.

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
- `USK01` real Codex/Ali execution, `USK02` PlatformWorker SIGKILL URL-import
  recovery, and `USK03` real conversational create/update with incompatible
  Python adaptation. Preserve actual revision, Runtime/Content Bundles and
  cleanup evidence.
