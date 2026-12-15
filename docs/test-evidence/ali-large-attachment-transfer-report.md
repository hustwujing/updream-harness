# Ali large attachment transfer evidence

Date: 2026-12-15 (Asia/Shanghai)

## Incident

Turn `de4ba95adb23442dbd5cfc266aa330ad` failed before Harness execution while
materializing a 35,719,156-byte MOV attachment. The browser upload and immutable
object commit had succeeded, but Host sent the entire object to Runtime in one
HTTP PUT. Ali ingress reset four identical attempts with `ReadError` after
roughly 75–93 ms. The 17,408,494-byte image had not yet been transferred and no
Provider or model side effect began.

## Released fix

- API release: `e561cbe391818218ad1c4e5b1896eabe743550267c2ced416b1ff89107d58ddf`
- PlatformWorker release: `ba2d0eef2be5785248484149caa6d9b27dbab7dae71ea4509b3c04289f9f5197`
- JobWorker release: `a4eb7ef529c1678191fb5d5d64d426669758dd47352fc197289b5b02c8827c4f`
- Runtime Code Bundle: `f8bd8c6148ae3762afd04ef9191ed805edd360fe307f7518a540db40a8800c56`

Attachments larger than 4 MiB now use bounded idempotent chunks. Runtime fences
writers by inbox filename, bounds staging, verifies the complete size/SHA-256,
and atomically exposes the file only after commit. Lost chunk and commit replies
are replay-safe. Small attachments retain the existing single-request path.

Pre-execution transport failures now persist stable code
`attachment_transfer_failed` and tell the user that Agent/Provider work did not
start, rather than exposing transport exception class `ReadError`.

## Verification

- 191 affected Runtime, Broker, public-error and catalog tests passed.
- The unit transport rejected every request body above 4 MiB and dropped the
  first successful chunk and commit replies; exact content still committed once.
- `AT01` passed on real Ali in 48.11 seconds. A 41,943,163-byte deterministic
  attachment reached a real Codex Runtime, which reported exact SHA-256
  `f61093c296b314aaca31963f5f3e4f062ab1add99497ea50b06b90bf585505a4`.
- Both API replicas and the PlatformWorker/JobWorker recovered after SIGKILL.

The original failed Turn was not replayed. Its attachments remain immutable in
object storage; retry requires a new user Turn so execution identity and side
effects remain explicit.
