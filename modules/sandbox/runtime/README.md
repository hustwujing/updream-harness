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

Managed `project/assets` and `project/artifacts` expose a complete actual
path/size/SHA-256 manifest. Runtime supports idempotent per-file upload,
replacement and deletion so an attached sandbox can be synchronized without a
directory reset. Manifest truncation and any symlink/path anomaly are explicit;
the Host then chooses the safe full-reset path.

`sandbox-file` is the deterministic file-lifetime boundary. It allocates
temporary, editable or delivery paths and can copy a completed work file into
the current output batch with a deferred cleanup intent. Runtime deletes a work
source only after Host returns the matching persisted Artifact SHA-256 receipt.
The output marker identifies the Host Turn. Multiple native executions created
while draining that Turn's appended inputs preserve the same output batch; a
new Turn marker clears it.

Runtime CLIs are available through image entrypoints or the active signed Code
Bundle. Codex command execution uses a frozen shell environment with the
Runtime-managed CLI path and short-lived capability file path explicitly set;
raw capability values remain filtered. Verification must execute command
discovery through Codex's real command shell, not only inspect Runtime's
`os.environ`.
