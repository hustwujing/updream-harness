# Platform Worker Module Rules

- Keep durable Turn and continuation claims multi-active across replicas.
- New Turn latency uses the bounded Redis ready stream only as a wake-up hint.
  PostgreSQL state and lease fencing remain authoritative; every replica may
  observe the hint, and the periodic recovery scan must remain the loss fallback.
- Run singleton coordination only while holding the current database-fenced leader generation.
- Losing the leader lease cancels singleton loops; it must not cancel independently leased business work.
- Reattach accepted Runtime execution and preserve unknown external outcomes across process loss.
- Route every Primary Runtime stream through the shared buffer. Never ACK a
  Runtime sequence before its lease-fenced transcript transaction commits.
- Reuse attached managed files only after exact path/size/SHA-256 manifest
  comparison. Synchronize ordinary add/update/delete per path; reset-all is a
  fresh-sandbox or unsafe-manifest fallback, not a normal diff strategy.
- Persist factual environment phase/progress events under the active Turn lease;
  never ask API or browser code to infer preparation from duration.
- Artifact/Object/ProjectFile commit precedes delivery-source cleanup, and
  cleanup precedes checkpoint. A cleanup failure retains source bytes and must
  not rewrite a successful delivery outcome.
- Keep API request handling out of this module.
- Claim private-Skill URL imports by durable lease, revalidate every HTTPS
  redirect against public DNS, bound archive expansion and let delete/draft
  generation supersede late results. Never log source URLs or file content.
- Freeze only READY provider-neutral workspace mounts into new Primary Sandbox
  requests. Any miss or unsupported backend stays on CAS; never mount the user
  workspace into Child, Reviewer or Operation execution.
- Validate provider TTL, renewal, safety, keepalive, control and port-grant
  ordering at startup. A control heartbeat must renew the provider object before
  extending database authority. Authoritative NotFound converges expired
  controls; transient provider uncertainty retains ownership and retries.
- Complete with leader failover, API-independent restart, zero-replay and real Sandbox evidence.
