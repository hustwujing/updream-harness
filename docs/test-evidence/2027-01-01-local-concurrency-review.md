# 本机并发释放复审

2027-01-01 · 以 b9477f7 及当前工作区为基线 · [编码规范](../development/coding-standards.md#单次调用结束立即释放本机并发)

审查的是失败后下一次调用能否进入。运行中仍存在的真实工作、未决外部订单、预算和等待清理的资源分别核对。既有功能测试通过不能证明失败与释放的先后关系。下表记录代码阅读发现，容量时序实测单列。

## 需要处理的路径

| 优先级 | 入口 | 发现与用户影响 | 验收 |
|---|---|---|---|
| 高 | common/execution/job_worker.py 的 PreAcceptFailure 分支 | 部分可重试失败先在当前任务内 sleep，再交还任务。连续容量等待也会占用普通任务槽。即使网络连接已关，单槽时 B 仍可能等待 A 退避 | 检查是否有持久的下次领取时间。不能用删除 sleep 换取热重试；容量等待不得消耗业务重试次数 |
| 高 | services/media_worker/media_worker.py 的 _tripo 和 _poll_window | 无受理 ID 的 429 在任务内等待 Retry-After；已有 ID 的轮询失败也可能在同一任务内继续睡眠。全局任务槽和 Tripo 任务槽都会被占用 | 复用媒体租约的延迟资格，保留重试上限、原始开始时间和受理 ID。验证期间只提交一次、下一任务能进入 |
| 高 | services/media_worker/media_worker.py 的视频、音频和参考准备 | 视频轮询超时后继续循环，HappyWan、MiniMax 有等待下一次查询的 sleep。media_reference_publisher.py 和 minimax_voice.py 也有任务内等待。分别检查成功轮询节流、共享素材争用、故障退避 | 单次调用退出与外层任务释放分开测；禁止释放仍在生产资源的租约。区分真实上游并发与本机 HTTP 并发 |
| 中 | common/catalog/model_discovery.py 的 _probe_all，services/sandbox_gateway/gateway.py 的模型响应 | 探测信号量覆盖整个 probe，普通模型响应在头返回后仍可能等首块和错误体。慢错误响应会继续占用连接。缺少证据表明所有非成功头都立即结束本机等待 | 用拒绝后不发正文的响应测试。保留受限诊断和模型预算对账，不能把 5xx 当成未送达 |
| 中 | updream_task_client/app.py 的 forward 和 send_signed | 写请求及缓冲请求有 aread，连接失败会试另一入口。ASGI 入站名额覆盖代理全程，不能据连接异常认定名额立即释放 | 区分入站 HTTP 和上游每次调用。慢错误体、失败切换及响应取消需要容量为 1 的专项测试 |

## 其他路径与资源归属

| 范围 | 入口 | 结论与保留边界 |
|---|---|---|
| API、任务客户端 | common/execution/request_admission.py、services/api/app.py、updream_task_client/app.py | RequestAdmission 用 finally 归还，每类独立。中间件持有到 ASGI 完整结束，适合作入站保护，不能用来证明单次上游调用名额已回收 |
| Reference | services/reference_service/sources.py、services/job_worker/reference_import.py | 复用同一进程的 RequestAdmission，失败先退出名额上下文再关流。明确拒绝、未连接与未知分开，按 Job 原身份归档，未确认不重发 |
| 图片、声音、视频、3D | services/media_worker/media_worker.py 的 _process_claimed、common/db/media_jobs.py | 已走 pending 的部分路径归还本机任务并保存 retry_after_seconds。未受理拒绝与已受理原单不同，不能无差别重置 provider_job_id。并非所有 Provider 都在一次观察后让出任务 |
| 分段下载 | services/media_worker/media_worker.py 的 output_connections | 连接槽在网络失败重试 sleep 前退出，但 response.aclose 在槽内，慢关闭仍有风险。外层媒体任务也保有槽。需验证失败体与慢关流 |
| 输入估算 | services/sandbox_gateway/input_estimate.py | 提交线程池失败立即释放；已提交线程通过完成回调归还。异步等待方取消时真实线程可能还在运行，不能提前释放真实线程槽 |
| 分配与持久工作区 | services/allocation_worker/allocation_dispatch.py、persistent_workspace_service.py | 创建与观察独立处理，后者有持久 defer。创建结果未知仍持有资源责任。调度循环有 0.2 或 0.5 秒扫描等待，回收协程和下一任务实际被调度存在时间差 |
| 主任务与沙箱 | common/execution/turn_broker.py、common/sandbox/pool.py | 同一 Thread 仍须串行。分配不明时保留资源至对账，控制和检查点要求保持不变。不能用释放 HTTP 名额为由绕过所有权 |
| 子任务、转码、受控任务 | services/job_worker/{harness_job,media_render_adapter}.py、services/controlled_worker/controlled_media_adapter.py | 检查预受理拒绝路径和调度资源归还；真实分配、清理、接管仍受 reservation 与代次限制。需与上面的通用 Job 退避问题一起验证 |
| GPU | services/gpu_scheduler/repository.py 的 reconcile_expired | 过期还需要节点确认进程消失。不得仅以远端报错、等待方取消或心跳超时释放物理 GPU |
| 站点与任务投影 | services/site_worker/site_worker.py、services/task_projector/task_projector.py | 站点 Worker 按扫描周期收割完成任务，投影在 finally 结束或延后持久领取。未验证所有异常路径的下一次调度延迟 |
| Runtime 文件与检查点 | sandbox_runtime/app.py、sandbox_harness/common/sandbox/runtime.py | 单块信号量用上下文管理，上传批次、恢复、重连有独立生命周期。需要用慢错误体和取消验证底层文件工作是否仍运行 |

## 测试解释

Reference 的容量测试见 tests/test_reference_sources.py 与 tests/test_reference_import.py。覆盖同源互斥、跨源可用、阻塞的失败响应体、慢关闭、连接与读取失败、取消、显式拒绝和未知状态。其余路径只把原测试套件作为功能回归，未逐个模拟所有供应商故障，不据此声明全部满足新时序要求。未使用生产订单或真实 GPU。

### 已复现的两项任务槽问题

- Job Worker 使用临时 SQLite、真实 JobWorker.run、模拟 Adapter，concurrency=1，claim_poll_seconds=0.02。A 在 0 ms 返回容量拒绝并要求等待 1 秒。B 在第 8 ms 已入队。下一次调用是第 1,015 ms 的 A 重试，B 到第 1,084 ms 才进入。可确认本机普通调度容量在这次等待中没有让给 B。该结论不表示上游连接本身泄漏。
- Tripo 用模拟 HTTP 客户端首次返回 429，Retry-After 为 1 秒，下一次返回 400。200 ms 时原协程仍未退出，两次 POST 间隔 1,001 ms。调用在同一 _tripo 协程内等待，MediaWorker.run 按未完成的任务计数，故仍计入本机任务数。此用例没有直接测量第二个独立订单的等待时间。
- Reference 的同类回归验证立即释放、原请求不重发与成功流不超卖。旧任务路径本轮只复审，不把发现写成已修复，也不改变旧 Provider 重试次数和账务。

### 回归记录

1. 首批覆盖 RequestAdmission、Job Worker、Media Worker、Gateway、分配与 GPU 仓库、检索来源。首次 280 通过、1 失败，失败点在 test_expired_allocations_move_to_unknown_in_bounded_batches 的 SQLite 夹具插入，报只读。单独复跑 1 项通过，新建独立 TMPDIR 和 pytest basetemp 后完整复跑 281 项通过。没有证据确认初次只读的根因。
2. 输入估算、素材发布、模型探测、工作区、PixVerse 和 Task Client 共 102 项通过。
3. 子任务、站点服务和持久化、转码及受控媒体适配器、项目文件读取和发布共 107 项通过。

三批最终共 490 项通过。以上为离线功能测试和隔离模拟，不是 490 项并发释放专项，也不是线上容量实测。

## 复现后的修正与复测

后续在 Vela 工作区修正了上面两处已复现的等待。原检查结论保留作对照。

- JobWorker 把本机执行槽和退避中保留的租约分开。沿用同一代次的心跳，恢复要重新获得执行槽。普通任务领取总量有界，受理后恢复与清理保留独立通道。原模拟复跑时 A 在第 0 ms 拒绝，B 第 6 ms 入队，第 31 ms 进入。另有 test_capacity_backoff_lends_local_slot_then_reacquires 让 B 持有超过 A 退避时间，核对 A 没有提前恢复。
- Tripo 限流且无受理 ID 时返回 pending，经既有媒体租约保存 Retry-After。相同的模拟在 200 ms 观察时第一次调用已经结束，总共只 POST 一次。已受理后的查询失败保留原 ID。test_rate_limited_submit_defers_across_worker_restart 另验证更换 Worker 后只领取其他到期任务。延迟上限按已有重试策略，未变更外部订单权限。
- 本批涉及 Job Worker、媒体仓库、任务恢复、子任务、渲染等 322 个用例通过，使用临时 PostgreSQL 运行了供应商并发测试。没有部署或发出真实媒体生成请求。其余审查观察仍须分项验证。上述时间是隔离环境单次复现值，不代表线上延迟上界。
