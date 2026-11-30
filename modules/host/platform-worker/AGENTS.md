# Platform Worker Module Rules

- Keep durable Turn and continuation claims multi-active across replicas.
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
- Keep API request handling out of this module.
- Complete with leader failover, API-independent restart, zero-replay and real Sandbox evidence.
