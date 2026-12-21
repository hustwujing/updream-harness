# 当前 Ali 平台错误透传审计 · 2026-12-21

范围为 sandbox-harness-platform-parallel-ali，基线 `27be99f`。只读生产汇总、代码复审、隔离故障注入、组件回归分开记账。
[审计标准](../development/error-propagation-audit.md)定义证据和关闭条件。本文为修复前基线，不代表已修复或已发布。

## 线上证据和版本

北京时间 12 月 14 日 20:31:44 至 21 日 20:31:44，左闭右开。分别读取 Core 与 Media，按 Job ID 在内存关联，不跨库联表、不保存用户内容。
Core 取 internal 且幂等键前缀为 media-continuation- 的普通续轮，解析 Results 后的成员。未包括迟到结果续轮或委派 Job。
39 个批次中 15 个含失败，涉及 18 个不同失败成员。18 个都有错误码，原因和建议全部为空。
按同一创建时间窗筛选 Media 的 failed 记录，匹配 16 个，均是直接模式且有 Turn。未匹配 2 个不推断原因。
其中 8 个原记录能解析出非空安全原因，续轮中全部丢失；另 8 个源记录本身没有可用公开说明。

| 来源 | 失败数 | 有外部任务 ID | 有安全原因 | 当前错误分类 |
|---|---:|---:|---:|---|
| HappyWan | 4 | 4 | 4 | 内容策略 |
| Ark 图像 | 4 | 0 | 4 | 内容策略 |
| Ark 视频 | 2 | 1 | 0 | 素材准备失败 1、内容策略 1 |
| MiniMax 语音 | 6 | 6 | 0 | 成果无效，不能据此断定都是音频损坏 |

同窗失败 Turn 共 12 个，分配超时 4、Harness 泛化失败 2、模型繁忙 2、预算耗尽 1、清理阻塞 1、ReadError 1、沙箱服务不可用 1。
统计按创建时间和查询时状态，不是失败率或计费记录。未对原用户任务重放。

对照 service-current 清单内的相关源文件。API a6ee58c2e7、MediaWorker 3a7e4363a1、PlatformWorker cc7369d126、JobWorker 518d28b6c1、
Gateway 31c088fc5e 对应的公开错误、媒体仓库及所查服务入口与基线一致。TaskProjector d8b207eb33 的 internal_task_view 相同，
errors/public_errors 缺少较新的附件传输、交互过期、沙箱核对等映射。清单比对不等同于每个进程都已加载。

## 优先复核与关闭条件

| 编号 | 证据与根因 | 影响 | 修复责任和回归判据 |
|---|---|---|---|
| F01 P1 | 生产配置路径 platform_components.py:54 → ApiRepositories → media_repository.py:326,360–362 自行构造字典，建议写死为空、未投影原因。platform_service.py:359 再以空串兜底。media_jobs.py:365 的另一实现保留字段，旧 Store 测试走后者 | API 能给出原因，续轮模型只见代码。隔离库同一失败成员有四个字段不一致，线上至少 8 个原因丢失 | Media + Platform 共用安全投影。对直接失败、部分成功、迟到核对三种批次断言模型收到原因、建议、副作用和排查号，不把 error_detail 直接拼进提示 |
| F02 P1 | pixverse_video.py:120–129 对无业务码的 503 返回 unknown，对带 500100 的 503 返回 pending。media_worker.py:398–414 和 235–242 复位提交意图，media_repository.py:510 恢复许可 | 真仓库类、模拟 HTTP、两次领取观察到两次 POST。没有证明线上扣费，500100 本身缺少明确未受理证明 | MediaWorker 仅在能证明未受理时允许再创。503 损坏/带码/超时均断言累计至多一次 POST，明确限流另测退避 |
| F03 P1 | pixverse_video.py:122–129 对 HTTP 200 空对象判 failed/provider_result_invalid，公共契约将其解释为 completed。缺失回复不能证明创建失败或完成 | 可能错误建议替代生成；测试中没有自动第二次提交 | 拆分提交回执异常与成品校验失败。缺 ID、非 JSON、类型错误、半截响应均按未决处理 |
| F04 P1 | pixverse_video.py:143–165 未校验返回 id 与原 ID，Python 的 True 与数字 1 比较相等 | 查 123 返回 999 且成功，或 status 为布尔值，两种模拟响应都被判 success。未实测错误发布 | 校验返回身份、字段严格类型和 URL，错配不得开始下载或发布，仅核对原 ID |
| F05 P1 | public_errors.py:19–51 过滤规则对 API key、URL、prompt 样本有效，对独立 Bearer、token=、工作区路径样本无效。55–69 只按顶层字段排除内部键 | 合成标记通过公开原因，存在泄露风险，未发现实际泄密证据 | 公共契约采用允许字段、嵌套边界和敏感格式负测；API、图、续轮和日志均不得出现测试标记 |
| F06 P1 | media_drafts.py:34 根据外部 ID 将 none/possible 升为 accepted，execution_graph.py:548–566 只读静态契约 | 已有任务 ID 的内容拒绝，详情与图可能分别显示 accepted 和 none。隔离对象验证两个取值，未实测浏览器 | API 与执行图共用同一投影，覆盖受理前后及 UNKNOWN，不用本地 Job ID 推断 |
| F07 P2 | internal_task_view.py:478 用 job，app.py:198 和 job_terminal.py:190 用 job-worker。errors.py:127 将来源纳入编号 | 同一 Job、同码、同 ID 的编号不同。任务只保留码、文案和编号 | Core + Task 统一来源并保留可行动建议。对同一身份比对 REST、任务缓存和续轮 |
| F08 P2 | pixverse_video.py:_error 未覆盖 500090，模拟结果与空成功体同为 provider_result_invalid。Tripo 429 耗尽及 banned、expired 未给专用码，Worker 回落 provider_processing_failed | 账户问题或拒绝可能被误报成成果错误或已受理后失败 | 每个适配器按阶段建立业务码表，余额、鉴权、限流、过期、审核分别断言，未知码不得自动重提 |
| F09 P2 | turn_broker.py:1917 兜底可能直接使用异常类名。线上有一例 ReadError，具体产生调用点未证实；TaskProjector 的错误映射另有版本差异 | 下一步建议不准确，任务和聊天文案可能不同 | Broker 统一传输错误并保留阶段；实际发布包用同一固定 Turn 比较两个出口 |
| F10 P2 | web/src/api.js:25–30 把 502/503/504 一律转换为 service_temporarily_unavailable。task_client/app.py:216 的响应头白名单不传上游请求号 | 例如后台 Runtime 不可用会失去细分原因；B 端上游排查号可能断链 | 保留允许的细分码及上游关联号，普通 HTML 网关错误仍用安全兜底，验证代理前后 |
| F11 P1 待验证 | web/src/main.jsx:657 发送和追加每次重新生成幂等键，写入与随后刷新共用调用链 | 写成功后读失败或回执丢失时手动重发可能创建新请求；尚未复现重复执行 | 浏览器分别注入提交前断连、已提交丢回复、刷新失败。检查草稿、原键、服务端实际条数 |
| F12 P2 | internal_task_view.py:208,252 将 unknown 计入失败，493 的媒体结果仅有错误码；TaskMode.jsx:617–619 只展示主错误 | 用户难区分未决和终态失败，存在误重试风险 | Task 投影区分等待核对、明确失败和迟到恢复，跨 Redis 冷热读取与页面刷新验证 |
| F13 P2 | 隔离 PostgreSQL 迁移失败时仅显示 database_schema_mismatch。对照检查器局部变量确认 threads 检查约束差异，见 G06 | 表结构防护正确阻止了不匹配的迁移，但错误无法指出具体差异 | Core 迁移工具在受控诊断中输出表名、检查项类别和约束名，校正旧形状与迁移后校验，禁止跳过检查 |

## 分段台账

58 个检查点，覆盖当前项目主流程及任务、站点、媒体和运维分支。下表文件相对 src/sandbox_harness，Runtime 指 src/sandbox_runtime。测试列为 tests/test_*.py 的短名，列出最接近的回归入口。
「局部」表示已核查代码和相应组件测试，末列仍需补证；「差异」引用上表；「静查」仅表示代码路径已复审。所有行均未宣称生产全链路通过。

| ID | 故障及生产传递路径 | 核查结果与重试边界 | 测试入口和下一处断言 |
|---|---|---|---|
| A01 | 登录或注册冲突 → db/auth → API → web/api | 局部，用户名冲突和活动阻塞各自有码 | auth、sessions、user_isolation；过期与越权同屏核对 |
| A02 | 入口饱和 → execution/request_admission → HTTP 429 | 局部，拒绝在执行前，保留重试头 | request_admission；经入口代理核对 Retry-After |
| A03 | 新建会话 → createTurn → Core turns → 刷新 | F11，刷新失败需与写失败分开 | broker、turn_admission；断网后检查首次输入计数 |
| A04 | 追加输入 → turn_inputs → Runtime 接收 → UI | F11，只有明确不接受才允许转排队 | broker；断线重发时保留原输入身份 |
| A05 | 交互确认 → db/interactions → Broker 投递 → 终态 | 局部，未确认不能显示已答复 | broker 的 interaction_unknown_delivery；确认后刷新核对卡片 |
| A06 | 暂停恢复 → db/pause → 参与者 → controls | 局部，degraded 影响恢复资格 | thread_pause；部分参与者失败与迟到确认 |
| A07 | 删除归档 → lifecycle → handoff → 可见性 | 局部，已提交先隐藏，清理独立 | domain_lifecycle、domain_handoff；重复 DELETE 同操作号 |
| A08 | 私有 Skill 导入/删除 → db/user_skills → API | 局部，导入耗尽与旧代写分离 | user_skills；并发删除后旧结果不能复活 |
| B01 | Primary 分配 → pool → ownership → broker | 局部，对账超时与一般超时分码，禁止重创 | sandbox_ownership、broker；SIGKILL 与过期安全窗 |
| B02 | Child 分配 → allocation_client → allocation_dispatch | 局部，未知保留身份，显式拒绝另走 REJECTED | allocation_dispatch、allocation_recovery；真实库存读取失败 |
| B03 | 云端 metadata → sandbox_aliyun → pool | 局部，查询故障与确认不存在须隔离 | sandbox_aliyun；请求超时与确定 404 交叉 |
| B04 | 持久挂载 → persistent_workspaces → 主沙箱 | 局部，DEGRADED 与 CAS 恢复分别处理 | persistent_workspace_primary；迟到扩容与删除 |
| B05 | Bootstrap 安装 → supervisor.py:250 → Runtime | 静查，部分内部 HTTP 直接 str(exc)，不等于已对外泄露 | 缺浏览器负测，验证签名异常与内部路径 |
| B06 | Checkpoint 恢复 → db/checkpoints → Broker | 局部，校验失败可回退，不能重放原请求 | checkpoint_versions；回退失败仍保留有效指针 |
| B07 | 附件/项目分片 → sandbox/runtime → project_uploads | 局部，按块和提交回执恢复 | project_uploads；核对 413、丢 ACK 与零重复写 |
| B08 | 懒读及发布 → ProjectFS → 发布确认 | 局部，进度回调故障与读取结果分离 | projectfs_publish；恢复后旧版本不得提前清除 |
| B09 | 预览、终端、后台操作 → inspector → API | F10，502 的业务分类在浏览器被合并 | sandbox_inspector、background_api_errors；端口撤销和失联分测 |
| C01 | 模型鉴权/预算 → gateway → model_activity | 局部，预算拒绝与上游过载需分开 | gateway_model_ingress、gateway_security、model_activity；错误体与流中断交叉 |
| C02 | Codex → codex_runner → adapters → Runtime | 局部，原生码规整和兜底 harness_failed | codex_runner、adapters；补嵌套错误与非标准退出 |
| C03 | Claude → Runtime/app.py:1094–1196 → Broker | 静查，进程退出、无结果和后台失败分支不同 | adapters；需真实 Claude 断流与非零退出 |
| C04 | DeepSeek → deepseek_runner.py:74 → Runtime | 静查，非 completed 统一 harness_failed，可能损失分类 | deepseek_runner；区分预算与工具异常并核对模型活动 |
| C05 | 工具拒绝 → gateway.job_validation_error → job_cli → ToolFailure | 局部，拒绝码可见；历史 request_invalid 不应倒推细因 | gateway、job_cli_delegation；外层退出 0 但内层 JSON 拒绝 |
| C06 | 事件 journal → runtime_stream → Core → SSE | 局部，按执行和源序号重放；断线不重提 | runtime_event_journal、runtime_stream_buffer、event_bus_boundaries；刷新与终态顺序 |
| D01 | Job 预检 → job_coordinator → JobWorker → Adapter | 局部，PreAcceptFailure 应无外部调用 | async_fault_injection_matrix；逐供应商验证 0 次 POST |
| D02 | 提交断连 → job_attempts → job_acceptance | 局部，通用适配器未知停在 UNKNOWN，原代次不可重复受理 | job_acceptance、job_worker；具体 PixVerse 反例见 F02 |
| D03 | 已受理查询异常 → JobWorker → 原句柄对账 | 局部，暂时不可查不可新建 | job_worker 的 transient_status_transport_error；校验状态出站字段 |
| D04 | Child 依赖/准备 → harness_job.py:435–440 → Job 终态 | 局部，准备阶段仅对指定传输异常有界重试 | harness_job、child_status_retry；核对准备失败与启动后失联 |
| D05 | Reviewer → reviewer.collect → ReviewVerdict → gate | 局部，先验摘要再应用发布门 | reviewer；坏 verdict 与真实依赖故障应分流 |
| D06 | 受控操作 → controlled_media_runner → adapter → Job | 局部，缺音轨归输入，CUDA 故障归节点，禁止重复发布 | controlled_media_adapter、controlled_media_runner；真实进程丢退出码 |
| D07 | GPU 调度 → repository → 租约 → 执行器 | 局部，容量不足与过期代次不同，进程未消失不能复用 | gpu_scheduler；未占用真实 GPU |
| D08 | 结果收集 → job_worker._collect_result → job_attempts | 局部，临时 I/O 重收原执行，确定性数量错误立即失败 | job_worker 的 collection_retry 与 cardinality；检查多输出缺一项 |
| D09 | 超时取消 → job_worker._timeout:631 → UNKNOWN | 静查，取消、收集、写终态异常统一落入未知，次因可能丢失 | job_cancellation；分别注入三处异常并保留主因与次因 |
| D10 | Job 终态 → job_terminal:189 → job_continuation → 父轮 | 局部，按成员携带安全字段，按批次摘要幂等；区别于 F01 直接媒体分支 | job_continuation、child_job_continuation；嵌套子任务重启及编号 |
| E01 | 媒体单项或批量确认 → media_drafts/media_jobs → Media 库 | 局部，过期拒绝及重复确认不应新建 | media_jobs；一项过期时整组零提交 |
| E02 | 引用发布 → media_reference_publisher → Ark 激活 | 局部，准备失败与策略拒绝要分开，复用已发布对象 | media_reference_publisher、media_worker；上传响应丢失后核验同一摘要 |
| E03 | Ark 图片 → media_worker._ark_image:510 → 公开信封 | F01、F05，安全原因进入详情后续轮缺失；检查有 URL 同时有 error 的矛盾响应 | media_worker；补损坏 JSON 与双字段回执 |
| E04 | Ark 视频 → _ark_video:559 → 任务 ID → 查询 | 静查，提交失败用 video_submit_failed，需核对远端原因保存 | media_worker；200 无 ID 与有 ID 后断连分测 |
| E05 | HappyWan → _happywan_video:674–715 → Media | 局部，丢回执进入未知，终态拒绝走 provider_error_detail；F01、F06 | media_worker 的 happywan_video_*；核对图、详情、续轮一致 |
| E06 | PixVerse 素材准备 → prepare → 图片/音视频 ID | 局部，逐项上传，重启可能重复上传，不等于已提交生成 | pixverse_v7_provider；补部分上传后断线、媒体类型错配 |
| E07 | PixVerse 生成 → submit → permit → 再次领取 | F02、F03、F08，异常 503 和损坏 200 处理不一致 | 离线探针 submit_*；区分明确拒绝与没有受理证明 |
| E08 | PixVerse 查询与取消 → poll/cancel → Worker | F04，错误身份可被判成功；取消依赖查询终态。pending 分支缺适配器观察期限 | 离线探针 poll_*；补长期排队、错误身份、取消竞态 |
| E09 | MiniMax 克隆 → minimax_voice → 生成 → 音频解包 | 局部，身份冲突后先查；受理后轮询有超时，6 个失败须按下载和验证阶段再分 | minimax_voice、media_worker；补空包、错误 MIME、归档缺项 |
| E10 | Tripo → _tripo:947–1033 → 多文件收集 | F08，缺任务号可进未知，明确失败可能丢分类 | media_worker、media_jobs；分别注入限流耗尽、过期、部分下载 |
| E11 | 分层图像 → image_decompose_provider → 产物下载 | 局部，连接失败和提交后断连分开，409 不接管冲突 ID | image_decompose_media；验证拒绝后并发重新领取 |
| E12 | 成品下载 → MIME/摘要 → 对象存储 → 输出登记 | 局部，下载故障进入 provider_output_retry，已有回执只重收；ValueError 被统一归为结果无效 | media_worker、artifact_streaming；区分存储拒绝与成品错误 |
| E13 | 直接媒体 → MediaRepository → PlatformWorker → 模型 | F01，生产具体类覆盖了带安全原因的旧实现 | 离线探针 continuation_matches_api；补实际续轮提交快照 |
| E14 | 委派媒体 → media_job_adapter → Core 终态 → Media outbox | 静查，media_authority.py:101 把 source is None 同样视作终态；必须证明合法清理或存在终态回执 | media_repository、media_job_adapter；注入源缺失和暂时不可读，核对 ACK |
| E15 | 迟到成功 → media_repository.complete_media_job → 修订续轮 | 局部，按结果修订去重，避免重复交付 | media_repository 的 late_success；补核对后失败、用户已改需求 |
| H01 | 站点暂存与发布 → site_worker:155–171 → db/sites | 静查，权限码明确，ValueError 直接转字符串作 code，需排除非稳定值 | site_durability_review12、site_deployment；注入带路径异常，验证公开编号生成 |
| H02 | 文档预览 → document_preview → API → 浏览器 | 局部，转换超时和内容校验分开，预览失败不应清除原件 | document_preview；下载中断与预览失败分测 |
| H03 | 跨域命令 → handoff → inbox/receipt → outbox | 局部，目标事务失败应同时回滚，回执丢失复用原命令 | domain_handoff 的 lost_reply、target_failure；跨库断网待验 |
| H04 | 资源清理 → cleanup → public_cleanup | 局部，公开过滤 last_error，单列 cleanup_failed 和编号 | job_worker；核对主错误与清理错误同时存在 |
| G01 | 签名任务 → internal_task_view → Projector → Redis | F07、F09、F12，投影生成前已丢字段，缓存无法补回 | internal_tasks；比较冷缓存 202、热缓存、304、续轮后更新 |
| G02 | 任务代理 → updream_task_client/app.py:211–220 → 浏览器 | F10，仅连接异常切换上游，响应头排查号未列入白名单 | task_client；注入代理 503 与请求已送出后读断连 |
| G03 | API → execution_graph → 前端详情 | F06，按缺省契约重算副作用，缺少媒体详情同源编号 | execution_graph；同一 Job 对照原始状态和展示 |
| G04 | 公开错误 → public_errors → API/续轮/日志 | F05，公开信封与日志清洗须独立验证 | public_error_projection、observability；伪造嵌套诊断及多行文本 |
| G05 | Redis 通知故障 → events → 数据库重放 | 局部，通知失败有分类，不能影响模型输出或改变提交游标 | event_bus_boundaries；浏览器断线期间跨轮次重放 |
| G06 | 准入迁移 → turn_admission_migration:39 → domain_database:261 | 隔离 PostgreSQL 两次失败，旧形状只移除列，仍要求已随列删除的 ck_threads_priority，最终仅报 database_schema_mismatch | turn_admission 的 migration[True]；旧表形状、补建约束、二次执行与原会话保全均需验证，不代表生产库损坏 |

## 逐项检查宽泛捕获后的 pass

扫描器枚举 src 下 Python 文件。命中 299 个路由相关装饰器、824 处边界调用、240 个宽泛捕获，其中 12 个以 pass 结束。
按 AST 计数，包含异常处理器、嵌套调用及重新抛出；不声称有 299 个不同公开接口或 240 个缺陷。

| 位置 | 吞掉的异常和审查结论 |
|---|---|
| controlled_runtime/sam3_job.py:78 | shutdown 请求失败后仍等待及强制退出，需验证进程最终消失 |
| execution/job_worker.py:631 | 超时末次取消或收集失败，保留 UNKNOWN，但需单列次因 |
| execution/turn_broker.py:1907 | Runtime 取消失败被忽略，仍需以实际沙箱释放确认作准 |
| observability/observability.py:432 | 指标计数失败不应中断业务，核查本地计数仍递增 |
| 同文件:439 | 操作耗时上报失败不阻塞执行，需独立监控统计缺口 |
| 同文件:619 | 读取 Git 版本失败保留未知版本，发布验收不能凭未知版本通过 |
| sandbox/pool.py:293 | 失效实例退役失败被忽略，需检查所有权与重试队列 |
| controlled_worker/controlled_media_adapter.py:49 | 取消时读取后台任务异常后重抛取消，保留主因，检查次因可定位 |
| job_worker/harness_job.py:820 | 最后一次 ACK 失败后继续撤销，检查重复日志与删除次序 |
| tools/log_query.py:62 | 关闭临时索引失败后继续清除，仅影响诊断工具 |
| sandbox_runtime/preview_cli.py:67 | 就绪超时后 stop 失败，原错重抛，需验证残留服务不会继续公开 |
| sandbox_runtime/projectfs.py:161 | 进度回调不影响读文件，符合隔离要求 |

## 重跑和证据边界

从规范工作目录执行，使用独立临时目录。探针只输出类别、计数和布尔值，使用 SQLite、合成输入和 MockTransport。
探针输出描述当下行为，退出码 0 只代表完成观测。修复前后对比下表，不能把它当作全绿门禁。

```bash
mkdir -p .data/tmp
python tools/error_boundary_inventory.py > .data/tmp/error-boundaries.csv
PYTHONPATH=src:tests .venv/bin/python tests/audit_error_propagation.py
```

| 注入 | 本次观察 | 复验目标 |
|---|---|---|
| 直接媒体已受理后失败 | 码一致，原因、建议、副作用、排查号不一致 | 五个字段均一致 |
| 503 无业务码 / 503 带 500100 | 两次领取分别共 1 / 2 次 POST | 未明确拒绝时均为 1 次 |
| 200 空对象 / 500090 / 400017 | 前两者均为成果无效，后者为输入拒绝 | 分别为提交未决、余额不足、参数拒绝 |
| 明确 429 | 推进租约后共 2 次 POST | 仅明确未受理可重试，验证上限和退避 |
| 查询 ID 错配 / 布尔状态 / 状态 5 / 状态 7 | success / success / pending / failed | 前两者不得成功，后两者保持等待和审核失败 |
| 合成敏感标记 | 6 类中 Bearer、token、路径仍可见 | 全部不可见 |
| 53 个已注册 Job 码 | 均有文案和建议，普通内部 detail 未直接投影 | 增加嵌套、关联号和跨出口等值校验 |

扩展回归共 69 个测试模块，996 通过、3 跳过。随后在独立 PostgreSQL 16 实例的三个一次性数据库补跑，
跨副本 Turn 准入和媒体全局准入通过，迁移用例失败且在新库再次复现。按用例去重为 998 通过、1 失败。
之前 228 项通过的子集不重复计数。数据库仅开放本机私有 Unix socket，测试后停止并移除。无真实付费生成，无生产故障注入。
没有执行全量真机、真实 GPU、真实供应商异常、全量浏览器场景。前端基线之后并行提交 682fdf4 调整了排队与终态显示，
再次查看发送代码时每次发送仍生成新键，F11 保持待验证。任务投影旧发布包需独立复核。

### 浏览器反向核对

前端版本 13a6904，构建成功，Vitest 92 项通过。使用独立静态服务和 Playwright 模拟 API，
不会写线上数据。工具失败与自动恢复两个脚本第一次 Chromium 页面崩溃，移除自定义 TMPDIR 后复跑通过，未判定崩溃根因。

| 脚本 | 已断言 | 仍未证明 |
|---|---|---|
| browser_tool_failure | 1440/390 宽度，旧泛化码、网络拒绝和技能不兼容，折叠命令与退出码 | 真实 CLI 嵌套报错和截断输出 |
| browser_recovery_autoclear | 1280/390 宽度，短暂错误静默、持续错误可见、恢复自动消除 | 写入成功丢回执后不会重复提交 |
| browser_turn_state_sse | 旧快照不覆盖新阶段、结束后清除等待 | 真网关断流后所有序号一致 |
| 同脚本 --allocation-timeout | 核对状态可见，失败后结束等待且刷新保持 | 新核对专用错误码与投影旧包一致 |
| browser_media_confirmation | 失败卡、重查、续轮后隐藏、工作区仍可查，含手机布局 | 模型是否实际收到同一失败原因，见 F01 |
| browser_execution_graph | 分支汇合、折叠、历史翻页、移动端 | 上游身份错配和副作用字段，见 F04、F06 |

### 组件回归索引

以下为第一遍 JUnit 按测试文件聚合，路径为 tests/test_名称.py。跳过项的独立 PostgreSQL 补测见上文。
测试文件通过仅证明其中已有断言，不代表所有路由或异常分支已覆盖。另用 tests/audit_error_propagation.py 逐项观察当前缺陷。

| 测试模块 | 通过 | 跳过 | 测试模块 | 通过 | 跳过 |
|---|---:|---:|---|---:|---:|
| adapters | 11 | 0 | allocation_dispatch | 16 | 0 |
| allocation_recovery | 20 | 0 | artifact_streaming | 4 | 0 |
| async_fault_injection_matrix | 3 | 0 | auth | 15 | 0 |
| background_api_errors | 4 | 0 | broker | 67 | 0 |
| checkpoint_versions | 4 | 0 | child_job_continuation | 2 | 0 |
| child_status_retry | 3 | 0 | codex_runner | 6 | 0 |
| controlled_media_adapter | 7 | 0 | controlled_media_runner | 7 | 0 |
| deepseek_runner | 3 | 0 | document_preview | 5 | 0 |
| domain_handoff | 11 | 0 | domain_lifecycle | 9 | 0 |
| error_envelope | 11 | 0 | error_messages | 10 | 0 |
| event_bus_boundaries | 1 | 0 | execution_graph | 16 | 0 |
| gateway | 20 | 0 | gateway_model_ingress | 20 | 0 |
| gateway_security | 55 | 0 | gpu_scheduler | 3 | 0 |
| harness_job | 55 | 0 | image_decompose_media | 23 | 0 |
| internal_tasks | 29 | 0 | job_acceptance | 1 | 0 |
| job_cancellation | 4 | 0 | job_cli_delegation | 12 | 0 |
| job_continuation | 8 | 0 | job_errors | 3 | 0 |
| job_worker | 58 | 0 | media_errors | 12 | 0 |
| media_job_adapter | 7 | 0 | media_jobs | 13 | 0 |
| media_reference_publisher | 10 | 0 | media_repository | 14 | 1 |
| media_worker | 75 | 0 | minimax_voice | 4 | 0 |
| model_activity | 17 | 0 | model_health | 30 | 0 |
| observability | 48 | 0 | persistent_workspace_primary | 3 | 0 |
| pixverse_v7_provider | 6 | 0 | project_uploads | 29 | 0 |
| projectfs_publish | 2 | 0 | provider_endpoint_failure | 6 | 0 |
| public_error_projection | 11 | 0 | request_admission | 2 | 0 |
| reviewer | 10 | 0 | runtime_event_journal | 4 | 0 |
| runtime_stream_buffer | 6 | 0 | sandbox_aliyun | 23 | 0 |
| sandbox_inspector | 25 | 0 | sandbox_ownership | 29 | 0 |
| sandbox_provider_contract | 7 | 0 | service_health_review14 | 20 | 0 |
| sessions | 1 | 0 | site_deployment | 3 | 0 |
| site_durability_review12 | 10 | 0 | site_repository | 2 | 0 |
| task_client | 4 | 0 | thread_pause | 9 | 0 |
| turn_admission | 7 | 2 | user_isolation | 9 | 0 |
| user_skills | 12 | 0 |  |  |  |

## 修复后复核（前文保留修复前证据）

| 编号 | 修改和复测边界 |
| --- | --- |
| F01、F06 | 详情、图、直接与迟到续轮复用公开媒体错误。隔离仓库对照详情和续轮的码、原因、建议、副作用、编号均一致。 |
| F02、F03 | 模拟两次领取，503 有无业务码及空 200 各只有一次 POST，进入核对。明确 429 保留有限退避。 |
| F04 | 查询结果缺 ID、ID 不符、布尔或非整数状态禁止发布。四份历史成功样本均有整数 ID。 |
| F05 | 六种合成敏感标记均未进入公开原因，嵌套诊断字段有负测。 |
| F07、F09、F10 | 同一 Job 的编号对齐。传输读中断映射稳定码，任务代理透传请求号，前端保留已知网关错误码。原线上 ReadError 具体触发点仍未证实。 |
| F08 | PixVerse 500090 映射余额不足，Tripo 区分限流耗尽、审核拒绝和过期。 |
| F11 | Chromium 模拟创建下一轮和追加消息丢回执，重发请求体和键分别保持一致。仅限当前页面最近 16 个未决写入，未验证跨刷新或真实重复执行。 |
| F12 | 待核对计数独立，任务页测试验证媒体原因、建议和编号。未批量刷新历史缓存。 |
| F13 | 旧表迁移在隔离 PostgreSQL 通过，保留迁移后约束校验，内部异常注释指出缺失检查项。未执行线上迁移。 |
| E14 | 来源任务缺失时延迟再查，只有 Core 终态才确认 outbox，覆盖缺失、等待、成功。 |

三轮 Python 回归分别通过 394、286、80 项，跳过 4、1、1 项，范围重叠。
前端 93 项通过，构建成功。Chromium 模拟接口覆盖 composer_latency、task_mode、
execution_graph、media_confirmation、tool_failure、recovery_autoclear。
故障注入使用模拟服务，未发起新付费媒体生成。

## 58 项可执行复核

下表按修复后的代码逐项绑定 pytest 入口，编号对应前文的故障源、传递路径和边界。
末列是该入口至少应通过的参数用例数。同一检查点对应的其他测试未计入。
在项目根目录执行 `.venv/bin/python tests/run_error_checkpoints.py`。脚本检查编号完整性，
逐项运行并核对 JUnit 结果，跳过项不计通过。常规运行不需要生产凭证。
这些断言覆盖组件或隔离链路，不能据此推断所有生产故障均已实测。

| 编号 | 已验证断言 | 可复跑入口 | 最少通过 |
| --- | --- | --- | --- |
| A01 | 注册会话写失败回滚账户和所有权 | `tests/test_auth.py::test_registration_session_insert_failure_rolls_back_account_and_owner_migration` | 1 |
| A02 | 入口饱和不占用其他类别 | `tests/test_request_admission.py::test_saturated_category_fails_fast_without_consuming_other_category` | 1 |
| A03 | 同请求仅保留原轮，另有真实浏览器丢包验证 | `tests/test_store.py::test_thread_turn_items_and_idempotency` | 1 |
| A04 | 追加投递与应用边界，另有真实浏览器丢包验证 | `tests/test_broker.py::test_broker_delivers_live_input_and_marks_it_applied_at_turn_boundary` | 1 |
| A05 | 交互投递断开返回可重试领域错误 | `tests/test_broker.py::test_interaction_transport_failure_is_retryable_and_returns_domain_error` | 1 |
| A06 | 旧代次不能完成新代次暂停 | `tests/test_thread_pause.py::test_old_primary_generation_cannot_complete_new_owner_pause` | 1 |
| A07 | 已承诺清理跨重启保留 | `tests/test_domain_lifecycle.py::test_committed_cleanup_decision_stays_pending_across_restart_until_confirmed` | 1 |
| A08 | 私有删除校验所有者和重复请求 | `tests/test_user_skills.py::test_chat_skill_delete_approval_is_owner_scoped_and_retry_safe` | 1 |
| B01 | 分配未决不得重建 | `tests/test_allocation_recovery.py::test_uncertain_creation_has_a_bounded_wait_without_reissuing` | 1 |
| B02 | 等待方丢失不得重复创建 | `tests/test_allocation_dispatch.py::test_waiter_loss_does_not_cancel_provider_create_or_duplicate_on_recovery` | 1 |
| B03 | 云端查询断连只重试原身份一次 | `tests/test_sandbox_aliyun.py::test_info_disconnect_retries_same_id_once_and_preserves_failure` | 2 |
| B04 | 持久目录旧租约不得推进 | `tests/test_persistent_workspace_store.py::test_stale_operation_claim_cannot_advance_or_complete` | 1 |
| B05 | 启动代理瞬时故障可重试 | `tests/test_runtime_client.py::test_runtime_configuration_retries_transient_proxy_startup_errors` | 1 |
| B06 | 无效快照回退且未启动模型 | `tests/test_broker.py::test_invalid_checkpoint_rolls_back_without_starting_harness` | 1 |
| B07 | 分片与提交丢回执后仍按摘要交付 | `tests/test_project_uploads.py::test_large_attachment_crosses_bounded_ingress_with_exact_commit` | 1 |
| B08 | 无效下载不能进入缓存 | `tests/test_projectfs.py::test_invalid_download_never_enters_cache` | 1 |
| B09 | 运行中不可接管，隔离所有者 | `tests/test_sandbox_inspector.py::test_sandbox_control_is_owner_scoped_and_blocks_active_turn` | 1 |
| C01 | 原生模型预算生效 | `tests/test_gateway_security.py::test_native_model_protocols_enforce_output_budget` | 3 |
| C02 | 恢复失败保留受理状态 | `tests/test_codex_runner.py::test_codex_runner_reports_accepted_input_when_post_turn_resume_fails` | 1 |
| C03 | Claude 等终态错误不得投影为成功，仅协议层 | `tests/test_adapters.py::test_terminal_protocol_events_preserve_failure_instead_of_claiming_success` | 1 |
| C04 | 退出前发布失败终态 | `tests/test_deepseek_runner.py::test_deepseek_runner_emits_explicit_failed_completion_before_exit` | 1 |
| C05 | 校验提示包含字段路径且不回显输入 | `tests/test_gateway.py::test_gateway_media_validation_reports_field_path_without_echoing_input` | 1 |
| C06 | 完整但损坏的记录不得跳过 | `tests/test_runtime_event_journal.py::test_execution_journal_fails_closed_on_a_complete_corrupt_record` | 1 |
| D01 | 预检拒绝时不持久化确认 | `tests/test_job_coordinator.py::test_provider_preflight_rejects_before_confirmation_persistence` | 1 |
| D02 | 分阶段故障下不盲目重放 | `tests/test_async_fault_injection_matrix.py::test_external_execution_fault_matrix_never_blindly_replays` | 3 |
| D03 | 已受理执行接管不再提交 | `tests/test_job_worker.py::test_full_worker_recovers_accepted_execution_without_resubmission` | 1 |
| D04 | 业务事实缺失进入阻塞 | `tests/test_harness_job.py::test_child_missing_business_fact_returns_blocked_not_failed` | 1 |
| D05 | 拒绝缺少校验及摘要变化 | `tests/test_reviewer_workflow_review15.py::test_review_rejects_missing_validation_and_changed_digest` | 1 |
| D06 | 缺音轨不能归因为基础设施 | `tests/test_controlled_media_adapter.py::test_transcribe_exposes_missing_audio_as_non_infrastructure_input_failure` | 1 |
| D07 | 租约过期等待进程消失，未操作物理卡 | `tests/test_gpu_scheduler.py::test_expired_gpu_lease_waits_for_process_absence_before_reuse` | 1 |
| D08 | 收集耗尽保留结构化失败 | `tests/test_job_worker.py::test_collection_retry_exhaustion_is_structured_without_resubmission` | 1 |
| D09 | 旧超时不取消已受理工作 | `tests/test_job_worker.py::test_stale_job_timeout_does_not_cancel_accepted_external_execution` | 1 |
| D10 | 续轮保留安全原因和建议 | `tests/test_job_continuation.py::test_failed_async_job_continuation_carries_safe_reason_and_guidance` | 1 |
| E01 | 一个草稿过期则整批拒绝 | `tests/test_media_jobs.py::test_media_batch_confirm_rejects_entire_batch_when_one_draft_expired` | 1 |
| E02 | 限流轮询跨进程恢复 | `tests/test_media_reference_publisher.py::test_rate_limited_asset_poll_survives_worker_replacement` | 1 |
| E03 | 图像业务错误与 HTTP 分类 | `tests/test_media_worker.py::test_image_provider_failure_preserves_safe_http_and_business_code` | 1 |
| E04 | 查询不可用保留原任务 | `tests/test_media_worker.py::test_video_poll_service_unavailable_releases_existing_provider_job` | 1 |
| E05 | 提交断连保持未知 | `tests/test_media_worker.py::test_happywan_video_submit_transport_failure_is_unknown` | 1 |
| E06 | 上传断连、无效 ID、限流，覆盖三种素材 | `tests/test_pixverse_v7_provider.py::test_reference_upload_failure_cannot_start_generation` | 9 |
| E07 | 二次领取不重放未决生成 | `tests/test_pixverse_v7_provider.py::test_submission_reclaim_does_not_replay` | 5 |
| E08 | 取消不接受其他任务结果，另有真实只读查询 | `tests/test_pixverse_v7_provider.py::test_cancel_cannot_consume_another_video_receipt` | 1 |
| E09 | 通过原声音身份核对 | `tests/test_minimax_voice.py::test_uncertain_clone_reconciles_by_deterministic_voice_id` | 1 |
| E10 | 缺任务号进入未知 | `tests/test_media_worker.py::test_tripo_success_without_task_id_is_unknown_not_rejected` | 1 |
| E11 | 明确拒绝后不得接管其他任务 | `tests/test_image_decompose_media.py::test_definitive_rejection_retries_without_adopting_other_task` | 3 |
| E12 | 下载失败只重试下载 | `tests/test_media_worker.py::test_provider_output_http_failure_schedules_safe_download_retry` | 1 |
| E13 | 直接续轮与公开回执对照 | `tests/test_media_repository.py::test_direct_failure_continuation_matches_public_media_receipt` | 1 |
| E14 | 缺来源或来源未终态不确认 | `tests/test_media_repository.py::test_media_authority_delivers_source_terminal_outbox_only_after_core_terminal` | 1 |
| E15 | 迟到成功只重开一次 | `tests/test_media_repository.py::test_late_success_reopens_batch_once_and_preserves_revision_on_retry` | 1 |
| G01 | 核对中与失败分开 | `tests/test_internal_tasks.py::test_unresolved_work_is_distinct_from_failed_and_running` | 1 |
| G02 | 仅连接失败切换副本 | `tests/test_task_client.py::test_task_client_fails_over_only_connect_failure_to_api_peer` | 1 |
| G03 | 续轮边与错误清洗 | `tests/test_execution_graph.py::test_execution_graph_connects_job_group_to_internal_continuation_and_sanitizes_errors` | 1 |
| G04 | 嵌套诊断不进入公开面 | `tests/test_public_error_projection.py::test_public_projection_removes_nested_diagnostics_and_keeps_one_job_identity` | 1 |
| G05 | Redis 静默回退数据库 | `tests/test_event_bus_boundaries.py::test_redis_connected_but_silent_has_bounded_database_fallback` | 1 |
| G06 | 迁移保留会话，另有 PostgreSQL 补跑 | `tests/test_turn_admission.py::test_admission_migration_preserves_existing_conversations` | 1 |
| H01 | 拦截路径及伪造错误码 | `tests/test_site_durability_review12.py::test_site_validation_failure_never_publishes_exception_text` | 3 |
| H02 | 预览转换超时清除暂存并保留原件 | `tests/test_document_preview.py::test_preview_timeout_does_not_cache_partial_pdf_or_remove_original` | 1 |
| H03 | 回执丢失重启后不重复生效 | `tests/test_domain_handoff.py::test_lost_reply_and_process_restart_deduplicate_committed_effect` | 1 |
| H04 | 主错误与清理失败各自保留排查编号 | `tests/test_public_error_projection.py::test_cleanup_failure_does_not_replace_primary_job_failure` | 1 |

### 第二轮修复与发布记录

应用提交 `e588837`，基线 `f0ea115`。本节更新前文的待验证状态。

- **A03、A04**。同一标签页先保存请求指纹、幂等键和目标，最多保留 16 个未决请求。
  使用会话存储，禁用时仅保留内存。消息正文、附件内容及凭证均未写入该记录。
  Chromium 对线上已提交的创建和追加请求各丢弃一次响应，刷新后重新输入原消息。
  两次重试都复用原键，前后响应身份一致，创建只查到一个 Turn，追加只查到一个输入，
  两次真实 Ali Codex 执行均进入 COMPLETED。未覆盖关闭标签页、跨设备或编辑后重发。
- **A07**。创建测试清理首次返回 409。Core 原删除操作记录为
  `refused / remote_obligations_pending`。媒体完成通知获确认后，校验该合成会话的
  标题、创建时间、唯一终态轮次、所有者和原操作身份，使用同一协调器重试，
  状态从 pending 变为 completed。追加测试的清理返回 202，两个测试 Thread 均已消失。
- **B07、F09**。按 12 月 15 日故障的 Turn 和时间回查 PlatformWorker，
  `input.materialize.failed` 的调用栈为 `_materialize_attachments → put_attachment →
  _request_with_startup_retry`。四次 sandbox-runtime PUT 读断连，Runtime 执行 ID 为空。
  与[原事故及发布记录](ali-large-attachment-transfer-report.md)相符。单次整包 PUT
  的问题已由 `09c0219` 改为超过 4 MiB 分片提交。本次使用相同大小的独立合成附件
  35,719,156 字节在实际 Ali 沙箱完成执行，未读取原附件或重放用户任务。
  分片和提交丢回执、传输耗尽映射 `attachment_transfer_failed` 由隔离测试分别验证。
- **E06–E08**。三类素材分别注入读断连、布尔 ID 和 429。查询身份不匹配时取消仍待核对。
  用生产适配器只读回查已有的四个 PixVerse 任务，文生、图生、融合、组合均成功，
  返回 ID 匹配。没有新建付费媒体任务，错误注入使用模拟 HTTP。
- **H01、H02、H04**。站点验证错误只允许已登记的码，未知异常统一映射
  `site_archive_invalid`，同时覆盖持久化前和历史读取。测试注入私有路径、伪造码和已知码。
  补测预览超时无缓存残留、主错误与清理失败各自保留排查编号。
- **回归范围**。Python 主回归 969 通过、3 跳过，三个跳过项均已在独立 PostgreSQL
  补跑通过。隔离库还验证任务投影、跨域媒体交接、Job 和续轮并发，合计 11 项。
  补充回归分批通过 56、89、90、20 项，范围有交集。前端 95 项通过，构建成功。
  API、TaskClient 各两副本经 Nginx 验证，SiteWorker、TaskProjector 更新完成。
  6 个进程的发布摘要均与选择记录一致，四个 HTTP 健康入口均返回 200。
- **边界**。矩阵不等价于 58 项生产破坏性注入。没有中断用户执行、强制断开线上 Redis、
  停止 GPU 进程或在真实供应商制造重复扣费。已知异常、合成输入和实际在线结果分开记录。

统一入口复跑结果为 58/58 个检查点。默认环境 79 项通过、1 项 PostgreSQL 迁移跳过；
设置 `PARALLEL_TEST_TURN_MIGRATION_POSTGRES_URL` 为一次性空库后，80 项通过、0 跳过。
