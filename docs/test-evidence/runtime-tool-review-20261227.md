# 2026-12-27 工具调用与错误传递审视

代码基线 0977e7d。配置中的 Runtime Code Bundle 前缀 bebc42c42065。对比了包内 12 个 CLI、app、adapters、Codex 和 DeepSeek runner 与工作树，文件内容一致。该对比不证明每个历史会话都使用当前包。本文只做审视，未改变执行逻辑或发布服务。

## 调用证据

现库 12 月 11 日至 27 日的主会话 items 表有 1660 条 tool 记录，1598 条完成、58 条失败、4 条中断。失败记录中 Codex 55 条，Claude 2 条，DeepSeek 1 条。未把未决、中断、子任务独立活动或工具内部 HTTP 重试计为失败。无稳定工具名的旧记录无法准确还原每次子命令调用。

58 条失败都有 tool_use_id，但 payload.error_code 和 result.error_code 均未填。22 条聚合输出含 Python Traceback 标志。按网页的首行与 5 个白名单码筛选，仅 7 条命中可能识别的格式。这里统计的是可解析线索，没有假设用户实际打开了失败详情。查询只返回聚合计数，没有导出原命令、参数或工具输出。

| 首个匹配名称 | 记录 | 失败 | 完成或失败的 P50 / P95 秒 |
|---|---:|---:|---:|
| sandbox-job | 271 | 13 | 0.34 / 1.12 |
| sandbox-file | 186 | 5 | 0.21 / 2.23 |
| sandbox-media | 143 | 3 | 0.41 / 3.33 |
| sandbox-artifact | 11 | 0 | 0.86 / 2.87 |
| sandbox-skill | 11 | 0 | 0.10 / 0.42 |
| sandbox-interact | 6 | 0，另有 2 次中断 | 68.23 / 356.06 |
| sandbox-progress | 4 | 0 | 1.46 / 1.73 |
| sandbox-browser-screenshot | 3 | 0 | 0.11 / 0.61 |
| sandbox-transcribe | 3 | 0 | 0.09 / 3.04 |
| sandbox-task | 2 | 0 | 1.03 / 1.89 |
| sandbox-site | 1 | 0 | 0.18 / 0.18 |
| 其余和无法归类 | 1019 | 37，另有 2 次中断 | 0.10 / 7.74 |

只按 result.command、detail.command 或 detail.cmd 中第一个匹配的指定工具名归类。复合命令、帮助文本和无命令字段都会影响统计。时间是 updated_at 减 created_at，包含进程调度、等待用户及读写开销。不要据此判断单个接口耗时，未命中不代表未调用。

## 按入口验证失败语义

在独立临时目录用合成令牌和模拟传输层，分别注入非 JSON 的 503、读取超时、非 JSON 的 200 和带 detail.code=request_invalid 的 422。503、422 均附模拟 x-request-id。表中数字是 CLI 退出码，异常名表示未在 CLI 内处理。每个 CLI 抽一个入口，不能把结果外推至所有子命令。

| 入口 | 503 | 超时 | 损坏的 200 | 422 |
|---|---|---|---|---|
| artifact emit | 1 原文 | ReadTimeout | 0 原文 | 1 保留码 |
| background list | 2 | TimeoutError | JSONDecodeError | 2 保留码 |
| file allocate | 2 | TimeoutError | JSONDecodeError | 2 保留码 |
| interact question | HTTPError | TimeoutError | 0 原文 | HTTPError |
| job catalog | 1 原文 | ReadTimeout | 0 原文 | 1 保留码 |
| media commit | 1 原文 | ReadTimeout | 0 原文 | 1 保留码 |
| preview status | 2 | TimeoutError | JSONDecodeError | 2 保留码 |
| progress | 1 原文 | TimeoutError | 0 原文 | 1 保留码 |
| review | 1 原文 | ReadTimeout | 0 原文 | 1 保留码 |
| site status | 1 原文 | ReadTimeout | 0 原文 | 1 保留码 |
| task fail | 1 原文 | TimeoutError | 0 原文 | 1 保留码 |
| skill list | 1 原文 | TimeoutError | 1 | 1 保留码 |

12 个样例都没有透传模拟请求号。返回码 0 只证明客户端认为请求成功，不证明 Host 已确认提交、发布、付费或任务终态。既有测试 204 项及补充 39 项通过，ToolFailure 前端单测 4 项通过，模拟浏览器 1440 和 390 宽度通过。这些既有测试未覆盖全部新增反例。

## 逐工具结论

以下路径均相对 src/sandbox_runtime，表中 P0 表示建议优先阻止误判成功、丢失结果或覆盖文件，未发现真实重复扣费证据。

| 工具与操作 | 证据及建议 |
|---|---|
| **P0 sandbox-media** prepare、commit、catalog、status、cancel、fetch、promote | media_cli.py 80–135。默认键仅含草稿内容，跨轮次相同内容会复用。commit 等写入未校验成功回执。模拟 fetch 收到 HTTP 200 的 HTML，实际退出 0 且覆盖旧文件。Gateway 的 content 路由也整包读取，只比较大小。应双端流式传输，使用权威大小和摘要，临时文件校验后原子替换。提交超时只核对原批次，不能直接再生成。 |
| **P0 sandbox-site** prepare、status | site_cli.py 32–55。两次相同 prepare 默认生成两个不同键。显式相同键只改变到期时间也会冲突。按单次发布意图冻结键和首次期限，区分重试与另一次主动发布。站点归档当前整包占内存，优先测量大站点后决定流式化。 |
| **P0 sandbox-task** complete、continue、action-required、fail | task_cli.py 19–28 与 app.py 2285–2305。服务端已区分相同决定和冲突决定，CLI 仍会把损坏回执判成功。校验 accepted、replayed 和冲突码，区分写入结果未确认与任务本身失败。 |
| **P0 sandbox-artifact** emit、fetch | artifact_cli.py 39–73。fetch 已有流式、长度、摘要和原子替换，可供媒体复用。错误分支先读全量再截断，emit 直接打印响应。校验 staging 回执与 Job、代次、成果身份，限制错误读取量，保留已知校验错误。 |
| **P1 sandbox-job** catalog、prepare、delegate、edit、draft、group、job、inspect、cancel-job、cancel-group | job_cli.py 228–293。prepare 的校验异常可回显合成输入标记。输出字段位置和稳定原因，去除输入值。delegate 每次先查目录，可按授权范围和目录版本短期复用，缺少版本证据时不复用。edit 保留 expected_digest，取消返回未确认时查原 Job。 |
| **P1 sandbox-file** allocate、deliver、checkout、publish | file_cli.py 16–34 与 app.py 2908–2917。前两项返回字符串 detail 时降级成 sandbox_file_request_failed，后两项已有结构化 ProjectFS 失败。统一 Runtime 端已知错误映射，区分越界、缺文件、路径冲突和空间不足，保留清理回执约束。 |
| **P1 sandbox-interact** question、approval | interaction_cli.py 21–26。读超时 86400 秒，HTTPError 未转换。返回问题 ID、用户拒绝、等待超时、交付未知等不同结果。长等待可保留，断线后找回原交互，禁止自动创建第二张审批卡。 |
| **P1 sandbox-background** start、list、status、cancel、stop、wait | background_cli.py 20–113。已有动作建议和重试标记，但 status 按 ID 仍拉全量再过滤，未找到时走 argparse。wait 的观察超时与取消已区分，但连接本身无读取超时。建议按 ID 查询、空闲心跳和有界重连，不能把观察超时当作作业失败。 |
| **P1 sandbox-preview** start、status、stop | preview_cli.py 19–78。模拟就绪失败后停止也超时，仅保留就绪失败。应保留主错误、后台 Job ID 和清理是否确认。HTTP 探测与监听地址检查缺一不可。 |
| **P1 sandbox-review** --request | review_cli.py 13–32。损坏 JSON 直接抛 JSONDecodeError；服务端 ReviewSubmission 要求幂等键。补本地结构校验和冲突提示；结果未知时用原请求号核查，不能再创建审查者。 |
| **P1 sandbox-skill** list、audit、pack、use、run、enable-request、disable-request、delete-request | user_skill_cli.py 91–146。请求错误存在原文输出，脚本超时有 124 和进程组清理。将下载/激活错误、脚本业务退出、执行超时和用户拒绝分开。parse_known_args 的额外参数只应在 run 透传。 |
| **P2 sandbox-progress** --code、--title、--detail | progress_cli.py 18–32 与 app.py 2268–2282。服务端连续重复值会去重，每次执行最多 32 条。CLI 应识别上限码并停止重复发布，合并过密进度，避免把进度上报失败提升为主任务失败。 |

### 草稿幂等反例

使用 tests/test_cross_domain_commands.py 的独立 Core、Media、Sites SQLite 仓库。媒体与站点的同一请求保持全部字段不变时均返回同一草稿。仅让 expires_at 增加 1 秒，两者均抛出 handoff_identity_conflict。媒体下一轮复用相同内容默认键，固定过期时间也冲突。没有实际调用生成或发布服务。

核对 common/db/cross_domain.py 的 create_media_draft、create_site_draft 及 common/db/handoff.py 的 enqueue。网关每次重算期限，交接层按原信封比较。修复应在创建意图层复用已冻结的时间、身份及业务摘要，保留跨域严格比对。已到期的草稿不能被重试续期，内容变化仍必须冲突。新一轮用户主动发起的相同请求需独立身份。

## Harness、持久化与前端

- **P0 Claude**。adapters.py 282–290 的多结果消息仅使用 results[0]。用第一条成功、第二条失败的合成消息复现，只得到第一条成功。app.py 每行调用一次 normalize 并发布单个结果。需要逐条展开，保留 tool_use_id、事件序号和重放幂等。
- **P0 Codex 兼容入口**。item/completed 的 commandExecution 能识别非零退出码。item.completed 兼容格式显式 failed 和 exit_code=1 时没有 is_error。通用 tool_result 分支也丢失 is_error 和工具 ID。区分兼容路径与当前主路径，不能据此推断当前线上全部误报。
- **DeepSeek**。合成 tool/result 里的 message.isError=true 正确传播。建议增加多个并行 callId、结束事件重复、缺失 message 的协议测试，避免从工具输出文本推断成功。
- **存储**。common/db/events.py 125–134 每个 TOOL_FINISHED 加载该 Turn 的全部工具行后匹配，长轮次有平方级增长风险。现库 258 个含工具的轮次中最大 56 条，P95 为 15 条。优先按 Turn、execution_id、tool_use_id 在数据库精确查找，测试同 ID 跨执行、缺字段旧数据和乱序重放后再决定索引。
- **观测和展示**。common/observability/observability.py 的工具跨度依赖 tool_use_id 与 is_error。web/src/ToolFailure.jsx 只识别 5 个码，主要解析首行 JSON。建议由可信运行时和网关透传稳定码、阶段、请求号、动作、受理状态，页面仅按已登记码翻译。任意 shell 输出不能授权重试、付费或更改终态。保留旧格式只作显示兼容。

## 额外工具与包装器

按镜像可用性审阅，不假设所有 Profile 都安装。辅助工具为静态审视，未实际调用外部服务。

| 工具 | 建议 |
|---|---|
| sandbox-browser-screenshot | runtime/browser_screenshot.mjs 成功输出完整 URL，默认固定等待 2 秒。隐藏签名查询参数，增加可选就绪条件和导航、截图阶段码。 |
| sandbox-browser-render | runtime/browser_render.mjs 直接输出控制台和页面错误，FFmpeg 同步运行。限制诊断长度，区分页面就绪超时、帧生成与编码失败，设置编码时限。 |
| sandbox-transcribe | runtime/asr_cli.py 离线模型、源文件缺失为纯文本错误。区分模型缺失、音轨异常和输出写入失败，三类成果先暂存再发布。 |
| apply_patch | runtime/apply_patch.py 已校验路径并暂存后逐文件替换。多文件最终落盘中断时应标明已提交范围，不能假定整个补丁事务回滚。 |
| editppt | runtime/skills/image-to-editable-ppt/cli/editppt/runtime/main.py 多处直接转发子进程返回码。增加阶段、页号和可继续步骤，避免失败后重跑整套。 |
| chromium | runtime/chromium_proxy.cjs 启动失败输出原始异常消息。区分代理桥、进程启动和浏览器退出，保留信号与清理结果。 |
| drawio | runtime/drawio_wrapper.sh 启动 Xvfb 失败与就绪超时均退出 1。提取稳定阶段码，避免直接输出完整 Xvfb 日志。 |

## 建议验收顺序

1. 先验证回执身份、文件完整性、草稿重试和多结果不丢失。相同请求取消或超时后不得多发一次写操作。
2. 统一失败输出，保留各 CLI 已有的成功 JSON、流式输出及脚本退出码。区分未提交、明确拒绝、可能已生效、已受理、已完成和仅观察超时。错误详情只取受信字段，原文、凭据、命令和参数不能进入诊断指标。
3. 用受控模拟覆盖断连、空响应、HTML 代理响应、超大错误体、过期、429 和 5xx。用浏览器验证原因、建议与排查编号。用同一批数据比较失败识别率、重复写入数、SQL 读取行数、首条结果与端到端耗时。

## 改造后的复验

上述表格保留基线行为。新增 tests/test_tool_receipts.py 覆盖 12 个入口的 48 组模拟故障，以及下载损坏、并行回执、清理失败、来源匹配、跨轮键和聚合去重。改造后这 48 组均返回非零退出码。媒体和站点同轮请求的过期时间偏移一秒时仍复用原草稿，媒体下一轮相同内容使用新草稿。回执身份及前端提示的复验以测试脚本为准。工具名称只识别直接调用，未对任意脚本做语义推断。目录包含动态可用性和当轮输入，没有跨轮缓存。镜像预装的七项辅助程序不随本次 Runtime Code Bundle 替换。
