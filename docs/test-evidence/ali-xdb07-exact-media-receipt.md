# Ali XDB07 exact media receipt recovery

Date: 2026-12-07 (Asia/Shanghai)

Source revision: `907433280ce995f1980d759bfe730b2d05fceaf0`.

The production defect was reproduced from Thread
`d4c85189c924fbff5ac0d847466f81e0`. Three concurrent Core-to-Media Draft
commands were durably accepted. All callers raced on the first command in the
same ordered stream, so two callers returned `media_draft_delivery_pending`
although their commands were later delivered. Agent compensation used new
idempotency keys and created two real duplicate TTS Drafts.

The correction drives the ordered stream until the caller's exact `command_id`
is acknowledged. Destination commit still precedes source acknowledgement;
dependency failure remains bounded and no command is implicitly replaced.

Verification:

- Focused cross-domain, handoff, catalog and task tests: 102 passed, 3 skipped.
- Full Python gate: 1915 passed, 27 skipped.
- `XDB07`: success in 13.075 seconds on a real Ali Turn. Three concurrent
  requests all succeeded, returned exact receipts, persisted exactly three
  Drafts and produced zero duplicates.
- XDB07 cleanup left zero Core Thread rows and zero Media Draft rows.
- Deployed releases: API
  `bb894cddc5dcd81db93bf17ffcb7e00bc7c6154657442728107de615ed2da6c0`,
  PlatformWorker
  `9b6adb41be7687b432d256915d2defcc95cb3dbecf8d81e70896870f5e20e581`,
  SandboxGateway
  `d5cc94fcfa241d6e4def35bb4f5204715cb0ed970876ff4383348b3c9705d496`.

The historical five-Draft batch was not rewritten or deleted because it had
already been confirmed. The correction applies to newly prepared batches.
