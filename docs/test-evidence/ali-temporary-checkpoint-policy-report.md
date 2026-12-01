# Ali Temporary Checkpoint Policy Report

## Result

Runtime file-lifetime guidance now sends reproducible verification scripts,
decoded buffers, debug renders, comparisons and diagnostics to paths allocated
with `sandbox-file --role temporary`. Only source or non-reproducible state
needed across Turns belongs in checkpointed `project/work`.

Supplemental real case `TP01` passed on Ali Sandbox at revision `db41ea0`:

- a real Codex Primary classified a 64 MiB reproducible diagnostic buffer as
  temporary and a small cross-Turn state file as editable;
- the resulting checkpoint was 1,710,080 bytes and contained the editable file
  but no temporary buffer or other member at least 64 MiB;
- the Sandbox was released, a fresh Sandbox restored the checkpoint, and the
  editable bytes matched exactly;
- the test Thread, Sandbox and checkpoint objects were removed afterward.

The deployed Content Bundle digest was
`424ac5233e45820f4a7e62e81f7d4e314c5a2ba136a3ed8b7841d8f0b3e8adec` and
the Code Bundle digest was
`048cc0ea952bead0b4b94d323af46e6c9462faa05fceaf7b5e30f97a8a4e5105`.

## Regression Scope

Historical real case `PF04` also passed at revision `fc52966`: editable source
publication, digest-fenced cleanup, checkpoint exclusion and native-session
continuation all remained correct. Focused Runtime, Bundle, file lifecycle and
consumer tests passed, followed by the complete Python gate: 1,683 passed and
23 skipped.
