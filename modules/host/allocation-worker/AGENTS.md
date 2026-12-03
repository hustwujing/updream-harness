# Allocation Worker Module Rules

- A create intent precedes the provider RPC.
- Unknown create outcomes retain capacity and reconcile the original allocation ID.
- A successful empty observation may converge UNKNOWN to ABSENT only after the
  request's frozen provisioning TTL and provider safety window. Transport or
  authorization uncertainty remains UNKNOWN.
- Do not infer absence from empty inventory, timeout or process death.
- Lease/generation fences every allocation write; reconciliation remains independently schedulable.
- Provider-specific adapters implement the common lifecycle contract without case branches.
- Optional persistent workspace providers use the generic advance/expand/gc/delete
  contract. Persist each native phase and identity before another RPC; expected
  readiness polling is informational, while unknown reconciliation remains a warning.
- Serialize operations per workspace binding. DELETING/DELETED supersedes older
  work and late provision completion cannot publish READY.
- Complete with crash points before/after RPC and provider-capacity exhaustion tests.
