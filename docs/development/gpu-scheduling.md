# GPU Scheduling

## Applies to

Read this for local GPU discovery, reservation, Controlled Operations,
image-inference and future vLLM-Omni engine lifecycle changes.

## Current Bare-Metal Topology

`gpu-scheduler` is an independently restartable loopback service on port 8913.
It owns the fifth PostgreSQL authority (`gpu`) and is the only GPU reservation
writer. ControlledWorker and image-inference authenticate over loopback HTTP;
neither selects a card or uses a shared file lock.

The service discovers all local devices with `nvidia-smi`, persists UUID-based
inventory and returns exclusive fenced leases. Device indices are launch hints
only: consumers resolve the current index from the UUID before binding
`/dev/nvidiaN`, while `CUDA_VISIBLE_DEVICES` remains the UUID.

Policy lives at `SANDBOX_HARNESS_GPU_SCHEDULER_POLICY_PATH`. The deployed
policy currently uses `on_demand` process engines:

- `sam3`: one GPU, 16 GiB minimum before safety margin;
- `qwen-image-layered`: one GPU, 32 GiB minimum before safety margin;
- `audio-transcribe`: CPU-only reservation.

## Lease Contract

- Reservation identity is owner service plus Job identity/generation.
- Repeating the same request returns the same reservation; changed content is a
  conflict.
- Node generation fences renew, running and release writes.
- A reservation heartbeat runs while the consumer process is active.
- ControlledWorker cancellation signals the process runner, kills its process
  group and observed descendants, then joins the runner thread before releasing
  the exact reservation. Cancelling only the asyncio task does not stop a
  subprocess started inside `asyncio.to_thread`.
- Expiry alone never makes a GPU reusable. Inventory must also prove the UUID
  has no compute process before the scheduler releases the lease.
- Policy digest is frozen on every reservation.

## vLLM-Omni Boundary

The policy schema reserves `warm`, `idle_sleep` and `vllm-omni`, but the current
deployment does not enable them. Process engines and vLLM-Omni are equal
Scheduler adapter types: both use the same inventory, policy, reservation and
fencing authority; only their model-process lifecycle differs.

There is no older official release combination that covers both deployed model
capabilities on this host. [vLLM-Omni 0.26 documents
`QwenImageLayeredPipeline`](https://docs.vllm.ai/projects/vllm-omni/en/v0.26.0/models/supported_models/),
but [SAM3 first appears in vLLM-Omni
0.34](https://github.com/vllm-project/vllm-omni/releases/tag/v0.34.0). The 0.34
release aligns with vLLM 0.34, whose official NVIDIA wheel and image use CUDA
13. [NVIDIA requires an R580-or-newer driver for CUDA
13](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html);
this host has an NVIDIA 550 driver exposing CUDA 12.4. Do not install an
incompatible binary or claim warm replicas until the driver/runtime
prerequisite is deliberately upgraded and a real engine gate passes.

When enabled later, GPU Scheduler owns desired replica state and calls explicit
start/sleep/wakeup/stop operations; vLLM-Omni owns model loading and VRAM
mechanics. Consumers continue to request model capabilities rather than cards.
Until that gate passes, both SAM3 and Qwen-Image-Layered remain on their
verified process engines; the central reservation and recovery improvements do
not depend on vLLM-Omni.

## Completion

Run unit/PostgreSQL concurrency checks, GPU01-GPU06, real P24/K08 and K07.
Verify every reservation is released and `.media-gpu-leases` is not touched.
