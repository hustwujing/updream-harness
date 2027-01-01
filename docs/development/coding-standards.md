# 工程规范与自动检查

适用于新增和修改的路径。先读模块规则，按实际读写、费用和故障传播范围选择下表。历史偏差记录在[首轮审计](../test-evidence/engineering-baseline-20261227.md)。后续处置见[复审和容量报告](../test-evidence/engineering-followup-20261227.md)。修改涉及的旧路径时须验证其现状，不能用历史实现证明安全。

## 按改动选择规范

先在 [模块清单](../../modules/README.md) 找到发布单元，读对应的 README、AGENTS 和 module.json。按实际经过的路径选多行，点第一列进入验收清单。每行最后一列是最小回归入口，涉及公共协议时还要覆盖其他消费者。编号 01–14 对应 DS 的审查主题，15–16 补充 Vela 的执行环境和并行协作。

| 触发条件 | 从实现开始核对 | 要验证的行为与反例 | 回归入口 |
| --- | --- | --- | --- |
| 01 [架构与模块](review-checklists.md#1-通用复审) | [所有权](../../modules/ownership.json) | 明确入口、写入方和发布单元。服务只依赖声明的公共库，Host 不代替 Harness 做业务决策。新增服务要检查越域导入和数据库权限。 | [模块边界](../../tests/test_module_boundaries.py) |
| 02 [跨域协议](review-checklists.md#3-任务与续接) | [交接](../../src/sandbox_harness/common/db/handoff.py)、[生命周期](../../src/sandbox_harness/common/db/lifecycle.py) | 以同一操作身份重放。模拟对端提交后 ACK 丢失，核对效果只生效一次。已提交或中止的决定不可重开。 | [交接](../../tests/test_domain_handoff.py)、[恢复](../../tests/test_domain_lifecycle.py) |
| 03 [数据库与迁移](review-checklists.md#2-数据库改动) | [事件查询](../../src/sandbox_harness/common/db/events.py)、[迁移](../../src/sandbox_harness/common/db/turn_admission_migration.py) | 用真实 PostgreSQL 检查约束、执行计划和并发写入。索引游标跨页无漏项，迁移中断能回滚，再执行不改变历史。 | [扫描预算](../../tests/test_sql_scan_budget.py)、[准入迁移](../../tests/test_turn_admission.py) |
| 04 [排队与状态](review-checklists.md#3-任务与续接) | [准入](../../src/sandbox_harness/common/db/turn_admission.py)、[任务组](../../src/sandbox_harness/common/db/job_terminal.py) | 每个 Thread 只有一个活动 Turn。多 Worker 竞争不能超额或越过队首。单个成员完成不得提前唤醒父任务。 | [队列](../../tests/test_queue_reasons.py)、[整组续接](../../tests/test_job_continuation.py) |
| 05 [外部副作用](review-checklists.md#4-provider-接入) | [执行器](../../src/sandbox_harness/common/execution/job_worker.py) | 区分未提交、结果未知和已受理。提交超时后按原身份对账，接管时保留受理代次，清理失败仍占用容量。 | [中断与接管](../../tests/test_job_durability_review10.py) |
| 06 [配置与容量](review-checklists.md#8-发布与回滚) | [容量计算](../../deploy/ali/database_capacity.py) | 按物理集群汇总全部消费者。扩副本、改池或超时要测峰值和释放路径，检查实际启动参数。 | [容量](../../tests/test_database_capacity.py)、[配置](../../tests/test_configuration_reference.py) |
| 07 [错误透传](review-checklists.md#1-通用复审) | [公开错误](../../src/sandbox_harness/common/contracts/public_errors.py) | 由稳定码、阶段、受理状态决定重试方。逐跳比对数据库、API、运行图和模型续接，同一原因不得变成通用失败或泄露上游原文。 | [投影](../../tests/test_public_error_projection.py)、[封装](../../tests/test_error_envelope.py) |
| 08 [可观测性](review-checklists.md#1-通用复审) | [字段白名单](../../src/sandbox_harness/common/observability/schema.py)、[流缓冲](../../src/sandbox_harness/common/events/runtime_stream.py) | 按[分段耗时](recovery-and-observability.md#从排队到首段正文)关联各轮。拒绝未知字段和原始内容。模拟丢失实时通知，提交后再 ACK，控制事件前刷出待提交片段。 | [日志](../../tests/test_observability.py)、[流边界](../../tests/test_runtime_stream_buffer.py) |
| 09 [API 与页面](review-checklists.md#1-通用复审) | [阶段投影](../../src/sandbox_harness/common/db/api_repositories.py)、[工作区](../../web/src/WorkspaceLayout.jsx) | 对照聊天与任务模式各自的数据源。验证断线恢复、过期快照、长文本、手机触控和桌面键盘。按[页面矩阵](vela-layout-review.md)补验。 | [布局](../../tests/browser_layout_matrix.cjs)、[工作区](../../tests/browser_workspace_layout.cjs) |
| 10 [文件与恢复](review-checklists.md#3-任务与续接) | [检查点](../../src/sandbox_harness/common/db/checkpoints.py) | 校验大小和摘要再激活，恢复失败保留最后可用指针。只有准确交付回执才能触发清理，变更过的源文件保留。 | [版本](../../tests/test_checkpoint_versions.py)、[文件回执](../../tests/test_runtime_boundaries.py) |
| 11 [身份与安全](review-checklists.md#1-通用复审) | [私有技能](../../src/sandbox_harness/common/db/user_skills.py) | 按 owner 和冻结版本授权。对话删除验证本人确认，换目标、跨用户、系统 Skill 均拒绝。沙箱无长期凭据。 | [私有技能](../../tests/test_user_skills.py)、[网关](../../tests/test_gateway_security.py) |
| 12 [测试与发布](review-checklists.md#8-发布与回滚) | [服务构建](../../tools/service_release.py) | 由已验证提交构建。区分服务、Runtime 包与镜像，确认所有消费者和回滚目标的实际摘要。 | [包激活](../../tests/test_runtime_bundle.py) |
| 13 [模型与媒体](review-checklists.md#5-模型探测) | [模型健康](../../src/sandbox_harness/common/models/model_health.py)、[媒体契约](../../src/sandbox_harness/common/providers/contracts.py) | 模型探测区分稳定不兼容和瞬时失败。媒体参数按注册契约校验，模型可选不代表任意参数组合可用。 | [健康](../../tests/test_model_health.py)、[适配器](../../tests/test_media_job_adapter.py) |
| 14 [预算与用量](review-checklists.md#6-预算与用量接入) | [预算](../../src/sandbox_harness/common/db/budgets.py)、[用量](../../src/sandbox_harness/common/db/usage.py) | 分清预留、消费、释放和实际用量。并发确认不超限，同键异参拒绝。涉及超时或接管再跑[故障恢复](review-checklists.md#7-预算故障恢复)。 | [并发预留](../../tests/test_budget_postgres_concurrency.py)、[用量重放](../../tests/test_usage_ledger.py) |
| 15 [沙箱与 Harness](review-checklists.md#3-任务与续接) | [分配](../../src/sandbox_harness/common/db/allocations.py)、[输入转发](../../src/sandbox_harness/common/execution/turn_broker.py) | 区分分配意图、Runtime 受理、输入送达。接管不重发未知输入，不能用临时空列表认定资源已删除。 | [分配恢复](../../tests/test_allocation_recovery.py)、[交互](../../tests/test_runtime_boundaries.py) |
| 16 [多窗口协作](review-checklists.md#8-发布与回滚) | [发布身份](../../deploy/ali/identity.py) | 核对分支、工作树、测试目录、浏览器会话和端口。复审时重新看变更集和产物，避免提交其他窗口的改动。 | [旧版本确认](../../tests/test_confirmation_versions.py)、[双页操作](../../tests/run_browser_approval_race.py) |

例如用户反馈“等沙箱很久”，先按 04 和 09 核对准入原因与页面，再按 15 和 08 区分分配、恢复和模型首个输出。只有涉及容量配置才加选 06。用同一条 Turn 的阶段记录和相应测试验收，单张截图无法确定瓶颈。

## 跨路径约束

| 触发条件 | 受保护的行为和验收方法 |
| --- | --- |
| 新功能或跨服务改动 | 按[模块边界](architecture-and-ownership.md)标出权威写入、消费者、租约和受理身份。为正常、失败、恢复各写一个可复验断言。公共契约逐消费者验证。 |
| 查询、分页、任务领取 | 按[数据库指南](database-migration.md)核对实体、迁移与实际 SQL。用稳定游标和唯一排序，限制结果行数与字节，禁止先取全量再分页。跨权威查询走服务协议。域内 JOIN、深分页、聚合和循环查库须给出历史规模下的查询次数、扫描量及索引依据。 |
| 事务、异步入口 | 在事务外做网络、模型、大文件和等待。阻塞 SDK 先取得有界名额，再提交到隔离执行器。取消等待后仍运行的线程继续计入占用。用饱和、取消和清理竞争证明观测和释放通道可用。 |
| 有费用或不可逆操作 | Harness 声明依赖。Host 只按注册契约校验已知输入、输出类型、版本、权限、预算及下游限制。确定无法执行的步骤在报价和冻结前拒绝。下游不兼容时把可交付范围与未验证条件交回 Harness 确认。提交前重验冻结身份。已受理或受理未知先对账，禁止自动重发。见[媒体生成](media-generation.md)。 |
| 模型网关和流式请求 | 分开记录连接、首响应、有效输出、空闲、总时限和收尾预留。新增请求的总截止时间取请求预算和剩余授权的较早值。心跳和空帧不能延长总时限。覆盖首字节前后超时、终态后空闲、截断、取消、预算结算及恢复。实现和剩余验证见复审报告。 |
| 提示词、工具、Skill 和压缩 | 说明失败反例、常驻理由和规则去向。比较同一脱敏输入下的完整序列化字节、工具顺序、增量和余量。核验实际签名包及各受影响 Harness 的首次、续接和压缩路径，检查安全规则仍生效。缓存、Token、费用只用真实同口径回执。参阅[新增 Harness](add-harness.md)。 |
| 配置、并发和扩容 | 按共享资源计算所有服务和进程的峰值。覆盖正常、滚动发布、故障和积压恢复，保留运维和清理容量。核对生效配置、启动进程和真实连接池数。缺少拓扑时禁止宣称容量通过。 |
| 缓存、投影或事件 | 说明权威行、代次、失效、重建和删除规则。注入重复、丢失、乱序与接管，核对旧代次不能覆盖新值。全表核对只在隔离副本或有维护保护的离线窗口进行，审计和修复分开。 |
| 用户错误和恢复 | 复用[错误审计](error-propagation-audit.md)，从失败源追到权威记录、用户和模型，再反查同类入口。按阶段、受理状态和稳定码决定重试。禁止持久化私有诊断到公开结果。 |

### 单次调用结束立即释放本机并发

适用于所有对外 HTTP、RPC、模型、检索、上传下载、探测、异步任务适配器及新增服务。用 [通用复审](review-checklists.md#1-通用复审) 和 [完成复审](completion-review.md) 验收。实现入口包括 `common/execution/request_admission.py`、`common/execution/job_worker.py` 和各 Worker 的调用点。

1. 标明每种名额保护的实际资源。调用并发在进程内共享，按一次实际尝试取得，用上下文管理器或 finally 精确释放一次。获取失败不释放，取消和异常不能漏还，也不能重复归还。清理、观察、取消和对账保留独立通道。
2. 明确拒绝、连接失败、连接或读取超时、非成功状态（含未接受的重定向、4xx、429、5xx）、协议失败、响应超限、断流及取消，在确定本次调用结束时立即释放本机调用名额。成功流保留至 EOF 或关闭。失败路径不得在名额内等错误体、缓慢关闭、数据库落账、退避、下次轮询、通知或对账。必要诊断应限量限时，关闭连接仍须有界完成。每次重试重新取得名额。
3. 如果任务槽也限制新任务调度，不能让失败后的休眠长期占住全部入口。使用已有的延迟资格、受理身份和代次围栏让出调度机会。重试、重查与提交各有语义，连接失败与已发送后结果未知要分开判定。未知不能自动新建订单。释放调用名额不决定退款、外部任务终态或资源所有权。
4. 线程池工作仍在执行时由完成回调释放真实执行槽。子进程、GPU、Sandbox、持久化资源和已受理的供应商任务须按各自的权威协议释放。调用方超时不证明执行停止、对象消失或外部订单未受理。
5. 回归将每类容量设为 1，用事件阻塞 A 的错误体、清理或退避，证明 B 能在解除阻塞前进入。反向验证成功流、真实进程仍运行时不可超卖；重复取消、交错失败、并发源隔离和接管不得造成双释放。不能只断言错误码或只查看最终空闲数。

## 运行方法

从仓库根目录执行。使用仓库虚拟环境。常规入口运行离线检查，按需叠加数据库、前端和容量参数。

```bash
.venv/bin/python tests/check_engineering_standards.py
.venv/bin/python tests/check_engineering_standards.py --postgres --web
.venv/bin/python tests/engineering_audit.py
```

- [统一入口](../../tests/check_engineering_standards.py)组合模块、配置、错误投影、适配器、网关和 Runtime 测试。按[测试指南](testing-and-real-cases.md)另跑实际受影响路径。可选检查会报告跳过。
- [文档检查](../../tests/test_development_guides.py)检查开发指南索引、行内相对链接、Markdown 标题锚点及上表的实现、回归和清单链接。文件存在不能证明描述准确，复审仍需沿调用链检查。
- `--web` 需要已按锁文件安装的 web 依赖、Node 和仓库 `.data/playwright-browsers` 下的 Chromium。执行 Vitest、临时 Vite 构建和[页面矩阵](vela-layout-review.md)中的七组模拟接口回归。使用回环地址随机端口，不覆盖 `web/dist`。需要双页 API 竞争、真实后端或截图时另行执行对应脚本。
- `--postgres` 另建隔离库验证准入与迁移、排队原因、标题事件和确认版本。不会使用外部传入的 `PARALLEL_TEST_*` 测试库。未启用参数时不会验证这些 PostgreSQL 路径。
- [扫描器](../../tests/engineering_audit.py)仅匹配异步函数内指定的直接阻塞调用和省略 limit 的 events_after。别名、封装、同步回调、实际参数值和 SDK 内部行为需人工复核。发现候选先复现，合理例外须加最小反例测试。
- [预算检查](../../tests/test_engineering_standards.py)按 UTF-8 统计源码默认提示和两种 Job CLI schema。基线取首次测量值，上限为本次设定的工程回归阈值，约留 5% 至 8% 余量。超限先验证去重或按需读取，调整阈值需说明行为、成本和失败反例。不能靠删除安全约束通过。
- [SQL 检查](../../tests/test_sql_scan_budget.py)需要 pg_config 和本机 PostgreSQL 服务端工具。root 运行时使用 postgres 系统用户。在 .data 下创建一次性实例，仅开私有 Unix socket。捕获 events_after 的真实参数化查询，检查首页、稀疏尾页、空页、跨 Turn 隔离和每个计划节点的实际行数。仅对该索引回放查询禁止顺序扫描和排序。同一临时实例还测试会话摘要的历史扫描、任务投影代次竞争和预算并发结算。数据块数另行报告，行数不能替代物理 I/O 或并发压测。

## 容量核算

使用 `--capacity .data/pool.json` 叠加[容量检查](../../tests/capacity_budget.py)。每次计算一个共享资源池，按同一单位填写所有消费者。下例为合成数据。

```json
{"limit":160,"reserved":20,"consumers":[
  {"service":"api","processes":2,"pools":2,"size":8,"overflow":2,
   "replicas":{"normal":2,"rollout":3,"failure":1,"recovery":2}}
]}
```

每个场景余量等于总上限减预留，再减所有服务的实例数 × 每实例进程数 × 每进程池数 ×（池大小 + 溢出）。任一负值检查失败。数据库按实际共享物理集群汇总，不能把多个逻辑库分别当作完整集群。全局共享限额只计一次。清单完整性由[完工复审](completion-review.md)核实。
