# Sandbox Runtime

In-sandbox HTTP control plane for native Harness processes, event replay, workspace,
inputs, interactions, background jobs, checkpointing and output collection.

- Entry: `sandbox_runtime.main:run`
- Credentials: short-lived Turn capability only
- Verification: Runtime bundle, client, recovery, upload and terminal tests

Normalized events are appended to a private bounded segmented journal before
streaming. The Host resumes by `execution_id` and committed sequence, then ACKs
only database-committed ranges. ACK compacts old segments; terminal journals are
removed after a short recovery retention period.

Large checkpoint restore stages fixed 1 MiB chunks under the private Runtime
state root. Chunk offsets and bytes are idempotent and may arrive out of order
under configured bounded concurrency; overlap is rejected and commit requires
gap-free coverage, total length and SHA-256 before one extraction. Runtime
startup removes abandoned staging, and sandboxes receive no object-store
credential.

Large user attachments use a separate idempotent 4 MiB chunk protocol into the
ephemeral inbox. Runtime fences writers by filename, bounds active staging,
verifies exact size and SHA-256 before atomic visibility, and retains a bounded
commit receipt so a lost chunk or commit response can be replayed. Small
attachments may still use the single-request path.

Checkpoint publication freezes an immutable Runtime snapshot before downloading.
The Host fetches bounded 1 MiB ranges with the snapshot SHA-256 and exact
Content-Range on every response, then verifies the assembled digest before
checkpoint commit. Interrupted ranges retry without replaying completed ranges;
the snapshot is deleted after collection or retained only until sandbox cleanup
if a Worker stops mid-transfer. Older Runtime releases still use the legacy
whole-file download during a mixed-version rollout.

When Host configuration includes a frozen persistent workspace binding, Primary
Runtime mirrors the exact CAS checkpoint archive under the mounted per-Thread
directory. A manifest contains only the exact SHA-256 and size; restore rejects
any mismatch and lets Host use CAS. ENOSPC/EDQUOT prunes only superseded verified
mirrors and retries once. Runtime never provisions cloud storage and receives no
storage credential. Child mode rejects persistent workspace configuration.

On a provider with lazy ProjectFS capability, managed `project/assets` and
`project/artifacts` are read-only FUSE mounts over the frozen Turn manifest.
Metadata calls are byte-free; first open verifies the complete object into a
bounded cache outside checkpoints. Explicit checkout creates a controlled work
copy and overlays later reads. Ordered publish snapshots remain durable until
Host commits their CAS/database versions and returns an exact digest ACK.

In eager mode, managed `project/assets` and `project/artifacts` expose a complete actual
path/size/SHA-256 manifest. Runtime supports idempotent per-file upload,
replacement and deletion so an attached sandbox can be synchronized without a
directory reset. Manifest truncation and any symlink/path anomaly are explicit;
the Host then chooses the safe full-reset path.

`sandbox-file` is the deterministic file-lifetime boundary. It allocates
temporary, editable or delivery paths and can copy a completed work file into
the current output batch with a deferred cleanup intent. Runtime deletes a work
source only after Host returns the matching persisted Artifact SHA-256 receipt.
It also owns ProjectFS checkout and publish; Harnesses never write the mount or
invent a checkout path.
The output marker identifies the Host Turn. Multiple native executions created
while draining that Turn's appended inputs preserve the same output batch; a
new Turn marker clears it.

Runtime CLIs are available through image entrypoints or the active signed Code
Bundle. Codex command execution uses a frozen shell environment with the
Runtime-managed CLI path and short-lived capability file path explicitly set;
raw capability values remain filtered. Verification must execute command
discovery through Codex's real command shell, not only inspect Runtime's
`os.environ`.

`sandbox-media prepare` creates only a draft and uses a canonical deterministic
default idempotency key, so an identical retry cannot duplicate a Draft after an
ambiguous cross-domain handoff. `sandbox-media commit` seals the complete Turn
batch; only the sealed batch is exposed as one user confirmation action.

For a standalone task-mode Primary, `sandbox-progress` publishes a bounded
structured public activity and `sandbox-job` accepts a bounded `public_title`
for each JobGroup. Runtime rejects progress publication from ordinary chat and
Child executions. These fields may contain user-facing business wording only,
never reasoning, commands, internal IDs or diagnostic detail.

Temporary preview servers start with `sandbox-preview start --port PORT` and
end with `sandbox-preview stop JOB_ID`. The CLI verifies HTTP readiness and a
public listener. Only a declared service with a
persisted stop request and supervisor-confirmed exit resolves as `stopped`;
ordinary cancellation and unexpected service exit remain failures.
For a user-facing live preview, the Harness waits on a `sandbox-interact`
preview-complete question while the service runs, then stops it after the user
responds. The browser uses the existing owner-scoped port grant and proxy.
A misclassified listening task is terminated at Harness completion and fails
fast instead of holding the Turn until timeout.

A foreground CLI question can outlive a native Codex turn when its shell
yields. After the runner verifies the same thread by resuming it, Runtime
holds the original input open for outstanding local interaction replies.
The existing idle deadline, runner exit and cancellation bound this wait.
Only delivered replies are passed as user input to the verified session.
The continuation ID stays private to Runtime. Native approval RPCs retain
their own delivery path and the original message is never replayed.

### Chat titles

For a primary chat with a browser-generated title the worker can request one
short topic in the first public model output. Runtime splits this optional
prefix across streaming boundaries and journals a separate `thread_title`
event. Core verifies the active execution, Turn lease and title eligibility
before updating the owner-scoped thread. An explicit custom title, a task,
a child execution and internal continuations are excluded. The chat list
reconciles the live update on reload. No separate completion or background
processing of prior conversations is required.
