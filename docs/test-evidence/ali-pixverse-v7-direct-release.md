# PixVerse V7 China API release evidence

Date: 2026-12-16. Source revision: `8cbce7a` on
`sandbox-harness-platform-parallel-ali`, pushed before deployment.

## Contract and configuration

`pixverse-v7` uses `pixverse_v7_video`, the China OpenAPI base
`https://app-api.pixverseai.cn`, and a dedicated host-only API key. The key
is stored only in the mode-0600 ignored deployment environment and is removed
from every service process except MediaWorker. The published catalog exposes
`text_to_video`, `first_frame` and `multimodal_reference`; API validation
rejects the unsupported V7 modes and invalid parameters before confirmation.
The configuration freezes the selected model and adapter on Job creation.

The selected release digests after the concurrent API and Worker rollout are:

| Component | Digest |
| --- | --- |
| API, including web distribution | `fba98ef14f83f1a6bcd22fea4f0ae8854a0ee5e368a6c742294fba5bd8bcbef0` |
| MediaWorker | `d2a7d1a7c81a929f3635684cded0fe6310538c715f4364957d65d534469678ae` |
| PlatformWorker | `badbc5b996680260787eebb73abf49142e89541c77d0b547a6fa2b24bf875125` |
| JobWorker | `8f5dcc54c065ea401e841931a22a29c9e31d0a3bf1f7259ab1689d36ace18e3a` |
| Runtime Code Bundle | `723e22b03e611c1caa69059dc682020cda4e4b41b80ec3b3c5d9a96999a504da` |
| Web distribution | `9565a744a6a82174dff8bbd69bc055ab40b07d73f1e18a4f388db0ac027adc65` |

## Verification

- Fake/contract: 99 affected Python tests passed. The clean source snapshot
  passed the full Python gate: 2000 passed, 31 skipped. The real-case catalog
  generator reported 249 runnable cases; the entire real-case catalog was not
  run for this change.
- Browser: 67 frontend tests and the immutable web build passed. In a real
  browser against the released API, the pending HappyWan video Draft showed
  both `HappyWan` and `PixVerse V7`; choosing PixVerse persisted the model and
  normalized parameters. The selector was retested after the concurrent API
  rollout. The test Draft and Thread were deleted. The public Nginx location,
  reached locally with the production Host header, returned HTTP 200 for the
  page and exposed both video models through the catalog route. Screenshot:
  `.data/evidence/pixverse-model-choice.png`.
- Real Provider: the China key passed a read-only account usage query.
  Minimum 3-second 480p text, image and image-reference jobs completed with
  accessible MP4 results. Image, video and audio assets uploaded both as
  files and by public URL. A combined image/video/audio reference task and a
  second task through the actual Adapter prepare/submit/poll path completed.
  The shared secure download path verified MP4 MIME, size and SHA-256.
- Durable platform Job: a fresh owner-scoped PixVerse text Draft was confirmed
  through the public API. MediaWorker completed the Job with one output; the
  test Thread was deleted after completion. This case was rerun against the
  later selected API release and succeeded again with one output.
- Runtime/host: API replicas report the selected release and web digest.
  MediaWorker, PlatformWorker and JobWorker loaded the selected release and
  Code Bundle digest; only MediaWorker has the PixVerse key. A fresh real
  Codex Turn completed and its Runtime telemetry, tied to that Turn ID,
  reported `resource.service.version` equal to the selected Code Bundle digest.
  Real OpenSandbox was not exercised; this deployment uses the configured
  Alibaba Sandbox backend.

PixVerse resource uploads can repeat if a Worker crashes before generation
submission. The durable Job lifecycle retains an uncertain generation outcome
and does not blindly resubmit a possibly accepted generation task.
