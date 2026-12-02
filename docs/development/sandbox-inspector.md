# Sandbox Inspector Development

## Applies to

Read this before changing live sandbox overview, files, processes, metrics,
terminal, port preview, takeover, release or inspector recovery.

## Ownership and data flow

The browser never receives a provider endpoint or provider credential.
`SandboxInspector` owner-checks the Thread and relays through the provider-neutral
Runtime contract:

```text
Browser -> owner-scoped API/WebSocket -> SandboxInspector
        -> Runtime /v1/inspect/*       -> safe live inspection
        -> Runtime /v1/pty/*           -> terminal relay and bounded replay
        -> provider port endpoint      -> private preview relay
```

The logical Thread workspace remains authoritative. A live Sandbox is an
attachment that can be deleted and restored from `threads.checkpoint_ref` plus
managed ProjectFiles.
Observer restore prepares the signed Runtime code/content bundles before
checkpoint or managed-file restoration. `RuntimeClient.prepare` shares bundle
activation with execution configuration but does not install a capability,
configure a model or grant terminal control. Existing live sandboxes are returned
without activation or interruption. Failed or cancelled preparation retires the
newly acquired sandbox through the Pool cleanup path.
Managed files stream from the object store to Runtime with declared size and
digest verification; takeover/restore never materializes a full valid file in
API memory.

## Protected boundaries

- File inspection exposes only `project`, `inbox` and `outputs`. It rejects
  absolute paths, `..` and symlink traversal.
- Inline editing requires `user_controlled` state and excludes managed
  `project/assets` and `project/artifacts` paths.
- Release compares managed files by path, size and SHA-256. Drift requires an
  explicit discard, preserve-to-work or save-as-version decision. Expiry uses
  preserve-to-work before restoring managed files.
- A Sandbox created from a pre-manifest Runtime may return 404 for the manifest
  endpoint during a rolling deployment. Release records
  `managed_manifest_unavailable` and retains the legacy checkpoint behavior so
  an existing user-controlled Sandbox cannot become stranded.
- Process results omit argv and environment. Telemetry and audit records never
  include terminal input/output or file content.
- File listing returns direct children for lazy tree expansion. Workspace disk
  usage is a content scan; `disk_total=0` with `disk_limited=false` means no
  Sandbox disk resource limit is configured and must not be rendered as zero
  capacity or a filesystem sentinel total.
- Ports below 1024 and Runtime, provider-management, Gateway and proxy ports are never
  previewable. A grant is owner-, Thread-, Sandbox- and expiry-bound. Every
  proxy resolution revalidates the Sandbox's current Thread metadata; browser
  close/unmount revokes the grant.
- Preview grants return an application-base-relative URL. Browser links resolve
  from the grant ID under the current app base so a prefixed nginx/FRPC ingress
  cannot redirect the preview to the domain root.
- An active Turn with a durable Sandbox handle may retry a transient provider
  lookup during grant creation. Final errors distinguish missing ownership,
  preparation, provider-confirmed absence and provider unavailability; they do
  not claim the Sandbox is stopped merely because a lookup failed.
- While a Turn is active, API resolves its owner-scoped durable Sandbox handle
  to show listening ports and validate a preview grant. This uses the same
  grant and proxy path as a user-controlled Sandbox; the grant becomes invalid
  when that active Turn and Sandbox ownership end.
- A terminal ticket is HMAC-signed, short lived and bound to owner, Thread,
  Sandbox and PTY session. The browser connects only to the host WebSocket.
- A user-controlled capability permits public proxy access according to account
  policy but has no model or Provider route.
- The Runtime account name is configured by
  `SANDBOX_HARNESS_SANDBOX_USERNAME` (default `updream`) while UID/GID stay at
  `10001`. Terminal layout changes must retain the same PTY and replay cursor.

## Takeover lifecycle

```text
observer -> user_controlled -> releasing(starting -> managed_resolved -> checkpointed -> revoked) -> observer
```

Takeover cancels an active Turn when explicitly requested and waits for normal
cleanup before acquiring the Sandbox. `Broker.submit`, archive and delete reject
while control is active. Release deletes the PTY, writes a checkpoint, revokes
the capability and schedules normal attached-Sandbox expiry. If Runtime was
killed, release deletes the broken Sandbox, revokes access and converges using
the previous checkpoint with `checkpointed=false`.

`sandbox_controls` survives API failure. Startup orphan reconciliation protects
all unfinished controls, including expired rows; the Inspector expiry loop then
checkpoints/releases them. Runtime owns bounded PTY replay by byte offset, so
terminal output is not duplicated into PostgreSQL or Redis.

Control uses an idle lease. Authenticated Workbench status/file/process/port
activity and live terminal traffic renew it; closing the Workbench stops
renewal. Expired state is never reported as active. `releasing` rows are scanned
immediately regardless of expiry and resume from their persisted action/phase;
takeover cannot replace an unfinished release generation.
Checkpoint transport, object-write or database failure remains at
`managed_resolved`, retains the attached Sandbox/capability and is retryable.
Only a definitively missing Sandbox advances to `checkpoint_unavailable`; the
user must explicitly confirm release with the previous checkpoint before the
capability is revoked and the control row is removed.

Normal PTY exit is terminal and never reconnects automatically. Transient
disconnect uses bounded exponential retries; authorization/expired-control
closes stop immediately. The user explicitly creates a new terminal afterward.
Workbench polling retains last-known-good rows with per-slice stale/error/last
success state and clears warnings after successful convergence.

## Required checks

- Owner isolation and schema lifecycle for controls, grants and audit events.
- Runtime path/symlink boundaries and managed-file write rejection.
- Terminal ticket tamper/expiry and Runtime replay after browser/API disconnect.
- Active-Turn cancellation before takeover; Turn submission blocked during
  control; release checkpoint and broken-Runtime convergence.
- Private port ownership, blocked ports, HTTP assets and WebSocket forwarding.
- Desktop/mobile browser layout with no overflow or page errors.
- Real provider restore, PTY, process, metrics, port preview and API SIGKILL.
- Managed-file modified/missing/untracked detection and every release decision.
- ProjectFile replacement during an active Turn cannot change its frozen input
  snapshot; an empty snapshot remains frozen after later uploads.
