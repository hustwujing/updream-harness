# Task Projector Module Rules

- PostgreSQL business rows and `projection_generation` are authoritative.
- A dirty claim is never deleted before the matching generation is present in Redis.
- Redis writes are generation-CAS fenced; a late process cannot replace a newer projection.
- Projection JSON is bounded public data and never contains raw tool arguments, output or diagnostics.
- All processes are peers and claim with `SKIP LOCKED`; do not add a leader or bulk rebuild scan.
- Complete with generation-race, process-loss, Redis-loss and signed external polling evidence.
