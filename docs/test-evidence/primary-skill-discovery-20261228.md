# Primary Skill verification on Ali, 2026-12-28

Service revision `2612f67`. Both API replicas selected `8911629ec057` and PlatformWorker selected `ba5d675dd935`. Runtime code `5a146104c175` and signed content `597a88b63b16` were unchanged. API, PlatformWorker and JobWorker manifests matched the verified tar entry. The service builds also picked up the existing telemetry allowlist for model connection timing.

Before repair the independent worker built a HarnessCatalog without execution profiles. The API process populated its own catalog later. The regression test reproduced missing profiles. After moving profile initialization into the shared factory, both packaged services independently loaded the 34 descriptors. Local tests checked all three Harness directories, mismatched digests and revocation. The broader suite passed 284 cases.

The real guest gate in `tests/run_real_primary_skills.py` asks for a data quality audit without supplying a Skill ID or script name. Codex GPT-6, Claude 4.6 Sonnet and DeepSeek V4.1 Flash each reported 34 installed Skills, returned guide content, used null_counter.py and correctly identified one missing amount out of four as 25% FAIL. The original DeepSeek filename check was inconclusive. The revised test checks two distinctive guide steps in tool results. All three passed this check. These checks cover one executed Skill per Harness. They do not establish execution of every Skill or automatic selection without a Skill-related request.

The separate live release gate passed single child correction, native recall, cancellation and cleanup. A matching short GPT-6 probe measured 21,223 input tokens after repair versus 20,196 before. This single comparison includes discovery overhead and does not estimate average cost or latency.
