# Ali Same-Turn Output Handoff 206-Case Report

## Result

The runnable real-case catalog contains 206 cases. The composite report at
`.data/evidence/real-campaign/final-206-composite-0c5f174.json` records 206
successes, zero program failures and zero non-program failures. Unaffected
results retain their actual tested revisions; this is `composite_verified`.

The prior
[205-case workspace lifecycle report](ali-workspace-lifecycle-205-case-report.md)
remains the predecessor baseline.

## Defect And Fix

One Primary Turn received a user input while its first native execution was
still active. The follow-up correctly waited for a safe point, but Runtime
started a second execution and unconditionally cleared `/workspace/outputs`
even though both execution IDs belonged to the same Turn batch. The final file
survived only because the Harness found an editable work copy and republished
it.

`reset_outputs()` now treats the output batch marker as a Turn fence. Re-entering
the same batch preserves outputs and digest-bound cleanup intents; a different
Turn batch still clears both before execution. This behavior is independent of
Harness and sandbox provider.

## New Real Case

`PF05` writes a unique HTML file directly to the delivery path without a
`project/work` backup. The runner observes the first command, appends a second
user input to the same Turn, and the second native execution only verifies the
existing file. The gate requires:

- the follow-up input to become `applied` through `deferred_safe_point`;
- the final Artifact and Project File bytes and SHA-256 to match;
- the latest Runtime execution identity to include the appended input ID;
- no editable backup to be required; and
- Thread and sandbox cleanup to complete.

Current evidence is `.data/evidence/real-campaign/PF05-0c5f174.json`. The case
passed in 52.535 seconds on Runtime Code Bundle
`66cbaea0c2f341f1b3c975084d16cc003c89b88c1fdc08e4b5695b2c11f38235`.

## Affected Regression

- `R17` passed the real in-progress modification and successor delivery path.
- `PF04` passed cross-Turn batch replacement, deferred source cleanup,
  checkpoint exclusion and native continuation.
- Focused Runtime, Broker and campaign tests passed.
- Full Python gate: 1681 passed and 23 skipped on `e9be47a`.
