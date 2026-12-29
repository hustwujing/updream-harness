# Vela 工程规范复审 · 2026-12-29

复审基线为 Vela `b393937` 加本次规范和测试入口差异。参考 Video Agent DS 的 `feature/architect` 分支 `df4c291d`，复核至 `4647de1c`，增量为可观测性中的启动与分段计时。参考范围涵盖 `docs/CODING_STANDARDS.md`、14 个专题及 8 份检查清单。本次未变更业务实现、服务配置和已部署版本。

## 对应关系

[规范表](../development/coding-standards.md)按原专题顺序给出实现和回归入口。以下记录取舍和核查方法。复审覆盖列出的路径，未逐个审计全部 SQL、全部页面或所有供应商。

| 专题 | Vela 的保护对象和核查结果 |
| --- | --- |
| 01 架构、02 分布式协议 | 对照模块所有权、域内仓库和交接协议。服务导入边界、已提交丢 ACK、重启与旧代次拒绝均有离线回归。 |
| 03 数据库、04 队列 | 以 PostgreSQL 的约束、事务和竞争为准。补测历史库迁移、多 Worker 领取、用户并发上限与同 Thread 排队。纠正身份指南仅描述匿名来源、页面指南把排队统称等待沙箱的偏差。 |
| 05 外部效果、06 配置容量 | 以受理身份和租约分别控制对账与当前写入。离线注入提交未知、迟到成功和清理重启。容量只复算存档，未核对当前进程。 |
| 07 错误、08 可观测性 | 对照稳定错误码、公开投影和白名单。补上首个有效模型输出可早于首段正文的反例。没有从日志推断费用或响应已展示。 |
| 09 API 和前端 | 真实 PostgreSQL 验证标题帧映射为 `item.updated`。浏览器用模拟接口验标题、队列与工作区，另用本地 API 验过期确认和快速切换。独立任务接口补跑代理和准入测试。 |
| 10 存储、11 安全 | 核对检查点激活、交付后清理、跨 owner 和私有技能确认，覆盖重复回执、文件变化及删除目标变化。 |
| 12 测试与发布、13 供应商 | 分开验证包激活、注册契约、健康分类和模拟 Adapter。真实模型、真实沙箱、线上发布和回滚均未执行。 |
| 14 结算 | 对应 Vela 的 Job 预算、网关请求限制和用量幂等。隔离 PostgreSQL 复验竞争及释放，离线验证终态修复重复执行。没有引入 DS 的积分、价格或退款语义。 |
| 15–16 补充 | 核对 CLI 返回后仍有问题待答、整组续接与旧输入回执。测试数据库、构建目录、临时文件和端口均隔离。 |

[八份清单](../development/review-checklists.md)分别对应 DS 的 `code-review`、`database-change`、`task-extension`、`provider-integration`、`model-probing`、`credit-integration`、`credit-fault-recovery`、`deployment`。Task、Job 和直接媒体按各自协议验收。跨窗口测试还要区分工作树隔离和用户多标签页提交冲突。

## 本地证据

从仓库根目录执行以下命令。统一入口依赖已安装的 Python、PostgreSQL、Web 依赖和 Chromium。最后一条单独使用本机已有的 `web/dist`，本次运行让 Chromium 使用共享内存，使用独立 API、SQLite、fake 后端且不调度模型。

```bash
.venv/bin/python tests/check_engineering_standards.py --postgres --web --capacity docs/test-evidence/postgres-capacity-20261227.json
PYTHONPATH=src .venv/bin/python -m pytest -q --basetemp="$(mktemp -d .data/extra-XXXXXX)" -p no:cacheprovider \
  tests/test_broker.py::test_broker_delivers_live_input_and_marks_it_applied_at_turn_boundary \
  tests/test_broker.py::test_interaction_unknown_delivery_never_returns_to_pending_or_false_responded \
  tests/test_broker.py::test_broker_drains_appended_inputs_in_same_sandbox_session \
  tests/test_model_activity.py tests/test_task_client.py tests/test_request_admission.py
PYTHONPATH=src .venv/bin/python tests/run_browser_approval_race.py --switch-stress
```

| 检查 | 结果及限制 |
| --- | --- |
| 原入口基线 | 离线 497 项，数据库阶段 15 项通过。 |
| 扩展入口 | 离线 733 项通过。数据库阶段依次通过 15、10、1、1、2 项，含准入套件中的 SQLite 对照，不能都计为 PostgreSQL 独立用例。另跑 43 项通过，与统一入口有重叠。 |
| 查询与历史容量 | 事件回放首页、尾页、空页均为索引扫描，本次本地块数为 21、3、2。12 月 27 日清单的正常、滚动、故障、恢复余量为 16、8、24、8。 |
| 前端 | Vitest 26 个文件 144 项通过，临时构建成功，六组 Chromium 脚本通过。覆盖 36 种确认布局、宽度 1440 和 390 的胶囊进退场与状态变更、运行图分组和移动端。 |
| 单独的 HTTP 联测 | 双页旧确认被拒且没有创建组。1280 和 390 宽度下验证工作区上传、离线恢复和 owner 隔离。180 次切换未报告错误，不据此推断长期内存稳定。 |
| 检查本身 | 文档检查首轮误漏表格首列，已修复并复验。最终文档与工程规范检查 16 项通过。Python 有 FastAPI 与 Starlette 弃用告警，Vite 有超过 500 kB 的分块提示。未执行外部付费请求或全量真机目录。 |

## 反查发现与后续处理

以下两处为初次审查时的静态发现，未测出生产影响。后续代码修复与隔离库回归已完成，见[分批查询复验](job-batches-20261229.md)。下表保留修复前的观察结果。

| 路径和触发条件 | 已有保护、缺口与关闭条件 |
| --- | --- |
| Core 的 [live_job_notices](../../src/sandbox_harness/common/db/job_terminal.py) 在一个 Thread 积累多组待送达结果时 | 已限制活动执行和整组终态，每条消息超过 64000 字节会改为按需读取提示。查询在逐条处理前使用 `.all()`，单条截断不能约束一次取回的行数和总字节。补测大批积压、超大结果、旧消息未 ACK 时的公平性。关闭条件为单轮读取可量化地有界，后续组可达且接管不重复消费。 |
| Core 的 `reconcile_terminal_group_budgets` 在积压修复时 | 修复按组加锁且幂等，但一次读完全部待修复组。已核对调用位于 [JobWorker.run_once](../../src/sandbox_harness/common/execution/job_worker.py)，[常驻服务](../../src/sandbox_harness/services/job_worker/job_service.py)调用 `run`。不能据此断言线上每轮全表扫描。关闭条件为隔离库压测分批修复、中断续跑和重复修复，核实实际调度方式及账本守恒。 |
