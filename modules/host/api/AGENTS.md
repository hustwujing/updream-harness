# API Module Rules

- Keep browser identity, owner checks and public error mapping at the API boundary.
- Preserve one-active-Turn serialization and Broker lease/generation fencing.
- Do not query Media or Sites tables through a Core session.
- Pending registration/archive/delete operations return durable operation IDs.
- Signed task routes bind every task and file to the mapped
  `(appid, extern_user_id)` owner. Task polling exposes committed state.
- The task page does not open chat SSE. Its bounded progress comes from
  an owner-scoped Redis projection derived from PostgreSQL and may expose public
  Agent text, content-free model counters and semantic tool/Job state only.
  Cache hits and nonce replay protection must not query PostgreSQL. Cache miss
  returns `202` and marks one durable dirty generation; never synchronously
  rebuild or expose tool arguments, output or raw diagnostics.
- Sandbox cleanup must confirm provider absence before capacity release.
- Private Skill CRUD and downloads are authenticated-owner scoped. Never return
  object references; enforce bounded file/ZIP admission and persist URL import
  intent before external fetch. Publication creates immutable versions only.
- SSE may overlay owner-checked Redis live text, but reconnect correctness and
  terminal closure remain anchored to PostgreSQL committed cursors.
- Complete with focused API/Broker tests, frontend tests/build and live health evidence.
