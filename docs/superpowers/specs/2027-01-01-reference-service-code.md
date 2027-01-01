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

R0 导出包验证、离线盘点、协议样例与错误。R1 独立数据库、服务、索引、发布与只读客户端。R2 API、Gateway、Runtime 和候选 UI。R3 Job、导入、续接与媒体生成。R4 B 站、网页、图片及分析连接器。R5 真实场景回归、限用户灰度、全量与回滚。每阶段依赖前面阶段的合同，禁止以空服务或模拟命中代替生产验证。

## 8. 部署实例核对记录

梵高启动链为 .data/run-personal → .data/personal.env → shared/config.py 的 role_directory 与 _load_local。实际服务配置根为 .data/personal-paladin，公共 config/application.toml 叠加 edit-worker/config/application.toml。站内检索段 bili_search 选择 gateway、pre 和 search.router.router-main。vision.api_key 对应 Responses 调用的服务身份，bili_video 单独控制视频详情访问。ASR 通过 VANGOGH_ASR_CONFIG_FILE 挂载。Vela 侧仅为授权的特定用途配置独立服务绑定，无权将整个配置目录交给服务或沙箱。禁止复制对方私有账号口令、会话、数据库或对象存储凭据。凭据轮换回归必须同时验证旧实例仍可运行。

本机 25178 的 healthz 与 readyz 成功，未登录访问 /api/studio/catalog 得到 401，不能将健康检查解释为素材授权或上游检索成功。现有 /api/library/exports 的 GET 和下载绑定原账号，创建导出会产生持久作业；只读集成消费已有成品。仅具备摘要和对象的离线存储不能充当权威 all 快照。

## 9. 总开关实现合同

全局配置键 SANDBOX_HARNESS_REFERENCE_ENABLED，缺省关闭。部署配置是允许上线的上限。独立服务还读取运维控制的状态，运行时关闭不需重新签发 Runtime 包。开关文件由部署管理原子替换，限制类型、属主和权限，缺失、错误或不可读一律关闭。任何子开关都不得越过总开关。API、Gateway、Job Worker、同步调度器、Reference 新建入口都在授权后、执行前检查；Reference 在提交新外部调用前再次检查。客户端发现接口投影有效状态，缓存不能产生新授权。运行中的沙箱不能依赖注入的旧环境值。状态与就绪探针本身可用，公开状态不含上游信息。

请求分三类。新操作要求开关、来源和所属权限均有效；恢复操作要求持久化的原先受理身份、当前围栏及作用域，允许 status/reconcile/cancel/collect/cleanup；健康检查只报告必要状态。开关关闭时新调用使用 reference_disabled，不生成重试风暴。控制面永久不可用时保留待对账身份。故障关闭和正常关闭均不启动新计费。多机部署必须确认每台机器生效才报告全量关闭。

### 9.1 注入检查点

关闭版使用不含新增 CLI、模块、指南、模板和 Skill 的签名 Code/Content 基线。开启版使用额外签名版本，保持默认镜像无常驻命令。runtime/runtime_cli_dispatch.sh 会暴露当前 release/bin，不能仅在 help 隐藏。API 冻结开关代次与包对；Turn Broker、Job Worker 发放权限及启动前再取交集，续接继承来源版本时仍受撤销上限。已冻结开启而尚未启动的旧请求不得静默换包或绕过关闭，明确终止后由用户重新提交。切包必须覆盖所有创建者、预热池、保留 Runtime 与本地临时目录。

src/sandbox_runtime/app.py 的 configure、延迟 install 和恢复后都核对精确 Skill 集合。检查 skills.py 中 marker、原生目录、私有 Skill 覆盖层和旧安装残留。不可证明干净的已用 Runtime 不再复用。当前活动不热删工具。Gateway 的 capability 和 Job Catalog、Profile Catalog、sandbox-job catalog、guide 与工具注册表必须一致。新会话验证 Codex 的 developerInstructions、Claude 的 append-system-prompt、DeepSeek 的逐输入注入以及三者压缩和恢复路径。检查完成以前不得宣称“完全关闭”。

### 9.2 首批只读灰度边界

先开放全库元数据只读检索给明确配置的 owner，未配置名单即拒绝；匿名未映射用户不能看到入口。仅支持当前已认证用户自己的真实 Thread，浏览首页与选中导入随选择回执上线。API 使用 POST /api/threads/{thread_id}/references/search，Gateway 使用 POST /v1/references/search，限定 primary grant。请求参数只接受 query、types、limit、cursor。服务端派生 owner 和 thread；响应用独立 DTO 白名单，只有 snapshot_id、items 和 next_cursor。此次只读结果不含任何导入授权。API 与 Gateway 使用不同签名身份和现有内部 HMAC 机制，调用本机受限端口，拒绝重定向及超大响应。服务端检索仅覆盖通过运营审核发布的共享库。私有条目不进入共享快照。

### 9.3 签名包分离

默认构建的 Code 和 Content 与基线保持相同。显式 --with-reference 才分别加入 sandbox_runtime.reference_cli 与 vela-reference 系统 Skill。CLI 通过 python -m sandbox_runtime.reference_cli 调用，不在所有镜像安装常驻命令。Skill 只含指南，不读凭据。按 owner 与总开关在首次受理时一次冻结 Code 和 Content 摘要。仅在两个摘要与预定值同时吻合时发检索路由并追加 Skill 摘要；禁用、半套或未知的新组合不能当作默认包启动。只部署当前协议。维护窗口先排空旧任务，切换时不引入旧格式转换、别名、历史包白名单或双协议回退。处置旧原生会话和切换沙箱需要单独真实恢复证据。

### 9.4 多 Skill 选择

runtime/reference/skills 是独立的可选内容源，禁止放在默认 runtime/skills 下。按内容树 SHA-256 生成逐项摘要，签名 Content manifest 的 reference_skill_digests 与 Worker 允许清单一致。--with-reference 包含目录、蓝图、选角、参考分析、编剧、分镜、剪辑审片七个独立入口，CLI 在签名 Code 包中提供，不向 Skill 暴露应用身份。缺失工具时仅基于用户已提供的文件工作，禁止编造已检索、已导入或已授权。关闭版不列名也不打包。示例中的素材 ID 不是有效选择凭据。

### 9.5 可选包启停和发现

可选构建输出单独的 code、content 摘要和七个技能摘要。部署只给 API 与 Platform Worker 显式配置这组标识。默认构建不扫描可选目录。正文与按需文档只打包 Markdown，路径排序、去除缓存，摘要采用既有 Skill 内容树算法。模型只接收一行发现提示。目录 CLI 用当前 Turn 的短期 Gateway 通道，仅允许目录查询。不得把应用密钥、来源凭据、导入器或包内脚本放到沙箱。网页只在带有 reference_catalog 标记的会话显示可选入口，目录搜索限定当前 Thread，退回时清除结果，不污染输入草稿。
