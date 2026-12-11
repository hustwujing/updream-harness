# Ali private user Skills release evidence

Date: 2026-12-11 (Asia/Shanghai)

## Released identities

- Source revision: `c1f6928` (`sandbox-harness-platform-parallel-ali`)
- API release: `91d2b028a7ef0a443651ceecd1be83f4c70889616654d741156ba306b434f972`
- PlatformWorker release: `6fbdc6e6d6cc60f9cd99c079ba3f0ff7792837ef6a0eefe50c547c7cdda362c7`
- JobWorker release: `5540f4e220fe0d5d6d285e34fc5fbca43cf8758f74514f4d3aa802a25540aa5f`
- Runtime Code Bundle: `d56246957143c8bba72bcb7810d58f3ae40597f378ac9af9f682dbe524d99e47`
- Runtime Content Bundle: `c29baa8fdc2557d2c047aef7c216a2d879a0ca70e16ec53eb26e10a2e09aa74d`
  (`bundle_version=2026.12.11.1`)
- Web distribution: `be6cc89ccdfc23be2d8ac92d19edf841541f8dce28f6f6a8422fb4a0312187fc`

Runtime telemetry from `USK03` reported `service.name=runtime` and the exact
Code Bundle digest above for both conversation Turns. Both API replicas reported
the selected API release and web digest after SIGKILL recovery.

## Database baseline

Accounts, Core, Media and Sites were rebuilt on the pre-launch domain schema
version 4 baseline. The replaced test databases remain recoverable from
`.data/backups/private-user-skills-pre-v4-20261211T1415/`, whose four custom
format dumps have a retained `SHA256SUMS` file. GPU remained on its existing
authority and was not deleted. Core contains the six `user_skill*` tables plus
the two Turn binding/usage tables.

## Automated gates

- Final Python suite: `1943 passed, 29 skipped` in 490.15 seconds.
- Frontend: 59 Vitest tests passed and the production Vite build completed.
- Runtime Skill Bundle verify and dependency audit: passed for 34 signed Skills.
- Focused private-Skill/catalog/runtime rerun: 141 passed before the final full
  gate; the post-version-update focused gate passed 81 tests.
- Real-case catalog generation: 246 runnable cases, no superseded cases.

Browser evidence used the production build:

- `browser_user_skills.cjs`: account workspace, second-level editor, desktop and
  390 px mobile layout, no horizontal overflow.
- `browser_auth.cjs`: profile, scheduling, logout and phone layout.
- `browser_conversation_skills.cjs`: conversation package save/update card,
  next-Turn Skill context selector, desktop and phone layout.

## Real Ali cases actually run

This release did not rerun the unrelated 246-case campaign. The following
affected real cases were executed:

| Case | Revision | Duration | Result | Evidence |
| --- | --- | ---: | --- | --- |
| `USK01` | `f01e032` | 402.61 s | passed | Real Codex executed v1/v2, same retained Sandbox, owner isolation, ZIP import, two script usage receipts, delete absent on next Turn. Later changes add conversation install/UI and do not alter its freeze/use path. |
| `USK02` | `c1f6928` | 8.464 s | passed | PlatformWorker main process SIGKILL, new PID, same durable public-HTTPS import completed. Service-account CA resolution was verified with `certifi`. |
| `USK03` | `c1f6928` | 249.021 s | passed | Real Codex used signed `skill-creator`, converted `input()` and `/home` Python, emitted `SKILL.md`, `assets/`, `references/`, `scripts/`, saved v1, selected the frozen Skill and updated the same slug to v2 in the retained Sandbox. |

After the cases, both API and TaskClient replicas responded, PlatformWorker held
the current leader generation, PostgreSQL was available, and there were no
nonterminal Turns, Jobs or private-Skill import operations.

## Frontend performance follow-up

The account/conversation release was followed by a production-build performance
pass. The critical JavaScript chunk fell from about 625 KB to 370 KB (gzip from
about 200 KB to 118 KB) by loading Markdown, Execution Graph and private-Skill
management only when needed. Local empty-workspace FCP improved from about 64 ms
to 56 ms.

Thread-summary convergence now uses non-overlapping, visibility-aware scheduling
(two seconds with nonterminal summaries and five seconds while idle). Equal
server snapshots preserve the existing React array reference, avoiding an
otherwise complete App/Transcript/account rerender. Long offscreen Turns use
browser content-visibility containment. The production build passed 61 frontend
tests plus account, private-Skill, conversation-Skill/delete and one-click
Execution Graph desktop/mobile browser cases.

Composer latency was tested with Turn creation deliberately delayed by 600 ms.
The request started 7 ms after Enter and the accepted text cleared in 24 ms;
the textarea accepted and retained the next draft while the first request was
still pending. Failure restoration retains the original text, attachment
receipts and private-Skill selection.
