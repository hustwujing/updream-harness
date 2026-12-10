# GPU Scheduler

Single-node GPU inventory, policy and lease authority for ControlledWorker,
image-inference and future vLLM-Omni engines.

- Entry: `sandbox_harness.services.gpu_scheduler.gpu_service:run`
- Bind: loopback HTTP only
- Authority: independent GPU PostgreSQL database
- Policy: frozen YAML selected by `SANDBOX_HARNESS_GPU_SCHEDULER_POLICY_PATH`

The GPU database carries a versioned schema identity and fails closed on drift.
Legacy unversioned deployments require the explicit `migrate_gpu_schema.py`
migration; service startup never creates or alters tables implicitly.
Structured inventory and reservation payloads are JSONB on PostgreSQL while
the repository preserves its canonical JSON-string contract.

The service selects physical GPUs by UUID and returns fenced reservations. It
does not execute model code. Consumers remain responsible for their process,
artifacts and business lifecycle.
