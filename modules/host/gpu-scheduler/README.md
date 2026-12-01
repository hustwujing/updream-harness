# GPU Scheduler

Single-node GPU inventory, policy and lease authority for ControlledWorker,
image-inference and future vLLM-Omni engines.

- Entry: `sandbox_harness.services.gpu_scheduler.gpu_service:run`
- Bind: loopback HTTP only
- Authority: independent GPU PostgreSQL database
- Policy: frozen YAML selected by `SANDBOX_HARNESS_GPU_SCHEDULER_POLICY_PATH`

The service selects physical GPUs by UUID and returns fenced reservations. It
does not execute model code. Consumers remain responsible for their process,
artifacts and business lifecycle.
