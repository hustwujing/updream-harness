# Vela · Development Guide Index

从 [工程规范](coding-standards.md) 按实际改动选路径，开发前确定要跑的反例，开发后按
[专项清单](review-checklists.md) 和 [完工复审](completion-review.md) 登记结果。
涉及浏览器时按 [页面矩阵](vela-layout-review.md) 核对桌面与移动端。
[本轮对照记录](../test-evidence/engineering-review-20261229.md)列出采用范围、验证结果和剩余问题。
统一检查入口为 `tests/check_engineering_standards.py`，可按需增加 `--postgres`、`--web` 和 `--capacity FILE`。

The [2026-12-16 production watch](../test-evidence/ali-live-watch-20261216.md)
records workspace saturation recovery, cross-domain retention metrics and
accepted media timeout/late-result reconciliation. New asynchronous media
Providers must pass the late-result gates in [Media generation](media-generation.md#accepted-execution-exceeds-the-normal-polling-window).

Use this index before editing. Read only the shared guidance and the rows that
match the task, then inspect the referenced source. Documentation is a map; the
current implementation and tests are the authority.

For cross-service failure reviews, follow the [branch audit plan](error-branch-plan.md), the [error propagation audit standard](error-propagation-audit.md)
and [scenario register and offline reproduction evidence](../test-evidence/error-propagation-20261221.md).

## Shared reading

Every code change requires:

1. [Getting started](getting-started.md)
2. [Product boundaries](product-boundaries.md)
3. [Architecture and ownership](architecture-and-ownership.md)
4. [Testing and real cases](testing-and-real-cases.md)
5. [Engineering standards and automated checks](coding-standards.md)
6. [Completion review](completion-review.md)

Every deployment setting, default, unit and purpose is available from the
[configuration reference](../configuration-reference.md); its generated inventory is
checked against the service models by [the configuration tests](../../tests/test_configuration_reference.py).

The current PostgreSQL DDL, JSONB and upload-identity migration is recorded in
the [database standards migration evidence](../test-evidence/ali-database-standards-migration.md).
The current standalone Task completion and automatic continuation contract is
recorded in the [Task completion evidence](../test-evidence/ali-task-completion-contract.md).
The owner-private Skill registry, conversation authoring, Python adaptation,
responsive account workspace and affected real cases are recorded in the
[private user Skill release evidence](../test-evidence/ali-private-user-skills-report.md).
The distinct enable/disable/delete lifecycle, confirmation protocol and `USK04`
evidence are recorded in the
[private user Skill lifecycle release evidence](../test-evidence/ali-private-user-skill-lifecycle-report.md).
Task confirmation-to-execution status convergence is recorded in the
[task confirmation status evidence](../test-evidence/ali-task-confirmation-status-report.md).
Large attachment chunking and the real Ali regression are recorded in the
[large attachment transfer evidence](../test-evidence/ali-large-attachment-transfer-report.md).
Upload progress, stale Child profile recovery and the strengthened image rollout
contract are recorded in the
[upload progress and profile convergence evidence](../test-evidence/ali-upload-progress-profile-convergence-report.md).
The current HappyWan Alibaba video contract, parameter boundaries and real output
probes are recorded in the
[HappyWan migration evidence](../test-evidence/ali-happywan-migration-report.md).
The PixVerse V7 China API contract and rollout gate are in
[Media generation](media-generation.md#pixverse-v7-through-the-china-openapi).
Primary sandbox creation shutdown draining and the allocation reconciliation
timeout contract are recorded in the
[sandbox creation shutdown evidence](../test-evidence/ali-primary-sandbox-create-shutdown-drain.md).

For the isolated Ali checkout, first verify the directory and branch described
in [Getting started](getting-started.md). The runnable catalog contains 264
cases. The latest completed release baseline is the
[235-case report](../test-evidence/ali-projectfs-range-235-case-report.md);
the [234-case report](../test-evidence/ali-projectfs-recovery-234-case-report.md)
retains the preceding ProjectFS publication and recovery evidence;
the [231-case report](../test-evidence/ali-harness-security-wakeup-231-case-report.md)
retains the preceding Harness-security and wake-up evidence;
the [227-case report](../test-evidence/ali-preview-protocol-227-case-report.md)
retains the preceding preview-protocol evidence;
the [225-case report](../test-evidence/ali-agenticfs-225-case-report.md)
retains the preceding AgenticFS evidence;
the [212-case report](../test-evidence/ali-gpu-scheduler-212-case-report.md)
retains the preceding GPU Scheduler evidence;
the [206-case report](../test-evidence/ali-same-turn-output-206-case-report.md)
retains the preceding same-Turn output evidence;
the [205-case report](../test-evidence/ali-workspace-lifecycle-205-case-report.md)
retains the preceding workspace-lifecycle evidence;
the [200-case report](../test-evidence/ali-retained-sandbox-200-case-report.md)
retains the preceding retained-sandbox evidence;
the [199-case report](../test-evidence/ali-cold-restore-199-case-report.md)
retains the preceding cold restore evidence;
the [198-case report](../test-evidence/ali-stream-persistence-198-case-report.md)
retains the preceding stream persistence evidence;
the [196-case report](../test-evidence/ali-async-execution-196-case-report.md)
retains the preceding asynchronous execution evidence;
the [193-case report](../test-evidence/ali-runtime-recovery-193-case-report.md)
retains the preceding Runtime recovery evidence, and
the [175-case report](../test-evidence/ali-cross-database-175-case-report.md)
retains the original split-database evidence.

## Task routing

| Task | Required guidance |
| --- | --- |
| Add a sandbox infrastructure provider or change its lifecycle protocol | [Adding a Sandbox Provider](add-sandbox-provider.md), [Sandbox and Harness](sandbox-and-harness.md), [Recovery and observability](recovery-and-observability.md) |
| Thread, Turn, input, event, lease or database change | [State and data contracts](state-and-data-contracts.md), [Lifecycle changes](change-lifecycle.md), [Database migrations](database-migration.md) |
| Recovery, cancellation, cleanup, pool or checkpoint change | [State and data contracts](state-and-data-contracts.md), [Recovery and observability](recovery-and-observability.md), [Lifecycle changes](change-lifecycle.md) |
| Sandbox allocation dispatcher, admission saturation or provider quota exhaustion | [Recovery and observability](recovery-and-observability.md), [Testing and real cases](testing-and-real-cases.md), [Real capacity gate](../test-evidence/sandbox-capacity-gate.md) |
| Per-user persistent workspace, AgenticFS provisioning, mount, quota or GC | [AgenticFS persistent workspace](agenticfs-persistent-workspace.md), [State and data contracts](state-and-data-contracts.md), [Recovery and observability](recovery-and-observability.md), [Database migrations](database-migration.md) |
| Local GPU policy, reservation, Controlled Operation or inference engine lifecycle | [GPU scheduling](gpu-scheduling.md), [Testing and real cases](testing-and-real-cases.md), [Deployment and collaboration](deployment-and-collaboration.md) |
| Add or change a Harness | [Sandbox and Harness](sandbox-and-harness.md), [Adding a Harness](add-harness.md), [Skill and image lifecycle](skill-and-image-lifecycle.md) |
| Add a model route or Provider | [Gateway, security and Providers](gateway-security-providers.md), [Adding a model Provider](add-model-provider.md), [External execution error contract](external-error-contracts.md) |
| Add image/video/audio/3D generation | [Media Generation Design and Provider Integration Standard](media-generation.md) |
| Add or change an Operation, Provider, Child Harness or external worker error | [External execution error contract](external-error-contracts.md), [Recovery and observability](recovery-and-observability.md) |
| Change execution catalog readiness, Provider preflight, collection retry or Reviewer terminalization | [External execution error contract](external-error-contracts.md), [State and data contracts](state-and-data-contracts.md), [Testing and real cases](testing-and-real-cases.md) |
| Add a Runtime CLI or image dependency | [Sandbox and Harness](sandbox-and-harness.md), [Adding a Runtime tool](add-runtime-tool.md) |
| Add an OS, Python, Node or media dependency to Runtime images | [Adding an image dependency](add-image-dependency.md), [Skill and image lifecycle](skill-and-image-lifecycle.md) |
| Build, upgrade, select, roll back or retire Runtime images/templates | [Runtime image upgrade and rollout](runtime-image-rollout.md), [Skill and image lifecycle](skill-and-image-lifecycle.md), [Deployment and collaboration](deployment-and-collaboration.md) |
| Add, upgrade or retire an Agent Skill; change Skill runtime requirements | [Adding an Agent Skill](add-agent-skill.md), [Skill and image lifecycle](skill-and-image-lifecycle.md), [Sandbox and Harness](sandbox-and-harness.md) |
| User-authored private Skill, import, version, Runtime overlay, deletion or personal-center UI | [Private user Skills](private-user-skills.md), [API and frontend](api-and-frontend.md), [Database migrations](database-migration.md), [Sandbox and Harness](sandbox-and-harness.md) |
| Add a non-model Gateway capability | [Adding a Gateway capability](add-gateway-capability.md), [Gateway, security and Providers](gateway-security-providers.md) |
| Public network or proxy policy | [Gateway, security and Providers](gateway-security-providers.md), [Changing public network policy](change-public-network-policy.md) |
| Account, Cookie, ingress or WJ authentication | [Authentication and ingress](authentication-and-ingress.md), [Database migrations](database-migration.md) |
| Signed internal task API, task mode, external-user mapping, Webhook or task progress | [API and frontend](api-and-frontend.md), [Authentication and ingress](authentication-and-ingress.md), [State and data contracts](state-and-data-contracts.md), [Recovery and observability](recovery-and-observability.md), [External execution error contract](external-error-contracts.md) |
| API, SSE or browser behavior | [Layout and interaction matrix](vela-layout-review.md), [API and frontend](api-and-frontend.md), [State and data contracts](state-and-data-contracts.md) when persistence changes |
| Live sandbox files, terminal, processes, ports or takeover | [Sandbox Inspector](sandbox-inspector.md), [Sandbox and Harness](sandbox-and-harness.md), [Recovery and observability](recovery-and-observability.md) |
| Upload, file card or online document preview | [File upload and preview](file-upload-and-preview.md), [API and frontend](api-and-frontend.md) |
| Static interactive site preparation, deployment, rollback or serving | [Static site deployment](static-site-deployment.md), [Adding a Runtime tool](add-runtime-tool.md), [Adding a Gateway capability](add-gateway-capability.md), [API and frontend](api-and-frontend.md) |
| Logging, tracing or error reporting | [Recovery and observability](recovery-and-observability.md) and [observability contract](../observability.md) |
| Change log schemas, HTTP capture or diagnostic payload retention | [Full-chain logging architecture](logging-architecture.md), [Recovery and observability](recovery-and-observability.md) and [observability contract](../observability.md) |
| Deployment, service unit, image or environment change | [Deployment and collaboration](deployment-and-collaboration.md) |
| Multi-replica, durable commands, public errors, metrics, key rotation, fair admission, circuits, object GC or usage ledger | [Production hardening](production-hardening.md) |

## Existing system references

- [Architecture](../architecture.md)
- [Actual data model overview](../data-model.md)
- [Client API](../api.md)
- [Product interface](../product-interface.md)
- [Capability Gateway](../gateway.md)
- [Deployment](../deployment.md)
- [Logging and tracing](../observability.md)

## Rule for new guidance

Do not add a rule based only on intended design. Cite a current source entry
point or test. If the behavior is planned but absent, label it as proposed and
keep it out of mandatory completion criteria until it is implemented.
