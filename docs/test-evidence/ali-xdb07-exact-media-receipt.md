# Ali XDB07 exact media receipt recovery

Date: 2026-12-07 (Asia/Shanghai)

Service-source revision: `ffc804b`; final test/catalog revision: `ad53103`.

The production defect was reproduced from Thread
`d4c85189c924fbff5ac0d847466f81e0`. Three concurrent Core-to-Media Draft
commands were durably accepted. All callers raced on the first command in the
same ordered stream, so two callers returned `media_draft_delivery_pending`
although their commands were later delivered. Agent compensation used new
idempotency keys and created two real duplicate TTS Drafts.

The correction adds one shared Core exact-delivery primitive and uses it for
Media Drafts, batch sealing, Site Drafts, media promotion, delegated Provider
Job authorization and cancellation. Destination commit still precedes source
acknowledgement; dependency failure remains bounded and no command is implicitly
replaced.

Verification:

- Focused exact-delivery and MediaAuthority tests: 33 passed; the broader
  cross-domain/catalog gate passed 102 tests with 3 skipped.
- Full Python gate: 1916 passed, 27 skipped.
- `XDB07`: success in 0.492 seconds against the deployed production PostgreSQL
  authorities. Three concurrent requests all succeeded, returned exact
  receipts, persisted exactly three Drafts and produced zero duplicates.
- `XDB01`: success in 40.535 seconds with a real Provider output, proving exact
  delegated Media authorization and collection.
- `XDB04`: success in 43.439 seconds, proving exact cancellation propagation,
  a cancelled Media permit and zero late outputs.
- XDB07 cleanup left zero Core Thread rows and zero Media Draft rows.
- Deployed releases: API
  `f70d8fa031225d07382084ccddc727dfb1fbe34a203a2b811e9f69ad2ddc2c9e`,
  PlatformWorker
  `e745e2d3329a5bd03ef5efa70b7e67f49133dc4aa086718d6d36ffb33ef882a7`,
  SandboxGateway
  `68d4323620784ddc7a0021e0133b62d2de1739df27fe729a42cb1afb12415096`,
  JobWorker
  `82a86bf9a69da8e3343912ea70d84773ce168b8b1629a4a3d2f2943058f9c708`.

All XDB01, XDB04 and XDB07 test Threads and cross-domain rows were removed
through the durable lifecycle protocol after evidence collection.

The historical five-Draft batch was not rewritten or deleted because it had
already been confirmed. The correction applies to newly prepared batches.
