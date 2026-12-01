# Ali GPU Scheduler 212-Case Report

## Result

The real-case catalog contains 212 cases. The composite report at
`.data/evidence/real-campaign/final-212-composite-1a83824.json` records 212
successes, zero program failures and zero non-program failures. Unaffected
results retain their tested revisions; the report is `composite_verified`.

The prior
[206-case same-Turn output report](ali-same-turn-output-206-case-report.md)
remains the predecessor baseline.

## Architecture

The bare-metal `gpu-scheduler` service is the only local GPU reservation
authority. It binds to `127.0.0.1:8913`, owns the independent GPU PostgreSQL
database and discovers eight physical devices through `nvidia-smi`. Consumers
authenticate over loopback and receive UUID-fenced exclusive leases.

ControlledWorker uses the service for SAM3 and CPU transcription reservations.
image-inference uses the same service for Qwen-Image-Layered and no longer uses
`.media-gpu-leases`. Device indices are resolved from the reserved UUID only at
process launch.

## Real Evidence

- `GPU01`-`GPU06`: 6/6, covering inventory, concurrent exclusion,
  idempotency/conflict, Scheduler SIGKILL recovery, cross-consumer exclusion
  and capacity recovery.
- `K08`: four audio/video Operations completed in parallel.
- `P24`: SAM3 completed through a central lease and the Child resumed.
- `K07`: artifact inspect, SAM3, Qwen image decomposition and media render
  completed in one parallel group. Image decomposition delivered ten Job
  Artifacts.
- Direct Qwen example inference delivered eleven service artifacts including
  four RGBA layers, PSD, OpenRaster, TIFF and ZIP. Its reservation was released.
- A live concurrent observation assigned Qwen and ControlledWorker different
  GPU UUIDs.

The selected policy digest is
`01c6980035a878cd53ba795dd0329769e8d9c4ae33ffc53517d67251140f8aa9`.

## vLLM-Omni Status

The policy contract includes process, `warm`, `idle_sleep` and `vllm-omni`
fields, but the deployed engines remain on-demand. vLLM-Omni 0.26 covers
Qwen-Image-Layered, while SAM3 first appears in 0.34. The matching official
vLLM 0.34 NVIDIA distribution uses CUDA 13, which requires an R580-or-newer
driver; the host NVIDIA 550 driver exposes CUDA 12.4. Therefore no older
official combination covers both deployed models on this host. No incompatible
engine was installed and no warm/sleep claim is made. A driver/runtime upgrade
plus a real engine comparison is the explicit next gate.

## Verification

- GPU-focused and deployment tests passed.
- Module inventory: 16 modules, zero boundary violations.
- Full Python gate: 1682 passed and 23 skipped.
