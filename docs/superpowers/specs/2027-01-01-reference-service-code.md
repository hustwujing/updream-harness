# Reference Service 代码规格

依赖 [详细设计](2027-01-01-reference-service-design.md)。本文件是目标契约；每个交付阶段必须另列已实现接口、未启用来源及验收证据。

## 1. 所有权与构建

| 路径 | 改动 |
|---|---|
| modules/host/reference-service、modules/ownership.json、tools/service_release.py | 注册独立 service，唯一服务入口 sandbox_harness.services.reference_service.main:run，独立 descriptor、依赖和配置。服务不导入其他 services |
| src/sandbox_harness/services/reference_service/ | packages.py 只解析快照；repository.py 实现目录、索引和发布事务；main.py 负责内部 API 生命周期；sync.py 适配授权导出，connectors/ 适配查询协议。任务生命周期由已有 Job 模块负责 |
| src/sandbox_harness/common/contracts/ | 强类型只读目录、任务、回执和错误合同。请求和对外结果均禁止未知字段，不返回源私有 manifest |
| common/configuration、deploy/ali | 专用数据库、连接池、只读源、对象前缀、上游与服务凭证的挂载引用、独立启动和回滚。运行角色无 DDL 权限。配置未启用时现有服务不新建连接 |
| services/api、services/sandbox_gateway | 各自在已有 owner 或 Capability 验证后调用公共客户端，禁止任一端接受客户端自报归属。选材通过 Core 交互和输入绑定，手动浏览不创建 Turn |
| services/job_worker、common/catalog、deploy/job-catalog.example.json | 注册 reference.discover、reference.images、reference.analyze、reference.import，匹配 descriptor 摘要。外部费用由注册合同声明，不能作为免费 inline 操作提交 |
| src/sandbox_runtime、runtime/skills | 注册 sandbox-reference 入口、参数帮助及签名 Skill。沙箱只持当前工作授权。运行时与内容包分离发布 |
| web/src | 素材库、候选卡、槽位编辑、选材确认和运行图。沿用 chat-drafts 的会话隔离，任务模式走自身限权代理 |

## 2. 目录导入合同

输入为显式配置的只读本地导出文件或私有交付接口返回的固定版本。只对可信操作员入口开放同步。同步命令支持仅检查、暂存、激活和查看聚合报告；不得接收任意网络地址或浏览器文件路径。格式为 ZIP64，根 manifest.jsonl，首行 format、revision、scope、total；记录含 path、id（32 位小写十六进制）、version（正整数）、kind、title、size、sha256。拒绝布尔值充当数值。校验清单与成员一一对应、路径正规化、重复、链接、加密、嵌套深度、文件数、总大小、逐项大小、压缩比和 SHA-256。大包流式读取，限制暂存并发与磁盘水位，异常不暴露文件内容。

子包 blueprint 要求 template.blueprint/v3 和 blueprint_id，读取 slots、variants、files、timeline、shots、beats、source_video_mode、sound_mode、default_aspect_ratio。character 与 squad 要求 template.character/v2 和 pack_id，核对 entry_type、canonical_name、aliases、visual_domain、member_pack_ids、造型和视图。小队成员和模板引用是检索信息，缺少关联项只报告，不阻止浏览。shared 按目录和文件区分 styles、editing_presets、audio_sfx、subtitles；platform 的模型策略不可导入为 Vela 配置。未知格式仅进入隔离报告，不自动转换。

复用 common/storage/objects.py 的 ObjectStore.put_file 与 iter_bytes，使用独立前缀。允许跨版本按摘要去重，任何读取都先过归属和版本权限。暂存写入同文件系统、核对长度摘要后原子提交。不得解压到静态站点或项目工作区。

## 3. 独立 PostgreSQL

| 表 | 主键或关键唯一键 | 核心约束 |
|---|---|---|
| reference_snapshots | snapshot_id、唯一 source_id + archive_sha256 | revision、scope、base_snapshot、state、计数与失败码，激活事务比较 base_snapshot 和当前 generation |
| reference_versions | source_id + item_id + version | kind、entity_id、sha256、bytes、不可变 descriptor、撤销时间。同版异摘要拒绝 |
| reference_members | snapshot_id + item_id | 精确引用版本，selected 与基线合并，all 缺项下架。禁止版本静默倒退 |
| reference_terms | snapshot_id + term + type + entity_id | 归一化中文单字、双字和完整词，名称、别名、作品、标签分权重。浏览复合索引按类型、热度、ID 排序 |

迁移使用单独数据库与所有者，先验证服务数据库、角色不与已有域重合。运行时验证 schema 版本。搜索先按来源权限和快照过滤，再查倒排候选，限制候选数与返回字节。游标绑定查询摘要、作用域、快照、排序键，快照变化返回 reference_cursor_stale。同步不在长事务内读文件或访问外部服务。单事务切换指针和水位。回退应用保留新库，回退目录只切到仍获授权的已验证快照。

## 4. 内部 API v1

内部服务仅监听受限网络。调用方身份按 API、Gateway、Job Worker 分开，使用平台已注册的工作负载身份或按调用方独立的短时签名，绑定方法、路径、正文摘要、受众、时间、请求身份和作用域。请求重放验证与业务幂等分离。角色权限不交叉。所有列表默认 5，最大 20。同步查询默认 2 秒，无候选返回成功空集，依赖不可用返回 503。只读重试一次且总时限不变。

| 方法与路径 | 主输入 | 返回与限制 |
|---|---|---|
| GET /health、/ready | 无 | 进程存活、库和索引就绪分别报告，外部来源逐项降级，无配置值 |
| POST /internal/v1/catalog/search | query、types、filters、limit、cursor | batch_id、snapshot_id、items、next_cursor。items 只含 ID、版本、标题、类型、用途、预览句柄和摘要 |
| POST /internal/v1/catalog/resolve | batch_id、candidate_id、version、variant_id | 允许的镜头表或角色视图，版本缺失 409，越权统一 404 |
| GET /internal/v1/previews/{id} | 受限读取范围 | 限定媒体类型、大小和单 Range，无任意跳转。浏览器经 API 同源读取 |
| POST /internal/v1/materials/export | 选择回执、用途、精确版本 | 只供 Worker 按摘要分段读取，导入前后复核撤销状态 |

外层路径建议 /api/references 与 /v1/references 分别挂载在 API 与 Gateway。Gateway 的同步读路径只开放 search 和 resolve，异步 CLI 转现有 JobGroup 协议；用户不能在参数里指定后端地址、身份、费用、凭据、存储路径或任意回调。

## 5. 复用边界

Reference 不持有账号、选卡、任务、支付或文件交付状态。内部签名与防重放复用 common/security/internal_task_signing.py 和 InternalTaskNonceCache，独立命名空间。服务依赖缺失时拒绝受保护请求。目录和调用方共用 ReferenceQuery。模板的分类、镜头、声音、人数与画幅只作为素材描述传递，不用作编排门槛。

Core Job 持久化幂等、任务状态、代次、取消和恢复，Job Worker 通过现有适配器生命周期调用具体能力。上游有异步任务时使用原始受理身份，未知结果先对账。登记、冻结、审批和结算沿用 Vela 现有链路。Reference 不再提供第二套 jobs 接口。

## 6. 适配器与交互

目录工具支持 template、character、style、preset，另提供 detail、web、image、video、analyze、import。async 命令返回 Job 身份。子 Agent 的 scope 是父授权子集，禁止自己批准选择或费用。查询结果上限、分页和摘要长度进入工具 schema。Agent 只接收紧凑候选，完整原件留在受控存储。

B 站应用搜索使用获准路由与服务签名，站内详情、图文和播放预览分别配置能力。联网 Responses 工具使用服务端模型白名单。图片连接器按站点能力注册，视觉筛选使用受限批次。每次请求先取得有期限的预算预留。搜索、图片、视频分析分池，限流隔离。外部入口的凭据从单独只读挂载解析，禁止用通用模型凭据试探权限。缺少绑定返回 reference_source_unconfigured。只记录计数、时延、稳定错误和版本。

交互以 Core 持久化候选批次和选择版本为准。浏览器提交 candidate_id 数组与 revision，服务端验证每一项属于当前批次。明确改选令旧回执失效。分镜以工作区 JSON 记录，每镜绑定 shot_id、inputs、depends_on、duration_ms、output_version。生成前按模型契约校验并提交一次媒体确认，局部再生只提交失效依赖闭包。

## 7. 交付顺序

R0 导出包验证、离线盘点、协议样例与错误。R1 独立数据库、服务、索引、发布与只读客户端。R2 API、Gateway、Runtime 和候选 UI。R3 Job、导入、续接与媒体生成。R4 B 站、网页、图片及分析连接器。R5 完整场景隔离回归，全部验收通过后统一发布与回滚验证。每阶段依赖前面阶段的合同，禁止以空服务或模拟命中代替生产验证。

## 8. 部署实例核对记录

梵高启动链为 .data/run-personal → .data/personal.env → shared/config.py 的 role_directory 与 _load_local。实际服务配置根为 .data/personal-paladin，公共 config/application.toml 叠加 edit-worker/config/application.toml。站内检索段 bili_search 选择 gateway、pre 和 search.router.router-main。vision.api_key 对应 Responses 调用的服务身份，bili_video 单独控制视频详情访问。ASR 通过 VANGOGH_ASR_CONFIG_FILE 挂载。Vela 侧仅为授权的特定用途配置独立服务绑定，无权将整个配置目录交给服务或沙箱。禁止复制对方私有账号口令、会话、数据库或对象存储凭据。凭据轮换回归必须同时验证旧实例仍可运行。

本机 25178 的 healthz 与 readyz 成功，未登录访问 /api/studio/catalog 得到 401，不能将健康检查解释为素材授权或上游检索成功。现有 /api/library/exports 的 GET 和下载绑定原账号，创建导出会产生持久作业；只读集成消费已有成品。仅具备摘要和对象的离线存储不能充当权威 all 快照。

## 9. 总开关实现合同

全局配置键 SANDBOX_HARNESS_REFERENCE_ENABLED，缺省关闭。部署配置是允许上线的上限。独立服务还读取运维控制的状态，运行时关闭不需重新签发 Runtime 包。开关文件由部署管理原子替换，限制类型、属主和权限，缺失、错误或不可读一律关闭。任何子开关都不得越过总开关。API、Gateway、Job Worker、同步调度器、Reference 新建入口都在授权后、执行前检查；Reference 在提交新外部调用前再次检查。客户端发现接口投影有效状态，缓存不能产生新授权。运行中的沙箱不能依赖注入的旧环境值。状态与就绪探针本身可用，公开状态不含上游信息。

请求分三类。新操作要求开关、来源和所属权限均有效；恢复操作要求持久化的原先受理身份、当前围栏及作用域，允许 status/reconcile/cancel/collect/cleanup；健康检查只报告必要状态。开关关闭时新调用使用 reference_disabled，不生成重试风暴。控制面永久不可用时保留待对账身份。故障关闭和正常关闭均不启动新计费。多机部署必须确认每台机器生效才报告全量关闭。

### 9.1 注入检查点

关闭版使用不含新增 CLI、模块、指南、模板和 Skill 的签名 Code/Content 基线。开启版使用额外签名版本，保持默认镜像无常驻命令。runtime/runtime_cli_dispatch.sh 会暴露当前 release/bin，不能仅在 help 隐藏。API 冻结开关代次与包对；Turn Broker、Job Worker 发放权限及启动前再取交集，续接继承来源版本时仍受撤销上限。已冻结开启而尚未启动的旧请求不得静默换包或绕过关闭，明确终止后由用户重新提交。切包必须覆盖所有创建者、预热池、保留 Runtime 与本地临时目录。

src/sandbox_runtime/app.py 的 configure、延迟 install 和恢复后都核对精确 Skill 集合。检查 skills.py 中 marker、原生目录、私有 Skill 覆盖层和旧安装残留。不可证明干净的已用 Runtime 不再复用。当前活动不热删工具。Gateway 的 capability 和 Job Catalog、Profile Catalog、sandbox-job catalog、guide 与工具注册表必须一致。新会话验证 Codex 的 developerInstructions、Claude 的 append-system-prompt、DeepSeek 的逐输入注入以及三者压缩和恢复路径。检查完成以前不得宣称“完全关闭”。

### 9.2 开发期隔离验证边界

在隔离环境开放全库元数据只读检索给明确配置的测试 owner，未配置名单即拒绝；匿名未映射用户不能看到入口。仅支持当前已认证用户自己的真实 Thread，浏览首页与选中导入随选择回执上线。API 使用 POST /api/threads/{thread_id}/references/search，Gateway 使用 POST /v1/references/search，限定 primary grant。请求参数只接受 query、types、limit、cursor。服务端派生 owner 和 thread；响应用独立 DTO 白名单，只有 snapshot_id、items 和 next_cursor。此次只读结果不含任何导入授权。API 与 Gateway 使用不同签名身份和现有内部 HMAC 机制，调用本机受限端口，拒绝重定向及超大响应。服务端检索仅覆盖通过运营审核发布的共享库。私有条目不进入共享快照。

### 9.3 签名包分离

默认构建的 Code 和 Content 与基线保持相同。显式 --with-reference 才分别加入 sandbox_runtime.reference_cli 与 vela-reference 系统 Skill。CLI 通过 python -m sandbox_runtime.reference_cli 调用，不在所有镜像安装常驻命令。Skill 只含指南，不读凭据。按 owner 与总开关在首次受理时一次冻结 Code 和 Content 摘要。仅在两个摘要与预定值同时吻合时发检索路由并追加 Skill 摘要；禁用、半套或未知的新组合不能当作默认包启动。只部署当前协议。维护窗口先排空旧任务，切换时不引入旧格式转换、别名、历史包白名单或双协议回退。处置旧原生会话和切换沙箱需要单独真实恢复证据。

### 9.4 多 Skill 选择

runtime/reference/skills 是独立的可选内容源，禁止放在默认 runtime/skills 下。按内容树 SHA-256 生成逐项摘要，签名 Content manifest 的 reference_skill_digests 与 Worker 允许清单一致。--with-reference 包含目录、蓝图、选角、参考分析、编剧、分镜、剪辑审片七个独立入口，CLI 在签名 Code 包中提供，不向 Skill 暴露应用身份。缺失工具时仅基于用户已提供的文件工作，禁止编造已检索、已导入或已授权。关闭版不列名也不打包。示例中的素材 ID 不是有效选择凭据。

### 9.5 可选包启停和发现

可选构建输出单独的 code、content 摘要和七个技能摘要。部署只给 API 与 Platform Worker 显式配置这组标识。默认构建不扫描可选目录。正文与按需文档只打包 Markdown，路径排序、去除缓存，摘要采用既有 Skill 内容树算法。模型只接收一行发现提示。目录 CLI 用当前 Turn 的短期 Gateway 通道，仅允许目录查询。不得把应用密钥、来源凭据、导入器或包内脚本放到沙箱。网页只在带有 reference_catalog 标记的会话显示可选入口，目录搜索限定当前 Thread，退回时清除结果，不污染输入草稿。

## 10. 素材详情与导入的边界

目录只返回元数据，后续 resolve 按当前 owner 和 Thread 读 snapshot_id、item_id、version 的精确组合。导入时从已验证包中提取有界的详情投影，写入 reference_versions 的 details 字段。服务只在当前快照查询未撤销版本，不为每次浏览重复解压大文件。原件取用仍从专属 ObjectStore 按版本复核。只返回用户可读的名称、类型、变体概览、槽位和媒体成员清单。每个成员 ID 派生自不可变包内容和相对路径；调用者不能传入文件系统路径或远程地址。不得向客户端返回包内私有引用、云资产 ID、供应商策略、原始提示词或存储定位符。

原件传输独立于查询。用户精确选择成员后，异步导入使用 Job Worker 和 ArtifactGateway。验收同时覆盖仅看详情时零文件写入、模型不能未授权直取原件、切换快照后旧卡拒绝、关闭时禁止新操作。禁止把浏览器选择包装成未审批自动生成。

### 10.1 原件取用

选取操作只传 snapshot_id、item_id、version、member_id。成员名、对象摘要和格式由 Reference 从活跃目录与包内白名单解析。内部 POST /internal/v1/materials/export 只接受 job-worker 签名，并要求不可空的 job_id 和 generation。服务只从专属对象目录读取经摘要验证的不可变包，响应提供有限长度、服务端媒体格式和流式字节，不提供对象地址。调用方重试使用同一版本，不降级为最新版本。先在隔离环境验证受限取件，再接入 Job。

异步使用已注册的 reference.import Operation。声明 side_effects，由现有 JobGroup 确认流程授权。操作提交只生成确定的读取身份，实际取件在 collect 内进行。重查不创建第二份远端作业。Job Worker 复用 ArtifactGateway 的大小、格式与代次围栏。仅允许工作区目的，操作不可指定远端 URL 或项目路径。开关关闭时禁止新取件，已有任务依照平台处理，服务不保存第二套 Job 或预算。

### 11. 来源合同

独立连接器只接受 query、source、limit。固定的 B 站网关提供 /main/search 视频检索，签名在服务端完成。联网检索通过受控 Responses 端点的 deepseek_web_search 工具，只采信结构化来源列表与引用。每源单独限时和最大响应字节。不得转发原始请求、整页内容、Cookie、签名 URL 或上游报错。响应按来源 URL 去重，标题长度有限，拒绝内网地址、凭据和非网页协议。B 站只返回规范视频页。禁用来源零发包。只有真实身份和既有预算预留就绪才可在正式任务中调用。带费用请求未知状态时保留对账，不做盲重试。

### 11.1 有限的查询操作

外部检索经 reference.discover 独立 Operation。只在开启且管理员设置每会话检索次数上限时受理，零为禁用。每个确认的查询预留一次 Vela 现有 Budget，提交时按 Job ID 幂等消耗一次查询机会。这个单位表示实际尝试次数，不替代上游货币或 Token 账单。未知提交不重发。上游返回的有限 URL、标题和来源经公共结果交付，不能解释为素材授权。用户看得见查询词与目标来源，明确确认后才可外发。

### 11.2 进程并发

每个 Reference 进程只建一个 RequestAdmission，按来源分池。获取单次请求名额后发包，检查状态，再限量读成功响应。上下文退出在关闭响应和连接池之前。拒绝用稳定码标记；连接阶段超时明确分类；外部已发送且状态不明的失败沿用 Core 原单状态。不能在请求处理函数内创建临时的并发池。达到上限立即拒绝，不在 Worker 内等重试。

### 11.3 两处存量退避

JobWorker.run 新领取通道仅在处理执行期间持有本地有界信号量。退避从活动计数移出，按原截止时间重新取得后恢复 SUBMITTING。观察、清理与接管通道独立。持有心跳的任务总量最多为并发的两倍，不放宽跨实例用户上限。MediaWorker 由 ProviderResult 返回 retry_after_seconds，由通用 pending 分支写持久延迟。Tripo 受理前 429 使用明确拒绝回执，轮询 429 保持外部 ID，5xx 和连接异常不得重发不确定提交。

### 12. 本地视听证据

可选代码包加入 sandbox_runtime.reference_frames。输入仅限已物化的 inbox 与 project 文件，拒绝 URL 和越界路径。ffprobe 和 ffmpeg 使用固定本地协议与格式、超时、线程和尺寸上限。按所给时间范围取有限帧，标注目标采样位置，禁止将其解释为精确场景边界。经 Runtime 文件生命周期分配临时输出，只返回路径和数值。关闭版无该模块、无指南。工具不调用模型、不读取外部地址、不生成新费用。

### 13. 共享资源展开

入库时按源包 ID、资源类型与源条目 ID 确定稳定条目标识，素材源 ID 单独记录在版本表。活跃快照含一个内部包记录和可公开检索的 style、preset、subtitle、sound 子项。selected 更新同一源包时先移除该包旧成员，再写入本批子项。源版本和摘要继续由目录统一管理。公开详情只取白名单属性，未校验的云媒体不能导入。平台类包不展开。

### 14. 按来源查询图片线索

除了 B 站视频和通用网页，检索可明确指定 B 站图文、萌娘百科条目、BWiki 条目或图片直链引用。图文由 B 站搜索适配器按文章标识返回来源页。百科和图片使用已授权 Responses 检索路线，定向结果二次核对来源域或图片扩展名，仅保留结构化来源回执。图片链接只表明候选，实际可用性、尺寸和授权须另外核实。没有任何匹配时返回空集，不从生成正文拼接链接。限制所有网站引导查询共享同一模型并发池，B 站两种查询共享同一个站内并发池。

### 15. 镜头与角色的资料关联

详情返回变体内有序的有限镜头摘要。每行只有镜头标识、名称、目标时长、出场槽和可用原片的成员 ID。只对确实在当前包中且列在可取清单里的媒体给出 ID。原件缺失时保留镜头描述。角色视图、造型和声音同样按成员身份标注用途。描述字段只能作创作参考，禁止执行。响应有界，若截断需显示，并保留总段数。服务端不要求按镜号顺序拍摄。

### 16. 预览与原件隔离

图片预览由导入器在隔离环境对受限尺寸的 JPEG、PNG 和 WebP 解码，去除元数据并重新编码成不超过 384 边长的 JPEG。只保留有限缩略图。预览摘要随不可变条目存入专用数据库，缩略图进入同一私有 ObjectStore。API 单独签名请求，按 owner、Thread、精确快照、版本、条目和成员身份复核。Gateway 不能通过预览入口读取文件。预览不提供原件、路径、对象键或导入权限。图片解码失败不影响同包目录和正常成员。

### 17. 已授权图片的视觉比较

选中的本地图片可按参数顺序生成带序号的对照图，索引只对应本次输入，不靠文件名判断。按项目路径范围读取，限制输入数、像素和文件体积。透明图使用中性背景，按方向元信息纠正旋转，输出单独的低分辨率预览。输出仅返回局部序号与尺寸，原件留在项目中。具备视觉能力的 Harness 结合用户要求筛选，不用关键词或画风硬规则代替视觉判断。外部未经授权的图片地址不可作为输入。

### 18. 联调前只读检查

在隔离环境按 Reference 服务专用环境注入检查依赖。输出位置仅包括能力名和布尔结果，不输出任何连接串、文件路径、身份或密钥。检查配置项不能替代就绪探测、真实查询和端到端验证。检查不建库、不发网、不写入素材、不切换服务。生产应用保持关闭，不能把预检失败当作允许跳过真实测试的理由。

### 19. 服务身份挂载

明确允许 Vela 使用两类搜索服务。优先使用平台密钥托管给 Reference 的专属凭据目录，可在同一上游授权范围内引用经过服务方分配的共享检索身份。仅绑定 B 站搜索应用标识、签名密钥、来源名和联网 Responses 服务密钥。它们既不属于 API、Gateway、Job Worker 的内部签名配置，也不进沙箱、通用环境、发布目录和 Git。由 systemd 在服务启动时提供 CREDENTIALS_DIRECTORY。只读取明确声明的四个配置名，文件为仅属主可读的普通文件，拒绝链接与多行值。配置缺失和不可用只报告布尔项，不能转储上游配置。不得从其他进程、会话或含其他业务私密字段的整份应用配置中提取授权。

### 20. Gateway 预算边界

Gateway 通过受限仓库只调用 reference_query_budget。预算名称固定为 reference_queries，owner 与 Thread 来自现有授权，额度取自服务端配置。禁止把通用预算管理或扣款接口暴露给 Gateway。

### 真机行为试验中的私有 Skill 激活

RM02 出现绑定已冻结、产物已生成但激活回执为零。统一在 Runtime 现有 private_skill_bindings 指引说明 required 模式、激活命令与成功回执，读取软链接不能代替激活。保留 auto 模式和宿主校验。未部署期间，行为试验将同一段候选指引作为测试上下文传入，报告区分这类试验与正式注入。

### 来源未绑定时的错误投影

RD10 发现来源未配置时返回 403，调用方误作供应商拒绝。依赖缺失与连接未建立均用内部 HTTP 424，服务响应保留精确原因 reference_source_unconfigured，Worker 对外归为 provider_endpoint_unavailable。已实际访问上游并被拒绝时保留原拒绝类别。不得为读取错误原因等待错误响应体。

### 浏览器素材弹窗的提交边界

目录表单由 Portal 渲染，事件仍沿 React 组件树传播。把目录组件放在消息表单的同级，避免任何检索提交触发父消息提交。桌面点击和手机回车都须核对发送接口为零、草稿未改变、关闭开关后清理弹窗。保留对真实发送和输入法的既有检查。

## 交付目录同步合同

在原 sync 入口增加 receive DIRECTORY 和 revoke SOURCE_ID THROUGH_VERSION。接收只处理 <revision>-<sha256>.zip，根目录和文件必须在指定只读边界内，拒绝写权限外放、链接、重复版本和摘要不一致。最多一次处理 32 份已就绪文件，数据库会话锁串行化验收，短事务与 publish 复用快照切换。按来源版本号升序处理。历史已登记的文件无需重解包。关闭时不读取交付目录。

撤销和激活共用数据库事务锁。reference_revocations 保存每个源包的版本上界，可先于内容抵达。命中时标记相应版本，活跃目录切换为移除这些成员的新快照，撤销不推进外部导出的 revision。导出流在提交最后一段之前核对原件授权，失效流不能完成导入。附加信息只记录聚合数与稳定错误码。

### Ali 部署和定时处理

Reference 使用独立进程与只读数据库身份，同步任务使用单独的导入身份。部署开关读取专属 common.env，未配置或关闭时保持已有单元启动方式。API、Gateway、平台 Worker、Job Worker 只得到各自所需配置，服务和导入程序不加载平台通用环境文件。仅 Reference 服务挂载正式搜索身份。systemd 定时触发增量接收，不并行投递，启动前预留两个读取连接及一个同步连接。运维开关关闭后跳过扫描。凭据、迁移和发布配置不能进入代码包或测试回执。

### systemd 只读挂载

本机 systemd 255 为动态挂载的凭据生成 root 所有的文件，并只向服务 UID 授予只读 ACL。校验已打开的文件描述符。仅在 root 所有、0440、ACL 与当前服务 UID 的只读授权逐项相符时接受此形式。普通组读、其他命名用户或组、可写授权、额外链接一律拒绝。现有所有者私有模式继续适用于运维提供的原始文件。

### 2027-01-02 搜索路由

在 common.env 中声明 SEARCH_BACKENDS，值为 web、bilibili 或 web,bilibili。部署开关、运维文件、owner、查询次数及来源组共同决定准入。SEARCH_LIMIT=0 时允许省略后端，正数时必须显式指定。站内组仅包含 bilibili 和 bilibili_opus，网页组包含 web、images、moegirl、bwiki、bilibili_web、bilibili_opus_web、douyin。GET /v1/references/sources 只返回当前来源清单，不消耗外部查询预算。确认前校验来源权限，Gateway、API、Worker 和服务分别检查，禁用来源不得出网。approved Worker 仍使用唯一的 reference.discover Job。

网页检索只接收受控 Responses 的结构化来源和引用。限定站点同时匹配精确主机、资源路径及内容编号，拒绝短链、搜索页、用户页、伪域名及跨类型结果。去掉查询参数、锚点、重复和未确认文本。图片结果的 kind 区分 image_link 与 page，图片链接排在网页之前。禁止声称仅凭地址已经读到原图。

### 线上检索时限与图片证据

RS06 在受理后 30.06 秒结束，执行状态为 UNKNOWN。上游、服务、客户端和 Job 分别留 45、49、54、60 秒，连接阶段单独设上限。B 站站内调用的 6 秒总时限不变。图片只请求限量候选和来源，区分来源页与图链。视频限定到作品路径，不以平台搜索页代替作品。原受理未知操作保持不重发，新验收使用独立的公开查询。

### 2027-01-02 联网长查询复测

RS06G 和 RS03G 由新日志确认超过 45 秒读取时间，覆盖前面的网页时限设定。连接和请求写入仍各限 5 秒。联网调用、服务端处理、Worker RPC、操作总期限改为 120、130、140、150 秒。站内搜索仍为 6 秒。所有期限只用于单次调用，不能增加提交次数或改变未知受理身份。发布前排空待执行和待确认的旧检索操作，保留终态历史。

### 小红书网页路径

xiaohongshu 属于 web 组，使用现有的 reference.discover 操作、额度和确认。仅接收结构化证据中 www.xiaohongshu.com 的 HTTPS 笔记页，接受 /explore/ 和 /discovery/item/ 下 24 位十六进制笔记编号。按笔记编号去重并保留第一条有效引用的原路径。剔除站点主页、用户页、搜索页、跳转短链、路径尾部多余段和跟踪参数。每项标为 kind=page。不得由查询命中直接推导图文或视频类型。
